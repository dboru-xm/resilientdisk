import contextlib
import io
import unittest
from pathlib import Path
from unittest import mock

import resilientdisk.cli as cli
from resilientdisk.paths import PathResolver
from helpers import work_dir


VOLUMES = [
    {
        "letter": "C",
        "root": "C:\\",
        "filesystem": "NTFS",
        "total_bytes": 314 * (1 << 30),
        "label": "Windows",
        "drive_type": "固定",
    },
    {
        "letter": "G",
        "root": "G:\\",
        "filesystem": "exFAT",
        "total_bytes": 115 * (1 << 30),
        "label": "KINGSTON",
        "drive_type": "可移动",
    },
]


def run_wizard(inputs, admin=True, volumes=None, main_side_effect=None):
    """执行向导并返回 (退出码, stdout, mock_main)。"""
    out = io.StringIO()
    with mock.patch.object(cli.winio, "IS_WINDOWS", True), \
         mock.patch.object(cli.winio, "is_admin", return_value=admin), \
         mock.patch.object(cli.winio, "list_volumes", return_value=volumes or VOLUMES), \
         mock.patch("builtins.input", side_effect=inputs), \
         mock.patch.object(cli, "main", side_effect=main_side_effect) as main_mock, \
         contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        code = cli.cmd_wizard()
    return code, out.getvalue(), main_mock


