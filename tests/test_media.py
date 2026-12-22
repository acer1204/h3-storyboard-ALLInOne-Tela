"""Files, video tools, tasks, trash, cleanup, RefMod (B4)."""
from __future__ import annotations

import os
import struct
import subprocess
import threading
import time
from pathlib import Path
from unittest import mock

from . import media
from .base import AppCase, SharedCase, module, needs_ffmpeg, wait
from .parallel import load_tests

INFO_KEYS = {"kind", "ext", "size", "w", "h", "duration", "fps", "frames", "has_audio", "ratio"}
TASK_KEYS = {"id", "kind", "title", "ref", "created", "state", "done", "result", "error"}
SVG = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'


class FileCase(AppCase):
    needs = ("assets", "media", "tasks", "trash")
    comfy = False

    @property
    def out(self) -> Path:
        return self.tmp / "output"

    def put(self, name: str, data: bytes) -> dict:
        media.write(self.out / name, data)
        return {"src": "output", "path": name}

    def upload(self, data: bytes, name: str, status: int = 201) -> dict:
        reply = self.http.call("POST", f"/api/assets?name={name}", raw=data)
        self.assertEqual(reply.status, status, reply)
        return reply.json

    def url(self, ref: dict, kind: str = "files") -> str:
        return f"/api/{kind}/{ref['src']}/{ref['path']}"

    def task(self, reply, status: int = 202) -> dict:
        self.assertEqual(reply.status, status, reply)
        task_id = reply.json["task"]["id"]
        self.assertTrue(TASK_KEYS <= set(reply.json["task"]))
        return wait(lambda: (t := self.http.get(f"/api/tasks/{task_id}").json)["state"] in ("done", "error", "canceled")
                    and t, what="task")

    def trash_ids(self) -> list[str]:
        return [e["id"] for e in self.http.get("/api/trash").json["entries"]]


