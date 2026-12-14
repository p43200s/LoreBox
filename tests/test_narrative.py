"""敘事來源（eng_narrative）：連線 API（假的 OpenAI 相容伺服器）、手動拋接、無 AI 模式、金鑰。不需要模型。"""
import json
import os
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # 用 -I 執行時也找得到 _paths
import _paths  # noqa: E402
import eng_narrative as nar  # noqa: E402
import sys_appinfo as appinfo  # noqa: E402
from eng_llm import Cancelled, LLMError, Refused  # noqa: E402
from game_game import Game  # noqa: E402
from game_scenario import load_scenario  # noqa: E402

KEY = "sk-test-0123456789abcdef"


class FakeApi(BaseHTTPRequestHandler):
    """依請求內容回應：stream、json_schema（可設定成不支援）、拒答。"""
    script: dict = {}
    seen: list = []

    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])).decode("utf-8"))
        FakeApi.seen.append({"auth": self.headers.get("Authorization"), "path": self.path, "body": body})
        if self.headers.get("Authorization") != f"Bearer {KEY}":
            return self._send(401, {"error": {"message": f"bad key {self.headers.get('Authorization')}"}})
        fmt = (body.get("response_format") or {}).get("type")
        if fmt == "json_schema" and FakeApi.script.get("no_schema"):
            return self._send(400, {"error": {"message": "response_format json_schema not supported"}})
        content = FakeApi.script.get("content", "故事正文")
        finish = FakeApi.script.get("finish", "stop")
        usage = {"prompt_tokens": 100, "completion_tokens": 20}
        if body.get("stream"):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for ch in (content[:2], content[2:]):
                self._sse({"choices": [{"delta": {"content": ch}}]})
            self._sse({"choices": [{"delta": {}, "finish_reason": finish}]})
            self._sse({"choices": [], "usage": usage})
            self.wfile.write(b"data: [DONE]\n\n")
            return
        if fmt in ("json_schema", "json_object"):
            content = FakeApi.script.get("json", '```json\n{"a": 1}\n```')
        self._send(200, {"choices": [{"message": {"content": content}, "finish_reason": finish}], "usage": usage})

    def _sse(self, obj):
        self.wfile.write(("data: " + json.dumps(obj, ensure_ascii=False) + "\n\n").encode("utf-8"))

    def _send(self, code, obj):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), FakeApi)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.httpd.server_port}/v1/"

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    def setUp(self):
        FakeApi.script, FakeApi.seen = {}, []
        self.api = nar.ApiClient(self.base, KEY, "test-model", timeout=5)

    def test_complete_and_stream_count_usage(self):
        self.assertEqual(self.api.complete([{"role": "user", "content": "嗨"}], {}), "故事正文")
        got = []
        self.assertEqual(self.api.stream([{"role": "user", "content": "嗨"}], {}, got.append), "故事正文")
        self.assertEqual("".join(got), "故事正文")
        self.assertEqual(self.api.usage, {"prompt_tokens": 200, "completion_tokens": 40, "calls": 2})
        self.assertEqual(self.api.last_stats["prompt_n"], 100)                    # 回合紀錄的 narrate_stats 用得到
        req = FakeApi.seen[-1]
        self.assertEqual(req["path"], "/v1/chat/completions")
        self.assertEqual(req["body"]["model"], "test-model")
        self.assertTrue(req["body"]["stream_options"]["include_usage"])
        self.assertNotIn("chat_template_kwargs", req["body"])                    # 那是 llama-server 專用的

    def test_bad_key_message_hides_key(self):
        bad = nar.ApiClient(self.base, "sk-wrong-key-123456", "m", timeout=5)
        with self.assertRaises(LLMError) as cm:
            bad.complete([{"role": "user", "content": "x"}], {})
        self.assertIn("金鑰無效", str(cm.exception))
        self.assertNotIn("sk-wrong-key-123456", str(cm.exception))

    def test_refusal_raises_refused(self):
        FakeApi.script = {"finish": "content_filter", "content": ""}
        with self.assertRaises(Refused):
            self.api.stream([{"role": "user", "content": "x"}], {}, lambda t: None)
        FakeApi.script = {"content": "抱歉，我無法協助這個請求。"}
        with self.assertRaises(Refused):
            self.api.complete([{"role": "user", "content": "x"}], {})

    def test_json_schema_fallback(self):
        schema = {"type": "object", "properties": {"a": {"type": "integer"}}, "required": ["a"]}
        msgs = [{"role": "system", "content": "系統"}, {"role": "user", "content": "x"}]
        self.assertEqual(self.api.complete_json(msgs, schema, {}), {"a": 1})        # 圍欄裡的 JSON 也取得到
        FakeApi.script = {"no_schema": True}
        self.assertEqual(self.api.complete_json(msgs, schema, {}), {"a": 1})
        self.assertEqual(self.api.json_mode, "object")
        last = FakeApi.seen[-1]["body"]
        self.assertEqual(last["response_format"], {"type": "json_object"})
        self.assertIn("JSON Schema", last["messages"][0]["content"])
        FakeApi.script = {"no_schema": True, "json": '{"b": 2}'}
        with self.assertRaisesRegex(LLMError, "缺少欄位"):
            self.api.complete_json(msgs, schema, {})

    def test_make_api_needs_settings_and_key(self):
        path = _paths.temp_dir(self) / "secrets.json"
        with mock.patch.object(appinfo, "SECRETS", path):
            cfg = {"narrative": {"source": "api", "api": {"base_url": self.base, "model": "m"}}}
            with self.assertRaisesRegex(LLMError, "金鑰"):
                nar.make_api(cfg)
            nar.write_secret("api_key", KEY)
            self.assertEqual(nar.make_api(cfg).key, KEY)
            self.assertEqual(nar.masked(KEY), "sk-…cdef")
            nar.write_secret("api_key", "")
            self.assertEqual(nar.read_secrets(), {})

    def test_secrets_never_packed(self):
        """打包給其他 AI 的簡報不會帶到金鑰。"""
        import tool_pack_context
        path = _paths.temp_dir(self) / "secrets.json"
        with mock.patch.object(appinfo, "SECRETS", path):
            nar.write_secret("api_key", KEY)
            text = tool_pack_context.build(True, "")
        self.assertNotIn(KEY, text)


