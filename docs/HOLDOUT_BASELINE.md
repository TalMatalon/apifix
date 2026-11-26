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