@needs_ffmpeg
class Assets(FileCase):
    def test_upload_and_dedupe(self) -> None:
        data = media.png(120, 80)
        first = self.upload(data, "貓 照片.png")
        self.assertEqual(set(first), {"id", "file", "info", "names", "created", "used"})
        self.assertEqual(first["file"], {"src": "asset", "path": first["id"] + ".png"})
        self.assertEqual(set(first["info"]), INFO_KEYS)
        self.assertEqual((first["info"]["w"], first["info"]["h"], first["info"]["ratio"], first["info"]["fps"]),
                         (120, 80, "4:3", 0))
        again = self.upload(data, "b.png", 200)
        self.assertEqual((again["id"], again["names"]), (first["id"], ["貓 照片.png", "b.png"]))
        reply = self.http.get(self.url(first["file"]))
        self.assertEqual((reply.data, reply.headers["content-type"]), (data, "image/png"))
        self.assertIn("immutable", reply.headers["cache-control"])
        self.assertIn("sandbox", reply.headers["content-security-policy"])

    def test_clip_and_sound_info(self) -> None:
        info = self.upload(media.clip(73, 96, 54), "a.mp4")["info"]
        self.assertEqual((info["kind"], info["w"], info["h"], info["fps"], info["frames"], info["has_audio"], info["ratio"]),
                         ("video", 96, 54, 24.0, 73, True, "16:9"))
        self.assertAlmostEqual(info["duration"], 73 / 24, delta=0.06)
        info = self.upload(media.wav(), "a.wav")["info"]
        self.assertEqual((info["kind"], info["w"], info["ratio"], info["has_audio"]), ("audio", 0, "", True))

    def test_turned_photo(self) -> None:
        """A phone notes the turn in EXIF; Info must give the size the picture is shown and sent with."""
        path = self.tmp / "p.jpg"
        subprocess.run([media.FFMPEG, "-v", "error", "-f", "lavfi", "-i", "testsrc=s=160x90", "-frames:v", "1", str(path)],
                       check=True, stdin=subprocess.DEVNULL, timeout=60, **media.NO_WINDOW)
        data = path.read_bytes()
        exif = b"Exif\0\0II*\0\x08\0\0\0" + struct.pack("<HHHIIi", 1, 0x112, 3, 1, 6, 0)
        turned = self.upload(data[:2] + b"\xff\xe1" + struct.pack(">H", len(exif) + 2) + exif + data[2:], "turned.jpg")
        thumb = media.write(self.tmp / "t.jpg", self.http.get(self.url(turned["file"], "thumbs") + "?w=160").data)
        shown = module("video").probe(self.app, thumb)
        self.assertEqual(turned["info"]["w"] > turned["info"]["h"], shown["w"] > shown["h"], (turned["info"], shown))

    def test_turned_clip_is_stored_upright(self) -> None:
        """The plugin ignores the turn of a phone clip, so the stored file must not need it."""
        path = media.write(self.tmp / "p.mp4", media.clip(49, 96, 54))
        out = self.tmp / "turned.mov"
        subprocess.run([media.FFMPEG, "-v", "error", "-display_rotation", "90", "-i", str(path), "-c", "copy", str(out)],
                       check=True, stdin=subprocess.DEVNULL, timeout=60, **media.NO_WINDOW)
        data = out.read_bytes()
        asset = self.upload(data, "手機.mov")
        info = asset["info"]
        self.assertEqual((info["w"], info["h"], info["frames"], info["fps"], info["has_audio"]), (54, 96, 49, 24.0, True))
        self.assertTrue(asset["file"]["path"].endswith(".mp4"))
        stored = media.probe(self.app.assets.path(asset["id"]))
        self.assertEqual((stored["w"], stored["h"]), (54, 96), "the coded picture itself")
        self.assertEqual(self.upload(data, "again.mov", 200)["id"], asset["id"])
        self.assertEqual(list((self.tmp / "data" / "tmp").iterdir()), [])

    def test_refused_types(self) -> None:
        for data, name, code in ((b"x", "a.exe", "media_type"), (SVG, "a.svg", "media_type"),
                                 (b"<html>", "a.html", "media_type"), (b"x", "noext", "media_type"),
                                 (b"not a picture", "a.png", "unreadable"), (b"", "a.png", None),
                                 (b"\0\0\0\x18ftypheic" + b"\0" * 64, "a.jpg", "unreadable")):
            reply = self.http.call("POST", f"/api/assets?name={name}", raw=data)
            self.assertIn(reply.status, (400, 415), name)
            if code:
                self.assertEqual(reply.code, code, name)
            if b"heic" in data:
                self.assertIn("HEIC", reply.json["error"]["message"].upper())
        self.assertEqual(self.http.get("/api/assets").json["assets"], [])
        self.assertEqual(list((self.tmp / "data" / "tmp").iterdir()), [], "no .part left")

    def test_content_length_is_needed(self) -> None:
        reply = self.http.call("POST", "/api/assets?name=a.png", raw=b"", headers={"Content-Length": None})
        self.assertEqual((reply.status, reply.code), (411, "length_required"))

    def test_an_aborted_upload_leaves_nothing(self) -> None:
        import socket
        with socket.create_connection(("127.0.0.1", self.http.port)) as sock:
            sock.sendall((f"POST /api/assets?name=a.png HTTP/1.1\r\nHost: 127.0.0.1:{self.http.port}\r\nX-H3Tela: 1\r\n"
                          "Content-Length: 5000\r\n\r\n").encode() + b"x" * 100)
        wait(lambda: not list((self.tmp / "data" / "tmp").iterdir()), what="part file removed")
        self.assertEqual(self.http.get("/api/assets").json["assets"], [])

    def test_from_and_frame(self) -> None:
        ref = self.put("EasyH3_TelaStudio/v.mp4", media.clip(48, 96, 54))
        asset = self.http.post("/api/assets/from", {"file": ref, "name": "v.mp4"})
        self.assertEqual((asset.status, asset.json["file"]["src"]), (200, "asset"), asset)
        for t in (1.0, "last", 999):
            frame = self.http.post("/api/assets/frame", {"file": ref, "t": t})
            self.assertEqual((frame.status, frame.json["info"]["w"], frame.json["info"]["ext"]), (200, 96, "png"), (t, frame))
        self.assertEqual(self.http.post("/api/assets/from", {"file": {"src": "output", "path": "no.mp4"}, "name": "x"}).code,
                         "file_gone")

    def test_uses_and_delete(self) -> None:
        asset = self.upload(media.png(), "a.png")
        draft = self.draft("replace", cards={"image:1": {"file": asset["file"], "name": "a.png", "info": asset["info"]}})
        rev = self.http.get("/api/drafts").json["drafts"]["replace"]["rev"]
        self.assertEqual(self.http.put("/api/drafts/replace", {"base_rev": rev, "draft": draft, "client": "t"}).status, 200)
        uses = self.http.get(f"/api/assets/{asset['id']}/uses").json
        self.assertEqual((uses["drafts"], uses["items"], uses["jobs"]), (["replace"], 0, []))
        row = self.http.get("/api/assets?kind=image").json["assets"][0]
        self.assertEqual((row["id"], row["uses"]), (asset["id"], 1))
        reply = self.http.post("/api/assets/delete", {"ids": [asset["id"]], "with_history": False})
        self.assertEqual(reply.status, 200, reply)
        self.assertEqual(self.http.get(self.url(asset["file"])).status, 404)
        card = self.http.get("/api/drafts").json["drafts"]["replace"]["draft"]["cards"]["image:1"]
        self.assertTrue(card["gone"])
        self.assertEqual(self.http.post("/api/trash/restore", {"ids": self.trash_ids()}).json["failed"], [])
        self.assertEqual(self.http.get(self.url(asset["file"])).status, 200)
        self.assertEqual([a["id"] for a in self.http.get("/api/assets").json["assets"]], [asset["id"]])

    def test_index_is_rebuilt(self) -> None:
        asset = self.upload(media.png(), "a.png")
        self.close()
        (self.tmp / "data" / "assets" / "index.json").write_text("{", encoding="utf-8")
        self.open()
        self.assertEqual(self.http.get(self.url(asset["file"])).status, 200)
        self.assertEqual([a["id"] for a in self.http.get("/api/assets").json["assets"]], [asset["id"]])


