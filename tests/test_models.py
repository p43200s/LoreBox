"""模型清單（預設＋自訂＋本機檔案）、匯入電腦上的模型檔、下載與續傳、檔名檢查。不需要模型、不連外網
（下載用本機的假伺服器）。"""
import http.server
import json
import os
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # 用 -I 執行時也找得到 _paths
import _paths  # noqa: E402
import sys_appinfo as appinfo  # noqa: E402
import eng_installer as installer  # noqa: E402
import eng_models as models  # noqa: E402

DEFAULTS = [
    {"file": "small.gguf", "name": "Small", "family": "Fam", "size_gb": 3.0, "vram_min": 4, "uncensored": False,
     "url": "http://x/small.gguf"},
    {"file": "big.gguf", "name": "Big", "family": "Fam", "size_gb": 30.0, "vram_min": 32, "uncensored": True,
     "url": "http://x/big.gguf"},
]


class Env(unittest.TestCase):
    """每個測試有自己的 bin、預設清單、自訂清單。"""

    def setUp(self):
        d = _paths.temp_dir(self)
        self.bin = d / "bin"
        (self.bin / "models").mkdir(parents=True)
        self.default = d / "default.py"
        self.default.write_text("DATA = " + repr({"models": DEFAULTS}), encoding="utf-8")
        self.user = d / "data" / "models_user.json"
        self.outside = d / "elsewhere"
        self.outside.mkdir()
        for name, val in (("DEFAULT_CATALOG", self.default), ("USER_MODELS", self.user)):
            p = mock.patch.object(appinfo, name, val)
            p.start()
            self.addCleanup(p.stop)

    def gguf(self, folder: Path, name: str, size: int = 1024) -> Path:
        p = folder / name
        p.write_bytes(b"G" * size)
        return p

    def row(self, file: str) -> dict:
        return next(m for m in models.merged(self.bin, {}) if m["file"] == file)


class CatalogTests(Env):
    def test_default_only(self):
        rows = models.merged(self.bin, {})
        self.assertEqual([r["file"] for r in rows], ["small.gguf", "big.gguf"])
        self.assertTrue(all(r["source"] == "default" and not r["installed"] for r in rows))
        self.assertFalse(self.user.exists())   # 沒有自訂清單也能用，不會自動建立

    def test_local_file_not_in_list(self):
        self.gguf(self.bin / "models", "mine.gguf")
        self.gguf(self.bin / "models", "mmproj-x.gguf")   # 視覺投影檔不列出
        self.gguf(self.bin / "models", "small.gguf")
        r = self.row("mine.gguf")
        self.assertEqual(r["source"], "local")
        self.assertTrue(r["installed"])
        self.assertTrue(self.row("small.gguf")["installed"])
        self.assertNotIn("mmproj-x.gguf", [m["file"] for m in models.merged(self.bin, {})])

    def test_partial_download(self):
        (self.bin / "models" / "small.gguf.part").write_bytes(b"x" * 10)
        r = self.row("small.gguf")
        self.assertEqual(r["partial"], 10)
        self.assertFalse(r["installed"])

    def test_fits(self):
        gpu4 = {"gpus": [{"vram_gb": 4.0}]}
        self.assertTrue(models.fits({"vram_min": 4}, gpu4))
        self.assertFalse(models.fits({"vram_min": 6}, gpu4))
        self.assertTrue(models.fits({"size_gb": 2.5}, gpu4))       # 沒寫 vram_min：檔案＋1 GB
        self.assertFalse(models.fits({}, gpu4))
        cpu = {"gpus": [], "ram_gb": 16}
        self.assertTrue(models.fits({"vram_min": 32, "size_gb": 8}, cpu))
        self.assertFalse(models.fits({"size_gb": 9}, cpu))
        self.assertEqual([m["fits"] for m in models.merged(self.bin, gpu4)], [True, False])


