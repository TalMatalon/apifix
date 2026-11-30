# Real-world scan (2026-12-01)

The test corpus is mostly application code. To see what apifix does on code it was not tuned on, we made a shallow
clone of 14 large open-source AI projects (default branch, 2026-12-01) and ran
`apifix scan --before 2026-12-11` on each.

| Repo (commit) | Findings | AUTO-FIX in 1.0.0 | AUTO-FIX in 1.0.1 |
|---|---:|---:|---:|
| openai/openai-python (17a5c47) | 904 | 732 | 52 |
| pydantic/pydantic-ai (623d9b6) | 2295 | 1659 | 741 |
| BerriAI/litellm (67954434) | 3830 | 2581 | 2047 |
| crewAIInc/crewAI (02b55fe) | 2324 | 182 | 87 |
| Aider-AI/aider (5dc9490) | 373 | 127 | 2 |
| openai/openai-cookbook (dfd760b) | 312 | 210 | 210 |
| langchain-ai/langchain (1b7450c) | 286 | 190 | 179 |
| Significant-Gravitas/AutoGPT (0a0e011) | 367 | 121 | 104 |
| stanfordnlp/dspy (bba9445) | 157 | 121 | 121 |
| mem0ai/mem0 (cae3d8c) | 222 | 71 | 68 |
| openai/openai-agents-python (d1251ce) | 104 | 69 | 61 |
| run-llama/llama_index (0dd6c7b) | 80 | 33 | 26 |
| browser-use/browser-use (211fd14) | 19 | 12 | 12 |
| microsoft/autogen (8390985) | 33 | 8 | 6 |

## What 1.0.0 got wrong

Libraries list the models they support, and 1.0.0 renamed those entries:
- `Literal[...]` lists in openai-python (`"gpt-5"` became `"gpt-6.1-sol"`, dropping the old name and duplicating the
  new one)
- aider's `model-settings.yml` (the new model would inherit the old model's settings)
- pricing and capability tables keyed by model id
- docstrings that describe several models
- recorded API responses (`"model": "claude-sonnet-4-5"` in a response body says which model answered)

1.0.1 reports these as REVIEW (see CHANGELOG).

## What remains

- **Tests in libraries.** Most remaining AUTO-FIX hits in litellm, pydantic-ai and dspy are in `tests/`. A library
  tests old model names on purpose. An application usually wants them renamed. Libraries can add `tests` and
  `*/tests` to `.apifixignore`.
- **Example code in docstrings** (`Agent('openai:gpt-5')`) is still renamed. Users copy these examples, so the
  new id is usually what the maintainer wants.

## Real breakage found

These are defaults that fail on the shutdown date. They are not catalogs:
- **mem0:** the default LLM is `gpt-5-mini` (`mem0/llms/openai.py:40`, `mem0-ts/src/oss/src/config/defaults.ts:25`,
  `server/main.py:117`).
- **LangChain:** `langchain_anthropic/llms.py:31` defaults to `claude-sonnet-4-5`, and
  `agents/middleware/tool_emulator.py:24` defaults to `claude-sonnet-4-5-20250929`. Both were shut down on
  2026-11-30.
