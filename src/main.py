"""終端機版（遊戲名稱與版本見 app.json）。

用法：
  play.bat                      正常遊玩（自動啟動 llama-server）
  play.bat --offline            不載入模型，只用 /do 指令測試數值
  play.bat --script 檔案.txt     依序執行檔案中的每一行輸入（自動測試用）
  play.bat --new                忽略自動存檔，開新局
  play.bat --new --as 莉莉絲     開新局並指定主角（劇本 playable 中的人物 id）
  play.bat --new --scenario 世界.劇本 --legacy   開新局並帶入上一章最新的傳承
腳本模式（--script）不讀也不寫自動存檔，避免覆蓋玩家進度。
"""
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parent
sys.path.insert(0, str(SRC))  # 嵌入式 Python 不會自動加入腳本目錄

import argparse  # noqa: E402
import json  # noqa: E402
import time  # noqa: E402

import sys_appinfo as appinfo  # noqa: E402
import sys_saves as saves  # noqa: E402
import game_export  # noqa: E402
import game_items as items  # noqa: E402
import game_relations as relations  # noqa: E402
from game_game import Game  # noqa: E402
from game_prompts import OUTCOME_TEXT  # noqa: E402
from game_rules import (InvalidAction, RuleError, actions_now, available_actions, dice_rules,  # noqa: E402
                        mode_name, success_chance, target_options, visible)
from game_rules import target_name as rules_target_name  # noqa: E402
from game_scenario import list_scenarios, load_scenario, narration_settings  # noqa: E402
from game_state import present_npcs, time_text  # noqa: E402
from eng_llm import LLMClient, LLMError  # noqa: E402
from eng_server import LlamaServer, ServerError  # noqa: E402

DATA, SAVES, LOGS = appinfo.DATA, appinfo.SAVES, appinfo.LOGS   # 路徑都在 sys_appinfo.py
AUTOSAVE = appinfo.AUTOSAVE   # 自動存檔只有一份（網頁版共用），每回合直接覆蓋

HELP = """指令（其他任何輸入都當作主角的行動）：
  /s  /status          查看完整數值
  /a  /actions         列出目前可用行動與對象
  /hint                產生下一步建議，之後輸入編號即可選擇
  /do 行動 [對象]       直接指定行動，跳過 AI 解析（例：/do 喝酒請客 莉莉絲、/do 前往 黑鐵鍛造坊、/do 等待）
  /u  /undo            撤回上一回合
  /r  /reroll          重寫上一回合敘事（數值結果不變）
  /save [名稱]          存檔         /load [名稱]   讀檔（不帶名稱則列出存檔）
  /nsfw                切換成人內容   /num          切換是否顯示數值變化
  /m  /memory         查看長期記憶（前情摘要、大事記、視窗範圍）
  /debug               切換除錯資訊（意圖解析、關鍵字、Token 統計）
  /q  /quit            存檔並離開"""


