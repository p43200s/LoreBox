"""遊戲狀態：一個可直接存成 JSON 的 dict，數值的唯一真實來源。

state = {
    "turn": 0,
    "time": {"day": 1, "slot": 4, "tick": 0},    # 時段內的第幾刻（世界沒有分刻度時一直是 0）
    "location": "沈記茶肆",
    "player": {"id": "<主角人物id>", "name": "...", "home": "...", "<能力值>": n, ...,
               "skills": {"<技能>": n, ...}, "status": {"<狀態>": n 或 "選項", ...}},
    "npcs": {"<id>": {同上（沒有 home）, "location": "...", "override": {"location", "until"}（選填）}},
                                                # 主角與 NPC 都有 "factions": ["<陣營id>"]（第一個是主要陣營）
    "party": ["<人物id>"],                      # 同行者：跟著主角移動，期間不照行程、不受位置覆寫影響
    "rel": {"<from>": {"<to>": {"<關係值>": n, "tags": [...]}}},   # 人際關係，見 game_relations.py
    "inv": {"<物品id>": n},                                         # 主角背包，見 game_items.py
    "taken": ["<環境物id>"],                     # 已經撿走的環境物
    "flags": {...},
    "fired_events": [...],
    "chronicle": [{"turn", "when", "text"}],   # 大事記（規則產生，永不遺失）
    "focus": ["<人物id>"],                      # 焦點：正在和誰說話（對人物行動時自動設定）
    "mode": {"id", "with": [{"id", "side"}], "since", "combat"?, "withdrawn"?} 或 None,   # 目前的模式；None＝探索
    "foes": {"<範本>#<n>": {...}},              # 戰鬥中的雜兵、"orders" 指揮、"graveyard" 墓地：見 game_combat.py
    "summons": [{"npc", "reason"}],            # 安排出場：下一回合開始時人物來到主角所在地（送出前可取消）
    "send_offs": [{"npc", "reason"}],          # 手動送客：下一回合開始時臨時出場的人物離開（送出前可取消）
    "weather": {"<區域>": {"id": "晴", "until": {"day", "slot"} 或 None}},
                                                # 天氣（以區域為鍵；目前只有 ""＝全世界共用一份）。id 是骰出或覆寫的天氣
                                                # （世界沒有天氣時是 ""），until 是覆寫的期限（None＝沒有覆寫，跨時段就重骰）
    "timers": {"<人物id>": {"<狀態>": 到期的絕對刻度}},   # 標籤狀態選項的 lasts 計時（見 game_rules.tick_statuses）
    "legacy": {"ending", "flags", "summary", "chapter"},  # 上一章的傳承（沒有時是空的），運算式讀 legacy.ending、legacy.flags；
                                                # summary（大事記）與 chapter（上一章名稱）放進說書人的系統 Prompt
    "overrides": {"cards": {"<id>": {"brief", "desc"}}},  # 玩家改過的人物卡文字（Game 另存一份，撤回、讀檔後蓋回來）
                                                # 0.15.0 再加 "items"／"locations"／"quests": {"<id>": {"name", "desc"}}（game_create.sync 疊上）
    "known": ["<人物id>"],                      # 另外認識的人（0.15.0；和主角有關係的本來就算認識，見 game_relations.is_known）
    "epithets": {"<人物id>": "蒙面人"},          # 不認識的人的稱呼（回合後整理時 AI 取的；沒有時用程式備用稱呼）
    # 小說系統（0.13.0）：
    "visited": ["<地點id>"],                    # 去過的地點（路線圖只畫這些和它們的鄰居）
    "met": ["<人物id>"],                        # 碰過面的人物（關係圖只畫這些和與主角有關係的，0.13.1）
    "hooks": [{"id": "H1", "text", "truth"?, "stage", "created", "progress", "act"?, "archived", "seen"}],   # 伏筆池（game_hooks）
    "director": {"quiet", "last_event", "recent", "seed"?},   # 敘事導演（game_director）：連續停滯回合、上次事件的回合、最近的事件、亂數種子
    "skeleton": {conflict, goal, acts, twists} 或 None, "act": 1,   # 劇情骨架與目前幕次（game_skeleton；None＝還沒規劃）
    "agendas": {"<人物id>": {"want", "hide", "next"}},   # AI 補的動機（創作者在人物卡寫的 agenda 不複製到這裡）
    "plans": {"<人物id>": {"day": n, "slots": {"<時段>": "<地點id 或 away>"}}},   # AI 排的行程（0.14.1，game_plans）
    "narration": {"preset", "view", "backstage"},   # 玩家在遊戲裡改的說書設定（沒改是空的）
}
主角與 NPC 都來自人物卡；主角不在 npcs 中。每個人物都有全部的技能與狀態（沒寫的是 init）。
"""
import copy
import random

