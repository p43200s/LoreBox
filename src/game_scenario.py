"""世界與劇本的載入、合併與驗證。

一個世界是一個資料夾，裡面的檔案全部平放，檔名前綴決定是什麼（classify_file 只有這一份，工坊也用它）：

data/worlds/<world_id>/
    world.json                       世界觀、說書人口氣、曆法、擲骰、人物卡欄位（sheet）、自訂欄位（fields）、模式（modes）、陣營（factions）
    actions.json  events.json  items.json  keywords.json      （選用）世界共用的行動、事件、物品、關鍵字
    moves.json  enemies.json         （選用）戰鬥的招式、敵人範本（一次性雜兵）
    chr_<id>.json                    人物卡
    loc_<id>.json                    地點（含環境物 objects）
    scn_<劇本>.json                  劇本：開場、出場人物（cast）、可選主角（playable）、起始狀態、結局、接續（continues／inherit）
    scn_<劇本>__relations.json       （選用）初始人際關係
    scn_<劇本>__events.json  __actions.json  __items.json  __keywords.json  __moves.json  __enemies.json
                                     （選用）劇本專屬；同 id 取代世界的
    scn_<劇本>__chr_<id>.json  scn_<劇本>__loc_<id>.json      （選用）劇本專屬人物、地點；同 id 取代世界的

ID 的規則：
- 清單裡的項目（行動、事件、物品、關鍵字、結局、環境物、模式、人物卡欄位）**name 必填、id 選填**：
  沒寫 id 時從 name 自動產生（去掉不能用的符號，數字開頭時補底線）。人物、地點的 id 就是檔名。
- ID 一律是識別字（中英文、數字、底線，不以數字開頭），而且經過 Unicode 正規化（NFKC）後不變
  （否則運算式解析時會被改寫成別的字，例如全形英文字母）。
- 劇本 ID 另外不能含連續兩個底線、不能以底線結尾（「__」是劇本檔名的分隔）。
- 內建行動（本檔的 BUILTIN_ACTIONS）每個世界都有；世界或劇本寫同 id 的行動時，只覆蓋有寫的欄位，
  寫 "disabled": true 可以拿掉這個內建行動。

劇本的完整 ID 為「<world_id>.<劇本>」。格式說明見根目錄的 CREATOR_GUIDE.md（JSON Schema 在 CREATOR_SCHEMA.json）。
"""
import copy
import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from game_chrono import Calendar
from game_expr import ExprError, compile_expr, parse_dice, sum_distribution, _TEMPLATE_RE

# 行動的對象類別（決定出現在哪個選單）。target 也可以寫成清單，例如內建的「檢視」適用多種對象
# enemy、ally 只在戰鬥中有對象：參戰的敵方（雜兵與對手）、主角身邊參戰的同伴
TARGET_KINDS = ("self", "skill", "here", "npc", "absent", "item", "object", "exit", "enemy", "ally", "any")
# 內建行動的種類：引擎依 builtin 決定特殊處理，而不是依 id
BUILTINS = {"look": None, "go": "exit", "take": "object", "drop": "item", "wait": "here",
            "invite": "npc", "dismiss": "npc", "cover": "ally", "retreat": "ally", "other": None,
            "buy": "npc", "sell": "npc", "give": "npc", "ask": "npc", "steal": "npc", "loot": "here", "use": "item"}   # 值：這種內建行動必須的 target（None＝不限）
# 交易類內建行動（game_trade）：對象是「人物＋物品」一組（ref 為 ware:人物.物品 或 offer:人物.物品），一步選定
TRADE_BUILTINS = ("buy", "sell", "give", "ask", "steal")
# 索取、偷竊的預設檢定：沒寫 check 時，依世界的預設骰子取最接近這個成功率的 dc（見 default_dc）
TRADE_CHANCE = {"ask": 0.6, "steal": 0.45}
# 內建行動的預設欄位（實際效果寫在 game_rules 的 _builtin_before）。每個世界都有；
# 世界或劇本寫同 id（＝name）的行動時只覆蓋有寫的欄位，寫 "disabled": true 可以拿掉（「其他」不能拿掉）
BUILTIN_ACTIONS = (
    {"name": "檢視", "builtin": "look", "hint": "仔細看看、觀察、端詳對象，或打量自己、環顧四周",
     "target": ["self", "here", "npc", "absent", "item", "object"], "time": 0},
    {"name": "前往", "builtin": "go", "hint": "離開目前所在地，前往另一個地點", "target": "exit", "time": 1},
    {"name": "撿起", "builtin": "take", "hint": "把環境裡的東西拿起來帶在身上", "target": "object", "time": 0},
    {"name": "丟棄", "builtin": "drop", "hint": "把身上的東西丟掉或放下", "target": "item", "time": 0},
    {"name": "等待", "builtin": "wait", "hint": "什麼也不做，靜待時間過去", "target": "here", "time": 1},
    {"name": "邀請同行", "builtin": "invite", "hint": "邀請在場的人物加入隊伍，之後一起行動、跟著主角移動",
     "target": "npc", "time": 0},
    {"name": "分道揚鑣", "builtin": "dismiss", "hint": "請同行的夥伴離開隊伍，對方會留在目前的地點",
     "target": "npc", "time": 0},
    {"name": "掩護", "builtin": "cover", "hint": "戰鬥中護在同伴身前，這一回合敵人對他的攻擊改由主角承受",
     "target": "ally"},
    {"name": "撤退", "builtin": "retreat", "hint": "戰鬥中把倒下或受傷的同伴拖離戰場，之後敵人不會再攻擊他",
     "target": "ally"},
    {"name": "購買", "builtin": "buy", "hint": "向開店的人物買東西，付出貨幣", "target": "npc", "time": 0},
    {"name": "出售", "builtin": "sell", "hint": "把身上的東西賣給開店的人物，換取貨幣", "target": "npc", "time": 0},
    {"name": "贈送", "builtin": "give", "hint": "把身上的東西送給、交給或還給在場的人物", "target": "npc", "time": 0},
    {"name": "索取", "builtin": "ask", "hint": "開口向在場的人物討要、借用對方身上的東西，對方不一定答應",
     "target": "npc", "time": 0},
    {"name": "偷竊", "builtin": "steal", "hint": "趁對方不注意，偷走對方身上的東西；失手會被發現",
     "target": "npc", "time": 0},
    {"name": "使用", "builtin": "use", "hint": "使用身上能用的物品（喝下藥水、點燃火把……）", "target": "item", "time": 0},
    {"name": "搜刮", "builtin": "loot", "hint": "把倒下的敵人或遺體身上留下的東西全部搜刮帶走", "target": "here", "time": 0},
    {"name": "其他", "builtin": "other", "hint": "不屬於上述任何一種的行動、對話或觀察",
     "target": ["self", "here", "npc", "absent", "item", "object", "exit"], "time": 0},
)
OUTCOMES = ("crit", "success", "failure", "fumble")
EVENT_TIMINGS = ("turn", "day", "enter", "slot")
# 檢定結果對「使用經驗」的倍率：失敗也是經驗，大失敗什麼都沒學到
GROW_FACTOR = {None: 1, "crit": 2, "success": 1, "failure": 1, "fumble": 0}

# === 各種格式可用的欄位（不認得的欄位一律報錯，避免拼錯或用到舊格式卻沒發現） ===

# 說書的設定（narration）：world.json 與劇本都可以寫，劇本寫了的欄位蓋過世界的（見 narration_settings）
# preset：預設風格（default_styles.py 的鍵）；style：自訂的口氣與文風（有 preset 時接在後面）；
# view：limited（限知，預設）或 omniscient（全知）；backstage：全知時每 3 回合多寫一段主角不在場的幕後場景（預設開）
NARRATION_KEYS = ("preset", "style", "person", "view", "backstage", "length", "rules")
NARRATION_DEFAULTS = {"preset": "", "style": "", "person": "third", "view": "limited", "backstage": True,
                      "length": {"min": 150, "max": 350}, "rules": []}
DEFAULT_STYLE = "生動的小說筆法"
VIEWS = ("limited", "omniscient")
# 敘事導演（world.json 的 director，0.13.0）：開關與節奏（default_director.py 的 pacing）
DIRECTOR_KEYS = ("enabled", "pacing")
PACINGS = ("緩", "中", "快")
# 劇情骨架（劇本的 skeleton，0.13.0）：主要衝突、主角的目標、幕次（目標、選填的結束條件）、預定轉折（在第幾幕起才能揭曉）
SKELETON_KEYS = ("conflict", "goal", "acts", "twists")
ACT_KEYS = ("goal", "until")
TWIST_KEYS = ("text", "truth", "act")
MAX_ACTS = 6
AGENDA_KEYS = ("want", "hide", "next")   # 人物的動機：想要什麼、隱瞞什麼、接下來會主動做什麼


def styles() -> dict:
    """預設風格 {鍵: {label, text, rules?}}（src\\default_styles.py）。"""
    import sys_appinfo as appinfo
    if "_styles" not in globals():
        globals()["_styles"] = appinfo.read_pydata(appinfo.SRC / "default_styles.py")
    return globals()["_styles"]


WORLD_KEYS = ("name", "description", "setting", "narration", "calendar", "dice", "default_action_time",
              "default_action_ticks", "sheet", "fields", "modes", "factions", "faction_categories", "order", "combat",
              "trade", "generate", "director")
# 交易設定（world.json 的 trade）：貨幣（一個物品）、收購價是售價的幾成、偷竊失手時對方對主角的關係值變化
TRADE_KEYS = ("currency", "sell_ratio", "steal_penalty")
DEFAULT_SELL_RATIO = 0.5
ORDER_KEYS = ("characters", "scenarios")   # world.json 的 order：工坊與開新局的排序（沒列到的照檔名排在後面）
CALENDAR_KEYS = ("time_slots", "ticks", "tick_unit", "era", "days_per_year", "months", "seasons", "weather", "format")
# 時段的天色（畫面替時段格子上色用；由創作者決定哪個時段是凌晨還是晚上）。值是 CSS 的 sky-<key>
SKIES = {"深夜": "night", "黎明": "dawn", "早晨": "morning", "白天": "day", "午後": "afternoon", "黃昏": "dusk",
         "夜晚": "evening"}


def slot_entry(s) -> tuple[str, str]:
    """時段清單的一項 → (名稱, 天色)。寫成 "名稱" 或 ["名稱", "天色"]（天色可以是空字串＝不上色）。"""
    if isinstance(s, str):
        return s, ""
    if isinstance(s, list) and len(s) == 2 and all(isinstance(x, str) for x in s):
        return s[0], s[1]
    return "", ""
SCENARIO_KEYS = ("name", "description", "opening", "cast", "playable", "start", "endings", "dice",
                 "narration", "default_action_time", "default_action_ticks", "continues", "inherit", "skeleton")
START_KEYS = ("location", "year", "month", "date", "day_of_year", "day", "slot", "tick", "items", "flags", "party")
PLAYABLE_KEYS = ("id", "location", "home", "items", "opening")
CARD_KEYS = ("id", "name", "gender", "age", "birthday", "brief", "minor", "factions", "desc", "status", "attrs", "skills",
             "schedule", "summon", "moves", "on_defeat", "inventory", "shop", "on_give", "agenda")
SHOP_KEYS = ("item", "price", "stock")          # 人物卡的 shop：賣什麼、售價（沒寫時用物品的 value）、庫存（沒寫＝無限）
ON_GIVE_KEYS = ("items", "when", "effects", "fact")   # 人物卡的 on_give：收到東西時（第一個符合的生效）
ON_DEFEAT = ("die", "flee", "captured")   # 具名人物戰敗（瀕死後再受攻擊或傷重不治）時：死亡／逃走／被俘
SUMMON_KEYS = ("when", "deny_text")
LOCATION_KEYS = ("id", "name", "aliases", "area", "indoor", "desc", "slot_desc", "weather", "fields", "exits", "objects")
EXIT_KEYS = ("to", "time", "ticks", "desc", "when", "oneway")
OBJECT_KEYS = ("id", "name", "desc", "when", "item")
ACTION_KEYS = ("id", "name", "hint", "target", "builtin", "disabled", "where", "for", "modes", "items", "objects",
               "with_item", "time", "ticks", "requires", "cost", "skill", "check", *OUTCOMES, "effects", "fact", "chronicle",
               "heavy", "words")   # heavy：會改變狀態的重行動（0.13.0）；words：判斷輸入是不是真的要做這件事的關鍵字
OUTCOME_KEYS = ("effects", "fact", "chronicle")
CHECK_KEYS = ("dice", "bonus", "dc", "adv", "vs", "crit", "fumble")
CHECK_VS_KEYS = ("dice", "bonus", "adv")
EVENT_KEYS = ("id", "name", "when", "once", "npc", "check_on", "at", "chance", "kind", "cooldown", "chronicle", "interrupt",
              "hint", "effects", "fact", "weight")   # weight：導演事件（只由敘事導演依權重抽選，0.13.0）
ITEM_KEYS = ("id", "name", "desc", "fields", "hidden", "value", "use")
USE_KEYS = ("effects", "fact", "consume")   # 物品的 use：內建行動「使用」的效果
KEYWORD_KEYS = ("id", "name", "type", "keys", "exclude", "scan", "when", "always", "content", "about",
                "reveal", "reveal_text")
ENDING_KEYS = ("id", "name", "kind", "for", "when", "text")
MODE_KEYS = ("id", "name", "exit", "exit_when", "time", "ticks")
MODE_EXIT_KEYS = ("name", "cost", "effects", "fact")
STAT_KEYS = ("id", "name", "type", "min", "max", "init", "hidden", "tiers", "grow", "options", "on_min", "on_max",
             "chronicle")
