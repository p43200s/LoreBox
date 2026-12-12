"""戰鬥：生成雜兵、敵我分邊、主角出招、同行者與敵方自動出手、指揮、掩護與撤退、瀕死與死亡、位階差、戰鬥結束。不需要模型。"""
import json
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # 用 -I 執行時也找得到 _paths
import _paths  # noqa: E402
import game_combat as combat  # noqa: E402
from game_expr import evaluate  # noqa: E402
from game_rules import DEATH_ENDING, EXIT_ACTION_ID, available_actions, resolve, target_options  # noqa: E402
from game_scenario import load_scenario  # noqa: E402
from game_state import build_ctx, join_party, new_state, present_npcs  # noqa: E402
from game_rules import find_action  # noqa: E402

SID = _paths.SID
W = _paths.WORLD
P, ALLY = "亞瑟", "莉莉絲"


def edit(data, name: str, fn) -> None:
    p = data / "worlds" / W / name
    obj = json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
    obj = fn(obj) or obj
    p.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")


def setup_world(data, **combat_extra):
    """赤焰龍谷的戰鬥設定換成測試用的：招式都一定命中、傷害固定，結果不靠骰子；
    拿掉紅龍的招式與火蜥蜴來援，只測雜兵。"""
    def world(w):
        w["combat"] = {"mode": "龍巢決戰", "hp": "生命", "initiative": "self.武勇",
                       "dying": {"status": "異常狀態", "option": "瀕死"}, **combat_extra}
        w["modes"][0].pop("exit_when", None)
    edit(data, "world.json", world)
    edit(data, "moves.json", lambda _: [
        {"name": "斬擊", "damage": "30"},
        {"name": "重擊", "damage": "100"},
        {"name": "短刀", "damage": "4"},
        {"name": "治療術", "target": "ally", "heal": "20", "when": "foe.status.生命 < 50", "priority": 5},
    ])
    edit(data, "enemies.json", lambda _: [
        {"name": "山賊", "status": {"生命": 40}, "attrs": {"武勇": 30}, "combat_moves": ["短刀"], "flee_at": 5},
        {"name": "傭兵", "status": {"生命": 40}, "factions": ["王國"], "combat_moves": ["短刀"]},
    ])
    edit(data, f"chr_{P}.json", lambda c: c.update(combat_moves=["斬擊", "重擊"]))
    edit(data, "chr_伊格尼斯.json", lambda c: c.update(combat_moves=["短刀"]))
    edit(data, "chr_巴林.json", lambda c: c.update(combat_moves=["短刀"]))
    edit(data, "chr_希爾薇.json", lambda c: c.update(combat_moves=["短刀"]))
    edit(data, "chr_瑟琳娜.json", lambda c: c.update(combat_moves=["治療術"]))
    edit(data, "events.json", lambda e: [x for x in e if x["name"] != "火蜥蜴來援"])
    edit(data, f"chr_{ALLY}.json", lambda c: c.update(combat_moves=["治療術", "短刀"]))
    edit(data, "actions.json", lambda a: a + [
        {"name": "吹哨", "target": "here", "time": 0, "effects": {"spawn": {"山賊": "2 + 1"}}},
        {"name": "叫傭兵", "target": "here", "time": 0, "effects": {"spawn": {"傭兵": 1}}},
        {"name": "中埋伏", "target": "here", "time": 0, "effects": {"spawn": {"山賊": 2}, "ambush": True}},
        {"name": "喝藥", "target": "self", "time": 0, "modes": ["龍巢決戰"], "effects": {"player.status.生命": 10}},
    ])


