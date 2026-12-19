"""生成器（核心目標 ③④）：AI 新增事物、自創主角人設、工坊輔助共用。

AI 只輸出受 JSON Schema 限制的「文字欄位」與「清單選項」，遊玩時的數值一律不經 AI（來自世界的範本或創作者）；
唯一的例外是工坊的「補齊空白」：數值由創作者預覽、勾選後才寫進世界。
回應格式不對時只取解析得出來的欄位，其餘記在 notes 提示（clean_fields）。

三種用法：
1. generate(llm, scen, kind, idea, ...)：依類別產生一筆草稿（工坊各分頁、開新局的「AI 人設」）。
   類別見 KINDS：character／persona（人物、主角人設）、item、location、quest、setting（世界觀）、
   opening（劇本開場白）、hint（事件的劇情方向）、keyword（關鍵字條目）、locations（從一句概念生成一組地點與出口）。
2. 回合後整理（build_aftermath_request）：說書人寫完後一次 JSON 呼叫，同時產生劇情建議（可關）與
   本回合新出現的具名人物、物品、地點、委託，交給 game_create.create_entity 建檔（不增加呼叫次數）。
3. 工坊的 AI 輔助（0.13.0）：fill_blanks（只填空白的欄位，數值夾在參考範圍內）、random_names（依世界風格給幾個名稱）、
   polish（風格不符、錯字、簡體字的逐條修正）。都只回傳草稿，由工坊預覽、勾選後才寫入。
"""
import game_create as create
import game_relations as relations
from game_prompts import action_lines, intent_id, other_action_id
from game_rules import available_actions
from game_scenario import Scenario
from game_state import present_npcs, time_text
from game_suggest import TONES, plot_context

NAME = {"type": "string", "maxLength": create.NAME_MAX}
SHORT = {"type": "string", "maxLength": 80}
TEXT = {"type": "string", "maxLength": create.TEXT_MAX}
LONG = {"type": "string", "maxLength": 1500}

KIND_LABEL = {"character": "人物", "persona": "主角人設", "item": "物品", "location": "地點", "quest": "任務",
              "setting": "世界觀", "opening": "劇本開場白", "hint": "事件的劇情方向", "keyword": "關鍵字條目",
              "locations": "一組地點"}
KINDS = tuple(KIND_LABEL)
QUEST_STAGE_TYPES = ("reach", "talk", "deliver")   # AI 委託只用這三種階段（對象從清單挑）


class GenerateError(Exception):
    pass


# === 各類別的欄位 ===

def _desc_schema(scen: Scenario) -> dict:
    fields = [f for f in scen.desc_defs if f.get("ai", True)]
    return {"type": "object", "properties": {f["id"]: TEXT for f in fields}, "required": [f["id"] for f in fields]}


def _desc_guide(scen: Scenario) -> str:
    fields = [f for f in scen.desc_defs if f.get("ai", True)]
    return "、".join(f["name"] if f["name"] == f["id"] else f"{f['id']}（{f['name']}）" for f in fields)


def entity_schema(scen: Scenario, kind: str, menu: dict | None = None) -> dict:
    """單一事物的 JSON Schema（只有文字與清單選項）。menu：create.menu() 的結果（物品原型、獎勵、陣營、在場人物）。"""
    menu = menu or {}
    if kind in ("character", "persona"):
        props = {"name": NAME, "gender": {"type": "string", "maxLength": 10}, "brief": SHORT,
                 "desc": _desc_schema(scen)}
        if kind == "character" and menu.get("factions"):
            props["faction"] = {"type": "string", "enum": ["", *menu["factions"]]}
    elif kind == "item":
        props = {"name": NAME, "desc": TEXT}
        if menu.get("archetypes"):
            props["archetype"] = {"type": "string", "enum": list(menu["archetypes"])}
    elif kind == "location":
        props = {"name": NAME, "desc": TEXT, "indoor": {"type": "boolean"}}
    elif kind == "quest":
        props = {"name": NAME, "desc": TEXT}
        targets = menu.get("quest_targets") or []
        if targets:
            props["giver"] = {"type": "string", "enum": ["", *menu.get("present", [])]}
            props["stage_type"] = {"type": "string", "enum": list(QUEST_STAGE_TYPES)}
            props["stage_target"] = {"type": "string", "enum": targets}
    elif kind == "setting":
        props = {"setting": LONG}
    elif kind == "opening":
        props = {"opening": LONG}
    elif kind == "hint":
        props = {"hint": {"type": "string", "maxLength": 120}}
    elif kind == "keyword":
        props = {"name": NAME, "keys": {"type": "array", "items": NAME, "minItems": 1, "maxItems": 5}, "content": TEXT}
    elif kind == "locations":
        loc = {"type": "object", "properties": {"name": NAME, "desc": TEXT, "indoor": {"type": "boolean"},
                                                "exits": {"type": "array", "items": NAME, "maxItems": 4}},
               "required": ["name", "desc", "indoor", "exits"]}
        props = {"locations": {"type": "array", "items": loc, "minItems": 2, "maxItems": 6}}
    else:
        raise GenerateError(f"不認得的類別「{kind}」")
    return {"type": "object", "properties": props, "required": list(props)}


