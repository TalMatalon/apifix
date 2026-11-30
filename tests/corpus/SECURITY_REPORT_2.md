# apifix security review, round 2 (red team, 2026-11-26)

Threat model: unchanged from round 1 (see SECURITY.md). The attacker controls the content of the scanned
repository (file names, contents, symlinks, `.apifixignore`). The attacker does not control the workflow, the
action inputs, or apifix's code and rules.

Scope: everything added after `ce44775`. That covers the apifixlib package, the undo journal, `fix --dry-run/--diff`,
`--changed-list` and the add-paths step, the GITHUB_OUTPUT delimiter, stop-commands, markdown escaping, secret
redaction, Dockerfile scanning, raw and triple-quoted strings, the REVIEW heuristics, the conflict resolver,
`atomic_write` and the `_within` / read-only checks.

The reproductions are in `tests/test_security2.py`. Each `test_vuln2_*` fails on the current code. Each
`test_safe2_*` documents an attack that was tried and is already blocked. Run them with
`python3 -m unittest tests.test_security2 -v`. Note: `plan.py` and `detect.py` were changed in the working tree
while this review ran. The results below are against that working tree. One case found earlier, JS
`req.temperature = 0.3` after the object literal, is now blocked by the new SETTER heuristic. It was moved to
`test_safe2_js_temperature_set_on_request_object_is_review`.

Integration note: `unittest discover -s tests` picks this file up, so CI goes red until these issues are fixed.
Either land the fixes with the file, or mark the tests you defer `@unittest.expectedFailure`.

## Summary

| # | Severity | Issue | Test |
|---|---|---|---|
| 1 | high | add-paths takes repo file names as git pathspecs and splits them on `,` and trims them. A file named `*.json` makes the PR commit other workspace files, such as `gha-creds-*.json` credentials | `test_vuln2_glob_file_name_in_add_paths_commits_other_workspace_files`, `test_vuln2_comma_or_spaces_in_file_name_split_add_paths` |
| 2 | medium | AUTO-FIX ignores `temperature` set outside the edited literal (`params["temperature"] = …`, `extra_body=opts`). The API then rejects every call | `test_vuln2_python_temperature_set_after_the_dict_literal_is_auto_fix`, `test_vuln2_python_temperature_in_extra_body_variable_is_auto_fix` |
| 3 | medium | Any name that starts with `Dockerfile` or `Containerfile` is lexed as a Dockerfile. `Dockerfile.md` and `Containerfile.jsonl` get rewritten, and `DockerfileBuilder.ts` is mislexed so `temperature` is left in place | `test_vuln2_dockerfile_name_prefix_turns_docs_and_data_into_auto_fix`, `test_vuln2_dockerfile_name_prefix_mislexes_typescript` |
| 4 | medium | `fix --diff` prints repo lines raw: workflow-command injection (`::error`, `::add-mask::`, a lone `\r`) | `test_vuln2_fix_diff_output_can_inject_workflow_commands` |
| 5 | medium | The `AZURE` regex is quadratic: 200 kB takes about 36 s, 2 MB about 1 h per file per scan | `test_vuln2_azure_heuristic_regex_is_not_quadratic` |
| 6 | medium | The JS regex-literal scan is quadratic (`(/[` repeated) | `test_vuln2_js_regex_literal_scan_is_not_quadratic` |
| 7 | medium | Many `model` keys in one object or call are quadratic (`parse_items` runs once per finding) | `test_vuln2_many_model_keys_in_one_object_are_not_quadratic` |
| 8 | medium | `.apifixignore` matching costs patterns × depth²: 2,000 patterns and 300 levels take about 36 s, the limits allow hours | `test_vuln2_apifixignore_cost_is_not_depth_times_patterns` |
| 9 | low | `/` after `++`/`--` is read as a regex literal, which hides the next keys from the codemod | `test_vuln2_js_division_after_increment_hides_temperature` |
| 10 | low | The annotation `file=` property is not passed through `clean()`, so bidi overrides and ESC sequences reach logs and annotations raw | `test_vuln2_annotation_file_property_keeps_bidi_and_escape_characters` |
| 11 | low | Secret redaction misses `github_pat_`, Stripe `sk_live_`/`rk_live_` and GitLab `glpat-` | `test_vuln2_common_secret_formats_are_redacted` |
| 12 | low | The read-only check (`os.access`) is always true for root, so read-only files are rewritten in container jobs | `test_vuln2_read_only_file_is_rewritten_when_running_as_root` |
| 13 | low | `undo` trusts journal entries: it restores into `.git/config` and other paths apifix never writes | `test_vuln2_undo_writes_journal_content_into_dot_git` |

