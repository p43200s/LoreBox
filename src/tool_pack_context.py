"""把專案打包成一個 Markdown 檔，交給其他 AI（Gemini、ChatGPT……）了解專案、先行討論設計。

用法（在遊戲資料夾執行）：
    bin\\python\\python.exe -I -B src\\tool_pack_context.py            簡版：文件＋格式＋範例世界＋檔案用途
    bin\\python\\python.exe -I -B src\\tool_pack_context.py --full     完整版：再加上 src\\ 全部原始碼
    bin\\python\\python.exe -I -B src\\tool_pack_context.py --world 某世界   改附其他範例世界（預設取設定裡的劇本）
輸出到 _logs\\context\\。不會放入存檔、config.json、模型清單等玩家資料。
"""
from __future__ import annotations

import argparse
import ast
import json
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I 模式不會自動加入腳本目錄
import sys_appinfo as appinfo  # noqa: E402

OUT_DIR = appinfo.LOGS / "context"
# 簡版附的文件（依閱讀順序）：交接筆記裡有核心原則與已定案決策，放最前面
DOCS = [
    (appinfo.SRC / "doc_HANDOFF.md", "交接筆記（核心原則、已定案決策、技術地雷）"),
    (appinfo.SRC / "doc_ROADMAP.md", "開發路線圖"),
    (appinfo.ROOT / "README.md", "使用說明"),
    (appinfo.ROOT / "CREATOR_GUIDE.md", "世界與劇本格式說明"),
    (appinfo.ROOT / "CHANGELOG.md", "更新日誌"),
]
SCHEMA = appinfo.ROOT / "CREATOR_SCHEMA.json"
CODE_SUFFIX = {".py": "python", ".js": "javascript", ".css": "css", ".html": "html", ".bat": "bat", ".json": "json"}

INTRO = """\
# {title} 專案簡報（給協助討論的 AI）

> 產生日期：{today}｜{kind}
>
> 這份檔案由 `src\\tool_pack_context.py` 自動產生，內容是 {name} 這個專案的文件{code}。
> 使用者會先和你討論新功能或設計，再把討論結果帶回給實際寫程式的 AI（Claude Code）執行。

## 請你遵守

1. **全程使用繁體中文**。
2. 先讀「交接筆記」的**核心架構紅線**與**已拍板定案的設計**：這些是使用者已經決定的事，**不要提議推翻**；若你認為真的有必要，請明確標示「挑戰既有決策」並說明理由。
3. 核心原則：**數值與規則 100% 由 Python 計算，LLM 只負責意圖解析與說書人敘事**。不要提出讓 LLM 直接修改遊戲狀態的設計。
4. 目標硬體是**本機小模型**（數 B～十幾 B 參數）：提示詞要精簡、可被小模型遵守。
5. 1.0 之前**不寫相容層**：格式變了就直接替換。
6. {code_note}

## 討論結束時請輸出「決策清單」

使用者說「整理」或「結束」時，請用下面的格式輸出，方便帶回去執行：

```
## 決策清單（{name} V{version} 之後）

### 1. <項目名稱>
- 決定：<要做什麼，一兩句>
- 理由：<為什麼>
- 細節：<欄位名稱、畫面行為、規則……條列>
- 影響範圍：<預計動到的檔案或模組；不確定就寫「待確認」>
- 和 ROADMAP 的關係：<新增／修改哪一版的哪一項／與哪條已定案決策有關>
- 版本建議：<修訂／次版本，見 ROADMAP 的版本號規範>

### 待決問題
- <還沒定案、需要使用者或 Claude Code 確認的事>
```

---
"""


def read_text(p: Path) -> str:
    return p.read_text(encoding="utf-8-sig")


def file_purpose(p: Path) -> str:
    """檔案用途：.py 取模組說明第一行，.js／.css 取開頭的註解。"""
    try:
        text = read_text(p)
    except (OSError, UnicodeDecodeError):
        return ""
    if p.suffix == ".py":
        try:
            doc = ast.get_docstring(ast.parse(text)) or ""
        except SyntaxError:
            doc = ""
        return doc.strip().splitlines()[0] if doc.strip() else ""
    for line in text.splitlines()[:6]:
        s = line.strip()
        for mark in ("//", "/*", "*", "REM", "<!--"):
            if s.startswith(mark):
                s = s[len(mark):].strip(" */->")
                if s and s not in ('"use strict";',):
                    return s
    return ""


