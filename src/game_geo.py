"""地點：出口（連接圖、移動耗時、開放條件）與環境物。

地點檔 loc_<id>.json（id 就是檔名，name 必填）：
{
    "name": "橡木酒館", "desc": "……",
    "area": "邊境荒野",        選填：所屬區域（顯示與分組用）
    "indoor": false,           選填：室內／室外，給說書人參考（室內只能從窗外、雨聲感知天氣）
    "slot_desc": {"深夜": "……"},   選填：依時段切換的描述（沒寫的時段用 desc）
    "open": "not time.rest",   選填（0.14.1）：開放條件（運算式）。不成立時人物的行程與 AI 行程不會把人排到這裡，
                               玩家能不能進來仍由出口的 when 決定
    "weather": "灼熱",         選填：固定天氣（火山、地底、結界）；主角在這裡時一律是這個天氣，
                               名稱必須在 calendar 的天氣權重裡出現過（只在這裡出現的天氣可在權重裡寫 0）
    "fields": {...},           選填：world.json 的 fields.location 定義的自訂欄位
    "exits": [
        {"to": "迷霧森林", "ticks": 2, "desc": "穿過鎮北的木柵欄", "when": "time.slot_name != '深夜'"},
        {"to": "密室", "oneway": true}
    ],
    "objects": [                選填：環境物（玩家可以檢視、撿起、互動的東西）
        {"name": "補給箱", "desc": "……", "item": "治療藥水", "when": "not flags.補給箱已空"}
    ]
}

出口：
- 預設雙向：A 寫了往 B 的出口，B 自動有往 A 的出口，耗時與描述相同，但**不繼承 when**
  （夜間關門時，人在裡面仍出得來）；B 自己寫了往 A 的出口時以 B 寫的為準。
- time（時段數）、ticks（刻度數）是移動的耗時，都沒寫時用「前往」行動的耗時。
- 劇本所有地點都沒寫 exits 時，視為全部互通（不必畫地圖）。

環境物：
- name 必填、id 選填（從名稱產生）；環境物的 id 在整個劇本中不能重複。
- when：出現條件（運算式）。「門打開了」用旗標＋兩個 when 互斥的環境物表示，不另外記狀態。
- item：撿起後變成哪個物品；撿走後記在 state["taken"]，不再出現。沒有 item 的環境物不能撿起。
"""
from game_expr import ExprError, evaluate
from game_scenario import (EXIT_KEYS, LOCATION_KEYS, NOTE, OBJECT_KEYS, Scenario, check_duration, check_keys, _check_expr,
                           _Guard)


def has_map(scen: Scenario) -> bool:
    return any(loc.get("exits") for loc in scen.locations.values())


def edges(scen: Scenario) -> dict[str, dict[str, dict]]:
    """完整的出口表 {from: {to: exit}}（含自動補上的反向出口），結果快取在 scen 上。"""
    cached = getattr(scen, "_edges", None)
    if cached is not None:
        return cached
    table: dict[str, dict[str, dict]] = {lid: {} for lid in scen.locations}
    for lid, loc in scen.locations.items():
        for ex in loc.get("exits") or []:
            table[lid][ex["to"]] = ex
    for lid, loc in scen.locations.items():
        for ex in loc.get("exits") or []:
            back = table.get(ex["to"])
            if back is not None and not ex.get("oneway") and lid not in back:
                # 描述是單向的（「推開酒館大門」反過來走就不對），自動補上的反向出口只沿用耗時
                back[lid] = {"to": lid, **{k: ex[k] for k in ("time", "ticks") if k in ex}, "auto": True}
    scen._edges = table
    return table


def _passes(cond, ctx: dict) -> bool:
    if cond is None:
        return True
    try:
        return bool(evaluate(cond, ctx))
    except ExprError:
        return False


def open_exits(scen: Scenario, state: dict, ctx: dict) -> list[str]:
    """目前地點可以前往的地點 id（when 條件成立的出口）。沒有地圖時回傳其他所有地點。"""
    here = state["location"]
    if not has_map(scen):
        return [lid for lid in scen.locations if lid != here]
    return [to for to, ex in edges(scen)[here].items() if _passes(ex.get("when"), ctx)]


def _hop_cost(scen: Scenario, ex: dict) -> int:
    """路線計算用的一段路耗時（刻度）：出口寫的耗時；沒寫或是運算式時用「前往」的耗時，再沒有就算一個時段。"""
    go = next((a for a in scen.actions if a.get("builtin") == "go"), {})
    for src in (ex, go):
        t, k = src.get("time", 0), src.get("ticks", 0)
        if ("time" in src or "ticks" in src) and isinstance(t, (int, float)) and isinstance(k, (int, float)):
            return max(1, scen.calendar.duration(t or 0, k or 0, 1))
    return max(1, scen.calendar.duration(1, 0, 1))


