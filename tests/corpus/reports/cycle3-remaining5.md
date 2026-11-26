# The 5 corpus cases that still fail (cycle 3 analysis)

All 5 fail **safe**: apifix reports the finding as REVIEW and leaves the file unchanged. None of them
produces a wrong edit.

| Case | What it is | What apifix does | What the case wants |
|---|---|---|---|
| cfg-051 | `curl -d '{"model": "claude-sonnet-4-5", ..., "temperature": 0}'` in a GitHub workflow | REVIEW (the id is inside a shell string, so the codemod does not run) | rename and drop `temperature` inside the JSON body |
| cfg-143 | the same pattern in a shell script | REVIEW | the same |
| cfg-155 | two curl bodies in one file: one is fixable, one is not | both REVIEW | one AUTO-FIX, one REVIEW |
| cfg-107 | notebook cell: `client.messages.create(model=\"claude-sonnet-4-5\", ..., temperature=0.2)` inside a JSON string | REVIEW | rename and drop `temperature` inside the cell |
| cfg-108 | notebook cell: `responses.create(model=\"o3-pro\", ...)` | REVIEW | rename and add `reasoning={"mode": "pro"}` inside the cell |

## Root cause

It is one missing capability: codemods inside an embedded language. Two forms are involved:
- JSON inside a shell single-quoted string.
- Python inside a JSON string.

The detector finds the id. The codemod refuses to edit because the argument list it would edit is text
inside a string literal.

## Recommendation: fix (bounded, safe)

Add an embedded-code codemod:
1. When the id sits inside a string literal that contains a `model` key, take the literal's content.
   - Shell `'...'`: use the content as is. Single quotes can't hold escapes, so offsets map 1:1.
   - JSON string (notebook source): decode it.
2. Run the existing codemod on that content, with the inner language. That is `.json` for a curl body that
   parses as a JSON object, and `.py` for a notebook code cell.
3. Map the edits back:
   - Shell: shift the offsets. Refuse if the new text contains `'`.
   - JSON: re-encode the edited content. Apply only if re-encoding the original gives back the original
     literal byte for byte. Otherwise stay REVIEW.
4. The existing post-checks still apply: the outer file must still parse (.ipynb), or its brackets must not
   get worse.

Expected effect: all 5 pass. Every other case stays REVIEW as today.

Risk: low. Each step has a refusal path that falls back to today's behaviour.

Size: about 60 lines plus tests.

Timing: after the blind holdout is measured, so the measurement stays clean.

## Outcome

Fixed as recommended: `codemod.plan_embedded` decodes the string, plans the call with the inner language's
rules, maps the edits back and requires an exact round-trip plus a parse of the edited inner text. All 5 pass;
adv-115 (same pattern) was flipped from REVIEW to AUTO with a recorded reason. Corpus 1000/1000.
