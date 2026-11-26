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
import html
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
                              "codemod": e.get("codemod"),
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


# ---------------------------------------------------------------------------------------------
# Call-site codemods. A rename alone is not always enough: newer Claude models reject
# temperature/top_p/top_k, and o3-pro's replacement needs reasoning.mode "pro". When the model id
# is the value of a `model` argument, we can edit the other arguments of that same call.

HASH_COMMENT_EXT = {".py", ".rb", ".sh", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf", ".env", ".ex", ".exs"}
KEY_RE = re.compile(r"""\s*(?:\*\*)?["']?([A-Za-z_][A-Za-z0-9_]*)["']?\s*(=(?!=)|:)""")


def structure(text, ext):
    """Brackets and commas outside strings and comments.

    Returns (pairs, commas): pairs maps an opening bracket offset to its closing offset,
    commas maps an opening bracket offset to the offsets of its top-level commas.
    """
    hash_comments = ext in HASH_COMMENT_EXT
    pairs, commas, stack = {}, {}, []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c in "\"'`":
            q3 = text[i:i + 3]
            if ext == ".py" and q3 in ('"""', "'''"):
                j = text.find(q3, i + 3)
                i = n if j < 0 else j + 3
                continue
            j = i + 1
            while j < n and text[j] != c:
                if text[j] == "\\":
                    j += 1
                elif text[j] == "\n" and c != "`":
                    break
                j += 1
            i = j + 1
            continue
        if (c == "#" and hash_comments) or (c == "/" and text[i:i + 2] == "//" and not hash_comments):
            j = text.find("\n", i)
            i = n if j < 0 else j
            continue
        if c == "/" and text[i:i + 2] == "/*" and not hash_comments:
            j = text.find("*/", i + 2)
            i = n if j < 0 else j + 2
            continue
        if c in "([{":
            stack.append(i)
            commas[i] = []
        elif c in ")]}":
            if stack:
                pairs[stack.pop()] = i
        elif c == "," and stack:
            commas[stack[-1]].append(i)
        i += 1
    return pairs, commas


def call_items(text, pairs, commas, pos):
    """The argument/property list that directly contains offset pos.

    Returns (open, close, items) where items are [start, end) spans between top-level commas,
    or None when pos is not inside a ( or { list.
    """
    best = None
    for o, c in pairs.items():
        if o < pos < c and text[o] in "({" and (best is None or o > best):
            best = o
    if best is None:
        return None
    close = pairs[best]
    bounds = [best] + commas.get(best, []) + [close]
    items = [(bounds[k] + 1, bounds[k + 1]) for k in range(len(bounds) - 1)]
    return best, close, items


def item_key(text, span):
    m = KEY_RE.match(text, span[0], span[1])
    return (m.group(1), m.group(2)) if m else (None, None)


def callee_before(text, open_pos, pairs):
    """Text of the function being called, e.g. 'client.responses.create'.

    For a JS-style call the list is an object literal inside the call's parentheses.
    """
    p = open_pos
    if text[p] == "{":
        k = p - 1
        while k >= 0 and text[k] in " \t\r\n":
            k -= 1
        if k < 0 or text[k] != "(":
            return ""
        p = k
    m = re.search(r"([A-Za-z_$][\w$]*(?:\s*\.\s*[A-Za-z_$][\w$]*)*)\s*$", text[max(0, p - 200):p])
    return re.sub(r"\s+", "", m.group(1)) if m else ""


def render_value(value, style):
    if style == "js":
        if isinstance(value, dict):
            return "{ " + ", ".join(f"{k}: {render_value(v, style)}" for k, v in value.items()) + " }"
        return json.dumps(value)
    return json.dumps(value)  # Python dict literals and JSON look the same for str/dict values


def plan_codemod(text, ext, model_start, codemod, cache):
    """Edits to the call that contains the model id at model_start.

    Returns (edits, changes) on success, or (None, reason) when the call can't be edited safely.
    """
    if "struct" not in cache:
        cache["struct"] = structure(text, ext)
    pairs, commas = cache["struct"]
    found = call_items(text, pairs, commas, model_start)
    if not found:
        return None, "the model id is not passed directly as a call argument"
    open_pos, close_pos, items = found
    keys = [item_key(text, s) for s in items]
    model_idx = next((k for k, s in enumerate(items) if s[0] <= model_start < s[1]), None)
    if model_idx is None or keys[model_idx][0] != "model":
        return None, "the model id is not passed directly as a `model` argument"
    sep = keys[model_idx][1]
    edits, changes = [], []

    need = codemod.get("require_callee")
    if need:
        callee = callee_before(text, open_pos, pairs)
        if not any(callee.endswith(c) for c in need):
            return None, f"this call ({callee or 'unknown'}) must move to {need[0]}"

    for name, value in (codemod.get("add_params") or {}).items():
        if any(k == name for k, _ in keys):
            return None, f"`{name}` is already set: merge {json.dumps(value)} into it by hand"
        s, e = items[model_idx]
        quoted = text[s:e].lstrip().startswith(('"', "'"))
        if sep == "=":
            new_item = f"{name}={render_value(value, 'py')}"
        elif quoted:
            new_item = f'"{name}": {render_value(value, "json")}'
        else:
            new_item = f"{name}: {render_value(value, 'js')}"
        lead = re.match(r"\s*", text[s:e]).group(0)
        if e < close_pos:  # model item is followed by a comma: copy the next item's spacing
            nxt = items[model_idx + 1]
            if "\n" not in lead:
                lead = re.match(r"\s*", text[nxt[0]:nxt[1]]).group(0) or " "
            edits.append((e + 1, e + 1, lead + new_item + ","))
        else:
            edits.append((e, e, "," + (lead or " ") + new_item if "\n" in lead else ", " + new_item))
        changes.append(f"added {name}={json.dumps(value)}")

    drop = set(codemod.get("drop_params") or [])
    for k, ((s, e), (name, _)) in enumerate(zip(items, keys)):
        if name not in drop:
            continue
        if e < close_pos:          # "<ws>temperature=0.2," -> remove item and its trailing comma
            edits.append((s, e + 1, ""))
        elif k > 0:                # last item: remove the preceding comma instead
            prev_end = items[k - 1][1]
            trail = re.search(r"\s*$", text[s:e]).group(0)
            edits.append((prev_end, e - len(trail), ""))
        else:
            edits.append((s, e, ""))
        changes.append(f"removed {name}")
    return edits, changes


def scan(root, rules, before=None, today=None):
    today = today or dt.date.today()
    compiled = [(r, pattern_for(r)) for r in rules if before is None or r["shutdown"] <= before]
    findings = []
    for path in iter_files(root):
        lines = read_lines(path)
        if lines is None:
            continue
        ext = os.path.splitext(path)[1].lower()
        is_doc = ext in DOC_EXT
        text = "\n".join(lines)
        offset, cache = 0, {}
        for i, line in enumerate(lines, 1):
            line_start, offset = offset, offset + len(line) + 1
            if INLINE_IGNORE.search(line):
                continue
            taken = []  # spans already claimed by a longer id on this line
            for rule, pat in compiled:
                for m in pat.finditer(line):
                    if any(m.start() < e and s < m.end() for s, e in taken):
                        continue
                    taken.append((m.start(), m.end()))
                    findings.append(make_finding(root, path, rules, rule, line, i, m, line_start, text, ext,
                                                 is_doc, cache, today))
    findings.sort(key=lambda f: (f["shutdown"], f["file"], f["line"], f["col"]))
    return findings


def make_finding(root, path, rules, rule, line, lineno, m, line_start, text, ext, is_doc, cache, today):
    if rule["kind"] == "model":
        final, walked = resolve_chain(rules, rule["old"])
    else:
        final, walked = rule["new"], [rule]
    notes = [w["note"] for w in walked if w["note"]]
    start = line_start + m.start()
    edits, changes, review_reasons = [], [], []

    if line[max(0, m.start() - 3):m.start()] == "ft:":
        review_reasons.append("fine-tuned model: it shuts down with its base model; retrain on the replacement")
    if rule["kind"] != "model":
        review_reasons.append("endpoint change")
    elif final is None:
        review_reasons.append("no drop-in replacement")
    if is_doc:
        review_reasons.append("documentation")
    for w in walked:
        if w["review"]:
            review_reasons.append("needs a person")
        cm = w.get("codemod")
        if cm and not review_reasons:
            planned, info = plan_codemod(text, ext, start, cm, cache)
            if planned is not None:
                edits += planned
                changes += info
            elif cm.get("required"):
                review_reasons.append(info)
            elif w["review_if"] and w["review_if"].search(text):
                review_reasons.append(f"{info}, and this file sets " + "/".join(cm.get("drop_params", [])))
        elif w["review_if"] and w["review_if"].search(text) and not cm:
            review_reasons.append("file uses parameters the replacement rejects")

    auto = not review_reasons
    if auto:
        edits.append((start, start + len(rule["old"]), final))
    return {
        "file": os.path.relpath(path, root).replace(os.sep, "/"), "line": lineno, "col": m.start() + 1,
        "found": rule["old"], "replace_with": final, "shutdown": rule["shutdown"],
        "days_left": (dt.date.fromisoformat(rule["shutdown"]) - today).days,
        "provider": rule["provider"], "kind": rule["kind"], "note": " ".join(notes),
        "code": line.strip()[:160], "auto_fixable": auto,
        "changes": changes if auto else [],
        "review_reason": "; ".join(dict.fromkeys(review_reasons)),
        "_edits": edits if auto else [],
    }


def apply_fixes(root, findings):
    """Apply every AUTO-FIX finding's edits. Returns the number of call sites changed."""
    by_file = {}
    for f in findings:
        if f["auto_fixable"]:
            by_file.setdefault(f["file"], []).append(f)
    changed = 0
    for rel, items in by_file.items():
        path = os.path.join(root, rel)
        lines = read_lines(path)
        text = "\n".join(lines)
        edits, done = [], 0
        for f in items:
            # The id must still be where the scan saw it.
            s, e, _ = f["_edits"][-1]
            if text[s:e] == f["found"]:
                edits += f["_edits"]
                done += 1
        edits = sorted(set(edits), key=lambda x: (x[0], x[1]), reverse=True)
        last_start = None
        for s, e, new in edits:
            if last_start is not None and e > last_start:
                continue  # overlapping edit: keep the later one
            text = text[:s] + new + text[e:]
            last_start = s
        with open(path, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
        changed += done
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
        if f.get("changes"):
            print(f"    also: {', '.join(f['changes'])}", file=out)
        if f.get("review_reason") and not f["auto_fixable"]:
            print(f"    why review: {f['review_reason']}", file=out)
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


def md_cell(s):
    """Text safe to put in a GitHub markdown table cell: no HTML, no table breaks, no @mentions."""
    return (html.escape(s, quote=True).replace("|", "&#124;").replace("@", "&#64;")
            .replace("`", "&#96;").replace("\r", "").replace("\n", " ").replace("[", "&#91;").replace("]", "&#93;"))


def markdown_report(findings, meta, out=None):
    """A countdown table for an issue or PR body, nearest shutdown first."""
    out = out or sys.stdout
    if not findings:
        print(f"No retiring AI models or endpoints found. Data checked {meta['checked']}.", file=out)
        return
    n_fix = sum(f["auto_fixable"] for f in findings)
    soonest = min(f["days_left"] for f in findings)
    print(f"**{len(findings)} call sites will break.** {n_fix} can be fixed automatically, "
          f"{len(findings) - n_fix} need a person. Nearest shutdown in **{soonest} days**.\n", file=out)
    print("| Days left | Shutdown | Where | Model | Replace with | Action |", file=out)
    print("|---:|---|---|---|---|---|", file=out)
    for f in findings:
        days = f["days_left"]
        badge = "🔴" if days <= 14 else ("🟠" if days <= 45 else "🟢")
        if days < 0:
            badge, days = "⛔", "retired"
        action = "auto-fix" if f["auto_fixable"] else "review: " + (f.get("review_reason") or "")
        if f.get("changes"):
            action += " (" + ", ".join(f["changes"]) + ")"
        print(f"| {badge} {days} | {f['shutdown']} | <code>{md_cell(f['file'])}:{f['line']}</code> | "
              f"<code>{md_cell(f['found'])}</code> | <code>{md_cell(f['replace_with'] or '-')}</code> | "
              f"{md_cell(action)} |", file=out)
    print(f"\nData: {md_cell(meta['source'])} (checked {meta['checked']}).", file=out)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["scan", "fix"])
    ap.add_argument("repo")
    ap.add_argument("--before", help="only shutdowns on or before this date (YYYY-MM-DD)")
    ap.add_argument("--format", choices=["text", "json", "github", "markdown"], default="text")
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
        json.dump([{k: v for k, v in f.items() if not k.startswith("_")} for f in findings], sys.stdout, indent=2)
        print()
    elif fmt == "markdown":
        markdown_report(findings, meta)
    elif fmt == "github":
        github_annotations(findings, a.repo)
        report(findings, meta)
    else:
        report(findings, meta)
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