_GUIDE = {
    "character": "一位新人物：name 是名字；gender 性別；brief 一句話簡介（30 字內）；desc 是描述欄位",
    "persona": "玩家要扮演的主角：name 是名字；gender 性別；brief 一句話簡介（30 字內）；desc 是描述欄位",
    "item": "一件物品：name 名稱；desc 外觀與用途（40 字內）；archetype 從清單挑最接近的種類",
    "location": "一個地點：name 名稱；desc 景象描述（60～120 字）；indoor 是否在室內",
    "quest": "一個委託：name 任務名稱；desc 委託內容（40 字內）",
    "setting": "世界觀：時代、地理、勢力、社會風俗與主要衝突（300～600 字）",
    "opening": "劇本開場白：交代主角此刻的處境、地點與即將發生的事，停在主角可以行動的時刻（200～400 字）",
    "hint": "事件的劇情方向：一句話告訴說書人該往哪裡鋪陳（40 字內，不要說破結果）",
    "keyword": "一條關鍵字設定：name 條目名稱；keys 會觸發它的詞（1～5 個）；content 說書人要知道的設定（150 字內）",
    "locations": "一組彼此相連的地點（2～6 個）：每個有 name、desc（60～120 字）、indoor，exits 列出可以直接走到的其他地點名稱",
}


def build_generate_request(scen: Scenario, kind: str, idea: str, context: str = "",
                           menu: dict | None = None) -> tuple[list[dict], dict]:
    schema = entity_schema(scen, kind, menu)
    guide = _GUIDE[kind]
    if kind in ("character", "persona"):
        guide += f"（{_desc_guide(scen)}）"
    system = (
        f"你是互動小說的創作助手，替創作者撰寫「{KIND_LABEL[kind]}」的草稿，只輸出 JSON。\n\n"
        f"【世界觀】\n{scen.meta.get('setting', '')[:1500]}\n\n"
        f"【要寫的內容】{guide}。\n"
        "【要求】使用繁體中文；內容要符合世界觀；不要寫任何數值、分數或遊戲系統用語；"
        "不要和【已經有的名稱】重複。"
    )
    names = sorted(create._all_names(scen))[:80]
    user = (f"【創作者的想法】{idea or '（自由發揮）'}\n"
            + (f"【參考】{context[:1500]}\n" if context else "")
            + f"【已經有的名稱】{'、'.join(names) or '（無）'}")
    return [{"role": "system", "content": system}, {"role": "user", "content": user}], schema


def clean_fields(schema: dict, raw) -> tuple[dict, list[str]]:
    """依 Schema 留下解析得出來的欄位（型別對、選項在清單內），其餘丟掉並記在 notes。"""
    if not isinstance(raw, dict):
        return {}, ["回應不是物件"]
    out, notes = {}, []
    for k, spec in schema.get("properties", {}).items():
        if k not in raw:
            if k in schema.get("required", []):
                notes.append(f"缺少 {k}")
            continue
        v, ok = _clean(spec, raw[k])
        if ok:
            out[k] = v
        else:
            notes.append(f"{k} 格式不對，略過")
    return out, notes