def _relay_turn(relay: nar.ManualRelay, reply: str, msgs: list[dict], stop=None):
    """在另一個執行緒跑 stream，等 Prompt 出現後貼回 reply。回傳 (正文, pending)。"""
    out, seen = {}, {}
    relay.on_prompt = lambda p: seen.update(p)

    def run():
        try:
            out["text"] = relay.stream(msgs, {}, lambda t: None, stop)
        except BaseException as e:   # noqa: BLE001
            out["error"] = e
    t = threading.Thread(target=run)
    t.start()
    for _ in range(100):
        if relay.pending:
            break
        threading.Event().wait(0.01)
    if reply is not None:
        relay.submit(reply)
    t.join(5)
    return out, seen


class RelayTests(unittest.TestCase):
    def msgs(self, narration_before="開場白", summary="", user="【玩家輸入】我四處看看"):
        first = (f"【前情摘要】\n{summary}\n\n" if summary else "") + "（故事開始）"
        return [{"role": "system", "content": "說書人設定"}, {"role": "user", "content": first},
                {"role": "assistant", "content": narration_before}, {"role": "user", "content": user}]

    def test_full_then_incremental(self):
        relay = nar.ManualRelay()
        first = self.msgs()
        out, p = _relay_turn(relay, "第一段故事", first)
        self.assertEqual(out["text"], "第一段故事")
        self.assertTrue(p["full"])
        self.assertIn("說書人設定", p["prompt"])
        self.assertIn("開場白", p["prompt"])
        nxt = first + [{"role": "assistant", "content": "第一段故事"}, {"role": "user", "content": "【玩家輸入】繼續"}]
        out, p = _relay_turn(relay, "第二段故事", nxt)
        self.assertFalse(p["full"])                                    # 網頁版 AI 已經有上文：只送這一回合
        self.assertNotIn("說書人設定", p["prompt"])
        self.assertIn("繼續", p["prompt"])
        out, p = _relay_turn(relay, "改寫", self.msgs("第一段故事"))     # 撤回或重寫：上文接不上，重送完整版
        self.assertTrue(p["full"])
        out, p = _relay_turn(relay, "下一段", self.msgs("改寫", summary="新的前情"))   # 節壓縮後前情換了
        self.assertTrue(p["full"])
        relay.reset()                                                   # 玩家開了新的網頁版對話
        out, p = _relay_turn(relay, "再下一段", self.msgs("下一段", summary="新的前情"))
        self.assertTrue(p["full"])

    def test_blocks_parsed_and_missing_noted(self):
        relay = nar.ManualRelay()
        relay.extra = {"摘要": "用 100 字內摘要"}
        out, p = _relay_turn(relay, "```\n故事正文。\n\n**【摘要】** 發生了一些事\n```", self.msgs())
        self.assertEqual(out["text"], "故事正文。")
        self.assertEqual(relay.last_blocks, {"摘要": "發生了一些事"})
        self.assertIn("【摘要】", p["prompt"])
        relay.extra = {"摘要": "用 100 字內摘要"}
        out, _ = _relay_turn(relay, "只有正文", self.msgs("故事正文。", user="【玩家輸入】再來"))
        self.assertEqual(out["text"], "只有正文")
        self.assertEqual(relay.last_notes, ["回應裡沒有【摘要】區塊"])
        self.assertEqual(relay.extra, {})                               # 用完清空

    def test_cancel_and_errors(self):
        relay = nar.ManualRelay()
        stop = threading.Event()
        relay.on_prompt = lambda p: stop.set()
        with self.assertRaises(Cancelled):
            relay.stream(self.msgs(), {}, lambda t: None, stop)
        self.assertIsNone(relay.pending)
        with self.assertRaisesRegex(LLMError, "沒有等待"):
            relay.submit("x")
        with self.assertRaises(LLMError):
            relay.complete_json([], {}, {})


