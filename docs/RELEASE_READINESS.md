# Release readiness (v0.3.0, 2026-11-26)

## Recommendation

**Ready for a private beta on a few friendly repos now. Not yet ready for a public Marketplace launch.**

Reasons it is ready for a beta:
- No known dangerous fix remains. On the 1,000-case corpus, every file apifix changed matched the expected
  output (544 of 544). The property and fuzz tests show that Python and JSON files never stop parsing.
- An independent holdout (200 cases by agents that never saw the code) scored 183/200 on first run and found
  4 dangerous fixes the tuned corpus had missed. All 4 are fixed, and each has a test that fails on the old
  code. It now scores 195/200. The 5 left are policy disagreements, not bugs.
- Every safety guard has a test, and the key guards have mutation checks: switching the guard off makes
  the test fail.
- All 18 red-team findings are fixed and have regression tests.
- When in doubt it falls back to REVIEW and says why. It doesn't guess.

The honest accuracy number is the first holdout run, 91.5%, not the 99.5% corpus score: the corpus was tuned
against. A fresh holdout should be written before each release.

What blocks a public launch (each one is a decision for Tal, or a one-time step):
1. Pin `peter-evans/create-pull-request` to a commit SHA. This needs a lookup on GitHub, which this
   environment can't reach.
2. Run the Action end-to-end (`pr` and `issue` modes) on a real test repo. So far only `report` mode
   runs in CI.
3. Choose a license (MIT or Apache-2.0), make the repo public, tag v0.3.0. All are Tal's decisions.
4. A fresh holdout run (the current one has been tuned against) with zero dangerous fixes.
5. Tal's review of the 44 policy decisions marked `decided` in the corpus (list in docs/POLICY_DECISIONS.md).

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
| 6 | Notebook cell codemods, and JSON inside shell strings | cfg-051/107/108/143/155 pass. Re-encoded output is byte-identical except for the edit. |
| 7 | More providers (Gemini, Azure retirement schedules, Bedrock) | Official sources only. Detection and fix capability stated separately. Corpus cases for each. |
| 8 | Packaging: `pip install apifix` / pipx, reproducible build, release checklist | A clean-VM quickstart test passes. Hashes are published. Rollback means re-tagging. |
