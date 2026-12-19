"""兩條 LLM 管線的 prompt 組裝：① 意圖解析（JSON）② 說書人敘事（串流）。

說書人的 system prompt 整局固定（世界觀、角色卡、寫作規則），每回合變動的情境與裁定
只放在最後一則 user 訊息，讓 llama-server 的 prompt cache 能重用前綴、加快回應。
"""
import re

import game_adjust as adjust
import game_combat as combat
import game_geo as geo
import game_items as items
import game_quests as quests
import game_relations as relations
import game_transfer as transfer
from game_rules import (EXIT_ACTION_ID, available_actions, learned_skills, mode_name, option_name, parse_ref,
                        target_name, with_item_options)
from game_scenario import NARRATION_DEFAULTS, Scenario, is_tag, narration_settings
from game_state import build_ctx, card, current_weather, present_npcs, season_info, slot_name, time_text

OUTCOME_TEXT = {"crit": "大成功", "success": "成功", "failure": "失敗", "fumble": "大失敗"}
VERDICTS = ("無需判定", "成功", "部分成功", "失敗")   # 「其他」行動的 AI 裁定（意圖解析一起回答）


def verdict_of(scen: Scenario, state: dict, raw: dict, target: str) -> dict | None:
    """意圖解析回答的 outcome、why → {"outcome", "why"}；無需判定或關閉時回傳 None。
    程式把關：對象不在場（absent:）時一律失敗。"""
    if not scen.ai["verdict"] or not isinstance(raw, dict):
        return None
    oc = raw.get("outcome")
    if oc not in VERDICTS[1:]:
        return None
    why = str(raw.get("why") or "").strip()[:30]
    kind, _, rid = str(target or "").partition(":")
    if kind == "absent":
        name = state["npcs"].get(rid, {}).get("name") or rid
        return {"outcome": "失敗", "why": f"{name}不在這裡"}
    return {"outcome": oc, "why": why}


# === ① 意圖解析 ===

KIND_LABEL = {"slot": "等到某個時段", "self": "自己", "here": "這裡", "npc": "在場人物", "absent": "不在場人物", "item": "隨身物品",
              "object": "環境中的東西", "exit": "前往", "skill": "技能", "foe": "敵人", "ware": "人物的東西",
              "offer": "自己的東西"}


def ref_label(scen: Scenario, state: dict, ref: str, action: dict | None = None) -> str:
    """給模型看的對象：「npc:莉莉絲（在場人物）」「here（這裡：橡木酒館）」。模型照抄 ref 即可。"""
    kind, _ = parse_ref(ref)
    name = option_name(scen, state, action, ref) if action else target_name(scen, state, ref)
    if kind in ("self", "here"):
        return f"{ref}（{KIND_LABEL[kind]}{'：' + name if name else ''}）"
    rid = ref.split(":", 1)[1]
    return f"{ref}（{KIND_LABEL[kind]}{'' if name == rid else '：' + name}）"


def other_action_id(scen: Scenario) -> str:
    return scen.builtin("other")["id"]


def _item_part(scen: Scenario, state: dict, action: dict) -> str:
    """組合互動的行動：「。搭配物品（item）：治療藥水、火藥桶」。"""
    usable = with_item_options(state, action)
    if not usable:
        return ""
    cat = items.catalog(scen)
    return "。搭配物品（item）：" + "、".join(i if cat.get(i, {}).get("name", i) == i else f"{i}（{cat[i]['name']}）"
                                        for i in usable)


def intent_id(a: dict, taken) -> str:
    """給模型看的行動 id：模式的退出行動用它的名稱（內部 id「_退出模式」模型不會想到要照抄），
    和其他行動 id 撞名時才維持內部 id。taken 是所有可用行動的 id。"""
    return a["name"] if a["id"] == EXIT_ACTION_ID and a["name"] not in taken else a["id"]


def action_lines(scen: Scenario, state: dict, avail: list, skip: str = "") -> list[str]:
    """給模型看的行動清單（skip：不列的行動 id）。"""
    taken = {a["id"] for a, _ in avail}
    return [f"- {intent_id(a, taken)}（{a['name']}）：{a.get('hint', '')}。可選對象：{'、'.join(ref_label(scen, state, r, a) for r in refs)}"
            + _item_part(scen, state, a)
            for a, refs in avail if a["id"] != skip]


INPUT_MODES = ("act", "say", "narrate")   # 輸入模式：行動、對話（對象限在場人物，有交談焦點時鎖定焦點）、敘事（不解析）


def narrow_for_say(scen: Scenario, state: dict, avail: list) -> list:
    """對話模式的候選：只留以在場人物為對象的輕行動（有交談焦點時只留焦點），加上「其他」。
    重行動（邀請、贈送、使用……，game_heavy）完全排除（0.13.0）：只是說話不會被判成改變狀態的行動。"""
    import game_heavy as heavy
    focus = {f"npc:{c}" for c in state.get("focus", [])}
    out = []
    for a, refs in avail:
        if a.get("builtin") == "other":
            out.append((a, refs))
            continue
        if heavy.is_heavy(a):
            continue
        npcs = [r for r in refs if r.startswith("npc:")]
        if focus and any(r in focus for r in npcs):
            npcs = [r for r in npcs if r in focus]
        if npcs:
            out.append((a, npcs))
    return out


