"""執行環境的安裝：下載 llama.cpp 與模型。只用標準函式庫。

下載一律先寫到 <檔名>.part（可續傳），完整收到後才改名；失敗或取消時保留 .part，下次從斷點繼續。
所有對外連線都由使用者在環境設定面板按下按鈕後才發出，網址與大小會先顯示給使用者確認。
"""
import json
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from typing import Callable

import sys_appinfo as appinfo

USER_AGENT = {"User-Agent": f"{appinfo.NAME}/{appinfo.VERSION}"}
GITHUB_RELEASES = "https://api.github.com/repos/ggml-org/llama.cpp/releases?per_page=10"

# llama.cpp 的 Windows 預編譯版本：主程式壓縮檔的檔名樣式；CUDA 版另需 cudart-llama-<同樣式>
BACKENDS = {
    "cuda13": {"label": "NVIDIA CUDA 13", "pattern": r"bin-win-cuda-13\.[0-9]+-x64\.zip$",
               "desc": "NVIDIA 顯示卡的首選，速度最快。需要 580 版以上的驅動，支援 GTX 16／RTX 20 系列以後的顯示卡"
                       "（GTX 10 系列以前不支援）。會另外下載 CUDA 執行庫，檔案最大。"},
    "cuda12": {"label": "NVIDIA CUDA 12", "pattern": r"bin-win-cuda-12\.[0-9]+-x64\.zip$",
               "desc": "給較舊的 NVIDIA 顯示卡（GTX 900／10 系列）或驅動低於 580 版的電腦，需要 528 版以上的驅動。"
                       "速度和 CUDA 13 相近，同樣會另外下載 CUDA 執行庫。"},
    "vulkan": {"label": "Vulkan", "pattern": r"bin-win-vulkan-x64\.zip$",
               "desc": "給 AMD Radeon、Intel Arc 等非 NVIDIA 顯示卡；NVIDIA 顯示卡也能用但比 CUDA 慢。"
                       "只需要一般的顯示卡驅動，檔案小。內顯也能跑，但速度有限。"},
    "cpu": {"label": "只用 CPU", "pattern": r"bin-win-cpu-x64\.zip$",
            "desc": "沒有獨立顯示卡時使用，完全用處理器和系統記憶體運算。速度明顯較慢（每秒數個字），"
                    "請搭配最小的模型；需要 8 GB 以上的記憶體。"},
}


class InstallError(Exception):
    pass


class Cancelled(InstallError):
    pass


Progress = Callable[[int, int], None]   # (已下載位元組, 總位元組；未知時 -1)


# === 下載 ===

def _check_download(part: Path, size: int, magic: bytes) -> None:
    """下載完的檔案和預期不符（大小不對、開頭不是該有的格式標記）時刪掉 .part，下次從頭下載。"""
    have = part.stat().st_size
    problem = ""
    if size > 0 and have != size:
        problem = f"檔案大小不符（收到 {have} 位元組，應為 {size}）"
    elif magic:
        with open(part, "rb") as f:
            if f.read(len(magic)) != magic:
                problem = "下載到的不是正確的檔案（可能是網站回傳的錯誤頁面）"
    if problem:
        part.unlink(missing_ok=True)
        raise InstallError(f"{problem}，已刪除，請重新下載")


def download(url: str, dest: Path, progress: Progress | None = None, cancel: threading.Event | None = None,
             timeout: float = 30, size: int = 0, magic: bytes = b"") -> Path:
    """可續傳的下載。成功時回傳 dest；失敗丟 InstallError，取消丟 Cancelled（都保留 .part）。
    size：已知的正確大小（位元組，0＝不檢查）；magic：檔案開頭該有的格式標記。不符時刪掉 .part 並丟 InstallError。"""
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    have = part.stat().st_size if part.exists() else 0
    req = urllib.request.Request(url, headers=USER_AGENT)
    if have:
        req.add_header("Range", f"bytes={have}-")
    try:
        resp = urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        if e.code == 416 and have:      # .part 已經是完整檔案（或比完整檔案還大：檢查後刪掉）
            if size <= 0:
                size = probe_size(url)
            _check_download(part, size, magic)
            part.replace(dest)
            return dest
        raise InstallError(f"下載失敗：HTTP {e.code} {e.reason}（{url}）") from None
    except (urllib.error.URLError, OSError) as e:
        raise InstallError(f"無法連線：{e}（{url}）") from None
    with resp:
        if have and resp.status != 206:   # 伺服器不支援續傳：從頭來
            have = 0
        length = resp.headers.get("Content-Length")
        total = have + int(length) if length else -1
        done = have
        last = 0.0
        try:
            with open(part, "ab" if have else "wb") as f:
                while True:
                    if cancel and cancel.is_set():
                        raise Cancelled("已取消（保留已下載的部分，下次會續傳）")
                    chunk = resp.read(1 << 18)
                    if not chunk:
                        break
                    f.write(chunk)
                    done += len(chunk)
                    if progress and time.monotonic() - last > 0.25:
                        progress(done, total)
                        last = time.monotonic()
        except (OSError, urllib.error.URLError) as e:
            raise InstallError(f"傳輸中斷：{e}（保留已下載的部分，下次會續傳）") from None
    if progress:
        progress(done, total)
    if total > 0 and done < total:
        raise InstallError(f"連線中斷：收到 {done} / {total} 位元組（下次會續傳）")
    _check_download(part, size if size > 0 else max(total, 0), magic)
    part.replace(dest)
    return dest


