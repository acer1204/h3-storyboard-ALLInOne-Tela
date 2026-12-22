"""8.4: one job from the click to the history."""
from __future__ import annotations

import shutil
import threading
import time
from unittest import mock

from .base import AppCase, md_text, module, needs_ffmpeg, wait
from .parallel import load_tests

JOB_KEYS = {"id", "rev", "idem", "ws", "kind", "title", "state", "wait", "created", "started", "ended", "draft", "confirm",
            "seed", "check", "sent", "runs", "resumed", "results", "final", "next", "film", "error", "reused_from",
            "cancel", "item", "prompt", "in_queue", "fav", "rating", "tags", "note", "app_version", "plugin_version",
            "loaded_model"}
RESULT_KEYS = {"uid", "block", "blocks", "range", "mode", "seed", "frames", "seconds", "elapsed", "size", "preset", "time",
               "edited", "video", "source", "white", "compare", "film", "saved", "bytes", "head", "gone", "record"}
ROW_KEYS = {"id", "rev", "ws", "kind", "title", "state", "wait", "created", "started", "ended", "seed", "seconds",
            "frames", "size", "blocks", "picks", "done_blocks", "md_key", "next", "final", "thumb", "error", "film_state",
            "cancel", "resumed", "fav", "rating", "in_queue", "item", "progress"}


class JobCase(AppCase):
    needs = ("assets", "media", "comfy", "catalog", "gate", "jobs")

    def history(self, query: str = "") -> list[dict]:
        reply = self.http.get(f"/api/history{query}")
        self.assertEqual(reply.status, 200, reply)
        return reply.json["rows"]


