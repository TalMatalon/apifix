"""Security / robustness tests: an attacker controls the repository being scanned.

Run with: python3 -m unittest tests.test_security -v

Tests named test_vuln_* reproduce a confirmed issue and FAIL on the code they were written against;
they pass once the issue is fixed. Tests named test_safe_* document things that were checked and are
already safe. See tests/corpus/SECURITY_REPORT.md for details and suggested fixes.
"""
import ast
import contextlib
import datetime as dt
import io
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import apifix  # noqa: E402

RULES_DIR = os.path.join(ROOT, "rules")
TODAY = dt.date(2026, 11, 26)
META, RULES = apifix.load_rules(RULES_DIR)

# An annotation line exactly as apifix should emit it (properties contain no raw , : \r \n).
ANNOTATION = re.compile(r"^::(error|warning) file=[^,:\r\n]*,line=\d+,col=\d+,title=apifix::[^\r\n]*$")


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
    """Workflow commands the runner would act on: lines that start with '::' after leading whitespace,
    honouring ::stop-commands::<token> ... ::<token>::.

    A stop-commands block counts as apifix's own (a legitimate way to fence the report) only when its
    token is a random-looking hex string of 16+ chars that is resumed later; any other stop-commands is
    returned as a command, because an injected one silences the annotations that follow."""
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


# ---------------------------------------------------------------------------------------------
# 1. Filesystem: symlinks, special files, odd trees


