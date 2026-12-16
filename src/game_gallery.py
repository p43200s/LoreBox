"""結局與人物圖鑑（0.12.0）：每個世界一個檔案 data\\gallery\\<世界>.json，跨存檔保留。

記錄三類：
- endings：達成過的結局（id → {name, kind, scenario, player, at}）
- characters：遇過的人物（同場出現或成為行動對象；AI 新增的人物與自創主角不收錄）
- secrets：解開過的秘密（關鍵字 id）

每回合成立後 note() 比對新增的項目寫入，回傳的清單存在回合紀錄 record["gallery_new"]；
撤回那一回合時 forget() 拿掉、重做時 add() 加回（同傳承包）。圖鑑只是紀錄，讀寫失敗不影響遊戲。
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import sys_appinfo as appinfo
from game_scenario import Scenario, list_scenarios, load_scenario
from game_state import present_npcs

KINDS = ("endings", "characters", "secrets")


def _file(folder: Path, world: str) -> Path:
    return Path(folder) / f"{world}.json"


def load(folder: Path, world: str) -> dict:
    """讀圖鑑；沒有檔案或損毀時是空的（損毀的檔案在下次寫入時被取代）。"""
    try:
        data = json.loads(_file(folder, world).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    return {k: data[k] if isinstance(data.get(k), dict) else {} for k in KINDS}


def _save(folder: Path, world: str, data: dict) -> None:
    appinfo.write_json(_file(folder, world), data)


def seen_now(scen: Scenario, state: dict, target: str = "") -> dict[str, dict]:
    """這一刻可以收錄的項目：{種類: {id: 資料}}。"""
    out: dict[str, dict] = {k: {} for k in KINDS}
    base = {"scenario": scen.name, "player": state["player"]["name"], "at": time.strftime("%Y-%m-%d")}
    end = state.get("ending")
    if end:
        out["endings"][end["id"]] = {**base, "name": end.get("name", ""), "kind": end.get("kind", "")}
    who = list(present_npcs(state))
    kind, _, rid = (target or "").partition(":")
    if kind in ("npc", "absent") and rid in state["npcs"]:
        who.append(rid)
    for cid in who:
        if cid.startswith("ai_") or cid not in scen.characters:
            continue
        out["characters"][cid] = {**base, "name": state["npcs"][cid]["name"]}
    for sid in state.get("revealed", []):
        out["secrets"][sid] = dict(base)
    return out


def note(folder: Path, scen: Scenario, state: dict, target: str = "") -> dict[str, list[str]]:
    """把這一刻新遇到的項目寫進圖鑑，回傳新增的 {種類: [id]}（沒有新增時是空 dict）。"""
    try:
        data = load(folder, scen.world_id)
        added = {}
        for k, items in seen_now(scen, state, target).items():
            new = {i: v for i, v in items.items() if i not in data[k]}
            if new:
                data[k].update(new)
                added[k] = {i: v for i, v in new.items()}
        if added:
            _save(folder, scen.world_id, data)
        return {k: list(v) for k, v in added.items()} | ({"_data": added} if added else {})
    except OSError:
        return {}


def forget(folder: Path, world: str, added: dict | None) -> None:
    """撤回：拿掉那一回合新增的項目。"""
    if not added:
        return
    try:
        data = load(folder, world)
        for k in KINDS:
            for i in added.get(k, []):
                data[k].pop(i, None)
        _save(folder, world, data)
    except OSError:
        pass


def add(folder: Path, world: str, added: dict | None) -> None:
    """重做：把那一回合新增的項目加回去（資料存在 added["_data"]）。"""
    if not added or not added.get("_data"):
        return
    try:
        data = load(folder, world)
        for k, items in added["_data"].items():
            for i, v in items.items():
                data[k].setdefault(i, v)
        _save(folder, world, data)
    except OSError:
        pass


def overview(folder: Path, data_dir: Path) -> list[dict]:
    """每個世界的圖鑑：世界裡所有劇本的結局、人物、秘密，標出已經解開的（畫面用）。
    未解開的結局只給種類，名稱以「？？？」顯示；人物與秘密也只給已經遇到的內容。"""
    worlds: dict[str, list[Scenario]] = {}
    for sid, _ in list_scenarios(data_dir):
        try:
            scen = load_scenario(data_dir, sid)
        except (ValueError, OSError):
            continue
        worlds.setdefault(scen.world_id, []).append(scen)
    out = []
    for world, scens in worlds.items():
        got = load(folder, world)
        endings, chars, secrets = [], {}, {}
        for scen in scens:
            for e in scen.meta.get("endings") or []:
                done = got["endings"].get(e["id"])
                endings.append({"id": e["id"], "scenario": scen.name, "kind": e.get("kind", ""),
                                "name": e.get("name", "") if done else "", "done": bool(done),
                                "player": (done or {}).get("player", ""), "at": (done or {}).get("at", "")})
            for cid, c in scen.characters.items():
                if cid in chars or cid.startswith("ai_"):
                    continue
                met = got["characters"].get(cid)
                chars[cid] = {"id": cid, "name": c.get("name", cid) if met else "", "brief": c.get("brief", "") if met else "",
                              "done": bool(met), "scenario": (met or {}).get("scenario", "")}
            for entry in scen.keywords:
                if entry.get("type") != "secret" or entry.get("id") in secrets:
                    continue
                found = got["secrets"].get(entry.get("id"))
                secrets[entry["id"]] = {"id": entry["id"], "name": entry.get("name", "") if found else "", "done": bool(found)}
        out.append({"world": world, "name": scens[0].world_name, "endings": endings,
                    "characters": list(chars.values()), "secrets": list(secrets.values())})
    return out
