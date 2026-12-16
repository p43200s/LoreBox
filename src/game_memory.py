"""長期記憶。說書人每回合看到的上下文分四層：

1. 近期原文   最近幾回合的玩家輸入與敘事全文
2. 前情摘要   更早的回合由 LLM 壓縮成摘要（背景執行，不卡玩家）
3. 大事記     規則引擎寫入的重要經歷（事件、關係分級變化），不經 LLM、永不遺失
4. 關鍵字     keywords.json 的設定條目，依關鍵字或條件觸發才注入

近期原文採「分段」視窗而非逐回合滑動：累積到 recent + chunk 回合時，才把最舊的 chunk
回合壓進摘要。中間幾回合的 prompt 前綴保持不變，llama-server 的 prompt cache 才能持續命中。

每次壓縮的那一段回合是一「節」（章＝劇本）。存檔存節的列表與給說書人的合併摘要：
    sections: [{from, to, title, text, threads, review}]
        turns[from:to] 是這一節；title 由程式產生；text 是這一節自己的摘要；
        threads 是這一節結束時的「未解伏筆」清單（撤回時跟著節退回，不另外存）；
        review 是節檢查：{"verdicts": {生成物 id: {verdict, into}}, "errors": [...], "applied": bool, "created": [...]}，
        verdicts 在背景產生、下一回合開始時才由 game_create.apply_review 套用（applied 變 true，created 是實際的處理，
        applied_at 是套用時開始的那一回合：處理結果寫在那一回合的快照，撤回它時檢查改回還沒套用）。
    digest:   {upto_section, early, text}
        說書人收到的前情摘要：各節摘要接起來；超過 summary_max_chars 時，最舊的幾節再壓成一段「較早的經過」
        early = {"upto": k, "text"}（涵蓋前 k 節，偶爾一次額外呼叫）。
節的壓縮是一次 JSON 呼叫（build_section_request）：摘要、伏筆的新增與回收、生成物的判定、錯誤清單。
摘要一律照系統狀態寫、不記物品增減（物品只以【主角隨身物品】為準），錯誤不延續到下一節。
"""
from game_expr import ExprError, evaluate
from game_scenario import Scenario
from game_state import build_ctx, present_npcs, time_text

DEFAULT_MEMORY_CFG = {
    "recent_turns": 6,        # 摘要後至少保留幾回合原文
    "summary_chunk": 4,       # 每次把幾回合壓進摘要
    "summary_max_chars": 800,
    "chronicle_entries": 12,  # 說書人看到最近幾條大事記
    "lore_scan_turns": 2,     # 關鍵字掃描最近幾回合的敘事
    "lore_max_entries": 4,
    "full_cards_max": 6,      # 人物（不含主角）超過這個數目時，系統 prompt 只放一行簡介，在場人物才給完整人物卡
    "full_locations_max": 8,  # 地點超過這個數目時，系統 prompt 只放名稱清單，附近地點的描述放每回合訊息
    "review": "ai",           # 節檢查生成物：ai 由模型判定（程式做最後決定）；touched 只看互動紀錄（小模型判定不好時）
}
THREADS_MAX = 6               # 未解伏筆最多留幾條


def estimate_tokens(msgs: list[dict]) -> int:
    """粗估 token 數：中文大約一字一 token、英數約四字元一 token，再加每則訊息的格式開銷。偏保守。"""
    total = 0
    for m in msgs:
        text = m["content"]
        ascii_n = sum(1 for ch in text if ord(ch) < 128)
        total += (len(text) - ascii_n) + ascii_n // 4 + 8
    return total


# === 視窗 ===

def window_start(sections: list[dict]) -> int:
    """turns[0] 是開場白；turns[:start] 已壓進摘要，turns[start:] 以原文送出。"""
    return sections[-1]["to"] if sections else 0


