r"""意圖評測：從存檔收集「玩家輸入 → 解析出的行動與對象」，由使用者標記誤判，累積成 tests\intent_cases.json，
之後換模型或改提示詞時重跑，比較準確率。

用法（在遊戲資料夾執行）：
    bin\python\python.exe -I -B src\tool_intent_eval.py collect data\saves\某存檔.json   收集存檔裡由模型解析的回合
    bin\python\python.exe -I -B src\tool_intent_eval.py list                           列出案例（編號、輸入、解析結果、標記）
    bin\python\python.exe -I -B src\tool_intent_eval.py check --port 8080              用執行中的 llama-server 重跑已標記的案例

標記方式：在 tests\intent_cases.json 把案例的 "expected" 改成
    "ok"（原本解析對了）或 {"action": "正確的行動 id", "target": "正確的對象 ref"}（原本誤判）。
沒有標記（null）的案例 check 時略過。每個案例存了當時的狀態，存檔刪了也能重跑。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I 模式不會自動加入腳本目錄
import sys_appinfo as appinfo  # noqa: E402

CASES = appinfo.ROOT / "tests" / "intent_cases.json"


def load_cases(path: Path = CASES) -> list[dict]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def collect(save: Path, path: Path = CASES) -> int:
    """把存檔裡由模型解析意圖的回合加進案例（同一存檔、同一回合、同一輸入只收一次）。回傳新增數。"""
    from game_game import Game
    g = Game.load(save, appinfo.DATA, None, appinfo.load_config())
    cases = load_cases(path)
    seen = {(c["save"], c["turn"], c["input"]) for c in cases}
    added = 0
    for i, t in enumerate(g.turns[1:], start=1):
        intent = t.get("intent") or {}
        if intent.get("source") != "llm":
            continue
        key = (save.name, i, t["input"])
        if key in seen:
            continue
        before = g.turns[i - 1].get("state") if i > 1 else g.initial_state
        cases.append({"save": save.name, "turn": i, "scenario": g.scen.id, "input": t["input"],
                      "last": (g.turns[i - 1]["narration"] or "")[-400:],
                      "parsed": {"action": intent.get("action"), "target": intent.get("target")},
                      "expected": None, "state": before})
        added += 1
    appinfo.write_json(path, cases)
    return added


def check(port: int, path: Path = CASES) -> tuple[int, int, list[str]]:
    """重跑已標記的案例，回傳 (答對, 總數, 錯誤說明)。"""
    from eng_llm import LLMClient
    from game_prompts import build_intent_request, guard_custom, guard_focus, guard_go, guard_look, normalize_intent, other_action_id
    from game_scenario import load_scenario
    import game_create as create
    llm = LLMClient(port)
    cfg = appinfo.load_config()
    scens: dict = {}
    right, total, wrong = 0, 0, []
    for n, c in enumerate(load_cases(path), start=1):
        exp = c.get("expected")
        if exp is None:
            continue
        want = c["parsed"] if exp == "ok" else exp
        scen = scens.get(c["scenario"]) or scens.setdefault(c["scenario"], load_scenario(appinfo.DATA, c["scenario"],
                                                                                          strict=False))
        state = c["state"]
        create.sync(scen, state)
        msgs, schema, options = build_intent_request(scen, state, c["input"], c.get("last", ""))
        raw = llm.complete_json(msgs, schema, cfg["sampling"]["intent"])
        other = other_action_id(scen)
        action, target, note = normalize_intent(raw, options, state, other)
        if not note:   # 和遊戲裡一樣，解析後再做程式檢查（不含先走一站：那要看地圖，不是意圖本身）
            action, target, note = guard_go(scen, state, action, target, c["input"], options, other)
        if not note:
            action, target, note = guard_look(scen, action, target, c["input"], options, other)
        if not note:
            action, target, note = guard_custom(scen, action, target, c["input"], options, other)
        if not note:
            action, target, note = guard_focus(scen, state, action, target, c["input"], options)
        total += 1
        if action == want.get("action") and target == want.get("target"):
            right += 1
        else:
            wrong.append(f"#{n}「{c['input']}」應為 {want.get('action')} → {want.get('target')}，解析成 {action} → {target}")
    return right, total, wrong


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="意圖評測")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("collect")
    c.add_argument("save", type=Path)
    sub.add_parser("list")
    k = sub.add_parser("check")
    k.add_argument("--port", type=int, default=8080)
    a = ap.parse_args()
    if a.cmd == "collect":
        print(f"新增 {collect(a.save)} 個案例 → {appinfo.short_path(CASES)}")
    elif a.cmd == "list":
        for n, x in enumerate(load_cases(), start=1):
            mark = {None: "未標記", "ok": "正確"}.get(x["expected"] if not isinstance(x["expected"], dict) else "",
                                                   f"誤判（應為 {x['expected'].get('action')} → {x['expected'].get('target')}）"
                                                   if isinstance(x["expected"], dict) else str(x["expected"]))
            print(f"#{n}  {x['input']}  →  {x['parsed']['action']} / {x['parsed']['target']}  [{mark}]")
    else:
        right, total, wrong = check(a.port)
        print(f"準確率：{right}/{total}" + (f"（{right / total:.0%}）" if total else ""))
        for w in wrong:
            print("  " + w)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
