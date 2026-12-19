"""規則引擎：行動可用性判定、檢定擲骰、效果套用、技能成長、時間推進、狀態計時、焦點與模式、事件觸發。

整個模組不碰 LLM。給定 (state, 行動, 對象, 亂數種子)，結果完全可重現。

對象（target ref）一律帶類別，因為同一個行動可能適用多種對象、不同類別的 ID 也可能相同：
    "self"（自己）、"here"（目前地點）、"npc:<id>"（在場人物）、"absent:<id>"（不在場人物）、
    "item:<id>"（背包物品）、"object:<id>"（環境物）、"exit:<id>"（可前往的地點）、"skill:<id>"（已會的技能）、
    "foe:<範本>#<n>"（戰鬥中的雜兵，見 game_combat.py）、
    "ware:<人物>.<物品>"（人物身上或店裡的東西）、"offer:<人物>.<物品>"（要賣給或交給人物的東西，見 game_trade.py）
"""
import random

import game_combat as combat
import game_create as create
import game_geo as geo
import game_items as items
import game_memory as memory
import game_quests as quests
import game_relations as relations
import game_trade as trade
from game_chrono import cn_number
from game_expr import ExprError, adv_sign, evaluate, parse_dice, render, roll_detail, sum_distribution
from game_scenario import (GROW_FACTOR, TRADE_BUILTINS, Scenario, effect_target, is_tag,
                           tag_option, targets_of)
from game_state import (absent_npcs, advance_time, build_ctx, current_weather, holder, join_party, lasts_ticks,
                        leave_party, mark_met, now_ticks, present_npcs, refresh_npc_locations, release_on_leave, set_timer,
                        set_weather, slots_between, time_text, update_ages, weather_area)


class RuleError(Exception):
    """劇本規則在執行期出錯（例如運算式引用了不存在的欄位）。"""


class InvalidAction(Exception):
    """玩家選的行動或對象在目前情境下不可用。"""


# === 對象 ===

REF_KINDS = ("npc", "absent", "item", "object", "exit", "skill", "slot", "foe", "ware", "offer")   # slot：「等待」等到哪個時段（引擎產生，世界不能寫）
EXIT_ACTION_ID = "_退出模式"   # 模式的退出行動由引擎依模式定義產生，id 固定
DEATH_ENDING = "_殞落"         # 主角死亡、世界沒有寫對應結局時的內建失敗結局
MAX_HOPS = 6   # 自動尋路一回合最多走幾站（0.12.0）


def parse_ref(ref: str | None) -> tuple[str, str | None]:
    """"npc:莉莉絲" → ("npc", "莉莉絲")；"self"、"here" → (類別, None)。"""
    if ref in ("self", "here"):
        return ref, None
    kind, sep, rid = str(ref or "").partition(":")
    if not sep or kind not in REF_KINDS or not rid:
        raise InvalidAction(f"對象格式不正確：{ref!r}")
    return kind, rid


def make_ref(kind: str, rid: str | None = None) -> str:
    return kind if rid is None else f"{kind}:{rid}"


def ref_id(ref: str | None) -> str | None:
    try:
        return parse_ref(ref)[1]
    except InvalidAction:
        return None


def npc_of(state: dict, ref: str | None) -> str | None:
    """對象是在場人物時回傳人物 id（運算式的 npc）；其他對象回傳 None。"""
    kind, rid = parse_ref(ref) if ref else ("self", None)
    if kind in (trade.WARE, trade.OFFER):   # 交易：對象是「人物＋物品」
        rid = trade.split(rid)[0]
        return rid if rid in state["npcs"] else None
    return rid if kind == "npc" and rid in state["npcs"] else None


def target_name(scen: Scenario, state: dict, ref: str | None) -> str:
    if not ref or ref == "self":
        return ""
    if ref == "here":
        return scen.locations[state["location"]]["name"]
    kind, rid = parse_ref(ref)
    if kind in ("npc", "absent"):
        return state["npcs"][rid]["name"] if rid in state["npcs"] else rid
    if kind == "item":
        return items.catalog(scen).get(rid, {}).get("name", rid)
    if kind == "object":
        return scen.objects[rid][1]["name"] if rid in scen.objects else rid
    if kind == "exit":
        return scen.locations[rid]["name"] if rid in scen.locations else rid
    if kind == "slot":
        return rid
    if kind == "foe":
        return combat.name(state, rid)
    if kind in (trade.WARE, trade.OFFER):
        return trade.ref_name(scen, state, kind, rid)
    return scen.skill_defs.get(rid, {}).get("name", rid)


def option_name(scen: Scenario, state: dict, action: dict, ref: str) -> str:
    """選單上的對象名稱：一般和 target_name 相同，買賣附上價格。"""
    return trade.option_name(scen, state, action, ref) or target_name(scen, state, ref)


# === 可用行動 ===

def visible(state: dict, action: dict) -> bool:
    """行動的 for（主角限定）不符合時，這個行動對這位主角完全不存在（連「鎖住的行動」都不列）。"""
    return not action.get("for") or state["player"]["id"] in action["for"]


def in_mode(state: dict, action: dict) -> bool:
    """模式過濾：寫了 modes 的行動只在那些模式出現；沒寫的只在探索時出現；觀察、其他到處都能用。"""
    mode = state.get("mode")
    if action.get("builtin") in ("look", "other", "exit"):
        return True
    if action.get("builtin") in ("cover", "retreat"):   # 掩護、撤退只在戰鬥中
        return bool(mode) and bool(mode.get("combat"))
    if mode is None:
        return not action.get("modes")
    return mode["id"] in (action.get("modes") or [])


def disabled_actions(scen: Scenario, h: dict) -> set[str]:
    """標籤型狀態的選項可以停用行動（例如「左手：殘廢」不能彈琵琶）。"""
    out = set()
    for sid, sd in scen.status_defs.items():
        if is_tag(sd):
            out.update(tag_option(sd, h["status"].get(sid)).get("disables", []))
    return out


def status_check_mod(scen: Scenario, h: dict) -> int:
    """標籤型狀態對所有檢定的修正（例如「受傷」-1）。"""
    return sum(int(tag_option(sd, h["status"].get(sid)).get("check_bonus", 0))
               for sid, sd in scen.status_defs.items() if is_tag(sd))


def status_adv(scen: Scenario, h: dict) -> int:
    """標籤型狀態的優勢／劣勢（加總；正數優勢、負數劣勢）。"""
    return sum(int(tag_option(sd, h["status"].get(sid)).get("adv", 0))
               for sid, sd in scen.status_defs.items() if is_tag(sd))


def status_time_mult(scen: Scenario, h: dict) -> float:
    """標籤型狀態對耗時的倍率（多個相乘，例如「頓悟」0.5）。"""
    m = 1.0
    for sid, sd in scen.status_defs.items():
        if is_tag(sd):
            m *= float(tag_option(sd, h["status"].get(sid)).get("time_scale", 1))
    return m


def _requires_ok(scen: Scenario, state: dict, action: dict, ref: str, item: str | None = None) -> bool:
    """組合互動（with_item）沒指定物品時，持有的物品中任一件符合就算可用。"""
    req = action.get("requires")
    if req is None:
        return True
    tries = [item] if item is not None else (with_item_options(state, action) or [""])
    for it in tries:
        try:
            if evaluate(req, build_ctx(scen, state, npc_of(state, ref) or ref_id(ref), with_item=it or "")):
                return True
        except ExprError:
            pass   # 例如 requires 引用 npc 但對象不是人物：視為不可用
    return False


def with_item_options(state: dict, action: dict) -> list[str]:
    """組合互動（行動的 with_item）：主角持有、而且數量夠消耗的物品 id（依 with_item 的順序）。"""
    inv = state.get("inv", {})
    return [i for i, n in (action.get("with_item") or {}).items() if inv.get(i, 0) >= max(int(n), 1)]


def skill_of(action: dict, ref: str | None) -> str | None:
    """行動綁定的技能：修練時是玩家選的技能，其他時候是 skill.id。"""
    sk = action.get("skill")
    if not sk:
        return None
    if ref and ref.startswith("skill:"):
        return ref[6:]
    return sk.get("id")


def _skill_ok(scen: Scenario, state: dict, action: dict, ref: str) -> bool:
    sk = action.get("skill")
    if not sk or ref.startswith("skill:"):
        return True
    mine = state["player"]["skills"].get(sk["id"], 0)
    if mine < sk.get("min", 0):
        return False
    if sk.get("teach"):   # 請教：對方的程度要比主角高
        npc = npc_of(state, ref)
        return npc is not None and state["npcs"][npc]["skills"].get(sk["id"], 0) > mine
    return True


def learned_skills(scen: Scenario, h: dict) -> list[str]:
    """「有值」的技能：高於初始值（通常 0＝不會）。"""
    return [sid for sid, sd in scen.skill_defs.items() if h["skills"].get(sid, 0) > sd.get("init", sd.get("min", 0))]


