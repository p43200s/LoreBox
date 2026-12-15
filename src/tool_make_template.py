"""把 data\\worlds 裡的世界做成範本 src\\tpl_<範本>.py（工坊首頁「從範本新增」會列出）。

用法（在遊戲資料夾執行）：
    bin\\python\\python.exe -I -B src\\tool_make_template.py 赤焰龍谷
    bin\\python\\python.exe -I -B src\\tool_make_template.py 赤焰龍谷 --id 我的範本 --name 範本名稱 --desc 一句說明
    bin\\python\\python.exe -I -B src\\tool_make_template.py 赤焰龍谷 --check     只檢查範本和世界是否相同
範本 ID 預設和世界 ID 相同；已有同名範本時直接更新。
"""
from __future__ import annotations

import argparse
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
    out.write_bytes(text.encode("utf-8"))
    tpl.load(out.stem[4:])   # 讀回來檢查一次
    print(f"已寫入 {out}（{len(text.encode('utf-8')) // 1024} KB）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