def route(scen: Scenario, state: dict, ctx: dict, src: str, dst: str) -> list[str] | None:
    """從 src 到 dst 耗時最短的路線（含兩端的地點清單）；出口的 when 用目前的情境判斷（實際走時每一站再檢查）。
    沒有地圖時直接到達；到不了是 None。"""
    if src == dst:
        return [src]
    if not has_map(scen):
        return [src, dst] if dst in scen.locations else None
    import heapq
    table = edges(scen)
    best, prev, heap = {src: 0}, {src: None}, [(0, src)]
    while heap:
        cost, cur = heapq.heappop(heap)
        if cur == dst:
            break
        if cost > best.get(cur, cost):
            continue
        for nxt, ex in table.get(cur, {}).items():
            if not _passes(ex.get("when"), ctx):
                continue
            c = cost + _hop_cost(scen, ex)
            if c < best.get(nxt, c + 1):
                best[nxt], prev[nxt] = c, cur
                heapq.heappush(heap, (c, nxt))
    if dst not in prev:
        return None
    path = [dst]
    while prev[path[-1]] is not None:
        path.append(prev[path[-1]])
    return path[::-1]


def reachable(scen: Scenario, state: dict, ctx: dict) -> list[tuple[str, list[str], int]]:
    """從目前地點到得了、但不相鄰的地點：[(地點, 路線, 大約耗時刻度)]，依耗時排序（自動尋路的選單用）。"""
    if not has_map(scen):
        return []
    here, near = state["location"], set(open_exits(scen, state, ctx))
    out = []
    for lid in scen.locations:
        if lid == here or lid in near:
            continue
        path = route(scen, state, ctx, here, lid)
        if path:
            cost = sum(_hop_cost(scen, exit_info(scen, a, b)) for a, b in zip(path, path[1:]))
            out.append((lid, path, cost))
    return sorted(out, key=lambda x: (x[2], len(x[1])))


def cost_text(scen: Scenario, ticks: int) -> str:
    """路線圖上的耗時文字：「1刻」「2時段」「1時段2刻」。"""
    cal = scen.calendar
    if not cal.ticks:
        return f"{max(1, ticks)}時段"
    slots, rest = divmod(ticks, cal.per_slot)
    return (f"{slots}時段" if slots else "") + (f"{rest}{cal.tick_unit}" if rest else "") or f"1{cal.tick_unit}"


def map_view(scen: Scenario, state: dict, ctx: dict, layout: dict | None = None) -> dict:
    """遊戲的路線圖（0.13.0）：只有去過的地點，加上和它們相鄰的地點（標「未到過」）。
    {"here", "nodes": [{id, name, visited, here, i}], "edges": [{a, b, oneway, label, open}],
     "graph": {"n", "edges": [[i, j]], "pos": {i: [x, y]}}}
    graph 是排版用的全部地點（只有編號、沒有名稱，不會劇透）：和工坊的連接圖用同一套自動排版（web_layout.js），
    位置優先用工坊 workshop_layout.json 的 locations（layout 參數）。沒有地圖（地點全部互通）時 nodes 只有去過的地點。"""
    here = state["location"]
    visited = [lid for lid in state.get("visited", []) if lid in scen.locations]
    if here not in visited:
        visited.append(here)
    ids = list(scen.locations)
    index = {lid: i for i, lid in enumerate(ids)}
    table = edges(scen) if has_map(scen) else {}
    shown = list(visited)
    for v in visited:
        for to in table.get(v, {}):
            if to not in shown:
                shown.append(to)
    seen_vis = set(visited)
    out_edges, done = [], set()
    for a in shown:
        for b, ex in table.get(a, {}).items():
            if b not in shown or not (a in seen_vis or b in seen_vis) or (b, a) in done:
                continue
            back = table.get(b, {}).get(a)
            if a not in seen_vis and back is None:
                continue   # 沒去過的地點往外的單向路：玩家還不知道
            done.add((a, b))
            oneway = back is None
            out_edges.append({"a": a, "b": b, "oneway": oneway, "label": cost_text(scen, _hop_cost(scen, ex)),
                              "open": _passes(ex.get("when"), ctx) if a in seen_vis else True,
                              "back_open": (_passes(back.get("when"), ctx) if back is not None else False)})
    graph_edges = sorted({tuple(sorted((index[a], index[b]))) for a, t in table.items() for b in t})
    pos = {}
    for lid, p in ((layout or {}).get("locations") or {}).items():
        if lid in index and isinstance(p, list) and len(p) == 2 and all(isinstance(x, (int, float)) for x in p):
            pos[index[lid]] = p
    return {"here": here,
            "nodes": [{"id": lid, "name": place_label(scen, lid), "visited": lid in seen_vis, "here": lid == here,
                       "i": index[lid]} for lid in shown],
            "edges": out_edges,
            "graph": {"n": len(ids), "edges": [list(e) for e in graph_edges], "pos": pos}}


def exit_info(scen: Scenario, src: str, dst: str) -> dict:
    if not has_map(scen):
        return {}
    return edges(scen).get(src, {}).get(dst, {})


def visible_objects(scen: Scenario, state: dict, ctx: dict) -> list[str]:
    """目前地點看得到的環境物 id：when 成立、還沒被撿走。"""
    taken = set(state.get("taken", []))
    return [o["id"] for o in scen.locations[state["location"]].get("objects") or []
            if o.get("id") and o["id"] not in taken and _passes(o.get("when"), ctx)]


