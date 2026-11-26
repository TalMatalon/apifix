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
