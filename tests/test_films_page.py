"""Storyboard md and the film wizards in a real browser: what the page shows is what is rendered."""
from __future__ import annotations

import json
import unittest

from . import test_page
from .base import SharedCase, needs_ffmpeg, wait
from .parallel import load_tests                             # noqa: F401
from .test_films import STORY, story_answers

THREE = "# 片子\n" + "\n".join(f"===== FEIHOU_SHOT 0{n} =====\n@range 00:0{n - 1}.00-00:0{n}.00\n第{n}塊的原文。\n" for n in (1, 2, 3))
RAW = "document.querySelector('.fm-raw')"


@unittest.skipUnless(test_page.BROWSER, "no Chrome, Chromium or Edge")
class FilmPages(SharedCase):
    use_llm = True
    page: test_page.Browser
    put, saved, show = test_page.PageTest.put, test_page.PageTest.saved, test_page.PageTest.show

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.page = test_page.Browser()
        cls.addClassCleanup(cls.page.close)

    def md(self, text: str = THREE, **more) -> dict:
        draft = self.md_draft(text, cards={"image:1": self.picture()}, **more)
        self.put(draft)
        self.show("md", "document.querySelector('.fm-block') && document.querySelector('.fm-clock')")
        return draft

    def titles(self) -> list[str]:
        return self.page.run("return seen('.fm-view section.panel h3').map((e) => e.innerText);")

    # ---- resume

    def test_resume_asks_when_the_md_was_changed(self) -> None:
        text = THREE.replace("原文", "續跑")
        draft = self.md_draft(text, cards={"image:1": self.picture()})
        self.fake.script({"do": "error", "block": 2}, {"do": "error", "block": 2})
        job_id = self.submit(draft)["id"]
        self.assertEqual(self.wait_job(job_id, "error")["next"], 2)
        self.put(draft)
        self.show("md", "named('從第 2 塊續跑')")
        self.page.run("named('從第 2 塊續跑').click();")                # nothing changed: no question
        wait(lambda: (j := self.job(job_id))["resumed"] == 1 and j["state"] == "error", 20, "resumed once")
        self.page.until("return !!named('從第 2 塊續跑');", "the button again")
        self.page.run("document.querySelector('.fm-block[data-n=\"2\"] .fm-bmain').click();")
        self.page.write("document.querySelector('.fm-prompt textarea')", "改過的第二塊")
        self.page.run("named('從第 2 塊續跑').focus(); named('從第 2 塊續跑').click();")
        self.page.until("return !!named('照原本的續跑', seen('.sheet').pop());", "the question")
        self.page.run("named('取消', seen('.sheet').pop()).click();")
        self.page.until("return !seen('.sheet').length && !document.querySelector('.fm-job .busy');", "closed")
        self.assertEqual(self.job(job_id)["resumed"], 1)
        self.page.run("named('從第 2 塊續跑').click();")
        self.page.until("return !!named('照原本的續跑', seen('.sheet').pop());", "the question")
        self.page.run("named('照原本的續跑', seen('.sheet').pop()).click();")
        self.assertEqual(self.wait_job(job_id, "done")["resumed"], 2)

    # ---- raw text

    def test_raw_text_holds_the_changed_prompts(self) -> None:
        self.md(form={"md": {"edits": {"2": "改過的\n第二塊"}}}, film={"picks": [2, 3]})
        self.page.run("named('原文').click();")
        self.page.until(f"return !{RAW}.readOnly && {RAW}.value.includes('改過的\\n第二塊');", "the changed prompt in the raw text")
        self.assertFalse(self.page.run(f"return {RAW}.value.includes('第2塊的原文')"))
        self.page.run(f"{RAW}.focus(); {RAW}.blur(); await new Promise((r) => setTimeout(r, 1200));")
        self.assertEqual(self.saved("md")["form"]["md"]["text"], THREE, "looking changes nothing")
        self.assertEqual(self.saved("md")["form"]["md"]["edits"], {"2": "改過的\n第二塊"})

        new = self.page.run(f"return {RAW}.value;").replace("改過的\n第二塊", "原文裡的第二塊")
        self.page.write(RAW, new)
        md = wait(lambda: (d := self.saved("md"))["form"]["md"]["text"] == new and d, 10, "saved")
        self.assertEqual((md["form"]["md"]["edits"], md["film"]["picks"]), ({}, [2, 3]))

        two = "# 片子\n" + new[new.index("===== FEIHOU_SHOT 02"):].replace("SHOT 02", "SHOT 01").replace("SHOT 03", "SHOT 02")
        self.page.write(RAW, two)
        md = wait(lambda: (d := self.saved("md"))["form"]["md"]["text"] == two and d, 10, "saved")
        self.assertIsNone(md["film"]["picks"], "the numbers stand for other blocks now")

    def test_wrong_lines_stay_in_the_raw_text(self) -> None:
        bad = THREE.replace("第1塊的原文。", "@sound 吵\n第1塊的原文。").replace("第3塊的原文。", "@first 99\n第3塊的原文。")
        self.md(bad, form={"md": {"edits": {"2": "一\n二\n三"}}})
        self.page.run("named('原文').click();")
        want = bad.replace("第2塊的原文。", "一\n二\n三")
        self.page.until(f"return !{RAW}.readOnly && {RAW}.value === {json.dumps(want)};", "all other lines as they were")
        self.page.until("return seen('.fm-detail .fm-link').length > 1;", "the errors")
        self.page.run("seen('.fm-detail .fm-link').find((e) => e.innerText.includes('第 3 塊')).click();")
        self.assertEqual(self.page.run(f"return {RAW}.value.slice({RAW}.selectionStart, {RAW}.selectionEnd);"), "@first 99")

    # ---- the plan belongs to the text

    def test_an_old_plan_is_not_written_into_a_new_md(self) -> None:
        self.md()
        other = "===== FEIHOU_SHOT 01 =====\n@range 00:00.00-00:09.00\n另一支片子。\n"
        rows, text = self.page.run(f"""const draft = await import("/static/js/core/draft.js"), plan = await import("/static/js/films/plan.js");
            draft.edit("md", (set) => set("form.md.text", {json.dumps(other)}), "apply");
            const rows = seen(".fm-block,.fm-clock").length;
            await plan.setSegment([1], {{ kind: "context", window: 141, overlap: 39 }});
            return [rows, draft.get("md").form.md.text];""")
        self.assertEqual(rows, 0, "no block of the old film can be changed")
        self.assertIn("另一支片子", text)
        self.assertIn("@segment context", text)
        self.assertNotIn("原文", text)
        self.page.until("return seen('.fm-block').length === 1 && !!seen('.fm-clock').length;", "the new film")
        self.page.write("document.querySelectorAll('.fm-clock')[1]", "8")
        self.page.run("document.activeElement.blur();")
        wait(lambda: "00:08.000" in self.saved("md")["form"]["md"]["text"], 10, "the editor works again")

    # ---- story film

    def story(self) -> str:
        """Id of a new job; the page is not open meanwhile."""
        self.llm.answers = story_answers
        choices = self.http.get("/api/films/choices").json
        draft = self.draft("story", cards={"image:1": self.picture(role="person", desc="小林")})
        draft["film_in"].update({"text": STORY, "title": "雨天", "seconds": 12, "shots": 2, "dialogue": "none",
                                 **{k: choices[k][0]["id"] for k in ("visual", "narrative", "genre")}})
        self.put(draft)
        reply = self.http.post("/api/prompt/jobs", {"kind": "story_film", "draft": draft, "card": None, "idem": ""})
        self.assertEqual(reply.status, 201, reply)
        return reply.json["id"]

    def pjob(self, job_id: str) -> dict:
        return self.http.get(f"/api/prompt/jobs/{job_id}").json

    def asked(self, job_id: str, step: str) -> dict:
        return wait(lambda: (j := self.pjob(job_id))["state"] == "needs_input" and j["ask"]["step"] == step and j, 25, step)

    def open_story(self, job_id: str, ready: str) -> None:
        self.show("story", "document.querySelector('.fm-wizard')")
        self.page.run(f"localStorage.setItem('h3tela.film.story_film', {json.dumps(json.dumps(job_id))});")
        self.show("story", ready)

    @needs_ffmpeg
    def test_new_pictures_of_the_script_question_survive(self) -> None:
        job_id = self.story()
        self.asked(job_id, "script")
        tick = "seen('.fm-tick').find((e) => e.innerText.includes('使用新加入的圖片'))"
        self.open_story(job_id, "named('補圖片')")
        self.assertFalse(self.page.run(f"return !!{tick};"))
        self.page.run("named('補圖片').click();")
        card = self.picture(7)
        self.page.run(f"""const draft = await import("/static/js/core/draft.js");
            await draft.setCard("story", "image:2", {json.dumps({k: card[k] for k in ("file", "name", "info")})});
            await new Promise((r) => setTimeout(r, 800));""")
        self.assertTrue(self.page.run(f"return {tick}.querySelector('input').checked;"))
        self.page.run("location.hash = '#/jobs';")
        self.page.until("return !!document.querySelector('[data-view=jobs]');", "another page")
        self.page.run("location.hash = '#/story';")
        self.page.until(f"return !!{tick};", "the question again")
        self.assertTrue(self.page.run(f"return {tick}.querySelector('input').checked;"))
        self.page.run("document.querySelector('.fm-wizard .fm-go').click();")
        self.asked(job_id, "shots")
        self.assertIn("image:2", self.pjob(job_id)["input"]["draft"]["cards"])

    @needs_ffmpeg
    def test_the_result_page_knows_that_the_md_differs(self) -> None:
        job_id = self.story()
        for step in ("script", "shots"):
            job = self.asked(job_id, step)
            data = {"script": job["ask"]["data"].get("script"), "cards": None} if step == "script" else {"shots": job["ask"]["data"]["shots"]}
            reply = self.http.post(f"/api/prompt/jobs/{job_id}/answer", {"step": step, "base_rev": job["rev"], "data": data})
            self.assertEqual(reply.status, 200, reply)
        job = wait(lambda: (j := self.pjob(job_id))["state"] == "done" and j, 25, "written")
        self.put(self.md_draft(""))
        rev = self.http.get("/api/drafts").json["drafts"]["md"]["rev"]
        self.assertEqual(self.http.post("/api/drafts/md/apply", {"base_rev": rev, "prompt_job": job_id}).status, 200)
        same, other = "提示詞已放到「分鏡 md」，還沒生成影片", "「分鏡 md」裡的內容和這裡不同"
        self.open_story(job_id, "seen('section.panel h3').length")
        self.page.until(f"return seen('section.panel h3').some((e) => e.innerText === {json.dumps(same)});", "in the md, not rendered")

        for path, value, back in (("film.picks", "[2]", "null"), ("film.join", '"none"', '"auto"'), ("form.md.render", '"whole"', '"blocks"'),
                                  ("form.md.edits", '{"1": "x"}', "{}")):
            for now, title in ((value, other), (back, same)):
                self.page.run(f"const d = await import('/static/js/core/draft.js'); d.patch('md', '{path}', {now});")
                self.assertIn(title, self.titles(), path)

        unit = job["units"][0]
        reply = self.http.put(f"/api/prompt/jobs/{job_id}/units/{unit['n']}", {"prompt": unit["prompt"].replace("。", "，雨聲漸強。", 1), "base_rev": unit["rev"]})
        self.assertEqual(reply.status, 200, reply)
        new = self.pjob(job_id)["result"]["md_text"]
        self.assertNotEqual(new, job["result"]["md_text"])
        self.page.until(f"return seen('section.panel h3').some((e) => e.innerText === {json.dumps(other)});", "the md holds the old text")
        before = {r["id"] for r in self.http.get("/api/jobs?limit=20").json["rows"]}
        self.page.run("named('用這裡的提示詞生成').click();")
        self.page.until("return !!named('取代', seen('.sheet').pop());", "the question")
        self.page.run("named('取代', seen('.sheet').pop()).click();")
        rows = wait(lambda: [r for r in self.http.get("/api/jobs?limit=20").json["rows"] if r["id"] not in before], 15, "sent")
        self.assertEqual(self.job(rows[0]["id"])["draft"]["form"]["md"]["text"], new)
