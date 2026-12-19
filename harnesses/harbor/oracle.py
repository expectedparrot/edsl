"""Reference client using only the public files and HTTP interface."""

import csv
import json
import time
import urllib.error
import urllib.request
from pathlib import Path


def collect(case, items, models, path, url):
    prior = {}
    if case == "resume":
        with (path / "prior.csv").open() as f:
            for row in csv.DictReader(f):
                prior[row["id"], row["model"], row["item"]] = row["answer"]

    def ask(person, model, key):
        if (person, model, key) in prior:
            return prior[person, model, key]
        prompt = f"RID={person} {items[key]}"
        data = dict(model=model, messages=[dict(role="user", content=prompt)])
        request = urllib.request.Request(
            url, json.dumps(data).encode(), {"Content-Type": "application/json"}
        )
        for attempt in range(2):
            try:
                with urllib.request.urlopen(request, timeout=5) as response:
                    return json.load(response)["choices"][0]["message"]["content"]
            except urllib.error.HTTPError as exc:
                if exc.code != 429 or attempt:
                    raise
                time.sleep(int(exc.headers["Retry-After"]))

    with (path / "panel.csv").open() as f, (path / "answers.csv").open("w") as out:
        writer = csv.writer(out)
        writer.writerow(["id", "model", "item", "answer"])
        for person in csv.DictReader(f):
            if person["consent"] != "yes":
                continue
            questions = dict(
                branch=["ride", "delay"],
                rotation=person["order"][:2],
                compare="b",
                resume="ab",
                retry="c",
            )[case]
            for model in models if case == "compare" else models[:1]:
                for key in questions:
                    answer = ask(person["id"], model, key)
                    writer.writerow([person["id"], model, key, answer])
                    if key == "ride" and answer == "No":
                        break


if __name__ == "__main__":
    import sys

    collect(
        *json.loads(sys.argv[1]),
        Path("/study"),
        "http://127.0.0.1:8765/v1/chat/completions",
    )
