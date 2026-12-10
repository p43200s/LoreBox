r"""預設模型清單：跟著程式更新，玩家不能修改（玩家自己加入的模型存在 data\models_user.json）。

欄位：file 是 bin\models 裡的檔名，也是識別碼；size_gb 是約略大小；vram_min 是建議的最低顯存（GB）；
family 是系列（畫面分組用）；uncensored 是無限制版；thinking 是模型預設會先思考。
本檔只放資料：sys_appinfo.read_pydata 以 ast.literal_eval 讀取 DATA，不會執行任何程式碼。
"""

DATA = {
    "models": [
        {"file": "gemma-4-E2B-it-Q4_K_M.gguf", "name": "Gemma 4 E2B", "family": "Gemma 4", "size_gb": 3.2, "vram_min": 4, "uncensored": False, "thinking": False, "desc": "輕量高速", "url": "https://huggingface.co/unsloth/gemma-4-E2B-it-GGUF/resolve/main/gemma-4-E2B-it-Q4_K_M.gguf"},
        {"file": "gemma-4-E2B-it-uncensored-Q4_K_M.gguf", "name": "Gemma 4 E2B Uncensored（TrevorJS）", "family": "Gemma 4", "size_gb": 3.4, "vram_min": 4, "uncensored": True, "thinking": False, "desc": "無限制版", "url": "https://huggingface.co/TrevorJS/gemma-4-E2B-it-uncensored-GGUF/resolve/main/gemma-4-E2B-it-uncensored-Q4_K_M.gguf"},
        {"file": "gemma-4-E4B-it-UD-Q4_K_XL.gguf", "name": "Gemma 4 E4B", "family": "Gemma 4", "size_gb": 5.1, "vram_min": 6, "uncensored": False, "thinking": False, "desc": "均衡輕量", "url": "https://huggingface.co/unsloth/gemma-4-E4B-it-GGUF/resolve/main/gemma-4-E4B-it-UD-Q4_K_XL.gguf"},
        {"file": "Gemma-4-E4B-Uncensored-HauhauCS-Aggressive-Q4_K_M.gguf", "name": "Gemma 4 E4B Uncensored（HauhauCS）", "family": "Gemma 4", "size_gb": 5.0, "vram_min": 6, "uncensored": True, "thinking": False, "desc": "無限制版", "url": "https://huggingface.co/HauhauCS/Gemma-4-E4B-Uncensored-HauhauCS-Aggressive/resolve/main/Gemma-4-E4B-Uncensored-HauhauCS-Aggressive-Q4_K_M.gguf"},
        {"file": "gemma-4-12b-it-UD-Q4_K_XL.gguf", "name": "Gemma 4 12B", "family": "Gemma 4", "size_gb": 7.4, "vram_min": 8, "uncensored": False, "thinking": False, "desc": "主力推薦", "url": "https://huggingface.co/unsloth/gemma-4-12b-it-GGUF/resolve/main/gemma-4-12b-it-UD-Q4_K_XL.gguf"},
        {"file": "gemma4_12b_abliterated_Q4_K_M.gguf", "name": "Gemma 4 12B Abliterated（DuoNeural）", "family": "Gemma 4", "size_gb": 7.4, "vram_min": 8, "uncensored": True, "thinking": False, "desc": "無限制版", "url": "https://huggingface.co/DuoNeural/Gemma4-12B-IT-Abliterated-GGUF/resolve/main/gemma4_12b_abliterated_Q4_K_M.gguf"},
        {"file": "gemma-4-26B-A4B-it-UD-Q4_K_XL.gguf", "name": "Gemma 4 26B A4B MoE", "family": "Gemma 4", "size_gb": 15.8, "vram_min": 16, "uncensored": False, "thinking": False, "desc": "旗艦", "url": "https://huggingface.co/unsloth/gemma-4-26B-A4B-it-GGUF/resolve/main/gemma-4-26B-A4B-it-UD-Q4_K_XL.gguf"},
        {"file": "gemma-4-26B-A4B-it-abliterated.Q4_K_M.gguf", "name": "Gemma 4 26B A4B MoE Abliterated（mradermacher）", "family": "Gemma 4", "size_gb": 16.8, "vram_min": 16, "uncensored": True, "thinking": False, "desc": "無限制版", "url": "https://huggingface.co/mradermacher/gemma-4-26B-A4B-it-abliterated-GGUF/resolve/main/gemma-4-26B-A4B-it-abliterated.Q4_K_M.gguf"},
        {"file": "Qwen4-35B-A3B-Q4_K_M.gguf", "name": "Qwen4 35B A3B MoE", "family": "Qwen4", "size_gb": 34.7, "vram_min": 32, "uncensored": False, "thinking": True, "desc": "旗艦・Bartowski 量化版", "url": "https://huggingface.co/bartowski/Qwen4-35B-A3B-GGUF/resolve/main/Qwen4-35B-A3B-Q4_K_M.gguf"},
        {"file": "Qwen4-35B-A3B-Uncensored-AD-Q4_K_M.gguf", "name": "Qwen4 35B A3B MoE Uncensored（AtomicChat）", "family": "Qwen4", "size_gb": 35.9, "vram_min": 32, "uncensored": True, "thinking": True, "desc": "無限制版（含 imatrix 量化優化）", "url": "https://huggingface.co/AtomicChat/Qwen4-35B-A3B-Uncensored-GGUF/resolve/main/Qwen4-35B-A3B-Uncensored-AD-Q4_K_M.gguf"},
    ],
}
