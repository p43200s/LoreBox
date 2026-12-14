"""交易：人物身上的物品、商店、買賣、贈送、索取、偷竊與搜刮（內建行動，見 game_scenario 的 TRADE_BUILTINS）。

和 game_rules 一樣不碰 LLM。價格、庫存、成敗全由程式決定，說書人只拿到結果。

- 人物卡 inventory：{物品: 數量}，開局放進 state["npcs"][id]["inv"]（運算式 npc.inv.<物品>）。
- 人物卡 shop：[{"item", "price"?, "stock"?}]。price 沒寫時用物品的 value，可以寫運算式（npc 是店主）；
  stock 沒寫＝賣不完，有寫時存在 state["npcs"][id]["stock"]。只有開了商店的人物會收購：
  收購價＝售價（沒賣這個物品時用物品的 value）×world.json trade.sell_ratio（預設 0.5），無條件捨去，0 不收。
- world.json trade.currency：貨幣（一個物品）。沒有貨幣時不能買賣，贈送、索取、偷竊照常。
- 人物卡 on_give：[{"items"?, "when"?, "effects", "fact"}]，收到東西時第一個符合的生效（with_item 是收到的物品）。
- 偷竊失手：對方對主角的關係值依 trade.steal_penalty 變化；沒寫時每個數值關係值降低全距的 20%（沒有上下限時降 10）。
- 搜刮：具名人物死亡時身上的物品、雜兵倒下時依敵人範本的 loot 擲出的物品，留在死亡的地點
  （state["drops"][地點] = {物品: 數量}），「搜刮」一次全部拿走。

對象 ref：ware:<人物>.<物品>（人物的東西：購買、索取、偷竊）、offer:<人物>.<物品>（主角的東西：出售、贈送）。
"""
import random

import game_items as items
import game_quests as quests
from game_scenario import TRADE_BUILTINS, Scenario, is_tag
from game_state import build_ctx, present_npcs

WARE, OFFER = "ware", "offer"
OWN_ITEM = {"buy": WARE, "ask": WARE, "steal": WARE, "sell": OFFER, "give": OFFER}   # 選單上的東西是誰的
DEFAULT_PENALTY_SHARE = 0.2


def _rules():
    import game_rules   # game_rules 也 import 本模組（延後 import 避免循環）
    return game_rules


def split(rid: str) -> tuple[str, str]:
    cid, _, iid = rid.partition(".")
    return cid, iid


def _shop(scen: Scenario, cid: str) -> list[dict]:
    return scen.characters.get(cid, {}).get("shop") or []


def _entry(scen: Scenario, cid: str, iid: str) -> dict | None:
    return next((s for s in _shop(scen, cid) if s["item"] == iid), None)


def buy_price(scen: Scenario, state: dict, cid: str, entry: dict) -> int:
    p = entry.get("price")
    if p is None:
        p = items.catalog(scen)[entry["item"]].get("value", 0)
    elif isinstance(p, str):   # 運算式：npc 是店主。不擲骰（固定亂數），顯示的價格和成交的價格一樣
        p = _rules()._eval(p, build_ctx(scen, state, cid), random.Random(0),
                           f"人物「{cid}」商店的「{entry['item']}」售價")
    return max(0, int(round(p)))


def sell_price(scen: Scenario, state: dict, cid: str, iid: str) -> int:
    """開店的人物收購這件物品的價格；0 表示不收。"""
    if not _shop(scen, cid) or iid == scen.trade["currency"]:
        return 0
    entry = _entry(scen, cid, iid)
    base = buy_price(scen, state, cid, entry) if entry else items.catalog(scen).get(iid, {}).get("value", 0)
    return int(base * scen.trade["sell_ratio"])


def _in_stock(state: dict, cid: str, iid: str) -> bool:
    stock = state["npcs"][cid].get("stock", {})
    return iid not in stock or stock[iid] > 0


def candidates(scen: Scenario, state: dict, action: dict) -> list[str]:
    """交易行動可選的對象（在場人物＋物品）。買不起、沒庫存、對方沒有的不列。"""
    b = action["builtin"]
    cur = scen.trade["currency"]
    cat = items.catalog(scen)
    inv = state.get("inv", {})
    out = []
    for cid in present_npcs(state):
        npc = state["npcs"][cid]
        if b == "buy" and cur:
            out += [f"{WARE}:{cid}.{s['item']}" for s in _shop(scen, cid) if s["item"] in cat
                    and _in_stock(state, cid, s["item"]) and inv.get(cur, 0) >= buy_price(scen, state, cid, s)]
        elif b == "sell" and cur:
            out += [f"{OFFER}:{cid}.{i}" for i, n in inv.items() if n > 0 and i in cat and sell_price(scen, state, cid, i) > 0]
        elif b == "give":
            out += [f"{OFFER}:{cid}.{i}" for i, n in inv.items() if n > 0 and i in cat]
        elif b in ("ask", "steal"):   # 隱藏物品不列（說書人與玩家都不該知道它在那裡）
            out += [f"{WARE}:{cid}.{i}" for i, n in npc.get("inv", {}).items()
                    if n > 0 and i in cat and not cat[i].get("hidden")]
    return out


