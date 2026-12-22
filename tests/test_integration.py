"""Paths that cross several services, and answers no other suite asks for."""
from __future__ import annotations

import json
import os
import socket
import sys
from unittest import mock

from . import media
from .base import AppCase, module, needs_ffmpeg, wait
from .fake_llm import Answer
from .parallel import load_tests
from .test_chain import FilmCase, pack_zip, shots
from .test_prompt import PromptCase

VAE = ("minimax_h3_video_vae_fp16.safetensors", "minimax_h3_video_vae_int8_convrot.safetensors",
       "minimax_h3_audio_vae_fp32.safetensors")
ENGINE = '''import json, pathlib, sys, time
args = sys.argv[1:]
here = pathlib.Path(__file__).parent
models = pathlib.Path(args[args.index("--models") + 1])
(here / "seen.json").write_text(json.dumps({"args": args, "vae": sorted(p.name for p in (models / "vae").iterdir())}))
if (here / "hang").exists():
    time.sleep(60)
if (here / "fail").exists():
    sys.exit("no memory")
head = b'{"__metadata__":{}}'
pathlib.Path(args[args.index("-o") + 1]).write_bytes(len(head).to_bytes(8, "little") + head)
'''


class Create(AppCase):
    comfy = False
    run_app = False

    def test_a_failed_start_gives_the_data_folder_back(self) -> None:
        from h3tela import app as module_
        self.close()
        with mock.patch.object(module_, "APIS", ("h3tela.api_core", "h3tela.md")):      # md has no register()
            with self.assertRaises(AttributeError):
                module_.create_app({}, config_path=self.config_path, data_dir=self.tmp / "data")
        self.open()                                         # the lock is free again
        self.assertEqual(self.app.missing, [])


class Doors(AppCase):
    needs = ("comfy", "items")

    def test_too_many_connections(self) -> None:
        with mock.patch.object(module("httpd"), "MAX_CONNECTIONS", 3):
            held = [socket.create_connection(("127.0.0.1", self.http.port)) for _ in range(6)]
            try:
                held[-1].settimeout(5)
                answer = b""
                while part := held[-1].recv(4096):
                    answer += part
            finally:
                for sock in held:
                    sock.close()
        head, _, body = answer.partition(b"\r\n\r\n")
        self.assertIn(b" 503 ", head.split(b"\r\n")[0])
        self.assertEqual(json.loads(body)["error"]["code"], "connections")
        wait(lambda: self.http.call("GET", "/api/status", headers={"X-A": "1"}).status == 200, what="open again")

    def test_while_stopping(self) -> None:
        self.app.stopping = True
        try:
            reply = self.http.post("/api/comfy/test")
        finally:
            self.app.stopping = False
        self.assertEqual((reply.status, reply.code), (503, "stopping"), reply)

    def test_full_list(self) -> None:
        with mock.patch.object(module("items"), "MAX_ITEMS", 1):
            reply = self.http.post("/api/items", {"drafts": [self.t2v(), self.t2v()]})
        self.assertEqual((reply.status, reply.code), (429, "too_many"), reply)

    def test_free_memory_of_comfyui(self) -> None:
        reply = self.http.post("/api/comfy/free")
        self.assertEqual((reply.status, reply.json), (200, {"ok": True}))
        self.assertEqual(self.fake.frees, ["comfy"])

    def test_engine_download(self) -> None:
        self.fake.runtime = {**self.fake.runtime, "ready": False, "path": ""}
        self.assertEqual(self.http.post("/api/engine/download", {"build": "auto"}).status, 400, "not confirmed")
        self.assertEqual(self.http.post("/api/engine/download", {"build": "../x", "confirm": True}).code, "bad_field")
        reply = self.http.post("/api/engine/download", {"build": "auto", "confirm": True})
        self.assertEqual((reply.status, reply.json["job"]["state"]), (200, "running"), reply)
        shown = wait(lambda: self.http.get("/api/status").json["tela"]["job"], what="progress")
        self.assertAlmostEqual(shown["done"], 0.4)
        self.assertEqual(self.http.post("/api/engine/download", {"cancel": True}).status, 200)
        wait(lambda: not self.http.get("/api/status").json["tela"]["job"], what="canceled")


