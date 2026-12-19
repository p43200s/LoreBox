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
import game_prose as prose  # noqa: E402
import game_skeleton as skeleton  # noqa: E402
import sys_appinfo as appinfo  # noqa: E402
from game_game import Game  # noqa: E402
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
        _, notes = hooks.apply(st, 4, "神殿的鐘不再響", [])
        self.assertIn("重複", notes[0])
        for i, t in enumerate(["森林裡有人吹笛", "鐵匠的女兒失蹤了", "北門的守衛換人了", "地圖缺了一角"]):
            hooks.apply(st, 4 + 3 * i, t, [])
        self.assertEqual(len(hooks.active(st)), hooks.MAX_ACTIVE)
        _, notes = hooks.apply(st, 30, "龍蛋孵化了", [])
        self.assertIn("已滿", notes[0])
        st["turn"] = 30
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
        evs = [e for e in json.loads(p.read_text(encoding="utf-8")) if "weight" not in e]   # 範例世界自己的導演事件不算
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
        self.assertFalse(heavy.is_heavy({"builtin": "look", "name": "觀察"}))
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


class FakeLLM:
    """complete_json 依序回傳 replies；stream 回傳固定的故事並記下訊息。"""
    kind = "local"
    can_json = True

    def __init__(self, *replies):
        self.replies, self.calls, self.streamed, self.last_stats = list(replies), [], [], {}
        self.stories = []          # stream 依序回傳的正文（用完後回傳固定的故事）
        self.temps = []

    def complete(self, msgs, sampling):
        self.calls.append({"msgs": msgs, "complete": True})
        return "他把信紙湊近燭火，低聲說：“時候快到了。”"

    def complete_json(self, msgs, schema, sampling):
        self.calls.append({"msgs": msgs, "schema": schema})
        return self.replies.pop(0) if self.replies else {}

    def stream(self, msgs, sampling, on_token, stop=None):
        self.streamed.append(msgs)
        self.temps.append(sampling.get("temperature"))
        text = self.stories.pop(0) if self.stories else "說書人的故事。"
        for ch in text:
            on_token(ch)
        return text


class FakeRelay(FakeLLM):
    """手動拋接：不能做 JSON 呼叫；貼回的回應帶【伏筆】區塊。"""
    kind = "manual"
    can_json = False

    def __init__(self, block):
        super().__init__()
        self.extra, self.asked, self.block, self.last_blocks, self.last_notes = {}, [], block, {}, []

    def stream(self, msgs, sampling, on_token, stop=None):
        self.asked.append(dict(self.extra))
        self.extra = {}
        self.last_blocks = {"伏筆": self.block}
        return super().stream(msgs, sampling, on_token, stop)


