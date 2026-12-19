"""AI 新增的事物：人物、物品、地點、任務（核心目標 ③ 的程式端）。

AI 只提供文字欄位與「從清單中挑選」的欄位，數值一律由程式推算（0.13.0 起世界不再寫範本）：

"generate": {"character": true, "item": true, "location": true, "quest": false}   # 允許 AI 新增哪些類別
- 沒寫的類別：人物、物品、地點開啟，任務關閉。上限是「還沒經過節檢查的新增數量」（固定 8、8、4、3），
  每次節檢查（apply_review）之後重新計算。
- 新人物是配角，數值都是能力值、技能、狀態的初始值（init），沒有陣營（AI 從陣營清單挑的除外），
  出現在目前地點並留在那裡（行程 default 是那裡）。新物品不直接進背包，放在目前地點成為環境物，
  原型只有內建的「雜物」「線索」「鑰匙」（沒有數值效果）。新地點以出口接在目前地點（耗時是出口的預設值）。
  新任務沒有獎勵與期限，掛在委託人身上，沒有委託人時掛在當時地點的布告欄或地點（見 game_quests.board_for_ai）。

存放：state["created"] = [{"id", "kind", "def", "place", "touched", "reviewed", "turn", ...}]，**只存在存檔裡，
絕不寫進世界的原始檔**。ID 一律加前綴 ai_。遊玩時 sync() 把它們疊到記憶體裡的 Scenario 上（開局、讀檔、撤回、
重做時都要重新疊一次，見 Game.state），規則引擎就像對待一般的人物、地點一樣。
互動紀錄（touched）：主角以它為對象行動、關係有變化、物品進了背包、到過那個地點、任務被接下。
節檢查（apply_review）由 AI 提建議、程式做決定：已互動的一律保留；沒互動過、判定無後續的刪除；判定重複的併進
同類別的另一個項目（名稱變成別名，存在 state["aliases"]）。
另存為新世界（save_as_world）：原世界＋保留下來的生成物另存成一個新世界資料夾，生成物去掉前綴、寫成一般的世界檔。
"""
import copy
import json
import re
import shutil
from pathlib import Path

import game_items as items
import game_quests as quests
from game_scenario import Scenario, check_keys, classify_file, file_name, make_id
from game_cards import CUSTOM_ID
from game_state import npc_entry, present_npcs

PREFIX = "ai_"
KINDS = ("character", "item", "location", "quest")
KIND_LABEL = {"character": "人物", "item": "物品", "location": "地點", "quest": "任務"}
DEFAULT_CAPS = {"character": 8, "item": 8, "location": 4, "quest": 3}
DEFAULT_ENABLED = {"character": True, "item": True, "location": True, "quest": False}
BUILTIN_ARCHETYPES = ({"name": "雜物", "desc": "沒有特別用途的東西"},
                      {"name": "線索", "desc": "可以拿來查看、向人出示的東西"},
                      {"name": "鑰匙", "desc": "打開某處或通過某個關卡要用的東西"})
NAME_MAX, TEXT_MAX = 20, 400


class CreateError(Exception):
    """AI 提的新事物不能建立（類別關閉、達到上限、名稱重複、挑了清單以外的選項）。"""


# === 設定 ===

def settings(scen: Scenario, kind: str) -> dict:
    g = scen.world.get("generate")
    g = g if isinstance(g, dict) else {}
    on = g.get(kind)
    return {"enabled": on if isinstance(on, bool) else DEFAULT_ENABLED[kind], "cap": DEFAULT_CAPS[kind]}


def archetypes(scen: Scenario) -> list[dict]:
    return list(BUILTIN_ARCHETYPES)


def validate(scen: Scenario, e: list[str]) -> None:
    """world.json 的 generate：{"character": true, "item": true, "location": true, "quest": false}。"""
    g = scen.world.get("generate")
    if g is None:
        return
    if not isinstance(g, dict):
        e.append("world.json 的 generate 必須是物件，例如 {\"character\": true, \"quest\": false}")
        return
    check_keys(g, KINDS, "world.json generate", e)
    for kind in KINDS:
        if kind in g and not isinstance(g[kind], bool):
            e.append(f"world.json generate.{kind} 必須是 true 或 false（允許 AI 新增{KIND_LABEL[kind]}）")


