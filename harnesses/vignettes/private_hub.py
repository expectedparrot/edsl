"""Publish a graded copy of a vignette job to a private Harbor organization."""

import argparse
import asyncio
import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import tempfile
import uuid
import zipfile

from build import ROOT
from dashboard import collect, mirror_job, read, save

HARBOR = ROOT.parent / "evals/.venv/bin"
SECRET = re.compile(
    rb"\bsk-[\w-]{20,}|gh[pousr]_\w{24,}|\bAKIA[A-Z0-9]{16}|-----BEGIN [A-Z ]*PRIVATE KEY"
    rb"|Bearer [\w.-]{18,}|eyJ[\w-]{12,}\.eyJ[\w-]{10,}"
    rb"""|(?:api_key|access_token|password|secret_key)["' ]*[:=]\s*["'][^"'\s]{12,}""",
    re.I,
)


def scan(data, name, secrets, depth=0):
    if depth > 5 or SECRET.search(data) or any(s in data for s in secrets):
        raise ValueError(f"Review sensitive content before upload: {name}")
    if data.startswith(b"PK\x03\x04"):
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            for member in archive.infolist():
                scan(archive.read(member), name, secrets, depth + 1)


def visible_trace(trace, transcript):
    # Rebuild from the same visible events the grader saw, including resumed turns.
    steps = []
    for event in transcript:
        role = event["role"]
        if role == "toolResult":
            call = steps[-1]["tool_calls"][0]
            if call["tool_call_id"] != event["id"]:
                raise ValueError("Tool result out of order")
            steps[-1]["observation"] = {
                "results": [
                    dict(
                        source_call_id=event["id"],
                        content=event["text"],
                        extra={"is_error": event["error"]},
                    )
                ]
            }
            continue
        step = dict(
            step_id=len(steps) + 1,
            source="user" if role == "user" else "agent",
            message=event.get("text") or "",
        )
        if role == "tool_call":
            step["tool_calls"] = [
                dict(
                    tool_call_id=event["id"],
                    function_name=event["name"],
                    arguments=event["args"],
                )
            ]
        elif role not in ("assistant", "user"):
            raise ValueError("Unexpected transcript event")
        steps.append(step)
    agent = {
        k: trace["agent"][k]
        for k in ("name", "version", "model_name")
        if k in trace["agent"]
    }
    metrics = {
        k: v for k, v in trace["final_metrics"].items() if k.startswith("total_")
    }
    metrics["total_steps"] = len(steps)
    return dict(
        schema_version="ATIF-v1.7",
        session_id=trace.get("session_id"),
        agent=agent,
        steps=steps,
        final_metrics=metrics,
    )


def stage(batch, root, secrets):
    from harbor.models.trajectories.trajectory import Trajectory

    plan = read(batch / "plan.json")
    rows = collect(batch, {})
    if not rows or {row["case"] for row in rows} != set(plan["tasks"]):
        raise ValueError("Expected one grade for every planned task")
    src = batch / "jobs/vignettes"
    raw = read(src / "result.json")
    if not raw["finished_at"] or raw["n_total_trials"] != len(rows):
        raise ValueError("Incomplete Harbor job")
    for row in rows:
        record = batch / "records" / row["case"]
        if read(record / "run.json")["case_sha256"] != plan["tasks"][row["case"]]:
            raise ValueError("Unexpected case digest")
        if any(f.is_symlink() for f in (record / "workspace").rglob("*")):
            raise ValueError("Unexpected workspace link")
    mirror_job(batch, root, rows)
    job = root / batch.name
    shutil.copyfile(src / "lock.json", job / "lock.json")
    # Stable IDs for private copies, distinct from ungraded capture jobs.
    jid = str(uuid.uuid5(uuid.UUID(raw["id"]), "edsl-graded-v1"))
    config = read(job / "config.json")
    config["job_name"] = "edsl-" + batch.name
    save(job / "config.json", config)
    result = read(job / "result.json")
    result["id"] = jid
    save(job / "result.json", result)
    for row in rows:
        dest = job / row["trial"]
        record = batch / "records" / row["case"]
        (dest / "trial.log").unlink(missing_ok=True)
        agent = dest / "agent"
        transcript = [json.loads(line) for line in (record / "transcript.jsonl").open()]
        trace = visible_trace(read(agent / "trajectory.json"), transcript)
        Trajectory.model_validate(trace)
        save(agent / "trajectory.json", trace)
        for f in ("transcript.jsonl", "tool-calls.json", "user-messages.jsonl"):
            shutil.copyfile(record / f, agent / f)
        shutil.copyfile(record / "summary.json", dest / "verifier/summary.json")
        trial = read(dest / "result.json")
        tid = trial["id"]
        trial["id"] = str(uuid.uuid5(uuid.UUID(jid), tid))
        save(dest / "result.json", trial)
        save(
            dest / "verifier/archive.json",
            dict(
                original_job=raw["id"],
                original_trial=tid,
                source_sha256=plan.get("source_sha256"),
                case_sha256=plan["tasks"][row["case"]],
            ),
        )
    digest = hashlib.sha256()
    for f in sorted(job.rglob("*")):
        if not f.is_file():
            continue
        if f.name in {".env", "auth.json", "case.json", "grade.py"}:
            raise ValueError("Unexpected private file")
        data = f.read_bytes()
        if "artifacts" not in f.relative_to(job).parts:
            clean = (
                data.replace(str(root).encode(), b"/jobs")
                .replace(str(Path.home()).encode(), b"/home/local")
                .replace(raw["id"].encode(), jid.encode())
            )
            if clean != data:
                f.write_bytes(clean)
                data = clean
        scan(data, f.relative_to(job), secrets)
        digest.update(
            f.relative_to(job).as_posix().encode()
            + b"\0"
            + hashlib.sha256(data).digest()
        )
    # The Hub downloader requires the tar root to equal the configured job name.
    job = job.rename(root / config["job_name"])
    return job, dict(
        id=jid,
        sha256=digest.hexdigest(),
        trials=len(rows),
        mean=sum(r["earned"] / r["possible"] for r in rows) / len(rows),
    )


