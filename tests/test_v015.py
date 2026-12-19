"""0.15.0：時段的開始時刻、認識與稱呼、玩家在遊戲中新增與修改事物。不需要模型。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # 用 -I 執行時也找得到 _paths
import _paths  # noqa: E402
import game_create as create  # noqa: E402
import game_relations as relations  # noqa: E402
import sys_appinfo as appinfo  # noqa: E402
import sys_saves as saves  # noqa: E402
from game_chrono import Calendar  # noqa: E402
from game_expr import evaluate  # noqa: E402
from game_game import Game  # noqa: E402
from game_prompts import environment_text  # noqa: E402
from game_scenario import load_scenario  # noqa: E402
from game_state import build_ctx, clock, new_state  # noqa: E402
from test_format import edit  # noqa: E402

def load_errors(data) -> str:
    try:
        load_scenario(data, _paths.SID)
    except ValueError as e:
        return str(e)
    return ""


SLOTS = [["深夜", "深夜", "00:00"], ["早晨", "早晨", "06:00"], ["白天", "白天", "09:00"], ["夜晚", "夜晚", "18:00"]]


class ClockTests(unittest.TestCase):
    def test_clock_from_ticks(self):
        cal = Calendar.build({"time_slots": SLOTS, "ticks": 60, "format": "{slot}{clock}／{hour}點{minute}分"}, {})
        self.assertEqual(cal.clock(1, 0), (6, 0))
        self.assertEqual(cal.clock(1, 30), (7, 30))      # 早晨 06:00～09:00 分 60 刻：一刻 3 分鐘
        self.assertEqual(cal.clock(3, 59), (23, 54))     # 最後一個時段到隔天 00:00（一刻 6 分鐘）
        self.assertEqual(cal.text(1, "早晨", 20), "早晨07:00／7點0分")
        plain = Calendar.build({"time_slots": ["早", "晚"], "format": "{slot}{clock}"}, {})
        self.assertIsNone(plain.clock(0, 0))
        self.assertEqual(plain.text(1, "早"), "早")       # 沒有時刻時是空字串

    def test_no_ticks_and_midnight(self):
        cal = Calendar.build({"time_slots": [["晚", "", "18:00"], ["夜", "", "23:00"], ["晨", "", "05:00"]]}, {})
        self.assertEqual(cal.clock(1, 0), (23, 0))
        self.assertEqual(cal.clock(2, 0), (5, 0))

    def test_validation_and_expr(self):
        data = _paths.copy_data(self)
        names = [s[0] if isinstance(s, list) else s
                 for s in load_scenario(_paths.DATA, _paths.SID).world["calendar"]["time_slots"]]
        bad = [[n, "", "07:00"] for n in names]
        edit(data, "world.json", lambda w: w["calendar"].update(time_slots=bad))
        self.assertIn("開始時刻不能重複", load_errors(data))
        half = [[n, "", "07:00"] if i == 0 else [n, ""] for i, n in enumerate(names)]
        edit(data, "world.json", lambda w: w["calendar"].update(time_slots=half))
        self.assertIn("每個時段都寫", load_errors(data))
        good = [[n, "", f"{(i * 24 // len(names)):02d}:00"] for i, n in enumerate(names)]
        edit(data, "world.json", lambda w: w["calendar"].update(time_slots=good, ticks=0))
        edit(data, "scn_集結啟程.json", lambda s: s["start"].update(tick=0))
        self.assertEqual(load_errors(data), "")
        scen = load_scenario(data, _paths.SID)
        state = new_state(scen)
        h, m = scen.calendar.clock(state["time"]["slot"], 0)
        ctx = build_ctx(scen, state)
        self.assertEqual(evaluate("time.clock", ctx), h * 100 + m)
        self.assertEqual(evaluate("time.hour", ctx), h)
        self.assertEqual(clock(scen, state)["clock"], f"{h:02d}:{m:02d}")
        self.assertIn("【時刻】", environment_text(scen, state))
        plain = load_scenario(_paths.DATA, _paths.SID)
        self.assertEqual(evaluate("time.clock", build_ctx(plain, new_state(plain))), -1)

    def test_unused_season_is_fine(self):
        data = _paths.copy_data(self)
        edit(data, "world.json", lambda w: w["calendar"].setdefault("seasons", {}).update({"雨季": {"desc": "沒有月份用到"}}))
        self.assertEqual(load_errors(data), "")


class StrangerTests(unittest.TestCase):
    def setUp(self):
        self.scen = load_scenario(_paths.DATA, _paths.SID)
        self.state = new_state(self.scen)
        self.pid = self.state["player"]["id"]
        plain = [c for c in self.state["npcs"]
                 if relations._plain(self.scen, self.state["rel"].get(c, {}).get(self.pid))
                 and relations._plain(self.scen, self.state["rel"].get(self.pid, {}).get(c))]
        if not plain:   # 範例世界每個人都和主角有關係：清掉一個人的關係來測
            c = next(iter(self.state["npcs"]))
            self.state["rel"].get(c, {}).pop(self.pid, None)
            self.state["rel"].get(self.pid, {}).pop(c, None)
            plain = [c]
        self.cid = plain[0]

    def test_relation_decides(self):
        self.assertFalse(relations.is_known(self.scen, self.state, self.cid))
        name = relations.display_name(self.scen, self.state, self.cid)
        self.assertNotEqual(name, self.state["npcs"][self.cid]["name"])
        self.state["epithets"] = {self.cid: "蒙面人"}
        self.assertEqual(relations.display_name(self.scen, self.state, self.cid), "蒙面人")
        rel = relations.entry(self.scen, self.state, self.cid, self.pid)
        rel["tags"] = ["點頭之交"]
        self.assertTrue(relations.is_known(self.scen, self.state, self.cid))
        self.assertEqual(relations.display_name(self.scen, self.state, self.cid), self.state["npcs"][self.cid]["name"])
        rel["tags"] = []
        self.state["known"] = [self.cid]
        self.assertTrue(relations.is_known(self.scen, self.state, self.cid))
        self.assertTrue(relations.is_known(self.scen, self.state, self.pid))

    def test_fallback_alias(self):
        card = self.scen.characters[self.cid]
        for gender, age, want in (("女", 22, "年輕女子"), ("男", 45, "中年男子"), ("", None, "陌生人"), ("女", 15, "少女")):
            card["gender"], card["age"] = gender, age
            self.state["npcs"][self.cid]["age"] = age
            self.assertEqual(relations.fallback_alias(self.scen, self.state, self.cid), want)
        self.assertEqual(relations.clean_alias("「長髮美女」"), "長髮美女")
        self.assertEqual(relations.clean_alias("一"), "")
        self.assertEqual(relations.clean_alias("這是一個非常非常長的稱呼"), "")


class PlayerMadeTests(unittest.TestCase):
    def setUp(self):
        self.cfg = appinfo.default_config()
        self.scen = load_scenario(_paths.DATA, _paths.SID)
        self.g = Game(self.scen, None, self.cfg)

    def test_add_character_item_location(self):
        st, scen = self.g.state, self.g.scen
        r = create.add_by_player(scen, st, "character", {"name": "神秘旅人", "gender": "男", "age": 30, "brief": "背著長劍"})
        cid = r["id"]
        self.assertIn(cid, st["npcs"])
        self.assertEqual(st["npcs"][cid]["location"], st["location"])
        self.assertTrue(relations.is_known(scen, st, cid))   # 自己新增的人直接算認識
        away = create.add_by_player(scen, st, "character", {"name": "遠方友人", "where": "away"})
        self.assertEqual(st["npcs"][away["id"]]["location"], "away")
        it = create.add_by_player(scen, st, "item", {"name": "舊懷錶", "desc": "停在三點", "count": 2})
        self.assertEqual(st["inv"][it["id"]], 2)
        loc = create.add_by_player(scen, st, "location", {"name": "秘密小屋", "desc": "林間"})
        self.assertIn(loc["id"], scen.locations)
        self.assertTrue(any(x.get("to") == loc["id"] for x in scen.locations[st["location"]].get("exits", [])))
        self.assertTrue(all(x["reviewed"] and x["touched"] for x in st["created"]))
        # 節檢查判 drop 也不會刪（一開始就算互動過）
        create.apply_review(scen, st, {x["id"]: {"verdict": "drop"} for x in st["created"]})
        self.assertEqual(len(st["created"]), 4)
        with self.assertRaises(create.CreateError):
            create.add_by_player(scen, st, "character", {"name": "神秘旅人"})   # 撞名
        with self.assertRaises(create.CreateError):
            create.add_by_player(scen, st, "item", {"name": "空氣", "count": 0})
        with self.assertRaises(create.CreateError):
            create.add_by_player(scen, st, "quest", {"name": "任務"})

    def test_card_is_checked(self):
        st, scen = self.g.state, self.g.scen
        attr = next(iter(scen.attr_defs))
        hi = scen.attr_defs[attr].get("max", 999)
        with self.assertRaises(create.CreateError):
            create.add_by_player(scen, st, "character", {}, card={"name": "怪人", "attrs": {"沒有的能力": 1}})
        r = create.add_by_player(scen, st, "character", {}, card={"name": "怪力", "attrs": {attr: hi + 1000}})
        self.assertEqual(st["npcs"][r["id"]][attr], hi)   # 超出範圍的數值夾在上限

    def test_text_override_survives_undo_and_reconcile(self):
        g = self.g
        item = g.scen.items[0]
        old = item["name"]
        g.state["overrides"]["items"] = {item["id"]: {"name": "改過的名字"}}
        create.sync(g.scen, g.state)
        self.assertEqual(item["name"], "改過的名字")
        g.state["overrides"]["items"] = {}
        create.sync(g.scen, g.state)
        self.assertEqual(item["name"], old)        # 拿掉覆寫就還原
        g.state["overrides"]["items"] = {item["id"]: {"name": "改過的名字"}, "沒有的物品": {"name": "x"}}
        saves.reconcile(g.scen, g.state)
        self.assertNotIn("沒有的物品", g.state["overrides"]["items"])


class GameEditTests(unittest.TestCase):
    """Game 層：修改物品、地點、任務；回合後整理的認識與稱呼；畫面資料換掉真名。"""

    def setUp(self):
        from test_novel import FakeLLM
        self.cfg = appinfo.default_config()
        self.scen = load_scenario(_paths.DATA, _paths.SID)
        self.g = Game(self.scen, FakeLLM(), self.cfg)

    def look(self):
        a = next(a for a in self.g.scen.actions if a.get("builtin") == "look")
        self.g.play("", lambda t: None, forced={"action": a["id"], "target": "self"})

    def stranger(self):
        """清掉一位在場人物和主角的關係，讓他變成陌生人（沒有在場人物時找不在場的）。"""
        st, pid = self.g.state, self.g.state["player"]["id"]
        from game_state import present_npcs
        here = present_npcs(st)
        cid = (here or list(st["npcs"]))[0]
        st["rel"].get(cid, {}).pop(pid, None)
        st["rel"].get(pid, {}).pop(cid, None)
        self.assertFalse(relations.is_known(self.g.scen, st, cid))
        return cid, bool(here)

    def test_edit_text_structure_and_undo(self):
        g = self.g
        self.look()
        item = g.scen.items[0]
        with self.assertRaises(Exception):
            g.edit_entity("location", g.state["location"], {"exits": [g.state["location"]]})
        g.edit_entity("item", item["id"], {"name": "新名字", "desc": "新的描述"})
        self.assertEqual(item["name"], "新名字")
        g.undo()                                     # 文字覆寫撤回不還原
        self.assertEqual(create.edit_target(g.scen, "item", item["id"])["name"], "新名字")
        g.edit_entity("item", item["id"], {"name": ""})   # 空字串＝恢復原本的
        self.assertNotEqual(create.edit_target(g.scen, "item", item["id"])["name"], "新名字")
        loc = g.add_entity("location", {"name": "林間空地"})["id"]
        other = next(x for x in g.scen.locations if x not in (loc, g.state["location"]))
        g.edit_entity("location", loc, {"exits": [other]})
        made = create.find(g.state, loc)
        self.assertEqual([x["to"] for x in made["def"]["exits"]], [other])
        self.assertEqual(made["link"], {})           # 原本連著的地點不在清單裡：連結拿掉
        with self.assertRaises(Exception):
            g.edit_entity("location", loc, {"exits": []})

    def test_aftermath_names(self):
        g = self.g
        self.look()
        cid, here = self.stranger()
        if not here:
            self.skipTest("開場沒有在場人物")
        real = g.state["npcs"][cid]["name"]
        g.llm.replies = [{"names_learned": [], "epithets": [{"id": cid, "text": "斗篷客"}]}]
        g.after_turn(suggest=False)
        sch = g.llm.calls[-1]["schema"]["properties"]
        self.assertIn("names_learned", sch)
        self.assertIn("【主角還不認識的在場人物】", g.llm.calls[-1]["msgs"][1]["content"])
        self.assertEqual(relations.display_name(g.scen, g.state, cid), "斗篷客")
        self.look()
        prompt = "\n".join(m["content"] for m in g.llm.streamed[-1])
        self.assertIn(f"{real}＝「斗篷客」", prompt)
        g.llm.replies = [{"names_learned": [cid], "epithets": []}]
        out = g.after_turn(suggest=False)
        self.assertTrue(relations.is_known(g.scen, g.state, cid))
        self.assertIn(f"得知了{real}的名字", out["changes"])
        g.undo()
        self.assertFalse(relations.is_known(g.scen, g.state, cid))   # 撤回那一回合：又不認識了

    def test_epithet_cannot_use_real_name(self):
        g = self.g
        self.look()
        cid, here = self.stranger()
        if not here:
            self.skipTest("開場沒有在場人物")
        real = g.state["npcs"][cid]["name"]
        g.llm.replies = [{"epithets": [{"id": cid, "text": real[:2] + "大人"}]}]
        g.after_turn(suggest=False)
        self.assertNotIn(cid, g.state.get("epithets", {}))

    def test_mask_view(self):
        import app
        g = self.g
        cid, _ = self.stranger()
        real = g.state["npcs"][cid]["name"]
        table = app.stranger_table(g.scen, g.state)
        self.assertIn(real, table)
        view = {"npcs": [{"id": cid, "name": real}], "turns": [{"narration": f"{real}來了", "facts": [f"和{real}交談"]}]}
        out = app.mask_names(view, table)
        self.assertEqual(out["npcs"][0]["id"], cid)              # id 不動
        self.assertNotEqual(out["npcs"][0]["name"], real)
        self.assertEqual(out["turns"][0]["narration"], f"{real}來了")   # 正文不動
        self.assertNotIn(real, out["turns"][0]["facts"][0])


if __name__ == "__main__":
    unittest.main()
