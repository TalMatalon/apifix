"""Every output is rendered from the same findings list.

Output safety: file names and code lines come from the scanned repository, which may be hostile.
- Control characters (incl. \\r, Unicode line/paragraph separators) never reach the output raw.
- Text never contains ``` (the report may be pasted into a fenced block) or starts a line with "::".
- GitHub annotations escape properties (% \\r \\n : ,) and data (% \\r \\n); the human-readable report that
  follows them is wrapped in ::stop-commands::<random token>, so nothing in it is run as a workflow command.
- Markdown cells are HTML-escaped and neutralise |, @mentions, backticks and links.
- Output is always valid UTF-8 (surrogate escapes are replaced).
"""
import difflib
import json
import os
import re
import secrets
import sys

from . import SCHEMA_VERSION, __version__

CTRL = re.compile(r"[\x00-\x1f\x7f\x80-\x9f  ​-‏‪-‮⁦-⁩]")


def clean(s):
    """One safe display line: no control/bidi characters, no fences, valid UTF-8."""
    s = str(s).encode("utf-8", "replace").decode("utf-8")
    s = CTRL.sub(lambda m: "\\x%02x" % ord(m.group(0)) if ord(m.group(0)) < 0x100 else "\\u%04x" % ord(m.group(0)), s)
    s = s.replace("```", "'''")
    if s.lstrip().startswith("::"):
        s = s.replace("::", ": :", 1)
    return s


def _out(out):
    return out or sys.stdout


def _p(out, *parts):
    print(*parts, file=out)


def summary_line(findings, meta):
    n_fix = sum(f["auto_fixable"] for f in findings)
    return (f"{len(findings)} call sites will break ({n_fix} AUTO-FIX, {len(findings) - n_fix} REVIEW). "
            f"Data checked {meta['checked']}, rules {meta.get('rules_version', '?')}.")


def report(findings, meta, out=None, skipped=None):
    out = _out(out)
    if not findings:
        _p(out, f"No retiring {meta['provider']} models or endpoints found. "
                f"(data checked {meta['checked']}, rules {meta.get('rules_version', '?')})")
    else:
        _p(out, summary_line(findings, meta) + "\n")
        for f in findings:
            tag = "AUTO-FIX" if f["auto_fixable"] else "REVIEW"
            repl = f["replace_with"] or "(no drop-in replacement)"
            when = f"{f['days_left']}d" if f["days_left"] >= 0 else "ALREADY RETIRED"
            _p(out, clean(f"[{f['shutdown']}, {when}] {f['file']}:{f['line']}  {f['found']} -> {repl}  [{tag}]"))
            _p(out, "    " + clean(f["code"]))
            if f.get("changes"):
                _p(out, "    also: " + clean(", ".join(f["changes"])))
            if f.get("review_reason") and not f["auto_fixable"]:
                _p(out, "    why review: " + clean(f["review_reason"]))
            if f["note"]:
                _p(out, "    note: " + clean(f["note"]))
    if skipped:
        _p(out, f"\nNot scanned ({len(skipped)}):")
        for s in skipped[:50]:
            _p(out, "    " + clean(f"{s['path']}: {s['reason']}"))
        if len(skipped) > 50:
            _p(out, f"    ... and {len(skipped) - 50} more (see --format json)")


def _esc_data(s):
    return clean_ws(s).replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def _esc_prop(s):
    return _esc_data(s).replace(":", "%3A").replace(",", "%2C")


def clean_ws(s):
    return str(s).encode("utf-8", "replace").decode("utf-8")


def github_annotations(findings, root=".", out=None):
    """GitHub Actions workflow commands: each finding shows up inline on the PR diff."""
    out = _out(out)
    for f in findings:
        level = "error" if f["days_left"] <= 30 else "warning"
        repl = f["replace_with"] or "no drop-in replacement"
        msg = f"{f['found']} is retired on {f['shutdown']}. Replace with {repl}."
        if not f["auto_fixable"] and f.get("review_reason"):
            msg += f" Needs review: {f['review_reason']}."
        if f["note"]:
            msg += " " + f["note"]
        path = os.path.relpath(os.path.join(root, f["file"])).replace(os.sep, "/")
        _p(out, f"::{level} file={_esc_prop(clean(path))},line={int(f['line'])},col={int(f['col'])},"
                f"title=apifix::{_esc_data(clean(msg))}")


