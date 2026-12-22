"""Status, catalog, engine, LoRA list, workflow import (B2)."""
from __future__ import annotations

import json

from .base import AppCase, needs_ffmpeg, wait
from .parallel import load_tests

STATUS = {"comfy": {"online", "version", "since", "foreign"}, "plugin": {"ok", "version"},
          "tela": {"state", "version", "source", "update", "error", "job"}, "llm": {"configured"},
          "catalog": {"ts", "offline"}, "roots": {"media", "input", "ffmpeg"}, "active": {"jobs", "prompts"}}


class EngineApi(AppCase):
    needs = ("comfy", "catalog", "engine")

    def test_status(self) -> None:
        reply = self.http.get("/api/status").json
        for part, keys in STATUS.items():
            self.assertTrue(keys <= set(reply[part]), (part, reply[part]))
        self.assertIn("gpu", reply)
        self.assertTrue(reply["comfy"]["online"] and reply["plugin"]["ok"])
        self.assertIn(reply["tela"]["state"], ("stopped", "loading", "idle", "busy", "parked"))

    def test_offline_and_back(self) -> None:
        self.fake.offline()
        wait(lambda: not self.http.get("/api/status").json["comfy"]["online"], what="offline")
        reply = self.http.post("/api/comfy/test")
        self.assertTrue(reply.json.get("ok") is False or reply.code in ("comfy_offline", "comfy_timeout"), reply)
        self.assertIn(self.http.post("/api/engine/free").status, (200, 502, 503, 504))
        self.fake.online()
        wait(lambda: self.http.get("/api/status").json["comfy"]["online"], what="online")
        self.assertTrue(self.http.post("/api/comfy/test").json["ok"])

    def test_catalog(self) -> None:
        reply = self.http.get("/api/catalog").json
        self.assertEqual(set(reply), {"offline", "ts", "catalog", "models", "defaults", "ranges", "multistep"})
        names = {m["name"]: m for m in reply["models"]["checkpoints"]}
        self.assertEqual(set(names), set(self.fake.checkpoints))
        self.assertEqual((names[self.fake.checkpoints[0]]["group"], names["Other\\something_else.safetensors"]["group"]),
                         ("h3", "other"))
        self.assertEqual(len(reply["defaults"]), 8)
        self.assertEqual(set(reply["multistep"]), {"res_multistep", "dpmpp_2m", "dpmpp_2m_sde", "er_sde", "dpmpp_3m_sde"})
        self.fake.checkpoints.append("MiniMax H3\\neu.safetensors")
        reply = self.http.get("/api/catalog?fresh=1").json
        self.assertIn("MiniMax H3\\neu.safetensors", [m["name"] for m in reply["models"]["checkpoints"]])

    def test_catalog_survives_a_restart_offline(self) -> None:
        self.fake.offline()
        self.close()
        self.comfy = False                          # do not wait for ComfyUI
        self.open()
        reply = self.http.get("/api/catalog").json
        self.assertTrue(reply["offline"] and reply["catalog"] and reply["models"]["checkpoints"])

    def test_loras(self) -> None:
        reply = self.http.get("/api/loras?fresh=1").json
        self.assertEqual({r["name"] for r in reply["loras"]}, set(self.fake.loras))
        self.assertTrue(all(set(r) == {"name", "size", "words", "base", "ascii"} for r in reply["loras"]))

    def test_engine(self) -> None:
        reply = self.http.get("/api/engine").json
        self.assertTrue({"status", "settings", "gpus", "auto_vram", "ranges", "job"} <= set(reply), set(reply))
        before = dict(self.fake.settings)
        key = next(k for k in ("vram_gb", "vram_budget", "park", "idle_min", "gpu") if k in before) \
            if set(before) & {"vram_gb", "vram_budget", "park", "idle_min", "gpu"} else next(iter(before))
        reply = self.http.patch("/api/engine/settings", {"set": {key: before[key]}})
        self.assertEqual(reply.status, 200, reply)
        self.assertEqual(set(self.fake.settings), set(before), "the other settings of the plugin are not lost")
        self.assertEqual(self.fake.settings, before)
        self.assertEqual(self.http.patch("/api/engine/settings", {"set": {"nope": 1}}).status, 400)
        self.assertEqual(self.http.post("/api/engine/recheck").status, 200)
        self.assertEqual(self.http.post("/api/engine/free").json["ok"], True)
        self.assertEqual(self.http.post("/api/engine/stop", {}).status, 400)
        self.assertEqual(self.http.post("/api/engine/stop", {"confirm": True}).status, 200)
        reply = self.http.post("/api/engine/download", {"build": "auto", "confirm": True})
        self.assertEqual(reply.status, 409, "an engine is ready")

    def test_a_setting_with_odd_digits_is_refused(self) -> None:
        for key, value in (("gpu_limit", "²"), ("gpu_limit", "٣٠"), ("gpu", "٣"), ("vram_budget", "٣gb")):
            self.assertEqual(self.http.patch("/api/engine/settings", {"set": {key: value}}).code, "bad_field", (key, value))
        self.assertEqual(self.http.patch("/api/engine/settings", {"set": {"gpu_limit": "90%"}}).status, 200)

    def read(self, form: dict, stack: dict | None = None) -> dict:
        models = {"checkpoint": self.fake.checkpoints[0], **({"lora_stack": ["6", 0]} if stack else {})}
        graph = {"5": {"class_type": "FeiHouEasyH3TelaModels", "inputs": models},
                 "6": {"class_type": "FeiHouEasyH3LoraStack", "inputs": stack or {}},
                 "2": {"class_type": "FeiHouEasyH3TelaStudio",
                       "inputs": {"studio": json.dumps(form), "seed": 1, "h3_bundle": ["5", 0]}}}
        reply = self.http.post("/api/workflow/import", {"workflow": graph})
        self.assertEqual(reply.status, 200, reply)
        return reply.json

    def test_import_reads_missing_keys_like_the_plugin(self) -> None:
        text = "===== FEIHOU_SHOT 01 =====\n@range 0-3\n走路\n"
        draft = self.read({"face": {"mode": "off"}, "md": {"text": text}})
        form = draft["draft"]["form"]
        self.assertEqual((draft["ws"], form["mode"], form["audio"], form["auto_fill"], form["md"]["render"]),
                         ("md", "replace", "forced", True, "whole"))
        self.assertEqual(self.read({"mode": "t2v"})["draft"]["form"]["ratio"], "auto")
        self.assertEqual(self.read({"mode": "multi"})["draft"]["form"]["face"]["mode"], "white")
        for mode in ("weird", "md", "story", None):
            self.assertEqual(self.read({"mode": mode})["ws"], "replace", mode)

    def test_import_keeps_the_lora_row_that_is_on(self) -> None:
        name = self.fake.loras[0]
        row = {"lora": name, "strength": 0.7, "on": True}
        found = self.read({"mode": "multi"}, {"lora_1": {**row, "strength": 1, "on": False}, "lora_2": row})
        self.assertEqual([(r["on"], r["strength"]) for r in found["draft"]["loras"]], [(True, 0.7)])
        found = self.read({"mode": "multi"}, {"lora_1": row, "lora_2": {**row, "strength": 0.2}})
        self.assertEqual([(r["on"], r["strength"]) for r in found["draft"]["loras"]], [(True, 0.7)])
        self.assertTrue(any(name in w for w in found["warnings"]))

    def test_import_rubbish(self) -> None:
        for bad in ({}, {"workflow": None}, {"workflow": {"nodes": 5}}, {"workflow": {"1": {"class_type": "KSampler"}}},
                    {"workflow": {"nodes": [{"type": "KSampler", "id": 1}], "links": []}}):
            reply = self.http.post("/api/workflow/import", bad)
            self.assertIn(reply.status, (400, 422), (bad, reply))
            self.assertTrue(reply.code)


@needs_ffmpeg
class BusyEngine(AppCase):
    needs = ("comfy", "catalog", "engine", "jobs", "assets")

    def test_free_while_rendering(self) -> None:
        self.fake.script("hang")
        job_id = self.submit(self.t2v())["id"]
        self.wait_job(job_id, "running")
        wait(lambda: self.app.comfy.status["active"]["jobs"] == 1, what="status shows the job")
        reply = self.http.post("/api/engine/free")
        self.assertEqual((reply.status, reply.code), (409, "busy"), reply)
        self.fake.release()
        self.wait_job(job_id, "done")