import game_items as items
import game_relations as relations
from game_chrono import pick_weather
from game_expr import ExprError, Flags, evaluate
from game_scenario import SCHEDULE_SPECIAL, SKIES, Scenario, is_tag, stat_init, tag_option

WORLD_AREA = ""   # 天氣的區域鍵：0.6.0 全世界共用一份；日後依地點的 area 分區時，由 weather_area() 決定


def _values(scen: Scenario, card: dict, group: str) -> dict:
    given = card.get(group) or {}
    return {sid: given.get(sid, stat_init(sd)) for sid, sd in scen.sheet[group].items()}


def _holder(scen: Scenario, cid: str, card: dict) -> dict:
    return {"id": cid, "name": card.get("name", cid), **_values(scen, card, "attrs"),
            "skills": _values(scen, card, "skills"), "status": _values(scen, card, "status"),
            "factions": list(card.get("factions") or []), "alive": True}


def npc_entry(scen: Scenario, cid: str, card: dict) -> dict:
    """NPC 的開局資料：人物卡的數值，加上身上的物品（inventory）。"""
    return {**_holder(scen, cid, card), "location": "away",
            "inv": {k: int(v) for k, v in (card.get("inventory") or {}).items() if int(v) > 0}}


def empty_legacy() -> dict:
    return {"ending": "", "flags": {}, "summary": "", "chapter": "", "left_behind": []}


