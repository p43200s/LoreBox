"""NPC 持有物品、商店與交易、搜刮（game_trade），以及任務（game_quests）。不需要模型。"""
import json
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # 用 -I 執行時也找得到 _paths
import _paths  # noqa: E402
import game_quests as quests  # noqa: E402
import game_trade as trade  # noqa: E402
from game_expr import evaluate  # noqa: E402
from game_rules import apply_effects, find_action, option_name, resolve, target_options  # noqa: E402
from game_scenario import default_dc, load_scenario  # noqa: E402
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


def setup_trade(data, ask=None, steal=None) -> None:
    edit(data, "world.json", lambda w: w.update(trade={"currency": "金幣"}))
    edit(data, "items.json", lambda items: [dict(it, value=40) if it["name"] == "寒冰卷軸" else it for it in items])
    edit(data, "chr_巴林.json", lambda c: c.update(
        inventory={"龍鱗礦石": 1},
        shop=[{"item": "治療藥水", "price": 10, "stock": 2}, {"item": "聖水", "price": "5 * 2"}],
        on_give=[{"items": ["屠龍聖劍"], "effects": {"npc.信任": 30}, "fact": "{npc.name}感激地收下了聖劍"}]))
    extra = []
    if ask is not None:
        extra.append({"name": "索取", "check": ask})
    if steal is not None:
        extra.append({"name": "偷竊", "check": steal})
    if extra:
        edit(data, "actions.json", lambda a: a + extra)


class Base(unittest.TestCase):
    ask = steal = None

    def setUp(self):
        self.data = _paths.copy_data(self)
        setup_trade(self.data, self.ask, self.steal)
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
    def test_buy(self):
        self.assertIn("ware:巴林.治療藥水", self.opts("購買"))
        self.assertEqual(option_name(self.scen, self.st, find_action(self.scen, self.st, "購買"), "ware:巴林.聖水"),
                         "巴林的聖水（10 金幣）")   # 售價可以是運算式
        r = self.act("購買", "ware:巴林.治療藥水")
        self.assertEqual(self.st["inv"]["金幣"], 30)
        self.assertEqual(self.st["inv"]["治療藥水"], 2)
        self.assertEqual(self.st["npcs"]["巴林"]["stock"]["治療藥水"], 1)
        self.assertTrue(any("買下了治療藥水" in f for f in r["facts"]))
        self.act("購買", "ware:巴林.治療藥水")
        self.assertNotIn("ware:巴林.治療藥水", self.opts("購買"))   # 賣完了
        self.st["inv"]["金幣"] = 5
        self.assertEqual(self.opts("購買"), [])                       # 買不起

    def test_sell_only_to_shops(self):
        self.st["inv"]["寒冰卷軸"] = 1
        opts = self.opts("出售")
        self.assertIn("offer:巴林.寒冰卷軸", opts)                    # value 40 × 0.5
        self.assertNotIn("offer:巴林.金幣", opts)                     # 貨幣不能賣
        self.assertFalse(any(o.startswith("offer:莉莉絲.") for o in opts))   # 沒開店的人不收
        self.act("出售", "offer:巴林.寒冰卷軸")
        self.assertEqual(self.st["inv"]["金幣"], 60)
        self.assertNotIn("寒冰卷軸", self.st["inv"])
        self.assertEqual(self.st["npcs"]["巴林"]["inv"]["寒冰卷軸"], 1)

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
        self.assertEqual(self.st["npcs"]["巴林"]["inv"], {"聖水": 2})

    def test_default_checks(self):
        for b, chance in (("索取", 0.6), ("偷竊", 0.45)):
            self.assertEqual(self.scen.action(b)["check"], {"dc": default_dc("2d6", chance)})
        self.assertEqual(default_dc("2d6", 0.6), 7)

    def test_loot(self):
        self.assertEqual(self.opts("搜刮"), [])
        self.st["npcs"]["巴林"]["inv"] = {"龍鱗礦石": 1, "聖水": 2}
        trade.npc_died(self.scen, self.st, "巴林")
        self.assertEqual(self.st["npcs"]["巴林"]["inv"], {})
        r = self.act("搜刮", "here")
        self.assertEqual((self.st["inv"]["龍鱗礦石"], self.st["inv"]["聖水"]), (1, 2))
        self.assertTrue(any("搜刮了" in f for f in r["facts"]))
        self.assertEqual(self.opts("搜刮"), [])                       # 一次全拿


