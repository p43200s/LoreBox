"""人際關係系統：任意兩個人物之間「有方向」的關係值與文字標籤。

state["rel"] = {"<from>": {"<to>": {"<關係值>": n, ..., "tags": ["同行", ...]}}}

- 稀疏儲存：只存劇本 relations.json 定義過、或遊戲中被改動過的組合；其餘讀取時用 world.json 的預設值。
- NPC 對主角的關係一律存在（側欄與說書人每回合都會用到）。
- 運算式：rel.<from>.<to>.<關係值>、rel.<from>.<to>.tags；from/to 可用別名 player（主角）、npc（本次行動對象）。
- 簡寫：npc.<關係值> 等於 rel.npc.player.<關係值>；npcs.<id>.<關係值> 等於 rel.<id>.player.<關係值>。

陣營立場（world.json 的 factions）也在這裡計算：stance() 是唯一的判斷函式，日後改成數值聲望只需改它與世界格式。
運算式：npc.stance、npcs.<id>.stance 是這個人對主角的立場（盟友／敵對／中立）。
"""
from collections.abc import Mapping

from game_scenario import Scenario

ALIASES = ("player", "npc")
TAGS = "tags"
STANCE = "stance"
CONFLICTED = "立場矛盾"


def defaults(scen: Scenario) -> dict:
    return {sid: sd.get("init", sd["min"]) for sid, sd in scen.relation_defs.items()}


def _end_matches(pattern, cid: str, pid: str) -> bool:
    return pattern in (cid, "*") or (pattern == "$player" and cid == pid)


def initial_relation(scen: Scenario, src: str, dst: str, pid: str) -> tuple[dict, bool]:
    """src 對 dst 的初始關係：預設值，再依 relations.json 由寬到嚴套用（* ＜ 指定一方 ＜ 指定雙方）。
    pid 為目前主角（$player 只對應主角）。回傳 (關係, 是否有條目符合)。標籤取所有符合條目的聯集。"""
    out = defaults(scen)
    tags: list[str] = []
    matches = []
    for i, rel in enumerate(scen.relations):
        f, t = rel.get("from"), rel.get("to")
        if _end_matches(f, src, pid) and _end_matches(t, dst, pid):
            matches.append(((f != "*") + (t != "*"), i, rel))
    for _, _, rel in sorted(matches, key=lambda m: (m[0], m[1])):
        out.update(rel.get("stats", {}))
        tags += [x for x in rel.get(TAGS, []) if x not in tags]
    out[TAGS] = tags
    return out, bool(matches)


def build_table(scen: Scenario, pid: str) -> dict:
    """開局時的關係表：有條目符合的組合，加上每位 NPC 對主角的關係。"""
    table: dict[str, dict] = {}
    for a in scen.characters:
        for b in scen.characters:
            if a == b:
                continue
            rel, matched = initial_relation(scen, a, b, pid)
            if matched or b == pid:
                table.setdefault(a, {})[b] = rel
    return table


def resolve_id(state: dict, who: str, target: str | None = None) -> str | None:
    if who == "player":
        return state["player"]["id"]
    if who == "npc":
        return target
    return who


def get(scen: Scenario, state: dict, a: str, b: str) -> dict:
    """讀取（不建立）a 對 b 的關係；沒存的組合回傳預設值副本。"""
    stored = state.get("rel", {}).get(a, {}).get(b)
    if stored is not None:
        return stored
    return {**defaults(scen), TAGS: []}


def entry(scen: Scenario, state: dict, a: str, b: str) -> dict:
    """取得可寫入的 a 對 b 關係（不存在時以預設值建立）。"""
    row = state.setdefault("rel", {}).setdefault(a, {})
    if b not in row:
        row[b] = {**defaults(scen), TAGS: []}
    return row[b]


def to_player(scen: Scenario, state: dict, cid: str) -> dict:
    return get(scen, state, cid, state["player"]["id"])


# === 陣營立場 ===

def faction_stance(scen: Scenario, a: str, b: str) -> str:
    """陣營 a 對陣營 b 的立場：同陣營是盟友；a 有寫就照 a 寫的，沒寫時看 b 對 a 寫的，都沒寫是中立。"""
    if a == b:
        return "盟友"
    fa, fb = scen.factions.get(a, {}), scen.factions.get(b, {})
    return (fa.get("stances") or {}).get(b) or (fb.get("stances") or {}).get(a) or "中立"