def _candidates(scen: Scenario, state: dict, action: dict, kind: str) -> list[str]:
    if kind == "self":
        return ["self"]
    if kind == "here":
        if action.get("builtin") == "loot":   # 搜刮：這裡有遺留的東西才能用
            return ["here"] if trade.drops_here(state) else []
        return ["here"]
    if kind == "any":
        return ["self", *(make_ref("npc", c) for c in present_npcs(state))]
    if kind == "npc" and action.get("builtin") in TRADE_BUILTINS:
        return trade.candidates(scen, state, action)
    if kind == "npc":
        party = state.get("party", [])
        if action.get("builtin") == "invite":    # 邀請同行：在場、還沒同行的人
            return [make_ref("npc", c) for c in present_npcs(state) if c not in party]
        if action.get("builtin") == "dismiss":   # 分道揚鑣：同行者
            return [make_ref("npc", c) for c in party if c in state["npcs"]]
        return [make_ref("npc", c) for c in present_npcs(state)]
    if kind == "absent":
        return [make_ref("absent", c) for c in absent_npcs(state)]
    if kind == "skill":   # 修練：只能練已經會的技能
        return [make_ref("skill", s) for s in learned_skills(scen, state["player"])]
    if kind == "item":
        only = action.get("items")
        cat = items.catalog(scen)
        need_use = action.get("builtin") == "use"   # 「使用」：只列有 use 的物品
        return [make_ref("item", i) for i, n in state.get("inv", {}).items() if n > 0 and (not only or i in only)
                and (not need_use or cat.get(i, {}).get("use"))]
    if kind == "object":
        only = action.get("objects")
        ids = geo.visible_objects(scen, state, build_ctx(scen, state))
        if action.get("builtin") == "take":   # 撿起：只有能變成物品的環境物
            ids = [o for o in ids if scen.objects[o][1].get("item")]
        return [make_ref("object", o) for o in ids if not only or o in only]
    if kind == "exit":
        return [make_ref("exit", lid) for lid in geo.open_exits(scen, state, build_ctx(scen, state))]
    if kind == "enemy":
        return combat.enemy_refs(scen, state)
    if kind == "ally":
        refs = combat.ally_refs(scen, state)
        b = action.get("builtin")
        if b == "retreat":   # 撤退：拖走倒下的同伴（具名人物）
            return [r for r in refs if r.startswith("npc:") and not combat.standing(scen, state, r[4:])]
        if b == "cover":
            return [r for r in refs if r.startswith("npc:")]
        return refs
    return []


def mode_exit_action(scen: Scenario, state: dict) -> dict | None:
    """目前模式的退出行動（由模式定義產生，一定成功、沒有條件）。"""
    mode = state.get("mode")
    if not mode or mode["id"] not in scen.modes:
        return None
    m = scen.modes[mode["id"]]
    ex = m["exit"]
    out = {"id": EXIT_ACTION_ID, "name": ex["name"], "builtin": "exit", "target": "self",
           "hint": f"玩家想停手、撤退、逃走或用任何方式結束「{m['name']}」時選這個：{ex['name']}"}
    for k in ("cost", "effects", "fact"):
        if k in ex:
            out[k] = ex[k]
    for k in ("time", "ticks"):   # 退出行動用模式的預設耗時（退出後模式已清掉，duration 看不到模式）
        if k in m:
            out[k] = m[k]
    return out


def actions_now(scen: Scenario, state: dict) -> list[dict]:
    """目前這一刻可能出現的行動（模式過濾之後；還沒檢查對象與條件）。"""
    out = [a for a in scen.actions if in_mode(state, a)] + combat.move_actions(scen, state)
    ex = mode_exit_action(scen, state)
    return out + [ex] if ex else out


def find_action(scen: Scenario, state: dict, action_id: str) -> dict | None:
    return next((a for a in actions_now(scen, state) if a["id"] == action_id), None)


def target_options(scen: Scenario, state: dict, action: dict) -> list[str]:
    """回傳此行動目前可選的對象（ref）；空串列表示行動不可用。"""
    if not visible(state, action) or not in_mode(state, action) \
            or action["id"] in disabled_actions(scen, state["player"]):
        return []
    where = action.get("where")
    if where and state["location"] not in where:
        return []
    if state["player"]["id"] in scen.card_refs(action):
        return []  # 行動指名的人物正是主角本人
    if action.get("with_item") and not with_item_options(state, action):
        return []  # 組合互動：身上沒有可用的物品
    refs: list[str] = []
    for kind in targets_of(action):
        for r in _candidates(scen, state, action, kind):
            if r not in refs:
                refs.append(r)
    refs = [r for r in refs if _skill_ok(scen, state, action, r) and _requires_ok(scen, state, action, r)]
    leaving = {s["npc"] for s in state.get("send_offs", [])}
    if leaving:   # 已安排送走的人物下一回合一開始就離開，選了也會被拒絕（0.11.2 隨機測試找到）
        refs = [r for r in refs if _ref_owner(r) not in leaving]
    if action.get("builtin") == "wait" and "here" in refs:
        refs += wait_slots(scen, state)   # 「等待」也可以一直等到某個時段（條件和等一下相同）
    return refs


def _ref_owner(ref: str) -> str | None:
    """對象指向的人物：npc:<id>、ware:/offer:<人物>.<物品>；其他種類回傳 None。"""
    kind, _, rest = ref.partition(":")
    if kind == "npc":
        return rest
    if kind in ("ware", "offer"):
        return rest.partition(".")[0]
    return None


def wait_slots(scen: Scenario, state: dict) -> list[str]:
    """「等待」可以等到的時段：目前時段以外的每個時段（下一次出現的那個，最多等到隔天）。一天只有一個時段時沒有。"""
    cur = state["time"]["slot"]
    return [make_ref("slot", name) for i, name in enumerate(scen.time_slots) if i != cur]


def wait_until_ticks(scen: Scenario, state: dict, slot: str) -> int:
    """從現在等到下一次進入時段 slot（那個時段的第一刻）要幾刻。不受狀態的耗時倍率影響。"""
    cal = scen.calendar
    target = scen.time_slots.index(slot)
    now = now_ticks(scen, state)
    n = now // cal.per_slot + 1                      # 下一個時段交界（以時段為單位的序號）
    while n % cal.slots != target:
        n += 1
    return n * cal.per_slot - now


def available_actions(scen: Scenario, state: dict) -> list[tuple[dict, list[str]]]:
    out = []
    for a in actions_now(scen, state):
        opts = target_options(scen, state, a)
        if opts:
            out.append((a, opts))
    return out


# === 效果 ===

def _eval(src, ctx, rng, where: str):
    try:
        return evaluate(src, ctx, rng)
    except ExprError as e:
        raise RuleError(f"{where}：{e}") from e


def _resolve_path(scen: Scenario, state: dict, ctx: dict, path: str, where: str):
    """效果路徑 → (容器, 鍵, 分組, 完整路徑, 誰, 對誰, 人物 id)。"""
    tgt = effect_target(scen, path)
    if tgt is None:
        raise RuleError(f"{where}：未知的效果欄位「{path}」")
    group, key = tgt
    parts = path.split(".")
    pid = state["player"]["id"]
    if group == "flags":
        return state["flags"], key, None, path, "", "", None
    if group == "inv":
        return state.setdefault("inv", {}), key, "inv", path, state["player"]["name"], "", pid
    if parts[0] == "rel":
        npc = ctx["npc"]["id"] if ctx.get("npc") is not None else None
        a = relations.resolve_id(state, parts[1], npc)
        b = relations.resolve_id(state, parts[2], npc)
        if a not in scen.characters or b not in scen.characters or a == b:
            raise RuleError(f"{where}：效果「{path}」的人物無效（{a} → {b}）")
        return (relations.entry(scen, state, a, b), parts[3], group, f"rel.{a}.{b}.{parts[3]}",
                relations.name_of(state, a), relations.name_of(state, b), a)
    if parts[0] == "player":
        cid = pid
    elif parts[0] == "self":
        if ctx.get("self") is None:
            raise RuleError(f"{where}：效果「{path}」的 self 只能用在狀態本身的效果（per_slot、on_expire、on_min、on_max）")
        cid = ctx["self"]["id"]
    else:
        if parts[0] == "npc" and ctx.get("npc") is None:
            raise RuleError(f"{where}：效果「{path}」需要人物對象，但本次行動沒有")
        cid = ctx["npc"]["id"] if parts[0] == "npc" else parts[1]
        if cid not in state["npcs"]:
            raise RuleError(f"{where}：效果「{path}」的人物「{cid}」不是 NPC（可能正是主角本人）")
    h = holder(state, cid)
    who = h["name"]
    if group == "relation":   # npc.好感 = 此 NPC 對主角的好感
        return (relations.entry(scen, state, cid, pid), key, group, f"rel.{cid}.{pid}.{key}",
                who, state["player"]["name"], cid)
    prefix = "player" if cid == pid else f"npcs.{cid}"
    if group == "npc_inv":
        return h.setdefault("inv", {}), key, group, f"{prefix}.inv.{key}", who, "", cid
    if group in ("skills", "status"):
        return h[group], key, group, f"{prefix}.{group}.{key}", who, "", cid
    return h, key, group, f"{prefix}.{key}", who, "", cid   # attrs、override


def _bounds(scen: Scenario, state: dict, ctx: dict, group: str, key: str, cid, rng, where: str):
    sd = scen.stat_def(group, key) or {}
    lo, hi = sd.get("min"), sd.get("max")
    if isinstance(hi, str):   # 狀態的上限可以是運算式，self 代表這個人物
        view = relations.NpcView(scen, state, cid) if cid in state["npcs"] else state["player"]
        hi = _eval(hi, {**ctx, "self": view}, rng, f"{where} 的 {key} 上限")
    return lo, hi


def enter_mode(scen: Scenario, state: dict, mode_id: str, with_ids: list[str]) -> None:
    state["mode"] = {"id": mode_id, "with": [{"id": c, "side": "對手"} for c in with_ids], "since": state["turn"]}
    if scen.combat and mode_id == scen.combat["mode"]:
        state["mode"]["combat"] = True   # 戰鬥模式（掩護、撤退這類只在戰鬥出現的內建行動看它）


