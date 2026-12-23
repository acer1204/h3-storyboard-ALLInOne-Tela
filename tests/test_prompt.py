"""Skills, checks, LLM client and prompt jobs (B5)."""
from __future__ import annotations

import json
import re
import shutil
import time
from types import SimpleNamespace
from unittest import mock

from . import fake_llm, media
from .base import REPO, SECRET_KEY, AppCase, SharedCase, module, needs_ffmpeg, wait
from .fake_llm import Answer, six_sections, three_fields
from .parallel import load_tests

SKILLS = {"feihou-auto-drama", "feihou-digital-human-h3-seedance", "feihou-h3-motion-ultra", "feihou-dance",
          "feihou-mv-storyboard-prompts-plus", "feihou-auto-refmod-prompt"}
SKILL = REPO / "skills" / "feihou"
HEADS = ["subject_definitions", "summary", "retention_analysis", "detailed_description", "overall_soundscape",
         "non_diegetic_music"]
DONE = ("done", "error", "canceled", "needs_input")


def spec(**changes):
    """A replacement of one person, one shot, without sound."""
    values = {"unit": 1, "profile": "swap.short", "seconds": 5.0, "facts": [], "images": [],
              "tags": ["<Picture 1>", "<Video 1>"], "must_tags": ["<Picture 1>", "<Video 1>"], "lines": [], "shots": 1,
              "time_rule": "none", "audio": "none", "values": {}, "extra": [], "wish": "", "lang": "zh"}
    values.update(changes)
    try:
        cls = module("prompts.engine").Spec
    except Exception:
        cls = module("prompts.validate").Spec
    return cls(**values)


class PromptCase(AppCase):
    needs = ("prompts", "assets", "media", "comfy", "catalog")
    use_llm = True

    def create(self, draft: dict, kind: str = "single", status: int = 201, **body) -> dict:
        reply = self.http.post("/api/prompt/jobs", {"kind": kind, "draft": draft, "card": None, "idem": "", **body})
        self.assertEqual(reply.status, status, reply)
        return reply.json

    def pjob(self, job_id: str) -> dict:
        reply = self.http.get(f"/api/prompt/jobs/{job_id}")
        self.assertEqual(reply.status, 200, reply)
        return reply.json

    def wait_prompt(self, job_id: str, *states: str, timeout: float = 25.0) -> dict:
        last = {}

        def reached():
            nonlocal last
            last = self.pjob(job_id)
            return last["state"] in (states or DONE)

        try:
            wait(reached, timeout, "prompt job")
        except AssertionError:
            slim = {k: last.get(k) for k in ("state", "step", "error", "ask", "warnings", "units")}
            raise AssertionError(f"prompt job never {states}: {json.dumps(slim, ensure_ascii=False)[:1500]}") from None
        return last

    def write(self, draft: dict, kind: str = "single") -> dict:
        job = self.wait_prompt(self.create(draft, kind)["id"])
        self.assertEqual(job["state"], "done", (job["error"], job["ask"]))
        return job

    def swap(self, **more) -> dict:
        more = {"ai": {"wish": "換成圖一的人"}, **more}
        cards = more.pop("cards", None) or {"image:1": self.picture(role="person"), "video:1": self.video(73, audio="")}
        return self.draft("replace", cards=cards,
                          form={"prompt": "", "audio": "none", "ratio": "16:9"}, **more)


