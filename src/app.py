r"""網頁版：本機 HTTP 伺服器＋瀏覽器視窗（Chromium 系瀏覽器的 app 模式，用遊戲專用的設定檔）。
遊戲名稱與版本見 src\app.json（sys_appinfo.py）。

啟動流程：
  1. 開啟 HTTP 伺服器（只綁 127.0.0.1）並跳出遊戲視窗（主選單畫面）
  2. 背景載入 llama-server，畫面顯示載入進度
  3. 主選單、遊戲、工坊是同一個網頁的三個畫面（網址的 #menu、#game、#workshop）；視窗關閉後伺服器與 llama-server 自動結束

前端都在 src：web_app.html（單一頁面）、web_app.css（全部樣式）、web_app.js（共用與畫面切換）、
web_settings.js 環境設定（共用視窗）、web_menu.js 主選單、web_game.js 遊戲、web_workshop.js 工坊、web_layout.js 連接圖排版（遊戲與工坊共用）。伺服器只送出 src 裡 web_ 開頭的檔案

API（POST 一律需要 X-LoreBox 標頭，阻擋其他網站跨站呼叫）：
  GET  /api/state                     畫面所需的完整狀態（含可點選的對象 things 與行動 actions，前端用它組左鍵選單）；
                                      回合只含最後 STORY_PAGE 回合（turns_from 是第一筆的索引，turns_total 是總數）
  GET  /api/turns?before=N            索引 N 之前的 STORY_PAGE 回合 {turns, from}（故事區往前載入）
  POST /api/turn     {text, mode} 或 {action, target, item, text}   NDJSON 串流：verdict →（手動拋接：relay）→ token… → done →
                     suggestions → created → state；mode：act 行動、say 對話、narrate 敘事
                     item：組合互動（行動有 with_item）時選的物品 id，只有一件可用時可省略
                     target 是對象 ref：self、here、npc:<id>、absent:<id>、item:<id>、object:<id>、exit:<id>、skill:<id>、
                     offer:<人物>.<物品>（贈送）
  POST /api/reroll                    NDJSON 串流
  POST /api/stop | /api/undo | /api/redo | /api/suggest | /api/settings | /api/save | /api/load
  POST /api/new      {scenario, protagonist, player_name, legacy, custom}   custom：自創主角的人物卡（給了就以 $custom 當主角）；player_name：這一局主角的名字（留空＝人物卡的名字）；
                     legacy：data/legacy 裡的傳承包檔名（劇本有 continues 時可選）
  POST /api/settings {debug}                       除錯資訊（只限這次執行）；遊戲設定一律走 /api/config
  GET  /api/card?id=<人物>            人物檢視：描述、數值、雙向關係（不含位置）
  POST /api/card     {id, brief, desc, stats}   修改人物：brief／desc 文字（撤回不還原）、stats {效果路徑: 新值}（隨撤回還原）
  POST /api/summon   {npc, reason} | /api/summon_cancel {npc}   安排出場（下一回合開始時到場）
  POST /api/send_off {npc, reason} | /api/send_off_cancel {npc}   送走臨時出場的人物（下一回合開始時離開）
  POST /api/order    {npc, move, target} | /api/order_cancel {npc}   戰鬥中指揮同行者下一回合的招式與對象
  POST /api/quest_abandon {quest} | /api/quest_abandon_cancel {quest}   放棄進行中的任務（下一回合開始時生效，等同失敗）
  POST /api/quest_accept {quest} | /api/quest_accept_cancel {quest}     接下這裡接得到的委託（view.offers；下一回合開始時生效）
  GET  /api/map                       路線圖：去過的地點與相鄰的地點 {here, nodes, edges, graph}（game_geo.map_view）
  POST /api/narration {values}        這一局的說書人設定 {preset, view, backstage, person}（下一回合生效；view.narration 是目前的值）
  POST /api/save_as_world {name}      原世界＋這一局保留下來的 AI 新增事物另存成新世界 {world}（原世界不動）
  POST /api/create {kind, fields}     建立 AI 新增事物（character／item／location／quest）→ {created: {id, fact…}, view}
  POST /api/created_remove {id}       移除一項 AI 新增事物（依賴它的 AI 任務一起移除）→ {removed: [名稱], view}
  POST /api/entity_add {kind, fields} | {kind: "character", card}   玩家新增人物、物品、地點（0.15.0）→ {created, view}
  POST /api/known {id}                玩家標記「知道這個人的名字了」（0.15.0）→ view
  GET  /api/edit_info?kind=&id=       「編輯」對話框的目前內容（名稱、描述、數量、新增地點的出口、任務進度；0.15.0）
  POST /api/edit {kind, id, values}   玩家修改物品、地點、任務（文字、物品數量、AI 事物的出口與任務進度；0.15.0）→ view
  GET  /api/cards                     data/cards 的人物卡 {cards: [{file, name, world, brief, time}]}
  GET  /api/card_blank?scenario=<劇本>  自創主角的空白人物卡 {card, fields}（fields 是 sheet.desc 的描述欄位）
  POST /api/card_import {file, scenario}   人物卡轉成這個劇本的自創主角人物卡 {card, notes}（跨世界只帶文字）
  POST /api/card_export {name, id}    目前主角（或人物 id，0.15.0）存成 data/cards/<名稱>.json {file}（同名不覆蓋）
  POST /api/export   {format, with_input, with_rolls}   故事匯出到 data/exports
  POST /api/export_legacy {file}      傳承包（data/legacy 的檔名）複製到 data/exports
  POST /api/open_exports              用檔案總管開啟 data/exports
  GET  /api/saves | /api/scenarios | /api/current | /api/debug/prompt
  POST /api/delete_save {scenario, name}
  POST /api/heartbeat {client, page} | /api/bye {client} | /api/shutdown
  POST /api/assist {op, scenario, kind, fields | texts, context, n}   工坊的 AI 輔助：fill → {values, notes}、
                                      names → {names}、polish → {fixes: [{key, label, before, after, reason}]}
  POST /api/generate {kind, idea, context, scenario}   生成器（game_generate.KINDS）→ {kind, fields, notes}；scenario 省略時用目前遊戲的劇本
  POST /api/relay {text} | /api/relay_reset   手動拋接：貼回網頁版 AI 的回應（回合串流收到 relay 時）／下一回合送完整版
  POST /api/narrative/key {key}       連線 API 金鑰存到 data\\secrets.json（空字串＝清除），回傳同 GET /api/config
  GET  /api/config                    環境設定的欄位定義、目前值、可選模型、是否需要重新載入模型
  POST /api/config {values: {路徑: 值}} 檢查後寫回 config.json（保留其他欄位），回傳同 GET
  POST /api/engine/restart            停掉 llama-server 並以目前設定重新載入
  GET  /api/setup                     執行環境：bin 的狀態、硬體偵測與建議、模型清單、背景工作進度
  POST /api/setup/llama_check {backend}       查詢最新 llama.cpp 版本與檔案大小（給使用者確認）
  POST /api/setup/llama_install {backend}     下載並安裝（需先 check）
  POST /api/setup/model {file}                下載清單中的模型（預設或自訂）
  POST /api/setup/model_add {url, name, desc}           從網址加入自訂清單（會查詢檔案大小）
  POST /api/setup/model_import {path, name, desc, copy} 加入電腦上的模型檔：copy=false 直接使用原位置，true 複製到 bin\\models
  POST /api/setup/model_pick                   跳出選擇檔案的視窗，回傳 {path}
  POST /api/setup/model_edit {file, values}    修改自訂清單的項目（預設清單不能改）
  POST /api/setup/model_remove {file}          移出自訂清單（不刪檔案）
  POST /api/setup/model_delete {file}          刪除 bin\\models 裡的模型檔（遊戲資料夾外的檔案不刪）
  POST /api/setup/model_activate {file}        設為使用中的模型（寫入 config.json）
  POST /api/setup/cancel                      取消下載（保留 .part 續傳）

工坊 API（路徑就是世界資料夾裡的檔名，只能是 game_scenario.classify_file 認得的檔名）：
  GET  /api/workshop/worlds                       世界清單（含人物、地點、劇本）
  GET  /api/workshop/templates                    世界範本 src\tpl_*.py [{id, name, description, characters, locations, scenarios}]
  GET  /api/workshop/file?world=&path=            讀檔 {path, exists, data}
  GET  /api/workshop/files?world=&paths=a,b       一次讀多個檔案 [{path, exists, data}]
  GET  /api/workshop/validate?world=              用遊戲載入器驗證每個劇本 {ok, scenarios, errors: [{file, path, field_path, msg, scenarios}]}
  GET  /api/workshop/refs?world=&path=            哪些檔案提到這個人物或地點（刪除前提示）
  GET  /api/workshop/names?world=                 運算式可用的名稱 [{name, desc, group}]（提示與自動完成）
  GET  /api/workshop/check_expr?src=&template=1   即時檢查運算式（template＝含 {運算式} 的文字）{error}
  POST /api/workshop/file {world, path, data}     寫檔，回傳驗證結果
  POST /api/workshop/create {world, kind, name, scenario, id}  新增人物（character）／地點（location），id 省略時從名稱產生
  POST /api/workshop/delete {world, path, refs?, target?}  刪除人物／地點；refs：strip（一併移除引用）／retarget（改指向 target）
  POST /api/workshop/create_from_card {world, file}  data/cards 的人物卡另存成這個世界的人物檔 → {path, notes}
  POST /api/workshop/refs_preview {world, path, mode, target?}  刪除前看會改哪些地方 → {changes, manual, text}
  POST /api/workshop/rename_id {world, kind, id, new, apply}  改 ID（kind：ws_refs.KINDS，人物、地點、物品、任務、陣營、狀態…）→ {changes, moves, text}
  POST /api/workshop/order {world, kind, ids}     人物（characters）或劇本（scenarios）的排序，寫進 world.json 的 order
  POST /api/workshop/new_world {name, id, copy_from, template}  新建世界（空白範本、複製或從範本；從範本時同名自動改名），id 省略時從名稱產生
  POST /api/workshop/new_scenario {world, name, id, copy_from} 新建劇本，id 省略時從名稱產生
  POST /api/workshop/delete_scenario {world, id}  刪除劇本與它的專屬檔案 → {continued_by: [接在它後面的劇本名稱]}
工坊首頁（世界管理）：
  GET  /api/workshop/home                         {worlds: [{id, name, description, scenarios, characters, locations, modified}], trash}
  POST /api/workshop/open_world {world}           進入編輯這個世界：之後第一次修改前先備份到 data\backups
  POST /api/workshop/rename_world {world, name}   只改名稱，ID 不變
  POST /api/workshop/delete_world {world}         搬到回收桶 data\trash
  POST /api/workshop/restore_world {entry}        從回收桶還原（ID 被占用時自動改）
  POST /api/workshop/purge_trash {entry}          永久刪除回收桶裡的世界
  POST /api/workshop/export_world {world, format}  匯出成 data\exports\<名稱>.zip（format "card"：<名稱>.lorebox.json 世界卡）
  POST /api/workshop/import_world {path}          匯入 zip 或世界卡（ID、名稱重複時自動改）
  POST /api/workshop/export_card {world, path}    工坊的人物 → data\cards 的人物卡
  POST /api/workshop/ai_world {draft}             AI 生成世界的草稿（/api/ai_world）建成新世界
  POST /api/ai_world {idea}                       一句話 → 世界草稿（範本、世界觀、地點、人物；不建檔）
  POST /api/workshop/pick_zip                     跳出選擇 zip 的視窗 {path}
  POST /api/workshop/open_backups {world}         用檔案總管開啟這個世界的備份資料夾
"""
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parent
sys.path.insert(0, str(SRC))

import argparse  # noqa: E402
import copy  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402
import subprocess  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
import traceback  # noqa: E402
import urllib.parse  # noqa: E402
import webbrowser  # noqa: E402
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer  # noqa: E402

from game_game import Game  # noqa: E402
from game_prompts import INPUT_MODES, OUTCOME_TEXT  # noqa: E402
from game_heavy import ConfirmNeeded  # noqa: E402
from game_rules import (InvalidAction, RuleError, actions_now, cost_label, dice_rules, learned_skills,  # noqa: E402
                        is_temporary, make_ref, mode_name, option_name, success_chance, summon_block, target_name,
                        target_options, visible, with_item_options)
import game_cards  # noqa: E402
from game_cards import CUSTOM_ID  # noqa: E402
import game_create as create  # noqa: E402
import game_quests as quests  # noqa: E402
import game_trade as trade  # noqa: E402
import game_combat as combat  # noqa: E402
import game_export  # noqa: E402
import game_geo as geo  # noqa: E402
import sys_appinfo as appinfo  # noqa: E402
import sys_config as configfile  # noqa: E402
import sys_saves as saves  # noqa: E402
import game_items as items  # noqa: E402
import game_relations as relations  # noqa: E402
import ws_workshop as workshop  # noqa: E402
import ws_refs  # noqa: E402
import ws_templates  # noqa: E402
from game_scenario import is_tag, list_scenarios, load_scenario, narration_settings, styles  # noqa: E402
import game_hooks as hooks  # noqa: E402
from game_state import (absent_npcs, build_ctx, card, clock, current_weather, present_npcs, season_info,  # noqa: E402
                        slot_name, time_text)
from eng_llm import Cancelled, LLMClient, LLMError  # noqa: E402
from game_expr import ExprError  # noqa: E402
import eng_hardware as hardware  # noqa: E402
import eng_narrative as nar  # noqa: E402
import game_generate as gen  # noqa: E402
import game_worldgen as worldgen  # noqa: E402
import eng_installer as installer  # noqa: E402
import eng_models as models  # noqa: E402
from eng_server import LlamaServer, ServerError  # noqa: E402

DATA, SAVES, LOGS, WEB, LEGACY = appinfo.DATA, appinfo.SAVES, appinfo.LOGS, appinfo.WEB, appinfo.LEGACY   # 路徑都在 sys_appinfo.py
CARDS = appinfo.CARDS
AUTOSAVE = appinfo.AUTOSAVE   # 自動存檔只有一份（不分劇本），每回合直接覆蓋
BIN = appinfo.BIN   # 執行環境（Python、llama.cpp、模型）
# LOREBOX_* 環境變數只給自動化測試用（指到暫存資料夾與本機的假下載伺服器）
GITHUB_API = os.environ.get("LOREBOX_GITHUB_API") or installer.GITHUB_RELEASES
STATIC_TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
                ".css": "text/css; charset=utf-8", ".png": "image/png", ".svg": "image/svg+xml"}
