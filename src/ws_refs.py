"""世界內的引用：找出哪裡用到某個 id，改 ID、刪除時一併移除或改指向其他對象。

只認「完整的名稱」，不做字串取代：
- JSON 值整個等於 id（例如 "npc": "巴林"、清單裡的 "巴林"）
- JSON 物件的鍵等於 id（例如背包 {"金幣": 3}、關係表）
- 運算式（整段或 {…} 樣板）用 Python 語法分析：屬性名稱（npcs.巴林.信任、inv.金幣）與字串常數（npc.id == '巴林'）
敘述文字（"巴林揮動戰鎚…"）不會改，只算在 text 裡給畫面提醒。
"""
import ast
from pathlib import Path

from game_expr import _TEMPLATE_RE
from game_scenario import classify_file, file_name
import ws_workshop as ws

# 改 ID 支援的種類（0.13.1 起所有用 ID 引用的清單）；刪除時處理引用只支援 REMOVE_KINDS
KINDS = ("character", "location", "item", "quest", "move", "enemy", "action", "event", "keyword",
         "faction", "mode", "attr", "skill", "status", "relation", "ending")
REMOVE_KINDS = ("character", "location", "item")
KIND_LABEL = {"character": "人物", "location": "地點", "item": "物品", "quest": "任務", "move": "招式", "enemy": "敵人",
              "action": "行動", "event": "事件", "keyword": "關鍵字", "faction": "陣營", "mode": "模式",
              "attr": "能力值", "skill": "技能", "status": "狀態", "relation": "關係值", "ending": "結局"}
# 清單裡的項目本身（沒有自己的檔案）：放在哪個清單檔，或 world.json／劇本檔的哪一段
LIST_FILES = {"item": "items", "quest": "quests", "move": "moves", "enemy": "enemies", "action": "actions",
              "event": "events", "keyword": "keywords"}
WORLD_PATHS = {"faction": ("factions",), "mode": ("modes",), "attr": ("sheet", "attrs"), "skill": ("sheet", "skills"),
               "status": ("sheet", "status"), "relation": ("sheet", "relation")}
SCENARIO_PATHS = {"ending": ("endings",)}


# === 引用指向哪一種對象（0.12.0） ===
# 同一個 ID 可以同時是人物、地點與物品（例如人物「白鴉」和物品「白鴉」）。依欄位推斷引用指向的種類，
# 改 ID、刪除時只動同種類的引用；推不出種類的照舊處理，但標成「需要確認」（unsure）讓創作者自己看。

LOC_KEYS = ("where", "default", "location", "home", "at", "board")   # board：任務的布告欄（地點，或環境物）
CHR_KEYS = ("from", "npc", "giver", "cast", "party", "about", "protagonist", "character", "with", "for")
ITEM_KEYS = ("item", "items", "currency", "inventory", "shop", "with_item", "drops", "inv")
# 0.13.1：其他種類的欄位（值整個等於 ID）
OTHER_KEYS = {"enemy": "enemy", "enter": "mode", "modes": "mode", "mode": "mode", "factions": "faction",
              "moves": "move", "move": "move", "hp": "status"}
KEY_PARENTS = {**{k: "item" for k in ("with_item", "inventory", "items", "inv", "shop", "drops")},
               **{k: "character" for k in ("rel", "relations", "npcs")},
               "stances": "faction", "spawn": "enemy", "attrs": "attr", "skills": "skill", "status": "status",
               "stats": "relation", "steal_penalty": "relation"}
# 運算式：npcs.X／rel.X → 人物、inv.X → 物品、quests.X → 任務、status.X → 狀態、skills.X → 技能、player.X／self.X → 能力值；
# 比較的另一邊是 location／here.id → 地點、npc.id → 人物、with_item → 物品、mode → 模式、….factions → 陣營
ATTR_BASES = {"npcs": "character", "rel": "character", "relations": "character", "inv": "item", "quests": "quest",
              "status": "status", "skills": "skill", "player": "attr", "self": "attr", "npc": "attr", "foe": "attr"}