@needs_ffmpeg
class Files(FileCase):
    def test_ranges(self) -> None:
        ref = self.put("big.mp4", os.urandom(9 << 20))
        size = 9 << 20
        cases = {"bytes=0-99": (0, 99), "bytes=100-": (100, 100 + (8 << 20) - 1), "bytes=-50": (size - 50, size - 1),
                 f"bytes={size - 5}-{size + 100}": (size - 5, size - 1)}
        for value, (start, end) in cases.items():
            reply = self.http.get(self.url(ref), headers={"Range": value})
            self.assertEqual((reply.status, reply.headers["content-range"], len(reply.data)),
                             (206, f"bytes {start}-{end}/{size}", end - start + 1), value)
        reply = self.http.get(self.url(ref) + "?dl=1&name=我的.mp4", headers={"Range": "bytes=100-"})
        self.assertEqual(len(reply.data), size - 100, "a download needs the rest")
        self.assertIn("attachment", reply.headers["content-disposition"])
        reply = self.http.get(self.url(ref), headers={"Range": f"bytes={size}-"})
        self.assertEqual((reply.status, reply.code), (416, "range"))
        head = self.http.call("HEAD", self.url(ref))
        self.assertEqual((head.status, head.headers["content-length"], head.data), (200, str(size), b""))
        etag = head.headers.get("etag")
        self.assertTrue(etag)
        self.assertEqual(self.http.get(self.url(ref), headers={"If-None-Match": etag}).status, 304)

    def test_only_media_types_and_no_way_out(self) -> None:
        media.write(self.tmp / "secret.png", media.png())
        for name, data in (("a.html", b"<script>1</script>"), ("a.svg", SVG), ("a.json", b"{}"), ("a.mp4.part", b"x")):
            ref = self.put(name, data)
            self.assertEqual(self.http.get(self.url(ref)).status, 404, name)
            self.assertEqual(self.http.get(self.url(ref, "thumbs")).status, 404, name)
        for path in ("output/../secret.png", "output/%2e%2e/secret.png", "output/..%5csecret.png", "output/C:/Windows/win.ini",
                     "output//secret.png", "store/../settings.json", "asset/../../config.json", "nope/a.png", "output/a.png:x",
                     "output/%00.png"):
            reply = self.http.get(f"/api/files/{path}")
            self.assertIn(reply.status, (400, 404), path)
            self.assertNotEqual(reply.data[:4], b"\x89PNG", path)
        self.assertEqual(self.http.get("/api/info/output/no.mp4").code, "file_gone")

    def test_junction_in_output(self) -> None:
        outside = self.tmp / "outside"
        media.write(outside / "a.png", media.png())
        if not junction(self.out / "link", outside):
            self.skipTest("no junctions here")
        self.assertIn(self.http.get("/api/files/output/link/a.png").status, (400, 404))
        self.assertNotIn("link/a.png", [f["path"] for f in self.http.get("/api/media?fresh=1").json["files"]])

    def test_thumbs(self) -> None:
        for ref in (self.put("p.png", media.png(800, 450)), self.put("v.mp4", media.clip(24, 96, 54))):
            reply = self.http.get(self.url(ref, "thumbs") + "?w=320")
            self.assertEqual((reply.status, reply.headers["content-type"], reply.data[:2]), (200, "image/jpeg", b"\xff\xd8"))
        broken = self.put("x.mp4", b"broken")
        reply = self.http.get(self.url(broken, "thumbs") + "?w=320")
        self.assertEqual((reply.status, reply.headers["content-type"]), (200, "image/png"))
        self.assertIn("no-store", reply.headers["cache-control"])

    def test_library_and_trash(self) -> None:
        self.put("EasyH3_TelaStudio/v_00001_.mp4", media.clip(24, 96, 54))
        self.put("page.html", b"x")
        reply = self.http.get("/api/media?fresh=1").json
        self.assertEqual([(f["path"], f["kind"], f["job"]) for f in reply["files"]],
                         [("EasyH3_TelaStudio/v_00001_.mp4", "video", "")])
        self.assertEqual((reply["total"], reply["truncated"]), (1, False))
        self.assertIn(self.http.post("/api/media/delete", {"paths": ["../config.json"]}).status, (400, 404))
        self.assertTrue(self.config_path.exists())
        gone = self.http.post("/api/media/delete", {"paths": ["EasyH3_TelaStudio/v_00001_.mp4"]})
        self.assertEqual(gone.status, 200, gone)
        self.assertFalse((self.out / "EasyH3_TelaStudio" / "v_00001_.mp4").exists())
        self.assertTrue(self.http.post("/api/trash/restore", {"ids": self.trash_ids()}).json["restored"])
        self.assertTrue((self.out / "EasyH3_TelaStudio" / "v_00001_.mp4").exists())
        self.assertEqual(self.http.get("/api/media?fresh=1").json["total"], 1)

    def test_restore_does_not_overwrite(self) -> None:
        ref = self.put("a.mp4", media.clip(24, 96, 54))
        self.http.post("/api/media/delete", {"paths": [ref["path"]]})
        self.put("a.mp4", b"someone else's new file")
        self.http.post("/api/trash/restore", {"ids": self.trash_ids()})
        self.assertEqual((self.out / "a.mp4").read_bytes(), b"someone else's new file")

    def test_restore_when_the_same_file_is_there_again(self) -> None:
        self.put("a.mp4", media.clip(24, 96, 54))
        self.http.post("/api/media/delete", {"paths": ["a.mp4"]})
        entry = self.trash_ids()[0]
        kept = next((self.tmp / "data" / "trash" / entry).glob("0001*"))
        self.put("a.mp4", kept.read_bytes())
        os.chmod(kept, 0o444)                                    # Windows refuses a plain delete of a read-only file
        reply = self.http.post("/api/trash/restore", {"ids": [entry]})
        self.assertEqual((reply.status, reply.json), (200, {"restored": [entry], "failed": []}))
        self.assertNotIn(entry, self.trash_ids())
        self.assertTrue((self.out / "a.mp4").is_file())

    def test_empty_trash(self) -> None:
        self.put("a.mp4", media.clip(24, 96, 54))
        self.http.post("/api/media/delete", {"paths": ["a.mp4"]})
        self.assertEqual(self.http.post("/api/trash/empty", {"all": True}).status, 400, "needs confirm")
        reply = self.http.post("/api/trash/empty", {"all": True, "confirm": True})
        self.assertGreater(reply.json["bytes"], 100)
        self.assertEqual(self.trash_ids(), [])


