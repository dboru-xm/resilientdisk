"""V1.4.0：可携带数据根目录（``PathResolver``）与统一数据布局。

所有持久数据默认位于同一个根目录下::

    <data_root>/
      resilientdisk.db
      scans/<scan_id>/plan.jsonl
      ResilientDisk_Reports/
      ResilientDisk_Images/
      logs/

根目录优先级：CLI ``--data-dir`` > 环境变量 ``RESILIENTDISK_DATA`` > 默认：

* 冻结版（PyInstaller）：``Path(sys.executable).resolve().parent``；
* 源码运行：当前工作目录 CWD（**绝不**用 ``sys.executable``，那是 python.exe）。

兼容保留：

* ``--db PATH`` 只覆盖数据库文件；其父目录沿用原语义作为 ``data_dir`` / ``scans`` 目录；
* ``--output-dir`` / ``--out`` 只覆盖单次报告目录；
* ``RESILIENTDISK_LOG_DIR`` 只覆盖日志目录。

本模块只做路径计算与可写性探测：不打开数据库、不启动日志、不触碰设备。
只读根目录由 :meth:`PathResolver.ensure_writable` 尽早报错（CLI 退出码 2），
**不会**静默回退到 ``%LOCALAPPDATA%``。
"""

from __future__ import annotations

import os
import sys
import datetime
import uuid
from dataclasses import dataclass
from pathlib import Path

DB_FILENAME = "resilientdisk.db"
SCANS_DIRNAME = "scans"
REPORTS_DIRNAME = "ResilientDisk_Reports"
IMAGES_DIRNAME = "ResilientDisk_Images"
LOGS_DIRNAME = "logs"
PLAN_FILENAME = "plan.jsonl"

ENV_DATA = "RESILIENTDISK_DATA"
ENV_LOG_DIR = "RESILIENTDISK_LOG_DIR"

DATA_DIR_HINT = "请用 --data-dir 指定可写目录"


class DataRootError(RuntimeError):
    """数据根目录无法创建或不可写。CLI 应捕获并以退出码 2 结束。"""


def is_frozen() -> bool:
    """当前是否为冻结 exe（PyInstaller 会设置 ``sys.frozen``）。"""
    return bool(getattr(sys, "frozen", False))


def default_data_root() -> Path:
    """默认数据根目录：冻结 exe 同目录；源码运行用当前工作目录。"""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path.cwd()


def legacy_appdata_dir(env=None) -> Path:
    """V1.3.x 及更早版本的旧数据目录（只用于提示，绝不自动读写/迁移）。"""
    env_map = os.environ if env is None else env
    base = env_map.get("LOCALAPPDATA") or str(Path.home())
    return Path(base) / "ResilientDisk"


def _absolute(path: str | os.PathLike) -> Path:
    """转成绝对路径但不要求存在（相对路径按当前工作目录解析）。"""
    return Path(os.path.abspath(os.fspath(Path(path).expanduser())))


def _probe_writable_directory(directory: Path) -> None:
    """真实写入探测：在目录里创建并立即删除一个临时文件。

    只读 ACL / 只读介质 / 不存在的目录都会抛 OSError。``os.access`` 先行判断
    可以覆盖 Windows 上目录只读属性等模拟只读场景。
    """
    if not directory.is_dir():
        raise NotADirectoryError(str(directory))
    if not os.access(directory, os.W_OK):
        raise PermissionError(13, "Permission denied", str(directory))
    # 注意：不要在只读系统目录（如 C:\\Program Files）里用 tempfile.mkstemp——
    # Windows 上它在受保护目录里可能长时间阻塞；直接用唯一文件名 open('xb') 可立即
    # 得到 PermissionError。首次写入成功后立即删除。
    probe = directory / f".resilientdisk_write_test_{os.getpid()}_{uuid.uuid4().hex}"
    try:
        with open(probe, "xb") as handle:
            handle.write(b"ok")
    finally:
        try:
            probe.unlink()
        except OSError:
            pass


