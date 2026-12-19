# LoreBox 專案交接筆記（給下一個 AI 對話）

> **最後更新**：2026-12-19（**0.15.0「0.14.1 試玩回饋版」完成，0.13.0～0.15.0 已全部推上 GitHub（2026-12-19，main 與 origin/main 一致）**（之後推送仍要先問使用者）：git `0.15.0-1`～`0.15.0-6`，加欄位，存檔仍是第 5 版。內容見 CHANGELOG [0.15.0]。**下一步：等使用者試玩 0.15.0**；有模型時照 ROADMAP 0.15.0 的未勾選項實測）
> **0.15.0 的實作重點**（2026-12-19）：
> - **時刻**：`game_chrono.parse_hhmm`、`check_starts`；`Calendar.starts`（分鐘）、`clock(slot, tick)`、`clock_fields`；`game_scenario.slot_entry` 接受 2～3 格、`slot_start`、`meta["slot_starts"]`；`game_state.clock_expr` 併進運算式 `time`（hour／minute／clock，沒有時刻是 -1）。
> - **地點排序**：`ORDER_KEYS = ("characters", "locations", "scenarios")`；載入器照 `order.locations` 排地點；`ws_refs._value_kind` 認得 `order.*`；前端 `moveEntity(w, kind, e, dir)`（連按排隊，每次讀最新的 `curWorld()`）。
> - **認識與稱呼**（`game_relations`）：`is_known`（主角、`state["known"]`、雙方任一方向關係非初始值或有標籤）、`fallback_alias`、`alias_of`（`state["epithets"]`）、`display_name`、`clean_alias`。**`state["aliases"]` 已經被 game_create 用來存合併重複的名稱**，稱呼才叫 `epithets`。回合後整理 `build_aftermath_request(strangers=…)` 多 `names_learned`、`epithets`，`Game._apply_names` 檢查（稱呼不能含真名的任兩個字）。說書人在 `build_turn_message` 拿到【主角還不認識的人】真名＝「稱呼」；意圖解析與 `guard_focus` 認得稱呼。
> - **遮名**：集中在 `app.py`：`stranger_table`、`mask_names(obj, table)` 只換 `MASK_KEYS` 的文字欄位，`MASK_SKIP`（narration、input、id、ref…）不碰——ID 常常就是中文名，絕不能遮。`App.view()`、`card_view`、`relations_graph`、`/api/turns`、串流事件、`edit_info` 都經過 `App.masked`。**故事正文不遮**（說書人照稱呼寫）。不認識的人的 `brief` 換成外貌描述（`game_generate._looks`、`LOOK_WORDS`）。
> - **玩家新增與覆寫**：`game_create.add_by_player`（origin `player`、touched／reviewed、`_clamp_stats`、人物直接加進 `known`）；`state["overrides"]` 多 `items`／`locations`／`quests`（`TEXT_EDIT_KEYS`、`edit_target`、`_apply_text_overrides`，由 `sync` 疊上與還原）；撤回／重做時 `Game` 先把 overrides 帶進新狀態再 `sync`（文字修改不隨撤回還原）。`Game.add_entity`／`mark_known`／`edit_entity`（`_edit_exits`、`_edit_quest`，結構只限 created 裡的）。`sys_saves` reconcile 過濾 `known`、`epithets`、新的 overrides。
> - **共用訊息框**：`web_app.js` 的 `ask(kind, msg, opts)`（排隊，`dialog.lb-ask`），`LB.alert`／`confirm`／`prompt` 都回傳 Promise；**前端已經沒有原生 alert／confirm／prompt，新程式一律 `await LB.confirm(...)`**。`canLeave` 可以回傳 Promise（`LB.show` 會等）。web_ui 測試的替身是 `LB.confirm = async () => true`。
> - **工坊**：`presetPreview` 改成直接把風格文字顯示在說書人口氣／寫作規則（不觸發事件就不寫檔；使用者一修改就清掉 preset、寫入全文）；`control()` 的函式選項在 focus 時重讀；`slots` 控制項整列寬（`build` 的 `full`）＋開始時刻；`.note` 與 ⓘ 可以用 `\n` 分行。
> - **遊戲畫面**：`openAdd(kind)`／`fillAdd`／`addAI`／`addCard`／`addNow`（`#dlg-add`）、`openEdit(kind, id)`／`editNow`（`#dlg-edit`，`/api/edit_info`）、`markKnown(cid)`；入口在 `openMenu` 的 sysItems、`mapActions` 的「編輯…」、任務詳情、`#card-known`。`/api/card_export {name, id}` 匯出任何人物（`game_cards.current_card(scen, state, cid)`）。
> - **測試**：429 項單元與伺服器 API＋離線腳本＋24 項瀏覽器測試全過。`tests\test_v015.py` 是新的；web_ui 新增 `test_1c_dialogs`、`test_4h_player_add_and_edit`，`test_6e` 改測預設風格帶入、地點 ↑↓、時段、季節選單。
> **之前的最後更新**：2026-12-19（**0.14.1「0.14.0 試玩回饋修正版」完成，只提交在本機、還沒推上 GitHub**（推送要先問使用者；0.13.0、0.13.1、0.14.0 也還沒推）：git `0.14.1-1`～`0.14.1-4`，小幅改格式（只加欄位），存檔仍是第 5 版。內容見 CHANGELOG [0.14.1]。**下一步：等使用者試玩 0.14.1**；有模型時照 ROADMAP 0.14.1 的未勾選項實測）
> **0.14.1 的實作重點**（2026-12-19）：
> - **曆法**：`game_chrono.Calendar` 多了 `week`、`week_start`、`holidays`（`_holidays` 轉成 `{name, doy, rest, desc}`），方法 `weekday_no(day)`／`weekday`／`holiday(day)`／`is_rest(day)`；`FIELDS` 有 `weekday`、`holiday`。`game_state.day_kind(scen, day)` 併進運算式的 `time`（`weekday`、`weekday_no`、`holiday`、`rest`），`clock()` 也帶出。說書人環境的【今天】在 `game_prompts.environment_text`。
> - **行程**：一律用 `game_state.scheduled_location(scen, state, cid, day, slot, opens)`：覆寫之外的順序是手寫時段（休息日只看 `schedule.rest`，`written_slots`）→ AI 行程（`state["plans"][cid]`，同一天才算）→ `default`；未知地點跳過、關閉的往下一層、都不行是 `away`。`refresh_npc_locations` 與 `game_rules._schedule_leaves` 都用它。地點 `open` 由 `location_open` 計算（運算式錯誤時視為開放）。`game_scenario.SCHEDULE_SPECIAL = ("rest", "ai")`，驗證在 `_check_schedule`。
> - **AI 排行程**：`game_plans`（`due`、`build_request`、`parse`、`apply`、`describe`，`MAX_NPCS = 6`，目標是下一個時段那天）。`Game._aftermath` 在 `_apply_changes` 之後呼叫 `_plan_day()`（一次 `complete_json`，失敗只記一行說明），結果寫在 `record["plans"]` 與 `state["plans"]`，`_commit()` 後撤回、重做自然還原。**刻意不顯示在玩家畫面**（不在場人物的位置本來就不給玩家看），只在 `debug_state` 與回合紀錄。開關：人物卡 `schedule.ai` 優先，否則 world `ai.schedule`。**存檔版本沒加**：`sys_saves` 的 reconcile 會補上空的 `plans` 並過濾不存在的人物、時段、地點。
> - **AI 生成人物**：`game_worldgen.name_hint(rng, avoid)` 指定名字開頭字，`generate_card(..., avoid, rng)` temperature 至少 1.0，撞名時用 `random_names` 換；前端送本次生成過的名字。`game_generate.FILL_MAX = 60`、`POLISH_MAX = 40`，token 隨欄位數增加。
> - **前端**：關係圖浮動框 `web_game.relPop`（`.rg-pop`）；`LB.info` 不再聽 focus。工坊 `renderList` 頂層清單（`!d.scenario`）放進 `#tree`（`S.listSide`），`showTab` 只在非清單的 single 分頁隱藏 `#side`；`table()` 的 `colWidth`（`LONG_COL` 的長欄位伸縮，其餘固定寬度，沒有長欄位加 `fit`）；`AITools.fieldsOf` 收表格文字格子（key 是格子的 `data-fp`，測試掛勾 `Workshop.aiFields()`）；keyed 表格的 `keyed.keep`（行程表保留 `rest`／`ai`）；`presetPreview`（`/api/workshop/styles` 回傳 `texts`）。
> - **測試**：415 項單元與伺服器 API＋離線腳本＋22 項瀏覽器測試全過。`tests\test_calendar.py` 是新的；web_ui 新增 `test_6d_workshop_week_schedule`、`test_6e_workshop_widths_and_preset`。
> **之前的最後更新**：2026-12-19（**0.14.0「向 Myriad 靠近」完成，只提交在本機、還沒推上 GitHub**（推送要先問使用者；0.13.0、0.13.1 也還沒推）：git `0.14.0-1`～`0.14.0-7`，改格式、存檔第 5 版。內容見 CHANGELOG [0.14.0]。**下一步：等使用者試玩 0.14.0**。
> **0.14.0 的實作重點**（2026-12-19）：
> - **焦點**：意圖 prompt 加【正在交談的對象】；`game_prompts.guard_focus`（接在 `guard_custom` 後，`tool_intent_eval check` 也套用）。劇情建議的候選由 `game_generate` 與 `game_suggest` 共用，排除觀察、等待、邀請同行等操作型行動。
> - **物品轉移**：`game_transfer`（不碰 LLM）。回合後整理 `transfers`，`Game._apply_changes` 檢查後套用、記在回合紀錄 `transfers`，不通過的寫進更正。世界 `ai: {items, verdict}`（`game_scenario.AI_KEYS`／`AI_DEFAULTS`，`Scenario.ai`）。`game_trade` 只剩 `inv`、贈送、搜刮；`ware:` ref 種類已無行動使用（`REF_KINDS` 還留著）。
> - **敘事數值**：`game_adjust`（`step_of`、`open_stats`、`apply(scen, state, rows, rng)`→`(done, rejected, deltas)`、`parse_relay`）。`sheet` 每項 `ai: true | {"step": N}`（`STAT_KEYS` 加 `ai`，`_check_sheet` 驗證）。`build_aftermath_request(adjust=…)`；`record["adjust"]`，hidden 的帶 `"hidden": True` 不顯示。
> - **AI 裁定**：`game_prompts.VERDICTS`、`verdict_of(scen, state, raw, target)`；意圖 schema 在 `scen.ai["verdict"]` 且 `other` 可選時加 `outcome`／`why`。`turn_view["verdict"]`，前端 `renderVerdict`。
> - **工坊共用元件**（批 4 盤點後的結果；新寫的編輯器請沿用）：
>   - **ListPanel**：`listShell(cls)` → `{side, ul, count, mk(text, title, fn, op, extra), search(value, onInput, placeholder)}`；`litem(label, brief, active)`、`setLitem`。清單檔用 `renderList`（物品、招式、敵人、行動、事件、關鍵字、任務、結局），一筆一檔用 `entityPanel(w, kind)`（人物、地點）與 `scenarioPanel(w)`。工具鈕用 `data-op`（add／copy／up／down／del／rename／card／ai…），UI 測試靠它找按鈕。
>   - **FieldRow**：`Forms.build` 產生 `.flabel`（標籤）＋`.field-tools`（{…}、條件、AI、🎲）＋控制項＋說明，`LABEL_MAX = 150`。
>   - **SheetTable**：`table()` 的 `.table-tools`（＋新增一列、改 ID…），`tr.picked` 是選取列。
>   - **Dialog**：`web_app.js` 的 `dialogHead(dlg)`（`decorate` 時把第一個 h2／h3 包進 `.dlg-head` 並加 ✕）；底部按鈕放 `.btns` 或 `.dlg-btns`（靠右）。按鈕只用 `mini`、一般、`primary`、`link`。
> - **Myriad 功能**：`game_worldgen`（`generate_card`、`generate_world`→草稿、`world_files(tpl, draft)`→檔案）；`ws_templates.create_from_files`；世界卡 `ws_workshop.export_world_card`／`import_world`（`.json` 走 `_read_world_card`，共用 `_install_world`）；`game_cards.write_card`／`card_of_character`。API：`/api/ai_world`、`/api/generate {kind: "card"}`、`/api/workshop/ai_world`、`/api/workshop/export_card`、`export_world {format: "card"}`。前端 `aiWorld`／`fillWorldDraft`、`aiCharacter`／`cardPreview`、`exportCharacterCard`。
> - **模型清單**：`default_models_catalog.py` 24 款（12 組一般／無審核），`sys_config.PRESETS[].models` 前兩個是該檔次的首選。檔名都用 HF API `/api/models/<repo>/tree/main` 確認過；分割檔（`-00001-of-0000N`）下載器不支援，不要放進清單。
> - **測試**：400 項單元與伺服器 API＋離線腳本＋20 項瀏覽器測試全過。E2B 實機 `tool_playtest --judge` 在 `_logs\playtest\20261219_130303_0.14.0`：評審平均 赤焰龍谷 3.06／太虛仙途 2.69／星見學園 2.31（0.13.0：3.31／2.75／2.56，只跑一次）；赤焰龍谷反問 31%（0.13.0 17%）；「其他」的 AI 裁定 E2B 只回答成功或無需判定，從未判失敗。`tool_playtest` 的紀錄沒有記 adjust／transfers，要評估得補記。
> **之前的最後更新**：2026-12-19（**0.13.1 試玩回饋修正版完成，只提交在本機、還沒推上 GitHub**（推送要先問使用者；0.13.0 也還沒推）：git `0.13.1-1`～`0.13.1-3`，內容見 CHANGELOG [0.13.1]。**下一步：等使用者試玩 0.13.1**；`intent_cases.json` 的新案例還沒用真實模型跑 `tool_intent_eval`）  
> **0.13.1 的實作重點**（2026-12-19）：
> - **格式**：`faction_categories`／陣營 `category` 刪除（`game_relations.stance_detail` 照清單順序 `(i, j, s)` 取第一組）；`game_scenario.PERSONS = ("third", "second", "first")`；新狀態 `met`（`game_state.mark_met`，開局與每回合 `resolve` 後加入在場人物；reconcile、debug_state 都認得）。
> - **後端**：`App.relations_graph` 節點只含 `met` ∪ 在場 ∪ 與主角有記錄關係者；`app._expr_max` 讓 `stat_list(who=(state, cid))` 算出運算式上限；`game_rules.cost_label` 給 `/api/view` 的 `actions[].cost`；內建「檢視」改名「觀察」，分刻度世界預設 `ticks: 1`；`game_prompts.guard_custom`（在 `guard_look` 之後）。
> - **改 ID**：`ws_refs.KINDS` 擴充到 16 種，`REMOVE_KINDS` 只有人物、地點、物品；關係在運算式裡會被推成 `("attr", "relation")`，`_ok` 接受 tuple。`tests\test_examples.test_rename_every_kind` 每種各改一次。前端表格設 `renameKind` 就在 id 欄後多一個「改 ID」欄（`renameEntry(kind, row)`）。
> - **前端**：工坊 `control()` 的 `select` 支援 `dflt`；遊戲對象選單 `turnItems`／`sysItems`；任務對話框 `#dlg-quest`（`openQuest`）；說書人設定在 `web_settings.renderGameNarration`，改了 `LB.emit("view", v)`；離開確認在 `web_menu` 的 `leaveOk()`。
> - **測試**：388 項單元與伺服器 API＋離線腳本＋20 項瀏覽器測試全過。
> **之前的最後更新**：2026-12-18（**0.13.0 小說系統版完成，只提交在本機、還沒推上 GitHub**（推送要先問使用者）：git `0.13.0-1`～`0.13.0-10`，改格式、存檔第 4 版。內容見 CHANGELOG [0.13.0]，實作重點見下方。**下一步：等使用者試玩 0.13.0**；ROADMAP 留著「`show_chance`／`show_numbers` 要不要預設關閉」待試玩後決定，1.0.0 前只剩真正 4 GB 顯示卡驗證）  
> **0.13.0 的實作重點**（2026-12-18；功能清單見 CHANGELOG）：
> - **新狀態**（`game_state.new_state`，`sys_saves` 的 reconcile 都認得）：`visited`、`hooks`、`director`、`skeleton`／`act`、`agendas`（AI 補的動機）、`narration`（玩家改的說書設定，只存和世界不同的欄位）。全部跟著撤回、重做走。
> - **規則模組**：`game_hooks`（伏筆池：`apply(state, turn, new, progress)` 由回合後整理呼叫；常數 `MAX_ACTIVE`、`MAX_AGE`、`MIN_NEW_GAP`、`DUPLICATE`；`render_pool` 給說書人、`for_player` 給線索簿（不含 `truth`）；手動拋接用 `RELAY_REQUEST`／`parse_relay`）、`game_skeleton`（幕次、`until` 判定、`needs_report`→回合後整理的 `act_complete`、AI 規劃 `plan_request`／`clean_plan` 檢查專有名詞）、`game_director`（`due`／`decide`／`update`，亂數 `rng_for(state, turn)`；通用劇情牌在 `default_director.json`）、`game_heavy`（`ConfirmNeeded`、內建重行動 `HEAVY_BUILTINS` 與同義詞 `default_heavy.json`）、`game_prose`（重複率與 `QuoteFixer`）。路線圖資料 `game_geo.map_view`，前端排版 `web_layout.js` 和工坊共用。
> - **說書設定**：一律用 `game_scenario.narration_settings(scen, state)`（世界 → 劇本 → 存檔的 `narration`）；`Game.set_narration` 驗證後 `_commit()`；API `POST /api/narration`。
> - **任務接取**：`game_quests.offers(scen, state)`（布告欄或委託人在場才 `accepting`）放在 `/api/view` 的 `offers`，沒有另開 `/api/board`；線索簿也在 view 的 `hooks`。
> - **重行動確認**：`Game.play` 丟 `ConfirmNeeded`，API 回 `confirm`，前端彈「執行／只是對話」，選了用 `mode` 重送（`act` 或 `say`）。`tool_playtest` 遇到一律用 `say` 重送並記錄在報告。
> - **工坊 AI 輔助**：`game_generate.assist(llm, scen, body)`（`fill`／`names`／`polish`），`/api/assist` 需要已開的世界；前端 `AITools`，手動拋接或模型沒就緒時停用並寫原因（`#scr-workshop.no-ai`）。AI 補的數值經 `_clean` 夾在範圍內，套用前一律預覽。
> - **實測**：`tool_playtest --judge`；0.12 基準在 `_logs\playtest\20261218_211428_基準0.12`（評審平均 赤焰龍谷 2.62、太虛仙途 2.69、星見學園 2.06；赤焰龍谷反問 36%），0.13.0 結果在 `_logs\playtest\20261218_230048_0.13.0`：評審平均 赤焰龍谷 3.31、太虛仙途 2.75、星見學園 2.56（三個都進步，意外感仍最低 1.5～2.25）；赤焰龍谷反問降到 17%；伏筆推進率 18～30%、28 回合內都沒有揭曉、只有赤焰龍谷到第 2 幕，導演每局安排 2～3 次，重行動確認每局 1～2 次；赤焰龍谷有 4 回合人稱不一致。
> - **測試**：382 項單元與伺服器 API＋離線腳本＋20 項瀏覽器測試。`tests\test_novel.py` 的 `GameNovelTests` 會先拿掉範例世界的骨架、權重事件與動機，讓測試不受內容變動影響。
> **之前的最後更新**：2026-12-16（**0.12.0 功能版完成並推上 GitHub**：自動尋路、結局與人物圖鑑、情境健康度面板、人際關係圖、工坊引用分種類與刪除物品、實測檢查改進，git `0.12.0-1`～`0.12.0-5`；0.11.1、0.11.2 也一起推上去了。工作流程：Claude 自行分批、批與批之間不停，見第 3 節。**下一步是 1.0.0，開工前先問使用者**）  
> **2026-12-18 狀態**：使用者暫停 Myriad（`workspace\Myriad`），LoreBox 回到主線。本機資料夾重新接上 GitHub（main，`0.12.0-5`，提交身分是 repo 內設定的 GitHub noreply 信箱）；HANDOFF.md、ROADMAP.md 從 `src\doc_*.md` 搬到根目錄（還沒提交，連結在 0.13.0-1 修正）。**下一版 0.13.0 的規劃已和使用者定案，見 ROADMAP「0.13.0」**：移除終端機版、圖鑑、成人內容設定；移動按鈕與路線圖；任務只能在布告欄或委託人那裡接；意圖的輕重行動；從 Myriad 移植伏筆池、NPC 動機、敘事導演、劇情骨架、說書人風格與視角、重複偵測、引號統一、AI 評審；工坊版面與 AI 輔助。**開工前先讓使用者看過 ROADMAP 的分批**。使用者偏好「可控且清楚」：AI 只提議，程式記錄與檢查，玩家和創作者看得到、改得到。  
> **2026-12-16 使用者決定**：①太虛仙途、星見學園從「使用者的世界」改為**內建範例世界**，和赤焰龍谷一樣納入 git、各有範本（`src\tpl_太虛仙途.py`、`tpl_星見學園.py`），三個世界展示不同功能（見下方「範例世界」）；②**引擎不做任何內容限制**（成人內容、角色年齡），交給創作者；③刪除舊的「每批回報、等繼續」流程。以下較早的紀錄裡「兩個世界未納入 git、不要提交」的說法已經不適用。  
> **2026-12-14 重排**（歷史紀錄；原 0.11.0～0.13.0 已在 12-15 合併成 0.11.0）：使用者重申六項核心目標（見第 2 節開頭），依 0.8.0 檢視結果把所有待辦重新編排成 **0.9.0 格式定稿與規則引擎 → 0.10.0 AI 層 → 0.11.0 遊戲畫面 → 0.12.0 工坊 → 0.13.0 範本與實機驗證 → 1.0.0**，一個層級一個版本，避免同一檔案跨版本反覆修改（細節見 `src/doc_ROADMAP.md`）。**1.0 前世界與存檔都不需向下相容**（存檔不寫升級函式）；`data\worlds` 的世界（含使用者的太虛仙途、星見學園）與 `data\saves` 可直接轉換或覆蓋，**不必先問**（仍不納入 git）。  
> **當前狀態**：**0.12.0 功能版已完成**（`app.json` 為 0.12.0，2026-12-16，世界格式與存檔格式不變；見 CHANGELOG [0.12.0]，實作重點見下方）。「版本待排」已清空，1.0.0 前只剩用真正的 4 GB 顯示卡驗證；**1.0.0 開工前先和使用者確認**。**0.11.2 修正版已完成**（`app.json` 為 0.11.2，2026-12-16，不改格式；見 CHANGELOG [0.11.2]）。**0.11.1 修正版已完成**（2026-12-16，2026-12-16，不改格式；修正清單見 CHANGELOG [0.11.1]，實作重點見下方）。**0.11.0 已完成**（原 0.11.0～0.13.0 合併成一版，2026-12-15 推上 GitHub）。以下是較早的紀錄：**0.9.0 已完成**（`app.json` 為 0.9.0，git 記錄 `0.9.0-1`～`0.9.0-7`，2026-12-14 已推上 GitHub）；**0.10.0「AI 層」也已完成**（2026-12-15，git `0.10.0-1`～`0.10.0-5`，已隨 0.11.0 推上 GitHub；實作重點見下方）。0.8.0（git `0.8.0-1`～`0.8.0-13`，2026-12-14 已推上 GitHub）0.8.0 是戰鬥與生死（世界格式變更）加上 0.7.x 試玩回饋要改格式的部分（時段＋天色、安排出場限制在人物卡、陣營類別、排序、角色表欄位預設與詳細資料），細節見 CHANGELOG。0.7.4 用使用者新增的兩個世界 `data\worlds\太虛仙途`、`星見學園` 跑真實模型修正；**這兩個世界是使用者的、未納入 git，不要提交**；改格式時直接轉換它們（不必先問）。0.9.0「格式定稿與規則引擎」分批做、每批回報後等使用者說「繼續」（回報一律用繁體中文）：①格式總整理（`0.9.0-1`）、②載入器容錯（`0.9.0-2`）、③任務＋④交易（`0.9.0-3`，新模組 `game_quests.py`、`game_trade.py`）、⑤ AI 新增事物（`0.9.0-4`，`game_create.py`：生成物只存在存檔，由 `create.sync` 疊到記憶體裡的 Scenario，`Game.state` 是會自動重疊的 property）已完成；⑥ 自創主角（`game_cards.py`，保留 id `$custom`，人物卡存在 `state["custom_card"]`、同樣由 `create.sync` 疊上）＋⑦ 等待被打斷（`_resolve` 依時段交界切段、事件新增 `interrupt`）（`0.9.0-5`）已完成；⑧ 存檔第 3 版（`sections`／`digest` 取代 `summaries`，不支援第 2 版）＋⑨ API（`/api/create`、`/api/created_remove`、人物卡、自創主角開新局）（`0.9.0-6`）已完成；⑩ 赤焰龍谷加上任務、商店、贈禮與 `generate`，使用者的兩個世界加上貨幣（`0.9.0-7`）已完成。**12-14 定案**：「章」＝劇本；「節」＝每次壓縮大綱的那段回合，存檔存節列表、AI 只收合併摘要；節壓縮時順便判定生成物與錯誤，刪除與合併由程式依互動紀錄做最後決定（取代時間清除規則）；生成物只存在存檔，可「另存為新世界」，不寫進原世界、`inherit` 不加 `created`；節標題由程式產生。敘事來源細節已於 12-15 定案（見 ROADMAP 0.10.0）。0.9.0 的細節已依 ROADMAP 的建議全部定案（使用者：「全照建議即可」）。戰鬥的數值平衡還沒用真實模型驗證。
> **0.12.0 的實作重點**（2026-12-16；功能清單見 CHANGELOG）：
> - **自動尋路**：`game_geo.route(scen, state, ctx, src, dst)` 是以出口耗時為權重的 Dijkstra（`_hop_cost`：出口的 `time`／`ticks`，沒寫用前往行動的耗時，再沒有就 1 個時段），略過 `when` 不成立的出口，沒有地圖時回傳 `[src, dst]`；`reachable` 給畫面的 `routes`。`game_rules._resolve(..., goal)` 在一般的前往之後沿 `path[1:MAX_HOPS]` 繼續走：每站 `_fire_events(entered=True)`，有事實的事件（`interrupt` 不為 false）、開戰、倒下就設 `interrupted` 並加「在〇〇停了下來」；每一段各自 `advance_time`／`tick_statuses`；最後的 `_fire_events` 用 `entered and not stopped_here` 避免同一站觸發兩次。`MAX_HOPS = 6` 固定（刻意不做 `travel.max_hops`，不改格式）。`route_step` 也改用 `geo.route`。前端 `routesBox` 送 `{action, target: 第一站, goal}`。
> - **圖鑑**：`game_gallery.py`（`note`／`forget`／`add`／`overview`），檔案 `appinfo.GALLERY\<world_id>.json`；`Game.gallery_dir` 為 None 時停用（`tool_playtest` 用）。回合成立後 `record["gallery_new"] = {kind: [ids], "_data": …}`，撤回時 `forget`、重做時 `add`。`tests\_paths.PROTECTED` 有 `gallery`。AI 新增的人物（`ai_` 開頭）不收錄。
> - **情境健康度**：`Game._fit_budget` 依 `tok_ratio` 記 `record["prompt_parts"]`（七個部分）與 `record["budget"]`；`turn_view` 送 `prompt_parts`／`budget`／`trimmed_tail`；`web_game.renderHealth`（顏色取 CSS 變數 `PART_COLORS`），區塊 `h4[data-fold=game.health]` 預設收合。
> - **關係圖**：`App.relations_graph()`（節點、只含 `describe` 文字與立場的邊、陣營立場；隱藏數值不送）；`web_game.openRelGraph`／`drawRelGraph`（SVG，一對人物一條線，單向才畫箭頭）。
> - **工坊引用分種類**（`ws_refs.py`）：`_value_kind`（依欄位名稱：`LOC_KEYS`／`CHR_KEYS`／`ITEM_KEYS`；`schedule` 底下是地點；`to` 在 `exits` 底下是地點、否則是人物；`id` 看檔案種類與 `playable`）、`_key_kind`（上一層是 `inventory`／`items`／`shop`… 是物品，`rel`／`relations` 是人物）、`_spans` 回傳每個位置的種類（`npcs.X`／`inv.X`、比較另一邊是 `location`／`here.id`／`npc.id`／`with_item`、`inv['X']`）。`_ok(kind, got)`：推不出（None）的照舊處理並標 `unsure`。`find`／`_rewrite`／`_strip`／`_strip_top` 都帶 `kind` 與檔案種類 `fkind`；`kind=None` 時和以前一樣不分種類。物品：`delete_item`、`_own_item_hit`（自己的那一筆不算引用）、改指向後 `_tidy_shops`；`kind_of(rel, body)` 接受 `{kind: "item", id}`，`app.py` 的 delete 對物品不刪檔。前端表格欄位的 `onDelete`（回傳 true 表示接手）、`deleteItem`、`Refs.remove(path, name, ent)`。
> - **實測**：`tool_playtest` 的反問只算對象 NPC 的台詞（引號前 24 字內最近的名字是對象，不越過上一段引號）；`--repeat N` 寫 `run<i>\`，`write_aggregate` 取平均與最小／最大值。**0.12.0 沒跑 `--repeat 2` 基準**（意圖評測有跑：5/6）。
> - **測試穩定性**：按鈕符號 `icons()` 在 MutationObserver 回呼裡同步執行（以前用 rAF 晚一個畫格，造成地點圖拖曳、存檔刪除的點擊偏移）；`web_ui` 的手動拋接等 40 秒、`ws_home` 重試。
> **0.11.2 的實作重點**（2026-12-16；修正清單見 CHANGELOG）：
> - **範例世界**：三個世界＋`mini` 由 `tests\test_examples.py`（通用檢查）與 `tests\test_fuzz.py`（固定種子的隨機操作：撤回、重做、存讀檔、取消、重寫、安排出場、目送、生成與移除、改數值、接任務、開戰；每步檢查狀態＝快照、生成物同步、回合數與節）涵蓋。
> - **故事連貫性**：`src\tool_playtest.py` 用 E2B（4G 檔次）把三個範例世界各玩一份固定劇本、逐回合自動檢查（問玩家、人稱、截斷、亂碼、簡體、外貌、反問、數值方向、重複），報告在 `_logs\playtest\<時間>_<tag>`，`--rescan` 只重跑檢查。說書人輸出經 `game_prompts.clean_narration`（世界設定沒用到的外文字母與模板殘片、引號外問玩家的結尾句）再 `trim_to_sentence`（結局也收，手動拋接只清不截）。以人物為對象的回合，訊息尾端加【某某上次說過的話】（`last_said_text`，從回合紀錄找引號前 24 字內有名字的台詞，不存檔）。關係分級的事實寫「升為／降為」。
> - **前端**：`LB.info` 滑鼠移上去或點一下都能開（點開的要再點一次或點旁邊才關）；`LB.start` 對整個 body 跑一次 `LB.decorate`（`decorate` 可以重複呼叫）。按鈕符號由 `web_app.js` 的 `ICONS`（按鈕文字→符號）設定 `data-ico`，CSS `::before` 顯示，`textContent` 不變；新按鈕的文字在表裡就會自動有符號。
> **0.11.1 的實作重點**（2026-12-16；修正清單見 CHANGELOG）：
> - **節檢查跟著回合走**：`Game._apply_reviews()` 在 `play()` 的 try 裡套用（只改狀態），回合成立後 `_mark_reviews()` 記 `review.applied_at`＝套用它的回合；`trim_sections_after_undo` 撤回到那一回合之前時把 review 重設成未套用。重寫敘事先 `_drop_turn_created` 再寫、失敗時整個還原。
> - **手動拋接**：`ManualRelay.on_wait` 每 `WAIT_BEAT` 秒在串流送 `ping`，視窗關掉時寫入失敗會設 `stop_event`、整回合取消；貼回要帶 Prompt id（`submit(text, pid)`）。`App.freeze(g)` 讓 `/api/generate`、`/api/suggest` 期間讀取請求拿呼叫前的快照。
> - **工坊引用**（`ws_refs.py`）：`ROW_KEYS` 決定什麼欄位指向它時整列拿掉，`REQUIRED_KEYS` 只標成手動修改，`LABEL_KEYS`（`name`）改 ID 時不動；清單項目沒寫 id 時，前端在改名稱前把原 ID 填進 id 欄（`freshRows`：新增、複製的不算）。
> - **AI 層**：`mem.corrections_of(sections)`（最後一節的 `review.errors`）放進說書人訊息【更正（以系統狀態為準）】；意圖解析列出在場人物身分（`_identity`），`normalize_intent` 把不以人物為對象的行動選了人物改成「其他」＋那個人，`guard_look` 把對人說話的「檢視」改成「其他」。`tests\intent_cases.json` 有 6 個長局誤判案例（E2B：5/6），`tool_intent_eval check` 也套用 `guard_go`／`guard_look`。
> - **其他**：`create._traces` 讓移除過的生成物 ID 不重用；`sys_saves._reconcile_created` 把連著已刪除地點的 AI 事物改連起點；`Game._calibrate_from_turns` 讀檔後重算 `tok_ratio`；自動反向出口不帶 `desc`。
> **0.11.0 的實作重點**（2026-12-15 完成；功能清單見 CHANGELOG）：
> - **遊戲畫面**（`web_game.js`）：任務、AI 新增事物（`.is-new`，可移除）、搜刮、交易視窗（`tradeOptions` 把內建的買賣、贈送、索取、偷竊行動依人物分組，選一項就當作這回合的行動送出；`card_view` 的 `inv`／`shop`）、節列表（`app.section_view`，點選用 `jumpToTurn` 載入較早的回合）、另存為新世界、輸入模式（`localStorage` 的 `lorebox.inputMode`）、手動拋接視窗（串流的 `relay` 事件；`ManualRelay.reset()` 會重送完整版）、無 AI 版面（`#composer.no-ai`）。開新局的自創主角是 `$custom`（`web_menu.js` 的 `CUSTOM`）。
> - **工坊**（`web_workshop.js`）：`AIHelp`（欄位旁的 AI，結果先進預覽框）、`CondHelp`（條件產生器，`parse`／`toExpr`，看不懂的維持文字）、`Refs`（刪除與改 ID 共用的對話框，預覽有序號，晚回來的舊結果不顯示）；`updateButtons()` 要重新啟用生成中畫出來的按鈕。驗證的每個錯誤帶 `effect`（`skip`／`fatal`，`ws_workshop._play_effect` 用遊玩模式載入判斷）。
> - **引用**（`ws_refs.py`）：用 `ast` 找完整名稱（值、鍵、`Attribute.attr`、字串常數、效果欄位的鍵），敘述文字只回報不改；`rename`／`remove`（strip／retarget）都先預覽、`apply=True` 才寫入；地點改指向後 `_tidy_exits` 清掉指回自己與重複的出口。改 ID 不更新存檔。
> - **範本**（`ws_templates.py`）：`src\tpl_<範本>.py` 是 `ast.literal_eval` 讀的純資料，檔名要通過 `ws_workshop.known_file`；同名自動改名（名稱加「（2）」，ID 從新名稱產生）。「空白世界」範本就是新建世界的空白起點。`tests\test_memory_workshop.test_templates` 檢查 `tpl_赤焰龍谷.py` 和世界同步：**改了赤焰龍谷要執行 `src\tool_make_template.py 赤焰龍谷`**。
> - **4G 實測後的調整**：`game_prompts.route_step`（意圖不是移動、但輸入要去不相鄰的地點時走第一站，裁定加「還沒到目的地」）；`Game.tok_ratio`（依模型回報的 prompt tokens 校正 `estimate_tokens`，限制 0.7～1.5 倍、不存檔）；`Game._reply_tokens` 讓預算和實際的 `max_tokens` 一致。長局實測腳本放在 `_logs\play4g` 的紀錄旁沒有納入專案（用 `tests\_paths` 保護存檔、結束時還原 `config.json`）。
> - **測試**：`web_ui.ws_home` 直接用 `LB.show('workshop', {home: true})`，避免上一個測試刪掉世界後工坊退回首頁、和點「☰」互相競爭。
> **0.10.0 的實作重點**（2026-12-15 完成；使用者授權照 Claude 的建議自行連續完成，定案見 ROADMAP 0.10.0；功能清單見 CHANGELOG）：
> - **敘事來源**（`eng_narrative.py`）：介面同 `LLMClient`（`complete`／`complete_json`／`stream`／`last_stats`）加上 `kind`（local／api／manual）與 `can_json`；無 AI 是 `Game.llm = None`。`nar.can_json(llm)` 決定能不能做 JSON 呼叫（意圖、建議、回合後整理、節、生成器），不能時意圖當作「其他」、建議列可用行動、不在背景摘要。連線 API 只送 `ApiClient.API_KEYS` 裡的參數；拒答丟 `Refused`（`LLMError` 的子類，回合照常還原）。金鑰 `appinfo.SECRETS`（測試由 `_paths` 設 `LOREBOX_SECRETS` 改到暫存資料夾）。App 的 `start_engine` 依 `narrative.source` 分流，`running_narrative` 判斷要不要重載。**手動拋接的設定選項刻意不列**（畫面在 0.11.0）。
> - **回合後整理**：`Game.after_turn(suggest)` 一次 JSON 呼叫＝建議（含 `tone`）＋新事物偵測（`game_generate.build_aftermath_request`），建檔記在 `turns[-1]["created"]`；`reroll` 會拿掉沒互動過的。App 回合串流在 `done` 之後呼叫它（送 `suggestions`、`created`）。
> - **節**：`sections[i] = {from, to, title, text, threads, review}`，`text` 只有那一節；`digest = {upto_section, early, text}`（`digest_of(sections, early)`）；壓縮是一次 JSON（`build_section_request`／`parse_section`），合併摘要太長時再一次 `complete` 濃縮（`condense_range`）。`review.verdicts` 背景產生，**下一回合開始時** `Game.apply_reviews()` 用 `apply_review(..., only=那一節新增的)` 套用並 `_commit()`。手動拋接用【節摘要】區塊（`_relay_section`，只看互動紀錄）。`game.memory.review = "touched"` 時不看模型判定。
> - **說書人**：`foreshadow_text`（事件 hint、任務下一步、未解伏筆）放每回合尾端；`trim_to_sentence` 與 `max_tokens` 軟上限（`length.max × 1.5 + 80`）；地點分層 `locations_layered`／`nearby_text`；超出預算時一次略去 `summary_chunk` 回合並設 `_early_chunk`，`pending_chunk(early=True)` 提早壓縮。
> - **其他**：輸入模式 `play(mode=)`／`parse_intent(mode=)`（`INPUT_MODES`）；`eng_hardware.vram_warning`（係數以 E2B＋4 GB 可順跑校準）；`sys_config` 的 `text` 欄位型別與 `narrative_restart`；`tool_intent_eval.py`。
> **0.9.0 的實作重點**（給 0.10.0 以後的對話；功能清單見 CHANGELOG）：
> - **新模組**：`game_quests.py`（任務，`state["quests"]`，進度在 `rules._resolve` 合併數值前由 `quests.update` 判定，`fresh` 旗標在 update 結尾清掉＝剛變成目前階段的那一回合不算）、`game_trade.py`（交易，ref 種類 `ware:<人物>.<物品>`／`offer:<人物>.<物品>`）、`game_create.py`（AI 新增事物）、`game_cards.py`（自創主角與人物卡）。
> - **疊加機制**：AI 新增事物（`state["created"]`）與自創主角卡（`state["custom_card"]`）只存在存檔，由 `create.sync(scen, state)` 疊到記憶體裡的 Scenario（先拿掉上次疊的，並清 `scen._edges` 快取）。`Game.state` 是 property，setter 會自動 sync；`Game.load` 對每份快照先 sync 再 `reconcile`。**改 Scenario 內容的新功能要記得這件事**，否則撤回、讀檔後會殘留或消失。
> - **自創主角**：id `$custom`（不是識別字，世界用不到）。`new_state(custom=…)`；`protagonist="$custom"`＋傳承包時用包裡的 `custom_card`。只套 `*`／`$player` 關係規則、`for` 自然排除。
> - **長時間行動**：`_resolve` 用 `_segments` 依時段交界切段，段與段之間只檢查 `day`／`slot` 事件（`_fire_events(time_only=True)`），有 `fact` 且 `interrupt` 不是 false、開戰或主角倒下就停；回合結果的 `ticks` 是實際經過的時間、`crossed` 是全部經過的時段。移動不切段。
> - **節**（定案）：「章」＝劇本；每次壓縮的那段回合＝一節，`Game.sections`／`Game.digest`，標題由程式產生（`game_memory.section_title`），撤回時退回。**0.9.0 暫時的差異**：摘要請求仍是累加式，每節 `text` 是到那一節為止的整份摘要、`digest_of` 取最後一節；0.10.0 改成每節只寫自己的摘要時改 `digest_of`（接起各節、超過 `summary_max_chars` 再把最舊的幾節壓成一段）。`review` 在 0.10.0 前是 `null`。
> - **AI 新增事物的規則**（定案，0.10.0 偵測與節檢查要照做）：AI 只給文字與清單選項，數值來自 `world.json` 的 `generate` 範本；ID 加 `ai_` 前綴；互動紀錄（以它為對象行動、關係變化、物品進背包、到過那個地點、接下任務）記在 `touched`；節檢查 `apply_review`：已互動的一律保留、沒互動且 AI 判定無後續的刪除、重複的只能併進同類別項目並把名稱記成別名；上限是「還沒經過節檢查的數量」。玩家用 `/api/created_remove` 移除不看互動紀錄。小模型做不好判定時退回只用互動紀錄。
> - **存檔第 3 版**：`MIN_SAVE_VERSION = 3`，第 2 版直接拒絕（1.0 前不寫升級函式；使用者的舊存檔用一次性腳本轉換，不進程式）。
> - **載入器容錯**：`_Guard(e, where, owner, scen)` 的 owner 決定停用什麼（`_prune`）；`world.json` 只有貨幣（`("currency",)`）、物品原型（`("archetypes", i)`）、任務獎勵（`("rewards", i)`）可以單獨停用，其餘世界設定錯了不能開局。
> - **測試**：278 項單元與伺服器 API＋離線腳本＋14 項瀏覽器測試；`data\cards` 已列入 `_paths.PROTECTED`。瀏覽器測試偶爾會在工坊等待逾時，重跑即過。
> **0.8.0 戰鬥的實作重點**（細節見 `game_combat.py` 開頭與 CREATOR_GUIDE「戰鬥」）：戰鬥＝`combat.mode` 指定的模式；雜兵在 `state["foes"]`（ref `foe:山賊#1`），戰鬥結束整批清除；回合裁定期間的暫存 `state["_combat"]`（facts、fallen、cover、ambush）在 `resolve` 結束時移除；主角出手後 `round_`（同行者 → `enemies_act`），剛進入戰鬥的回合不結算（`ambush` 例外）；瀕死是 `combat.dying` 指定的標籤選項，到期由 `combat.on_expire` 判定傷重不治（不靠世界寫 `on_expire`）；死者 `alive: False` 留在 `npcs`、寫入 `graveyard`；指揮 `state["orders"]` 經 `Game.set_order` 的 `_commit()`（會清重做）。0.6.0 的計時器、`on_min`／`on_max`、`self.` 路徑語意照舊（見 CREATOR_GUIDE）。測試用瀏覽器（`tests\_cdp.py`）遇到原生對話框會記成錯誤並關掉，UI 測試卡住逾時時先看 `no_errors` 的訊息。
> **範例世界（0.11.2 起三個）**：赤焰龍谷（劍與魔法：戰鬥、兩章與傳承、任務、商店、AI 新增事物）、**太虛仙途**（仙俠：陣營、鬥法戰鬥與瀕死、宗門任務、坊市與拍賣樓的商店、秘密、兩位可選主角、AI 新增散修與法寶）、**星見學園**（校園養成：**沒有戰鬥**、每日行程、長時間行動「閉關苦讀」被事件打斷、考試與社團任務、喫茶店商店、隱藏關係值結局）。三個都納入 git、都有範本；**改了任何一個都要執行 `src\tool_make_template.py <世界>`**（`test_examples` 檢查同步）。`tests\test_examples.py` 對三個世界＋mini 做通用檢查（驗證、每位主角與自創主角開局、跑回合、戰鬥、存讀檔、從範本新增），不寫死內容；內容假設集中在 `test_world.py`。以下是 0.11.1 以前的紀錄：12-09 起全面改用 **赤焰龍谷**（`data\worlds\赤焰龍谷`，劍與魔法、屠龍），手動試玩、感情度測試與**自動化測試**都用它，並在 0.11.0 做成內建範本（`src\tpl_赤焰龍谷.py`）。臨波鎮已完全移除；另有刻意「長得不一樣」的最小測試世界 `tests\fixtures\worlds\mini`（0.7.0，英文 ID、一天一個時段、沒有地圖／陣營／天氣／技能），只給測試用，確認引擎不依賴赤焰龍谷。**使用者授權可以完全改造赤焰龍谷，不必先問**（只是試玩用；改了要同步 `tests\test_world.py`）。0.6.0 已補上月份、季節與天氣，金幣改為物品，並拆成兩章（第一章「集結啟程」在橡木鎮召集同伴、北門出發；第二章「屠龍遠征」從山腳營地到龍巢，`inherit.party` 帶入第一章的同伴）。0.7.0 補上第一章的失敗結局「壯志未酬」、第一章不能前往灰燼荒原（劇本專用地點覆寫），第二章出場人物加上艾德蒙、瑟琳娜。  
> **後續規劃**（歷史紀錄，2026-12-14 重排；0.11.0～0.13.0 已在 12-15 合併成 0.11.0 並完成，12-16 出了 0.11.1 修正版，接下來見 ROADMAP 的「版本待排」與 1.0.0）：`V0.9.0`（格式總整理、載入器容錯、任務、NPC 物品與商店、AI 新增事物的格式與建檔、自創主角資料層、等待被事件打斷）→ `V0.10.0`（敘事來源、生成器、AI 新增事物偵測、懸念與伏筆、4G 最佳化、意圖評測）→ `V0.11.0`（遊戲畫面一次改完）→ `V0.12.0`（工坊一次改完：新表單、AI 輔助、條件產生器、引用處理、範本機制）→ `V0.13.0`（赤焰龍谷範本、4G 實機驗證）→ `V1.0.0`。（當時規劃的「新欄位暫時只能用 JSON 編輯」過渡期已在 0.11.0 結束，欄位都有表單了。）詳細清單見 `src/doc_ROADMAP.md`。  
> **與其他 AI 協作**：使用者會用 `src\tool_pack_context.py` 打包專案給其他 AI 先討論，再帶「決策清單」回來。收到清單時：逐項對照程式碼與本文件的已定案決策，指出衝突或做不到的地方，確認後寫進 ROADMAP 再開工。**其他 AI 改寫過的 ROADMAP／HANDOFF 要先和前一版比對**：曾發生整段刪掉本文件的「協作規範」與「技術地雷」章節、把未確認的規劃寫成「已定案」。使用者的原則是：與其他 AI 的建議衝突時，以 Claude 的判斷為主。
> **版本控制**：0.7.0 起專案用 git（根目錄 `.git`）。每批一個提交，訊息用繁體中文、以「階段-序號」開頭並條列改了什麼；`.gitattributes` 固定 LF（`.bat` 為 CRLF）。`CHANGELOG.md`、`README.md`、`src\doc_*.md` 2026-12-11 才放回專案，從這時起一起納入版本控制。