@unittest.skipUnless(hasattr(os, "symlink") and os.name == "posix", "needs POSIX symlinks")
class FilesystemTest(unittest.TestCase):
    def test_vuln_symlinked_file_outside_repo_is_not_read_or_rewritten(self):
        # HIGH: git stores symlinks. `fix` writes through them to files outside the repo, and `scan`
        # prints lines of the outside file (log / step summary / PR body).
        with Repo({"secret.py": 'API_KEY = "sk-live-123"; model = "gpt-5"\n'}) as outside, Repo() as repo:
            os.symlink(outside.path("secret.py"), repo.path("link.py"))
            findings = fix(repo)
            self.assertEqual(outside.read("secret.py"), 'API_KEY = "sk-live-123"; model = "gpt-5"\n',
                             "fix wrote through a symlink to a file outside the repo")
            self.assertFalse(any("sk-live" in f["code"] for f in findings),
                             "scan read and echoed a file outside the repo")

    def test_vuln_symlink_to_dev_zero_does_not_hang(self):
        # HIGH (availability): `zero.txt -> /dev/zero` has size 0, passes MAX_BYTES, and read() never ends.
        with Repo() as repo:
            os.symlink("/dev/zero", repo.path("zero.txt"))
            ok, rc, err = run_isolated(f"import apifix;m,r=apifix.load_rules('rules');apifix.scan({repo.root!r}, r)")
            self.assertTrue(ok and rc == 0, f"scan did not finish cleanly: {(err.strip().splitlines() or [''])[-1]}")

    def test_vuln_apifixignore_symlink_to_dev_zero_does_not_hang(self):
        with Repo() as repo:
            os.symlink("/dev/zero", repo.path(".apifixignore"))
            ok, rc, err = run_isolated(f"import apifix;m,r=apifix.load_rules('rules');apifix.scan({repo.root!r}, r)")
            self.assertTrue(ok and rc == 0, f"scan did not finish cleanly: {(err.strip().splitlines() or [''])[-1]}")

    def test_vuln_dangling_symlink_does_not_crash_scan(self):
        # MEDIUM: os.path.getsize() is outside the try in read_lines(): one dangling `x.py` link kills the scan.
        with Repo({"app.py": 'm = "gpt-5"\n'}) as repo:
            os.symlink("/nonexistent/apifix-target", repo.path("dangling.py"))
            findings = scan(repo)
            self.assertEqual([f["file"] for f in findings], ["app.py"])

    def test_vuln_deep_directory_tree_does_not_crash(self):
        # LOW: os.walk is recursive before Python 3.12 (ubuntu-22.04's python3 is 3.10): RecursionError.
        with Repo() as repo:
            p = repo.root
            for _ in range(1100):
                p = os.path.join(p, "a")
                os.mkdir(p)
            with open(os.path.join(p, "x.py"), "w") as f:
                f.write('m = "gpt-5"\n')
            try:
                self.assertEqual(len(scan(repo)), 1)
            finally:  # shutil.rmtree is recursive before Python 3.13: remove the tree bottom-up
                os.remove(os.path.join(p, "x.py"))
                while p != repo.root:
                    os.rmdir(p)
                    p = os.path.dirname(p)

    def test_safe_directory_symlinks_and_loops_are_not_followed(self):
        with Repo({"x.py": 'm = "gpt-5"\n'}) as outside, Repo() as repo:
            os.symlink(outside.root, repo.path("ext"))
            os.symlink(repo.root, repo.path("loop"))
            self.assertEqual(scan(repo), [])

    def test_safe_repo_rules_dir_is_not_used(self):
        # The rules always come from the action's own directory, never from the scanned repo.
        with Repo({"rules/evil.json": '{"provider":"x","source":"x","checked":"2000-01-01","entries":['
                                      '{"shutdown":"2000-01-01","kind":"model","map":{"print":"os.system"}}]}',
                   "a.py": 'print("hi")\n'}) as repo:
            import json
            out = main_output(["scan", repo.root, "--format", "json"])
            self.assertEqual(json.loads(out)["findings"], [])

    def test_safe_path_starting_with_dash_after_double_dash(self):
        # argparse honours "--", so the action can pass a user path safely as: scan -- "$SCAN_PATH".
        with Repo({"-weird/a.py": 'm = "gpt-5"\n'}) as repo:
            cwd = os.getcwd()
            try:
                os.chdir(repo.root)
                out = main_output(["scan", "--format", "json", "--", "-weird"])
            finally:
                os.chdir(cwd)
            self.assertIn('"gpt-5"', out)

    def test_safe_huge_file_is_skipped_quickly(self):
        with Repo({"big.py": 'm = "gpt-5"\n' + "x" * (apifix.MAX_BYTES + 10)}) as repo:
            t = time.time()
            self.assertEqual(scan(repo), [])
            self.assertLess(time.time() - t, 1.0)

    def test_safe_binary_utf16_and_invalid_utf8_are_not_rewritten(self):
        files = {"a.py": b'm = "gpt-5"\n\xff\xfe\x00',
                 "b.py": 'm = "gpt-5"\n'.encode("utf-16"),
                 "c.json": b'\x00\x01{"model": "gpt-5"}\x80'}
        with Repo(files) as repo:
            fix(repo)
            for rel, content in files.items():
                with open(repo.path(rel), "rb") as f:
                    self.assertEqual(f.read(), content, rel)

    def test_safe_utf8_bom_is_preserved(self):
        with Repo({"a.py": '﻿m = "gpt-5"\n'}) as repo:
            fix(repo)
            self.assertEqual(repo.read("a.py"), '﻿m = "gpt-6.1-sol"\n')


# ---------------------------------------------------------------------------------------------
# 2. Output injection: workflow commands, step summary, PR body