def new_state(scen: Scenario, player_name: str = "", protagonist: str = "", legacy: dict | None = None,
              rng: random.Random | None = None, custom: dict | None = None) -> dict:
    """legacy：上一章的傳承包（game_export.legacy_package 產生），依劇本的 inherit 白名單帶入。
    rng：開局骰天氣用（沒給時用新的亂數；開局狀態會整份存進存檔，重播不必重骰）。
    custom：自創主角的人物卡（game_cards）；給了就以保留 id $custom 當主角。protagonist 是 $custom 而沒給 custom 時，
    用傳承包裡上一章的自創主角人物卡。"""
    import game_cards as cards
    import game_create as create
    rng = rng or random.Random()
    start = scen.meta["start"]
    if custom is None and protagonist == cards.CUSTOM_ID:
        custom = (legacy or {}).get("custom_card")
        if custom is None:
            raise ValueError("自創主角需要人物卡")
    custom_card = cards.prepare(scen, custom) if custom is not None else None
    create.sync(scen, {"custom_card": custom_card})   # 把自創主角疊進人物表（也拿掉上一局疊上去的）
    pid = cards.CUSTOM_ID if custom_card else (protagonist or scen.default_protagonist)
    if pid not in scen.characters:
        raise ValueError(f"「{pid}」不是此劇本的出場人物")
    entry = scen.playable_entry(pid)
    player = _holder(scen, pid, scen.characters[pid])
    if player_name:
        player["name"] = player_name
    # 住處：playable 的 home，沒寫時為起始地點；運算式用 player.home（例如「回住處才睡得著」）
    player["home"] = entry.get("home") or entry.get("location") or start["location"]
    npcs = {cid: npc_entry(scen, cid, card) for cid, card in scen.characters.items() if cid != pid}
    import game_quests as quests   # game_quests 依賴本模組，於此延後 import

    state = {
        "turn": 0,
        "time": {"day": int(start.get("day", 1)), "slot": int(start.get("slot", 0)), "tick": int(start.get("tick", 0))},
        "location": entry.get("location") or start["location"],
        "player": player,
        "npcs": npcs,
        "rel": relations.build_table(scen, pid),
        "inv": items.starting_inventory(scen, pid),
        "taken": [],
        "revealed": [],   # 已解鎖的秘密 id（關鍵字 type: secret）
        "flags": dict(start.get("flags", {})),
        "fired_events": [],
        "chronicle": [],
        "focus": [],
        "mode": None,
        "summons": [],
        "foes": {}, "orders": {}, "graveyard": [],
        "send_offs": [],
        "weather": {WORLD_AREA: {"id": "", "until": None}},
        "timers": {},
        "party": [c for c in start.get("party", []) if c in npcs],   # 主角本人不算
        "legacy": empty_legacy(),
        "overrides": {"cards": {}},
        "quests": quests.initial(scen), "kills": {}, "abandons": [], "accepts": [],
        "created": [], "aliases": {},   # AI 新增的事物（game_create），只存在存檔裡
        "drops": {},   # 地點 -> {物品: 數量}：死者與倒下的敵人留下的東西（game_trade）
        "custom_card": custom_card,   # 自創主角的人物卡（沒有＝扮演劇本的主角）
        "visited": [entry.get("location") or start["location"]], "met": [],
        "hooks": [], "director": {"quiet": 0, "last_event": 0, "recent": []},
        "skeleton": copy.deepcopy(scen.meta["skeleton"]) if isinstance(scen.meta.get("skeleton"), dict) else None,
        "act": 1, "agendas": {}, "plans": {},
        "known": [], "epithets": {},   # 認識與稱呼（0.15.0，game_relations）
        "narration": {},   # 玩家在這一局改的說書設定（preset、view、backstage；見 narration_settings）
    }
    if legacy:
        apply_legacy(scen, state, legacy)
    import game_skeleton
    game_skeleton.plant_twists(state)   # 劇本骨架的預定轉折各建立一條伏筆（AI 規劃的骨架由 Game.plan_skeleton 埋）
    refresh_npc_locations(scen, state)
    mark_met(state)
    update_ages(scen, state)
    roll_weather(scen, state, rng)
    ctx = build_ctx(scen, state)
    for h in (state["player"], *state["npcs"].values()):   # 開局就帶著有持續時間的狀態（例如開場已經受傷）
        for sid, sd in scen.status_defs.items():
            if is_tag(sd):
                set_timer(scen, state, h["id"], sid, lasts_ticks(scen, tag_option(sd, h["status"].get(sid)), ctx, rng))
    quests.activate_opening(scen, state, rng)
    return state


# === 章節傳承 ===

def _pick(rule, pool) -> set:
    """inherit 的白名單：true＝全部，清單＝指定的那些。"""
    if rule is True:
        return set(pool)
    return set(rule or []) & set(pool)