def _clean(spec: dict, v):
    t = spec.get("type")
    if t == "string":
        if not isinstance(v, (str, int, float)) or isinstance(v, bool):
            return None, False
        v = str(v).strip()
        if "enum" in spec and v not in spec["enum"]:
            return None, False
        return v[:spec.get("maxLength", 10_000)], True
    if t == "boolean":
        return (v, True) if isinstance(v, bool) else (None, False)
    if t == "integer":
        if isinstance(v, bool):
            return None, False
        try:
            n = round(float(v))
        except (TypeError, ValueError):
            return None, False
        if spec.get("minimum") is not None:
            n = max(spec["minimum"], n)
        if spec.get("maximum") is not None:
            n = min(spec["maximum"], n)
        return n, True
    if t == "array":
        if not isinstance(v, list):
            return None, False
        items = [x for x in (_clean(spec.get("items", {}), x) for x in v) if x[1]]
        return [x[0] for x in items][:spec.get("maxItems", 100)], True
    if t == "object":
        sub, _ = clean_fields(spec, v)
        return sub, True
    return v, True


def generate(llm, scen: Scenario, kind: str, idea: str = "", context: str = "", sampling: dict | None = None,
             menu: dict | None = None) -> dict:
    """產生一筆草稿：{"kind", "fields", "notes"}。不能呼叫模型時丟 GenerateError。"""
    import eng_narrative as nar
    if kind not in KINDS:
        raise GenerateError(f"不認得的類別「{kind}」")
    if not nar.can_json(llm):
        raise GenerateError("目前的敘事來源不能使用 AI 生成（需要本機模型或連線 API）")
    msgs, schema = build_generate_request(scen, kind, idea, context, menu)
    raw = llm.complete_json(msgs, schema, sampling or {"temperature": 0.8, "max_tokens": 1200})
    fields, notes = clean_fields(schema, raw)
    if not fields:
        raise GenerateError("AI 的回應沒有可用的內容：" + "；".join(notes))
    return {"kind": kind, "fields": fields, "notes": notes}


# === 工坊的 AI 輔助（0.13.0） ===

ASSIST_OPS = ("fill", "names", "polish")
FILL_TYPES = ("text", "long", "int", "bool", "choice")
FILL_MAX = 60      # 一次最多補幾個欄位（0.14.1 起含表格裡的格子）
POLISH_MAX = 40    # 一次最多檢查幾段文字


def _assist_system(scen: Scenario, kind: str, task: str) -> str:
    return (f"你是互動小說世界的創作助手，正在協助創作者編輯「{kind or '世界資料'}」，只輸出 JSON。\n\n"
            f"【世界觀】\n{scen.meta.get('setting', '')[:1500]}\n\n"
            f"【工作】{task}\n"
            "【要求】使用繁體中文（台灣用語）；內容符合世界觀的時代與風格；不要使用遊戲系統用語。")


def _need_json(llm) -> None:
    import eng_narrative as nar
    if not nar.can_json(llm):
        raise GenerateError("目前的敘事來源不能使用 AI 輔助（需要本機模型或連線 API）")


