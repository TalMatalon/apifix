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

## Performance (scan + fix, one process)

Synthetic repos: .py/.ts/.yaml/.json/.go files of ~60 lines, 10% with a retiring id.

| Files | Size MB | Findings | Fixed | Scan s | Fix s | Peak RSS MB |
|---|---:|---:|---:|---:|---:|---:|
| 100 | 0.1 | 10 | 10 | 0.019 | 0.017 | 20 |
| 1000 | 1.0 | 100 | 100 | 0.188 | 0.176 | 20 |
| 10000 | 10.2 | 1000 | 1000 | 1.398 | 1.732 | 22 |
| 1 (20,000 codemod calls) | 1.4 | 20000 | 20000 | 1.376 | 13.063 | 260 |
