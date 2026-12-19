"""AI 排行程（0.14.1）：開了 AI 行程的人物（人物卡 schedule.ai，或世界 ai.schedule），每個遊戲日由 AI 排一次
各時段要去哪裡；本模組產生請求、檢查回應。呼叫 LLM 的是 Game（回合後整理之後，一天一次）。

- 排的是「下一個時段」所在的那一天、從那個時段到一天結束（目前這個時段不排，人物不會在剛寫完的敘事之後突然消失）。
- 只排創作者沒手寫的時段（休息日看 schedule.rest，平日看 schedule 的時段，見 game_state.written_slots）；
  手寫的、AI 沒排到的時段照舊用 default。
- AI 只能從地點清單挑 ID（或 away＝不在任何地點）；不存在、那個時段沒開放（地點的 open）的丟掉，由程式決定。
- 結果存在 state["plans"][人物] = {"day", "slots"}，跟著回合快照走（撤回、讀檔一起還原），reconcile 會清掉失效的地點。
"""
from game_scenario import Scenario
from game_state import ai_scheduled, location_open, now_ticks, written_slots

MAX_NPCS = 6       # 一次最多替幾個人排（其他人下一回合再排）
AWAY = "away"


def target(scen: Scenario, state: dict) -> tuple[int, int]:
    """要排的那一天與從哪個時段開始：下一個時段（目前是一天的最後一個時段時就是明天的第一個）。"""
    n = now_ticks(scen, state) // scen.calendar.per_slot + 1
    return divmod(n, scen.calendar.slots)


def due(scen: Scenario, state: dict) -> list[str]:
    """還沒排到目標那一天的人物（不含同行者、死者、AI 新增的人物）；不是配角的先排。"""
    day, _ = target(scen, state)
    party = set(state.get("party", []))
    plans = state.get("plans") or {}
    out = [cid for cid, n in state["npcs"].items()
           if cid in scen.characters and not cid.startswith("ai_") and cid not in party and n.get("alive", True)
           and ai_scheduled(scen, cid) and (plans.get(cid) or {}).get("day") != day]
    out.sort(key=lambda c: bool(scen.characters[c].get("minor")))
    return out[:MAX_NPCS]


def _slots(scen: Scenario, cid: str, day: int, start: int) -> list[str]:
    hand = written_slots(scen, cid, day)
    return [s for s in scen.time_slots[start:] if s not in hand]


