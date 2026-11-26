"""Security / robustness tests, round 2: an attacker controls the repository being scanned.

Run with: python3 -m unittest tests.test_security2 -v

Scope: what was added after round 1 (apifixlib package, undo journal, fix --dry-run/--diff, --changed-list and
the action's add-paths step, GITHUB_OUTPUT delimiter, stop-commands, markdown escaping, secret redaction,
Dockerfile scanning, raw/triple-quoted strings, REVIEW heuristics, conflict resolver, atomic_write, _within).

Tests named test_vuln2_* reproduce a confirmed issue and FAIL on the code they were written against; they pass
once the issue is fixed. Tests named test_safe2_* document attacks that were tried and are already blocked.
See tests/corpus/SECURITY_REPORT_2.md for scenarios, impact and suggested fixes.
"""
import contextlib
import datetime as dt
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import apifix  # noqa: E402
from apifixlib import apply as apply_mod  # noqa: E402

RULES_DIR = os.path.join(ROOT, "rules")
TODAY = dt.date(2026, 11, 26)
META, RULES = apifix.load_rules(RULES_DIR)


# ---------------------------------------------------------------------------------------------
# Helpers (copied from tests/test_security.py so this file stands alone)


class Repo:
    """A throwaway repo on disk. Keys are relative paths (str or bytes)."""

    def __init__(self, files=None):
        self.dir = tempfile.TemporaryDirectory()
        self.root = self.dir.name
        for rel, content in (files or {}).items():
            self.write(rel, content)

    def path(self, rel):
        if isinstance(rel, bytes):
            return os.path.join(os.fsencode(self.root), rel)
        return os.path.join(self.root, rel)

    def write(self, rel, content):
        p = self.path(rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        mode = "wb" if isinstance(content, bytes) else "w"
        kw = {} if isinstance(content, bytes) else {"encoding": "utf-8", "newline": ""}
        with open(p, mode, **kw) as f:
            f.write(content)

    def read(self, rel):
        with open(self.path(rel), encoding="utf-8", newline="") as f:
            return f.read()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        # chmod back anything a test made read-only, so cleanup works for non-root users too
        for d, _, names in os.walk(self.root):
            for n in names:
                with contextlib.suppress(OSError):
                    os.chmod(os.path.join(d, n), 0o644)
        self.dir.cleanup()


def scan(repo):
    return apifix.scan(repo.root, RULES, None, today=TODAY)


def fix(repo):
    findings = scan(repo)
    apifix.apply_fixes(repo.root, findings)
    return findings


def runner_lines(output):
    """Split output the way the Actions runner reads a step's stdout (\\r, \\n and \\r\\n end a line)."""
    return re.split(r"\r\n|\r|\n", output)


def runner_commands(output):
    """Workflow commands the runner would act on (lines starting with '::' after leading whitespace),
    honouring ::stop-commands::<token> ... ::<token>:: for random hex tokens that are resumed later."""
    lines = runner_lines(output)
    cmds, stop = [], None
    for k, line in enumerate(lines):
        s = line.lstrip()
        if stop is not None:
            if s == f"::{stop}::":
                stop = None
            continue
        if s.startswith("::"):
            m = re.match(r"::stop-commands::(.+)$", s)
            if m:
                stop = m.group(1)
                resumed = any(x.lstrip() == f"::{stop}::" for x in lines[k + 1:])
                if not (re.fullmatch(r"[0-9a-f]{16,}", stop) and resumed):
                    cmds.append(s)
                continue
            cmds.append(s)
    return cmds


def main_output(argv):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        apifix.main(argv)
    return out.getvalue()


def run_isolated(code, timeout=1.5):
    """Run code in a child Python with a 1 GiB address-space cap. Returns (finished, returncode, stderr)."""
    def limit():
        import resource
        resource.setrlimit(resource.RLIMIT_AS, (1 << 30, 1 << 30))
    try:
        p = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True,
                           timeout=timeout, preexec_fn=limit)
        return True, p.returncode, p.stderr
    except subprocess.TimeoutExpired:
        return False, None, "timed out"


