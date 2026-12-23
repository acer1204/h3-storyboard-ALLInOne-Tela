"""Prompt and film cases found in review: wild spellings of times and markers, dialogue in scripts, simplified requests."""
from __future__ import annotations

import io
import unittest
import zipfile

from h3tela import numbers
from h3tela.films import replace, story
from h3tela.prompts import validate, windows_text

from . import fake_llm, media
from .base import AppCase, needs_ffmpeg, wait
from .fake_llm import six_sections
from .parallel import load_tests
from .test_chain import pack_zip, shots
from .test_films import story_answers
from .test_prompt import PromptCase, spec


def ref(**changes):
    return spec(**{"profile": "ref", "tags": ["<Picture 1>"], "must_tags": ["<Picture 1>"], "audio": "generate", **changes})


class WildSpelling(unittest.TestCase):
    """What a model writes in another form is tidied or reported, never passed on as rubbish."""

    def shots(self, text: str, **changes) -> tuple[list[str], set[str]]:
        found = validate.check(text, ref(**changes))
        body = validate.field_of(found["text"], "detailed_description")
        return [line[:40] for line in body.split("\n") if line.startswith("[Shot")], {e["code"] for e in found["errors"]}

    def test_a_time_range_after_the_shot(self) -> None:
        good = six_sections(video=False, shots=2, times=["00:02.500,"])
        for wild in ("(00:02.500-00:05.000) ", "[00:02.500 - 00:05.000]：", "00:02.500-00:05.000，", "At 00:02.500–00:05.000, ",
                     "(2.5-5秒) ", "(2.5s-5s) ", "(At 00:02.500) ", "\nAt 00:02.500, "):
            heads, errors = self.shots(good.replace("[Shot 2] At 00:02.500, ", f"[Shot 2] {wild}")
                                       .replace("[Shot 1] ", "[Shot 1] (00:00-00:02.5) "), shots=2, time_rule="cuts")
            self.assertEqual(errors, set(), wild)
            self.assertTrue(heads[0].startswith("[Shot 1] <Subject 1>"), heads)
            self.assertTrue(heads[1].startswith("[Shot 2] At 00:02.500, <Subject 1>"), heads)

    def test_splitting_by_shot_reads_the_same_times(self) -> None:
        for wild in ("At 00:06.000, ", "00:06-00:12 ", "(00:06-00:12) ", "[00:06.000-00:12.000] ", "(6-12秒) ", "At 6s, ",
                     "\nAt 00:06.000, "):
            found = windows_text.split_shots(f"detailed_description:\n[Shot 1] 她走进来。\n[Shot 2] {wild}她坐下。",
                                             numbers.window_table(362, 141, 39))
            self.assertIn("[Shot 2] At 00:01.750, 她坐下。", found["text"], wild)      # window 2 starts at 4.25 s

    def test_no_time_is_left_without_a_time_rule(self) -> None:
        good = six_sections(video=False)
        heads, errors = self.shots(good.replace("[Shot 1] ", "[Shot 1] 00:00-00:05 "))
        self.assertEqual((heads[0][:20], errors), ("[Shot 1] <Subject 1>", set()))
        for wild in ("在00:03处", "从 1s-2s 时"):
            self.assertIn("S8", self.shots(good.replace("走到窗前", f"{wild}走到窗前"))[1], wild)
        self.assertNotIn("S8", self.shots(good.replace("走到窗前", "走到 1200:600 的窗前"))[1])

    def test_shot_and_field_names_with_other_marks(self) -> None:
        good = six_sections(video=False)
        for wild in ("Shot 1: ", "镜头1：", "[镜头 1] "):
            heads, errors = self.shots(good.replace("[Shot 1] ", wild))
            self.assertEqual((heads[0][:20], errors), ("[Shot 1] <Subject 1>", set()), wild)
        numbered = good
        for n, name in enumerate(validate.SIX, 1):
            numbered = numbered.replace(f"{name}:", f"**{n}. {name}**:")
        self.assertEqual(self.shots(numbered)[1], set())

    def test_retention_lines(self) -> None:
        good = six_sections(video=False)
        line = "<Subject 1>: attribute_transfer - 保留脸和衣服。"
        self.assertIn(line, good)
        for wild in (line + "<Subject 1> 是主角，衣服不变。", "<Subject 1>: attribute_transfer 保留脸和衣服。",
                     "<Subject 1>: attribute_transfer（脸和衣服）"):
            self.assertEqual(self.shots(good.replace(line, wild))[1], set(), wild)
        self.assertIn("S5", self.shots(good.replace(line, "<Subject 1>: 保留脸和衣服。"))[1])

    def test_sounds_are_not_thrown_away_with_a_wrong_tag(self) -> None:
        found = validate.check(six_sections(video=False).replace("轻微的风声。", "风声，直接使用 <Audio 1>。"), ref())
        self.assertIn("S13", {e["code"] for e in found["errors"]})
        self.assertIn("风声", validate.field_of(found["text"], "overall_soundscape"))

    def test_expression_line_beside_the_shot(self) -> None:
        text = validate.check("subject_definitions:\nx\n\ndetailed_description:\n[Shot 1] [00:00-00:02.5] She smiles.\n[00:02.5-00:05] "
                              "She nods.", spec(profile="swap.remake", timed=True, lang="en"))["text"]
        self.assertIn("\n[00:00.00-00:02.50] She smiles.\n[00:02.50-00:05.00] She nods.", text)