class GameNovelTests(unittest.TestCase):
    def setUp(self):
        self.cfg = appinfo.default_config()
        self.scen = load_scenario(_paths.DATA, SID)
        # 範例世界的骨架與導演事件拿掉：這裡測的是空白骨架由 AI 規劃、導演只出牌的情況
        self.scen.meta["skeleton"] = None
        self.scen.events = [e for e in self.scen.events if "weight" not in e]
        for c in self.scen.characters.values():   # 人物卡寫好的動機也拿掉：測 AI 補動機
            c.pop("agenda", None)

    def look(self, g):
        a = next(a for a in g.scen.actions if a.get("builtin") == "look")
        return {"action": a["id"], "target": "self"}

    def test_no_ai_disables_novel(self):
        g = Game(self.scen, None, self.cfg)
        self.assertFalse(g.novel)
        g.play("", lambda t: None, forced=self.look(g))
        self.assertNotIn("director", g.turns[-1])
        self.assertEqual(g.state["director"]["quiet"], 0)

    def test_aftermath_transfers(self):
        """0.14.0：回合後整理提議東西換手 → 程式檢查後套用、記在回合上；沒通過的下一回合當更正告訴說書人；撤回一起還原。"""
        g = Game(self.scen, FakeLLM(), self.cfg)
        g.play("", lambda t: None, forced=self.look(g))
        lily = next(c for c in g.state["npcs"] if g.state["npcs"][c]["name"] == "莉莉絲")
        gold = g.state["inv"]["金幣"]
        g.llm.replies = [{"transfers": [{"item": "金幣", "qty": 5, "from": "player", "to": lily},
                                        {"item": "聖水", "qty": 1, "from": lily, "to": "player"}]}]
        out = g.after_turn(suggest=False)
        sch = g.llm.calls[-1]["schema"]["properties"]
        self.assertIn("transfers", sch)
        self.assertIn("【身上的東西】", g.llm.calls[-1]["msgs"][1]["content"])
        self.assertEqual(g.state["inv"]["金幣"], gold - 5)
        self.assertEqual(len(out["changes"]), 1)
        self.assertEqual(g.turns[-1]["state"]["inv"]["金幣"], gold - 5)                 # 也寫進最新快照
        self.assertTrue(g.turns[-1]["rejected"])                                          # 莉莉絲沒有聖水
        g.play("", lambda t: None, forced=self.look(g))
        prompt = "\n".join(m["content"] for m in g.llm.streamed[-1])
        self.assertIn("沒有 1 個聖水", prompt)                                           # 更正
        g.undo()
        g.undo()
        self.assertEqual(g.state["inv"]["金幣"], gold)

    def test_aftermath_adjust(self):
        """0.14.0：回合後整理依劇情提議數值調整 → 夾在 step 內套用、記在回合上；不在場的對象不套用；撤回一起還原。"""
        import game_relations as relations
        g = Game(self.scen, FakeLLM(), self.cfg)
        g.play("", lambda t: None, forced=self.look(g))
        lily = next(c for c in g.state["npcs"] if g.state["npcs"][c]["name"] == "莉莉絲")
        pid = g.state["player"]["id"]
        before = relations.get(g.scen, g.state, lily, pid)["信任"]
        g.llm.replies = [{"adjust": [{"who": lily, "stat": "信任", "toward": "player", "delta": 9, "why": "主角替她解圍"},
                                     {"who": lily, "stat": "信任", "toward": "player", "delta": 3, "why": "重複"},
                                     {"who": "伊格尼斯", "stat": "信任", "toward": "player", "delta": 2, "why": "不在場"}]}]
        out = g.after_turn(suggest=False)
        call = g.llm.calls[-1]
        self.assertEqual(call["schema"]["properties"]["adjust"]["items"]["properties"]["stat"]["enum"], ["信任"])
        self.assertIn("【目前的關係與狀態】", call["msgs"][1]["content"])
        self.assertEqual(relations.get(g.scen, g.state, lily, pid)["信任"], before + 5)    # 夾在 step 5
        self.assertTrue(any("信任 +5（主角替她解圍）" in c for c in out["changes"]))
        self.assertEqual(len(g.turns[-1]["adjust"]), 1)                                   # 同一個數值只算一次
        self.assertTrue(g.turns[-1]["rejected"])                                          # 伊格尼斯不在場
        self.assertEqual(relations.get(g.scen, g.turns[-1]["state"], lily, pid)["信任"], before + 5)   # 最新快照
        g.play("", lambda t: None, forced=self.look(g))
        self.assertIn("【會隨劇情變化的數值】信任", "\n".join(m["content"] for m in g.llm.streamed[-1]))
        g.undo()
        g.undo()
        self.assertEqual(relations.get(g.scen, g.state, lily, pid)["信任"], before)

    def test_ai_verdict_for_other(self):
        """0.14.0：「其他」由 AI 裁定：意圖解析一起回答 outcome，說書人照結果寫；對象不在場一律失敗；關掉就不問。"""
        g = Game(self.scen, FakeLLM(), self.cfg)
        g.play("", lambda t: None, forced=self.look(g))
        other = next(a["id"] for a in g.scen.actions if a.get("builtin") == "other")
        lily = next(c for c in g.state["npcs"] if g.state["npcs"][c]["name"] == "莉莉絲")
        g.llm.replies = [{"action": other, "target": f"npc:{lily}", "outcome": "部分成功", "why": "她半信半疑"}]
        g.play("我說服莉莉絲帶我去龍谷", lambda t: None)
        self.assertIn("outcome", g.llm.calls[-1]["schema"]["properties"])
        self.assertEqual(g.turns[-1]["result"]["verdict"], {"outcome": "部分成功", "why": "她半信半疑"})
        self.assertIn("AI 裁定：部分成功——她半信半疑", "\n".join(m["content"] for m in g.llm.streamed[-1]))
        g.llm.replies = [{"action": other, "target": "self", "outcome": "無需判定", "why": ""}]
        g.play("我隨口哼歌", lambda t: None)
        self.assertNotIn("verdict", g.turns[-1]["result"])
        g.scen.world["ai"] = {"verdict": False}
        g.llm.replies = [{"action": other, "target": "self"}]
        g.play("我隨口哼歌", lambda t: None)
        self.assertNotIn("outcome", g.llm.calls[-1]["schema"]["properties"])

    def test_aftermath_hooks_agendas_and_undo(self):
        g = Game(self.scen, FakeLLM(), self.cfg)
        self.assertIn("seed", g.state["director"])
        g.play("", lambda t: None, forced=self.look(g))
        g.llm.replies = [{"new_hook": "莉莉絲的信封上有龍爪印", "hook_progress": []}]
        out = g.after_turn(suggest=False)
        self.assertIn("新增伏筆 H1", out["notes"])
        sch = g.llm.calls[-1]["schema"]["properties"]
        self.assertIn("new_hook", sch)
        self.assertNotIn("hook_progress", sch)                                 # 還沒有伏筆時不問推進
        self.assertEqual(g.turns[-1]["state"]["hooks"][0]["text"], "莉莉絲的信封上有龍爪印")   # 也寫進最新快照
        self.assertTrue(g.turns[-1]["hooks_moved"])
        # 第二回合：莉莉絲連續兩回合在場、人物卡沒寫動機 → 請 AI 補；伏筆可以推進（但冷卻中不能新增）
        lily = next(c for c in g.state["npcs"] if g.state["npcs"][c]["name"] == "莉莉絲")
        g.play("", lambda t: None, forced=self.look(g))
        g.llm.replies = [{"new_hook": "又一條", "hook_progress": [{"id": "H1", "stage": "確認"}],
                          "agendas": [{"npc": lily, "want": "找到失散的族人", "hide": "她偷過王國的地圖", "next": "打聽北方的消息"}]}]
        out = g.after_turn(suggest=False)
        sch = g.llm.calls[-1]["schema"]["properties"]
        self.assertEqual(sch["new_hook"]["maxLength"], 0)                     # 冷卻中
        self.assertEqual(sch["agendas"]["items"]["properties"]["npc"]["enum"], [lily])
        self.assertEqual(g.state["agendas"][lily]["want"], "找到失散的族人")
        self.assertEqual(len(g.state["hooks"]), 1)
        msg = g._fit_budget(g.turns[-1], "", [])[-1]["content"]
        self.assertIn("莉莉絲：想要找到失散的族人", msg)
        self.assertIn("隱瞞她偷過王國的地圖", msg)
        g.undo()
        self.assertNotIn(lily, g.state.get("agendas", {}))
        self.assertEqual(len(g.state["hooks"]), 1)
        g.undo()
        self.assertEqual(g.state["hooks"], [])

    def test_director_card_goes_to_narrator(self):
        g = Game(self.scen, FakeLLM(), self.cfg)
        g.play("", lambda t: None, forced=self.look(g))
        for seed in range(100):
            g.state["director"].update(quiet=5, seed=seed)
            if director.decide(g.scen, g.state, director_events(g.scen, g.state)):
                break
        g.play("", lambda t: None, forced=self.look(g))
        pick = g.turns[-1]["director"]
        self.assertEqual(pick["kind"], "card")
        self.assertIn("【本回合的安排】", g.llm.streamed[-1][-1]["content"])
        self.assertIn(pick["text"], g.llm.streamed[-1][-1]["content"])
        self.assertEqual(g.state["director"]["quiet"], 0)
        self.assertEqual(g.state["director"]["last_event"], g.state["turn"])
        self.assertEqual(g.debug_state(g.turns[-1])["director"], pick)

    def test_act_until_and_report(self):
        sk = {"acts": [{"goal": "看清自己", "until": f"turn >= 1"}, {"goal": "第二幕"}, {"goal": "終幕"}],
              "twists": [{"text": "鏡子裡多了一個影子", "truth": "影子是龍", "act": 2}]}
        self.scen.meta["skeleton"] = sk
        g = Game(self.scen, FakeLLM(), self.cfg)
        self.assertEqual(g.state["hooks"][0]["act"], 2)                           # 開局就埋下預定轉折
        try:
            g.play("", lambda t: None, forced=self.look(g))
        finally:
            del self.scen.meta["skeleton"]
        self.assertEqual(g.state["act"], 2)
        self.assertTrue(g.turns[-1]["act_advanced"])
        g.llm.replies = [{"new_hook": "", "act_complete": True}]
        g.after_turn(suggest=False)
        self.assertIn("act_complete", g.llm.calls[-1]["schema"]["properties"])   # 第二幕沒寫 until：由整理回報
        self.assertEqual(g.state["act"], 3)

    def test_planning_in_background(self):
        llm = FakeLLM({"conflict": "龍", "goal": "封印", "acts": [{"goal": "一"}, {"goal": "二"}, {"goal": "三"}],
                       "twists": [{"text": "巴林的鐵砧有裂痕", "truth": "裂痕是龍爪", "act": 2, "refs": ["巴林"]}]})
        g = Game(self.scen, llm, self.cfg)
        g.start_planning()
        g.wait_memory()
        self.assertEqual(len(g.state["skeleton"]["acts"]), 3)
        self.assertEqual(g.initial_state["skeleton"], g.state["skeleton"])     # 撤回到開局也還在
        self.assertEqual(g.state["hooks"][0]["truth"], "裂痕是龍爪")
        g.play("", lambda t: None, forced=self.look(g))
        g.start_planning()                                                      # 已經開始玩：不再規劃
        self.assertIsNone(g._mem_thread)

    def test_manual_relay_block(self):
        g = Game(self.scen, FakeRelay("新伏筆：酒館地窖傳來敲門聲\n推進：無"), self.cfg)
        g.play("", lambda t: None, forced=self.look(g))
        self.assertIn("伏筆", g.llm.asked[-1])
        self.assertEqual(g.state["hooks"][0]["text"], "酒館地窖傳來敲門聲")
        self.assertEqual(g.turns[-1]["state"]["hooks"], g.state["hooks"])
        self.assertEqual(hooks.parse_relay("- 揭曉：H2、H3\n新伏筆：甲"), ("甲", [{"id": "H2", "stage": "揭曉"},
                                                                              {"id": "H3", "stage": "揭曉"}]))


