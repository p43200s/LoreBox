"""用 Python 標準函式庫直接連 Chrome DevTools 協定（不需要 Node.js）：無頭啟動瀏覽器、執行 JS、截圖、收集頁面錯誤。

只實作測試需要的部分：WebSocket 文字訊框（含分段與大型訊框）、CDP 的指令與回應配對。
"""
from __future__ import annotations

import base64
import json
import os
import shutil
import socket
import struct
import subprocess
import time
import urllib.request
from pathlib import Path


class CDPError(Exception):
    pass


class _WebSocket:
    def __init__(self, url: str, timeout: float = 30):
        assert url.startswith("ws://")
        hostport, _, path = url[5:].partition("/")
        host, _, port = hostport.partition(":")
        self.sock = socket.create_connection((host, int(port)), timeout=timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall((f"GET /{path} HTTP/1.1\r\nHost: {hostport}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                           f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = self.sock.recv(1)
            if not chunk:
                raise CDPError("WebSocket 交握失敗")
            head += chunk
        if b" 101 " not in head.split(b"\r\n", 1)[0]:
            raise CDPError("WebSocket 交握失敗：" + head.decode(errors="replace"))

    def _recv_exact(self, n: int) -> bytes:
        buf = bytearray()
        while len(buf) < n:
            chunk = self.sock.recv(n - len(buf))
            if not chunk:
                raise CDPError("連線已中斷")
            buf += chunk
        return bytes(buf)

    def send(self, text: str) -> None:
        data = text.encode("utf-8")
        head = bytearray([0x81])
        n = len(data)
        if n < 126:
            head.append(0x80 | n)
        elif n < 65536:
            head += bytes([0x80 | 126]) + struct.pack(">H", n)
        else:
            head += bytes([0x80 | 127]) + struct.pack(">Q", n)
        mask = os.urandom(4)
        self.sock.sendall(bytes(head) + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def recv(self) -> str:
        parts = []
        while True:
            b1, b2 = self._recv_exact(2)
            op, n = b1 & 0x0F, b2 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._recv_exact(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._recv_exact(8))[0]
            payload = self._recv_exact(n)
            if op == 0x8:
                raise CDPError("瀏覽器關閉了連線")
            if op == 0x9:   # ping → pong
                self.sock.sendall(bytes([0x8A, 0x80]) + os.urandom(4))
                continue
            if op in (0x1, 0x0, 0x2):
                parts.append(payload)
                if b1 & 0x80:
                    return b"".join(parts).decode("utf-8")

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass


class Browser:
    """無頭 Chromium。page() 回傳第一個分頁的 CDP 連線。"""

    def __init__(self, exe: Path, profile: Path, size=(1280, 900)):
        shutil.rmtree(profile, ignore_errors=True)
        profile.mkdir(parents=True)
        self.profile = profile
        self.proc = subprocess.Popen([str(exe), "--headless=new", "--remote-debugging-port=0", f"--user-data-dir={profile}",
                                      f"--window-size={size[0]},{size[1]}", "--no-first-run", "--no-default-browser-check",
                                      "--disable-extensions", "--hide-scrollbars", "about:blank"],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        # 瀏覽器寫入 DevToolsActivePort 的瞬間讀取會被拒（Windows 檔案鎖定）：當作還沒好，稍後再讀。
        # 任何失敗都先關掉瀏覽器，不留下背景程序（否則下次執行時暫存設定檔被鎖住）
        port_file = profile / "DevToolsActivePort"
        end = time.monotonic() + 30
        text = ""
        while True:
            try:
                text = port_file.read_text().strip() if port_file.exists() else ""
            except OSError:
                text = ""
            if text.split("\n")[0].strip().isdigit():
                break
            if time.monotonic() > end or self.proc.poll() is not None:
                self.close()
                raise CDPError("瀏覽器沒有啟動")
            time.sleep(0.1)
        self.port = int(text.split()[0])

    def page(self) -> "Page":
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/json/list", timeout=10) as r:
            targets = json.loads(r.read())
        t = next(t for t in targets if t["type"] == "page")
        return Page(t["webSocketDebuggerUrl"])

    def new_page(self, url: str = "about:blank") -> "Page":
        """另開一個分頁（遊戲伺服器在所有視窗都關閉時會自動結束，所以換頁面時用新分頁，不在原分頁跳轉）。"""
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}/json/new?{url}", method="PUT")
        with urllib.request.urlopen(req, timeout=10) as r:
            t = json.loads(r.read())
        return Page(t["webSocketDebuggerUrl"])

    def close(self) -> None:
        if self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait(10)
        shutil.rmtree(self.profile, ignore_errors=True)


class Page:
    def __init__(self, ws_url: str):
        self.ws = _WebSocket(ws_url)
        self.next_id = 0
        self.errors: list[str] = []   # 頁面上未處理的 JS 例外與 console.error
        self.call("Runtime.enable")
        self.call("Page.enable")

    def _event(self, msg: dict) -> None:
        m = msg.get("method")
        if m == "Runtime.exceptionThrown":
            d = msg["params"]["exceptionDetails"]
            self.errors.append((d.get("exception") or {}).get("description") or d.get("text", "例外"))
        elif m == "Page.javascriptDialogOpening":
            # 原生的 alert／confirm／prompt 會卡住整個頁面（之後的指令全部逾時）：記成錯誤並立刻關掉
            d = msg["params"]
            self.errors.append(f"{d.get('type')}: {d.get('message')}")
            self.next_id += 1
            self.ws.send(json.dumps({"id": self.next_id, "method": "Page.handleJavaScriptDialog",
                                     "params": {"accept": d.get("type") != "prompt"}}))
        elif m == "Runtime.consoleAPICalled" and msg["params"]["type"] == "error":
            self.errors.append("console.error: " + " ".join(str(a.get("value", a.get("description", "")))
                                                          for a in msg["params"]["args"]))

    def call(self, method: str, params: dict | None = None) -> dict:
        self.next_id += 1
        mid = self.next_id
        self.ws.send(json.dumps({"id": mid, "method": method, "params": params or {}}))
        while True:
            msg = json.loads(self.ws.recv())
            if msg.get("id") == mid:
                if "error" in msg:
                    raise CDPError(f"{method}：{msg['error'].get('message')}")
                return msg.get("result", {})
            self._event(msg)

    def js(self, expr: str):
        """執行 JS 運算式（可以是 Promise），回傳 JSON 可表示的結果。"""
        r = self.call("Runtime.evaluate", {"expression": expr, "awaitPromise": True, "returnByValue": True})
        if "exceptionDetails" in r:
            d = r["exceptionDetails"]
            raise CDPError(f"JS 錯誤：{(d.get('exception') or {}).get('description') or d.get('text')}\n{expr}")
        return r["result"].get("value")

    def goto(self, url: str, ready: str = "document.readyState === 'complete'", timeout: float = 20) -> None:
        self.call("Page.navigate", {"url": url})
        self.wait(ready, timeout)

    def wait(self, cond: str, timeout: float = 15) -> None:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            try:
                if self.js(f"!!({cond})"):
                    return
            except CDPError:
                pass
            time.sleep(0.1)
        raise CDPError(f"等待逾時：{cond}")

    def click(self, selector: str) -> None:
        ok = self.js(f"(() => {{ const e = document.querySelector({json.dumps(selector)}); if (!e) return false; "
                     f"e.scrollIntoView({{block: 'center'}}); e.click(); return true; }})()")
        if not ok:
            raise CDPError(f"找不到要點的元素：{selector}")

    def set_value(self, selector: str, value: str, event: str = "input") -> None:
        ok = self.js(f"(() => {{ const e = document.querySelector({json.dumps(selector)}); if (!e) return false; "
                     f"e.value = {json.dumps(value)}; e.dispatchEvent(new Event({json.dumps(event)}, {{bubbles: true}})); "
                     f"return true; }})()")
        if not ok:
            raise CDPError(f"找不到輸入欄：{selector}")

    def screenshot(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        data = self.call("Page.captureScreenshot", {"format": "png"})["data"]
        path.write_bytes(base64.b64decode(data))

    def close(self) -> None:
        self.ws.close()
