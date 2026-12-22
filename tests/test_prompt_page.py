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
