"""任務：劇本（或世界）定義任務，由程式判定進度；說書人只拿到結果（接下、進展、完成、失敗、期限將至）。

quests.json（世界）與 scn_<劇本>__quests.json（劇本專屬，同 id 取代世界的）：
[
    {"name": "龍鱗盾", "desc": "巴林答應替你打一面盾，但要先找到材料", "giver": "巴林",
     "hidden": false, "start": "flags.聽說龍鱗",
     "stages": [
         {"type": "reach", "location": "灰燼荒原", "text": "到灰燼荒原找龍鱗"},
         {"type": "deliver", "item": "龍鱗", "npc": "巴林"}
     ],
     "deadline": {"time": 12}, "fail_when": "not npcs.巴林.alive",
     "effects": {"inv.龍鱗盾": 1}, "fact": "巴林把打好的龍鱗盾交給了{player.name}",
     "fail_effects": {"npc.信任": -10}, "fail_fact": "..."}
]
- name 必填、id 選填。desc 是任務說明（玩家與說書人都看得到）。giver 是委託人（人物 id，選填）。
- start：沒寫＝開局就進行中；運算式＝條件成立的那一回合接下；false＝不會自己開始，由玩家接下或用效果接下
  （"quests.<任務>": "start"）。
- 接任務的地方（0.13.0）：start 是 false 的任務，玩家可以在 board（地點 id 或環境物 id：到那個地點、或點那個環境物
  「查看委託」）或委託人 giver 在場時（點人物「委託」）接下，下一回合開始時生效。兩個都沒寫就只能用效果接下。
  AI 新增的任務掛在委託人身上；沒有委託人時掛在當時地點的布告欄（有任務用它當 board 的環境物），再沒有就是那個地點。
- hidden：true 時接下之前玩家完全看不到（布告欄、委託人那裡也不列）。
- stages：依序完成的階段。玩家只看得到已完成的階段與目前的階段，後面的不顯示。每個階段寫「類型＋對象」
  （程式依類型判定），when 是選填的額外條件（運算式，和類型的條件同時成立才算完成）：
    reach     location           到達地點
    deliver   item、npc、count?   把物品交給人物（用內建行動「贈送」，每次一件，累計到 count，預設 1）
    talk      npc                和人物交談（這一回合的行動以這個人物為對象）
    defeat    enemy、count? 或 npc  擊敗敵人範本（累計 count 個，預設 1）或擊敗具名人物
    relation  npc、stat、tier 或 value   人物對主角的關係值達到某個分級（tier）或數值（value）
    time      slot               等到某個時段（時間經過那個時段的開頭）
    custom    when（必填）        只看 when；text 必填
  text 是給玩家與說書人看的目標說明（沒寫時依類型產生；custom 必填）。effects、fact 是完成這個階段時的效果與事實。
- deadline：期限，從接下任務起算，寫法同行動的耗時（{"time": 時段數, "ticks": 刻度數}）。剩下四分之一時告訴說書人
  安排催促；到期就失敗。fail_when：條件成立時失敗（例如委託人死了）。
- effects、fact：全部完成時的獎勵與事實。fail_effects、fail_fact：失敗時（含到期、fail_when、玩家放棄）。
- 玩家可以放棄進行中的任務（下一回合開始時生效），等同失敗並套用 fail_effects。

運算式：quests.<任務>.status 是 "pending"（尚未接下）、"active"、"done"、"failed"；quests.<任務>.stage 是已完成的階段數。
效果：quests.<任務> 寫 "start"（接下）、"next"（完成目前階段）、"done"（直接完成）、"fail"（失敗）。

state["quests"] = {任務 id: {"status", "stage", "deadline": 刻度或 None, "warned", "base", "progress", "fresh"}}；
state["kills"] = {敵人範本或人物 id: 累計擊敗數}（defeat 用）；state["abandons"]、state["accepts"] = [任務 id]
（下一回合開始時放棄、接下）。
回合裁定期間的暫存 state["_quests"]（resolve 結束時移除）：效果造成的任務事實，以及這一回合的交談、交付紀錄。
"""
from collections.abc import Mapping

from game_scenario import (LASTS_KEYS, Scenario, _check_expr, _check_id_list, _check_outcome, _Guard, check_duration,
                           check_keys)
from game_state import build_ctx, lasts_ticks, now_ticks

