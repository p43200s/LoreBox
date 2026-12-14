"""故事引擎：運算式、擲骰、曆法、劇本載入與驗證、回合裁定、遊戲流程與存讀檔。不需要模型。"""
import json
import random
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # 用 -I 執行時也找得到 _paths
import _paths  # noqa: E402
import sys_appinfo as appinfo  # noqa: E402
import sys_saves as saves  # noqa: E402
from eng_llm import LLMError
from game_chrono import cn_number
from game_expr import ExprError, Flags, evaluate, parse_dice, render, sum_distribution
from game_game import CHANGED_PREFIX, Game
from game_rules import (InvalidAction, available_actions, check_text, classify, resolve, run_check, success_chance,
                        target_options)
from game_scenario import list_scenarios, load_scenario
from game_state import build_ctx, new_state, present_npcs

SID = _paths.SID


def config() -> dict:
    return appinfo.default_config()


class ExprTests(unittest.TestCase):
    def test_arithmetic_and_compare(self):
        self.assertEqual(evaluate("1 + 2 * 3", {}), 7)
        self.assertEqual(evaluate("7 // 2", {}), 3)
        self.assertTrue(evaluate("3 > 2 and not false", {}))
        self.assertEqual(evaluate("'a' if 1 < 2 else 'b'", {}), "a")

    def test_attribute_access(self):
        ctx = {"player": {"charm": 45}, "flags": Flags()}
        self.assertEqual(evaluate("player.charm // 20", ctx), 2)
        self.assertFalse(evaluate("flags.never_set", ctx))

    def test_functions(self):
        rng = random.Random(1)
        self.assertEqual(evaluate("rand(3, 3)", {}, rng), 3)
        self.assertEqual(evaluate("clamp(150, 0, 100)", {}), 100)
        for _ in range(50):
            self.assertTrue(2 <= evaluate("roll('2d6')", {}, rng) <= 12)

    def test_rejects_unsafe(self):
        for src in ("-'文字'", "'a' * 100000", "1 + 'a'", "[1] - 1", "-[1]", "not_a_name.x"):
            with self.subTest(src=src), self.assertRaises(ExprError):   # 執行錯誤一律是 ExprError
                evaluate(src, {})
        for src in ("__import__('os')", "player.__class__", "open('x')", "[x for x in y]"):
            with self.subTest(src=src), self.assertRaises(ExprError):
                evaluate(src, {"player": {}, "y": []})

    def test_dice_spec(self):
        self.assertEqual(parse_dice("2d6"), (2, 6))
        self.assertEqual(parse_dice(" 1D20 "), (1, 20))
        for bad in ("d6", "2d1", "0d6", "101d6", "2x6"):
            with self.subTest(bad=bad), self.assertRaises(ExprError):
                parse_dice(bad)

    def test_render(self):
        self.assertEqual(render("{player.name}到了", {"player": {"name": "亞瑟"}}), "亞瑟到了")


class DiceRuleTests(unittest.TestCase):
    def test_classify(self):
        self.assertEqual(classify(12, 12, 20, 12, 2, True), "crit")      # 大成功不看難度
        self.assertEqual(classify(12, 12, 20, 12, 2, False), "success")  # 沒有 crit 區塊算一般成功
        self.assertEqual(classify(2, 30, 5, 12, 2, True), "fumble")      # 大失敗不看加值
        self.assertEqual(classify(7, 9, 9, 12, 2, True), "success")
        self.assertEqual(classify(7, 8, 9, 12, 2, True), "failure")
        self.assertEqual(classify(12, 12, 20, None, None, True), "failure")


