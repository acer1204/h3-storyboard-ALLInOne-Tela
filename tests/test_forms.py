"""4.4: the canonical draft."""
from __future__ import annotations

import copy
import unittest

from .base import module
from .parallel import load_tests

STUDIO_KEYS = {"mode", "prompt", "neg", "auto_fill", "fill_lang", "looks", "md", "preset", "sampler", "steps", "cfg",
               "shift_v", "shift_a", "follow", "seconds", "ratio", "side", "cw", "ch", "audio", "first", "last", "ref_size",
               "face_blur", "face", "window", "inpaint", "cn", "up", "refmods", "dials", "engine", "output",
               "release_vram"}
DRAFT_KEYS = {"schema", "ws", "title", "form", "models", "loras", "recipe", "must", "triggers", "seed", "cards", "film",
              "pack", "ai", "film_in", "stamp"}


class Forms(unittest.TestCase):
    def setUp(self) -> None:
        self.f = module("forms")

    def test_workspaces_and_defaults(self) -> None:
        self.assertEqual(set(self.f.WORKSPACES), {"multi", "replace", "fl", "t2v", "md", "pack", "story", "rfilm"})
        want = {"multi": ("multi", "forced"), "replace": ("replace", "forced"), "fl": ("fl", "generate"),
                "t2v": ("t2v", "generate"), "md": ("multi", "generate"), "pack": ("multi", "forced"),
                "story": ("multi", "generate"), "rfilm": ("replace", "forced")}
        for ws, (mode, audio) in want.items():
            draft = self.f.default_draft(ws)
            self.assertEqual(set(draft), DRAFT_KEYS, ws)
            self.assertEqual(set(draft["form"]), STUDIO_KEYS, ws)
            self.assertEqual((draft["ws"], draft["form"]["mode"], draft["form"]["audio"]), (ws, mode, audio))
            self.assertEqual(draft["form"]["face"]["mode"], "off")
            self.assertEqual(draft["form"]["face_blur"], "关")
            self.assertEqual(draft["form"]["preset"], "turbo8")
            self.assertEqual(self.f.normalize(copy.deepcopy(draft)), draft, f"{ws}: the default is its own normal form")
        self.assertEqual(self.f.default_draft("md")["form"]["md"]["render"], "blocks")
        self.assertFalse(self.f.default_draft("md")["form"]["auto_fill"])
        self.assertFalse(self.f.default_draft("pack")["form"]["window"]["on"])
        self.assertEqual(self.f.default_draft("t2v")["form"]["ratio"], "16:9")
        self.assertEqual((self.f.default_draft("fl")["form"]["first"], self.f.default_draft("fl")["form"]["last"]), (1, 0))
        self.assertEqual(self.f.default_draft("t2v")["form"]["first"], 0)
        self.assertEqual(self.f.default_draft("story")["film_in"]["auto"], ["style"])
        self.assertIn("long_take", self.f.default_draft("rfilm")["film_in"])
        self.assertIsNone(self.f.default_draft("multi")["film_in"])

    def test_plugin_values_stay_simplified(self) -> None:
        draft = self.f.normalize(self.f.default_draft("replace"))
        self.assertEqual(draft["models"], {"checkpoint": "", "text_encoder": "自动", "vae_encode": "自动", "spark": "开"})
        self.assertEqual(draft["form"]["md"]["start"], "顺序生成")

    def test_unknown_keys_go_missing_keys_come(self) -> None:
        draft = self.f.normalize({"ws": "t2v", "evil": 1, "form": {"prompt": "x", "nope": 2, "output": {"crf": 20}}}, "t2v")
        self.assertEqual(set(draft), DRAFT_KEYS)
        self.assertEqual(set(draft["form"]), STUDIO_KEYS)
        self.assertEqual(draft["form"]["output"]["crf"], 20)
        self.assertEqual(draft["form"]["output"]["prefix"], "EasyH3_TelaStudio/video")

    def test_normalize_does_not_touch_its_argument(self) -> None:
        draft = self.f.default_draft("multi")
        draft["form"]["extra"] = 1
        before = copy.deepcopy(draft)
        self.f.normalize(draft)
        self.assertEqual(draft, before)

    def test_values_that_do_not_fit_the_mode(self) -> None:
        for ws in ("fl", "t2v"):
            draft = self.f.default_draft(ws)
            draft["form"].update(audio="forced", preset="pika6")
            draft = self.f.normalize(draft)
            self.assertEqual((draft["form"]["audio"], draft["form"]["preset"]), ("generate", "turbo8"))
        for preset in ("pika6", "remake", "std25", "default"):
            draft = self.f.default_draft("replace")
            draft["form"]["preset"] = preset
            self.assertEqual(self.f.normalize(draft)["form"]["preset"], preset)

    def test_mode_follows_workspace(self) -> None:
        draft = self.f.default_draft("replace")
        draft["form"]["mode"] = "t2v"
        self.assertEqual(self.f.normalize(draft)["form"]["mode"], "replace")
        draft = self.f.default_draft("md")
        draft["form"]["mode"] = "t2v"
        self.assertEqual(self.f.normalize(draft)["form"]["mode"], "t2v")

    def test_md_text_only_in_md(self) -> None:
        draft = self.f.default_draft("multi")
        draft["form"]["md"]["text"] = "===== FEIHOU_SHOT 01 ====="
        self.assertEqual(self.f.normalize(draft)["form"]["md"]["text"], "")
        draft = self.f.default_draft("md")
        draft["form"]["md"]["text"] = "abc"
        self.assertEqual(self.f.normalize(draft)["form"]["md"]["text"], "abc")

    def test_wrong_types_name_the_field(self) -> None:
        from h3tela.errors import ApiError
        for change in ({"form": 7}, {"cards": []}, {"loras": "x"}):
            with self.assertRaises(ApiError, msg=str(change)) as caught:
                self.f.normalize({**self.f.default_draft("multi"), **change})
            self.assertEqual((caught.exception.status, caught.exception.code), (400, "bad_field"))
            self.assertTrue(caught.exception.details.get("field"))
        with self.assertRaises(ApiError):
            self.f.normalize([1, 2])

    def test_a_number_with_hundreds_of_digits(self) -> None:
        from h3tela.errors import ApiError
        draft = self.f.default_draft("multi")
        draft["form"]["steps"] = 10 ** 400
        with self.assertRaises(ApiError) as caught:
            self.f.normalize(draft)
        self.assertEqual(caught.exception.details["field"], "form.steps")
        self.assertEqual([field for field, _ in self.f.number_problems(draft)], ["form.steps"])

    def test_tags_in_the_spelling_of_the_plugin(self) -> None:
        text = "<picture3> 和 < VIDEO 1 >，<Picture 2> 不變，<b>"
        plain = self.f.plain_tags(text)
        self.assertEqual(plain, "<Picture 3> 和 <Video 1>，<Picture 2> 不變，<b>")
        self.assertEqual(self.f.plain_tags(plain), plain)
        self.assertEqual(self.f.tags_in(plain), self.f.tags_in(text))

    def test_only_known_cards(self) -> None:
        info = {"kind": "image", "ext": "png", "size": 1, "w": 1, "h": 1, "duration": 0, "fps": 0, "frames": 0,
                "has_audio": False, "ratio": "1:1"}
        card = {"file": {"src": "asset", "path": "a" * 64 + ".png"}, "name": "a.png", "info": info, "trim": [0, 0]}
        draft = self.f.default_draft("multi")
        draft["cards"] = {"image:1": card, "image:9": card}
        draft = self.f.normalize(draft)
        self.assertEqual(set(draft["cards"]), {"image:1", "image:9"})
        self.assertEqual(set(draft["cards"]["image:1"]),
                         {"file", "name", "info", "trim", "opts", "role", "person", "desc", "no_bg", "gone"})
        draft["cards"]["image:10"] = card
        try:
            again = self.f.normalize(draft)
        except Exception as exc:                            # refusing is as good as dropping
            self.assertEqual(getattr(exc, "status", 0), 400)
        else:
            self.assertNotIn("image:10", again["cards"])

    def test_parts(self) -> None:
        self.assertEqual(self.f.split_parts("a\n\n||\n\nb"), ["a", "b"])
        self.assertEqual(self.f.split_parts("只有一段"), ["只有一段"])
        self.assertEqual(self.f.join_parts(["a", "b"]), "a\n\n||\n\nb")
        self.assertEqual(self.f.split_parts(self.f.join_parts(["一", "二", "三"])), ["一", "二", "三"])

    def test_trim_text(self) -> None:
        self.assertEqual(self.f.trim_text([2.5, 7]), "00:02:500-00:07:000")
        self.assertEqual(self.f.trim_text([0, 0]), "")
        self.assertEqual(self.f.trim_text([65.3, 70]), "01:05:300-01:10:000")

    def test_range_of(self) -> None:
        card = {"info": {"duration": 12.4}, "trim": [0, 0]}
        self.assertEqual(self.f.range_of(card), (0, 12.4))
        self.assertEqual(self.f.range_of({**card, "trim": [2.5, 7]}), (2.5, 7))
        self.assertEqual(self.f.range_of({**card, "trim": [2.5, 0]}), (2.5, 12.4))


class Triggers(unittest.TestCase):
    def test_insert_words(self) -> None:
        insert = module("loras").insert_words
        six = "summary:\nx\n\ndetailed_description:\n[Shot 1] 甲走。\n[Shot 2] At 00:03.000 乙走。\n\noverall_soundscape:\n风"
        once = insert(six, "magic word")
        self.assertEqual(once.count("magic word"), 2, "one per shot of the main section")
        self.assertEqual(insert(once, "magic word"), once, "idempotent")
        self.assertLess(once.index("[Shot 1]"), once.index("magic word"))
        plain = insert("清晨的海边", "magic word")
        self.assertTrue(plain.startswith("magic word"))
        self.assertEqual(insert(plain, "magic word"), plain)
        self.assertEqual(insert("清晨的海边", ""), "清晨的海边")
