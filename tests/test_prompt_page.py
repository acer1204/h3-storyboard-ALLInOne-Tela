"""① 想拍什麼 and ② 完整提示詞 in a real browser: the AI's text arrives in the box, but never over the user's own."""
from __future__ import annotations

import json
import unittest

from .parallel import load_tests                             # noqa: F401
from .test_page import BROWSER, Browser, SharedCase

WISH, BOX = "document.querySelector('[data-field=\"ai.wish\"] textarea')", "document.querySelector('.pr-panel textarea')"


@unittest.skipUnless(BROWSER, "no Chrome, Chromium or Edge")
class WishAndPrompt(SharedCase):
    use_llm = True
    page: Browser

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.page = Browser()
        cls.addClassCleanup(cls.page.close)

    def visit(self, prompt: str = "") -> None:
        self.page.send("Page.navigate", url="about:blank")
        self.page.send("Storage.clearDataForOrigin", origin=f"http://127.0.0.1:{self.http.port}", storageTypes="all")
        for row in self.http.get("/api/prompt/jobs").json["rows"]:
            self.http.delete(f"/api/prompt/jobs/{row['id']}")
        for row in self.http.get("/api/jobs?limit=50").json["rows"]:              # the tests count what was sent
            self.wait_job(row["id"], "done", "error", "canceled")
            self.assertLess(self.http.delete(f"/api/jobs/{row['id']}").status, 300)
        rev = self.http.get("/api/drafts").json["drafts"]["t2v"]["rev"]
        self.http.put("/api/drafts/t2v", {"base_rev": rev, "draft": self.t2v(prompt), "client": "test"})
        self.page.size(1280, 900)
        self.page.open(f"http://127.0.0.1:{self.http.port}/#/gen/t2v", f"{WISH} && {BOX}")

    def ask(self, wish: str) -> None:
        if wish:
            self.page.write(WISH, wish)
        self.page.until("const b = document.querySelector('.pr-go .btn'); if (b.getAttribute('aria-disabled') === 'true' || b.disabled) return false; b.click(); return true;", "the AI can be asked")

    def text(self) -> str:
        return self.page.run(f"return {BOX}.value")

    def test_the_wish_comes_first(self) -> None:
        self.visit()
        self.assertTrue(self.page.run(f"return box({WISH}).bottom < box({BOX}).top"))

    def test_an_empty_box_is_filled(self) -> None:
        self.visit()
        self.ask("海邊的清晨")
        self.page.until(f"return {BOX}.value.includes('integrated_multimodal_description')", "the prompt in the box")
        self.assertFalse(self.page.run("return seen('.pr-unit textarea, .pr-unit .pr-u-body').length"), "the same text is not shown twice")
        first = self.text()
        self.page.run("seen('.toast button').find((b) => b.innerText.includes('復原')).click(); await new Promise((r) => setTimeout(r, 900));")
        self.assertEqual(self.text(), "", "undo stays undone")
        self.page.run("named('填到下面的提示詞').click();")
        self.page.until(f"return {BOX}.value.length > 50", "by hand")
        self.assertEqual(self.text(), first)
        self.ask("山上的黃昏")                                 # the AI's own text, untouched: replaced without a click
        self.page.until("return document.querySelectorAll('.pr-job').length === 1 && seen('.pr-job .b-ok').length > 0", "written again")
        self.page.until("return seen('.pr-job .hint').some((e) => e.innerText.includes('已填入'))", "filled in again")

    def test_own_text_is_kept(self) -> None:
        self.visit("我自己寫的提示詞")
        self.ask("海邊的清晨")
        self.page.until("return !!named('用這個版本')", "the offer")
        self.assertEqual(self.text(), "我自己寫的提示詞")
        self.page.run("named('用這個版本').click();")
        self.page.until(f"return {BOX}.value.includes('integrated_multimodal_description')", "the prompt in the box")

    def test_a_changed_wish_is_not_ignored(self) -> None:
        self.visit()
        self.ask("海邊的清晨")
        self.page.until(f"return {BOX}.value.includes('integrated_multimodal_description')", "the prompt in the box")
        old = self.text()
        self.page.write(WISH, "山上的黃昏")
        self.page.until("return seen('.pr-old').length", "the line below the wish")
        self.page.run("document.querySelector('.g-send').click();")
        self.page.until("return seen('.sheet').length && !!named('照舊的提示詞生成', seen('.sheet').pop());", "the question")
        self.assertEqual(self.http.get("/api/jobs?limit=5").json["rows"], [])
        self.page.run("named('請 AI 重寫', seen('.sheet').pop()).click();")
        self.page.until(f"return {BOX}.value !== {json.dumps(old)} && {BOX}.value.length > 50 || !seen('.pr-old').length", "written again")

    def written(self, wish: str) -> str:
        self.ask(wish)
        self.page.until(f"return {BOX}.value.includes('integrated_multimodal_description')", "the prompt in the box")
        return self.text()

    def test_a_changed_ai_text_is_replaced_and_can_come_back(self) -> None:
        self.visit()
        self.written("海邊的清晨")
        self.page.run("named('台詞').click();")                  # the button that leaves an empty <d>[Chinese] </d>
        mine = self.text()
        self.assertIn("<d>[Chinese] </d>", mine)
        self.ask("山上的黃昏")
        self.page.until(f"return !{BOX}.value.includes('<d>[Chinese] </d>')", "the new text in the box")
        new = self.text()
        self.page.until("return !!named('換回原本的提示詞')", "the way back")
        self.page.run("named('換回原本的提示詞').click();")
        self.page.until(f"return {BOX}.value === {json.dumps(mine)}", "the old text")
        self.page.until("return !!named('用這個版本')", "the new one is still offered")
        self.page.run("named('用這個版本').click();")
        self.page.until(f"return {BOX}.value === {json.dumps(new)}", "the new text again")

    def test_an_unused_text_is_asked_for(self) -> None:
        self.visit("我自己寫的提示詞")
        self.ask("海邊的清晨")
        self.page.until("return !!named('用這個版本')", "the offer")
        self.page.run("document.querySelector('.g-send').click();")
        self.page.until("return seen('.sheet').length && !!named('用新的提示詞生成', seen('.sheet').pop());", "the question")
        self.assertEqual(self.http.get("/api/jobs?limit=5").json["rows"], [])
        self.page.run("named('用新的提示詞生成', seen('.sheet').pop()).click();")
        self.page.until(f"return {BOX}.value.includes('integrated_multimodal_description')", "the new text is used")
        self.page.until("return (await (await fetch('/api/jobs?limit=5')).json()).rows.length === 1", "sent")
        row = self.http.get("/api/jobs?limit=5").json["rows"][0]
        self.assertIn("integrated_multimodal_description", self.http.get(f"/api/jobs/{row['id']}").json["draft"]["form"]["prompt"])

    def test_a_part_written_again_goes_in(self) -> None:
        self.visit()
        self.written("海邊的清晨")
        self.page.write(BOX, "integrated_multimodal_description:\n[Shot 1] 舊的內容")
        self.page.run("document.querySelector('.pr-u-title').click();")
        self.page.until("return !!named('重寫')", "the part is open")
        self.page.run("named('重寫').click();")
        self.page.until("return seen('.sheet').length > 0", "the question what to change")
        self.page.run("named('重寫', seen('.sheet').pop()).click();")
        self.page.until(f"return !{BOX}.value.includes('舊的內容')", "the new text in the box")

    def test_a_later_change_is_asked_about_again(self) -> None:
        """Keeping the old prompt counts for this change only."""
        self.visit()
        self.written("海邊的清晨")
        self.page.run("(await import('/static/js/core/draft.js')).patch('t2v', 'seed.mode', 'random');")
        for n, wish in enumerate(("山上的黃昏", "雨中的街道"), 1):
            self.page.write(WISH, wish)
            self.page.until("return seen('.pr-old').length", "the line below the wish")
            self.page.run("document.querySelector('.g-send').click();")
            self.page.until("return seen('.sheet').length && !!named('照舊的提示詞生成', seen('.sheet').pop());", f"question {n}")
            self.page.run("named('照舊的提示詞生成', seen('.sheet').pop()).click();")
            self.page.until(f"return (await (await fetch('/api/jobs?limit=5')).json()).rows.length === {n}", f"sent {n}")
            self.page.run("await new Promise((r) => setTimeout(r, 400));")

    def test_the_old_text_is_asked_for_once(self) -> None:
        self.visit()
        self.written("海邊的清晨")
        self.page.write(WISH, "山上的黃昏")
        self.page.until("return seen('.pr-old').length", "the line below the wish")
        self.page.run("(await import('/static/js/core/draft.js')).patch('t2v', 'seed.mode', 'random');")
        for n in (1, 2):
            self.page.run("document.querySelector('.g-send').click();")
            if n == 1:
                self.page.until("return seen('.sheet').length && !!named('照舊的提示詞生成', seen('.sheet').pop());", "the question")
                self.page.run("named('照舊的提示詞生成', seen('.sheet').pop()).click();")
            self.page.until(f"return (await (await fetch('/api/jobs?limit=5')).json()).rows.length === {n}", f"sent {n}")
            self.page.run("await new Promise((r) => setTimeout(r, 400));")