@needs_ffmpeg
class Video(FileCase):
    def test_strip_scrub_cuts(self) -> None:
        ref = self.upload(media.clip(96, 160, 90, cuts=(2.0,)), "a.mp4")["file"]
        strip = self.http.post("/api/video/strip", {"file": ref, "width": 600})
        self.assertEqual(strip.status, 200, strip)
        self.assertEqual(set(strip.json), {"file", "count", "duration", "w", "h", "fps"})
        scrub = self.http.post("/api/video/scrub", {"file": ref})
        self.assertEqual(set(scrub.json), {"file", "count", "cols", "cell_w", "cell_h", "step", "duration"})
        for reply in (strip, scrub):
            self.assertEqual(self.http.get(self.url(reply.json["file"])).status, 200)
        cuts = self.http.post("/api/video/cuts", {"file": ref})
        task = self.task(cuts)
        self.assertEqual((task["state"], task["ref"]), ("done", f"asset/{ref['path']}"))
        found = [c["t"] for c in task["result"]["cuts"]]
        self.assertEqual(len(found), 1, found)
        self.assertAlmostEqual(found[0], 2.0, delta=0.05)
        cached = self.http.post("/api/video/cuts", {"file": ref})
        self.assertEqual((cached.status, cached.json["cuts"]), (200, task["result"]["cuts"]))

    def test_broken_file(self) -> None:
        ref = self.put("x.mp4", b"broken" * 100)
        for route in ("strip", "scrub"):
            reply = self.http.post(f"/api/video/{route}", {"file": ref, "width": 600})
            self.assertIn(reply.status, (415, 422, 400), reply)
        reply = self.http.post("/api/video/cuts", {"file": ref})
        if reply.status == 202:
            self.assertEqual(self.task(reply)["state"], "error")

    def test_join(self) -> None:
        refs = [self.put("a.mp4", media.clip(24, 96, 54, audio="steps")), self.put("b.mp4", media.clip(24, 64, 64, audio=""))]
        task = self.task(self.http.post("/api/media/join", {"files": refs, "name": "合併", "sound": "keep"}))
        self.assertEqual((task["state"], task["kind"]), ("done", "join"), task)
        out = self.out / task["result"]["file"]["path"]
        self.assertTrue(task["result"]["file"]["path"].startswith("H3StoryboardTela/"))
        info = media.probe(out)
        self.assertEqual((info["w"], info["h"], info["frames"], info["audio"]), (96, 54, 48, True))
        self.assertAlmostEqual(media.tone_at(out, 0.3), media.step_hz(0), delta=25)
        self.assertEqual(media.tone_at(out, 1.4), 0.0)
        self.assertEqual(list(out.parent.glob("*.part")), [])
        silent = self.task(self.http.post("/api/media/join", {"files": refs, "name": "x", "sound": "none"}))
        self.assertFalse(media.probe(self.out / silent["result"]["file"]["path"])["audio"])
        for files in ([], refs[:1], refs * 101):
            self.assertEqual(self.http.post("/api/media/join", {"files": files, "name": "", "sound": "keep"}).status, 400)

    def test_join_cuts_to_seconds_and_places_sound(self) -> None:
        join, clip = module("join"), self.tmp / "c.mp4"
        clip.write_bytes(media.clip(40, 96, 54, audio=""))
        song = self.tmp / "s.mp4"
        song.write_bytes(media.clip(96, 96, 54, audio="steps"))
        out = self.tmp / "out.mp4"
        join.join(self.app, [{"path": clip, "seconds": 1.0, "audio": None, "audio_range": None}] * 2, out)
        self.assertEqual(media.probe(out)["frames"], 48)
        clips = [{"path": clip, "seconds": 1.0, "audio": song, "audio_range": [-0.5, 0.5]},
                 {"path": clip, "seconds": 1.0, "audio": song, "audio_range": [2.0, 3.0]},
                 {"path": clip, "seconds": 1.0, "audio": song, "audio_range": [3.5, 4.5]}]
        join.join(self.app, clips, out)
        self.assertEqual(media.probe(out)["frames"], 72)
        heard = [media.tone_at(out, t, 0.25) for t in (0.1, 0.6, 1.3, 2.1, 2.65)]
        for hz, expected in zip(heard, (0, media.step_hz(0), media.step_hz(2), media.step_hz(3), 0)):
            self.assertAlmostEqual(hz, expected, delta=30, msg=str(heard))

    def test_same_clips_are_copied(self) -> None:
        clip = self.tmp / "c.mp4"
        clip.write_bytes(media.clip(48, 96, 54))
        out = self.tmp / "out.mp4"
        info = module("join").join(self.app, [{"path": clip, "seconds": None, "audio": None, "audio_range": None}] * 3, out)
        self.assertEqual(set(info), INFO_KEYS)
        self.assertEqual(media.probe(out)["frames"], 144)

    def test_copied_film_keeps_sound_and_picture_together(self) -> None:
        clip, out = self.tmp / "c.mp4", self.tmp / "out.mp4"
        clip.write_bytes(media.clip(141, 64, 36))
        clips = [{"path": clip, "seconds": None, "audio": None, "audio_range": None}] * 20
        join = module("join")
        with mock.patch.object(join, "_pictures", side_effect=AssertionError("equal clips are copied")):
            info = join.join(self.app, clips, out)
        self.assertEqual(info["frames"], 141 * 20)
        self.assertAlmostEqual(info["duration"], 141 * 20 / 24, delta=0.03)
        raw = subprocess.run([media.FFMPEG, "-v", "error", "-i", str(out), "-map", "0:a:0", "-f", "s16le", "-ac", "1", "-ar", "8000",
                              "-"], check=True, capture_output=True, stdin=subprocess.DEVNULL, timeout=60, **media.NO_WINDOW).stdout
        self.assertAlmostEqual(len(raw) / 16000, 141 * 20 / 24, delta=0.05, msg="played sound against pictures")

    def test_two_joins_of_one_name_make_two_films(self) -> None:
        refs = [self.put("a.mp4", media.clip(24, 96, 54)), self.put("b.mp4", media.clip(48, 96, 54))]
        with mock.patch.object(module("join").time, "strftime", return_value="20260101_000000"):
            replies = [self.http.post("/api/media/join", {"files": [ref, ref], "name": "x", "sound": "keep"}) for ref in refs]
            results = [self.task(reply)["result"] for reply in replies]
        self.assertEqual(len({r["file"]["path"] for r in results}), 2, results)
        for result, frames in zip(results, (48, 96)):
            self.assertEqual(media.probe(self.out / result["file"]["path"])["frames"], frames)
        self.assertEqual(list((self.out / "H3StoryboardTela").glob("*.part")), [])

    def test_cancelled_join_leaves_nothing(self) -> None:
        clip = self.tmp / "c.mp4"
        clip.write_bytes(media.clip(240, 640, 360))
        out = self.tmp / "sub" / "out.mp4"
        out.parent.mkdir()
        with self.assertRaises(module("errors").Cancelled):
            module("join").join(self.app, [{"path": clip, "seconds": 5.0, "audio": None, "audio_range": None}] * 20, out,
                                cancelled=lambda: True)
        self.assertEqual(list(out.parent.iterdir()), [])

    def test_video_functions(self) -> None:
        video, path = module("video"), self.tmp / "v.mp4"
        path.write_bytes(media.clip(96, 160, 90, cuts=(1.25, 2.5)))
        self.assertEqual([round(c["t"], 2) for c in video.cuts(self.app, path)], [1.25, 2.5])
        self.assertEqual([round(c["t"], 2) for c in video.cuts(self.app, path, start=2.0, end=3.0)], [2.5], "absolute seconds")
        self.assertEqual(video.frame(self.app, path, 1.0, 100)[:2], b"\xff\xd8")
        self.assertEqual(video.last_frame(self.app, path)[:4], b"\x89PNG")
        self.assertEqual(video.sheet(self.app, path, [0, 1, 2, 3], cuts=[1.25], suspects=[2.5])[:2], b"\xff\xd8")
        self.assertEqual(set(video.tone(self.app, path, 1.0)), {"t", "median", "dark", "mid", "bright"})
        points = video.still_points(self.app, path, 0.0, 4.0, 2)
        self.assertEqual(len(points), 1)
        self.assertTrue(0 < points[0] < 4)

    def test_library_event_does_not_wait_for_long_tasks(self) -> None:
        go, told = threading.Event(), threading.Event()
        self.addCleanup(go.set)
        self.app.bus.subscribe("media", lambda data: told.set())
        for key in "ab":
            self.app.tasks.run("cuts", key, lambda ctx: (go.wait(20), {})[1], key=key)
        self.app.bus.publish("result", {}, "x")
        self.assertTrue(told.wait(5), "both workers are busy")

    def test_tasks_can_be_cancelled(self) -> None:
        cancelled = []

        def work(ctx) -> dict:
            while not ctx.cancelled():
                ctx.progress(0.5)
                time.sleep(0.01)
            cancelled.append(1)
            raise module("errors").Cancelled()

        task = self.app.tasks.run("join", "t", work, key="k")
        self.assertEqual(self.app.tasks.run("join", "t", work, key="k")["id"], task["id"], "same key = same task")
        wait(lambda: self.http.get(f"/api/tasks/{task['id']}").json["done"] == 0.5, what="progress")
        self.assertEqual(self.app.tasks.active(), 1)
        self.assertEqual(self.http.post(f"/api/tasks/{task['id']}/cancel").status, 200)
        wait(lambda: self.http.get(f"/api/tasks/{task['id']}").json["state"] == "canceled", what="canceled")
        self.assertTrue(cancelled)

        def broken(ctx) -> dict:
            raise ValueError(r"C:\Users\someone\x")

        failed = self.app.tasks.run("cuts", "t", broken)
        end = wait(lambda: (t := self.app.tasks.get(failed["id"]))["state"] == "error" and t, what="error")
        self.assertEqual(set(end["error"]), {"code", "message"})


