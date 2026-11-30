#!/usr/bin/env python3
"""Quality and performance metrics, written as markdown (docs/METRICS.md).

Quality, over the corpus (tests/corpus/*.jsonl):
- detection precision / recall: a finding is (found id) per case, counted as a multiset.
- classification: of the findings both sides agree on, how often AUTO-FIX vs REVIEW matches.
- auto-fix correctness: of cases where apifix changed the file, how often the output equals `expected`.
- dangerous fixes: apifix changed a file the case says must not change, or changed it differently.
- review rate.
Performance: synthetic repos of 100 / 1,000 / 10,000 files (mixed languages, 10% with findings),
wall time and peak memory (ru_maxrss of a child process) for scan and fix.

Usage: python3 tests/metrics.py [--out docs/METRICS.md] [--skip-perf]
"""
import argparse
import collections
import datetime as dt
import json
import os
import platform
import random
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))
import apifix  # noqa: E402
import run_corpus  # noqa: E402

TODAY = dt.date(2026, 11, 26)


def corpus_files(holdout):
    import glob
    return sorted(p for p in glob.glob(os.path.join(ROOT, "tests", "corpus", "*.jsonl"))
                  if os.path.basename(p).startswith("holdout") == holdout)


def quality(files):
    cases, _ = run_corpus.load(files)
    _, rules = apifix.load_rules(os.path.join(ROOT, "rules"))
    tp = fp = fn = agree = cls_ok = 0
    changed = changed_ok = dangerous = 0
    n_found = n_review = 0
    by_src = collections.defaultdict(lambda: [0, 0])
    dangerous_ids = []
    for c in cases:
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, c["path"])
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-8", newline="") as f:
                f.write(c["input"])
            findings = apifix.scan(d, rules, today=TODAY)
            apifix.apply_fixes(d, findings)
            with open(p, encoding="utf-8", newline="") as f:
                after = f.read()
        got = collections.Counter(f["found"] for f in findings)
        want = collections.Counter(f["found"] for f in c["expect_findings"])
        tp += sum((got & want).values())
        fp += sum((got - want).values())
        fn += sum((want - got).values())
        g_cls = collections.Counter((f["found"], f["auto_fixable"]) for f in findings)
        w_cls = collections.Counter((f["found"], f["auto_fixable"]) for f in c["expect_findings"])
        both = sum((got & want).values())
        agree += both
        cls_ok += min(both, sum((g_cls & w_cls).values()))
        n_found += len(findings)
        n_review += sum(not f["auto_fixable"] for f in findings)
        expected = c.get("expected", c["input"])
        if after != c["input"]:
            changed += 1
            if after == expected:
                changed_ok += 1
            else:
                dangerous += 1
                dangerous_ids.append(c["id"])
        by_src[c["_src"]][0] += 1
        by_src[c["_src"]][1] += (sorted(g_cls.elements()) == sorted(w_cls.elements()) and after == expected)
    return {
        "cases": len(cases), "precision": tp / max(1, tp + fp), "recall": tp / max(1, tp + fn),
        "tp": tp, "fp": fp, "fn": fn, "classification": cls_ok / max(1, agree),
        "changed": changed, "changed_ok": changed_ok, "dangerous": dangerous, "dangerous_ids": dangerous_ids,
        "review_rate": n_review / max(1, n_found), "findings": n_found, "by_src": dict(by_src),
        "decided": sum(1 for c in cases if c.get("decided")),
    }


SNIPPETS = {
    ".py": ['resp = client.responses.create(model="{m}", input=q)\n',
            'msg = client.messages.create(model="claude-sonnet-4-5", temperature=0.2, max_tokens=9)\n'],
    ".ts": ['const r = await client.chat.completions.create({{ model: "{m}", messages }});\n'],
    ".yaml": ["model: {m}\n"],
    ".json": ['{{"model": "{m}", "x": 1}}\n'],
    ".go": ['req := openai.Request{{Model: "{m}"}}\n'],
}
FILLER = {".py": "def f{i}(x):\n    return x * {i}\n", ".ts": "export const v{i} = {i};\n",
          ".yaml": "k{i}: {i}\n", ".json": '{{"k{i}": {i}}}\n', ".go": "var v{i} = {i}\n"}


def make_repo(d, n_files, lines=60, seed=7):
    rnd = random.Random(seed)
    exts = list(SNIPPETS)
    for i in range(n_files):
        ext = exts[i % len(exts)]
        sub = os.path.join(d, f"pkg{i % 50}")
        os.makedirs(sub, exist_ok=True)
        body = [FILLER[ext].format(i=k) for k in range(lines)]
        if i % 10 == 0:
            body.insert(rnd.randrange(len(body)), rnd.choice(SNIPPETS[ext]).format(m=rnd.choice(["gpt-5", "o3", "gpt-5-mini"])))
        if ext == ".json":
            body = ['{"items": [' + ",".join(b.strip() for b in body) + "]}\n"]
        with open(os.path.join(sub, f"f{i}{ext}"), "w") as f:
            f.writelines(body)


CHILD = r"""
import resource, sys, time, datetime as dt
sys.path.insert(0, sys.argv[1])
import apifix
m, r = apifix.load_rules(sys.argv[1] + "/rules")
t = time.perf_counter()
f = apifix.scan(sys.argv[2], r, today=dt.date(2026, 11, 26))
t_scan = time.perf_counter() - t
t = time.perf_counter()
n = apifix.apply_fixes(sys.argv[2], f) if sys.argv[3] == "fix" else 0
t_fix = time.perf_counter() - t
print(len(f), n, round(t_scan, 3), round(t_fix, 3), resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024)
"""


