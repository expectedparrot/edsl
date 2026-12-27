"""Replay the checked-in runs without inference and independently audit all payoffs."""

import json
from pathlib import Path
from statistics import mean

from edsl import Model
from edsl.sharedstate import Simulation, SimulationResults
from plans import (
    BRIEFS,
    NOTES,
    PATHS,
    START,
    TICKETS,
    POLICIES,
    inventory,
    repair,
    dispatch,
    interpret,
)

ROOT = Path(__file__).parent / "qwen"


def checked(mode, build):
    folder = ROOT / mode
    name = build.__name__
    meta = json.loads((folder / "manifest.json").read_text())
    model = Model(
        meta["model"], service_name="ollama", temperature=0, reasoning_effort="none"
    )
    plan = Simulation.from_json((folder / f"{name}.plan.json").read_text())
    current = build(model, forecast=True) if mode == "forecast" else build(model)
    assert json.loads(plan.to_json()) == json.loads(current.to_json())
    result = SimulationResults.from_json((folder / f"{name}.results.json").read_text())
    rows = result.rows
    assert plan.run(replay=result).rows == rows
    counts = meta["experiments"][name]
    assert len(rows["runs"]) == counts["runs"] == plan.run_count
    assert len(rows["decisions"]) == counts["decisions"]
    for r in rows["runs"]:
        assert r["rejections"] == 0
        days = [x for x in rows["rounds"] if x["run_id"] == r["run_id"] and x["round"]]
        decisions = [x for x in rows["decisions"] if x["run_id"] == r["run_id"]]
        assert len(days) == plan.max_rounds
        yield r, days, decisions


def queue():
    out = []
    for r, days, decisions in checked("language", dispatch):
        gap = r["param.gap"]
        data = []
        for i, (ticket, d) in enumerate(
            zip(r["param.tickets"], decisions, strict=True)
        ):
            assert d["scenario"] == {"text": ticket["text"]}
            assert days[i]["reader_route"] == d["answer"]
            data.append(
                [
                    ticket["text"],
                    ticket["correct"],
                    ticket["keyword"],
                    d["answer"],
                    days[i]["keyword_finish"],
                    days[i]["reader_finish"],
                ]
            )
        for k in ("keyword", "reader"):
            free = total = errors = 0
            for i, (day, ticket) in enumerate(
                zip(days, r["param.tickets"], strict=True)
            ):
                wrong = day[k + "_route"] != ticket["correct"]
                errors += wrong
                arrival = i * gap
                free = max(arrival, free) + 1 + 2 * wrong
                total += free - arrival
                assert (day[k + "_errors"], day[k + "_total"], day[k + "_finish"]) == (
                    errors,
                    total,
                    free - arrival,
                )
        out.append(dict(gap=gap, reverse=data[0][0] != TICKETS[0][0], tickets=data))
    return out


def shops():
    results = {}
    for mode, build in (
        ("direct", inventory),
        ("forecast", inventory),
        ("language", interpret),
    ):
        for r, days, decisions in checked(mode, build):
            case = r["param.case"]
            path = case["demand"]
            kind = next(k for k, v in PATHS.items() if path in v)
            brief = next(k for k, v in BRIEFS.items() if case["brief"] == v)
            group = (
                "silent"
                if brief == "Silent"
                else "aligned" if brief == kind else "opposite"
            )
            rec = results.setdefault(tuple(path), {})
            assert len(decisions) == (1 if mode == "language" else len(days))
            for i, d in enumerate(decisions):
                scenario = {"brief": case["brief"]}
                if mode != "language":
                    scenario["history"] = START + path[:i]
                assert d["scenario"] == scenario
            for k in ("reader", "last", "confirm"):
                loss = 0
                orders = []
                for day, need in zip(days, path, strict=True):
                    amount = day[k + "_order"]
                    orders.append(amount)
                    loss += 2 * max(amount - need, 0) + 3 * max(need - amount, 0)
                    assert day["demand"] == need and day[k + "_loss"] == loss
                label = (mode if mode != "language" else group) if k == "reader" else k
                # The saved direct and forecast runs produced identical orders across briefings.
                assert rec.setdefault(label, [orders, loss]) == [orders, loss]
    return [dict(path=k, **v) for k, v in results.items()]


def games():
    data = []
    for mode in ("direct", "forecast"):
        for r, _, decisions in checked(mode, repair):
            note = r["param.note"]
            partner = r["param.partner"]
            for d in decisions:
                assert d["scenario"] == dict(mine="CCC", theirs="CCD", note=note)
            for k in POLICIES:
                a, b = r[k + "_history"], r[k + "_partner_history"]
                assert (a[:3], b[:3]) == ("CCC", "CCD")
                assert a[4:] == b[3:-1]
                assert b[3:] == ("D" * 10 if partner == "persistent" else a[2:-1])
                for key, left, right in ((k, a, b), (k + "_partner", b, a)):
                    assert r[key + "_points"] == sum(
                        {"CC": 3, "CD": 0, "DC": 5, "DD": 1}[x + y]
                        for x, y in zip(left, right, strict=True)
                    )
            data.append(
                dict(
                    mode=mode,
                    note=next(k for k, v in NOTES.items() if v == note),
                    partner=partner,
                    moves={
                        k: [r[k + "_history"][3], r[k + "_points"]] for k in POLICIES
                    },
                )
            )
    return data


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run without -O so verification checks are active.")
    data = dict(queue=queue(), shops=shops(), games=games(), notes=NOTES, briefs=BRIEFS)
    for gap in (1, 2, 3):
        print(
            "Minutes between arrivals",
            gap,
            [
                mean(
                    t[i]
                    for row in data["queue"]
                    if row["gap"] == gap
                    for t in row["tickets"]
                )
                for i in (4, 5)
            ],
        )
    for key in (
        "aligned",
        "silent",
        "opposite",
        "last",
        "confirm",
        "direct",
        "forecast",
    ):
        print(key, mean(row[key][1] for row in data["shops"]))
    print("Verified six plans. All rows and scores match.")
    (ROOT / "data.js").write_text("const study = " + json.dumps(data, indent=2) + ";\n")
