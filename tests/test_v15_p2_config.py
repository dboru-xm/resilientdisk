"""P2（V1.5 候选）：可选 JSON 配置文件、优先级、custom_presets 与 --preset。

覆盖：默认不加载 / schema_version / 重复 key / 白名单与字段路径 / 类型与范围 /
extends 与循环 / 配置层优先级 / CLI 显式（含 0 值）覆盖 / 端到端 scan/check。
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import sqlite3
import unittest
from pathlib import Path

from resilientdisk import (
    cli,
    cli_config,
    config_merge,
    config_schema,
    eventlog,
    parameters,
    presets,
)
from resilientdisk.cli_parser import build_parser
from resilientdisk.config_schema import ConfigError, load_config

from helpers import work_dir


ROOT = work_dir("v15_p2_config")
GOLDEN_PATH = Path(__file__).resolve().parent / "golden" / "effective_config_v134.json"


class _ConfigTestBase(unittest.TestCase):
    def setUp(self):
        self.case = ROOT / self.id().rsplit(".", 1)[-1]
        shutil.rmtree(self.case, ignore_errors=True)
        self.case.mkdir(parents=True, exist_ok=True)
        self.parser = build_parser()

    def tearDown(self):
        eventlog.shutdown()

    def write_json(self, name: str, payload) -> Path:
        path = self.case / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(payload, str):
            text = payload
        else:
            text = json.dumps(payload, ensure_ascii=False, indent=2)
        path.write_text(text, encoding="utf-8")
        return path

    def write_bytes(self, name: str, data: bytes) -> Path:
        path = self.case / name
        path.write_bytes(data)
        return path

    def prepared(self, argv: list[str]):
        args = self.parser.parse_args(argv)
        args._paths = None
        return cli_config.prepare_args(self.parser, argv, args, argv[0])

    def effective(self, argv: list[str]) -> config_merge.EffectiveConfig:
        return config_merge.resolve_effective_config(self.prepared(argv))

    def run_cli(self, argv: list[str]) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(argv)
        return code, out.getvalue(), err.getvalue()

    def load_error(self, payload, name="bad.json") -> ConfigError:
        path = self.write_json(name, payload)
        with self.assertRaises(ConfigError) as caught:
            load_config(path)
        return caught.exception


class TestConfigSchemaValidation(_ConfigTestBase):
    def test_valid_schema_loads_and_normalizes_every_option_type(self):
        path = self.write_json(
            "full.json",
            {
                "schema_version": 1,
                "preset": "my-scan",
                "options": {
                    "block_size": "256K",
                    "timeout_s": 5,
                    "slow_ms": 800,
                    "cooldown_s": 0.25,
                    "retries": 1,
                    "rescan_step": "8K",
                    "rescan_timeout_s": 3,
                    "rescan_retries": 2,
                },
                "overrides": {"my-scan": {"retries": 0}},
                "custom_presets": {
                    "my-scan": {
                        "label": "  我的慢速扫描  ",
                        "command": "scan",
                        "extends": "gentle-rescue",
                        "options": {"block_size": 4096},
                    },
                    "other": {"command": "check"},
                },
            },
        )
        loaded = load_config(path)
        self.assertIsInstance(loaded, config_schema.LoadedConfig)
        self.assertEqual(loaded.path, str(path))
        self.assertEqual(loaded.schema_version, 1)
        self.assertEqual(loaded.preset, "my-scan")
        self.assertEqual(
            loaded.options,
            {
                "block_size": 256 << 10,
                "timeout_s": 5.0,
                "slow_ms": 800,
                "cooldown_s": 0.25,
                "retries": 1,
                "rescan_step": 8 << 10,
                "rescan_timeout_s": 3.0,
                "rescan_retries": 2,
            },
        )
        self.assertIsInstance(loaded.options["block_size"], int)
        self.assertIsInstance(loaded.options["timeout_s"], float)
        self.assertEqual(loaded.overrides, {"my-scan": {"retries": 0}})
        custom = loaded.custom_presets["my-scan"]
        self.assertEqual(custom.label, "我的慢速扫描")
        self.assertEqual(custom.command, "scan")
        self.assertEqual(custom.extends, "gentle-rescue")
        self.assertEqual(custom.options, {"block_size": 4096})
        other = loaded.custom_presets["other"]
        self.assertEqual((other.label, other.command, other.extends, other.options), ("other", "check", None, {}))

    def test_utf8_bom_is_accepted(self):
        path = self.case / "bom.json"
        path.write_bytes(
            b"\xef\xbb\xbf" + json.dumps({"schema_version": 1, "options": {"retries": 1}}).encode("utf-8")
        )
        self.assertEqual(load_config(path).options, {"retries": 1})

    def test_invalid_json_root_version_and_constants(self):
        cases = [
            ("syntax", "{not json", "$", "不是合法 JSON"),
            ("root_list", "[1, 2]", "$", "顶层必须是 JSON 对象"),
            ("root_string", "\"hello\"", "$", "顶层必须是 JSON 对象"),
            ("missing_version", {"options": {}}, "schema_version", "缺少必填"),
            ("wrong_version", {"schema_version": 2}, "schema_version", "不支持"),
            ("str_version", {"schema_version": "1"}, "schema_version", "不支持"),
            ("bool_version", {"schema_version": True}, "schema_version", "不支持"),
            ("nan", '{"schema_version": 1, "options": {"timeout_s": NaN}}', "$", "不是合法 JSON"),
            ("infinity", '{"schema_version": 1, "options": {"timeout_s": Infinity}}', "$", "不是合法 JSON"),
        ]
        for name, payload, expected_path, expected_text in cases:
            with self.subTest(case=name):
                exc = self.load_error(payload, f"{name}.json")
                self.assertEqual(exc.path, expected_path)
                self.assertIn(expected_text, exc.message)
                self.assertIn(str(self.case / f"{name}.json"), str(exc))

    def test_missing_config_file_is_config_error(self):
        missing = self.case / "nope.json"
        with self.assertRaises(ConfigError) as caught:
            load_config(missing)
        self.assertEqual(caught.exception.path, "$")
        self.assertIn("配置文件不存在", caught.exception.message)

    def test_unknown_top_level_and_custom_definition_fields(self):
        exc = self.load_error({"schema_version": 1, "outpt": {}}, "top.json")
        self.assertEqual(exc.path, "outpt")
        self.assertIn("未知的顶层字段", exc.message)
        exc = self.load_error(
            {"schema_version": 1, "custom_presets": {"x": {"command": "scan", "timeout_s": 1}}},
            "custom_field.json",
        )
        self.assertEqual(exc.path, "custom_presets.x.timeout_s")
        self.assertIn("未知字段", exc.message)
        exc = self.load_error(
            {"schema_version": 1, "custom_presets": {"x": {"command": "scan", "options": {"lost_after": 5}}}},
            "custom_guard.json",
        )
        self.assertEqual(exc.path, "custom_presets.x.options.lost_after")
        self.assertIn("仅允许通过 CLI 显式指定", exc.message)
        self.assertIn("请改用 CLI 显式参数", exc.message)

    def test_duplicate_json_keys_are_rejected_with_field_path_at_any_depth(self):
        cases = [
            (
                "top",
                '{"schema_version": 1, "schema_version": 1}',
                "schema_version",
            ),
            (
                "options",
                '{"schema_version": 1, "options": {"timeout_s": 5, "timeout_s": 6}}',
                "options.timeout_s",
            ),
            (
                "custom",
                '{"schema_version": 1, "custom_presets": {"my": {"command": "scan", '
                '"options": {"slow_ms": 100, "slow_ms": 200}}}}',
                "custom_presets.my.options.slow_ms",
            ),
            (
                "override",
                '{"schema_version": 1, "overrides": {"gentle-rescue": {"retries": 1, "retries": 2}}}',
                "overrides.gentle-rescue.retries",
            ),
        ]
        for name, text, expected_path in cases:
            with self.subTest(case=name):
                exc = self.load_error(text, f"dup_{name}.json")
                self.assertEqual(exc.path, expected_path)
                self.assertIn("重复的键", exc.message)

    def test_every_non_externalizable_parameter_is_rejected_in_config(self):
        rejected = 0
        for spec in parameters.PARAMETERS:
            if spec.externalizable:
                continue
            rejected += 1
            if spec.type == "bool":
                value = True
            elif spec.type == "size":
                value = "1K"
            elif spec.type == "float":
                value = 1.0
            else:
                value = 1
            payload = {"schema_version": 1, "options": {spec.name: value}}
            with self.subTest(name=spec.name):
                exc = self.load_error(payload, f"reject_{spec.name}.json")
                self.assertEqual(exc.path, f"options.{spec.name}")
                if spec.exposure == "cli-only":
                    self.assertIn("仅允许通过 CLI 显式指定", exc.message)
                    self.assertIn(spec.cli_flags[0], exc.message)
                    self.assertIn("请改用 CLI 显式参数", exc.message)
                else:
                    self.assertIn("硬编码不变量", exc.message)
                    self.assertIn("该参数为硬编码不变量，不可配置", exc.message)
        self.assertGreaterEqual(rejected, 30)
        # 关键护栏逐一确认（交接文档列出的清单）
        for name in (
            "lost_after", "health_min_interval_s", "reset_fail_limit", "manual_wait",
            "escape_after", "escape_step", "escape_max_step", "probe_size", "probe_timeout_s",
            "inline_surgical_max_bytes", "inline_surgical_fail_stop", "allow_large",
        ):
            self.assertFalse(parameters.PARAMETERS_BY_NAME[name].externalizable, name)

    def test_non_externalizable_parameter_rejected_in_overrides_too(self):
        payload = {"schema_version": 1, "overrides": {"gentle-rescue": {"lost_after": 5}}}
        exc = self.load_error(payload, "override_guard.json")
        self.assertEqual(exc.path, "overrides.gentle-rescue.lost_after")
        self.assertIn("仅允许通过 CLI 显式指定", exc.message)
        self.assertIn("请改用 CLI 显式参数", exc.message)
        payload = {"schema_version": 1, "options": {"allow_large": True}}
        exc = self.load_error(payload, "allow_large.json")
        self.assertEqual(exc.path, "options.allow_large")
        self.assertIn("--allow-large", exc.message)

    def test_value_type_and_range_errors_include_field_path(self):
        cases = [
            ("block_size", 0, "必须在范围内"),
            ("block_size", "0", "必须在范围内"),
            ("block_size", "128M", "必须在范围内"),
            ("block_size", "12X", "无法解析容量参数"),
            ("block_size", True, "不能是布尔值"),
            ("block_size", 1.5, "容量值必须是整数"),
            ("block_size", "", "不能为空"),
            ("timeout_s", 0, "必须在范围内"),
            ("timeout_s", -1, "必须在范围内"),
            ("timeout_s", "5", "必须是数值"),
            ("timeout_s", True, "必须是数值"),
            ("slow_ms", 0, "必须在范围内"),
            ("slow_ms", 1.5, "必须是整数"),
            ("cooldown_s", -0.1, "必须在范围内"),
            ("cooldown_s", True, "必须是数值"),
            ("retries", -1, "必须在范围内"),
            ("retries", 1.5, "必须是整数"),
            ("retries", 1.0, "必须是整数"),
            ("rescan_step", 511, "必须在范围内"),
            ("rescan_step", 1.5, "容量值必须是整数"),
            ("rescan_timeout_s", 0, "必须在范围内"),
            ("rescan_retries", -1, "必须在范围内"),
        ]
        for name, bad, expected in cases:
            with self.subTest(name=name, bad=bad):
                exc = self.load_error(
                    {"schema_version": 1, "options": {name: bad}},
                    f"bad_{name}_{abs(hash(repr(bad))) % 100000}.json",
                )
                self.assertEqual(exc.path, f"options.{name}")
                self.assertIn(expected, exc.message)

    def test_boundary_values_are_accepted(self):
        payload = {
            "schema_version": 1,
            "options": {
                "block_size": "64M",
                "timeout_s": 0.001,
                "slow_ms": 1,
                "cooldown_s": 0,
                "retries": 0,
                "rescan_step": 512,
                "rescan_timeout_s": 0.001,
                "rescan_retries": 0,
            },
        }
        loaded = load_config(self.write_json("boundary.json", payload))
        self.assertEqual(loaded.options["block_size"], 64 << 20)
        self.assertEqual(loaded.options["rescan_step"], 512)
        self.assertEqual(loaded.options["cooldown_s"], 0.0)

    def test_unknown_or_invalid_custom_preset_definitions(self):
        exc = self.load_error(
            {"schema_version": 1, "custom_presets": {"gentle-rescue": {"command": "scan"}}},
            "shadow.json",
        )
        self.assertEqual(exc.path, "custom_presets.gentle-rescue")
        self.assertIn("不得冒用官方预设名", exc.message)

        cases = [
            ("bad name", {"command": "scan"}, "custom_presets.bad name"),
            ("a.b", {"command": "scan"}, "custom_presets.a.b"),
            ("x", {"label": "无命令"}, "custom_presets.x.command"),
            ("x", {"command": "verify"}, "custom_presets.x.command"),
            ("x", {"command": "scan", "label": "  "}, "custom_presets.x.label"),
            ("x", {"command": "scan", "label": 5}, "custom_presets.x.label"),
            ("x", {"command": "scan", "options": []}, "custom_presets.x.options"),
            ("x", "scan", "custom_presets.x"),
        ]
        for index, (key, definition, expected_path) in enumerate(cases):
            with self.subTest(index=index):
                exc = self.load_error(
                    {"schema_version": 1, "custom_presets": {key: definition}},
                    f"custom_bad_{index}.json",
                )
                self.assertEqual(exc.path, expected_path)

    def test_extends_unknown_mismatch_self_and_cycle(self):
        exc = self.load_error(
            {"schema_version": 1, "custom_presets": {"x": {"command": "scan", "extends": "nope"}}},
            "ext_unknown.json",
        )
        self.assertEqual(exc.path, "custom_presets.x.extends")
        self.assertIn("未知预设", exc.message)

        exc = self.load_error(
            {"schema_version": 1, "custom_presets": {"x": {"command": "scan", "extends": "quick-check"}}},
            "ext_cmd.json",
        )
        self.assertEqual(exc.path, "custom_presets.x.extends")
        self.assertIn("不一致", exc.message)

        exc = self.load_error(
            {"schema_version": 1, "custom_presets": {"x": {"command": "scan", "extends": "x"}}},
            "ext_self.json",
        )
        self.assertEqual(exc.path, "custom_presets.x.extends")
        self.assertIn("不能指向自身", exc.message)

        exc = self.load_error(
            {
                "schema_version": 1,
                "custom_presets": {
                    "a": {"command": "scan", "extends": "b"},
                    "b": {"command": "scan", "extends": "a"},
                },
            },
            "ext_cycle.json",
        )
        self.assertEqual(exc.path, "custom_presets.b.extends")
        self.assertIn("a -> b -> a", exc.message)
        self.assertNotIn("a -> b -> a -> a", exc.message)

        # 合法链：a extends 官方，b extends a
        loaded = load_config(
            self.write_json(
                "ext_ok.json",
                {
                    "schema_version": 1,
                    "custom_presets": {
                        "a": {"command": "scan", "extends": "conservative-scan", "options": {"timeout_s": 9}},
                        "b": {"command": "scan", "extends": "a", "options": {"slow_ms": 900}},
                    },
                },
            )
        )
        self.assertEqual(loaded.custom_presets["b"].extends, "a")

    def test_preset_and_overrides_references_are_validated(self):
        for payload, expected_path in (
            ({"schema_version": 1, "preset": "nope"}, "preset"),
            ({"schema_version": 1, "preset": 5}, "preset"),
            ({"schema_version": 1, "preset": ""}, "preset"),
            ({"schema_version": 1, "overrides": {"nope": {}}}, "overrides.nope"),
            ({"schema_version": 1, "overrides": {"gentle-rescue": 5}}, "overrides.gentle-rescue"),
            ({"schema_version": 1, "overrides": []}, "overrides"),
            ({"schema_version": 1, "options": []}, "options"),
            ({"schema_version": 1, "custom_presets": []}, "custom_presets"),
        ):
            with self.subTest(payload=payload):
                exc = self.load_error(payload, f"ref_{abs(hash(json.dumps(payload, sort_keys=True))) % 100000}.json")
                self.assertEqual(exc.path, expected_path)


class TestConfigPriorityAndPresets(_ConfigTestBase):
    def test_scan_priority_cli_over_options_over_overrides_over_preset_over_defaults(self):
        path = self.write_json(
            "priority_scan.json",
            {
                "schema_version": 1,
                "preset": "gentle-rescue",
                "options": {"block_size": "256K", "timeout_s": 5.0, "cooldown_s": 2.0},
                "overrides": {
                    "gentle-rescue": {
                        "timeout_s": 4.0,
                        "cooldown_s": 9.0,
                        "slow_ms": 600,
                        "retries": 2,
                    }
                },
            },
        )
        base_argv = [
            "scan", "--volume", "E:", "--make-image", "x.img", "--config", str(path),
        ]
        eff = self.effective(base_argv)
        c = eff.config
        # options > overrides
        self.assertEqual(c.block_size, 256 << 10)   # options > preset(512K)
        self.assertEqual(c.timeout_s, 5.0)          # options(5) > overrides(4) > preset(3)
        self.assertEqual(c.cooldown_s, 2.0)         # options(2) > overrides(9) > preset(1.5)
        # overrides > preset
        self.assertEqual(c.slow_ms, 600)            # overrides(600) > preset(1500)
        self.assertEqual(c.retries, 2)              # overrides(2) > preset(0)
        # preset values not overridden
        self.assertTrue(c.gentle)
        self.assertTrue(c.inline_surgical)
        self.assertEqual(c.inline_surgical_pause_every, 64)
        self.assertEqual(c.escape_max_step, 4 << 20)
        self.assertTrue(eff.final_surgical)
        self.assertTrue(eff.image_enabled)
        self.assertEqual(eff.image_path, "x.img")
        # overrides 未给出的 rescan 仍是内置默认
        self.assertEqual((c.rescan_step, c.rescan_timeout_s, c.rescan_retries), (4096, 2.0, 0))

        cli_argv = base_argv + [
            "--timeout", "7.0", "--slow-ms", "777", "--block-size", "128K",
            "--cooldown", "0.0", "--retries", "0",
        ]
        c2 = self.effective(cli_argv).config
        # CLI 显式 > 配置 options；显式 0 也是"显式"，绝不能被配置覆盖
        self.assertEqual(c2.block_size, 128 << 10)
        self.assertEqual(c2.timeout_s, 7.0)
        self.assertEqual(c2.slow_ms, 777)
        self.assertEqual(c2.cooldown_s, 0.0)
        self.assertEqual(c2.retries, 0)

        # 不带 --config 的同类命令行为必须与既有 golden/默认完全一致
        plain = ["scan", "--volume", "E:", "--make-image", "x.img", "--preset", "gentle-rescue"]
        c3 = self.effective(plain).config
        self.assertEqual(c3.block_size, 512 << 10)
        self.assertEqual(c3.timeout_s, 3.0)
        self.assertEqual(c3.slow_ms, 1500)
        self.assertEqual(c3.cooldown_s, 1.5)
        self.assertEqual(c3.retries, 0)

    def test_check_inferred_preset_overrides_global_options_and_custom_chain(self):
        path = self.write_json(
            "priority_check.json",
            {
                "schema_version": 1,
                "options": {"retries": 2},
                "overrides": {
                    "quick-check": {"slow_ms": 650},
                    "standard-check": {"slow_ms": 1100},
                    "daily": {"slow_ms": 700},
                },
                "custom_presets": {
                    "daily": {
                        "label": "日常快检",
                        "command": "check",
                        "extends": "quick-check",
                        "options": {"timeout_s": 6.0},
                    },
                    "daily-child": {
                        "command": "check",
                        "extends": "daily",
                        "options": {"block_size": "2M"},
                    },
                },
            },
        )
        # 传统 --quick 推断为 quick-check → overrides[quick-check] 生效
        c = self.effective(["check", "E:", "--quick", "--config", str(path)]).config
        self.assertEqual((c.block_size, c.timeout_s, c.slow_ms, c.cooldown_s, c.retries), (1 << 20, 10.0, 650, 0.0, 2))
        # 默认标准体检 → overrides[standard-check]，不会拿到 quick-check 的覆盖
        c = self.effective(["check", "E:", "--config", str(path)]).config
        self.assertEqual((c.block_size, c.timeout_s, c.slow_ms, c.retries), (512 << 10, 10.0, 1100, 2))
        # custom_presets.daily：继承 quick-check 基线 + 自身 options(timeout 6) + overrides.daily(slow 700) + 全局 retries 2
        eff = self.effective(["check", "E:", "--config", str(path), "--preset", "daily"])
        c = eff.config
        self.assertEqual((c.block_size, c.timeout_s, c.slow_ms, c.cooldown_s, c.retries), (1 << 20, 6.0, 700, 0.0, 2))
        self.assertTrue(eff.command == "check")
        # extends 链：daily-child 继承 daily 的 timeout 6；overrides.daily 不隐式继承给子预设
        c = self.effective(["check", "E:", "--config", str(path), "--preset", "daily-child"]).config
        self.assertEqual((c.block_size, c.timeout_s, c.slow_ms, c.retries), (2 << 20, 6.0, 500, 2))
        # CLI 显式仍最高
        c = self.effective([
            "check", "E:", "--config", str(path), "--preset", "daily",
            "--block-size", "256K", "--retries", "0",
        ]).config
        self.assertEqual((c.block_size, c.timeout_s, c.slow_ms, c.retries), (256 << 10, 6.0, 700, 0))

    def test_custom_presets_without_extends_use_builtin_baselines(self):
        path = self.write_json(
            "custom_bases.json",
            {
                "schema_version": 1,
                "custom_presets": {
                    "plain-scan": {"command": "scan", "options": {"timeout_s": 20, "retries": 1}},
                    "child-scan": {
                        "command": "scan",
                        "extends": "plain-scan",
                        "options": {"block_size": "128K"},
                    },
                    "plain-check": {"command": "check", "options": {"slow_ms": 700}},
                    "rescue-child": {
                        "command": "scan",
                        "extends": "gentle-rescue",
                        "options": {"block_size": "256K"},
                    },
                },
            },
        )
        c = self.effective(["scan", "--volume", "E:", "--config", str(path), "--preset", "plain-scan"]).config
        self.assertEqual(
            (c.block_size, c.timeout_s, c.retries, c.slow_ms, c.cooldown_s, c.gentle, c.escape_max_step),
            (1 << 20, 20.0, 1, 300, 0.0, False, 32 << 20),
        )
        self.assertTrue(c.rescan_enabled)
        self.assertFalse(c.inline_surgical)
        c = self.effective(["scan", "--volume", "E:", "--config", str(path), "--preset", "child-scan"]).config
        self.assertEqual((c.block_size, c.timeout_s, c.retries, c.slow_ms), (128 << 10, 20.0, 1, 300))
        c = self.effective(["check", "E:", "--config", str(path), "--preset", "plain-check"]).config
        self.assertEqual((c.block_size, c.timeout_s, c.slow_ms, c.retries), (512 << 10, 10.0, 700, 0))
        self.assertFalse(c.rescan_enabled)
        eff = self.effective([
            "scan", "--volume", "E:", "--make-image", "x.img",
            "--config", str(path), "--preset", "rescue-child",
        ])
        c = eff.config
        self.assertEqual((c.block_size, c.timeout_s, c.slow_ms, c.cooldown_s, c.retries), (256 << 10, 3.0, 1500, 1.5, 0))
        self.assertTrue(c.gentle)
        self.assertTrue(c.inline_surgical)
        self.assertTrue(eff.final_surgical)
        self.assertEqual(c.escape_max_step, 4 << 20)

    def test_cli_preset_beats_config_preset_and_overrides_follow_selected_preset(self):
        path = self.write_json(
            "cli_preset.json",
            {
                "schema_version": 1,
                "preset": "my-conservative",
                "custom_presets": {
                    "my-conservative": {
                        "command": "scan",
                        "extends": "conservative-scan",
                        "options": {"timeout_s": 12.0},
                    }
                },
            },
        )
        # 配置 preset 选中自定义预设
        c = self.effective(["scan", "--volume", "E:", "--config", str(path)]).config
        self.assertEqual((c.block_size, c.timeout_s, c.slow_ms, c.cooldown_s, c.retries), (64 << 10, 12.0, 1500, 1.0, 3))
        # CLI --preset 优先于配置 preset（回到官方 conservative-scan 的值）
        c = self.effective([
            "scan", "--volume", "E:", "--config", str(path), "--preset", "conservative-scan",
        ]).config
        self.assertEqual(c.timeout_s, 10.0)

        # overrides 只在选中该预设时生效：--conservative 推断为 conservative-scan
        path2 = self.write_json(
            "override_selected.json",
            {"schema_version": 1, "overrides": {"conservative-scan": {"slow_ms": 1234}}},
        )
        c = self.effective(["scan", "--volume", "E:", "--conservative", "--config", str(path2)]).config
        self.assertEqual(c.slow_ms, 1234)
        c = self.effective(["scan", "--volume", "E:", "--config", str(path2)]).config
        self.assertEqual(c.slow_ms, 300)

        # 抢救预设的 overrides 需显式选中（--preset 或配置 preset）；传统标志组合不视为命名预设
        path3 = self.write_json(
            "override_rescue.json",
            {"schema_version": 1, "overrides": {"gentle-rescue": {"timeout_s": 4.0}}},
        )
        legacy = presets.GENTLE_RESCUE.to_cli_args("E:", image_path="x.img") + ["--config", str(path3)]
        self.assertEqual(self.effective(legacy).config.timeout_s, 3.0)
        explicit = [
            "scan", "--volume", "E:", "--make-image", "x.img",
            "--config", str(path3), "--preset", "gentle-rescue",
        ]
        self.assertEqual(self.effective(explicit).config.timeout_s, 4.0)

    def test_official_preset_flag_is_equivalent_to_to_cli_args_golden(self):
        golden = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
        base = {e["preset"]: e["effective"] for e in golden["entries"] if e["case"] == "base"}
        for preset in presets.MODE_PRESETS:
            image = "rescue.img" if preset.image_default else None
            legacy_argv = preset.to_cli_args("E:", image_path=image)
            legacy = config_merge.resolve_effective_config(
                self.parser.parse_args(legacy_argv)
            ).to_dict()
            if preset.command == "check":
                argv = ["check", "E:", "--preset", preset.key]
                if image:
                    argv += ["--create-image", image]
            else:
                argv = ["scan", "--volume", "E:", "--preset", preset.key]
                if image:
                    argv += ["--make-image", image]
            via_preset = self.effective(argv).to_dict()
            with self.subTest(preset=preset.key):
                self.assertEqual(legacy, base[preset.key])
                self.assertEqual(via_preset, legacy)

    def test_config_options_apply_without_preset_selection_scan_uses_legacy_defaults(self):
        path = self.write_json(
            "plain_scan.json",
            {"schema_version": 1, "options": {"block_size": "128K", "timeout_s": 20.0, "retries": 1}},
        )
        c = self.effective([
            "scan", "--volume", "E:", "--config", str(path), "--plan-only",
        ]).config
        self.assertEqual((c.block_size, c.timeout_s, c.retries), (128 << 10, 20.0, 1))
        # 其他未覆盖字段保持普通 scan 内置默认
        self.assertEqual((c.slow_ms, c.cooldown_s, c.gentle), (300, 0.0, False))

    def test_resume_has_no_config_flag_and_db_config_is_untouched_by_p2(self):
        # 只有 scan/check 认识 --config / --preset；resume 解析器不提供（argparse 退出 2）
        for argv in (
            ["verify", "1", "--config", "x.json"],
            ["resume", "--latest", "--config", "x.json"],
            ["devices", "--config", "x.json"],
            ["scans", "--preset", "quick-check"],
            ["--config", "x.json", "check", "E:"],
        ):
            with self.subTest(argv=argv):
                err = io.StringIO()
                with contextlib.redirect_stderr(err):
                    with self.assertRaises(SystemExit) as caught:
                        self.parser.parse_args(argv)
                self.assertEqual(int(caught.exception.code or 0), 2)

    def test_cwd_config_file_is_not_auto_loaded(self):
        cwd_dir = self.case / "cwd_with_config"
        cwd_dir.mkdir(parents=True, exist_ok=True)
        (cwd_dir / "resilientdisk.json").write_text("{ this is invalid", encoding="utf-8")
        (cwd_dir / "resilientdisk.toml").write_text("this is invalid", encoding="utf-8")
        old_cwd = os.getcwd()
        os.chdir(cwd_dir)
        try:
            argv = ["check", "E:"]
            args = self.parser.parse_args(argv)
            args._paths = None
            final = cli_config.prepare_args(self.parser, argv, args, "check")
            self.assertIsNone(final.config)
            self.assertIsNone(final.preset)
            self.assertIsNone(getattr(final, "_loaded_config", None))
            c = config_merge.resolve_effective_config(final).config
            self.assertEqual((c.block_size, c.timeout_s, c.slow_ms), (512 << 10, 10.0, 1000))
        finally:
            os.chdir(old_cwd)

    def test_config_guardrails_are_enforced_for_actual_command_context(self):
        # options 里的 scan-only 参数用于 check → 字段路径 options.<name>，不会静默忽略
        path = self.write_json(
            "scan_only_global.json",
            {"schema_version": 1, "options": {"rescan_step": "8K"}},
        )
        argv = ["check", "E:", "--config", str(path)]
        args = self.parser.parse_args(argv)
        args._paths = None
        with self.assertRaises(ConfigError) as caught:
            cli_config.prepare_args(self.parser, argv, args, "check")
        self.assertEqual(caught.exception.path, "options.rescan_step")
        self.assertIn("仅适用于 scan", caught.exception.message)
        # 同一份配置用于 scan 合法
        v = self.effective(["scan", "--volume", "E:", "--config", str(path)]).config
        self.assertEqual(v.rescan_step, 8192)
        # overrides.<check 预设>.rescan_step 在 load 阶段即报错
        exc = self.load_error(
            {"schema_version": 1, "overrides": {"quick-check": {"rescan_step": "4K"}}},
            "override_scan_only.json",
        )
        self.assertEqual(exc.path, "overrides.quick-check.rescan_step")
        self.assertIn("仅适用于 scan", exc.message)
        exc = self.load_error(
            {
                "schema_version": 1,
                "custom_presets": {"c": {"command": "check", "options": {"rescan_retries": 1}}},
            },
            "custom_scan_only.json",
        )
        self.assertEqual(exc.path, "custom_presets.c.options.rescan_retries")
        self.assertIn("仅适用于 scan", exc.message)


class TestConfigCliEndToEnd(_ConfigTestBase):
    def test_invalid_config_exits_2_with_field_path_before_creating_data_dir(self):
        bad = self.write_json("bad_lost.json", {"schema_version": 1, "options": {"lost_after": 5}})
        newdir = self.case / "new_data_scan"
        code, _out, err = self.run_cli([
            "scan", "--volume", "E:", "--config", str(bad), "--data-dir", str(newdir),
        ])
        self.assertEqual(code, 2, err)
        self.assertIn("options.lost_after", err)
        self.assertIn("--lost-after", err)
        self.assertIn("错误", err)
        self.assertFalse(newdir.exists(), "非法配置必须在任何目录/写入之前退出")

        bad2 = self.write_json("bad_scan_only.json", {"schema_version": 1, "options": {"rescan_step": "4K"}})
        newdir2 = self.case / "new_data_check"
        code, _out, err = self.run_cli([
            "check", "E:", "--config", str(bad2), "--data-dir", str(newdir2),
        ])
        self.assertEqual(code, 2, err)
        self.assertIn("options.rescan_step", err)
        self.assertFalse(newdir2.exists())

        newdir3 = self.case / "new_data_missing"
        code, _out, err = self.run_cli([
            "scan", "--volume", "E:", "--config", str(self.case / "missing.json"),
            "--data-dir", str(newdir3),
        ])
        self.assertEqual(code, 2, err)
        self.assertIn("配置文件不存在", err)
        self.assertFalse(newdir3.exists())

    def test_unknown_or_wrong_command_preset_exits_2_with_path(self):
        newdir = self.case / "nodir_preset"
        code, _out, err = self.run_cli([
            "scan", "--volume", "E:", "--preset", "nope", "--data-dir", str(newdir),
        ])
        self.assertEqual(code, 2, err)
        self.assertIn("preset", err)
        self.assertIn("未知预设", err)
        self.assertFalse(newdir.exists())

        code, _out, err = self.run_cli(["check", "E:", "--preset", "gentle-rescue"])
        self.assertEqual(code, 2, err)
        self.assertIn("属于 scan", err)

        path = self.write_json(
            "wrong_cmd.json",
            {"schema_version": 1, "preset": "gentle-rescue"},
        )
        code, _out, err = self.run_cli(["check", "E:", "--config", str(path)])
        self.assertEqual(code, 2, err)
        self.assertIn("preset", err)
        self.assertIn("属于 scan", err)

        path2 = self.write_json(
            "wrong_cmd_custom.json",
            {"schema_version": 1, "custom_presets": {"quickish": {"command": "check"}}},
        )
        code, _out, err = self.run_cli([
            "scan", "--volume", "E:", "--config", str(path2), "--preset", "quickish",
        ])
        self.assertEqual(code, 2, err)
        self.assertIn("不能用于 scan", err)

    def test_end_to_end_check_with_config_global_options_and_cli_override(self):
        image = self.write_bytes("check_source.img", b"\x00" * (1 << 20))
        cfg = self.write_json(
            "check_run.json",
            {
                "schema_version": 1,
                "options": {
                    "block_size": "256K",
                    "timeout_s": 7.0,
                    "slow_ms": 800,
                    "cooldown_s": 0.1,
                    "retries": 1,
                },
            },
        )
        data_dir = self.case / "check_data"
        code, _out, err = self.run_cli([
            "check", "--image", str(image), "--no-fs", "--yes", "--no-open",
            "--config", str(cfg), "--slow-ms", "999", "--data-dir", str(data_dir),
        ])
        self.assertEqual(code, 0, err)
        con = sqlite3.connect(data_dir / "resilientdisk.db")
        try:
            row = con.execute("select config_json from scans where id=1").fetchone()
        finally:
            con.close()
        stored = json.loads(row[0])
        self.assertEqual(stored["block_size"], 256 << 10)   # 配置 options 生效
        self.assertEqual(stored["timeout_s"], 7.0)
        self.assertEqual(stored["slow_ms"], 999)             # CLI 显式 > 配置 options
        self.assertEqual(stored["cooldown_s"], 0.1)
        self.assertEqual(stored["retries"], 1)
        self.assertEqual(stored["mode"], "check")
        self.assertFalse(stored["rescan_enabled"])
        self.assertFalse(stored["inline_surgical"])
        reports = list((data_dir / "ResilientDisk_Reports").rglob("check-1-report.json"))
        self.assertEqual(len(reports), 1)
        payload = json.loads(reports[0].read_text(encoding="utf-8"))
        self.assertEqual(payload["mode"]["key"], "standard-check")
        self.assertEqual(payload["tool"]["version"], "1.5.0")

    def test_end_to_end_check_with_custom_preset_selected_by_config(self):
        image = self.write_bytes("check_preset_source.img", b"\x00" * (1 << 20))
        cfg = self.write_json(
            "check_preset.json",
            {
                "schema_version": 1,
                "preset": "daily",
                "custom_presets": {
                    "daily": {
                        "label": "日常快检",
                        "command": "check",
                        "extends": "quick-check",
                        "options": {"timeout_s": 6.0, "retries": 1},
                    }
                },
            },
        )
        data_dir = self.case / "check_preset_data"
        code, _out, err = self.run_cli([
            "check", "--image", str(image), "--no-fs", "--yes", "--no-open",
            "--config", str(cfg), "--data-dir", str(data_dir),
        ])
        self.assertEqual(code, 0, err)
        con = sqlite3.connect(data_dir / "resilientdisk.db")
        try:
            row = con.execute("select config_json from scans where id=1").fetchone()
        finally:
            con.close()
        stored = json.loads(row[0])
        self.assertEqual(stored["block_size"], 1 << 20)   # 继承 quick-check
        self.assertEqual(stored["timeout_s"], 6.0)        # custom options
        self.assertEqual(stored["retries"], 1)
        self.assertEqual(stored["slow_ms"], 500)
        self.assertEqual(stored["cooldown_s"], 0.0)
        self.assertEqual(stored["mode"], "check")
        self.assertTrue(stored["check_quick"])

    def test_end_to_end_scan_with_config_and_rescue_custom_preset(self):
        image = self.write_bytes("scan_source.img", b"\x00" * (1 << 20))
        cfg = self.write_json(
            "scan_run.json",
            {
                "schema_version": 1,
                "options": {
                    "block_size": "128K",
                    "timeout_s": 4.0,
                    "slow_ms": 500,
                    "cooldown_s": 0.2,
                    "retries": 1,
                    "rescan_step": "8K",
                    "rescan_timeout_s": 1.5,
                    "rescan_retries": 1,
                },
            },
        )
        data_dir = self.case / "scan_data"
        code, _out, err = self.run_cli([
            "scan", "--image", str(image), "--no-fs", "--yes", "--no-open", "--no-export",
            "--config", str(cfg), "--data-dir", str(data_dir),
        ])
        self.assertEqual(code, 0, err)
        con = sqlite3.connect(data_dir / "resilientdisk.db")
        try:
            row = con.execute("select status, config_json from scans where id=1").fetchone()
        finally:
            con.close()
        self.assertEqual(row[0], "done")
        stored = json.loads(row[1])
        self.assertEqual(stored["block_size"], 128 << 10)
        self.assertEqual(stored["timeout_s"], 4.0)
        self.assertEqual(stored["slow_ms"], 500)
        self.assertEqual(stored["cooldown_s"], 0.2)
        self.assertEqual(stored["retries"], 1)
        self.assertEqual(stored["rescan_step"], 8192)
        self.assertEqual(stored["rescan_timeout_s"], 1.5)
        self.assertEqual(stored["rescan_retries"], 1)

        # 自定义抢救预设（extends gentle-rescue）+ 显式 --make-image 才能满足 final-surgical 要求
        cfg2 = self.write_json(
            "scan_rescue.json",
            {
                "schema_version": 1,
                "preset": "my-scan",
                "custom_presets": {
                    "my-scan": {
                        "command": "scan",
                        "extends": "gentle-rescue",
                        "options": {"block_size": "64K", "timeout_s": 6.0},
                    }
                },
            },
        )
        data_dir2 = self.case / "scan_rescue_data"
        mirror = self.case / "scan_mirror.img"
        code, _out, err = self.run_cli([
            "scan", "--image", str(image), "--no-fs", "--yes", "--no-open", "--no-export",
            "--make-image", str(mirror), "--config", str(cfg2), "--data-dir", str(data_dir2),
        ])
        self.assertEqual(code, 0, err)
        self.assertEqual(mirror.stat().st_size, image.stat().st_size)
        con = sqlite3.connect(data_dir2 / "resilientdisk.db")
        try:
            row = con.execute("select status, config_json from scans where id=1").fetchone()
        finally:
            con.close()
        self.assertEqual(row[0], "done")
        stored = json.loads(row[1])
        self.assertEqual(stored["block_size"], 64 << 10)
        self.assertEqual(stored["timeout_s"], 6.0)
        self.assertEqual(stored["slow_ms"], 1500)
        self.assertEqual(stored["cooldown_s"], 1.5)
        self.assertEqual(stored["retries"], 0)
        self.assertTrue(stored["gentle"])
        self.assertTrue(stored["inline_surgical"])
        self.assertTrue(stored["final_surgical"])
        self.assertEqual(stored["escape_max_step"], 4 << 20)
        self.assertEqual(stored["inline_surgical_pause_every"], 64)

    def test_real_scan_without_config_keeps_defaults_and_invalid_config_never_writes_scan(self):
        image = self.write_bytes("default_source.img", b"\x00" * (1 << 20))
        data_dir = self.case / "default_data"
        code, _out, err = self.run_cli([
            "scan", "--image", str(image), "--no-fs", "--yes", "--no-open", "--no-export",
            "--data-dir", str(data_dir),
        ])
        self.assertEqual(code, 0, err)
        con = sqlite3.connect(data_dir / "resilientdisk.db")
        try:
            stored = json.loads(con.execute("select config_json from scans where id=1").fetchone()[0])
        finally:
            con.close()
        self.assertEqual((stored["block_size"], stored["timeout_s"], stored["retries"], stored["slow_ms"], stored["cooldown_s"]), (1 << 20, 30.0, 3, 300, 0.0))
        self.assertEqual((stored["rescan_step"], stored["rescan_timeout_s"], stored["rescan_retries"]), (4096, 2.0, 0))
        self.assertFalse(stored["gentle"])

        bad = self.write_json("bad_no_write.json", {"schema_version": 1, "options": {"timeout_s": 0}})
        data_dir2 = self.case / "bad_data"
        code, _out, err = self.run_cli([
            "scan", "--image", str(image), "--no-fs", "--yes", "--no-open", "--no-export",
            "--config", str(bad), "--data-dir", str(data_dir2),
        ])
        self.assertEqual(code, 2, err)
        self.assertIn("options.timeout_s", err)
        self.assertFalse(data_dir2.exists())


if __name__ == "__main__":
    unittest.main()
