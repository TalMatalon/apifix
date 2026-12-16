"""Run with: python3 -m unittest discover -s tests -v"""
import contextlib
import datetime as dt
import io
import json
import os
import re
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import apifix  # noqa: E402

RULES_DIR = os.path.join(ROOT, "rules")
TODAY = dt.date(2026, 11, 26)


class Repo:
    """A throwaway repo on disk: Repo({"a.py": "..."})."""

    def __init__(self, files):
        self.dir = tempfile.TemporaryDirectory()
        self.root = self.dir.name
        for rel, content in files.items():
            path = os.path.join(self.root, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8", newline="") as f:
                f.write(content)

    def read(self, rel):
        with open(os.path.join(self.root, rel), encoding="utf-8", newline="") as f:
            return f.read()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.dir.cleanup()


def scan(repo, before=None):
    _, rules = apifix.load_rules(RULES_DIR)
    return apifix.scan(repo.root, rules, before, today=TODAY)


def fix(repo, before=None):
    return apifix.apply_fixes(repo.root, scan(repo, before))


class RulesDataTest(unittest.TestCase):
    def setUp(self):
        self.files = [os.path.join(RULES_DIR, n) for n in sorted(os.listdir(RULES_DIR)) if n.endswith(".json")]

    def test_schema(self):
        for p in self.files:
            with open(p, encoding="utf-8") as f:
                data = json.load(f)
            for key in ("provider", "source", "checked", "entries"):
                self.assertIn(key, data, p)
            self.assertTrue(data["source"].startswith("https://"), p)
            dt.date.fromisoformat(data["checked"])
            for e in data["entries"]:
                dt.date.fromisoformat(e["shutdown"])
                self.assertIn(e["kind"], ("model", "endpoint"))
                self.assertIsInstance(e.get("review", False), bool)
                self.assertTrue(e["map"])
                if e.get("review_if"):
                    re.compile(e["review_if"])

    def test_no_id_listed_twice_with_different_dates(self):
        _, rules = apifix.load_rules(RULES_DIR)
        seen = {}
        for r in rules:
            if r["old"] in seen:
                self.assertEqual(seen[r["old"]], (r["shutdown"], r["new"]), r["old"])
            seen[r["old"]] = (r["shutdown"], r["new"])

    def test_every_chain_ends_on_a_model_that_is_not_retiring(self):
        _, rules = apifix.load_rules(RULES_DIR)
        retiring = {r["old"] for r in rules if r["kind"] == "model"}
        for r in rules:
            if r["kind"] != "model":
                continue
            final, walked, _ = apifix.resolve_chain(rules, r["old"])
            self.assertLess(len(walked), 10, r["old"])
            if final is not None:
                self.assertNotIn(final, retiring, f"{r['old']} -> {final} is itself retiring")

    def test_replacements_retire_later_than_what_they_replace(self):
        _, rules = apifix.load_rules(RULES_DIR)
        by_old = {r["old"]: r for r in rules if r["kind"] == "model"}
        for r in rules:
            if r["kind"] == "model" and r["new"] in by_old:
                self.assertGreater(by_old[r["new"]]["shutdown"], r["shutdown"], r["old"])

    def test_dec_11_openai_retirements_are_covered(self):
        _, rules = apifix.load_rules(RULES_DIR)
        dec11 = {r["old"]: r["new"] for r in rules if r["shutdown"] == "2026-12-11"}
        expected = {
            "gpt-5": "gpt-6.2-sol", "gpt-5-2025-08-07": "gpt-6.2-sol",
            "gpt-5-mini": "gpt-6.1-terra", "gpt-5-mini-2025-08-07": "gpt-6.1-terra",
            "gpt-5-nano": "gpt-6-luna", "gpt-5-nano-2025-08-07": "gpt-6-luna",
            "gpt-5-pro": "gpt-6.2-sol", "gpt-5-pro-2025-10-06": "gpt-6.2-sol",
            "o3": "gpt-6.2-sol", "o3-2025-04-16": "gpt-6.2-sol",
            "o3-pro": "gpt-6.2-sol", "o3-pro-2025-06-10": "gpt-6.2-sol",
        }
        self.assertEqual(dec11, expected)


class MatchingTest(unittest.TestCase):
    def found(self, code, name="app.py"):
        with Repo({name: code}) as r:
            return [f["found"] for f in scan(r)]

    def test_exact_tokens_only(self):
        self.assertEqual(self.found('m = "gpt-5"'), ["gpt-5"])
        self.assertEqual(self.found('m = "gpt-5-mini"'), ["gpt-5-mini"])
        self.assertEqual(self.found('m = "gpt-5-mini-2025-08-07"'), ["gpt-5-mini-2025-08-07"])
        self.assertEqual(self.found('requests.post(BASE + "/v1/evals")'), ["/v1/evals"])
        for safe in ('"gpt-5.2"', '"gpt-5.4-mini"', '"gpt-5-search-api"', '"gpt-6.2-sol"', '"o3-mini"',
                     '"o30"', '"pro3"', "my_gpt-5", '"claude-sonnet-4-6"', '"claude-sonnet-4-5-v2"'):
            self.assertEqual(self.found(f"m = {safe}"), [], safe)

    def test_gpt51_is_not_gpt5(self):
        self.assertEqual(self.found('m = "gpt-5.1"', ), ["gpt-5.1"])  # gpt-5.1 retires in April, not gpt-5

    def test_quote_styles_and_contexts(self):
        self.assertEqual(self.found("model: gpt-5\n", "cfg.yaml"), ["gpt-5"])
        self.assertEqual(self.found("OPENAI_MODEL=o3\n", ".env"), ["o3"])
        self.assertEqual(self.found("const m = `o3-pro`;", "a.ts"), ["o3-pro"])
        self.assertEqual(self.found('{"model": "gpt-5-nano"}', "c.json"), ["gpt-5-nano"])

    def test_provider_prefix_is_matched(self):
        self.assertEqual(self.found('completion(model="openai/gpt-5")'), ["gpt-5"])

    def test_bedrock_and_vertex_ids_are_not_matched(self):
        self.assertEqual(self.found('m = "anthropic.claude-sonnet-4-5-20250929-v1:0"'), [])
        self.assertEqual(self.found('m = "claude-sonnet-4-5@20250929"'), [])

    def test_sentence_end_dot_still_matches(self):
        self.assertEqual(self.found("We use gpt-5.\n", "README.md"), ["gpt-5"])

    def test_two_ids_on_one_line(self):
        self.assertEqual(sorted(self.found('a, b = "gpt-5", "o3"')), ["gpt-5", "o3"])

    def test_endpoint(self):
        self.assertEqual(self.found('requests.get(BASE + "/v1/prompts/p_123")'), ["/v1/prompts"])
        self.assertEqual(self.found('requests.get(BASE + "/v1/prompts-other")'), [])

    def test_skips_vendor_dirs_and_binary(self):
        with Repo({"node_modules/x/a.js": '"gpt-5"', ".git/c": '"gpt-5"', "a.png": '"gpt-5"'}) as r:
            self.assertEqual(scan(r), [])

    def test_inline_ignore(self):
        self.assertEqual(self.found('LEGACY = "gpt-5"  # apifix: ignore'), [])

    def test_ignore_file(self):
        with Repo({".apifixignore": "# old stuff\nlegacy/\n*.snap\n", "legacy/a.py": '"gpt-5"',
                   "t/x.snap": '"gpt-5"', "app.py": '"gpt-5"'}) as r:
            self.assertEqual([f["file"] for f in scan(r)], ["app.py"])

    def test_before_filter(self):
        with Repo({"a.py": 'x = "gpt-5"\ny = "gpt-4o-2024-08-06"\n'}) as r:
            self.assertEqual([f["found"] for f in scan(r, before="2026-12-11")], ["gpt-5"])
            self.assertEqual(len(scan(r)), 2)

    def test_days_left(self):
        with Repo({"a.py": 'x = "gpt-5"'}) as r:
            self.assertEqual(scan(r)[0]["days_left"], 15)


class FixTest(unittest.TestCase):
    def test_simple_swap(self):
        with Repo({"a.py": 'client.responses.create(model="gpt-5", input="hi")\n'}) as r:
            self.assertEqual(fix(r), 1)
            self.assertEqual(r.read("a.py"), 'client.responses.create(model="gpt-6.2-sol", input="hi")\n')
            self.assertEqual(scan(r), [])

    def test_chain_is_followed(self):
        # gpt-4o-mini-transcribe-2025-03-20 -> ...-2025-12-15 (retires Feb 2027) -> gpt-transcribe
        with Repo({"a.py": 'm = "gpt-4o-mini-transcribe-2025-03-20"'}) as r:
            fix(r)
            self.assertEqual(r.read("a.py"), 'm = "gpt-transcribe"')

    def test_review_items_are_not_changed(self):
        src = 'a = "o3-pro"\nb = "tts-1"\nc = "whisper-1"\nd = "/v1/prompts"\n'
        with Repo({"a.py": src}) as r:
            self.assertEqual(fix(r), 0)
            self.assertEqual(r.read("a.py"), src)
            self.assertTrue(all(not f["auto_fixable"] for f in scan(r)))

    def test_fine_tuned_models_need_review(self):
        src = 'm = "ft:gpt-4.1-mini-2025-04-14:acme::abc123"\n'
        with Repo({"a.py": src}) as r:
            f = scan(r)
            self.assertEqual([x["found"] for x in f], ["gpt-4.1-mini-2025-04-14"])
            self.assertFalse(f[0]["auto_fixable"])
            self.assertEqual(fix(r), 0)
            self.assertEqual(r.read("a.py"), src)

    def test_docs_are_reported_not_rewritten(self):
        with Repo({"README.md": "Uses gpt-5 today.\n"}) as r:
            self.assertEqual(len(scan(r)), 1)
            self.assertEqual(fix(r), 0)

    def test_claude_temperature_is_removed_from_the_call(self):
        src = 'client.messages.create(model="claude-sonnet-4-5", max_tokens=100, temperature=0.2)\n'
        with Repo({"a.py": src}) as r:
            f = scan(r)[0]
            self.assertTrue(f["auto_fixable"])
            self.assertEqual(f["changes"], ["removed temperature"])
            fix(r)
            self.assertEqual(r.read("a.py"), 'client.messages.create(model="claude-sonnet-5-5", max_tokens=100)\n')

    def test_claude_multiline_python(self):
        src = ("resp = client.messages.create(\n"
               "    model=\"claude-sonnet-4-5-20250929\",\n"
               "    temperature=0.7,\n"
               "    top_p=0.9,\n"
               "    max_tokens=1024,  # keep\n"
               "    messages=[{\"role\": \"user\", \"content\": \"temperature=1, hi\"}],\n"
               ")\n")
        want = ("resp = client.messages.create(\n"
                "    model=\"claude-sonnet-5-5\",\n"
                "    max_tokens=1024,  # keep\n"
                "    messages=[{\"role\": \"user\", \"content\": \"temperature=1, hi\"}],\n"
                ")\n")
        with Repo({"a.py": src}) as r:
            fix(r)
            self.assertEqual(r.read("a.py"), want)

    def test_claude_typescript_object(self):
        src = ("const msg = await anthropic.messages.create({\n"
               "  model: 'claude-opus-4-5',\n"
               "  max_tokens: 1024,\n"
               "  temperature: 0,\n"
               "});\n")
        want = ("const msg = await anthropic.messages.create({\n"
                "  model: 'claude-opus-5-5',\n"
                "  max_tokens: 1024,\n"
                "});\n")
        with Repo({"a.ts": src}) as r:
            fix(r)
            self.assertEqual(r.read("a.ts"), want)

    def test_claude_last_param_and_json(self):
        with Repo({"a.js": 'call({ model: "claude-sonnet-4-5", temperature: 0.5 })',
                   "cfg.json": '{"model": "claude-sonnet-4-5", "top_k": 5, "max_tokens": 10}'}) as r:
            fix(r)
            self.assertEqual(r.read("a.js"), 'call({ model: "claude-sonnet-5-5" })')
            self.assertEqual(r.read("cfg.json"), '{"model": "claude-sonnet-5-5", "max_tokens": 10}')

    def test_claude_constant_with_temperature_elsewhere_needs_review(self):
        src = 'MODEL = "claude-sonnet-4-5"\nclient.messages.create(model=MODEL, temperature=0.2)\n'
        with Repo({"a.py": src, "b.py": 'MODEL = "claude-sonnet-4-5"\n'}) as r:
            fix(r)
            self.assertEqual(r.read("a.py"), src)
            self.assertEqual(r.read("b.py"), 'MODEL = "claude-sonnet-5-5"\n')
            self.assertIn("this file sets", scan(r)[0]["review_reason"])

    def test_o3_pro_gets_reasoning_mode_in_responses_api(self):
        py = 'r = client.responses.create(model="o3-pro", input="hi")\n'
        js = ("const r = await client.responses.create({\n"
              "  model: \"o3-pro-2025-06-10\",\n"
              "  input: q,\n"
              "});\n")
        with Repo({"a.py": py, "b.js": js}) as r:
            fix(r)
            self.assertEqual(r.read("a.py"),
                             'r = client.responses.create(model="gpt-6.2-sol", reasoning={"mode": "pro"}, input="hi")\n')
            self.assertEqual(r.read("b.js"), ("const r = await client.responses.create({\n"
                                              "  model: \"gpt-6.2-sol\",\n"
                                              "  reasoning: { mode: \"pro\" },\n"
                                              "  input: q,\n"
                                              "});\n"))

    def test_o3_pro_trailing_comma(self):
        src = "client.responses.create({\n    model: 'o3-pro',\n});\n"
        with Repo({"a.ts": src}) as r:
            fix(r)
            self.assertEqual(r.read("a.ts"),
                             "client.responses.create({\n    model: 'gpt-6.2-sol',\n    reasoning: { mode: \"pro\" },\n});\n")

    def test_o3_pro_model_as_last_argument(self):
        with Repo({"a.py": 'client.responses.create(input=q, model="gpt-5-pro")'}) as r:
            fix(r)
            self.assertEqual(r.read("a.py"),
                             'client.responses.create(input=q, model="gpt-6.2-sol", reasoning={"mode": "pro"})')

    def test_o3_pro_needs_review_outside_responses_api_or_with_reasoning_set(self):
        cases = {
            "a.py": 'client.chat.completions.create(model="o3-pro", messages=m)\n',
            "b.py": 'client.responses.create(model="o3-pro", reasoning={"effort": "high"})\n',
            "c.py": 'MODEL = "o3-pro"\n',
        }
        with Repo(cases) as r:
            self.assertEqual(fix(r), 0)
            for name, src in cases.items():
                self.assertEqual(r.read(name), src)
            reasons = {f["file"]: f["review_reason"] for f in scan(r)}
            self.assertIn("responses.create", reasons["a.py"])
            self.assertIn("already set", reasons["b.py"])

    def test_crlf_and_multiple_hits_preserved(self):
        src = 'a = "gpt-5"; b = "gpt-5-mini"\r\nc = "o3"\r\n'
        with Repo({"a.py": src}) as r:
            self.assertEqual(fix(r), 3)
            self.assertEqual(r.read("a.py"), 'a = "gpt-6.2-sol"; b = "gpt-6.1-terra"\r\nc = "gpt-6.2-sol"\r\n')

    def test_fix_is_idempotent(self):
        with Repo({"a.py": 'm = "gpt-5-nano"'}) as r:
            fix(r)
            first = r.read("a.py")
            self.assertEqual(fix(r), 0)
            self.assertEqual(r.read("a.py"), first)


class CliTest(unittest.TestCase):
    def run_cli(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = apifix.main(list(args))
        return code, out.getvalue()

    def test_exit_codes(self):
        with Repo({"a.py": 'm = "gpt-5"'}) as r:
            self.assertEqual(self.run_cli("scan", r.root)[0], 1)
        with Repo({"a.py": 'm = "gpt-6.2-sol"'}) as r:
            code, out = self.run_cli("scan", r.root)
            self.assertEqual(code, 0)
            self.assertIn("No retiring", out)

    def test_json_and_github_formats(self):
        with Repo({"src/a.py": 'm = "o3"'}) as r:
            _, out = self.run_cli("scan", r.root, "--format", "json")
            doc = json.loads(out)
            self.assertEqual(doc["schema_version"], 1)
            self.assertEqual(doc["findings"][0]["replace_with"], "gpt-6.2-sol")
            self.assertEqual(doc["findings"][0]["usage"], "assignment")
            _, out = self.run_cli("scan", r.root, "--format", "github")
            self.assertTrue(out.startswith("::"))
            self.assertIn("src/a.py,line=1", out)

    def test_markdown_report_is_escaped(self):
        with Repo({"a.py": 'm = "gpt-5"  # @octocat | <img src=x> [link](http://e) `x`'}) as r:
            _, out = self.run_cli("scan", r.root, "--format", "markdown")
            row = [ln for ln in out.splitlines() if "gpt-5" in ln and ln.startswith("|")][0]
            self.assertEqual(row.count("|"), 7)
            for bad in ("@octocat", "<img", "[link]"):
                self.assertNotIn(bad, out)

    def test_bad_date_rejected(self):
        with Repo({}) as r, contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(self.run_cli("scan", r.root, "--before", "11-12-2026")[0], 2)




class HoldoutRegressionTest(unittest.TestCase):
    """Bugs the independent holdout set found (cycle 2). Each one changed code wrongly before the fix."""

    def fixed(self, rel, src):
        with Repo({rel: src}) as r:
            findings = scan(r)
            apifix.apply_fixes(r.root, findings)
            return findings, r.read(rel)

    def test_camelcase_topp_left_in_call_is_review(self):
        f, out = self.fixed("a.ts", 'await c.messages.create({ model: "claude-opus-4-5", topP: 0.9, max_tokens: 5 });\n')
        self.assertFalse(f[0]["auto_fixable"])
        self.assertIn("claude-opus-4-5", out)

    def test_no_python_syntax_added_to_kotlin(self):
        f, out = self.fixed("A.kt", 'val r = client.responses().create(model = "o3-pro", input = q)\n')
        self.assertFalse(f[0]["auto_fixable"])
        self.assertNotIn("reasoning", out)

    def test_id_glued_to_placeholder_is_review(self):
        f, out = self.fixed("a.py", 'model = f"gpt-5{suffix}"\n')
        self.assertFalse(f[0]["auto_fixable"])

    def test_id_in_regex_or_prefix_check_is_review(self):
        for src in ('IS = re.compile(r"^gpt-5(-mini)?$")\n', 'if m.startswith("gpt-5"):\n    pass\n'):
            f, out = self.fixed("a.py", src)
            self.assertFalse(f[0]["auto_fixable"], src)
            self.assertEqual(out, src)

    def test_ts_generic_and_optional_chaining_callee(self):
        _, out = self.fixed("a.ts", 'const r = await client?.responses.parse<Answer>({ model: "o3-pro", input: q });\n')
        self.assertIn('model: "gpt-6.2-sol", reasoning: { mode: "pro" }, input: q', out)

    def test_trailing_comment_on_last_model_argument_stays_on_its_line(self):
        _, out = self.fixed("a.py", 'r = client.responses.create(\n    input=q,\n    model="o3-pro"  # last\n)\n')
        self.assertEqual(out, 'r = client.responses.create(\n    input=q,\n    model="gpt-6.2-sol",  # last\n'
                              '    reasoning={"mode": "pro"}\n)\n')

    def test_first_argument_on_open_paren_line_keeps_line_break(self):
        _, out = self.fixed("a.py", 'r = c.messages.create(temperature=0,\n    model="claude-sonnet-4-5",\n    max_tokens=10)\n')
        self.assertEqual(out, 'r = c.messages.create(\n    model="claude-sonnet-5-5",\n    max_tokens=10)\n')


class Holdout3RegressionTest(unittest.TestCase):
    """Bugs the cycle-3 blind set found. Each test fails on the code before the cycle-3 fixes."""

    fixed = HoldoutRegressionTest.fixed

    def unchanged_review(self, rel, src, n=None):
        f, out = self.fixed(rel, src)
        self.assertTrue(f, src)
        for x in f[:n]:
            self.assertFalse(x["auto_fixable"], (src, x["found"]))
        self.assertEqual(out, src)
        return f

    def test_js_regex_literal_is_review(self):
        self.unchanged_review("a.js", 'if (/^gpt-5-mini/.test(m)) {}\n')

    def test_whole_literal_passed_to_pattern_call_is_review(self):
        self.unchanged_review("a.py", 'LEGACY = re.compile(r"^(gpt-5|o3)(-\\d{4})?$")\n')
        self.unchanged_review("a.go", 'var re = regexp.MustCompile(`^(gpt-5|o3)$`)\n')

    def test_placeholder_before_id_is_review_but_provider_prefix_renames(self):
        self.unchanged_review("a.py", 'b = f"{prefix}gpt-5"\n')
        _, out = self.fixed("a.ts", "const id = `${provider}/gpt-5`;\n")
        self.assertEqual(out, "const id = `${provider}/gpt-6.2-sol`;\n")

    def test_id_followed_by_dash_placeholder_is_reported_as_review(self):
        f = self.unchanged_review("a.ts", "const a = `gpt-5-${tier}`;\n")
        self.assertEqual(f[0]["found"], "gpt-5")
        self.unchanged_review("a.py", 'a = f"gpt-5-{tier}"\n')

    def test_concatenated_string_is_review(self):
        self.unchanged_review("a.py", 'a = "gpt-5" + "-mini"\n')
        self.unchanged_review("a.js", 'const a = "my-" + "gpt-5";\n')
        _, out = self.fixed("a.py", 'a = "gpt-5" + "\\n"\n')
        self.assertIn("gpt-6.2-sol", out)

    def test_rename_onto_existing_key_is_review(self):
        self.unchanged_review("a.py", 'PRICES = {"gpt-5": 1.25, "gpt-6.2-sol": 1.5}\n')

    def test_spread_in_call_renames_with_a_warning_unless_the_file_sets_sampling_params(self):
        # Policy (Tal): a spread with no temperature/top_p/top_k anywhere in the file is an automatic rename.
        f, out = self.fixed("a.py", 'r = client.messages.create(model="claude-sonnet-4-5", max_tokens=1, **opts)\n')
        self.assertTrue(f[0]["auto_fixable"])
        self.assertIn("claude-sonnet-5-5", out)
        self.assertTrue(any("**" in c for c in f[0]["changes"]), f[0]["changes"])
        self.unchanged_review("a.py", 'opts = {"temperature": 0.2}\n'
                              'r = client.messages.create(model="claude-sonnet-4-5", max_tokens=1, **opts)\n')

    def test_sampling_property_read_elsewhere_is_review(self):
        self.unchanged_review("a.ts", 'const cfg = { model: "claude-opus-4-5", temperature: 0.3 };\ncall(cfg.temperature);\n')
        # ...but reading it inside the removed argument itself is fine
        _, out = self.fixed("a.ts", 'await c.messages.create({\n  model: "claude-opus-4-5",\n  temperature: body.temperature,\n  max_tokens: 9,\n});\n')
        self.assertNotIn("temperature", out)

    def test_sql_comparison_in_code_string_is_review(self):
        self.unchanged_review("a.py", 'q = "SELECT count(*) FROM runs WHERE model = \'gpt-5-mini\'"\n')

    def test_terraform_azure_deployment_is_review(self):
        self.unchanged_review("main.tf", 'resource "azurerm_cognitive_deployment" "x" {\n  model {\n    name = "gpt-5"\n  }\n}\n')

    def test_langchain_model_name_kwarg_renames_but_config_key_does_not(self):
        _, out = self.fixed("a.py", 'llm = ChatOpenAI(model_name="gpt-5-mini")\n')
        self.assertIn("gpt-6.1-terra", out)
        self.unchanged_review("a.py", 'ROUTES = [{"model_name": "gpt-5", "litellm_params": {}}]\n')

    def test_jsx_closing_tag_is_not_a_regex(self):
        _, out = self.fixed("a.tsx", 'const x = <select><option value="o3-pro">P</option><option value="o3">S</option></select>;\n')
        self.assertIn('value="gpt-6.2-sol">S', out)


class CatalogTest(unittest.TestCase):
    """1.0.1: found by scanning 14 large open-source AI repos. Libraries list every model they support;
    renaming one entry of such a list drops support for the old name. Each test fails on 1.0.0."""

    fixed = HoldoutRegressionTest.fixed
    unchanged_review = Holdout3RegressionTest.unchanged_review

    MANY = ["gpt-5.2", "gpt-5.1", "gpt-4.1", "gpt-4o", "gpt-4o-mini", "o4-mini", "gpt-5", "gpt-5-mini", "o3"]

    def test_long_literal_list_is_review(self):
        body = ",\n".join(f'    "{m}"' for m in self.MANY)
        self.unchanged_review("models.py", f"ChatModel = Literal[\n{body}\n]\n")

    def test_long_type_union_is_review(self):
        self.unchanged_review("models.ts", "type ChatModel = " + " | ".join(f"'{m}'" for m in self.MANY) + ";\n")

    def test_short_fallback_list_still_renames(self):
        _, out = self.fixed("a.py", 'FALLBACK = ["gpt-5", "gpt-4.1-nano", "o4-mini"]\n')
        self.assertEqual(out, 'FALLBACK = ["gpt-6.2-sol", "gpt-4.1-nano", "o4-mini"]\n')

    def test_table_keyed_by_model_is_review(self):
        self.unchanged_review("prices.py", 'PRICE = {"gpt-5": 1.25, "o3": 2.0, "gpt-4.1": 2.0, "gpt-4o": 2.5}\n')

    def test_docstring_listing_models_is_review(self):
        src = 'def f():\n    """Supported by `gpt-5`, `gpt-5-mini`,\n    `o3`, `gpt-4.1` and `gpt-4o`."""\n'
        self.unchanged_review("a.py", src)

    def test_recorded_response_is_review(self):
        src = '{"id": "msg_01", "model": "claude-sonnet-4-5", "stop_reason": "end_turn", "usage": {"input_tokens": 1}}\n'
        self.unchanged_review("tests/data/resp.json", src)

    def test_request_fixture_still_renames(self):
        _, out = self.fixed("tests/fixtures/req.json", '{"model": "gpt-5-mini", "input": "hi"}\n')
        self.assertEqual(out, '{"model": "gpt-6.1-terra", "input": "hi"}\n')

    def test_cassette_is_review(self):
        self.unchanged_review("tests/cassettes/test_chat.yaml", "body: '{\"model\": \"gpt-5\"}'\n")

    def test_model_registry_config_is_review(self):
        names = [f"gpt-4.{i}" for i in range(10)] + [f"claude-x-{i}" for i in range(10)] + ["gpt-5"]
        src = "".join(f"- name: {n}\n  edit_format: diff\n" for n in names)
        self.unchanged_review("model-settings.yml", src, n=None)


class EmbeddedCodemodTest(unittest.TestCase):
    """Codemods inside a string: a notebook cell line, a curl JSON body. Exact or REVIEW, never a guess."""

    fixed = HoldoutRegressionTest.fixed

    def nb(self, line):
        return json.dumps({"cells": [{"cell_type": "code", "source": [line], "outputs": []}]}, indent=1) + "\n"

    def test_notebook_cell_line_drops_temperature(self):
        src = self.nb('msg = client.messages.create(model="claude-sonnet-4-5", max_tokens=5, temperature=0.2)')
        f, out = self.fixed("n.ipynb", src)
        self.assertTrue(f[0]["auto_fixable"])
        self.assertEqual(out, self.nb('msg = client.messages.create(model="claude-sonnet-5-5", max_tokens=5)'))

    def test_notebook_call_split_over_cell_lines_is_review(self):
        src = json.dumps({"cells": [{"cell_type": "code", "source": [
            'msg = client.messages.create(model="claude-sonnet-4-5",\n', '    temperature=0.2)']}]}) + "\n"
        f, out = self.fixed("n.ipynb", src)
        self.assertFalse(f[0]["auto_fixable"])
        self.assertEqual(out, src)

    def test_curl_json_body_drops_temperature(self):
        src = "curl -d '{\"model\": \"claude-sonnet-4-5\", \"temperature\": 0.5, \"max_tokens\": 9}' $URL\n"
        _, out = self.fixed("a.sh", src)
        self.assertEqual(out, "curl -d '{\"model\": \"claude-sonnet-5-5\", \"max_tokens\": 9}' $URL\n")

    def test_curl_body_that_is_not_json_object_is_review(self):
        src = "curl -d 'model=claude-sonnet-4-5&temperature=0.5' $URL\n"
        f, out = self.fixed("a.sh", src)
        self.assertFalse(f[0]["auto_fixable"])
        self.assertEqual(out, src)


class Rules20261216Test(unittest.TestCase):
    """OpenAI deprecations page re-checked 2026-12-16: GPT-5 / o3 -> gpt-6.2-sol, new gpt-realtime-2 and
    gpt-live-1 shutdowns, and GPT-6.3 Astra named as the stronger (pricier) option in the note."""

    def fixed(self, rel, src):
        with Repo({rel: src}) as r:
            f = scan(r)
            apifix.apply_fixes(r.root, f)
            return f, r.read(rel)

    def test_gpt5_and_o3_go_to_listed_replacement_and_mention_astra(self):
        f, out = self.fixed("a.py", 'A = "gpt-5"\nB = "o3-2025-04-16"\n')
        self.assertEqual(out, 'A = "gpt-6.2-sol"\nB = "gpt-6.2-sol"\n')
        self.assertTrue(all("gpt-6.3-astra" in x["note"] for x in f))

    def test_current_models_are_not_findings(self):
        src = 'M = ["gpt-6.3-astra", "gpt-6.2-sol", "gpt-6.1-sol", "gpt-6-sol", "gpt-realtime-2.1", "gpt-live-1.1"]\n'
        f, out = self.fixed("a.py", src)
        self.assertEqual(f, [])
        self.assertEqual(out, src)

    def test_realtime_2_and_live_1_rename_without_touching_their_successors(self):
        src = 'R = "gpt-realtime-2"\nL = "gpt-live-1"\nR2 = "gpt-realtime-2.1"\nL2 = "gpt-live-1.1"\n'
        f, out = self.fixed("a.py", src)
        self.assertEqual(sorted(x["found"] for x in f), ["gpt-live-1", "gpt-realtime-2"])
        self.assertEqual(out, 'R = "gpt-realtime-2.1"\nL = "gpt-live-1.1"\nR2 = "gpt-realtime-2.1"\nL2 = "gpt-live-1.1"\n')

    def test_undated_gpt4o_and_gpt41_now_retire_but_nano_does_not(self):
        f, out = self.fixed("a.py", 'M = ["gpt-4o", "gpt-4o-mini", "gpt-4.1", "gpt-4.1-mini", "gpt-4.1-nano"]\n')
        self.assertEqual(out, 'M = ["gpt-6-luna", "gpt-6-luna", "gpt-6-luna", "gpt-6-luna", "gpt-4.1-nano"]\n')

    def test_fix_is_idempotent(self):
        with Repo({"a.py": 'A = "gpt-5"\nR = "gpt-realtime-2"\n'}) as r:
            fix(r)
            self.assertEqual(scan(r), [])


if __name__ == "__main__":
    unittest.main()
