#!/usr/bin/env python3
"""Run apifix over the test corpus (tests/corpus/*.jsonl) and compare with the expected results.

Each JSONL line is one case:
  {"id": "py-openai-001", "path": "src/app.py", "input": "<file before>",
   "expected": "<file after `apifix fix`>",            # omit or equal to input when nothing should change
   "expect_findings": [{"found": "gpt-5", "auto_fixable": true}, ...],
   "why": "one line on what this case checks", "policy_question": false}

Usage:
  python3 tests/run_corpus.py                      # run everything, print a summary
  python3 tests/run_corpus.py --validate FILE...   # only check the format of the files
  python3 tests/run_corpus.py --out results.json   # also write per-case results
"""
import argparse
import collections
import glob
import json
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import apifix  # noqa: E402

REQUIRED = {"id": str, "path": str, "input": str, "expect_findings": list}


def load(paths):
    cases, errors = [], []
    for p in paths:
        with open(p, encoding="utf-8") as f:
            for n, line in enumerate(f, 1):
                if not line.strip():
                    continue
                try:
                    c = json.loads(line)
                except json.JSONDecodeError as e:
                    errors.append(f"{p}:{n}: bad JSON: {e}")
                    continue
                for k, t in REQUIRED.items():
                    if not isinstance(c.get(k), t):
                        errors.append(f"{p}:{n}: '{k}' missing or not {t.__name__}")
                if c.get("path", "").startswith(("/", "..")) or "\\" in c.get("path", ""):
                    errors.append(f"{p}:{n}: path must be relative with forward slashes")
                for fnd in c.get("expect_findings") or []:
                    if not (isinstance(fnd, dict) and isinstance(fnd.get("found"), str)
                            and isinstance(fnd.get("auto_fixable"), bool)):
                        errors.append(f"{p}:{n}: each expect_findings item needs found (str) and auto_fixable (bool)")
                c["_src"] = os.path.basename(p)
                cases.append(c)
    ids = collections.Counter(c.get("id") for c in cases)
    errors += [f"duplicate id: {i}" for i, k in ids.items() if k > 1]
    return cases, errors


def run_case(case, rules, today):
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, case["path"])
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write(case["input"])
        try:
            findings = apifix.scan(d, rules, today=today)
            apifix.apply_fixes(d, findings)
            with open(path, encoding="utf-8", newline="") as f:
                after = f.read()
        except Exception as e:  # a crash is a result too
            return {"id": case["id"], "ok": False, "crash": f"{type(e).__name__}: {e}"}
    got = sorted((f["found"], f["auto_fixable"]) for f in findings)
    want = sorted((f["found"], f["auto_fixable"]) for f in case["expect_findings"])
    expected = case.get("expected", case["input"])
    res = {"id": case["id"], "src": case["_src"], "findings_ok": got == want, "output_ok": after == expected}
    res["ok"] = res["findings_ok"] and res["output_ok"]
    if not res["ok"]:
        res.update({"why": case.get("why", ""), "policy_question": case.get("policy_question", False),
                    "path": case["path"], "input": case["input"], "expected": expected, "got_output": after,
                    "want_findings": want, "got_findings": got,
                    "got_details": [{k: f[k] for k in ("found", "replace_with", "auto_fixable", "review_reason",
                                                         "changes", "line")} for f in findings]})
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="*")
    ap.add_argument("--validate", action="store_true")
    ap.add_argument("--out")
    ap.add_argument("--today", default="2026-11-26")
    ap.add_argument("--min-pass", type=int, help="exit 0 when at least this many cases pass (known gaps)")
    a = ap.parse_args()
    # holdout-*.jsonl is measured separately (tests/metrics.py) and never used to tune the tool.
    files = a.files or sorted(p for p in glob.glob(os.path.join(ROOT, "tests", "corpus", "*.jsonl"))
                              if not os.path.basename(p).startswith("holdout-"))
    cases, errors = load(files)
    if errors:
        print("\n".join(errors))
        return 2
    if a.validate:
        print(f"OK: {len(cases)} cases in {len(files)} files")
        return 0
    import datetime as dt
    _, rules = apifix.load_rules(os.path.join(ROOT, "rules"))
    results = [run_case(c, rules, dt.date.fromisoformat(a.today)) for c in cases]
    by_src = collections.defaultdict(lambda: [0, 0])
    for r in results:
        by_src[r.get("src", "?")][0] += 1
        by_src[r.get("src", "?")][1] += r["ok"]
    for src, (n, ok) in sorted(by_src.items()):
        print(f"{src:40s} {ok:4d}/{n:<4d} pass")
    bad = [r for r in results if not r["ok"]]
    print(f"TOTAL {len(results) - len(bad)}/{len(results)} pass, {sum('crash' in r for r in results)} crashes")
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump(bad, f, indent=1)
    if a.min_pass is not None:
        return 0 if len(results) - len(bad) >= a.min_pass else 1
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