def _apply_mode(scen: Scenario, state: dict, ctx: dict, value, where: str) -> None:
    if value == "exit":
        state["mode"] = None
        return
    w = value.get("with", "npc")
    if w == "npc":
        if ctx.get("npc") is None:
            raise RuleError(f"{where}：進入模式時 with 是 npc，但本次沒有人物對象")
        w = [ctx["npc"]["id"]]
    enter_mode(scen, state, value["enter"], [c for c in w if c in state["npcs"]])


def apply_effects(scen: Scenario, state: dict, ctx: dict, effects: dict, rng: random.Random,
                  deltas: list[dict], where: str) -> None:
    """效果值語意：數字＝加減；"=運算式"＝直接設定；其他字串＝加上運算式結果；true/false＝設定旗標。
    標籤型狀態：值是要設成的選項。關係標籤 rel.<a>.<b>.tags："+標籤" 新增、"-標籤" 移除、字串陣列＝整組設定。
    npcs.<id>.override：位置覆寫 {"location", "until"}，null 解除。mode：進入或退出模式。
    weather：天氣覆寫 {"set", "until"}，null 解除。
    標籤型狀態設成有 lasts 的選項時開始計時（設成同一個選項會重新計時），改成其他選項時清除計時。
    數值狀態觸及上下限時套用 on_min／on_max（只在回合裁定中，同一回合同一人的同一個效果只觸發一次）。"""
    for path, value in (effects or {}).items():
        if path == "mode":
            _apply_mode(scen, state, ctx, value, where)
            continue
        if path == "weather":
            _apply_weather(scen, state, ctx, value, rng, where)
            continue
        if path == "spawn":
            combat.spawn(scen, state, ctx, value, rng, where)
            continue
        if path == "ambush":   # 偷襲：這一回合（剛進入戰鬥）敵方立刻出手，在回合結尾結算
            combat.tmp(state)["ambush"] = bool(value)
            continue
        if path.startswith("quests."):
            tgt = effect_target(scen, path)
            if tgt is None:
                raise RuleError(f"{where}：未知的效果欄位「{path}」")
            quests.set_status(scen, state, tgt[1], value, rng, deltas)
            continue
        container, key, owner, full, who, whom, cid = _resolve_path(scen, state, ctx, path, where)

        if owner == "override":
            if value is None:
                container.pop("override", None)
            else:
                container["override"] = {"location": value["location"], "until": value.get("until", "leave")}
            refresh_npc_locations(scen, state)
            continue

        if owner in ("tags", "factions"):   # 清單："+x" 加入、"-x" 移除、陣列＝整組設定
            before = list(container.get(key, []))
            if isinstance(value, list):
                new = [str(x) for x in value]
            elif isinstance(value, str) and value[:1] in "+-" and value[1:].strip():
                tag = value[1:].strip()
                if value[0] == "-":
                    new = [t for t in before if t != tag]
                elif owner == "factions":   # 同類別的舊陣營一併退出
                    new = relations.join_faction(scen, before, tag)
                else:
                    new = before if tag in before else before + [tag]
            else:
                raise RuleError(f"{where}：「{path}」的值必須是 \"+名稱\"、\"-名稱\" 或字串陣列")
            if owner == "factions" and (bad := [f for f in new if f not in scen.factions]):
                raise RuleError(f"{where}：沒有陣營「{'、'.join(bad)}」")
            container[key] = new
            if new != before:
                deltas.append({"path": full, "owner": owner, "stat": key, "who": who, "whom": whom,
                               "label": "關係" if owner == "tags" else "陣營", "before": before, "after": new})
            continue

        sd = scen.stat_def(owner, key) if owner in ("attrs", "skills", "status", "relation") else None
        if owner == "status" and is_tag(sd):
            before = container.get(key)
            if not tag_option(sd, value):
                raise RuleError(f"{where}：「{path}」的值「{value}」不是狀態的選項")
            container[key] = value
            try:
                set_timer(scen, state, cid, key, lasts_ticks(scen, tag_option(sd, value), ctx, rng))
            except ExprError as e:
                raise RuleError(f"{where}：狀態「{sd.get('name', key)}」的選項「{value}」的 lasts：{e}") from e
            if value != before:
                deltas.append({"path": full, "owner": owner, "stat": key, "who": who, "whom": whom,
                               "label": sd.get("name", key), "before": before, "after": value})
            continue

        before = container.get(key, False if owner is None else 0)
        if isinstance(value, bool):
            new = value
        elif isinstance(value, (int, float)):
            new = before + value
        elif isinstance(value, str) and value.startswith("="):
            new = _eval(value[1:], ctx, rng, f"{where} 的 {path}")
        else:
            new = before + _eval(value, ctx, rng, f"{where} 的 {path}")

        label = key
        hit = None
        if owner in ("inv", "npc_inv"):
            label = items.catalog(scen)[key]["name"]
            new = max(0, int(round(new)))
        elif sd is not None:
            label = sd.get("name", key)
            if isinstance(new, (int, float)) and not isinstance(new, bool):
                lo, hi = _bounds(scen, state, ctx, owner, key, cid, rng, where)
                new = max(lo if lo is not None else new, min(hi if hi is not None else new, new))
                new = int(round(new))
                if owner == "status" and new != before:
                    hit = "on_min" if lo is not None and new <= lo else "on_max" if hi is not None and new >= hi else None
        container[key] = new
        if owner in ("inv", "npc_inv") and new == 0:
            del container[key]   # 背包只存持有的物品
        if new != before:
            deltas.append({"path": full, "owner": owner, "stat": key, "who": who, "whom": whom,
                           "label": label, "before": before, "after": new})
        if hit and sd.get(hit):
            _fire_hook(scen, state, ctx, cid, key, hit, sd, rng, deltas)


HOOKED = "_hooked"   # 回合裁定期間的暫存（resolve 結束時移除）：本回合已觸發過的 on_min／on_max


def self_ctx(scen: Scenario, state: dict, ctx: dict, cid: str) -> dict:
    """狀態本身的效果用的運算式環境：self 是帶著這個狀態的人（主角或 NPC）。"""
    view = relations.NpcView(scen, state, cid) if cid in state["npcs"] else state["player"]
    return {**ctx, "self": view}


def _fire_hook(scen: Scenario, state: dict, ctx: dict, cid: str, sid: str, hook: str, sd: dict, rng,
               deltas: list[dict]) -> None:
    """數值狀態觸及上下限：套用 on_min／on_max。只在回合裁定中觸發（玩家在回合之間修改數值不觸發），
    同一回合同一人的同一個效果只觸發一次，避免互相連鎖。"""
    done = state.get(HOOKED)
    if done is None or f"{cid}.{sid}.{hook}" in done:
        return
    done.append(f"{cid}.{sid}.{hook}")
    apply_effects(scen, state, self_ctx(scen, state, ctx, cid), sd[hook], rng, deltas,
                  f"狀態「{sd.get('name', sid)}」的 {hook}")


def _next_slot(scen: Scenario, state: dict) -> dict:
    n = now_ticks(scen, state) // scen.calendar.per_slot + 1
    day, slot = divmod(n, scen.calendar.slots)
    return {"day": day, "slot": slot}


def _apply_weather(scen: Scenario, state: dict, ctx: dict, value, rng, where: str) -> None:
    """天氣覆寫：until 沒寫時只維持到下一次跨過時段；until 的 day、slot 可以是運算式。"""
    area = weather_area(scen, state["location"])
    if value is None:
        set_weather(state, area, None, None)
        return
    until = value.get("until")
    if until is None:
        until = _next_slot(scen, state)
    else:
        until = {k: int(_eval(until.get(k, 0), ctx, rng, f"{where} 的 weather.until.{k}")) for k in ("day", "slot")}
    set_weather(state, area, value["set"], until)


def _merge_deltas(deltas: list[dict]) -> list[dict]:
    merged: dict[str, dict] = {}
    for d in deltas:
        if d["path"] in merged:
            merged[d["path"]]["after"] = d["after"]
        else:
            merged[d["path"]] = dict(d)
    return [d for d in merged.values() if d["before"] != d["after"]]


def _tier_facts(scen: Scenario, deltas: list[dict]) -> list[tuple[str, bool]]:
    """數值跨越文字分級時產生事實（例如好感由「友善」轉為「傾心」、琵琶晉升為「小成」），讓說書人有感地描寫變化。
    回傳 [(事實, 要不要寫進大事記)]：陣營、關係標籤、關係值、技能、能力值預設寫進大事記；
    狀態（生命、傷勢這類一場戰鬥就跳好幾次的）預設不寫，免得大事記被洗版。欄位寫了 chronicle 時照它的。"""
    out: list[tuple[str, bool]] = []
    for d in deltas:
        if d["owner"] == "factions":
            for f in d["after"]:
                if f not in d["before"]:
                    out.append((f"{d['who']}加入了「{relations.faction_names(scen, [f])}」", True))
            for f in d["before"]:
                if f not in d["after"]:
                    out.append((f"{d['who']}退出了「{relations.faction_names(scen, [f])}」", True))
            continue
        if d["owner"] == "tags":
            for t in d["after"]:
                if t not in d["before"]:
                    out.append((f"{d['who']}與{d['whom']}之間，從此多了一層「{t}」的關係", True))
            for t in d["before"]:
                if t not in d["after"]:
                    out.append((f"{d['who']}與{d['whom']}之間，不再是「{t}」的關係", True))
            continue
        if d["owner"] not in ("attrs", "skills", "status", "relation") or isinstance(d["after"], bool):
            continue
        before_t = scen.tier_label(d["owner"], d["stat"], d["before"])
        after_t = scen.tier_label(d["owner"], d["stat"], d["after"])
        if not (before_t and after_t and before_t != after_t):
            continue
        keep = (scen.stat_def(d["owner"], d["stat"]) or {}).get("chronicle", d["owner"] != "status")
        if d["owner"] == "skills" and d["after"] > d["before"]:
            out.append((f"{d['who']}的{d['label']}晉升為「{after_t}」", keep))
        elif d["owner"] == "status" and is_tag(scen.status_defs.get(d["stat"])):
            out.append((f"{d['who']}的{d['label']}變為「{after_t}」", keep))
        else:
            rel = f"對{d['whom']}的" if d.get("whom") else ""
            way = "升為" if d["after"] > d["before"] else "降為"   # 寫明方向，說書人才不會把下降寫成進步（0.11.2）
            out.append((f"{d['who']}{rel}{d['label']}由「{before_t}」{way}「{after_t}」", keep))
    return out