CMP_NAMES = {"location": "location", "with_item": "item", "party": "character", "inv": "item", "mode": "mode"}
CMP_ATTRS = {("here", "id"): "location", ("npc", "id"): "character", ("npc", "location"): "location"}
CMP_ATTR_NAMES = {"factions": "faction", "moves": "move"}


def _ok(kind, got) -> bool:
    """kind 是要找的種類（None：不分種類）；got 是推斷出的種類（None：推不出來；tuple：其中之一）。"""
    return kind is None or got is None or got == kind or (isinstance(got, tuple) and kind in got)


def _str_keys(path) -> list:
    return [x for x in path if isinstance(x, str)]


def _value_kind(path: list, fkind) -> str | None:
    """JSON 值整個等於 ID 時，依所在欄位推斷種類。fkind 是檔案的種類（classify_file）。"""
    keys = _str_keys(path)
    key = keys[-1] if keys else None
    if "schedule" in keys:
        return "location"
    if key == "to":
        return "location" if "exits" in keys else "character"
    if key == "id":
        own = _own_kind(path, fkind)
        if own:
            return own
        if "playable" in keys or "party" in keys:
            return "character"
        return None
    if key == "status" and len(keys) >= 2 and keys[-2] == "dying":
        return "status"
    if key in OTHER_KEYS:
        return OTHER_KEYS[key]
    if key in LOC_KEYS:
        return "location"
    if key in CHR_KEYS:
        return "character"
    if key in ITEM_KEYS:
        return "item"
    return None


def _own_kind(path: list, fkind) -> str | None:
    """path 是清單項目自己的 id 欄位時（items.json 的 [3] › id、world.json 的 factions › [1] › id），回傳那個種類。"""
    if len(path) < 2 or not isinstance(path[-2], int):
        return None
    head = tuple(path[:-2])
    if head == () and fkind:
        return next((k for k, f in LIST_FILES.items() if f == fkind), None)
    if fkind == "world":
        return next((k for k, wp in WORLD_PATHS.items() if wp == head), None)
    if fkind == "scenario":
        return next((k for k, sp in SCENARIO_PATHS.items() if sp == head), None)
    return None


def _key_kind(path: list) -> str | None:
    """JSON 物件的鍵等於 ID 時（背包、關係表），依上一層的欄位推斷種類。"""
    keys = _str_keys(path)
    return KEY_PARENTS.get(keys[-1]) if keys else None


def _node_name(n):
    if isinstance(n, ast.Name):
        return n.id
    if isinstance(n, ast.Attribute):
        return n.attr
    return None


def _chain(node) -> list[str] | None:
    """a.b.c 的名稱串（["a", "b", "c"]）；中間有呼叫、索引時回傳 None。"""
    out = []
    while isinstance(node, ast.Attribute):
        out.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name):
        return None
    return [node.id, *reversed(out)]


PERSON_ROOTS = ("player", "self", "npc", "foe")
SUB_FIELDS = {"status": "status", "skills": "skill", "inv": "item"}


def _attr_kind(node) -> str | None:
    """屬性名稱指向的種類，看整串名稱：rel.<人物>.<人物>.<關係值>、npcs.<人物>.status.<狀態>、player.<能力值>……
    （0.13.1）；看不出來時退回只看上一層（ATTR_BASES）。"""
    c = _chain(node)
    if c:
        n, root = len(c), c[0]
        if root in ("rel", "relations"):
            return "relation" if n == 4 else "character"
        if root == "npcs" and n >= 2:
            if n == 2:
                return "character"
            if n == 3:
                return ("attr", "relation")   # npcs.<人物>.<關係值> 是那個人對主角的關係
            if n == 4 and c[2] in SUB_FIELDS:
                return SUB_FIELDS[c[2]]
        if root in PERSON_ROOTS:
            if n == 2:
                return "attr" if root == "player" else ("attr", "relation")   # npc.信任：對方對主角的關係
            if n == 3 and c[1] in SUB_FIELDS:
                return SUB_FIELDS[c[1]]
        if root in ("inv", "quests") and n == 2:
            return ATTR_BASES[root]
    return ATTR_BASES.get(_node_name(node.value))