class Dialogue(unittest.TestCase):
    def lines(self, text: str) -> list[tuple[str, str]]:
        return [(line["speaker"], line["text"]) for line in story.find_lines([text])]

    def test_only_what_is_spoken(self) -> None:
        for text, want in {
            "小明：「你好。」": [("小明", "你好。")],
            "小明：你好。": [("小明", "你好。")],
            "小明：「你好。」他轉身離開。": [("小明", "你好。")],
            "小明：「走吧。」「好。」": [("小明", "走吧。"), ("小明", "好。")],
            "小紅：「你在哪？」小明（低聲）：「在這。」": [("小紅", "你在哪？"), ("小明", "在這。")],
            "小明：（低聲）快走！": [("小明", "快走！")],
            "小明：快走！（轉身離開）": [("小明", "快走！")],
            "小明：（轉身離開）": [],
            "https://example.com/a": [],
        }.items():
            self.assertEqual(self.lines(text), want, text)

    def test_a_line_written_out_in_simplified_characters_is_the_same(self) -> None:
        raw = {"cast": [{"id": "C1", "name": "小明"}], "scenes": [{"source": [1], "beats": [
            {"who": "C1", "do": "说话", "line": "你怎么在这里？", "locked": True}]}]}
        script, found = story.clean_script(raw, [{"source": 1, "speaker": "小明", "text": "你怎麼在這裡？"}], 1, set(), "locked")
        self.assertEqual((script["scenes"][0]["beats"][0]["line"], found), ("你怎麼在這裡？", []))


class RemakeWindows(unittest.TestCase):
    def test_blocks_longer_than_one_remake_window(self) -> None:
        self.assertEqual(replace.segment_for("swap.remake", 0, 10, 243), {"kind": "context", "window": 192, "overlap": 39})
        self.assertIsNone(replace.segment_for("swap.remake", 0, 8, 243))
        self.assertIsNone(replace.segment_for("swap.long", 0, 10, 243))
        self.assertEqual(replace.segment_for("swap.long", 0, 12, 243)["window"], 141)


@needs_ffmpeg
class SimplifiedRequests(PromptCase):
    """F133: what the user wrote in traditional characters reaches the model in simplified ones."""

    def traditional(self) -> list[str]:
        from h3tela.prompts.hans import to_hans
        out = []
        for body in self.llm.requests:
            text = fake_llm.user_text(body)
            out += [line for line in text.split("\n") if to_hans(line) != line]
        return out

    def run_asks(self, job_id: str) -> dict:
        seen = 0
        while True:
            job = wait(lambda: (j := self.pjob(job_id))["state"] in ("done", "error", "needs_input") and j["rev"] > seen and j, 25, "job")
            if job["state"] != "needs_input":
                return job
            seen, data = job["rev"], job["ask"]["data"]
            if job["ask"]["step"] == "blocks":
                for block in data["blocks"]:
                    block["note"], block["action"], block["roles"] = "讓她轉過頭來", "swap", [data["roles"][0]["id"]]
                data["roles"][0].update(cards=["image:1"], keep=False)
            keys = {"script": ("script",), "shots": ("shots",), "blocks": ("blocks", "roles")}[job["ask"]["step"]]
            reply = self.http.post(f"/api/prompt/jobs/{job_id}/answer", {
                "step": job["ask"]["step"], "base_rev": job["rev"], "data": {k: data[k] for k in keys}})
            self.assertEqual(reply.status, 200, reply)

    def test_story(self) -> None:
        choices = self.http.get("/api/films/choices").json
        draft = self.draft("story", cards={"image:1": self.picture(role="person", desc="小林醫師")}, ai={"wish": "畫面要溫暖"})
        draft["film_in"].update({"text": "清晨，小林走進房間，打開窗戶。\n她坐到桌邊，看著窗外的雨。", "seconds": 12, "shots": 2,
                                 "dialogue": "none", **{k: choices[k][0]["id"] for k in ("narrative", "genre")}, "visual": "custom",
                                 "custom": {**draft["film_in"]["custom"], "visual": {"label": "紙雕動畫", "detail": "紙張層疊，邊緣銳利"}}})
        self.llm.answers = story_answers
        job = self.run_asks(self.create(draft, "story_film")["id"])
        self.assertEqual(job["state"], "done", job["error"])
        self.assertEqual(self.traditional(), [])
        written = [b for b in self.llm.requests if not fake_llm.schema_of(b)]
        self.assertTrue(written and all("dr.visual=custom" in fake_llm.system_text(b) for b in written), "the skill's section 自定义")

    def test_replacement(self) -> None:
        def answers(body: dict):
            schema = fake_llm.schema_of(body)
            if "people" in (schema or {}).get("properties", {}):
                found = fake_llm.instance(schema)
                found["people"] = [{**found["people"][0], "id": "p1"}]
                return found
            return None

        self.llm.answers = answers
        draft = self.draft("rfilm", cards={"image:1": self.picture(role="person", desc="小林醫師"), "video:1": self.video(73, audio="")},
                           ai={"wish": "換成圖一的人"})
        job = self.run_asks(self.create(draft, "replace_film")["id"])
        self.assertEqual(job["state"], "done", job["error"])
        self.assertTrue(any("让她转过头来" in fake_llm.user_text(b) or "讓她轉過頭來" in fake_llm.user_text(b) for b in self.llm.requests))
        self.assertEqual(self.traditional(), [])