class AskStealSuccessTests(Base):
    ask, steal = SURE, SURE

    def test_ask_and_steal(self):
        self.assertIn("ware:巴林.龍鱗礦石", self.opts("索取"))
        self.act("索取", "ware:巴林.龍鱗礦石")
        self.assertEqual(self.st["inv"]["龍鱗礦石"], 1)
        self.st["npcs"]["巴林"]["inv"]["聖水"] = 1
        before = self.rel("巴林")
        r = self.act("偷竊", "ware:巴林.聖水")
        self.assertEqual(self.st["inv"]["聖水"], 1)
        self.assertEqual(self.rel("巴林"), before)
        self.assertTrue(any("沒有察覺" in f for f in r["facts"]))


class AskStealFailureTests(Base):
    ask, steal = NEVER, NEVER

    def test_failures(self):
        r = self.act("索取", "ware:巴林.龍鱗礦石")
        self.assertTrue(any("拒絕" in f for f in r["facts"]))
        before = self.rel("巴林")
        r = self.act("偷竊", "ware:巴林.龍鱗礦石")
        self.assertEqual(self.st["npcs"]["巴林"]["inv"]["龍鱗礦石"], 1)
        self.assertEqual(self.rel("巴林"), max(-50, before - 30))    # 預設：全距 150 的 20%
        self.assertTrue(any("當場發現" in f for f in r["facts"]))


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

    def test_trade_format_errors(self):
        data = _paths.copy_data(self)
        edit(data, "world.json", lambda w: w.update(trade={"currency": "鑽石", "sell_ratio": 2}))
        edit(data, "chr_巴林.json", lambda c: c.update(shop=[{"item": "屠龍聖劍"}], inventory={"龍鱗": 1}))
        with self.assertRaises(ValueError) as cm:
            load_scenario(data, SID)
        err = str(cm.exception)
        for msg in ("trade.currency：沒有物品「鑽石」", "sell_ratio", "也沒有 value", "inventory：沒有物品「龍鱗」"):
            self.assertIn(msg, err)


class SampleWorldContentTests(unittest.TestCase):
    """範例世界本身的任務、商店、贈禮實際走一遍（不改世界）。"""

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

    def test_forge_shop_and_drink_quest(self):
        st, scen = self.st, self.scen
        self.go_forge()
        buy = self.builtin("buy")
        st["inv"]["金幣"] = 20
        opts = target_options(scen, st, find_action(scen, st, buy))
        self.assertIn("ware:巴林.治療藥水", opts)
        self.assertNotIn("ware:巴林.精鋼長劍", opts)                              # 買不起的不列
        self.assertEqual(trade.buy_price(scen, st, "巴林", scen.characters["巴林"]["shop"][0]), 34)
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

    def test_buy_sword_when_trusted(self):
        st, scen = self.st, self.scen
        self.go_forge()
        st["inv"]["金幣"] = 40
        st["rel"]["巴林"]["亞瑟"]["信任"] = 50                                   # 熟客價 30
        resolve(scen, st, self.builtin("buy"), "ware:巴林.精鋼長劍", self.rng)
        self.assertEqual((st["inv"]["精鋼長劍"], st["inv"]["金幣"]), (1, 10))
        self.assertNotIn("ware:巴林.精鋼長劍", target_options(scen, st, find_action(scen, st, self.builtin("buy"))))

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
