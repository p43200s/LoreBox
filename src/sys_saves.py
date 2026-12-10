"""存檔版本與逐版升級。

改了存檔格式時：
1. SAVE_VERSION 加一；
2. 寫一個 _vN_to_vN1(scen, state) 函式，轉換「一份狀態快照」（initial_state 與每回合的 state 都會套用）；
3. 登記到 UPGRADES。
讀檔時從存檔的版本一路升到目前版本；第一次升級前會留一份原檔備份（<檔名>.v<舊版>.bak）。
"""
from __future__ import annotations

import shutil
from pathlib import Path
from typing import Callable

import sys_appinfo as appinfo
from game_scenario import Scenario

SAVE_VERSION = 1
# 1 V0.4.0 的格式（時間含刻度 time.tick、焦點 focus、模式 mode、已撿走的環境物 taken、上一章傳承 legacy；0.4.0 前的存檔不再支援）

# 版本 N 升到 N+1 的函式；目前沒有
UPGRADES: dict[int, Callable[[Scenario, dict], None]] = {}


AUTOSAVE_NAME = "autosave"   # 自動存檔在存檔清單、讀檔與刪除 API 裡的名稱（玩家不能用這個名稱手動存檔）
OLD_AUTOSAVE_NAME = "舊自動存檔"


def is_autosave_name(name: str) -> bool:
    return str(name or "").strip().lower() == AUTOSAVE_NAME


def file_scenario(path: Path) -> str | None:
    """存檔裡記錄的劇本 ID（讀不出來時回傳 None）。"""
    import json
    try:
        sid = json.loads(path.read_text(encoding="utf-8")).get("scenario")
        return sid if isinstance(sid, str) else None
    except (OSError, ValueError, AttributeError):
        return None


def migrate_autosaves(saves_dir: Path, autosave: Path) -> list[str]:
    """0.6.0 以前每個劇本各有一份自動存檔（<劇本>__autosave.json）。改成只有一份 autosave.json：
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
    return v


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