class Validator(AppCase):
    comfy = False
    run_app = False

    def check(self, text: str, **changes) -> dict:
        found = module("prompts.validate").check(text, spec(**changes))
        self.assertEqual(set(found), {"text", "errors", "warnings", "fixed"})
        for finding in found["errors"] + found["warnings"]:
            self.assertEqual(set(finding), {"code", "text", "line"})
        return found

    def errors(self, text: str, **changes) -> set[str]:
        return {f["code"] for f in self.check(text, **changes)["errors"]}

    def test_good_prompts(self) -> None:
        self.assertEqual(self.errors(six_sections()), set())
        self.assertEqual(self.errors(three_fields(), profile="frames", tags=[], must_tags=[]), set())
        text = six_sections(video=False, shots=2, times=["00:02.500"], lines=["{{L1}}"])
        found = self.check(text, profile="ref", tags=["<Picture 1>"], must_tags=["<Picture 1>"], shots=2, time_rule="cuts",
                           audio="generate", lines=[{"id": "L1", "sx": "S1", "lang": "Chinese", "text": "你好，早安。"}])
        self.assertEqual(found["errors"], [])
        self.assertIn("<d>[Chinese] 你好，早安。</d>", found["text"])
        self.assertNotIn("{{", found["text"])

    def test_sections(self) -> None:
        good = six_sections()
        a, b = good.index("summary:"), good.index("retention_analysis:")
        self.assertIn("S1", self.errors(good[:a] + good[b:]))
        self.assertIn("S1", self.errors(good[:a] + "summary:\n\n" + good[b:]))
        # a wrong order or a forgotten sound field may be repaired by code, but the result has all six once and in order
        for text in (good[:a] + good[b:] + "\n\n" + good[a:b], good.replace("overall_soundscape:", "sound:")):
            found = self.check(text)
            if "S1" not in {f["code"] for f in found["errors"]}:
                heads = re.findall(r"(?m)^(\w+):$", found["text"])
                self.assertEqual([h for h in heads if h != "sound"], HEADS)
        for wrapped in (f"```\n{good}\n```", f"<think>hm</think>\n{good}", f"好的，这是提示词：\n\n{good}",
                        re.sub(r"(?m)^(\w+):$", r"**\1:**", good), re.sub(r"(?m)^(\w+):$", r"\1：", good), good + "\n\n" + good):
            found = self.check(wrapped)
            self.assertEqual(found["errors"], [], wrapped[:40])
            self.assertTrue(found["text"].startswith("subject_definitions:"))
            self.assertEqual(found["text"].count("summary:"), 1)

    def test_tags(self) -> None:
        good = six_sections()
        self.assertIn("S2", self.errors(good.replace("明亮的房间", "明亮的房间和 <Picture 5>")))
        self.assertIn("S3", self.errors(good, must_tags=["<Picture 1>", "<Picture 2>"], tags=["<Picture 1>", "<Picture 2>",
                                                                                              "<Video 1>"]))
        self.assertIn("S4", self.errors(good.replace("脚步声", "<Subject 2> 的脚步声")))
        for wild in ("@图片1", "<图片 1>", "<image 1>", "<picture 1>"):
            self.assertEqual(self.errors(good.replace("<Picture 1>", wild)), set(), wild)

    def test_shots_and_times(self) -> None:
        good = six_sections()
        self.assertIn("S7", self.errors(good, shots=2))
        self.assertIn("S7", self.errors(good.replace("[Shot 1]", "[Shot 2]")))
        found = self.check(good.replace("[Shot 1]", "[Shot 1] At 00:00.000,"))
        self.assertEqual(found["errors"], [])
        self.assertNotIn("00:00.000", found["text"], "removed")
        two = {"profile": "ref", "tags": ["<Picture 1>"], "must_tags": ["<Picture 1>"], "shots": 3, "time_rule": "cuts"}
        self.assertEqual(self.errors(six_sections(video=False, shots=3, times=["00:01.000", "00:02.000"]), **two), set())
        self.assertIn("S8", self.errors(six_sections(video=False, shots=3, times=["00:03.000", "00:02.000"]), **two))
        self.assertIn("S8", self.errors(six_sections(video=False, shots=3, times=["00:02.000", "00:07.000"]), **two))

    def test_leftovers(self) -> None:
        good = six_sections()
        for rest in ("<发型>", "［人物］", "TODO"):
            self.assertIn("S9", self.errors(good.replace("白色外套", rest, 1)), rest)
        self.assertIn("S10", self.errors(good.replace("光线柔和", "光线柔和 || 然后")))
        self.assertNotIn("@range", self.check(good + "\n@range 0-5")["text"])

    def test_dialogue(self) -> None:
        line = [{"id": "L1", "sx": "S1", "lang": "Chinese", "text": "你好"}]
        ref = {"profile": "ref", "tags": ["<Picture 1>"], "must_tags": ["<Picture 1>"], "audio": "generate"}
        good = six_sections(video=False, lines=["{{L1}}"])
        self.assertEqual(self.errors(good, lines=line, **ref), set())
        self.assertIn("S11", self.errors(six_sections(video=False), lines=line, **ref))
        self.assertIn("S11", self.errors(six_sections(video=False, lines=["{{L1}}", "{{L1}}"]), lines=line, **ref))
        found = self.check(good.replace("(S1)", ""), lines=line, **ref)
        self.assertTrue(found["errors"] or "(S1)" in found["text"], "refused, or the speaker is put in")
        self.assertIn("S12", self.errors(good.replace("{{L1}}", "<d>[Chinese] 我编的</d>"), **ref))

    def test_language(self) -> None:
        english = six_sections()
        body = re.sub(r"[\u4e00-\u9fff，。、；：]+", " she walks slowly through the bright room ", english)
        self.assertIn("S14", self.errors(body))
        self.assertNotIn("S14", [w["code"] for w in self.check(six_sections())["warnings"]])
        mixed = self.check(re.sub(r"summary:\n.*", "summary:\n[video editing] The dancer keeps moving through the same bright room.", six_sections()))
        self.assertIn("S14", [w["code"] for w in mixed["warnings"]], "one English section among Chinese ones")
        found = self.check(six_sections().replace("光线柔和", "光線柔和，臉部發光"))
        self.assertIn("光线柔和，脸部发光", found["text"])

    def test_swap_rules(self) -> None:
        good = six_sections()
        for part in ("从第一帧起，", "<Video 1> 画面左侧短黑发、灰外套的男人换成 <Subject 1>：", "皮肤、头发和衣服都带着现场偏暖的色调，"):
            self.assertIn(part, good)
        self.assertTrue(self.errors(good.replace("从第一帧起，", "")))
        self.assertTrue(self.errors(good.replace("换成", "是")))
        self.assertTrue(self.errors(good.replace("皮肤、头发和衣服都带着现场偏暖的色调，", "")
                                    .replace("短发、白色外套、深色长裤", "新人物").replace("衣摆", "影子")))

    def test_junk_never_raises(self) -> None:
        for text in ("", "\0", "<" * 5000, "summary:" * 500, "[Shot 1]" * 3000, "嗨\r\n" * 2000, "||", "{{L1}}"):
            started = time.monotonic()
            self.assertTrue(self.check(text)["errors"], text[:20])
            self.assertLess(time.monotonic() - started, 2)


