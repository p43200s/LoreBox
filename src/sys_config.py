"""環境設定：主選單「環境設定」面板可以修改的 config.json 項目。

欄位定義放在後端（FIELDS），前端依定義自動產生表單；寫回時只改這些欄位，其他欄位原樣保留，存成 UTF-8 無 BOM。
每個欄位的 tab 決定出現在哪個分頁：params 參數設定、ui 介面設定、game 遊戲設定、models（模型管理用「啟用」修改）、
none（不顯示）。修改立即寫入 config.json；restart（重新載入模型才生效）、next_start（下次啟動才生效）的欄位，
describe() 會標上 apply: true，介面要提示玩家「套用」。
PRESETS 是依硬體檔次的參數推薦值；FONTS 與 ui_style() 是介面設定的字型與主題。
"""
import copy
import html
import json
from pathlib import Path

import sys_appinfo as appinfo

from game_memory import DEFAULT_MEMORY_CFG

# 每個欄位：key 為 config.json 中以點分隔的路徑。type：model / int / bool / choice / text。
# restart：改了要重新載入模型才生效；next_start：下次啟動程式才生效
FIELDS = [
    # 敘事來源（eng_narrative）：手動拋接的操作畫面在 0.11.0，這一版的選單先不列
    {"key": "narrative.source", "group": "敘事來源", "label": "敘事來源", "type": "choice", "tab": "narrative",
     "options": [["local", "本機模型（llama.cpp）"], ["api", "連線 API（OpenAI 相容：Gemini、OpenAI 等）"],
                 ["manual", "手動拋接（每回合複製 Prompt 到網頁版 AI，再貼回回應）"],
                 ["none", "無 AI（點選行動遊玩，裁定結果排成文字）"]],
     "default": "local", "restart": True,
     "note": "連線 API 會把故事內容送到該服務，費用依服務計算；被服務的內容審查拒絕時，那一回合會取消"},
    {"key": "narrative.api.base_url", "group": "連線 API", "label": "網址", "type": "text", "tab": "narrative",
     "default": "", "restart": True, "max_len": 300, "url": True,
     "placeholder": "https://generativelanguage.googleapis.com/v1beta/openai",
     "note": "OpenAI 相容的網址（到 /v1 或服務文件寫的路徑為止，不含 /chat/completions）"},
    {"key": "narrative.api.model", "group": "連線 API", "label": "模型名稱", "type": "text", "tab": "narrative",
     "default": "", "restart": True, "max_len": 100, "placeholder": "gemini-2.5-flash"},
    {"key": "narrative.api.timeout", "group": "連線 API", "label": "回應等待上限（秒）", "type": "int", "tab": "narrative",
     "min": 10, "max": 600, "step": 10, "default": 120, "restart": True},
    {"key": "server.model", "group": "模型", "label": "模型檔", "type": "model", "restart": True,
     "note": "列出 bin\\models 的 .gguf 檔，以及自訂清單指定在其他位置的檔案", "tab": "models"},
    {"key": "server.ctx_size", "group": "模型", "label": "Context 長度（tokens）", "type": "int",
     "min": 2048, "max": 262144, "step": 1024, "default": 16384, "restart": True,
     "note": "越長能放越多前情，但佔用越多顯存；說書人 prompt 的容量預算依此計算"},
    {"key": "server.gpu_layers", "group": "模型", "label": "GPU 層數", "type": "int",
     "min": 0, "max": 999, "default": 99, "restart": True, "note": "99 表示全部放進 GPU；顯存不足時調低"},
    {"key": "server.kv_cache_quant", "group": "模型", "label": "KV 快取量化", "type": "choice",
     "options": [["none", "不量化（品質最好）"], ["q8_0", "q8_0（省約一半顯存）"], ["q4_0", "q4_0（最省，品質略降）"]],
     "default": "q8_0", "restart": True},
    {"key": "server.flash_attn", "group": "模型", "label": "Flash Attention", "type": "bool", "default": True,
     "restart": True, "note": "KV 快取量化需要開啟"},
    {"key": "server.load_timeout", "group": "模型", "label": "模型載入等待上限（秒）", "type": "int",
     "min": 30, "max": 3600, "step": 30, "default": 300, "restart": True,
     "note": "大模型或硬碟較慢時調高"},
    {"key": "server.request_timeout", "group": "模型", "label": "模型回應等待上限（秒）", "type": "int",
     "min": 30, "max": 1800, "step": 30, "default": 180, "restart": True,
     "note": "電腦較慢、一回合常常寫不完時調高"},
    {"key": "web.port", "group": "程式", "label": "網頁連接埠", "type": "int", "min": 1024, "max": 65535,
     "default": 8765, "next_start": True, "note": "被佔用時會自動往後找"},
    {"key": "web.open_browser", "group": "程式", "label": "啟動時自動開啟視窗", "type": "bool", "default": True,
     "next_start": True},
    # 遊戲設定（遊戲中也能開；改了立即生效，不必重開局）
    {"key": "game.show_numbers", "group": "遊戲", "label": "顯示數值", "type": "bool", "default": True, "tab": "game"},
    {"key": "game.show_chance", "group": "遊戲", "label": "顯示行動成功率", "type": "bool", "default": True,
     "tab": "game"},
    {"key": "game.suggestions", "group": "遊戲", "label": "劇情建議", "type": "choice", "tab": "game",
     "options": [["auto", "每回合自動產生"], ["manual", "按按鈕才產生"], ["off", "關閉"]], "default": "auto"},
    {"key": "game.memory.recent_turns", "group": "長期記憶", "label": "保留原文回合數", "type": "int",
     "min": 1, "max": 50, "note": "摘要後至少保留幾回合原文"},
    {"key": "game.memory.summary_chunk", "group": "長期記憶", "label": "每次摘要回合數", "type": "int", "min": 1, "max": 20},
    {"key": "game.memory.summary_max_chars", "group": "長期記憶", "label": "摘要長度上限（字）", "type": "int",
     "min": 100, "max": 5000, "step": 100},
    {"key": "game.memory.chronicle_entries", "group": "長期記憶", "label": "大事記條數", "type": "int", "min": 0, "max": 100},
    {"key": "game.memory.lore_scan_turns", "group": "長期記憶", "label": "世界書掃描回合數", "type": "int", "min": 0, "max": 20},
    {"key": "game.memory.full_cards_max", "group": "長期記憶", "label": "人物分層門檻", "type": "int", "min": 0, "max": 50,
     "note": "人物多於這個數目時，系統 Prompt 只放一行簡介，在場人物才給完整資料"},
    {"key": "game.memory.full_locations_max", "group": "長期記憶", "label": "地點分層門檻", "type": "int", "min": 0, "max": 100,
     "note": "地點多於這個數目時，系統 Prompt 只放名稱，附近地點的描述放每回合訊息"},
    {"key": "game.memory.review", "group": "長期記憶", "label": "節檢查 AI 新增的事物", "type": "choice",
     "options": [["ai", "由模型判定（程式做最後決定）"], ["touched", "只看互動紀錄（小模型判定不好時）"]],
     "note": "沒互動過的新事物：由模型判斷要不要留；或經過一節就刪除"},
    {"key": "game.memory.lore_max_entries", "group": "長期記憶", "label": "世界書每回合條目上限", "type": "int",
     "min": 0, "max": 20},
    # 介面設定（儲存後所有視窗立即套用）
    {"key": "ui.theme", "group": "介面", "label": "主題色彩", "type": "choice", "tab": "ui",
     "options": [["light", "淺色"], ["dark", "深色"]], "default": "light"},
    {"key": "ui.font", "group": "介面", "label": "字型", "type": "choice", "tab": "ui", "default": "jhenghei",
     "note": "主選單、遊戲視窗的按鈕與側欄、工坊；電腦上沒有的字型會改用系統預設"},
    {"key": "ui.font_size", "group": "介面", "label": "字型大小（px）", "type": "int", "tab": "ui",
     "min": 12, "max": 22, "default": 12, "note": "整個介面會跟著等比例縮放"},
    {"key": "ui.story_font", "group": "故事發展區", "label": "字型", "type": "choice", "tab": "ui", "default": "jhenghei",
     "note": "遊戲視窗中間的故事內容"},
    {"key": "ui.story_font_size", "group": "故事發展區", "label": "字型大小（px）", "type": "int", "tab": "ui",
     "min": 12, "max": 32, "default": 14},
    # 首次執行引導：玩家確認過參數設定後設為 true
    {"key": "setup.params_done", "group": "", "label": "已完成參數設定", "type": "bool", "tab": "none", "default": False},
]
for f in FIELDS:
    f.setdefault("tab", "params")
    if f["key"].startswith("game.memory."):
        f["default"] = DEFAULT_MEMORY_CFG[f["key"].rsplit(".", 1)[1]]

