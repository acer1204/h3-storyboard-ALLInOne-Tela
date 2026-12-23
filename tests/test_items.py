"""生成清單 and 一鍵全自動 (8.6)."""
from __future__ import annotations

from .base import module, needs_ffmpeg, wait
from .fake_llm import schema_of, three_fields
from .test_prompt import PromptCase
from .parallel import load_tests

ITEM_KEYS = {"id", "rev", "ws", "title", "created", "draft", "state", "findings", "issues", "prompt_job", "jobs", "auto",
             "auto_confirm", "error"}


class ItemCase(PromptCase):
    needs = PromptCase.needs + ("items", "jobs", "gate")

    def items(self, ws: str = "t2v") -> dict[str, dict]:
        return {i["id"]: i for i in self.http.get(f"/api/items?ws={ws}").json["items"]}

    def add(self, *drafts: dict) -> list[str]:
        reply = self.http.post("/api/items", {"drafts": list(drafts)})
        self.assertEqual(reply.status, 201, reply)
        for item in reply.json["items"]:
            self.assertEqual(set(item), ITEM_KEYS)
        return [i["id"] for i in reply.json["items"]]

    def state(self, item_id: str) -> str:
        return self.items()[item_id]["state"]

    def wish(self, n: int, **more) -> dict:
        return self.t2v("", ai={"wish": f"海邊 {n}"}, seed={"mode": "fixed", "value": n}, **more)


