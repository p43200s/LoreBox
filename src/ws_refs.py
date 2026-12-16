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

KINDS = ("character", "location", "item")
KIND_LABEL = {"character": "人物", "location": "地點", "item": "物品"}


# === 運算式裡的完整名稱 ===

def _spans(src: str, eid: str) -> list[tuple[int, int, str]]:
    """src 能當運算式解析時，回傳 [(開始, 結束, 種類)]（字元位置；種類 attr／const）；不能解析或沒有時回傳 []。"""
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

    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr == eid:
            end = char_at(node.end_lineno, node.end_col_offset)
            out.append((end - len(eid), end, "attr"))
        elif isinstance(node, ast.Constant) and node.value == eid:
            a, b = char_at(node.lineno, node.col_offset), char_at(node.end_lineno, node.end_col_offset)
            body = src[a:b]
            if len(body) == len(eid) + 2 and body[0] in "'\"" and body[-1] == body[0]:   # 只改沒有跳脫字元的單純字串
                out.append((a + 1, b - 1, "const"))
    return sorted(out)


def _expr_spans(text: str, eid: str) -> list[tuple[int, int]]:
    """整段或 {…} 樣板裡的完整名稱位置。"""
    found = _spans(text, eid)
    if found:
        return [(a, b) for a, b, _ in found]
    out = []
    for m in _TEMPLATE_RE.finditer(text):
        out += [(m.start(1) + a, m.start(1) + b) for a, b, _ in _spans(m.group(1), eid)]
    return out


def _replace_spans(text: str, spans, new: str) -> str:
    for a, b in sorted(spans, reverse=True):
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


def _walk(obj, eid: str, path: list, hits: list):
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == eid or _expr_spans(k, eid):   # 鍵本身是 id，或是效果欄位（"inv.金幣": -5）
                hits.append({"where": _path_text(path + [k]), "how": "key"})
            _walk(v, eid, path + [k], hits)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            _walk(v, eid, path + [i], hits)
    elif isinstance(obj, str):
        key = path[-1] if path and isinstance(path[-1], str) else None
        if obj == eid:
            if key in LABEL_KEYS:
                hits.append({"where": _path_text(path), "how": "text"})
            else:
                hits.append({"where": _path_text(path), "how": "value", "key": key, "row": _is_row(path)})
        elif _expr_spans(obj, eid):
            hits.append({"where": _path_text(path), "how": "expr", "text": obj})
        elif eid in obj:
            hits.append({"where": _path_text(path), "how": "text"})


def _rewrite(obj, eid: str, new: str):
    """把完整名稱換成 new（鍵、值、運算式）；敘述文字不動。"""
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            nk = new if k == eid else _replace_spans(k, _expr_spans(k, eid), new)
            if nk in out and nk != k:   # 改指向的對象已經有自己的鍵（例如背包兩種物品合併）：數字相加，其他保留原本的
                if isinstance(out[nk], int) and isinstance(v, int) and not isinstance(v, bool):
                    out[nk] += v
                continue
            out[nk] = v if k in LABEL_KEYS and isinstance(v, str) else _rewrite(v, eid, new)
        return out
    if isinstance(obj, list):
        return [_rewrite(v, eid, new) for v in obj]
    if isinstance(obj, str):
        if obj == eid:
            return new
        spans = _expr_spans(obj, eid)
        return _replace_spans(obj, spans, new) if spans else obj
    return obj


_DROP = object()


def _strip(obj, eid: str, row: bool = False):
    """一併移除引用：鍵等於 id 的項目拿掉；清單裡等於 id 的字串拿掉；
    清單裡的一列（出口、商店的一列、任務階段，見 _is_row）有欄位值等於 id 時整列拿掉；
    其他物件（含檔案最上層清單的項目，例如任務本身）只拿掉那個欄位，但必填欄位（REQUIRED_KEYS）與顯示名稱不動。
    運算式不改（回報給畫面，需要手動處理）。"""
    def ref(k, v):
        return isinstance(v, str) and v == eid and k not in LABEL_KEYS

    if isinstance(obj, dict):
        if row and any(ref(k, v) and k in ROW_KEYS for k, v in obj.items()):
            return _DROP
        return {k: _strip(v, eid) for k, v in obj.items()
                if k != eid and not _expr_spans(k, eid) and not (ref(k, v) and k not in REQUIRED_KEYS)}
    if isinstance(obj, list):
        out = [_strip(v, eid, True) for v in obj if not (isinstance(v, str) and v == eid)]
        return [v for v in out if v is not _DROP]
    return obj


# === 對外 ===

def _scan_files(wd: Path) -> list[Path]:
    return [p for p in ws._world_files(wd) if p.suffix == ".json"]


def find(data_dir: Path, world: str, eid: str, skip: tuple = ()) -> list[dict]:
    """世界裡用到 eid 的地方：[{file, where, how(key/value/expr/text), text?}]。skip 是不看的檔名。"""
    wd = ws.world_dir(data_dir, world)
    out = []
    for p in _scan_files(wd):
        if p.name in skip:
            continue
        data = ws._read_quiet(p)
        if data is None:
            continue
        hits = []
        _walk(data, eid, [], hits)
        out += [{"file": p.name, **h} for h in hits]
    return out