# 字型：id、顯示名稱、CSS 字型清單（找不到時依序退回）
FONTS = [
    ["jhenghei", "微軟正黑體（預設）", "'Microsoft JhengHei UI', 'Microsoft JhengHei', 'PingFang TC', sans-serif"],
    ["mingliu", "新細明體", "PMingLiU, MingLiU, 'Noto Serif TC', serif"],
    ["kai", "標楷體", "DFKai-SB, BiauKai, KaiTi, 'Noto Serif TC', serif"],
    ["noto_sans", "思源黑體（Noto Sans TC）", "'Noto Sans TC', 'Source Han Sans TC', 'Microsoft JhengHei UI', sans-serif"],
    ["noto_serif", "思源宋體（Noto Serif TC）", "'Noto Serif TC', 'Source Han Serif TC', PMingLiU, serif"],
    ["yahei", "微軟雅黑", "'Microsoft YaHei UI', 'Microsoft YaHei', 'Microsoft JhengHei UI', sans-serif"],
]
FONT_CSS = {f[0]: f[2] for f in FONTS}
FIELDS_BY_KEY = {f["key"]: f for f in FIELDS}
for _k in ("ui.font", "ui.story_font"):
    FIELDS_BY_KEY[_k]["options"] = [[f[0], f[1]] for f in FONTS]