QUEST_KEYS = ("id", "name", "desc", "giver", "board", "hidden", "start", "stages", "deadline", "fail_when",
              "effects", "fact", "fail_effects", "fail_fact")
STAGE_TYPES = {   # 類型 -> (必填欄位, 選填欄位)
    "reach": (("location",), ()),
    "deliver": (("item", "npc"), ("count",)),
    "talk": (("npc",), ()),
    "defeat": ((), ("enemy", "npc", "count")),
    "relation": (("npc", "stat"), ("tier", "value")),
    "time": (("slot",), ()),
    "custom": ((), ()),
}
TYPE_LABEL = {"reach": "到達地點", "deliver": "交付物品給人物", "talk": "和人物交談", "defeat": "擊敗敵人",
              "relation": "關係達到分級", "time": "等到某個時段", "custom": "自訂條件"}
STAGE_COMMON = ("type", "text", "when", "effects", "fact")
STATUS_LABEL = {"pending": "可接", "active": "進行中", "done": "已完成", "failed": "失敗"}
TMP = "_quests"


def _rules():
    import game_rules   # game_rules 也 import 本模組（延後 import 避免循環）
    return game_rules


def tmp(state: dict) -> dict:
    return state.setdefault(TMP, {"facts": [], "talked": [], "given": []})


def by_id(scen: Scenario) -> dict[str, dict]:
    return {q["id"]: q for q in scen.quests}


# === 狀態 ===

def _entry(status: str) -> dict:
    return {"status": status, "stage": 0, "deadline": None, "warned": False, "base": 0, "progress": 0, "fresh": False}


def initial(scen: Scenario) -> dict:
    """開局的任務狀態（沒寫 start 或 start 為 true 的任務開局就進行中，期限在 activate_opening 設定）。"""
    return {q["id"]: _entry("active" if q.get("start", True) is True else "pending") for q in scen.quests}


def activate_opening(scen: Scenario, state: dict, rng) -> None:
    """開局就進行中的任務：設定期限與第一個階段的起點（new_state 最後呼叫）。"""
    for q in scen.quests:
        st = state["quests"].get(q["id"])
        if st and st["status"] == "active":
            _begin(scen, state, q, st, rng)
            st["fresh"] = False


def reconcile(scen: Scenario, state: dict) -> None:
    """讀檔時對齊目前的任務定義：刪掉的移除、新加的補上（新加的開局任務直接進行中，不設期限）。"""
    qs = state.setdefault("quests", {})
    known = by_id(scen)
    for qid in [k for k in qs if k not in known]:
        del qs[qid]
    for qid, q in known.items():
        if qid not in qs:
            qs[qid] = _entry("active" if q.get("start", True) is True else "pending")
        st = qs[qid]
        if st["stage"] > len(q["stages"]):
            st["stage"] = len(q["stages"])
        if st["status"] == "active" and st["stage"] >= len(q["stages"]):
            st["stage"] = len(q["stages"]) - 1
    state.setdefault("kills", {})
    state.setdefault("abandons", [])
    state.setdefault("accepts", [])


def _begin(scen: Scenario, state: dict, q: dict, st: dict, rng) -> None:
    """接下任務：設定期限，進入第一個階段。"""
    st.update(status="active", stage=0, warned=False)
    st["deadline"] = None
    if q.get("deadline"):
        ticks = lasts_ticks(scen, {"lasts": q["deadline"]}, build_ctx(scen, state), rng)
        if ticks:
            st["deadline"] = now_ticks(scen, state) + ticks
            st["span"] = ticks
    _enter_stage(state, q, st)


def _enter_stage(state: dict, q: dict, st: dict) -> None:
    st["progress"] = 0
    st["fresh"] = True   # 這一回合剛變成目前階段：不算這一回合的交談、交付、時段
    if st["stage"] < len(q["stages"]):
        s = q["stages"][st["stage"]]
        key = s.get("enemy") or (s.get("npc") if s.get("type") == "defeat" else None)
        st["base"] = state.get("kills", {}).get(key, 0) if key else 0


# === 文字 ===

def _name_of(scen: Scenario, state: dict, cid: str) -> str:
    if cid == state["player"]["id"]:
        return state["player"]["name"]
    return state["npcs"].get(cid, {}).get("name") or scen.characters.get(cid, {}).get("name", cid)


