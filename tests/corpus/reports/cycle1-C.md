# Cycle 1, analyst C: adversarial.jsonl failures (30 cases)

Source: /tmp/claude-0/fail-C.json. Run: `python3 tests/run_corpus.py tests/corpus/adversarial.jsonl`.
Classes: TOOL_BUG (the tool is wrong given the spec), TEST_BUG (the expectation is wrong), POLICY (the spec is silent; a decision is given).

## Summary

| # | Group (root cause) | Class | Cases | Recommendation |
|---|---|---|---|---|
| G1 | `item_key` does not skip leading comments, so a key after a `#`/`//` comment is not found | TOOL_BUG | adv-100, adv-129, adv-144 | Skip ws+comments before the key; remove a dropped item's whole line, trailing comment included |
| G2 | The drop planner makes overlapping edits for adjacent dropped items and leaves the next item's leading space when item 0 is dropped | TOOL_BUG | adv-136, adv-137, adv-138 | Plan drops as one pass over kept/dropped items and merge the ranges |
| G3 | JS regex literal throws off bracket pairing, so the codemod is silently partial | TOOL_BUG | adv-133 | Lex regex literals; when brackets mismatch, refuse the codemod (REVIEW) |
| G4 | JS shorthand property `temperature` is not seen as a key | TOOL_BUG | adv-139 | In `{}` lists in JS/TS, a bare-identifier item has that identifier as its key |
| G5 | A spread (`**{...}` / `**kw` / `...x`) carries params the codemod cannot remove | TOOL_BUG | adv-123 | Spread item matching review_if (or an opaque spread plus review_if in the file): codemod is None, so REVIEW |
| G6 | Callee not found through `(**{` | TOOL_BUG | adv-198 | `callee_before`: skip `**` / `...` between `(` and `{` |
| G7 | Function definitions and destructuring defaults are treated as calls | TOOL_BUG | adv-158, adv-159 | `def`/`function`/`=>` lists are not calls; `=` is a key separator only in Python `(` lists |
| G8 | Callee check uses a bare string `endswith` | TOOL_BUG | adv-187 | Match `callee == c or callee.endswith("." + c)` |
| G9 | `add_params` insertion style: spacing around `=`/`:`, and where the comma goes when model is the last item | TOOL_BUG (188, 192) / POLICY (189) | adv-188, adv-189, adv-192 | Copy the model item's separator spacing; insert after the item's content, before trailing ws. 189: accept the compact form (cosmetic, low priority) |
| G10 | `review_if` is case-sensitive and misses camelCase | POLICY | adv-153, adv-154, adv-156 | Accept the tests: use a case-insensitive `\b(temperature|top_?p|top_?k)\b`; also refuse the codemod when a kept key matches it |
| G11 | Ids next to string escapes (`\n`, `\t`) | POLICY | adv-015, adv-016 | Accept the tests: treat `\` + [ntr0] as a boundary when the backslash run is odd |
| G12 | `o3` used as an identifier or SQL column | POLICY | adv-041, adv-042 | Accept the tests (no finding): in code/SQL, an identifier-shaped id must be inside a string literal |
| G13 | A segment inside an `ft:` id is matched again | TOOL_BUG | adv-082 | Claim the whole `ft:...` span; only its base is a finding |
| G14 | Azure deployment names | POLICY | adv-071, adv-072 | Accept the tests: REVIEW for `/deployments/<id>` and `deployment`/`azure_deployment`/`deployment_name`/`*_DEPLOYMENT` keys |
| G15 | `apifix: ignore` scope (codemod edits an ignored line; lone CR) | POLICY | adv-101, adv-058 | 101: accept (REVIEW when an edit touches an ignored line). 058: accept, low priority (treat a lone `\r` as a line break for ignore) |
| G16 | Endpoint without its leading slash | POLICY | adv-093 | Accept: allow `v1/prompts` (etc.) when it starts a string literal; still REVIEW |
| G17 | Codemod inside JSON-escaped notebook source | POLICY / TEST_BUG | adv-115 | Keep the current REVIEW; change the expectation to `[["claude-sonnet-4-5", false]]`, file unchanged. A notebook-aware codemod is a later feature |

Totals: TOOL_BUG 19 (G1-G8, G13, adv-188, adv-192), POLICY 10 (adv-189, G10-G12, G14-G16), POLICY with a corrected expectation 1 (adv-115).
Most urgent (the output is broken or semantically wrong today): G2, G3, G5, G7, G12, G13, G14, adv-101. In each of them the tool AUTO-FIXes and the result breaks the code.

## Details

### G1: comments before a key (adv-100, adv-129, adv-144)
`KEY_RE.match(text, span[0])` starts at the item start, and in a multi-line call that start can be a comment.
Checked: in adv-100 the model item is `  # apifix: ignore\n    model=...`, so its key is None and the model arg is not seen. In adv-129/144 the temperature item starts with the comment left over from the previous line, so its key is None and the param is not dropped. The result is AUTO-FIX with temperature still there, which breaks the call (129/144).
Fix: add `skip_trivia(text, pos, end, ext)`, which jumps over whitespace, `#...\n` (hash-comment ext), `//...\n` and `/*...*/`, and match KEY_RE from there. Return `key_start` as well.
For removal, delete from the start of the key's line (when only whitespace precedes the key on that line) through the item's comma and any same-line trailing comment and its `\n`. The trailing comment is lexically in the next item's span, so the removal range must end at the newline, not at the comma. Leave comments on other lines (e.g. `# creative setting below`) in place, as adv-129 expects.

