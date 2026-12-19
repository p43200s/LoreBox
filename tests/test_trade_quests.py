"""NPC 持有物品、贈送、搜刮（game_trade）、AI 提議的物品轉移（game_transfer），以及任務（game_quests）。不需要模型。"""
import json
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # 用 -I 執行時也找得到 _paths
import _paths  # noqa: E402
import game_quests as quests  # noqa: E402
import game_trade as trade  # noqa: E402
import game_transfer as transfer  # noqa: E402
from game_expr import evaluate  # noqa: E402
from game_rules import apply_effects, find_action, option_name, resolve, target_options  # noqa: E402
from game_scenario import load_scenario  # noqa: E402
from game_state import build_ctx, new_state, refresh_npc_locations  # noqa: E402

SID = _paths.SID
W = _paths.WORLD
SURE = {"dc": 2, "crit": "none", "fumble": "none"}     # 2d6 一定成功
NEVER = {"dc": 13, "crit": "none", "fumble": "none"}   # 2d6 一定失敗


def edit(data, name: str, fn) -> None:
    p = data / "worlds" / W / name
    obj = json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
    obj = fn(obj) or obj
    p.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")


def write(data, name: str, obj) -> None:
    (data / "worlds" / W / name).write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")


def setup_trade(data) -> None:
    edit(data, "chr_巴林.json", lambda c: c.update(
        inventory={"龍鱗礦石": 1, "治療藥水": 2},
        on_give=[{"items": ["屠龍聖劍"], "effects": {"npc.信任": 30}, "fact": "{npc.name}感激地收下了聖劍"}]))


class Base(unittest.TestCase):
    def setUp(self):
        self.data = _paths.copy_data(self)
        setup_trade(self.data)
        self.extra_setup()
        self.scen = load_scenario(self.data, SID)
        self.st = new_state(self.scen)
        self.rng = random.Random(3)
        self.bring("巴林")

    def extra_setup(self):
        pass

    def bring(self, npc):
        self.st["npcs"][npc]["override"] = {"location": self.st["location"], "until": "leave"}
        refresh_npc_locations(self.scen, self.st)

    def opts(self, action):
        return target_options(self.scen, self.st, find_action(self.scen, self.st, action))

    def act(self, action, target="self"):
        return resolve(self.scen, self.st, action, target, self.rng)

    def rel(self, npc):
        return self.st["rel"][npc][self.st["player"]["id"]]["信任"]


class TradeTests(Base):
    def test_no_shop_builtins(self):
        """0.14.0：拿掉購買、出售、索取、偷竊。"""
        self.assertFalse({a.get("builtin") for a in self.scen.actions} & {"buy", "sell", "ask", "steal"})

    def test_give_and_on_give(self):
        self.st["inv"]["屠龍聖劍"] = 1
        before = self.rel("巴林")
        r = self.act("贈送", "offer:巴林.屠龍聖劍")
        self.assertEqual(self.rel("巴林"), before + 30)
        self.assertIn("巴林感激地收下了聖劍", r["facts"])
        self.assertEqual(self.st["npcs"]["巴林"]["inv"]["屠龍聖劍"], 1)
        self.assertEqual(self.st["focus"], ["巴林"])
        before = self.rel("巴林")
        self.act("贈送", "offer:巴林.治療藥水")                      # on_give 限定了物品
        self.assertEqual(self.rel("巴林"), before)

    def test_npc_inventory_expression_and_effect(self):
        ctx = build_ctx(self.scen, self.st, "巴林")
        self.assertEqual(evaluate("npc.inv.龍鱗礦石", ctx), 1)
        self.assertEqual(evaluate("npcs.巴林.inv.聖水", ctx), 0)
        apply_effects(self.scen, self.st, ctx, {"npcs.巴林.inv.龍鱗礦石": -1, "npc.inv.聖水": 2}, self.rng, [], "測試")
        self.assertEqual(self.st["npcs"]["巴林"]["inv"], {"治療藥水": 2, "聖水": 2})

    def test_loot(self):
        self.assertEqual(self.opts("搜刮"), [])
        self.st["npcs"]["巴林"]["inv"] = {"龍鱗礦石": 1, "聖水": 2}
        trade.npc_died(self.scen, self.st, "巴林")
        self.assertEqual(self.st["npcs"]["巴林"]["inv"], {})
        r = self.act("搜刮", "here")
        self.assertEqual((self.st["inv"]["龍鱗礦石"], self.st["inv"]["聖水"]), (1, 2))
        self.assertTrue(any("搜刮了" in f for f in r["facts"]))
        self.assertEqual(self.opts("搜刮"), [])                       # 一次全拿


