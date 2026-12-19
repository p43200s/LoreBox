"""規則：時間刻度、各類對象、內建行動、焦點、模式、章節傳承、同行、陣營立場。不需要模型。"""
import json
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # 用 -I 執行時也找得到 _paths
import _paths  # noqa: E402
import game_export as export  # noqa: E402
import sys_appinfo as appinfo  # noqa: E402
from game_expr import evaluate  # noqa: E402
from game_game import Game  # noqa: E402
from game_prompts import build_intent_request, build_turn_message, guard_go, normalize_intent  # noqa: E402
from game_rules import (EXIT_ACTION_ID, InvalidAction, available_actions, duration, find_action,  # noqa: E402
                        resolve, target_options)
from game_scenario import load_scenario  # noqa: E402
from game_state import (advance_time, build_ctx, current_weather, new_state, present_npcs,  # noqa: E402
                        season_info, set_weather)
from game_rules import apply_effects, with_item_options  # noqa: E402
from game_prompts import environment_text  # noqa: E402
import game_relations as relations  # noqa: E402
from game_prompts import build_narrator_system  # noqa: E402

WORLD = _paths.WORLD
SID = _paths.SID
SCN = "scn_集結啟程.json"


def edit(data, name: str, fn) -> None:
    p = data / "worlds" / WORLD / name
    obj = json.loads(p.read_text(encoding="utf-8-sig")) if p.exists() else None
    p.write_text(json.dumps(fn(obj), ensure_ascii=False), encoding="utf-8")


def rng() -> random.Random:
    return random.Random(3)


def total_ticks(scen, st) -> int:
    t = st["time"]
    return scen.calendar.to_ticks(t["day"], t["slot"], t["tick"])


class TimeTests(unittest.TestCase):
    def setUp(self):
        self.scen = load_scenario(_paths.DATA, SID)
        self.state = new_state(self.scen)

    def test_ticks_and_slots(self):
        before = total_ticks(self.scen, self.state)
        res = resolve(self.scen, self.state, "喝酒請客", "npc:莉莉絲", rng())
        self.assertEqual(res["ticks"], 2)
        self.assertEqual(total_ticks(self.scen, self.state), before + 2)
        res = resolve(self.scen, self.state, "等待", "here", rng())
        self.assertEqual(res["ticks"], self.scen.calendar.ticks)   # 等待 1 個時段＝4 刻

    def test_wait_until_slot(self):
        """等待到某個時段：可選對象是目前時段以外的每個時段；跳到那個時段的第一刻，最多到隔天，
        途中經過的時段都算 crossed（slot 事件照常檢查），不受耗時倍率影響；意圖解析看得到這個選項。"""
        scen, st = self.scen, self.state
        slots = scen.time_slots
        st["time"].update(slot=1, tick=2)
        opts = target_options(scen, st, scen.action("等待"))
        self.assertEqual(opts, ["here", *(f"slot:{s}" for i, s in enumerate(slots) if i != 1)])
        day = st["time"]["day"]
        res = resolve(scen, st, "等待", f"slot:{slots[3]}", rng())
        self.assertEqual((st["time"]["day"], st["time"]["slot"], st["time"]["tick"]), (day, 3, 0))
        self.assertEqual(res["ticks"], 2 + scen.calendar.ticks)
        self.assertEqual(res["crossed"], [slots[2], slots[3]])
        self.assertTrue(any(f"一直待到了{slots[3]}" in f for f in res["facts"]))
        self.assertEqual(res["target_name"], slots[3])
        res = resolve(scen, st, "等待", f"slot:{slots[1]}", rng())   # 已過的時段：等到隔天
        self.assertEqual((st["time"]["day"], st["time"]["slot"], st["time"]["tick"]), (day + 1, 1, 0))
        self.assertTrue(res["new_day"])
        with self.assertRaises(InvalidAction):                          # 目前的時段不能選
            resolve(scen, st, "等待", f"slot:{slots[1]}", rng())
        msgs, schema, options = build_intent_request(scen, st, "睡到天亮", "")
        self.assertIn(f"slot:{slots[0]}", schema["properties"]["target"]["enum"])
        self.assertIn("slot:時段", msgs[0]["content"])
        self.assertEqual(normalize_intent({"action": "等待", "target": slots[0]}, options, st, "其他")[:2],
                         ("等待", f"slot:{slots[0]}"))   # 模型只寫了時段名稱

    def test_crossed_slots(self):
        st = self.state
        st["time"].update(slot=1, tick=3)
        new_day, crossed = advance_time(self.scen, st, 2)
        self.assertFalse(new_day)
        self.assertEqual(crossed, [self.scen.time_slots[2]])
        self.assertEqual((st["time"]["slot"], st["time"]["tick"]), (2, 1))
        _, crossed = advance_time(self.scen, st, 2)            # 時段內移動：沒有經過交界
        self.assertEqual(crossed, [])
        new_day, crossed = advance_time(self.scen, st, self.scen.calendar.per_day * 2)   # 兩天：每個時段只列一次
        self.assertTrue(new_day)
        self.assertEqual(sorted(crossed), sorted(self.scen.time_slots))

    def test_status_time_multiplier(self):
        data = _paths.copy_data(self)

        def add_tag(w):
            w["sheet"]["status"].append({"id": "心境", "name": "心境", "type": "tag",
                                         "options": [{"name": "平常"}, {"name": "頓悟", "time_scale": 0.5}]})
            return w
        edit(data, "world.json", add_tag)
        scen = load_scenario(data, SID)
        st = new_state(scen)
        learn = scen.action("請教劍術")   # 3 刻
        self.assertEqual(duration(scen, st, learn, build_ctx(scen, st), rng()), 3)
        st["player"]["status"]["心境"] = "頓悟"
        self.assertEqual(duration(scen, st, learn, build_ctx(scen, st), rng()), 2)   # 1.5 無條件進位


class TargetTests(unittest.TestCase):
    def setUp(self):
        self.scen = load_scenario(_paths.DATA, SID)
        self.state = new_state(self.scen)

    def opts(self, aid):
        return target_options(self.scen, self.state, self.scen.action(aid))

    def test_look_covers_every_kind(self):
        refs = self.opts("觀察")
        for r in ("self", "here", "npc:莉莉絲", "absent:巴林", "item:治療藥水", "object:補給箱"):
            self.assertIn(r, refs)

    def test_item_filter(self):
        self.assertEqual(self.opts("研讀寒冰卷軸"), [])   # 沒有寒冰卷軸
        self.state["inv"]["寒冰卷軸"] = 1
        self.assertEqual(self.opts("研讀寒冰卷軸"), ["item:寒冰卷軸"])

    def test_bad_ref(self):
        for bad in ("莉莉絲", "npc:", "npc:no_such", "foo:bar"):
            with self.subTest(bad=bad), self.assertRaises(InvalidAction):
                resolve(self.scen, json.loads(json.dumps(self.state)), "喝酒請客", bad, rng())

    def test_every_available_action_resolves(self):
        for action, refs in available_actions(self.scen, self.state):
            for ref in refs:
                with self.subTest(action=action["id"], ref=ref):
                    st = json.loads(json.dumps(self.state))
                    resolve(self.scen, st, action["id"], ref, rng())
                    self.assertEqual(st["turn"], 1)