16 `test_vuln2_*` methods fail. With subtests that is 19 failures. All 17 `test_safe2_*` pass.

---

## 1. add-paths: file names become git pathspecs, split on `,` and trimmed (high)

**Scenario.** The attacker commits a file literally named `*.json` containing `{"model": "claude-sonnet-4-5"}`.
In a scheduled `mode: pr` run, apifix fixes it and writes `*.json` to `--changed-list`. The action's Python step
copies it into `steps.fix.outputs.paths`. `peter-evans/create-pull-request` splits add-paths with
`/[\n,]+/`, trims each entry and runs `git add -- <entries>`. Git treats `*.json` as a pathspec glob, so every
modified or untracked `.json` file in the workspace is staged. That includes a credentials file an earlier step
wrote. For example, `google-github-actions/auth` writes `gha-creds-<random>.json` into `$GITHUB_WORKSPACE`. The
same problem appears with a file named `app.py,.env` (split into `app.py` and `.env`), with leading or trailing
spaces (` x.py` becomes `x.py`), and with `:(magic)` pathspecs.

**Impact.** Secrets or build artifacts are committed to a branch and a PR, often in a public repo. This breaks the
guarantee in SECURITY.md that "the fix PR contains only the files apifix changed". Newline and CR are already
blocked (`test_safe2_newline_and_cr_in_file_name_never_reach_add_paths`).

**Fix.** In `apply.apply_plan`, or in the action step, refuse (and report) changed files whose names contain `,`,
leading or trailing whitespace, a leading `:`, or any of `*?[]\`. Alternatively, emit every add-paths entry as
`:(literal)<path>`. Both peter-evans and git accept that, and it disables globbing and magic. The comma still
has to be refused, because peter-evans splits on it before git sees the entry. As defence in depth, the action can
check that `git status --porcelain -z -- <entries>` lists exactly the changed files before it opens the PR.

## 2. AUTO-FIX when `temperature` is set outside the edited literal (medium)

**Scenario.** `params = {"model": "claude-sonnet-4-5", "max_tokens": 10}` followed by
`params["temperature"] = 0.7` and `client.messages.create(**params)`. Another case is
`extra_body=opts` with `opts = {"temperature": 0.2}`. `plan_call` succeeds on the literal, so `make_finding`
never checks `review_if` against the rest of the file. The finding is AUTO-FIX and the model is renamed, but
`temperature` is still sent. The `review_if` branch only runs when the plan *fails*.

**Impact.** The fix PR ships a call that the new model rejects with a 400 on every request. A reviewer is told the
change is safe.

**Fix.** When the plan succeeds and `review_if` still matches the file text *outside* the edited argument list
(after the planned drops), mark the finding REVIEW, for example "this file sets temperature elsewhere". For
pass-through items whose value is a bare identifier (`extra_body=opts`, `**params` at the call site), refuse.
The new SETTER rule already covers `obj.temperature`. It does not cover subscripts (`["temperature"]`),
`.update(temperature=…)` or variables.

## 3. Dockerfile name prefix overrides the real extension (medium)

**Scenario.** `scan_text` sets `ext = ".dockerfile"` for any basename that starts with `Dockerfile` or
`Containerfile`. This happens before the doc and data policy runs. As a result:
- `Dockerfile.md` and `Containerfile.jsonl` are AUTO-FIX and rewritten, although docs and data are "never
  rewritten automatically".
- `DockerfileBuilder.ts` is lexed with `#` comments and without `//` or regex literals. `this.#n, temperature: 0.5`
  becomes a comment, the codemod does not see `temperature`, and the fix is AUTO-FIX. `apply.py` then checks
  brackets with the `.ts` lexer, which does not catch it.

**Impact.** Unwanted rewrites of documentation and datasets. A broken API call is shipped as AUTO-FIX.

**Fix.** Treat a file as a Dockerfile only when its name is exactly `Dockerfile`/`Containerfile`, or
`Dockerfile.<suffix>`/`<name>.dockerfile` where the suffix is not a known extension in `TEXT_EXT`. Always keep the
real extension's `REPORT_ONLY_EXT` policy. Use the same `ext` in `apply.check_syntax` as in `scan_text`.

## 4. `fix --diff` prints repo content raw (medium)