### G2: drop planner (adv-136, adv-137, adv-138)
Removing a middle item uses `(s, e+1)` and removing the last item uses `(prev_end, e)`. When the previous item is also dropped, the two ranges overlap at its comma, `apply_fixes` drops one of them, and a param survives (`top_p=p` left in 136/137). Dropping item 0 keeps item 1's leading space (`( model=`).
Fix: mark the dropped indices, then emit ranges over runs of dropped items. For a run followed by a kept item, remove `[run_start, start_of_next_kept_content)`, keeping the next item's leading whitespace only when it holds a newline. For a trailing run, remove `[end_of_last_kept_content, end_of_last_dropped_content)`. If every item is dropped, leave `()`. Merge into non-overlapping edits. Add an assertion in apply_fixes: overlapping edits inside one finding are a planner bug, so refuse the finding and do not skip silently.

### G3: regex literal (adv-133)
`structure()` reads `/[)}]/` as brackets, so `pairs` is wrong: the `{` list closes at `]`, and `top_k` falls outside the list. The id is renamed and `top_k: 5` is kept, which is a silent half-fix.
Fix: (1) Add safety: record each opener's type and flag any mismatch (`)` closing `[`, a closer on an empty stack, a stack left non-empty at EOF). When the flag is set, `plan_codemod` returns None ("could not parse the call safely"), so drop codemods go to REVIEW via review_if. (2) Then, for JS/TS ext, lex a regex literal when `/` follows start, or `(,=:[!&|?{};` plus whitespace, or the keywords `return`/`typeof`. Read up to an unescaped `/` outside `[...]`. With (2), the test's AUTO-FIX expectation passes.

### G4: shorthand property (adv-139)
Fix: in a `{` list in a JS-family ext, an item whose trimmed content (after trivia) is exactly `[A-Za-z_$][\w$]*` gets that identifier as its key, with sep `"shorthand"`. Do not apply this to `(` lists: a positional arg is not a key.

### G5: spreads (adv-123)
`**{"temperature": 0}` has no key, so the rename goes ahead and the new model rejects temperature.
Fix: for each item whose content starts with `**` or `...`, if `review_if` matches the item text, or the spread is not a literal (`**kw`) and `review_if` matches the file, return None with the reason "params passed via a spread". The existing `review_if` branch then gives REVIEW.

### G6: `(**{...})` callee (adv-198)
`callee_before` requires `(` right before `{`. Fix: after skipping whitespace, also skip `**` (py) / `...` (js), then require `(`. The quoted-key branch already renders `"reasoning": {"mode": "pro"}`.

### G7: definitions are not calls (adv-158, adv-159)
158: `def run(model=..., temperature=0.2)` lost a parameter, which breaks every caller that passes it. 159: a destructuring default `{ model = "...", temperature = 0 }` lost `temperature`.
Fix: (a) if the text before the callee name matches `\b(def|async def|function)\s+$`, or `function\s*$`, or the `)` is followed by `\s*=>` or `\s*:` (py def annotations), return None ("function definition, not a call"). (b) Accept the `=` separator only for `(` lists in Python-family ext (.py/.ipynb). In `{` lists only `:` counts. Both cases then fall to REVIEW, because the file sets temperature, which matches the tests.

### G8: callee suffix (adv-187)
`"my_responses.create".endswith("responses.create")` is True. Fix: `callee == c or callee.endswith("." + c)`. The finding is then REVIEW (required codemod), as expected.

### G9: insertion style (adv-188, adv-189, adv-192)
- 188 (TOOL_BUG; the spec says "same spacing style"): KEY_RE should capture the whitespace around the separator, `(\s*)(=|:)(\s*)`, and reuse it: `reasoning = {...}`.
- 192 (TOOL_BUG): when model is the last item, the span includes `\n` before `)`, and the comma lands on its own line. Insert at `e - len(trailing_ws)`: `"," + lead + new_item`, with lead = the model item's leading ws (`\n    `). No trailing comma is added after reasoning, which matches the source style.
- 189 (POLICY): the source is compact (`{model:"o3-pro",input:x}`). Recommendation: accept the test. When the model separator has no space after it and the next item's lead is empty, render compactly: `reasoning:{mode:"pro"}` with no space after the comma, and do not replace an empty lead with `" "`. The current output is valid code, so this is low priority.

