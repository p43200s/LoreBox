"""敘事來源：意圖解析、說書人、回合後整理、記憶摘要、生成器都經過同一個介面（和 eng_llm.LLMClient 相同）：

    complete(messages, sampling) -> str
    complete_json(messages, schema, sampling) -> dict
    stream(messages, sampling, on_token, stop) -> str
    last_stats、kind、can_json

四種來源（config.json 的 narrative.source）：
- local   本機模型（llama-server，eng_llm.LLMClient）。
- api     連線 API：OpenAI 相容的 /chat/completions（Gemini、OpenAI 等）。金鑰存在 data\\secrets.json，
          不寫進 config.json、不顯示全文、不放進 tool_pack_context 的打包。被內容審查拒絕時丟 Refused（整回合取消）。
- manual  手動拋接（免費網頁版 AI）：說書人那一步改成產生一段 Prompt 給玩家複製，等玩家貼回回應。
          網頁版 AI 會保留上文，所以只有第一次、或對話接不上時（讀檔、撤回、重寫、開新局、節壓縮後前情換了）
          才送完整的設定與前情，其他回合只送這一回合的資料。不能做 JSON 呼叫（can_json False）：
          意圖一律用左鍵行動或行動清單，劇情建議改列可用行動，記憶摘要請 AI 附在回應的標記區塊裡。
- none    無 AI：不載入模型（Game.llm 是 None），裁定的事實由程式排成段落。
"""
import hashlib
import json
import re
import threading
import time
import urllib.error
import urllib.request
import uuid
from typing import Callable

import sys_appinfo as appinfo
from eng_llm import Cancelled, LLMClient, LLMError, Refused

SOURCES = ("local", "api", "manual", "none")
SOURCE_LABEL = {"local": "本機模型", "api": "連線 API", "manual": "手動拋接", "none": "無 AI"}


def source_kind(cfg: dict) -> str:
    v = (cfg.get("narrative") or {}).get("source", "local")
    return v if v in SOURCES else "local"


def can_json(llm) -> bool:
    return llm is not None and bool(getattr(llm, "can_json", True))


# === 金鑰（data\secrets.json） ===

def read_secrets() -> dict:
    try:
        data = json.loads(appinfo.read_text(appinfo.SECRETS))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def write_secret(name: str, value: str) -> None:
    """寫入或清除（value 空白）一個金鑰。"""
    data = read_secrets()
    value = str(value or "").strip()
    if value:
        data[name] = value
    else:
        data.pop(name, None)
    appinfo.write_json(appinfo.SECRETS, data)


def masked(value: str) -> str:
    """畫面上顯示的金鑰：只留頭尾幾個字。"""
    value = str(value or "")
    if not value:
        return ""
    return value[:3] + "…" + value[-4:] if len(value) > 10 else "…" + value[-2:]


# === 連線 API ===

_REFUSAL = re.compile(r"^\s*(?:抱歉|很抱歉|對不起|我無法|我不能|I'?m sorry|I am sorry|I can(?:'|no)t|I cannot|Sorry)", re.I)
_FILTER_REASONS = {"content_filter", "safety", "prohibited_content", "blocklist", "spii", "recitation"}
REFUSED_TEXT = ("連線 API 拒絕產生這段內容（可能是成人或敏感內容）。這一回合已取消，"
                "可以改寫輸入再送出，或到「環境設定」改用本機模型")


class ApiError(LLMError):
    def __init__(self, msg: str, status: int = 0):
        super().__init__(msg)
        self.status = status


def extract_json(text: str):
    """從回應中取出 JSON 物件（容許 ```json 圍欄與前後的說明文字）。"""
    text = (text or "").strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fence:
        text = fence.group(1).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    a, b = text.find("{"), text.rfind("}")
    if a >= 0 and b > a:
        try:
            return json.loads(text[a:b + 1])
        except json.JSONDecodeError:
            pass
    raise LLMError(f"回傳的 JSON 無法解析：{text[:300]}")