class BuiltinTests(unittest.TestCase):
    def setUp(self):
        self.scen = load_scenario(_paths.DATA, SID)
        self.state = new_state(self.scen)

    def test_take_and_drop(self):
        n = self.state["inv"].get("治療藥水", 0)
        res = resolve(self.scen, self.state, "撿起", "object:補給箱", rng())
        self.assertEqual(self.state["inv"].get("治療藥水"), n + 1)
        self.assertIn("補給箱", self.state["taken"])
        self.assertTrue(any(d["path"] == "inv.治療藥水" for d in res["deltas"]))
        self.assertNotIn("object:補給箱", target_options(self.scen, self.state, self.scen.action("撿起")))
        resolve(self.scen, self.state, "丟棄", "item:治療藥水", rng())
        self.assertEqual(self.state["inv"]["治療藥水"], n)

    def test_go_clears_focus(self):
        resolve(self.scen, self.state, "喝酒請客", "npc:莉莉絲", rng())
        self.assertEqual(self.state["focus"], ["莉莉絲"])
        dest = target_options(self.scen, self.state, self.scen.action("前往"))[0]
        res = resolve(self.scen, self.state, "前往", dest, rng())
        self.assertEqual(self.state["location"], dest.split(":", 1)[1])
        self.assertEqual(self.state["focus"], [])
        self.assertEqual(res["target_kind"], "exit")

    def test_no_summon_builtin(self):
        """安排出場不再是內建行動（改成回合之間排隊，見 test_sheet）。"""
        self.assertIsNone(find_action(self.scen, self.state, "安排出場"))
        self.assertFalse(any(a.get("builtin") == "summon" for a in self.scen.actions))


class ModeTests(unittest.TestCase):
    def setUp(self):
        data = _paths.copy_data(self)

        def add_mode(w):
            w["modes"].append({"name": "切磋", "exit": {"name": "收手", "fact": "{player.name}收了手"},
                               "exit_when": "flags.認輸", "ticks": 1})
            return w

        def add_actions(acts):
            return acts + [
                {"name": "邀請切磋", "target": "npc", "effects": {"mode": {"enter": "切磋"}}},
                {"name": "出招", "target": "npc", "modes": ["切磋"]},
                {"name": "認輸", "target": "self", "modes": ["切磋"], "effects": {"flags.認輸": True}},
            ]
        edit(data, "world.json", add_mode)
        edit(data, "actions.json", add_actions)
        self.scen = load_scenario(data, SID)
        self.state = new_state(self.scen)

    def ids(self):
        return {a["id"] for a, _ in available_actions(self.scen, self.state)}

    def test_enter_filter_and_exit(self):
        self.assertNotIn("出招", self.ids())
        res = resolve(self.scen, self.state, "邀請切磋", "npc:莉莉絲", rng())
        self.assertEqual(res["mode"], "切磋")
        self.assertEqual(self.state["mode"]["with"][0]["id"], "莉莉絲")
        ids = self.ids()
        self.assertIn("出招", ids)
        self.assertIn(EXIT_ACTION_ID, ids)
        exit_name = find_action(self.scen, self.state, EXIT_ACTION_ID)["name"]
        msgs, schema, _ = build_intent_request(self.scen, self.state, "不打了", "")
        enum = schema["properties"]["action"]["enum"]
        self.assertIn(exit_name, enum)                 # 給模型看的是退出行動的名稱，不是內部 id
        self.assertNotIn(EXIT_ACTION_ID, enum)
        self.assertIn(f"- {exit_name}（", msgs[0]["content"])
        self.assertIn("觀察", ids)
        self.assertNotIn("喝酒請客", ids)   # 沒寫 modes 的行動只在探索時出現
        res = resolve(self.scen, self.state, "出招", "npc:莉莉絲", rng())
        self.assertEqual(res["ticks"], 1)   # 行動沒寫耗時：用模式的 ticks
        res = resolve(self.scen, self.state, EXIT_ACTION_ID, "self", rng())
        self.assertIsNone(self.state["mode"])
        self.assertEqual(res["ticks"], 1)   # 退出也用模式的 ticks，不是世界預設的 1 個時段
        self.assertIn(f"{self.state['player']['name']}收了手", res["facts"])
        self.assertIsNone(find_action(self.scen, self.state, EXIT_ACTION_ID))

    def test_exit_when(self):
        resolve(self.scen, self.state, "邀請切磋", "npc:莉莉絲", rng())
        res = resolve(self.scen, self.state, "認輸", "self", rng())
        self.assertIsNone(self.state["mode"])
        self.assertIn("「切磋」結束了", res["facts"])

    def test_opponent_leaves(self):
        resolve(self.scen, self.state, "邀請切磋", "npc:莉莉絲", rng())
        self.state["npcs"]["莉莉絲"]["override"] = {"location": "精靈遺跡", "until": "leave"}
        resolve(self.scen, self.state, "觀察", "self", rng())
        self.assertIsNone(self.state["mode"])


class EventAndEndingTests(unittest.TestCase):
    def test_slot_event_and_crossed(self):
        data = _paths.copy_data(self)
        scen0 = load_scenario(data, SID)
        nxt = scen0.time_slots[scen0.meta["start"]["slot"] + 1]
        edit(data, "events.json", lambda evs: (evs or []) + [
            {"name": "鐘響", "check_on": "slot", "when": f"'{nxt}' in time.crossed", "fact": "遠處傳來鐘聲"}])
        scen = load_scenario(data, SID)
        st = new_state(scen)
        res = resolve(scen, st, "喝酒請客", "npc:莉莉絲", rng())   # 2 刻：還在同一個時段
        self.assertNotIn("鐘響", res["events"])
        res = resolve(scen, st, "等待", "here", rng())
        self.assertIn("鐘響", res["events"])
        self.assertIn("遠處傳來鐘聲", res["facts"])

    def test_ending_uses_name(self):
        data = _paths.copy_data(self)
        edit(data, SCN, lambda m: {**m, "endings": [{"name": "提早收場", "when": "turn >= 1", "text": "完"}]})
        scen = load_scenario(data, SID)
        st = new_state(scen)
        res = resolve(scen, st, "等待", "here", rng())
        self.assertEqual(res["ending"]["name"], "提早收場")
        self.assertEqual(res["ending"]["id"], "提早收場")


