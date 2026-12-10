"""llama-server 的 OpenAI 相容 API 客戶端（僅用標準函式庫）。"""
import json
import threading
import time
import urllib.error
import urllib.request
from typing import Callable


class LLMError(Exception):
    pass


class Cancelled(Exception):
    """玩家停止生成（或關閉視窗）：整回合取消，不保留已經產生的部分。"""


class LLMClient:
    def __init__(self, port: int, timeout: float = 180, no_think: bool = True):
        self.base = f"http://127.0.0.1:{port}"
        self.timeout = timeout
        self.no_think = no_think
        self.last_stats: dict = {}

    def _request(self, payload: dict):
        if self.no_think:
            # 只靠 llama-server 的 --reasoning-budget 0 不夠：Gemma 4 E2B 等小模型仍會把「分析、寫作策略」
            # 當成正文寫出來，甚至整回合只有思考過程。要在聊天範本層級關掉思考（2026-12 在 GTX 1050 Ti 實測）
            payload = {**payload, "chat_template_kwargs": {"enable_thinking": False}}
        req = urllib.request.Request(
            f"{self.base}/v1/chat/completions",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        try:
            return urllib.request.urlopen(req, timeout=self.timeout)
        except urllib.error.HTTPError as e:
            raise LLMError(f"推論請求被拒絕 HTTP {e.code}：{e.read().decode('utf-8', 'ignore')[:500]}") from e
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            raise LLMError(f"無法連線推論伺服器：{e}") from e

    def complete(self, messages: list[dict], sampling: dict) -> str:
        payload = {"messages": messages, "stream": False, **sampling}
        t0 = time.monotonic()
        with self._request(payload) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        self.last_stats = {"seconds": time.monotonic() - t0, **(body.get("timings") or {})}
        return (body["choices"][0]["message"].get("content") or "").strip()

    def complete_json(self, messages: list[dict], schema: dict, sampling: dict) -> dict:
        """以 JSON Schema 限制輸出（llama-server 會轉成文法），保證回傳可解析的物件。"""
        payload = {
            "messages": messages,
            "stream": False,
            "response_format": {"type": "json_schema", "json_schema": {"name": "result", "schema": schema}},
            **sampling,
        }
        t0 = time.monotonic()
        with self._request(payload) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        self.last_stats = {"seconds": time.monotonic() - t0, **(body.get("timings") or {})}
        text = body["choices"][0]["message"].get("content") or ""
        try:
            return json.loads(text)
        except json.JSONDecodeError as e:
            raise LLMError(f"模型回傳的 JSON 無法解析：{text[:300]}") from e

    def stream(self, messages: list[dict], sampling: dict,
               on_token: Callable[[str], None], stop: threading.Event | None = None) -> str:
        payload = {"messages": messages, "stream": True, **sampling}
        parts: list[str] = []
        t0 = time.monotonic()
        timings = {}
        with self._request(payload) as resp:
            for raw in resp:
                if stop and stop.is_set():
                    raise Cancelled("已取消")
                line = raw.decode("utf-8", "ignore").strip()
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    chunk = json.loads(data)
                except json.JSONDecodeError:
                    continue
                timings = chunk.get("timings") or timings
                choices = chunk.get("choices") or []
                if not choices:
                    continue
                token = (choices[0].get("delta") or {}).get("content") or ""
                if token:
                    parts.append(token)
                    on_token(token)
        self.last_stats = {"seconds": time.monotonic() - t0, **timings}
        return "".join(parts).strip()