def build_intent_request(scen: Scenario, state: dict, player_input: str, last_narration: str,
                         with_reason: bool = False, mode: str = "act") -> tuple[list[dict], dict, dict]:
    """回傳 (messages, json_schema, options)。options: action_id -> 可選目標串列。
    mode 是 say（對話）時縮小候選：只有以在場人物為對象的行動。"""
    avail = available_actions(scen, state)
    if mode == "say":
        narrowed = narrow_for_say(scen, state, avail)
        if any(a.get("builtin") != "other" for a, _ in narrowed):
            avail = narrowed
    taken = {a["id"] for a, _ in avail}
    options = {intent_id(a, taken): refs for a, refs in avail}   # 退出行動以名稱為鍵，parse_intent 換回內部 id
    other = other_action_id(scen)
    lines = action_lines(scen, state, avail)

    system = (
        "你是文字冒險遊戲的指令解析器。閱讀玩家輸入，判斷玩家這一回合主要想做的「一個」行動與對象，只輸出 JSON。\n\n"
        "【可用行動】\n" + "\n".join(lines) + "\n\n"
        "【判斷規則】\n"
        "1. 選最符合玩家主要意圖的行動；一句話包含多個動作時，選最關鍵、最有目的性的那一個。\n"
        "2. target 必須照抄該行動列出的可選對象之一（括號前的部分，例如 npc:某人、self、here）。\n"
        f"3. 玩家只是發呆、自言自語，或想做的事不在清單中，選 {other}，target 選最相關的對象（沒有就選 self）。\n"
        "4. 對在場人物說話（提問、打聽、表明心意）時，依說話內容判斷屬於哪一個行動；沒有相符的行動就選 "
        f"{other}，target 選說話的對象。開口問話不算觀察、檢視類的行動。\n"
        "5. 會消耗金錢、體力等資源的行動，只有玩家明確表示「現在」要付出時才選；"
        "承諾未來要做的事、免費幫忙，都只算對話。替自己點東西、付錢給店家，不算請客或送給別人。\n"
        "6. 有【正在交談的對象】時，沒有指名對象的說話、提問都是對他說的，target 選他；點名了別人才換人。\n"
        "7. 「去找某人」「去見某人」沒有說出地點名稱時不是移動：那個人在場就照要對他做的事選，target 選那個人。"
        "玩家用身分稱呼人物（村長、老闆、鐵匠）時，照【目前情境】裡的人物身分對應到那個人。"
    )
    rule = 8
    if any(r.startswith("slot:") for refs in options.values() for r in refs):
        system += (f"\n{rule}. 玩家想讓時間過去到某個時段（休息到晚上、睡到天亮、等到中午）時，選等待類的行動，"
                   "target 選那個時段（slot:時段）；只是稍等一下就選 here。")
        rule += 1
    ctx = last_narration[-400:] if last_narration else "（故事剛開始）"
    present = "、".join(state["npcs"][c]["name"] + (f"（{ident}）" if (ident := _intent_identity(scen, state, c)) else "")
                       for c in present_npcs(state)) or "無"
    focus = "、".join(state["npcs"][c]["name"] for c in state.get("focus", []) if c in state["npcs"])
    user = (f"【目前情境】{time_text(scen, state)}，{scen.locations[state['location']]['name']}，在場人物：{present}\n"
            + (f"【正在交談的對象】{focus}\n" if focus else "")
            + f"【前情最後一段】{ctx}\n\n【玩家輸入】{player_input}")

    all_targets = sorted({r for refs in options.values() for r in refs})
    props = {
        "action": {"type": "string", "enum": list(options)},
        "target": {"type": "string", "enum": all_targets},
    }
    usable = sorted({i for a, _ in avail for i in with_item_options(state, a)})
    if usable:   # 有組合互動可用時才加 item（不影響沒有組合互動的回合）
        props["item"] = {"type": "string", "enum": ["", *usable]}
        system += (f"\n{rule}. 選了列有「搭配物品」的行動時，item 照抄玩家要用的那件物品 id；其他行動 item 填空字串。")
        rule += 1
    if scen.ai["verdict"] and other in options:   # 「其他」由 AI 裁定成敗（0.14.0）
        props["outcome"] = {"type": "string", "enum": list(VERDICTS)}
        props["why"] = {"type": "string", "maxLength": 30}
        system += (f"\n{rule}. 選了 {other} 時，outcome 判斷玩家想做的事在目前情境能不能做到：只是交談、詢問、"
                   "不需要能力或運氣的小事填「無需判定」；有難度、有人反對、要說服或騙過別人時，依情境合理判斷"
                   "「成功」「部分成功」或「失敗」，why 用一句話寫理由。選了其他行動時 outcome 填「無需判定」、why 填空字串。")
        rule += 1
    if with_reason:  # 先寫一句理由再選行動（JSON 依屬性順序生成）。範例劇本實測準確率無差異、每回合慢約 0.3 秒，故預設關閉
        props = {"reason": {"type": "string", "maxLength": 60}, **props}
        system += f"\n{rule}. reason 先用一句話（30 字內）說明玩家這回合的主要意圖，再據此選擇 action。"
    schema = {"type": "object", "properties": props, "required": list(props)}
    return [{"role": "system", "content": system}, {"role": "user", "content": user}], schema, options


def normalize_intent(raw: dict, options: dict, state: dict, other: str) -> tuple[str, str, str]:
    """把模型輸出修正成合法的 (行動, 對象 ref, 備註)。other 是「其他」行動的 id。"""
    action = raw.get("action")
    target = str(raw.get("target") or "")
    if action not in options:
        return other, "self", f"未知行動 {action!r}，改為 {other}"
    valid = options[action]
    if target in valid:
        return action, target, ""
    same_id = [r for r in valid if r.partition(":")[2] == target]   # 模型只寫了 ID、沒寫類別
    if len(same_id) == 1:
        return action, same_id[0], ""
    if target.startswith(("npc:", "absent:")) and target in options.get(other, []) \
            and not any(r.startswith(("npc:", "absent:")) for r in valid):
        # 行動不以人物為對象、模型卻選了人物（「去找村長」判成前往 npc:艾德蒙）：保留對象、改為其他
        return other, target, f"{action} 不能以 {target!r} 為對象，改為 {other}"
    npcs = [r for r in valid if r.startswith("npc:")]
    if len(npcs) == 1 and not any(r in ("self", "here") for r in valid):
        return action, npcs[0], f"對象 {target!r} 不合法，自動改為唯一在場者"
    for r in ("self", "here"):
        if r in valid:
            return action, r, ""
    if len(valid) == 1:
        return action, valid[0], ""
    return other, "self", f"{action} 的對象 {target!r} 不合法，改為 {other}"


def normalize_item(scen: Scenario, state: dict, action_id: str, raw) -> str | None:
    """組合互動的物品：行動有 with_item 時回傳合法的物品 id（模型沒選或選錯時用第一件可用的）；其他行動回傳 None。"""
    act = next((a for a in scen.actions if a["id"] == action_id), None)
    usable = with_item_options(state, act) if act and act.get("with_item") else []
    if not usable:
        return None
    item = str(raw or "").removeprefix("item:")
    return item if item in usable else usable[0]


_LATIN = re.compile(r"[A-Za-z]")
# 沒有點名目的地、但意思是「離開這裡」的說法：只有一個出口時才當作移動
_LEAVE_WORDS = ("回去", "離開", "出去", "走出", "往回走", "回頭", "退出", "原路")
_HOME_WORDS = ("回家", "回住處", "回去休息")
# 以移動開頭的命令（「去學校」「我們先到市場」）：目的地的說法常和地點名稱不同，只要有一個字相同就算
_GO_START = re.compile(r"^\s*(?:我們|我|先|那就|那|就|要|想|再|趕快|直接)*(?:前往|走去|走到|跑去|趕去|去|到|回到|回|進入|進去)")


def _shares_char(text: str, names) -> bool:
    return any(ch in text for n in names if n and not _LATIN.search(str(n)) for ch in str(n))


def _mentions(text: str, name: str) -> bool:
    """輸入提到了這個名稱。拉丁字母的名稱要整個字出現（不分大小寫，「inn」不算提到「Inner Gate」）；
    中文名稱是整個名稱，或其中任意連續兩個字（「回酒館」算提到「橡木酒館」）。"""
    name = str(name or "").strip()
    if not name:
        return False
    if _LATIN.search(name):
        return re.search(r"(?<![A-Za-z0-9])" + re.escape(name) + r"(?![A-Za-z0-9])", text, re.I) is not None
    if len(name) < 2:
        return name in text
    return any(name[i:i + 2] in text for i in range(len(name) - 1))


