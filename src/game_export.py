"""匯出：故事（回合紀錄 → 純文字 txt 或 Markdown md）與章節傳承包。故事的寫檔在 Game.export；傳承包的讀寫在本模組下方。

格式：標題（劇本名稱）、主角、匯出時間，接著每回合一段：
  分隔線＋回合開始時的時間與地點（turn["at"]）、玩家輸入（可略）、擲骰與數值變化（可選）、敘事。
"""
import copy
import json
import re
import time
from pathlib import Path

from game_rules import check_text
from game_scenario import Scenario

FORMATS = ("txt", "md")
_OUTCOME = {"crit": "大成功", "success": "成功", "failure": "失敗", "fumble": "大失敗"}


def safe_name(name: str) -> str:
    """檔名用：拿掉 Windows 檔名不能用的字元。"""
    return re.sub(r'[\\/:*?"<>|\s]+', "_", name).strip("_") or "story"


def _rolls(turn: dict) -> list[str]:
    r = turn.get("result") or {}
    out = []
    if r.get("action") and r.get("builtin") != "other":
        line = r.get("action_name", "") + (f" → {r['target_name']}" if r.get("target_name") else "")
        c = r.get("check")
        if c:
            line += f"｜{check_text(c)} {_OUTCOME[c['outcome']]}"
        out.append(line)
    for d in r.get("deltas", []):
        if isinstance(d["after"], bool) or isinstance(d["after"], list):
            continue
        if isinstance(d["after"], (int, float)) and isinstance(d["before"], (int, float)):
            out.append(f"{d['who']}{('對' + d['whom']) if d.get('whom') else ''} {d['label']} {d['after'] - d['before']:+d}")
        else:
            out.append(f"{d['who']} {d['label']}：{d['after']}")
    return out


def render(scen: Scenario, state: dict, turns: list[dict], fmt: str = "md",
           with_input: bool = True, with_rolls: bool = False, sections: list[dict] | None = None) -> str:
    """sections：節列表（game_memory）。有的話在每一節的第一回合前加上節標題當小標題。"""
    if fmt not in FORMATS:
        raise ValueError(f"匯出格式只能是 {'、'.join(FORMATS)}")
    md = fmt == "md"
    head = [f"# {scen.name}" if md else scen.name,
            "",
            f"{'- ' if md else ''}世界：{scen.world_name}",
            f"{'- ' if md else ''}主角：{state['player']['name']}",
            f"{'- ' if md else ''}匯出時間：{time.strftime('%Y-%m-%d %H:%M')}",
            ""]
    out = head
    starts = {s["from"]: s["title"] for s in sections or []}
    for i, t in enumerate(turns):
        if i in starts:
            out += [f"## {starts[i]}" if md else f"【{starts[i]}】", ""]
        at = t.get("at") or {}
        mark = "｜".join(x for x in (at.get("time"), at.get("loc")) if x)
        out.append(f"---\n\n### {mark}" if md and mark else ("---" if md else f"── {mark} ──" if mark else "──"))
        out.append("")
        if with_input and t.get("input"):
            out.append(f"> 你：{t['input']}" if md else f"你：{t['input']}")
            out.append("")
        if with_rolls:
            lines = _rolls(t)
            if lines:
                out += [f"*{x}*" if md else f"〔{x}〕" for x in lines]
                out.append("")
        out.append(t.get("narration", "").strip())
        out.append("")
    ending = state.get("ending")
    if ending:
        out.append(f"{'## ' if md else ''}結局：{ending['name']}")
    return "\n".join(out).rstrip() + "\n"


# === 章節傳承包 ===

LEGACY_VERSION = 1


def legacy_summary(state: dict, story: str = "") -> str:
    """下一章的前情提要：有 LLM 寫的前情摘要時用它，再補上最後幾條大事記（摘要之後的發展、結局）；
    沒有摘要時用大事記的最後 12 條。"""
    chron = [c["text"] for c in state.get("chronicle", [])]
    if story.strip():
        tail = "；".join(chron[-8:])
        return story.strip() + (f"\n最後的發展：{tail}" if tail else "")
    return "；".join(chron[-12:])


