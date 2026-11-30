"""Argument-level edits for one call: drop parameters the new model rejects, add ones it needs.

Contract for every transformation:
- Precondition: the model id is the whole value of a `model` key (one string literal) in the argument list
  or object literal that directly contains it, in a call (not a def / function signature / destructuring).
- Supported forms: Python kwargs and dicts (`model="x"`, `"model": "x"`), JS/TS objects (`model: "x"`,
  shorthand `temperature`), JSON objects, and the same `key: value` / `key = value` named-argument shapes in
  other languages.
- Refusal (the finding becomes REVIEW, with the reason): anything else, including spreads (`**kw`, `...x`)
  that may carry a parameter we must remove, a parameter we must remove nested inside another argument,
  a parameter we must add that is already set, a call that is not one of `require_callee`.
- Change: exact text edits (offset, old text, new text). Nothing outside the argument list is touched.
- Post-check: apply.py re-parses the file (Python, JSON) or re-checks bracket balance (others) and refuses
  the write if the result is worse than the input.
"""
import bisect
import functools
import json
import re

from .detect import HASH_COMMENT_EXT, JS_EXT

STRING_LIT = re.compile(r"""\s*(?:"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|`(?:\\.|[^`\\$])*`)\s*\Z""", re.S)
# Arguments whose contents are sent to the API as request fields. A parameter we must drop that is set
# inside one of these would still reach the API, so the call needs a person. Anything else nested
# (tool schemas, metadata, callbacks, messages) is not a sampling parameter.
# Languages where apifix knows how to write an added parameter (`reasoning={"mode": "pro"}`).
SPACES = re.compile(r"[ \t]*")
ADD_EXT = JS_EXT | {".py", ".pyi", ".json", ".jsonc", ".rb"}
PASSTHROUGH = {"extra_body", "model_kwargs", "body", "params", "parameters", "generation_config",
               "generationConfig", "inference_config", "inferenceConfig", "sampling_params", "request",
               "payload", "extraBody", "providerOptions", "additional_kwargs"}
SIG_BEFORE = re.compile(r"(?:\bdef|\bfunction\*?|\bfunc|\bfn|\bfun|\bconstructor)\s*[\w$]*\s*(?:<[^()]*>)?\s*\Z")
SIG_AFTER = re.compile(r"\s*(?:=>|->|\{|:(?!:))")


def _comment_re(ext):
    return r"(?:#[^\n]*)" if ext in HASH_COMMENT_EXT else r"(?://[^\n]*|/\*.*?\*/)"


@functools.lru_cache(maxsize=None)
def key_re(ext):
    c = _comment_re(ext)
    return re.compile(r"(?P<lead>(?:\s|" + c + r")*)"
                      r"(?P<spread>\*\*|\.\.\.)?"
                      r"(?:\"(?P<dq>[A-Za-z_]\w*)\"|'(?P<sq>[A-Za-z_]\w*)'|(?P<bare>[A-Za-z_$][\w$]*))"
                      r"(?P<pre>[ \t]*)(?P<sep>=(?![=>])|:(?!:))(?P<post>[ \t]*)", re.S)


@functools.lru_cache(maxsize=None)
def tail_re(ext, newline):
    """Spaces and a same-line comment after a comma; with newline=True also the line break and next indent."""
    return re.compile(r"[ \t]*(?:" + _comment_re(ext) + r")?" + (r"(?:\r?\n[ \t]*)?" if newline else ""))


@functools.lru_cache(maxsize=None)
def lead_re(ext):
    return re.compile(r"(?:\s|" + _comment_re(ext) + r")*", re.S)


class Item:
    __slots__ = ("start", "end", "cstart", "cend", "key", "sep", "pre", "post", "quoted", "spread", "empty")