def timed_scan_isolated(files, timeout):
    """Write `files` into a temp repo and scan it in a child process. Returns (finished, stderr).

    The child is killed after `timeout` seconds, so a quadratic case fails fast instead of hanging the suite."""
    d = tempfile.mkdtemp()
    try:
        for rel, content in files.items():
            p = os.path.join(d, rel)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-8", newline="") as f:
                f.write(content)
        code = ("import sys, datetime as dt; sys.path.insert(0, %r); import apifix; "
                "m, r = apifix.load_rules(%r); apifix.scan(%r, r, None, today=dt.date(2026, 11, 26))"
                % (ROOT, RULES_DIR, d))
        finished, rc, err = run_isolated(code, timeout=timeout)
        return finished and rc == 0, err
    finally:
        shutil.rmtree(d, ignore_errors=True)


def action_paths_script():
    """The python heredoc of action.yml's Fix step that turns --changed-list into add-paths."""
    with open(os.path.join(ROOT, "action.yml"), encoding="utf-8") as f:
        text = f.read()
    m = re.search(r'apifix-paths\.txt" <<\'PY\'\n(.*?)\n[ \t]*PY\n', text, re.S)
    assert m, "add-paths heredoc not found in action.yml"
    return textwrap.dedent(m.group(1))


def peter_evans_split(value):
    """How peter-evans/create-pull-request reads `add-paths` (utils.getInputAsArray):
    value.split(/[\\n,]+/).map(s => s.trim()).filter(x => x !== ''); then `git add -- <each>` (pathspecs)."""
    return [s.strip() for s in re.split(r"[\n,]+", value) if s.strip()]


def action_add_paths(repo_root, scan_path="."):
    """Run `fix --changed-list` and the action's own add-paths script, exactly as action.yml does.
    Returns the add-paths entries as the PR action would see them."""
    tmp = tempfile.mkdtemp()
    try:
        changed = os.path.join(tmp, "changed.txt")
        subprocess.run([sys.executable, "-I", os.path.join(ROOT, "apifix.py"), "fix", "--changed-list", changed,
                        "--", scan_path], cwd=repo_root, capture_output=True, text=True, timeout=60)
        if not os.path.exists(changed):
            return []
        p = subprocess.run([sys.executable, "-I", "-", scan_path, changed], input=action_paths_script(),
                           cwd=repo_root, capture_output=True, text=True, timeout=60)
        return peter_evans_split(p.stdout)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def git(cwd, *args):
    return subprocess.run(["git", "-c", "user.email=t@example.invalid", "-c", "user.name=t", *args], cwd=cwd,
                          capture_output=True, text=True, timeout=60)


# ---------------------------------------------------------------------------------------------
# 1. Action: --changed-list -> add-paths