@needs_ffmpeg
class Items(ItemCase):
    def test_add_edit_delete_export(self) -> None:
        ids = self.add(self.t2v("eins"), self.t2v("zwei"))
        self.assertEqual(list(self.items()), ids, "newest last")
        item = self.items()[ids[0]]
        self.assertEqual(item["state"], "pending")
        item["draft"]["form"]["prompt"] = "drei"
        body = {"base_rev": item["rev"], "draft": item["draft"], "title": "T"}
        reply = self.http.put(f"/api/items/{ids[0]}", body)
        self.assertEqual((reply.status, reply.json["title"]), (200, "T"), reply)
        reply = self.http.put(f"/api/items/{ids[0]}", body)
        self.assertEqual((reply.status, reply.code), (409, "conflict"))
        export = self.http.get("/api/items/export?ws=t2v&fmt=json")
        self.assertIn("attachment", export.headers["content-disposition"])
        self.assertIn("drei", self.http.get("/api/items/export?ws=t2v&fmt=txt").data.decode())
        self.assertEqual(self.http.post("/api/items", {"drafts": [self.t2v("x")] * 51}).status, 400)
        self.assertEqual(self.http.post("/api/items/delete", {"ids": ids[:1]}).json["ids"], ids[:1])
        self.assertEqual(self.http.post("/api/items/delete", {"ws": "t2v", "states": ["pending"]}).json["ids"], ids[1:])
        self.assertEqual(self.items(), {})

    def test_send_in_order(self) -> None:
        ids = self.add(self.t2v("a"), self.t2v(""), self.t2v("c"))
        reply = self.http.post("/api/items/send", {"ids": ids, "confirm": []})
        self.assertEqual([s["item"] for s in reply.json["sent"]], [ids[0], ids[2]], reply)
        failed = reply.json["failed"][0]
        self.assertEqual(failed["item"], ids[1])
        self.assertIn("prompt_empty", [i["code"] for i in failed["issues"]])
        for sent in reply.json["sent"]:
            self.wait_job(sent["job"], "done")
            self.assertEqual(self.job(sent["job"])["item"], sent["item"])
        self.assertEqual([self.fake.form(n)["prompt"] for n in range(2)], ["a", "c"])
        items = self.items()
        self.assertEqual((items[ids[0]]["state"], items[ids[0]]["jobs"]), ("sent", [reply.json["sent"][0]["job"]]))
        self.assertTrue(items[ids[1]]["issues"])

    def test_automatic_batch(self) -> None:
        long = self.wish(9, form={"seconds": 12})
        ids = self.add(self.wish(1), self.wish(2), long)
        reply = self.http.post("/api/items/write", {"ids": ids, "auto": True, "confirm": []})
        self.assertEqual([f["item"] for f in reply.json["failed"]], [ids[2]], reply)
        self.assertEqual(len(reply.json["jobs"]), 2)
        for item_id in ids[:2]:
            wait(lambda: self.state(item_id) == "sent", 20, f"{self.items()[item_id]['state']} -> sent")
        for item_id in ids[:2]:
            job = self.wait_job(self.items()[item_id]["jobs"][0], "done")
            self.assertTrue(job["prompt"]["job"])
        self.assertEqual(len(self.fake.graphs), 2)
        self.assertNotEqual(self.state(ids[2]), "sent")

    def test_a_failed_prompt_is_not_sent(self) -> None:
        self.llm.answers = lambda body: None if schema_of(body) else ("schlecht" if "海边 1" in str(body) or "海邊 1" in str(body)
                                                                      else None)
        ids = self.add(self.wish(1), self.wish(2))
        self.http.post("/api/items/write", {"ids": ids, "auto": True, "confirm": []})
        wait(lambda: self.state(ids[1]) == "sent", 20, "second sent")
        item = self.items()[ids[0]]
        self.assertEqual(item["state"], "fail")
        self.assertTrue(item["findings"])

    def test_a_prompt_without_a_wish_is_the_wish(self) -> None:
        old = three_fields().replace("integrated_multimodal_description:", "integrated_multimodal_description: 紅色的風箏", 1)
        ids = self.add(self.t2v(old))
        self.http.post("/api/items/write", {"ids": ids, "auto": True, "confirm": []})
        wait(lambda: self.state(ids[0]) == "sent", 20, "sent")
        self.assertIn("红色的风筝", str(self.llm.requests[-1]))
        self.assertEqual(self.items()[ids[0]]["draft"]["ai"]["wish"], "")
        # the prompt of another picture says nothing about this one
        first, other = (self.draft("multi", cards={"image:1": self.picture(n)}, form={"prompt": old, "ratio": "16:9"}) for n in (1, 2))
        first["stamp"] = module("prompts.stamp").make(module("forms").normalize(first), "ref", "", 1, "none")
        for draft, there in ((first, True), ({**other, "stamp": first["stamp"]}, False)):
            job = self.http.post("/api/items/write", {"ids": self.add(draft), "auto": False}).json["jobs"][0]
            self.assertEqual("風箏" in self.pjob(job["prompt_job"])["input"]["draft"]["ai"]["wish"], there)

    def test_stop(self) -> None:
        self.llm.gate.clear()
        ids = self.add(self.wish(1), self.wish(2))
        self.http.post("/api/items/write", {"ids": ids, "auto": True, "confirm": []})
        wait(lambda: self.llm.active, what="writing")
        reply = self.http.post("/api/items/delete", {"ids": ids})
        self.assertTrue(reply.status == 409 or reply.json["ids"] == [], "not while writing")
        self.assertEqual(len(self.items()), 2)
        self.assertEqual(self.http.post("/api/items/stop", {"ws": "t2v"}).status, 200)
        wait(lambda: all(self.state(i) != "writing" for i in ids), what="stopped")
        self.llm.gate.set()
        self.assertEqual(self.fake.graphs, [])
        self.assertFalse([i for i in ids if self.state(i) == "sent"])

    def test_stop_while_the_prompt_job_is_being_created(self) -> None:
        self.llm.gate.clear()
        ids = self.add(self.wish(1))
        real, answers = self.app.prompts.create, []

        def create(*args, **kw) -> dict:
            row = real(*args, **kw)
            answers.append(self.http.post("/api/items/stop", {"ws": "t2v"}))
            return row

        self.app.prompts.create = create
        reply = self.http.post("/api/items/write", {"ids": ids, "auto": True, "confirm": []})
        self.assertEqual(answers[0].json["ids"], ids)
        self.assertEqual([f["code"] for f in reply.json["failed"]], ["wrong_state"], reply)
        self.assertEqual(self.state(ids[0]), "pending")
        wait(lambda: [r["state"] for r in self.http.get("/api/prompt/jobs").json["rows"]] == ["canceled"], what="canceled")
        self.llm.gate.set()

    def test_crash_while_writing(self) -> None:
        self.llm.gate.clear()
        ids = self.add(self.wish(1), self.wish(2))
        self.http.post("/api/items/write", {"ids": ids, "auto": True, "confirm": []})
        wait(lambda: self.llm.active, what="writing")
        self.crash()
        self.llm.gate.set()
        self.open()
        for item_id in ids:
            wait(lambda: self.state(item_id) == "sent", 20, "sent after the restart")
        for item_id in ids:
            self.wait_job(self.items()[item_id]["jobs"][0], "done")
        self.assertEqual(len(self.fake.graphs), 2)

    def test_crash_between_submit_and_save(self) -> None:
        """The job exists, the item does not know it: sending again must find the same job."""
        ids = self.add(self.t2v("a"))
        real = self.app.jobs.submit

        def dies(*args, **kw):
            real(*args, **kw)
            raise RuntimeError("killed here")

        self.app.jobs.submit = dies
        self.http.post("/api/items/send", {"ids": ids, "confirm": []})
        wait(lambda: self.fake.graphs, what="the prompt has arrived")        # killed before that it would end as `lost`
        self.crash()
        self.open()
        if self.state(ids[0]) != "sent":
            reply = self.http.post("/api/items/send", {"ids": ids, "confirm": ["same_graph"]})
            self.assertEqual([s["item"] for s in reply.json["sent"]], ids, reply)
        wait(lambda: self.items()[ids[0]]["jobs"], what="the item knows its job")
        self.wait_job(self.items()[ids[0]]["jobs"][0], "done")
        self.assertEqual(len(self.http.get("/api/history").json["rows"]), 1)
        self.assertEqual(len(self.fake.graphs), 1)

    def test_batch_waits_while_comfyui_is_offline(self) -> None:
        self.llm.gate.clear()
        ids = self.add(self.wish(1))
        self.http.post("/api/items/write", {"ids": ids, "auto": True, "confirm": []})
        wait(lambda: self.llm.active, what="writing")
        self.fake.offline()
        wait(lambda: not self.app.comfy.online, what="offline")
        self.llm.gate.set()
        wait(lambda: self.state(ids[0]) in ("ok", "warn"), 20, "written")
        self.assertEqual(self.items()[ids[0]]["error"], "", "waiting is no error")
        self.fake.online()
        wait(lambda: self.state(ids[0]) == "sent", 20, "sent")

    def test_comfyui_goes_away_during_the_automatic_send(self) -> None:
        """The monitor has not noticed it yet, so the check before the submit is the first to know."""
        ids = self.add(self.wish(1), self.wish(2))
        real, calls = self.app.jobs.submit, []

        def submit(*args, **kw) -> dict:
            calls.append(1)
            if len(calls) == 1:
                self.fake.offline()
                wait(lambda: not self.app.comfy.online, what="offline")
            return real(*args, **kw)

        self.app.jobs.submit = submit
        self.http.post("/api/items/write", {"ids": ids, "auto": True, "confirm": []})
        wait(lambda: calls and not self.app.comfy.online, 20, "first send refused")
        self.fake.online()
        for item_id in ids:
            wait(lambda: self.state(item_id) == "sent", 20, "sent")
            self.wait_job(self.items()[item_id]["jobs"][0], "done")
        self.assertEqual(len(self.fake.graphs), 2)
