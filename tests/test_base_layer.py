"""7.1, 4.1, 4.2: store, config, bus, log, security helpers."""
from __future__ import annotations

import json
import os
import shutil
import stat
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from .base import REPO, SECRET_KEY, module
from .parallel import load_tests


def make_junction(target: Path, link: Path) -> None:
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


class TempCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="h3tela_base_"))
        self.addCleanup(shutil.rmtree, self.tmp, True)


class StoreTests(TempCase):
    def make(self, root: Path | None = None):
        store, log = module("store"), module("log")
        made = store.Store(root or self.tmp / "data", log.Log())
        self.addCleanup(made.close)
        return made

    def test_json_and_ids(self) -> None:
        store = self.make()
        self.assertIsNone(store.read_json("jobs/x.json"))
        self.assertEqual(store.read_json("jobs/x.json", {"a": 1}), {"a": 1})
        store.write_json("jobs/x.json", {"字": "值"})
        store.write_json("jobs/index.json", {})
        self.assertEqual(store.read_json("jobs/x.json"), {"字": "值"})
        self.assertEqual(store.ids("jobs"), ["x"])
        store.remove("jobs/x.json")
        store.remove("jobs/x.json")
        self.assertEqual(store.ids("jobs"), [])
        self.assertEqual([p for p in (self.tmp / "data" / "jobs").iterdir() if p.name != "index.json"], [])

    def test_corrupt_file_is_kept_aside(self) -> None:
        store = self.make()
        store.write_json("settings.json", {"a": 1})
        (self.tmp / "data" / "settings.json").write_text("{broken", encoding="utf-8")
        self.assertEqual(store.read_json("settings.json", {}), {})
        kept = list((self.tmp / "data").glob("settings.json.corrupt-*"))
        self.assertEqual(len(kept), 1)
        self.assertEqual(kept[0].read_text(encoding="utf-8"), "{broken")

    def test_failed_write_keeps_the_old_file(self) -> None:
        store = self.make()
        store.write_json("a.json", {"v": 1})
        with self.assertRaises(TypeError):
            store.write_json("a.json", {"v": object()})
        self.assertEqual(store.read_json("a.json"), {"v": 1})
        with mock.patch("os.replace", side_effect=PermissionError("busy")), self.assertRaises(Exception):
            store.write_json("a.json", {"v": 2})
        self.assertEqual(store.read_json("a.json"), {"v": 1})

    def test_short_lock_of_the_file_is_survived(self) -> None:
        store = self.make()
        real, calls = os.replace, []

        def flaky(a: str, b: str) -> None:
            calls.append(1)
            if len(calls) < 3:
                raise PermissionError("virus scanner")
            real(a, b)

        with mock.patch("os.replace", flaky):
            store.write_json("a.json", {"v": 2})
        self.assertEqual(store.read_json("a.json"), {"v": 2})

    def test_parallel_writes(self) -> None:
        store = self.make()
        errors = []

        def work(n: int) -> None:
            try:
                for i in range(20):
                    store.write_json("one.json", {"n": n, "i": i, "pad": "x" * 2000})
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=work, args=(n,)) for n in range(4)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(errors, [])
        self.assertEqual(store.read_json("one.json")["i"], 19)

    def test_second_instance_is_refused(self) -> None:
        store = self.make()
        with self.assertRaises(SystemExit) as caught:
            self.make()
        self.assertEqual(caught.exception.code, 1)
        store.close()
        self.make()

    def test_tmp_is_emptied_but_a_junction_target_survives(self) -> None:
        precious = self.tmp / "models"
        precious.mkdir()
        (precious / "big.safetensors").write_text("model")
        folder = self.tmp / "data" / "tmp"
        (folder / "sub").mkdir(parents=True)
        (folder / "old.part").write_text("x")
        (folder / "sub" / "y.part").write_text("y")
        make_junction(precious, folder / "link")
        make_junction(precious, folder / "sub" / "link")
        self.make()
        self.assertEqual((precious / "big.safetensors").read_text(), "model")
        self.assertFalse((folder / "old.part").exists())
        self.assertTrue(module("store").is_reparse(folder / "link") or not (folder / "link").exists())

    def test_paths_stay_inside(self) -> None:
        store = self.make()
        self.assertTrue(store.path("a", "b.json").parent.is_dir())
        for parts in (("..", "x"), ("a", "../../x"), ("C:/x",) if os.name == "nt" else ("/x",)):
            with self.assertRaises(Exception, msg=str(parts)):
                store.path(*parts)

    def test_ensure_space(self) -> None:
        from types import SimpleNamespace

        store = module("store")
        app = SimpleNamespace(cfg=SimpleNamespace(min_free_gb=10))
        usage = shutil.disk_usage(self.tmp)._replace(free=11 * 2**30)
        with mock.patch("shutil.disk_usage", return_value=usage):
            store.ensure_space(app, self.tmp, 1000)
            with self.assertRaises(module("errors").ApiError) as caught:
                store.ensure_space(app, self.tmp, 2 * 2**30)
        self.assertEqual((caught.exception.status, caught.exception.code), (507, "disk_full"))
        self.assertTrue({"need", "free"} <= set(caught.exception.details))


