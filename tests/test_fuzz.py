"""隨機操作測試：在三個範例世界與最小世界上，用固定亂數混合各種操作，每一步檢查狀態沒有亂掉。不需要模型。

操作：玩一回合、撤回、重做、存檔再讀檔（之後用讀回來的遊戲繼續）、回合中途取消、重寫敘事、安排出場與取消、
送客、AI 新增事物與移除、修改數值、接下任務、生成雜兵開戰。
每一步之後的不變條件：
- 目前狀態＝最新快照（回合之間的修改都有 _commit）。
- 記憶體裡的 Scenario 疊的 AI 新增事物＝狀態裡的生成物（沒有殘留、沒有消失）。
- 撤回後的狀態＝那一回合結束時的狀態；重做後＝撤回前；取消的回合什麼都沒變。
- 節與合併摘要只涵蓋現有的回合。
失敗時訊息附上世界、種子與操作紀錄，可以照著重現。
"""
import json
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # 用 -I 執行時也找得到 _paths
import _paths  # noqa: E402
import game_combat as combat  # noqa: E402
import game_create as create  # noqa: E402
from eng_llm import Cancelled  # noqa: E402
from game_game import Game  # noqa: E402
from game_rules import InvalidAction, RuleError, available_actions  # noqa: E402
from game_scenario import load_scenario  # noqa: E402
from game_state import build_ctx, present_npcs  # noqa: E402
import test_examples as ex  # noqa: E402
from test_examples import config, pick, snapshot  # noqa: E402

STEPS = 120
SEEDS = tuple(int(x) for x in os.environ.get("LOREBOX_FUZZ_SEEDS", "11,23,37,41,59").split(","))
EXPECTED = (InvalidAction, RuleError)   # 不合規定的操作會被拒絕，這是正常的


class StoppingLLM:
    """敘事寫到一半被取消。"""
    kind = "local"
    can_json = False
    last_stats = {}

    def stream(self, msgs, sampling, on_token, stop=None):
        on_token("寫到一半")
        raise Cancelled("已取消")


def strip(state):
    """比較狀態時略過玩家改的人物卡文字（overrides 刻意不隨撤回還原）。"""
    s = snapshot(state)
    s.pop("overrides", None)
    return s


def scen_ai_ids(scen) -> set:
    ids = {k for k in scen.characters if k.startswith(create.PREFIX)}
    ids |= {k for k in scen.locations if k.startswith(create.PREFIX)}
    ids |= {it["id"] for it in scen.items if str(it.get("id", "")).startswith(create.PREFIX)}
    quests = getattr(scen, "quests", None) or {}
    ids |= {k for k in (quests if isinstance(quests, dict) else {q["id"]: q for q in quests}) if k.startswith(create.PREFIX)}
    return ids


