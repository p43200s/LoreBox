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

    def test_reset_while_waiting_resends_full(self):
        """0.11.0：等待貼回時按「網頁版 AI 開了新對話」：立刻改送完整版（on_prompt 再通知一次）。"""
        relay = nar.ManualRelay()
        first = self.msgs()
        _relay_turn(relay, "第一段故事", first)
        nxt = first + [{"role": "assistant", "content": "第一段故事"}, {"role": "user", "content": "【玩家輸入】繼續"}]
        seen = []
        relay.on_prompt = seen.append
        out = {}
        t = threading.Thread(target=lambda: out.update(text=relay.stream(nxt, {}, lambda x: None)))
        t.start()
        for _ in range(100):
            if relay.pending:
                break
            threading.Event().wait(0.01)
        self.assertFalse(relay.pending["full"])
        relay.reset()
        self.assertEqual([p["full"] for p in seen], [False, True])
        self.assertIn("說書人設定", seen[1]["prompt"])
        relay.submit("第二段故事")
        t.join(5)
        self.assertEqual(out["text"], "第二段故事")
        relay.reset()                                                   # 沒有在等待時：只記下次送完整版
        self.assertEqual(len(seen), 2)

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

    def test_wait_ping_and_stale_prompt(self):
        """0.11.1：等待貼回期間定時呼叫 on_wait（網頁版靠它察覺視窗關了）；改送完整版後，舊 Prompt 的 id 貼回會被拒絕。"""
        relay = nar.ManualRelay()
        relay.WAIT_BEAT = 0.05
        stop = threading.Event()
        pings = []
        relay.on_wait = lambda: (pings.append(1), len(pings) >= 3 and stop.set())
        with self.assertRaises(Cancelled):
            relay.stream(self.msgs(), {}, lambda t: None, stop)
        self.assertGreaterEqual(len(pings), 3)
        _relay_turn(relay, "第一段故事", self.msgs())
        nxt = self.msgs() + [{"role": "assistant", "content": "第一段故事"}, {"role": "user", "content": "【玩家輸入】繼續"}]
        seen, out = [], {}
        relay.on_wait = None
        relay.on_prompt = seen.append
        t = threading.Thread(target=lambda: out.update(text=relay.stream(nxt, {}, lambda x: None)))
        t.start()
        for _ in range(100):
            if seen:
                break
            threading.Event().wait(0.01)
        relay.reset()
        with self.assertRaisesRegex(LLMError, "完整版"):
            relay.submit("舊的回應", seen[0]["id"])
        relay.submit("新的回應", seen[1]["id"])
        t.join(5)
        self.assertEqual(out["text"], "新的回應")

    def test_connection_error_hides_key_in_url(self):
        c = nar.ApiClient("http://user:pw@127.0.0.1:9/v1?key=" + KEY, KEY, "m", timeout=1)
        with self.assertRaises(LLMError) as cm:
            c.complete([{"role": "user", "content": "x"}], {})
        self.assertNotIn(KEY, str(cm.exception))
        self.assertNotIn("pw", str(cm.exception))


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


class FakeJsonLLM:
    """complete_json 依序回傳 replies；記下收到的 schema 與訊息。"""
    kind = "local"
    can_json = True

    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls = []
        self.last_stats = {}

    def complete_json(self, msgs, schema, sampling):
        self.calls.append({"msgs": msgs, "schema": schema})
        return self.replies.pop(0) if self.replies else {}

    def stream(self, msgs, sampling, on_token, stop=None):
        on_token("說書人的故事")
        return "說書人的故事"