class UserListTests(Env):
    def test_add_url_and_duplicates(self):
        models.add_url(self.bin, "http://x/new.gguf", "new.gguf", "", "desc", 2 * 1024 ** 3)
        r = self.row("new.gguf")
        self.assertEqual((r["source"], r["name"], r["size_gb"]), ("user", "new", 2.0))
        for f in ("new.gguf", "small.gguf"):
            with self.subTest(f=f), self.assertRaises(installer.InstallError):
                models.add_url(self.bin, "http://x/" + f, f, "", "", -1)
        # 寫出的檔案是合法 JSON、UTF-8 無 BOM、有說明
        raw = self.user.read_bytes()
        self.assertFalse(raw.startswith(b"\xef\xbb\xbf"))
        self.assertIn("note", json.loads(raw))

    def test_link_outside_file(self):
        p = self.gguf(self.outside, "外部 模型.gguf", 2048)   # 中文與空白的檔名也可以
        models.add_link(self.bin, models.check_local(str(p)), "外部", "")
        r = self.row("外部 模型.gguf")
        self.assertEqual(r["source"], "user")
        self.assertTrue(r["installed"])
        self.assertEqual(Path(r["path"]), p.resolve())
        self.assertEqual(models.resolve(self.bin, "外部 模型.gguf"), p.resolve())
        self.assertIn("外部 模型.gguf", [m["name"] for m in models.available(self.bin)])
        p.unlink()   # 檔案被搬走：仍在清單上，標示找不到
        r = self.row("外部 模型.gguf")
        self.assertTrue(r["missing"])
        self.assertFalse(r["installed"])
        self.assertNotIn("外部 模型.gguf", [m["name"] for m in models.available(self.bin)])

    def test_link_default_model_elsewhere(self):
        """已經在別處下載好預設清單裡的模型：連結到那個檔案，不另外多一筆。"""
        p = self.gguf(self.outside, "small.gguf")
        models.add_link(self.bin, models.check_local(str(p)), "", "")
        rows = [m for m in models.merged(self.bin, {}) if m["file"] == "small.gguf"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["source"], "default")
        self.assertTrue(rows[0]["installed"])
        self.assertEqual(models.resolve(self.bin, "small.gguf"), p.resolve())
        models.remove("small.gguf")   # 取消連結
        self.assertFalse(self.row("small.gguf")["installed"])
        self.assertEqual(models.resolve(self.bin, "small.gguf"), self.bin / "models" / "small.gguf")

    def test_link_conflicts_with_local_file(self):
        self.gguf(self.bin / "models", "same.gguf")
        p = self.gguf(self.outside, "same.gguf")
        with self.assertRaises(installer.InstallError):
            models.add_link(self.bin, models.check_local(str(p)), "", "")

    def test_file_already_in_models_dir(self):
        p = self.gguf(self.bin / "models", "mine.gguf")
        models.add_link(self.bin, models.check_local(str(p)), "我的模型", "")
        r = self.row("mine.gguf")
        self.assertEqual((r["source"], r["name"], r["path"]), ("user", "我的模型", ""))
        p2 = self.gguf(self.bin / "models", "small.gguf")
        with self.assertRaises(installer.InstallError):   # 預設模型的檔案本來就能用
            models.add_link(self.bin, models.check_local(str(p2)), "", "")

    def test_check_local(self):
        for bad in ("relative.gguf", str(self.outside / "missing.gguf")):
            with self.subTest(bad=bad), self.assertRaises(installer.InstallError):
                models.check_local(bad)
        txt = self.outside / "a.txt"
        txt.write_text("x")
        mm = self.gguf(self.outside, "mmproj-a.gguf")
        for bad in (txt, mm):
            with self.subTest(bad=bad), self.assertRaises(installer.InstallError):
                models.check_local(str(bad))
        ok = self.gguf(self.outside, "ok.gguf")
        self.assertEqual(models.check_local(f'"{ok}"'), ok.resolve())   # 從檔案總管複製的路徑帶引號

    def test_edit_and_remove(self):
        models.add_url(self.bin, "http://x/new.gguf", "new.gguf", "N", "", -1)
        models.edit("new.gguf", {"name": "新名稱", "family": "Fam", "vram_min": "6", "uncensored": True, "desc": ""},
                    self.bin)
        r = self.row("new.gguf")
        self.assertEqual((r["name"], r["family"], r["vram_min"], r["uncensored"]), ("新名稱", "Fam", 6, True))
        self.assertNotIn("desc", r)
        with self.assertRaises(installer.InstallError):
            models.edit("new.gguf", {"name": "  "}, self.bin)
        with self.assertRaises(installer.InstallError):
            models.edit("new.gguf", {"vram_min": "很多"}, self.bin)
        models.edit("new.gguf", {"file": "renamed.gguf"}, self.bin)
        self.assertEqual(self.row("renamed.gguf")["name"], "新名稱")
        models.remove("renamed.gguf")
        self.assertEqual(models.load_user(), [])

    def test_default_cannot_be_edited_or_removed(self):
        with self.assertRaises(installer.InstallError):
            models.edit("small.gguf", {"name": "x"}, self.bin)
        with self.assertRaises(installer.InstallError):
            models.remove("small.gguf")

    def test_broken_user_file(self):
        self.user.parent.mkdir(parents=True)
        self.user.write_text("{ not json", encoding="utf-8")
        self.assertEqual(models.load_user(), [])
        self.assertEqual(len(models.merged(self.bin, {})), 2)


class ServerStartTests(unittest.TestCase):
    def test_no_model_chosen(self):
        r"""沒有選模型時說「尚未選擇模型」，不會把 bin\models 資料夾當成模型檔去載入。"""
        from eng_server import LlamaServer, ServerError
        d = _paths.temp_dir(self)
        (d / "llama").mkdir()
        (d / "llama" / "llama-server.exe").write_bytes(b"")
        (d / "models").mkdir()
        for model, msg in (("", "尚未選擇模型"), ("沒有這個.gguf", "找不到模型檔")):
            srv = LlamaServer(d, {"model": model, "port": 1}, d / "logs")
            with self.assertRaises(ServerError) as cm:
                srv.start(on_status=lambda m: None)
            self.assertIn(msg, str(cm.exception))