class CLI:
    def __init__(self, game: Game, cfg: dict, script: list[str] | None):
        self.game = game
        self.cfg = cfg
        self.script = script
        self.scripted = script is not None  # script 會被逐行取出，另存旗標
        self.show_numbers = bool(cfg["game"].get("show_numbers", True))
        self.debug = False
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
            loc = g.scen.locations.get(npc["location"], {}).get("name") or narration_settings(g.scen)["away_text"]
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
            chance_on = self.show_numbers and dice_rules(g.scen)["show_chance"]
            names = []
            for t in targets:
                p = success_chance(g.scen, g.state, a, t) if chance_on else None
                names.append(self.target_name(t) + (f"（{round(p * 100)}%）" if p is not None else ""))
            self.out(f"  {a['id']:<11}{a['name']}  →  {'、'.join(names)}")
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
            bonus = f"{c['bonus']:+d}" if isinstance(c["bonus"], int) else f"+{c['bonus']}"
            head += f"｜{c['dice']}{c['rolls']}{bonus} = {c['total']} vs {c['dc']} → {OUTCOME_TEXT[c['outcome']]}"
        self.out(f"〔{head}〕")
        for name in r.get("revealed_names", []):
            self.out(f"〔解開秘密：{name}〕")
        if self.show_numbers and r["deltas"]:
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
            self.out(f"  [意圖] {json.dumps({k: v for k, v in intent.items()}, ensure_ascii=False)}")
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

    # --- 存檔 ---

    def autosave(self) -> None:
        if not self.scripted:  # 腳本測試不寫自動存檔
            self.game.autosave(AUTOSAVE)
        if self.game.last_messages:
            LOGS.mkdir(exist_ok=True)
            (LOGS / "last_prompt.json").write_text(
                json.dumps(self.game.last_messages, ensure_ascii=False, indent=1), encoding="utf-8")

    def list_saves(self) -> list[Path]:
        """這個劇本的存檔（自動存檔屬於這個劇本時也列出，名稱是 autosave）。"""
        files = list(SAVES.glob(f"{self.game.scen.id}__*.json"))
        if AUTOSAVE.is_file() and saves.file_scenario(AUTOSAVE) == self.game.scen.id:
            files.append(AUTOSAVE)
        return sorted(files, key=lambda p: p.stat().st_mtime, reverse=True)

    def save_name(self, p: Path) -> str:
        return saves.AUTOSAVE_NAME if p == AUTOSAVE else p.stem.split("__", 1)[1]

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
        if len(g.turns) > 1:
            self.out("（讀取自動存檔，前情提要：）\n")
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
        g = self.game  # /load 可能換過遊戲物件
        g.wait_memory()  # 等背景摘要完成，讓它一起寫進存檔
        if len(g.turns) > 1 and not self.scripted:
            self.autosave()
            self.out("\n已自動存檔。")

    def turn(self, text: str, forced: dict | None = None) -> None:
        self.out("……", end="\r")
        try:
            rec = self.game.play(text, self.on_token, forced=forced, before_narrate=self.before_narrate)
        except KeyboardInterrupt:
            self.out("\n（已取消本回合，狀態已還原）")
            return
        self.out("\n")
        self.show_narrate_stats(rec)
        end = rec["result"].get("ending")
        if end:
            kind = {"good": "圓滿結局", "bad": "遺憾結局"}.get(end["kind"], "結局")
            self.out(f"══════ {kind}：{end['name']} ══════\n（故事到此結束。可用 /u 撤回上一回合，或 /q 離開）")
            if rec.get("legacy"):
                self.out(f"（已保存這一章的傳承「{rec['legacy']}」，接續的章節開新局時可以帶入）")
        else:
            self.out(self.status_line())
        self.autosave()

    def before_narrate(self, rec: dict) -> None:
        self.out("      ", end="\r")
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
        elif cmd in ("/s", "/status"):
            self.show_full_status()
        elif cmd == "/hint":
            self.show_suggestions()
        elif cmd in ("/m", "/memory"):
            self.show_memory()
        elif cmd in ("/a", "/actions"):
            self.show_actions()
        elif cmd == "/do":
            self.do_command(arg)
        elif cmd in ("/u", "/undo"):
            rec = g.undo()
            self.out(f"（已撤回：{rec['input']}）" if rec else "（沒有可撤回的回合）")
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
            self.autosave()
        elif cmd == "/save":
            name = arg or time.strftime("%Y%m%d_%H%M%S")
            if saves.is_autosave_name(name):
                self.out(f"（「{name}」是自動存檔專用的名稱，請換一個）")
                return
            p = g.save(SAVES / f"{g.scen.id}__{name}.json")
            self.out(f"（已存檔：{p.name}）")
        elif cmd == "/load":
            self.load_command(arg)
        elif cmd == "/nsfw":
            g.cfg["game"]["nsfw"] = not g.nsfw   # 只改這次執行的設定，不寫回 config.json
            self.out(f"（成人內容：{'開' if g.nsfw else '關'}）")
        elif cmd == "/num":
            self.show_numbers = not self.show_numbers
            self.out(f"（顯示數值變化：{'開' if self.show_numbers else '關'}）")
        elif cmd == "/debug":
            self.debug = not self.debug
            self.out(f"（除錯資訊：{'開' if self.debug else '關'}；完整 prompt 會寫入 _logs/last_prompt.json）")
        else:
            self.out("（未知指令，輸入 /help 查看）")

    def show_suggestions(self) -> None:
        self.out("（產生建議中…）")
        opts = self.game.suggest()
        if self.debug and self.game.last_suggest_info.get("hints"):
            self.out("  [引導] " + "／".join(f"{h['hint']}（{h['progress']:.0%}）" for h in self.game.last_suggest_info["hints"]))
        for i, o in enumerate(opts, 1):
            self.out(f"  {i}. {o['text']}")
        self.out("（輸入編號選擇，或照常輸入）")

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
            self.out("（用法：/do 行動 [對象]，輸入 /a 查看可用行動）")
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
        files = self.list_saves()
        if not arg:
            for p in files:
                self.out(f"  {self.save_name(p)}　{time.strftime('%m-%d %H:%M', time.localtime(p.stat().st_mtime))}")
            if not files:
                self.out("（沒有存檔）")
            return
        path = next((p for p in files if self.save_name(p) == arg), None)
        if path is None:
            self.out("（找不到該存檔）")
            return
        try:
            self.game = Game.load(path, DATA, self.game.llm, self.cfg)
        except Exception as e:   # 目前的遊戲不受影響
            self.out(f"（這個存檔讀不進來：{e}）")
            return
        self.out(f"（已讀取 {arg}）\n\n{self.game.turns[-1]['narration']}\n")
        if self.game.upgraded_from:
            self.out(f"（舊格式存檔第 {self.game.upgraded_from} 版，已自動升級；原檔備份為 .bak）")
        if self.game.load_notes:
            self.out("（世界設定在這局上次存檔後改過：" + "；".join(self.game.load_notes) + "）")
        self.out(self.status_line())