@unittest.skipUnless(shutil.which("git") and os.name == "posix", "needs git and POSIX file names")
class AddPathsTest(unittest.TestCase):
    def test_vuln2_glob_file_name_in_add_paths_commits_other_workspace_files(self):
        # HIGH: add-paths entries are git pathspecs. A committed file literally named `*.json` that apifix
        # fixes ends up in add-paths as `*.json`, and `git add -- *.json` stages every changed or untracked
        # .json file in the workspace, e.g. a credentials file an earlier step wrote (gha-creds-*.json).
        # Fixed by refusing to write such files (reported as skipped), so they never reach add-paths.
        with Repo({"*.json": '{"model": "claude-sonnet-4-5"}\n', "app.json": '{"name": "x"}\n',
                   "ok.json": '{"model": "claude-sonnet-4-5"}\n'}) as repo:
            git(repo.root, "init", "-q")
            git(repo.root, "add", "-A")
            git(repo.root, "commit", "-qm", "init")
            repo.write("gha-creds-3f9a.json", '{"private_key": "-----BEGIN PRIVATE KEY-----..."}\n')
            paths = action_add_paths(repo.root)
            self.assertEqual(paths, ["ok.json"])
            git(repo.root, "add", "--", *paths)
            staged = git(repo.root, "diff", "--cached", "--name-only", "-z").stdout.split("\0")
            staged = [s for s in staged if s]
            self.assertEqual(staged, ["ok.json"], f"add-paths {paths!r} staged {staged!r}")
            self.assertIn("claude-sonnet-4-5", repo.read("*.json"))

    def test_vuln2_comma_or_spaces_in_file_name_split_add_paths(self):
        # HIGH (same root cause): peter-evans splits add-paths on "," and trims each entry, so a fixed file
        # named "app.py,.env" becomes the two pathspecs "app.py" and ".env", and " x.py" becomes "x.py".
        # Every add-paths entry must be exactly a file apifix changed; such names are refused instead.
        with Repo({"app.py,.env": 'MODEL="claude-sonnet-4-5"\n', " lead.py": 'm = "claude-sonnet-4-5"\n',
                   "ok.py": 'm = "claude-sonnet-4-5"\n'}) as repo:
            paths = action_add_paths(repo.root)
            self.assertEqual(paths, ["ok.py"], f"add-paths entries are not the changed files: {paths!r}")
            self.assertIn("claude-sonnet-4-5", repo.read("app.py,.env"))
            self.assertIn("claude-sonnet-4-5", repo.read(" lead.py"))

    def test_safe2_newline_and_cr_in_file_name_never_reach_add_paths(self):
        # A file name with \n or \r would add lines to the changed list / GITHUB_OUTPUT heredoc. apply.py
        # refuses to write files with control characters in their name, so they never get listed.
        with Repo({"a\nb.py": 'm = "claude-sonnet-4-5"\n', "c\rd.py": 'm = "claude-sonnet-4-5"\n',
                   "ok.py": 'm = "claude-sonnet-4-5"\n'}) as repo:
            self.assertEqual(action_add_paths(repo.root), ["ok.py"])
            self.assertIn("claude-sonnet-4-5", repo.read("a\nb.py"))

    def test_safe2_github_output_delimiter_is_random(self):
        with open(os.path.join(ROOT, "action.yml"), encoding="utf-8") as f:
            text = f.read()
        self.assertIn('D="APIFIX_EOF_$(python3 -I -c \'import secrets; print(secrets.token_hex(16))\')"', text)
        self.assertIn('echo "paths<<$D"', text)


# ---------------------------------------------------------------------------------------------
# 2. Output channels: workflow commands, annotations, markdown, secrets