---

## 1. 必讀文件索引（改動前先看）

規劃新版本或修改結構前，請依序確認以下文件，**詳細變更歷史與檔案目錄樹請直接查閱 `CHANGELOG.md` 與 `README.md`，本文件不重複列出**：

1. `ROADMAP.md`（根目錄）：包含「預計更新」與「靈感筆記」，規劃新版本前必讀。
2. `CREATOR_GUIDE.md`（根目錄）：世界與劇本格式的唯一正式說明（若修改資料格式，**必須同步更新此檔**）。
3. `CREATOR_SCHEMA.json`（根目錄）：世界檔 JSON Schema（`test_format.py` 會強制檢查其欄位是否與 `game_scenario.py` 載入器同步）。

---

## 2. 核心架構紅線（Architecture Invariants）

**專案核心目標**（2026-12-14 使用者重申，規劃與取捨都以此為準）：
1. 數值皆由程式控制，AI 只負責敘事。
2. 4G 顯卡本地端也可順玩。
3. 敘事 AI 可增加角色、物品、地點、任務。
4. 玩家創作工坊可自由製作各類型的世界、角色、劇本，過程中 AI 可以輔助生成。
5. 創作沒有負擔，不造成連鎖困擾。
6. 遊玩起來就像看小說，每回合故事接續，並產生懸念或伏筆。

