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


def match_scenario_owners(job, field_pairs):
    """Use original component indices, in scenario order, once per selected model."""
    if not job.agents or not job.scenarios:
        error("VALIDATION_ERROR", "Matching requires nonempty agent and scenario lists.",
              "Supply both --agents and --scenarios.", exit_code=EXIT_VALIDATION)

    agent_fields, scenario_fields = zip(*field_pairs)
    owners = defaultdict(list)
    for index, agent in enumerate(job.agents):
        key = tuple(agent.name if field in ("agent.name", "persona.name") else agent.traits.get(field)
                    for field in agent_fields)
        if all(_usable_key(value) for value in key):
            owners[key].append(index)

    matches = []
    problems = {}
    for index, scenario in enumerate(job.scenarios):
        values = (scenario.get(field) for field in scenario_fields)
        key = tuple(value if _usable_key(value) else None for value in values)
        candidates = owners.get(key, [])
        if len(candidates) == 1:
            matches.append(candidates[0])
            continue
        if key not in problems:
            reason = "ambiguous_owner" if candidates else "unmatched_owner"
            problems[key] = {
                "reason": "invalid_scenario_key" if None in key else reason,
                "key_value": key[0] if len(key) == 1 else dict(zip(scenario_fields, key)),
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
        field_description = ", ".join(f"{scenario!r} to {agent!r}" for agent, scenario in field_pairs)
        error("ASSIGNMENT_MATCH_ERROR",
              f"{count} of {len(job.scenarios)} scenarios did not match exactly one agent.",
              f"Check the scenario-to-agent field matches: {field_description}. Resolve missing or competing matches before building.",
              details=list(problems.values()), exit_code=EXIT_VALIDATION)

    model_count = len(job.models) or 1
    job.assign((owner, scenario, model)
               for scenario, owner in enumerate(matches)
               for model in range(model_count))
    used = len(set(matches))
    matching_fields = [{"agent_field": agent, "scenario_field": scenario} for agent, scenario in field_pairs]
    return {
        **(matching_fields[0] if len(matching_fields) == 1 else {"field_pairs": matching_fields}),
        "matched_scenarios": len(matches),
        "assigned_agents": used,
        "unused_agents": len(job.agents) - used,
    }