def guard_go(scen: Scenario, state: dict, action: str, target: str, text: str,
             options: dict, other: str) -> tuple[str, str, str]:
    """模型判成「前往」時，輸入必須提到目的地（地點名稱或 id），否則改判為「其他」。
    避免「告知前往屠龍」這類對話被當成移動（玩家點選與指令不經過這裡）。"""
    act = next((a for a in scen.actions if a["id"] == action), None)
    if not act or act.get("builtin") != "go" or not target.startswith("exit:"):
        return action, target, ""
    lid = target.partition(":")[2]
    loc = scen.locations.get(lid, {})
    names = [loc.get("name", ""), lid, *(loc.get("aliases") or [])]
    exits = [t for t in options.get(action, []) if t.startswith("exit:")]
    if (any(_mentions(text, n) for n in names)
            or (_GO_START.match(text) and _shares_char(text, [*names, loc.get("area", "")]))
            or (len(exits) == 1 and any(w in text for w in _LEAVE_WORDS))          # 只有一條路可走
            or (lid == state["player"].get("home") and any(w in text for w in _HOME_WORDS))):
        return action, target, ""
    valid = options.get(other, ["self"])
    keep = next((f"npc:{c}" for c in state.get("focus", []) if f"npc:{c}" in valid), None)
    return other, keep or ("self" if "self" in valid else valid[0]), \
        f"輸入沒有提到目的地「{loc.get('name', lid)}」，不當作移動，改為 {other}"


# 「觀察」人物時，輸入其實是在說話：引號、問句或說話的動詞，而且沒有看的動詞（0.11.0 長局：問話常被判成檢視）
_TALK = re.compile(r"[「『\"“?？]|問|打聽|說|告訴|聊|談|請教|表明|打招呼|商量")
_LOOK = re.compile(r"看|觀察|打量|端詳|檢查|注視|盯|瞧|環顧")


def guard_look(scen: Scenario, action: str, target: str, text: str, options: dict, other: str) -> tuple[str, str, str]:
    """模型判成「觀察」某個人物，但玩家是在對他說話：改判「其他」、保留那個人（說書人才會寫成對話、照回應推展）。"""
    act = next((a for a in scen.actions if a["id"] == action), None)
    if (not act or act.get("builtin") != "look" or not target.startswith(("npc:", "absent:"))
            or target not in options.get(other, []) or not _TALK.search(text) or _LOOK.search(text)):
        return action, target, ""
    return other, target, f"輸入是在對人說話，不當作觀察，改為 {other}"


def guard_custom(scen: Scenario, action: str, target: str, text: str, options: dict, other: str) -> tuple[str, str, str]:
    """模型判成世界自訂的輕行動（例如「請教劍術」），但玩家只是在對那個人說話、輸入裡沒有這個行動的說法
    （名稱裡任兩個連續的字、words）：改判「其他」並保留那個人（0.13.1：只是問招式名稱卻變成請教）。
    重行動另有確認（game_heavy），內建行動不在這裡處理。"""
    import game_heavy as heavy
    act = next((a for a in scen.actions if a["id"] == action), None)
    if (not act or act.get("builtin") or heavy.is_heavy(act) or not target.startswith("npc:")
            or target not in options.get(other, []) or not _TALK.search(text)):
        return action, target, ""
    words = [act.get("name", ""), *(w for w in act.get("words") or [] if isinstance(w, str))]
    if any(_mentions(text, w) for w in words if w):
        return action, target, ""
    return other, target, f"輸入是在對人說話，沒有提到「{act['name']}」，改為 {other}"


def guard_focus(scen: Scenario, state: dict, action: str, target: str, text: str, options: dict) -> tuple[str, str, str]:
    """模型把話歸給交談焦點以外的在場人物，但輸入沒有提到那個人（名字、別名、身分）：改回焦點（0.14.0）。
    前情最後一段常提到別人，小模型容易把沒指名的話歸給他；有點名就照模型的判斷。"""
    focus = next((c for c in state.get("focus", []) if c in state["npcs"]), None)
    if not focus or not target.startswith("npc:") or target == f"npc:{focus}" or f"npc:{focus}" not in options.get(action, []):
        return action, target, ""
    cid = target[4:]
    c = card(scen, state, cid)
    names = [state["npcs"].get(cid, {}).get("name", ""), cid, *(c.get("aliases") or []), _identity(scen, state, cid),
             "" if relations.is_known(scen, state, cid) else relations.alias_of(scen, state, cid)]
    if any(_mentions(text, n) for n in names if isinstance(n, str) and n):
        return action, target, ""
    fname = state["npcs"][focus]["name"]
    return action, f"npc:{focus}", f"輸入沒有提到「{state['npcs'].get(cid, {}).get('name', cid)}」，對象維持正在交談的{fname}"


def route_step(scen: Scenario, state: dict, text: str, options: dict) -> tuple[str, str, str] | None:
    """玩家要去不相鄰的地點（「前往黑鐵鍛造坊」但這裡只通往廣場）：往那裡走第一站。
    回傳 (前往的行動 id, exit:<下一站>, 目的地 id)；沒提到地點、不是要移動、到不了或有歧義時回傳 None。
    只在意圖不是移動時使用（0.11.0 長局實測：小模型改判「其他」後，說書人仍寫主角已經抵達）。"""
    if not geo.has_map(scen) or not (_GO_START.match(text) or "前往" in text):
        return None
    go = next((a["id"] for a in scen.actions if a.get("builtin") == "go" and a["id"] in options), None)
    if not go:
        return None
    here = state["location"]
    full = lambda loc, lid: [n for n in (loc.get("name", ""), lid, *(loc.get("aliases") or [])) if n and n in text]   # noqa: E731
    named = [lid for lid, loc in scen.locations.items() if lid != here and full(loc, lid)]
    if not named:   # 沒有寫出完整名稱時才用部分名稱（「回酒館」）
        named = [lid for lid, loc in scen.locations.items()
                 if lid != here and any(_mentions(text, n) for n in (loc.get("name", ""), *(loc.get("aliases") or [])))]
    if len(named) != 1:
        return None
    goal = named[0]
    path = geo.route(scen, state, build_ctx(scen, state), here, goal)   # 耗時最短的路線（0.12.0）
    if not path or len(path) < 2:
        return None
    step = path[1]
    return (go, f"exit:{step}", goal) if f"exit:{step}" in options.get(go, []) else None


# === ② 說書人敘事 ===

def card_text(scen: Scenario, c: dict, name: str = "", age: int | None = None) -> str:
    """人物卡轉成說書人讀的文字：姓名（性別，目前年齡）＋世界定義的描述欄位（ai 為 false 的欄位不送）。
    數值（能力值、技能、狀態）會變動，不放在這裡，放在每回合訊息的尾端。"""
    age = c.get("age") if age is None else age
    who = [x for x in (c.get("gender"), f"{age}歲" if age is not None else "") if x]
    lines = [f"■ {name or c['name']}" + (f"（{'，'.join(who)}）" if who else "")]
    if c.get("minor") and c.get("brief"):
        lines.append(f"  簡介：{c['brief']}")
    values = c.get("desc") or {}
    for f in scen.desc_defs:
        v = values.get(f["id"])
        if v and f.get("ai", True):
            lines.append(f"  {f['name']}：{v}")
    return "\n".join(lines)


