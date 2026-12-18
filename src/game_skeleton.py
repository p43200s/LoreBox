"""劇情骨架（0.13.0，從 Myriad 移植）：核心衝突、終局目標、幕次與預定轉折。

劇本的 skeleton（創作者在工坊寫）或開局時由 AI 規劃（plan_schema／clean_plan），存在 state["skeleton"]，
目前第幾幕在 state["act"]。每個預定轉折在開局時建立一條伏筆（game_hooks，act＝能揭曉的幕次）。
幕次推進：那一幕寫了 until 就由程式判定（check_until），沒寫由回合後整理回報 act_complete。
"""
import game_hooks as hooks

PLAN_ACTS = (3, 4)          # AI 規劃的幕數
PLAN_TWISTS = (2, 3)        # AI 規劃的轉折數


def acts(state: dict) -> list[dict]:
    return (state.get("skeleton") or {}).get("acts") or []


def current_act(state: dict) -> dict | None:
    a = acts(state)
    return a[min(state.get("act", 1), len(a)) - 1] if a else None


def last_act(state: dict) -> bool:
    return state.get("act", 1) >= len(acts(state))


def plant_twists(state: dict, turn: int = 0) -> None:
    """開局：每個預定轉折建立一條伏筆（故事還沒寫到，線索簿先不顯示）。"""
    for t in (state.get("skeleton") or {}).get("twists", []):
        hooks.new_hook(state, t["text"], turn, act=t.get("act", 1), truth=t.get("truth", ""), seen=False)


def advance(state: dict, turn: int) -> bool:
    """進入下一幕；已經是最後一幕時不動。回傳有沒有前進。"""
    if not acts(state) or last_act(state):
        return False
    state["act"] = state.get("act", 1) + 1
    hooks.wake_act(state, turn)
    return True


def check_until(state: dict, evaluate) -> bool:
    """目前這一幕寫了 until 而且成立。evaluate(expr) → 值（運算式錯誤時呼叫端回傳 False）。"""
    a = current_act(state)
    return bool(a and "until" in a and not last_act(state) and evaluate(a["until"]))


def needs_report(state: dict) -> bool:
    """回合後整理要不要問 act_complete：有骨架、不是最後一幕、這一幕沒寫 until。"""
    a = current_act(state)
    return bool(a) and not last_act(state) and "until" not in a


def render(state: dict) -> str | None:
    """說書人的骨架區塊（幕後資訊）。"""
    sk, a = state.get("skeleton"), current_act(state)
    if not sk or not a:
        return None
    n = len(sk["acts"])
    lines = [f"核心衝突：{sk['conflict']}" if sk.get("conflict") else "",
             f"終局目標：{sk['goal']}" if sk.get("goal") else "",
             f"目前第 {min(state.get('act', 1), n)}／{n} 幕：{a['goal']}",
             "玩家的行動優先於骨架；骨架只是方向，不要硬把劇情拉回來。"]
    return "\n".join(x for x in lines if x)


# === AI 規劃 ===

def plan_schema() -> dict:
    s = {"type": "string"}
    return {
        "type": "object",
        "properties": {
            "conflict": s, "goal": s,
            "acts": {"type": "array", "minItems": PLAN_ACTS[0], "maxItems": PLAN_ACTS[1],
                     "items": {"type": "object", "properties": {"goal": s}, "required": ["goal"]}},
            "twists": {"type": "array", "minItems": PLAN_TWISTS[0], "maxItems": PLAN_TWISTS[1],
                       "items": {"type": "object",
                                 "properties": {"text": s, "truth": s, "act": {"type": "integer", "minimum": 1},
                                                "refs": {"type": "array", "items": s}},
                                 "required": ["text", "truth", "act", "refs"]}},
        },
        "required": ["conflict", "goal", "acts", "twists"],
    }


def _text(v) -> str:
    return v.strip() if isinstance(v, str) else ""