class TransferTests(Base):
    """0.14.0：回合後整理提議的物品轉移，程式檢查後套用。"""

    def xfer(self, *rows):
        return transfer.apply(self.scen, self.st, [dict(zip(("item", "qty", "from", "to"), r)) for r in rows])

    def test_buy_with_two_rows(self):
        gold = self.st["inv"]["金幣"]
        done, rej = self.xfer(("金幣", 10, "player", "巴林"), ("治療藥水", 1, "巴林", "player"))
        self.assertEqual(rej, [])
        self.assertEqual(len(done), 2)
        self.assertEqual(self.st["inv"]["金幣"], gold - 10)
        self.assertEqual(self.st["npcs"]["巴林"]["inv"]["金幣"], 10)
        self.assertEqual(self.st["npcs"]["巴林"]["inv"]["治療藥水"], 1)

    def test_rejects(self):
        gold = self.st["inv"]["金幣"]
        done, rej = self.xfer(("金幣", gold + 1, "player", "巴林"),      # 錢不夠
                              ("聖水", 1, "巴林", "player"),             # 對方沒有
                              ("治療藥水", 1, "none", "player"),         # 不能憑空拿到
                              ("治療藥水", 1, "伊格尼斯", "player"),     # 不在場
                              ("治療藥水", 99, "巴林", "player"))        # 超過上限
        self.assertEqual(done, [])
        self.assertEqual(len(rej), 5)
        self.assertEqual(self.st["inv"]["金幣"], gold)

    def test_give_triggers_on_give_and_none(self):
        self.st["inv"]["屠龍聖劍"] = 1
        before = self.rel("巴林")
        done, _ = self.xfer(("屠龍聖劍", 1, "player", "巴林"))
        self.assertEqual(self.rel("巴林"), before + 30)
        self.assertIn("感激", done[0]["text"])
        done, _ = self.xfer(("金幣", 1, "player", "none"))                # 用掉、給無名的人
        self.assertEqual(len(done), 1)

    def test_disabled_and_holdings(self):
        self.assertTrue(transfer.enabled(self.scen))
        text = transfer.holdings_text(self.scen, self.st)
        self.assertIn("巴林：", text)
        self.assertIn("治療藥水×2", text)
        self.scen.world["ai"] = {"items": 0}
        self.assertFalse(transfer.enabled(self.scen))

    def test_relay_block(self):
        rows = transfer.parse_relay(self.scen, self.st, "主角 → 巴林：金幣×3\n巴林 → 主角：治療藥水\n亂寫的一行")
        self.assertEqual(rows, [{"item": "金幣", "qty": 3, "from": "player", "to": "巴林"},
                                {"item": "治療藥水", "qty": 1, "from": "巴林", "to": "player"}])


class LootTableTests(Base):
    def extra_setup(self):
        edit(self.data, "enemies.json", lambda en: [dict(e, loot=[{"item": "聖水", "count": 2},
                                                                  {"item": "金幣", "chance": 0.000001}]) for e in en])

    def test_foe_loot(self):
        enemy = next(iter(self.scen.enemies))
        trade.foe_died(self.scen, self.st, {"enemy": enemy}, random.Random(1))
        self.assertEqual(trade.drops_here(self.st), {"聖水": 2})


QUESTS = [
    {"name": "送礦石", "desc": "把礦石交給巴林", "giver": "巴林", "deadline": {"time": 8},
     "stages": [{"type": "talk", "npc": "巴林"},
                {"type": "deliver", "item": "龍鱗礦石", "npc": "巴林"},
                {"type": "reach", "location": "村莊廣場", "fact": "{player.name}來到了廣場"}],
     "effects": {"inv.金幣": 50}, "fact": "巴林付了酬勞"},
    {"name": "討伐", "hidden": True, "start": False, "stages": [{"type": "defeat", "enemy": "火蜥蜴", "count": 2}]},
    {"name": "限時", "start": "flags.開工", "deadline": {"time": 4},
     "stages": [{"type": "custom", "when": "flags.完工", "text": "把東西做完"}],
     "fail_effects": {"flags.搞砸": True}},
    {"name": "交心", "start": False, "stages": [{"type": "relation", "npc": "巴林", "stat": "信任", "tier": "信賴"},
                                               {"type": "time", "slot": "深夜"}]},
]