class LegacyTests(unittest.TestCase):
    def setUp(self):
        self.data = _paths.copy_data(self)
        (self.data / "worlds" / WORLD / "scn_第二章.json").write_text(json.dumps({
            "name": "第二章", "opening": "一年後。", "start": {"location": "黑鐵鍛造坊"},
            "playable": ["亞瑟", "莉莉絲"],
            "continues": ["集結啟程"],
            "inherit": {"skills": ["劍術"], "items": True, "rel": ["莉莉絲"], "flags": ["巨龍"]},
        }, ensure_ascii=False), encoding="utf-8")
        self.ch1 = load_scenario(self.data, SID)
        self.ch2 = load_scenario(self.data, f"{WORLD}.第二章")

    def finished_chapter_one(self) -> dict:
        st = new_state(self.ch1)
        st["player"]["skills"]["劍術"] = 66
        st["player"]["skills"]["元素魔法"] = 44
        st["inv"]["寒冰卷軸"] = 1
        st["rel"]["莉莉絲"][st["player"]["id"]]["信任"] = 77
        st["rel"]["巴林"][st["player"]["id"]]["信任"] = 66
        st["flags"]["巨龍已討伐"] = True
        st["flags"]["領悟寒冰奧義"] = True
        st["ending"] = {"id": "屠龍英雄", "name": "屠龍英雄"}
        return export.legacy_package(self.ch1, st)

    def test_summary_and_left_behind(self):
        """前情提要：有前情摘要時用它加上最後的大事記；上一章的同伴沒跟來時，說書人會知道。"""
        st = new_state(self.ch1)
        st["chronicle"] = [{"turn": i, "when": "", "text": f"事{i}"} for i in range(20)]
        self.assertEqual(export.legacy_summary(st), "；".join(f"事{i}" for i in range(8, 20)))
        self.assertTrue(export.legacy_summary(st, "眾人在酒館結盟。").startswith("眾人在酒館結盟。\n最後的發展：事12"))
        st["party"] = ["莉莉絲", "巴林"]
        st["ending"] = {"id": "x", "name": "x"}
        pkg = export.legacy_package(self.ch1, st, "眾人在酒館結盟。")
        self.assertEqual(pkg["party_names"]["巴林"], st["npcs"]["巴林"]["name"])
        ch2 = load_scenario(self.data, f"{WORLD}.第二章")
        ch2.meta["inherit"] = {"party": ["莉莉絲"]}
        new = new_state(ch2, legacy=pkg)
        self.assertEqual(new["party"], ["莉莉絲"])
        self.assertEqual(new["legacy"]["left_behind"], [st["npcs"]["巴林"]["name"]])
        self.assertIn("沒有和主角一起踏上這一章", build_narrator_system(ch2, new))

    def test_inherit_whitelist(self):
        pkg = json.loads(json.dumps(self.finished_chapter_one(), ensure_ascii=False))   # 傳承包要能存成 JSON
        fresh = new_state(self.ch2)
        st = new_state(self.ch2, legacy=pkg)
        pid = st["player"]["id"]
        self.assertEqual(st["player"]["skills"]["劍術"], 66)
        self.assertEqual(st["player"]["skills"]["元素魔法"], fresh["player"]["skills"]["元素魔法"])
        self.assertEqual(st["inv"]["寒冰卷軸"], 1)
        self.assertEqual(st["rel"]["莉莉絲"][pid]["信任"], 77)
        self.assertEqual(st["rel"]["巴林"][pid]["信任"], fresh["rel"]["巴林"][pid]["信任"])
        self.assertTrue(st["flags"]["巨龍已討伐"])
        self.assertNotIn("領悟寒冰奧義", st["flags"])
        ctx = build_ctx(self.ch2, st)
        self.assertEqual(ctx["legacy"]["ending"], "屠龍英雄")
        self.assertTrue(evaluate("legacy.flags.領悟寒冰奧義", ctx))     # 沒繼承的旗標仍可從 legacy.flags 讀
        self.assertFalse(evaluate("legacy.flags.沒有這個", ctx))
        self.assertTrue(evaluate("legacy.ending == '屠龍英雄'", ctx))

    def test_other_protagonist_keeps_only_shared_parts(self):
        pkg = self.finished_chapter_one()
        st = new_state(self.ch2, protagonist="莉莉絲", legacy=pkg)
        self.assertNotIn("寒冰卷軸", st["inv"])
        self.assertTrue(st["flags"]["巨龍已討伐"])

    def test_summary_prompt_export_and_next_chapter(self):
        """前情提要進說書人系統 Prompt（整局不變）；傳承包可匯出；結局後找得到接續的下一章。"""
        from unittest import mock
        import app as webapp
        from game_prompts import build_narrator_system
        st1 = new_state(self.ch1)
        st1["chronicle"] = [{"turn": 3, "when": "", "text": "亞瑟替莉莉絲擋下了龍息"}]
        st1["ending"] = {"id": "屠龍英雄", "name": "屠龍英雄"}
        pkg = export.legacy_package(self.ch1, st1)
        st = new_state(self.ch2, legacy=pkg)
        system = build_narrator_system(self.ch2, st)
        self.assertIn(f"【前情提要（上一章「{self.ch1.name}」）】", system)
        self.assertIn("亞瑟替莉莉絲擋下了龍息", system)
        self.assertNotIn("前情提要", build_narrator_system(self.ch2, new_state(self.ch2)))
        folder = _paths.temp_dir(self)
        src = export.write_legacy(pkg, folder / "legacy")
        out = export.export_legacy(src, folder / "exports")
        self.assertEqual(export.read_legacy(out), pkg)
        with mock.patch.object(webapp, "DATA", self.data):
            nxt = webapp.next_chapters(self.ch1, "亞瑟")
        self.assertEqual(nxt, [{"id": f"{WORLD}.屠龍遠征", "name": "屠龍遠征", "protagonist": "亞瑟"},   # 範例世界的第二章
                               {"id": f"{WORLD}.第二章", "name": "第二章", "protagonist": "亞瑟"}])

    def test_wrong_chapter(self):
        pkg = self.finished_chapter_one()
        with self.assertRaises(ValueError):
            new_state(self.ch1, legacy=pkg)   # 第一章沒有 continues
        with self.assertRaises(ValueError):
            new_state(self.ch2, legacy={**pkg, "world": "別的世界"})


