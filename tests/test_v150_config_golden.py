"""V1.5.0 配置合并 golden：冻结 --config 场景的最终 effective config 与非法配置错误。

覆盖（一个场景 = 一条独立 unittest，共 scenario_count 条）：

* ``--config`` + 官方 5 档预设（各一个，含 options / overrides）；
* ``--config`` + ``custom_presets`` + ``extends``（官方→custom、custom 链、无 extends 基线）；
* ``--config`` + CLI 显式覆盖（block-size / timeout / retries（含显式 0）/ --make-image / --no-image）；
* ``--config`` + ``--preset``（CLI 覆盖配置里的 preset；含配置 preset=quick-check、CLI --preset gentle-rescue）；
* 非法配置：重复 key、未知顶层字段、未知参数、类型错误、范围错误、custom 冒用官方名、extends 循环、
  护栏提示（仅 CLI / 硬编码不变量）、命令不兼容。

有效场景冻结 ``config_merge.resolve_effective_config(prepared).to_dict()``（33 个 ScanConfig 字段 +
command + image/final flags）以及 ``_selected_preset``。后续版本配置层改动必须让这些字段逐字段一致；
除确认有意的行为变更外，不得用本文件的重写来掩盖差异。

非法场景冻结 CLI 退出码 2、ConfigError 字段路径、错误文案，并断言未创建 data-dir。

重新生成（仅在确认有意行为变更后）:

    python -c "import sys; sys.path.insert(0, 'tests'); import test_v150_config_golden as m; m.write_golden()"
"""

from __future__ import annotations

import contextlib
import io
import json
import shutil
import unittest
from pathlib import Path

from resilientdisk import cli, cli_config, config_merge, eventlog
from resilientdisk.cli_parser import build_parser
from resilientdisk.config_schema import ConfigError

from helpers import work_dir


GOLDEN_PATH = Path(__file__).resolve().parent / "golden" / "effective_config_v150.json"
SCHEMA = "resilientdisk.effective_config.v150"
TOOL_VERSION = "1.5.0"
_RUN_ROOT = work_dir("v150_config_golden")
_BUILD_ROOT = work_dir("v150_config_golden_build")


def _check_argv(extra: list[str] | None = None, *, error: bool = False) -> list[str]:
    argv = ["check", "E:", "--config", "{CONFIG}"]
    if extra:
        argv += extra
    if error:
        argv += ["--data-dir", "{DATA_DIR}"]
    return argv


def _scan_argv(extra: list[str] | None = None, *, error: bool = False) -> list[str]:
    argv = ["scan", "--volume", "E:", "--config", "{CONFIG}"]
    if extra:
        argv += extra
    if error:
        argv += ["--data-dir", "{DATA_DIR}"]
    return argv


