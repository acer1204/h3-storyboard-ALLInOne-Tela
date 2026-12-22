"""8.1 and C5, C6: the graph of every mode."""
from __future__ import annotations

import json

from .base import SharedCase, md_text, module, needs_ffmpeg
from .parallel import load_tests

JOB = "6f0f2d0e-6a51-4f0e-9d0a-0c5a4f1f7b21"
STYLE = "MiniMax H3\\style_a.safetensors"
OTHER = "MiniMax H3\\style_b.safetensors"


@needs_ffmpeg
class Graphs(SharedCase):
    needs = ("assets", "media", "comfy", "catalog")

    def build(self, draft: dict, *, seed: int = 42, run: dict | None = None):
        graph = module("graph")
        draft = module("forms").normalize(draft)
        check = self.app_check(draft)
        self.issues = [i["code"] for i in check["issues"]]
        built = graph.build(self.app, draft, check, job_id=JOB, seed=seed, run=run)
        studio = built.prompt[built.studio_node]
        self.assertEqual(studio["class_type"], "FeiHouEasyH3TelaStudio")
        self.assertIsInstance(studio["inputs"]["studio"], str)
        self.assertIsInstance(studio["inputs"]["studio_media"], str)
        self.form = json.loads(studio["inputs"]["studio"])
        self.cards = json.loads(studio["inputs"]["studio_media"])
        self.models = next(n for n in built.prompt.values() if n["class_type"] == "FeiHouEasyH3TelaModels")["inputs"]
        self.inputs = studio["inputs"]
        return built

    def slots(self) -> list[int]:
        return [c["slot"] for c in self.cards]

    # ---------------------------------------------------- C5

    def test_c5a_multi(self) -> None:
        video = self.video(240, trim=[2.5, 7.0], opts={"fps": 24, "size": "720P"})
        draft = self.draft("multi", form={"prompt": "<Picture 1> 在 <Picture 2> 里做 <Video 1> 的动作。",
                                          "looks": {"1": {"who": "女人"}, "2": {"place": "海边", "scene": True}}},
                           cards={"image:1": self.picture(1), "image:2": self.picture(2), "video:1": video},
                           loras=[{"on": True, "lora": STYLE, "strength": 0.8},
                                  {"on": False, "lora": OTHER, "strength": 1.0}])
        built = self.build(draft)
        self.assertEqual(self.form["mode"], "multi")
        self.assertEqual((self.form["preset"], self.form["follow"], self.form["audio"]), ("turbo8", True, "forced"))
        self.assertEqual(self.form["looks"]["1"]["who"], "女人")
        self.assertEqual(self.slots(), [1, 2, 10])
        self.assertEqual([c["media_type"] for c in self.cards], ["image", "image", "video"])
        clip = self.cards[2]
        self.assertEqual(clip["trim"], "00:02:500-00:07:000")
        self.assertEqual((clip["opts"]["skip"], clip["opts"]["cap"], clip["opts"]["fps"], clip["opts"]["size"]),
                         (60, 108, 24, "720P"))
        for card in self.cards:
            self.assertRegex(card["path"], r"^h3tela/[0-9a-f]{16}\.(png|mp4)$")
        stack = [n for n in built.prompt.values() if n["class_type"] == "FeiHouEasyH3LoraStack"]
        self.assertEqual(len(stack), 1)
        rows = [r for r in stack[0]["inputs"].values() if r["on"]]
        self.assertEqual(rows, [{"on": True, "lora": STYLE, "strength": 0.8, "bypass": False}])
        self.assertIn("lora_stack", self.models)
        self.assertEqual((self.models["vram_budget"], self.models["tela_path"], self.models["text_encoder"],
                          self.models["spark"]), ("自动", "", "自动", "开"))
        self.assertEqual(self.models["checkpoint"], self.fake.checkpoints[0])
        self.assertEqual(self.inputs["seed"], 42)
        self.assertEqual(len(built.assets), 3)

    def test_frame_rate_of_the_card(self) -> None:
        video = self.video(240, trim=[2.5, 7.0], opts={"fps": 30, "size": "480P"})
        self.build(self.draft("replace", cards={"image:1": self.picture(), "video:1": video}))
        opts = self.cards[-1]["opts"]
        self.assertEqual((opts["skip"], opts["cap"], opts["size"]), (75, 135, "480P"))

    def test_c5b_replace_with_own_result(self) -> None:
        from . import media
        media.write(self.fake.output / "EasyH3_TelaStudio" / "own.mp4", media.clip(73, 96, 54))
        ref = {"src": "output", "path": "EasyH3_TelaStudio/own.mp4"}
        video = {"file": ref, "name": "own.mp4", "info": self.app.media.info(ref)}
        draft = self.draft("replace", cards={"image:1": self.picture(), "video:1": video},
                           form={"face": {"mode": "white", "region": "face", "depth": 3}})
        built = self.build(draft)
        self.assertEqual(self.cards[1]["path"], "EasyH3_TelaStudio/own.mp4 [output]")
        self.assertEqual(self.cards[1]["trim"], "")
        self.assertNotIn("opts", self.cards[1])
        self.assertEqual((self.form["face"]["mode"], self.form["face"]["region"], self.form["face"]["depth"],
                          self.form["face_blur"]), ("white", "face", 3, "关"))
        self.assertNotIn("lora_stack", self.models)
        self.assertFalse([n for n in built.prompt.values() if n["class_type"] == "FeiHouEasyH3LoraStack"])

    def test_c5c_first_last(self) -> None:
        cards = {f"image:{n}": self.picture(n) for n in (1, 2, 5)}
        cases = {(1, 2): [1, 2], (5, 0): [5], (0, 2): [2], (2, 2): [2], (0, 0): []}
        for (first, last), slots in cases.items():
            form = {"first": first, "last": last, "ratio": "16:9" if not first else "auto"}
            self.build(self.draft("fl", form=form, cards=cards))
            self.assertEqual((self.form["first"], self.form["last"], self.slots()), (first, last, slots))
            self.assertEqual(self.form["audio"], "generate")

    def test_c5d_t2v(self) -> None:
        self.build(self.t2v(cards={"image:1": self.picture()}))
        self.assertEqual(self.inputs["studio_media"], "[]")
        self.assertEqual((self.form["mode"], self.form["first"], self.form["last"], self.form["face"]["mode"]),
                         ("t2v", 0, 0, "off"))

    def test_c5e_windows(self) -> None:
        draft = self.t2v("第一个窗口\n\n||\n\n第二个窗口",
                         form={"seconds": 10, "window": {"on": True}, "neg": "丑", "cfg": 3})
        self.build(draft)
        self.assertEqual(self.form["window"]["frames"], 141)
        self.assertIn("\n\n||\n\n", self.form["prompt"])
        self.assertEqual(self.form["neg"], "")                              # T31
        self.assertEqual(self.form["seconds"], 10)

    def test_c5f_md_whole_copies_the_segment(self) -> None:
        md = md_text({"range": "0-5", "keys": ["@pictures 1", "@segment context,window=192,overlap=39"]}, "5-12")
        draft = self.md_draft(md, cards={"image:1": self.picture()}, form={"md": {"render": "whole"}})
        self.build(draft)
        self.assertEqual((self.form["window"]["on"], self.form["window"]["frames"], self.form["window"]["overlap"]),
                         (True, 192, 39))                                   # T22
        self.assertEqual(self.form["md"]["render"], "whole")
        self.assertIn(f"# webui-job: {JOB}", self.form["md"]["text"])
        self.assertEqual((self.form["md"]["start"], self.form["md"]["numbers"]), ("顺序生成", "1!"))

    def test_c5g_md_blocks(self) -> None:
        md = md_text("0-5", {"range": "5-10", "keys": ["@pictures 1", "@continue"]}, "10-13")
        draft = self.md_draft(md, cards={"image:1": self.picture()},
                              form={"md": {"edits": {"2": "改过的"}, "numbers": "77", "start": "手动设置"},
                                    "output": {"save": False}})
        built = self.build(draft)
        self.assertEqual((self.form["md"]["start"], self.form["md"]["numbers"]), ("顺序生成", "1!"))
        self.assertTrue(self.form["output"]["save"])
        self.assertIn("save_forced", self.issues)
        self.assertEqual(self.form["md"]["edits"], {"2": "改过的"})
        self.assertFalse(self.form["window"]["on"])                         # T23
        self.assertFalse(self.form["auto_fill"])
        self.assertEqual(self.form["prompt"], "")
        self.assertEqual(built.md_text, self.form["md"]["text"])
        draft["film"]["picks"] = [1, 3]
        self.build(draft)
        self.assertEqual((self.form["md"]["start"], self.form["md"]["numbers"]), ("手动设置", "1,3"))
        run = {"md_text": built.md_text, "start": "顺序生成", "numbers": "2", "merge": False}
        self.build(draft, run=run)
        self.assertEqual((self.form["md"]["text"], self.form["md"]["numbers"], self.form["md"]["merge"]),
                         (built.md_text, "2", False))

    # ---------------------------------------------------- C6 and the T-rows

    def pair(self, **more) -> dict:
        return {"image:1": self.picture(1), "video:1": self.video(), **more}

    def test_c6_extras(self) -> None:
        cards = self.pair(**{"image:3": self.picture(3)})
        self.build(self.draft("replace", cards=cards, form={
            "prompt": "换掉衣服", "inpaint": {"on": True, "mask": "image:3", "grow": 8, "feather": 12}}))
        self.assertEqual(self.form["audio"], "none", "the plugin cannot send the source sound here, it is added later")
        self.assertEqual((self.form["inpaint"]["on"], self.form["inpaint"]["mask"], self.form["inpaint"]["grow"]),
                         (True, "image:3", 8))
        self.assertIn(3, self.slots())
        self.build(self.draft("replace", cards=self.pair(), form={
            "cn": {"on": True, "file": "model_patches/h3_cn.safetensors", "src": "edges"}}))
        self.assertEqual((self.form["cn"]["src"], self.form["cn"]["file"]), ("edges", "model_patches/h3_cn.safetensors"))
        for up in ({"mode": "latent", "file": "latent_upscale_models/h3_up.safetensors", "how": "split", "s1": 7, "s2": 1},
                   {"mode": "latent", "file": "latent_upscale_models/h3_up.safetensors", "how": "refine", "denoise": 0.5},
                   {"mode": "pixel", "pixel": "relayvsr-x2"}, {"mode": "pixel", "pixel": "seedvr2", "tile": 256}):
            self.build(self.t2v(form={"up": up}))
            self.assertEqual({k: self.form["up"][k] for k in up}, up)

    def test_refmods_and_dials(self) -> None:
        refmods = [{"file": "refmods/hero.safetensors", "strength": 0.7, "copies": 2}]
        dials = [{"file": "dials/h3_aura.safetensors", "strength": -2, "hold": True}]
        self.build(self.draft("multi", cards={"image:1": self.picture()},
                              form={"refmods": refmods, "dials": dials, "ratio": "16:9"}))
        self.assertEqual(self.form["refmods"], [{**refmods[0], "name": "hero"}])
        self.assertEqual(self.form["dials"], dials)
        self.build(self.t2v(form={"refmods": refmods, "dials": dials, "inpaint": {"on": True, "mask": "image:1"},
                                  "face": {"mode": "white"}, "ref_size": "max", "output": {"compare": True}}))
        self.assertEqual((self.form["refmods"], self.form["dials"]), ([], dials))
        self.assertEqual((self.form["inpaint"]["on"], self.form["face"]["mode"], self.form["ref_size"],
                          self.form["output"]["compare"]), (False, "off", "match", False))

    def test_remake(self) -> None:
        cards = self.pair(**{"audio:1": self.card(module_media().wav(), "a.wav")})
        draft = self.draft("replace", cards=cards, form={"steps": 12, "cfg": 3, "sampler": "lcm", "shift_v": 5,
                                                         "shift_a": 2, "follow": False})
        draft["models"]["checkpoint"] = self.fake.checkpoints[2]
        self.build(draft)
        self.assertEqual((self.form["preset"], self.form["follow"]), ("remake", True))
        self.assertEqual([self.form[k] for k in ("steps", "cfg", "sampler", "shift_v", "shift_a")], [""] * 5)   # T32
        self.assertNotIn(13, self.slots())

    def test_tags_are_sent_in_the_spelling_of_the_plugin(self) -> None:
        # the plugin renumbers only `<Picture N>`: another spelling would point to a wrong reference
        cards = {"image:3": self.picture(3)}
        form = {"ratio": "16:9", "prompt": "<picture3> 走路"}
        self.build(self.draft("multi", cards=cards, form=form))
        self.assertEqual(self.form["prompt"], "<Picture 3> 走路")
        text = md_text({"range": "0-3", "prompt": "< Picture 3 > 走路"}, "3-6", header="@aspect 16:9")
        built = self.build(self.md_draft(text, cards=cards, form={"md": {"edits": {"2": "<PICTURE 3> 坐下"}}}))
        self.assertIn("\n<Picture 3> 走路", built.md_text)
        self.assertEqual(self.form["md"]["edits"], {"2": "<Picture 3> 坐下"})

    def test_no_cfg_with_the_windows_of_a_segment(self) -> None:
        # with a CFG above 1 the plugin adds its own negative prompt, which windows from @segment leave in the request
        text = md_text({"range": "0-10", "keys": ["@segment context,window=124,overlap=39"]}, header="@aspect 16:9")
        self.build(self.md_draft(text, cards=self.pair(), form={"cfg": 3, "neg": "bad", "auto_fill": True}))
        self.assertEqual((self.form["cfg"], self.form["neg"]), ("", ""))

    def test_main_model_of_a_draft_without_one(self) -> None:
        ref, fl, remake, other = self.fake.checkpoints[:4]
        remix = "MiniMax H3\\FeiHou_MiniMax-H3_Remix_Animate_v2_pruned.safetensors"
        catalog, known = self.app.catalog, list(self.fake.checkpoints)
        self.addCleanup(catalog.refresh)
        self.addCleanup(self.fake.checkpoints.__setitem__, slice(None), known)

        def offer(*names: str) -> None:
            self.fake.checkpoints[:] = names
            catalog.refresh()

        offer(other, remake, fl, ref, remix)
        self.assertEqual([catalog.default_checkpoint(m) for m in ("multi", "replace", "fl", "t2v")], [remix] * 4,
                         "the author's model in every mode")
        self.assertEqual({d["models"]["checkpoint"] for d in catalog.answer()["defaults"].values()}, {remix})
        offer(other, remake, fl, ref)
        self.assertEqual([catalog.default_checkpoint(m) for m in ("multi", "replace", "fl", "t2v")], [ref, ref, fl, fl])
        offer(other, remake, "MiniMax H3\\hybrid_fl2va_ref2va_pruned.safetensors", ref)
        self.assertEqual([catalog.default_checkpoint(m) for m in ("replace", "t2v")],
                         [ref, "MiniMax H3\\hybrid_fl2va_ref2va_pruned.safetensors"])
        offer(remake, ref, other)
        self.assertEqual([catalog.default_checkpoint(m) for m in ("fl", "t2v")], ["", ref])
        offer(remix, *known)
        self.build(self.draft("replace", cards=self.pair(), models={"checkpoint": ""}))
        self.assertEqual(self.models["checkpoint"], remix)
        self.assertNotIn("family_mismatch", self.issues)
        self.build(self.draft("replace", cards=self.pair(), models={"checkpoint": other}))
        self.assertEqual(self.models["checkpoint"], other, "a choice of the user stays")

    def test_the_form_is_complete_and_blanks_are_strings(self) -> None:
        self.build(self.t2v())
        from .test_forms import STUDIO_KEYS
        self.assertTrue(STUDIO_KEYS <= set(self.form))
        self.assertEqual([self.form[k] for k in ("sampler", "steps", "cfg", "shift_v", "shift_a")], [""] * 5)

    def test_lora_priority_recipe_must_and_triggers(self) -> None:
        http = self.http
        rev = http.get("/api/settings").json["rev"]
        values = {"lora_must": {"loras": [{"lora": OTHER, "strength": 0.3}], "words": "mustword"},
                  "lora_recipes": [{"id": "r1", "name": "配方", "words": "recipeword",
                                    "loras": [{"lora": OTHER, "strength": 0.6}, {"lora": STYLE, "strength": 0.9}]}]}
        reply = http.patch("/api/settings", {"base_rev": rev, "set": values, "delete": []})
        self.assertEqual((reply.status, reply.json.get("rejected")), (200, []), reply)
        self.addCleanup(lambda: http.patch("/api/settings", {"base_rev": http.get("/api/settings").json["rev"], "set": {},
                                                             "delete": list(values)}))
        draft = self.t2v(recipe="r1", loras=[{"on": True, "lora": STYLE, "strength": 0.5}])
        rows, words = module("loras").expand(self.app, module("forms").normalize(draft))
        self.assertEqual({(r["lora"], r["strength"], r["from"]) for r in rows},
                         {(STYLE, 0.5, "stack"), (OTHER, 0.6, "recipe")})
        self.assertIn("recipeword", words)
        self.assertIn("mustword", words)
        self.build(draft)
        self.assertIn("recipeword", self.form["prompt"])
        self.assertEqual(self.form["prompt"].count("recipeword"), 1)
        draft["triggers"] = False
        self.build(draft)
        self.assertNotIn("recipeword", self.form["prompt"])

    def test_hash(self) -> None:
        one = self.build(self.t2v()).hash
        self.assertEqual(self.build(self.t2v()).hash, one)
        self.assertNotEqual(self.build(self.t2v(), seed=43).hash, one)
        self.assertNotEqual(self.build(self.t2v("别的")).hash, one)

    def test_profile_changes_only_for_what_reloads(self) -> None:
        base = self.build(self.t2v()).profile
        self.assertEqual(self.build(self.t2v("别的", form={"seconds": 3, "steps": 5}), seed=1).profile, base)
        self.assertNotEqual(self.build(self.t2v(form={"preset": "std25"})).profile, base)
        self.assertNotEqual(self.build(self.t2v(models={"spark": "关"})).profile, base)
        self.assertNotEqual(self.build(self.t2v(loras=[{"on": True, "lora": STYLE, "strength": 1}])).profile, base)

    def test_body(self) -> None:
        built = self.build(self.t2v())
        body = module("graph").body(built, job_id=JOB, prompt_id="p", client_id="c")
        self.assertEqual((body["prompt_id"], body["client_id"]), ("p", "c"))
        self.assertEqual(body["extra_data"]["extra_pnginfo"]["workflow"]["id"], JOB)
        self.assertNotIn("workflow_metadata", {k for k, v in body.items() if v != {"workflow_id": JOB}})


def module_media():
    from . import media
    return media
