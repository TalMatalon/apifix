# apifix security review (red team, 2026-11-26)

Threat model: the attacker controls the content of the repository being scanned (a malicious
contributor, a fork PR in `mode: check`, or a merged change that a later scheduled `mode: pr` / `mode: issue`
run picks up). They do NOT control `rules/`, `action.yml` or the workflow inputs (those come from the
workflow author, who is trusted, but the inputs are still checked below).

Reproductions are in `tests/test_security.py`. **Status 2026-11-26 (v0.3.0): all 18 fixed; every `test_vuln_*` now passes.** #16 is fixed except SHA pinning (see SECURITY.md); #17 is documented; #18 is mitigated by redacting common secret formats.

`test_vuln_*` were written to fail on v0.2.0. `test_safe_*` passed already.
Run with `python3 -m unittest tests.test_security -v`.

Note for integration: `.github/workflows/test.yml` runs `unittest discover -s tests`, so CI goes red until
these are fixed. Land the fixes together with the file, or mark the tests you defer with
`@unittest.expectedFailure`.

Summary

| # | Severity | Issue | Test |
|---|---|---|---|
| 1 | high | `fix` writes through file symlinks to files outside the repo; `scan` reads and echoes them | `test_vuln_symlinked_file_outside_repo_is_not_read_or_rewritten` |
| 2 | high | A symlink to `/dev/zero` (also as `.apifixignore`) leads to an unbounded read: OOM or hang | `test_vuln_symlink_to_dev_zero_does_not_hang`, `test_vuln_apifixignore_symlink_to_dev_zero_does_not_hang` |
| 3 | high | Workflow-command injection through file names (`\n`, `\r`) in `--format github` output | `test_vuln_newline_in_file_name_cannot_inject_workflow_command` |
| 4 | high | Workflow-command injection through scanned code lines (`\r`, lines starting with `::`) | `test_vuln_code_line_cannot_inject_workflow_command` |
| 5 | high | Codemod deletes `temperature` from a function *definition* (Python def, TS signature, JS destructuring default), which breaks the code | `test_vuln_python_def_parameter_is_not_deleted`, `..._typescript_signature_...`, `..._js_destructuring_default_...` |
| 6 | medium | `file=` property not escaped: `,` and `:` in a file name spoof line, col and title | `test_vuln_annotation_file_property_is_escaped` |
| 7 | medium | Markdown breakout from the ``` fence in the step summary and the PR body | `test_vuln_report_cannot_break_out_of_code_fence` |
| 8 | medium | A dangling symlink with a scanned extension crashes the whole scan | `test_vuln_dangling_symlink_does_not_crash_scan` |
| 9 | medium | A non-UTF-8 file name crashes the text, github and markdown reports (`UnicodeEncodeError`) | `test_vuln_report_survives_non_utf8_file_name` |
| 10 | medium | AUTO-FIX leaves a rejected `temperature` in place: a comment line before it, `**params`, or a JS shorthand property | `test_vuln_comment_before_dropped_param`, `test_vuln_kwargs_splat_with_temperature_is_review`, `test_vuln_js_shorthand_property_is_dropped_or_review` |
| 11 | medium | `KEY_RE` takes the positional string `"model: ..."` as a `model` key and deletes an unrelated kwarg | `test_vuln_string_positional_argument_is_not_a_model_key` |
| 12 | medium | Quadratic scan: many ids on one line, or many codemod calls in one file. A 2 MB file costs minutes to about 30 min per scan | `test_vuln_many_ids_on_one_line_is_not_quadratic`, `test_vuln_many_codemod_calls_are_not_quadratic` |
| 13 | low | `review_if.search(text)` runs over the whole file once per finding (quadratic) | `test_vuln_review_if_is_not_rerun_per_finding` |
| 14 | low | A regex literal that contains a quote hides the next key from the codemod | `test_vuln_js_regex_literal_with_quote` |
| 15 | low | Deep directory tree: `RecursionError` on Python 3.10/3.11 (`os.walk` is recursive there; ubuntu-22.04's python3 is 3.10) | `test_vuln_deep_directory_tree_does_not_crash` (fails only on Python < 3.12) |
| 16 | low | Action hardening: no `--` before the path, actions not pinned, no guard against `pull_request_target`, `issue` mode ignores `before` | (action.yml, no unit test) |
| 17 | low / policy | A repo-controlled `.apifixignore` (`*`) or `apifix: ignore` silences `mode: check` on a fork PR | (by design, document it) |
| 18 | low | Code lines (up to 160 chars) are echoed into logs, the step summary and the PR body, secrets included | (no test) |

---

## 1. Symlinked files are followed: read and written outside the repo (high)

**Repro.** `ln -s /some/outside/secret.py repo/link.py`. The outside file contains `model = "gpt-5"`. Run
`apifix fix repo`, and the outside file is rewritten. `scan` also prints the outside line, so
`API_KEY="sk-..."` ends up in the log, the step summary and the PR body.
`os.walk` does not descend into directory symlinks, but file symlinks show up in `filenames` and
`open()` follows them.

**Impact.** Git stores symlinks, so any contributor can add one. On a runner, a link such as
`x.py -> ../../../_actions/<owner>/apifix/main/apifix.py` or `x.json -> $RUNNER_TEMP/...` makes `fix`
modify files outside `$GITHUB_WORKSPACE`: the action's own code and rules, other checkouts, or the
runner's home directory. Scan output can also leak any readable file outside the repo that contains a
model id.

**Fix (apifix.py, `iter_files` and `apply_fixes`).**
```python
root_real = os.path.realpath(root)
...
path = os.path.join(dirpath, name)
try:
    st = os.lstat(path)