def brief_text(scen: Scenario, c: dict, age: int | None = None) -> str:
    """一行簡介：人物卡的 brief；沒寫時取第一個送給 AI 的描述欄位前 40 字。"""
    age = c.get("age") if age is None else age
    who = [x for x in (c.get("gender"), f"{age}歲" if age is not None else "") if x]
    text = c.get("brief", "")
    if not text:
        values = c.get("desc") or {}
        for f in scen.desc_defs:
            if values.get(f["id"]) and f.get("ai", True):
                v = str(values[f["id"]])
                text = v if len(v) <= 40 else v[:40] + "…"
                break
    return f"- {c['name']}" + (f"（{'，'.join(who)}）" if who else "") + (f"：{text}" if text else "")


def _main_npcs(scen: Scenario, state: dict) -> list[str]:
    """主要人物（不含配角）：配角不在場時完全不告訴說書人。"""
    return [cid for cid in state["npcs"] if not scen.characters[cid].get("minor")]


def layered(scen: Scenario, state: dict, full_cards_max: int) -> bool:
    """人物多時改用分層：系統 prompt 只放一行簡介，在場人物的完整人物卡放進每回合訊息。
    人物少時全部完整放在系統 prompt，內容穩定、prompt cache 命中率最高。"""
    return len(_main_npcs(scen, state)) > full_cards_max


def present_cards_text(scen: Scenario, state: dict, layer: bool) -> str:
    """每回合訊息裡的在場人物卡：分層時是所有在場人物，不分層時只有在場的配角（系統 prompt 沒有他們）。"""
    return "\n".join(card_text(scen, card(scen, state, c), age=state["npcs"][c].get("age"))
                     for c in present_npcs(state) if layer or scen.characters[c].get("minor"))


def sheet_text(scen: Scenario, h: dict, attrs: bool = True) -> str:
    """「魅力：出眾、體力：疲憊、琵琶：宗師、左手：受傷」：能力值與狀態的分級文字＋有值的技能。不給數字。"""
    parts = []
    groups = [("attrs", h), ("status", h["status"])] if attrs else [("status", h["status"])]
    for group, values in groups:
        for sid, sd in scen.sheet[group].items():
            if sd.get("hidden"):
                continue
            tier = scen.tier_label(group, sid, values[sid])
            if tier and not (is_tag(sd) and tier == (sd.get("init") or sd["options"][0]["name"])):
                parts.append(f"{sd.get('name', sid)}：{tier}")
    for sid in learned_skills(scen, h):
        sd = scen.skill_defs[sid]
        tier = scen.tier_label("skills", sid, h["skills"][sid])
        if tier and not sd.get("hidden"):
            parts.append(f"{sd.get('name', sid)}：{tier}")
    return "、".join(parts)


def _location_text(scen: Scenario, lid: str) -> str:
    """系統 prompt 的地點清單：「- 沈記茶肆（室內）：描述」＋自訂欄位。"""
    loc = scen.locations[lid]
    lines = [f"- {geo.place_label(scen, lid)}：{loc.get('desc', '')}"]
    values = loc.get("fields") or {}
    for f in scen.field_defs("location"):
        if values.get(f["id"]) and f.get("ai", True):
            lines.append(f"  {f['name']}：{values[f['id']]}")
    return "\n".join(lines)


def factions_text(scen: Scenario) -> str:
    """系統 prompt 的陣營說明與陣營之間的立場（世界固定的設定；人物屬於哪個陣營會變動，放在每回合訊息）。"""
    if not scen.factions:
        return ""
    lines = [f"- {f['name']}" + (f"：{f['desc']}" if f.get("desc") else "") for f in scen.factions.values()]
    pairs = []
    ids = list(scen.factions)
    for i, a in enumerate(ids):
        for b in ids[i + 1:]:
            ab, ba = relations.faction_stance(scen, a, b), relations.faction_stance(scen, b, a)
            na, nb = scen.factions[a]["name"], scen.factions[b]["name"]
            if ab == ba:
                if ab != "中立":
                    pairs.append(f"{na}與{nb}：{ab}")
            else:
                pairs.append(f"{na}對{nb}：{ab}；{nb}對{na}：{ba}")
    return "\n".join(lines) + (f"\n陣營關係（沒列出的是中立）：{'；'.join(pairs)}" if pairs else "")


def locations_layered(scen: Scenario, full_locations_max: int) -> bool:
    """地點多時分層：系統 prompt 只放一行名稱清單（整局不變），目前地點與相鄰地點的完整描述放每回合訊息。"""
    return len(scen.locations) > full_locations_max


def nearby_text(scen: Scenario, state: dict) -> str:
    """每回合訊息的【附近地點】：目前地點＋走得到的地點的完整描述（地點分層時）。"""
    here = state["location"]
    ids = [here] + [lid for lid in geo.open_exits(scen, state, build_ctx(scen, state)) if lid != here] \
        if geo.has_map(scen) else [here]
    return "\n".join(_location_text(scen, lid) for lid in ids if lid in scen.locations)


