"""8.3, C9: md films, resume, restarts, packs."""
from __future__ import annotations

import io
import json
import os
import time
import zipfile

from . import media
from .base import md_text, module, needs_ffmpeg, wait
from .test_jobs import JobCase
from .parallel import load_tests


class FilmCase(JobCase):
    def film(self, *blocks, header: str = "@aspect 16:9", cards: dict | None = None, **more) -> dict:
        return self.md_draft(md_text(*blocks, header=header), cards=cards or {"image:1": self.picture()}, **more)

    def blocks(self, job: dict) -> list:
        return [r["block"] for r in job["results"]]

    def ran(self, job_id: str) -> list:
        return [r["block"] for r in self.fake.runs if r["workflow"] == job_id]

    def resume(self, job_id: str) -> dict:
        reply = self.http.post(f"/api/jobs/{job_id}/resume")
        self.assertEqual(reply.status, 200, reply)
        return reply.json

    def film_done(self, job_id: str) -> dict:
        return wait(lambda: (j := self.job(job_id))["film"]["state"] in ("done", "error") and j, what="film")


@needs_ffmpeg
class MdFilms(FilmCase):
    def test_three_blocks_one_row(self) -> None:
        job = self.wait_job(self.submit(self.film("0-1", "1-2", "2-3"))["id"], "done")
        self.assertEqual((job["kind"], self.blocks(job), job["next"]), ("md", [1, 2, 3], None))
        self.assertEqual(len(self.fake.graphs), 1, "one submit; the plugin queues the rest")
        self.assertEqual([r["state"] for r in job["runs"]], ["done"] * 3)
        self.assertEqual(len({r["prompt_id"] for r in job["runs"]}), 3)
        self.assertEqual((job["film"]["state"], job["film"]["by"]), ("done", "plugin"))
        self.assertEqual(job["final"], job["film"]["file"])
        rows = self.http.get("/api/jobs").json["rows"]
        self.assertEqual((len(rows), rows[0]["blocks"], rows[0]["done_blocks"]), (1, 3, [1, 2, 3]))
        self.assertEqual(rows[0]["md_key"], module("md").key(job["draft"]["form"]["md"]["text"]))

    def test_two_jobs_with_the_same_md(self) -> None:
        draft = self.film("0-1", "1-2")
        ids = [self.submit(draft, idem=f"n{n}")["id"] for n in range(2)]
        for job_id in ids:
            self.assertEqual(self.blocks(self.wait_job(job_id, "done")), [1, 2])

    def test_whole_mode(self) -> None:
        job = self.wait_job(self.submit(self.film("0-2", "2-4", form={"md": {"render": "whole"}}))["id"], "done")
        self.assertEqual(self.blocks(job), ["1–2"])
        self.assertEqual(job["film"]["state"], "none")
        self.assertEqual(self.http.get("/api/jobs").json["rows"][0]["done_blocks"], [1, 2])

    def test_picks_in_the_middle(self) -> None:
        job = self.wait_job(self.submit(self.film("0-1", "1-2", "2-3", "3-4", film={"picks": [2, 4]}))["id"], "done")
        self.assertEqual(self.blocks(job), [2, 4])
        self.assertEqual(self.ran(job["id"]), [2, 4])

    def test_broken_plugin_film_becomes_our_own(self) -> None:
        self.fake.script("ok", "broken_film")
        job = self.wait_job(self.submit(self.film("0-1", "1-2"))["id"], "done")
        job = self.film_done(job["id"])
        self.assertEqual((job["film"]["state"], job["film"]["by"]), ("done", "own"))
        path = self.fake.output / job["film"]["file"]["path"]
        self.assertTrue(job["film"]["file"]["path"].startswith("H3StoryboardTela/"))
        self.assertEqual(media.probe(path)["frames"], 48)

    def test_chain_broken(self) -> None:
        self.fake.script("no_successor")
        job = self.wait_job(self.submit(self.film("0-1", "1-2"))["id"])
        self.assertEqual((job["state"], job["error"]["code"], job["next"]), ("error", "chain_broken", 2))
        self.resume(job["id"])
        self.assertEqual(self.blocks(self.wait_job(job["id"], "done")), [1, 2])

    def test_a_slow_successor_is_waited_for(self) -> None:
        self.fake.successor_s = 0.2
        job = self.wait_job(self.submit(self.film("0-1", "1-2"))["id"])
        self.assertEqual((job["state"], self.blocks(job)), ("done", [1, 2]))

    def test_error_then_resume_with_the_state_file(self) -> None:
        self.fake.script({"do": "error", "block": 2})
        chained = {"range": "1-2", "keys": ["@pictures 1", "@continue"]}
        job_id = self.submit(self.film("0-1", chained, "2-3"))["id"]
        job = self.wait_job(job_id, "error")
        self.assertEqual((job["next"], job["error"]["block"], self.blocks(job)), (2, 2, [1]))
        answer = self.resume(job_id)
        self.assertEqual(answer["warnings"], [])
        job = self.wait_job(job_id, "done")
        self.assertEqual(self.ran(job_id), [1, 2, 2, 3])
        self.assertEqual(self.blocks(job), [1, 2, 3])
        md = self.fake.form()["md"]
        self.assertEqual((md["start"], md["numbers"], md["merge"]), ("顺序生成", "2", False))
        self.assertEqual(md["text"], self.fake.form(0)["md"]["text"], "byte for byte the same md")
        self.assertTrue(self.fake.runs[2]["shot"]["tail_used"], "the old series goes on")
        self.assertEqual((job["resumed"], self.film_done(job_id)["film"]["by"]), (1, "own"))

    def test_d3_manual_list_resumes_with_the_same_list(self) -> None:
        self.fake.script({"do": "error", "block": 4})
        draft = self.film(*[f"{n}-{n + 1}" for n in range(6)], film={"picks": [2, 4, 5, 6]})
        job_id = self.submit(draft)["id"]
        self.assertEqual(self.wait_job(job_id, "error")["next"], 4)
        self.resume(job_id)
        job = self.wait_job(job_id, "done")
        self.assertEqual((self.fake.form()["md"]["start"], self.fake.form()["md"]["numbers"]), ("手动设置", "2,4-6"))
        self.assertEqual(self.ran(job_id), [2, 4, 4, 5, 6])
        self.assertEqual(self.blocks(job), [2, 4, 5, 6])

    def test_resume_without_the_state_file(self) -> None:
        self.fake.script({"do": "error", "block": 4})
        blocks = [f"{n}-{n + 1}" for n in range(4)] + [{"range": "4-5", "keys": ["@pictures 1", "@continue"]}]
        blocks[3] = {"range": "3-4", "keys": ["@pictures 1", "@continue"]}
        job_id = self.submit(self.film(*blocks, film={"picks": [2, 4, 5]}))["id"]
        self.wait_job(job_id, "error")
        self.fake.forget_state(self.fake.form(0)["md"]["text"])
        answer = self.resume(job_id)
        self.assertTrue(answer["warnings"], "block 4 loses its tail frame")
        job = self.wait_job(job_id, "done")
        self.assertEqual(self.fake.form()["md"]["numbers"], "4,5" if "," in self.fake.form()["md"]["numbers"] else "4-5")
        self.assertEqual(self.ran(job_id), [2, 4, 4, 5], "block 2 is not rendered twice")
        self.assertEqual(self.blocks(job), [2, 4, 5])

    def test_resume_in_order_without_the_state_file(self) -> None:
        self.fake.script({"do": "error", "block": 2})
        job_id = self.submit(self.film("0-1", "1-2", "2-3"))["id"]
        self.wait_job(job_id, "error")
        self.fake.forget_state(self.fake.form(0)["md"]["text"])
        self.resume(job_id)
        self.assertEqual(self.blocks(self.wait_job(job_id, "done")), [1, 2, 3])
        self.assertEqual((self.fake.form()["md"]["start"], self.fake.form()["md"]["numbers"]), ("顺序生成", "2"))
        self.assertEqual(self.ran(job_id), [1, 2, 2, 3])

    def test_old_state_is_pruned_after_48_hours(self) -> None:
        self.fake.script({"do": "error", "block": 2})
        job_id = self.submit(self.film("0-1", "1-2"))["id"]
        self.wait_job(job_id, "error")
        state = self.fake.state_file(self.fake.form(0)["md"]["text"])
        old = time.time() - 49 * 3600
        os.utime(state, (old, old))
        self.wait_job(self.submit(self.film("0-1", "1-2.5"))["id"], "done")
        self.assertFalse(state.exists())
        self.resume(job_id)
        self.assertEqual(self.blocks(self.wait_job(job_id, "done")), [1, 2])

    def test_wrong_state_for_resume(self) -> None:
        job_id = self.submit(self.t2v())["id"]
        self.wait_job(job_id, "done")
        self.assertEqual(self.http.post(f"/api/jobs/{job_id}/resume").code, "wrong_state")

    def test_blocks_finished_while_our_server_was_down(self) -> None:
        self.fake.script({"do": "hang", "block": 1})
        job_id = self.submit(self.film("0-1", "1-2", "2-3"))["id"]
        self.wait_job(job_id, "running")
        self.crash()
        self.fake.release()
        wait(lambda: self.fake.idle and len(self.fake.runs) == 3, what="the chain ran alone")
        self.open()
        job = self.wait_job(job_id, "done")
        self.assertEqual(sorted(self.blocks(job)), [1, 2, 3])
        self.assertEqual((len(self.fake.graphs), job["film"]["state"]), (1, "done"))

    def test_websocket_down_for_a_whole_block(self) -> None:
        self.fake.script({"do": "drop_ws", "block": 1})
        job = self.wait_job(self.submit(self.film("0-1", "1-2", "2-3"))["id"])
        self.assertEqual((job["state"], self.blocks(job)), ("done", [1, 2, 3]))

    def test_older_comfyui_without_the_jobs_route(self) -> None:
        self.fake.jobs_route = False
        self.fake.script({"do": "drop_ws", "block": 1})
        job_id = self.submit(self.film("0-1", "1-2"))["id"]
        self.assertEqual(self.blocks(self.wait_job(job_id)), [1, 2])
        self.fake.script("hang")
        job_id = self.submit(self.t2v())["id"]
        self.wait_job(job_id, "running")
        self.http.post(f"/api/jobs/{job_id}/cancel")
        self.assertEqual(self.wait_job(job_id)["state"], "canceled")

    def test_passthrough_and_mixed_sizes_are_joined_by_us(self) -> None:
        cards = {"image:1": self.picture(), "video:1": self.video(120, audio="steps")}
        out = {"range": "1-2", "keys": ["@passthrough"], "prompt": ""}
        draft = self.film("0-1", out, "2-3", cards=cards, form={"mode": "replace", "audio": "forced"})
        job = self.film_done(self.wait_job(self.submit(draft)["id"], "done")["id"])
        self.assertEqual((job["film"]["state"], job["film"]["by"]), ("done", "own"), job["film"])
        self.assertFalse(self.fake.form()["md"]["merge"])
        info = media.probe(self.fake.output / job["film"]["file"]["path"])
        self.assertEqual((info["w"], info["h"], info["audio"]), (64, 36, True), "the size of the first generated block")
        self.assertAlmostEqual(info["frames"], 72, delta=1)

    def test_join_again_by_hand(self) -> None:
        job = self.wait_job(self.submit(self.film("0-1", "1-2", film={"join": "none"}))["id"], "done")
        self.assertEqual(job["film"]["state"], "none")
        reply = self.http.post(f"/api/jobs/{job['id']}/join", {"sound": "keep"})
        self.assertEqual(reply.status, 202, reply)
        self.assertEqual(reply.json["task"]["kind"], "film")
        self.assertEqual(self.film_done(job["id"])["film"]["state"], "done")