FIELD_MAP = FIELDS_BY_KEY

# 硬體檔次的參數推薦值（模型參數＋記憶參數與劇情建議：4G 與 CPU 縮小原文視窗、劇情建議改手動，少一次呼叫）。
# models 是預設模型清單中建議的模型檔（依序，第一個是首選）
PRESETS = [
    {"id": "cpu", "label": "CPU", "desc": "沒有獨立顯示卡：全部用處理器運算，速度慢，只適合最小的模型（需要 8 GB 以上記憶體）",
     "values": {"server.gpu_layers": 0, "server.ctx_size": 8192, "server.kv_cache_quant": "q8_0", "server.flash_attn": True, "game.memory.recent_turns": 3, "game.memory.summary_chunk": 3, "game.suggestions": "manual"},
     "models": ["gemma-4-E2B-it-Q4_K_M.gguf", "gemma-4-E2B-it-uncensored-Q4_K_M.gguf"]},
    {"id": "4g", "label": "4G", "desc": "顯存 4 GB（例如 GTX 1650、RTX 3050 筆電）",
     "values": {"server.gpu_layers": 99, "server.ctx_size": 8192, "server.kv_cache_quant": "q8_0", "server.flash_attn": True, "game.memory.recent_turns": 3, "game.memory.summary_chunk": 3, "game.suggestions": "manual"},
     "models": ["gemma-4-E2B-it-Q4_K_M.gguf", "gemma-4-E2B-it-uncensored-Q4_K_M.gguf",
                "Qwen3.5-4B-Q4_K_M.gguf", "Huihui-Qwen3.5-4B-abliterated.Q4_K_M.gguf"]},
    {"id": "8g", "label": "8G", "desc": "顯存 6～8 GB（例如 RTX 2060、3060 Ti、4060）",
     "values": {"server.gpu_layers": 99, "server.ctx_size": 16384, "server.kv_cache_quant": "q8_0", "server.flash_attn": True, "game.memory.recent_turns": 6, "game.memory.summary_chunk": 4, "game.suggestions": "auto"},
     "models": ["gemma-4-E4B-it-UD-Q4_K_XL.gguf", "Gemma-4-E4B-Uncensored-HauhauCS-Aggressive-Q4_K_M.gguf",
                "Qwen3.5-9B-Q4_K_M.gguf", "Huihui-Qwen3.5-9B-abliterated.Q4_K_M.gguf"]},
    {"id": "12g", "label": "12G", "desc": "顯存 12 GB（例如 RTX 3060 12G、4070）",
     "values": {"server.gpu_layers": 99, "server.ctx_size": 16384, "server.kv_cache_quant": "q8_0", "server.flash_attn": True, "game.memory.recent_turns": 6, "game.memory.summary_chunk": 4, "game.suggestions": "auto"},
     "models": ["gemma-4-12b-it-UD-Q4_K_XL.gguf", "gemma4_12b_abliterated_Q4_K_M.gguf",
                "Qwen3.5-9B-Q4_K_M.gguf", "Huihui-Qwen3.5-9B-abliterated.Q4_K_M.gguf"]},
    {"id": "16g", "label": "16G", "desc": "顯存 16 GB（例如 RTX 4060 Ti 16G、4070 Ti Super、4080）",
     "values": {"server.gpu_layers": 99, "server.ctx_size": 32768, "server.kv_cache_quant": "none", "server.flash_attn": True, "game.memory.recent_turns": 6, "game.memory.summary_chunk": 4, "game.suggestions": "auto"},
     "models": ["gemma-4-12b-it-UD-Q4_K_XL.gguf", "gemma4_12b_abliterated_Q4_K_M.gguf",
                "Mistral-Small-3.2-24B-Instruct-2506-Q4_K_M.gguf", "Huihui-Mistral-Small-3.2-24B-Instruct-2506-abliterated-llamacppfixed.Q4_K_M.gguf"]},
    {"id": "24g", "label": "24G", "desc": "顯存 24 GB（例如 RTX 3090、4090）",
     "values": {"server.gpu_layers": 99, "server.ctx_size": 32768, "server.kv_cache_quant": "q8_0", "server.flash_attn": True, "game.memory.recent_turns": 6, "game.memory.summary_chunk": 4, "game.suggestions": "auto"},
     "models": ["gemma-4-26B-A4B-it-UD-Q4_K_XL.gguf", "gemma-4-26B-A4B-it-abliterated.Q4_K_M.gguf",
                "Qwen3.6-35B-A3B-UD-Q4_K_M.gguf", "Huihui-Qwen3.6-35B-A3B-abliterated.Q4_K_M.gguf",
                "gemma-4-31B-it-Q4_K_M.gguf", "gemma-4-31B-it-uncensored-heretic-Q4_K_M.gguf",
                "Qwen3.6-27B-Q4_K_M.gguf", "Huihui-Qwen3.6-27B-abliterated.Q4_K_M.gguf"]},
    {"id": "32g", "label": "32G 以上", "desc": "顯存 32 GB 以上（例如 RTX 5090）",
     "values": {"server.gpu_layers": 99, "server.ctx_size": 65536, "server.kv_cache_quant": "none", "server.flash_attn": True, "game.memory.recent_turns": 6, "game.memory.summary_chunk": 4, "game.suggestions": "auto"},
     "models": ["Qwen3.6-35B-A3B-UD-Q4_K_M.gguf", "Huihui-Qwen3.6-35B-A3B-abliterated.Q4_K_M.gguf",
                "gemma-4-31B-it-Q4_K_M.gguf", "gemma-4-31B-it-uncensored-heretic-Q4_K_M.gguf",
                "gemma-4-26B-A4B-it-UD-Q4_K_XL.gguf", "gemma-4-26B-A4B-it-abliterated.Q4_K_M.gguf",
                "Qwen4-35B-A3B-Q4_K_M.gguf", "Qwen4-35B-A3B-Uncensored-Q4_K_M.gguf"]},
]


