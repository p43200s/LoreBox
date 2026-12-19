"""長期記憶（token 估計、摘要視窗、世界書關鍵字）、劇情建議的事件進度，以及工坊後端（限定路徑讀寫、新增刪除、
驗證、新建世界與劇本）。不需要模型。"""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # 用 -I 執行時也找得到 _paths
import _paths  # noqa: E402
import game_memory as mem  # noqa: E402
import ws_workshop as workshop  # noqa: E402
from game_scenario import file_name, list_scenarios, load_scenario  # noqa: E402
from game_state import new_state  # noqa: E402
from game_suggest import pick_hints  # noqa: E402

W = _paths.WORLD
SID = _paths.SID
CFG = {"recent_turns": 4, "summary_chunk": 2}


class MemoryTests(unittest.TestCase):
    def test_estimate_tokens(self):
        self.assertEqual(mem.estimate_tokens([{"content": "中文字"}]), 3 + 8)
        self.assertEqual(mem.estimate_tokens([{"content": "abcdefgh"}]), 2 + 8)
        self.assertEqual(mem.estimate_tokens([]), 0)

    def test_summary_window(self):
        self.assertIsNone(mem.pending_chunk(6, [], CFG))         # 1 開場＋5 回合，未超過 4＋2
        self.assertEqual(mem.pending_chunk(7, [], CFG), (0, 2))
        self.assertIsNone(mem.pending_chunk(8, [{"from": 0, "to": 2}], CFG))   # 第一節到 2：原文 6 回合，未超過
        self.assertEqual(mem.pending_chunk(9, [{"from": 0, "to": 2}], CFG), (2, 4))

    def test_undo_trims_sections(self):
        s = [{"from": 0, "to": 2, "text": "甲"}, {"from": 2, "to": 4, "text": "甲乙"}]
        self.assertEqual(mem.trim_sections_after_undo(s, 5), s)
        self.assertEqual(mem.trim_sections_after_undo(s, 4), s[:1])
        self.assertEqual(mem.digest_of(s[:1]), {"upto_section": 1, "early": None, "text": "甲"})
        self.assertEqual(mem.digest_of([]), {"upto_section": 0, "early": None, "text": ""})
        self.assertEqual(mem.digest_of(s)["text"], "甲\n甲乙")                        # 各節摘要接起來
        early = {"upto": 1, "text": "早"}
        self.assertEqual(mem.digest_of(s, early)["text"], "早\n甲乙")
        self.assertIsNone(mem.digest_of(s[:0], early)["early"])                    # 涵蓋的節被撤回了

    def test_condense_and_threads(self):
        secs = [{"text": "一" * 300}, {"text": "二" * 300}, {"text": "三" * 300}]
        d = mem.digest_of(secs)
        self.assertEqual(mem.condense_range(d, secs, 800), 2)                         # 壓到剩下不超過六成
        self.assertIsNone(mem.condense_range(d, secs, 1000))
        self.assertIsNone(mem.condense_range(mem.digest_of(secs, {"upto": 2, "text": "早"}), secs, 300))
        msgs = mem.build_condense_request(None, secs, 2, 800)
        self.assertIn("一" * 300, msgs[1]["content"])
        self.assertNotIn("三" * 300, msgs[1]["content"])
        created = [{"id": "ai_甲", "kind": "character", "def": {"name": "甲"}}]
        text, review = mem.parse_section(
            {"summary": "摘要",
             "created": [{"id": "ai_甲", "verdict": "drop", "into": ""}, {"id": "不存在", "verdict": "drop"}],
             "errors": ["寫了拿到劍但背包裡沒有"]}, created, "ai")
        self.assertEqual(text, "摘要")
        self.assertEqual(review["verdicts"], {"ai_甲": {"verdict": "drop", "into": ""}})
        self.assertEqual(review["errors"], ["寫了拿到劍但背包裡沒有"])
        self.assertFalse(review["applied"])
        _, review = mem.parse_section({"summary": "x", "created": [{"id": "ai_甲", "verdict": "keep"}]},
                                      created, "touched")
        self.assertEqual(review["verdicts"], {"ai_甲": {"verdict": "drop"}})          # 只看互動紀錄：沒互動就刪

    def test_key_hit_with_exclude(self):
        self.assertTrue(mem.key_hit(["殘煙"], None, "她彈起《殘煙》"))
        self.assertFalse(mem.key_hit(["殘煙"], ["殘煙裊裊"], "爐上殘煙裊裊"))
        self.assertFalse(mem.key_hit([""], None, "任何文字"))

    def test_lore_selection_runs(self):
        scen = load_scenario(_paths.DATA, SID)
        state = new_state(scen)
        text = mem.lore_scan_text(scen, state, [], "伊格尼斯的弱點", 2)
        picked = mem.select_lore(scen, state, text, 4)
        self.assertLessEqual(len(picked), 4)
        self.assertFalse(any(mem.is_secret(e) and not mem.is_revealed(scen, state, e) for e in picked),
                         "未解鎖的暗盒不能送給說書人")

    def test_hints(self):
        scen = load_scenario(_paths.DATA, SID)
        for h in pick_hints(scen, new_state(scen), 5):
            self.assertTrue(0 <= h["progress"] < 1)
            self.assertTrue(h["hint"])