def stage_text(scen: Scenario, state: dict, stage: dict) -> str:
    """階段的目標說明：寫了 text 用 text，沒寫時依類型產生。"""
    if stage.get("text"):
        return stage["text"]
    t = stage.get("type", "custom")
    cat = {it["id"]: it["name"] for it in scen.items}
    n = stage.get("count", 1)
    times = f"×{n}" if isinstance(n, int) and n > 1 else ""
    if t == "reach":
        return f"前往{scen.locations.get(stage['location'], {}).get('name', stage['location'])}"
    if t == "deliver":
        return f"把{cat.get(stage['item'], stage['item'])}{times}交給{_name_of(scen, state, stage['npc'])}"
    if t == "talk":
        return f"和{_name_of(scen, state, stage['npc'])}談談"
    if t == "defeat":
        if stage.get("npc"):
            return f"擊敗{_name_of(scen, state, stage['npc'])}"
        return f"擊敗{scen.enemies.get(stage['enemy'], {}).get('name', stage['enemy'])}{times}"
    if t == "relation":
        sd = scen.relation_defs.get(stage["stat"], {})
        goal = f"「{stage['tier']}」" if "tier" in stage else f"{stage['value']} 以上"
        return f"讓{_name_of(scen, state, stage['npc'])}對你的{sd.get('name', stage['stat'])}達到{goal}"
    if t == "time":
        return f"等到{stage['slot']}"
    return ""


def remaining_text(scen: Scenario, ticks: int) -> str:
    cal = scen.calendar
    per_day = cal.per_slot * cal.slots
    if ticks >= per_day:
        return f"約 {round(ticks / per_day)} 天"
    slots = max(1, round(ticks / cal.per_slot))
    return f"約 {slots} 個時段"


def _render(scen: Scenario, state: dict, text: str, rng, where: str) -> str:
    return _rules()._render(text, build_ctx(scen, state), rng, where)


def _say(state: dict, text: str, keep: bool = False, scen: Scenario | None = None) -> None:
    tmp(state)["facts"].append(text)
    if keep and scen is not None:
        _rules().chronicle(scen, state, text)


# === 狀態轉換 ===

def set_status(scen: Scenario, state: dict, qid: str, value: str, rng, deltas: list[dict]) -> None:
    """效果 quests.<任務> 的值：start、next、done、fail。事實記在暫存，回合結尾由 update 交出去。"""
    q = by_id(scen)[qid]
    st = state["quests"].setdefault(qid, _entry("pending"))
    if value == "start":
        if st["status"] == "pending":
            _start(scen, state, q, st, rng)
    elif st["status"] != "active":
        return
    elif value == "next":
        _complete_stage(scen, state, q, st, rng, deltas)
    elif value == "done":
        _finish(scen, state, q, st, rng, deltas)
    elif value == "fail":
        _fail(scen, state, q, st, rng, deltas)


def _start(scen: Scenario, state: dict, q: dict, st: dict, rng) -> None:
    _begin(scen, state, q, st, rng)
    p = state["player"]["name"]
    goal = stage_text(scen, state, q["stages"][0])
    text = f"{p}接下了任務「{q['name']}」" + (f"：{q['desc']}" if q.get("desc") else "")
    _say(state, text, True, scen)
    if goal:
        _say(state, f"任務「{q['name']}」的目標：{goal}")
    if st["deadline"] is not None:
        _say(state, f"任務「{q['name']}」有期限：{remaining_text(scen, st['span'])}內要完成")


def _complete_stage(scen: Scenario, state: dict, q: dict, st: dict, rng, deltas: list[dict]) -> None:
    R = _rules()
    stage = q["stages"][st["stage"]]
    where = f"任務「{q['name']}」的第 {st['stage'] + 1} 個階段"
    ctx = build_ctx(scen, state)
    R.apply_effects(scen, state, ctx, stage.get("effects", {}), rng, deltas, where)
    if stage.get("fact"):
        _say(state, _render(scen, state, stage["fact"], rng, where))
    st["stage"] += 1
    if st["stage"] >= len(q["stages"]):
        _finish(scen, state, q, st, rng, deltas, stage_done=True)
        return
    _enter_stage(state, q, st)
    nxt = stage_text(scen, state, q["stages"][st["stage"]])
    _say(state, f"任務「{q['name']}」有了進展" + (f"，下一步：{nxt}" if nxt else ""))


