"""工坊後端：列出世界與劇本、讀寫 data/worlds 底下的 JSON、驗證。

世界資料夾裡的檔案全部平放；路徑就是檔名，而且必須是 game_scenario.classify_file 認得的檔名
（world.json、chr_<id>.json、scn_<劇本>__events.json……），因此前端無法讀寫世界資料夾以外或其他類型的檔案。
人物與地點（chr_、loc_）是「一個檔一個實體」，可以新增、刪除；其他檔案只能讀寫。
新增世界、劇本、人物、地點時只需要名稱：ID 從名稱產生（game_scenario.make_id，和載入器同一套規則），
也可以另外指定。ID 決定檔名，建立後不會因為改名而變動。
"""
import json
import re
import shutil
import zipfile
from datetime import datetime
from pathlib import Path

import sys_appinfo as appinfo

import ast

from game_expr import _CONSTS, _FUNC_NAMES, _TEMPLATE_RE, ExprError, compile_expr
from game_scenario import (ORDER_KEYS, WORLD_LISTS, classify_file, file_name, is_id, is_scenario_id, load_scenario,
                           make_id, ordered, scenario_files, scenario_warnings, world_order)

ENTITY_KINDS = ("character", "location")
LAYOUT_FILE = "workshop_layout.json"   # 工坊自己用的檔案（地點連接圖的位置）：遊戲不讀，備份、匯出、匯入會帶著


def known_file(name: str) -> bool:
    """世界資料夾裡工坊會處理的檔案：遊戲認得的檔名，加上工坊自己的 workshop_layout.json。"""
    return name == LAYOUT_FILE or classify_file(name) is not None


class WorkshopError(ValueError):
    pass


def worlds_dir(data_dir: Path) -> Path:
    return data_dir / "worlds"


def world_dir(data_dir: Path, world: str) -> Path:
    if not is_id(world):
        raise WorkshopError(f"世界 ID 不合法：{world!r}")
    d = worlds_dir(data_dir) / world
    if not (d / "world.json").is_file():
        raise WorkshopError(f"找不到世界：{world}")
    return d


def check_path(rel: str) -> dict:
    """rel 是否為允許的檔名；回傳 classify_file 的結果（workshop_layout.json 是 {"kind": "layout"}）。不允許時丟 WorkshopError。"""
    if rel == LAYOUT_FILE:
        return {"kind": "layout"}
    info = classify_file(rel) if isinstance(rel, str) and "/" not in rel and "\\" not in rel else None
    if info is None:
        raise WorkshopError(f"不能存取的檔案：{rel!r}")
    return info


def _resolve(data_dir: Path, world: str, rel: str) -> tuple[Path, dict]:
    info = check_path(rel)
    return world_dir(data_dir, world) / rel, info


# === JSON 輸出格式 ===

def dumps(obj, width: int = 100) -> str:
    """縮排 4 格的 JSON；短的陣列與物件寫成一行（例如月份、時段、數值門檻），比 indent=4 更好手改。"""
    def enc(o, indent: int) -> str:
        flat = json.dumps(o, ensure_ascii=False, separators=(", ", ": "))
        if not isinstance(o, (dict, list)) or not o or (indent and len(flat) + indent <= width and "\n" not in flat):
            return flat
        pad, inner = " " * indent, " " * (indent + 4)
        if isinstance(o, dict):
            items = [f"{inner}{json.dumps(k, ensure_ascii=False)}: {enc(v, indent + 4)}" for k, v in o.items()]
            return "{\n" + ",\n".join(items) + "\n" + pad + "}"
        return "[\n" + ",\n".join(inner + enc(v, indent + 4) for v in o) + "\n" + pad + "]"
    return enc(obj, 0) + "\n"


