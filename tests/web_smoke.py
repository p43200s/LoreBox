"""冒煙測試（需要模型）：用玩家目前的設定（data\\config.json 的模型與參數）啟動伺服器與 llama-server，
實際玩一回合（意圖解析＋說書人串流）、重寫、撤回、產生建議，確認說書人輸出的是故事正文。

    bin\\python\\python.exe -I -B tests\\web_smoke.py

data\\saves 由 _paths 在測試開始時備份、結束時還原（玩家的進度不會被測試改掉）。
"""
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # 用 -I 執行時也找得到 _paths
import _paths  # noqa: E402
from _server import AppServer  # noqa: E402

LOAD_TIMEOUT = 600          # 大模型在小顯卡上載入可能要好幾分鐘
THINKING = ("思考過程", "核心要求", "寫作策略", "<think>")


class SmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import sys_appinfo as appinfo
        import eng_models as models
        cfg = appinfo.load_config()
        if not models.resolve(appinfo.BIN, cfg["server"]["model"]).is_file():
            raise unittest.SkipTest(f"找不到使用中的模型檔：{cfg['server']['model']}")
        _paths.OUT.mkdir(parents=True, exist_ok=True)
        cls.srv = AppServer("--port", "8794", log=_paths.OUT / "web_smoke_server.log")
        end = time.monotonic() + LOAD_TIMEOUT
        while time.monotonic() < end:
            eng = cls.srv.api("/api/state").get("engine") or {}
            if eng and eng.get("state") in ("ready", "error"):
                break
            time.sleep(2)
        cls.engine = eng

    @classmethod
    def tearDownClass(cls):
        if getattr(cls, "srv", None):
            cls.srv.stop()

    def test_1_engine_ready(self):
        self.assertEqual(self.engine.get("state"), "ready", self.engine)

    def test_2_free_text_turn(self):
        if self.engine.get("state") != "ready":
            self.skipTest("模型沒有就緒")
        t0 = time.monotonic()
        events = self.srv.api("/api/turn", {"text": "向在場的人點頭問好，閒聊兩句天氣"}, timeout=300)
        kinds = [e["type"] for e in events]
        self.assertIn("done", kinds, events[-3:])
        done = next(e for e in events if e["type"] == "done")["turn"]
        text = done.get("narration") or "".join(e.get("text", "") for e in events if e["type"] == "token")
        (_paths.OUT / "web_smoke_out.txt").write_text(f"{time.monotonic() - t0:.1f} 秒\n\n{text}", encoding="utf-8")
        self.assertGreater(len(text), 30)
        self.assertFalse(any(w in text for w in THINKING), "說書人輸出了思考過程：" + text[:200])

    def test_3_reroll_suggest_undo(self):
        if self.engine.get("state") != "ready":
            self.skipTest("模型沒有就緒")
        events = self.srv.api("/api/reroll", {}, timeout=300)
        self.assertIn("done", [e["type"] for e in events])
        sug = self.srv.api("/api/suggest", {}, timeout=300)
        self.assertTrue(sug.get("suggestions"), "沒有產生建議選項")
        self.srv.api("/api/undo", {})


if __name__ == "__main__":
    unittest.main()
