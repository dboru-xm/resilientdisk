"""V1.3.4 护栏：5 档预设 × 常见覆盖的 effective config golden 快照。

V1.3.4 是面向 V1.4.0 工程易用化重构的最小试点：
* 把“CLI 显式 > 预设 > 内置默认”的字段级合并抽到
  ``config_merge.resolve_effective_config``；
* 本文件锁定 26 个场景（5 档预设 + 核心显式覆盖 + make-image/no-image +
  inline-surgical/final-surgical）的 effective config JSON，后续重构必须逐字段一致；
* CLI ``_scan_config`` / ``_check_config`` 必须与独立解析函数逐字段一致。

快照更新方式（只在确认行为有意变更后）：运行本测试时设置环境变量
``RESILIENTDISK_UPDATE_GOLDEN=1`` 重新写入 golden 文件并复核 diff。
"""

from __future__ import annotations

import argparse
import json
import os
import unittest
from pathlib import Path

from resilientdisk import __version__, cli, config_merge, presets

GOLDEN_PATH = Path(__file__).resolve().parent / "golden" / "effective_config_v134.json"

CORE_OVERRIDES = [
    "--block-size", "128K",
    "--timeout", "7.5",
    "--slow-ms", "777",
    "--cooldown", "0.25",
    "--retries", "2",
]

BASE_CASES = ("base", "explicit_core", "image_on", "explicit_plus_image")
SCAN_ONLY_CASES = ("no_image_cancel", "inline_final_toggle")


def image_on_args(command: str) -> list[str]:
    if command == "check":
        return ["--create-image", "rescue_on.img"]
    return ["--make-image", "rescue_on.img"]


def build_scenarios() -> list[dict]:
    """用 presets 的正式 CLI 参数生成 5 档预设的场景矩阵。"""
    scenarios: list[dict] = []
    for preset in presets.MODE_PRESETS:
        command = preset.command
        image = "rescue.img" if preset.image_default else None
        base = preset.to_cli_args("E:", image_path=image)
        cases = {
            "base": base,
            "explicit_core": base + CORE_OVERRIDES,
            "image_on": base + image_on_args(command),
            "explicit_plus_image": base + image_on_args(command) + CORE_OVERRIDES,
        }
        if command == "scan":
            cases["no_image_cancel"] = base + [
                "--make-image", "rescue_cancel.img", "--no-image",
            ]
            cases["inline_final_toggle"] = base + [
                "--make-image", "rescue_if.img",
                "--inline-surgical", "--final-surgical",
            ]
        for case, argv in cases.items():
            scenarios.append({
                "case": case,
                "preset": preset.key,
                "argv": argv,
            })
    return scenarios


