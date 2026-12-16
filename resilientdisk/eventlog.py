"""ResilientDisk 结构化事件日志（异步、极度克制）。

设计约束（v0.4.2）：

* **只记录状态跃迁与关键异常**，绝不逐块/逐行记录正常扫描；
* 每行统一格式 ``[HH:MM:SS.mmm] [LEVEL] [TAG] message key=value ...``，
  便于直接贴给 AI 分析；
* 通过 ``queue.Queue`` + 后台线程写盘：扫描热路径只做一次入队，
  不碰文件 IO；队列满时丢弃并计数，绝不阻塞扫描；
* 路径：打包后为 ``exe 所在目录\\logs\\``，源码运行时为 ``当前目录\\logs\\``；
  若该目录不可写或位于正在抢救的源盘上，回退到
  ``%LOCALAPPDATA%\\ResilientDisk\\logs``；
* 文件名：``resilientdisk_YYYYmmdd_HHMMSS.log``；
* 日志系统本身出错绝不能影响扫描：所有写入失败都被吞掉。

典型内容::

    [12:00:01.123] [INFO] [START] 设备信息 target="\\\\.\\G:" fs=exFAT instance_id="USBSTOR\\..."
    [12:00:01.456] [INFO] [SCAN] 开始扫描 image="" block_size=524288 timeout_s=3
    [12:05:00.100] [WARN] [BAD_BLOCK] 连续坏块 lba_start=2048 lba_end=2176 bytes=65536
    [12:06:00.000] [ERROR] [LOST] 触发掉盘熔断 winerror=21 consecutive_failures=3 lba=12345
    [12:06:00.500] [INFO] [RESET_START] 执行复位命令 cmd="pnputil /restart-device ..."
    [12:06:01.000] [INFO] [RESET_POLLING] 第 2 次探测：设备未就绪 attempt=2 ok=false
    [12:06:02.500] [INFO] [RESET_SUCCESS] 设备已就绪 method=pnputil attempts=5
"""

from __future__ import annotations

import atexit
import datetime as _dt
import os
import queue
import sys
import threading
import time
from pathlib import Path

__all__ = [
    "EventLog",
    "start",
    "shutdown",
    "flush",
    "is_active",
    "get",
    "info",
    "warn",
    "error",
    "exception",
    "default_log_dir",
    "fallback_log_dir",
    "winerror_name",
]

# 单行里单个字段值的最大长度，避免 pnputil 输出/异常堆栈撑爆日志行。
_FIELD_MAX = 400
_QUEUE_MAX = 4096

# 常见 Win32 错误码 → 符号名（只收录掉盘/复位链路会用到的）。
_WINERROR_NAMES = {
    1: "ERROR_INVALID_FUNCTION",
    2: "ERROR_FILE_NOT_FOUND",
    5: "ERROR_ACCESS_DENIED",
    6: "ERROR_INVALID_HANDLE",
    21: "ERROR_NOT_READY",
    23: "ERROR_CRC",
    31: "ERROR_GEN_FAILURE",
    32: "ERROR_SHARING_VIOLATION",
    50: "ERROR_NOT_SUPPORTED",
    53: "ERROR_BAD_NETPATH",
    55: "ERROR_DEV_NOT_EXIST",
    87: "ERROR_INVALID_PARAMETER",
    1110: "ERROR_MEDIA_CHANGED",
    1167: "ERROR_DEVICE_NOT_CONNECTED",
    1112: "ERROR_NO_MEDIA_IN_DRIVE",
    1117: "ERROR_IO_DEVICE",
    1617: "ERROR_DEVICE_HARDWARE_ERROR",
    995: "ERROR_OPERATION_ABORTED",
    997: "ERROR_IO_PENDING",
}


def winerror_name(code) -> str:
    """把 Win32 错误码转成符号名，未知返回空字符串。"""
    try:
        return _WINERROR_NAMES.get(int(code), "")
    except (TypeError, ValueError):
        return ""


def default_log_dir() -> Path:
    """默认日志目录：exe 所在目录 / 源码运行的当前目录下的 ``logs``。"""
    override = os.environ.get("RESILIENTDISK_LOG_DIR")
    if override:
        return Path(override).expanduser()
    if getattr(sys, "frozen", False):
        base = Path(sys.executable).resolve().parent
    else:
        base = Path.cwd()
    return base / "logs"