def _cmp_kind(n) -> str | None:
    if isinstance(n, ast.Name):
        return CMP_NAMES.get(n.id)
    if isinstance(n, ast.Attribute):
        if isinstance(n.value, ast.Name) and (n.value.id, n.attr) in CMP_ATTRS:
            return CMP_ATTRS[(n.value.id, n.attr)]
        return CMP_ATTR_NAMES.get(n.attr)
    return None


# === 運算式裡的完整名稱 ===

def _spans(src: str, eid: str) -> list[tuple[int, int, str | None]]:
    """src 能當運算式解析時，回傳 [(開始, 結束, 推斷的種類)]（字元位置）；不能解析或沒有時回傳 []。"""
    if eid not in src:
        return []
    try:
        tree = ast.parse(src.strip(), mode="eval")
    except (SyntaxError, ValueError):
        return []
    lead = len(src) - len(src.lstrip())
    lines = src.strip().split("\n")
    starts, pos = [], lead
    for ln in lines:
        starts.append(pos)
        pos += len(ln) + 1

    def char_at(lineno: int, col_bytes: int) -> int:   # ast 的欄位是 UTF-8 位元組位置
        line = lines[lineno - 1]
        return starts[lineno - 1] + len(line.encode("utf-8")[:col_bytes].decode("utf-8", "ignore"))

    parent = {c: n for n in ast.walk(tree) for c in ast.iter_child_nodes(n)}
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr == eid:
            end = char_at(node.end_lineno, node.end_col_offset)
            out.append((end - len(eid), end, _attr_kind(node)))
        elif isinstance(node, ast.Constant) and node.value == eid:
            a, b = char_at(node.lineno, node.col_offset), char_at(node.end_lineno, node.end_col_offset)
            body = src[a:b]
            if len(body) == len(eid) + 2 and body[0] in "'\"" and body[-1] == body[0]:   # 只改沒有跳脫字元的單純字串
                got, up = None, parent.get(node)
                if isinstance(up, ast.Compare):
                    got = next((k for o in [up.left, *up.comparators] if o is not node and (k := _cmp_kind(o))), None)
                elif isinstance(up, ast.Subscript) and up.slice is node:
                    got = ATTR_BASES.get(_node_name(up.value))
                out.append((a + 1, b - 1, got))
    return sorted(out)


def _expr_spans(text: str, eid: str, kind=None) -> list[tuple[int, int, str | None]]:
    """整段或 {…} 樣板裡的完整名稱位置（只留和 kind 相符或推不出種類的）。"""
    found = _spans(text, eid)
    if not found:
        for m in _TEMPLATE_RE.finditer(text):
            found += [(m.start(1) + a, m.start(1) + b, k) for a, b, k in _spans(m.group(1), eid)]
    return [x for x in found if _ok(kind, x[2])]


def _unsure(kind, gots) -> bool:
    return kind is not None and all(g is None for g in gots)


def _replace_spans(text: str, spans, new: str) -> str:
    for a, b, *_ in sorted(spans, reverse=True):
        text = text[:a] + new + text[b:]
    return text


def _new_ok_in_expr(new: str) -> bool:
    """新名稱能當屬性名稱寫在運算式裡（npcs.<名稱>）。"""
    return new.isidentifier()


# === 走訪 JSON ===

def _path_text(path: list) -> str:
    return " › ".join(f"[{p + 1}]" if isinstance(p, int) else str(p) for p in path) or "（整個檔案）"


