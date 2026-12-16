"""0.3.0 起的資料格式與引擎：技能與成長、狀態（數值型／標籤型）、主角限定、配角、中文 ID、
位置覆寫與安排出場、玩家修改人物、回合的 at、結構化時間、匯出故事。"""
import json
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _paths  # noqa: E402
import sys_appinfo as appinfo  # noqa: E402
import game_export  # noqa: E402
from game_game import Game  # noqa: E402
from game_prompts import build_narrator_system, build_turn_message, layered, present_cards_text  # noqa: E402
from game_rules import (InvalidAction, available_actions, grow_skill, resolve, success_chance,  # noqa: E402
                        target_options, visible)
from game_scenario import load_scenario  # noqa: E402
from game_state import build_ctx, clock, new_state  # noqa: E402
from game_expr import evaluate  # noqa: E402
from ws_workshop import write_json  # noqa: E402

SID = _paths.SID
SCN = "scn_集結啟程.json"
# 赤焰龍谷沒有的寫法，測試時另外加進暫存的世界：主角限定的行動、有技能門檻與檢定的行動
FIREBALL = {"name": "火球術", "target": "npc", "skill": {"id": "元素魔法", "min": 30},
            "check": {"dice": "2d6", "bonus": "player.魔導 // 20", "dc": 8},
            "success": {"fact": "火球命中"}, "failure": {"fact": "火球落空"}}
OATH = {"name": "騎士誓言", "target": "self", "for": ["亞瑟"], "time": 0, "fact": "{player.name}立下誓言"}


def config() -> dict:
    return appinfo.default_config()


def edit_json(data, name: str, fn) -> None:
    p = data / "worlds" / _paths.WORLD / name
    obj = json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
    obj = fn(obj)
    write_json(p, obj)


class FormatTests(unittest.TestCase):
    def test_old_keys_are_rejected(self):
        """舊格式（stats、fields.character、人物卡的 fields／stats）不再接受，驗證會列出不認得的欄位。"""
        data = _paths.copy_data(self)
        edit_json(data, "chr_莉莉絲.json", lambda c: {**c, "fields": {}, "stats": {}})
        with self.assertRaises(ValueError) as cm:
            load_scenario(data, SID)
        for word in ("「stats」", "「fields」"):
            self.assertIn(word, str(cm.exception))
        edit_json(data, "world.json", lambda w: {**w, "stats": {}})   # world.json 有錯時先只報 world.json
        with self.assertRaises(ValueError) as cm:
            load_scenario(data, SID)
        self.assertIn("world.json：不認得的欄位「stats」", str(cm.exception))

    def test_unknown_file_names_are_ignored(self):
        data = _paths.copy_data(self)
        (data / "worlds" / _paths.WORLD / "notes.txt").write_text("說明文字", encoding="utf-8")
        (data / "worlds" / _paths.WORLD / "backup.json").write_text("{", encoding="utf-8")
        load_scenario(data, SID)

    def test_chinese_ids_and_minor(self):
        """中文 ID 的配角：運算式可以直接寫 npcs.老守衛；配角不在場時不告訴說書人；配角不能當主角。"""
        data = _paths.copy_data(self)
        write_json(data / "worlds" / _paths.WORLD / "chr_老守衛.json",
                   {"id": "老守衛", "name": "老守衛", "minor": True, "brief": "守在遺跡入口的老兵",
                    "desc": {"身分性格": "沉默寡言"}, "schedule": {"default": "精靈遺跡"}})
        edit_json(data, SCN, lambda s: {**s, "cast": s["cast"] + ["老守衛"]})
        edit_json(data, "events.json",
                  lambda evs: evs + [{"name": "守衛", "when": "npcs.老守衛.信任 >= 99", "fact": "x"}])
        scen = load_scenario(data, SID)
        st = new_state(scen)
        self.assertEqual(evaluate("npcs.老守衛.信任", build_ctx(scen, st)), 0)
        system = build_narrator_system(scen, st, False)
        self.assertNotIn("老守衛", system)                 # 配角不在場：完全不告訴說書人
        st["location"] = "精靈遺跡"
        st["npcs"]["老守衛"]["location"] = "精靈遺跡"
        self.assertIn("守在遺跡入口的老兵", present_cards_text(scen, st, layered(scen, st, 6)))
        edit_json(data, SCN, lambda s: {**s, "playable": s["playable"] + [{"id": "老守衛"}]})
        with self.assertRaises(ValueError) as cm:
            load_scenario(data, SID)
        self.assertIn("配角", str(cm.exception))


