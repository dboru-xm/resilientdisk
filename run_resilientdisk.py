"""PyInstaller 打包入口：onedir `resilientdisk.exe` 的起始脚本。

源码运行仍然使用 `python -m resilientdisk`；本文件只负责在打包环境中
把 `resilientdisk.cli.main` 暴露为可执行入口。
"""

from __future__ import annotations

import sys

from resilientdisk.cli import main

if __name__ == "__main__":
    sys.exit(main())