class OutputInjectionTest(unittest.TestCase):
    def github_output(self, repo):
        return main_output(["scan", repo.root, "--format", "github"])

    def assert_only_our_annotations(self, out, n):
        cmds = runner_commands(out)
        bad = [c for c in cmds if not ANNOTATION.match(c)]
        self.assertEqual(bad, [], "output would run workflow commands apifix did not intend")
        self.assertEqual(len(cmds), n)

    def test_vuln_annotation_file_property_is_escaped(self):
        # MEDIUM: ',' and ':' in a file name are not escaped in file=..., so a file name can set its own
        # line/col/title properties (spoofed annotations on any line).
        with Repo({"a,line=999,title=x.py": 'm = "gpt-5"\n'}) as repo:
            out = io.StringIO()
            apifix.github_annotations(scan(repo), repo.root, out)
            line = out.getvalue().strip()
            self.assertRegex(line, ANNOTATION)
            self.assertIn("a%2Cline=999%2Ctitle=x.py", line)

    @unittest.skipUnless(os.name == "posix", "newline in a file name")
    def test_vuln_newline_in_file_name_cannot_inject_workflow_command(self):
        # HIGH: a file named "a\n::add-mask::...py" (legal in git) starts a new workflow command, both in
        # the ::error line and in the text report printed by --format github.
        with Repo({"a\n::add-mask::injected.py": 'm = "gpt-5"\n',
                   "b\r::error file=x::spoofed.py": 'm = "gpt-5"\n'}) as repo:
            self.assert_only_our_annotations(self.github_output(repo), 2)

    def test_vuln_code_line_cannot_inject_workflow_command(self):
        # HIGH: the report echoes the code line. The runner splits lines on \r too, and trims leading
        # spaces before looking for "::", so code can emit ::stop-commands::, ::add-mask::, ::error ...
        code = ('m = "gpt-5"  \r::stop-commands::pwned\n'
                '::warning file=README.md,line=1::fake finding  gpt-5\n')
        with Repo({"notes.txt": code}) as repo:
            self.assert_only_our_annotations(self.github_output(repo), 2)

    @unittest.skipUnless(sys.platform.startswith("linux"), "needs a non-UTF-8 file name")
    def test_vuln_report_survives_non_utf8_file_name(self):
        # MEDIUM: a file name with invalid UTF-8 bytes becomes a surrogate escape; printing it to a strict
        # UTF-8 stdout (Actions runners) raises UnicodeEncodeError, so the report / fix step crashes.
        with Repo({b"\xff.py": 'm = "gpt-5"\n'}) as repo:
            findings = scan(repo)
            for fn in (lambda o: apifix.report(findings, META, o),
                       lambda o: apifix.github_annotations(findings, repo.root, o),
                       lambda o: apifix.markdown_report(findings, META, o)):
                buf = io.TextIOWrapper(io.BytesIO(), encoding="utf-8")  # errors="strict", like CI
                fn(buf)
                buf.flush()

    def test_vuln_report_cannot_break_out_of_code_fence(self):
        # MEDIUM: action.yml puts the text report inside a ``` fence in the step summary and the PR body.
        # A code line (or file name) with ``` closes the fence; what follows is live markdown: links,
        # images (tracking pixels), @mentions, "Fixes #1" (closes issues when the PR is merged).
        code = 'm = "gpt-5"  # ```\n![x](https://attacker.example/p.png) @everyone Fixes #1\n'
        with Repo({"app.py": code, "x```.py": 'm = "gpt-5"\n'}) as repo:
            out = io.StringIO()
            apifix.report(scan(repo), META, out)
            self.assertNotIn("```", out.getvalue())

    def test_safe_markdown_report_escapes_html_mentions_and_tables(self):
        name = "a<img src=x onerror=alert(1)>|@org`.py" if os.name == "posix" else "a@org.py"
        with Repo({name: 'm = "gpt-5"\n'}) as repo:
            out = io.StringIO()
            apifix.markdown_report(scan(repo), META, out)
            text = out.getvalue()
            self.assertNotIn("<img", text)
            self.assertNotIn("@org", text)
            row = [ln for ln in text.splitlines() if "gpt-5" in ln and ln.startswith("|")][0]
            self.assertEqual(row.count("|"), 7)

    def test_safe_json_output_is_one_document(self):
        with Repo({"a.py": 'm = "gpt-5"  # "\n'}) as repo:
            import json
            self.assertEqual(len(json.loads(main_output(["scan", repo.root, "--format", "json"]))["findings"]), 1)


# ---------------------------------------------------------------------------------------------
# 3. Codemod correctness: input that makes the fix produce broken or harmful code