@needs_ffmpeg
class DiskFull(FileCase):
    config = {"min_free_gb": 10}

    def test_507(self) -> None:
        import shutil
        usage = shutil.disk_usage(self.tmp)._replace(free=10 * (1 << 30) + 1000)
        with mock.patch("shutil.disk_usage", return_value=usage):
            reply = self.http.call("POST", "/api/assets?name=a.png", raw=media.png(400, 400) + b"\0" * 2000)
            self.assertEqual((reply.status, reply.code), (507, "disk_full"), reply)
            self.assertEqual(set(reply.json["error"]["details"]), {"need", "free"})
            self.assertEqual(self.http.get("/api/about").status, 200)
        self.assertEqual(self.http.get("/api/assets").json["assets"], [])
        with mock.patch("shutil.disk_usage", return_value=usage._replace(free=1000)):
            refs = [self.put(f"{n}.mp4", media.clip(24, 96, 54, tag=str(n))) for n in range(2)]
            reply = self.http.post("/api/media/join", {"files": refs, "name": "x", "sound": "keep"})
            if reply.status == 202:
                self.assertEqual(self.task(reply)["error"]["code"], "disk_full")
            else:
                self.assertEqual((reply.status, reply.code), (507, "disk_full"))
        self.assertFalse(list(self.out.rglob("*.part")))


