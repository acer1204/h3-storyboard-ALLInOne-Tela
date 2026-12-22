"""Runs the tests in several processes.

Every suite has `from .parallel import load_tests`. unittest calls it during discovery; then each test is replaced by
a stand-in that waits for the result of the same test in a worker process. So

    python -m unittest discover -s tests -t .

takes a quarter of the time. Tests named directly (`python -m unittest tests.test_md`) run as usual in one process,
and so does everything with TELA_TEST_SERIAL=1.
"""
from __future__ import annotations

import atexit
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import traceback
import unittest
from collections import defaultdict
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from typing import Any, Iterator

from .media import NO_WINDOW, SHARED

REPO = Path(__file__).resolve().parent.parent
SERIAL = "TELA_TEST_SERIAL"
BATCH = 8                   # tests of one class per process: classes with one app for all tests stay cheap
WORKERS = min(8, max(2, (os.cpu_count() or 4) // 2))
BATCH_S = 300.0


def flat(suite: Any) -> Iterator[unittest.TestCase]:
    if isinstance(suite, unittest.TestCase):
        yield suite
    else:
        for item in suite:
            yield from flat(item)


class Pool:
    """Starts all registered tests at the first question for a result."""

    def __init__(self) -> None:
        self._groups: dict[str, list[str]] = defaultdict(list)
        self._batches: dict[str, Future] = {}
        self._lock = threading.Lock()

    def add(self, test_id: str) -> None:
        self._groups[test_id.rsplit(".", 1)[0]].append(test_id)

    def outcome(self, test_id: str) -> tuple[str, str]:
        with self._lock:
            if not self._batches:
                self._start()
        found, rest = self._batches[test_id].result()
        return found.get(test_id) or ("error", f"the worker process gave no result\n{rest}")

    def _start(self) -> None:
        folder = tempfile.mkdtemp(prefix="h3tela_media_")
        atexit.register(shutil.rmtree, folder, True)
        env = {**os.environ, SHARED: folder, SERIAL: "1", "PYTHONIOENCODING": "utf-8"}
        parts = [ids[i:i + BATCH] for ids in self._groups.values() for i in range(0, len(ids), BATCH)]
        executor = ThreadPoolExecutor(WORKERS)
        for ids in sorted(parts, key=len, reverse=True):
            future = executor.submit(self._run, ids, env)
            self._batches.update(dict.fromkeys(ids, future))
        executor.shutdown(wait=False)

    @staticmethod
    def _run(ids: list[str], env: dict[str, str]) -> tuple[dict[str, tuple[str, str]], str]:
        try:
            done = subprocess.run([sys.executable, "-m", "tests.parallel", *ids], cwd=REPO, env=env, capture_output=True,
                                  stdin=subprocess.DEVNULL, timeout=BATCH_S, **NO_WINDOW)
            out, rest = done.stdout, done.stderr
        except subprocess.TimeoutExpired as exc:
            out, rest = exc.stdout or b"", b"timeout"
        found = {}
        for line in out.decode("utf-8", "replace").splitlines():
            try:
                test_id, kind, text = json.loads(line)
                found[test_id] = (kind, text)
            except ValueError:
                pass
        return found, rest.decode("utf-8", "replace")[-3000:]


POOL = Pool()


class StandIn(unittest.TestCase):
    """Has the name of a real test and gives the result of its run in a worker."""

    longMessage = False

    def __init__(self, test_id: str):
        super().__init__("result")
        self._test_id = test_id

    def result(self) -> None:
        kind, text = POOL.outcome(self._test_id)
        if kind == "skip":
            self.skipTest(text)
        if kind != "ok":
            self.fail("in the worker process:\n" + text)

    def id(self) -> str:
        return self._test_id

    def __str__(self) -> str:
        name = self._test_id.split(".")
        return f"{name[-1]} ({'.'.join(name[:-1])})"

    def shortDescription(self) -> None:
        return None


def stand_ins(tests: Any) -> unittest.TestSuite:
    suite = unittest.TestSuite()
    for test in flat(tests):
        if type(test).__module__.startswith("unittest."):
            suite.addTest(test)                             # a module that could not be loaded
        else:
            POOL.add(test.id())
            suite.addTest(StandIn(test.id()))
    return suite


def load_tests(loader: unittest.TestLoader, tests: unittest.TestSuite, pattern: str | None) -> unittest.TestSuite:
    return tests if pattern is None or os.environ.get(SERIAL) else stand_ins(tests)


class _Result(unittest.TestResult):
    """Writes one JSON line per test."""

    def __init__(self, out: Any):
        super().__init__()
        self._out, self._texts = out, {}

    def _note(self, test: Any, kind: str, text: str) -> None:
        old = self._texts.get(test.id())
        self._texts[test.id()] = (kind if not old or old[0] == "skip" else old[0], (old[1] + "\n" if old else "") + text)

    def _trace(self, test: Any, kind: str, err: Any) -> None:
        self._note(test, kind, "".join(traceback.format_exception(*err)))

    def addFailure(self, test: Any, err: Any) -> None:
        self._trace(test, "fail", err)

    def addError(self, test: Any, err: Any) -> None:
        self._trace(test, "error", err)

    def addSubTest(self, test: Any, subtest: Any, err: Any) -> None:
        if err:
            self._trace(test, "fail", err)

    def addSkip(self, test: Any, reason: str) -> None:
        self._note(test, "skip", reason)

    def stopTest(self, test: Any) -> None:
        kind, text = self._texts.pop(test.id(), ("ok", ""))
        self._out.write(json.dumps([test.id(), kind, text]) + "\n")
        self._out.flush()
        super().stopTest(test)


def work(ids: list[str]) -> None:
    result = _Result(sys.stdout)
    unittest.defaultTestLoader.loadTestsFromNames(ids).run(result)
    for name, (_, text) in result._texts.items():           # setUpClass and the like
        print(name, text, file=sys.stderr)


if __name__ == "__main__":
    work(sys.argv[1:])
