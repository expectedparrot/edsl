"""Count workflow signals in tracked example notebooks and optional user request IDs."""
import argparse
import ast
from collections import Counter
import csv
import json
from pathlib import Path
import re
import subprocess

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
TASKS = json.loads((HERE / "catalog.json").read_text())


def notebook_calls(path):
    calls = set()
    skipped = 0
    for cell in json.loads(path.read_text())["cells"]:
        if cell["cell_type"] != "code":
            continue
        source = "".join(cell["source"])
        if source.lstrip().startswith("%%") and not source.lstrip().startswith(("%%time\n", "%%timeit\n")):
            skipped += 1
            continue
        clean = "\n".join(line for line in source.splitlines()
                          if not line.lstrip().startswith(("!", "%", "?")))
        try:
            tree = ast.parse(clean)
        except SyntaxError:
            skipped += 1
            continue
        for call in ast.walk(tree):
            if isinstance(call, ast.Call):
                if isinstance(call.func, ast.Name):
                    calls.add(call.func.id)
                elif isinstance(call.func, ast.Attribute):
                    owner = call.func.value
                    calls.add(f"{owner.id if isinstance(owner, ast.Name) else 'object'}.{call.func.attr}")
    return calls, skipped


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--requests", type=Path, help="CSV with request_id,task, one row per labeled goal")
    parser.add_argument("--sources", action="store_true", help="Include matching notebook paths")
    args = parser.parse_args()
    paths = subprocess.check_output(["git", "ls-files", "docs/notebooks/*.ipynb"], cwd=ROOT, text=True).splitlines()
    sources = {task: [] for task in TASKS}
    skipped = 0
    for path in paths:
        calls, count = notebook_calls(ROOT / path)
        skipped += count
        matched = {task for task, spec in TASKS.items()
                   if any(re.fullmatch(pattern, name) for name in calls for pattern in spec.get("signals", []))}
        for task, spec in TASKS.items():
            if task in matched or ("components" in spec and matched.issuperset(spec["components"])):
                sources[task].append(path)
    with (HERE / "issue-sample.tsv").open(newline="") as stream:
        issues = Counter(row["task"] for row in csv.DictReader(stream, delimiter="\t"))
    requests = Counter()
    request_ids = set()
    if args.requests:
        with args.requests.open(newline="") as stream:
            labels = set()
            for row in csv.DictReader(stream):
                task = row["task"]
                ident = row["request_id"].strip()
                if not ident or task not in {*TASKS, "other"}:
                    parser.error("Each label needs a request_id and a catalog task or 'other'")
                labels.add((ident, task))
                request_ids.add(ident)
            requests.update(task for _, task in labels)
    print(f"{len(paths)} notebooks, skipped code cells: {skipped}. "
          f"{sum(issues.values())} public issues. Distinct labeled user requests: {len(request_ids) if args.requests else 'unmeasured'}.")
    print("| Task | Goal | Notebooks | Issues | User requests | Runnable |")
    print("| --- | --- | ---: | ---: | ---: | --- |")
    for task in sorted(TASKS, key=lambda k: (-requests[k], -len(sources[k]), k)):
        spec = TASKS[task]
        count = requests[task] if args.requests else "—"
        print(f"| {task} | {spec['goal']} | {len(sources[task])} | {issues[task]} | {count} | {'yes' if 'prompt' in spec else '—'} |")
        if args.sources:
            print("  " + ", ".join(sources[task]))
    print(f"Other public issues: {issues['other']}")
    if args.requests:
        print(f"Requests labeled other: {requests['other']}")


if __name__ == "__main__":
    main()