def fill_schema(fields: list) -> tuple[dict, list[str], dict]:
    """fill_blanks 的 Schema 與給模型的欄位說明。fields：[{key, label, type, options?, min?, max?, hint?}]
    （type 是 FILL_TYPES）。回傳 (schema, 說明行, key→欄位)。"""
    props, lines, by_key = {}, [], {}
    for f in fields if isinstance(fields, list) else []:
        if not isinstance(f, dict) or not isinstance(f.get("key"), str) or f.get("type") not in FILL_TYPES:
            continue
        key, t = f["key"][:80], f["type"]
        label = str(f.get("label") or key)[:40]
        if key in props or len(props) >= FILL_MAX:
            continue
        note = ""
        if t == "int":
            spec = {"type": "integer"}
            lo, hi = f.get("min"), f.get("max")
            if isinstance(lo, (int, float)) and not isinstance(lo, bool):
                spec["minimum"] = int(lo)
            if isinstance(hi, (int, float)) and not isinstance(hi, bool):
                spec["maximum"] = int(hi)
            if "minimum" in spec and "maximum" in spec and spec["minimum"] > spec["maximum"]:
                spec["minimum"], spec["maximum"] = spec["maximum"], spec["minimum"]
            note = (f"整數，參考範圍 {spec.get('minimum', '?')}～{spec.get('maximum', '?')}"
                    if "minimum" in spec or "maximum" in spec else "整數")
        elif t == "bool":
            spec, note = {"type": "boolean"}, "true 或 false"
        elif t == "choice":
            opts = [o for o in f.get("options") or [] if isinstance(o, list) and len(o) == 2]
            if not opts:
                continue
            spec = {"type": "string", "enum": [str(o[0]) for o in opts]}
            note = "從這些選一個：" + "、".join(f"{o[0]}（{o[1]}）" if str(o[0]) != str(o[1]) else str(o[0]) for o in opts[:30])
        elif t == "long":
            spec, note = {"type": "string", "maxLength": 400}, "一兩句到一小段"
        else:
            spec, note = {"type": "string", "maxLength": 60}, "簡短"
        hint = str(f.get("hint") or "")[:80]
        props[key] = spec
        by_key[key] = f
        lines.append(f"- {key}（{label}）：{note}" + (f"；{hint}" if hint else ""))
    return {"type": "object", "properties": props, "required": list(props)}, lines, by_key


def fill_blanks(llm, scen: Scenario, kind: str, fields: list, context: str = "", sampling: dict | None = None) -> dict:
    """只補空白的欄位：{"values": {key: 值}, "notes"}。數值夾在參考範圍內（同一個世界同類資料的範圍）。"""
    _need_json(llm)
    schema, lines, _ = fill_schema(fields)
    if not lines:
        raise GenerateError("沒有可以補的空白欄位")
    system = _assist_system(scen, kind, "補上創作者還沒填的欄位，和已經寫好的內容一致；數值要在參考範圍內。")
    user = (f"【已經寫好的內容】\n{context[:1500] or '（無）'}\n\n【要補的欄位】\n" + "\n".join(lines)
            + f"\n\n【已經有的名稱（不要重複）】{'、'.join(sorted(create._all_names(scen))[:80]) or '（無）'}")
    raw = llm.complete_json([{"role": "system", "content": system}, {"role": "user", "content": user}], schema,
                            sampling or {"temperature": 0.7, "max_tokens": min(4000, 400 + 90 * len(lines))})
    values, notes = clean_fields(schema, raw)
    values = {k: v for k, v in values.items() if v != ""}
    if not values:
        raise GenerateError("AI 的回應沒有可用的內容：" + "；".join(notes))
    return {"values": values, "notes": notes}


def random_names(llm, scen: Scenario, kind: str, n: int = 5, context: str = "", sampling: dict | None = None) -> dict:
    """依世界風格給 n 個名稱候選（不和已經有的名稱重複）：{"names": [...]}。"""
    _need_json(llm)
    n = max(1, min(int(n or 5), 10))
    schema = {"type": "object", "properties": {"names": {"type": "array", "items": NAME, "minItems": n, "maxItems": n}},
              "required": ["names"]}
    have = create._all_names(scen)
    system = _assist_system(scen, kind, f"替這個{kind or '事物'}想 {n} 個名稱，風格各不相同但都符合世界觀。")
    user = (f"【參考】{context[:600] or '（無）'}\n"
            f"【已經有的名稱（不要重複）】{'、'.join(sorted(have)[:80]) or '（無）'}")
    raw = llm.complete_json([{"role": "system", "content": system}, {"role": "user", "content": user}], schema,
                            sampling or {"temperature": 1.0, "max_tokens": 300})
    clean, notes = clean_fields(schema, raw)
    names = list(dict.fromkeys(x for x in clean.get("names", []) if x and x not in have))
    if not names:
        raise GenerateError("AI 沒有給出可用的名稱：" + "；".join(notes))
    return {"names": names}


