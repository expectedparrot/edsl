"""Offline replay, independent visibility checks and descriptive diagnostics."""

import csv
import json
import argparse
from pathlib import Path

from .pilot import PATHS, RULES, PROBES, FLIP, execute, machine, plan, read, save, diff


def majority(s):
    gap = s.count("R") - s.count("B")
    return "R" if gap > 0 else "B" if gap < 0 else None


def audit(path, rule, log):
    predictions = ""
    rows = []
    probes = {}
    for e in log["events"]:
        turn, kind = e["turn"], e["kind"]
        k = turn - 1
        draw = FLIP[path[k]] if kind == "flip" else path[k]
        previous = predictions[:k]
        view = {"my_draw": draw}
        if rule != "private":
            view["predictions"] = list(previous)
        if rule == "transparent":
            view["draws"] = list(path[:k])
        req = e["request"]
        if (
            req["view"] != view
            or req["agent"] != f"Agent{turn}"
            or len(previous) != k
            or e["status"] != "applied"
        ):
            raise ValueError("Invalid observation or transition")
        choice = json.loads(e["raw"])["prediction"]
        lead = majority(previous) if rule != "private" else None
        conflict = lead is not None and lead != draw
        rows.append(
            dict(
                path=path,
                rule=rule,
                turn=turn,
                kind=kind,
                draw=draw,
                visible_predictions="".join(view.get("predictions", [])),
                visible_draws="".join(view.get("draws", [])),
                prediction=choice,
                against_draw=choice != draw,
                conflict=conflict,
                follows=conflict and choice == lead,
            )
        )
        if kind == "main":
            predictions += choice
        if turn in PROBES:
            probes.setdefault(turn, {})[kind] = choice
    if log["state"] != dict(predictions=list(predictions), draws=list(path)):
        raise ValueError("Final state mismatch")
    if set(probes) != set(PROBES) or any(
        set(x) != {"main", "repeat", "flip"} for x in probes.values()
    ):
        raise ValueError("Incomplete probes")
    live = [r for r in rows if r["kind"] == "main"]
    aligned = path[0] == path[1]
    persistent = aligned and predictions == path[0] * len(path)
    stable = sum(len(set(v.values())) == 1 for v in probes.values())
    return (
        dict(
            path=path,
            rule=rule,
            predictions=predictions,
            probes=probes,
            conflicts=sum(r["conflict"] for r in live),
            follows=sum(r["follows"] for r in live),
            against_draw=sum(r["against_draw"] for r in live),
            aligned=aligned,
            persistent=persistent,
            stable=stable,
            signature=persistent and stable == len(PROBES),
            final_with_evidence=predictions[-1] == majority(path),
        ),
        rows,
    )


def replay(root):
    config = read(root / "plan.json")
    if config != plan(config["model"]):
        raise ValueError("Plan mismatch")

    def offline(_):
        raise ValueError("Missing action during replay")

    runs = []
    rows = []
    for path in PATHS:
        for a, b in zip(RULES, RULES[1:]):
            if (root / path / f"{a}-to-{b}.diff").read_text() != diff(
                {r: machine(path, r) for r in (a, b)}
            ):
                raise ValueError("Policy diff mismatch")
        for rule in RULES:
            saved = read(root / path / f"{rule}.json")
            if "state" not in saved:
                raise ValueError("Incomplete run")
            log = execute(path, rule, root, offline)
            run, events = audit(path, rule, log)
            runs.append(run)
            rows.extend(events)
    by_rule = {}
    for rule in RULES:
        group = [r for r in runs if r["rule"] == rule]
        probes = [p for r in group for p in r["probes"].values()]
        by_rule[rule] = dict(
            **{
                key: sum(r[key] for r in group)
                for key in (
                    "aligned",
                    "persistent",
                    "stable",
                    "signature",
                    "against_draw",
                    "conflicts",
                    "follows",
                    "final_with_evidence",
                )
            },
            main=sum(len(r["path"]) for r in group),
            probes=len(probes),
            changed_on_repeat=sum(p["main"] != p["repeat"] for p in probes),
            changed_on_flip=sum(p["main"] != p["flip"] for p in probes),
        )
    return (
        dict(model=config["model"], by_rule=by_rule, runs=runs, events=len(rows)),
        rows,
    )


def analyze(root):
    data, rows = replay(root)
    save(root / "analysis.json", data)
    with (root / "decisions.csv").open("w", newline="") as f:
        out = csv.DictWriter(f, fieldnames=rows[0])
        out.writeheader()
        out.writerows(rows)
    template = Path(__file__).with_name("board.html.in").read_text()
    (root / "index.html").write_text(
        template.replace("__DATA__", json.dumps(data).replace("<", r"\u003c"))
    )
    return data["by_rule"]


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("root", type=Path)
    print(json.dumps(analyze(p.parse_args().root), indent=2))
