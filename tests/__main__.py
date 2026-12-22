"""python -m tests [name ...]: runs all suites, or the named ones, in several processes.

A name is a module, class or test below tests: `test_jobs`, `test_md.Parse`.
"""
from __future__ import annotations

import sys
import unittest

from . import parallel


def main(names: list[str]) -> int:
    loader = unittest.TestLoader()
    if names:
        found = loader.loadTestsFromNames([n if n.startswith("tests.") else f"tests.{n}" for n in names])
        suite = parallel.stand_ins(found)
    else:
        suite = loader.discover(str(parallel.REPO / "tests"), top_level_dir=str(parallel.REPO))
    return 0 if unittest.TextTestRunner().run(suite).wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
