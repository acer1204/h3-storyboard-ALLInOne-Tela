"""模型經驗: ratings become rules, the hand-written part stays, and both reach the language model."""
from __future__ import annotations

import json
import threading
import time
from unittest import mock

from .base import module, wait
from .fake_llm import Answer, auto, system_text, user_text
from .parallel import load_tests                    # noqa: F401
from .test_prompt import PromptCase

TASK = "经验整理员"


class ExperienceCase(PromptCase):
    needs = PromptCase.needs + ("jobs", "experience")

    def setUp(self) -> None:
        super().setUp()
        self.answer: object = {"rules": [], "other": []}
        self.hold = threading.Event()
        self.hold.set()
        self.llm.answers = self.reply

    def reply(self, body: dict):
        if TASK not in system_text(body):
            return auto(body)
        self.hold.wait(10)
        return self.answer if isinstance(self.answer, (str, Answer)) else json.dumps(self.answer, ensure_ascii=False)

    def asked(self) -> list[dict]:
        return [r for r in self.llm.requests if TASK in system_text(r)]

    def get(self) -> dict:
        reply = self.http.get("/api/experience")
        self.assertEqual(reply.status, 200, reply)
        return reply.json

    def rendered(self, prompt: str = "清晨的海边。") -> str:
        return self.wait_job(self.submit(self.t2v(prompt))["id"], "done")["id"]

    def rate(self, job: str, rating: int, note: str = "") -> None:
        reply = self.http.patch(f"/api/history/{job}", {"rating": rating, "note": note})
        self.assertEqual((reply.status, reply.json["rating"]), (200, rating), reply)

    def settled(self, calls: int) -> dict:
        wait(lambda: len(self.asked()) >= calls and self.get()["state"] == "idle", 15, f"{calls} condensing calls")
        return self.get()


class Rating(ExperienceCase):
    def test_one_to_five(self) -> None:
        job = self.rendered()
        self.assertEqual(self.job(job)["rating"], 0)
        for bad in (6, -1, "5", "up", True, 2.5, None):
            self.assertEqual(self.http.patch(f"/api/history/{job}", {"rating": bad}).status, 400, bad)
        self.rate(job, 4, "很好")
        for query, found in (("4", 1), ("4-5", 1), ("1-2", 0), ("none", 0), ("x", 0), ("", 1)):
            self.assertEqual(len(self.http.get(f"/api/history?rating={query}").json["rows"]), found, query)