**Scenario.** README and DEMO recommend `apifix fix --dry-run --diff`. `report.unified_diff` writes each line
through `clean_ws` only. Context lines such as `::error title=pwned::…` and `::add-mask::…`, or a lone `\r`
(which `splitlines` splits on) followed by `::cmd`, reach stdout unchanged, with no stop-commands around them.
The header `a/{rel}` is raw too. The output is also malformed: a lone `\r` produces a bogus
"\ No newline at end of file" line.

**Impact.** In any workflow that previews the fix (a common CI pattern), repo content can run workflow commands.
Examples: masking values, faking errors or notices, and `::stop-commands::` to hide apifix's own annotations.

**Fix.** Wrap the diff in `::stop-commands::<token>` … `::<token>::` (as `github_output` does), or print it
through `clean()` line by line. Split on `\n` only (`text.split("\n")`, keeping `\r` as content) so the diff
matches what apply wrote.

## 5. Quadratic `AZURE` regex (medium, availability)

**Scenario.** `azure[\w.]*openai|openai[\w./-]*azure` is searched over the whole file whenever an OpenAI id is
found. In a long word of repeated `azure`, every occurrence scans to the end of the word and backtracks. Measured:
100 kB takes 9.7 s, 200 kB 36 s, and 2 MB (under `MAX_BYTES`) is extrapolated to about 1 h per file. The action
scans 3 to 4 times.

**Impact.** A fork PR in `mode: check` can keep a runner busy until the 6 h job limit, across several files.

**Fix.** Bound the gap, e.g. `azure[\w.]{0,40}openai`, or test simpler independent tokens (`"azure" in lower`
and `"openai" in lower` near each other on the same line). Add the 200 kB case to the complexity tests.

## 6. Quadratic JS regex-literal scan (medium, availability)

**Scenario.** In `Structure._scan`, a `/` after an operator starts a scan to the end of the line for a closing
`/`. If the scan fails, the lexer advances one character and the next `/` starts again. In `(/[(/[(/[…`, each
`[` keeps the scan inside a class, so every attempt fails at the end of the line. 12 kB takes 3.3 s, and a 2 MB
line takes hours.

**Fix.** Remember the line's failure position. If a regex scan from position i fails at end of line, no later
`/` on that line can find a closing `/` either, so stop trying for the rest of the line. Or cap the length of a
regex literal.

## 7. Many `model` keys in one container (medium, availability)

**Scenario.** `{"model":"claude-sonnet-4-5","model":"claude-sonnet-4-5",…}` is valid JSON, and duplicate keys in
a Python call or JS object are similar. `plan_call` runs `parse_items` over all N items for each of the N
findings, which is O(N²). 56 kB takes 9 s, and 112 kB takes 36 s.

**Fix.** Cache `parse_items` per `open_pos` in `FileCtx`, or refuse (REVIEW) a container that has more than one
`model` key. The second is also more correct, because duplicate keys are ambiguous.

## 8. `.apifixignore` cost is patterns × depth² (medium, availability)

**Scenario.** `is_ignored` builds every prefix of the path and runs `fnmatch` for each pattern. This happens for
every directory and every wanted file. Measured: 300 files at depth 4 with 17,000 patterns take 10 s, and one
file at depth 300 with 2,000 patterns takes 36 s. The limits allow 64 kB of patterns and 2,048 levels.

**Fix.** Compile all patterns into one regex once (`"|".join(fnmatch.translate(p) …)`). Check only the new path
component's full rel path at each directory, because ancestors were already checked when the walk entered them.
Optionally cap the pattern count (e.g. 1,000) and report the cap as skipped.

## 9. `/` after `++` / `--` is read as a regex literal (low)

`max_tokens: n++ / 2, temperature: 0.5, top_p: 1 / 1` is read as one regex literal. That hides
`temperature` and `top_p`, and the AUTO-FIX keeps them. **Fix:** track whether the previous token is `++`/`--`
following an operand (postfix), and treat `/` as division there. As a safety net, refuse the plan if
`review_if` matches inside a "string" span that the lexer only guessed is a regex literal.

## 10. Annotation `file=` keeps bidi and ESC characters (low)

`_esc_prop` → `_esc_data` → `clean_ws` does not remove control or bidi characters, unlike the message part. A file
named `invoice‮yp.\x1b[8m.py` is shown reversed or hidden in the annotation and the log. **Fix:** in
`github_annotations`, pass the path through `clean()` before `_esc_prop`, or reject such names, as apply already
does for control characters.

