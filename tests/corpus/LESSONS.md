# Improvement loop: lessons

Every agent in the loop reads this file first. Each cycle appends what it learned:
failure patterns, fixes that worked, traps, and policy decisions. Keep entries short and concrete.

## Policy decisions (settled; don't re-open without a reason)
- Exact-token matching; no fuzzy matching of ids.
- Bedrock/Vertex ids are out of scope (their own schedules).
- Docs (.md/.txt/.rst) are reported, never rewritten.
- Fine-tuned ids are REVIEW (retraining, not renaming).
- A codemod only edits the argument list that directly contains `model`.

## Cycle log

### Cycle 1 (2026-11-26): 917 -> 995 / 1000, 18 red-team findings fixed

Settled policy (cases updated, marked `"decided": "cycle-1"`, Tal to review):
- A spread (`**kw`, `...opts`) in the call may carry a parameter we drop or add: REVIEW, never guess.
- Nested parameters only matter inside pass-through arguments (`extra_body`, `model_kwargs`, `body`,
  `generation_config`...). A `temperature` in a tool schema, metadata or a callback is not a sampling param.
- Never override a user setting: `reasoning` already set, or possibly set through `**kw`: REVIEW.
- Azure (`azure/<name>`, AzureOpenAI, `azure_deployment`, `.openai.azure.com`) names are deployments: REVIEW.
- Ids in URLs are renamed (`?model=`, `/v1/models/<id>`), except links into `/docs/`: REVIEW.
- An identifier-shaped id (`o3`) outside a string in code or SQL is a variable/column, not a model.
- `.jsonl` is data: REVIEW, never rewritten. `.ipynb_checkpoints`, `target`, `obj`, `bin/Debug|Release` skipped.
- `apifix:ignore` (no space) counts. Lines split on `\n` only.
- With a hanging indent, an inserted argument goes on its own line aligned with the next argument.

Traps found (and the fix that worked):
- Raw/triple-quoted strings (Kotlin/Scala/Swift `"""`, Rust `r#"`, Swift `#"`) were read as code: add them
  to the string scanner, or the identifier rule hides real ids.
- review_if needs case and camelCase: `TEMPERATURE`, `topP`, `with_temperature`, but not `temperatureUnit`.
- Prefilter by the literal id text: endpoint patterns that drop the leading `/` need the prefilter to drop it too.
- Insertions must copy the line ending (CRLF) and spacing of the call (compact vs spaced), not the first item.
- Dropping an item that shares a line with the previous one must keep the line break.
- Per-finding slicing (`text[pos:]`, `line[:s]`) and pairwise conflict checks are quadratic: use `re.match(text, pos)`,
  bounded windows, and bisect over sorted edits.
- Changing expectations to match the tool is a decision, not a fix: always record why, and flag it for review.

Known gaps left failing on purpose (all fail safe: REVIEW instead of AUTO-FIX):
- cfg-051, cfg-143, cfg-155: JSON inside a shell/YAML single-quoted string (`curl -d '{...}'`).
- cfg-107, cfg-108: codemods inside notebook cells (Python inside JSON strings).

### Cycle 2 (2026-11-26): independent holdout, 200 cases

- Holdout written by two agents that never saw the code or the corpus. **First measurement: 183/200 (91.5%)**
  against 99.5% on the tuned corpus, so the tuned corpus overstates accuracy. Report the holdout number.
- It found 4 dangerous fixes the tuned corpus missed: camelCase `topP` left in a fixed call (API 400),
  Python syntax written into Kotlin, `f"gpt-5{suffix}"` renamed to a non-existent id, a regex rewritten.
  Plus 3 formatting bugs (TS generics callee, optional chaining, comment placement, first-item drop).
  All fixed, each with a test in `HoldoutRegressionTest` that fails on the old code.
- Lesson: an "AUTO-FIX" must also check what is LEFT in the call, not only what was removed.
- Lesson: insert syntax only in languages we can write (ADD_EXT). Removing an argument is syntax-neutral,
  adding one is not.
- Independent authors disagree on policy (SQL, model_name aliases, startswith). Choose the option that can't
  break code (REVIEW), record it as `decided: cycle-2`, and list it for Tal.
- After fixes: holdout 195/200. It is no longer a clean holdout; the next cycle needs a fresh one.

### Cycle 3 (2026-11-26): second blind holdout (250 cases), red team round 2

- **First measurement: 237/250 (94.8%)**, up from 91.5% in cycle 2. Precision 1.000, one missed id.
- The bugs were all about the string *around* the id, not the text right before it: a JS regex literal, a
  whole literal passed to `re.compile`, a placeholder on either side, string concatenation, a rename onto an
  existing key. Lesson: look at the enclosing literal and the container, not only a fixed window of text.
- A spread (`**opts`) can carry `temperature` from another file. Two blind sets disagreed on whether to
  rename. Tal decided: automatic rename with a note in the PR, REVIEW only if the file sets the parameter.
- Fixing for one set broke 11 corpus cases at first (JSX `</` read as a regex, `body.temperature` inside the
  dropped argument, `${provider}/` prefixes). Lesson: always re-run every set after a heuristic change, and
  scope a file-level check to text outside the edit.
- A broad "the file mentions temperature anywhere" check made 31 cases fail (tool schemas, nested metadata):
  match the *setting* shapes (`x["temperature"] =`, `.update(temperature=`, `extra_body=<variable>`) instead.
- Red team round 2: 13 findings (1 high: file names as git pathspecs in the PR). Two of its tests asserted a
  behaviour no fix could give (peter-evans always splits on commas); they were rewritten to assert the
  invariant (every add-paths entry is exactly a changed file) and that such names are refused.
- Embedded code (notebook cell strings, `curl -d` JSON) is handled by decode, plan, map back, and an exact
  round-trip check; anything that doesn't round-trip stays REVIEW. Corpus 1000/1000.
