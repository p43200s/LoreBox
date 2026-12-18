"""開發者主控台（0.13.0 起取代終端機版；給開發與自動測試用，不是玩家介面）。

用法（一律用 bin\\python）：
  python -I -B src\\main.py --offline                不載入模型，只用 /do 指令測試數值
  python -I -B src\\main.py --script 檔案.txt         依序執行檔案中的每一行輸入
  python -I -B src\\main.py --json                   每回合多輸出一行「JSON {...}」：回合狀態與內部狀態
  python -I -B src\\main.py --scenario 世界.劇本 --as 莉莉絲 --legacy   指定劇本、主角，帶入上一章最新的傳承
  python -I -B src\\main.py --load 存檔.json          從存檔接著玩

一律開新局（或 --load 指定的存檔），不讀也不寫自動存檔，不會蓋掉玩家的進度。
沒有 --script 時，和網頁版同時執行會被拒絕（兩邊會搶同一個模型伺服器）。
"""
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parent
sys.path.insert(0, str(SRC))  # 嵌入式 Python 不會自動加入腳本目錄

import argparse  # noqa: E402
import json  # noqa: E402
import time  # noqa: E402

import sys_appinfo as appinfo  # noqa: E402
import game_export  # noqa: E402
import game_items as items  # noqa: E402
import game_relations as relations  # noqa: E402
from game_game import Game  # noqa: E402
from game_heavy import ConfirmNeeded  # noqa: E402
from game_prompts import OUTCOME_TEXT  # noqa: E402
from game_rules import (InvalidAction, RuleError, actions_now, available_actions, check_text,  # noqa: E402
                        mode_name, target_options, visible)
from game_rules import target_name as rules_target_name  # noqa: E402
from game_scenario import list_scenarios, load_scenario  # noqa: E402
from game_state import present_npcs, time_text  # noqa: E402
from eng_llm import LLMClient, LLMError  # noqa: E402
from eng_server import LlamaServer, ServerError  # noqa: E402

DATA, SAVES, LOGS = appinfo.DATA, appinfo.SAVES, appinfo.LOGS   # 路徑都在 sys_appinfo.py

HELP = """指令（其他任何輸入都當作主角的行動，經過意圖解析）：
  /s                   完整數值              /a        目前可用的行動與對象
  /do 行動 [對象] [輸入] 直接指定行動，跳過意圖解析（例：/do 喝酒請客 莉莉絲、/do 前往 黑鐵鍛造坊）
  /hint                產生下一步建議，之後輸入編號即可選擇
  /say 輸入            用「對話」模式送出（不會判成邀請、贈送這類重行動）
  /yes                 執行上一個要確認的重行動
  /u  /redo            撤回、重做           /r        重寫上一回合敘事（數值結果不變）
  /save 檔名  /load 檔名  存檔、讀檔（data\\saves 底下；不帶檔名列出這個劇本的存檔）
  /m                   長期記憶              /state    印出目前的狀態 JSON
  /debug               切換除錯資訊（意圖、事實、關鍵字、Token；完整 prompt 寫進 _logs\\last_prompt.json）
  /q                   離開"""