@needs_ffmpeg
class SourceSound(FilmCase):
    def test_hold_and_crossfade_keep_the_place(self) -> None:
        """Every second of the source has its own tone, so the film's sound tells where it was cut."""
        cards = {"image:1": self.picture(), "video:1": self.video(240, audio="steps", trim=[1.0, 0])}
        fade = {"range": "3-5", "keys": ["@pictures 1", "@transition crossfade frames=12"]}
        draft = self.film("0-3", fade, "6-8", header="@aspect 16:9\n@hold 1", cards=cards,
                          form={"mode": "replace", "audio": "forced"}, film={"join": "own", "sound": "source"})
        self.fake.clip_sound = "tone"                       # 1 kHz: must not be heard in the film
        job = self.film_done(self.wait_job(self.submit(draft)["id"], "done")["id"])
        self.assertEqual(job["film"]["state"], "done", job["film"])
        frames = [r["frames"] for r in job["results"]]
        self.assertEqual(frames, [60, 60, 48], "block 1 holds 12 frames back, block 2 starts 12 earlier")
        path = self.fake.output / job["film"]["file"]["path"]
        self.assertAlmostEqual(media.probe(path)["seconds"], 7.0, delta=0.1)
        # film time -> source second: minus the hold of 1 s, plus the trim start of 1 s; block 3 starts at 6 s
        self.assertEqual(media.tone_at(path, 0.3), 0.0, "the held first frame is silent")
        for at, second in ((1.3, 1), (2.3, 2), (3.3, 3), (4.3, 4), (5.3, 6), (6.3, 7)):
            self.assertAlmostEqual(media.tone_at(path, at), media.step_hz(second), delta=25, msg=f"at {at} s")

    def painted(self, **more) -> dict:
        return {"mode": "replace", "audio": "forced", "prompt": "换掉衣服", "inpaint": {"on": True, "mask": "image:2"}, **more}

    def test_inpaint_keeps_the_sound_of_the_canvas(self) -> None:
        cards = {"image:1": self.picture(), "image:2": self.picture(2), "video:1": self.video(120, audio="steps", trim=[1.0, 4.0])}
        for save in (True, False):
            draft = self.draft("replace", cards=cards, form=self.painted(output={"save": save}))
            draft["seed"]["value"] = 7 + save
            job = self.wait_job(self.submit(draft)["id"], "done")
            self.assertEqual(self.fake.form()["audio"], "none")
            result = job["results"][0]
            path = self.app.media.resolve(result["video"])
            made = media.probe(path)
            self.assertEqual(made["frames"], result["frames"], "the picture is copied as it is")
            self.assertAlmostEqual(made["seconds"], result["frames"] / 24, delta=0.06)
            for at, second in ((0.3, 1), (1.3, 2), (2.3, 3)):
                self.assertAlmostEqual(media.tone_at(path, at), media.step_hz(second), delta=25, msg=f"at {at} s")
            self.assertEqual(result["bytes"], path.stat().st_size)
            self.assertFalse(list(path.parent.glob("*.part.mp4")))

    def test_inpainted_film_keeps_the_sound_in_every_block(self) -> None:
        cards = {"image:1": self.picture(), "image:2": self.picture(2), "video:1": self.video(240, audio="steps")}
        both = [{"range": r, "keys": ["@pictures 1 2"]} for r in ("0-2", "4-6")]
        draft = self.film(*both, header="@aspect 16:9", cards=cards, form=self.painted(), film={"join": "own", "sound": "keep"})
        job = self.film_done(self.wait_job(self.submit(draft)["id"], "done")["id"])
        self.assertEqual(job["film"]["state"], "done", job["film"])
        for result, second in zip(job["results"], (1, 5)):
            self.assertAlmostEqual(media.tone_at(self.app.media.resolve(result["video"]), 1.3), media.step_hz(second), delta=25)

    def test_behind_the_end_is_silence_of_the_right_length(self) -> None:
        cards = {"image:1": self.picture(), "video:1": self.video(72, audio="steps")}
        draft = self.film("0-2", "2-4", cards=cards, form={"mode": "replace", "audio": "forced"},
                          film={"join": "own", "sound": "source"})
        job = self.film_done(self.wait_job(self.submit(draft)["id"], "done")["id"])
        path = self.fake.output / job["film"]["file"]["path"]
        self.assertAlmostEqual(media.probe(path)["seconds"], 4.0, delta=0.1)
        self.assertAlmostEqual(media.tone_at(path, 2.3), media.step_hz(2), delta=25)
        self.assertEqual(media.tone_at(path, 3.4), 0.0)


