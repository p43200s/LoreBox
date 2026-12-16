"""把 data\\worlds 裡的世界做成範本 src\\tpl_<範本>.py（工坊首頁「從範本新增」會列出）。

用法（在遊戲資料夾執行）：
    bin\\python\\python.exe -I -B src\\tool_make_template.py 赤焰龍谷
    bin\\python\\python.exe -I -B src\\tool_make_template.py 赤焰龍谷 --id 我的範本 --name 範本名稱 --desc 一句說明
    bin\\python\\python.exe -I -B src\\tool_make_template.py 赤焰龍谷 --check     只檢查範本和世界是否相同
範本 ID 預設和世界 ID 相同；已有同名範本時直接更新（名稱不同、看起來是別的世界做的範本時要加 --force）。
內建的「空白世界」範本不能覆蓋。
"""
from __future__ import annotations

import argparse
import ast
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import sys_appinfo as appinfo  # noqa: E402
import ws_templates as tpl  # noqa: E402
import ws_workshop as ws  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="把世界做成範本 src\\tpl_<範本>.py")
    ap.add_argument("world", help="data\\worlds 裡的世界 ID（資料夾名稱）")
    ap.add_argument("--id", default="", help="範本 ID（預設和世界 ID 相同）")
    ap.add_argument("--name", default="", help="範本名稱（預設是世界名稱）")
    ap.add_argument("--desc", default="", help="一句說明（預設是世界的 description）")
    ap.add_argument("--check", action="store_true", help="只檢查現有範本和世界是否相同")
    ap.add_argument("--force", action="store_true", help="同 ID 的範本是別的世界做的時，仍然取代")
    a = ap.parse_args()
    wd = ws.world_dir(appinfo.DATA, a.world)
    if not (wd / "world.json").is_file():
        print(f"找不到世界：{wd}")
        return 1
    out = tpl.template_path(a.id or a.world)
    text = tpl.make_template(wd, a.name, a.desc)
    if a.check:
        same = out.is_file() and out.read_text(encoding="utf-8") == text
        print(f"{out.name}：{'和世界相同' if same else '和世界不同，請重新產生'}")
        return 0 if same else 1
    tid = out.stem[4:]
    if tid == tpl.BLANK:
        print(f"「{tpl.BLANK}」是新建世界用的內建範本，不能覆蓋；請用 --id 另取範本 ID")
        return 1
    if out.is_file() and not a.force:   # 同 ID 的範本是從別的世界做的：不要直接蓋掉
        try:
            old = tpl.load(tid).get("name")
        except ws.WorkshopError:   # 壞掉的範本：直接重新產生
            old = ast.literal_eval(text).get("name")
        new = ast.literal_eval(text).get("name")
        if old != new:
            print(f"已經有範本 {out.name}（{old}），和這個世界（{new}）不同；確定要取代請加 --force，或用 --id 另取範本 ID")
            return 1
    out.write_bytes(text.encode("utf-8"))
    tpl.load(out.stem[4:])   # 讀回來檢查一次
    print(f"已寫入 {out}（{len(text.encode('utf-8')) // 1024} KB）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