@needs_ffmpeg
class RefMod(AppCase):
    needs = ("comfy", "engine", "assets", "tasks")

    def setUp(self) -> None:
        super().setUp()
        self.models = self.fake.output.parent / "models"
        for name in VAE:
            media.write(self.models / "vae" / "minimax" / name, b"x")
        folder = self.tmp / "engine"
        media.write(folder / "engine.py", ENGINE.encode())
        if os.name == "nt":
            exe = folder / "tela.cmd"
            exe.write_text(f'@"{sys.executable}" "{folder / "engine.py"}" %*\n')
        else:
            exe = folder / "tela"
            exe.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{folder / "engine.py"}" "$@"\n')
            exe.chmod(0o755)
        self.folder = folder
        self.fake.runtime = {**self.fake.runtime, "path": str(exe)}
        self.app.engine.poll()

    def bake(self) -> dict:
        reply = self.http.post("/api/refmod", {"file": self.picture()["file"], "name": "hero", "label": "Hero", "size": "1.0mp"})
        self.assertEqual(reply.status, 202, reply)
        return reply.json["task"]

    def ended(self, task: dict) -> dict:
        return wait(lambda: (t := self.http.get(f"/api/tasks/{task['id']}").json)["state"] not in ("queued", "running") and t,
                    what="refmod")

    def test_made(self) -> None:
        task = self.ended(self.bake())
        self.assertEqual((task["state"], task["result"]), ("done", {"file": "refmods/hero.safetensors", "name": "hero"}), task)
        self.assertTrue((self.models / "refmods" / "hero.safetensors").is_file())
        seen = json.loads((self.folder / "seen.json").read_text())
        self.assertEqual((seen["args"][0], set(VAE) <= set(seen["vae"])), ("refmod", True))
        self.assertFalse(os.path.lexists(self.tmp / "data" / "refmod_models" / "vae"), "the link is gone")
        self.assertEqual(len(list((self.models / "vae" / "minimax").iterdir())), 3, "its target is not")
        again = self.http.post("/api/refmod", {"file": self.picture()["file"], "name": "hero", "label": "", "size": "1.0mp"})
        self.assertEqual((again.status, again.code), (409, "exists"), again)

    def test_failed_and_canceled(self) -> None:
        (self.folder / "fail").touch()
        task = self.ended(self.bake())
        self.assertEqual((task["state"], task["error"]["code"]), ("error", "engine_error"), task)
        (self.folder / "fail").unlink()
        (self.folder / "hang").touch()
        (self.folder / "seen.json").unlink()
        task = self.bake()
        wait((self.folder / "seen.json").exists, what="engine runs")
        self.assertEqual(self.http.post(f"/api/tasks/{task['id']}/cancel").status, 200)
        self.assertEqual(self.ended(task)["state"], "canceled")
        self.assertFalse((self.models / "refmods" / "hero.safetensors").exists())
        self.assertEqual(len(list((self.models / "vae" / "minimax").iterdir())), 3)
        self.assertFalse(os.path.lexists(self.tmp / "data" / "refmod_models" / "vae"))


@needs_ffmpeg
class Answers(FilmCase):
    needs = FilmCase.needs + ("packs", "assets", "trash")

    def test_info(self) -> None:
        path = self.video()["file"]["path"]
        info = self.http.get(f"/api/info/asset/{path}").json
        self.assertEqual((info["kind"], info["frames"], info["w"], info["h"]), ("video", 73, 96, 54))

    def test_prepare_a_pack(self) -> None:
        pack = self.http.call("POST", "/api/packs?name=a.zip", raw=pack_zip(shots(2))).json
        reply = self.http.post(f"/api/packs/{pack['id']}/prepare", {"lang": "zh", "transitions": {}})
        self.assertEqual(reply.status, 200, reply)
        self.assertEqual(reply.json["prepared"]["total"], 2)
        bad = self.http.post(f"/api/packs/{pack['id']}/prepare", {"lang": "fr", "transitions": {}})
        self.assertEqual((bad.status, bad.code), (400, "bad_field"))

    def test_shots_are_read_only_once(self) -> None:
        page = pack_zip([], static=False)
        pack = self.http.call("POST", "/api/packs?name=a.zip", raw=page).json
        body = {"shots": shots(2), "aspect_ratio": "16:9"}
        self.assertEqual(self.http.post(f"/api/packs/{pack['id']}/shots", body).status, 200)
        again = self.http.post(f"/api/packs/{pack['id']}/shots", body)
        self.assertEqual((again.status, again.code), (409, "wrong_state"), again)

    def test_exported_workflow_is_not_the_job(self) -> None:
        """A prompt with the id of a finished job counts as its late successor and would be canceled."""
        job_id = self.submit(self.t2v())["id"]
        self.wait_job(job_id, "done")
        found = self.http.get(f"/api/history/{job_id}/workflow").json["id"]
        self.assertNotEqual(found, job_id)
        self.assertRegex(found, r"^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$")

    def test_asset_goes_with_its_history(self) -> None:
        card = self.picture()
        draft = self.draft("multi", cards={"image:1": card}, form={"ratio": "16:9", "prompt": "<Picture 1> 走路", "seconds": 1})
        job_id = self.submit(draft)["id"]
        self.wait_job(job_id, "done")
        asset_id = card["file"]["path"].split(".")[0]
        reply = self.http.post("/api/assets/delete", {"ids": [asset_id], "with_history": True})
        self.assertEqual((reply.status, len(reply.json["trash"])), (200, 2), reply)
        self.assertEqual(self.http.get(f"/api/jobs/{job_id}").status, 404)
        back = self.http.post("/api/trash/restore", {"ids": reply.json["trash"]}).json
        self.assertEqual(back["failed"], [])
        self.assertEqual(self.job(job_id)["draft"]["cards"]["image:1"].get("gone", False), False)
        self.assertEqual(self.http.get(f"/api/files/asset/{card['file']['path']}").status, 200)

    def test_chain_cancel_restart_resume(self) -> None:
        self.fake.script({"do": "hang", "block": 2})
        job_id = self.submit(self.film("0-1", "1-2", "2-3"))["id"]
        wait(lambda: self.ran(job_id) == [1, 2], what="block 2 runs")
        self.http.post(f"/api/jobs/{job_id}/cancel")
        job = self.wait_job(job_id, "canceled")
        self.assertEqual((self.blocks(job), job["next"]), ([1], 2))
        self.close()
        self.open()
        self.resume(job_id)
        job = self.film_done(self.wait_job(job_id, "done")["id"])
        self.assertEqual((self.blocks(job), job["film"]["state"]), ([1, 2, 3], "done"))
        self.assertEqual(self.ran(job_id), [1, 2, 2, 3])
        self.assertEqual(media.probe(self.fake.output / job["film"]["file"]["path"])["frames"], 72)