class PackErrors(AppCase):
    needs = ("packs", "media", "comfy")

    def test_what_our_reading_dropped_stays_an_error(self) -> None:
        """The plugin never sees the values that we could not use, so its yes must not clear them."""
        for change in ({"transition": "fade"}, {"refs": ["hero"] * 10}, {"aspect_ratio": "5:4"}, {"audio_references": "x"}):
            pack = self.http.call("POST", "/api/packs?name=a.zip", raw=pack_zip([shots(2)[0], {**shots(2)[1], **change}])).json
            self.assertEqual([e["id"] for e in pack["errors"]], ["S2"], change)
            reply = self.http.post(f"/api/packs/{pack['id']}/prepare", {"lang": "zh", "transitions": {}})
            self.assertEqual((reply.status, reply.code), (422, "preflight_failed"), change)
            after = self.http.get(f"/api/packs/{pack['id']}").json
            self.assertEqual((after["errors"], after["prepared"]), (pack["errors"], None), change)

    def test_an_edited_folder_is_read_again(self) -> None:
        folder = self.tmp / "packs" / "one"
        page = lambda rows: zipfile.ZipFile(io.BytesIO(pack_zip(rows))).read("shotlist.html")      # noqa: E731
        media.write(folder / "shotlist.html", page(shots(2)))
        media.write(folder / "img" / "hero.png", media.png())
        self.http.patch("/api/config", {"set": {"pack_roots": [str(folder.parent)]}})
        pack = self.http.post("/api/packs/folder", {"path": str(folder)}).json
        prepare = lambda: self.http.post(f"/api/packs/{pack['id']}/prepare", {"lang": "zh", "transitions": {}})     # noqa: E731
        self.assertEqual(prepare().status, 200)
        media.write(folder / "shotlist.html", page([{**shots(2)[0], "prompt_zh": "新的画面 <Picture 1>"}, shots(2)[1]]))
        reply = prepare()
        self.assertEqual((reply.status, reply.json["shots"][0]["prompt_zh"]), (200, "新的画面 <Picture 1>"), reply)


if __name__ == "__main__":
    unittest.main()


class AfterTheLastField(unittest.TestCase):
    """Rules of the user that speak of other outputs must not leave them behind the prompt."""

    def clean(self, tail: str, **more) -> str:
        from h3tela.prompts import validate
        text = ("integrated_multimodal_description:\n[Shot 1] 女子坐在桌前，慢慢举起酒杯，看着镜头微笑。\n\n"
                "overall_soundscape:\n餐具碰撞声。\n\nnon_diegetic_music:\n缓慢的萨克斯。")
        spec = validate.Spec(unit=1, profile="frames", seconds=10, audio="generate")
        return validate.check(text + tail, spec, **more)["text"].split("non_diegetic_music:\n")[1]

    def test_other_outputs_go(self) -> None:
        for tail in ("\n\nfacts：\n1. 女性：画面中央。\n\nhappening：\n女性握着酒杯。", "\n\nHuman: \n好的，这是提示词正文：", "\n\n剧情分支：\n1. 举杯"):
            self.assertEqual(self.clean(tail), "缓慢的萨克斯。", tail)

    def test_a_hand_edit_is_never_cut(self) -> None:
        self.assertIn("facts", self.clean("\n\nfacts：\n我自己寫的", by_hand=True))

    def test_the_music_itself_stays(self) -> None:
        for tail in ("\n\n节奏：每分钟 70 拍。", "\n低音线条：很轻。", "\n\n后半段加入鼓声。",
                     "\n\n第二段音乐：\n轻快的弦乐", "\n\nFrom 5 s on:\nfaster strings", "\n\n乐器：\n钢琴和弦乐，后面加入鼓。"):
            self.assertTrue(self.clean(tail).endswith(tail.strip()), tail)


