"""llama-server 行程管理。伺服器的輸出一律寫入 _logs/llama-server.log。"""
import atexit
import os
import subprocess
import time
import urllib.request
from pathlib import Path
from typing import Callable


class ServerError(Exception):
    pass


def _bind_to_parent_lifetime(proc: subprocess.Popen):
    """Windows：把子行程放進「關閉即終止」的 Job Object。主程式不論正常結束、當機或被強制關閉，
    作業系統都會一併終止 llama-server，不會留下佔著顯存的孤兒行程。回傳的 job handle 須保持存活。"""
    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes

    class IO_COUNTERS(ctypes.Structure):
        _fields_ = [(n, ctypes.c_ulonglong) for n in (
            "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
            "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

    class BASIC_LIMIT(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD)]

    class EXTENDED_LIMIT(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", BASIC_LIMIT), ("IoInfo", IO_COUNTERS),
                    ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateJobObjectW.restype = wintypes.HANDLE
    k32.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
    k32.SetInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
    k32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    job = k32.CreateJobObjectW(None, None)
    if not job:
        return None
    info = EXTENDED_LIMIT()
    info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    ok = k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info))  # 9 = ExtendedLimitInformation
    ok = ok and k32.AssignProcessToJobObject(job, int(proc._handle))
    return job if ok else None


class LlamaServer:
    def __init__(self, bin_dir: Path, cfg: dict, log_dir: Path):
        self.bin_dir = bin_dir
        self.cfg = cfg
        self.port = int(cfg.get("port", 8080))
        self.log_path = log_dir / "llama-server.log"
        self.proc: subprocess.Popen | None = None
        self.reused_external = False
        atexit.register(self.stop)

    @property
    def exe(self) -> Path:
        return self.bin_dir / "llama" / "llama-server.exe"

    @property
    def model_path(self) -> Path:
        import eng_models as models   # 自訂清單可以指定 bin\models 以外的檔案
        return models.resolve(self.bin_dir, self.cfg["model"])

    def healthy(self, timeout: float = 0.5) -> bool:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/health", timeout=timeout) as r:
                return r.status == 200
        except Exception:
            return False

    def build_cmd(self) -> list[str]:
        c = self.cfg
        cmd = [
            str(self.exe), "-m", str(self.model_path),
            "--host", "127.0.0.1", "--port", str(self.port),
            "-c", str(c.get("ctx_size", 16384)), "-ngl", str(c.get("gpu_layers", 99)),
            "-b", str(c.get("batch_size", 2048)), "-ub", str(c.get("ubatch_size", 512)),
            "--parallel", "1",
        ]
        if c.get("flash_attn", True):
            cmd += ["-fa", "on"]
        kv = c.get("kv_cache_quant", "none")
        if kv in ("q8_0", "q4_0"):
            cmd += ["-ctk", kv, "-ctv", kv]
        if c.get("disable_thinking", True):
            cmd += ["--reasoning-budget", "0"]
        return cmd

    def start(self, on_status: Callable[[str], None] = print, timeout_s: float | None = None) -> None:
        if timeout_s is None:
            timeout_s = float(self.cfg.get("load_timeout", 300))
        if self.healthy():
            self.reused_external = True
            on_status(f"偵測到 Port {self.port} 已有推論伺服器在運行，直接沿用。")
            return
        if not self.exe.exists():
            raise ServerError(f"找不到 llama-server：{self.exe}\n請執行 start.bat，在「環境設定」的「推論引擎」安裝 llama.cpp。")
        if not self.cfg.get("model"):
            raise ServerError("尚未選擇模型：請執行 start.bat，在「環境設定」的「模型」下載或選擇一個模型。")
        if not self.model_path.is_file():
            raise ServerError(f"找不到模型檔：{self.model_path.name}")

        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        log = open(self.log_path, "w", encoding="utf-8", errors="replace")
        on_status(f"正在載入模型 {self.model_path.name} ...")
        self.proc = subprocess.Popen(
            self.build_cmd(), stdout=log, stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        log.close()  # 子行程持有自己的檔案代碼
        self._job = _bind_to_parent_lifetime(self.proc)

        t0 = time.monotonic()
        while time.monotonic() - t0 < timeout_s:
            if self.proc.poll() is not None:
                tail = self.log_path.read_text(encoding="utf-8", errors="replace")[-800:]
                self.proc = None
                raise ServerError(f"llama-server 啟動失敗（可能是顯存不足或參數不相容）。記錄檔末段：\n{tail}")
            if self.healthy():
                on_status(f"模型載入完成（{time.monotonic() - t0:.1f} 秒）。")
                return
            time.sleep(0.5)
        self.stop()
        raise ServerError(f"等待模型載入逾時（{timeout_s:.0f} 秒），詳見 {self.log_path}")

    def stop(self) -> None:
        proc, self.proc = self.proc, None
        if proc and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