以下為專案的底層鐵律，任何修改皆不可違反：

* **核心原則**：**數值與規則 100% 由 Python 程式碼計算，LLM 只負責意圖解析（受 JSON Schema 限制）與說書人敘事**。AI 新增角色、物品、地點、任務（目標 3）的作法是「**AI 只提供文字欄位與從清單中挑選的選項，Python 驗證後套用世界的範本建檔**」，數值一律來自範本或規則，不從 AI 的輸出讀數字。
* **單一事實來源（Single Source of Truth）**：
  * **名稱與版本**：唯一來源為 `src\app.json`（由 `src/sys_appinfo.py` 讀取；HTML 透過 `{{APP_NAME}}`／`{{APP_VERSION}}`／`{{APP_TITLE}}` 代入；批次檔由 `src\tool_ensure_python.bat` 設定 `LB_TITLE`）。**嚴禁在任何程式碼或網頁中寫死版本號或專案名稱**。
  * **路徑常數**：全數集中於 `src/sys_appinfo.py`（`ROOT`, `SRC`, `DATA`, `SAVES`, `LOGS`, `CACHE`, `TEMP`, `BROWSER_PROFILE`, `BROWSER_CACHE`, `WEB`, `LEGACY`, `CARDS`）。
* **完全獨立與沙盒隔離**：
  * 執行環境收攏於 `bin\`（嵌入式 Python 3.12.8、llama.cpp、模型），Python 以 `-I -B` 隔離模式執行。
  * `appinfo.sandbox()` 將 `TEMP`/`TMP` 導向 `_cache\temp`（啟動時清空），瀏覽器使用 `_cache\browser` 專用設定檔。
  * 網頁伺服器（`src/app.py`）僅開放 `/` 與 `src/web_*` 靜態檔，所有 POST API 皆須帶 `X-LoreBox` 標頭且限 `127.0.0.1` 連線。
* **Prompt Cache 保護**：系統 Prompt（`game_prompts.py`）必須保持靜態穩定，所有動態變化的資訊（時間、地點、季節天氣、陣營立場、同行與在場人物、狀態、記憶與事實）一律放在每回合 User 訊息尾端，以免破壞 `llama-server` 的前綴快取。
* **回合之間的修改**：存檔只存 `initial_state` 與每回合的狀態，讀檔、撤回都從最新快照還原。回合之間改 `Game.state`（安排出場、修改人物、手動送客、指揮同行者）後**必須呼叫 `Game._commit()`** 同步進最新快照（它也會清掉重做紀錄），否則存讀檔會遺失、重做會套到過時的狀態。
* **存檔（第 3 版，`sys_saves.py`）**：前情摘要存成節的列表 `sections: [{from, to, title, text, review}]` 與合併摘要 `digest: {upto_section, text}`（`game_memory`；0.9.0 的摘要請求仍是累加式，所以每節 `text` 暫時是到那一節為止的整份摘要，0.10.0 改成每節自己的摘要）；`MIN_SAVE_VERSION` 以前的存檔直接拒絕。`turns[i].state_diff` 只存和上一回合的差異，最上層 `summary` 給存檔清單用；自動存檔全遊戲只有一份 `autosave.json`（名稱 `autosave` 保留），每局有 `game_id`，還沒玩過回合的新局不覆蓋別局的自動存檔。讀檔時 `reconcile()` 把每份快照對齊目前的世界（刪掉已不存在的人物、地點、物品、欄位、模式，補上新增的），**新增狀態欄位時要一併讓 `reconcile` 認得**。存檔結構改變時 `SAVE_VERSION` 加一；1.0 前不寫升級函式，舊版存檔直接提示無法讀取（2026-12-14）。
* **回合的原子性**：停止生成或關閉視窗＝整回合取消（`Cancelled`），狀態還原、不存檔。回合進行中 `/api/state`、`/api/card`、`/api/current` 讀回合開始前的快照（`busy: true`），新增讀取 API 時比照辦理，不要讀到改到一半的 `state`。
* **單一執行**：設定檔旁的 `.lock`（`appinfo.InstanceLock`）。網頁版再啟動會直接開啟執行中那一個；開發者主控台（`src\main.py`）在網頁版執行時拒絕啟動（`--script` 例外）。
* **引擎不依賴特定世界**：設定的劇本無效時改用第一個載入得了的劇本；載入器各段各自檢查、錯誤一次列完，不拋 Python 例外；運算式執行錯誤一律是 `ExprError`。說書人的人稱、字數、寫作規則、`away_text` 都由世界／劇本決定，**提示詞裡不要再寫死世界觀用語**（如「鎮上」）。
* **模型檔案安全**：已載入（engine ready）或下載中的模型不可刪除；透過外部路徑連結的模型（`data\models_user.json`）僅能「移出清單」，**絕不刪除遊戲資料夾以外的檔案**。

---

## 3. 協作規範與已定案決策（Don't Do List）

### 工作與回報規範

* **語言**：一律使用**繁體中文**回覆（長對話後期容易滑成簡體中文，使用者已指正過，回覆前留意）。
* **分批與節奏**（2026-12-16 使用者指示，取代舊的「每批回報、等『繼續』」規定）：Claude 依需要自行分批；每批跑完整測試（`run_tests.py --ui`），全部通過才在本機提交，接著直接做下一批，**批與批之間不停下來**。推送一律等使用者同意；1.0.0 開工前先問。
* **排程原則**（使用者指定）：無包袱重構（不寫相容、搬移、舊欄位遷移，過時結構直接刪）；依賴順序（底層資料與獨立模組 → `game_game.py` → `app.py` → 前端 → 文件與測試，同一檔案只在一個步驟修改）。
* **版本完成回報**：整個版本做完才回報一次，繁體中文；開頭一句寫測試結果（數量、是否全過），接著寫做了什麼、自己決定的地方、要留意的地方、建議的下一步。
* **ROADMAP 維護**：完成項目移至「已經完成」（細節寫入 `CHANGELOG.md`）；未做完項目**不可留在舊版本區塊**，必須移至下一版或「版本待排」。

### 已拍板定案的設計（請勿再提議推翻）

* **目錄與命名**：專案名稱維持 `LoreBox`；`src\` 採單層平面化＋前綴命名（`sys_`、`eng_`、`game_`、`ws_`、`web_`、`default_`、`tool_`、`doc_`、`tpl_`）；測試集中於根目錄 `tests\`。
* **無包袱重構**（2026-12-14 修訂）：`1.0.0` 之前**世界與存檔格式**都不寫相容或遷移程式，過時結構直接刪除替換；`UPGRADES` 機制保留到 1.0 再啟用。`reconcile` 仍保留（它處理的是工坊改過世界後的對齊，不是版本相容）。使用者的世界與存檔可直接轉換或覆蓋，不必先問。
* **版本分層**（2026-12-14）：依「格式與規則 → AI 層 → 遊戲畫面 → 工坊」排版本，同一檔案不跨版本反覆修改（原 0.11.0～0.13.0 在 12-15 合併成 0.11.0；JSON 編輯的過渡期已結束，新欄位一律做成表單）。
* **互動與介面**：單一頁面、單一視窗（`#menu`、`#game`、`#workshop` 三個畫面，共用主選單 `#mainnav` 與環境設定對話框 `#dlg-env`；主選單在主選單畫面與工坊首頁固定在左邊，遊戲與工坊編輯收到左上角「☰」，不做滑鼠移到角落自動滑出）；開新局分三步（世界 → 劇本 → 主角），只有一個選項也照樣顯示那一步；遊戲互動僅用左鍵點擊對象（帶類別前綴的 ref，如 `npc:<id>`、`item:<id>`）；三欄式版面可調寬度與收合，**不做自由拖曳**、不做視窗自動最大化；故事匯出僅支援 `txt`、`md`。
* **遊戲機制邊界**：
  * 不做遊戲中途切換主角。
  * **內容尺度與角色設定（含成人內容、角色年齡）交由創作者在世界裡決定，引擎與提示詞不做任何限制**（2026-12-16 使用者決定；0.13.0 起連「成人內容」開關與【內容分級】都拿掉了）。
  * 人物卡 `age` 為開場年齡，隨曆法增長；關係為獨立系統，不寫在人物卡內；劇本專屬人物與地點不隱藏。
  * 時間採「時段＋刻度」，不做分鐘制；模式（`state.mode`）由行動與事件切換，不呼叫 LLM 判斷。
  * 不做環境物狀態機（改用旗標＋`when` 互斥的兩個環境物）。
  * 安排出場不占回合（回合之間排隊，下一回合意圖解析前到場），**限制由世界或劇本的 `summon` 決定**（沒寫時不限制，0.7.0）；沒有遠距通信（玩家在故事裡寫信即可）；未登場角色不顯示不在場人物的位置。
  * 遊戲中人物名字不能改；**主角名字在開新局時輸入**（只套用這一局，0.7.0）。玩家可改簡介、描述（撤回不還原）與數值／陣營（隨撤回還原）。
  * 戰鬥規則採用「命中檢定＋傷害運算式」，防禦先用狀態或能力值處理，暫不做裝備系統。
  * 撤回後可重做；重做紀錄不寫進存檔，玩了新回合或回合之間改了東西就清除。
  * 工坊（0.7.0）：首頁是世界管理（匯出入 zip、回收桶 `data\trash`、修改前自動備份 `data\backups`）；編輯畫面是上方分頁＋表格，**新欄位一律做成表單或子表單**，不要求創作者手打 JSON（JSON 只是進階切換）；世界的「重新命名」只改名稱、ID 不變。
  * 沒有終端機版（0.13.0 移除 `play.bat`）。`src\main.py` 是給開發與自動測試用的主控台：一律開新局或 `--load`，不讀寫自動存檔，`--json` 每回合輸出 `Game.debug_state()`；新的內部狀態要加進 `debug_state`。
  * 世界資料夾與 ID 允許使用中文（分享時提醒創作者注意壓縮工具編碼即可）。
  * 程式內附的預設資料一律寫成 `src\default_*.py`（只放 `DATA = 常值`，以 `appinfo.read_pydata` 用 `ast.literal_eval` 讀，不執行）；內建行動清單是 `game_scenario.BUILTIN_ACTIONS`。世界範本比照辦理（`src\tpl_<範本>.py`，一個範本一個檔）。

