r"""模型清單：預設清單＋玩家自訂清單＋bin\models 裡的本機檔案，合併成環境設定「模型管理」的一張表。

模型的識別碼是檔名（file），config.json 的 server.model 存的也是檔名。三種來源：
- default：src\default_models_catalog.py（DATA 常值），跟著程式更新；玩家只能下載、啟用、刪除檔案
- user：data\models_user.json（不存在＝空清單），玩家可以加入、編輯、移出清單。每一筆可以有
    url  → 從網址下載到 bin\models
    path → 使用電腦上其他位置的檔案（不複製、不搬動）；檔名和預設清單相同時，表示「這個預設模型的檔案在別處」
    兩者都沒有 → 玩家手動放進 bin\models、再加進清單取名字的檔案
- local：bin\models 裡有檔案，兩份清單都沒有（例如新版本拿掉的預設模型、玩家手動放進來的檔案）

不在 bin\models 的檔案，遊戲一律不刪除，只能移出清單。
"""
from __future__ import annotations

import base64
import json
import subprocess
from pathlib import Path

import sys_appinfo as appinfo
from eng_installer import InstallError, safe_model_name

USER_NOTE = ("玩家自訂的模型清單（環境設定「模型管理」會修改這個檔案）。url：從網址下載到 bin\\models；"
             "path：使用電腦上其他位置的檔案（不複製）。刪除這個檔案＝清空自訂清單，不會刪除任何模型檔。")
EDITABLE = ("name", "desc", "url", "family", "vram_min", "uncensored", "thinking")