class GameFlowTests(unittest.TestCase):
    """第 3 批：意圖解析的對象修正、說書人訊息的新段落、結局自動保存傳承。"""

    def setUp(self):
        self.scen = load_scenario(_paths.DATA, SID)
        self.state = new_state(self.scen)

    def test_normalize_intent(self):
        options = {"喝酒請客": ["npc:莉莉絲"], "觀察": ["self", "here", "npc:莉莉絲"], "其他": ["self"]}
        n = lambda raw: normalize_intent(raw, options, self.state, "其他")[:2]   # noqa: E731
        self.assertEqual(n({"action": "喝酒請客", "target": "npc:莉莉絲"}), ("喝酒請客", "npc:莉莉絲"))
        self.assertEqual(n({"action": "喝酒請客", "target": "莉莉絲"}), ("喝酒請客", "npc:莉莉絲"))   # 只寫 ID
        self.assertEqual(n({"action": "喝酒請客", "target": "none"}), ("喝酒請客", "npc:莉莉絲"))     # 唯一在場者
        self.assertEqual(n({"action": "觀察", "target": "?"}), ("觀察", "self"))
        self.assertEqual(n({"action": "飛", "target": "self"}), ("其他", "self"))
        # 0.11.1：不以人物為對象的行動選了人物（「去找村長」判成前往 npc:艾德蒙）：改為其他、保留那個人
        go = {"前往": ["exit:神殿"], "其他": ["self", "npc:艾德蒙"]}
        self.assertEqual(normalize_intent({"action": "前往", "target": "npc:艾德蒙"}, go, self.state, "其他")[:2],
                         ("其他", "npc:艾德蒙"))
        self.assertEqual(normalize_intent({"action": "前往", "target": "npc:霍格"}, go, self.state, "其他")[:2],
                         ("前往", "exit:神殿"))                                      # 不在其他的清單裡：照舊

    def test_guard_look_talk(self):
        """0.11.1：判成「觀察」人物、輸入卻是在說話（引號、問句、問／打聽），改判其他並保留那個人；有看的動詞時照舊。"""
        from game_prompts import guard_look
        options = {"觀察": ["self", "npc:艾德蒙", "item:金幣"], "其他": ["self", "npc:艾德蒙", "item:金幣"]}
        g = lambda text, target="npc:艾德蒙": guard_look(self.scen, "觀察", target, text, options, "其他")[:2]   # noqa: E731
        self.assertEqual(g("「村長，關於伊格尼斯，你知道些什麼弱點嗎？」"), ("其他", "npc:艾德蒙"))
        self.assertEqual(g("問村長需要什麼"), ("其他", "npc:艾德蒙"))
        self.assertEqual(g("仔細看看村長"), ("觀察", "npc:艾德蒙"))
        self.assertEqual(g("跟村長打招呼，看看他的表情"), ("觀察", "npc:艾德蒙"))   # 有看的動詞
        self.assertEqual(g("問問這金幣哪來的", "item:金幣"), ("觀察", "item:金幣"))  # 對象不是人物
        self.assertEqual(guard_look(self.scen, "其他", "npc:艾德蒙", "問村長", options, "其他")[:2], ("其他", "npc:艾德蒙"))

    def test_intent_request_rules_and_identity(self):
        """0.11.1：意圖解析看得到在場人物的身分（玩家說「鐵匠」「村長」），規則寫明問話、找人、替自己點東西怎麼判。"""
        self.state["location"] = "黑鐵鍛造坊"
        for c, npc in self.state["npcs"].items():
            npc["location"] = "黑鐵鍛造坊" if c == "巴林" else npc["location"]
        msgs, _, _ = build_intent_request(self.scen, self.state, "幫鐵匠搬運礦石", "")
        self.assertRegex(msgs[1]["content"], r"在場人物：[^\n]*巴林（[^）]*矮人")
        self.assertIn("開口問話不算觀察", msgs[0]["content"])
        self.assertIn("「去找某人」", msgs[0]["content"])
        self.assertIn("替自己點東西", msgs[0]["content"])

    def test_route_step(self):
        """0.11.0：要去不相鄰的地點時先走第一站（神殿只通廣場：去鍛造坊、回酒館都先到廣場）；沒提到地點、有歧義時不動。"""
        from game_prompts import route_step
        self.state["location"] = "神殿"
        options = {"前往": ["exit:村莊廣場"], "其他": ["self"]}
        self.assertEqual(route_step(self.scen, self.state, "前往黑鐵鍛造坊", options), ("前往", "exit:村莊廣場", "黑鐵鍛造坊"))
        self.assertEqual(route_step(self.scen, self.state, "回酒館休息", options), ("前往", "exit:村莊廣場", "橡木酒館"))
        self.assertIsNone(route_step(self.scen, self.state, "跟祭司聊聊黑鐵鍛造坊的事", options))   # 不是要移動
        self.assertIsNone(route_step(self.scen, self.state, "去找村長", options))                  # 沒提到地點
        self.assertIsNone(route_step(self.scen, self.state, "去酒館或鍛造坊", options))            # 兩個地點
        self.assertIsNone(route_step(self.scen, self.state, "前往黑鐵鍛造坊", {"其他": ["self"]}))  # 現在不能移動

    def test_guard_go_needs_destination(self):
        """0.5.1：模型判成「前往」時，輸入要提到目的地，否則改判「其他」（對話中的「前往屠龍」不是移動）。"""
        options = {"前往": ["exit:黑鐵鍛造坊"], "其他": ["self", "npc:莉莉絲"]}
        g = lambda text: guard_go(self.scen, self.state, "前往", "exit:黑鐵鍛造坊", text, options, "其他")[:2]   # noqa: E731
        self.assertEqual(g("去黑鐵鍛造坊看看"), ("前往", "exit:黑鐵鍛造坊"))
        self.assertEqual(g("去鍛造坊找矮人"), ("前往", "exit:黑鐵鍛造坊"))          # 部分名稱也算
        self.assertEqual(g("告知前往屠龍，需要強大的武器"), ("其他", "self"))
        self.state["focus"] = ["莉莉絲"]
        self.assertEqual(g("告訴她我們要前往屠龍"), ("其他", "npc:莉莉絲"))         # 沿用交談對象
        other = guard_go(self.scen, self.state, "喝酒請客", "npc:莉莉絲", "前往", options, "其他")[:2]
        self.assertEqual(other, ("喝酒請客", "npc:莉莉絲"))                          # 其他行動不受影響
        self.state["focus"] = []
        self.assertEqual(g("我們離開這裡吧"), ("前往", "exit:黑鐵鍛造坊"))          # 只有一條路：離開就是移動
        two = {**options, "前往": ["exit:黑鐵鍛造坊", "exit:神殿"]}
        self.assertEqual(guard_go(self.scen, self.state, "前往", "exit:黑鐵鍛造坊", "我們離開這裡吧", two, "其他")[:2],
                         ("其他", "self"))                                           # 兩條路：不知道去哪
        self.scen.locations["黑鐵鍛造坊"]["aliases"] = ["Forge", "打鐵鋪"]
        self.assertEqual(g("去打鐵鋪"), ("前往", "exit:黑鐵鍛造坊"))                   # 別名
        self.assertEqual(g("Go to the forge"), ("前往", "exit:黑鐵鍛造坊"))          # 英文整個字、不分大小寫
        self.assertEqual(g("forged papers"), ("其他", "self"))                       # 英文不比對字的一部分
        self.assertEqual(g("去鐵匠那裡"), ("前往", "exit:黑鐵鍛造坊"))               # 以移動開頭、有一個字相同（星見學園：「去學校」）
        self.assertEqual(g("我們先到鐵匠那裡"), ("前往", "exit:黑鐵鍛造坊"))
        self.assertEqual(g("告訴她鐵匠的事"), ("其他", "self"))                       # 不是移動開頭
        self.assertEqual(g("回家做便當"), ("其他", "self"))                           # 移動開頭但沒有相同的字

    def test_intent_request_lists_refs(self):
        msgs, schema, options = build_intent_request(self.scen, self.state, "看看四周", "")
        self.assertIn("npc:莉莉絲", schema["properties"]["target"]["enum"])
        self.assertIn("object:補給箱", msgs[0]["content"])

    def test_turn_message_sections(self):
        res = resolve(self.scen, self.state, "喝酒請客", "npc:莉莉絲", rng())
        msg = build_turn_message(self.scen, self.state, "x", res)
        self.assertIn("【主角正在交談的對象】莉莉絲", msg)
        self.assertIn("【這裡看得到的東西】", msg)
        self.assertIn("補給箱", msg)
        res = resolve(self.scen, self.state, "其他", "self", rng())
        self.assertIn("系統未做判定", build_turn_message(self.scen, self.state, "x", res))

    def test_ending_saves_legacy(self):
        data = _paths.copy_data(self)
        edit(data, SCN, lambda m: {**m, "endings": [{"name": "提早收場", "when": "turn >= 1"}]})
        (data / "worlds" / WORLD / "scn_第二章.json").write_text(json.dumps({
            "name": "第二章", "opening": "一年後。", "start": {"location": "黑鐵鍛造坊"},
            "playable": ["亞瑟"], "continues": ["集結啟程"], "inherit": {"items": True}}, ensure_ascii=False),
            encoding="utf-8")
        scen = load_scenario(data, SID)
        game = Game(scen, None, appinfo.default_config())
        game.legacy_dir = data / "legacy"
        rec = game.play("x", lambda t: None, forced={"action": "撿起", "target": "object:補給箱"})
        self.assertEqual(rec["result"]["ending"]["name"], "提早收場")
        self.assertTrue((game.legacy_dir / rec["legacy"]).is_file())
        ch2 = load_scenario(data, f"{WORLD}.第二章")
        found = export.find_legacy(game.legacy_dir, ch2)
        self.assertEqual([f["ending"] for f in found], ["提早收場"])
        self.assertEqual(export.find_legacy(game.legacy_dir, scen), [])   # 第一章沒有 continues
        g2 = Game(ch2, None, appinfo.default_config(), legacy=export.read_legacy(found[0]["path"]))
        self.assertEqual(g2.state["inv"].get("治療藥水"), game.state["inv"]["治療藥水"])
        # 撤回結局回合：傳承包一起刪除；再達成一次只會有一份
        game.undo()
        self.assertEqual(export.find_legacy(game.legacy_dir, ch2), [])
        game.play("x", lambda t: None, forced={"action": "撿起", "target": "object:補給箱"})
        game.undo()
        rec = game.play("x", lambda t: None, forced={"action": "撿起", "target": "object:補給箱"})
        self.assertEqual(len(export.find_legacy(game.legacy_dir, ch2)), 1)
        self.assertTrue((game.legacy_dir / rec["legacy"]).is_file())
        # 撤回後重做結局回合：傳承包重新寫出，仍然只有一份
        game.undo()
        self.assertEqual(export.find_legacy(game.legacy_dir, ch2), [])
        self.assertIs(game.redo(), rec)
        self.assertEqual(len(export.find_legacy(game.legacy_dir, ch2)), 1)
        self.assertIsNone(game.redo())


