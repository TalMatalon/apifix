# Cycle 1 analysis, batch A (25 failing cases from python.jsonl and js.jsonl)

## Summary

| # | Group | Class | Cases | Recommendation |
|---|---|---|---|---|
| G1 | Insert after a model that is the last item: comma/insert lands after the trailing newline or space | TOOL_BUG | js-011, js-013, py-079 | Insert at the trimmed end of the model item (`plan_codemod`, add_params last-item branch) |
| G2 | Spacing style of the inserted `reasoning` | TOOL_BUG / POLICY | js-018, py-087, js-144 (expectation kept); py-090 (change the expectation) | Copy the spacing around the separator and the compactness; put it inline when the next item is on the same line, on a new line when the next item is on a new line |
| G3 | Inserting after a model line with a trailing comment moves the comment | TOOL_BUG | py-089 | A new-line insert goes after the same-line comment |
| G4 | Removing a param: whitespace, line structure and trailing comments are handled wrong | TOOL_BUG | py-046, py-051, py-065, js-069 | Delete from the item's content start to the next item's content start, including the same-line comment |
| G5 | Several dropped params at the end of the list: overlapping edits, `top_p` survives | TOOL_BUG | py-195 | Merge adjacent dropped items into runs before making edits |
| G6 | JS shorthand property `temperature,` is not seen as a key | TOOL_BUG | js-057 | `item_key`: treat a bare identifier item as shorthand key |
| G7 | Sampling params come in indirectly (`**params`, `extra_body`) | POLICY | py-061, py-198 | REVIEW (keep the expectation): a rename alone still sends temperature/top_k, so the call fails |
| G8 | Model value is an expression (`??`, `x if c else y`), not a plain literal | POLICY | js-024, js-075, py-190 | REVIEW for the codemod rules (keep the expectation): the codemod would also apply to the other branch |
| G9 | A bare identifier `o3` is matched and renamed into broken code | TOOL_BUG | js-096, py-177 | Ids shaped like identifiers must be inside a string, or be a config value |
| G10 | Id at the end of a URL path (`/docs/models/gpt-5`) | POLICY | py-108 | REVIEW (keep the expectation): a rewritten URL can be a dead link |
| G11 | Azure OpenAI: `model=` / `deployment` is a deployment name the user chose | POLICY | py-122, py-191 | REVIEW (keep the expectation) when the file has Azure markers |
| G12 | `apifix:ignore` without the space | POLICY -> TEST_BUG | py-181 | Keep the tool's behavior (the no-space form is honored); change the expectation to no findings, file unchanged |

Totals: TOOL_BUG 15 (G1, G3–G6, G9 and three G2 cases), POLICY with expectation kept 9 (G7, G8, G10, G11), expectation to change 2 (py-090, py-181).

---

## G1. Last-item insertion (TOOL_BUG): js-011, js-013, py-079
`plan_codemod`, add_params, branch `else:` (model is the last item): it inserts at `e`, the end of the item span.
That span includes the whitespace before `)`/`}` (`"\n"` in the multi-line form, `" "` in js-013), so the output
is `"gpt-6.1-sol"\n,\n  reasoning...})` or `"gpt-6.1-sol" , reasoning`.
**Fix:** `trail = re.search(r"\s*$", text[s:e]).group(0)` and insert at `e - len(trail)`. Multi-line form: insert
`"," + lead + new_item`, where `lead` is the model item's own lead. Single-line form: insert `", " + new_item`.
The trailing whitespace stays where it was, so py-079 keeps its no-trailing-comma style and js-013 keeps ` }`.

## G2. Spacing style (TOOL_BUG per "same spacing style"; policy notes below)
- js-018 (minified `{model:"o3-pro",input:q}`): the tool writes `, reasoning: { mode: "pro" },`. It should write
  `reasoning:{mode:"pro"},`. **Fix:** make `KEY_RE` also capture the whitespace around the separator (`\s*` before
  and after `=`/`:`). When the model item has no space after its separator and the next item has an empty lead, use
  a compact style: an empty lead, and `render_value(..., "js_compact")` that produces `{mode:"pro"}`.
