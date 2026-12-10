import unittest
from unittest import mock

from resilientdisk import winio
from resilientdisk.readers import ReadError, Win32Reader

from helpers import work_dir


@unittest.skipUnless(winio.IS_WINDOWS, "仅 Windows")
class TestWinio(unittest.TestCase):
    def test_admin_flag(self):
        self.assertIsInstance(winio.is_admin(), bool)

    def test_list_volumes(self):
        volumes = winio.list_volumes()
        self.assertTrue(volumes)
        for volume in volumes:
            self.assertIn("letter", volume)
            self.assertIn("filesystem", volume)

    def test_overlapped_file_read(self):
        """用普通文件验证重叠 IO + 只读句柄 + 偏移读取，不需要管理员权限。"""
        path = work_dir("winio") / "payload.bin"
        data = bytes((index * 7) % 251 for index in range(8192))
        path.write_bytes(data)
        reader = Win32Reader(str(path), timeout_s=5)
        try:
            self.assertEqual(reader.size, 8192)
            self.assertEqual(reader.sector_size, 512)
            self.assertEqual(reader.read_at(0, 512), data[:512])
            self.assertEqual(reader.read_at(4096, 1024), data[4096:5120])
            with self.assertRaises(ReadError):
                reader.read_at(8192, 512)
        finally:
            reader.close()

    def test_aligned_buffer(self):
        buffer = winio.AlignedBuffer(16)
        self.assertEqual(buffer.address % 4096, 0)
        self.assertEqual(len(buffer.to_bytes(4)), 4)

    def test_unaligned_reads_are_sector_wrapped(self):
        """4Kn 设备上 512 字节/任意偏移读取由 Win32Reader 内部对齐并切片。"""
        path = work_dir("winio") / "aligned.bin"
        data = bytes((index * 13) % 251 for index in range(8192))
        path.write_bytes(data)
        reader = Win32Reader(str(path), timeout_s=5)
        reader.sector_size = 4096
        try:
            self.assertEqual(reader.read_at(0, 512), data[:512])
            self.assertEqual(reader.read_at(512, 256), data[512:768])
            self.assertEqual(reader.read_at(5000, 100), data[5000:5100])
            self.assertEqual(reader.read_at(8092, 100), data[8092:8192])
            self.assertEqual(reader.read_at(1, 1), data[1:2])
        finally:
            reader.close()

    def test_reads_are_sector_aligned_at_win32_boundary(self):
        """模拟 4Kn 卷：任何请求都必须变成整扇区的 offset/size。"""
        path = work_dir("winio") / "strict.bin"
        path.write_bytes(bytes(range(256)) * 32)
        reader = Win32Reader(str(path), timeout_s=5)
        reader.sector_size = 4096
        calls = []

        def fake(handle, size, offset, timeout, cache=None):
            calls.append((offset, size))
            self.assertEqual(offset % 4096, 0)
            self.assertEqual(size % 4096, 0)
            return b"\x00" * size

        try:
            with mock.patch.object(winio, "read_overlapped", side_effect=fake):
                reader.read_at(0, 512)
                reader.read_at(512, 256)
                reader.read_at(5000, 100)
        finally:
            reader.close()
        self.assertEqual(calls, [(0, 4096), (0, 4096), (4096, 4096)])

    def test_get_sector_size_on_file(self):
        path = work_dir("winio") / "sector.bin"
        path.write_bytes(b"0" * 1024)
        handle = winio.open_readonly(str(path))
        try:
            self.assertEqual(winio.get_sector_size(handle), 512)
        finally:
            winio.close_handle(handle)

    def test_geometry_layouts(self):
        """兼容 24 字节紧凑布局与 32 字节对齐布局的 DISK_GEOMETRY。"""
        packed = bytearray(24)
        packed[20:24] = (4096).to_bytes(4, "little")
        self.assertEqual(winio._geometry_sector_size(bytes(packed)), 4096)
        aligned = bytearray(32)
        aligned[24:28] = (512).to_bytes(4, "little")
        self.assertEqual(winio._geometry_sector_size(bytes(aligned)), 512)
        ex_packed = bytearray(32)
        ex_packed[20:24] = (4096).to_bytes(4, "little")
        ex_packed[24:32] = (1 << 40).to_bytes(8, "little")
        self.assertEqual(winio._geometry_sector_size(bytes(ex_packed)), 4096)
        self.assertEqual(winio._geometry_disk_size(bytes(ex_packed)), 1 << 40)
        ex_aligned = bytearray(40)
        ex_aligned[24:28] = (512).to_bytes(4, "little")
        ex_aligned[32:40] = (123 << 30).to_bytes(8, "little")
        self.assertEqual(winio._geometry_disk_size(bytes(ex_aligned)), 123 << 30)

    def test_volume_sector_size_fallback(self):
        value = winio.get_volume_sector_size("\\\\.\\C:")
        self.assertIn(value, (0, 512, 1024, 2048, 4096))

    def test_list_physical_disks_does_not_raise(self):
        disks = winio.list_physical_disks()
        self.assertIsInstance(disks, list)
        for disk in disks:
            self.assertIn("index", disk)


if __name__ == "__main__":
    unittest.main()
