"""Common ground of the tests: a temporary app with the fakes, an HTTP client and draft builders."""
from __future__ import annotations

import copy
import http.client
import importlib
import json
import os
import shutil
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote

from . import media
from .fake_comfy import FakeComfy
from .fake_llm import FakeLLM

REPO = Path(__file__).resolve().parent.parent
FAST = {"experience_s": 0.15, "monitor_active_s": 0.15, "monitor_idle_s": 0.15, "ws_retry_s": 0.05, "ws_ping_s": 5.0, "queue_wait_s": 0.04,
        "chain_grace_s": 0.4, "chain_poll_s": 0.03, "miss_limit": 4, "llm_retry_s": 0.05, "loading_quiet_s": 0.1,
        "gate_free_s": 0.3, "gate_poll_s": 0.02, "llm_idle_s": 5.0, "llm_total_s": 20.0, "job_poll_s": 0.05,
        "refmod_s": 10.0}
SAFE = "/?&=%:,+-_.~!*'()"
SECRET_KEY = "sk-test-very-secret-key"

needs_ffmpeg = unittest.skipUnless(media.HAVE_FFMPEG, "ffmpeg is not installed")


def module(name: str) -> Any:
    """Imports h3tela.<name>; the test is skipped while the module does not exist yet."""
    try:
        return importlib.import_module(f"h3tela.{name}")
    except ModuleNotFoundError as exc:
        if exc.name and exc.name.startswith("h3tela"):
            raise unittest.SkipTest(f"{exc.name} does not exist") from exc
        raise


def wait(fn: Callable[[], Any], timeout: float = 15.0, what: str = "") -> Any:
    """Polls until fn() is true and returns its value; AssertionError with `what` after the timeout."""
    end = time.monotonic() + timeout
    while True:
        value = fn()
        if value:
            return value
        if time.monotonic() > end:
            raise AssertionError(f"timeout: {what or fn}")
        time.sleep(0.01)


class Reply:
    def __init__(self, status: int, headers: dict[str, str], data: bytes):
        self.status, self.headers, self.data = status, headers, data

    @property
    def json(self) -> Any:
        return json.loads(self.data.decode("utf-8"))

    @property
    def code(self) -> str:
        """The code of the error envelope, "" for a success."""
        try:
            return self.json["error"]["code"]
        except (ValueError, KeyError, TypeError, UnicodeDecodeError):
            return ""

    def __repr__(self) -> str:
        return f"<{self.status} {self.data[:300].decode('utf-8', 'replace')}>"


class Door:
    """A port that drops every connection at once: "nothing there" without the two seconds Windows needs for that."""

    def __init__(self) -> None:
        self.sock = socket.create_server(("127.0.0.1", 0))
        self.url = f"http://127.0.0.1:{self.sock.getsockname()[1]}"
        threading.Thread(target=self._drop, daemon=True).start()

    def _drop(self) -> None:
        while True:
            try:
                media.hang_up(self.sock.accept()[0])
            except OSError:
                return


NOBODY = Door()