def write_json(path: Path, obj) -> None:
    """UTF-8 無 BOM，先寫暫存檔再取代。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(dumps(obj).encode("utf-8"))
    appinfo.replace_file(tmp, path)


def _read(p: Path):
    try:
        return json.loads(p.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as e:
        raise WorkshopError(f"{p.name} JSON 格式錯誤：第 {e.lineno} 行 {e.msg}") from None


def _name_of(p: Path, fallback: str | None = None) -> str:
    """檔案裡的 name；沒寫時用 fallback（沒給時用檔名）。"""
    fallback = fallback or p.stem
    try:
        obj = json.loads(p.read_text(encoding="utf-8-sig"))
        return str(obj.get("name") or fallback) if isinstance(obj, dict) else fallback
    except (OSError, json.JSONDecodeError):
        return p.stem + "（讀取失敗）"


def _read_json_safe(p: Path) -> dict:
    """讀物件型的 JSON 檔；讀不到或不是物件時回傳 {}。"""
    try:
        obj = json.loads(p.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return {}
    return obj if isinstance(obj, dict) else {}


def _entities(wd: Path, kind: str, scenario: str | None) -> list[dict]:
    """人物另外附上 minor（配角），檔案樹分成「主要人物」「配角」。"""
    out = []
    for p in sorted(wd.glob("*.json")):
        info = classify_file(p.name)
        if info and info["kind"] == kind and info.get("scenario") == scenario:
            fallback = info["id"]
            if scenario:   # 劇本覆寫世界的人物、地點時常常只寫要改的欄位：沒寫名稱就沿用世界的
                base = wd / file_name(kind, None, info["id"])
                if base.is_file():
                    fallback = _name_of(base, info["id"])
            item = {"id": info["id"], "name": _name_of(p, fallback), "path": p.name}
            obj = _read_json_safe(p)
            if kind == "character":
                item["minor"] = obj.get("minor") is True
            # 清單面板的一行摘要（0.14.0）：人物的簡介、地點的區域或描述
            brief = obj.get("brief") if kind == "character" else obj.get("area") or obj.get("desc")
            if isinstance(brief, str) and brief.strip():
                item["brief"] = " ".join(brief.split())[:40]
            if kind == "location":   # 環境物（任務的布告欄可以選）
                objs = [o for o in obj.get("objects") or [] if isinstance(o, dict)]
                pairs = [(str(o.get("id") or make_id(o.get("name") or "")), str(o.get("name") or o.get("id") or "")) for o in objs]
                item["objects"] = [[i, n or i] for i, n in pairs if i]
            out.append(item)
    if kind in ("character", "location"):   # 照 world.json 的 order.characters／order.locations（0.15.0）
        by_id = {x["id"]: x for x in out}
        out = [by_id[i] for i in ordered(by_id, world_order(wd, kind + "s"))]
    return out


def set_order(data_dir: Path, world: str, kind: str, ids) -> None:
    """把人物、地點或劇本的排序寫進 world.json 的 order（kind：characters／locations／scenarios）。"""
    if kind not in ORDER_KEYS or not (isinstance(ids, list) and all(isinstance(x, str) for x in ids)):
        raise WorkshopError("排序資料格式錯誤")
    p = world_dir(data_dir, world) / "world.json"
    w = _read_json_safe(p)
    order = w.get("order") if isinstance(w.get("order"), dict) else {}
    order[kind] = list(dict.fromkeys(ids))
    w["order"] = {k: order[k] for k in ORDER_KEYS if order.get(k)}
    if not w["order"]:
        del w["order"]
    write_json(p, w)


def _drop_from_order(data_dir: Path, world: str, kind: str, xid: str) -> None:
    """刪除人物或劇本後，從 world.json 的 order 拿掉它（避免留下不存在的 id）。"""
    cur = world_order(world_dir(data_dir, world), kind)
    if xid in cur:
        set_order(data_dir, world, kind, [x for x in cur if x != xid])


# === 清單 ===

def tree(data_dir: Path) -> list[dict]:
    """所有世界：名稱、人物、地點、劇本（含劇本專屬人物與地點）。每一項都附上檔名（path），前端不必自己組。"""
    out = []
    for wfile in sorted(worlds_dir(data_dir).glob("*/world.json")):
        wd = wfile.parent
        scens = []
        for sid, sfile in scenario_files(wd):
            scens.append({"id": sid, "name": _name_of(sfile), "path": sfile.name,
                          "files": {k: file_name(k, sid) for k in ("relations", "events", "actions", "items", "moves", "enemies", "keywords", "quests")},
                          "characters": _entities(wd, "character", sid), "locations": _entities(wd, "location", sid)})
        out.append({"id": wd.name, "name": _name_of(wfile), "scenarios": scens,
                    "characters": _entities(wd, "character", None), "locations": _entities(wd, "location", None)})
    return out


# === 讀寫 ===

def read(data_dir: Path, world: str, rel: str) -> dict:
    p, _ = _resolve(data_dir, world, rel)
    if not p.is_file():
        return {"path": rel, "exists": False, "data": None}
    return {"path": rel, "exists": True, "data": _read(p)}


def write(data_dir: Path, world: str, rel: str, data, create: bool = False) -> None:
    p, info = _resolve(data_dir, world, rel)
    entity = info["kind"] in ENTITY_KINDS
    if create and p.exists():
        raise WorkshopError(f"已經有同名的檔案：{rel}")
    if info["kind"] in ("world", "scenario", "layout") or entity:
        if not isinstance(data, dict):
            raise WorkshopError(f"{rel}：內容必須是物件")
    elif not isinstance(data, list):
        raise WorkshopError(f"{rel}：內容必須是陣列")
    if entity:
        data = {"id": info["id"], **{k: v for k, v in data.items() if k != "id"}}   # id 一律等於檔名
        if not str(data.get("name") or "").strip():
            raise WorkshopError("名稱不能空白")
    write_json(p, data)


def _id_for(name: str, given: str, what: str) -> str:
    """指定了 ID 就用指定的，否則從名稱產生。"""
    name = str(name or "").strip()
    if not name:
        raise WorkshopError(f"請輸入{what}名稱")
    eid = str(given or "").strip() or make_id(name)
    if not eid:
        raise WorkshopError(f"「{name}」裡沒有可以當 ID 的文字（只能用中英文、數字），請另外指定 ID")
    _new_id(eid, what)
    return eid


def create(data_dir: Path, world: str, kind: str, name: str, scenario: str | None = None, eid: str = "") -> str:
    """新增人物或地點（kind：character／location；scenario：劇本專屬）。回傳新檔名。"""
    if kind not in ENTITY_KINDS:
        raise WorkshopError(f"這種檔案不能新增：{kind}")
    eid = _id_for(name, eid, "人物" if kind == "character" else "地點")
    rel = file_name(kind, scenario, eid)
    check_path(rel)
    write(data_dir, world, rel, {"id": eid, "name": name.strip()}, create=True)
    return rel


def create_from_card(data_dir: Path, world: str, card_file: dict) -> tuple[str, list[str]]:
    """人物卡檔案（data/cards）另存成這個世界的人物檔：回傳 (新檔名, 說明)。
    用世界的第一個劇本轉換（文字欄位一定帶；數值設定相同的世界才帶數值）；ID 撞名時加上 _2、_3…。"""
    import game_cards
    root = world_dir(data_dir, world)
    sids = [sid for sid, _ in scenario_files(root)]
    if not sids:
        raise WorkshopError("這個世界還沒有劇本：先新增一個劇本才能匯入人物卡")
    scen = load_scenario(data_dir, f"{world}.{sids[0]}", strict=False)
    card, notes = game_cards.import_card(scen, card_file)
    base = _id_for(card.get("name", ""), "", "人物")
    eid, n = base, 1
    while (root / file_name("character", None, eid)).exists() or any(root.glob(f"scn_*__chr_{eid}.json")):
        n += 1
        eid = f"{base}_{n}"
    if eid != base:
        notes.append(f"已經有 ID「{base}」的人物，這個人物的 ID 用「{eid}」")
    rel = file_name("character", None, eid)
    write(data_dir, world, rel, {"id": eid, **card}, create=True)
    return rel, notes


def create_locations(data_dir: Path, world: str, locs: list) -> list[str]:
    """AI 從一句概念生成的一組地點（[{name, desc, indoor, exits: [名稱]}]）一次建檔，回傳新檔名。
    出口只連到這一組裡的地點或世界已經有的地點（用名稱比對），而且在這一組之間補成雙向；
    連到已有地點的出口只寫在新地點這一邊（已有的地點檔不動，要回程時創作者自己加）。撞名的地點略過。"""
    if not isinstance(locs, list) or not locs:
        raise WorkshopError("沒有要建立的地點")
    root = world_dir(data_dir, world)
    have = {}
    for p in root.glob("loc_*.json"):
        try:
            have[str(_read(p).get("name", ""))] = p.stem[4:]
        except WorkshopError:
            continue
    new: dict[str, dict] = {}
    for x in locs:
        name = str((x or {}).get("name", "")).strip() if isinstance(x, dict) else ""
        if not name or name in have or name in new:
            continue
        eid = make_id(name)
        if not eid or (root / file_name("location", None, eid)).exists() or any(d["id"] == eid for d in new.values()):
            continue
        new[name] = {"id": eid, "name": name, "desc": str(x.get("desc", "")).strip(),
                     **({"indoor": x["indoor"]} if isinstance(x.get("indoor"), bool) else {}),
                     "_to": [str(t).strip() for t in x.get("exits") or [] if isinstance(t, str)]}
    if not new:
        raise WorkshopError("這些地點的名稱都已經有了，或沒有可以當 ID 的文字")
    links = {n: [] for n in new}
    for n, d in new.items():
        for t in d.pop("_to"):
            target = new[t]["id"] if t in new else have.get(t)
            if target and target != d["id"] and target not in links[n]:
                links[n].append(target)
            if t in new and new[n]["id"] not in links[t]:
                links[t].append(new[n]["id"])
    out = []
    for n, d in new.items():
        if links[n]:
            d["exits"] = [{"to": t} for t in links[n]]
        rel = file_name("location", None, d["id"])
        write(data_dir, world, rel, d, create=True)
        out.append(rel)
    return out


def delete(data_dir: Path, world: str, rel: str) -> None:
    p, info = _resolve(data_dir, world, rel)
    if info["kind"] not in ENTITY_KINDS:
        raise WorkshopError(f"這種檔案不能刪除：{rel}")
    if not p.is_file():
        raise WorkshopError(f"找不到檔案：{rel}")
    appinfo.remove_file(p)
    k = info["kind"]
    if k in ("character", "location") and not (world_dir(data_dir, world) / file_name(k, None, info["id"])).exists() \
            and not any(world_dir(data_dir, world).glob(f"scn_*__{'chr' if k == 'character' else 'loc'}_{info['id']}.json")):
        _drop_from_order(data_dir, world, k + "s", info["id"])


def files_of_scenario(data_dir: Path, world: str, sid: str) -> list[Path]:
    """劇本檔與所有屬於它的 scn_<劇本>__ 檔案。"""
    _new_id(sid, "劇本")
    root = world_dir(data_dir, world)
    return [p for p in sorted(root.glob(f"scn_{sid}*.json"))
            if (info := classify_file(p.name)) and info.get("scenario") == sid]


def delete_scenario(data_dir: Path, world: str, sid: str) -> list[str]:
    """刪除整個劇本（劇本檔與專屬檔案）。回傳其他劇本中接在它後面（continues 寫了它）的劇本名稱，給畫面提醒。"""
    files = files_of_scenario(data_dir, world, sid)
    if not any(p.name == file_name("scenario", sid) for p in files):
        raise WorkshopError(f"找不到劇本：{sid}")
    for p in files:
        appinfo.remove_file(p)
    _drop_from_order(data_dir, world, "scenarios", sid)
    after = []
    for p in sorted(world_dir(data_dir, world).glob("scn_*.json")):
        info = classify_file(p.name)
        if info and info["kind"] == "scenario":
            sc = _read_json_safe(p)
            cont = sc.get("continues") or []
            listed = cont if isinstance(cont, list) else [cont]
            if sid in listed:   # 接在它後面的劇本：拿掉這個失效的接續（畫面提醒）
                after.append(sc.get("name") or info["scenario"])
                left = [c for c in listed if c != sid]
                if left:
                    sc["continues"] = left if isinstance(cont, list) else left[0]
                else:
                    sc.pop("continues", None)
                write_json(p, sc)
    return after


def references(data_dir: Path, world: str, rel: str) -> list[str]:
    """刪除前提示：世界中哪些檔案提到這個人物或地點的 id（簡單的字串比對，只列檔名）。"""
    root = world_dir(data_dir, world)
    info = check_path(rel)
    if info["kind"] not in ENTITY_KINDS:
        return []
    needles = (json.dumps(info["id"], ensure_ascii=False), f".{info['id']}.", f".{info['id']} ")
    out = []
    for p in sorted(root.glob("*.json")):
        if p.name == rel or not classify_file(p.name):
            continue
        try:
            text = p.read_text(encoding="utf-8-sig")
        except OSError:
            continue
        if any(n in text for n in needles):
            out.append(p.name)
    return out


# === 驗證 ===

def _play_effect(data_dir: Path, sid: str) -> tuple[bool, set]:
    """用遊玩模式（strict=False）載入：(能不能開局, 被停用或略過的錯誤訊息)。"""
    try:
        scen = load_scenario(data_dir, sid, strict=False)
    except (ValueError, FileNotFoundError):
        return False, set()
    return True, {re.sub(r"^(已停用|已略過|提醒)：", "", m) for m in scen.disabled}


def _load_errors(data_dir: Path, sid: str, all_characters: bool = False, warnings: list | None = None) -> list[str]:
    """載入劇本，回傳錯誤訊息；給了 warnings 時，載入成功就把提醒（scenario_warnings）加進去。"""
    try:
        scen = load_scenario(data_dir, sid, all_characters=all_characters)
        if warnings is not None:
            warnings += scenario_warnings(scen)
    except ValueError as e:
        lines = str(e).split("\n")
        return [ln.strip()[2:] for ln in lines[1:] if ln.strip().startswith("- ")] or [lines[0]]
    except FileNotFoundError as e:
        return [str(e)]
    return []


# 錯誤訊息開頭的實體 →（檔案種類, 實體所在的清單鍵；None＝清單檔本身）。載入器的訊息都以「<實體>「名稱」 的 <欄位>：」開頭。
_ENTITY_FILES = {"行動": ("actions", None), "事件": ("events", None), "物品": ("items", None),
                 "關鍵字": ("keywords", None), "秘密": ("keywords", None), "結局": ("scenario", "endings"),
                 "任務": ("quests", None)}
_WORLD_LISTS = {"陣營": "factions", "模式": "modes"}
_ENTRY = re.compile(r"^(.+?)「([^」]*)」(.*)$")
_NTH = re.compile(r"^(.+?) 第 (\d+) (?:項|筆)(.*)$")


def _field_path(tokens: list[str]) -> str:
    """「 的 」分隔的欄位片段 → 點分隔的路徑：「check.dc」「schedule.清晨」；說明文字與 {運算式} 去掉。"""
    out = []
    for t in tokens:
        t = re.split(r"[ （「：]", t.strip(), maxsplit=1)[0]
        t = re.sub(r"\[([^\]]+)\]", r".\1", t)
        if t and not t.startswith("{"):
            out.append(t)
    return ".".join(out)


def _index_of(entries, key: str):
    """清單中 id 或 name 等於 key 的位置。"""
    if isinstance(entries, list):
        for i, x in enumerate(entries):
            if isinstance(x, dict) and key in (x.get("id"), x.get("name")):
                return i
    return None


def locate(wd: Path, sid: str | None, msg: str) -> dict:
    """把載入器的錯誤訊息對應到檔案與欄位（只在這裡解析訊息文字）：
    file＝世界資料夾裡的檔名（檔案樹標紅點；不知道時是 None），path＝檔案內的實體位置（清單的索引，
    或 world.json 子清單的「sheet.skills.2」；整個檔案是 ""），field_path＝實體內的欄位（表單的 data-field，例如 check.dc）。"""
    text = msg.removeprefix("（未出場的人物）")
    head = text.split("：", 1)[0].replace("」的 ", "」 的 ")
    out = {"file": None, "path": "", "field_path": "", "msg": msg}
    files = {f.name for f in wd.glob("*.json")}
    first = head.split(" ", 1)[0]
    if first.endswith(".json") and first.split("/")[-1] in files and not first.startswith("world.json"):
        out["file"] = first.split("/")[-1]   # 清單檔本身的錯誤（格式、ID 重複）：只標到第幾項
        m = _NTH.match(head) or _ENTRY.match(head)
        if m and m.re is _NTH:
            out["path"] = str(int(m.group(2)) - 1)
        elif m:
            i = _index_of(_read_quiet(wd / out["file"]), m.group(2))
            out["path"] = "" if i is None else str(i)
        return out
    tokens = head.split(" 的 ")
    if head.startswith("world.json"):
        out["file"] = "world.json"
        body = tokens[0][len("world.json"):].strip()
        w = _read_quiet(wd / "world.json")
        m = _ENTRY.match(body) or _NTH.match(body)
        if m:
            lst = _WORLD_LISTS.get(m.group(1), m.group(1))
            entries = w
            for k in lst.split("."):
                entries = entries.get(k) if isinstance(entries, dict) else None
            i = (int(m.group(2)) - 1) if m.re is _NTH else _index_of(entries, m.group(2))
            out["path"] = lst if i is None else f"{lst}.{i}"
            out["field_path"] = _field_path(tokens[1:])
        else:
            out["field_path"] = _field_path([body] + tokens[1:])
        return out
    if head.startswith("劇本的"):
        if sid:
            out["file"] = file_name("scenario", sid)
            out["field_path"] = _field_path([tokens[0][len("劇本的"):]] + tokens[1:])
        return out
    m = _NTH.match(tokens[0])
    if m and m.group(1) == "relations" and sid:
        rel = file_name("relations", sid)
        out.update(file=rel if rel in files else None, path=str(int(m.group(2)) - 1), field_path=_field_path(tokens[1:]))
        return out
    m = _ENTRY.match(tokens[0])
    if not m:
        return out
    kind, key = m.group(1), m.group(2)
    if kind in ("人物", "地點"):
        prefix = "chr" if kind == "人物" else "loc"
        for name in ([f"scn_{sid}__{prefix}_{key}.json"] if sid else []) + [f"{prefix}_{key}.json"]:
            if name in files:
                out["file"] = name
                break
    elif kind in _ENTITY_FILES:
        fkind, sub = _ENTITY_FILES[kind]
        if fkind == "scenario":
            names = [file_name("scenario", sid)] if sid else []
        else:
            names = ([file_name(fkind, sid)] if sid else []) + ([file_name(fkind)] if fkind in WORLD_LISTS else [])
        for name in names:
            data = _read_quiet(wd / name) if name in files else None
            entries = data.get(sub) if sub and isinstance(data, dict) else data
            i = _index_of(entries, key)
            if i is not None:
                out.update(file=name, path=f"{sub}.{i}" if sub else str(i))
                break
    rest = m.group(3).strip()
    out["field_path"] = _field_path(([rest] if rest and not rest.startswith("的") else []) + tokens[1:])
    return out


def _read_quiet(p: Path):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def validate(data_dir: Path, world: str) -> dict:
    """用遊戲的載入器逐一載入這個世界的每個劇本，收集錯誤：{ok, world, scenarios, errors}。
    errors 的每一項是 {file, path, field_path, msg, scenarios}（locate 的結果＋出錯的劇本 id；
    世界檔的錯誤每個劇本都會出現，合併成一項）。前端用 file 在檔案樹標紅點、用 field_path 把表單欄位標紅。
    另外用第一個劇本、讓世界所有人物都出場再載入一次，檢查沒有被任何劇本選用的人物卡。
    世界沒有劇本時只檢查 world.json 能否解析。"""
    root = world_dir(data_dir, world)
    errors: dict[tuple, dict] = {}

    def add(msg: str, sid: str | None) -> None:
        loc = locate(root, sid, msg)
        e = errors.setdefault((loc["file"], loc["path"], loc["field_path"], msg), {**loc, "scenarios": []})
        if sid and sid not in e["scenarios"]:
            e["scenarios"].append(sid)

    try:
        _read(root / "world.json")
    except WorkshopError as e:
        add(str(e), None)
    scens = [{"id": sid, "name": _name_of(sfile)} for sid, sfile in scenario_files(root)]
    warnings: dict[str, dict] = {}
    play: dict[str, tuple[bool, set]] = {}   # 劇本 → (遊玩時能不能開局, 遊玩時停用或略過的錯誤)
    for sc in scens:
        found: list[str] = []
        msgs = _load_errors(data_dir, f"{world}.{sc['id']}", warnings=found)
        for msg in msgs:
            add(msg, sc["id"])
        if msgs:
            play[sc["id"]] = _play_effect(data_dir, f"{world}.{sc['id']}")
        for msg in found:
            warnings.setdefault(msg, {"msg": msg, "scenarios": []})["scenarios"].append(sc["id"])
    if scens:
        sid = scens[0]["id"]
        if not any(sid in e["scenarios"] for e in errors.values()):   # 劇本本身有錯時先修那些，未出場人物的檢查之後再列
            for msg in _load_errors(data_dir, f"{world}.{sid}", all_characters=True):
                if "人物「" in msg and not any(e["msg"] == msg for e in errors.values()):
                    add(f"（未出場的人物）{msg}", None)
    else:
        add("這個世界還沒有劇本，無法完整驗證；按「劇本」旁的「＋」新增一個", None)
    out = list(errors.values())
    for e in out:   # 遊玩時這個錯誤會怎樣：停用那一項（其餘照常）或劇本不能開始
        sids = [sid for sid in e["scenarios"] if sid in play]
        if sids:
            e["effect"] = "skip" if all(play[sid][0] and e["msg"] in play[sid][1] for sid in sids) else "fatal"
    return {"world": world, "ok": not out, "scenarios": scens, "errors": out, "warnings": list(warnings.values())}


# === 新建世界與劇本 ===

def _new_id(wid: str, what: str) -> None:
    ok = is_scenario_id(wid) if what == "劇本" else is_id(wid)
    if not ok:
        raise WorkshopError(f"{what} ID 只能用中英文、數字、底線，不能以數字開頭"
                            + ("，也不能有連續兩個底線或以底線結尾" if what == "劇本" else ""))


def _rename(path: Path, name: str) -> None:
    obj = _read(path)
    obj["name"] = name
    write_json(path, obj)


def create_world(data_dir: Path, name: str, wid: str = "", copy_from: str | None = None) -> str:
    """新建世界：複製現有世界，或用範本「空白世界」（一個地點、一位人物、一個劇本，沒有自訂欄位與行動）。回傳世界 ID。"""
    wid = _id_for(name, wid, "世界")
    dst = worlds_dir(data_dir) / wid
    if dst.exists():
        raise WorkshopError(f"已經有 ID 為「{wid}」的世界")
    if copy_from:
        shutil.copytree(world_dir(data_dir, copy_from), dst)
        _rename(dst / "world.json", name.strip())
        return wid
    import ws_templates   # 空白世界也是範本（src\tpl_空白世界.py）；延後匯入避免循環
    return ws_templates.create_world(data_dir, ws_templates.BLANK, name, wid, auto_rename=False)


def create_scenario(data_dir: Path, world: str, name: str, sid: str = "", copy_from: str | None = None) -> str:
    """新建劇本：複製同一個世界的劇本，或用最小範本（第一個地點、第一位人物當主角）。回傳劇本 ID。"""
    root = world_dir(data_dir, world)
    sid = _id_for(name, sid, "劇本")
    name = name.strip()
    dst = root / file_name("scenario", sid)
    if dst.exists():
        raise WorkshopError(f"這個世界已經有 ID 為「{sid}」的劇本")
    if copy_from:
        _new_id(copy_from, "劇本")
        if not (root / file_name("scenario", copy_from)).is_file():
            raise WorkshopError(f"找不到劇本：{copy_from}")
        for p in files_of_scenario(data_dir, world, copy_from):   # 劇本檔與所有 scn_<劇本>__ 開頭的檔案
            info = classify_file(p.name)
            shutil.copy2(p, root / file_name(info["kind"], sid, info.get("id")))
        _rename(dst, name)
        return sid
    locs = [e["id"] for e in _entities(root, "location", None)]
    chars = [e["id"] for e in _entities(root, "character", None)]
    sc = {"name": name, "description": "", "opening": "（開場白：故事從這裡開始。）",
          "start": {"location": locs[0] if locs else "", "day": 1, "slot": 0}}
    if chars:
        sc["playable"] = [{"id": chars[0]}]
    write_json(dst, sc)
    return sid


# === 運算式：可用名稱的提示與即時檢查 ===
# 名稱從世界的資料產生（人物卡欄位、人物、物品、陣營、模式），不必載入劇本，劇本有錯時也能用。
# 檢查只看語法和最上層的名稱（player、npc…）；欄位名稱打錯要等驗證（載入劇本）或遊玩時才知道。

EXPR_ROOTS = {
    "player": "主角", "npc": "行動對象的人物（對人物的行動、事件裡）", "npcs": "指定人物：npcs.<人物ID>.<欄位>",
    "rel": "兩人之間的關係：rel.<甲>.<乙>.<關係值>", "inv": "主角背包：inv.<物品ID> 是數量", "flags": "旗標：flags.<名稱>",
    "time": "時間", "weather": "主角所在地的天氣", "location": "主角所在地點的 ID", "here": "主角所在地點（here.id、here.name）",
    "target": "行動對象的 ID", "party": "同行者 ID 的清單，例如 '莉莉絲' in party", "mode": "目前模式的 ID（探索時是空字串）",
    "legacy": "上一章的傳承（legacy.ending、legacy.flags.<名稱>）", "turn": "第幾回合", "with_item": "組合互動時選的物品 ID",
    "self": "帶著這個狀態的人（狀態本身的效果）；招式、戰鬥設定裡是出手的人、敵人範本裡是這個敵人",
    "foe": "招式的對象（治療時是隊友，只用在招式）", "foes": "戰鬥中還在場上的雜兵（foes.count）",
    "crit": "招式打出致命一擊（只用在招式的 damage、heal）",
    "v": "目前的技能值（只用在技能的 grow、bonus）",
    "skill": "技能行動的技能（skill.id、skill.name，只用在 fact）",
}
EXPR_FUNCS = {
    "rand(a, b)": "a～b 的隨機整數", "chance(p)": "機率 p（0～1）成立", "roll(\"2d6\")": "擲骰的點數和",
    "min(a, b)": "較小值", "max(a, b)": "較大值", "abs(x)": "絕對值", "int(x)": "取整數", "round(x)": "四捨五入",
    "len(x)": "長度（清單、文字）", "clamp(x, lo, hi)": "把 x 限制在 lo～hi",
}


def _named(items) -> list[tuple[str, str]]:
    """清單裡的 (ID, 名稱)：沒寫 ID 時從名稱產生（和載入器同一套規則）。"""
    out = []
    for it in items if isinstance(items, list) else []:
        if isinstance(it, dict) and (it.get("id") or it.get("name")):
            out.append((str(it.get("id") or make_id(it.get("name"))), str(it.get("name") or it.get("id"))))
    return out


def expr_names(data_dir: Path, world: str) -> list[dict]:
    """運算式可用的名稱：[{name, desc, group}]，給工坊的提示與自動完成。"""
    wd = world_dir(data_dir, world)
    w = _read_quiet(wd / "world.json")
    w = w if isinstance(w, dict) else {}
    sheet = w.get("sheet") if isinstance(w.get("sheet"), dict) else {}
    attrs, skills, status, rels = (_named(sheet.get(k)) for k in ("attrs", "skills", "status", "relation"))
    out: list[dict] = []

    def add(group, name, desc):
        out.append({"name": name, "desc": desc, "group": group})

    for who, label in (("player", "主角"), ("npc", "對象")):
        add(label, f"{who}.name", f"{label}的名字")
        add(label, f"{who}.id", f"{label}的人物 ID")
        for i, n in attrs:
            add(label, f"{who}.{i}", f"{label}的能力值「{n}」")
        for i, n in skills:
            add(label, f"{who}.skills.{i}", f"{label}的技能「{n}」")
        for i, n in status:
            add(label, f"{who}.status.{i}", f"{label}的狀態「{n}」")
        add(label, f"{who}.factions", f"{label}的陣營 ID 清單（第一個是主要陣營）")
    for i, n in rels:
        add("對象", f"npc.{i}", f"對象對主角的關係值「{n}」")
    add("對象", "npc.tags", "對象和主角之間的關係標籤")
    add("對象", "npc.stance", "對象對主角的立場（盟友、中立、敵對…）")
    chars = [(p.stem[4:], _name_of(p)) for p in sorted(wd.glob("chr_*.json")) if classify_file(p.name)
             and not classify_file(p.name).get("scenario")]
    for i, n in chars:
        add("人物", f"npcs.{i}", f"人物「{n}」（後面接 .欄位，例如 .{attrs[0][0] if attrs else 'name'}）")
    for i, n in rels:
        add("關係", f"rel.player.npc.{i}", f"主角對對象的關係值「{n}」（player、npc 可換成人物 ID）")
    add("關係", "rel.player.npc.tags", "主角對對象的關係標籤")
    items = _named(_read_quiet(wd / "items.json"))
    for i, n in items:
        add("物品", f"inv.{i}", f"背包裡「{n}」的數量")
    add("旗標", "flags.", "旗標：flags.<名稱>，沒設定過的旗標讀作 0")
    for k, desc in (("day", "第幾天（從 1 開始）"), ("slot", "時段的序號（從 0 開始）"), ("slot_name", "時段名稱"),
                    ("tick", "時段裡的第幾刻"), ("new_day", "這回合跨日了"), ("year", "年"), ("month", "月（數字）"),
                    ("month_name", "月份名稱"), ("date", "日期（這個月第幾天）"), ("day_of_year", "一年中的第幾天"),
                    ("season", "季節名稱"), ("weekday", "星期名稱（calendar.week）"), ("weekday_no", "星期的序號（從 0 開始）"),
                    ("holiday", "假日名稱（不是假日時是空字串）"), ("rest", "今天是休息日（週休或放假的假日）")):
        add("時間", f"time.{k}", desc)
    for k in ("weather", "location", "target", "party", "mode", "turn", "with_item"):
        add("其他", k, EXPR_ROOTS[k])
    add("其他", "here.name", "主角所在地點的名稱")
    add("其他", "legacy.ending", "上一章的結局名稱")
    add("其他", "legacy.flags.", "上一章的旗標：legacy.flags.<名稱>")
    for i, n in _named(w.get("factions")):
        add("陣營", f"'{i}' in player.factions", f"主角屬於陣營「{n}」")
    for i, n in _named(w.get("modes")):
        add("模式", f"mode == '{i}'", f"目前在模式「{n}」裡")
    for k, desc in EXPR_FUNCS.items():
        add("函式", k, desc)
    return out


def check_expr(src: str, template: bool = False) -> str:
    """即時檢查：語法錯誤或不認得的最上層名稱回傳錯誤訊息，沒問題回傳空字串。
    template＝文字（只檢查 {…} 裡面的運算式）。"""
    parts = [m.group(1) for m in _TEMPLATE_RE.finditer(src or "")] if template else [src]
    for part in parts:
        if not str(part).strip():
            continue
        try:
            tree = compile_expr(part)
        except ExprError as e:
            return str(e)
        calls = {id(n.func) for n in ast.walk(tree) if isinstance(n, ast.Call)}
        for n in ast.walk(tree):
            if isinstance(n, ast.Name) and id(n) not in calls and n.id not in EXPR_ROOTS and n.id not in _CONSTS:
                hint = "（字串要加引號，例如 '莉莉絲'）" if n.id not in _FUNC_NAMES else "（函式要加括號）"
                return f"不認得的名稱「{n.id}」{hint}"
    return ""


# === 世界管理（工坊首頁）===
# 刪除＝整個資料夾搬到回收桶 data\trash\<世界ID>__<時間>（可還原、可永久刪除）。
# 備份：每次進入編輯某個世界後、第一次修改前，打包成 data\backups\<世界ID>\<時間>.zip，每個世界留 BACKUP_KEEP 份。
# 匯出：data\exports\<世界名稱>.zip（裡面是 <世界ID>\ 資料夾）；匯入時只取遊戲認得的檔名，ID 或名稱重複時自動改。

BACKUP_KEEP = 10
IMPORT_MAX_FILE = 20 * 1024 * 1024     # 匯入時單一檔案、整個世界的大小上限（避免壞掉或惡意的 zip）
IMPORT_MAX_TOTAL = 200 * 1024 * 1024


def trash_dir(data_dir: Path) -> Path:
    return data_dir / "trash"


def backups_dir(data_dir: Path, world: str | None = None) -> Path:
    d = data_dir / "backups"
    return d / world if world else d


def _stamp() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S-%f")[:-3]


def _unused(folder: Path, stem: str, suffix: str = "") -> Path:
    """folder/stem+suffix；已經存在（同一毫秒做了兩次）時在 stem 後面加 -2、-3……"""
    out, i = folder / f"{stem}{suffix}", 1
    while out.exists():
        i += 1
        out = folder / f"{stem}-{i}{suffix}"
    return out


def _stamp_order(p: Path) -> tuple:
    """依時間排序 _unused 產生的檔名：「…-687.zip」在「…-687-2.zip」前面（直接比字串會反過來，因為「-」小於「.」）。"""
    m = re.fullmatch(r"(\d{8}-\d{6}-\d{3})(?:-(\d+))?", p.stem)
    return (m.group(1), int(m.group(2) or 1)) if m else (p.stem, 0)


def _stamp_text(stamp: str) -> str:
    """「20261211-143005-123」→「2026-12-11 14:30」；格式不對時原樣回傳。"""
    try:
        return datetime.strptime(stamp[:15], "%Y%m%d-%H%M%S").strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return stamp


def _world_files(wd: Path) -> list[Path]:
    """世界資料夾裡遊戲或工坊認得的檔案（備份、匯出、匯入都只處理這些）。"""
    return [p for p in sorted(wd.iterdir()) if p.is_file() and known_file(p.name)]


def world_list(data_dir: Path) -> list[dict]:
    """工坊首頁的世界清單：{id, name, description, scenarios: [名稱], characters, locations, modified}。"""
    out = []
    for wfile in sorted(worlds_dir(data_dir).glob("*/world.json")):
        wd = wfile.parent
        w = _read_quiet(wfile)
        w = w if isinstance(w, dict) else {}
        files = _world_files(wd)
        kinds = [classify_file(p.name) for p in files if classify_file(p.name)]
        mtime = max((p.stat().st_mtime for p in files), default=wfile.stat().st_mtime)
        out.append({"id": wd.name, "name": _name_of(wfile, wd.name), "description": str(w.get("description") or ""),
                    "scenarios": [_name_of(f) for _, f in scenario_files(wd)],
                    "characters": sum(1 for k in kinds if k["kind"] == "character" and not k.get("scenario")),
                    "locations": sum(1 for k in kinds if k["kind"] == "location" and not k.get("scenario")),
                    "modified": datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M")})
    return out


def _world_names(data_dir: Path) -> set[str]:
    return {_name_of(f, f.parent.name) for f in worlds_dir(data_dir).glob("*/world.json")}


def _free_id(data_dir: Path, wid: str) -> str:
    """wid 已被使用時改成 wid_2、wid_3……"""
    out, i = wid, 1
    while (worlds_dir(data_dir) / out).exists():
        i += 1
        out = f"{wid}_{i}"
    return out


def _free_name(data_dir: Path, name: str) -> str:
    """name 已被別的世界使用時改成「name（2）」……"""
    used = _world_names(data_dir)
    out, i = name, 1
    while out in used:
        i += 1
        out = f"{name}（{i}）"
    return out


def rename_world(data_dir: Path, world: str, name: str) -> None:
    """只改顯示的名稱；ID（資料夾名稱、存檔裡記的世界）不變。"""
    name = str(name or "").strip()
    if not name:
        raise WorkshopError("請輸入世界名稱")
    _rename(world_dir(data_dir, world) / "world.json", name)


def delete_world(data_dir: Path, world: str) -> str:
    """把世界搬到回收桶，回傳回收桶裡的項目名稱。"""
    src = world_dir(data_dir, world)
    dst = _unused(trash_dir(data_dir), f"{world}__{_stamp()}")
    trash_dir(data_dir).mkdir(parents=True, exist_ok=True)
    shutil.move(str(src), str(dst))
    _move_backups(data_dir, world, dst.name)   # 備份跟著世界走：同 ID 的新世界不會和它共用、輪替掉它的備份
    return dst.name


def _move_backups(data_dir: Path, old: str, new: str) -> None:
    """data\\backups\\<old> 改名成 <new>（世界進出回收桶時）；目標已經存在時不動。"""
    src, dst = backups_dir(data_dir, old), backups_dir(data_dir, new)
    if src.is_dir() and not dst.exists():
        try:
            src.rename(dst)
        except OSError:   # 備份只是保險：搬不動不影響刪除或還原
            pass


def _trash_entry(data_dir: Path, entry: str) -> Path:
    entry = str(entry or "")
    p = trash_dir(data_dir) / entry
    if not entry or "/" in entry or "\\" in entry or entry.startswith(".") or not (p / "world.json").is_file():
        raise WorkshopError("回收桶裡沒有這個世界")
    return p


def trash_list(data_dir: Path) -> list[dict]:
    """回收桶：{entry, id, name, deleted}，最近刪除的在前。"""
    out = []
    d = trash_dir(data_dir)
    for p in sorted(d.glob("*/world.json") if d.is_dir() else [], key=lambda f: f.parent.name.rsplit("__", 1)[-1],
                    reverse=True):
        wid, _, stamp = p.parent.name.rpartition("__")
        out.append({"entry": p.parent.name, "id": wid or p.parent.name, "name": _name_of(p, wid),
                    "deleted": _stamp_text(stamp)})
    return out


def restore_world(data_dir: Path, entry: str) -> str:
    """從回收桶還原；原本的 ID 已被別的世界使用時自動改 ID。回傳還原後的世界 ID。"""
    src = _trash_entry(data_dir, entry)
    wid = src.name.rpartition("__")[0] or src.name
    wid = _free_id(data_dir, wid if is_id(wid) else "world")
    name = _name_of(src / "world.json", wid)
    new_name = _free_name(data_dir, name)   # 刪除後又建了同名的世界：還原的改成「名稱（2）」
    shutil.move(str(src), str(worlds_dir(data_dir) / wid))
    if new_name != name:
        _rename(worlds_dir(data_dir) / wid / "world.json", new_name)
    _move_backups(data_dir, src.name, wid)
    return wid


def purge_trash(data_dir: Path, entry: str) -> None:
    shutil.rmtree(_trash_entry(data_dir, entry))
    shutil.rmtree(backups_dir(data_dir, entry), ignore_errors=True)   # 永久刪除：它的備份一起刪


def _zip_world(wd: Path, out: Path, folder: str) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        for p in _world_files(wd):
            z.write(p, f"{folder}/{p.name}")
    appinfo.replace_file(tmp, out)


def backup_world(data_dir: Path, world: str) -> Path:
    """把世界打包到 data\\backups\\<世界ID>\\<時間>.zip，只留最新的 BACKUP_KEEP 份。"""
    wd = world_dir(data_dir, world)
    d = backups_dir(data_dir, world)
    out = _unused(d, _stamp(), ".zip")
    _zip_world(wd, out, world)
    for old in sorted(d.glob("*.zip"), key=_stamp_order)[:-BACKUP_KEEP]:
        old.unlink(missing_ok=True)
    return out


def _safe_file_name(name: str) -> str:
    return re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", name).strip(" .") or "world"


def export_world(data_dir: Path, world: str, out_dir: Path) -> Path:
    """匯出成 out_dir\\<世界名稱>.zip（同名時加上（2）……）。"""
    wd = world_dir(data_dir, world)
    base = _safe_file_name(_name_of(wd / "world.json", world))
    out, i = out_dir / f"{base}.zip", 1
    while out.exists():
        i += 1
        out = out_dir / f"{base}（{i}）.zip"
    _zip_world(wd, out, world)
    return out


WORLD_CARD = "lorebox-world"   # 世界卡（0.14.0）：一個 .lorebox.json 檔，{format, version, name, files: {檔名: 內容}}


def export_world_card(data_dir: Path, world: str, out_dir: Path) -> Path:
    """匯出成 out_dir\\<世界名稱>.lorebox.json（同名時加上（2）……）：單一檔案，方便分享。"""
    wd = world_dir(data_dir, world)
    name = _name_of(wd / "world.json", world)
    base = _safe_file_name(name)
    out, i = out_dir / f"{base}.lorebox.json", 1
    while out.exists():
        i += 1
        out = out_dir / f"{base}（{i}）.lorebox.json"
    files = {p.name: _read(p) for p in _world_files(wd)}
    out_dir.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"format": WORLD_CARD, "version": 1, "name": name, "files": files},
                              ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def _read_world_card(p: Path) -> tuple[dict, list[str]]:
    """世界卡 → ({檔名: bytes}, 略過的檔名)。"""
    if p.stat().st_size > IMPORT_MAX_TOTAL:
        raise WorkshopError("檔案太大，不像是 LoreBox 的世界卡")
    try:
        data = json.loads(p.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        raise WorkshopError("世界卡格式錯誤（不是 JSON）") from None
    if not (isinstance(data, dict) and data.get("format") == WORLD_CARD and isinstance(data.get("files"), dict)):
        raise WorkshopError("這不是 LoreBox 的世界卡")
    files, skipped = {}, []
    for name, content in data["files"].items():
        if not isinstance(name, str) or "/" in name or "\\" in name or not known_file(name):
            skipped.append(str(name))
            continue
        files[name] = json.dumps(content, ensure_ascii=False, indent=1).encode("utf-8")
    if "world.json" not in files:
        raise WorkshopError("世界卡裡沒有 world.json")
    return files, skipped


def import_world(data_dir: Path, path) -> dict:
    """匯入 zip（export_world 匯出的，或直接把世界的檔案壓成 zip）或世界卡（.lorebox.json）：
    只取遊戲認得的檔名；ID 或名稱和現有的世界重複時自動改。回傳 {world, name, skipped: [略過的檔名]}。"""
    p = Path(str(path or "").strip().strip('"'))
    if not p.is_file():
        raise WorkshopError(f"找不到檔案：{p}")
    if p.suffix.lower() == ".json":
        files, skipped = _read_world_card(p)
        return _install_world(data_dir, files, "", skipped)
    try:
        z = zipfile.ZipFile(p)
    except (zipfile.BadZipFile, OSError):
        raise WorkshopError("這不是 zip 壓縮檔，或檔案已損毀") from None
    with z:
        infos = [i for i in z.infolist() if not i.is_dir()]
        for i in infos:   # Windows 檔案總管壓縮的 zip 沒有標 UTF-8：中文檔名是本機編碼（Big5 等），Python 當成 cp437 讀
            if not i.flag_bits & 0x800:
                raw = i.filename.encode("cp437", errors="replace")
                for codec in ("utf-8", "cp950", "gbk"):
                    try:
                        i.filename = raw.decode(codec)
                        break
                    except UnicodeDecodeError:
                        continue
        roots = sorted({i.filename[:-len("world.json")] for i in infos
                        if i.filename == "world.json" or i.filename.endswith("/world.json")}, key=len)
        if not roots:
            raise WorkshopError("壓縮檔裡找不到 world.json（不是 LoreBox 的世界）")
        prefix = roots[0]
        files, skipped, total = {}, [], 0
        for i in infos:
            if not i.filename.startswith(prefix):
                continue
            name = i.filename[len(prefix):]
            if "/" in name or not known_file(name):
                skipped.append(name)
                continue
            total += i.file_size
            if i.file_size > IMPORT_MAX_FILE or total > IMPORT_MAX_TOTAL:
                raise WorkshopError("壓縮檔裡的檔案太大，不像是 LoreBox 的世界")
            files[name] = z.read(i)
    return _install_world(data_dir, files, prefix.rstrip("/").rsplit("/", 1)[-1], skipped)


def _install_world(data_dir: Path, files: dict, folder: str, skipped: list[str]) -> dict:
    """匯入的檔案（{檔名: bytes}）寫成新世界；folder 是原本的資料夾名稱（當 ID 的候選）。"""
    try:
        world = json.loads(files["world.json"].decode("utf-8-sig"))
        if not isinstance(world, dict):
            raise ValueError
    except ValueError:
        raise WorkshopError("world.json 格式錯誤") from None
    name = str(world.get("name") or "").strip() or "匯入的世界"
    wid = _free_id(data_dir, folder if is_id(folder) else (make_id(name) or "world"))
    new_name = _free_name(data_dir, name)
    if new_name != name:
        world["name"] = new_name
        files["world.json"] = None
    tmp = _unused(data_dir, f".import_{_stamp()}")   # 不放在 worlds 底下：寫到一半時不會被當成世界列出來
    tmp.mkdir(parents=True)
    try:
        for fn, raw in files.items():
            if raw is None:
                write_json(tmp / fn, world)
            else:
                (tmp / fn).write_bytes(raw)
        tmp.rename(worlds_dir(data_dir) / wid)
    except OSError:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return {"world": wid, "name": new_name, "skipped": skipped}


def copy_world(data_dir: Path, src: str, dst: str) -> None:
    """測試用：複製整個世界資料夾。"""
    shutil.copytree(world_dir(data_dir, src), worlds_dir(data_dir) / dst)