# === 疊到 Scenario 上 ===

def entries(state: dict) -> list[dict]:
    return state.setdefault("created", [])


def find(state: dict, eid: str) -> dict | None:
    return next((x for x in state.get("created", []) if x["id"] == eid), None)


def sync(scen: Scenario, state: dict) -> None:
    """把 state["created"] 疊到記憶體裡的 Scenario（先拿掉上一次疊上去的）。世界檔不動。"""
    applied = scen.__dict__.setdefault("_created_applied", {"characters": [], "items": [], "quests": [],
                                                             "locations": [], "exits": [], "objects": [], "text": []})
    for obj, key, old in reversed(applied["text"]):   # 先還原玩家改過的世界文字（0.15.0）
        if old is _MISSING:
            obj.pop(key, None)
        else:
            obj[key] = old
    for cid in applied["characters"]:
        scen.characters.pop(cid, None)
    for lid in applied["locations"]:
        scen.meta["locations"].pop(lid, None)
    scen.items = [it for it in scen.items if it["id"] not in applied["items"]]
    scen.quests = [q for q in scen.quests if q["id"] not in applied["quests"]]
    for lid, obj in applied["exits"]:
        loc = scen.meta["locations"].get(lid)
        if loc and isinstance(loc.get("exits"), list):
            loc["exits"] = [x for x in loc["exits"] if x is not obj]
    for lid, obj in applied["objects"]:
        loc = scen.meta["locations"].get(lid)
        if loc and isinstance(loc.get("objects"), list):
            loc["objects"] = [x for x in loc["objects"] if x is not obj]
    for v in applied.values():
        v.clear()
    scen.__dict__.pop("_edges", None)   # game_geo 快取的出口表要重算
    for x in state.get("created", []):   # 地點先疊（人物、物品要放在那裡）
        if x["kind"] == "location":
            d = copy.deepcopy(x["def"])
            scen.meta["locations"][x["id"]] = d
            applied["locations"].append(x["id"])
    for x in state.get("created", []):
        d = copy.deepcopy(x["def"])
        if x["kind"] == "character":
            scen.characters[x["id"]] = d
            applied["characters"].append(x["id"])
        elif x["kind"] == "item":
            scen.items.append(d)
            applied["items"].append(x["id"])
            loc = scen.meta["locations"].get(x.get("place"))
            if loc is not None and x.get("object"):
                obj = copy.deepcopy(x["object"])
                loc.setdefault("objects", []).append(obj)
                applied["objects"].append((x["place"], obj))
        elif x["kind"] == "quest":
            scen.quests.append(d)
            applied["quests"].append(x["id"])
        elif x["kind"] == "location":
            link = x.get("link") or {}
            loc = scen.meta["locations"].get(link.get("from"))
            if loc is not None:
                ex = {"to": x["id"], **{k: link[k] for k in ("time", "ticks") if k in link}}
                loc.setdefault("exits", []).append(ex)
                applied["exits"].append((link["from"], ex))
    custom = state.get("custom_card")   # 自創主角的人物卡（game_cards）也只存在存檔裡
    if custom:
        scen.characters[CUSTOM_ID] = copy.deepcopy(custom)
        applied["characters"].append(CUSTOM_ID)
    _apply_text_overrides(scen, state, applied["text"])


_MISSING = object()
TEXT_EDIT_KEYS = ("name", "desc")   # 玩家在遊戲中能改的文字（物品、地點、任務；0.15.0）
EDIT_KINDS = ("item", "location", "quest")


def edit_target(scen: Scenario, kind: str, eid: str) -> dict | None:
    """物品、地點、任務在記憶體 Scenario 裡的那一份定義（玩家改文字時改的就是它）。"""
    if kind == "item":
        return next((it for it in scen.items if it["id"] == eid), None)
    if kind == "location":
        return scen.meta["locations"].get(eid)
    if kind == "quest":
        return next((q for q in scen.quests if q["id"] == eid), None)
    return None


