"""about, config, settings, drafts, events (B1)."""
from __future__ import annotations

import importlib
import json
from unittest import mock

from .base import REPO, AppCase, deep, module
from .parallel import load_tests

WORKSPACES = {"multi", "replace", "fl", "t2v", "md", "pack", "story", "rfilm"}


class Core(AppCase):
    comfy = False
    needs = ("settings", "drafts")

    def rev(self, ws: str) -> int:
        return self.http.get("/api/drafts").json["drafts"][ws]["rev"]

    def test_about(self) -> None:
        reply = self.http.get("/api/about").json
        self.assertEqual(set(reply), {"name", "version", "author", "repo_url", "license", "plugin_version", "tela_version",
                                      "skills", "local"})
        self.assertEqual(reply["name"], "H3 Storyboard Tela")
        self.assertEqual(reply["version"], (REPO / "VERSION").read_text(encoding="utf-8").strip())
        self.assertEqual(reply["license"], "MIT")

    def test_config(self) -> None:
        reply = self.http.get("/api/config").json
        self.assertEqual(set(reply), {"values", "llm_url_set", "llm_key_set", "sources", "found"})
        self.assertFalse({"llm_url", "llm_api_key"} & set(reply["values"]))
        self.assertEqual(reply["sources"]["min_free_gb"], "file")
        reply = self.http.patch("/api/config", {"set": {"max_frames": 200, "port": 9996}})
        self.assertEqual((reply.status, reply.json["restart"], reply.json["values"]["max_frames"]), (200, ["port"], 200))
        self.assertEqual(self.http.patch("/api/config", {"set": {"max_frames": None}}).json["values"]["max_frames"], 243)
        for bad in ({"nope": 1}, {"port": "abc"}, {"max_frames": -5}, {"allowed_hosts": "x"}):
            reply = self.http.patch("/api/config", {"set": bad})
            self.assertEqual((reply.status, reply.code), (400, "bad_field"), (bad, reply))
        reply = self.http.patch("/api/config", {"set": {"llm_url": "http://127.0.0.1:9", "llm_api_key": "abcdefgh"}})
        self.assertTrue(reply.json["llm_url_set"] and reply.json["llm_key_set"])
        self.assertNotIn(b"abcdefgh", reply.data)
        self.close()
        self.open()
        self.assertTrue(self.http.get("/api/config").json["llm_key_set"], "kept in the file")

    def test_settings_conflict_per_key(self) -> None:
        template = [{"id": "a", "name": "n", "text": "文字", "modes": ["multi"]}]
        rev = self.http.get("/api/settings").json["rev"]
        one = self.http.patch("/api/settings", {"base_rev": rev, "set": {"templates": template, "nope": 1}, "delete": []})
        self.assertEqual((one.status, one.json["rejected"], one.json["values"]["templates"]), (200, ["nope"], template))
        other = self.http.patch("/api/settings", {"base_rev": rev, "set": {"prefs": {"preview": False, "translate": True}},
                                                  "delete": []})
        self.assertEqual(other.status, 200, "another key: no conflict")
        reply = self.http.patch("/api/settings", {"base_rev": rev, "set": {"templates": []}, "delete": []})
        self.assertEqual((reply.status, reply.code), (409, "conflict"))
        self.assertEqual(reply.json["error"]["details"]["current"]["values"]["templates"], template)
        must = {"loras": [{"lora": "x", "strength": 99}] * 7, "words": "w"}
        rev = self.http.get("/api/settings").json["rev"]
        reply = self.http.patch("/api/settings", {"base_rev": rev, "set": {"lora_must": must}, "delete": []})
        if reply.status == 200 and "lora_must" not in reply.json["rejected"]:
            stored = reply.json["values"]["lora_must"]["loras"]
            self.assertTrue(len(stored) <= 5 and all(x["strength"] == 10 for x in stored))
        self.assertEqual(self.http.post("/api/settings/reset", {"confirm": "x"}).status, 400)
        self.assertEqual(self.http.post("/api/settings/reset", {"confirm": "RESET"}).status, 200)
        self.assertFalse(self.http.get("/api/settings").json["values"].get("templates"))

    def test_drafts(self) -> None:
        drafts = self.http.get("/api/drafts").json["drafts"]
        self.assertEqual(set(drafts), WORKSPACES)
        for ws, entry in drafts.items():
            self.assertEqual(set(entry), {"rev", "ts", "draft"}, ws)
            self.assertEqual(entry["draft"]["ws"], ws)
            self.assertEqual(entry["draft"]["form"]["face"]["mode"], "off")
        draft = drafts["t2v"]["draft"]
        draft["form"]["prompt"], draft["junk"] = "貓", 1
        rev = drafts["t2v"]["rev"]
        saved = self.http.put("/api/drafts/t2v", {"base_rev": rev, "draft": draft, "client": "a"})
        self.assertEqual(saved.status, 200, saved)
        self.assertNotIn("junk", saved.json["draft"])
        self.assertGreater(saved.json["rev"], rev)
        reply = self.http.put("/api/drafts/t2v", {"base_rev": rev, "draft": draft, "client": "b"})
        self.assertEqual((reply.status, reply.code), (409, "conflict"))
        self.assertEqual(reply.json["error"]["details"]["current"]["draft"]["form"]["prompt"], "貓")
        self.assertEqual(self.http.put("/api/drafts/t2v", {"base_rev": None, "draft": draft, "client": "b"}).status, 200)
        self.assertEqual(self.http.put("/api/drafts/zzz", {"base_rev": None, "draft": draft, "client": "b"}).status, 404)
        bad = {**draft, "form": "x"}
        self.assertEqual(self.http.put("/api/drafts/t2v", {"base_rev": None, "draft": bad, "client": "b"}).status, 400)
        self.crash()
        self.open()
        self.assertEqual(self.http.get("/api/drafts").json["drafts"]["t2v"]["draft"]["form"]["prompt"], "貓")
        reset = self.http.post("/api/drafts/t2v/reset", {"base_rev": self.rev("t2v")})
        self.assertEqual((reset.status, reset.json["draft"]["form"]["prompt"]), (200, ""))

    def test_a_hostile_body_is_refused_and_not_kept(self) -> None:
        """A parameter set nested too deeply was saved, and every later answer with the settings failed."""
        sets = '{"set":{"param_sets":[{"name":"n","ws":"t2v","form":{"a":%s},"models":{},"loras":[],"recipe":""}]}}'
        huge = '{"set":{"lora_must":{"loras":[{"lora":"x","strength":%s}],"words":""}}}'
        for body in (sets % ("[" * 900 + "]" * 900), huge % ("1" + "0" * 400)):
            reply = self.http.call("PATCH", "/api/settings", raw=body.encode())
            self.assertEqual((reply.status, reply.code), (400, "bad_json"), reply)
        reply = self.http.call("PATCH", "/api/settings", raw=(sets % ("[" * 50 + "]" * 50)).encode())
        self.assertEqual(reply.status, 200, reply)
        for path in ("/api/settings", "/api/drafts"):
            self.assertEqual(self.http.get(path).status, 200, path)

    def test_param_default(self) -> None:
        sets = [{"id": "p1", "name": "n", "ws": "t2v", "form": {"seconds": 7}, "models": {}, "loras": [], "recipe": ""}]
        rev = self.http.get("/api/settings").json["rev"]
        self.http.patch("/api/settings", {"base_rev": rev, "set": {"param_sets": sets, "param_default": {"t2v": "p1"}},
                                          "delete": []})
        reset = self.http.post("/api/drafts/t2v/reset", {"base_rev": self.rev("t2v")})
        self.assertEqual(reset.json["draft"]["form"]["seconds"], 7)

    def test_events(self) -> None:
        first = self.http.get("/api/events").json
        self.assertEqual(set(first), {"boot", "version", "seq", "reset", "poll_ms", "events"})
        self.assertEqual((first["reset"], first["events"]), (True, []))
        rev = self.rev("fl")
        draft = self.http.get("/api/drafts").json["drafts"]["fl"]["draft"]
        for n in range(3):
            rev = self.http.put("/api/drafts/fl", {"base_rev": rev, "draft": draft, "client": "me"}).json["rev"]
        reply = self.http.get(f"/api/events?since={first['seq']}&boot={first['boot']}").json
        mine = [e for e in reply["events"] if e["type"] == "draft"]
        self.assertEqual([e["data"] for e in mine], [{"ws": "fl", "rev": rev, "client": "me"}], "only the newest per key")
        self.assertFalse(reply["reset"])
        for since, boot in (("0", "other"), ("99999999", first["boot"]), ("abc", first["boot"])):
            reply = self.http.get(f"/api/events?since={since}&boot={boot}")
            self.assertTrue(reply.status == 400 or reply.json["reset"], (since, boot, reply))

    def test_apply_patch(self) -> None:
        drafts, forms = module("drafts"), module("forms")
        draft = forms.default_draft("replace")
        deep(draft, {"loras": [{"on": True, "lora": "a", "strength": 1}], "title": "alt",
                     "form": {"looks": {"1": {"who": "女人"}, "2": {"who": "男人"}}}})
        patch = {"ws": "replace", "form": {"prompt": "neu", "window": {"on": True}}, "cards": {}, "cards_replace": False,
                 "film": {}, "models": {}, "loras": None, "recipe": None, "must": None, "triggers": None, "title": None,
                 "ai": {}, "stamp": None, "looks": {"2": {"who": "孩子"}}, "warnings": []}
        new, changes = drafts.apply_patch(draft, patch)
        self.assertEqual((new["form"]["prompt"], new["form"]["window"]["on"], new["form"]["window"]["frames"]), ("neu", True, 141))
        self.assertEqual((new["loras"], new["title"]), (draft["loras"], "alt"), "null keeps")
        self.assertEqual((new["form"]["looks"]["1"]["who"], new["form"]["looks"]["2"]["who"]), ("女人", "孩子"))
        self.assertEqual(draft["form"]["prompt"], "", "pure")
        self.assertTrue(all(set(c) == {"field", "label", "from", "to"} for c in changes))
        self.assertIn("form.prompt", [c["field"] for c in changes])