class OutputTest(unittest.TestCase):
    def test_vuln2_fix_diff_output_can_inject_workflow_commands(self):
        # MEDIUM: `fix --dry-run --diff` (README: "show the exact change") prints context lines raw, with no
        # stop-commands and no `::` neutralising. In CI, a repo line `::add-mask::...`, `::error ...` or a
        # lone \r followed by `::...` becomes a workflow command.
        src = 'x = 1\n::error title=pwned::injected\nm = "claude-sonnet-4-5"\n\r::add-mask::y\n'
        with Repo({"a.py": src}) as repo:
            out = main_output(["fix", repo.root, "--dry-run", "--diff"])
            self.assertIn("claude-sonnet-5-5", out)
            self.assertEqual(runner_commands(out), [], out)

    def test_vuln2_annotation_file_property_keeps_bidi_and_escape_characters(self):
        # LOW: messages go through clean(), but the annotation's file= property only gets %-escaping. A file
        # name with U+202E (right-to-left override) or ESC sequences reaches the log and the annotation raw,
        # so the annotation can display a different file name than the real one.
        name = "invoice‮yp.\x1b[8m.py"
        with Repo({name: 'm = "gpt-5"\n'}) as repo:
            out = main_output(["scan", repo.root, "--format", "github"])
            ann = [ln for ln in out.splitlines() if ln.startswith("::error") or ln.startswith("::warning")]
            self.assertTrue(ann)
            self.assertNotRegex(ann[0], "[‪-‮⁦-⁩\x1b]", repr(ann[0]))

    def test_vuln2_common_secret_formats_are_redacted(self):
        # LOW: redaction misses GitHub fine-grained tokens, Stripe keys (underscore) and GitLab tokens.
        secrets_ = ["github_pat_11ABCDEFG0123456789_abcdefghijklmnopqrstuvwxyzABCDEF",
                    "sk_live_51HxABCDEFGHIJKLMNOPqrstuv", "glpat-ABCDEFGHIJKLMNOPqrst"]
        for s in secrets_:
            with self.subTest(secret=s[:10]), Repo({"a.py": f'TOKEN = "{s}"; m = "gpt-5"\n'}) as repo:
                f = scan(repo)[0]
                self.assertNotIn(s[12:24], f["code"], f["code"])

    def test_safe2_text_report_in_fix_output_neutralises_commands(self):
        src = 'm = "gpt-4o-mini-tts"  # \r::add-mask::x  ::error::y\n'
        with Repo({"a.py": src}) as repo:
            out = main_output(["fix", repo.root, "--dry-run"])
            self.assertEqual(runner_commands(out), [], out)

    def test_safe2_github_output_is_fenced_with_random_stop_commands(self):
        with Repo({"a.py": 'm = "gpt-5"  # ::stop-commands::abc\n::error::x\n'}) as repo:
            out = main_output(["scan", repo.root, "--format", "github"])
            self.assertEqual([c for c in runner_commands(out) if not c.startswith(("::error file=", "::warning file="))],
                             [], out)

    def test_safe2_markdown_review_reason_and_callee_are_escaped(self):
        # The o3-pro codemod puts the callee name into review_reason; md_cell escapes it.
        src = 'x.chat.completions.create(model="o3-pro")  # <img src=x> @team [a](http://e)\n'
        with Repo({"a<b>|@x.py": src}) as repo:
            out = main_output(["scan", repo.root, "--format", "markdown"])
            self.assertNotIn("<img", out)
            self.assertNotIn("<b>", out)
            self.assertNotIn("@x", out)
            rows = [ln for ln in out.splitlines() if ln.startswith("| ") and "o3-pro" in ln]
            self.assertEqual(rows[0].count("|"), 7, rows)


# ---------------------------------------------------------------------------------------------
# 3. Codemod correctness: AUTO-FIX that should be REVIEW