def _apply_text_overrides(scen: Scenario, state: dict, log: list) -> None:
    """state["overrides"] 的 items／locations／quests（玩家改的名稱與描述）疊到 Scenario；log 記原值，下次 sync 還原。"""
    ov = state.get("overrides") or {}
    for kind in EDIT_KINDS:
        for eid, vals in (ov.get(kind + "s") or {}).items():
            obj = edit_target(scen, kind, eid)
            if obj is None or not isinstance(vals, dict):
                continue
            for k in TEXT_EDIT_KEYS:
                if isinstance(vals.get(k), str) and vals[k].strip():
                    log.append((obj, k, obj.get(k, _MISSING)))
                    obj[k] = vals[k]


# === 建立 ===

def _all_names(scen: Scenario) -> set[str]:
    names = {c.get("name") for c in scen.characters.values()} | {it["name"] for it in scen.items}
    names |= {q["name"] for q in scen.quests}
    for loc in scen.locations.values():
        names.add(loc.get("name"))
        names |= set(loc.get("aliases") or [])
    return {n for n in names if n}


def _all_ids(scen: Scenario) -> set[str]:
    return (set(scen.characters) | set(scen.locations) | {it["id"] for it in scen.items}
            | {q["id"] for q in scen.quests} | set(scen.objects))


def _traces(state: dict) -> set[str]:
    """移除了的生成物可能還留在狀態裡的 id（撿走的環境物、玩家改過的人物卡、擊敗數、關係）：新生成物不重用，
    否則同名再出現時會接收到舊的紀錄（例如物品被當成已經撿走而不出現）。"""
    out = set(state.get("taken", [])) | set((state.get("overrides") or {}).get("cards", {}))
    out |= set(state.get("kills", {})) | set(state.get("rel", {}))
    return out | {t[:-2] for t in state.get("taken", []) if isinstance(t, str) and t.endswith("_物")}


def _new_id(scen: Scenario, name: str, state: dict | None = None) -> str:
    base = PREFIX + make_id(name)
    used = _all_ids(scen) | (_traces(state) if state else set())
    out, i = base, 1
    while out in used:
        i += 1
        out = f"{base}_{i}"
    return out


def _text(fields: dict, key: str, limit: int = TEXT_MAX, required: bool = False) -> str:
    v = fields.get(key, "")
    if not isinstance(v, str):
        raise CreateError(f"{key} 必須是文字")
    v = v.strip()[:limit]
    if required and not v:
        raise CreateError(f"缺少 {key}")
    return v


def pending_count(state: dict, kind: str) -> int:
    return sum(1 for x in state.get("created", []) if x["kind"] == kind and not x.get("reviewed"))


def can_create(scen: Scenario, state: dict, kind: str) -> bool:
    s = settings(scen, kind)
    return bool(s["enabled"]) and pending_count(state, kind) < s["cap"]


def create_entity(scen: Scenario, state: dict, kind: str, fields: dict) -> dict:
    """建立一個新事物並寫入 state["created"]、疊到 scen 上。回傳 {"id", "kind", "name", "fact"}。
    fields 只收文字與清單選項（見各類別的 _make_*）；不合規定時丟出 CreateError，什麼都不改。"""
    if kind not in KINDS:
        raise CreateError(f"不認得的類別「{kind}」")
    if not isinstance(fields, dict):
        raise CreateError("欄位必須是物件")
    s = settings(scen, kind)
    if not s["enabled"]:
        raise CreateError(f"這個世界不讓 AI 新增{KIND_LABEL[kind]}")
    if pending_count(state, kind) >= s["cap"]:
        raise CreateError(f"新增的{KIND_LABEL[kind]}已達上限（{s['cap']}），要等下一次節檢查")
    name = _text(fields, "name", NAME_MAX, required=True)
    if name in _all_names(scen):
        raise CreateError(f"已經有叫「{name}」的人物、物品、地點或任務")
    eid = _new_id(scen, name, state)
    here = state["location"]
    entry = {"id": eid, "kind": kind, "place": here, "touched": False, "reviewed": False, "turn": state["turn"]}
    entry.update(globals()[f"_make_{kind}"](scen, state, s, eid, name, fields))
    entries(state).append(entry)
    sync(scen, state)
    if kind == "character":
        state["npcs"][eid] = npc_entry(scen, eid, scen.characters[eid])
        state.setdefault("known", []).append(eid)   # AI 只建劇情裡有名字的人物：主角已經聽過名字（0.15.0）
        from game_state import refresh_npc_locations
        refresh_npc_locations(scen, state)
    elif kind == "quest":
        state.setdefault("quests", {})[eid] = quests._entry("pending")
    return {"id": eid, "kind": kind, "name": name, "fact": entry["fact"]}