def polish(llm, scen: Scenario, kind: str, texts: dict, sampling: dict | None = None) -> dict:
    """潤飾與修正詞彙：texts {key: {label, text}} → {"fixes": [{key, label, before, after, reason}]}。
    只回報需要改的地方（風格不符的詞彙、錯字、簡體字、不通順）；沒有要改的時是空清單。"""
    _need_json(llm)
    items = {k[:80]: v for k, v in (texts.items() if isinstance(texts, dict) else [])
             if isinstance(v, dict) and isinstance(v.get("text"), str) and v["text"].strip()}
    items = dict(list(items.items())[:POLISH_MAX])
    if not items:
        raise GenerateError("沒有可以潤飾的文字")
    fix = {"type": "object", "properties": {"key": {"type": "string", "enum": list(items)}, "after": LONG,
                                            "reason": {"type": "string", "maxLength": 60}},
           "required": ["key", "after", "reason"]}
    schema = {"type": "object", "properties": {"fixes": {"type": "array", "items": fix, "maxItems": len(items)}},
              "required": ["fixes"]}
    system = _assist_system(scen, kind, "檢查下列文字：和世界觀不符的詞彙（例如古代世界出現現代用語）、錯字、簡體字、"
                                        "不通順的句子。只列需要修改的欄位，after 是改好的整段文字，reason 簡短說明改了什麼；"
                                        "沒有問題的欄位不要列。不要改變原意，也不要加長。")
    user = "\n\n".join(f"【{k}（{v.get('label') or k}）】\n{v['text'][:1200]}" for k, v in items.items())
    raw = llm.complete_json([{"role": "system", "content": system}, {"role": "user", "content": user}], schema,
                            sampling or {"temperature": 0.3, "max_tokens": min(4000, 600 + 120 * len(items))})
    clean, notes = clean_fields(schema, raw)
    out, seen = [], set()
    for x in clean.get("fixes", []):
        k, after = x.get("key"), (x.get("after") or "").strip()
        if k in items and k not in seen and after and after != items[k]["text"].strip():
            seen.add(k)
            out.append({"key": k, "label": items[k].get("label") or k, "before": items[k]["text"], "after": after,
                        "reason": x.get("reason", "")})
    return {"fixes": out, "notes": notes}


def assist(llm, scen: Scenario, body: dict, sampling: dict | None = None) -> dict:
    """工坊 AI 輔助的入口（/api/assist）：body {op, kind, fields | texts, context, n}。"""
    op, kind = body.get("op"), str(body.get("kind") or "")[:20]
    if op == "fill":
        return fill_blanks(llm, scen, kind, body.get("fields"), str(body.get("context") or ""), sampling)
    if op == "names":
        n = body.get("n") if isinstance(body.get("n"), int) and not isinstance(body.get("n"), bool) else 5
        return random_names(llm, scen, kind, n, str(body.get("context") or ""), sampling)
    if op == "polish":
        return polish(llm, scen, kind, body.get("texts"), sampling)
    raise GenerateError(f"不認得的輔助「{op}」（{'、'.join(ASSIST_OPS)}）")


# === 回合後整理（劇情建議＋新事物偵測） ===

def quest_targets(scen: Scenario, state: dict) -> list[str]:
    """AI 委託階段可以挑的對象：所有地點、人物（主角以外）、物品。用 ref 形式讓類別一目了然。"""
    out = [f"loc:{lid}" for lid in scen.locations]
    out += [f"npc:{c}" for c in state["npcs"] if state["npcs"][c].get("alive", True)]
    out += [f"item:{it['id']}" for it in scen.items]
    return out


def aftermath_menu(scen: Scenario, state: dict) -> dict:
    menu = create.menu(scen, state)
    if "quest" in menu["kinds"]:
        menu["quest_targets"] = quest_targets(scen, state)
    return menu


