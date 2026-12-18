"""小說系統的規則模組（0.13.0）：伏筆池、劇情骨架、敘事導演、輕重行動、路線圖。不需要模型。"""
import json
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # 用 -I 執行時也找得到 _paths
import _paths  # noqa: E402
import game_director as director  # noqa: E402
import game_geo as geo  # noqa: E402
import game_heavy as heavy  # noqa: E402
import game_hooks as hooks  # noqa: E402
import game_skeleton as skeleton  # noqa: E402
from game_rules import director_events, fire_director_event, resolve  # noqa: E402
from game_scenario import load_scenario  # noqa: E402
from game_state import build_ctx, new_state  # noqa: E402

SID = _paths.SID
W = _paths.WORLD


def blank(turn=10, act=1):
    return {"turn": turn, "act": act, "hooks": []}


class HookTests(unittest.TestCase):
    def test_similarity(self):
        self.assertEqual(hooks.similarity("村長的秘密", "村長的秘密！"), 1.0)
        self.assertGreater(hooks.similarity("村長夜裡出門", "村長總在夜裡出門"), 0.5)
        self.assertLess(hooks.similarity("村長夜裡出門", "龍鱗礦石不見了"), 0.2)

    def test_new_progress_reveal(self):
        st = blank(turn=1)
        moved, notes = hooks.apply(st, 1, "酒館老闆藏著一封信", [])
        self.assertTrue(moved)
        h = st["hooks"][0]
        self.assertEqual((h["id"], h["stage"], h["seen"]), ("H1", "埋下", True))
        # 同一條兩次推進至少隔 2 回合
        self.assertFalse(hooks.apply(st, 2, None, [{"id": "H1", "stage": "推進"}])[0])
        self.assertTrue(hooks.apply(st, 3, None, [{"id": "h 1", "stage": "推進"}])[0])
        self.assertEqual(h["stage"], "暗示")
        # 用文字指涉也找得到；揭曉後封存
        self.assertTrue(hooks.apply(st, 4, None, [{"id": "老闆藏著一封信", "stage": "揭曉"}])[0])
        self.assertTrue(h["archived"])
        self.assertEqual(hooks.active(st), [])

    def test_upgrade_only_reveals(self):
        st = blank()
        h = hooks.new_hook(st, "地窖傳來敲擊聲", 1)
        h["stage"] = "升級"
        self.assertFalse(hooks.apply(st, 10, None, [{"id": "H1", "stage": "推進"}])[0])
        self.assertEqual(h["stage"], "升級")

    def test_cooldown_full_duplicate(self):
        st = blank(turn=1)
        hooks.apply(st, 1, "神殿的鐘不再響了", [])
        _, notes = hooks.apply(st, 2, "森林裡有人吹笛", [])
        self.assertIn("太近", notes[0])
        _, notes = hooks.apply(st, 3, "神殿的鐘不再響", [])
        self.assertIn("重複", notes[0])
        for i, t in enumerate(["森林裡有人吹笛", "鐵匠的女兒失蹤了", "北門的守衛換人了", "地圖缺了一角"]):
            hooks.apply(st, 3 + 2 * i, t, [])
        self.assertEqual(len(hooks.active(st)), hooks.MAX_ACTIVE)
        _, notes = hooks.apply(st, 20, "龍蛋孵化了", [])
        self.assertIn("已滿", notes[0])
        st["turn"] = 20
        self.assertIn("伏筆池已滿", hooks.render_pool(st))

    def test_overdue_and_dormant(self):
        st = blank(turn=10)
        hooks.new_hook(st, "舊伏筆", 2)
        hooks.new_hook(st, "預定轉折", 0, act=2, truth="真相", seen=False)
        self.assertEqual([h["id"] for h in hooks.overdue(st)], ["H1"])   # 預定轉折還沒到幕次，不算逾期
        self.assertIn("舊伏筆", hooks.overdue_reminder(st))
        pool = hooks.render_pool(st)
        self.assertIn("第 2 幕起才能揭曉", pool)
        self.assertIn("幕後真相，揭曉時以此為準：真相", pool)
        # 還沒到幕次時揭曉只算推進
        hooks.apply(st, 10, None, [{"id": "H2", "stage": "揭曉"}])
        self.assertFalse(st["hooks"][1]["archived"])
        self.assertEqual(st["hooks"][1]["stage"], "暗示")

    def test_for_player_hides_unseen_twists(self):
        st = blank()
        hooks.new_hook(st, "說書人埋的", 1)
        hooks.new_hook(st, "預定轉折", 0, act=2, truth="不能看", seen=False)
        self.assertEqual([h["text"] for h in hooks.for_player(st)], ["說書人埋的"])
        hooks.apply(st, 5, None, [{"id": "H2", "stage": "確認"}])
        shown = hooks.for_player(st)
        self.assertEqual([h["text"] for h in shown], ["說書人埋的", "預定轉折"])
        self.assertNotIn("truth", shown[1])


