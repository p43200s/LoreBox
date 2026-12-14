"""戰鬥：雜兵、敵我分邊、招式、單回合全體結算、位階差與生死（world.json 的 combat，見 CREATOR_GUIDE「戰鬥」）。

和 game_rules 一樣不碰 LLM，結果完全由 (state, 行動, 亂數) 決定。game_rules 在回合裁定中呼叫這裡
（spawn 效果、玩家出招、回合結算、瀕死到期），這裡反過來用 game_rules 的運算式、檢定與效果套用。

戰鬥中的「單位」以 id 識別：主角與具名人物是人物 id，雜兵是「範本#序號」（例如 山賊#2，人物 id 不能有 #，不會撞名）。

state 裡的戰鬥資料：
- state["foes"] = {"山賊#1": {"id", "enemy": 範本, "name": "山賊甲", <能力值>…, "skills", "status", "factions",
  "out": None／"dead"／"fled"}}：spawn 時依範本複製；戰鬥結束時整批清除（大事記只留一句結果）。ref 是 "foe:山賊#1"。
- state["orders"] = {"<同行者>": {"move": 招式, "target": ref}}：下一回合的指揮（回合之間設定，用過即清除）。
- state["graveyard"] = [{"id", "name", "cause", "when", "location"}]：具名人物的死亡紀錄。
- 主角與具名人物的 "alive"：死亡後是 False，人物仍留在 state["npcs"]（運算式、事件、結局都會引用它）。
- state["mode"] 在戰鬥中另有 "withdrawn"（被撤離戰場的同行者）。
回合裁定期間的暫存 state["_combat"]（resolve 結束時移除）：facts（戰鬥事實）、fallen（這一回合剛倒下的人，
不再被選為目標）、cover（{被掩護者: 掩護者}）。
"""
import random

import game_quests as quests
import game_relations as relations
import game_trade as trade
from game_scenario import TIER_NAMES, Scenario
from game_state import _holder, build_ctx, present_npcs, refresh_npc_locations, time_text

ORDINALS = "甲乙丙丁戊己庚辛壬癸"
TMP = "_combat"
TIER_HINTS = {"碾壓": "我方實力遠勝，敵人不堪一擊", "優勢": "我方佔上風", "均衡": "雙方勢均力敵",
              "劣勢": "我方處於下風", "絕望": "敵人遠強於我方，硬拚凶多吉少"}
MOVE_ACTION = "_招式_"   # 主角的招式在戰鬥中展開成行動，id 是「_招式_<招式 id>」


def _rules():
    import game_rules   # game_rules 也 import 本模組（延後 import 避免循環）
    return game_rules


# === 基本查詢 ===

def active(scen: Scenario, state: dict) -> bool:
    """目前是不是在戰鬥（世界有 combat，而且目前的模式就是戰鬥模式）。"""
    c, m = scen.combat, state.get("mode")
    return bool(c and m and m["id"] == c["mode"])


def tmp(state: dict) -> dict:
    return state.setdefault(TMP, {"facts": [], "fallen": [], "cover": {}})


def is_foe(uid: str) -> bool:
    return "#" in uid


def unit(state: dict, uid: str) -> dict | None:
    """單位的資料（主角、具名人物或雜兵）。"""
    if uid == state["player"]["id"]:
        return state["player"]
    if uid in state["npcs"]:
        return state["npcs"][uid]
    return state.get("foes", {}).get(uid)


def view(scen: Scenario, state: dict, uid: str):
    """運算式用的單位（self、foe）：具名人物用 NpcView（可讀對主角的關係值），主角與雜兵直接用資料。"""
    return relations.NpcView(scen, state, uid) if uid in state["npcs"] else unit(state, uid)


def ref_of(state: dict, uid: str) -> str:
    if uid == state["player"]["id"]:
        return "self"
    return f"foe:{uid}" if is_foe(uid) else f"npc:{uid}"


def unit_of_ref(state: dict, ref: str) -> str | None:
    if ref == "self":
        return state["player"]["id"]
    kind, _, rid = str(ref).partition(":")
    return rid if kind in ("npc", "foe") and unit(state, rid) is not None else None


def name(state: dict, uid: str) -> str:
    h = unit(state, uid)
    return h["name"] if h else uid