# 场景定义（argv 中的 {CONFIG}/{DATA_DIR} 在测试/生成时替换为临时路径）。
_SCENARIOS: list[dict] = [
    # ---------------- --config + 官方 5 档预设 ----------------
    {
        "case": "config_official_quick_check",
        "kind": "effective",
        "argv": _check_argv(),
        "config": {
            "schema_version": 1,
            "preset": "quick-check",
            "options": {"retries": 1},
            "overrides": {"quick-check": {"timeout_s": 8.0}},
        },
    },
    {
        "case": "config_official_standard_check",
        "kind": "effective",
        "argv": _check_argv(),
        "config": {
            "schema_version": 1,
            "preset": "standard-check",
            "options": {"slow_ms": 900},
            "overrides": {"standard-check": {"retries": 1}},
        },
    },
    {
        "case": "config_official_conservative_scan",
        "kind": "effective",
        "argv": _scan_argv(),
        "config": {
            "schema_version": 1,
            "preset": "conservative-scan",
            "options": {"cooldown_s": 1.25},
            "overrides": {"conservative-scan": {"timeout_s": 12.0}},
        },
    },
    {
        "case": "config_official_gentle_rescue",
        "kind": "effective",
        "argv": _scan_argv(["--make-image", "rescue.img"]),
        "config": {
            "schema_version": 1,
            "preset": "gentle-rescue",
            "options": {"cooldown_s": 2.0},
            "overrides": {"gentle-rescue": {"block_size": "256K"}},
        },
    },
    {
        "case": "config_official_very_slow_rescue",
        "kind": "effective",
        "argv": _scan_argv(["--make-image", "rescue.img"]),
        "config": {
            "schema_version": 1,
            "preset": "very-slow-rescue",
            "options": {"rescan_retries": 2},
            "overrides": {"very-slow-rescue": {"timeout_s": 5.0}},
        },
    },
    # ---------------- --config + custom_presets + extends ----------------
    {
        "case": "config_custom_check_extends_quick",
        "kind": "effective",
        "argv": _check_argv(),
        "config": {
            "schema_version": 1,
            "preset": "daily-check",
            "options": {"retries": 1},
            "overrides": {"daily-check": {"slow_ms": 650}},
            "custom_presets": {
                "daily-check": {
                    "label": "日常快检",
                    "command": "check",
                    "extends": "quick-check",
                    "options": {"timeout_s": 6.0},
                }
            },
        },
    },
    {
        "case": "config_custom_scan_extends_official",
        "kind": "effective",
        "argv": _scan_argv(),
        "config": {
            "schema_version": 1,
            "preset": "slow-conservative",
            "options": {"slow_ms": 1200},
            "overrides": {"slow-conservative": {"rescan_step": "8K"}},
            "custom_presets": {
                "slow-conservative": {
                    "label": "慢保守扫描",
                    "command": "scan",
                    "extends": "conservative-scan",
                    "options": {"timeout_s": 15.0, "block_size": "128K"},
                }
            },
        },
    },
    {
        "case": "config_custom_chain_extends_custom",
        "kind": "effective",
        "argv": _scan_argv(["--make-image", "mirror.img", "--preset", "child-rescue"]),
        "config": {
            "schema_version": 1,
            "options": {"cooldown_s": 2.5},
            "custom_presets": {
                "parent-rescue": {
                    "label": "父抢救",
                    "command": "scan",
                    "extends": "gentle-rescue",
                    "options": {"block_size": "256K", "timeout_s": 4.0},
                },
                "child-rescue": {
                    "label": "子抢救",
                    "command": "scan",
                    "extends": "parent-rescue",
                    "options": {"block_size": "128K", "retries": 1},
                },
            },
        },
    },
    {
        "case": "config_custom_no_extends_check_baseline",
        "kind": "effective",
        "argv": _check_argv(),
        "config": {
            "schema_version": 1,
            "preset": "plain-check",
            "custom_presets": {
                "plain-check": {
                    "label": "普通自定义体检",
                    "command": "check",
                    "options": {"block_size": "256K", "slow_ms": 700},
                }
            },
        },
    },
    # ---------------- --config + CLI 显式覆盖 ----------------
    {
        "case": "config_cli_block_size_override",
        "kind": "effective",
        "argv": _check_argv(["--block-size", "128K"]),
        "config": {
            "schema_version": 1,
            "preset": "standard-check",
            "options": {"block_size": "256K", "slow_ms": 800},
        },
    },
    {
        "case": "config_cli_timeout_override",
        "kind": "effective",
        "argv": _check_argv(["--timeout", "4.5"]),
        "config": {
            "schema_version": 1,
            "preset": "quick-check",
            "options": {"timeout_s": 9.0},
            "overrides": {"quick-check": {"timeout_s": 8.0}},
        },
    },
    {
        "case": "config_cli_retries_zero_override",
        "kind": "effective",
        "argv": _scan_argv(["--make-image", "rescue.img", "--retries", "0"]),
        "config": {
            "schema_version": 1,
            "preset": "gentle-rescue",
            "options": {"retries": 3},
            "overrides": {"gentle-rescue": {"retries": 2}},
        },
    },
    {
        "case": "config_cli_image_make",
        "kind": "effective",
        "argv": _scan_argv(["--make-image", "mirror.img"]),
        "config": {
            "schema_version": 1,
            "preset": "gentle-rescue",
            "options": {"timeout_s": 2.5},
        },
    },
    {
        "case": "config_cli_no_image_cancel",
        "kind": "effective",
        "argv": _scan_argv(["--make-image", "cancel.img", "--no-image"]),
        "config": {
            "schema_version": 1,
            "preset": "conservative-scan",
            "options": {"block_size": "128K", "timeout_s": 8.0},
        },
    },
    # ---------------- --config + --preset（CLI 覆盖配置 preset） ----------------
    {
        "case": "cli_preset_overrides_config_preset_quick_to_gentle",
        "kind": "effective",
        "argv": _scan_argv(["--make-image", "rescue.img", "--preset", "gentle-rescue"]),
        "config": {
            "schema_version": 1,
            "preset": "quick-check",
            "overrides": {"quick-check": {"slow_ms": 111}},
            "custom_presets": {
                "unused-check": {"command": "check", "options": {"slow_ms": 222}}
            },
        },
    },
    {
        "case": "cli_preset_overrides_config_preset_same_command",
        "kind": "effective",
        "argv": _scan_argv(["--make-image", "vslow.img", "--preset", "very-slow-rescue"]),
        "config": {
            "schema_version": 1,
            "preset": "conservative-scan",
            "overrides": {"conservative-scan": {"slow_ms": 1200}},
        },
    },
    # ---------------- 非法配置（退出 2 + 字段路径 + 文案；不创建 data-dir） ----------------
    {
        "case": "error_duplicate_key",
        "kind": "error",
        "argv": _check_argv(error=True),
        "config_raw": '{"schema_version": 1, "options": {"timeout_s": 5, "timeout_s": 6}}',
    },
    {
        "case": "error_unknown_top_field",
        "kind": "error",
        "argv": _check_argv(error=True),
        "config": {"schema_version": 1, "outpt": {"x": 1}},
    },
    {
        "case": "error_unknown_option",
        "kind": "error",
        "argv": _check_argv(error=True),
        "config": {"schema_version": 1, "options": {"blok_size": "1M"}},
    },
    {
        "case": "error_type",
        "kind": "error",
        "argv": _check_argv(error=True),
        "config": {"schema_version": 1, "options": {"slow_ms": "fast"}},
    },
    {
        "case": "error_range",
        "kind": "error",
        "argv": _check_argv(error=True),
        "config": {"schema_version": 1, "options": {"block_size": "128M"}},
    },
    {
        "case": "error_custom_shadow_official",
        "kind": "error",
        "argv": _scan_argv(error=True),
        "config": {"schema_version": 1, "custom_presets": {"gentle-rescue": {"command": "scan"}}},
    },
    {
        "case": "error_extends_cycle",
        "kind": "error",
        "argv": _scan_argv(error=True),
        "config": {
            "schema_version": 1,
            "custom_presets": {
                "a": {"command": "scan", "extends": "b"},
                "b": {"command": "scan", "extends": "a"},
            },
        },
    },
    {
        "case": "error_guardrail_cli_only",
        "kind": "error",
        "argv": _scan_argv(error=True),
        "config": {"schema_version": 1, "options": {"lost_after": 5}},
    },
    {
        "case": "error_fixed_health_min_interval",
        "kind": "error",
        "argv": _scan_argv(error=True),
        "config": {"schema_version": 1, "options": {"health_min_interval_s": 1.0}},
    },
    {
        "case": "error_fixed_checkpoint",
        "kind": "error",
        "argv": _scan_argv(error=True),
        "config": {"schema_version": 1, "options": {"checkpoint_s": 2.0}},
    },
    {
        "case": "error_command_incompatible",
        "kind": "error",
        "argv": _check_argv(error=True),
        "config": {"schema_version": 1, "options": {"rescan_step": "8K"}},
    },
]