def _finish(scen: Scenario, state: dict, q: dict, st: dict, rng, deltas: list[dict], stage_done: bool = False) -> None:
    R = _rules()
    st["status"] = "done"
    st["stage"] = len(q["stages"])
    where = f"任務「{q['name']}」的完成效果"
    R.apply_effects(scen, state, build_ctx(scen, state), q.get("effects", {}), rng, deltas, where)
    text = _render(scen, state, q["fact"], rng, where) if q.get("fact") else f"任務「{q['name']}」完成了"
    _say(state, text, True, scen)


def _fail(scen: Scenario, state: dict, q: dict, st: dict, rng, deltas: list[dict], why: str = "") -> None:
    R = _rules()
    st["status"] = "failed"
    where = f"任務「{q['name']}」的失敗效果"
    R.apply_effects(scen, state, build_ctx(scen, state), q.get("fail_effects", {}), rng, deltas, where)
    text = _render(scen, state, q["fail_fact"], rng, where) if q.get("fail_fact") else f"任務「{q['name']}」失敗了{why}"
    _say(state, text, True, scen)


# === 每回合判定 ===

def note_talk(state: dict, npc: str) -> None:
    tmp(state)["talked"].append(npc)


def note_give(state: dict, npc: str, item: str) -> None:
    tmp(state)["given"].append((npc, item))


def add_kill(state: dict, key: str) -> None:
    kills = state.setdefault("kills", {})
    kills[key] = kills.get(key, 0) + 1


def _threshold(scen: Scenario, stage: dict) -> float:
    if "value" in stage:
        return stage["value"]
    # AI 新增的任務只存在存檔，世界改過後關係值或分級可能已經不在：當作達不到，不讓回合出錯
    sd = scen.relation_defs.get(stage.get("stat")) or {}
    return next((v for v, label in sd.get("tiers", []) if label == stage.get("tier")), float("inf"))


def _stage_met(scen: Scenario, state: dict, q: dict, st: dict, stage: dict, crossed: list[str],
               with_events: bool, rng) -> bool:
    R = _rules()
    t = stage.get("type", "custom")
    T = tmp(state)
    if t == "deliver" and with_events:
        st["progress"] += sum(1 for npc, item in T["given"] if npc == stage["npc"] and item == stage["item"])
    if t == "reach":
        ok = state["location"] == stage["location"]
    elif t == "deliver":
        ok = st["progress"] >= stage.get("count", 1)
    elif t == "talk":
        ok = with_events and stage["npc"] in T["talked"]
    elif t == "defeat":
        if stage.get("npc"):
            npc = state["npcs"].get(stage["npc"], {})
            ok = state.get("kills", {}).get(stage["npc"], 0) > st["base"] or not npc.get("alive", True)
        else:
            ok = state.get("kills", {}).get(stage["enemy"], 0) - st["base"] >= stage.get("count", 1)
    elif t == "relation":
        import game_relations as relations
        if stage["npc"] not in state["npcs"]:
            return False
        v = relations.to_player(scen, state, stage["npc"]).get(stage["stat"], 0)
        ok = isinstance(v, (int, float)) and v >= _threshold(scen, stage)
    elif t == "time":
        ok = with_events and stage["slot"] in crossed
    else:
        ok = True
    if ok and stage.get("when"):
        ok = bool(R._eval(stage["when"], build_ctx(scen, state), rng,
                          f"任務「{q['name']}」第 {st['stage'] + 1} 個階段的 when"))
    return ok


def update(scen: Scenario, state: dict, rng, deltas: list[dict], crossed: list[str]) -> list[str]:
    """回合結尾（時間推進、事件之後）：接下條件成立的任務、判定階段、期限與失敗條件。回傳這一回合的任務事實
    （包含行動、事件效果造成的任務變化）。"""
    R = _rules()
    now = now_ticks(scen, state)
    for q in scen.quests:
        st = state["quests"].get(q["id"])
        if st is None:
            continue
        start = q.get("start", True)
        if st["status"] == "pending" and isinstance(start, str):
            if R._eval(start, build_ctx(scen, state), rng, f"任務「{q['name']}」的 start"):
                _start(scen, state, q, st, rng)
        while st["status"] == "active" and st["stage"] < len(q["stages"]):
            with_events = not st["fresh"]   # 這一回合才變成目前階段的，不算這一回合的交談、交付、時段
            if not _stage_met(scen, state, q, st, q["stages"][st["stage"]], crossed, with_events, rng):
                break
            _complete_stage(scen, state, q, st, rng, deltas)
        if st["status"] != "active":
            continue
        if q.get("fail_when") and R._eval(q["fail_when"], build_ctx(scen, state), rng, f"任務「{q['name']}」的 fail_when"):
            _fail(scen, state, q, st, rng, deltas)
        elif st["deadline"] is not None and now >= st["deadline"]:
            _fail(scen, state, q, st, rng, deltas, "（期限已過）")
        elif st["deadline"] is not None and not st["warned"] and st["deadline"] - now <= st.get("span", 0) / 4:
            st["warned"] = True
            _say(state, f"任務「{q['name']}」的期限快到了（只剩{remaining_text(scen, st['deadline'] - now)}），"
                        "請在敘事中安排人物催促，或讓主角感到時間緊迫")
    for st in state.get("quests", {}).values():
        st["fresh"] = False
    T = tmp(state)
    out, T["facts"] = T["facts"], []
    return out


