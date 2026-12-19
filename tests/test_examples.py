"""內建範例世界（赤焰龍谷、太虛仙途、星見學園）與最小測試世界的通用檢查。不需要模型。

每個世界都要：工坊驗證 0 錯誤、每個劇本的每位主角與自創主角都能開局、用固定亂數跑十幾回合
（有戰鬥的世界加一場生成雜兵的戰鬥）、畫面資料產生得出來、存讀檔前後狀態相同、範本和世界同步。
這裡只用載入後的資料挑行動與敵人，不寫死世界內容；世界內容的假設放在 test_world。
"""
import ast
import json
import os
import random
import shutil
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # 用 -I 執行時也找得到 _paths
import _paths  # noqa: E402
import game_combat as combat  # noqa: E402
import sys_appinfo as appinfo  # noqa: E402
import ws_templates as tpl  # noqa: E402
import ws_workshop as workshop  # noqa: E402
from game_game import Game  # noqa: E402
from game_rules import available_actions, with_item_options  # noqa: E402
from game_scenario import list_scenarios, load_scenario, scenario_warnings  # noqa: E402
from game_state import build_ctx  # noqa: E402

SKIP_BUILTINS = {"other"}   # 「其他」要靠模型才有意義


def config() -> dict:
    return appinfo.default_config()


def snapshot(x):
    return json.loads(json.dumps(x, ensure_ascii=False))


def app_for(game):
    """不開伺服器的 App，只用來產生畫面資料（view、current）。"""
    import app
    a = app.App.__new__(app.App)
    a.cfg, a.load_problem, a.clients, a._game, a.debug, a.offline = config(), "", {}, game, False, True
    a.engine, a._next_cache, a.llm, a.frozen = {"state": "offline", "message": ""}, (None, None), None, None
    return a


def pick(game, rng):
    acts = [(a, refs) for a, refs in available_actions(game.scen, game.state)
            if a.get("builtin") not in SKIP_BUILTINS and refs]
    act, refs = rng.choice(acts)
    out = {"action": act["id"], "target": rng.choice(refs)}
    if act.get("with_item"):   # 組合互動：畫面上會再選一件物品
        out["item"] = rng.choice(with_item_options(game.state, act))
    return out


def play(game, rng, turns: int, view=None) -> int:
    n = 0
    for _ in range(turns):
        if game.state.get("ending"):
            break
        game.play("", lambda t: None, forced=pick(game, rng))
        n += 1
        if view:
            view.view()
            view.current()
    return n


