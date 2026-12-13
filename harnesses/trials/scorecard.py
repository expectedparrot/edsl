"""Compare benchmark snapshots by task and harness, including incomplete runs."""
import argparse
from collections import Counter
import json
from pathlib import Path
from statistics import median


def load(path):
    with path.open() as source:
        run = json.loads(next(source))["run"]
        rows = [json.loads(line) for line in source if line.strip()]
    observed = [(r["harness"], r["task"], r["repetition"]) for r in rows]
    planned = {(h, t, i) for h in run["models"] for t in run["tasks"] for i in range(1, run["repeats"] + 1)}
    if len(set(observed)) != len(observed) or not set(observed) <= planned or len(planned) != run["planned"]:
        raise ValueError(f"Unexpected trial identities in {path}")
    return run, rows


def scorecard(path):
    run, rows = load(path)
    print(f"## {run['started']} · EDSL {run['revision'][:10]} · suite {run['suite'][:10]}\n")
    print(f"{len(rows)}/{run['planned']} sessions recorded. Workspace edits under edsl/: {run['edsl_dirty']}.\n")
    clean = sum(r["passed"] and r["calls"] > 0 and r["errors"] == 0 for r in rows)
    coverage = [r for r in rows if "expected_incomplete_checks" in r]
    if coverage:
        print("| Coverage task | Correct | Correct with zero unexpected errors | Expected incomplete checks | Unexpected errors |")
        print("| --- | ---: | ---: | ---: | ---: |")
        for task in run["tasks"]:
            group = [r for r in coverage if r["task"] == task]
            clean = sum(r["passed"] and r["calls"] > 0 and not r["unexpected_errors"] for r in group)
            print(f"| {task} | {sum(r['passed'] for r in group)}/{len(group)} | {clean}/{len(group)} "
                  f"| {sum(r['expected_incomplete_checks'] for r in group)} | {sum(r['unexpected_errors'] for r in group)} |")
        print()
    else:
        print(f"{clean}/{len(rows)} sessions delivered correct outputs without a failed CLI call.\n")
    failure_label = "Raw error responses" if coverage else "Failed CLI calls"
    print(f"| Harness and model | Correct / recorded | Median seconds | CLI calls | {failure_label} | Timeouts | Nonzero exits |")
    print("| --- | ---: | ---: | ---: | ---: | ---: | ---: |")
    for h, model in run["models"].items():
        group = [r for r in rows if r["harness"] == h]
        secs = f"{median(r['seconds'] for r in group):.1f}" if group else "—"
        print(f"| {h} {run['versions'][h].splitlines()[-1]} · {model} | {sum(r['passed'] for r in group)}/{len(group)} "
              f"| {secs} | {sum(r['calls'] for r in group)} | {sum(r['errors'] for r in group)} "
              f"| {sum(r['timed_out'] for r in group)} | {sum(r['exit_code'] != 0 for r in group)} |")
    print("\n| Correct / recorded by task | " + " | ".join(run["models"]) + " |")
    print("| --- |" + " ---: |" * len(run["models"]))
    for task in run["tasks"]:
        counts = []
        for h in run["models"]:
            group = [r for r in rows if r["task"] == task and r["harness"] == h]
            counts.append(f"{sum(r['passed'] for r in group)}/{len(group)}")
        print("| " + " | ".join([task, *counts]) + " |")
    measured = [r for r in rows if "interview_count_check" in r]
    if measured:
        print("\n| Interview count check | Sessions | Run help showed flag | Run used flag | Build used flag |")
        print("| --- | ---: | ---: | ---: | ---: |")
        for h in run["models"]:
            checks = [r["interview_count_check"] for r in measured if r["harness"] == h]
            shown = sum("run" in c["shown_in_help"] for c in checks)
            used = sum("run" in c["attempted"] for c in checks)
            built = sum("jobs build" in c["attempted"] for c in checks)
            print(f"| {h} | {len(checks)} | {shown} | {used} | {built} |")
    command_errors = Counter((f["command"], f["code"]) for row in rows for f in row.get("failed_commands", []))
    if command_errors:
        label = "Raw command errors" if coverage else "Failed CLI command"
        print(f"\n| {label} | Error code | Calls |")
        print("| --- | --- | ---: |")
        for (command, code), count in command_errors.most_common():
            print(f"| {command} | {code} | {count} |")
    failures = Counter((r["task"], r.get("issue") or "unspecified") for r in rows if not r["passed"])
    if failures:
        print("\n| Task | Failed check | Attempts |")
        print("| --- | --- | ---: |")
        for (task, issue), count in sorted(failures.items()):
            print(f"| {task} | {issue} | {count} |")
    missing = run["planned"] - len(rows)
    if missing:
        print(f"\n{missing} planned observations are still missing.")
    print()


def compare(before, after):
    old, left = load(before)
    new, right = load(after)
    if old.get("task_fingerprint", old["suite"]) != new.get("task_fingerprint", new["suite"]):
        raise ValueError("Task fingerprints differ. Display both snapshots to inspect changes to the tasks or scorer.")
    if old["suite"] != new["suite"]:
        print("Runner fingerprints differ. Task prompts, fixtures, scoring and CLI logging match.\n")

    def cells(rows):
        return {(r["harness"], r["task"], r["repetition"]): r for r in rows}

    a, b = cells(left), cells(right)
    common = sorted(k for k in a.keys() & b.keys() if old["models"][k[0]] == new["models"][k[0]])
    print(f"## Paired change from {before.name} to {after.name}\n")
    print(f"{len(common)} matched observations from {len(a)} earlier and {len(b)} later records. "
          f"Concurrency {old['workers']} → {new['workers']}.\n")
    print("| Harness | Task | Pairs | Passed → failed | Failed → passed | CLI calls Δ | Median seconds Δ |")
    print("| --- | --- | ---: | ---: | ---: | ---: | ---: |")
    for h, task in sorted({key[:2] for key in common}):
        pairs = [(a[k], b[k]) for k in common if k[:2] == (h, task)]
        lost = sum(x["passed"] and not y["passed"] for x, y in pairs)
        gained = sum(y["passed"] and not x["passed"] for x, y in pairs)
        calls = sum(y["calls"] - x["calls"] for x, y in pairs)
        seconds = median(y["seconds"] - x["seconds"] for x, y in pairs)
        print(f"| {h} | {task} | {len(pairs)} | {lost} | {gained} | {calls:+} | {seconds:+.1f} |")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", type=Path, nargs="+")
    parser.add_argument("--compare", action="store_true", help="Compare two snapshots with the same suite")
    args = parser.parse_args()
    if args.compare:
        if len(args.runs) != 2:
            parser.error("--compare requires BEFORE and AFTER")
        compare(*args.runs)
    else:
        for path in args.runs:
            scorecard(path)