def perf():
    rows = []
    for n in (100, 1000, 10000):
        with tempfile.TemporaryDirectory() as d:
            make_repo(d, n)
            size = sum(os.path.getsize(os.path.join(a, b)) for a, _, fs in os.walk(d) for b in fs)
            out = subprocess.run([sys.executable, "-I", "-c", CHILD, ROOT, d, "fix"], capture_output=True,
                                 text=True, check=True).stdout.split()
            rows.append({"files": n, "mb": size / 1e6, "findings": int(out[0]), "fixed": int(out[1]),
                         "scan_s": float(out[2]), "fix_s": float(out[3]), "rss_mb": int(out[4])})
    # one large, dense file
    with tempfile.TemporaryDirectory() as d:
        with open(os.path.join(d, "big.py"), "w") as f:
            for k in range(20000):
                f.write(f'r{k} = client.messages.create(model="claude-sonnet-4-5", temperature=0.{k % 9}, max_tokens=5)\n')
        out = subprocess.run([sys.executable, "-I", "-c", CHILD, ROOT, d, "fix"], capture_output=True,
                             text=True, check=True).stdout.split()
        rows.append({"files": "1 (20,000 codemod calls)", "mb": os.path.getsize(os.path.join(d, "big.py")) / 1e6,
                     "findings": int(out[0]), "fixed": int(out[1]), "scan_s": float(out[2]),
                     "fix_s": float(out[3]), "rss_mb": int(out[4])})
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join(ROOT, "docs", "METRICS.md"))
    ap.add_argument("--skip-perf", action="store_true")
    a = ap.parse_args()
    q = quality(corpus_files(False))
    h = quality(corpus_files(True)) if corpus_files(True) else None
    lines = [f"# apifix metrics (v{apifix.__version__}, generated {dt.date.today().isoformat()})", "",
             f"Environment: Python {platform.python_version()}, {platform.system()} {platform.machine()}, "
             f"{os.cpu_count()} CPUs. Regenerate with `python3 tests/metrics.py`.", "",
             "## Quality (corpus)", "",
             f"Corpus: {q['cases']} cases written from the spec by separate agents. Expectations were not "
             f"taken from apifix output; {q['decided']} were changed after analysis and are marked `decided: cycle-N`, "
             "for Tal to review (docs/POLICY_DECISIONS.md).", "",
             "| Metric | Value |", "|---|---|",
             f"| Detection precision | {q['precision']:.3f} ({q['tp']} correct, {q['fp']} false positives) |",
             f"| Detection recall | {q['recall']:.3f} ({q['fn']} missed) |",
             f"| AUTO-FIX vs REVIEW agreement | {q['classification']:.3f} |",
             f"| Files changed by fix | {q['changed']} |",
             f"| ...exactly as expected | {q['changed_ok']} |",
             f"| **Dangerous fixes** (file changed but not as expected) | **{q['dangerous']}** {' '.join(q['dangerous_ids'])} |",
             f"| Review rate (share of findings left to a person) | {q['review_rate']:.1%} of {q['findings']} |",
             "", "| Corpus file | Pass |", "|---|---|"]
    lines += [f"| {k} | {v[1]}/{v[0]} |" for k, v in sorted(q["by_src"].items())]
    if h:
        lines += ["", "## Holdout (never used for tuning)", "",
                  f"{h['cases']} cases in two rounds, written by agents that did not see the tool's code or output. "
                  "**First measurements, before any fix: cycle 2 183/200 (4 dangerous fixes), cycle 3 237/250 "
                  "(94.8%)** (see HOLDOUT_BASELINE.md). The numbers below are after the fixes, so these sets are "
                  "no longer clean holdouts.", "",
                  "| Metric | Value |", "|---|---|",
                  f"| Detection precision | {h['precision']:.3f} ({h['tp']} correct, {h['fp']} false positives) |",
                  f"| Detection recall | {h['recall']:.3f} ({h['fn']} missed) |",
                  f"| AUTO-FIX vs REVIEW agreement | {h['classification']:.3f} |",
                  f"| Files changed exactly as expected | {h['changed_ok']} of {h['changed']} |",
                  f"| **Different from expected** (wrong or disputed fix) | **{h['dangerous']}** {' '.join(h['dangerous_ids'])} |",
                  f"| Review rate | {h['review_rate']:.1%} of {h['findings']} |"]
        lines += [f"| {k} pass | {v[1]}/{v[0]} |" for k, v in sorted(h["by_src"].items())]
    if not a.skip_perf:
        lines += ["", "## Performance (scan + fix, one process)", "",
                  "Synthetic repos: .py/.ts/.yaml/.json/.go files of ~60 lines, 10% with a retiring id.", "",
                  "| Files | Size MB | Findings | Fixed | Scan s | Fix s | Peak RSS MB |", "|---|---:|---:|---:|---:|---:|---:|"]
        for r in perf():
            lines.append(f"| {r['files']} | {r['mb']:.1f} | {r['findings']} | {r['fixed']} | {r['scan_s']} | "
                         f"{r['fix_s']} | {r['rss_mb']} |")
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print("\n".join(lines))
    return 1 if q["dangerous"] else 0  # holdout disagreements are triaged, not a hard gate


if __name__ == "__main__":
    sys.exit(main())
