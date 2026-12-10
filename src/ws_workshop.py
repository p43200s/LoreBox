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
from pathlib import Path

from game_scenario import (WORLD_LISTS, classify_file, file_name, is_id, is_scenario_id, load_scenario, make_id,
                           scenario_files, scenario_warnings)

ENTITY_KINDS = ("character", "location")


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
    """rel 是否為允許的檔名；回傳 classify_file 的結果。不允許時丟 WorkshopError。"""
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
    tmp.replace(path)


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


def _is_minor(p: Path) -> bool:
    try:
        obj = json.loads(p.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return False
    return isinstance(obj, dict) and obj.get("minor") is True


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
            if kind == "character":
                item["minor"] = _is_minor(p)
            out.append(item)
    return out


# === 清單 ===

def tree(data_dir: Path) -> list[dict]:
    """所有世界：名稱、人物、地點、劇本（含劇本專屬人物與地點）。每一項都附上檔名（path），前端不必自己組。"""
    out = []
    for wfile in sorted(worlds_dir(data_dir).glob("*/world.json")):
        wd = wfile.parent
        scens = []
        for sid, sfile in scenario_files(wd):
            scens.append({"id": sid, "name": _name_of(sfile), "path": sfile.name,
                          "files": {k: file_name(k, sid) for k in ("relations", "events", "actions", "items", "keywords")},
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
    if info["kind"] in ("world", "scenario") or entity:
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


def delete(data_dir: Path, world: str, rel: str) -> None:
    p, info = _resolve(data_dir, world, rel)
    if info["kind"] not in ENTITY_KINDS:
        raise WorkshopError(f"這種檔案不能刪除：{rel}")
    if not p.is_file():
        raise WorkshopError(f"找不到檔案：{rel}")
    p.unlink()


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
                 "關鍵字": ("keywords", None), "秘密": ("keywords", None), "結局": ("scenario", "endings")}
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
    for sc in scens:
        found: list[str] = []
        for msg in _load_errors(data_dir, f"{world}.{sc['id']}", warnings=found):
            add(msg, sc["id"])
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


BLANK_WORLD = {
    "name": "",
    "description": "",
    "world": "（在這裡描述世界觀：時代、地點、風土人情。每回合都會給說書人。）",
    "narrator_style": "（說書人的口氣與文風）",
    "calendar": {"time_slots": ["清晨", "上午", "午後", "黃昏", "夜晚"]},
    "sheet": {
        "desc": [{"name": "身分性格", "multiline": True}, {"name": "外貌", "multiline": True}],
        "status": [{"name": "體力", "min": 0, "max": 100, "init": 80}],
        "attrs": [{"name": "魅力", "min": 0, "max": 100, "init": 50}],
        "relation": [{"name": "好感", "min": -50, "max": 100, "init": 0,
                      "tiers": [[-50, "厭惡"], [0, "陌生"], [20, "友善"], [50, "親近"]]}],
    },
}
BLANK_ACTIONS = [   # 前往、檢視、等待等是內建行動，不必寫
    {"name": "閒聊", "hint": "和對方隨意聊天、問候、打聽消息", "target": "npc",
     "effects": {"npc.好感": "rand(1, 3)"}, "fact": "{player.name}與{npc.name}閒聊了一陣"},
]


def create_world(data_dir: Path, name: str, wid: str = "", copy_from: str | None = None) -> str:
    """新建世界：複製現有世界，或用最小範本（一個地點、一位人物、一個行動、一個劇本）。回傳世界 ID。"""
    wid = _id_for(name, wid, "世界")
    dst = worlds_dir(data_dir) / wid
    if dst.exists():
        raise WorkshopError(f"已經有 ID 為「{wid}」的世界")
    if copy_from:
        shutil.copytree(world_dir(data_dir, copy_from), dst)
        _rename(dst / "world.json", name.strip())
        return wid
    write_json(dst / "world.json", {**BLANK_WORLD, "name": name.strip()})
    write_json(dst / "loc_住處.json", {"name": "住處", "indoor": True, "desc": "（地點描述）"})
    write_json(dst / "chr_主角.json", {"name": "主角", "gender": "", "age": 20, "desc": {"身分性格": "（身分性格）"}})
    write_json(dst / "actions.json", BLANK_ACTIONS)
    create_scenario(data_dir, wid, "第一章")
    return wid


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
        for p in sorted(root.glob(f"scn_{copy_from}*.json")):   # 劇本檔與所有 scn_<劇本>__ 開頭的檔案
            info = classify_file(p.name)
            if info and info.get("scenario") == copy_from:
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


def copy_world(data_dir: Path, src: str, dst: str) -> None:
    """測試用：複製整個世界資料夾。"""
    shutil.copytree(world_dir(data_dir, src), worlds_dir(data_dir) / dst)
