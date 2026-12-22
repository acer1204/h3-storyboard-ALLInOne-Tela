"""Layouts that a real language model used although its text was right: they must be tidied, never sent back for repair."""
from __future__ import annotations

import unittest

from h3tela.prompts import validate

BODY = """

detailed_description:
[Shot 1] <Subject 1> 在草地上奔跑，<Subject 2> 跟在后面，两只狗并排停下，看向镜头，尾巴轻轻摇动。

overall_soundscape:
微风和脚步声。

non_diegetic_music:
N/A
"""


class RealAnswers(unittest.TestCase):
    def check(self, definitions: str, retention: str) -> dict:
        text = (f"subject_definitions:\n{definitions}\n\nsummary:\n[reference generation] 两只狗在草地上奔跑。\n\n"
                f"retention_analysis:\n{retention}{BODY}")
        spec = validate.Spec(unit=1, profile="ref", seconds=5.0, tags=["<Picture 1>", "<Picture 2>"], audio="generated")
        return validate.check(text, spec)

    def test_marker_without_a_colon(self) -> None:
        for dash in ("-", "—", "–"):
            answer = self.check("<Subject 1> 是 <Picture 1> 的狗。\n<Subject 2> 是 <Picture 2> 的狗。",
                                f"<Subject 1> fully_preserved {dash} the coat stays.\n<Subject 2> partially preserved {dash} 毛色")
            self.assertEqual(answer["errors"], [])
            self.assertIn("<Subject 1>: fully_preserved - the coat stays.", answer["text"])
            self.assertIn("<Subject 2>: partially_preserved - 毛色", answer["text"])

    def test_definitions_on_one_line(self) -> None:
        answer = self.check("<Subject 1> 是 <Picture 1> 的狗。<Subject 2> 是 <Picture 2> 的狗，跟着 <Subject 1> 跑。",
                            "<Subject 1>: fully_preserved - 毛色。<Subject 2>: fully_preserved - 毛色。")
        self.assertEqual(answer["errors"], [])
        self.assertIn("的狗。\n<Subject 2> 是", answer["text"])
        self.assertIn("跟着 <Subject 1> 跑", answer["text"])

    def test_a_sentence_without_a_marker_is_still_an_error(self) -> None:
        answer = self.check("<Subject 1> 是 <Picture 1> 的狗。\n<Subject 2> 是 <Picture 2> 的狗。",
                            "<Subject 1> 保留外观。\n<Subject 2>: fully_preserved - 毛色。")
        self.assertIn("S5", [e["code"] for e in answer["errors"]])


if __name__ == "__main__":
    unittest.main()