# === 狀態計時 ===

MAX_SLOT_STEPS = 1000   # 一次跨過太多時段時，per_slot 最多套用這麼多次（到期照常處理）


def _status_path(state: dict, cid: str, sid: str) -> str:
    return f"player.status.{sid}" if cid == state["player"]["id"] else f"npcs.{cid}.status.{sid}"


def _expire_timers(scen: Scenario, state: dict, before: int, rng, deltas_for) -> None:
    """到期（絕對刻度 < before）的狀態：先回到第一個選項，再套用 on_expire（可以改成別的選項）。"""
    for cid, timers in list(state.get("timers", {}).items()):
        for sid, at in list(timers.items()):
            if at >= before:
                continue
            sd = scen.status_defs.get(sid)
            if (cid != state["player"]["id"] and cid not in state["npcs"]) or not is_tag(sd):
                set_timer(scen, state, cid, sid, None)
                continue
            opt = tag_option(sd, holder(state, cid)["status"].get(sid))
            ctx = self_ctx(scen, state, build_ctx(scen, state), cid)
            where = f"狀態「{sd.get('name', sid)}」的選項「{opt.get('name')}」"
            deltas = deltas_for(cid)
            apply_effects(scen, state, ctx, {_status_path(state, cid, sid): sd["options"][0]["name"]}, rng, deltas,
                          f"{where} 到期")
            apply_effects(scen, state, ctx, opt.get("on_expire") or {}, rng, deltas, f"{where} 的 on_expire")
            combat.on_expire(scen, state, cid, sid, opt.get("name"), rng, deltas)


def tick_statuses(scen: Scenario, state: dict, start: int, end: int, rng, deltas: list[dict]) -> None:
    """時間從絕對刻度 start 走到 end（advance_time 之後呼叫）：依時間順序處理每個時段交界——
    先讓交界之前到期的狀態結束，再對每個人套用目前狀態的 per_slot；最後處理到 end 為止到期的狀態。
    主角與在場人物的變化記入 deltas（交給說書人）；不在場的人照樣計算，但不告訴說書人。"""
    if end <= start or not (state.get("timers") or any(
            o.get("per_slot") for sd in scen.status_defs.values() if is_tag(sd) for o in sd.get("options", []))):
        return
    here = set(present_npcs(state)) | {state["player"]["id"]}
    deltas_for = lambda cid: deltas if cid in here else []   # noqa: E731
    per = scen.calendar.per_slot
    first = start // per + 1
    for n in range(first, first + min(slots_between(scen, start, end), MAX_SLOT_STEPS)):
        _expire_timers(scen, state, n * per, rng, deltas_for)
        for h in (state["player"], *state["npcs"].values()):
            for sid, sd in scen.status_defs.items():
                if not is_tag(sd):
                    continue
                opt = tag_option(sd, h["status"].get(sid))
                if opt.get("per_slot"):
                    ctx = self_ctx(scen, state, build_ctx(scen, state), h["id"])
                    apply_effects(scen, state, ctx, opt["per_slot"], rng, deltas_for(h["id"]),
                                  f"狀態「{sd.get('name', sid)}」的選項「{opt['name']}」的 per_slot")
    _expire_timers(scen, state, end + 1, rng, deltas_for)


# === 技能 ===

def skill_bonus(scen: Scenario, action: dict, ref: str | None, ctx: dict, rng) -> int:
    """綁定技能的行動，檢定加值多加 技能值 // 20（skill.bonus 可改成其他運算式，v 代表技能值）。"""
    sid = skill_of(action, ref)
    if sid is None:
        return 0
    value = ctx["player"]["skills"].get(sid, 0)
    src = action["skill"].get("bonus")
    if src is None:
        return value // 20
    return _eval(src, {**ctx, "v": value}, rng, f"行動「{action['name']}」的 skill.bonus")


def grow_skill(scen: Scenario, state: dict, action: dict, ref: str | None, outcome: str | None,
               ctx: dict, rng: random.Random, deltas: list[dict]) -> None:
    """使用經驗、修練、請教：成長量＝技能的 grow（v 是目前技能值，預設 1）× 行動的 skill.grow（倍率，預設 1）
    × 結果倍率（大成功 2、成功 1、失敗 1、大失敗 0）。"""
    sid = skill_of(action, ref)
    if sid is None:
        return
    where = f"行動「{action['name']}」"
    sd = scen.skill_defs[sid]
    v = state["player"]["skills"].get(sid, 0)
    base = _eval(sd.get("grow", 1), {**ctx, "v": v}, rng, f"技能「{sid}」的 grow")
    mult = _eval(action["skill"].get("grow", 1), ctx, rng, f"{where} 的 skill.grow")
    amount = int(round(base * mult * GROW_FACTOR[outcome]))
    if amount > 0:
        apply_effects(scen, state, ctx, {f"player.skills.{sid}": amount}, rng, deltas, where)


# === 檢定 ===

DICE_DEFAULTS = {"default": "2d6", "crit": "max", "fumble": "min", "show_chance": True}


def dice_rules(scen: Scenario) -> dict:
    """world.json 的 dice（劇本的 dice 可再覆寫個別欄位）。"""
    return {**DICE_DEFAULTS, **scen.world.get("dice", {}), **scen.meta.get("dice", {})}


def _threshold(rule, n: int, sides: int) -> int | None:
    """把 crit／fumble 規則換成骰面點數門檻。max = 全部最大、min = 全部 1、數字 = 自然點數達到（或低於）該值、
    none = 沒有。"""
    if rule in (None, "none", False):
        return None
    if rule == "max":
        return n * sides
    if rule == "min":
        return n
    return int(rule)


def check_spec(scen: Scenario, check: dict) -> tuple[str, int, int, int | None, int | None]:
    """回傳 (骰子, 顆數, 面數, 大成功門檻, 大失敗門檻)。行動的 check 可以寫 dice／crit／fumble 覆寫世界預設。"""
    rules = dice_rules(scen)
    dice = check.get("dice", rules["default"])
    n, sides = parse_dice(dice)
    return (dice, n, sides, _threshold(check.get("crit", rules["crit"]), n, sides),
            _threshold(check.get("fumble", rules["fumble"]), n, sides))


def classify(natural: int, total: int, dc: int, crit_at, fumble_at, has_crit: bool) -> str:
    if crit_at is not None and natural >= crit_at:
        return "crit" if has_crit else "success"   # 大成功一定成功；行動沒有 crit 區塊時算一般成功
    if fumble_at is not None and natural <= fumble_at:
        return "fumble"
    return "success" if total >= dc else "failure"


def _check_numbers(scen: Scenario, state: dict, action: dict, ref, ctx: dict, rng, where: str,
                   who: dict | None = None) -> tuple:
    """(加值, 難度, 優劣)。對抗檢定（check.vs）沒有固定難度，難度回傳 None，由對方擲骰決定。
    who 是擲骰的人（預設主角；戰鬥中同行者與敵人出招時是他們），標籤狀態的修正看他的。"""
    check = action["check"]
    h = who or state["player"]
    bonus = (_eval(check.get("bonus", 0), ctx, rng, f"{where} 的 check.bonus")
             + skill_bonus(scen, action, ref, ctx, rng) + status_check_mod(scen, h))
    dc = None if "vs" in check else _eval(check.get("dc", 0), ctx, rng, f"{where} 的 check.dc")
    adv = adv_sign(_eval(check.get("adv", 0), ctx, rng, f"{where} 的 check.adv") + status_adv(scen, h))
    return bonus, dc, adv


def _vs_numbers(check: dict, dice: str, ctx: dict, rng, where: str) -> tuple:
    """對抗檢定的對方：(骰子, 顆數, 面數, 加值, 優劣)。對方沒寫骰子時和主動方相同。"""
    vs = check["vs"]
    vdice = vs.get("dice", dice)
    vn, vsides = parse_dice(vdice)
    vbonus = _eval(vs.get("bonus", 0), ctx, rng, f"{where} 的 check.vs.bonus")
    vadv = adv_sign(_eval(vs.get("adv", 0), ctx, rng, f"{where} 的 check.vs.adv"))
    return vdice, vn, vsides, vbonus, vadv