def pending_chunk(n_turns: int, sections: list[dict], cfg: dict, early: bool = False) -> tuple[int, int] | None:
    """需要壓縮成新的一節時回傳 turns 範圍 (start, end)。
    early：說書人的 prompt 超出預算、已經略去最舊的一段原文時，不等視窗累積滿就先壓縮（至少留 1 回合原文）。"""
    start = window_start(sections)
    if n_turns - start > cfg["recent_turns"] + cfg["summary_chunk"]:
        return start, start + cfg["summary_chunk"]
    if early and n_turns - start > cfg["summary_chunk"] + 1:
        return start, start + cfg["summary_chunk"]
    return None


def trim_sections_after_undo(sections: list[dict], n_turns: int) -> list[dict]:
    """撤回到已壓縮的範圍時，丟棄涵蓋了被撤回回合的節（至少保留 1 回合原文）。
    節檢查是在第 applied_at 回合開始時套用、寫在那一回合的快照裡：那一回合被撤回時狀態回到套用前，
    檢查改回「還沒套用」，下一回合開始時重新套用（換成新的 dict，重做紀錄裡的舊節不受影響）。"""
    out = []
    for s in sections:
        if s["to"] >= n_turns:
            continue
        rv = s.get("review")
        if rv and rv.get("applied") and (rv.get("applied_at") or 0) >= n_turns:
            s = {**s, "review": {**rv, "applied": False, "applied_at": None, "created": []}}
        out.append(s)
    return out


def threads_of(sections: list[dict]) -> list[str]:
    """目前的未解伏筆（最後一節結束時的清單）。"""
    return list(sections[-1].get("threads") or []) if sections else []


def corrections_of(sections: list[dict]) -> list[str]:
    """最後一節的節檢查找到「故事和系統狀態對不上」的地方（review.errors），放進之後幾回合的說書人訊息，
    直到下一節為止（說書人才知道要照系統狀態寫，不會沿用錯的內容）。"""
    if not sections:
        return []
    errs = (sections[-1].get("review") or {}).get("errors") or []
    return [str(e).strip() for e in errs if isinstance(e, str) and str(e).strip()][:3]


def section_title(scen: Scenario, number: int, last_turn: dict) -> str:
    """節標題：「第 3 節・第二天傍晚・橡木酒館」（這一節最後一回合結束時的時間與地點）。"""
    st = last_turn.get("state")
    if not st:
        return f"第 {number} 節"
    loc = scen.locations.get(st.get("location"), {}).get("name", st.get("location", ""))
    return "・".join(x for x in (f"第 {number} 節", time_text(scen, st), loc) if x)


def make_section(scen: Scenario, sections: list[dict], start: int, end: int, last_turn: dict, text: str,
                 threads: list[str] | None = None, review: dict | None = None) -> dict:
    return {"from": start, "to": end, "title": section_title(scen, len(sections) + 1, last_turn),
            "text": text, "threads": list(threads if threads is not None else threads_of(sections)),
            "review": review}


def digest_of(sections: list[dict], early: dict | None = None) -> dict:
    """給說書人的合併摘要：「較早的經過」（若有）＋其後各節的摘要。early 涵蓋的節已被撤回時捨棄。"""
    if early and early.get("upto", 0) > len(sections):
        early = None
    k = early["upto"] if early else 0
    parts = ([early["text"]] if early else []) + [s["text"] for s in sections[k:] if s.get("text")]
    return {"upto_section": len(sections), "early": early, "text": "\n".join(parts)}


def condense_range(digest: dict, sections: list[dict], max_chars: int) -> int | None:
    """合併摘要超過上限時，要把前幾節壓成「較早的經過」：回傳新的 upto（壓到剩下的不超過上限的六成）。
    只剩一節或壓了也沒用時回傳 None。"""
    if len(digest.get("text", "")) <= max_chars or len(sections) < 2:
        return None
    early = digest.get("early")
    k = early["upto"] if early else 0
    rest = sum(len(s.get("text", "")) for s in sections[k:])
    while k < len(sections) - 1 and rest > max_chars * 0.6:
        rest -= len(sections[k].get("text", ""))
        k += 1
    return k if k > (early["upto"] if early else 0) else None


