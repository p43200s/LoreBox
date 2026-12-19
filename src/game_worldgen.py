"""AI 生成人物卡與一句話生成世界（0.14.0，從 Myriad 搬來的兩個功能）。

和 game_generate 一樣：AI 只填 JSON Schema 限定的欄位，回應由 clean_fields 過濾；結果只是草稿，
由工坊預覽後才建檔（ws_templates.create_from_files、ws_workshop.create）。

- 人物卡：名字、性別、年齡、簡介、描述欄位、動機、陣營，以及能力值、技能。數值的範圍取自同一個世界已有人物的
  數值（再夾在世界設定的上下限內），AI 填的數字照範圍夾值，不會做出比全世界都強的新人物。
- 世界：第一次呼叫挑最接近的範本（規則、曆法、人物卡欄位沿用範本）並寫世界名稱、世界觀、文風、開場白與一組地點；
  第二次呼叫照範本的人物卡欄位寫 3～5 位人物。範本的人物、地點、劇本、行動、物品、事件都不沿用（它們屬於範本的故事），
  新世界只有一個劇本「序章」，從第一個地點開始。
"""
from __future__ import annotations

import copy
import random

import game_create as create
from game_generate import LONG, NAME, SHORT, TEXT, GenerateError, clean_fields
from game_scenario import _parse_sheet, make_id

CARD_STATS = ("attrs", "skills")   # AI 填的數值（狀態一律用世界的初始值）
CAST_MIN, CAST_MAX = 3, 5
LOC_MIN, LOC_MAX = 3, 6
# 從範本沿用的 world.json 欄位（規則與曆法）；其他（陣營、排序、說書人設定以外的故事內容）不沿用
WORLD_KEEP = ("dice", "sheet", "calendar", "fields", "modes", "combat", "ai", "narration")


def _need_json(llm) -> None:
    import eng_narrative as nar
    if not nar.can_json(llm):
        raise GenerateError("目前的敘事來源不能使用 AI 生成（需要本機模型或連線 API）")


# === 人物卡 ===

def stat_ranges(sheet: dict, cards) -> dict[str, dict[str, tuple[int, int]]]:
    """{分組: {數值 id: (下限, 上限)}}：已有人物的最小～最大值（含初始值），夾在世界設定的 min～max 內；
    沒有人物寫這個數值時用世界設定的整個範圍。"""
    out: dict = {}
    for g in CARD_STATS:
        out[g] = {}
        for sid, sd in (sheet.get(g) or {}).items():
            lo, hi = sd.get("min"), sd.get("max")
            if not (isinstance(lo, int) and isinstance(hi, int)) or lo >= hi:
                continue
            init = sd.get("init", lo) if isinstance(sd.get("init"), int) else lo
            vals = [c.get(g, {}).get(sid) for c in cards if isinstance(c, dict) and isinstance(c.get(g), dict)]
            vals = [v for v in vals if isinstance(v, int) and not isinstance(v, bool)]
            if vals:
                a, b = min(vals + [init]), max(vals + [init])
                out[g][sid] = (max(lo, a), min(hi, b if b > a else a + 1))
            else:
                out[g][sid] = (lo, hi)
    return out


def card_schema(sheet: dict, ranges: dict, factions: list[str]) -> dict:
    desc = [f for f in sheet.get("desc") or [] if f.get("ai", True)]
    props = {
        "name": NAME, "gender": {"type": "string", "maxLength": 10},
        "age": {"type": "integer", "minimum": 1, "maximum": 999}, "brief": SHORT,
        "desc": {"type": "object", "properties": {f["id"]: TEXT for f in desc}, "required": [f["id"] for f in desc]},
        "agenda": {"type": "object", "properties": {"want": SHORT, "hide": SHORT, "next": SHORT},
                   "required": ["want", "hide", "next"]},
    }
    if factions:
        props["faction"] = {"type": "string", "enum": ["", *factions]}
    for g in CARD_STATS:
        if ranges.get(g):
            props[g] = {"type": "object", "required": list(ranges[g]),
                        "properties": {sid: {"type": "integer", "minimum": lo, "maximum": hi}
                                       for sid, (lo, hi) in ranges[g].items()}}
    return {"type": "object", "properties": props, "required": list(props)}


