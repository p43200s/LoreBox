"""測試共用的路徑與小工具。所有測試都從這裡找 src、data、bin；資料夾結構改變時只改這個檔案。

用法：每個測試檔開頭 `import _paths`（會把 src 加進 sys.path、把輸出改成 UTF-8）。
暫存檔放在遊戲資料夾的 _cache\\tests（沙盒原則；不用 _cache\\temp，因為網頁版啟動時會清空它），
測試結束自動刪除。輸出與截圖在 _logs\\tests。

測試直接使用玩家的 data\\（DATA）與範例世界 data\\worlds\\赤焰龍谷（WORLD／SID）：
- 存檔、匯出寫進 data\\ 沒關係（使用者同意），但 data\\saves 與 data\\legacy 會在匯入時備份、
  整個測試程序結束時還原，伺服器測試的自動存檔不會蓋掉玩家的進度。
- 世界檔絕不在原地修改：要改世界的測試用 copy_data() 另建一份暫存的 data。
- 開始前 run_tests 先跑 test_world（測試對赤焰龍谷的假設），世界被改過時一次列出所有不符的地方。
"""
from __future__ import annotations

import atexit
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
DATA = ROOT / "data"                   # 玩家的 data\
BIN = ROOT / "bin"
WEB = SRC                              # 網頁檔（web_*）也在 src
PYTHON = BIN / "python" / "python.exe"
TEMP = ROOT / "_cache" / "tests"
OUT = ROOT / "_logs" / "tests"         # 測試產生的檔案（截圖、輸出紀錄）
TESTS = Path(__file__).resolve().parent
WORLD = "赤焰龍谷"
SID = f"{WORLD}.集結啟程"          # 第一章（測試的主劇本）
SID2 = f"{WORLD}.屠龍遠征"         # 第二章（接續第一章）
# 內建的三個範例世界（0.11.2 起都納入專案、都有範本）：test_examples 對每一個做通用檢查，不依賴內容細節
WORLD_XIAN, WORLD_SCHOOL = "太虛仙途", "星見學園"
EXAMPLES = (WORLD, WORLD_XIAN, WORLD_SCHOOL)
PROTECTED = ("saves", "legacy", "backups", "trash", "cards", "gallery")   # 測試期間會被寫入、結束時還原的玩家資料夾

if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))
# 連線 API 的金鑰檔改到測試的暫存資料夾（子程序的伺服器測試也繼承），測試絕不碰玩家的 data\secrets.json
import os  # noqa: E402
os.environ["LOREBOX_SECRETS"] = str(TEMP / "secrets.json")
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")   # 主控台是 cp950 時印 ✓ 不會出錯
    except AttributeError:
        pass


def temp_dir(test=None, prefix: str = "lbtest_") -> Path:
    """建立暫存資料夾；給了 unittest 的 test 時，測試結束自動刪除。"""
    TEMP.mkdir(parents=True, exist_ok=True)
    d = Path(tempfile.mkdtemp(prefix=prefix, dir=TEMP))
    if test is not None:
        test.addCleanup(shutil.rmtree, d, True)
    return d


def world_count() -> int:
    """玩家 data\\worlds 裡的世界數（玩家可能自己加了世界，畫面上的世界卡片數不一定是 1）。"""
    return sum(1 for d in (DATA / "worlds").iterdir() if (d / "world.json").is_file())


def copy_data(test=None) -> Path:
    """複製一份只含赤焰龍谷、沒有存檔的 data，讓測試可以任意修改世界。"""
    d = temp_dir(test, "lbdata_")
    shutil.copytree(DATA / "worlds" / WORLD, d / "worlds" / WORLD)
    (d / "saves").mkdir()
    return d


def _protect_player_files() -> None:
    """備份 data\\saves、data\\legacy，程序結束時還原（測試新增的檔案一併清掉）。
    測試被強制中止時不會還原：備份留在 _cache\\tests\\lbbackup_*，可手動複製回去。
    同時只能有一個測試程序：兩個重疊時，後開始的會把先開始那個的測試資料當成玩家資料備份、結束時還原回去，
    玩家真正的存檔就被蓋掉了（2026-12-11 發生過）。所以先鎖住 _cache\\tests\\player_files.lock，鎖不到就結束。"""
    global _LOCK
    import sys_appinfo as appinfo
    TEMP.mkdir(parents=True, exist_ok=True)
    _LOCK = appinfo.InstanceLock(TEMP / "player_files.json")
    if not _LOCK.acquire():
        sys.exit("另一個測試程序正在執行（它會備份並還原 data\\saves 等玩家資料），同時跑會蓋掉玩家的存檔。"
                 "請等它結束再執行。")
    backup = temp_dir(None, "lbbackup_")
    for name in PROTECTED:
        if (DATA / name).is_dir():
            shutil.copytree(DATA / name, backup / name)
            # 測試從空的存檔與傳承開始，結果不受玩家目前的進度影響（結束時整個還原）
            shutil.rmtree(DATA / name, ignore_errors=True)
            (DATA / name).mkdir()

    def restore():
        for name in PROTECTED:
            shutil.rmtree(DATA / name, ignore_errors=True)
            if (backup / name).is_dir():
                shutil.copytree(backup / name, DATA / name)
        shutil.rmtree(backup, ignore_errors=True)
    atexit.register(restore)


_LOCK = None
_protect_player_files()
