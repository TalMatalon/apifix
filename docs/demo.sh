#!/usr/bin/env bash
# apifix demo: success, safe refusal, failure and recovery. Run from the repo root: bash docs/demo.sh
set -u
APIFIX_DIR=$(pwd); APIFIX="python3 -I $APIFIX_DIR/apifix.py"
D=$(mktemp -d); trap 'rm -rf "$D" "$D.out" "$D.py"' EXIT
mkdir -p "$D/.git" "$D/src" "$D/config"
cat > "$D/src/agent.py" <<'PY'
from openai import OpenAI
from anthropic import Anthropic

client, claude = OpenAI(), Anthropic()

def research(q):
    return client.responses.create(
        model="o3-pro",
        input=q,
    )

def summarize(text):
    return claude.messages.create(
        model="claude-sonnet-4-5",
        max_tokens=512,
        temperature=0.2,  # deterministic
        messages=[{"role": "user", "content": text}],
    )

def ask(prompt, model="claude-sonnet-4-5", temperature=0.7):   # a function definition: never edited
    return claude.messages.create(model=model, max_tokens=256, temperature=temperature,
                                  messages=[{"role": "user", "content": prompt}])

def tuned(q, **options):                                          # options may carry temperature
    return claude.messages.create(model="claude-sonnet-4-5", max_tokens=99, **options)
PY
printf 'summarizer: gpt-5-mini\nlegacy_prompts_endpoint: /v1/prompts\n' > "$D/config/models.yaml"
printf 'MODEL = "gpt-5"\n' > "$D/src/settings.py"
printf 'MODEL = "gpt-5"\n\xff\xfe legacy bytes\n' > "$D/src/legacy.py"   # not UTF-8: cannot be scanned

step() { printf '\n$ %s\n' "$*" | sed "s#$D#<repo>#g; s#$APIFIX_DIR/##g"; "$@" > "$D.out" 2>&1; rc=$?; sed "s#$D#<repo>#g" "$D.out"; echo "(exit $rc)"; }
cd "$D"
echo "## 1. Scan (never writes)"
step $APIFIX scan .
echo; echo "## 2. Preview the fix"
step $APIFIX fix . --dry-run --diff
echo; echo "## 3. Failure: the scan is incomplete (exit 3 when nothing else is found), and says why"
step $APIFIX scan . --only-files src/legacy.py
echo; echo "## 4. Failure during fix: a person edits a file between the scan and the write"
cat > "$D.py" <<PY
import sys; sys.path.insert(0, "$APIFIX_DIR")
import apifix, datetime as dt
meta, rules = apifix.load_rules("$APIFIX_DIR/rules")
findings = apifix.scan(".", rules, today=dt.date(2026, 11, 26))
open("src/settings.py", "a").write("TIMEOUT = 30  # added by a person after the scan\n")
res = apifix.apply_plan(".", findings, journal=".git/apifix-journal.json")
print("written:", res["files"])
for s in res["skipped"]:
    print("not changed:", s["path"], "-", s["reason"])
PY
step python3 -I "$D.py"
step cat src/settings.py
echo; echo "## 5. Recovery: re-run. Only what is left is changed; files already fixed are not touched again"
step $APIFIX fix .
step cat src/settings.py
echo; echo "## 6. Undo restores exactly what apifix wrote in the last run"
step $APIFIX undo .
step cat src/settings.py