except OSError:
    continue
if not stat.S_ISREG(st.st_mode):      # skips symlinks, FIFOs, devices, sockets
    continue
```
Option: follow a symlink only when `os.path.realpath(path)` lies under `root_real` and is a regular
file, and report it under its link name. In `apply_fixes`, re-check `os.path.islink(path)` and
`realpath` before writing, and write with `os.open(path, os.O_WRONLY | os.O_TRUNC | os.O_NOFOLLOW)`.
A temp file plus `os.replace` in the same directory is better still, because a crash then cannot leave a
truncated file.

## 2. Unbounded read through `/dev/zero`, FIFOs and similar (high, availability)

**Repro.** `ln -s /dev/zero repo/zero.txt` (or `repo/.apifixignore -> /dev/zero`), then run
`apifix scan repo`. `os.path.getsize` returns 0, which passes `MAX_BYTES`, and `f.read()` then never ends.
With a 1 GiB memory cap the test ends in a `MemoryError`. Without a cap the runner swaps until the job
times out (6 h of runner minutes, on every fork PR in `mode: check`).

**Fix.** The `S_ISREG` check from issue 1 also covers this. In addition, bound every read:
`data = f.read(MAX_BYTES + 1); if len(data) > MAX_BYTES: return None`, and do the same in `load_ignore`.
Open `.apifixignore` only when `os.lstat` shows a regular file, and cap it at, for example, 64 KB.

## 3. Workflow-command injection through file names (high)

**Repro.** Create a file named `a\n::add-mask::injected.py` (or `b\r::error file=x::spoofed.py`) that
contains `gpt-5`, then run `apifix scan repo --format github`. Both the `::error file=...` line and the
text report (`f['file']`) print the raw name, so the runner sees a new line that starts with `::`.

**Impact.** The attacker can emit any workflow command in the Scan step: `::add-mask::`,
`::stop-commands::` (which silences apifix's own annotations), fake `::error`/`::warning` annotations on
any file and line, `::group::`, and deprecated commands that may still be enabled. `set-env` and
`add-path` are disabled by GitHub. The same names also corrupt `$GITHUB_STEP_SUMMARY` and the PR body.

**Fix.** Add one helper for every place that shows a path or a code line:
```python
def display(s):
    s = os.fsencode(s).decode("utf-8", "backslashreplace")          # also fixes issue 9
    return "".join(c if c.isprintable() else f"\\x{ord(c):02x}" for c in s)
