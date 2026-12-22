"""5.1, 5.2: who may call what, and what an answer may contain."""
from __future__ import annotations

import json
import re

from . import media
from .base import SECRET_KEY, AppCase, SharedCase, module, needs_ffmpeg, wait
from .parallel import load_tests

LOCAL_ONLY = [("GET", "/api/config"), ("PATCH", "/api/config"), ("POST", "/api/engine/stop"), ("POST", "/api/engine/download"),
              ("POST", "/api/history/clear"), ("POST", "/api/refmod"), ("GET", "/api/cleanup"), ("POST", "/api/cleanup"),
              ("POST", "/api/trash/empty"), ("POST", "/api/skills/reload"), ("POST", "/api/packs/folder")]
API_OF = {"/api/config": "api_core", "/api/engine": "api_comfy", "/api/history": "api_jobs", "/api/refmod": "api_media",
          "/api/cleanup": "api_media", "/api/trash": "api_media", "/api/skills": "api_prompt", "/api/packs": "api_films"}


class Base(SharedCase):
    comfy = False

    def there(self, path: str) -> bool:
        """False while the API module of this route does not exist."""
        name = next((m for start, m in API_OF.items() if path.startswith(start)), "")
        return not any(name in missing for missing in self.app.missing)

    def envelope(self, reply, status: int, code: str) -> None:
        self.assertEqual((reply.status, reply.code), (status, code), reply)
        self.assertEqual(set(reply.json), {"error"})
        self.assertEqual(set(reply.json["error"]), {"code", "message", "details"})
        self.assertRegex(reply.json["error"]["message"], r"[\u4e00-\u9fff]", "a Chinese message")


class Requests(Base):
    def test_host(self) -> None:
        port = self.http.port
        for host in (f"127.0.0.1:{port}", f"localhost:{port}", "localhost", f"[::1]:{port}"):
            self.assertEqual(self.http.get("/api/about", host=host).status, 200, host)
        for host in ("evil.example", f"evil.example:{port}", "192.168.1.5", "localhost.evil.example", "127.0.0.1.nip.io", "a@localhost"):
            self.envelope(self.http.get("/api/about", host=host), 421, "bad_host")
            self.envelope(self.http.get("/", host=host), 421, "bad_host")

    def test_changing_requests_need_our_header(self) -> None:
        path, body = "/api/settings", {"base_rev": 0, "set": {}, "delete": []}
        self.assertEqual(self.http.patch(path, body).status, 200)
        self.envelope(self.http.patch(path, body, headers={"X-H3Tela": None}), 403, "cross_site")
        self.envelope(self.http.patch(path, body, headers={"Sec-Fetch-Site": "cross-site"}), 403, "cross_site")
        self.envelope(self.http.patch(path, body, headers={"Origin": "https://evil.example"}), 403, "cross_site")
        self.envelope(self.http.patch(path, body, headers={"Origin": "null"}), 403, "cross_site")
        self.envelope(self.http.patch(path, body, headers={"Origin": "http://127.0.0.1:1"}), 403, "cross_site")
        same = {"Origin": f"http://127.0.0.1:{self.http.port}", "Sec-Fetch-Site": "same-origin"}
        self.assertEqual(self.http.patch(path, body, headers=same).status, 200)

    def test_options_gives_no_cors(self) -> None:
        reply = self.http.call("OPTIONS", "/api/settings", headers={"Origin": "https://evil.example",
                                                                    "Access-Control-Request-Method": "PATCH"})
        self.assertEqual(reply.status, 403)
        self.assertFalse([h for h in reply.headers if h.startswith("access-control")])

    def test_a_request_line_without_version(self) -> None:
        import socket
        with socket.create_connection(("127.0.0.1", self.http.port), timeout=5) as sock:
            sock.sendall(b"GET /\r\n\r\n")
            self.assertIn(b"bad_host", sock.makefile("rb").read())

    def test_errors_have_an_envelope(self) -> None:
        self.envelope(self.http.get("/api/nope"), 404, "no_route")
        self.assertEqual(self.http.delete("/api/about").status, 405)
        self.envelope(self.http.call("PATCH", "/api/settings", raw=b"{", headers={"Content-Type": "application/json"}),
                      400, "bad_json")
        for raw in (b"[]", b"5", b"\xff\xfe", b"[" * 100000):
            reply = self.http.call("PATCH", "/api/settings", raw=raw, headers={"Content-Type": "application/json"})
            self.assertEqual(reply.status, 400, raw[:20])
        reply = self.http.call("PATCH", "/api/settings", raw=b'{"a":"' + b"x" * (9 << 20) + b'"}')
        self.envelope(reply, 413, "too_large")

    def test_headers(self) -> None:
        reply = self.http.get("/api/about")
        self.assertEqual((reply.headers["x-content-type-options"], reply.headers["referrer-policy"],
                          reply.headers["cache-control"]), ("nosniff", "no-referrer", "no-store"))

    def test_static(self) -> None:
        index = self.http.get("/")
        if index.status == 404:
            self.skipTest("no index.html")
        policy = index.headers["content-security-policy"]
        self.assertIn("default-src 'self'", policy)
        self.assertIn("frame-ancestors 'self'", policy)
        self.assertNotIn("unsafe-inline", policy.split("style-src")[0])
        self.assertNotIn(b"{{VERSION}}", index.data)
        self.assertEqual(self.http.get("/index.html").data, index.data)
        main = self.http.get("/static/js/main.js")
        self.assertTrue(main.headers["content-type"].startswith(("text/javascript", "application/javascript")), main.headers)
        self.assertIn("no-cache", main.headers["cache-control"])
        self.assertEqual(self.http.get("/static/js/main.js", headers={"If-None-Match": main.headers["etag"]}).status, 304)
        for path in ("/static/../server.py", "/static/%2e%2e/server.py", "/static/..%5cVERSION", "/static/js", "/static/",
                     "/server.py", "/VERSION", "/config.json", "/static/C:/Windows/win.ini", "/static/js/main.js:x",
                     "/static//js/main.js/", "/static/js/main.js.map"):
            self.assertIn(self.http.get(path).status, (400, 404), path)

    def test_local_routes(self) -> None:
        proxies = ({"X-Forwarded-For": "1.2.3.4"}, {"X-Forwarded-Host": "a"}, {"Forwarded": "for=1.2.3.4"},
                   {"X-Real-IP": "1.2.3.4"}, {"Via": "1.1 proxy"})
        for method, path in LOCAL_ONLY:
            if not self.there(path):
                continue
            for headers in proxies:
                self.envelope(self.http.call(method, path, {}, headers=headers), 403, "local_only")
        self.assertEqual(self.http.get("/api/config").status, 200)
        self.assertFalse(self.http.get("/api/about", headers=proxies[0]).json["local"])
        self.assertTrue(self.http.get("/api/about").json["local"])