TAG_OPTION_KEYS = ("name", "check_bonus", "adv", "disables", "time_scale", "lasts", "per_slot", "on_expire")
LASTS_KEYS = ("time", "ticks")             # 標籤選項的持續時間，寫法同行動的耗時
WEATHER_EFFECT_KEYS = ("set", "until")     # 天氣覆寫效果
# 狀態本身的效果（標籤選項的 per_slot、on_expire，數值狀態的 on_min、on_max）：可用 self.（帶著這個狀態的人）
TEXT_FIELD_KEYS = ("id", "name", "multiline", "ai")
INHERIT_KEYS = ("attrs", "skills", "status", "items", "rel", "party", "flags")
RELATION_KEYS = ("from", "to", "stats", "tags")
FACTION_KEYS = ("id", "name", "desc", "category", "stances")
# 戰鬥（world.json 的 combat、moves.json、enemies.json）
COMBAT_KEYS = ("mode", "hp", "initiative", "power", "tiers", "enemy_actions", "dying")
DYING_KEYS = ("status", "option")
MOVE_KEYS = ("id", "name", "desc", "target", "hit", "damage", "heal", "when", "priority")
MOVE_TARGETS = ("foe", "ally", "self")    # 招式的對象：敵方、己方（含自己）、只有自己
ENEMY_KEYS = ("id", "name", "brief", "attrs", "skills", "status", "factions", "moves", "flee_at", "loot")
LOOT_KEYS = ("item", "count", "chance")
QUEST_EFFECTS = ("start", "next", "done", "fail")   # 效果 quests.<任務> 的值：接下、完成目前階段、直接完成、失敗   # 敵人範本的 loot：倒下時留下的東西（數量、機率）
TIER_NAMES = ("碾壓", "優勢", "均衡", "劣勢", "絕望")   # 位階差：雙方戰力比 ≥ tiers[0]、[1]、[2]、[3]、其餘
DEFAULT_TIERS = (3, 1.5, 0.67, 0.33)
DEFAULT_ENEMY_ACTIONS = 4
# 陣營之間的立場（world.json factions 的 stances）；沒寫的是中立。人物之間的立場由 game_relations.stance 計算：
# 有敵對沒盟友是敵對、有盟友沒敵對是盟友；兩者都有時類別（faction_categories）排前面的勝出，另標「立場矛盾」
STANCES = ("盟友", "敵對", "中立")

# === ID 與檔名 ===

ID_PAT = r"[^\W\d]\w*"                  # 識別字：運算式可以直接寫 npcs.月娘.trust
ID_RE = re.compile(ID_PAT)
WORLD_LISTS = ("actions", "events", "items", "keywords", "moves", "enemies", "quests")
SCENARIO_LISTS = ("relations", "events", "actions", "items", "keywords", "moves", "enemies", "quests")
ENTITY_PREFIX = {"chr": "character", "loc": "location"}
_ENTITY_RE = re.compile(rf"(chr|loc)_({ID_PAT})")
_SCN_RE = re.compile(rf"scn_({ID_PAT}?)(?:__(.+))?")


def is_id(s) -> bool:
    return (isinstance(s, str) and ID_RE.fullmatch(s) is not None
            and unicodedata.normalize("NFKC", s) == s)


def is_scenario_id(s) -> bool:
    return is_id(s) and "__" not in s and not s.endswith("_")


def make_id(name) -> str:
    """從名稱產生 ID：正規化（全形英數轉半形）、去掉不能用的符號，數字開頭時補底線。產生不出來時回傳空字串。
    「瑪麗・安」→「瑪麗安」、「沈記茶肆（二樓）」→「沈記茶肆二樓」、「3號房」→「_3號房」。"""
    s = re.sub(r"\W", "", unicodedata.normalize("NFKC", str(name)))
    if s[:1].isdigit():
        s = "_" + s
    return s if is_id(s) else ""


def classify_file(name: str) -> dict | None:
    """世界資料夾裡的檔名 → {kind, scenario?, id?}；不認得的檔名回傳 None（引擎不讀、工坊不列也不能寫）。
    kind：world、actions、events、items、keywords、relations、scenario、character、location。"""
    if not name.endswith(".json"):
        return None
    stem = name[:-5]
    if stem == "world":
        return {"kind": "world"}
    if stem in WORLD_LISTS:
        return {"kind": stem}
    m = _ENTITY_RE.fullmatch(stem)
    if m:
        return {"kind": ENTITY_PREFIX[m.group(1)], "id": m.group(2)} if is_id(m.group(2)) else None
    m = _SCN_RE.fullmatch(stem)
    if not m or not is_scenario_id(m.group(1)):
        return None
    sid, rest = m.group(1), m.group(2)
    if rest is None:
        return {"kind": "scenario", "scenario": sid}
    if rest in SCENARIO_LISTS:
        return {"kind": rest, "scenario": sid}
    m = _ENTITY_RE.fullmatch(rest)
    if m and is_id(m.group(2)):
        return {"kind": ENTITY_PREFIX[m.group(1)], "scenario": sid, "id": m.group(2)}
    return None


def file_name(kind: str, scenario: str | None = None, eid: str | None = None) -> str:
    """classify_file 的反向：組出檔名。"""
    if kind == "world" or (kind in WORLD_LISTS and scenario is None):
        return f"{kind}.json"
    prefix = {v: k for k, v in ENTITY_PREFIX.items()}
    if kind in prefix:
        return (f"scn_{scenario}__" if scenario else "") + f"{prefix[kind]}_{eid}.json"
    if kind == "scenario":
        return f"scn_{scenario}.json"
    return f"scn_{scenario}__{kind}.json"


def assign_ids(entries, what: str, errors: list[str]) -> list[dict]:
    """清單項目：name 必填；沒寫 id 時從 name 產生。檢查 id 合法且不重複。就地補上 id，回傳清單本身。"""
    if not isinstance(entries, list):
        errors.append(f"{what} 必須是陣列")
        return []
    seen: set[str] = set()
    for i, entry in enumerate(entries):
        where = f"{what} 第 {i + 1} 項"
        if not isinstance(entry, dict):
            errors.append(f"{where}：必須是物件")
            continue
        name = entry.get("name")
        if not (isinstance(name, str) and name.strip()):
            errors.append(f"{where}：缺少 name（名稱必填）")
            continue
        where = f"{what}「{name}」"
        if "id" not in entry:
            eid = make_id(name)
            if not eid:
                errors.append(f"{where}：無法從名稱產生 ID，請另外寫 id（中英文、數字、底線，不以數字開頭）")
                continue
            entry["id"] = eid
        elif not is_id(entry["id"]):
            errors.append(f"{where}：id「{entry['id']}」不合法（中英文、數字、底線，不以數字開頭，不能用全形英數）")
            continue
        if entry["id"] in seen:
            errors.append(f"{where}：ID「{entry['id']}」重複（名稱相同，或不同名稱去掉符號後相同時，請另外寫不同的 id）")
        seen.add(entry["id"])
    return entries


def _named(entries: list) -> list[dict]:
    """assign_ids 之後，只留下有 id 的項目（有錯的項目已經記在 errors）。"""
    return [e for e in entries if isinstance(e, dict) and e.get("id")]


# === 人物卡欄位（world.json 的 sheet，順序同畫面：描述 → 狀態 → 能力值 → 技能 → 關係值） ===

SHEET_GROUPS = ("desc", "status", "attrs", "skills", "relation")
STAT_GROUPS = ("status", "attrs", "skills", "relation")
# 存在 state 人物資料裡的固定鍵，不能拿來當能力值 id
_HOLDER_KEYS = ("id", "name", "location", "home", "age", "skills", "status", "override", "tags", "factions", "stance",
                "inv", "stock",
                "alive", "enemy", "out")


@dataclass
class Scenario:
    id: str
    root: Path                  # 世界資料夾
    meta: dict
    sheet: dict                 # {"status", "attrs", "skills", "relation": {id: def}, "desc": [{id, name, …}]}
    actions: list[dict]
    events: list[dict]
    characters: dict[str, dict]  # 出場人物（含可選主角）：id -> card
    keywords: list[dict] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    world_id: str = ""
    world: dict = field(default_factory=dict)   # world.json 原始內容
    relations: list[dict] = field(default_factory=list)   # 劇本的 relations
    items: list[dict] = field(default_factory=list)       # 世界＋劇本的物品
    modes: dict[str, dict] = field(default_factory=dict)  # 模式：id -> 定義
    fields: dict[str, list[dict]] = field(default_factory=dict)   # 地點、物品的自訂欄位
    factions: dict[str, dict] = field(default_factory=dict)       # 陣營：id -> 定義（依 world.json 的順序）
    moves: dict[str, dict] = field(default_factory=dict)          # 招式：id -> 定義（世界＋劇本）
    enemies: dict[str, dict] = field(default_factory=dict)        # 敵人範本：id -> 定義（世界＋劇本）
    quests: list[dict] = field(default_factory=list)              # 任務（世界＋劇本，見 game_quests）
    overrides: list[str] = field(default_factory=list)   # 劇本取代了世界同名的項目（「事件「新事件」」），給工坊提醒
    fingerprint: str = ""   # 這個劇本讀到的世界檔內容的雜湊（存檔記下，讀檔時判斷世界有沒有改過）
    disabled: list[str] = field(default_factory=list)   # 遊玩模式（strict=False）停用的項目與原因，開局時提示玩家
    _owners: dict = field(default_factory=dict, repr=False)   # 驗證錯誤的索引 -> 所屬項目（見 _Guard、_prune）
    _refs_cache: dict = field(default_factory=dict, repr=False)
    _calendar: Calendar | None = field(default=None, repr=False)

    @property
    def combat(self) -> dict | None:
        """world.json 的 combat 補上預設值；世界沒有戰鬥時是 None。"""
        c = self.world.get("combat")
        if not isinstance(c, dict):
            return None
        return {"tiers": list(DEFAULT_TIERS), "enemy_actions": DEFAULT_ENEMY_ACTIONS, **c}

    @property
    def trade(self) -> dict:
        """world.json 的 trade 補上預設值：{"currency": 物品 id 或 None, "sell_ratio", "steal_penalty"}。"""
        t = self.world.get("trade")
        t = t if isinstance(t, dict) else {}
        return {"currency": None, "sell_ratio": DEFAULT_SELL_RATIO, "steal_penalty": None, **t}

    @property
    def calendar(self) -> Calendar:
        if self._calendar is None:
            self._calendar = Calendar.build(self.world.get("calendar"), self.meta.get("start", {}))
        return self._calendar

    # --- 人物卡欄位 ---

    @property
    def attr_defs(self) -> dict:
        return self.sheet["attrs"]

    @property
    def skill_defs(self) -> dict:
        return self.sheet["skills"]

    @property
    def status_defs(self) -> dict:
        return self.sheet["status"]

    @property
    def relation_defs(self) -> dict:
        return self.sheet["relation"]

    @property
    def desc_defs(self) -> list[dict]:
        return self.sheet["desc"]

    def stat_group(self, stat: str) -> str | None:
        """npc.<id> 這種沒有分組的寫法指的是能力值或（對主角的）關係值。"""
        if stat in self.relation_defs:
            return "relation"
        if stat in self.attr_defs:
            return "attrs"
        return None

    def stat_def(self, owner: str, stat: str) -> dict | None:
        """owner：attrs、skills、status、relation。"""
        group = self.sheet.get(owner)
        return group.get(stat) if isinstance(group, dict) else None

    def tier_label(self, owner: str, stat: str, value) -> str | None:
        """依 tiers 把數值轉成文字描述（給說書人用，不暴露數字）。標籤型狀態直接是文字。"""
        sd = self.stat_def(owner, stat) or {}
        if is_tag(sd):
            return value if isinstance(value, str) else None
        label = None
        for threshold, text in sd.get("tiers", []):
            if value >= threshold:
                label = text
        return label

    def field_defs(self, kind: str) -> list[dict]:
        """world.json 的自訂欄位：kind 為 location 或 item。[{id, name, multiline?, ai?}]"""
        return self.fields.get(kind, [])

    # --- 人物 ---

    @property
    def playable(self) -> list[dict]:
        """可選主角：[{id, opening?, location?}]；未設定時第一位非配角的出場人物可當主角。"""
        items = self.meta.get("playable")
        if not items:
            first = next((c for c, card in self.characters.items() if not card.get("minor")), None)
            return [{"id": first}] if first else []
        return [{"id": p} if isinstance(p, str) else p for p in items]

    def playable_entry(self, pid: str) -> dict:
        return next((p for p in self.playable if p["id"] == pid), {"id": pid})

    @property
    def default_protagonist(self) -> str:
        return self.playable[0]["id"]

    def opening_for(self, pid: str) -> str:
        return self.playable_entry(pid).get("opening") or self.meta["opening"]

    def card_refs(self, obj) -> set[str]:
        """物件中以 npcs.<id> 或 "npc": "<id>" 引用到的人物 id（用來排除涉及主角本人的事件／行動）。"""
        # 快取以 id() 為鍵：一併留住物件本身並比對是同一個，暫時物件被回收、id 被別的物件重用時才不會拿錯
        hit = self._refs_cache.get(id(obj))
        if hit and hit[0] is obj:
            return hit[1]
        text = json.dumps(obj, ensure_ascii=False)
        refs = set(re.findall(rf"npcs\.({ID_PAT})", text))
        if isinstance(obj, dict):
            for k in ("npc", "about"):   # about：秘密講的是誰
                if isinstance(obj.get(k), str):
                    refs.add(obj[k])
        if len(self._refs_cache) > 4096:   # 呼叫端若傳暫時物件，別讓快取無限長大
            self._refs_cache.clear()
        self._refs_cache[id(obj)] = (obj, refs)
        return refs

    # --- 其他 ---

    @property
    def name(self) -> str:
        return self.meta.get("name", self.id)

    @property
    def world_name(self) -> str:
        return self.world.get("name", self.world_id)

    @property
    def time_slots(self) -> list[str]:
        return self.meta["time_slots"]

    @property
    def slot_skies(self) -> list[str]:
        """每個時段的天色（SKIES 的鍵；沒寫是空字串）。"""
        return self.meta["slot_skies"]

    @property
    def locations(self) -> dict[str, dict]:
        return self.meta["locations"]

    @property
    def objects(self) -> dict[str, tuple[str, dict]]:
        """所有環境物：id -> (所在地點 id, 定義)。環境物的 id 在整個劇本中不重複。"""
        return {o["id"]: (lid, o) for lid, loc in self.locations.items() for o in _named(loc.get("objects") or [])}

    @property
    def default_action_time(self) -> int:
        """行動沒寫 time 也沒寫 ticks 時消耗的時段數（default_action_time，預設 1）。"""
        return int(self.meta.get("default_action_time", 1))

    @property
    def default_action_ticks(self) -> int:
        """行動沒寫 time 也沒寫 ticks 時，另外消耗的刻度數（default_action_ticks，預設 0）。"""
        return int(self.meta.get("default_action_ticks", 0))

    def action(self, action_id: str) -> dict | None:
        return next((a for a in self.actions if a["id"] == action_id), None)

    def builtin(self, kind: str) -> dict | None:
        """內建行動（builtin 為 look、go、take、drop、wait、other）；被 disabled 拿掉時是 None。"""
        return next((a for a in self.actions if a.get("builtin") == kind), None)


def targets_of(action: dict) -> list[str]:
    """行動的對象類別清單（target 可以是字串或清單；沒寫時是 self）。"""
    t = action.get("target", "self")
    return list(t) if isinstance(t, list) else [t]


def is_tag(sd: dict) -> bool:
    """標籤型狀態：只能是 options 裡的其中一個選項。"""
    return isinstance(sd, dict) and sd.get("type") == "tag"


