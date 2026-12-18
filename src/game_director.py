"""敘事導演（0.13.0，從 Myriad 移植）：玩家沒有推動劇情時，依機率安排一個突發事件。

停滯判定只看程式狀態（沒有新人物、沒換地點、伏筆沒推進、數值沒變），記在 state["director"]：
{"quiet": 連續停滯的回合數, "last_event": 上次安排事件的回合, "recent": 最近安排的事件（事件 id 或牌的類型）,
 "seed": 這一局的亂數種子（開新局時決定；亂數用 seed 加回合數，結果可以重現）}

安排的事件優先從世界的導演事件（events 寫了 weight 的）依權重抽選，候選由 game_rules.director_events
判定（when 成立、once、cooldown、at）；挑不到時用 default_director.py 的通用牌當說書人的寫作指示。
"""
import random

import sys_appinfo as appinfo
from game_scenario import director_settings


def data() -> dict:
    if "_data" not in globals():
        globals()["_data"] = appinfo.read_pydata(appinfo.SRC / "default_director.py")
    return globals()["_data"]


def pacing(scen) -> dict:
    p = data()["pacing"]
    return p.get(director_settings(scen)["pacing"]) or p["中"]


def rng_for(state: dict, turn: int) -> random.Random:
    return random.Random(f"{state.get('director', {}).get('seed', 0)}:{turn}")


def due(scen, state: dict) -> bool:
    """下一回合是不是該考慮安排事件（停滯夠久或太久沒事件）。開場不安排。"""
    if not director_settings(scen)["enabled"] or state["turn"] < 1:
        return False
    d, rule = state.get("director") or {}, pacing(scen)
    nxt = state["turn"] + 1
    return d.get("quiet", 0) >= rule["quiet_threshold"] or nxt - d.get("last_event", 0) > rule["max_gap"]


def decide(scen, state: dict, candidates: list[dict]) -> dict | None:
    """決定下一回合（state["turn"] + 1）要不要安排事件。candidates：目前可抽的導演事件（game_rules.director_events）。
    回傳 {"kind": "event", "id", "name"}、{"kind": "card", "type", "text"} 或 None。"""
    if not due(scen, state):
        return None
    rng = rng_for(state, state["turn"] + 1)
    if rng.random() >= pacing(scen)["probability"]:
        return None
    recent = set((state.get("director") or {}).get("recent", [])[-3:])
    if candidates:
        pool = [e for e in candidates if e["id"] not in recent] or candidates
        ev = rng.choices(pool, weights=[float(e["weight"]) for e in pool])[0]
        return {"kind": "event", "id": ev["id"], "name": ev.get("name", ev["id"])}
    cards = data()["cards"]
    pool = [c for c in cards if c["type"] not in recent] or cards
    c = rng.choice(pool)
    return {"kind": "card", "type": c["type"], "text": c["text"]}


def instruction(pick: dict | None) -> str | None:
    """給說書人的導演指令（只有通用牌需要；世界事件由規則觸發，事實已經在本回合結果裡）。"""
    if not pick or pick["kind"] != "card":
        return None
    return (f"【導演安排】本回合安排一個突發狀況（{pick['type']}）：{pick['text']}。"
            "自然地接在主角的行動之後；只寫局面與消息，不要替主角決定反應，也不要寫出數值的變化。")


def update(state: dict, turn: int, *, moved: bool, new_chars: bool, progressed: bool, changed: bool,
           pick: dict | None) -> None:
    """回合結束後更新停滯計數。pick：這一回合導演安排的事件。"""
    d = state.setdefault("director", {"quiet": 0, "last_event": 0, "recent": []})
    if pick:
        d["last_event"] = turn
        d["recent"] = (d.get("recent", []) + [pick.get("id") or pick.get("type")])[-5:]
    d["quiet"] = 0 if (moved or new_chars or progressed or changed or pick) else d.get("quiet", 0) + 1
