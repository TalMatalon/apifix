"""Scan a repository and build the findings model and change plan.

Every output (text, JSON, annotations, markdown, the fix itself) is derived from the list this module
returns. A finding is one occurrence of a retiring id or endpoint:

  file, line, col, found, replace_with, shutdown, days_left, urgency, provider, kind, rule_id,
  context      "code" | "string" | "comment" | "doc" | "data"
  usage        "model-argument" (value of a `model` key/argument) | "assignment" | "mention"
  confidence   "proven" (a model argument / model-named setting) | "inferred" (anything else)
  auto_fixable True only when every safety condition holds; otherwise review_reason says why.
  changes      extra edits beyond the rename (parameters removed or added)
  fingerprint  stable id for baselines (file + found + the code line's text, not its line number)
  _edits       private: exact (start, end, new_text) edits on the file text, used by apply.py
  _sha         private: sha256 of the file text the edits were planned against
"""
import bisect
import datetime as dt
import hashlib
import os
import re

from . import codemod, detect, discover
from .rules import resolve_chain

REPORT_ONLY_EXT = discover.DOC_EXT | discover.DATA_EXT
# Signs that a file talks to Azure OpenAI, where the "model" is a deployment name chosen by the user.
AZURE = re.compile(r"(?i)azure[\w.]{0,40}openai|openai[\w./-]{0,40}azure|openai\.azure\.com|deployment_?name|"
                   r"azure_deployment|/openai/deployments/|azurerm_cognitive|cognitive_?deployment")
# A setter call (`.temperature(0.2)`, `.topP(...)`) or a property read (`cfg.temperature`) uses a parameter
# outside the argument list we edit.
# Also a key set on a request dict after the literal: `params["temperature"] = 0.7`, `.update(temperature=...)`,
# `.setdefault("top_p", ...)`.
SETTER = re.compile(r"(?i)\.\s*(?:with_?|set_?|use_?)?(?:temperature|top_?p|top_?k)(?![A-Za-z0-9_])|"
                    r"\[\s*[\"'](?:temperature|top_?p|top_?k)[\"']\s*\]\s*=(?!=)|"
                    r"\.\s*(?:update|setdefault|put|set)\s*\(\s*\{?\s*[\"']?(?:temperature|top_?p|top_?k)\b")
FT_TOKEN = re.compile(r"\bft:[^\s\"'`,;)\]}]+")
SECRET = re.compile(r"(?:sk-(?:ant-|proj-|live-)?[A-Za-z0-9_\-]{6,}|AKIA[0-9A-Z]{12,}|gh[pousr]_[A-Za-z0-9]{20,}|"
                    r"github_pat_[A-Za-z0-9_]{20,}|[sr]k_(?:live|test)_[A-Za-z0-9]{10,}|glpat-[A-Za-z0-9_\-]{20,}|"
                    r"xox[abeoprs]-[A-Za-z0-9\-]{10,}|AIza[0-9A-Za-z_\-]{20,}|-----BEGIN [A-Z ]*PRIVATE KEY-----)")
MODEL_KEY_BEFORE = re.compile(r"""(?i)model[\w\-]*["']?\s*(?:=>|[:=])\s*["'`]?\s*(?:[\w\-]+[/:])?\Z""")
CODE_SNIPPET_MAX = 160
# The id is a pattern or prefix (`model.startswith("gpt-5")`, `re.compile(r"^gpt-5$")`, SQL LIKE), not a choice.
PATTERN_BEFORE = re.compile(r"(?i)(?:\b(?:startswith|endswith|match|fullmatch|search|compile|includes|test|"
                            r"startsWith|endsWith|HasPrefix|HasSuffix|RegExp|Regex|like|ilike|glob|fnmatch)\s*\(?\s*"
                            r"[rbuf]{0,2}[\"'`/]?\^?|\b(?:I?LIKE)\s+['\"]%?)\Z")
# `model_name: gpt-5` (LiteLLM config, a dict key) is a public alias; `model_name="gpt-5"` (a LangChain kwarg) is
# the real model and is renamed.
MODEL_NAME_BEFORE = re.compile(r"""(?i)\bmodel_name["']?\s*:\s*["']?\Z""")
# The id is a pattern when its whole string literal is the argument of a matching call: re.compile(r"^(gpt-5|o3)$").
PATTERN_CALL = re.compile(r"(?i)(?:\b|(?<=must))(?:startswith|endswith|match|fullmatch|search|compile|includes|test|"
                          r"HasPrefix|HasSuffix|RegExp|Regex|glob|fnmatch|sub|findall|finditer)\s*\(\s*\Z")
