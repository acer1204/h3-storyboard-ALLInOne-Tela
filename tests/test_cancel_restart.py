"""8.4: cancel in every state, restart in every state, never a double render."""
from __future__ import annotations

import json
import threading
import time
from unittest import mock

from .base import module, needs_ffmpeg, wait
from .test_chain import FilmCase
from .parallel import load_tests


class Slow(FilmCase):
    """Helpers that stop a job in a chosen state."""

    def in_state(self, state: str, draft: dict | None = None) -> str:
        """Submits a job and leaves it in `state`."""
        if state == "queued":
            self.foreign = self.fake.add_foreign()
        elif state in ("running", "running2"):
            self.fake.script({"do": "hang", **({"block": 2} if state == "running2" else {})})
        job_id = self.submit(draft or self.t2v())["id"]
        self.wait_job(job_id, state.rstrip("2"))
        if state == "running2":
            wait(lambda: self.ran(job_id) == [1, 2], what="block 2")
        return job_id

    def cancel(self, job_id: str) -> dict:
        reply = self.http.post(f"/api/jobs/{job_id}/cancel")
        self.assertEqual(reply.status, 200, reply)
        return reply.json


@needs_ffmpeg
class Cancel(Slow):
    def test_queued(self) -> None:
        job_id = self.in_state("queued")
        self.cancel(job_id)
        self.assertEqual(self.wait_job(job_id)["state"], "canceled")
        self.fake.remove_foreign(self.foreign)
        time.sleep(0.1)
        self.assertEqual(self.fake.graphs, [])

    def test_running(self) -> None:
        job_id = self.in_state("running")
        self.cancel(job_id)
        job = self.wait_job(job_id)
        self.assertEqual((job["state"], job["error"]), ("canceled", None))
        self.assertTrue(self.fake.idle)
        # and the next job runs normally
        self.assertEqual(self.wait_job(self.submit(self.t2v("weiter"))["id"])["state"], "done")

    def test_preparing(self) -> None:
        entered, comfy = [], self.app.comfy
        real = comfy.ensure_input

        def slow(asset_id: str, cancelled) -> str:
            entered.append(asset_id)
            end = time.monotonic() + 5
            while time.monotonic() < end:
                if cancelled():
                    raise module("errors").Cancelled()
                time.sleep(0.01)
            return real(asset_id, cancelled)

        draft = self.draft("fl", cards={"image:1": self.picture()})
        with mock.patch.object(comfy, "ensure_input", slow):
            job_id = self.submit(draft)["id"]
            wait(lambda: entered, what="preparing")
            self.assertEqual(self.job(job_id)["state"], "preparing")
            self.cancel(job_id)
            self.assertEqual(self.wait_job(job_id, timeout=3)["state"], "canceled")
        self.assertEqual(self.fake.graphs, [])

    def test_submitting(self) -> None:
        comfy, real = self.app.comfy, self.app.comfy.submit
        entered, go = [], []

        def slow(body: dict) -> None:
            entered.append(body)
            wait(lambda: go, what="let the POST go")
            real(body)

        self.fake.script("hang")
        with mock.patch.object(comfy, "submit", slow):
            job_id = self.submit(self.t2v())["id"]
            wait(lambda: entered, what="submitting")
            self.assertEqual(self.job(job_id)["state"], "submitting")
            self.assertEqual(self.job(job_id)["runs"][0]["prompt_id"], entered[0]["prompt_id"], "saved before the POST")
            self.assertTrue(self.cancel(job_id)["cancel"])
            go.append(1)
            self.assertEqual(self.wait_job(job_id)["state"], "canceled")
        wait(lambda: self.fake.idle, what="nothing goes on in ComfyUI")

    def test_film_in_block_2_then_resume(self) -> None:
        job_id = self.in_state("running2", self.film("0-1", "1-2", "2-3"))
        self.cancel(job_id)
        job = self.wait_job(job_id)
        self.assertEqual((job["state"], job["next"], self.blocks(job)), ("canceled", 2, [1]))
        self.assertTrue(self.fake.idle)
        self.resume(job_id)
        job = self.wait_job(job_id, "done")
        self.assertEqual((job["cancel"], job["error"], self.blocks(job)), (False, None, [1, 2, 3]))

    def test_between_two_blocks(self) -> None:
        self.app.tuning["chain_poll_s"] = 0.15          # as in reality: the successor comes within two looks
        self.fake.successor_s = 0.15
        job_id = self.submit(self.film("0-1", "1-2", "2-3"))["id"]
        wait(lambda: self.job(job_id)["results"], what="block 1")
        self.cancel(job_id)
        job = self.wait_job(job_id)
        self.assertEqual((job["state"], job["next"]), ("canceled", 2))
        time.sleep(0.4)
        self.assertTrue(self.fake.idle, "the late successor was removed too")
        self.assertNotIn(3, self.ran(job_id))

    def test_joining(self) -> None:
        join, joins = module("join"), []

        def slow(app, clips, out, *, cancelled=None, **kw):
            joins.append(out)
            end = time.monotonic() + 5
            while time.monotonic() < end:
                if cancelled and cancelled():
                    raise module("errors").Cancelled()
                time.sleep(0.01)
            raise AssertionError("not cancelled")

        jobs = module("jobs")
        names = [m for m in (join, jobs, module("chain")) if getattr(m, "join", None) is join.join or m is join]
        patches = [mock.patch.object(m, "join", slow) for m in names]
        [p.start() for p in patches]
        try:
            job_id = self.submit(self.film("0-1", "1-2", film={"join": "own"}))["id"]
            self.wait_job(job_id, "joining")
            wait(lambda: joins, what="join runs")
            self.cancel(job_id)
            job = self.wait_job(job_id)
        finally:
            [p.stop() for p in patches]
        self.assertEqual((job["state"], job["film"]["state"], job["film"]["error"]), ("done", "error", "canceled"))
        self.assertEqual(self.http.post(f"/api/jobs/{job_id}/join", {"sound": "keep"}).status, 202)
        self.assertEqual(self.film_done(job_id)["film"]["state"], "done")

    def test_a_join_canceled_while_it_waits(self) -> None:
        """Both workers are taken and a render is running: nothing else looks after the join."""
        film = self.film_done(self.wait_job(self.submit(self.film("0-1", "1-2"))["id"])["id"])["id"]
        self.in_state("running")
        tasks, end = self.app.tasks, threading.Event()
        self.addCleanup(end.set)
        for n in range(2):
            tasks.run("cut", str(n), lambda ctx: end.wait(20) and {})
        task = self.http.post(f"/api/jobs/{film}/join", {"sound": "keep"}).json["task"]
        self.assertEqual(self.job(film)["film"]["state"], "run")
        self.assertEqual(self.http.post(f"/api/tasks/{task['id']}/cancel").status, 200)
        wait(lambda: self.job(film)["film"]["state"] == "error", 5, "the end of the join")
        self.assertEqual(self.job(film)["film"]["error"], "canceled")
        self.assertEqual(self.http.post("/api/history/delete", {"ids": [film]}).status, 200)

    def test_a_join_that_cannot_start_leaves_nothing(self) -> None:
        film = self.film_done(self.wait_job(self.submit(self.film("0-1", "1-2"))["id"])["id"])
        (self.fake.output / film["results"][0]["video"]["path"]).unlink()
        self.assertEqual(self.http.post(f"/api/jobs/{film['id']}/join", {"sound": "keep"}).status, 202)
        self.assertEqual(self.film_done(film["id"])["film"]["state"], "error")
        self.assertEqual([p.name for p in self.fake.output.rglob("*.part")], [])

    def test_a_film_that_was_ready_is_kept(self) -> None:
        """The plugin has joined the film with the last block; the cancel came too late."""
        runner = self.app.jobs.runner
        real = runner._advance

        def late(job_id, job, watch):
            if len(job["results"]) == 2 and not job["cancel"]:
                self.app.jobs.cancel(job_id)
                return False
            return real(job_id, job, watch)

        with mock.patch.object(runner, "_advance", late):
            job = self.wait_job(self.submit(self.film("0-1", "1-2"))["id"])
        self.assertEqual((job["state"], job["film"]["state"], job["film"]["by"]), ("done", "done", "plugin"))
        self.assertEqual(job["final"], job["results"][-1]["film"])

    def test_blocks_that_finished_out_of_sight_are_not_rendered_again(self) -> None:
        job_id = self.in_state("running2", self.film("0-1", "1-2", "2-3"))
        self.fake.offline()
        self.cancel(job_id)
        job = self.wait_job(job_id)                         # given up: ComfyUI does not answer
        self.assertEqual([r["state"] for r in job["runs"]], ["done", "canceled"])
        self.fake.release()
        wait(lambda: self.ran(job_id) == [1, 2, 3] and self.fake.idle, what="ComfyUI went on alone")
        self.fake.online()
        wait(lambda: self.app.comfy.online, what="online")
        self.resume(job_id)
        job = self.wait_job(job_id, "done")
        self.assertEqual((self.ran(job_id), self.blocks(job)), ([1, 2, 3], [1, 2, 3]))

    def test_finished_job_and_cancel_all(self) -> None:
        job_id = self.submit(self.t2v())["id"]
        self.wait_job(job_id, "done")
        self.assertIn(self.http.post(f"/api/jobs/{job_id}/cancel").status, (200, 409))
        self.assertEqual(self.job(job_id)["state"], "done")
        foreign = self.fake.add_foreign()
        ids = [self.submit(self.t2v(str(n)))["id"] for n in range(3)]
        self.assertEqual(set(self.http.post("/api/jobs/cancel_all").json["ids"]), set(ids))
        for job_id in ids:
            self.assertEqual(self.wait_job(job_id)["state"], "canceled")
        self.assertIn(foreign, [i[1] for i in self.fake.queue["queue_running"]], "other people's jobs stay")