class Condense(ExperienceCase):
    def test_a_note_becomes_a_rule_and_follows_the_rating(self) -> None:
        self.answer = {"rules": [{"text": "手拿東西時寫清楚握在哪裡", "scope": "all", "from": [1]}], "other": ["手指變形：換種子"]}
        job = self.rendered("女孩拿着杯子")
        self.rate(job, 2, "手穿過杯子")
        now = self.settled(1)
        self.assertEqual([(r["text"], r["scope"], r["jobs"]) for r in now["rules"]], [("手拿东西时写清楚握在哪里", "all", [job])])
        self.assertEqual((now["count"], now["error"], now["other"]), (1, "", ["手指變形：換種子"]))
        sent = user_text(self.asked()[0])
        for part in ("2 分", "手穿过杯子", "女孩拿着杯子"):
            self.assertIn(part, sent)
        self.http.patch(f"/api/history/{job}", {"fav": True})
        self.app.experience.poke()
        wait(lambda: self.get()["state"] == "idle")
        self.assertEqual(len(self.asked()), 1, "a star is no rating")
        self.rate(job, 0)
        wait(lambda: self.get()["rules"] == [], what="rules of a withdrawn rating are gone")
        self.assertEqual(len(self.asked()), 1, "nothing to read, no call")

    def test_a_deleted_entry_leaves_its_lesson(self) -> None:
        self.answer = {"rules": [{"text": "动作幅度写大", "scope": "all", "from": [1]}], "other": []}
        job = self.rendered()
        self.rate(job, 2, "動作太小")
        self.assertEqual(self.settled(1)["rules"][0]["jobs"], [job])
        self.assertEqual(self.http.post("/api/history/delete", {"ids": [job], "files": False}).status, 200)
        self.http.post("/api/experience/update")
        now = self.settled(2)
        self.assertEqual([(r["text"], r["jobs"]) for r in now["rules"]], [("动作幅度写大", [])], "no link to nowhere")
        self.assertIn("动作太小", user_text(self.asked()[1]))

    def test_a_rating_without_a_note_costs_no_call(self) -> None:
        self.rate(self.rendered(), 5)
        wait(lambda: self.get()["count"] == 1)
        self.assertEqual((self.asked(), self.get()["rules"]), ([], []))

    def test_the_hand_written_part_is_never_overwritten(self) -> None:
        self.answer = {"rules": [{"text": "动作幅度写大", "scope": "all", "from": [1]}, {"text": "不要出现文字", "scope": "all", "from": [1]}],
                       "other": []}
        mine = "不要出現文字\n鏡頭多用手持"
        reply = self.http.patch("/api/experience", {"manual": mine, "manual_rev": 0})
        self.assertEqual((reply.status, reply.json["manual"], reply.json["manual_rev"]), (200, mine, 1), reply)
        self.rate(self.rendered(), 2, "動作太小")
        now = self.settled(1)
        self.assertEqual((now["manual"], now["manual_rev"]), (mine, 1))
        self.assertEqual([r["text"] for r in now["rules"]], ["动作幅度写大"], "what the user wrote is not repeated")
        self.assertIn("镜头多用手持", user_text(self.asked()[0]))
        late = self.http.patch("/api/experience", {"manual": "舊的", "manual_rev": 0})
        self.assertEqual((late.status, late.json["error"]["details"]["current"]["manual"]), (409, mine))
        # typed while the model is writing
        self.hold.clear()
        self.http.post("/api/experience/update")
        wait(lambda: self.get()["state"] == "running")
        self.assertEqual(self.http.patch("/api/experience", {"manual": "新的", "manual_rev": 1}).status, 200)
        self.hold.set()
        self.assertEqual(self.settled(2)["manual"], "新的")

    def test_deleted_and_moved_rules_do_not_come_back(self) -> None:
        self.answer = {"rules": [{"text": "动作幅度写大", "scope": "all", "from": [1]}, {"text": "光线柔和", "scope": "all", "from": [1]}],
                       "other": []}
        self.rate(self.rendered(), 2, "動作太小，光太硬")
        first, second = self.settled(1)["rules"]
        now = self.http.post(f"/api/experience/rules/{first['id']}", {"action": "delete"}).json
        self.assertEqual([r["id"] for r in now["rules"]], [second["id"]])
        now = self.http.post(f"/api/experience/rules/{second['id']}", {"action": "mine", "text": "光線柔和"}).json
        self.assertEqual((now["rules"], now["manual"]), ([], "光線柔和"), "in the script of the page")
        self.assertEqual(self.http.post(f"/api/experience/rules/{first['id']}", {"action": "delete"}).status, 404)
        self.http.post("/api/experience/update")
        self.assertEqual(self.settled(2)["rules"], [])

    def test_only_clean_rules_with_a_source(self) -> None:
        self.answer = {"rules": [{"text": "沒有來源", "scope": "all", "from": []}, {"text": "編號不對", "scope": "all", "from": [9, 0, True]},
                                 {"text": "把 <Picture 3> 放大", "scope": "all", "from": [1]}, {"text": "在 [Shot 2] 加特写", "scope": "all", "from": [1]},
                                 {"text": "- 步伐写清楚", "scope": "nonsense", "from": [1, 1]}, {"text": "步伐写清楚。", "scope": "all", "from": [1]}],
                       "other": "x"}
        self.rate(self.rendered(), 1, "腳步亂")
        now = self.settled(1)
        self.assertEqual([(r["text"], r["scope"]) for r in now["rules"]], [("步伐写清楚", "all")])
        self.assertEqual(now["other"], [])

    def test_failures_keep_what_is_there(self) -> None:
        self.answer = {"rules": [{"text": "动作幅度写大", "scope": "all", "from": [1]}], "other": []}
        job = self.rendered()
        self.rate(job, 2, "動作太小")
        self.settled(1)
        self.answer = "沒有 JSON"
        self.rate(job, 1, "還是太小")
        now = self.settled(3)
        self.assertTrue(now["error"])
        self.assertEqual([r["text"] for r in now["rules"]], ["动作幅度写大"])
        self.answer = {"rules": [], "other": []}
        self.http.post("/api/experience/update")
        self.assertEqual((self.settled(4)["error"], self.get()["rules"]), ("", []))

    def test_automatic_can_be_switched_off(self) -> None:
        self.assertEqual(self.http.patch("/api/experience", {"auto": False}).json["auto"], False)
        self.rate(self.rendered(), 2, "動作太小")
        self.app.experience.poke()
        self.assertEqual(self.asked(), [])
        self.http.post("/api/experience/update")
        self.settled(1)
        for bad in ({"auto": 1}, {"manual": 5}, {"manual": "x" * 4001, "manual_rev": 0}, {"rules": []}):
            self.assertEqual(self.http.patch("/api/experience", bad).status, 400, bad)

    def test_survives_a_restart(self) -> None:
        self.answer = {"rules": [{"text": "动作幅度写大", "scope": "all", "from": [1]}], "other": []}
        self.http.patch("/api/experience", {"manual": "自己寫的", "manual_rev": 0})
        self.rate(self.rendered(), 2, "動作太小")
        before = self.settled(1)
        self.close()
        self.open()
        self.app.experience.poke()
        wait(lambda: self.get()["state"] == "idle")
        now = self.get()
        self.assertEqual({k: now[k] for k in ("manual", "rules", "count")}, {k: before[k] for k in ("manual", "rules", "count")})
        self.assertEqual(len(self.asked()), 1, "nothing new after a restart")