- py-087 (`model = "o3-pro"`): copy the separator's spacing, giving `reasoning = {"mode": "pro"}`. Same KEY_RE
  capture: build `f"{name}{pre}={post}{value}"`.
- Placement rule, which settles js-144 and py-090: the separator is the next item's lead. When it contains a
  newline, put the new item on its own line with that indentation. Otherwise put it inline with a single space, or
  with no space in the compact case.
  - js-144 (`model: "o3-pro",  input: q,` on one line): the tool takes the model's lead (it has a newline) and
    breaks the line. Under the rule above the insert goes inline, so the expectation stays as written.
  - **py-090 (POLICY, change the expectation):** hanging indent, with model on the open-paren line and every other
    argument on its own aligned line. The tool's output (`reasoning=` on its own aligned line) follows the file's
    one-argument-per-line style and follows the rule above. Change `expected` to:
    ```
    resp = client.responses.create(model="gpt-6.1-sol",
                                   reasoning={"mode": "pro"},
                                   input=q,
                                   tools=tools)
    ```

## G3. Trailing comment on the model line (TOOL_BUG): py-089
The insert goes at `e+1`, right after the comma, so `  # best quality` moves to the `reasoning` line.
**Fix (`plan_codemod`, add_params, not-last branch):** when the insert goes on a new line and the text from `e+1` to
the next `\n` is only whitespace plus a comment (`#`, or `//` for JS), insert at that `\n` instead of at `e+1`.

## G4. Removing a param: whitespace, lines, comments (TOOL_BUG): py-046, py-051, py-065, js-069
`plan_codemod` drop branch: for a non-last item it removes `[s, e+1)`, which is the item's lead, its content and its
comma.
- py-046 (first item): leaves `( model=...`.
- py-065 (hanging indent): deletes the newline before `temperature`, so `messages=` joins the line above.
- py-051 / js-069: the comment after the comma is left behind and ends up attached to the line above. This is
  misleading (`model: "claude-sonnet-5-5", // creative mode`).

**Fix:** for a non-last item, delete from the item's *content start* (`s + len(lead)`) to the *next item's content
start*. Skip whitespace and also a comment that sits on the same line right after the comma, but not comments on
their own following lines. This keeps the removed item's lead, which becomes the next item's lead. Results:
`(model=` in py-046, a newline plus indent before `messages` in py-065, and the whole line and comment deleted in
py-051 and js-069. js-069 had `policy_question: true`; the expectation (comment deleted with its line) is correct.

## G5. Several trailing params (TOOL_BUG): py-195
`top_p` (not last) gets `(s, e+1)`. `top_k` (last) gets `(items[k-1][1], …)`, which starts at top_p's comma, so the
two edits overlap. `apply_fixes` drops the overlapping edit and `top_p` stays in the output.
**Fix (`plan_codemod`):** group the dropped indices into runs of adjacent items. A run that ends at the last item
removes from the comma before the run's first item to the run's last content end. Any other run uses the G4 rule
from the run's first content start to the next kept item's content start. This also makes the reported `changes`
match what was actually applied. Optional: in `apply_fixes`, when an edit is dropped as overlapping, downgrade
that finding to REVIEW instead of reporting a change that was never made.

## G6. JS shorthand property (TOOL_BUG): js-057
`KEY_RE` needs `=` or `:`, so `temperature,` has no key and is not removed. The call keeps sending temperature.
**Fix (`item_key`):** for JS/TS exts (`.js .ts .tsx .jsx .mjs .cjs .vue .svelte`), when the item is
`^\s*([A-Za-z_$][\w$]*)\s*$`, return `(name, "shorthand")`. The function parameter of the same name is outside the
list and is not touched.

