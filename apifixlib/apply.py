"""Apply a change plan safely, and undo it.

Per file, in this order (any failure skips that file, with a reason, and leaves it byte-for-byte unchanged):
1. Scope: the path must be a regular file (not a symlink) whose real path is inside the scanned root.
2. State: the file text must hash to what the plan was built from (no edits since the scan), and every
   edit's original text must still be at its offset.
3. Apply the edits from the end of the file backwards. Identical edits are applied once.
4. Syntax: .py must still parse (ast.parse, never executed), .json/.ipynb must still load, other files must
   not have more unbalanced brackets than before. Only checked when the original passed.
5. Write: to a temp file in the same directory, with the original permission bits and BOM, then
   os.replace() (atomic on POSIX and Windows). Line endings are untouched because text is never re-split.

Files are independent: if file 3 of 5 fails, files 1-2 are written, 3 is skipped and 4-5 continue. The
journal records each written file's before/after hash and original text, so `undo` restores exactly the
files apifix wrote, and only if they were not edited since.
"""
import ast
import datetime as dt
import hashlib
import json
import os
import re
import stat
import tempfile

from . import detect, discover


def _sha(text):
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()


def _within(root, path):
    r = os.path.realpath(root)
    p = os.path.realpath(path)
    return p == r or p.startswith(r.rstrip(os.sep) + os.sep)


def syntax_ok(text, ext):
    """True / False, or None when there is no checker for this file type."""
    if ext in (".py", ".pyi"):
        try:
            ast.parse(text)
            return True
        except (SyntaxError, ValueError):
            return False
    if ext in (".json", ".ipynb"):
        try:
            json.loads(text)
            return True
        except ValueError:
            return False
    return None


def check_syntax(before, after, ext):
    """None if fine, else the reason the edited text is refused."""
    b = syntax_ok(before, ext)
    if b:
        if not syntax_ok(after, ext):
            return "the edited file would no longer parse"
        return None
    if not b:
        if detect.Structure(after, ext).unmatched > detect.Structure(before, ext).unmatched:
            return "the edit would unbalance brackets"
    return None


def atomic_write(path, text, meta):
    data = (b"\xef\xbb\xbf" if meta.get("bom") else b"") + text.encode("utf-8", "surrogatepass")
    d = os.path.dirname(path) or "."
    fd, tmp = tempfile.mkstemp(prefix=".apifix-", dir=d)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, meta.get("mode", 0o644))
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


UNSAFE_PATHSPEC = re.compile(r"[*?\[\]\\,]|^:|(?:^|/)\s|\s(?:/|$)")


def pathspec_safe(rel):
    return not UNSAFE_PATHSPEC.search(rel)


def plan_text(text, items):
    """Apply findings' edits to text. Returns (new_text, applied_findings, problems)."""
    edits, applied, problems = {}, [], []
    for f in items:
        s, e, _ = f["_edits"][-1]  # the rename itself: the old id must still be exactly there
        if text[s:e] != f["found"] or any(a < 0 or b > len(text) for a, b, _ in f["_edits"]):
            problems.append((f, "the code moved since the scan"))
            continue
        for ed in f["_edits"]:
            edits[(ed[0], ed[1], ed[2])] = True
        applied.append(f)
    pieces, pos = [], 0
    for s, e, new in sorted(edits, key=lambda x: (x[0], x[1])):
        if s < pos:
            continue  # overlapping edit (resolve_conflicts normally prevents this)
        pieces.append(text[pos:s])
        pieces.append(new)
        pos = e
    pieces.append(text[pos:])
    return "".join(pieces), applied, problems


