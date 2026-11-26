#!/usr/bin/env python3
"""apifix: find code that will break when an AI API provider retires models or endpoints.

Usage:
  python3 apifix.py scan <repo_dir> [--before YYYY-MM-DD] [--format text|json|github]
  python3 apifix.py fix  <repo_dir> [--before YYYY-MM-DD]   # rewrites the safe model ids in place

Data comes from rules/*.json (one file per provider, with the official source and check date).
Only exact model-id tokens are matched, so "gpt-5" never matches "gpt-5.1" or "gpt-5-mini".
"""
import argparse
import datetime as dt
import fnmatch
import json
import os
import re
import sys

__version__ = "0.2.0"

HERE = os.path.dirname(os.path.abspath(__file__))
SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build", ".next", "vendor",
             ".tox", ".mypy_cache", ".pytest_cache", "site-packages"}
TEXT_EXT = {".py", ".js", ".ts", ".tsx", ".jsx", ".mjs", ".cjs", ".go", ".rb", ".java", ".kt", ".kts", ".scala",
            ".cs", ".php", ".rs", ".swift", ".dart", ".ex", ".exs", ".vue", ".svelte", ".json", ".jsonc",
            ".yaml", ".yml", ".toml", ".env", ".ini", ".cfg", ".conf", ".tf", ".hcl", ".sql", ".md", ".mdx",
            ".txt", ".rst", ".snap", ".sh", ".ipynb", ".html", ".prompt"}
DOC_EXT = {".md", ".mdx", ".txt", ".rst", ".snap"}  # reported, never rewritten automatically
MAX_BYTES = 2_000_000

# A model id is a whole token. Allowed before it: start, quotes, spaces, "/" (e.g. "openai/gpt-5" in
# LiteLLM/OpenRouter style ids). Not allowed before it: id characters or "." (Bedrock "anthropic.claude-...").
LEFT = r"(?<![A-Za-z0-9_.\-])"
# Not allowed after it: id characters, "@" (Vertex "claude-...@20250929") or a "." that continues an id
# ("gpt-5.1"). A sentence-ending "." is fine.
RIGHT = r"(?![A-Za-z0-9_\-@]|\.[A-Za-z0-9])"


def load_rules(path):
    """path is one rules JSON file or a directory of them (one per provider)."""
    if os.path.isdir(path):
        paths = sorted(os.path.join(path, n) for n in os.listdir(path) if n.endswith(".json"))
    else:
        paths = [path]
    sources, rules = [], []
    for p in paths:
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
        sources.append(data)
        for e in data["entries"]:
            for old, new in e["map"].items():
                rules.append({"old": old, "new": new, "shutdown": e["shutdown"], "kind": e["kind"],
                              "note": e.get("note", ""), "review": bool(e.get("review", False)),
                              "review_if": re.compile(e["review_if"]) if e.get("review_if") else None,
                              "provider": data["provider"]})
    meta = {"provider": "/".join(d["provider"] for d in sources),
            "source": "; ".join(d["source"] for d in sources),
            "checked": min(d["checked"] for d in sources)}
    # Longest ids first so "gpt-5-mini-2025-08-07" wins over "gpt-5".
    rules.sort(key=lambda r: -len(r["old"]))
    return meta, rules


def resolve_chain(rules, model_id):
    """Follow replacement chains (A -> B, and B retires later -> C).

    Returns (final_id or None, list of rules walked). final_id is None when some step has no replacement.
    """
    by_old = {r["old"]: r for r in rules if r["kind"] == "model"}
    walked, cur = [], model_id
    while cur in by_old and by_old[cur] not in walked:
        r = by_old[cur]
        walked.append(r)
        if r["new"] is None:
            return None, walked
        cur = r["new"]
    return cur, walked


def pattern_for(rule):
    if rule["kind"] == "endpoint":
        return re.compile(re.escape(rule["old"]) + r"(?![A-Za-z0-9_\-])")
    return re.compile(LEFT + re.escape(rule["old"]) + RIGHT)


IGNORE_FILE = ".apifixignore"
INLINE_IGNORE = re.compile(r"apifix:\s*ignore")


def load_ignore(root):
    """Glob patterns (one per line, relative to root, "#" comments) from <root>/.apifixignore."""
    try:
        with open(os.path.join(root, IGNORE_FILE), encoding="utf-8") as f:
            return [ln.strip().rstrip("/") for ln in f if ln.strip() and not ln.lstrip().startswith("#")]
    except OSError:
        return []


def is_ignored(rel, patterns):
    parts = rel.split("/")
    prefixes = ["/".join(parts[:i]) for i in range(1, len(parts) + 1)]
    return any(fnmatch.fnmatch(p, pat) for pat in patterns for p in prefixes)


def iter_files(root):
    patterns = load_ignore(root)
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for name in sorted(filenames):
            ext = os.path.splitext(name)[1].lower()
            if ext in TEXT_EXT or name.startswith(".env"):
                path = os.path.join(dirpath, name)
                if not is_ignored(os.path.relpath(path, root).replace(os.sep, "/"), patterns):
                    yield path


def read_lines(path):
    """Lines split on "\\n" only, with any "\\r" kept, so scan and fix agree on line numbers and CRLF survives."""
    if os.path.getsize(path) > MAX_BYTES:
        return None
    try:
        with open(path, encoding="utf-8", newline="") as f:
            return f.read().split("\n")
    except (UnicodeDecodeError, OSError):
        return None