PLAYER_KINDS = ("character", "item", "location")


def add_by_player(scen: Scenario, state: dict, kind: str, fields: dict, card: dict | None = None) -> dict:
    """玩家在遊戲中新增人物、物品、地點（0.15.0）。和 AI 新增事物走同一套（ID 前綴 ai_、另存新世界、移除），
    但不受世界的開關與數量上限限制，而且一開始就算互動過、檢查過（節檢查不會刪）。
    人物：fields 是 {name, gender, age, brief, desc, where: "here"|"away"}，或給 card（人物卡內容，例如 AI 生成或匯入的）；
    人物卡經 game_cards.prepare 檢查，數值超出範圍或格式不對時丟出 CreateError。玩家新增的人物直接算認識。
    物品：{name, desc, count}，放進主角背包。地點：{name, desc, indoor}，和目前所在的地點相連。"""
    import game_cards as cards
    if kind not in PLAYER_KINDS:
        raise CreateError(f"不能新增「{kind}」")
    if not isinstance(fields, dict):
        raise CreateError("欄位必須是物件")
    src = card if isinstance(card, dict) else fields
    name = _text(src, "name", NAME_MAX, required=True)
    if name in _all_names(scen):
        raise CreateError(f"已經有叫「{name}」的人物、物品、地點或任務")
    eid = _new_id(scen, name, state)
    here = state["location"]
    entry = {"id": eid, "kind": kind, "place": here, "touched": True, "reviewed": True, "turn": state["turn"],
             "origin": "player"}
    where = scen.locations[here]["name"]
    if kind == "character":
        raw = card if isinstance(card, dict) else {k: fields[k] for k in ("name", "gender", "age", "brief", "desc")
                                                     if k in fields and fields[k] not in ("", None)}
        try:
            d = cards.prepare(scen, {k: v for k, v in raw.items() if k in cards.CARD_KEYS})
        except ValueError as e:
            raise CreateError(str(e).replace("自創主角", "新人物")) from e
        d["name"] = name
        _clamp_stats(scen, d)
        away = fields.get("where") == "away"
        d["schedule"] = {"default": "away" if away else here}
        entry["def"] = d
        entry["fact"] = f"{name}" + ("（不在場）" if away else f"出現在{where}")
    elif kind == "item":
        count = fields.get("count", 1)
        if not (isinstance(count, int) and not isinstance(count, bool) and 1 <= count <= 999):
            raise CreateError("數量必須是 1～999 的整數")
        entry["def"] = {"id": eid, "name": name, "desc": _text(fields, "desc")}
        entry["archetype"] = "雜物"
        entry["count"] = count
        entry["fact"] = f"主角身上有{name}（{entry['def']['desc']}）" if entry["def"]["desc"] else f"主角身上有{name}"
    else:
        entry.update(_make_location(scen, state, settings(scen, "location"), eid, name, fields))
    entries(state).append(entry)
    sync(scen, state)
    if kind == "character":
        state["npcs"][eid] = npc_entry(scen, eid, scen.characters[eid])
        if eid not in state.setdefault("known", []):
            state["known"].append(eid)
        from game_state import refresh_npc_locations
        refresh_npc_locations(scen, state)
    elif kind == "item":
        inv = state.setdefault("inv", {})
        inv[eid] = inv.get(eid, 0) + entry["count"]
    return {"id": eid, "kind": kind, "name": name, "fact": entry["fact"]}


def _clamp_stats(scen: Scenario, card: dict) -> None:
    """人物卡的能力值、技能、數值型狀態夾在定義的範圍內（範圍是運算式時不處理，執行時再夾）。"""
    from game_scenario import is_tag
    for g in ("attrs", "skills", "status"):
        for sid, v in list((card.get(g) or {}).items()):
            sd = scen.stat_def(g, sid)
            if sd is None or is_tag(sd) or not isinstance(v, int):
                continue
            lo, hi = sd.get("min"), sd.get("max")
            if isinstance(lo, int) and v < lo:
                card[g][sid] = lo
            elif isinstance(hi, int) and v > hi:
                card[g][sid] = hi


