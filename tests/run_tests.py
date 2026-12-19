"""一鍵執行測試。

    bin\\python\\python.exe -I -B tests\\run_tests.py            單元測試＋伺服器 API＋離線命令列腳本（不需要模型，約 10 秒）
    bin\\python\\python.exe -I -B tests\\run_tests.py --ui       再加上無頭瀏覽器點擊實測（截圖在 _logs\\tests\\ui_shots）
    bin\\python\\python.exe -I -B tests\\run_tests.py --model    再加上載入真正模型的冒煙測試（需要 bin\\models 的模型，數分鐘）

    加 --failfast：第一個失敗就停下（只想快速知道有沒有壞時用）

最先檢查「測試對範例世界赤焰龍谷的假設」（test_world）：不符時列出所有不符的地方，其他測試不跑，
先決定是改回世界還是更新測試。結束碼：全部通過為 0。輸出紀錄在 _logs\\tests\\。
"""
import argparse
import os
import subprocess
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # 用 -I 執行時也找得到 _paths
import _paths  # noqa: E402

UNIT = ["test_format", "test_rules", "test_engine", "test_combat", "test_trade_quests", "test_create", "test_novel", "test_calendar", "test_v015", "test_narrative", "test_custom", "test_sheet", "test_examples", "test_fuzz", "test_memory_workshop", "test_config", "test_models", "test_server"]


def run_unittests(names: list[str], failfast: bool = False) -> bool:
    suite = unittest.defaultTestLoader.loadTestsFromNames(names)
    return unittest.TextTestRunner(verbosity=1, failfast=failfast).run(suite).wasSuccessful()


def check_world() -> bool:
    """範例世界和測試假設是否一致（在其他測試之前跑，問題一次列完）。"""
    import test_world
    problems = test_world.world_problems()
    if not problems:
        print("範例世界檢查：通過")
        return True
    print("範例世界和測試的假設不符（其他測試先不跑）：")
    for x in problems:
        print("  - " + x)
    print("世界是刻意改的 → 更新 tests\\test_world.py 的假設與箭頭後面列出的測試；不小心改壞的 → 改回世界。")
    return False


def run_offline_script() -> bool:
    """開發者主控台的離線腳本：要能跑完、沒有 Python 例外，--json 每回合輸出狀態。"""
    out = _paths.OUT / "offline_script.txt"
    r = subprocess.run([str(_paths.PYTHON), "-I", "-B", str(_paths.SRC / "main.py"), "--offline",
                        "--scenario", _paths.SID, "--json",
                        "--script", str(_paths.TESTS / "offline_script.txt")],
                       capture_output=True, timeout=120,
                       env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    text = (r.stdout + r.stderr).decode("utf-8", errors="replace")
    out.write_text(text, encoding="utf-8")
    ok = r.returncode == 0 and "Traceback" not in text and "未知指令" in text and "\nJSON {" in text   # 最後一行故意打錯指令
    print(f"離線命令列腳本：{'通過' if ok else '失敗'}（輸出：{appinfo_short(out)}）")
    if not ok:
        print(text[-2000:])
    return ok


def appinfo_short(p) -> str:
    import sys_appinfo as appinfo
    return appinfo.short_path(p)


def main() -> int:
    ap = argparse.ArgumentParser(description="執行測試")
    ap.add_argument("--ui", action="store_true", help="加上無頭瀏覽器點擊實測")
    ap.add_argument("--model", action="store_true", help="加上載入模型的冒煙測試")
    ap.add_argument("--failfast", action="store_true", help="第一個失敗就停下")
    args = ap.parse_args()
    _paths.OUT.mkdir(parents=True, exist_ok=True)
    t0 = time.monotonic()
    if not check_world():
        return 1
    results = {"單元測試與伺服器 API": run_unittests(UNIT, args.failfast)}
    if args.failfast and not results["單元測試與伺服器 API"]:
        args.ui = args.model = False
    else:
        results["離線命令列腳本"] = run_offline_script()
    if args.ui:
        results["瀏覽器實測"] = run_unittests(["web_ui"], args.failfast)
    if args.model:
        results["模型冒煙測試"] = run_unittests(["web_smoke"], args.failfast)
    print("\n=== 結果（%.0f 秒）===" % (time.monotonic() - t0))
    for k, v in results.items():
        print(f"  {'✓' if v else '✗'} {k}")
    return 0 if all(results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