def _read(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def load_default(path: Path | None = None) -> list[dict]:
    try:
        data = appinfo.read_pydata(path or appinfo.DEFAULT_CATALOG)
    except (OSError, ValueError, SyntaxError):
        data = {}
    models = data.get("models", []) if isinstance(data, dict) else []
    return [m for m in models if isinstance(m, dict) and m.get("file") and m.get("url")]


def load_user(path: Path | None = None) -> list[dict]:
    models = _read(path or appinfo.USER_MODELS).get("models", [])
    return [m for m in models if isinstance(m, dict) and m.get("file")]


def save_user(models: list[dict], path: Path | None = None) -> None:
    """寫回自訂清單（UTF-8 無 BOM，一筆一行，先寫暫存檔再取代）。"""
    path = path or appinfo.USER_MODELS
    lines = ",\n".join("        " + json.dumps(m, ensure_ascii=False) for m in models)
    text = "{\n" + f'    "note": {json.dumps(USER_NOTE, ensure_ascii=False)},\n' \
        + '    "models": [\n' + lines + ("\n" if models else "") + "    ]\n}\n"
    json.loads(text)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(text.encode("utf-8"))
    appinfo.replace_file(tmp, path)


def local_files(bin_dir: Path) -> dict[str, float]:
    """bin\\models 裡的 .gguf（不含視覺投影檔 mmproj）：{檔名: GB}。"""
    d = bin_dir / "models"
    if not d.is_dir():
        return {}
    return {p.name: round(p.stat().st_size / 1024 ** 3, 1)
            for p in sorted(d.glob("*.gguf")) if p.is_file() and not p.name.lower().startswith("mmproj")}


def _gb(p: Path) -> float | None:
    try:
        return round(p.stat().st_size / 1024 ** 3, 1)
    except OSError:
        return None


def resolve(bin_dir: Path, file: str) -> Path:
    """模型檔的實際位置：自訂清單指定了 path 就用它，否則在 bin\\models。"""
    for m in load_user():
        if m["file"] == file and m.get("path"):
            return Path(m["path"])
    return bin_dir / "models" / file


def available(bin_dir: Path) -> list[dict]:
    """可以啟用的模型（檔案存在）：[{name, size_gb}]，name 是檔名。"""
    out = dict(local_files(bin_dir))
    for m in load_user():
        if m.get("path"):
            size = _gb(Path(m["path"]))
            if size is not None:
                out[m["file"]] = size
    return [{"name": k, "size_gb": v} for k, v in sorted(out.items())]


def fits(m: dict, hw: dict) -> bool:
    """適合這台電腦：有顯示卡時看 vram_min（沒寫就用檔案大小＋1 GB）；只有 CPU 時，檔案不超過記憶體的一半。"""
    vram = max((g.get("vram_gb", 0) for g in hw.get("gpus") or []), default=0)
    size = m.get("size_gb") or m.get("local_gb")
    if vram >= 2:
        need = m.get("vram_min") or (size + 1 if size else None)
        return bool(need) and need <= vram + 0.05
    ram = hw.get("ram_gb") or 0
    return bool(size and ram and size * 2 <= ram)


def merged(bin_dir: Path, hw: dict | None = None) -> list[dict]:
    """合併後的清單。每筆附上：source（default／user／local）、path（使用其他位置的檔案時）、
    installed、local_gb、partial（.part 已下載的位元組）、missing（指定的檔案不見了）、fits。"""
    local = local_files(bin_dir)
    user = load_user()
    links = {m["file"]: m for m in user if m.get("path")}
    default_files = set()
    out = []

    def row(m: dict, source: str) -> dict:
        r = {**m, "source": source}
        link = links.get(m["file"]) if source == "default" else (m if m.get("path") else None)
        if link:
            size = _gb(Path(link["path"]))
            r.update(path=link["path"], installed=size is not None, local_gb=size, partial=0, missing=size is None)
        else:
            part = bin_dir / "models" / (m["file"] + ".part")
            r.update(path="", installed=m["file"] in local, local_gb=local.get(m["file"]),
                     partial=part.stat().st_size if part.is_file() else 0, missing=False)
        r["fits"] = fits(r, hw or {})
        return r

    for m in load_default():
        default_files.add(m["file"])
        out.append(row(m, "default"))
    for m in user:
        if m["file"] not in default_files:
            out.append(row(m, "user"))
    listed = {r["file"] for r in out}
    for name, size in local.items():
        if name not in listed:
            out.append(row({"file": name, "name": name.removesuffix(".gguf"), "desc": "", "size_gb": size}, "local"))
    return out


# === 自訂清單的修改 ===

def check_free(file: str, bin_dir: Path, *, allow_default: bool = False, allow_local: bool = True) -> None:
    """新的自訂項目不能和清單上已有的檔名重複（檔名是模型的識別碼）。"""
    if not allow_default and any(m["file"] == file for m in load_default()):
        raise InstallError(f"預設清單裡已經有 {file}")
    if any(m["file"] == file for m in load_user()):
        raise InstallError(f"自訂清單裡已經有 {file}")
    if not allow_local and (bin_dir / "models" / file).exists():
        raise InstallError(f"bin\\models 裡已經有同名的檔案 {file}")


def add_url(bin_dir: Path, url: str, file: str, name: str, desc: str, size: int) -> dict:
    check_free(file, bin_dir)
    entry = {"file": file, "name": name.strip() or file.removesuffix(".gguf"), "desc": desc.strip(), "url": url,
             "size_gb": round(size / 1024 ** 3, 1) if size > 0 else None}
    save_user(load_user() + [entry])
    return entry


def check_local(path: str) -> Path:
    """檢查玩家指定的模型檔，回傳絕對路徑。"""
    p = Path((path or "").strip().strip('"'))
    if not p.is_absolute():
        raise InstallError("請輸入完整路徑，例如 D:\\Models\\model.gguf")
    if not p.is_file():
        raise InstallError(f"找不到檔案：{p}")
    safe_model_name(p.name)
    if p.name.lower().startswith("mmproj"):
        raise InstallError("這是視覺投影檔（mmproj），不是語言模型")
    return p.resolve()


def in_models_dir(bin_dir: Path, p: Path) -> bool:
    return p.parent == (bin_dir / "models").resolve()


def add_link(bin_dir: Path, p: Path, name: str, desc: str) -> dict:
    """使用電腦上其他位置的檔案（不複製）。檔名和預設清單相同時，當成那個預設模型的檔案位置。
    檔案本來就在 bin\\models 時，只是把它加進自訂清單。"""
    file = p.name
    is_default = any(m["file"] == file for m in load_default())
    if in_models_dir(bin_dir, p):
        if is_default:
            raise InstallError("這個檔案就是預設清單裡的模型，已經可以直接啟用")
        check_free(file, bin_dir)
        entry = {"file": file, "name": name.strip() or file.removesuffix(".gguf"), "desc": desc.strip(),
                 "size_gb": _gb(p)}
    else:
        check_free(file, bin_dir, allow_default=is_default, allow_local=False)
        entry = {"file": file, "name": name.strip() or file.removesuffix(".gguf"), "desc": desc.strip(),
                 "path": str(p), "size_gb": _gb(p)}
    save_user(load_user() + [entry])
    return entry


def edit(file: str, values: dict, bin_dir: Path) -> None:
    """修改自訂項目。values 可以有 EDITABLE 的欄位，以及 file（還沒下載時檔名跟著新網址）、size_gb。"""
    models = load_user()
    m = next((m for m in models if m["file"] == file), None)
    if not m:
        raise InstallError(f"自訂清單裡沒有 {file}（預設清單的模型不能修改）")
    new_file = values.get("file")
    if new_file and new_file != file:
        check_free(safe_model_name(new_file), bin_dir)
        m["file"] = new_file
    if values.get("size_gb"):
        m["size_gb"] = values["size_gb"]
    for k in EDITABLE:
        if k not in values:
            continue
        v = values[k]
        if k == "name":
            v = str(v).strip()
            if not v:
                raise InstallError("名稱不能空白")
        elif k in ("desc", "family", "url"):
            v = str(v or "").strip()
        elif k == "vram_min":
            try:
                v = float(v) if str(v).strip() else None
            except ValueError:
                raise InstallError("建議顯存要填數字（GB）") from None
            if v is not None and v.is_integer():
                v = int(v)
        else:
            v = bool(v)
        if v in (None, "") and k != "name":
            m.pop(k, None)
        else:
            m[k] = v
    save_user(models)


def remove(file: str) -> dict:
    models = load_user()
    m = next((m for m in models if m["file"] == file), None)
    if not m:
        raise InstallError(f"自訂清單裡沒有 {file}（預設清單的模型不能移出清單）")
    save_user([x for x in models if x["file"] != file])
    return m


def find(file: str) -> dict | None:
    """有網址可以下載的項目（預設或自訂）。"""
    return next((m for m in load_default() + load_user() if m["file"] == file and m.get("url")), None)


# === 選擇檔案的對話框 ===

# 對話框要蓋在遊戲視窗（瀏覽器）上面：先顯示一個看不見、置頂的擁有者視窗，對話框屬於它，所以也會置頂。
# 擁有者視窗只是建立但沒有顯示時，置頂沒有作用（0.1.2 的問題：對話框跑到瀏覽器後面）。
_PICK = r"""
Add-Type -AssemblyName System.Windows.Forms
$owner = New-Object System.Windows.Forms.Form
$owner.TopMost = $true
$owner.ShowInTaskbar = $false
$owner.FormBorderStyle = 'None'
$owner.StartPosition = 'CenterScreen'
$owner.Size = New-Object System.Drawing.Size(1, 1)
$owner.Opacity = 0
$owner.Show()
$owner.Activate()
$d = New-Object System.Windows.Forms.OpenFileDialog
$d.Title = '{title}'
$d.Filter = '{filter}'
$ok = $d.ShowDialog($owner) -eq [System.Windows.Forms.DialogResult]::OK
$owner.Close()
if ($ok) {
  [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
  [Console]::Out.Write($d.FileName)
}
"""


def pick_file(title: str = "選擇模型檔（.gguf）", filter: str = "GGUF 模型 (*.gguf)|*.gguf|所有檔案 (*.*)|*.*",
              timeout: float = 900) -> str:
    """跳出 Windows 的開啟檔案對話框，回傳選擇的路徑（取消時回傳空字串）。"""
    script = _PICK.replace("{title}", title.replace("'", "''")).replace("{filter}", filter.replace("'", "''"))
    cmd = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-STA", "-ExecutionPolicy", "Bypass", "-EncodedCommand", cmd],
                             capture_output=True, timeout=timeout,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired) as e:
        raise InstallError(f"無法開啟選擇檔案的視窗：{e}") from None
    return out.stdout.decode("utf-8", errors="replace").strip()