class Robust(ExperienceCase):
    """Found in a review: each of these lost a lesson, repeated a call or never ended."""

    RULE = {"rules": [{"text": "动作幅度写大", "scope": "all", "from": [1]}], "other": []}

    def quiet(self, seconds: float = 0.6) -> dict:
        """The state after enough time for another call."""
        time.sleep(seconds)
        return self.settled(0)

    def notes(self, count: int, note: str, first: int = 1, prompt: str = "x") -> dict:
        return {f"{i:032x}": {"id": f"{i:032x}", "rev": 1, "created": i, "scope": "all", "rating": 2, "note": note and f"{note}{i}。", "prompt": prompt}
                for i in range(first, first + count)}

    def learned(self) -> str:
        self.answer = self.RULE
        job = self.rendered()
        self.rate(job, 2, "動作太小")
        self.settled(1)
        return job

    def test_ratings_without_a_note(self) -> None:
        self.learned()
        self.rate(self.rendered("二"), 5)
        self.assertEqual((self.quiet()["count"], len(self.asked())), (2, 1), "it says nothing new: no call")
        service = self.app.experience
        service._notes = {**service._notes, **self.notes(60, "", 10**14)}
        service.poke()
        now = self.quiet()
        self.assertEqual((len(now["rules"]), now["count"], len(self.asked())), (1, 60, 1), "they do not push out a note")

    def test_a_change_that_is_taken_back_costs_no_call(self) -> None:
        job = self.learned()
        self.app.tuning["experience_s"] = 0.7
        self.rate(job, 5, "動作太小")
        wait(lambda: self.get()["state"] == "waiting")
        self.rate(job, 2, "動作太小")
        self.assertEqual((self.quiet(1.2)["state"], len(self.asked())), ("idle", 1))
        self.rate(job, 5, "動作太小")
        wait(lambda: self.get()["state"] == "waiting")
        self.http.patch("/api/experience", {"auto": False})
        self.assertEqual((self.quiet(1.2)["state"], len(self.asked())), ("idle", 1), "switched off while it waits")

    def test_other_events_do_not_put_it_off(self) -> None:
        self.app.tuning["experience_s"] = 0.4
        self.rate(self.rendered(), 2, "動作太小")
        for _ in range(40):
            self.app.bus.publish("job", {"id": "x"}, "x")
            time.sleep(0.05)
        self.assertEqual(len(self.asked()), 1)

    def test_a_strange_answer_is_not_asked_for_again_and_again(self) -> None:
        self.answer = {"rules": [{"text": "动作幅度写大", "scope": [], "from": [{"n": 1}, [1], 1]}], "other": []}
        self.app.jobs.history.patch(self.rendered(), {"rating": 2, "note": "動作太小\ud83d"})       # half of an emoji
        self.assertEqual([(r["text"], r["scope"]) for r in self.settled(1)["rules"]], [("动作幅度写大", "all")])
        self.app.experience._accept = None                    # any other surprise
        self.rate(self.rendered("二"), 2, "光太硬")
        self.settled(2)
        for _ in range(3):
            self.app.experience.poke()
            self.quiet(0.4)
        self.assertEqual(len(self.asked()), 2)

    def test_deleted_before_it_was_read(self) -> None:
        self.answer = self.RULE
        self.hold.clear()
        self.rate(self.rendered(), 2, "動作太小")
        wait(lambda: self.get()["state"] == "running")
        job = self.rendered("二")
        self.rate(job, 1, "光太硬")
        self.assertEqual(self.http.post("/api/history/delete", {"ids": [job], "files": False}).status, 200)
        self.hold.set()
        self.settled(2)
        self.assertIn("光太硬", user_text(self.asked()[1]))

    def test_more_ratings_than_are_kept(self) -> None:
        with mock.patch.object(module("experience"), "KEEP", 2):
            for n in range(3):
                self.rate(self.rendered(str(n)), 3)
            self.quiet()
            with mock.patch.object(self.app.store, "write_json", side_effect=self.app.store.write_json) as write:
                for _ in range(3):
                    self.app.experience.poke()
                    time.sleep(0.2)
            self.assertEqual(write.call_args_list, [], "nothing changed")

    def test_a_small_context_shortens_the_prompts_first(self) -> None:
        service = self.app.experience
        service._notes = self.notes(60, "手穿過杯子", prompt="清晨的海边" * 180)
        service.update()
        self.settled(1)
        sent = user_text(self.asked()[0])
        self.assertEqual([i for i in range(1, 61) if f"杯子{i}。" not in sent], [])

    def test_ratings_of_the_first_version(self) -> None:
        job = self.rendered()
        with self.app.jobs.edit(job) as doc:
            doc.update(rating="up", note="好")
        self.assertEqual(self.http.get("/api/history?rating=4-5").json["rows"], [])
        self.assertEqual(len(self.http.get("/api/history?rating=none").json["rows"]), 1)
        self.assertEqual((self.quiet()["count"], self.asked()), (0, []))


