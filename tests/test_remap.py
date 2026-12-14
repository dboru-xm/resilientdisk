"""V1.1.0 任务 3 回归：盘符漂移（E: → F:）自动纠正。"""

from __future__ import annotations

import contextlib
import io
import json
import unittest
from types import SimpleNamespace
from unittest import mock

from resilientdisk import cli
from resilientdisk.readers import BlockReader
from resilientdisk.remap import (
    RemapResult,
    VolumeIdentity,
    apply_to_scan,
    find_match,
    resolve,
)
from resilientdisk.scan import ScanConfig, build_plan
from resilientdisk.store import Store
from resilientdisk.util import IntervalSet

from helpers import work_dir

SIZE = 1 << 20


def fresh_store(name: str) -> Store:
    path = work_dir("remap") / f"{name}.db"
    for suffix in ("", "-wal", "-shm"):
        candidate = path.with_name(path.name + suffix)
        if candidate.exists():
            candidate.unlink()
    return Store(path)


def identity(letter: str, **kwargs) -> VolumeIdentity:
    data = dict(
        disk_instance="",
        usb_instance="",
        label="AIGO",
        filesystem="FAT32",
        total_bytes=16 << 30,
        serial=0,
    )
    data.update(kwargs)
    return VolumeIdentity(letter=letter, path=f"\\\\.\\{letter}:", **data)


class TestFindMatch(unittest.TestCase):
    def test_matches_disk_instance(self):
        binding = {
            "disk_instance": "USBSTOR\\DISK&VEN_AIGO&PROD_R3366\\0123456789AB",
            "total_bytes": 16 << 30,
        }
        result = find_match(
            binding,
            [
                identity("C", disk_instance="SCSI\\DISK&VEN_NVME"),
                identity(
                    "F",
                    disk_instance="USBSTOR\\DISK&VEN_AIGO&PROD_R3366\\0123456789AB",
                ),
            ],
            old_letter="E",
        )
        self.assertTrue(result.found)
        self.assertEqual(result.letter, "F")
        self.assertEqual(result.method, "disk_instance")

    def test_matches_usb_instance_for_uasp(self):
        binding = {"usb_instance": "USB\\VID_1234&PID_5678\\SERIAL"}
        result = find_match(
            binding,
            [
                identity("F", disk_instance="SCSI\\DISK", usb_instance="USB\\VID_1234&PID_5678\\SERIAL"),
            ],
            old_letter="E",
        )
        self.assertTrue(result.found)
        self.assertEqual(result.method, "usb_instance")

    def test_matches_volume_serial(self):
        binding = {"volume_serial": 0x1234ABCD}
        result = find_match(
            binding,
            [identity("G", serial=0x1234ABCD), identity("H", serial=99)],
            old_letter="E",
        )
        self.assertTrue(result.found)
        self.assertEqual(result.letter, "G")
        self.assertEqual(result.method, "volume_serial")

    def test_matches_unique_volume_signature(self):
        binding = {"label": "AIGO", "filesystem": "FAT32", "total_bytes": 16 << 30}
        result = find_match(
            binding,
            [identity("F", label="AIGO"), identity("G", label="OTHER")],
            old_letter="E",
        )
        self.assertTrue(result.found)
        self.assertEqual(result.letter, "F")
        self.assertEqual(result.method, "volume_signature")

    def test_ambiguous_match_is_refused(self):
        binding = {"disk_instance": "USBSTOR\\DISK&VEN_AIGO\\SAME"}
        result = find_match(
            binding,
            [identity("F", disk_instance="USBSTOR\\DISK&VEN_AIGO\\SAME"),
             identity("G", disk_instance="USBSTOR\\DISK&VEN_AIGO\\SAME")],
            old_letter="E",
        )
        self.assertFalse(result.found)
        self.assertIn("拒绝", result.reason)
        self.assertEqual(sorted(result.candidates), ["F", "G"])

    def test_old_letter_is_excluded(self):
        binding = {"disk_instance": "USBSTOR\\DISK"}
        result = find_match(
            binding,
            [identity("E", disk_instance="USBSTOR\\DISK")],
            old_letter="E",
        )
        self.assertFalse(result.found)

    def test_no_identity_information(self):
        result = find_match({}, [identity("F")], old_letter="E")
        self.assertFalse(result.found)
        self.assertIn("bind", result.reason)


class TestResolveAndApply(unittest.TestCase):
    def setUp(self):
        self.store = fresh_store("resolve")
        self.store.save_device_binding(
            volume="E",
            disk_instance="USBSTOR\\DISK&VEN_AIGO\\SERIAL123",
            usb_instance="USB\\VID_1&PID_2\\SERIAL123",
            label="AIGO",
            filesystem="FAT32",
            total_bytes=16 << 30,
            volume_serial=0xAABBCCDD,
        )
        self.scan_id = self.store.create_scan("\\\\.\\E:", "volume", total_bytes=SIZE)

    def tearDown(self):
        self.store.close()

    def test_resolve_uses_binding_and_skips_old_letter(self):
        pool = [
            identity("E", disk_instance="USBSTOR\\DISK&VEN_AIGO\\SERIAL123"),
            identity("F", disk_instance="USBSTOR\\DISK&VEN_AIGO\\SERIAL123"),
        ]
        result = resolve(self.store, "\\\\.\\E:", identities=pool)
        self.assertTrue(result.found)
        self.assertEqual(result.letter, "F")
        self.assertEqual(result.old_letter, "E")

    def test_resolve_without_binding_reports_reason(self):
        result = resolve(self.store, "\\\\.\\Z:", identities=[])
        self.assertFalse(result.found)
        self.assertIn("没有 Z", result.reason)

    def test_apply_updates_scan_target_and_config(self):
        result = RemapResult(found=True, letter="F", path="\\\\.\\F:", method="disk_instance")
        path = apply_to_scan(self.store, self.scan_id, result)
        self.assertEqual(path, "\\\\.\\F:")
        row = self.store.get_scan(self.scan_id)
        self.assertEqual(row["target"], "\\\\.\\F:")
        config = json.loads(row["config_json"])
        self.assertEqual(config["raw_target"], "\\\\.\\F:")