class Console:
    def __init__(self, game: Game, script: list[str] | None, as_json: bool):
        self.game = game
        self.script = script
        self.as_json = as_json
        self.debug = False
        self.confirm: tuple | None = None   # 要確認的重行動 (輸入, 行動)，/yes 執行
        self.mem_log_seen = 0

    # --- 顯示 ---

    def out(self, text: str = "", end: str = "\n") -> None:
        print(text, end=end, flush=True)

    def status_line(self) -> str:
        g, s = self.game, self.game.state
        who = "、".join(s["npcs"][c]["name"] for c in present_npcs(s)) or "無"
        p = s["player"]
        stats = "  ".join([f"{sd['name']} {p[k]}" for k, sd in g.scen.attr_defs.items() if not sd.get("hidden")]
                          + [f"{sd['name']} {p['status'][k]}" for k, sd in g.scen.status_defs.items()
                             if not sd.get("hidden")])
        mode = mode_name(g.scen, s)
        return (f"── {time_text(g.scen, s)}｜{g.scen.locations[s['location']]['name']}｜在場：{who}"
                + (f"｜{mode}" if mode else "") + f"｜{stats} ──")

    def show_full_status(self) -> None:
        g, s = self.game, self.game.state
        self.out(self.status_line())
        for cid, npc in s["npcs"].items():
            parts = []
            for k, sd in g.scen.relation_defs.items():
                if sd.get("hidden"):
                    continue
                v = relations.to_player(g.scen, s, cid)[k]
                tier = g.scen.tier_label("relation", k, v)
                parts.append(f"{sd['name']} {v}" + (f"（{tier}）" if tier else ""))
            loc = g.scen.locations.get(npc["location"], {}).get("name") or "不在附近"
            self.out(f"  {npc['name']} @ {loc}：" + "  ".join(parts))
        cat = items.catalog(g.scen)
        held = [cat[i]["name"] + (f"×{n}" if n > 1 else "") for i, n in s.get("inv", {}).items() if i in cat]
        if held:
            self.out(f"  隨身物品：{'、'.join(held)}")
        flags = [k for k, v in s["flags"].items() if v]
        if flags:
            self.out(f"  旗標：{', '.join(flags)}")

    def show_actions(self) -> None:
        g = self.game
        for a, targets in available_actions(g.scen, g.state):
            self.out(f"  {a['id']:<11}{a['name']}  →  {'、'.join(self.target_name(t) for t in targets)}")
        locked = [a["name"] for a in actions_now(g.scen, g.state)
                  if visible(g.state, a) and not target_options(g.scen, g.state, a)]
        if locked:
            self.out(f"  （目前不可用：{'、'.join(locked)}）")

    def target_name(self, ref) -> str:
        if ref in ("self", "here"):
            return {"self": "自己", "here": "這裡"}[ref]
        return rules_target_name(self.game.scen, self.game.state, ref)

    def show_verdict(self, rec: dict) -> None:
        r, intent = rec["result"], rec["intent"]
        head = r["action_name"] + (f" → {r['target_name']}" if r["target_name"] else "")
        c = r["check"]
        if c:
            head += f"｜{check_text(c)} → {OUTCOME_TEXT[c['outcome']]}"
        self.out(f"〔{head}〕")
        for name in r.get("revealed_names", []):
            self.out(f"〔解開秘密：{name}〕")
        parts = []
        me = self.game.state["player"]["name"]
        for d in r["deltas"]:
            if isinstance(d["after"], bool):
                continue
            who = d["who"] if d["who"] and d["who"] != me else ""
            if d.get("whom") and d["whom"] != me:
                who = f"{d['who']}→{d['whom']}"
            name = (who + "・" if who else "") + d["label"]
            if d["owner"] == "tags":
                parts += [f"{name} +{x}" for x in d["after"] if x not in d["before"]]
                parts += [f"{name} −{x}" for x in d["before"] if x not in d["after"]]
                continue
            parts.append(f"{name} {d['after'] - d['before']:+d}")
        if parts:
            self.out("〔" + "　".join(parts) + "〕")
        if self.debug:
            self.out(f"  [意圖] {json.dumps(intent, ensure_ascii=False)}")
            if r["facts"]:
                self.out("  [事實] " + "／".join(r["facts"]))
            self.show_memory_log()

    def show_memory_log(self) -> None:
        log = self.game.memory_log
        for line in log[self.mem_log_seen:]:
            self.out(f"  [記憶] {line}")
        self.mem_log_seen = len(log)

    def show_memory(self) -> None:
        st = self.game.memory_status()
        a, b = st["window"]
        self.out(f"原文視窗：第 {a}～{b} 回合（第 0 回合為開場白）　摘要次數：{st['summary_count']}"
                 + ("　（摘要整理中…）" if st["busy"] else ""))
        self.out("【前情摘要】\n" + (st["summary"] or "（尚無，回合數還沒超過原文視窗）"))
        self.out("【大事記】")
        for e in st["chronicle"] or [{"when": "", "text": "（尚無）"}]:
            self.out(f"  {e['when']}　{e['text']}")
        self.show_memory_log()

    def show_narrate_stats(self, rec: dict) -> None:
        if self.debug and rec.get("lore"):
            self.out(f"  [關鍵字] {'、'.join(rec['lore'])}")
        if self.debug and rec.get("narrate_stats"):
            st = rec["narrate_stats"]
            self.out(f"  [敘事] {st['seconds']}s，prompt {st['prompt_tokens']}（快取 {st['cached_tokens']}），"
                     f"生成 {st['gen_tokens']} tokens，{st['tok_per_s']} tok/s")

    def show_json(self, rec: dict | None = None) -> None:
        self.out("JSON " + json.dumps(self.game.debug_state(rec), ensure_ascii=False))

    def write_prompt(self) -> None:
        if self.game.last_messages:
            LOGS.mkdir(exist_ok=True)
            (LOGS / "last_prompt.json").write_text(
                json.dumps(self.game.last_messages, ensure_ascii=False, indent=1), encoding="utf-8")

    # --- 主迴圈 ---

    def read_input(self) -> str | None:
        if self.script is not None:
            if not self.script:
                return None
            line = self.script.pop(0)
            self.out(f"\n> {line}")
            return line
        try:
            return input("\n> ").strip()
        except (EOFError, KeyboardInterrupt):
            return None

    def run(self) -> None:
        g = self.game
        self.out(f"\n═══ {g.scen.name} ═══　（輸入 /help 查看指令）\n")
        self.out(g.turns[-1]["narration"])
        self.out("\n" + self.status_line())
        while True:
            line = self.read_input()
            if line is None or line in ("/q", "/quit"):
                break
            if not line:
                continue
            try:
                if line.isdigit() and self.game.suggestions:
                    self.pick_suggestion(int(line))
                elif line.startswith("/"):
                    self.command(line)
                else:
                    self.turn(line)
            except (InvalidAction, RuleError, LLMError, ValueError) as e:
                self.out(f"（{e}）")

    def turn(self, text: str, forced: dict | None = None, mode: str = "act") -> None:
        self.confirm = None
        try:
            rec = self.game.play(text, self.on_token, forced=forced, before_narrate=self.before_narrate, mode=mode,
                                 on_event=lambda e: self.out(f"\n（重寫中 {e['attempt']}/{e['max']}）\n"))
        except KeyboardInterrupt:
            self.out("\n（已取消本回合，狀態已還原）")
            return
        except ConfirmNeeded as e:   # 重行動沒有明說：回合不成立
            self.confirm = (text, {k: v for k, v in e.intent.items() if k in ("action", "target", "item", "goal") and v})
            self.out(f"（要執行「{e.label}」嗎？輸入 /yes 執行，或用 /say 改成對話）")
            if self.as_json:
                print("JSON " + json.dumps({"confirm": e.label, "intent": self.confirm[1]}, ensure_ascii=False), flush=True)
            self.write_prompt()
            return
        self.out("\n")
        if self.game.llm is not None:   # 回合後整理：AI 新增事物、伏筆、動機、幕後場景（和網頁版相同，不產生建議）
            try:
                after = self.game.after_turn(suggest=False)
                for c in after["created"]:
                    self.out(f"（新登場：{c['name']}）")
                if after.get("backstage"):
                    self.out(f"〔幕後・{after['backstage']['name']}〕{after['backstage']['text']}")
            except LLMError as e:
                self.out(f"（回合後整理失敗：{e}）")
        self.show_narrate_stats(rec)
        end = rec["result"].get("ending")
        if end:
            self.out(f"══════ 結局：{end['name']}（{end['kind']}） ══════")
        else:
            self.out(self.status_line())
        if self.as_json:
            self.game.wait_memory()
            self.show_json(rec)
        self.write_prompt()

    def before_narrate(self, rec: dict) -> None:
        self.show_verdict(rec)
        self.out("")

    def on_token(self, tok: str) -> None:
        self.out(tok, end="")

    def command(self, line: str) -> None:
        g = self.game
        cmd, _, arg = line.partition(" ")
        arg = arg.strip()
        if cmd in ("/help", "/h", "/?"):
            self.out(HELP)
        elif cmd == "/s":
            self.show_full_status()
        elif cmd == "/hint":
            self.show_suggestions()
        elif cmd == "/m":
            self.show_memory()
        elif cmd == "/a":
            self.show_actions()
        elif cmd == "/do":
            self.do_command(arg)
        elif cmd == "/say":
            self.turn(arg, mode="say") if arg else self.out("（/say 後面接要說的話）")
        elif cmd == "/yes":
            if self.confirm:
                text, forced = self.confirm
                self.turn(text, forced=forced)
            else:
                self.out("（沒有要確認的行動）")
        elif cmd == "/state":
            self.show_json()
        elif cmd in ("/u", "/undo"):
            rec = g.undo()
            self.out(f"（已撤回：{rec['input']}）" if rec else "（沒有可撤回的回合）")
            self.out(self.status_line())
        elif cmd == "/redo":
            rec = g.redo()
            self.out(f"（已重做：{rec['input']}）" if rec else "（沒有可重做的回合）")
            self.out(self.status_line())
        elif cmd in ("/r", "/reroll"):
            self.out("")
            try:
                rec = g.reroll(self.on_token)
            except KeyboardInterrupt:
                self.out("\n（已取消重寫）")
                return
            self.out("\n")
            self.show_narrate_stats(rec)
        elif cmd == "/save":
            name = arg or time.strftime("%Y%m%d_%H%M%S")
            p = g.save(SAVES / f"{g.scen.id}__{name}.json")
            self.out(f"（已存檔：{p.name}）")
        elif cmd == "/load":
            self.load_command(arg)
        elif cmd == "/debug":
            self.debug = not self.debug
            self.out(f"（除錯資訊：{'開' if self.debug else '關'}）")
        else:
            self.out("（未知指令，輸入 /help 查看）")

    def show_suggestions(self) -> None:
        opts = self.game.suggest()
        for i, o in enumerate(opts, 1):
            self.out(f"  {i}. {o['text']}")

    def pick_suggestion(self, n: int) -> None:
        opts = self.game.suggestions
        if not 1 <= n <= len(opts):
            self.out("（沒有這個編號）")
            return
        o = opts[n - 1]
        self.turn(o["text"], forced={"action": o["action"], "target": o["target"]})

    def do_command(self, arg: str) -> None:
        g = self.game
        parts = arg.split()
        if not parts:
            self.out("（用法：/do 行動 [對象] [輸入]，輸入 /a 查看可用行動）")
            return
        a = next((x for x in actions_now(g.scen, g.state) if parts[0] in (x["id"], x["name"])), None)
        if a is None:
            self.out(f"（沒有「{parts[0]}」這個行動）")
            return
        opts = target_options(g.scen, g.state, a)
        if not opts:
            self.out(f"（「{a['name']}」目前不可用）")
            return
        if len(parts) > 1:
            want = parts[1]
            target = next((t for t in opts if want in (t, t.partition(":")[2], self.target_name(t))), None)
            if target is None:
                self.out(f"（「{a['name']}」不能以「{want}」為對象，可選：{'、'.join(self.target_name(t) for t in opts)}）")
                return
        elif len(opts) == 1 or "self" in opts or "here" in opts:
            target = opts[0] if len(opts) == 1 else ("self" if "self" in opts else "here")
        else:
            self.out(f"（「{a['name']}」要指定對象，可選：{'、'.join(self.target_name(t) for t in opts)}）")
            return
        shown = "" if target in ("self", "here") else "：" + self.target_name(target)
        text = " ".join(parts[2:]) or f"（{a['name']}{shown}）"
        self.turn(text, forced={"action": a["id"], "target": target})

    def load_command(self, arg: str) -> None:
        if not arg:
            files = sorted(SAVES.glob(f"{self.game.scen.id}__*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
            for p in files:
                self.out(f"  {p.stem.split('__', 1)[1]}")
            if not files:
                self.out("（沒有存檔）")
            return
        path = SAVES / f"{self.game.scen.id}__{arg}.json"
        if not path.is_file():
            self.out("（找不到該存檔）")
            return
        try:
            self.game = Game.load(path, DATA, self.game.llm, self.game.cfg)
        except Exception as e:   # 目前的遊戲不受影響
            self.out(f"（這個存檔讀不進來：{e}）")
            return
        self.out(f"（已讀取 {arg}）\n\n{self.game.turns[-1]['narration']}\n")
        if self.game.load_notes:
            self.out("（" + "\n".join(self.game.load_notes) + "）")
        self.out(self.status_line())


def first_scenario() -> str:
    for cand, _ in list_scenarios(DATA):
        try:
            load_scenario(DATA, cand, strict=False)
        except (ValueError, FileNotFoundError):
            continue
        return cand
    return ""


def main() -> int:
    appinfo.sandbox()
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=f"{appinfo.TITLE} 開發者主控台")
    ap.add_argument("--offline", action="store_true", help="不載入模型，只用 /do 指令")
    ap.add_argument("--script", type=Path, help="依序執行檔案中的輸入")
    ap.add_argument("--json", action="store_true", help="每回合輸出一行狀態 JSON")
    ap.add_argument("--scenario", help="劇本 id（世界ID.劇本ID）")
    ap.add_argument("--as", dest="protagonist", default="", help="主角人物 id")
    ap.add_argument("--name", default="", help="主角的名字（留空＝人物卡的名字）")
    ap.add_argument("--legacy", action="store_true", help="帶入上一章最新的傳承（劇本有寫 continues 時）")
    ap.add_argument("--load", type=Path, help="從這個存檔接著玩")
    ap.add_argument("--config", type=Path, help="改用其他設定檔（測試用）")
    args = ap.parse_args()

    if not args.script:
        lock = appinfo.InstanceLock((args.config or appinfo.CONFIG).resolve())
        if not lock.acquire():
            url = lock.running_url(timeout=0)
            print("LoreBox 已經在執行" + (f"（{url}）" if url else "") + "，請先關閉它再開主控台。")
            return 1
    cfg = appinfo.load_config(args.config)

    llm = None
    server = None
    if not args.offline:
        server = LlamaServer(appinfo.BIN, cfg["server"], LOGS)
        try:
            server.start()
        except ServerError as e:
            print(e)
            return 1
        llm = LLMClient(server.port, timeout=float(cfg["server"].get("request_timeout", 180)),
                        no_think=bool(cfg["server"].get("disable_thinking", True)))
    try:
        if args.load:
            game = Game.load(args.load, DATA, llm, cfg)
        else:
            sid = args.scenario or cfg["game"].get("scenario") or ""
            if sid not in dict(list_scenarios(DATA)):
                sid = first_scenario()
            scen = load_scenario(DATA, sid, strict=False)
            legacy = None
            if args.legacy:
                found = game_export.find_legacy(appinfo.LEGACY, scen)
                if not found:
                    print("找不到可以接續的傳承（要先玩完這一章所接續的劇本）")
                    return 1
                legacy = game_export.read_legacy(found[0]["path"])
            game = Game(scen, llm, cfg, protagonist=args.protagonist, player_name=args.name.strip()[:20], legacy=legacy)
            game.start_planning()
    except (ValueError, FileNotFoundError) as e:
        print(e)
        if server:
            server.stop()
        return 1

    script = None
    if args.script:
        script = [line.strip() for line in args.script.read_text(encoding="utf-8-sig").splitlines()
                  if line.strip() and not line.lstrip().startswith("#")]
    con = Console(game, script, args.json)
    try:
        con.run()
    finally:
        con.game.wait_memory()
        if server:
            server.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
