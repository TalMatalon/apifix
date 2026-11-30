"""Provider rules: loading, validation and replacement chains."""
import datetime as dt
import hashlib
import json
import os
import re

RULES_SCHEMA_VERSION = 1
KINDS = ("model", "endpoint")
CODEMOD_KEYS = {"drop_params", "add_params", "require_callee", "required"}


class RulesError(ValueError):
    pass


def _err(path, msg):
    raise RulesError(f"{path}: {msg}")


def validate_file(path, data):
    """Strict schema check. A rules file that doesn't validate is never used."""
    for k in ("provider", "source", "checked", "entries"):
        if k not in data:
            _err(path, f"missing '{k}'")
    if not str(data["source"]).startswith("https://"):
        _err(path, "source must be an https URL")
    try:
        dt.date.fromisoformat(data["checked"])
    except (TypeError, ValueError):
        _err(path, "checked must be YYYY-MM-DD")
    for i, e in enumerate(data["entries"]):
        where = f"entries[{i}]"
        for k in ("shutdown", "kind", "map"):
            if k not in e:
                _err(path, f"{where}: missing '{k}'")
        try:
            dt.date.fromisoformat(e["shutdown"])
        except (TypeError, ValueError):
            _err(path, f"{where}: shutdown must be YYYY-MM-DD")
        if e["kind"] not in KINDS:
            _err(path, f"{where}: kind must be one of {KINDS}")
        if not isinstance(e["map"], dict) or not e["map"]:
            _err(path, f"{where}: map must be a non-empty object")
        for old, new in e["map"].items():
            if not isinstance(old, str) or not old or (new is not None and not isinstance(new, str)):
                _err(path, f"{where}: map entries must be id -> id or null")
        if "review" in e and not isinstance(e["review"], bool):
            _err(path, f"{where}: review must be true/false")
        if e.get("review_if"):
            try:
                re.compile(e["review_if"])
            except re.error as ex:
                _err(path, f"{where}: review_if is not a valid regex ({ex})")
        cm = e.get("codemod")
        if cm is not None:
            if not isinstance(cm, dict) or set(cm) - CODEMOD_KEYS:
                _err(path, f"{where}: codemod keys must be among {sorted(CODEMOD_KEYS)}")


def rule_id(provider, old):
    return f"{provider}:{old}"


def load_rules(path):
    """path is one rules JSON file or a directory of them (one per provider).

    Returns (meta, rules). meta carries the sources, check dates and a content hash of the rule set
    (rules_version) so every report can say exactly which data it used.
    """
    if os.path.isdir(path):
        paths = sorted(os.path.join(path, n) for n in os.listdir(path) if n.endswith(".json"))
    else:
        paths = [path]
    if not paths:
        raise RulesError(f"no rules files in {path}")
    sources, rules, digest = [], [], hashlib.sha256()
    for p in paths:
        with open(p, "rb") as f:
            raw = f.read()
        digest.update(os.path.basename(p).encode() + b"\0" + raw)
        data = json.loads(raw.decode("utf-8"))
        validate_file(p, data)
        sources.append(data)
        for e in data["entries"]:
            for old, new in e["map"].items():
                rules.append({
                    "id": rule_id(data["provider"], old),
                    "old": old, "new": new, "shutdown": e["shutdown"], "kind": e["kind"],
                    "note": e.get("note", ""), "review": bool(e.get("review", False)),
                    "review_if": re.compile(e["review_if"]) if e.get("review_if") else None,
                    "codemod": e.get("codemod"), "provider": data["provider"],
                    "source": data["source"], "checked": data["checked"],
                })
    meta = {
        "provider": "/".join(d["provider"] for d in sources),
        "source": "; ".join(d["source"] for d in sources),
        "sources": [{"provider": d["provider"], "url": d["source"], "checked": d["checked"]} for d in sources],
        "checked": min(d["checked"] for d in sources),
        "rules_version": digest.hexdigest()[:12],
    }
    check_consistency(rules)
    # Longest ids first so "gpt-5-mini-2025-08-07" wins over "gpt-5".
    rules.sort(key=lambda r: (-len(r["old"]), r["old"]))
    return meta, rules


def check_consistency(rules):
    """Duplicate ids with different data, cycles, and chains that end on another retiring id."""
    seen = {}
    for r in rules:
        key = (r["kind"], r["old"])
        if key in seen and (seen[key]["shutdown"], seen[key]["new"]) != (r["shutdown"], r["new"]):
            raise RulesError(f"{r['old']} is listed twice with different dates or replacements")
        seen[key] = r
    models = {r["old"]: r for r in rules if r["kind"] == "model"}
    for r in models.values():
        final, walked, problem = resolve_chain(rules, r["old"], _by_old=models)
        if problem == "cycle":
            raise RulesError(f"replacement cycle starting at {r['old']}")


def resolve_chain(rules, model_id, _by_old=None):
    """Follow replacement chains (A -> B, and B retires later -> C).

    Returns (final_id or None, rules walked, problem). problem is None, "cycle" or "no-replacement".
    Every rule walked is returned, so review flags and codemods of each step are kept.
    """
    by_old = _by_old if _by_old is not None else {r["old"]: r for r in rules if r["kind"] == "model"}
    walked, cur, seen = [], model_id, set()
    while cur in by_old:
        if cur in seen:
            return None, walked, "cycle"
        seen.add(cur)
        r = by_old[cur]
        walked.append(r)
        if r["new"] is None:
            return None, walked, "no-replacement"
        cur = r["new"]
    return cur, walked, None
