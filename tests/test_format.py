"""世界與劇本格式：ID 規則、必填欄位、時間刻度、對象類別、內建行動、環境物、模式、章節傳承、陣營、同行、時段天色。"""
import json
import unittest

import _paths
from game_chrono import Calendar
from game_scenario import is_id, load_scenario, make_id

SID = _paths.SID
W = _paths.WORLD
SCN = "scn_集結啟程.json"


def edit(data, name: str, fn, world: str = W) -> None:
    p = data / "worlds" / world / name
    obj = json.loads(p.read_text(encoding="utf-8"))
    obj = fn(obj) or obj
    p.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")


class ValidationRobustnessTest(unittest.TestCase):
    """型別寫錯不讓載入器當掉（只丟出列出錯誤的 ValueError），錯誤一次列完；可以載入時另有提醒。"""

    def setUp(self):
        self.data = _paths.copy_data(self)

    def errors(self) -> list[str]:
        with self.assertRaises(ValueError) as cm:
            load_scenario(self.data, SID)
        return str(cm.exception).split("\n")

    def test_wrong_types_are_reported(self):
        bad = {"cast": 5, "endings": [{"name": "x", "when": "true", "for": 5}], "relations": None}
        edit(self.data, SCN, lambda m: {**m, "cast": [1, "亞瑟", "莉莉絲"], "endings": bad["endings"]})
        edit(self.data, "chr_亞瑟.json", lambda c: {**c, "skills": 5, "schedule": "x"})
        edit(self.data, "world.json", lambda w: {**w, "calendar": 5})
        errs = "\n".join(self.errors())
        for part in ("cast", "calendar", "人物「亞瑟」", "結局「x」"):
            self.assertIn(part, errs)

    def test_errors_listed_together(self):
        """載入階段的錯誤（重複 id）和後面的檢查（行動、事件）一起列出。"""
        edit(self.data, "events.json", lambda evs: evs + [{"name": "壞事件", "when": "(("}])
        edit(self.data, "actions.json", lambda acts: acts + [acts[0]])   # 重複的行動 id
        errs = "\n".join(self.errors())
        self.assertIn("壞事件", errs)
        self.assertIn("重複", errs)

    def test_fuzz_wrong_types(self):
        """把各檔案前兩層的每個欄位換成錯誤型別：載入只會丟出 ValueError，而且不靠最外層的保護網（訊息要指出位置）。"""
        wdir = self.data / "worlds" / W
        for fn in ("world.json", SCN, "chr_亞瑟.json", "loc_橡木酒館.json", "actions.json", "events.json"):
            orig = (wdir / fn).read_text(encoding="utf-8")
            data = json.loads(orig)
            paths = [()]
            for k, v in (data.items() if isinstance(data, dict) else enumerate(data[:2])):
                paths.append((k,))
                if isinstance(v, dict):
                    paths += [(k, k2) for k2 in v]
                elif isinstance(v, list) and v:
                    paths.append((k, 0))
            for path in paths:
                for bad in (5, "x", [], {"a": 1}):
                    d = json.loads(orig)
                    if path:
                        cur = d
                        for k in path[:-1]:
                            cur = cur[k]
                        cur[path[-1]] = bad
                    else:
                        d = bad
                    (wdir / fn).write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
                    with self.subTest(file=fn, path=path, bad=bad):
                        try:
                            load_scenario(self.data, SID)
                        except ValueError as e:
                            self.assertNotIn("無法載入", str(e))
            (wdir / fn).write_text(orig, encoding="utf-8")

    def test_no_playable_protagonist(self):
        edit(self.data, SCN, lambda m: {k: v for k, v in m.items() if k != "playable"})
        for f in (self.data / "worlds" / W).glob("chr_*.json"):
            edit(self.data, f.name, lambda c: {**c, "minor": True})
        self.assertTrue(any("主角" in e for e in self.errors()))

    def test_warnings(self):
        from game_scenario import scenario_warnings
        # 孤島只有單向往外的出口，沒有任何出口通往它
        (self.data / "worlds" / W / "loc_孤島.json").write_text(json.dumps(
            {"name": "孤島", "desc": "海上的小島。", "exits": [{"to": "村莊廣場", "oneway": True}]},
            ensure_ascii=False), encoding="utf-8")
        scen = load_scenario(self.data, SID)
        self.assertTrue(any("孤島" in w and "走不到" in w for w in scenario_warnings(scen)))
        edit(self.data, "scn_屠龍遠征.json", lambda m: {**m, "cast": [c for c in m["cast"] if c != "艾德蒙"]})
        ch2 = load_scenario(self.data, f"{W}.屠龍遠征")
        self.assertTrue(any("集結啟程" in w and "艾德蒙" in w for w in scenario_warnings(ch2)))
        # 劇本專屬事件和世界事件同名：會無聲取代世界的，提醒創作者
        world_event = json.loads((self.data / "worlds" / W / "events.json").read_text(encoding="utf-8"))[0]
        (self.data / "worlds" / W / "scn_集結啟程__events.json").write_text(json.dumps(
            [{"name": world_event["name"], "when": "false"}], ensure_ascii=False), encoding="utf-8")
        scen = load_scenario(self.data, SID)
        self.assertTrue(any(f"事件「{world_event['name']}」" in w and "取代" in w for w in scenario_warnings(scen)))


