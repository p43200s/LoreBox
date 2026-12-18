"""伏筆池（0.13.0，從 Myriad 移植）：AI 只提議，程式負責編號、階段、冷卻與上限。

state["hooks"] 的每一條：
{
    "id": "H1",              程式給的編號
    "text": "……",            伏筆的表面現象（給說書人與玩家的線索簿）
    "stage": "埋下",          埋下 → 暗示 → 升級 → 揭曉
    "created": 3,             建立的回合
    "progress": 3,            上次推進（或建立）的回合
    "archived": false,        揭曉後封存（仍參與重複比對）
    "act": 2,                 選填：預定轉折，第幾幕起才能揭曉（之前只能暗示，不算逾期、不佔名額）
    "truth": "……",            選填：預定轉折的真相（只給說書人）
    "seen": true              玩家的線索簿看不看得到：說書人自己埋的一定是 true；
                              預定轉折開局就建立但故事還沒寫到，直到回合後整理第一次回報它才是 true
}
回合後整理（aftermath）回報 new_hook（文字）與 hook_progress（[{id, stage: 確認／推進／揭曉}]），
由 apply() 套用；每回合的 Prompt 用 render_pool()，最舊的逾期伏筆用 overdue_reminder() 接在玩家輸入後面。
"""
import re
from collections import Counter

STAGES = ("埋下", "暗示", "升級", "揭曉")
PROGRESS = ("確認", "推進", "揭曉")

MAX_ACTIVE = 5              # 同時進行中的伏筆（不含還沒到幕次的預定轉折）
MAX_AGE = 5                 # 幾回合沒推進就算逾期
MIN_NEW_GAP = 3             # 兩條新伏筆之間至少隔幾回合（預定轉折不算；0.13.0 實測小模型每 2 回合就埋一條瑣碎的，改成 3）
MIN_PROGRESS_GAP = 2        # 同一條伏筆兩次推進之間至少隔幾回合
DUPLICATE = 0.5             # 和既有伏筆（含已封存）相似度達到這個值就拒絕
MATCH = 0.45                # hook_progress 用文字指涉伏筆時，最低相似度


# === 文字比對 ===

def _plain(s: str) -> str:
    """去掉空白與標點，轉小寫。"""
    import unicodedata
    return "".join(ch for ch in str(s).lower() if not ch.isspace() and unicodedata.category(ch)[0] not in "PSZ")


def similarity(a: str, b: str) -> float:
    """字元二元組的 Sørensen–Dice 係數，0～1。"""
    x, y = _plain(a), _plain(b)
    if not x or not y:
        return 0.0
    if x == y:
        return 1.0
    bx = Counter(x[i:i + 2] for i in range(len(x) - 1)) if len(x) > 1 else Counter({x: 1})
    by = Counter(y[i:i + 2] for i in range(len(y) - 1)) if len(y) > 1 else Counter({y: 1})
    overlap = sum(min(n, by[g]) for g, n in bx.items())
    return 2 * overlap / (sum(bx.values()) + sum(by.values()))


# === 查詢 ===

def active(state: dict) -> list[dict]:
    return [h for h in state.get("hooks", []) if not h.get("archived")]


def reveal_open(h: dict, state: dict) -> bool:
    return h.get("act") is None or h["act"] <= state.get("act", 1)


def dormant(h: dict, state: dict) -> bool:
    """還沒到揭曉幕次的預定轉折。"""
    return not reveal_open(h, state)


def age(h: dict, turn: int) -> int:
    return turn - h.get("progress", 0)


def overdue(state: dict, turn: int | None = None) -> list[dict]:
    """拖太久沒推進的伏筆，最舊的在前。turn 預設是目前的回合（說書人的 Prompt 在本回合裁定之後才組）。"""
    t = state["turn"] if turn is None else turn
    out = [h for h in active(state) if not dormant(h, state) and age(h, t) > MAX_AGE]
    return sorted(out, key=lambda h: h.get("progress", 0))