class ProseTests(unittest.TestCase):
    def test_quotes(self):
        self.assertEqual(prose.fix_quotes('他說：“走吧。”她答：‘嗯’。"好" 與 "壞"'), "他說：「走吧。」她答：『嗯』。「好」 與 「壞」")
        fixer = prose.QuoteFixer()   # 串流逐字處理和整段一致
        self.assertEqual("".join(fixer(c) for c in '"甲""乙"'), prose.fix_quotes('"甲""乙"'))

    def test_repetition(self):
        a = "壁爐的火光映照著莉莉絲的臉龐，她輕輕放下酒杯，望向窗外的濃煙。"
        self.assertGreater(prose.repetition_rate(a, ["前一回合", a]), 0.9)
        self.assertLess(prose.repetition_rate("巴林把鐵鎚重重砸在鐵砧上，火星四濺。", [a]), 0.1)
        self.assertTrue(prose.should_rewrite(0.5, 0))
        self.assertFalse(prose.should_rewrite(0.5, prose.MAX_REWRITES))
        self.assertFalse(prose.should_rewrite(0.2, 0))


class NarrationQualityTests(unittest.TestCase):
    def setUp(self):
        self.cfg = appinfo.default_config()
        self.scen = load_scenario(_paths.DATA, SID)

    def look(self, g):
        a = next(a for a in g.scen.actions if a.get("builtin") == "look")
        return {"action": a["id"], "target": "self"}

    def test_player_narration_override(self):
        """0.13.0：玩家在遊戲裡改說書設定，只存和世界不同的欄位，系統 Prompt 下一回合就換；不能改的欄位與壞值被拒絕。"""
        from game_prompts import build_narrator_system
        from game_rules import InvalidAction
        from game_scenario import narration_settings
        g = Game(self.scen, None, self.cfg)
        ns = g.set_narration({"view": "omniscient", "preset": "noir", "backstage": True})
        self.assertEqual((ns["view"], ns["preset"]), ("omniscient", "noir"))
        self.assertIn("全知視角", build_narrator_system(g.scen, g.state))
        self.assertIn("冷硬派", build_narrator_system(g.scen, g.state))
        self.assertEqual(narration_settings(g.scen)["view"], "limited")   # 世界本身不變
        base = narration_settings(g.scen)
        g.set_narration({"view": base["view"]})
        self.assertNotIn("view", g.state["narration"])                     # 改回世界的值就不存
        g.set_narration({"person": "first"})                                 # 0.13.1：人稱也能改
        self.assertIn("第一人稱", build_narrator_system(g.scen, g.state))
        for bad in ({"person": "fourth"}, {"style": "x"}, {"view": "x"}, {"preset": "沒有"}, {"backstage": "yes"}, []):
            with self.assertRaises(InvalidAction):
                g.set_narration(bad)

    def test_rewrite_when_repetitive(self):
        g = Game(self.scen, FakeLLM(), self.cfg)
        same = "壁爐的火光映照著莉莉絲的臉龐，她輕輕放下酒杯，望向窗外的濃煙，沒有說話。"
        g.llm.stories = [same]
        g.play("", lambda t: None, forced=self.look(g))
        g.llm.stories = [same, same, "巴林把鐵鎚重重砸在鐵砧上，火星四濺，“誰在外面？”"]
        events, shown = [], []
        rec = g.play("", shown.append, forced=self.look(g), on_event=events.append)
        self.assertEqual([e["attempt"] for e in events], [1, 2])
        self.assertEqual(len(rec["rewrites"]), 2)
        self.assertEqual(rec["narration"], "巴林把鐵鎚重重砸在鐵砧上，火星四濺，「誰在外面？」")
        self.assertIn("「誰在外面？」", "".join(shown))                        # 串流時就轉好引號
        base = g.llm.temps[1]
        self.assertAlmostEqual(g.llm.temps[3] - base, 2 * prose.REWRITE_TEMP_STEP, places=2)

    def test_view_rule(self):
        from game_prompts import build_narrator_system
        g = Game(self.scen, None, self.cfg)
        self.assertIn("限知視角", build_narrator_system(g.scen, g.state))
        g.scen.world["narration"] = {"view": "omniscient", "preset": "noir", "style": "多寫雨"}
        text = build_narrator_system(g.scen, g.state)
        self.assertIn("全知視角", text)
        self.assertIn("冷硬派黑色小說", text)
        self.assertIn("多寫雨", text)

    def test_backstage_every_three_turns(self):
        self.scen.world["narration"] = {"view": "omniscient"}
        g = Game(self.scen, FakeLLM(), self.cfg)
        for i in range(3):
            g.play("", lambda t: None, forced=self.look(g))
            out = g.after_turn(suggest=False)
            self.assertEqual("backstage" in out, i == 2, i)
        bs = g.turns[-1]["backstage"]
        self.assertEqual(bs["text"], "他把信紙湊近燭火，低聲說：「時候快到了。」")
        from game_state import present_npcs
        self.assertNotIn(bs["npc"], present_npcs(g.state))
        self.assertNotIn("信紙", g.turns[-1]["narration"])                      # 不寫進正文
        self.scen.world["narration"] = {"view": "omniscient", "backstage": False}
        for _ in range(3):
            g.play("", lambda t: None, forced=self.look(g))
            self.assertNotIn("backstage", g.after_turn(suggest=False))


