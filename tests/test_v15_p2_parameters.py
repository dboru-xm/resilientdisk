"""P2（V1.5 候选）：ParameterSpec 参数目录与单一来源守卫。"""

from __future__ import annotations

import argparse
import dataclasses
import unittest
from pathlib import Path

from resilientdisk import parameters, presets
from resilientdisk.cli_parser import build_parser
from resilientdisk.scan import ScanConfig


REPO_ROOT = Path(__file__).resolve().parents[1]


def _subparser_choices(parser: argparse.ArgumentParser) -> dict[str, argparse.ArgumentParser]:
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return dict(action.choices)
    raise AssertionError("找不到子命令解析器")


class TestParameterCatalog(unittest.TestCase):
    def test_spec_shape_names_unique_and_exposure_flags(self):
        names = [spec.name for spec in parameters.PARAMETERS]
        self.assertEqual(len(names), len(set(names)))
        self.assertGreaterEqual(len(names), 33)
        self.assertEqual(parameters.PARAMETERS_BY_NAME, {spec.name: spec for spec in parameters.PARAMETERS})
        for spec in parameters.PARAMETERS:
            with self.subTest(name=spec.name):
                self.assertIsInstance(spec, parameters.ParameterSpec)
                self.assertIn(spec.type, {"int", "float", "size", "bool"})
                self.assertIn(spec.exposure, {"config", "cli-only", "fixed"})
                self.assertIn(spec.risk_level, {"low", "medium", "high", "invariant"})
                self.assertEqual(spec.externalizable, spec.exposure == "config")
                self.assertTrue(set(spec.commands) <= {"scan", "check"})
                self.assertIsInstance(spec.range, str)
                self.assertIsInstance(spec.default, (int, float, bool))
                if spec.externalizable:
                    self.assertEqual(spec.risk_level, "low")
                    self.assertTrue(spec.cli_flags)
                    self.assertTrue(spec.commands)
                if spec.exposure == "fixed":
                    self.assertEqual(spec.risk_level, "invariant")
                    self.assertEqual(spec.commands, frozenset())
                    self.assertEqual(spec.cli_flags, ())

    def test_config_whitelist_is_exactly_the_confirmed_eight_numeric_params(self):
        self.assertEqual(
            parameters.CONFIG_PARAMETER_NAMES,
            (
                "block_size",
                "timeout_s",
                "retries",
                "slow_ms",
                "cooldown_s",
                "rescan_step",
                "rescan_timeout_s",
                "rescan_retries",
            ),
        )
        self.assertEqual(
            tuple(spec.name for spec in parameters.EXTERNALIZABLE_PARAMETERS),
            parameters.CONFIG_PARAMETER_NAMES,
        )
        # 本轮确认不开放路径/布尔参数；allow_large 等安全护栏绝不在白名单内。
        for forbidden in (
            "lost_after", "reset_fail_limit", "manual_wait",
            "escape_after", "escape_step", "escape_max_step", "probe_size",
            "probe_timeout_s", "forced_escape_step", "inline_surgical",
            "inline_surgical_step", "inline_surgical_max_bytes",
            "inline_surgical_escape_after", "inline_surgical_fail_stop",
            "inline_surgical_pause_every", "inline_surgical_pause_seconds",
            "final_surgical", "final_surgical_pause_every", "final_surgical_pause_seconds",
            "allow_large", "overwrite_image", "gentle", "auto_reset",
            "mountvol_reset", "mountvol_scrub", "no_fs", "no_open", "max_bytes",
            "rate_bps", "retry_delay_s",
        ):
            with self.subTest(forbidden=forbidden):
                spec = parameters.PARAMETERS_BY_NAME[forbidden]
                self.assertFalse(spec.externalizable)
                self.assertEqual(spec.exposure, "cli-only")
        # health_min_interval_s 在交接文档里被列为护栏；核对现有参数后确认它当前没有 CLI 参数，
        # 因此目录按事实归为"硬编码不变量"（配置出现同样退出 2，而不是误导用户"用 CLI"）。
        for fixed in ("checkpoint_s", "health_min_interval_s"):
            spec = parameters.PARAMETERS_BY_NAME[fixed]
            self.assertEqual(spec.exposure, "fixed")
            self.assertFalse(spec.externalizable)
            self.assertEqual(spec.cli_flags, ())

    def test_every_scanconfig_field_is_in_catalog_with_same_default(self):
        for field in dataclasses.fields(ScanConfig):
            with self.subTest(field=field.name):
                self.assertIn(field.name, parameters.PARAMETERS_BY_NAME)
                spec = parameters.PARAMETERS_BY_NAME[field.name]
                self.assertEqual(spec.default, field.default)
                self.assertIs(type(spec.default), type(field.default))

    def test_cli_parser_flags_and_dests_match_catalog(self):
        parser = build_parser()
        choices = _subparser_choices(parser)
        # 有 CLI 参数的护栏：目录中的每个 flag 都真实存在于对应子命令解析器且 dest 一致。
        for spec in parameters.PARAMETERS:
            if not spec.cli_flags:
                continue
            for command in spec.commands:
                with self.subTest(name=spec.name, command=command):
                    sub = choices[command]
                    for flag in spec.cli_flags:
                        matching = [a for a in sub._actions if flag in a.option_strings]
                        self.assertTrue(matching, f"{command} 缺少 {flag}")
                        action = matching[0]
                        self.assertEqual(action.dest, spec.cli_dest, f"{flag} 的 dest 与目录不一致")
        # 无 CLI 参数的硬编码不变量：scan/check 解析器里确实没有对应选项/dest（只修文档不改逻辑）。
        for name in ("checkpoint_s", "health_min_interval_s"):
            spec = parameters.PARAMETERS_BY_NAME[name]
            self.assertEqual(spec.exposure, "fixed")
            self.assertEqual(spec.cli_flags, ())
            for command, sub in choices.items():
                with self.subTest(name=name, command=command):
                    self.assertNotIn(name, {action.dest for action in sub._actions})
                    for action in sub._actions:
                        for option in action.option_strings:
                            self.assertNotIn(name.replace("_", "-"), option)

    def test_configurable_cli_defaults_are_none_sentinels(self):
        choices = _subparser_choices(build_parser())
        expected_dest = {
            "block_size": "block_size",
            "timeout_s": "timeout",
            "slow_ms": "slow_ms",
            "cooldown_s": "cooldown",
            "retries": "retries",
            "rescan_step": "rescan_step",
            "rescan_timeout_s": "rescan_timeout",
            "rescan_retries": "rescan_retries",
        }
        for name in parameters.CONFIG_PARAMETER_NAMES:
            spec = parameters.PARAMETERS_BY_NAME[name]
            self.assertEqual(spec.cli_dest, expected_dest[name])
            for command in spec.commands:
                with self.subTest(name=name, command=command):
                    action = [a for a in choices[command]._actions if a.dest == spec.cli_dest][0]
                    # None 哨兵：用于检测"CLI 是否显式给出"；实际默认由 config_merge 恢复。
                    self.assertIsNone(action.default)

    def test_official_presets_stay_five_and_values_are_within_catalog_ranges(self):
        self.assertEqual(
            [p.key for p in presets.MODE_PRESETS],
            ["quick-check", "standard-check", "conservative-scan", "gentle-rescue", "very-slow-rescue"],
        )
        for preset in presets.MODE_PRESETS:
            with self.subTest(preset=preset.key):
                self.assertIn(preset.command, {"scan", "check"})
                for field_name in ("block_size", "timeout_s", "slow_ms", "cooldown_s", "retries"):
                    spec = parameters.PARAMETERS_BY_NAME[field_name]
                    self.assertIn(preset.command, spec.commands)
                    self.assertEqual(
                        parameters.normalize_config_value(spec, getattr(preset, field_name)),
                        getattr(preset, field_name),
                    )

    def test_parameters_document_is_generated_from_catalog(self):
        doc_path = REPO_ROOT / "docs" / "PARAMETERS.md"
        self.assertTrue(doc_path.exists())
        self.assertEqual(
            doc_path.read_text(encoding="utf-8").replace("\r\n", "\n").rstrip("\n"),
            parameters.render_markdown().rstrip("\n"),
        )

    def test_normalize_config_value_accepts_size_forms_and_rejects_bad_types(self):
        spec = parameters.PARAMETERS_BY_NAME["block_size"]
        self.assertEqual(parameters.normalize_config_value(spec, "256K"), 256 << 10)
        self.assertEqual(parameters.normalize_config_value(spec, 4096), 4096)
        self.assertEqual(parameters.normalize_config_value(spec, "1.5M"), int(1.5 * (1 << 20)))
        for bad in (True, 1.5, None, [], {}, "", "12Z", 0, -1, "128M", 64 << 20 | 1):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    parameters.normalize_config_value(spec, bad)
        float_spec = parameters.PARAMETERS_BY_NAME["timeout_s"]
        self.assertEqual(parameters.normalize_config_value(float_spec, 5), 5.0)
        self.assertIsInstance(parameters.normalize_config_value(float_spec, 5), float)
        for bad in (True, "5", float("nan"), float("inf"), 0, -1):
            with self.subTest(float_bad=bad):
                with self.assertRaises(ValueError):
                    parameters.normalize_config_value(float_spec, bad)


if __name__ == "__main__":
    unittest.main()