def _novel_parts(scen: Scenario, state: dict, agendas: list[str]) -> tuple[dict, list[str], str]:
    """回合後整理的小說系統部分（0.13.0）：伏筆的新增與推進、幕次是否完成、AI 補的人物動機。
    回傳 (schema 的 properties, 要做的事, user 訊息的補充)。"""
    import game_hooks as hooks
    import game_skeleton as skeleton
    props, rules = {}, []
    block = hooks.add_block(state, state["turn"])
    if block:
        props["new_hook"] = {"type": "string", "maxLength": 0}
        rules.append("new_hook：給空字串（" + ("伏筆池已滿" if block == "full" else "這一回合不新增伏筆") + "）。")
    else:
        props["new_hook"] = {"type": "string", "maxLength": 60}
        rules.append("new_hook：剛發生的劇情裡新出現、之後值得回收的謎團（25 字內，寫成具體的異狀，例如「村長袖口沾著龍鱗粉」）。"
                     "只有說不通的事、來歷不明的東西、有人隱瞞或說謊才算；一般的情節發展（有人召集、有人出發、氣氛緊張）不算。"
                     "沒有就給空字串（大多數回合都沒有）。和【伏筆池】裡的意思相同就不要寫。")
    active = hooks.active(state)
    if active:
        props["hook_progress"] = {"type": "array", "maxItems": 3, "items": {"type": "object", "properties": {
            "id": {"type": "string", "enum": [h["id"] for h in active]},
            "stage": {"type": "string", "enum": list(hooks.PROGRESS)}}, "required": ["id", "stage"]}}
        rules.append("hook_progress：【伏筆池】裡在剛發生的劇情有進展的伏筆。id 照抄；stage：確認（只是提到）、"
                     "推進（出現新線索或事態升級）、揭曉（真相明確寫出來了）。沒有就給空陣列。")
    if skeleton.needs_report(state):
        props["act_complete"] = {"type": "boolean"}
        rules.append(f"act_complete：目前這一幕的目標（{skeleton.current_act(state)['goal']}）在剛發生的劇情裡已經達成就填 true，否則 false。")
    if agendas:
        s40 = {"type": "string", "maxLength": 40}
        props["agendas"] = {"type": "array", "maxItems": len(agendas), "items": {"type": "object", "properties": {
            "npc": {"type": "string", "enum": agendas}, "want": s40, "hide": s40, "next": s40},
            "required": ["npc", "want", "hide", "next"]}}
        rules.append("agendas：替【需要動機的人物】各寫一份動機（依劇情與人物身分推想，每項 20 字內）："
                     "want 想要什麼、hide 隱瞞什麼、next 接下來會主動做什麼。")
    pool = "\n".join(f"- [{h['id']}]（{h['stage']}）{h['text']}" for h in active) or "（無）"
    extra = f"【伏筆池】\n{pool}\n"
    if agendas:
        extra += "【需要動機的人物】" + "；".join(
            f"{a}（{state['npcs'][a]['name']}{'，' + scen.characters[a]['brief'] if scen.characters.get(a, {}).get('brief') else ''}）"
            for a in agendas) + "\n"
    return props, rules, extra


def parse_novel(clean: dict) -> dict:
    """回合後整理的小說系統部分 → {"new_hook", "hook_progress", "act_complete", "agendas": {人物: 動機}}。"""
    ags = {}
    for a in clean.get("agendas") or []:
        if isinstance(a, dict) and a.get("npc"):
            ag = {k: a[k] for k in ("want", "hide", "next") if isinstance(a.get(k), str) and a[k].strip()}
            if ag:
                ags[a["npc"]] = ag
    return {"new_hook": clean.get("new_hook") or "", "hook_progress": clean.get("hook_progress") or [],
            "act_complete": clean.get("act_complete") is True, "agendas": ags}