class LenientLoadTest(unittest.TestCase):
    """遊玩模式（strict=False）：有錯的項目停用並提示，其餘照常可玩；停用後引用它的項目跟著停用；
    不屬於任何單一項目的錯誤（開場地點、主角）仍然不能開局。工坊與測試用的 strict 模式照舊列出所有錯誤。"""

    def setUp(self):
        self.data = _paths.copy_data(self)

    def load(self):
        return load_scenario(self.data, SID, strict=False)

    def test_clean_world_has_no_notes(self):
        self.assertEqual(self.load().disabled, [])

    def test_broken_event_is_disabled(self):
        edit(self.data, "events.json", lambda xs: xs + [{"name": "壞掉的事件", "when": "1 +", "fact": "x"}])
        with self.assertRaises(ValueError):
            load_scenario(self.data, SID)   # strict：照舊拒絕
        scen = self.load()
        self.assertNotIn("壞掉的事件", [e["name"] for e in scen.events])
        self.assertIn("火蜥蜴來援", [e["name"] for e in scen.events])
        self.assertTrue(any("壞掉的事件" in n and n.startswith("已停用") for n in scen.disabled))

    def test_cascade_from_disabled_item(self):
        """物品有錯被停用 → 引用 inv.金幣 的行動也停用；沒引用的行動照常。"""
        edit(self.data, "items.json", lambda xs: [{**x, "沒有這個欄位": 1} if x["name"] == "金幣" else x for x in xs])
        scen = self.load()
        names = [a["name"] for a in scen.actions]
        self.assertNotIn("喝酒請客", names)
        self.assertIn("請教劍術", names)
        self.assertNotIn("金幣", [i["name"] for i in scen.items])
        text = "\n".join(scen.disabled)
        self.assertIn("物品「金幣」", text)
        self.assertIn("行動「喝酒請客」", text)
        # world.json 引用到它的設定只停用那一部分：不能買賣（商店的人物照常）
        self.assertIsNone(scen.trade["currency"])
        self.assertIn("巴林", scen.characters)
        self.assertIn("trade.currency", text)

    def test_only_the_broken_exit_is_removed(self):
        edit(self.data, "loc_村莊廣場.json", lambda loc: loc["exits"].append({"to": "不存在的地方"}))
        scen = self.load()
        self.assertIn("村莊廣場", scen.locations)
        self.assertEqual([x["to"] for x in scen.locations["村莊廣場"]["exits"]], ["神殿", "北門哨站"])

    def test_broken_character_disabled_with_references(self):
        """配角人物卡有錯被停用；playable 不受影響時照常開局。"""
        edit(self.data, "chr_霍格.json", lambda c: {**c, "schedule": {"default": "沒有這個地點"}})
        scen = self.load()
        self.assertNotIn("霍格", scen.characters)
        self.assertTrue(any("霍格" in n for n in scen.disabled))

    def test_fatal_errors_still_refuse(self):
        edit(self.data, SCN, lambda m: {**m, "start": {**m["start"], "location": "不存在的地方"}})
        with self.assertRaises(ValueError) as cm:
            self.load()
        self.assertIn("無法略過", str(cm.exception))

    def test_game_shows_notes_once(self):
        from game_game import Game
        import sys_appinfo as appinfo
        edit(self.data, "events.json", lambda xs: xs + [{"name": "壞掉的事件", "when": "1 +", "fact": "x"}])
        g = Game(self.load(), None, appinfo.default_config())
        self.assertTrue(any("壞掉的事件" in n for n in g.load_notes))


