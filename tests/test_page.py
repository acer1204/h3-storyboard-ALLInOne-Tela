"""The page in a real browser: what the user types is what is sent, and every control can be reached.

Needs Chrome, Chromium or Edge (or the path in TELA_TEST_BROWSER); without one the browser tests are skipped.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import struct
import subprocess
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path
from typing import Any

from h3tela.comfy import WebSocket

from .base import REPO, SharedCase, needs_ffmpeg, wait
from .media import NO_WINDOW
from .parallel import load_tests

PROGRAMS = [os.environ.get(k, "") + p for k in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA")
            for p in ("/Google/Chrome/Application/chrome.exe", "/Microsoft/Edge/Application/msedge.exe")]
BROWSER = os.environ.get("TELA_TEST_BROWSER") or next((p for p in PROGRAMS if Path(p).is_file()), None) or next(
    (p for p in map(shutil.which, ("google-chrome", "chromium", "chromium-browser", "chrome")) if p), "")

TWO = ("===== FEIHOU_SHOT 01 =====\n@range 00:00.00-00:03.00\n第一塊。\n"
       "===== FEIHOU_SHOT 02 =====\n@range 00:03.00-00:06.00\n第二塊。\n")
HELP = """
const seen = (s, r = document) => [...r.querySelectorAll(s)].filter((e) => e.getClientRects().length);
const named = (text, r = document) => seen("button", r).find((e) => e.innerText.trim() === text || e.getAttribute("aria-label") === text)
  || seen("button", r).find((e) => e.innerText.includes(text));