def hp(scen: Scenario, state: dict, uid: str):
    return unit(state, uid)["status"].get(scen.combat["hp"], 0)


def hp_min(scen: Scenario) -> int:
    return scen.status_defs[scen.combat["hp"]].get("min", 0)


def dying(scen: Scenario, state: dict, uid: str) -> bool:
    d = scen.combat.get("dying")
    if not d or is_foe(uid):
        return False
    return unit(state, uid)["status"].get(d["status"]) == d["option"]


def alive(state: dict, uid: str) -> bool:
    h = unit(state, uid)
    if h is None:
        return False
    return h.get("out") is None if is_foe(uid) else h.get("alive", True)


def standing(scen: Scenario, state: dict, uid: str) -> bool:
    """還站著（活著、沒有瀕死、生命大於下限）。"""
    return alive(state, uid) and not dying(scen, state, uid) and hp(scen, state, uid) > hp_min(scen)


def moves_of(scen: Scenario, state: dict, uid: str) -> list[str]:
    if is_foe(uid):
        src = scen.enemies.get(unit(state, uid)["enemy"], {})
    else:
        src = scen.characters.get(uid, {})
    return [m for m in src.get("moves", []) if m in scen.moves]


# === 敵我 ===

def units(scen: Scenario, state: dict) -> list[str]:
    """參戰的單位：主角、在場的同行者、對手（模式的 with）、還在場上的雜兵；撤離戰場的除外。"""
    if not active(scen, state):
        return []
    here = set(present_npcs(state))
    mode = state["mode"]
    out = [state["player"]["id"]] + [c for c in state.get("party", []) if c in here]
    out += [w["id"] for w in mode.get("with", []) if w["id"] in here and w["id"] not in out]
    out += [f for f, h in state.get("foes", {}).items() if h.get("out") is None]
    gone = set(mode.get("withdrawn", []))
    return [u for u in out if u not in gone and alive(state, u)]


def side(scen: Scenario, state: dict, uid: str) -> str:
    """"ally"（主角這一邊）或 "enemy"：主角與同行者是己方，模式的對手是敵方；
    其他（雜兵）依陣營立場：對主角是盟友的站在主角這邊，其餘是敵方。"""
    pid = state["player"]["id"]
    if uid == pid or uid in state.get("party", []):
        return "ally"
    if any(w["id"] == uid for w in (state.get("mode") or {}).get("with", [])):
        return "enemy"
    return "ally" if relations.stance(scen, state, uid, pid) == "盟友" else "enemy"


def sides(scen: Scenario, state: dict) -> dict[str, list[str]]:
    out = {"ally": [], "enemy": []}
    for u in units(scen, state):
        out[side(scen, state, u)].append(u)
    return out


def enemy_refs(scen: Scenario, state: dict) -> list[str]:
    """主角可以攻擊的對象（行動 target 的 enemy）。"""
    return [ref_of(state, u) for u in sides(scen, state)["enemy"]]


def ally_refs(scen: Scenario, state: dict) -> list[str]:
    """主角身邊參戰的同伴（行動 target 的 ally，不含主角自己）。"""
    pid = state["player"]["id"]
    return [ref_of(state, u) for u in sides(scen, state)["ally"] if u != pid]


def foe_count(state: dict) -> int:
    """運算式的 foes.count：還在場上的雜兵數。"""
    return sum(1 for h in state.get("foes", {}).values() if h.get("out") is None)


# === 雜兵 ===

def _ordinal(i: int) -> str:
    return ORDINALS[i - 1] if i <= len(ORDINALS) else str(i)


def spawn(scen: Scenario, state: dict, ctx: dict, value: dict, rng: random.Random, where: str) -> None:
    """spawn 效果：依範本生成雜兵（名稱加上甲乙丙），還沒在戰鬥時進入戰鬥模式。"""
    R = _rules()
    foes = state.setdefault("foes", {})
    made = []
    for eid, n in value.items():
        count = int(R._eval(n, ctx, rng, f"{where} 的 {eid}")) if isinstance(n, str) else n
        tpl = scen.enemies[eid]
        last = max((int(f.split("#")[1]) for f, h in foes.items() if h["enemy"] == eid), default=0)
        for i in range(last + 1, last + 1 + max(0, count)):
            fid = f"{eid}#{i}"
            foes[fid] = {**_holder(scen, fid, tpl), "name": tpl["name"] + _ordinal(i), "enemy": eid, "out": None}
            made.append(foes[fid]["name"])
    if not made:
        return
    tmp(state)["facts"].append(f"{'、'.join(made)}出現在{scen.locations[state['location']]['name']}")
    if not active(scen, state):
        R.enter_mode(scen, state, scen.combat["mode"], [])