class ApiClient(LLMClient):
    kind = "api"

    def __init__(self, base_url: str, api_key: str, model: str, timeout: float = 120):
        super().__init__(0, timeout=timeout, no_think=False)
        self.base = str(base_url or "").strip().rstrip("/")
        self.key = str(api_key or "").strip()
        self.model = str(model or "").strip()
        self.json_mode = "schema"   # 服務不支援 json_schema 時改用 json_object（Prompt 附上 Schema，再由程式驗證）
        self.usage = {"prompt_tokens": 0, "completion_tokens": 0, "calls": 0}   # 這次執行累計的用量（費用提示）

    # 只送 OpenAI 相容服務都認得的參數：min_p、repeat_penalty、dry_* 是 llama.cpp 專用的，有的服務遇到會回 400
    API_KEYS = ("messages", "stream", "response_format", "temperature", "top_p", "max_tokens",
                "presence_penalty", "frequency_penalty", "stop", "seed")

    def _request(self, payload: dict):
        payload = {"model": self.model, **{k: v for k, v in payload.items() if k in self.API_KEYS}}
        if payload.get("stream"):
            payload["stream_options"] = {"include_usage": True}
        req = urllib.request.Request(
            f"{self.base}/chat/completions",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {self.key}"},
        )
        try:
            return urllib.request.urlopen(req, timeout=self.timeout)
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "ignore")[:300].replace(self.key, "***") if self.key else ""
            msg = {401: "API 金鑰無效", 403: "API 金鑰沒有使用這個模型的權限", 404: "找不到這個模型或網址",
                   429: "API 使用量達到上限或請求太頻繁，請稍後再試"}.get(e.code, f"API 拒絕請求 HTTP {e.code}")
            raise ApiError(f"{msg}：{detail}" if detail else msg, e.code) from e
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            raise ApiError(f"無法連線 API（{self._safe_base()}）：{e}") from e

    def _safe_base(self) -> str:
        """錯誤訊息裡的網址：去掉查詢字串與帳密（有人把金鑰寫在網址裡，例如 ?key=），也遮掉金鑰本身。"""
        base = re.sub(r"[?#].*$", "", self.base)
        base = re.sub(r"//[^/@]*@", "//", base)
        return base.replace(self.key, "***") if self.key else base

    def _check(self, body: dict, choice: dict) -> None:
        usage = body.get("usage") or {}
        self.usage["calls"] += 1
        for k in ("prompt_tokens", "completion_tokens"):
            self.usage[k] += int(usage.get(k) or 0)
        if usage:
            self.last_stats.update(prompt_n=usage.get("prompt_tokens"), predicted_n=usage.get("completion_tokens"))
        msg = choice.get("message") or {}
        text = msg.get("content") or ""
        if (str(choice.get("finish_reason") or "").lower() in _FILTER_REASONS or msg.get("refusal")
                or (len(text) < 120 and _REFUSAL.match(text) and not text.lstrip().startswith("{"))):
            raise Refused(REFUSED_TEXT)

    def complete_json(self, messages: list[dict], schema: dict, sampling: dict) -> dict:
        if self.json_mode == "schema":
            try:
                return self._json(messages, {"type": "json_schema", "json_schema": {"name": "result", "schema": schema}},
                                  sampling)
            except ApiError as e:
                if e.status != 400:
                    raise
                self.json_mode = "object"
        guide = "\n\n只輸出一個 JSON 物件，不要任何說明，必須符合這個 JSON Schema：\n" + json.dumps(schema, ensure_ascii=False)
        msgs = [dict(m) for m in messages]
        msgs[0] = {**msgs[0], "content": msgs[0]["content"] + guide}
        out = self._json(msgs, {"type": "json_object"}, sampling)
        missing = [k for k in schema.get("required", []) if k not in out]
        if missing:
            raise LLMError(f"回傳的 JSON 缺少欄位：{'、'.join(missing)}")
        return out

    def _json(self, messages: list[dict], fmt: dict, sampling: dict) -> dict:
        payload = {"messages": messages, "stream": False, "response_format": fmt, **sampling}
        t0 = time.monotonic()
        with self._request(payload) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        self.last_stats = {"seconds": time.monotonic() - t0}
        self._check(body, body["choices"][0])
        out = extract_json(body["choices"][0]["message"].get("content") or "")
        if not isinstance(out, dict):
            raise LLMError("回傳的 JSON 不是物件")
        return out