class PublicName(Base):
    """A tunnel gives every visitor a loopback peer, and the visitor chooses Host himself."""

    config = {"allowed_hosts": ["h3.example.org"]}

    def test_forged_host_is_not_local(self) -> None:
        for host in ("h3.example.org", None, "localhost"):
            for method, path in LOCAL_ONLY:
                if self.there(path):
                    self.envelope(self.http.call(method, path, {}, host=host), 403, "local_only")
        self.assertIn("local_actions", self.http.get("/api/config").json["error"]["message"])
        self.assertEqual(self.http.get("/api/about", host="h3.example.org").json["local"], False)
        self.assertEqual(self.http.get("/api/about", host="other.example.org").status, 421)


class PublicNameAllowed(Base):
    config = {"allowed_hosts": ["h3.example.org"], "local_actions": True}

    def test_switched_on_by_the_owner(self) -> None:
        self.assertEqual(self.http.get("/api/config").status, 200)
        self.envelope(self.http.get("/api/config", host="h3.example.org"), 403, "local_only")


class NobodyIsLocal(Base):
    config = {"local_actions": False}

    def test_off(self) -> None:
        self.envelope(self.http.get("/api/config"), 403, "local_only")


class RemoteComfy(Base):
    def test_a_remote_comfyui_is_refused(self) -> None:
        reply = self.http.patch("/api/config", {"set": {"comfy_url": "http://192.168.1.5:8188"}})
        self.envelope(reply, 400, "comfy_remote")


