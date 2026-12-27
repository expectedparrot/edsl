"""Run a paired teller staffing experiment from a process definition."""

import json
from pathlib import Path
import statistics

from edsl.sharedstate import Process, Resource, Simulation


def bank(customers, *, service="service_duration", until=480):
    customer = (
        Process("customer")
        .wait_until("arrival_time")
        .request("teller", timeout="patience")
        .on_timeout("leave")
        .wait(service)
        .release("teller")
        .finish()
    )
    return Simulation(
        processes={"customers": customer},
        resources={"teller": Resource(capacity=2)},
        population=customers,
        until=until,
    )


def experiment():
    customers = [{"arrival_time": i, "patience": 3} for i in range(12)]
    return (
        bank(customers, service=Process.randint(1, 6))
        .grid(tellers=[1, 2, 3, 4])
        .replicate(1000)
    )


def summarize(rows):
    groups = {}
    for row in rows:
        if row["rejections"] or row["stop_reason"] != "until":
            raise ValueError("Incomplete trial")
        served = len(row["completed"])
        if served + len(row["abandoned"]) != 12:
            raise ValueError("Missing customer outcomes")
        groups.setdefault(row["param.tellers"], []).append(served)
    return [
        dict(
            tellers=n,
            trials=len(counts),
            mean_served=statistics.mean(counts),
            mean_left=statistics.mean(12 - served for served in counts),
        )
        for n, counts in sorted(groups.items())
    ]


def main():
    root = Path("artifacts/simpy_models/process_bank")
    root.mkdir(parents=True, exist_ok=True)
    plan = experiment()
    (root / "plan.json").write_text(plan.to_json(), encoding="utf-8")
    rows = plan.run(backend="rust", optimize=True).rows
    summary = summarize(rows["runs"])
    (root / "results.json").write_text(json.dumps(rows), encoding="utf-8")
    (root / "summary.json").write_text(
        json.dumps(summary, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
