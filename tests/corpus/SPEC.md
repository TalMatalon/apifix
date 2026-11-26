# What apifix should do (spec for writing corpus cases)

Write expectations from this spec and from what a careful engineer would want. Do NOT run apifix to
decide what to expect. If the spec is silent or you think the spec is wrong, still write the case with
what you believe is right and set `"policy_question": true` with the reason in `why`.

Data: `rules/openai.json`, `rules/anthropic.json` (retiring ids, shutdown dates, replacements, review flags,
codemods). "Today" for the corpus is 2026-11-26. Every retiring id is reported, whatever its date.

## Matching
- Exact model-id tokens only. `gpt-5` must not match `gpt-5.1`, `gpt-5.2`, `gpt-5-mini` (that is its own id),
  `gpt-5-search-api`, `o3-mini`, `gpt-5o`, `my-gpt-5`, `gpt-5_x`.
- A provider prefix with `/` is matched: `openai/gpt-5` -> finding `gpt-5` (replaced in place: `openai/gpt-6.1-sol`).
- A sentence-ending `.` is fine (`we use gpt-5.`), but `gpt-5.1` is a different id.
- Bedrock (`anthropic.claude-sonnet-4-5-20250929-v1:0`, `us.anthropic.claude-...`) and Vertex
  (`claude-sonnet-4-5@20250929`) ids are NOT findings (different platform schedules).
- Fine-tuned ids `ft:<base>:org::id` ARE findings of `<base>`, always REVIEW, never changed.
- Endpoints (`/v1/prompts`, `/v1/evals`, `/v1/audio/translations`, `audio.translations`) are findings, always REVIEW.
- Lines containing `apifix: ignore` are skipped. A `.apifixignore` at the repo root lists globs to skip.
- Skipped directories: .git, node_modules, .venv, venv, __pycache__, dist, build, .next, vendor.
- Scanned extensions include .py .js .ts .tsx .jsx .mjs .cjs .go .rb .java .kt .scala .cs .php .rs .swift
  .dart .ex .vue .svelte .json .yaml .yml .toml .env* .ini .cfg .conf .tf .hcl .sql .md .mdx .txt .rst .sh
  .ipynb .html .prompt. Other files are not scanned.

## AUTO-FIX vs REVIEW
- AUTO-FIX: a model id with a named replacement, in a code/config file, where no review condition applies.
  The id is replaced in place; nothing else on the line changes. Replacement chains are followed to the end
  (e.g. `gpt-4o-mini-transcribe-2025-03-20` -> `gpt-transcribe`).
- REVIEW (reported, file unchanged at that spot): rule has `"review": true` (pro models outside the codemod
  case, TTS->realtime, whisper-1, diarize, endpoints, no replacement), fine-tuned ids, any hit in
  .md/.mdx/.txt/.rst files.

## Codemods (changes beyond the name)
Applied only when the id is the value of a `model` argument/property of a call or object literal:
Python `model="..."`, JS/TS `model: "..."`, JSON/dict `"model": "..."`.

1. Claude 4.5 -> 5.5 (`claude-sonnet-4-5*`, `claude-opus-4-5*`): remove `temperature`, `top_p`, `top_k` from
   that same argument list (and the comma that goes with it). The finding is AUTO-FIX.
   If the id is NOT a direct `model` argument (e.g. `MODEL = "claude-sonnet-4-5"`) and the file mentions
   temperature/top_p/top_k anywhere, the finding is REVIEW. Otherwise plain rename, AUTO-FIX.
2. `o3-pro*`, `gpt-5-pro*` -> `gpt-6.1-sol`: inside `responses.create(...)` / `responses.stream` /
   `responses.parse`, also insert `reasoning={"mode": "pro"}` (Python) / `reasoning: { mode: "pro" }` (JS/TS) /
   `"reasoning": {"mode": "pro"}` (JSON-style quoted keys) right after the model argument, using the same
   spacing style. AUTO-FIX. In any other call (chat.completions etc.), when `reasoning` is already set, or when
   the id is not a direct model argument: REVIEW, unchanged.

## Case format (one JSON object per line, in tests/corpus/<your-file>.jsonl)
```
{"id": "<prefix>-001", "path": "src/app.py", "input": "...", "expected": "...",
 "expect_findings": [{"found": "gpt-5", "auto_fixable": true}], "why": "...", "policy_question": false}
```
- `found` is the exact retiring id as it appears in rules (e.g. `gpt-5`, not `openai/gpt-5`).
- One finding per occurrence. Omit `expected` when the file should not change.
- Cases with no findings (`"expect_findings": []`) are just as important: they catch false positives.
- Validate format with `python3 tests/run_corpus.py --validate tests/corpus/<your-file>.jsonl`.