def ref_name(scen: Scenario, state: dict, kind: str, rid: str) -> str:
    cid, iid = split(rid)
    who = state["npcs"].get(cid, {}).get("name", cid)
    it = items.catalog(scen).get(iid, {}).get("name", iid)
    return f"{who}的{it}" if kind == WARE else f"{it}（給{who}）"


def option_name(scen: Scenario, state: dict, action: dict, ref: str) -> str | None:
    """選單上的對象名稱（買賣附上價格）；不是交易行動時回傳 None。"""
    b = action.get("builtin")
    kind, _, rid = ref.partition(":")
    if b not in TRADE_BUILTINS or kind not in (WARE, OFFER):
        return None
    cid, iid = split(rid)
    cur = items.catalog(scen).get(scen.trade["currency"] or "", {}).get("name", "")
    it = items.catalog(scen).get(iid, {}).get("name", iid)
    who = state["npcs"].get(cid, {}).get("name", cid)
    if b == "buy" and (entry := _entry(scen, cid, iid)):
        stock = state["npcs"][cid].get("stock", {}).get(iid)
        return f"{who}的{it}（{buy_price(scen, state, cid, entry)} {cur}" + (f"，剩 {stock} 件）" if stock is not None else "）")
    if b == "sell":
        return f"{it}賣給{who}（{sell_price(scen, state, cid, iid)} {cur}）"
    return ref_name(scen, state, kind, rid)


# === 執行 ===

def _move(scen: Scenario, state: dict, ctx: dict, effects: dict, rng, deltas: list[dict], where: str) -> None:
    _rules().apply_effects(scen, state, ctx, effects, rng, deltas, where)


def perform(scen: Scenario, state: dict, action: dict, rid: str, ok: bool, ctx: dict, rng,
            deltas: list[dict], facts: list[str]) -> None:
    """交易行動的結果（在檢定之後；ok 是檢定是否成功，沒有檢定時為 True）。"""
    b = action["builtin"]
    cid, iid = split(rid)
    cat = items.catalog(scen)
    p, who, it = state["player"]["name"], state["npcs"][cid]["name"], cat[iid]["name"]
    cur = scen.trade["currency"]
    where = f"行動「{action['name']}」"
    if not ok:
        if b == "steal":
            facts.append(f"{p}想偷{who}的{it}，被{who}當場發現了")
            _move(scen, state, ctx, _penalty(scen, cid), rng, deltas, f"{where}失手")
        elif b == "ask":
            facts.append(f"{who}拒絕了{p}的請求，不肯把{it}交出來")
        else:
            facts.append(f"{p}想{action['name']}{it}，但沒有談成")
        return
    if b == "buy":
        price = buy_price(scen, state, cid, _entry(scen, cid, iid))
        _move(scen, state, ctx, {f"inv.{cur}": -price, f"inv.{iid}": 1}, rng, deltas, where)
        stock = state["npcs"][cid].setdefault("stock", {})
        if iid in stock:
            stock[iid] -= 1
        facts.append(f"{p}向{who}買下了{it}，付了 {price} {cat[cur]['name']}")
    elif b == "sell":
        price = sell_price(scen, state, cid, iid)
        _move(scen, state, ctx, {f"inv.{iid}": -1, f"inv.{cur}": price, f"npcs.{cid}.inv.{iid}": 1}, rng, deltas, where)
        facts.append(f"{p}把{it}賣給了{who}，換得 {price} {cat[cur]['name']}")
    elif b == "give":
        _move(scen, state, ctx, {f"inv.{iid}": -1, f"npcs.{cid}.inv.{iid}": 1}, rng, deltas, where)
        facts.append(f"{p}把{it}交給了{who}")
        quests.note_give(state, cid, iid)
        _on_give(scen, state, cid, iid, rng, deltas, facts)
    elif b == "ask":
        _move(scen, state, ctx, {f"npcs.{cid}.inv.{iid}": -1, f"inv.{iid}": 1}, rng, deltas, where)
        facts.append(f"{who}答應了{p}的請求，把{it}交給了{p}")
    elif b == "steal":
        _move(scen, state, ctx, {f"npcs.{cid}.inv.{iid}": -1, f"inv.{iid}": 1}, rng, deltas, where)
        facts.append(f"{p}趁{who}不注意，偷走了{who}身上的{it}（{who}沒有察覺，敘事中不要讓{who}發現）")


def _on_give(scen: Scenario, state: dict, cid: str, iid: str, rng, deltas: list[dict], facts: list[str]) -> None:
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


def _penalty(scen: Scenario, cid: str) -> dict:
    """偷竊失手：對方對主角的關係值變化（效果路徑 npcs.<人物>.<關係值>）。"""
    pen = scen.trade["steal_penalty"]
    if pen is None:
        pen = {}
        for sid, sd in scen.relation_defs.items():
            if is_tag(sd):
                continue
            lo, hi = sd.get("min"), sd.get("max")
            span = hi - lo if isinstance(lo, (int, float)) and isinstance(hi, (int, float)) else None
            pen[sid] = -max(1, round(span * DEFAULT_PENALTY_SHARE)) if span else -10
    return {f"npcs.{cid}.{sid}": v for sid, v in pen.items()}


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