# 顯示用的名稱，不是引用：改 ID、改指向時不動（人物的 name 剛好等於 ID 時，改 ID 不會連顯示名稱一起改）
LABEL_KEYS = ("name",)
# 刪除時「一併移除引用」不能拿掉的欄位：拿掉了劇本就不能開始，留給創作者另外選（驗證會標出來）
REQUIRED_KEYS = ("protagonist", "location")
# 清單裡的一列「指的就是它」的欄位：出口的 to、商店與掉落的 item、階段的 npc／enemy、可選主角的 id……
# 這些欄位指向被刪的對象時整列拿掉；同一列的其他欄位（例如可選主角的 location）只拿掉欄位或留給創作者
ROW_KEYS = ("id", "to", "item", "npc", "enemy", "target", "character")


def _is_row(path: list) -> bool:
    """path 指到的欄位是「清單裡的一列」的主要欄位（見 ROW_KEYS）：一併移除引用時整列拿掉。
    檔案最上層清單的項目（items.json 的一個物品、quests.json 的一個任務）不算，只拿掉那個欄位。"""
    return len(path) >= 3 and isinstance(path[-2], int) and path[-1] in ROW_KEYS


def _prefixed(obj, eid: str, key) -> bool:
    """陣營效果的值 "+王國"／"-王國"（鍵是 npc.factions 這類）。"""
    return (isinstance(obj, str) and obj[:1] in "+-" and obj[1:].strip() == eid
            and isinstance(key, str) and key.split(".")[-1] == "factions")


def _key_hit(k: str, eid: str, path: list, kind):
    """鍵 k 是不是要找的引用：回傳推斷的種類清單（空清單：不是）。"""
    if k == eid:
        got = _key_kind(path)
        return [got] if _ok(kind, got) else []
    return [x[2] for x in _expr_spans(k, eid, kind)]   # 效果欄位（"inv.金幣": -5）


def _walk(obj, eid: str, path: list, hits: list, kind=None, fkind=None):
    if isinstance(obj, dict):
        for k, v in obj.items():
            gots = _key_hit(k, eid, path, kind)
            if gots:
                hits.append({"where": _path_text(path + [k]), "how": "key", "unsure": _unsure(kind, gots)})
            _walk(v, eid, path + [k], hits, kind, fkind)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            _walk(v, eid, path + [i], hits, kind, fkind)
    elif isinstance(obj, str):
        key = path[-1] if path and isinstance(path[-1], str) else None
        if obj == eid:
            if key in LABEL_KEYS:
                hits.append({"where": _path_text(path), "how": "text"})
            else:
                got = _value_kind(path, fkind)
                if _ok(kind, got):
                    hits.append({"where": _path_text(path), "how": "value", "key": key, "row": _is_row(path),
                                 "unsure": _unsure(kind, [got])})
        elif _prefixed(obj, eid, key) and _ok(kind, "faction"):
            hits.append({"where": _path_text(path), "how": "value", "key": key, "row": False, "unsure": False})
        elif spans := _expr_spans(obj, eid, kind):
            hits.append({"where": _path_text(path), "how": "expr", "text": obj,
                         "unsure": _unsure(kind, [x[2] for x in spans])})
        elif eid in obj and not _spans(obj, eid):
            hits.append({"where": _path_text(path), "how": "text"})