def build_narrator_system(scen: Scenario, state: dict, layer: bool = False,
                          loc_layer: bool = False) -> str:
    m = scen.meta
    pname = state["player"]["name"]
    pcard = card(scen, state, state["player"]["id"])
    orig = scen.characters[state["player"]["id"]].get("name", "")
    renamed = (f"\n  （這一局主角改名為「{pname}」：其他人物資料、開場白與設定裡提到的「{orig}」就是主角，"
               f"敘事一律稱「{pname}」）" if orig and orig != pname else "")
    main = _main_npcs(scen, state)
    if layer:
        chars = [brief_text(scen, card(scen, state, cid), state["npcs"][cid].get("age")) for cid in main]
        chars.append("（在場人物的完整資料見每回合的【在場人物資料】）")
    else:
        chars = [card_text(scen, card(scen, state, cid), age=state["npcs"][cid].get("age")) for cid in main]
    if loc_layer:
        locs = "、".join(geo.place_label(scen, lid) for lid in scen.locations) + \
            "\n（目前地點與附近地點的詳細描述見每回合的【附近地點】）"
    else:
        locs = "\n".join(_location_text(scen, lid) for lid in scen.locations)
    leg = state.get("legacy") or {}
    left = leg.get("left_behind") or []
    left = (f"\n上一章同行的{'、'.join(left)}沒有和主角一起踏上這一章的旅程（若被問起，自然交代他們的去向）"
            if left else "")
    prev = (f"【前情提要（上一章「{leg.get('chapter') or '前一章'}」）】\n{leg['summary']}{left}\n\n"
            if leg.get("summary") or left else "")   # 整局不變，放在系統 Prompt 不影響快取
    fac = factions_text(scen)
    fac = f"【陣營】\n{fac}\n\n" if fac else ""
    ns = narration_settings(scen, state)
    person = {"second": f"以第二人稱敘事，用「你」稱呼主角（{pname}），不要寫出主角的名字。",
              "first": f"以第一人稱敘事，由主角（{pname}）用「我」自述，敘述裡不要寫出主角的名字，也不要用「你」稱呼主角。",
              }.get(ns["person"], f"以第三人稱敘事，主角稱為「{pname}」。")
    person += ("採全知視角：可以寫出旁人的心思與主角不知道的動靜，但主角本人只知道他親眼所見、親耳所聞的事。"
               if ns["view"] == "omniscient" else
               "採限知視角：只寫主角看得到、聽得到、感覺得到的事，其他人的心思只能從言行神態推測。")
    length = f"{ns['length']['min']}～{ns['length']['max']}"
    extra = "".join(f"\n{10 + i}. {r.strip()}" for i, r in enumerate(ns["rules"]))
    import game_create as create   # 世界允許 AI 新增的類別（整局不變，放在系統 Prompt 不影響快取）
    can = [k for k in ("character", "item", "location") if create.settings(scen, k)["enabled"]]
    new_things = "、".join(create.KIND_LABEL[k] for k in can)
    rule2_new = (f"但可以讓新的{new_things}自然登場，並給它一個名字；新出現的東西主角還沒有拿到，新的地點主角也還沒去過。"
                 if can else "")
    rule4_who = ("已經登場的人物只有「在場人物」能出現與說話（可以讓名單以外的新路人登場）"
                 if "character" in can else "只有「在場人物」能出現與說話")
    return f"""你是一位說書人，以「{ns['style'] or NARRATION_DEFAULTS['style']}」講述一個互動故事。玩家扮演主角{pname}。

【世界觀】
{m['setting']}

{prev}【主角】
{card_text(scen, pcard, pname, state["player"].get("age"))}{renamed}

【登場人物】
{chr(10).join(chars) or "（除了主角沒有其他人物）"}

【地點】
{locs}

{fac}【寫作規則】
1. {person}
2. 每回合的「本回合裁定」是遊戲系統已經決定的結果，必須如實呈現：不可改變成敗，也不可自行添加裁定以外的實質進展（例如關係突破、主角得到財物、新的秘密）；取得物品、移動、關係進展只以裁定為準，{rule2_new}失敗要寫在出錯的那一瞬間並交代後果；不合理的行動就寫出嘗試與失敗。
3. 嚴禁寫出任何數字分數或系統用語（好感度、信任值、檢定、骰子、成功、失敗等字眼），人物態度只能透過神態、語氣與行為表現。時間用天色、鐘聲、飢餓等感官呈現，不寫幾點幾分。
4. 人物的態度要符合「人物現況」，但表現方式以人物的性格為準；情緒激動時可以打破平常的說話方式，不要重複同一句口頭禪。主角問話時，對方依人物卡與自己知道的事給出具體的回答（可以有所保留或說謊，但不要把問題原樣拋回給主角）；語氣照人物卡的描述。人物外貌只寫人物卡寫到的特徵，卡上沒寫的眼睛、髮色等不要自己添加，也不要把別人的外貌套到他身上。{rule4_who}；玩家若找不在場的人，就寫主角沒見到對方（可以從旁人或環境得知對方去向）。
5. 時間與地點以「目前情境」為準。主角只有在裁定中出現「來到了某地」時才會移動，否則整回合都留在目前地點，不可自行走去別處。「前情摘要」與「大事記」是已經發生的事，敘事不可與之矛盾；「相關設定」是背景資料，自然融入即可，不要整段照抄。
6. 接著上一段的結尾寫下去：不重新進場、不回顧之前的經過，也不要複述玩家輸入，而是把它改寫成故事。
7. 主角的言行以玩家輸入為準：不替主角做玩家沒寫的後續動作或重要決定，也不要讓主角說太多話。主角不知道還沒得知的秘密，最多只能推測。
8. 每回合約 {length} 字，以人物台詞（用「」）與動作神態為主；結尾停在玩家可以介入的時刻，並寫出對方的初步反應；不要直接問玩家接下來要做什麼（例如「你打算如何行動？」）。
9. 只輸出故事正文，不要標題、不要列點、不要任何說明或後記。{extra}"""


def _faction_part(scen: Scenario, state: dict, cid: str) -> str:
    """「陣營：精靈；對亞瑟：盟友」（世界沒有陣營、或兩人都沒有陣營時是空字串）。"""
    if not scen.factions:
        return ""
    names = relations.faction_names(scen, relations.factions_of(state, cid))
    pid = state["player"]["id"]
    st, torn = relations.stance_detail(scen, state, cid, pid)
    parts = ([f"陣營：{names}"] if names else []) + (
        [f"對{state['player']['name']}：{st}" + (f"（{relations.CONFLICTED}）" if torn else "")]
        if names and relations.factions_of(state, pid) else [])
    return "；".join(parts)


def _npc_status_line(scen: Scenario, state: dict, cid: str) -> str:
    """在場人物現況：所屬陣營與對主角的立場、對主角的關係、狀態與技能（配角不給數值）。"""
    npc = state["npcs"][cid]
    parts = []
    if fac := _faction_part(scen, state, cid):
        parts.append(fac)
    if not scen.characters[cid].get("minor"):
        desc = relations.describe(scen, state, cid, state["player"]["id"])
        if desc:
            parts.append(f"對{state['player']['name']}的{desc}")
        if sheet := sheet_text(scen, npc, attrs=False):
            parts.append(sheet)
    return npc["name"] + (f"（{'；'.join(parts)}）" if parts else "")