@needs_ffmpeg
class SourceTag(FilmCase):
    """<Audio 1> without an audio card is the sound track of video 1 (what the plugin's own auto-fill writes)."""

    needs = FilmCase.needs + ("assets",)

    def tagged(self, audio: str, **cards) -> list[str]:
        draft = self.draft("replace", cards={"image:1": self.picture(), "video:1": self.video(), **cards},
                           form={"prompt": "<Picture 1> <Video 1> <Audio 1>", "audio": audio})
        return [i["details"]["tag"] for i in self.app_check(draft)["issues"] if i["code"] == "tag_not_sent"]

    def test_only_with_the_source_sound(self) -> None:
        self.assertEqual(self.tagged("forced"), [])
        self.assertEqual(self.tagged("generate"), ["<Audio 1>"])
        sound = self.card(media.wav(), "a.wav")
        self.assertEqual(self.tagged("forced", **{"audio:2": sound}), ["<Audio 1>"], "another recording is sent")


@needs_ffmpeg
class PromptEdges(PromptCase):
    def test_bad_kind(self) -> None:
        for kind in (None, 5, [], {}, "nope"):
            for path in ("plan", "jobs"):
                reply = self.http.post(f"/api/prompt/{path}", {"kind": kind, "draft": self.t2v("")})
                self.assertEqual(reply.status, 400, (path, kind, reply))

    def test_slow_model(self) -> None:
        self.close()
        self.open(llm_total_s=0.4)
        self.llm.answers = lambda body: Answer("x", first_s=1.0)
        job = self.wait_prompt(self.create(self.t2v("", ai={"wish": "x"}))["id"])
        self.assertEqual((job["state"], job["error"]["code"]), ("error", "llm_timeout"), job["error"])

    def test_too_many_waiting(self) -> None:
        self.llm.gate.clear()
        with mock.patch.object(module("prompts.engine"), "MAX_WAITING", 1):
            self.create(self.t2v("", ai={"wish": "0"}))
            wait(lambda: self.llm.active, what="the first one works")
            self.create(self.t2v("", ai={"wish": "1"}))
            reply = self.http.post("/api/prompt/jobs", {"kind": "single", "draft": self.t2v("", ai={"wish": "2"}), "card": None,
                                                        "idem": ""})
        self.assertEqual((reply.status, reply.code), (429, "too_many"), reply)
        self.llm.gate.set()

    def test_no_skills(self) -> None:
        folder = self.tmp / "skills"
        folder.mkdir()
        self.assertEqual(self.http.patch("/api/config", {"set": {"skills_dir": str(folder)}}).status, 200)
        folder.rmdir()
        self.http.post("/api/skills/reload")
        reply = self.http.post("/api/prompt/jobs", {"kind": "single", "draft": self.t2v("", ai={"wish": "x"}), "card": None,
                                                    "idem": ""})
        self.assertEqual((reply.status, reply.code), (422, "skills_missing"), reply)
        self.assertEqual(self.llm.requests, [])


class Texts(AppCase):
    comfy = False
    run_app = False

    def test_sound_without_text_is_an_error(self) -> None:
        from .test_prompt import spec
        text = "integrated_multimodal_description:\n[Shot 1] 海边。\n\nnon_diegetic_music:\nN/A"
        found = module("prompts.validate").check(text, spec(profile="frames", tags=[], must_tags=[], audio="generate"))
        self.assertIn("S1", [e["code"] for e in found["errors"]], found["errors"])

    def test_explain(self) -> None:
        explain = module("explain").explain
        for text, code in (("模型目录的 vae 里没找到 x", "model_missing"), ("tela 生成失败：x", "engine_failed"),
                           ("fetch package metadata failed", "unknown"), ("mail user@range.example", "unknown")):
            self.assertEqual(explain(text)["code"], code, text)
