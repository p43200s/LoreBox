"""啟動網頁伺服器（src/app.py）給測試用，並提供呼叫 API 的小工具。"""
from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import _paths


class AppServer:
    """以子行程啟動 app.py（不開瀏覽器），從輸出讀到網址後才回傳。輸出另存一份到 log 檔。"""

    def __init__(self, *args: str, env: dict | None = None, log: Path | None = None, timeout: float = 60):
        e = {**os.environ, "PYTHONIOENCODING": "utf-8", **(env or {})}
        self.proc = subprocess.Popen([str(_paths.PYTHON), "-I", "-B", str(_paths.SRC / "app.py"), "--no-browser", *args],
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=e,
                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.lines: list[str] = []
        self.url = ""
        found = threading.Event()
        logf = open(log, "w", encoding="utf-8") if log else None

        def pump():
            for raw in self.proc.stdout:
                line = raw.decode("utf-8", errors="replace").rstrip()
                self.lines.append(line)
                if logf:
                    logf.write(line + "\n")
                    logf.flush()
                m = re.search(r"(http://127\.0\.0\.1:\d+/)", line)
                if m and not self.url:
                    self.url = m.group(1)
                    found.set()
            if logf:
                logf.close()
            found.set()
        threading.Thread(target=pump, daemon=True).start()
        if not found.wait(timeout) or not self.url:
            self.stop()
            raise RuntimeError("伺服器沒有啟動：\n" + "\n".join(self.lines[-20:]))

    def api(self, path: str, body: dict | None = None, timeout: float = 30):
        """GET（body 為 None）或 POST；HTTP 錯誤時丟 ApiError（帶伺服器的錯誤訊息）。"""
        data = None if body is None else json.dumps(body).encode("utf-8")
        req = urllib.request.Request(self.url.rstrip("/") + path, data=data,
                                     headers={"Content-Type": "application/json", "X-LoreBox": "1"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                text = r.read().decode("utf-8")
        except urllib.error.HTTPError as e:
            raise ApiError(e.code, e.read().decode("utf-8", errors="replace")) from None
        if r.headers.get("Content-Type", "").startswith("application/x-ndjson"):
            return [json.loads(x) for x in text.splitlines() if x.strip()]
        return json.loads(text) if text else None

    def wait_job(self, timeout: float = 60) -> dict:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            job = self.api("/api/setup")["job"]
            if job and job.get("finished"):
                return job
            time.sleep(0.2)
        raise TimeoutError("背景工作沒有完成")

    def stop(self) -> None:
        if self.proc.poll() is None:
            try:
                self.api("/api/shutdown", {}, timeout=5)
                self.proc.wait(10)
            except Exception:   # noqa: BLE001
                self.proc.kill()
                self.proc.wait(10)


class ApiError(Exception):
    def __init__(self, status: int, text: str):
        try:
            msg = json.loads(text).get("error", text)
        except ValueError:
            msg = text
        super().__init__(f"HTTP {status}：{msg}")
        self.status = status
        self.msg = msg