class QuestTests(Base):
    def extra_setup(self):
        write(self.data, "quests.json", QUESTS)
        edit(self.data, "actions.json", lambda a: a + [
            {"name": "接委託", "target": "here", "time": 0, "effects": {"quests.討伐": "start", "quests.交心": "start"}},
            {"name": "開工", "target": "here", "time": 0, "effects": {"flags.開工": True}},
            {"name": "放棄交心", "target": "here", "time": 0, "effects": {"quests.交心": "fail"}}])

    def status(self, qid):
        return self.st["quests"][qid]["status"]

    def test_stages_in_order(self):
        self.assertEqual(self.status("送礦石"), "active")
        self.assertEqual(self.status("討伐"), "pending")
        view = {q["id"]: q for q in quests.visible(self.scen, self.st)}
        self.assertNotIn("討伐", view)                                 # 隱藏：接下之前看不到
        self.assertNotIn("限時", view)                                 # 條件還沒成立、也不是委託（0.13.0）
        self.assertEqual([s["text"] for s in view["送礦石"]["stages"]], ["和巴林談談"])   # 後面的階段不顯示
        self.assertIn("目前目標：和巴林談談", quests.narrator_text(self.scen, self.st))
        r = self.act("其他", "npc:巴林")
        self.assertEqual(self.st["quests"]["送礦石"]["stage"], 1)
        self.assertTrue(any("下一步：把龍鱗礦石交給巴林" in f for f in r["facts"]))
        self.st["inv"]["龍鱗礦石"] = 1
        self.act("贈送", "offer:巴林.龍鱗礦石")
        self.assertEqual(self.st["quests"]["送礦石"]["stage"], 2)
        gold = self.st["inv"]["金幣"]
        r = self.act("前往", "exit:村莊廣場")
        self.assertEqual(self.status("送礦石"), "done")
        self.assertEqual(self.st["inv"]["金幣"], gold + 50)
        self.assertIn("巴林付了酬勞", r["facts"])
        self.assertIn("巴林付了酬勞", [c["text"] for c in self.st["chronicle"]])
        self.assertEqual(evaluate("quests.送礦石.status", build_ctx(self.scen, self.st)), "done")

    def test_effect_start_and_defeat_count(self):
        r = self.act("接委託", "here")
        self.assertEqual(self.status("討伐"), "active")
        self.assertTrue(any("接下了任務「討伐」" in f for f in r["facts"]))
        quests.add_kill(self.st, "火蜥蜴")
        self.act("等待", "here")
        self.assertEqual(self.status("討伐"), "active")
        quests.add_kill(self.st, "火蜥蜴")
        self.act("等待", "here")
        self.assertEqual(self.status("討伐"), "done")

    def test_expression_start_deadline_warning_and_fail(self):
        self.act("開工", "here")
        self.assertEqual(self.status("限時"), "active")
        facts = []
        for _ in range(4):
            facts += self.act("等待", "here")["facts"]
        self.assertTrue(any("期限快到了" in f for f in facts))
        self.assertEqual(self.status("限時"), "failed")
        self.assertTrue(self.st["flags"]["搞砸"])
        self.assertTrue(any("任務「限時」失敗了（期限已過）" in f for f in facts))

    def test_relation_and_time_stages(self):
        self.act("接委託", "here")
        self.st["rel"]["巴林"][self.st["player"]["id"]]["信任"] = 60
        self.act("等待", "here")
        self.assertEqual(self.st["quests"]["交心"]["stage"], 1)
        r = self.act("等待", "slot:深夜")
        self.assertEqual(self.status("交心"), "done")
        self.assertTrue(any("任務「交心」完成了" in f for f in r["facts"]))

    def test_abandon(self):
        quests.abandon(self.scen, self.st, "送礦石")
        self.assertTrue(quests.visible(self.scen, self.st)[0]["abandoning"])
        r = self.act("等待", "here")
        self.assertEqual(self.status("送礦石"), "failed")
        self.assertTrue(any("放棄了任務「送礦石」" in f for f in r["facts"]))
        with self.assertRaises(ValueError):
            quests.abandon(self.scen, self.st, "討伐")                 # 還沒接下

    def test_fail_effect(self):
        self.act("接委託", "here")
        self.act("放棄交心", "here")
        self.assertEqual(self.status("交心"), "failed")