# SQL comparison in a query string: WHERE model = 'gpt-5' filters history.
SQL_CMP = re.compile(r"""(?i)\b(?:where|and|or|on|having)\s+[\w."`]+\s*(?:=|!=|<>|(?:not\s+)?in\s*\()\s*['"]?\Z""")
ID_CH = re.compile(r"[A-Za-z0-9_\-.@]")
CONCAT_AFTER = re.compile(r"""\s*(?:\+|\.|\|\||\.\.|~)\s*[rRbBuUfF@$]{0,2}(["'`])""")
CONCAT_BEFORE = re.compile(r"""(["'`])\s*(?:\+|\.|\|\||\.\.|~)\s*\Z""")
DOCS_URL = re.compile(r"https?://[^\s\"'`]*/docs?/[^\s\"'`]*\Z")


def urgency(days):
    if days < 0:
        return "retired"
    if days <= 14:
        return "critical"
    if days <= 45:
        return "soon"
    return "later"


def snippet(line):
    s = SECRET.sub("[redacted]", line.strip())  # before truncating, so a cut-off key is still caught
    if len(s) > CODE_SNIPPET_MAX:
        s = s[:CODE_SNIPPET_MAX - 1] + "…"
    return s


class FileCtx:
    """Per-file caches so cost stays linear in file size, not in findings x file size."""

    def __init__(self, text, ext):
        self.text = text
        self.ext = ext
        self._st = None
        self._re_cache = {}
        self.ignored_lines = None

    @property
    def st(self):
        if self._st is None:
            self._st = detect.Structure(self.text, self.ext)
        return self._st

    def search(self, rx):
        if rx not in self._re_cache:
            self._re_cache[rx] = bool(rx.search(self.text))
        return self._re_cache[rx]


def scan(root, rules, before=None, today=None, skipped=None, only=None):
    """Return the sorted findings for `root`. Skipped files are appended to `skipped` with a reason.

    `only` optionally limits the scan to a set of repo-relative paths (diff-scoped scans).
    """
    today = today or dt.date.today()
    compiled = []
    for r in rules:
        if before is not None and r["shutdown"] > before:
            continue
        compiled.append((r, detect.pattern_for(r), r["old"].lstrip("/")))
    by_old = {r["old"]: r for r in rules if r["kind"] == "model"}
    chains = {}
    findings = []
    local_skipped = []
    for path, rel in discover.iter_files(root, local_skipped):
        if only is not None and rel not in only:
            continue
        text, meta = discover.read_text(path)
        if text is None:
            local_skipped.append({"path": rel, "reason": meta})
            continue
        findings.extend(scan_text(rel, text, compiled, rules, by_old, chains, today))
    if skipped is not None:
        skipped.extend(s for s in local_skipped if only is None or s["path"] in only)
    findings.sort(key=lambda f: (f["shutdown"], f["file"], f["line"], f["col"]))
    return findings


def scan_text(rel, text, compiled, rules, by_old, chains, today):
    ext = discover.lex_ext(rel)
    lines = text.split("\n")
    ctx = FileCtx(text, ext)
    sha = hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()
    out, ft_cache, snip_cache, line_hash = [], {}, {}, {}
    for lineno, line_start, m, rule in detect.find_matches(lines, compiled):
        line = lines[lineno - 1]
        if lineno not in ft_cache:
            ft_cache[lineno] = [x.span() for x in FT_TOKEN.finditer(line)] if "ft:" in line else []
        in_ft = next((sp for sp in ft_cache[lineno] if sp[0] <= m.start() < sp[1]), None)
        if in_ft and m.start() != in_ft[0] + 3:
            continue  # a later segment of a fine-tuned id (ft:<base>:org:<name>:id): only the base counts
        f = make_finding(rel, ext, ctx, lines, lineno, line_start, m, rule, rules, by_old, chains, today,
                         bool(in_ft))
        if f is None:
            continue
        if lineno not in snip_cache:
            snip_cache[lineno] = snippet(line)
        f["code"] = snip_cache[lineno]
        if lineno not in line_hash:
            line_hash[lineno] = hashlib.sha1(line.strip().encode("utf-8", "replace")).hexdigest()
        f["fingerprint"] = hashlib.sha1(f"{rel}\0{rule['old']}\0{line_hash[lineno]}".encode("utf-8", "replace")
                                        ).hexdigest()[:16]
        f["_sha"] = sha
        out.append(f)
    resolve_conflicts(out)
    return out


