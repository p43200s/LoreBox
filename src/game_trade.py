"""人物身上的物品、贈送與搜刮（內建行動，見 game_scenario 的 TRADE_BUILTINS）。

和 game_rules 一樣不碰 LLM。0.14.0 拿掉商店、貨幣、買賣、索取與偷竊：東西換手（付錢、買東西、討要、偷走）
改由回合後整理提議、程式檢查後套用（game_transfer）。

- 人物卡 inventory：{物品: 數量}，開局放進 state["npcs"][id]["inv"]（運算式 npc.inv.<物品>）。
- 人物卡 on_give：[{"items"?, "when"?, "effects", "fact"}]，收到東西時第一個符合的生效（with_item 是收到的物品）。
  「贈送」行動與 AI 提議的轉移（主角交給在場人物）都會觸發。
- 搜刮：具名人物死亡時身上的物品、雜兵倒下時依敵人範本的 loot 擲出的物品，留在死亡的地點
  （state["drops"][地點] = {物品: 數量}），「搜刮」一次全部拿走。

對象 ref：offer:<人物>.<物品>（主角的東西：贈送）。
"""
import game_items as items
import game_quests as quests
from game_scenario import TRADE_BUILTINS, Scenario
from game_state import build_ctx, present_npcs

WARE, OFFER = "ware", "offer"   # ware 已不再使用，保留常數讓舊的 ref 解析不出錯
OWN_ITEM = {"give": OFFER}   # 選單上的東西是誰的


def _rules():
    import game_rules   # game_rules 也 import 本模組（延後 import 避免循環）
    return game_rules


def split(rid: str) -> tuple[str, str]:
    cid, _, iid = rid.partition(".")
    return cid, iid


def candidates(scen: Scenario, state: dict, action: dict) -> list[str]:
    """贈送可選的對象（在場人物＋主角身上的物品）。"""
    cat = items.catalog(scen)
    inv = state.get("inv", {})
    return [f"{OFFER}:{cid}.{i}" for cid in present_npcs(state) for i, n in inv.items() if n > 0 and i in cat]


def ref_name(scen: Scenario, state: dict, kind: str, rid: str) -> str:
    cid, iid = split(rid)
    who = state["npcs"].get(cid, {}).get("name", cid)
    it = items.catalog(scen).get(iid, {}).get("name", iid)
    return f"{who}的{it}" if kind == WARE else f"{it}（給{who}）"


def option_name(scen: Scenario, state: dict, action: dict, ref: str) -> str | None:
    """選單上的對象名稱；不是物品類行動時回傳 None。"""
    kind, _, rid = ref.partition(":")
    if action.get("builtin") not in TRADE_BUILTINS or kind not in (WARE, OFFER):
        return None
    return ref_name(scen, state, kind, rid)


# === 執行 ===

def _move(scen: Scenario, state: dict, ctx: dict, effects: dict, rng, deltas: list[dict], where: str) -> None:
    _rules().apply_effects(scen, state, ctx, effects, rng, deltas, where)


def perform(scen: Scenario, state: dict, action: dict, rid: str, ok: bool, ctx: dict, rng,
            deltas: list[dict], facts: list[str]) -> None:
    """贈送的結果（在檢定之後；ok 是檢定是否成功，沒有檢定時為 True）。"""
    cid, iid = split(rid)
    p, who, it = state["player"]["name"], state["npcs"][cid]["name"], items.catalog(scen)[iid]["name"]
    if not ok:
        facts.append(f"{p}想把{it}交給{who}，但{who}沒有收下")
        return
    _move(scen, state, ctx, {f"inv.{iid}": -1, f"npcs.{cid}.inv.{iid}": 1}, rng, deltas, f"行動「{action['name']}」")
    facts.append(f"{p}把{it}交給了{who}")
    received(scen, state, cid, iid, rng, deltas, facts)


def received(scen: Scenario, state: dict, cid: str, iid: str, rng, deltas: list[dict], facts: list[str]) -> None:
    """人物收到主角的東西：任務的「交付」與人物卡的 on_give。"""
    quests.note_give(state, cid, iid)
    R = _rules()
    ctx = build_ctx(scen, state, cid, with_item=iid)
    for i, g in enumerate(scen.characters[cid].get("on_give") or []):
        where = f"人物「{cid}」的 on_give[{i}]"
        if "items" in g and iid not in g["items"]:
            continue
        if "when" in g and not R._eval(g["when"], ctx, rng, f"{where} 的 when"):
            continue
        R.apply_effects(scen, state, ctx, g.get("effects", {}), rng, deltas, where)
        if g.get("fact"):
            facts.append(R._render(g["fact"], ctx, rng, where))
        return


# === 遺留物與搜刮 ===

def drops_here(state: dict) -> dict:
    return state.get("drops", {}).get(state["location"], {})


def _drop(state: dict, loc: str, iid: str, n: int) -> None:
    if n > 0:
        pile = state.setdefault("drops", {}).setdefault(loc, {})
        pile[iid] = pile.get(iid, 0) + n


def npc_died(scen: Scenario, state: dict, cid: str) -> None:
    """具名人物死亡：身上的物品留在主角所在地（戰鬥的地點）。"""
    inv = state["npcs"][cid].get("inv") or {}
    for iid, n in inv.items():
        _drop(state, state["location"], iid, n)
    state["npcs"][cid]["inv"] = {}


def foe_died(scen: Scenario, state: dict, foe: dict, rng) -> None:
    """雜兵倒下：依敵人範本的 loot 擲出掉落物。"""
    R = _rules()
    known = items.catalog(scen)
    for i, lt in enumerate(scen.enemies.get(foe.get("enemy"), {}).get("loot") or []):
        if lt["item"] not in known or rng.random() >= lt.get("chance", 1):
            continue
        n = lt.get("count", 1)
        if isinstance(n, str):
            n = R._eval(n, build_ctx(scen, state), rng, f"敵人「{foe.get('enemy')}」的 loot[{i}] 的 count")
        _drop(state, state["location"], lt["item"], int(n))


def loot(scen: Scenario, state: dict, ctx: dict, rng, deltas: list[dict], facts: list[str]) -> None:
    """搜刮：這裡遺留的東西一次全拿。"""
    pile = state.get("drops", {}).pop(state["location"], {})
    cat = items.catalog(scen)
    got = {i: n for i, n in pile.items() if i in cat and n > 0}
    _move(scen, state, ctx, {f"inv.{i}": n for i, n in got.items()}, rng, deltas, "搜刮")
    names = "、".join(cat[i]["name"] + (f"×{n}" if n > 1 else "") for i, n in got.items())
    facts.append(f"{state['player']['name']}搜刮了留在這裡的東西：{names}" if names
                 else f"{state['player']['name']}搜了一遍，沒找到什麼")