def _own_files(wd: Path, kind: str, eid: str) -> list[Path]:
    """這個對象自己的檔案（世界的與各劇本的）。物品沒有自己的檔案。"""
    if kind == "character":
        return [p for p in [wd / file_name("character", None, eid)] if p.is_file()] + sorted(wd.glob(f"scn_*__chr_{eid}.json"))
    if kind == "location":
        return [p for p in [wd / file_name("location", None, eid)] if p.is_file()] + sorted(wd.glob(f"scn_*__loc_{eid}.json"))
    return []


def _exists(wd: Path, kind: str, eid: str) -> bool:
    if kind in ("character", "location"):
        return bool(_own_files(wd, kind, eid))
    names = set()
    for p in [wd / "items.json", *sorted(wd.glob("scn_*__items.json"))]:
        data = ws._read_quiet(p)
        if isinstance(data, list):
            names |= {str(x.get("id") or x.get("name")) for x in data if isinstance(x, dict)}
    return eid in names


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
    hits = find(data_dir, world, old)
    if not _new_ok_in_expr(new) and any(h["how"] == "expr" for h in hits):
        raise ws.WorkshopError(f"「{new}」不能寫在運算式裡（只能用文字、數字與底線，不能以數字開頭）")
    moves = [[p.name, _renamed(p.name, kind, old, new)] for p in _own_files(wd, kind, old)]
    for _, dst in moves:
        if (wd / dst).exists():
            raise ws.WorkshopError(f"檔案已經存在：{dst}")
    res = {"changes": [h for h in hits if h["how"] != "text"], "moves": moves,
           "text": [h for h in hits if h["how"] == "text"]}
    if kind == "item":   # 物品自己的那一筆（沒寫 id 時 ID 就是名稱）：寫上新的 id、名稱不變
        res["changes"] += [{"file": p.name, "where": f"[{i + 1}] › id", "how": "value"} for p, i in _item_entries(wd, old)
                           if not any(h["file"] == p.name and h["where"] == f"[{i + 1}] › id" for h in res["changes"])]
    if apply:
        if kind == "item":
            for p, i in _item_entries(wd, old):
                data = ws._read_quiet(p)
                data[i]["id"] = new
                ws.write_json(p, data)
        _apply(wd, old, new, {h["file"] for h in res["changes"]})
        for src, dst in moves:
            (wd / src).rename(wd / dst)
    return res


def _item_entries(wd: Path, eid: str) -> list[tuple[Path, int]]:
    """物品清單（世界與各劇本）裡 ID 是 eid 的那幾筆：[(檔案, 第幾筆)]。"""
    out = []
    for p in [wd / "items.json", *sorted(wd.glob("scn_*__items.json"))]:
        data = ws._read_quiet(p)
        if isinstance(data, list):
            out += [(p, i) for i, x in enumerate(data) if isinstance(x, dict) and str(x.get("id") or x.get("name")) == eid]
    return out


def _apply(wd: Path, old: str, new: str, files: set) -> None:
    for name in sorted(files):
        p = wd / name
        data = ws._read_quiet(p)
        if data is not None:
            ws.write_json(p, _rewrite(data, old, new))


def remove(data_dir: Path, world: str, kind: str, eid: str, mode: str, target: str = "", apply: bool = False) -> dict:
    """刪除前處理引用。mode：strip（一併移除引用）／retarget（改指向 target）。
    不包含刪除對象自己的檔案（之後由 ws.delete 刪除）。回傳 {changes, manual: [仍需手動處理的運算式], text}。"""
    wd = _check(data_dir, world, kind, eid)
    own = {p.name for p in _own_files(wd, kind, eid)}
    hits = find(data_dir, world, eid, skip=tuple(own))
    if mode == "retarget":
        target = str(target or "").strip()
        if target == eid or not _exists(wd, kind, target):
            raise ws.WorkshopError(f"請選一個現有的{KIND_LABEL[kind]}當新的對象")
        res = {"changes": [h for h in hits if h["how"] != "text"], "manual": [],
               "text": [h for h in hits if h["how"] == "text"]}
        if apply:
            _apply(wd, eid, target, {h["file"] for h in res["changes"]})
            if kind == "location":
                _tidy_exits(wd)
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
        for name in sorted({h["file"] for h in res["changes"]}):
            p = wd / name
            data = ws._read_quiet(p)
            if data is not None:
                ws.write_json(p, _strip_top(data, eid))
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


def _strip_top(data, eid):
    """檔案最上層是清單時（items.json、quests.json），裡面的項目是實體本身：只拿掉欄位，不整項刪除。"""
    if isinstance(data, list):
        return [_strip(v, eid) for v in data if not (isinstance(v, str) and v == eid)]
    r = _strip(data, eid)
    return data if r is _DROP else r


def kind_of(rel: str) -> tuple[str, str]:
    """檔名 → (種類, id)；只接受人物與地點的世界檔。"""
    info = classify_file(rel) or {}
    if info.get("kind") not in ("character", "location"):
        raise ws.WorkshopError(f"這種檔案不能改 ID：{rel}")
    return info["kind"], info["id"]
