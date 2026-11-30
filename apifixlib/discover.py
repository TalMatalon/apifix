"""Safe repository walk.

Policy (each skip is reported with a reason, so a partial scan never looks like a clean one):
- Symlinks (files and directories) are never followed, read or written.
- Only regular files are read: no FIFOs, devices or sockets.
- File names that are not valid UTF-8 are skipped and reported. Control characters are kept and escaped on output.
- Limits: MAX_BYTES per file, MAX_FILES per scan, MAX_DEPTH directories deep.
- Vendored / generated directories (SKIP_DIRS) and unsupported extensions are not scanned.
"""
import fnmatch
import os
import re
import stat

SKIP_DIRS = {".git", ".hg", ".svn", "node_modules", ".venv", "venv", "__pycache__", "dist", "build", ".next",
             "vendor", ".tox", ".mypy_cache", ".pytest_cache", "site-packages", ".ipynb_checkpoints", "Pods",
             ".gradle", ".terraform", "target", "_build", "deps", "obj", ".dart_tool", ".cache"}
TEXT_EXT = {".py", ".pyi", ".js", ".ts", ".tsx", ".jsx", ".mjs", ".cjs", ".mts", ".cts", ".go", ".rb", ".java",
            ".kt", ".kts", ".scala", ".cs", ".php", ".rs", ".swift", ".dart", ".ex", ".exs", ".vue", ".svelte",
            ".json", ".jsonc", ".jsonl", ".yaml", ".yml", ".toml", ".env", ".ini", ".cfg", ".conf", ".properties",
            ".tf", ".tfvars", ".hcl", ".sql", ".md", ".mdx", ".txt", ".rst", ".snap", ".sh", ".ipynb", ".html",
            ".prompt", ".prompty", ".razor", ".gradle"}
DOC_EXT = {".md", ".mdx", ".txt", ".rst", ".snap"}  # reported, never rewritten automatically
DATA_EXT = {".jsonl"}  # datasets / logs: reported, never rewritten
MAX_BYTES = 2_000_000
MAX_FILES = 200_000
MAX_DEPTH = 2048
IGNORE_FILE = ".apifixignore"
IGNORE_MAX_BYTES = 64_000


def _bad_name(name):
    # Control characters are allowed (git allows them); every output escapes them.
    try:
        name.encode("utf-8")
    except UnicodeEncodeError:
        return "file name is not valid UTF-8"
    return None


def is_regular(path):
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISREG(st.st_mode)


def load_ignore(root):
    """Glob patterns (one per line, relative to root, "#" comments) from <root>/.apifixignore.

    The ignore file is repo content: a contributor can widen it. Workflows that gate PRs should treat a change
    to it like any other change under review.
    """
    path = os.path.join(root, IGNORE_FILE)
    if not is_regular(path) or os.path.getsize(path) > IGNORE_MAX_BYTES:
        return []
    try:
        with open(path, encoding="utf-8") as f:
            return [ln.strip().rstrip("/") for ln in f if ln.strip() and not ln.lstrip().startswith("#")]
    except (OSError, UnicodeDecodeError):
        return []


def ignore_matcher(patterns):
    """One compiled regex for all patterns (fnmatch semantics), or None when there are none."""
    if not patterns:
        return None
    return re.compile("|".join(fnmatch.translate(p) for p in patterns))


def is_ignored(rel, patterns):
    """True if rel or any of its parent directories matches a pattern."""
    rx = patterns if hasattr(patterns, "match") else ignore_matcher(patterns)
    if rx is None:
        return False
    parts = rel.split("/")
    return any(rx.match("/".join(parts[:i])) for i in range(1, len(parts) + 1))


def _ignored_here(rel, rx):
    # The walk never enters an ignored directory, so only the entry's own path needs checking.
    return rx is not None and rx.match(rel) is not None


NAMED_FILES = ("Dockerfile", "Containerfile")


def is_dockerfile(name):
    """Dockerfile, Containerfile, Dockerfile.prod, app.dockerfile. Not Dockerfile.md / DockerfileBuilder.ts:
    a known extension always wins, so docs and data keep their never-rewrite policy."""
    if name in NAMED_FILES or name.lower().endswith(".dockerfile"):
        return True
    ext = os.path.splitext(name)[1].lower()
    return name.startswith(tuple(n + "." for n in NAMED_FILES)) and ext not in TEXT_EXT | DOC_EXT | DATA_EXT


