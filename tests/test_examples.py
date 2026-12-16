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
from game_rules import available_actions  # noqa: E402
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
    return {"action": act["id"], "target": rng.choice(refs)}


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


if __name__ == "__main__":
    unittest.main()