class GenerateTests(unittest.TestCase):
    def setUp(self):
        self.game = Game(load_scenario(_paths.DATA, _paths.SID), None, appinfo.default_config())

    def forced(self):
        from game_rules import available_actions
        a, refs = next((a, refs) for a, refs in available_actions(self.game.scen, self.game.state)
                       if a.get("builtin") != "other")
        return {"action": a["id"], "target": refs[0]}

    def test_after_turn_suggests_and_creates(self):
        import game_create as create
        g = self.game
        g.play("", lambda t: None, forced=self.forced())
        npc = next(iter(g.state["npcs"]))
        here = g.state["location"]
        reply = {
            "options": [{"action": self.forced()["action"], "target": self.forced()["target"], "tone": "劇情", "text": "我四處看看"}] * 3,
            "characters": [{"name": "流浪詩人卡洛", "gender": "男", "brief": "四處吟唱的詩人", "desc": {}},
                           {"name": g.state["npcs"][npc]["name"], "gender": "", "brief": "", "desc": {}}],   # 已經有的名字
            "items": [{"name": "褪色地圖", "desc": "標著奇怪記號的舊地圖", "archetype": "線索"}],
            "locations": [], "quests": [{"name": "尋找地圖主人", "desc": "把地圖交還", "giver": "",
                                         "stage_type": "reach", "stage_target": f"loc:{here}", "reward": ""}],
        }
        g.llm = llm = FakeJsonLLM(reply)
        out = g.after_turn(suggest=True)
        self.assertEqual(len(llm.calls), 1)                                      # 建議和偵測合成一次呼叫
        props = llm.calls[0]["schema"]["properties"]
        self.assertTrue({"options", "characters", "items", "locations", "quests"} <= set(props))
        self.assertEqual(out["suggestions"][0]["tone"], "劇情")
        names = sorted(c["name"] for c in out["created"])
        self.assertEqual(names, sorted(["流浪詩人卡洛", "褪色地圖", "尋找地圖主人"]))
        self.assertTrue(any("沒有建立" in n for n in out["notes"]))              # 重複的名字被拒絕
        self.assertEqual([c["name"] for c in g.turns[-1]["created"]], [c["name"] for c in out["created"]])
        poet = next(c["id"] for c in out["created"] if c["name"] == "流浪詩人卡洛")
        self.assertTrue(poet.startswith(create.PREFIX))
        self.assertIn(poet, g.state["npcs"])
        self.assertEqual(g.turns[-1]["state"]["npcs"][poet]["name"], "流浪詩人卡洛")   # 寫進最新快照
        g.undo()                                                                 # 撤回這一回合：新事物一起消失
        self.assertNotIn(poet, g.state["npcs"])
        self.assertFalse(create.entries(g.state))

    def test_reroll_drops_untouched_created(self):
        import game_create as create
        g = self.game
        g.play("", lambda t: None, forced=self.forced())
        g.llm = FakeJsonLLM({"characters": [{"name": "流浪詩人卡洛", "gender": "", "brief": "", "desc": {}}],
                             "items": [], "locations": [], "quests": []})
        out = g.after_turn(suggest=False)
        self.assertNotIn("options", g.llm.calls[0]["schema"]["properties"])      # 建議關閉時只跑偵測
        self.assertEqual(len(out["created"]), 1)
        g.reroll(lambda t: None)
        self.assertFalse(create.entries(g.state))
        self.assertNotIn("created", g.turns[-1])

    def test_generate_persona_and_clean(self):
        import game_generate as gen
        g = self.game
        desc_id = g.scen.desc_defs[0]["id"]
        llm = FakeJsonLLM({"name": "艾琳", "gender": "女", "brief": "落魄的騎士", "desc": {desc_id: "沉默寡言"}, "age": 99})
        out = gen.generate(llm, g.scen, "persona", "一個想重振家名的騎士")
        self.assertEqual(out["fields"]["name"], "艾琳")
        self.assertEqual(out["fields"]["desc"], {desc_id: "沉默寡言"})
        self.assertNotIn("age", out["fields"])                                   # 數值不經 AI
        self.assertIn("重振家名", llm.calls[0]["msgs"][1]["content"])
        schema = gen.entity_schema(g.scen, "item", {"archetypes": ["雜物"]})
        clean, notes = gen.clean_fields(schema, {"name": "石頭", "desc": 3, "archetype": "神器"})
        self.assertEqual(clean, {"name": "石頭", "desc": "3"})
        self.assertTrue(any("archetype" in n for n in notes))
        with self.assertRaises(gen.GenerateError):
            gen.generate(None, g.scen, "persona")
        with self.assertRaises(gen.GenerateError):
            gen.generate(nar.ManualRelay(), g.scen, "setting")
        for kind in gen.KINDS:                                                   # 每個類別都組得出請求
            msgs, schema = gen.build_generate_request(g.scen, kind, "", menu=gen.aftermath_menu(g.scen, g.state))
            self.assertTrue(schema["required"])

    def test_narrator_rules_follow_generate(self):
        from game_prompts import build_narrator_system
        g = self.game
        text = build_narrator_system(g.scen, g.state)
        self.assertIn("可以讓新的人物、物品、地點自然登場", text)
        self.assertIn("名單以外的新路人", text)
        g.scen.world["generate"] = {k: False for k in ("character", "item", "location")}
        text = build_narrator_system(g.scen, g.state)
        self.assertNotIn("自然登場", text)
        self.assertIn("只有「在場人物」能出現與說話", text)