class QuestValidationTests(unittest.TestCase):
    def test_errors_and_lenient(self):
        data = _paths.copy_data(self)
        setup_trade(data)
        write(data, "quests.json", [
            {"name": "壞任務", "stages": [{"type": "reach"}, {"type": "飛"}, {"type": "custom"},
                                          {"type": "relation", "npc": "巴林", "stat": "信任", "tier": "摯友"},
                                          {"type": "defeat", "enemy": "火蜥蜴", "npc": "巴林"}],
             "deadline": {"days": 3}},
            {"name": "好任務", "stages": [{"type": "talk", "npc": "巴林"}]}])
        with self.assertRaises(ValueError) as cm:
            load_scenario(data, SID)
        err = str(cm.exception)
        for msg in ("到達地點要寫 location", "type 必須是", "自訂條件的階段要寫 when", "沒有分級「摯友」",
                    "enemy（敵人範本）或 npc（具名人物）其中一個", "deadline（期限）"):
            self.assertIn(msg, err)
        scen = load_scenario(data, SID, strict=False)
        self.assertIn("好任務", [q["id"] for q in scen.quests])
        self.assertNotIn("壞任務", [q["id"] for q in scen.quests])
        self.assertTrue(any("壞任務" in n for n in scen.disabled))

    def test_ai_and_inventory_errors(self):
        data = _paths.copy_data(self)
        edit(data, "world.json", lambda w: w.update(ai={"items": -1, "verdict": "yes", "foo": 1}))
        edit(data, "chr_巴林.json", lambda c: c.update(inventory={"龍鱗": 1}))
        with self.assertRaises(ValueError) as cm:
            load_scenario(data, SID)
        err = str(cm.exception)
        for msg in ("ai.items", "ai.verdict", "inventory：沒有物品「龍鱗」"):
            self.assertIn(msg, err)


class AdjustTests(Base):
    """0.14.0：敘事數值（game_adjust）的上限、手動拋接的【數值】區塊與格式檢查。"""

    def test_step_and_open_stats(self):
        import game_adjust as adjust
        self.assertEqual(adjust.step_of({"min": -50, "max": 100, "ai": True}), 15)
        self.assertEqual(adjust.step_of({"min": 0, "max": 100, "ai": {"step": 4}}), 4)
        self.assertEqual(adjust.step_of({"min": 0, "max": 100}), 0)
        self.assertEqual(adjust.step_of({"type": "tag", "options": [{"name": "a"}], "ai": True}), 0)
        self.assertEqual(list(adjust.open_stats(self.scen)), ["信任"])

    def test_parse_relay_and_apply(self):
        import game_adjust as adjust
        rows = adjust.parse_relay(self.scen, self.st, "巴林→主角：信任 +3（被逗笑了）\n亂寫的一行\n巴林：力氣 +2")
        self.assertEqual(rows, [{"who": "巴林", "stat": "信任", "toward": "player", "delta": 3, "why": "被逗笑了"}])
        before = self.rel("巴林")
        done, rej, deltas = adjust.apply(self.scen, self.st, rows)
        self.assertEqual(self.rel("巴林"), before + 3)
        self.assertEqual(done[0]["text"], "巴林對" + self.st["player"]["name"] + "的信任 +3（被逗笑了）")
        self.assertEqual(rej, [])

    def test_ai_stat_errors(self):
        data = _paths.copy_data(self)

        def bad(w):
            w["sheet"]["relation"][0]["ai"] = {"step": 0}
            w["sheet"]["attrs"][0]["ai"] = "yes"
            next(x for x in w["sheet"]["status"] if x.get("type") == "tag")["ai"] = True
        edit(data, "world.json", bad)
        with self.assertRaises(ValueError) as cm:
            load_scenario(data, SID)
        err = str(cm.exception)
        for msg in ("ai.step", "ai（AI 可依劇情調整）", "標籤型狀態不能開放 AI 調整"):
            self.assertIn(msg, err)