def end(scen: Scenario, state: dict) -> None:
    """戰鬥結束（模式退出）：雜兵整批清除，大事記只留一句結果；指揮佇列清空。"""
    foes = state.get("foes") or {}
    if foes:
        beaten, left = {}, {}
        for h in foes.values():
            tname = scen.enemies.get(h["enemy"], {}).get("name", h["enemy"])
            bucket = left if h.get("out") is None else beaten
            bucket[tname] = bucket.get(tname, 0) + 1
        parts = [f"擊退了{n}名{t}" for t, n in beaten.items()] + [f"從{n}名{t}手下脫身" for t, n in left.items()]
        _rules().chronicle(scen, state, f"{state['player']['name']}" + "，".join(parts))
    state["foes"] = {}
    state["orders"] = {}


# === 檢定與傷害 ===

def _ctx(scen: Scenario, state: dict, uid: str, target: str) -> dict:
    npc = target if target in state["npcs"] else None
    return {**build_ctx(scen, state, npc), "self": view(scen, state, uid), "foe": view(scen, state, target)}


def _status_path(state: dict, uid: str, sid: str) -> str:
    return f"player.status.{sid}" if uid == state["player"]["id"] else f"npcs.{uid}.status.{sid}"


def _set_hp(scen: Scenario, state: dict, uid: str, delta: int, ctx: dict, rng, deltas: list[dict], where: str) -> None:
    """改變生命：主角與具名人物走一般效果（上下限、on_min、交給說書人的變化）；雜兵直接改（照上下限）。"""
    R = _rules()
    hid = scen.combat["hp"]
    if not is_foe(uid):
        R.apply_effects(scen, state, ctx, {_status_path(state, uid, hid): delta}, rng, deltas, where)
        return
    h = unit(state, uid)
    sd = scen.status_defs[hid]
    lo, hi = sd.get("min"), sd.get("max")
    if isinstance(hi, str):
        hi = R._eval(hi, {**ctx, "self": h}, rng, f"{where} 的生命上限")
    v = h["status"].get(hid, 0) + delta
    if lo is not None:
        v = max(lo, v)
    if hi is not None:
        v = min(hi, v)
    h["status"][hid] = v


def _clear_dying(scen: Scenario, state: dict, uid: str, ctx: dict, rng, deltas: list[dict], where: str) -> None:
    d = scen.combat.get("dying")
    if d and dying(scen, state, uid):
        first = scen.status_defs[d["status"]]["options"][0]["name"]
        _rules().apply_effects(scen, state, ctx, {_status_path(state, uid, d["status"]): first}, rng, deltas, where)


