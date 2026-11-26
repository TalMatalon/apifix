# Release readiness (v0.3.0, 2026-11-26)

## Recommendation

**Ready for a private beta on a few friendly repos now. Not yet ready for a public Marketplace launch.**

Reasons it is ready for a beta:
- No known dangerous fix remains. On the 1,000-case corpus, every file apifix changed matched the expected
  output (544 of 544). The property and fuzz tests show that Python and JSON files never stop parsing.
- Two independent holdouts by agents that never saw the code. Cycle 2: 183/200 on first run, with 4 dangerous
  fixes the corpus had missed. Cycle 3 (250 new cases): **237/250 (94.8%) on first run**, with 7 real bugs
  (ids in regexes, joined strings, placeholders, duplicate keys, spreads). All are fixed with tests that fail
  on the old code. Now 248/250 and 195/200; what is left is cosmetic or a recorded policy disagreement.
- The corpus is 1000/1000: the last 5 (codemods inside notebook cells and `curl -d` JSON) are now handled,
  with an exact round-trip check.
- Every safety guard has a test, and the key guards have mutation checks: switching the guard off makes
  the test fail.
- All 18 round-1 and 13 round-2 red-team findings are fixed and have regression tests (round 2 had one
  high: file names like `*.json` or `a.py,.env` could pull other files into the fix PR; now refused).
- When in doubt it falls back to REVIEW and says why. It doesn't guess.

The honest accuracy number is the latest first-run holdout score, 94.8% (cycle 3; cycle 2 was 91.5%), not the
corpus score: the corpus was tuned against. A fresh holdout should be written before each release.

What blocks a public launch (each one is a decision for Tal, or a one-time step):
1. Pin `peter-evans/create-pull-request` to a commit SHA. This needs a lookup on GitHub, which this
   environment can't reach.
2. Run the Action end-to-end (`pr` and `issue` modes) on a real test repo. So far only `report` mode
   runs in CI.
3. Choose a license (MIT or Apache-2.0), make the repo public, tag v0.3.0. All are Tal's decisions.
4. A fresh holdout run (the current one has been tuned against) with zero dangerous fixes.
5. Tal's review of the 50 policy decisions marked `decided` (list in docs/POLICY_DECISIONS.md).

## Remaining risks by severity

| Severity | Risk | Mitigation today | Follow-up |
|---|---|---|---|
| High | Rules go stale or wrong (a provider changes dates or replacements) | `checked` date, `apifix rules` staleness warning after 14 days, manual re-check with curl | Scheduled source check with a fingerprint diff, opening a rules PR for human approval |
| Medium | The structure scanner is not a full parser. An exotic syntax could hide a parameter from a codemod | Strict preconditions, Python and JSON reparse, a bracket-balance check, REVIEW fallback | Optional tree-sitter backend for JS/TS |
| Medium | Ids built at runtime (env vars, config services, string building) are invisible | Documented in CAPABILITIES.md | Report `model=<variable>` call sites as "check manually" |
| Medium | A repo's own `.apifixignore` can hide findings from `check` on a fork PR | Documented in SECURITY.md | `respect-ignore: false` input for check mode |
| Medium | Action modes `pr`/`issue` not yet run end-to-end | Unit and self-tests | E2E on a sandbox repo before release |
| Low | Bedrock, Vertex and Gemini are not covered | Stated in README and CAPABILITIES | Add after the official pages are allowed in network settings |
| Low | The issue body is replaced on each run, so user edits are lost | Documented | Managed section between markers |
| Low | `undo` only covers the last run | Documented | Multiple journal entries |

## Follow-up plan (prioritized, with acceptance criteria)

| # | Item | Acceptance criteria |
|---|---|---|
| 1 | Pin action SHAs, E2E test of `pr` and `issue` on a sandbox repo | The PR contains only the changed files. A second run updates the same PR. If the user edits the branch, the next run does not lose those edits. The issue updates and then closes. |
| 2 | Triage the holdout disagreements | Each one is classified tool-bug, test-bug or policy. Tool bugs are fixed with a regression case. Policy calls go to Tal. |
| 3 | Baseline file plus ignore with reason and expiry | `apifix baseline` writes fingerprints. `check` fails only on new findings. An expired ignore fails with its reason. |
| 4 | Org policy file (approved and forbidden replacements, mapping of wrappers and Azure deployments) | Schema-validated. A forbidden replacement turns the fix into REVIEW. A mapped wrapper gets codemods. |
| 5 | Rules update flow | A weekly job diffs the official pages against the source fingerprint and opens a PR. Never auto-merged. |
| 6 | ~~Notebook cell codemods, and JSON inside shell strings~~ Done in cycle 3 (one-line cells, single-quoted JSON) | Multi-line cells next |
| 7 | More providers (Gemini, Azure retirement schedules, Bedrock) | Official sources only. Detection and fix capability stated separately. Corpus cases for each. |
| 8 | Packaging: `pip install apifix` / pipx, reproducible build, release checklist | A clean-VM quickstart test passes. Hashes are published. Rollback means re-tagging. |
