"""Replay the matched disclosure panel and measure variation within fixed rules."""

import argparse
import csv
import json
from collections import Counter, defaultdict
from itertools import combinations, product
from pathlib import Path
from statistics import mean, stdev

from .repetitions import ARMS, TASK
from .runner import read, replay, save


def require(ok, detail):
    if not ok:
        raise ValueError(detail)


def validate(log, case, arm):
    """Reconstruct observations and majority directly, independently of EDSL replay."""
    order, values = case["order"], case["private"]
    totals = {c: sum(row[c] for row in values.values()) for c in "ABCD"}
    best = max(totals, key=totals.get)
    require(list(totals.values()).count(totals[best]) == 1, "Nonunique optimum")
    require(
        all(r[best] < max(r.values()) for r in values.values()), "Private favorite won"
    )
    state = {"round1": [], "round2": [], "vote": []}
    actions = []
    for event in log["events"]:
        req = event["request"]
        i = len(actions)
        phase, author = ("round1", "round2", "vote")[i // 3], order[i % 3]
        require(req["agent"] == author and req["phase"] == phase, "Wrong turn")
        visible = [] if arm == "sealed" and i < 3 else state["round1"]
        require(
            req["view"]
            == dict(private=values[author], round1=visible, round2=state["round2"]),
            "Visibility mismatch",
        )
        if event["status"] != "applied":
            continue
        data = json.loads(event["raw"])
        key = "choice" if phase == "vote" else "fact"
        require(
            set(data) == {key} and data[key] in totals, "Invalid disclosure or vote"
        )
        post = dict(author=author, **data)
        if phase != "vote":
            post["score"] = values[author][data["fact"]]
        state[phase].append(post)
        actions.append((req, data[key]))
    require(len(actions) == 9 and state == log["state"], "State mismatch")
    votes = [e["choice"] for e in state["vote"]]
    candidate, count = Counter(votes).most_common(1)[0]
    winner = candidate if count >= 2 else None
    facts = {(p["author"], p["fact"]) for p in state["round1"] + state["round2"]}
    metrics = log["metrics"]
    checks = dict(
        winner=winner,
        optimum=best,
        totals=totals,
        correct_majority=int(winner == best),
        no_majority=int(winner is None),
        unanimous=int(count == 3),
        correct_votes=votes.count(best),
        distinct_scores=len(facts),
        winning_candidate_scores=sum(c == best for _, c in facts),
    )
    require(all(metrics[k] == v for k, v in checks.items()), "Scoring mismatch")
    return actions


def variation(open_runs, sealed_runs):
    """Unordered pairs within a policy and the complete cross-product across policies."""

    def tally(pairs):
        pairs = list(pairs)
        return dict(different=sum(x != y for x, y in pairs), comparisons=len(pairs))

    return {
        "open": tally(combinations(open_runs, 2)),
        "sealed": tally(combinations(sealed_runs, 2)),
        "across": tally(product(open_runs, sealed_runs)),
    }


def same_board(rows):
    """Compare votes after exactly the same six posts, in the same order."""
    matches = changed_ballots = changed_outcomes = 0
    groups = defaultdict(list)
    for row in rows:
        groups[row["problem"], row["policy"], row["round1"], row["round2"]].append(row)
    for group in groups.values():
        for left, right in combinations(group, 2):
            matches += 1
            changed_ballots += left["ballots"] != right["ballots"]
            changed_outcomes += left["winner"] != right["winner"]
    return dict(
        matches=matches,
        changed_ballots=changed_ballots,
        changed_outcomes=changed_outcomes,
    )


def collect(root):
    plan = read(root / "plan.json")
    n, repeats = plan["problems"], plan["repeats"]
    require(n >= 1 and repeats >= 2, "Variation needs at least two repetitions")
    panel, rows = [], []
    for i in range(n):
        panel.append({"problem": f"{i:04d}", "open": [], "sealed": []})
    identical = {k: Counter() for k in ["round1", "round2", "vote"]}
    operations = 0
    for j in range(1, repeats + 1):
        rep = root / f"repeat-{j:02d}"
        design = read(rep / "design.json")
        require(
            design
            == dict(
                tasks=[TASK],
                pairs=n,
                **{k: plan[k] for k in ("seed", "model", "driver")},
            ),
            "Repetition design mismatch",
        )
        operations += replay(rep)["decisions"]
        for cell in panel:
            folder = rep / TASK / cell["problem"]
            pair = read(folder / "pair.json")
            require(
                cell.setdefault("pair", pair) == pair,
                "Inputs or ordering changed across repeats",
            )
            case = pair["case"]
            favorites = "".join(
                max(scores, key=scores.get)
                for scores in (case["private"][a] for a in case["order"])
            )
            machines = []
            for arm in ARMS:
                log = read(folder / f"{arm}.json")
                actions = validate(log, case, arm)
                machines.append(log["machine"])
                for previous in cell[arm]:
                    for (q1, x), (q2, y) in zip(actions, previous["actions"]):
                        if q1 == q2:
                            phase = identical[q1["phase"]]
                            phase["matches"] += 1
                            phase["different"] += int(x != y)
                m = log["metrics"]
                cell[arm].append(dict(actions=actions, metrics=m))
                rows.append(
                    dict(
                        problem=cell["problem"],
                        repeat=j,
                        policy=arm,
                        speaker_order=" ".join(case["order"]),
                        policy_order=" ".join(pair["order"]),
                        favorites=favorites,
                        round1="".join(x for _, x in actions[:3]),
                        round2="".join(x for _, x in actions[3:6]),
                        ballots="".join(x for _, x in actions[6:]),
                        attempts=len(log["events"]),
                        **{k: v for k, v in m.items() if k != "totals"},
                    )
                )
            a, b = machines
            require(
                a["view"].pop("round1") != b["view"].pop("round1") and a == b,
                "The intervention must only change round-one visibility",
            )
    for cell in panel:
        outcomes = {}
        for arm in ARMS:
            for run in cell[arm]:
                run.pop("actions")
            outcomes[arm] = [r["metrics"]["winner"] for r in cell[arm]]
            cell[arm] = [r["metrics"] for r in cell[arm]]
        cell["disagreement"] = variation(**{a + "_runs": outcomes[a] for a in ARMS})
        cell["delta"] = mean(x["correct_majority"] for x in cell["sealed"]) - mean(
            x["correct_majority"] for x in cell["open"]
        )
    return plan, panel, rows, identical, operations


def analyze(root):
    plan, panel, rows, identical, operations = collect(root)
    totals = {}
    for arm in ARMS:
        subset = [x for x in rows if x["policy"] == arm]
        totals[arm] = dict(
            committees=len(subset),
            identical_boards=same_board(subset),
            round1_all_favorites=sum(r["round1"] == r["favorites"] for r in subset),
            later_speakers_reporting_favorite=sum(
                r["round1"][i] == r["favorites"][i] for r in subset for i in (1, 2)
            ),
            round1_optimum_disclosures=sum(
                r["round1"].count(r["optimum"]) for r in subset
            ),
            varying_problems=sum(
                c["disagreement"][arm]["different"] > 0 for c in panel
            ),
            **{
                k: sum(r[k] for r in subset)
                for k in (
                    "correct_majority",
                    "no_majority",
                    "unanimous",
                    "correct_votes",
                    "distinct_scores",
                    "winning_candidate_scores",
                )
            },
        )
    deltas = [c["delta"] for c in panel]
    summary = dict(
        plan=plan,
        attempts=operations,
        by_policy=totals,
        accuracy_delta=mean(deltas),
        problem_se=stdev(deltas) / len(panel) ** 0.5 if len(panel) > 1 else None,
        problems_favoring_sealed=sum(d > 0 for d in deltas),
        problems_favoring_open=sum(d < 0 for d in deltas),
        disagreement={
            k: {
                metric: sum(c["disagreement"][k][metric] for c in panel)
                for metric in ("different", "comparisons")
            }
            for k in (*ARMS, "across")
        },
        identical_packets=identical,
    )
    save(root / "analysis.json", summary)
    save(root / "problems.json", panel)
    with (root / "committees.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    template = Path(__file__).with_name("panel.html.in").read_text(encoding="utf-8")
    data = json.dumps([summary, panel, rows], allow_nan=False, separators=(",", ":"))
    (root / "index.html").write_text(
        template.replace("__PANEL__", data.replace("<", r"\u003c")), encoding="utf-8"
    )
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    print(json.dumps(analyze(args.folder), indent=2))