def lex_ext(rel):
    """The extension that decides how a file is lexed and checked (scan and apply use the same one)."""
    base = os.path.basename(rel)
    ext = os.path.splitext(base)[1].lower()
    if base.startswith(".env") and ext not in TEXT_EXT:
        return ".env"
    if is_dockerfile(base):
        return ".dockerfile"
    return ext


def wanted(name):
    ext = os.path.splitext(name)[1].lower()
    return ext in TEXT_EXT or name.startswith(".env") or is_dockerfile(name)


def iter_files(root, skipped=None):
    """Yield (path, rel) for each file to scan. Appends {"path", "reason"[, "kind"]} dicts to `skipped`.

    kind "info" (symlinks) does not make the scan incomplete; anything else does.
    """
    skip = skipped.append if skipped is not None else (lambda _: None)
    patterns = ignore_matcher(load_ignore(root))
    count = 0
    stack = [(root, "", 0)]
    while stack:
        d, rel_d, depth = stack.pop()
        try:
            with os.scandir(d) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError as ex:
            skip({"path": rel_d or ".", "reason": f"cannot list directory ({ex.strerror})"})
            continue
        subdirs = []
        for e in entries:
            rel = f"{rel_d}/{e.name}" if rel_d else e.name
            bad = _bad_name(e.name)
            if bad:
                skip({"path": rel.encode("utf-8", "replace").decode("utf-8"), "reason": bad})
                continue
            try:
                if e.is_symlink():
                    if wanted(e.name) or e.is_dir():
                        skip({"path": rel, "reason": "symlink (never followed)", "kind": "info"})
                    continue
                if e.is_dir(follow_symlinks=False):
                    if e.name in SKIP_DIRS or _ignored_here(rel, patterns) or (
                            e.name in ("Debug", "Release") and rel_d.split("/")[-1] == "bin"):
                        continue
                    if depth + 1 > MAX_DEPTH:
                        skip({"path": rel, "reason": f"deeper than {MAX_DEPTH} directories"})
                        continue
                    subdirs.append((e.path, rel, depth + 1))
                    continue
                if not wanted(e.name) or _ignored_here(rel, patterns):
                    continue
                st = e.stat(follow_symlinks=False)
            except OSError as ex:
                skip({"path": rel, "reason": f"cannot stat ({ex.strerror})"})
                continue
            if not stat.S_ISREG(st.st_mode):
                skip({"path": rel, "reason": "not a regular file"})
                continue
            if st.st_size > MAX_BYTES:
                skip({"path": rel, "reason": f"larger than {MAX_BYTES} bytes"})
                continue
            count += 1
            if count > MAX_FILES:
                skip({"path": rel, "reason": f"more than {MAX_FILES} files: scan stopped"})
                return
            yield e.path, rel
        stack.extend(reversed(subdirs))


def read_text(path):
    """(text, meta) or (None, reason). meta keeps the BOM so writes can restore it.

    Lines are split on "\\n" only and "\\r" is kept, so CRLF and lone CR survive a round trip.
    """
    try:
        st = os.lstat(path)
        if not stat.S_ISREG(st.st_mode):
            return None, "not a regular file"
        if st.st_size > MAX_BYTES:
            return None, f"larger than {MAX_BYTES} bytes"
        with open(path, "rb") as f:
            raw = f.read(MAX_BYTES + 1)
    except OSError as ex:
        return None, f"cannot read ({ex.strerror})"
    if len(raw) > MAX_BYTES:
        return None, f"larger than {MAX_BYTES} bytes"
    if b"\0" in raw[:8192]:
        return None, "binary file"
    bom = raw.startswith(b"\xef\xbb\xbf")
    try:
        text = raw[3:].decode("utf-8") if bom else raw.decode("utf-8")
    except UnicodeDecodeError:
        return None, "not valid UTF-8"
    return text, {"bom": bom, "mode": stat.S_IMODE(st.st_mode)}


def incomplete(skipped):
    return [s for s in (skipped or []) if s.get("kind") != "info"]