class SkeletonTests(unittest.TestCase):
    SK = {"conflict": "火龍甦醒", "goal": "封印火龍",
          "acts": [{"goal": "集結夥伴", "until": "flags.夥伴到齊"}, {"goal": "深入龍谷"}, {"goal": "決戰"}],
          "twists": [{"text": "村長總在夜裡出門", "truth": "村長和龍族有約", "act": 2}]}

    def state(self):
        return {"turn": 0, "act": 1, "hooks": [], "skeleton": json.loads(json.dumps(self.SK))}

    def test_plant_and_advance(self):
        st = self.state()
        skeleton.plant_twists(st)
        h = st["hooks"][0]
        self.assertEqual((h["act"], h["truth"], h["seen"]), (2, "村長和龍族有約", False))
        self.assertIn("目前第 1／3 幕：集結夥伴", skeleton.render(st))
        self.assertFalse(skeleton.needs_report(st))                     # 第一幕有 until：程式判定
        self.assertFalse(skeleton.check_until(st, lambda e: False))
        self.assertTrue(skeleton.check_until(st, lambda e: e == "flags.夥伴到齊"))
        self.assertTrue(skeleton.advance(st, 7))
        self.assertEqual(st["act"], 2)
        self.assertEqual(h["progress"], 7)                               # 剛解除閘門，從現在算年齡
        self.assertTrue(skeleton.needs_report(st))
        skeleton.advance(st, 8)
        self.assertFalse(skeleton.advance(st, 9))                        # 最後一幕不再前進
        self.assertFalse(skeleton.needs_report(st))

    def test_clean_plan(self):
        scen = load_scenario(_paths.DATA, SID)
        raw = {"conflict": "c", "goal": "g", "acts": [{"goal": "一"}, {"goal": "二"}, {"goal": ""}],
               "twists": [{"text": "巴林藏著東西", "truth": "龍鱗", "act": 9, "refs": ["巴林"]},
                          {"text": "魔王現身", "truth": "x", "act": 1, "refs": ["魔王"]}]}
        sk, notes = skeleton.clean_plan(raw, scen)
        self.assertEqual([a["goal"] for a in sk["acts"]], ["一", "二"])
        self.assertEqual(sk["twists"], [{"text": "巴林藏著東西", "act": 2, "truth": "龍鱗"}])
        self.assertIn("魔王", notes[0])
        self.assertIsNone(skeleton.clean_plan({"acts": [{"goal": "一"}]}, scen)[0])
        errs = []
        from game_scenario import check_skeleton
        check_skeleton(sk, "AI 骨架", errs, expr=False)
        self.assertEqual(errs, [])


class DirectorTests(unittest.TestCase):
    def setUp(self):
        self.data = _paths.copy_data(self)
        p = self.data / "worlds" / W / "events.json"
        evs = json.loads(p.read_text(encoding="utf-8"))
        evs += [{"name": "流浪商人", "when": "true", "weight": 3, "fact": "一名流浪商人推著車經過"},
                {"name": "只在神殿", "when": "true", "weight": 1, "at": ["神殿"], "fact": "鐘聲"},
                {"name": "條件不成立", "when": "false", "weight": 5}]
        p.write_text(json.dumps(evs, ensure_ascii=False), encoding="utf-8")
        self.scen = load_scenario(self.data, SID)
        self.st = new_state(self.scen, rng=random.Random(1))

    def test_weight_events_never_self_fire(self):
        rng = random.Random(0)
        for _ in range(3):
            wait = next(a["id"] for a in self.scen.actions if a.get("builtin") == "wait")
            resolve(self.scen, self.st, wait, "here", rng)
        self.assertNotIn("流浪商人", self.st["fired_events"])

    def test_candidates_and_fire(self):
        names = [e["name"] for e in director_events(self.scen, self.st)]
        self.assertEqual(names, ["流浪商人"])
        facts, deltas = [], []
        self.assertTrue(fire_director_event(self.scen, self.st, "流浪商人", random.Random(0), deltas, facts))
        self.assertEqual(facts, ["一名流浪商人推著車經過"])
        self.assertEqual(director_events(self.scen, self.st), [])        # once：觸發過就不再是候選
        self.assertFalse(fire_director_event(self.scen, self.st, "流浪商人", random.Random(0), deltas, facts))

    def test_decide_is_reproducible(self):
        st = self.st
        st["turn"], st["director"] = 1, {"quiet": 0, "last_event": 0, "recent": [], "seed": 42}
        self.assertFalse(director.due(self.scen, st))
        st["director"]["quiet"] = 3                                     # 「中」：連續 3 回合停滯
        self.assertTrue(director.due(self.scen, st))
        picks = []
        for seed in range(40):
            st["director"]["seed"] = seed
            a = director.decide(self.scen, st, director_events(self.scen, st))
            self.assertEqual(a, director.decide(self.scen, st, director_events(self.scen, st)))
            picks.append(a)
        got = [p for p in picks if p]
        self.assertTrue(0 < len(got) < 40)                               # 機率 0.6
        self.assertTrue(all(p == {"kind": "event", "id": "流浪商人", "name": "流浪商人"} for p in got))
        st["director"]["seed"] = next(s for s, p in enumerate(picks) if p)
        card = director.decide(self.scen, st, [])
        self.assertEqual(card["kind"], "card")
        self.assertIn("導演安排", director.instruction(card))
        self.scen.world["director"] = {"enabled": False}
        self.assertIsNone(director.decide(self.scen, st, []))

    def test_update_quiet(self):
        st = {"director": {"quiet": 2, "last_event": 0, "recent": []}}
        director.update(st, 5, moved=False, new_chars=False, progressed=False, changed=False, pick=None)
        self.assertEqual(st["director"]["quiet"], 3)
        director.update(st, 6, moved=False, new_chars=False, progressed=False, changed=False,
                        pick={"kind": "card", "type": "誤會", "text": "x"})
        self.assertEqual(st["director"], {"quiet": 0, "last_event": 6, "recent": ["誤會"]})