def _card_guide(sheet: dict, ranges: dict) -> str:
    desc = [f for f in sheet.get("desc") or [] if f.get("ai", True)]
    lines = ["name 名字；gender 性別；age 年齡；brief 一句話簡介（30 字內）",
             "desc 描述欄位：" + "、".join(f["name"] if f["name"] == f["id"] else f"{f['id']}（{f['name']}）" for f in desc),
             "agenda 動機：want 想要什麼、hide 隱瞞什麼、next 接下來會主動做什麼（各 30 字內）"]
    for g, label in (("attrs", "能力值"), ("skills", "技能")):
        if ranges.get(g):
            names = "、".join(f"{sid}（{sheet[g][sid].get('name', sid)}，{lo}～{hi}）" for sid, (lo, hi) in ranges[g].items())
            lines.append(f"{g} {label}：{names}；數字要符合人物的身分（一般人在中間偏低，專長的項目才高）")
    return "；".join(lines)


def card_fields(clean: dict, factions: list[str]) -> dict:
    """清理後的回應 → 人物檔內容（不含 id）。"""
    out = {k: clean[k] for k in ("name", "gender", "age", "brief") if clean.get(k) not in (None, "")}
    if clean.get("desc"):
        out["desc"] = {k: v for k, v in clean["desc"].items() if v}
    ag = {k: v for k, v in (clean.get("agenda") or {}).items() if v}
    if ag:
        out["agenda"] = ag
    if clean.get("faction") and clean["faction"] in factions:
        out["factions"] = [clean["faction"]]
    for g in CARD_STATS:
        if clean.get(g):
            out[g] = dict(clean[g])
    return out


# 名字開頭的提示（0.14.1）：小模型每次都想出同一個名字，由程式隨機指定第一個字，中式與音譯的名字都用得上
NAME_STARTS = "林陳白葉秦蘇沈顧江洛艾莉賽維卡諾瑞伊奧塔米羅菲雷歐克莫柯安黎溫夏秋程方唐許韓鍾霍梅嵐凱薇希蕾妮露芙斯亞桐楚岳寧"


def name_hint(rng: random.Random, avoid: set[str]) -> str:
    """隨機挑一個沒被已有名字用作開頭的字。"""
    used = {n[0] for n in avoid if n}
    pool = [c for c in NAME_STARTS if c not in used] or list(NAME_STARTS)
    return rng.choice(pool)


def build_card_request(setting: str, sheet: dict, ranges: dict, factions: list[str], names: list[str],
                       idea: str, context: str = "", start: str = "") -> tuple[list[dict], dict]:
    schema = card_schema(sheet, ranges, factions)
    system = ("你是互動小說的創作助手，替創作者寫一張完整的人物卡，只輸出 JSON。\n\n"
              f"【世界觀】\n{setting[:1500]}\n\n"
              f"【欄位】{_card_guide(sheet, ranges)}"
              + (f"；faction 從清單挑最適合的陣營（不屬於任何陣營填空字串）" if factions else "") + "。\n"
              "【要求】使用繁體中文（台灣用語）；內容符合世界觀；人物要有自己的立場與秘密；不要和【已經有的名稱】重複。")
    user = (f"【創作者的想法】{idea or '（自由發揮）'}\n" + (f"【參考】{context[:1500]}\n" if context else "")
            + f"【已經有的名稱】{'、'.join(names[:80]) or '（無）'}"
            + (f"\n【名字】以「{start}」開頭（創作者的想法已經指定名字時照想法；這個字不合世界觀時換一個發音相近的字）" if start else ""))
    return [{"role": "system", "content": system}, {"role": "user", "content": user}], schema


def generate_card(llm, scen, idea: str = "", sampling: dict | None = None, avoid: list[str] | None = None,
                  rng: random.Random | None = None) -> dict:
    """工坊的「AI 生成人物」：{"fields": 人物檔內容, "notes"}。avoid 是這次已經生成過（還沒新增）的名字。
    名字重複時再請 AI 給幾個候選，換成第一個沒用過的（0.14.1）。"""
    _need_json(llm)
    ranges = stat_ranges(scen.sheet, list(scen.characters.values()))
    factions = list(scen.factions)
    have = create._all_names(scen)
    taken = have | {str(x) for x in avoid or [] if x}
    rng = rng or random.Random()
    msgs, schema = build_card_request(scen.meta.get("setting", ""), scen.sheet, ranges, factions,
                                      sorted(taken), idea, start=name_hint(rng, taken))
    sampling = {"max_tokens": 1500, **(sampling or {})}
    sampling["temperature"] = max(float(sampling.get("temperature", 1.0)), 1.0)
    raw = llm.complete_json(msgs, schema, sampling)
    clean, notes = clean_fields(schema, raw)
    fields = card_fields(clean, factions)
    if not fields.get("name"):
        raise GenerateError("AI 的回應沒有人物名字：" + "；".join(notes))
    if fields["name"] in taken:
        from game_generate import random_names
        try:
            alt = [n for n in random_names(llm, scen, "人物", 5, f"{fields['name']}：{fields.get('brief', '')}")["names"]
                   if n not in taken]
        except GenerateError:
            alt = []
        if alt:
            notes.append(f"「{fields['name']}」已經用過，改成「{alt[0]}」")
            fields["name"] = alt[0]
        else:
            notes.append(f"「{fields['name']}」已經用過，新增前請改名")
    return {"fields": fields, "notes": notes}