class CardRefsTest(unittest.TestCase):
    def test_temporary_objects(self):
        """暫時物件被回收後 id 可能被重用：快取不能把舊物件的結果給新物件。"""
        scen = load_scenario(_paths.DATA, _paths.SID)
        for i in range(200):
            self.assertEqual(scen.card_refs({"when": f"npcs.人{i}.信任 > 0"}), {f"人{i}"})


class NarrationSettingsTest(unittest.TestCase):
    """說書設定：預設和原本一樣；世界可以改人稱、字數、追加規則、不在場的說法；劇本蓋過世界。"""

    def setUp(self):
        self.data = _paths.copy_data(self)

    def prompts(self):
        from game_prompts import build_narrator_system, build_turn_message
        from game_state import new_state
        scen = load_scenario(self.data, SID)
        st = new_state(scen)
        st["npcs"]["巴林"]["location"] = "away"   # 不在任何地點的人物
        res = {"builtin": "other", "facts": []}
        return build_narrator_system(scen, st), build_turn_message(scen, st, "x", res)

    def test_renamed_protagonist(self):
        from game_prompts import build_narrator_system
        from game_state import new_state
        scen = load_scenario(self.data, SID)
        system = build_narrator_system(scen, new_state(scen, "小明", "亞瑟"))
        self.assertIn("主角改名為「小明」", system)
        self.assertNotIn("主角改名", build_narrator_system(scen, new_state(scen, "", "亞瑟")))

    def test_defaults(self):
        system, turn = self.prompts()
        self.assertIn("以第三人稱敘事", system)
        self.assertIn("150～350 字", system)
        self.assertNotIn("10. ", system)
        self.assertRegex(turn, r"巴林（[^（）]*，不在附近）")   # 不在場人物附上身分

    def test_world_and_scenario_override(self):
        edit(self.data, "world.json", lambda w: {**w, "narration": {"person": "second", "rules": ["人物說話帶古風"],
                                                 "length": {"min": 80}}})
        edit(self.data, SCN, lambda m: {**m, "narration": {"length": {"max": 200}}})
        system, turn = self.prompts()
        self.assertIn("用「你」稱呼主角", system)
        self.assertIn("80～200 字", system)
        self.assertIn("10. 人物說話帶古風", system)

    def test_invalid(self):
        edit(self.data, "world.json", lambda w: {**w, "narration": {"person": "first", "rules": "x",
                                                 "length": {"min": 500, "max": 100}, "away_text": "不在城裡"}})
        with self.assertRaises(ValueError) as cm:
            load_scenario(self.data, SID)
        for key in ("person", "rules", "length", "away_text"):   # away_text 在 0.13.0 移除：不認得的欄位
            self.assertIn(key, str(cm.exception))


class IdTest(unittest.TestCase):
    def test_make_id(self):
        self.assertEqual(make_id("瑪麗・安"), "瑪麗安")
        self.assertEqual(make_id("黑鐵鍛造坊（二樓）"), "黑鐵鍛造坊二樓")
        self.assertEqual(make_id("3號房"), "_3號房")
        self.assertEqual(make_id("ＡＢ劍"), "AB劍")          # 全形英文轉半形，運算式才對得上
        self.assertEqual(make_id("《殘煙》"), "殘煙")
        self.assertEqual(make_id("・・"), "")

    def test_is_id(self):
        self.assertTrue(is_id("莉莉絲"))
        self.assertFalse(is_id("ＡＢ"))                      # 正規化後會變，不合法
        self.assertFalse(is_id("a-b"))
        self.assertFalse(is_id("3a"))


