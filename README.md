# apifix (working name)

Finds code that will break when OpenAI retires models and endpoints, and rewrites the safe cases.

- Data: `rules/*.json`, copied from the official OpenAI and Anthropic deprecation tables (checked 2026-11-17). Nearest dates: 30 Nov (`/v1/prompts`), 1 Dec (image models), **11 Dec (gpt-5 family, o3, o3-pro)**, 14 Jan 2027 (gpt-4o / gpt-4.1 snapshots).
- Matching is exact-token: `gpt-5` never matches `gpt-5.1` or `gpt-5-mini`. Replacement chains are followed to a model that is not itself retiring.
- `AUTO-FIX` = plain name swap. `REVIEW` = needs a human (different API surface, extra params like `reasoning.mode: pro`, or the hit is in docs).

```
python3 apifix.py scan <repo>                 # report, exit code 1 if anything breaks (CI-friendly)
python3 apifix.py scan <repo> --before 2026-12-11 --json
python3 apifix.py fix  <repo>                 # rewrite AUTO-FIX items in place
```

Status 2026-11-17: CLI prototype, tested on a sample repo. Next: GitHub Action / App that opens a PR, then Anthropic + Stripe data, then a public launch before 11 Dec (only with Tal's approval).

## GitHub Action

`action.yml` lets any repo run this weekly and get a pull request with the safe fixes (`mode: pr`), or fail CI when something will break (`mode: check`). Example workflow: `examples/apifix.yml`. Lives at github.com/TalMatalon/apifix (private for now).