@dataclass(frozen=True)
class PathResolver:
    """一次解析得到的全部默认路径；所有模块共用同一份布局。"""

    root: Path
    db_path: Path
    data_dir: Path
    scans_dir: Path
    reports_dir: Path
    images_dir: Path
    logs_dir: Path
    root_source: str = "default"
    db_overridden: bool = False
    log_overridden: bool = False
    output_dir: Path | None = None

    # ---- 构造 ---------------------------------------------------------
    @classmethod
    def resolve(
        cls,
        args=None,
        *,
        data_dir: str | os.PathLike | None = None,
        db: str | os.PathLike | None = None,
        output_dir: str | os.PathLike | None = None,
        env=None,
        frozen: bool | None = None,
        executable: str | os.PathLike | None = None,
        cwd: str | os.PathLike | None = None,
    ) -> "PathResolver":
        """按优先级解析根目录与各子路径。

        ``args`` 可以是 argparse Namespace（读取 ``data_dir`` / ``db`` / ``output_dir``）；
        传入关键字参数便于单测。``env`` 默认 ``os.environ``；``frozen`` / ``executable`` /
        ``cwd`` 仅用于测试或明确指定默认根目录，不改变 CLI 规则。
        """
        env_map = os.environ if env is None else env
        if data_dir is None and args is not None:
            data_dir = getattr(args, "data_dir", None)
        if db is None and args is not None:
            db = getattr(args, "db", None)
        if output_dir is None and args is not None:
            output_dir = getattr(args, "output_dir", None)

        if data_dir not in (None, ""):
            root = _absolute(str(data_dir))
            root_source = "cli"
        elif env_map.get(ENV_DATA):
            root = _absolute(str(env_map[ENV_DATA]))
            root_source = "env"
        else:
            root_source = "default"
            if frozen is not None or executable is not None or cwd is not None:
                is_frozen_now = is_frozen() if frozen is None else bool(frozen)
                if is_frozen_now:
                    exe = executable if executable is not None else sys.executable
                    root = Path(exe).expanduser().resolve().parent
                else:
                    root = _absolute(cwd if cwd is not None else Path.cwd())
            else:
                root = _absolute(default_data_root())

        db_overridden = db not in (None, "")
        if db_overridden:
            db_path = _absolute(str(db))
        else:
            db_path = root / DB_FILENAME
        data_dir_path = db_path.parent
        scans_dir = data_dir_path / SCANS_DIRNAME

        log_override = env_map.get(ENV_LOG_DIR)
        log_overridden = bool(log_override)
        logs_dir = _absolute(str(log_override)) if log_overridden else root / LOGS_DIRNAME

        output_path = (
            _absolute(str(output_dir)) if output_dir not in (None, "") else None
        )
        return cls(
            root=root,
            db_path=db_path,
            data_dir=data_dir_path,
            scans_dir=scans_dir,
            reports_dir=root / REPORTS_DIRNAME,
            images_dir=root / IMAGES_DIRNAME,
            logs_dir=logs_dir,
            root_source=root_source,
            db_overridden=db_overridden,
            log_overridden=log_overridden,
            output_dir=output_path,
        )

    @classmethod
    def from_environment(cls) -> "PathResolver":
        """没有 CLI 参数时（GUI 逻辑层、Store()/eventlog 默认值）的解析入口。"""
        return cls.resolve()

    # ---- 兼容辅助 -----------------------------------------------------
    def plan_path(self, scan_id: int) -> Path:
        """``<data_dir>/scans/<scan_id>/plan.jsonl``（Store 使用同一布局）。"""
        return self.scans_dir / str(int(scan_id)) / PLAN_FILENAME

    def default_image_path(self, timestamp: str) -> Path:
        """GUI/向导默认镜像路径：``<data_root>/ResilientDisk_Images/rescue_<时间戳>.img``。"""
        return self.images_dir / f"rescue_{timestamp}.img"

    def new_report_dir(
        self,
        scan_id: int | None = None,
        prefix: str = "scan",
        timestamp: str = "",
    ) -> Path:
        """在根目录的 ``ResilientDisk_Reports`` 下生成不冲突的报告目录（不创建）。"""
        stamp = timestamp or datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        if scan_id is None:
            base = self.reports_dir / f"{prefix}_{stamp}"
        else:
            base = self.reports_dir / f"{prefix}_{scan_id}"
        candidate = base
        suffix = 2
        while candidate.exists():
            candidate = base.with_name(f"{base.name}_{suffix}")
            suffix += 1
        return candidate

    def legacy_db_path(self, env=None) -> Path:
        return legacy_appdata_dir(env) / DB_FILENAME

    def legacy_db_hint_text(self, env=None) -> str:
        """新 DB 不存在而旧 AppData DB 存在时的明确提示；否则返回空串。

        只检测存在性，绝不打开、复制、合并或迁移旧数据库。
        """
        if self.db_overridden:
            return ""
        legacy = self.legacy_db_path(env)
        try:
            if self.db_path.exists() or not legacy.exists():
                return ""
            if legacy.resolve() == self.db_path.resolve():
                return ""
        except OSError:
            return ""
        return (
            f"提示: 当前数据根目录 {self.root} 中还没有 {DB_FILENAME}，"
            f"但旧位置 {legacy} 存在旧数据库。\n"
            f"      V1.4.0 起默认数据根目录不再使用 %LOCALAPPDATA%，"
            f"旧数据库不会自动迁移或合并。\n"
            f"      如需继续使用旧记录，请用 --data-dir \"{legacy.parent}\" "
            f"或 --db \"{legacy}\" 显式指定（也可手动复制到新根目录）。"
        )

    # ---- 可写性 -------------------------------------------------------
    def ensure_writable(self) -> "PathResolver":
        """尽早确认根目录及关键子目录可写；失败抛 :class:`DataRootError`。

        会按需创建根目录与默认布局子目录。日志目录被
        ``RESILIENTDISK_LOG_DIR`` 单独覆盖时只探测覆盖目录。
        """
        directories = [
            self.root,
            self.data_dir,
            self.scans_dir,
            self.logs_dir,
            self.reports_dir,
            self.images_dir,
        ]
        seen: set[str] = set()
        for directory in directories:
            key = os.path.normcase(os.path.abspath(str(directory)))
            if key in seen:
                continue
            seen.add(key)
            try:
                directory.mkdir(parents=True, exist_ok=True)
                _probe_writable_directory(directory)
            except OSError as exc:
                raise DataRootError(
                    f"数据根目录不可写: {self.root}（{directory}: {exc}）。"
                    f"{DATA_DIR_HINT}（例如 --data-dir D:\\ResilientDiskData）。"
                ) from exc
        return self

    def describe(self) -> str:
        return (
            f"数据根目录: {self.root}\n"
            f"  数据库: {self.db_path}\n"
            f"  计划: {self.scans_dir}\n"
            f"  报告: {self.reports_dir}\n"
            f"  镜像: {self.images_dir}\n"
            f"  日志: {self.logs_dir}"
        )


__all__ = [
    "DB_FILENAME",
    "SCANS_DIRNAME",
    "REPORTS_DIRNAME",
    "IMAGES_DIRNAME",
    "LOGS_DIRNAME",
    "PLAN_FILENAME",
    "ENV_DATA",
    "ENV_LOG_DIR",
    "DATA_DIR_HINT",
    "DataRootError",
    "PathResolver",
    "default_data_root",
    "is_frozen",
    "legacy_appdata_dir",
]