class FileNameTests(unittest.TestCase):
    def test_safe_model_name(self):
        for ok in ("a.gguf", "Gemma-4_E2B.Q4.gguf", "中文 模型.GGUF"):
            self.assertEqual(installer.safe_model_name(ok), ok)
        for bad in ("", "a.bin", "../a.gguf", "a/b.gguf", "a\\b.gguf", "C:a.gguf", ".gguf", " a.gguf", "a?.gguf"):
            with self.subTest(bad=bad), self.assertRaises(installer.InstallError):
                installer.safe_model_name(bad)

    def test_urls(self):
        u = installer.normalize_url(" https://huggingface.co/o/r/blob/main/m.gguf?download=true ")
        self.assertEqual(u, "https://huggingface.co/o/r/resolve/main/m.gguf")
        self.assertEqual(installer.file_from_url("https://h/x/%E6%A8%A1%E5%9E%8B.gguf"), "模型.gguf")
        with self.assertRaises(installer.InstallError):
            installer.normalize_url("ftp://x/m.gguf")
        with self.assertRaises(installer.InstallError):
            installer.file_from_url("https://h/x/readme.md")


class _Files(http.server.BaseHTTPRequestHandler):
    """支援 Range 的假下載伺服器。"""
    body = b"0123456789" * 1000

    def log_message(self, *a):
        pass

    def do_HEAD(self):
        self.send_response(200)
        self.send_header("Content-Length", str(len(self.body)))
        self.end_headers()

    def do_GET(self):
        if self.path.endswith("missing.gguf"):
            self.send_error(404)
            return
        start = 0
        rng = self.headers.get("Range")
        if rng:
            start = int(rng.split("=")[1].split("-")[0])
            if start >= len(self.body):
                self.send_response(416)
                self.end_headers()
                return
            self.send_response(206)
        else:
            self.send_response(200)
        data = self.body[start:]
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class TransferTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Files)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.httpd.server_address[1]}/"

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    def test_download_and_resume(self):
        d = _paths.temp_dir(self)
        dest = d / "m.gguf"
        part = d / "m.gguf.part"
        part.write_bytes(_Files.body[:3000])        # 上次中斷留下的部分
        seen = []
        installer.download(self.base + "m.gguf", dest, lambda a, b: seen.append((a, b)))
        self.assertEqual(dest.read_bytes(), _Files.body)
        self.assertFalse(part.exists())
        self.assertEqual(seen[-1], (len(_Files.body), len(_Files.body)))
        self.assertEqual(installer.probe_size(self.base + "m.gguf"), len(_Files.body))

    def test_download_checks(self):
        """下載完的檔案大小不對、開頭不是該有的格式標記（例如網站回傳錯誤頁面）：刪掉 .part，不留下壞檔。"""
        d = _paths.temp_dir(self)
        n = len(_Files.body)
        for kw in ({"size": n + 1}, {"magic": b"GGUF"}):
            with self.assertRaises(installer.InstallError):
                installer.download(self.base + "m.gguf", d / "m.gguf", **kw)
            self.assertFalse((d / "m.gguf").exists())
            self.assertFalse((d / "m.gguf.part").exists())
        # .part 比完整檔案還大（伺服器回 416）：查到真正大小後判定為壞檔
        (d / "m.gguf.part").write_bytes(_Files.body + b"extra")
        with self.assertRaises(installer.InstallError):
            installer.download(self.base + "m.gguf", d / "m.gguf")
        self.assertFalse((d / "m.gguf.part").exists())
        installer.download(self.base + "m.gguf", d / "m.gguf", size=n, magic=b"0123")
        self.assertEqual((d / "m.gguf").read_bytes(), _Files.body)

    def test_download_error_keeps_nothing(self):
        d = _paths.temp_dir(self)
        with self.assertRaises(installer.InstallError):
            installer.download(self.base + "missing.gguf", d / "missing.gguf")
        self.assertFalse((d / "missing.gguf").exists())

    def test_cancel_download(self):
        d = _paths.temp_dir(self)
        ev = threading.Event()
        ev.set()
        with self.assertRaises(installer.Cancelled):
            installer.download(self.base + "m.gguf", d / "m.gguf", cancel=ev)
        self.assertFalse((d / "m.gguf").exists())

    def test_copy_model(self):
        d = _paths.temp_dir(self)
        src = d / "src.gguf"
        src.write_bytes(os.urandom(20000))
        dest = d / "bin" / "models" / "src.gguf"
        installer.copy_model(src, dest)
        self.assertEqual(dest.read_bytes(), src.read_bytes())
        self.assertFalse(dest.with_name("src.gguf.part").exists())
        ev = threading.Event()
        ev.set()
        dest2 = d / "bin" / "models" / "b.gguf"
        with self.assertRaises(installer.Cancelled):
            installer.copy_model(src, dest2, cancel=ev)
        self.assertFalse(dest2.exists())
        self.assertFalse(dest2.with_name("b.gguf.part").exists())


if __name__ == "__main__":
    unittest.main()