class CalendarTest(unittest.TestCase):
    def cal(self, ticks=8):
        return Calendar.build({"time_slots": ["早", "午", "晚"], "ticks": ticks, "tick_unit": "刻"}, {"day": 1})

    def test_linear_time(self):
        c = self.cal()
        self.assertEqual(c.per_day, 24)
        t = c.to_ticks(2, 2, 7)
        self.assertEqual(c.from_ticks(t), (2, 2, 7))
        self.assertEqual(c.from_ticks(t + 1), (3, 0, 0))        # 最後一刻再過一刻就是隔天第一個時段

    def test_duration(self):
        c = self.cal()
        self.assertEqual(c.duration(slots=1), 8)
        self.assertEqual(c.duration(ticks=3, mult=0.5), 2)      # 1.5 無條件進位
        self.assertEqual(c.duration(ticks=1, mult=0.1), 1)      # 原本不是 0 就至少 1 刻
        self.assertEqual(c.duration(), 0)
        self.assertEqual(self.cal(0).duration(slots=2), 2)      # 不分刻度時，一個時段就是 1

    def test_text(self):
        c = self.cal()
        self.assertEqual(c.text(1, "午", 3), "第 1 天・午三刻")
        self.assertEqual(c.text(1, "午", 0), "第 1 天・午")
        self.assertEqual(self.cal(0).text(1, "午", 0), "第 1 天・午")


