"""生成清單 and 製作包 in a real browser: what was typed last is what is sent, and a changed pack shows its new shots."""
from __future__ import annotations

import io
import unittest
import zipfile

from . import media
from .base import needs_ffmpeg, wait
from .parallel import load_tests                             # noqa: F401
from .test_chain import pack_zip, shots
from .test_page import BROWSER, Browser, SharedCase

PROMPT = "document.querySelector('.rc-item .rc-prompt')"
# a slow line: saves of a card arrive late, so a request sent after them would overtake them
SLOW = """const real = window.fetch;
window.fetch = async (url, opt) => {
  if (opt?.method === "PUT" && String(url).includes("/api/items/")) {
    await new Promise((r) => setTimeout(r, 700));
    if (window.noSave) return new Response(JSON.stringify({ error: { code: "internal", message: "x", details: {} } }), { status: 500, headers: { "Content-Type": "application/json" } });
  }
  return real(url, opt);
};"""


@unittest.skipUnless(BROWSER, "no Chrome, Chromium or Edge")
class RecordsPage(SharedCase):
    page: Browser

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.page = Browser()
        cls.addClassCleanup(cls.page.close)

    def show(self, route: str, ready: str) -> None:
        self.page.size(1280, 900)
        self.page.open(f"http://127.0.0.1:{self.http.port}/#/{route}", ready)

    def card(self, prompt: str) -> str:
        for item in self.http.get("/api/items?ws=t2v").json["items"]:
            self.http.post("/api/items/delete", {"ids": [item["id"]]})
        made = self.http.post("/api/items", {"drafts": [self.t2v(prompt)]}).json["items"][0]["id"]
        self.show("gen/t2v", PROMPT)
        self.page.run(f"{PROMPT}.closest('details').open = true; {SLOW}")
        return made

    def item(self) -> dict:
        return self.http.get("/api/items?ws=t2v").json["items"][0]

    def type_and_send(self, text: str) -> None:
        self.page.write(PROMPT, text)
        self.page.run(f"const go = {PROMPT}.closest('.rc-item').rc.go; {PROMPT}.blur(); go.click();")

    def test_a_card_is_sent_as_typed(self) -> None:
        for before in ("舊的", ""):                          # an empty card would be written by the AI instead
            self.card(before)
            self.type_and_send(f"新的，之前是「{before}」")
            job = wait(lambda: self.item()["jobs"], 20, "the job")[0]
            self.assertEqual(self.job(job)["draft"]["form"]["prompt"], f"新的，之前是「{before}」")

    def test_nothing_is_sent_when_the_card_was_not_saved(self) -> None:
        self.card("舊的")
        self.page.run("window.noSave = true;")
        self.type_and_send("新的")
        self.page.until("return seen('.toast').length && !document.querySelector('.rc-item .btn.busy');", "the answer")
        self.assertEqual((self.item()["state"], self.page.run(f"return {PROMPT}.value;")), ("pending", "新的"))
        self.page.run(f"window.noSave = false; {PROMPT}.closest('.rc-item').rc.go.click();")
        job = wait(lambda: self.item()["jobs"], 20, "the job")[0]
        self.assertEqual(self.job(job)["draft"]["form"]["prompt"], "新的")

    def test_typing_goes_on_during_a_save(self) -> None:
        self.card("舊的")
        self.page.write(PROMPT, "一")
        self.page.run(f"{PROMPT}.blur();")
        self.type_and_send("二")
        job = wait(lambda: self.item()["jobs"], 20, "the job")[0]
        self.assertEqual(self.job(job)["draft"]["form"]["prompt"], "二", "the second save waits for the first")

    def test_the_question_comes_before_adding(self) -> None:
        for item in self.http.get("/api/items?ws=t2v").json["items"]:
            self.http.post("/api/items/delete", {"ids": [item["id"]]})
        self.show("gen/t2v", "document.querySelector('[data-field=\"ai.wish\"] textarea') && document.querySelector('.rc-batch')")
        self.page.run("""const s = await import("/static/js/gen/submit.js");
            s.registerQuestion(() => ({ code: "x", level: "confirm", text: "先問", actions: [] })); named("加入清單").click();""")
        self.page.until("return seen('.sheet').some((e) => e.innerText.includes('先問'));", "the question")
        self.page.key("Escape", 27)
        self.page.until("return !seen('.sheet').length;", "closed")
        self.assertEqual(self.http.get("/api/items?ws=t2v").json["items"], [])
        self.page.run("named('加入清單').click();")
        self.page.until("return seen('.sheet').length;", "asked again")
        self.page.run("seen('.sheet .g-choice').pop().click();")
        self.page.until("return seen('.rc-item').length === 1;", "added")

    @needs_ffmpeg
    def test_a_changed_pack_shows_its_new_shots(self) -> None:
        def write(n: int) -> None:
            media.write(folder / "shotlist.html", zipfile.ZipFile(io.BytesIO(pack_zip(shots(n)))).read("shotlist.html"))

        folder = self.tmp / "packs" / "one"
        write(2)
        media.write(folder / "img" / "hero.png", media.png())
        self.http.patch("/api/config", {"set": {"pack_roots": [str(folder.parent)]}})
        pack = self.http.post("/api/packs/folder", {"path": str(folder)}).json
        self.show(f"packs/{pack['id']}", "document.querySelectorAll('.fm-shotrow').length === 2")
        check = {"lang": "zh", "transitions": {}}
        self.page.run("document.querySelector('.fm-shotrow').mark = 1;")
        self.assertEqual(self.http.post(f"/api/packs/{pack['id']}/prepare", check).status, 200)
        self.page.run("await new Promise((r) => setTimeout(r, 500));")
        self.assertEqual(self.page.run("return document.querySelector('.fm-shotrow').mark;"), 1, "same shots: nothing is built again")
        write(3)
        self.assertEqual(self.http.post(f"/api/packs/{pack['id']}/prepare", check).status, 200)
        self.page.until("return document.querySelectorAll('.fm-shotrow').length === 3;", "the new shot")
