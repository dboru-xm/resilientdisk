import unittest

from resilientdisk.util import (
    IntervalSet,
    align_up,
    human_size,
    merge_intervals,
    parse_size,
)


class TestUtil(unittest.TestCase):
    def test_human_size(self):
        self.assertEqual(human_size(0), "0 B")
        self.assertEqual(human_size(1536), "1.5 KB")
        self.assertEqual(human_size(1 << 20), "1 MB")
        self.assertEqual(human_size(None), "-")

    def test_parse_size(self):
        self.assertEqual(parse_size("1M"), 1 << 20)
        self.assertEqual(parse_size("4096"), 4096)
        self.assertEqual(parse_size("1.5K"), 1536)
        self.assertEqual(parse_size(None, 7), 7)
        with self.assertRaises(ValueError):
            parse_size("abc")

    def test_align(self):
        self.assertEqual(align_up(513, 512), 1024)
        self.assertEqual(align_up(512, 512), 512)

    def test_merge_intervals_gap(self):
        self.assertEqual(merge_intervals([(0, 10), (12, 20)]), [(0, 10), (12, 20)])
        self.assertEqual(merge_intervals([(0, 10), (12, 20)], gap=2), [(0, 20)])
        self.assertEqual(merge_intervals([(5, 10), (0, 6)]), [(0, 10)])

    def test_interval_set(self):
        intervals = IntervalSet([(0, 10), (20, 30), (28, 40)])
        self.assertEqual(list(intervals), [(0, 10), (20, 40)])
        self.assertTrue(intervals.contains(20, 40))
        self.assertFalse(intervals.contains(5, 25))
        self.assertTrue(intervals.overlaps(9, 21))
        self.assertFalse(intervals.overlaps(10, 20))
        self.assertEqual(intervals.intersect_len(5, 25), 10)
        self.assertEqual(list(intervals.gaps(0, 50)), [(10, 20), (40, 50)])
        self.assertEqual(intervals.total, 30)
        smaller = intervals.subtract(25, 35)
        self.assertEqual(list(smaller), [(0, 10), (20, 25), (35, 40)])

    def test_empty_gaps(self):
        empty = IntervalSet()
        self.assertEqual(list(empty.gaps(0, 100)), [(0, 100)])
        self.assertFalse(empty.contains(0, 1))


if __name__ == "__main__":
    unittest.main()
