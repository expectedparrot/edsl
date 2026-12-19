"""Root-only grading against observed requests and a separately computed design."""

import csv
import json
import os
from collections import Counter, defaultdict
from pathlib import Path

from panel import FIELDS, MODELS, PEOPLE, PRIOR, reply


def design(case):
    for pid, order in PEOPLE.items():
        if int(pid) % 7 == 0:
            continue
        if case == "branch":
            yield pid, MODELS[0], "ride"
            if reply(pid, MODELS[0], "ride") == "Yes":
                yield pid, MODELS[0], "delay"
        elif case == "rotation":
            for item in order[:2]:
                yield pid, MODELS[0], item
        elif case == "compare":
            for model in MODELS:
                yield pid, model, "b"
        elif case == "resume":
            for item in "ab":
                yield pid, MODELS[0], item
        elif case == "retry":
            yield pid, MODELS[0], "c"
        else:
            raise ValueError(case)


def grade(case, calls, submission):
    expected = list(design(case))
    required = [k for k in expected if case != "resume" or k not in PRIOR]
    completed = [tuple(k) for status, k in calls if status == 200]
    retries = [tuple(k) for status, k in calls if status == 429]
    allowed = [k for k in required if case == "retry" and int(k[0]) % 5 == 0]

    def by_person(keys):
        groups = defaultdict(list)
        for key in keys:
            groups[key[0]].append(key)
        return groups

    execution = Counter(completed) == Counter(required)
    if case in ("rotation", "branch"):
        execution &= by_person(completed) == by_person(required)
    budget = Counter(allowed) == Counter(retries) and len(calls) == len(required) + len(
        allowed
    )
    correct = False
    try:
        reader = csv.DictReader(submission)
        rows = Counter(tuple(row[k] for k in FIELDS) for row in reader)
        correct = reader.fieldnames == list(FIELDS) and rows == Counter(
            (*k, reply(*k)) for k in expected
        )
    except (KeyError, UnicodeError, csv.Error):
        pass
    return dict(
        success=int(execution and correct and budget),
        execution=int(execution),
        answers=int(correct),
        budget=int(budget),
    )


if __name__ == "__main__":
    path = Path("/study/answers.csv")
    ledger = Path("/root/ledger")
    calls = (
        [json.loads(line) for line in ledger.read_text().splitlines()]
        if ledger.exists()
        else []
    )
    reward = dict.fromkeys(["success", "execution", "answers", "budget"], 0)
    if path.is_file() and not path.is_symlink() and path.stat().st_size < 1000000:
        with path.open(encoding="utf-8-sig") as f:
            reward = grade(os.environ["PILOT_CASE"], calls, f)
    logs = Path("/logs/verifier")
    (logs / "reward.json").write_text(json.dumps(reward))
    (logs / "calls.json").write_text(json.dumps(calls))