def build_condense_request(early: dict | None, sections: list[dict], upto: int, max_chars: int) -> list[dict]:
    k = early["upto"] if early else 0
    parts = ([f"（更早）{early['text']}"] if early else []) + [s["text"] for s in sections[k:upto]]
    system = ("你是長篇互動故事的記錄員。把下面依時間順序的幾段前情濃縮成一段「較早的經過」，"
              f"保留關鍵事件、人物關係的轉變、約定與尚未解決的懸念，捨棄細節；第三人稱、不寫數值，"
              f"不超過 {max_chars // 3} 字。只輸出濃縮後的正文。")
    return [{"role": "system", "content": system}, {"role": "user", "content": "\n\n".join(parts)}]


# === 關鍵字與秘密 ===

def lore_scan_text(scen: Scenario, state: dict, turns: list[dict], player_input: str, scan_turns: int) -> str:
    """關鍵字掃描範圍：玩家輸入、最近幾回合敘事、目前地點名稱與在場人物名字。"""
    parts = [player_input, scen.locations[state["location"]]["name"]]
    parts += [state["npcs"][c]["name"] for c in present_npcs(state)]
    parts += [t["narration"] for t in turns[-scan_turns:]] if scan_turns > 0 else []
    return "\n".join(parts)


def key_hit(keys: list[str], exclude: list[str] | None, text: str) -> bool:
    """關鍵字命中判定：先把排除詞從文字中拿掉（例如「殘煙裊裊」不算提到曲名《殘煙》）。"""
    for x in exclude or []:
        if x:
            text = text.replace(x, "")
    return any(k and k in text for k in keys)


def is_secret(entry: dict) -> bool:
    return entry.get("type") == "secret"


def is_revealed(scen: Scenario, state: dict, entry: dict) -> bool:
    """秘密已解鎖；或秘密講的正是主角本人（主角當然知道自己的秘密）。"""
    return entry.get("id") in state.get("revealed", []) or state["player"]["id"] in scen.card_refs(entry)


def reveal_secrets(scen: Scenario, state: dict, player_input: str) -> list[dict]:
    """檢查秘密是否解鎖：reveal.when 成立、且（有寫 reveal.keys 時）玩家輸入提到關鍵字。
    只掃玩家輸入、不掃敘事：解鎖前說書人不知道內容，也就不會因為自己寫到關鍵字而解鎖。
    解鎖後記入 state["revealed"]，並設旗標 flags.revealed_<id>。回傳本回合新解鎖的條目。"""
    ctx = build_ctx(scen, state)
    out = []
    for entry in scen.keywords:
        if not is_secret(entry) or is_revealed(scen, state, entry):
            continue
        rv = entry.get("reveal") or {}
        if "when" in rv:
            try:
                if not evaluate(rv["when"], ctx):
                    continue
            except ExprError:
                continue
        keys = rv.get("keys") or []
        if keys and not key_hit(keys, rv.get("exclude"), player_input):
            continue
        if not keys and "when" not in rv:
            continue
        state.setdefault("revealed", []).append(entry["id"])
        state["flags"][f"revealed_{entry['id']}"] = True
        out.append(entry)
    return out


def select_lore(scen: Scenario, state: dict, scan_text: str, max_entries: int,
                player_input: str = "", force_ids: list[str] | tuple = ()) -> list[dict]:
    """依序挑出觸發的條目。有 when 時必須成立；有 keys 時必須命中任一關鍵字（扣除 exclude 排除詞）；
    always 只看 when。scan 為 "input" 的條目只掃玩家輸入。
    秘密：未解鎖的一律跳過；本回合剛解鎖的（force_ids）優先放入；已解鎖、沒寫 keys 與 when 的每回合都放。"""
    ctx = build_ctx(scen, state)
    forced = [e for e in scen.keywords if e.get("id") in force_ids]
    hits = list(forced)
    for entry in scen.keywords:
        if len(hits) >= max_entries:
            break
        if entry in forced:
            continue
        secret = is_secret(entry)
        if secret and not is_revealed(scen, state, entry):
            continue
        if "when" in entry:
            try:
                if not evaluate(entry["when"], ctx):
                    continue
            except ExprError:
                continue
        keys = entry.get("keys") or []
        text = player_input if entry.get("scan") == "input" else scan_text
        if not entry.get("always") and keys and not key_hit(keys, entry.get("exclude"), text):
            continue
        if not entry.get("always") and not keys and "when" not in entry and not secret:
            continue
        hits.append(entry)
    return hits[:max(max_entries, len(forced))]


