"""Build a local scorecard and derived Harbor jobs using adjudicated rewards."""

import argparse
from collections import Counter, defaultdict
import csv
import json
from pathlib import Path
import shutil
import statistics
import tempfile
import time

HERE = Path(__file__).resolve().parent


def read(path):
    return json.loads(path.read_text())


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as f:
        f.write(data if isinstance(data, str) else json.dumps(data, indent=2))
    Path(f.name).replace(path)


def mirror_job(batch, viewer, rows):
    # Never change the raw verifier receipt, job statistics, or trial directory.
    src = batch / "jobs/vignettes"
    job = viewer / batch.name
    if job.resolve() == src.resolve():
        raise ValueError("Derived job path must differ from the recorded job")
    result = read(src / "result.json")
    config = read(src / "config.json")
    config.update(job_name=batch.name, jobs_dir=str(viewer))
    save(job / "config.json", config)
    by_reward = defaultdict(list)
    totals = Counter()
    for row in rows:
        trial = row["trial"]
        if Path(trial).name != trial or not trial.startswith(row["case"] + "__"):
            raise ValueError("Unexpected trial name")
        original = src / trial
        dest = job / trial
        r = read(original / "result.json")
        reward = row["earned"] / row["possible"]
        by_reward[str(reward)].append(trial)
        for key in ("n_input_tokens", "n_output_tokens", "n_cache_tokens", "cost_usd"):
            totals[key] += r["agent_result"].get(key) or 0
        record = batch / "records" / row["case"]
        delivered = dest / "artifacts" / "workspace"
        if (record / "workspace").is_dir() and not delivered.exists():
            shutil.copytree(
                record / "workspace",
                delivered,
                symlinks=True,
                ignore=shutil.ignore_patterns(".*.lock", "__pycache__"),
            )
        target = dest / "result.json"
        # Harbor sometimes parses a setup warning as the Codex version.
        info = r.get("agent_info", {})
        if str(info.get("version")).startswith("WARNING:"):
            sessions = list((original / "agent/sessions").rglob("rollout-*.jsonl"))
            if len(sessions) == 1:
                with sessions[0].open() as stream:
                    meta = json.loads(stream.readline())
                version = meta.get("payload", {}).get("cli_version")
                if version:
                    info["version"] = version
        r["trial_uri"] = dest.as_uri()
        r["config"]["trials_dir"] = str(job)
        r["verifier_result"] = {"rewards": {"rubric": reward}}
        r["reward_valid"] = True
        save(dest / "config.json", r["config"])
        save(dest / "verifier/reward.json", r["verifier_result"]["rewards"])
        for f in ("score.json", "checks.json", "final.md"):
            shutil.copyfile(batch / "records" / row["case"] / f, dest / "verifier" / f)
        save(
            dest / "verifier/test-stdout.txt",
            "\n".join(
                f"{c['earned']}/{c['possible']}  {c['id']}  {c['evidence']}"
                for c in row["criteria"]
            ),
        )
        (dest / "agent").mkdir(exist_ok=True)
        for f in ("agent/trajectory.json", "trial.log", "lock.json"):
            if (original / f).exists():
                shutil.copyfile(original / f, dest / f)
        save(target, r)
    stats = result["stats"]
    if len(stats["evals"]) != 1:
        raise ValueError("Expected a single Codex evaluation per source job")
    evaluation = next(iter(stats["evals"].values()))
    evaluation.update(
        n_trials=len(rows),
        n_errors=0,
        exception_stats={},
        metrics=[{"mean": statistics.mean(r["earned"] / r["possible"] for r in rows)}],
        reward_stats={"rubric": dict(by_reward)},
    )
    stats.update(
        n_completed_trials=len(rows),
        n_errored_trials=0,
        n_running_trials=0,
        n_pending_trials=result["n_total_trials"] - len(rows),
        **totals,
    )
    if stats["n_pending_trials"]:
        result["finished_at"] = None
    save(job / "result.json", result)