def run_check(scen: Scenario, state: dict, action: dict, ref, ctx: dict, rng: random.Random, where: str,
              who: dict | None = None) -> dict:
    """擲骰裁定。優勢／劣勢擲兩次取高／取低（捨棄的記在 dropped）；對抗檢定（check.vs）時對方也擲骰，
    對方的總和就是難度，平手算主動方成功。大成功、大失敗只看主動方的自然點數。"""
    check = action["check"]
    dice, n, sides, crit_at, fumble_at = check_spec(scen, check)
    bonus, dc, adv = _check_numbers(scen, state, action, ref, ctx, rng, where, who)
    rolls, natural, dropped = roll_detail(n, sides, rng, adv)
    out = {"dice": dice, "rolls": rolls, "natural": natural, "bonus": bonus, "adv": adv, "dropped": dropped}
    if dc is None:
        vdice, vn, vsides, vbonus, vadv = _vs_numbers(check, dice, ctx, rng, where)
        vrolls, vnat, vdrop = roll_detail(vn, vsides, rng, vadv)
        dc = vnat + vbonus
        out["vs"] = {"dice": vdice, "rolls": vrolls, "natural": vnat, "bonus": vbonus, "adv": vadv,
                     "dropped": vdrop, "total": dc}
    total = natural + bonus
    out.update(dc=dc, total=total, outcome=classify(natural, total, dc, crit_at, fumble_at, "crit" in action))
    return out


def _roll_text(dice: str, rolls: list, bonus, adv: int, dropped) -> str:
    b = f"{bonus:+d}" if isinstance(bonus, int) else f"+{bonus}"
    keep = f"[{', '.join(map(str, rolls))}]"
    if adv:
        keep += f"（{'優勢' if adv > 0 else '劣勢'}，捨棄[{', '.join(map(str, dropped or []))}]）"
    return f"{dice}{keep}{b}"


def check_text(c: dict) -> str:
    """擲骰紀錄的一行文字（開發者主控台與匯出共用；網頁版在 web_game.js 有對應寫法）：
    「2d6[3, 6]+1 = 10 vs 9」、優勢時加「（優勢，捨棄[1, 2]）」、對抗時「vs 對方 2d6[4, 4]+2 = 10」。"""
    head = f"{_roll_text(c['dice'], c['rolls'], c['bonus'], c.get('adv', 0), c.get('dropped'))} = {c['total']}"
    v = c.get("vs")
    if v:
        return head + f" vs 對方 {_roll_text(v['dice'], v['rolls'], v['bonus'], v.get('adv', 0), v.get('dropped'))} = {v['total']}"
    return head + f" vs {c['dc']}"


def success_chance(scen: Scenario, state: dict, action: dict, ref: str | None) -> float | None:
    """以目前狀態估算行動檢定的成功率（含大成功），0～1；沒有檢定或無法估算時回傳 None。
    只是預估：行動的 cost 會在擲骰前扣，若 bonus 依賴被扣的數值，實際機率可能略有不同。"""
    if not action.get("check"):
        return None
    try:
        dice, n, sides, crit_at, fumble_at = check_spec(scen, action["check"])
        if n * sides > 2000:
            return None
        ctx = build_ctx(scen, state, npc_of(state, ref) or ref_id(ref))
        r0 = random.Random(0)   # 隨機成分只取一個樣本
        bonus, dc, adv = _check_numbers(scen, state, action, ref, ctx, r0, "")
        if dc is None:
            _, vn, vsides, vbonus, vadv = _vs_numbers(action["check"], dice, ctx, r0, "")
            if vn * vsides > 2000:
                return None
            dcs = {vnat + vbonus: p for vnat, p in sum_distribution(vn, vsides, vadv).items()}
        else:
            dcs = {dc: 1.0}
    except (ExprError, RuleError, ValueError, KeyError, InvalidAction):
        return None
    mine = sum_distribution(n, sides, adv)
    win = sum(pd * p for d, pd in dcs.items() for nat, p in mine.items()
              if classify(nat, nat + bonus, d, crit_at, fumble_at, True) in ("crit", "success"))
    return round(win, 4)


# === 時間 ===

def duration(scen: Scenario, state: dict, action: dict, ctx: dict, rng, exit_info: dict | None = None) -> int:
    """這個行動耗費的刻度數：出口有寫耗時就照出口；行動沒寫耗時時，用模式或世界的預設值；
    再乘上主角標籤型狀態的倍率。"""
    where = f"行動「{action['name']}」的耗時"
    src = action
    if exit_info and ("time" in exit_info or "ticks" in exit_info):
        src = exit_info
    elif "time" not in action and "ticks" not in action:
        mode = state.get("mode")
        m = scen.modes.get(mode["id"], {}) if mode else {}
        if "time" in m or "ticks" in m:
            src = m
        else:
            src = {"time": scen.default_action_time, "ticks": scen.default_action_ticks}
    slots = _eval(src.get("time", 0), ctx, rng, where)
    ticks = _eval(src.get("ticks", 0), ctx, rng, where)
    if (slots or 0) < 0 or (ticks or 0) < 0:
        raise RuleError(f"{where}是負數")
    mult = status_time_mult(scen, state["player"])
    return scen.calendar.duration(slots or 0, ticks or 0, mult)


def ticks_label(scen: Scenario, ticks: int) -> str:
    """刻度數 → 「1刻」「2時段」「1時段3刻」（不分刻度的世界 1 刻＝1 時段）。"""
    cal = scen.calendar
    if ticks <= 0:
        return ""
    if not cal.ticks:
        return f"{ticks}時段"
    slots, rem = divmod(ticks, cal.ticks)
    return (f"{slots}時段" if slots else "") + (f"{rem}{cal.tick_unit}" if rem else "")


def cost_label(scen: Scenario, state: dict, action: dict) -> str:
    """畫面上行動名稱後面的耗時（0.13.1）：照 duration 的算法（不含出口），算不出或不耗時是空字串。
    前往的耗時看走哪條路，由路線圖顯示，這裡不算。"""
    if action.get("builtin") == "go":
        return ""
    try:
        return ticks_label(scen, duration(scen, state, action, build_ctx(scen, state), random.Random(0)))
    except (ExprError, RuleError, ValueError, KeyError):
        return ""


# === 焦點與模式 ===

def _update_focus(state: dict, kind: str, rid: str | None, builtin: str | None) -> None:
    """焦點：對人物行動時換成那個人；移動時清除；離場的人移出焦點。"""
    if builtin == "go":
        state["focus"] = []
    elif kind == "npc" and rid:
        state["focus"] = [rid]
    here = set(present_npcs(state))
    state["focus"] = [c for c in state.get("focus", []) if c in here]


def _mode_auto_exit(scen: Scenario, state: dict, rng) -> str | None:
    """模式的自動退出：exit_when 成立，或對手全都不在場。回傳退出的原因（給事實用）。"""
    mode = state.get("mode")
    if not mode:
        return None
    m = scen.modes.get(mode["id"])
    if m is None:
        state["mode"] = None
        return "模式已不存在"
    if m.get("exit_when") is not None and _eval(m["exit_when"], build_ctx(scen, state), rng, f"模式「{m['name']}」的 exit_when"):
        state["mode"] = None
        return m["name"]
    if combat.active(scen, state):   # 戰鬥：敵方全部倒下、逃走或離場時結束
        if combat.auto_exit(scen, state):
            state["mode"] = None
            return m["name"]
        return None
    here = set(present_npcs(state))
    if mode["with"] and not any(w["id"] in here for w in mode["with"]):
        state["mode"] = None
        return m["name"]
    return None


def mode_name(scen: Scenario, state: dict) -> str:
    mode = state.get("mode")
    return scen.modes[mode["id"]]["name"] if mode and mode["id"] in scen.modes else ""


# === 主流程 ===

def _calendar_facts(scen: Scenario, state: dict, present: list[str], prev_day: int) -> list[str]:
    """跨日時：新年、以及主角或在場人物的生辰（年齡在此更新）。"""
    out = []
    cal = scen.calendar
    year = cal.date(state["time"]["day"])["year"]
    if cal.dated and year != cal.date(prev_day)["year"]:
        out.append(f"時序進入了新的一年：{cal.era}{cn_number(year)}年")
    for cid in update_ages(scen, state):
        h = holder(state, cid)
        if scen.characters[cid].get("birthday") is not None and (cid == state["player"]["id"] or cid in present):
            out.append(f"今天是{h['name']}的生辰，{h['name']}滿{h['age']}歲了")
    return out


def _segments(scen: Scenario, state: dict, ticks: int) -> list[int]:
    """把 ticks 切成到每個時段交界為止的幾段（總和不變）；沒有跨過交界時就是 [ticks]。"""
    per = scen.calendar.per_slot
    pos = now_ticks(scen, state)
    out = []
    while ticks > 0:
        step = min(ticks, per - pos % per)
        out.append(step)
        pos += step
        ticks -= step
    if len(out) > 1 and out[-1] == 0:
        out.pop()
    return out or [ticks]