def ui_style(cfg: dict) -> dict:
    """介面設定換算成 CSS 變數：--font、--ui-zoom（整個介面依字型大小等比例縮放，基準 14px）、
    --story-font、--story-size（故事區的字型大小，已除掉介面縮放，所以畫面上就是設定的大小）。"""
    def val(k):
        f = FIELD_MAP[k]
        v = get_path(cfg, k, f["default"])
        try:
            return coerce(k, v, Path("."))
        except ValueError:
            return f["default"]
    theme, font, size = val("ui.theme"), val("ui.font"), val("ui.font_size")
    story_font, story_size = val("ui.story_font"), val("ui.story_font_size")
    zoom = size / 14
    return {"theme": theme, "vars": {"--font": FONT_CSS[font], "--story-font": FONT_CSS[story_font],
                                     "--ui-zoom": f"{zoom:.4f}", "--story-size": f"{story_size / zoom:.2f}px"}}


def ui_html_attrs(cfg: dict) -> str:
    """給 <html> 的屬性（伺服器送出網頁時代入 {{UI_ATTRS}}，避免頁面先以預設樣式閃一下）。"""
    st = ui_style(cfg)
    style = "; ".join(f"{k}: {v}" for k, v in st["vars"].items())
    return f'data-theme="{html.escape(st["theme"])}" style="{html.escape(style)}"'