def parse_items(text, st, open_pos, close_pos, ext):
    bounds = [open_pos] + st.commas.get(open_pos, []) + [close_pos]
    kre, lre = key_re(ext), lead_re(ext)
    items = []
    for k in range(len(bounds) - 1):
        it = Item()
        it.start, it.end = bounds[k] + 1, bounds[k + 1]
        lm = lre.match(text, it.start, it.end)
        it.cstart = lm.end() if lm else it.start
        body = text[it.cstart:it.end]
        it.cend = it.cstart + len(body.rstrip())
        # trailing same-item comment is part of the content end only if it's before the comma
        it.empty = it.cstart >= it.end or not body.strip()
        it.key = it.sep = it.pre = it.post = None
        it.quoted = False
        it.spread = body.lstrip().startswith(("**", "..."))
        m = kre.match(text, it.start, it.end)
        if m and not m.group("spread"):
            it.key = m.group("dq") or m.group("sq") or m.group("bare")
            it.quoted = bool(m.group("dq") or m.group("sq"))
            it.sep, it.pre, it.post = m.group("sep"), m.group("pre"), m.group("post")
        elif not it.spread and text[open_pos] == "{" and ext in JS_EXT and re.fullmatch(r"[A-Za-z_$][\w$]*", body.strip()):
            it.key, it.sep = body.strip(), None  # JS shorthand `{ temperature }`
        items.append(it)
    return items


def callee_before(text, open_pos):
    """The function being called, e.g. 'client.responses.create' (skips `(`, `**`/`...` before a `{`)."""
    p = open_pos
    if text[p] == "{":
        m = re.search(r"\(\s*(?:\*\*|\.\.\.)?\s*(?:parameters:\s*)?\Z", text[max(0, p - 50):p])
        if not m:
            return ""
        p = p - len(m.group(0))
    before = text[max(0, p - 300):p]
    before = re.sub(r"<[^()<>]*(?:<[^()<>]*>[^()<>]*)*>\s*\Z", "", before)  # TS generics: parse<Answer>(
    m = re.search(r"([A-Za-z_$][\w$]*(?:\s*\??\.\s*[A-Za-z_$][\w$]*|\s*\(\s*\)\s*\.\s*[A-Za-z_$][\w$]*)*)\s*\Z",
                  before)
    return re.sub(r"\s+|\(\s*\)|\?", "", m.group(1)) if m else ""


def is_signature(text, open_pos, close_pos):
    if text[open_pos] == "(":
        before = text[max(0, open_pos - 120):open_pos]
        if SIG_BEFORE.search(before):
            return True
        if SIG_AFTER.match(text, close_pos + 1):
            return True
    return False


def _indent_of(text, pos):
    ls = text.rfind("\n", 0, pos) + 1
    m = re.match(r"[ \t]*", text[ls:pos])
    return m.group(0)


def _value_text(value, style, q, compact):
    if isinstance(value, dict):
        if style == "js":
            inner = ",".join(f"{k}:{_value_text(v, style, q, compact)}" for k, v in value.items()) if compact else \
                ", ".join(f"{k}: {_value_text(v, style, q, compact)}" for k, v in value.items())
            return "{" + inner + "}" if compact else "{ " + inner + " }"
        sep = ":" if compact else ": "
        joiner = "," if compact else ", "
        return "{" + joiner.join(f"{q}{k}{q}{sep}{_value_text(v, style, q, compact)}" for k, v in value.items()) + "}"
    if isinstance(value, str):
        return q + value.replace("\\", "\\\\").replace(q, "\\" + q) + q
    return json.dumps(value)


@functools.lru_cache(maxsize=None)
def _drop_re(names):
    return re.compile(r"\b(?:" + "|".join(map(re.escape, names)) + r")\b")


def _sets_nested(text, st, it, drop):
    """True when a parameter we must drop is set as a key somewhere inside this item's value
    (`extra_body={"temperature": 0}`, `config: { topP: 1 }`), ignoring mentions inside string text."""
    rx = _drop_re(tuple(sorted(drop)))
    for m in rx.finditer(text, it.cstart, it.cend):
        sp = st.string_at(m.start())
        if sp:
            if sp[1] - sp[0] != m.end() - m.start() + 2:
                continue  # inside some longer string: just text
            after = sp[1]
        else:
            if st.comment_at(m.start()):
                continue
            after = m.end()
        if re.match(r"\s*(?::(?!:)|=(?![=>]))", text[after:after + 20]):
            return True
    return False