class SecondInstance(AppCase):
    comfy = False

    def test_second_start_opens_the_page_on_the_port_of_the_config(self) -> None:
        server = importlib.import_module("server")          # our own start script beside the package
        values = json.loads(self.config_path.read_text(encoding="utf-8"))
        self.config_path.write_text(json.dumps({**values, "port": 45671}), encoding="utf-8")
        args = ["--open", "--config", str(self.config_path), "--data", str(self.tmp / "data")]
        with mock.patch.object(server, "already_running", return_value=True) as asked, \
                mock.patch.object(server.webbrowser, "open") as opened, self.assertRaises(SystemExit):
            server.main(args)
        asked.assert_called_once_with(45671)
        opened.assert_called_once_with("http://127.0.0.1:45671/")

    def test_locked_data_folder(self) -> None:
        import subprocess
        import sys
        from .media import NO_WINDOW
        if not (REPO / "server.py").exists():
            self.skipTest("no server.py")
        done = subprocess.run([sys.executable, str(REPO / "server.py"), "--port", "0", "--config", str(self.config_path),
                               "--data", str(self.tmp / "data")], capture_output=True, timeout=20, **NO_WINDOW,
                              cwd=self.tmp)
        self.assertEqual(done.returncode, 1, done)
        done = subprocess.run([sys.executable, str(REPO / "server.py"), "--version"], capture_output=True, timeout=20,
                              **NO_WINDOW, cwd=self.tmp)
        self.assertEqual(done.returncode, 0)
        self.assertIn((REPO / "VERSION").read_text(encoding="utf-8").strip().encode(), done.stdout)