class Client:
    def __init__(self, port: int):
        self.port = port
        self._kept = threading.local()          # one open connection per thread for plain GETs, which are polled a lot

    def call(self, method: str, path: str, body: Any = None, *, raw: bytes | None = None,
             headers: dict[str, str | None] | None = None, host: str | None = None, timeout: float = 30) -> Reply:
        """headers: a value None removes the default header."""
        if method == "GET" and not headers and not host and raw is None:
            reply = self._poll(path, timeout)
            if reply:
                return reply
        head: dict[str, str | None] = {"Host": host or f"127.0.0.1:{self.port}"}
        data = raw
        if method not in ("GET", "HEAD", "OPTIONS"):
            head["X-H3Tela"] = "1"
            if raw is None:
                data = json.dumps(body if body is not None else {}, ensure_ascii=False).encode()
                head["Content-Type"] = "application/json"
            head["Content-Length"] = str(len(data or b""))
        head.update(headers or {})
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        try:
            conn.putrequest(method, quote(path, safe=SAFE), skip_host=True, skip_accept_encoding=True)
            for key, value in head.items():
                if value is not None:
                    conn.putheader(key, value)
            conn.endheaders()
            if data:
                try:
                    conn.send(data)
                except ConnectionError:
                    pass                                    # refused early; the answer is still readable
            res = conn.getresponse()
            return Reply(res.status, {k.lower(): v for k, v in res.getheaders()}, res.read())
        finally:
            if conn.sock:
                media.hang_up(conn.sock)
            conn.close()

    def _poll(self, path: str, timeout: float) -> Reply | None:
        conn = getattr(self._kept, "conn", None) or http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        self._kept.conn = conn
        try:
            conn.request("GET", quote(path, safe=SAFE))
            res = conn.getresponse()
            return Reply(res.status, {k.lower(): v for k, v in res.getheaders()}, res.read())
        except (OSError, http.client.HTTPException):
            conn.close()                                    # an idle connection may be closed: a new one decides
            self._kept.conn = None
            return None

    def get(self, path: str, **kw: Any) -> Reply:
        return self.call("GET", path, **kw)

    def post(self, path: str, body: Any = None, **kw: Any) -> Reply:
        return self.call("POST", path, body, **kw)

    def put(self, path: str, body: Any = None, **kw: Any) -> Reply:
        return self.call("PUT", path, body, **kw)

    def patch(self, path: str, body: Any = None, **kw: Any) -> Reply:
        return self.call("PATCH", path, body, **kw)

    def delete(self, path: str, **kw: Any) -> Reply:
        return self.call("DELETE", path, **kw)