class SampleWorldContentTests(unittest.TestCase):
    """範例世界本身的任務、贈禮實際走一遍（不改世界）。"""

    def setUp(self):
        self.scen = load_scenario(_paths.DATA, SID)
        self.st = new_state(self.scen, rng=random.Random(1))
        self.rng = random.Random(3)

    def builtin(self, b):
        return next(a["id"] for a in self.scen.actions if a.get("builtin") == b)

    def go_forge(self):
        self.st["location"] = "黑鐵鍛造坊"
        refresh_npc_locations(self.scen, self.st)

    def test_main_quest_active_and_offers(self):
        vis = {q["id"]: q for q in quests.visible(self.scen, self.st)}
        self.assertEqual(self.st["quests"]["集結勇士"]["status"], "active")
        drink = quests.by_id(self.scen)["巴林的酒"]
        self.assertTrue(quests.offerable(self.scen, self.st, drink))
        self.assertEqual(quests.where_offered(self.scen, self.st, drink), [])   # 0.13.0：要到委託人巴林那裡才接得到
        self.assertNotIn("巴林的酒", vis)
        with self.assertRaises(ValueError):
            quests.accept(self.scen, self.st, "巴林的酒")
        self.assertNotIn("龍鱗之劍", vis)                                        # 隱藏：拿到礦石前看不到
        board = {o["id"]: o for o in quests.offers(self.scen, self.st)}          # 0.13.0：酒館的懸賞令是布告欄
        self.assertEqual(board["打聽龍的弱點"]["where"], ["object:巨龍懸賞令"])
        self.go_forge()
        self.assertEqual(quests.where_offered(self.scen, self.st, drink), ["npc:巴林"])
        off = {o["id"]: o for o in quests.offers(self.scen, self.st)}
        self.assertEqual(off["巴林的酒"]["where"], ["npc:巴林"])
        self.assertFalse(off["巴林的酒"]["accepting"])
        quests.accept(self.scen, self.st, "巴林的酒")   # 接下中：任務面板列出（可以取消），offers 標 accepting
        self.assertTrue({o["id"]: o for o in quests.offers(self.scen, self.st)}["巴林的酒"]["accepting"])
        self.assertTrue({q["id"]: q for q in quests.visible(self.scen, self.st)}["巴林的酒"]["accepting"])

    def test_forge_inventory_and_drink_quest(self):
        st, scen = self.st, self.scen
        self.go_forge()
        self.assertEqual(st["npcs"]["巴林"]["inv"].get("精鋼長劍"), 1)                # 0.14.0：商店改成身上的物品
        quests.accept(scen, st, "巴林的酒")
        st["inv"]["矮人烈酒"] = 2
        trust = st["rel"]["巴林"]["亞瑟"]["信任"]
        res = resolve(scen, st, self.builtin("give"), "offer:巴林.矮人烈酒", self.rng)
        self.assertEqual(st["rel"]["巴林"]["亞瑟"]["信任"], trust + 8)
        self.assertEqual(st["quests"]["巴林的酒"]["status"], "active")           # 接下的那一回合交付不算
        resolve(scen, st, self.builtin("give"), "offer:巴林.矮人烈酒", self.rng)
        self.assertEqual(st["quests"]["巴林的酒"]["status"], "done")
        self.assertEqual(st["inv"]["治療藥水"], 2)
        self.assertTrue(res["facts"])

    def test_lilith_gift_and_amulet(self):
        st, scen = self.st, self.scen
        st["rel"]["莉莉絲"]["亞瑟"]["信任"] = 40
        st["player"]["status"]["異常狀態"] = "龍炎灼傷"
        res = resolve(scen, st, self.builtin("look"), "self", self.rng)    # 等待的話莉莉絲正午就走了
        self.assertEqual(st["inv"]["精靈護符"], 1)
        self.assertTrue(any("護符" in f for f in res["facts"]))
        resolve(scen, st, self.builtin("use"), "item:精靈護符", self.rng)
        self.assertEqual(st["player"]["status"]["異常狀態"], "正常")
        self.assertEqual(st["inv"].get("精靈護符", 0), 0)

    def test_ore_reveals_sword_quest(self):
        self.st["inv"]["龍鱗礦石"] = 1
        resolve(self.scen, self.st, "等待", "here", self.rng)
        self.assertEqual(self.st["quests"]["龍鱗之劍"]["status"], "active")


if __name__ == "__main__":
    unittest.main()
