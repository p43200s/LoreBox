"""物品：世界定義物品清單，主角有一個背包（物品 id → 數量）。

world／劇本的 items.json（劇本專屬的是 scn_<劇本>__items.json）：
[
    {"name": "寒冰卷軸", "desc": "記載冰系咒文的古老卷軸", "fields": {...}, "hidden": false}
]
- name 必填、id 選填（從名稱產生）。劇本的 items.json 與世界的合併，同 id 時劇本的取代世界的。
- desc 與 fields（world.json 的 fields.item 定義）會隨持有物品一起給說書人參考；hidden 為 true 的物品不告訴說書人。
- use（選填）：{"effects", "fact", "consume"}，內建行動「使用」套用它（consume 沒寫或 true 時用掉一個）。
- value（選填）是參考價值：說書人寫買賣時參考（0.14.0 拿掉了商店與貨幣，價格不由程式結算）。

起始物品：劇本的 start.items，或 playable 項目的 items（指定主角專屬的起始物品）。
運算式：inv.<物品id> 是持有數量（沒有時為 0）。效果：「inv.<物品id>」照一般數值規則加減，最少為 0。
人物身上的物品（人物卡的 inventory）存在 state["npcs"][id]["inv"]：運算式 npc.inv.<物品>、npcs.<人物>.inv.<物品>，
效果路徑相同（分組 npc_inv，不產生「得到了」的事實：贈送的事實由 game_trade、AI 提議的轉移由 game_transfer 寫）。
環境物撿起後變成物品、丟棄就是數量減少（都在 game_rules 的內建行動處理）；環境物的定義見 game_geo.py。
"""
import re
from collections.abc import Mapping

from game_scenario import ID_PAT, ITEM_KEYS, USE_KEYS, Scenario, check_keys, _Guard

INV_REF = re.compile(rf"\binv\.({ID_PAT})")


def catalog(scen: Scenario) -> dict[str, dict]:
    return {it["id"]: it for it in scen.items}


def starting_inventory(scen: Scenario, pid: str) -> dict[str, int]:
    """主角的起始物品：人物卡的 inventory，加上 playable 的 items（沒寫時用劇本的 start.items）。"""
    entry = scen.playable_entry(pid)
    src = entry["items"] if "items" in entry else scen.meta.get("start", {}).get("items", {})
    out = {k: int(v) for k, v in (scen.characters.get(pid, {}).get("inventory") or {}).items()}
    for k, v in src.items():
        out[k] = out.get(k, 0) + int(v)
    return {k: v for k, v in out.items() if v > 0}


class InvView(Mapping):
    """運算式用的背包視圖：已定義但沒持有的物品讀作 0；未定義的物品照一般規則報錯。
    owner 是有 "inv" 的 dict：state（主角）或 state["npcs"][id]（人物）。"""

    def __init__(self, scen: Scenario, owner: dict):
        self.known = catalog(scen)
        self.inv = owner.setdefault("inv", {})

    def __getitem__(self, key):
        if key not in self.known:
            raise KeyError(key)
        return self.inv.get(key, 0)

    def __iter__(self):
        return iter(self.known)

    def __len__(self):
        return len(self.known)


def held_text(scen: Scenario, state: dict) -> str:
    """「治療藥水×3（裝在水晶瓶中的紅色藥液）、寒冰卷軸」：給說書人看的隨身物品。"""
    cat = catalog(scen)
    parts = []
    for iid, n in state.get("inv", {}).items():
        item = cat.get(iid)
        if not item or n <= 0 or item.get("hidden"):
            continue
        extra = [item.get("desc", "")]
        for f in scen.field_defs("item"):
            v = (item.get("fields") or {}).get(f["id"])
            if v and f.get("ai", True):
                extra.append(f"{f['name']}：{v}")
        extra = "；".join(x for x in extra if x)
        parts.append(item["name"] + (f"×{n}" if n > 1 else "") + (f"（{extra}）" if extra else ""))
    return "、".join(parts)


def change_facts(scen: Scenario, state: dict, deltas: list[dict]) -> list[str]:
    """背包增減轉成事實：「亞瑟得到了治療藥水×2」「亞瑟失去了寒冰卷軸」。隱藏物品不產生事實。"""
    cat = catalog(scen)
    pname = state["player"]["name"]
    out = []
    for d in deltas:
        if d["owner"] != "inv" or cat.get(d["stat"], {}).get("hidden"):
            continue
        diff = d["after"] - d["before"]
        name = cat[d["stat"]]["name"] + (f"×{abs(diff)}" if abs(diff) > 1 else "")
        out.append(f"{pname}{'得到了' if diff > 0 else '失去了'}{name}")
    return out


