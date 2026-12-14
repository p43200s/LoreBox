"""自創主角（$custom）與人物卡匯出入（game_cards）、等待被事件打斷。不需要模型。"""
import json
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # 用 -I 執行時也找得到 _paths
import _paths  # noqa: E402
import game_cards as cards  # noqa: E402
import game_export as export  # noqa: E402
import game_relations as relations  # noqa: E402
import sys_appinfo as appinfo  # noqa: E402
from game_game import Game  # noqa: E402
from game_rules import actions_now  # noqa: E402
from game_scenario import load_scenario  # noqa: E402
from game_state import new_state  # noqa: E402

SID, SID2 = _paths.SID, _paths.SID2
CARD = {"name": "流浪劍客", "gender": "女", "age": 24, "brief": "背著斷劍的旅人",
        "desc": {"身分性格": "話少，但說話算話"}}


class CustomTests(unittest.TestCase):
    def setUp(self):
        self.scen = load_scenario(_paths.DATA, SID)

    def test_blank_and_validate(self):
        blank = cards.blank_card(self.scen)
        self.assertEqual(blank["name"], "")
        self.assertEqual(set(blank["desc"]), {f["id"] for f in self.scen.desc_defs})
        self.assertTrue(cards.validate_card(self.scen, blank))                    # 沒填名字
        self.assertEqual(cards.validate_card(self.scen, CARD), [])
        bad = cards.validate_card(self.scen, {**CARD, "age": -1, "shop": [], "desc": {"沒有": "x"}, "attrs": {"武勇": "高"}})
        self.assertEqual(len(bad), 4, bad)
        with self.assertRaises(ValueError):
            new_state(self.scen, custom={"name": " "})

    def test_new_game(self):
        st = new_state(self.scen, custom=CARD)
        pid = st["player"]["id"]
        self.assertEqual(pid, cards.CUSTOM_ID)
        self.assertEqual(st["player"]["name"], "流浪劍客")
        self.assertEqual(st["location"], self.scen.meta["start"]["location"])
        for sid, sd in self.scen.attr_defs.items():                               # 數值用 sheet 的 init
            self.assertEqual(st["player"][sid], sd.get("init", st["player"][sid]))
        for p in self.scen.playable:                                              # 原本的主角都變成 NPC
            self.assertIn(p["id"], st["npcs"])
        self.assertEqual(st["custom_card"]["brief"], "背著斷劍的旅人")
        self.assertIn(cards.CUSTOM_ID, self.scen.characters)
        # 初始關係只套用萬用規則：每位 NPC 對自創主角的關係，等於把指名原主角的條目拿掉後的結果
        for cid in st["npcs"]:
            want, _ = relations.initial_relation(self.scen, cid, pid, pid)
            self.assertEqual(st["rel"][cid][pid], want)
        # 寫了 for 的行動不給自創主角
        names = {a["id"] for a in actions_now(self.scen, st)}
        limited = {a["id"] for a in self.scen.actions if a.get("for")}
        self.assertFalse(names & limited)
        # 開場白用劇本的 opening
        self.assertEqual(self.scen.opening_for(pid), self.scen.meta["opening"])

    def test_play_save_load(self):
        g = Game(self.scen, None, appinfo.default_config(), custom=CARD)
        g.play("x", lambda t: None, forced={"action": "等待", "target": "here"})
        data = _paths.copy_data(self)
        path = g.save(data / "saves" / f"{SID}__custom.json")
        scen2 = load_scenario(data, SID)
        self.assertNotIn(cards.CUSTOM_ID, scen2.characters)
        g2 = Game.load(path, data, None, appinfo.default_config())
        self.assertEqual(g2.state["player"]["id"], cards.CUSTOM_ID)
        self.assertEqual(g2.scen.characters[cards.CUSTOM_ID]["name"], "流浪劍客")
        self.assertFalse(any("流浪劍客" in n for n in g2.load_notes), g2.load_notes)
        g3 = Game(g2.scen, None, appinfo.default_config())                        # 同一個 Scenario 開一般新局：自創主角拿掉
        self.assertNotIn(cards.CUSTOM_ID, g3.scen.characters)
        self.assertNotEqual(g3.state["player"]["id"], cards.CUSTOM_ID)

    def test_legacy(self):
        st = new_state(self.scen, custom=CARD)
        st["overrides"]["cards"][cards.CUSTOM_ID] = {"brief": "斬過狼王的旅人"}
        st["player"]["name"] = "阿劍"
        pkg = export.legacy_package(self.scen, st)
        self.assertEqual(pkg["protagonist"], cards.CUSTOM_ID)
        self.assertEqual(pkg["custom_card"]["brief"], "斬過狼王的旅人")
        ch2 = load_scenario(_paths.DATA, SID2)
        new = new_state(ch2, protagonist=cards.CUSTOM_ID, legacy=pkg)
        self.assertEqual(new["player"]["id"], cards.CUSTOM_ID)
        self.assertEqual(new["player"]["name"], "阿劍")
        self.assertEqual(new["custom_card"]["brief"], "斬過狼王的旅人")
        with self.assertRaises(ValueError):                                     # 沒有傳承包又沒給人物卡
            new_state(ch2, protagonist=cards.CUSTOM_ID)
        self.assertIsNone(export.legacy_package(self.scen, new_state(self.scen))["custom_card"])

    def test_export_import(self):
        data = _paths.copy_data(self)
        folder = data / "cards"
        st = new_state(self.scen, custom={**CARD, "attrs": {next(iter(self.scen.attr_defs)): 33}})
        p1 = cards.export_card(self.scen, st, folder)
        p2 = cards.export_card(self.scen, st, folder)
        self.assertEqual(p1.name, "流浪劍客.json")
        self.assertEqual(p2.name, "流浪劍客-2.json")                             # 不覆蓋
        listed = cards.list_cards(folder)
        self.assertEqual({c["file"] for c in listed}, {"流浪劍客.json", "流浪劍客-2.json"})
        (folder / "壞掉.json").write_text("{", encoding="utf-8")
        self.assertEqual(len(cards.list_cards(folder)), 2)
        card, notes = cards.import_card(self.scen, cards.read_card_file(p1))      # 同一個世界：數值也帶
        self.assertEqual(notes, [])
        self.assertEqual(card["attrs"][next(iter(self.scen.attr_defs))], 33)
        self.assertEqual(cards.validate_card(self.scen, card), [])
        other = json.loads(p1.read_text(encoding="utf-8"))
        other["sheet"] = "不同的世界"
        other["card"]["desc"]["前世記憶"] = "x"
        other["card"]["birthday"] = [99, 1]
        card, notes = cards.import_card(self.scen, other)                         # 數值表不同：只帶文字
        self.assertNotIn("attrs", card)
        self.assertEqual(card["desc"], {"身分性格": "話少，但說話算話"})
        self.assertNotIn("birthday", card)
        self.assertEqual(len(notes), 3, notes)
        st2 = new_state(self.scen, custom=card)
        self.assertEqual(st2["player"]["name"], "流浪劍客")
        # 原主角也能匯出成人物卡
        p3 = cards.export_card(self.scen, new_state(self.scen), folder, "我的亞瑟")
        self.assertEqual(cards.read_card_file(p3)["card"]["name"], self.scen.characters[self.scen.default_protagonist]["name"])