class AdvantageAndContestTests(unittest.TestCase):
    """0.8.0：優勢／劣勢（check.adv、標籤狀態的 adv、roll 的第二個參數）與對抗檢定（check.vs）。"""

    def scen_with(self, check: dict):
        data = _paths.copy_data(self)
        p = data / "worlds" / _paths.WORLD / "actions.json"
        acts = json.loads(p.read_text(encoding="utf-8-sig"))
        next(a for a in acts if a["name"] == "喝酒請客")["check"] = check
        p.write_text(json.dumps(acts, ensure_ascii=False), encoding="utf-8")
        scen = load_scenario(data, SID)
        return scen, new_state(scen), scen.action("喝酒請客")

    def simulate(self, scen, st, action, n=4000) -> float:
        ctx = build_ctx(scen, st, "莉莉絲")
        r = random.Random(5)
        wins = sum(run_check(scen, st, action, "npc:莉莉絲", ctx, r, "")["outcome"] in ("crit", "success")
                   for _ in range(n))
        return wins / n

    def test_distribution(self):
        means = {}
        for adv in (-1, 0, 1):
            d = sum_distribution(2, 6, adv)
            self.assertAlmostEqual(sum(d.values()), 1.0)
            means[adv] = sum(k * p for k, p in d.items())
        self.assertLess(means[-1], means[0])
        self.assertLess(means[0], means[1])
        self.assertAlmostEqual(sum_distribution(2, 6, 1)[12], 1 - (35 / 36) ** 2)   # 兩次至少一次 12
        r = random.Random(2)
        for _ in range(50):
            self.assertTrue(2 <= evaluate("roll('2d6', 1)", {}, r) <= 12)

    def test_advantage(self):
        scen, st, action = self.scen_with({"bonus": 0, "dc": 9, "adv": 1})
        c = run_check(scen, st, action, "npc:莉莉絲", build_ctx(scen, st, "莉莉絲"), random.Random(1), "")
        self.assertEqual(c["adv"], 1)
        self.assertEqual(len(c["dropped"]), 2)
        self.assertGreaterEqual(c["natural"], sum(c["dropped"]))   # 優勢留下較高的一組
        self.assertIn("優勢，捨棄", check_text(c))
        p = success_chance(scen, st, action, "npc:莉莉絲")
        self.assertGreater(p, 0.28 + 0.1)                              # 一般擲骰約 28%
        self.assertAlmostEqual(p, self.simulate(scen, st, action), delta=0.03)

    def test_status_disadvantage(self):
        scen, st, action = self.scen_with({"bonus": 0, "dc": 7, "adv": 1})
        sd = next(sd for sd in scen.status_defs.values() if sd.get("type") == "tag")
        opt = sd["options"][1]
        opt["adv"] = -1                          # 狀態的劣勢和行動的優勢抵銷
        st["player"]["status"][sd["id"]] = opt["name"]
        c = run_check(scen, st, action, "npc:莉莉絲", build_ctx(scen, st, "莉莉絲"), random.Random(1), "")
        self.assertEqual(c["adv"], 0)
        self.assertIsNone(c["dropped"])

    def test_contest(self):
        scen, st, action = self.scen_with({"bonus": 1, "vs": {"bonus": "2"}})
        c = run_check(scen, st, action, "npc:莉莉絲", build_ctx(scen, st, "莉莉絲"), random.Random(4), "")
        self.assertEqual(c["dc"], c["vs"]["total"])
        self.assertEqual(c["vs"]["total"], c["vs"]["natural"] + 2)
        self.assertIn("vs 對方 2d6", check_text(c))
        p = success_chance(scen, st, action, "npc:莉莉絲")
        self.assertTrue(0.2 < p < 0.6)
        self.assertAlmostEqual(p, self.simulate(scen, st, action), delta=0.03)

    def test_contest_validation(self):
        with self.assertRaises(ValueError) as cm:
            self.scen_with({"dc": 7, "vs": {"bonus": 1}})
        self.assertIn("只能寫一個", str(cm.exception))
        with self.assertRaises(ValueError) as cm:
            self.scen_with({"vs": {"bonus": 1, "dc": 3}})
        self.assertIn("check.vs", str(cm.exception))


class CalendarTests(unittest.TestCase):
    def test_cn_number(self):
        self.assertEqual(cn_number(1), "一")
        self.assertEqual(cn_number(10), "十")
        self.assertEqual(cn_number(12), "十二")
        self.assertEqual(cn_number(21), "二十一")


class ScenarioTests(unittest.TestCase):
    def test_sample_world_loads(self):
        self.assertIn(SID, dict(list_scenarios(_paths.DATA)))
        scen = load_scenario(_paths.DATA, SID)
        self.assertTrue(scen.playable)
        self.assertTrue(scen.actions)
        self.assertTrue(scen.locations)

    def test_validator_rejects_bad_effect(self):
        data = _paths.copy_data(self)
        p = data / "worlds" / _paths.WORLD / "actions.json"
        actions = json.loads(p.read_text(encoding="utf-8-sig"))
        next(a for a in actions if a["name"] == "酒館歇息")["effects"] = {"player.no_such_stat": 1}
        p.write_text(json.dumps(actions, ensure_ascii=False), encoding="utf-8")
        with self.assertRaises(ValueError) as cm:
            load_scenario(data, SID)
        self.assertIn("no_such_stat", str(cm.exception))

    def test_validator_rejects_bad_expression(self):
        data = _paths.copy_data(self)
        p = data / "worlds" / _paths.WORLD / "actions.json"
        actions = json.loads(p.read_text(encoding="utf-8-sig"))
        next(a for a in actions if a["name"] == "酒館歇息")["effects"] = {"player.status.生命": "rand(1,"}
        p.write_text(json.dumps(actions, ensure_ascii=False), encoding="utf-8")
        with self.assertRaises(ValueError):
            load_scenario(data, SID)