def build_request(scen: Scenario, state: dict, cids: list[str]) -> tuple[list[dict], dict, dict] | None:
    """→ (messages, schema, {人物: [要排的時段]})；沒有要排的時段時回傳 None。"""
    from game_prompts import agenda_of   # game_prompts 依賴 game_state，延後 import
    day, start = target(scen, state)
    todo = {cid: _slots(scen, cid, day, start) for cid in cids}
    todo = {c: s for c, s in todo.items() if s}
    if not todo:
        return None
    cal = scen.calendar
    slots = [s for s in scen.time_slots[start:] if any(s in v for v in todo.values())]
    locs = list(scen.locations)
    closed = {lid: [s for s in slots if not location_open(scen, state, lid, day, scen.time_slots.index(s))] for lid in locs}
    loc_lines = []
    for lid in locs:
        loc = scen.locations[lid]
        note = "（全部時段都不開放，不要選）" if len(closed[lid]) == len(slots) else \
            f"（{'、'.join(closed[lid])}不開放）" if closed[lid] else ""
        loc_lines.append(f"- {lid}：{loc.get('name', lid)}{note}　{str(loc.get('desc', ''))[:40]}")
    h = cal.holiday(day)
    kind = ("休息日" if cal.is_rest(day) else "平日") if (cal.week or cal.holidays) else ""
    when = "、".join(x for x in (cal.weekday(day), kind, h and f"{h['name']}" + (f"（{h['desc']}）" if h["desc"] else "")) if x)
    people = []
    for cid, todo_slots in todo.items():
        c = scen.characters[cid]
        npc = state["npcs"][cid]
        ag = agenda_of(scen, state, cid) or {}
        fixed = written_slots(scen, cid, day)
        sched = c.get("schedule") or {}
        bits = [f"{npc['name']}（{cid}）：{c.get('brief', '')}"]
        if ag:
            bits.append("動機：" + "；".join(v for v in (ag.get("want"), ag.get("next")) if v))
        dflt = sched.get("default")
        if dflt in scen.locations:
            bits.append(f"平時在{scen.locations[dflt].get('name', dflt)}")
        if fixed:
            bits.append("已經排定：" + "、".join(f"{s}在{scen.locations.get(v, {}).get('name', v)}" for s, v in fixed.items()))
        bits.append("要排：" + "、".join(todo_slots))
        people.append("- " + "；".join(bits))
    ids = [*locs, AWAY]
    item = {"type": "object", "properties": {"npc": {"type": "string", "enum": list(todo)},
                                             **{s: {"type": "string", "enum": ids} for s in slots}},
            "required": ["npc", *slots]}
    schema = {"type": "object", "properties": {"plans": {"type": "array", "items": item, "maxItems": len(todo)}},
              "required": ["plans"]}
    system = ("你是互動小說的世界管理員，替不在主角身邊的人物安排今天的行程，只輸出 JSON。\n\n"
              f"【世界觀】\n{scen.meta.get('setting', '')[:800]}\n\n"
              "【規則】每位人物各一筆，npc 填人物 ID，每個時段填一個地點 ID；不在任何地點（外出、回家、離開這一帶）填 away。"
              "行程要符合人物的身分、動機與這一天的性質（休息日不用上班上學、假日可能去慶典），一天之中不要毫無理由地亂跑；"
              "只排「要排」的時段，其他時段照填平時的地點即可；不開放的地點不要選。")
    user = (f"【日子】{cal.text(day, scen.time_slots[start])}" + (f"（{when}）" if when else "") + "\n"
            f"【地點】\n" + "\n".join(loc_lines) + "\n\n【人物】\n" + "\n".join(people))
    return [{"role": "system", "content": system}, {"role": "user", "content": user}], schema, todo


def parse(scen: Scenario, state: dict, raw, todo: dict) -> tuple[dict, list[str]]:
    """回應 → ({人物: {"day", "slots"}}, 略過的說明)。只收要排的時段，地點要存在而且那個時段開放。"""
    day, _ = target(scen, state)
    out, notes = {}, []
    rows = raw.get("plans") if isinstance(raw, dict) else None
    for row in rows if isinstance(rows, list) else []:
        cid = row.get("npc") if isinstance(row, dict) else None
        if cid not in todo or cid in out:
            continue
        slots = {}
        for s in todo[cid]:
            lid = row.get(s)
            if lid == AWAY:
                slots[s] = AWAY
            elif lid in scen.locations:
                if location_open(scen, state, lid, day, scen.time_slots.index(s)):
                    slots[s] = lid
                else:
                    notes.append(f"{state['npcs'][cid]['name']}{s}排到「{scen.locations[lid].get('name', lid)}」，但那時不開放")
        out[cid] = {"day": day, "slots": slots}
    for cid in todo:   # 沒回應的人也記下這一天（照 default），避免每回合重問
        out.setdefault(cid, {"day": day, "slots": {}})
    return out, notes


def apply(state: dict, plans: dict) -> None:
    state.setdefault("plans", {}).update(plans)


def describe(scen: Scenario, state: dict, cid: str) -> str:
    """一位人物排好的行程（給開發主控台與測試看）。"""
    p = (state.get("plans") or {}).get(cid)
    if not p or not p.get("slots"):
        return ""
    return "、".join(f"{s}：{scen.locations.get(v, {}).get('name', '不在') if v != AWAY else '不在'}" for s, v in p["slots"].items())