def check_item_fields(scen: Scenario, it: dict, where: str, errors: list[str]) -> None:
    """物品與物品原型（world.json generate.item.archetypes）共用的欄位：desc、hidden、value、use。"""
    from game_scenario import _check_outcome
    if "desc" in it and not isinstance(it["desc"], str):
        errors.append(f"{where}：desc 必須是文字")
    if "hidden" in it and not isinstance(it["hidden"], bool):
        errors.append(f"{where}：hidden 必須是 true 或 false")
    if "value" in it and not (isinstance(it["value"], (int, float)) and not isinstance(it["value"], bool)
                              and it["value"] >= 0):
        errors.append(f"{where}：value（基本價格）必須是 0 以上的數字")
    if "use" in it:
        u = it["use"]
        if not isinstance(u, dict):
            errors.append(f"{where}：use 必須是 {{\"effects\", \"fact\", \"consume\"}}")
            return
        check_keys(u, USE_KEYS, f"{where} 的 use", errors)
        if "consume" in u and not isinstance(u["consume"], bool):
            errors.append(f"{where} 的 use：consume（用掉一個）必須是 true 或 false")
        _check_outcome(scen, u, f"{where} 的 use", errors)


def use_item(scen: Scenario, state: dict, iid: str, ctx: dict, rng, deltas: list[dict], facts: list[str]) -> None:
    """內建行動「使用」：套用物品的 use（效果、事實），consume 沒寫或 true 時用掉一個。"""
    import game_rules as R
    it = catalog(scen)[iid]
    u = it.get("use") or {}
    where = f"物品「{it['name']}」的 use"
    if u.get("consume", True):
        R.apply_effects(scen, state, ctx, {f"inv.{iid}": -1}, rng, deltas, where)
    R.apply_effects(scen, state, ctx, u.get("effects", {}), rng, deltas, where)
    facts.append(R._render(u["fact"], ctx, rng, where) if u.get("fact") else f"{state['player']['name']}使用了{it['name']}")


def validate(scen: Scenario, errors: list[str]) -> None:
    import json
    cat = catalog(scen)
    field_ids = {f["id"] for f in scen.field_defs("item")}
    for iid, it in cat.items():
        where = f"物品「{it['name']}」"
        with _Guard(errors, where, ("item", iid), scen):
            check_keys(it, ITEM_KEYS, where, errors)
            check_item_fields(scen, it, where, errors)
            for k in it.get("fields") or {}:
                if k not in field_ids:
                    errors.append(f"{where}：欄位「{k}」未在 world.json 的 fields.item 中定義")
    starts = [("劇本的 start.items", scen.meta.get("start", {}).get("items", {}))]
    starts += [(f"劇本的 playable「{p['id']}」的 items", p["items"]) for p in scen.playable if "items" in p]
    for where, inv in starts:
        if not isinstance(inv, dict):
            errors.append(f"{where} 必須是 {{物品id: 數量}}")
            continue
        for iid, n in inv.items():
            with _Guard(errors, where, ("start_item", iid), scen):
                if iid not in cat:
                    errors.append(f"{where}：沒有物品「{iid}」")
                if not (isinstance(n, int) and n >= 0):
                    errors.append(f"{where}：「{iid}」的數量必須是非負整數")
    # 行動、事件、關鍵字、出口與環境物條件中引用的 inv.<id> 都必須是已定義的物品（提早抓到錯字）；
    # 每個項目各自檢查，錯誤屬於那個項目（模式是世界設定，錯了不能略過）
    owned = ([(("action", a["id"]), f"行動「{a['name']}」", a) for a in scen.actions]
             + [(("event", x["id"]), f"事件「{x['name']}」", x) for x in scen.events]
             + [(("keyword", x["id"]), f"關鍵字「{x['name']}」", x) for x in scen.keywords]
             + [(("ending", x.get("id")), f"結局「{x.get('name')}」", x) for x in scen.meta.get("endings", [])
                if isinstance(x, dict)]
             + [(("quest", x["id"]), f"任務「{x['name']}」", x) for x in scen.quests]
             + [(("character", c), f"人物「{c}」 的 on_give", {k: card.get(k) for k in ("on_give",)})
                for c, card in scen.characters.items()]
             + [(None, f"模式「{m.get('name')}」", m) for m in scen.modes.values()])
    for lid, loc in scen.locations.items():
        owned += [(("exit", lid, i), f"地點「{lid}」 的 exits[{i}]", x) for i, x in enumerate(loc.get("exits") or [])]
        owned += [(("object", lid, o.get("id")), f"地點「{lid}」 的環境物「{o.get('name')}」", o)
                  for o in loc.get("objects") or [] if isinstance(o, dict)]
    for owner, where, obj in owned:
        missing = sorted(set(INV_REF.findall(json.dumps(obj, ensure_ascii=False))) - set(cat))
        if missing:
            with _Guard(errors, where, owner, scen):
                for iid in missing:
                    errors.append(f"{where}：運算式或效果引用了未定義的物品「inv.{iid}」")