def github_output(findings, meta, root=".", out=None, skipped=None):
    """Annotations, then the text report with workflow commands switched off around it."""
    out = _out(out)
    github_annotations(findings, root, out)
    token = secrets.token_hex(16)
    _p(out, f"::stop-commands::{token}")
    report(findings, meta, out, skipped)
    _p(out, f"::{token}::")


MD_ESCAPE = str.maketrans({c: f"&#{ord(c)};" for c in "&<>\"'|@`[]#*_~\\"})


def md_cell(s):
    """Text safe to put in a GitHub markdown table cell: no HTML, no table breaks, no @mentions."""
    return clean(s).translate(MD_ESCAPE)


def markdown_report(findings, meta, out=None, skipped=None):
    """A countdown table for an issue or PR body, nearest shutdown first."""
    out = _out(out)
    if not findings:
        _p(out, f"No retiring AI models or endpoints found. Data checked {meta['checked']}.")
    else:
        n_fix = sum(f["auto_fixable"] for f in findings)
        soonest = min(f["days_left"] for f in findings)
        _p(out, f"**{len(findings)} call sites will break.** {n_fix} can be fixed automatically, "
                f"{len(findings) - n_fix} need a person. Nearest shutdown in **{soonest} days**.\n")
        _p(out, "| Days left | Shutdown | Where | Model | Replace with | Action |")
        _p(out, "|---:|---|---|---|---|---|")
        for f in findings:
            days = f["days_left"]
            badge = "🔴" if days <= 14 else ("🟠" if days <= 45 else "🟢")
            if days < 0:
                badge, days = "⛔", "retired"
            action = "auto-fix" if f["auto_fixable"] else "review: " + (f.get("review_reason") or "")
            if f.get("changes"):
                action += " (" + ", ".join(f["changes"]) + ")"
            _p(out, f"| {badge} {days} | {f['shutdown']} | <code>{md_cell(f['file'])}:{f['line']}</code> | "
                    f"<code>{md_cell(f['found'])}</code> | <code>{md_cell(f['replace_with'] or '-')}</code> | "
                    f"{md_cell(action)} |")
    if skipped:
        _p(out, f"\n{len(skipped)} files were not scanned (symlinks, size or encoding limits). "
                "Run `apifix scan --format json` for the list.")
    _p(out, f"\nData: {md_cell(meta['source'])} (checked {meta['checked']}, rules {md_cell(meta.get('rules_version', '?'))}, "
            f"apifix {__version__}).")


def public(f):
    return {k: v for k, v in f.items() if not k.startswith("_")}


def json_report(findings, meta, out=None, skipped=None, extra=None):
    out = _out(out)
    doc = {
        "schema_version": SCHEMA_VERSION,
        "tool": "apifix", "tool_version": __version__,
        "rules_version": meta.get("rules_version"), "rules": meta.get("sources", []),
        "summary": {"findings": len(findings), "auto_fixable": sum(f["auto_fixable"] for f in findings),
                    "review": sum(not f["auto_fixable"] for f in findings),
                    "skipped": len(skipped or []),
                    "complete": not [s for s in (skipped or []) if s.get("kind") != "info"]},
        "findings": [public(f) for f in findings],
        "skipped": [{"path": clean_ws(s["path"]), "reason": s["reason"], "kind": s.get("kind", "incomplete")}
                    for s in (skipped or [])],
    }
    if extra:
        doc.update(extra)
    json.dump(doc, out, indent=2, ensure_ascii=True)
    _p(out)


def unified_diff(diffs, out=None):
    """Repo text is printed as-is (a diff must be exact), so it is fenced with random stop-commands: no line
    of it can act as a GitHub workflow command. Lines are split on \n only, like apply.py writes them."""
    out = _out(out)
    if not diffs:
        return
    token = secrets.token_hex(16)
    out.write(f"::stop-commands::{token}\n")
    for rel in sorted(diffs):
        before, after = diffs[rel]
        for line in difflib.unified_diff(_lines(before), _lines(after), f"a/{clean(rel)}", f"b/{clean(rel)}"):
            line = clean_ws(line)
            out.write(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n")
    out.write(f"::{token}::\n")


def _lines(text):
    parts = text.split("\n")
    return [p + "\n" for p in parts[:-1]] + ([parts[-1]] if parts[-1] else [])