def tag_option(sd: dict, value) -> dict:
    return next((o for o in sd.get("options", []) if isinstance(o, dict) and o.get("name") == value), {})


def stat_init(sd: dict):
    if is_tag(sd):
        opts = sd.get("options") or [{}]
        return sd.get("init", opts[0].get("name"))
    return sd.get("init", sd.get("min", 0))


class _Reader:
    """讀 JSON 並把錯誤以「相對 worlds/ 的路徑」記錄下來。"""

    def __init__(self, base: Path, errors: list[str]):
        self.base = base
        self.errors = errors
        self.loaded: dict[str, object] = {}   # 相對路徑 -> 讀到的內容（算世界指紋用）

    def rel(self, path: Path) -> str:
        try:
            return path.relative_to(self.base).as_posix()
        except ValueError:
            return path.name

    def read(self, path: Path, default, optional: bool = False):
        if not path.exists():
            if not optional:
                self.errors.append(f"缺少檔案：{self.rel(path)}")
            return default
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            self.loaded[self.rel(path)] = data
            return data
        except json.JSONDecodeError as e:
            self.errors.append(f"{self.rel(path)} JSON 格式錯誤：第 {e.lineno} 行 {e.msg}")
            return default

    def fingerprint(self) -> str:
        """讀到的所有檔案內容的雜湊：只看內容，不受縮排、換行、鍵的順序影響；工坊的 workshop_layout.json
        與其他劇本的專屬檔案不會讀到，所以不算在內。"""
        text = json.dumps(self.loaded, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]

    def read_entities(self, wroot: Path, kind: str, scenario: str | None) -> dict[str, dict]:
        """一個檔一個實體（人物或地點）；id 等於檔名去掉前綴。"""
        out: dict[str, dict] = {}
        for p in sorted(wroot.glob("*.json")):
            info = classify_file(p.name)
            if not info or info["kind"] != kind or info.get("scenario") != scenario:
                continue
            obj = self.read(p, None)
            if not isinstance(obj, dict):
                if obj is not None:
                    self.errors.append(f"{self.rel(p)}：內容必須是物件")
                continue
            obj.setdefault("id", info["id"])
            if obj["id"] != info["id"]:
                self.errors.append(f"{self.rel(p)}：id「{obj['id']}」與檔名不同")
            out[info["id"]] = obj
        return out


def split_scenario_id(scenario_id: str) -> tuple[str, str]:
    world_id, sep, sub = scenario_id.partition(".")
    if not sep or not is_id(world_id) or not is_scenario_id(sub):
        raise FileNotFoundError(f"劇本 ID 格式應為「世界ID.劇本ID」：{scenario_id!r}")
    return world_id, sub


def ordered(ids, order) -> list:
    """依 order（id 清單）排序：列在 order 裡的照它的順序排前面，其餘維持原本的順序排在後面。"""
    pos = {x: i for i, x in enumerate(ids)}
    rank = {x: i for i, x in enumerate(order)} if isinstance(order, list) else {}
    return sorted(pos, key=lambda x: (rank.get(x, len(rank)), pos[x]))


def world_order(wdir: Path, kind: str) -> list:
    """world.json 的 order.<kind>（characters／scenarios）；讀不到或沒寫時是空清單。"""
    try:
        o = json.loads((wdir / "world.json").read_text(encoding="utf-8")).get("order")
    except (OSError, ValueError, AttributeError):
        return []
    v = o.get(kind) if isinstance(o, dict) else None
    return v if isinstance(v, list) else []


def scenario_files(wdir: Path) -> list[tuple[str, Path]]:
    """世界資料夾裡的劇本：[(劇本 ID, scn_<劇本>.json)]，依 world.json 的 order.scenarios 排序。"""
    found = {}
    for p in sorted(wdir.glob("scn_*.json")):
        info = classify_file(p.name)
        if info and info["kind"] == "scenario":
            found[info["scenario"]] = p
    return [(sid, found[sid]) for sid in ordered(found, world_order(wdir, "scenarios"))]


def list_scenarios(data_dir: Path) -> list[tuple[str, str]]:
    """回傳 [(完整劇本ID, 「世界名｜劇本名」)]。"""
    out = []
    for wfile in sorted((data_dir / "worlds").glob("*/world.json")):
        wdir = wfile.parent
        try:
            wname = json.loads(wfile.read_text(encoding="utf-8")).get("name", wdir.name)
        except Exception:
            wname = wdir.name + "（讀取失敗）"
        for sid, sfile in scenario_files(wdir):
            try:
                sname = json.loads(sfile.read_text(encoding="utf-8")).get("name", sid)
            except Exception:
                sname = sid + "（讀取失敗）"
            out.append((f"{wdir.name}.{sid}", f"{wname}｜{sname}"))
    return out


def _merge_by_id(base: list, extra: list, errors: list[str], what: str) -> list:
    """extra 中同 id 的項目取代 base 的項目，其餘附加在後。"""
    if not isinstance(base, list) or not isinstance(extra, list):
        errors.append(f"{what} 必須是陣列")
        return []
    out = list(base)
    index = {item.get("id"): i for i, item in enumerate(out) if isinstance(item, dict)}
    for item in extra:
        i = index.get(item.get("id")) if isinstance(item, dict) else None
        if i is None:
            out.append(item)
        else:
            out[i] = item
    return out


def _with_builtins(builtins: list[dict], actions: list[dict]) -> list[dict]:
    """內建行動在前；世界或劇本寫了同 id 的行動時，只覆蓋有寫的欄位；disabled 為 true 時拿掉。"""
    custom = {a.get("id"): a for a in actions if isinstance(a, dict)}
    out = []
    for b in builtins:
        over = custom.pop(b["id"], None)
        merged = {**b, **over} if over else b
        if not merged.get("disabled"):
            out.append(merged)
    return out + [a for a in actions if isinstance(a, dict) and a.get("id") in custom]


def _parse_sheet(raw, errors: list[str]) -> dict:
    """world.json 的 sheet：每一組都是清單（name 必填、id 選填）；內部轉成 {id: 定義}（desc 保持清單）。"""
    if not isinstance(raw, dict):
        errors.append("world.json sheet 必須是物件")
        raw = {}
    for g in raw:
        if g not in SHEET_GROUPS:
            errors.append(f"world.json sheet：不認得的分組「{g}」（可用 {'、'.join(SHEET_GROUPS)}）")
    sheet = {}
    for g in SHEET_GROUPS:
        entries = _named(assign_ids(raw.get(g, []), f"world.json sheet.{g}", errors))
        sheet[g] = entries if g == "desc" else {e["id"]: e for e in entries}
    return sheet


def _parse_fields(raw, errors: list[str]) -> dict[str, list[dict]]:
    if not isinstance(raw, dict):
        errors.append("world.json fields 必須是物件")
        raw = {}
    for g in raw:
        if g not in ("location", "item"):
            errors.append(f"world.json fields：不認得的分組「{g}」（只有 location、item；人物的描述欄位在 sheet.desc）")
    return {g: _named(assign_ids(raw.get(g, []), f"world.json fields.{g}", errors)) for g in ("location", "item")}


def load_scenario(data_dir: Path, scenario_id: str, all_characters: bool = False, strict: bool = True) -> Scenario:
    """all_characters：忽略 cast，讓世界的所有人物都出場（工坊用來檢查沒有出場的人物卡）。
    strict（工坊、測試）：有任何錯誤就丟出 ValueError（列出所有錯誤）。
    strict=False（遊玩）：有錯的行動、事件、結局、關鍵字、人物、關係、地點、出口、環境物、物品、招式、敵人
    停用並記在 scen.disabled，其餘照常載入；只有不屬於任何單一項目的錯誤（世界設定、劇本設定、主角）才丟出 ValueError。
    找不到世界或劇本時丟出 FileNotFoundError。"""
    try:
        return _load_scenario(data_dir, scenario_id, all_characters, strict)
    except (TypeError, AttributeError, KeyError, IndexError) as ex:   # 型別不對的內容讓載入器本身出錯
        raise ValueError(f"劇本「{scenario_id}」的格式有錯誤，無法載入：有欄位的型別不對"
                         f"（例如該寫物件、陣列的地方寫成了文字或數字）（{type(ex).__name__}：{ex}）") from ex


def _load_scenario(data_dir: Path, scenario_id: str, all_characters: bool, strict: bool = True) -> Scenario:
    world_id, sub = split_scenario_id(scenario_id)
    worlds = data_dir / "worlds"
    wroot = worlds / world_id
    if not (wroot / "world.json").is_file():
        raise FileNotFoundError(f"找不到世界：{world_id}")
    if not (wroot / file_name("scenario", sub)).is_file():
        raise FileNotFoundError(f"找不到劇本：{scenario_id}")
    errors: list[str] = []
    r = _Reader(worlds, errors)

    world = r.read(wroot / "world.json", {})
    sc = r.read(wroot / file_name("scenario", sub), {})
    if not isinstance(world, dict) or not isinstance(sc, dict):
        raise ValueError(f"劇本「{scenario_id}」有錯誤：world.json 與劇本檔的內容都必須是物件")
    sheet = _parse_sheet(world.get("sheet") or {}, errors)
    fields = _parse_fields(world.get("fields") or {}, errors)
    modes = {m["id"]: m for m in _named(assign_ids(world.get("modes", []), "world.json modes", errors))}
    factions = {f["id"]: f for f in _named(assign_ids(world.get("factions", []), "world.json factions", errors))}

    overrides: list[str] = []
    list_label = {"events": "事件", "actions": "行動", "items": "物品", "keywords": "關鍵字", "moves": "招式", "enemies": "敵人",
                  "quests": "任務"}

    def lst(kind: str) -> list:
        base = r.read(wroot / file_name(kind), [], optional=True) if kind in WORLD_LISTS else []
        extra = r.read(wroot / file_name(kind, sub), [], optional=True)
        if kind != "relations":
            assign_ids(base, file_name(kind), errors)
            assign_ids(extra, file_name(kind, sub), errors)
            if isinstance(base, list) and isinstance(extra, list):
                ids = {b.get("id") for b in base if isinstance(b, dict)}
                overrides.extend(f"{list_label[kind]}「{e.get('name') or e.get('id')}」" for e in extra
                                 if isinstance(e, dict) and e.get("id") in ids)
        return _merge_by_id(base, extra, errors, f"{kind}.json")

    relations = lst("relations")
    events, items, keywords, quests = (_named(lst(k)) for k in ("events", "items", "keywords", "quests"))
    moves, enemies = ({x["id"]: x for x in _named(lst(k))} for k in ("moves", "enemies"))
    builtins = _named(assign_ids(copy.deepcopy(list(BUILTIN_ACTIONS)), "內建行動", errors))
    actions = _with_builtins(builtins, _named(lst("actions")))
    if isinstance(sc.get("endings"), list):
        sc["endings"] = _named(assign_ids(sc["endings"], "劇本的 endings", errors))

    # 人物：cast 列出要出場的世界人物（可附局部覆寫）；劇本專屬人物一律出場
    pool = r.read_entities(wroot, "character", None)
    local_chars = r.read_entities(wroot, "character", sub)
    cast = None if all_characters else sc.get("cast")
    if cast is not None and not isinstance(cast, list):
        errors.append("劇本的 cast 必須是陣列（人物 id，或 {\"id\": 人物id, 要覆寫的欄位…}）")
        cast = []
    if cast is None:
        characters = dict(pool)
    else:
        characters = {}
        for item in cast:
            if not (isinstance(item, str) or (isinstance(item, dict) and isinstance(item.get("id"), str))):
                errors.append(f"劇本的 cast：「{item}」必須是人物 id，或寫了 id 的物件")
                continue
            cid, override = (item, {}) if isinstance(item, str) else (item["id"], item)
            if cid in local_chars:
                continue
            if cid not in pool:
                errors.append(f"劇本的 cast：世界中沒有人物「{cid}」")
                continue
            card = dict(pool[cid])
            card.update({k: v for k, v in override.items() if k != "id"})
            characters[cid] = card
    characters.update(local_chars)
    order = (world.get("order") or {}).get("characters") if isinstance(world.get("order"), dict) else None
    characters = {cid: characters[cid] for cid in ordered(characters, order)}

    # 地點：世界地點＋劇本地點（同 id 時劇本欄位覆寫世界欄位）；環境物補上 id
    locations = r.read_entities(wroot, "location", None)
    for lid, loc in r.read_entities(wroot, "location", sub).items():
        locations[lid] = {**locations.get(lid, {}), **loc}
    for lid, loc in locations.items():
        if "objects" in loc:
            assign_ids(loc["objects"], f"地點「{lid}」的 objects", errors)

    meta = {k: v for k, v in world.items() if k not in ("name", "description", "sheet", "calendar", "dice",
                                                         "fields", "modes", "factions")}
    cal = world.get("calendar")
    if cal is not None and not isinstance(cal, dict):
        errors.append("world.json 的 calendar 必須是物件")
        world["calendar"] = cal = {}
    slot_list = (cal or {}).get("time_slots") if isinstance((cal or {}).get("time_slots"), list) else []
    meta["time_slots"] = [slot_entry(s)[0] for s in slot_list]
    meta["slot_skies"] = [slot_entry(s)[1] for s in slot_list]
    meta.update({k: v for k, v in sc.items() if k != "narration"})
    if isinstance(sc.get("narration"), dict):
        meta["scenario_narration"] = sc["narration"]
    meta["locations"] = locations
    meta.pop("cast", None)

    scen = Scenario(scenario_id, wroot, meta, sheet, actions, events, characters, keywords, errors,
                    world_id=world_id, world=world, relations=relations, items=items, modes=modes, fields=fields,
                    factions=factions, moves=moves, enemies=enemies, quests=quests, fingerprint=r.fingerprint(),
                    overrides=overrides)
    _default_trade_checks(scen)
    if not strict:
        _validate_lenient(scen, sc)
        return scen
    _validate(scen, sc)   # 載入階段有錯也照樣檢查，錯誤一次列完
    if scen.errors:
        raise ValueError(f"劇本「{scenario_id}」有 {len(scen.errors)} 個錯誤：\n  - " + "\n  - ".join(scen.errors))
    return scen


def default_dc(dice: str, chance: float) -> int:
    """成功率最接近 chance 的 dc（擲 dice、總和 ≥ dc 算成功；不計大成功與大失敗）。"""
    n, sides = parse_dice(dice)
    dist = sum_distribution(n, sides)
    best, best_gap = n, 2.0
    for dc in range(n, n * sides + 1):
        p = sum(pr for total, pr in dist.items() if total >= dc)
        if abs(p - chance) < best_gap:
            best, best_gap = dc, abs(p - chance)
    return best