class CodemodTest(unittest.TestCase):
    def one(self, rel, src):
        with Repo({rel: src}) as repo:
            findings = fix(repo)
            return findings, repo.read(rel)

    def assert_review_or_removed(self, findings, out, needle):
        auto = [f for f in findings if f["auto_fixable"]]
        self.assertFalse(auto and needle in out,
                         f"AUTO-FIX renamed the model but the request still sets a parameter the new model "
                         f"rejects:\n{out}")

    def test_vuln2_python_temperature_set_after_the_dict_literal_is_auto_fix(self):
        # MEDIUM: once plan_call succeeds, review_if is never checked against the rest of the file. A request
        # dict whose temperature is set on the next line ships as AUTO-FIX, and the API rejects every call (400).
        src = ('params = {"model": "claude-sonnet-4-5", "max_tokens": 10}\n'
               'params["temperature"] = 0.7\n'
               'client.messages.create(**params)\n')
        findings, out = self.one("a.py", src)
        self.assert_review_or_removed(findings, out, 'params["temperature"]')

    def test_vuln2_python_temperature_in_extra_body_variable_is_auto_fix(self):
        src = ('opts = {"temperature": 0.2}\n'
               'client.messages.create(model="claude-sonnet-4-5", max_tokens=10, extra_body=opts)\n')
        findings, out = self.one("a.py", src)
        self.assert_review_or_removed(findings, out, '{"temperature": 0.2}')

    def test_safe2_js_temperature_set_on_request_object_is_review(self):
        # Was AUTO-FIX when first tried; the property-read SETTER heuristic now makes it REVIEW.
        src = ('const req = { model: "claude-sonnet-4-5", max_tokens: 10 };\n'
               'req.temperature = 0.3;\n'
               'await client.messages.create(req);\n')
        findings, out = self.one("a.js", src)
        self.assert_review_or_removed(findings, out, "req.temperature = 0.3")

    def test_vuln2_dockerfile_name_prefix_turns_docs_and_data_into_auto_fix(self):
        # MEDIUM: any name starting with "Dockerfile"/"Containerfile" is lexed as a Dockerfile, which also
        # overrides the documentation / data policy: Dockerfile.md and Dockerfile.jsonl are rewritten.
        for rel, src in (("Dockerfile.md", "Use `claude-sonnet-4-5` for this image.\n"),
                         ("Containerfile.jsonl", '{"model": "claude-sonnet-4-5", "output": "hi"}\n')):
            with self.subTest(rel=rel):
                findings, out = self.one(rel, src)
                self.assertFalse(findings[0]["auto_fixable"], f"{rel} is {findings[0]['context']}, not code")
                self.assertEqual(out, src)

    def test_vuln2_dockerfile_name_prefix_mislexes_typescript(self):
        # MEDIUM: DockerfileBuilder.ts is lexed with `#` comments: `this.#n, temperature: 0.5` becomes a
        # comment, the codemod does not see `temperature`, and the finding is AUTO-FIX.
        src = ('client.messages.create({\n  model: "claude-sonnet-4-5",\n'
               '  max_tokens: this.#n, temperature: 0.5,\n});\n')
        findings, out = self.one("DockerfileBuilder.ts", src)
        self.assert_review_or_removed(findings, out, "temperature: 0.5")

    def test_vuln2_js_division_after_increment_hides_temperature(self):
        # LOW: `/` after `++`/`--` is read as the start of a regex literal, which swallows the next keys.
        src = ('client.messages.create({\n  model: "claude-sonnet-4-5",\n'
               '  max_tokens: n++ / 2, temperature: 0.5, top_p: 1 / 1,\n});\n')
        findings, out = self.one("a.js", src)
        self.assert_review_or_removed(findings, out, "temperature: 0.5")

    @unittest.skipIf(sys.version_info < (3, 12), "nested same-quote f-strings are Python 3.12+ syntax")
    def test_safe2_python_fstring_with_nested_quotes_still_parses(self):
        src = 'x = f"{d["k"]}"\nclient.messages.create(model="claude-sonnet-4-5", temperature=0, max_tokens=1)\n'
        findings, out = self.one("a.py", src)
        import ast
        ast.parse(out)
        self.assertNotIn("temperature", out)

    def test_safe2_rust_and_swift_raw_strings_hide_quotes(self):
        rs = 'let s = r#"say "hi", temperature"#;\nlet m = json!({"model": "claude-sonnet-4-5", "temperature": 0});\n'
        findings, out = self.one("a.rs", rs)
        self.assert_review_or_removed(findings, out, '"temperature": 0')

    def test_safe2_overlapping_fixes_become_review(self):
        src = 'c.create(model="claude-sonnet-4-5", temperature=c.create(model="claude-opus-4-5", top_p=1))\n'
        findings, out = self.one("a.py", src)
        import ast
        ast.parse(out)
        self.assertEqual(sum(f["auto_fixable"] for f in findings), 1)

    def test_safe2_lambda_and_class_keywords_are_not_edited(self):
        src = 'f = (lambda model="claude-sonnet-4-5", temperature=0: (model, temperature))\n'
        findings, out = self.one("a.py", src)
        self.assertIn("temperature=0", out)


# ---------------------------------------------------------------------------------------------
# 4. Algorithmic complexity (each case is bounded by a child-process timeout)


