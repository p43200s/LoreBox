"""0.14.1：星期與假日、休息日行程、地點開放條件、AI 排行程。不需要模型。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # 用 -I 執行時也找得到 _paths
import _paths  # noqa: E402
import game_plans as plans  # noqa: E402
import sys_appinfo as appinfo  # noqa: E402
from game_chrono import Calendar  # noqa: E402
from game_expr import evaluate  # noqa: E402
from game_game import Game  # noqa: E402
from game_prompts import environment_text  # noqa: E402
from game_scenario import load_scenario  # noqa: E402
from test_format import edit  # noqa: E402
from game_state import build_ctx, new_state, refresh_npc_locations, scheduled_location  # noqa: E402
from test_novel import FakeLLM  # noqa: E402

CAL = {"time_slots": ["早", "晚"], "months": [{"name": "一月", "days": 31}, {"name": "二月", "days": 28}],
       "week": [{"name": "週一"}, {"name": "週二"}, {"name": "週日", "rest": True}], "week_start": 1,
       "holidays": [{"name": "元旦", "month": 1, "date": 2, "desc": "到處放煙火"},
                    {"name": "紀念日", "month": 2, "date": 1, "rest": False}]}
START = {"year": 1, "month": 1, "date": 1, "day": 1}


class CalendarTests(unittest.TestCase):
    def test_weekday_holiday_rest(self):
        cal = Calendar.build({**CAL, "format": "{month}{date}日{weekday}{holiday}"}, START)
        self.assertEqual([cal.weekday(d) for d in (1, 2, 3, 4)], ["週二", "週日", "週一", "週二"])
        self.assertEqual(cal.holiday(2)["name"], "元旦")
        self.assertTrue(cal.is_rest(2))                 # 週日又是元旦
        self.assertFalse(cal.is_rest(1))
        self.assertIsNone(cal.holiday(1))
        self.assertEqual(cal.text(2, "早"), "一月2日週日元旦")
        self.assertEqual(cal.holiday(32)["name"], "紀念日")
        self.assertFalse(cal.is_rest(32) and cal.weekday(32) != "週日")   # rest: false 的假日不放假
        self.assertEqual(cal.text(1, "早"), "一月1日週二")

    def test_no_week(self):
        cal = Calendar.build({"time_slots": ["早"]}, {})
        self.assertEqual((cal.weekday(5), cal.holiday(5), cal.is_rest(5)), ("", None, False))

    def test_validation(self):
        errs = []
        bad = {**CAL, "week_start": 9, "holidays": [{"name": "怪日", "month": 2, "date": 30}, {"date": 1}]}
        Calendar.build(bad, START).validate(bad, START, errs)
        text = "\n".join(errs)
        self.assertIn("week_start", text)
        self.assertIn("holidays[0] 的 date", text)
        self.assertIn("holidays[1] 的 name", text)
        errs = []
        nowk = {"time_slots": ["早"], "week_start": 0}
        Calendar.build(nowk, {}).validate(nowk, {}, errs)
        self.assertTrue(any("沒有設定 calendar.week" in e for e in errs))


class ScheduleTests(unittest.TestCase):
    """休息日行程與開放條件：用赤焰龍谷的記憶體副本加上星期（第 1 天平日、第 2 天休息）。"""

    def setUp(self):
        self.scen = load_scenario(_paths.DATA, _paths.SID)
        cal = self.scen.world["calendar"]
        cal["week"] = [{"name": "平日"}, {"name": "假日", "rest": True}]
        cal["week_start"] = 0
        self.scen._calendar = None
        self.state = new_state(self.scen)
        self.npc = next(c for c in self.state["npcs"] if c not in self.state.get("party", []))
        locs = list(self.scen.locations)
        self.a, self.b, self.c = locs[:3]
        self.slot0 = self.scen.time_slots[0]
        self.scen.characters[self.npc]["schedule"] = {"default": self.a, self.slot0: self.b, "rest": {self.slot0: self.c}}

    def where(self, day, slot=0):
        return scheduled_location(self.scen, self.state, self.npc, day, slot)

    def test_rest_day_uses_rest_schedule(self):
        start = self.state["time"]["day"]
        weekday = start if not self.scen.calendar.is_rest(start) else start + 1
        rest = weekday + 1
        self.assertEqual(self.where(weekday), self.b)
        self.assertEqual(self.where(rest), self.c)
        self.assertEqual(self.where(rest, 1), self.a)   # rest 沒寫的時段：平日的手寫時段不套用，用 default
        del self.scen.characters[self.npc]["schedule"]["rest"]
        self.assertEqual(self.where(rest), self.a)      # 沒有休息日行程：不去平日的地方

    def test_rest_default_and_ai_plan(self):
        start = self.state["time"]["day"]
        weekday = start if not self.scen.calendar.is_rest(start) else start + 1
        self.state["plans"] = {self.npc: {"day": weekday, "slots": {self.scen.time_slots[1]: self.c}}}
        self.assertEqual(self.where(weekday, 1), self.c)   # 沒手寫的時段照 AI
        self.assertEqual(self.where(weekday, 0), self.b)   # 手寫的優先
        self.assertEqual(self.where(weekday + 2, 1), self.a)   # 別天的計畫不算
        self.scen.characters[self.npc]["schedule"]["rest"] = {"default": self.c}
        self.assertEqual(self.where(weekday + 1, 1), self.c)

    def test_open_condition(self):
        start = self.state["time"]["day"]
        weekday = start if not self.scen.calendar.is_rest(start) else start + 1
        self.scen.locations[self.b]["open"] = "not time.rest and time.slot != 0"
        self.assertEqual(self.where(weekday), self.a)       # 排到關閉的地點：退回 default
        self.scen.locations[self.a]["open"] = False
        self.assertEqual(self.where(weekday), "away")       # default 也關閉
        self.scen.locations[self.b]["open"] = "flags.x =="   # 錯的條件當作開放（驗證另外報錯）
        self.assertEqual(self.where(weekday), self.b)

    def test_refresh_and_ctx(self):
        self.state["time"]["slot"] = 0
        refresh_npc_locations(self.scen, self.state)
        day = self.state["time"]["day"]
        want = self.c if self.scen.calendar.is_rest(day) else self.b
        if self.npc not in self.state.get("party", []):
            self.assertEqual(self.state["npcs"][self.npc]["location"], want)
        ctx = build_ctx(self.scen, self.state)
        self.assertEqual(evaluate("time.rest", ctx), self.scen.calendar.is_rest(day))
        self.assertIn(evaluate("time.weekday", ctx), ("平日", "假日"))

    def test_validation(self):
        data = _paths.copy_data(self)
        edit(data, "world.json", lambda w: w["calendar"].update(week=[{"name": "平日"}, {"name": "假日", "rest": True}]))
        edit(data, f"chr_{self.npc}.json", lambda c: {**c, "schedule": {"default": self.a, "rest": {"沒有的時段": self.a}, "ai": "yes"}})
        edit(data, f"loc_{self.a}.json", lambda c: {**c, "open": "1 +"})
        with self.assertRaises(ValueError) as cm:
            load_scenario(data, _paths.SID)
        msg = str(cm.exception)
        self.assertIn("schedule.rest 時段「沒有的時段」", msg)
        self.assertIn("schedule.ai", msg)
        self.assertIn("的 open", msg)

    def test_holiday_in_narrator_env(self):
        self.scen.world["calendar"]["holidays"] = [{"name": "豐收祭", "day_of_year": 1, "desc": "廣場擺滿攤位"}] \
            if not self.scen.calendar.months else []
        if self.scen.calendar.months:
            self.scen.world["calendar"]["holidays"] = [{"name": "豐收祭", "month": self.scen.calendar.date(self.state["time"]["day"])["month_no"],
                                                       "date": self.scen.calendar.date(self.state["time"]["day"])["date"], "desc": "廣場擺滿攤位"}]
        self.scen._calendar = None
        text = environment_text(self.scen, self.state)
        self.assertIn("【今天】", text)
        self.assertIn("豐收祭（廣場擺滿攤位）", text)


class PlanTests(unittest.TestCase):
    def setUp(self):
        self.scen = load_scenario(_paths.DATA, _paths.SID)
        self.cfg = appinfo.default_config()
        self.scen.world["ai"] = {**(self.scen.world.get("ai") or {}), "schedule": True}

    def look(self, g):
        a = next(a for a in g.scen.actions if a.get("builtin") == "look")
        return {"action": a["id"], "target": "self"}

    def test_request_and_parse(self):
        st = new_state(self.scen)
        cids = plans.due(self.scen, st)
        self.assertTrue(cids)
        self.assertLessEqual(len(cids), plans.MAX_NPCS)
        msgs, schema, todo = plans.build_request(self.scen, st, cids)
        self.assertIn("【人物】", msgs[1]["content"])
        cid = next(iter(todo))
        slot = todo[cid][0]
        locs = list(self.scen.locations)
        closed = locs[1]
        self.scen.locations[closed]["open"] = False
        raw = {"plans": [{"npc": cid, slot: closed}, {"npc": "沒有這個人", slot: locs[0]}]}
        got, notes = plans.parse(self.scen, st, raw, todo)
        self.assertNotIn(slot, got[cid]["slots"])          # 關閉的地點不收
        self.assertTrue(notes)
        raw = {"plans": [{"npc": cid, slot: locs[0]}]}
        got, _ = plans.parse(self.scen, st, raw, todo)
        self.assertEqual(got[cid]["slots"][slot], locs[0])
        self.assertEqual(set(got), set(todo))                # 沒回應的人也記下這一天，不重問
        plans.apply(st, got)
        self.assertNotIn(cid, plans.due(self.scen, st))

    def test_written_slots_not_planned(self):
        st = new_state(self.scen)
        cid = next(c for c in plans.due(self.scen, st))
        day, start = plans.target(self.scen, st)
        hand = [s for s in self.scen.time_slots if s in (self.scen.characters[cid].get("schedule") or {})]
        req = plans.build_request(self.scen, st, [cid])
        if req:
            self.assertFalse(set(req[2][cid]) & set(hand))

    def test_game_plans_and_undo(self):
        for c in self.scen.characters.values():   # 只留 default，所有時段都交給 AI
            c["schedule"] = {"default": (c.get("schedule") or {}).get("default", list(self.scen.locations)[0])}
        g = Game(self.scen, FakeLLM(), self.cfg)
        g.play("", lambda t: None, forced=self.look(g))
        day, start = plans.target(g.scen, g.state)
        g.llm.replies = [{}]   # 回合後整理
        cids = plans.due(g.scen, g.state)
        slot = g.scen.time_slots[start]
        loc = list(g.scen.locations)[0]
        g.llm.replies.append({"plans": [{"npc": c, slot: loc} for c in cids]})
        out = g.after_turn(suggest=False)
        self.assertTrue(any("排好了" in n for n in out["notes"]), out["notes"])
        self.assertEqual(g.state["plans"][cids[0]]["slots"][slot], loc)
        self.assertEqual(g.turns[-1]["state"]["plans"][cids[0]]["day"], day)   # 也寫進最新快照
        self.assertIn(cids[0], g.turns[-1]["plans"])
        self.assertIn("plans", g.debug_state())
        g.undo()
        self.assertNotIn(cids[0], g.state.get("plans", {}))

    def test_no_ai_no_plans(self):
        g = Game(self.scen, None, self.cfg)
        g.play("", lambda t: None, forced=self.look(g))
        g.after_turn(suggest=False)
        self.assertEqual(g.state.get("plans"), {})


class SchoolSampleTests(unittest.TestCase):
    """星見學園的範例：週末教室不開、千鶴休息日去海濱公園。"""

    def test_weekend_in_school(self):
        scen = load_scenario(_paths.DATA, f"{_paths.WORLD_SCHOOL}.青春三年戀愛物語")
        cal = scen.calendar
        st = new_state(scen)
        start = st["time"]["day"]
        self.assertEqual(cal.weekday(start), "週一")
        self.assertEqual(cal.holiday(start)["name"], "開學典禮")
        sat = start + 5
        self.assertTrue(cal.is_rest(sat))
        slot = scen.time_slots.index("白天")
        self.assertEqual(scheduled_location(scen, st, "白川詩織", start, slot), "教室")
        self.assertEqual(scheduled_location(scen, st, "葉山千鶴", start, slot), "星見商店街")
        self.assertEqual(scheduled_location(scen, st, "葉山千鶴", sat, slot), "海濱公園")
        self.assertNotEqual(scheduled_location(scen, st, "白川詩織", sat, slot), "教室")   # 週末教室不開
        self.assertIn("白川詩織", plans.due(scen, st))          # 學生開了 schedule.ai
        self.assertNotIn("葉山千鶴", plans.due(scen, st))


if __name__ == "__main__":
    unittest.main()