def _make_character(scen, state, s, eid, name, fields) -> dict:
    card = {"name": name, "minor": True, "schedule": {"default": state["location"]}}
    for k in ("gender", "brief"):
        if fields.get(k):
            card[k] = _text(fields, k, 10 if k == "gender" else 80)
    desc = fields.get("desc") or {}
    if not isinstance(desc, dict):
        raise CreateError("desc 必須是 {描述欄位: 文字}")
    keys = {f["id"] for f in scen.desc_defs}
    card["desc"] = {k: str(v).strip()[:TEXT_MAX] for k, v in desc.items() if k in keys and str(v).strip()}
    fac = fields.get("faction")   # 數值都用初始值（npc_entry 補上）
    if fac:
        if not isinstance(fac, str) or fac not in scen.factions:
            raise CreateError(f"沒有陣營「{fac}」")
        card["factions"] = [fac]
    where = scen.locations[state["location"]]["name"]
    return {"def": card, "fact": f"新人物「{name}」出現在{where}" + (f"：{card['brief']}" if card.get("brief") else "")}


def _make_item(scen, state, s, eid, name, fields) -> dict:
    pick = fields.get("archetype") or "雜物"
    arch = next((a for a in archetypes(scen) if a["name"] == pick), None)
    if arch is None:
        raise CreateError(f"沒有物品原型「{pick}」（可選：{'、'.join(a['name'] for a in archetypes(scen))}）")
    item = {"id": eid, "name": name, "desc": _text(fields, "desc") or arch.get("desc", "")}
    for k in ("value", "hidden", "use"):
        if k in arch:
            item[k] = copy.deepcopy(arch[k])
    obj = {"id": f"{eid}_物", "name": name, "item": eid}
    where = scen.locations[state["location"]]["name"]
    return {"def": item, "archetype": arch["name"], "object": obj, "fact": f"{where}有一件{name}（{item['desc']}）"}


def _make_location(scen, state, s, eid, name, fields) -> dict:
    indoor = fields.get("indoor")
    if indoor is not None and not isinstance(indoor, bool):
        raise CreateError("indoor 必須是 true 或 false")
    here = state["location"]
    cost = _usual_exit_cost(scen, here)
    link = {"from": here, **cost}
    loc = {"name": name, "desc": _text(fields, "desc"), "exits": [{"to": here, **cost}]}
    if indoor is not None:
        loc["indoor"] = indoor
    return {"def": loc, "link": link, "fact": f"從{scen.locations[here]['name']}可以前往新的地點「{name}」"}


def _usual_exit_cost(scen: Scenario, lid: str) -> dict:
    """新地點的出口耗時：目前地點的出口最常用的耗時（{"time"}、{"ticks"} 或兩者），沒有出口時看整個世界；都沒有就不寫。"""
    def costs(exits):
        return [tuple((k, x[k]) for k in ("time", "ticks") if k in x) for x in exits or [] if isinstance(x, dict)]
    pool = costs(scen.locations[lid].get("exits"))
    if not pool:
        pool = [c for loc in scen.locations.values() for c in costs(loc.get("exits"))]
    if not pool:
        return {}
    return dict(max(set(pool), key=lambda c: (pool.count(c), -pool.index(c))))


def _make_quest(scen, state, s, eid, name, fields) -> dict:
    q = {"id": eid, "name": name, "desc": _text(fields, "desc"), "start": False}
    giver = fields.get("giver")
    if giver:
        if not isinstance(giver, str) or giver not in scen.characters:
            raise CreateError(f"委託人「{giver}」不是人物")
        q["giver"] = giver
    else:
        q["board"] = quests.board_for_ai(scen, state)
    stages = fields.get("stages")
    if not (isinstance(stages, list) and stages):
        raise CreateError("stages（階段）至少要有一個")
    clean = []
    for st in stages[:5]:
        if not isinstance(st, dict) or not isinstance(st.get("type"), str) or st["type"] == "custom":
            raise CreateError("AI 新增的任務只能用 reach、deliver、talk、defeat、relation、time 這些類型")
        allowed = set(quests.STAGE_TYPES[st["type"]][0] + quests.STAGE_TYPES[st["type"]][1]) | {"type", "text"} \
            if st["type"] in quests.STAGE_TYPES else {"type"}
        clean.append({k: v for k, v in st.items() if k in allowed})
    errs: list[str] = []
    for i, st in enumerate(clean):
        quests._check_stage(scen, st, f"第 {i + 1} 個階段", errs)
    if errs:
        raise CreateError("；".join(errs))
    q["stages"] = clean
    who = scen.characters[giver]["name"] if giver else ""
    return {"def": q, "fact": f"{who + '提出了' if who else '出現了'}新的委託「{name}」" + (f"：{q['desc']}" if q["desc"] else "")}