class HeavyTests(unittest.TestCase):
    def test_classify_and_keywords(self):
        self.assertTrue(heavy.is_heavy({"builtin": "invite", "name": "邀請同行"}))
        self.assertFalse(heavy.is_heavy({"builtin": "look", "name": "檢視"}))
        self.assertFalse(heavy.is_heavy({"builtin": "ask", "name": "詢問"}))
        self.assertTrue(heavy.is_heavy({"builtin": "move", "move": "火球", "name": "火球術"}))
        self.assertTrue(heavy.is_heavy({"name": "喝酒請客", "heavy": True}))
        self.assertFalse(heavy.is_heavy({"name": "請教劍術"}))
        inv = {"builtin": "invite", "name": "邀請同行"}
        self.assertTrue(heavy.needs_confirm(inv, "莉莉絲，妳覺得這把劍怎麼樣？"))
        self.assertFalse(heavy.needs_confirm(inv, "莉莉絲，跟我來吧"))
        custom = {"name": "喝酒請客", "heavy": True, "words": ["乾杯"]}
        self.assertFalse(heavy.needs_confirm(custom, "來，乾杯！"))
        self.assertTrue(heavy.needs_confirm(custom, "聊聊最近的傳聞"))
        self.assertFalse(heavy.needs_confirm({"builtin": "move", "name": "火球術"}, "對牠使出火球術"))

    def test_every_heavy_builtin_has_words(self):
        for b in heavy.HEAVY_BUILTINS + ("combat",):
            self.assertTrue(heavy.words_table().get(b), b)


class MapViewTests(unittest.TestCase):
    def setUp(self):
        self.scen = load_scenario(_paths.DATA, SID)
        self.st = new_state(self.scen, rng=random.Random(1))

    def test_visited_and_neighbours(self):
        st, scen = self.st, self.scen
        here = st["location"]
        self.assertEqual(st["visited"], [here])
        m = geo.map_view(scen, st, build_ctx(scen, st))
        near = set(geo.edges(scen)[here])
        self.assertEqual({n["id"] for n in m["nodes"]}, {here} | near)
        self.assertTrue(all(n["visited"] == (n["id"] == here) for n in m["nodes"]))
        self.assertTrue(all(here in (e["a"], e["b"]) for e in m["edges"]))
        self.assertEqual(m["graph"]["n"], len(scen.locations))
        self.assertTrue(all(isinstance(e["label"], str) and e["label"] for e in m["edges"]))
        # 排版位置：工坊存的位置用編號帶過去，不帶名稱
        m = geo.map_view(scen, st, build_ctx(scen, st), {"locations": {here: [10, 20], "不存在": [1, 1]}})
        idx = list(scen.locations).index(here)
        self.assertEqual(m["graph"]["pos"], {idx: [10, 20]})

    def test_cost_text(self):
        cal = self.scen.calendar
        if cal.ticks:
            self.assertEqual(geo.cost_text(self.scen, 1), f"1{cal.tick_unit}")
            self.assertEqual(geo.cost_text(self.scen, cal.per_slot), "1時段")


if __name__ == "__main__":
    unittest.main()