def apply_legacy(scen: Scenario, state: dict, pkg: dict) -> None:
    """把上一章的傳承包依劇本的 inherit 白名單套用到新局的狀態。
    主角相同時才帶入主角的能力值、技能、狀態、物品與同行者（同行者取代 start.party）；關係與旗標一律帶入。"""
    if pkg.get("world") != scen.world_id:
        raise ValueError(f"傳承包屬於世界「{pkg.get('world')}」，不是這個世界")
    cont = scen.meta.get("continues") or []
    if pkg.get("scenario") not in cont:
        raise ValueError(f"這個劇本不是接續「{pkg.get('scenario_name') or pkg.get('scenario')}」的章節")
    inh = scen.meta.get("inherit") or {}
    player = state["player"]
    if pkg.get("protagonist") == player["id"]:
        old = pkg.get("player", {})
        for sid in _pick(inh.get("attrs"), scen.attr_defs):
            if sid in old:
                player[sid] = old[sid]
        for g in ("skills", "status"):
            for sid in _pick(inh.get(g), scen.sheet[g]):
                if sid in old.get(g, {}):
                    player[g][sid] = old[g][sid]
        keep = _pick(inh.get("items"), items.catalog(scen))
        for iid, n in (pkg.get("inv") or {}).items():
            if iid in keep:
                state["inv"][iid] = n
        if "party" in inh and "party" in pkg:
            keep = _pick(inh["party"], scen.characters)
            state["party"] = [c for c in pkg["party"] if c in keep and c in state["npcs"]]
        # 上一章同行、這一章沒有跟來的人：告訴說書人（不然他們會無聲消失）
        names = pkg.get("party_names") or {}
        left = [names.get(c, c) for c in pkg.get("party", []) if c not in state["party"]]
    else:
        left = []
    allowed = _pick(inh.get("rel"), scen.characters)
    for a, row in (pkg.get("rel") or {}).items():
        for b, rel in row.items():
            if a in scen.characters and b in scen.characters and a != b and (a in allowed or b in allowed):
                state["rel"].setdefault(a, {})[b] = {k: v for k, v in rel.items()
                                                     if k == relations.TAGS or k in scen.relation_defs}
    prefixes = inh.get("flags") or []
    old_flags = pkg.get("flags") or {}
    for k, v in old_flags.items():
        if any(k.startswith(p) for p in prefixes):
            state["flags"][k] = v
    state["legacy"] = {"ending": (pkg.get("ending") or {}).get("id", ""), "flags": dict(old_flags),
                       "summary": pkg.get("summary", ""), "chapter": pkg.get("scenario_name", ""), "left_behind": left}


# === 人物卡 ===

def card(scen: Scenario, state: dict, cid: str) -> dict:
    """人物卡加上玩家在這一局改過的文字（簡介、描述；名字不能改）。"""
    base = scen.characters[cid]
    ov = state.get("overrides", {}).get("cards", {}).get(cid)
    if not ov:
        return base
    out = dict(base)
    if "brief" in ov:
        out["brief"] = ov["brief"]
    if "desc" in ov:
        out["desc"] = {**(base.get("desc") or {}), **ov["desc"]}
    return out


def holder(state: dict, cid: str) -> dict:
    return state["player"] if cid == state["player"]["id"] else state["npcs"][cid]


# === 時間 ===

def slot_name(scen: Scenario, state: dict) -> str:
    return scen.time_slots[state["time"]["slot"]]


def time_text(scen: Scenario, state: dict) -> str:
    t = state["time"]
    return scen.calendar.text(t["day"], slot_name(scen, state), t.get("tick", 0))


def clock(scen: Scenario, state: dict) -> dict:
    """結構化的時間（畫面可以把一天的時段畫成一排小格，刻度畫成進度）。"""
    cal = scen.calendar
    d = cal.date(state["time"]["day"])
    slot = state["time"]["slot"]
    return {"era": cal.era, "year": d["year"] if cal.dated else None,
            "month": d["month"], "month_no": d["month_no"], "date": d["date"], "day": state["time"]["day"],
            "slot": scen.time_slots[slot], "slot_index": slot, "slots": list(scen.time_slots),
            "slot_skies": [SKIES.get(s, "") for s in scen.slot_skies],   # 每個時段的天色（CSS 的 sky-<key>；空字串＝不上色）
            "tick": state["time"].get("tick", 0), "ticks": cal.ticks, "tick_unit": cal.tick_unit,
            "weekday": cal.weekday(state["time"]["day"]), "holiday": (cal.holiday(state["time"]["day"]) or {}).get("name", ""),
            "rest": cal.is_rest(state["time"]["day"]), "text": time_text(scen, state),
            "clock": cal.clock_fields(slot, state["time"].get("tick", 0))["clock"]}   # "07:40"（0.15.0；沒有時刻是 ""）


