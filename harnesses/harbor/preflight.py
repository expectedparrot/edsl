"""Exercise each built image as Harbor's Codex user in a login shell."""

import json
import subprocess


def docker(*args):
    return subprocess.check_output(["docker", *args], text=True, timeout=90).strip()


def preflight(arm):
    image = f"ep-pilot:v2-{arm}"
    container = docker("run", "-d", "--rm", "-e", "PILOT_CASE=branch", image)
    try:

        def shell(command):
            return docker(
                "exec",
                "--user",
                "node",
                container,
                "/bin/bash",
                "-lc",
                "set -eu\n" + command,
            )

        shell(
            "codex --version | grep 0.175.0; python3 -c 'import openai'; test ! -r /root/panel.py"
        )
        if arm == "bare":
            shell(
                """if command -v ep; then exit 1; fi
python3 -c 'import importlib.util; assert not importlib.util.find_spec("edsl")'"""
            )
            print(arm, "no ep or EDSL")
            return
        shell("python3 -c 'import edsl'; command -v ep")
        check = "test -r" if arm == "skills" else "test ! -r"
        shell(check + " /opt/edsl/edsl/skills/edsl-run/SKILL.md")
        receipt = json.loads(
            shell(
                """OPENAI_API_KEY=pilot OPENAI_BASE_URL=http://127.0.0.1:8765/v1 ep run --local --fresh --question 'RID=001 Did you ride the bus last week?' --model gpt-4o-mini --output proof.json"""
            )
        )
        result = json.loads(
            shell("ep results select --file proof.json --column answer.q0")
        )
        if any(r["status"] != "ok" or r.get("warnings") for r in [receipt, result]):
            raise RuntimeError(receipt, result)
        calls = json.loads(docker("exec", container, "cat", "/root/ledger"))
        if calls != [200, ["001", "gpt-4o-mini", "ride"]] or result["data"]["data"] != [
            {"answer.q0": "Yes"}
        ]:
            raise RuntimeError(calls, result)
        print(arm, "verified HTTP request and reopened EDSL answer")
    finally:
        docker("stop", "-t", "1", container)


if __name__ == "__main__":
    from build import ARMS

    for arm in ARMS:
        preflight(arm)