def build_aftermath_request(scen: Scenario, state: dict, narration: str, hints: list[dict],
                            with_suggest: bool, count: int = 3, novel: list[str] | None = None,
                            transfers: bool = False, adjust: bool = False,
                            strangers: list[str] | None = None) -> tuple[list[dict], dict, dict, dict] | None:
    """回傳 (messages, schema, options, menu)；沒有要做的事時回傳 None。
    options：劇情建議的行動 → 可選對象（和 game_suggest 一致）。
    novel：小說系統開著時，需要 AI 補動機的人物 id（可以是空清單）；None 表示小說系統關閉。
    transfers：要不要回報東西換手（0.14.0，game_transfer）。adjust：要不要提議敘事數值的調整（0.14.0，game_adjust）。
    strangers：主角還不認識的在場人物（0.15.0）：回報這回合得知了誰的名字，替還沒有稱呼的人取稱呼。"""
    strangers = list(strangers or [])
    menu = aftermath_menu(scen, state)
    kinds = menu["kinds"]
    if not with_suggest and not kinds and novel is None and not transfers and not adjust and not strangers:
        return None
    pname = state["player"]["name"]
    props, rules = {}, []
    options = {}
    lines = []
    if with_suggest:
        from game_suggest import SUGGEST_RULE, suggest_options
        options, lines, other = suggest_options(scen, state)
        all_targets = sorted({r for refs in options.values() for r in refs})
        props["options"] = {
            "type": "array", "minItems": count, "maxItems": count,
            "items": {"type": "object", "properties": {
                "action": {"type": "string", "enum": list(options)},
                "target": {"type": "string", "enum": all_targets},
                "tone": {"type": "string", "enum": list(TONES)},
                "text": {"type": "string", "maxLength": 50}},
                "required": ["action", "target", "tone", "text"]}}
        rules.append(
            f"options：為玩家（扮演{pname}）提出 {count} 個下一步。先選 action 與 target（照抄可用行動列出的對象），"
            "tone 標示傾向（感情：經營人際；劇情：探索或推進；生計：賺錢、移動、休息），再寫 text：以「我」開頭、15～35 字的具體行動。"
            "選項之間要有明顯差異；若有「可引導的方向」，至少一個朝那裡推進但不說破。"
            + SUGGEST_RULE.format(other=other) + "參考【劇情脈絡】。")
    plural = {"character": "characters", "item": "items", "location": "locations", "quest": "quests"}
    for k in kinds:
        props[plural[k]] = {"type": "array", "maxItems": 2, "items": entity_schema(scen, k, menu)}
    if kinds:
        what = "、".join(create.KIND_LABEL[k] for k in kinds)
        rules.append(
            f"{'、'.join(plural[k] for k in kinds)}：只列「剛發生的劇情」裡第一次出現、而且有名字的{what}"
            "（【已經有的名稱】裡的不算，主角不算，沒有名字的路人、隨口一提的東西也不算）；"
            + ("quests 只列人物明確提出、主角可以接下的委託；" if "quest" in kinds else "")
            + "沒有就給空陣列。文字只照劇情寫，不要編造劇情裡沒有的內容。")
    novel_extra = ""
    if novel is not None:
        nprops, nrules, novel_extra = _novel_parts(scen, state, novel)
        props.update(nprops)
        rules += nrules
    if transfers:
        import game_transfer as transfer
        props["transfers"] = transfer.schema(scen, state)
        rules.append(transfer.RULE)
    if adjust:
        import game_adjust as adj
        props["adjust"] = adj.schema(scen, state)
        rules.append(adj.rule(scen, state))
    stranger_text = ""
    if strangers:
        props["names_learned"] = {"type": "array", "maxItems": len(strangers), "items": {"type": "string", "enum": strangers}}
        rules.append("names_learned：【主角還不認識的在場人物】裡，在「剛發生的劇情」中主角得知了真名的人"
                     "（對方自我介紹、被別人叫出名字、看到名牌）；只是見面或說過話不算。沒有就給空陣列。")
        unnamed = [c for c in strangers if not (state.get("epithets") or {}).get(c)]
        if unnamed:
            props["epithets"] = {"type": "array", "maxItems": len(unnamed), "items": {
                "type": "object", "properties": {"id": {"type": "string", "enum": unnamed},
                                                 "text": {"type": "string", "maxLength": relations.ALIAS_MAX}},
                "required": ["id", "text"]}}
            rules.append("epithets：替還沒有稱呼的陌生人各取一個 2～6 字的稱呼，依外貌、打扮或劇情裡的樣子"
                         "（例如「蒙面人」「長髮少女」「戴眼鏡的店員」），不可以用真名或真名裡的字。")
        stranger_text = "【主角還不認識的在場人物】" + "；".join(
            f"{c}（真名{state['npcs'][c]['name']}，目前稱呼「{relations.alias_of(scen, state, c)}」"
            + (f"，{_looks(scen, state, c)}" if _looks(scen, state, c) else "") + "）" for c in strangers) + "\n"
    schema = {"type": "object", "properties": props, "required": list(props)}
    system = ("你是互動小說的整理員，閱讀剛發生的劇情，只輸出 JSON。\n\n"
              + (f"【可用行動】\n" + "\n".join(lines) + "\n\n" if lines else "")
              + "【要做的事】\n" + "\n".join(f"{i + 1}. {r}" for i, r in enumerate(rules)))
    if kinds:
        system += f"\n\n【人物描述欄位】desc 的欄位：{_desc_guide(scen)}"
    present = "、".join(state["npcs"][c]["name"] for c in present_npcs(state)) or "無"
    hint_text = "\n".join(f"- {h['hint']}" for h in hints) or "（無）"
    names = sorted(create._all_names(scen) | {pname})
    user = (f"【目前情境】{time_text(scen, state)}，{scen.locations[state['location']]['name']}，在場人物：{present}\n"
            + (f"【可引導的方向】\n{hint_text}\n【劇情脈絡】\n{plot_context(scen, state)}\n" if with_suggest else "")
            + (f"【已經有的名稱】{'、'.join(names)}\n" if kinds else "")
            + novel_extra
            + stranger_text
            + (f"【身上的東西】{transfer.holdings_text(scen, state) or '（都沒有）'}\n" if transfers else "")
            + (f"【目前的關係與狀態】{adj.values_text(scen, state) or '（無）'}\n" if adjust else "")
            + f"\n【剛發生的劇情】\n{narration[-1200:]}")
    return [{"role": "system", "content": system}, {"role": "user", "content": user}], schema, options, menu


