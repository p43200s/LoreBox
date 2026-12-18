# LoreBox 0.13.0 實作規劃

> 2026-12-18 撰寫。設計內容以 `ROADMAP.md`「0.13.0」的 14 項定案為準，這份文件只談**怎麼做**：分批、每批動哪些檔案、資料放哪裡、有哪些風險，以及開工前要使用者決定的事。使用者確認後，分批結果寫回 ROADMAP，這份文件在 0.13.0-10 刪除。

---

## 一、和 ROADMAP 暫定分批的差異

| 調整 | 原因 |
|---|---|
| **AI 評審提前到第 1 批**，並在第 1 批結尾跑一次**基準**（小說系統上線前） | 第 14 項的目的是「比較小說系統上線前後」。評審做在最後一批的話，就沒有「上線前」的數據可以比了 |
| **第 4 批拆成兩批**：4 小說系統主控（伏筆、導演、骨架、動機），5 說書與意圖（風格、視角、幕後場景、重複重寫、引號、輕重行動） | 原第 4 批包含 9 件事，全部集中在 `game_game.py`、`game_prompts.py`，一批太大，出錯時很難定位 |
| **工坊拆成兩批**：7 版面與表單，8 AI 輔助 | AI 輔助三種工具都需要新的後端生成器和預覽 UI，跟版面整理沒有關係 |
| 總共 **10 批**（原本 8 批） | |

## 二、分批

### 0.13.0-1 整理、移除、評審與基準
- **連結修正**：README、`tool_pack_context.py` 裡的 `src/doc_HANDOFF.md`、`src/doc_ROADMAP.md` 改成根目錄（git 視為搬移）。
- **終端機版 → 開發者主控台**：刪 `play.bat`；`main.py` 拿掉玩家選單與說明，保留 `--offline`、`--script`、`/do`、`/undo`、存讀檔；新增 `--json`（每回合輸出一行狀態 JSON：回合、地點、意圖、裁定，加上之後幾批的伏筆池、導演、骨架狀態，先預留 `debug_state()` 的掛點）。
- **圖鑑**：刪 `game_gallery.py`、`test_gallery.py`、`data\gallery`；`game_game.py` 的 `gallery_dir`、`record["gallery_new"]`、撤回同步；`app.py` 的 `/api/gallery`；`web_menu.js` 主選單入口；`tests\_paths.PROTECTED`；`tool_playtest` 的停用參數。
- **成人內容**：`sys_config`、`default_config`、`data\config.json` 的 `game.nsfw`；`Game.nsfw`；`game_prompts` 的【內容分級】；`/api/settings`；`web_settings.js` 的開關；拒答提示改成中性說法。
- **`away_text`**：從 `NARRATION_KEYS`、驗證、Schema、範本拿掉，固定用「不在附近」。
- **AI 評審**（原第 14 項）：`tool_playtest.py` 加 `--judge`，用模型對整局打 1～5 分（劇情推進、意外感、伏筆回收、人物主動性）；Prompt 參考 Myriad 的 `bench/judge.py`。自動檢查在這一批先做和伏筆無關的（重複率、反問、亂碼），伏筆推進率等第 4 批有伏筆池再補。
- **基準**：三個範例世界各跑一局（固定 seed、Gemma 4 E2B），結果存在 `_logs\bench_0.12`，作為之後比較的基準。
- 同步測試、`CREATOR_GUIDE.md`、`CREATOR_SCHEMA.json`。

### 0.13.0-2 格式
世界格式（載入器 `game_scenario.py`、`game_quests.py`、驗證、Schema、創作者指南同一步改）：

| 位置 | 新欄位 | 說明 |
|---|---|---|
| 任務 | `board` | 地點 id 或環境物 id；取代 `offer` |
| 任務 | `giver` | 意思改變：從「只用來顯示」改成「可以向他接任務」 |
| 人物 | `agenda` | `{want, hide, next}` 三段文字 |
| 劇本 | `skeleton` | `{conflict, goal, acts: [{goal, until?}], twists: [{text, truth, act}]}`；`until` 是選填的運算式，見第四節問題 4 |
| 行動 | `heavy` | 布林；內建行動的分類寫在程式裡 |
| 事件 | `weight` | 正數；有寫的事件是導演事件，見第四節問題 2 |
| `narration` | `preset`、`style`、`view`、`backstage` | 預設風格的 key、自訂文字、`limited`／`omniscient`、幕後場景開關 |
| world.json | `director` | `{enabled, pacing: 緩/中/快}` |
| world.json | `generate` | 只留四個開關（人物、物品、地點、任務），範本欄位刪除 |

