# apifix

**Your code calls `gpt-5`, `o3` or `claude-sonnet-4-5`. Those models are being switched off (GPT-5 and o3 already were, on 11 December 2026). apifix finds every call site and opens a pull request with the fix.**

On **11 December 2026** OpenAI retired the original GPT-5 family and o3, and requests to them now fail. apifix moves them to OpenAI's listed replacement, `gpt-6.2-sol`, and its note points to `gpt-6.3-astra` (the new flagship, about 4x the price) if you need more. apifix scans a repo for exact model ids and endpoints that are on the providers' official retirement lists, rewrites the safe ones, and flags the rest for a person.

```
$ python3 apifix.py scan .
3 call sites will break (2 AUTO-FIX, 1 REVIEW). Data checked 2026-11-26, rules 19aa667d8682.

[2026-12-11, 15d] config/models.yaml:3  gpt-5-mini -> gpt-6.1-terra  [AUTO-FIX]
    summarizer: gpt-5-mini
[2026-12-11, 15d] src/agent.py:12  gpt-5 -> gpt-6.2-sol  [AUTO-FIX]
    resp = client.responses.create(model="gpt-5", input=prompt)
[2026-12-11, 15d] src/research.py:40  o3-pro -> gpt-6.2-sol  [REVIEW]
    model = "o3-pro"
    why review: the model id is not passed directly as a call argument
    note: The replacement needs reasoning.mode: pro in the Responses API. gpt-6.3-astra (OpenAI's flagship, about 4x the price) is a stronger option if you need it; apifix uses the listed replacement.
```

## Upcoming retirements covered

| Shutdown | Provider | What | Replacement |
|---|---|---|---|
| 2026-11-30 | Anthropic | `claude-sonnet-4-5`, `claude-sonnet-4-5-20250929` | `claude-sonnet-5-5` |
| 2026-11-30 | OpenAI | `/v1/prompts` endpoint | none (move prompts into code) |
| 2026-11-30 | OpenAI | `/v1/evals` becomes read-only | Promptfoo (review) |
| 2026-12-01 | OpenAI | `gpt-image-1-mini`, `gpt-image-1.5`, `chatgpt-image-latest` | `gpt-image-2.6-flare` |
| **2026-12-11** | OpenAI | `gpt-5`, `o3` (+ dated snapshots) | `gpt-6.2-sol` (or `gpt-6.3-astra`, your choice) |
| **2026-12-11** | OpenAI | `gpt-5-mini` | `gpt-6.1-terra` |
| **2026-12-11** | OpenAI | `gpt-5-nano` | `gpt-6-luna` |
| **2026-12-11** | OpenAI | `gpt-5-pro`, `o3-pro` | `gpt-6.2-sol` with `reasoning.mode: pro` (review) |
| 2027-01-06 | OpenAI | `tts-1`, `tts-1-hd`, `gpt-4o-mini-tts` | `gpt-realtime-2.1-mini` (review) |
| 2027-01-14 | OpenAI | `gpt-4o`, `gpt-4o-mini`, `gpt-4.1`, `gpt-4.1-mini` (+ dated snapshots) | `gpt-6-luna` |
| 2027-01-20 | OpenAI | `gpt-realtime`, `gpt-audio` families | `gpt-realtime-2.1`, `gpt-audio-1.5` |
| 2027-01-22 | Anthropic | `claude-opus-4-5`, `claude-opus-4-5-20251101` | `claude-opus-5-5` |
| 2027-02-01 | OpenAI | `gpt-5.5-cyber-preview` | none (review) |
| 2027-02-10 | OpenAI | `gpt-image-2` | `gpt-image-2.6-flare` |
| 2027-02-26 | OpenAI | `whisper-1`, `gpt-4o-transcribe` family, `/v1/audio/translations` | `gpt-transcribe` |
| 2027-04-01 | OpenAI | `gpt-5.1`, `gpt-5.3-codex`, `gpt-5.4-nano` | `gpt-6.2-sol`, `gpt-6-luna` |
| 2027-06-01 | OpenAI | `gpt-realtime-2`, `gpt-live-1` | `gpt-realtime-2.1`, `gpt-live-1.1` |

Full data with sources and check dates: [`rules/openai.json`](rules/openai.json), [`rules/anthropic.json`](rules/anthropic.json).

## Use it in GitHub Actions

Weekly pull request with the safe fixes (copy [`examples/apifix.yml`](examples/apifix.yml) to `.github/workflows/`):

```yaml
permissions: {contents: write, pull-requests: write}
jobs:
  apifix:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: TalMatalon/apifix@v1
        with: {mode: pr}
```

Block pull requests that add a retiring id: [`examples/apifix-check.yml`](examples/apifix-check.yml) (`mode: check`).

