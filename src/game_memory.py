"""長期記憶。說書人每回合看到的上下文分四層：

1. 近期原文   最近幾回合的玩家輸入與敘事全文
2. 前情摘要   更早的回合由 LLM 壓縮成摘要（背景執行，不卡玩家）
3. 大事記     規則引擎寫入的重要經歷（事件、關係分級變化），不經 LLM、永不遺失
4. 關鍵字     keywords.json 的設定條目，依關鍵字或條件觸發才注入

近期原文採「分段」視窗而非逐回合滑動：累積到 recent + chunk 回合時，才把最舊的 chunk
回合壓進摘要。中間幾回合的 prompt 前綴保持不變，llama-server 的 prompt cache 才能持續命中。

每次壓縮的那一段回合是一「節」（章＝劇本）。存檔存節的列表與給說書人的合併摘要：
    sections: [{from, to, title, text, review}]   turns[from:to] 是這一節；title 由程式產生；
                                                   review 是節檢查的結果（0.10.0，之前是 None）
    digest:   {upto_section, text}                 說書人收到的前情摘要，涵蓋前 upto_section 節
0.9.0 的摘要請求仍是「既有摘要＋新回合 → 整份新摘要」，所以每節的 text 暫時是到這一節為止的整份摘要，
合併摘要就是最後一節的 text；0.10.0 改成每節只寫自己的摘要、合併摘要由各節接起來（digest_of 跟著改）。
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
}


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


def pending_chunk(n_turns: int, sections: list[dict], cfg: dict) -> tuple[int, int] | None:
    """需要壓縮成新的一節時回傳 turns 範圍 (start, end)。"""
    start = window_start(sections)
    if n_turns - start > cfg["recent_turns"] + cfg["summary_chunk"]:
        return start, start + cfg["summary_chunk"]
    return None


def trim_sections_after_undo(sections: list[dict], n_turns: int) -> list[dict]:
    """撤回到已壓縮的範圍時，丟棄涵蓋了被撤回回合的節（至少保留 1 回合原文）。"""
    return [s for s in sections if s["to"] < n_turns]


def section_title(scen: Scenario, number: int, last_turn: dict) -> str:
    """節標題：「第 3 節・第二天傍晚・橡木酒館」（這一節最後一回合結束時的時間與地點）。"""
    st = last_turn.get("state")
    if not st:
        return f"第 {number} 節"
    loc = scen.locations.get(st.get("location"), {}).get("name", st.get("location", ""))
    return "・".join(x for x in (f"第 {number} 節", time_text(scen, st), loc) if x)


def make_section(scen: Scenario, sections: list[dict], start: int, end: int, last_turn: dict, text: str) -> dict:
    return {"from": start, "to": end, "title": section_title(scen, len(sections) + 1, last_turn),
            "text": text, "review": None}


def digest_of(sections: list[dict]) -> dict:
    """給說書人的合併摘要。0.9.0：最後一節的 text 就是整份摘要（見模組說明）。"""
    return {"upto_section": len(sections), "text": sections[-1]["text"] if sections else ""}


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

def build_summary_request(scen: Scenario, old_summary: str, chunk: list[dict], max_chars: int) -> list[dict]:
    lines = []
    for t in chunk:
        if t.get("turn", 0) == 0 and not t.get("input"):
            lines.append(f"（開場）\n{t['narration']}")
            continue
        when = time_text(scen, t["state"]) if t.get("state") else ""
        lines.append(f"〔{when}〕\n玩家行動：{t['input']}\n故事：{t['narration']}")
    system = (
        "你是長篇互動故事的記錄員。請把「既有摘要」與「新的劇情」整合成一份更新後的前情摘要，"
        "讓說書人之後能據此接續故事。\n\n"
        "【要求】\n"
        "1. 以第三人稱、依時間順序、用精簡白描書寫。\n"
        "2. 必須保留：發生過的關鍵事件、人物之間關係與態度的轉變、雙方明確答應的約定、"
        "得到或失去的物品、人物透露的重要資訊、尚未解決的懸念。\n"
        "3. 只寫故事裡確實發生的事，禁止推論或補充：客套話、玩笑、隨口的提議與沒有得到回應的請求都不算承諾，"
        "不要寫成「答應」「約定」「承諾」；人物的心思只寫故事明寫出來的。\n"
        "4. 捨棄：景物描寫、修辭、重複的寒暄與無後續影響的細節。\n"
        "5. 不寫任何數值或遊戲系統用語。\n"
        f"6. 總長度不超過 {max_chars} 字；越早發生的事寫得越精簡。\n"
        "7. 只輸出摘要正文，不要標題或說明。"
    )
    user = f"【既有摘要】\n{old_summary or '（無，故事剛開始）'}\n\n【新的劇情】\n" + "\n\n".join(lines)
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]