def build_turn_message(scen: Scenario, state: dict, player_input: str, result: dict,
                       chronicle: str = "", lore: str = "", cards: str = "",
                       absent_only: set[str] | None = None, foreshadow: str = "", nearby: str = "",
                       corrections: list[str] | None = None, last_said: str = "", novel: tuple[str, str] = ("", "")) -> str:
    """last_said：這回合對象上次對主角說的話（last_words），讓人物接著說下去、不忘記也不重複。
    cards：分層時在場人物的完整人物卡。absent_only：容量不足時只列這些不在場人物（None 表示全部）。
    foreshadow：可以暗示、不可說破的方向與未解伏筆（foreshadow_text）。
    corrections：節檢查找到前面故事和系統狀態對不上的地方（corrections_of），提醒說書人以系統狀態為準。
    novel：小說系統的 (幕後區塊, 本回合提醒)（novel_text；沒有 AI 時不用）。"""
    """本回合的 user 訊息：情境＋大事記＋相關設定（關鍵字）＋玩家輸入＋系統裁定（resolve 之後的狀態）。
    會變動的內容都放在 prompt 尾端，前面的系統設定與歷史才能命中 prompt cache。"""
    if result.get("builtin") == "other":
        here = scen.locations[state["location"]]["name"]
        ai = result.get("verdict")
        judged = (f"AI 裁定：{ai['outcome']}" + (f"——{ai['why']}" if ai.get("why") else "")
                  + "。照這個結果寫出嘗試的經過與對方的反應" if ai else "系統未做判定")
        verdict = (f"- 行動：其他（{judged}。依玩家輸入自然推展，但不可產生任何實質進展："
                   f"主角整回合留在{here}，玩家想去別處時只寫到動身前或剛起步就停下，絕不寫抵達或已在別處；只能拿出「主角隨身物品」裡有的東西，玩家提到身上沒有的物品時，寫主角發現身上沒有；"
                   "想做的事需要系統判定才算數時（逃離戰鬥、送禮、交易），只寫出嘗試與對方的反應）")
    else:
        target = f" → {result['target_name']}" if result.get("target_name") else ""
        used = f"（使用：{result['item_name']}）" if result.get("item_name") else ""
        oc = result.get("check") and OUTCOME_TEXT[result["check"]["outcome"]]
        verdict = f"- 行動：{result['action_name']}{target}{used}" + (f"｜結果：{oc}" if oc else "")
    facts = "\n".join(f"- {f}" for f in result["facts"])

    present = present_npcs(state)
    who = "；".join(_npc_status_line(scen, state, c) for c in present) or "無（除主角外沒有登場人物在此）"
    party = "、".join(state["npcs"][c]["name"] for c in state.get("party", []) if c in state["npcs"])
    pfac = relations.faction_names(scen, relations.factions_of(state, state["player"]["id"]))
    absent, dead = [], []
    for cid, npc in state["npcs"].items():
        if not npc.get("alive", True):
            dead.append(npc["name"])
            continue
        if scen.characters[cid].get("minor"):
            continue
        if cid not in present and (absent_only is None or cid in absent_only):
            loc = scen.locations.get(npc["location"])
            ident = _identity(scen, state, cid)
            where = f"在{loc['name']}" if loc else "不在附近"
            absent.append(f"{npc['name']}（{ident + '，' if ident else ''}{where}）")
    between = relations.scene_lines(scen, state, present)
    crowd = _crowd_hint(scen, state, present, between)
    exits = ""
    if geo.has_map(scen):
        here = state["location"]
        exits = "、".join(
            scen.locations[to]["name"] + (f"（{d}）" if (d := geo.exit_info(scen, here, to).get("desc")) else "")
            for to in geo.open_exits(scen, state, build_ctx(scen, state)))
    ptiers = sheet_text(scen, state["player"])
    ctx = build_ctx(scen, state)
    things = "、".join(o["name"] + (f"（{o['desc']}）" if o.get("desc") else "")
                       for oid in geo.visible_objects(scen, state, ctx) for o in [scen.objects[oid][1]])
    focus = "、".join(state["npcs"][c]["name"] for c in state.get("focus", []) if c in state["npcs"])
    mode = mode_name(scen, state)
    battle = combat.situation_text(scen, state)
    return (
        f"【目前情境】{time_text(scen, state)}，{geo.place_label(scen, state['location'])}\n"
        + environment_text(scen, state)
        + (f"【附近地點】\n{nearby}\n" if nearby else "")
        + (f"【從這裡可前往】{exits}\n" if exits else "")
        + (f"【這裡看得到的東西】{things}\n" if things else "")
        + f"【在場人物現況】{who}\n"
        + (f"【主角還不認識的人】{strangers}\n" if (strangers := strangers_text(scen, state, present)) else "")
        + (f"【同行】{party}（跟著主角一起行動）\n" if party else "")
        + (f"【主角正在交談的對象】{focus}\n" if focus else "")
        + (f"【目前的局面】{mode}（直到裁定寫出「結束了」為止都在這個局面中）\n" if mode else "")
        + (f"【戰況】{battle}\n" if battle else "")
        + (f"【在場人物資料】\n{cards}\n" if cards else "")
        + (f"【在場人物之間的關係】{'；'.join(between)}\n" if between else "")
        + (f"【同場提示】{crowd}\n" if crowd else "")
        + (f"【不在場（不可出現）】{'、'.join(absent)}\n" if absent else "")
        + (f"【已經過世（不可出現，只能被提起）】{'、'.join(dead)}\n" if dead else "")
        + (f"【主角陣營】{pfac}\n" if pfac else "")
        + (f"【主角狀態】{ptiers}\n" if ptiers else "")
        + (f"【主角隨身物品】{held}\n" if (held := items.held_text(scen, state)) else "")
        + (f"【在場人物身上的東西】{others}（買賣、交換照這些寫；價值是參考價）\n"
           if transfer.enabled(scen) and (others := transfer.holdings_text(scen, state, with_player=False)) else "")
        + (f"【進行中的任務】{qs}\n" if (qs := quests.narrator_text(scen, state)) else "")
        + (f"【會隨劇情變化的數值】{adj}（系統會依你寫的劇情調整，人物的反應要寫出起伏與原因）\n"
           if (adj := adjust.narrator_note(scen)) else "")
        + (f"\n【重要經歷（大事記）】\n{chronicle}\n" if chronicle else "")
        + (f"\n【相關設定】\n{lore}\n" if lore else "")
        + (f"\n【可以暗示、不可說破的方向】\n{foreshadow}\n" if foreshadow else "")
        + (f"\n【故事的幕後（不可說破）】\n{novel[0]}\n" if novel[0] else "")
        + ("\n【更正（以系統狀態為準）】前面的故事有這些地方和系統狀態對不上，之後照上面的情境與隨身物品寫，不要沿用：\n"
           + "\n".join(f"- {c}" for c in corrections) + "\n" if corrections else "")
        + (f"\n{last_said}\n" if last_said else "")
        + f"\n【玩家輸入】{player_input}\n\n"
        f"【本回合裁定（必須遵守）】\n{verdict}\n{facts}\n\n"
        + (f"【本回合的安排】\n{novel[1]}\n\n" if novel[1] and not result.get("ending") else "")
        + (_ending_instruction(result["ending"]) if result.get("ending") else _continue_instruction(scen, state))
    )


def _continue_instruction(scen: Scenario, state: dict) -> str:
    """每回合 user 訊息的最後一句：字數與時間緊貼在模型開始寫之前再提醒一次（只寫在系統 Prompt 的寫作規則裡，
    0.7.1 實測小模型常寫超過上限，也會照玩家說的「休息到晚上」自己把時間寫到深夜）。"""
    n = narration_settings(scen, state)["length"]
    return (f"請接續故事，約 {n['min']}～{n['max']} 字，寫到字數就收尾，不要超過 {n['max']} 字。"
            f"此刻是{time_text(scen, state)}：時間只推進到這裡，"
            "玩家想跳過的時間若沒有出現在裁定裡就還沒過去，天色與作息照此刻描寫。"
            "結尾留下一個還沒解開的疑問、動靜或抉擇，讓人想知道接下來會怎樣。")


def environment_text(scen: Scenario, state: dict) -> str:
    """季節、天氣與這個時段的地點描述（每回合變動，放在 user 訊息）。室內只能從窗外、雨聲感知天氣。"""
    out = ""
    season = season_info(scen, state)
    weather = current_weather(scen, state)
    loc = scen.locations[state["location"]]
    if season["name"] or weather:
        parts = []
        if season["name"]:
            parts.append(f"季節：{season['name']}" + (f"（{season['desc']}）" if season["desc"] else ""))
        if weather:
            parts.append(f"天氣：{weather}" + ("（主角在室內，只能從窗外、聲響等感知天氣）" if loc.get("indoor") else ""))
        out += f"【季節與天氣】{'；'.join(parts)}\n"
    cal, day = scen.calendar, state["time"]["day"]
    h = cal.holiday(day)
    if cal.week or h:   # 星期與假日（0.14.1）
        parts = [x for x in (cal.weekday(day), "休息日" if cal.is_rest(day) else ("平日" if cal.week else "")) if x]
        if h:
            parts.append(f"{h['name']}" + (f"（{h['desc']}）" if h["desc"] else ""))
        out += f"【今天】{'・'.join(parts)}\n"
    c = cal.clock(state["time"]["slot"], state["time"].get("tick", 0))
    if c:   # 時段有開始時刻（0.15.0）：給說書人確切的鐘點，避免寫錯早晚
        out += f"【時刻】{c[0]:02d}:{c[1]:02d}（24 小時制）\n"
    sdesc = (loc.get("slot_desc") or {}).get(slot_name(scen, state))
    if sdesc:
        out += f"【此刻的{loc['name']}】{sdesc}（這個時段以此為準，取代地點清單裡的描述）\n"
    return out