def use_move(scen: Scenario, state: dict, uid: str, mid: str, target: str, rng: random.Random,
             deltas: list[dict], quiet: bool = False) -> dict:
    """單位 uid 對 target 使出招式 mid：命中檢定 → 傷害或治療 → 倒下、瀕死、死亡、逃走。
    quiet：不個別寫事實（超過敵方出手上限的，由呼叫端合併成一句）。回傳 {check, hit, damage, heal, target}。"""
    R = _rules()
    mv = scen.moves[mid]
    t = tmp(state)
    if mv.get("target", "foe") == "foe" and target in t["cover"] and standing(scen, state, t["cover"][target]):
        cover = t["cover"][target]   # 掩護：攻擊落到掩護者身上
        if not quiet:
            t["facts"].append(f"{name(state, cover)}挺身擋在{name(state, target)}前面")
        target = cover
    where = f"招式「{mv['name']}」"
    ctx = _ctx(scen, state, uid, target)
    check, hit, crit = None, True, False
    if "hit" in mv:
        check = R.run_check(scen, state, {"name": mv["name"], "check": mv["hit"], "crit": {}}, None, ctx, rng, where,
                            who=unit(state, uid))
        hit = check["outcome"] in ("crit", "success")
        crit = check["outcome"] == "crit"
    ctx["crit"] = crit
    out = {"check": check, "hit": hit, "damage": 0, "heal": 0, "target": target}
    who, whom = name(state, uid), name(state, target)
    if not hit:
        if not quiet:
            t["facts"].append(f"{who}對{whom}使出「{mv['name']}」，但落空了")
        return out
    was_dying = dying(scen, state, target)
    if "damage" in mv:
        out["damage"] = max(0, int(R._eval(mv["damage"], ctx, rng, f"{where} 的 damage")))
        _set_hp(scen, state, target, -out["damage"], ctx, rng, deltas, where)
    if "heal" in mv:
        out["heal"] = max(0, int(R._eval(mv["heal"], ctx, rng, f"{where} 的 heal")))
        _set_hp(scen, state, target, out["heal"], ctx, rng, deltas, where)
    if not quiet:
        what = "、".join(x for x in (f"造成 {out['damage']} 點傷害" if "damage" in mv else "",
                                     f"回復 {out['heal']} 點生命" if "heal" in mv else "") if x)
        t["facts"].append(f"{who}對{whom}使出「{mv['name']}」{'，打出致命一擊' if crit else ''}，{what}"
                          if target != uid else f"{who}使出「{mv['name']}」，{what}")
    if out["heal"] and was_dying and hp(scen, state, target) > hp_min(scen):
        _clear_dying(scen, state, target, ctx, rng, deltas, where)
        t["facts"].append(f"{whom}脫離了險境")
    if out["damage"]:
        _after_hit(scen, state, uid, target, mv, was_dying, ctx, rng, deltas)
    return out


def _after_hit(scen: Scenario, state: dict, uid: str, target: str, mv: dict, was_dying: bool, ctx: dict,
               rng, deltas: list[dict]) -> None:
    """受到傷害之後：雜兵生命歸零陣亡、低於 flee_at 逃走；具名人物瀕死後再受攻擊就戰敗，生命歸零進入瀕死。"""
    t = tmp(state)
    whom = name(state, target)
    low = hp(scen, state, target) <= hp_min(scen)
    if is_foe(target):
        h = unit(state, target)
        if low:
            h["out"] = "dead"
            t["facts"].append(f"{whom}倒下了")
            quests.add_kill(state, h["enemy"])
            trade.foe_died(scen, state, h, rng)
            return
        flee = scen.enemies.get(h["enemy"], {}).get("flee_at")
        if flee is not None and hp(scen, state, target) <= _rules()._eval(flee, {**ctx, "self": h}, rng,
                                                                          f"敵人「{h['name']}」的 flee_at"):
            h["out"] = "fled"
            t["facts"].append(f"{whom}見勢不妙，逃走了")
        return
    if was_dying:
        defeat(scen, state, target, f"被{name(state, uid)}的「{mv['name']}」擊倒", rng, deltas)
        return
    if not low:
        return
    t["fallen"].append(target)
    d = scen.combat.get("dying")
    if d is None:
        defeat(scen, state, target, f"被{name(state, uid)}的「{mv['name']}」擊倒", rng, deltas)
        return
    if not dying(scen, state, target):   # on_min 沒有設成瀕死時由引擎補上
        _rules().apply_effects(scen, state, ctx, {_status_path(state, target, d["status"]): d["option"]}, rng, deltas,
                               "瀕死")
    t["facts"].append(f"{whom}倒下了，{d['option']}")


# === 生死 ===