- 範本自動推算（原第 11 項）放進 `game_create.py`：人物數值用能力值的 `init`，物品用內建的三種原型。
- **存檔第 4 版**（`SAVE_VERSION = MIN_SAVE_VERSION = 4`，不寫升級）。新增狀態都放在 `state` 裡面，撤回、重做、取消回合就不必另外處理：
  - `state["hooks"]`：`[{id, text, truth?, stage, created, progressed, act?, archived}]`
  - `state["director"]`：`{quiet, last_event, recent: [事件 id]}`
  - `state["skeleton"]`：開局時從劇本複製，或由 AI 規劃；`state["act"]`
  - `state["visited"]`：去過的地點 id
  - `state["agendas"]`：AI 補的動機（創作者寫的留在人物卡，不複製）
- `reconcile` 認得新欄位（地點被刪掉時從 `visited` 移除，伏筆不受影響）。
- 三個範本先改成**能通過驗證**（`offer` 改成 `board`／`giver`），內容補強留到第 9 批。

### 0.13.0-3 規則模組（純程式，配單元測試）
- `game_hooks.py`：移植 Myriad 的 `hooks.py`（政策、年齡、逾期、新增限制、相似度、ID 解析、Prompt 區塊、套用回報）。文字相似度用字元二元組 Dice 係數，一起移植。
- `game_director.py`：停滯判定（沒有新人物、沒換地點、伏筆沒推進、數值沒變，改用前後兩個 `state` 比對）、`decide()`（`random.Random(f"{seed}:{turn}")`）、依 `weight` 抽世界的導演事件（`when` 成立、避開最近 3 次），抽不到時回傳 Myriad 牌庫的一張「自由發揮」寫作指示。牌庫和節奏參數放 `src\data_director.json`（只放通用類型，不放題材專屬的）。
- `game_skeleton.py`：骨架格式檢查、轉折引用檢查（只能引用世界已有的人物、地點、陣營名稱）、幕次推進（`until` 成立就進下一幕）、轉折建立伏筆。
- `game_rules.py`：`HEAVY_BUILTIN`、`is_heavy(scen, action)`、`input_mentions(action, text)`（關鍵字判斷，見第四節問題 6）。
- 去過的地點：移動後加進 `visited`（`game_geo`／`resolve` 移動之後）；路線圖要的資料 `map_view(scen, state)`：節點（去過＋相鄰）、連線（耗時、單向、`when` 不成立）。
- **排版共用**：工坊目前在前端做自動排版（`web_workshop.js`）。路線圖要用同樣的位置，所以把排版程式抽成 `web_layout.js`，工坊和遊戲畫面都引用（不搬到 Python，因為只有畫面用得到）。
- 任務接取：`game_quests.board_quests(scen, state, ref)`、`giver_quests(npc)`、`accept` 改成檢查「人在 board 地點或環境物旁，或委託人在場」；AI 新增任務掛的地方（委託人 → 當時地點的布告欄 → 當時地點）。