def add_block(state: dict, turn: int | None = None) -> str | None:
    """新增伏筆會被拒絕的原因（"full"／"cooldown"），可以新增時回傳 None。"""
    t = state["turn"] if turn is None else turn
    if sum(1 for h in active(state) if not dormant(h, state)) >= MAX_ACTIVE:
        return "full"
    created = [h.get("created", 0) for h in state.get("hooks", []) if h.get("act") is None]
    if created and t - max(created) < MIN_NEW_GAP:
        return "cooldown"
    return None


def duplicate(text: str, state: dict) -> dict | None:
    for h in state.get("hooks", []):
        if similarity(text, h["text"]) >= DUPLICATE:
            return h
    return None


_ID = re.compile(r"h\s*(\d+)", re.I)


def resolve(ref: str, state: dict) -> dict | None:
    """先比對編號（H3、[H3]、h 3），對不上再用文字比對。只看進行中的伏筆。"""
    hooks = active(state)
    m = _ID.search(str(ref))
    if m:
        hid = f"H{int(m.group(1))}"
        for h in hooks:
            if h["id"] == hid:
                return h
    best, score = None, 0.0
    for h in hooks:
        s = similarity(str(ref), h["text"])
        if s > score:
            best, score = h, s
    return best if score >= MATCH else None


def next_id(state: dict) -> str:
    nums = [int(h["id"][1:]) for h in state.get("hooks", []) if re.fullmatch(r"H\d+", h.get("id", ""))]
    return f"H{max(nums, default=0) + 1}"


def new_hook(state: dict, text: str, turn: int, act: int | None = None, truth: str = "", seen: bool = True) -> dict:
    h = {"id": next_id(state), "text": text, "stage": "埋下", "created": turn, "progress": turn, "archived": False,
         "seen": seen}
    if act is not None:
        h["act"] = act
    if truth:
        h["truth"] = truth
    state.setdefault("hooks", []).append(h)
    return h


# === 套用回合後整理的回報 ===

def apply(state: dict, turn: int, new: str | None, progress: list) -> tuple[bool, list[str]]:
    """套用 hook_progress（先）與 new_hook（後）。回傳 (有沒有推進或新增, 給紀錄看的說明)。
    progress 的每一項：{"id": 編號或文字, "stage": 確認／推進／揭曉}（只寫字串時當作揭曉）。"""
    notes, moved = [], False
    for p in progress or []:
        if isinstance(p, str):
            p = {"id": p, "stage": "揭曉"}
        if not isinstance(p, dict) or not str(p.get("id", "")).strip():
            continue
        stage = p.get("stage") if p.get("stage") in PROGRESS else "推進"
        h = resolve(p["id"], state)
        if h is None:
            notes.append(f"找不到伏筆「{p['id']}」，略過")
            continue
        h["seen"] = True
        if stage == "確認":
            continue
        if stage == "揭曉" and reveal_open(h, state):
            h.update(stage="揭曉", progress=turn, archived=True)
            moved = True
            notes.append(f"伏筆 {h['id']} 揭曉")
            continue
        if h["stage"] == "升級":   # 升級之後只能靠揭曉
            continue
        if turn - h.get("progress", 0) < MIN_PROGRESS_GAP:
            continue
        h["stage"] = STAGES[STAGES.index(h["stage"]) + 1]
        h["progress"] = turn
        moved = True
        notes.append(f"伏筆 {h['id']} → {h['stage']}")
    text = new.strip() if isinstance(new, str) else ""
    if text:
        block = add_block(state, turn)
        dup = None if block else duplicate(text, state)
        if block == "full":
            notes.append("伏筆池已滿，不新增伏筆")
        elif block == "cooldown":
            notes.append("距離上一條新伏筆太近，不新增")
        elif dup:
            notes.append(f"新伏筆和 {dup['id']} 重複，不新增")
        else:
            h = new_hook(state, text, turn)
            moved = True
            notes.append(f"新增伏筆 {h['id']}")
    return moved, notes


RELAY_REQUEST = ("每行一項：「新伏筆：」接這段新埋下、之後值得回收的懸念（25 字內）；「推進：」或「揭曉：」接伏筆池的編號（例如 H2）。"
                 "都沒有就寫「無」")


