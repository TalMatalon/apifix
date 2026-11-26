"""Find exact model-id / endpoint tokens and say what kind of text each one sits in."""
import bisect
import re

# A model id is a whole token. Allowed before it: start, quotes, spaces, "/" and ":" (provider prefixes such as
# "openai/gpt-5", "openai:gpt-5"). Not allowed: id characters or "." (Bedrock "anthropic.claude-...").
LEFT = r"(?:(?<![A-Za-z0-9_.\-])|(?<=\\[ntr])|(?<=:-))"  # "\ngpt-5" (escape) and "${VAR:-gpt-5}" are boundaries
# Not allowed after it: id characters, "@" (Vertex "claude-...@20250929") or a "." that continues an id
# ("gpt-5.1"). A sentence-ending "." is fine.
# An id followed by `-${x}` / `_{x}` / `-%s` is matched too (it is the start of an id built at runtime); plan.py
# turns those into REVIEW.
RIGHT = r"(?:(?![A-Za-z0-9_\-@]|\.[A-Za-z0-9])|(?=[-_](?:\$\{|\{|#\{|%[sd(])))"
INLINE_IGNORE = re.compile(r"apifix:\s*ignore")

HASH_COMMENT_EXT = {".py", ".pyi", ".rb", ".sh", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf", ".env",
                    ".ex", ".exs", ".properties", ".tf", ".tfvars", ".hcl", ".dockerfile"}
JS_EXT = {".js", ".ts", ".tsx", ".jsx", ".mjs", ".cjs", ".mts", ".cts", ".vue", ".svelte"}
# Languages where an unquoted id in code is an identifier (a variable named `o3`), not a model id.
CODE_EXT = JS_EXT | {".py", ".pyi", ".go", ".rb", ".java", ".kt", ".kts", ".scala", ".cs", ".php", ".rs",
                     ".swift", ".dart", ".ex", ".exs"}
# Languages with triple-quoted strings ("""...""") and raw strings.
TRIPLE_QUOTE_EXT = {".py", ".pyi", ".kt", ".kts", ".scala", ".swift", ".java", ".dart", ".ex", ".exs", ".jl", ".toml",
                    ".gradle"}
RUST_RAW = re.compile(r'r(#*)"')
SWIFT_RAW = re.compile(r'(#+)"')


def _idch(c):
    return c.isalnum() or c == "_"


IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")


def pattern_for(rule):
    if rule["kind"] == "endpoint":
        old = rule["old"]
        if old.startswith("/"):
            # "/v1/prompts", ".../api/v1/prompts" and a relative "v1/prompts" joined to a base URL.
            return re.compile(r"(?:(?<=/)|(?<![A-Za-z0-9_\-./]))" + re.escape(old[1:]) + r"(?![A-Za-z0-9_\-])")
        return re.compile(r"(?<![A-Za-z0-9_\-])" + re.escape(old) + r"(?![A-Za-z0-9_\-])")
    return re.compile(LEFT + re.escape(rule["old"]) + RIGHT)


