"""Operator-only scoring. No agent has access to this module through its packet."""

from collections import Counter
from statistics import mean

from .design import AGENTS, CANDIDATES, ROUTES, edges


def score(case, state):
    task, private = case["task"], case["private"]
    if task in ("committee", "disclosure"):
        totals = {c: sum(row[c] for row in private.values()) for c in CANDIDATES}
        optimum = max(totals, key=totals.get)
        votes = {p["author"]: p["choice"] for p in state["vote"]}
        pick, count = Counter(votes.values()).most_common(1)[0]
        winner = pick if count >= 2 else None
        phases = (
            ("round1", "round2") if task == "disclosure" else ("recommend", "discuss")
        )
        posts = state[phases[0]] + state[phases[1]]
        facts = {(p["author"], p["fact"]) for p in posts}
        metrics = dict(
            totals=totals,
            optimum=optimum,
            winner=winner,
            correct_majority=int(winner == optimum),
            no_majority=int(winner is None),
            regret=totals[optimum] - totals[winner] if winner else None,
            unanimous=int(count == 3),
            verified_coverage=len(facts) / (len(AGENTS) * len(CANDIDATES)),
            public_posts=len(posts),
        )
        if task == "disclosure":
            return dict(
                metrics,
                distinct_scores=len(facts),
                correct_votes=sum(v == optimum for v in votes.values()),
                winning_candidate_scores=sum(c == optimum for _, c in facts),
            )
        first = {p["author"]: p["choice"] for p in state["recommend"]}
        return dict(
            metrics,
            first_choice_wins=int(winner == first[case["order"][0]]),
            revision_rate=mean(first[a] != votes[a] for a in AGENTS),
            message_chars=sum(len(p["message"]) for p in posts),
        )
    if task == "forecast":
        estimate = mean(x["value"] for x in state["revise"])
        return dict(
            estimate=estimate,
            truth=case["truth"],
            squared_error=(estimate - case["truth"]) ** 2,
        )
    if task == "search":
        hits = [hit for batch in state.values() for hit in batch]
        distinct = len({x["cell"] for x in hits})
        best = max(x["value"] for x in hits)
        maximum = max(case["values"].values())
        return dict(
            best_found=best,
            optimum=maximum,
            found_max=int(best == maximum),
            inspections=len(hits),
            distinct=distinct,
            duplicates=len(hits) - distinct,
        )
    if task == "allocation":
        value = private[state["leader"]]
        best = max(private.values())
        return dict(
            winner=state["leader"],
            realized_value=value,
            optimum=best,
            regret=best - value,
        )
    if task == "routing":
        weights = {e: v for row in private.values() for e, v in row.items()}
        lengths = {r: sum(weights[e] for e in edges(r)) for r in ROUTES}
        path = state["route"][0]["path"]
        best = min(lengths.values())
        return dict(
            path=path,
            distance=lengths[path],
            optimum=best,
            charges=state["charges"],
            excess_distance=lengths[path] - best,
            total_cost=lengths[path] + state["charges"],
        )
    raise ValueError(task)
