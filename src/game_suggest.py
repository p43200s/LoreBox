"""劇情建議選項：每回合後提供幾個「下一步」，玩家可直接點選。

- 選項的 action / target 以 JSON Schema 限制在目前可用的行動內，點下去一定合法，免去意圖解析。
- 事件可寫 hint（給 AI 看的引導方向）。規則引擎估算每個未觸發事件離條件還差多遠，
  最接近觸發的事件 hint 會放進 prompt，讓選項自然把玩家帶往劇情節點。
"""
import ast

from game_expr import ExprError, compile_expr, evaluate
from game_prompts import action_lines, intent_id, normalize_intent, other_action_id
from game_rules import available_actions
from game_scenario import Scenario
from game_state import build_ctx, present_npcs, time_text

TONES = ("感情", "劇情", "生計")   # 劇情建議的傾向（畫面標示用）


def _numeric_progress(node: ast.AST, ctx: dict) -> list[float]:
    """收集運算式中「某值 >= 數字」「某值 > 數字」的達成度（0～1）。"""
    out = []
    for n in ast.walk(node):
        if not (isinstance(n, ast.Compare) and len(n.ops) == 1 and isinstance(n.ops[0], (ast.GtE, ast.Gt))):
            continue
        right = n.comparators[0]
        if not (isinstance(right, ast.Constant) and isinstance(right.value, (int, float)) and right.value > 0):
            continue
        try:
            val = evaluate(ast.unparse(n.left), ctx)
        except ExprError:
            continue
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            out.append(max(0.0, min(1.0, val / right.value)))
    return out


def event_progress(scen: Scenario, state: dict, ev: dict) -> float | None:
    """事件條件的達成度：取所有數值門檻中最低者（瓶頸）。條件沒有數值門檻時回傳 None。"""
    try:
        tree = compile_expr(ev["when"])
    except ExprError:
        return None
    vals = _numeric_progress(tree.body, build_ctx(scen, state, ev.get("npc")))
    return min(vals) if vals else None


def pick_hints(scen: Scenario, state: dict, n: int = 2) -> list[dict]:
    """挑出最接近觸發、尚未觸發、且有 hint 的事件。"""
    ranked = []
    for ev in scen.events:
        if not ev.get("hint") or (ev.get("once", True) and ev["id"] in state["fired_events"]):
            continue
        p = event_progress(scen, state, ev)
        if p is not None and p < 1.0:
            ranked.append({"id": ev["id"], "hint": ev["hint"], "progress": round(p, 2)})
    ranked.sort(key=lambda x: -x["progress"])
    return ranked[:n]


def build_suggest_request(scen: Scenario, state: dict, last_narration: str, hints: list[dict],
                          count: int = 3) -> tuple[list[dict], dict, dict]:
    avail = available_actions(scen, state)
    other = other_action_id(scen)
    taken = {a["id"] for a, _ in avail}
    options = {intent_id(a, taken): refs for a, refs in avail if a["id"] != other}   # 和 action_lines 的 id 一致
    lines = action_lines(scen, state, avail, skip=other)
    pname = state["player"]["name"]
    present = "、".join(state["npcs"][c]["name"] for c in present_npcs(state)) or "無"
    hint_text = "\n".join(f"- {h['hint']}" for h in hints) or "（無）"

    system = (
        f"你是互動小說的引導者。根據目前情境，為玩家（扮演{pname}）提出 {count} 個下一步行動選項。\n\n"
        "【可用行動】\n" + "\n".join(lines) + "\n\n"
        "【要求】\n"
        f"1. text 是玩家會輸入的一句行動描述，以「我」開頭，15～35 字，具體、符合{pname}的身分與當下情境，可以包含要說的話。\n"
        "2. 選項之間要有明顯差異：例如一個經營感情、一個探索或推進劇情、一個務實的安排（賺錢、移動、休息）。\n"
        "3. 每個選項先決定 action 與 target（target 照抄該行動列出的可選對象之一，括號前的部分），"
        "tone 標示傾向（感情：經營人際；劇情：探索或推進；生計：賺錢、移動、休息），再寫出具體執行這個行動的 text。只能和「在場人物」互動。\n"
        "4. 若有「可引導的方向」，至少一個選項要朝那個方向推進，但不要直接說破。"
    )
    user = (f"【目前情境】{time_text(scen, state)}，{scen.locations[state['location']]['name']}，在場人物：{present}\n"
            f"【可引導的方向】\n{hint_text}\n\n【剛發生的劇情】\n{last_narration[-600:]}")

    all_targets = sorted({r for refs in options.values() for r in refs})
    schema = {
        "type": "object",
        "properties": {
            "options": {
                "type": "array", "minItems": count, "maxItems": count,
                "items": {
                    "type": "object",
                    # 先選行動與對象、再寫文字：JSON 依屬性順序生成，文字才會貼合行動
                    "properties": {
                        "action": {"type": "string", "enum": list(options)},
                        "target": {"type": "string", "enum": all_targets},
                        "tone": {"type": "string", "enum": list(TONES)},
                        "text": {"type": "string", "maxLength": 50},
                    },
                    "required": ["action", "target", "tone", "text"],
                },
            }
        },
        "required": ["options"],
    }
    return [{"role": "system", "content": system}, {"role": "user", "content": user}], schema, options


def normalize_suggestions(raw: dict, options: dict, state: dict, other: str) -> list[dict]:
    """修正不合法的 target；修不好的選項直接丟棄。"""
    out = []
    for opt in raw.get("options", []):
        text = str(opt.get("text", "")).strip()
        if not text:
            continue
        action, target, note = normalize_intent(opt, options, state, other)
        if action == other:
            continue
        o = {"text": text, "action": action, "target": target}
        if opt.get("tone") in TONES:
            o["tone"] = opt["tone"]
        out.append(o)
    return out


def action_suggestions(scen: Scenario, state: dict, limit: int = 8) -> list[dict]:
    """不能呼叫模型時（無 AI、手動拋接）的建議：直接列出目前可用的行動與對象（點下去一定合法）。
    先列以在場人物為對象的，再列其他的；每個行動最多兩個對象，總數最多 limit 個。"""
    from game_rules import option_name
    other = other_action_id(scen)
    first, rest = [], []
    for a, refs in available_actions(scen, state):
        if a["id"] == other:
            continue
        for ref in refs[:2]:
            name = option_name(scen, state, a, ref)
            opt = {"text": f"{a['name']}：{name}" if name and ref not in ("self",) else a["name"],
                   "action": a["id"], "target": ref}
            (first if ref.startswith("npc:") else rest).append(opt)
    return (first + rest)[:limit]