class Fuzzer:
    def __init__(self, test, data, sid, seed):
        self.t, self.data, self.sid, self.seed = test, data, sid, seed
        self.rng = random.Random(seed)
        random.seed(seed)   # Game.play 的擲骰種子取自全域亂數：固定下來，失敗才能照種子重現
        self.g = Game(load_scenario(data, sid), None, config())
        self.log: list[str] = []
        self.hist = [strip(self.g.state)]          # hist[i]：第 i 回合結束時（含回合之間的修改）的狀態
        self.redo_states: list = []                 # 撤回前的狀態，重做時比對
        self.dir = _paths.temp_dir(test)
        self.n = 0

    def fail(self, msg):
        self.t.fail(f"{msg}\n世界 {self.sid}、種子 {self.seed}，操作：\n  " + "\n  ".join(self.log[-25:]))

    def check(self):
        g = self.g
        if strip(g.state) != strip(g._snapshot()):
            self.fail("目前狀態和最新快照不同（回合之間的修改沒有 _commit？）")
        want = {x["id"] for x in create.entries(g.state)}
        have = scen_ai_ids(g.scen)
        if want != have:
            self.fail(f"Scenario 疊的生成物 {sorted(have)} 和狀態裡的 {sorted(want)} 不同")
        if g.state["turn"] != len(g.turns) - 1:
            self.fail(f"state.turn={g.state['turn']}，回合數 {len(g.turns) - 1}")
        last = len(g.turns) - 1
        for s in g.sections:
            if s["to"] > last:
                self.fail(f"節涵蓋到第 {s['to']} 回合，但只有 {last} 回合")
        if len(self.hist) != len(g.turns):
            self.fail(f"內部紀錄 {len(self.hist)} 筆，回合 {len(g.turns)}")

    def committed(self):
        self.hist[-1] = strip(self.g.state)
        self.redo_states = []

    # === 操作 ===
    def op_play(self):
        g = self.g
        if g.state.get("ending"):
            return self.op_undo()
        forced = pick(g, self.rng)
        self.log.append(f"play {forced}")
        g.play("", lambda t: None, forced=forced)
        self.hist.append(strip(g.state))
        self.redo_states = []

    def op_undo(self):
        g = self.g
        self.log.append("undo")
        before = strip(g.state)
        if g.undo() is None:
            return
        self.hist.pop()
        self.redo_states.append(before)
        if strip(g.state) != self.hist[-1]:
            self.fail("撤回後的狀態不是上一回合結束時的狀態")

    def op_redo(self):
        g = self.g
        self.log.append("redo")
        if g.redo() is None:
            if self.redo_states:
                self.fail("還有可以重做的回合，redo 卻回傳 None")
            return
        want = self.redo_states.pop()
        self.hist.append(strip(g.state))
        if strip(g.state) != want:
            self.fail("重做後的狀態和撤回前不同")

    def op_saveload(self):
        g = self.g
        self.n += 1
        self.log.append("save+load")
        path = g.save(self.dir / f"f{self.n}.json")
        g2 = Game.load(path, self.data, None, config())
        if strip(g2.state) != strip(g.state):
            self.fail("讀檔後的狀態和存檔前不同")
        if len(g2.turns) != len(g.turns):
            self.fail("讀檔後的回合數不同")
        for i, rec in enumerate(g2.turns[1:], 1):
            if strip(rec["state"]) != strip(g.turns[i]["state"]):
                self.fail(f"讀檔後第 {i} 回合的快照不同")
        if [s["to"] for s in g2.sections] != [s["to"] for s in g.sections]:
            self.fail("讀檔後的節不同")
        self.g = g2
        self.hist = [strip(self.g.initial_state)] + [strip(r["state"]) for r in self.g.turns[1:]]
        self.redo_states = []   # 重做紀錄不寫進存檔

    def op_cancel(self):
        g = self.g
        if g.state.get("ending"):
            return
        self.log.append("cancelled turn")
        before, turns, redo = strip(g.state), len(g.turns), len(g.redo_stack)
        g.llm = StoppingLLM()
        try:
            g.play("", lambda t: None, forced=pick(g, self.rng))
        except Cancelled:
            pass
        else:
            self.fail("回合沒有被取消")
        finally:
            g.llm = None
        if strip(g.state) != before or len(g.turns) != turns or len(g.redo_stack) != redo:
            self.fail("取消的回合改到了狀態、回合紀錄或重做紀錄")

    def op_reroll(self):
        g = self.g
        if len(g.turns) < 2:
            return
        self.log.append("reroll")
        before = strip(g.state)
        g.reroll(lambda t: None)
        self.redo_states = []
        # 離線時重寫不會拿掉互動過的東西；只可能拿掉這一回合偵測到、沒互動過的生成物
        if strip(g.state) != before:
            self.hist[-1] = strip(g.state)

    def op_summon(self):
        g = self.g
        here = set(present_npcs(g.state))
        cands = [c for c, n in g.state["npcs"].items() if c not in here and n.get("alive", True)]
        if not cands:
            return
        c = self.rng.choice(cands)
        self.log.append(f"summon {c}")
        try:
            g.summon(c, "測試")
        except EXPECTED:
            return
        self.committed()
        if self.rng.random() < 0.3:
            self.log.append(f"cancel_summon {c}")
            g.cancel_summon(c)
            self.committed()

    def op_send_off(self):
        g = self.g
        here = present_npcs(g.state)
        if not here:
            return
        c = self.rng.choice(here)
        self.log.append(f"send_off {c}")
        try:
            g.send_off(c, "測試")
        except EXPECTED:
            return
        self.committed()

    def op_create(self):
        g = self.g
        kind = self.rng.choice(["character", "item", "location"])
        name = f"測試{kind[:2]}{self.n}{self.rng.randint(0, 999)}"
        self.n += 1
        fields = {"name": name, "brief": "隨機測試建立的", "desc": "隨機測試建立的", "gender": ""}
        if kind == "item":
            fields["archetype"] = "雜物"
        self.log.append(f"create {kind} {name}")
        try:
            g.create_entity(kind, fields)
        except EXPECTED:
            return
        self.committed()

    def op_remove_created(self):
        g = self.g
        xs = create.visible(g.state)
        if not xs:
            return
        x = self.rng.choice(xs)
        self.log.append(f"remove_created {x['id']}")
        try:
            g.remove_created(x["id"])
        except EXPECTED:
            return
        self.committed()

    def op_edit_stats(self):
        g = self.g
        attrs = sorted(g.scen.attr_defs)
        if not attrs:
            return
        a = self.rng.choice(attrs)
        self.log.append(f"edit_stats player.{a}")
        try:
            g.edit_stats({f"player.{a}": self.rng.randint(0, 100)})
        except EXPECTED:
            return
        self.committed()

    def op_accept(self):
        g = self.g
        qs = [q for q, v in (g.state.get("quests") or {}).items() if v.get("status") == "pending"]
        if not qs:
            return
        q = self.rng.choice(qs)
        self.log.append(f"accept {q}")
        try:
            g.accept_quest(q)
        except EXPECTED:
            return
        self.committed()

    def op_spawn(self):
        g = self.g
        if not g.scen.combat or not g.scen.enemies or combat.active(g.scen, g.state) or g.state.get("ending"):
            return
        enemy = self.rng.choice(sorted(g.scen.enemies))
        self.log.append(f"spawn {enemy}")
        combat.spawn(g.scen, g.state, build_ctx(g.scen, g.state), {enemy: 1}, self.rng, "測試")
        g._commit()
        self.committed()

    OPS = (("op_play", 10), ("op_undo", 3), ("op_redo", 2), ("op_saveload", 2), ("op_cancel", 1), ("op_reroll", 1),
           ("op_summon", 2), ("op_send_off", 1), ("op_create", 2), ("op_remove_created", 1), ("op_edit_stats", 1),
           ("op_accept", 1), ("op_spawn", 1))

    def run(self, steps):
        names = [n for n, w in self.OPS for _ in range(w)]
        self.check()
        for _ in range(steps):
            op = self.rng.choice(names)
            try:
                getattr(self, op)()
            except AssertionError:
                raise
            except Exception as e:   # noqa: BLE001  非預期的例外就是 Bug
                self.log.append(f"!! {type(e).__name__}: {e}")
                self.fail(f"{op} 丟出非預期的例外 {type(e).__name__}: {e}")
            self.check()


class FuzzTests(unittest.TestCase):
    def test_random_operations(self):
        ew = ex.ExampleWorldTests()
        ew.addCleanup = self.addCleanup
        for data, world in ew.worlds():
            for sid in ew.scenarios(data, world):
                for seed in SEEDS:
                    with self.subTest(sid=sid, seed=seed):
                        Fuzzer(self, data, sid, seed).run(STEPS)


if __name__ == "__main__":
    unittest.main()