def plan_call(text, st, ext, model_start, codemod, ignored_lines=None, reject_keys=None):
    """(edits, changes) or (None, reason). Edits are (start, end, new_text).

    reject_keys: a regex; if another argument's key matches it after the drops (e.g. camelCase `topP` when
    only `top_p` is dropped), the call is refused, because the new model would still reject it.
    """
    lit = st.string_at(model_start)
    if not lit:
        return None, "the model id is not a string literal"
    cont = st.container(model_start)
    if not cont:
        return None, "the model id is not passed directly as a call argument"
    open_pos, close_pos = cont
    if text[open_pos] == "[":
        return None, "the model id is inside a list, not passed as `model`"
    if is_signature(text, open_pos, close_pos):
        return None, "the model id is a default in a function definition, not a call"
    # Parsed once per container (a container with N findings must not cost N^2).
    cache = st.__dict__.setdefault("_items_cache", {})
    if open_pos not in cache:
        its = parse_items(text, st, open_pos, close_pos, ext)
        cache[open_pos] = (its, [it.start for it in its], sum(it.key == "model" for it in its))
    items, starts, n_model = cache[open_pos]
    mi = bisect.bisect_right(starts, model_start) - 1
    if mi < 0 or not (items[mi].start <= model_start < items[mi].end):
        mi = None
    if mi is None or items[mi].key != "model" or items[mi].sep is None:
        return None, "the model id is not passed directly as a `model` argument"
    if n_model > 1:
        return None, "`model` is set more than once here; which one wins depends on the language"
    model = items[mi]
    if text[open_pos] == "{" and model.sep == "=":
        return None, "this looks like a destructuring default, not a call"
    if text[open_pos] == "(" and model.sep == ":" and ext in JS_EXT | {".py"}:
        return None, "unrecognised argument syntax"
    val_start = model.cstart + len(re.match(r"[^=:]*[=:][ \t]*", text[model.cstart:model.cend]).group(0))
    # The value must be exactly one string literal, optionally followed by a comment.
    if text[val_start:lit[0]].strip() or not lead_re(ext).fullmatch(text, lit[1], model.cend):
        return None, "the `model` value is an expression, not one string literal"
    if not STRING_LIT.match(text[lit[0]:lit[1]]):
        return None, "the `model` value is an expression, not one string literal"
    val_end = lit[1]
    real = [it for it in items if not it.empty]
    drop = set(codemod.get("drop_params") or [])
    add = codemod.get("add_params") or {}
    if add and ext not in ADD_EXT:
        return None, "apifix can't write the new parameter in this language's syntax yet"
    if reject_keys:
        left = [it.key for it in real if it.key and it.key not in drop and it is not model and reject_keys.search(it.key)]
        if left:
            return None, f"`{left[0]}` is also rejected by the new model; remove it by hand"
    need = codemod.get("require_callee")
    if need:
        callee = callee_before(text, open_pos)
        if not any(callee == c or callee.endswith("." + c) for c in need):
            return None, f"this call ({callee or 'unknown'}) must move to {need[0]}"
    for it in real:
        if it is model:
            continue
        if it.spread and (drop or add):
            return None, "the call also passes arguments through a spread (`**`/`...`), which may set them"
        if drop and it.key in PASSTHROUGH and re.fullmatch(r"[^=:]*[=:]\s*[A-Za-z_$][\w$.]*\s*", text[it.cstart:it.cend]):
            return None, f"`{it.key}` is passed a variable, which may set " + "/".join(sorted(drop))
        if drop and it.key in PASSTHROUGH and _sets_nested(text, st, it, drop):
            return None, f"`{it.key or 'an argument'}` sets " + "/".join(sorted(drop)) + " in a nested value"
    edits, changes = [], []

    # --- add parameters -------------------------------------------------------------------------
    for name, value in add.items():
        if any(it.key == name for it in real):
            return None, f"`{name}` is already set: merge {json.dumps(value)} into it by hand"
        kq = text[model.cstart] if model.quoted else '"'
        commas = st.commas.get(open_pos, [])
        if commas:
            compact = all(not text[c + 1:c + 2].isspace() for c in commas)
        else:
            compact = model.sep != "=" and model.post == ""
        if model.sep == "=":
            style, keytxt, q = "py", name, '"'
        elif model.quoted:
            style, keytxt, q = "json", f"{kq}{name}{kq}", kq
        else:
            style, keytxt, q = "js", name, '"'
        new_item = f"{keytxt}{model.pre}{model.sep}{model.post}{_value_text(value, style, q, compact)}"
        following = items[mi + 1:] if mi + 1 < len(items) else []
        nxt = next((it for it in following if not it.empty), None)
        has_comma = model.end < close_pos
        if has_comma:
            comma = model.end
            after = tail_re(ext, False).match(text, comma + 1).end()
            nl = "\r\n" if text.startswith("\r\n", after) else "\n"
            multiline = (nxt is None and "\n" in text[comma:close_pos]) or (nxt is not None and "\n" in text[comma:nxt.cstart])
            if multiline:
                ind = _indent_of(text, model.cstart)
                if not ind.strip() and text.rfind("\n", 0, model.cstart) < open_pos and nxt is not None:
                    ind = _indent_of(text, nxt.cstart)
                edits.append((after, after, nl + ind + new_item + ","))
            else:
                edits.append((comma + 1, comma + 1, ("" if compact else " ") + new_item + ","))
        else:
            if "\n" in text[val_end:close_pos]:
                nl = "\r\n" if "\r\n" in text[val_end:close_pos] else "\n"
                line_end = tail_re(ext, False).match(text, val_end).end()
                if line_end > val_end and text[val_end:line_end].strip():
                    # `model="x"  # comment`: the comma goes before the comment, the new item on the next line
                    edits.append((val_end, val_end, ","))
                    edits.append((line_end, line_end, nl + _indent_of(text, model.cstart) + new_item))
                else:
                    edits.append((val_end, val_end, "," + nl + _indent_of(text, model.cstart) + new_item))
            else:
                edits.append((val_end, val_end, ("," if compact else ", ") + new_item))
        changes.append(f"added {name}={json.dumps(value)}")

    # --- drop parameters ------------------------------------------------------------------------
    if drop:
        flags = [(not it.empty) and it.key in drop for it in items]
        k = 0
        while k < len(items):
            if not flags[k]:
                k += 1
                continue
            j = k
            while j + 1 < len(items) and flags[j + 1]:
                j += 1
            last_real = all(items[x].empty for x in range(j + 1, len(items)))
            trailing_comma = last_real and j + 1 < len(items)
            if not last_real:
                if k == 0 and "\n" not in text[items[0].start:items[0].cstart]:
                    # first item on the open-paren line: remove "temperature=0," and spaces, keep the line break
                    s = items[0].cstart
                    e = SPACES.match(text, items[j].end + 1).end()
                elif k > 0 and "\n" not in text[items[k - 1].end:items[k].cstart]:
                    # shares a line with the previous item: remove "< temperature=0.7,>" and keep what follows
                    s = items[k - 1].end + 1
                    e = items[j].end + 1
                else:
                    # starts its line: remove "<temperature=0.7,>< # comment>\n<indent>" up to the next item
                    s = items[k].cstart
                    e = tail_re(ext, True).match(text, items[j].end + 1).end()
                edits.append((s, e, ""))
            elif trailing_comma:
                prev = items[k - 1]
                s = prev.end + 1          # just after the comma before the run
                e = items[j].end + 1      # through the run's own trailing comma
                edits.append((s, e, ""))
            else:
                prev = items[k - 1]
                s = prev.end              # the comma before the run
                e = items[j].cend
                edits.append((s, e, ""))
            for x in range(k, j + 1):
                changes.append(f"removed {items[x].key}")
            k = j + 1
    if ignored_lines:
        for s, e, _ in edits:
            a, b = text.count("\n", 0, s) + 1, text.count("\n", 0, max(s, e - 1)) + 1
            if any(ln in ignored_lines for ln in range(a, b + 1)):
                return None, "the change would touch a line marked `apifix: ignore`"
    return edits, changes