class HeavyIntentTests(unittest.TestCase):
    def setUp(self):
        self.cfg = appinfo.default_config()
        self.scen = load_scenario(_paths.DATA, SID)
        self.give = next(a["id"] for a in self.scen.actions if a.get("builtin") == "give")

    def test_confirm_needed_without_keyword(self):
        from game_heavy import ConfirmNeeded
        g = Game(self.scen, FakeLLM(), self.cfg)
        coin = "offer:莉莉絲.金幣"
        g.llm.replies = [{"action": self.give, "target": coin}]
        before = json.dumps(g.state, sort_keys=True, ensure_ascii=False)
        with self.assertRaises(ConfirmNeeded) as cm:
            g.play("莉莉絲，妳覺得這枚金幣是哪裡鑄的？", lambda t: None)
        self.assertTrue(cm.exception.label.startswith("贈送："), cm.exception.label)
        self.assertEqual(cm.exception.intent["target"], coin)
        self.assertEqual(json.dumps(g.state, sort_keys=True, ensure_ascii=False), before)   # 回合不成立
        self.assertEqual(len(g.turns), 1)
        # 有關鍵字就直接執行
        g.llm.replies = [{"action": self.give, "target": coin}]
        rec = g.play("這枚金幣送給妳", lambda t: None)
        self.assertEqual(rec["result"]["action"], self.give)
        # 點選（forced）不檢查；對話模式不送出重行動的候選
        g.undo()
        rec = g.play("（贈送）", lambda t: None, forced={"action": self.give, "target": coin})
        self.assertEqual(rec["result"]["action"], self.give)

    def test_say_mode_excludes_heavy(self):
        from game_prompts import build_intent_request
        g = Game(self.scen, None, self.cfg)
        _, _, options = build_intent_request(g.scen, g.state, "妳好", "", mode="say")
        self.assertNotIn(self.give, options)
        _, _, options = build_intent_request(g.scen, g.state, "妳好", "", mode="act")
        self.assertIn(self.give, options)