class SummonRuleTests(unittest.TestCase):
    """安排出場（人物卡的 summon）：沒寫不限制；false 不能；when 條件（npc 是要安排的人）不成立時說明原因。"""

    def setUp(self):
        self.scen = load_scenario(_paths.DATA, SID)
        self.state = new_state(self.scen)
        self.npc = next(c for c in self.state["npcs"] if c not in present_npcs(self.state))

    def test_rules(self):
        from game_rules import summon, summon_block
        card = self.scen.characters[self.npc]
        self.assertIsNone(summon_block(self.scen, self.state, self.npc))
        card["summon"] = False
        with self.assertRaisesRegex(InvalidAction, "不能安排"):
            summon(self.scen, self.state, self.npc)
        other = next(c for c in self.state["npcs"] if c not in present_npcs(self.state) and c != self.npc)
        self.assertIsNone(summon_block(self.scen, self.state, other))   # 只限制這個人物
        card["summon"] = {"when": "npc.信任 >= 999", "deny_text": "{npc.name}不理你"}
        self.assertEqual(summon_block(self.scen, self.state, self.npc), f"{self.state['npcs'][self.npc]['name']}不理你")
        card["summon"] = {"when": "npc.信任 >= -999"}
        summon(self.scen, self.state, self.npc)
        self.assertEqual([q["npc"] for q in self.state["summons"]], [self.npc])
        card["summon"] = {"when": "npc.沒有這個欄位 > 1"}
        self.assertIn("有錯誤", summon_block(self.scen, self.state, self.npc))   # 執行錯誤不讓畫面壞掉

    def test_validation(self):
        from game_scenario import _check_card
        for bad in ({"enabled": False}, {"deny_text": "x"}, "no", {"when": "1 +"}):
            e = []
            _check_card(self.scen, self.npc, {**self.scen.characters[self.npc], "summon": bad}, e)
            self.assertTrue(any("summon" in m for m in e), bad)
        for ok in (True, False, {"when": "npc.信任 >= 1", "deny_text": "{npc.name}不來"}):
            e = []
            _check_card(self.scen, self.npc, {**self.scen.characters[self.npc], "summon": ok}, e)
            self.assertEqual(e, [], ok)


class ChronicleTests(unittest.TestCase):
    """分級變化：都告訴說書人；狀態預設不寫進大事記（免得戰鬥時洗版），其他預設要寫；欄位的 chronicle 可以改。"""

    def test_tier_changes(self):
        from game_rules import _tier_facts
        scen = load_scenario(_paths.DATA, SID)
        hp = {"owner": "status", "stat": "生命", "before": 90, "after": 50, "who": "亞瑟", "label": "生命"}
        trust = {"owner": "relation", "stat": "信任", "before": 0, "after": 30, "who": "莉莉絲", "whom": "亞瑟",
                 "label": "信任"}
        got = _tier_facts(scen, [hp, trust])
        self.assertEqual([keep for _, keep in got], [False, True])
        self.assertIn("重傷", got[0][0])
        scen.status_defs["生命"]["chronicle"] = True
        self.assertTrue(_tier_facts(scen, [hp])[0][1])


class PartyTests(unittest.TestCase):
    """同行：邀請（世界加了信任門檻、敵對陣營不行）、跟著主角移動、不照行程、分道揚鑣後留在原地。"""

    def setUp(self):
        self.data = _paths.copy_data(self)
        edit(self.data, "events.json", lambda evs: evs + [
            {"name": "同到鍛造坊", "check_on": "enter", "at": ["黑鐵鍛造坊"], "when": "'莉莉絲' in party",
             "fact": "莉莉絲好奇地打量熔爐"}])
        self.scen = load_scenario(self.data, SID)
        self.state = new_state(self.scen)
        self.pid = self.state["player"]["id"]

    def opts(self, aid):
        return target_options(self.scen, self.state, self.scen.action(aid))

    def test_invite_follow_dismiss(self):
        st = self.state
        self.assertEqual(self.opts("邀請同行"), [])                      # 莉莉絲的信任只有 10（門檻 20）
        self.assertEqual(self.opts("分道揚鑣"), [])
        st["rel"]["莉莉絲"][self.pid]["信任"] = 30
        self.assertEqual(self.opts("邀請同行"), ["npc:莉莉絲"])
        res = resolve(self.scen, st, "邀請同行", "npc:莉莉絲", rng())
        self.assertEqual(st["party"], ["莉莉絲"])
        self.assertIn("莉莉絲答應與亞瑟同行", res["facts"])
        self.assertTrue(any("同行" in c["text"] for c in st["chronicle"]))
        self.assertEqual(self.opts("邀請同行"), [])
        self.assertEqual(self.opts("分道揚鑣"), ["npc:莉莉絲"])
        self.assertIn("【同行】莉莉絲", build_turn_message(self.scen, st, "x", res))
        res = resolve(self.scen, st, "前往", "exit:黑鐵鍛造坊", rng())     # 跟著走，並觸發進入地點的事件
        self.assertEqual(st["npcs"]["莉莉絲"]["location"], "黑鐵鍛造坊")
        self.assertIn("同到鍛造坊", res["events"])
        for _ in range(3):                                                # 正午、黃昏照行程該去精靈遺跡：同行時不理
            resolve(self.scen, st, "等待", "here", rng())
            self.assertIn("莉莉絲", present_npcs(st))
        res = resolve(self.scen, st, "分道揚鑣", "npc:莉莉絲", rng())
        self.assertEqual(st["party"], [])
        self.assertTrue(any(f.startswith("莉莉絲與亞瑟分道揚鑣") for f in res["facts"]))
        resolve(self.scen, st, "等待", "here", rng())                    # 主角還在：她留在原地
        self.assertEqual(st["npcs"]["莉莉絲"]["location"], "黑鐵鍛造坊")
        resolve(self.scen, st, "前往", "exit:橡木酒館", rng())           # 主角離開：她回到行程
        self.assertNotIn("override", st["npcs"]["莉莉絲"])
        self.assertNotEqual(st["npcs"]["莉莉絲"]["location"], "黑鐵鍛造坊")

    def test_enemy_cannot_join(self):
        st = self.state
        st["location"] = "燼滅龍巢"
        st["rel"]["伊格尼斯"][self.pid]["信任"] = 50
        self.assertEqual(self.opts("邀請同行"), [])                      # 龍族對王國：敵對

    def test_start_party(self):
        edit(self.data, SCN, lambda m: {**m, "start": {**m["start"], "party": ["巴林", "亞瑟"]}})
        scen = load_scenario(self.data, SID)
        st = new_state(scen)
        self.assertEqual(st["party"], ["巴林"])                          # 主角本人略過
        self.assertIn("巴林", present_npcs(st))
        st2 = new_state(scen, protagonist="莉莉絲")
        self.assertEqual(st2["party"], ["巴林", "亞瑟"])                 # 亞瑟這時是 NPC