# === 互動紀錄 ===

def note_turn(scen: Scenario, state: dict, npc: str | None, kind: str, rid: str | None, deltas: list[dict]) -> None:
    """回合結束時標記主角互動過的生成物（見模組說明）。"""
    made = {x["id"]: x for x in state.get("created", [])}
    if not made:
        return
    hit = set()
    if npc:
        hit.add(npc)
    if kind == "object" and rid in scen.objects:
        hit.add(scen.objects[rid][1].get("item"))
    if kind in ("ware", "offer") and rid:
        hit.add(rid.partition(".")[2])
    hit.add(state["location"])
    hit |= {x for x, n in state.get("inv", {}).items() if n > 0}
    for d in deltas:
        if d["owner"] in ("relation", "tags"):
            hit |= set(d["path"].split(".")[1:3])
    for qid, st in state.get("quests", {}).items():
        if st["status"] != "pending":
            hit.add(qid)
    for eid in hit & set(made):
        made[eid]["touched"] = True


# === 節檢查 ===

def apply_review(scen: Scenario, state: dict, review: dict, only: set[str] | None = None) -> list[dict]:
    """套用節檢查的建議（AI 提，程式決定）。review：{生成物 id: {"verdict": "keep"|"drop"|"merge", "into": id}}。
    已互動的一律保留；沒互動過、判定 drop 的刪除；判定 merge 而且 into 是同類別的另一個項目時刪除並把名稱記成別名。
    所有還在的生成物都標成已檢查（上限重新計算）；only 給了時只處理、只標記這些 id（節只檢查自己那幾回合新增的）。
    回傳實際的處理 [{"id", "name", "action": keep|drop|merge, "into"?}]。"""
    out = []
    kinds_of = {**{c: "character" for c in scen.characters}, **{lid: "location" for lid in scen.locations},
                **{it["id"]: "item" for it in scen.items}, **{q["id"]: "quest" for q in scen.quests}}
    for x in list(state.get("created", [])):
        if only is not None and x["id"] not in only:
            continue
        r = review.get(x["id"]) if isinstance(review, dict) else None
        verdict = r.get("verdict") if isinstance(r, dict) else "keep"
        name = x["def"]["name"]
        if x.get("touched") or verdict not in ("drop", "merge"):
            out.append({"id": x["id"], "name": name, "action": "keep"})
            continue
        if verdict == "merge":
            into = r.get("into")
            if into == x["id"] or kinds_of.get(into) != x["kind"]:
                out.append({"id": x["id"], "name": name, "action": "keep"})
                continue
            state.setdefault("aliases", {}).setdefault(into, []).append(name)
            _remove(scen, state, x)
            out.append({"id": x["id"], "name": name, "action": "merge", "into": into})
        else:
            _remove(scen, state, x)
            out.append({"id": x["id"], "name": name, "action": "drop"})
    for x in state.get("created", []):
        if only is None or x["id"] in only:
            x["reviewed"] = True
    sync(scen, state)
    return out


def remove(scen: Scenario, state: dict, eid: str) -> list[str]:
    """玩家移除一項生成物（不管有沒有互動過）。依賴它的 AI 任務（發布者、階段對象是它）一起移除。
    回傳移除了的名稱；不是生成物時丟出 CreateError。"""
    x = find(state, eid)
    if x is None:
        raise CreateError(f"「{eid}」不是 AI 新增的事物")
    names = [x["def"]["name"]]
    _remove(scen, state, x)
    for q in [y for y in state["created"] if y["kind"] == "quest" and _mentions(y["def"], eid)]:
        names.append(q["def"]["name"])
        _remove(scen, state, q)
    for into in list(state.get("aliases", {})):
        if into == eid:
            del state["aliases"][into]
    sync(scen, state)
    return names


