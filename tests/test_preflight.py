"""8.2: every code of the checks."""
from __future__ import annotations

import os
from unittest import mock

from . import media
from .base import AppCase, SharedCase, md_text, module, needs_ffmpeg, wait
from .parallel import load_tests

LORA_REF, LORA_FL, LORA_PIKA, STYLE_A, STYLE_B, LORA_REMAKE = (
    "MiniMax H3\\ref_turbo_8.safetensors", "MiniMax H3\\fl_turbo_8.safetensors", "MiniMax H3\\pika_flex.safetensors",
    "MiniMax H3\\style_a.safetensors", "MiniMax H3\\style_b.safetensors", "MiniMax H3\\viggle_remake.safetensors")
BLOCK, CONFIRM, WARN = "block", "confirm", "warn"
CN = {"on": True, "file": "model_patches/h3_cn.safetensors", "src": "edges"}
UP = {"mode": "latent", "file": "latent_upscale_models/h3_up.safetensors"}


def on(name: str, strength: float = 1.0) -> dict:
    return {"on": True, "lora": name, "strength": strength}


@needs_ffmpeg
class Checks(SharedCase):
    needs = ("assets", "media", "comfy", "catalog")

    # ------------------------------------------------ helpers

    def pic(self, n: int = 1, **more) -> dict:
        return self.picture(n, **more)

    def replace(self, frames: int = 73, cards: dict | None = None, **more) -> dict:
        return self.draft("replace", cards={"image:1": self.pic(), "video:1": self.video(frames), **(cards or {})}, **more)

    def multi(self, cards: dict | None = None, **more) -> dict:
        form = {"ratio": "16:9", "prompt": "<Picture 1> 走路。", **more.pop("form", {})}
        return self.draft("multi", cards={"image:1": self.pic()} if cards is None else cards, form=form, **more)

    def md(self, *blocks, header: str = "@aspect 16:9", **more) -> dict:
        cards = more.pop("cards", None)
        return self.md_draft(md_text(*blocks, header=header), cards={"image:1": self.pic()} if cards is None else cards,
                             **more)

    def has(self, code: str, draft: dict, level: str, *, field: str | None = None, block: int | None = None) -> dict:
        issues = self.app_check(draft)["issues"]
        found = [i for i in issues if i["code"] == code]
        self.assertTrue(found, f"{code} missing in {[i['code'] for i in issues]}")
        issue = found[0]
        self.assertEqual(issue["level"], level, code)
        self.assertEqual(set(issue), {"code", "level", "text", "field", "block", "actions", "details"}, code)
        self.assertTrue(issue["text"], code)
        for action in issue["actions"]:
            self.assertEqual(set(action), {"id", "label"}, code)
        if field:
            self.assertEqual(issue["field"], field, code)
        if block is not None:
            self.assertEqual(issue["block"], block, code)
        return issue

    def hasnt(self, code: str, draft: dict) -> None:
        self.assertNotIn(code, self.codes(draft))

    def ok(self, draft: dict) -> dict:
        check = self.app_check(draft)
        self.assertEqual([i for i in check["issues"] if i["level"] != WARN], [])
        self.assertTrue(check["ok"])
        return check

    # ------------------------------------------------ good drafts

    def test_good_drafts_pass(self) -> None:
        for draft in (self.replace(), self.multi(), self.t2v(),
                      self.draft("fl", cards={"image:1": self.pic(), "image:2": self.pic(2)}, form={"last": 2}),
                      self.md("0-5", "5-10")):
            check = self.ok(draft)
            self.assertEqual(set(check), {"ok", "issues", "numbers", "effective", "cards", "loras", "triggers", "reload",
                                          "same_as", "hash", "film", "output", "prompt_final"})

    def test_numbers_of_a_replace(self) -> None:
        check = self.app_check(self.replace())
        numbers = check["numbers"]
        self.assertEqual((numbers["frames"], numbers["w"], numbers["h"], numbers["size"], numbers["steps"]),
                         (73, 1312, 736, "1312×736", 8))
        self.assertEqual(check["effective"]["preset"], "turbo8")
        self.assertEqual(check["effective"]["preset_name"], "加速 LoRA")
        self.assertEqual(check["effective"]["audio"], "forced")
        self.assertEqual(check["cards"]["sent"], ["image:1", "video:1"])
        self.assertTrue(any(r["from"] == "preset" for r in check["loras"]))
        self.assertIsNone(check["film"])

    def test_a_broken_stamp_never_raises(self) -> None:
        draft = self.t2v()
        draft["stamp"] = {"mode": "t2v", "cards": [None, "x", "film:1:a:b"]}
        self.assertTrue(self.app_check(draft)["ok"])

    def test_wrong_drafts_never_raise(self) -> None:
        for draft in ({}, {"ws": "multi"}, {"ws": "nope"}, {"ws": "md", "form": {"md": {"text": "\x00"}}}):
            check = self.app_check(draft)
            self.assertFalse(check["ok"], draft)

    # ------------------------------------------------ block

    def test_models(self) -> None:
        self.has("checkpoint_missing", self.t2v(models={"checkpoint": "nope.safetensors"}), BLOCK, field="models.checkpoint")
        self.ok(self.t2v(models={"checkpoint": ""}))            # the server takes an installed one
        with mock.patch.object(self.app.catalog, "_combos", {**self.app.catalog._combos, "checkpoint": self.fake.checkpoints[2:]}):
            self.has("checkpoint_missing", self.t2v(models={"checkpoint": ""}), BLOCK, field="models.checkpoint")
        self.has("encoder_missing", self.t2v(models={"text_encoder": "nope"}), BLOCK, field="models.text_encoder")
        issue = self.has("lora_missing", self.t2v(loras=[on("gone.safetensors")]), BLOCK, field="loras.0")
        self.assertIn("gone", issue["text"])
        self.hasnt("lora_missing", self.t2v(loras=[{**on("gone.safetensors"), "on": False}]))

    def test_a_draft_shows_the_default_model(self) -> None:
        def seen() -> str:
            return self.http.get("/api/drafts").json["drafts"]["t2v"]["draft"]["models"]["checkpoint"]

        want = self.app.catalog.default_checkpoint("t2v")
        self.assertTrue(want)
        self.assertEqual(seen(), want)
        self.assertEqual(self.http.get("/api/catalog").json["defaults"]["t2v"]["models"]["checkpoint"], want)
        for given, kept in (("", want), ("mine.safetensors", "mine.safetensors")):
            reply = self.http.put("/api/drafts/t2v", {"base_rev": None, "draft": self.t2v(models={"checkpoint": given}), "client": "t"})
            self.assertEqual((reply.json["draft"]["models"]["checkpoint"], seen()), (kept, kept))
        rev = self.http.get("/api/drafts").json["drafts"]["t2v"]["rev"]
        self.assertEqual(self.http.post("/api/drafts/t2v/reset", {"base_rev": rev}).json["draft"]["models"]["checkpoint"], want)

    def test_nothing_installed_is_not_the_same_as_not_known(self) -> None:
        name = "gone.safetensors"
        with mock.patch.object(self.app.catalog, "_combos", {}), mock.patch.object(self.app.catalog, "_loras", []):
            draft = self.t2v(models={"checkpoint": name}, loras=[on(name)])
            self.has("checkpoint_missing", draft, BLOCK)
            self.has("lora_missing", draft, BLOCK)
            with mock.patch.object(self.app.catalog, "_catalog", None):           # never read: nothing can be said
                self.hasnt("checkpoint_missing", draft)
                self.hasnt("lora_missing", draft)

    def test_preset_lora(self) -> None:
        self.edit_catalog(preset_loras={**self.fake.catalog["preset_loras"], "H3/ref_turbo_8.safetensors": "",
                                        "H3/fl_turbo_8.safetensors": ""})
        issue = self.has("preset_lora_missing", self.replace(), BLOCK)
        self.assertIn("file", issue["details"])
        self.assertIn("folder", issue["details"])
        # D2 / T4: a stacked turbo LoRA helps in the reference modes only
        self.hasnt("preset_lora_missing", self.replace(loras=[on(LORA_REF)]))
        self.has("preset_lora_missing", self.t2v(loras=[on(LORA_FL)]), BLOCK)
        self.has("preset_lora_missing", self.draft("fl", cards={"image:1": self.pic()}, loras=[on(LORA_FL)]), BLOCK)
        self.hasnt("preset_lora_missing", self.t2v(form={"preset": "std25"}))

    def test_t20_lora_with_a_chinese_name(self) -> None:
        name = "MiniMax H3\\中文角色.safetensors"
        self.fake.loras.append(name)
        self.fake.make_model_files()
        self.app.catalog.loras(fresh=True)
        self.app.catalog.refresh()
        self.addCleanup(self.fake.loras.remove, name)
        draft = self.t2v(loras=[on(name)])
        if short_name_is_ascii(self.fake.models / "loras" / "MiniMax H3" / "中文角色.safetensors"):
            self.hasnt("path_not_ascii", draft)             # tela can use the 8.3 name on this drive
        else:
            self.assertIn("中文角色", self.has("path_not_ascii", draft, BLOCK)["text"])
        (self.fake.models / "loras" / "MiniMax H3" / "中文角色.safetensors").unlink()
        self.assertEqual(self.has("path_unknown", draft, CONFIRM)["details"].get("name"), name)

    def test_prompt(self) -> None:
        for empty in ("", "  \n "):
            self.has("prompt_empty", self.t2v(empty), BLOCK, field="form.prompt")
        self.assertNotIn("prompt_empty", self.codes(self.t2v(""), prompt=False))
        self.hasnt("prompt_empty", self.md("0-5"))

    def test_block_prompt_empty(self) -> None:
        draft = self.md("0-5", {"range": "5-10", "prompt": "[00:05.00-00:10.00]"})
        codes = self.codes(draft, BLOCK)
        self.assertTrue({"block_prompt_empty", "md_invalid"} & set(codes), codes)

    def test_video1(self) -> None:
        draft = self.replace()
        del draft["cards"]["video:1"]
        self.has("video1_missing", draft, BLOCK, field="cards.video:1")
        self.has("video1_reserved", self.replace(form={"cn": {**CN, "src": "video:1"}}), BLOCK)

    def test_media_missing_and_ratio(self) -> None:
        self.has("media_missing", self.multi({}), BLOCK)
        self.hasnt("media_missing", self.multi({}, form={"refmods": [{"file": "refmods/hero.safetensors", "strength": 1,
                                                                      "copies": 1}]}))
        issue = self.has("ratio_required", self.multi({"image:1": self.pic(1, w=54, h=96)}, form={"ratio": "auto"}), BLOCK)
        self.assertEqual(issue["actions"][0]["id"], "ratio")
        self.assertEqual(issue["details"]["value"], "9:16")

    def test_frames(self) -> None:
        self.has("first_missing", self.draft("fl", form={"first": 3}, cards={"image:1": self.pic()}), BLOCK)
        self.has("last_missing", self.draft("fl", form={"first": 1, "last": 4}, cards={"image:1": self.pic()}), BLOCK)

    def test_remake(self) -> None:
        self.has("remake_model_missing", self.replace(form={"preset": "remake"}), BLOCK)
        self.hasnt("remake_model_missing", self.replace(form={"preset": "remake"}, loras=[on(LORA_REMAKE)]))
        name = "MiniMax H3\\viggle_remake_edit_pruned.safetensors"
        self.fake.checkpoints.append(name)
        self.app.catalog.refresh()
        self.addCleanup(self.fake.checkpoints.remove, name)
        self.has("remake_edit_model", self.replace(models={"checkpoint": name}), BLOCK)
        remake = {"checkpoint": self.fake.checkpoints[2]}
        draft = self.replace(models=remake)
        self.assertEqual(self.ok(draft)["effective"]["preset"], "remake")
        self.assertTrue(self.app_check(draft)["effective"]["remake"])
        del draft["cards"]["image:1"]
        draft["form"]["prompt"] = "换人"
        self.has("remake_media_missing", draft, BLOCK)
        self.has("up_remake", self.replace(models=remake, form={"up": UP}), BLOCK)

    def test_inpaint(self) -> None:
        cards = {"image:3": self.pic(3)}

        def paint(mask: str, **form) -> dict:
            return self.replace(cards=cards, form={"prompt": "换衣服", "inpaint": {"on": True, "mask": mask}, **form})

        self.ok(paint("image:3"))
        self.has("inpaint_mask_missing", paint(""), BLOCK)
        self.has("inpaint_mask_missing", paint("image:7"), BLOCK)
        self.has("inpaint_mask_video1", paint("video:1"), BLOCK)
        self.has("inpaint_with_cn", paint("image:3", cn=CN), BLOCK)
        draft = self.multi({"image:1": self.pic(), "image:3": self.pic(3)},
                           form={"inpaint": {"on": True, "mask": "image:3"}})
        self.has("inpaint_canvas_missing", draft, BLOCK)
        self.has("face_skipped", paint("image:3", face={"mode": "white"}), WARN)

    def test_inpaint_needs_a_canvas_as_long_as_the_render(self) -> None:
        def paint(frames: int, trim: list, **form) -> dict:
            return self.replace(cards={"image:3": self.pic(3), "video:1": self.video(frames, trim=trim)},
                                form={"prompt": "换衣服", "inpaint": {"on": True, "mask": "image:3"}, **form})

        self.assertEqual(self.ok(paint(120, [1.0, 3.0]))["numbers"]["frames"], 56, "read 8 frames past the range")
        self.has("canvas_short", paint(50, [0, 2.0]), WARN)
        self.assertEqual(self.app_check(paint(50, [0, 2.0]))["numbers"]["frames"], 39, "nothing behind the range")
        self.has("canvas_short", paint(48, [0, 0], follow=False, seconds=5), WARN)
        self.has("canvas_short", paint(48, [1.5, 0]), BLOCK)
        cards = {"image:1": self.pic(), "image:3": self.pic(3), "video:1": self.video(120)}
        form = {"mode": "replace", "inpaint": {"on": True, "mask": "image:3"}}

        def film(*ranges: str, **keys) -> dict:
            extra = keys.get("keys", [])
            return self.md_draft(md_text(*({"range": r, "keys": ["@pictures 1 3", *extra]} for r in ranges)), cards=cards, form=form)

        self.hasnt("canvas_short", film("0-2", "2-4"))
        self.has("canvas_short", film("0-2", "3-5"), BLOCK, block=2)
        self.has("inpaint_sound", film("0-2", keys=["@sound source"]), BLOCK, block=1)

    def test_inpaint_in_a_block_without_mask_or_canvas(self) -> None:
        cards = {"image:1": self.pic(), "image:3": self.pic(3), "video:1": self.video(240)}
        form = {"inpaint": {"on": True, "mask": "image:3"}}
        full = {"range": "0-3", "keys": ["@pictures 1,3"]}
        self.ok(self.md(full, {**full, "range": "3-6"}, cards=cards, form=form))
        draft = self.md(full, {"range": "3-6", "keys": ["@pictures 1"]}, cards=cards, form=form)
        self.has("inpaint_mask_missing", draft, BLOCK, block=2)
        self.hasnt("inpaint_canvas_missing", draft)
        draft = self.md(full, {"range": "3-6", "keys": ["@video none"]}, cards=cards, form=form)
        self.has("inpaint_canvas_missing", draft, BLOCK, block=2)
        whole = self.md({"range": "0-3", "keys": ["@pictures 1"]}, cards=cards, form={**form, "md": {"render": "whole"}})
        self.has("inpaint_mask_missing", whole, BLOCK)

    def test_controlnet(self) -> None:
        self.ok(self.replace(form={"cn": CN}))
        self.has("cn_file_missing", self.replace(form={"cn": {**CN, "file": ""}}), BLOCK)
        self.has("cn_file_missing", self.replace(form={"cn": {**CN, "file": "model_patches/gone.safetensors"}}), BLOCK)
        self.has("cn_range", self.replace(form={"cn": {**CN, "start": 0.8, "end": 0.2}}), BLOCK)
        self.has("cn_source_missing", self.multi(form={"cn": CN}), BLOCK)
        self.has("cn_source_missing", self.multi(form={"cn": {**CN, "src": "image:5"}}), BLOCK)
        self.has("cn_windowed", self.t2v(cards={"image:1": self.pic()}, form={
            "seconds": 10, "window": {"on": True}, "cn": {**CN, "src": "image:1"}}), BLOCK)
        self.has("cn_video1", self.multi({"image:1": self.pic(), "video:1": self.video()},
                                         form={"cn": {**CN, "src": "video:1"}}), WARN)

    def test_d6_controlnet_with_a_segment(self) -> None:
        cards = {"image:1": self.pic(), "image:2": self.pic(2)}
        cn = {"cn": {**CN, "src": "image:2"}}
        block = {"range": "0-10", "keys": ["@pictures 1", "@segment context,window=124,overlap=39"]}
        self.has("cn_windowed", self.md(block, cards=cards, form=cn), BLOCK)
        self.hasnt("cn_windowed", self.md({"range": "0-4", "keys": block["keys"]}, cards=cards, form=cn))

    def test_upscalers(self) -> None:
        self.ok(self.t2v(form={"up": UP}))
        self.has("up_file_missing", self.t2v(form={"up": {**UP, "file": ""}}), BLOCK)
        self.has("up_model_missing", self.t2v(form={"up": {"mode": "pixel", "pixel": "relayvsr-x4"}}), BLOCK)
        self.hasnt("up_model_missing", self.t2v(form={"up": {"mode": "pixel", "pixel": "relayvsr-x2"}}))

    def test_white(self) -> None:
        self.edit_catalog(white="缺少模型")
        self.has("white_unavailable", self.replace(form={"face": {"mode": "white"}}), BLOCK)
        self.hasnt("white_unavailable", self.replace())
        # T27: a block switches it on
        block = {"range": "0-3", "keys": ["@pictures 1", "@face_mode white"]}
        draft = self.md(block, cards={"image:1": self.pic(), "video:1": self.video(96)}, form={"mode": "replace"})
        self.has("white_unavailable", draft, BLOCK)

    def test_tags(self) -> None:
        issue = self.has("tag_not_sent", self.multi(form={"prompt": "<Picture 1> 和 <Picture 5>"}), BLOCK)
        self.assertEqual(issue["details"]["tag"], "<Picture 5>")
        self.has("tag_not_sent", self.multi({"image:1": self.pic(), "image:3": self.pic(3)},
                                            form={"prompt": "<Picture 2>"}), BLOCK)
        # D1 / T1: video 1 is the canvas of an inpaint run, not a reference
        draft = self.replace(cards={"video:2": self.video(tag="v2"), "image:3": self.pic(3)},
                             form={"prompt": "<Video 1> <Video 2>", "inpaint": {"on": True, "mask": "image:3"}})
        self.assertEqual(self.has("tag_not_sent", draft, BLOCK)["details"]["tag"], "<Video 1>")
        draft = self.replace(cards={"image:3": self.pic(3)},
                             form={"prompt": "<Picture 3>", "inpaint": {"on": True, "mask": "image:3"}})
        self.has("tag_not_sent", draft, BLOCK)
        # a picture left out by the block's @pictures
        md = self.md("0-5", {"range": "5-10", "keys": ["@pictures 1"], "prompt": "<Picture 2> 走路"},
                     cards={"image:1": self.pic(), "image:2": self.pic(2)})
        self.has("tag_not_sent", md, BLOCK, block=2)
        self.assertNotIn("tag_not_sent", self.codes(self.multi(form={"prompt": "<Picture 5>"}), prompt=False))
        self.has("tags_in_frame_mode", self.t2v("<Picture 2> 走路"), WARN)

    def test_md(self) -> None:
        self.has("md_invalid", self.md("5-2"), BLOCK, field="form.md.text")
        self.has("md_none_picked", self.md("0-5", "5-10", film={"picks": []}), BLOCK, field="film.picks")
        # D5 / T26: found before block 1 starts
        nothing = {"range": "10-15", "keys": ["@pictures none", "@video none"]}
        self.has("md_block_media", self.md("0-5", "5-10", nothing), BLOCK, block=3)
        self.hasnt("md_block_media", self.md("0-5", "5-10", nothing, film={"picks": [1, 2]}))
        no_video = {"range": "0-3", "keys": ["@pictures 1", "@video none"]}
        cards = {"image:1": self.pic(), "video:1": self.video(120)}
        self.has("md_block_media", self.md(no_video, cards=cards, form={"mode": "replace"}), BLOCK)
        out = {"range": "0-3", "keys": ["@passthrough"], "prompt": ""}
        self.has("md_passthrough", self.md(out, "3-5", cards=cards, form={"md": {"render": "whole"}}), BLOCK)
        self.has("md_passthrough", self.md(out), BLOCK)
        self.hasnt("md_passthrough", self.md(out, cards=cards))
        self.has("md_passthrough", self.md({**out, "keys": ["@passthrough", "@video none"]}, cards=cards), BLOCK, block=1)

    def test_pack(self) -> None:
        self.has("pack_missing", self.draft("pack"), BLOCK, field="pack.id")
        self.has("pack_missing", self.draft("pack", pack={"id": "f" * 16}), BLOCK)

    def test_fields(self) -> None:
        for prefix in ("../x", "a/../../b", "C:/x", "/abs", "\\\\srv\\x"):
            self.has("prefix_invalid", self.t2v(form={"output": {"prefix": prefix}}), BLOCK, field="form.output.prefix")
        for key, value in (("cfg", "abc"), ("steps", 500)):
            draft = self.t2v()
            draft["form"][key] = value
            codes = self.codes(draft, BLOCK)
            self.assertTrue(set(codes) & {"number_invalid", "bad_field"}, (key, value, codes))
        clip = self.video(73)
        self.has("trim_invalid", self.replace(cards={"video:1": {**clip, "trim": [9, 12]}}), BLOCK, field="cards.video:1")
        self.has("trim_invalid", self.replace(cards={"video:1": {**clip, "trim": [1, 1.2]}}), BLOCK)

    def test_file_gone(self) -> None:
        card = self.pic()
        card = {**card, "file": {"src": "asset", "path": "0" * 64 + ".png"}}
        self.has("file_gone", self.multi({"image:1": card}), BLOCK, field="cards.image:1")

    def test_ffmpeg_missing(self) -> None:
        errors, ff = module("errors"), module("ff")
        gone = errors.ApiError(503, "ffmpeg_missing", "找不到 ffmpeg")
        draft = self.md("0-3", "3-6", cards={"image:1": self.pic(), "video:1": self.video(160)}, form={"mode": "replace"})
        with mock.patch.object(ff, "tools", side_effect=gone):
            self.has("ffmpeg_missing", draft, BLOCK)
            self.hasnt("ffmpeg_missing", self.t2v())

    # ------------------------------------------------ confirm

    def test_long_pass(self) -> None:
        issue = self.has("long_pass", self.t2v(form={"seconds": 12}), CONFIRM)
        actions = {a["id"] for a in issue["actions"]}
        self.assertTrue({"windows", "seconds10", "keep"} <= actions, actions)
        self.hasnt("long_pass", self.t2v(form={"seconds": 10}))
        self.hasnt("long_pass", self.t2v(form={"seconds": 12, "window": {"on": True}}))
        issue = self.has("long_pass", self.replace(300), CONFIRM)
        actions = {a["id"] for a in issue["actions"]}
        self.assertTrue({"trim10", "by_cuts", "windows", "keep"} <= actions, actions)
        self.assertNotIn("seconds10", actions)
        self.hasnt("long_pass", self.replace(300, cards={"video:1": self.video(300, trim=[0, 10])}))

    def test_long_pass_in_md(self) -> None:
        self.hasnt("long_pass", self.md("0-10"))
        issue = self.has("long_pass", self.md("0-11"), CONFIRM)
        self.assertEqual({a["id"] for a in issue["actions"]}, {"segment", "keep"})
        self.assertEqual(issue["details"]["blocks"], [1])
        # 10 s plus a crossfade of 12 frames is 260 frames
        fade = {"range": "10-20", "keys": ["@pictures 1", "@transition crossfade frames=12"]}
        self.assertEqual(self.has("long_pass", self.md("0-10", fade), CONFIRM)["details"]["blocks"], [2])
        fade["keys"].append("@segment context,window=141,overlap=39")
        self.hasnt("long_pass", self.md("0-10", fade))
        cards = {"image:1": self.pic(), "video:1": self.video(480)}
        out = {"range": "0-15", "keys": ["@passthrough"], "prompt": ""}
        self.hasnt("long_pass", self.md(out, cards=cards))
        self.hasnt("long_pass", self.md("0-10", "10-22", film={"picks": [1]}))

    def test_window_parts(self) -> None:
        window = {"seconds": 10, "window": {"on": True}}
        issue = self.has("window_parts", self.t2v(form=window), CONFIRM)
        self.assertTrue({"back", "split_shots", "llm_parts", "keep"} <= {a["id"] for a in issue["actions"]})
        self.hasnt("window_parts", self.t2v("一\n\n||\n\n二", form=window))
        self.hasnt("window_parts", self.replace(240, form={"window": {"on": True}}))
        self.has("parts_one_window", self.t2v("一\n\n||\n\n二"), WARN)

    # ------------------------------------------------ warn

    def test_family_and_presets(self) -> None:
        self.has("family_mismatch", self.replace(models={"checkpoint": self.fake.checkpoints[1]}), WARN)
        self.hasnt("family_mismatch", self.t2v(models={"checkpoint": self.fake.checkpoints[1]}))
        check = self.app_check(self.replace(loras=[on(LORA_PIKA)]))
        self.assertEqual(check["effective"]["preset"], "pika6")
        self.assertEqual(check["effective"]["preset_name"], "Pika Flex 6 步")
        self.assertEqual(check["numbers"]["steps"], 6)
        self.assertIn("preset_changed", [i["code"] for i in check["issues"]])
        self.assertFalse([r for r in check["loras"] if r["from"] == "preset"], "the stacked one is used")
        self.has("accel_mix", self.replace(loras=[on(LORA_PIKA), on(LORA_REF)]), WARN)
        self.has("accel_mix", self.replace(form={"preset": "pika6"}, loras=[on(LORA_REF)]), WARN)
        self.has("accel_mix", self.replace(form={"preset": "std25"}, loras=[on(LORA_REF)]), WARN)
        self.has("accel_mix", self.t2v(loras=[on(LORA_FL)]), WARN)

    def test_audio_downgrades(self) -> None:
        silent = self.video(audio="")
        song, voice = self.card(media.wav(), "a.wav"), self.card(media.wav(1, 300), "b.wav")
        cases = {
            "silent video": self.replace(cards={"video:1": silent}),
            "no video": self.multi(),
            "several videos": self.multi({"image:1": self.pic(), "video:1": self.video(), "video:2": self.video(tag="2")}),
            "two songs": self.replace(cards={"audio:1": song, "audio:2": voice}),
        }
        for name, draft in cases.items():
            draft["form"]["audio"] = "forced"
            check = self.app_check(draft)
            self.assertEqual(check["effective"]["audio"], "generate", name)
            self.assertTrue(check["effective"]["audio_reason"], name)
            self.assertIn("audio_generated", [i["code"] for i in check["issues"]], name)
        self.assertEqual(self.app_check(self.replace(cards={"video:1": silent, "audio:1": song}))["effective"]["audio"],
                         "forced")
        self.hasnt("audio_generated", self.replace(form={"audio": "none"}))

    def test_sampling_notes(self) -> None:
        self.has("cfg_windows", self.t2v("一\n\n||\n\n二", form={"seconds": 10, "window": {"on": True}, "cfg": 3}), WARN)
        self.has("neg_inactive", self.t2v(form={"neg": "丑"}), WARN)
        self.hasnt("neg_inactive", self.t2v(form={"neg": "丑", "cfg": 3}))
        self.has("size_high", self.t2v(form={"side": 1088}), WARN)
        self.assertTrue(self.app_check(self.t2v(form={"side": 1088}))["numbers"]["side_high"])
        self.has("weight_syntax", self.t2v("(红色:1.2) 裙子"), WARN)

    def test_autofill(self) -> None:
        check = self.app_check(self.replace(form={"auto_fill": True}))
        self.assertTrue(check["effective"]["autofill"])
        self.assertIn("autofill_on", [i["code"] for i in check["issues"]])
        six = "subject_definitions:\n<Picture 1>"
        # T29: one finished part stops the fill for all
        for draft in (self.multi(form={"auto_fill": True}), self.replace(form={"auto_fill": True, "prompt": six}),
                      self.replace(form={"auto_fill": True, "prompt": f"换人\n\n||\n\n{six}"})):
            check = self.app_check(draft)
            self.assertFalse(check["effective"]["autofill"])
            self.assertTrue(check["effective"]["autofill_reason"])
            self.assertIn("autofill_off", [i["code"] for i in check["issues"]])

    def test_looks(self) -> None:
        self.has("looks_unused", self.replace(form={"looks": {"1": {"who": "女人"}}}), WARN)
        draft = self.replace(cards={"image:2": self.pic(2)}, form={
            "auto_fill": True, "prompt": "照 <Video 1> 的动作跳舞", "looks": {"2": {"place": "海边"}}})
        codes = self.codes(draft)
        self.assertTrue({"looks_env_dropped", "looks_unused"} & set(codes), codes)

    def test_cards(self) -> None:
        self.has("cards_unsent", self.t2v(cards={"image:1": self.pic()}), WARN)
        check = self.app_check(self.replace(cards={"image:3": self.pic(3)}, form={
            "prompt": "换衣服", "inpaint": {"on": True, "mask": "image:3"}}))
        self.assertIn("image:3", [u["card"] for u in check["cards"]["unsent"]])
        self.assertNotIn("image:3", check["cards"]["sent"])
        for unsent in check["cards"]["unsent"]:
            self.assertTrue(unsent["reason"])
        self.has("same_person_cards", self.replace(cards={"image:2": self.pic(2)}, form={"auto_fill": True}), WARN)
        song = self.card(media.wav(), "a.wav")
        self.has("desc_missing_audio", self.replace(cards={"audio:1": song}), WARN)
        self.hasnt("desc_missing_audio", self.replace(cards={"audio:1": {**song, "desc": "女声旁白"}}))

    def test_memory(self) -> None:
        draft = self.md(*[f"{i * 10}-{i * 10 + 10}" for i in range(8)], form={"md": {"render": "whole"}})
        self.has("memory", draft, WARN)
        self.hasnt("memory", self.t2v())

    def test_md_warnings(self) -> None:
        whole = {"form": {"md": {"render": "whole"}}}
        self.has("md_one_window", self.md("0-2", "2-5", **whole), WARN)
        self.has("md_block_unused", self.md("0-10", "10-10.5", "10.5-20", **whole), WARN)
        self.has("md_gap_included", self.md("0-5", "5-10", "10-15", film={"picks": [1, 3]}, **whole), WARN)
        cards = {"image:1": self.pic(), "image:2": self.pic(2)}
        self.has("md_union_pictures", self.md("0-5", {"range": "5-10", "keys": ["@pictures 2"]}, cards=cards, **whole), WARN)
        chained = {"range": "5-10", "keys": ["@pictures 1", "@continue"]}
        self.has("md_directive_ignored", self.md("0-5", chained, **whole), WARN)
        self.hasnt("md_directive_ignored", self.md("0-5", chained))
        self.has("md_directive_ignored", self.md("0-5", header="@aspect 2:3"), WARN)
        self.has("save_forced", self.md("0-5", form={"output": {"save": False}}), WARN)

    def test_film_plan(self) -> None:
        film = self.app_check(self.md("0-5", "5-10", film={"picks": [2]}))["film"]
        self.assertEqual([(b["n"], b["picked"]) for b in film["blocks"]], [(1, False), (2, True)])
        self.assertEqual(film["blocks"][0]["frames"], 124)
        self.assertEqual(film["join"], "none", "one block needs no join")
        self.assertEqual(self.app_check(self.md("0-5", "5-10"))["film"]["join"], "plugin")
        cards = {"image:1": self.pic(), "video:1": self.video(240)}
        film = self.app_check(self.md("0-5", "5-10", cards=cards, form={"mode": "replace", "audio": "forced"}))["film"]
        self.assertEqual((film["join"], film["sound"]), ("own", "source"))

    def test_output_example(self) -> None:
        self.assertEqual(self.app_check(self.t2v(form={"output": {"prefix": "甲/b:c?"}}))["output"]["example"][:6], "甲/b-c-")
        import time
        example = self.app_check(self.t2v(form={"output": {"prefix": "%date:yyyy-MM-dd%/v"}}))["output"]["example"]
        self.assertTrue(example.startswith(time.strftime("%Y-%m-%d") + "/v_"), example)

    def test_hash_only_for_a_fixed_seed(self) -> None:
        self.assertTrue(self.app_check(self.t2v())["hash"])
        self.assertFalse(self.app_check(self.t2v(seed={"mode": "random", "value": 1}))["hash"])

    def test_multistep_sampler_pins_the_blend(self) -> None:
        check = self.app_check(self.t2v("一\n\n||\n\n二", form={"seconds": 10, "window": {"on": True}, "sampler": "dpmpp_2m"}))
        self.assertEqual(check["effective"]["blend"], "pin")

    def test_routes(self) -> None:
        reply = self.http.post("/api/preflight", {"draft": self.t2v(), "fill": True})
        self.assertEqual(reply.status, 200, reply)
        self.assertTrue(reply.json["ok"])
        self.assertIn("清晨", reply.json["prompt_final"])
        reply = self.http.post("/api/comfy/fill_preview", {"draft": self.replace(form={
            "auto_fill": True, "prompt": "换人\n\n||\n\n再换人"})})
        self.assertEqual(reply.status, 200, reply)
        self.assertEqual(len(reply.json["parts"]), 2)

    def test_prompt_stale_and_failed(self) -> None:
        if self.app.prompts is None:
            self.skipTest("no prompt engine")
        import hashlib
        draft = self.replace(form={"prompt": "subject_definitions:\n坏的 <Picture 1>"})
        stamp = {"job": "x", "profile": "swap.short", "skill": "feihou-h3-motion-ultra", "version": "1.4.0", "mode": "replace",
                 "remake": False, "cards": [], "trim": [0, 1], "frames": 999, "windows": 1, "audio": "forced",
                 "ratio": "16:9", "prompt_sha": hashlib.sha256(draft["form"]["prompt"].encode()).hexdigest()}
        draft["stamp"] = stamp
        issues = self.has("prompt_failed", draft, CONFIRM)
        self.assertTrue(issues["actions"])
        self.has("prompt_stale", draft, WARN)


