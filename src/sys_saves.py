"""存檔版本與逐版升級。

改了存檔格式時：
1. SAVE_VERSION 加一；
2. 寫一個 _vN_to_vN1(scen, state) 函式，轉換「一份狀態快照」（initial_state 與每回合的 state 都會套用）；
3. 登記到 UPGRADES。
讀檔時從存檔的版本一路升到目前版本；第一次升級前會留一份原檔備份（<檔名>.v<舊版>.bak）。
"""
from __future__ import annotations

import copy
import shutil
from pathlib import Path
from typing import Callable

import sys_appinfo as appinfo
from game_scenario import Scenario

SAVE_VERSION = 5
MIN_SAVE_VERSION = 5   # 1.0 前改格式時不寫升級函式，直接停止支援舊版存檔（使用者同意）；1.0 起改回逐版升級
# 1 V0.4.0 的格式（時間含刻度 time.tick、焦點 focus、模式 mode、已撿走的環境物 taken、上一章傳承 legacy；0.4.0 前的存檔不再支援）
# 2 V0.7.0：每回合的狀態快照改存「和上一份快照的差異」（turns[i].state_diff，見 pack／unpack），
#   檔案最上層加 summary（存檔清單用）與 game_id。快照內容不變，所以 1→2 不必轉換快照。
# 3 V0.9.0：summaries 改成節的列表 sections 與合併摘要 digest（見 game_memory）；快照新增 quests、kills、abandons、
#   accepts、drops、NPC 的 inv、created、aliases、custom_card。不支援 2 以前的存檔。
# 4 V0.12.0～0.13.1。
# 5 V0.14.0：移除交易（NPC 的商店庫存 stock）；回合紀錄新增物品轉移 transfers、敘事數值 adjust、AI 裁定 verdict。
#   不支援 4 以前的存檔。

# 版本 N 升到 N+1 的函式（轉換一份狀態快照）；MIN_SAVE_VERSION 以前的版本不升級
UPGRADES: dict[int, Callable[[Scenario, dict], None]] = {}


AUTOSAVE_NAME = "autosave"   # 自動存檔在存檔清單、讀檔與刪除 API 裡的名稱（玩家不能用這個名稱手動存檔）
OLD_AUTOSAVE_NAME = "舊自動存檔"


def is_autosave_name(name: str) -> bool:
    return str(name or "").strip().lower() == AUTOSAVE_NAME


def _file_field(path: Path, key: str) -> str | None:
    import json
    try:
        v = json.loads(path.read_text(encoding="utf-8")).get(key)
        return v if isinstance(v, str) else None
    except (OSError, ValueError, AttributeError):
        return None


def file_scenario(path: Path) -> str | None:
    """存檔裡記錄的劇本 ID（讀不出來時回傳 None）。"""
    return _file_field(path, "scenario")


def file_game_id(path: Path) -> str | None:
    """存檔屬於哪一局（0.7.0 以前的存檔沒有，回傳 None）。"""
    return _file_field(path, "game_id")


