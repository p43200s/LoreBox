"""硬體偵測（只讀取，不改任何系統設定）：顯示卡與顯存、驅動版本、記憶體、CPU。
用來預選推論引擎版本與參數的硬體檔次。偵測不到或失敗時回傳空值，由玩家自己選。

來源：
- NVIDIA：nvidia-smi（驅動附帶）的名稱、顯存、驅動版本
- 其他顯示卡：登錄的顯示卡類別（HardwareInformation.qwMemorySize 是正確的 64 位元顯存大小）
- 記憶體：GlobalMemoryStatusEx；CPU：登錄的 ProcessorNameString 與 os.cpu_count()
LOREBOX_HW 環境變數（JSON）可以取代偵測結果，只給自動化測試用。
"""
from __future__ import annotations

import ctypes
import json
import os
import re
import shutil
import subprocess

# CUDA 13 需要 580 版以上的驅動，而且只支援 Turing（GTX 16／RTX 20）以後的顯示卡
CUDA13_MIN_DRIVER = 580
CUDA12_MIN_DRIVER = 528
OLD_NVIDIA = re.compile(r"GTX\s*(9\d\d|10\d\d)|TITAN X|Quadro [PM]\d|Tesla [PKM]\d", re.I)


def _nvidia() -> list[dict]:
    exe = shutil.which("nvidia-smi") or os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "nvidia-smi.exe")
    if not os.path.isfile(exe):
        return []
    try:
        out = subprocess.run([exe, "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=10, errors="replace",
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    except (OSError, subprocess.TimeoutExpired):
        return []
    gpus = []
    for line in out.strip().splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) == 3:
            try:
                gpus.append({"name": parts[0], "vram_gb": round(int(parts[1]) / 1024, 1), "vendor": "nvidia",
                             "driver": parts[2]})
            except ValueError:
                pass
    return gpus


def _registry_gpus() -> list[dict]:
    if os.name != "nt":
        return []
    import winreg
    key = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
    gpus = []
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as root:
            for i in range(64):
                try:
                    sub = winreg.EnumKey(root, i)
                except OSError:
                    break
                if not sub.isdigit():
                    continue
                try:
                    with winreg.OpenKey(root, sub) as k:
                        name = str(winreg.QueryValueEx(k, "DriverDesc")[0])
                        try:
                            mem = int(winreg.QueryValueEx(k, "HardwareInformation.qwMemorySize")[0])
                        except OSError:
                            mem = 0
                except OSError:
                    continue
                if "basic" in name.lower() or "remote" in name.lower():
                    continue
                low = name.lower()
                vendor = "nvidia" if "nvidia" in low else "amd" if ("amd" in low or "radeon" in low) else \
                    "intel" if "intel" in low else "other"
                gpus.append({"name": name, "vram_gb": round(mem / 1024 ** 3, 1), "vendor": vendor})
    except OSError:
        pass
    return gpus


def _ram_gb() -> float:
    if os.name != "nt":
        return 0.0

    class MEMORYSTATUSEX(ctypes.Structure):
        _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
    st = MEMORYSTATUSEX()
    st.dwLength = ctypes.sizeof(st)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
        return 0.0
    return round(st.ullTotalPhys / 1024 ** 3, 1)


def _cpu_name() -> str:
    if os.name == "nt":
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as k:
                return str(winreg.QueryValueEx(k, "ProcessorNameString")[0]).strip()
        except OSError:
            pass
    return os.environ.get("PROCESSOR_IDENTIFIER", "")


def tier_for(vram_gb: float) -> str:
    """顯存（GB）對應的參數檔次 id（見 sys_config.PRESETS）。"""
    for limit, tier in ((30, "32g"), (22, "24g"), (15, "16g"), (11, "12g"), (7, "8g"), (3.5, "4g")):
        if vram_gb >= limit:
            return tier
    return "cpu"


def recommend(hw: dict) -> dict:
    """依偵測結果建議推論引擎版本與參數檔次，附上理由。"""
    gpus = hw.get("gpus") or []
    best = max(gpus, key=lambda g: g.get("vram_gb", 0), default=None)
    if not best or best.get("vram_gb", 0) < 2:
        return {"backend": "cpu", "tier": "cpu", "gpu": None,
                "reason": "沒有偵測到可用的獨立顯示卡，建議只用 CPU（速度較慢，請選小模型）。"}
    name, vram = best["name"], best.get("vram_gb", 0)
    tier = tier_for(vram)
    if best["vendor"] == "nvidia":
        try:
            drv = float(str(best.get("driver", "0")).split(".")[0])
        except ValueError:
            drv = 0
        if OLD_NVIDIA.search(name):
            backend, why = "cuda12", "這張 NVIDIA 顯示卡較舊，CUDA 13 已不支援，建議 CUDA 12。"
        elif drv >= CUDA13_MIN_DRIVER:
            backend, why = "cuda13", f"NVIDIA 驅動 {best.get('driver')}，可以用最新的 CUDA 13。"
        elif drv >= CUDA12_MIN_DRIVER:
            backend, why = "cuda12", f"NVIDIA 驅動 {best.get('driver')} 低於 {CUDA13_MIN_DRIVER}，建議 CUDA 12（或更新驅動後用 CUDA 13）。"
        elif drv:
            backend, why = "vulkan", f"NVIDIA 驅動 {best.get('driver')} 太舊，CUDA 版無法使用，建議先更新驅動；暫時可用 Vulkan。"
        else:
            backend, why = "cuda12", "偵測到 NVIDIA 顯示卡但讀不到驅動版本，CUDA 12 相容性最好。"
    else:
        backend, why = "vulkan", "AMD／Intel 顯示卡請用 Vulkan 版。"
    return {"backend": backend, "tier": tier, "gpu": name, "reason": f"{name}（顯存 {vram:g} GB）。{why}"}


_cache: dict | None = None


KV_FACTOR = {"none": 1.0, "q8_0": 0.53, "q4_0": 0.28}


def estimate_vram(model_gb: float, ctx: int, kv_quant: str) -> float:
    """粗估載入模型需要的顯存（GB）：模型檔＋KV 快取（依 context 長度與量化）＋計算緩衝。
    係數以 Gemma 4 E2B 在 4 GB 顯示卡（context 8192、q8_0）可以順跑為準。"""
    per_1k = 0.02 + 0.008 * model_gb   # 每 1024 tokens 的 KV 快取（f16；小模型多半有 GQA，粗估）
    return round(model_gb + ctx / 1024 * per_1k * KV_FACTOR.get(kv_quant, 1.0) + 0.3, 1)


def vram_warning(model_gb: float, vram_min: float | None, ctx: int, kv_quant: str, gpu_layers: int,
                 hw: dict | None = None) -> str:
    """載入模型前的顯存警告（沒有問題或偵測不到顯示卡時是空字串）。"""
    if gpu_layers <= 0 or model_gb <= 0:
        return ""
    gpus = (hw if hw is not None else detect()).get("gpus") or []
    best = max(gpus, key=lambda g: g.get("vram_gb", 0), default=None)
    if not best or not best.get("vram_gb"):
        return ""
    vram = best["vram_gb"]
    need = estimate_vram(model_gb, ctx, kv_quant)
    if vram_min and vram < vram_min:
        return f"這個模型建議顯存 {vram_min:g} GB 以上，偵測到的顯示卡只有 {vram:g} GB：可能載入失敗或很慢，建議換小一點的模型"
    if need > vram * 0.97:
        return (f"估計需要約 {need:g} GB 顯存（模型＋{ctx} tokens 的 context），偵測到 {vram:g} GB：可能載入失敗或很慢，"
                "可以調低 Context 長度、開啟 KV 快取量化，或調低 GPU 層數")
    return ""


def detect(refresh: bool = False) -> dict:
    """偵測硬體（結果會快取）：{gpus: [{name, vram_gb, vendor, driver?}], ram_gb, cpu, threads, recommend}。"""
    global _cache
    if _cache is not None and not refresh:
        return _cache
    fake = os.environ.get("LOREBOX_HW")
    if fake:
        hw = json.loads(fake)
    else:
        gpus = _nvidia()
        names = {g["name"] for g in gpus}
        gpus += [g for g in _registry_gpus() if g["name"] not in names and g["vendor"] != "nvidia"]
        hw = {"gpus": gpus, "ram_gb": _ram_gb(), "cpu": _cpu_name(), "threads": os.cpu_count() or 0}
    hw["recommend"] = recommend(hw)
    _cache = hw
    return hw


if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(detect(), ensure_ascii=False, indent=1))