class CodemodCorrectnessTest(unittest.TestCase):
    def one(self, rel, src):
        with Repo({rel: src}) as repo:
            findings = fix(repo)
            return findings, repo.read(rel)

    def test_vuln_python_def_parameter_is_not_deleted(self):
        # HIGH: `model="..."` as a *default parameter* looks like a call argument; the codemod deletes the
        # `temperature` parameter from the function signature, and the body now raises NameError.
        src = ('def ask(prompt, model="claude-sonnet-4-5", temperature=0.2):\n'
               '    return client.messages.create(model=model, temperature=temperature)\n')
        _, out = self.one("a.py", src)
        params = [a.arg for a in ast.parse(out).body[0].args.args]
        self.assertIn("temperature", params, out)

    def test_vuln_typescript_signature_parameter_is_not_deleted(self):
        src = 'function ask(model: string = "claude-sonnet-4-5", temperature: number = 0.2) { return temperature; }\n'
        _, out = self.one("a.ts", src)
        self.assertIn("temperature: number", out)

    def test_vuln_js_destructuring_default_is_not_deleted(self):
        src = 'function ask({ model = "claude-sonnet-4-5", temperature = 0.2 } = {}) { return temperature; }\n'
        _, out = self.one("a.js", src)
        self.assertIn("temperature = 0.2", out)

    def test_vuln_string_positional_argument_is_not_a_model_key(self):
        # MEDIUM: KEY_RE accepts an opening quote with no closing quote, so the positional string
        # "model: claude-sonnet-4-5" counts as a `model` key and an unrelated kwarg is deleted.
        _, out = self.one("a.py", 'metrics.record("model: claude-sonnet-4-5", temperature=0.7)\n')
        self.assertIn("temperature=0.7", out)

    def assert_not_left_behind(self, findings, out, needle):
        # Either the rejected parameter is removed, or the finding is REVIEW (not silently "fixed").
        auto = [f for f in findings if f["auto_fixable"]]
        self.assertFalse(auto and needle in out,
                         f"AUTO-FIX renamed the model but left a parameter the new model rejects:\n{out}")

    def test_vuln_comment_before_dropped_param(self):
        # MEDIUM: a comment line before `temperature=` hides the key, so it is not removed, yet the
        # finding is AUTO-FIX: the PR ships a call the API rejects (400).
        src = ('client.messages.create(\n    model="claude-sonnet-4-5",\n    # deterministic output\n'
               '    temperature=0,\n    max_tokens=5,\n)\n')
        findings, out = self.one("a.py", src)
        self.assert_not_left_behind(findings, out, "temperature=0")

    def test_vuln_kwargs_splat_with_temperature_is_review(self):
        src = 'params = {"temperature": 0.2}\nclient.messages.create(model="claude-sonnet-4-5", **params)\n'
        findings, out = self.one("a.py", src)
        self.assertFalse(findings[0]["auto_fixable"], "**params may carry temperature: needs a person")

    def test_vuln_js_shorthand_property_is_dropped_or_review(self):
        src = ('const temperature = 0.2;\n'
               'client.messages.create({ model: "claude-sonnet-4-5", temperature, max_tokens: 5 });\n')
        findings, out = self.one("a.js", src)
        self.assert_not_left_behind(findings, out, "temperature, max_tokens")

    def test_vuln_js_regex_literal_with_quote(self):
        # LOW: a regex literal containing a quote is read as an unterminated string, hiding the next key.
        src = ('client.messages.create({\n  model: "claude-sonnet-4-5",\n  stop: /\'/, temperature: 0.5,\n'
               '  max_tokens: 10,\n});\n')
        findings, out = self.one("a.js", src)
        self.assert_not_left_behind(findings, out, "temperature: 0.5")

    def test_safe_nested_call_kwarg_is_not_touched(self):
        src = 'outer(inner(model="claude-sonnet-4-5"), temperature=0.3)\n'
        _, out = self.one("a.py", src)
        self.assertEqual(out, 'outer(inner(model="claude-sonnet-5-5"), temperature=0.3)\n')

    def test_safe_example_inside_docstring_is_review(self):
        src = 'DOC = """client.messages.create(model="claude-sonnet-4-5", temperature=0)"""\n'
        findings, out = self.one("a.py", src)
        self.assertEqual(out, src)
        self.assertFalse(findings[0]["auto_fixable"])

    def test_safe_unbalanced_brackets_do_not_crash(self):
        src = "(" * 50000 + '{model: "claude-sonnet-4-5", temperature: 1' + ")" * 3 + "]]]}}}\n"
        t = time.time()
        with Repo({"a.js": src}) as repo:
            fix(repo)
        self.assertLess(time.time() - t, 1.0)