def verify(receipt, org, shares, overview):
    if (
        shares["visibility"] != "private"
        or shares["owner_organization"]["name"] != org
        or shares["organizations"]
        or shares["users"]
    ):
        raise ValueError("Unexpected Harbor access settings")
    if (
        overview["n_total_trials"] != receipt["trials"]
        or overview["n_completed_trials"] != receipt["trials"]
        or overview["n_errors"]
    ):
        raise ValueError("Incomplete Hub upload")
    groups = overview["evals"]["rows"]
    mean = (
        sum(r["metrics"][0]["rubric"] * r["n_trials"] for r in groups)
        / receipt["trials"]
    )
    if not math.isclose(mean, receipt["mean"], abs_tol=1e-6):
        raise ValueError(f"Hub mean {mean} disagrees with graded job")


def publish(batch, org, dry_run=False):
    from dotenv import dotenv_values

    settings = {**dotenv_values(ROOT / ".env", interpolate=False), **os.environ}
    secrets = [
        v.encode()
        for k, v in settings.items()
        if v
        and len(v) > 9
        and re.search("KEY|TOKEN|SECRET|PASSWORD|CREDENTIAL", k, re.I)
    ]

    def hub(*args):
        env = dict(
            os.environ,
            HARBOR_API_KEY=settings["HARBOR_API_KEY"],
            NO_COLOR="1",
            COLUMNS="200",
        )
        proc = subprocess.run(
            [str(HARBOR / "harbor"), *args], env=env, capture_output=True, text=True
        )
        if proc.returncode:
            raise RuntimeError(
                f"Harbor {args[0]} failed for {batch.name} (exit {proc.returncode})"
            )
        return proc.stdout

    path = batch / "private-hub.json"
    with tempfile.TemporaryDirectory() as temp:
        job, receipt = stage(batch, Path(temp), secrets)
        receipt["org"] = org
        if dry_run:
            print(batch.name, "checked", receipt["trials"], flush=True)
            return
        if path.exists() and read(path) != receipt:
            raise ValueError(
                "Existing Hub receipt differs. Use a fresh batch for changed grades."
            )
        if not path.exists():
            hub("upload", str(job), "--private", "--org", org, "--concurrency", "5")

        def info(action):
            return json.loads(hub("hub", "job", action, receipt["id"], "--json"))

        verify(receipt, org, info("shares"), info("show"))
        if not path.exists():
            save(path, receipt)
        print(
            batch.name,
            "private",
            receipt["id"],
            receipt["trials"],
            receipt["mean"],
            flush=True,
        )


def unpack(archive, folder, receipt):
    """Check the contents independently of Harbor's top-level directory name."""
    with tarfile.open(archive) as tar:
        if any(not (m.isdir() or m.isfile()) for m in tar):
            raise ValueError("Unexpected link or device in Harbor archive")
        tar.extractall(folder, filter="data")
    (job,) = folder.iterdir()
    digest = hashlib.sha256()
    for f in sorted(job.rglob("*")):
        if f.is_file():
            digest.update(
                f.relative_to(job).as_posix().encode()
                + b"\0"
                + hashlib.sha256(f.read_bytes()).digest()
            )
    if (
        digest.hexdigest() != receipt["sha256"]
        or read(job / "result.json")["id"] != receipt["id"]
    ):
        raise ValueError("Downloaded job differs from the upload receipt")
    return job


async def download(batch, output=None):
    from dotenv import load_dotenv
    from harbor.api.client import create_client

    load_dotenv(ROOT / ".env", interpolate=False)
    receipt = read(batch / "private-hub.json")
    if output is not None:
        output.mkdir(parents=True, exist_ok=True)
        target = output / ("edsl-" + batch.name)
        if target.exists():
            raise FileExistsError(target)
    with tempfile.TemporaryDirectory(dir=output) as temp:
        archive = Path(temp) / "job.tar.gz"
        client = create_client(require_auth=True)
        await client.transfers.download(
            kind="job", resource_id=receipt["id"], role="archive", destination=archive
        )
        folder = Path(temp) / "contents"
        folder.mkdir()
        job = unpack(archive, folder, receipt)
        if output is not None:
            job.rename(target)
        print(batch.name, "verified", receipt["trials"], flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batches", nargs="+", type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--org")
    mode.add_argument("--verify-download", action="store_true")
    mode.add_argument("--download", type=Path)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    for batch in args.batches:
        if args.org:
            publish(batch.resolve(), args.org, args.dry_run)
        else:
            asyncio.run(download(batch.resolve(), args.download))