class ConfigTests(TempCase):
    def load(self, values: dict | None = None, over: dict | None = None):
        path = self.tmp / "config.json"
        if values is not None:
            path.write_text(json.dumps(values), encoding="utf-8")
        with mock.patch.dict(os.environ, {k: v for k, v in os.environ.items() if not k.startswith("H3TELA_")}, clear=True):
            return module("config").Config.load(path, over or {})

    def test_defaults(self) -> None:
        cfg = self.load()
        self.assertEqual((cfg.comfy_url, cfg.bind, cfg.port, cfg.max_frames, cfg.mem_warn_gb, cfg.gpu_free_mb,
                          cfg.max_upload_mb, cfg.min_free_gb, cfg.llm_ctx, cfg.local_actions),
                         ("http://127.0.0.1:9997", "127.0.0.1", 9995, 243, 20, 4000, 4096, 10, 0, "auto"))
        self.assertEqual(cfg.llm_url, "")
        self.assertTrue(cfg.comfy_loopback)

    def test_order_cli_env_file(self) -> None:
        path = self.tmp / "config.json"
        path.write_text(json.dumps({"port": 1001, "max_frames": 200, "mem_warn_gb": 5}), encoding="utf-8")
        with mock.patch.dict(os.environ, {"H3TELA_PORT": "1002", "H3TELA_MAX_FRAMES": "300"}):
            cfg = module("config").Config.load(path, {"port": 1003})
        self.assertEqual((cfg.port, cfg.max_frames, cfg.mem_warn_gb), (1003, 300, 5))

    def test_unknown_and_bad_values_warn(self) -> None:
        cfg = self.load({"nonsense": 1, "port": "abc"})
        self.assertEqual(cfg.port, 9995)
        self.assertTrue(any("nonsense" in w for w in cfg.warnings))
        self.assertTrue(any("port" in w for w in cfg.warnings))

    def test_broken_file(self) -> None:
        (self.tmp / "config.json").write_text("{nope", encoding="utf-8")
        cfg = module("config").Config.load(self.tmp / "config.json", {})
        self.assertEqual(cfg.port, 9995)
        self.assertTrue(cfg.warnings)

    def test_llm_url_without_v1(self) -> None:
        self.assertEqual(self.load({"llm_url": "http://127.0.0.1:8080/v1/"}).llm_url.rstrip("/"), "http://127.0.0.1:8080")

    def test_local_ok(self) -> None:
        self.assertTrue(self.load({}).local_ok())
        self.assertFalse(self.load({"allowed_hosts": ["my.example"]}).local_ok())
        self.assertTrue(self.load({"allowed_hosts": ["my.example"], "local_actions": True}).local_ok())
        self.assertFalse(self.load({"local_actions": False}).local_ok())

    def test_update_writes_and_tells(self) -> None:
        cfg = self.load({"llm_url": "http://127.0.0.1:1"})
        seen: list[set] = []
        cfg.on_change(seen.append)
        restart = cfg.update({"max_frames": 200, "port": 9000})
        self.assertIn("port", restart)
        self.assertEqual(cfg.max_frames, 200)
        self.assertTrue(any("max_frames" in s for s in seen))
        saved = json.loads((self.tmp / "config.json").read_text(encoding="utf-8"))
        self.assertEqual((saved["max_frames"], saved["llm_url"]), (200, "http://127.0.0.1:1"))
        with self.assertRaises(module("errors").ApiError):
            cfg.update({"max_frames": "viel"})

    def test_update_keeps_what_was_edited_by_hand(self) -> None:
        cfg = self.load({"llm_url": "http://127.0.0.1:1"})
        path = self.tmp / "config.json"
        path.write_text(json.dumps({"llm_url": "http://127.0.0.1:2", "allowed_hosts": ["my.example"]}), encoding="utf-8")
        cfg.update({"max_frames": 200})
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")),
                         {"llm_url": "http://127.0.0.1:2", "allowed_hosts": ["my.example"], "max_frames": 200})
        path.write_text("{half", encoding="utf-8")
        cfg.update({"max_frames": 201})
        saved = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual((saved["max_frames"], saved["llm_url"]), (201, "http://127.0.0.1:2"), "a broken file loses nothing")
        self.assertEqual([p.read_text(encoding="utf-8") for p in self.tmp.glob("config.json.corrupt-*")], ["{half"])

    def test_a_number_beyond_all_limits_is_only_a_bad_value(self) -> None:
        cfg = self.load({"mem_warn_gb": 10 ** 400})
        self.assertEqual(cfg.mem_warn_gb, 20)
        self.assertTrue(cfg.warnings)

    def test_remote_comfy_is_refused(self) -> None:
        cfg = self.load({})
        with self.assertRaises(module("errors").ApiError) as caught:
            cfg.update({"comfy_url": "http://192.168.1.5:8188"})
        self.assertEqual(caught.exception.code, "comfy_remote")


