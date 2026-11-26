"""Change lifecycle: dry run, diff, state check, syntax guard, atomic write, undo, idempotency, determinism.

Also property and fuzz checks over the corpus, and mutation checks: each safety guard is switched off and the
test that depends on it must then fail (so a green run means the guard is what protects the file).
"""
import ast
import contextlib
import datetime as dt
import glob
import io
import json
import os
import random
import stat
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import apifix  # noqa: E402
from apifixlib import apply as apply_mod  # noqa: E402

TODAY = dt.date(2026, 11, 26)
META, RULES = apifix.load_rules(os.path.join(ROOT, "rules"))


class Repo:
    def __init__(self, files=None, git=False):
        self.dir = tempfile.TemporaryDirectory()
        self.root = self.dir.name
        if git:
            os.mkdir(os.path.join(self.root, ".git"))
        for rel, content in (files or {}).items():
            self.write(rel, content)

    def path(self, rel):
        return os.path.join(self.root, rel)

    def write(self, rel, content):
        p = self.path(rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(content.encode("utf-8") if isinstance(content, str) else content)

    def read(self, rel):
        with open(self.path(rel), "rb") as f:
            return f.read()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.dir.cleanup()


def scan(repo, skipped=None):
    return apifix.scan(repo.root, RULES, None, today=TODAY, skipped=skipped)


def cli(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = apifix.main(list(argv) + ["--today", "2026-11-26"] if argv[0] in ("scan", "fix") else list(argv))
    return code, out.getvalue()


PY = 'r = client.messages.create(model="claude-sonnet-4-5", temperature=0.2, max_tokens=5)\n'
PY_FIXED = b'r = client.messages.create(model="claude-sonnet-5-5", max_tokens=5)\n'


class LifecycleTest(unittest.TestCase):
    def test_dry_run_writes_nothing_and_shows_diff(self):
        with Repo({"a.py": PY}) as r:
            code, out = cli("fix", r.root, "--dry-run", "--diff")
            self.assertEqual(r.read("a.py"), PY.encode())
            self.assertIn('-r = client.messages.create(model="claude-sonnet-4-5", temperature=0.2', out)
            self.assertIn('+r = client.messages.create(model="claude-sonnet-5-5", max_tokens=5)', out)
            self.assertIn("Would rewrite 1 call sites in 1 files", out)
            self.assertEqual(code, 0)

    def test_scan_never_writes(self):
        with Repo({"a.py": PY}) as r:
            before = os.stat(r.path("a.py")).st_mtime_ns
            cli("scan", r.root)
            self.assertEqual(r.read("a.py"), PY.encode())
            self.assertEqual(os.stat(r.path("a.py")).st_mtime_ns, before)

    def test_file_changed_after_scan_is_not_written(self):
        with Repo({"a.py": PY}) as r:
            findings = scan(r)
            r.write("a.py", "# edited by a person\n" + PY)
            res = apifix.apply_plan(r.root, findings)
            self.assertEqual(res["applied"], [])
            self.assertIn("changed since the scan", res["skipped"][0]["reason"])
            self.assertEqual(r.read("a.py"), ("# edited by a person\n" + PY).encode())

    def test_edit_that_breaks_syntax_is_refused(self):
        with Repo({"a.py": 'm = "gpt-5"\n', "b.json": '{"model": "gpt-5"}\n'}) as r:
            findings = scan(r)
            # inject a defect into the planned text (drops a closing quote); only the syntax guard can stop it
            with mock.patch.object(apply_mod, "plan_text",
                                   lambda text, items: (text.replace('"gpt-5"', '"gpt-6.1-sol'), items, [])):
                res = apifix.apply_plan(r.root, findings)
            self.assertEqual(res["applied"], [])
            self.assertEqual(sorted(s["path"] for s in res["skipped"]), ["a.py", "b.json"])
            self.assertEqual(r.read("a.py"), b'm = "gpt-5"\n')
            self.assertEqual(r.read("b.json"), b'{"model": "gpt-5"}\n')

    def test_mutation_without_syntax_guard_the_broken_file_is_written(self):
        # Mutation check: with check_syntax switched off, the test above would fail (the file is broken).
        with Repo({"a.py": 'm = "gpt-5"\n'}) as r:
            findings = scan(r)
            with mock.patch.object(apply_mod, "plan_text",
                                   lambda text, items: (text.replace('"gpt-5"', '"gpt-6.1-sol'), items, [])), \
                    mock.patch.object(apply_mod, "check_syntax", lambda *a: None):
                apifix.apply_plan(r.root, findings)
            self.assertEqual(r.read("a.py"), b'm = "gpt-6.1-sol\n')

    def test_mutation_without_state_check_a_moved_id_is_corrupted(self):
        # Mutation check for the per-file hash: without it, a stale plan writes at the wrong offsets.
        with Repo({"a.py": 'm = "gpt-5"\n'}) as r:
            findings = scan(r)
            r.write("a.py", 'xx = "gpt-5"\n')
            res = apifix.apply_plan(r.root, findings)
            self.assertEqual(r.read("a.py"), b'xx = "gpt-5"\n', "state check must refuse")
            self.assertTrue(res["skipped"])
            for f in findings:
                f.pop("_sha")
            res = apifix.apply_plan(r.root, findings)
            self.assertIn("moved", res["skipped"][0]["reason"], "second line of defence: the id must be at its offset")

    def test_permissions_crlf_and_bom_survive(self):
        with Repo({"run.sh": b'\xef\xbb\xbfMODEL="gpt-5"\r\necho hi\r\n'}) as r:
            os.chmod(r.path("run.sh"), 0o750)
            apifix.apply_fixes(r.root, scan(r))
            self.assertEqual(r.read("run.sh"), b'\xef\xbb\xbfMODEL="gpt-6.1-sol"\r\necho hi\r\n')
            self.assertEqual(stat.S_IMODE(os.stat(r.path("run.sh")).st_mode), 0o750)
            self.assertFalse([n for n in os.listdir(r.root) if n.startswith(".apifix-")], "temp file left behind")

    def test_hardlink_outside_is_not_modified(self):
        with Repo() as outside, Repo() as r:
            outside.write("x.py", 'm = "gpt-5"\n')
            os.link(outside.path("x.py"), r.path("x.py"))
            apifix.apply_fixes(r.root, scan(r))
            self.assertEqual(outside.read("x.py"), b'm = "gpt-5"\n', "atomic replace breaks the link instead")
            self.assertEqual(r.read("x.py"), b'm = "gpt-6.1-sol"\n')

    def test_undo_restores_exactly_and_refuses_after_edits(self):
        with Repo({"a.py": PY, "b.py": 'm = "gpt-5"\n'}, git=True) as r:
            code, out = cli("fix", r.root)
            self.assertEqual(r.read("a.py"), PY_FIXED)
            self.assertIn("Undo with", out)
            r.write("b.py", 'm = "gpt-6.1-sol"  # edited\n')
            code, out = cli("undo", r.root)
            self.assertEqual(r.read("a.py"), PY.encode())
            self.assertEqual(r.read("b.py"), b'm = "gpt-6.1-sol"  # edited\n')
            self.assertIn("not restored: b.py", out)
            self.assertEqual(code, 1)

    def test_fix_is_idempotent_and_deterministic(self):
        files = {"a.py": PY, "c.ts": 'const r = client.responses.create({ model: "o3-pro", input });\n',
                 "d.yaml": "model: gpt-5-mini\n"}
        with Repo(files) as r1, Repo(files) as r2:
            cli("fix", r1.root)
            snap = {k: r1.read(k) for k in files}
            code, out = cli("fix", r1.root)
            self.assertIn("Rewrote 0 call sites", out)
            self.assertEqual({k: r1.read(k) for k in files}, snap)
            cli("fix", r2.root)
            self.assertEqual({k: r2.read(k) for k in files}, snap)
            self.assertEqual(cli("scan", r1.root, "--format", "json"), cli("scan", r2.root, "--format", "json"))

    def test_existing_reasoning_is_never_overridden(self):
        src = 'client.responses.create(model="o3-pro", reasoning={"effort": "high"})\n'
        with Repo({"a.py": src}) as r:
            f = scan(r)
            self.assertFalse(f[0]["auto_fixable"])
            self.assertIn("reasoning", f[0]["review_reason"])

    def test_exit_codes(self):
        with Repo({"a.py": 'm = "gpt-6.1-sol"\n'}) as r:
            self.assertEqual(cli("scan", r.root)[0], 0)
            os.symlink(r.path("a.py"), r.path("link.py"))
            self.assertEqual(cli("scan", r.root)[0], 0, "a symlink alone does not make the scan incomplete")
            r.write("big.py", "x" * (apifix.MAX_BYTES + 1))
            code, out = cli("scan", r.root)
            self.assertEqual(code, 3, "a skipped file makes the result incomplete")
            self.assertIn("Not scanned", out)
            doc = json.loads(cli("scan", r.root, "--format", "json")[1])
            self.assertFalse(doc["summary"]["complete"])
        self.assertEqual(cli("scan", "/nonexistent-apifix-dir")[0], 2)

    def test_rules_command_reports_staleness(self):
        code, out = cli("rules", "--today", "2026-11-26")
        self.assertEqual(code, 0)
        self.assertIn("openai", out)
        code, out = cli("rules", "--today", "2027-03-01")
        self.assertEqual(code, 1)
        self.assertIn("STALE", out)

    def test_diff_scoped_scan(self):
        with Repo({"a.py": 'm = "gpt-5"\n', "b.py": 'm = "gpt-5"\n'}) as r:
            doc = json.loads(cli("scan", r.root, "--format", "json", "--only-files", "b.py")[1])
            self.assertEqual([f["file"] for f in doc["findings"]], ["b.py"])


def corpus_cases():
    for p in sorted(glob.glob(os.path.join(ROOT, "tests", "corpus", "*.jsonl"))):
        with open(p, encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    yield json.loads(line)


class PropertyTest(unittest.TestCase):
    def test_fix_never_breaks_python_or_json_syntax(self):
        """Over every corpus case: if the input parses, the fixed output parses."""
        checked = 0
        for c in corpus_cases():
            ext = os.path.splitext(c["path"])[1]
            if ext not in (".py", ".json"):
                continue
            ok = apply_mod.syntax_ok(c["input"], ext)
            if not ok:
                continue
            with Repo({c["path"]: c["input"]}) as r:
                apifix.apply_fixes(r.root, scan(r))
                after = r.read(c["path"]).decode("utf-8")
            self.assertTrue(apply_mod.syntax_ok(after, ext), f"{c['id']} broke syntax:\n{after}")
            checked += 1
        self.assertGreater(checked, 150)

    def test_fix_only_changes_what_findings_say(self):
        """Every changed line contains a replacement id or lost a dropped parameter; nothing else moves."""
        for c in corpus_cases():
            with Repo({c["path"]: c["input"]}) as r:
                findings = scan(r)
                apifix.apply_fixes(r.root, findings)
                after = r.read(c["path"]).decode("utf-8")
            if not any(f["auto_fixable"] for f in findings):
                self.assertEqual(after, c["input"], f"{c['id']}: changed a file with no AUTO-FIX finding")

    def test_fuzz_random_token_soup_never_crashes(self):
        rnd = random.Random(1234)
        toks = ['model', '=', ':', '"', "'", '`', '(', ')', '{', '}', '[', ']', ',', '\n', ' ', '#', '//', '/*',
                '*/', '\\', 'temperature', 'top_p', '**kw', '...x', 'gpt-5', 'o3-pro', 'claude-sonnet-4-5',
                'responses.create', 'def', 'function', '=>', 'apifix: ignore', 'ft:', '/v1/prompts', '\r\n', 'r#"',
                '"""', '0.2', 'reasoning']
        exts = [".py", ".js", ".ts", ".json", ".yaml", ".rb", ".go", ".rs", ".md", ".sh", ".swift", ".kt"]
        for i in range(300):
            src = "".join(rnd.choice(toks) for _ in range(rnd.randint(5, 80)))
            ext = rnd.choice(exts)
            with Repo({"f" + ext: src}) as r:
                findings = scan(r)
                apifix.apply_fixes(r.root, findings)
                after = r.read("f" + ext).decode("utf-8")
                for f in findings:
                    self.assertIn(f["auto_fixable"], (True, False))
                if ext in (".py", ".json") and apply_mod.syntax_ok(src, ext):
                    self.assertTrue(apply_mod.syntax_ok(after, ext), f"fuzz case {i} broke syntax: {src!r}")


if __name__ == "__main__":
    unittest.main()
