r"""遊戲名稱、版本與執行環境的位置。

名稱與版本的唯一來源是 src\app.json；程式、網頁（伺服器送出 HTML 時代入）與批次檔都從這裡讀。
所有路徑都集中在這裡，其他模組一律用 appinfo.X，不自己組路徑。

遊戲資料夾（ROOT）：
  src\      程式：只有一層，用檔名前綴分類（sys_ 系統、eng_ 推論引擎、game_ 故事引擎、ws_ 工坊、web_ 網頁、
            default_ 內附的預設資料（.py，只放 DATA 常值，用 read_pydata 讀）、tool_ 批次檔、doc_ 開發文件）
  bin\      Python、llama.cpp、模型（start.bat 與主選單的「環境設定」建置）
  data\     世界、存檔、匯出的故事、玩家設定（config.json 刪除後自動重建；models_user.json 是玩家自訂的模型清單）
  _logs\    記錄檔（每次啟動覆寫）
  _cache\   暫存檔（temp，網頁版啟動時清空）、遊戲視窗專用的瀏覽器設定檔（browser）
  _cache 與 _logs 可以整個刪除，下次啟動自動重建（只會失去視窗位置與記錄）。
沙盒：遊戲用到的所有東西都放在遊戲資料夾裡，不寫到系統或使用者的其他地方。
sandbox() 把本行程與子行程（llama-server、瀏覽器）的暫存資料夾指到 _cache\temp。
"""
from __future__ import annotations

import ast
import copy
import json
import os
import shutil
import time
from pathlib import Path

SRC = Path(__file__).resolve().parent
ROOT = SRC.parent
_INFO = json.loads((SRC / "app.json").read_text(encoding="utf-8-sig"))
NAME: str = _INFO["name"]
VERSION: str = _INFO["version"]
TITLE = f"{NAME} V{VERSION}"

# LOREBOX_BIN 只給自動化測試用（指到暫存資料夾）
BIN = Path(os.environ.get("LOREBOX_BIN") or ROOT / "bin").resolve()
CACHE = ROOT / "_cache"
TEMP = CACHE / "temp"
BROWSER_PROFILE = CACHE / "browser"
BROWSER_CACHE = TEMP / "browser"     # 瀏覽器的網頁快取（跟著 temp 在啟動時清掉）
LOGS = ROOT / "_logs"
DATA = (ROOT / "data").resolve()
SAVES = DATA / "saves"
AUTOSAVE = SAVES / "autosave.json"   # 自動存檔只有一份（不分劇本），每回合直接覆蓋
EXPORTS = DATA / "exports"           # 匯出的故事（txt／md）
WEB = SRC                            # 網頁檔（web_*.html／.js／.css）也在 src

# 玩家設定檔放在 data\（屬於玩家資料）。刪除或損毀時，從 src\ 內附的預設資料自動重建
CONFIG = DATA / "config.json"
DEFAULT_CONFIG = SRC / "default_config.py"
# 連線 API 的金鑰（eng_narrative）：不寫進 config.json，畫面不顯示全文，tool_pack_context 不打包。
# LOREBOX_SECRETS 只給自動化測試用
SECRETS = Path(os.environ.get("LOREBOX_SECRETS") or DATA / "secrets.json")
# 模型清單：預設清單跟著程式（唯讀），玩家自己加入的另存一份（不存在＝空清單）
# LOREBOX_CATALOG／LOREBOX_USER_MODELS 只給自動化測試用
DEFAULT_CATALOG = Path(os.environ.get("LOREBOX_CATALOG") or SRC / "default_models_catalog.py")
USER_MODELS = Path(os.environ.get("LOREBOX_USER_MODELS") or DATA / "models_user.json")
# 章節傳承包：到達結局時產生，開下一章時選用
LEGACY = DATA / "legacy"
# 人物卡：自創主角匯出的人物卡，開新局時可以匯入（跨世界只帶名稱與文字欄位）
CARDS = DATA / "cards"
GALLERY = DATA / "gallery"   # 結局與人物圖鑑（每個世界一個檔案，0.12.0）


def _read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def read_pydata(path: Path):
    """讀 src\\default_*.py 這類資料檔：取出 `DATA = <常值>` 的值（ast.literal_eval，不執行程式碼）。"""
    tree = ast.parse(path.read_text(encoding="utf-8-sig"), str(path))
    for node in tree.body:
        if isinstance(node, ast.Assign) and [getattr(t, "id", None) for t in node.targets] == ["DATA"]:
            return ast.literal_eval(node.value)
    raise ValueError(f"{path.name} 裡沒有 DATA = ...")


_DEFAULT_CONFIG_CACHE: dict | None = None


def default_config() -> dict:
    """玩家設定的預設內容（每次回傳新的副本，可以放心修改）。"""
    global _DEFAULT_CONFIG_CACHE
    if _DEFAULT_CONFIG_CACHE is None:
        _DEFAULT_CONFIG_CACHE = read_pydata(DEFAULT_CONFIG)
    return copy.deepcopy(_DEFAULT_CONFIG_CACHE)


