"""apifix: find and fix code that uses AI models and endpoints that are being retired.

Pipeline (each stage is its own module, and every output reads the same Finding objects):

  rules.py     load + validate provider rules, resolve replacement chains
  discover.py  walk the repo safely (no symlinks, no special files, limits), say why files were skipped
  detect.py    find exact id tokens and classify their context (call argument, string, comment, docs)
  codemod.py   plan argument-level edits for one call (drop / add parameters), or refuse with a reason
  plan.py      turn matches into Findings with an action (auto-fix / review) and a change plan
  apply.py     check file state, apply the plan atomically, validate syntax, keep an undo journal
  report.py    text / json / github / markdown output, all escaped for their channel
  cli.py       command line
"""
__version__ = "1.0.0"
SCHEMA_VERSION = 1  # bump on any breaking change to the JSON output; additive fields don't bump it