## 11. Secret formats not redacted (low)

`SECRET` misses `github_pat_…` (fine-grained PATs), Stripe `sk_live_…`/`rk_live_…` (underscore, not dash) and
GitLab `glpat-…`. Code lines are printed in the text report that goes to the job log. **Fix:** add
`github_pat_[A-Za-z0-9_]{20,}`, `[sr]k_(?:live|test)_[A-Za-z0-9]{10,}`, `glpat-[A-Za-z0-9_\-]{20}` and
`xox[abeoprs]-`. Redact before truncating to 160 characters, so a cut-off key does not escape the pattern.

## 12. Read-only check does nothing for root (low)

`os.access(path, os.W_OK)` is always true for uid 0, and `os.replace` ignores the target's mode anyway. In
container jobs, which run as root, a `0444` file is rewritten even though the code reports "file is read-only;
nothing was written". **Fix:** test the mode bits (`st.st_mode & 0o222 == 0`) in addition to `os.access`.
(This test passes for non-root users, which `os.access` handles correctly.)

## 13. `undo` trusts journal entries (low, defence in depth)

`undo` restores any entry whose current hash matches `after_sha`, and the hash is easy to compute for a known
file. The only check is that the entry is a regular file inside root, so `.git/config`, `.git/hooks/*` or files
apifix never scans are accepted. Through `--journal FILE`, or a `.git/` shipped in a downloaded archive (git never
checks out `.git`, so not via clone), `undo` can set `core.fsmonitor`. That runs a command on the next `git`
invocation. **Fix:** refuse entries whose path has a `SKIP_DIRS` component or is not `wanted()`. Require `before`
and `after_sha` to be strings, and verify `_sha(before) == before_sha`. By default, only accept a journal that
lives in the root's real `.git` directory.

---

## Tried and already blocked (`test_safe2_*`)

- Newline or CR in a file name cannot add lines to `--changed-list`, add-paths or the GITHUB_OUTPUT heredoc,
  because apply refuses control characters. The heredoc delimiter is 128-bit random.
- Text report in `fix` output: `\r::…`, U+2028 and `::` at the start of a line are neutralised. The `--format github`
  report is wrapped in random stop-commands, and a planted `::stop-commands::abc` in code is neutralised.
- Markdown: the callee text in review reasons, `<img>`, `<b>`, `@mention`, `[link](…)` and `|` in file names and
  reasons are all escaped.
- Python 3.12 f-strings with nested quotes, Rust `r#"…"#` and Swift `#"…"#` raw strings: the codemod output still
  parses, or the finding becomes REVIEW.
- Overlapping fixes (a call nested in a dropped argument) become REVIEW, and the file still parses. Lambda
  defaults are not edited.
- The callee regex on long member chains, and unterminated raw or triple strings, scan in linear time.
- Undo with `../` traversal, an absolute path, or a symlinked parent directory pointing outside is refused.
- A `.git` that is a symlink or a `gitdir:` file gets no journal. A symlinked `.git/apifix-journal.json` is
  replaced, not followed. `--dry-run` writes no journal and no changed list.
- A crafted finding whose path goes through a symlinked directory is refused by `lstat` + `realpath`
  (`_within`).

Not exploitable in this threat model: a TOCTOU between `lstat`/`_within` and `os.replace`. It needs a
concurrent local attacker, and the repo content is static during a run.

---

## Status (2026-11-26): all 13 fixed

All `test_vuln2_*` tests pass. Two tests were rewritten because no fix could satisfy them as first written:
`test_vuln2_glob_file_name_...` and `test_vuln2_comma_or_spaces_...` asserted that such files end up in
add-paths, but peter-evans always splits on commas. They now assert the invariant (every add-paths entry is
exactly a file apifix changed, nothing else is staged) and that the unsafe names are refused and left
unchanged. Fixes: `apply.pathspec_safe` (1), sampling-parameter setter shapes and `extra_body=<variable>` (2),
`discover.is_dockerfile` / `lex_ext` (3), stop-commands around `fix --diff` (4), bounded `AZURE` (5), one failed
regex scan per line (6), `parse_items` cached per container and duplicate `model` keys refused (7), one compiled
ignore regex checked once per entry (8), postfix `++`/`--` before `/` (9), `clean()` on annotation file names (10),
more secret formats, redacted before truncation (11), mode-bit check for root (12), `undo` entry validation (13).