def apply_plan(root, findings, dry_run=False, journal=None):
    """Returns a result dict: written files, applied findings, skipped files with reasons, diffs."""
    by_file = {}
    for f in findings:
        if f["auto_fixable"] and f.get("_edits"):
            by_file.setdefault(f["file"], []).append(f)
    result = {"files": [], "applied": [], "skipped": [], "diffs": {}}
    entries = []
    for rel in sorted(by_file):
        items = by_file[rel]
        path = os.path.join(root, *rel.split("/"))
        ext = discover.lex_ext(rel)
        try:
            st = os.lstat(path)
        except OSError as ex:
            result["skipped"].append({"path": rel, "reason": f"cannot stat ({ex.strerror})"})
            continue
        if any(ord(c) < 32 or ord(c) == 127 for c in rel):
            result["skipped"].append({"path": rel, "reason": "file name has control characters; fix it by hand"})
            continue
        if not pathspec_safe(rel):
            # The changed list feeds the PR's add-paths, which splits on "," and passes git pathspecs:
            # `*.json` or `a.py,.env` would put other workspace files into the PR.
            result["skipped"].append({"path": rel, "reason": "file name has characters git or the PR step would "
                                      "read as a pattern or separator (*?[]\\, comma, edge spaces, leading :); "
                                      "fix it by hand"})
            continue
        if not stat.S_ISREG(st.st_mode) or not _within(root, path):
            result["skipped"].append({"path": rel, "reason": "not a regular file inside the repository"})
            continue
        if not os.access(path, os.W_OK) or not st.st_mode & 0o222:  # os.access is always true for root
            result["skipped"].append({"path": rel, "reason": "file is read-only; nothing was written"})
            continue
        text, meta = discover.read_text(path)
        if text is None:
            result["skipped"].append({"path": rel, "reason": meta})
            continue
        if _sha(text) != items[0].get("_sha", _sha(text)):
            result["skipped"].append({"path": rel, "reason": "the file changed since the scan; re-run"})
            continue
        new, applied, problems = plan_text(text, items)
        for f, why in problems:
            result["skipped"].append({"path": rel, "reason": f"line {f['line']}: {why}"})
        if not applied or new == text:
            continue
        bad = check_syntax(text, new, ext)
        if bad:
            result["skipped"].append({"path": rel, "reason": bad + "; nothing was written"})
            continue
        result["diffs"][rel] = (text, new)
        if not dry_run:
            try:
                atomic_write(path, new, meta)
            except OSError as ex:
                result["skipped"].append({"path": rel, "reason": f"write failed ({ex.strerror}); file unchanged"})
                continue
            entries.append({"file": rel, "before_sha": _sha(text), "after_sha": _sha(new), "before": text,
                            "bom": meta.get("bom", False)})
        result["files"].append(rel)
        result["applied"].extend(applied)
    if journal and entries and not dry_run:
        write_journal(journal, entries)
    result["journal"] = journal if entries and not dry_run else None
    return result


def apply_fixes(root, findings):
    """Compatibility API: apply every AUTO-FIX finding. Returns the number of call sites changed."""
    return len(apply_plan(root, findings)["applied"])


def default_journal(root):
    """Inside .git (never committed) when the repo has one; else None (undo needs --journal)."""
    g = os.path.join(root, ".git")
    if os.path.isdir(g) and not os.path.islink(g):
        return os.path.join(g, "apifix-journal.json")
    return None


def write_journal(path, entries):
    doc = {"schema_version": 1, "written": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
           "files": entries}
    d = os.path.dirname(path) or "."
    fd, tmp = tempfile.mkstemp(prefix=".apifix-journal-", dir=d)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(doc, f)
    os.replace(tmp, path)


def undo(root, journal, files=None):
    """Restore files from the journal. Only files whose current text is exactly what apifix wrote.

    Returns (restored, skipped[{path, reason}]).
    """
    with open(journal, encoding="utf-8") as f:
        doc = json.load(f)
    restored, skipped = [], []
    for e in doc.get("files", []):
        rel = e.get("file") if isinstance(e, dict) else None
        if not isinstance(rel, str):
            skipped.append({"path": str(rel), "reason": "malformed journal entry"})
            continue
        if files and rel not in files:
            continue
        before = e.get("before")
        if not (isinstance(before, str) and isinstance(e.get("after_sha"), str) and _sha(before) == e.get("before_sha")):
            skipped.append({"path": rel, "reason": "journal entry does not match its own hash; not restored"})
            continue
        parts = rel.split("/")
        if (any(p in discover.SKIP_DIRS or p in ("", ".", "..") for p in parts[:-1]) or not discover.wanted(parts[-1])
                or parts[-1] in ("", ".", "..")):
            skipped.append({"path": rel, "reason": "not a file apifix would ever change; not restored"})
            continue
        path = os.path.join(root, *parts)
        if not (discover.is_regular(path) and _within(root, path)):
            skipped.append({"path": rel, "reason": "not a regular file inside the repository"})
            continue
        text, meta = discover.read_text(path)
        if text is None or _sha(text) != e["after_sha"]:
            skipped.append({"path": rel, "reason": "edited since apifix changed it; restore it by hand"})
            continue
        atomic_write(path, before, meta if isinstance(meta, dict) else {"bom": e.get("bom")})
        restored.append(rel)
    return restored, skipped