@needs_ffmpeg
class CrossfadePicks(FilmCase):
    def test_no_crossfade_when_the_block_before_was_not_run(self) -> None:
        fade = {"range": "2-4", "keys": ["@pictures 1", "@transition crossfade frames=12"]}
        job = self.wait_job(self.submit(self.film("0-1", "1-2", fade, film={"picks": [1, 3], "join": "own"}))["id"], "done")
        self.assertEqual([r["frames"] for r in job["results"]], [24, 48])
        job = self.film_done(job["id"])
        self.assertEqual(media.probe(self.fake.output / job["film"]["file"]["path"])["frames"], 72)


def pack_zip(shots: list[dict], *, script_id: str = "feihou-shotlist", static: bool = True, extra: str = "") -> bytes:
    """A production pack as the FeiHou skills write it (own minimal page)."""
    data = {"shots": shots, "aspect_ratio": "9:16", "fps": 24}
    body = f'<script type="application/json" id="{script_id}">{json.dumps(data, ensure_ascii=False)}</script>' if static \
        else '<article class="unit"></article>'
    html = f'<html><head><meta name="feihou-pack-page" content="shotlist"></head><body>{body}{extra}</body></html>'
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("shotlist.html", html)
        archive.writestr("img/hero.png", media.png())
        archive.writestr("notes.txt", "x")
    return out.getvalue()