def defeat(scen: Scenario, state: dict, uid: str, cause: str, rng, deltas: list[dict]) -> None:
    """具名人物戰敗（瀕死後再受攻擊、傷重不治，或世界沒有瀕死時生命歸零）：依人物卡的 on_defeat
    死亡（預設，寫入墓地與大事記）、逃走或被俘（離開戰場，瀕死解除）。主角死亡由 game_rules 觸發失敗結局。"""
    R = _rules()
    h = unit(state, uid)
    if h is None or not h.get("alive", True):
        return
    how = scen.characters.get(uid, {}).get("on_defeat", "die")
    pid = state["player"]["id"]
    t = tmp(state)
    ctx = build_ctx(scen, state, uid if uid in state["npcs"] else None)
    if uid != pid:
        quests.add_kill(state, uid)   # 任務的「擊敗具名人物」（死亡、逃走、被俘都算）
    if how == "die" and uid != pid:
        trade.npc_died(scen, state, uid)   # 身上的物品留在原地，可以搜刮
    if how == "die":
        h["alive"] = False
        text = f"{h['name']}{cause}，傷重身亡" if cause != "傷重不治" else f"{h['name']}傷重不治，離開了人世"
        state.setdefault("graveyard", []).append({"id": uid, "name": h["name"], "cause": cause, "when": time_text(scen, state),
                                                   "location": scen.locations[state["location"]]["name"]})
        state.get("timers", {}).pop(uid, None)
        if uid != pid:
            _remove_npc(scen, state, uid)
    else:
        _clear_dying(scen, state, uid, ctx, rng, deltas, "戰敗")
        text = f"{h['name']}{cause}，" + ("負傷逃離了戰場" if how == "flee" else "被敵人俘虜")
        if uid == pid:
            state["mode"] = None   # 主角逃走或被俘：戰鬥結束
        else:
            _remove_npc(scen, state, uid)
            state["npcs"][uid]["override"] = {"location": "away", "until": "leave"}
            refresh_npc_locations(scen, state)
    t["facts"].append(text)
    R.chronicle(scen, state, text)


def _remove_npc(scen: Scenario, state: dict, uid: str) -> None:
    """人物離開戰場（死亡、逃走、被俘）：退出隊伍、焦點、安排出場、送客、指揮與模式的對手。"""
    state["party"] = [c for c in state.get("party", []) if c != uid]
    state["focus"] = [c for c in state.get("focus", []) if c != uid]
    for key in ("summons", "send_offs"):
        state[key] = [q for q in state.get(key, []) if q.get("npc") != uid]
    state.get("orders", {}).pop(uid, None)
    mode = state.get("mode")
    if mode:
        mode["with"] = [w for w in mode.get("with", []) if w["id"] != uid]
    if not state["npcs"][uid].get("alive", True):
        state["npcs"][uid].pop("override", None)
        state["npcs"][uid]["location"] = "away"


def on_expire(scen: Scenario, state: dict, uid: str, sid: str, option: str, rng, deltas: list[dict]) -> None:
    """標籤狀態到期時（game_rules._expire_timers 呼叫）：瀕死到期＝傷重不治。"""
    d = scen.combat.get("dying") if scen.combat else None
    if d and d["status"] == sid and d["option"] == option and not is_foe(uid):
        defeat(scen, state, uid, "傷重不治", rng, deltas)


# === 掩護與撤退（內建行動） ===

def cover(state: dict, guard: str, target: str) -> str:
    tmp(state)["cover"][target] = guard
    return f"{name(state, guard)}護在{name(state, target)}身前"


def withdraw(scen: Scenario, state: dict, target: str) -> str:
    state["mode"].setdefault("withdrawn", []).append(target)
    return f"{state['player']['name']}把{name(state, target)}拖離了戰場"


# === 回合結算 ===

def _initiative(scen: Scenario, state: dict, uid: str, rng) -> float:
    src = scen.combat.get("initiative")
    if src is None:
        return 0
    return _rules()._eval(src, {**build_ctx(scen, state), "self": view(scen, state, uid)}, rng, "combat.initiative")


def _targets(scen: Scenario, state: dict, uid: str, mv: dict) -> list[str]:
    """招式可選的對象。攻擊：先挑還站著的，沒有時才挑瀕死的；這一回合剛倒下的不挑。治療：己方生命最低的優先。"""
    kind = mv.get("target", "foe")
    if kind == "self":
        return [uid]
    mine = side(scen, state, uid)
    pool = [u for u in units(scen, state) if (side(scen, state, u) == mine) == (kind == "ally")]
    if kind == "ally":
        return sorted(pool, key=lambda u: hp(scen, state, u))
    fallen = set(tmp(state)["fallen"])
    pool = [u for u in pool if u not in fallen]
    up = [u for u in pool if standing(scen, state, u)]
    return up or pool