def _default_trade_checks(scen: Scenario) -> None:
    """索取、偷竊沒寫 check 時，依世界（劇本）的預設骰子補上預設檢定（成功率見 TRADE_CHANCE）。"""
    dice = "2d6"
    for src in (scen.world.get("dice"), scen.meta.get("dice")):
        if isinstance(src, dict) and isinstance(src.get("default"), str):
            dice = src["default"]
    for a in scen.actions:
        b = a.get("builtin")
        if b in TRADE_CHANCE and "check" not in a:
            try:
                a["check"] = {"dc": default_dc(dice, TRADE_CHANCE[b])}
            except ExprError:
                pass   # 骰子格式錯誤由 _check_dice_rules 報


NOTE = ("note",)   # 只提醒、不停用的錯誤（例如出口被停用後變成死路的地點：遊玩時仍可以待在那裡）


def _validate_lenient(scen: Scenario, raw_scenario: dict) -> None:
    """遊玩用的驗證：停用有錯的項目後重新驗證（停用一個項目可能讓引用它的項目跟著出錯），直到沒有新的錯誤。
    載入階段的錯誤（缺名稱、ID 重複、cast 列了不存在的人物、清單檔 JSON 壞掉）一律只提示：那些項目在載入時就已經略過了。"""
    notes = [f"已略過：{m}" for m in scen.errors]
    for _ in range(50):
        scen.errors, scen._owners = [], {}
        _validate(scen, raw_scenario)
        if not scen.errors:
            break
        fatal = [m for i, m in enumerate(scen.errors) if i not in scen._owners]
        if fatal:
            raise ValueError(f"劇本「{scen.id}」有 {len(fatal)} 個無法略過的錯誤：\n  - " + "\n  - ".join(fatal))
        owners = {o for o in scen._owners.values() if o != NOTE}
        for i, m in enumerate(scen.errors):
            if scen._owners[i] != NOTE:
                notes.append(f"已停用：{m}")
        if not owners:   # 只剩提醒
            notes += [f"提醒：{m}" for i, m in enumerate(scen.errors) if scen._owners[i] == NOTE]
            break
        _prune(scen, owners)
    scen.errors, scen._owners = [], {}
    scen.disabled = list(dict.fromkeys(notes))


def _prune(scen: Scenario, owners: set) -> None:
    """拿掉驗證時出錯的項目（owners：("action", id)、("exit", 地點, 第幾個) 等，見 _validate 與各模組的 validate）。"""
    has = lambda *o: o in owners
    scen.actions = [a for a in scen.actions if not has("action", a["id"])]
    scen.events = [x for x in scen.events if not has("event", x["id"])]
    scen.keywords = [x for x in scen.keywords if not has("keyword", x["id"])]
    scen.items = [x for x in scen.items if not has("item", x["id"])]
    scen.quests = [x for x in scen.quests if not has("quest", x["id"])]
    if has("currency"):   # 貨幣的物品被停用：不能買賣（商店照樣檢查、照樣可以贈送、索取、偷竊）
        scen.world["trade"] = {k: v for k, v in scen.world["trade"].items() if k != "currency"}
        scen.__dict__["_currency_pruned"] = True
    gen = scen.world.get("generate")
    for kind, key in (("item", "archetypes"), ("quest", "rewards")):   # AI 新增事物的原型、獎勵：只停用有錯的那一個
        lst = gen.get(kind, {}).get(key) if isinstance(gen, dict) and isinstance(gen.get(kind), dict) else None
        if isinstance(lst, list):
            gen[kind][key] = [x for i, x in enumerate(lst) if not has(key, i)]
    if isinstance(scen.meta.get("endings"), list):
        scen.meta["endings"] = [x for x in scen.meta["endings"] if not has("ending", x.get("id"))]
    if isinstance(scen.relations, list):
        scen.relations = [x for i, x in enumerate(scen.relations) if not has("relation", i)]
    for kind, table in (("character", scen.characters), ("move", scen.moves), ("enemy", scen.enemies),
                        ("location", scen.meta["locations"])):
        for k in [k for k in table if has(kind, k)]:
            del table[k]
    for lid, loc in scen.meta["locations"].items():
        if isinstance(loc.get("exits"), list):
            loc["exits"] = [x for i, x in enumerate(loc["exits"]) if not has("exit", lid, i)]
        if isinstance(loc.get("objects"), list):
            loc["objects"] = [o for o in loc["objects"] if not (isinstance(o, dict) and has("object", lid, o.get("id")))]
    starts = [scen.meta.get("start", {}).get("items")] + [p.get("items") for p in scen.meta.get("playable") or []
                                                          if isinstance(p, dict)]
    for inv in starts:
        if isinstance(inv, dict):
            for iid in [i for i in inv if has("start_item", i)]:
                del inv[iid]


# === 驗證 ===

def check_keys(obj: dict, allowed, where: str, errors: list[str]) -> None:
    """不認得的欄位一律報錯（拼錯、舊格式的欄位都會被抓到）。"""
    for k in obj:
        if k not in allowed:
            errors.append(f"{where}：不認得的欄位「{k}」（可用 {'、'.join(allowed)}）")


def _dice_rule_ok(v) -> bool:
    return v in ("max", "min", "none") or (isinstance(v, int) and not isinstance(v, bool))


def _check_dice_rules(rules, where: str, e: list[str]) -> None:
    if not isinstance(rules, dict):
        e.append(f"{where}：dice 必須是物件")
        return
    for k in rules:
        if k not in ("default", "crit", "fumble", "show_chance"):
            e.append(f"{where}：dice 不認得的欄位「{k}」（可用 default、crit、fumble、show_chance）")
    if "default" in rules:
        try:
            parse_dice(rules["default"])
        except ExprError as ex:
            e.append(f"{where}：dice.default {ex}")
    for k in ("crit", "fumble"):
        if k in rules and not _dice_rule_ok(rules[k]):
            e.append(f"{where}：dice.{k} 必須是 max、min、none 或整數")
    if "show_chance" in rules and not isinstance(rules["show_chance"], bool):
        e.append(f"{where}：dice.show_chance 必須是 true 或 false")


def _check_expr(src, where: str, errors: list[str]) -> None:
    if isinstance(src, (int, float, bool)):
        return
    try:
        compile_expr(src)
    except ExprError as e:
        errors.append(f"{where}：{e}")


def _check_template(text: str, where: str, errors: list[str]) -> None:
    for m in _TEMPLATE_RE.finditer(text or ""):
        _check_expr(m.group(1), f"{where} 的 {{{m.group(1)}}}", errors)


def check_duration(obj: dict, where: str, errors: list[str]) -> None:
    """耗時：time（時段數）與 ticks（刻度數），都可以是非負整數或運算式。"""
    for k in ("time", "ticks"):
        if k not in obj:
            continue
        v = obj[k]
        if isinstance(v, bool) or (isinstance(v, (int, float)) and v < 0):
            errors.append(f"{where}：{k} 必須是非負的數字或運算式")
        elif isinstance(v, str):
            _check_expr(v, f"{where} 的 {k}", errors)
        elif not isinstance(v, (int, float)):
            errors.append(f"{where}：{k} 必須是非負的數字或運算式")


def _check_id_list(value, valid, label: str, where: str, errors: list[str]) -> None:
    if not (isinstance(value, list) and all(isinstance(x, str) for x in value)):
        errors.append(f"{where}：必須是{label}的清單")
        return
    for x in value:
        if x not in valid:
            errors.append(f"{where}：沒有{label}「{x}」")


def effect_target(scen: Scenario, path: str) -> tuple[str, str] | None:
    """效果路徑 → (分組, 欄位)；分組：attrs、skills、status、relation、tags、inv、flags、override、mode、weather。
    無效時回傳 None。spawn（生成敵人）、ambush（偷襲：敵方立刻出手）也是一個分組。
    player.<能力值>  player.skills.<技能>  player.status.<狀態>
    npc.<能力值或關係值>  npc.skills.<技能>  npc.status.<狀態>（npc 換成 npcs.<人物> 同理；npcs.<人物>.override 為位置覆寫）
    player.factions  npc.factions  npcs.<人物>.factions（加入、退出陣營）
    rel.<甲>.<乙>.<關係值或 tags>  inv.<物品>  flags.<名稱>  mode（進入或退出模式）  weather（天氣覆寫）
    npc.inv.<物品>  npcs.<人物>.inv.<物品>（人物身上的物品，分組 npc_inv）  quests.<任務>（start、next、done、fail）
    self.<能力值>  self.skills.<技能>  self.status.<狀態>  self.factions：帶著這個狀態的人（主角或 NPC），
    只能用在狀態本身的效果（per_slot、on_expire、on_min、on_max），由 _check_effects 的 own 把關"""
    parts = path.split(".")
    root, rest = parts[0], parts[1:]
    if root in ("mode", "weather", "spawn", "ambush"):
        return (root, root) if not rest else None
    if root == "flags":
        return ("flags", rest[0]) if len(rest) == 1 else None
    if root == "inv":
        return ("inv", rest[0]) if len(rest) == 1 and any(it.get("id") == rest[0] for it in scen.items) else None
    if root == "quests":
        return ("quest", rest[0]) if len(rest) == 1 and any(q.get("id") == rest[0] for q in scen.quests) else None
    if root == "rel":
        ok_id = lambda x: x in scen.characters or x in ("player", "npc")  # noqa: E731
        if len(rest) == 3 and ok_id(rest[0]) and ok_id(rest[1]):
            if rest[2] == "tags":
                return "tags", "tags"
            if rest[2] in scen.relation_defs:
                return "relation", rest[2]
        return None
    if root == "npcs":
        if not rest or rest[0] not in scen.characters:
            return None
        rest = rest[1:]
        if rest == ["override"]:
            return "override", "override"
    elif root not in ("player", "npc", "self"):
        return None
    if root in ("npc", "npcs") and len(rest) == 2 and rest[0] == "inv":   # 人物身上的物品
        return ("npc_inv", rest[1]) if any(it.get("id") == rest[1] for it in scen.items) else None
    if rest == ["factions"]:
        return "factions", "factions"
    if len(rest) == 2 and rest[0] in ("skills", "status") and rest[1] in scen.sheet[rest[0]]:
        return rest[0], rest[1]
    if len(rest) == 1:
        group = "attrs" if root in ("player", "self") and rest[0] in scen.attr_defs else (
            scen.stat_group(rest[0]) if root in ("npc", "npcs") else None)
        return (group, rest[0]) if group else None
    return None


def _check_effects(scen: Scenario, effects: dict, where: str, errors: list[str], own: bool = False) -> None:
    """own：狀態本身的效果（per_slot、on_expire、on_min、on_max）。這時可以用 self.（帶著這個狀態的人），
    但沒有「目前的對象」，不能用 npc.。"""
    if not isinstance(effects, dict):
        errors.append(f"{where}：必須是物件")
        return
    for path, value in effects.items():
        parts = path.split(".")
        if own and (parts[0] == "npc" or (parts[0] == "rel" and "npc" in parts[1:3])):
            errors.append(f"{where}：狀態的效果沒有「目前的對象」，不能用「{path}」（帶著這個狀態的人寫 self.…）")
            continue
        if not own and parts[0] == "self":
            errors.append(f"{where}：「{path}」的 self. 只能用在狀態的 per_slot、on_expire、on_min、on_max")
            continue
        tgt = effect_target(scen, path)
        if tgt is None:
            errors.append(f"{where}：無效的效果欄位「{path}」（可用 player.<能力值>、player.skills.<技能>、"
                          "player.status.<狀態>、player.factions、npc.…、npcs.<人物>.…、rel.<甲>.<乙>.<關係值或 tags>、"
                          "inv.<物品>、npc.inv.<物品>、npcs.<人物>.inv.<物品>、quests.<任務>、flags.<名稱>、mode、weather、spawn"
                          + ("、self.<能力值>、self.skills.<技能>、self.status.<狀態>、self.factions" if own else "") + "）")
            continue
        group, key = tgt
        if group == "tags":
            if not (isinstance(value, list) or (isinstance(value, str) and value[:1] in "+-" and value[1:].strip())):
                errors.append(f"{where}：「{path}」的值必須是 \"+標籤\"、\"-標籤\" 或字串陣列")
        elif group == "factions":
            ids = value if isinstance(value, list) else [value[1:].strip()] if (
                isinstance(value, str) and value[:1] in "+-") else None
            if ids is None:
                errors.append(f"{where}：「{path}」的值必須是 \"+陣營\"（加入）、\"-陣營\"（退出）或陣營清單")
            else:
                _check_id_list(ids, scen.factions, "陣營", f"{where} 的 {path}", errors)
        elif group == "override":
            _check_override(scen, value, f"{where} 的 {path}", errors)
        elif group == "mode":
            _check_mode_effect(scen, value, f"{where} 的 mode", errors)
        elif group == "weather":
            _check_weather_effect(scen, value, f"{where} 的 weather", errors)
        elif group == "spawn":
            _check_spawn_effect(scen, value, f"{where} 的 spawn", errors)
        elif group == "quest":
            if value not in QUEST_EFFECTS:
                errors.append(f"{where}：「{path}」的值必須是 {'、'.join(QUEST_EFFECTS)} 之一"
                              "（接下任務、完成目前階段、直接完成、失敗）")
        elif group == "ambush":
            if scen.combat is None:
                errors.append(f"{where} 的 ambush：world.json 沒有 combat（戰鬥設定）")
            elif not isinstance(value, bool):
                errors.append(f"{where} 的 ambush（偷襲）：必須是 true 或 false")
        elif group == "status" and is_tag(scen.status_defs[key]):
            if not tag_option(scen.status_defs[key], value):
                errors.append(f"{where}：「{path}」的值必須是狀態「{key}」的選項之一")
        elif isinstance(value, str):
            _check_expr(value[1:] if value.startswith("=") else value, f"{where} 的 {path}", errors)


def _check_spawn_effect(scen: Scenario, value, where: str, errors: list[str]) -> None:
    """spawn 效果：{敵人範本: 數量}，生成雜兵並進入戰鬥模式（world.json 要有 combat）。數量可以是運算式。"""
    if scen.combat is None:
        errors.append(f"{where}：world.json 沒有 combat（戰鬥設定），不能生成敵人")
        return
    if not (isinstance(value, dict) and value):
        errors.append(f"{where}：必須是 {{敵人: 數量}}，例如 {{\"山賊\": 3}}")
        return
    for eid, n in value.items():
        if eid not in scen.enemies:
            errors.append(f"{where}：沒有敵人「{eid}」" + (f"（可用：{'、'.join(scen.enemies)}）" if scen.enemies else "（還沒有 enemies.json）"))
        elif isinstance(n, str):
            _check_expr(n, f"{where} 的 {eid}", errors)
        elif not (isinstance(n, int) and not isinstance(n, bool) and n >= 1):
            errors.append(f"{where} 的 {eid}：數量必須是 1 以上的整數或運算式")


