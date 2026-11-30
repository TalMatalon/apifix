# Cycle 1, analyst B: config.jsonl + polyglot.jsonl failures (28)

Prototype of every TOOL_BUG fix below (applied to a scratch copy, not to apifix.py): `tests/corpus/reports/cycle1-B.patch`.
Full corpus with the prototype: 917 -> 947/1000 passing. It fixes 26 of the 28 cases here and 9 more in other files
(adv-071/072/138/153/154/156, js-024/075, py-046/122/190). It newly fails 5 cases (cfg-024, cfg-038, cfg-069, cfg-112, js-092).
All 5 are tests that contradict the decisions below, so flip them (see G-K).

## Summary

| Group | Class | Cases | Recommendation |
|---|---|---|---|
| A. review_if misses `TEMPERATURE`, `Temperature`, `topP`, `with_temperature`, `usingTemperature` | TOOL_BUG (spec: "file mentions temperature/top_p/top_k anywhere") | cfg-005, pg-008, pg-052, pg-071, pg-074, pg-122 | Replace the rules regex with an identifier-aware, case-tolerant one (below). Keeps `temperatureUnit` (js-072) a non-match. |
| B. Codemod "succeeds" but the param is still sent | TOOL_BUG | pg-104 (`chat.with_temperature(...)`), pg-193 (HOCON newline-separated block) | (1) The model item must be exactly `key sep "literal"`, otherwise bail out to review_if. (2) A setter call (`*temperature(`, `*topP(`) anywhere in the file means REVIEW. |
| C. `=>` parsed as `=` (hash-rocket) | TOOL_BUG | pg-091, pg-177 | `KEY_RE`: `=(?![=>])`. `"model" =>` then isn't a codemod form, so it goes to REVIEW. Today, adding a param produces broken Ruby: `create("model" => "gpt-6.1-sol", reasoning={"mode": "pro"}, ...)`. |
| D. YAML flow mapping with an unquoted value | POLICY | cfg-182 | REVIEW. Only quoted-literal values get a codemod (all the spec forms are quoted). Block YAML is already REVIEW, so flow YAML should match. |
| E. Dropping the first item leaves a stray space: `{ "model"` | TOOL_BUG | cfg-090 | When k==0 on one line, delete up to the next item's text and keep the dropped item's own leading whitespace. |
| F. Id not found after `:-` in `${VAR:-id}` | TOOL_BUG (false negative) | cfg-031 | `LEFT = (?:(?<![A-Za-z0-9_.\-])|(?<=:-))`. AUTO-FIX as the test expects. |
| G. JSON body inside a single-quoted shell/YAML string (`curl -d '{...}'`) | TOOL_BUG (spec: JSON `"model":` form) | cfg-051, cfg-143, cfg-155 | For .sh/.bash/.zsh/.yml/.yaml: if the `'...'` that encloses the hit parses as a JSON object, run the codemod on that substring as .json and shift the offsets. No parse means no codemod, so `$VAR` or `\"` bodies stay REVIEW. |
| H. Notebook cells: Python inside a JSON string | POLICY | cfg-107, cfg-108 | Keep the tests (AUTO-FIX). Join each code cell's `source`, json-decode it, run the .py codemod, re-encode only the changed lines, and apply only if `json.dumps(decoded, ensure_ascii=False) == original literal` (round trip). Otherwise REVIEW. Until this exists, today's REVIEW is safe. Not in the prototype. |
| I. Ruby `responses.create(parameters: { model: "o3-pro" })` | POLICY | pg-092 | AUTO-FIX as the test expects. It is the real ruby-openai shape, and `reasoning: { mode: "pro" }` is valid Ruby. Narrow fix: in .rb, `callee_before` also accepts `(parameters: {`. |
| J. Azure deployment names | POLICY | pg-024, pg-065, pg-066, pg-077 | REVIEW whenever the file shows Azure OpenAI: `(?i)azure[\w.]*openai\|openai[\w./-]*azure\|openai\.azure\.com\|deployment_?name`. Deployment names are user-chosen, so a rename breaks unless a deployment with that name exists. Also flip cfg-024 (`AZURE_OPENAI_DEPLOYMENT=gpt-5`) and cfg-069 (LiteLLM `azure/gpt-5`: the part after `azure/` is the deployment) to REVIEW. |
| K. Directories to skip | POLICY | pg-080 (`bin/Release`), pg-157 (`Pods/`), pg-179 (`deps/`) | Skip `Pods`, `deps`, `_build`, `target`, `obj`, `.ipynb_checkpoints`, and `bin/` only under `bin/Debug` or `bin/Release` (a plain `bin/` holds real scripts). Also worth adding: `Carthage`, `.build`, `.gradle`, `.dart_tool`, `.terraform`. Flip cfg-112 (checkpoint copy) to no findings. Tests are correct. |
| L. Extensions not in the spec list (.kts, .exs) | TEST_BUG (tool already scans them; scanning is right) | pg-056, pg-178 | Expect `[{"found":"gpt-5","auto_fixable":true}]`, with `expected` = the renamed file (today's got_output). Add .kts and .exs to the SPEC list. |
| A/knock-on | TEST_BUG (other files) | cfg-038 (helm `topP`), js-092 (AI SDK `topK: 20`) | Flip to REVIEW. The new model rejects topP/topK, and they were written to match the old regex. |

## Details

**A. Regex.** Replace `\b(temperature|top_p|top_k)\b` in both anthropic entries (or override it in code) with:
```
(?:(?<![A-Za-z0-9])|(?<=[a-z0-9])(?=[A-Z]))(?:[Tt]emperature|TEMPERATURE|[Tt]op[_-]?[PpKk]|TOP[_-]?[PK])(?![A-Za-z0-9_])
```
The match has to start a word: string start, `_`, `-`, punctuation, or a camelCase hump. It also has to end the identifier.
- Matches: `ANTHROPIC_TEMPERATURE`, `Temperature:`, `.topP(`, `with_temperature`, `usingTemperature`, `"top-k"`.
- Doesn't match: `temperatureUnit`, `temperature_unit`, `stopK`, `laptop`.

A few more files go to REVIEW when "temperature" appears in unrelated code. That is an acceptable cost: a REVIEW is a lot cheaper than a rename that breaks at runtime.

**B.**
- pg-193: `call_items` treats the whole HOCON `{...}` block as one item, because it has no commas. The codemod then "succeeds" with zero edits, and `temperature = 0.3` survives under the new model. Fix: require the model item to fullmatch `\s*["']?model["']?\s*(=|:)\s*(["'`])[^"'`\n]*\2\s*`, and on a mismatch fall back to review_if. The same check also handles cfg-182 (D).
- pg-104: the model is a direct arg, but temperature is set by a later `with_temperature(...)`. Fix: after a successful drop-codemod, if `(?:[Tt]emperature|TEMPERATURE|[Tt]op[_-]?[PpKk])\s*\(` matches anywhere in the file, make it REVIEW ("parameter set by a setter call"). This doesn't touch kwargs inside other calls (py-060, adv-118 stay AUTO).

**C.** The original tool, on `client.responses.create("model" => "o3-pro", "input" => q)`, emits `"model" => "gpt-6.1-sol", reasoning={"mode": "pro"}, ...`. That is broken Ruby, so this is a real bug, not just a style issue. Supporting `=>` deliberately (drop works, add renders `"reasoning" => {"mode" => "pro"}`) can come later, with its own tests.

**D vs pg-176 and pg-089.** Ruby and Elixir `model: "..."` with a quoted value keep the codemod (those tests pass and stay passing). Only unquoted values (YAML flow) are excluded.

**G.** The prototype searches line-locally for the nearest `'` on each side of the hit, then calls `plan_codemod(inner, ".json", ...)` with a guard against recursion. Heredoc bodies (cfg-144, cfg-162) already work and are unaffected.

**J.** The marker is file-level, so a file that mixes Azure and plain OpenAI gets REVIEW for both. That is a false REVIEW, not a broken rename, so it is acceptable. If it turns out to be too broad, narrow it to the id being the value of a `deployment*` key or arg, or an argument to `GetChatClient`/`AddAzureOpenAI*`, in an Azure file.

**K/L: other extensions and dirs that were asked about.**
- Scan as normal (AUTO-FIX rename): .kts, .exs, .properties, .tfvars, .razor/.cshtml, .gradle.
- .jsonl: report-only. Treat it like DOC_EXT (REVIEW, never rewritten). It is usually batch input or eval logs, and rewriting historical records corrupts data.
- Skip: `.ipynb_checkpoints`.
- `target/` is safe to skip (Maven/Cargo/sbt output).
- Skip `deps/` and `_build/` (Mix and vendored deps).

**Proposed LESSONS.md entries.**
- review_if must be identifier-aware and case-tolerant.
- A codemod must bail out when the model item is not exactly `key: "literal"`.
- `=>` is not a codemod separator.
- Azure ids are deployment names, so they are REVIEW.
- Skip build output and package-manager directories (Pods, deps, target, obj, bin/Release, .ipynb_checkpoints).