### 0.13.0-4 小說系統接進主控流程
- **伏筆每回合更新，併進「回合後整理」**（不另外呼叫模型）：`game_generate.build_aftermath_request` 的 Schema 加 `new_hook`、`hook_progress: [{id, op: 確認/推進/揭曉}]`、`act_complete`（骨架沒寫 `until` 時才問），送【伏筆池】區塊。`after_turn` 套用時要**同時改 `self.state` 和 `turns[-1]["state"]`**（回合已經成立，撤回時才會退得回去）。
- 節摘要拿掉 `threads_resolved`、`threads_new`、`threads_of`；`foreshadow_text` 改讀伏筆池；記憶面板的 `threads` 改成伏筆池。
- 說書人 Prompt：伏筆池放在每回合訊息（不放系統 Prompt，保護快取）；最舊的逾期伏筆接在玩家輸入後面（Myriad 實測小模型比較會照做）；目前幕次的目標；導演指令「本回合必須發生一個意外：…」；在場人物附上動機。
- **導演**：`play()` 裡在 `resolve` 之前決定；抽中世界事件時當成強制觸發（程式照常套用事件效果、寫進事實），自由發揮只送寫作指示，新事物照 AI 新增事物的規則在回合後整理建檔。
- **骨架**：劇本有寫就複製；空白時開新局多一次 JSON 呼叫規劃（`game_skeleton.build_request`），檢查不過重試一次，再不過就捨棄不合格的轉折。沒有 AI 或手動拋接時不規劃。
- **動機**：人物連續在場第 2 回合、沒有 `agenda` 也還沒補過時，回合後整理的 Schema 加 `agenda`（一次最多一位）。
- 開發者主控台 `--json` 補上伏筆、導演、骨架；評審補伏筆推進率、逾期回合數、導演觸發次數。

### 0.13.0-5 說書與意圖
- **風格**：Myriad 的 `assets\styles.json` 轉成 `src\data_styles.json`（10 種，部分附寫作規則）；`narration_settings` 合併 `preset` 和 `style`。
- **全知視角的幕後場景**：每 3 回合一次（導演事件的回合跳過），在回合後整理之後另外呼叫，結果放在 `record["backstage"]`，畫面另外顯示、不寫進正文（避免影響下一回合的意圖解析和節摘要）。開關關閉或沒有 JSON 能力時不做。串流多一種 `backstage` 事件。
- **重複偵測與重寫**：`eng_narrative.repetition(text, prev3)`；`_narrate` 偵測到重複就重寫，最多 2 次，溫度加 0.15。串流多一種 `rewrite` 事件（畫面清掉已顯示的文字），見第四節問題 3。手動拋接不做。
- **引號統一**：移植 Myriad 的 `core/quotes.py`（只看前文的串流轉換器），套在 `on_token` 和 `clean_narration`。
- **輕重行動**：`narrow_for_say` 排除所有重行動；`play()` 在意圖解析之後、`resolve` 之前：判出重行動、輸入沒有關鍵字、而且不是 `forced` 時，丟 `ConfirmNeeded(intent)`，狀態照常還原。`app.py` 回傳 `{"type": "confirm", intent}`，前端顯示［執行］［只是對話］，按鈕把意圖當成 `forced` 或改用 `mode=say` 重送（第二次不用再解析）。
- `tests\intent_cases.json` 加入誤判案例；`tool_intent_eval` 跑修正前後的對照（修正前的數字在這一批開頭先跑）。

### 0.13.0-6 遊戲畫面
- 「移動」按鈕與路線圖（SVG，引用 `web_layout.js`）；左欄拿掉「可以前往」「更遠的地方」。點地點出現「前往」「其他...」，不相鄰就走自動尋路。
- 地點、環境物的選單多「查看委託」，人物選單多「委託」，打開的清單才能接任務；任務面板只列已接的（保留放棄）。
- 重行動確認對話框；線索簿（只列已埋下、未封存和已揭曉的伏筆，不顯示 `truth`、不顯示骨架）。
- 說書人設定的對話框（遊戲中可以切換風格、視角、幕後場景）。
- `app.py`：`/api/map`、`/api/board`、`/api/hooks`、`/api/turn` 的 `confirm` 回應。

### 0.13.0-7 工坊：版面與新表單
- 改前先截圖（Playwright，每個分頁一張）。
- 標籤寬度依區塊最長的標籤自動決定（上限）；輸入框三種寬度（短、中、長），在 schema 標記。
- 分頁分成四組：世界（世界設定、規則、季節、陣營）、內容（角色、地點、物品、招式、敵人）、玩法（行動、事件、關鍵字、任務）、劇本。劇本裡的任務加上標示，和世界層級的任務分開。
- 「AI 新增」分頁拿掉，四個開關移到世界設定的「進階」（預設收合）。
- 新欄位的表單：說書人（下拉選單＋自訂＋視角＋幕後場景）、導演、`skeleton`、`agenda`、`board`、`heavy`、`weight`；`ws_refs` 認得 `board`、`giver`、骨架轉折引用。
- 改後截圖，前後對照放進回報。

