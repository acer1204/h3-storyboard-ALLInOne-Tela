"""md routes and the two film pipelines (B6)."""
from __future__ import annotations

import json
import re

from . import fake_llm
from .base import SharedCase, md_text, needs_ffmpeg, wait
from .test_prompt import PromptCase
from .parallel import load_tests

STORY = "清晨，小林走進房間，打開窗戶。\n她坐到桌邊，倒了一杯茶，看著窗外的雨。"


def script(body: dict) -> dict:
    """Call A: one scene that uses every paragraph."""
    return {"creative_approach": "安静写实", "analysis": "两段", "cast": [{"id": "C1", "name": "小林", "card": 1, "voice": "女声"}],
            "places": [{"id": "P1", "name": "房间", "card": 0}], "missing_cards": [],
            "scenes": [{"id": "SC1", "episode": 1, "source": [1, 2], "place": "P1", "summary": "小林开窗后喝茶", "has_action": False,
                        "action_style": "", "beats": [{"who": "C1", "do": "打开窗户", "line": "", "locked": False},
                                                      {"who": "C1", "do": "倒茶看雨", "line": "", "locked": False}]}]}


def shot(n: int, seconds: float, join: str) -> dict:
    return {"id": f"S{n}", "scene": "SC1", "title": f"镜头{n}", "seconds": seconds, "cards": [1], "join": join,
            "join_reason": "同一地点", "start_state": "站在窗边", "end_state": "坐在桌边", "soundscape": "雨声", "music": "",
            "sub": [{"at": 0, "focus": "小林", "camera": "固定机位", "action": "慢慢走到桌边",
                     "line": {"who": "", "text": "", "tone": "", "offscreen": False}}]}


def story_answers(body: dict):
    schema = fake_llm.schema_of(body)
    keys = set((schema or {}).get("properties", {}))
    if "scenes" in keys:
        return script(body)
    if "shots" in keys:
        return {"shots": [shot(1, 6.0, "硬切"), shot(2, 6.0, "接续")]}
    return None


@needs_ffmpeg
class MdRoutes(SharedCase):
    needs = ("assets", "media", "comfy", "catalog", "drafts")

    def plan(self, text: str, draft: dict | None = None) -> dict:
        reply = self.http.post("/api/md/plan", {"text": text, "draft": draft})
        self.assertEqual(reply.status, 200, reply)
        self.assertTrue({"doc", "md_key", "issues", "seconds", "blocks", "whole", "plugin"} <= set(reply.json))
        return reply.json

    def test_plan(self) -> None:
        text = md_text("0-5", {"range": "5-10", "keys": ["@pictures 1", "@continue"]}, "10-23")
        plan = self.plan(text)
        self.assertEqual([(b["n"], b["frames"], b["windows"]) for b in plan["blocks"]][:2], [(1, 124, 1), (2, 124, 1)])
        self.assertEqual((plan["seconds"], len(plan["md_key"]), plan["plugin"]["checked"]), (23.0, 16, True))
        self.assertTrue(plan["whole"]["windows"] >= 3 and len(plan["whole"]["owner"]) == plan["whole"]["windows"])
        bad = self.plan(md_text("5-2"))
        self.assertTrue(bad["doc"]["errors"])
        self.assertIsInstance(bad["doc"]["errors"][0]["line"], int)
        self.assertEqual(self.plan("")["md_key"], "")

    def test_write_round_trip(self) -> None:
        plan = self.plan(md_text("0-5", {"range": "5-10", "keys": ["@pictures none", "@sound source"]}))
        reply = self.http.post("/api/md/write", {"doc": plan["doc"]})
        self.assertEqual(reply.status, 200, reply)
        again = self.plan(reply.json["text"])["doc"]
        strip = [{k: v for k, v in b.items() if k != "line"} for b in again["blocks"]]
        self.assertEqual(strip, [{k: v for k, v in b.items() if k != "line"} for b in plan["doc"]["blocks"]])
        for doc in ({}, {"blocks": 5}, {"blocks": [{"n": "x"}]}, None):
            self.assertIn(self.http.post("/api/md/write", {"doc": doc}).status, (200, 400, 422), doc)

    def test_from_cuts(self) -> None:
        draft = self.draft("replace", cards={"image:1": self.picture(), "video:1": self.video(240)}, form={"prompt": "换人"})
        reply = self.http.post("/api/md/from_cuts", {"draft": draft, "cuts": [3.0, 3.2, 7.0]})
        self.assertEqual(reply.status, 200, reply)
        new = reply.json["draft"]
        self.assertEqual((new["ws"], new["form"]["mode"], new["film"]["join"], new["form"]["md"]["render"]),
                         ("md", "replace", "own", "blocks"))
        doc = self.plan(new["form"]["md"]["text"], new)["doc"]
        self.assertEqual(doc["errors"], [])
        spans = [(b["start"], b["end"]) for b in doc["blocks"]]
        self.assertEqual(len(spans), 3, "a piece of 0.2 s is merged")
        self.assertEqual((spans[0][0], spans[-1][1]), (0.0, 10.0))
        self.assertTrue(all(a[1] == b[0] for a, b in zip(spans, spans[1:])), "no gap")
        self.assertTrue(all(b["prompt"].strip() == "换人" for b in doc["blocks"]))
        self.assertEqual([i for i in self.app_check(new)["issues"] if i["level"] == "block"], [])
        self.assertEqual(self.http.get("/api/drafts").json["drafts"]["md"]["draft"]["form"]["md"]["text"], "", "not saved")

    def test_choices(self) -> None:
        choices = self.http.get("/api/films/choices").json
        self.assertEqual(set(choices), {"visual", "narrative", "genre", "release", "style"})