@needs_ffmpeg
class Cleanup(FileCase):
    def places(self) -> dict[str, dict]:
        reply = self.http.get("/api/cleanup")
        self.assertEqual(reply.status, 200, reply)
        return {p["id"]: p for p in reply.json["places"]}

    def test_only_what_it_says(self) -> None:
        ref = self.upload(media.png(), "a.png")["file"]
        self.http.get(self.url(ref, "thumbs") + "?w=320")
        models = self.tmp / "models"
        media.write(models / "vae" / "vae.safetensors", b"the owner's real model")
        linked = [p for p in (self.tmp / "data" / "cache" / "vae", self.tmp / "data" / "cache" / "thumbs" / "vae",
                              self.tmp / "data" / "tmp" / "vae") if junction(p, models / "vae")]
        places = self.places()
        self.assertTrue(places)
        self.assertEqual(self.http.post("/api/cleanup", {"id": next(iter(places))}).status, 400, "needs confirm")
        for place in places:
            reply = self.http.post("/api/cleanup", {"id": place, "confirm": True})
            self.assertEqual(reply.status, 200, reply)
        self.assertTrue((models / "vae" / "vae.safetensors").is_file(), f"through {linked}")
        self.assertEqual(self.http.get(self.url(ref)).status, 200, "assets stay")
        self.assertFalse(list((self.tmp / "data" / "cache" / "thumbs").rglob("*.jpg")))
        self.close()
        self.open()
        self.assertTrue((models / "vae" / "vae.safetensors").is_file(), "start empties tmp/, not the linked folder")
        self.assertIn(self.http.post("/api/cleanup", {"id": "../..", "confirm": True}).status, (400, 404))