class FactionTests(unittest.TestCase):
    def setUp(self):
        self.data = _paths.copy_data(self)
        edit(self.data, "actions.json", lambda acts: acts + [
            {"name": "招降", "target": "npc", "effects": {"npc.factions": "+王國"}},
            {"name": "叛離王國", "target": "self", "effects": {"player.factions": "-王國"}}])
        self.scen = load_scenario(self.data, SID)
        self.state = new_state(self.scen)

    def stance(self, a, b):
        return relations.stance(self.scen, self.state, a, b)

    def test_stance(self):
        self.assertEqual(self.stance("莉莉絲", "亞瑟"), "盟友")         # 精靈 → 王國：精靈沒寫，看王國對精靈
        self.assertEqual(self.stance("伊格尼斯", "亞瑟"), "敵對")
        self.assertEqual(self.stance("巴林", "莉莉絲"), "中立")         # 矮人與精靈都沒寫對方
        self.state["npcs"]["巴林"]["factions"] = ["矮人", "龍"]
        self.assertEqual(relations.stance_detail(self.scen, self.state, "巴林", "亞瑟"), ("盟友", True))   # 主要陣營（矮人）優先
        self.state["npcs"]["巴林"]["factions"] = ["龍", "矮人"]
        self.assertEqual(relations.stance_detail(self.scen, self.state, "巴林", "亞瑟"), ("敵對", True))
        self.assertEqual(relations.stance_detail(self.scen, self.state, "伊格尼斯", "亞瑟"), ("敵對", False))
        self.state["npcs"]["巴林"]["factions"] = []
        self.assertEqual(self.stance("巴林", "亞瑟"), "中立")
        ctx = build_ctx(self.scen, self.state, "莉莉絲")
        self.assertTrue(evaluate("'王國' in player.factions and npc.stance == '盟友'", ctx))
        self.assertEqual(evaluate("npcs.伊格尼斯.stance", ctx), "敵對")

    def test_join_faction(self):
        self.assertEqual(relations.join_faction(self.scen, ["矮人", "王國"], "精靈"), ["矮人", "王國", "精靈"])
        self.assertEqual(relations.join_faction(self.scen, ["王國"], "王國"), ["王國"])
        self.state["npcs"]["莉莉絲"]["factions"] = ["精靈"]
        edit_res = resolve(self.scen, self.state, "招降", "npc:莉莉絲", rng())
        self.assertEqual(self.state["npcs"]["莉莉絲"]["factions"], ["精靈", "王國"])
        self.assertIn("莉莉絲加入了「王國」", edit_res["facts"])

    def test_join_and_leave(self):
        st = self.state
        res = resolve(self.scen, st, "招降", "npc:莉莉絲", rng())
        self.assertEqual(st["npcs"]["莉莉絲"]["factions"], ["精靈", "王國"])   # 主要陣營不變
        self.assertIn("莉莉絲加入了「王國」", res["facts"])
        res = resolve(self.scen, st, "叛離王國", "self", rng())
        self.assertEqual(st["player"]["factions"], [])
        self.assertIn("亞瑟退出了「王國」", res["facts"])
        self.assertTrue(any("退出了「王國」" in c["text"] for c in st["chronicle"]))
        self.assertEqual(self.stance("伊格尼斯", "亞瑟"), "中立")

    def test_prompts(self):
        system = build_narrator_system(self.scen, self.state)
        self.assertIn("【陣營】", system)
        self.assertIn("- 精靈：守護森林", system)
        self.assertIn("王國與精靈：盟友", system)
        self.assertIn("王國與龍：敵對", system)
        self.assertNotIn("精靈與矮人", system)                          # 中立不列
        res = resolve(self.scen, self.state, "觀察", "self", rng())
        msg = build_turn_message(self.scen, self.state, "x", res)
        self.assertIn("【主角陣營】王國", msg)
        self.assertIn("陣營：精靈；對亞瑟：盟友", msg)


