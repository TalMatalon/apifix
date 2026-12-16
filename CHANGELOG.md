# Changelog

## 1.0.2 (2026-12-16)

Rules re-checked against OpenAI's and Anthropic's official deprecation pages on 2026-12-16.
- `gpt-5`, `o3`, `gpt-5-pro`, `o3-pro` (retired 2026-12-11) now move to `gpt-6.2-sol`, OpenAI's current listed
  replacement (was `gpt-6.1-sol`). `gpt-5.1` and `gpt-5.3-codex` (2027-04-01) also move to `gpt-6.2-sol` (was `gpt-6-sol`).
- The note on those findings names `gpt-6.3-astra`, OpenAI's new flagship ($8/$40 per MTok vs $2/$10), as the
  stronger option. apifix itself only writes the listed replacement.
- Undated `gpt-4o`, `gpt-4o-mini`, `gpt-4.1`, `gpt-4.1-mini` are now on OpenAI's list for 2027-01-14 (only the dated
  snapshots were before) and move to `gpt-6-luna`. `gpt-4.1-nano` is not on the list.
- New: `gpt-realtime-2` -> `gpt-realtime-2.1` and `gpt-live-1` -> `gpt-live-1.1` (2027-06-01).
- Corpus and holdout expectations updated to the new targets (cases that used `gpt-6.1-sol` as an already-migrated id
  now use `gpt-6.2-sol`, so they test the same thing). Corpus 1000/1000, holdout failures unchanged; 160 tests.

## 1.0.1 (2026-12-01)

Fewer wrong automatic edits in libraries and frameworks. Found by scanning 14 large open-source AI repos
(openai-python, LangChain, LiteLLM, pydantic-ai, crewAI, mem0, aider and others); see docs/REAL_WORLD_SCAN.md.
These are now REVIEW instead of a rename:
- an id in a list, tuple or type union with 8+ distinct model ids (a catalog of supported models, such as an
  SDK's `Literal[...]`), in a dict keyed by 4+ model ids (a pricing or capability table), or in a multi-line
  docstring that lists 4+ models;
- every id in a YAML/JSON/TOML config file that lists 20+ distinct models (a model registry);
- the `model` of a recorded API response in JSON, and anything under a `cassettes/`, `snapshots/` or
  `recordings/` folder.
Short lists in application code (a fallback chain, an allow-list of a few ids) are still renamed.
Effect: openai-python 732 automatic edits -> 52, aider 127 -> 2, pydantic-ai 1659 -> 741, crewAI 182 -> 87.
Corpus 1000/1000 and holdouts unchanged; 155 tests.

## 1.0.0 (2026-11-30)

First public release. MIT license. Everything below (developed as 0.3.0) is in it.

Cycle 3 (blind holdout 237/250 before fixes, 248/250 after; red team round 2):
- REVIEW instead of a rename when the id is in a regex literal or a whole literal passed to a pattern call,
  next to a placeholder (`f"{p}gpt-5"`, `` `gpt-5-${x}` ``, now also reported), joined with another string,
  renamed onto an existing key, compared in SQL inside a code string, or in a Terraform Azure deployment.
- The sampling-parameter codemod refuses `extra_body=<variable>` and files that read or set the parameter
  elsewhere. A `**kw` / `...spread` call is renamed automatically with a note to check it, unless the file
  sets temperature/top_p/top_k anywhere (then REVIEW) (`cfg.temperature`, `params["temperature"] = ...`).
- `model_name="..."` keyword arguments (LangChain) are renamed; `model_name:` keys (LiteLLM aliases) stay REVIEW.
- Codemods now run inside a one-line notebook cell string and a `curl -d '{...}'` JSON body, with an exact
  round-trip check. Corpus 1000/1000.
- Security round 2 (13 findings): file names that git or the PR step would read as patterns or separators are
  refused; `undo` only restores files apifix could have written and checks each entry's own hash; read-only
  files are detected for root; `fix --diff` is fenced with stop-commands; annotation file names are cleaned;
  more secret formats redacted; `Dockerfile.md` keeps the docs policy; four quadratic cases made linear.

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
