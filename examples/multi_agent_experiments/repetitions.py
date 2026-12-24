"""Repeat an identical panel of disclosure committees with fresh decision calls."""

import argparse
import json
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .design import build, generate
from .participants import baseline, model_action
from .review import render
from .runner import arm_order, diff, execute, read, replay, save, summarize

TASK = "disclosure"
ARMS = ("open", "sealed")


def play(case, machine, path, decide):
    """Recover the recorded prefix of this exact arm before requesting new decisions."""
    previous = read(path) if path.exists() else None
    if previous and previous["machine"] != machine.to_dict():
        raise ValueError(f"Machine mismatch in {path}")
    prior = previous["events"] if previous else []
    cursor = 0

    def action(request):
        nonlocal cursor
        if cursor < len(prior):
            old = prior[cursor]
            if old["request"] != request:
                raise ValueError(f"Input mismatch in {path} at decision {cursor+1}")
            cursor += 1
            return old["raw"]
        if previous and "metrics" in previous:
            raise ValueError(f"Incomplete saved result in {path}")
        return decide(request)

    def checkpoint(log):
        n = len(log["events"])
        if n <= len(prior):
            if log["events"][-1] != prior[n - 1]:
                raise ValueError(f"Receipt mismatch in {path}")
        else:
            save(path, log)

    result = execute(case, machine, action, checkpoint)
    if cursor != len(prior) or (
        previous and "metrics" in previous and result != previous
    ):
        raise ValueError(f"Record mismatch in {path}")
    if previous != result:
        save(path, result)
    return result["metrics"]


def run_panel(root, *, problems, repeats, seed, driver, model, workers, resume=False):
    if min(problems, repeats, workers) < 1:
        raise ValueError("Expected positive counts")
    root = Path(root)
    plan = dict(
        task=TASK,
        problems=problems,
        repeats=repeats,
        seed=seed,
        driver=driver,
        model=model,
    )
    if resume:
        if read(root / "plan.json") != plan:
            raise ValueError("Resume requires the original plan")
    else:
        root.mkdir(parents=True, exist_ok=False)
        save(root / "plan.json", plan)
    design = dict(tasks=[TASK], pairs=problems, seed=seed, driver=driver, model=model)

    def request(p):
        if driver == "baseline":
            return json.dumps(baseline(p))
        for attempt in range(3):
            try:
                return model_action(driver, p, model)
            except (subprocess.TimeoutExpired, subprocess.CalledProcessError):
                if attempt == 2:
                    raise
                time.sleep(10 * (attempt + 1))

    def run_case(i):
        case = generate(TASK, seed, i)
        machines = {a: build(case, a) for a in ARMS}
        order = arm_order(TASK, seed, i)
        folder = rep / TASK / f"{i:04d}"
        folder.mkdir(parents=True, exist_ok=True)
        meta = dict(case=case, order=order)
        if (folder / "pair.json").exists():
            if read(folder / "pair.json") != meta or (
                folder / "policy.diff"
            ).read_text() != diff(machines):
                raise ValueError(f"Design mismatch in {folder}")
        else:
            (folder / "policy.diff").write_text(diff(machines), encoding="utf-8")
            save(folder / "pair.json", meta)
        result = {}
        for arm in order:
            result[arm] = play(case, machines[arm], folder / f"{arm}.json", request)
        return result

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for j in range(1, repeats + 1):
            rep = root / f"repeat-{j:02d}"
            rep.mkdir(exist_ok=True)
            if (rep / "design.json").exists() and read(rep / "design.json") != design:
                raise ValueError(f"Configuration mismatch in {rep}")
            save(rep / "design.json", design)
            rows = list(pool.map(run_case, range(problems)))
            save(rep / "summary.json", {TASK: summarize(TASK, rows)})
            counts = replay(rep)
            render(rep)
            print(json.dumps(dict(repetition=j, **counts)), flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--problems", type=int, default=10)
    p.add_argument("--repeats", type=int, default=5)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument(
        "--driver", choices=["baseline", "codex", "claude"], default="baseline"
    )
    p.add_argument("--model")
    p.add_argument("--workers", type=int, default=1)
    p.add_argument("--out", dest="root", type=Path, required=True)
    p.add_argument("--resume", action="store_true")
    run_panel(**vars(p.parse_args()))