# === llama.cpp ===

def llama_version(bin_dir: Path) -> str | None:
    """已安裝的 llama-server 版本（例如「b12977」），沒有安裝時回傳 None。"""
    exe = bin_dir / "llama" / "llama-server.exe"
    if not exe.is_file():
        return None
    try:   # 由本程式安裝的版本有紀錄檔，不必執行 llama-server
        tag = json.loads((exe.parent / "lorebox_version.json").read_text(encoding="utf-8")).get("tag")
        if tag:
            return tag
    except (OSError, ValueError):
        pass
    try:
        out = subprocess.run([str(exe), "--version"], capture_output=True, text=True, timeout=20,
                             errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        m = re.search(r"build (\d+)", out.stdout + out.stderr)
        return f"b{m.group(1)}" if m else "（版本不明）"
    except (OSError, subprocess.TimeoutExpired):
        return "（版本不明）"


def llama_release(backend: str, api_url: str = GITHUB_RELEASES) -> dict:
    """查詢最新的 llama.cpp 版本，回傳 {tag, files: [{name, url, size}]}（CUDA 版含 cudart）。"""
    if backend not in BACKENDS:
        raise InstallError(f"不認得的版本：{backend}")
    try:
        with urllib.request.urlopen(urllib.request.Request(api_url, headers=USER_AGENT), timeout=20) as r:
            releases = json.loads(r.read().decode("utf-8"))
    except (urllib.error.URLError, OSError, json.JSONDecodeError) as e:
        raise InstallError(f"查詢 llama.cpp 版本失敗：{e}") from None
    pattern = BACKENDS[backend]["pattern"]
    for rel in releases:
        if rel.get("draft"):
            continue
        assets = rel.get("assets") or []
        main = next((a for a in assets if re.search(pattern, a["name"]) and not a["name"].startswith("cudart-")), None)
        if not main:
            continue
        files = [main]
        if backend.startswith("cuda"):
            rt = next((a for a in assets if a["name"].startswith("cudart-") and re.search(pattern, a["name"])), None)
            if rt:
                files.append(rt)
        return {"tag": rel.get("tag_name", "?"), "backend": backend,
                "files": [{"name": a["name"], "url": a["browser_download_url"], "size": a.get("size", 0)} for a in files]}
    raise InstallError(f"最近的版本中找不到 {BACKENDS[backend]['label']} 的 Windows 預編譯檔")


def install_llama(bin_dir: Path, release: dict, progress: Callable[[str, int, int], None] | None = None,
                  cancel: threading.Event | None = None, before_swap: Callable[[], None] | None = None) -> str:
    """下載並安裝到 bin/llama。先解壓到暫存資料夾、確認有 llama-server.exe 才取代舊版。回傳版本標籤。"""
    cache = bin_dir / "_downloads"
    zips = []
    for f in release["files"]:
        zips.append(download(f["url"], cache / f["name"], (lambda d, t, n=f["name"]: progress(n, d, t)) if progress else None,
                             cancel, size=int(f.get("size") or 0), magic=b"PK"))
    tmp = bin_dir / "llama.new"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        for z in zips:
            with zipfile.ZipFile(z) as zf:
                for name in zf.namelist():   # 壓縮檔內的路徑不能跑出暫存資料夾
                    target = (tmp / name).resolve()
                    if tmp.resolve() not in target.parents and target != tmp.resolve():
                        raise InstallError(f"壓縮檔內有不安全的路徑：{name}")
                zf.extractall(tmp)
        exe = next(tmp.rglob("llama-server.exe"), None)
        if exe is None:
            raise InstallError("下載的檔案裡沒有 llama-server.exe")
        if exe.parent != tmp:           # 有些版本多包一層資料夾：把最上層的檔案（例如 cudart 的 DLL）併進去再拉平
            inner = exe.parent
            for p in tmp.iterdir():
                if p.is_file():
                    shutil.copy2(p, inner / p.name)
            flat = bin_dir / "llama.flat"
            shutil.rmtree(flat, ignore_errors=True)
            inner.rename(flat)
            shutil.rmtree(tmp)
            flat.rename(tmp)
        (tmp / "lorebox_version.json").write_text(
            json.dumps({"tag": release["tag"], "backend": release.get("backend"),
                        "installed": time.strftime("%Y-%m-%d %H:%M")}, ensure_ascii=False), encoding="utf-8")
        if before_swap:
            before_swap()                # 例如先停掉正在用舊版的 llama-server
        dest = bin_dir / "llama"
        old = bin_dir / "llama.old"
        shutil.rmtree(old, ignore_errors=True)
        if dest.exists():
            dest.rename(old)
        try:
            tmp.rename(dest)
        except OSError:
            if old.exists() and not dest.exists():   # 新版放不進去：把舊版放回原位，至少還能用
                old.rename(dest)
            raise
        shutil.rmtree(old, ignore_errors=True)
    except (zipfile.BadZipFile, OSError) as e:
        shutil.rmtree(tmp, ignore_errors=True)
        for z in zips:                   # 壞掉的壓縮檔刪掉，下次重新下載
            z.unlink(missing_ok=True)
        raise InstallError(f"安裝失敗：{e}") from None
    except InstallError:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    shutil.rmtree(cache, ignore_errors=True)
    return release["tag"]


# === 模型檔 ===
# 模型清單（預設＋玩家自訂）的管理在 eng_models.py；這裡只負責檔名檢查、下載與複製。

_BAD_NAME = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


def safe_model_name(name: str) -> str:
    """模型檔名（也是模型的識別碼）：.gguf 結尾、不含路徑與 Windows 不允許的字元。中文、空白可以。"""
    if not name or len(name) > 200 or _BAD_NAME.search(name) or name.startswith(".") \
            or not name.lower().endswith(".gguf") or name.strip() != name:
        raise InstallError(f"模型檔名不合法：{name!r}")
    return name


def normalize_url(url: str) -> str:
    """整理玩家貼上的網址：Hugging Face 的「檔案頁面」（/blob/）換成直接下載（/resolve/），去掉 ?download=true。"""
    url = (url or "").strip()
    if not re.match(r"https?://", url, re.I):
        raise InstallError("網址必須以 http:// 或 https:// 開頭")
    url = re.sub(r"^(https?://(?:www\.)?(?:huggingface\.co|hf-mirror\.com)/[^?#]+?)/blob/", r"\1/resolve/", url, flags=re.I)
    return re.sub(r"\?download=true$", "", url)


def file_from_url(url: str) -> str:
    """從網址取出 .gguf 檔名（不合法時丟 InstallError）。"""
    name = urllib.parse.unquote(urllib.parse.urlparse(url).path.rsplit("/", 1)[-1])
    if not name.lower().endswith(".gguf"):
        raise InstallError("網址要直接指向 .gguf 檔案（例如 Hugging Face 檔案頁面上的下載連結）")
    return safe_model_name(name)


def probe_size(url: str, timeout: float = 15) -> int:
    """用 HEAD 請求查詢檔案大小（位元組，會跟著轉址）；查不到時回傳 -1。"""
    try:
        req = urllib.request.Request(url, headers=USER_AGENT, method="HEAD")
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return int(r.headers.get("Content-Length") or -1)
    except (urllib.error.URLError, OSError, ValueError):
        return -1


def install_model(bin_dir: Path, entry: dict, progress: Progress | None = None,
                  cancel: threading.Event | None = None) -> Path:
    name = safe_model_name(entry["file"])
    return download(entry["url"], bin_dir / "models" / name, progress, cancel, timeout=60, magic=b"GGUF")


def copy_model(src: Path, dest: Path, progress: Progress | None = None,
               cancel: threading.Event | None = None) -> Path:
    """把電腦上的模型檔複製進 bin\\models：先寫 <檔名>.part，完整複製才改名；取消或失敗時刪掉 .part。"""
    part = dest.with_name(dest.name + ".part")
    dest.parent.mkdir(parents=True, exist_ok=True)
    total = src.stat().st_size
    done = 0
    last = 0.0
    try:
        with open(src, "rb") as fi, open(part, "wb") as fo:
            while True:
                if cancel and cancel.is_set():
                    raise Cancelled("已取消複製")
                chunk = fi.read(1 << 23)
                if not chunk:
                    break
                fo.write(chunk)
                done += len(chunk)
                if progress and time.monotonic() - last > 0.25:
                    progress(done, total)
                    last = time.monotonic()
    except OSError as e:
        part.unlink(missing_ok=True)
        raise InstallError(f"複製失敗：{e}") from None
    except Cancelled:
        part.unlink(missing_ok=True)
        raise
    if progress:
        progress(done, total)
    part.replace(dest)
    return dest