class GameSourceTests(unittest.TestCase):
    def setUp(self):
        self.cfg = appinfo.default_config()
        self.game = Game(load_scenario(_paths.DATA, _paths.SID), None, self.cfg)

    def forced(self):
        from game_rules import available_actions
        a, refs = next((a, refs) for a, refs in available_actions(self.game.scen, self.game.state)
                       if a.get("builtin") != "other")
        return {"action": a["id"], "target": refs[0]}

    def test_no_ai_narration_and_action_suggestions(self):
        g = self.game
        rec = g.play("", lambda t: None, forced=self.forced())
        self.assertTrue(rec["narration"].startswith("〔"))
        self.assertTrue(rec["narration"].rstrip().endswith("。") or "】" in rec["narration"])
        opts = g.suggest()
        self.assertTrue(opts)
        from game_rules import available_actions
        legal = {(a["id"], r) for a, refs in available_actions(g.scen, g.state) for r in refs}
        self.assertTrue(all((o["action"], o["target"]) in legal for o in opts))   # 點下去一定合法
        self.assertEqual(g.last_suggest_info["kind"], "actions")

    def test_manual_relay_game(self):
        g = self.game
        relay = g.llm = nar.ManualRelay()
        seen = []

        def answer(p):
            seen.append(p)
            threading.Timer(0.05, relay.submit, args=("網頁版 AI 寫的故事",)).start()
        relay.on_prompt = answer
        intent = g.parse_intent("我想去酒館")
        self.assertEqual((intent["source"], intent["action"]), ("relay", g.scen.builtin("other")["id"]))
        rec = g.play("我走走", lambda t: None, forced=self.forced())
        self.assertEqual(rec["narration"], "網頁版 AI 寫的故事")
        self.assertTrue(seen[-1]["full"])
        g.play("再走走", lambda t: None, forced=self.forced())
        self.assertFalse(seen[-1]["full"])
        self.assertTrue(all("summary" not in x for x in g.suggest()))
        self.assertEqual(g.last_suggest_info["kind"], "actions")
        g.undo()
        g.play("換個做法", lambda t: None, forced=self.forced())
        self.assertTrue(seen[-1]["full"])                               # 撤回後上文接不上
        self.assertEqual(g.memory_status()["busy"], False)              # 不會在背景呼叫模型摘要


if __name__ == "__main__":
    unittest.main()
