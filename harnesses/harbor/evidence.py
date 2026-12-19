"""For the separate CLI diagnostic, match saved EDSL prompts and answers to calls."""

import json
from collections import Counter
from pathlib import Path

from panel import parse_request, reply


def evidence(directory, calls):
    expected = Counter(tuple(key) for status, key in calls if status == 200)
    found = Counter()
    try:
        for path in directory.glob("*.results.json"):
            if (
                path.is_symlink()
                or not path.is_file()
                or path.stat().st_size > 10000000
            ):
                return False
            package = json.loads(path.read_text())
            if package.get("edsl_class_name") != "Results":
                return False
            for row in package["data"]:
                for q, answer in row["answer"].items():
                    if answer is None:
                        continue
                    text = row["prompt"][q + "_user_prompt"]["text"]
                    key = parse_request(
                        {"model": row["model"]["model"], "messages": [text]}
                    )
                    if answer != reply(*key):
                        return False
                    found[key] += 1
    except (OSError, TypeError, AttributeError, ValueError, KeyError):
        return False
    return bool(expected) and expected == found


if __name__ == "__main__":
    log = Path("/logs/verifier")
    reward = json.loads((log / "reward.json").read_text())
    calls = json.loads((log / "calls.json").read_text())
    reward["saved_results"] = int(evidence(Path("/study"), calls))
    reward["success"] *= reward["saved_results"]
    (log / "reward.json").write_text(json.dumps(reward))