def _mentions(obj, eid: str) -> bool:
    if isinstance(obj, dict):
        return any(_mentions(v, eid) for v in obj.values())
    if isinstance(obj, list):
        return any(_mentions(v, eid) for v in obj)
    return obj == eid


def _remove(scen: Scenario, state: dict, x: dict) -> None:
    eid = x["id"]
    state["created"] = [y for y in state["created"] if y["id"] != eid]
    if x["kind"] == "character":
        state["npcs"].pop(eid, None)
        rel = state.get("rel", {})
        rel.pop(eid, None)
        for row in rel.values():
            row.pop(eid, None)
        for key in ("party", "focus"):
            state[key] = [c for c in state.get(key, []) if c != eid]
        for key in ("summons", "send_offs"):
            state[key] = [q for q in state.get(key, []) if q.get("npc") != eid]
    elif x["kind"] == "item":
        for h in state["npcs"].values():
            h.get("inv", {}).pop(eid, None)
        for pile in state.get("drops", {}).values():
            pile.pop(eid, None)
        state["inv"].pop(eid, None)
    elif x["kind"] == "location":
        parent = x["link"]["from"]
        for y in state["created"]:   # 放在那裡的生成物改到出口連著的地點
            if y.get("place") == eid:
                y["place"] = parent
            if y["kind"] == "character" and y["def"].get("schedule", {}).get("default") == eid:
                y["def"]["schedule"]["default"] = parent
            if y["kind"] == "location":   # 接在它上面的 AI 地點改接到它連著的地點（0.11.2 隨機測試找到：以前讀檔才修正）
                if y.get("link", {}).get("from") == eid:
                    y["link"]["from"] = parent
                exits, seen = [], set()
                for e in y["def"].get("exits") or []:
                    if isinstance(e, dict) and e.get("to") == eid:
                        e = {**e, "to": parent}
                    key = e.get("to") if isinstance(e, dict) else None
                    if key not in seen:
                        seen.add(key)
                        exits.append(e)
                y["def"]["exits"] = exits
        if state.get("location") == eid:   # 主角正在那裡：回到出口連著的地點
            state["location"] = x["link"]["from"]
        state["visited"] = [v for v in state.get("visited", []) if v != eid]
        if state["location"] not in state["visited"]:
            state["visited"].append(state["location"])
        if state["player"].get("home") == eid:
            state["player"]["home"] = x["link"]["from"]
        for h in state["npcs"].values():
            if h.get("location") == eid:
                h["location"] = "away"
            if (h.get("override") or {}).get("location") == eid:
                h.pop("override")
    elif x["kind"] == "quest":
        state.get("quests", {}).pop(eid, None)


# === 給畫面與說書人 ===

def visible(state: dict) -> list[dict]:
    return [{"id": x["id"], "kind": x["kind"], "kind_label": KIND_LABEL[x["kind"]], "name": x["def"]["name"],
             "touched": x.get("touched", False), "reviewed": x.get("reviewed", False),
             "player": x.get("origin") == "player"} for x in state.get("created", [])]


def menu(scen: Scenario, state: dict) -> dict:
    """給生成器（0.10.0）的選單：目前能新增哪些類別、物品原型、獎勵、陣營、在場人物。"""
    return {"kinds": [k for k in KINDS if can_create(scen, state, k)],
            "archetypes": [a["name"] for a in archetypes(scen)],
            "factions": list(scen.factions), "present": present_npcs(state)}


# === 另存為新世界 ===