---

## 4. 技術地雷與測試指令（務必遵守）

### 編碼與修改工具地雷

1. **UTF-8 無 BOM（極重要）**：寫入任何設定檔、JSON 或程式碼時，嚴禁使用 PowerShell `-Encoding utf8`（會寫入 BOM 導致解析失敗），應使用 `[IO.File]::WriteAllText(..., New-Object System.Text.UTF8Encoding($false))`。
2. **批次檔（`.bat`）限制**：必須為 **CRLF、UTF-8 無 BOM**；**全檔禁止出現驚嘆號 `!`**（cmd 延遲展開會吃掉字元）；**`REM` 註解只能寫英文**（`chcp 65001` 下過長的中文註解會導致 cmd 斷行錯誤並誤執行註解片段，中文僅能放 `echo`）。
3. **反斜線與字串轉義**：透過 Git Bash heredoc 餵 Python 或使用 sed 修改含反斜線（`\`）或中文錨點的檔案極易出錯。**凡涉及反斜線或複雜修改，一律使用 `Edit` 工具**，或將 Python 修改腳本存檔後以 `bin\python\python.exe -X utf8 script.py` 執行。**系統 PATH 上的 `python` 無法使用**（Windows 商店的空殼，執行會靜默失敗、回傳碼 49），一律用 `bin\python\python.exe`。
4. **主控台編碼**：新寫的測試腳本入口需加上 `sys.stdout.reconfigure(encoding="utf-8")`，避免 Windows cp950 編碼在印出 `✓` 等符號時報錯。
5. **載入器錯誤訊息的格式**：`<實體>「名稱或 id」 的 <欄位> 的 <子欄位>：說明`（實體是 行動／事件／物品／關鍵字／秘密／結局／人物／地點，或 `world.json <清單>「名稱」`、`劇本的 <欄位>`、`<檔名> 第 n 項`）；清單中的子項寫 `exits[i]`，補充說明放在全形括號裡。工坊的 `ws_workshop.locate()` 靠這個格式把錯誤對應到檔案與表單欄位（`test_memory_workshop.test_error_locations`），新增錯誤時沿用。

### 前端開發規範（SPA）

1. **禁止使用 `document.getElementById`**：單一頁面中三個畫面有部分重複 ID（如 `btn-menu`、`save-list`），必須使用各自容器查詢（`root.querySelector`），CSS 選擇器須加上 `#scr-<畫面>` 前綴。（唯一例外是各模組開頭取自己的容器。）
   * 環境設定是三個畫面共用的視窗：`web_settings.js` 的 `Settings`，容器 `#dlg-env`（加上兩個小視窗 `#dlg-model-import`、`#dlg-model-url`），放在 body 層、不屬於任何畫面；主選單與遊戲用 `Settings.open(分頁)` 打開。寫入設定後 `LB.emit("config", env)`，各畫面用 `LB.on("config", …)` 立即更新，不要自己另做設定對話框。
   * 共用元件在 `web_app.js`：`LB.saver(毫秒)`（延遲自動存檔，綁定 key，換 key 或 `flush()` 時立即存，關閉視窗時以 keepalive 送出）、`LB.latest()`（只採用最後一次請求的結果）、`LB.foldable(標題, key)`／`LB.info(文字)`／`LB.decorate(容器)`（HTML 寫 `data-fold`、`data-info` 即可）、`LB.on`／`LB.emit`。說明文字一律用 ⓘ，不要再放整段 `p.small`（`LB.info` 可以點擊開關，觸控螢幕也能用）。按鈕符號加在 `ICONS` 表，不要寫進按鈕文字。