def _fire_events(scen: Scenario, state: dict, rng: random.Random, new_day: bool, entered: bool,
                 crossed: list[str], deltas: list[dict], facts: list[str], time_only: bool = False) -> list[str]:
    """依序檢查事件。check_on：turn（每回合，預設）、day（跨日）、enter（主角本回合剛進入某地點）、
    slot（本回合經過時段交界）；at：只在這些地點檢查；chance：條件成立後的觸發機率（%）；cooldown：可重複事件的冷卻天數。
    time_only：長時間行動途中的檢查，只看 day 與 slot 事件。"""
    fired = []
    for ev in scen.events:
        if "weight" in ev:
            continue  # 導演事件：只由敘事導演抽選（director_events／fire_director_event）
        if not _event_ready(scen, state, ev):
            continue
        check_on = ev.get("check_on", "turn")
        if time_only and check_on not in ("day", "slot"):
            continue
        if (check_on == "day" and not new_day) or (check_on == "enter" and not entered) \
                or (check_on == "slot" and not crossed):
            continue
        ctx = build_ctx(scen, state, ev.get("npc"), new_day, crossed)
        where = f"事件「{ev['name']}」"
        if not _eval(ev["when"], ctx, rng, f"{where} 的 when"):
            continue
        if "chance" in ev and rng.random() * 100 >= _eval(ev["chance"], ctx, rng, f"{where} 的 chance"):
            continue  # 隨機事件：條件成立後再擲機率
        _fire_one(scen, state, ev, ctx, rng, deltas, facts)
        fired.append(ev["id"])
    return fired


def _event_ready(scen: Scenario, state: dict, ev: dict) -> bool:
    """事件的固定限制：once 已觸發過、涉及的 NPC 是主角本人、不在 at 的地點、還在冷卻。"""
    if ev.get("once", True) and ev["id"] in state["fired_events"]:
        return False
    if state["player"]["id"] in scen.card_refs(ev):
        return False  # 事件涉及的 NPC 正是主角本人（以其他人物為主角時）
    if ev.get("at") and state["location"] not in ev["at"]:
        return False
    last = state.get("event_days", {}).get(ev["id"])
    return last is None or state["time"]["day"] - last >= int(ev.get("cooldown", 0))


def _fire_one(scen: Scenario, state: dict, ev: dict, ctx: dict, rng: random.Random, deltas: list[dict],
              facts: list[str]) -> None:
    where = f"事件「{ev['name']}」"
    state.setdefault("event_days", {})[ev["id"]] = state["time"]["day"]
    apply_effects(scen, state, ctx, ev.get("effects", {}), rng, deltas, where)
    if ev.get("fact"):
        text = _render(ev["fact"], ctx, rng, where)
        facts.append(text)
        if ev.get("chronicle", True):
            chronicle(scen, state, text)
    if ev.get("once", True):
        state["fired_events"].append(ev["id"])


def director_events(scen: Scenario, state: dict) -> list[dict]:
    """敘事導演現在可以抽的世界事件：寫了 weight、固定限制都通過、when 成立（運算式錯誤的略過）。"""
    out = []
    for ev in scen.events:
        if "weight" not in ev or not _event_ready(scen, state, ev):
            continue
        try:
            ok = evaluate(ev["when"], build_ctx(scen, state, ev.get("npc"), False, []), random.Random(0))
        except ExprError:
            ok = False
        if ok:
            out.append(ev)
    return out


def fire_director_event(scen: Scenario, state: dict, ev_id: str, rng: random.Random, deltas: list[dict],
                        facts: list[str]) -> bool:
    """觸發導演抽到的事件（回合結算時；when 再檢查一次，不成立就不觸發）。"""
    ev = next((e for e in scen.events if e["id"] == ev_id and "weight" in e), None)
    if ev is None or not _event_ready(scen, state, ev):
        return False
    ctx = build_ctx(scen, state, ev.get("npc"), False, [])
    if not _eval(ev["when"], ctx, rng, f"事件「{ev['name']}」的 when"):
        return False
    _fire_one(scen, state, ev, ctx, rng, deltas, facts)
    return True


def _check_endings(scen: Scenario, state: dict, rng: random.Random) -> dict | None:
    """回合結束時檢查劇本結局（endings），第一個成立的結局生效，遊戲隨即結束。"""
    pid = state["player"]["id"]
    for end in scen.meta.get("endings", []):
        if end.get("for") and pid not in end["for"]:
            continue
        if pid in scen.card_refs(end):
            continue
        ctx = build_ctx(scen, state)
        if _eval(end["when"], ctx, rng, f"結局「{end['name']}」的 when"):
            state["ending"] = {"id": end["id"], "name": end["name"], "kind": end.get("kind", "normal"),
                               "text": _render(end.get("text", ""), ctx, rng, f"結局「{end['name']}」")}
            chronicle(scen, state, f"結局：{end['name']}")
            return state["ending"]
    if not state["player"].get("alive", True):   # 主角死亡：世界沒有寫對應的結局時用內建的
        state["ending"] = {"id": DEATH_ENDING, "name": "殞落", "kind": "bad",
                           "text": f"{state['player']['name']}的旅程在這裡畫下了句點。"}
        chronicle(scen, state, "結局：殞落")
        return state["ending"]
    return None


def chronicle(scen: Scenario, state: dict, text: str) -> None:
    """寫入大事記：由規則產生、永不遺失的重要經歷（事件、關係分級變化），供說書人長期記憶。"""
    state.setdefault("chronicle", []).append(
        {"turn": state["turn"], "when": time_text(scen, state), "text": text})


def _render(text: str, ctx: dict, rng: random.Random, where: str) -> str:
    try:
        return render(text, ctx, rng)
    except ExprError as e:
        raise RuleError(f"{where} 的 fact：{e}") from e


# === 安排出場 ===

def summon_block(scen: Scenario, state: dict, npc: str) -> str | None:
    """這個人物現在不能安排出場的原因（可以時回傳 None）。由人物卡的 summon 決定（劇本可用 cast 覆寫）：
    false 不能；{"when", "deny_text"} 有條件（npc 是要安排的人物）；沒寫或 true 不限制
    （不限次數、不耗時、不看關係：讓玩家改變局勢的工具）。"""
    sm = (scen.characters.get(npc) or {}).get("summon")
    if sm is False:
        return f"{state['npcs'][npc]['name']}不能安排出場"
    if isinstance(sm, dict):
        ctx = build_ctx(scen, state, npc)
        try:   # 條件寫錯時不讓整個畫面出錯：當作不能安排，把錯誤當原因顯示
            if not evaluate(sm["when"], ctx):
                return render(sm.get("deny_text") or "{npc.name}現在不會應你的安排而來", ctx)
        except ExprError as e:
            return f"安排出場的條件（summon.when）有錯誤：{e}"
    return None


def summon(scen: Scenario, state: dict, npc: str, reason: str = "") -> None:
    """排入安排出場：下一回合開始時人物來到主角所在地，說書人把登場寫進那一回合（巧遇、救援、偷襲……依 reason）。"""
    if npc not in state["npcs"]:
        raise InvalidAction(f"沒有「{npc}」這個人物")
    blocked = summon_block(scen, state, npc)
    if blocked:
        raise InvalidAction(blocked)
    if npc in present_npcs(state):
        raise InvalidAction(f"{state['npcs'][npc]['name']}已經在場")
    queue = state.setdefault("summons", [])
    if any(s["npc"] == npc for s in queue):
        raise InvalidAction(f"已經安排了{state['npcs'][npc]['name']}出場")
    queue.append({"npc": npc, "reason": str(reason or "").strip()})


def cancel_summon(state: dict, npc: str) -> None:
    state["summons"] = [s for s in state.get("summons", []) if s["npc"] != npc]


def process_summons(scen: Scenario, state: dict) -> list[str]:
    """回合開始（意圖解析之前，讓玩家這回合就能和來的人互動）：排隊的人物來到主角所在地
    （位置覆寫到主角離開為止），記入大事記。回傳給說書人的事實。"""
    facts = []
    here = state["location"]
    place = scen.locations[here]["name"]
    for s in state.get("summons", []):
        npc = state["npcs"].get(s["npc"])
        if npc is None or npc["location"] == here:   # 排隊之後已經自己走來了
            continue
        npc["override"] = {"location": here, "until": "leave"}
        reason = s.get("reason", "")
        chronicle(scen, state, f"{npc['name']}來到了{place}" + (f"（{reason}）" if reason else ""))
        how = f"出場方式：{reason}" if reason else "像是巧遇"
        facts.append(f"{npc['name']}在這一回合來到{place}，{how}（請把登場自然地寫進本回合的敘事）")
    state["summons"] = []
    refresh_npc_locations(scen, state)
    return facts


# === 手動送客 ===

def is_temporary(state: dict, cid: str) -> bool:
    """臨時出場：在場、不是同行者，而且是因為位置覆寫（安排出場、事件、分道揚鑣）才在這裡，不是照行程。"""
    npc = state["npcs"].get(cid)
    ov = (npc or {}).get("override")
    return (npc is not None and cid in present_npcs(state) and cid not in state.get("party", [])
            and bool(ov) and ov.get("location") == state["location"])


def send_off(state: dict, npc: str, reason: str = "") -> None:
    """排入送客：下一回合開始時臨時出場的人物離開，說書人把告別寫進那一回合。不占回合，送出前可取消。"""
    if npc not in state["npcs"]:
        raise InvalidAction(f"沒有「{npc}」這個人物")
    name = state["npcs"][npc]["name"]
    if not is_temporary(state, npc):
        raise InvalidAction(f"{name}不是臨時出場的人物（同行者請用「分道揚鑣」，照行程在這裡的人不能送走）")
    queue = state.setdefault("send_offs", [])
    if any(s["npc"] == npc for s in queue):
        raise InvalidAction(f"已經安排了{name}離開")
    queue.append({"npc": npc, "reason": str(reason or "").strip()})


def cancel_send_off(state: dict, npc: str) -> None:
    state["send_offs"] = [s for s in state.get("send_offs", []) if s["npc"] != npc]


