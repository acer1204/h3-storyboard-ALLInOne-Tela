"""The page: no browser dialogs, no missing texts, imports that exist, nothing from outside."""
from __future__ import annotations

import re
import shutil
import subprocess
import unittest
from pathlib import Path

from .base import REPO
from .media import NO_WINDOW
from .parallel import load_tests

STATIC = REPO / "static"
JS = STATIC / "js"
# exports other owners rely on: ARCHITECTURE.md 9.1 and 9.2
CONTRACT = {
    "core/api.js": "ApiError get post put patch del upload fileUrl thumbUrl",
    "core/store.js": "get set on update",
    "core/draft.js": "WS load get on patch replace flush reset apply swapCards setCard unsaved",
    "core/check.js": "get on now watch",
    "core/events.js": "start on poke onReset",
    "core/router.js": "go current on",
    "core/focus.js": "focusField",
    "core/i18n.js": "t has",
    "core/s2t.js": "s2t",
    "core/ui.js": "toast ask sheet menu popover copy busy longPress",
    "core/dom.js": "h $ $$ clear keyed debounce throttle fmtTime fmtBytes fmtDate fmtDur uid",
    "core/icons.js": "icon",
    "core/settings.js": "setSetting deleteSetting",
    "shell/modelbar.js": "mountModels mountLoras",
    "gen/cards.js": "mountCards", "gen/controls.js": "mountControls", "gen/timeline.js": "mountTimeline",
    "gen/stage.js": "mountStage", "gen/player.js": "mountPlayer", "gen/submit.js": "submit issueChip registerAction preview",
    "prompt/panel.js": "mountPrompt", "prompt/editor.js": "mountEditor", "prompt/looks.js": "openLooks writeLooks",
    "prompt/job.js": "mountPromptJob startPromptJob", "records/picker.js": "pick", "records/batch.js": "mountBatch addToBatch",
    "records/compare.js": "openCompare", "records/notify.js": "initNotify", "films/blocks.js": "mountBlocks",
}
VIEWS = ["generate", "md", "story", "rfilm", "packs", "jobs", "history", "library", "models", "engine", "settings", "about"]
EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u26FF\u2705\u274C\u2728\u2B50\uFE0F]")


def code_of(path: Path) -> str:
    """Source without comments (strings are kept)."""
    text = path.read_text(encoding="utf-8")
    pattern = r"""("(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|`(?:\\.|[^`\\])*`)|/\*.*?\*/|(?<![:\\/"'(,=])//[^\n]*"""
    return re.sub(pattern, lambda m: m.group(1) or " ", text, flags=re.S)


def exports(text: str) -> set[str]:
    names = set(re.findall(r"export\s+(?:async\s+)?(?:function\*?|class)\s+([\w$]+)", text))
    for line in re.findall(r"export\s+(?:const|let|var)\s+([^;\n]+)", text):
        found = re.match(r"\{([^}]*)\}", line)
        names |= {n.split(":")[-1].strip() for n in found.group(1).split(",")} if found else \
            set(re.findall(r"(?:^|,\s*)([\w$]+)\s*=(?!=|>)", line))
    for block in re.findall(r"export\s*\{([^}]*)\}", text):
        names |= {part.split(" as ")[-1].strip() for part in block.split(",") if part.strip()}
    if re.search(r"export\s+default", text):
        names.add("default")
    return names