@needs_ffmpeg
class TrashJunction(FileCase):
    def test_empty_does_not_follow_links(self) -> None:
        models = self.tmp / "models"
        media.write(models / "m.safetensors", b"model")
        media.write(self.out / "a.mp4", media.clip(24, 96, 54))
        self.http.post("/api/media/delete", {"paths": ["a.mp4"]})
        folder = self.tmp / "data" / "trash" / self.trash_ids()[0]
        if not junction(folder / "link", models):
            self.skipTest("no junctions here")
        self.http.post("/api/trash/empty", {"all": True, "confirm": True})
        self.assertTrue((models / "m.safetensors").is_file())


@needs_ffmpeg
class BusyFiles(AppCase):
    needs = ("assets", "media", "jobs", "comfy", "catalog")

    def test_active_job_protects_its_media_and_blocks_cleanup(self) -> None:
        card = self.picture()
        foreign = self.fake.add_foreign()
        job_id = self.submit(self.draft("fl", cards={"image:1": card}))["id"]
        asset_id = card["file"]["path"].split(".")[0]
        reply = self.http.post("/api/assets/delete", {"ids": [asset_id], "with_history": False})
        self.assertEqual((reply.status, reply.code), (409, "busy"), reply)
        cleanup = self.http.get("/api/cleanup")
        self.assertTrue(cleanup.json["busy"], cleanup)
        reply = self.http.post("/api/cleanup", {"id": cleanup.json["places"][0]["id"], "confirm": True})
        self.assertEqual((reply.status, reply.code), (409, "busy"), reply)
        self.fake.remove_foreign(foreign)
        self.wait_job(job_id, "done")
        self.assertEqual(len(self.http.get(f"/api/assets/{asset_id}/uses").json["jobs"]), 1)
        self.assertEqual(self.http.get("/api/media?fresh=1").json["files"][0]["job"], job_id)

    def test_no_cleanup_while_the_queue_is_unknown(self) -> None:
        block = media.write(Path(self.app.cfg.media_root) / "EasyH3_TelaStudio" / "films" / "k" / "block_001.mp4", b"x")
        error = module("errors").ApiError(504, "comfy_timeout", "x")
        with mock.patch.object(self.app.comfy, "queue", side_effect=error):
            reply = self.http.post("/api/cleanup", {"id": "films", "confirm": True})
        self.assertEqual((reply.status, reply.code), (409, "busy"), reply)
        self.assertTrue(block.is_file())

    def test_refmod_input_checks(self) -> None:
        """The run itself needs tela.exe; its refusals do not."""
        card = self.picture()
        for body in ({"file": card["file"], "name": "../x"}, {"file": card["file"], "name": "中文"},
                     {"file": card["file"], "name": ""}, {"file": {"src": "output", "path": "no.png"}, "name": "ok"},
                     {"file": card["file"], "name": "ok", "size": "7mp"}):
            reply = self.http.post("/api/refmod", {"label": "", "size": "1.0mp", **body})
            self.assertIn(reply.status, (400, 404, 415, 422), (body, reply))
        reply = self.http.post("/api/refmod", {"file": card["file"], "name": "ok\n", "label": "", "size": "1.0mp"})
        self.assertEqual((reply.status, reply.code), (400, "bad_field"), reply)
        self.assertFalse((self.tmp / "data" / "refmod_models").exists())


def junction(link: Path, target: Path) -> bool:
    """Makes a junction (needs no admin right); False when that does not work here."""
    if os.name != "nt":
        return False
    link.parent.mkdir(parents=True, exist_ok=True)
    done = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True,
                          **media.NO_WINDOW)
    return done.returncode == 0