def scan(root, rules, before=None, today=None):
    today = today or dt.date.today()
    compiled = [(r, pattern_for(r)) for r in rules if before is None or r["shutdown"] <= before]
    findings = []
    for path in iter_files(root):
        lines = read_lines(path)
        if lines is None:
            continue
        is_doc = os.path.splitext(path)[1].lower() in DOC_EXT
        text = "\n".join(lines)
        for i, line in enumerate(lines, 1):
            if INLINE_IGNORE.search(line):
                continue
            taken = []  # spans already claimed by a longer id on this line
            for rule, pat in compiled:
                for m in pat.finditer(line):
                    if any(m.start() < e and s < m.end() for s, e in taken):
                        continue
                    taken.append((m.start(), m.end()))
                    if rule["kind"] == "model":
                        final, walked = resolve_chain(rules, rule["old"])
                    else:
                        final, walked = rule["new"], [rule]
                    notes = [w["note"] for w in walked if w["note"]]
                    fine_tuned = line[max(0, m.start() - 3):m.start()] == "ft:"
                    if fine_tuned:
                        notes.insert(0, "Fine-tuned model: it shuts down with its base model; retrain on the replacement.")
                    needs_review = fine_tuned or any(w["review"] or (w["review_if"] and w["review_if"].search(text))
                                       for w in walked)
                    findings.append({
                        "file": os.path.relpath(path, root).replace(os.sep, "/"), "line": i, "col": m.start() + 1,
                        "found": rule["old"], "replace_with": final, "shutdown": rule["shutdown"],
                        "days_left": (dt.date.fromisoformat(rule["shutdown"]) - today).days,
                        "provider": rule["provider"], "kind": rule["kind"], "note": " ".join(notes),
                        "code": line.strip()[:160],
                        "auto_fixable": rule["kind"] == "model" and final is not None and not needs_review
                                        and not is_doc,
                    })
    findings.sort(key=lambda f: (f["shutdown"], f["file"], f["line"], f["col"]))
    return findings


def apply_fixes(root, findings):
    by_file = {}
    for f in findings:
        if f["auto_fixable"]:
            by_file.setdefault(f["file"], []).append(f)
    changed = 0
    for rel, items in by_file.items():
        path = os.path.join(root, rel)
        lines = read_lines(path)
        # Right-to-left within a line so columns stay valid.
        for f in sorted(items, key=lambda x: (x["line"], x["col"]), reverse=True):
            ln = lines[f["line"] - 1]
            s = f["col"] - 1
            if ln[s:s + len(f["found"])] == f["found"]:
                lines[f["line"] - 1] = ln[:s] + f["replace_with"] + ln[s + len(f["found"]):]
                changed += 1
        with open(path, "w", encoding="utf-8", newline="") as fh:
            fh.write("\n".join(lines))
    return changed


def report(findings, meta, out=None):
    out = out or sys.stdout
    if not findings:
        print(f"No retiring {meta['provider']} models or endpoints found. (data checked {meta['checked']})", file=out)
        return
    n_fix = sum(f["auto_fixable"] for f in findings)
    print(f"{len(findings)} call sites will break ({n_fix} AUTO-FIX, {len(findings) - n_fix} REVIEW). "
          f"Data checked {meta['checked']}.\n", file=out)
    for f in findings:
        tag = "AUTO-FIX" if f["auto_fixable"] else "REVIEW"
        repl = f["replace_with"] or "(no drop-in replacement)"
        when = f"{f['days_left']}d" if f["days_left"] >= 0 else "ALREADY RETIRED"
        print(f"[{f['shutdown']}, {when}] {f['file']}:{f['line']}  {f['found']} -> {repl}  [{tag}]", file=out)
        print(f"    {f['code']}", file=out)
        if f["note"]:
            print(f"    note: {f['note']}", file=out)


def github_annotations(findings, root=".", out=None):
    """GitHub Actions workflow commands: each finding shows up inline on the PR diff."""
    out = out or sys.stdout
    def esc(s):
        return s.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    for f in findings:
        level = "error" if f["days_left"] <= 30 else "warning"
        repl = f["replace_with"] or "no drop-in replacement"
        msg = f"{f['found']} is retired on {f['shutdown']}. Replace with {repl}."
        if f["note"]:
            msg += " " + f["note"]
        path = os.path.relpath(os.path.join(root, f["file"])).replace(os.sep, "/")
        print(f"::{level} file={path},line={f['line']},col={f['col']},title=apifix::{esc(msg)}", file=out)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["scan", "fix"])
    ap.add_argument("repo")
    ap.add_argument("--before", help="only shutdowns on or before this date (YYYY-MM-DD)")
    ap.add_argument("--format", choices=["text", "json", "github"], default="text")
    ap.add_argument("--json", action="store_true", help="same as --format json")
    ap.add_argument("--rules", default=os.path.join(HERE, "rules"))
    ap.add_argument("--version", action="version", version=f"apifix {__version__}")
    a = ap.parse_args(argv)
    if a.before:
        dt.date.fromisoformat(a.before)  # fail fast on a bad date
    meta, rules = load_rules(a.rules)
    findings = scan(a.repo, rules, a.before)
    if a.cmd == "fix":
        n = apply_fixes(a.repo, findings)
        print(f"Rewrote {n} model ids. Items marked REVIEW were left for a human:")
        report([f for f in findings if not f["auto_fixable"]], meta)
        return 0
    fmt = "json" if a.json else a.format
    if fmt == "json":
        json.dump(findings, sys.stdout, indent=2)
        print()
    elif fmt == "github":
        github_annotations(findings, a.repo)
        report(findings, meta)
    else:
        report(findings, meta)
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
