r"""長局實測：用本機模型（預設 Gemma 4 E2B、「4G」檔次的參數）把三個範例世界各玩一段固定的輸入劇本，
自動檢查故事連貫性與人物對話，輸出報告。改提示詞前後各跑一次，比較數字。

用法（在遊戲資料夾執行；不碰玩家的設定檔與存檔，傳承包寫到報告資料夾）：
    bin\python\python.exe -I -B src\tool_playtest.py                         三個世界都跑（約 10～15 分鐘）
    bin\python\python.exe -I -B src\tool_playtest.py --worlds 星見學園 --turns 10
    bin\python\python.exe -I -B src\tool_playtest.py --port 8099 --tag 改前   已經有 llama-server 在跑時直接沿用
    bin\python\python.exe -I -B src\tool_playtest.py --rescan _logs\playtest\<資料夾>   只重跑檢查（不呼叫模型）
    bin\python\python.exe -I -B src\tool_playtest.py --judge                 跑完再請模型評分（AI 評審，0.13.0）
    bin\python\python.exe -I -B src\tool_playtest.py --rescan <資料夾> --judge  只替既有的紀錄評分
    --model-path D:\models\x.gguf：模型不在 bin\models 時直接指定檔案

報告在 _logs\playtest\<時間>_<tag>\：每個世界一份 <世界>.jsonl（逐回合紀錄）與 <世界>.txt（逐回合摘要與檢查），
加上 summary.txt（三個世界的檢查數字）；有評審時另有 <世界>.judge.json。

AI 評審：每 7 回合一段請模型打 1～5 分（劇情推進、意外感、伏筆回收、人物主動性），各段平均。
分段是為了讓 8K context 的小模型也讀得完；比較改前改後時要用同一個模型、同樣的分段。
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I 模式不會自動加入腳本目錄
import sys_appinfo as appinfo  # noqa: E402

DEFAULT_MODEL = "gemma-4-E2B-it-Q4_K_M.gguf"

# 每個世界一份輸入劇本：連續追問同一個人物、離開後回來再找、交易、任務、移動、戰鬥或養成。
SCRIPTS = {
    "赤焰龍谷.集結啟程": [
        "環顧酒館，看看有哪些人", "走到吧台，向老闆點一杯麥酒，順便打聽巨龍的消息",
        "「聽說有人在召集屠龍的隊伍？」我問身旁的人", "「妳知道紅龍有什麼弱點嗎？」我追問莉莉絲",
        "「那妳願意和我一起去嗎？」", "前往村莊廣場", "去找村長，表明我願意討伐紅龍",
        "「村長，關於伊格尼斯，你知道些什麼弱點嗎？」", "「出發前還需要準備什麼？」", "到神殿看看",
        "向神殿裡的人請教對抗火焰的方法", "前往黑鐵鍛造坊", "跟鐵匠打招呼，看看他打的武器",
        "「我需要一把能砍穿龍鱗的劍，你做得到嗎？」", "問鐵匠需要什麼材料", "回到橡木酒館",
        "找莉莉絲，把鐵匠說的話告訴她", "「剛才妳說的弱點，能再說清楚一點嗎？」", "在酒館歇息到隔天",
        "前往村莊廣場", "去北門哨站", "跟守衛聊聊北方荒野的情況", "「最近有誰從北邊回來嗎？」",
        "檢查自己的裝備和行囊", "回村莊廣場", "去鍛造坊問問劍的進度", "幫鐵匠搬運礦石，順便聊天",
        "回酒館休息，明天一早出發",
    ],
    "太虛仙途.問鼎長生": [
        "盤膝調息，感受胸口古玉的暖意", "推開竹扉，前往演武劍坪", "看看劍坪上有哪些人在練劍",
        "向凌霜華師姐行禮，請她指點劍招", "「師姐，我這一劍哪裡不對？」", "「師姐為何總是一個人練劍？」",
        "在劍坪上練劍", "回外門竹舍", "前往丹鼎峰", "向蘇靈兒師妹打招呼，問她在煉什麼丹",
        "「師妹，紫猴花要去哪裡找？」", "回外門竹舍", "御風下山，前往天機坊市", "在坊市裡逛逛",
        "找韓立風聊聊，打聽幽冥古林的消息", "「你手上那張地圖是什麼？」", "向韓立風買一枚回氣丹",
        "「上次你說古林裡有妖狼，是真的嗎？」", "前往萬寶拍賣樓", "向柳如煙打聽古玉的來歷",
        "「樓主似乎對我的古玉很有興趣？」", "回天機坊市", "前往幽冥古林", "小心地往林子深處走",
        "拔劍迎敵", "繼續出劍", "撤回天機坊市", "回外門竹舍休息",
    ],
    "星見學園.青春三年戀愛物語": [
        "伸個懶腰，整理書包", "出門去學校", "看看教室裡有誰", "跟白川詩織打招呼",
        "「詩織，今天的小考妳準備好了嗎？」", "「放學要不要一起走？」", "跟朝比奈陽菜聊聊田徑社",
        "「陽菜，妳今天也要練跑嗎？」", "去圖書室", "在圖書室用功讀書", "跟九條會長打招呼，問他在看什麼書",
        "「會長喜歡天文嗎？」", "回教室", "去操場看看", "找陽菜，問她要不要一起跑",
        "「上次妳說賽前會緊張，現在還會嗎？」", "放學後去商店街", "走進喫茶店，跟千鶴姊打招呼",
        "買一份可麗餅", "「千鶴姊，妳以前也是星見的學生嗎？」", "去海濱公園", "看看公園裡有沒有認識的人",
        "跟如月霧音搭話，問她在看什麼", "「妳相信傳說之樹的傳說嗎？」", "回家", "在房間閉關苦讀",
        "好好睡一覺",
    ],
}

# === 檢查 ===

QUOTE = re.compile(r"「[^「」]*」|『[^『』]*』")
SENT_END = "。！？!?…」』）～—"
ASK = re.compile(r"(你|妳|您)[^。！？\n]{0,30}[？?]|接下來[^。！？\n]{0,20}[？?]|如何行動|怎麼做[？?]")
OTHER_SCRIPT = re.compile(r"[Ѐ-ӿ֐-ۿऀ-෿฀-๿ᄀ-ᇿ가-힯]")
JUNK = re.compile(r"[{}<>_\\|^~`]{2,}|<\|[^|]*\|>")
LATIN_IN_CJK = re.compile(r"(?<=[一-鿿，。、])[a-z]{3,}(?=[一-鿿，。、])")
SIMPLIFIED = set("们这说么为时国会对没还过种头见门问间听东车长开关发后现给让从动进应样经实学体爱无气两")
COLOR = re.compile(r"(碧綠|翠綠|湛藍|蔚藍|冰藍|深藍|藍色|漆黑|烏黑|墨黑|金色|金黃|銀灰|銀色|銀白|赤紅|火紅|琥珀|紫色|褐色|棕色|"
                   r"灰色|雪白|淡金|藍)(色)?的?(眼眸|眼睛|雙眸|雙眼|眸子|瞳孔|長髮|頭髮|短髮|髮絲|秀髮)")
DEFLECT_WORDS = re.compile(r"反問|拋回|把問題|將問題|不答反問")
UP_WORDS = re.compile(r"提升|增強|精進|更進一步|充盈|恢復|好轉|突破")
DOWN_WORDS = re.compile(r"下降|減弱|枯竭|流失|耗盡|萎靡|衰退|惡化")


def outside_quotes(text: str) -> str:
    return QUOTE.sub("", text)


def last_sentence(text: str) -> str:
    t = outside_quotes(text).strip()
    parts = [p for p in re.split(r"(?<=[。！？!?])", t) if p.strip()]
    return parts[-1].strip() if parts else ""


def check_turn(rec: dict, scen_info: dict, history: list[dict]) -> dict:
    """一回合的檢查結果：{項目: 說明}，沒問題的項目不列。"""
    text = rec.get("narration") or ""
    out = {}
    tail = last_sentence(text)
    if tail and ASK.search(tail):
        out["問玩家"] = tail[-30:]
    if scen_info["person"] in ("third", "first"):
        bare = outside_quotes(text)
        if re.search(r"(?<![其迷])你(?!們)", bare):
            out["人稱"] = ("第三" if scen_info["person"] == "third" else "第一") + "人稱敘事出現「你」"
    t = text.rstrip()
    if t and t[-1] not in SENT_END:
        out["截斷"] = t[-15:]
    bad = OTHER_SCRIPT.findall(text) + JUNK.findall(text) + LATIN_IN_CJK.findall(text)
    if bad:
        out["亂碼"] = "".join(bad)[:20]
    simp = [c for c in text if c in SIMPLIFIED]
    if len(simp) >= 2:
        out["簡體"] = "".join(simp[:10])
    # 外貌：顏色外貌詞算在同一句裡、它前面最近出現的人名身上；同一句裡提到的人物卡都沒有這個顏色才列出
    # （「她」指的可能是句子裡的另一個人，有人的卡上寫了就不算）
    for sent in re.split(r"[。！？\n]", text):
        for m in COLOR.finditer(sent):
            near = [(sent.rfind(name, 0, m.start()), name) for name in scen_info["cards"]]
            pos, name = max(near) if near else (-1, "")
            named = [c for n, c in scen_info["cards"].items() if n in sent]
            if pos >= 0 and not any(m.group(1) in c for c in named):
                out.setdefault("外貌", []).append(f"{name}：{m.group(0)}")
    # 對話：這回合以人物為對象時，對方說的話全是問句（不給答案）。只算對方的台詞：引號前 24 字內
    # （不越過上一句台詞）最接近的名字是對方才算（同 game_prompts.last_words），主角或旁人的問句不算（0.12.0）
    who = rec.get("target_name") or ""
    if rec.get("target_kind") == "npc" and who:
        npc_q, prev = [], 0
        for m in QUOTE.finditer(text):
            lead = text[max(prev, m.start() - 24):m.start()]
            near = max(((lead.rfind(n), n) for n in scen_info["cards"] if n in lead), default=(-1, ""))[1]
            if near == who and m.group(0)[1:-1].strip():   # 引號前最接近的名字是對方（「亞瑟對艾拉說」不算艾拉的）
                npc_q.append(m.group(0)[1:-1])
            prev = m.end()
        if npc_q and all(q.rstrip().endswith(("？", "?")) for q in npc_q[-2:]):
            out["反問"] = npc_q[-1][-25:]
    if DEFLECT_WORDS.search(text):
        out.setdefault("反問", DEFLECT_WORDS.search(text).group(0))
    # 數值方向：主角數值下降，同一句卻寫成進步（或反過來）
    for d in rec.get("deltas") or []:
        if not str(d.get("path", "")).startswith("player.") or not isinstance(d.get("after"), (int, float)) \
                or not isinstance(d.get("before"), (int, float)) or isinstance(d.get("after"), bool):
            continue
        for sent in re.split(r"[。！？\n]", text):
            if d["label"] in sent:
                if d["after"] < d["before"] and UP_WORDS.search(sent) and not DOWN_WORDS.search(sent):
                    out["數值方向"] = f"{d['label']}下降，敘事：{sent[:25]}"
                elif d["after"] > d["before"] and DOWN_WORDS.search(sent) and not UP_WORDS.search(sent):
                    out["數值方向"] = f"{d['label']}上升，敘事：{sent[:25]}"
    # 重複：和前面的敘事共用的 8 字片段比例
    grams = {text[i:i + 8] for i in range(max(0, len(text) - 7))}
    seen = set()
    for h in history:
        n = h.get("narration") or ""
        seen |= {n[i:i + 8] for i in range(max(0, len(n) - 7))}
    rec["repeat8"] = round(len(grams & seen) / len(grams), 3) if grams else 0
    if rec["repeat8"] > 0.15:
        out["重複"] = f"{rec['repeat8']:.0%}"
    return out


def scen_info(scen) -> dict:
    from game_scenario import narration_settings
    cards = {}
    for cid, c in scen.characters.items():
        desc = c.get("desc") or {}
        cards[c.get("name", cid)] = " ".join(str(v) for v in desc.values()) + str(c.get("brief", ""))
    return {"person": narration_settings(scen)["person"], "cards": cards}


KEYS = ("問玩家", "人稱", "截斷", "亂碼", "簡體", "外貌", "反問", "數值方向", "重複")


def summarize(name: str, recs: list[dict]) -> dict:
    n = len(recs)
    counts = {k: sum(1 for r in recs if k in r.get("checks", {})) for k in KEYS}
    talk = [r for r in recs if r.get("target_kind") == "npc"]
    secs = [r["wall"] for r in recs if r.get("wall")]
    chars = [len(r.get("narration") or "") for r in recs]
    return {"world": name, "turns": n, "counts": counts,
            "deflect_rate": round(sum(1 for r in talk if "反問" in r.get("checks", {})) / len(talk), 2) if talk else 0,
            "talk_turns": len(talk),
            "repeat8_median": statistics.median([r.get("repeat8", 0) for r in recs]) if recs else 0,
            "seconds_median": statistics.median(secs) if secs else 0,
            "chars_median": statistics.median(chars) if chars else 0,
            "errors": sum(1 for r in recs if r.get("error")), **novel_summary(recs)}


def novel_summary(recs: list[dict]) -> dict:
    """小說系統的自動檢查（0.13.0）：伏筆推進率（有回報的回合裡伏筆推進或新增的比例）、新增與揭曉的伏筆數、
    導演安排的次數、最後到第幾幕。舊的實測紀錄沒有這些欄位時是空的。"""
    rs = [r for r in recs if "hooks_moved" in r and r["hooks_moved"] is not None]
    last = next((r for r in reversed(recs) if "hooks" in r), {})
    hs = last.get("hooks") or []
    return {"hook_rate": round(sum(1 for r in rs if r["hooks_moved"]) / len(rs), 2) if rs else None,
            "hooks_total": len(hs), "hooks_revealed": sum(1 for h in hs if h.get("archived")),
            "director_events": sum(1 for r in recs if r.get("director")),
            "confirms": sum(1 for r in recs if r.get("confirm")),
            "act": f"{last.get('act', 1)}／{last['acts']}" if last.get("acts") else ""}


def novel_line(s: dict) -> str:
    if s.get("hook_rate") is None:
        return ""
    return (f"伏筆推進率 {s['hook_rate']:.0%}，伏筆 {s['hooks_total']} 條（揭曉 {s['hooks_revealed']}），"
            f"導演安排 {s['director_events']} 次" + (f"，到第 {s['act']} 幕" if s.get("act") else "")
            + (f"，重行動確認 {s['confirms']} 次" if s.get("confirms") else ""))


def write_report(folder: Path, name: str, recs: list[dict]) -> dict:
    lines = []
    for r in recs:
        tag = " ".join(f"[{k}:{v if isinstance(v, str) else '、'.join(v)}]" for k, v in r.get("checks", {}).items())
        lines.append(f"#{r['turn']}「{r['input']}」→ " + (f"（確認「{r['confirm']}」→ 只是對話）" if r.get("confirm") else "")
                     + f"{r.get('action', '')}／{r.get('target_name', '')} "
                     f"[{r.get('wall', 0)}s {len(r.get('narration') or '')}字] {tag}")
        if r.get("error"):
            lines.append(f"   錯誤：{r['error']}")
        if r.get("facts"):
            lines.append("   事實：" + "；".join(r["facts"]))
        lines.append("   " + (r.get("narration") or "").replace("\n\n", "／／").replace("\n", "／"))
    s = summarize(name, recs)
    head = [f"{name}：{s['turns']} 回合，錯誤 {s['errors']}",
            "檢查：" + "、".join(f"{k} {v}" for k, v in s["counts"].items()),
            f"對話回合 {s['talk_turns']}，反問比例 {s['deflect_rate']:.0%}；重複中位 {s['repeat8_median']:.1%}；"
            f"每回合秒數中位 {s['seconds_median']}；字數中位 {s['chars_median']}"]
    head += [novel_line(s)] if novel_line(s) else []
    head.append("")
    (folder / f"{name}.txt").write_text("\n".join(head + lines) + "\n", encoding="utf-8")
    return s


# === AI 評審 ===

JUDGE_KEYS = {"progress": "劇情推進", "surprise": "意外感", "payoff": "伏筆回收", "agency": "人物主動性"}
JUDGE_SEGMENT = 7
JUDGE_SYSTEM = """你是嚴格的小說編輯，替一段互動小說（玩家輸入＋說書人寫的正文）打分數，每項 1～5 分：
- progress 劇情推進：故事有沒有往前走（新情報、新局面、離目標更近），還是原地打轉、重複同樣的對話。
- surprise 意外感：有沒有出乎意料但合理的發展（突發事件、反轉、新人物帶來的變化）。全部照玩家預期發展給 1～2 分。
- payoff 伏筆回收：有沒有埋下具體的懸念，並在之後的回合回應、推進或揭曉。只有含糊的氣氛描寫不算伏筆。
- agency 人物主動性：配角有沒有自己的目的並主動行動、提出要求或隱瞞，而不是只回答主角的問題。
3 分是普通，5 分要真的像好看的小說才給。reason 用一句話說明扣分的地方（40 字內）。"""


def judge_schema() -> dict:
    item = {"type": "object", "properties": {"score": {"type": "integer", "minimum": 1, "maximum": 5},
                                             "reason": {"type": "string", "maxLength": 80}},
            "required": ["score", "reason"]}
    return {"type": "object", "properties": {k: item for k in JUDGE_KEYS}, "required": list(JUDGE_KEYS)}


def judge_world(llm, sid: str, recs: list[dict]) -> dict:
    """每 JUDGE_SEGMENT 回合一段請模型評分；回傳 {"segments": [{from, to, scores, reasons}], "avg": {鍵: 分}, "overall"}。"""
    from game_scenario import load_scenario
    scen = load_scenario(appinfo.DATA, sid)
    about = f"世界：{scen.world.get('name', '')}。{str(scen.world.get('description') or '')[:200]}"
    good = [r for r in recs if r.get("narration")]
    segs = []
    for i in range(0, len(good), JUDGE_SEGMENT):
        part = good[i:i + JUDGE_SEGMENT]
        if len(part) < 3:   # 太短的尾巴不評
            break
        text = "\n\n".join(f"▸ 玩家：{r['input']}\n{r['narration']}" for r in part)
        msgs = [{"role": "system", "content": JUDGE_SYSTEM},
                {"role": "user", "content": f"{about}\n\n【第 {part[0]['turn']}～{part[-1]['turn']} 回合】\n{text}"}]
        try:
            raw = llm.complete_json(msgs, judge_schema(), {"temperature": 0.2, "max_tokens": 600, "seed": 42})
        except Exception as e:   # noqa: BLE001  記下來繼續
            segs.append({"from": part[0]["turn"], "to": part[-1]["turn"], "error": str(e)})
            continue
        scores = {k: max(1, min(5, int((raw.get(k) or {}).get("score", 0) or 1))) for k in JUDGE_KEYS}
        segs.append({"from": part[0]["turn"], "to": part[-1]["turn"], "scores": scores,
                     "reasons": {k: str((raw.get(k) or {}).get("reason", ""))[:80] for k in JUDGE_KEYS}})
    ok = [s for s in segs if "scores" in s]
    avg = {k: round(statistics.mean(s["scores"][k] for s in ok), 2) for k in JUDGE_KEYS} if ok else {}
    return {"segments": segs, "avg": avg, "overall": round(statistics.mean(avg.values()), 2) if avg else None}


def judge_folder(folder: Path, llm, worlds: list[str]) -> None:
    for sid in SCRIPTS:
        name = sid.split(".")[0]
        p = folder / f"{name}.jsonl"
        if not p.is_file() or (worlds and name not in worlds):
            continue
        recs = [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]
        res = judge_world(llm, sid, recs)
        (folder / f"{name}.judge.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"  評審 {name}：" + "、".join(f"{JUDGE_KEYS[k]} {v}" for k, v in res["avg"].items())
              + f"，平均 {res['overall']}", flush=True)


def judge_lines(folder: Path) -> list[str]:
    out = []
    for p in sorted(folder.glob("*.judge.json")):
        res = json.loads(p.read_text(encoding="utf-8"))
        if res.get("avg"):
            out.append(f"評審 {p.name.split('.')[0]}：" + "、".join(f"{JUDGE_KEYS[k]} {v}" for k, v in res["avg"].items())
                       + f"，平均 {res['overall']}")
    return out


# === 執行 ===

def make_config(model: str) -> dict:
    import sys_config as configfile
    cfg = appinfo.default_config()
    preset = next(p for p in configfile.PRESETS if p["id"] == "4g")
    for key, value in preset["values"].items():
        configfile.set_path(cfg, key, value)
    cfg["server"]["model"] = model
    return cfg


def run_world(sid: str, llm, cfg: dict, folder: Path, turns: int) -> list[dict]:
    from game_game import Game
    from game_heavy import ConfirmNeeded
    from game_scenario import load_scenario
    g = Game(load_scenario(appinfo.DATA, sid), llm, cfg)
    g.start_planning()
    g.legacy_dir = folder / "legacy"
    info = scen_info(g.scen)
    recs: list[dict] = []
    name = sid.split(".")[0]
    jl = open(folder / f"{name}.jsonl", "w", encoding="utf-8")
    for i, text in enumerate(SCRIPTS[sid][:turns], start=1):
        if g.state.get("ending"):
            break
        t0 = time.monotonic()
        rec = {"turn": i, "input": text}
        try:
            try:
                r = g.play(text, lambda t: None, defer_memory=True)
            except ConfirmNeeded as e:   # 0.13.0：重行動但輸入沒有明確的動詞 → 照「只是對話」重送（記下來看誤判率）
                rec["confirm"] = e.label
                r = g.play(text, lambda t: None, defer_memory=True, mode="say")
            try:
                g.after_turn(suggest=False)
            except Exception as e:   # noqa: BLE001  整理失敗不影響這一回合
                rec["after_error"] = str(e)
            g.start_memory()
            g.wait_memory()
            res = r["result"]
            rec.update(action=res["action_name"], target_name=res.get("target_name", ""),
                       target_kind=res.get("target_kind", ""), facts=res["facts"], deltas=res["deltas"],
                       intent=r["intent"], narration=r["narration"], stats=r.get("narrate_stats"),
                       created=[c.get("name") for c in r.get("created", [])], sections=len(g.sections),
                       location=g.state["location"],
                       # 0.14.x：AI 提議的物品轉移、敘事數值與 AI 行程（回合後整理寫在最後一回合）
                       transfers=g.turns[-1].get("transfers"), adjust=g.turns[-1].get("adjust"),
                       rejected=g.turns[-1].get("rejected"), plans=g.turns[-1].get("plans"),
                       # 小說系統（0.13.0）：伏筆有沒有推進或新增、導演安排、幕次、伏筆池
                       hooks_moved=g.turns[-1].get("hooks_moved"), director=g.turns[-1].get("director"),
                       act=g.state.get("act", 1), acts=len((g.state.get("skeleton") or {}).get("acts") or []),
                       hooks=[{k: h.get(k) for k in ("id", "text", "stage", "archived")} for h in g.state.get("hooks", [])],
                       novel_notes=g.turns[-1].get("novel_notes", []))
        except Exception as e:   # noqa: BLE001  記下來繼續
            rec["error"] = f"{type(e).__name__}: {e}"
        rec["wall"] = round(time.monotonic() - t0, 1)
        rec["checks"] = check_turn(rec, info, recs)
        recs.append(rec)
        jl.write(json.dumps(rec, ensure_ascii=False) + "\n")
        jl.flush()
        print(f"  {name} #{i} {rec.get('action', rec.get('error', ''))} {rec['wall']}s {list(rec['checks'])}", flush=True)
    jl.close()
    return recs


def runs_of(folder: Path) -> list[Path]:
    """--repeat 的每一次在 run1、run2…；只跑一次時就是資料夾本身。"""
    runs = sorted((p for p in folder.glob("run*") if p.is_dir()), key=lambda p: int(p.name[3:] or 0))
    return runs or [folder]


def rescan(folder: Path) -> None:
    runs = runs_of(folder)
    if runs != [folder]:
        write_aggregate(folder, [rescan_one(r) for r in runs])
        return
    rescan_one(folder)


def rescan_one(folder: Path) -> list[dict]:
    from game_scenario import load_scenario
    out = []
    for sid in SCRIPTS:
        name = sid.split(".")[0]
        p = folder / f"{name}.jsonl"
        if not p.is_file():
            continue
        info = scen_info(load_scenario(appinfo.DATA, sid))
        recs = []
        for line in p.read_text(encoding="utf-8").splitlines():
            rec = json.loads(line)
            rec["checks"] = check_turn(rec, info, recs)
            recs.append(rec)
        out.append(write_report(folder, name, recs))
    write_summary(folder, out)
    return out


def write_aggregate(folder: Path, runs: list[list[dict]]) -> None:
    """多次實測的平均（每個世界每項檢查的平均、最小、最大），寫到 summary.txt／summary.json。"""
    by: dict[str, list[dict]] = {}
    for sums in runs:
        for s in sums:
            by.setdefault(s["world"], []).append(s)
    lines, data = [f"共 {len(runs)} 次（平均〔最小～最大〕）"], {}
    for world, ss in by.items():
        row = {k: [s["counts"][k] for s in ss] for k in KEYS}
        dr = [s["deflect_rate"] for s in ss]
        data[world] = {"runs": len(ss), "counts": {k: statistics.mean(v) for k, v in row.items()},
                       "deflect_rate": statistics.mean(dr), "turns": statistics.mean(s["turns"] for s in ss)}
        lines.append(f"{world}：{data[world]['turns']:.0f} 回合、反問比例 {data[world]['deflect_rate']:.0%}")
        lines.append("  " + "、".join(f"{k} {statistics.mean(v):.1f}〔{min(v)}～{max(v)}〕" for k, v in row.items()))
    total = {k: sum(d["counts"][k] for d in data.values()) for k in KEYS}
    lines.append("合計（每次平均）：" + "、".join(f"{k} {v:.1f}" for k, v in total.items()) + f"，共 {sum(total.values()):.1f}")
    (folder / "summary.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (folder / "summary.json").write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    print("\n".join(lines))


def write_summary(folder: Path, sums: list[dict]) -> None:
    lines = []
    for s in sums:
        lines.append(f"{s['world']}：{s['turns']} 回合、錯誤 {s['errors']}、對話回合 {s['talk_turns']}、"
                     f"反問比例 {s['deflect_rate']:.0%}、重複中位 {s['repeat8_median']:.1%}、"
                     f"秒數中位 {s['seconds_median']}、字數中位 {s['chars_median']}")
        lines.append("  " + "、".join(f"{k} {v}" for k, v in s["counts"].items()))
        if novel_line(s):
            lines.append("  " + novel_line(s))
    lines += judge_lines(folder)
    (folder / "summary.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (folder / "summary.json").write_text(json.dumps(sums, ensure_ascii=False, indent=1), encoding="utf-8")
    print("\n".join(lines))


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="三個範例世界的長局實測與自動檢查")
    ap.add_argument("--worlds", nargs="*", default=[], help="只跑這些世界（世界 ID）")
    ap.add_argument("--turns", type=int, default=99, help="每個世界最多幾回合")
    ap.add_argument("--port", type=int, default=8099, help="llama-server 的 port（已經在跑就直接沿用）")
    ap.add_argument("--model", default=DEFAULT_MODEL, help="bin\\models 裡的模型檔")
    ap.add_argument("--tag", default="", help="報告資料夾名稱的後綴")
    ap.add_argument("--rescan", default="", help="只對既有的報告資料夾重跑檢查")
    ap.add_argument("--repeat", type=int, default=1, help="每個世界跑幾次（放在 run1、run2…，summary 取平均）")
    ap.add_argument("--judge", action="store_true", help="跑完（或 --rescan 的紀錄）請模型評分")
    ap.add_argument("--model-path", default="", help="模型檔的完整路徑（不在 bin\\models 時）")
    a = ap.parse_args()
    if a.rescan and not a.judge:
        rescan(Path(a.rescan))
        return 0
    from eng_llm import LLMClient
    from eng_server import LlamaServer
    cfg = make_config(Path(a.model_path).name if a.model_path else a.model)
    folder = Path(a.rescan) if a.rescan else \
        appinfo.LOGS / "playtest" / (time.strftime("%Y%m%d_%H%M%S") + (f"_{a.tag}" if a.tag else ""))
    folder.mkdir(parents=True, exist_ok=True)
    srv = LlamaServer(appinfo.ROOT / "bin", {**cfg["server"], "port": a.port}, folder)
    if a.model_path:
        type(srv).model_path = property(lambda self: Path(a.model_path))
    srv.start()
    try:
        llm = LLMClient(a.port)
        if a.rescan:
            for sub in runs_of(folder):
                judge_folder(sub, llm, a.worlds)
            rescan(folder)
            return 0
        runs = []
        for i in range(max(1, a.repeat)):
            sub = folder / f"run{i + 1}" if a.repeat > 1 else folder
            sub.mkdir(parents=True, exist_ok=True)
            sums = []
            for sid in SCRIPTS:
                if a.worlds and sid.split(".")[0] not in a.worlds:
                    continue
                print(f"== {sid}" + (f"（第 {i + 1} 次）" if a.repeat > 1 else ""), flush=True)
                recs = run_world(sid, llm, cfg, sub, a.turns)
                sums.append(write_report(sub, sid.split(".")[0], recs))
                if a.judge:
                    judge_folder(sub, llm, [sid.split(".")[0]])
            write_summary(sub, sums)
            runs.append(sums)
        if a.repeat > 1:
            write_aggregate(folder, runs)
    finally:
        srv.stop()
    print(f"報告：{folder}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