class WorkshopTests(unittest.TestCase):
    def setUp(self):
        self.data = _paths.copy_data(self)
        self.wdir = workshop.world_dir(self.data, W)

    def test_path_rules(self):
        cases = {
            "world.json": {"kind": "world"},
            "keywords.json": {"kind": "keywords"},
            "chr_莉莉絲.json": {"kind": "character", "id": "莉莉絲"},
            "loc_酒館.json": {"kind": "location", "id": "酒館"},
            "scn_集結啟程.json": {"kind": "scenario", "scenario": "集結啟程"},
            "scn_集結啟程__events.json": {"kind": "events", "scenario": "集結啟程"},
            "scn_集結啟程__chr_x.json": {"kind": "character", "scenario": "集結啟程", "id": "x"},
            "scn_a_b__loc_c_d.json": {"kind": "location", "scenario": "a_b", "id": "c_d"},
        }
        for name, info in cases.items():
            with self.subTest(name=name):
                self.assertEqual(workshop.check_path(name), info)
                kind, sid, eid = info["kind"], info.get("scenario"), info.get("id")
                self.assertEqual(file_name(kind, sid, eid), name)
        for bad in ("../config.json", "characters/x.json", "chr_a b.json", "chr_1a.json", "chr_a-b.json",
                    "scn_a___events.json", "scn_x__lore.json", "lore.json", "saves/x.json", "notes.txt",
                    "world.txt", "C:/x/world.json", "..\\world.json", "", None):
            with self.subTest(bad=bad), self.assertRaises(workshop.WorkshopError):
                workshop.read(self.data, W, bad)
        for bad_world in ("../赤焰龍谷", "nope", ""):
            with self.subTest(world=bad_world), self.assertRaises(workshop.WorkshopError):
                workshop.read(self.data, bad_world, "world.json")

    def test_order(self):
        """人物與劇本的排序存在 world.json 的 order：工坊清單、劇本清單、載入的人物順序都照它；刪除時一併移除。"""
        chars = lambda: [c["id"] for c in next(w for w in workshop.tree(self.data) if w["id"] == W)["characters"]]  # noqa: E731
        scens = lambda: [s["id"] for s in next(w for w in workshop.tree(self.data) if w["id"] == W)["scenarios"]]  # noqa: E731
        before = chars()
        workshop.set_order(self.data, W, "characters", [before[-1], before[0]])
        self.assertEqual(chars(), [before[-1], before[0], *before[1:-1]])
        self.assertEqual(list(load_scenario(self.data, f"{W}.集結啟程", all_characters=True).characters)[:2], [before[-1], before[0]])
        workshop.set_order(self.data, W, "scenarios", list(reversed(scens())))
        self.assertEqual([s.split(".")[1] for s, _ in list_scenarios(self.data) if s.startswith(W + ".")], scens())
        self.assertTrue(workshop.validate(self.data, W)["ok"])
        rel = workshop.create(self.data, W, "character", "路人")
        workshop.set_order(self.data, W, "characters", ["路人", *chars()])
        workshop.delete(self.data, W, rel)
        self.assertNotIn("路人", workshop.read(self.data, W, "world.json")["data"]["order"]["characters"])
        self.assertTrue(workshop.validate(self.data, W)["ok"])
        w = workshop.read(self.data, W, "world.json")["data"]
        w["order"]["characters"].append("沒有這個人")
        workshop.write(self.data, W, "world.json", w)
        self.assertIn("沒有人物「沒有這個人」", str(workshop.validate(self.data, W)))
        with self.assertRaises(workshop.WorkshopError):
            workshop.set_order(self.data, W, "items", [])
        # 0.15.0：地點也能排序；刪除地點時一併移除；改 ID 時排序裡的 id 跟著改
        locs = lambda: [x["id"] for x in next(w for w in workshop.tree(self.data) if w["id"] == W)["locations"]]  # noqa: E731
        w["order"]["characters"].remove("沒有這個人")
        workshop.write(self.data, W, "world.json", w)
        lb = locs()
        workshop.set_order(self.data, W, "locations", [lb[-1], lb[0]])
        self.assertEqual(locs(), [lb[-1], lb[0], *lb[1:-1]])
        self.assertEqual(list(load_scenario(self.data, f"{W}.集結啟程").locations)[0], lb[-1])
        import ws_refs
        ws_refs.rename(self.data, W, "location", lb[-1], "改名地點", apply=True)
        self.assertEqual(workshop.read(self.data, W, "world.json")["data"]["order"]["locations"][0], "改名地點")
        rel = workshop.create(self.data, W, "location", "空地")
        workshop.set_order(self.data, W, "locations", ["空地", *locs()])
        workshop.delete(self.data, W, rel)
        self.assertNotIn("空地", workshop.read(self.data, W, "world.json")["data"]["order"]["locations"])
        self.assertTrue(workshop.validate(self.data, W)["ok"])

    def test_validate_play_effect(self):
        """0.11.0：驗證錯誤標出遊玩時的影響：單一項目的錯誤＝停用那一項，世界設定的錯誤＝劇本不能開始。"""
        acts = workshop.read(self.data, W, "actions.json")["data"]
        acts[0]["when"] = "這不是運算式 +"
        workshop.write(self.data, W, "actions.json", acts)
        v = workshop.validate(self.data, W)
        e = next(x for x in v["errors"] if x["file"] == "actions.json")
        self.assertEqual(e["effect"], "skip")
        w = workshop.read(self.data, W, "world.json")["data"]
        w["calendar"]["time_slots"] = w["calendar"]["time_slots"] + w["calendar"]["time_slots"][:1]
        workshop.write(self.data, W, "world.json", w)
        v = workshop.validate(self.data, W)
        self.assertEqual(next(x for x in v["errors"] if x["file"] == "world.json")["effect"], "fatal")

    def test_create_locations(self):
        """0.11.0：AI 生成的一組地點一次建檔：出口在這一組之間補成雙向，連到已有地點的只寫在新地點；撞名的略過。"""
        made = workshop.create_locations(self.data, W, [
            {"name": "沙之古城", "desc": "被沙暴掩埋的古城", "indoor": False, "exits": ["地底墓穴", "村莊廣場"]},
            {"name": "地底墓穴", "desc": "陰冷的墓穴", "indoor": True, "exits": []},
            {"name": "橡木酒館", "desc": "撞名", "exits": []}])
        self.assertEqual(made, ["loc_沙之古城.json", "loc_地底墓穴.json"])
        city = workshop.read(self.data, W, "loc_沙之古城.json")["data"]
        self.assertEqual([e["to"] for e in city["exits"]], ["地底墓穴", "村莊廣場"])
        tomb = workshop.read(self.data, W, "loc_地底墓穴.json")["data"]
        self.assertEqual(([e["to"] for e in tomb["exits"]], tomb["indoor"]), (["沙之古城"], True))
        self.assertTrue(workshop.validate(self.data, W)["ok"])
        with self.assertRaises(workshop.WorkshopError):
            workshop.create_locations(self.data, W, [{"name": "橡木酒館"}])

    def test_rename_id(self):
        """0.11.0：改 ID 只換完整名稱（值、鍵、運算式的屬性與字串常數、效果欄位），檔案跟著改名，敘述文字不動。"""
        import ws_refs
        prev = ws_refs.rename(self.data, W, "character", "巴林", "老巴林")
        hows = {(h["file"], h["how"]) for h in prev["changes"]}
        self.assertIn(("actions.json", "expr"), hows)                  # npc.id == '巴林'
        self.assertIn(("scn_集結啟程__quests.json", "expr"), hows)     # not npcs.巴林.alive
        self.assertEqual(prev["moves"], [["chr_巴林.json", "chr_老巴林.json"]])
        self.assertTrue(prev["text"])
        self.assertTrue((self.wdir / "chr_巴林.json").exists())         # 預覽不改檔案
        ws_refs.rename(self.data, W, "character", "巴林", "老巴林", apply=True)
        ws_refs.rename(self.data, W, "item", "金幣", "金幣袋", apply=True)   # 效果欄位的鍵 "inv.金幣" 也會改
        self.assertFalse((self.wdir / "chr_巴林.json").exists())
        quests = (self.wdir / "scn_集結啟程__quests.json").read_text(encoding="utf-8")
        self.assertIn("npcs.老巴林.alive", quests)
        self.assertEqual([h for h in ws_refs.find(self.data, W, "金幣") if h["how"] != "text"], [])
        self.assertIn("巴林揮動戰鎚", (self.wdir / "actions.json").read_text(encoding="utf-8"))   # 敘述文字不改
        self.assertTrue(workshop.validate(self.data, W)["ok"])
        # 0.11.1：顯示名稱不跟著改；沒寫 id 的物品寫上新 id、名稱照舊
        self.assertEqual(workshop.read(self.data, W, "chr_老巴林.json")["data"]["name"], "巴林")
        gold = next(x for x in workshop.read(self.data, W, "items.json")["data"] if x.get("id") == "金幣袋")
        self.assertEqual(gold["name"], "金幣")
        for bad in ("莉莉絲", "老巴林", "1號", "a.b"):
            with self.assertRaises(workshop.WorkshopError):
                ws_refs.rename(self.data, W, "character", "老巴林" if bad != "老巴林" else "莉莉絲", bad)

    def test_delete_with_refs(self):
        """0.11.0：刪除時改指向其他地點（並清掉指回自己與重複的出口），或一併移除引用（運算式列為需手動處理）。"""
        import ws_refs
        ws_refs.remove(self.data, W, "location", "神殿", "retarget", "村莊廣場", apply=True)
        workshop.delete(self.data, W, "loc_神殿.json")
        self.assertTrue(workshop.validate(self.data, W)["ok"])
        res = ws_refs.remove(self.data, W, "character", "巴林", "strip")
        self.assertEqual({h["file"] for h in res["manual"]}, {"actions.json", "scn_集結啟程__quests.json"})
        qfile = "scn_集結啟程__quests.json"
        names = [q["name"] for q in workshop.read(self.data, W, qfile)["data"]]
        ws_refs.remove(self.data, W, "character", "巴林", "strip", apply=True)
        workshop.delete(self.data, W, "chr_巴林.json")
        left = [h for h in ws_refs.find(self.data, W, "巴林") if h["how"] in ("key", "value")]
        self.assertEqual(left, [])
        # 0.11.1：任務本身不會因為委託人是他就整個刪掉（只拿掉 giver；用到他的階段整列拿掉）
        quests = workshop.read(self.data, W, qfile)["data"]
        self.assertEqual([q["name"] for q in quests], names)
        self.assertFalse(any(q.get("giver") == "巴林" for q in quests))
        # 必填欄位（開場地點）不拿掉、留給創作者另外選；可選主角那一列只因為 location 指向它不會整列拿掉
        scn = "scn_集結啟程.json"
        before = workshop.read(self.data, W, scn)["data"]
        res = ws_refs.remove(self.data, W, "location", "橡木酒館", "strip")
        req = [h for h in res["manual"] if "必填" in (h.get("text") or "")]
        self.assertTrue(any(h["file"] == scn and "start" in h["where"] for h in req), res["manual"])
        ws_refs.remove(self.data, W, "location", "橡木酒館", "strip", apply=True)
        after = workshop.read(self.data, W, scn)["data"]
        self.assertEqual(after["start"]["location"], "橡木酒館")
        self.assertEqual([p["id"] for p in after["playable"]], [p["id"] for p in before["playable"]])
        # 刪除人物：可選主角那一列（id 是他）整列拿掉
        ws_refs.remove(self.data, W, "character", "莉莉絲", "strip", apply=True)
        self.assertNotIn("莉莉絲", [p["id"] for p in workshop.read(self.data, W, scn)["data"]["playable"]])
        with self.assertRaises(workshop.WorkshopError):
            ws_refs.remove(self.data, W, "character", "莉莉絲", "retarget", "沒有這個人")

    def test_refs_by_kind(self):
        """0.12.0：人物和物品同 ID 時，改 ID 只改到同種類的引用（物品表、背包的鍵不會跟著人物改）。"""
        import ws_refs
        items = workshop.read(self.data, W, "items.json")["data"] + [{"id": "巴林", "name": "巴林像"}]
        workshop.write(self.data, W, "items.json", items)
        scn = "scn_集結啟程.json"
        meta = workshop.read(self.data, W, scn)["data"]
        meta["start"]["items"]["巴林"] = 1
        workshop.write(self.data, W, scn, meta)
        prev = ws_refs.rename(self.data, W, "character", "巴林", "老巴林")
        self.assertFalse([h for h in prev["changes"] if h["file"] in ("items.json", scn) and "items" in h["where"]], prev["changes"])
        ws_refs.rename(self.data, W, "character", "巴林", "老巴林", apply=True)
        self.assertIn("巴林", [x.get("id") for x in workshop.read(self.data, W, "items.json")["data"]])
        self.assertIn("巴林", workshop.read(self.data, W, scn)["data"]["start"]["items"])
        self.assertIn("npcs.老巴林.alive", (self.wdir / "scn_集結啟程__quests.json").read_text(encoding="utf-8"))
        ws_refs.rename(self.data, W, "item", "巴林", "巴林像", apply=True)
        self.assertEqual(workshop.read(self.data, W, scn)["data"]["start"]["items"].get("巴林像"), 1)
        self.assertTrue((self.wdir / "chr_老巴林.json").exists())
        self.assertTrue(workshop.validate(self.data, W)["ok"], workshop.validate(self.data, W)["errors"])
        # 推不出種類的運算式字串常數（target == 'X'）也列出，標成需要確認
        spans = ws_refs._spans("target == '巴林' and npc.id == '巴林'", "巴林")
        self.assertEqual([k for *_, k in spans], [None, "character"])
        self.assertEqual([k for *_, k in ws_refs._spans("inv.金幣 > 0 and location == '金幣'", "金幣")], ["item", "location"])

    def test_delete_item(self):
        """0.12.0：刪除物品時，物品表的那一筆一起拿掉；引用可以一併移除、改指向其他物品，或保留。"""
        import ws_refs
        names = lambda: [x.get("id") or x.get("name") for x in workshop.read(self.data, W, "items.json")["data"]]
        res = ws_refs.remove(self.data, W, "item", "精鋼長劍", "strip")
        self.assertTrue(any(h["file"] == "chr_巴林.json" for h in res["changes"]), res["changes"])
        self.assertFalse(any(h["file"] == "items.json" for h in res["changes"]))   # 自己的那一筆不算引用
        ws_refs.remove(self.data, W, "item", "精鋼長劍", "strip", apply=True)
        self.assertNotIn("精鋼長劍", names())
        self.assertNotIn("精鋼長劍", (self.wdir / "chr_巴林.json").read_text(encoding="utf-8").split("desc")[0])
        self.assertEqual([h for h in ws_refs.find(self.data, W, "精鋼長劍", kind="item") if h["how"] != "text"], [])
        # 改指向：開場的背包合併數量（對象的鍵排在後面也一樣相加）
        scn = "scn_集結啟程.json"
        meta = workshop.read(self.data, W, scn)["data"]
        meta["start"]["items"]["聖水"] = 2
        workshop.write(self.data, W, scn, meta)
        before = meta["start"]["items"]
        ws_refs.remove(self.data, W, "item", "治療藥水", "retarget", "聖水", apply=True)
        after = workshop.read(self.data, W, scn)["data"]["start"]["items"]
        self.assertEqual(after, {"聖水": before["聖水"] + before["治療藥水"], "金幣": before["金幣"]})
        self.assertNotIn("治療藥水", names())
        with self.assertRaises(workshop.WorkshopError):
            ws_refs.remove(self.data, W, "item", "聖水", "retarget", "治療藥水")   # 已經刪掉了
        self.assertTrue(workshop.validate(self.data, W)["ok"], workshop.validate(self.data, W)["errors"])
        # 保留引用：只拿掉物品表的那一筆，驗證會列出還在用它的地方
        self.assertEqual(ws_refs.delete_item(self.data, W, "金幣"), ["items.json"])
        self.assertNotIn("金幣", names())
        self.assertFalse(workshop.validate(self.data, W)["ok"])
        self.assertEqual(ws_refs.kind_of("items.json", {"kind": "item", "id": "x"}), ("item", "x"))

    def test_create_from_card(self):
        """0.11.0：人物卡另存成世界的人物檔；同世界帶數值，ID 撞名加 _2。"""
        import game_cards
        scen = load_scenario(self.data, _paths.SID)
        data = {"version": 1, "world": W, "sheet": game_cards.sheet_signature(scen),
                "card": {"name": "莉莉絲", "brief": "另一個莉莉絲", "desc": {"不存在的欄位": "x"}}}
        rel, notes = workshop.create_from_card(self.data, W, data)
        self.assertEqual(rel, "chr_莉莉絲_2.json")
        self.assertTrue(any("莉莉絲_2" in n for n in notes) and any("不存在的欄位" in n for n in notes))
        card = workshop.read(self.data, W, rel)["data"]
        self.assertEqual((card["name"], card["brief"]), ("莉莉絲", "另一個莉莉絲"))
        self.assertTrue(workshop.validate(self.data, W)["ok"])

    def test_templates(self):
        """0.11.0：範本清單（空白世界排最後）、從範本新增（同名自動改名，不覆蓋）、範本和赤焰龍谷同步、不認得的檔名拒絕。"""
        import tempfile
        from pathlib import Path
        import ws_templates as tpl
        ids = [t["id"] for t in tpl.list_templates()]
        self.assertIn(W, ids)
        self.assertEqual(ids[-1], tpl.BLANK)
        red = next(t for t in tpl.list_templates() if t["id"] == W)
        self.assertEqual((red["scenarios"], red["characters"] >= 8), (2, True))
        a = tpl.create_world(self.data, W)                      # 赤焰龍谷已經存在：自動改名
        b = tpl.create_world(self.data, W)
        self.assertEqual((a, b), (f"{W}2", f"{W}3"))   # ID 從改名後的名稱產生
        names = {w["id"]: w["name"] for w in workshop.world_list(self.data)}
        self.assertEqual((names[a], names[b]), (f"{W}（2）", f"{W}（3）"))
        self.assertTrue(workshop.validate(self.data, a)["ok"])
        with self.assertRaises(workshop.WorkshopError):
            tpl.create_world(self.data, W, auto_rename=False)
        # 範本是 data\worlds\赤焰龍谷 的副本：世界改了要重新產生（tool_make_template.py 赤焰龍谷）
        text = tpl.make_template(_paths.DATA / "worlds" / W)
        self.assertEqual(tpl.load(W)["files"], __import__("ast").literal_eval(text)["files"],
                         r"tpl_赤焰龍谷.py 和世界不同：執行 bin\python\python.exe -I -B src\tool_make_template.py 赤焰龍谷")
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "tpl_壞.py").write_text("{'files': {'world.json': {}, '../x.json': {}}}", encoding="utf-8")
            (Path(d) / "tpl_程式.py").write_text("__import__('os').system('echo')", encoding="utf-8")
            for bad in ("壞", "程式"):
                with self.assertRaises(workshop.WorkshopError):
                    tpl.load(bad, Path(d))
            self.assertEqual(tpl.list_templates(Path(d)), [])

    def test_read_write_roundtrip(self):
        r = workshop.read(self.data, W, "chr_莉莉絲.json")
        self.assertTrue(r["exists"])
        card = dict(r["data"], id="ignored", name="莉莉絲（改）")
        workshop.write(self.data, W, "chr_莉莉絲.json", card)
        again = workshop.read(self.data, W, "chr_莉莉絲.json")["data"]
        self.assertEqual(again["id"], "莉莉絲")              # id 一律等於檔名（改名不改 ID）
        self.assertEqual(again["name"], "莉莉絲（改）")
        with self.assertRaises(workshop.WorkshopError):
            workshop.write(self.data, W, "chr_莉莉絲.json", dict(card, name=" "))
        with self.assertRaises(workshop.WorkshopError):
            workshop.write(self.data, W, "actions.json", {"not": "a list"})

    def test_create_delete_and_validate(self):
        self.assertTrue(workshop.validate(self.data, W)["ok"])
        rel = workshop.create(self.data, W, "location", "新地點（二樓）")    # ID 從名稱產生
        self.assertEqual(rel, "loc_新地點二樓.json")
        with self.assertRaises(workshop.WorkshopError):
            workshop.create(self.data, W, "location", "新地點二樓")       # 同一個 ID
        self.assertEqual(workshop.create(self.data, W, "location", "東廂", eid="別館"), "loc_別館.json")
        for bad in (("world", "x"), ("location", "！？"), ("location", " ")):
            with self.subTest(bad=bad), self.assertRaises(workshop.WorkshopError):
                workshop.create(self.data, W, *bad)
        rel_s = workshop.create(self.data, W, "character", "路人", scenario="集結啟程")
        self.assertEqual(rel_s, "scn_集結啟程__chr_路人.json")
        workshop.delete(self.data, W, rel_s)
        world = next(w for w in workshop.tree(self.data) if w["id"] == W)
        self.assertIn({"id": "新地點二樓", "name": "新地點（二樓）", "path": rel, "objects": []}, world["locations"])
        self.assertIn({"id": "巴林", "name": "巴林", "path": "chr_巴林.json", "minor": False,
                       "brief": "脾氣暴躁但手藝精湛的矮人鍛造大師"}, world["characters"])   # 清單面板的摘要（0.14.0）
        scen = next(x for x in world["scenarios"] if x["path"] == "scn_集結啟程.json")
        self.assertEqual(scen["files"]["events"], "scn_集結啟程__events.json")
        # 劇本只覆寫出口、沒寫名稱的地點：顯示世界的名稱，不是檔名
        self.assertIn({"id": "迷霧森林", "name": "迷霧森林", "path": "scn_集結啟程__loc_迷霧森林.json", "objects": []}, scen["locations"])
        v = workshop.validate(self.data, W)
        self.assertIn("沒有任何出口", str(v))
        self.assertEqual(workshop.references(self.data, W, rel), [])
        self.assertIn("scn_集結啟程.json", workshop.references(self.data, W, "chr_莉莉絲.json"))
        workshop.delete(self.data, W, rel)
        workshop.delete(self.data, W, "loc_別館.json")
        with self.assertRaises(workshop.WorkshopError):
            workshop.delete(self.data, W, "actions.json")
        # 寫入錯誤內容時驗證會抓到
        acts = workshop.read(self.data, W, "actions.json")["data"]
        next(a for a in acts if a["name"] == "酒館歇息")["effects"] = {"player.no_such_stat": 1}
        workshop.write(self.data, W, "actions.json", acts)
        v = workshop.validate(self.data, W)
        self.assertFalse(v["ok"])
        err = next(e for e in v["errors"] if "no_such_stat" in e["msg"])
        idx = str(next(i for i, a in enumerate(acts) if a["name"] == "酒館歇息"))
        self.assertEqual((err["file"], err["path"], err["field_path"], err["scenarios"]),
                         ("actions.json", idx, "effects", ["屠龍遠征", "集結啟程"]))   # 世界行動：兩章都受影響

    def test_error_locations(self):
        """驗證錯誤對應到檔案、實體位置與欄位（前端據此在檔案樹標紅點、把表單欄位標紅）。"""
        wd = self.data / "worlds" / W
        loc = lambda msg, sid="集結啟程": {k: v for k, v in workshop.locate(wd, sid, msg).items() if k != "msg"}  # noqa: E731
        acts = workshop.read(self.data, W, "actions.json")["data"]
        i = next(i for i, a in enumerate(acts) if a["name"] == "喝酒請客")
        world = workshop.read(self.data, W, "world.json")["data"]
        sk = next(i for i, x in enumerate(world["sheet"]["skills"]) if x["name"] == "劍術")
        fa = next(i for i, x in enumerate(world["factions"]) if x["name"] == "精靈")
        cases = {
            "行動「喝酒請客」 的 check.dc：運算式錯誤": ("actions.json", str(i), "check.dc"),
            "行動「喝酒請客」 的 success 的 effects：效果必須是物件": ("actions.json", str(i), "success.effects"),
            "人物「莉莉絲」 的 schedule[正午] 地點「月亮」不存在": ("chr_莉莉絲.json", "", "schedule.正午"),
            "人物「莉莉絲」 的 factions（第一個是主要陣營）：沒有陣營「x」": ("chr_莉莉絲.json", "", "factions"),
            "（未出場的人物）人物「巴林」：不認得的欄位「foo」": ("chr_巴林.json", "", ""),
            "地點「橡木酒館」的 objects 第 2 項：缺少 name": ("loc_橡木酒館.json", "", "objects"),
            "地點「橡木酒館」 的 exits[1]（→ 迷霧森林） 的 when：運算式錯誤": ("loc_橡木酒館.json", "", "exits.1.when"),
            "地點「橡木酒館」 的 objects[0]（環境物「補給箱」）：item「x」不是物品": ("loc_橡木酒館.json", "", "objects.0"),
            "world.json sheet.skills「劍術」 的 grow：運算式錯誤": ("world.json", f"sheet.skills.{sk}", "grow"),
            "world.json 陣營「精靈」：stances 的立場只能是 盟友、敵對、中立": ("world.json", f"factions.{fa}", ""),
            "world.json calendar.time_slots：時段名稱不能重複": ("world.json", "", "calendar.time_slots"),
            "劇本的 start.party（開局即同行的人物）：沒有出場人物「x」": ("scn_集結啟程.json", "", "start.party"),
            "劇本的 inherit.flags 必須是旗標名稱開頭的清單": ("scn_集結啟程.json", "", "inherit.flags"),
            "relations 第 1 筆：缺少 from": ("scn_集結啟程__relations.json", "0", ""),
            "events.json 第 3 項：缺少 name": ("events.json", "2", ""),
            "keywords.json JSON 格式錯誤：第 4 行 Expecting value": ("keywords.json", "", ""),
            "內建行動「移動」：不認得的欄位": (None, "", ""),
        }
        for msg, (f, path, field) in cases.items():
            with self.subTest(msg=msg):
                self.assertEqual(loc(msg), {"file": f, "path": path, "field_path": field})

    def test_new_world_and_scenario(self):
        self.assertEqual(workshop.create_world(self.data, "空白世界"), "空白世界")
        v = workshop.validate(self.data, "空白世界")
        self.assertTrue(v["ok"], v)                                   # 空白範本本身要能載入
        scen = load_scenario(self.data, "空白世界.第一章")
        self.assertTrue(scen.builtin("go"))
        self.assertEqual((scen.attr_defs, scen.relation_defs, [a for a in scen.actions if not a.get("builtin")]),
                         ({}, {}, []))                                 # 不預設魅力、好感、閒聊這類欄位與行動
        with self.assertRaises(workshop.WorkshopError):
            workshop.create_world(self.data, "空白世界")
        self.assertEqual(workshop.create_world(self.data, "龍谷副本", copy_from=W), "龍谷副本")
        self.assertTrue(workshop.validate(self.data, "龍谷副本")["ok"])
        sid = workshop.create_scenario(self.data, "龍谷副本", "第二劇本", copy_from="集結啟程")
        self.assertTrue((self.data / "worlds" / "龍谷副本" / f"scn_{sid}__relations.json").is_file())
        self.assertEqual(load_scenario(self.data, f"龍谷副本.{sid}").name, "第二劇本")
        for bad in ("a__b", "a_", "1a", "a-b"):
            with self.subTest(bad=bad), self.assertRaises(workshop.WorkshopError):
                workshop.create_scenario(self.data, "龍谷副本", "x", sid=bad)
        # 刪除劇本：劇本檔與專屬檔案都刪掉，其他劇本（含 ID 開頭相同的）不動；回報接在它後面的劇本
        wd = self.data / "worlds" / "龍谷副本"
        workshop.create_scenario(self.data, "龍谷副本", "集結啟程2", copy_from="集結啟程")
        self.assertEqual(workshop.delete_scenario(self.data, "龍谷副本", "集結啟程"), ["屠龍遠征"])
        self.assertNotIn("集結啟程", json.dumps(workshop.read(self.data, "龍谷副本", "scn_屠龍遠征.json")["data"].get("continues"),
                                             ensure_ascii=False))   # 0.11.1：失效的接續一起拿掉
        self.assertEqual(sorted(p.name for p in wd.glob("scn_集結啟程_*.json")) + sorted(p.name for p in wd.glob("scn_集結啟程.json")), [])
        self.assertTrue((wd / "scn_集結啟程2__relations.json").is_file())
        self.assertTrue((wd / "scn_屠龍遠征.json").is_file())
        with self.assertRaises(workshop.WorkshopError):
            workshop.delete_scenario(self.data, "龍谷副本", "集結啟程")
        self.assertEqual(workshop.create_world(self.data, "Dragon Quest!", wid="dragon"), "dragon")

    def test_world_management(self):
        """工坊首頁：清單、重新命名（ID 不變）、刪除到回收桶、還原（ID 被占用時自動改）、永久刪除。"""
        ws = {w["id"]: w for w in workshop.world_list(self.data)}
        self.assertEqual(ws[W]["name"], "赤焰龍谷")
        self.assertEqual(len(ws[W]["scenarios"]), 2)
        self.assertGreater(ws[W]["characters"], 3)
        workshop.rename_world(self.data, W, "新名字")
        self.assertEqual(workshop.world_list(self.data)[0]["name"], "新名字")
        self.assertTrue((self.data / "worlds" / W).is_dir())
        with self.assertRaises(workshop.WorkshopError):
            workshop.rename_world(self.data, W, "  ")
        workshop.backup_world(self.data, W)
        entry = workshop.delete_world(self.data, W)
        self.assertEqual(workshop.world_list(self.data), [])
        self.assertEqual([t["entry"] for t in workshop.trash_list(self.data)], [entry])
        self.assertEqual(workshop.trash_list(self.data)[0]["name"], "新名字")
        self.assertFalse(workshop.backups_dir(self.data, W).exists())   # 0.11.1：備份跟著進回收桶
        workshop.create_world(self.data, "新名字", wid=W)               # 原本的 ID 與名稱被新的世界用掉了
        self.assertEqual(workshop.restore_world(self.data, entry), f"{W}_2")
        self.assertTrue(workshop.validate(self.data, f"{W}_2")["ok"])
        self.assertEqual({w["id"]: w["name"] for w in workshop.world_list(self.data)}[f"{W}_2"], "新名字（2）")
        self.assertEqual(len(list(workshop.backups_dir(self.data, f"{W}_2").glob("*.zip"))), 1)
        self.assertEqual(workshop.trash_list(self.data), [])
        entry = workshop.delete_world(self.data, f"{W}_2")
        for bad in ("", "..", "../worlds", "不存在"):
            with self.subTest(bad=bad), self.assertRaises(workshop.WorkshopError):
                workshop.restore_world(self.data, bad)
        workshop.purge_trash(self.data, entry)
        self.assertEqual(workshop.trash_list(self.data), [])
        self.assertFalse(workshop.backups_dir(self.data, entry).exists())   # 永久刪除時備份一起刪

    def test_backup_export_import(self):
        """備份只留最新 10 份；匯出的 zip 匯入回來時 ID 與名稱自動改，不認得的檔案略過；壞掉的 zip 有清楚的錯誤。"""
        import zipfile
        for _ in range(workshop.BACKUP_KEEP + 2):
            last = workshop.backup_world(self.data, W)
        backups = sorted(workshop.backups_dir(self.data, W).glob("*.zip"), key=workshop._stamp_order)
        self.assertEqual(len(backups), workshop.BACKUP_KEEP)
        self.assertEqual(backups[-1], last)
        with zipfile.ZipFile(last) as z:
            self.assertIn(f"{W}/world.json", z.namelist())
        out_dir = self.data / "exports"
        workshop.write(self.data, W, workshop.LAYOUT_FILE, {"locations": {"神殿": [10, 20]}})   # 工坊自己的檔案也跟著走
        self.assertEqual(workshop.read(self.data, W, workshop.LAYOUT_FILE)["data"]["locations"]["神殿"], [10, 20])
        z1 = workshop.export_world(self.data, W, out_dir)
        self.assertEqual(z1.name, "赤焰龍谷.zip")
        self.assertEqual(workshop.export_world(self.data, W, out_dir).name, "赤焰龍谷（2）.zip")
        with zipfile.ZipFile(z1, "a") as z:
            z.writestr(f"{W}/notes.txt", "不是世界的檔案")
            z.writestr(f"{W}/sub/world.json", "{}")
        r = workshop.import_world(self.data, z1)
        self.assertEqual((r["world"], r["name"]), (f"{W}_2", "赤焰龍谷（2）"))
        self.assertEqual(sorted(r["skipped"]), ["notes.txt", "sub/world.json"])
        self.assertTrue(workshop.validate(self.data, r["world"])["ok"])
        self.assertTrue((self.data / "worlds" / r["world"] / workshop.LAYOUT_FILE).is_file())
        self.assertEqual(workshop.world_list(self.data)[1]["name"], "赤焰龍谷（2）")
        # 直接把檔案壓成 zip（沒有資料夾）也可以；Windows 檔案總管壓的 zip 中文檔名是 Big5、沒有 UTF-8 標記
        flat = self.data / "flat.zip"
        with zipfile.ZipFile(flat, "w") as z:
            z.writestr("world.json", '{"name": "平放"}')
            class Big5Name(zipfile.ZipInfo):
                def _encodeFilenameFlags(self):
                    return self.filename.encode("cp950"), self.flag_bits
            z.writestr(Big5Name("loc_小屋.json"), '{"name": "小屋"}')
        r = workshop.import_world(self.data, flat)
        self.assertEqual((r["world"], r["skipped"]), ("平放", []))
        self.assertTrue((self.data / "worlds" / "平放" / "loc_小屋.json").is_file())
        bad = self.data / "bad.zip"
        bad.write_bytes(b"not a zip")
        for path, msg in ((bad, "不是 zip"), (self.data / "none.zip", "找不到檔案")):
            with self.subTest(msg=msg), self.assertRaisesRegex(workshop.WorkshopError, msg):
                workshop.import_world(self.data, path)
        empty = self.data / "empty.zip"
        with zipfile.ZipFile(empty, "w") as z:
            z.writestr("readme.txt", "x")
        with self.assertRaisesRegex(workshop.WorkshopError, "world.json"):
            workshop.import_world(self.data, empty)
        self.assertFalse(list(self.data.glob(".import_*")))


if __name__ == "__main__":
    unittest.main()