if __name__ == "__main__":
    unittest.main()


class WorkshopAssistTests(unittest.TestCase):
    """0.13.0 工坊的 AI 輔助：補齊空白（數值夾在範圍內、選項要在清單裡）、亂數名稱（不重複）、潤飾（只留真的有改的）。"""

    def setUp(self):
        self.scen = load_scenario(_paths.DATA, SID)

    def test_fill_blanks(self):
        import game_generate as gen
        fields = [{"key": "brief", "label": "一行簡介", "type": "text"},
                  {"key": "attrs.力量", "label": "力量", "type": "int", "min": 20, "max": 80},
                  {"key": "on_defeat", "label": "戰敗時", "type": "choice", "options": [["flee", "逃走"], ["captured", "被俘"]]},
                  {"key": "agenda.want", "label": "想要", "type": "long"},
                  {"key": "壞的", "type": "不認得"}]
        llm = FakeLLM({"brief": "沉默的獵人", "attrs.力量": 999, "on_defeat": "die", "agenda.want": ""})
        out = gen.fill_blanks(llm, self.scen, "人物", fields, "名稱：獵人")
        self.assertEqual(out["values"], {"brief": "沉默的獵人", "attrs.力量": 80})   # 夾在範圍內；不在清單的選項、空字串丟掉
        schema = llm.calls[0]["schema"]
        self.assertEqual(schema["properties"]["on_defeat"]["enum"], ["flee", "captured"])
        self.assertNotIn("壞的", schema["properties"])
        self.assertIn("參考範圍 20～80", llm.calls[0]["msgs"][1]["content"])
        with self.assertRaises(gen.GenerateError):
            gen.fill_blanks(FakeLLM(), self.scen, "人物", [])
        with self.assertRaises(gen.GenerateError):
            gen.fill_blanks(None, self.scen, "人物", fields)

    def test_names_and_polish(self):
        import game_generate as gen
        llm = FakeLLM({"names": ["巴林", "灰燼行者", "灰燼行者", "霜語"]})
        self.assertEqual(gen.random_names(llm, self.scen, "人物", 4)["names"], ["灰燼行者", "霜語"])   # 已經有的名稱、重複的拿掉
        texts = {"desc": {"label": "描述", "text": "他拿起手機看了看时间。"}, "brief": {"label": "簡介", "text": "老鐵匠"}}
        llm = FakeLLM({"fixes": [{"key": "desc", "after": "他抬頭看了看天色。", "reason": "現代用語、簡體字"},
                                 {"key": "brief", "after": "老鐵匠", "reason": "沒改"},
                                 {"key": "不存在", "after": "x", "reason": ""}]})
        out = gen.polish(llm, self.scen, "人物", texts)
        self.assertEqual([(f["key"], f["before"], f["after"]) for f in out["fixes"]],
                         [("desc", "他拿起手機看了看时间。", "他抬頭看了看天色。")])
        with self.assertRaises(gen.GenerateError):
            gen.assist(llm, self.scen, {"op": "不認得"})
