"""物品轉移（0.14.0）：說書人寫出東西換手（買賣、付錢、贈送、討要、偷走、用掉）後，回合後整理提議
[{item, qty, from, to}]，本模組檢查後套用。不碰 LLM。

取代 0.13 的商店、貨幣與買賣規則：多種貨幣、以物易物都只是兩筆轉移。

- 一方：player（主角）、在場人物 id、here（這裡的地上，見 game_trade 的 drops）、none（交給沒有名字的人或用掉；
  只能當去處，不能憑空拿到東西——要向店家買，店家人物卡要寫 inventory）。
- 檢查：物品存在、數量是 1～上限（world.json ai.items，0＝關閉）、兩方不同、去處在場、來源真的有這麼多。
  一筆不通過只略過那一筆，原因寫給下一回合的說書人（更正），也顯示在畫面上。
- 主角交給在場人物時，照「贈送」的規則觸發任務交付與 on_give（game_trade.received）。
"""
import random

import game_items as items
import game_trade as trade
from game_scenario import Scenario
from game_state import present_npcs

PLAYER, HERE, NONE = "player", "here", "none"
MAX_ROWS = 6   # 一回合最多幾筆


def enabled(scen: Scenario) -> bool:
    return scen.ai["items"] > 0 and bool(scen.items)


def parties(state: dict) -> list[str]:
    return [PLAYER, *present_npcs(state), HERE]


def _pile(state: dict, who: str) -> dict:
    if who == PLAYER:
        return state.setdefault("inv", {})
    if who == HERE:
        return state.setdefault("drops", {}).setdefault(state["location"], {})
    return state["npcs"][who].setdefault("inv", {})


def _name(state: dict, who: str) -> str:
    return {PLAYER: state["player"]["name"], HERE: "地上", NONE: "別人"}.get(who) or state["npcs"].get(who, {}).get("name", who)


def schema(scen: Scenario, state: dict) -> dict:
    cat = items.catalog(scen)
    ps = parties(state)
    return {"type": "array", "maxItems": MAX_ROWS, "items": {"type": "object", "properties": {
        "item": {"type": "string", "enum": list(cat)},
        "qty": {"type": "integer", "minimum": 1, "maximum": scen.ai["items"]},
        "from": {"type": "string", "enum": ps},
        "to": {"type": "string", "enum": [*ps, NONE]}}, "required": ["item", "qty", "from", "to"]}}


RULE = ("transfers：剛發生的劇情裡明確寫到東西換手（付錢、買下、收下、交出、討到、偷走、撿起、用掉）才列，一件物品一筆；"
        "from 是原本拿著的一方，to 是之後拿著的一方（player 是主角；交給沒有名字的人或用掉填 none；放在地上填 here）。"
        "買東西是兩筆：主角付錢給對方、對方把東西給主角。只照【身上的東西】裡真的有的列，沒寫到數量就是 1；沒有就給空陣列。")


def holdings_text(scen: Scenario, state: dict, with_player: bool = True) -> str:
    """主角、在場人物與地上的東西（隱藏的物品不列），附上參考價值。"""
    cat = items.catalog(scen)
    lines = []
    for who in (parties(state) if with_player else parties(state)[1:]):
        pile = {i: n for i, n in (_pile(state, who) if who != HERE else trade.drops_here(state)).items()
                if n > 0 and i in cat and not cat[i].get("hidden")}
        if pile:
            lines.append(f"{_name(state, who)}：" + "、".join(
                f"{cat[i]['name']}×{n}" + (f"（價值 {cat[i]['value']}）" if cat[i].get("value") else "") for i, n in pile.items()))
    return "；".join(lines)


def apply(scen: Scenario, state: dict, rows, rng=None) -> tuple[list[dict], list[str]]:
    """套用通過檢查的轉移。回傳 (套用的 [{item, name, qty, from, to, text}], 沒套用的原因)。"""
    cat = items.catalog(scen)
    cap = scen.ai["items"]
    here = set(present_npcs(state))
    done, rejected = [], []
    rng = rng or random.Random(0)
    for r in (rows or [])[:MAX_ROWS]:
        if not isinstance(r, dict):
            continue
        iid, qty, src, dst = r.get("item"), r.get("qty", 1), r.get("from"), r.get("to")
        it = cat.get(iid)
        if it is None:
            continue
        name = it["name"]
        ok_party = lambda w: w in (PLAYER, HERE) or w in here   # noqa: E731
        if not (isinstance(qty, int) and not isinstance(qty, bool) and 1 <= qty <= cap):
            rejected.append(f"{name}的數量「{qty}」不合理，沒有轉移")
            continue
        if src == dst or src == NONE or not ok_party(src) or not (dst == NONE or ok_party(dst)):
            rejected.append(f"{name}從{_name(state, src)}到{_name(state, dst)}不成立（對方不在場），沒有轉移")
            continue
        pile = _pile(state, src)
        if pile.get(iid, 0) < qty:
            rejected.append(f"{_name(state, src)}身上沒有 {qty} 個{name}（只有 {pile.get(iid, 0)} 個），這次換手沒有發生")
            continue
        pile[iid] -= qty
        if not pile[iid]:
            del pile[iid]
        if dst != NONE:
            to = _pile(state, dst)
            to[iid] = to.get(iid, 0) + qty
        if src == HERE and not state["drops"].get(state["location"]):
            state["drops"].pop(state["location"], None)
        n = f"×{qty}" if qty > 1 else ""
        text = f"{_name(state, src)}的{name}{n} → {_name(state, dst)}"
        done.append({"item": iid, "name": name, "qty": qty, "from": src, "to": dst, "text": text})
        if src == PLAYER and dst in here:
            facts = []
            trade.received(scen, state, dst, iid, rng, [], facts)
            for f in facts:
                done[-1]["text"] += f"（{f}）"
    return done, rejected


# === 手動拋接：網頁版 AI 在回覆後面附【物品】區塊 ===

RELAY_REQUEST = ("剛發生的劇情裡東西換手時，每行一筆：「給出的人 → 收下的人：物品×數量」（主角寫「主角」，交給沒有名字的人或用掉寫「別人」，"
                 "放在地上寫「地上」）。都沒有就寫「無」")


def parse_relay(scen: Scenario, state: dict, text: str) -> list[dict]:
    """【物品】區塊 → [{item, qty, from, to}]（名稱對不上的那一行略過）。"""
    import re
    cat = items.catalog(scen)
    by_name = {it["name"]: iid for iid, it in cat.items()} | {iid: iid for iid in cat}
    who = {state["player"]["name"]: PLAYER, "主角": PLAYER, "我": PLAYER, "地上": HERE, "別人": NONE}
    who |= {state["npcs"][c]["name"]: c for c in present_npcs(state)} | {c: c for c in present_npcs(state)}
    rows = []
    for line in str(text or "").splitlines():
        m = re.match(r"\s*[-・*]?\s*(.+?)\s*(?:→|->|＞|>)\s*(.+?)\s*[：:]\s*(.+?)\s*(?:[×xX*]\s*(\d+))?\s*$", line)
        if not m:
            continue
        src, dst, name, n = m.group(1), m.group(2), m.group(3), m.group(4)
        if src in who and dst in who and name in by_name:
            rows.append({"item": by_name[name], "qty": int(n or 1), "from": who[src], "to": who[dst]})
    return rows
