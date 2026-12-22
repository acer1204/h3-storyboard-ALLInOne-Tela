"""The fakes keep their own promises; everything else leans on them."""
from __future__ import annotations

import json
import socket
import struct
import unittest
import urllib.error
import urllib.request
import uuid

from . import media
from .base import md_text, wait
from .fake_comfy import FakeComfy, parse_md
from .fake_llm import Answer, FakeLLM, auto, instance, six_sections
from .parallel import load_tests


def post(url: str, body: dict, **headers: str) -> dict:
    request = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json", **headers})
    with urllib.request.urlopen(request, timeout=5) as res:
        data = res.read()
    return json.loads(data) if data else {}


def graph(form: dict, workflow: str = "wf") -> dict:
    form = {"mode": "t2v", "prompt": "x", "seconds": 1, "ratio": "16:9", "audio": "generate", **form}
    return {"prompt": {
        "5": {"class_type": "FeiHouEasyH3TelaModels", "inputs": {
            "checkpoint": "a", "text_encoder": "自动", "vae_encode": "自动", "spark": "开", "vram_budget": "自动",
            "tela_path": ""}},
        "2": {"class_type": "FeiHouEasyH3TelaStudio", "inputs": {
            "studio": json.dumps(form), "seed": 1, "h3_bundle": ["5", 0], "studio_media": "[]"}}},
        "prompt_id": str(uuid.uuid4()), "client_id": "me",
        "extra_data": {"extra_pnginfo": {"workflow": {"id": workflow}}}}


class FakeComfyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.fake = FakeComfy()
        self.fake.start()
        self.addCleanup(self.fake.stop)

    def run_md(self, text: str, start: str = "顺序生成", numbers: str = "1!", **md: object) -> list[dict]:
        before = len(self.fake.runs)
        post(self.fake.url + "/prompt", graph({"mode": "multi", "md": {
            "text": text, "render": "blocks", "start": start, "numbers": numbers, **md}}))
        wait(lambda: self.fake.idle and len(self.fake.runs) > before, what="chain")
        return self.fake.runs[before:]

    def test_single_run_and_cache(self) -> None:
        body = graph({})
        post(self.fake.url + "/prompt", body)
        entry = wait(lambda: self.fake.history.get(body["prompt_id"]), what="history")
        record = entry["outputs"]["2"]["tela_studio"][0]
        self.assertEqual((record["frames"], record["size"], entry["status"]["status_str"]), (39, "64×36", "success"))
        again = {**body, "prompt_id": str(uuid.uuid4())}
        post(self.fake.url + "/prompt", again)
        entry = wait(lambda: self.fake.history.get(again["prompt_id"]), what="history")
        self.assertEqual(entry["outputs"]["2"]["tela_studio"][0]["uid"], record["uid"])
        self.assertIn("2", dict(map(tuple, entry["status"]["messages"]))["execution_cached"]["nodes"])

    def test_chain_state_file_and_resume(self) -> None:
        text = md_text("0-1", "1-2", {"range": "2-3", "keys": ["@continue"]})
        self.fake.script({"do": "error", "block": 2})
        runs = self.run_md(text)
        self.assertEqual([(r["block"], r["state"]) for r in runs], [(1, "done"), (2, "error")])
        self.assertEqual(json.loads(self.fake.state_file(text).read_text(encoding="utf-8"))["block"], 2)
        runs = self.run_md(text, numbers="2")
        self.assertEqual([r["block"] for r in runs], [2, 3])
        self.assertTrue(runs[1]["shot"]["tail_used"])
        self.assertIn("film", runs[1]["record"])
        self.assertFalse(self.fake.state_file(text).exists())

    def test_manual_list_starts_again_without_state(self) -> None:
        text = md_text("0-1", "1-2", "2-3", "3-4")
        self.fake.script({"do": "error", "block": 4})
        self.assertEqual([r["block"] for r in self.run_md(text, "手动设置", "2,4")], [2, 4])
        self.fake.forget_state(text)
        self.assertEqual([r["block"] for r in self.run_md(text, "手动设置", "2,4")], [2, 4])

    def test_successor_copies_create_time(self) -> None:
        self.run_md(md_text("0-1", "1-2"))
        rows = json.loads(urllib.request.urlopen(self.fake.url + "/api/jobs?workflow_id=wf").read())["jobs"]
        self.assertEqual(len(rows), 2)
        self.assertEqual(len({r["create_time"] for r in rows}), 1)

    def test_websocket_and_scripted_answers(self) -> None:
        sock = socket.create_connection(("127.0.0.1", self.fake.port), 5)
        self.addCleanup(sock.close)
        sock.sendall(b"GET /ws?clientId=me HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                     b"Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\n\r\n")
        stream = sock.makefile("rb")
        head = b"".join(iter(stream.readline, b"\r\n"))
        self.assertIn(b"s3pPLMBiTxaQ9kYGzzhZRbK+xOo=", head)
        self.fake.script("node_errors")
        self.assertTrue(post(self.fake.url + "/prompt", graph({}))["node_errors"])
        kinds = []
        while "execution_success" not in kinds:
            first, size = stream.read(2)
            if size == 126:
                size = struct.unpack(">H", stream.read(2))[0]
            data = stream.read(size)
            if first & 15 == 1:
                kinds.append(json.loads(data)["type"])
        self.assertIn("feihou_tela_studio_result", kinds)
        self.assertIn("feihou_tela_studio_preview", kinds)
        self.fake.script("lose")
        with self.assertRaises(OSError):
            post(self.fake.url + "/prompt", graph({"prompt": "y"}))
        wait(lambda: len(self.fake.history) == 2, what="the lost prompt still ran")

    def test_violations(self) -> None:
        with self.assertRaises(urllib.error.HTTPError):
            post(self.fake.url + "/api/feihou_easy_h3/tela/free", {})
        self.assertEqual(len(self.fake.violations), 1)

    def test_md_parser(self) -> None:
        _, blocks = parse_md(md_text("0-5", {"range": "5-10", "keys": ["@transition crossfade frames=12"]}))
        self.assertEqual([(b["start"], b["end"], b["lead"]) for b in blocks], [(0, 120, 0), (120, 240, 12)])


class FakeLLMTests(unittest.TestCase):
    def test_modes(self) -> None:
        llm = FakeLLM(["甲", {"a": 1}, Answer(status=500)], json_schema=False, n_ctx=100).start()
        self.addCleanup(llm.stop)
        url = llm.url + "/v1/chat/completions"
        ask = {"messages": [{"role": "user", "content": "x"}]}
        self.assertEqual(post(url, ask)["choices"][0]["message"]["content"], "甲")
        self.assertEqual(json.loads(post(url, ask)["choices"][0]["message"]["content"]), {"a": 1})
        for body, status in ((ask, 500), ({**ask, "response_format": {"type": "json_object"}}, 400),
                             ({"messages": [{"role": "user", "content": "字" * 500}]}, 400)):
            with self.assertRaises(urllib.error.HTTPError) as caught:
                post(url, body)
            self.assertEqual(caught.exception.code, status)

    def test_auto_writer(self) -> None:
        text = auto({"messages": [{"role": "system", "content": "只输出提示词正文\n可用标签只有：<Picture 2> <Video 1>，加上\n"
                                   "summary 以 [video editing] 开头。<Video 1> 的关系标记写 weak_reference。"}]})
        self.assertIn("<Picture 2>", text)
        self.assertIn("<Video 1>: weak_reference", text)
        self.assertNotIn("<Audio", text)
        self.assertEqual(instance({"type": "object", "properties": {"n": {"type": "array", "items": {"enum": [3]}}}}),
                         {"n": [3]})
        self.assertIn("{{L1}}", six_sections(lines=["{{L1}}"]))


class MediaTests(unittest.TestCase):
    @unittest.skipUnless(media.HAVE_FFMPEG, "ffmpeg is not installed")
    def test_clip(self) -> None:
        path = media.write(media._DIR / "t.mp4", media.clip(48, audio="steps", tag="t"))
        info = media.probe(path)
        self.assertEqual((info["frames"], info["w"], info["audio"]), (48, 64, True))
        self.assertAlmostEqual(media.tone_at(path, 1.3), media.step_hz(1), delta=15)