class SectionTests(unittest.TestCase):
    def setUp(self):
        self.cfg = appinfo.default_config()
        self.cfg["game"]["memory"].update(recent_turns=1, summary_chunk=1)
        self.game = Game(load_scenario(_paths.DATA, _paths.SID), None, self.cfg)

    def forced(self):
        return GenerateTests.forced(self)

    def test_review_applied_at_next_turn(self):
        import game_create as create
        g = self.game
        g.play("", lambda t: None, forced=self.forced())
        g.llm = FakeJsonLLM({"characters": [{"name": "流浪詩人卡洛", "gender": "", "brief": "", "desc": {}}],
                             "items": [], "locations": [], "quests": []})
        poet = g.after_turn(suggest=False)["created"][0]["id"]
        g.llm = None
        g.play("", lambda t: None, forced=self.forced())
        g.play("", lambda t: None, forced=self.forced())
        g.llm = llm = FakeJsonLLM(
            {"summary": "第一節", "threads_resolved": [], "threads_new": [], "errors": []},
            {"summary": "第二節", "threads_resolved": [], "threads_new": ["詩人留下的謎語"],
             "created": [{"id": poet, "verdict": "drop", "into": ""}], "errors": ["寫了拿到劍"]})
        g._maybe_summarize(); g.wait_memory()
        g._maybe_summarize(); g.wait_memory()
        self.assertIn("created", llm.calls[1]["schema"]["properties"])             # 第二節（第 1 回合）要判定詩人
        self.assertIn(poet, llm.calls[1]["msgs"][1]["content"])
        self.assertIn(poet, g.state["npcs"])                                       # 背景完成時還不動狀態
        g.llm = None
        g.play("", lambda t: None, forced=self.forced())                           # 下一回合開始時套用
        self.assertNotIn(poet, g.state["npcs"])
        rv = g.sections[1]["review"]
        self.assertTrue(rv["applied"])
        self.assertEqual(rv["created"][0]["action"], "drop")
        self.assertEqual(rv["errors"], ["寫了拿到劍"])
        # 0.11.1：節檢查找到的錯誤寫進之後的說書人訊息（玩家輸入之前），直到下一節
        msg = g._fit_budget(g.turns[-1], "", [])[-1]["content"]
        self.assertIn("【更正（以系統狀態為準）】", msg)
        self.assertLess(msg.index("- 寫了拿到劍"), msg.index("【玩家輸入】"))
        self.assertNotIn("寫了拿到劍", g._fit_budget(g.turns[-1], "", [])[0]["content"])   # 系統 Prompt 不變
        self.assertEqual(g.memory_status()["hooks"], [])                           # 0.13.0：節摘要不再產生伏筆
        self.assertFalse(create.entries(g.state))
        # 0.11.0：節列表給畫面的樣子（處理結果帶名稱）；匯出以節為小標題
        import app as webapp
        sv = webapp.section_view(g.scen, g.sections[1])
        self.assertEqual((sv["applied"], sv["created"][0]["name"], sv["errors"]), (True, "流浪詩人卡洛", ["寫了拿到劍"]))
        import game_export
        md = game_export.render(g.scen, g.state, g.turns, "md", sections=g.sections)
        self.assertIn("## " + g.sections[0]["title"], md)
        self.assertLess(md.index(g.sections[0]["title"]), md.index(g.sections[1]["title"]))
        self.assertIn("【" + g.sections[1]["title"] + "】", game_export.render(g.scen, g.state, g.turns, "txt", sections=g.sections))

    def _poet_dropped_by_review(self):
        g = self.game
        g.play("", lambda t: None, forced=self.forced())
        g.llm = FakeJsonLLM({"characters": [{"name": "流浪詩人卡洛", "gender": "", "brief": "", "desc": {}}],
                             "items": [], "locations": [], "quests": []})
        poet = g.after_turn(suggest=False)["created"][0]["id"]
        g.llm = None
        g.play("", lambda t: None, forced=self.forced())
        g.play("", lambda t: None, forced=self.forced())
        g.llm = FakeJsonLLM(
            {"summary": "第一節", "threads_resolved": [], "threads_new": [], "errors": []},
            {"summary": "第二節", "threads_resolved": [], "threads_new": [],
             "created": [{"id": poet, "verdict": "drop", "into": ""}], "errors": []})
        g._maybe_summarize(); g.wait_memory()
        g._maybe_summarize(); g.wait_memory()
        g.llm = None
        return poet

    def test_route_step_fact_forbids_arrival(self):
        """0.11.1：目的地不相鄰、沒走到時，裁定寫明敘事停在這一站，不可寫進入或抵達目的地。
        0.12.0 起會一路走過去（自動尋路），所以這裡讓鍛造坊的出口暫時不開，只能走到廣場。"""
        g = self.game
        import game_geo as geo
        into = [d["黑鐵鍛造坊"] for d in geo.edges(g.scen).values() if "黑鐵鍛造坊" in d]
        for ex in into:
            ex["when"] = "False"
        try:
            g.play("前往黑鐵鍛造坊", lambda t: None,
                   forced={"action": "前往", "target": "exit:村莊廣場", "goal": "黑鐵鍛造坊"})
        finally:
            for ex in into:
                del ex["when"]
        fact = g.turns[-1]["result"]["facts"][-1]
        self.assertIn("只走到村莊廣場，還沒到黑鐵鍛造坊", fact)
        self.assertIn("不可寫進入或抵達黑鐵鍛造坊", fact)

    def test_review_follows_its_turn(self):
        """0.11.1：節檢查的處理屬於套用它的那一回合：回合取消時不套用、不清重做；撤回那一回合時生成物回來，下一回合重新套用。"""
        import game_create as create
        g = self.game
        poet = self._poet_dropped_by_review()

        def boom(*a, **k):
            raise LLMError("模型出錯")
        g._narrate, orig = boom, g._narrate
        with self.assertRaises(LLMError):
            g.play("", lambda t: None, forced=self.forced())                       # 回合不成立：不套用
        g._narrate = orig
        self.assertIn(poet, g.state["npcs"])
        self.assertFalse(g.sections[1]["review"]["applied"])
        g.play("", lambda t: None, forced=self.forced())
        self.assertNotIn(poet, g.state["npcs"])
        self.assertEqual(g.sections[1]["review"]["applied_at"], len(g.turns) - 1)
        g.undo()                                                                   # 撤回套用的那一回合
        self.assertIn(poet, g.state["npcs"])
        self.assertFalse(g.sections[1]["review"]["applied"])
        self.assertFalse(create.find(g.state, poet)["reviewed"])
        g.redo()                                                                   # 重做：回到套用後
        self.assertNotIn(poet, g.state["npcs"])
        self.assertTrue(g.sections[1]["review"]["applied"])
        g.undo()
        g.play("", lambda t: None, forced=self.forced())                           # 下一回合重新套用
        self.assertNotIn(poet, g.state["npcs"])
        self.assertTrue(g.sections[1]["review"]["applied"])

    def test_reroll_drops_created_before_narrating(self):
        """0.11.1：重寫敘事先拿掉沒互動過的新事物再寫，新的敘事看不到它；重寫失敗時一起還原。"""
        g = self.game
        g.play("", lambda t: None, forced=self.forced())
        g.llm = FakeJsonLLM({"characters": [{"name": "流浪詩人卡洛", "gender": "", "brief": "", "desc": {}}],
                             "items": [], "locations": [], "quests": []})
        poet = g.after_turn(suggest=False)["created"][0]["id"]
        seen = {}

        class LLM(FakeJsonLLM):
            def stream(self, msgs, sampling, on_token, stop=None):
                seen["prompt"] = "\n".join(m["content"] for m in msgs)
                if seen.get("fail"):
                    raise LLMError("模型出錯")
                return "重寫的故事。"
        g.llm = LLM()
        seen["fail"] = True
        with self.assertRaises(LLMError):
            g.reroll(lambda t: None)
        self.assertIn(poet, g.state["npcs"])
        self.assertTrue(g.turns[-1].get("created"))
        seen["fail"] = False
        g.reroll(lambda t: None)
        self.assertNotIn("流浪詩人卡洛", seen["prompt"])
        self.assertNotIn(poet, g.state["npcs"])
        self.assertNotIn(poet, g.turns[-1]["state"]["npcs"])

    def test_foreshadow_and_length(self):
        from game_prompts import trim_to_sentence
        g = self.game
        seen = {}

        class LLM(FakeJsonLLM):
            def stream(self, msgs, sampling, on_token, stop=None):
                seen["msgs"], seen["sampling"] = msgs, sampling
                return "她回頭看了你一眼。「明天再說吧。」然後她轉身走向"
        g.llm = LLM()
        import game_hooks
        g.state["skeleton"], g.state["hooks"] = None, []   # 範例世界的骨架轉折不算
        game_hooks.new_hook(g.state, "神秘的信", 0)
        rec = g.play("", lambda t: None, forced=self.forced())
        last = seen["msgs"][-1]["content"]
        self.assertIn("【可以暗示、不可說破的方向】", last)
        self.assertIn("【故事的幕後（不可說破）】", last)                         # 0.13.0：伏筆池
        self.assertIn("[H1]（埋下，1 回合沒推進）神秘的信", last)
        self.assertIn("結尾留下一個還沒解開的疑問", last)
        from game_scenario import narration_settings
        cap = int(narration_settings(g.scen)["length"]["max"] * 1.5) + 80
        self.assertEqual(seen["sampling"]["max_tokens"], min(cap, self.cfg["sampling"]["narrate"]["max_tokens"]))
        self.assertEqual(rec["narration"], "她回頭看了你一眼。「明天再說吧。」")          # 被截斷的尾巴收在完整句子
        self.assertEqual(trim_to_sentence("短。很長很長很長很長很長很長"), "短。很長很長很長很長很長很長")   # 剩太少時不截

    def test_clean_narration(self):
        from game_prompts import clean_narration, drop_ask_tail
        self.assertEqual(clean_narration("他笑了}}_{笑。"), "他笑了笑。")
        self.assertEqual(clean_narration("她點頭नमस्ते說好。"), "她點頭說好。")
        self.assertEqual(clean_narration("風吹過the山谷。"), "風吹過山谷。")
        self.assertEqual(clean_narration("風吹過the山谷。", "世界裡有 the 這個詞"), "風吹過the山谷。")   # 世界用到的保留
        self.assertEqual(clean_narration("김民俊走來。", "人物：김民俊"), "김民俊走來。")
        long = "艾拉放下茶杯，望向窗外的雨幕，久久沒有說話。「那封信，是我寫的。」"
        self.assertEqual(drop_ask_tail(long + "你打算怎麼回應她？"), long)
        self.assertEqual(drop_ask_tail(long + "「你打算怎麼做？」"), long + "「你打算怎麼做？」")   # 台詞裡的問句保留
        self.assertEqual(drop_ask_tail("短。你要怎麼做？"), "短。你要怎麼做？")                       # 剩太少時不拿
        g = self.game

        class LLM(FakeJsonLLM):
            def stream(self, msgs, sampling, on_token, stop=None):
                return long + "}}_{接下來你打算如何行動？"
        g.llm = LLM()
        rec = g.play("", lambda t: None, forced=self.forced())
        self.assertEqual(rec["narration"], long)

    def test_last_said_line(self):
        from game_prompts import last_said_text, last_words
        g = self.game
        cid = next(iter(g.state["npcs"]))
        name = g.state["npcs"][cid]["name"]
        turns = [{"turn": 1, "narration": f"{name}皺眉道：「北邊的橋斷了，得繞路。」主角說：「好。」"},
                 {"turn": 2, "narration": "雨下了一整夜。"}]
        self.assertEqual(last_words(turns, cid, name), (1, "北邊的橋斷了，得繞路。"))
        line = last_said_text(turns, g.state, f"npc:{cid}")
        self.assertIn(f"【{name}上次說過的話】「北邊的橋斷了，得繞路。」", line)
        self.assertEqual(last_said_text(turns, g.state, "self"), "")
        self.assertEqual(last_said_text([{"turn": 1, "narration": "「沒頭沒尾。」"}], g.state, f"npc:{cid}"), "")

    def test_playtest_checks(self):
        import tool_playtest as pt
        info = {"person": "third", "cards": {"艾拉": "銀白長髮，紫色眼眸"}}
        bad = {"narration": "艾拉那雙碧綠的眼眸看著他，「你呢？」}}_{你打算怎麼做？", "target_kind": "npc", "target_name": "艾拉", "deltas": []}
        got = pt.check_turn(bad, info, [])
        for key in ("問玩家", "人稱", "亂碼", "外貌", "反問"):
            self.assertIn(key, got)
        good = {"narration": "艾拉撥開銀白長髮，低聲說：「橋斷了，往北繞。」", "target_kind": "npc", "deltas": []}
        self.assertEqual(pt.check_turn(good, info, []), {})
        self.assertIn("截斷", pt.check_turn({"narration": "她轉身走向"}, info, []))
        mine = {"narration": "亞瑟問：「妳知道路嗎？」艾拉點頭說：「往北走，過了橋就是。」", "target_kind": "npc",
                "target_name": "艾拉", "deltas": []}
        self.assertNotIn("反問", pt.check_turn(mine, info, []))   # 主角的問句不算（0.12.0）

    def test_manual_relay_section(self):
        g = self.game
        relay = g.llm = nar.ManualRelay()

        def answer(p):
            reply = "故事。\n【節摘要】主角在酒館打聽消息。" if "【節摘要】" in p["prompt"] else "故事。"
            threading.Timer(0.02, relay.submit, args=(reply,)).start()
        relay.on_prompt = answer
        for _ in range(3):
            g.play("", lambda t: None, forced=self.forced())
        self.assertTrue(g.sections)
        self.assertEqual(g.sections[0]["text"], "主角在酒館打聽消息。")
        self.assertNotIn("_relay_section", g.turns[-1])

    def test_api_sends_only_standard_params(self):
        api = nar.ApiClient("http://127.0.0.1:1/v1", KEY, "m", timeout=1)
        sent = {}

        def fake(req, timeout=None):
            sent.update(json.loads(req.data.decode("utf-8")))
            raise OSError("stop")
        with mock.patch("urllib.request.urlopen", fake), self.assertRaises(Exception):
            api.complete([{"role": "user", "content": "x"}], appinfo.default_config()["sampling"]["narrate"])
        self.assertIn("temperature", sent)
        self.assertFalse({"min_p", "repeat_penalty", "dry_multiplier"} & set(sent))


