"""設定檔：data\\config.json 的重建與預設值合併、環境設定欄位的檢查與寫回、模型欄位（含外部檔案）、介面設定。"""
import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # 用 -I 執行時也找得到 _paths
import _paths  # noqa: E402
import sys_appinfo as appinfo  # noqa: E402
import sys_config as configfile  # noqa: E402
import eng_models as models  # noqa: E402


class AppInfoTests(unittest.TestCase):
    def test_replace_file_retries_while_target_open(self):
        """Windows 上目標檔被別的程式開著時，暫存檔取代會被拒絕：replace_file 短暫重試，對方關檔後就成功。"""
        import threading
        d = _paths.temp_dir(self)
        dest, tmp = d / "a.json", d / "a.json.tmp"
        dest.write_text("舊", encoding="utf-8")
        tmp.write_text("新", encoding="utf-8")
        f = open(dest, encoding="utf-8")   # Python 開檔不允許別人刪除或取代（Windows）
        threading.Timer(0.3, f.close).start()
        appinfo.replace_file(tmp, dest)
        self.assertEqual(appinfo.read_text(dest), "新")
        self.assertFalse(tmp.exists())

    def test_name_and_version_from_app_json(self):
        info = json.loads((_paths.SRC / "app.json").read_text(encoding="utf-8-sig"))
        self.assertEqual((appinfo.NAME, appinfo.VERSION), (info["name"], info["version"]))
        self.assertEqual(appinfo.TITLE, f"{info['name']} V{info['version']}")

    def test_ensure_file(self):
        d = _paths.temp_dir(self)
        default = {"a": 1}
        p = d / "cfg.json"
        self.assertEqual(appinfo.ensure_file(p, default), "created")
        self.assertEqual(appinfo.ensure_file(p, default), "ok")
        p.write_text("{ broken", encoding="utf-8")
        self.assertEqual(appinfo.ensure_file(p, default), "repaired")
        self.assertEqual(json.loads(p.read_text(encoding="utf-8")), {"a": 1})
        self.assertEqual(len(list(d.glob("cfg.json.bad-*"))), 1)   # 損毀的原檔改名保留

    def test_merge_defaults(self):
        d = _paths.temp_dir(self)
        p = d / "cfg.json"
        p.write_text('{"server": {"port": 9999}, "extra": true}', encoding="utf-8")
        cfg = appinfo.load_config(p)
        self.assertEqual(cfg["server"]["port"], 9999)                 # 玩家的值不被覆蓋
        self.assertIn("ctx_size", cfg["server"])                       # 缺的鍵補上預設值
        self.assertTrue(cfg["extra"])
        self.assertIn("game", cfg)

    def test_short_path(self):
        self.assertEqual(appinfo.short_path(appinfo.ROOT / "bin"), f"..\\{appinfo.ROOT.name}\\bin")

    def test_layout(self):
        """src 只有一層；路徑都在 sys_appinfo。"""
        self.assertEqual(appinfo.SRC, _paths.SRC)
        self.assertEqual(appinfo.WEB, appinfo.SRC)
        self.assertEqual((appinfo.CACHE.name, appinfo.LOGS.name), ("_cache", "_logs"))
        self.assertEqual([p.name for p in appinfo.SRC.iterdir() if p.is_dir() and p.name != "__pycache__"], [])
        prefixes = ("sys_", "eng_", "game_", "ws_", "web_", "default_", "tool_", "doc_", "tpl_")
        for p in appinfo.SRC.iterdir():
            if p.is_file():
                with self.subTest(file=p.name):
                    self.assertTrue(p.name in ("app.py", "main.py", "app.json") or p.name.startswith(prefixes))

    def test_clear_temp(self):
        d = _paths.temp_dir(self) / "temp"
        (d / "sub").mkdir(parents=True)
        (d / "sub" / "a.txt").write_text("x")
        (d / "b.txt").write_text("x")
        with mock.patch.object(appinfo, "TEMP", d):
            appinfo.clear_temp()
        self.assertTrue(d.is_dir())
        self.assertEqual(list(d.iterdir()), [])

    def test_no_old_catalog(self):
        self.assertFalse(hasattr(appinfo, "CATALOG"))
        self.assertTrue(appinfo.DEFAULT_CATALOG.is_file())


