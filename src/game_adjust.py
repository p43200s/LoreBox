"""敘事數值（0.14.0）：創作者在 world.json 的 sheet 把某些數值標成 AI 可調整（"ai": true 或 {"step": N}），
回合後整理依剛發生的劇情提議 [{who, stat, toward, delta, why}]，本模組檢查後套用。不碰 LLM。

- who：player（主角）或在場人物 id。toward：關係值的對象（同樣是 player 或在場人物），其他數值填 who 自己。
- stat：開放的數值 id（能力值、技能、狀態、關係值；標籤型狀態不開放）。
- delta：夾在 ±step（ai: true 時是全距的 10%，至少 1），結果再夾在 min、max（apply_effects 處理）。
- 一回合最多 MAX_ROWS 筆，同一個數值只算第一筆；戰鬥中不調整狀態（避免和傷害結算衝突）。
- 套用後照一般效果產生跨分級的事實（game_rules._tier_facts），說書人下一回合看得到。
"""
import random

import game_combat as combat
from game_scenario import STAT_GROUPS, Scenario, is_tag
from game_state import build_ctx, present_npcs

PLAYER = "player"
MAX_ROWS = 3


def step_of(sd: dict) -> int:
    """一回合最多調整多少；不開放時回傳 0。"""
    ai = sd.get("ai")
    if not ai or is_tag(sd):
        return 0
    if isinstance(ai, dict) and isinstance(ai.get("step"), int) and not isinstance(ai.get("step"), bool):
        return max(0, ai["step"])
    lo, hi = sd.get("min"), sd.get("max")
    if isinstance(lo, int) and isinstance(hi, int):
        return max(1, round((hi - lo) / 10))
    return max(1, round((lo or 0) / 10)) if isinstance(lo, int) and lo > 0 else 5


def open_stats(scen: Scenario, fighting: bool = False) -> dict[str, tuple[str, dict, int]]:
    """開放給 AI 調整的數值：{id: (分組, 定義, step)}。fighting 時不含狀態。"""
    out = {}
    for g in STAT_GROUPS:
        if fighting and g == "status":
            continue
        for sid, sd in scen.sheet[g].items():
            n = step_of(sd)
            if n > 0 and sid not in out:
                out[sid] = (g, sd, n)
    return out


def enabled(scen: Scenario) -> bool:
    return bool(open_stats(scen))


def _fighting(scen: Scenario, state: dict) -> bool:
    return bool(scen.combat) and combat.active(scen, state)


def parties(state: dict) -> list[str]:
    return [PLAYER, *present_npcs(state)]


def _name(state: dict, who: str) -> str:
    return state["player"]["name"] if who == PLAYER else state["npcs"].get(who, {}).get("name", who)


def schema(scen: Scenario, state: dict) -> dict:
    stats = open_stats(scen, _fighting(scen, state))
    ps = parties(state)
    big = max((n for _, _, n in stats.values()), default=1)
    return {"type": "array", "maxItems": MAX_ROWS, "items": {"type": "object", "properties": {
        "who": {"type": "string", "enum": ps},
        "stat": {"type": "string", "enum": list(stats)},
        "toward": {"type": "string", "enum": ps},
        "delta": {"type": "integer", "minimum": -big, "maximum": big},
        "why": {"type": "string", "maxLength": 30}}, "required": ["who", "stat", "toward", "delta", "why"]}}


def rule(scen: Scenario, state: dict) -> str:
    stats = open_stats(scen, _fighting(scen, state))
    parts = []
    for sid, (g, sd, n) in stats.items():
        kind = "關係值，toward 填對象" if g == "relation" else {"attrs": "能力值", "skills": "技能", "status": "狀態"}[g]
        parts.append(f"{sid}（{sd.get('name', sid)}，{kind}，一次最多 ±{n}）")
    return ("adjust：剛發生的劇情明顯影響了人物時才列（被幫助、被冒犯、受到打擊、有所領悟），最多 "
            f"{MAX_ROWS} 筆，可調整的數值：{'；'.join(parts)}。who 是數值的主人（player 是主角），"
            "關係值是 who 對 toward 的感覺，其他數值 toward 填 who；delta 是增減（小事 ±1～2，重大轉折才用到上限），"
            "why 用一句話寫原因。只是平淡的對話、沒有明顯影響時給空陣列。")


def values_text(scen: Scenario, state: dict) -> str:
    """給回合後整理看的目前分級（不給數字）：主角與在場人物的開放數值。"""
    import game_relations as relations
    stats = open_stats(scen, _fighting(scen, state))
    lines = []
    for who in parties(state):
        cid = state["player"]["id"] if who == PLAYER else who
        h = state["player"] if who == PLAYER else state["npcs"][who]
        bits = []
        for sid, (g, sd, _) in stats.items():
            if g == "relation":
                for other in parties(state):
                    if other == who:
                        continue
                    oid = state["player"]["id"] if other == PLAYER else other
                    v = relations.get(scen, state, cid, oid).get(sid)
                    t = scen.tier_label(g, sid, v) if v is not None else None
                    if t:
                        bits.append(f"對{_name(state, other)}的{sd.get('name', sid)}「{t}」")
                continue
            v = (h.get(g, {}) if g in ("skills", "status") else h).get(sid)
            t = scen.tier_label(g, sid, v) if isinstance(v, (int, float)) else None
            if t:
                bits.append(f"{sd.get('name', sid)}「{t}」")
        if bits:
            lines.append(f"{_name(state, who)}：" + "、".join(bits))
    return "；".join(lines)