def _rewrite(obj, eid: str, new: str, kind=None, fkind=None, path=()):
    """把完整名稱換成 new（鍵、值、運算式）；敘述文字與別種對象的引用不動。"""
    path = list(path)
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if k == eid:
                nk = new if _ok(kind, _key_kind(path)) else k
            else:
                nk = _replace_spans(k, _expr_spans(k, eid, kind), new)
            if nk in out:   # 改指向的對象已經有自己的鍵（例如背包兩種物品合併）：數字相加，其他保留對象原本的
                if isinstance(out[nk], int) and isinstance(v, int) and not isinstance(v, (bool,)) \
                        and not isinstance(out[nk], bool):
                    out[nk] += v
                elif nk == k:   # 對象自己的鍵排在後面：以它為準
                    out[nk] = _rewrite(v, eid, new, kind, fkind, path + [k])
                continue
            out[nk] = v if k in LABEL_KEYS and isinstance(v, str) else _rewrite(v, eid, new, kind, fkind, path + [k])
        return out
    if isinstance(obj, list):
        return [_rewrite(v, eid, new, kind, fkind, path + [i]) for i, v in enumerate(obj)]
    if isinstance(obj, str):
        if obj == eid:
            return new if _ok(kind, _value_kind(path, fkind)) else obj
        if _prefixed(obj, eid, path[-1] if path else None) and _ok(kind, "faction"):
            return obj[0] + new
        spans = _expr_spans(obj, eid, kind)
        return _replace_spans(obj, spans, new) if spans else obj
    return obj


_DROP = object()


def _strip(obj, eid: str, row: bool = False, kind=None, fkind=None, path=()):
    """一併移除引用：鍵等於 id 的項目拿掉；清單裡等於 id 的字串拿掉；
    清單裡的一列（出口、商店的一列、任務階段，見 _is_row）有欄位值等於 id 時整列拿掉；
    其他物件（含檔案最上層清單的項目，例如任務本身）只拿掉那個欄位，但必填欄位（REQUIRED_KEYS）與顯示名稱不動。
    運算式不改（回報給畫面，需要手動處理）。別種對象的引用不動。"""
    path = list(path)

    def ref(k, v):
        return isinstance(v, str) and v == eid and k not in LABEL_KEYS and _ok(kind, _value_kind(path + [k], fkind))

    if isinstance(obj, dict):
        if row and any(ref(k, v) and k in ROW_KEYS for k, v in obj.items()):
            return _DROP
        return {k: _strip(v, eid, False, kind, fkind, path + [k]) for k, v in obj.items()
                if not _key_hit(k, eid, path, kind) and not (ref(k, v) and k not in REQUIRED_KEYS)}
    if isinstance(obj, list):
        out = [_strip(v, eid, True, kind, fkind, path + [i]) for i, v in enumerate(obj)
               if not (isinstance(v, str) and v == eid and _ok(kind, _value_kind(path + [i], fkind)))]
        return [v for v in out if v is not _DROP]
    return obj


# === 對外 ===

def _scan_files(wd: Path) -> list[Path]:
    return [p for p in ws._world_files(wd) if p.suffix == ".json"]


def _fkind(name: str):
    return (classify_file(name) or {}).get("kind")


def find(data_dir: Path, world: str, eid: str, skip: tuple = (), kind: str | None = None) -> list[dict]:
    """世界裡用到 eid 的地方：[{file, where, how(key/value/expr/text), text?, unsure?}]。skip 是不看的檔名。
    kind（0.12.0）：只找指向這種對象的引用；推不出種類的也列出，標 unsure。None 時不分種類。"""
    wd = ws.world_dir(data_dir, world)
    out = []
    for p in _scan_files(wd):
        if p.name in skip:
            continue
        data = ws._read_quiet(p)
        if data is None:
            continue
        hits = []
        _walk(data, eid, [], hits, kind, _fkind(p.name))
        out += [{"file": p.name, **h} for h in hits]
    return out


def _own_files(wd: Path, kind: str, eid: str) -> list[Path]:
    """這個對象自己的檔案（世界的與各劇本的）。只有人物、地點有自己的檔案。"""
    if kind == "character":
        return [p for p in [wd / file_name("character", None, eid)] if p.is_file()] + sorted(wd.glob(f"scn_*__chr_{eid}.json"))
    if kind == "location":
        return [p for p in [wd / file_name("location", None, eid)] if p.is_file()] + sorted(wd.glob(f"scn_*__loc_{eid}.json"))
    return []


