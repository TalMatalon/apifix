#!/usr/bin/env python3
"""apifix: find code that will break when an API provider retires models or endpoints.

Usage:
  python3 apifix.py scan <repo_dir> [--before YYYY-MM-DD] [--json]
  python3 apifix.py fix  <repo_dir> [--before YYYY-MM-DD]   # rewrites model ids in place

Data comes from rules/*.json (one file per provider, official source + check date).
Only exact model-id tokens are matched, so "gpt-5" never matches "gpt-5.1" or "gpt-5-mini".
"""
import argparse
import datetime as dt
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build", ".next", "vendor"}
TEXT_EXT = {".py", ".js", ".ts", ".tsx", ".jsx", ".mjs", ".cjs", ".go", ".rb", ".java", ".kt", ".cs", ".php",
            ".rs", ".swift", ".json", ".yaml", ".yml", ".toml", ".env", ".ini", ".cfg", ".md", ".txt", ".sh", ".ipynb"}
# A token boundary: not preceded/followed by characters that can be part of a model id.
LEFT = r"(?<![A-Za-z0-9_.\-/])"
RIGHT = r"(?![A-Za-z0-9_.\-])"


def load_rules(path):
    """path is one rules JSON file or a directory of them (one per provider)."""
    paths = sorted(os.path.join(path, n) for n in os.listdir(path) if n.endswith(".json")) if os.path.isdir(path) else [path]
    sources, rules = [], []
    for p in paths:
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
        sources.append(data)
        for e in data["entries"]:
            for old, new in e["map"].items():
                rules.append({"old": old, "new": new, "shutdown": e["shutdown"], "kind": e["kind"],
                              "note": e.get("note", ""), "provider": data["provider"]})
    data = {"provider": "/".join(d["provider"] for d in sources),
            "source": "; ".join(d["source"] for d in sources),
            "checked": min(d["checked"] for d in sources)}
    # Longest ids first so "gpt-5-mini-2025-08-07" wins over "gpt-5".
    rules.sort(key=lambda r: -len(r["old"]))
    return data, rules


def resolve_final(rules, model_id, today):
    """Follow replacement chains (A -> B, B retires later -> C) to the first id that is not retiring."""
    by_old = {r["old"]: r for r in rules}
    seen = set()
    cur = model_id
    while cur in by_old and cur not in seen:
        seen.add(cur)
        nxt = by_old[cur]["new"]
        if nxt is None:
            return None
        cur = nxt
    return cur


def pattern_for(rule):
    if rule["kind"] == "endpoint":
        return re.compile(re.escape(rule["old"]) + RIGHT)
    return re.compile(LEFT + re.escape(rule["old"]) + RIGHT)


def iter_files(root):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for name in filenames:
            ext = os.path.splitext(name)[1].lower()
            if ext in TEXT_EXT or name.startswith(".env"):
                yield os.path.join(dirpath, name)


def scan(root, rules, before=None):
    today = dt.date.today()
    compiled = [(r, pattern_for(r)) for r in rules if before is None or r["shutdown"] <= before]
    findings = []
    for path in iter_files(root):
        try:
            with open(path, encoding="utf-8") as f:
                lines = f.read().splitlines()
        except (UnicodeDecodeError, OSError):
            continue
        for i, line in enumerate(lines, 1):
            taken = []  # spans already claimed by a longer id on this line
            for rule, pat in compiled:
                for m in pat.finditer(line):
                    if any(m.start() < e and s < m.end() for s, e in taken):
                        continue
                    taken.append((m.start(), m.end()))
                    final = resolve_final(rules, rule["old"], today) if rule["kind"] == "model" else rule["new"]
                    findings.append({
                        "file": os.path.relpath(path, root), "line": i, "col": m.start() + 1,
                        "found": rule["old"], "replace_with": final, "shutdown": rule["shutdown"],
                        "days_left": (dt.date.fromisoformat(rule["shutdown"]) - today).days,
                        "kind": rule["kind"], "note": rule["note"], "code": line.strip()[:160],
                        # Docs/prose are reported but never rewritten automatically.
                        "auto_fixable": (rule["kind"] == "model" and final is not None and not rule["note"]
                                         and os.path.splitext(path)[1].lower() not in {".md", ".txt"}),
                    })
    findings.sort(key=lambda f: (f["shutdown"], f["file"], f["line"]))
    return findings


def apply_fixes(root, findings):
    by_file = {}
    for f in findings:
        if f["auto_fixable"]:
            by_file.setdefault(f["file"], []).append(f)
    changed = 0
    for rel, items in by_file.items():
        path = os.path.join(root, rel)
        with open(path, encoding="utf-8") as fh:
            lines = fh.read().split("\n")
        # Right-to-left within a line so columns stay valid.
        for f in sorted(items, key=lambda x: (x["line"], x["col"]), reverse=True):
            ln = lines[f["line"] - 1]
            s = f["col"] - 1
            if ln[s:s + len(f["found"])] == f["found"]:
                lines[f["line"] - 1] = ln[:s] + f["replace_with"] + ln[s + len(f["found"]):]
                changed += 1
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines))
    return changed


def report(findings, data):
    if not findings:
        print(f"No retiring {data['provider']} models or endpoints found. (data checked {data['checked']})")
        return
    print(f"{len(findings)} call sites will break. Source: {data['source']} (checked {data['checked']})\n")
    for f in findings:
        tag = "AUTO-FIX" if f["auto_fixable"] else "REVIEW"
        repl = f["replace_with"] or "(no drop-in replacement)"
        print(f"[{f['shutdown']}, {f['days_left']}d] {f['file']}:{f['line']}  {f['found']} -> {repl}  [{tag}]")
        print(f"    {f['code']}")
        if f["note"]:
            print(f"    note: {f['note']}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["scan", "fix"])
    ap.add_argument("repo")
    ap.add_argument("--before", help="only shutdowns on or before this date (YYYY-MM-DD)")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--rules", default=os.path.join(HERE, "rules"))
    a = ap.parse_args()
    data, rules = load_rules(a.rules)
    findings = scan(a.repo, rules, a.before)
    if a.cmd == "fix":
        n = apply_fixes(a.repo, findings)
        print(f"Rewrote {n} model ids. Items marked REVIEW were left for a human:")
        report([f for f in findings if not f["auto_fixable"]], data)
        return
    if a.json:
        json.dump(findings, sys.stdout, indent=2)
    else:
        report(findings, data)
    sys.exit(1 if findings else 0)


if __name__ == "__main__":
    main()