def _ending_instruction(ending: dict) -> str:
    return (f"【故事結局：{ending['name']}】\n{ending.get('text', '')}\n\n"
            "這是故事的最後一回合。請先寫出本回合的經過，再順勢寫下結局：收束主角與主要人物的命運，"
            "可以比平常長一些（約 300～600 字），結尾不再留下懸念，也不要等待主角回應。")


def build_narrator_messages(scen: Scenario, state: dict, window: list[dict],
                            summary: str, turn_message: str, layer: bool = False,
                            loc_layer: bool = False) -> list[dict]:
    """window：以原文送出的回合 [{turn, input, narration}]。window[0] 為開場白時從故事開頭送起；
    否則把前情摘要併入第一則 user 訊息。過去回合只保留玩家輸入與正文以節省 context。"""
    msgs = [{"role": "system", "content": build_narrator_system(scen, state, layer, loc_layer)}]
    for i, h in enumerate(window):
        if h.get("turn", 0) == 0 and not h.get("input"):
            user = "（故事開始）"
        else:
            user = f"【玩家輸入】{h['input']}"
            if i == 0 and summary:
                user = f"【前情摘要】\n{summary}\n\n" + user
        msgs.append({"role": "user", "content": user})
        msgs.append({"role": "assistant", "content": h["narration"]})
    if not window and summary:  # 理論上不會發生：視窗至少保留 1 回合
        turn_message = f"【前情摘要】\n{summary}\n\n" + turn_message
    msgs.append({"role": "user", "content": turn_message})
    return msgs


# === 無 AI 模式 ===

def plain_narration(scen: Scenario, state: dict, result: dict) -> str:
    """無 AI 模式的敘事：一行行動與結果，接著把裁定的事實排成一段（結局回合再接上結局文字）。"""
    if result.get("builtin") == "other":
        head = "（沒有選擇行動，時間靜靜流過。）"
    else:
        target = f"——{result['target_name']}" if result.get("target_name") else ""
        used = f"（使用{result['item_name']}）" if result.get("item_name") else ""
        oc = result.get("check") and OUTCOME_TEXT[result["check"]["outcome"]]
        head = f"〔{result['action_name']}{target}{used}" + (f"：{oc}" if oc else "") + "〕"
    facts = [str(f).strip().rstrip("。．.") for f in result.get("facts", []) if str(f).strip()]
    body = "。".join(facts) + "。" if facts else "什麼事也沒有發生。"
    text = f"{head}\n{body}"
    if result.get("ending"):
        text += f"\n\n【{result['ending']['name']}】\n{result['ending'].get('text', '')}".rstrip()
    return text


# === 懸念與伏筆、旁人反應 ===

def _intent_identity(scen: Scenario, state: dict, cid: str) -> str:
    """意圖解析的人物身分：不認識的人加上玩家看到的稱呼（0.15.0），玩家輸入「蒙面人」時才對得上。"""
    ident = _identity(scen, state, cid)
    if relations.is_known(scen, state, cid):
        return ident
    return "、".join(x for x in (f"玩家稱他「{relations.alias_of(scen, state, cid)}」", ident) if x)


def strangers_text(scen: Scenario, state: dict, present: list[str]) -> str:
    """【主角還不認識的人】（0.15.0）：真名＝稱呼，提醒說書人用稱呼或外貌指稱，對方自報姓名前不寫出真名。"""
    out = [f"{state['npcs'][c]['name']}＝「{relations.alias_of(scen, state, c)}」"
           for c in present if not relations.is_known(scen, state, c)]
    return ("、".join(out) + "（主角還不知道他們的名字：文中用稱呼或外貌指稱；"
            "只有對方自我介紹、或被別人叫出名字時才寫出真名）") if out else ""


def _identity(scen: Scenario, state: dict, cid: str) -> str:
    """人物的身分：簡介的第一個短句（「酒館老闆」）。不在場人物列給說書人，避免編出同名的別人；
    在場人物列給意圖解析，玩家用身分稱呼（「鐵匠」「村長」）時才對得上人。"""
    c = card(scen, state, cid)
    brief = str(c.get("brief") or "").strip()
    if not brief:
        return ""
    first = re.split(r"[，。,；;、]", brief, maxsplit=1)[0]
    return first[:14]


def _crowd_hint(scen: Scenario, state: dict, present: list[str], between: list[str]) -> str:
    """兩人以上同場、彼此有關係或陣營敵對時，提醒說書人讓旁人搭腔或有所反應。"""
    if len(present) < 2:
        return ""
    hostile = []
    if scen.factions:
        for i, a in enumerate(present):
            for b in present[i + 1:]:
                st, _ = relations.stance_detail(scen, state, a, b)
                if st == "敵對":
                    hostile.append(f"{state['npcs'][a]['name']}與{state['npcs'][b]['name']}")
    if not between and not hostile:
        return ""
    return ("在場的其他人不是背景：依彼此的關係讓他們搭腔、插話、吃醋或互相提防"
            + (f"（{'、'.join(hostile)}立場敵對）" if hostile else "") + "，但不要搶走主角的主導。")


def foreshadow_text(scen: Scenario, state: dict, hints: list[dict]) -> str:
    """每回合訊息尾端的方向：最接近觸發的事件 hint、進行中任務的下一步。只能暗示、不可說破。
    （伏筆在 novel_text 的伏筆池，0.13.0 起不再放在節摘要。）"""
    import game_quests as qmod
    lines = [f"- {h['hint']}" for h in hints[:2]]
    for q in scen.quests:
        st = state.get("quests", {}).get(q["id"])
        if st and st["status"] == "active" and st["stage"] + 1 < len(q["stages"]):
            lines.append(f"- 任務「{q['name']}」之後要：{qmod.stage_text(scen, state, q['stages'][st['stage'] + 1])}")
    return "\n".join(lines)