class RuleTests(unittest.TestCase):
    def setUp(self):
        self.scen = load_scenario(_paths.DATA, SID)
        self.state = new_state(self.scen)

    def test_new_state(self):
        pid = self.state["player"]["id"]
        self.assertEqual(pid, self.scen.default_protagonist)
        self.assertNotIn(pid, self.state["npcs"])
        self.assertEqual(self.state["turn"], 0)

    def test_every_protagonist_can_start(self):
        for p in self.scen.playable:
            with self.subTest(pid=p["id"]):
                st = new_state(self.scen, protagonist=p["id"])
                self.assertEqual(st["player"]["id"], p["id"])
        with self.assertRaises(ValueError):
            new_state(self.scen, protagonist="nobody")

    def test_resolve_every_available_action(self):
        acts = available_actions(self.scen, self.state)
        self.assertTrue(acts)
        for action, targets in acts:
            for target in targets:
                with self.subTest(action=action["id"], target=target):
                    st = json.loads(json.dumps(self.state))
                    res = resolve(self.scen, st, action["id"], target, random.Random(7))
                    self.assertIsInstance(res["facts"], list)
                    self.assertEqual(st["turn"], self.state["turn"] + 1)

    def test_invalid_action(self):
        with self.assertRaises(InvalidAction):
            resolve(self.scen, self.state, "no_such_action", None, random.Random(1))
        talk = self.scen.action("喝酒請客")
        bad = "npc:no_such_npc"
        self.assertNotIn(bad, target_options(self.scen, self.state, talk))
        with self.assertRaises(InvalidAction):
            resolve(self.scen, self.state, "喝酒請客", bad, random.Random(1))

    def test_success_chance_range(self):
        for action, targets in available_actions(self.scen, self.state):
            for target in targets:
                p = success_chance(self.scen, self.state, action, target)
                if p is not None:
                    self.assertTrue(0 <= p <= 1, (action["id"], p))

    def test_same_seed_same_result(self):
        action, targets = available_actions(self.scen, self.state)[0]
        a = json.loads(json.dumps(self.state))
        b = json.loads(json.dumps(self.state))
        ra = resolve(self.scen, a, action["id"], targets[0], random.Random(42))
        rb = resolve(self.scen, b, action["id"], targets[0], random.Random(42))
        self.assertEqual(ra["facts"], rb["facts"])
        self.assertEqual(a, b)