def known_names(scen) -> set[str]:
    """轉折可以引用的名稱：世界裡的人物、地點、陣營（含別名與 id）。"""
    out = set()
    for cid, c in scen.characters.items():
        out |= {cid, c.get("name", "")} | set(c.get("aliases") or [])
    for lid, loc in scen.locations.items():
        out |= {lid, loc.get("name", "")} | set(loc.get("aliases") or [])
    for f in scen.world.get("factions") or []:
        if isinstance(f, dict):
            out |= {f.get("id", ""), f.get("name", "")}
    return {n for n in out if n}


def clean_plan(raw, scen) -> tuple[dict | None, list[str]]:
    """整理 AI 規劃的骨架：幕次至少 2 幕；轉折引用（refs）了世界裡沒有的人物、地點、陣營就捨棄。
    回傳 (骨架或 None, 捨棄的原因)。"""
    notes = []
    if not isinstance(raw, dict):
        return None, ["不是物件"]
    plan_acts = [{"goal": _text(a.get("goal"))} for a in raw.get("acts") or []
                 if isinstance(a, dict) and _text(a.get("goal"))][:PLAN_ACTS[1]]
    if len(plan_acts) < 2:
        return None, ["幕次不足 2 幕"]
    names = known_names(scen)
    twists = []
    for t in raw.get("twists") or []:
        if not isinstance(t, dict) or not _text(t.get("text")):
            continue
        refs = [r.strip() for r in t.get("refs") or [] if isinstance(r, str) and r.strip()]
        unknown = [r for r in refs if r not in names]
        if unknown:
            notes.append(f"轉折「{_text(t['text'])}」引用了世界裡沒有的：{'、'.join(unknown)}")
            continue
        act = t.get("act") if isinstance(t.get("act"), int) and not isinstance(t.get("act"), bool) else len(plan_acts)
        tw = {"text": _text(t["text"]), "act": max(1, min(len(plan_acts), act))}
        if _text(t.get("truth")):
            tw["truth"] = _text(t["truth"])
        twists.append(tw)
    sk = {"conflict": _text(raw.get("conflict")), "goal": _text(raw.get("goal")), "acts": plan_acts,
          "twists": twists[:PLAN_TWISTS[1]]}
    return sk, notes


def plan_request(scen, state: dict) -> list[dict]:
    """開局時請 AI 規劃骨架的訊息（JSON 呼叫，Schema 是 plan_schema）。"""
    chars = "、".join(f"{c.get('name', cid)}" + (f"（{c['brief']}）" if c.get("brief") else "")
                      for cid, c in scen.characters.items() if cid != state["player"]["id"]) or "（無）"
    locs = "、".join(loc.get("name", lid) for lid, loc in scen.locations.items()) or "（無）"
    facs = "、".join(f.get("name", "") for f in scen.world.get("factions") or [] if isinstance(f, dict)) or "（無）"
    system = (
        "你是長篇互動小說的結構規劃師，替接下來的故事規劃骨架，只輸出 JSON。\n"
        f"- conflict：核心衝突（30 字內）；goal：主角的終局目標（30 字內）。\n"
        f"- acts：{PLAN_ACTS[0]}～{PLAN_ACTS[1]} 幕，每幕一個 goal（這一幕要達成的事，20 字內），由近到遠。\n"
        f"- twists：{PLAN_TWISTS[0]}～{PLAN_TWISTS[1]} 個預定轉折。text 是開局就能埋下的具體線索或異狀（25 字內，不說破）；"
        "truth 是揭曉時的真相（40 字內）；act 是第幾幕起才能揭曉（建議第 2 幕以後）；"
        "refs 列出 text 與 truth 用到的人物、地點、陣營名稱，**只能用下面列出的名稱**，不可以自創新角色。\n"
        "- 骨架只是方向：玩家的行動優先，轉折要能從不同的路線自然出現。")
    user = (f"【世界觀】{scen.world.get('setting', '')}\n"
            + (f"【劇本】{scen.meta.get('description', '')}\n" if scen.meta.get("description") else "")
            + f"【開場】{scen.opening_for(state['player']['id'])[:400]}\n"
            f"【主角】{state['player']['name']}\n"
            f"【人物】{chars}\n【地點】{locs}\n【陣營】{facs}")
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]