def _check_mode_effect(scen: Scenario, value, where: str, errors: list[str]) -> None:
    """mode 效果："exit"（退出目前的模式），或 {"enter": 模式, "with": "npc" 或 [人物…]}。"""
    if value == "exit":
        return
    if not isinstance(value, dict) or value.get("enter") not in scen.modes:
        errors.append(f"{where}：必須是 \"exit\" 或 {{\"enter\": 模式, \"with\": \"npc\" 或 [人物]}}"
                      + (f"（可用的模式：{'、'.join(scen.modes)}）" if scen.modes else "（world.json 還沒有定義 modes）"))
        return
    check_keys(value, ("enter", "with"), where, errors)
    w = value.get("with", "npc")
    if w != "npc":
        _check_id_list(w, scen.characters, "出場人物", f"{where} 的 with", errors)


def _check_weather_effect(scen: Scenario, value, where: str, errors: list[str]) -> None:
    """weather 效果：{"set": 天氣, "until": {"day": 天, "slot": 時段}} 或 null（解除覆寫，下個時段照常骰）。
    until 的 day 是故事的第幾天（同 time.day），day、slot 可以是整數或運算式（如 "time.day + 1"）；
    沒寫 until 時只維持到下一次跨過時段。"""
    if value is None:
        return
    names = scen.calendar.weather_names()
    if not names:
        errors.append(f"{where}：這個世界沒有天氣（先在 calendar 的 seasons、months 或 weather 寫天氣權重）")
        return
    if not isinstance(value, dict) or value.get("set") not in names:
        errors.append(f"{where}：必須是 {{\"set\": 天氣, \"until\": {{\"day\", \"slot\"}}}} 或 null"
                      f"（天氣只能用權重裡出現過的名稱：{'、'.join(names)}）")
        return
    check_keys(value, WEATHER_EFFECT_KEYS, where, errors)
    until = value.get("until")
    if until is None:
        return
    if not (isinstance(until, dict) and "day" in until):
        errors.append(f"{where}：until 必須是 {{\"day\": 天, \"slot\": 時段}}（day 必填）")
        return
    check_keys(until, ("day", "slot"), f"{where} 的 until", errors)
    for k in ("day", "slot"):
        v = until.get(k, 0)
        if isinstance(v, str):
            _check_expr(v, f"{where} 的 until 的 {k}", errors)
        elif not (isinstance(v, int) and not isinstance(v, bool) and v >= 0):
            errors.append(f"{where} 的 until 的 {k}：必須是非負整數或運算式")


def _check_override(scen: Scenario, value, where: str, errors: list[str]) -> None:
    if value is None:
        return
    if not isinstance(value, dict) or value.get("location") not in scen.locations:
        errors.append(f"{where}：必須是 {{\"location\": 地點, \"until\": \"leave\" 或 {{\"day\", \"slot\"}}}} 或 null")
        return
    until = value.get("until", "leave")
    if until != "leave" and not (isinstance(until, dict) and isinstance(until.get("day"), int)
                                 and isinstance(until.get("slot", 0), int)):
        errors.append(f"{where}：until 必須是 \"leave\"（主角離開該地點時解除）或 {{\"day\": 天, \"slot\": 時段}}")


def _check_outcome(scen: Scenario, block: dict, where: str, errors: list[str]) -> None:
    _check_effects(scen, block.get("effects", {}), f"{where} 的 effects", errors)
    _check_template(block.get("fact", ""), f"{where} 的 fact", errors)


# 玩家在遊戲裡可以改的說書設定（0.13.0；存在 state["narration"]，只影響這一局）
PLAYER_NARRATION = ("preset", "view", "backstage")


def narration_settings(scen: "Scenario", state: dict | None = None) -> dict:
    """說書設定：預設值 ← world.json 的 narration ← 劇本的 narration（劇本寫了的欄位蓋過世界；字數的 min、max 各自覆蓋）
    ← 玩家在這一局改的（state["narration"]，只有 PLAYER_NARRATION 的欄位）。"""
    w = scen.world.get("narration") if isinstance(scen.world.get("narration"), dict) else {}
    s = scen.meta.get("scenario_narration") or {}
    p = (state or {}).get("narration") or {}
    out = {**NARRATION_DEFAULTS, **{k: v for k, v in w.items() if k in NARRATION_KEYS},
           **{k: v for k, v in s.items() if k in NARRATION_KEYS},
           **{k: v for k, v in p.items() if k in PLAYER_NARRATION}}
    out["length"] = {**NARRATION_DEFAULTS["length"], **(w.get("length") or {}), **(s.get("length") or {})}
    preset = styles().get(out["preset"]) or {}
    out["style"] = "；".join(x for x in (preset.get("text", ""), out["style"].strip()) if x) or DEFAULT_STYLE
    out["rules"] = list(preset.get("rules") or []) + list(out["rules"])
    return out


def _check_narration(obj: dict, where: str, e: list[str]) -> None:
    """world.json 或劇本的 narration（說書設定）。"""
    if "narration" not in obj:
        return
    n = obj["narration"]
    where = f"{where} 的 narration"
    if not isinstance(n, dict):
        e.append(f"{where} 必須是物件，例如 {{\"person\": \"second\", \"length\": {{\"min\": 150, \"max\": 350}}}}")
        return
    check_keys(n, NARRATION_KEYS, where, e)
    if "style" in n and not isinstance(n["style"], str):
        e.append(f"{where} 的 style（說書人的口氣與文風）必須是文字")
    if "preset" in n and n["preset"] != "" and n["preset"] not in styles():
        names = "、".join(f"{k}（{v['label']}）" for k, v in styles().items())
        e.append(f"{where} 的 preset（預設風格）必須是 {names} 之一")
    if "view" in n and n["view"] not in VIEWS:
        e.append(f"{where} 的 view 必須是 limited（限知）或 omniscient（全知）")
    if "backstage" in n and not isinstance(n["backstage"], bool):
        e.append(f"{where} 的 backstage（全知時的幕後場景）必須是 true 或 false")
    if "person" in n and n["person"] not in ("third", "second"):
        e.append(f"{where} 的 person 必須是 third（第三人稱）或 second（第二人稱，用「你」稱呼主角）")
    nl = n.get("length")
    if nl is not None:
        if not isinstance(nl, dict) or set(nl) - {"min", "max"}:
            e.append(f"{where} 的 length 必須是 {{\"min\": 最少字數, \"max\": 最多字數}}")
        else:
            lo, hi = nl.get("min", 150), nl.get("max", 350)
            if not all(isinstance(x, int) and not isinstance(x, bool) and 10 <= x <= 5000 for x in (lo, hi)) or lo > hi:
                e.append(f"{where} 的 length：字數要是 10～5000 的整數，而且 min 不大於 max")
    rules = n.get("rules")
    if rules is not None and not (isinstance(rules, list) and all(isinstance(x, str) and x.strip() for x in rules)):
        e.append(f"{where} 的 rules 必須是文字清單（每條一個規則）")


def _check_director(w: dict, e: list[str]) -> None:
    """world.json 的 director（敘事導演）：{"enabled": true, "pacing": "中"}。"""
    d = w.get("director")
    if d is None:
        return
    if not isinstance(d, dict):
        e.append("world.json 的 director 必須是物件，例如 {\"enabled\": true, \"pacing\": \"中\"}")
        return
    check_keys(d, DIRECTOR_KEYS, "world.json 的 director", e)
    if "enabled" in d and not isinstance(d["enabled"], bool):
        e.append("world.json 的 director 的 enabled 必須是 true 或 false")
    if "pacing" in d and d["pacing"] not in PACINGS:
        e.append("world.json 的 director 的 pacing（節奏）必須是 緩、中、快 之一")


def director_settings(scen: "Scenario") -> dict:
    d = scen.world.get("director") if isinstance(scen.world.get("director"), dict) else {}
    return {"enabled": d.get("enabled", True), "pacing": d.get("pacing", "中")}


def check_skeleton(sk, where: str, e: list[str], expr: bool = True) -> None:
    """劇情骨架的格式（劇本的 skeleton，也用來檢查 AI 規劃的骨架；AI 的骨架沒有 until，expr=False）。"""
    if not isinstance(sk, dict):
        e.append(f"{where} 必須是物件：{{conflict, goal, acts: [{{goal, until?}}], twists: [{{text, truth, act}}]}}")
        return
    check_keys(sk, SKELETON_KEYS, where, e)
    for k in ("conflict", "goal"):
        if k in sk and not isinstance(sk[k], str):
            e.append(f"{where} 的 {k} 必須是文字")
    acts = sk.get("acts")
    if not (isinstance(acts, list) and 1 <= len(acts) <= MAX_ACTS):
        e.append(f"{where} 的 acts（幕次）必須是 1～{MAX_ACTS} 項的清單")
        acts = []
    for i, a in enumerate(acts):
        aw = f"{where} 的 acts[{i}]"
        if not (isinstance(a, dict) and isinstance(a.get("goal"), str) and a["goal"].strip()):
            e.append(f"{aw}：必須是寫了 goal（這一幕的目標）的物件")
            continue
        check_keys(a, ACT_KEYS, aw, e)
        if "until" in a:
            if expr:
                _check_expr(a["until"], f"{aw} 的 until", e)
            else:
                e.append(f"{aw}：不能寫 until")
    twists = sk.get("twists", [])
    if not isinstance(twists, list):
        e.append(f"{where} 的 twists（預定轉折）必須是清單")
        twists = []
    for i, t in enumerate(twists):
        tw = f"{where} 的 twists[{i}]"
        if not (isinstance(t, dict) and isinstance(t.get("text"), str) and t["text"].strip()):
            e.append(f"{tw}：必須是寫了 text（轉折的表面現象）的物件")
            continue
        check_keys(t, TWIST_KEYS, tw, e)
        if "truth" in t and not isinstance(t["truth"], str):
            e.append(f"{tw}：truth（真相）必須是文字")
        act = t.get("act", 1)
        if not (isinstance(act, int) and not isinstance(act, bool) and 1 <= act <= max(len(acts), 1)):
            e.append(f"{tw}：act（第幾幕起才能揭曉）必須是 1～{max(len(acts), 1)} 的整數")


def _check_order(scen: Scenario, e: list[str]) -> None:
    """order：{"characters": [人物 id…], "scenarios": [劇本 id…]}，只能列世界裡有的（含劇本專屬人物）。"""
    o = scen.world.get("order")
    if o is None:
        return
    if not isinstance(o, dict):
        e.append("world.json 的 order（排序）必須是物件 {\"characters\": [人物 id…], \"scenarios\": [劇本 id…]}")
        return
    check_keys(o, ORDER_KEYS, "world.json 的 order", e)
    infos = [classify_file(p.name) for p in scen.root.glob("*.json")]
    known = {"characters": {i["id"] for i in infos if i and i["kind"] == "character"},
             "scenarios": {i["scenario"] for i in infos if i and i["kind"] == "scenario"}}
    for k in ORDER_KEYS:
        v = o.get(k, [])
        if not (isinstance(v, list) and all(isinstance(x, str) for x in v)) or len(set(v)) != len(v):
            e.append(f"world.json 的 order.{k} 必須是不重複的 id 清單")
            continue
        if bad := [x for x in v if x not in known[k]]:
            e.append(f"world.json 的 order.{k}：沒有{'人物' if k == 'characters' else '劇本'}「{'、'.join(bad)}」")


def _check_world(scen: Scenario, e: list[str]) -> None:
    w = scen.world
    check_keys(w, WORLD_KEYS, "world.json", e)
    _check_order(scen, e)
    _check_narration(w, "world.json", e)
    _check_director(w, e)
    for key in ("name", "setting"):
        if not (isinstance(w.get(key), str) and w[key].strip()):
            e.append(f"world.json 缺少「{key}」（{'世界名稱' if key == 'name' else '世界觀'}，必填）")
    cal = w.get("calendar")
    if not isinstance(cal, dict):
        e.append("world.json 缺少 calendar（曆法，必填，至少要有 time_slots）")
        return
    check_keys(cal, CALENDAR_KEYS, "world.json calendar", e)
    slots = cal.get("time_slots")
    entries = [slot_entry(s) for s in slots] if isinstance(slots, list) else []
    if not (entries and all(name.strip() for name, _ in entries)):
        e.append("world.json calendar.time_slots：時段清單必填，至少一個時段；每一項寫 [\"名稱\", \"天色\"]（或只寫名稱）")
    else:
        names = [n for n, _ in entries]
        if len(set(names)) != len(names):
            e.append("world.json calendar.time_slots：時段名稱不能重複")
        for name, sky in entries:
            if sky and sky not in SKIES:
                e.append(f"world.json calendar.time_slots：時段「{name}」的天色「{sky}」不是可用的天色"
                         f"（可用：{'、'.join(SKIES)}，或留空不上色）")
    for k in ("default_action_time", "default_action_ticks"):
        if k in w and not (isinstance(w[k], int) and not isinstance(w[k], bool) and w[k] >= 0):
            e.append(f"world.json {k} 必須是非負整數")
    _check_factions(scen, e)
    _check_trade(scen, e)
    import game_create   # 依賴本模組，於此延後 import
    game_create.validate(scen, e)


def _check_trade(scen: Scenario, e: list[str]) -> None:
    tr = scen.world.get("trade")
    if tr is None:
        return
    if not isinstance(tr, dict):
        e.append("world.json 的 trade 必須是物件")
        return
    check_keys(tr, TRADE_KEYS, "world.json trade", e)
    with _Guard(e, "world.json trade.currency", ("currency",), scen):   # 貨幣停用＝不能買賣，其餘照常
        if "currency" in tr and tr["currency"] not in {it["id"] for it in scen.items}:
            e.append(f"world.json trade.currency：沒有物品「{tr['currency']}」（貨幣是一個物品，例如金幣）")
    r = tr.get("sell_ratio", DEFAULT_SELL_RATIO)
    if not (isinstance(r, (int, float)) and not isinstance(r, bool) and 0 <= r <= 1):
        e.append("world.json trade.sell_ratio（收購價是售價的幾成）必須是 0～1 的數字")
    pen = tr.get("steal_penalty")
    if pen is not None:
        if not isinstance(pen, dict):
            e.append("world.json trade.steal_penalty 必須是 {關係值: 變化量}，例如 {\"信任\": -20}")
        else:
            for k, v in pen.items():
                if k not in scen.relation_defs:
                    e.append(f"world.json trade.steal_penalty：「{k}」不是 sheet.relation 定義的關係值")
                elif not (isinstance(v, (int, float)) and not isinstance(v, bool)):
                    e.append(f"world.json trade.steal_penalty 的 {k}：變化量必須是數字")


