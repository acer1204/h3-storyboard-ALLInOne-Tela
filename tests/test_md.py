"""4.11, 7.7: the md grammar."""
from __future__ import annotations

import hashlib
import unittest

from .base import md_text, module
from .parallel import load_tests

FULL = """標題行
# note
@fps 24
@aspect 9:16
@hold 1.5
@audio block
@blur_people 3@0.5:0.5
===== FEIHOU_SHOT 01 =====
@range 0-4.1
@pictures 1，3
@sound source
@face_mode white,depth=4

第一块的提示词
@ 这一行是正文
===== FEIHOU_SHOT 02 =====
@range 00:04.100-00:10.000
@pictures none
@video none
@transition crossfade frames=8
@first 2
@segment context,window=192,overlap=39,chunk=30
第二块
===== FEIHOU_SHOT 03 =====
@range 10-12
@passthrough
===== FEIHOU_SHOT 04 =====
@range 12-15
@continue
@face_mask 1.3,-10
第四块
"""


class Md(unittest.TestCase):
    def setUp(self) -> None:
        self.md = module("md")

    def test_parse(self) -> None:
        doc = self.md.parse(FULL)
        self.assertEqual(doc["errors"], [])
        head = doc["header"]
        self.assertEqual((head["aspect"], head["hold"], head["audio_block"]), ("9:16", 1.5, True))
        one, two, three, four = doc["blocks"]
        self.assertEqual((one["n"], one["start"], one["end"], one["pictures"], one["sound"]), (1, 0, 4.1, [1, 3], "source"))
        self.assertIn("@ 这一行是正文", one["prompt"])
        self.assertEqual((two["pictures"], two["video"], two["transition"], two["first"]), ([], False, 8, 2))
        self.assertEqual((two["segment"]["kind"], two["segment"]["window"], two["segment"]["overlap"]), ("context", 192, 39))
        self.assertTrue(three["passthrough"])
        self.assertTrue(four["continue"])
        self.assertIsNone(four["pictures"])
        self.assertEqual(list(four["mask"]), [130, -10])
        self.assertIsNone(self.md.parse(md_text("0-5", header=""))["blocks"][0]["face"])

    def test_round_trip(self) -> None:
        doc = self.md.parse(FULL)
        again = self.md.parse(self.md.write(doc))
        self.assertEqual(again["errors"], [])

        def bare(d: dict) -> list:
            return [{k: v for k, v in b.items() if k != "line"} for b in d["blocks"]]

        self.assertEqual(bare(again), bare(doc))
        self.assertEqual(again["header"], doc["header"])
        text = self.md.write(again)
        self.assertEqual(self.md.write(self.md.parse(text)), text, "written text is stable")

    def test_errors_have_line_numbers_and_never_raise(self) -> None:
        bad = {
            "no blocks": "just text",
            "gap": md_text("0-5").replace("SHOT 01", "SHOT 02"),
            "no range": "===== FEIHOU_SHOT 01 =====\n提示词",
            "backwards": md_text("5-2"),
            "overlap": md_text("0-5", "4-8"),
            "no prompt": md_text({"range": "0-5", "prompt": ""}),
            "window": md_text({"range": "0-15", "keys": ["@segment context,window=150,overlap=39"]}),
            "motion": md_text("0-5", header="@mode motion"),
        }
        for name, text in bad.items():
            self.assertTrue(self.md.parse(text)["errors"], name)
        found = self.md.parse(bad["overlap"])["errors"][0]
        self.assertGreater(found["line"], 1)
        self.assertEqual(found["block"], 2)
        for junk in ("", "\x00\ufeff", "=" * 5000, "@range", "===== FEIHOU_SHOT 99999999999999 ====="):
            self.assertIsInstance(self.md.parse(junk), dict)

    def test_segment_defaults_and_old_overlaps(self) -> None:
        def seg(value: str) -> dict:
            return self.md.parse(md_text({"range": "0-20", "keys": [f"@segment {value}"]}))["blocks"][0]["segment"]

        self.assertEqual((seg("context")["window"], seg("context")["overlap"]), (345, 73))
        self.assertEqual((seg("chain")["window"], seg("chain")["overlap"]), (124, 22))
        self.assertEqual(seg("context,window=192,overlap=34")["overlap"], 39)
        self.assertEqual(seg("whole")["kind"], "whole")
        self.assertIsNone(self.md.segment_window(None))
        self.assertIsNone(self.md.segment_window(seg("whole")))
        self.assertEqual(tuple(self.md.segment_window(seg("context,window=141,overlap=39"))), (141, 39))

    def test_job_line(self) -> None:
        text = md_text("0-5", "5-10")
        one = self.md.with_job_line(text, "job-1")
        self.assertIn("# webui-job: job-1", one.split("=====")[0])
        two = self.md.with_job_line(one, "job-2")
        self.assertEqual(two.count("webui-job"), 1)
        self.assertIn("job-2", two)
        self.assertEqual(len(self.md.parse(two)["blocks"]), 2)
        self.assertEqual(self.md.key(text), self.md.key(one))
        self.assertEqual(self.md.key(one), self.md.key(two))
        self.assertEqual(self.md.key(""), "")
        self.assertEqual(len(self.md.key(text)), 16)
        self.assertNotEqual(self.md.fingerprint(one), self.md.fingerprint(two))

    def test_fingerprint_is_the_plugins(self) -> None:
        text = "a\r\nb\n"
        self.assertEqual(self.md.fingerprint(text), hashlib.sha256(b"a\nb\n").hexdigest())

    def test_pick_values(self) -> None:
        pick = self.md.pick_values
        self.assertEqual(pick(None, 5), ("顺序生成", "1!"))
        self.assertEqual(pick([1, 2, 3, 4, 5], 5), ("顺序生成", "1!"))
        self.assertEqual(pick([2, 4, 5, 6], 8), ("手动设置", "2,4-6"))
        start, numbers = pick([3, 4, 5], 5)
        self.assertIn((start, numbers), (("顺序生成", "3!"), ("手动设置", "3-5")))

    def test_map_prompts_keeps_every_other_byte(self) -> None:
        text = FULL.replace("\n", "\r\n")
        self.assertEqual(self.md.map_prompts(text, lambda n, p: p), text)
        seen = []
        out = self.md.map_prompts(FULL, lambda n, p: seen.append(n) or (p + "！" if p else p))
        self.assertIn("第二块！", out)
        self.assertEqual(self.md.parse(out)["header"], self.md.parse(FULL)["header"])
        self.assertEqual(out.replace("！", ""), FULL)
        self.assertTrue({1, 2, 4} <= set(seen))

    def test_tags(self) -> None:
        for block in self.md.parse(FULL)["blocks"]:
            self.assertTrue(all(isinstance(t, str) for t in self.md.tags(block)))
        self.assertTrue(self.md.tags(self.md.parse(FULL)["blocks"][2]))
