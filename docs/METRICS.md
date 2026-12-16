# apifix metrics (v1.0.2, generated 2026-12-16)

Environment: Python 3.13.18, Linux x86_64, 4 CPUs. Regenerate with `python3 tests/metrics.py`.

## Quality (corpus)

Corpus: 1000 cases written from the spec by separate agents. Expectations were not taken from apifix output; 49 were changed after analysis and are marked `decided: cycle-N`, for Tal to review (docs/POLICY_DECISIONS.md).

| Metric | Value |
|---|---|
| Detection precision | 1.000 (1106 correct, 0 false positives) |
| Detection recall | 1.000 (0 missed) |
| AUTO-FIX vs REVIEW agreement | 1.000 |
| Files changed by fix | 558 |
| ...exactly as expected | 558 |
| **Dangerous fixes** (file changed but not as expected) | **0**  |
| Review rate (share of findings left to a person) | 25.6% of 1106 |

| Corpus file | Pass |
|---|---|
| adversarial.jsonl | 200/200 |
| config.jsonl | 200/200 |
| js.jsonl | 200/200 |
| polyglot.jsonl | 200/200 |
| python.jsonl | 200/200 |

## Holdout (never used for tuning)

450 cases in two rounds, written by agents that did not see the tool's code or output. **First measurements, before any fix: cycle 2 183/200 (4 dangerous fixes), cycle 3 237/250 (94.8%)** (see HOLDOUT_BASELINE.md). The numbers below are after the fixes, so these sets are no longer clean holdouts.

| Metric | Value |
|---|---|
| Detection precision | 0.996 (514 correct, 2 false positives) |
| Detection recall | 0.996 (2 missed) |
| AUTO-FIX vs REVIEW agreement | 0.994 |
| Files changed exactly as expected | 268 of 271 |
| **Different from expected** (wrong or disputed fix) | **3** holdout-adv-072 holdout3-adv-038 holdout3-adv-090 |
| Review rate | 34.7% of 516 |
| holdout-adv.jsonl pass | 98/100 |
| holdout-real.jsonl pass | 98/100 |
| holdout3-adv.jsonl pass | 123/125 |
| holdout3-real.jsonl pass | 125/125 |

## Performance (scan + fix, one process)

Synthetic repos: .py/.ts/.yaml/.json/.go files of ~60 lines, 10% with a retiring id.

| Files | Size MB | Findings | Fixed | Scan s | Fix s | Peak RSS MB |
|---|---:|---:|---:|---:|---:|---:|
| 100 | 0.1 | 10 | 10 | 0.04 | 0.036 | 21 |
| 1000 | 1.0 | 100 | 100 | 0.246 | 0.22 | 21 |
| 10000 | 10.2 | 1000 | 1000 | 2.049 | 1.555 | 23 |
| 1 (20,000 codemod calls) | 1.4 | 20000 | 20000 | 1.707 | 0.954 | 260 |
