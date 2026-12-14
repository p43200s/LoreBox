r"""玩家設定 data\config.json 的預設內容。

config.json 不存在或損毀時用它重建，玩家設定檔缺少的鍵也用它補上（只補缺的，不覆蓋玩家改過的值）。
本檔只放資料：sys_appinfo.read_pydata 以 ast.literal_eval 讀取 DATA，不會執行任何程式碼。
"""

DATA = {
    "web": {
        "port": 8765,
        "open_browser": True,
    },
    "server": {
        "port": 8080,
        "model": "",
        "ctx_size": 16384,
        "gpu_layers": 99,
        "batch_size": 2048,
        "ubatch_size": 512,
        "flash_attn": True,
        "kv_cache_quant": "q8_0",
        "disable_thinking": True,
        "load_timeout": 300,      # 等待模型載入的上限（秒）
        "request_timeout": 180,   # 等待模型回應的上限（秒），超過就當作失敗
    },
    "narrative": {
        "source": "local",   # 敘事來源：local 本機模型、api 連線 API、manual 手動拋接、none 無 AI（見 eng_narrative）
        "api": {
            "base_url": "",  # OpenAI 相容網址，例如 https://generativelanguage.googleapis.com/v1beta/openai
            "model": "",
            "timeout": 120,
        },
    },
    "sampling": {
        "intent": {
            "temperature": 0.1,
            "max_tokens": 200,
        },
        "narrate": {
            "temperature": 0.85,
            "top_p": 0.92,
            "min_p": 0.05,
            "repeat_penalty": 1.08,
            "dry_multiplier": 0.8,     # DRY 取樣器：壓低小模型重複用詞（llama.cpp 專用，連線 API 不送）
            "dry_base": 1.75,
            "dry_allowed_length": 2,
            "max_tokens": 1024,
        },
        "summary": {
            "temperature": 0.3,
            "max_tokens": 1500,
        },
        "suggest": {
            "temperature": 0.8,
            "max_tokens": 400,
        },
    },
    "game": {
        "scenario": "",   # 沒有自動存檔時開新局用的劇本（世界ID.劇本ID）；空白或無效時用第一個載入得了的劇本
        "intent_reason": False,
        "suggestions": "auto",
        "memory": {
            "recent_turns": 6,
            "summary_chunk": 4,
            "summary_max_chars": 800,
            "chronicle_entries": 12,
            "lore_scan_turns": 2,
            "lore_max_entries": 4,
            "full_cards_max": 6,
            "full_locations_max": 8,
            "review": "ai",
        },
        "nsfw": False,
        "show_numbers": True,
        "show_chance": True,
    },
    "setup": {
        "params_done": False,
    },
    "ui": {
        "theme": "light",
        "font": "jhenghei",
        "font_size": 12,
        "story_font": "jhenghei",
        "story_font_size": 14,
    },
}