def legacy_package(scen: Scenario, state: dict, story: str = "") -> dict:
    """結局後產生的傳承包：下一章（劇本的 continues 寫了這個劇本）開新局時，依 inherit 白名單帶入。
    內容全部帶上，篩選在讀取端（game_state.apply_legacy），這樣下一章改 inherit 不必重玩上一章。
    story 是這一局最新的前情摘要（長期記憶，可以是空字串）。"""
    p = state["player"]
    party = list(state.get("party", []))
    custom = None
    if state.get("custom_card"):   # 自創主角：帶上完整人物卡（含這一局改過的簡介、描述），下一章用它重建主角
        from game_state import card
        custom = {**copy.deepcopy(card(scen, state, p["id"])), "name": p["name"]}
    return {
        "version": LEGACY_VERSION,
        "world": scen.world_id,
        "scenario": scen.id.split(".", 1)[1],
        "scenario_name": scen.name,
        "protagonist": p["id"],
        "player": {k: v for k, v in p.items() if k not in ("home",)},
        "inv": dict(state.get("inv", {})),
        "rel": state.get("rel", {}),
        "party": party,
        "party_names": {c: state["npcs"][c]["name"] for c in party if c in state.get("npcs", {})},
        "flags": dict(state.get("flags", {})),
        "ending": dict(state.get("ending") or {}),
        "summary": legacy_summary(state, story),
        "time": time.strftime("%Y-%m-%d %H:%M"),
        "custom_card": custom,
    }


def write_legacy(pkg: dict, folder: Path) -> Path:
    """傳承包存成 data/legacy/<世界>.<劇本>__<主角>__<時間>.json（同一章可以有很多份：不同主角、不同結局）。"""
    folder.mkdir(parents=True, exist_ok=True)
    now = time.time()
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(now)) + f"-{int(now * 1000) % 1000:03d}"
    base = safe_name(f"{pkg['world']}.{pkg['scenario']}__{pkg['protagonist']}__{stamp}")
    path, n = folder / f"{base}.json", 2
    while path.exists():   # 同一毫秒寫兩份也不互相覆蓋
        path, n = folder / f"{base}-{n}.json", n + 1
    path.write_text(json.dumps(pkg, ensure_ascii=False, indent=1), encoding="utf-8")
    return path


def find_legacy(folder: Path, scen: Scenario) -> list[dict]:
    """這個劇本（continues）可以接續的傳承包，新的在前：[{path, scenario_name, protagonist, protagonist_name, ending, time}]。"""
    cont = set(scen.meta.get("continues") or [])
    out = []
    if not cont or not folder.is_dir():
        return out
    for p in folder.glob("*.json"):
        try:
            pkg = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if pkg.get("version") == LEGACY_VERSION and pkg.get("world") == scen.world_id and pkg.get("scenario") in cont:
            out.append({"path": p, "scenario_name": pkg.get("scenario_name", ""), "protagonist": pkg.get("protagonist", ""),
                        "protagonist_name": (pkg.get("player") or {}).get("name", ""),
                        "ending": (pkg.get("ending") or {}).get("name", ""), "time": pkg.get("time", "")})
    out.sort(key=lambda x: x["time"], reverse=True)
    return out


def read_legacy(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def export_legacy(path: Path, folder: Path) -> Path:
    """把傳承包複製到匯出資料夾（data/exports），方便分享給別人接續遊玩；放進對方的 data/legacy 即可選用。"""
    pkg = read_legacy(path)
    if pkg.get("version") != LEGACY_VERSION:
        raise ValueError("傳承包的版本不符")
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / f"傳承_{path.name}"
    dest.write_bytes(path.read_bytes())
    return dest
