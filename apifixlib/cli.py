"""Command line.

  apifix scan  <repo> [--before DATE] [--format text|json|github|markdown] [--only-files F...]
  apifix fix   <repo> [--before DATE] [--dry-run] [--diff] [--journal PATH]
  apifix undo  <repo> [--journal PATH] [FILE ...]
  apifix rules [--format text|json]                 # data sources, check dates, staleness

Exit codes:
  0  nothing will break, and every wanted file was scanned
  1  findings (scan), or files skipped during fix
  2  usage error, bad rules data, or a crash
  3  no findings, but some files could not be scanned (the result is incomplete)
`scan` never writes. `fix` writes only AUTO-FIX edits, and only inside <repo>.
"""
import argparse
import datetime as dt
import io
import json
import os
import sys

from . import __version__, apply, discover, plan, report
from .rules import RulesError, load_rules

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RULES_DIR = os.path.join(HERE, "rules")
STALE_DAYS = 14


def _date(s):
    try:
        return dt.date.fromisoformat(s).isoformat()
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a date (YYYY-MM-DD): {s!r}")


def parser():
    ap = argparse.ArgumentParser(prog="apifix", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--version", action="version", version=f"apifix {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p):
        p.add_argument("repo")
        p.add_argument("--before", type=_date, help="only shutdowns on or before this date (YYYY-MM-DD)")
        p.add_argument("--rules", default=RULES_DIR, help=argparse.SUPPRESS)
        p.add_argument("--today", type=_date, help=argparse.SUPPRESS)
        p.add_argument("--only-files", nargs="+", metavar="FILE",
                       help="scan only these repo-relative paths (e.g. the files a PR changed)")

    s = sub.add_parser("scan", help="report what will break; never writes")
    common(s)
    s.add_argument("--format", choices=["text", "json", "github", "markdown"], default="text")
    s.add_argument("--json", action="store_true", help="same as --format json")

    f = sub.add_parser("fix", help="apply the AUTO-FIX items in place")
    common(f)
    f.add_argument("--dry-run", action="store_true", help="show what would change; write nothing")
    f.add_argument("--diff", action="store_true", help="print a unified diff of the changes")
    f.add_argument("--journal", help="where to record changes for `undo` (default: .git/apifix-journal.json)")
    f.add_argument("--changed-list", help="write the changed files (repo-relative, one per line) to this file")

    u = sub.add_parser("undo", help="restore files changed by the last `fix`")
    u.add_argument("repo")
    u.add_argument("--journal")
    u.add_argument("files", nargs="*")

    r = sub.add_parser("rules", help="show rule sources, check dates and staleness")
    r.add_argument("--rules", default=RULES_DIR, help=argparse.SUPPRESS)
    r.add_argument("--format", choices=["text", "json"], default="text")
    r.add_argument("--today", type=_date, help=argparse.SUPPRESS)
    return ap


def _scan(a):
    meta, rules = load_rules(a.rules)
    if not os.path.isdir(a.repo):
        raise SystemExit(_fail(f"not a directory: {a.repo}"))
    today = dt.date.fromisoformat(a.today) if a.today else dt.date.today()
    skipped = []
    only = {p.replace(os.sep, "/").removeprefix("./") for p in a.only_files} if a.only_files else None
    findings = plan.scan(a.repo, rules, a.before, today=today, skipped=skipped, only=only)
    return meta, findings, skipped, today


def _fail(msg):
    print(f"apifix: error: {report.clean(msg)}", file=sys.stderr)
    return 2


def cmd_scan(a):
    meta, findings, skipped, _ = _scan(a)
    fmt = "json" if a.json else a.format
    if fmt == "json":
        report.json_report(findings, meta, skipped=skipped)
    elif fmt == "markdown":
        report.markdown_report(findings, meta, skipped=skipped)
    elif fmt == "github":
        report.github_output(findings, meta, a.repo, skipped=skipped)
    else:
        report.report(findings, meta, skipped=skipped)
    if findings:
        return 1
    return 3 if discover.incomplete(skipped) else 0


def cmd_fix(a):
    meta, findings, skipped, _ = _scan(a)
    journal = a.journal or (None if a.dry_run else apply.default_journal(a.repo))
    res = apply.apply_plan(a.repo, findings, dry_run=a.dry_run, journal=journal)
    if a.diff:
        report.unified_diff(res["diffs"])
    if a.changed_list and not a.dry_run:
        with open(a.changed_list, "w", encoding="utf-8") as fh:
            fh.writelines(f + "\n" for f in res["files"])
    verb = "Would rewrite" if a.dry_run else "Rewrote"
    print(f"{verb} {len(res['applied'])} call sites in {len(res['files'])} files.")
    if res["journal"]:
        print(f"Undo with: apifix undo {report.clean(a.repo)}" +
              (f" --journal {report.clean(res['journal'])}" if a.journal else ""))
    for s in res["skipped"]:
        print("  not changed: " + report.clean(f"{s['path']}: {s['reason']}"))
    review = [f for f in findings if not f["auto_fixable"]]
    if review:
        print("Items marked REVIEW were left for a person:")
        report.report(review, meta)
    if skipped:
        print(f"{len(skipped)} files were not scanned; see `apifix scan --format json`.")
    return 1 if res["skipped"] else 0


def cmd_undo(a):
    journal = a.journal or apply.default_journal(a.repo)
    if not journal or not os.path.isfile(journal):
        return _fail("no journal found; pass --journal PATH")
    restored, skipped = apply.undo(a.repo, journal, set(a.files) if a.files else None)
    print(f"Restored {len(restored)} files.")
    for s in skipped:
        print("  not restored: " + report.clean(f"{s['path']}: {s['reason']}"))
    return 1 if skipped else 0


def cmd_rules(a):
    meta, rules = load_rules(a.rules)
    today = dt.date.fromisoformat(a.today) if a.today else dt.date.today()
    rows = []
    for s in meta["sources"]:
        age = (today - dt.date.fromisoformat(s["checked"])).days
        rows.append({**s, "age_days": age, "stale": age > STALE_DAYS,
                     "rules": sum(r["provider"] == s["provider"] for r in rules)})
    if a.format == "json":
        json.dump({"rules_version": meta["rules_version"], "sources": rows}, sys.stdout, indent=2)
        print()
    else:
        print(f"rules {meta['rules_version']} (apifix {__version__})")
        for r in rows:
            flag = f"  STALE: older than {STALE_DAYS} days, re-check the source" if r["stale"] else ""
            print(f"  {r['provider']}: {r['rules']} ids, checked {r['checked']} ({r['age_days']}d ago) {r['url']}{flag}")
    return 1 if any(r["stale"] for r in rows) else 0


def main(argv=None):
    try:
        a = parser().parse_args(argv)
    except SystemExit as e:
        return 2 if e.code not in (0, None) else 0
    try:
        return {"scan": cmd_scan, "fix": cmd_fix, "undo": cmd_undo, "rules": cmd_rules}[a.cmd](a)
    except RulesError as e:
        return _fail(f"rules data is invalid: {e}")
    except SystemExit as e:
        return e.code if isinstance(e.code, int) else 2
    except (OSError, ValueError) as e:
        return _fail(str(e))
