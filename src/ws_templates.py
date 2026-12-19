"""世界範本：src\\tpl_<範本>.py。

每個範本檔是一個 Python 純資料常值（以 ast.literal_eval 讀取，不會執行任何程式碼）：
    {"name": 範本名稱, "description": 一句說明, "files": {檔名: 檔案內容（JSON 能表示的資料）}}
檔名只能是世界資料夾認得的檔案（ws_workshop.known_file）。範本由 tool_make_template.py 從現有世界產生。

從範本新增世界時同名自動改名（名稱加「（2）」，ID 從新名稱產生、仍撞到時再加「_2」），絕不覆蓋現有世界。
「空白世界」範本也是工坊「新建世界」的空白起點。
"""
from __future__ import annotations

import ast
from pathlib import Path

import sys_appinfo as appinfo
import ws_workshop as ws

TPL_DIR = appinfo.SRC
BLANK = "空白世界"


class TemplateError(ws.WorkshopError):
    pass


def template_path(tid: str, folder: Path = TPL_DIR) -> Path:
    if not ws.is_id(tid):
        raise TemplateError(f"不正確的範本 ID：{tid!r}")
    return folder / f"tpl_{tid}.py"


def load(tid: str, folder: Path = TPL_DIR) -> dict:
    """讀範本並檢查格式；不合格時丟 TemplateError。"""
    p = template_path(tid, folder)
    if not p.is_file():
        raise TemplateError(f"找不到範本：{tid}")
    try:
        data = ast.literal_eval(p.read_text(encoding="utf-8-sig"))
    except (SyntaxError, ValueError) as e:
        raise TemplateError(f"範本 {p.name} 格式錯誤：{e}") from None
    files = data.get("files") if isinstance(data, dict) else None
    if not isinstance(files, dict) or "world.json" not in files:
        raise TemplateError(f"範本 {p.name} 缺少 files 或 world.json")
    for name in files:
        if not isinstance(name, str) or "/" in name or "\\" in name or not ws.known_file(name):
            raise TemplateError(f"範本 {p.name} 有不認得的檔名：{name!r}")
    return data


def list_templates(folder: Path = TPL_DIR) -> list[dict]:
    """[{id, name, description, characters, locations, scenarios}]；格式錯誤的範本略過。空白世界排最後。"""
    out = []
    for p in sorted(folder.glob("tpl_*.py")):
        tid = p.stem[4:]
        try:
            data = load(tid, folder)
        except ws.WorkshopError:
            continue
        files = data["files"]
        count = lambda pre: sum(1 for f in files if f.startswith(pre) or (f.startswith("scn_") and f"__{pre}" in f))
        out.append({"id": tid, "name": str(data.get("name") or tid), "description": str(data.get("description") or ""),
                    "characters": count("chr_"), "locations": count("loc_"),
                    "scenarios": sum(1 for f in files if f.startswith("scn_") and "__" not in f)})
    out.sort(key=lambda t: (t["id"] == BLANK, t["id"]))
    return out


def create_world(data_dir: Path, tid: str, name: str = "", wid: str = "", folder: Path = TPL_DIR,
                 auto_rename: bool = True) -> str:
    """用範本建立新世界，回傳世界 ID。auto_rename：名稱或 ID 已被使用時自動改名（否則丟錯誤）。"""
    data = load(tid, folder)
    name = str(name or "").strip() or str(data.get("name") or tid)
    if auto_rename:
        name = ws._free_name(data_dir, name)
    wid = ws._id_for(name, wid, "世界")
    if auto_rename:
        wid = ws._free_id(data_dir, wid)
    dst = ws.worlds_dir(data_dir) / wid
    if dst.exists():
        raise ws.WorkshopError(f"已經有 ID 為「{wid}」的世界")
    dst.mkdir(parents=True)
    for fname, content in data["files"].items():
        ws.write_json(dst / fname, content)
    ws._rename(dst / "world.json", name)
    return wid


def create_from_files(data_dir: Path, files: dict, name: str) -> str:
    """用一組檔案（AI 生成世界的結果，game_worldgen.world_files）建立新世界；同名自動改名。回傳世界 ID。"""
    for fname in files:
        if not isinstance(fname, str) or "/" in fname or "\\" in fname or not ws.known_file(fname):
            raise TemplateError(f"不認得的檔名：{fname!r}")
    name = ws._free_name(data_dir, str(name or "").strip() or "新世界")
    wid = ws._free_id(data_dir, ws._id_for(name, "", "世界"))
    dst = ws.worlds_dir(data_dir) / wid
    dst.mkdir(parents=True)
    for fname, content in files.items():
        ws.write_json(dst / fname, content)
    ws._rename(dst / "world.json", name)
    return wid


def make_template(world_dir: Path, name: str = "", description: str = "") -> str:
    """把世界資料夾轉成範本檔的文字（純資料常值）。"""
    files = {}
    for p in ws._world_files(world_dir):
        files[p.name] = ws._read(p)
    world = files.get("world.json") or {}
    data = {"name": name or str(world.get("name") or world_dir.name),
            "description": description or str(world.get("description") or ""),
            "files": files}
    head = (f"# LoreBox 世界範本「{data['name']}」：由 tool_make_template.py 從世界資料夾產生。\n"
            "# 純資料（以 ast.literal_eval 讀取，不會執行）；要修改請改世界後重新產生，不要手改這個檔案。\n")
    return head + _literal(data, 0) + "\n"


def _literal(o, indent: int) -> str:
    """和 ws.dumps 相同的排版（短的寫一行），但輸出 Python 常值（True／False／None）。"""
    flat = repr(o)
    if not isinstance(o, (dict, list)) or not o or (indent and len(flat) + indent <= 100):
        return flat
    pad, inner = " " * indent, " " * (indent + 4)
    if isinstance(o, dict):
        return "{\n" + ",\n".join(f"{inner}{k!r}: {_literal(v, indent + 4)}" for k, v in o.items()) + ",\n" + pad + "}"
    return "[\n" + ",\n".join(inner + _literal(v, indent + 4) for v in o) + ",\n" + pad + "]"