class CombatTests(unittest.TestCase):
    def setUp(self):
        self.data = _paths.copy_data(self)
        setup_world(self.data)
        self.scen = load_scenario(self.data, SID)
        self.st = new_state(self.scen, protagonist=P)
        join_party(self.scen, self.st, ALLY)
        self.rng = random.Random(7)

    def act(self, action, target="self"):
        return resolve(self.scen, self.st, action, target, self.rng)

    def hp(self, uid):
        return combat.hp(self.scen, self.st, uid)

    def spawn(self):
        return self.act("吹哨", "here")

    def only(self, *keep):
        """只留下這些雜兵在場上（其他的標成逃走）。"""
        for f, h in self.st["foes"].items():
            if f not in keep:
                h["out"] = "fled"

    def test_spawn_enters_combat(self):
        res = self.spawn()
        self.assertEqual(sorted(self.st["foes"]), ["山賊#1", "山賊#2", "山賊#3"])
        self.assertEqual([f["name"] for f in self.st["foes"].values()], ["山賊甲", "山賊乙", "山賊丙"])
        self.assertTrue(combat.active(self.scen, self.st))
        self.assertTrue(any("山賊甲、山賊乙、山賊丙出現在" in f for f in res["facts"]))
        self.assertTrue(any(f.startswith("進入「龍巢決戰」，對手：山賊甲") for f in res["facts"]))
        self.assertEqual(self.hp(P), 100)                                   # 剛進入戰鬥的這一回合敵人不出手
        self.assertEqual(evaluate("foes.count", build_ctx(self.scen, self.st)), 3)
        self.assertEqual(combat.sides(self.scen, self.st), {"ally": [P, ALLY], "enemy": ["山賊#1", "山賊#2", "山賊#3"]})
        names = [a["name"] for a, _ in available_actions(self.scen, self.st)]
        self.assertIn("斬擊", names)                                       # 主角的招式展開成行動
        self.assertIn("掩護", names)
        self.assertNotIn("撤退", names)                                     # 沒有倒下的同伴
        self.assertNotIn("吹哨", names)                                     # 探索的行動在戰鬥中不出現
        self.assertEqual(target_options(self.scen, self.st, find_action(self.scen, self.st, "_招式_斬擊")),
                         ["foe:山賊#1", "foe:山賊#2", "foe:山賊#3"])
        combat.spawn(self.scen, self.st, build_ctx(self.scen, self.st), {"山賊": 1}, self.rng, "測試")
        self.assertEqual(self.st["foes"]["山賊#4"]["name"], "山賊丁")        # 序號接下去

    def test_round(self):
        self.spawn()
        ally0 = self.hp(ALLY)
        res = self.act("_招式_斬擊", "foe:山賊#1")
        self.assertEqual(self.hp("山賊#1"), 10)
        self.assertEqual(res["facts"][0], "亞瑟對山賊甲使出「斬擊」，造成 30 點傷害")
        self.assertTrue(res["facts"][1].startswith("莉莉絲對山賊") and "短刀" in res["facts"][1])   # 同行者接著自動出手
        self.assertEqual(sum(f.count("使出「短刀」") for f in res["facts"][2:]), 3)                 # 三個山賊各砍一刀
        self.assertEqual((100 - self.hp(P)) + (ally0 - self.hp(ALLY)), 3 * 4)
        self.assertEqual(res["action_name"], "斬擊")

    def test_kill_and_end(self):
        self.spawn()
        self.only("山賊#1")
        res = self.act("_招式_重擊", "foe:山賊#1")
        self.assertEqual(self.st["foes"], {})                                # 戰鬥結束時雜兵整批清除
        self.assertIn("山賊甲倒下了", res["facts"])
        self.assertFalse(combat.active(self.scen, self.st))
        self.assertIn("「龍巢決戰」結束了", res["facts"])
        self.assertIn("亞瑟擊退了3名山賊", [c["text"] for c in self.st["chronicle"]])

    def test_flee_at(self):
        self.spawn()
        self.st["foes"]["山賊#1"]["status"]["生命"] = 34
        res = self.act("_招式_斬擊", "foe:山賊#1")                          # 剩 4 ≤ flee_at 5
        self.assertEqual(self.st["foes"]["山賊#1"]["out"], "fled")
        self.assertIn("山賊甲見勢不妙，逃走了", res["facts"])
        self.assertNotIn("foe:山賊#1", combat.enemy_refs(self.scen, self.st))

    def test_dying_then_death(self):
        self.spawn()
        self.st["npcs"][ALLY]["status"]["生命"] = 4
        combat.tmp(self.st)
        combat.use_move(self.scen, self.st, "山賊#1", "短刀", ALLY, self.rng, [])
        self.assertEqual(self.st["npcs"][ALLY]["status"]["異常狀態"], "瀕死")   # 生命歸零：瀕死（引擎補上）
        self.assertIn(ALLY, combat.tmp(self.st)["fallen"])
        self.assertNotIn(ALLY, combat._targets(self.scen, self.st, "山賊#2", self.scen.moves["短刀"]))   # 剛倒下的不再挑
        self.assertIn(ALLY, self.st["party"])
        self.st.pop(combat.TMP)
        self.assertEqual(combat._targets(self.scen, self.st, "山賊#2", self.scen.moves["短刀"]), [P])   # 站著的優先
        combat.use_move(self.scen, self.st, "山賊#2", "短刀", ALLY, self.rng, [])                    # 瀕死又挨打：死亡
        self.assertFalse(evaluate(f"npcs.{ALLY}.alive", build_ctx(self.scen, self.st)))
        self.assertNotIn(ALLY, self.st["party"])
        self.assertNotIn(ALLY, present_npcs(self.st))
        self.assertEqual(self.st["graveyard"][0]["name"], ALLY)
        self.assertEqual(self.st["graveyard"][0]["cause"], "被山賊乙的「短刀」擊倒")
        self.assertIn("莉莉絲被山賊乙的「短刀」擊倒，傷重身亡", [c["text"] for c in self.st["chronicle"]])
        self.assertNotIn(ALLY, combat.units(self.scen, self.st))

    def test_player_death_ending(self):
        self.spawn()
        self.only("山賊#1")
        self.st["player"]["status"]["生命"] = 4
        self.st["player"]["status"]["異常狀態"] = "瀕死"
        self.st["npcs"][ALLY]["status"]["生命"] = 0
        self.st["npcs"][ALLY]["status"]["異常狀態"] = "瀕死"                 # 沒人站著：山賊補刀
        self.st["npcs"][ALLY]["alive"] = False
        res = self.act("喝藥")
        self.assertFalse(self.st["player"]["alive"])
        self.assertEqual(res["ending"]["id"], DEATH_ENDING)
        self.assertEqual(res["ending"]["kind"], "bad")

    def test_cover_and_retreat(self):
        self.spawn()
        self.only("山賊#1")
        self.st["npcs"][ALLY]["status"]["生命"] = 0
        self.st["npcs"][ALLY]["status"]["異常狀態"] = "瀕死"
        self.assertIn(f"npc:{ALLY}", target_options(self.scen, self.st, find_action(self.scen, self.st, "撤退")))
        res = self.act("掩護", f"npc:{ALLY}")
        self.assertIn("亞瑟護在莉莉絲身前", res["facts"])
        self.assertEqual(combat.tmp(self.st)["cover"], {})                   # 掩護只到這一回合結束
        combat.tmp(self.st)["cover"] = {ALLY: P}
        r = combat.use_move(self.scen, self.st, "山賊#1", "短刀", ALLY, self.rng, [])
        self.assertEqual(r["target"], P)                                     # 打向莉莉絲的攻擊落在主角身上
        self.assertIn("亞瑟挺身擋在莉莉絲前面", combat.tmp(self.st)["facts"])
        self.assertTrue(self.st["npcs"][ALLY]["alive"])
        self.st.pop(combat.TMP)
        res = self.act("撤退", f"npc:{ALLY}")
        self.assertIn("亞瑟把莉莉絲拖離了戰場", res["facts"])
        self.assertNotIn(ALLY, combat.units(self.scen, self.st))
        self.assertTrue(self.st["npcs"][ALLY]["alive"])

    def test_ambush(self):
        """偷襲：進入戰鬥的這一回合敵人就出手（沒寫 ambush 時這一回合敵人不出手，見 test_spawn_enters_combat）。"""
        ally0 = self.hp(ALLY)
        res = self.act("中埋伏", "here")
        self.assertEqual(sum(f.count("使出「短刀」") for f in res["facts"]), 2)
        self.assertEqual((100 - self.hp(P)) + (ally0 - self.hp(ALLY)), 2 * 4)
        self.assertNotIn("ambush", combat.tmp(self.st))
        res = self.act("_招式_斬擊", "foe:山賊#1")                           # 之後照常：主角、同行者、敵方
        self.assertEqual(res["facts"][0], "亞瑟對山賊甲使出「斬擊」，造成 30 點傷害")

    def test_cover_with_check(self):
        """世界替內建的掩護加上檢定：失敗時沒有掩護。"""
        edit(self.data, "actions.json", lambda a: a + [{"name": "掩護", "check": {"dc": 99, "crit": "none"}}])
        self.scen = load_scenario(self.data, SID)
        self.spawn()
        res = self.act("掩護", f"npc:{ALLY}")
        self.assertIn("亞瑟沒能趕到莉莉絲身前", res["facts"])
        self.assertFalse(any("挺身擋在" in f for f in res["facts"]))

    def test_on_defeat_captured(self):
        edit(self.data, f"chr_{ALLY}.json", lambda c: c.update(on_defeat="captured"))
        self.scen = load_scenario(self.data, SID)
        self.spawn()
        self.st["npcs"][ALLY]["status"]["異常狀態"] = "瀕死"
        combat.defeat(self.scen, self.st, ALLY, "被打倒", self.rng, [])
        self.assertTrue(self.st["npcs"][ALLY]["alive"])
        self.assertEqual(self.st["npcs"][ALLY]["status"]["異常狀態"], "正常")
        self.assertNotIn(ALLY, self.st["party"])
        self.assertEqual(self.st["npcs"][ALLY]["location"], "away")
        self.assertEqual(self.st["graveyard"], [])

    def test_dying_expires(self):
        from game_rules import apply_effects
        apply_effects(self.scen, self.st, build_ctx(self.scen, self.st), {f"npcs.{ALLY}.status.異常狀態": "瀕死"},
                      self.rng, [], "測試")
        res = self.act("等待", "here")                                      # 一個時段過去：傷重不治
        self.assertFalse(self.st["npcs"][ALLY]["alive"])
        self.assertIn("莉莉絲傷重不治，離開了人世", res["facts"])
        self.assertEqual(self.st["graveyard"][0]["cause"], "傷重不治")

    def test_heal_clears_dying(self):
        self.spawn()
        self.st["player"]["status"]["生命"] = 0
        self.st["player"]["status"]["異常狀態"] = "瀕死"
        combat.tmp(self.st)
        r = combat.use_move(self.scen, self.st, ALLY, "治療術", P, self.rng, [])
        self.assertEqual(r["heal"], 20)
        self.assertEqual(self.st["player"]["status"]["異常狀態"], "正常")
        self.assertIn("亞瑟脫離了險境", combat.tmp(self.st)["facts"])

    def test_orders_heal_and_limit(self):
        self.scen.world["combat"]["enemy_actions"] = 1
        self.spawn()
        self.st["player"]["status"]["生命"] = 30
        res = self.act("喝藥")
        self.assertIn("莉莉絲對亞瑟使出「治療術」，回復 20 點生命", res["facts"])   # 條件成立的高優先度招式
        self.assertTrue(any(f.startswith("其餘2名敵人的圍攻") for f in res["facts"]))
        self.st["orders"] = {ALLY: {"move": "短刀", "target": "foe:山賊#3"}}
        res = self.act("喝藥")
        self.assertIn("莉莉絲對山賊丙使出「短刀」，造成 4 點傷害", res["facts"])
        self.assertEqual(self.st["orders"], {})                              # 用過即清除

    def test_faction_side_and_tier(self):
        self.act("叫傭兵", "here")                                           # 王國的傭兵：對亞瑟是盟友
        combat.spawn(self.scen, self.st, build_ctx(self.scen, self.st), {"山賊": 3}, self.rng, "測試")
        self.assertEqual(combat.side(self.scen, self.st, "傭兵#1"), "ally")
        ally = self.hp(P) + self.hp(ALLY) + 40
        self.assertEqual(combat.tier(self.scen, self.st), "優勢" if ally / 120 >= 1.5 else "均衡")
        self.only("山賊#3", "傭兵#1")
        self.assertEqual(combat.tier(self.scen, self.st), "碾壓")

    def test_prompts(self):
        from game_prompts import build_intent_request, build_turn_message
        self.spawn()
        res = self.act("_招式_斬擊", "foe:山賊#1")
        msg = build_turn_message(self.scen, self.st, "砍他", res)
        self.assertIn("【戰況】位階差：", msg)
        self.assertIn("敵方：山賊甲（生命：", msg)
        self.assertIn("我方：亞瑟", msg)
        self.assertIn("- 行動：斬擊 → 山賊甲", msg)
        messages, _, options = build_intent_request(self.scen, self.st, "砍山賊乙", "")
        text = messages[0]["content"]
        self.assertIn("斬擊", text)
        self.assertIn("foe:山賊#2（敵人：山賊乙）", text)
        self.assertIn("foe:山賊#2", options["_招式_斬擊"])
        self.st["npcs"][ALLY]["alive"] = False
        self.assertIn("【已經過世（不可出現，只能被提起）】莉莉絲", build_turn_message(self.scen, self.st, "", res))

    def test_exit_clears_foes(self):
        self.spawn()
        res = self.act(EXIT_ACTION_ID)
        self.assertFalse(combat.active(self.scen, self.st))
        self.assertEqual(self.st["foes"], {})
        self.assertIn("亞瑟從3名山賊手下脫身", [c["text"] for c in self.st["chronicle"]])
        self.assertEqual(self.hp(P), 85)                                    # 退出的代價，敵人沒有再出手
        self.assertFalse(any("短刀" in f for f in res["facts"]))


if __name__ == "__main__":
    unittest.main()