class TestCliRemapIntegration(unittest.TestCase):
    def test_reopen_after_remap_updates_db(self):
        store = fresh_store("cli")
        store.save_device_binding(volume="E", disk_instance="USBSTOR\\DISK")
        scan_id = store.create_scan("\\\\.\\E:", "volume", total_bytes=SIZE)
        reader = mock.Mock(spec=BlockReader)

        def fake_identities(*args, **kwargs):
            return [
                VolumeIdentity(
                    letter="F", path="\\\\.\\F:", disk_instance="USBSTOR\\DISK",
                    total_bytes=SIZE,
                )
            ]

        with mock.patch("resilientdisk.remap.volume_identities", side_effect=fake_identities), \
             mock.patch.object(cli, "_reopen_with_grace", return_value=reader):
            got, path, result = cli._reopen_after_remap(
                "\\\\.\\E:", "volume", 0, SIZE, 5.0, store=store, scan_id=scan_id
            )
        self.assertIs(got, reader)
        self.assertEqual(path, "\\\\.\\F:")
        self.assertTrue(result.found)
        self.assertEqual(store.get_scan(scan_id)["target"], "\\\\.\\F:")
        store.close()

    def test_wait_for_device_remaps_when_old_letter_fails(self):
        reader = mock.Mock(spec=BlockReader)
        result = RemapResult(found=True, letter="F", path="\\\\.\\F:", method="disk_instance")
        seen = []
        with mock.patch.object(cli, "_can_prompt", return_value=True), \
             mock.patch.object(cli, "_device_lost_prompt", return_value=True), \
             mock.patch.object(cli, "reopen_reader", side_effect=[OSError(2, "not found")]), \
             mock.patch.object(cli, "_reopen_after_remap", return_value=(reader, "\\\\.\\F:", result)), \
             contextlib.redirect_stderr(io.StringIO()):
            got = cli._wait_for_device(
                SimpleNamespace(timeout=5, manual_wait=0, mountvol_scrub=False),
                "\\\\.\\E:", "volume", 0, SIZE,
                store=mock.Mock(), on_target_changed=seen.append,
            )
        self.assertIs(got, reader)
        self.assertEqual(seen, ["\\\\.\\F:"])

    def test_image_target_never_remapped(self):
        got, path, result = cli._reopen_after_remap(
            "x.img", "image", 0, SIZE, 5.0, store=mock.Mock()
        )
        self.assertIsNone(got)
        self.assertEqual(path, "x.img")
        self.assertIsNone(result)

    def test_resume_recovers_after_remap(self):
        directory = work_dir("remap")
        db = directory / "resume.db"
        for suffix in ("", "-wal", "-shm"):
            candidate = type(db)(str(db) + suffix)
            if candidate.exists():
                candidate.unlink()
        store = Store(db)
        config = ScanConfig(block_size=SIZE, retries=0, retry_delay_s=0, checkpoint_s=0)
        plan = build_plan(None, IntervalSet(), SIZE, config)
        scan_id = store.create_scan(
            "\\\\.\\E:", "volume", total_bytes=SIZE,
            config=dict(config.to_dict(), base=0, size=SIZE, timeout_s=5.0),
        )
        store.save_plan(scan_id, plan.to_rows())
        store.save_device_binding(volume="E", disk_instance="USBSTOR\\DISK")
        store.close()

        class ZeroReader(BlockReader):
            size = SIZE
            sector_size = 512
            label = "\\\\.\\F:"

            def read_at(self, offset, length, timeout_s=None):
                return b"\x00" * int(length)

        reader = ZeroReader()
        result = RemapResult(found=True, letter="F", path="\\\\.\\F:", method="disk_instance")
        args = cli.build_parser().parse_args(
            ["resume", str(scan_id), "--db", str(db), "--no-export", "--no-open", "--no-image"]
        )
        with mock.patch.object(cli, "reopen_target", side_effect=OSError(2, "not found")), \
             mock.patch.object(cli, "_reopen_after_remap", return_value=(reader, "\\\\.\\F:", result)), \
             mock.patch.object(cli, "_capture_binding_if_needed", return_value=None), \
             contextlib.redirect_stderr(io.StringIO()):
            code = cli.cmd_resume(args)
        self.assertEqual(code, 0)
        check = Store(db)
        self.assertEqual(check.get_scan(scan_id)["status"], "done")
        check.close()


if __name__ == "__main__":
    unittest.main()