def format_lore(entries: list[dict]) -> str:
    return "\n".join(f"- {e['content']}" for e in entries)


# === 大事記 ===

def format_chronicle(state: dict, n: int) -> str:
    entries = state.get("chronicle", [])[-n:] if n > 0 else []
    return "\n".join(f"- {e['when']}：{e['text']}" for e in entries)


# === 摘要 ===

def chunk_lines(scen: Scenario, chunk: list[dict]) -> str:
    lines = []
    for t in chunk:
        if t.get("turn", 0) == 0 and not t.get("input"):
            lines.append(f"（開場）\n{t['narration']}")
            continue
        when = time_text(scen, t["state"]) if t.get("state") else ""
        lines.append(f"〔{when}〕\n玩家行動：{t['input']}\n故事：{t['narration']}")
    return "\n\n".join(lines)


SUMMARY_RULES = (
    "1. 以第三人稱、依時間順序、用精簡白描書寫，只寫這一段的經過（前情已有記錄，不要重寫）。\n"
    "2. 保留：關鍵事件、人物之間關係與態度的轉變、雙方明確答應的約定、人物透露的重要資訊、尚未解決的懸念。\n"
    "3. 只寫故事裡確實發生的事，禁止推論或補充：客套話、玩笑、隨口的提議與沒有得到回應的請求都不算承諾；"
    "人物的心思只寫故事明寫出來的。\n"
    "4. 不記物品的得失：主角身上有什麼只以【主角目前隨身物品】為準，故事裡寫了拿到、但隨身物品裡沒有的東西，當作沒有拿到。\n"
    "5. 捨棄景物描寫、修辭、寒暄與無後續影響的細節；不寫任何數值或遊戲系統用語。"
)