def factions_of(state: dict, cid: str) -> list[str]:
    h = state["player"] if cid == state["player"]["id"] else state["npcs"].get(cid) or state.get("foes", {}).get(cid, {})
    return list(h.get("factions") or [])


def stance_detail(scen: Scenario, state: dict, a: str, b: str) -> tuple[str, bool]:
    """人物 a 對人物 b 的立場與是否矛盾：比對兩人所有陣營的組合，有敵對沒盟友是敵對、有盟友沒敵對是盟友、
    其餘（全部中立，或任一方沒有陣營）是中立；同時有盟友與敵對時，照兩人陣營清單的順序（主要陣營優先）
    取第一組，並回傳矛盾＝True（交給說書人，不影響分邊）。"""
    found = [(i, j, s)
             for i, x in enumerate(factions_of(state, a)) for j, y in enumerate(factions_of(state, b))
             if (s := faction_stance(scen, x, y)) != "中立"]
    kinds = {f[-1] for f in found}
    if len(kinds) == 2:
        return min(found)[-1], True
    return (kinds.pop() if kinds else "中立"), False


def stance(scen: Scenario, state: dict, a: str, b: str) -> str:
    """人物 a 對人物 b 的立場（盟友／敵對／中立），見 stance_detail。"""
    return stance_detail(scen, state, a, b)[0]


def join_faction(scen: Scenario, current: list[str], fid: str) -> list[str]:
    """加入陣營（排在最後；已經在裡面時不變）。"""
    return list(current) if fid in current else [*current, fid]


def faction_names(scen: Scenario, ids: list[str]) -> str:
    return "、".join(scen.factions[f]["name"] for f in ids if f in scen.factions)


# === 運算式用的唯讀視圖 ===

class RelView(Mapping):
    """rel.<a>.<b>：第一層回傳 _Row，第二層回傳關係 dict。"""

    def __init__(self, scen: Scenario, state: dict, target: str | None):
        self.scen, self.state, self.target = scen, state, target

    def _id(self, key: str) -> str | None:
        cid = resolve_id(self.state, key, self.target)
        return cid if cid in self.scen.characters else None

    def __getitem__(self, key):
        cid = self._id(key)
        if cid is None:
            raise KeyError(key)
        return _Row(self, cid)

    def __iter__(self):
        return iter(self.scen.characters)

    def __len__(self):
        return len(self.scen.characters)


class _Row(Mapping):
    def __init__(self, view: RelView, a: str):
        self.view, self.a = view, a

    def __getitem__(self, key):
        b = self.view._id(key)
        if b is None or b == self.a:
            raise KeyError(key)
        return get(self.view.scen, self.view.state, self.a, b)

    def __iter__(self):
        return (c for c in self.view.scen.characters if c != self.a)

    def __len__(self):
        return len(self.view.scen.characters) - 1


class NpcView(Mapping):
    """NPC 的唯讀視圖：能力值等欄位讀 state["npcs"]，關係值讀「此 NPC 對主角」的關係。"""

    def __init__(self, scen: Scenario, state: dict, cid: str):
        self.scen, self.state, self.cid = scen, state, cid
        self.npc = state["npcs"][cid]

    def __getitem__(self, key):
        if key in self.scen.relation_defs or key == TAGS:
            return to_player(self.scen, self.state, self.cid)[key]
        if key == STANCE:
            return stance(self.scen, self.state, self.cid, self.state["player"]["id"])
        if key == "inv":   # npc.inv.<物品>：沒有時讀作 0
            import game_items as items
            return items.InvView(self.scen, self.npc)
        return self.npc[key]

    def __iter__(self):
        yield from self.npc
        yield from self.scen.relation_defs
        yield TAGS
        yield STANCE

    def __len__(self):
        return len(self.npc) + len(self.scen.relation_defs) + 2


class NpcsView(Mapping):
    def __init__(self, scen: Scenario, state: dict):
        self.scen, self.state = scen, state

    def __getitem__(self, key):
        if key not in self.state["npcs"]:
            raise KeyError(key)
        return NpcView(self.scen, self.state, key)

    def __iter__(self):
        return iter(self.state["npcs"])

    def __len__(self):
        return len(self.state["npcs"])


# === 給說書人的文字 ===