class FormatTest(unittest.TestCase):
    def setUp(self):
        self.data = _paths.copy_data(self)

    def load(self, sid=SID):
        return load_scenario(self.data, sid)

    def errors(self, sid=SID) -> str:
        with self.assertRaises(ValueError) as cm:
            load_scenario(self.data, sid)
        return str(cm.exception)

    def test_sample_worlds_load(self):
        s = self.load()
        self.assertIn("莉莉絲", s.characters)
        self.assertEqual(s.calendar.per_slot, 4)
        self.assertEqual(s.objects["補給箱"][0], "橡木酒館")
        self.assertEqual(s.builtin("go")["id"], "前往")
        self.assertEqual(s.action("喝酒請客")["ticks"], 2)
        self.assertEqual(s.builtin("invite")["requires"], "npc.stance != '敵對' and npc.信任 >= 20")   # 世界覆寫加條件
        self.assertEqual(s.builtin("invite")["target"], "npc")
        self.assertEqual(s.builtin("dismiss")["id"], "分道揚鑣")
        self.assertEqual(list(s.factions), ["王國", "精靈", "矮人", "龍"])
        edit(self.data, "items.json", lambda xs: xs + [{"id": "sword", "name": "青鋼劍"}])
        self.assertIn("sword", [it["id"] for it in self.load().items])   # 自己寫的英文 ID 照樣可以用

    def test_name_required_and_id_from_name(self):
        edit(self.data, "items.json", lambda xs: xs + [{"desc": "沒有名字"}])
        self.assertIn("缺少 name", self.errors())

    def test_duplicate_generated_id(self):
        edit(self.data, "items.json", lambda xs: xs + [{"name": "治療藥水！"}])   # 去掉符號後和「治療藥水」相同
        self.assertIn("ID「治療藥水」重複", self.errors())

    def test_unknown_keys(self):
        def old_ending(sc):
            sc["endings"][0]["title"] = "舊欄位"
        edit(self.data, SCN, old_ending)
        self.assertIn("不認得的欄位「title」", self.errors())

    def test_required_opening_and_setting(self):
        edit(self.data, SCN, lambda sc: sc.pop("opening") and None)
        edit(self.data, "world.json", lambda w: w.pop("setting") and None)
        err = self.errors()
        self.assertIn("「setting」（世界觀，必填）", err)

    def test_opening_required(self):
        edit(self.data, SCN, lambda sc: sc.pop("opening") and None)
        self.assertIn("「opening」（開場白，必填）", self.errors())

    def test_calendar_validation(self):
        edit(self.data, "world.json", lambda w: w["calendar"].update(ticks=1000))
        self.assertIn("calendar.ticks", self.errors())

    def test_start_tick(self):
        edit(self.data, SCN, lambda sc: sc["start"].update(tick=4))
        self.assertIn("start.tick", self.errors())

    def test_builtin_override_and_disable(self):
        edit(self.data, "actions.json", lambda xs: xs + [{"name": "等待", "time": 2}, {"name": "丟棄", "disabled": True}])
        s = self.load()
        wait = s.builtin("wait")
        self.assertEqual((wait["time"], wait["target"]), (2, "here"))   # 只覆蓋有寫的欄位
        self.assertIsNone(s.builtin("drop"))
        self.assertIsNone(s.action("丟棄"))

    def test_other_cannot_be_disabled(self):
        edit(self.data, "actions.json", lambda xs: xs + [{"name": "其他", "disabled": True}])
        self.assertIn("不能拿掉", self.errors())

    def test_builtin_target_fixed(self):
        edit(self.data, "actions.json", lambda xs: xs + [{"name": "前往", "target": "npc"}])
        self.assertIn("target 必須是 exit", self.errors())

    def test_target_kinds(self):
        edit(self.data, "actions.json", lambda xs: xs + [
            {"name": "賞景", "target": "here", "ticks": 2},
            {"name": "翻書案", "target": "object", "objects": ["書案"]},
            {"name": "推拉", "target": ["object", "npc"]},
            {"name": "亂寫", "target": "none"}])
        self.assertIn("target 必須是", self.errors())

    def test_item_and_object_filters(self):
        edit(self.data, "actions.json", lambda xs: xs + [
            {"name": "翻書案", "target": "object", "objects": ["沒有這個"]},
            {"name": "吃東西", "target": "npc", "items": ["治療藥水"]}])
        err = self.errors()
        self.assertIn("沒有環境物「沒有這個」", err)
        self.assertIn("items（限定物品）只用於", err)

    def test_objects(self):
        edit(self.data, "loc_黑鐵鍛造坊.json", lambda loc: loc["objects"].append({"name": "巨龍懸賞令", "item": "沒有"}))
        err = self.errors()
        self.assertIn("和地點「橡木酒館」的環境物重複", err)
        self.assertIn("item「沒有」不是物品", err)

    def test_modes(self):
        edit(self.data, "world.json", lambda w: w["modes"].append(
            {"name": "爭執", "exit": {"name": "拂袖而去", "cost": {"player.status.生命": -5}}, "ticks": 1,
             "exit_when": "not npc"}))
        edit(self.data, "actions.json", lambda xs: xs + [
            {"name": "頂嘴", "target": "npc", "modes": ["爭執"], "effects": {"npc.信任": -2, "mode": "exit"}},
            {"name": "起爭執", "target": "npc", "effects": {"mode": {"enter": "爭執", "with": "npc"}}}])
        s = self.load()
        self.assertEqual(s.modes["爭執"]["exit"]["name"], "拂袖而去")
        edit(self.data, "world.json", lambda w: w["modes"].append({"name": "對峙"}))
        self.assertIn("exit 必填", self.errors())

    def test_mode_effect_validation(self):
        edit(self.data, "actions.json", lambda xs: xs + [
            {"name": "開打", "target": "npc", "effects": {"mode": {"enter": "戰鬥"}}}])
        self.assertIn("可用的模式：龍巢決戰", self.errors())

    def test_tag_time_multiplier_and_slot_events(self):
        def add(w):
            w["sheet"]["status"].append({"name": "心境", "type": "tag", "options": [
                {"name": "平常"}, {"name": "頓悟", "time_scale": 0.5}, {"name": "錯亂", "time_scale": 0}]})
        edit(self.data, "world.json", add)
        edit(self.data, "events.json", lambda xs: xs + [
            {"name": "黃昏鐘聲", "check_on": "slot", "when": "'黃昏' in time.crossed", "once": False,
             "fact": "遠處傳來暮鼓"}])
        self.assertIn("耗時倍率", self.errors())

    def test_continues_and_inherit(self):
        src = self.data / "worlds" / W / SCN
        sc = json.loads(src.read_text(encoding="utf-8"))
        sc.update(name="第二章", continues=["集結啟程"],
                  inherit={"skills": True, "items": ["治療藥水"], "rel": ["莉莉絲"], "flags": ["巨龍"]})
        (src.parent / "scn_第二章.json").write_text(json.dumps(sc, ensure_ascii=False), encoding="utf-8")
        self.assertEqual(load_scenario(self.data, f"{W}.第二章").meta["continues"], ["集結啟程"])
        sc.update(continues=["沒有"], inherit={"rel": ["路人"], "money": True})
        (src.parent / "scn_第二章.json").write_text(json.dumps(sc, ensure_ascii=False), encoding="utf-8")
        err = self.errors(f"{W}.第二章")
        self.assertIn("沒有劇本「沒有」", err)
        self.assertIn("沒有出場人物「路人」", err)
        self.assertIn("不認得的欄位「money」", err)

    def test_factions(self):
        def bad(w):
            w["factions"][0]["stances"] = {"王國": "盟友", "海盜": "敵對", "龍": "仇人"}
            w["factions"].append({"name": "海民", "motto": "x"})
        edit(self.data, "chr_巴林.json", lambda c: c.update(factions=["矮人", "山賊"]))
        edit(self.data, "actions.json", lambda xs: xs + [
            {"name": "招降", "target": "npc", "effects": {"npc.factions": "+獸人"}},
            {"name": "叛變", "target": "self", "effects": {"player.factions": "王國"}}])
        err = self.errors()
        for word in ("沒有陣營「山賊」", "沒有陣營「獸人」", "「player.factions」的值必須是"):
            self.assertIn(word, err)
        edit(self.data, "world.json", bad)     # world.json 有錯時先只報 world.json
        err = self.errors()
        for word in ("stances 不能寫自己", "stances 中沒有陣營「海盜」", "對「龍」的立場必須是", "不認得的欄位「motto」"):
            self.assertIn(word, err)

    def test_party_and_slot_skies(self):
        edit(self.data, SCN, lambda sc: sc["start"].update(party=["莉莉絲", "路人"]))
        edit(self.data, "world.json", lambda w: w["calendar"].update(
            time_slots=[["清晨", "黎明"], ["正午", "中午"], "黃昏", ["深夜", ""]], day_start=5))
        err = self.errors()
        self.assertIn("start.party（開局即同行的人物）：沒有出場人物「路人」", err)
        self.assertIn("時段「正午」的天色「中午」不是可用的天色", err)
        self.assertIn("calendar：不認得的欄位「day_start」", err)        # 0.8.0 拿掉了 day_start、time_mult
        edit(self.data, SCN, lambda sc: sc["start"].update(party=["莉莉絲"]))
        edit(self.data, "world.json", lambda w: (w["calendar"].pop("day_start"), w["calendar"].update(
            time_slots=[["清晨", "黎明"], ["正午", "白天"], "黃昏", ["深夜", ""]]), w)[-1])
        scen = self.load()
        self.assertEqual(scen.time_slots, ["清晨", "正午", "黃昏", "深夜"])   # 只寫名稱、天色空白都可以
        self.assertEqual(scen.slot_skies, ["黎明", "白天", "", ""])