class WrittenForSomethingElse(unittest.TestCase):
    """`stamp`: what counts as a prompt for other pictures, another wish or other options."""

    def draft(self, mode: str = "fl", ws: str = "") -> dict:
        from h3tela import forms
        draft = forms.default_draft(ws or mode)

        def card(name: str) -> dict:
            return {**forms.default_card(), "file": {"src": "asset", "path": name * 64 + ".png"}}

        draft["cards"] = {"image:1": card("a"), "image:2": card("b")}
        draft["form"].update(mode=mode, prompt="integrated_multimodal_description: x", first=1, last=2)
        draft["ai"]["wish"] = "揮手"
        return draft

    def stamped(self, **more) -> dict:
        from h3tela.prompts import stamp
        draft = self.draft(**more)
        draft["stamp"] = stamp.make(draft, "frames", "1", 1, "generate", job="j")
        self.assertEqual((stamp.swapped(draft), stamp.wish_changed(draft), stamp.options_changed(draft)), ([], False, False))
        draft["form"]["prompt"] += "<d>[Chinese] </d>"
        return draft

    def test_the_place_of_a_frame_counts(self) -> None:
        from h3tela.prompts import stamp
        for first, last in ((2, 1), (2, 0), (1, 0)):
            draft = self.stamped()
            draft["form"].update(first=first, last=last)
            self.assertTrue(stamp.swapped(draft), (first, last))
        self.assertIn("首幀和尾幀互換", "".join(stamp.stale({**draft, "form": {**draft["form"], "first": 2, "last": 1}}, {})))

    def test_wish_and_options(self) -> None:
        from h3tela.prompts import stamp
        draft = self.stamped()
        draft["ai"]["wish"] = "跳舞"
        self.assertTrue(stamp.wish_changed(draft), "also after a change by hand")
        draft = self.stamped()
        draft["ai"].update(dialogue="locked", lines=[{"speaker": "", "text": "你好", "lang": "Chinese"}])
        self.assertTrue(stamp.options_changed(draft))
        draft["stamp"]["ask_sha"] = ""
        self.assertFalse(stamp.options_changed(draft), "a stamp of an older version")

    def test_another_part_of_the_clip(self) -> None:
        from h3tela.prompts import stamp
        draft = self.draft("replace")
        draft["cards"]["video:1"] = {**draft["cards"]["image:1"], "file": {"src": "asset", "path": "c" * 64 + ".mp4"}, "trim": [0, 10]}
        draft["stamp"] = stamp.make(draft, "swap.short", "1", 1, "forced")
        draft["cards"]["video:1"]["trim"] = [0, 5]
        self.assertFalse(stamp.moved(draft), "a shorter end")
        draft["cards"]["video:1"]["trim"] = [30, 40]
        self.assertTrue(stamp.moved(draft))

    def test_a_text_of_the_user_is_not_the_old_one(self) -> None:
        from h3tela.prompts import facts, stamp
        draft = self.stamped()
        draft["form"]["prompt"], draft["form"]["first"], draft["ai"]["wish"] = "女子在海邊散步", 2, ""
        self.assertEqual((stamp.swapped(draft), stamp.stale(draft, {}), facts.wish_of(draft)), ([], [], "女子在海边散步"))

    def test_kept_once_and_noticed_again(self) -> None:
        from h3tela.prompts import stamp
        draft = self.stamped()
        draft["form"].update(first=2, last=1)
        draft["ai"]["wish"] = "跳舞"
        draft["stamp"] = stamp.renew(draft, {})
        self.assertEqual((stamp.swapped(draft), stamp.wish_changed(draft)), ([], False))
        draft["form"]["first"] = 1
        self.assertTrue(stamp.swapped(draft))

    def test_look_cards_written_into_the_prompt(self) -> None:
        from h3tela.prompts import stamp
        draft = self.stamped()
        draft["ai"]["dialogue"] = "free"
        self.assertTrue(stamp.options_changed(draft))
        draft = self.stamped()
        draft["form"]["looks"] = {"image:1": {"hair": "长发"}}
        self.assertTrue(stamp.options_changed(draft))
        draft["stamp"]["ask_sha"] = draft["stamp"]["ask_sha"][:32]
        self.assertFalse(stamp.options_changed(draft))