def replace_file(tmp: Path, path: Path, wait: float = 2.0) -> None:
    """tmp 取代 path（先寫暫存檔再取代的最後一步）。Windows 上別的程式剛好開著 path（防毒軟體掃描、
    編輯器、另一個請求正在讀）時取代會被拒絕（PermissionError），短暫重試；超過 wait 秒才放棄。"""
    end = time.monotonic() + wait
    while True:
        try:
            tmp.replace(path)
            return
        except PermissionError:
            if time.monotonic() > end:
                raise
            time.sleep(0.05)


def remove_file(path: Path, wait: float = 2.0) -> None:
    """刪檔；檔案剛好被別的程式開著（防毒軟體掃描、剛寫完的存檔還沒放開）時短暫重試，同 replace_file。"""
    end = time.monotonic() + wait
    while True:
        try:
            path.unlink()
            return
        except PermissionError:
            if time.monotonic() > end:
                raise
            time.sleep(0.05)


def read_text(path: Path, encoding: str = "utf-8", wait: float = 2.0) -> str:
    """讀文字檔；檔案剛好正在被取代（Windows 的 PermissionError）時短暫重試。"""
    end = time.monotonic() + wait
    while True:
        try:
            return path.read_text(encoding=encoding)
        except PermissionError:
            if time.monotonic() > end:
                raise
            time.sleep(0.05)


def write_json(path: Path, data) -> None:
    """寫 JSON（UTF-8 無 BOM、縮排 4），先寫暫存檔再取代。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=4) + "\n", encoding="utf-8")
    replace_file(tmp, path)


def _merge_defaults(cfg: dict, default: dict) -> dict:
    """預設檔有、玩家設定檔沒有的鍵補上預設值（只補缺的，不覆蓋玩家改過的值）。"""
    out = dict(cfg)
    for k, v in default.items():
        if k not in out:
            out[k] = v
        elif isinstance(v, dict) and isinstance(out[k], dict):
            out[k] = _merge_defaults(out[k], v)
    return out


def ensure_file(path: Path, default: dict) -> str:
    """設定檔不存在或不是合法 JSON 時，以預設內容重建（損毀的原檔改名保留）。回傳 ok / created / repaired。"""
    if path.is_file():
        try:
            _read_json(path)
            return "ok"
        except (OSError, ValueError):
            bad = path.with_name(f"{path.name}.bad-{time.strftime('%Y%m%d-%H%M%S')}")
            path.replace(bad)
            status = "repaired"
    else:
        status = "created"
    write_json(path, default)
    return status


def load_config(path: Path | None = None) -> dict:
    """讀取玩家設定（預設 data\\config.json），缺少的項目用預設值補上。
    指定其他路徑（測試用）時不會重建，只做預設值合併。"""
    default = default_config()
    if path is None:
        path = CONFIG
        ensure_file(path, default)
    return _merge_defaults(_read_json(path), default)


def short_path(p: Path) -> str:
    """畫面上顯示的短路徑：遊戲資料夾內的路徑寫成 ..\\<資料夾名稱>\\…，避免太長而超出欄框。"""
    try:
        return "..\\" + str(Path(ROOT.name) / Path(p).resolve().relative_to(ROOT.resolve()))
    except ValueError:
        return str(p)


def clear_temp() -> None:
    """清空 _cache\\temp（網頁版啟動時呼叫）。不在關閉時清：那時 llama-server、瀏覽器可能還鎖著檔案。
    刪不掉的（例如另一個執行中的遊戲正在用）就略過。"""
    if TEMP.is_dir():
        for p in TEMP.iterdir():
            try:
                shutil.rmtree(p) if p.is_dir() else p.unlink()
            except OSError:
                pass


def sandbox() -> None:
    """暫存檔一律寫到 _cache\\temp（子行程會繼承）；llama.cpp 的下載快取也留在遊戲資料夾裡。"""
    TEMP.mkdir(parents=True, exist_ok=True)
    for k in ("TEMP", "TMP", "TMPDIR"):
        os.environ[k] = str(TEMP)
    os.environ["LLAMA_CACHE"] = str(CACHE / "llama")
    os.environ["PYTHONNOUSERSITE"] = "1"
    import tempfile
    tempfile.tempdir = None   # 讓 tempfile 重新讀取 TEMP


class InstanceLock:
    """同一份設定只允許一個 LoreBox 在執行（避免兩個都載入模型、搶著寫同一個自動存檔）。
    鎖住設定檔旁的 <設定檔名>.lock（行程結束時系統自動解鎖），檔案內容是執行中那一個的網址。"""

    def __init__(self, cfg_path: Path):
        self.path = cfg_path.with_name(cfg_path.stem + ".lock")
        self.f = None

    def acquire(self) -> bool:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        f = os.fdopen(os.open(self.path, os.O_RDWR | os.O_CREAT), "r+b")
        try:
            if os.name == "nt":
                import msvcrt
                f.seek(4096)   # 鎖在內容之後的位元組：別的行程還讀得到網址
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            f.close()
            return False
        self.f = f
        self.write("")
        return True

    def write(self, url: str) -> None:
        self.f.seek(0)
        self.f.truncate()
        self.f.write(url.encode("utf-8"))
        self.f.flush()

    def running_url(self, timeout: float = 20) -> str:
        """另一個執行中的網址（它可能還在啟動，最多等 timeout 秒）。"""
        end = time.monotonic() + timeout
        while True:
            try:
                url = self.path.read_text(encoding="utf-8").strip()
            except OSError:
                url = ""
            if url or time.monotonic() > end:
                return url
            time.sleep(0.3)
