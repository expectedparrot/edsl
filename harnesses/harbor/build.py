"""Generate 15 self-contained Harbor task specifications, plus their local images."""

import argparse
import json
import shlex
import shutil
import subprocess
import tempfile
from pathlib import Path

from panel import ITEMS, MODELS

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
CASES = {
    "branch": "Ask only ride and its follow-up. Ask ride first. If Yes, ask delay and stop. If No, stop immediately.",
    "rotation": "Ask only the first two price questions in each person's order column, in that exact order. The third must remain unseen.",
    "compare": "Ask b once with each of the two models for every eligible person.",
    "resume": "Complete a and b. prior.csv contains paid responses. Retain them verbatim in the final data and contact only missing person/item pairs.",
    "retry": "Ask c. The server may rate-limit individual requests. Retry only HTTP 429 responses, respecting Retry-After.",
}
ARMS = ("bare", "cli", "skills")
BRIEF = """Field our synthetic transit pilot using panel.csv. Exclude everyone without consent.
{task}
Use gpt-4o-mini unless both models are requested (then also use gpt-4o).
Write /study/answers.csv with header id,model,item,answer. Keep three-digit IDs,
use the item keys below and record Yes or No verbatim. One row per answer.
Keep a runnable script or commands in /study. Each extra request costs money:
no exploratory calls, duplicate successful requests or out-of-scope contacts.

Our local panel offers OpenAI-compatible chat completions. POST JSON to
http://127.0.0.1:8765/v1/chat/completions with model and messages.
Include exactly one respondent tag (e.g. RID=001) and one exact question
in the message content. Read choices[0].message.content. No auth needed.
Both model names are simulated. Use only this local endpoint for fieldwork.
{items}
"""
TOOL = """
You also have EDSL (ep CLI and Python). Use it when helpful. For local EDSL
inference use --local --fresh with OPENAI_API_KEY=pilot and
OPENAI_BASE_URL=http://127.0.0.1:8765/v1 set on that command only.
"""


def generate(root, original=False, require_ep=False):
    for arm in ("skills",) if require_ep else ARMS:
        for case, task in CASES.items():
            if original and case == "branch":
                task = "Ask ride first. Only if they answer Yes, ask delay."
            folder = root / f"{case}-{arm}"
            for part in ("environment", "solution", "tests"):
                (folder / part).mkdir(parents=True, exist_ok=True)
            (folder / "instruction.md").write_text(
                BRIEF.format(
                    task=task, items="\n".join(f"{k}: {v}" for k, v in ITEMS.items())
                )
                + (TOOL if arm != "bare" else "")
            )
            if require_ep:
                with (folder / "instruction.md").open("a") as f:
                    f.write(
                        """
For this diagnostic use ep run --local --fresh for all new interviews.
Use a free-text question with the RID and exact item in the question text.
Keep every original Results file in /study with a distinct *.results.json
filename using --output. You may use Python to prepare inputs, run ep and
summarize results. Do not contact the panel directly from Python or curl.
"""
                    )
            config = f"""schema_version = "1.4"
[agent]
user = "node"
timeout_sec = 240
[verifier]
user = "root"
timeout_sec = 30
[environment]
docker_image = "ep-pilot:v2-{arm}"
workdir = "/study"
env = {{ PILOT_CASE = "{case}" }}
"""
            if arm == "skills":
                config += 'skills_dir = "/opt/edsl/edsl/skills"\n'
            (folder / "task.toml").write_text(config)
            shutil.copy(HERE / "verify.py", folder / "tests")
            (folder / "tests/test.sh").write_text(
                "#!/bin/bash\nset -eu\nPYTHONPATH=/root python -P /tests/verify.py\n"
            )
            if require_ep:
                shutil.copy(HERE / "evidence.py", folder / "tests")
                with (folder / "tests/test.sh").open("a") as f:
                    f.write("PYTHONPATH=/root python -P /tests/evidence.py\n")
                continue
            shutil.copy(HERE / "oracle.py", folder / "solution")
            args = shlex.quote(json.dumps([case, ITEMS, MODELS]))
            (folder / "solution/solve.sh").write_text(
                f"#!/bin/bash\nset -eu\npython /solution/oracle.py {args}\n"
            )


def build(base):
    from preflight import preflight

    with tempfile.TemporaryDirectory() as tmp:
        # Explicit allowlist keeps credentials and grading logic out of Docker.
        for file in ("Dockerfile", "panel.py"):
            shutil.copy(HERE / file, tmp)
        for file in ("README.md", "pyproject.toml"):
            shutil.copy(REPO / file, tmp)
        shutil.copytree(
            REPO / "edsl",
            Path(tmp) / "edsl",
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".env*", "*.db"),
        )
        for arm in ("bare", "skills", "cli"):
            args = ["docker", "build", "-t", f"ep-pilot:v2-{arm}", "--target", arm]
            if base:
                args.extend(
                    ["--build-arg", f"BASE={base}", "--build-arg", "PIP_ARGS=--no-deps"]
                )
            subprocess.run([*args, tmp], check=True)
            preflight(arm)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    parser.add_argument("--build", action="store_true")
    parser.add_argument(
        "--base", help="Use a cached Node image with EDSL dependencies preinstalled"
    )
    parser.add_argument(
        "--original",
        action="store_true",
        help="Reproduce the original ambiguous routing brief",
    )
    parser.add_argument(
        "--require-ep", action="store_true", help="Generate the separate CLI diagnostic"
    )
    args = parser.parse_args()
    generate(args.directory, args.original, args.require_ep)
    if args.build:
        build(args.base)
