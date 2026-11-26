# apifix metrics (v0.3.0, generated 2026-11-26)

Environment: Python 3.13.18, Linux x86_64, 4 CPUs. Regenerate with `python3 tests/metrics.py`.

## Quality (corpus)

Corpus: 1000 cases written from the spec by separate agents. Expectations were not taken from apifix output; 29 were changed after analysis and are marked `decided: cycle-1`.

| Metric | Value |
|---|---|
| Detection precision | 1.000 (1078 correct, 0 false positives) |
| Detection recall | 1.000 (0 missed) |
| AUTO-FIX vs REVIEW agreement | 0.995 |
| Files changed by fix | 552 |
| ...exactly as expected | 552 |
| **Dangerous fixes** (file changed but not as expected) | **0**  |
| Review rate (share of findings left to a person) | 24.7% of 1078 |

| Corpus file | Pass |
|---|---|
| adversarial.jsonl | 200/200 |
| config.jsonl | 195/200 |
| js.jsonl | 200/200 |
| polyglot.jsonl | 200/200 |
| python.jsonl | 200/200 |

## Holdout (never used for tuning)

200 cases written after cycle 1 by agents that did not see the tool's code or output. Measured once, before any fix aimed at them.

| Metric | Value |
|---|---|
| Detection precision | 1.000 (218 correct, 0 false positives) |
| Detection recall | 0.986 (3 missed) |
| AUTO-FIX vs REVIEW agreement | 0.936 |
| Files changed exactly as expected | 113 of 124 |
| **Different from expected** (wrong or disputed fix) | **11** holdout-adv-016 holdout-adv-031 holdout-adv-072 holdout-adv-077 holdout-adv-099 holdout-adv-100 holdout-real-024 holdout-real-025 holdout-real-078 holdout-real-089 holdout-real-097 |
| Review rate | 30.7% of 218 |
| holdout-adv.jsonl pass | 91/100 |
| holdout-real.jsonl pass | 92/100 |

---

# Cycle 3 blind baseline (holdout3, measured 2026-11-26 before any fix)

250 new cases (`tests/corpus/holdout3-adv.jsonl`, `holdout3-real.jsonl`, 125 each), written by two agents that
saw only the spec and the rules, never the code or its output. Measured once on the cycle-2 code, before
any change.

| Metric | Value |
|---|---|
| Pass | **237/250 (94.8%)**: adversarial 113/125, realistic 124/125 |
| Detection precision | 1.000 |
| Detection recall | 0.9965 (1 missed: `` `gpt-5-${tier}` ``) |
| AUTO-FIX vs REVIEW agreement | 0.957 |
| Files changed | 155, of which 144 exactly as expected |
| Different from expected | 11: adv-038 039 044 075 077 084 088 090 091 092, real-088 |

Triage of the 13 failures (11 different outputs, 1 missed finding, 1 classification-only):

| Case | Kind | What happened | Outcome |
|---|---|---|---|
| adv-075 | bug | id inside a JS regex literal `/^gpt-5-mini/` was renamed | REVIEW now |
| real-088 | bug | `re.compile(r"^(gpt-5\|o3)…")` renamed into a pattern with a duplicate | REVIEW now (whole literal passed to a pattern call) |
| adv-088 | bug | `f"{prefix}gpt-5"` renamed | REVIEW now (placeholder directly before) |
| adv-089 | bug (missed) | `` `gpt-5-${tier}` `` not reported | reported as REVIEW now |
| adv-091 | bug | `"gpt-5" + "-mini"` renamed: the joined id changes | REVIEW now |
| adv-092 | bug | dict key renamed onto an existing key (duplicate key) | REVIEW now |
| adv-044 | policy | `**opts` in the call, file never mentions temperature: renamed | Tal decided: automatic rename with a note to check the spread; REVIEW only if the file sets temperature/top_p/top_k |
| adv-039 | policy | `cfg.temperature` read later; codemod removed the key | REVIEW now (property reads count as setters) |
| adv-077 | policy | `WHERE model = 'gpt-5-mini'` in a code string renamed | REVIEW now, like `.sql` files |
| adv-084 | policy | Terraform `azurerm_cognitive_deployment` not seen as Azure | REVIEW now |
| adv-095 | policy | LangChain `model_name="gpt-5-mini"` kwarg left as REVIEW | renamed now; only `model_name:` (LiteLLM alias key) stays REVIEW |
| adv-090 | disagreement | `${provider}/gpt-5`: case wants REVIEW | kept as rename (a provider prefix, as for literal `openai/gpt-5`) |
| adv-038 | cosmetic | last JS property dropped, case keeps the trailing comma | accepted: our output is valid |

After the cycle-3 fixes: holdout3 248/250 (247/250 counting adv-044 against its original expectation, which Tal overrode), corpus 1000/1000, cycle-2 holdout 195/200. This set is now tuned
against too; the next release needs a fresh one.