def _chain(rules, by_old, chains, old):
    if old not in chains:
        chains[old] = resolve_chain(rules, old, _by_old=by_old)
    return chains[old]


def make_finding(rel, ext, ctx, lines, lineno, line_start, m, rule, rules, by_old, chains, today, in_ft):
    line = lines[lineno - 1]
    start = line_start + m.start()
    report_only = ext in REPORT_ONLY_EXT
    if report_only:
        context = "doc" if ext in discover.DOC_EXT else "data"
    else:
        context = ctx.st.context(start)
    # An identifier-shaped id (o3) in code outside a string is a variable/column name, not a model id.
    if (rule["kind"] == "model" and context == "code" and detect.IDENT.match(rule["old"])
            and (ext in detect.CODE_EXT or ext == ".sql")):
        return None

    if rule["kind"] == "model":
        final, walked, problem = _chain(rules, by_old, chains, rule["old"])
    else:
        final, walked, problem = rule["new"], [rule], None
    notes = list(dict.fromkeys(w["note"] for w in walked if w["note"]))
    lo = max(0, m.start() - 64)
    prefix = detect.provider_prefix(line[lo:m.start()], m.start() - lo)
    usage, docs_link = "mention", False
    before_txt = line[max(0, m.start() - 80):m.start()]
    if MODEL_KEY_BEFORE.search(before_txt):
        usage = "model-argument"
    elif re.search(r"(?:=>|[:=])\s*[\"'`]?\Z", before_txt):
        usage = "assignment"
    if detect.url_around(line, m.start(), m.end()):
        # Renamed like any other occurrence (`?model=gpt-realtime`, `/v1/models/gpt-5`): the URL names the
        # model the same way an argument does. Marked so reports can show it.
        usage = "url"
        docs_link = bool(DOCS_URL.search(line[max(0, m.start() - 200):m.start()]))
    confidence = "proven" if usage in ("model-argument", "url") else "inferred"

    reasons, edits, changes = [], [], []
    if in_ft:
        reasons.append("fine-tuned model: it shuts down with its base model; retrain it on the replacement")
    if rule["kind"] != "model":
        reasons.append("endpoint change: the calling code has to change, not just a name")
    elif problem == "cycle":
        reasons.append("the rules have a replacement cycle for this id")
    elif final is None:
        reasons.append("no drop-in replacement")
    if docs_link:
        reasons.append("link to documentation: the new URL may not exist")
    if rule["kind"] == "model":
        if PATTERN_BEFORE.search(before_txt):
            reasons.append("used as a pattern or prefix (matching, not choosing a model): check what it should match")
        nxt = line[m.end():m.end() + 3]
        if nxt[:1] in "-_" and nxt:
            nxt = nxt[1:]
        # `{prefix}gpt-5` is built at runtime; `{provider}/gpt-5` is a provider prefix and is renamed.
        if nxt[:1] == "{" or nxt[:2] in ("${", "#{", "%s", "%(", "%d") or (context == "string" and before_txt.endswith("}")):
            reasons.append("part of an id built at runtime (a placeholder is next to it): the result may be another model")
        if context == "string" and not report_only:
            reasons += _literal_reasons(ctx, ext, start, start + len(rule["old"]), final, line_start)
        if before_txt.rstrip(" '\"")[-1:] in ("=", "(", ">") and SQL_CMP.search(before_txt):
            reasons.append("SQL: this may filter historical data, where the old id is correct")
        if ext == ".sql":
            reasons.append("SQL: this may filter historical data, where the old id is correct")
        if MODEL_NAME_BEFORE.search(before_txt):
            reasons.append("a public alias that clients send (model_name): renaming it breaks callers")
        if ext in REGISTRY_EXT and _file_model_count(ctx) >= FILE_CATALOG_MIN:
            reasons.append("this config file lists many models (a model registry or settings table): renaming an "
                           "entry gives the new model the old one's settings; add an entry for it instead")
        if context == "string" and ext in (".json", ".jsonl") and _in_recorded_response(ctx, start):
            reasons.append("inside a recorded API response (it says which model answered): leave it, or re-record")
        if RECORDED.search("/" + rel):
            reasons.append("recorded test data (a cassette or snapshot of a real response): re-record it "
                           "instead of editing it")
        if ext == ".ipynb" and _in_notebook_output(ctx, start):
            reasons.append("inside a notebook output (a record of what ran)")
    if report_only:
        reasons.append("documentation" if context == "doc" else "data file (dataset or log), not rewritten")
    if rule["provider"] == "openai" and (prefix == "azure" or ctx.search(AZURE)):
        reasons.append("Azure OpenAI: this may be a deployment name; change the deployment in Azure first")
    for w in walked:
        if w["review"]:
            reasons.append("the provider says this change needs a person (see note)")

    if not reasons and rule["kind"] == "model":
        for w in walked:
            cm = w.get("codemod")
            if cm:
                if ctx.ignored_lines is None:
                    ctx.ignored_lines = {i for i, ln in enumerate(lines, 1) if detect.INLINE_IGNORE.search(ln)}
                planned, info = codemod.plan_call(ctx.text, ctx.st, ext, start, cm, ctx.ignored_lines,
                                                  reject_keys=w["review_if"])
                if planned is None and context == "string" and lineno not in ctx.ignored_lines and (
                        ext == ".ipynb" or ext in codemod.SHELL_EXT):
                    planned2, info2 = codemod.plan_embedded(ctx.text, ctx.st, ext, start, cm, w["review_if"])
                    if planned2 is not None:
                        planned, info = planned2, info2
                if planned is not None:
                    edits += planned
                    changes += info
                    if cm.get("drop_params") and _setter_outside(ctx, planned):
                        reasons.append("the file sets temperature/top_p/top_k through a method call")
                elif cm.get("required"):
                    reasons.append(info)
                elif w["review_if"] and ctx.search(w["review_if"]):
                    reasons.append(f"{info}, and this file sets " + "/".join(cm.get("drop_params", [])))
                elif "spread" in info:
                    # Policy (Tal, 2026-11-26): `**kwargs` / `...opts` with no sampling parameter anywhere in the
                    # file is renamed automatically; the PR says to check what the spread carries.
                    changes.append("check that the `**`/`...` arguments don't pass "
                                   + "/".join(cm.get("drop_params", [])) + " (the new model rejects them)")
            elif w["review_if"] and ctx.search(w["review_if"]):
                reasons.append("the file uses parameters the replacement rejects")

    auto = not reasons
    if auto:
        edits.append((start, start + len(rule["old"]), final))
    days = (dt.date.fromisoformat(rule["shutdown"]) - today).days
    return {
        "file": rel, "line": lineno, "col": m.start() + 1,
        "found": rule["old"], "replace_with": final, "shutdown": rule["shutdown"],
        "days_left": days, "urgency": urgency(days),
        "provider": rule["provider"], "kind": rule["kind"], "rule_id": rule["id"],
        "source": rule["source"], "checked": rule["checked"],
        "context": context, "usage": usage, "confidence": confidence,
        "note": " ".join(notes), "code": "", "auto_fixable": auto,
        "changes": changes if auto else [],
        "review_reason": "; ".join(dict.fromkeys(reasons)),
        "_edits": edits if auto else [],
    }