### 0.13.0-8 工坊：AI 輔助
- 後端 `game_generate.py`：`fill_blanks(kind, obj, world)`（只填空白欄位；數值參考同一個世界同類資料的範圍並夾在範圍內）、`random_names(kind, world, n=5)`、`polish(obj, world)`（回傳逐條的 `{path, before, after, reason}`）。
- `app.py` 的工坊 API；前端共用一個「預覽 → 逐條勾選 → 套用」的對話框，套用走工坊既有的撤銷堆疊。
- 沒有 AI 時按鈕停用並說明原因。

### 0.13.0-9 範例世界與實測
- 三個範例世界補上布告欄、委託人、骨架、動機、重行動、事件權重，用 `tool_make_template` 重新產生範本。
- 跑和第 1 批相同條件的實測與評審，跟 `_logs\bench_0.12` 比較；意圖評測。結果寫進 HANDOFF。

### 0.13.0-10 文件與版本號
- `CHANGELOG` [0.13.0]、README、HANDOFF、ROADMAP、`sys_appinfo` 版本號；刪除這份規劃文件。

## 三、主要風險

1. **回合後整理變重**：同一次 JSON 呼叫要做建議、新事物、伏筆、動機、幕次，小模型可能顧此失彼。對策：Schema 欄位都選填、伏筆和動機的說明寫短；第 4 批用 E2B 實測，失敗率明顯上升就把伏筆拆成獨立呼叫（多約 1～2 秒）。
2. **回合成立之後才改狀態**：伏筆在回合後整理才更新，那時 `record["state"]` 已經存好。忘記同步會讓撤回、讀檔的伏筆對不上。對策：一個 `_patch_last_state(fn)` 統一處理，模糊測試（`test_fuzz`）加入伏筆。
3. **手動拋接、無 AI**：沒有回合後整理，伏筆池不會動。建議做法見第四節問題 1。
4. **重寫時串流畫面閃爍**：見第四節問題 3。
5. **Prompt 快取**：伏筆池、導演指令、幕次都放在每回合訊息，不動系統 Prompt；風格、視角在系統 Prompt，只有切換的那一回合整段重算。

## 四、開工前要請使用者決定

1. **手動拋接和沒有 AI 時的伏筆**：建議手動拋接在貼回格式多一個「伏筆」區塊（和現在的「節摘要」一樣）；沒有 AI 時整個小說系統停用（伏筆、導演、骨架都不動）。
2. **事件的 `weight`**：建議「寫了 `weight` 的事件只由導演抽選」，不會自己觸發，`when` 成立才算候選；現有的 `chance` 隨機事件照舊。另一種做法是所有事件都可以被導演抽，但這樣導演會打亂創作者安排好的觸發時機。
3. **重複重寫的畫面**：(a) 照常串流，偵測到重複時清掉重播，顯示「重寫中（1/2）」，**建議用這個**；(b) 整段寫完、檢查過才顯示，不會閃爍，但每回合都要多等。
4. **幕次怎麼推進**：建議兩者並用：創作者寫了 `until` 運算式就由程式判定，沒寫（包含 AI 規劃的骨架）就由回合後整理回報 `act_complete`。只用 AI 回報比較簡單，但不符合「程式記錄與檢查」的原則。
5. **幕後場景放哪裡**：建議另外顯示（正文下方的折疊區塊），不寫進正文。Myriad 是接在正文後面，但 LoreBox 的節摘要、意圖解析、新事物偵測都讀正文，主角不知道的事混進去會出問題。
6. **重行動的關鍵字從哪裡來**：建議內建行動由程式附同義詞表（例如邀請：邀、一起、同行、跟我來），世界自訂的重行動用行動名稱，加上一個選填的 `words` 欄位讓創作者補。不想多一個欄位的話就只用名稱，但「確認」會跳得比較頻繁。