def abandon(scen: Scenario, state: dict, qid: str) -> None:
    """玩家放棄任務：下一回合開始時生效（送出前可以取消）。"""
    st = state.get("quests", {}).get(qid)
    if st is None or st["status"] != "active":
        raise ValueError(f"「{qid}」不是進行中的任務")
    q = state.setdefault("abandons", [])
    if qid not in q:
        q.append(qid)


def offerable(scen: Scenario, state: dict, q: dict) -> bool:
    """還沒接下、不是隱藏的委託（start 是 false，而且寫了 board 或 giver）。"""
    st = state.get("quests", {}).get(q["id"])
    return (st is not None and st["status"] == "pending" and not q.get("hidden") and q.get("start", True) is False
            and bool(q.get("board") or q.get("giver")))


def where_offered(scen: Scenario, state: dict, q: dict) -> list[str]:
    """主角現在可以從哪裡接這個委託：["here"]（board 是目前地點）、["object:<id>"]（board 是這裡看得到的環境物）、
    ["npc:<id>"]（委託人在場）；不在這裡接不到時是空的。"""
    if not offerable(scen, state, q):
        return []
    from game_geo import visible_objects
    from game_state import present_npcs
    out = []
    b = q.get("board")
    if b and b == state["location"]:
        out.append("here")
    elif b and b in visible_objects(scen, state, build_ctx(scen, state)):
        out.append(f"object:{b}")
    g = q.get("giver")
    if g and g in present_npcs(state):
        out.append(f"npc:{g}")
    return out


def offers_at(scen: Scenario, state: dict, ref: str) -> list[dict]:
    """在 ref（"here"、"object:<id>"、"npc:<id>"）可以接的委託。"""
    return [q for q in scen.quests if ref in where_offered(scen, state, q)]


def board_for_ai(scen: Scenario, state: dict) -> str:
    """AI 新增的任務沒有委託人時掛在哪裡：目前地點的布告欄（有任務用它當 board 的環境物），沒有就是這個地點。"""
    boards = {q.get("board") for q in scen.quests}
    here = scen.locations[state["location"]].get("objects") or []
    return next((o["id"] for o in here if o.get("id") in boards), state["location"])


def accept(scen: Scenario, state: dict, qid: str) -> None:
    """玩家在布告欄或委託人那裡接下委託：下一回合開始時生效（送出前可以取消）。"""
    q = by_id(scen).get(qid)
    if q is None or not offerable(scen, state, q):
        raise ValueError(f"「{qid}」不是可以接下的任務")
    if not where_offered(scen, state, q):
        raise ValueError(f"「{q['name']}」要到布告欄或委託人那裡才能接")
    lst = state.setdefault("accepts", [])
    if qid not in lst:
        lst.append(qid)


def cancel_accept(state: dict, qid: str) -> None:
    state["accepts"] = [x for x in state.get("accepts", []) if x != qid]


def cancel_abandon(state: dict, qid: str) -> None:
    state["abandons"] = [x for x in state.get("abandons", []) if x != qid]


def process_abandons(scen: Scenario, state: dict, rng, deltas: list[dict]) -> None:
    """回合開始時處理玩家放棄的任務：等同失敗（事實記在暫存，回合結尾交出去）。"""
    known = by_id(scen)
    for qid in state.get("abandons", []):
        st = state["quests"].get(qid)
        if qid in known and st and st["status"] == "active":
            _say(state, f"{state['player']['name']}放棄了任務「{known[qid]['name']}」")
            _fail(scen, state, known[qid], st, rng, deltas, "（主角放棄了）")
    state["abandons"] = []
    for qid in state.get("accepts", []):
        st = state["quests"].get(qid)
        if qid in known and st and st["status"] == "pending":
            _start(scen, state, known[qid], st, rng)
    state["accepts"] = []


