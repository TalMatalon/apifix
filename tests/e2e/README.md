# End-to-end test of the Action (`pr` and `issue` modes)

`.github/workflows/e2e.yml` runs the real Action against `tests/e2e/fixture/` inside this repository and
checks what it does on GitHub, then cleans up after itself (closes the PR and the issue, deletes the branch).

Run it with "Run workflow" on the e2e workflow, or by pushing a commit whose message contains `[e2e]`.

What it checks (the acceptance criteria in docs/RELEASE_READINESS.md):
1. `pr` mode opens one PR that contains only the files apifix changed (`app.py`, `config.json`), not
   `NOTES.md` (review only), `other.py`, or an untracked credentials-like file in the workspace.
2. The fixed `app.py` uses the new model and no longer sends `temperature`.
3. A second run updates the same PR instead of opening another one.
4. Edits a person pushed to the fix branch: reported (not enforced). `create-pull-request` rebuilds the branch
   from the base on each run, so such edits are expected to be replaced.
5. `issue` mode opens one countdown issue, updates it on the next run, and closes it once nothing is left.

The repository setting "Allow GitHub Actions to create and approve pull requests" (Settings > Actions >
General) must be on for `pr` mode, here and in every repository that uses it.