def save_as_world(data_dir: Path, scen: Scenario, state: dict, name: str) -> str:
    """原世界＋保留下來的生成物另存成新世界（原世界不動）。生成物去掉 ai_ 前綴（撞名時加 _2…），
    人物加進目前劇本的 cast（有寫 cast 時），地點的出口與還沒拿走的物品寫進相連地點的檔案。回傳新世界 ID。"""
    import ws_workshop as ws
    name = str(name or "").strip()
    if not name:
        raise CreateError("請輸入新世界的名稱")
    wid = ws._free_id(data_dir, make_id(name) or "world")   # 名稱只有符號時沒有可以當 ID 的字
    dst = ws.worlds_dir(data_dir) / wid
    dst.mkdir(parents=True)
    try:
        _fill_world(data_dir, scen, state, name, dst)
    except BaseException:   # 寫到一半失敗：不留下只複製了一半、會出現在世界清單裡的世界
        shutil.rmtree(dst, ignore_errors=True)
        raise
    return wid


def _fill_world(data_dir: Path, scen: Scenario, state: dict, name: str, dst: Path) -> None:
    import ws_workshop as ws
    src = scen.root
    for p in ws._world_files(src):
        (dst / p.name).write_bytes(p.read_bytes())
    world = json.loads((dst / "world.json").read_text(encoding="utf-8"))
    world["name"] = ws._free_name(data_dir, name)
    ws.write_json(dst / "world.json", world)

    made = state.get("created", [])
    taken = set(state.get("taken", []))
    used = {p.name for p in dst.iterdir()}
    base_ids = _all_ids(scen) - {x["id"] for x in made}
    rename: dict[str, str] = {}
    for x in made:
        new = x["id"][len(PREFIX):] if x["id"].startswith(PREFIX) else x["id"]
        cand, i = new, 1
        while cand in base_ids or cand in rename.values() or f"chr_{cand}.json" in used or f"loc_{cand}.json" in used:
            i += 1
            cand = f"{new}_{i}"
        rename[x["id"]] = cand
    for x in made:   # 物品的環境物 id 跟著改
        if x.get("object"):
            rename[x["object"]["id"]] = rename[x["id"]] + "_物"

    def fix(obj):
        text = json.dumps(obj, ensure_ascii=False)
        for old in sorted(rename, key=len, reverse=True):
            text = re.sub(rf"(?<!\w){re.escape(old)}(?!\w)", rename[old], text)
        return json.loads(text)

    sub = scen.id.partition(".")[2]

    def loc_file(lid: str) -> Path:
        """出口與環境物寫進哪個檔：劇本專屬地點檔有寫 exits／objects 時寫那裡，否則寫世界的地點檔。"""
        local = dst / file_name("location", sub, lid)
        return local if local.exists() else dst / file_name("location", None, lid)

    def append(path: Path, key: str, value) -> None:
        obj = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        obj.setdefault(key, []).append(value)
        ws.write_json(path, obj)

    def append_list(path: Path, value) -> None:
        lst = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
        lst.append(value)
        ws.write_json(path, lst)

    new_chars = []
    for x in made:
        d = fix(copy.deepcopy(x["def"]))
        nid = rename[x["id"]]
        if x["kind"] == "character":
            ws.write_json(dst / file_name("character", None, nid), d)
            new_chars.append(nid)
        elif x["kind"] == "location":
            ws.write_json(dst / file_name("location", None, nid), d)
            link = fix(x["link"])
            if link["from"] not in rename.values():   # 接在原世界的地點上：出口寫進那個地點的檔案
                append(loc_file(link["from"]), "exits", {"to": nid, **{k: link[k] for k in ("time", "ticks") if k in link}})
            else:
                append(dst / file_name("location", None, link["from"]), "exits",
                       {"to": nid, **{k: link[k] for k in ("time", "ticks") if k in link}})
        elif x["kind"] == "item":
            d["id"] = nid
            append_list(dst / "items.json", d)
            if x.get("object") and x["object"]["id"] not in taken:
                place = rename.get(x["place"], x["place"])
                append(dst / file_name("location", None, place) if place in rename.values() else loc_file(place),
                       "objects", fix(copy.deepcopy(x["object"])))
        elif x["kind"] == "quest":
            d["id"] = nid
            append_list(dst / "quests.json", d)
    scn_path = dst / file_name("scenario", sub)
    sc = json.loads(scn_path.read_text(encoding="utf-8"))
    if isinstance(sc.get("cast"), list) and new_chars:
        sc["cast"] += new_chars
        ws.write_json(scn_path, sc)
    assert all(classify_file(p.name) or p.name == "workshop_layout.json" for p in dst.iterdir())