@needs_ffmpeg
class StoryFilm(PromptCase):
    def story(self, **film_in) -> dict:
        choices = self.http.get("/api/films/choices").json
        draft = self.draft("story", cards={"image:1": self.picture(role="person", desc="小林")})
        draft["film_in"].update({"text": STORY, "title": "雨天", "seconds": 12, "shots": 2, "dialogue": "none",
                                 **{k: choices[k][0]["id"] for k in ("visual", "narrative", "genre")}, **film_in})
        return draft

    def answer(self, job: dict, data: dict, status: int = 200) -> None:
        reply = self.http.post(f"/api/prompt/jobs/{job['id']}/answer", {"step": job["ask"]["step"], "base_rev": job["rev"],
                                                                        "data": data})
        self.assertEqual(reply.status, status, reply)

    def test_from_text_to_film(self) -> None:
        self.llm.answers = story_answers
        draft = self.story()
        draft["form"]["ref_size"], draft["seed"] = "max", {"mode": "fixed", "value": 12345}
        job_id = self.create(draft, "story_film")["id"]
        job = self.wait_prompt(job_id, "needs_input", "error")
        self.assertEqual((job["state"], (job["ask"] or {}).get("step")), ("needs_input", "script"), job["error"])
        self.answer(job, {"script": {"scenes": "x"}, "cards": None}, 400)
        self.crash()
        self.open()                                         # a waiting question survives
        job = self.pjob(job_id)
        self.answer(job, {"script": job["ask"]["data"]["script"], "cards": None})
        job = wait(lambda: (j := self.pjob(job_id))["state"] in ("needs_input", "error") and (j["ask"] or {}).get("step") != "script"
                   and j, 25, "shots")
        self.assertEqual((job["ask"] or {}).get("step"), "shots", job["error"])
        self.assertEqual(len(job["ask"]["data"]["shots"]), 2)
        self.answer(job, {"shots": job["ask"]["data"]["shots"]})
        job = self.wait_prompt(job_id, "done", "error")
        self.assertEqual(job["state"], "done", job["error"])
        self.assertEqual([u["state"] in ("ok", "warn") for u in job["units"]], [True, True], job["units"])
        plan = job["result"]["plan"]
        self.assertEqual((plan["doc"]["errors"], len(plan["doc"]["blocks"])), ([], 2))
        self.assertEqual(plan["doc"]["blocks"][1]["continue"], True, "接续")
        self.assertTrue(all(b["pictures"] == [1] and b["video"] is False for b in plan["doc"]["blocks"]))
        self.assertAlmostEqual(plan["seconds"], 12, delta=0.7)

        patch = self.http.get(f"/api/prompt/jobs/{job_id}/apply").json
        self.assertEqual((patch["ws"], patch["cards_replace"], patch["form"]["md"]["render"]), ("md", True, "blocks"))
        self.assertTrue({"mode", "preset", "ratio", "side", "audio", "output"} <= set(patch["form"]))
        rev = self.http.get("/api/drafts").json["drafts"]["md"]["rev"]
        old = self.md_draft(md_text("0-5", "5-10"), film={"picks": [2], "join": "none", "sound": "keep"}, form={
            "refmods": [{"file": "refmods/hero.safetensors", "strength": 1, "copies": 1}], "cn": {"on": True}, "release_vram": True,
            "dials": [{"file": "dials/h3_aura.safetensors", "strength": 1, "hold": True}], "inpaint": {"on": True, "mask": "image:1"}})
        rev = self.http.put("/api/drafts/md", {"base_rev": rev, "draft": old, "client": ""}).json["rev"]
        md = self.http.post("/api/drafts/md/apply", {"base_rev": rev, "prompt_job": job_id}).json["draft"]
        form = md["form"]
        self.assertEqual((md["film"]["picks"], md["film"]["join"], md["film"]["sound"]), (None, "auto", "auto"))
        self.assertEqual((form["refmods"], form["dials"], form["cn"]["on"], form["inpaint"]["on"], form["release_vram"]),
                         ([], [], False, False, False), "nothing of the film before")
        self.assertEqual((form["ref_size"], md["seed"]), ("max", {"mode": "fixed", "value": 12345}))
        self.assertEqual([i for i in self.app_check(md)["issues"] if i["level"] != "warn"], [])
        render = self.wait_job(self.submit(md)["id"], "done")
        self.assertEqual([r["block"] for r in render["results"]], [1, 2])

    def test_form_is_checked(self) -> None:
        for bad in ({"text": ""}, {"visual": ""}, {"genre": "nope"}, {"visual": "custom"}):
            reply = self.http.post("/api/prompt/jobs", {"kind": "story_film", "draft": self.story(**bad), "card": None, "idem": ""})
            if reply.status == 201:
                self.assertEqual(self.wait_prompt(reply.json["id"])["state"], "error", bad)
            else:
                self.assertIn(reply.status, (400, 422), (bad, reply))
        self.assertEqual(self.llm.requests, [])

    def test_a_failed_shot_blocks_the_film_until_it_is_skipped(self) -> None:
        written = []

        def answers(body: dict):
            found = story_answers(body)
            if found is None and not fake_llm.schema_of(body):
                written.append(1)
                if len(written) > 1:                        # shot 1 is good at once, all calls for shot 2 are not
                    return "只有一句话"
            return found

        self.llm.answers = answers
        job_id = self.create(self.story(), "story_film")["id"]
        for step in ("script", "shots"):
            job = wait(lambda: (j := self.pjob(job_id))["ask"] and j["ask"]["step"] == step and j["state"] == "needs_input" and j,
                       25, step)
            data = job["ask"]["data"]
            self.answer(job, {"script": data["script"], "cards": None} if step == "script" else {"shots": data["shots"]})
        job = self.wait_prompt(job_id, "done", "error")
        self.assertEqual((job["units"][0]["state"] != "fail", job["units"][1]["state"]), (True, "fail"), job["error"])
        reply = self.http.get(f"/api/prompt/jobs/{job_id}/apply")
        self.assertEqual((reply.status, reply.code, reply.json["error"]["details"]["units"]), (422, "md_invalid", [2]), reply)
        reply = self.http.post(f"/api/prompt/jobs/{job_id}/units/2/skip", {"skip": True, "base_rev": job["units"][1]["rev"]})
        self.assertEqual(reply.status, 200, reply)
        self.assertEqual(self.http.get(f"/api/prompt/jobs/{job_id}/apply").status, 200)


