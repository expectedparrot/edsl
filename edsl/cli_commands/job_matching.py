"""Resolve scenario owners when building a job from separately ordered lists."""

from collections import defaultdict
from math import isfinite

from edsl.cli_shared import EXIT_VALIDATION, error


def _usable_key(value):
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, bool):
        return False
    return isinstance(value, int) or (isinstance(value, float) and isfinite(value))


def match_scenario_owners(job, agent_key, scenario_key):
    """Use original component indices, in scenario order, once per selected model."""
    if not job.agents or not job.scenarios:
        error("VALIDATION_ERROR", "Matching requires nonempty agent and scenario lists.",
              "Supply both --agents and --scenarios.", exit_code=EXIT_VALIDATION)

    owners = defaultdict(list)
    for index, agent in enumerate(job.agents):
        value = agent.name if agent_key == "agent.name" else agent.traits.get(agent_key)
        if _usable_key(value):
            owners[value].append(index)

    matches = []
    problems = {}
    for index, scenario in enumerate(job.scenarios):
        value = scenario.get(scenario_key)
        key = value if _usable_key(value) else None
        candidates = owners.get(key, [])
        if len(candidates) == 1:
            matches.append(candidates[0])
            continue
        if key not in problems:
            reason = "ambiguous_owner" if candidates else "unmatched_owner"
            problems[key] = {
                "reason": "invalid_scenario_key" if key is None else reason,
                "key_value": key,
                "scenarios": [],
                "candidate_agents": [{"index": i, "name": job.agents[i].name} for i in candidates],
            }
        identifiers = {
            field: v for field, v in scenario.items()
            if isinstance(field, str) and (field == "id" or field.endswith("_id")) and _usable_key(v)
        }
        problems[key]["scenarios"].append({"index": index, "ids": identifiers})
    if problems:
        count = len(job.scenarios) - len(matches)
        error("ASSIGNMENT_MATCH_ERROR",
              f"{count} of {len(job.scenarios)} scenarios did not match exactly one agent.",
              f"Check scenario field {scenario_key!r} against agent field {agent_key!r}. Resolve missing or competing matches before building.",
              details=list(problems.values()), exit_code=EXIT_VALIDATION)

    model_count = len(job.models) or 1
    job.assign((owner, scenario, model)
               for scenario, owner in enumerate(matches)
               for model in range(model_count))
    used = len(set(matches))
    return {
        "agent_field": agent_key,
        "scenario_field": scenario_key,
        "matched_scenarios": len(matches),
        "assigned_agents": used,
        "unused_agents": len(job.agents) - used,
    }