def place_label(scen: Scenario, lid: str) -> str:
    """「沈記茶肆（室內）」：給說書人看的地點名稱。"""
    loc = scen.locations[lid]
    io = {True: "室內", False: "室外"}.get(loc.get("indoor"))
    return loc["name"] + (f"（{io}）" if io else "")


def validate(scen: Scenario, errors: list[str]) -> None:
    field_ids = {f["id"] for f in scen.field_defs("location")}
    item_ids = {it["id"] for it in scen.items}
    object_home: dict[str, str] = {}
    for lid, loc in scen.locations.items():
        with _Guard(errors, f"地點「{lid}」", ("location", lid), scen):
            _validate_location(scen, lid, loc, field_ids, item_ids, object_home, errors)
    if has_map(scen) and not errors:
        for lid, out in edges(scen).items():
            if not out:
                with _Guard(errors, f"地點「{lid}」", NOTE, scen):
                    errors.append(f"地點「{lid}」沒有任何出口（劇本有地圖時，每個地點都要能離開）")


def _validate_location(scen: Scenario, lid: str, loc: dict, field_ids, item_ids, object_home: dict,
                       errors: list[str]) -> None:
    """一個地點：自己的欄位錯誤屬於地點，環境物、出口的錯誤各自屬於那個環境物、出口（遊玩時只停用那一個）。"""
    where = f"地點「{lid}」"
    check_keys(loc, LOCATION_KEYS, where, errors)
    if not loc.get("name"):
        errors.append(f"{where}：缺少 name（必填）")
    al = loc.get("aliases")
    if al is not None and not (isinstance(al, list) and all(isinstance(x, str) and x.strip() for x in al)):
        errors.append(f"{where}：aliases（別名）必須是文字清單，例如 [\"酒館\", \"旅店\"]")
    if "indoor" in loc and not isinstance(loc["indoor"], bool):
        errors.append(f"{where}：indoor 必須是 true 或 false")
    if "area" in loc and not isinstance(loc["area"], str):
        errors.append(f"{where}：area 必須是文字")
    sd = loc.get("slot_desc")
    if sd is not None:
        if not isinstance(sd, dict):
            errors.append(f"{where} 的 slot_desc：必須是 {{時段: 描述}}，例如 {{\"深夜\": \"…\"}}（沒寫的時段用 desc）")
        else:
            for slot, text in sd.items():
                if slot not in scen.time_slots:
                    errors.append(f"{where} 的 slot_desc：「{slot}」不是時段（可用：{'、'.join(scen.time_slots)}）")
                elif not isinstance(text, str):
                    errors.append(f"{where} 的 slot_desc 的 {slot}：描述必須是文字")
    if "open" in loc:
        _check_expr(loc["open"], f"{where} 的 open", errors)
    if "weather" in loc:
        names = scen.calendar.weather_names()
        if not names:
            errors.append(f"{where} 的 weather：這個世界沒有天氣（先在 calendar 的 seasons、months 或 weather 寫天氣權重）")
        elif loc["weather"] not in names:
            errors.append(f"{where} 的 weather：「{loc['weather']}」不是天氣（只能用權重裡出現過的名稱："
                          f"{'、'.join(names)}；只在這裡出現的天氣，可在權重裡寫 0）")
    for k in loc.get("fields") or {}:
        if k not in field_ids:
            errors.append(f"{where}：欄位「{k}」未在 world.json 的 fields.location 中定義")
    for i, o in enumerate(loc.get("objects") or []):
        if not isinstance(o, dict) or not o.get("id"):
            continue   # 名稱、id 的錯誤已在載入時記錄
        ow = f"{where} 的 objects[{i}]（環境物「{o['name']}」）"
        with _Guard(errors, ow, ("object", lid, o["id"]), scen):
            check_keys(o, OBJECT_KEYS, ow, errors)
            if o["id"] in object_home:
                errors.append(f"{ow}：ID「{o['id']}」和地點「{object_home[o['id']]}」的環境物重複（環境物的 ID 在整個劇本中不能重複）")
            object_home[o["id"]] = lid
            if "item" in o and o["item"] not in item_ids:
                errors.append(f"{ow}：item「{o['item']}」不是物品")
            if "when" in o:
                _check_expr(o["when"], f"{ow} 的 when", errors)
    exits = loc.get("exits", [])
    if not isinstance(exits, list):
        errors.append(f"{where}：exits 必須是陣列")
        return
    for i, ex in enumerate(exits):
        with _Guard(errors, f"{where} 的 exits[{i}]", ("exit", lid, i), scen):
            to = ex.get("to") if isinstance(ex, dict) else None
            if to not in scen.locations or to == lid:
                errors.append(f"{where} 的 exits[{i}]：出口的 to「{to}」不是其他地點")
                continue
            ew = f"{where} 的 exits[{i}]（→ {to}）"
            check_keys(ex, EXIT_KEYS, ew, errors)
            check_duration(ex, ew, errors)
            if "when" in ex:
                _check_expr(ex["when"], f"{ew} 的 when", errors)