@needs_ffmpeg
class ReplaceFilm(PromptCase):
    def test_cuts_become_blocks(self) -> None:
        from . import media
        clip = self.card(media.clip(240, 160, 90, audio="steps", cuts=(3.0, 7.0)), "film.mp4", role="source")
        draft = self.draft("rfilm", cards={"image:1": self.picture(role="person"), "video:1": clip})

        def answers(body: dict):
            schema = fake_llm.schema_of(body)
            keys = set((schema or {}).get("properties", {}))
            if "people" in keys:
                found = fake_llm.instance(schema)
                found["people"] = [{**found["people"][0], "id": "p1"}]
                return found
            return None

        self.llm.answers = answers
        job_id = self.create(draft, "replace_film")["id"]
        job = self.wait_prompt(job_id, "needs_input", "error")
        self.assertEqual((job["state"], (job["ask"] or {}).get("step")), ("needs_input", "blocks"), job["error"])
        data = job["ask"]["data"]
        self.assertTrue({"blocks", "roles", "cuts", "seconds"} <= set(data))
        self.assertEqual([round(c["t"], 1) for c in data["cuts"]], [3.0, 7.0])
        self.assertEqual([(round(b["start"], 1), round(b["end"], 1)) for b in data["blocks"]], [(0, 3), (3, 7), (7, 10)])
        for block in data["blocks"]:
            self.assertEqual(self.http.get(f"/api/files/{block['thumb']['src']}/{block['thumb']['path']}").status, 200)
        blocks = data["blocks"]
        roles = data["roles"]
        for role in roles:
            role["cards"], role["keep"] = ["image:1"], False
        for n, block in enumerate(blocks):
            block["action"] = "keep" if n == 1 else "swap"
            block["roles"] = [] if n == 1 else [roles[0]["id"]]
        reply = self.http.post(f"/api/prompt/jobs/{job_id}/answer", {"step": "blocks", "base_rev": job["rev"],
                                                                     "data": {"blocks": blocks, "roles": roles}})
        self.assertEqual(reply.status, 200, reply)
        job = wait(lambda: (j := self.pjob(job_id))["state"] in ("done", "error") and j, 25, "written")
        self.assertEqual(job["state"], "done", job["error"])
        doc = job["result"]["plan"]["doc"]
        self.assertEqual((doc["errors"], [b["passthrough"] for b in doc["blocks"]]), ([], [False, True, False]))
        self.assertEqual([b["start"] for b in doc["blocks"]][1:], [b["end"] for b in doc["blocks"]][:-1], "no gap")
        text = job["result"]["md_text"]
        self.assertFalse(re.search(r"[A-Za-z]:\\", text))
        self.assertNotIn("p1", json.dumps([b["prompt"] for b in doc["blocks"]]))

        rev = self.http.get("/api/drafts").json["drafts"]["md"]["rev"]
        reply = self.http.post("/api/drafts/md/apply", {"base_rev": rev, "prompt_job": job_id})
        self.assertEqual(reply.status, 200, reply)
        md = reply.json["draft"]
        check = self.app_check(md)
        self.assertEqual([i for i in check["issues"] if i["level"] != "warn"], [])
        self.assertEqual((check["film"]["join"], check["film"]["sound"]), ("own", "source"), check["film"])
        render = self.wait_job(self.submit(md)["id"], "done")
        self.assertEqual([r["block"] for r in render["results"]], [1, 2, 3])
        render = wait(lambda: (j := self.job(render["id"]))["film"]["state"] in ("done", "error") and j, 25, "film")
        self.assertEqual((render["film"]["state"], render["film"]["by"]), ("done", "own"), render["film"])
        path = self.fake.output / render["film"]["file"]["path"]
        self.assertAlmostEqual(media.probe(path)["seconds"], 10, delta=0.2)
        for second in (1, 5, 8):
            self.assertAlmostEqual(media.tone_at(path, second + 0.3), media.step_hz(second), delta=25)