def _setter_outside(ctx, edits):
    """A setter or property read of a dropped parameter outside the text this fix removes."""
    if not ctx.search(SETTER):
        return False
    if "setter" not in ctx._re_cache:
        ctx._re_cache["setter"] = [m.start() for m in SETTER.finditer(ctx.text)]
    return any(not any(s <= p < e for s, e, new in edits if not new) for p in ctx._re_cache["setter"])


RECORDED = re.compile(r"/(?:cassettes?|snapshots?|__snapshots__|recordings?|vcr_cassettes|"
                      r"http_?recordings?)/", re.I)
CATALOG_MIN = 4          # model ids in a dict whose keys are model ids
LIST_CATALOG_MIN = 8     # model ids in one list, tuple or type union
MODEL_LIT = re.compile(r"""(?P<q>["'`])(?P<id>(?:[\w.-]{1,30}[:/])?(?:gpt-|chatgpt-|claude-|gemini-|text-embedding-|dall-e-|whisper-|tts-|"""
                       r"""davinci|babbage|codex-|omni-moderation|computer-use-|o[1-9](?=[-"'`]))[\w.:/-]*)(?P=q)""")


MODEL_BARE = re.compile(r"(?<![\w.-])(?:gpt-|chatgpt-|o[1-9](?![\w.])|o[1-9]-|claude-|gemini-|text-embedding-|dall-e-|"
                        r"whisper-|tts-)[\w.:-]*\w")