@needs_ffmpeg
class SingleJobs(JobCase):
    def test_a_job_runs(self) -> None:
        answer = self.submit(self.t2v())
        self.assertEqual(set(answer), {"id", "state", "seed", "seed_next"})
        self.assertEqual(answer["seed"], 42)
        self.assertIsNone(answer["seed_next"], "a fixed seed stays")
        job = self.wait_job(answer["id"], "done")
        self.assertTrue(JOB_KEYS <= set(job), JOB_KEYS - set(job))
        result = job["results"][0]
        self.assertTrue(RESULT_KEYS <= set(result), RESULT_KEYS - set(result))
        self.assertEqual((result["frames"], result["size"], result["seed"], result["saved"]), (39, "64×36", 42, True))
        self.assertEqual(result["video"]["src"], "output")
        self.assertEqual(job["final"], result["video"])
        self.assertEqual(len(result["head"]), 64)
        self.assertEqual(self.http.get(f"/api/files/output/{result['video']['path']}").status, 200)
        self.assertEqual([r["state"] for r in job["runs"]], ["done"])
        self.assertEqual(job["kind"], "single")
        row = self.history()[0]
        self.assertTrue(ROW_KEYS <= set(row), ROW_KEYS - set(row))
        self.assertEqual((row["blocks"], row["picks"], row["md_key"]), (0, [], ""))
        posted = self.fake.graphs[0]
        self.assertEqual(posted["prompt_id"], job["runs"][0]["prompt_id"])
        self.assertEqual(posted["client_id"], self.app.comfy.client_id)
        self.assertEqual(posted["extra_data"]["extra_pnginfo"]["workflow"]["id"], job["id"])

    def test_seeds(self) -> None:
        self.fake.script(*[{"do": "hang", "at": "prepare"}])
        inc = self.submit(self.t2v(seed={"mode": "inc", "value": 10}))
        dec = self.submit(self.t2v(seed={"mode": "dec", "value": 10}))
        self.assertEqual((inc["seed"], inc["seed_next"], dec["seed"], dec["seed_next"]), (10, 11, 10, 9))
        seeds = {self.submit(self.t2v(seed={"mode": "random", "value": 10}))["seed"] for _ in range(4)}
        self.assertEqual(len(seeds), 4)
        self.assertTrue(all(0 <= s <= 4294967295 for s in seeds))
        self.http.post("/api/jobs/cancel_all")

    def test_checks_refuse(self) -> None:
        reply = self.http.post("/api/jobs", {"draft": self.t2v(""), "confirm": [], "idem": "a", "title": "", "item": ""})
        self.assertEqual((reply.status, reply.code), (422, "preflight_failed"))
        self.assertEqual(reply.json["error"]["details"]["issues"][0]["code"], "prompt_empty")
        long = self.t2v(form={"seconds": 12})
        reply = self.http.post("/api/jobs", {"draft": long, "confirm": [], "idem": "b", "title": "", "item": ""})
        self.assertEqual((reply.status, reply.code), (409, "needs_confirm"))
        self.assertIn("long_pass", [i["code"] for i in reply.json["error"]["details"]["issues"]])
        job = self.wait_job(self.submit(long, confirm=["long_pass"], idem="b")["id"], "done")
        self.assertEqual(job["confirm"], ["long_pass"])
        self.assertEqual(len(self.fake.graphs), 1)

    def test_idem_makes_one_job(self) -> None:
        one = self.submit(self.t2v(), idem="click-1")
        two = self.submit(self.t2v(), 200, idem="click-1")
        self.assertEqual(one["id"], two["id"])
        self.wait_job(one["id"], "done")
        three = self.submit(self.t2v(), 200, idem="click-1")
        self.assertEqual(one["id"], three["id"])
        self.assertEqual(len(self.fake.graphs), 1)

    def test_identical_job_is_reused(self) -> None:
        first = self.wait_job(self.submit(self.t2v())["id"], "done")
        reply = self.http.post("/api/jobs", {"draft": self.t2v(), "confirm": [], "idem": "", "title": "", "item": ""})
        self.assertEqual((reply.status, reply.code), (409, "needs_confirm"), reply)
        issue = next(i for i in reply.json["error"]["details"]["issues"] if i["code"] == "same_graph")
        self.assertEqual({a["id"] for a in issue["actions"]}, {"new_seed", "show", "keep"})
        self.assertEqual(issue["details"]["job"], first["id"])
        job = self.wait_job(self.submit(self.t2v(), confirm=["same_graph"])["id"])
        self.assertEqual((job["state"], job["reused_from"]), ("reused", first["id"]))
        self.assertEqual(job["results"][0]["video"], first["results"][0]["video"])

    def test_node_errors_in_a_200_answer(self) -> None:
        self.fake.script("node_errors", {"do": "hang", "at": "prepare"})
        job = self.wait_job(self.submit(self.t2v())["id"])
        self.assertEqual(job["state"], "error")
        self.assertTrue(job["error"]["title"])
        wait(lambda: self.fake.idle, what="the prompt was cancelled in ComfyUI")

    def test_definite_refusal(self) -> None:
        self.fake.script({"do": "refuse", "text": "Prompt has no outputs"})
        job = self.wait_job(self.submit(self.t2v())["id"])
        self.assertEqual(job["state"], "error")
        self.assertIn("Prompt has no outputs", job["error"]["raw"])
        self.assertEqual(len(self.fake.graphs), 1)

    def test_lost_answer_is_found_again(self) -> None:
        self.fake.script("lose")
        job = self.wait_job(self.submit(self.t2v())["id"])
        self.assertEqual(job["state"], "done")
        self.assertEqual(len(self.fake.graphs), 1, "never submitted twice")

    def test_lost_for_good(self) -> None:
        self.fake.script("vanish")
        job = self.wait_job(self.submit(self.t2v())["id"])
        self.assertEqual((job["state"], job["error"]["code"]), ("error", "lost"))
        self.assertEqual(len(self.fake.graphs), 1)

    def test_error_text_is_explained(self) -> None:
        self.fake.script({"do": "error", "text": r"tela 生成失败：CUDA out of memory at C:\Users\someone\x.safetensors"})
        job = self.wait_job(self.submit(self.t2v())["id"])
        self.assertEqual((job["state"], job["error"]["code"]), ("error", "oom"))
        self.assertTrue(job["error"]["title"] and job["error"]["advice"])
        self.assertEqual(self.history("?state=error")[0]["id"], job["id"])

    def test_websocket_lost_in_the_middle(self) -> None:
        self.fake.script("drop_ws")
        job = self.wait_job(self.submit(self.t2v())["id"])
        self.assertEqual(job["state"], "done")
        wait(lambda: self.fake.sockets, what="reconnected")

    def test_comfy_offline_and_back(self) -> None:
        self.fake.script("hang")
        job_id = self.submit(self.t2v())["id"]
        self.wait_job(job_id, "running")
        self.fake.offline()
        wait(lambda: self.job(job_id)["wait"] == "comfy_offline", what="waiting for ComfyUI")
        self.assertEqual(self.job(job_id)["state"], "running")
        self.fake.release()
        self.fake.online()
        self.assertEqual(self.wait_job(job_id)["state"], "done")
        self.assertEqual(len(self.fake.graphs), 1)

    def test_comfy_restarted_during_the_run(self) -> None:
        self.fake.script("hang")
        job_id = self.submit(self.t2v())["id"]
        self.wait_job(job_id, "running")
        self.fake.restart()
        job = self.wait_job(job_id)
        self.assertEqual(job["state"], "error")
        self.assertEqual(len(self.fake.graphs), 1)

    def test_queued_while_offline(self) -> None:
        draft = self.t2v()
        foreign = self.fake.add_foreign()
        job_id = self.submit(draft)["id"]
        self.fake.offline()
        wait(lambda: self.job(job_id)["wait"] == "comfy_offline", what="queued, offline")
        self.assertEqual(self.job(job_id)["state"], "queued")
        self.fake.remove_foreign(foreign)
        self.fake.online()
        self.assertEqual(self.wait_job(job_id)["state"], "done")

    def test_foreign_job_first(self) -> None:
        foreign = self.fake.add_foreign()
        job_id = self.submit(self.t2v())["id"]
        wait(lambda: self.job(job_id)["wait"] == "foreign", what="foreign")
        wait(lambda: self.http.get("/api/jobs").json["foreign"] == 1, what="the foreign job is counted")
        self.assertEqual(self.fake.graphs, [])
        self.fake.remove_foreign(foreign)
        self.assertEqual(self.wait_job(job_id)["state"], "done")

    def test_progress_and_live_preview(self) -> None:
        self.fake.step_s = 0.25                             # like the plugin, the fake removes each picture after its step
        self.fake.script({"do": "hang", "at": "save"})
        job_id = self.submit(self.t2v())["id"]
        self.wait_job(job_id, "running")
        progress = wait(lambda: (p := self.job(job_id)["progress"]) and p["state"] == "save" and p, what="save state")
        self.assertEqual({"block", "state", "label", "detail", "sub", "overall", "step", "steps", "since", "eta_s", "preview",
                          "white"}, set(progress))
        # the pictures are fetched aside: the last one may come a moment after the state
        progress = wait(lambda: (p := self.job(job_id)["progress"]) and p["preview"]["kind"] == "clear" and p, what="the last picture")
        self.assertGreater(progress["preview"]["tick"], 0)
        self.assertEqual((progress["state"], progress["preview"]["steps"]), ("save", 8))
        reply = self.http.get(f"/api/jobs/{job_id}/preview?v={progress['preview']['tick']}")
        self.assertEqual((reply.status, reply.headers["content-type"]), (200, "video/mp4"))
        self.assertIn("no-store", reply.headers["cache-control"])
        self.assertIn(b"ftyp", reply.data[:16])
        time.sleep(0.3)                                     # D7 / T9: quiet for longer than loading_quiet_s
        self.assertEqual(self.job(job_id)["progress"]["state"], "save", "never 載入模型中 after the render")
        self.fake.release()
        self.wait_job(job_id, "done")
        self.assertEqual(self.http.get(f"/api/jobs/{job_id}/preview?v=9").status, 404)

    def test_loading_the_model(self) -> None:
        self.fake.script({"do": "slow_load", "s": 0.8})
        job_id = self.submit(self.t2v())["id"]
        wait(lambda: (p := self.job(job_id)["progress"]) and p["state"] == "loading", what="loading")
        self.assertEqual(self.wait_job(job_id)["state"], "done")

    def test_no_preview_support(self) -> None:
        self.fake.script("no_preview", {"do": "hang", "at": "save"})
        job_id = self.submit(self.t2v())["id"]
        self.assertEqual(self.wait_job(job_id)["state"], "done")

    def test_unsaved_result_is_copied_and_can_be_saved(self) -> None:
        draft = self.draft("replace", cards={"image:1": self.picture(), "video:1": self.video()},
                           form={"output": {"save": False}, "face": {"mode": "white"}})
        job = self.wait_job(self.submit(draft)["id"], "done")
        result = job["results"][0]
        self.assertFalse(result["saved"])
        for name in ("video", "source", "white"):
            self.assertEqual(result[name]["src"], "store", name)
            self.assertEqual(self.http.get(f"/api/files/store/{result[name]['path']}").status, 200, name)
        for path in self.fake.previews.glob("*.mp4"):       # the plugin prunes its folder
            path.unlink()
        self.assertEqual(self.http.get(f"/api/files/store/{result['video']['path']}").status, 200)
        reply = self.http.post(f"/api/jobs/{job['id']}/save", {"uid": result["uid"]})
        self.assertEqual((reply.status, reply.json["file"]["src"]), (200, "output"), reply)
        self.assertTrue((self.fake.output / reply.json["file"]["path"]).is_file())
        self.assertTrue(self.job(job["id"])["results"][0]["saved"])

    def test_two_clicks_save_one_file(self) -> None:
        job = self.wait_job(self.submit(self.t2v(form={"output": {"save": False}}))["id"], "done")
        real, answers = shutil.copyfile, []

        def slow(*args, **kw):
            time.sleep(0.3)                                 # the second click comes during the copy
            return real(*args, **kw)

        def click() -> None:
            answers.append(self.http.post(f"/api/jobs/{job['id']}/save", {"uid": job["results"][0]["uid"]}).json["file"])

        with mock.patch.object(module("jobs").shutil, "copyfile", slow):
            threads = [threading.Thread(target=click) for _ in range(2)]
            [t.start() for t in threads]
            [t.join() for t in threads]
        self.assertEqual(answers[0], answers[1])
        self.assertEqual(len(list(self.fake.output.rglob("*.mp4"))), 1)

    def test_the_last_event_shows_the_newest_state(self) -> None:
        """Two threads change a job; the feed keeps only the last row, so it must not be the older one."""
        job_id = self.wait_job(self.submit(self.t2v())["id"], "done")["id"]
        bus, history = self.app.bus, self.app.jobs.history
        real, first, go = bus.publish, threading.Event(), threading.Event()

        def publish(kind, data, key=None):
            if kind == "job" and data["fav"] and not data["rating"]:
                first.set()
                go.wait(5)
            real(kind, data, key)

        with mock.patch.object(bus, "publish", publish):
            one = threading.Thread(target=history.patch, args=(job_id, {"fav": True}))
            two = threading.Thread(target=history.patch, args=(job_id, {"rating": 5}))
            one.start()
            first.wait(5)
            two.start()
            two.join(0.5)
            go.set()
            one.join()
            two.join()
        row = [e["data"] for e in bus.since(0, bus.boot)[2] if e["type"] == "job" and e["data"]["id"] == job_id][-1]
        self.assertEqual((row["rev"], row["rating"]), (self.job(job_id)["rev"], 5))

    def test_queue_order_and_clear(self) -> None:
        self.fake.script("hang")
        first = self.submit(self.t2v("1"))["id"]
        self.wait_job(first, "running")
        ids = [self.submit(self.t2v(str(n)))["id"] for n in (2, 3, 4)]
        self.assertEqual(self.http.get("/api/jobs").json["order"][-3:], ids)
        order = self.http.post(f"/api/jobs/{ids[2]}/move", {"before": ids[0]}).json["order"]
        self.assertEqual(order[-3:], [ids[2], ids[0], ids[1]])
        self.assertEqual(self.http.delete(f"/api/jobs/{first}").code, "wrong_state")
        self.fake.release()
        for job_id in ids:
            self.wait_job(job_id, "done")
        prompts = [self.fake.form(n)["prompt"] for n in range(4)]
        self.assertEqual(prompts, ["1", "4", "2", "3"])
        self.assertEqual(self.http.delete(f"/api/jobs/{first}").status, 200)
        self.assertNotIn(first, [r["id"] for r in self.http.get("/api/jobs").json["rows"]])
        self.assertIn(first, [r["id"] for r in self.history()])
        self.assertEqual(len(self.http.post("/api/jobs/clear").json["ids"]), 3)
        self.assertEqual(self.http.get("/api/jobs").json["rows"], [])
        self.assertEqual(len(self.history()), 4)

    def test_rerun(self) -> None:
        job = self.wait_job(self.submit(self.t2v(seed={"mode": "random", "value": 0}))["id"], "done")
        reply = self.http.post(f"/api/jobs/{job['id']}/rerun", {"seed": "new", "confirm": []})
        self.assertEqual(reply.status, 201, reply)
        self.assertNotEqual(reply.json["seed"], job["seed"])
        self.wait_job(reply.json["id"], "done")
        reply = self.http.post(f"/api/jobs/{job['id']}/rerun", {"seed": "same", "confirm": ["same_graph"]})
        self.assertEqual((reply.status, reply.json["seed"]), (201, job["seed"]), reply)
        self.assertEqual(self.wait_job(reply.json["id"])["state"], "reused")

    def test_profile_says_when_the_model_reloads(self) -> None:
        self.wait_job(self.submit(self.t2v())["id"], "done")
        self.assertFalse(self.app_check(self.t2v("anders"))["reload"]["will"])
        check = self.app_check(self.t2v(form={"preset": "std25"}))
        self.assertTrue(check["reload"]["will"])
        self.assertTrue(check["reload"]["changes"])

    def test_unknown_job(self) -> None:
        for method, path in (("GET", "/api/jobs/x"), ("POST", "/api/jobs/x/cancel"), ("GET", "/api/history/x"),
                             ("GET", "/api/jobs/11111111-1111-4111-8111-111111111111"), ("GET", "/api/jobs/..%2f..%2fsettings")):
            self.assertIn(self.http.call(method, path).status, (400, 404), path)


