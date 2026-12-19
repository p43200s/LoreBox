"""自創主角與人物卡。

自創主角用保留的 id `$custom`（不是識別字，世界裡的人物不可能用到）：
- 從空白人物卡開始：文字欄位（名稱、性別、年齡、生日、簡介、描述）由玩家填，數值用 sheet 的 init；
  起始地點、物品與開場白用劇本的 start 與 opening。
- 人物卡存在 state["custom_card"]，由 game_create.sync 疊到記憶體裡的 Scenario（世界檔不動）。
- 初始關係只套用 `*`／`$player` 萬用規則；寫了 for 的行動與結局維持限定原主角；原本的可選主角全部以 NPC 身分出現。

人物卡檔案（data/cards/<名稱>.json）：
    {"version": 1, "world": 世界 id, "sheet": 數值表簽章, "card": {文字欄位..., "attrs", "skills", "status"}}
匯入時只帶名稱與文字欄位；sheet 簽章和目前世界相同時才帶數值。
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
import time
from pathlib import Path

from game_scenario import Scenario, _check_stats, check_keys

CUSTOM_ID = "$custom"
CARD_VERSION = 1
TEXT_KEYS = ("name", "gender", "age", "birthday", "brief", "desc")
STAT_KEYS = ("attrs", "skills", "status")
CARD_KEYS = TEXT_KEYS + STAT_KEYS
FILE_KEYS = ("version", "world", "sheet", "card", "time")
NAME_MAX = 20


def is_custom(pid: str) -> bool:
    return pid == CUSTOM_ID


def blank_card(scen: Scenario) -> dict:
    """空白人物卡：文字欄位留空（描述欄位依 world.json 的 sheet.desc），數值不寫＝用 init。"""
    return {"name": "", "gender": "", "brief": "", "desc": {f["id"]: "" for f in scen.desc_defs}}


def sheet_signature(scen: Scenario) -> str:
    """數值表簽章：能力值、技能、狀態的定義完全相同時才相同（決定匯入時要不要帶數值）。"""
    raw = json.dumps({g: scen.sheet.get(g, {}) for g in STAT_KEYS}, ensure_ascii=False, sort_keys=True)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def validate_card(scen: Scenario, card) -> list[str]:
    """自創主角人物卡的錯誤（空清單＝可以用）。"""
    e: list[str] = []
    who = "自創主角"
    if not isinstance(card, dict):
        return [f"{who}的人物卡必須是物件"]
    check_keys(card, CARD_KEYS, who, e)
    name = card.get("name")
    if not isinstance(name, str) or not name.strip():
        e.append(f"{who}：請填寫名字")
    elif len(name.strip()) > NAME_MAX:
        e.append(f"{who}：名字最多 {NAME_MAX} 個字")
    for k in ("gender", "brief"):
        if k in card and not isinstance(card[k], str):
            e.append(f"{who}：{k} 必須是文字")
    if "age" in card and not (isinstance(card["age"], int) and not isinstance(card["age"], bool) and card["age"] >= 0):
        e.append(f"{who}：age 必須是非負整數")
    try:
        scen.calendar.validate_birthday(card.get("birthday"), who, e)
    except (TypeError, ValueError):
        e.append(f"{who}：birthday 必須是 [月, 日] 或一年中的第幾天")
    desc = card.get("desc")
    if desc is not None:
        ids = {f["id"] for f in scen.desc_defs}
        if not isinstance(desc, dict):
            e.append(f"{who}：desc 必須是 {{欄位: 文字}}")
        else:
            for k, v in desc.items():
                if k not in ids:
                    e.append(f"{who}：描述「{k}」未在 world.json 的 sheet.desc 中定義")
                elif not isinstance(v, str):
                    e.append(f"{who}：描述「{k}」必須是文字")
    _check_stats(scen, card, who, e)
    return e


def prepare(scen: Scenario, card) -> dict:
    """開新局用：檢查並整理（去掉空白文字欄位、名字去頭尾空白）。有錯時丟出 ValueError。"""
    errors = validate_card(scen, card)
    if errors:
        raise ValueError("；".join(errors))
    out = copy.deepcopy({k: v for k, v in card.items() if k in CARD_KEYS})
    out["name"] = out["name"].strip()
    for k in ("gender", "brief"):
        if isinstance(out.get(k), str) and not out[k].strip():
            del out[k]
    if isinstance(out.get("desc"), dict):
        out["desc"] = {k: v for k, v in out["desc"].items() if v.strip()}
        if not out["desc"]:
            del out["desc"]
    for g in STAT_KEYS:
        if g in out and not out[g]:
            del out[g]
    return out


def current_card(scen: Scenario, state: dict, cid: str = "") -> dict:
    """目前主角（或人物 cid，0.15.0）的完整人物卡：文字欄位（含玩家這一局改過的簡介、描述）加上目前的數值。
    自創主角、原主角、世界的人物、AI 或玩家新增的人物都可以匯出。"""
    from game_state import card as card_with_overrides
    if cid and cid != state["player"]["id"]:
        if cid not in state["npcs"] or cid not in scen.characters:
            raise ValueError(f"沒有「{cid}」這個人物")
        p = state["npcs"][cid]
    else:
        p = state["player"]
    base = card_with_overrides(scen, state, cid or p["id"])
    out = {k: copy.deepcopy(base[k]) for k in TEXT_KEYS if k in base}
    out["name"] = (p.get("name") if p is state["player"] else "") or base.get("name", "")
    out["attrs"] = {k: p[k] for k in scen.sheet["attrs"] if k in p}
    out["skills"] = dict(p.get("skills", {}))
    out["status"] = dict(p.get("status", {}))
    return out


# === 人物卡檔案 ===

def _file_name(name: str) -> str:
    return re.sub(r'[\\/:*?"<>|\s]+', "_", name).strip("_.") or "card"


def export_card(scen: Scenario, state: dict, folder: Path, name: str = "", cid: str = "") -> Path:
    """把目前主角（或人物 cid）存成 data/cards/<名稱>.json；同名檔案已存在時加上 -2、-3…（不覆蓋）。"""
    return write_card(scen, current_card(scen, state, cid), folder, name)


def card_of_character(data: dict) -> dict:
    """世界的人物檔 → 人物卡內容（工坊的「匯出人物卡」，0.14.0）：只取人物卡的欄位。"""
    return {k: copy.deepcopy(data[k]) for k in CARD_KEYS if k in data}


def write_card(scen: Scenario, card: dict, folder: Path, name: str = "") -> Path:
    data = {"version": CARD_VERSION, "world": scen.world_id, "sheet": sheet_signature(scen), "card": card,
            "time": time.strftime("%Y-%m-%d %H:%M")}
    folder.mkdir(parents=True, exist_ok=True)
    base = _file_name(name or card.get("name") or "card")
    path, n = folder / f"{base}.json", 2
    while path.exists():
        path, n = folder / f"{base}-{n}.json", n + 1
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return path


def read_card_file(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict) or not isinstance(data.get("card"), dict):
        raise ValueError("不是人物卡檔案")
    return data


def list_cards(folder: Path) -> list[dict]:
    """data/cards 裡的人物卡：[{file, name, world, brief, time}]，新的在前；讀不了的跳過。"""
    out = []
    if not folder.is_dir():
        return out
    for p in sorted(folder.glob("*.json"), key=lambda x: x.stat().st_mtime, reverse=True):
        try:
            data = read_card_file(p)
        except (OSError, ValueError):
            continue
        c = data["card"]
        out.append({"file": p.name, "name": str(c.get("name", "")), "world": str(data.get("world", "")),
                    "brief": str(c.get("brief", "")), "time": str(data.get("time", ""))})
    return out


def import_card(scen: Scenario, data: dict) -> tuple[dict, list[str]]:
    """把人物卡檔案的內容轉成這個世界的自創主角人物卡：回傳 (人物卡, 說明)。
    只帶名稱與文字欄位；sheet 簽章相同時才帶數值。這個世界沒有的描述欄位、不合曆法的生日會拿掉並說明。"""
    src = data.get("card") or {}
    notes: list[str] = []
    card: dict = {"name": str(src.get("name", "")).strip()}
    for k in ("gender", "brief"):
        if isinstance(src.get(k), str):
            card[k] = src[k]
    if isinstance(src.get("age"), int) and not isinstance(src["age"], bool) and src["age"] >= 0:
        card["age"] = src["age"]
    if "birthday" in src:
        bad: list[str] = []
        try:
            scen.calendar.validate_birthday(src["birthday"], "", bad)
        except (TypeError, ValueError):
            bad.append("x")
        if bad:
            notes.append("生日不符合這個世界的曆法，沒有帶入")
        else:
            card["birthday"] = src["birthday"]
    ids = {f["id"] for f in scen.desc_defs}
    desc = src.get("desc") if isinstance(src.get("desc"), dict) else {}
    card["desc"] = {k: v for k, v in desc.items() if k in ids and isinstance(v, str)}
    dropped = [k for k in desc if k not in ids]
    if dropped:
        notes.append(f"這個世界沒有的描述欄位沒有帶入：{'、'.join(dropped)}")
    if data.get("sheet") == sheet_signature(scen):
        for g in STAT_KEYS:
            vals = src.get(g)
            if isinstance(vals, dict):
                card[g] = dict(vals)
        if _stat_errors(scen, card):   # 簽章相同理應不會發生；保險起見數值不合時整組不帶
            for g in STAT_KEYS:
                card.pop(g, None)
            notes.append("數值不合這個世界的設定，改用初始值")
    elif any(src.get(g) for g in STAT_KEYS):
        notes.append("這張人物卡來自數值設定不同的世界：只帶入名稱與文字，數值用這個世界的初始值")
    return card, notes


def _stat_errors(scen: Scenario, card: dict) -> list[str]:
    e: list[str] = []
    _check_stats(scen, card, "", e)
    return e