def _path(state: dict, g: str, sid: str, who: str, toward: str) -> str:
    if g == "relation":
        return f"rel.{who}.{toward}.{sid}"
    root = "player" if who == PLAYER else f"npcs.{who}"
    return f"{root}.{g}.{sid}" if g in ("skills", "status") else f"{root}.{sid}"


def apply(scen: Scenario, state: dict, rows, rng=None) -> tuple[list[dict], list[str], list[dict]]:
    """套用通過檢查的調整。回傳 (套用的 [{who, stat, delta, why, text}], 沒套用的原因, deltas)。"""
    import game_rules as rules
    stats = open_stats(scen, _fighting(scen, state))
    ps = set(parties(state))
    rng = rng or random.Random(0)
    done, rejected, deltas, seen = [], [], [], set()
    for r in (rows or [])[:MAX_ROWS]:
        if not isinstance(r, dict):
            continue
        who, sid, toward, delta = r.get("who"), r.get("stat"), r.get("toward") or r.get("who"), r.get("delta")
        why = str(r.get("why") or "").strip()[:30]
        if sid not in stats or not (isinstance(delta, int) and not isinstance(delta, bool)) or delta == 0:
            continue
        g, sd, n = stats[sid]
        label = sd.get("name", sid)
        if who not in ps or (g == "relation" and (toward not in ps or toward == who)):
            rejected.append(f"{label}的調整對象不在場，沒有套用")
            continue
        key = (who, sid, toward if g == "relation" else who)
        if key in seen:
            continue
        seen.add(key)
        delta = max(-n, min(n, delta))
        mine: list[dict] = []
        try:
            rules.apply_effects(scen, state, build_ctx(scen, state), {_path(state, g, sid, who, toward): delta},
                                rng, mine, "AI 調整")
        except rules.RuleError as e:
            rejected.append(f"{label}的調整沒有套用（{e}）")
            continue
        if not mine:
            continue   # 已經在上下限
        d = mine[-1]
        real = d["after"] - d["before"] if isinstance(d["after"], (int, float)) else delta
        whose = f"{_name(state, who)}對{_name(state, toward)}的" if g == "relation" else f"{_name(state, who)}的"
        text = f"{whose}{label} {real:+d}" + (f"（{why}）" if why else "")
        done.append({"who": who, "stat": sid, "toward": toward, "delta": real, "why": why, "text": text,
                     **({"hidden": True} if sd.get("hidden") else {})})   # 隱藏的數值不顯示在畫面上
        deltas += mine
    return done, rejected, deltas


def narrator_note(scen: Scenario) -> str:
    """告訴說書人哪些數值會依劇情調整（只給名稱）。"""
    names = [sd.get("name", sid) for sid, (_, sd, _) in open_stats(scen).items()]
    return "、".join(names)


# === 手動拋接：網頁版 AI 在回覆後面附【數值】區塊 ===

RELAY_REQUEST = "劇情明顯影響人物時，每行一筆：「誰：數值 +N（原因）」，關係值寫「誰→對象：數值 +N（原因）」。都沒有就寫「無」"


def parse_relay(scen: Scenario, state: dict, text: str) -> list[dict]:
    """【數值】區塊 → [{who, stat, toward, delta, why}]（對不上的那一行略過）。"""
    import re
    stats = open_stats(scen, _fighting(scen, state))
    by_name = {sd.get("name", sid): sid for sid, (_, sd, _) in stats.items()} | {sid: sid for sid in stats}
    who_of = {state["player"]["name"]: PLAYER, "主角": PLAYER, "我": PLAYER}
    who_of |= {state["npcs"][c]["name"]: c for c in present_npcs(state)} | {c: c for c in present_npcs(state)}
    rows = []
    for line in str(text or "").splitlines():
        m = re.match(r"\s*[-・*]?\s*(.+?)\s*(?:(?:→|->)\s*(.+?)\s*)?[：:]\s*(.+?)\s*([+＋\-－]\s*\d+)\s*(?:[（(](.*?)[）)])?\s*$",
                     line)
        if not m:
            continue
        who, toward, name, n, why = m.groups()
        if who not in who_of or name not in by_name or (toward and toward not in who_of):
            continue
        delta = int(n.replace("＋", "+").replace("－", "-").replace(" ", ""))
        rows.append({"who": who_of[who], "stat": by_name[name], "toward": who_of[toward] if toward else who_of[who],
                     "delta": delta, "why": why or ""})
    return rows