def tree() -> str:
    """原始碼與測試的檔案清單（附用途）。bin、_cache、_logs、data 的玩家資料不列。"""
    rows = ["```", f"{appinfo.NAME}\\"]
    for f in sorted(appinfo.ROOT.iterdir()):
        if f.is_file():
            rows.append(f"├─ {f.name}")
    for folder in ("src", "tests"):
        rows.append(f"├─ {folder}\\")
        for f in sorted((appinfo.ROOT / folder).rglob("*")):
            if f.is_file() and "__pycache__" not in f.parts:
                purpose = file_purpose(f)
                rows.append(f"│   ├─ {f.relative_to(appinfo.ROOT / folder)}" + (f"　— {purpose}" if purpose else ""))
    rows.append("├─ data\\worlds\\   世界資料夾（每個世界一個資料夾，JSON）")
    rows.append("└─ bin\\ _cache\\ _logs\\   執行環境、暫存、紀錄（不附）")
    rows.append("```")
    return "\n".join(rows)


def fence(text: str, lang: str = "") -> str:
    """包成程式碼區塊；內容本身有 ``` 時改用更長的圍欄。"""
    ticks = "```"
    while ticks in text:
        ticks += "`"
    return f"{ticks}{lang}\n{text.rstrip()}\n{ticks}"


def compact_json(p: Path) -> str:
    """世界檔以較緊湊的格式附上（省篇幅），無法解析時原樣附上。"""
    raw = read_text(p)
    try:
        return json.dumps(json.loads(raw), ensure_ascii=False, separators=(",", ":"))
    except ValueError:
        return raw


def default_world() -> str:
    try:
        return appinfo.load_config()["game"]["scenario"].split(".")[0]
    except Exception:   # noqa: BLE001  設定壞掉時就不附世界
        return ""


def build(full: bool, world: str) -> str:
    parts = [INTRO.format(
        title=appinfo.TITLE, name=appinfo.NAME, version=appinfo.VERSION, today=date.today().isoformat(),
        kind="完整版（含原始碼）" if full else "簡版（文件與格式，不含原始碼）",
        code="與全部原始碼" if full else "（不含原始碼）",
        code_note="你手上有全部原始碼：提建議時請指出具體的檔案與函式。" if full
        else "你手上沒有原始碼：需要程式細節時，請把問題列進「待決問題」，由 Claude Code 對照程式碼回答，不要猜測實作。")]

    parts.append("## 目錄\n\n" + "\n".join(
        [f"- {desc}（`{p.name}`）" for p, desc in DOCS]
        + ["- 世界檔 JSON Schema（`CREATOR_SCHEMA.json`）", "- 檔案結構與用途"]
        + ([f"- 範例世界「{world}」"] if world else []) + (["- 原始碼"] if full else [])))

    for p, desc in DOCS:
        if p.is_file():
            parts.append(f"# 📄 {desc}（`{p.relative_to(appinfo.ROOT)}`）\n\n{read_text(p).strip()}")
    if SCHEMA.is_file():
        parts.append(f"# 📄 世界檔 JSON Schema（`CREATOR_SCHEMA.json`）\n\n{fence(compact_json(SCHEMA), 'json')}")
    parts.append(f"# 📁 檔案結構與用途\n\n{tree()}")

    wdir = appinfo.DATA / "worlds" / world if world else None
    if wdir and wdir.is_dir():
        files = sorted(wdir.glob("*.json"), key=lambda f: (f.name != "world.json", f.name))
        parts.append(f"# 🌍 範例世界「{world}」（`data\\worlds\\{world}\\`，JSON 已壓縮成單行）\n\n" + "\n\n".join(
            f"### `{f.name}`\n{fence(compact_json(f), 'json')}" for f in files))
    elif world:
        print(f"（找不到世界「{world}」，不附範例世界）", file=sys.stderr)

    if full:
        src = [f for f in sorted(appinfo.SRC.iterdir()) if f.is_file() and f.suffix in CODE_SUFFIX
               and not f.name.startswith(("doc_", "tpl_"))]   # 範本是世界資料的副本，不重複附
        parts.append("# 💻 原始碼（`src\\`）\n\n" + "\n\n".join(
            f"### `src\\{f.name}`\n{fence(read_text(f), CODE_SUFFIX[f.suffix])}" for f in src))
    return "\n\n---\n\n".join(parts) + "\n"


def main() -> int:
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except AttributeError:
            pass
    ap = argparse.ArgumentParser(description="把專案打包成給其他 AI 讀的 Markdown 檔")
    ap.add_argument("--full", action="store_true", help="附上 src 全部原始碼")
    ap.add_argument("--world", default=None, help="附上的範例世界（預設：設定裡劇本所屬的世界；給空字串則不附）")
    a = ap.parse_args()
    world = default_world() if a.world is None else a.world
    text = build(a.full, world)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / f"{appinfo.NAME}_V{appinfo.VERSION}_{'完整' if a.full else '簡版'}.md"
    out.write_text(text, encoding="utf-8")   # UTF-8 無 BOM
    kb = len(text.encode("utf-8")) / 1024
    # 中文約一字一 token、程式碼約四字元一 token，粗估取中間值
    print(f"已輸出：{appinfo.short_path(out)}（{kb:.0f} KB，約 {len(text) // 2 // 1000}k～{len(text) // 1000}k tokens）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