# === 一句話生成世界 ===

def world_schema(templates: list[dict]) -> dict:
    loc = {"type": "object", "properties": {"name": NAME, "desc": TEXT, "indoor": {"type": "boolean"},
                                            "exits": {"type": "array", "items": NAME, "maxItems": 4}},
           "required": ["name", "desc", "indoor", "exits"]}
    props = {
        "template": {"type": "string", "enum": [t["id"] for t in templates]},
        "name": NAME, "description": SHORT, "setting": LONG,
        "style": {"type": "string", "maxLength": 200}, "opening": LONG,
        "locations": {"type": "array", "items": loc, "minItems": LOC_MIN, "maxItems": LOC_MAX},
    }
    return {"type": "object", "properties": props, "required": list(props)}


def build_world_request(templates: list[dict], idea: str) -> tuple[list[dict], dict]:
    schema = world_schema(templates)
    tl = "\n".join(f"- {t['id']}：{t['description'] or t['name']}" for t in templates)
    system = ("你是互動小說的世界設計師，依創作者的一句話設計一個新世界，只輸出 JSON。\n\n"
              f"【範本】（規則、曆法與人物卡欄位會沿用你挑的範本）\n{tl}\n\n"
              "【欄位】template 挑類型最接近的範本（都不像就挑空白世界）；name 世界名稱（10 字內）；"
              "description 一句話介紹（30 字內）；setting 世界觀：時代、地理、勢力、社會風俗與主要衝突（300～600 字）；"
              "style 說書人的口氣與文風（50 字內）；opening 序章的開場白：主角此刻的處境、地點與即將發生的事，"
              f"停在主角可以行動的時刻（200～400 字，第一個地點就是開場的地方）；locations {LOC_MIN}～{LOC_MAX} 個彼此相連的地點："
              "name、desc（60～120 字）、indoor，exits 列出可以直接走到的其他地點名稱。\n"
              "【要求】使用繁體中文（台灣用語）；不要寫任何數值或遊戲系統用語；不要照抄範本的故事。")
    return [{"role": "system", "content": system}, {"role": "user", "content": f"【創作者的一句話】{idea}"}], schema


def template_sheet(tpl: dict) -> tuple[dict, list[dict]]:
    """範本的 (sheet {分組: {id: 定義}}, 人物卡清單)。"""
    files = tpl["files"]
    sheet = _parse_sheet(copy.deepcopy(files["world.json"].get("sheet") or {}), [])
    cards = [v for k, v in files.items() if k.startswith("chr_") and isinstance(v, dict)]
    return sheet, cards


def build_cast_request(tpl: dict, draft: dict, idea: str) -> tuple[list[dict], dict]:
    sheet, cards = template_sheet(tpl)
    ranges = stat_ranges(sheet, cards)
    one = card_schema(sheet, ranges, [])
    schema = {"type": "object", "properties": {"characters": {"type": "array", "items": one,
                                                               "minItems": CAST_MIN, "maxItems": CAST_MAX}},
              "required": ["characters"]}
    places = "、".join(x["name"] for x in draft.get("locations", []))
    system = ("你是互動小說的創作助手，替新世界寫登場人物的人物卡，只輸出 JSON。\n\n"
              f"【世界觀】\n{draft.get('setting', '')[:1500]}\n\n"
              f"【地點】{places}\n【開場白】{draft.get('opening', '')[:600]}\n\n"
              f"【要寫的內容】characters：{CAST_MIN}～{CAST_MAX} 位人物，第一位是玩家扮演的主角，其他是開場附近會遇到的人；"
              f"每位的欄位：{_card_guide(sheet, ranges)}。\n"
              "【要求】使用繁體中文（台灣用語）；人物之間要有關係與衝突；名字不要重複。")
    return [{"role": "system", "content": system}, {"role": "user", "content": f"【創作者的一句話】{idea}"}], schema