def parse_relay(text: str) -> tuple[str, list[dict]]:
    """手動拋接貼回的【伏筆】區塊 → (new_hook, hook_progress)。"""
    new, progress = "", []
    for line in str(text or "").splitlines():
        key, _, val = line.strip().lstrip("-・* ").partition("：")
        if not val:
            key, _, val = key.partition(":")
        val = val.strip()
        if not val:
            continue
        if key.strip() == "新伏筆" and not new:
            new = val
        elif key.strip() in ("推進", "揭曉", "確認"):
            progress += [{"id": x, "stage": key.strip()} for x in re.split(r"[、,，\s]+", val) if x]
    return new, progress


def wake_act(state: dict, turn: int) -> None:
    """進入新的一幕：剛解除閘門的預定轉折從現在開始計算年齡（不會一進新幕就全部逾期）。"""
    for h in active(state):
        if h.get("act") == state.get("act", 1):
            h["progress"] = turn


# === Prompt 與畫面 ===

def _stage_for_prompt(h: dict, state: dict) -> str:
    """揭曉閘門未開時，「升級」的伏筆照「暗示」的要求。"""
    return "暗示" if h["stage"] == "升級" and not reveal_open(h, state) else h["stage"]


_REMIND = {
    "埋下": "寫出一條和它有關的具體新線索（看得見、摸得到的東西或一句關鍵的話）",
    "暗示": "讓它的事態升級：出現具體的新證據、衝突或危險",
    "升級": "直接揭曉它的真相：具體寫出是誰、為什麼、怎麼做到的，不要再含糊帶過",
}
_POOL = {"埋下": "出現一條具體的新線索", "暗示": "讓事態升級：出現衝突、危險或關鍵證據", "升級": "在本回合揭曉真相"}


def overdue_reminder(state: dict) -> str | None:
    """只針對最舊的逾期伏筆給一則具體指示（接在玩家輸入後面，小模型比較會照做）。"""
    hs = overdue(state)
    if not hs:
        return None
    h = hs[0]
    return f"伏筆「{h['text']}」已經拖太久，本回合必須{_REMIND[_stage_for_prompt(h, state)]}。"


def render_pool(state: dict) -> str:
    """說書人每回合看到的伏筆池（幕後資訊）。"""
    hs = active(state)
    if not hs:
        return "（目前沒有進行中的伏筆，可以視情況埋下一條。）"
    t = state["turn"]
    lines = []
    for h in hs:
        truth = f"（幕後真相，揭曉時以此為準：{h['truth']}）" if h.get("truth") else ""
        if dormant(h, state):
            lines.append(f"[{h['id']}]（預定轉折，第 {h['act']} 幕起才能揭曉，現在只能暗示）{h['text']}{truth}")
        else:
            lines.append(f"[{h['id']}]（{h['stage']}，{age(h, t)} 回合沒推進）{h['text']}{truth}")
    for h in overdue(state):
        lines.append(f"⚠ 本回合必須讓伏筆 [{h['id']}] {_POOL[_stage_for_prompt(h, state)]}。")
    if add_block(state) == "full":
        lines.append("⚠ 伏筆池已滿：本回合不要埋新伏筆，請推進既有的伏筆。")
    return "\n".join(lines)


def for_player(state: dict) -> list[dict]:
    """線索簿：只列故事裡已經出現的伏筆，不含真相與幕次（避免劇透）。"""
    return [{"id": h["id"], "text": h["text"], "stage": h["stage"], "done": bool(h.get("archived")),
             "turn": h.get("created", 0)}
            for h in state.get("hooks", []) if h.get("seen", True)]


def progress_rate(turns: list[dict]) -> float | None:
    """實測用：有伏筆的回合裡，伏筆有推進或新增的比例（turns 是回合紀錄，看 rec["hooks_moved"]）。"""
    rs = [r for r in turns if "hooks_moved" in r]
    return sum(1 for r in rs if r["hooks_moved"]) / len(rs) if rs else None