class TestWizard(unittest.TestCase):
    def test_scan_args_for_modes(self):
        volume = {"letter": "G"}
        self.assertEqual(
            cli._scan_args_for(volume, 1),
            ["scan", "--volume", "G", "--yes", "--plan-only"],
        )
        self.assertEqual(cli._scan_args_for(volume, 2), ["scan", "--volume", "G", "--yes"])
        self.assertEqual(
            cli._scan_args_for(volume, 3),
            ["scan", "--volume", "G", "--yes", "--block-size", "64K", "--timeout", "10"],
        )
        rescue = cli._scan_args_for(volume, 4, "E:\\rescue.img")
        self.assertIn("--make-image", rescue)
        self.assertIn("E:\\rescue.img", rescue)
        self.assertIn("--gentle", rescue)
        self.assertIn("512K", rescue)
        self.assertEqual(rescue[rescue.index("--timeout") + 1], "3")
        self.assertEqual(rescue[rescue.index("--retries") + 1], "0")
        self.assertEqual(rescue[rescue.index("--escape-after") + 1], "2")
        self.assertEqual(rescue[rescue.index("--escape-max-step") + 1], "4M")
        self.assertEqual(rescue[rescue.index("--cooldown") + 1], "1.5")

    def test_rescue_prompt_and_default_path(self):
        with mock.patch.object(cli, "_timestamp", return_value="20261209_120000"), \
             mock.patch("builtins.input", return_value="") as keyboard:
            path = cli._ask_image_path()
        keyboard.assert_called_once_with(
            "请输入镜像保存路径（如 D:\\rescue\\disk.img，直接回车使用默认数据目录）: "
        )
        self.assertEqual(
            path,
            str(PathResolver.from_environment().default_image_path("20261209_120000")),
        )

    def test_rescue_path_without_extension_gets_img(self):
        with mock.patch("builtins.input", return_value=r"D:\rescue\disk"):
            path = cli._ask_image_path()
        self.assertEqual(path, r"D:\rescue\disk.img")

    def test_rescue_refuses_source_drive_and_reprompts(self):
        with mock.patch.object(cli, "_timestamp", return_value="20261209_120000"), \
             mock.patch("builtins.input", side_effect=[r"H:\bad.img", r"D:\good.img"]) as keyboard:
            path = cli._ask_image_path("H")
        self.assertEqual(path, r"D:\good.img")
        self.assertEqual(keyboard.call_count, 2)
        self.assertEqual(
            keyboard.call_args_list[0].args[0],
            "请输入镜像保存路径（如 D:\\rescue\\disk.img，直接回车使用默认数据目录）: ",
        )

    def test_rescue_no_safe_default_when_cwd_and_home_on_source(self):
        with mock.patch.object(cli, "_timestamp", return_value="20261209_120000"), \
             mock.patch.object(cli.Path, "home", return_value=Path(r"D:\fakehome")), \
             mock.patch("builtins.input", side_effect=["", r"C:\good.img"]):
            path = cli._ask_image_path("D")
        self.assertEqual(path, r"C:\good.img")

    def test_rescue_args_are_valid_cli_arguments(self):
        argv = cli._scan_args_for({"letter": "G"}, 4, "E:\\rescue.img")
        parsed = cli.build_parser().parse_args(argv)
        self.assertEqual(parsed.make_image, "E:\\rescue.img")
        self.assertEqual(parsed.block_size, "512K")
        self.assertEqual(parsed.timeout, 3.0)
        self.assertEqual(parsed.retries, 0)
        self.assertEqual(parsed.escape_after, 2)
        self.assertEqual(parsed.escape_max_step, "4M")
        self.assertTrue(parsed.gentle)
        self.assertEqual(parsed.cooldown, 1.5)
        self.assertEqual(parsed.func, cli.cmd_scan)

    def test_volume_line(self):
        line = cli._volume_line(0, VOLUMES[0])
        self.assertIn("[0]", line)
        self.assertIn("C:\\", line)
        self.assertIn("NTFS", line)

    def test_mode3_scan_then_visualize(self):
        def fake_main(argv):
            if argv[0] == "scan":
                cli._LAST_SCAN_ID = 42
            return 0

        code, stdout, main_mock = run_wizard(
            ["G", "3", "y"], main_side_effect=fake_main
        )
        self.assertEqual(code, 0)
        calls = [call.args[0] for call in main_mock.call_args_list]
        self.assertEqual(
            calls[0],
            ["scan", "--volume", "G", "--yes", "--block-size", "64K", "--timeout", "10"],
        )
        self.assertEqual(calls[1], ["visualize", "42", "--no-open"])
        self.assertIn("极端保守", stdout)

    def test_quick_preview_does_not_visualize(self):
        def fake_main(argv):
            return 0

        code, stdout, main_mock = run_wizard(["1", "1", "y"], main_side_effect=fake_main)
        self.assertEqual(code, 0)
        calls = [call.args[0] for call in main_mock.call_args_list]
        self.assertEqual(calls, [["scan", "--volume", "G", "--yes", "--plan-only"]])
        self.assertIn("预演完成", stdout)

    def test_rescue_mode_builds_make_image_args(self):
        target = work_dir("wizard") / "rescue.img"

        def fake_main(argv):
            if argv[0] == "scan":
                cli._LAST_SCAN_ID = 77
            return 0

        code, stdout, main_mock = run_wizard(
            ["G", "4", str(target), "y"], main_side_effect=fake_main
        )
        self.assertEqual(code, 0)
        calls = [call.args[0] for call in main_mock.call_args_list]
        self.assertEqual(calls[0][0], "scan")
        self.assertIn("--make-image", calls[0])
        self.assertIn(str(target), calls[0])
        self.assertEqual(calls[1], ["visualize", "77", "--no-open"])
        self.assertIn("极限温柔抢救模式", stdout)

    def test_rescue_mode_default_image_path(self):
        expected = str(
            PathResolver.from_environment().default_image_path("20261209_120000")
        )

        def fake_main(argv):
            if argv[0] == "scan":
                cli._LAST_SCAN_ID = 78
            return 0

        with mock.patch.object(cli, "_timestamp", return_value="20261209_120000"):
            code, stdout, main_mock = run_wizard(
                ["G", "4", "", "y"], main_side_effect=fake_main
            )
        self.assertEqual(code, 0)
        calls = [call.args[0] for call in main_mock.call_args_list]
        image_args = calls[0]
        self.assertIn("--make-image", image_args)
        self.assertEqual(image_args[image_args.index("--make-image") + 1], expected)
        self.assertIn(expected, stdout)

    def test_not_admin_aborts_with_friendly_message(self):
        code, stdout, main_mock = run_wizard(["1", "2"], admin=False)
        self.assertEqual(code, 2)
        main_mock.assert_not_called()
        self.assertIn("管理员", stdout)
        self.assertIn("以管理员身份运行", stdout)

    def test_permission_error_is_caught(self):
        def deny(_argv):
            raise PermissionError("拒绝访问")

        code, stdout, _main = run_wizard(["1", "2", "y"], main_side_effect=deny)
        self.assertEqual(code, 2)
        self.assertIn("权限不足", stdout)

    def test_eof_exits_cleanly(self):
        with mock.patch.object(cli.winio, "IS_WINDOWS", True), \
             mock.patch.object(cli.winio, "list_volumes", return_value=VOLUMES), \
             mock.patch("builtins.input", side_effect=EOFError), \
             contextlib.redirect_stdout(io.StringIO()) as out:
            code = cli.cmd_wizard()
        self.assertEqual(code, 2)
        self.assertIn("输入已结束", out.getvalue())

    def test_main_without_args_calls_gui(self):
        # V1.3.0：无参数默认 GUI；原文本向导保留为 `resilientdisk wizard`。
        with mock.patch.object(cli, "cmd_gui", return_value=0) as gui:
            self.assertEqual(cli.main([]), 0)
        gui.assert_called_once()


if __name__ == "__main__":
    unittest.main()