def faction_category_clash(scen: Scenario, ids) -> str | None:
    """陣營清單裡同一個類別有兩個陣營時，回傳那個類別；沒有時回傳 None。"""
    seen = set()
    for f in ids:
        cat = scen.factions.get(f, {}).get("category")
        if cat in seen:
            return cat
        if cat:
            seen.add(cat)
    return None


def _check_factions(scen: Scenario, e: list[str]) -> None:
    cats = scen.world.get("faction_categories", [])
    if not (isinstance(cats, list) and all(isinstance(c, str) and c.strip() for c in cats) and len(set(cats)) == len(cats)):
        e.append("world.json faction_categories（陣營類別）必須是不重複的文字清單，例如 [\"組織\", \"種族\"]（排前面的優先）")
        cats = []
    for fid, f in scen.factions.items():
        where = f"world.json 陣營「{f['name']}」"
        check_keys(f, FACTION_KEYS, where, e)
        if "category" in f and f["category"] not in cats:
            e.append(f"{where}：類別「{f['category']}」不在 faction_categories 中")
        st = f.get("stances", {})
        if not isinstance(st, dict):
            e.append(f"{where}：stances 必須是物件 {{\"其他陣營\": \"盟友\"、\"敵對\" 或 \"中立\"}}")
            continue
        for other, v in st.items():
            if other == fid:
                e.append(f"{where}：stances 不能寫自己（同陣營的人一律是盟友）")
            elif other not in scen.factions:
                e.append(f"{where}：stances 中沒有陣營「{other}」")
            if v not in STANCES:
                e.append(f"{where}：對「{other}」的立場必須是 {'、'.join(STANCES)} 之一")


def _check_sheet(scen: Scenario, e: list[str]) -> None:
    for g in STAT_GROUPS:
        for sid, sd in scen.sheet[g].items():
            where = f"world.json sheet.{g}「{sd['name']}」"
            check_keys(sd, STAT_KEYS, where, e)
            if "chronicle" in sd and not isinstance(sd["chronicle"], bool):
                e.append(f"{where}：chronicle（分級變化要不要寫進大事記）必須是 true 或 false")
            if g == "status" and is_tag(sd):
                opts = sd.get("options")
                if not (isinstance(opts, list) and opts and all(isinstance(o, dict) and o.get("name") for o in opts)):
                    e.append(f"{where}：標籤型狀態需要 options（[{{\"name\": 選項, \"check\": 檢定修正, "
                             "\"disables\": [行動], \"time\": 耗時倍率}}]）")
                    continue
                if "init" in sd and not tag_option(sd, sd["init"]):
                    e.append(f"{where}：init 必須是 options 的其中一個")
                for k in ("on_min", "on_max"):
                    if k in sd:
                        e.append(f"{where}：{k} 只用於數值狀態（標籤型狀態的計時寫在選項的 lasts、per_slot、on_expire）")
                for i, o in enumerate(opts):
                    ow = f"{where} 的 options[{i}]（選項「{o['name']}」）"
                    check_keys(o, TAG_OPTION_KEYS, ow, e)
                    _check_tag_timer(scen, o, ow, e)
                    for k in ("check_bonus", "adv"):
                        if k in o and not (isinstance(o[k], int) and not isinstance(o[k], bool)):
                            e.append(f"{ow}：{k} 必須是整數")
                    if "time_scale" in o and not (isinstance(o["time_scale"], (int, float))
                                                  and not isinstance(o["time_scale"], bool) and o["time_scale"] > 0):
                        e.append(f"{ow}：time_scale（耗時倍率）必須是大於 0 的數字，例如 0.5（事半功倍）、2（事倍功半）")
                    for aid in o.get("disables", []):
                        if not scen.action(aid):
                            e.append(f"{ow}：disables 中沒有行動「{aid}」")
                continue
            if "type" in sd and sd["type"] not in ("int", "tag"):
                e.append(f"{where}：type 只能是 int 或 tag（標籤型狀態）")
            if "type" in sd and sd["type"] == "tag" and g != "status":
                e.append(f"{where}：只有狀態可以是標籤型")
            lo, hi = sd.get("min"), sd.get("max")
            if g == "status" and isinstance(hi, str):
                _check_expr(hi, f"{where} 的 max", e)
                ok = isinstance(lo, int)
            else:
                ok = isinstance(lo, int) and isinstance(hi, int) and lo < hi
            if not ok:
                e.append(f"{where}：需要整數 min < max" + ("（狀態的 max 可以是運算式，用 self 代表人物本身）"
                                                          if g == "status" else ""))
            for k in ("on_min", "on_max"):
                if k in sd:
                    if g != "status":
                        e.append(f"{where}：{k} 只用於狀態（觸及上下限時的效果）")
                    else:
                        _check_effects(scen, sd[k], f"{where} 的 {k}", e, own=True)
            if "grow" in sd:
                if g != "skills":
                    e.append(f"{where}：grow 只用於技能")
                else:
                    _check_expr(sd["grow"], f"{where} 的 grow", e)
    for sid in set(scen.attr_defs) & set(scen.relation_defs):
        e.append(f"world.json：「{sid}」同時是能力值與關係值，請改名（npc.{sid} 會分不清）")
    for sid in set(scen.attr_defs) & set(_HOLDER_KEYS):
        e.append(f"world.json sheet.attrs：「{sid}」是保留字，不能當能力值 id")
    for f in [*scen.desc_defs, *scen.field_defs("location"), *scen.field_defs("item")]:
        check_keys(f, TEXT_FIELD_KEYS, f"world.json 文字欄位「{f['name']}」", e)


def _check_tag_timer(scen: Scenario, o: dict, ow: str, e: list[str]) -> None:
    """標籤選項的計時：lasts（持續時間 {"time", "ticks"}）、per_slot（每跨一個時段的效果）、
    on_expire（時間到的效果；時間到時先回到第一個選項，再套用 on_expire，所以 on_expire 可以改成別的選項）。"""
    if "lasts" in o:
        lasts = o["lasts"]
        if not (isinstance(lasts, dict) and any(k in lasts for k in LASTS_KEYS)):
            e.append(f"{ow} 的 lasts：持續時間必須是 {{\"time\": 時段數, \"ticks\": 刻度數}}（至少寫一個，可用運算式）")
        else:
            check_keys(lasts, LASTS_KEYS, f"{ow} 的 lasts", e)
            check_duration(lasts, f"{ow} 的 lasts", e)
    for k in ("per_slot", "on_expire"):
        if k in o:
            _check_effects(scen, o[k], f"{ow} 的 {k}", e, own=True)
    if "on_expire" in o and "lasts" not in o:
        e.append(f"{ow} 的 on_expire：沒有 lasts（持續時間）就不會到期")


def _check_modes(scen: Scenario, e: list[str]) -> None:
    for mid, m in scen.modes.items():
        where = f"world.json 模式「{m['name']}」"
        check_keys(m, MODE_KEYS, where, e)
        ex = m.get("exit")
        if not (isinstance(ex, dict) and isinstance(ex.get("name"), str) and ex["name"].strip()):
            e.append(f"{where}：exit 必填，至少要有 name（退出行動的名稱，例如「逃跑」「告辭」）；退出一定成功，不會卡住")
        else:
            check_keys(ex, MODE_EXIT_KEYS, f"{where} 的 exit", e)
            _check_effects(scen, ex.get("cost", {}), f"{where} 的 exit.cost", e)
            _check_outcome(scen, ex, f"{where} 的 exit", e)
        if "exit_when" in m:
            _check_expr(m["exit_when"], f"{where} 的 exit_when", e)
        check_duration(m, where, e)


def _check_card(scen: Scenario, cid: str, card: dict, e: list[str]) -> None:
    who = f"人物「{cid}」"
    if not is_id(cid):
        e.append(f"{who}：id 必須是識別字（中英文、數字、底線，不以數字開頭）")
    if cid in ("player", "npc"):
        e.append(f"{who}：player 與 npc 是保留字，不能當人物 id")
    check_keys(card, CARD_KEYS, who, e)
    if not card.get("name"):
        e.append(f"{who}：缺少 name（必填）")
    if "agenda" in card:
        ag = card["agenda"]
        if not isinstance(ag, dict):
            e.append(f"{who}：agenda（動機）必須是 {{\"want\": 想要什麼, \"hide\": 隱瞞什麼, \"next\": 接下來會主動做什麼}}")
        else:
            check_keys(ag, AGENDA_KEYS, f"{who} 的 agenda", e)
            for k in AGENDA_KEYS:
                if k in ag and not isinstance(ag[k], str):
                    e.append(f"{who} 的 agenda：{k} 必須是文字")
    if "age" in card and not (isinstance(card["age"], int) and card["age"] >= 0):
        e.append(f"{who}：age 必須是非負整數（開場年齡）")
    if "minor" in card and not isinstance(card["minor"], bool):
        e.append(f"{who}：minor（配角）必須是 true 或 false")
    if "factions" in card:
        _check_id_list(card["factions"], scen.factions, "陣營", f"{who} 的 factions（第一個是主要陣營）", e)
        if isinstance(card["factions"], list) and (dup := faction_category_clash(scen, card["factions"])):
            e.append(f"{who} 的 factions：同一個類別「{dup}」只能有一個陣營")
    scen.calendar.validate_birthday(card.get("birthday"), who, e)
    sm = card.get("summon")
    if sm is not None and not isinstance(sm, bool):
        if not isinstance(sm, dict) or "when" not in sm:
            e.append(f"{who} 的 summon（安排出場）必須是 true、false 或 {{\"when\": 條件, \"deny_text\": 說明}}")
        else:
            check_keys(sm, SUMMON_KEYS, f"{who} 的 summon", e)
            _check_expr(sm["when"], f"{who} 的 summon.when", e)
            if "deny_text" in sm and not isinstance(sm["deny_text"], str):
                e.append(f"{who} 的 summon.deny_text 必須是文字")
    desc_ids = {f["id"] for f in scen.desc_defs}
    for k in card.get("desc") or {}:
        if k not in desc_ids:
            e.append(f"{who}：描述「{k}」未在 world.json 的 sheet.desc 中定義")
    for slot, loc in (card.get("schedule") or {}).items():
        if loc not in scen.locations and loc != "away":
            e.append(f"{who} 的 schedule[{slot}] 地點「{loc}」不存在")
        if slot != "default" and slot not in scen.time_slots:
            e.append(f"{who} 的 schedule 時段「{slot}」不在 time_slots 中")
    _check_stats(scen, card, who, e)
    if "moves" in card:
        _check_id_list(card["moves"], scen.moves, "招式", f"{who} 的 moves", e)
    if "on_defeat" in card and card["on_defeat"] not in ON_DEFEAT:
        e.append(f"{who}：on_defeat（戰敗時）必須是 die（死亡，預設）、flee（逃走）或 captured（被俘）")
    _check_card_trade(scen, card, who, e)


def _check_card_trade(scen: Scenario, card: dict, who: str, e: list[str]) -> None:
    """人物卡的 inventory（身上的物品）、shop（商店）、on_give（收到東西時）。"""
    cat = {it["id"]: it for it in scen.items}
    if "inventory" in card:
        inv = card["inventory"]
        if not isinstance(inv, dict):
            e.append(f"{who} 的 inventory 必須是 {{物品id: 數量}}")
        else:
            for iid, n in inv.items():
                if iid not in cat:
                    e.append(f"{who} 的 inventory：沒有物品「{iid}」")
                if not (isinstance(n, int) and not isinstance(n, bool) and n >= 0):
                    e.append(f"{who} 的 inventory：「{iid}」的數量必須是非負整數")
    if "shop" in card:
        shop = card["shop"]
        if not isinstance(shop, list):
            e.append(f"{who} 的 shop 必須是陣列：[{{\"item\": 物品, \"price\": 售價, \"stock\": 庫存}}]")
        else:
            if scen.trade["currency"] is None and not scen.__dict__.get("_currency_pruned"):
                e.append(f"{who} 的 shop：world.json 的 trade 沒有指定 currency（貨幣），沒辦法買賣")
            seen = set()
            for i, s in enumerate(shop):
                w = f"{who} 的 shop[{i}]"
                if not isinstance(s, dict):
                    e.append(f"{w} 必須是物件")
                    continue
                check_keys(s, SHOP_KEYS, w, e)
                iid = s.get("item")
                if iid not in cat:
                    e.append(f"{w}：沒有物品「{iid}」")
                    continue
                if iid in seen:
                    e.append(f"{w}：物品「{iid}」重複")
                seen.add(iid)
                if iid == scen.trade["currency"]:
                    e.append(f"{w}：貨幣不能拿來賣")
                p = s.get("price")
                if p is None:
                    if "value" not in cat[iid]:
                        e.append(f"{w}：沒寫 price，物品「{iid}」也沒有 value（基本價格）")
                elif isinstance(p, str):
                    _check_expr(p, f"{w} 的 price", e)
                elif not (isinstance(p, (int, float)) and not isinstance(p, bool) and p >= 0):
                    e.append(f"{w}：price 必須是 0 以上的數字或運算式")
                if "stock" in s and not (isinstance(s["stock"], int) and not isinstance(s["stock"], bool)
                                         and s["stock"] >= 0):
                    e.append(f"{w}：stock（庫存）必須是非負整數；沒寫＝賣不完")
    if "on_give" in card:
        og = card["on_give"]
        if not isinstance(og, list):
            e.append(f"{who} 的 on_give 必須是陣列：[{{\"items\", \"when\", \"effects\", \"fact\"}}]")
        else:
            for i, g in enumerate(og):
                w = f"{who} 的 on_give[{i}]"
                if not isinstance(g, dict):
                    e.append(f"{w} 必須是物件")
                    continue
                check_keys(g, ON_GIVE_KEYS, w, e)
                if "items" in g:
                    _check_id_list(g["items"], cat, "物品", f"{w} 的 items", e)
                if "when" in g:
                    _check_expr(g["when"], f"{w} 的 when", e)
                _check_outcome(scen, g, w, e)


def _check_stats(scen: Scenario, card: dict, who: str, e: list[str]) -> None:
    """人物卡與敵人範本的 status、attrs、skills。"""
    for g, label in (("status", "狀態"), ("attrs", "能力值"), ("skills", "技能")):
        vals = card.get(g) or {}
        if not isinstance(vals, dict):
            e.append(f"{who}：{g} 必須是物件")
            continue
        for sid, v in vals.items():
            sd = scen.stat_def(g, sid)
            if sd is None:
                e.append(f"{who} 的{label}「{sid}」未在 world.json 的 sheet.{g} 中定義"
                         + ("（關係值請寫在劇本的 relations）" if sid in scen.relation_defs else ""))
            elif is_tag(sd):
                if not tag_option(sd, v):
                    e.append(f"{who} 的狀態「{sid}」必須是選項之一")
            elif not isinstance(v, int) or isinstance(v, bool):
                e.append(f"{who} 的{label}「{sid}」必須是整數")