class MiniWorldTests(unittest.TestCase):
    """刻意和範例世界「長得不一樣」的最小世界（tests/fixtures/worlds/mini）：英文 ID、一天只有一個時段、
    沒有地圖、陣營、天氣、技能、能力值，只有一位人物。換一個世界時引擎不能壞。"""

    def setUp(self):
        import shutil
        self.data = _paths.temp_dir(self)
        shutil.copytree(_paths.ROOT / "tests" / "fixtures" / "worlds", self.data / "worlds")
        self.scen = load_scenario(self.data, "mini.night")

    def test_play_through(self):
        import app
        import game_prompts as gp
        from game_scenario import scenario_warnings
        self.assertEqual(scenario_warnings(self.scen), [])
        import ws_workshop
        v = ws_workshop.validate(self.data, "mini")
        self.assertTrue(v["ok"], v["errors"])
        g = Game(self.scen, None, config())
        a = app.App.__new__(app.App)   # 畫面資料（view）也要能產生
        a.cfg, a.load_problem, a.clients, a._game, a.debug, a.offline = config(), "", {}, g, False, True
        a.engine, a._next_cache, a.llm, a.frozen = {"state": "offline", "message": ""}, (None, None), None, None
        for i in range(10):
            a.view()
            a.current()
            if g.state.get("ending"):
                break
            acts = available_actions(self.scen, g.state)
            act, targets = acts[i % len(acts)]
            g.play("x", lambda t: None, forced={"action": act["id"], "target": targets[-1]})
        self.assertEqual(g.state["ending"]["name"], "Dawn")
        system = gp.build_narrator_system(self.scen, g.state, False)
        self.assertIn("除了主角沒有其他人物", system)
        gp.build_intent_request(self.scen, g.state, "look around", "")
        path = g.save(self.data / "saves" / "t.json")
        g2 = Game.load(path, self.data, None, config())
        g2.undo()
        self.assertFalse(g2.state.get("ending"))

    def test_custom_protagonist_and_created(self):
        """沒有任何數值與描述欄位的世界：自創主角（原本唯一的人物變成 NPC）、AI 新增人物與物品、存讀檔。"""
        import game_cards as cards
        self.assertEqual(cards.blank_card(self.scen), {"name": "", "gender": "", "brief": "", "desc": {}})
        g = Game(self.scen, None, config(), custom={"name": "Visitor"})
        self.assertEqual(g.state["player"]["id"], cards.CUSTOM_ID)
        self.assertIn("keeper", g.state["npcs"])
        npc = g.create_entity("character", {"name": "Gull Man"})["id"]
        item = g.create_entity("item", {"name": "Old Map", "archetype": "線索"})["id"]
        self.assertIn(npc, g.state["npcs"])
        g.play("x", lambda t: None, forced={"action": "等待", "target": "here"})
        path = g.save(self.data / "saves" / "c.json")
        g2 = Game.load(path, self.data, None, config())
        self.assertEqual(g2.state["player"]["name"], "Visitor")
        self.assertIn(item, {it["id"] for it in g2.scen.items})
        self.assertEqual(g2.remove_created(npc), ["Gull Man"])