class ComplexityTest(unittest.TestCase):
    def test_vuln2_azure_heuristic_regex_is_not_quadratic(self):
        # MEDIUM/HIGH: AZURE = `azure[\w.]*openai|openai[\w./-]*azure` backtracks over the whole word for
        # every "azure"/"openai" in it. 200 kB costs ~36 s, 2 MB about an hour, per file and per scan (the
        # action scans 3-4 times), so a fork PR in `mode: check` can run into the 6 h job limit.
        ok, err = timed_scan_isolated({"a.py": 'm = "gpt-5"\n' + "azure" * 20000 + "\n"}, timeout=3)
        self.assertTrue(ok, err)

    def test_vuln2_js_regex_literal_scan_is_not_quadratic(self):
        # MEDIUM: every `/` after an operator rescans to the end of the line looking for the closing `/`;
        # "(/[" keeps the scanner in a character class, so each attempt fails at end of line: O(n^2).
        ok, err = timed_scan_isolated({"a.js": 'm = "gpt-5"\n' + "(/[" * 6000 + "\n"}, timeout=3)
        self.assertTrue(ok, err)

    def test_vuln2_many_model_keys_in_one_object_are_not_quadratic(self):
        # MEDIUM: plan_call re-parses every item of the container for every finding in it. One JSON object
        # with N duplicate "model" keys (valid JSON) costs O(N^2): 112 kB ~36 s.
        src = "{" + ",".join(['"model":"claude-sonnet-4-5"'] * 3000) + "}\n"
        ok, err = timed_scan_isolated({"a.json": src}, timeout=3)
        self.assertTrue(ok, err)

    def test_vuln2_apifixignore_cost_is_not_depth_times_patterns(self):
        # MEDIUM: is_ignored() runs fnmatch for every pattern x every path prefix, for every directory and file.
        # Cost is O(patterns x depth^2): 2,000 patterns and a 300-deep tree take ~36 s; the limits allow
        # 64 kB of patterns (~17,000) and 2,048 levels (hours).
        files = {".apifixignore": "\n".join(f"zz{i}*" for i in range(1000)),
                 "/".join(["d"] * 150) + "/a.py": "x = 1\n"}
        ok, err = timed_scan_isolated(files, timeout=3)
        self.assertTrue(ok, err)

    def test_safe2_many_keys_checked_for_rename_collisions_is_linear(self):
        # Cycle 3 added a duplicate-key check; it must not rescan the container for every key.
        src = "{" + ",".join(['"gpt-5": 1'] * 20000) + ', "gpt-6.1-sol": 2}\n'
        ok, err = timed_scan_isolated({"a.json": src}, timeout=3)
        self.assertTrue(ok, err)

    def test_safe2_callee_regex_on_long_member_chains_is_fast(self):
        src = ("a." * 140 + 'a b(model="o3-pro")\n') * 300
        ok, err = timed_scan_isolated({"a.py": src}, timeout=3)
        self.assertTrue(ok, err)

    def test_safe2_unterminated_raw_and_triple_strings_are_linear(self):
        files = {"a.rs": 'm = "gpt-5";\n' + 'r#"x' * 20000, "b.swift": 'm = "gpt-5"\n' + '#"x' * 20000,
                 "c.py": 'm = "gpt-5"\n' + '"""x' * 20000}
        ok, err = timed_scan_isolated(files, timeout=3)
        self.assertTrue(ok, err)


# ---------------------------------------------------------------------------------------------
# 5. Writes, journal and undo