class SmallGpuTests(unittest.TestCase):
    def setUp(self):
        self.cfg = appinfo.default_config()
        self.game = Game(load_scenario(_paths.DATA, _paths.SID), None, self.cfg)

    def forced(self):
        return GenerateTests.forced(self)

    def test_presets_carry_memory_settings(self):
        import sys_config as configfile
        by_id = {p["id"]: p for p in configfile.PRESETS}
        for tier in ("cpu", "4g"):
            v = by_id[tier]["values"]
            self.assertEqual((v["game.memory.recent_turns"], v["game.memory.summary_chunk"], v["game.suggestions"]),
                             (3, 3, "manual"))
        for p in configfile.PRESETS:                                              # 每個值都是合法的設定
            for k, v in p["values"].items():
                configfile.coerce(k, v, _paths.ROOT / "bin")

    def test_vram_warning(self):
        import eng_hardware as hw
        four = {"gpus": [{"name": "GTX 1050 Ti", "vram_gb": 4}]}
        self.assertEqual(hw.vram_warning(3.2, 4, 8192, "q8_0", 99, four), "")     # 4G 檔次的推薦組合不警告
        self.assertIn("建議顯存 8 GB", hw.vram_warning(7.4, 8, 8192, "q8_0", 99, four))
        self.assertIn("Context", hw.vram_warning(3.2, 4, 65536, "none", 99, four))
        self.assertEqual(hw.vram_warning(7.4, 8, 8192, "q8_0", 0, four), "")      # 全部用 CPU
        self.assertEqual(hw.vram_warning(7.4, 8, 8192, "q8_0", 99, {"gpus": []}), "")

    def test_location_layering(self):
        g = self.game
        seen = {}

        class LLM(FakeJsonLLM):
            def stream(self, msgs, sampling, on_token, stop=None):
                seen["msgs"] = msgs
                return "故事。"
        g.llm = LLM()
        g.cfg["game"]["memory"]["full_locations_max"] = 100
        g.play("", lambda t: None, forced=self.forced())
        self.assertNotIn("【附近地點】", seen["msgs"][-1]["content"])
        g.cfg["game"]["memory"]["full_locations_max"] = 1
        g.play("", lambda t: None, forced=self.forced())
        here = g.scen.locations[g.state["location"]]
        self.assertIn("【附近地點】", seen["msgs"][-1]["content"])
        self.assertIn(here["desc"][:20], seen["msgs"][-1]["content"])
        self.assertNotIn(here["desc"][:20], seen["msgs"][0]["content"])          # 系統 prompt 只有名稱

    def test_token_estimate_calibrates(self):
        """0.11.0：模型回報的 prompt tokens 校正估計值（實測 Gemma 約 0.86 倍），預算扣的是這回合真正的回應上限。"""
        g = self.game

        class LLM(FakeJsonLLM):
            def stream(self, msgs, sampling, on_token, stop=None):
                self.last_stats = {"prompt_n": 100, "cache_n": int(self.est * 0.8) - 100}   # 實際＝估計的 0.8 倍
                return "故事。"
        g.llm = LLM()
        orig = g._fit_budget

        def fit(record, scan, lore):
            msgs = orig(record, scan, lore)
            g.llm.est = record["prompt_estimate"]
            return msgs
        g._fit_budget = fit
        g.play("", lambda t: None, forced=self.forced())
        self.assertAlmostEqual(g.tok_ratio, 0.8, places=2)
        g.play("", lambda t: None, forced=self.forced())
        self.assertAlmostEqual(g.tok_ratio, 0.8, places=2)
        self.assertEqual(g.prompt_budget(), int(g.cfg["server"]["ctx_size"]) - g._reply_tokens(False) - 512)
        self.assertLess(g._reply_tokens(False), g._reply_tokens(True))                 # 結局回合留比較多
        import tempfile                                                                # 0.11.1：讀檔後從回合紀錄重算
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d:
            g.save(Path(d) / "s.json")
            g2 = Game.load(Path(d) / "s.json", _paths.DATA, None, self.cfg)
        self.assertAlmostEqual(g2.tok_ratio, 0.8, places=2)

    def test_over_budget_compresses_early(self):
        g = self.game
        g.cfg["game"]["memory"].update(recent_turns=6, summary_chunk=2)
        for _ in range(4):
            g.play("", lambda t: None, forced=self.forced())
        g.cfg["server"]["ctx_size"] = 3000                                       # 預算很小：要略去舊原文
        g.play("", lambda t: None, forced=self.forced())
        trimmed = g.turns[-1].get("trimmed", [])
        self.assertTrue(any("提早壓縮" in t for t in trimmed), trimmed)
        self.assertTrue(g._early_chunk)
        g.llm = FakeJsonLLM({"summary": "早一點壓縮", "threads_resolved": [], "threads_new": [], "errors": []})
        g._maybe_summarize(); g.wait_memory()
        self.assertEqual([(s["from"], s["to"]) for s in g.sections], [(0, 2)])  # 視窗還沒滿 6＋2 就先壓縮
        self.assertFalse(g._early_chunk)

    def test_input_modes(self):
        from game_prompts import build_intent_request
        g = self.game
        _, _, opts = build_intent_request(g.scen, g.state, "你好", "", mode="say")
        other = g.scen.builtin("other")["id"]
        for a, refs in opts.items():
            if a != other:
                self.assertTrue(refs and all(r.startswith("npc:") for r in refs), (a, refs))
        g.llm = FakeJsonLLM()
        intent = g.parse_intent("她輕聲哼起歌", mode="narrate")
        self.assertEqual((intent["action"], intent["source"]), (other, "narrate"))
        self.assertEqual(g.llm.calls, [])                                         # 敘事模式不呼叫模型

    def test_progress_flags_and_quests(self):
        import game_suggest as sug
        g = self.game
        ev = {"id": "x", "when": "flags.test_flag and player.武勇 >= 1"}
        self.assertEqual(sug.event_progress(g.scen, g.state, ev), 0.0)
        g.state["flags"]["test_flag"] = True
        self.assertEqual(sug.event_progress(g.scen, g.state, ev), 1.0)
        q = g.scen.quests[0]
        ev = {"id": "y", "when": f"quests.{q['id']}.status == 'done'"}
        g.state.setdefault("quests", {})[q["id"]] = {"status": "active", "stage": 0, "deadline": None}
        self.assertEqual(sug.event_progress(g.scen, g.state, ev), 0.0)
        if len(q["stages"]) > 1:
            g.state["quests"][q["id"]]["stage"] = 1
            self.assertAlmostEqual(sug.event_progress(g.scen, g.state, ev), 1 / len(q["stages"]))

    def test_intent_eval_collect(self):
        import tool_intent_eval as ev
        g = self.game
        g.play("我四處看看", lambda t: None, forced=self.forced())
        g.turns[1]["intent"]["source"] = "llm"
        tmp = _paths.temp_dir(self)
        save = g.save(tmp / "eval.json")
        cases = tmp / "intent_cases.json"
        self.assertEqual(ev.collect(save, cases), 1)
        self.assertEqual(ev.collect(save, cases), 0)                              # 同一回合不重複收
        c = ev.load_cases(cases)[0]
        self.assertEqual((c["input"], c["expected"]), ("我四處看看", None))
        self.assertIn("location", c["state"])