def make_api(cfg: dict) -> ApiClient:
    a = (cfg.get("narrative") or {}).get("api") or {}
    key = read_secrets().get("api_key", "")
    missing = [n for n, v in (("網址", a.get("base_url")), ("模型名稱", a.get("model")), ("金鑰", key)) if not v]
    if missing:
        raise LLMError(f"連線 API 尚未設定{'、'.join(missing)}（環境設定的「敘事來源」）")
    return ApiClient(a["base_url"], key, a["model"], timeout=float(a.get("timeout") or 120))


# === 手動拋接 ===

RELAY_FULL_HEAD = ("（以下是一個互動故事的設定與到目前為止的經過，取代這段對話先前的所有內容。"
                   "請依照【寫作規則】擔任說書人；之後我每次會貼上新的一回合。）")
RELAY_TURN_HEAD = "（新的一回合，接續上一段故事。）"


def _blocks_instruction(extra: dict) -> str:
    """extra：{區塊名稱: 要求說明}，請 AI 在正文後面附上這些標記區塊。"""
    if not extra:
        return "請只回覆故事正文。"
    lines = ["請先寫故事正文。正文寫完後，依序附上下面的區塊，每個區塊另起一行，以區塊名稱開頭："]
    lines += [f"【{name}】{desc}" for name, desc in extra.items()]
    return "\n".join(lines)


def relay_prompt(messages: list[dict], full: bool, extra: dict | None = None) -> str:
    """說書人的訊息轉成一段給網頁版 AI 的文字。full：送完整設定與前情；否則只送這一回合。"""
    tail = messages[-1]["content"] + "\n\n" + _blocks_instruction(extra or {})
    if not full:
        return f"{RELAY_TURN_HEAD}\n\n{tail}"
    parts = [RELAY_FULL_HEAD, "=== 說書人設定 ===\n" + messages[0]["content"]]
    history = []
    for m in messages[1:-1]:
        history.append(m["content"] if m["role"] == "user" else f"（說書人）\n{m['content']}")
    if history:
        parts.append("=== 故事到目前為止 ===\n" + "\n\n".join(history))
    parts.append("=== 這一回合 ===\n" + tail)
    return "\n\n".join(parts)


_BLOCK = re.compile(r"^[ \t]*[#*]*[ \t]*【([^】\n]{1,12})】[ \t*:：]*", re.M)


def parse_reply(text: str, names: list[str]) -> tuple[str, dict]:
    """把貼回的回應拆成正文與標記區塊。只認得 names 列出的區塊；格式不對時整段當作正文。"""
    text = str(text or "").replace("\r\n", "\n").strip()
    text = re.sub(r"^```[a-z]*\n(.*?)\n```$", r"\1", text, flags=re.S).strip()
    marks = [m for m in _BLOCK.finditer(text) if m.group(1).strip() in names]
    body = text[:marks[0].start()].strip() if marks else text
    blocks = {}
    for i, m in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(text)
        blocks[m.group(1).strip()] = text[m.end():end].strip()
    body = re.sub(r"^（說書人）\s*", "", body).strip()
    return body, blocks


def _digest(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:16]