const box = (e) => { const r = e.getBoundingClientRect(); return { left: r.left, right: r.right, top: r.top, bottom: r.bottom, w: r.width, h: r.height }; };
const field = (f) => seen(`[data-field="${f}"]`);
"""


class Wire(WebSocket):
    def say(self, text: str) -> None:
        """One masked text frame of any length."""
        data, mask = text.encode(), secrets.token_bytes(4)
        size = bytes([0x80 | len(data)]) if len(data) < 126 else struct.pack(">BH", 0xFE, len(data)) if len(data) < 65536 else struct.pack(">BQ", 0xFF, len(data))
        self.sock.sendall(b"\x81" + size + mask + bytes(b ^ mask[i & 3] for i, b in enumerate(data)))


class Browser:
    """One headless tab, driven over the DevTools protocol."""

    def __init__(self) -> None:
        self.dir = Path(tempfile.mkdtemp(prefix="h3tela_page_"))
        self.process = subprocess.Popen(
            [BROWSER, "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check", "--disable-extensions",
             "--disable-background-networking",
             "--disable-component-update", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1", "--remote-debugging-port=0", f"--user-data-dir={self.dir}", "about:blank"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **NO_WINDOW)
        note = self.dir / "DevToolsActivePort"

        def lines() -> list[str]:
            try:
                return note.read_text().splitlines()
            except OSError:                              # not there yet, or the browser is still writing it
                return []
        self.port = int(wait(lines, 30, "the browser")[0])
        pages = wait(lambda: [p for p in self._json("/json/list") if p["type"] == "page"], 10, "a tab")
        self.ws = Wire(pages[0]["webSocketDebuggerUrl"], 30.0)
        self.inbox, self.count = self.ws.messages(), 0
        self.send("Page.enable")

    def _json(self, path: str) -> Any:
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}", timeout=10) as answer:
            return json.load(answer)

    def send(self, method: str, **params: Any) -> dict:
        self.count += 1
        self.ws.say(json.dumps({"id": self.count, "method": method, "params": params}))
        for text in self.inbox:
            message = json.loads(text)
            if message.get("id") == self.count:
                if "error" in message:
                    raise AssertionError(f"{method}: {message['error']}")
                return message["result"]
        raise AssertionError("the browser is gone")

    def run(self, code: str) -> Any:
        """Runs the body of an async function in the page and returns its value."""
        done = self.send("Runtime.evaluate", expression=f"(async()=>{{{HELP}{code}}})()", awaitPromise=True, returnByValue=True, userGesture=True)
        if "exceptionDetails" in done:
            raise AssertionError(done["exceptionDetails"].get("exception", {}).get("description", "script error"))
        return done["result"].get("value")

    def until(self, code: str, what: str = "", timeout: float = 20.0) -> Any:
        end = time.monotonic() + timeout
        while True:
            value = self.run(code)
            if value:
                return value
            if time.monotonic() > end:
                shown = self.run("return seen('.sheet, .toast, .g-chip').map((e) => e.innerText.slice(0, 300))")
                raise AssertionError(f"timeout: {what or code}; the page shows {shown}")
            time.sleep(0.05)

    def size(self, width: int, height: int = 900) -> None:
        phone = width < 800
        self.send("Emulation.setDeviceMetricsOverride", width=width, height=height, deviceScaleFactor=1, mobile=phone)
        self.send("Emulation.setTouchEmulationEnabled", enabled=phone)

    def open(self, url: str, ready: str) -> None:
        self.send("Page.navigate", url="about:blank")
        self.send("Page.navigate", url=url)
        self.until(f"return document.readyState === 'complete' && !!({ready})", f"{url}: {ready}")

    def key(self, key: str, code: int, *, ctrl: bool = False, text: str = "") -> None:
        same = {"key": key, "code": key, "windowsVirtualKeyCode": code, "modifiers": 2 if ctrl else 0}
        self.send("Input.dispatchKeyEvent", type="keyDown" if text else "rawKeyDown", text=text, **same)
        self.send("Input.dispatchKeyEvent", type="keyUp", **same)

    def write(self, target: str, text: str) -> None:
        """Puts the cursor into the element (a JavaScript expression), selects its text and types over it."""
        self.run(f"const e = {target}; e.scrollIntoView({{ block: 'center' }}); e.focus(); e.select();")
        if text:
            self.send("Input.insertText", text=text)
        else:
            self.key("Delete", 46)

    def close(self) -> None:
        try:
            self.send("Browser.close")
        except (AssertionError, OSError):
            pass
        self.ws.close()
        try:
            self.process.wait(10)
        except subprocess.TimeoutExpired:
            self.process.kill()
        for _ in range(50):                                 # its helpers hold the files a little longer
            shutil.rmtree(self.dir, True)
            if not self.dir.exists():
                break
            time.sleep(0.1)


@unittest.skipUnless(BROWSER, "no Chrome, Chromium or Edge")
class PageTest(SharedCase):
    page: Browser

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.page = Browser()
        cls.addClassCleanup(cls.page.close)

    def put(self, draft: dict) -> None:
        ws = draft["ws"]
        self.page.send("Page.navigate", url="about:blank")              # an open page would save its own draft again
        self.page.send("Storage.clearDataForOrigin", origin=f"http://127.0.0.1:{self.http.port}", storageTypes="all")

        def stored() -> bool:
            rev = self.http.get("/api/drafts").json["drafts"][ws]["rev"]
            return self.http.put(f"/api/drafts/{ws}", {"base_rev": rev, "draft": draft, "client": "test"}).status == 200

        wait(stored, 5, "the draft on the server")

    def saved(self, ws: str) -> dict:
        return self.http.get("/api/drafts").json["drafts"][ws]["draft"]

    def show(self, route: str, ready: str, width: int = 1440, height: int = 900) -> None:
        self.page.size(width, height)
        self.page.open(f"http://127.0.0.1:{self.http.port}/#/{route}", ready)

    def md(self) -> None:
        self.put(self.md_draft(TWO, cards={"image:1": self.picture()}))
        self.show("md", "document.querySelectorAll('.fm-clock').length === 3")

    def newest(self, before: set[str]) -> dict:
        """The draft of the job that was sent meanwhile."""
        def fresh() -> list:
            return [r for r in self.http.get("/api/jobs?limit=20").json["rows"] if r["id"] not in before]

        try:
            rows = wait(fresh, 10)
        except AssertionError:
            self.fail(f"nothing was sent: {self.page.run('return seen(`.sheet,.toast,.fm-why`).map((e) => e.innerText)')}")
        return self.job(rows[0]["id"])["draft"]

    def known(self) -> set[str]:
        return {r["id"] for r in self.http.get("/api/jobs?limit=20").json["rows"]}

    # ---- what is typed is what is sent

    @needs_ffmpeg
    def test_ctrl_enter_takes_the_field_in_use(self) -> None:
        self.put(self.draft("replace", cards={"image:1": self.picture(), "video:1": self.video(145)}))
        end = "document.querySelector('[data-field=\"cards.video:1.trim.1\"] input')"
        self.show("gen/replace", end)
        before = self.known()
        self.page.write(end, "2")
        self.page.key("Enter", 13, ctrl=True)
        self.assertEqual(self.newest(before)["cards"]["video:1"]["trim"], [0, 2])

    def test_run_waits_for_the_md(self) -> None:
        self.md()
        before = self.known()
        self.page.write("document.querySelectorAll('.fm-clock')[1]", "2")
        self.page.run("document.activeElement.blur(); document.querySelector('.fm-go').click();")
        self.assertIn("00:02.000", self.newest(before)["form"]["md"]["text"])

    def test_raw_md_survives_a_reload(self) -> None:
        self.md()
        self.page.run("named('原文').click();")
        self.page.write("document.querySelector('.fm-raw')", TWO + "尾巴")
        self.page.send("Page.reload")
        wait(lambda: self.saved("md")["form"]["md"]["text"].endswith("尾巴"), 20, "the typed text on the server")

    # ---- md view

    def test_block_without_text_is_no_error(self) -> None:
        self.put(self.md_draft(""))
        self.show("md", "document.querySelector('.fm-drop')")
        self.page.run("named('新', document.querySelector('.fm-drop')).click();")
        self.page.until("return seen('.fm-why').some((e) => e.innerText.includes('還沒有完整提示詞'));", "the hint")
        self.assertEqual(self.page.run("return seen('.fm-trouble,.fm-findings li').map((e) => e.innerText);"), [])
        self.put(self.md_draft(TWO.replace("00:03.00-00:06.00", "00:06.00-00:05.00")))
        self.show("md", "document.querySelector('.fm-trouble')")                       # a real error still shows

    def test_range_box(self) -> None:
        self.md()
        ticks = "return seen('.fm-block input[type=checkbox]').map((e) => e.checked);"
        for text, want in (("2", [False, True]), ("9", [False, True]), ("", [True, True])):
            self.page.write("document.querySelector('.fm-range')", text)
            self.page.key("Enter", 13, text="\r")
            self.assertEqual(self.page.run(ticks), want, repr(text))

    # ---- controls

    @needs_ffmpeg
    def test_white_model_has_its_settings(self) -> None:
        self.put(self.draft("replace", cards={"image:1": self.picture(), "video:1": self.video()}, form={"face": {"mode": "white"}}))
        self.show("gen/replace", "document.querySelector('[data-field=\"form.face.mode\"]')")
        self.page.run("window.dispatchEvent(new CustomEvent('h3:focus', { detail: { ws: 'replace', field: 'form.face.region', block: null } }));")
        self.page.until("return field('form.face.region').length && field('form.face.depth').length;", "range and strength")

    def test_default_model_appears_when_the_lists_come_late(self) -> None:
        self.put(self.t2v())
        self.show("gen/t2v", "document.querySelector('[data-field=\"models.checkpoint\"] select')")
        want = self.app.catalog.default_checkpoint("t2v")
        self.assertEqual(self.page.run("""const draft = await import("/static/js/core/draft.js"), store = await import("/static/js/core/store.js");
            const lists = store.get("catalog"); store.set("catalog", null); draft.patch("t2v", "models.checkpoint", ""); store.set("catalog", lists);
            return [draft.get("t2v").models.checkpoint, document.querySelector('[data-field="models.checkpoint"] select').value];"""), [want, want])

    @needs_ffmpeg
    def test_replacement_film_takes_one_video(self) -> None:
        clip = self.video(tag="one")
        self.video(tag="two")
        self.put(self.draft("rfilm", cards={"video:1": clip}))
        self.show("rfilm", "document.querySelector('[data-field^=\"cards.video\"]')")
        self.page.run("named('從媒體庫選', seen('.fm-view .panel').find((p) => p.querySelector('[data-field^=\"cards.video\"]'))).click();")
        self.page.until("return seen('.sheet .rc-pick, .sheet [aria-pressed], .sheet [role=option]').length;", "files to choose")
        self.page.run("seen('.sheet .rc-pick, .sheet [aria-pressed], .sheet [role=option]').forEach((e) => e.click());")
        self.page.run("named('使用選取的檔案', seen('.sheet').pop()).click();")
        self.page.until("return seen('.toast').length;", "the answer")
        self.assertEqual(self.page.run("const d = await import('/static/js/core/draft.js'); return Object.keys(d.get('rfilm').cards);"), ["video:1"])

    # ---- layout

    def test_toasts_leave_the_bar_free(self) -> None:
        self.put(self.t2v())
        for width in (1440, 900, 375):
            for route in ("gen/t2v", "md", "story"):
                self.show(route, "document.querySelector('.g-bar,.fm-bar')" if route != "md" else "document.querySelector('.fm-view')", width)
                self.page.run('const { toast } = await import("/static/js/core/ui.js"); toast("一"); toast("二", { kind: "warn" });')
                self.page.until("""const bar = seen(".g-bar,.fm-bar")[0]; if (!bar) return true;
                    const a = box(document.getElementById("toasts")), b = box(bar); return a.bottom <= b.top || a.top >= b.bottom;""",
                                f"the toasts cover the bar: {width} {route}", 2)
                steady = self.page.run("""const bar = seen(".g-bar,.fm-bar")[0], out = []; if (!bar) return [];
                    const { toast } = await import("/static/js/core/ui.js"); toast("三");
                    for (let i = 0; i < 40; i++) { const a = box(document.getElementById("toasts")), b = box(bar); if (a.bottom > b.top && a.top < b.bottom) out.push(i); await new Promise((r) => setTimeout(r, 15)); }
                    return out;""")
                self.assertEqual(steady, [], f"the toasts come back over the bar: {width} {route}")

    def test_phone_tab_never_leaves_the_text_behind(self) -> None:
        tab = "document.querySelector('#phonebar [data-id=gen]').click();"
        self.show("gen/t2v", "document.querySelector('.g-bar')", 390)
        self.page.run(tab)
        self.assertEqual(self.page.run("return location.hash;"), "#/gen/t2v")
        self.page.run("location.hash = '#/jobs';")
        self.page.until("return !!document.querySelector('[data-view=jobs]');", "the jobs")
        self.page.run(tab)
        self.page.until("return location.hash.startsWith('#/gen') && !!document.querySelector('[data-view=gen] .g-bar');", "the generation page")
        self.assertEqual(self.page.run("const r = await import('/static/js/core/router.js'); return r.current().sub;"), "t2v")

    def test_without_comfyui_the_way_to_start_it_is_shown(self) -> None:
        self.show("engine", "seen('.sh-table').length")
        self.fake.offline()
        self.page.until("return !!named('怎麼處理');", "the strip", 20)
        self.assertEqual(self.page.run("return seen('.sh-table').length;"), 0)
        self.page.run("named('怎麼處理').click();")
        self.page.until("return seen('ol.sh-credits li').length === 4;", "the steps")
        self.fake.online()
        self.page.until("return !seen('ol.sh-credits').length;", "ComfyUI is back", 30)

    def test_lora_head_stays_in_its_column(self) -> None:
        self.put(self.t2v(loras=[{"on": True, "lora": name, "strength": 1} for name in self.fake.loras[:2]]))
        for width in (1110, 1440):
            self.show("gen/t2v", "document.querySelector('.sh-lora')", width)
            wide, inner = self.page.run("""const a = box(document.querySelector(".sh-head").closest(".panel")).right;
                return [a, Math.max(...seen(".sh-head button,.sh-lora button").map((e) => box(e).right))];""")
            self.assertLess(inner, wide, width)
            hit = self.page.run("""const a = box(document.querySelector(".sh-lora .sh-str")), b = box(document.querySelector(".sh-lora .sh-acts"));
                return a.right > b.left && a.bottom > b.top;""")
            self.assertFalse(hit, f"strength and buttons overlap at {width}")

    def test_touch_targets(self) -> None:
        self.put(self.draft("fl", cards={"image:1": self.picture(1), "image:2": self.picture(2)}))
        self.show("gen/fl", "document.querySelector('.slot .sx')", 375, 812)
        small = self.page.run("""const out = [];
            for (const e of seen("button,select,input:not([type=checkbox],[type=file],.sr-only)")) {
              if (e.disabled) continue;
              const r = box(e); if (r.w < 39.5 || r.h < 39.5) out.push(`${e.className} ${e.innerText.trim()} ${Math.round(r.w)}x${Math.round(r.h)}`);
            } return out;""")
        self.assertEqual(small, [])


class WordsTest(unittest.TestCase):
    def test_one_word_for_one_thing(self) -> None:
        """幀 for frames everywhere, 塊 for the blocks of a storyboard."""
        texts = {p.name: p.read_text(encoding="utf-8") for p in (REPO / "static/js/i18n").glob("*.js")}
        self.assertEqual([name for name, text in texts.items() if "影格" in text], [])
        found = re.findall(r'"(films\.(?:piece_n|step\.blocks|wiz\.units|flag_why|ask\.(?!source|again)|rfilm\.(?!video_hint))[\w.]*)": "([^"]*)"', texts["films.js"])
        self.assertGreater(len(found), 40)
        self.assertEqual([key for key, text in found if "段" in text.replace("分段接續", "")], [])


if __name__ == "__main__":
    unittest.main()