class SampleWorldTests(unittest.TestCase):
    """範例世界示範的 0.6.0 機制：季節與天氣、狀態計時與門檻掛鉤、防刷、組合互動、兩章接續（同伴傳承）。"""

    def setUp(self):
        self.ch1 = load_scenario(_paths.DATA, SID)
        self.ch2 = load_scenario(_paths.DATA, _paths.SID2)

    def test_chapter_boundaries(self):
        """第一章：森林可以去（精靈遺跡），但不能直接走向灰燼荒原與龍巢；生命歸零是失敗結局。
        第二章：第一章可能同行的艾德蒙、瑟琳娜也出場（同行時會跟來）。"""
        from game_geo import open_exits
        from game_rules import _check_endings
        from game_scenario import scenario_warnings
        st = new_state(self.ch1)
        st["location"] = "迷霧森林"
        exits = open_exits(self.ch1, st, build_ctx(self.ch1, st))
        self.assertIn("精靈遺跡", exits)
        self.assertNotIn("灰燼荒原", exits)
        st["player"]["status"]["生命"] = 0
        self.assertEqual(_check_endings(self.ch1, st, rng())["name"], "壯志未酬")
        self.assertIn("艾德蒙", self.ch2.characters)
        self.assertIn("瑟琳娜", self.ch2.characters)
        self.assertEqual(scenario_warnings(self.ch1) + scenario_warnings(self.ch2), [])

    # --- WeatherTests ---
    def test_weather(self):
        st = new_state(self.ch1, rng=rng())
        self.assertEqual(season_info(self.ch1, st)["name"], "秋")
        self.assertIn(current_weather(self.ch1, st), {"晴", "多雲", "霧", "細雨"})
        env = environment_text(self.ch1, st)
        self.assertIn("秋", env)
        self.assertIn("室內", env)
        st["time"]["slot"] = 3
        self.assertIn("壁爐只剩一層暗紅的餘燼", environment_text(self.ch1, st))
        st2 = new_state(self.ch2, rng=rng())
        st2["location"] = "燼滅龍巢"
        self.assertEqual(current_weather(self.ch2, st2), "灼熱")          # 地點固定天氣
        st2["location"] = "灰燼荒原"
        ids = lambda: {a["id"] for a, _ in available_actions(self.ch2, st2)}   # noqa: E731
        self.assertNotIn("躲避風暴", ids())
        set_weather(st2, "", "灰燼風暴", None)
        self.assertIn("躲避風暴", ids())                                  # 天氣反應行動

    # --- StatusTimerTests ---
    def test_burn_timer_and_hook(self):
        st = new_state(self.ch2, rng=rng())
        apply_effects(self.ch2, st, build_ctx(self.ch2, st), {"player.status.異常狀態": "龍炎灼傷"}, rng(), [], "測試")
        self.assertIn("異常狀態", st["timers"]["亞瑟"])
        life = st["player"]["status"]["生命"] = 50
        r = resolve(self.ch2, st, "營火歇息", "here", rng())          # 跨一個時段：灼傷 -5、歇息 +25
        self.assertEqual(st["player"]["status"]["生命"], life + 25 - 5)
        self.assertEqual(st["player"]["status"]["異常狀態"], "龍炎灼傷")
        r = resolve(self.ch2, st, "營火歇息", "here", rng())          # 第二個時段結束：灼傷到期
        self.assertEqual(st["player"]["status"]["異常狀態"], "正常")
        self.assertNotIn("異常狀態", st["timers"].get("亞瑟", {}))
        st["player"]["status"]["魔力"] = 5
        life = st["player"]["status"]["生命"]
        r = resolve(self.ch2, st, "自主修練", "skill:劍術", rng())      # 魔力歸零：反噬生命 -10
        self.assertEqual(st["player"]["status"]["魔力"], 0)
        self.assertEqual(st["player"]["status"]["生命"], life - 10)
        self.assertTrue(r)

    # --- AntiFarmTests ---
    def test_drinks_lose_effect_same_day(self):
        st = new_state(self.ch1, rng=rng())
        st["inv"]["金幣"] = 100
        st["party"] = ["莉莉絲"]                                     # 同行：不會依行程離開酒館
        gains = []
        for _ in range(4):
            before = st["rel"]["莉莉絲"]["亞瑟"]["信任"]
            resolve(self.ch1, st, "喝酒請客", "npc:莉莉絲", rng())
            gains.append(st["rel"]["莉莉絲"]["亞瑟"]["信任"] - before)
        self.assertEqual(st["inv"]["金幣"], 80)
        self.assertEqual(st["flags"]["今日請客"], 4)
        self.assertLessEqual(max(gains[2:]), 2)                       # 第三杯起幾乎沒效
        st["inv"]["金幣"] = 0
        self.assertNotIn("喝酒請客", {a["id"] for a, _ in available_actions(self.ch1, st)})
        st["inv"]["金幣"] = 100
        st["time"].update(slot=3, tick=0)
        resolve(self.ch1, st, "酒館歇息", "here", rng())          # 深夜睡到隔天：「新的一天」事件把計次歸零
        self.assertEqual(st["flags"]["今日請客"], 0)
        resolve(self.ch1, st, "喝酒請客", "npc:莉莉絲", rng())
        self.assertEqual(st["flags"]["今日請客"], 1)

    # --- ComboTests ---
    def test_holy_water_combo(self):
        st = new_state(self.ch2, rng=rng())
        st["location"] = "燼滅龍巢"
        st["party"].clear()                                             # 同行者會自動出招，影響紅龍的生命
        resolve(self.ch2, st, "挑戰遠古紅龍", "npc:伊格尼斯", rng())
        act = find_action(self.ch2, st, "潑灑聖水")
        self.assertEqual(target_options(self.ch2, st, act), [])        # 沒有聖水：不能用
        st["inv"]["聖水"] = 2
        self.assertEqual(with_item_options(st, act), ["聖水"])
        life = st["npcs"]["伊格尼斯"]["status"]["生命"]
        r = resolve(self.ch2, st, "潑灑聖水", "npc:伊格尼斯", rng())
        self.assertEqual((r["item"], st["inv"]["聖水"]), ("聖水", 1))
        self.assertEqual(st["npcs"]["伊格尼斯"]["status"]["生命"], life - 20)

    # --- ChapterTests ---
    def test_two_chapters_carry_party(self):
        st = new_state(self.ch1, rng=rng())
        st["rel"]["莉莉絲"]["亞瑟"]["信任"] = 30
        resolve(self.ch1, st, "邀請同行", "npc:莉莉絲", rng())
        for to in ("村莊廣場", "北門哨站"):
            resolve(self.ch1, st, "前往", "exit:" + to, rng())
        r = resolve(self.ch1, st, "出發遠征", "here", rng())
        self.assertEqual(r["ending"]["name"], "結伴上路")
        pkg = json.loads(json.dumps(export.legacy_package(self.ch1, st), ensure_ascii=False))
        self.assertEqual(new_state(self.ch2)["party"], ["莉莉絲", "希爾薇"])   # 沒有傳承：開局即同行
        st2 = new_state(self.ch2, legacy=pkg)
        self.assertEqual(st2["party"], ["莉莉絲"])                      # 傳承：上一章的同伴取代 start.party
        self.assertEqual(st2["inv"]["金幣"], st["inv"]["金幣"])
        self.assertIn("莉莉絲", present_npcs(st2))
        pkg["protagonist"] = "莉莉絲"
        self.assertEqual(new_state(self.ch2, legacy=pkg)["party"], ["莉莉絲", "希爾薇"])   # 主角不同：不帶入


if __name__ == "__main__":
    unittest.main()


class AutoRouteTests(unittest.TestCase):
    """自動尋路（0.12.0）：耗時最短的路線、一回合走完、途中進入事件打斷就停在那一站、when 擋住時繞路。"""

    def setUp(self):
        self.data = _paths.copy_data(self)

    def load(self):
        self.scen = load_scenario(self.data, SID)
        self.state = new_state(self.scen)
        self.state["location"] = "神殿"
        return self.scen, self.state

    def test_route_walks_all_the_way(self):
        import game_geo as geo
        scen, st = self.load()
        path = geo.route(scen, st, build_ctx(scen, st), "神殿", "黑鐵鍛造坊")
        self.assertEqual(path[0], "神殿")
        self.assertEqual(path[-1], "黑鐵鍛造坊")
        t0 = total_ticks(scen, st)
        res = resolve(scen, st, "前往", f"exit:{path[1]}", rng(), goal="黑鐵鍛造坊")
        self.assertEqual(st["location"], "黑鐵鍛造坊")
        self.assertTrue(any("繼續趕路" in f for f in res["facts"]))
        self.assertGreater(total_ticks(scen, st), t0)
        far = [lid for lid, p, c in geo.reachable(scen, new_state(scen), build_ctx(scen, new_state(scen)))]
        self.assertTrue(far)

    def test_enter_event_interrupts(self):
        edit(self.data, "events.json", lambda evs: evs + [
            {"name": "廣場騷動", "check_on": "enter", "at": ["村莊廣場"], "when": "True", "fact": "廣場上有人在吵架"},
            {"name": "安靜的廣場", "check_on": "enter", "at": ["村莊廣場"], "when": "True", "fact": "鴿子飛起", "interrupt": False}])
        scen, st = self.load()
        res = resolve(scen, st, "前往", "exit:村莊廣場", rng(), goal="黑鐵鍛造坊")
        self.assertEqual(st["location"], "村莊廣場")
        self.assertIn("廣場騷動", res["events"])
        self.assertEqual(res["events"].count("廣場騷動"), 1)   # 停下的那一站不重複觸發
        self.assertTrue(any("停了下來" in f for f in res["facts"]))

    def test_quiet_event_does_not_interrupt(self):
        edit(self.data, "events.json", lambda evs: evs + [
            {"name": "安靜的廣場", "check_on": "enter", "at": ["村莊廣場"], "when": "True", "fact": "鴿子飛起", "interrupt": False}])
        scen, st = self.load()
        res = resolve(scen, st, "前往", "exit:村莊廣場", rng(), goal="黑鐵鍛造坊")
        self.assertEqual(st["location"], "黑鐵鍛造坊")
        self.assertIn("安靜的廣場", res["events"])

    def test_unreachable_goal_stays_one_hop(self):
        scen, st = self.load()
        res = resolve(scen, st, "前往", "exit:村莊廣場", rng(), goal="不存在的地方")
        self.assertEqual(st["location"], "村莊廣場")
        self.assertFalse(any("繼續趕路" in f for f in res["facts"]))

    def test_game_play_with_goal_and_undo(self):
        g = Game(load_scenario(self.data, SID), None, appinfo.default_config())
        g.state["location"] = "神殿"
        rec = g.play("", lambda t: None, forced={"action": "前往", "target": "exit:村莊廣場", "goal": "黑鐵鍛造坊"})
        self.assertEqual(g.state["location"], "黑鐵鍛造坊")
        self.assertEqual(rec["intent"]["goal"], "黑鐵鍛造坊")
        self.assertFalse(any("還沒到" in f for f in rec["result"]["facts"]))
        g.undo()
        self.assertNotEqual(g.state["location"], "黑鐵鍛造坊")   # 回到這一回合之前