def build_backstage_request(scen: Scenario, state: dict, cid: str, last_narration: str) -> list[dict]:
    """全知視角的幕後場景（0.13.0）：主角不在場時，某個人物在他所在的地方做什麼（60～120 字）。"""
    import game_hooks as hooks
    ns = narration_settings(scen, state)
    npc = state["npcs"][cid]
    loc = scen.locations.get(npc.get("location"), {})
    ag = agenda_of(scen, state, cid) or {}
    motive = "；".join(f"{lab}{ag[k]}" for k, lab in (("want", "想要"), ("hide", "隱瞞"), ("next", "接下來會")) if ag.get(k))
    pool = "\n".join(f"- {h['text']}" for h in hooks.active(state)) or "（無）"
    system = (f"你是說書人，以「{ns['style']}」寫一段主角不在場的幕後場景，只輸出正文。\n"
              f"1. 60～120 字，第三人稱，主角（{state['player']['name']}）不出現。\n"
              f"2. 只寫{npc['name']}在{loc.get('name', '某處')}的言行與神情，暗示他的動機或秘密，但不要說破。\n"
              "3. 不可寫出改變局勢的結果（有人死亡、取得或失去重要物品、離開這個地方）。\n"
              "4. 不要標題、不要說明、不要問讀者問題。")
    user = (f"【世界觀】{scen.world.get('setting', '')[:300]}\n"
            f"【人物】{brief_text(scen, card(scen, state, cid), npc.get('age'))}\n"
            + (f"【動機】{motive}\n" if motive else "")
            + f"【此刻】{time_text(scen, state)}，{loc.get('name', '')}：{loc.get('desc', '')[:120]}\n"
            f"【故事裡的伏筆】\n{pool}\n"
            f"【主角那邊剛發生的事】{last_narration[-300:]}")
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def agenda_of(scen: Scenario, state: dict, cid: str) -> dict | None:
    """人物的動機：人物卡寫的優先，否則用 AI 補上的（state["agendas"]）。"""
    card = scen.characters.get(cid, {}).get("agenda")
    return card if card else state.get("agendas", {}).get(cid)


def novel_text(scen: Scenario, state: dict, pick: dict | None = None) -> tuple[str, str]:
    """小說系統給說書人的兩段（0.13.0）：(幕後區塊, 本回合提醒)。
    幕後區塊：劇情骨架、伏筆池、在場人物的動機；本回合提醒：導演安排的突發狀況、最舊的逾期伏筆（接在裁定後面，小模型比較會照做）。"""
    import game_director as director
    import game_hooks as hooks
    import game_skeleton as skeleton
    parts = []
    if (sk := skeleton.render(state)):
        parts.append(f"〔劇情骨架〕\n{sk}")
    parts.append(f"〔伏筆池〕（推進或揭曉時寫得具體；預定轉折的真相只在揭曉時寫出）\n{hooks.render_pool(state)}")
    lines = []
    for cid in present_npcs(state):
        ag = agenda_of(scen, state, cid)
        if ag:
            bits = [f"想要{ag['want']}" if ag.get("want") else "", f"隱瞞{ag['hide']}" if ag.get("hide") else "",
                    f"接下來會{ag['next']}" if ag.get("next") else ""]
            lines.append(f"- {state['npcs'][cid]['name']}：" + "；".join(b for b in bits if b))
    if lines:
        parts.append("〔在場人物的動機〕（讓他們依動機主動行事，隱瞞的事不要直接說出）\n" + "\n".join(lines))
    remind = [x for x in (director.instruction(pick), hooks.overdue_reminder(state)) if x]
    return "\n".join(parts), "\n".join(remind)


_SENTENCE_END = "。！？!?…」』）～—"


def trim_to_sentence(text: str, keep: float = 0.6) -> str:
    """寫到 max_tokens 被截斷時，收在最後一個完整的句子（剩下的少於 keep 時不截，保留原文）。"""
    t = text.rstrip()
    if not t or t[-1] in _SENTENCE_END:
        return text
    cut = max(t.rfind(ch) for ch in _SENTENCE_END)
    if cut < 0 or cut + 1 < len(t) * keep:
        return text
    return t[:cut + 1]


# === 輸出後處理（0.11.2）===
# 小模型偶爾吐出別種文字、模板殘片、夾在中文裡的英文單字，或在第三人稱敘事的結尾直接問玩家。
# 這些不影響裁定，只清掉明顯不屬於故事的片段；世界設定本身用到的文字（例如韓文人名、英文術語）保留。

_FOREIGN = re.compile(r"[Ѐ-ӿ֐-ۿऀ-෿฀-๿ᄀ-ᇿ가-힯]+")
_JUNK = re.compile(r"<\|[^|]*\|>|[{}<>_\|^~`]{2,}")
_LATIN_WORD = re.compile(r"(?<=[一-鿿，。、])[a-z]{3,}(?=[一-鿿，。、])")
_ASK_TAIL = re.compile(r"(你|妳|您)[^。！？\n]{0,30}[？?]|接下來[^。！？\n]{0,20}[？?]|如何行動|怎麼做[？?]")
_TAIL_START = "。！!…」』\n"


def clean_narration(text: str, world_text: str = "") -> str:
    """清掉亂碼與結尾問玩家的句子。world_text：世界設定的文字（系統 Prompt），裡面出現過的文字不當成亂碼。"""
    out = text
    if not _FOREIGN.search(world_text):
        out = _FOREIGN.sub("", out)
    out = _JUNK.sub("", out)
    low = world_text.lower()
    out = _LATIN_WORD.sub(lambda m: m.group(0) if m.group(0) in low else "", out)
    return drop_ask_tail(out)


def drop_ask_tail(text: str, keep: float = 0.6) -> str:
    """結尾那一句在引號外、直接問玩家（「你打算怎麼做？」）時拿掉；拿掉後剩下不到 keep 就保留原文。"""
    t = text.rstrip()
    if not t.endswith(("？", "?")):
        return text
    start = max(t.rfind(ch, 0, len(t) - 1) for ch in _TAIL_START) + 1
    tail = t[start:]
    if "「" in tail or "」" in tail or "『" in tail or not _ASK_TAIL.search(tail) or start < len(t) * keep:
        return text
    return t[:start].rstrip()


_QUOTE = re.compile(r"「([^「」]{2,})」")


def last_words(turns: list[dict], cid: str, name: str, scan: int = 30) -> tuple[int, str] | None:
    """這位人物最近一次在故事裡說的話（回合編號, 台詞）：引號前 24 字內出現人物名字才算是他說的。
    從回合紀錄取出，不另外存檔；找不到時是 None。"""
    for rec in reversed(turns[-scan:]):
        text = rec.get("narration") or ""
        if name not in text:
            continue
        found, prev = None, 0
        for m in _QUOTE.finditer(text):
            lead = text[max(prev, m.start() - 24):m.start()]
            if name in lead:
                found = m.group(1)
            prev = m.end()
        if found:
            said = found if len(found) <= 60 else found[:60] + "……"
            return rec.get("turn", 0), said
    return None


def last_said_text(turns: list[dict], state: dict, target: str) -> str:
    """這回合以人物為對象時，提醒說書人對方上次說過的話（放在每回合訊息尾端；找不到就是空字串）。"""
    kind, _, cid = (target or "").partition(":")
    if kind != "npc" or cid not in state["npcs"]:
        return ""
    name = state["npcs"][cid]["name"]
    found = last_words(turns, cid, name)
    if not found:
        return ""
    return (f"【{name}上次說過的話】「{found[1]}」——這回合接著往下說：記得自己說過什麼，"
            "不要原句重複，被問到時依人物卡與知道的事給出具體回答，不要把問題拋回給主角。")