def fallback_log_dir() -> Path:
    """默认目录不可写或落在源盘上时的回退目录。"""
    override = os.environ.get("RESILIENTDISK_LOG_DIR")
    if override:
        return Path(override).expanduser()
    base = os.environ.get("LOCALAPPDATA") or str(Path.home())
    return Path(base) / "ResilientDisk" / "logs"


def _drive_of(path: Path) -> str:
    try:
        return os.path.splitdrive(str(Path(path).resolve()))[0].rstrip("\\/").upper()
    except OSError:
        return ""


def _quote(text: str) -> str:
    if text == "" or any(ch in text for ch in ' \t\r\n"='):
        escaped = (
            text.replace("\\", "\\\\")
            .replace('"', '\\"')
            .replace("\r", "\\r")
            .replace("\n", "\\n")
            .replace("\t", "\\t")
        )
        return '"' + escaped + '"'
    return text


def _value_text(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        text = f"{value:g}"
        return text
    if isinstance(value, int):
        return str(value)
    try:
        text = str(value)
    except Exception:  # pragma: no cover - 极端对象
        return "<unprintable>"
    if len(text) > _FIELD_MAX:
        text = text[:_FIELD_MAX] + f"…(+{len(text) - _FIELD_MAX})"
    return _quote(text)


def _exception_frames(exc: BaseException, limit: int = 6) -> str:
    frames = []
    tb = exc.__traceback__
    while tb is not None and len(frames) < limit:
        frames.append(f"{os.path.basename(tb.tb_frame.f_code.co_filename)}:{tb.tb_lineno}")
        tb = tb.tb_next
    return " > ".join(frames)


class EventLog:
    """单个日志文件的异步写入器。线程安全，所有异常都被吞掉。"""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._queue: queue.Queue = queue.Queue(maxsize=_QUEUE_MAX)
        self._lock = threading.Lock()
        self._closed = False
        self._dropped = 0
        self.written = 0
        self._fh = open(self.path, "a", encoding="utf-8", newline="\n")
        self._thread = threading.Thread(
            target=self._run, name="resilientdisk-eventlog", daemon=True
        )
        self._thread.start()

    # ---- 写入 -----------------------------------------------------
    def _run(self) -> None:
        while True:
            item = self._queue.get()
            if item is None:
                break
            if isinstance(item, tuple):  # flush 屏障
                self._flush_quietly()
                item[1].set()
                continue
            try:
                self._fh.write(item)
                self._fh.flush()
                self.written += 1
            except (OSError, ValueError):
                pass
        self._flush_quietly()

    def _flush_quietly(self) -> None:
        try:
            self._fh.flush()
        except (OSError, ValueError):
            pass

    def _emit(self, level: str, tag: str, message: str = "", fields: dict | None = None) -> None:
        if self._closed:
            return
        stamp = _dt.datetime.now().strftime("%H:%M:%S.%f")[:-3]
        parts = [f"[{stamp}] [{level}] [{str(tag).strip() or 'INFO'}]"]
        if message:
            parts.append(str(message))
        for key, value in (fields or {}).items():
            if value is None:
                continue
            parts.append(f"{key}={_value_text(value)}")
        line = " ".join(parts) + "\n"
        try:
            self._queue.put_nowait(line)
        except queue.Full:
            with self._lock:
                self._dropped += 1
        except Exception:  # pragma: no cover - 队列异常同样不能影响扫描
            pass

    def info(self, tag: str, message: str = "", **fields) -> None:
        self._emit("INFO", tag, message, fields)

    def warn(self, tag: str, message: str = "", **fields) -> None:
        self._emit("WARN", tag, message, fields)

    def error(self, tag: str, message: str = "", **fields) -> None:
        self._emit("ERROR", tag, message, fields)

    def exception(self, tag: str, exc: BaseException, message: str = "", **fields) -> None:
        """记录异常：包含异常类型、消息、WinError 与调用栈位置。"""
        info = dict(fields)
        info.setdefault("type", type(exc).__name__)
        info.setdefault("msg", str(exc))
        winerror = getattr(exc, "winerror", None) or getattr(exc, "errno", None)
        if winerror:
            info.setdefault("winerror", int(winerror))
            name = winerror_name(winerror)
            if name:
                info.setdefault("winerror_name", name)
        frames = _exception_frames(exc)
        if frames:
            info.setdefault("frames", frames)
        self.error(tag, message, **info)

    # ---- 生命周期 -------------------------------------------------
    def flush(self, timeout: float = 2.0) -> bool:
        """等待队列中已有日志落盘（强制退出前用）。"""
        if self._closed:
            return True
        event = threading.Event()
        try:
            self._queue.put_nowait(("__flush__", event))
        except queue.Full:
            return False
        except Exception:  # pragma: no cover
            return False
        return bool(event.wait(max(0.0, float(timeout))))

    def close(self, timeout: float = 3.0) -> None:
        if self._closed:
            return
        self._closed = True
        with self._lock:
            dropped = self._dropped
        if dropped:
            stamp = _dt.datetime.now().strftime("%H:%M:%S.%f")[:-3]
            try:
                self._queue.put_nowait(
                    f"[{stamp}] [WARN] [LOG] 日志队列溢出，已丢弃 {dropped} 行\n"
                )
            except queue.Full:
                pass
        try:
            self._queue.put(None, timeout=max(0.1, float(timeout)))
        except queue.Full:
            pass
        try:
            self._thread.join(max(0.1, float(timeout)))
        except Exception:
            pass
        try:
            self._fh.close()
        except (OSError, ValueError):
            pass


_logger: EventLog | None = None
_start_lock = threading.Lock()
_atexit_registered = False


def get() -> EventLog | None:
    return _logger


def is_active() -> bool:
    return _logger is not None


def start(path: str | Path | None = None, avoid_drive: str | None = None) -> EventLog | None:
    """启动日志；已启动则直接复用。返回 EventLog 或 None（不可写时禁用）。"""
    global _logger, _atexit_registered
    with _start_lock:
        if _logger is not None:
            return _logger
        candidates: list[Path] = []
        if path is not None:
            candidates.append(Path(path))
        else:
            candidates.append(default_log_dir())
            candidates.append(fallback_log_dir())
        for candidate in candidates:
            if path is None and avoid_drive and _drive_of(candidate) == str(avoid_drive).upper():
                # 绝不把日志写到正在抢救的源盘（也不在源盘上创建目录）。
                continue
            try:
                logger = _create(candidate)
            except OSError:
                continue
            _logger = logger
            if not _atexit_registered:
                atexit.register(shutdown)
                _atexit_registered = True
            logger.info(
                "INIT",
                "ResilientDisk 启动",
                version=_version(),
                python=sys.version.split()[0],
                frozen=bool(getattr(sys, "frozen", False)),
                pid=os.getpid(),
                cwd=os.getcwd(),
                argv=" ".join(sys.argv[1:]) if sys.argv[1:] else "wizard",
            )
            return logger
        return None


def _version() -> str:
    try:
        from . import __version__

        return __version__
    except Exception:  # pragma: no cover
        return "?"


def _create(directory: Path) -> EventLog:
    directory.mkdir(parents=True, exist_ok=True)
    stamp = _dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    base = directory / f"resilientdisk_{stamp}.log"
    candidate = base
    suffix = 2
    while candidate.exists():
        candidate = base.with_name(f"{base.stem}_{suffix}{base.suffix}")
        suffix += 1
    return EventLog(candidate)


def shutdown(timeout: float = 3.0) -> None:
    global _logger
    with _start_lock:
        logger = _logger
        _logger = None
    if logger is not None:
        try:
            logger.close(timeout=timeout)
        except Exception:  # pragma: no cover
            pass


def flush(timeout: float = 2.0) -> bool:
    logger = _logger
    if logger is None:
        return True
    try:
        return logger.flush(timeout=timeout)
    except Exception:  # pragma: no cover
        return False


def info(tag: str, message: str = "", **fields) -> None:
    logger = _logger
    if logger is not None:
        logger.info(tag, message, **fields)


def warn(tag: str, message: str = "", **fields) -> None:
    logger = _logger
    if logger is not None:
        logger.warn(tag, message, **fields)


def error(tag: str, message: str = "", **fields) -> None:
    logger = _logger
    if logger is not None:
        logger.error(tag, message, **fields)


def exception(tag: str, exc: BaseException, message: str = "", **fields) -> None:
    logger = _logger
    if logger is not None:
        logger.exception(tag, exc, message, **fields)