class PureText(AppCase):
    comfy = False
    run_app = False

    def test_hans(self) -> None:
        hans = module("prompts.hans").to_hans
        self.assertEqual(hans("這個女孩穿著紅色的裙子，在陽臺上讀書"), "这个女孩穿着红色的裙子，在阳台上读书")
        for text in ("乾坤", "瞭望", "著作"):
            self.assertEqual(hans(text), text, text)
        self.assertEqual(hans("什麼 <Picture 1> ABC"), "什么 <Picture 1> ABC")
        self.assertEqual(hans("<d>[Japanese] 学校へ行く。鐵道</d>"), "<d>[Japanese] 学校へ行く。鐵道</d>")

    def test_split_shots(self) -> None:
        text = module("prompts.windows_text")
        windows = module("numbers").window_table(243, 141, 39)
        source = three_fields(shots=4, times=["00:02.500", "00:05.500", "00:08.000"], lines=["<d>[Chinese] 你好</d>"])
        found = text.split_shots(source, windows)
        parts = re.split(r"\s\|\|\s", found["text"])
        self.assertEqual((len(parts), found["parts"]), (len(windows), len(windows)))
        self.assertEqual(found["text"].count("<d>[Chinese] 你好</d>"), 1, "no line twice")
        for part in parts:
            self.assertEqual(part.count("overall_soundscape:"), 1)
            self.assertIn("[Shot 1]", part)

    def test_split_timed(self) -> None:
        text = module("prompts.windows_text")
        windows = module("numbers").window_table(360, 192, 39)
        source = "She walks.\n[00:00.00-00:05.00] She smiles.\n[00:05.00-00:10.00] She frowns.\n[00:10.00-00:15.00] She laughs."
        parts = text.split_timed(source, windows)
        self.assertEqual(len(parts), len(windows))
        self.assertFalse(re.search(r"\[\d\d:\d\d", "".join(parts)))
        self.assertIn("smiles", parts[0])
        self.assertIn("laughs", parts[-1])