class ManualRelay:
    """手動拋接：stream() 產生 Prompt（pending），等玩家用 submit() 貼回回應。stop 被設定時取消（整回合取消）。"""
    kind = "manual"
    can_json = False

    def __init__(self):
        self._cv = threading.Condition()
        self.pending: dict | None = None     # {"id", "prompt", "full"}：等待玩家貼回的 Prompt
        self._reply: str | None = None
        self._synced = ""                    # 網頁版 AI 目前的上文對到哪裡（系統設定＋前情第一則＋最後一段正文）
        self.force_full = False              # 玩家要求下次送完整版（換了一個網頁版對話）
        self.extra: dict = {}                # 這一回合要 AI 附上的標記區塊（Game 設定，用完清空）
        self.last_blocks: dict = {}
        self.last_notes: list[str] = []
        self.last_stats: dict = {}
        self.on_prompt: Callable[[dict], None] | None = None
        self.on_wait: Callable[[], None] | None = None   # 等待貼回期間每隔 WAIT_BEAT 秒呼叫一次（網頁版用來偵測視窗關了）

    WAIT_BEAT = 2.0

    @staticmethod
    def _key(messages: list[dict], narration: str, n: int) -> str:
        """n：訊息數（撤回後即使正文剛好相同，訊息數也對不上）。"""
        first = messages[1]["content"] if len(messages) > 2 else ""
        return f"{n}:" + _digest(messages[0]["content"]) + _digest(first) + _digest(narration)

    def needs_full(self, messages: list[dict]) -> bool:
        prev = messages[-2]["content"] if len(messages) > 2 else ""
        return self.force_full or self._key(messages, prev, len(messages)) != self._synced

    def complete(self, messages, sampling):
        raise LLMError("手動拋接模式不支援這個功能")

    def complete_json(self, messages, schema, sampling):
        raise LLMError("手動拋接模式不支援這個功能")

    def stream(self, messages: list[dict], sampling: dict, on_token: Callable[[str], None],
               stop: threading.Event | None = None) -> str:
        extra, self.extra = self.extra, {}
        full = self.needs_full(messages)
        t0 = time.monotonic()
        with self._cv:
            self._asked = (messages, extra)
            self.pending = {"id": uuid.uuid4().hex[:8], "prompt": relay_prompt(messages, full, extra), "full": full}
            self._reply = None
            pending = dict(self.pending)
        if self.on_prompt:
            self.on_prompt(pending)
        beat = time.monotonic()
        try:
            while True:
                with self._cv:
                    if stop is not None and stop.is_set():
                        raise Cancelled("已取消")
                    if self._reply is not None:
                        reply = self._reply
                        break
                    self._cv.wait(0.2)
                # 等待貼回時串流沒有東西可寫，察覺不到視窗關了或重新整理：定時送一個空事件，寫入失敗時呼叫端會設定 stop
                if self.on_wait and time.monotonic() - beat >= self.WAIT_BEAT:
                    beat = time.monotonic()
                    self.on_wait()
        finally:
            with self._cv:
                self.pending, self._reply = None, None
        body, blocks = parse_reply(reply, list(extra))
        if not body:
            raise LLMError("貼回的回應沒有故事正文")
        self.last_blocks = blocks
        self.last_notes = [f"回應裡沒有【{n}】區塊" for n in extra if n not in blocks]
        self.last_stats = {"seconds": time.monotonic() - t0}
        self._synced = self._key(messages, body, len(messages) + 2)
        self.force_full = False
        on_token(body)
        return body

    def submit(self, text: str, pid: str = "") -> None:
        """pid：畫面上顯示的 Prompt 的 id。Prompt 已經換成完整版重送時拒絕，玩家才不會把舊 Prompt 的回應當成新的。"""
        text = str(text or "").strip()
        with self._cv:
            if self.pending is None:
                raise LLMError("目前沒有等待貼回的回合")
            if pid and pid != self.pending["id"]:
                raise LLMError("Prompt 已經更新成完整版：請把新的 Prompt 貼給網頁版 AI，再貼回它的回應")
            if not text:
                raise LLMError("請貼上 AI 的回應")
            self._reply = text
            self._cv.notify_all()

    def reset(self) -> None:
        """下一回合送完整版（玩家在網頁版 AI 開了新對話）；正在等待貼回、送的又不是完整版時，立刻改成完整版重送。"""
        self.force_full = True
        with self._cv:
            if self.pending is None or self.pending["full"]:
                return
            messages, extra = self._asked
            self.pending = {"id": uuid.uuid4().hex[:8], "prompt": relay_prompt(messages, True, extra), "full": True}
            pending = dict(self.pending)
        if self.on_prompt:
            self.on_prompt(pending)