# 頁面網址 → 檔案；其他網址必須正好是 src 裡 web_ 開頭的檔名（例如 /web_common.js）
PAGES = {"/": "web_app.html"}
WEB_FILE = re.compile(r"web_[a-z_]+\.(html|js|css|png|svg)")
BROWSER_CACHE_MB = 50
GAME_ERRORS = (InvalidAction, RuleError, ExprError, LLMError, ValueError, FileNotFoundError)
WORKSHOP_NOTE = "工坊的修改不會影響正在進行的遊戲；開新局或讀檔時才會載入新的內容。"


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


# === 畫面資料 ===

def playable_view(scen, p: dict) -> dict:
    """開新局的主角預覽：簡介、送給說書人的描述欄位（ai 不是 false）、起始地點、專屬開場白。"""
    c = scen.characters[p["id"]]
    loc = p.get("location") or scen.meta["start"]["location"]
    desc = c.get("desc") or {}
    return {"id": p["id"], "name": c["name"], "brief": c.get("brief", ""), "gender": c.get("gender", ""),
            "age": c.get("age"),
            "desc": [{"name": f["name"], "text": desc[f["id"]]} for f in scen.desc_defs
                     if desc.get(f["id"]) and f.get("ai", True)],
            "location": scen.locations.get(loc, {}).get("name", loc), "opening": p.get("opening", "")}


def world_brief(wid: str) -> tuple[str, str]:
    """開新局的世界卡片：(世界名稱, 簡介；沒寫簡介時用世界觀的開頭)。讀不到時用資料夾名稱。"""
    try:
        w = json.loads((DATA / "worlds" / wid / "world.json").read_text(encoding="utf-8"))
        text = str(w.get("description") or w.get("setting") or "")
        return str(w.get("name") or wid), text[:120] + ("…" if len(text) > 120 else "")
    except (OSError, ValueError, AttributeError):
        return wid, ""


def scenario_catalog() -> list[dict]:
    """開新局選單：劇本（含說明、所屬世界）與各自可選的主角（含預覽）。讀取失敗的劇本附上錯誤訊息。
    world／world_name／world_text：所屬世界；title：劇本自己的名稱（name 是「世界｜劇本」）；
    continues：接續的章節名稱（有值時可以帶入傳承）。"""
    out = []
    worlds: dict[str, tuple[str, str]] = {}
    found = list_scenarios(DATA)
    titles = {sid: name.split("｜", 1)[-1] for sid, name in found}
    for sid, name in found:
        wid = sid.split(".", 1)[0]
        if wid not in worlds:
            worlds[wid] = world_brief(wid)
        item = {"id": sid, "name": name, "playable": [], "world": wid, "world_name": worlds[wid][0],
                "world_text": worlds[wid][1], "title": titles[sid]}
        try:
            scen = load_scenario(DATA, sid, strict=False)
            item["title"] = scen.name
            item["description"] = scen.meta.get("description", "")
            item["opening"] = scen.meta.get("opening", "")
            item["playable"] = [playable_view(scen, p) for p in scen.playable]
            if scen.meta.get("continues"):   # 接續的章節：列出可帶入的傳承（新的在前）
                item["continues"] = [titles.get(f"{wid}.{c}", c) for c in scen.meta["continues"]]
                item["legacy"] = [{"file": x["path"].name, "scenario_name": x["scenario_name"],
                                   "protagonist": x["protagonist"], "protagonist_name": x["protagonist_name"],
                                   "ending": x["ending"], "time": x["time"]}
                                  for x in game_export.find_legacy(LEGACY, scen)]
        except (ValueError, FileNotFoundError) as e:
            item["error"] = str(e)
        out.append(item)
    return out


def clean_name(raw) -> str:
    """玩家輸入的主角名字：去掉頭尾空白與換行，最多 20 字。"""
    return " ".join(str(raw or "").split())[:20]


def load_error_text(e: Exception) -> str:
    """讀檔失敗的原因給玩家看：已知的錯誤直接顯示，其他的附上類型（詳細內容在 app.log）。"""
    if isinstance(e, (ValueError, FileNotFoundError)) and not isinstance(e, json.JSONDecodeError):
        return str(e)
    if isinstance(e, json.JSONDecodeError):
        return "檔案內容損毀"
    return f"{type(e).__name__}：{e}（詳見 app.log）"


def next_chapters(scen, protagonist: str) -> list[dict]:
    """接續這個劇本的章節（同一世界、continues 寫了它）：[{id, name, protagonist}]；
    protagonist 是同一位主角能在下一章扮演時的 id，否則空字串（用下一章的預設主角）。"""
    me = scen.id.split(".", 1)[1]
    out = []
    for sid, _ in list_scenarios(DATA):
        if sid == scen.id or not sid.startswith(scen.world_id + "."):
            continue
        try:
            nxt = load_scenario(DATA, sid, strict=False)
        except (ValueError, FileNotFoundError):
            continue
        if me in (nxt.meta.get("continues") or []):
            same = protagonist if (protagonist == CUSTOM_ID
                                   or any(p["id"] == protagonist for p in nxt.playable)) else ""
            out.append({"id": sid, "name": nxt.name, "protagonist": same})
    return out


def _expr_max(scen, state: dict, cid: str, sid: str):
    """狀態上限是運算式（例如 self.體魄 * 10）時，用規則引擎同一套算法替這個人物求值；算不出來回傳 None。"""
    import random
    from game_rules import _bounds
    if cid != state["player"]["id"] and cid not in state["npcs"]:
        return None
    try:
        hi = _bounds(scen, state, build_ctx(scen, state), "status", sid, cid, random.Random(0), "畫面")[1]
    except (ExprError, RuleError):
        return None
    return hi if isinstance(hi, (int, float)) and not isinstance(hi, bool) else None


def stat_list(scen, owner: str, values: dict, only: list[str] | None = None,
              who: tuple[dict, str] | None = None) -> list[dict]:
    """畫面用的數值列：能力值、技能（only＝有值的）、狀態、關係值。標籤型狀態的 value 是文字、沒有 min／max。
    who＝(狀態, 人物 id)：狀態的上限是運算式時替這個人物算出數值（0.13.1，否則畫面沒有數值條）。"""
    out = []
    for sid, sd in scen.sheet[owner].items():
        if sd.get("hidden") or (only is not None and sid not in only):
            continue
        v = values[sid]
        hi = sd.get("max")
        if isinstance(hi, str) and who and not is_tag(sd):
            hi = _expr_max(scen, who[0], who[1], sid)
        item = {"id": sid, "name": sd.get("name", sid), "value": v, "min": sd.get("min"),
                "max": hi if isinstance(hi, (int, float)) and not isinstance(hi, bool) else None,
                "tier": scen.tier_label(owner, sid, v)}
        if is_tag(sd):
            item["options"] = [o.get("name") for o in sd.get("options", []) if isinstance(o, dict)]
        out.append(item)
    return out


def rel_pair(scen, s: dict, a: str, b: str) -> dict:
    """a 對 b 的關係（側欄人物卡的提示框、詳細資訊共用）：{from, to, label, stats, tags}。"""
    r = relations.get(scen, s, a, b)
    name = lambda c: s["player"]["name"] if c == s["player"]["id"] else s["npcs"][c]["name"]  # noqa: E731
    return {"from": a, "to": b, "label": f"{name(a)} → {name(b)}", "stats": stat_list(scen, "relation", r),
            "tags": r.get("tags", [])}


def stance_fields(scen, state: dict, cid: str, pid: str) -> dict:
    """人物對主角的立場（盟友／敵對／中立）與是否立場矛盾。"""
    st, torn = relations.stance_detail(scen, state, cid, pid)
    return {"stance": st, "conflicted": torn}


def faction_list(scen, ids) -> list[dict]:
    """人物的陣營（依序，第一個是主要陣營）：[{id, name}]。"""
    return [{"id": f, "name": scen.factions[f]["name"]} for f in ids or [] if f in scen.factions]


def location_desc(scen, state: dict) -> str:
    """目前地點此刻的描述：這個時段有 slot_desc 時用它，否則用 desc。"""
    loc = scen.locations[state["location"]]
    return (loc.get("slot_desc") or {}).get(slot_name(scen, state)) or loc.get("desc", "")


STORY_PAGE = 40   # 畫面資料一次帶的回合數；更早的回合由 /api/turns 往前載入

# 認識與稱呼（0.15.0）：給畫面的資料裡，主角還不認識的人的真名換成稱呼。只換這些欄位裡的文字（id、ref 不動），
# 正文（narration）、玩家輸入、幕後場景不換：說書人自己決定什麼時候寫出名字。
MASK_KEYS = {"name", "label", "text", "facts", "target_name", "brief", "reason", "with", "focus", "title", "fact",
             "summary", "hint", "why", "giver", "move_name", "withdrawn", "via", "cause", "changes", "rejected", "notes",
             "novel_notes", "desc", "chronicle", "log", "suggestions", "options", "party", "summons", "send_offs"}
MASK_SKIP = {"narration", "input", "backstage", "settings", "engine", "intent", "lore", "id", "ref"}


def stranger_table(scen, state: dict) -> dict[str, str]:
    """{真名: 稱呼}：主角還不認識的人（名字至少兩個字才換，避免換到一般用字）。"""
    return {n["name"]: relations.alias_of(scen, state, c) for c, n in state["npcs"].items()
            if len(n.get("name", "")) >= 2 and not relations.is_known(scen, state, c)}


def mask_names(obj, table: dict[str, str], on: bool = False):
    """把 obj 裡 MASK_KEYS 欄位（含底下的清單與物件）的文字換掉真名；回傳新的物件。"""
    if not table:
        return obj
    if isinstance(obj, str):
        if not on:
            return obj
        for real in sorted(table, key=len, reverse=True):
            obj = obj.replace(real, table[real])
        return obj
    if isinstance(obj, list):
        return [mask_names(x, table, on) for x in obj]
    if isinstance(obj, dict):
        return {k: v if k in MASK_SKIP else mask_names(v, table, on or k in MASK_KEYS) for k, v in obj.items()}
    return obj


def turn_view(rec: dict) -> dict:
    """給前端的回合資料（不含狀態快照，避免傳太多）。"""
    r = rec.get("result") or {}
    check = r.get("check")
    return {
        "turn": rec.get("turn", 0), "input": rec.get("input", ""), "narration": rec.get("narration", ""),
        "at": rec.get("at") or {},
        "action": r.get("action"), "action_name": r.get("action_name", ""), "builtin": r.get("builtin"),
        "target": r.get("target"), "target_name": r.get("target_name", ""), "item_name": r.get("item_name", ""),
        "ticks": r.get("ticks", 0),
        "mode": r.get("mode", ""), "legacy": rec.get("legacy"),
        "check": dict(check, outcome_text=OUTCOME_TEXT[check["outcome"]]) if check else None,
        "verdict": r.get("verdict"),
        "deltas": [d for d in r.get("deltas", []) if not isinstance(d["after"], bool)],
        "facts": r.get("facts", []), "intent": rec.get("intent"), "lore": rec.get("lore", []),
        "stats": rec.get("narrate_stats"), "revealed": r.get("revealed_names", []),
        "trimmed": rec.get("trimmed", []), "prompt_estimate": rec.get("prompt_estimate"),
        "prompt_parts": rec.get("prompt_parts"), "budget": rec.get("budget"), "trimmed_tail": rec.get("trimmed_tail"),
        # 回合後整理時 AI 新增的事物（故事區那一回合底下的一行「新登場：…」）
        "created": [{"id": c["id"], "name": c["name"], "kind": c["kind"],
                     "kind_label": create.KIND_LABEL.get(c["kind"], "")} for c in rec.get("created", [])],
        # 0.13.0：全知視角的幕後場景（正文下方）、重複太多而重寫的次數、敘事導演的安排、伏筆的處理
        "backstage": rec.get("backstage"), "rewrites": len(rec.get("rewrites", [])),
        "director": rec.get("director"), "novel_notes": rec.get("novel_notes", []),
        # 0.14.0：回合後整理照劇情套用的變化（物品換手、敘事數值）與沒通過檢查的提議
        "changes": rec.get("changes", []), "rejected": rec.get("rejected", []),
    }


def section_view(scen, sec: dict) -> dict:
    """節列表的一項：標題、回合範圍、這一節的摘要、節檢查（套用了沒有、怎麼處理生成物、發現的錯誤）。"""
    rv = sec.get("review") or {}
    names = {**{c: d.get("name", c) for c, d in scen.characters.items()},
             **{lid: d.get("name", lid) for lid, d in scen.locations.items()},
             **{it["id"]: it["name"] for it in scen.items}, **{q["id"]: q["name"] for q in scen.quests}}
    done = [{"name": x["name"], "action": x["action"], "into": names.get(x.get("into"), x.get("into", ""))}
            for x in rv.get("created") or []]
    return {"from": sec["from"], "to": sec["to"], "title": sec["title"], "text": sec.get("text", ""),
            "reviewed": bool(rv), "applied": bool(rv.get("applied")), "created": done,
            "errors": list(rv.get("errors") or [])}


class Busy(Exception):
    """正在處理其他操作（回應 409）。"""


class NoGame(InvalidAction):
    """沒有可以遊玩的劇本（所有劇本都有錯誤）：主選單與工坊照常可用。"""


