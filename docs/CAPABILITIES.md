# What apifix can and can't do (v1.0.0)

**Supported** means it works and a test proves it. **Limited** means it works in the common case and
fails safe (REVIEW, no edit) otherwise. **Unsupported** means apifix does nothing with it, so a person has
to check it.

## Providers and platforms

| Provider / platform | Detect | Fix | Notes |
|---|---|---|---|
| OpenAI API (models, endpoints) | Supported | Supported | Official deprecations page, checked 2026-11-26 |
| Anthropic API | Supported | Supported | Official deprecations page, checked 2026-11-26 |
| Provider-prefixed ids (LiteLLM `openai/gpt-5`, OpenRouter `openrouter/openai/o3`, `openai:gpt-5`) | Supported | Supported | Renamed in place |
| Azure OpenAI | Limited | REVIEW only | Ids there are usually deployment names: flagged, never renamed |
| Amazon Bedrock (`anthropic.claude-...`) | Unsupported | Unsupported | Bedrock has its own schedule. Needs the official AWS page (network access not enabled yet) |
| Google Vertex AI (`claude-...@date`), Gemini | Unsupported | Unsupported | Same; needs Google's official pages |
| Fine-tuned models (`ft:<base>:...`) | Supported | REVIEW only | They have to be retrained, not renamed |

## Code patterns

| Pattern | Status |
|---|---|
| Model id in a string anywhere in code or config (exact token) | Supported |
| Look-alikes (`gpt-5.1`, `gpt-5-mini`, `my-gpt-5`, `gpt-5o`) not matched | Supported |
| Ids in Python, JS/TS, Go, Ruby, Java, Kotlin, Scala, C#, PHP, Rust, Swift, Dart, Elixir, shell, SQL | Supported (rename) |
| Raw / triple-quoted strings (Python, Kotlin, Scala, Swift `#"…"#`, Rust `r#"…"#`) | Supported |
| YAML, JSON, TOML, .env, .properties, Terraform, Helm, docker-compose, notebooks | Supported (rename) |
| Docs (.md, .txt, .rst), snapshots, .jsonl data | REVIEW only (never rewritten) |
| `model=` / `model:` / `"model":` argument in a call or object | Supported (codemods) |
| Claude 4.5 → 5.5: remove `temperature` / `top_p` / `top_k` in the same call | Supported |
| `**kwargs` / `...spread` in the call, file never sets temperature/top_p/top_k | Supported: renamed, the PR asks to check the spread |
| … set through `**kwargs` / `...spread` in a file that sets them, `extra_body=<variable>`, `model_kwargs`, setter methods, property reads, `params["temperature"] = …` | REVIEW (fails safe) |
| o3-pro / gpt-5-pro → `reasoning.mode: pro` in `responses.create/stream/parse` | Supported (Python, JS/TS, JSON-style, Ruby `parameters:`) |
| … in chat.completions, or `reasoning` already set, or spread present | REVIEW (fails safe) |
| Function definitions, TS signatures, destructuring defaults containing `model=` | Never edited (REVIEW) |
| Codemods inside a one-line notebook cell string or a JSON body in a shell single-quoted string (`curl -d '{…}'`) | Supported (exact round-trip required) |
| … a call split over several cell lines, or a non-JSON shell body | REVIEW (fails safe) |
| Id next to a placeholder (`f"{p}gpt-5"`, `` `gpt-5-${tier}` ``) or joined with another string (`"gpt-5" + "-mini"`) | Reported as REVIEW |
| Id used as a pattern (regex literal, `re.compile(...)`, `startswith`, SQL `LIKE` / `WHERE model =`) | REVIEW |
| Rename onto a key that already exists in the same object | REVIEW |
| Ids built at runtime with no literal id (`f"gpt-{v}"`, env vars, config services) | Unsupported: not reported |
| Wrapper functions and aliases (`ask(model=...)` where ask wraps the SDK) | Rename only; codemods need the SDK call itself |
| Endpoints (`/v1/prompts`, `/v1/evals`, `/v1/audio/translations`, `audio.translations`) | Detect, REVIEW |

## Change lifecycle

| Step | Status |
|---|---|
| `scan` never writes | Supported (tested) |
| `fix --dry-run --diff` | Supported |
| Hash check before write; refuse if the file changed since the scan | Supported (tested, mutation-checked) |
| Syntax check: Python (ast), JSON; bracket balance for other files | Supported (tested, mutation-checked) |
| Atomic per-file write; permissions, BOM, CRLF kept | Supported (tested) |
| Partial failure: other files still written, failures listed | Supported (demo) |
| `undo` of the last run, only for files not edited since | Supported (tested) |
| Idempotent and deterministic | Supported (tested) |
| Full AST parsers for JS/TS, Go, Java… | Unsupported: a bracket/string scanner is used instead (see risks) |

## GitHub Action

| Feature | Status |
|---|---|
| `pr` mode: one PR with only the files apifix changed; a later run updates the same PR | Supported (end-to-end test, `.github/workflows/e2e.yml`) |
| Edits a person pushes to the fix branch | Replaced by the next run (the branch is rebuilt from the base). Merge or close the PR, or edit after merging |
| `check` mode: fail on findings or on an incomplete scan | Supported |
| `issue` mode: one countdown issue, updated each run, closes itself | Supported (end-to-end test) |
| `report` mode: annotations and a job summary | Supported (CI self-test) |
| Write modes refused on `pull_request` / `pull_request_target` | Supported |
| Actions pinned to commit SHAs | Supported (create-pull-request v7.0.11, checkout v4.4.0, setup-python v5.6.0) |
| Managed section in an issue that keeps user text | Unsupported (the issue body is replaced) |

## Product features

| Feature | Status |
|---|---|
| Retirement calendar (table in README / issue) | Supported |
| Versioned JSON with rules version, findings, skipped files | Supported |
| Severity (urgency by days left), confidence (proven / inferred), usage (argument / assignment / url / mention) | Supported |
| Diff-scoped scan (`--only-files`) | Supported |
| Rules staleness check (`apifix rules`) | Supported |
| Baseline file, org policy file, ignore with reason and expiry, approved / forbidden replacements | Unsupported (planned) |
| Wrapper / deployment mapping config | Unsupported (planned) |
| Rules update proposals with approval | Unsupported (manual edit + test today) |
