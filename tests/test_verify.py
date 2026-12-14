"""V1.2.0 任务 2/3 回归：verify 镜像自检与三类找回统计口径。"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import unittest
from pathlib import Path
from unittest import mock

from resilientdisk import cli, eventlog, report, verify, viz, winio
from resilientdisk.store import Store
from resilientdisk.synth import build_fat32_image, build_ntfs_image

from helpers import work_dir


def fresh_store(name: str) -> Store:
    path = work_dir("verify_v120") / f"{name}.db"
    for suffix in ("", "-wal", "-shm"):
        candidate = path.with_name(path.name + suffix)
        if candidate.exists():
            candidate.unlink()
    return Store(path)


class TestVerify(unittest.TestCase):
    def setUp(self):
        self.dir = work_dir("verify_v120")
        self.store = fresh_store(self.id().rsplit(".", 1)[-1])

    def tearDown(self):
        self.store.close()

    def _pattern_scan(self, name: str, size: int, fill: bytes = b"\xAB") -> tuple[int, Path]:
        image = self.dir / f"{name}.img"
        image.write_bytes(fill * size)
        scan_id = self.store.create_scan(
            "\\\\.\\E:", "volume", total_bytes=size, fs_type=""
        )
        return scan_id, image

    def test_sha256_matches_hashlib(self):
        path = self.dir / "sha.bin"
        payload = bytes(range(256)) * 400
        path.write_bytes(payload)
        self.assertEqual(
            verify.compute_sha256(path), hashlib.sha256(payload).hexdigest()
        )
        self.assertEqual(verify.sha256_file(path), hashlib.sha256(payload).hexdigest())

    def test_report_paths_accept_directory_or_json_md_basename(self):
        out_dir = self.dir / "path_case"
        json_path, md_path = verify.report_paths(out_dir, 7)
        self.assertEqual(json_path, out_dir / "scan-7-verify.json")
        self.assertEqual(md_path, out_dir / "scan-7-verify.md")
        json_path, md_path = verify.report_paths(out_dir / "result.json", 7)
        self.assertEqual(json_path, out_dir / "result.json")
        self.assertEqual(md_path, out_dir / "result.md")
        json_path, md_path = verify.report_paths(out_dir / "result.md", 7)
        self.assertEqual(json_path, out_dir / "result.json")
        self.assertEqual(md_path, out_dir / "result.md")

    def test_metadata_sampling_does_not_false_positive_on_fat32_and_ntfs(self):
        fat = self.dir / "fat32.img"
        meta = build_fat32_image(fat)
        scan_id = self.store.create_scan(
            str(fat), "image", total_bytes=meta["total_bytes"],
            fs_type="FAT32", cluster_size=meta["cluster_size"],
        )
        result = verify.verify_image(self.store, scan_id, fat, sample_count=8)
        kinds = {item["kind"] for item in result["metadata_samples"]}
        self.assertIn("bpb", kinds)
        self.assertIn("fat", kinds)
        self.assertTrue(all(item["ok"] for item in result["metadata_samples"]))
        self.assertTrue(result["ok"], result["warnings"])
        self.assertEqual(result["sha256"], hashlib.sha256(fat.read_bytes()).hexdigest())

        ntfs = self.dir / "ntfs.img"
        ntfs_meta = build_ntfs_image(ntfs)
        ntfs_id = self.store.create_scan(
            str(ntfs), "image", total_bytes=ntfs_meta["total_bytes"],
            fs_type="NTFS", cluster_size=ntfs_meta["cluster_size"],
        )
        ntfs_result = verify.verify_image(self.store, ntfs_id, ntfs, sample_count=8)
        kinds = {item["kind"] for item in ntfs_result["metadata_samples"]}
        self.assertIn("bpb", kinds)
        self.assertIn("mft", kinds)
        self.assertTrue(all(item["ok"] for item in ntfs_result["metadata_samples"]))
        self.assertTrue(ntfs_result["ok"], ntfs_result["warnings"])

    def test_previously_bad_then_recovered_4k_interval_must_not_be_all_zero(self):
        size = 1 << 20
        scan_id, image = self._pattern_scan("recover_nonzero", size)
        self.store.add_bad_block(scan_id, 256 << 10, (256 << 10) + 4096, "bad")
        changed = self.store.resolved_bad_range(
            scan_id, 256 << 10, (256 << 10) + 4096, source="surgical"
        )
        self.assertEqual(changed, 1)
        self.assertEqual(
            len(self.store.recovered_ranges(scan_id, source="surgical")), 1
        )
        result = verify.verify_image(self.store, scan_id, image, sample_count=4)
        self.assertEqual(len(result["recovered_samples"]), 1)
        sample = result["recovered_samples"][0]
        self.assertEqual(sample["offset"], 256 << 10)
        self.assertEqual(sample["length"], 4096)
        self.assertTrue(sample["nonzero"])
        self.assertTrue(sample["ok"])
        self.assertTrue(result["ok"])

        # 把找回的 4K 清零：verify 必须判定“先判坏后找回”样本全零而失败。
        with open(image, "r+b") as handle:
            handle.seek(256 << 10)
            handle.write(b"\x00" * 4096)
        bad_result = verify.verify_image(self.store, scan_id, image, sample_count=4)
        self.assertFalse(bad_result["ok"])
        self.assertEqual(bad_result["summary"]["recovered_zero"], 1)
        self.assertFalse(bad_result["recovered_samples"][0]["ok"])

    def test_queue_fallback_finds_recovered_intervals_without_history_table(self):
        size = 1 << 20
        scan_id, image = self._pattern_scan("queue_fallback", size)
        # 模拟旧数据库：只有 surgical_queue，没有 recovered_ranges。
        self.store.ensure_surgical_queue(
            scan_id, str(image.resolve()), [(512 << 10, (512 << 10) + 8192)]
        )
        job = self.store.surgical_jobs(scan_id)[0]
        self.store.update_surgical_job(
            int(job["id"]), status="done", cursor=(512 << 10) + 8192,
            recovered_bytes=8192, bad_bytes=0,
        )
        intervals = verify.collect_recovered_intervals(
            self.store, scan_id, image.stat().st_size
        )
        self.assertIn((512 << 10, (512 << 10) + 8192), intervals)
        result = verify.verify_image(self.store, scan_id, image, sample_count=4)
        self.assertEqual(result["summary"]["recovered_samples"], 2)

    def test_cli_verify_writes_reports_and_never_opens_physical_device(self):
        size = 1 << 20
        scan_id, image = self._pattern_scan("cli_verify", size)
        self.store.add_bad_block(scan_id, 0, 4096, "bad")
        self.store.resolved_bad_range(scan_id, 0, 4096, source="pass2")
        self.store.update_config(
            scan_id, image_path=str(image.resolve()), report_dir=str(self.dir / "reports")
        )
        db_path = Path(self.store.path)
        self.store.close()

        eventlog.shutdown()
        with mock.patch.object(
            winio, "open_readonly", side_effect=AssertionError("verify 不得打开物理设备")
        ), mock.patch(
            "resilientdisk.readers.Win32Reader",
            side_effect=AssertionError("verify 不得实例化设备读取器"),
        ):
            args = cli.build_parser().parse_args(
                [
                    "verify", str(scan_id), "--db", str(db_path),
                    "--output", str(self.dir / "reports_cli"), "--sample-count", "2",
                ]
            )
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                code = cli.cmd_verify(args)
        try:
            self.assertEqual(code, 0)
            check = Store(db_path)
            row = check.get_scan(scan_id)
            payload = json.loads(row["verify_json"])
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["sha256"], hashlib.sha256(image.read_bytes()).hexdigest())
            self.assertLessEqual(payload["summary"]["recovered_samples"], 2)
            check.close()
            json_path = self.dir / "reports_cli" / f"scan-{scan_id}-verify.json"
            md_path = self.dir / "reports_cli" / f"scan-{scan_id}-verify.md"
            self.assertTrue(json_path.is_file())
            self.assertTrue(md_path.is_file())
            md = md_path.read_text(encoding="utf-8")
            self.assertIn("SHA-256", md)
            self.assertIn("元数据抽检", md)
            self.assertIn("4K", md)
            self.assertIn("不打开任何物理设备", md)
        finally:
            eventlog.shutdown()
            # 让 tearDown 关闭的 store 保持可用。
            self.store = Store(db_path)

    def test_cli_verify_defaults_to_target_image_when_scan_target_is_image(self):
        size = 1 << 20
        image = self.dir / "direct_target.img"
        image.write_bytes(b"\xCD" * size)
        scan_id = self.store.create_scan(
            str(image.resolve()), "image", total_bytes=size
        )
        self.store.add_bad_block(scan_id, 4096, 8192, "bad")
        self.store.resolved_bad_range(scan_id, 4096, 8192, source="inline_surgical")
        eventlog.shutdown()
        out_dir = self.dir / "direct_out"
        with mock.patch.object(eventlog, "start", return_value=None), mock.patch.object(
            winio, "open_readonly", side_effect=AssertionError("verify 不得打开物理设备")
        ):
            args = cli.build_parser().parse_args(
                [
                    "verify", str(scan_id), "--db", str(self.store.path),
                    "--output", str(out_dir), "--sample-count", "1",
                ]
            )
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                code = cli.cmd_verify(args)
        self.assertEqual(code, 0)
        payload = json.loads(
            (out_dir / f"scan-{scan_id}-verify.json").read_text(encoding="utf-8")
        )
        self.assertEqual(payload["image"], str(image.resolve()))
        self.assertEqual(payload["sha256"], hashlib.sha256(image.read_bytes()).hexdigest())
        self.assertEqual(payload["summary"]["recovered_samples"], 1)
        self.assertTrue(payload["ok"])
        self.assertTrue(json.loads(self.store.get_scan(scan_id)["verify_json"])["ok"])


class TestThreeRecoveryAccounting(unittest.TestCase):
    def setUp(self):
        self.store = fresh_store("accounting")
        self.scan_id = self.store.create_scan(
            "x.img", "image", total_bytes=16 << 20, sector_size=512, cluster_size=4096
        )
        self.store.add_bad_block(self.scan_id, 0, 4096, "bad")
        self.store.merge_stats(
            self.scan_id,
            {
                "rescued_bytes": 1 << 20,
                "surgical_recovered_bytes": 2 << 20,
                "inline_surgical_recovered_bytes": 3 << 20,
                "inline_surgical_events": 4,
            },
        )
        self.dir = work_dir("verify_v120")

    def tearDown(self):
        self.store.close()

    def test_html_cards_and_accounting_section(self):
        page = viz.render_html(self.store, self.scan_id)
        self.assertIn("深度找回合计", page)
        self.assertIn("6 MB", page)
        self.assertIn("补扫 1 MB / 定点 2 MB / 内联 3 MB", page)
        self.assertIn('class="k">内联找回', page)
        self.assertIn("统计口径", page)
        self.assertIn("inline_surgical_recovered_bytes", page)
        self.assertIn("rescued_bytes", page)
        self.assertIn("surgical_recovered_bytes", page)

    def test_inline_card_hidden_when_zero_but_accounting_section_documented(self):
        other = self.store.create_scan("y.img", "image", total_bytes=4 << 20)
        self.store.merge_stats(
            other, {"rescued_bytes": 0, "surgical_recovered_bytes": 2 << 20}
        )
        page = viz.render_html(self.store, other)
        self.assertIn("深度找回合计", page)
        self.assertIn("补扫 0 B / 定点 2 MB", page)
        self.assertNotIn('class="k">内联找回', page)
        self.assertIn("inline_surgical_recovered_bytes", page)

    def test_three_fields_are_independent_and_combined_in_md_and_json(self):
        data = report.collect(self.store, self.scan_id)
        accounting = data["recovery_accounting"]
        self.assertEqual(accounting["rescued_bytes"]["value"], 1 << 20)
        self.assertEqual(accounting["surgical_recovered_bytes"]["value"], 2 << 20)
        self.assertEqual(
            accounting["inline_surgical_recovered_bytes"]["value"], 3 << 20
        )
        self.assertEqual(accounting["combined_bytes"], 6 << 20)
        self.assertIn("三者", accounting["note"])
        self.assertTrue(
            any(
                "inline_surgical_recovered_bytes" in note and "rescued_bytes" in note
                for note in data["boundary_notes"]
            )
        )
        md_path = report.export_markdown(
            self.store, self.scan_id, self.dir / "three.md"
        )
        md = md_path.read_text(encoding="utf-8")
        self.assertIn("## 统计口径", md)
        self.assertIn("rescued_bytes", md)
        self.assertIn("surgical_recovered_bytes", md)
        self.assertIn("inline_surgical_recovered_bytes", md)
        self.assertIn("补扫 1 MB / 定点 2 MB / 内联 3 MB", md)
        self.assertIn("6 MB", md)
        json_path = report.export_json(
            self.store, self.scan_id, self.dir / "three.json"
        )
        payload = json.loads(json_path.read_text(encoding="utf-8"))
        self.assertEqual(payload["recovery_accounting"]["combined_bytes"], 6 << 20)


if __name__ == "__main__":
    unittest.main()
