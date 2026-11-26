# apifix metrics (v0.3.0, generated 2026-11-26)

Environment: Python 3.13.18, Linux x86_64, 4 CPUs. Regenerate with `python3 tests/metrics.py`.

## Quality (corpus)

Corpus: 1000 cases written from the spec by separate agents. Expectations were not taken from apifix output; 44 were changed after analysis and are marked `decided: cycle-1` or `cycle-2`, for Tal to review.

| Metric | Value |
|---|---|
| Detection precision | 1.000 (1082 correct, 0 false positives) |
| Detection recall | 1.000 (0 missed) |
| AUTO-FIX vs REVIEW agreement | 0.995 |
| Files changed by fix | 544 |
| ...exactly as expected | 544 |
| **Dangerous fixes** (file changed but not as expected) | **0**  |
| Review rate (share of findings left to a person) | 26.2% of 1082 |

| Corpus file | Pass |
|---|---|
| adversarial.jsonl | 200/200 |
| config.jsonl | 195/200 |
| js.jsonl | 200/200 |
| polyglot.jsonl | 200/200 |
| python.jsonl | 200/200 |

## Holdout (never used for tuning)

200 cases written after cycle 1 by two agents that did not see the tool's code or output. **First measurement, before any fix: 183/200, 11 files different from expected, 4 of them dangerous** (see HOLDOUT_BASELINE.md). The numbers below are after the cycle-2 fixes, so this set is no longer a clean holdout.

| Metric | Value |
|---|---|
| Detection precision | 0.991 (219 correct, 2 false positives) |
| Detection recall | 0.991 (2 missed) |
| AUTO-FIX vs REVIEW agreement | 0.982 |
| Files changed exactly as expected | 119 of 121 |
| **Different from expected** (wrong or disputed fix) | **2** holdout-adv-072 holdout-real-025 |
| Review rate | 33.9% of 221 |
| holdout-adv.jsonl pass | 98/100 |
| holdout-real.jsonl pass | 97/100 |

## Performance (scan + fix, one process)

Synthetic repos: .py/.ts/.yaml/.json/.go files of ~60 lines, 10% with a retiring id.

| Files | Size MB | Findings | Fixed | Scan s | Fix s | Peak RSS MB |
|---|---:|---:|---:|---:|---:|---:|
| 100 | 0.1 | 10 | 10 | 0.021 | 0.018 | 20 |
| 1000 | 1.0 | 100 | 100 | 0.16 | 0.188 | 20 |
| 10000 | 10.2 | 1000 | 1000 | 1.973 | 1.881 | 22 |
| 1 (20,000 codemod calls) | 1.4 | 20000 | 20000 | 1.165 | 0.837 | 260 |