class App:
    def __init__(self, cfg: dict, offline: bool, config_path: Path | None = None):
        self.cfg = cfg
        self.config_path = config_path or appinfo.CONFIG
        self.offline = offline
        self.running_server: dict | None = None   # 目前載入中的模型設定（啟動時的 server 區塊快照）
        self.running_narrative: dict | None = None   # 目前使用中的敘事來源設定（啟動時的 narrative 區塊快照）
        self.lock = threading.Lock()          # 同一時間只處理一個遊戲操作
        self.ws_backed: set[str] = set()      # 這次進入編輯後已經備份過的世界（工坊第一次修改前備份）
        self.stop_event: threading.Event | None = None
        self.server: LlamaServer | None = None
        self.llm: LLMClient | None = None
        self.engine = {"state": "offline" if offline else "loading", "message": "離線模式（點人名、地點、物品選擇行動）" if offline else "準備載入模型…"}
        self.debug = False   # 除錯資訊（只限這次執行，不寫入設定檔）
        self.load_problem = ""   # 啟動時自動存檔讀不進來的原因（主選單提示；原檔已改名保留）
        # 回合進行中（佔著 lock）時，讀取畫面不必等回合結束：frozen 是回合開始前的狀態快照，
        # last_view 是上一次產生的畫面資料
        self.frozen: dict | None = None
        self.last_view: dict | None = None
        self._game: Game | None = self._initial_game()
        # 開著的視窗：client id → {"page", "beat", "bye"}；全部關閉時伺服器才結束（同時開兩個視窗也算得出來）
        self.clients: dict[str, dict] = {}
        self.httpd: ThreadingHTTPServer | None = None
        self.shutting_down = False
        # 推論引擎與模型的下載：同一時間只跑一個背景工作
        self.job: dict | None = None
        self.job_cancel = threading.Event()
        self.releases: dict[str, dict] = {}     # 使用者確認過的 llama.cpp 版本（llama_check 的結果）
        threading.Thread(target=hardware.detect, daemon=True).start()   # 只讀取，約 0.1 秒
        self._versions: dict[str, tuple] = {}   # llama-server 版本快取：路徑 → (修改時間, 版本)
        self._next_cache: tuple = (None, [])     # 結局後的下一章清單（next_chapters）

    @staticmethod
    def open_folder(path: Path) -> None:
        """用檔案總管開啟資料夾（只開遊戲資料夾裡的路徑；測試時換掉這個方法）。"""
        if os.name == "nt":
            os.startfile(str(path))   # noqa: S606

    @property
    def game(self) -> Game:
        if self._game is None:
            raise NoGame("目前沒有可以遊玩的劇本：" + (self.load_problem or "請到「自訂工坊」修正劇本的錯誤"))
        return self._game

    @game.setter
    def game(self, g: Game) -> None:
        self._game = g

    @property
    def has_game(self) -> bool:
        return self._game is not None

    def _initial_game(self) -> Game | None:
        """啟動時接續自動存檔（不論是哪個劇本）；沒有自動存檔時以設定的劇本開新局。
        設定的劇本不存在或有錯誤時，改用第一個載入得了的劇本；全部都不行時回傳 None（主選單與工坊照常可用）。"""
        if SAVES.is_dir():
            for msg in saves.migrate_autosaves(SAVES, AUTOSAVE):
                log(f"自動存檔改為單一檔案：{msg}")
        if AUTOSAVE.exists():
            try:
                return Game.load(AUTOSAVE, DATA, None, self.cfg)
            except Exception as e:
                # 原檔改名保留（不會被新局的自動存檔蓋掉），主選單告訴玩家原因
                kept = SAVES / f"autosave.讀取失敗-{time.strftime('%Y%m%d-%H%M%S')}.json"
                AUTOSAVE.replace(kept)
                self.load_problem = f"自動存檔讀不進來（{load_error_text(e)}），已改名保留為 {kept.name}，先開新局。"
                log(f"{self.load_problem}\n{traceback.format_exc()}")
        preferred = self.cfg["game"].get("scenario") or ""
        tried, errors = set(), []
        for sid in [preferred, *(s for s, _ in list_scenarios(DATA))]:
            if not sid or sid in tried:
                continue
            tried.add(sid)
            try:
                g = Game(load_scenario(DATA, sid, strict=False), None, self.cfg)
            except Exception as e:   # 這個劇本有錯誤：試下一個
                errors.append(f"{sid}：{load_error_text(e)}")
                continue
            if sid != preferred and preferred:
                log(f"設定的劇本「{preferred}」無法載入，改用「{sid}」")
            return g
        problem = "找不到可以遊玩的劇本" if not errors else f"所有劇本都有錯誤（{errors[0].splitlines()[0]}…）"
        self.load_problem = f"{self.load_problem} {problem}".strip()
        log("\n".join([self.load_problem, *errors]))
        return None

    # --- 推論引擎 ---

    def _detach_llm(self) -> None:
        """停模型前：等背景摘要結束，遊戲改成沒有模型。"""
        if self._game:
            self._game.wait_memory()
            self._game.llm = None
        self.llm = None

    @property
    def bin_dir(self) -> Path:
        return BIN

    def start_engine(self) -> None:
        """依敘事來源啟動：本機模型載入 llama-server；連線 API、手動拋接、無 AI 不需要推論伺服器。"""
        self.running_narrative = copy.deepcopy(self.cfg.get("narrative") or {})
        kind = nar.source_kind(self.cfg)
        if kind != "local":
            self._start_remote(kind)
            return

        def status(msg):
            self.engine["message"] = msg
            log(msg)
        try:
            self.running_server = configfile.snapshot(self.cfg["server"])
            self.server = LlamaServer(self.bin_dir, self.running_server, LOGS)
            has_model = bool(self.running_server.get("model")) and self.server.model_path.is_file()
            if not self.server.exe.exists() or not has_model:
                missing = ("llama.cpp" if not self.server.exe.exists() else
                           f"模型檔 {self.server.model_path.name}" if self.running_server.get("model") else "模型")
                self.engine = {"state": "error", "setup": True,
                               "message": f"尚未安裝 {missing}（{appinfo.short_path(self.bin_dir)}）。請到主選單的「環境設定」安裝。"}
                log(self.engine["message"])
                return
            warn = self._vram_warning()
            if warn:
                log(f"顯存警告：{warn}")
            self.server.start(on_status=status)
            self.llm = LLMClient(self.server.port, timeout=float(self.running_server.get("request_timeout", 180)),
                                 no_think=bool(self.running_server.get("disable_thinking", True)))
            if self._game:
                self._game.llm = self.llm
            self.engine = {"state": "ready", "message": "模型已就緒", **({"warning": warn} if warn else {})}
        except ServerError as e:
            self.engine = {"state": "error", "message": str(e)}
            log(f"引擎啟動失敗：{e}")

    def _start_remote(self, kind: str) -> None:
        self.running_server = None
        if kind == "none":
            self.llm = None
            self.engine = {"state": "offline", "source": kind, "message": "無 AI 模式（點人名、地點、物品選擇行動）"}
        elif kind == "api":
            try:
                self.llm = nar.make_api(self.cfg)
            except LLMError as e:
                self.llm = None
                self.engine = {"state": "error", "source": kind, "message": str(e)}
                log(f"連線 API 無法使用：{e}")
                return
            self.engine = {"state": "ready", "source": kind, "message": f"連線 API：{self.llm.model}"}
        else:
            self.llm = nar.ManualRelay()
            self.engine = {"state": "ready", "source": kind, "message": "手動拋接（每回合複製 Prompt 到網頁版 AI，再貼回回應）"}
        if self._game:
            self._game.llm = self.llm
        log(self.engine["message"])

    def _vram_warning(self) -> str:
        """載入前估算顯存（模型檔大小、context、KV 量化），比對偵測到的顯示卡與模型目錄的 vram_min。"""
        try:
            sc = self.running_server or {}
            size = self.server.model_path.stat().st_size / 1024 ** 3
            entry = next((m for m in models.load_default() + models.load_user()
                          if m.get("file") == self.server.model_path.name), {})
            return hardware.vram_warning(size, entry.get("vram_min"), int(sc.get("ctx_size", 16384)),
                                         str(sc.get("kv_cache_quant", "q8_0")), int(sc.get("gpu_layers", 99)))
        except Exception:   # noqa: BLE001  估算失敗不影響載入
            return ""

    def restart_engine(self) -> None:
        """停掉 llama-server，背景以目前設定重新載入。等目前的回合與摘要結束後才停。"""
        if self.offline:
            raise ValueError("離線模式沒有載入模型")
        if self.engine["state"] == "loading":
            raise Busy("模型正在載入中，請稍候")
        if self.server and self.server.reused_external:
            raise ValueError(f"推論伺服器（Port {self.server.port}）不是本程式啟動的，無法從這裡重新載入")
        if not self.lock.acquire(timeout=0.5):
            raise Busy("正在處理上一個操作，請稍候")
        try:
            self.engine = {"state": "loading", "message": "正在停止模型…"}
            self._detach_llm()
            if self.server:
                self.server.stop()
                self.server = None
            log("重新載入模型（敘事來源：" + nar.SOURCE_LABEL[nar.source_kind(self.cfg)] + "）")
        finally:
            self.lock.release()
        threading.Thread(target=self.start_engine, daemon=True).start()

    # --- 環境設定 ---

    def config_view(self) -> dict:
        restart = ([] if self.offline or self.running_server is None
                   else configfile.restart_fields(self.running_server, self.cfg))
        if not self.offline and self.running_narrative is not None:
            restart += configfile.narrative_restart(self.running_narrative, self.cfg)
        key = nar.read_secrets().get("api_key", "")
        narrative = {"source": nar.source_kind(self.cfg), "key_set": bool(key), "key_masked": nar.masked(key),
                     "usage": dict(getattr(self.llm, "usage", None) or {}) or None}
        return {**configfile.describe(self.cfg, self.bin_dir), "restart_needed": restart,
                "offline": self.offline, "engine": self.engine,
                "external": bool(self.server and self.server.reused_external),
                "config_path": appinfo.short_path(self.config_path), "bin_dir": appinfo.short_path(self.bin_dir),
                "narrative": narrative}

    def settings_view(self) -> dict:
        """遊戲畫面用的設定：遊戲設定直接取自環境設定（寫入後下一次 /api/state 就是新值），加上除錯開關。"""
        gc = self.cfg["game"]
        return {"show_numbers": bool(gc.get("show_numbers", True)), "show_chance": bool(gc.get("show_chance", True)),
                "suggestions": gc.get("suggestions", "auto"), "debug": self.debug}

    def save_config(self, values: dict) -> list[str]:
        """寫回設定檔，並套用到執行中的設定（self.cfg 與遊戲共用同一份，遊戲設定、記憶設定立即生效）；
        模型相關設定要重新載入模型才生效；網頁連接埠下次啟動才生效（describe 的 apply 欄位）。"""
        if not isinstance(values, dict) or not values:
            raise ValueError("沒有要儲存的設定")
        bin_dir = self.bin_dir
        if not self.lock.acquire(timeout=0.5):
            raise Busy("正在處理上一個操作，請稍候")
        try:
            if self.config_path == appinfo.CONFIG:   # 玩家在執行中刪掉了設定檔：先從預設檔重建
                appinfo.ensure_file(self.config_path, appinfo.default_config())
            configfile.save(self.config_path, values, bin_dir)
            changed = configfile.apply(self.cfg, values, bin_dir)
        finally:
            self.lock.release()
        if changed:
            log("環境設定已更新：" + "、".join(changed))
        return changed

    # --- 推論引擎與模型（環境設定） ---

    def llama_version(self, bin_dir: Path) -> str | None:
        exe = bin_dir / "llama" / "llama-server.exe"
        if not exe.is_file():
            return None
        key, mtime = str(exe), exe.stat().st_mtime
        if self._versions.get(key, (None,))[0] != mtime:
            self._versions[key] = (mtime, installer.llama_version(bin_dir))
        return self._versions[key][1]

    def bin_info(self, d: Path) -> dict:
        return {"path": str(d), "exists": d.is_dir(), "llama": self.llama_version(d),
                "models": configfile.list_models(d)}

    def installed_backend(self) -> str | None:
        try:
            return json.loads((BIN / "llama" / "lorebox_version.json").read_text(encoding="utf-8")).get("backend")
        except (OSError, ValueError):
            return None

    def model_list(self) -> list[dict]:
        """模型管理的清單：預設清單＋自訂清單＋bin\\models 裡不在清單上的檔案（見 eng_models.py）。"""
        active = self.cfg["server"]["model"]
        loaded = self.running_server["model"] if self.running_server and self.engine["state"] == "ready" else None
        return [{**m, "active": m["file"] == active, "loaded": m["file"] == loaded}
                for m in models.merged(BIN, hardware.detect())]

    def setup_view(self) -> dict:
        return {"bin": {**self.bin_info(BIN), "backend": self.installed_backend()},
                "model": self.cfg["server"]["model"], "catalog": self.model_list(), "user_models": appinfo.short_path(appinfo.USER_MODELS),
                "backends": [{"id": k, "label": v["label"], "desc": v["desc"]} for k, v in installer.BACKENDS.items()],
                "hardware": hardware.detect(), "params_done": bool(configfile.get_path(self.cfg, "setup.params_done")),
                "job": self.job, "engine": self.engine, "offline": self.offline}

    def run_job(self, title: str, work) -> None:
        """在背景執行安裝工作。work(job) 可以更新 job 的 file/done/total/status。"""
        if self.job and not self.job.get("finished"):
            raise Busy(f"「{self.job['title']}」還在進行中")
        self.job_cancel.clear()
        job = self.job = {"title": title, "status": "準備中…", "file": "", "done": 0, "total": -1,
                          "started": time.time(), "finished": False, "ok": False, "error": ""}

        def run():
            try:
                job["status"] = work(job) or "完成"
                job["ok"] = True
            except installer.Cancelled as e:
                job["error"] = str(e)
            except (installer.InstallError, ServerError, OSError) as e:
                job["error"] = str(e)
            except Exception as e:   # noqa: BLE001
                traceback.print_exc()
                job["error"] = f"未預期的錯誤：{e}"
            finally:
                job["finished"] = True
                log(f"{title}：{job['status'] if job['ok'] else job['error']}")
        threading.Thread(target=run, daemon=True).start()

    def _progress(self, job: dict):
        def cb(done: int, total: int, name: str | None = None):
            job.update(done=done, total=total)
            if name:
                job["file"] = name
        return cb

    def _stop_if_using(self, llama_dir: Path) -> bool:
        """取代 llama.cpp 前，若正在執行的 llama-server 就在這個資料夾，先停掉（等目前的回合結束）。"""
        if not (self.server and self.server.proc and self.server.exe.resolve().parent == llama_dir.resolve()):
            return False
        with self.lock:
            self.engine = {"state": "loading", "message": "更新 llama.cpp 中…"}
            self._detach_llm()
            self.server.stop()
            self.server = None
        return True

    def setup_llama_install(self, backend: str) -> None:
        rel = self.releases.get(backend)
        if not rel:
            raise ValueError("請先查詢版本並確認")
        own = BIN

        def work(job):
            stopped = []
            prog = self._progress(job)
            job["status"] = f"下載 llama.cpp {rel['tag']}"
            try:
                tag = installer.install_llama(own, rel, lambda n, d, t: prog(d, t, n), self.job_cancel,
                                              before_swap=lambda: stopped.append(self._stop_if_using(own / "llama")))
            finally:   # 為了換版停掉了模型：不論安裝成功或失敗（失敗時舊版已放回）都重新載入
                if any(stopped) and not self.offline:
                    threading.Thread(target=self.start_engine, daemon=True).start()
            return f"llama.cpp {tag} 安裝完成"
        self.run_job("安裝 llama.cpp", work)

    def _activate_if_missing(self, file: str) -> bool:
        """使用中的模型檔不存在時，改用剛下載或匯入的模型。"""
        if models.resolve(BIN, self.cfg["server"]["model"]).is_file():
            return False
        self.save_config({"server.model": file})
        return True

    def setup_model(self, file: str) -> None:
        entry = models.find(file)
        if not entry:
            raise ValueError(f"清單中沒有可以下載的 {file}")

        def work(job):
            job.update(status=f"下載 {entry['name']}", file=entry["file"])
            installer.install_model(BIN, entry, self._progress(job), self.job_cancel)
            if self._activate_if_missing(entry["file"]):
                return f"{entry['name']} 下載完成，已設為使用中的模型"
            return f"{entry['name']} 下載完成"
        self.run_job("下載模型", work)

    # --- 模型清單管理（自訂清單 data\\models_user.json；預設清單不能改） ---

    def _busy_with(self, file: str) -> None:
        if self.job and not self.job.get("finished") and self.job.get("file") == file:
            raise Busy(f"{file} 正在下載或複製中")

    def _in_use(self, file: str) -> bool:
        return bool(self.running_server and self.running_server.get("model") == file and self.server and self.server.proc)

    def model_add(self, url: str, name: str, desc: str) -> dict:
        url = installer.normalize_url(url)
        file = installer.file_from_url(url)
        models.check_free(file, BIN)
        size = installer.probe_size(url)
        models.add_url(BIN, url, file, name, desc, size)
        log(f"自訂模型清單：加入 {file}")
        return {"warning": "" if size > 0 else "查不到檔案大小（網址可能有誤，或伺服器不提供大小）；仍可嘗試下載。"}

    def model_import(self, path: str, name: str, desc: str, copy: bool) -> dict:
        """加入電腦上的模型檔。copy=False：直接使用原位置（不佔額外空間）；True：背景複製到 bin\\models。"""
        src = models.check_local(path)
        if not copy or models.in_models_dir(BIN, src):
            models.add_link(BIN, src, name, desc)
            log(f"自訂模型清單：加入本機檔案 {src}")
            done = self._activate_if_missing(src.name)
            return {"message": f"已加入「{name.strip() or src.stem}」" + ("，並設為使用中的模型" if done else "")}
        file = src.name
        dest = BIN / "models" / file
        is_default = any(m["file"] == file for m in models.load_default())
        if dest.exists():
            raise installer.InstallError(f"bin\\models 裡已經有 {file}")
        if not is_default:
            models.check_free(file, BIN)

        def work(job):
            job.update(status=f"複製 {file}", file=file)
            installer.copy_model(src, dest, self._progress(job), self.job_cancel)
            if not is_default:   # 預設清單的模型：檔案到位就好，不必加進自訂清單
                models.add_link(BIN, dest.resolve(), name, desc)
            if self._activate_if_missing(file):
                return f"{file} 已複製到 bin\\models，並設為使用中的模型"
            return f"{file} 已複製到 bin\\models"
        self.run_job("匯入模型", work)
        return {"message": "開始複製，完成後會出現在清單上。"}

    def model_edit(self, file: str, values: dict) -> None:
        if not isinstance(values, dict):
            raise ValueError("沒有要修改的內容")
        self._busy_with(file)
        m = next((m for m in models.load_user() if m["file"] == file), None)
        url = str(values.get("url") or "").strip()
        if m and m.get("url") and url and url != m["url"]:
            url = installer.normalize_url(url)
            values = {**values, "url": url}
            downloaded = (BIN / "models" / file).exists() or (BIN / "models" / (file + ".part")).exists()
            if not downloaded:   # 還沒下載：檔名跟著新網址
                values["file"] = installer.file_from_url(url)
            size = installer.probe_size(url)
            if size > 0:
                values["size_gb"] = round(size / 1024 ** 3, 1)
        elif m and not m.get("url"):
            values = {k: v for k, v in values.items() if k != "url"}   # 本機檔案沒有網址
        models.edit(file, values, BIN)
        log(f"自訂模型清單：修改 {file}")

    def model_remove(self, file: str) -> None:
        m = next((m for m in models.load_user() if m["file"] == file), None)
        if m and m.get("path") and self._in_use(file):
            raise ValueError("這個模型正在使用中，請先啟用其他模型並重新載入，再移出清單")
        models.remove(file)
        log(f"自訂模型清單：移除 {file}")

    def model_delete(self, file: str) -> None:
        installer.safe_model_name(file)
        self._busy_with(file)
        if any(m["file"] == file and m.get("path") for m in models.load_user()):
            raise ValueError("這個模型檔在遊戲資料夾外，遊戲不會刪除它；不想用的話請按「移出清單」")
        if self._in_use(file):
            raise ValueError("這個模型正在使用中，請先啟用其他模型並重新載入，再刪除")
        removed = False
        for p in (BIN / "models" / file, BIN / "models" / (file + ".part")):
            if p.exists():
                p.unlink()
                removed = True
        if not removed:
            raise ValueError(f"找不到 {file}")
        log(f"刪除模型檔：{file}")

    def model_activate(self, file: str) -> None:
        self.save_config({"server.model": file})

    @property
    def ready(self) -> bool:
        return self.engine["state"] in ("ready", "offline")

    # --- 狀態 ---

    def relations_graph(self) -> dict:
        """人際關係圖（0.12.0）：主角與活著的人物（在不在場、陣營），人物之間有記錄的關係與對主角的關係
        （只送分級名稱與標籤，隱藏的數值不送），加上陣營之間的立場。
        0.13.1：只畫碰過面（state["met"]）、在場，或和主角之間有記錄關係的人物。"""
        s, scen = self.game.state, self.game.scen
        pid = s["player"]["id"]
        here = set(present_npcs(s))
        stored = s.get("rel", {})
        known = set(s.get("met", [])) | here | set(stored.get(pid, {})) | {c for c, r in stored.items() if pid in r}
        ids = [pid] + [c for c, n in s["npcs"].items() if n.get("alive", True) and c in known]
        nodes = [{"id": pid, "name": s["player"]["name"], "player": True, "present": True,
                  "factions": faction_list(scen, s["player"].get("factions"))}]
        nodes += [{"id": c, "name": s["npcs"][c]["name"], "player": False, "present": c in here,
                   "minor": bool(scen.characters.get(c, {}).get("minor")),
                   "factions": faction_list(scen, s["npcs"][c].get("factions"))} for c in ids[1:]]
        edges = []
        for a in ids:
            for b in ids:
                if a == b or b not in stored.get(a, {}):
                    continue
                text = relations.describe(scen, s, a, b)
                st, torn = relations.stance_detail(scen, s, a, b)
                if text or st != "中立":
                    edges.append({"from": a, "to": b, "text": text, "stance": st, "conflicted": torn})
        stances = [{"a": x["id"], "b": y["id"], "stance": relations.faction_stance(scen, x["id"], y["id"])}
                   for i, x in enumerate(scen.factions.values()) for y in list(scen.factions.values())[i + 1:]]
        return self.masked({"nodes": nodes, "edges": edges,
                            "factions": [{"id": f["id"], "name": f["name"]} for f in scen.factions.values()],
                            "stances": [x for x in stances if x["stance"] != "中立"]})

    def narration_view(self) -> dict:
        """遊戲裡的說書人設定（0.13.0）：目前的 preset、view、backstage，世界原本的值，與可選的預設風格。"""
        g = self.game
        cur, base = narration_settings(g.scen, g.state), narration_settings(g.scen)
        keys = ("preset", "view", "backstage", "person")
        return {"current": {k: cur[k] for k in keys}, "base": {k: base[k] for k in keys},
                "presets": [{"id": k, "label": v["label"]} for k, v in styles().items()], "novel": g.novel}

    def edit_info(self, kind: str, eid: str) -> dict:
        """遊戲中「編輯」對話框的目前內容（0.15.0）：{kind, id, name, desc, made（AI 或玩家新增的）, count（物品）,
        exits／options（新增的地點：相連的地點與可以選的地點 [[id, 名稱]]）, status／stage／stages（任務的狀態、目前第幾階段、階段總數）}。"""
        g = self.game
        scen, s = g.scen, g.state
        obj = create.edit_target(scen, kind, eid) if kind in create.EDIT_KINDS else None
        if obj is None:
            raise InvalidAction(f"沒有「{eid}」")
        made = create.find(s, eid) is not None
        out = {"kind": kind, "id": eid, "name": obj.get("name", eid), "desc": obj.get("desc", "") if isinstance(obj.get("desc"), str) else "",
               "made": made, "edited": eid in (s.get("overrides", {}).get(kind + "s") or {})}
        if kind == "item":
            out["count"] = s.get("inv", {}).get(eid, 0)
        elif kind == "location" and made:
            out["exits"] = [e["to"] for e in obj.get("exits", []) if isinstance(e, dict)]
            ids = list(dict.fromkeys([*s.get("visited", []), *out["exits"]]))
            out["options"] = [[x, scen.locations[x]["name"]] for x in ids if x in scen.locations and x != eid]
        elif kind == "quest":
            st = s.get("quests", {}).get(eid) or {}
            # 後面的階段不送（玩家只看得到已完成與目前的階段），只給總數
            out.update(status=st.get("status", ""), stage=st.get("stage", 0), stages=len(obj.get("stages", [])))
        return self.masked(out)

    def map_view(self) -> dict:
        """路線圖（0.13.0）：去過的地點與相鄰的地點；排版位置優先用工坊的連接圖（workshop_layout.json）。"""
        s, scen = self.game.state, self.game.scen
        layout = {}
        p = DATA / "worlds" / scen.world_id / workshop.LAYOUT_FILE
        if scen.world_id and p.is_file():
            try:
                layout = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                layout = {}
        return geo.map_view(scen, s, build_ctx(scen, s), layout if isinstance(layout, dict) else {})

    def routes(self, actions: list[dict]) -> list[dict]:
        """自動尋路（0.12.0）：到得了但不相鄰的地點、路線的第一站與大約耗時；「前往」不能用時是空的。"""
        s, scen = self.game.state, self.game.scen
        go = next((a for a in actions if a.get("builtin") == "go"), None)
        if not go:
            return []
        firsts = {t["ref"] for t in go["targets"]}
        per = scen.calendar.per_slot
        out = []
        for lid, path, cost in geo.reachable(scen, s, build_ctx(scen, s)):
            if f"exit:{path[1]}" not in firsts:
                continue
            slots, ticks = divmod(cost, per) if scen.calendar.ticks else (cost, 0)
            took = (f"約 {slots} 個時段" if slots else "") + (f"{ticks} {scen.calendar.tick_unit}" if ticks else "")
            out.append({"id": lid, "name": scen.locations[lid]["name"], "action": go["id"], "first": f"exit:{path[1]}",
                        "hops": len(path) - 1, "via": [scen.locations[x]["name"] for x in path[1:-1]], "took": took})
        return out

    def things(self) -> list[dict]:
        """畫面上可以點的東西（左鍵選單的對象）：{ref, kind, name, desc}。順序：自己、這裡、在場人物、環境物、
        出口、隨身物品、不在場人物。敘事裡畫底線的名稱也從這張表比對。"""
        s, scen = self.game.state, self.game.scen
        cat = items.catalog(scen)
        loc = scen.locations[s["location"]]
        ctx = build_ctx(scen, s)
        out = [{"ref": "self", "kind": "self", "name": s["player"]["name"], "desc": ""},
               {"ref": "here", "kind": "here", "name": loc["name"], "desc": location_desc(scen, s)}]
        brief = lambda c: card(scen, s, c).get("brief", "") if relations.is_known(scen, s, c) else gen._looks(scen, s, c)  # noqa: E731
        out += [{"ref": make_ref("npc", c), "kind": "npc", "name": s["npcs"][c]["name"],
                 "desc": brief(c)} for c in present_npcs(s)]
        out += [{"ref": f"foe:{f}", "kind": "foe", "name": h["name"],
                 "desc": scen.enemies.get(h["enemy"], {}).get("brief", "")}
                for f, h in s.get("foes", {}).items() if h.get("out") is None]
        for oid in geo.visible_objects(scen, s, ctx):
            o = scen.objects[oid][1]
            out.append({"ref": make_ref("object", oid), "kind": "object", "name": o["name"], "desc": o.get("desc", "")})
        for lid in geo.open_exits(scen, s, ctx):
            ex = geo.exit_info(scen, s["location"], lid)
            out.append({"ref": make_ref("exit", lid), "kind": "exit", "name": scen.locations[lid]["name"],
                        "desc": ex.get("desc", "")})
        out += [{"ref": make_ref("item", i), "kind": "item", "name": cat[i]["name"], "count": n,
                 "desc": cat[i].get("desc", "")} for i, n in s.get("inv", {}).items() if i in cat]
        out += [{"ref": make_ref("absent", c), "kind": "absent", "name": s["npcs"][c]["name"],
                 "desc": brief(c)} for c in absent_npcs(s)]
        return out

    def combat_view(self) -> dict | None:
        """戰鬥中：位階差、敵我雙方（數值狀態、瀕死、還站著）、同行者可用的招式與目前的指揮；不在戰鬥時是 None。"""
        s, scen = self.game.state, self.game.scen
        if not combat.active(scen, s):
            return None
        orders = s.get("orders", {})
        rname = lambda r: combat.name(s, combat.unit_of_ref(s, r) or "")  # noqa: E731

        def unit(u: str) -> dict:
            h = combat.unit(s, u)
            out = {"id": u, "ref": combat.ref_of(s, u), "name": h["name"], "foe": combat.is_foe(u),
                   "status": stat_list(scen, "status", h["status"], who=(s, u)), "dying": combat.dying(scen, s, u),
                   "standing": combat.standing(scen, s, u)}
            if combat.is_foe(u):
                out["brief"] = scen.enemies.get(h["enemy"], {}).get("brief", "")
            if u in s.get("party", []):
                out["moves"] = [{"id": m, "name": scen.moves[m]["name"], "desc": scen.moves[m].get("desc", ""),
                                 "targets": [{"ref": r, "name": rname(r)}
                                             for r in combat.order_targets(scen, s, u, m)]}
                                for m in combat.moves_of(scen, s, u)]
                o = orders.get(u)
                out["order"] = {**o, "move_name": scen.moves[o["move"]]["name"],
                                "target_name": rname(o["target"])} if o and o["move"] in scen.moves else None
            return out

        sides = combat.sides(scen, s)
        return {"tier": combat.tier(scen, s), "allies": [unit(u) for u in sides["ally"]],
                "enemies": [unit(u) for u in sides["enemy"]],
                "withdrawn": [combat.name(s, u) for u in s["mode"].get("withdrawn", [])]}

    def freeze(self, g: Game | None) -> None:
        """記下目前的畫面與狀態快照：佔著 lock 的長時間呼叫（回合、生成器、劇情建議）期間，
        /api/state、/api/card、/api/current、/api/turns 讀它，不必等呼叫結束、也不會讀到改到一半的狀態。"""
        if g is None:
            return
        self.view()
        self.frozen = {"game": g, "state": copy.deepcopy(g.state), "turns": len(g.turns), "turn_list": list(g.turns)}

    def view(self) -> dict:
        """畫面資料（同時記成 last_view，回合進行中的讀取請求回傳它）。"""
        self.last_view = self.masked(self._view())
        return self.last_view

    def masked(self, obj, state: dict | None = None):
        """不認識的人的真名換成稱呼（0.15.0，mask_names）。"""
        g = self.game
        return mask_names(obj, stranger_table(g.scen, state or g.state))

    def _view(self) -> dict:
        g, s, scen = self.game, self.game.state, self.game.scen
        present = present_npcs(s)
        pid, party = s["player"]["id"], s.get("party", [])
        npcs = []
        for cid, npc in s["npcs"].items():
            if not npc.get("alive", True):   # 死者在墓地
                continue
            rel = relations.to_player(scen, s, cid)
            # 不在場人物不給位置（保留巧遇感）
            known = relations.is_known(scen, s, cid)
            npcs.append({"id": cid, "ref": make_ref("npc" if cid in present else "absent", cid),
                         "name": npc["name"], "present": cid in present, "focus": cid in s.get("focus", []),
                         "minor": bool(scen.characters[cid].get("minor")),
                         "known": known,   # 0.15.0：不認識的人顯示稱呼、不給簡介（簡介可能說出身分）
                         "brief": card(scen, s, cid).get("brief", "") if known else gen._looks(scen, s, cid),
                         "summoned": any(q["npc"] == cid for q in s.get("summons", [])),
                         # 不能安排出場的原因（在場的人不必算）
                         "summon_block": None if cid in present else summon_block(scen, s, cid),
                         "temporary": is_temporary(s, cid),   # 臨時出場（可以目送離去）
                         "leaving": any(q["npc"] == cid for q in s.get("send_offs", [])),
                         "party": cid in party, "factions": faction_list(scen, npc.get("factions")),
                         **stance_fields(scen, s, cid, pid),
                         "status": stat_list(scen, "status", npc["status"], who=(s, cid)),   # 人物卡只顯示狀態
                         "rel": [rel_pair(scen, s, cid, pid), rel_pair(scen, s, pid, cid)],   # 滑鼠提示框：雙向關係
                         "tags": rel.get("tags", [])})
        npcs.sort(key=lambda n: not n["present"])
        actions, locked = [], []
        chance_on = dice_rules(scen)["show_chance"]   # 世界可以關掉成功率顯示（例如想保留懸念）
        for a in actions_now(scen, s):
            if not visible(s, a):   # 限定其他主角的行動，對這位主角完全不存在
                continue
            opts = target_options(scen, s, a)
            if not opts:
                locked.append(a["name"])
                continue
            actions.append({"id": a["id"], "name": a["name"], "hint": a.get("hint", ""), "builtin": a.get("builtin"),
                            "cost": cost_label(scen, s, a),   # 耗時（「1刻」；0.13.1，前端標在行動名稱後面）
                            "targets": [{"ref": t, "name": option_name(scen, s, a, t),
                                         "chance": success_chance(scen, s, a, t) if chance_on else None}
                                        for t in opts],
                            # 組合互動：可以搭配的物品（前端先選物品再選對象）；一般行動是空清單
                            "items": [{"id": i, "name": items.catalog(scen)[i]["name"], "count": s["inv"].get(i, 0),
                                       "use": a["with_item"][i]} for i in with_item_options(s, a)]})
        ms = g.memory_status()
        loc = scen.locations[s["location"]]
        mode = s.get("mode")
        things = self.things()
        leg = {k: (s.get("legacy") or {}).get(k, "") for k in ("ending", "summary")}
        season = season_info(scen, s)
        cat = items.catalog(scen)
        drops = [{"id": i, "name": cat[i]["name"], "count": n}
                 for i, n in trade.drops_here(s).items() if i in cat and n > 0]
        return {
            "scenario": {"id": scen.id, "name": scen.name, "world_name": scen.world_name},
            "time": time_text(scen, s), "clock": clock(scen, s),
            "location": {"id": s["location"], "name": loc["name"], "desc": location_desc(scen, s),
                         "area": loc.get("area", ""), "indoor": loc.get("indoor")},
            # 季節與天氣（世界沒有時是空字串）；weather 已套用地點固定天氣
            "environment": {"season": season["name"], "season_desc": season["desc"], "weather": current_weather(scen, s)},
            "player": {"id": pid, "name": s["player"]["name"], "status": stat_list(scen, "status", s["player"]["status"], who=(s, pid)),
                       "factions": faction_list(scen, s["player"].get("factions")),
                       "items": [t for t in things if t["kind"] == "item"]},
            "drops": drops,   # 這裡留下的東西（搜刮）
            "party": [{"id": c, "name": s["npcs"][c]["name"]} for c in party if c in s["npcs"]],
            "factions": [{"id": f["id"], "name": f["name"], "desc": f.get("desc", "")} for f in scen.factions.values()],
            "things": things,
            "routes": self.routes(actions),
            "focus": [s["npcs"][c]["name"] for c in s.get("focus", []) if c in s["npcs"]],
            "mode": {"id": mode["id"], "name": mode_name(scen, s),
                     "with": [s["npcs"][w["id"]]["name"] for w in mode["with"] if w["id"] in s["npcs"]]} if mode else None,
            "npcs": npcs, "actions": actions, "locked": locked, "ending": s.get("ending"),
            "quests": quests.visible(scen, s),   # 任務面板：接下的任務（只列目前階段）、已完成、失敗
            "offers": quests.offers(scen, s),    # 這裡接得到的委託（布告欄、委託人的「查看委託」）
            "hooks": hooks.for_player(s) if g.novel else [],   # 線索簿：故事裡出現過的伏筆
            "narration": self.narration_view(),
            "created": create.visible(s),        # AI 新增的事物（只存在這一局）
            "combat": self.combat_view(),
            "graveyard": [{"id": d["id"], "name": d["name"], "cause": d["cause"], "when": d["when"], "location": d["location"]}
                          for d in s.get("graveyard", [])],
            "summons": [{"id": q["npc"], "name": s["npcs"][q["npc"]]["name"], "reason": q.get("reason", "")}
                        for q in s.get("summons", []) if q["npc"] in s["npcs"]],
            "send_offs": [{"id": q["npc"], "name": s["npcs"][q["npc"]]["name"], "reason": q.get("reason", "")}
                          for q in s.get("send_offs", []) if q["npc"] in s["npcs"]],
            "next_chapters": self.next_chapters() if s.get("ending") else [],
            "legacy": leg if leg.get("ending") or leg.get("summary") else None,   # 這一局帶入的上一章傳承
            "upgraded_from": g.upgraded_from,
            "load_notes": g.load_notes,   # 讀檔時因世界改過而做的調整（玩一回合後清空）
            "turns": [turn_view(t) for t in g.turns[-STORY_PAGE:]],
            "turns_from": max(0, len(g.turns) - STORY_PAGE), "turns_total": len(g.turns),
            "can_redo": len(g.redo_stack),   # 撤回後可以重做的回合數
            "memory": {"window": ms["window"], "summary": ms["summary"], "summary_count": ms["summary_count"],
                       "busy": ms["busy"], "chronicle": ms["chronicle"], "log": ms["log"], "error": ms["error"],
                       "sections": [section_view(scen, x) for x in ms["sections"]]},
            "suggestions": g.suggestions,
            "settings": self.settings_view(),
            "engine": self.engine,
        }

    def next_chapters(self) -> list[dict]:
        """結局後可以接續的下一章（結局不會再變，算一次就記住；撤回、開新局時 game 換了或 ending 變了就重算）。"""
        g = self.game
        key = (id(g), json.dumps(g.state.get("ending"), ensure_ascii=False))
        if self._next_cache[0] != key:
            self._next_cache = (key, next_chapters(g.scen, g.state["player"]["id"]))
        return self._next_cache[1]

    def card_view(self, cid: str, state: dict | None = None) -> dict:
        """人物檢視：描述（全部欄位，標出不送給說書人的）、數值（主角另有背包）、與主角之間的雙向關係。不含位置。
        state：用這份狀態（回合進行中用回合開始前的快照）；沒給時用目前的遊戲狀態。"""
        s, scen = state or self.game.state, self.game.scen
        if cid not in scen.characters:
            raise InvalidAction(f"沒有「{cid}」這個人物")
        c = card(scen, s, cid)
        pid = s["player"]["id"]
        h = s["player"] if cid == pid else s["npcs"][cid]
        desc = c.get("desc") or {}
        learned = set(learned_skills(scen, h))
        out = {"id": cid, "name": h["name"], "player": cid == pid, "minor": bool(c.get("minor")),
               "gender": c.get("gender", ""), "age": h.get("age"), "brief": c.get("brief", ""),
               "desc": [{"id": f["id"], "name": f["name"], "text": desc.get(f["id"], ""), "ai": f.get("ai", True),
                         "multiline": bool(f.get("multiline"))} for f in scen.desc_defs],
               "attrs": stat_list(scen, "attrs", h), "status": stat_list(scen, "status", h["status"], who=(s, cid)),
               "skills": [dict(x, learned=x["id"] in learned) for x in stat_list(scen, "skills", h["skills"])],   # 詳細資訊只列學過的
               "path": "player" if cid == pid else f"npcs.{cid}",
               "factions": faction_list(scen, h.get("factions")),
               "faction_options": [{"id": f["id"], "name": f["name"]} for f in scen.factions.values()]}
        out["known"] = cid == pid or relations.is_known(scen, s, cid)
        if not out["known"]:   # 0.15.0：不認識的人只看得到外表類的描述，不給簡介
            looks = {f["id"] for f in gen.looks_fields(scen)}
            out["alias"] = relations.alias_of(scen, s, cid)
            out["brief"] = ""
            out["desc"] = [d for d in out["desc"] if d["id"] in looks]
        if cid == pid:
            cat = items.catalog(scen)
            inv = s.get("inv", {})
            out["items"] = [{"id": i, "name": it["name"], "value": inv.get(i, 0), "min": 0} for i, it in cat.items()]
        else:
            out.update(stance_fields(scen, s, cid, pid))
            out["party"] = cid in s.get("party", [])
            out["rel"] = [rel_pair(scen, s, cid, pid), rel_pair(scen, s, pid, cid)]
            cat = items.catalog(scen)
            # 身上的物品（隱藏的不列）
            out["inv"] = [{"id": i, "name": cat[i]["name"], "count": n} for i, n in (h.get("inv") or {}).items()
                          if n > 0 and i in cat and not cat[i].get("hidden")]
        return self.masked(out, s)

    def edit_card(self, body: dict) -> dict:
        """修改人物：文字（brief、desc）與數值（stats）一起送來時，先檢查數值、全部通過才一起套用。"""
        g = self.game
        cid = str(body.get("id") or "")
        if cid not in g.scen.characters:
            raise InvalidAction(f"沒有「{cid}」這個人物")
        if body.get("stats"):
            g.edit_stats(body["stats"])
        text = {k: body[k] for k in ("brief", "desc") if k in body}
        if text:
            g.edit_card(cid, text)
        self.autosave()
        return self.card_view(cid)

    def autosave(self) -> None:
        g = self.game
        g.autosave(AUTOSAVE)
        if g.last_messages:
            LOGS.mkdir(exist_ok=True)
            (LOGS / "last_prompt.json").write_text(json.dumps(g.last_messages, ensure_ascii=False, indent=1), encoding="utf-8")

    # --- 生命週期 ---

    def beat(self, client: str, page: str) -> None:
        self.clients[client] = {"page": page, "beat": time.time(), "bye": 0.0}

    def bye(self, client: str) -> None:
        if client in self.clients:
            self.clients[client]["bye"] = time.time()

    def alive_pages(self, now: float | None = None) -> dict[str, str]:
        """目前還開著的視窗 {client: page}。視窗送出 bye 後 5 秒內沒有新心跳（重新整理會立刻再送）就算關閉；
        長時間沒有心跳也算關閉（瀏覽器最小化時計時器會被節流，因此門檻放寬到 180 秒）。"""
        now = now or time.time()
        out = {}
        for cid, c in self.clients.items():
            closed = c["bye"] and c["bye"] >= c["beat"] and now - c["bye"] > 5
            if not closed and now - c["beat"] <= 180:
                out[cid] = c["page"]
        return out

    def watchdog(self) -> None:
        """所有視窗都關閉時自動結束。"""
        while not self.shutting_down:
            time.sleep(1)
            if self.clients and not self.alive_pages():
                log("所有視窗都已關閉，準備結束。")
                self.shutdown()

    def current(self) -> dict:
        """啟動介面顯示的「目前進度」。"""
        if not self._game:
            return {"scenario": "", "scenario_id": "", "player": "", "time": "", "turns": 0, "ending": None,
                    "no_game": True, "load_problem": self.load_problem, "pages": sorted(set(self.alive_pages().values()))}
        g, fz = self.game, self.frozen   # 回合進行中讀快照，不會讀到改到一半的狀態
        s, turns = (fz["state"], fz["turns"]) if fz and fz["game"] is g else (g.state, len(g.turns))
        return {"scenario": g.scen.name, "scenario_id": g.scen.id, "player": s["player"]["name"],
                "time": time_text(g.scen, s), "turns": turns - 1,
                "ending": (s.get("ending") or {}).get("name"),
                "load_problem": self.load_problem,
                "pages": sorted(set(self.alive_pages().values()))}

    def shutdown(self) -> None:
        if self.shutting_down:
            return
        self.shutting_down = True
        if self.stop_event:
            self.stop_event.set()
        if self.lock.acquire(timeout=10):
            try:
                if self._game:
                    self._game.wait_memory()
                    self.autosave()
            finally:
                self.lock.release()
        if self.server:
            self.server.stop()
        if self.httpd:
            threading.Thread(target=self.httpd.shutdown, daemon=True).start()