def load_config(path: Path | None = None) -> dict:
    return appinfo.load_config(path)   # data\config.json 不存在或損毀時自動重建


def main() -> int:
    appinfo.sandbox()
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=f"{appinfo.TITLE} 終端機版")
    ap.add_argument("--offline", action="store_true", help="不載入模型，只用 /do 指令")
    ap.add_argument("--script", type=Path, help="依序執行檔案中的輸入")
    ap.add_argument("--new", action="store_true", help="忽略自動存檔，開新局")
    ap.add_argument("--scenario", help="劇本 id（世界ID.劇本ID）")
    ap.add_argument("--as", dest="protagonist", default="", help="開新局時的主角人物 id")
    ap.add_argument("--name", default="", help="開新局時主角的名字（留空＝人物卡的名字）")
    ap.add_argument("--legacy", action="store_true", help="開新局時帶入上一章最新的傳承（劇本有寫 continues 時）")
    ap.add_argument("--config", type=Path, help="改用其他設定檔（測試用）")
    args = ap.parse_args()

    if not args.script:   # 和網頁版（或另一個終端機版）同時執行會搶著寫同一個自動存檔
        lock = appinfo.InstanceLock((args.config or appinfo.CONFIG).resolve())
        if not lock.acquire():
            url = lock.running_url(timeout=0)
            print("LoreBox 已經在執行" + (f"（{url}）" if url else "") + "，請先關閉它再開終端機版。")
            return 1
    cfg = load_config(args.config)
    if SAVES.is_dir():
        for msg in saves.migrate_autosaves(SAVES, AUTOSAVE):
            print(f"自動存檔改為單一檔案：{msg}")
    # 沒有指定劇本時接續自動存檔（不論是哪個劇本）；指定了劇本時，自動存檔屬於那個劇本才接續
    resume = (AUTOSAVE.exists() and not args.new and not args.script
              and (not args.scenario or saves.file_scenario(AUTOSAVE) == args.scenario))
    sid = args.scenario or (resume and saves.file_scenario(AUTOSAVE)) or cfg["game"].get("scenario") or ""
    available = dict(list_scenarios(DATA))
    if not sid:   # 設定沒有指定劇本：用第一個載入得了的
        for cand in available:
            try:
                load_scenario(DATA, cand)
            except (ValueError, FileNotFoundError):
                continue
            sid = cand
            break
    if sid not in available:
        print(f"找不到劇本「{sid}」。可用劇本：{', '.join(available) or '無'}")
        return 1
    try:
        scen = load_scenario(DATA, sid)
    except (ValueError, FileNotFoundError) as e:
        print(e)
        return 1

    llm = None
    server = None
    if not args.offline:
        bin_dir = appinfo.BIN
        server = LlamaServer(bin_dir, cfg["server"], LOGS)
        try:
            server.start()
        except ServerError as e:
            print(e)
            return 1
        llm = LLMClient(server.port, timeout=float(cfg["server"].get("request_timeout", 180)),
                        no_think=bool(cfg["server"].get("disable_thinking", True)))

    game = None
    if resume:
        try:
            game = Game.load(AUTOSAVE, DATA, llm, cfg)
            if game.load_notes:
                print("世界設定在這局上次存檔後改過：" + "；".join(game.load_notes))
        except Exception as e:   # 原檔改名保留，不會被新局的自動存檔蓋掉
            kept = SAVES / f"autosave.讀取失敗-{time.strftime('%Y%m%d-%H%M%S')}.json"
            AUTOSAVE.replace(kept)
            print(f"自動存檔讀不進來（{e}），已改名保留為 {kept.name}，先開新局。")
    if game is None:
        legacy = None
        if args.legacy:
            found = game_export.find_legacy(appinfo.LEGACY, scen)
            if not found:
                print("找不到可以接續的傳承（要先玩完這一章所接續的劇本）")
                return 1
            legacy = game_export.read_legacy(found[0]["path"])
            print(f"帶入傳承：{found[0]['scenario_name']}・{found[0]['ending']}（{found[0]['time']}）")
        try:
            game = Game(scen, llm, cfg, protagonist=args.protagonist, player_name=args.name.strip()[:20], legacy=legacy)
        except ValueError as e:
            print(e, "可選主角：", ", ".join(p["id"] for p in scen.playable))
            return 1

    script = None
    if args.script:
        script = [l.strip() for l in args.script.read_text(encoding="utf-8-sig").splitlines()
                  if l.strip() and not l.lstrip().startswith("#")]
    try:
        CLI(game, cfg, script).run()
    finally:
        game.wait_memory()
        if server:
            server.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