REGISTRY_EXT = {".yaml", ".yml", ".json", ".jsonc", ".toml"}
FILE_CATALOG_MIN = 20    # distinct model ids in one config file
RESPONSE_KEYS = {"stop_reason", "choices", "finish_reason", "output_text"}


def _file_model_count(ctx):
    if "file_models" not in ctx._re_cache:
        ctx._re_cache["file_models"] = len({m.lower() for m in MODEL_BARE.findall(ctx.text)})
    return ctx._re_cache["file_models"]


def _in_recorded_response(ctx, pos):
    """The id is the "model" of an API response object (has usage plus stop_reason/choices/...)."""
    cont = ctx.st.container(pos)
    while cont:
        keys = _container_keys(ctx, cont)
        if "usage" in keys and keys & RESPONSE_KEYS:
            return True
        o = ctx.st.parent.get(cont[0], -1)
        cont = (o, ctx.st.pairs[o]) if o >= 0 else None
    return False


def _catalog_size(ctx, cont):
    """How many distinct quoted model ids are in this container, computed once per container."""
    cache = ctx._re_cache.setdefault("catalog", {})
    if cont not in cache:
        cache[cont] = len({m.group("id") for m in MODEL_LIT.finditer(ctx.text, cont[0], cont[1])})
    return cache[cont]


def _union_size(text, a, b):
    """Model ids in the TypeScript union around a literal (`"a" | "b" | ...`), bounded to 4 KB each way."""
    lo = text.rfind(";", max(0, a - 4096), a)
    lo = max(lo, text.rfind("=", max(0, a - 4096), a))
    hi = text.find(";", b, b + 4096)
    seg = text[lo + 1:hi if hi >= 0 else b + 4096]
    if seg.count("|") < LIST_CATALOG_MIN - 1:
        return 0
    return len({m.group("id") for m in MODEL_LIT.finditer(seg)})


KEY_RE = re.compile(r"""["'`]([^"'`\n]{1,200})["'`]\s*:(?!:)""")


def _container_keys(ctx, cont):
    """Quoted keys (`"x":`) anywhere in a container, computed once per container."""
    cache = ctx._re_cache.setdefault("keys", {})
    if cont not in cache:
        cache[cont] = {m.group(1) for m in KEY_RE.finditer(ctx.text, cont[0], cont[1])}
    return cache[cont]