def section_chars(cfg: dict) -> int:
    """每一節摘要的字數上限：合併摘要的上限平分給大約四節，至少 120 字。"""
    return max(120, cfg["summary_max_chars"] // 4)


def build_section_request(scen: Scenario, state: dict, chunk: list[dict], digest_text: str, threads: list[str],
                          created: list[dict], max_chars: int, with_review: bool = True) -> tuple[list[dict], dict]:
    """節的壓縮與檢查（一次 JSON 呼叫）。created：這一節還沒檢查過的生成物 [{"id","kind","def"}]。
    回傳 (messages, schema)。"""
    import game_items as items
    props: dict = {"summary": {"type": "string", "maxLength": max_chars * 2}}
    todo = [f"summary：這一段的摘要（{max_chars} 字內）。規則：\n{SUMMARY_RULES}"]
    props["threads_resolved"] = {"type": "array", "items": {"type": "string", "enum": threads}, "maxItems": len(threads)} \
        if threads else {"type": "array", "items": {"type": "string"}, "maxItems": 0}
    props["threads_new"] = {"type": "array", "items": {"type": "string", "maxLength": 40}, "maxItems": 3}
    todo.append("threads_resolved：【未解伏筆】裡在這一段得到解答或結束的（照抄）；"
                "threads_new：這一段新埋下、之後值得回收的伏筆或懸念（每條 25 字內，沒有就給空陣列）。")
    if with_review and created:
        ids = [x["id"] for x in created]
        same_kind = sorted({*ids, *[i for i in _ids_of_kinds(scen, {x["kind"] for x in created})]})
        props["created"] = {"type": "array", "maxItems": len(ids), "items": {
            "type": "object", "properties": {"id": {"type": "string", "enum": ids},
                                             "verdict": {"type": "string", "enum": ["keep", "drop", "merge"]},
                                             "into": {"type": "string", "enum": ["", *same_kind]}},
            "required": ["id", "verdict", "into"]}}
        todo.append("created：逐一判定【這一段新出現的事物】：之後還會用到的 keep；只是路過、不會再出現的 drop；"
                    "其實就是某個既有的人物、物品或地點（換了說法）的 merge，into 填那個既有項目的 id。")
    props["errors"] = {"type": "array", "items": {"type": "string", "maxLength": 60}, "maxItems": 3}
    todo.append("errors：故事和【系統狀態】對不上的地方（例如寫了拿到某物但隨身物品裡沒有、寫了在別處但地點不符），沒有就給空陣列。")
    schema = {"type": "object", "properties": props, "required": list(props)}
    system = ("你是長篇互動故事的記錄員，閱讀這一段新的劇情，只輸出 JSON。\n\n【要做的事】\n"
              + "\n".join(f"{i + 1}. {t}" for i, t in enumerate(todo)))
    last = chunk[-1].get("state") or state
    loc = scen.locations.get(last.get("location"), {}).get("name", "")
    held = items.held_text(scen, last) or "（沒有）"
    made = "\n".join(f"- {x['id']}（{x['kind']}）：{x['def'].get('name', '')}" for x in created) or "（無）"
    user = (f"【前情摘要】\n{digest_text or '（故事剛開始）'}\n\n"
            f"【未解伏筆】\n" + ("\n".join(f"- {t}" for t in threads) or "（無）") + "\n\n"
            f"【系統狀態（這一段結束時）】地點：{loc}；主角目前隨身物品：{held}\n\n"
            + (f"【這一段新出現的事物】\n{made}\n\n" if with_review and created else "")
            + f"【這一段新的劇情】\n{chunk_lines(scen, chunk)}")
    return [{"role": "system", "content": system}, {"role": "user", "content": user}], schema


def _ids_of_kinds(scen: Scenario, kinds: set[str]) -> list[str]:
    out = []
    if "character" in kinds:
        out += list(scen.characters)
    if "location" in kinds:
        out += list(scen.locations)
    if "item" in kinds:
        out += [it["id"] for it in scen.items]
    if "quest" in kinds:
        out += [q["id"] for q in scen.quests]
    return out


def parse_section(raw: dict, threads: list[str], created: list[dict], mode: str) -> tuple[str, list[str], dict]:
    """節壓縮的結果 → (摘要, 新的未解伏筆清單, review)。mode 是 touched 時不看模型的判定：沒互動過的一律 drop。"""
    raw = raw if isinstance(raw, dict) else {}
    summary = str(raw.get("summary") or "").strip()
    done = {str(t) for t in raw.get("threads_resolved") or [] if isinstance(t, str)}
    new = [str(t).strip() for t in raw.get("threads_new") or [] if isinstance(t, str) and str(t).strip()]
    out_threads = [t for t in threads if t not in done] + [t for t in new if t not in threads]
    out_threads = out_threads[-THREADS_MAX:]
    verdicts = {}
    if mode == "touched":
        verdicts = {x["id"]: {"verdict": "drop"} for x in created}
    else:
        for v in raw.get("created") or []:
            if isinstance(v, dict) and v.get("id") in {x["id"] for x in created}:
                verdicts[v["id"]] = {"verdict": v.get("verdict", "keep"), "into": v.get("into", "")}
    errors = [str(e).strip() for e in raw.get("errors") or [] if isinstance(e, str) and str(e).strip()]
    review = {"verdicts": verdicts, "errors": errors, "applied": False, "created": []}
    return summary, out_threads, review


def relay_section_request(chunk_range: tuple[int, int], max_chars: int) -> dict:
    """手動拋接：請網頁版 AI 在回應裡附上節摘要（標記區塊）。回傳 ManualRelay.extra 的一項。"""
    a, b = chunk_range
    return {"節摘要": f"用 {max_chars} 字內、第三人稱，摘要第 {max(a, 1)}～{b - 1} 回合的經過"
                    "（只寫確實發生的事，不記物品得失、不寫數值）"}