def _entry_id(x) -> str | None:
    return str(x.get("id") or x.get("name")) if isinstance(x, dict) else None


def _containers(wd: Path, kind: str) -> list[tuple[Path, tuple]]:
    """清單項目所在的位置：[(檔案, 檔案裡清單的路徑)]。"""
    if kind in LIST_FILES:
        f = LIST_FILES[kind]
        return [(p, ()) for p in [wd / f"{f}.json", *sorted(wd.glob(f"scn_*__{f}.json"))] if p.is_file()]
    if kind in WORLD_PATHS:
        return [(wd / "world.json", WORLD_PATHS[kind])]
    if kind in SCENARIO_PATHS:
        return [(p, SCENARIO_PATHS[kind]) for p in sorted(wd.glob("scn_*.json")) if _fkind(p.name) == "scenario"]
    return []


def _dig(data, path: tuple):
    for k in path:
        data = data.get(k) if isinstance(data, dict) else None
    return data if isinstance(data, list) else None


def _entries(wd: Path, kind: str, eid: str) -> list[tuple[Path, tuple, int]]:
    """清單（世界與各劇本）裡 ID 是 eid 的那幾筆：[(檔案, 清單路徑, 第幾筆)]。"""
    out = []
    for p, path in _containers(wd, kind):
        lst = _dig(ws._read_quiet(p), path)
        if lst is not None:
            out += [(p, path, i) for i, x in enumerate(lst) if _entry_id(x) == eid]
    return out


def _entry_where(path: tuple, i: int) -> str:
    return _path_text([*path, i])


def _exists(wd: Path, kind: str, eid: str) -> bool:
    if kind in ("character", "location"):
        return bool(_own_files(wd, kind, eid))
    return bool(_entries(wd, kind, eid))


def _check(data_dir: Path, world: str, kind: str, eid: str) -> Path:
    if kind not in KINDS:
        raise ws.WorkshopError(f"不支援的種類：{kind}")
    wd = ws.world_dir(data_dir, world)
    if not eid or not _exists(wd, kind, eid):
        raise ws.WorkshopError(f"找不到{KIND_LABEL[kind]}：{eid}")
    return wd


def _renamed(name: str, kind: str, old: str, new: str) -> str:
    """自己的檔案改名：chr_舊.json → chr_新.json、scn_x__chr_舊.json → scn_x__chr_新.json。"""
    tag = "chr_" if kind == "character" else "loc_"
    return name[: -len(f"{tag}{old}.json")] + f"{tag}{new}.json"


def rename(data_dir: Path, world: str, kind: str, old: str, new: str, apply: bool = False) -> dict:
    """改 ID：回傳 {changes: [{file, where, how}], moves: [[舊檔名, 新檔名]], text: [敘述文字裡提到的位置]}。
    apply=True 時真的改寫檔案。"""
    wd = _check(data_dir, world, kind, old)
    new = str(new or "").strip()
    ws._new_id(new, KIND_LABEL[kind])
    if new == old:
        raise ws.WorkshopError("新的 ID 和原本一樣")
    if _exists(wd, kind, new):
        raise ws.WorkshopError(f"已經有叫「{new}」的{KIND_LABEL[kind]}了；要合併請用刪除時的「改指向其他對象」")
    hits = find(data_dir, world, old, kind=kind)
    if not _new_ok_in_expr(new) and any(h["how"] == "expr" for h in hits):
        raise ws.WorkshopError(f"「{new}」不能寫在運算式裡（只能用文字、數字與底線，不能以數字開頭）")
    moves = [[p.name, _renamed(p.name, kind, old, new)] for p in _own_files(wd, kind, old)]
    for _, dst in moves:
        if (wd / dst).exists():
            raise ws.WorkshopError(f"檔案已經存在：{dst}")
    res = {"changes": [h for h in hits if h["how"] != "text"], "moves": moves,
           "text": [h for h in hits if h["how"] == "text"]}
    own = _entries(wd, kind, old)   # 清單項目自己的那一筆（沒寫 id 時 ID 就是名稱）：寫上新的 id、名稱不變
    res["changes"] += [{"file": p.name, "where": f"{_entry_where(path, i)} › id", "how": "value"} for p, path, i in own
                       if not any(h["file"] == p.name and h["where"] == f"{_entry_where(path, i)} › id" for h in res["changes"])]
    if apply:
        _apply(wd, old, new, {h["file"] for h in res["changes"]}, kind)
        for p, path, i in own:   # 引用改完再寫自己的 id（同一個檔案時不會被上面的改寫蓋掉）
            data = ws._read_quiet(p)
            _dig(data, path)[i]["id"] = new
            ws.write_json(p, data)
        for src, dst in moves:
            (wd / src).rename(wd / dst)
    return res