@needs_ffmpeg
class History(JobCase):
    def setUp(self) -> None:
        super().setUp()
        self.ids = [self.wait_job(self.submit(self.t2v(p))["id"], "done")["id"] for p in ("貓", "狗", "鳥")]

    def test_list_edit_filter(self) -> None:
        self.assertEqual([r["id"] for r in self.history()], self.ids[::-1])
        change = {"fav": True, "rating": 5, "tags": ["好"], "note": "筆記", "title": "標題"}
        reply = self.http.patch(f"/api/history/{self.ids[1]}", change)
        self.assertEqual((reply.status, reply.json["fav"], reply.json["rating"]), (200, True, 5), reply)
        for query in ("?fav=1", "?rating=5", "?tag=好", "?q=標題"):
            self.assertEqual([r["id"] for r in self.history(query)], [self.ids[1]], query)
        self.assertEqual(self.http.patch(f"/api/history/{self.ids[1]}", {"rating": "sideways"}).status, 400)
        page = self.http.get("/api/history?limit=2").json
        self.assertEqual((len(page["rows"]), page["more"]), (2, True))
        rest = self.http.get(f"/api/history?limit=2&before={page['rows'][-1]['created']}").json
        self.assertEqual([r["id"] for r in rest["rows"]], [self.ids[0]])
        self.assertEqual(self.http.get("/api/history?before=²").status, 400)

    def test_search_the_seed_of_a_long_md(self) -> None:
        draft = self.md_draft(md_text("0-1", "1-2", header="@aspect 16:9\n" + "# 筆記\n" * 3000),
                              cards={"image:1": self.picture()}, seed={"mode": "fixed", "value": 987654321})
        job_id = self.wait_job(self.submit(draft)["id"], "done")["id"]
        self.assertEqual([r["id"] for r in self.history("?q=987654321")], [job_id])

    def test_match_a_file(self) -> None:
        result = self.job(self.ids[0])["results"][0]
        data = (self.fake.output / result["video"]["path"]).read_bytes()
        reply = self.http.call("POST", f"/api/history/match?name=a.mp4&size={len(data)}", raw=data[:1 << 20])
        self.assertEqual((reply.status, reply.json["ids"]), (200, [self.ids[0]]), reply)
        reply = self.http.call("POST", "/api/history/match?name=a.mp4&size=5", raw=b"12345")
        self.assertEqual(reply.json["ids"], [])

    def test_delete_to_trash_and_back(self) -> None:
        video = self.fake.output / self.job(self.ids[0])["results"][0]["video"]["path"]
        reply = self.http.post("/api/history/delete", {"ids": [self.ids[0]], "files": True})
        self.assertEqual(reply.status, 200, reply)
        self.assertFalse(video.exists())
        self.assertEqual(len(self.history()), 2)
        entries = self.http.get("/api/trash").json["entries"]
        self.assertEqual(len(entries), 1)
        reply = self.http.post("/api/trash/restore", {"ids": [entries[0]["id"]]})
        self.assertEqual((reply.json["restored"], reply.json["failed"]), ([entries[0]["id"]], []))
        self.assertTrue(video.is_file())
        self.assertIn(self.ids[0], [r["id"] for r in self.history()])

    def test_nothing_starts_while_it_is_deleted(self) -> None:
        """The files go first; a change in this moment would leave a job without its files."""
        trash, real, codes = self.app.trash, self.app.trash.put, []

        def put(*args, **kw):
            answer = real(*args, **kw)
            codes.append(self.http.patch(f"/api/history/{self.ids[0]}", {"fav": True}).status)
            codes.append(self.http.post("/api/history/delete", {"ids": [self.ids[0]]}).status)
            return answer

        with mock.patch.object(trash, "put", put):
            reply = self.http.post("/api/history/delete", {"ids": [self.ids[0]], "files": True})
        self.assertEqual((reply.status, codes), (200, [409, 409]), reply)
        self.assertEqual(self.http.get(f"/api/jobs/{self.ids[0]}").status, 404)
        self.assertEqual(len(self.http.get("/api/trash").json["entries"]), 1)

    def test_delete_keeps_files_by_default(self) -> None:
        video = self.fake.output / self.job(self.ids[0])["results"][0]["video"]["path"]
        self.http.post("/api/history/delete", {"ids": [self.ids[0]], "files": False})
        self.assertTrue(video.is_file())

    def test_clear_needs_the_words(self) -> None:
        self.assertEqual(self.http.post("/api/history/clear", {"confirm": "ja"}).status, 400)
        self.assertEqual(len(self.history()), 3)
        self.assertEqual(self.http.post("/api/history/clear", {"confirm": "清空歷史"}).status, 200)
        self.assertEqual(self.history(), [])
        self.assertTrue(self.http.get("/api/trash").json["entries"])

    def test_workflow_round_trip(self) -> None:
        reply = self.http.get(f"/api/history/{self.ids[0]}/workflow")
        self.assertEqual(reply.status, 200)
        back = self.http.post("/api/workflow/import", {"workflow": reply.json})
        self.assertEqual((back.status, back.json["ws"]), (200, "t2v"), back)
        self.assertEqual(back.json["draft"]["form"]["prompt"], "貓")
        api = self.http.post("/api/workflow/import", {"workflow": self.fake.graphs[0]["prompt"]})
        self.assertEqual((api.status, api.json["ws"]), (200, "t2v"), api)

    def test_apply_to_a_draft(self) -> None:
        rev = self.http.get("/api/drafts").json["drafts"]["t2v"]["rev"]
        reply = self.http.post("/api/drafts/t2v/apply", {"base_rev": rev, "job": self.ids[0]})
        self.assertEqual(reply.status, 200, reply)
        self.assertEqual(reply.json["draft"]["form"]["prompt"], "貓")
        self.assertEqual(reply.json["draft"]["seed"], {"mode": "fixed", "value": 42})
        self.assertEqual(self.app_check(reply.json["draft"])["same_as"], self.ids[0])


class Explain(AppCase):
    comfy = False
    run_app = False

    def test_known_texts(self) -> None:
        explain = module("explain").explain
        for raw in ("CUDA out of memory", "", "something nobody has seen", "x" * 100000, "没找到可用的 tela 引擎"):
            out = explain(raw)
            self.assertEqual(set(out), {"code", "title", "advice", "raw"})
            self.assertTrue(out["code"] and out["title"])
        self.assertEqual(explain("torch.OutOfMemoryError: CUDA out of memory")["code"], "oom")
        self.assertEqual(explain("CUDA OOM")["code"], "oom")
        self.assertEqual(explain("OSError: [WinError 1455] 页面文件太小")["code"], "ram")
        self.assertEqual(explain("tela 生成失败：bad value in: slow camera zoom")["code"], "engine_failed")
        self.assertEqual(explain("tela 生成失败：step 14553")["code"], "engine_failed")
