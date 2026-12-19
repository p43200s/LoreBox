"""AI 新增的事物（game_create）：建立、疊到世界上、互動紀錄、節檢查、存讀檔與撤回、另存為新世界。不需要模型。"""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # 用 -I 執行時也找得到 _paths
import _paths  # noqa: E402
import game_create as create  # noqa: E402
import game_quests as quests  # noqa: E402
import sys_appinfo as appinfo  # noqa: E402
from game_game import Game  # noqa: E402
from game_rules import InvalidAction, find_action, target_options  # noqa: E402
from game_scenario import load_scenario  # noqa: E402
from game_state import present_npcs  # noqa: E402

SID = _paths.SID
W = _paths.WORLD

GENERATE = {"character": True, "item": True, "location": True, "quest": True}   # 0.13.0：只剩開關


def edit(data, name: str, fn) -> None:
    p = data / "worlds" / W / name
    obj = json.loads(p.read_text(encoding="utf-8"))
    obj = fn(obj) or obj
    p.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")


class CreateTests(unittest.TestCase):
    def setUp(self):
        self.data = _paths.copy_data(self)
        edit(self.data, "world.json", lambda w: w.update(generate=GENERATE))
        self.scen = load_scenario(self.data, SID)
        self.g = Game(self.scen, None, appinfo.default_config())

    @property
    def st(self):
        return self.g.state

    def play(self, action, target="self"):
        return self.g.play("x", lambda t: None, forced={"action": action, "target": target})

    def opts(self, action):
        return target_options(self.scen, self.st, find_action(self.scen, self.st, action))

    def test_remove_location_relinks_child(self):
        """0.11.2（隨機測試找到）：移除 AI 地點時，接在它上面的 AI 地點立刻改接到它連著的地點，
        不必等讀檔才修正（以前記憶體與讀檔後的狀態不同）。"""
        start = self.st["location"]
        a = self.g.create_entity("location", {"name": "林間空地", "desc": "樹林裡的一塊空地"})["id"]
        self.play("前往", f"exit:{a}")
        b = self.g.create_entity("location", {"name": "獵人小屋", "desc": "空地深處的小屋"})["id"]
        self.assertEqual(create.find(self.st, b)["link"]["from"], a)
        self.g.remove_created(a)
        x = create.find(self.st, b)
        self.assertEqual(x["link"]["from"], start)
        self.assertEqual([e["to"] for e in x["def"]["exits"]], [start])
        self.assertEqual(self.st["location"], start)
        path = self.g.save(self.data / "saves" / "relink.json")
        self.assertEqual(Game.load(path, self.data, None, appinfo.default_config()).state, self.st)

    def test_character(self):
        out = self.g.create_entity("character", {"name": "老漁夫", "brief": "在河邊補網的老人", "gender": "男",
                                                 "desc": {"身分性格": "沉默寡言", "不存在的欄位": "x"}, "attrs": {"武勇": 99},
                                                 "faction": "王國"})
        cid = out["id"]
        self.assertEqual(cid, "ai_老漁夫")
        self.assertIn("新人物「老漁夫」出現在", out["fact"])
        card = self.scen.characters[cid]
        self.assertTrue(card["minor"])
        self.assertNotIn("attrs", card)                              # 數值一律用初始值，AI 給的不算（0.13.0）
        self.assertEqual(self.st["npcs"][cid]["武勇"], self.scen.attr_defs["武勇"].get("init", 0))
        self.assertEqual(card["factions"], ["王國"])                  # 陣營從清單挑
        self.assertNotIn("不存在的欄位", card["desc"])
        self.assertIn(cid, present_npcs(self.st))
        self.assertFalse(create.find(self.st, cid)["touched"])
        with self.assertRaises(InvalidAction):
            self.g.create_entity("character", {"name": "老漁夫"})     # 重名
        with self.assertRaises(InvalidAction):
            self.g.create_entity("character", {"name": "莉莉絲"})     # 和世界的人物重名
        for i in range(create.DEFAULT_CAPS["character"] - 1):
            self.g.create_entity("character", {"name": f"船夫{i}"})
        with self.assertRaises(InvalidAction) as cm:
            self.g.create_entity("character", {"name": "漁婦"})       # 上限固定（人物 8）
        self.assertIn("上限", str(cm.exception))
        self.play("其他", f"npc:{cid}")
        self.assertTrue(create.find(self.st, cid)["touched"])

    def test_item_object_take_and_use(self):
        out = self.g.create_entity("item", {"name": "苦艾草", "desc": "苦得要命的野草", "archetype": "線索"})
        iid = out["id"]
        self.assertNotIn(iid, self.st["inv"])                         # 不直接進背包
        obj = f"object:{iid}_物"
        self.assertIn(obj, self.opts("撿起"))
        self.assertNotIn(f"item:{iid}", self.opts("使用"))
        self.play("撿起", obj)
        self.assertEqual(self.st["inv"][iid], 1)
        self.assertTrue(create.find(self.st, iid)["touched"])
        self.assertNotIn(f"item:{iid}", self.opts("使用"))             # 內建原型沒有數值效果，不能「使用」
        self.assertNotIn("use", self.scen.items[-1])
        with self.assertRaises(InvalidAction):
            self.g.create_entity("item", {"name": "神劍", "archetype": "藥草"})   # 0.13.0 起只有內建的三種原型

    def test_location(self):
        here = self.st["location"]
        costs = [tuple((k, x[k]) for k in ("time", "ticks") if k in x) for x in self.scen.locations[here]["exits"]]
        lid = self.g.create_entity("location", {"name": "河邊小屋", "desc": "破舊的木屋", "indoor": False})["id"]
        self.assertIn(f"exit:{lid}", self.opts("前往"))
        self.assertFalse(self.scen.locations[lid]["indoor"])
        back = self.scen.locations[lid]["exits"][0]                    # 出口耗時用這裡最常見的（0.13.0）
        self.assertEqual(tuple((k, back[k]) for k in ("time", "ticks") if k in back), max(set(costs), key=costs.count))
        self.play("前往", f"exit:{lid}")
        self.assertEqual(self.st["location"], lid)
        self.assertTrue(create.find(self.st, lid)["touched"])
        self.assertIn(f"exit:{here}", self.opts("前往"))

    def test_quest_offer_accept(self):
        npc = self.g.create_entity("character", {"name": "老漁夫"})["id"]
        with self.assertRaises(InvalidAction):   # AI 的任務不能用自訂條件
            self.g.create_entity("quest", {"name": "怪任務", "stages": [{"type": "custom", "when": "true", "text": "x"}]})
        with self.assertRaises(InvalidAction):
            self.g.create_entity("quest", {"name": "怪任務", "stages": [{"type": "talk", "npc": "沒有這人"}]})
        qid = self.g.create_entity("quest", {"name": "補漁網", "desc": "幫老漁夫找回漁網", "giver": npc,
                                             "reward": "小額酬金", "stages": [{"type": "talk", "npc": npc, "effects": {"x": 1}}]})["id"]
        q = next(x for x in self.scen.quests if x["id"] == qid)
        self.assertNotIn("effects", q)                                # 0.13.0：AI 任務沒有獎勵
        self.assertEqual((q["giver"], q["start"]), (npc, False))
        self.assertNotIn("effects", q["stages"][0])                   # 階段只收類型與對象
        self.assertEqual(quests.where_offered(self.scen, self.st, q), [f"npc:{npc}"])   # 委託人在場才接得到
        self.g.accept_quest(qid)
        self.play("等待", "here")
        self.assertEqual(self.st["quests"][qid]["status"], "active")
        self.assertTrue(create.find(self.st, qid)["touched"])
        self.play("其他", f"npc:{npc}")
        self.assertEqual(self.st["quests"][qid]["status"], "done")
        # 沒有委託人：掛在這裡的布告欄（酒館的巨龍懸賞令是創作者任務的布告欄）；沒有布告欄時掛在目前地點
        q2 = self.g.create_entity("quest", {"name": "找漁網", "stages": [{"type": "talk", "npc": npc}]})["id"]
        q2d = next(x for x in self.scen.quests if x["id"] == q2)
        self.assertEqual(q2d["board"], "巨龍懸賞令")
        self.assertEqual(quests.where_offered(self.scen, self.st, q2d), ["object:巨龍懸賞令"])
        self.assertEqual(quests.board_for_ai(self.scen, {**self.st, "location": "神殿"}), "神殿")

    def test_quest_disabled_by_default(self):
        data = _paths.copy_data(self)
        edit(data, "world.json", lambda w: w.pop("generate") and None)   # 範例世界開了任務：拿掉 generate 看預設
        g = Game(load_scenario(data, SID), None, appinfo.default_config())
        with self.assertRaises(InvalidAction) as cm:
            g.create_entity("quest", {"name": "補漁網", "stages": [{"type": "talk", "npc": "莉莉絲"}]})
        self.assertIn("不讓 AI 新增任務", str(cm.exception))
        g.create_entity("location", {"name": "河邊小屋"})             # 人物、物品、地點預設開啟

    def test_player_remove(self):
        """玩家移除生成物：已互動的也能移除；依賴它的 AI 任務一起移除；站在被移除的地點時回到出口連著的地點。"""
        here = self.st["location"]
        npc = self.g.create_entity("character", {"name": "老漁夫"})["id"]
        qid = self.g.create_entity("quest", {"name": "補漁網", "giver": npc,
                                             "stages": [{"type": "talk", "npc": npc}]})["id"]
        lid = self.g.create_entity("location", {"name": "河邊小屋"})["id"]
        self.play("前往", f"exit:{lid}")
        self.assertEqual(self.g.remove_created(npc), ["老漁夫", "補漁網"])
        self.assertNotIn(npc, self.scen.characters)
        self.assertNotIn(qid, self.st["quests"])
        self.assertFalse(any(q["id"] == qid for q in self.scen.quests))
        self.assertEqual(self.g.remove_created(lid), ["河邊小屋"])          # 已互動（走進去過）也能移除
        self.assertEqual(self.st["location"], here)
        self.assertNotIn(lid, self.scen.locations)
        with self.assertRaises(InvalidAction):
            self.g.remove_created("莉莉絲")                                   # 世界原有的人物不能移除
        self.play("等待", "here")                                            # 移除後照常進行

    def test_undo_and_save_load(self):
        self.play("等待", "here")
        cid = self.g.create_entity("character", {"name": "老漁夫"})["id"]
        lid = self.g.create_entity("location", {"name": "河邊小屋"})["id"]
        path = self.g.save(self.data / "saves" / f"{SID}__t.json")
        g2 = Game.load(path, self.data, None, appinfo.default_config())
        self.assertIn(cid, g2.scen.characters)
        self.assertIn(cid, g2.state["npcs"])                          # 讀檔對齊時沒有被當成「已從世界移除」
        self.assertIn(lid, g2.scen.locations)
        self.assertFalse(any("老漁夫" in n for n in g2.load_notes))
        g2.undo()                                                     # 生成物屬於最後一回合的狀態：撤回後消失
        self.assertNotIn(cid, g2.scen.characters)
        self.assertNotIn(lid, g2.scen.locations)
        here = g2.state["location"]
        self.assertFalse(any(x.get("to") == lid for x in g2.scen.locations[here].get("exits", [])))
        g2.redo()
        self.assertIn(cid, g2.scen.characters)
        world = (self.data / "worlds" / W)
        self.assertFalse(any("ai_" in p.name or "老漁夫" in p.read_text(encoding="utf-8") for p in world.iterdir()))

    def test_removed_id_not_reused(self):
        """0.11.1：移除後同名再出現時換新 ID，不接收舊的紀錄（例如被當成已經撿走）。"""
        iid = self.g.create_entity("item", {"name": "苦艾草", "archetype": "雜物"})["id"]
        self.play("撿起", f"object:{iid}_物")
        self.g.remove_created(iid)
        again = self.g.create_entity("item", {"name": "苦艾草", "archetype": "雜物"})["id"]
        self.assertNotEqual(again, iid)
        self.assertIn(f"object:{again}_物", self.opts("撿起"))
        with self.assertRaises(InvalidAction):
            self.g.create_entity("character", {"name": "怪人", "faction": ["王國"]})   # 清單不是陣營 id：拒絕而不是出錯

    def test_save_as_world_symbol_name_and_cleanup(self):
        """0.11.1：名稱只有符號時 ID 用 world；寫到一半失敗時不留下半個世界。"""
        from unittest import mock
        self.assertEqual(self.g.save_as_world(self.data, "！！！"), "world")
        before = {p.name for p in (self.data / "worlds").iterdir()}
        with mock.patch.object(create, "file_name", side_effect=OSError("磁碟滿了")):
            with self.assertRaises(OSError):
                self.g.save_as_world(self.data, "失敗的世界")
        self.assertEqual({p.name for p in (self.data / "worlds").iterdir()}, before)

    def test_auto_reverse_exit_has_no_desc(self):
        """0.11.1：出口描述是單向的，自動補上的反向出口不沿用（否則走回去時寫成「推開酒館大門走到廣場」）。"""
        import game_geo as geo
        lid = self.g.create_entity("location", {"name": "河邊小屋"})["id"]   # AI 地點只寫了回去的出口
        here = create.find(self.st, lid)["link"]["from"]
        self.scen.locations[lid]["exits"][0]["desc"] = "推開木門走出去"
        hl = self.scen.locations[here]
        hl["exits"] = [x for x in hl["exits"] if x.get("to") != lid]   # 只留單邊，另一邊靠自動補上
        self.scen.__dict__.pop("_edges", None)
        table = geo.edges(self.scen)
        self.assertEqual(table[lid][here]["desc"], "推開木門走出去")
        self.assertTrue(table[here][lid]["auto"])
        self.assertNotIn("desc", table[here][lid])

    def test_reconcile_deleted_location(self):
        """0.11.1：AI 新增的地點、人物連著已刪除的地點時，讀檔改連到開場地點，不會在移動或排行程時出錯。"""
        lid = self.g.create_entity("location", {"name": "河邊小屋"})["id"]
        cid = self.g.create_entity("character", {"name": "老漁夫"})["id"]
        loc, npc = create.find(self.st, lid), create.find(self.st, cid)
        loc["link"]["from"] = "不存在的地點"
        loc["def"]["exits"] = [{"to": "不存在的地點"}]
        npc["def"]["schedule"]["default"] = "不存在的地點"
        self.g._commit()
        path = self.g.save(self.data / "saves" / f"{SID}__t.json")
        g2 = Game.load(path, self.data, None, appinfo.default_config())
        start = g2.scen.meta["start"]["location"]
        self.assertEqual([x["to"] for x in g2.scen.locations[lid]["exits"]], [start])
        self.assertTrue(any(x.get("to") == lid for x in g2.scen.locations[start].get("exits", [])))
        self.assertEqual(g2.scen.characters[cid]["schedule"]["default"], start)
        self.assertTrue(any("已刪除的地點" in n for n in g2.load_notes))
        g2.play("x", lambda t: None, forced={"action": "等待", "target": "here"})

    def test_review(self):
        a = self.g.create_entity("character", {"name": "老漁夫"})["id"]
        b = self.g.create_entity("character", {"name": "船夫"})["id"]
        c = self.g.create_entity("item", {"name": "破漁網"})["id"]
        d = self.g.create_entity("item", {"name": "舊金幣"})["id"]
        e = self.g.create_entity("location", {"name": "河邊小屋"})["id"]
        self.play("其他", f"npc:{a}")                                 # 互動過：一律保留
        out = self.g.review_created({a: {"verdict": "drop"}, b: {"verdict": "drop"},
                                     c: {"verdict": "merge", "into": "莉莉絲"},   # 不同類別：不合併
                                     d: {"verdict": "merge", "into": "金幣"}, e: {"verdict": "keep"}})
        actions = {x["id"]: x["action"] for x in out}
        self.assertEqual(actions, {a: "keep", b: "drop", c: "keep", d: "merge", e: "keep"})
        self.assertNotIn(b, self.scen.characters)
        self.assertNotIn(b, self.st["npcs"])
        self.assertNotIn(d, {it["id"] for it in self.scen.items})
        self.assertEqual(self.st["aliases"], {"金幣": ["舊金幣"]})
        self.assertTrue(all(x["reviewed"] for x in self.st["created"]))
        self.g.create_entity("character", {"name": "漁婦"})            # 檢查過的不算上限
        self.g.create_entity("character", {"name": "漁童"})

    def test_save_as_world(self):
        cid = self.g.create_entity("character", {"name": "老漁夫", "brief": "補網的老人"})["id"]
        lid = self.g.create_entity("location", {"name": "河邊小屋", "desc": "破舊的木屋"})["id"]
        self.play("前往", f"exit:{lid}")
        iid = self.g.create_entity("item", {"name": "破漁網"})["id"]
        before = {p.name: p.read_bytes() for p in (self.data / "worlds" / W).iterdir()}
        wid = self.g.save_as_world(self.data, "冒險紀錄")
        self.assertEqual({p.name: p.read_bytes() for p in (self.data / "worlds" / W).iterdir()}, before)   # 原世界不動
        scen = load_scenario(self.data, f"{wid}.{SID.partition('.')[2]}")   # 嚴格載入：新世界沒有錯誤
        self.assertEqual(scen.world_name, "冒險紀錄")
        self.assertIn("老漁夫", scen.characters)                      # 去掉 ai_ 前綴，加進劇本的 cast
        self.assertIn("河邊小屋", scen.locations)
        self.assertIn("破漁網", {it["id"] for it in scen.items})
        self.assertEqual(scen.objects["破漁網_物"][0], "河邊小屋")     # 還沒拿走的物品留在地點
        here = self.g.initial_state["location"]
        self.assertTrue(any(x["to"] == "河邊小屋" for x in scen.locations[here]["exits"]))
        self.assertEqual(scen.characters["老漁夫"]["schedule"], {"default": here})
        self.assertNotIn(cid, scen.characters)
        self.assertNotIn(iid, json.dumps(scen.meta, ensure_ascii=False))
        wid2 = self.g.save_as_world(self.data, "冒險紀錄")             # 同名自動改名
        self.assertNotEqual(wid2, wid)
        self.assertEqual(load_scenario(self.data, f"{wid2}.{SID.partition('.')[2]}").world_name, "冒險紀錄（2）")

    def test_generate_validation(self):
        data = _paths.copy_data(self)
        edit(data, "world.json", lambda w: w.update(generate={
            "character": {"enabled": True, "template": {}}, "item": "yes", "monster": True}))
        with self.assertRaises(ValueError) as cm:
            load_scenario(data, SID)
        err = str(cm.exception)
        for msg in ("generate.character 必須是 true 或 false", "generate.item 必須是 true 或 false",
                    "不認得的欄位「monster」"):
            self.assertIn(msg, err)