class SecurityTests(TempCase):
    def test_inside(self) -> None:
        inside = module("security").inside
        (self.tmp / "sub").mkdir()
        (self.tmp / "sub" / "a.mp4").write_text("x")
        self.assertEqual(inside(self.tmp, "sub/a.mp4").read_text(), "x")
        bad = ["../x", "sub/../../x", "/etc/passwd", "\\\\host\\share\\x", "//host/share/x", "..\\x", "a\x00b"]
        if os.name == "nt":
            bad += ["C:/Windows/win.ini", "C:x", "sub/a.mp4:stream"]
            bad += ["con.mp4", "nul .mp4", "sub/COM1  .png"]      # Windows opens the device, whatever follows the name
        for rel in bad:
            with self.assertRaises(module("errors").ApiError, msg=rel) as caught:
                inside(self.tmp, rel)
            self.assertEqual((caught.exception.status, caught.exception.code), (400, "bad_path"))

    def test_inside_refuses_a_junction(self) -> None:
        outside = Path(tempfile.mkdtemp(prefix="h3tela_out_"))
        self.addCleanup(shutil.rmtree, outside, True)
        (outside / "secret.mp4").write_text("x")
        make_junction(outside, self.tmp / "link")
        with self.assertRaises(module("errors").ApiError):
            module("security").inside(self.tmp, "link/secret.mp4")

    def test_public(self) -> None:
        public = module("security").public
        source = {"a": r"D:\Users\someone\x.mp4 is gone", "b": ["\\\\server\\share\\y.png"], "url": "http://127.0.0.1:9997/x",
                  "draft": {"p": r"C:\keep\me.png"}, "n": 3,
                  "prompt": {"7": {"class_type": "FeiHouEasyH3ProductionPackLoader", "inputs": {"source": r"E:\packs\a.zip"}}},
                  "model": "MiniMax H3\\x.safetensors"}
        out = public(source)
        self.assertNotIn("someone", json.dumps(out))
        self.assertIn("x.mp4", out["a"])
        self.assertEqual(out["b"], ["y.png"])
        self.assertEqual(out["url"], source["url"])
        self.assertEqual(out["draft"], source["draft"])
        self.assertEqual(out["prompt"]["7"]["inputs"]["source"], "")
        self.assertEqual(out["model"], source["model"])
        self.assertIn("someone", source["a"], "the original is not changed")


class BusTests(unittest.TestCase):
    def test_publish_subscribe(self) -> None:
        bus = module("events").Bus()
        got: list[dict] = []
        bus.subscribe("job", got.append)
        bus.publish("job", {"id": "a"}, "a")
        bus.publish("other", {"id": "b"})
        self.assertEqual([g["id"] for g in got], ["a"])
        self.assertTrue(bus.boot)

    def test_a_bad_subscriber_does_not_break_the_publisher(self) -> None:
        bus = module("events").Bus()
        got: list[dict] = []

        def boom(data: dict) -> None:
            raise RuntimeError("x")

        bus.subscribe("job", boom)
        bus.subscribe("job", got.append)
        try:
            bus.publish("job", {"id": "a"}, "a")
        except RuntimeError:
            self.fail("publish let a subscriber's error through")
        self.assertEqual(len(got), 1)


class LogTests(TempCase):
    def test_no_private_hosts(self) -> None:
        log = module("log").Log()
        log.open(self.tmp / "log")
        log.error("cannot reach http://llm.private.example:8080/v1/models")
        log.error(f"local http://127.0.0.1:9997/queue key {SECRET_KEY[:0]}")
        for name in ("stop", "close"):
            if hasattr(log, name):
                getattr(log, name)()
                break
        else:
            import time
            time.sleep(0.3)
        text = "".join(p.read_text(encoding="utf-8") for p in (self.tmp / "log").glob("*") if p.is_file())
        self.assertIn("cannot reach", text)
        self.assertNotIn("private.example", text)
        self.assertIn("127.0.0.1:9997", text)


class SkillFiles(unittest.TestCase):
    def test_notice_and_no_official_files(self) -> None:
        notice = (REPO / "skills" / "feihou" / "NOTICE.md").read_text(encoding="utf-8")
        self.assertIn("https://github.com/FX-FeiHou/H3-tela-Studio", notice)
        self.assertRegex(notice, r"非商|non-commercial")
        names = [p.as_posix() for p in (REPO / "skills").rglob("*")]
        self.assertFalse([n for n in names if "minimax-h3-official-skills" in n or "/h3-prompt-writing" in n])
        for skill in ("feihou-auto-drama", "feihou-digital-human-h3-seedance", "feihou-h3-motion-ultra", "feihou-dance",
                      "feihou-mv-storyboard-prompts-plus", "feihou-auto-refmod-prompt"):
            self.assertTrue((REPO / "skills" / "feihou" / skill / "SKILL.md").is_file(), skill)

    def test_no_links_in_the_bundle(self) -> None:
        for path in (REPO / "skills").rglob("*"):
            attributes = getattr(os.lstat(path), "st_file_attributes", 0)
            self.assertFalse(attributes & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400), path)


if __name__ == "__main__":
    unittest.main()
