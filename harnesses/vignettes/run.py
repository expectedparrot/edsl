"""Materialize the original case catalog as Harbor tasks, with private snapshots."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from build import HERE, ROOT, IMAGE, fingerprint, git

AGENTS = {
    "codex": "vignette_agent:ResearchCodex",
    "pi": "panel_agents:ResearchPi",
    "opencode": "panel_agents:ResearchOpenCode",
    "claude": "panel_agents:ResearchClaude",
}
PANEL_IMAGE = "ep-vignettes:panel"

RESULTS_PANEL = [
    "clinic-household-flow",
    "clinic-wait-reversal",
    "kiosk-comment-rates",
    "library-priorities",
    "pickup-model-agreement",
    "pickup-unpack-first",
    "rider-debrief-quotes",
    "rider-pass-switches",
    "service-desk-written-remarks",
    "shuttle-shortlist",
    "site-coverage",
    "weekend-pickup-calibration",
]

AUTHORING = [
    "bakery-exit",
    "library-tradeoffs",
    "bus-pass-routing",
    "library-service-ratings",
    "missed-bus-interview",
    "depot-forecast",
    "repair-triage",
    "transit-reliability",
    "delivery-auditor",
    "museum-ballot",
    "ferry-interview-guide",
    "repair-intake-pages",
]


def catalog(path):
    sys.path.insert(0, str(path))
    import evaluate

    if evaluate.ROOT != path:
        raise ValueError("Wrong evaluation source")
    return evaluate


def generate(ev, work, name, image=IMAGE):
    case = work / "private" / name
    shutil.copytree(ev.CASES / name, case, ignore=shutil.ignore_patterns("__pycache__"))
    messages = ev.messages_for(case)
    task = work / "tasks" / name
    env = task / "environment"
    packet = env / "packet"
    packet.mkdir(parents=True)
    service = env / "service"
    service.mkdir()
    shutil.copy(HERE / "start.py", service)
    remote = (case / "remote-job.json").exists()
    if remote:
        shutil.copy(ev.ROOT / "remote_job_fixture.py", case)
        for f in ["remote_job_fixture.py", "remote-job.json"]:
            shutil.copy(case / f, service)
    schedule = {}
    if (case / "fixture-turns.json").exists():
        from turn_fixtures import TurnFixtures

        schedule = TurnFixtures(case, len(messages)).schedule
    for f in (case / "fixtures").rglob("*"):
        if f.is_file():
            rel = f.relative_to(case / "fixtures")
            turn = schedule.get(rel, 1)
            dest = (packet if turn == 1 else work / "late" / name / str(turn)) / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(f, dest)
    compose = (HERE / "docker-compose.yaml").read_text()
    (env / "docker-compose.yaml").write_text(compose.replace(IMAGE, image))
    (work / "scripts").mkdir(exist_ok=True)
    ev.write(work / "scripts" / f"{name}.json", dict(messages=messages, remote=remote))
    (task / "instruction.md").write_text(messages[0]["content"] + "\n")
    (task / "task.toml").write_text(f'''schema_version = "1.4"
[agent]
user = "node"
timeout_sec = {900 * len(messages)}
[environment]
docker_image = "{image}"
workdir = "/study"
skills_dir = "/opt/edsl/edsl/skills"
[verifier]
user = "root"
timeout_sec = 90
''')
    tests = task / "tests"
    tests.mkdir()
    shutil.copy(HERE / "collect.py", tests)
    (tests / "test.sh").write_text(
        "#!/bin/bash\nset -eu\npython -I /tests/collect.py\n"
    )
    return ev.case_digest(case)


def mount_guidance(work, names, revision):
    """Vary only the router and Results guide in otherwise identical containers."""
    hashes = {}
    for skill in ("expectedparrot", "edsl-results"):
        path = f"edsl/skills/{skill}/SKILL.md"
        if revision == "working":
            content = (ROOT / path).read_bytes()
        else:
            source = path
            if skill == "expectedparrot" and not git("ls-tree", revision, "--", path):
                source = "edsl/skills/edsl-harness/SKILL.md"
            content = git("show", f"{revision}:{source}")
        hashes[skill] = hashlib.sha256(content).hexdigest()
        for name in names:
            env = work / "tasks" / name / "environment"
            filename = f"{skill}.md"
            (env / filename).write_bytes(content)
            compose = env / "docker-compose.yaml"
            text = compose.read_text()
            marker = "      - ./packet:/packet:ro"
            if text.count(marker) != 1:
                raise ValueError("Expected a single input packet mount")
            mount = f"      - ./{filename}:/opt/edsl/{path}:ro"
            compose.write_text(text.replace(marker, marker + "\n" + mount))
    return hashes


def upload_graded(work):
    """Use the Harbor environment only for locally opted-in benchmark runs."""
    runs = HERE / "runs"
    setting = runs / ".private-hub"
    if not work.is_relative_to(runs) or not setting.is_file():
        return
    org = setting.read_text().strip()
    if not org:
        raise ValueError(f"Expected a Harbor organization in {setting}")
    subprocess.run(
        [
            str(ROOT.parent / "evals/.venv/bin/python"),
            str(HERE / "private_hub.py"),
            "--org",
            org,
            str(work),
        ],
        check=True,
    )


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("action", choices=["prepare", "run", "grade"])
    ap.add_argument("output", type=Path)
    ap.add_argument("--catalog", type=Path, default=ROOT.parent / "harness-evaluation")
    ap.add_argument("--model")
    ap.add_argument("--harness", choices=AGENTS, default="codex")
    ap.add_argument("--panel-image", action="store_true")
    ap.add_argument("--parallel", type=int, default=4)
    ap.add_argument(
        "--no-upload",
        action="store_true",
        help="Keep this grade local even if private Hub uploads are configured.",
    )
    ap.add_argument(
        "--guidance",
        help="Mount router and Results skills from a Git revision or 'working'",
    )
    opts = ap.add_mutually_exclusive_group()
    opts.add_argument("--case", action="append")
    opts.add_argument("--all", action="store_true")
    opts.add_argument(
        "--results-panel",
        action="store_true",
        help="Use the 12 single-turn Results cases",
    )
    args = ap.parse_args()
    work = args.output.resolve()
    ev = catalog(args.catalog.resolve())
    if args.parallel < 1:
        ap.error("--parallel must be positive")
    if args.action == "grade":
        from review import grade

        grade(ev, work, args.parallel)
        if not args.no_upload:
            upload_graded(work)
        return
    ids = ev.read(ev.ROOT / "catalog.json")["numbers"]
    default_cases = (
        RESULTS_PANEL if args.results_panel or args.harness != "codex" else AUTHORING
    )
    names = list(ids) if args.all else (args.case or default_cases)
    if set(names) - set(ids) or len(set(names)) != len(names):
        ap.error("Unknown or duplicate case")
    image = (
        PANEL_IMAGE
        if args.panel_image or args.harness != "codex" or args.results_panel
        else IMAGE
    )
    provider = "anthropic" if args.harness == "claude" else "openai"
    model = args.model or (
        "claude-sonnet-5-5" if provider == "anthropic" else "gpt-6-luna"
    )
    meta = ev.edsl_provenance(ROOT)
    meta.update(candidate=args.harness, candidate_provider=provider)
    if args.action == "run":
        info = json.loads(
            subprocess.check_output(["docker", "image", "inspect", image])
        )[0]
        meta["source_sha256"] = fingerprint()
        if (
            info["Config"]["Labels"].get("edsl.source") != meta["source_sha256"]
            or info["Config"]["Labels"].get("org.expectedparrot.edsl.revision")
            != meta["edsl_revision"]
        ):
            ap.error("EDSL source changed. Run build.py first.")
        meta["container_image_id"] = info["Id"]
    work.mkdir(parents=True)
    tasks = {n: generate(ev, work, n, image) for n in names}
    if args.guidance:
        revision = args.guidance
        if revision != "working":
            revision = (
                git("rev-parse", "--verify", "--end-of-options", revision + "^{commit}")
                .decode()
                .strip()
            )
        meta["guidance_revision"] = revision
        meta["guidance_sha256"] = mount_guidance(work, names, revision)
    ev.write(work / "plan.json", dict(tasks=tasks, model=model, **meta))
    print(f"Prepared {len(tasks)} Harbor tasks.", flush=True)
    if args.action == "prepare":
        return
    env = dict(os.environ, PYTHONPATH=str(HERE))
    options = []
    if args.harness == "codex":
        env.setdefault("CODEX_AUTH_JSON_PATH", str(Path.home() / ".codex/auth.json"))
        options = ["--ak", "web_search=disabled"]
    else:
        key = provider.upper() + "_API_KEY"
        if not env.get(key):
            from dotenv import dotenv_values

            env[key] = dotenv_values(ROOT / ".env", interpolate=False).get(key) or ""
        if not env[key]:
            ap.error(f"Missing {key}")
    subprocess.run(
        [
            str(Path(sys.executable).parent / "harbor"),
            "run",
            "-p",
            str(work / "tasks"),
            "-o",
            str(work / "jobs"),
            "--job-name",
            "vignettes",
            "--no-force-build",
            "-n",
            str(args.parallel),
            "--agent",
            AGENTS[args.harness],
            "-m",
            provider + "/" + model,
            "--ak",
            "skip_install=true",
            *options,
        ],
        env=env,
        check=True,
    )


if __name__ == "__main__":
    main()