def _check_skill_binding(scen: Scenario, a: dict, where: str, e: list[str]) -> None:
    sk = a.get("skill")
    kinds = targets_of(a)
    if sk is None:
        if "skill" in kinds:
            e.append(f"{where}：target 為 skill（修練）時需要 skill 欄位（可以是 {{}}）")
        return
    if not isinstance(sk, dict):
        e.append(f"{where}：skill 必須是物件 {{\"id\", \"min\", \"bonus\", \"grow\", \"teach\"}}")
        return
    check_keys(sk, ("id", "min", "bonus", "grow", "teach"), f"{where} 的 skill", e)
    if "skill" in kinds:
        if "id" in sk:
            e.append(f"{where}：修練（target: skill）的技能由玩家選，skill 不要寫 id")
    elif sk.get("id") not in scen.skill_defs:
        e.append(f"{where}：skill.id「{sk.get('id')}」未在 world.json 的 sheet.skills 中定義")
    if "min" in sk and not isinstance(sk["min"], int):
        e.append(f"{where}：skill.min 必須是整數")
    for k in ("bonus", "grow"):
        if k in sk:
            _check_expr(sk[k], f"{where} 的 skill.{k}", e)
    if sk.get("teach") and kinds != ["npc"]:
        e.append(f"{where}：請教（skill.teach）的對象必須是人物（target: npc）")


def _check_action(scen: Scenario, a: dict, default_dice: str, e: list[str]) -> None:
    where = f"行動「{a['name']}」"
    check_keys(a, ACTION_KEYS, where, e)
    if "heavy" in a and not isinstance(a["heavy"], bool):
        e.append(f"{where}：heavy（重行動）必須是 true 或 false")
    if "words" in a and not (isinstance(a["words"], list) and all(isinstance(x, str) and x.strip() for x in a["words"])):
        e.append(f"{where}：words（關鍵字）必須是文字清單")
    kinds = targets_of(a)
    if not kinds or any(k not in TARGET_KINDS for k in kinds):
        e.append(f"{where}：target 必須是 {'、'.join(TARGET_KINDS)} 之一（或這些的清單）")
    b = a.get("builtin")
    if b is not None:
        if b not in BUILTINS:
            e.append(f"{where}：builtin 必須是 {'、'.join(BUILTINS)} 之一")
        elif BUILTINS[b] and kinds != [BUILTINS[b]]:
            e.append(f"{where}：內建行動「{b}」的 target 必須是 {BUILTINS[b]}")
    elif "disabled" in a:
        e.append(f"{where}：disabled 只能用來拿掉內建行動（寫同名的行動並設 \"disabled\": true）")
    if "items" in a:
        if "item" not in kinds:
            e.append(f"{where}：items（限定物品）只用於 target 有 item 的行動")
        _check_id_list(a["items"], {it["id"] for it in scen.items}, "物品", f"{where} 的 items", e)
    if "with_item" in a:
        wi = a["with_item"]
        item_ids = {it["id"] for it in scen.items}
        if not (isinstance(wi, dict) and wi):
            e.append(f"{where} 的 with_item：必須是 {{物品: 消耗數量}}（0＝不消耗），例如 {{\"火藥桶\": 1}}")
        else:
            for iid, n in wi.items():
                if iid not in item_ids:
                    e.append(f"{where} 的 with_item：沒有物品「{iid}」")
                elif not (isinstance(n, int) and not isinstance(n, bool) and n >= 0):
                    e.append(f"{where} 的 with_item 的 {iid}：消耗數量必須是 0 以上的整數（0＝不消耗）")
    if "objects" in a:
        if "object" not in kinds:
            e.append(f"{where}：objects（限定環境物）只用於 target 有 object 的行動")
        _check_id_list(a["objects"], scen.objects, "環境物", f"{where} 的 objects", e)
    if "modes" in a:
        _check_id_list(a["modes"], scen.modes, "模式", f"{where} 的 modes", e)
    if "where" in a:
        _check_id_list(a["where"], scen.locations, "地點", f"{where} 的 where", e)
    if "for" in a:
        _check_id_list(a["for"], scen.characters, "出場人物", f"{where} 的 for", e)
    check_duration(a, where, e)
    _check_skill_binding(scen, a, where, e)
    if "requires" in a:
        _check_expr(a["requires"], f"{where} 的 requires", e)
    _check_effects(scen, a.get("cost", {}), f"{where} 的 cost", e)
    check = a.get("check")
    if check:
        if not _check_check(check, default_dice, where, "check", e):
            return
        for oc in OUTCOMES:
            if oc in a:
                check_keys(a[oc], OUTCOME_KEYS, f"{where} 的 {oc}", e)
                _check_outcome(scen, a[oc], f"{where} 的 {oc}", e)
        if ("success" not in a or "failure" not in a) and a.get("builtin") not in ("cover", "retreat", *TRADE_BUILTINS):
            e.append(f"{where}：有 check 時必須同時定義 success 與 failure")   # 掩護、撤退、交易：成敗由程式處理，結果區塊選填
        if "effects" in a or "fact" in a:
            e.append(f"{where}：有 check 時，effects 與 fact 要寫在 success、failure 等結果裡")
    else:
        for oc in OUTCOMES:
            if oc in a:
                e.append(f"{where}：沒有 check 時不會有「{oc}」，effects 與 fact 直接寫在最外層")
        _check_outcome(scen, a, where, e)


def _check_check(check, default_dice: str, where: str, key: str, e: list[str]) -> bool:
    """檢定（行動的 check、招式的 hit）。格式不是物件時回傳 False。"""
    if not isinstance(check, dict):
        e.append(f"{where}：{key} 必須是物件")
        return False
    check_keys(check, CHECK_KEYS, f"{where} 的 {key}", e)
    try:
        parse_dice(check.get("dice", default_dice))
    except ExprError as ex:
        e.append(f"{where}：{ex}")
    for k in ("crit", "fumble"):
        if k in check and not _dice_rule_ok(check[k]):
            e.append(f"{where}：{key}.{k} 必須是 max、min、none 或整數")
    for k in ("bonus", "dc", "adv"):
        _check_expr(check.get(k, 0), f"{where} 的 {key}.{k}", e)
    vs = check.get("vs")
    if vs is not None:
        if not isinstance(vs, dict):
            e.append(f"{where}：{key}.vs（對抗檢定的對方）必須是物件，例如 {{\"bonus\": \"npc.根骨 // 20\"}}")
        else:
            check_keys(vs, CHECK_VS_KEYS, f"{where} 的 {key}.vs", e)
            if "dc" in check:
                e.append(f"{where}：{key} 的 dc 和 vs 只能寫一個（對抗檢定的難度是對方擲出的點數）")
            if "dice" in vs:
                try:
                    parse_dice(vs["dice"])
                except ExprError as ex:
                    e.append(f"{where} 的 {key}.vs：{ex}")
            _check_expr(vs.get("bonus", 0), f"{where} 的 {key}.vs.bonus", e)
            _check_expr(vs.get("adv", 0), f"{where} 的 {key}.vs.adv", e)
    return True


def _check_combat(scen: Scenario, default_dice: str, e: list[str]) -> None:
    """world.json 的 combat、招式與敵人範本。"""
    c = scen.world.get("combat")
    if c is not None:
        where = "world.json 的 combat"
        if not isinstance(c, dict):
            e.append(f"{where}（戰鬥設定）必須是物件")
            return
        check_keys(c, COMBAT_KEYS, where, e)
        if c.get("mode") not in scen.modes:
            e.append(f"{where}：mode（戰鬥用哪個模式）必填，必須是 modes 的其中一個"
                     + (f"（可用：{'、'.join(scen.modes)}）" if scen.modes else "（world.json 還沒有 modes）"))
        hp = scen.status_defs.get(c.get("hp"))
        if hp is None or is_tag(hp):
            e.append(f"{where}：hp（生命值用哪個狀態）必填，必須是數值型的狀態")
        for k in ("initiative", "power"):
            if k in c:
                _check_expr(c[k], f"{where} 的 {k}", e)
        t = c.get("tiers")
        if t is not None and not (isinstance(t, list) and len(t) == 4 and all(
                isinstance(x, (int, float)) and not isinstance(x, bool) and x > 0 for x in t)
                and all(t[i] > t[i + 1] for i in range(3))):
            e.append(f"{where}：tiers（位階差門檻）必須是由大到小的四個正數，依序是碾壓、優勢、均衡、劣勢的下限，"
                     f"例如 {list(DEFAULT_TIERS)}")
        n = c.get("enemy_actions")
        if n is not None and not (isinstance(n, int) and not isinstance(n, bool) and n >= 1):
            e.append(f"{where}：enemy_actions（每回合個別寫出的敵方出手數）必須是 1 以上的整數")
        d = c.get("dying")
        if d is not None:
            sd = scen.status_defs.get(d.get("status")) if isinstance(d, dict) else None
            if not isinstance(d, dict) or sd is None or not is_tag(sd) or not tag_option(sd, d.get("option")):
                e.append(f"{where}：dying（瀕死）必須是 {{\"status\": 標籤型狀態, \"option\": 它的選項}}")
            else:
                check_keys(d, DYING_KEYS, f"{where} 的 dying", e)
    elif scen.moves or scen.enemies:
        e.append("有招式或敵人，但 world.json 沒有 combat（戰鬥設定）")
    for mid, mv in scen.moves.items():
        where = f"招式「{mv['name']}」"
        with _Guard(e, where, ("move", mid), scen):
            check_keys(mv, MOVE_KEYS, where, e)
            if mv.get("target", "foe") not in MOVE_TARGETS:
                e.append(f"{where}：target 必須是 foe（敵方）、ally（己方）或 self（自己）")
            if "hit" in mv:
                _check_check(mv["hit"], default_dice, where, "hit", e)
            if "damage" not in mv and "heal" not in mv:
                e.append(f"{where}：damage（傷害）與 heal（治療）至少要寫一個")
            for k in ("damage", "heal", "when"):
                if k in mv:
                    _check_expr(mv[k], f"{where} 的 {k}", e)
            if "priority" in mv and not (isinstance(mv["priority"], int) and not isinstance(mv["priority"], bool)):
                e.append(f"{where}：priority（自動出招的優先度）必須是整數")
    for eid, en in scen.enemies.items():
        where = f"敵人「{en['name']}」"
        with _Guard(e, where, ("enemy", eid), scen):
            check_keys(en, ENEMY_KEYS, where, e)
            _check_stats(scen, en, where, e)
            if "factions" in en:
                _check_id_list(en["factions"], scen.factions, "陣營", f"{where} 的 factions", e)
            _check_id_list(en.get("moves", []), scen.moves, "招式", f"{where} 的 moves", e)
            if not en.get("moves"):
                e.append(f"{where}：moves 至少要有一個招式（敵人每回合從裡面挑一個出手）")
            for i, lt in enumerate(en.get("loot") or []) if isinstance(en.get("loot", []), list) else [(0, None)]:
                lw = f"{where} 的 loot[{i}]"
                if not isinstance(lt, dict):
                    e.append(f"{lw}：必須是 {{\"item\": 物品, \"count\": 數量, \"chance\": 機率}}")
                    continue
                check_keys(lt, LOOT_KEYS, lw, e)
                if lt.get("item") not in {it["id"] for it in scen.items}:
                    e.append(f"{lw}：沒有物品「{lt.get('item')}」")
                c = lt.get("count", 1)
                if isinstance(c, str):
                    _check_expr(c, f"{lw} 的 count", e)
                elif not (isinstance(c, int) and not isinstance(c, bool) and c >= 1):
                    e.append(f"{lw}：count 必須是 1 以上的整數或運算式（例如 \"1d6\"）")
                ch = lt.get("chance", 1)
                if not (isinstance(ch, (int, float)) and not isinstance(ch, bool) and 0 < ch <= 1):
                    e.append(f"{lw}：chance（機率）必須是大於 0、最多 1 的數字")
            if "flee_at" in en:
                v = en["flee_at"]
                if isinstance(v, str):
                    _check_expr(v, f"{where} 的 flee_at", e)
                elif not (isinstance(v, int) and not isinstance(v, bool)):
                    e.append(f"{where}：flee_at（生命小於等於多少時逃走）必須是整數或運算式")


def _check_inherit(scen: Scenario, m: dict, e: list[str]) -> None:
    cont = m.get("continues")
    if cont is None:
        if "inherit" in m:
            e.append("劇本的 inherit：要先寫 continues（接續哪些劇本）")
        return
    others = {sid for sid, _ in scenario_files(scen.root)}
    me = scen.id.partition(".")[2]
    if not (isinstance(cont, list) and cont and all(isinstance(x, str) for x in cont)):
        e.append("劇本的 continues 必須是劇本 ID 的清單，例如 [\"屠龍遠征\"]（同一個世界裡的劇本）")
    else:
        for sid in cont:
            if sid == me or sid not in others:
                e.append(f"劇本的 continues：同一個世界裡沒有劇本「{sid}」" + ("（不能接續自己）" if sid == me else ""))
    inh = m.get("inherit", {})
    if not isinstance(inh, dict):
        e.append("劇本的 inherit 必須是物件")
        return
    check_keys(inh, INHERIT_KEYS, "劇本的 inherit", e)
    pools = {"attrs": scen.attr_defs, "skills": scen.skill_defs, "status": scen.status_defs,
             "items": {it["id"] for it in scen.items}, "rel": scen.characters, "party": scen.characters}
    labels = {"attrs": "能力值", "skills": "技能", "status": "狀態", "items": "物品", "rel": "出場人物", "party": "出場人物"}
    for k, pool in pools.items():
        if k in inh and inh[k] is not True:
            _check_id_list(inh[k], pool, labels[k], f"劇本的 inherit.{k}（true＝全部，或寫清單）", e)
    if "flags" in inh and not (isinstance(inh["flags"], list) and all(isinstance(x, str) and x for x in inh["flags"])):
        e.append("劇本的 inherit.flags 必須是旗標名稱開頭的清單，例如 [\"傳承_\"]")