def update_ages(scen: Scenario, state: dict) -> list[str]:
    """依目前日期重算主角與 NPC 的年齡（人物卡沒寫 age 的不處理），回傳年齡有變的人物 id。"""
    changed = []
    day = state["time"]["day"]
    for h in (state["player"], *state["npcs"].values()):
        age = scen.calendar.age(scen.characters[h["id"]], day)
        if age is not None and h.get("age") != age:
            if "age" in h:
                changed.append(h["id"])
            h["age"] = age
    return changed


def now_ticks(scen: Scenario, state: dict) -> int:
    t = state["time"]
    return scen.calendar.to_ticks(t["day"], t["slot"], t.get("tick", 0))


def slots_between(scen: Scenario, start: int, end: int) -> int:
    """從絕對刻度 start 到 end 之間跨過幾個時段交界（per_slot 效果套用的次數；不去重、不設上限）。"""
    per = scen.calendar.per_slot
    return max(0, end // per - start // per)


def advance_time(scen: Scenario, state: dict, ticks: int, rng: random.Random | None = None) -> tuple[bool, list[str]]:
    """推進 ticks 個刻度（不分刻度的世界，1 刻＝1 個時段）。
    回傳 (是否跨日, 經過的時段名稱)：經過的時段是這次前進「進入」的每個時段（依序、不重複、最多一天），
    給事件的 check_on: "slot" 與運算式 time.crossed 用，連續跳過好幾個時段也不會漏掉。
    實際跨過幾個時段（算 per_slot 效果的次數）用 slots_between。
    跨過時段交界時重骰天氣（rng 由 resolve 傳入，撤回／重播結果一致；覆寫期間不骰）。"""
    if ticks <= 0:
        return False, []
    cal = scen.calendar
    t = state["time"]
    start = cal.to_ticks(t["day"], t["slot"], t.get("tick", 0))
    end = start + ticks
    day, slot, tick = cal.from_ticks(end)
    first_slot = start // cal.per_slot + 1          # 第一個被「進入」的時段（以時段為單位的序號）
    last_slot = end // cal.per_slot
    crossed: list[str] = []
    for n in range(first_slot, min(last_slot, first_slot + cal.slots - 1) + 1):   # 超過一整天時每個時段都經過了
        name = scen.time_slots[n % cal.slots]
        if name not in crossed:
            crossed.append(name)
    new_day = day > t["day"]
    t.update(day=day, slot=slot, tick=tick)
    refresh_npc_locations(scen, state)
    if last_slot >= first_slot:
        roll_weather(scen, state, rng or random.Random())
    return new_day, crossed


# === 天氣 ===

def weather_area(scen: Scenario, location: str) -> str:
    """地點所屬的天氣區域鍵（0.6.0 一律是全世界共用的 ""；日後依 area 分區時改這裡）。"""
    return WORLD_AREA


def weather_weights(scen: Scenario, state: dict, area: str = WORLD_AREA) -> dict[str, float] | None:
    """骰天氣用的權重：月份 → 季節 → calendar.weather（日後在中間插入區域權重）。
    地點固定天氣不骰，見 current_weather。"""
    return scen.calendar.weather_weights(state["time"]["day"])


def roll_weather(scen: Scenario, state: dict, rng: random.Random) -> None:
    """重骰每個區域的天氣；覆寫還沒到期的區域不骰，到期的解除覆寫再骰。"""
    for area, w in state.setdefault("weather", {WORLD_AREA: {"id": "", "until": None}}).items():
        if w.get("until") is not None:
            if not _expired(state, w["until"]):
                continue
            w["until"] = None
        w["id"] = pick_weather(weather_weights(scen, state, area), rng) or ""


def set_weather(state: dict, area: str, name: str | None, until: dict | None) -> None:
    """天氣覆寫：name 為 None 時解除覆寫（天氣維持到下一次跨過時段重骰）。"""
    w = state.setdefault("weather", {}).setdefault(area, {"id": "", "until": None})
    if name is None:
        w["until"] = None
    else:
        w.update(id=name, until=until)


def current_weather(scen: Scenario, state: dict) -> str:
    """主角所在地此刻的天氣：地點固定天氣優先，否則是所屬區域的天氣；世界沒有天氣時是 ""。"""
    loc = scen.locations.get(state["location"], {})
    if loc.get("weather"):
        return loc["weather"]
    return (state.get("weather") or {}).get(weather_area(scen, state["location"]), {}).get("id", "")


def day_kind(scen: Scenario, day: int) -> dict:
    """星期與假日（0.14.1，運算式的 time.weekday／weekday_no／holiday／rest）。"""
    cal = scen.calendar
    h = cal.holiday(day)
    return {"weekday": cal.weekday(day), "weekday_no": cal.weekday_no(day) if cal.week else -1,
            "holiday": h["name"] if h else "", "rest": cal.is_rest(day)}


def clock_expr(scen: Scenario, state: dict) -> dict:
    """運算式的 time.hour／minute／clock（0.15.0）：clock 是 740 這樣的整數（7:40），方便寫 time.clock >= 800。
    世界的時段沒有開始時刻時都是 -1。"""
    c = scen.calendar.clock(state["time"]["slot"], state["time"].get("tick", 0))
    return {"hour": c[0], "minute": c[1], "clock": c[0] * 100 + c[1]} if c else {"hour": -1, "minute": -1, "clock": -1}


def season_info(scen: Scenario, state: dict) -> dict:
    """目前的季節：{"name", "desc"}（沒有季節時 name 是 ""）。"""
    name = scen.calendar.season(state["time"]["day"])
    return {"name": name, "desc": scen.calendar.season_desc(name)}


# === 狀態計時 ===

def lasts_ticks(scen: Scenario, option: dict, ctx: dict, rng) -> int | None:
    """標籤選項的持續時間（刻度數）；沒有 lasts 時回傳 None。運算式出錯時丟出 ExprError（呼叫端處理）。"""
    lasts = option.get("lasts") if isinstance(option, dict) else None
    if not lasts:
        return None
    slots = evaluate(lasts.get("time", 0), ctx, rng)
    ticks = evaluate(lasts.get("ticks", 0), ctx, rng)
    return scen.calendar.duration(max(slots or 0, 0), max(ticks or 0, 0))


def set_timer(scen: Scenario, state: dict, cid: str, sid: str, ticks: int | None) -> None:
    """狀態設成有 lasts 的選項時開始（或重新）計時；ticks 為 None 時清除這個狀態的計時。"""
    timers = state.setdefault("timers", {})
    if ticks is None:
        if sid in timers.get(cid, {}):
            del timers[cid][sid]
            if not timers[cid]:
                del timers[cid]
        return
    timers.setdefault(cid, {})[sid] = now_ticks(scen, state) + max(ticks, 1)


# === 人物位置 ===

def _expired(state: dict, until) -> bool:
    if not isinstance(until, dict):
        return False
    now = (state["time"]["day"], state["time"]["slot"])
    return now >= (until.get("day", 0), until.get("slot", 0))


def refresh_npc_locations(scen: Scenario, state: dict) -> None:
    """NPC 目前所在地：同行者一律在主角身邊（位置的唯一例外，不看行程與覆寫）；
    其他人有位置覆寫（呼喚、事件、分道揚鑣）時照覆寫，否則照人物卡的行程（時段名 → 地點，沒寫的用 default）。"""
    party = set(state.get("party", []))
    opens: dict = {}
    for cid, npc in state["npcs"].items():
        if not npc.get("alive", True):   # 死者不再出現在任何地方
            npc["location"] = "away"
            continue
        if cid in party:
            npc.pop("override", None)
            npc["location"] = state["location"]
            continue
        ov = npc.get("override")
        if ov and _expired(state, ov.get("until")):
            del npc["override"]
            ov = None
        if ov:
            npc["location"] = ov["location"]
            continue
        npc["location"] = scheduled_location(scen, state, cid, opens=opens)


def location_open(scen: Scenario, state: dict, lid: str, day: int | None = None, slot: int | None = None) -> bool:
    """地點的開放條件（open，0.14.1）在 (day, slot) 成不成立；沒寫＝一直開放。條件執行錯誤時當作開放。"""
    cond = (scen.locations.get(lid) or {}).get("open")
    if cond is None:
        return True
    st = state if day is None else {**state, "time": {**state["time"], "day": day, "slot": slot, "tick": 0}}
    try:
        return bool(evaluate(cond, build_ctx(scen, st)))
    except ExprError:
        return True


def ai_scheduled(scen: Scenario, cid: str) -> bool:
    """這個人物的行程要不要由 AI 每天排（人物卡 schedule.ai，或世界 ai.schedule；人物卡寫 false 可以排除）。"""
    sched = (scen.characters.get(cid) or {}).get("schedule") or {}
    return sched.get("ai", scen.ai.get("schedule", False)) is True


def written_slots(scen: Scenario, cid: str, day: int) -> dict:
    """創作者手寫、這一天適用的時段 {時段: 地點}：休息日用 schedule.rest（rest 的 default 等於每個時段都寫了），
    平日用 schedule 裡的時段名稱。休息日不套用平日的時段，才不會週日還去上學。"""
    sched = scen.characters[cid].get("schedule") or {}
    if scen.calendar.is_rest(day):
        rest = sched.get("rest") if isinstance(sched.get("rest"), dict) else {}
        if "default" in rest:
            return {s: rest.get(s, rest["default"]) for s in scen.time_slots}
        return {s: v for s, v in rest.items() if s in scen.time_slots}
    return {s: v for s, v in sched.items() if s not in SCHEDULE_SPECIAL and s != "default"}


def scheduled_location(scen: Scenario, state: dict, cid: str, day: int | None = None, slot: int | None = None,
                       opens: dict | None = None) -> str:
    """照行程這個人物在 (day, slot) 應該在哪裡（不看同行與位置覆寫）：
    手寫的時段（休息日看 schedule.rest）→ AI 排的行程 → default。排到關閉的地點（open 不成立）就往下一個退，
    default 也關閉時是 away。opens 是同一次計算共用的快取 {地點: 開不開}（只在 day、slot 是現在時使用）。"""
    now = day is None
    day = state["time"]["day"] if now else day
    slot = state["time"]["slot"] if slot is None else slot
    sname = scen.time_slots[slot]
    sched = scen.characters[cid].get("schedule") or {}
    cands = []
    hand = written_slots(scen, cid, day).get(sname)
    if hand:
        cands.append(hand)
    else:
        plan = (state.get("plans") or {}).get(cid)
        if plan and plan.get("day") == day and (plan.get("slots") or {}).get(sname):
            cands.append(plan["slots"][sname])
    cands.append(sched.get("default", "away"))
    for lid in cands:
        if lid == "away":
            return lid
        if lid not in scen.locations:
            continue
        if now and opens is not None:
            if lid not in opens:
                opens[lid] = location_open(scen, state, lid)
            ok = opens[lid]
        else:
            ok = location_open(scen, state, lid, day, slot)
        if ok:
            return lid
    return "away"


def release_on_leave(scen: Scenario, state: dict, left: str) -> list[str]:
    """主角離開 left：until 為 "leave" 的覆寫解除，人物回歸行程。
    回傳被留在 left 的人物 id（覆寫解除前人在那裡、主角走後就不在身邊了），給說書人一句交代。"""
    stayed = []
    for cid, npc in state["npcs"].items():
        ov = npc.get("override")
        if ov and ov.get("until", "leave") == "leave" and ov["location"] == left:
            del npc["override"]
            if npc.get("location") == left:
                stayed.append(cid)
    refresh_npc_locations(scen, state)
    return [c for c in stayed if state["npcs"][c]["location"] != state["location"]]   # 照行程剛好也在目的地的不算


def present_npcs(state: dict) -> list[str]:
    """在場人物：人在主角所在地（同行者由 refresh_npc_locations 保證和主角同地）。死者不算。"""
    return [cid for cid, n in state["npcs"].items() if n["location"] == state["location"] and n.get("alive", True)]


def mark_met(state: dict) -> None:
    """把在場人物記成碰過面（關係圖只畫碰過面或和主角有關係的人物，0.13.1）。"""
    met = state.setdefault("met", [])
    met.extend(c for c in present_npcs(state) if c not in met)


# === 同行 ===

def join_party(scen: Scenario, state: dict, cid: str) -> None:
    party = state.setdefault("party", [])
    if cid not in party:
        party.append(cid)
    refresh_npc_locations(scen, state)


def leave_party(scen: Scenario, state: dict, cid: str) -> None:
    """離開隊伍：留在目前地點，主角離開這裡之後才回到自己的行程（用 until: leave 的位置覆寫）。"""
    state["party"] = [c for c in state.get("party", []) if c != cid]
    state["npcs"][cid]["override"] = {"location": state["location"], "until": "leave"}
    refresh_npc_locations(scen, state)


def absent_npcs(state: dict) -> list[str]:
    """不在場的出場人物（「不在場人物」選單）。死者不算（在墓地）。"""
    here = set(present_npcs(state))
    return [cid for cid, n in state["npcs"].items() if cid not in here and n.get("alive", True)]


# === 運算式 ===

def build_ctx(scen: Scenario, state: dict, target: str | None = None, new_day: bool = False,
              crossed: list[str] | None = None, with_item: str = "") -> dict:
    """運算式的根命名空間。player / npc / npcs 直接引用 state 內的資料，效果套用後即時反映。
    target 是本次行動對象的 id（人物、物品、環境物、地點、技能皆可）；是 NPC 時 npc 才有值。
    with_item 是組合互動時玩家選的物品 id（其他時候是 ""）。weather 是主角所在地的天氣（套用地點固定天氣後）。"""
    loc_id = state["location"]
    loc = scen.locations.get(loc_id, {})
    date = scen.calendar.date(state["time"]["day"])
    npc = relations.NpcView(scen, state, target) if target in state["npcs"] else None
    flags = state["flags"]
    if not isinstance(flags, Flags):
        flags = state["flags"] = Flags(flags)
    leg = state.get("legacy") or empty_legacy()
    mode = state.get("mode")
    import game_quests as quests
    return {
        "player": state["player"],
        "npc": npc,
        "npcs": relations.NpcsView(scen, state),
        "rel": relations.RelView(scen, state, target if npc is not None else None),
        "inv": items.InvView(scen, state),
        "quests": quests.QuestsView(scen, state),
        "flags": flags,
        "time": {"day": state["time"]["day"], "slot": state["time"]["slot"], "tick": state["time"].get("tick", 0),
                 "slot_name": slot_name(scen, state), "new_day": new_day, "crossed": list(crossed or []),
                 "year": date["year"], "month": date["month_no"], "month_name": date["month"],
                 "date": date["date"], "day_of_year": date["day_of_year"],
                 "season": scen.calendar.season(state["time"]["day"]), **day_kind(scen, state["time"]["day"]),
                 **clock_expr(scen, state)},
        "weather": current_weather(scen, state),
        "with_item": with_item or "",
        "location": loc_id,
        "here": {"id": loc_id, "name": loc.get("name", loc_id)},
        "target": target or "",
        "party": list(state.get("party", [])),   # 同行者的 id：'莉莉絲' in party
        "mode": mode["id"] if mode else "",
        "foes": {"count": sum(1 for f in state.get("foes", {}).values() if f.get("out") is None)},   # 還在場上的雜兵
        "legacy": {"ending": leg.get("ending", ""), "flags": Flags(leg.get("flags") or {})},
        "turn": state["turn"],
    }