class AppCase(unittest.TestCase):
    """setUp builds an app in a temporary folder.

    needs     services that must exist, else the test is skipped (test_complete fails for them)
    comfy     start a FakeComfy and point the app at it
    run       start the threads and the HTTP server
    llm       start a FakeLLM and configure it
    """

    needs: tuple[str, ...] = ()
    comfy = True
    run_app = True
    use_llm = False
    config: dict[str, Any] = {}
    overrides: dict[str, Any] = {}
    tuning: dict[str, float] = {}
    maxDiff = 3000

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="h3tela_test_"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        saved = {k: os.environ.pop(k) for k in list(os.environ) if k.startswith("H3TELA_")}
        self.addCleanup(os.environ.update, saved)
        self.fake: FakeComfy | None = None
        self.llm: FakeLLM | None = None
        self.app: Any = None
        values: dict[str, Any] = {"comfy_url": NOBODY.url}
        if self.comfy:
            self.fake = FakeComfy(root=self.tmp / "comfy")
            values["comfy_url"] = self.fake.start()
            self.addCleanup(self.fake.stop)
            values["media_root"], values["input_root"] = str(self.fake.output), str(self.fake.input)
        else:
            for name in ("output", "input"):
                (self.tmp / name).mkdir()
            values["media_root"], values["input_root"] = str(self.tmp / "output"), str(self.tmp / "input")
        if self.use_llm:
            self.llm = FakeLLM().start()
            self.addCleanup(self.llm.stop)
            values.update(llm_url=self.llm.url, llm_api_key=SECRET_KEY, llm_shares_gpu="no")
        values["min_free_gb"] = 0
        values.update(self.config)
        self.config_path = self.tmp / "config.json"
        self.config_path.write_text(json.dumps(values), encoding="utf-8")
        self.addCleanup(self.close)
        self.open()

    # -------------------------------------------------------- app

    def open(self, **tuning: float) -> Any:
        """Creates (and starts) the app; after close() this is a server restart on the same data."""
        try:
            from h3tela.app import create_app
            self.app = create_app(dict(self.overrides), config_path=self.config_path, data_dir=self.tmp / "data",
                                  tuning={**FAST, **self.tuning, **tuning})
        except ModuleNotFoundError as exc:
            self.skipTest(f"{exc.name} does not exist")
        for name in self.needs:
            if getattr(self.app, name, None) is None:
                self.close()
                self.skipTest(f"service {name} does not exist")
        if self.run_app:
            self.app.start()
            _, port = self.app.serve("127.0.0.1", 0)
            self.http = Client(port)
            if self.comfy and self.app.comfy is not None:
                wait(lambda: self.app.comfy.online and self.fake.sockets, what="comfy client online")
                if self.app.catalog is not None:
                    wait(self.app.catalog.get, what="catalog")
                wait(lambda: (self.app.comfy.status or {}).get("tela", {}).get("state") not in (None, "unknown"),
                     what="engine state known")
        return self.app

    def close(self) -> None:
        app, self.app = self.app, None
        if app is not None:
            app.stop()

    def crash(self) -> None:
        """Ends the app without letting the services tidy up: what a killed process leaves on disk."""
        app, self.app = self.app, None
        copied = threading.Event()

        def dead(*_args: Any, **_kw: Any) -> None:          # a prompt sent after the copy would be one the disk knows nothing of
            copied.wait(10)
            raise module("errors").Cancelled()

        if app.comfy is not None:
            app.comfy.submit = dead
        frozen = self.tmp / "frozen"
        shutil.rmtree(frozen, ignore_errors=True)
        ignore = shutil.ignore_patterns("lock", "*.log")
        for _ in range(20):
            try:
                shutil.copytree(self.tmp / "data", frozen, ignore=ignore, dirs_exist_ok=True)
                break
            except (OSError, shutil.Error):
                time.sleep(0.02)
        copied.set()
        app.stop()
        shutil.rmtree(self.tmp / "data", ignore_errors=True)
        shutil.copytree(frozen, self.tmp / "data", dirs_exist_ok=True)

    def tearDown(self) -> None:
        """Nothing the contract forbids was sent to ComfyUI (and the fake itself did not break)."""
        if self.fake:
            self.assertEqual(self.fake.violations, [])

    # -------------------------------------------------------- media and drafts

    def asset(self, data: bytes, name: str) -> dict:
        ext = name.rsplit(".", 1)[-1]
        return self.app.assets.add_bytes(data, ext, name)

    def card(self, data: bytes, name: str, **more: Any) -> dict:
        found = self.asset(data, name)
        return {"file": found["file"], "name": name, "info": found["info"], **more}

    def picture(self, seed: int = 1, w: int = 96, h: int = 54, **more: Any) -> dict:
        return self.card(media.png(w, h, seed), f"圖{seed}.png", **more)

    def video(self, frames: int = 73, *, audio: str = "tone", w: int = 96, h: int = 54, tag: str = "", **more: Any) -> dict:
        return self.card(media.clip(frames, w, h, audio=audio, tag=tag), "影片.mp4", **more)

    def draft(self, ws: str, *, cards: dict | None = None, form: dict | None = None, **more: Any) -> dict:
        forms = module("forms")
        draft = forms.default_draft(ws)
        draft["models"]["checkpoint"] = self.fake.checkpoints[0] if self.fake else "x.safetensors"
        draft["seed"] = {"mode": "fixed", "value": 42}
        if ws in ("multi", "replace", "fl", "t2v"):
            draft["form"]["prompt"] = "把 <Video 1> 里的人换成 <Picture 1> 里的人。" if ws == "replace" else "清晨的海边。"
            draft["form"]["auto_fill"] = False
        deep(draft["form"], form or {})
        draft["cards"] = dict(cards or {})
        for key, value in more.items():
            draft[key] = deep(draft[key], value) if isinstance(draft.get(key), dict) and isinstance(value, dict) else value
        return draft

    def t2v(self, prompt: str = "清晨的海边。", **more: Any) -> dict:
        form = {"prompt": prompt, "seconds": 1, **more.pop("form", {})}
        return self.draft("t2v", form=form, **more)

    def md_draft(self, text: str, *, ws: str = "md", **more: Any) -> dict:
        draft = self.draft(ws, **more)
        draft["form"]["md"]["text"] = text
        draft["form"]["ratio"] = more.get("form", {}).get("ratio", "16:9")
        return draft

    # -------------------------------------------------------- jobs

    def submit(self, draft: dict, status: int = 201, **body: Any) -> dict:
        reply = self.http.post("/api/jobs", {"draft": draft, "confirm": body.pop("confirm", []),
                                             "idem": body.pop("idem", ""), "title": "", "item": "", **body})
        self.assertEqual(reply.status, status, reply)
        return reply.json

    def job(self, job_id: str) -> dict:
        reply = self.http.get(f"/api/jobs/{job_id}")
        self.assertEqual(reply.status, 200, reply)
        return reply.json

    def wait_job(self, job_id: str, *states: str, timeout: float = 25.0) -> dict:
        states = states or ("done", "reused", "error", "canceled")
        last: dict = {}

        def reached() -> dict | None:
            nonlocal last
            last = self.job(job_id)
            return last if last["state"] in states else None

        try:
            return wait(reached, timeout, "job")
        except AssertionError:
            slim = {k: last.get(k) for k in ("state", "wait", "error", "runs", "next", "film", "cancel")}
            raise AssertionError(f"job never reached {states}: {json.dumps(slim, ensure_ascii=False)}") from None

    def codes(self, draft: dict, level: str = "", **kw: Any) -> list[str]:
        """Issue codes of a preflight, all or those of one level."""
        check = self.app_check(draft, **kw)
        return [i["code"] for i in check["issues"] if level in ("", i["level"])]

    def app_check(self, draft: dict, **kw: Any) -> dict:
        return module("preflight").run(self.app, copy.deepcopy(draft), **kw)


