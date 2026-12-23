"""Generate a fresh Cargo project from the Gruntz EDSL definition."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys

from edsl.sharedstate import Machine

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("project", type=Path, help="new or empty Cargo project directory")
parser.add_argument(
    "--machine", type=Path, help="local Machine JSON instead of gruntz_machine.py"
)
args = parser.parse_args()
if args.machine:
    source = args.machine.read_text()
else:
    sys.path.insert(0, os.environ.get("GRUNTZ", str(Path.home() / "teaching/gruntz")))
    from gruntz_machine import make_machine

    source = make_machine().to_json()

machine = Machine.from_json(source)
compiler = machine.compile()
if compiler.native_modules.get("gruntz") != "native":
    raise ValueError("Expected the typed Gruntz machine")
root = compiler.write(args.project)
(root / "machine.json").write_text(machine.to_json())
(root / "examples").mkdir()
for name in ("train", "features"):
    dest = root / "examples" / ("train.rs" if name == "train" else "features/mod.rs")
    dest.parent.mkdir(exist_ok=True)
    shutil.copyfile(Path(__file__).with_name(name + ".rs"), dest)
print(
    json.dumps(
        {
            "project": str(root),
            "machine": machine.name,
            "sha256": hashlib.sha256((root / "machine.json").read_bytes()).hexdigest(),
        }
    )
)
