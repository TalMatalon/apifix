# Security policy

## Reporting a vulnerability

Please report security issues privately through GitHub's "Report a vulnerability" button on this
repository (Security tab, private vulnerability reporting). Do not open a public issue. We aim to reply
within 3 working days and to ship a fix or a mitigation within 14 days for high-severity issues.

## Threat model

apifix scans repositories that may be hostile: a malicious contributor, a fork pull request in
`mode: check`, or a merged change that a later scheduled run picks up. The attacker controls file names,
file contents, symlinks and `.apifixignore`. They do not control the workflow file, the action inputs,
or apifix's own code and rules.

What apifix guarantees, with the tests that prove it (`tests/test_security.py`, `tests/test_security2.py`, `tests/test_lifecycle.py`; red-team reports in
`tests/corpus/SECURITY_REPORT*.md`):

| Area | Guarantee |
|---|---|
| Code execution | apifix never runs, imports, installs or builds anything from the scanned repo. The Action runs `python3 -I`, so a planted `json.py` or `sitecustomize.py` is not imported. Rules always come from the action's own directory. |
| Files | Symlinks are never followed, read or written. Only regular files are read (no FIFOs, devices). Size, file-count and depth limits. Writes go only to regular files whose real path is inside the scanned root, via a temp file and an atomic rename (a hardlink to a file outside is not modified). Read-only files are not written, also when running as root. `undo` restores only files apifix could have written (never `.git/` or skipped directories), and only entries whose own hash checks out. |
| Fixes | `scan` never writes. `fix` re-checks each file's hash and refuses files that changed since the scan. Python and JSON files must still parse after the edit; other files must not gain unbalanced brackets. Function definitions, destructuring defaults, spreads and nested pass-through arguments are never edited: those cases become REVIEW. |
| Output | File names and code lines are escaped before they reach annotations, logs, the job summary, the PR body or the issue: no workflow-command injection (`::`, `\r`, `\n`, `%`, `,`, `:`), the text report and `fix --diff` are wrapped in `::stop-commands::<random>`, annotation file names are cleaned of control and bidi characters, markdown is HTML-escaped (no mentions, links, images or table breaks), and common secret formats in code snippets are redacted. |
| Action | `pr` and `issue` modes refuse to run on `pull_request` / `pull_request_target` events. The fix PR contains only the files apifix changed: file names that git or the PR step would read as a pattern or a separator (`*?[]\`, a comma, edge spaces, a leading `:`) are refused, not fixed. Inputs are passed through environment variables, never interpolated into shell. Paths are passed after `--`. |
| Performance | Linear in file size: no quadratic behaviour on many ids per line, many calls per file, many `model` keys in one object, long Azure-like words, unclosed JS regex literals, or large `.apifixignore` files on deep trees. |

## Known limitations

- A repository's own `.apifixignore` and `apifix: ignore` comments can hide findings from `mode: check` on
  a fork PR. Review changes to `.apifixignore` like any other change.
- Third-party actions are pinned to full commit SHAs (`peter-evans/create-pull-request` v7.0.11,
  `actions/checkout` v4.4.0, `actions/setup-python` v5.6.0). Update them deliberately, re-checking the SHA.
- apifix matches model ids in text. It does not resolve values computed at runtime (environment variables,
  config services, string building); those call sites are not reported.

## Data

apifix sends nothing anywhere. It has no telemetry. The Action talks only to the GitHub API, with the
token you give it, to open the pull request or update the issue.
