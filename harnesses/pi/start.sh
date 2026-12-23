#!/usr/bin/env bash
# Start (or resume) a PI-driven study in Claude Code.
#
#   harnesses/pi/start.sh DEST [--budget USD] [--deadline YYYY-MM-DD] [--intent FILE]
#
# New DEST: copies the template, links EDSL skills, records the intent, sets
#   budget.json (total, starting balance, deadline), and launches the PI kickoff.
# Existing DEST: launches the PI in resume mode.
#
# The Expected Parrot key is taken from EXPECTED_PARROT_API_KEY, then from a
# saved `ep auth login`, then from this repo's .env. It is never written to DEST.
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
repo="$(cd "$here/../.." && pwd)"

dest="" budget="2" deadline="" intent="$here/intents/anchoring.md"
while [ $# -gt 0 ]; do
  case "$1" in
    --budget)   budget="$2"; shift 2 ;;
    --deadline) deadline="$2"; shift 2 ;;
    --intent)   intent="$2"; shift 2 ;;
    -h|--help)  sed -n 2,12p "$0"; exit 0 ;;
    -*)         echo "unknown option: $1" >&2; exit 2 ;;
    *)          dest="$1"; shift ;;
  esac
done
[ -n "$dest" ] || { echo "usage: start.sh DEST [--budget USD] [--deadline YYYY-MM-DD] [--intent FILE]" >&2; exit 2; }
command -v ep >/dev/null     || { echo "ep CLI not found on PATH" >&2; exit 1; }
command -v claude >/dev/null || { echo "claude CLI not found on PATH" >&2; exit 1; }

balance_usd() {
  ep balance 2>/dev/null | python3 -c '
import json, sys
try:
    print(float(json.load(sys.stdin)["data"]["usd"]))
except Exception:
    sys.exit(1)'
}

# Make sure `ep balance` works: the guard hook depends on it.
if ! bal="$(balance_usd)"; then
  if [ -z "${EXPECTED_PARROT_API_KEY:-}" ] && [ -f "$repo/.env" ] \
     && line="$(grep -E '^EXPECTED_PARROT_API_KEY=' "$repo/.env")"; then
    export EXPECTED_PARROT_API_KEY="${line#*=}"
    EXPECTED_PARROT_API_KEY="$(printf '%s' "$EXPECTED_PARROT_API_KEY" | sed -E "s/^[\"']//; s/[\"']\$//")"
  fi
  bal="$(balance_usd)" || { echo "ep balance failed: run 'ep auth login' or export EXPECTED_PARROT_API_KEY" >&2; exit 1; }
fi

if [ -d "$dest" ]; then
  [ -f "$dest/project/brief.md" ] || { echo "refusing: $dest exists but is not a PI study" >&2; exit 1; }
  cd "$dest"
  echo "Resuming study in $(pwd). Balance: \$$bal"
  exec claude "Resume the study. Read project/brief.md, project/budget.json and the end of project/notebook.md, check the latest milestone's log.md, then carry on. Start by telling me in three lines where things stand."
fi

[ -f "$intent" ] || { echo "intent file not found: $intent" >&2; exit 1; }
cp -R "$here/template" "$dest"
cd "$dest"
ep skills install --target .claude/skills --link >/dev/null
cp "$intent" project/intent.md

python3 - "$budget" "$bal" "$deadline" <<'PY'
import json, sys
total, start, deadline = sys.argv[1:4]
path = "project/budget.json"
b = json.load(open(path))
b.update(total_usd=float(total), start_balance_usd=float(start), deadline=deadline or None)
json.dump(b, open(path, "w"), indent=2)
open(path, "a").write("\n")
PY

git init -q && git add -A && git commit -qm "Study scaffold" 2>/dev/null || true

echo "Study created in $(pwd)"
echo "  budget: \$$budget   starting balance: \$$bal   deadline: ${deadline:-none}"
echo "  intent: project/intent.md"
exec claude "Start the kickoff. My intent is in project/intent.md, and the budget and deadline are already set in project/budget.json. Draft project/brief.md from the intent first, then interview me only about what the intent leaves open or ambiguous. Keep it to one round of questions if you can."