### G10: review_if case (adv-153, adv-154, adv-156)
POLICY. Recommendation: accept all three as REVIEW. `TEMPERATURE=`, `topP` (AI SDK) and Go `Temperature:` all set params the new model rejects. A false REVIEW (e.g. a "Temperature sensor" comment) costs little; a false AUTO-FIX breaks the call.
Fix: compile review_if with `re.I`, or change the rules to `"(?i)\\b(temperature|top_?p|top_?k)\\b"`. (This is a rules change, so it should be proposed to the owner and not made by an analyst.)
Also, in plan_codemod, after the drops, refuse (return None) when any kept item's key matches review_if case-insensitively (e.g. `topP` in a direct `{ model: ... }` literal). Otherwise the codemod reports success and leaves `topP`.

### G11: escapes (adv-015, adv-016)
POLICY. Recommendation: accept. Inside a string, `\n`/`\t` is a separator, and a careful engineer would expect the finding.
Fix: in `LEFT`, add an alternative: the id may follow `\` + one of `n t r 0` when the backslash run before it has odd length. Use a post-match check, because a lookbehind can't count. `"\\ngpt-5"` (escaped backslash followed by a literal `ngpt-5`) must still not match. RIGHT already accepts `\`.

### G12: `o3` as an identifier (adv-041, adv-042)
POLICY. Recommendation: accept (no finding). Renaming produces invalid code (`gpt-6.1-sol = 5`, `SELECT gpt-6.1-sol`).
Fix: for ids that are valid identifiers (`^[A-Za-z_]\w*$`, currently only `o3`), in code/SQL ext, match only inside a string literal or a comment. Use the `structure()` lexer's string spans, reporting a comment hit as REVIEW. In config ext (.env/.yaml/.toml/.ini), still allow an unquoted value after `=`/`:` (`MODEL=o3`, `model: o3`). Ids containing `-` or `.` can't be identifiers, so they are not affected.

### G13: ft: suffix (adv-082)
TOOL_BUG: the spec says an `ft:<base>:org::id` is one finding of `<base>`. The current output also rewrites `o3` inside the id, which corrupts it.
Fix: before rule matching on a line, find `ft:[\w.\-]+(?::[\w.\-]*)+` spans and add the part after the base to `taken`.

### G14: Azure deployments (adv-071, adv-072)
POLICY. Recommendation: accept (finding, REVIEW, unchanged). Deployment names are user-chosen, and renaming them points at a deployment that doesn't exist.
Fix: add the review reason "Azure deployment name (user-chosen)" when the text just before the match matches `/deployments/$`, or the enclosing item key or assignment key matches `(?i)(azure_)?deployment(_?name|_?id)?$|_DEPLOYMENT(_NAME)?$`. Also consider `*.openai.azure.com` anywhere on the line.

### G15: ignore scope (adv-101, adv-058)
- 101 (POLICY; accept REVIEW): the codemod removed an item on an ignored line and moved the `# apifix: ignore` comment onto the model line, which changed what is ignored. Fix: in plan_codemod, if any planned edit range intersects a line that matches INLINE_IGNORE (other than the model line itself), return None ("a parameter to change is on an apifix: ignore line"). The G1 line-wise removal also stops comments from migrating.
- 058 (POLICY; accept, low priority): Python and editors treat a lone `\r` as a line break, so the ignore should cover only its own segment. Fix: in scan, for the ignore check, split each `\n` line further on `\r(?!$)` and skip only the segment that contains the ignore. Line numbers stay `\n`-based.

### G16: endpoint without a slash (adv-093)
POLICY. Recommendation: accept. Endpoint findings are always REVIEW, so a false positive costs little.
Fix: for endpoint rules starting with `/`, also match the form without the slash when it directly follows a quote: `(?<=["'`])v1/prompts(?![\w\-])`. Report `found` as the rule's `old` (`/v1/prompts`).

### G17: notebook-escaped codemod (adv-115)
POLICY, with a TEST_BUG correction. The call sits inside a JSON string with `\"` quotes. Editing it needs notebook parsing (load the JSON, run the Python codemod per joined cell source, re-serialize while preserving formatting). That is too much for this cycle, and the current REVIEW is safe and honest.
Corrected expectation: `expect_findings: [{"found": "claude-sonnet-4-5", "auto_fixable": false}]`, `expected` omitted (unchanged). Add notebook-aware codemods to the backlog. When they land, restore the original expectation.

## Lessons to append (proposed)
- Lexing gaps (comments before keys, regex literals, spreads, shorthand) caused silent partial codemods. Rule: if the call can't be lexed exactly, give REVIEW. Check bracket types, and refuse whenever a param that review_if matches survives the planned edits.
- Plan drop edits as ranges over kept/dropped items, never per item, because adjacent drops overlap.
- A `(...)` list is not necessarily a call: exclude definitions, arrow params and destructuring.
- Identifier-shaped ids (`o3`) match only inside strings in code files.