# === HTTP ===

class Handler(BaseHTTPRequestHandler):
    app: App = None  # 由 main() 設定
    server_version = f"{appinfo.NAME}/{appinfo.VERSION}"

    def log_message(self, fmt, *args):  # 靜音每筆請求的紀錄
        pass

    # --- 工具 ---

    def _host_ok(self) -> bool:
        host = (self.headers.get("Host") or "").split(":")[0]
        return host in ("127.0.0.1", "localhost")

    def send_json(self, obj, status: int = 200) -> None:
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def error(self, msg: str, status: int = 400) -> None:
        self.send_json({"error": msg}, status)

    def body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return {}
        body = json.loads(self.rfile.read(n).decode("utf-8"))
        if body is None:
            return {}
        if not isinstance(body, dict):   # 所有 POST API 都收物件；其他型別回 400，不讓 body.get 變成伺服器錯誤（0.11.2）
            raise ValueError("請求內容必須是 JSON 物件")
        return body

    def start_stream(self):
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        broken = threading.Event()
        lock = threading.Lock()   # 手動拋接的「改送完整版」由另一個請求的執行緒送出

        def send(obj):
            line = (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")
            with lock:
                if broken.is_set():
                    return
                try:
                    self.wfile.write(line)
                    self.wfile.flush()
                except OSError:  # 視窗關了或重新整理：停止生成
                    broken.set()
                    if self.app.stop_event:
                        self.app.stop_event.set()
        return send

    # --- 路由 ---

    def do_GET(self):
        if not self._host_ok():
            return self.error("forbidden", 403)
        path = self.path.split("?")[0]
        app = self.app
        try:
            if path == "/api/relations_graph":   # 人際關係圖（0.12.0）
                with app.lock:
                    return self.send_json(app.relations_graph())
            if path == "/api/map":   # 路線圖（0.13.0）
                with app.lock:
                    return self.send_json(app.map_view())
            if path == "/api/state":
                if not app.lock.acquire(blocking=False):
                    if app.frozen and app.last_view:   # 回合進行中：回傳回合開始前的畫面，不等生成結束
                        return self.send_json({**app.last_view, "busy": True})
                    app.lock.acquire()
                try:
                    return self.send_json(app.view())
                finally:
                    app.lock.release()
            if path == "/api/saves":
                return self.send_json(self.list_saves())
            if path == "/api/scenarios":
                return self.send_json(scenario_catalog())
            if path == "/api/current":
                return self.send_json({**app.current(), "engine": app.engine})
            if path == "/api/debug/prompt":
                return self.send_json(app.game.last_messages)
            if path == "/api/turns":
                g, fz = app.game, app.frozen
                # 進行中的呼叫（重寫會先拿掉最後一回合）期間讀呼叫前的回合列表，不必等它結束
                turns = list(fz["turn_list"]) if fz and fz["game"] is g else list(g.turns)
                try:
                    before = max(0, min(int(self.query().get("before", len(turns))), len(turns)))
                except ValueError:
                    raise InvalidAction("before 必須是整數") from None
                start = max(0, before - STORY_PAGE)
                return self.send_json({"turns": app.masked([turn_view(t) for t in turns[start:before]],
                                                           fz["state"] if fz and fz["game"] is g else None),
                                       "from": start})
            if path == "/api/edit_info":   # 遊戲中編輯物品、地點、任務的目前內容（0.15.0）
                q = self.query()
                with app.lock:
                    try:
                        return self.send_json(app.edit_info(q.get("kind", ""), q.get("id", "")))
                    except InvalidAction as e:
                        return self.error(str(e))
            if path == "/api/card":
                cid = self.query().get("id", "")
                fz = app.frozen
                if fz and fz["game"] is app._game:   # 回合進行中：用回合開始前的快照
                    return self.send_json(app.card_view(cid, fz["state"]))
                with app.lock:
                    return self.send_json(app.card_view(cid))
            if path == "/api/config":
                return self.send_json(app.config_view())
            if path == "/api/cards":
                return self.send_json({"cards": game_cards.list_cards(CARDS)})
            if path == "/api/card_blank":
                scen = load_scenario(DATA, self.query().get("scenario", ""), strict=False)
                return self.send_json({"card": game_cards.blank_card(scen), "fields": scen.desc_defs})
            if path.startswith("/api/workshop/"):
                return self.workshop_get(path[len("/api/workshop/"):], self.query())
            if path == "/api/setup":
                return self.send_json(app.setup_view())
            return self.serve_static(path)
        except GAME_ERRORS as e:
            return self.error(str(e))
        except Exception as e:
            traceback.print_exc()
            return self.error(f"伺服器錯誤：{e}", 500)

    def query(self) -> dict[str, str]:
        q = urllib.parse.urlsplit(self.path).query
        return {k: v[0] for k, v in urllib.parse.parse_qs(q).items()}

    # --- 工坊 ---

    def workshop_get(self, name: str, q: dict):
        if name == "names":
            return self.send_json(workshop.expr_names(DATA, q.get("world", "")))
        if name == "check_expr":
            return self.send_json({"error": workshop.check_expr(q.get("src", ""), q.get("template") == "1")})
        if name == "home":
            return self.send_json({"worlds": workshop.world_list(DATA), "trash": workshop.trash_list(DATA),
                                   "templates": ws_templates.list_templates()})
        if name == "templates":
            return self.send_json(ws_templates.list_templates())
        if name == "worlds":
            return self.send_json(workshop.tree(DATA))
        if name == "styles":   # 說書人的預設風格（default_styles.py）
            return self.send_json({"styles": [[k, v["label"]] for k, v in styles().items()],   # 工坊的預覽與「複製來改」（0.14.1）
                                   "texts": {k: {"text": v["text"], "rules": v.get("rules", [])} for k, v in styles().items()}})
        if name == "file":
            return self.send_json(workshop.read(DATA, q.get("world", ""), q.get("path", "")))
        if name == "files":   # 一次讀多個檔案（角色表）：paths 用逗號分隔
            return self.send_json([workshop.read(DATA, q.get("world", ""), p)
                                   for p in q.get("paths", "").split(",") if p])
        if name == "validate":
            return self.send_json(workshop.validate(DATA, q.get("world", "")))
        if name == "refs":
            return self.send_json(workshop.references(DATA, q.get("world", ""), q.get("path", "")))
        return self.error("not found", 404)

    def workshop_home_post(self, name: str, body: dict):
        """工坊首頁的世界管理；回傳 None 表示不是這一類的操作。"""
        app = self.app
        world = str(body.get("world") or "")
        out: dict = {"ok": True}
        if name == "open_world":
            workshop.world_dir(DATA, world)
            app.ws_backed.discard(world)
        elif name == "rename_world":
            workshop.rename_world(DATA, world, str(body.get("name") or ""))
        elif name == "delete_world":
            out["entry"] = workshop.delete_world(DATA, world)
            app.ws_backed.discard(world)
        elif name == "restore_world":
            out["world"] = workshop.restore_world(DATA, str(body.get("entry") or ""))
        elif name == "purge_trash":
            workshop.purge_trash(DATA, str(body.get("entry") or ""))
        elif name == "export_world":   # format：zip（預設）或 card（世界卡 .lorebox.json，0.14.0）
            p = (workshop.export_world_card if body.get("format") == "card" else workshop.export_world)(
                DATA, world, appinfo.EXPORTS)
            out.update(file=p.name, path=appinfo.short_path(p))
        elif name == "import_world":
            out.update(workshop.import_world(DATA, body.get("path")))
        elif name == "pick_zip":
            try:
                return {"path": models.pick_file("選擇要匯入的世界（.zip 或世界卡 .lorebox.json）",
                                                 "世界（*.zip、*.lorebox.json）|*.zip;*.lorebox.json|所有檔案 (*.*)|*.*")}
            except installer.InstallError as e:
                raise workshop.WorkshopError(str(e)) from None
        elif name == "open_backups":
            d = workshop.backups_dir(DATA, workshop.world_dir(DATA, world).name)
            d.mkdir(parents=True, exist_ok=True)
            app.open_folder(d)
        else:
            return None
        log(f"工坊：{name} {world or body.get('entry') or body.get('path') or ''}")
        return out

    def workshop_post(self, name: str, body: dict):
        home = self.workshop_home_post(name, body)
        if home is not None:
            return self.send_json(home)
        world, rel = str(body.get("world") or ""), str(body.get("path") or "")   # 型別錯的一律當字串（0.11.2）
        if name == "refs_preview":
            kind, eid = ws_refs.kind_of(rel, body)
            return self.send_json(ws_refs.remove(DATA, world, kind, eid, str(body.get("mode") or ""),
                                                 str(body.get("target") or "")))
        apply = name != "rename_id" or bool(body.get("apply"))
        if name in ("file", "create", "create_locations", "delete", "order", "new_scenario", "delete_scenario",
                    "rename_id", "create_from_card") and apply and world not in self.app.ws_backed:
            workshop.backup_world(DATA, world)   # 進入編輯後第一次修改前先備份（世界不存在時丟出錯誤）
            self.app.ws_backed.add(world)
        if name == "file":
            workshop.write(DATA, world, rel, body.get("data"))
        elif name == "create":
            rel = workshop.create(DATA, world, str(body.get("kind") or ""), str(body.get("name") or ""),
                                  body.get("scenario") or None, str(body.get("id") or ""))
        elif name == "create_locations":
            made = workshop.create_locations(DATA, world, body.get("locations"))
            rel = "、".join(made)
            log(f"工坊：AI 地點 {world}/{rel}")
            return self.send_json({"ok": True, "world": world, "paths": made, "validation": workshop.validate(DATA, world)})
        elif name == "delete":
            item = body.get("kind") == "item"   # 0.12.0：物品沒有自己的檔案，從物品清單拿掉那一筆
            if body.get("refs") in ("strip", "retarget"):
                kind, eid = ws_refs.kind_of(rel, body)
                ws_refs.remove(DATA, world, kind, eid, body["refs"], str(body.get("target") or ""), apply=True)
            elif item:
                ws_refs.delete_item(DATA, world, ws_refs.kind_of(rel, body)[1])
            if not item:
                workshop.delete(DATA, world, rel)
        elif name == "create_from_card":
            p = CARDS / str(body.get("file") or "")
            if not p.is_file() or p.resolve().parent != CARDS.resolve():
                raise workshop.WorkshopError("找不到這張人物卡")
            try:
                data = game_cards.read_card_file(p)
            except (OSError, ValueError) as e:
                raise workshop.WorkshopError(f"人物卡讀不進來：{e}") from None
            rel, notes = workshop.create_from_card(DATA, world, data)
            log(f"工坊：人物卡 {p.name} → {world}/{rel}")
            return self.send_json({"ok": True, "world": world, "path": rel, "notes": notes,
                                   "validation": workshop.validate(DATA, world)})
        elif name == "export_card":   # 工坊的人物 → data/cards 的人物卡（遊戲的自創主角、其他世界的「從人物卡匯入」都讀得到）
            data = workshop.read(DATA, world, rel)
            if not data["exists"] or not isinstance(data["data"], dict):
                raise workshop.WorkshopError(f"找不到人物：{rel}")
            sids = [sid for sid, _ in workshop.scenario_files(workshop.world_dir(DATA, world))]
            if not sids:
                raise workshop.WorkshopError("這個世界還沒有劇本：先新增一個劇本才能匯出人物卡")
            scen = load_scenario(DATA, f"{world}.{sids[0]}", strict=False)
            p = game_cards.write_card(scen, game_cards.card_of_character(data["data"]), CARDS)
            log(f"工坊：匯出人物卡 {world}/{rel} → {p.name}")
            return self.send_json({"ok": True, "file": p.name, "path": appinfo.short_path(p)})
        elif name == "ai_world":   # AI 生成世界（0.14.0）：草稿（game_worldgen.generate_world）經過預覽、修改後建立
            draft = body.get("draft") if isinstance(body.get("draft"), dict) else {}
            files = worldgen.world_files(ws_templates.load(str(draft.get("template") or ws_templates.BLANK)), draft)
            world = ws_templates.create_from_files(DATA, files, str(draft.get("name") or ""))
            log(f"工坊：AI 生成世界 {world}")
            return self.send_json({"ok": True, "world": world, "validation": workshop.validate(DATA, world)})
        elif name == "rename_id":
            kind, old, new = str(body.get("kind") or ""), str(body.get("id") or ""), str(body.get("new") or "").strip()
            res = ws_refs.rename(DATA, world, kind, old, new, apply=apply)
            if not apply:
                return self.send_json({"ok": True, **res})
            log(f"工坊：改 ID {world}/{old} → {new}")
            return self.send_json({"ok": True, **res, "validation": workshop.validate(DATA, world),
                                   "path": res["moves"][0][1] if res["moves"] else ""})
        elif name == "order":
            rel = "world.json"
            workshop.set_order(DATA, world, str(body.get("kind") or ""), body.get("ids"))
        elif name == "new_world" and body.get("template"):   # 從範本新增：同名自動改名
            world = ws_templates.create_world(DATA, str(body["template"]), str(body.get("name") or ""),
                                              str(body.get("id") or ""))
        elif name == "new_world":
            world = workshop.create_world(DATA, str(body.get("name") or ""), str(body.get("id") or ""),
                                          body.get("copy_from") or None)
        elif name == "new_scenario":
            rel = workshop.create_scenario(DATA, world, str(body.get("name") or ""), str(body.get("id") or ""),
                                           body.get("copy_from") or None)
        elif name == "delete_scenario":
            after = workshop.delete_scenario(DATA, world, str(body.get("id") or ""))
            log(f"工坊：刪除劇本 {world}/{body.get('id')}")
            return self.send_json({"ok": True, "continued_by": after, "validation": workshop.validate(DATA, world)})
        else:
            return self.error("not found", 404)
        log(f"工坊：{name} {world}/{rel}")
        return self.send_json({"ok": True, "world": world, "path": rel,   # 新建時是產生的世界 ID、檔名或劇本 ID
                               "validation": workshop.validate(DATA, world), "note": WORKSHOP_NOTE})

    # --- 推論引擎與模型（環境設定） ---

    def setup_post(self, name: str, body: dict):
        app = self.app
        if name == "llama_check":
            backend = str(body.get("backend") or "")
            try:
                app.releases[backend] = installer.llama_release(backend, GITHUB_API)
            except installer.InstallError as e:
                return self.error(str(e))
            return self.send_json(app.releases[backend])
        extra = {}
        file = str(body.get("file") or "")
        try:
            if name == "llama_install":
                app.setup_llama_install(str(body.get("backend") or ""))
            elif name == "model":
                app.setup_model(file)
            elif name == "model_add":
                extra = app.model_add(str(body.get("url") or ""), str(body.get("name") or ""), str(body.get("desc") or ""))
            elif name == "model_import":
                extra = app.model_import(str(body.get("path") or ""), str(body.get("name") or ""),
                                         str(body.get("desc") or ""), bool(body.get("copy")))
            elif name == "model_pick":
                return self.send_json({"path": models.pick_file()})
            elif name == "model_edit":
                app.model_edit(file, body.get("values"))
            elif name in ("model_remove", "model_delete", "model_activate"):
                getattr(app, name)(file)
            elif name == "cancel":
                app.job_cancel.set()
            else:
                return self.error("not found", 404)
        except installer.InstallError as e:
            return self.error(str(e))
        return self.send_json({**app.setup_view(), **extra})

    def serve_static(self, path: str):
        # 單一頁面 /；其他是 web_ 開頭的 JS／CSS
        rel = PAGES.get(path.rstrip("/") or "/", path.lstrip("/"))
        if not WEB_FILE.fullmatch(rel):   # 只送出 src 裡 web_ 開頭的網頁檔（單層，沒有子資料夾）
            return self.error("not found", 404)
        f = WEB / rel
        if not f.is_file() or f.suffix not in STATIC_TYPES:
            return self.error("not found", 404)
        data = f.read_bytes()
        if f.suffix == ".html":   # 遊戲名稱與版本只在 app.json 寫一次，送出網頁時代入
            data = (data.decode("utf-8").replace("{{APP_TITLE}}", appinfo.TITLE).replace("{{APP_NAME}}", appinfo.NAME)
                    .replace("{{APP_VERSION}}", appinfo.VERSION)
                    .replace("{{UI_ATTRS}}", configfile.ui_html_attrs(self.app.cfg)).encode("utf-8"))
        self.send_response(200)
        self.send_header("Content-Type", STATIC_TYPES[f.suffix])
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        if not self._host_ok() or self.headers.get("X-LoreBox") != "1":
            # 先讀掉（小的）請求內容再拒絕：沒讀完就關連線時，Windows 會送 RST，對方收不到 403
            n = int(self.headers.get("Content-Length") or 0)
            if 0 < n <= 1 << 20:
                self.rfile.read(n)
            return self.error("forbidden", 403)
        path = self.path.split("?")[0]
        app = self.app
        try:
            body = self.body()
            if path == "/api/heartbeat":
                app.beat(str(body.get("client", "anon")), str(body.get("page", "game")))
                return self.send_json({"ok": True, "engine": app.engine, "ui": configfile.ui_style(app.cfg)})
            if path == "/api/bye":
                app.bye(str(body.get("client", "anon")))
                return self.send_json({"ok": True})
            if path == "/api/shutdown":
                self.send_json({"ok": True})
                threading.Thread(target=app.shutdown, daemon=True).start()
                return
            if path == "/api/stop":
                if app.stop_event:
                    app.stop_event.set()
                return self.send_json({"ok": True})
            if path in ("/api/turn", "/api/reroll"):
                return self.stream_turn(body, reroll=path == "/api/reroll")
            if path in ("/api/relay", "/api/relay_reset"):
                relay = app.llm if getattr(app.llm, "kind", "") == "manual" else None
                if relay is None:
                    return self.error("目前的敘事來源不是手動拋接")
                if path == "/api/relay":
                    relay.submit(str(body.get("text") or ""), str(body.get("id") or ""))
                else:
                    relay.reset()
                return self.send_json({"ok": True})
            if path == "/api/narrative/key":
                nar.write_secret("api_key", str(body.get("key") or ""))
                if nar.source_kind(app.cfg) == "api" and not app.offline:   # 使用中的連線 API 立即換上新金鑰
                    try:
                        app.restart_engine()
                    except Busy as e:   # 金鑰已經存好了：不要回報成失敗（玩家會以為沒存而重試）
                        return self.send_json({**app.config_view(),
                                               "notice": f"金鑰已儲存，但現在還不能換上（{e}）；"
                                                         "等目前的操作結束後，到「推論引擎」重新載入"})
                return self.send_json(app.config_view())
            if path == "/api/settings":
                return self.settings(body)
            if path == "/api/config":
                changed = app.save_config(body.get("values"))
                return self.send_json({**app.config_view(), "changed": changed})
            if path == "/api/engine/restart":
                app.restart_engine()
                return self.send_json({"ok": True, "engine": app.engine})
            if path.startswith("/api/workshop/"):
                return self.workshop_post(path[len("/api/workshop/"):], body)
            if path.startswith("/api/setup/"):
                return self.setup_post(path[len("/api/setup/"):], body)

            if not app.lock.acquire(timeout=0.5):
                return self.error("正在處理上一個操作，請稍候", 409)
            try:
                return self.locked_post(path, body)
            finally:
                app.lock.release()
        except Busy as e:
            return self.error(str(e), 409)
        except GAME_ERRORS as e:
            return self.error(str(e))
        except Exception as e:
            traceback.print_exc()
            return self.error(f"伺服器錯誤：{e}", 500)

    def locked_post(self, path: str, body: dict):
        app = self.app
        # 開新局、讀檔、刪存檔在沒有可玩的劇本時也能用；其他操作需要進行中的遊戲（沒有時回報原因）
        g = app._game if path in ("/api/new", "/api/load", "/api/delete_save", "/api/card_import",
                                  "/api/generate", "/api/assist", "/api/ai_world") else app.game
        if path in ("/api/undo", "/api/redo"):
            rec = g.undo() if path == "/api/undo" else g.redo()
            if rec is None:
                return self.error("沒有可撤回的回合" if path == "/api/undo" else "沒有可重做的回合")
            app.autosave()
            return self.send_json(app.view())
        if path == "/api/suggest":
            if not app.ready:
                return self.error(f"模型尚未就緒：{app.engine['message']}")
            app.freeze(g)   # 呼叫模型期間，讀取畫面的請求用呼叫前的快照（不必等）
            try:
                g.suggest()
            finally:
                app.frozen = None
            return self.send_json(app.view())
        if path == "/api/assist":   # 工坊的 AI 輔助（0.13.0）：補齊空白、亂數名稱、潤飾
            if not app.ready:
                return self.error(f"模型尚未就緒：{app.engine['message']}")
            sid = str(body.get("scenario") or "")
            if not sid:
                return self.error("這個世界還沒有劇本：先新增一個劇本才能使用 AI")
            scen = load_scenario(DATA, sid, strict=False)
            app.freeze(g)
            try:   # 取樣參數用各項輔助自己的（潤飾要穩定、取名要多樣）
                return self.send_json(gen.assist(app.llm, scen, body))
            except gen.GenerateError as e:
                return self.error(str(e))
            finally:
                app.frozen = None
        if path == "/api/ai_world":   # 一句話生成世界（0.14.0）：回傳草稿，工坊預覽後才建立
            if not app.ready:
                return self.error(f"模型尚未就緒：{app.engine['message']}")
            app.freeze(g)
            try:
                tpls = ws_templates.list_templates()
                out = worldgen.generate_world(app.llm, str(body.get("idea") or ""), tpls, ws_templates.load,
                                              app.cfg["sampling"].get("suggest", {}))
            except (gen.GenerateError, workshop.WorkshopError) as e:
                return self.error(str(e))
            finally:
                app.frozen = None
            return self.send_json(out)
        if path == "/api/generate" and body.get("kind") == "card":   # AI 生成人物（完整人物卡，0.14.0）
            if not app.ready:
                return self.error(f"模型尚未就緒：{app.engine['message']}")
            sid = str(body.get("scenario") or "")
            if not sid:
                return self.error("這個世界還沒有劇本：先新增一個劇本才能使用 AI")
            scen = load_scenario(DATA, sid, strict=False)
            app.freeze(g)
            try:
                avoid = [str(x) for x in body.get("avoid") or [] if isinstance(x, str)][:40]
                return self.send_json(worldgen.generate_card(app.llm, scen, str(body.get("idea") or ""),
                                                             {**app.cfg["sampling"].get("suggest", {}), "max_tokens": 1500},
                                                             avoid=avoid))
            except gen.GenerateError as e:
                return self.error(str(e))
            finally:
                app.frozen = None
        if path == "/api/generate":
            if not app.ready:
                return self.error(f"模型尚未就緒：{app.engine['message']}")
            sid = str(body.get("scenario") or "")
            scen = load_scenario(DATA, sid, strict=False) if sid else app.game.scen   # 沒有劇本也沒有遊戲時回報原因
            menu = gen.aftermath_menu(scen, g.state) if not sid else None
            sampling = app.cfg["sampling"].get("suggest", {})
            app.freeze(g)   # 工坊的 AI 生成可能要好幾分鐘：遊戲畫面的讀取不必等
            try:
                out = gen.generate(app.llm, scen, str(body.get("kind") or ""), str(body.get("idea") or ""),
                                   str(body.get("context") or ""), {**sampling, "max_tokens": 1500}, menu)
            except gen.GenerateError as e:
                return self.error(str(e))
            finally:
                app.frozen = None
            return self.send_json(out)
        if path == "/api/save":
            name = "".join(ch for ch in (body.get("name") or time.strftime("%Y%m%d_%H%M%S")) if ch not in '\\/:*?"<>|').strip()
            if not name:
                return self.error("存檔名稱無效")
            if saves.is_autosave_name(name):
                return self.error(f"「{name}」是自動存檔專用的名稱，請換一個")
            dest = SAVES / f"{g.scen.id}__{name}.json"
            if dest.exists() and not body.get("overwrite"):   # 畫面確認後帶 overwrite 再送一次
                return self.send_json({"error": f"已經有名為「{name}」的存檔", "exists": True, "name": name}, 409)
            g.wait_memory()
            g.save(dest)
            return self.send_json({"ok": True, "name": name})
        if path == "/api/load":
            p = self.save_path(body)
            if p is None:
                return self.error("找不到存檔")
            if g:
                g.wait_memory()
            try:
                app.game = Game.load(p, DATA, app.llm, app.cfg)
            except Exception as e:   # 目前的遊戲不受影響
                log(f"讀檔失敗：{p.name}\n{traceback.format_exc()}")
                return self.error(f"這個存檔讀不進來：{load_error_text(e)}")
            app.load_problem = ""
            return self.send_json(app.view())
        if path == "/api/card":
            return self.send_json({"card": app.edit_card(body), "view": app.view()})
        if path in ("/api/summon", "/api/summon_cancel"):
            npc = str(body.get("npc") or "")
            if path == "/api/summon":
                g.summon(npc, str(body.get("reason") or "")[:100])
            else:
                g.cancel_summon(npc)
            app.autosave()
            return self.send_json(app.view())
        if path in ("/api/send_off", "/api/send_off_cancel"):
            npc = str(body.get("npc") or "")
            if path == "/api/send_off":
                g.send_off(npc, str(body.get("reason") or "")[:100])
            else:
                g.cancel_send_off(npc)
            app.autosave()
            return self.send_json(app.view())
        if path in ("/api/order", "/api/order_cancel"):
            npc = str(body.get("npc") or "")
            if path == "/api/order":
                g.set_order(npc, str(body.get("move") or ""), str(body.get("target") or ""))
            else:
                g.cancel_order(npc)
            app.autosave()
            return self.send_json(app.view())
        if path in ("/api/quest_accept", "/api/quest_accept_cancel"):
            qid = str(body.get("quest") or "")
            if path == "/api/quest_accept":
                g.accept_quest(qid)
            else:
                g.cancel_accept_quest(qid)
            app.autosave()
            return self.send_json(app.view())
        if path == "/api/narration":   # 遊戲裡改說書人設定（0.13.0）：只影響這一局
            g.set_narration(body.get("values"))
            app.autosave()
            return self.send_json(app.view())
        if path == "/api/save_as_world":
            return self.send_json({"world": g.save_as_world(DATA, str(body.get("name") or ""))})
        if path == "/api/create":
            fields = body.get("fields")
            if not isinstance(fields, dict):
                return self.error("fields 必須是物件")
            out = g.create_entity(str(body.get("kind") or ""), fields)
            app.autosave()
            return self.send_json({"created": out, "view": app.view()})
        if path == "/api/created_remove":
            names = g.remove_created(str(body.get("id") or ""))
            app.autosave()
            return self.send_json({"removed": names, "view": app.view()})
        if path == "/api/entity_add":   # 玩家新增人物、物品、地點（0.15.0）
            fields, card_ = body.get("fields") or {}, body.get("card")
            if not isinstance(fields, dict) or (card_ is not None and not isinstance(card_, dict)):
                return self.error("fields、card 必須是物件")
            out = g.add_entity(str(body.get("kind") or ""), fields, card_)
            app.autosave()
            return self.send_json({"created": out, "view": app.view()})
        if path == "/api/known":   # 知道這個人的名字了（0.15.0）
            g.mark_known(str(body.get("id") or ""))
            app.autosave()
            return self.send_json(app.view())
        if path == "/api/edit":   # 玩家修改物品、地點、任務（0.15.0）
            g.edit_entity(str(body.get("kind") or ""), str(body.get("id") or ""), body.get("values"))
            app.autosave()
            return self.send_json(app.view())
        if path == "/api/card_import":
            p = CARDS / str(body.get("file") or "")
            if not p.is_file() or p.resolve().parent != CARDS.resolve():
                return self.error("找不到這張人物卡")
            scen = load_scenario(DATA, str(body.get("scenario") or ""), strict=False)
            try:
                card, notes = game_cards.import_card(scen, game_cards.read_card_file(p))
            except (OSError, ValueError) as e:
                return self.error(f"人物卡讀不進來：{e}")
            return self.send_json({"card": card, "notes": notes})
        if path == "/api/card_export":
            p = g.export_card(CARDS, clean_name(body.get("name")), str(body.get("id") or ""))
            return self.send_json({"file": p.name})
        if path in ("/api/quest_abandon", "/api/quest_abandon_cancel"):
            qid = str(body.get("quest") or "")
            if path == "/api/quest_abandon":
                g.abandon_quest(qid)
            else:
                g.cancel_abandon_quest(qid)
            app.autosave()
            return self.send_json(app.view())
        if path == "/api/export":
            out = g.export(str(body.get("format") or "md"), bool(body.get("with_input", True)),
                           bool(body.get("with_rolls", False)))
            return self.send_json({"file": out.name, "path": appinfo.short_path(out)})
        if path == "/api/export_legacy":
            lp = LEGACY / str(body.get("file") or "")
            if not lp.is_file() or lp.resolve().parent != LEGACY.resolve():
                return self.error("找不到這份傳承")
            out = game_export.export_legacy(lp, appinfo.EXPORTS)
            return self.send_json({"file": out.name, "path": appinfo.short_path(out)})
        if path == "/api/open_exports":
            appinfo.EXPORTS.mkdir(parents=True, exist_ok=True)
            app.open_folder(appinfo.EXPORTS)
            return self.send_json({"ok": True})
        if path == "/api/delete_save":
            p = self.save_path(body)
            if p is None:
                return self.error("找不到存檔")
            appinfo.remove_file(p)
            return self.send_json({"ok": True})
        if path == "/api/new":
            sid = body.get("scenario") or (g.scen.id if g else "")
            if not sid:
                return self.error("請選擇劇本")
            if g:
                g.wait_memory()
                app.autosave()
            legacy = None
            if body.get("legacy"):
                lp = LEGACY / str(body["legacy"])
                if not lp.is_file() or lp.resolve().parent != LEGACY.resolve():
                    return self.error("找不到這份傳承")
                legacy = game_export.read_legacy(lp)
            custom = body.get("custom")   # 自創主角的人物卡（見 /api/card_blank、/api/card_import）
            if custom is not None and not isinstance(custom, dict):
                return self.error("自創主角的人物卡格式不對")
            try:
                game = Game(load_scenario(DATA, sid, strict=False), app.llm, app.cfg, protagonist=body.get("protagonist") or "",
                            player_name=clean_name(body.get("player_name")), legacy=legacy, custom=custom)
            except ValueError as e:   # 人物卡不合規定、主角不在劇本裡：目前的遊戲不受影響
                return self.error(str(e))
            app.game = game
            app.load_problem = ""
            game.start_planning()   # 劇本沒寫骨架時在背景請 AI 規劃（第一回合開始前套用）
            return self.send_json(app.view())
        return self.error("not found", 404)

    def settings(self, body: dict):
        app = self.app
        if "debug" in body:
            app.debug = bool(body["debug"])
        return self.send_json(app.settings_view())

    def save_path(self, body: dict) -> Path | None:
        if saves.is_autosave_name(body.get("name", "")):
            return AUTOSAVE if AUTOSAVE.is_file() else None
        p = SAVES / f"{body.get('scenario') or self.app.game.scen.id}__{body.get('name', '')}.json"
        if not p.is_file() or SAVES.resolve() not in p.resolve().parents:
            return None
        return p

    def list_saves(self) -> list[dict]:
        out = []
        names = dict(list_scenarios(DATA))
        files = []
        for p in [AUTOSAVE, *SAVES.glob("*__*.json")]:
            try:   # 列清單的同時檔案可能剛被刪掉（另一個請求、玩家在檔案總管刪除）：略過
                files.append((p, p.stat().st_mtime))
            except OSError:
                continue
        for p, mtime in sorted(files, key=lambda f: f[1], reverse=True):
            if p == AUTOSAVE:
                sid, name = saves.file_scenario(p) or "", saves.AUTOSAVE_NAME
            else:
                sid, name = p.stem.split("__", 1)
            item = {"scenario": sid, "name": name, "scenario_name": names.get(sid, sid),
                    "time": time.strftime("%m-%d %H:%M", time.localtime(mtime))}
            try:   # 讀檔顯示主角與回合數；壞掉的存檔照樣列出，讀取時才報錯
                data = json.loads(p.read_text(encoding="utf-8"))
                sm = data.get("summary")
                if not isinstance(sm, dict):   # 第 1 版存檔沒有 summary：從最後的快照取
                    last = data["turns"][-1].get("state") or data["initial_state"]
                    sm = {"player": last["player"]["name"], "turns": len(data["turns"]) - 1,
                          "ending": (last.get("ending") or {}).get("name")}
                item.update(player=sm["player"], turns=sm["turns"], version=data.get("version"), ending=sm.get("ending"))
            except FileNotFoundError:
                continue
            except Exception:
                item["broken"] = True
            out.append(item)
        return out

    def stream_turn(self, body: dict, reroll: bool):
        app = self.app
        if not app.ready:
            return self.error(f"模型尚未就緒：{app.engine['message']}", 503)
        if not app.lock.acquire(timeout=0.5):
            return self.error("正在處理上一個操作，請稍候", 409)
        relay = None
        try:
            g = app.game
            app.freeze(g)   # 先記下回合開始前的畫面（回合進行中別的請求用）
            stop = app.stop_event = threading.Event()
            send = self.start_stream()
            on_token = lambda t: send({"type": "token", "text": t})  # noqa: E731
            on_event = send   # 重寫中（{"type": "rewrite", "attempt", "max"}）：畫面清掉重播
            relay = app.llm if getattr(app.llm, "kind", "") == "manual" else None
            if relay:   # 畫面顯示 Prompt，玩家貼回後由 /api/relay 送回；等待期間送 ping，視窗關了才會察覺並取消
                relay.on_prompt = lambda p: send({"type": "relay", **p})
                relay.on_wait = lambda: send({"type": "ping"})
            try:
                if reroll:
                    rec = g.reroll(on_token, stop, on_event)
                else:
                    text = str(body.get("text") or "").strip()
                    forced = None
                    if body.get("action"):
                        forced = {"action": body["action"], "target": body.get("target") or "self"}
                        if body.get("item"):
                            forced["item"] = str(body["item"])
                        if body.get("goal"):   # 自動尋路的最終目的地（0.12.0）
                            forced["goal"] = str(body["goal"])
                        text = text or f"（{body.get('label') or body['action']}）"
                    if not text:
                        raise InvalidAction("請輸入行動")
                    mode = str(body.get("mode") or "act")
                    if mode not in INPUT_MODES:
                        raise InvalidAction(f"不認得的輸入模式「{mode}」")
                    rec = g.play(text, on_token, forced=forced, stop=stop, defer_memory=True, mode=mode,
                                 before_narrate=lambda r: send({"type": "verdict", "turn": app.masked(turn_view(r))}),
                                 on_event=on_event)
                # 回合已經定案：之後產生建議、整理記憶、存檔時，別的讀取請求拿回合結束後的畫面
                app.freeze(g)
                send({"type": "done", "turn": app.masked(turn_view(rec))})
                if not stop.is_set():   # 回合後整理：劇情建議＋AI 新增事物的偵測（一次呼叫）
                    auto = app.settings_view()["suggestions"] == "auto"
                    if auto and getattr(app.llm, "can_json", False):
                        send({"type": "suggesting"})
                    try:
                        after = g.after_turn(suggest=auto)
                        if auto:
                            send({"type": "suggestions", "options": app.masked({"text": after["suggestions"]})["text"]})
                        if after["created"]:
                            send({"type": "created", "items": after["created"]})
                        if after.get("changes"):
                            send({"type": "changes", "turn": app.masked(turn_view(g.turns[-1]))})
                        if after.get("backstage"):
                            send({"type": "backstage", "backstage": after["backstage"]})
                    except Exception as e:   # 回合本身已經成立：任何錯誤都只提示，照樣整理記憶與存檔
                        if not isinstance(e, LLMError):
                            traceback.print_exc()
                        send({"type": "notice", "message": f"回合後整理（建議選項、新事物）失敗：{e}"})
                g.start_memory()
                app.autosave()
            except ConfirmNeeded as e:   # 重行動沒有關鍵字：回合不成立，畫面問玩家「執行」或「只是對話」
                it = e.intent
                send({"type": "confirm", "label": e.label, "text": str(body.get("text") or "").strip(),
                      "action": it["action"], "target": it.get("target") or "self", "item": it.get("item"),
                      "goal": it.get("goal")})
            except GAME_ERRORS as e:
                send({"type": "error", "message": str(e)})
            except (Cancelled, KeyboardInterrupt):   # 狀態已由 Game 還原，回合不成立
                send({"type": "cancelled", "message": "已取消重寫，保留原本的敘事" if reroll else "已取消這一回合"})
            except Exception as e:   # 串流已經開始，不能再回一份 HTTP 錯誤：在串流裡回報（回合狀態已由 Game 還原）
                traceback.print_exc()
                send({"type": "error", "message": f"伺服器錯誤：{e}"})
            send({"type": "state", "view": app.view()})
        finally:
            if relay:
                relay.on_prompt = relay.on_wait = None
            app.stop_event = None
            app.frozen = None
            app.lock.release()


# === 啟動 ===

class Server(ThreadingHTTPServer):
    """連線佇列加大：預設 5，網頁同時發出多個請求（例如工坊一次檢查很多個運算式）時，Windows 會直接拒絕多出來的連線。"""
    request_queue_size = 64


def find_app_browser() -> Path | None:
    """找支援 --app 模式的 Chromium 系瀏覽器（Edge、Chrome、Brave）：先查系統登錄的 App Paths，再查常見安裝路徑。"""
    names = {"msedge.exe": r"Microsoft\Edge\Application", "chrome.exe": r"Google\Chrome\Application",
             "brave.exe": r"BraveSoftware\Brave-Browser\Application"}
    if os.name == "nt":
        import winreg
        for exe in names:
            for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
                try:
                    with winreg.OpenKey(hive, rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe}") as k:
                        p = Path(winreg.QueryValue(k, None).strip('"'))
                        if p.exists():
                            return p
                except OSError:
                    pass
    for exe, sub in names.items():
        for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"), os.environ.get("LOCALAPPDATA")):
            if base and (Path(base) / sub / exe).exists():
                return Path(base) / sub / exe
    return None


def open_window(url: str) -> None:
    """用 Chromium 系瀏覽器的 app 模式開成獨立視窗（沒有網址列），找不到時改用預設瀏覽器。
    使用遊戲資料夾裡的專用設定檔（_cache/browser），不會碰到玩家平常用的瀏覽器設定、歷史紀錄與擴充功能。
    網頁快取放到 _cache/temp/browser 並限制大小，啟動時跟著 temp 清掉（網頁檔都在本機，快取幫助很小）。"""
    exe = find_app_browser()
    if exe:
        log(f"以 {exe.name} 開啟遊戲視窗")
        appinfo.BROWSER_PROFILE.mkdir(parents=True, exist_ok=True)
        subprocess.Popen([str(exe), f"--app={url}", "--window-size=1320,880",
                          f"--user-data-dir={appinfo.BROWSER_PROFILE}", "--no-first-run", "--no-default-browser-check",
                          f"--disk-cache-dir={appinfo.BROWSER_CACHE}", f"--disk-cache-size={BROWSER_CACHE_MB << 20}",
                          "--disable-sync", "--disable-extensions"],
                         # 瀏覽器自己的訊息（GPU、擴充功能之類）不要混進 app.log 或主控台
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        webbrowser.open(url)


def main() -> int:
    appinfo.clear_temp()
    appinfo.sandbox()
    if sys.stdout is None:  # pythonw 沒有主控台：輸出寫到記錄檔
        LOGS.mkdir(parents=True, exist_ok=True)
        sys.stdout = sys.stderr = open(LOGS / "app.log", "w", encoding="utf-8", buffering=1)
    else:
        for stream in (sys.stdout, sys.stderr):
            stream.reconfigure(encoding="utf-8", errors="replace")

    ap = argparse.ArgumentParser(description=f"{appinfo.TITLE} 網頁版")
    ap.add_argument("--offline", action="store_true", help="不載入模型")
    ap.add_argument("--no-browser", action="store_true", help="不自動開啟視窗")
    ap.add_argument("--port", type=int)
    ap.add_argument("--config", type=Path)
    args = ap.parse_args()

    cfg_path = (args.config or appinfo.CONFIG).resolve()
    lock = appinfo.InstanceLock(cfg_path)
    if not lock.acquire():
        url = lock.running_url()
        if not url:
            log(f"{appinfo.NAME} 已經在執行，但還沒有回應；請稍候再試，或先關閉另一個 {appinfo.NAME}")
            return 1
        log(f"{appinfo.NAME} 已經在執行，改為開啟它的視窗：{url}")
        if not args.no_browser:
            open_window(url)
        return 0
    cfg = appinfo.load_config(args.config)   # data\config.json 不存在或損毀時自動重建
    try:
        app = App(cfg, args.offline, cfg_path)
    except (ValueError, FileNotFoundError) as e:
        log(str(e))
        return 1
    Handler.app = app

    base_port = args.port or int(cfg.get("web", {}).get("port", 8765))
    for port in range(base_port, base_port + 20):
        try:
            app.httpd = Server(("127.0.0.1", port), Handler)
            break
        except OSError:
            continue
    else:
        log("找不到可用的連接埠")
        return 1
    app.httpd.daemon_threads = True
    url = f"http://127.0.0.1:{port}/"
    lock.write(url)
    log(f"{appinfo.TITLE} 網頁版：{url}")

    if not args.offline:
        threading.Thread(target=app.start_engine, daemon=True).start()
    threading.Thread(target=app.watchdog, daemon=True).start()
    if cfg.get("web", {}).get("open_browser", True) and not args.no_browser:
        open_window(url)
    try:
        app.httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        app.shutdown()
    log("已結束。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