def entity_fields(kind: str, raw: dict) -> dict:
    """回合後整理的一筆新事物 → create_entity 的 fields（任務的階段由清單選項組成）。"""
    fields = {k: v for k, v in raw.items() if k not in ("stage_type", "stage_target", "faction", "giver")}
    if kind == "character" and raw.get("faction"):
        fields["faction"] = raw["faction"]
    if kind == "quest":
        if raw.get("giver"):
            fields["giver"] = raw["giver"]
        st, tgt = raw.get("stage_type"), str(raw.get("stage_target") or "")
        kind_, _, rid = tgt.partition(":")
        if st == "reach" and kind_ == "loc":
            fields["stages"] = [{"type": "reach", "location": rid}]
        elif st == "talk" and kind_ == "npc":
            fields["stages"] = [{"type": "talk", "npc": rid}]
        elif st == "deliver" and kind_ == "item" and raw.get("giver"):
            fields["stages"] = [{"type": "deliver", "item": rid, "npc": raw["giver"]}]
        else:
            fields["stages"] = []   # create_entity 會拒絕（階段不合理）
    return fields


def parse_aftermath(raw, schema: dict, menu: dict) -> tuple[list[dict], list[tuple[str, dict]], list[str], dict]:
    """回傳 (建議選項原始資料, [(類別, fields)], notes, 小說系統的回報（parse_novel）)。"""
    clean, notes = clean_fields(schema, raw)
    plural = {"characters": "character", "items": "item", "locations": "location", "quests": "quest"}
    new = [(plural[k], entity_fields(plural[k], x)) for k in plural for x in clean.get(k, [])
           if isinstance(x, dict) and x.get("name")]
    return clean.get("options", []), new, notes, {**parse_novel(clean), "transfers": clean.get("transfers") or [],
                                       "adjust": clean.get("adjust") or [],
                                       "names_learned": clean.get("names_learned") or [],
                                       "epithets": clean.get("epithets") or []}


LOOK_WORDS = ("外", "長相", "打扮", "穿著", "衣著", "體型", "容貌", "look", "appear")


def looks_fields(scen: Scenario) -> list[dict]:
    """描述欄位裡講外表的那幾個（名稱或 id 有「外」「長相」「打扮」…）：不認識的人只看得到這些（0.15.0）。"""
    return [f for f in scen.desc_defs if any(w in (f.get("name", "") + f["id"]).lower() for w in LOOK_WORDS)]


def _looks(scen: Scenario, state: dict, cid: str) -> str:
    from game_state import card
    desc = card(scen, state, cid).get("desc") or {}
    return "；".join(f"{f['name']}：{desc[f['id']][:60]}" for f in looks_fields(scen) if desc.get(f["id"]))