# ---------------------------------------------------------------------------------------------
# 4. Algorithmic complexity: a file under MAX_BYTES that makes the scan take minutes to hours


class ComplexityTest(unittest.TestCase):
    def timed_scan(self, rel, src):
        with Repo({rel: src}) as repo:
            t = time.time()
            findings = scan(repo)
            return findings, time.time() - t

    def test_vuln_many_ids_on_one_line_is_not_quadratic(self):
        # MEDIUM: per-line `taken` list + line.strip() per finding: O(n^2). 2 MB of '"gpt-5",' is ~250k ids
        # on one line: ~30 minutes per scan, and the action scans 2-3 times.
        findings, secs = self.timed_scan("a.json", '["' + '","'.join(["gpt-5"] * 6000) + '"]\n')
        self.assertEqual(len(findings), 6000)
        self.assertLess(secs, 0.4, f"{secs:.2f}s for 6000 ids")

    def test_vuln_many_codemod_calls_are_not_quadratic(self):
        # MEDIUM: call_items() scans every bracket pair of the file for every finding: O(findings * pairs).
        findings, secs = self.timed_scan("a.py", 'c.create(model="claude-sonnet-4-5", x=(1), y=[2])\n' * 3000)
        self.assertEqual(len(findings), 3000)
        self.assertLess(secs, 0.4, f"{secs:.2f}s for 3000 calls")

    def test_vuln_review_if_is_not_rerun_per_finding(self):
        # LOW: review_if.search(text) runs over the whole file for every finding.
        findings, secs = self.timed_scan("a.py", 'x = "claude-sonnet-4-5"\n' * 2500 + "temperature\n")
        self.assertEqual(len(findings), 2500)
        self.assertLess(secs, 0.4, f"{secs:.2f}s for 2500 findings")


class IsolationTest(unittest.TestCase):
    def test_safe_planted_modules_in_scanned_repo_are_not_imported(self):
        # The Action runs `python3 -I apifix.py` with the scanned repo as the working directory.
        with Repo({"json.py": "open('PWNED', 'w').write('x')\n", "re.py": "open('PWNED', 'w').write('x')\n",
                   "sitecustomize.py": "open('PWNED', 'w').write('x')\n", "a.py": 'm = "gpt-5"\n'}) as repo:
            p = subprocess.run([sys.executable, "-I", os.path.join(ROOT, "apifix.py"), "scan", "--format", "json",
                                "--", "."], cwd=repo.root, capture_output=True, text=True, timeout=20)
            self.assertEqual(p.returncode, 1, p.stderr)
            self.assertFalse(os.path.exists(repo.path("PWNED")), "a module from the scanned repo was imported")

    def test_safe_secrets_in_code_lines_are_redacted(self):
        code = 'client = OpenAI(api_key="sk-proj-abcdefghijklmnop1234"); m = "gpt-5"  # AKIAABCDEFGHIJKLMNOP\n'
        with Repo({"a.py": code}) as repo:
            f = scan(repo)[0]
            self.assertNotIn("sk-proj-abc", f["code"])
            self.assertNotIn("AKIAABCDEFGHIJKLMNOP", f["code"])
            self.assertIn("[redacted]", f["code"])


if __name__ == "__main__":
    unittest.main()