def _item_entries(wd: Path, eid: str) -> list[tuple[Path, int]]:
    """物品清單（世界與各劇本）裡 ID 是 eid 的那幾筆：[(檔案, 第幾筆)]。"""
    return [(p, i) for p, _, i in _entries(wd, "item", eid)]


def _apply(wd: Path, old: str, new: str, files: set, kind: str | None = None) -> None:
    for name in sorted(files):
        p = wd / name
        data = ws._read_quiet(p)
        if data is not None:
            ws.write_json(p, _rewrite(data, old, new, kind, _fkind(name)))


def _own_item_hit(h: dict, own: list) -> bool:
    """物品自己的那一筆（items.json 的第 i 筆）裡的欄位：不算引用。"""
    return any(h["file"] == p.name and (h["where"] == f"[{i + 1}]" or h["where"].startswith(f"[{i + 1}] › "))
               for p, i in own)


def delete_item(data_dir: Path, world: str, eid: str) -> list[str]:
    """0.12.0：從物品清單（世界與各劇本）拿掉 ID 是 eid 的物品；回傳改到的檔名。"""
    wd = _check(data_dir, world, "item", eid)
    files = []
    for p in [wd / "items.json", *sorted(wd.glob("scn_*__items.json"))]:
        data = ws._read_quiet(p)
        if not isinstance(data, list):
            continue
        keep = [x for x in data if not (isinstance(x, dict) and str(x.get("id") or x.get("name")) == eid)]
        if len(keep) != len(data):
            ws.write_json(p, keep)
            files.append(p.name)
    return files


def remove(data_dir: Path, world: str, kind: str, eid: str, mode: str, target: str = "", apply: bool = False) -> dict:
    """刪除前處理引用。mode：strip（一併移除引用）／retarget（改指向 target）。
    人物、地點不包含自己的檔案（之後由 ws.delete 刪除）；物品（0.12.0）apply 時連物品清單裡自己的那一筆一起拿掉。
    回傳 {changes, manual: [仍需手動處理的運算式], text}；推不出種類的引用標 unsure。"""
    if kind not in REMOVE_KINDS:
        raise ws.WorkshopError(f"{KIND_LABEL.get(kind, kind)}不能在這裡刪除")
    wd = _check(data_dir, world, kind, eid)
    own = {p.name for p in _own_files(wd, kind, eid)}
    own_items = _item_entries(wd, eid) if kind == "item" else []
    hits = [h for h in find(data_dir, world, eid, skip=tuple(own), kind=kind) if not _own_item_hit(h, own_items)]
    if mode == "retarget":
        target = str(target or "").strip()
        if target == eid or not _exists(wd, kind, target):
            raise ws.WorkshopError(f"請選一個現有的{KIND_LABEL[kind]}當新的對象")
        res = {"changes": [h for h in hits if h["how"] != "text"], "manual": [],
               "text": [h for h in hits if h["how"] == "text"]}
        if apply:
            if kind == "item":
                delete_item(data_dir, world, eid)
            _apply(wd, eid, target, {h["file"] for h in res["changes"]}, kind)
            if kind == "location":
                _tidy_exits(wd)
            if kind == "item":
                _tidy_shops(wd, {h["file"] for h in res["changes"]})
        return res
    if mode != "strip":
        raise ws.WorkshopError(f"不支援的處理方式：{mode}")
    required = [h for h in hits if h["how"] == "value" and not h.get("row") and h.get("key") in REQUIRED_KEYS]
    res = {"changes": [{**h, **({"drop": True} if h.get("row") else {})}
                       for h in hits if h["how"] in ("key", "value") and h not in required],
           "manual": [h for h in hits if h["how"] == "expr"]
                     + [{**h, "text": f"{eid}（必填，刪除後要另外選）"} for h in required],
           "text": [h for h in hits if h["how"] == "text"]}
    if apply:
        if kind == "item":
            delete_item(data_dir, world, eid)
        for name in sorted({h["file"] for h in res["changes"]}):
            p = wd / name
            data = ws._read_quiet(p)
            if data is not None:
                ws.write_json(p, _strip_top(data, eid, kind, _fkind(name)))
    return res


