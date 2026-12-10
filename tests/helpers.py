"""测试辅助：工作区内的临时目录 + 合成镜像/故障读取器（实现在 resilientdisk.synth）。"""

from __future__ import annotations

import os
from pathlib import Path

from resilientdisk.synth import (  # noqa: F401  （供测试直接导入）
    FaultyReader,
    build_fat32_image,
    build_ntfs_image,
    encode_runlist,
    mft_record,
)

# 测试临时目录固定在工作区内，避免沙箱/权限问题。
TMP_ROOT = Path(os.environ.get("RESILIENTDISK_TEST_TMP") or Path(__file__).resolve().parent / ".tmp")
TMP_ROOT.mkdir(parents=True, exist_ok=True)

# 测试产生的结构化日志也放进临时目录，避免污染项目根目录的 logs/。
os.environ.setdefault("RESILIENTDISK_LOG_DIR", str(TMP_ROOT / "logs"))


def work_dir(name: str) -> Path:
    """确定性的测试目录（不要用 TemporaryDirectory：其 chmod 在沙箱下会破坏 ACL）。"""
    path = TMP_ROOT / name
    path.mkdir(parents=True, exist_ok=True)
    return path