@needs_ffmpeg
class PrivateData(AppCase):
    """No LLM address or key for anybody, no absolute path for clients from outside."""

    needs = ("assets", "media", "comfy", "catalog", "jobs", "tasks", "packs", "prompts")
    use_llm = True
    OUTSIDE = {"X-Forwarded-For": "203.0.113.9"}
    PATH = re.compile(r'(?<![A-Za-z])[A-Za-z]:[\\/]{1,4}[^\\/"\s]|\\\\\\\\[A-Za-z0-9]')

    def test_answers(self) -> None:
        self.fake.script("ok", {"do": "error", "text": r"open C:\Users\someone\models\x.safetensors failed"})
        done = self.submit(self.t2v())["id"]
        self.wait_job(done, "done")
        failed = self.submit(self.t2v("2"))["id"]
        self.wait_job(failed, "error")
        errors, leak = module("errors"), r"C:\Users\someone\models\t.mp4"

        def broken(ctx) -> dict:
            raise errors.ApiError(502, "comfy_error", f"cannot open {leak}")

        task = self.app.tasks.run("cuts", f"cuts of {leak}", broken)["id"]
        wait(lambda: self.app.tasks.get(task)["state"] == "error", what="task")
        from .test_chain import pack_zip, shots
        pack = self.http.call("POST", "/api/packs?name=a.zip", raw=pack_zip(shots(1))).json["id"]
        self.llm.answers = lambda body: f"nothing but {leak}"
        prompt = self.http.post("/api/prompt/jobs", {"kind": "single", "draft": self.t2v("", ai={"wish": "x"}), "card": None,
                                                     "idem": ""}).json["id"]
        wait(lambda: self.http.get(f"/api/prompt/jobs/{prompt}").json["state"] in ("done", "error"), 25, "prompt job")
        self.assertIn("someone", self.http.get("/api/tasks").data.decode(), "the owner may see it")
        paths = [f"/api/tasks/{task}", f"/api/packs/{pack}", f"/api/prompt/jobs/{prompt}", "/api/about", "/api/status", "/api/settings", "/api/drafts", "/api/items", "/api/catalog", "/api/engine",
                 "/api/loras", "/api/jobs", f"/api/jobs/{done}", f"/api/jobs/{failed}", "/api/history", f"/api/history/{done}",
                 f"/api/history/{done}/workflow", "/api/media", "/api/tasks", "/api/trash", "/api/assets", "/api/skills",
                 "/api/llm/status", "/api/prompt/jobs", "/api/packs", "/api/events?since=0&boot=" + self.app.bus.boot,
                 "/api/films/choices"]
        host, tmp = self.llm.url.split("//")[1], self.tmp.name
        for path in paths:
            for headers in (self.OUTSIDE, {}):
                reply = self.http.get(path, headers=headers)
                if reply.code == "no_route":
                    continue
                self.assertEqual(reply.status, 200, (path, reply))
                text = reply.data.decode("utf-8")
                self.assertNotIn(host, text, path)
                self.assertNotIn(SECRET_KEY, text, path)
                if headers or "events" in path:
                    self.assertNotIn(tmp, text, path)
                    self.assertNotIn("someone", text, path)
                    found = self.PATH.search(text)
                    self.assertIsNone(found, (path, text[max(0, found.start() - 60):found.end() + 40] if found else ""))
        config = self.http.get("/api/config")
        self.assertNotIn(host, config.data.decode())
        self.assertNotIn(SECRET_KEY, config.data.decode())
        self.assertTrue(config.json["llm_url_set"] and config.json["llm_key_set"])
        engine = self.http.get("/api/engine", headers=self.OUTSIDE)
        self.assertFalse({"path", "cache_dir", "port", "extra_args"} & set(engine.json["settings"]), engine)
        reply = self.http.patch("/api/engine/settings", {"set": {"extra_args": "--x"}}, headers=self.OUTSIDE)
        self.assertEqual(reply.status, 403)
        log = (self.tmp / "data" / "log" / "server.log")
        if log.exists():
            self.assertNotIn(SECRET_KEY, log.read_text(encoding="utf-8", errors="replace"))

    def test_uploads_from_outside_may_not_name_server_paths(self) -> None:
        target = media.write(self.tmp / "x.png", media.png())
        for ref in ({"src": "output", "path": str(target or self.tmp / "x.png")}, {"src": "file", "path": "x.png"},
                    {"src": "output", "path": "../../x.png"}, "x.png", {"path": 5}, None):
            reply = self.http.post("/api/assets/from", {"file": ref, "name": "x.png"}, headers=self.OUTSIDE)
            self.assertIn(reply.status, (400, 404), ref)

    def test_events_are_public_for_everybody(self) -> None:
        self.app.bus.publish("notice", {"level": "info", "code": "x", "text": r"in C:\Users\someone\a.mp4 geschrieben"})
        reply = self.http.get(f"/api/events?since=0&boot={self.app.bus.boot}").json
        text = json.dumps(reply["events"], ensure_ascii=False)
        self.assertIn("a.mp4", text)
        self.assertNotIn("someone", text)