def _tidy_exits(wd: Path) -> None:
    """改指向地點後：拿掉指回自己的出口，同一個目的地只留第一個出口。"""
    for p in sorted(wd.glob("loc_*.json")) + sorted(wd.glob("scn_*__loc_*.json")):
        info = classify_file(p.name) or {}
        data = ws._read_quiet(p)
        if not isinstance(data, dict) or not isinstance(data.get("exits"), list):
            continue
        seen, keep = set(), []
        for x in data["exits"]:
            to = x.get("to") if isinstance(x, dict) else None
            if to == info.get("id") or (to is not None and to in seen):
                continue
            seen.add(to)
            keep.append(x)
        if len(keep) != len(data["exits"]):
            data["exits"] = keep
            ws.write_json(p, data)


def _tidy_shops(wd: Path, files: set) -> None:
    """改指向物品後：同一個商店裡同一種物品只留第一列。"""
    def tidy(obj):
        if isinstance(obj, dict):
            for k, v in obj.items():
                if k == "shop" and isinstance(v, list):
                    seen, keep = set(), []
                    for x in v:
                        it = x.get("item") if isinstance(x, dict) else None
                        if it is not None and it in seen:
                            continue
                        seen.add(it)
                        keep.append(x)
                    obj[k] = keep
                else:
                    tidy(v)
        elif isinstance(obj, list):
            for v in obj:
                tidy(v)
    for name in sorted(files):
        data = ws._read_quiet(wd / name)
        if data is not None:
            before = repr(data)
            tidy(data)
            if repr(data) != before:
                ws.write_json(wd / name, data)


def _strip_top(data, eid, kind=None, fkind=None):
    """檔案最上層是清單時（items.json、quests.json），裡面的項目是實體本身：只拿掉欄位，不整項刪除。"""
    if isinstance(data, list):
        return [_strip(v, eid, False, kind, fkind, [i]) for i, v in enumerate(data) if not (isinstance(v, str) and v == eid)]
    r = _strip(data, eid, False, kind, fkind)
    return data if r is _DROP else r


def kind_of(rel: str, body: dict | None = None) -> tuple[str, str]:
    """檔名 → (種類, id)；只接受人物與地點的世界檔。清單項目沒有自己的檔案：body 帶 {kind, id}（0.12.0 物品、0.13.1 其他清單）。"""
    if body and body.get("kind") in KINDS and body.get("kind") not in ("character", "location"):
        eid = str(body.get("id") or "")
        if not eid:
            raise ws.WorkshopError(f"沒有指定{KIND_LABEL[body['kind']]}")
        return body["kind"], eid
    info = classify_file(rel) or {}
    if info.get("kind") not in ("character", "location"):
        raise ws.WorkshopError(f"這種檔案不能改 ID：{rel}")
    return info["kind"], info["id"]