class _Guard:
    """驗證時遇到型別不對的內容（例如該寫物件卻寫成數字）不讓整個驗證當掉：
    記一筆錯誤，跳過這一段剩下的檢查，其他段照常檢查。
    給了 owner（例如 ("action", id)）與 scen 時，這一段新增的錯誤都記成屬於這個項目（內層的 _Guard 優先），
    遊玩模式（strict=False）會停用這個項目而不是拒絕載入整個劇本。"""

    def __init__(self, e: list[str], where: str, owner: tuple | None = None, scen: "Scenario | None" = None):
        self.e, self.where, self.owner, self.scen = e, where, owner, scen

    def __enter__(self):
        self.start = len(self.e)
        return self

    def __exit__(self, kind, ex, tb):
        handled = False
        if kind is not None and issubclass(kind, (TypeError, AttributeError, KeyError, IndexError, ValueError)):
            self.e.append(f"{self.where}：格式不正確，有欄位的型別不對（例如該寫物件、陣列的地方寫成了文字或數字）"
                          f"，這一段沒辦法完整檢查（{kind.__name__}：{ex}）")
            handled = True
        if self.owner is not None and self.scen is not None:
            for i in range(self.start, len(self.e)):
                self.scen._owners.setdefault(i, self.owner)
        return handled


def _label(obj, key: str = "name", default: str = "？") -> str:
    return str(obj.get(key, default)) if isinstance(obj, dict) else default


def _check_playable(scen: Scenario, p: dict, e: list[str]) -> None:
    check_keys(p, PLAYABLE_KEYS, f"劇本的 playable「{p.get('id')}」", e)
    if p.get("id") not in scen.characters:
        e.append(f"劇本的 playable：「{p.get('id')}」不是出場人物")
    elif scen.characters[p["id"]].get("minor"):
        e.append(f"劇本的 playable：「{p['id']}」是配角，不能當主角")
    for key in ("location", "home"):
        if p.get(key) and p[key] not in scen.locations:
            e.append(f"劇本的 playable「{p.get('id')}」的 {key}「{p[key]}」不是地點")


def _check_relation(scen: Scenario, i: int, rel, e: list[str]) -> None:
    where = f"relations 第 {i + 1} 筆"
    if not isinstance(rel, dict):
        e.append(f"{where}：必須是物件")
        return
    check_keys(rel, RELATION_KEYS, where, e)
    for end in ("from", "to"):
        v = rel.get(end)
        if v not in scen.characters and v not in ("*", "$player"):
            e.append(f"{where}：{end}「{v}」不是出場人物（也可用 * 或 $player）")
    tags = rel.get("tags", [])
    if not (isinstance(tags, list) and all(isinstance(x, str) for x in tags)):
        e.append(f"{where}：tags 必須是字串陣列")
    if rel.get("from") == rel.get("to") and rel.get("from") != "*":
        e.append(f"{where}：from 與 to 不能是同一人")
    for sid in rel.get("stats", {}):
        if sid not in scen.relation_defs:
            e.append(f"{where}：「{sid}」未在 world.json 的 sheet.relation 中定義")


def _check_event(scen: Scenario, ev: dict, e: list[str]) -> None:
    where = f"事件「{ev['name']}」"
    check_keys(ev, EVENT_KEYS, where, e)
    if "when" not in ev:
        e.append(f"{where}：when（觸發條件）必填")
        return
    _check_expr(ev["when"], f"{where} 的 when", e)
    _check_outcome(scen, ev, where, e)
    if "hint" in ev and not isinstance(ev["hint"], str):
        e.append(f"{where}：hint 必須是字串")
    if ev.get("check_on", "turn") not in EVENT_TIMINGS:
        e.append(f"{where}：check_on 必須是 turn（每回合）、day（跨日）、enter（進入地點）或 slot（經過時段交界）")
    if "at" in ev:
        _check_id_list(ev["at"], scen.locations, "地點", f"{where} 的 at", e)
    if "npc" in ev and ev["npc"] not in scen.characters:
        e.append(f"{where}：npc「{ev['npc']}」不是出場人物")
    if "chance" in ev:
        _check_expr(ev["chance"], f"{where} 的 chance", e)
    if "weight" in ev:
        wt = ev["weight"]
        if not (isinstance(wt, (int, float)) and not isinstance(wt, bool) and wt > 0):
            e.append(f"{where}：weight（導演事件的權重）必須是大於 0 的數字")
        for k in ("chance", "kind", "check_on"):
            if k in ev:
                e.append(f"{where}：導演事件（有 weight）由敘事導演安排，不能寫 {k}")
    if ev.get("kind", "random" if "chance" in ev else "forced") not in ("forced", "random"):
        e.append(f"{where}：kind 必須是 forced 或 random")
    elif ev.get("kind") == "random" and "chance" not in ev:
        e.append(f"{where}：隨機事件（kind: random）需要 chance（觸發機率 %）")
    if not (isinstance(ev.get("cooldown", 0), int) and ev.get("cooldown", 0) >= 0):
        e.append(f"{where}：cooldown 必須是非負整數（天數）")
    if "interrupt" in ev and not isinstance(ev["interrupt"], bool):
        e.append(f"{where}：interrupt（打斷長時間的行動）必須是 true 或 false")
    if ev.get("cooldown") and ev.get("once", True):
        e.append(f"{where}：cooldown 只對可重複的事件有意義，請加上 \"once\": false")


def _check_ending(scen: Scenario, end: dict, e: list[str]) -> None:
    where = f"結局「{end['name']}」"
    check_keys(end, ENDING_KEYS, where, e)
    if "when" not in end:
        e.append(f"{where}：when（達成條件）必填")
        return
    _check_expr(end["when"], f"{where} 的 when", e)
    _check_template(end.get("text", ""), where, e)
    if end.get("kind", "normal") not in ("good", "bad", "normal"):
        e.append(f"{where}：kind 必須是 good、bad 或 normal")
    if "for" in end:
        _check_id_list(end["for"], scen.characters, "出場人物", f"{where} 的 for", e)


def _check_keyword(scen: Scenario, entry: dict, e: list[str]) -> None:
    secret = entry.get("type") == "secret"
    where = f"{'秘密' if secret else '關鍵字'}「{entry['name']}」"
    check_keys(entry, KEYWORD_KEYS, where, e)
    if not entry.get("content"):
        e.append(f"{where}：content（內容）必填")
    keys = entry.get("keys", [])
    if not isinstance(keys, list):
        e.append(f"{where}：keys 必須是字串陣列")
    if entry.get("type", "keyword") not in ("keyword", "secret"):
        e.append(f"{where}：type 必須是 keyword 或 secret（秘密）")
    if not keys and "when" not in entry and not entry.get("always") and not secret:
        e.append(f"{where}：需要 keys、when 或 always 其中之一，否則永遠不會觸發")
    if "when" in entry:
        _check_expr(entry["when"], f"{where} 的 when", e)
    if "exclude" in entry and not (isinstance(entry["exclude"], list) and all(isinstance(x, str) for x in entry["exclude"])):
        e.append(f"{where}：exclude 必須是字串陣列")
    if entry.get("scan", "all") not in ("all", "input"):
        e.append(f"{where}：scan 必須是 all 或 input")
    if "about" in entry and entry["about"] not in scen.characters:
        e.append(f"{where}：about「{entry['about']}」不是出場人物")
    if secret:
        rv = entry.get("reveal")
        if not isinstance(rv, dict) or not (rv.get("keys") or "when" in rv):
            e.append(f"{where}：秘密需要 reveal，並寫 keys（玩家輸入的關鍵字）或 when（解鎖條件）")
        else:
            check_keys(rv, ("keys", "when", "exclude"), f"{where} 的 reveal", e)
            if "when" in rv:
                _check_expr(rv["when"], f"{where} 的 reveal.when", e)
            for k in ("keys", "exclude"):
                if k in rv and not (isinstance(rv[k], list) and all(isinstance(x, str) for x in rv[k])):
                    e.append(f"{where}：reveal.{k} 必須是字串陣列")
        _check_template(entry.get("reveal_text", ""), where, e)
    elif "reveal" in entry or "reveal_text" in entry:
        e.append(f"{where}：reveal／reveal_text 只用於秘密，請加上 \"type\": \"secret\"")


# === 提醒（不影響遊玩，但可能是創作者沒注意到的問題）===

def scenario_warnings(scen: Scenario) -> list[str]:
    """劇本能載入，但可能不是創作者想要的：走不到的地點、下一章會無聲消失的同行者、取代了世界同名項目的劇本專屬項目。"""
    import game_geo as geo
    out: list[str] = [f"劇本專屬的{o}和世界的同名，會取代世界的那一個（刻意的話可以不理會，否則請改名）"
                      for o in scen.overrides]
    if geo.has_map(scen):
        starts = {scen.meta["start"]["location"], *(p.get("location") for p in scen.playable if p.get("location"))}
        table = geo.edges(scen)
        seen, todo = set(), [s for s in starts if s in table]
        while todo:
            lid = todo.pop()
            if lid not in seen:
                seen.add(lid)
                todo += [t for t in table.get(lid, {}) if t in table]
        for lid, loc in scen.locations.items():
            if lid not in seen:
                out.append(f"地點「{loc.get('name', lid)}」從開場地點走不到（沒有出口通往它；"
                           "除非有事件或行動把人送過去，否則玩家到不了）")
    inherit = scen.meta.get("inherit") or {}
    if isinstance(inherit, dict) and "party" in inherit:
        data_dir = scen.root.parent.parent
        for prev_id in scen.meta.get("continues") or []:
            try:
                prev = load_scenario(data_dir, f"{scen.world_id}.{prev_id}")
            except (ValueError, FileNotFoundError):
                continue
            gone = [c.get("name", cid) for cid, c in prev.characters.items()
                    if cid not in scen.characters and not c.get("minor")
                    and cid not in {p["id"] for p in prev.playable}]
            if gone:
                out.append(f"上一章「{prev.name}」的 {'、'.join(gone)} 沒有在這一章出場："
                           "如果他們在上一章成了同行者，進入這一章時會直接消失（要帶過來請加進 cast）")
    return out


def _validate(scen: Scenario, raw_scenario: dict) -> None:
    """檢查整個劇本。每一段（每個人物、行動、事件……）各自檢查，前面有錯也照樣檢查後面，錯誤一次列完；
    只有缺少開場地點、地點、人物這種後面都沒辦法檢查的情況才提早結束。"""
    e = scen.errors
    m = scen.meta
    with _Guard(e, "world.json"):
        _check_world(scen, e)
    check_keys(raw_scenario, SCENARIO_KEYS, "劇本", e)
    _check_narration(raw_scenario, "劇本", e)
    if "skeleton" in raw_scenario:
        check_skeleton(raw_scenario["skeleton"], "劇本的 skeleton", e)
    fatal = False   # 缺了這些，後面的檢查都沒有意義
    for key, label in (("name", "劇本名稱"), ("opening", "開場白")):
        if not (isinstance(m.get(key), str) and m[key].strip()):
            e.append(f"劇本缺少「{key}」（{label}，必填）")
    if not isinstance(m.get("start"), dict) or "location" not in m["start"]:
        e.append("劇本缺少 start.location（開場地點，必填）")
        fatal = True
    if not scen.locations:
        e.append("世界沒有任何地點（loc_<id>.json）")
        fatal = True
    if not scen.characters:
        e.append("劇本沒有任何出場人物")
        fatal = True
    if fatal:
        return

    with _Guard(e, "劇本的 start"):
        start = m["start"]
        check_keys(start, START_KEYS, "劇本的 start", e)
        if start.get("location") not in scen.locations:
            e.append(f"劇本的 start.location「{start.get('location')}」不是地點")
        if not (isinstance(start.get("slot", 0), int) and 0 <= start.get("slot", 0) < len(scen.time_slots)):
            e.append("劇本的 start.slot 超出 time_slots 範圍")
        scen.calendar.validate(scen.world.get("calendar"), start, e)
        if "party" in start:
            _check_id_list(start["party"], scen.characters, "出場人物", "劇本的 start.party（開局即同行的人物）", e)
    for where, check in (("world.json 的 sheet", _check_sheet), ("world.json 的 modes", _check_modes),
                         ("劇本的 inherit", lambda sc, er: _check_inherit(sc, m, er))):
        with _Guard(e, where):
            check(scen, e)

    for cid, card in scen.characters.items():
        with _Guard(e, f"人物「{cid}」", ("character", cid), scen):
            _check_card(scen, cid, card, e)

    with _Guard(e, "劇本的 playable"):
        if not scen.playable:
            e.append("劇本沒有可以當主角的人物：請在 playable 列出主角，或讓至少一位出場人物不是配角")
        for p in scen.playable:
            with _Guard(e, f"劇本的 playable「{_label(p, 'id')}」"):
                _check_playable(scen, p, e)

    if not isinstance(scen.relations, list):
        e.append("relations 必須是陣列")
    else:
        for i, rel in enumerate(scen.relations):
            with _Guard(e, f"relations 第 {i + 1} 筆", ("relation", i), scen):
                _check_relation(scen, i, rel, e)

    default_dice = "2d6"
    with _Guard(e, "dice（擲骰規則）"):
        for src, rules in (("world.json", scen.world.get("dice")), ("劇本", m.get("dice"))):
            if rules is not None:
                _check_dice_rules(rules, src, e)
        default_dice = {**scen.world.get("dice", {}), **m.get("dice", {})}.get("default", "2d6") if isinstance(
            scen.world.get("dice", {}), dict) and isinstance(m.get("dice", {}), dict) else "2d6"

    seen = set()
    for a in scen.actions:
        with _Guard(e, f"行動「{_label(a, 'id')}」", None if a.get("builtin") == "other" else ("action", a["id"]), scen):
            if a["id"] in seen:
                e.append(f"行動 id 重複：{a['id']}")
            seen.add(a["id"])
            _check_action(scen, a, default_dice, e)
    if not scen.builtin("other"):
        e.append("內建行動「其他」（builtin: other）不能拿掉：玩家自由輸入的內容都靠它")
    with _Guard(e, "戰鬥"):
        _check_combat(scen, default_dice, e)

    for ev in scen.events:
        with _Guard(e, f"事件「{_label(ev)}」", ("event", ev["id"]), scen):
            _check_event(scen, ev, e)

    endings = m.get("endings", [])
    if not isinstance(endings, list):
        e.append("劇本的 endings 必須是陣列")
        endings = []
    for end in endings:
        with _Guard(e, f"結局「{_label(end)}」", ("ending", _label(end, "id")), scen):
            _check_ending(scen, end, e)

    for entry in scen.keywords:
        with _Guard(e, f"關鍵字「{_label(entry)}」", ("keyword", entry["id"]), scen):
            _check_keyword(scen, entry, e)

    import game_geo as geo   # 這兩個模組依賴本模組，於此延後 import
    import game_items as items
    with _Guard(e, "地點"):
        geo.validate(scen, e)
    with _Guard(e, "物品"):
        items.validate(scen, e)
    import game_quests as quests
    with _Guard(e, "任務"):
        quests.validate(scen, e)
