#!/usr/bin/env python3
"""apifix: find code that will break when an AI API provider retires models or endpoints, and fix the safe ones.

This file is a launcher, so `python3 apifix.py ...` keeps working with no install. The code lives in the
apifixlib package next to it. Run it with `python3 -I` in CI so the scanned repository can't shadow imports.
Usage: python3 apifix.py --help
"""
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from apifixlib import __version__, SCHEMA_VERSION  # noqa: E402,F401
from apifixlib.apply import apply_fixes, apply_plan, undo  # noqa: E402,F401
from apifixlib.cli import main  # noqa: E402,F401
from apifixlib.discover import MAX_BYTES, iter_files, read_text  # noqa: E402,F401
from apifixlib.plan import scan  # noqa: E402,F401
from apifixlib.report import (github_annotations, github_output, json_report, markdown_report,  # noqa: E402,F401
                              md_cell, report)
from apifixlib.rules import load_rules, resolve_chain  # noqa: E402,F401

if __name__ == "__main__":
    sys.exit(main())
