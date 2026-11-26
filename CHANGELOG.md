# Changelog

## 0.3.0 (unreleased)

- Code split into the `apifixlib` package: discover, detect, codemod, plan, apply, report, cli.
  `apifix.py` stays as a no-install launcher.
- New commands: `fix --dry-run --diff`, `undo` (journal in `.git/`), `rules` (sources, check dates,
  staleness), `scan --only-files` (diff-scoped).
- JSON output is a versioned envelope (`schema_version: 1`) with `tool_version`, `rules_version`,
  a summary, findings and skipped files. **Breaking:** it used to be a bare list.
- Exit codes: 0 clean, 1 findings, 2 error, 3 incomplete scan.
- Each finding now has `rule_id`, `context`, `usage`, `confidence`, `urgency` and `fingerprint`.
- Safety: hash check before write, syntax validation, atomic writes, symlinks never followed, file limits,
  output escaping for annotations/markdown/logs, secret redaction in snippets. 18 red-team findings fixed.
- Detection: Kotlin/Scala/Swift/Rust raw and triple-quoted strings, `${VAR:-id}`, relative endpoint paths,
  camelCase and upper-case `topP`/`TEMPERATURE`, setter calls (`.with_temperature(...)`), Azure deployment
  names and docs links become REVIEW, identifiers named `o3` are not model ids. More file types:
  `.pyi .mts .cts .properties .tfvars .razor .gradle .prompty .jsonl` (data, report-only).
- Action: `python3 -I`, write modes blocked on PR events, PR contains only apifix's changes, markdown job
  summary, `complete` output, check mode fails on incomplete scans, `branch` input.

## 0.2.0

- Codemods: drop `temperature/top_p/top_k` for Claude 4.5 -> 5.5; add `reasoning.mode: pro` for o3-pro.
- Countdown issue mode, markdown report, corpus runner.

## 0.1.0

- First version: exact-token scan, rename, GitHub Action with pr/check/report modes.