class Structure:
    """Strings, comments and brackets of one file, found in a single linear pass.

    Not a parser: it knows quotes (incl. Python triple quotes, JS template literals and regex literals),
    line and block comments, and bracket nesting. That is enough to find the argument list around a token
    and to tell a string from a comment from code.
    """

    def __init__(self, text, ext):
        self.text = text
        self.ext = ext
        self.pairs = {}        # open offset -> close offset
        self.parent = {}       # open offset -> enclosing open offset (or -1)
        self.commas = {}       # open offset -> top-level comma offsets
        self.opens = []        # sorted open offsets
        self.strings = []      # (start, end) incl. quotes, sorted
        self.comments = []     # (start, end), sorted
        self.unmatched = 0
        self._scan()
        self._sstarts = [s for s, _ in self.strings]
        self._cstarts = [s for s, _ in self.comments]

    def _scan(self):
        text, ext, n = self.text, self.ext, len(self.text)
        hash_c = ext in HASH_COMMENT_EXT
        slash_c = not hash_c and ext not in {".json", ".ipynb", ".md", ".txt"}
        js = ext in JS_EXT
        stack, i, prev_sig, prev2 = [], 0, "", ""
        no_regex_until = -1   # a regex-literal scan failed at this line end: no later `/` on the line can close
        while i < n:
            c = text[i]
            if c == "r" and ext == ".rs" and (m := RUST_RAW.match(text, i)) and (i == 0 or not _idch(text[i - 1])):
                end = text.find('"' + m.group(1), m.end())
                j = n if end < 0 else end + 1 + len(m.group(1))
                self.strings.append((i, j))
                i, prev_sig = j, "s"
                continue
            if c == "#" and ext == ".swift" and (m := SWIFT_RAW.match(text, i)):
                end = text.find('"' + m.group(1), m.end())
                j = n if end < 0 else end + 1 + len(m.group(1))
                self.strings.append((i, j))
                i, prev_sig = j, "s"
                continue
            if c in "\"'`":
                if c != "`" and ext in TRIPLE_QUOTE_EXT and text.startswith(c * 3, i) and (
                        c == '"' or ext in (".py", ".pyi")):
                    j = text.find(c * 3, i + 3)
                    j = n if j < 0 else j + 3
                else:
                    j = i + 1
                    while j < n and text[j] != c:
                        if text[j] == "\\":
                            j += 1
                        elif text[j] == "\n" and c != "`":
                            break
                        j += 1
                    j = min(n, j + 1)
                self.strings.append((i, j))
                i, prev_sig = j, "s"
                continue
            if (c == "#" and hash_c) or (slash_c and text.startswith("//", i)):
                j = text.find("\n", i)
                j = n if j < 0 else j
                self.comments.append((i, j))
                i = j
                continue
            if slash_c and text.startswith("/*", i):
                j = text.find("*/", i + 2)
                j = n if j < 0 else j + 2
                self.comments.append((i, j))
                i = j
                continue
            postfix = prev_sig in "+-" and prev2 == prev_sig  # `n++ / 2` is a division
            if js and c == "/" and i > no_regex_until and not postfix and (
                    prev_sig == "" or prev_sig in "(,=:[!&|?{};+-*%<>~^"):
                j, in_class = i + 1, False
                while j < n and text[j] != "\n":
                    if text[j] == "\\":
                        j += 2
                        continue
                    if text[j] == "[":
                        in_class = True
                    elif text[j] == "]":
                        in_class = False
                    elif text[j] == "/" and not in_class:
                        break
                    j += 1
                if j < n and text[j] == "/":
                    self.strings.append((i, j + 1))
                    i, prev_sig = j + 1, "s"
                    continue
                no_regex_until = j
            if c in "([{":
                self.parent[i] = stack[-1] if stack else -1
                stack.append(i)
                self.commas[i] = []
                self.opens.append(i)
            elif c in ")]}":
                if stack and "([{"[")]}".index(c)] == text[stack[-1]]:
                    self.pairs[stack.pop()] = i
                else:
                    self.unmatched += 1
            elif c == "," and stack:
                self.commas[stack[-1]].append(i)
            if not c.isspace():
                prev2, prev_sig = (prev_sig if text[i - 1:i] == prev_sig else ""), c
            i += 1
        self.unmatched += len(stack)
        for o in stack:  # unclosed: treat as running to the end
            self.pairs[o] = n

    @staticmethod
    def _inside(spans, starts, pos):
        k = bisect.bisect_right(starts, pos) - 1
        return spans[k] if k >= 0 and spans[k][0] <= pos < spans[k][1] else None

    def string_at(self, pos):
        return self._inside(self.strings, self._sstarts, pos)

    def comment_at(self, pos):
        return self._inside(self.comments, self._cstarts, pos)

    def context(self, pos):
        if self.comment_at(pos):
            return "comment"
        if self.string_at(pos):
            return "string"
        return "code"

    def container(self, pos):
        """Innermost bracket that contains pos: (open, close) or None."""
        k = bisect.bisect_left(self.opens, pos) - 1
        if k < 0:
            return None
        o = self.opens[k]
        while o >= 0 and not (o < pos < self.pairs.get(o, -1)):
            o = self.parent.get(o, -1)
        return (o, self.pairs[o]) if o >= 0 else None


def find_matches(lines, compiled):
    """Yield (lineno, line_start_offset, match, rule) for every non-overlapping id token.

    Longer ids win (rules are sorted longest first); lines with `apifix: ignore` are skipped.
    """
    offset = 0
    for i, line in enumerate(lines, 1):
        start, offset = offset, offset + len(line) + 1
        if not line or INLINE_IGNORE.search(line):
            continue
        claimed = None
        for rule, pat, first in compiled:
            if first not in line:  # cheap prefilter
                continue
            for m in pat.finditer(line):
                if claimed is None:
                    claimed = bytearray(len(line))
                if any(claimed[m.start():m.end()]):
                    continue
                claimed[m.start():m.end()] = b"\1" * (m.end() - m.start())
                yield i, start, m, rule


def url_around(line, s, e):
    """True when the match sits inside a URL token (http://.../models/gpt-5)."""
    a = s
    while a > 0 and not line[a - 1].isspace() and line[a - 1] not in "\"'`()<>[]{},":
        a -= 1
    return "://" in line[a:s]


def provider_prefix(line, s):
    m = re.search(r"([A-Za-z_][\w\-]*)[/:]\Z", line[:s])
    return m.group(1) if m else None