@unittest.skipUnless((JS / "main.js").exists(), "no page yet")
class Page(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.files = {p.relative_to(JS).as_posix(): code_of(p) for p in sorted(JS.rglob("*.js"))}
        cls.exports = {name: exports(text) for name, text in cls.files.items()}

    def bad(self, found: list[str]) -> None:
        self.assertEqual(found, [], "\n" + "\n".join(found))

    def test_no_browser_dialogs(self) -> None:
        wrong = []
        for name, text in self.files.items():
            for m in re.finditer(r"(?<![\w.$])((?:window|globalThis|self)\s*\.\s*)?(alert|confirm|prompt)\s*\(", text):
                ours = re.search(rf"\b(?:const|let|var|function)\s+{m.group(2)}\b|import\s*\{{[^}}]*\b{m.group(2)}\b", text)
                if m.group(1) or not ours:              # a local function may have such a name
                    wrong.append(f"{name}: {m.group(0)}")
        self.bad(wrong)

    def test_every_text_exists(self) -> None:
        texts: dict[str, str] = {}
        double = []
        for name in self.files:
            if name.startswith("i18n/"):
                for m in re.finditer(r'(?m)(?:^|[{,])\s*"([\w.\-]+)"\s*:\s*(?="|`|\')', self.files[name]):
                    if m.group(1) in texts:
                        double.append(f"{m.group(1)}: {texts[m.group(1)]} and {name}")
                    texts[m.group(1)] = name
        self.assertGreater(len(texts), 300)
        missing = []
        for name, text in self.files.items():
            if name.startswith("i18n/"):
                continue
            missing += [f"{name}: {k}" for k in re.findall(r"(?<![\w.$])t\(\s*[\"']([^\"']+)[\"']", text) if k not in texts]
            for lead in re.findall(r"(?<![\w.$])t\(\s*`([\w.\-]*)\$\{", text):
                if lead and not any(k.startswith(lead) for k in texts) and f"has(`{lead}" not in text:
                    missing.append(f"{name}: {lead}…")
        self.bad(sorted(set(missing)))
        self.bad(double)

    def test_imports_exist(self) -> None:
        wrong = []
        for name, text in self.files.items():
            pattern = r"(?:import|export)\s+([\w$*{}\s,]+?)\s+from\s+[\"']([^\"']+)[\"']|import\s*\(\s*[\"']([^\"']+)[\"']\s*\)|import\s+[\"']([^\"']+)[\"']"
            for m in re.finditer(pattern, text):
                target = m.group(2) or m.group(3) or m.group(4)
                path = (STATIC.parent / target.lstrip("/")) if target.startswith("/static/") else \
                    ((JS / name).parent / target if target.startswith(".") else None)
                if path is None:
                    wrong.append(f"{name}: {target} is not a path of ours")
                    continue
                path = path.resolve()
                if not path.is_file():
                    wrong.append(f"{name}: {target} does not exist")
                    continue
                there = self.exports.get(path.relative_to(JS.resolve()).as_posix(), set())
                for part in re.findall(r"\{([^}]*)\}", m.group(1) or ""):
                    for item in part.split(","):
                        item = item.split(" as ")[0].strip()
                        if item and item not in there:
                            wrong.append(f"{name}: {target} has no {item}")
        self.bad(wrong)

    def test_contract_exports(self) -> None:
        self.bad([f"{name}: {item}" for name, items in CONTRACT.items() for item in items.split()
                  if item not in self.exports.get(name, set())])
        self.bad([v for v in VIEWS if f"views/{v}.js" not in self.files])

    def test_nothing_from_outside(self) -> None:
        wrong = []
        pages = {p.relative_to(STATIC).as_posix(): p.read_text(encoding="utf-8")
                 for p in STATIC.rglob("*") if p.suffix in (".html", ".css", ".svg")}
        for name, text in pages.items():
            wrong += [f"{name}: {u}" for u in re.findall(r"""(?:src|href)\s*=\s*["'](https?:[^"']+)|url\(\s*["']?(https?:[^)"']+)|@import[^;]+""",
                                                         text) if any(u)]
        for name, text in self.files.items():
            wrong += [f"{name}: {u}" for u in re.findall(r"""(?:import|fetch|Worker)\s*\(?\s*["'`](https?:[^"'`]+)""", text)]
            wrong += [f"{name}: {u}" for u in re.findall(r"\b(randomUUID|crypto\.subtle|eval\s*\(|new Function|document\.write)", text)]
        self.bad(wrong)

    def test_no_emoji(self) -> None:
        self.bad([f"{p.relative_to(REPO)}: {m.group(0)!r}" for folder in (STATIC, REPO / "h3tela", REPO / "docs")
                  for p in folder.rglob("*") if p.suffix in (".js", ".html", ".css", ".py", ".md")
                  for m in EMOJI.finditer(p.read_text(encoding="utf-8"))])

    @unittest.skipUnless(shutil.which("node"), "node is only used for this syntax check")
    def test_syntax(self) -> None:
        script = ("const fs=require('fs'),vm=require('vm');let bad=0;for(const f of process.argv.slice(1)){try{"
                  "new vm.SourceTextModule(fs.readFileSync(f,'utf8'),{identifier:f})}catch(e){bad=1;console.log(f+': '+e.message)}}"
                  "process.exit(bad)")
        done = subprocess.run(["node", "--experimental-vm-modules", "--no-warnings", "-e", script,
                               *[str(JS / n) for n in self.files]], capture_output=True, text=True, encoding="utf-8", **NO_WINDOW)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
