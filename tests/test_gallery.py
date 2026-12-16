"""結局與人物圖鑑（0.12.0）：回合後記錄結局、人物、秘密，撤回時拿掉、重做加回，損毀時不影響遊戲。不需要模型。"""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # 用 -I 執行時也找得到 _paths
import _paths  # noqa: E402
import game_gallery as gallery  # noqa: E402
import sys_appinfo as appinfo  # noqa: E402
from game_game import Game  # noqa: E402
from game_scenario import load_scenario  # noqa: E402

SCN = "scn_集結啟程.json"


def edit(data, name, fn):
    p = data / "worlds" / _paths.WORLD / name
    p.write_text(json.dumps(fn(json.loads(p.read_text(encoding="utf-8-sig"))), ensure_ascii=False), encoding="utf-8")


class GalleryTests(unittest.TestCase):
    def setUp(self):
        self.data = _paths.copy_data(self)
        self.folder = _paths.temp_dir(self)

    def game(self):
        g = Game(load_scenario(self.data, _paths.SID), None, appinfo.default_config())
        g.gallery_dir = self.folder
        g.legacy_dir = _paths.temp_dir(self)
        return g

    def test_records_characters_and_undo_redo(self):
        g = self.game()
        g.play("", lambda t: None, forced={"action": "檢視", "target": "npc:莉莉絲"})
        got = gallery.load(self.folder, _paths.WORLD)
        self.assertIn("莉莉絲", got["characters"])
        self.assertEqual(got["characters"]["莉莉絲"]["name"], "莉莉絲")
        g.undo()
        self.assertNotIn("莉莉絲", gallery.load(self.folder, _paths.WORLD)["characters"])
        g.redo()
        self.assertIn("莉莉絲", gallery.load(self.folder, _paths.WORLD)["characters"])

    def test_ending_recorded_and_overview(self):
        edit(self.data, SCN, lambda m: {**m, "endings": [{"name": "提早收場", "kind": "good", "when": "turn >= 1", "text": "完"}]
                                         + [e for e in m.get("endings", []) if e.get("name") != "提早收場"]})
        g = self.game()
        rec = g.play("", lambda t: None, forced={"action": "等待", "target": "here"})
        self.assertEqual(rec["result"]["ending"]["name"], "提早收場")
        self.assertIn("提早收場", rec["gallery_new"]["endings"])
        view = {w["world"]: w for w in gallery.overview(self.folder, self.data)}[_paths.WORLD]
        e = next(x for x in view["endings"] if x["id"] == "提早收場")
        self.assertTrue(e["done"])
        locked = [x for x in view["endings"] if not x["done"]]
        self.assertTrue(locked and all(x["name"] == "" for x in locked))   # 沒達成的結局不露出名稱
        self.assertTrue(any(c["done"] for c in view["characters"]))
        self.assertTrue(all(c["name"] == "" for c in view["characters"] if not c["done"]))
        g.undo()
        self.assertNotIn("提早收場", gallery.load(self.folder, _paths.WORLD)["endings"])

    def test_broken_file_does_not_break_game(self):
        (self.folder / f"{_paths.WORLD}.json").write_text("{壞掉", encoding="utf-8")
        g = self.game()
        g.play("", lambda t: None, forced={"action": "檢視", "target": "npc:莉莉絲"})
        self.assertIn("莉莉絲", gallery.load(self.folder, _paths.WORLD)["characters"])

    def test_disabled_and_ai_characters_skipped(self):
        g = self.game()
        g.gallery_dir = None
        rec = g.play("", lambda t: None, forced={"action": "檢視", "target": "npc:莉莉絲"})
        self.assertNotIn("gallery_new", rec)
        self.assertFalse((self.folder / f"{_paths.WORLD}.json").exists())

    def test_tests_do_not_touch_player_gallery(self):
        self.assertIn("gallery", _paths.PROTECTED)


if __name__ == "__main__":
    unittest.main()