@needs_ffmpeg
class Restart(Slow):
    def test_queued(self) -> None:
        job_id = self.in_state("queued")
        self.crash()
        self.fake.remove_foreign(self.foreign)
        self.open()
        self.assertEqual(self.wait_job(job_id)["state"], "done")
        self.assertEqual(len(self.fake.graphs), 1)

    def test_running_is_picked_up(self) -> None:
        job_id = self.in_state("running")
        self.crash()
        self.open()
        self.fake.release()
        job = self.wait_job(job_id)
        self.assertEqual((job["state"], len(job["results"]), len(self.fake.graphs)), ("done", 1, 1))

    def test_finished_while_down(self) -> None:
        job_id = self.in_state("running")
        self.crash()
        self.fake.release()
        wait(lambda: self.fake.idle, what="finished alone")
        self.open()
        self.assertEqual(self.wait_job(job_id)["state"], "done")
        self.assertEqual(len(self.fake.graphs), 1)

    def test_comfy_restarted_too(self) -> None:
        job_id = self.in_state("running")
        self.crash()
        self.fake.restart()
        self.open()
        job = self.wait_job(job_id)
        self.assertEqual((job["state"], len(self.fake.graphs)), ("error", 1))

    def edit_job(self, job_id: str, **changes) -> dict:
        path = self.tmp / "data" / "jobs" / f"{job_id}.json"
        job = json.loads(path.read_text(encoding="utf-8"))
        job.update(changes)
        path.write_text(json.dumps(job, ensure_ascii=False), encoding="utf-8")
        return job

    def test_submitting_posted_or_not(self) -> None:
        """The id is saved before the POST: posted = found again, not posted = lost, never sent twice."""
        job_id = self.in_state("running")
        self.crash()
        job = self.edit_job(job_id, state="submitting")
        job["runs"][0]["state"] = "saved"
        self.edit_job(job_id, runs=job["runs"])
        self.open()
        self.fake.release()
        self.assertEqual(self.wait_job(job_id)["state"], "done")
        self.assertEqual(len(self.fake.graphs), 1)

        self.fake.script("hang")
        job_id = self.submit(self.t2v("zwei"))["id"]
        self.wait_job(job_id, "running")
        self.crash()
        self.fake.restart()                                 # nobody knows the id
        job = self.edit_job(job_id, state="submitting")
        job["runs"][0]["state"] = "saved"
        self.edit_job(job_id, runs=job["runs"])
        self.open()
        job = self.wait_job(job_id)
        self.assertEqual((job["state"], job["error"]["code"]), ("error", "lost"))
        self.assertEqual(len(self.fake.graphs), 2)

    def test_given_up_too_early_is_followed_again(self) -> None:
        comfy = self.app.comfy
        self.fake.script("lose", "hang")
        with mock.patch.multiple(comfy, queue=lambda: [], history=lambda _id: None, find=lambda _id: []):
            job_id = self.submit(self.t2v())["id"]
            self.assertEqual(self.wait_job(job_id, "error")["error"]["code"], "lost")
        self.wait_job(job_id, "running")
        self.fake.release()
        job = self.wait_job(job_id)
        self.assertEqual((job["state"], job["error"], len(job["results"]), len(self.fake.graphs)), ("done", None, 1, 1))

    def test_preparing_goes_back_to_the_queue(self) -> None:
        job_id = self.in_state("queued")
        self.crash()
        self.edit_job(job_id, state="preparing")
        self.fake.remove_foreign(self.foreign)
        self.open()
        self.assertEqual(self.wait_job(job_id)["state"], "done")
        self.assertEqual(len(self.fake.graphs), 1)

    def test_joining_joins_again(self) -> None:
        job_id = self.submit(self.film("0-1", "1-2", film={"join": "own"}))["id"]
        self.wait_job(job_id, "done")
        job = self.film_done(job_id)
        film = self.fake.output / job["film"]["file"]["path"]
        film.unlink()
        part = film.with_name("left.mp4.part")
        part.write_bytes(b"x")
        self.crash()
        self.edit_job(job_id, state="joining", ended=None, final=None,
                      film={"state": "run", "by": "own", "file": None, "head": "", "bytes": 0, "task": "x", "error": ""})
        index = self.tmp / "data" / "jobs" / "index.json"
        index.unlink(missing_ok=True)                       # rebuilt from the files
        self.open()
        job = self.wait_job(job_id, "done")
        self.assertEqual(self.film_done(job_id)["film"]["state"], "done")
        self.assertEqual(len(self.fake.graphs), 1)

    def test_records_of_the_first_build(self) -> None:
        """They hold "up" or "down" as rating, also in the index."""
        job_id = self.wait_job(self.submit(self.t2v())["id"], "done")["id"]
        self.crash()
        self.edit_job(job_id, rating="up")
        path = self.tmp / "data" / "jobs" / "index.json"
        stat = (self.tmp / "data" / "jobs" / f"{job_id}.json").stat()
        index = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {"order": [], "rows": {}, "extra": {}}
        index["format"] = 1
        index["rows"][job_id] = {**index["rows"].get(job_id, {}), "state": "done", "rating": "up"}
        index["extra"][job_id] = {**index["extra"].get(job_id, {}), "mt": [stat.st_mtime_ns, stat.st_size]}
        path.write_text(json.dumps(index), encoding="utf-8")
        self.open()
        row = self.http.get("/api/history?rating=none").json["rows"][0]
        self.assertEqual((row["id"], row["rating"], self.job(job_id)["rating"]), (job_id, 0, 0))

    def test_corrupt_index_and_job(self) -> None:
        ids = [self.wait_job(self.submit(self.t2v(p))["id"], "done")["id"] for p in "ab"]
        self.close()
        (self.tmp / "data" / "jobs" / "index.json").write_text("{", encoding="utf-8")
        (self.tmp / "data" / "jobs" / f"{ids[0]}.json").write_text("{", encoding="utf-8")
        self.open()
        self.assertEqual([r["id"] for r in self.history()], [ids[1]])
        self.assertTrue(list((self.tmp / "data" / "jobs").glob(f"{ids[0]}.json.corrupt-*")), "kept, not overwritten")

    def test_pack_between_two_shots(self) -> None:
        if self.app.packs is None:
            self.skipTest("no packs")
        from .test_chain import pack_zip, shots
        pack = self.http.call("POST", "/api/packs?name=a.zip", raw=pack_zip(shots(3))).json
        job_id = self.in_state("running2", self.draft("pack", pack={"id": pack["id"]}))
        self.crash()
        self.fake.release()
        wait(lambda: self.fake.idle, what="shot 2 finished alone")
        self.open()
        job = self.wait_job(job_id)
        self.assertEqual((job["state"], self.ran(job_id), self.blocks(job)), ("done", [1, 2, 3], [1, 2, 3]))

    def test_canceled_job_stays_canceled(self) -> None:
        job_id = self.in_state("running")
        self.http.post(f"/api/jobs/{job_id}/cancel")
        self.wait_job(job_id, "canceled")
        self.crash()
        self.open()
        time.sleep(0.1)
        self.assertEqual(self.job(job_id)["state"], "canceled")
        self.assertEqual(len(self.fake.graphs), 1)