def describe(scen: Scenario, state: dict, a: str, b: str, with_tiers: bool = True) -> str:
    """「好感：友善、信任：戒備；關係：同行、暗中較勁」。沒有任何可描述內容時回傳空字串。"""
    rel = get(scen, state, a, b)
    parts = []
    if with_tiers:
        for sid, sd in scen.relation_defs.items():
            if sd.get("hidden"):
                continue
            tier = scen.tier_label("relation", sid, rel[sid])
            if tier:
                parts.append(f"{sd.get('name', sid)}：{tier}")
    text = "、".join(parts)
    if rel.get(TAGS):
        text += ("；" if text else "") + "關係：" + "、".join(rel[TAGS])
    return text


def name_of(state: dict, cid: str) -> str:
    if cid == state["player"]["id"]:
        return state["player"]["name"]
    return state["npcs"][cid]["name"]


# === 認識與稱呼（0.15.0） ===
# 主角和一個人「沒有關係」（雙方向的關係都是預設值、沒有標籤）時還不認識他：畫面與說書人用稱呼代替名字。
# 稱呼依序是 state["epithets"]（回合後整理時 AI 依外貌取的）→ 程式依性別與年齡組的備用稱呼。
# state["known"] 是另外認識的人：回合後整理判定主角得知了名字、玩家手動標記、玩家自己新增的人物。

ALIAS_MAX = 8


def _plain(scen: Scenario, rel: dict | None) -> bool:
    """關係是預設值（沒存、或數值都等於預設且沒有標籤）。"""
    if rel is None:
        return True
    base = defaults(scen)
    return not rel.get(TAGS) and all(rel.get(k, v) == v for k, v in base.items())


def is_known(scen: Scenario, state: dict, cid: str) -> bool:
    pid = state["player"]["id"]
    if cid == pid or cid in state.get("known", []):
        return True
    stored = state.get("rel", {})
    return not (_plain(scen, stored.get(cid, {}).get(pid)) and _plain(scen, stored.get(pid, {}).get(cid)))


def fallback_alias(scen: Scenario, state: dict, cid: str) -> str:
    """程式的備用稱呼：依性別與年齡組成「年輕女子」「中年男子」「少年」，資料不夠時是「陌生人」。"""
    card = scen.characters.get(cid) or {}
    g = str(card.get("gender") or "")
    sex = "女" if "女" in g or g.lower() in ("f", "female") else "男" if "男" in g or g.lower() in ("m", "male") else ""
    age = (state["npcs"].get(cid) or {}).get("age", card.get("age"))
    if not isinstance(age, int) or isinstance(age, bool):
        return {"女": "陌生女子", "男": "陌生男子"}.get(sex, "陌生人")
    if age < 13:
        return {"女": "小女孩", "男": "小男孩"}.get(sex, "孩子")
    if age < 18:
        return {"女": "少女", "男": "少年"}.get(sex, "少年")
    if age < 30:
        return {"女": "年輕女子", "男": "年輕男子"}.get(sex, "年輕人")
    if age < 55:
        return {"女": "中年女子", "男": "中年男子"}.get(sex, "陌生人")
    return {"女": "老婦人", "男": "老人"}.get(sex, "老人")


def alias_of(scen: Scenario, state: dict, cid: str) -> str:
    return (state.get("epithets") or {}).get(cid) or fallback_alias(scen, state, cid)


def display_name(scen: Scenario, state: dict, cid: str) -> str:
    """畫面與說書人用的名字：認識的人是真名，不認識的是稱呼。"""
    if is_known(scen, state, cid):
        return name_of(state, cid) if cid == state["player"]["id"] or cid in state["npcs"] else \
            (scen.characters.get(cid) or {}).get("name", cid)
    return alias_of(scen, state, cid)


def clean_alias(text) -> str:
    """AI 給的稱呼：去掉引號與空白，2～ALIAS_MAX 字；不合格時是空字串。"""
    t = "".join(str(text or "").split()).strip("「」『』\"'“”")
    return t if 2 <= len(t) <= ALIAS_MAX else ""


def scene_lines(scen: Scenario, state: dict, present: list[str]) -> list[str]:
    """在場 NPC 彼此之間（雙向）、以及主角對在場 NPC 的關係標籤。只列有存的組合。"""
    lines = []
    stored = state.get("rel", {})
    for a in present:
        for b in present:
            if a != b and b in stored.get(a, {}):
                d = describe(scen, state, a, b)
                if d:
                    lines.append(f"{name_of(state, a)}對{name_of(state, b)}：{d}")
    pid = state["player"]["id"]
    for b in present:
        if b in stored.get(pid, {}):
            d = describe(scen, state, pid, b, with_tiers=False)
            if d:
                lines.append(f"{name_of(state, pid)}對{name_of(state, b)}：{d}")
    return lines
