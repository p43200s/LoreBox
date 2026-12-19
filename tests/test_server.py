"""網頁伺服器的 API（離線模式，不需要模型）：遊戲回合、環境設定，以及模型管理的完整流程——
從網址加入並下載（本機假伺服器）、加入電腦上的檔案（直接使用／複製）、啟用、編輯、刪除、移出清單。

用暫存的 bin、設定檔、自訂模型清單，不會動到玩家的設定；遊戲的自動存檔會寫到 data\\saves。"""
import http.server
import json
import os
import shutil
import subprocess
import sys
import threading
import urllib.parse
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # 用 -I 執行時也找得到 _paths
import _paths  # noqa: E402
import sys_appinfo as appinfo  # noqa: E402
from _server import ApiError, AppServer  # noqa: E402

BODY = b"GGUF" + b"x" * 5000


class _Files(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_HEAD(self):
        self.send_response(200)
        self.send_header("Content-Length", str(len(BODY)))
        self.end_headers()

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Length", str(len(BODY)))
        self.end_headers()
        self.wfile.write(BODY)


class ServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = _paths.temp_dir(None, "lbsrv_")
        cls.bin = cls.tmp / "bin"
        (cls.bin / "models").mkdir(parents=True)
        cls.cfg = cls.tmp / "config.json"
        cfg = appinfo.default_config()
        cfg["game"]["scenario"] = _paths.SID
        appinfo.write_json(cls.cfg, cfg)
        cls.user = cls.tmp / "models_user.json"
        cls.outside = cls.tmp / "elsewhere"
        cls.outside.mkdir()
        cls.files = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Files)
        threading.Thread(target=cls.files.serve_forever, daemon=True).start()
        cls.file_url = f"http://127.0.0.1:{cls.files.server_address[1]}/dl/"
        _paths.OUT.mkdir(parents=True, exist_ok=True)
        env = {"LOREBOX_BIN": str(cls.bin), "LOREBOX_USER_MODELS": str(cls.user),
               "LOREBOX_HW": json.dumps({"gpus": [{"name": "Test GPU", "vram_gb": 4.0, "vendor": "nvidia",
                                                    "driver": "560.0"}], "ram_gb": 16, "cpu": "Test", "threads": 8})}
        cls.srv = AppServer("--offline", "--port", "8790", "--config", str(cls.cfg), env=env,
                            log=_paths.OUT / "test_server.log")

    def test_api_garbage_input(self):
        """0.11.2：每個遊戲 API 收到格式錯誤的內容（不是物件、型別錯、超長、不存在的對象、壞掉的 JSON）都回乾淨的
        錯誤（4xx），不能是 500，伺服器之後照常運作、不卡鎖。會改玩家資料夾或開外部程式的 API 不列入。"""
        import urllib.request
        self.srv.api("/api/new", {"scenario": _paths.SID})
        game = ["turn", "reroll", "undo", "redo", "summon", "summon_cancel", "send_off", "send_off_cancel", "order",
                "order_cancel", "quest_accept", "quest_accept_cancel", "quest_abandon", "quest_abandon_cancel", "create",
                "created_remove", "card", "card_blank", "card_import", "export", "suggest", "generate", "load", "new",
                "relay", "relay_reset", "heartbeat", "debug", "narration", "assist", "entity_add", "known", "edit"]
        shop = ["workshop/refs_preview", "workshop/file", "workshop/create", "workshop/rename_id", "workshop/order",
                "workshop/delete"]
        long = "長" * 5000
        bodies = [[], "字串", 123, None, {"action": 123, "target": []}, {"action": "不存在", "target": "npc:不存在"},
                  {"npc": {"a": 1}, "reason": ["x"]}, {"npc": long, "reason": long}, {"qid": 5}, {"id": None},
                  {"kind": "character", "fields": []}, {"kind": "character", "fields": {"name": 5}},
                  {"kind": "不存在", "fields": {"name": "x"}}, {"scenario": 5}, {"scenario": "不存在.不存在"},
                  {"name": "../../x"}, {"text": 5, "id": []}, {"world": "__不存在的世界__", "path": "../../x.json"},
                  {"world": 5, "path": None, "data": "x"}, {"move": 5, "target": {}}, {"cid": [], "values": "x"}]
        bad = []

        def post(path, raw: bytes):
            req = urllib.request.Request(self.srv.url.rstrip("/") + "/api/" + path, data=raw,
                                         headers={"Content-Type": "application/json", "X-LoreBox": "1"})
            try:
                with urllib.request.urlopen(req, timeout=30) as r:
                    r.read()
                    return r.status, ""
            except urllib.error.HTTPError as e:
                return e.code, e.read().decode("utf-8", errors="replace")[:200]
        for path in game + shop:
            for b in bodies:
                code, text = post(path, json.dumps(b, ensure_ascii=False).encode("utf-8"))
                if code >= 500:
                    bad.append(f"{path} {json.dumps(b, ensure_ascii=False)[:60]} → {code} {text}")
            code, text = post(path, b"{not json")
            if code >= 500:
                bad.append(f"{path} 壞掉的 JSON → {code} {text}")
        q = urllib.parse.quote
        for path in ["turns?before=abc", "turns?before=-5", "turns?before=99999", "card?id=", f"card?id={q('不存在')}",
                     f"card?id={q('../x')}", f"card_blank?scenario={q('不存在.劇本')}", "card_blank",
                     f"workshop/file?world={q('../..')}&path={q('../x.json')}", "workshop/file?world=&path=",
                     f"workshop/files?world={q(_paths.WORLD)}&paths={q('../a,,b')}", "workshop/validate?world=",
                     f"workshop/refs?world={q(_paths.WORLD)}&path={q('不存在.json')}", "workshop/names?world=",
                     f"workshop/check_expr?src={q('(((')}&template=x", f"workshop/check_expr?src={q(long[:2000])}"]:
            try:
                with urllib.request.urlopen(urllib.request.Request(
                        self.srv.url.rstrip("/") + "/api/" + path, headers={"X-LoreBox": "1"}), timeout=30) as r:
                    r.read()
            except urllib.error.HTTPError as e:
                if e.code >= 500:
                    bad.append(f"GET {path} → {e.code} {e.read().decode('utf-8', errors='replace')[:200]}")
        self.assertEqual(bad, [], "\n".join(bad[:30]))
        self.srv.api("/api/new", {"scenario": _paths.SID})                 # 沒有卡住鎖
        self.assertTrue(self.srv.api("/api/turn", {"action": "等待", "target": "here"}))
        self.assertTrue(self.srv.api(f"/api/workshop/validate?world={urllib.parse.quote(_paths.WORLD)}")["ok"])

    def test_story_pages(self):
        """故事很長時 /api/state 只帶最後 STORY_PAGE 回合，更早的用 /api/turns 往前載入。"""
        import app
        self.srv.api("/api/new", {"scenario": _paths.SID})
        for _ in range(app.STORY_PAGE + 5):
            self.srv.api("/api/turn", {"action": "等待", "target": "here"})
        st = self.srv.api("/api/state")
        total = app.STORY_PAGE + 6
        self.assertEqual((st["turns_total"], st["turns_from"], len(st["turns"])), (total, 6, app.STORY_PAGE))
        r = self.srv.api(f"/api/turns?before={st['turns_from']}")
        self.assertEqual((r["from"], len(r["turns"])), (0, 6))
        self.assertEqual(r["turns"][0]["turn"], 0)
        self.assertEqual(st["turns"][0]["turn"], 6)

    def test_single_instance(self):
        """同一份設定再啟動一次：不另開伺服器，回報（並開啟）執行中那一個的網址後結束。"""
        second = AppServer("--offline", "--port", "8796", "--config", str(self.cfg))
        self.assertEqual(second.proc.wait(30), 0)
        self.assertEqual(second.url, self.srv.url)
        self.assertTrue(any("已經在執行" in x for x in second.lines), second.lines)
        # 開發者主控台也不能同時執行
        r = subprocess.run([str(_paths.PYTHON), "-I", "-B", str(_paths.SRC / "main.py"), "--offline",
                            "--config", str(self.cfg)], capture_output=True, timeout=60,
                           env={**os.environ, "PYTHONIOENCODING": "utf-8"}, stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 1)
        self.assertIn("已經在執行", r.stdout.decode("utf-8"))

    @classmethod
    def tearDownClass(cls):
        cls.srv.stop()
        cls.files.shutdown()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def api(self, path, body=None):
        return self.srv.api(path, body)

    def row(self, setup, file):
        return next((m for m in setup["catalog"] if m["file"] == file), None)

    def disk_cfg(self):
        return json.loads(self.cfg.read_text(encoding="utf-8"))

    # --- 遊戲 ---

    def test_a0_broken_save(self):
        """讀不進來的存檔回傳原因（不是 500），目前的遊戲不受影響；autosave 不能當手動存檔名稱。"""
        before = self.api("/api/current")
        bad = appinfo.SAVES / f"{_paths.SID}__壞掉的檔.json"
        bad.parent.mkdir(parents=True, exist_ok=True)
        for content in ("{這不是 JSON", json.dumps({"version": 1, "scenario": "不存在.劇本", "turns": []})):
            bad.write_text(content, encoding="utf-8")
            with self.subTest(content=content[:10]), self.assertRaises(ApiError) as cm:
                self.api("/api/load", {"scenario": _paths.SID, "name": "壞掉的檔"})
            self.assertEqual(cm.exception.status, 400)
            self.assertIn("讀不進來", str(cm.exception))
        bad.unlink()
        self.assertEqual(self.api("/api/current")["scenario_id"], before["scenario_id"])
        with self.assertRaises(ApiError):
            self.api("/api/save", {"name": "AutoSave"})
        self.api("/api/save", {"name": "同名"})                      # 同名存檔：要明確要求覆蓋
        with self.assertRaises(ApiError) as cm:
            self.api("/api/save", {"name": "同名"})
        self.assertEqual(cm.exception.status, 409)
        self.assertTrue(self.api("/api/save", {"name": "同名", "overwrite": True})["ok"])
        self.api("/api/delete_save", {"scenario": _paths.SID, "name": "同名"})

    def test_a1_new_game_player_name(self):
        """開新局時輸入主角名字：只套用在這一局的主角；說書人知道原名指的就是主角。"""
        st = self.api("/api/new", {"scenario": _paths.SID, "protagonist": "亞瑟", "player_name": "  小明\n"})
        self.assertEqual(st["player"]["name"], "小明")
        st = self.api("/api/new", {"scenario": _paths.SID, "protagonist": "亞瑟"})
        self.assertEqual(st["player"]["name"], "亞瑟")

    def test_a_state_and_offline_turn(self):
        st = self.api("/api/state")
        self.assertTrue(st["actions"])
        kinds = {t["kind"] for t in st["things"]}
        self.assertTrue({"self", "here", "npc", "object", "exit", "item", "absent"} <= kinds)   # 左鍵選單的對象
        self.assertIn("tick", st["clock"])
        self.assertIsNone(st["mode"])
        talk = next(x for x in st["actions"] if x["id"] == "喝酒請客")
        ref = talk["targets"][0]["ref"]
        self.assertTrue(ref.startswith("npc:"))
        events = self.api("/api/turn", {"action": talk["id"], "target": ref})
        kinds = [e["type"] for e in events]
        self.assertIn("verdict", kinds)
        self.assertIn("done", kinds)
        view = next(e for e in events if e["type"] == "state")["view"]
        self.assertEqual(view["focus"], [talk["targets"][0]["name"]])
        self.assertEqual(view["turns"][-1]["target"], ref)
        self.api("/api/undo", {})

    def test_a3_quests_and_trade_view(self):
        """畫面狀態有任務清單；放棄不是進行中的任務會被拒絕；交易行動的對象是「人物＋物品」。"""
        st = self.api("/api/new", {"scenario": _paths.SID, "protagonist": "亞瑟"})
        self.assertIsInstance(st["quests"], list)
        with self.assertRaises(ApiError) as cm:
            self.api("/api/quest_abandon", {"quest": "沒有這個任務"})
        self.assertEqual(cm.exception.status, 400)
        give = next(a for a in st["actions"] if a["builtin"] == "give")
        self.assertTrue(all(t["ref"].startswith("offer:") for t in give["targets"]))
        self.assertIn("（給", give["targets"][0]["name"])
        # 這裡留下的東西、人物身上的東西（0.14.0 拿掉了錢與商店）
        self.assertNotIn("money", st["player"])
        self.assertEqual(st["drops"], [])
        c = self.api("/api/card?id=" + urllib.parse.quote("巴林"))
        self.assertNotIn("shop", c)
        self.assertIn("精鋼長劍", [x["name"] for x in c["inv"]])
        # 0.13.0：路線圖只有去過的與相鄰的地點；這裡接得到的委託；這一局的說書人設定
        m = self.api("/api/map")
        here = st["location"]["id"]
        self.assertEqual(m["here"], here)
        self.assertTrue(any(n["here"] and n["visited"] for n in m["nodes"]))
        self.assertTrue(any(not n["visited"] for n in m["nodes"]))
        self.assertIsInstance(st["offers"], list)
        self.assertEqual(st["narration"]["current"], st["narration"]["base"])
        v = self.api("/api/narration", {"values": {"view": "omniscient", "preset": "wuxia"}})
        self.assertEqual(v["narration"]["current"]["view"], "omniscient")
        with self.assertRaises(ApiError):
            self.api("/api/narration", {"values": {"style": "x"}})
        v = self.api("/api/narration", {"values": dict(st["narration"]["base"])})
        self.assertEqual(v["narration"]["current"], v["narration"]["base"])

    def test_a4_custom_protagonist_and_created(self):
        """自創主角開新局、人物卡匯出入；建立與移除 AI 新增事物。"""
        q = urllib.parse.quote(_paths.SID)
        blank = self.api(f"/api/card_blank?scenario={q}")
        self.assertEqual(blank["card"]["name"], "")
        with self.assertRaises(ApiError):                                  # 沒填名字
            self.api("/api/new", {"scenario": _paths.SID, "custom": blank["card"]})
        card = {**blank["card"], "name": "流浪劍客", "brief": "背著斷劍的旅人"}
        st = self.api("/api/new", {"scenario": _paths.SID, "custom": card})
        self.assertEqual(st["player"]["name"], "流浪劍客")
        out = self.api("/api/card_export", {"name": "測試劍客"})
        self.assertEqual(out["file"], "測試劍客.json")
        self.assertIn("測試劍客.json", [c["file"] for c in self.api("/api/cards")["cards"]])
        imp = self.api("/api/card_import", {"file": out["file"], "scenario": _paths.SID})
        self.assertEqual((imp["card"]["name"], imp["notes"]), ("流浪劍客", []))
        with self.assertRaises(ApiError):
            self.api("/api/card_import", {"file": "../saves/autosave.json", "scenario": _paths.SID})
        res = self.api("/api/create", {"kind": "character", "fields": {"name": "老漁夫", "brief": "補網的老人"}})
        cid = res["created"]["id"]
        self.assertIn(cid, [x["id"] for x in res["view"]["created"]])
        res = self.api("/api/created_remove", {"id": cid})
        self.assertEqual(res["removed"], ["老漁夫"])
        self.assertEqual(res["view"]["created"], [])
        with self.assertRaises(ApiError):
            self.api("/api/created_remove", {"id": cid})

    def test_a6_player_edits_and_strangers(self):
        """0.15.0：遊戲中新增人物、物品、地點；修改物品、地點；不認識的人在畫面上顯示稱呼、可以手動標記認識。"""
        self.api("/api/new", {"scenario": _paths.SID})
        res = self.api("/api/entity_add", {"kind": "item", "fields": {"name": "舊懷錶", "desc": "停在三點", "count": 2}})
        iid = res["created"]["id"]
        self.assertIn(iid, [t["ref"][5:] for t in res["view"]["things"] if t["kind"] == "item"])
        res = self.api("/api/entity_add", {"kind": "location", "fields": {"name": "秘密小屋"}})
        lid = res["created"]["id"]
        res = self.api("/api/entity_add", {"kind": "character", "card": {"name": "神秘旅人", "gender": "男"}})
        self.assertTrue(next(n for n in res["view"]["npcs"] if n["id"] == res["created"]["id"])["known"])
        st = self.api("/api/edit", {"kind": "item", "id": iid, "values": {"name": "金懷錶", "count": 5}})
        it = next(t for t in st["things"] if t["ref"] == f"item:{iid}")
        self.assertEqual((it["name"], it["count"]), ("金懷錶", 5))
        with self.assertRaises(ApiError):                                  # 世界原本的地點不能改出口
            self.api("/api/edit", {"kind": "location", "id": st["location"]["id"], "values": {"exits": [lid]}})
        st = self.api("/api/edit", {"kind": "location", "id": st["location"]["id"], "values": {"name": "改名的地方"}})
        self.assertEqual(st["location"]["name"], "改名的地方")
        cid = st["npcs"][0]["id"]
        st = self.api("/api/known", {"id": cid})
        self.assertTrue(next(x for x in st["npcs"] if x["id"] == cid)["known"])
        with self.assertRaises(ApiError):
            self.api("/api/known", {"id": "沒有這個人"})
        # 編輯對話框的內容：新增的地點有出口清單；物品有數量；世界原本的地點沒有出口清單
        info = self.api(f"/api/edit_info?kind=location&id={urllib.parse.quote(lid)}")
        self.assertTrue(info["made"])
        self.assertEqual(info["exits"], [st["location"]["id"]])
        self.assertIn(st["location"]["id"], [x[0] for x in info["options"]])
        self.assertNotIn("exits", self.api(f"/api/edit_info?kind=location&id={urllib.parse.quote(st['location']['id'])}"))
        self.assertEqual(self.api(f"/api/edit_info?kind=item&id={urllib.parse.quote(iid)}")["count"], 5)
        with self.assertRaises(ApiError):
            self.api("/api/edit_info?kind=character&id=x")
        # 匯出人物卡：任何人物都可以（遊戲中新增的人物帶回工坊）
        out = self.api("/api/card_export", {"name": "測試匯出旅人", "id": res["created"]["id"]})
        f = _paths.DATA / "cards" / out["file"]
        self.addCleanup(f.unlink, True)
        self.assertEqual(json.loads(f.read_text(encoding="utf-8"))["card"]["name"], "神秘旅人")
        with self.assertRaises(ApiError):
            self.api("/api/card_export", {"name": "x", "id": "沒有這個人"})

    def test_a2_card_summon_export(self):
        """人物檢視與修改、安排出場佇列、回合的 at、故事匯出、開新局預覽、全域預設。"""
        self.api("/api/new", {})
        st = self.api("/api/state")
        self.assertTrue(st["turns"][0]["at"]["time"])
        absent = next(n for n in st["npcs"] if not n["present"])
        self.assertNotIn("location", absent)                         # 不在場人物不給位置
        card = self.api(f"/api/card?id={urllib.parse.quote(absent['id'])}")
        self.assertEqual(card["name"], absent["name"])
        self.assertEqual(len(card["rel"]), 2)                         # 雙向關係
        self.assertNotIn("location", card)
        rel = card["rel"][0]["stats"][0]
        path = f"rel.{card['rel'][0]['from']}.{card['rel'][0]['to']}.{rel['id']}"
        res = self.api("/api/card", {"id": absent["id"], "brief": "改過的簡介", "stats": {path: 42}})
        self.assertEqual(res["card"]["brief"], "改過的簡介")
        self.assertEqual(res["card"]["rel"][0]["stats"][0]["value"], 42)
        with self.assertRaises(ApiError):
            self.api("/api/card", {"id": absent["id"], "stats": {"flags.x": 1}})
        view = self.api("/api/summon", {"npc": absent["id"], "reason": "路過"})
        self.assertEqual(view["summons"], [{"id": absent["id"], "name": absent["name"], "reason": "路過"}])
        self.assertTrue(next(n for n in view["npcs"] if n["id"] == absent["id"])["summoned"])
        view = self.api("/api/summon_cancel", {"npc": absent["id"]})
        self.assertEqual(view["summons"], [])
        self.api("/api/summon", {"npc": absent["id"]})
        events = self.api("/api/turn", {"action": "等待", "target": "here"})
        view = next(e for e in events if e["type"] == "state")["view"]
        self.assertTrue(next(n for n in view["npcs"] if n["id"] == absent["id"])["present"])
        out = self.api("/api/export", {"format": "txt", "with_input": False, "with_rolls": True})
        self.assertTrue(out["file"].endswith(".txt"))
        (_paths.DATA / "exports" / out["file"]).unlink()
        cat = self.api("/api/scenarios")
        sc = next(x for x in cat if not x.get("error") and x["world"] == _paths.WORLD)
        self.assertIn("description", sc)
        self.assertEqual((sc["world"], sc["world_name"]), (_paths.WORLD, "赤焰龍谷"))
        self.assertTrue(sc["world_text"] and sc["title"] and "｜" not in sc["title"])
        nxt = next(x for x in cat if x.get("continues"))
        self.assertIn("legacy", nxt)
        self.assertTrue({"brief", "desc", "location", "opening"} <= set(sc["playable"][0]))
        # 遊戲設定寫入 config.json 後立即作用在目前的遊戲（不必開新局）；/api/settings 只剩除錯開關
        self.api("/api/config", {"values": {"game.show_chance": False, "game.show_numbers": False}})
        self.assertFalse(self.disk_cfg()["game"]["show_chance"])
        st = self.api("/api/state")["settings"]
        self.assertEqual((st["show_chance"], st["show_numbers"]), (False, False))
        self.assertNotIn("nsfw", st)
        self.assertEqual(self.api("/api/settings", {"debug": True, "show_numbers": True}),
                         {**st, "debug": True})
        self.api("/api/config", {"values": {"game.show_chance": True, "game.show_numbers": True}})
        self.api("/api/settings", {"debug": False})
        self.api("/api/new", {})

    def test_a3_factions_and_party(self):
        """狀態附上陣營、立場、同行與時段時刻；詳細資訊可以改陣營（改了立場跟著變）。"""
        self.api("/api/new", {})
        st = self.api("/api/state")
        self.assertEqual([f["name"] for f in st["factions"]], ["王國", "精靈", "矮人", "龍"])
        self.assertEqual(st["player"]["factions"], [{"id": "王國", "name": "王國"}])
        npc = {n["id"]: n for n in st["npcs"]}
        self.assertEqual((npc["莉莉絲"]["stance"], npc["伊格尼斯"]["stance"]), ("盟友", "敵對"))
        self.assertEqual((st["party"], npc["莉莉絲"]["party"]), ([], False))
        self.assertEqual(st["clock"]["slot_skies"], ["dawn", "day", "dusk", "night"])
        card = self.api("/api/card?id=" + urllib.parse.quote("伊格尼斯"))
        self.assertEqual((card["stance"], card["factions"][0]["id"], len(card["faction_options"])), ("敵對", "龍", 4))
        res = self.api("/api/card", {"id": "伊格尼斯", "stats": {"npcs.伊格尼斯.factions": ["王國"]}})
        self.assertEqual((res["card"]["stance"], res["card"]["factions"]), ("盟友", [{"id": "王國", "name": "王國"}]))
        with self.assertRaises(ApiError):
            self.api("/api/card", {"id": "伊格尼斯", "stats": {"npcs.伊格尼斯.factions": ["沒有這個"]}})
        # 莉莉絲：信任提高到門檻後可以邀請同行，狀態的 party 跟著變
        self.api("/api/card", {"id": "莉莉絲", "stats": {"rel.莉莉絲.亞瑟.信任": 30}})
        st = self.api("/api/state")
        invite = next(a for a in st["actions"] if a["builtin"] == "invite")
        events = self.api("/api/turn", {"action": invite["id"], "target": "npc:莉莉絲"})
        view = next(e for e in events if e["type"] == "state")["view"]
        self.assertEqual(view["party"], [{"id": "莉莉絲", "name": "莉莉絲"}])
        self.assertTrue(next(n for n in view["npcs"] if n["id"] == "莉莉絲")["party"])
        self.api("/api/new", {})

    def test_a4_environment_send_off_combo(self):
        """0.6.0：季節與天氣、時段描述、目送離去佇列、組合互動的物品清單與 /api/turn 的 item。"""
        st = self.api("/api/new", {}) and self.api("/api/state")
        self.assertEqual(st["environment"]["season"], "秋")
        self.assertIn(st["environment"]["weather"], {"晴", "多雲", "霧", "細雨"})
        self.assertEqual(st["time"], "星曆742年紅葉月初一・清晨")
        # 目送離去：安排出場的巴林是臨時出場；排隊、取消、再排，下一回合開始時離開
        self.api("/api/summon", {"npc": "巴林"})
        events = self.api("/api/turn", {"action": "等待", "target": "here"})
        view = next(e for e in events if e["type"] == "state")["view"]
        balin = next(n for n in view["npcs"] if n["id"] == "巴林")
        self.assertEqual((balin["present"], balin["temporary"], balin["leaving"]), (True, True, False))
        self.assertFalse(next(n for n in view["npcs"] if n["id"] == "莉莉絲")["temporary"])   # 行程本來就在這裡
        view = self.api("/api/send_off", {"npc": "巴林"})
        self.assertEqual(view["send_offs"], [{"id": "巴林", "name": "巴林", "reason": ""}])
        self.assertTrue(next(n for n in view["npcs"] if n["id"] == "巴林")["leaving"])
        self.assertEqual(self.api("/api/send_off_cancel", {"npc": "巴林"})["send_offs"], [])
        self.api("/api/send_off", {"npc": "巴林", "reason": "回鍛造坊趕工"})
        events = self.api("/api/turn", {"action": "觀察", "target": "here"})   # 不耗時（黃昏巴林照行程本來就會來酒館）
        view = next(e for e in events if e["type"] == "state")["view"]
        self.assertFalse(next(n for n in view["npcs"] if n["id"] == "巴林")["present"])
        self.assertEqual(view["send_offs"], [])
        with self.assertRaises(ApiError):
            self.api("/api/send_off", {"npc": "莉莉絲"})                  # 不是臨時出場
        # 組合互動：第二章走到龍巢（固定灼熱），進入決戰後，有聖水才出現「潑灑聖水」
        self.api("/api/new", {"scenario": f"{_paths.WORLD}.屠龍遠征"})
        for to in ("斷崖山道", "燼滅龍巢"):
            self.api("/api/turn", {"action": "前往", "target": "exit:" + to})
        self.api("/api/turn", {"action": "挑戰遠古紅龍", "target": "npc:伊格尼斯"})
        st = self.api("/api/state")
        self.assertEqual((st["environment"]["weather"], st["mode"]["name"]), ("灼熱", "龍巢決戰"))
        self.assertNotIn("潑灑聖水", [a["id"] for a in st["actions"]])
        self.api("/api/card", {"id": "亞瑟", "stats": {"inv.聖水": 2}})
        st = self.api("/api/state")
        act = next(a for a in st["actions"] if a["id"] == "潑灑聖水")
        self.assertEqual(act["items"], [{"id": "聖水", "name": "聖水", "count": 2, "use": 1}])
        events = self.api("/api/turn", {"action": "潑灑聖水", "target": "npc:伊格尼斯", "item": "聖水"})
        view = next(e for e in events if e["type"] == "state")["view"]
        self.assertEqual(next(t for t in view["player"]["items"] if t["name"] == "聖水")["count"], 1)
        self.assertEqual(next(e for e in events if e["type"] == "verdict")["turn"]["item_name"], "聖水")
        # 戰況：紅龍在敵方、主角與同行者在己方；指揮同行者下一回合的招式，取消後回到自動出招
        cb = view["combat"]
        self.assertIn(cb["tier"], ("碾壓", "優勢", "均衡", "劣勢", "絕望"))
        self.assertEqual(cb["enemies"][0]["ref"], "npc:伊格尼斯")
        self.assertTrue(all(u["foe"] and u["name"].startswith("火蜥蜴") for u in cb["enemies"][1:]))   # 紅龍生命 ≤ 60 時來援
        self.assertEqual(cb["allies"][0]["ref"], "self")
        mate = next(u for u in cb["allies"] if u.get("moves"))
        move = next(m for m in mate["moves"] if any(t["ref"] == "npc:伊格尼斯" for t in m["targets"]))
        view = self.api("/api/order", {"npc": mate["id"], "move": move["id"], "target": "npc:伊格尼斯"})
        order = next(u for u in view["combat"]["allies"] if u["id"] == mate["id"])["order"]
        self.assertEqual((order["move_name"], order["target_name"]), (move["name"], "伊格尼斯"))
        with self.assertRaises(ApiError):
            self.api("/api/order", {"npc": mate["id"], "move": "沒有這招", "target": "npc:伊格尼斯"})
        view = self.api("/api/order_cancel", {"npc": mate["id"]})
        self.assertIsNone(next(u for u in view["combat"]["allies"] if u["id"] == mate["id"])["order"])
        self.api("/api/new", {"scenario": _paths.SID})

    def test_a5_workshop_home(self):
        """工坊首頁：進入編輯後第一次修改前備份一次（再進入一次才會再備份）；刪除到回收桶再永久刪除。"""
        wid = "備份測試"
        wdir = _paths.DATA / "worlds" / wid
        shutil.rmtree(wdir, ignore_errors=True)
        self.addCleanup(shutil.rmtree, wdir, True)
        self.api("/api/workshop/new_world", {"name": wid, "copy_from": _paths.WORLD})
        self.assertIn(wid, [w["id"] for w in self.api("/api/workshop/home")["worlds"]])
        backups = _paths.DATA / "backups" / wid
        world = self.api(f"/api/workshop/file?world={urllib.parse.quote(wid)}&path=world.json")["data"]
        self.api("/api/workshop/open_world", {"world": wid})
        for _ in range(2):
            self.api("/api/workshop/file", {"world": wid, "path": "world.json", "data": world})
        self.assertEqual(len(list(backups.glob("*.zip"))), 1)
        self.api("/api/workshop/open_world", {"world": wid})
        self.api("/api/workshop/file", {"world": wid, "path": "world.json", "data": world})
        self.assertEqual(len(list(backups.glob("*.zip"))), 2)
        self.api("/api/workshop/rename_world", {"world": wid, "name": "改過的名字"})
        entry = self.api("/api/workshop/delete_world", {"world": wid})["entry"]
        home = self.api("/api/workshop/home")
        self.assertNotIn(wid, [w["id"] for w in home["worlds"]])
        self.assertEqual([(t["entry"], t["name"]) for t in home["trash"]], [(entry, "改過的名字")])
        with self.assertRaises(ApiError):
            self.api("/api/workshop/file", {"world": wid, "path": "world.json", "data": world})
        self.api("/api/workshop/purge_trash", {"entry": entry})
        self.assertEqual(self.api("/api/workshop/home")["trash"], [])
        # 0.14.0：AI 生成世界的草稿建立成新世界（不需要模型）；世界卡、人物卡匯出
        draft = {"template": _paths.WORLD, "name": "伺服器測試世界", "setting": "海邊", "opening": "開場",
                 "locations": [{"name": "碼頭", "desc": "d", "exits": ["倉庫"]}, {"name": "倉庫", "desc": "d", "exits": []}],
                 "characters": [{"name": "阿洛", "brief": "主角"}, {"name": "貝拉"}]}
        r = self.api("/api/workshop/ai_world", {"draft": draft})
        self.addCleanup(shutil.rmtree, _paths.DATA / "worlds" / r["world"], True)
        self.assertTrue(r["validation"]["ok"], r["validation"])
        with self.assertRaises(ApiError):
            self.api("/api/ai_world", {"idea": "x"})   # 離線模式沒有模型
        out = self.api("/api/workshop/export_world", {"world": r["world"], "format": "card"})
        self.assertTrue(out["file"].endswith(".lorebox.json"))
        (appinfo.EXPORTS / out["file"]).unlink()
        card = self.api("/api/workshop/export_card", {"world": r["world"], "path": "chr_貝拉.json"})
        self.assertTrue((_paths.DATA / "cards" / card["file"]).is_file())
        # 運算式的可用名稱與即時檢查
        names = {n["name"]: n for n in self.api(f"/api/workshop/names?world={urllib.parse.quote(_paths.WORLD)}")}
        self.assertIn("player.魅力", names)
        self.assertIn("inv.治療藥水", names)
        self.assertEqual(names["rand(a, b)"]["group"], "函式")
        q = lambda src, t="": self.api(f"/api/workshop/check_expr?src={urllib.parse.quote(src)}{t}")["error"]  # noqa: E731
        self.assertEqual(q("player.魅力 >= 3 and '莉莉絲' in party"), "")
        self.assertIn("莉莉絲", q("莉莉絲 in party"))
        self.assertIn("語法錯誤", q("npc.好感 >"))
        self.assertEqual(q("{npc.name}笑了", "&template=1"), "")
        self.assertIn("foo", q("{npc.name}笑了{foo}", "&template=1"))

    def test_b_post_needs_header(self):
        import urllib.error
        import urllib.request
        req = urllib.request.Request(self.srv.url + "api/setup/model_activate", data=b"{}",
                                     headers={"Content-Type": "application/json"})
        with self.assertRaises(urllib.error.HTTPError) as cm:
            urllib.request.urlopen(req, timeout=10)
        self.assertEqual(cm.exception.code, 403)

    def test_b2_static_files(self):
        """只送出三個頁面與 src 裡 web_ 開頭的檔案；程式碼、設定、文件、跳出資料夾的路徑一律 404。"""
        import urllib.error
        import urllib.request

        def get(path):
            try:
                with urllib.request.urlopen(self.srv.url.rstrip("/") + path, timeout=10) as r:
                    return r.status, r.headers.get("Content-Type", ""), r.read()
            except urllib.error.HTTPError as e:
                return e.code, "", b""
        for path in ("/",):
            with self.subTest(path=path):
                code, ctype, body = get(path)
                self.assertEqual(code, 200)
                self.assertIn("text/html", ctype)
                self.assertNotIn(b"{{APP_", body)          # 名稱與版本已代入
        for path in ("/web_app.js", "/web_app.css", "/web_settings.js", "/web_menu.js", "/web_game.js", "/web_workshop.js", "/web_layout.js"):
            with self.subTest(path=path):
                self.assertEqual(get(path)[0], 200)
        for path in ("/app.py", "/sys_appinfo.py", "/app.json", "/default_config.py", "/HANDOFF.md", "/main.py",
                     "/tool_ensure_python.bat", "/web_nope.js", "/../data/config.json", "/%2e%2e/src/app.py",
                     "/web_app.js/../app.py", "/game/", "/workshop/", "/web_launcher.js", "/web_common.js"):
            with self.subTest(path=path):
                self.assertEqual(get(path)[0], 404)

    # --- 模型管理 ---

    def test_c_default_catalog(self):
        s = self.api("/api/setup")
        rows = s["catalog"]
        self.assertTrue(rows)
        self.assertTrue(all(r["source"] == "default" for r in rows))
        self.assertTrue(any(r["fits"] for r in rows))       # 假的 4 GB 顯示卡
        self.assertTrue(any(not r["fits"] for r in rows))
        self.assertFalse(self.user.exists())
        first = rows[0]["file"]
        for path in ("/api/setup/model_edit", "/api/setup/model_remove"):
            with self.subTest(path=path), self.assertRaises(ApiError):   # 預設清單不能改、不能移除
                self.api(path, {"file": first, "values": {"name": "x"}})

    def test_d_add_url_and_download(self):
        s = self.api("/api/setup/model_add", {"url": self.file_url + "net.gguf", "name": "網路模型", "desc": ""})
        r = self.row(s, "net.gguf")
        self.assertEqual((r["source"], r["installed"]), ("user", False))
        self.api("/api/setup/model", {"file": "net.gguf"})
        job = self.srv.wait_job()
        self.assertTrue(job["ok"], job)
        self.assertEqual((self.bin / "models" / "net.gguf").read_bytes(), BODY)
        s = self.api("/api/setup")
        self.assertTrue(self.row(s, "net.gguf")["installed"])
        # 使用中的模型原本不存在 → 下載完自動啟用
        self.assertEqual(self.disk_cfg()["server"]["model"], "net.gguf")
        self.api("/api/setup/model_edit", {"file": "net.gguf", "values": {"name": "改名", "family": "測試系列",
                                                                           "vram_min": "4", "uncensored": True}})
        r = self.row(self.api("/api/setup"), "net.gguf")
        self.assertEqual((r["name"], r["family"], r["vram_min"], r["uncensored"]), ("改名", "測試系列", 4, True))

    def test_e_import_link(self):
        p = self.outside / "外部模型.gguf"
        p.write_bytes(BODY)
        s = self.api("/api/setup/model_import", {"path": str(p), "name": "", "desc": "", "copy": False})
        r = self.row(s, "外部模型.gguf")
        self.assertTrue(r["installed"])
        self.assertTrue(r["path"])
        self.api("/api/setup/model_activate", {"file": "外部模型.gguf"})
        self.assertEqual(self.disk_cfg()["server"]["model"], "外部模型.gguf")
        with self.assertRaises(ApiError) as cm:   # 遊戲資料夾外的檔案不刪
            self.api("/api/setup/model_delete", {"file": "外部模型.gguf"})
        self.assertIn("移出清單", cm.exception.msg)
        with self.assertRaises(ApiError):         # 同一個檔案不能加兩次
            self.api("/api/setup/model_import", {"path": str(p), "copy": False})
        self.api("/api/setup/model_remove", {"file": "外部模型.gguf"})
        self.assertTrue(p.exists())
        self.assertIsNone(self.row(self.api("/api/setup"), "外部模型.gguf"))

    def test_f_import_copy(self):
        p = self.outside / "copy-me.gguf"
        p.write_bytes(BODY * 3)
        self.api("/api/setup/model_import", {"path": str(p), "name": "複製的", "desc": "", "copy": True})
        job = self.srv.wait_job()
        self.assertTrue(job["ok"], job)
        dest = self.bin / "models" / "copy-me.gguf"
        self.assertEqual(dest.read_bytes(), p.read_bytes())
        r = self.row(self.api("/api/setup"), "copy-me.gguf")
        self.assertEqual((r["source"], r["name"], r["path"], r["installed"]), ("user", "複製的", "", True))
        with self.assertRaises(ApiError):         # bin\models 已經有同名檔案
            self.api("/api/setup/model_import", {"path": str(p), "copy": True})
        self.api("/api/setup/model_delete", {"file": "copy-me.gguf"})
        self.assertFalse(dest.exists())
        r = self.row(self.api("/api/setup"), "copy-me.gguf")
        self.assertFalse(r["installed"])          # 刪了檔案，清單上的項目還在
        self.api("/api/setup/model_remove", {"file": "copy-me.gguf"})

    def test_g_local_file_then_list(self):
        (self.bin / "models" / "dropped.gguf").write_bytes(BODY)
        r = self.row(self.api("/api/setup"), "dropped.gguf")
        self.assertEqual(r["source"], "local")
        s = self.api("/api/setup/model_import", {"path": str(self.bin / "models" / "dropped.gguf"), "name": "手動放入",
                                                 "desc": "", "copy": False})
        r = self.row(s, "dropped.gguf")
        self.assertEqual((r["source"], r["name"], r["path"]), ("user", "手動放入", ""))

    def test_h_bad_input(self):
        for body in ({"path": "relative.gguf"}, {"path": str(self.outside / "nope.gguf")}):
            with self.subTest(body=body), self.assertRaises(ApiError):
                self.api("/api/setup/model_import", body)
        with self.assertRaises(ApiError):
            self.api("/api/setup/model_add", {"url": "https://example.com/readme.md"})
        with self.assertRaises(ApiError):
            self.api("/api/setup/model_delete", {"file": "../config.json"})

    def test_i_config_lists_outside_models(self):
        p = self.outside / "for-config.gguf"
        p.write_bytes(BODY)
        self.api("/api/setup/model_import", {"path": str(p), "copy": False})
        cfg = self.api("/api/config")
        opts = next(f for f in cfg["fields"] if f["key"] == "server.model")["options"]
        self.assertIn("for-config.gguf", [o[0] for o in opts])
        self.api("/api/config", {"values": {"server.model": "for-config.gguf"}})
        self.assertEqual(self.disk_cfg()["server"]["model"], "for-config.gguf")


if __name__ == "__main__":
    unittest.main()