class ExampleWorldTests(unittest.TestCase):
    def worlds(self):
        """(資料夾, 世界 ID)：三個範例世界在玩家的 data，最小世界在暫存副本。"""
        mini = _paths.temp_dir(self)
        shutil.copytree(_paths.ROOT / "tests" / "fixtures" / "worlds", mini / "worlds")
        return [(_paths.DATA, w) for w in _paths.EXAMPLES] + [(mini, "mini")]

    def scenarios(self, data, world):
        return [sid for sid, _ in list_scenarios(data) if sid.split(".")[0] == world]

    def test_validate_and_load(self):
        for data, world in self.worlds():
            with self.subTest(world=world):
                v = workshop.validate(data, world)
                self.assertTrue(v["ok"], v["errors"])
                self.assertEqual(v["warnings"], [])
                sids = self.scenarios(data, world)
                self.assertTrue(sids)
                for sid in sids:
                    self.assertEqual(scenario_warnings(load_scenario(data, sid)), [], sid)

    def test_every_protagonist_starts(self):
        """每位可選主角、自創主角都能開局並玩一回合。"""
        rng = random.Random(7)
        for data, world in self.worlds():
            for sid in self.scenarios(data, world):
                scen = load_scenario(data, sid)
                starts = [{"protagonist": p["id"]} for p in scen.playable] + [{"custom": {"name": "測試旅人"}}]
                for kw in starts:
                    with self.subTest(sid=sid, start=kw):
                        g = Game(load_scenario(data, sid), None, config(), **kw)
                        app_for(g).view()
                        self.assertEqual(play(g, rng, 1), 1)

    def test_play_save_load_undo(self):
        """固定亂數跑 15 回合：每回合都產生畫面資料；存讀檔後狀態相同、撤回再重做回到原狀。"""
        for data, world in self.worlds():
            for sid in self.scenarios(data, world):
                with self.subTest(sid=sid):
                    rng = random.Random(sum(map(ord, sid)))
                    g = Game(load_scenario(data, sid), None, config())
                    play(g, rng, 15, app_for(g))
                    d = _paths.temp_dir(self)
                    g2 = Game.load(g.save(d / "t.json"), data, None, config())
                    self.assertEqual(g2.state, g.state)
                    self.assertEqual(len(g2.turns), len(g.turns))
                    if len(g.turns) > 1:
                        after = snapshot(g.state)
                        g.undo()
                        g.redo()
                        self.assertEqual(g.state, after)

    def test_combat_where_available(self):
        """有戰鬥的世界：生成雜兵後一路出招，戰鬥要在 25 回合內結束（勝、逃或主角倒下），存讀檔不壞。"""
        fought = []
        for data, world in self.worlds():
            for sid in self.scenarios(data, world):
                scen = load_scenario(data, sid)
                if not scen.combat or not scen.enemies:
                    continue
                with self.subTest(sid=sid):
                    rng = random.Random(3)
                    g = Game(scen, None, config())
                    enemy = sorted(scen.enemies)[0]
                    combat.spawn(g.scen, g.state, build_ctx(g.scen, g.state), {enemy: 2}, rng, "測試")
                    g._commit()
                    self.assertTrue(combat.active(g.scen, g.state))
                    view = app_for(g)
                    for _ in range(25):
                        if not combat.active(g.scen, g.state) or g.state.get("ending"):
                            break
                        g.play("", lambda t: None, forced=pick(g, rng))
                        view.view()
                    self.assertFalse(combat.active(g.scen, g.state) and not g.state.get("ending"), "戰鬥沒有結束")
                    d = _paths.temp_dir(self)
                    self.assertEqual(Game.load(g.save(d / "c.json"), data, None, config()).state, g.state)
                    fought.append(world)
        self.assertTrue({_paths.WORLD, _paths.WORLD_XIAN} <= set(fought), fought)

    def test_auto_route(self):
        """自動尋路（0.12.0）：有地圖的世界從起點挑最遠的地點，畫面列出的路線送出後走到終點或途中停下，撤回後復原。"""
        walked = []
        for data, world in self.worlds():
            for sid in self.scenarios(data, world)[:1]:
                g = Game(load_scenario(data, sid), None, config())
                routes = app_for(g).view()["routes"]
                if not routes:
                    continue
                with self.subTest(sid=sid):
                    r = max(routes, key=lambda x: x["hops"])
                    before = snapshot(g.state)
                    rec = g.play("", lambda t: None,
                                 forced={"action": r["action"], "target": r["first"], "goal": r["id"]})
                    here = g.state["location"]
                    self.assertTrue(here == r["id"] or any("停了下來" in f or "還沒到" in f for f in rec["result"]["facts"]),
                                    rec["result"]["facts"])
                    g.undo()
                    self.assertEqual(snapshot(g.state)["location"], before["location"])
                    walked.append(world)
        self.assertTrue(walked)

    def test_relations_graph_and_health(self):
        """人際關係圖（0.12.0）：每個世界都畫得出來（mini 沒有陣營），隱藏的關係數值不送出；
        情境健康度：玩一回合後回合資料有各部分的 token 與預算。"""
        for data, world in self.worlds():
            sid = self.scenarios(data, world)[0]
            with self.subTest(sid=sid):
                g = Game(load_scenario(data, sid), None, config())
                a = app_for(g)
                graph = a.relations_graph()
                self.assertTrue(graph["nodes"][0]["player"])
                ids = {n["id"] for n in graph["nodes"]}
                self.assertTrue(all(e["from"] in ids and e["to"] in ids for e in graph["edges"]))
                hidden = [sd.get("name", k) for k, sd in g.scen.relation_defs.items() if sd.get("hidden")]
                for e in graph["edges"]:
                    self.assertFalse(any(f"{h}：" in e["text"] for h in hidden), e)
                g.play("", lambda t: None, forced=pick(g, random.Random(1)))
                import app as appmod
                t = appmod.turn_view(g.turns[-1])
                self.assertTrue(t["budget"] and t["prompt_parts"])
                self.assertGreater(t["prompt_parts"]["系統設定"], 0)

    def test_templates_match_worlds(self):
        """三個範例世界都有範本，內容和世界同步（世界改了要重新產生範本）。"""
        ids = {t["id"] for t in tpl.list_templates()}
        for world in _paths.EXAMPLES:
            with self.subTest(world=world):
                self.assertIn(world, ids)
                text = tpl.make_template(_paths.DATA / "worlds" / world)
                self.assertEqual(tpl.load(world)["files"], ast.literal_eval(text)["files"],
                                 rf"tpl_{world}.py 和世界不同：執行 bin\python\python.exe -I -B src\tool_make_template.py {world}")

    def test_new_world_from_each_template(self):
        """從每個範本新增世界，驗證通過、能開局。"""
        data = _paths.temp_dir(self)
        (data / "worlds").mkdir()
        for world in _paths.EXAMPLES:
            with self.subTest(world=world):
                wid = tpl.create_world(data, world)
                self.assertTrue(workshop.validate(data, wid)["ok"])
                sid = self.scenarios(data, wid)[0]
                Game(load_scenario(data, sid), None, config())


    def test_rename_every_kind(self):
        """0.13.1：每個範例世界、每一種清單（陣營、任務、招式、敵人、模式、能力值、狀態、關係值、結局……）各挑
        被引用最多的一項改 ID，改完驗證要通過、舊 ID 不能再有確定種類的引用，而且開得了局。"""
        import ws_refs
        for world in _paths.EXAMPLES:
            data = _paths.temp_dir(self)
            (data / "worlds").mkdir()
            wid = tpl.create_world(data, world)
            sid = self.scenarios(data, wid)[0]
            wd = data / "worlds" / wid
            for kind in ws_refs.KINDS:
                if kind in ("character", "location"):
                    continue
                ids = sorted({ws_refs._entry_id(x) for p, path in ws_refs._containers(wd, kind)
                              for x in (ws_refs._dig(ws_refs.ws._read_quiet(p), path) or [])} - {None})
                ids = [i for i in ids if i.isidentifier()]
                if not ids:
                    continue
                eid = max(ids, key=lambda i: len(ws_refs.find(data, wid, i, kind=kind)))
                with self.subTest(world=world, kind=kind, id=eid):
                    ws_refs.rename(data, wid, kind, eid, f"{eid}改", apply=True)
                    v = workshop.validate(data, wid)
                    self.assertTrue(v["ok"], (kind, eid, v["errors"][:5]))
                    left = [h for h in ws_refs.find(data, wid, eid, kind=kind) if h["how"] != "text" and not h.get("unsure")]
                    self.assertEqual(left, [], (kind, eid))
            Game(load_scenario(data, sid), None, config())

    def test_workshop_roundtrip(self):
        """0.11.2：每個範本新增的世界都走一次工坊流程：改人物 ID → 刪除地點並把引用改指向起點 → 驗證 → 開局
        → 匯出 zip → 匯入到另一個資料夾 → 驗證。三個世界的寫法不同，任一步壞掉都是工坊的 Bug。"""
        import ws_refs
        for world in _paths.EXAMPLES:
            with self.subTest(world=world):
                data = _paths.temp_dir(self)
                (data / "worlds").mkdir()
                wid = tpl.create_world(data, world)
                sid = self.scenarios(data, wid)[0]
                scen = load_scenario(data, sid)
                hero = scen.playable[0]["id"]
                npc = next(c for c in scen.characters if c != hero and not scen.characters[c].get("minor"))
                ws_refs.rename(data, wid, "character", npc, f"{npc}改", apply=True)
                v = workshop.validate(data, wid)
                self.assertTrue(v["ok"], (npc, v["errors"]))
                scen = load_scenario(data, sid)
                start = scen.meta["start"]["location"]
                homes = {p.get("home") or p.get("location") for p in scen.playable} | {start}
                loc = next(x for x in sorted(scen.locations) if x not in homes)
                ws_refs.remove(data, wid, "location", loc, "retarget", start, apply=True)
                workshop.delete(data, wid, next(p.name for p in (data / "worlds" / wid).glob(f"loc_{loc}.json")))
                v = workshop.validate(data, wid)
                self.assertTrue(v["ok"], (loc, v["errors"]))
                # 0.12.0：刪除一個不是貨幣的物品並一併移除引用
                scen = load_scenario(data, sid)
                text = "".join(f.read_text(encoding="utf-8") for f in (data / "worlds" / wid).glob("*.json"))
                item = next((i for i in sorted(it["id"] for it in scen.items) if f"inv.{i}" not in text), None)   # 運算式要手動改
                if item:
                    ws_refs.remove(data, wid, "item", item, "strip", apply=True)
                    v = workshop.validate(data, wid)
                    self.assertTrue(v["ok"], (item, v["errors"]))
                g = Game(load_scenario(data, sid), None, config())
                play(g, random.Random(5), 5)
                z = workshop.export_world(data, wid, _paths.temp_dir(self))
                other = _paths.temp_dir(self)
                (other / "worlds").mkdir()
                got = workshop.import_world(other, z)
                v = workshop.validate(other, got.get("id") or got.get("world"))
                self.assertTrue(v["ok"], v["errors"])


if __name__ == "__main__":
    unittest.main()