def shots(n: int = 3, transition: str = "接续") -> list[dict]:
    out, start = [], 0.0
    for i in range(1, n + 1):
        out.append({"id": f"S{i}", "title": f"鏡頭{i}", "seconds": 1.0, "prompt_zh": f"第{i}镜 <Picture 1> 走路",
                    "refs": ["hero"], "transition": transition,
                    "range": f"00:{int(start):02}:000–00:{int(start) + 1:02}:000"})
        start += 1
    return out


@needs_ffmpeg
class Packs(FilmCase):
    needs = FilmCase.needs + ("packs",)

    def upload(self, data: bytes | None = None, name: str = "mv.zip") -> dict:
        reply = self.http.call("POST", f"/api/packs?name={name}", raw=data or pack_zip(shots()))
        self.assertEqual(reply.status, 201, reply)
        return reply.json

    def pack(self, pack: dict, **more) -> dict:
        return self.draft("pack", pack={"id": pack["id"], "lang": "zh", "transitions": more.pop("transitions", {})}, **more)

    def test_upload_and_list(self) -> None:
        pack = self.upload()
        self.assertEqual((pack["name"].removesuffix(".zip"), pack["kind"], pack["needs_browser"], len(pack["shots"])),
                         ("mv", "zip", False, 3))
        self.assertEqual(pack["aspect_ratio"], "9:16")
        listed = self.http.get("/api/packs").json["packs"][0]
        self.assertEqual((listed["count"], "shots" in listed), (3, False))
        media_file = pack["shots"][0]["media"][0]["file"]
        self.assertEqual(self.http.get(f"/api/packs/{pack['id']}/media?file={media_file}").data[:4], b"\x89PNG")
        for bad in ("notes.txt", "../config.json", "shotlist.html", ""):
            self.assertEqual(self.http.get(f"/api/packs/{pack['id']}/media?file={bad}").status, 404, bad)
        source = pack["source"]
        self.assertEqual(self.http.delete(f"/api/packs/{pack['id']}").status, 200)
        self.assertEqual(self.http.get("/api/packs").json["packs"], [])
        self.assertTrue(source)

    def test_run(self) -> None:
        pack = self.upload()
        job = self.film_done(self.wait_job(self.submit(self.pack(pack))["id"], "done")["id"])
        self.assertEqual((job["kind"], self.blocks(job)), ("pack", [1, 2, 3]))
        self.assertEqual(len(self.fake.graphs), 3, "one prompt per shot, sent by us")
        for n, body in enumerate(self.fake.graphs, 1):
            loader = next(v for v in body["prompt"].values() if v["class_type"].endswith("PackLoader"))["inputs"]
            self.assertEqual({k: loader[k] for k in ("start", "shot_index", "use_pack", "continue_video", "continuation",
                                                     "context_frames", "prompt_language", "shotlist_file", "audio_file")},
                             {"start": "手动设置", "shot_index": str(n), "use_pack": True, "continue_video": "自动",
                              "continuation": "硬切", "context_frames": "自动", "prompt_language": "zh",
                              "shotlist_file": "", "audio_file": ""})
            self.assertEqual(body["prompt"]["2"]["inputs"]["production_shot"][1], 0)
        form = self.fake.form(0)
        self.assertEqual((form["mode"], form["auto_fill"], form["output"]["save"], form["ratio"]),
                         ("multi", False, True, "9:16"))
        self.assertTrue(self.fake.runs[1]["shot"]["tail_used"])
        self.assertEqual((job["film"]["state"], job["film"]["by"]), ("done", "own"))
        self.assertEqual(media.probe(self.fake.output / job["film"]["file"]["path"])["frames"], 72,
                         "every shot cut to its second (F121)")

    def test_picks_after_an_aborted_job_on_the_same_pack(self) -> None:
        pack = self.upload()
        self.fake.script({"do": "hang", "block": 2})
        first = self.submit(self.pack(pack))["id"]
        wait(lambda: self.ran(first) == [1, 2], what="shot 2 runs")
        self.http.post(f"/api/jobs/{first}/cancel")
        self.wait_job(first, "canceled")
        job = self.film_done(self.wait_job(self.submit(self.pack(pack, film={"picks": [1, 3]}))["id"], "done")["id"])
        self.assertEqual(self.ran(job["id"]), [1, 3])
        self.assertEqual(self.blocks(job), [1, 3])
        self.assertIn("pack_cut_forced", [i["code"] for i in job["check"]["issues"]])
        last = self.fake.runs[-1]["shot"]
        self.assertEqual((last["transition"], last["tail_missing"]), ("硬切", False), "3 must not use an old tail")
        self.assertEqual(media.probe(self.fake.output / job["film"]["file"]["path"])["frames"], 48)

    def test_resume_a_pack(self) -> None:
        pack = self.upload()
        self.fake.script({"do": "error", "block": 2})
        job_id = self.submit(self.pack(pack))["id"]
        self.assertEqual(self.wait_job(job_id, "error")["next"], 2)
        self.assertEqual(self.resume(job_id)["warnings"], [])
        job = self.wait_job(job_id, "done")
        self.assertEqual((self.ran(job_id), self.blocks(job)), ([1, 2, 2, 3], [1, 2, 3]))
        self.assertTrue(self.fake.runs[2]["shot"]["tail_used"])

    def test_resume_after_another_job_ran_the_same_pack(self) -> None:
        pack = self.upload()
        self.fake.script({"do": "error", "block": 2})
        job_id = self.submit(self.pack(pack))["id"]
        self.wait_job(job_id, "error")
        self.wait_job(self.submit(self.pack(pack, seed={"mode": "fixed", "value": 7}))["id"], "done")
        self.assertTrue(self.resume(job_id)["warnings"], "the tail of shot 1 is somebody else's now")
        self.wait_job(job_id, "done")
        retried = [r for r in self.fake.runs if r["workflow"] == job_id][-2]
        self.assertEqual((retried["block"], retried["shot"]["transition"]), (2, "硬切"))

    def test_resume_after_a_deleted_job_ran_the_same_pack(self) -> None:
        pack = self.upload()
        self.fake.script({"do": "error", "block": 2})
        job_id = self.submit(self.pack(pack))["id"]
        self.wait_job(job_id, "error")
        other = self.submit(self.pack(pack, seed={"mode": "fixed", "value": 7}))["id"]
        self.film_done(self.wait_job(other, "done")["id"])
        self.assertEqual(self.http.post("/api/history/delete", {"ids": [other]}).status, 200)
        self.assertTrue(self.resume(job_id)["warnings"], "the tail of shot 1 is still somebody else's")
        self.wait_job(job_id, "done")
        retried = [r for r in self.fake.runs if r["workflow"] == job_id][-2]
        self.assertEqual((retried["block"], retried["shot"]["transition"]), (2, "硬切"))

    def test_transitions_and_trigger_words(self) -> None:
        pack = self.upload()
        loras = [{"on": True, "lora": self.fake.loras[3], "strength": 1}]
        rev = self.http.get("/api/settings").json["rev"]
        self.http.patch("/api/settings", {"base_rev": rev, "delete": [], "set": {
            "lora_must": {"loras": [], "words": "triggerword"}}})
        self.wait_job(self.submit(self.pack(pack, transitions={"S2": "硬切"}, loras=loras))["id"], "done")
        self.assertEqual([r["shot"]["transition"] for r in self.fake.runs][1:], ["硬切", "接续"])
        for run in self.fake.runs:
            self.assertEqual(run["shot"]["prompt"].count("triggerword"), 1)

    def test_page_only_pack(self) -> None:
        pack = self.upload(pack_zip([], static=False, extra="<script>top.evil=1</script>"))
        self.assertTrue(pack["needs_browser"])
        page = self.http.get(f"/api/packs/{pack['id']}/page")
        policy = page.headers["content-security-policy"]
        self.assertIn("sandbox allow-scripts", policy)
        self.assertNotIn("allow-same-origin", policy)
        self.assertIn("default-src 'none'", policy)
        self.assertIn(b"h3tela-pack", page.data)
        for bad in ([{"id": 5}], "x", [{**shots(1)[0], "seconds": "viel"}], shots(1) * 1001):
            reply = self.http.post(f"/api/packs/{pack['id']}/shots", {"shots": bad, "aspect_ratio": "16:9"})
            self.assertIn(reply.status, (200, 400, 409, 422))
            if reply.status == 200:
                self.assertTrue(reply.json["errors"] or not reply.json["shots"], "kept, but marked as wrong")
        pack = self.upload(pack_zip([], static=False, extra="<!-- 2 -->"), "b.zip")
        reply = self.http.post(f"/api/packs/{pack['id']}/shots", {"shots": shots(2), "aspect_ratio": "16:9"})
        self.assertEqual((reply.status, len(reply.json["shots"])), (200, 2), reply)

    def test_bad_zip_and_folders(self) -> None:
        self.assertIn(self.http.call("POST", "/api/packs?name=x.zip", raw=b"no zip").status, (400, 415, 422))
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as archive:
            archive.writestr("../../evil.html", "<html></html>")
            archive.writestr("a.html", "<html></html>")
        self.http.call("POST", "/api/packs?name=evil.zip", raw=out.getvalue())
        self.assertFalse([p for p in self.tmp.rglob("evil.html")])
        folder = self.tmp / "packs" / "one"
        media.write(folder / "shotlist.html", zipfile.ZipFile(io.BytesIO(pack_zip(shots(2)))).read("shotlist.html"))
        media.write(folder / "img" / "hero.png", media.png())
        reply = self.http.post("/api/packs/folder", {"path": str(folder)})
        self.assertIn(reply.status, (400, 403), "outside pack_roots")
        self.http.patch("/api/config", {"set": {"pack_roots": [str(folder.parent)]}})
        reply = self.http.post("/api/packs/folder", {"path": str(folder)})
        self.assertEqual((reply.status, len(reply.json["shots"])), (201, 2), reply)

    def test_a_folder_changed_on_disk_is_not_rendered_unseen(self) -> None:
        def page(rows: list[dict]) -> None:
            media.write(folder / "shotlist.html", zipfile.ZipFile(io.BytesIO(pack_zip(rows))).read("shotlist.html"))

        folder = self.tmp / "packs" / "changed"
        page(shots(2))
        media.write(folder / "img" / "hero.png", media.png())
        self.http.patch("/api/config", {"set": {"pack_roots": [str(folder.parent)]}})
        pack = self.http.post("/api/packs/folder", {"path": str(folder)}).json
        self.fake.script({"do": "error", "block": 2})
        old = self.submit(self.pack(pack))["id"]
        self.wait_job(old, "error")
        ran = len(self.fake.runs)
        page([{**shots(1)[0], "id": "S0"}, *shots(2)])
        job = self.wait_job(self.submit(self.pack(pack, film={"picks": [2]}))["id"], "error")
        self.assertIn("網頁改過了", job["error"]["title"], job["error"])
        self.assertEqual(len(self.http.get(f"/api/packs/{pack['id']}").json["shots"]), 3, "the page shows the new shots")
        self.resume(old)                                    # read again meanwhile, but its numbers mean the old shots
        self.assertIn("網頁改過了", self.wait_job(old, "error")["error"]["title"])
        self.assertEqual(len(self.fake.runs), ran)
        self.wait_job(self.submit(self.pack(pack, film={"picks": [2]}))["id"], "done")