def migrate_autosaves(saves_dir: Path, autosave: Path) -> list[str]:
    """0.7.0 以前每個劇本各有一份自動存檔（<劇本>__autosave.json）。改成只有一份 autosave.json：
    最新的一份變成自動存檔，其餘改名成一般存檔「舊自動存檔」保留（不刪除玩家的進度）。回傳做了什麼。"""
    old = sorted(saves_dir.glob("*__autosave.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    done = []
    for i, p in enumerate(old):
        if i == 0 and not autosave.exists():
            p.replace(autosave)
            done.append(f"{p.name} → {autosave.name}")
            continue
        sid = p.name.split("__", 1)[0]
        dest = saves_dir / f"{sid}__{OLD_AUTOSAVE_NAME}.json"
        n = 2
        while dest.exists():
            dest = saves_dir / f"{sid}__{OLD_AUTOSAVE_NAME}{n}.json"
            n += 1
        p.replace(dest)
        done.append(f"{p.name} → {dest.name}")
    return done


def check_version(data: dict) -> int:
    v = data.get("version")
    if not isinstance(v, int) or v < 1:
        raise ValueError(f"不支援的存檔版本：{v}")
    if v > SAVE_VERSION:
        raise ValueError(f"存檔版本 {v} 比程式支援的 {SAVE_VERSION} 新，請更新 {appinfo.NAME}")
    if v < MIN_SAVE_VERSION:
        raise ValueError(f"這是舊版的存檔（版本 {v}），{appinfo.NAME} 0.9.0 起不再支援，請開新局")
    return v


# === 快照差異（存檔瘦身）===
# 每回合的完整快照大多和上一回合相同（人物、關係表），檔案裡只存差異：
#   {"鍵": 新值（非物件）, "鍵": {巢狀差異}, "鍵": {"$set": 整個新物件}, "$del": [刪掉的鍵]}
# 物件裡有 $ 開頭的鍵時不做巢狀差異，整個用 $set 取代（避免和標記混淆）。

def _dollar(d: dict) -> bool:
    return any(str(k).startswith("$") for k in d)


def diff(a: dict, b: dict) -> dict:
    out = {}
    for k, v in b.items():
        if k in a and a[k] == v:
            continue
        if isinstance(v, dict) and isinstance(a.get(k), dict) and not _dollar(v) and not _dollar(a[k]):
            out[k] = diff(a[k], v)
        elif isinstance(v, dict):
            out[k] = {"$set": v}
        else:
            out[k] = v
    gone = [k for k in a if k not in b]
    if gone:
        out["$del"] = gone
    return out


def patch(base: dict, d: dict) -> dict:
    """依差異產生新的快照（不修改 base）。"""
    out = copy.deepcopy(base)
    _apply(out, d)
    return out


def _apply(base: dict, d: dict) -> None:
    for k in d.get("$del", []):
        base.pop(k, None)
    for k, v in d.items():
        if k == "$del":
            continue
        if isinstance(v, dict) and set(v) == {"$set"}:
            base[k] = copy.deepcopy(v["$set"])
        elif isinstance(v, dict):
            if not isinstance(base.get(k), dict):
                base[k] = {}
            _apply(base[k], v)
        else:
            base[k] = copy.deepcopy(v)


def pack(data: dict) -> dict:
    """寫檔前：每回合的 state 換成 state_diff（不修改傳入的資料）。"""
    prev = data["initial_state"]
    turns = []
    for t in data["turns"]:
        if "state" not in t:
            turns.append(t)
            continue
        st = t["state"]
        row = {k: v for k, v in t.items() if k != "state"}
        if _dollar(prev) or _dollar(st):
            row["state"] = st
        else:
            row["state_diff"] = diff(prev, st)
        turns.append(row)
        prev = st
    return {**data, "turns": turns}


def unpack(data: dict) -> None:
    """讀檔後：state_diff 還原成完整的 state（就地修改；舊版存檔沒有 state_diff，不做事）。"""
    prev = data["initial_state"]
    for t in data["turns"]:
        if "state_diff" in t:
            t["state"] = patch(prev, t.pop("state_diff"))
        if "state" in t:
            prev = t["state"]


def scenario_id(data: dict) -> str:
    return data["scenario"]


def snapshots(data: dict) -> list[dict]:
    return [data["initial_state"], *(t["state"] for t in data["turns"] if "state" in t)]


def upgrade(scen: Scenario, data: dict, path: Path | None = None) -> list[int]:
    """把存檔資料就地升到 SAVE_VERSION，回傳經過的版本（例如 [2, 3]）；已是最新時回傳空串列。
    給了 path 且需要升級時，先備份原檔。"""
    v = check_version(data)
    steps = []
    if v < SAVE_VERSION and path is not None and path.exists():
        bak = path.with_name(f"{path.stem}.v{v}.bak")
        if not bak.exists():
            shutil.copy2(path, bak)
    while v < SAVE_VERSION:
        for st in snapshots(data):
            UPGRADES[v](scen, st)
        steps.append(v)
        v += 1
    data["version"] = v
    data["scenario"] = scen.id
    return steps


# === 世界改過之後讀舊存檔 ===

WORLD_CHANGED_NOTE = "其餘的進度照舊沿用，人物所在位置、數值等可能和新的設定不一致"


def world_changed(scen: Scenario, data: dict) -> bool:
    """存檔記下的世界指紋（上次存檔時的世界）和目前的世界不同。0.7.1 以前的存檔沒有指紋，不判斷。"""
    saved = data.get("world_fingerprint")
    return bool(saved) and saved != scen.fingerprint


def reconcile(scen: Scenario, state: dict) -> list[str]:
    """把存檔狀態對齊目前的世界（工坊刪改了人物、地點、欄位、時段、物品之後，舊存檔仍讀得進來）。
    就地修改，回傳給玩家看的說明（同一件事只說一次）。主角被刪掉時沒辦法接續，丟出 ValueError。"""
    import game_items as items
    from game_scenario import is_tag, stat_init, tag_option
    import game_quests as quests
    from game_state import npc_entry

    notes: list[str] = []
    pid = state["player"]["id"]
    if pid not in scen.characters:
        raise ValueError(f"這個存檔的主角「{state['player'].get('name', pid)}」已經不在世界裡，沒辦法接續")
    locs = scen.locations
    start_loc = scen.meta["start"]["location"]

    # 人物：刪掉的移除，新加的以人物卡初始值加入（先不在場，之後依行程出現）
    npcs = state.setdefault("npcs", {})
    for cid in [c for c in npcs if c not in scen.characters]:
        notes.append(f"人物「{npcs[cid].get('name', cid)}」已從世界移除")
        del npcs[cid]
    for cid, card in scen.characters.items():
        if cid != pid and cid not in npcs:
            npcs[cid] = npc_entry(scen, cid, card)
            notes.append(f"新人物「{npcs[cid]['name']}」加入")

    # 數值欄位：刪掉的移除、新加的補初始值；標籤狀態的值不在選項裡時回到初始值
    for h in (state["player"], *npcs.values()):
        for group, defs in (("skills", scen.skill_defs), ("status", scen.status_defs)):
            vals = h.setdefault(group, {})
            for k in [k for k in vals if k not in defs]:
                del vals[k]
            for k, sd in defs.items():
                if k not in vals or (is_tag(sd) and not tag_option(sd, vals[k])):
                    vals[k] = stat_init(sd)
        for k, sd in scen.attr_defs.items():
            if k not in h:
                h[k] = stat_init(sd)
        h.setdefault("alive", True)
    known = {it["id"] for it in scen.items}
    for h in npcs.values():   # 身上的物品：刪掉的物品移除
        h["inv"] = {k: v for k, v in h.get("inv", {}).items() if k in known}
        h.pop("stock", None)
    state["drops"] = {loc: {k: v for k, v in pile.items() if k in known}
                      for loc, pile in state.get("drops", {}).items() if loc in scen.locations}
    quests.reconcile(scen, state)

    # 地點
    if state.get("location") not in locs:
        notes.append(f"所在地「{state.get('location')}」已不存在，移到「{locs[start_loc].get('name', start_loc)}」")
        state["location"] = start_loc
    if state["player"].get("home") not in locs:
        state["player"]["home"] = start_loc
    visited = [x for x in state.get("visited", []) if x in locs]
    state["visited"] = visited + ([state["location"]] if state["location"] not in visited else [])
    state["agendas"] = {k: v for k, v in state.get("agendas", {}).items() if k in npcs}
    state["plans"] = {k: {**v, "slots": {s: x for s, x in (v.get("slots") or {}).items()
                                       if s in scen.time_slots and (x in locs or x == "away")}}
                      for k, v in state.get("plans", {}).items() if k in npcs and isinstance(v, dict)}
    state["met"] = [c for c in state.get("met", []) if c in state["npcs"]]
    state["known"] = [c for c in state.get("known", []) if c in state["npcs"]]   # 認識與稱呼（0.15.0）
    state["epithets"] = {c: v for c, v in (state.get("epithets") or {}).items() if c in state["npcs"] and isinstance(v, str)}
    ov = state.setdefault("overrides", {})   # 玩家改的文字：已經不存在的對象拿掉
    ov.setdefault("cards", {})
    for key, ids in (("items", {it["id"] for it in scen.items}), ("locations", set(locs)),
                     ("quests", {q["id"] for q in scen.quests})):
        if key in ov:
            ov[key] = {k: v for k, v in ov[key].items() if k in ids and isinstance(v, dict)}
    for k, v in (("hooks", []), ("director", {"quiet": 0, "last_event": 0, "recent": []}), ("skeleton", None), ("act", 1),
                 ("narration", {})):
        state.setdefault(k, v)
    for h in npcs.values():
        if h.get("location") not in locs and h.get("location") != "away":
            h["location"] = "away"
        ov = h.get("override")
        if ov and ov.get("location") not in locs and ov.get("location") != "away":
            del h["override"]

    # 時間：時段或刻度變少時，停在最後一格
    t = state["time"]
    if t.get("slot", 0) >= len(scen.time_slots):
        t["slot"] = len(scen.time_slots) - 1
        notes.append("時段設定改過，時間調整到當天最後一個時段")
    ticks = max(1, int(scen.calendar.ticks or 1))
    if t.get("tick", 0) >= ticks:
        t["tick"] = ticks - 1

    # 引用人物、物品、模式的其他欄位
    alive = {c for c, h in npcs.items() if h.get("alive", True)}
    state["party"] = [c for c in state.get("party", []) if c in alive]
    state["focus"] = [c for c in state.get("focus", []) if c in alive]
    for key in ("summons", "send_offs"):
        state[key] = [q for q in state.get(key, []) if q.get("npc") in alive]
    every = set(npcs) | {pid}
    state["rel"] = {a: {b: r for b, r in row.items() if b in every}
                    for a, row in state.get("rel", {}).items() if a in every}
    state["timers"] = {c: {s: v for s, v in row.items() if s in scen.status_defs}
                       for c, row in state.get("timers", {}).items() if c in every}
    cat = items.catalog(scen)
    gone = [i for i in state.get("inv", {}) if i not in cat]
    for i in gone:
        del state["inv"][i]
    if gone:
        notes.append(f"背包裡的「{'、'.join(gone)}」已從世界移除")
    mode = state.get("mode")
    if mode and (mode.get("id") not in scen.modes or any(w.get("id") not in alive for w in mode.get("with", []))):
        state["mode"] = None
        notes.append("進行中的模式已失效，回到探索")
    # 戰鬥：範本已不存在的雜兵刪掉；不在戰鬥時不留雜兵；指揮只留還在隊伍裡的人
    foes = state.get("foes") or {}
    gone = [f for f, h in foes.items() if h.get("enemy") not in scen.enemies]
    for f in gone:
        del foes[f]
    if gone:
        notes.append("有些敵人的範本已從世界移除，牠們離開了戰場")
    combat = scen.combat
    if not (combat and state.get("mode") and state["mode"]["id"] == combat["mode"]):
        foes.clear()
    state["foes"] = foes
    state["orders"] = {c: o for c, o in (state.get("orders") or {}).items() if c in state["party"]}
    state.setdefault("graveyard", [])

    # 0.9.0 新增的欄位：缺的補上；AI 新增事物放置的地點、連過去的地點被刪掉時，只是不再疊上（create.sync 會略過）
    for key, empty in (("kills", {}), ("abandons", []), ("accepts", []), ("created", []), ("aliases", {})):
        if not isinstance(state.get(key), type(empty)):
            state[key] = empty
    state.setdefault("custom_card", None)
    if _reconcile_created(scen, state, start_loc):
        notes.append(f"有些 AI 新增的事物連著已刪除的地點，改連到「{locs[start_loc].get('name', start_loc)}」")
    ids = {x["id"] for x in state["created"]} | set(scen.characters) | set(locs) | set(cat)
    state["aliases"] = {k: v for k, v in state["aliases"].items() if k in ids}
    return notes


def _reconcile_created(scen: Scenario, state: dict, start_loc: str) -> bool:
    """AI 新增的事物指向已經刪掉的地點時（新地點連過去的地方、它自己的出口、人物的行程、放置的地點），
    改指向開場地點，重新疊上。否則走那個出口、依行程找人物時會找不到地點。回傳有沒有改。"""
    import game_create as create
    locs = scen.locations   # 已經疊上這份狀態的 AI 地點
    changed = False
    for x in state.get("created", []):
        d = x.get("def") or {}
        if x.get("place") is not None and x["place"] not in locs:
            x["place"], changed = start_loc, True
        if x["kind"] == "location":
            link = x.setdefault("link", {})
            if link.get("from") not in locs or link.get("from") == x["id"]:
                link["from"], changed = start_loc, True
            exits = [e for e in d.get("exits") or [] if isinstance(e, dict) and e.get("to") in locs]
            if len(exits) != len(d.get("exits") or []) or not exits:
                d["exits"] = exits or [{"to": link["from"], **{k: link[k] for k in ("time", "ticks") if k in link}}]
                changed = True
        elif x["kind"] == "character":
            sch = d.get("schedule") or {}
            if sch.get("default") not in locs and sch.get("default") != "away":
                d.setdefault("schedule", {})["default"], changed = start_loc, True
    if changed:
        create.sync(scen, state)
    return changed