class CombatFormatTest(unittest.TestCase):
    """戰鬥格式：world.json 的 combat、moves.json、enemies.json（劇本專屬另檔）、人物卡的 moves／on_defeat、spawn 效果。"""

    def setUp(self):
        self.data = _paths.copy_data(self)
        self.wd = self.data / "worlds" / W

    def write(self, name, obj):
        (self.wd / name).write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")

    def errors(self) -> str:
        with self.assertRaises(ValueError) as cm:
            load_scenario(self.data, SID)
        return str(cm.exception)

    def strip_world(self):
        """拿掉範例世界自己的戰鬥設定（招式、敵人、人物的招式、火蜥蜴來援），從頭寫測試用的。"""
        edit(self.data, "world.json", lambda w: w.pop("combat") and None)
        edit(self.data, "events.json", lambda e: [x for x in e if "spawn" not in x.get("effects", {})])
        for f in self.wd.glob("chr_*.json"):
            edit(self.data, f.name, lambda c: c.pop("moves", None) and None)
        self.write("moves.json", [])
        self.write("enemies.json", [])
        self.write("scn_屠龍遠征__quests.json", [])   # 「營地的隱患」要擊退火蜥蜴

    def test_valid(self):
        self.strip_world()
        edit(self.data, "world.json", lambda w: w.update(combat={"mode": "龍巢決戰", "hp": "生命", "initiative": "self.敏捷",
                                                                   "dying": {"status": "異常狀態", "option": "龍炎灼傷"}}))
        self.write("moves.json", [{"name": "斬擊", "hit": {"bonus": "self.力量 // 10", "vs": {"bonus": "foe.敏捷 // 10"}},
                                   "damage": "roll('1d6') + self.力量 // 20"},
                                  {"name": "包紮", "target": "ally", "heal": "roll('1d4')", "when": "foe.status.生命 < 30", "priority": 5}])
        self.write("enemies.json", [])
        self.write("scn_集結啟程__enemies.json", [{"name": "山賊", "status": {"生命": 20}, "moves": ["斬擊"], "flee_at": 5}])
        edit(self.data, "chr_巴林.json", lambda c: c.update(moves=["斬擊", "包紮"], on_defeat="captured"))
        edit(self.data, "scn_集結啟程__actions.json", lambda a: a + [{"name": "吹哨", "target": "here", "effects": {"spawn": {"山賊": "1 + roll('1d2')"}}}])
        scen = load_scenario(self.data, SID)
        self.assertEqual(list(scen.moves), ["斬擊", "包紮"])
        self.assertEqual(scen.enemies["山賊"]["flee_at"], 5)
        self.assertEqual(scen.combat["tiers"], [3, 1.5, 0.67, 0.33])
        self.assertEqual(scen.combat["enemy_actions"], 4)
        self.assertIsNone(load_scenario(self.data, f"{W}.屠龍遠征").enemies.get("山賊"))   # 劇本專屬的只在那個劇本

    def test_errors(self):
        self.strip_world()
        self.write("moves.json", [{"name": "斬擊", "target": "敵人"}])
        self.assertIn("有招式或敵人，但 world.json 沒有 combat", self.errors())
        edit(self.data, "world.json", lambda w: w.update(combat={"mode": "沒有", "hp": "異常狀態", "tiers": [1, 2, 3, 4],
                                                                   "enemy_actions": 0, "dying": {"status": "生命", "option": "x"}}))
        self.write("enemies.json", [{"name": "山賊", "moves": ["飛踢"], "flee_at": "1 +", "attrs": {"沒有": 1}}])
        edit(self.data, "chr_巴林.json", lambda c: c.update(moves=["飛踢"], on_defeat="surrender"))
        edit(self.data, "actions.json", lambda a: a + [{"name": "吹哨", "target": "here", "effects": {"spawn": {"海盜": 2, "山賊": 0}}}])
        err = self.errors()
        for msg in ("mode（戰鬥用哪個模式）必填", "hp（生命值用哪個狀態）必填", "tiers（位階差門檻）", "enemy_actions",
                    "dying（瀕死）", "招式「斬擊」：target 必須是", "damage（傷害）與 heal（治療）至少要寫一個",
                    "敵人「山賊」 的 moves：沒有招式「飛踢」", "敵人「山賊」 的 flee_at", "敵人「山賊」 的能力值「沒有」",
                    "人物「巴林」 的 moves：沒有招式「飛踢」", "on_defeat（戰敗時）", "spawn：沒有敵人「海盜」",
                    "spawn 的 山賊：數量必須是 1 以上"):
            self.assertIn(msg, err)