class FeedbackTests(unittest.TestCase):
    """0.13.1 試玩回饋：碰過面、行動耗時、運算式上限的數值條、關係圖只畫認識的人。"""

    def setUp(self):
        self.scen = load_scenario(_paths.DATA, SID)
        self.state = new_state(self.scen)

    def test_met(self):
        here = present_npcs(self.state)
        self.assertEqual(self.state["met"], here)                     # 開局在場的人算碰過面
        loc = next(n["location"] for c, n in self.state["npcs"].items() if c not in here and n.get("alive", True))
        self.state["location"] = loc
        go = next(a for a in available_actions(self.scen, self.state) if a[0].get("builtin") == "look")
        resolve(self.scen, self.state, go[0]["id"], "here", rng())
        self.assertTrue(set(present_npcs(self.state)) <= set(self.state["met"]))
        self.assertTrue(set(here) <= set(self.state["met"]))          # 離開了也還記得

    def test_cost_label(self):
        from game_rules import cost_label, ticks_label
        look = next(a for a in self.scen.actions if a.get("builtin") == "look")
        self.assertTrue(cost_label(self.scen, self.state, look))
        go = next(a for a in self.scen.actions if a.get("builtin") == "go")
        self.assertEqual(cost_label(self.scen, self.state, go), "")
        per = self.scen.calendar.ticks
        if per:
            self.assertEqual(ticks_label(self.scen, 1), f"1{self.scen.calendar.tick_unit}")
            self.assertEqual(ticks_label(self.scen, per), "1時段")
        self.assertEqual(ticks_label(self.scen, 0), "")

    def test_expr_max(self):
        import app
        sid = next(k for k, sd in self.scen.status_defs.items() if isinstance(sd.get("max"), int))
        self.scen.status_defs[sid]["max"] = "50 + 50"
        pid = self.state["player"]["id"]
        row = next(r for r in app.stat_list(self.scen, "status", self.state["player"]["status"], who=(self.state, pid))
                   if r["id"] == sid)
        self.assertEqual(row["max"], 100)
        row = next(r for r in app.stat_list(self.scen, "status", self.state["player"]["status"]) if r["id"] == sid)
        self.assertIsNone(row["max"])                                  # 沒給人物時照舊不畫

    def test_relgraph_known_only(self):
        import app
        g = Game(self.scen, None, {})
        a = app.App.__new__(app.App)
        a.game = g
        ids = {n["id"] for n in a.relations_graph()["nodes"]}
        pid = g.state["player"]["id"]
        stored = g.state.get("rel", {})
        known = set(g.state["met"]) | set(stored.get(pid, {})) | {c for c, r in stored.items() if pid in r}
        self.assertEqual(ids - {pid}, {c for c in known if g.state["npcs"][c].get("alive", True)})

    def test_guard_focus(self):
        """0.14.0：正在和莉莉絲說話，模型把沒指名的話歸給巴林 → 改回莉莉絲；點名巴林時照模型。"""
        from game_prompts import guard_focus
        self.state["npcs"]["巴林"]["location"] = self.state["location"]
        self.state["focus"] = ["莉莉絲"]
        opts = {"其他": ["self", "npc:莉莉絲", "npc:巴林"]}
        g = lambda text, t="npc:巴林": guard_focus(self.scen, self.state, "其他", t, text, opts)[:2]   # noqa: E731
        self.assertEqual(g("你剛才說的是真的嗎？"), ("其他", "npc:莉莉絲"))
        self.assertEqual(g("轉頭問巴林：你怎麼看？"), ("其他", "npc:巴林"))
        self.assertEqual(g("你好", "self"), ("其他", "self"))                 # 不是人物對象：不管
        self.state["focus"] = []
        self.assertEqual(g("你剛才說的是真的嗎？"), ("其他", "npc:巴林"))      # 沒有焦點：照模型

    def test_suggest_options(self):
        """0.14.0：劇情建議不提觀察、等待、邀請同行這類操作，可以建議自由行動（其他）；劇情脈絡有任務的下一步。"""
        from game_suggest import build_suggest_request, plot_context, suggest_options
        options, lines, other = suggest_options(self.scen, self.state)
        builtins = {a.get("builtin") for a in self.scen.actions if a["id"] in options}
        self.assertIn(other, options)
        self.assertFalse(builtins & {"look", "wait", "invite", "dismiss", "take", "drop"})
        ctx = plot_context(self.scen, self.state)
        self.assertIn("下一步", ctx)
        msgs, schema, opts = build_suggest_request(self.scen, self.state, "", [])
        self.assertIn(other, schema["properties"]["options"]["items"]["properties"]["action"]["enum"])
        self.assertIn("【劇情脈絡】", msgs[1]["content"])

    def test_intent_mentions_focus(self):
        from game_prompts import build_intent_request
        self.state["focus"] = ["莉莉絲"]
        msgs, _, _ = build_intent_request(self.scen, self.state, "真的嗎？", "")
        self.assertIn("【正在交談的對象】莉莉絲", msgs[1]["content"])

    def test_guard_custom(self):
        """0.13.1：只是問招式名稱，模型卻判成自訂的「請教劍術」→ 改判其他、保留那個人；明說請教時照舊。"""
        from game_prompts import guard_custom
        act = next(a for a in self.scen.actions if a["name"] == "請教劍術")
        opts = {act["id"]: ["npc:莉莉絲"], "其他": ["self", "npc:莉莉絲"]}
        g = lambda text: guard_custom(self.scen, act["id"], "npc:莉莉絲", text, opts, "其他")[:2]   # noqa: E731
        self.assertEqual(g("問莉莉絲剛才那招叫什麼名字？"), ("其他", "npc:莉莉絲"))
        self.assertEqual(g("向莉莉絲請教劍法"), (act["id"], "npc:莉莉絲"))
        self.assertEqual(g("跟莉莉絲練劍術"), (act["id"], "npc:莉莉絲"))          # 名稱裡的「劍術」
        self.assertEqual(g("跟著莉莉絲揮劍"), (act["id"], "npc:莉莉絲"))          # 不是在說話：交給模型