def edit_events(data, fn) -> None:
    p = data / "worlds" / _paths.WORLD / "events.json"
    evs = json.loads(p.read_text(encoding="utf-8"))
    fn(evs)
    p.write_text(json.dumps(evs, ensure_ascii=False), encoding="utf-8")


class InterruptTests(unittest.TestCase):
    """長時間的行動逐時段推進，day／slot 事件產生 fact 就停下（範例世界的「夜半龍嘯」在進入深夜時觸發）。"""
    ROAR = "夜半龍嘯"

    def setUp(self):
        self.data = _paths.copy_data(self)   # 範例世界的龍吟設成不打斷；這裡改回預設（打斷）
        edit_events(self.data, lambda evs: next(e for e in evs if e["name"] == self.ROAR).pop("interrupt", None))

    def run_wait(self, target_slot: int):
        from game_rules import resolve
        scen = load_scenario(self.data, SID)
        st = new_state(scen, rng=random.Random(1))
        st["time"].update(slot=1, tick=0)
        res = resolve(scen, st, "等待", f"slot:{scen.time_slots[target_slot]}", random.Random(2))
        return scen, st, res

    def test_sleep_interrupted(self):
        scen, st, res = self.run_wait(0)                                         # 從正午睡到隔天清晨：深夜被龍吟打斷
        slots = scen.time_slots
        self.assertEqual((st["time"]["day"], st["time"]["slot"], st["time"]["tick"]), (1, 3, 0))
        self.assertTrue(any("龍吟" in f for f in res["facts"]))
        self.assertTrue(any("「等待」因此中斷了" in f for f in res["facts"]))
        self.assertFalse(any("一直待到了" in f for f in res["facts"]))
        self.assertEqual(res["ticks"], 2 * scen.calendar.ticks)
        self.assertEqual(res["crossed"], slots[2:4])
        self.assertFalse(res["new_day"])
        self.assertEqual(sum(1 for f in res["facts"] if "龍吟" in f), 1)         # 最後一次檢查不重複觸發

    def test_quiet_event_does_not_interrupt(self):
        edit_events(self.data, lambda evs: next(e for e in evs if e["name"] == self.ROAR).update(interrupt=False))
        scen, st, res = self.run_wait(0)
        self.assertEqual((st["time"]["day"], st["time"]["slot"]), (2, 0))
        self.assertTrue(any("龍吟" in f for f in res["facts"]))                  # 照樣觸發、照樣告訴說書人
        self.assertTrue(any("一直待到了" in f for f in res["facts"]))
        self.assertTrue(res["new_day"])

    def test_numbers_only_do_not_interrupt(self):
        edit_events(self.data, lambda evs: next(e for e in evs if e["name"] == self.ROAR).pop("fact"))
        scen, st, res = self.run_wait(0)
        self.assertEqual((st["time"]["day"], st["time"]["slot"]), (2, 0))
        self.assertFalse(any("中斷" in f for f in res["facts"]))

    def test_bad_interrupt_value(self):
        edit_events(self.data, lambda evs: evs[0].update(interrupt="yes"))
        with self.assertRaises(ValueError):
            load_scenario(self.data, SID)


if __name__ == "__main__":
    unittest.main(verbosity=2)