# === 給畫面、說書人、運算式 ===

def visible(scen: Scenario, state: dict) -> list[dict]:
    """任務面板：接下的任務 [{id, name, desc, giver, status, status_label, stages: [{text, done}], deadline, abandoning,
    accepting}]。還沒接下的委託只列「已按了接下、下一回合生效」的（可以取消）；可接的委託在布告欄、委託人那裡看（offers）。
    階段只列已完成的與目前的。"""
    out = []
    now = now_ticks(scen, state)
    for q in scen.quests:
        st = state.get("quests", {}).get(q["id"])
        if st is None or (st["status"] == "pending" and q["id"] not in state.get("accepts", [])):
            continue
        shown = [] if st["status"] == "pending" else q["stages"][:st["stage"] + 1]
        stages = [{"text": stage_text(scen, state, s), "done": i < st["stage"]} for i, s in enumerate(shown)]
        dl = st["deadline"]
        out.append({"id": q["id"], "name": q["name"], "desc": q.get("desc", ""),
                    "giver": _name_of(scen, state, q["giver"]) if q.get("giver") else "",
                    "status": st["status"], "status_label": STATUS_LABEL[st["status"]], "stages": stages,
                    "deadline": remaining_text(scen, dl - now) if dl is not None and st["status"] == "active" and dl > now
                    else "",
                    "abandoning": q["id"] in state.get("abandons", []),
                    "accepting": q["id"] in state.get("accepts", [])})
    return out


def offers(scen: Scenario, state: dict) -> list[dict]:
    """這裡接得到的委託（0.13.0，給「查看委託」）：[{id, name, desc, giver, where: [ref], accepting}]；
    where 是可以接的地方（"here"、"object:<id>"、"npc:<id>"）。"""
    out = []
    for q in scen.quests:
        where = where_offered(scen, state, q)
        if where:
            out.append({"id": q["id"], "name": q["name"], "desc": q.get("desc", ""),
                        "giver": _name_of(scen, state, q["giver"]) if q.get("giver") else "",
                        "where": where, "accepting": q["id"] in state.get("accepts", [])})
    return out


def narrator_text(scen: Scenario, state: dict) -> str:
    """給說書人的進行中任務：「龍鱗盾（目前目標：到灰燼荒原找龍鱗；期限約 2 天）」。"""
    now = now_ticks(scen, state)
    parts = []
    for q in scen.quests:
        st = state.get("quests", {}).get(q["id"])
        if not st or st["status"] != "active" or st["stage"] >= len(q["stages"]):
            continue
        extra = [f"目前目標：{stage_text(scen, state, q['stages'][st['stage']])}"]
        if st["deadline"] is not None:
            extra.append(f"期限{remaining_text(scen, max(st['deadline'] - now, 0))}")
        parts.append(f"{q['name']}（{'；'.join(extra)}）")
    return "、".join(parts)


class QuestsView(Mapping):
    """運算式的 quests.<任務>：{"status", "stage"}。"""

    def __init__(self, scen: Scenario, state: dict):
        self.ids = [q["id"] for q in scen.quests]
        self.qs = state.get("quests", {})

    def __getitem__(self, key):
        if key not in self.ids:
            raise KeyError(key)
        st = self.qs.get(key) or _entry("pending")
        return {"status": st["status"], "stage": st["stage"]}

    def __iter__(self):
        return iter(self.ids)

    def __len__(self):
        return len(self.ids)


# === 驗證 ===

def validate(scen: Scenario, errors: list[str]) -> None:
    for q in scen.quests:
        where = f"任務「{q['name']}」"
        with _Guard(errors, where, ("quest", q["id"]), scen):
            _check_quest(scen, q, where, errors)