class TestEffectiveConfigGolden(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.golden = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
        cls.scenarios = build_scenarios()

    def _actual_entries(self) -> list[dict]:
        entries = []
        for scenario in self.scenarios:
            parsed = cli.build_parser().parse_args(scenario["argv"])
            entries.append({
                "case": scenario["case"],
                "preset": scenario["preset"],
                "argv": scenario["argv"],
                "effective": config_merge.resolve_effective_config(parsed).to_dict(),
            })
        return entries

    def test_golden_effective_config_snapshot_all_presets_and_overrides(self):
        golden = self.golden
        self.assertEqual(golden["schema"], "resilientdisk.effective_config.v1")
        self.assertEqual(golden["tool_version"], "1.3.4")
        self.assertEqual(golden["scenario_count"], 26)
        self.assertEqual(len(golden["entries"]), golden["scenario_count"])

        scenarios = self.scenarios
        self.assertEqual(len(scenarios), golden["scenario_count"])
        self.assertEqual(
            [(s["preset"], s["case"]) for s in scenarios],
            [(e["preset"], e["case"]) for e in golden["entries"]],
        )
        # 5 档预设全部覆盖；check 预设 4 个基础场景，scan 预设再加 2 个镜像/回收开关场景。
        preset_keys = {s["preset"] for s in scenarios}
        self.assertEqual(preset_keys, {p.key for p in presets.MODE_PRESETS})
        counts = {key: sum(1 for s in scenarios if s["preset"] == key) for key in preset_keys}
        check_keys = {p.key for p in presets.MODE_PRESETS if p.is_check}
        for key in preset_keys:
            self.assertEqual(counts[key], 6 if key not in check_keys else 4, key)

        actual_entries = self._actual_entries()
        if os.environ.get("RESILIENTDISK_UPDATE_GOLDEN") == "1":
            payload = {
                "schema": golden["schema"],
                "tool_version": golden["tool_version"],
                "scenario_count": len(actual_entries),
                "entries": actual_entries,
            }
            GOLDEN_PATH.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )
            self.skipTest("已按 RESILIENTDISK_UPDATE_GOLDEN=1 重写 golden 快照")
        for actual, expected in zip(actual_entries, golden["entries"]):
            with self.subTest(preset=actual["preset"], case=actual["case"]):
                self.assertEqual(actual["argv"], expected["argv"])
                self.assertEqual(actual["effective"], expected["effective"])

    def test_cli_wrappers_match_resolver_field_by_field(self):
        for scenario in self.scenarios:
            with self.subTest(preset=scenario["preset"], case=scenario["case"]):
                parsed = cli.build_parser().parse_args(scenario["argv"])
                resolved = config_merge.resolve_effective_config(parsed).config.to_dict()
                if scenario["preset"].startswith(("quick-check", "standard-check")):
                    wrapper = cli._check_config(parsed).to_dict()
                else:
                    wrapper = cli._scan_config(parsed).to_dict()
                self.assertEqual(list(wrapper.keys()), list(resolved.keys()))
                self.assertEqual(wrapper, resolved)

    def test_explicit_overrides_beat_preset_and_image_defaults(self):
        parser = cli.build_parser()
        # 1) 温柔抢救预设有 --make-image 默认（512K/3s/0 retry/1.5s/1500ms/4M），
        #    显式参数必须逐项覆盖。
        argv = presets.GENTLE_RESCUE.to_cli_args("E:", image_path="rescue.img") + CORE_OVERRIDES
        parsed = parser.parse_args(argv)
        explicit = config_merge.resolve_effective_config(parsed)
        config = explicit.config
        self.assertEqual(config.block_size, 128 << 10)
        self.assertEqual(config.timeout_s, 7.5)
        self.assertEqual(config.slow_ms, 777)
        self.assertEqual(config.cooldown_s, 0.25)
        self.assertEqual(config.retries, 2)
        self.assertTrue(config.gentle)
        self.assertTrue(config.inline_surgical)
        self.assertTrue(explicit.final_surgical)
        self.assertTrue(explicit.image_enabled)
        self.assertEqual(explicit.image_path, "rescue.img")

        # 2) --make-image 默认启用抢救参数；--no-image 同给时取消镜像并回到普通默认。
        image_args = ["scan", "--image", "x.img", "--make-image", "rescue.img"]
        with_image = config_merge.resolve_effective_config(parser.parse_args(image_args))
        self.assertTrue(with_image.image_enabled)
        self.assertEqual(with_image.config.block_size, 512 << 10)
        self.assertEqual(with_image.config.timeout_s, 3.0)
        self.assertEqual(with_image.config.retries, 0)
        self.assertEqual(with_image.config.slow_ms, 1500)
        self.assertEqual(with_image.config.cooldown_s, 1.5)
        self.assertTrue(with_image.config.gentle)
        self.assertEqual(with_image.config.escape_max_step, 4 << 20)

        cancel = config_merge.resolve_effective_config(
            parser.parse_args(image_args + ["--no-image"])
        )
        self.assertFalse(cancel.image_enabled)
        self.assertEqual(cancel.config.block_size, 1 << 20)
        self.assertEqual(cancel.config.timeout_s, 30.0)
        self.assertEqual(cancel.config.retries, 3)
        self.assertEqual(cancel.config.slow_ms, 300)
        self.assertEqual(cancel.config.cooldown_s, 0.0)
        self.assertFalse(cancel.config.gentle)
        self.assertEqual(cancel.config.escape_max_step, 32 << 20)

        # 3) check 快速预设（1M/500ms）同样服从显式覆盖与固定单遍开关。
        check = config_merge.resolve_effective_config(
            parser.parse_args([
                "check", "E:", "--quick",
                "--block-size", "256K", "--timeout", "4.5",
                "--slow-ms", "321", "--cooldown", "0.1", "--retries", "1",
            ]),
            command="check",
        )
        self.assertEqual(check.command, "check")
        self.assertEqual(check.config.block_size, 256 << 10)
        self.assertEqual(check.config.timeout_s, 4.5)
        self.assertEqual(check.config.slow_ms, 321)
        self.assertEqual(check.config.cooldown_s, 0.1)
        self.assertEqual(check.config.retries, 1)
        self.assertFalse(check.config.rescan_enabled)
        self.assertFalse(check.config.inline_surgical)
        self.assertFalse(check.final_surgical)

    def test_command_inference_and_unknown_command(self):
        parser = cli.build_parser()
        check = config_merge.resolve_effective_config(parser.parse_args(["check", "E:"]))
        scan = config_merge.resolve_effective_config(parser.parse_args(["scan", "--image", "x.img"]))
        self.assertEqual(check.command, "check")
        self.assertEqual(scan.command, "scan")
        with self.assertRaises(ValueError):
            config_merge.resolve_effective_config(argparse.Namespace(), command="verify")


if __name__ == "__main__":
    unittest.main()