| Input | Default | Meaning |
|---|---|---|
| `mode` | `pr` | `pr` opens a fix PR, `check` fails the job when anything will break, `report` only annotates |
| `before` | empty | only shutdowns on or before this date, e.g. `2026-12-11` |
| `path` | `.` | directory to scan |
| `token` | `github.token` | token used to open the PR |

Outputs: `findings`, `auto_fixable`, `pull-request-url`. Every finding is also shown as an inline annotation on the file, and as a table in the job summary. For `mode: pr`, allow Actions to create pull requests in the repo settings (Settings, Actions, General, Workflow permissions). Each run rebuilds the fix branch from your base branch, so merge or close the PR rather than pushing your own edits to it.

## Use it from the command line

Python 3.10+, no dependencies, nothing to install.

```
python3 apifix.py scan <repo>                       # report; never writes
python3 apifix.py scan <repo> --before 2026-12-11   # only the nearest deadline
python3 apifix.py scan <repo> --format json         # or: markdown, github (Actions annotations)
python3 apifix.py fix  <repo> --dry-run --diff      # show the exact change, write nothing
python3 apifix.py fix  <repo>                       # apply the AUTO-FIX items
python3 apifix.py undo <repo>                       # restore what the last fix wrote
python3 apifix.py rules                             # data sources, check dates, staleness
```

Exit codes: `0` nothing will break, `1` findings, `2` error (nothing written), `3` no findings but some files
could not be scanned (the result is incomplete; the report lists them).

`fix` re-checks every file before writing (it refuses files edited since the scan), checks that Python and
JSON still parse, writes each file atomically, keeps permissions, BOM and line endings, and records a journal
in `.git/` for `undo`. A file that fails is left untouched and listed; the others are still written.
Running `fix` twice changes nothing the second time. See the [demo](docs/DEMO.md).

The JSON output is versioned (`schema_version: 1`): tool and rules version, a summary, every finding
(with `rule_id`, `urgency`, `confidence`, `usage`, `review_reason`, `fingerprint`), and every skipped file.

## What it changes and what it doesn't

- **Exact tokens only.** `gpt-5` never matches `gpt-5.1`, `gpt-5-mini` or `gpt-5-search-api`. Prefixes like `openai/gpt-5` (LiteLLM, OpenRouter) are matched.
- **Replacement chains are followed**, so you never get moved to a model that is itself retiring soon.
- **AUTO-FIX** is a plain name swap where the provider names a drop-in replacement.
- **REVIEW** is left alone and needs a person: a different API surface (TTS to realtime), extra parameters (`reasoning.mode: pro`), no replacement (`/v1/prompts`), or any hit in docs (`.md`, `.txt`, `.rst`).
- **Claude 4.5 to 5.5:** newer Claude models reject non-default `temperature`, `top_p` and `top_k`. apifix removes them from the same call. When it can't do that safely (spreads like `**kwargs`, `extra_body`, setter methods, a model id that isn't a direct `model=` argument in a file that sets them), the item is REVIEW.
- **o3-pro / gpt-5-pro:** apifix adds `reasoning={"mode": "pro"}` in `responses.create/stream/parse`. Anywhere else, or if `reasoning` may already be set, it is REVIEW. apifix never overrides a setting you made.
- **Azure OpenAI:** names there are usually your deployment names, so they are REVIEW.
- **Fine-tuned models** (`ft:gpt-4.1-mini-...:org::id`) shut down with their base model. They are reported as REVIEW, because they have to be retrained, not renamed.
- **Not matched:** Amazon Bedrock (`anthropic.claude-...`) and Google Vertex AI (`claude-...@20250929`) ids. Those platforms run their own retirement schedules.
- **Ignore things:** add `apifix: ignore` on a line, or list paths/globs in a `.apifixignore` file at the repo root.

Always run your tests on the fix PR before merging. A model swap can change output quality, latency and price.

## Development

```
python3 -m unittest discover -s tests -v   # unit, security, lifecycle, property and fuzz tests
python3 tests/run_corpus.py                 # 1000-case corpus
python3 tests/metrics.py                    # precision/recall, dangerous fixes, speed -> docs/METRICS.md
```

To add or update a retirement, edit `rules/<provider>.json`, bump its `checked` date, and add a test. The rules tests check that every replacement chain ends on a model that is not itself retiring.

## More

- [What apifix can and can't do](docs/CAPABILITIES.md)
- [Metrics: accuracy and speed](docs/METRICS.md)
- [Security policy and threat model](SECURITY.md)
- [Changelog](CHANGELOG.md)

## Status

v1.0.2. In a library that lists many models on purpose, its tests still mention old ids: add `tests` and `*/tests` to `.apifixignore` if you don't want them in the PR. Pin `TalMatalon/apifix@v1` (moves with 1.x fixes) or a full commit SHA.

## License

MIT. See [LICENSE](LICENSE).