def choose(scen: Scenario, state: dict, uid: str, rng: random.Random) -> tuple[str, str] | None:
    """自動出招：有指揮照指揮（招式與對象都還有效時）；否則條件（when）成立的招式裡優先度最高的先用，
    同分隨機。攻擊的對象在可選的人裡隨機挑，治療給生命最低的。回傳 (招式, 對象單位) 或 None。"""
    R = _rules()
    mine = moves_of(scen, state, uid)
    order = state.get("orders", {}).get(uid)
    if order and order.get("move") in mine:
        tgt = unit_of_ref(state, order.get("target", ""))
        if tgt in _targets(scen, state, uid, scen.moves[order["move"]]):
            return order["move"], tgt
    ranked = sorted(mine, key=lambda m: (-scen.moves[m].get("priority", 0), rng.random()))
    for mid in ranked:
        mv = scen.moves[mid]
        pool = _targets(scen, state, uid, mv)
        if "when" in mv:
            pool = [u for u in pool if R._eval(mv["when"], _ctx(scen, state, uid, u), rng, f"招式「{mv['name']}」的 when")]
        if not pool:
            continue
        return mid, (pool[0] if mv.get("target") in ("ally", "self") else rng.choice(pool))
    return None


def _order(scen: Scenario, state: dict, us: list[str], rng) -> list[str]:
    return sorted(us, key=lambda u: -_initiative(scen, state, u, rng))


def round_(scen: Scenario, state: dict, rng: random.Random, deltas: list[dict]) -> None:
    """主角出手之後：同行者出招（有指揮照指揮，否則自動），再換敵方；同一順位依先攻排序。用過的指揮清除。"""
    pid = state["player"]["id"]
    for uid in _order(scen, state, [u for u in sides(scen, state)["ally"] if u != pid], rng):
        if active(scen, state) and standing(scen, state, uid) and uid in units(scen, state):
            pick = choose(scen, state, uid, rng)
            if pick:
                use_move(scen, state, uid, pick[0], pick[1], rng, deltas)
    state["orders"] = {}
    enemies_act(scen, state, rng, deltas)


def enemies_act(scen: Scenario, state: dict, rng: random.Random, deltas: list[dict]) -> None:
    """敵方依先攻出手（回合結算的後半；偷襲時在進入戰鬥的那一回合單獨執行）。
    超過 enemy_actions 的照樣結算，事實合併成一句。"""
    t = tmp(state)
    limit = scen.combat["enemy_actions"]
    acted, extra = 0, {"n": 0, "damage": {}}
    for uid in _order(scen, state, sides(scen, state)["enemy"], rng):
        if not (active(scen, state) and standing(scen, state, uid) and uid in units(scen, state)):
            continue
        pick = choose(scen, state, uid, rng)
        if not pick:
            continue
        acted += 1
        quiet = acted > limit
        r = use_move(scen, state, uid, pick[0], pick[1], rng, deltas, quiet=quiet)
        if quiet:
            extra["n"] += 1
            if r["damage"]:
                extra["damage"][r["target"]] = extra["damage"].get(r["target"], 0) + r["damage"]
    if extra["n"]:
        hurt = "、".join(f"{name(state, u)} {n} 點" for u, n in extra["damage"].items())
        t["facts"].append(f"其餘{extra['n']}名敵人的圍攻" + (f"造成了傷害（{hurt}）" if hurt else "都被擋了下來"))
    t["cover"] = {}


def auto_exit(scen: Scenario, state: dict) -> bool:
    """戰鬥模式中敵方全部倒下、逃走或離場時結束戰鬥（回傳要不要結束）。"""
    if not active(scen, state):
        return False
    return not any(standing(scen, state, u) or dying(scen, state, u) for u in sides(scen, state)["enemy"])


# === 位階差 ===

def _power(scen: Scenario, state: dict, us: list[str], rng) -> float:
    src = scen.combat.get("power")
    total = 0.0
    for u in us:
        if not standing(scen, state, u):
            continue
        v = hp(scen, state, u) if src is None else _rules()._eval(
            src, {**build_ctx(scen, state), "self": view(scen, state, u)}, rng, "combat.power")
        total += max(0.0, float(v))
    return total