def collect(batch, taxonomy):
    rows = []
    for p in sorted((batch / "records").glob("*/summary.json")):
        folder = p.parent
        summary = read(p)
        meta = read(folder / "run.json")
        score = read(folder / "score.json")
        spec = read(folder / "case/case.json")
        checks = read(folder / "checks.json")
        for criterion in score["criteria"]:
            passed, observation = checks[criterion["id"]]
            if isinstance(passed, bool) and passed != (
                criterion["earned"] == criterion["possible"]
            ):
                criterion["disagreement"] = dict(
                    passed=passed, observation=str(observation)[:1200]
                )
        if (
            summary["case"] != folder.name
            or score["earned"] != summary["earned"]
            or score["possible"] <= 0
            or sum(c["possible"] for c in score["criteria"]) != score["possible"]
            or sum(c["earned"] for c in score["criteria"]) != summary["earned"]
        ):
            raise ValueError(f"Inconsistent grade in {p}")
        tags = set(spec["capabilities"])
        groups = [g for g, skills in taxonomy.items() if tags.intersection(skills)]
        rows.append(
            dict(
                case=folder.name,
                batch=batch.name,
                trial=meta["trial"],
                title=spec.get("title") or spec["intent"],
                groups=groups or ["Other"],
                skills=sorted(tags),
                earned=score["earned"],
                possible=score["possible"],
                seconds=round(meta["duration_seconds"]),
                calls=summary["tool_calls"],
                errors=summary["tool_errors"],
                criteria=score["criteria"],
                messages=[
                    json.loads(line)["content"]
                    for line in (folder / "user-messages.jsonl")
                    .read_text()
                    .splitlines()
                ],
                final=(folder / "final.md").read_text(),
            )
        )
    return rows


def build(batches, out, catalog, viewer_url):
    taxonomy = read(catalog / "catalog.json")["capabilities"]
    rows = []
    seen = set()
    batch_tasks = {}
    for batch in batches:
        names = set(read(batch / "plan.json")["tasks"])
        if seen.intersection(names):
            raise ValueError("Overlapping task IDs would double count cases")
        seen.update(names)
        if batch.name in batch_tasks:
            raise ValueError("Batch names must be unique")
        batch_tasks[batch.name] = names
    total = len(seen)
    for batch in batches:
        names = batch_tasks[batch.name]
        subset = collect(batch, taxonomy)
        if not subset:
            continue
        if not {r["case"] for r in subset} <= names:
            raise ValueError("Unknown case")
        mirror_job(batch, out / "viewer", subset)
        rows.extend(subset)
    if not rows:
        return
    payload = json.dumps(
        dict(rows=rows, total=total, viewer=viewer_url.rstrip("/")), ensure_ascii=False
    ).replace("<", "\\u003c")
    save(
        out / "index.html",
        (HERE / "dashboard.html").read_text().replace("/*DATA*/", payload),
    )
    with (out / "scores.csv").open("w") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(
            [
                "case",
                "batch",
                "earned",
                "possible",
                "seconds",
                "calls",
                "errors",
                "missed criteria",
                "groups",
            ]
        )
        for r in rows:
            writer.writerow(
                [
                    r[k]
                    for k in (
                        "case",
                        "batch",
                        "earned",
                        "possible",
                        "seconds",
                        "calls",
                        "errors",
                    )
                ]
                + [
                    ", ".join(
                        c["id"] for c in r["criteria"] if c["earned"] < c["possible"]
                    ),
                    ", ".join(r["groups"]),
                ]
            )
    print(
        f"{len(rows)}/{total} graded, {sum(r['earned'] for r in rows)}/{sum(r['possible'] for r in rows)} points",
        flush=True,
    )
    return len(rows) == total


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("batches", type=Path, nargs="+")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument(
        "--catalog", type=Path, default=HERE.parents[2] / "harness-evaluation"
    )
    ap.add_argument("--viewer-url", default="http://127.0.0.1:8342")
    ap.add_argument("--watch", action="store_true")
    a = ap.parse_args()
    while True:
        if (
            build(
                [b.resolve() for b in a.batches],
                a.out.resolve(),
                a.catalog,
                a.viewer_url,
            )
            or not a.watch
        ):
            break
        time.sleep(20)