@unittest.skipUnless(hasattr(os, "symlink") and os.name == "posix", "needs POSIX symlinks")
class WriteAndUndoTest(unittest.TestCase):
    def test_vuln2_read_only_file_is_rewritten_when_running_as_root(self):
        # LOW: the read-only check is os.access(W_OK), which is always true for root (container jobs, many
        # self-hosted runners). The file is replaced anyway (os.replace ignores the file's mode).
        with Repo({"a.py": 'm = "claude-sonnet-4-5"\n'}) as repo:
            os.chmod(repo.path("a.py"), 0o444)
            fix(repo)
            self.assertEqual(repo.read("a.py"), 'm = "claude-sonnet-4-5"\n', "a read-only file was rewritten")

    def test_vuln2_undo_writes_journal_content_into_dot_git(self):
        # LOW: undo trusts every journal entry. An entry for ".git/config" (a path apifix never scans or
        # writes) is restored, so a planted or crafted journal (`--journal FILE`, or a .git shipped in an
        # archive) can set core.fsmonitor / hooks: code execution on the next git command.
        with Repo({".git/config": "[core]\n\tbare = false\n", "a.py": "x = 1\n"}) as repo:
            cur = repo.read(".git/config")
            j = os.path.join(repo.root, "j.json")
            with open(j, "w") as f:
                json.dump({"schema_version": 1, "files": [{
                    "file": ".git/config", "after_sha": apply_mod._sha(cur), "before_sha": "0",
                    "before": "[core]\n\tfsmonitor = touch PWNED\n", "bom": False}]}, f)
            restored, _ = apifix.undo(repo.root, j)
            self.assertEqual(repo.read(".git/config"), cur, f"undo wrote into .git: {restored}")

    def test_safe2_undo_refuses_traversal_and_symlinked_parents(self):
        with tempfile.TemporaryDirectory() as outside, Repo({"a.py": "x = 1\n"}) as repo:
            victim = os.path.join(outside, "v.py")
            with open(victim, "w") as f:
                f.write("x = 1\n")
            os.symlink(outside, repo.path("link"))
            sha = apply_mod._sha("x = 1\n")
            j = os.path.join(repo.root, ".git-j.json")
            entries = [{"file": f, "after_sha": sha, "before": "PWNED\n"} for f in
                       ("../" + os.path.basename(outside) + "/v.py", "link/v.py", victim, "/" + victim.lstrip("/"))]
            with open(j, "w") as f:
                json.dump({"files": entries}, f)
            apifix.undo(repo.root, j)
            with open(victim) as f:
                self.assertEqual(f.read(), "x = 1\n")

    def test_safe2_journal_is_not_written_through_dot_git_symlink_or_file(self):
        with tempfile.TemporaryDirectory() as outside:
            for kind in ("symlink", "file"):
                with self.subTest(kind=kind), Repo({"a.py": 'm = "claude-sonnet-4-5"\n'}) as repo:
                    if kind == "symlink":
                        os.symlink(outside, repo.path(".git"))
                    else:
                        repo.write(".git", f"gitdir: {outside}\n")
                    main_output(["fix", repo.root])
                    self.assertEqual(os.listdir(outside), [])
                    self.assertIn("claude-sonnet-5-5", repo.read("a.py"))

    def test_safe2_journal_symlink_inside_git_is_replaced_not_followed(self):
        with tempfile.TemporaryDirectory() as outside, Repo({"a.py": 'm = "claude-sonnet-4-5"\n'}) as repo:
            os.mkdir(repo.path(".git"))
            target = os.path.join(outside, "victim.txt")
            with open(target, "w") as f:
                f.write("keep\n")
            os.symlink(target, repo.path(".git/apifix-journal.json"))
            main_output(["fix", repo.root])
            with open(target) as f:
                self.assertEqual(f.read(), "keep\n")

    def test_safe2_dry_run_writes_no_journal_and_no_changed_list(self):
        with Repo({"a.py": 'm = "claude-sonnet-4-5"\n'}) as repo:
            os.mkdir(repo.path(".git"))
            cl = repo.path("changed.txt")
            main_output(["fix", repo.root, "--dry-run", "--diff", "--changed-list", cl])
            self.assertFalse(os.path.exists(repo.path(".git/apifix-journal.json")))
            self.assertFalse(os.path.exists(cl))
            self.assertIn("claude-sonnet-4-5", repo.read("a.py"))

    def test_safe2_crafted_finding_through_symlinked_dir_is_not_written(self):
        # apply_plan re-checks lstat + realpath; a finding whose path goes through a directory symlink to
        # outside the repo is refused even if something upstream produced it.
        with tempfile.TemporaryDirectory() as outside, Repo({"a.py": 'm = "claude-sonnet-4-5"\n'}) as repo:
            with open(os.path.join(outside, "a.py"), "w") as f:
                f.write('m = "claude-sonnet-4-5"\n')
            findings = scan(repo)
            os.symlink(outside, repo.path("sub"))
            for f in findings:
                f["file"] = "sub/a.py"
            res = apifix.apply_plan(repo.root, findings)
            self.assertEqual(res["files"], [])
            with open(os.path.join(outside, "a.py")) as f:
                self.assertIn("claude-sonnet-4-5", f.read())


if __name__ == "__main__":
    unittest.main()