def get_path(cfg: dict, key: str, default=None):
    node = cfg
    for part in key.split("."):
        if not isinstance(node, dict) or part not in node:
            return default
        node = node[part]
    return node


def set_path(cfg: dict, key: str, value) -> None:
    parts = key.split(".")
    node = cfg
    for part in parts[:-1]:
        node = node.setdefault(part, {})
    node[parts[-1]] = value


def list_models(bin_dir: Path) -> list[dict]:
    """可以啟用的模型：bin\\models 裡的 .gguf，加上自訂清單指定在其他位置的檔案。"""
    import eng_models as models
    return models.available(bin_dir)


def describe(cfg: dict, bin_dir: Path) -> dict:
    """給前端的欄位定義與目前值。"""
    models = list_models(bin_dir)
    fields = []
    for f in FIELDS:
        if f["tab"] == "none":
            continue
        item = {**f, "value": get_path(cfg, f["key"], f.get("default")),
                "apply": bool(f.get("restart") or f.get("next_start"))}
        if f["type"] == "choice" and item["value"] not in [o[0] for o in f["options"]]:
            item["options"] = [[item["value"], f"{item['value']}（自訂）"], *f["options"]]
        if f["type"] == "model":
            item["options"] = [[m["name"], f"{m['name']}（{m['size_gb']} GB）"] for m in models]
            if item["value"] and item["value"] not in [m["name"] for m in models]:
                item["options"].insert(0, [item["value"], f"{item['value']}（找不到檔案）"])
        fields.append(item)
    return {"fields": fields, "bin_dir": str(bin_dir), "models": models, "presets": PRESETS,
            "fonts": FONTS, "ui": ui_style(cfg), "params_done": bool(get_path(cfg, "setup.params_done", False))}