def generate_world(llm, idea: str, templates: list[dict], load_template, sampling: dict | None = None) -> dict:
    """一句話 → 世界草稿 {template, template_name, name, description, setting, style, opening, locations, characters, notes}。
    load_template(id) 回傳範本資料（ws_templates.load）。兩次 JSON 呼叫。"""
    _need_json(llm)
    idea = str(idea or "").strip()
    if not idea:
        raise GenerateError("請寫一句話描述想要的世界")
    s = {"temperature": 0.8, "max_tokens": 2500, **(sampling or {})}
    msgs, schema = build_world_request(templates, idea)
    draft, notes = clean_fields(schema, llm.complete_json(msgs, schema, s))
    if not draft.get("name") or not draft.get("locations"):
        raise GenerateError("AI 的回應沒有世界名稱或地點：" + "；".join(notes))
    tid = draft.get("template") or templates[-1]["id"]
    tpl = load_template(tid)
    msgs, schema = build_cast_request(tpl, draft, idea)
    cast, n2 = clean_fields(schema, llm.complete_json(msgs, schema, s))
    chars = [card_fields(c, []) for c in cast.get("characters", []) if isinstance(c, dict)]
    chars = [c for c in chars if c.get("name")]
    if not chars:
        raise GenerateError("AI 的回應沒有人物：" + "；".join(n2))
    return {"template": tid, "template_name": str(tpl.get("name") or tid), **draft, "characters": chars,
            "notes": notes + n2}


def world_files(tpl: dict, draft: dict) -> dict:
    """草稿（可能經過工坊修改、勾選）→ 新世界的檔案 {檔名: 內容}。地點與人物的 ID 從名稱產生，撞名的略過。"""
    base = tpl["files"]["world.json"]
    world = {k: copy.deepcopy(base[k]) for k in WORLD_KEEP if k in base}
    world = {"name": str(draft.get("name") or "新世界").strip(), "description": str(draft.get("description") or ""),
             "setting": str(draft.get("setting") or ""), **world}
    if draft.get("style"):
        world["narration"] = {**(world.get("narration") or {}), "style": str(draft["style"])}
    files: dict = {"world.json": world}
    if "moves.json" in tpl["files"] and world.get("combat"):   # 戰鬥沿用範本時，招式表也帶著（人物不一定會用）
        files["moves.json"] = copy.deepcopy(tpl["files"]["moves.json"])
    locs, by_name = [], {}
    for x in draft.get("locations") or []:
        name = str((x or {}).get("name") or "").strip()
        lid = make_id(name)
        if not lid or lid in by_name.values():
            continue
        by_name[name] = lid
        locs.append((lid, name, x))
    if not locs:
        raise GenerateError("至少要有一個地點")
    for lid, name, x in locs:
        exits = [by_name[t] for t in (x.get("exits") or []) if t in by_name and by_name[t] != lid]
        for other, oname, ox in locs:   # 出口補成雙向
            if other != lid and name in (ox.get("exits") or []) and other not in exits:
                exits.append(other)
        loc = {"name": name, "desc": str(x.get("desc") or "")}
        if isinstance(x.get("indoor"), bool):
            loc["indoor"] = x["indoor"]
        if exits:
            loc["exits"] = [{"to": t} for t in dict.fromkeys(exits)]
        files[f"loc_{lid}.json"] = loc
    cids = []
    for c in draft.get("characters") or []:
        cid = make_id(str(c.get("name") or ""))
        if not cid or cid in cids:
            continue
        cids.append(cid)
        card = {k: v for k, v in c.items() if k in ("name", "gender", "age", "brief", "desc", "agenda", "attrs", "skills")}
        if len(cids) > 1:   # 第一位以外的人物：第一個在開場的地點，其他依序分散到各地點
            card["schedule"] = {"default": locs[(len(cids) - 2) % len(locs)][0]}
        files[f"chr_{cid}.json"] = card
    if not cids:
        raise GenerateError("至少要有一位人物")
    files["scn_序章.json"] = {
        "name": "序章", "description": str(draft.get("description") or ""),
        "opening": str(draft.get("opening") or "（開場白）"),
        "start": {"location": locs[0][0], "day": 1, "slot": 0},
        "playable": [{"id": cids[0]}],
    }
    return files