class GameTests(unittest.TestCase):
    def setUp(self):
        self.scen = load_scenario(_paths.DATA, SID)
        self.game = Game(self.scen, None, config())

    def first_action(self):
        action, targets = available_actions(self.scen, self.game.state)[0]
        return {"action": action["id"], "target": targets[0]}

    def test_offline_turn_and_undo(self):
        before = json.loads(json.dumps(self.game.state))
        tokens = []
        rec = self.game.play("測試", tokens.append, forced=self.first_action())
        self.assertEqual(rec["narration"], "".join(tokens))   # 離線模式：敘事＝裁定事實
        self.assertEqual(len(self.game.turns), 2)
        self.game.undo()
        self.assertEqual(self.game.state, before)
        self.assertEqual(len(self.game.turns), 1)

    def test_redo(self):
        """撤回後可以依序重做；玩了新回合或回合之間改了東西，重做紀錄就清空。"""
        g = self.game
        g.play("一", lambda t: None, forced=self.first_action())
        after1 = json.loads(json.dumps(g.state))
        g.play("二", lambda t: None, forced=self.first_action())
        after2 = json.loads(json.dumps(g.state))
        g.undo()
        g.undo()
        self.assertEqual(len(g.redo_stack), 2)
        self.assertEqual(g.redo()["input"], "一")
        self.assertEqual(g.state, after1)
        self.assertEqual(g.redo()["input"], "二")
        self.assertEqual(g.state, after2)
        self.assertIsNone(g.redo())
        g.undo()
        g.play("三", lambda t: None, forced=self.first_action())   # 新的回合：舊的那一步不能再重做
        self.assertIsNone(g.redo())
        g.undo()
        npc = next(iter(g.state["npcs"]))
        g.edit_card(npc, {"brief": "改過的簡介"})                    # 回合之間的修改也一樣
        self.assertEqual(g.redo_stack, [])

    def test_save_and_load(self):
        self.game.play("測試", lambda t: None, forced=self.first_action())
        d = _paths.temp_dir(self)
        path = self.game.save(d / f"{SID}__t.json")
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(data["version"], saves.SAVE_VERSION)
        self.assertEqual(data.get("app_version"), appinfo.VERSION)
        g2 = Game.load(path, _paths.DATA, None, config())
        self.assertEqual(g2.state, self.game.state)
        self.assertEqual(len(g2.turns), len(self.game.turns))
        self.assertNotIn("nsfw", data)   # 遊戲設定不跟著存檔

    def test_settings_follow_config(self):
        """成人內容、記憶設定直接讀環境設定：改了 cfg 立即作用在目前的遊戲。"""
        self.game.cfg["game"]["nsfw"] = True
        self.game.cfg["game"].setdefault("memory", {})["recent_turns"] = 3
        self.assertTrue(self.game.nsfw)
        self.assertEqual(self.game.mem_cfg["recent_turns"], 3)
        self.game.cfg["game"]["nsfw"] = False
        self.assertFalse(self.game.nsfw)

    def test_save_version_check(self):
        for v in (0, None, "1", 2):
            with self.subTest(v=v), self.assertRaises(ValueError):
                saves.check_version({"version": v})
        with self.assertRaises(ValueError):
            saves.check_version({"version": saves.SAVE_VERSION + 1})

    def test_stop_cancels_whole_turn(self):
        """停止生成＝整回合取消：已經串流出的文字不保留，狀態還原；重寫被取消時保留原本的敘事。"""
        import contextlib
        import threading
        from unittest import mock
        from eng_llm import Cancelled, LLMClient
        stop = threading.Event()
        chunk = json.dumps({"choices": [{"delta": {"content": "半"}}]}, ensure_ascii=False)
        lines = [("data: " + chunk).encode("utf-8"), b"data: [DONE]"]

        def fake_request(payload):
            def gen():
                yield lines[0]
                stop.set()   # 第一個字送出後玩家按了取消
                yield lines[1]
            return contextlib.nullcontext(gen())
        llm = LLMClient(1)
        got = []
        with mock.patch.object(llm, "_request", fake_request), self.assertRaises(Cancelled):
            llm.stream([], {}, got.append, stop)
        self.assertEqual(got, ["半"])

        class StoppingLLM:   # 敘事進行到一半被取消
            last_stats = {}
            kind = "local"
            def stream(self, msgs, sampling, on_token, stop=None):
                on_token("寫到一半")
                raise Cancelled("已取消")
        self.game.play("測試", lambda t: None, forced=self.first_action())
        before, turns = json.loads(json.dumps(self.game.state)), json.loads(json.dumps(self.game.turns))
        self.game.llm = StoppingLLM()
        with self.assertRaises(Cancelled):
            self.game.play("測試", lambda t: None, forced=self.first_action())
        self.assertEqual(self.game.state, before)
        self.assertEqual(self.game.turns, turns)
        with self.assertRaises(Cancelled):
            self.game.reroll(lambda t: None)
        self.assertEqual(self.game.turns, turns)

    def test_summary_failure_reported(self):
        """背景摘要失敗：記下原因（畫面提示），下次成功後清空。"""
        self.game.cfg["game"]["memory"].update(recent_turns=1, summary_chunk=1)
        for _ in range(3):
            self.game.play("測試", lambda t: None, forced=self.first_action())

        class LLM:
            fail = True
            def complete_json(self, msgs, schema, sampling):
                if self.fail:
                    raise LLMError("模型沒有回應")
                return {"summary": "摘要", "threads_resolved": [], "threads_new": [], "errors": []}
        self.game.llm = llm = LLM()
        self.game._maybe_summarize()
        self.game.wait_memory()
        self.assertEqual(self.game.memory_status()["error"], "模型沒有回應")
        llm.fail = False
        self.game._maybe_summarize()
        self.game.wait_memory()
        self.assertEqual(self.game.memory_status()["error"], "")
        self.assertEqual(self.game.summary, "摘要")

    def test_sections(self):
        """每次壓縮成一節：標題由程式產生（節最後一回合的時間與地點）；撤回到已壓縮的回合時節與合併摘要一起退回，
        重做時回來；存讀檔保留；舊版存檔不支援。"""
        from game_state import time_text
        g = self.game
        g.cfg["game"]["memory"].update(recent_turns=1, summary_chunk=1)

        class LLM:
            n = 0
            def complete_json(self, msgs, schema, sampling):
                LLM.n += 1
                return {"summary": f"摘要{LLM.n}", "threads_resolved": [], "threads_new": [f"伏筆{LLM.n}"], "errors": []}
        for _ in range(3):
            g.play("測試", lambda t: None, forced=self.first_action())
        g.llm = LLM()
        g._maybe_summarize()
        g.wait_memory()
        g._maybe_summarize()
        g.wait_memory()
        self.assertEqual([(s["from"], s["to"]) for s in g.sections], [(0, 1), (1, 2)])
        last = g.turns[1]["state"]
        loc = g.scen.locations[last["location"]]["name"]
        self.assertEqual(g.sections[1]["title"], f"第 2 節・{time_text(g.scen, last)}・{loc}")
        self.assertEqual(g.sections[0]["title"], "第 1 節")                      # 開場白沒有狀態快照
        self.assertEqual(g.sections[0]["review"]["verdicts"], {})
        self.assertEqual(g.sections[1]["threads"], ["伏筆1", "伏筆2"])                  # 未解伏筆逐節累積
        self.assertEqual(g.digest, {"upto_section": 2, "early": None, "text": "摘要1\n摘要2"})   # 每節只寫自己的摘要
        self.assertEqual(g.memory_status()["summary_count"], 2)
        path = g.save(_paths.temp_dir(self) / f"{SID}__s.json")
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertNotIn("summaries", data)
        g2 = Game.load(path, _paths.DATA, None, appinfo.default_config())
        self.assertEqual((g2.sections, g2.digest), (g.sections, g.digest))
        g.undo()                                                                 # 剩 3 份紀錄：兩節都還留著（至少留 1 回合原文）
        self.assertEqual(len(g.sections), 2)
        g.undo()                                                                 # 剩 2 份紀錄：第二節（到 2）退回
        self.assertEqual(len(g.sections), 1)
        self.assertEqual(g.digest, {"upto_section": 1, "early": None, "text": "摘要1"})
        self.assertEqual(g.memory_status()["threads"], ["伏筆1"])
        g.redo()
        g.redo()
        self.assertEqual(len(g.sections), 2)
        self.assertEqual(g.summary, "摘要1\n摘要2")
        data["version"] = 2
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "舊版的存檔"):
            Game.load(path, _paths.DATA, None, appinfo.default_config())

    def test_load_after_world_changed(self):
        """世界刪改過人物、地點、物品、欄位、時段後，舊存檔仍讀得進來，並說明做了哪些調整。"""
        self.game.play("測試", lambda t: None, forced=self.first_action())
        d = _paths.temp_dir(self)
        path = self.game.save(d / f"{SID}__t.json")
        data = json.loads(path.read_text(encoding="utf-8"))
        saves.unpack(data)   # 直接改檔案內容：先還原成完整快照
        npc = next(iter(self.game.state["npcs"]))
        for st in saves.snapshots(data):   # 模擬世界改過：存檔裡有世界已經沒有的東西
            ghost = {**st["npcs"][npc], "id": "幽靈", "name": "幽靈"}
            st["npcs"]["幽靈"] = ghost
            del st["npcs"][npc]            # 也模擬世界新增了人物（存檔裡沒有）
            st["party"] = ["幽靈"]
            st["location"] = "消失的城"
            st["inv"]["失傳寶珠"] = 1
            st["player"]["status"]["舊狀態"] = 3
            st["time"]["slot"] = 99
            st["mode"] = {"id": "不存在的模式", "with": [], "since": 0}
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        g2 = Game.load(path, _paths.DATA, None, config())
        s = g2.state
        self.assertNotIn("幽靈", s["npcs"])
        self.assertIn(npc, s["npcs"])
        self.assertEqual(s["party"], [])
        self.assertIn(s["location"], self.scen.locations)
        self.assertNotIn("失傳寶珠", s["inv"])
        self.assertNotIn("舊狀態", s["player"]["status"])
        self.assertLess(s["time"]["slot"], len(self.scen.time_slots))
        self.assertIsNone(s["mode"])
        self.assertTrue(any("幽靈" in n for n in g2.load_notes))
        g2.undo()                                    # 撤回讀到的舊快照也已調整過
        self.assertIn(g2.state["location"], self.scen.locations)
        g2.play("測試", lambda t: None, forced={"action": available_actions(self.scen, g2.state)[0][0]["id"],
                                                 "target": available_actions(self.scen, g2.state)[0][1][0]})
        self.assertEqual(g2.load_notes, [])
        data["turns"][-1]["state"]["player"]["id"] = "不存在的主角"
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "主角"):
            Game.load(path, _paths.DATA, None, config())

    def test_world_fingerprint(self):
        """存檔記下世界指紋：只改內容（結構沒變、reconcile 看不出來）也會提示；只改排版不提示；舊存檔沒有指紋不判斷。"""
        data = _paths.copy_data(self)
        wdir = data / "worlds" / _paths.WORLD
        scen = load_scenario(data, SID)
        g = Game(scen, None, config())
        g.play("測試", lambda t: None, forced={"action": available_actions(scen, g.state)[0][0]["id"],
                                                "target": available_actions(scen, g.state)[0][1][0]})
        path = g.save(data / "saves" / f"{SID}__fp.json")
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["world_fingerprint"], scen.fingerprint)
        self.assertEqual(Game.load(path, data, None, config()).load_notes, [])

        chr_file = next(wdir.glob("chr_*.json"))
        card = json.loads(chr_file.read_text(encoding="utf-8"))
        chr_file.write_text(json.dumps(card, ensure_ascii=False, indent=1), encoding="utf-8")   # 只改排版
        self.assertEqual(load_scenario(data, SID).fingerprint, scen.fingerprint)
        self.assertEqual(Game.load(path, data, None, config()).load_notes, [])
        (wdir / "workshop_layout.json").write_text('{"x": 1}', encoding="utf-8")   # 工坊的版面檔不算
        self.assertEqual(load_scenario(data, SID).fingerprint, scen.fingerprint)

        card["brief"] = str(card.get("brief", "")) + "（改過）"   # 內容改了，結構沒變
        chr_file.write_text(json.dumps(card, ensure_ascii=False), encoding="utf-8")
        g2 = Game.load(path, data, None, config())
        self.assertEqual(g2.load_notes, [CHANGED_PREFIX + saves.WORLD_CHANGED_NOTE])
        g2.save(path)                                    # 用新世界存過一次之後就不再提示
        self.assertEqual(Game.load(path, data, None, config()).load_notes, [])

        old = json.loads(path.read_text(encoding="utf-8"))
        old.pop("world_fingerprint")                     # 0.7.1 以前的存檔
        card["brief"] += "又改"
        chr_file.write_text(json.dumps(card, ensure_ascii=False), encoding="utf-8")
        path.write_text(json.dumps(old, ensure_ascii=False), encoding="utf-8")
        self.assertEqual(Game.load(path, data, None, config()).load_notes, [])

    def test_broken_autosave_kept(self):
        """啟動時自動存檔讀不進來：原檔改名保留（不會被新局蓋掉），並記下原因給主選單顯示。"""
        from unittest import mock
        import app
        d = _paths.temp_dir(self)
        auto = d / "autosave.json"
        auto.write_text("{壞掉", encoding="utf-8")
        a = app.App.__new__(app.App)   # 只測啟動時載入存檔的部分
        a.cfg, a.load_problem = config(), ""
        a.cfg["game"]["scenario"] = SID
        with mock.patch.object(app, "SAVES", d), mock.patch.object(app, "AUTOSAVE", auto),                 mock.patch.object(app, "log", lambda m: None):
            g = a._initial_game()
        self.assertEqual(g.scen.id, SID)
        self.assertFalse(auto.exists())
        kept = list(d.glob("autosave.讀取失敗-*.json"))
        self.assertEqual(len(kept), 1)
        self.assertEqual(kept[0].read_text(encoding="utf-8"), "{壞掉")
        self.assertIn("損毀", a.load_problem)

    def test_autosave_rules(self):
        """新局在第一回合前不覆蓋別局的自動存檔；同一局撤回到開場時要更新自動存檔。"""
        d = _paths.temp_dir(self)
        auto = d / "autosave.json"
        self.game.play("測試", lambda t: None, forced=self.first_action())
        self.assertTrue(self.game.autosave(auto))
        other = Game(self.scen, None, config())
        self.assertFalse(other.autosave(auto))            # 剛開的新局：上一局的自動存檔還在
        self.assertEqual(saves.file_game_id(auto), self.game.game_id)
        self.game.undo()
        self.assertTrue(self.game.autosave(auto))          # 撤回到開場：同一局，照樣更新
        g2 = Game.load(auto, _paths.DATA, None, config())
        self.assertEqual(len(g2.turns), 1)
        self.assertEqual(g2.game_id, self.game.game_id)   # 讀檔沿用同一局的識別碼
        self.assertTrue(g2.autosave(auto))

    def test_snapshot_diff(self):
        """存檔只存快照差異：增、刪、改、型別改變、$ 開頭的鍵都要能還原。"""
        a = {"x": 1, "d": {"p": 1, "q": [1, 2], "r": {"s": 1}}, "gone": 1, "t": {"k": 1}, "m": {"$player": 1}}
        b = {"x": 2, "d": {"p": 1, "q": [1, 2, 3], "r": {"s": 2, "u": None}}, "new": {"n": 1}, "t": 5,
             "m": {"$player": 2}, "z": {}}
        d = saves.diff(a, b)
        self.assertEqual(saves.patch(a, d), b)
        self.assertEqual(a["d"]["r"], {"s": 1})            # 不修改原本的快照
        self.assertEqual(saves.diff(b, b), {})

    def test_save_is_compact_and_round_trips(self):
        """多回合存檔再讀檔：每一份快照都和存檔前相同，撤回照常；檔案裡不再每回合存完整狀態。"""
        for _ in range(4):
            self.game.play("測試", lambda t: None, forced=self.first_action())
        d = _paths.temp_dir(self)
        path = self.game.save(d / f"{SID}__t.json")
        raw = json.loads(path.read_text(encoding="utf-8"))
        self.assertTrue(all("state_diff" in t and "state" not in t for t in raw["turns"][1:]))
        self.assertEqual(raw["summary"]["turns"], 4)
        g2 = Game.load(path, _paths.DATA, None, config())
        self.assertEqual([t.get("state") for t in g2.turns], [t.get("state") for t in self.game.turns])
        g2.undo()
        self.assertEqual(g2.state, self.game.turns[-2]["state"])

    def test_startup_without_valid_scenario(self):
        """設定的劇本不存在時改用載入得了的劇本；全部劇本都有錯誤時照樣啟動（沒有遊戲，主選單說明原因）。"""
        from unittest import mock
        import app
        data = _paths.copy_data(self)
        a = app.App.__new__(app.App)
        a.cfg, a.load_problem, a.clients = config(), "", {}
        a.cfg["game"]["scenario"] = "不存在的世界.劇本"
        patches = (mock.patch.object(app, "DATA", data), mock.patch.object(app, "SAVES", data / "saves"),
                   mock.patch.object(app, "AUTOSAVE", data / "saves" / "autosave.json"),
                   mock.patch.object(app, "log", lambda m: None))
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        a._game = a._initial_game()
        self.assertTrue(a.has_game)
        self.assertIn(a.game.scen.id, dict(list_scenarios(data)))
        for f in (data / "worlds" / _paths.WORLD).glob("scn_*.json"):   # 每個劇本都壞掉
            f.write_text("{壞掉", encoding="utf-8")
        a._game = a._initial_game()
        self.assertFalse(a.has_game)
        self.assertIn("劇本", a.load_problem)
        self.assertTrue(a.current()["no_game"])
        with self.assertRaisesRegex(InvalidAction, "沒有可以遊玩的劇本"):
            a.view()

    def test_reads_during_turn_use_snapshot(self):
        """回合進行中（狀態正在改）：主選單的目前進度、人物卡讀回合開始前的快照。"""
        import copy
        import app
        a = app.App.__new__(app.App)
        a.cfg, a.load_problem, a.clients, a._game, a.debug, a.offline = config(), "", {}, self.game, False, True
        a.engine, a._next_cache, a.llm, a.frozen = {"state": "offline", "message": ""}, (None, None), None, None
        a.view()
        a.frozen = {"game": self.game, "state": copy.deepcopy(self.game.state), "turns": len(self.game.turns)}
        pid = self.game.state["player"]["id"]
        self.game.state["player"]["name"] = "改到一半"
        self.game.turns.append({"turn": 99})
        self.assertNotEqual(a.current()["player"], "改到一半")
        self.assertEqual(a.current()["turns"], 0)
        self.assertNotEqual(a.card_view(pid, a.frozen["state"])["name"], "改到一半")
        self.assertIsNotNone(a.last_view)

    def test_migrate_autosaves(self):
        """舊版每個劇本各一份自動存檔：最新的變成 autosave.json，其餘改名保留，不刪任何進度。"""
        import os
        d = _paths.temp_dir(self)
        for i, sid in enumerate(("w.甲", "w.乙", "w.丙")):
            p = d / f"{sid}__autosave.json"
            p.write_text(json.dumps({"scenario": sid}), encoding="utf-8")
            os.utime(p, (1000 + i, 1000 + i))
        (d / f"w.甲__{saves.OLD_AUTOSAVE_NAME}.json").write_text("{}", encoding="utf-8")   # 名稱已被占用
        auto = d / "autosave.json"
        done = saves.migrate_autosaves(d, auto)
        self.assertEqual(len(done), 3)
        self.assertEqual(saves.file_scenario(auto), "w.丙")
        self.assertTrue((d / f"w.乙__{saves.OLD_AUTOSAVE_NAME}.json").exists())
        self.assertTrue((d / f"w.甲__{saves.OLD_AUTOSAVE_NAME}2.json").exists())
        self.assertEqual(list(d.glob("*__autosave.json")), [])
        self.assertEqual(saves.migrate_autosaves(d, auto), [])   # 再跑一次不做事
        self.assertTrue(saves.is_autosave_name(" AutoSave "))


if __name__ == "__main__":
    unittest.main()
