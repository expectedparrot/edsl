#!/usr/bin/env bash
# Create a PI-driven study folder: ./new_project.sh ~/studies/my-study
set -euo pipefail
dest="${1:?usage: new_project.sh DEST_DIR}"
[ -e "$dest" ] && { echo "refusing: $dest already exists" >&2; exit 1; }
here="$(cd "$(dirname "$0")" && pwd)"
cp -R "$here/template" "$dest"
ep skills install --target "$dest/.claude/skills" --link >/dev/null
echo "Created $dest. Next: cd \"$dest\" && claude"
