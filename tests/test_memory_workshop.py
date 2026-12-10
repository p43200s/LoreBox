"""長期記憶（token 估計、摘要視窗、世界書關鍵字）、劇情建議的事件進度，以及工坊後端（限定路徑讀寫、新增刪除、
驗證、新建世界與劇本）。不需要模型。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # 用 -I 執行時也找得到 _paths
import _paths  # noqa: E402
import game_memory as mem  # noqa: E402
import ws_workshop as workshop  # noqa: E402
from game_scenario import file_name, load_scenario  # noqa: E402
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
        self.assertIsNone(mem.pending_chunk(8, [{"upto": 2}], CFG))   # 已摘要到 2：原文 6 回合，未超過
        self.assertEqual(mem.pending_chunk(9, [{"upto": 2}], CFG), (2, 4))

    def test_undo_trims_summaries(self):
        s = [{"upto": 2}, {"upto": 4}]
        self.assertEqual(mem.trim_summaries_after_undo(s, 5), s)
        self.assertEqual(mem.trim_summaries_after_undo(s, 4), [{"upto": 2}])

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
        self.assertIn({"id": "新地點二樓", "name": "新地點（二樓）", "path": rel}, world["locations"])
        self.assertIn({"id": "巴林", "name": "巴林", "path": "chr_巴林.json", "minor": False}, world["characters"])
        scen = next(x for x in world["scenarios"] if x["path"] == "scn_集結啟程.json")
        self.assertEqual(scen["files"]["events"], "scn_集結啟程__events.json")
        # 劇本只覆寫出口、沒寫名稱的地點：顯示世界的名稱，不是檔名
        self.assertIn({"id": "迷霧森林", "name": "迷霧森林", "path": "scn_集結啟程__loc_迷霧森林.json"}, scen["locations"])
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
        self.assertEqual(workshop.create_world(self.data, "Dragon Quest!", wid="dragon"), "dragon")


if __name__ == "__main__":
    unittest.main()