class GuideAndSchemaTest(unittest.TestCase):
    def test_schema_matches_loader(self):
        """CREATOR_SCHEMA.json 的欄位要和載入器認得的欄位一致（改格式時兩邊一起改）。"""
        import game_create as create
        import game_quests as quests
        import game_scenario as gs
        schema = _paths.ROOT / "CREATOR_SCHEMA.json"
        if not schema.exists():   # 文件暫時移出專案（格式改版期間），放回後這項檢查自動恢復
            self.skipTest("沒有 CREATOR_SCHEMA.json")
        defs = json.loads(schema.read_text(encoding="utf-8"))["$defs"]
        pairs = {"world": gs.WORLD_KEYS, "calendar": gs.CALENDAR_KEYS, "scenario": gs.SCENARIO_KEYS,
                 "start": gs.START_KEYS, "playable": gs.PLAYABLE_KEYS, "character": gs.CARD_KEYS,
                 "location": gs.LOCATION_KEYS, "exit": gs.EXIT_KEYS, "object": gs.OBJECT_KEYS,
                 "action": gs.ACTION_KEYS, "outcome": gs.OUTCOME_KEYS, "event": gs.EVENT_KEYS, "item": gs.ITEM_KEYS,
                 "keyword": gs.KEYWORD_KEYS, "ending": gs.ENDING_KEYS, "mode": gs.MODE_KEYS, "stat": gs.STAT_KEYS,
                 "tag_option": gs.TAG_OPTION_KEYS, "text_field": gs.TEXT_FIELD_KEYS, "relation": gs.RELATION_KEYS,
                 "faction": gs.FACTION_KEYS, "combat": gs.COMBAT_KEYS, "move": gs.MOVE_KEYS, "enemy": gs.ENEMY_KEYS,
                 "trade": gs.TRADE_KEYS, "shop_entry": gs.SHOP_KEYS, "on_give": gs.ON_GIVE_KEYS, "loot": gs.LOOT_KEYS,
                 "quest": quests.QUEST_KEYS, "item_use": gs.USE_KEYS, "generate": create.KINDS,
                 "narration": gs.NARRATION_KEYS, "director": gs.DIRECTOR_KEYS, "skeleton": gs.SKELETON_KEYS,
                 "act": gs.ACT_KEYS, "twist": gs.TWIST_KEYS, "agenda": gs.AGENDA_KEYS,
                 "stage": set(quests.STAGE_COMMON).union(*(n + o for n, o in quests.STAGE_TYPES.values()))}
        self.assertEqual(set(defs["stage"]["properties"]["type"]["enum"]), set(quests.STAGE_TYPES))
        self.assertEqual(defs["narration"]["properties"]["preset"]["enum"], list(gs.styles()))
        self.assertEqual(defs["director"]["properties"]["pacing"]["enum"], list(gs.PACINGS))
        for name, keys in pairs.items():
            self.assertEqual(set(defs[name]["properties"]), set(keys), name)
        self.assertEqual(set(defs["scenario"]["properties"]["inherit"]["properties"]), set(gs.INHERIT_KEYS))
        self.assertEqual(set(defs["target"]["enum"]), set(gs.TARGET_KINDS))
        self.assertEqual(set(defs["action"]["properties"]["builtin"]["enum"]), set(gs.BUILTINS))

    def test_minimal_world_from_guide(self):
        """說明書「最小可運作的世界」的範例真的能載入。"""
        data = _paths.temp_dir(self)
        w = data / "worlds" / "小鎮"
        w.mkdir(parents=True)
        files = {
            "world.json": {"name": "小鎮", "setting": "安靜的山間小鎮，鎮上只有一間茶館。",
                           "calendar": {"time_slots": ["早上", "下午", "晚上"]}},
            "loc_茶館.json": {"name": "茶館", "desc": "木造的小茶館，窗外是山。"},
            "chr_阿青.json": {"name": "阿青", "gender": "女", "age": 20, "brief": "茶館的老闆娘",
                             "schedule": {"default": "茶館"}},
            "scn_初遇.json": {"name": "初遇", "opening": "你推開茶館的門，風鈴響了一聲。", "start": {"location": "茶館"}},
        }
        for n, obj in files.items():
            (w / n).write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
        s = load_scenario(data, "小鎮.初遇")
        self.assertEqual(s.default_protagonist, "阿青")
        self.assertTrue(s.builtin("other"))


if __name__ == "__main__":
    unittest.main()