2. **CSS 變數與縮放**：顏色一律使用 `web_app.css` 頂部的 CSS 變數，禁止寫死色碼。介面縮放採用 `body { zoom }`，**切勿**幫 `body` 設定 `height: calc(100% / zoom)`（會導致畫面高度短少）。
   * 彈出選單一律用 `LB.place(pop, anchor)` 定位（已處理 zoom 換算與貼邊）；`fixed` 元素的 `max-height` 用 `calc((100vh - Npx) / var(--ui-zoom, 1))`。
3. **瀏覽器測試**：切畫面請呼叫 `LB.show`，切勿整頁跳轉（跳轉觸發 `bye` 會導致後端伺服器自動關閉）。

### 測試規範與指令（每批完成必跑）

* **測試直接用玩家的 `data\` 與 `data\worlds\赤焰龍谷`**（2026-12-09 使用者決定：取消測試與玩家資料脫鉤；存檔與匯出寫進 `data\` 沒關係）；另有最小測試世界 `tests\fixtures\worlds\mini`（0.7.0）確認通用性，改引擎時兩個世界都要過：`_paths.DATA`、`_paths.WORLD`／`_paths.SID`（第一章 `赤焰龍谷.集結啟程`）／`_paths.SID2`（第二章 `赤焰龍谷.屠龍遠征`），已無 `LOREBOX_DATA`。
  * `data\saves`、`data\legacy`、`data\backups`、`data\trash` 由 `_paths` 在測試程序開始時備份並清空、結束時還原（伺服器測試會寫 `autosave.json`，會蓋到玩家的進度）。被強制中止時備份留在 `_cache\tests\lbbackup_*`。
  * **世界檔絕不在原地修改**：要改世界的測試用 `_paths.copy_data()` 的暫存副本。赤焰龍谷沒有的寫法（主角限定、技能門檻的檢定行動、標籤狀態停用行動等）在副本裡另外加，不要為了測試塞進範例世界。
  * **測試對赤焰龍谷的假設集中在 `tests\test_world.py`**，`run_tests` 最先跑它：使用者改了世界時一次列出所有不符的地方與受影響的測試，其他測試不跑。新測試用到赤焰龍谷的具體內容（人物位置、數值、行動欄位）時，**同時在 `test_world.py` 加一條假設**。
  * 開發時每改完一個步驟（一個檔案群）就跑一次 `run_tests.py`，不要整批做完才跑；`--failfast` 第一個失敗就停。
  * **絕不同時執行兩個測試程序**（包括背景跑的測試、`--model`、自己寫的試玩腳本，凡是 `import _paths` 的都算）：測試會備份、清空、還原玩家資料夾，重疊時會把測試資料當成玩家資料還原，2026-12-11 因此蓋掉了使用者的存檔。0.7.1 起 `_paths` 有鎖會拒絕第二個，但背景跑測試時仍要等它結束再做下一件事。
  * 寫檔一律用 `appinfo.write_json()` 或「暫存檔＋`appinfo.replace_file()`」，不要直接 `tmp.replace()`（Windows 上目標檔被開著時會失敗）。
* 全部測試僅使用 Python 標準函式庫，暫存於 `_cache\tests`，輸出於 `_logs\tests`：
  * `bin\python\python.exe -I -B tests\run_tests.py`：單元測試＋伺服器 API＋離線腳本（約 4 秒）。
  * `bin\python\python.exe -I -B tests\run_tests.py --ui`：加入無頭瀏覽器 UI 自動化測試（`web_ui.py`，截圖存於 `_logs\tests\ui_shots`）。
  * `bin\python\python.exe -I -B tests\run_tests.py --model`：加入真實模型冒煙測試（`web_smoke.py`，會自動備份並還原存檔）。
  * 測試可用環境變數：`LOREBOX_BIN`、`LOREBOX_CATALOG`、`LOREBOX_USER_MODELS`、`LOREBOX_GITHUB_API`、`LOREBOX_HW`（JSON 格式模擬硬體）。