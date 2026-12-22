"""Nothing is missing: the other suites skip what does not exist, this one fails for it."""
from __future__ import annotations

import ast
import re
import subprocess
import sys
import unittest

from .base import REPO, AppCase
from .parallel import load_tests

FILES = """server.py start.bat start_lan.bat README.md CHANGELOG.md LICENSE NOTICE.md config.example.json docs/USAGE.md VERSION
skills/skillmap.json skills/feihou/NOTICE.md h3tela/data/t2s.txt static/index.html static/favicon.svg static/css/app.css
static/css/generate.css static/css/prompt.css static/css/films.css static/css/records.css static/js/main.js tests/README.md""".split()
MODULES = """config log store events httpd security settings drafts items about api_core api_items comfy catalog engine numbers forms
graph preflight loras workflow_io api_comfy gate jobs chain live history explain api_jobs tasks trash assets media ff video join
cleanup refmod api_media prompts.engine prompts.registry prompts.llm prompts.budget prompts.facts prompts.writer prompts.single
prompts.readcard prompts.validate prompts.windows_text prompts.stamp prompts.hans api_prompt md packs api_films films.story
films.replace films.mdfilm""".split()
IDS = r"(?:\{x\}|[a-zA-Z0-9_.*-]+)"
PRIVATE = re.compile(r"[A-Za-z]:\\\\?Users\\\\?[^\\\s\"'<]+|[\w.+-]+@(?!example\.|users\.noreply)[\w-]+\.[a-z]{2,}|"
                     r"(?<![\d.])(?:192\.168|10\.\d+|172\.(?:1[6-9]|2\d|3[01]))\.\d+\.\d+(?![\d.])", re.I)
ALLOWED = {"someone", "x", "me", "name", "user", "you", "使用者"}


def contract_routes() -> list[tuple[str, str]]:
    """Every method and path of the tables in section 5.3."""
    text = (REPO / "docs" / "ARCHITECTURE.md").read_text(encoding="utf-8")
    text = text[text.index("### 5.3"):text.index("## 6. Browser events")]
    found = []
    for line in text.splitlines():
        m = re.match(r"\| ((?:GET|POST|PUT|PATCH|DELETE)(?:, HEAD)?) (.+?) \| [AL] \|", line)
        if not m:
            continue
        paths = re.findall(r"`([^`]+)`", m.group(2))
        first = paths[0].split("?")[0]
        found.append((m.group(1).split(",")[0], first))
        for more in paths[1:]:                      # `/api/engine/recheck`, `/free`
            found.append((m.group(1).split(",")[0], first.rsplit("/", 1)[0] + more))
    return found


class Complete(AppCase):
    comfy = False

    def test_all_parts_load(self) -> None:
        self.assertEqual(self.app.missing, [])

    def test_files(self) -> None:
        self.assertEqual([f for f in FILES if not (REPO / f).is_file()], [])
        self.assertEqual([m for m in MODULES if not (REPO / "h3tela" / (m.replace(".", "/") + ".py")).is_file()], [])

    def test_routes(self) -> None:
        routes = contract_routes()
        self.assertGreater(len(routes), 100)
        missing = []
        for method, path in routes:
            path = re.sub(r"\{path\*\}", "a/b.png", path)
            path = path.replace("{ws}", "t2v").replace("{src}", "output").replace("{n}", "1").replace("{id}", "0" * 16)
            reply = self.http.call(method, path, {})
            if reply.code in ("no_route", "method") or reply.status == 405:
                missing.append(f"{method} {path}")
            self.assertNotEqual(reply.status, 500, (method, path, reply))
        self.assertEqual(missing, [])


class Repo(unittest.TestCase):
    def sources(self, *suffixes: str):
        for path in REPO.rglob("*"):
            parts = path.relative_to(REPO).parts
            if path.suffix in suffixes and not {"data", "venv", ".venv", "__pycache__", ".git", "node_modules"} & set(parts[:1]) \
                    and parts[:2] != ("skills", "feihou") and "__pycache__" not in parts:
                yield path, path.relative_to(REPO).as_posix()

    def test_standard_library_only(self) -> None:
        wrong = []
        for path, name in self.sources(".py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                names = [a.name for a in node.names] if isinstance(node, ast.Import) else \
                    [node.module or ""] if isinstance(node, ast.ImportFrom) and not node.level else []
                wrong += [f"{name}: {n}" for n in names if n.split(".")[0] not in sys.stdlib_module_names | {"h3tela", "tests"}]
        self.assertEqual(wrong, [])

    def test_no_private_data(self) -> None:
        wrong = []
        for path, name in self.sources(".py", ".js", ".html", ".css", ".md", ".json", ".bat", ".txt"):
            if name == "config.json":
                continue
            for m in PRIVATE.finditer(path.read_text(encoding="utf-8", errors="replace")):
                user = re.split(r"[\\]+", m.group(0))[-1] if "\\" in m.group(0) else m.group(0)
                if user not in ALLOWED and not (name.startswith("tests/") or name == "docs/ARCHITECTURE.md"):
                    wrong.append(f"{name}: {m.group(0)}")
        self.assertEqual(wrong, [])

    def test_no_print_and_no_mimetypes(self) -> None:
        wrong = []
        for path, name in self.sources(".py"):
            if not name.startswith("h3tela/"):
                continue
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "print":
                    wrong.append(f"{name}:{node.lineno} print")
                if isinstance(node, ast.Import) and any(a.name == "mimetypes" for a in node.names):
                    wrong.append(f"{name}:{node.lineno} mimetypes")
        self.assertEqual(wrong, [])

    def test_no_skill_text_outside_the_skill_folder(self) -> None:
        """Skills belong to their author: whole lines of them must not be copied into our files."""
        lines: set[str] = set()
        for path in (REPO / "skills" / "feihou").rglob("*.md"):
            lines |= {s for line in path.read_text(encoding="utf-8", errors="replace").splitlines() if len(s := line.strip()) >= 60}
        self.assertGreater(len(lines), 500)
        wrong = []
        for path, name in self.sources(".py", ".js", ".md", ".json"):
            if name.startswith(("tests/", "skills/")):
                continue
            wrong += [f"{name}: {s[:50]}" for line in path.read_text(encoding="utf-8").splitlines() if (s := line.strip()) in lines]
        self.assertEqual(wrong, [])

    def test_version(self) -> None:
        version = (REPO / "VERSION").read_text(encoding="utf-8").strip()
        self.assertRegex(version, r"^v\d+\.\d\d\.\d\d$")
        if (REPO / "CHANGELOG.md").exists():
            self.assertIn(version, (REPO / "CHANGELOG.md").read_text(encoding="utf-8"))