def _literal_reasons(ctx, ext, s, e, final, line_start):
    """Reasons that come from the string literal around the id, not just the text right before it."""
    st, text = ctx.st, ctx.text
    lit = st.string_at(s)
    if not lit:
        return []
    out = []
    a, b = lit
    if ext in detect.JS_EXT and text[a] == "/" and re.search(r"(?:^|[(,=:\[!&|?{};]|\breturn)\s*\Z", text[max(0, a - 20):a]):
        out.append("inside a regular expression (matching, not choosing a model): check what it should match")
    before = text[max(line_start, a - 80):a].rstrip("rRbBuUfF@$")
    if before.rstrip()[-1:] == "(" and PATTERN_CALL.search(before):
        out.append("used as a pattern or prefix (matching, not choosing a model): check what it should match")
    if ext in detect.CODE_EXT:
        # "gpt-5" + "-mini": the id is joined with another string, so the result is a different id.
        head, tail = text[a:s], text[e:b]
        if re.fullmatch(r"[rRbBuUfF@$]{0,2}[\"'`]", head):
            cb = CONCAT_BEFORE.search(text[max(line_start, a - 40):a])
            if cb and ID_CH.match(text[a - len(cb.group(0)) - 1:a - len(cb.group(0))] or " "):
                out.append("joined with another string: the result is a different id")
        if tail in ('"', "'", "`"):
            ca = CONCAT_AFTER.match(text, b)
            if ca and ID_CH.match(text[ca.end():ca.end() + 1] or " "):
                out.append("joined with another string: the result is a different id")
    # Literal["gpt-5", "gpt-5-mini", "o3", ... dozens more]: the list of models a library supports. Renaming
    # one entry drops support for the old name and duplicates the new one. Small lists in an application
    # (a fallback chain, an allow-list of a few ids) stay AUTO.
    cont = st.container(s)
    if cont and text[cont[0]] in "[(" and _catalog_size(ctx, cont) >= LIST_CATALOG_MIN:
        out.append("one of many model names in a list (a catalog of supported models): renaming it drops "
                   "the old name; add the new one instead")
    elif "\n" in text[a:b] and len({m.lower() for m in MODEL_BARE.findall(text, a, b)}) >= CATALOG_MIN:
        out.append("one of several models listed in documentation text (a docstring or multi-line string): "
                   "it describes those models, so the old name may be correct; check it")
    elif ext in detect.JS_EXT and _union_size(text, a, b) >= LIST_CATALOG_MIN:
        out.append("one of many model names in a type union (a catalog of supported models): renaming it "
                   "drops the old name; add the new one instead")
    # {"gpt-5": {...}, "o3": {...}, "gpt-5-mini": {...}}: the id is a key in a table of models (pricing,
    # limits, capabilities). Renaming keys gives the new model the old one's data, and two old keys that map
    # to the same replacement silently overwrite each other, so a person decides.
    if re.match(r"\s*:(?!:)", text[b:b + 8]):
        cont = st.container(s)
        if cont and text[cont[0]] == "{" and _catalog_size(ctx, cont) >= CATALOG_MIN:
            out.append("a key in a table of models (pricing, limits or capabilities): renaming it gives the new "
                       "model the old one's data; add an entry for the new model instead")
    # {"gpt-5": 1.25, "gpt-6.1-sol": 1.5}: renaming the key would create a duplicate key.
    if final and re.match(r"\s*:(?!:)", text[b:b + 8]):
        cont = st.container(s)
        if cont and final in _container_keys(ctx, cont):
            out.append(f"{final} is already a key here: renaming would duplicate it")
    return out


def _in_notebook_output(ctx, pos):
    cont = ctx.st.container(pos)
    o = cont[0] if cont else -1
    while o >= 0:
        if re.search(r'"outputs"\s*:\s*\Z', ctx.text[max(0, o - 30):o]):
            return True
        o = ctx.st.parent.get(o, -1)
    return False


def _overlaps(a, b):
    if a[0] == a[1] and b[0] == b[1]:
        return a[0] == b[0]          # two insertions at the same point
    if a[0] == a[1]:
        return b[0] < a[0] < b[1]    # insertion strictly inside a replaced range
    if b[0] == b[1]:
        return a[0] < b[0] < a[1]
    return a[0] < b[1] and b[0] < a[1]


def resolve_conflicts(findings):
    """Two fixes in one file whose edits overlap (and are not the same edit) can't both be applied.

    The first one (file order) wins; the other becomes REVIEW with the reason. Same edits (e.g. two ids in
    one call both dropping `temperature`) are merged by apply.py. Accepted edits never overlap each other,
    so checking the neighbours in start order is enough: O(n log n).
    """
    starts, accepted = [], []   # parallel, sorted by (start, end)
    for f in findings:
        if not f["auto_fixable"]:
            continue
        bad = None
        for e in f["_edits"]:
            k = bisect.bisect_left(starts, (e[0], e[1]))
            for j in (k - 2, k - 1, k, k + 1):
                if 0 <= j < len(accepted):
                    e2, g = accepted[j]
                    if e2 != e and _overlaps(e, e2):
                        bad = g
                        break
            if bad:
                break
        if bad:
            f["auto_fixable"] = False
            f["review_reason"] = f"its fix overlaps the fix on line {bad['line']}: apply one, then re-run"
            f["changes"], f["_edits"] = [], []
            continue
        for e in f["_edits"]:
            k = bisect.bisect_left(starts, (e[0], e[1]))
            starts.insert(k, (e[0], e[1]))
            accepted.insert(k, (e, f))