def _config_text(entry: dict) -> str:
    if "config_raw" in entry:
        return entry["config_raw"]
    return json.dumps(entry["config"], ensure_ascii=False, indent=2)


def _write_config(entry: dict, directory: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "config.json"
    path.write_text(_config_text(entry), encoding="utf-8")
    return path


def _materialize(entry: dict, root: Path) -> tuple[list[str], Path, Path]:
    case_dir = root / entry["case"]
    shutil.rmtree(case_dir, ignore_errors=True)
    case_dir.mkdir(parents=True, exist_ok=True)
    config_path = _write_config(entry, case_dir)
    data_dir = case_dir / "data_should_not_exist"
    argv = [
        token.replace("{CONFIG}", str(config_path)).replace("{DATA_DIR}", str(data_dir))
        for token in entry["argv"]
    ]
    return argv, config_path, data_dir


def _compute_entry(entry_def: dict, root: Path) -> dict:
    """按定义实际执行一次，得到可冻结的 golden 条目（不读取任何 expected 字段）。"""
    argv, _config_path, data_dir = _materialize(entry_def, root)
    parser = build_parser()
    base = {
        "case": entry_def["case"],
        "kind": entry_def["kind"],
        "argv": list(entry_def["argv"]),
    }
    if "config_raw" in entry_def:
        base["config_raw"] = entry_def["config_raw"]
    else:
        base["config"] = entry_def["config"]

    if entry_def["kind"] == "effective":
        args = parser.parse_args(argv)
        args._paths = None
        prepared = cli_config.prepare_args(parser, argv, args, argv[0])
        base["selected_preset"] = getattr(prepared, "_selected_preset", None)
        base["effective"] = config_merge.resolve_effective_config(prepared).to_dict()
        return base

    # 非法配置：1) 纯校验入口必须抛 ConfigError 并带字段路径；2) CLI 必须返回 2 且不创建 data-dir。
    args = parser.parse_args(argv)
    args._paths = None
    caught: ConfigError | None = None
    try:
        cli_config.prepare_args(parser, argv, args, argv[0])
    except ConfigError as exc:
        caught = exc
    if caught is None:
        raise AssertionError(f"{entry_def['case']}: 预期 ConfigError 但没有抛错")
    out, err = io.StringIO(), io.StringIO()
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(argv)
    finally:
        eventlog.shutdown()
    if code != 2:
        raise AssertionError(f"{entry_def['case']}: 预期 CLI 退出 2，实际 {code}: {err.getvalue()}")
    if data_dir.exists():
        raise AssertionError(f"{entry_def['case']}: 非法配置不应创建 data-dir")
    stderr_text = err.getvalue()
    if caught.path not in stderr_text or caught.message not in stderr_text:
        raise AssertionError(
            f"{entry_def['case']}: CLI stderr 未包含字段路径/文案: {stderr_text!r}"
        )
    base["expect_exit"] = code
    base["error_path"] = caught.path
    base["error_message"] = caught.message
    return base


def build_golden_document() -> dict:
    entries = [_compute_entry(item, _BUILD_ROOT) for item in _SCENARIOS]
    return {
        "schema": SCHEMA,
        "tool_version": TOOL_VERSION,
        "scenario_count": len(entries),
        "entries": entries,
    }


def write_golden() -> dict:
    document = build_golden_document()
    GOLDEN_PATH.write_text(
        json.dumps(document, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return document


if GOLDEN_PATH.exists():
    _GOLDEN = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
else:  # 允许在首次生成前 import 本模块（write_golden）
    _GOLDEN = {"entries": []}


class TestEffectiveConfigGoldenV150(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        golden = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
        cls.golden = golden
        assert golden["schema"] == SCHEMA
        assert golden["tool_version"] == TOOL_VERSION
        assert golden["scenario_count"] == len(golden["entries"]) == len(_SCENARIOS)
        assert [e["case"] for e in golden["entries"]] == [s["case"] for s in _SCENARIOS]
        assert len({e["case"] for e in golden["entries"]}) == len(_SCENARIOS)

    def tearDown(self):
        eventlog.shutdown()

    def _run_entry(self, expected_entry: dict):
        actual = _compute_entry(expected_entry, _RUN_ROOT)
        if expected_entry["kind"] == "effective":
            # 逐字段冻结最终 effective config（command / flags / 33 个 ScanConfig 字段）+ selected_preset
            self.assertEqual(actual, expected_entry)
            self.assertEqual(
                set(actual["effective"]["config"].keys()),
                set(expected_entry["effective"]["config"].keys()),
            )
        else:
            self.assertEqual(actual["expect_exit"], 2)
            self.assertEqual(actual, expected_entry)


def _make_scenario_test(expected_entry: dict):
    def test(self):
        self._run_entry(expected_entry)

    return test


def _install_dynamic_tests() -> None:
    for index, expected_entry in enumerate(_GOLDEN.get("entries", [])):
        name = f"test_{index:02d}_{expected_entry['case']}"
        setattr(TestEffectiveConfigGoldenV150, name, _make_scenario_test(expected_entry))


_install_dynamic_tests()


if __name__ == "__main__":
    unittest.main()