class SharedCase(AppCase):
    """One app for all tests of the class: for tests that only read or that clean up after themselves."""

    _box: dict[str, Any] | None = None

    def setUp(self) -> None:
        cls = type(self)
        if cls._box is None:
            super().setUp()
            cls._box = {k: getattr(self, k) for k in ("tmp", "fake", "llm", "app", "config_path")}
            cls._box["http"] = getattr(self, "http", None)
        self.__dict__.update(cls._box)

    def addCleanup(self, fn: Callable, *args: Any, **kw: Any) -> None:
        if type(self)._box is None:
            type(self).addClassCleanup(fn, *args, **kw)
        else:
            super().addCleanup(fn, *args, **kw)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._box = None
        super().tearDownClass()

    def edit_catalog(self, **changes: Any) -> None:
        """Changes the plugin's catalog for one test."""
        before = copy.deepcopy(self.fake.catalog)

        def restore() -> None:
            self.fake.catalog = before
            self.app.catalog.refresh()

        self.fake.catalog = {**copy.deepcopy(before), **changes}
        self.app.catalog.refresh()
        self.addCleanup(restore)


def deep(base: dict, more: dict) -> dict:
    """Merges `more` into `base` in place, nested objects too."""
    for key, value in more.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            deep(base[key], value)
        else:
            base[key] = value
    return base


def md_text(*blocks: str | dict, header: str = "@aspect 16:9") -> str:
    """Builds an md. A block = "0-5" or {"range": "0-5", "keys": [...], "prompt": "..."}."""
    out = [header] if header else []
    for n, block in enumerate(blocks, 1):
        if isinstance(block, str):
            block = {"range": block}
        out += [f"===== FEIHOU_SHOT {n:02} =====", f"@range {block['range']}", *block.get("keys", ["@pictures 1"])]
        out.append(block.get("prompt", f"第 {n} 块的提示词。"))
    return "\n".join(out) + "\n"