class FieldTests(unittest.TestCase):
    def setUp(self):
        d = _paths.temp_dir(self)
        self.bin = d / "bin"
        (self.bin / "models").mkdir(parents=True)
        (self.bin / "models" / "a.gguf").write_bytes(b"x")
        self.user = d / "models_user.json"
        p = mock.patch.object(appinfo, "USER_MODELS", self.user)
        p.start()
        self.addCleanup(p.stop)
        self.cfg = appinfo.default_config()

    def test_defaults_match_config(self):
        """設定畫面的「預設值」和 config.json 的預設內容一致（玩家實際拿到的就是預設值）。"""
        for f in configfile.FIELDS:
            if "default" in f:
                self.assertEqual(configfile.get_path(self.cfg, f["key"], None), f["default"], f["key"])

    def test_coerce(self):
        self.assertEqual(configfile.coerce("server.ctx_size", "8192", self.bin), 8192)
        self.assertIs(configfile.coerce("game.show_chance", True, self.bin), True)
        bad = [("server.ctx_size", 10), ("server.ctx_size", "abc"), ("server.ctx_size", 2048.5),
               ("game.show_chance", "yes"), ("game.nsfw", True), ("server.kv_cache_quant", "q3"), ("no.such.key", 1),
               ("server.model", "missing.gguf")]
        for k, v in bad:
            with self.subTest(k=k, v=v), self.assertRaises(ValueError):
                configfile.coerce(k, v, self.bin)

    def test_model_field_includes_outside_file(self):
        outside = _paths.temp_dir(self) / "外部.gguf"
        outside.write_bytes(b"x")
        self.assertEqual(configfile.coerce("server.model", "a.gguf", self.bin), "a.gguf")
        with self.assertRaises(ValueError):
            configfile.coerce("server.model", "外部.gguf", self.bin)
        models.add_link(self.bin, outside.resolve(), "", "")
        self.assertEqual(configfile.coerce("server.model", "外部.gguf", self.bin), "外部.gguf")
        opts = next(f for f in configfile.describe(self.cfg, self.bin)["fields"] if f["key"] == "server.model")["options"]
        self.assertIn("外部.gguf", [o[0] for o in opts])

    def test_apply_rules(self):
        with self.assertRaises(ValueError):   # KV 快取量化需要 Flash Attention
            configfile.apply(self.cfg, {"server.kv_cache_quant": "q8_0", "server.flash_attn": False}, self.bin)
        before = json.dumps(self.cfg, sort_keys=True)
        with self.assertRaises(ValueError):   # 一項不合法就全部不改
            configfile.apply(self.cfg, {"server.ctx_size": 8192, "game.show_chance": "x"}, self.bin)
        self.assertEqual(json.dumps(self.cfg, sort_keys=True), before)
        changed = configfile.apply(self.cfg, {"server.ctx_size": 8192}, self.bin)
        self.assertEqual(self.cfg["server"]["ctx_size"], 8192)
        self.assertIn("server.ctx_size", changed)

    def test_save_keeps_other_keys(self):
        p = _paths.temp_dir(self) / "config.json"
        p.write_text('{"server": {"ctx_size": 4096, "custom": 1}, "mine": "keep"}', encoding="utf-8")
        configfile.save(p, {"server.ctx_size": 8192}, self.bin)
        raw = p.read_bytes()
        self.assertFalse(raw.startswith(b"\xef\xbb\xbf"))   # 無 BOM
        disk = json.loads(raw)
        self.assertEqual(disk["server"], {"ctx_size": 8192, "custom": 1})
        self.assertEqual(disk["mine"], "keep")

    def test_restart_fields(self):
        running = configfile.snapshot(self.cfg["server"])
        self.assertEqual(configfile.restart_fields(running, self.cfg), [])
        self.cfg["server"]["ctx_size"] = 4096 if running.get("ctx_size") != 4096 else 8192
        self.assertEqual(len(configfile.restart_fields(running, self.cfg)), 1)

    def test_presets_are_valid(self):
        default_files = {m["file"] for m in models.load_default()}
        for p in configfile.PRESETS:
            with self.subTest(preset=p["id"]):
                for k, v in p["values"].items():
                    configfile.coerce(k, v, self.bin)
                self.assertTrue(set(p["models"]) <= default_files, "建議模型必須在預設清單裡")

    def test_ui_style(self):
        cfg = {**self.cfg, "ui": {"theme": "dark", "font_size": 21, "story_font_size": 21}}
        st = configfile.ui_style(cfg)
        self.assertEqual(st["theme"], "dark")
        self.assertTrue(st["vars"])


@unittest.skipUnless(os.name == "nt", "批次檔只在 Windows 測")
class BatchTests(unittest.TestCase):
    def test_ensure_python_accepts_existing(self):
        """bin\\python 可用時不重新下載——cmd 開啟延遲展開（/v:on）時也一樣（0.2.0 前的檢查含 !，會被誤判）。"""
        import subprocess
        bat = _paths.SRC / "tool_ensure_python.bat"
        env = {**os.environ, "LOREBOX_PY_URL": "http://127.0.0.1:9/none.zip"}   # 萬一誤判要下載，也只會失敗、不會真的下載
        for flag in ("/v:off", "/v:on"):
            with self.subTest(flag=flag):
                r = subprocess.run(["cmd", flag, "/c", str(bat)], capture_output=True, env=env, timeout=60)
                self.assertEqual(r.returncode, 0, r.stdout.decode("utf-8", errors="replace"))
                self.assertNotIn("無法使用", r.stdout.decode("utf-8", errors="replace"))

    def test_batch_file_format(self):
        """批次檔必須 CRLF、UTF-8 無 BOM，REM 註解只用英文。"""
        for p in [_paths.ROOT / "start.bat", *_paths.SRC.glob("*.bat")]:
            with self.subTest(file=p.name):
                raw = p.read_bytes()
                self.assertFalse(raw.startswith(b"\xef\xbb\xbf"))
                self.assertNotIn(b"\n", raw.replace(b"\r\n", b""))
                self.assertNotIn(b"!", raw, "cmd 開啟延遲展開時會吃掉驚嘆號")
                for line in raw.decode("utf-8").splitlines():
                    if line.strip().upper().startswith("REM"):
                        self.assertTrue(line.isascii(), line)


class DefaultCatalogTests(unittest.TestCase):
    def test_default_catalog_fields(self):
        rows = models.load_default()
        self.assertTrue(rows)
        files = [m["file"] for m in rows]
        self.assertEqual(len(files), len(set(files)), "檔名不能重複")
        for m in rows:
            with self.subTest(file=m["file"]):
                self.assertTrue(m["url"].startswith("https://") and m["url"].endswith("/" + m["file"]))
                for k, t in (("name", str), ("family", str), ("size_gb", (int, float)), ("vram_min", (int, float)),
                             ("uncensored", bool), ("thinking", bool)):
                    self.assertIsInstance(m.get(k), t, k)


if __name__ == "__main__":
    unittest.main()