def tier(scen: Scenario, state: dict, rng: random.Random | None = None) -> str | None:
    """雙方戰力比（己方 ÷ 敵方）分成碾壓／優勢／均衡／劣勢／絕望；不在戰鬥或沒有敵人時是 None。"""
    if not active(scen, state):
        return None
    rng = rng or random.Random(0)
    s = sides(scen, state)
    mine, theirs = _power(scen, state, s["ally"], rng), _power(scen, state, s["enemy"], rng)
    if theirs <= 0:
        return None
    ratio = mine / theirs
    for label, at in zip(TIER_NAMES, scen.combat["tiers"]):
        if ratio >= at:
            return label
    return TIER_NAMES[-1]


# === 主角的招式（戰鬥中展開成行動） ===

def move_actions(scen: Scenario, state: dict) -> list[dict]:
    if not active(scen, state):
        return []
    out = []
    for mid in moves_of(scen, state, state["player"]["id"]):
        mv = scen.moves[mid]
        kinds = {"foe": "enemy", "ally": ["self", "ally"], "self": "self"}[mv.get("target", "foe")]
        out.append({"id": MOVE_ACTION + mid, "name": mv["name"], "builtin": "move", "move": mid, "target": kinds,
                    "modes": [scen.combat["mode"]],
                    "hint": f"戰鬥招式：{mv['desc']}" if mv.get("desc") else f"使出招式「{mv['name']}」"})
    return out


# === 給說書人的戰況 ===

def _unit_label(scen: Scenario, state: dict, uid: str) -> str:
    h = unit(state, uid)
    parts = []
    if is_foe(uid) and (brief := scen.enemies.get(h["enemy"], {}).get("brief")):
        parts.append(brief)
    hid = scen.combat["hp"]
    if dying(scen, state, uid):
        parts.append(scen.combat["dying"]["option"])
    elif (t := scen.tier_label("status", hid, h["status"].get(hid, 0))) and not scen.status_defs[hid].get("hidden"):
        parts.append(f"{scen.status_defs[hid].get('name', hid)}：{t}")
    return h["name"] + (f"（{'；'.join(parts)}）" if parts else "")


def situation_text(scen: Scenario, state: dict) -> str:
    """「位階差：優勢（我方佔上風）｜敵方：山賊甲（…）、山賊乙｜我方：…」；不在戰鬥時是空字串。數值不給。"""
    if not active(scen, state):
        return ""
    s = sides(scen, state)
    t = tier(scen, state)
    parts = [f"位階差：{t}（{TIER_HINTS[t]}）"] if t else []
    parts.append("敵方：" + ("、".join(_unit_label(scen, state, u) for u in s["enemy"]) or "（已經沒有）"))
    parts.append("我方：" + "、".join(_unit_label(scen, state, u) for u in s["ally"]))
    gone = [name(state, u) for u in (state.get("mode") or {}).get("withdrawn", [])]
    if gone:
        parts.append("已撤離戰場：" + "、".join(gone))
    return "｜".join(parts)


# === 指揮（回合之間設定，下一回合同行者照做） ===

def order_targets(scen: Scenario, state: dict, uid: str, mid: str) -> list[str]:
    """同行者用這個招式時可以指定的對象（ref）。"""
    mv = scen.moves[mid]
    kind = mv.get("target", "foe")
    if kind == "self":
        return [ref_of(state, uid)]
    mine = side(scen, state, uid)
    return [ref_of(state, u) for u in units(scen, state) if (side(scen, state, u) == mine) == (kind == "ally")]


def set_order(scen: Scenario, state: dict, npc: str, mid: str, target: str) -> None:
    InvalidAction = _rules().InvalidAction
    if not active(scen, state):
        raise InvalidAction("現在不在戰鬥中")
    if npc not in state.get("party", []) or npc not in units(scen, state):
        raise InvalidAction(f"{name(state, npc)}不是正在並肩作戰的同伴")
    if mid not in moves_of(scen, state, npc):
        raise InvalidAction(f"{name(state, npc)}不會「{scen.moves.get(mid, {}).get('name', mid)}」")
    if target not in order_targets(scen, state, npc, mid):
        raise InvalidAction(f"「{scen.moves[mid]['name']}」不能以這個對象使出")
    state.setdefault("orders", {})[npc] = {"move": mid, "target": target}


def cancel_order(state: dict, npc: str) -> None:
    state.get("orders", {}).pop(npc, None)