```
Use `display(f["file"])` in `report()`, `github_annotations()` and `markdown_report()`. For the
annotation properties, use GitHub's property escaping (issue 6).

## 4. Workflow-command injection through scanned code (high)

**Repro.** A scanned file, for example `notes.txt` or `README.md` (docs are scanned), contains:
```
m = "gpt-5"  \r::stop-commands::pwned
::warning file=README.md,line=1::fake finding  gpt-5
```
`report()` prints `"    " + line.strip()`. The runner trims leading whitespace before it looks for
`::`, and it ends lines on `\r` as well as `\n`. Both lines therefore become commands.

**Fix (defence in depth, do both).**
1. Sanitize `code` with `display()` from issue 3: no `\r`, `\x1b` or other control characters.
2. In `main()` for `--format github`, wrap the human report in a random stop token after the
   annotations:
   ```python
   token = secrets.token_hex(16)
   print(f"::stop-commands::{token}")
   report(findings, meta)
   print(f"::{token}::")
   ```
   The test's runner simulation accepts exactly this pattern.

## 5. Codemod deletes parameters from function definitions (high, correctness)

**Repro.**
```python
def ask(prompt, model="claude-sonnet-4-5", temperature=0.2):
    return client.messages.create(model=model, temperature=temperature)
```
`fix` produces `def ask(prompt, model="claude-sonnet-5-5"):`, and the body then raises `NameError`.
Every caller that passes `temperature=` gets a `TypeError`. The finding is reported as AUTO-FIX, so this
lands in the PR as a "safe fix". The same happens with a TS signature
`function ask(model: string = "...", temperature: number = 0.2)` and with a JS destructuring default
`function ask({ model = "...", temperature = 0.2 } = {})`.

**Fix.** In `plan_codemod`, refuse when the list is a parameter list rather than a call:
- `(`: look at the text before the callee (`callee_before` already finds the identifier). If the token
  before the name is `def`, `function`, `fn`, `func`, or the `)` is followed by `:` (Python), `=>` or `{`
  after optional `: Type` (JS/TS), return `None, "this is a function definition"`.
- `{`: if the enclosing `(` belongs to a function definition (same test), or the `}` is followed by
  `= {}`/`=` inside a parameter list, refuse.
- Reject items whose key separator is `=` inside `{` (`{ model = ... }` is only valid as a
  destructuring pattern).
With `required` false, the existing `review_if` branch then turns it into REVIEW.

## 6. `file=` property is not escaped (medium)

**Repro.** A file named `a,line=999,title=x.py` produces
`::error file=a,line=999,title=x.py,line=1,...`. The runner takes the first `line=999`, so the annotation
moves to an attacker-chosen line with an attacker-chosen title.

**Fix.**
```python
def esc_prop(s):
    return (s.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
             .replace(":", "%3A").replace(",", "%2C"))
print(f"::{level} file={esc_prop(path)},line=...,title=apifix::{esc(msg)}")
```

## 7. Markdown breakout in the step summary and the PR body (medium)

**Repro.** A code line or a file name containing ```` ``` ````, for example
``m = "gpt-5"  # ``` `` followed by a line `![x](https://attacker.example/p.png) @everyone Fixes #1`.
`action.yml` puts the text report inside a ```` ``` ```` fence. The backticks close the fence, and
everything after it renders as live markdown: images (a tracking pixel fetched through camo), links,
@mentions (notifications sent from the bot's PR) and closing keywords (`Fixes #1` in a PR body closes
issue 1 when the PR is merged).

**Fix.** Build the PR body and the step summary from `--format markdown` (`md_cell` already escapes HTML,
`|`, `@`, backticks and brackets; see the safe test). Also run `display()` over the text report and
replace "`" in `code`. If the fence stays, choose a fence longer than any backtick run in the content,
or use `<pre>` with `html.escape`. Also escape `#` in `md_cell` (`&#35;`) so file names such as
`fixes #1.py` cannot create issue cross-references.

## 8. A dangling symlink crashes the scan (medium, availability)

**Repro.** `ln -s /nonexistent repo/x.py`, then `apifix scan repo` raises `FileNotFoundError` from
`os.path.getsize`, which sits outside the `try` in `read_lines`. In the action, the JSON scan writes
nothing, the inline Python fails on `json.load`, and the step fails in every mode. Any contributor
can break the check or the scheduled PR job this way. It also happens by accident in real repos.

**Fix.** Move `getsize` into the `try` (catch `OSError`), or use the `lstat`/`S_ISREG` filter from issue 1.

## 9. A non-UTF-8 file name crashes the reports (medium, availability)

**Repro.** A file named `b"\xff.py"` that contains `gpt-5`. `os.walk` returns `'\udcff.py'`, and
printing it to a strict UTF-8 stdout (`LANG=C.UTF-8` on runners) raises `UnicodeEncodeError` in `report`,
`github_annotations` and `markdown_report`. In `mode: pr`, `fix` crashes after writing the files, so the
Fix step fails and no PR is opened. In `mode: check`, the annotations are cut short.

**Fix.** Use `display()` from issue 3 (`os.fsencode(s).decode("utf-8", "backslashreplace")`) for every
printed path. Also write JSON with `ensure_ascii=True` (the current default, which is safe).

## 10. AUTO-FIX leaves a parameter the new model rejects (medium, correctness)

The rename is applied and the finding is reported as safe, but `temperature` is still sent, so the call
fails with a 400 error after merge. Cases:
- a comment line before the item (`# deterministic\n temperature=0`): `KEY_RE` does not match at `#`;
- `client.messages.create(model="claude-sonnet-4-5", **params)` where `params` contains temperature;
- JS shorthand `{ model: "...", temperature }`.

**Fix.**
- In `item_key`, skip leading comments before matching (strip `#...\n`, `//...\n` and `/*...*/` from
  the start of the span).
- If any item of the list is a splat (`**x` or `...x`) or a bare identifier that matches a drop name
  (`temperature` with no `:`/`=`), return `None, "parameters may be passed indirectly"` (then REVIEW
  through `review_if`). Shorthand can also simply be dropped, since it is the property itself.
- Simplest safety net: after planning, if `review_if` still matches the text of the call
  (`text[open_pos:close_pos]`) once the planned edits are applied, refuse.

## 11. A positional string is taken for a `model` key (medium, correctness)

**Repro.** `metrics.record("model: claude-sonnet-4-5", temperature=0.7)` becomes
`metrics.record("model: claude-sonnet-5-5")`: the kwarg of an unrelated function is deleted.
`KEY_RE` has independent optional quotes, `["']?ident["']?`, so `"model` followed by `:` matches.

**Fix.**
```python
KEY_RE = re.compile(r"""\s*(?:\*\*)?(?:"([A-Za-z_]\w*)"|'([A-Za-z_]\w*)'|([A-Za-z_]\w*))\s*(=(?!=)|:)""")
# key = m.group(1) or m.group(2) or m.group(3); sep = m.group(4)
```

## 12. Quadratic scan time (medium, availability)

**Repro.**
- One line with N ids (`["gpt-5","gpt-5",...]`): `taken` is a list checked linearly for every match,
  and `line.strip()[:160]` copies the whole line for every finding. 6,000 ids take about 1 s. 2 MB
  (about 250k ids) takes about 30 min per scan, and the action scans 2 or 3 times.
- N codemod calls in one file: `call_items` walks every bracket pair for every finding
  (O(findings x pairs)). 2 MB means minutes.

**Fix.**
- Compute `code = line.strip()[:160]` once per line. Replace `taken` with a sorted list plus `bisect`,
  or with a per-position "claimed up to" array, since matches arrive in order within one rule.
- In `structure()`, also record a parent map, or for each position the innermost open bracket. Then
  `call_items` becomes a binary search: keep the sorted list of `(open, close)` and walk an interval
  stack, or precompute `enclosing[pos]` lazily with bisect over the opens.
- Optional: cap the findings per file (for example 1,000) and report "N more" instead.

## 13. `review_if` is re-run per finding (low)

`w["review_if"].search(text)` scans the whole file for every finding (2,500 findings take about 1 s).
**Fix:** cache the result per (file, rule) in `cache`, e.g.
`cache.setdefault(("rif", id(w)), bool(w["review_if"].search(text)))`.

## 14. A regex literal hides a key from the codemod (low)

`stop: /'/, temperature: 0.5` puts `structure()` inside an unterminated string up to the end of the line,
so `temperature` is not dropped and the finding is AUTO-FIX (a 400 after merge). **Fix:** in JS/TS files,
treat `/` after `(`, `,`, `=`, `:`, `[`, `!`, `&`, `|`, `?`, `{`, `}`, `;` or the start of a line as the
start of a regex literal and skip to the closing unescaped `/` (outside `[...]`). The safety net from
issue 10 also catches it.

## 15. Deep directory trees (low)

`os.walk` is recursive on Python 3.10/3.11. 1,100 nested directories (legal in git; the path stays
under PATH_MAX) raise `RecursionError`, so the scan crashes. The action uses the runner's `python3`,
which is 3.10 on ubuntu-22.04. **Fix:** walk iteratively with an explicit stack of `os.scandir` calls, or
set a depth cap (for example 64) and skip deeper trees with a warning.

## 16. Action hardening (low)

- **Argument injection through `path`:** `python3 "$APIFIX" scan "$SCAN_PATH"` treats a path such as
  `-h` or `--rules=/x` as an option. The input is set by the workflow author, so the risk is low. Use
  `scan -- "$SCAN_PATH"` (argparse supports `--`; see `test_safe_path_starting_with_dash_after_double_dash`).
- **`before` regex vs. real date:** `2026-13-45` passes the bash regex. Python's `fromisoformat` then
  raises, `|| true` hides the error, `json.load` of an empty file fails, and the step fails with a
  confusing message. Validate with
  `python3 -c 'import datetime,sys; datetime.date.fromisoformat(sys.argv[1])' "$BEFORE"`.
- **Pin third-party actions:** `peter-evans/create-pull-request@v7` runs with a `contents: write` token.
  Pin it to a full commit SHA. The examples use `TalMatalon/apifix@main`; publish tags and recommend
  pinning by SHA.
- **`pull_request_target` guard:** in `mode: pr`/`issue` with a write token, a checkout of the PR head
  would make the action push fork content into a base-repo branch, or edit issues. Add a first step:
  `if: github.event_name == 'pull_request_target' && inputs.mode != 'check' && inputs.mode != 'report'`
  that runs `exit 1` with an `::error::`, and document "never use pull_request_target".
- **Fail closed when the scan crashes:** if the JSON scan fails, `steps.scan.outputs.auto_fixable` is
  empty, and `!= '0'` is true, so Fix and PR still run. Run the JSON scan without `|| true` (exit code 1
  only means "findings"): check for exit code > 1, or have the inline Python print `findings=0` only on
  valid JSON and `exit 1` otherwise.
- **`issue` mode ignores `before`:** the markdown scan is run without `--before`, so the issue body and
  `N` can disagree. If `N` is 0 while the full list is not empty, the issue is closed while items remain.
  Pass `"${ARGS[@]}"` there too.

## 17. Repo-controlled ignore lists (low / policy)

A fork PR can add `.apifixignore` with `*` (or `apifix: ignore` comments), and `mode: check` then passes.
This is by design for maintainers, but it means `mode: check` is not a security control against hostile
PRs. Options: an input `ignore-file: false`, or reading `.apifixignore` from the base ref
(`git show origin/$GITHUB_BASE_REF:.apifixignore`) in PR events. At minimum, document it.

## 18. Secrets echoed in reports (low)

`code` (up to 160 chars of the matching line) goes to the log, the step summary and the PR body. A
one-line config such as `{"api_key":"sk-...","model":"gpt-5"}`, or a `.env*` file (which is scanned),
leaks the key into a PR body that can outlive a history rewrite. **Fix:** redact obvious secrets in
`code` (`sk-[A-Za-z0-9_-]{8,}`, `AKIA[0-9A-Z]{16}`, `ghp_...`, `xox[bp]-...`, and the value of any
`*_KEY`/`*_TOKEN`/`*SECRET*`/`password` assignment), or show only a window of about 40 chars around the id.

---

## Checked and found safe

- **Directory symlinks and symlink loops:** `os.walk` does not follow them (`test_safe_directory_symlinks_and_loops_are_not_followed`).
- **Path traversal through file names:** names cannot contain `/`, `relpath` keeps everything under the
  root, and `apply_fixes` joins `root` with the scan's own relpath.
- **A malicious `rules/` dir in the scanned repo:** ignored. Rules always come from `HERE/rules`
  (`test_safe_repo_rules_dir_is_not_used`). A hostile `--rules` file (ReDoS through `review_if`) would
  have to come from the workflow author.
- **Huge files:** anything over 2 MB is skipped without being read (`test_safe_huge_file_is_skipped_quickly`).
  The cap fails only for size-0 special files (issue 2).
- **Binary, invalid UTF-8 and UTF-16 files:** skipped and never rewritten
  (`test_safe_binary_utf16_and_invalid_utf8_are_not_rewritten`). UTF-16 files are not scanned at all,
  which means missed findings rather than a security problem.
- **UTF-8 BOM and CRLF:** preserved byte for byte (`test_safe_utf8_bom_is_preserved`, plus the existing tests).
- **Pathological brackets** (50k unclosed `(`, stray closers): linear, no crash
  (`test_safe_unbalanced_brackets_do_not_crash`).
- **ReDoS in our regexes:** `LEFT`/`RIGHT` are fixed-width lookarounds. `KEY_RE` is anchored by `match`
  and has no nested quantifiers. `callee_before` runs on at most 200 chars. `fnmatch` patterns from
  `.apifixignore` compile to backtracking-safe regexes on Python 3.9+. No catastrophic case found.
- **Nested calls and examples inside strings:** the codemod edits only the innermost list that contains
  `model`, and docstring examples become REVIEW (`test_safe_nested_call_kwarg_is_not_touched`,
  `test_safe_example_inside_docstring_is_review`).
- **`$GITHUB_OUTPUT`:** only two integers computed by our inline Python are written. No repo data, no
  multi-line values, no delimiter injection.
- **Shell injection through inputs:** `mode`, `before`, `path` and `issue-title` reach `run:` scripts only
  through `env:`, never interpolated with `${{ }}` inside the script. `mode` is checked against an
  allow-list. `TITLE` reaches `gh --jq` through `env.TITLE`, not through string building.
- **`--format markdown`** (issue mode): `md_cell` escapes HTML, `|`, `@`, backticks and brackets
  (`test_safe_markdown_report_escapes_html_mentions_and_tables`). It does not handle surrogates (issue 9)
  or `#` (issue 7).
- **JSON output:** produced by `json.dump`, one valid document even with quotes and newlines in the data
  (`test_safe_json_output_is_one_document`).
- **Token exposure:** `inputs.token` reaches only `create-pull-request` and `GH_TOKEN` for `gh` in issue
  mode. apifix never executes repository code. Example permissions are minimal for each mode (`check`:
  `contents: read`; `pr`: `contents`+`pull-requests: write` on schedule/dispatch only; `issue`:
  `issues: write`). The examples do not use `pull_request_target`.