class Skills(AppCase):
    needs = ("prompts",)
    comfy = False

    def overview(self) -> dict:
        reply = self.http.get("/api/skills")
        self.assertEqual(reply.status, 200, reply)
        return reply.json

    def test_bundled(self) -> None:
        found = self.overview()
        self.assertEqual((found["dir"], found["ok"]), ("bundled", True), found["message"])
        self.assertEqual({s["id"] for s in found["skills"]}, SKILLS)
        self.assertTrue(all(s["status"] == "ok" and s["version"] and s["author"] for s in found["skills"]), found["skills"])
        profiles = {p["id"]: p["status"] for p in found["profiles"]}
        for name in ("swap.short", "swap.long", "swap.dance", "transfer", "transfer.dance", "ref", "film", "frames", "swap.remake"):
            self.assertEqual(profiles.get(name), "ok", name)
        about = self.http.get("/api/about").json["skills"]
        self.assertEqual({s["id"] for s in about}, SKILLS)

    def test_every_section_resolves(self) -> None:
        registry = module("prompts.registry")
        data = json.loads((REPO / "skills" / "skillmap.json").read_text(encoding="utf-8"))
        sections = data["sections"]
        ids = list(sections) if isinstance(sections, dict) else [s["id"] for s in sections]
        self.assertGreater(len(ids), 20)
        for wanted in ("sw.tpl", "ref.film", "six.det", "dh.digest"):
            self.assertIn(wanted, ids)
            self.assertGreater(len(registry.section(self.app, wanted)), 50)
        choices = registry.choices(self.app)
        self.assertEqual(set(choices), {"visual", "narrative", "genre", "release", "style"})
        for name in ("visual", "narrative", "genre"):
            rows = choices[name]
            self.assertTrue(all({"id", "name"} <= set(r) for r in rows))
            self.assertIn("custom", [r["id"] for r in rows])
        # patches: what fights with our language rule is gone
        self.assertNotIn("正文英文；", registry.section(self.app, "ref.film"))

    def test_renamed_heading_locks_only_its_profiles(self) -> None:
        folder = self.tmp / "skills"
        shutil.copytree(SKILL, folder)
        data = json.loads((REPO / "skills" / "skillmap.json").read_text(encoding="utf-8"))
        sections = data["sections"]
        section = sections["sw.tpl"] if isinstance(sections, dict) else next(s for s in sections if s["id"] == "sw.tpl")
        path = next(p for p in folder.rglob(section["file"].rsplit("/", 1)[-1]) if p.as_posix().endswith(section["file"]))
        text = path.read_text(encoding="utf-8")
        self.assertIn(section["from"], text)
        path.write_text(text.replace(section["from"], section["from"][:2] + "改名" + section["from"][2:]), encoding="utf-8")
        reply = self.http.patch("/api/config", {"set": {"skills_dir": str(folder)}})
        self.assertEqual(reply.status, 200, reply)
        self.assertEqual(self.http.post("/api/skills/reload").status, 200)
        found = self.overview()
        profiles = {p["id"]: p for p in found["profiles"]}
        self.assertEqual(found["dir"], "custom")
        self.assertEqual(profiles["swap.short"]["status"], "locked", profiles["swap.short"])
        self.assertIn("sw.tpl", profiles["swap.short"]["reason"])
        self.assertEqual((profiles["frames"]["status"], profiles["ref"]["status"]), ("ok", "ok"))
        with self.assertRaises(module("errors").ApiError) as caught:
            module("prompts.registry").section(self.app, "sw.tpl")
        self.assertEqual(caught.exception.code, "profile_locked")

    def test_added_lines_are_harmless_and_missing_skills_lock(self) -> None:
        folder = self.tmp / "skills"
        shutil.copytree(SKILL, folder)
        for path in folder.rglob("*.md"):
            path.write_bytes("\ufeff".encode() + path.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
        shutil.rmtree(folder / "feihou-dance")
        self.http.patch("/api/config", {"set": {"skills_dir": str(folder)}})
        self.http.post("/api/skills/reload")
        profiles = {p["id"]: p for p in self.overview()["profiles"]}
        self.assertEqual((profiles["swap.dance"]["status"], profiles["swap.short"]["status"]), ("locked", "ok"),
                         (profiles["swap.dance"]["reason"], profiles["swap.short"]["reason"]))
        self.assertEqual(self.http.patch("/api/config", {"set": {"skills_dir": str(self.tmp / "nothing")}}).status, 400)
        shutil.rmtree(folder)
        self.http.post("/api/skills/reload")
        found = self.overview()
        self.assertTrue(found["message"], "says that the folder is missing, never uses the bundled one silently")


@needs_ffmpeg
class PromptJobs(PromptCase):
    def test_status(self) -> None:
        status = self.http.get("/api/llm/status?fresh=1").json
        self.assertEqual((status["configured"], status["ok"], status["model"], status["n_ctx"], status["tier"]),
                         (True, True, "fake-vl", 32768, "full"))
        self.assertEqual(self.llm.requests, [])

    def test_plan_calls_no_llm(self) -> None:
        reply = self.http.post("/api/prompt/plan", {"kind": "single", "draft": self.swap()})
        self.assertEqual(reply.status, 200, reply)
        self.assertEqual(reply.json["profile"], "swap.short")
        self.assertTrue(reply.json["reason"] and reply.json["sections"])
        self.assertEqual(self.llm.requests, [])
        cases = ((self.swap(ai={"dance": True, "wish": ""}), "swap.dance"), (self.t2v(""), "frames"),
                 (self.draft("multi", cards={"image:1": self.picture()}, form={"ratio": "16:9", "prompt": ""}), "ref"),
                 (self.draft("multi", form={"prompt": ""}, cards={"image:1": self.picture(role="person"),
                                                                  "video:1": self.video(role="motion")}), "transfer"))
        for draft, profile in cases:
            self.assertEqual(self.http.post("/api/prompt/plan", {"kind": "single", "draft": draft}).json["profile"], profile)

    def test_single_swap(self) -> None:
        draft = self.swap()
        answer = self.create(draft)
        self.assertEqual(set(answer), {"id", "state"})
        job = self.wait_prompt(answer["id"])
        self.assertEqual(job["state"], "done", (job["error"], job["ask"], job["units"]))
        text = job["result"]["prompt"]
        self.assertEqual(self.errors_of(text), [])
        self.assertEqual((job["units"][0]["prompt"], job["units"][0]["state"]), (text, "ok"), job["units"][0])
        self.assertEqual(job["skill"]["profile"], "swap.short")
        for call in self.llm.requests:
            self.assertFalse(call["chat_template_kwargs"]["enable_thinking"])
            self.assertLessEqual(call["max_tokens"], 4000)
        self.assertTrue(all(h.get("Authorization") == f"Bearer {SECRET_KEY}" for h in self.llm.headers))
        writer = self.llm.requests[-1]
        self.assertGreater(fake_llm.images(writer), 1, "picture and frames")
        self.assertNotRegex(json.dumps(writer, ensure_ascii=False), r"[A-Za-z]:\\\\Users", "no local path in a request")

        patch = self.http.get(f"/api/prompt/jobs/{job['id']}/apply").json
        self.assertTrue({"ws", "form", "cards", "cards_replace", "film", "models", "loras", "recipe", "must", "triggers", "title",
                         "ai", "stamp", "looks", "warnings"} <= set(patch))
        self.assertEqual((patch["ws"], patch["form"]["prompt"], patch["form"]["auto_fill"], patch["loras"]),
                         ("replace", text, False, None))
        rev = self.http.get("/api/drafts").json["drafts"]["replace"]["rev"]
        saved = self.http.put("/api/drafts/replace", {"base_rev": rev, "draft": draft, "client": "t"}).json
        applied = self.http.post("/api/drafts/replace/apply", {"base_rev": saved["rev"], "prompt_job": job["id"]})
        self.assertEqual((applied.status, applied.json["draft"]["form"]["prompt"]), (200, text), applied)
        fresh = applied.json["draft"]
        codes = self.codes(fresh)
        self.assertNotIn("prompt_stale", codes)
        self.assertNotIn("prompt_failed", codes)
        fresh["cards"]["image:1"] = self.picture(2, role="person")
        self.assertTrue({"prompt_stale", "cards_changed"} <= set(self.codes(fresh)))
        fresh["form"]["prompt"] += "<d>[Chinese] </d>"           # changed by hand: still written for the other picture
        self.assertIn("cards_changed", self.codes(fresh))
        fresh["stamp"] = None                                    # 保留這份提示詞
        self.assertNotIn("cards_changed", self.codes(fresh))

    def errors_of(self, text: str) -> list[dict]:
        return module("prompts.validate").check(text, spec())["errors"]

    def test_t2v_and_fl(self) -> None:
        job = self.write(self.t2v("", ai={"wish": "海邊散步"}))
        self.assertIn("integrated_multimodal_description:", job["result"]["prompt"])
        self.assertNotIn("<Picture", job["result"]["prompt"])
        job = self.write(self.draft("fl", cards={"image:1": self.picture(1), "image:4": self.picture(2)},
                                    form={"prompt": "", "first": 1, "last": 4, "seconds": 10}, ai={"wish": "散步"}))
        self.assertIn("10.12", job["result"]["prompt"], "the real end, not 10.00 (243 frames)")
        self.assertIn("Picture 2", job["result"]["prompt"])
        self.assertNotIn("Picture 4", job["result"]["prompt"])

    def test_windows_give_one_part_each(self) -> None:
        draft = self.t2v("", form={"seconds": 15, "window": {"on": True}}, ai={"wish": "海邊散步"})
        windows = len(self.app_check(draft)["numbers"]["windows"])
        job = self.write(draft)
        self.assertEqual(len(module("forms").split_parts(job["result"]["prompt"])), windows)
        self.assertEqual(len(job["units"]), windows)

    def test_locked_lines(self) -> None:
        draft = self.draft("multi", cards={"image:1": self.picture(role="person")}, form={"prompt": "", "ratio": "16:9",
                                                                                          "audio": "generate"},
                           ai={"wish": "打招呼", "dialogue": "locked", "lines": [{"speaker": "小林", "text": "早安，你好嗎？",
                                                                                  "lang": "Chinese"}]})
        text = self.write(draft)["result"]["prompt"]
        self.assertEqual(text.count("<d>"), 1)
        self.assertIn("早安，你好吗？</d>", text)
        self.assertNotIn("{{", text)

    def test_repair_with_the_reason(self) -> None:
        good = {}

        def answer(body: dict):
            if fake_llm.schema_of(body):
                return None
            good.setdefault("n", 0)
            good["n"] += 1
            text = fake_llm.auto(body)
            return text.replace("海浪轻轻", "<d>[Chinese] 我编的台词</d>海浪轻轻") if good["n"] == 1 else None

        self.llm.answers = answer
        job = self.write(self.t2v("", ai={"wish": "海邊"}))
        self.assertEqual((good["n"], job["units"][0]["state"]), (2, "ok"))
        repair = self.llm.requests[-1]["messages"]
        self.assertEqual([m["role"] for m in repair][-2:], ["assistant", "user"])
        self.assertRegex(fake_llm._text(repair[-1]["content"]), "<d>|台词|台詞")

    def test_english_sentences_are_repaired_once_and_never_block(self) -> None:
        for stubborn in (False, True):
            calls = []

            def answer(body: dict):
                if fake_llm.schema_of(body):
                    return None
                calls.append(1)
                text = fake_llm.auto(body)
                return text if len(calls) > 1 and not stubborn else \
                    re.sub(r"(overall_soundscape:\n).*", r"\1The waves keep rolling softly on the shore.", text)

            self.llm.answers = answer
            unit = self.write(self.t2v("", ai={"wish": f"海邊 {stubborn}"}))["units"][0]
            self.assertEqual((len(calls), unit["state"], unit["errors"]), (2, "warn" if stubborn else "ok", []))
            self.assertIn("简体中文", fake_llm._text(self.llm.requests[-1]["messages"][-1]["content"]))
        self.llm.answers = None

    def test_at_most_two_repairs_then_the_user_decides(self) -> None:
        self.llm.answers = lambda body: None if fake_llm.schema_of(body) else "只有一句话"
        job = self.wait_prompt(self.create(self.t2v("", ai={"wish": "海邊"}))["id"])
        self.assertEqual((job["state"], job["units"][0]["state"]), ("done", "fail"))
        self.assertTrue(2 <= len(self.llm.requests) <= 3)
        unit = job["units"][0]
        reply = self.http.put(f"/api/prompt/jobs/{job['id']}/units/1", {"prompt": three_fields(), "base_rev": unit["rev"]})
        self.assertEqual((reply.status, reply.json["unit"]["state"], reply.json["unit"]["edited"]), (200, "ok", True), reply)
        old = self.http.put(f"/api/prompt/jobs/{job['id']}/units/1", {"prompt": "x", "base_rev": unit["rev"]})
        self.assertEqual((old.status, old.code), (409, "conflict"))
        self.llm.answers = None
        rev = reply.json["unit"]["rev"]
        again = self.http.post(f"/api/prompt/jobs/{job['id']}/units/1/rewrite", {"note": "慢一點", "base_rev": rev})
        self.assertEqual(again.status, 200, again)
        wait(lambda: (u := self.pjob(job["id"])["units"][0])["rev"] > rev and u["state"] == "ok", what="rewritten")
        self.assertIn("慢", fake_llm.user_text(self.llm.requests[-1]))

    def test_without_json_schema_and_stream(self) -> None:
        self.write(self.swap())                             # here the fake learns what the JSON calls want
        self.llm.json_schema = False
        self.llm.stream = False
        job = self.write(self.swap(cards={"image:1": self.picture(3, role="person"), "video:1": self.video(60, audio="")}))
        self.assertEqual(job["units"][0]["state"], "ok")

    def test_small_context_is_used_lean_or_refused(self) -> None:
        self.llm.n_ctx = 16384
        self.http.get("/api/llm/status?fresh=1")
        job = self.write(self.swap())
        self.assertEqual(job["llm"]["tier"], "lean")
        self.llm.n_ctx = 8192
        self.assertEqual(self.http.get("/api/llm/status?fresh=1").json["tier"], "too_small")
        before = len(self.llm.requests)
        reply = self.http.post("/api/prompt/jobs", {"kind": "single", "draft": self.swap(), "card": None, "idem": ""})
        if reply.status == 201:
            self.assertEqual(self.wait_prompt(reply.json["id"])["state"], "error")
        else:
            self.assertGreaterEqual(reply.status, 400)
        self.assertEqual(len(self.llm.requests), before)

    def test_llm_down(self) -> None:
        self.llm.answers = lambda body: Answer("", status=500, error="kaputt at http://intern.example")
        job = self.wait_prompt(self.create(self.t2v("", ai={"wish": "x"}))["id"])
        self.assertEqual(job["state"], "error")
        self.assertNotIn("intern.example", json.dumps(job, ensure_ascii=False))
        self.assertNotIn(self.llm.url.split("//")[1], json.dumps(job, ensure_ascii=False))
        self.llm.answers = None
        reply = self.http.post(f"/api/prompt/jobs/{job['id']}/resume")
        self.assertEqual(reply.status, 200, reply)
        self.assertEqual(self.wait_prompt(job["id"], "done")["error"], None)

    def test_no_llm(self) -> None:
        self.http.patch("/api/config", {"set": {"llm_url": None}})
        status = self.http.get("/api/llm/status?fresh=1").json
        self.assertFalse(status["configured"])
        reply = self.http.post("/api/prompt/jobs", {"kind": "single", "draft": self.t2v("", ai={"wish": "x"}), "card": None,
                                                    "idem": ""})
        if reply.status == 201:
            self.assertEqual(self.wait_prompt(reply.json["id"])["error"]["code"], "llm_unset")
        else:
            self.assertEqual((reply.status, reply.code), (503, "llm_unset"), reply)

    def test_one_call_at_a_time_cancel_and_idem(self) -> None:
        self.llm.gate.clear()
        first = self.create(self.t2v("", ai={"wish": "1"}), idem="k1")
        self.assertEqual(self.create(self.t2v("", ai={"wish": "1"}), status=200, idem="k1")["id"], first["id"])
        second = self.create(self.t2v("", ai={"wish": "2"}))
        wait(lambda: self.llm.active, what="call runs")
        self.assertEqual(self.http.delete(f"/api/prompt/jobs/{first['id']}").status, 409)
        self.assertEqual(self.http.post(f"/api/prompt/jobs/{first['id']}/cancel").status, 200)
        self.assertEqual(self.wait_prompt(first["id"], timeout=4)["state"], "canceled")
        wait(lambda: self.llm.broken, what="the connection was closed")
        self.llm.gate.set()
        self.assertEqual(self.wait_prompt(second["id"])["state"], "done")
        self.assertEqual(self.http.get(f"/api/prompt/jobs/{first['id']}/apply").code, "wrong_state")
        self.assertEqual(self.http.delete(f"/api/prompt/jobs/{first['id']}").status, 200)
        self.assertEqual([r["id"] for r in self.http.get("/api/prompt/jobs").json["rows"]], [second["id"]])

    def test_never_two_calls_at_once(self) -> None:
        self.llm.answers = lambda body: Answer(fake_llm.auto(body), first_s=0.03)
        jobs = [self.create(self.t2v("", ai={"wish": str(n)}))["id"] for n in range(3)]
        for job_id in jobs:
            self.assertEqual(self.wait_prompt(job_id)["state"], "done")
        self.assertEqual(self.llm.peak, 1)

    def test_restart_goes_on_with_saved_steps(self) -> None:
        draft = self.swap()
        answered = []

        def answer(body: dict):
            answered.append(bool(fake_llm.schema_of(body)))
            if not answered[-1]:
                self.llm.gate.clear()
            return None

        self.llm.answers = answer
        job_id = self.create(draft)["id"]
        wait(lambda: False in answered, 20, "the writer call")
        reads = answered.count(True)
        self.assertGreater(reads, 0)
        self.crash()
        self.llm.gate.set()
        self.llm.answers = None
        before = len(self.llm.requests)
        self.open()
        self.assertEqual(self.wait_prompt(job_id)["state"], "done")
        new = self.llm.requests[before:]
        self.assertFalse([r for r in new if fake_llm.schema_of(r)], "pictures and video are not read again")

    def test_read_card_is_cached(self) -> None:
        draft = self.swap()
        job = self.wait_prompt(self.create(draft, "read_card", card="image:1")["id"])
        self.assertEqual((job["state"], job["result"]["card"]), ("done", "image:1"), job["error"])
        self.assertTrue(set(job["result"]["looks"]) <= {"who", "hair", "hairColor", "top", "bottom", "acc", "other", "place",
                                                        "time", "weather", "light", "mood", "envOther", "scene"})
        calls = len(self.llm.requests)
        self.assertEqual(calls, 1)
        self.assertEqual(self.wait_prompt(self.create(draft, "read_card", card="image:1")["id"])["state"], "done")
        self.assertEqual(len(self.llm.requests), calls, "same picture, no new call")

    def test_who_is_replaced(self) -> None:
        def answer(body: dict):
            schema = fake_llm.schema_of(body)
            if schema and "people" in json.dumps(schema):
                found = fake_llm.instance(schema)
                key = next(k for k, v in found.items() if isinstance(v, list) and "people" in k or k == "people")
                found[key] = [dict(found[key][0], id=f"p{n}") if isinstance(found[key][0], dict) and "id" in found[key][0]
                              else copy_of(found[key][0], n) for n in (1, 2)]
                return found
            return None

        def copy_of(value, n: int):
            return {**value, **{k: f"{v}{n}" for k, v in value.items() if isinstance(v, str) and k in ("look", "name")}} \
                if isinstance(value, dict) else value

        self.llm.answers = answer
        draft = self.swap()
        draft["ai"]["wish"] = ""
        job = self.wait_prompt(self.create(draft)["id"])
        if job["state"] != "needs_input":
            self.skipTest("the analysis has another shape")
        self.assertEqual((job["ask"]["step"], len(job["ask"]["data"]["people"])), ("who", 2))
        person = job["ask"]["data"]["people"][1]["id"]
        self.assertEqual(self.http.post(f"/api/prompt/jobs/{job['id']}/answer", {"step": "who", "base_rev": job["rev"],
                                                                                 "data": {"id": "nobody"}}).status, 400)
        self.crash()
        self.open()
        job = self.pjob(job["id"])
        self.assertEqual(job["state"], "needs_input", "the question survives a restart")
        reply = self.http.post(f"/api/prompt/jobs/{job['id']}/answer", {"step": "who", "base_rev": job["rev"],
                                                                        "data": {"id": person}})
        self.assertEqual(reply.status, 200, reply)
        self.assertEqual(self.wait_prompt(job["id"], "done")["state"], "done")

    def test_checks_without_llm(self) -> None:
        draft = self.swap()
        draft["form"]["prompt"] = six_sections()
        reply = self.http.post("/api/prompt/check", {"draft": draft})
        self.assertEqual((reply.status, set(reply.json)), (200, {"text", "parts", "stale", "now"}), reply)
        self.assertEqual(reply.json["parts"][0]["errors"], [])
        draft["form"]["prompt"] = six_sections().replace("summary:", "")
        self.assertTrue(self.http.post("/api/prompt/check", {"draft": draft}).json["parts"][0]["errors"])
        self.assertEqual(self.http.post("/api/prompt/hans", {"text": "這個"}).json, {"text": "这个", "changed": True})
        windows = module("numbers").window_table(243, 141, 39)
        reply = self.http.post("/api/prompt/split_shots", {"text": three_fields(shots=2, times=["00:05.000"]), "windows": windows})
        self.assertEqual((reply.status, reply.json["parts"]), (200, 2), reply)
        reply = self.http.post("/api/prompt/brief", {"draft": self.t2v("x", form={"seconds": 10, "window": {"on": True}})})
        self.assertEqual(reply.status, 200)
        self.assertIn("5", reply.json["text"])
        self.assertEqual(self.llm.requests, [])

    def test_unchanged(self) -> None:
        job = self.write(self.t2v("", ai={"wish": "x"}))
        self.assertEqual(self.http.get(f"/api/prompt/jobs/{job['id']}?since={job['rev']}").json,
                         {"unchanged": True, "rev": job["rev"]})


@needs_ffmpeg
class SharedCard(PromptCase):
    """The LLM and tela on one GPU: never both at once (8.5)."""

    needs = PromptCase.needs + ("gate", "jobs", "engine")
    config = {"llm_shares_gpu": "yes"}

    def test_llm_waits_for_the_render_and_frees_the_engine(self) -> None:
        self.fake.script("hang")
        render = self.submit(self.t2v())["id"]
        self.wait_job(render, "running")
        job = self.create(self.t2v("", ai={"wish": "x"}))["id"]
        self.wait_prompt(job, "waiting_gpu")
        time.sleep(0.1)
        self.assertEqual(self.llm.requests, [])
        self.fake.release()
        self.wait_job(render, "done")
        self.assertEqual(self.wait_prompt(job)["state"], "done")
        self.assertTrue(self.fake.frees, "tela was asked to give the memory back")

    def test_render_waits_for_the_llm(self) -> None:
        self.llm.gate.clear()
        job = self.create(self.t2v("", ai={"wish": "x"}))["id"]
        wait(lambda: self.llm.active, what="LLM works")
        render = self.submit(self.t2v())["id"]
        wait(lambda: self.job(render)["wait"] == "llm", what="waiting for the LLM")
        self.assertEqual(self.fake.graphs, [])
        self.llm.gate.set()
        self.assertEqual(self.wait_prompt(job)["state"], "done")
        self.assertEqual(self.wait_job(render)["state"], "done")
