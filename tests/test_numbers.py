"""C1: the numbers every part shares."""
from __future__ import annotations

import unittest

from .base import module
from .parallel import load_tests


class Numbers(unittest.TestCase):
    def setUp(self) -> None:
        self.n = module("numbers")

    def test_frames_table(self) -> None:
        table = {0.5: 22, 1: 39, 2: 56, 3: 73, 4: 107, 5: 124, 6: 158, 8: 192, 10: 243, 12: 294, 15: 362, 20: 481,
                 30: 736, 60: 1450}
        self.assertEqual({s: self.n.frames_for(s) for s in table}, table)

    def test_frames_are_always_17k_plus_5(self) -> None:
        for tenth in range(5, 700, 3):
            frames = self.n.frames_for(tenth / 10)
            self.assertEqual((frames - 5) % 17, 0)
            self.assertGreaterEqual(frames, 22)

    def test_window_vectors(self) -> None:
        vectors = {
            (124, 141, 39): [(0, 124)],
            (192, 141, 39): [(0, 141), (51, 192)],
            (243, 141, 39): [(0, 141), (102, 243)],
            (243, 141, 0): [(0, 141), (102, 243)],
            (362, 141, 39): [(0, 141), (102, 243), (204, 345), (221, 362)],
            (362, 124, 0): [(0, 124), (85, 209), (170, 294), (238, 362)],
            (362, 192, 39): [(0, 192), (153, 345), (170, 362)],
            (243, 150, 39): [(0, 158), (85, 243)],
        }
        for args, want in vectors.items():
            self.assertEqual([tuple(w) for w in self.n.window_plan(*args)], want, args)
        five = self.n.window_plan(481, 141, 39)
        self.assertEqual((len(five), tuple(five[-1])), (5, (340, 481)))
        long = self.n.window_plan(1450, 141, 39)
        self.assertEqual((len(long), tuple(long[-1])), (14, (1309, 1450)))

    def test_windows_cover_everything(self) -> None:
        for frames in range(22, 900, 17):
            for window in (56, 124, 141, 192, 243):
                for overlap in (0, 22, 39, 73):
                    plan = self.n.window_plan(frames, window, overlap)
                    self.assertEqual(plan[0][0], 0)
                    self.assertEqual(plan[-1][1], frames)
                    for (_, end), (start, _) in zip(plan, plan[1:]):
                        self.assertLessEqual(start, end, (frames, window, overlap))

    def test_window_table_new_parts(self) -> None:
        table = self.n.window_table(243, 141, 39)
        self.assertEqual([(w["start"], w["end"], w["new_start"], w["new_end"]) for w in table],
                         [(0, 141, 0, 141), (102, 243, 141, 243)])

    def test_size(self) -> None:
        size = self.n.size_for
        self.assertEqual(size("16:9", 736, 0, 0, None, "t2v"), (1312, 736))
        self.assertEqual(size("9:16", 736, 0, 0, None, "t2v"), (736, 1312))
        self.assertEqual(size("1:1", 480, 0, 0, None, "multi"), (480, 480))
        self.assertEqual(size("custom", 736, 1000, 570, None, "t2v"), (992, 576))
        self.assertEqual(size("custom", 736, 100, 9000, None, "t2v"), (256, 4096))
        self.assertEqual(size("auto", 736, 0, 0, 16 / 9, "replace"), (1312, 736))
        self.assertIsNone(size("auto", 736, 0, 0, None, "fl"))

    def test_a_video_read_at_the_size_of_the_picture(self) -> None:
        size = self.n.decoded_size
        self.assertEqual(size(1920, 1080, "匹配参考图", 832 * 1248), (1344, 736))
        self.assertEqual(size(640, 360, "匹配参考图", 4096 * 4096), (640, 352), "never larger than the file")
        self.assertEqual(size(1920, 1080, "匹配参考图"), (1920, 1080), "no picture: as it is")

    def test_nearest_ratio(self) -> None:
        near = self.n.nearest_ratio
        self.assertEqual([near(720, 1280), near(1280, 720), near(1000, 1000), near(1024, 768), near(2560, 1080),
                          near(300, 400)], ["9:16", "16:9", "1:1", "4:3", "21:9", "3:4"])
        self.assertEqual(near(0, 0), "")

    def test_memory(self) -> None:
        self.assertEqual(self.n.mem_bytes(124, 1312, 736), 124 * 1312 * 736 * 12)

    def test_block_and_pass_frames(self) -> None:
        n = self.n
        self.assertEqual(n.block_frames(0, 5), 120)
        self.assertEqual(n.block_frames(1.02, 2.05), round(2.05 * 24) - round(1.02 * 24))
        self.assertEqual(n.pass_frames(0, 10), 243)
        # 10 s with a 12 frame crossfade renders 252 frames: the next step is 260
        self.assertEqual(n.pass_frames(10, 20, 12), 260)
        self.assertEqual(n.pass_frames(10, 20, 12, True), 243)
        # the lead is never longer than what lies before the block
        self.assertEqual(n.pass_frames(0, 10, 12), 243)

    def test_owner_map(self) -> None:
        # three blocks of 5 s over the windows of 362 frames
        blocks = [{"n": 1, "start": 0, "end": 5}, {"n": 2, "start": 5, "end": 10}, {"n": 3, "start": 10, "end": 15}]
        table = self.n.window_table(362, 141, 39)
        self.assertEqual(self.n.owner_map(blocks, table), [1, 2, 3, 3])
        one = self.n.window_table(124, 141, 39)
        longest = [{"n": 1, "start": 0, "end": 1}, {"n": 2, "start": 1, "end": 5}]
        self.assertEqual(self.n.owner_map(longest, one), [2])