def _check_quest(scen: Scenario, q: dict, where: str, e: list[str]) -> None:
    check_keys(q, QUEST_KEYS, where, e)
    for k in ("desc", "fact", "fail_fact"):
        if k in q and not isinstance(q[k], str):
            e.append(f"{where}：{k} 必須是文字")
    if "hidden" in q and not isinstance(q["hidden"], bool):
        e.append(f"{where}：hidden 必須是 true 或 false")
    if "giver" in q and q["giver"] not in scen.characters:
        e.append(f"{where}：giver（委託人）「{q['giver']}」不是出場人物")
    if "board" in q and q["board"] not in scen.locations and q["board"] not in scen.objects:
        e.append(f"{where}：board（接任務的地方）「{q['board']}」不是地點或環境物")
    start = q.get("start", True)
    if isinstance(start, str):
        _check_expr(start, f"{where} 的 start", e)
    elif not isinstance(start, bool):
        e.append(f"{where}：start 必須是運算式、true（開局就進行中，預設）或 false（只能用效果接下）")
    stages = q.get("stages")
    if not (isinstance(stages, list) and stages):
        e.append(f"{where}：stages（階段）至少要有一個")
        stages = []
    for i, s in enumerate(stages):
        _check_stage(scen, s, f"{where} 的第 {i + 1} 個階段", e)
    if "deadline" in q:
        d = q["deadline"]
        if not (isinstance(d, dict) and d and set(d) <= set(LASTS_KEYS)):
            e.append(f"{where}：deadline（期限）必須是 {{\"time\": 時段數, \"ticks\": 刻度數}}")
        else:
            check_duration(d, f"{where} 的 deadline", e)
    if "fail_when" in q:
        _check_expr(q["fail_when"], f"{where} 的 fail_when", e)
    _check_outcome(scen, q, where, e)
    _check_outcome(scen, {"effects": q.get("fail_effects", {}), "fact": q.get("fail_fact", "")},
                   f"{where} 的失敗", e)


def _check_stage(scen: Scenario, s, where: str, e: list[str]) -> None:
    if not isinstance(s, dict):
        e.append(f"{where}：必須是物件")
        return
    t = s.get("type", "custom")
    if t not in STAGE_TYPES:
        e.append(f"{where}：type 必須是 {'、'.join(f'{k}（{v}）' for k, v in TYPE_LABEL.items())} 之一")
        return
    need, opt = STAGE_TYPES[t]
    check_keys(s, STAGE_COMMON + need + opt, f"{where}（{TYPE_LABEL[t]}）", e)
    for k in need:
        if k not in s:
            e.append(f"{where}：{TYPE_LABEL[t]}要寫 {k}")
    if t == "custom" and not (s.get("when") and s.get("text")):
        e.append(f"{where}：自訂條件的階段要寫 when（條件）與 text（目標說明）")
    if "text" in s and not isinstance(s["text"], str):
        e.append(f"{where}：text 必須是文字")
    if "location" in s and s["location"] not in scen.locations:
        e.append(f"{where}：沒有地點「{s['location']}」")
    if "item" in s and s["item"] not in {it["id"] for it in scen.items}:
        e.append(f"{where}：沒有物品「{s['item']}」")
    if "npc" in s and s["npc"] not in scen.characters:
        e.append(f"{where}：「{s['npc']}」不是出場人物")
    if "count" in s and not (isinstance(s["count"], int) and not isinstance(s["count"], bool) and s["count"] >= 1):
        e.append(f"{where}：count 必須是 1 以上的整數")
    if t == "defeat":
        if ("enemy" in s) == ("npc" in s):
            e.append(f"{where}：擊敗敵人要寫 enemy（敵人範本）或 npc（具名人物）其中一個")
        if "enemy" in s:
            _check_id_list([s["enemy"]], scen.enemies, "敵人範本", where, e)
        if "npc" in s and "count" in s:
            e.append(f"{where}：擊敗具名人物不用寫 count")
    if t == "relation" and "stat" in s:
        sd = scen.relation_defs.get(s["stat"])
        if sd is None:
            e.append(f"{where}：「{s['stat']}」不是 sheet.relation 定義的關係值")
        elif ("tier" in s) == ("value" in s):
            e.append(f"{where}：關係達到分級要寫 tier（分級名稱）或 value（數值）其中一個")
        elif "tier" in s and s["tier"] not in [label for _, label in sd.get("tiers", [])]:
            e.append(f"{where}：關係值「{s['stat']}」沒有分級「{s['tier']}」")
        elif "value" in s and not (isinstance(s["value"], (int, float)) and not isinstance(s["value"], bool)):
            e.append(f"{where}：value 必須是數字")
    if t == "time" and "slot" in s and s["slot"] not in scen.time_slots:
        e.append(f"{where}：「{s['slot']}」不在 time_slots 中")
    if "when" in s:
        _check_expr(s["when"], f"{where} 的 when", e)
    _check_outcome(scen, s, where, e)