@needs_ffmpeg
class Engine(AppCase):
    needs = ("assets", "media", "comfy", "catalog")

    def test_engine_missing(self) -> None:
        self.fake.runtime = {"ready": False, "error": "找不到", "release": "", "notes": []}
        wait(lambda: self.app.comfy.status["tela"]["state"] == "missing", what="engine state missing")
        self.assertIn("engine_missing", self.codes(self.t2v(), "block"))

    def test_offline_keeps_the_other_checks(self) -> None:
        self.assertNotIn("comfy_offline", self.codes(self.t2v()))
        self.fake.offline()
        wait(lambda: not self.app.comfy.online, what="offline")
        codes = self.codes(self.t2v("", models={"checkpoint": "nope"}), "block")
        self.assertIn("comfy_offline", codes)
        self.assertIn("prompt_empty", codes)
        self.assertIn("checkpoint_missing", codes, "checked with the cached catalog")
        self.assertTrue(self.http.get("/api/catalog").json["offline"])
        self.assertTrue(self.http.get("/api/catalog").json["catalog"])


def short_name_is_ascii(path) -> bool:
    if os.name != "nt":
        return False
    import ctypes
    buffer = ctypes.create_unicode_buffer(1024)
    ctypes.windll.kernel32.GetShortPathNameW(str(path), buffer, 1024)
    return bool(buffer.value) and buffer.value.isascii()