# --- code embedded in a string: a notebook cell line, a `curl -d '{...}'` JSON body -------------------------
SHELL_EXT = {".sh", ".bash", ".zsh", ".yml", ".yaml", ".dockerfile", ".mk"}


def plan_embedded(text, st, ext, model_start, codemod, reject_keys=None):
    """Like plan_call, for a call or object that is itself inside one string literal.

    Handled: a Python line in a notebook cell's JSON source string (.ipynb), and a JSON object in a shell
    single-quoted string (`curl -d '{"model": ...}'`). The inner text is decoded, planned with the inner
    language's rules, and the edits are mapped back. Refused unless re-encoding the inner text gives back the
    literal byte for byte, the inner text's brackets balance, and the edited inner text still parses.
    Returns (edits, changes) or (None, reason).
    """
    from .detect import Structure  # local: detect imports nothing from here, but keep the module graph flat
    lit = st.string_at(model_start)
    if not lit:
        return None, "the model id is not a string literal"
    a, b = lit
    raw = text[a:b]
    if ext == ".ipynb" and raw.startswith('"') and raw.endswith('"') and len(raw) >= 2:
        try:
            inner = json.loads(raw)
            prefix = json.loads(text[a:model_start] + '"')
        except ValueError:
            return None, "the notebook string could not be decoded"
        ascii_ = raw.isascii()

        def enc(t):
            return json.dumps(t, ensure_ascii=ascii_)[1:-1]
        inner_ext, off = ".py", a + 1
    elif ext in SHELL_EXT and raw.startswith("'") and raw.endswith("'") and len(raw) >= 2 and "'" not in raw[1:-1]:
        inner, prefix = raw[1:-1], text[a + 1:model_start]
        if not inner.lstrip().startswith("{"):
            return None, "the shell string is not a JSON object"

        def enc(t):
            return t
        inner_ext, off = ".json", a + 1
    else:
        return None, "the model id is inside a string this codemod can't decode"
    if enc(inner) != raw[1:-1]:
        return None, "the string does not round-trip exactly; edit it by hand"
    ist = Structure(inner, inner_ext)
    if ist.unmatched:
        return None, "the embedded code continues outside this string"
    planned, info = plan_call(inner, ist, inner_ext, len(prefix), codemod, None, reject_keys)
    if planned is None:
        return None, info
    # map each inner edit back to an outer one
    out = []
    for s, e, new in planned:
        os_, oe = off + len(enc(inner[:s])), off + len(enc(inner[:e]))
        if "'" in new and inner_ext == ".json":
            return None, "the new text would end the shell string"
        out.append((os_, oe, enc(new)))
    # check: the mapped edits produce exactly the re-encoded edited inner text, which still parses
    def apply(t, eds, base=0):
        res, pos = [], 0
        for s, e, new in sorted(eds):
            res += [t[pos:s - base], new]
            pos = e - base
        return "".join(res) + t[pos:]
    new_inner = apply(inner, planned)
    if apply(raw[1:-1], out, off) != enc(new_inner):
        return None, "the edit could not be mapped back into the string exactly"
    if inner_ext == ".json":
        try:
            json.loads(new_inner)
        except ValueError:
            return None, "the edited JSON would not parse"
    else:
        import ast
        try:
            ast.parse(new_inner)
        except SyntaxError:
            return None, "the edited cell line would not parse"
    return out, info
