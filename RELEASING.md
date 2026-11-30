# Releasing apifix

## First public release (v1.0.0)

Steps marked **Tal** need the repository owner in the GitHub web UI. The rest Claude can do.

1. **Tal**: Settings > Actions > General > Workflow permissions: turn on "Allow GitHub Actions to create and
   approve pull requests". `mode: pr` needs it (every user needs it too; the README says so).
2. Run the end-to-end test (`.github/workflows/e2e.yml`: "Run workflow", or a commit with `[e2e]`). It must be
   green: one PR with only the changed files, the same PR updated on a second run, the issue opened, updated
   and closed. It cleans up after itself.
3. Merge PR #1 into `main` (Tal, or Claude with Tal's go-ahead).
4. On `main`: change the examples and README from `TalMatalon/apifix@main` to `TalMatalon/apifix@v1`, set the
   README status line to the release, and move the CHANGELOG entry from "unreleased" to the date.
5. Tag `v1.0.0` and move the major tag `v1` to the same commit (`git tag -f v1 && git push -f origin v1`).
6. **Tal**: Settings > General > Danger Zone > Change visibility > Public.
   Before step 7: two-factor authentication must be on for the account (Settings > Password and
   authentication); GitHub requires it to publish to the Marketplace.
7. **Tal**: Releases > Draft a new release > tag `v1.0.0`, tick "Publish this Action to the GitHub
   Marketplace", pick the categories (suggested: Code quality, Utilities), accept the Marketplace developer
   agreement if asked (one time, needs 2FA), and publish. GitHub checks that `action.yml` has a unique
   `name`, a `description` and `branding`; if it says the name is taken, shorten it (e.g. "apifix").
8. Check the Marketplace page, then run `examples/apifix-check.yml` from a second repo against `@v1`.

Rollback: unpublish the release from the Marketplace (Edit release), or move `v1` back to the previous tag.

## Every later release

- Re-check the rule sources (`apifix rules`), bump `checked` dates, run the tests and the corpus gate.
- Write a fresh blind holdout set first; report its first-run score (docs/HOLDOUT_BASELINE.md).
- Run the e2e workflow. Tag `vX.Y.Z`, move `v1`, publish the release.
- Third-party actions are pinned to commit SHAs. To update one, look up the tag's SHA
  (`git ls-remote https://github.com/<owner>/<repo> refs/tags/<tag>`) and change the pin and its comment.