class _JsonLLM:
    kind, can_json = "local", True

    def __init__(self, *replies):
        self.replies, self.calls = list(replies), []

    def complete_json(self, msgs, schema, sampling):
        self.calls.append(schema)
        return self.replies.pop(0)


class WorldgenTests(unittest.TestCase):
    """0.14.0：AI 生成人物卡、一句話生成世界、世界卡與人物卡匯出（假模型）。"""

    def test_generate_card(self):
        import game_worldgen as wg
        scen = load_scenario(_paths.DATA, SID)
        llm = _JsonLLM({"name": "灰鴉", "gender": "男", "age": 40, "brief": "沉默的獵人",
                        "desc": {"身分性格": "獵人", "外貌裝備": "灰斗篷", "說話方式": "簡短"},
                        "agenda": {"want": "復仇", "hide": "曾是盜賊", "next": "追蹤龍的足跡"},
                        "faction": "不存在的陣營", "attrs": {"武勇": 999, "魔導": 1, "魅力": 50},
                        "skills": {"劍術": 30, "元素魔法": 0, "鍛造": 10}})
        out = wg.generate_card(llm, scen, "獵人")
        f = out["fields"]
        self.assertEqual(f["name"], "灰鴉")
        self.assertNotIn("factions", f)
        lo, hi = wg.stat_ranges(scen.sheet, list(scen.characters.values()))["attrs"]["武勇"]
        self.assertTrue(lo <= f["attrs"].get("武勇", lo) <= hi, f)
        self.assertNotEqual(f["attrs"].get("武勇"), 999)
        self.assertEqual(llm.calls[0]["properties"]["attrs"]["properties"]["武勇"]["maximum"], hi)

    def test_generate_card_avoids_names(self):
        """0.14.1：名字和已有的或這次生成過的重複 → 再要候選換名；提示裡有指定的開頭字與 avoid 名單。"""
        import random
        import game_worldgen as wg
        scen = load_scenario(_paths.DATA, SID)
        calls = []

        class LLM(_JsonLLM):
            def complete_json(self, msgs, schema, sampling):
                calls.append((msgs, sampling))
                return super().complete_json(msgs, schema, sampling)
        llm = LLM({"name": "灰鴉", "brief": "獵人", "desc": {}, "agenda": {"want": "a", "hide": "b", "next": "c"}},
                  {"names": ["灰鴉", "白隼", "夜梟"]})
        out = wg.generate_card(llm, scen, "", avoid=["灰鴉"], rng=random.Random(1))
        self.assertEqual(out["fields"]["name"], "白隼")
        self.assertTrue(any("已經用過" in n for n in out["notes"]))
        user = calls[0][0][1]["content"]
        self.assertIn("灰鴉", user)
        self.assertIn("【名字】以「", user)
        self.assertGreaterEqual(calls[0][1]["temperature"], 1.0)

    def test_generate_world_and_create(self):
        import game_worldgen as wg
        import ws_templates as tpl
        import ws_workshop as workshop
        data = _paths.copy_data(self)
        locs = [{"name": "霧港", "desc": "港口", "indoor": False, "exits": ["燈塔"]},
                {"name": "燈塔", "desc": "老燈塔", "indoor": True, "exits": []},
                {"name": "鹽市", "desc": "市集", "indoor": False, "exits": ["霧港"]}]
        cast = {"characters": [{"name": n, "brief": "人", "desc": {}, "agenda": {"want": "a", "hide": "b", "next": "c"},
                                "attrs": {"武勇": 50}} for n in ("海妲", "老葛", "蜜拉")]}
        llm = _JsonLLM({"template": W, "name": "霧港奇譚", "description": "港口的冒險", "setting": "海邊的王國",
                        "style": "冷峻", "opening": "霧裡傳來鐘聲。", "locations": locs}, cast)
        draft = wg.generate_world(llm, "霧中的港口冒險", tpl.list_templates(), tpl.load)
        self.assertEqual((draft["template"], len(draft["characters"]), len(draft["locations"])), (W, 3, 3))
        files = wg.world_files(tpl.load(W), draft)
        self.assertEqual(files["loc_燈塔.json"]["exits"], [{"to": "霧港"}])   # 出口補成雙向
        self.assertEqual(files["scn_序章.json"]["start"]["location"], "霧港")
        self.assertEqual(files["chr_老葛.json"]["schedule"], {"default": "霧港"})
        self.assertEqual(files["world.json"]["sheet"], tpl.load(W)["files"]["world.json"]["sheet"])
        wid = tpl.create_from_files(data, files, draft["name"])
        v = workshop.validate(data, wid)
        self.assertTrue(v["ok"], v)
        self.assertIn("霧港", load_scenario(data, f"{wid}.序章").locations)
        with self.assertRaises(tpl.TemplateError):
            tpl.create_from_files(data, {"../x.json": {}}, "壞")

    def test_world_card_and_character_card(self):
        import tempfile
        from pathlib import Path
        import game_cards
        import ws_workshop as workshop
        data = _paths.copy_data(self)
        with tempfile.TemporaryDirectory(dir=_paths.TEMP) as d:
            out = workshop.export_world_card(data, W, Path(d))
            self.assertTrue(out.name.endswith(".lorebox.json"))
            res = workshop.import_world(data, str(out))
            self.assertNotEqual(res["world"], W)
            a, b = workshop.world_dir(data, W), workshop.world_dir(data, res["world"])
            names = sorted(p.name for p in a.glob("*.json"))
            self.assertEqual(names, sorted(p.name for p in b.glob("*.json")))
            for n in names:
                if n != "world.json":
                    self.assertEqual(json.loads((a / n).read_text(encoding="utf-8")),
                                     json.loads((b / n).read_text(encoding="utf-8")), n)
            self.assertTrue(workshop.validate(data, res["world"])["ok"])
            bad = Path(d) / "x.lorebox.json"
            bad.write_text('{"format": "other"}', encoding="utf-8")
            with self.assertRaises(workshop.WorkshopError):
                workshop.import_world(data, str(bad))
            scen = load_scenario(data, SID)
            raw = workshop.read(data, W, "chr_莉莉絲.json")["data"]
            p = game_cards.write_card(scen, game_cards.card_of_character(raw), Path(d))
            card = game_cards.read_card_file(p)
            self.assertEqual(card["card"]["name"], raw["name"])
            self.assertNotIn("schedule", card["card"])


if __name__ == "__main__":
    unittest.main()