class SheetTests(unittest.TestCase):
    def setUp(self):
        data = _paths.copy_data(self)
        edit_json(data, "actions.json", lambda a: a + [FIREBALL, OATH])
        self.scen = load_scenario(data, SID)

    def test_dense_skills_and_status(self):
        st = new_state(self.scen, protagonist="莉莉絲")
        p = st["player"]
        self.assertEqual(p["skills"], {"劍術": 10, "元素魔法": 60, "鍛造": 0})
        self.assertEqual(p["status"], {"生命": 75, "魔力": 100, "異常狀態": "正常"})
        self.assertEqual(st["inv"]["金幣"], 35)                # 金幣是物品
        self.assertNotIn("生命", p)                       # 狀態不和能力值放在一起
        ctx = build_ctx(self.scen, st)
        self.assertEqual(evaluate("player.skills.元素魔法 // 20 + inv.金幣", ctx), 3 + 35)

    def test_for_hides_action(self):
        oath = self.scen.action("騎士誓言")
        arthur = new_state(self.scen, protagonist="亞瑟")
        lilith = new_state(self.scen, protagonist="莉莉絲")
        self.assertTrue(visible(arthur, oath))
        self.assertFalse(visible(lilith, oath))
        self.assertNotIn("騎士誓言", [a["id"] for a, _ in available_actions(self.scen, lilith)])

    def test_skill_min_and_practice_targets(self):
        arthur = new_state(self.scen, protagonist="亞瑟")
        lilith = new_state(self.scen, protagonist="莉莉絲")   # 清晨：兩人都在橡木酒館
        fire = self.scen.action("火球術")
        practice = self.scen.action("自主修練")
        self.assertEqual(target_options(self.scen, arthur, fire), [])               # 元素魔法 0：鎖住
        self.assertEqual(target_options(self.scen, lilith, fire), ["npc:亞瑟"])
        self.assertEqual(target_options(self.scen, arthur, practice), ["skill:劍術"])   # 只能練已經會的
        self.assertEqual(target_options(self.scen, lilith, practice), ["skill:劍術", "skill:元素魔法"])

    def test_skill_bonus_in_check(self):
        lilith = new_state(self.scen, protagonist="莉莉絲")
        res = resolve(self.scen, lilith, "火球術", "npc:亞瑟", random.Random(3))
        self.assertEqual(res["check"]["bonus"], 80 // 20 + 60 // 20)   # check.bonus＋技能值 // 20
        lilith = new_state(self.scen, protagonist="莉莉絲")
        self.assertIsNotNone(success_chance(self.scen, lilith, self.scen.action("火球術"), "npc:亞瑟"))

    def test_practice_grows_and_tiers_up(self):
        st = new_state(self.scen, protagonist="亞瑟")
        st["player"]["skills"]["劍術"] = 39
        res = resolve(self.scen, st, "自主修練", "skill:劍術", random.Random(1))
        # grow(39) = 3，行動倍率 2，沒有檢定＝1 倍
        self.assertEqual(st["player"]["skills"]["劍術"], 45)
        self.assertIn("亞瑟的劍術晉升為「熟練」", res["facts"])
        self.assertIn("亞瑟全神貫注地練習劍術，技藝更加純熟", res["facts"])
        self.assertTrue(any("晉升" in c["text"] for c in st["chronicle"]))

    def test_grow_factor_by_outcome(self):
        slash = self.scen.action("破甲斬擊")
        # grow(55) = 2；大成功 ×2、失敗 ×1（失敗也是經驗）、大失敗 ×0
        for outcome, gained in (("crit", 4), ("failure", 2), ("fumble", 0)):
            with self.subTest(outcome=outcome):
                st = new_state(self.scen, protagonist="亞瑟")
                grow_skill(self.scen, st, slash, None, outcome, build_ctx(self.scen, st), random.Random(0), [])
                self.assertEqual(st["player"]["skills"]["劍術"] - 55, gained)

    def test_teach_needs_better_teacher(self):
        st = new_state(self.scen, protagonist="亞瑟")
        learn = self.scen.action("請教元素魔法")
        self.assertEqual(target_options(self.scen, st, learn), ["npc:莉莉絲"])
        resolve(self.scen, st, "請教元素魔法", "npc:莉莉絲", random.Random(0))
        # grow(0) = 3，倍率 3
        self.assertEqual(st["player"]["skills"]["元素魔法"], 9)
        st["player"]["skills"]["元素魔法"] = 70                    # 比老師高就不能請教
        self.assertEqual(target_options(self.scen, st, learn), [])


class StatusTests(unittest.TestCase):
    def setUp(self):
        self.data = _paths.copy_data(self)

        def world(w):
            w["sheet"]["status"].append({"id": "hp", "name": "體力", "min": 0, "max": "20 + self.魔導 // 10", "init": 10})
            w["sheet"]["status"].append({"id": "left_hand", "name": "左手", "type": "tag", "options": [
                {"name": "完好"}, {"name": "受傷", "check_bonus": -2}, {"name": "殘廢", "check_bonus": -4, "disables": ["火球術"]}]})
            return w
        edit_json(self.data, "world.json", world)

        def actions(acts):
            return acts + [FIREBALL,
                           {"id": "hurt", "name": "受傷", "target": "self", "time": 0,
                            "effects": {"player.status.left_hand": "受傷", "player.status.hp": 100}},
                           {"id": "cripple", "name": "重傷", "target": "self", "time": 0,
                            "effects": {"player.status.left_hand": "殘廢"}}]
        edit_json(self.data, "actions.json", actions)
        self.scen = load_scenario(self.data, SID)

    def test_tag_status_effects(self):
        st = new_state(self.scen, protagonist="莉莉絲")
        self.assertEqual(st["player"]["status"]["left_hand"], "完好")
        res = resolve(self.scen, st, "hurt", "self", random.Random(0))
        self.assertEqual(st["player"]["status"]["left_hand"], "受傷")
        self.assertEqual(st["player"]["status"]["hp"], 28)          # 上限運算式：20 + 80 // 10
        self.assertIn("莉莉絲的左手變為「受傷」", res["facts"])
        self.assertIn("左手：受傷", build_turn_message(self.scen, st, "x", res))
        r = resolve(self.scen, json.loads(json.dumps(st)), "火球術", "npc:亞瑟", random.Random(3))
        self.assertEqual(r["check"]["bonus"], 80 // 20 + 60 // 20 - 2)   # 受傷：檢定 -2
        resolve(self.scen, st, "cripple", "self", random.Random(0))
        self.assertEqual(target_options(self.scen, st, self.scen.action("火球術")), [])   # 殘廢：停用

    def test_bad_tag_value_rejected(self):
        edit_json(self.data, "actions.json", lambda a: a + [{"id": "bad", "name": "x", "target": "self", "effects": {"player.status.left_hand": "斷了"}}])
        with self.assertRaises(ValueError) as cm:
            load_scenario(self.data, SID)
        self.assertIn("left_hand", str(cm.exception))


class OverrideSummonTests(unittest.TestCase):
    def setUp(self):
        self.scen = load_scenario(_paths.DATA, SID)
        self.game = Game(self.scen, None, config())
        self.st = self.game.state

    def reload(self) -> Game:
        d = _paths.temp_dir(self)
        path = self.game.save(d / f"{SID}__t.json")
        return Game.load(path, _paths.DATA, None, config())

    def test_summon_queue(self):
        """安排出場：排隊不占回合、可取消、存讀檔保留；下一回合意圖解析前就到場（當回合可以互動）。"""
        self.assertNotIn("巴林", [c for c, n in self.st["npcs"].items() if n["location"] == self.st["location"]])
        self.game.summon("巴林", "趕來救援")
        with self.assertRaises(InvalidAction):
            self.game.summon("巴林")                          # 不能重複排隊
        with self.assertRaises(InvalidAction):
            self.game.summon("莉莉絲")                        # 已經在場
        self.game.cancel_summon("巴林")
        self.assertEqual(self.game.state["summons"], [])
        self.game.summon("巴林", "趕來救援")
        self.assertEqual(self.reload().state["summons"], [{"npc": "巴林", "reason": "趕來救援"}])
        rec = self.game.play("x", lambda t: None, forced={"action": "喝酒請客", "target": "npc:巴林"})
        self.assertTrue(any("出場方式：趕來救援" in f for f in rec["result"]["facts"]))
        self.assertEqual(self.game.state["npcs"]["巴林"]["location"], "橡木酒館")
        self.assertEqual(self.game.state["summons"], [])
        self.assertTrue(any("趕來救援" in c["text"] for c in self.game.state["chronicle"]))
        rec = self.game.play("x", lambda t: None, forced={"action": "前往", "target": "exit:村莊廣場"})
        self.assertNotIn("override", self.game.state["npcs"]["巴林"])   # 主角離開：回歸行程
        self.assertIn("巴林沒有跟來，留在了橡木酒館", rec["result"]["facts"])   # 不會無聲消失
        self.game.undo()
        self.game.undo()                                               # 回到送出前：佇列還在
        self.assertEqual(self.game.state["summons"], [{"npc": "巴林", "reason": "趕來救援"}])
        self.assertNotIn("remote", self.game.state)

    def test_queued_people_as_targets(self):
        """0.11.2（隨機測試找到）：已安排出場、還沒到的人物，選單上的「檢視 absent:」在回合開始到場後照樣成立；
        已安排送走的人物下一回合一開始就離開，不再列為行動對象（以前選了會被拒絕）。"""
        self.game.summon("巴林", "趕來救援")
        rec = self.game.play("x", lambda t: None, forced={"action": "檢視", "target": "absent:巴林"})
        self.assertEqual(rec["intent"]["target"], "npc:巴林")
        self.game.send_off("巴林")
        for action, refs in available_actions(self.scen, self.game.state):
            self.assertFalse([r for r in refs if "巴林" in r], f"{action['id']} 還列出要離開的巴林：{refs}")
        self.game.cancel_send_off("巴林")
        self.assertTrue(any("npc:巴林" in refs for _, refs in available_actions(self.scen, self.game.state)))

    def test_override_effect_until_time(self):
        data = _paths.copy_data(self)
        edit_json(data, "actions.json", lambda a: a + [{"id": "invite", "name": "邀約", "target": "self", "time": 0,
                                                       "effects": {"npcs.莉莉絲.override": {"location": "黑鐵鍛造坊", "until": {"day": 1, "slot": 2}}}}])
        scen = load_scenario(data, SID)
        st = new_state(scen)
        resolve(scen, st, "invite", "self", random.Random(0))
        self.assertEqual(st["npcs"]["莉莉絲"]["location"], "黑鐵鍛造坊")
        resolve(scen, st, "等待", "here", random.Random(0))   # 清晨 → 正午（slot 1）：還在
        self.assertEqual(st["npcs"]["莉莉絲"]["location"], "黑鐵鍛造坊")
        resolve(scen, st, "等待", "here", random.Random(0))   # slot 2：到期，回歸行程（黃昏在精靈遺跡）
        self.assertEqual(st["npcs"]["莉莉絲"]["location"], "精靈遺跡")
        self.assertNotIn("override", st["npcs"]["莉莉絲"])

    def test_edit_card_survives_undo(self):
        """文字修改（簡介、描述）撤回不還原、存讀檔不遺失；名字不能改；不改世界檔。"""
        self.game.play("x", lambda t: None, forced={"action": "喝酒請客", "target": "npc:莉莉絲"})
        self.game.edit_card("莉莉絲", {"name": "莉莉", "brief": "精靈元素使",
                                       "desc": {"說話方式": "說話輕聲細語。", "nope": "x"}})
        self.assertEqual(self.game.state["npcs"]["莉莉絲"]["name"], "莉莉絲")
        self.assertIn("說話輕聲細語", build_narrator_system(self.scen, self.reload().state, False))
        self.game.undo()
        system = build_narrator_system(self.scen, self.game.state, False)
        self.assertIn("說話輕聲細語", system)
        self.assertIn("說話輕聲細語", build_narrator_system(self.scen, self.reload().state, False))
        self.assertNotIn("nope", json.dumps(self.game.state["overrides"]))
        self.assertEqual(json.loads((self.scen.root / "chr_莉莉絲.json").read_text(encoding="utf-8"))["name"], "莉莉絲")

    def test_edit_stats(self):
        """數值修改：沿用範圍限制、全部檢查通過才套用、存讀檔保留、撤回那一回合時一併還原。"""
        pid = self.st["player"]["id"]
        self.game.play("x", lambda t: None, forced={"action": "喝酒請客", "target": "npc:莉莉絲"})
        deltas = self.game.edit_stats({"player.魅力": 77, "npcs.莉莉絲.skills.元素魔法": 500,
                                       f"rel.莉莉絲.{pid}.信任": 40, "inv.寒冰卷軸": 3,
                                       f"rel.莉莉絲.{pid}.tags": ["故人"]})
        st = self.game.state
        self.assertEqual(st["player"]["魅力"], 77)
        self.assertEqual(st["npcs"]["莉莉絲"]["skills"]["元素魔法"], 100)       # 上限
        self.assertEqual(st["rel"]["莉莉絲"][pid]["信任"], 40)
        self.assertEqual(st["inv"]["寒冰卷軸"], 3)
        self.assertEqual(st["rel"]["莉莉絲"][pid]["tags"], ["故人"])
        self.assertTrue(deltas)
        for bad in ({"player.魅力": "很多"}, {"flags.x": 1}, {"npc.魅力": 1}, {"npcs.莉莉絲.override": None},
                    {"player.魅力": 1, "player.不存在": 1}):
            with self.subTest(bad=bad), self.assertRaises(InvalidAction):
                self.game.edit_stats(bad)
        self.assertEqual(self.game.state["player"]["魅力"], 77)                 # 失敗的修改完全沒套用
        self.assertEqual(self.reload().state["player"]["魅力"], 77)
        self.game.undo()
        self.assertNotEqual(self.game.state["player"]["魅力"], 77)


class TurnTests(unittest.TestCase):
    def setUp(self):
        self.scen = load_scenario(_paths.DATA, SID)
        self.game = Game(self.scen, None, config())

    def test_at_and_clock(self):
        start = self.game.turns[0]["at"]
        self.assertEqual(start["time"], "星曆742年紅葉月初一・清晨")
        self.assertEqual(start["loc"], "橡木酒館")
        rec = self.game.play("x", lambda t: None, forced={"action": "喝酒請客", "target": "npc:莉莉絲"})
        self.assertEqual(rec["at"], start)    # 回合「開始」的時間
        c = clock(self.scen, self.game.state)
        self.assertEqual((c["year"], c["month"], c["slot_index"], c["tick"]), (742, "紅葉月", 0, 2))   # 喝酒請客耗 2 刻
        self.assertEqual(len(c["slots"]), 4)
        self.assertEqual(c["slot_skies"][0], "dawn")   # 清晨的天色是黎明

    def test_export(self):
        self.game.play("我向精靈問好", lambda t: None, forced={"action": "喝酒請客", "target": "npc:莉莉絲"})
        md = game_export.render(self.scen, self.game.state, self.game.turns, "md", with_rolls=True)
        self.assertIn("# 集結啟程", md)
        self.assertIn(f"### {self.game.turns[0]['at']['time']}｜橡木酒館", md)
        self.assertIn("> 你：我向精靈問好", md)
        self.assertIn("*喝酒請客 → 莉莉絲｜2d6[", md)   # 有檢定的行動附上擲骰（骰面、加值、難度）
        txt = game_export.render(self.scen, self.game.state, self.game.turns, "txt", with_input=False)
        self.assertNotIn("我向精靈問好", txt)
        self.assertIn(f"── {self.game.turns[0]['at']['time']}｜橡木酒館 ──", txt)
        path = self.game.export("txt", folder=_paths.temp_dir(self))
        self.assertTrue(path.name.startswith("集結啟程_") and path.suffix == ".txt")
        with self.assertRaises(ValueError):
            game_export.render(self.scen, self.game.state, self.game.turns, "pdf")


if __name__ == "__main__":
    unittest.main()
