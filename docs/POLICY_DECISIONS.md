# Policy decisions to review

Each line is a corpus case whose expectation was changed after analysis. In every case the
new expectation is the one that can't break code, or matches a file type apifix now scans. Tal: mark any
you disagree with and the behaviour will be changed.

| Cycle | Case | Decision |
|---|---|---|
| cycle-1 | adv-058 | apifix splits lines on \n only (CR is kept as content), so the ignore marker covers the whole line |
| cycle-1 | adv-110 | .jsonl is scanned as a data file: reported as REVIEW, never rewritten |
| cycle-1 | adv-115 | notebook cells are JSON strings; the codemod does not run inside them yet, and the file sets temperature: REVIEW |
| cycle-1 | adv-119 | extra_body is sent to the API as-is, so a temperature inside it would still be rejected: REVIEW |
| cycle-1 | adv-140 | a spread (...opts) may carry temperature/top_p/top_k; the call needs a person: REVIEW |
| cycle-1 | cfg-024 | LiteLLM azure/<name> is an Azure deployment name chosen by the user: REVIEW |
| cycle-1 | cfg-038 | the new model rejects topP too; review_if now matches camelCase and any case: REVIEW |
| cycle-1 | cfg-069 | LiteLLM azure/<name> is an Azure deployment name chosen by the user: REVIEW |
| cycle-1 | cfg-112 | .ipynb_checkpoints holds autosave copies and is skipped |
| cycle-1 | cfg-125 | .properties is now scanned (Spring config) |
| cycle-1 | cfg-130 | .tfvars is now scanned |
| cycle-1 | cfg-167 | .prompty is now scanned; azure_deployment is a deployment name: REVIEW |
| cycle-1 | cfg-174 | .jsonl is scanned as a data file: reported as REVIEW, never rewritten |
| cycle-1 | js-020 | a spread may already carry `reasoning`; apifix never silently overrides a user setting: REVIEW |
| cycle-1 | js-066 | a spread (...defaults) may carry temperature/top_p/top_k; the call needs a person: REVIEW |
| cycle-1 | js-067 | a spread may carry temperature/top_p/top_k; the call needs a person: REVIEW |
| cycle-1 | js-092 | the new model rejects topK too; review_if now matches camelCase and any case: REVIEW |
| cycle-1 | js-106 | JSX text `o3` outside a string is display text / an identifier, not a model id; only attribute values are renamed |
| cycle-1 | js-123 | a link to provider docs may not exist under the new name: REVIEW (same as py-108) |
| cycle-1 | js-200 | .mts/.cts are now scanned |
| cycle-1 | pg-044 | .properties is now scanned (Spring AI config) |
| cycle-1 | pg-056 | .kts is scanned |
| cycle-1 | pg-084 | .razor is now scanned |
| cycle-1 | pg-178 | .exs is scanned |
| cycle-1 | py-035 | azure/<name> is an Azure deployment name chosen by the user: REVIEW (the other two are renamed) |
| cycle-1 | py-090 | with a hanging indent the new argument goes on its own line, aligned with the next argument |
| cycle-1 | py-095 | **kw may already carry `reasoning` (duplicate keyword = TypeError); apifix never silently overrides: REVIEW |
| cycle-1 | py-138 | .pyi is now scanned (type stubs list allowed ids) |
| cycle-1 | py-181 | `apifix:ignore` without a space is honoured, like `apifix: ignore` |
| cycle-2 | adv-073 | a LiteLLM model_name is a public alias clients send; renaming it breaks callers: REVIEW (holdout agreed) |
| cycle-2 | adv-079 | gateway spelling claude-sonnet-4.5 is reported as REVIEW (the gateway has its own schedule) |
| cycle-2 | adv-117 | ids in SQL may filter or hold historical data, where the old id is correct: REVIEW, never rewritten |
| cycle-2 | cfg-065 | a LiteLLM model_name is a public alias clients send; renaming it breaks callers: REVIEW (holdout agreed) |
| cycle-2 | cfg-110 | an id inside a notebook output is a record of what ran: REVIEW; the source cell is renamed |
| cycle-2 | cfg-135 | ids in SQL may filter or hold historical data, where the old id is correct: REVIEW, never rewritten |
| cycle-2 | cfg-137 | ids in SQL may filter or hold historical data, where the old id is correct: REVIEW, never rewritten |
| cycle-2 | cfg-139 | ids in SQL may filter or hold historical data, where the old id is correct: REVIEW, never rewritten |
| cycle-2 | cfg-157 | Dockerfile and Containerfile are now scanned |
| cycle-2 | js-044 | client.evals.* calls the read-only /v1/evals API: reported as REVIEW (rules now list evals.create, evals.runs.create) |
| cycle-2 | js-091 | the new model rejects topP/topK too, so the call is REVIEW (same as cfg-038, js-092) |
| cycle-2 | js-131 | startsWith/startswith is a prefix match, not a model choice; renaming changes logic: REVIEW |
| cycle-2 | py-041 | a LiteLLM model_name is a public alias clients send; renaming it breaks callers: REVIEW (holdout agreed) |
| cycle-2 | py-129 | startsWith/startswith is a prefix match, not a model choice; renaming changes logic: REVIEW |
| cycle-2 | py-179 | client.evals.* calls the read-only /v1/evals API: reported as REVIEW (rules now list evals.create, evals.runs.create) |

Holdout disagreements kept as they are (apifix's behaviour is kept):

- holdout-adv-072: `create(**{"model": "o3-pro"})`. apifix edits the dict literal, and the result is valid and equivalent. The case expected REVIEW.
- holdout-real-025: a historical price table keyed by `gpt-5`. apifix renames it. Detecting price tables needs a policy file (follow-up #4).
- holdout-real-026 / -054: same finding, reported under the SDK or gateway spelling (`evals.create`, `claude-sonnet-4.5`) rather than the id the case named.