class WithoutModel(ExperienceCase):
    config = {"llm_url": ""}

    def test_ratings_wait_for_a_model(self) -> None:
        self.answer = Robust.RULE
        self.rate(self.rendered(), 2, "動作太小")
        time.sleep(0.6)
        now = self.get()
        self.assertEqual((now["llm"], now["state"], now["error"]), (False, "idle", ""))
        self.assertEqual(self.http.patch("/api/experience", {"manual": "自己寫的", "manual_rev": 0}).status, 200)
        self.assertTrue(self.app.experience.block("t2v")[1]["manual"])
        self.assertEqual(self.http.patch("/api/config", {"set": {"llm_url": self.llm.url}}).status, 200)
        self.app.experience.poke()
        self.assertEqual(len(self.settled(1)["rules"]), 1)


class Used(ExperienceCase):
    def test_in_the_prompt_of_the_writer(self) -> None:
        self.answer = {"rules": [{"text": "动作幅度写大", "scope": "all", "from": [1]}, {"text": "只给换人用", "scope": "replace", "from": [1]}],
                       "other": []}
        self.http.patch("/api/experience", {"manual": "畫面不要出現文字", "manual_rev": 0})
        self.rate(self.rendered(), 2, "動作太小")
        self.settled(1)

        def system() -> tuple[str, dict]:
            job = self.write(self.t2v("", ai={"wish": "海邊"}))
            body = next(r for r in reversed(self.llm.requests) if TASK not in system_text(r))
            return system_text(body), job["llm"]["experience"]
        text, used = system()
        self.assertEqual(used, {"manual": True, "rules": 1})
        self.assertIn("画面不要出现文字", text)
        self.assertIn("动作幅度写大", text)
        self.assertNotIn("只给换人用", text)
        self.assertLess(text.index("画面不要出现文字"), text.rindex("==="), "the format rules come after it")
        shown = self.http.post("/api/prompt/plan", {"kind": "single", "draft": self.t2v("", ai={"wish": "海邊"})}).json
        self.assertIn("动作幅度写大", shown["experience"])
        self.http.patch("/api/experience", {"use": False})
        text, used = system()
        self.assertEqual((used, "使用经验" in text), ({"manual": False, "rules": 0}, False))

    def test_scopes(self) -> None:
        block = self.app.experience.block
        self.assertEqual(block("replace")[0], "", "empty means exactly the prompt of the skills")
        with self.app.experience._lock:
            self.app.experience._save(rules=[{"id": s, "text": s, "scope": s, "jobs": []} for s in module("experience").SCOPES])
        self.assertEqual({ws: block(ws)[1]["rules"] for ws in ("multi", "replace", "fl", "t2v", "md", "pack", "story", "rfilm")},
                         {"multi": 2, "replace": 2, "fl": 2, "t2v": 2, "md": 2, "pack": 2, "story": 2, "rfilm": 3})
