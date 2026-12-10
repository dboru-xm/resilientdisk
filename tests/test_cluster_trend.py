import unittest

from resilientdisk.cluster import BadCluster, IntervalIndex, attach_files, cluster_blocks
from resilientdisk.fs import FileEntry, FileMap
from resilientdisk.trend import compare_clusters


class TestCluster(unittest.TestCase):
    def test_merge_adjacent(self):
        blocks = [(0, 10, "bad"), (10, 20, "bad"), (50, 60, "bad"), (70, 80, "slow")]
        clusters = cluster_blocks(blocks)
        self.assertEqual([(c.start, c.end) for c in clusters], [(0, 20), (50, 60), (70, 80)])
        self.assertEqual(clusters[0].blocks, 2)
        self.assertEqual(clusters[2].slow_blocks, 1)

    def test_merge_gap(self):
        blocks = [(0, 10, "bad"), (12, 20, "bad")]
        self.assertEqual(len(cluster_blocks(blocks, gap=0)), 2)
        merged = cluster_blocks(blocks, gap=2)
        self.assertEqual(len(merged), 1)
        self.assertEqual((merged[0].start, merged[0].end), (0, 20))

    def test_attach_files(self):
        filemap = FileMap(
            "NTFS",
            cluster_size=1,
            total_clusters=1000,
            volume_bytes=1000,
            entries=[
                FileEntry("\\a", 10, 10, None, [(0, 10)]),
                FileEntry("\\b", 10, 10, None, [(20, 10)]),
            ],
        )
        clusters = cluster_blocks([(5, 25, "bad")])
        attach_files(clusters, filemap)
        self.assertEqual(sorted(clusters[0].files), ["\\a", "\\b"])

    def test_interval_index(self):
        index = IntervalIndex([(0, 10, "a"), (20, 30, "b"), (40, 50, "c")])
        self.assertEqual(index.query(5, 25), ["b", "a"])
        self.assertEqual(index.query(35, 45), ["c"])
        self.assertEqual(index.query(60, 70), [])


class TestTrend(unittest.TestCase):
    def test_new_and_gone(self):
        result = compare_clusters([], [BadCluster(0, 10)])
        self.assertEqual(result["items"][0]["status"], "new")
        self.assertEqual(result["summary"]["new"], 1)
        result = compare_clusters([BadCluster(0, 10)], [])
        self.assertEqual(result["items"][0]["status"], "gone")
        self.assertEqual(result["summary"]["gone"], 1)

    def test_stable(self):
        result = compare_clusters([BadCluster(0, 10)], [BadCluster(0, 10)])
        self.assertEqual(result["items"][0]["status"], "stable")
        self.assertEqual(result["items"][0]["delta"], 0)

    def test_grown_and_shrunk(self):
        grown = compare_clusters([BadCluster(0, 10)], [BadCluster(0, 20)])
        self.assertEqual(grown["items"][0]["status"], "grown")
        self.assertEqual(grown["items"][0]["delta"], 10)
        shrunk = compare_clusters([BadCluster(0, 20)], [BadCluster(0, 10)])
        self.assertEqual(shrunk["items"][0]["status"], "shrunk")

    def test_tolerance(self):
        result = compare_clusters([BadCluster(0, 10)], [BadCluster(0, 12)], tolerance=4)
        self.assertEqual(result["items"][0]["status"], "stable")
        result = compare_clusters([BadCluster(0, 10)], [BadCluster(0, 12)], tolerance=0)
        self.assertEqual(result["items"][0]["status"], "grown")


if __name__ == "__main__":
    unittest.main()