def _schedule_leaves(scen: Scenario, state: dict, cid: str, here: str) -> dict:
    """行程上第一個不在 here 的時段（從下一個時段起找一天）；整天都在這裡時是明天的同一時段。"""
    sched = scen.characters[cid].get("schedule") or {}
    n = now_ticks(scen, state) // scen.calendar.per_slot
    for k in range(1, scen.calendar.slots + 1):
        day, slot = divmod(n + k, scen.calendar.slots)
        if sched.get(scen.time_slots[slot], sched.get("default", "away")) != here:
            return {"day": day, "slot": slot}
    day, slot = divmod(n + scen.calendar.slots, scen.calendar.slots)
    return {"day": day, "slot": slot}


def process_send_offs(scen: Scenario, state: dict) -> list[str]:
    """回合開始（意圖解析之前，和 process_summons 同時）：排隊的人物解除位置覆寫、回到自己的行程；
    行程剛好也在這裡時，先離開到行程第一次不在這裡的時段（之後照行程走，避免同一回合送走又照行程回來）。
    記入大事記，回傳給說書人的告別事實。"""
    facts = []
    here = state["location"]
    place = scen.locations[here]["name"]
    for s in state.get("send_offs", []):
        npc = state["npcs"].get(s["npc"])
        if npc is None or not is_temporary(state, s["npc"]):   # 排隊之後已經自己離開了
            continue
        npc.pop("override", None)
        refresh_npc_locations(scen, state)
        if npc["location"] == here:
            npc["override"] = {"location": "away", "until": _schedule_leaves(scen, state, s["npc"], here)}
        reason = s.get("reason", "")
        chronicle(scen, state, f"{npc['name']}離開了{place}" + (f"（{reason}）" if reason else ""))
        how = f"離開的原因：{reason}" if reason else "告辭離去"
        facts.append(f"{npc['name']}在這一回合離開了{place}，{how}（請把告別自然地寫進本回合的敘事，之後{npc['name']}不再在場）")
    state["send_offs"] = []
    refresh_npc_locations(scen, state)
    return facts


# === 內建行動 ===

def _builtin_before(scen: Scenario, state: dict, action: dict, kind: str, rid: str | None,
                    deltas: list[dict], facts: list[str], rng) -> dict | None:
    """內建行動在一般效果之前的特殊處理。回傳出口資訊（前往時）。"""
    b = action.get("builtin")
    pname = state["player"]["name"]
    if b == "go":
        ex = geo.exit_info(scen, state["location"], rid)
        left = state["location"]
        state["location"] = rid
        mark_visited(state)
        stayed = release_on_leave(scen, state, left)
        if stayed:
            names = "、".join(state["npcs"][c]["name"] for c in stayed)
            facts.append(f"{names}沒有跟來，留在了{scen.locations[left]['name']}")
        via = f"{ex['desc']}，" if ex.get("desc") else ""
        facts.append(f"{pname}{via}來到了{scen.locations[rid]['name']}")
        return ex
    if b == "take":
        obj = scen.objects[rid][1]
        state.setdefault("taken", []).append(rid)
        apply_effects(scen, state, build_ctx(scen, state), {f"inv.{obj['item']}": 1}, rng, deltas, "撿起")
        item_name = items.catalog(scen).get(obj["item"], {}).get("name", obj["item"])
        # 環境物常是容器或擺設（書架、櫥窗），名稱和物品不同時寫成「從…取得」，免得說書人寫成搬走了書架
        facts.append(f"{pname}撿起了{obj['name']}" if item_name == obj["name"] else f"{pname}從{obj['name']}取得了{item_name}")
    elif b == "drop":
        apply_effects(scen, state, build_ctx(scen, state), {f"inv.{rid}": -1}, rng, deltas, "丟棄")
    elif b == "look":
        facts.append(f"{pname}仔細端詳{target_label(scen, state, kind, rid)}")
    elif b == "invite":
        join_party(scen, state, rid)
        text = f"{state['npcs'][rid]['name']}答應與{pname}同行"
        facts.append(text)
        chronicle(scen, state, text)
    elif b == "dismiss":
        leave_party(scen, state, rid)
        text = f"{state['npcs'][rid]['name']}與{pname}分道揚鑣，留在了{scen.locations[state['location']]['name']}"
        facts.append(text)
        chronicle(scen, state, text)
    elif b == "exit":
        state["mode"] = None
    return None


def target_label(scen: Scenario, state: dict, kind: str, rid: str | None) -> str:
    if kind == "self":
        return "自己"
    if kind == "here":
        return "四周"
    return target_name(scen, state, make_ref(kind, rid))


def mark_visited(state: dict) -> None:
    """把目前地點記成去過（路線圖只畫去過的地點和它們的鄰居，0.13.0）。"""
    v = state.setdefault("visited", [])
    if state["location"] not in v:
        v.append(state["location"])


def resolve(scen: Scenario, state: dict, action_id: str, target: str | None,
            rng: random.Random, player_input: str = "", arrivals: list[str] | None = None,
            item: str | None = None, goal: str | None = None, director_event: str | None = None) -> dict:
    """執行一回合的行動裁定，直接修改 state，回傳本回合的裁定結果（給說書人與顯示用）。
    target 是對象 ref（見本模組開頭）；沒有對象的行動傳 "self"。
    item 是組合互動（行動有 with_item）時玩家選的物品 id；只有一件可用時可以不給。其他行動忽略 item。
    arrivals 是回合開始時 process_summons、process_send_offs 產生的事實。
    goal 是「前往」的最終目的地（自動尋路，0.12.0）：走完第一站後沿耗時最短的路線繼續走，
    每一站觸發進入事件，被打斷（有敘事的事件、開戰、倒下）就停在那一站；一回合最多 MAX_HOPS 站。
    director_event 是敘事導演這一回合抽到的世界事件（game_director，寫了 weight 的事件），和一般事件一起觸發。"""
    state[HOOKED] = []
    state[combat.TMP] = {"facts": [], "fallen": [], "cover": {}}
    state[quests.TMP] = {"facts": [], "talked": [], "given": []}
    try:
        out = _resolve(scen, state, action_id, target, rng, player_input, arrivals, item, goal, director_event)
        mark_visited(state)   # 事件、效果把主角帶走時也算去過
        mark_met(state)
        return out
    finally:
        state.pop(HOOKED, None)
        state.pop(combat.TMP, None)
        state.pop(quests.TMP, None)