class NarrativeServerTests(unittest.TestCase):
    """網頁版用連線 API（假的 API 伺服器）當敘事來源：金鑰、回合、生成器、用量、切換成無 AI。"""

    @classmethod
    def setUpClass(cls):
        from _server import AppServer
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), FakeApi)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        cls.tmp = _paths.temp_dir(None, "lbnarr_")
        (cls.tmp / "bin" / "models").mkdir(parents=True)
        cls.cfg = cls.tmp / "config.json"
        cfg = appinfo.default_config()
        cfg["game"]["scenario"] = _paths.SID
        cfg["narrative"] = {"source": "api", "api": {"base_url": f"http://127.0.0.1:{cls.httpd.server_port}/v1",
                                                     "model": "fake-model", "timeout": 10}}
        appinfo.write_json(cls.cfg, cfg)
        nar.write_secret("api_key", KEY)
        FakeApi.script = {}
        cls.srv = AppServer("--port", "8797", "--config", str(cls.cfg),
                            env={"LOREBOX_BIN": str(cls.tmp / "bin")}, log=_paths.OUT / "test_narrative_server.log")
        cls.wait_engine("ready")

    @classmethod
    def tearDownClass(cls):
        cls.srv.stop()
        cls.httpd.shutdown()
        nar.write_secret("api_key", "")

    @classmethod
    def wait_engine(cls, state):
        import time
        for _ in range(100):
            eng = cls.srv.api("/api/config")["engine"]
            if eng["state"] == state:
                return eng
            time.sleep(0.1)
        raise AssertionError(f"引擎沒有變成 {state}：{eng}")

    def test_api_source_end_to_end(self):
        from _server import ApiError
        conf = self.srv.api("/api/config")
        self.assertEqual(conf["engine"]["source"], "api")
        self.assertEqual((conf["narrative"]["source"], conf["narrative"]["key_set"]), ("api", True))
        self.assertNotIn(KEY, json.dumps(conf, ensure_ascii=False))                   # 金鑰全文不出現在畫面資料
        self.assertTrue(any(f["key"] == "narrative.source" for f in conf["fields"]))
        self.srv.api("/api/new", {"scenario": _paths.SID})
        FakeApi.script = {"content": "API 寫的故事。"}
        events = self.srv.api("/api/turn", {"action": "等待", "target": "here"})
        done = next(e for e in events if e["type"] == "done")
        self.assertEqual(done["turn"]["narration"], "API 寫的故事。")
        usage = self.srv.api("/api/config")["narrative"]["usage"]
        self.assertGreater(usage["calls"], 0)
        FakeApi.script = {"json": '{"setting": "一個漂浮在雲海上的群島世界"}'}
        out = self.srv.api("/api/generate", {"kind": "setting", "idea": "天空群島"})
        self.assertEqual(out["fields"]["setting"], "一個漂浮在雲海上的群島世界")
        with self.assertRaises(ApiError):
            self.srv.api("/api/relay", {"text": "x"})                                 # 不是手動拋接
        # 切換成無 AI：要重載才生效
        conf = self.srv.api("/api/config", {"values": {"narrative.source": "none"}})
        self.assertIn("敘事來源", conf["restart_needed"])
        self.srv.api("/api/engine/restart", {})
        self.assertEqual(self.wait_engine("offline")["source"], "none")
        events = self.srv.api("/api/turn", {"action": "等待", "target": "here"})
        sug = next(e for e in events if e["type"] == "suggestions")
        self.assertTrue(sug["options"])                                               # 無 AI：列出可用行動
        conf = self.srv.api("/api/narrative/key", {"key": ""})
        self.assertFalse(conf["narrative"]["key_set"])
        nar.write_secret("api_key", KEY)

    def test_relay_window_closed_cancels_turn(self):
        """0.11.1：手動拋接等待貼回時關掉或重新整理視窗：串流送 ping 察覺斷線、整回合取消、放開鎖（以前要重開程式）。"""
        import http.client
        import time
        from urllib.parse import urlparse
        self.srv.api("/api/config", {"values": {"narrative.source": "manual"}})
        self.srv.api("/api/engine/restart", {})
        self.wait_engine("ready")
        self.srv.api("/api/new", {"scenario": _paths.SID})
        before = self.srv.api("/api/current")["turns"]
        u = urlparse(self.srv.url)
        conn = http.client.HTTPConnection(u.hostname, u.port, timeout=10)
        conn.request("POST", "/api/turn", json.dumps({"action": "等待", "target": "here"}),
                     {"Content-Type": "application/json", "X-LoreBox": "1"})
        sock = conn.sock
        resp = conn.getresponse()
        while True:
            ev = json.loads(resp.fp.readline())
            if ev["type"] == "relay":
                break
        with self.assertRaises(Exception):
            self.srv.api("/api/save", {"name": "relay_busy"})                     # 回合進行中：鎖住
        resp.close()                                                              # 關掉視窗
        sock.close()
        for _ in range(60):
            try:
                self.srv.api("/api/save", {"name": "relay_free", "overwrite": True})
                break
            except Exception:   # noqa: BLE001
                time.sleep(0.25)
        else:
            self.fail("關掉視窗後回合沒有取消，鎖一直沒放開")
        self.assertEqual(self.srv.api("/api/current")["turns"], before)           # 回合沒有成立
        self.srv.api("/api/config", {"values": {"narrative.source": "api"}})
        self.srv.api("/api/engine/restart", {})
        self.wait_engine("ready")