## G7. Indirect sampling params (POLICY -> REVIEW): py-061, py-198
The spec says a direct `model` argument is AUTO. But a call with `**params` (or JS `...opts`) or with
`extra_body={"top_k": …}` still sends the rejected parameter after the rename, so the AUTO-FIX produces a call that
fails. **Decision: REVIEW.** **Fix (`plan_codemod`, when `drop_params` is set):** after planning, if any item that
is *kept* is a spread (`**x` / `...x`), or contains a drop-param name in its text (as in nested `extra_body`), and
`review_if` matches the file, return `(None, "sampling params may arrive via **kwargs/extra_body")`. Then make
`make_finding` treat that reason as REVIEW even though the model is a direct argument. Today it only falls back to
REVIEW on the `None` path when `review_if` matches, which already holds here.

## G8. Model value is an expression (POLICY -> REVIEW): js-024, js-075, py-190
`plan_codemod` only checks that the item's key is `model`, not that its value is a plain literal.
- py-190: adds `reasoning=pro` for both branches, so the non-pro `o3` branch silently becomes a pro call. This is
  semantically wrong.
- js-024 / js-075: the env var may hold another model, and the codemod changes that call too.

**Decision: a codemod needs the value to be exactly one string literal** (optionally with a provider prefix inside
the string). Otherwise use the existing non-direct path: REVIEW for `required` codemods (pro), and REVIEW for
Claude when the file mentions temperature/top_p/top_k. **Fix (`plan_codemod`):** after the key check, require
`text[sep_end:e].strip()` to match `^(["'`]).*\1$` and contain `model_start`. Otherwise return
`(None, "the model value is an expression, not a plain id")`. A plain rename of a model with no codemod (the `o3`
branch in py-190) stays AUTO, as expected.

## G9. Bare identifiers (TOOL_BUG): js-096, py-177
`o3` is a valid identifier, so `def blend(o1, o2, o3)` and `const o3 = …` are matched. The rewrite produces
`gpt-6.1-sol` as a variable name, which is a syntax error. Per "exact model-id tokens" and "never produce broken
code" this is a bug.
**Fix (`scan` / `make_finding`):** for an id matching `^[A-Za-z_]\w*$`, in a code file (not docs or config), keep
the match only when its offset is inside a string literal. Get the string spans by extending `structure()` to
return them, using the cached result. In config files (`.yaml .toml .env .ini …`) also accept an unquoted value
after `:`/`=`. Corrected behavior: js-096 gets 1 finding (the `'o3'` string), py-177 gets 0. Both expectations
are already correct.

## G10. Id inside a URL (POLICY -> REVIEW): py-108
The `/` provider-prefix rule also matches URL paths. Rewriting `…/docs/models/gpt-5` is not a code fix and can leave
a dead link. **Decision: REVIEW.** **Fix (`make_finding`):** if `re.search(r"[a-z][a-z0-9+.-]*://\S*$", line[:m.start()])`,
add the review reason "inside a URL". Keep the expectation (URL finding REVIEW, `MODEL` AUTO).

## G11. Azure deployment names (POLICY -> REVIEW): py-122, py-191
On Azure, `model=` (and `/openai/deployments/{name}`) holds a deployment name that the user chose. Renaming the
string without first creating a new deployment breaks the call. **Decision: REVIEW** when the file shows Azure
markers: `AzureOpenAI`, `AsyncAzureOpenAI`, `azure_endpoint`, `azure_deployment`, `.openai.azure.com`,
`/openai/deployments/`, `api-version=`. **Fix:** a file-level regex in `scan`, cached like `struct`, that adds the
review reason "Azure deployment name: create the new deployment, then rename". Keep the expectations. Add this to
LESSONS.md as a settled policy.

## G12. `apifix:ignore` without the space (POLICY -> change the expectation): py-181
`INLINE_IGNORE = apifix:\s*ignore` honors both spellings. A user who writes `apifix:ignore` clearly means to ignore
the line, and making them fix the spelling only annoys them. **Decision: keep the tool's behavior and document both
forms in SPEC.md.** Corrected expectation: `"expect_findings": []`, no `expected` (file unchanged).