def _resolve(scen: Scenario, state: dict, action_id: str, target: str | None, rng: random.Random,
             player_input: str, arrivals: list[str] | None, item: str | None, goal: str | None = None,
             director_event: str | None = None) -> dict:
    target = target or "self"
    action = find_action(scen, state, action_id)
    if action is None:
        raise InvalidAction(f"沒有「{action_id}」這個行動，或目前的模式不能用")
    refresh_npc_locations(scen, state)        # 位置覆寫可能在回合之間被改過（到期、修改）
    facts: list[str] = list(arrivals or [])   # process_summons 的結果（Game.play 在意圖解析前處理）
    options = target_options(scen, state, action)
    if target not in options:
        raise InvalidAction(f"「{action['name']}」目前不能以「{target_name(scen, state, target) or '自己'}」為對象")

    kind, rid = parse_ref(target)
    where = f"行動「{action['name']}」"
    if action.get("with_item"):
        usable = with_item_options(state, action)
        if item is None and len(usable) == 1:
            item = usable[0]
        if item not in usable:
            names = "、".join(items.catalog(scen).get(i, {}).get("name", i) for i in usable)
            raise InvalidAction(f"「{action['name']}」要選一件物品來用（可用：{names}）")
        if not _requires_ok(scen, state, action, target, item):
            raise InvalidAction(f"「{action['name']}」不能用{target_name(scen, state, make_ref('item', item))}")
    else:
        item = None
    deltas: list[dict] = []
    quests.process_abandons(scen, state, rng, deltas)   # 玩家在回合之間放棄的任務（事實在回合結尾交出）
    weather_before = current_weather(scen, state)
    mode_before = mode_name(scen, state)
    fighting = combat.active(scen, state)   # 回合開始時就在戰鬥：主角出手後敵我都出手（剛進入戰鬥的這一回合不算）
    entered = action.get("builtin") == "go"
    tmp = combat.tmp(state)

    def flush_combat():   # 戰鬥事實（生成雜兵、出招、倒下、死亡）照發生順序接在後面
        facts.extend(tmp["facts"])
        tmp["facts"] = []

    exit_info = _builtin_before(scen, state, action, kind, rid, deltas, facts, rng)
    npc_target = npc_of(state, target)
    if kind in (trade.WARE, trade.OFFER):   # 交易的物品就是運算式的 with_item
        item_ctx = trade.split(rid)[1]
        ctx = build_ctx(scen, state, npc_target, with_item=item_ctx)
    else:
        ctx = build_ctx(scen, state, npc_target or rid, with_item=item or "")

    apply_effects(scen, state, ctx, action.get("cost", {}), rng, deltas, f"{where} 的 cost")
    if item and action["with_item"][item] > 0:
        apply_effects(scen, state, ctx, {f"inv.{item}": -action["with_item"][item]}, rng, deltas, f"{where} 的 with_item")

    check = None
    if action.get("builtin") == "move":   # 主角出招（招式在戰鬥中展開成的行動）
        check = combat.use_move(scen, state, state["player"]["id"], action["move"], combat.unit_of_ref(state, target),
                                rng, deltas)["check"]
        block = {}
    elif action.get("check"):
        check = run_check(scen, state, action, target, ctx, rng, where)
        oc = check["outcome"]
        block = action.get(oc) or action.get("success" if oc in ("crit", "success") else "failure") or {}
    else:
        block = action
    ok = check is None or check["outcome"] in ("crit", "success")
    if action.get("builtin") == "retreat":   # 撤退、掩護：沒有檢定或檢定成功時才生效（世界可以替它們加上檢定）
        facts.append(combat.withdraw(scen, state, rid) if ok
                     else f"{state['player']['name']}沒能把{state['npcs'][rid]['name']}拖離戰場")
    elif action.get("builtin") == "cover":
        facts.append(combat.cover(state, state["player"]["id"], rid) if ok
                     else f"{state['player']['name']}沒能趕到{state['npcs'][rid]['name']}身前")
    elif action.get("builtin") in TRADE_BUILTINS:
        trade.perform(scen, state, action, rid, ok, ctx, rng, deltas, facts)
    elif action.get("builtin") == "loot":
        trade.loot(scen, state, ctx, rng, deltas, facts)
    elif action.get("builtin") == "use":
        if ok:
            items.use_item(scen, state, rid, ctx, rng, deltas, facts)
        else:
            facts.append(f"{state['player']['name']}沒能順利使用{target_name(scen, state, target)}")
    if npc_target and action.get("builtin") not in ("look", "steal", "dismiss"):   # 任務的「和人物交談」
        quests.note_talk(state, npc_target)
    apply_effects(scen, state, ctx, block.get("effects", {}), rng, deltas, where)
    grow_skill(scen, state, action, target, check["outcome"] if check else None, ctx, rng, deltas)
    if block.get("fact"):
        text = _render(block["fact"], {**ctx, "skill": {"id": rid, "name": target_name(scen, state, target)}}
                       if kind == "skill" else ctx, rng, where)
        facts.append(text)
        if block.get("chronicle"):
            chronicle(scen, state, text)
    if fighting and combat.active(scen, state):   # 同行者、敵方出手
        combat.round_(scen, state, rng, deltas)
    flush_combat()

    # 時間推進可能讓 NPC 依行程離開或到來：產生事實，讓說書人寫出離場/登場，而不是讓人物憑空消失
    if kind == "slot":   # 等待到某個時段
        ticks = wait_until_ticks(scen, state, rid)
    else:
        ticks = duration(scen, state, action, ctx, rng, exit_info)
    before = present_npcs(state)
    prev_day = state["time"]["day"]
    state["turn"] += 1
    # 跨好幾個時段的行動（等待、睡覺、修練…）逐個時段推進：途中的跨日、時段事件產生敘事事實
    # （或開打、主角倒下）就停下，剩下的時間不再經過。移動一次走完（路上沒有地點可以停）。
    segs = [ticks] if entered else _segments(scen, state, ticks)
    t0 = now_ticks(scen, state)
    crossed: list[str] = []    # 整個回合經過的時段（任務的時段階段、回合結果用）
    events_mid: list[str] = []
    seg_day, seg_crossed, interrupted = False, [], False   # 最後一次檢查事件用的：還沒檢查過的那一段
    for i, seg in enumerate(segs):
        start = now_ticks(scen, state)
        seg_day, seg_crossed = advance_time(scen, state, seg, rng)
        crossed += [c for c in seg_crossed if c not in crossed]
        tick_statuses(scen, state, start, now_ticks(scen, state), rng, deltas)
        if i == len(segs) - 1:
            break
        fired_now = _fire_events(scen, state, rng, seg_day, False, seg_crossed, deltas, facts, time_only=True)
        events_mid += fired_now
        seg_day, seg_crossed = False, []   # 這一段的跨日、時段事件已經檢查過
        loud = any(ev.get("fact") and ev.get("interrupt", True) for ev in scen.events if ev["id"] in fired_now)
        if loud or (not fighting and combat.active(scen, state)) or not state["player"].get("alive", True):
            interrupted = True
            facts.append(f"{state['player']['name']}的「{action['name']}」因此中斷了")
            break
    stopped_here = False   # 自動尋路時已經在目前這一站觸發過進入事件（最後一次檢查不再算進入）
    if entered and goal and goal in scen.locations and goal != state["location"] and not interrupted:
        path = geo.route(scen, state, build_ctx(scen, state), state["location"], goal) or []
        for nxt in path[1:MAX_HOPS]:
            fired_now = _fire_events(scen, state, rng, seg_day, True, seg_crossed, deltas, facts)
            events_mid += fired_now
            seg_day, seg_crossed, stopped_here = False, [], True
            loud = any(ev.get("fact") and ev.get("interrupt", True) for ev in scen.events if ev["id"] in fired_now)
            here_name = scen.locations[state["location"]]["name"]
            if loud or combat.active(scen, state) or not state["player"].get("alive", True):
                interrupted = True
                facts.append(f"{state['player']['name']}在{here_name}停了下來，沒有繼續趕路")
                break
            hop_ctx = build_ctx(scen, state)
            if nxt not in geo.open_exits(scen, state, hop_ctx):
                break
            ex = geo.exit_info(scen, state["location"], nxt)
            left = state["location"]
            state["location"] = nxt
            mark_visited(state)
            stopped_here = False
            stayed = release_on_leave(scen, state, left)
            if stayed:
                names = "、".join(state["npcs"][c]["name"] for c in stayed)
                facts.append(f"{names}沒有跟來，留在了{here_name}")
            via = f"{ex['desc']}，" if ex.get("desc") else ""
            facts.append(f"{state['player']['name']}經過{here_name}繼續趕路，{via}來到了{scen.locations[nxt]['name']}")
            start = now_ticks(scen, state)
            seg_day, seg_crossed = advance_time(scen, state, duration(scen, state, action, hop_ctx, rng, ex), rng)
            crossed += [c for c in seg_crossed if c not in crossed]
            tick_statuses(scen, state, start, now_ticks(scen, state), rng, deltas)
            if not state["player"].get("alive", True):
                break
    new_day = state["time"]["day"] > prev_day
    ticks = now_ticks(scen, state) - t0   # 被打斷時是實際經過的時間
    if kind == "slot" and not interrupted:
        facts.append(f"{state['player']['name']}在{scen.locations[state['location']]['name']}一直待到了{rid}")
    after = present_npcs(state)
    here = scen.locations[state["location"]]["name"]
    if not entered:
        for cid in before:
            if cid not in after:
                facts.append(f"時候到了，{state['npcs'][cid]['name']}在本回合結尾離開了{here}")
        for cid in after:
            if cid not in before:
                facts.append(f"{state['npcs'][cid]['name']}在本回合結尾來到了{here}")
    if new_day:
        facts += _calendar_facts(scen, state, after, prev_day)
    events = events_mid + _fire_events(scen, state, rng, seg_day, entered and not stopped_here, seg_crossed, deltas, facts)
    if director_event and fire_director_event(scen, state, director_event, rng, deltas, facts):
        events.append(director_event)
    weather_now = current_weather(scen, state)   # 跨時段重骰、事件或行動覆寫、走進固定天氣的地點
    if weather_now != weather_before and weather_now:
        facts.append(f"天氣由「{weather_before}」轉為「{weather_now}」" if weather_before else f"天氣：{weather_now}")

    if tmp.pop("ambush", False) and not fighting and combat.active(scen, state):   # 偷襲：敵方先出手
        combat.enemies_act(scen, state, rng, deltas)
    flush_combat()
    _update_focus(state, "npc" if npc_target else kind, npc_target or rid, action.get("builtin"))
    _mode_auto_exit(scen, state, rng)
    mode_after = mode_name(scen, state)
    if fighting and not combat.active(scen, state):
        combat.end(scen, state)
    if mode_after != mode_before:
        if mode_before:
            facts.append(f"「{mode_before}」結束了")
        if mode_after:
            names = [state["npcs"][w["id"]]["name"] for w in state["mode"]["with"] if w["id"] in state["npcs"]]
            names += [combat.name(state, u) for u in combat.sides(scen, state)["enemy"] if combat.is_foe(u)]
            facts.append(f"進入「{mode_after}」" + (f"，對手：{'、'.join(names)}" if names else ""))

    facts += quests.update(scen, state, rng, deltas, crossed)
    merged = _merge_deltas(deltas)
    create.note_turn(scen, state, npc_target, kind, rid, merged)   # AI 新增事物的互動紀錄
    for text, keep in _tier_facts(scen, merged):
        facts.append(text)
        if keep:
            chronicle(scen, state, text)
    facts += items.change_facts(scen, state, merged)
    revealed, revealed_names = [], []
    for entry in memory.reveal_secrets(scen, state, player_input):
        ctx = build_ctx(scen, state)
        text = _render(entry.get("reveal_text") or f"{state['player']['name']}得知了「{entry['name']}」",
                       ctx, rng, f"秘密「{entry['name']}」")
        facts.append(text)
        chronicle(scen, state, text)
        revealed.append(entry["id"])
        revealed_names.append(entry["name"])
    ending = _check_endings(scen, state, rng)
    return {
        "action": action["id"],
        "action_name": action["name"],
        "builtin": action.get("builtin"),
        "target": target,
        "target_kind": kind,
        "target_name": target_name(scen, state, target),
        "item": item,
        "item_name": items.catalog(scen).get(item, {}).get("name", item) if item else "",
        "check": check,
        "deltas": merged,
        "facts": facts,
        "events": events,
        "ticks": ticks,
        "new_day": new_day,
        "crossed": crossed,
        "focus": list(state.get("focus", [])),
        "mode": mode_after,
        "ending": ending,
        "revealed": revealed,
        "revealed_names": revealed_names,
    }