def coerce(key: str, value, bin_dir: Path):
    """檢查並轉換一個欄位的值；不合法時丟 ValueError（訊息含欄位名稱）。"""
    f = FIELD_MAP.get(key)
    if f is None:
        raise ValueError(f"不能修改的設定：{key}")
    label = f["label"]
    t = f["type"]
    if t == "bool":
        if not isinstance(value, bool):
            raise ValueError(f"{label}：必須是開或關")
        return value
    if t == "int":
        try:
            v = int(value)
        except (TypeError, ValueError):
            raise ValueError(f"{label}：必須是整數") from None
        if isinstance(value, float) and value != v:
            raise ValueError(f"{label}：必須是整數")
        if not f["min"] <= v <= f["max"]:
            raise ValueError(f"{label}：範圍是 {f['min']}～{f['max']}")
        return v
    if t == "choice":
        if value not in [o[0] for o in f["options"]]:
            raise ValueError(f"{label}：不認得的選項 {value}")
        return value
    if t == "text":
        if not isinstance(value, str):
            raise ValueError(f"{label}：必須是文字")
        v = value.strip()
        if len(v) > f.get("max_len", 200):
            raise ValueError(f"{label}：太長了（最多 {f.get('max_len', 200)} 字）")
        if f.get("url") and v and not v.startswith(("http://", "https://")):
            raise ValueError(f"{label}：要以 http:// 或 https:// 開頭")
        return v
    if t == "model":
        names = [m["name"] for m in list_models(bin_dir)]
        if value not in names:
            raise ValueError(f"{label}：找不到 {value}")
        return value
    raise ValueError(f"{label}：未知的欄位型別")


def apply(cfg: dict, values: dict, bin_dir: Path) -> list[str]:
    """把 values（{路徑: 值}）檢查後寫進 cfg（就地修改），回傳實際改變的路徑。全部檢查通過才會修改。"""
    clean = {k: coerce(k, v, bin_dir) for k, v in values.items()}
    errors = []
    kv = clean.get("server.kv_cache_quant", get_path(cfg, "server.kv_cache_quant", "none"))
    fa = clean.get("server.flash_attn", get_path(cfg, "server.flash_attn", True))
    if kv != "none" and not fa:
        errors.append("KV 快取量化需要開啟 Flash Attention")
    if errors:
        raise ValueError("；".join(errors))
    changed = []
    for k, v in clean.items():
        if get_path(cfg, k, FIELD_MAP[k].get("default")) != v or get_path(cfg, k) is None:
            set_path(cfg, k, v)
            changed.append(k)
    return changed


def save(path: Path, values: dict, bin_dir: Path) -> dict:
    """重新讀取磁碟上的設定檔、套用修改、寫回（UTF-8 無 BOM），回傳寫入後的內容。
    以磁碟上的檔案為準，不會把執行中才有的值（例如命令列參數）寫進去。"""
    text = path.read_text(encoding="utf-8-sig")
    disk = json.loads(text)
    apply(disk, values, bin_dir)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes((json.dumps(disk, ensure_ascii=False, indent=4) + "\n").encode("utf-8"))
    appinfo.replace_file(tmp, path)
    return disk


def restart_fields(running: dict, cfg: dict) -> list[str]:
    """執行中的模型設定（running = snapshot() 的結果）和目前設定不同、需要重新載入模型的欄位標籤。"""
    out = []
    for f in FIELDS:
        if f.get("restart") and f["key"].startswith("server."):
            k = f["key"].split(".", 1)[1]
            if running.get(k, f.get("default")) != get_path(cfg, f["key"], f.get("default")):
                out.append(f["label"])
    return out


def narrative_restart(running: dict, cfg: dict) -> list[str]:
    """執行中的敘事來源設定（啟動時的 narrative 區塊）和目前設定不同的欄位標籤。"""
    out = []
    for f in FIELDS:
        if f.get("restart") and f["key"].startswith("narrative."):
            if get_path({"narrative": running}, f["key"], f.get("default")) != get_path(cfg, f["key"], f.get("default")):
                out.append(f["label"] if f["group"] == "敘事來源" else f"{f['group']}{f['label']}")
    return out


def snapshot(server_cfg: dict) -> dict:
    """啟動模型時的設定快照（server 區塊）。"""
    return copy.deepcopy(server_cfg)
