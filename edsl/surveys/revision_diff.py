"""Compare the serialized survey definitions stored in two package revisions."""

import json


def _elements(survey):
    # Questions and named instructions keep their identity when the order changes.
    # ChangeInstruction has no persisted name. Number those entries separately.
    elements = {}
    changes = 0
    for item in survey["questions"]:
        if "question_name" in item:
            key = ("question", item["question_name"])
        elif "name" in item:
            key = ("instruction", item["name"])
        else:
            changes += 1
            key = ("instruction change", str(changes))
        if key in elements:
            raise ValueError(f"Duplicate survey element: {key}")
        elements[key] = item
    return elements


def _changed_values(before, after):
    # Retain missing vs explicit null, and JSON false vs numeric zero.
    changes = {}
    for field in sorted(before.keys() | after.keys()):
        if field not in before:
            changes[field] = {"after": after[field]}
        elif field not in after:
            changes[field] = {"before": before[field]}
        elif json.dumps(before[field], sort_keys=True) != json.dumps(
            after[field], sort_keys=True
        ):
            changes[field] = {"before": before[field], "after": after[field]}
    return changes


def sampling_assignment(policy):
    """Describe the v1 sample before interview routing is applied."""
    if (
        not isinstance(policy, dict)
        or policy.get("version") != 1
        or policy.get("method") != "uniform_without_replacement"
    ):
        return None
    eligible = policy.get("eligible_questions")
    required = policy.get("required_questions")
    size = policy.get("sample_size")
    if (
        not isinstance(eligible, list)
        or not isinstance(required, list)
        or type(size) is not int
    ):
        return None
    remaining = size - len(required)
    if not 0 <= remaining <= len(eligible) - len(required) or not all(
        name in eligible for name in required
    ):
        return None
    optional = [name for name in eligible if name not in required]
    return {
        "total_from_eligible_questions": size,
        "required_within_total": required,
        "additional_slots": remaining,
        "additional_candidates": optional if remaining else [],
        "never_sampled": [] if remaining else optional,
    }


def _changed_settings(before, after):
    settings = [
        {k: v for k, v in doc.items() if k != "questions"} for doc in (before, after)
    ]
    # MemoryPlan carries copies of the survey's names and wording. Suppress
    # a mirror only if it exists and agrees with its own survey on both sides.
    # Missing or divergent stored values must remain visible.
    if all(isinstance(side.get("memory_plan"), dict) for side in settings):
        memories = [dict(side["memory_plan"]) for side in settings]
        questions = [
            [q for q in doc["questions"] if "question_name" in q]
            for doc in (before, after)
        ]
        for cached, field in (
            ("survey_question_names", "question_name"),
            ("survey_question_texts", "question_text"),
        ):
            if all(
                memory.get(cached) == [q.get(field) for q in items]
                for memory, items in zip(memories, questions)
            ):
                for memory in memories:
                    del memory[cached]
        for side, memory in zip(settings, memories):
            side["memory_plan"] = memory
    return _changed_values(*settings)


def survey_changes(before, after):
    """List added/removed/edited elements, reordered common elements, and settings."""
    old = _elements(before)
    new = _elements(after)
    changes = []
    for kind, side, present, other in (
        ("added", "after", new, old),
        ("removed", "before", old, new),
    ):
        for position, ((role, name), item) in enumerate(present.items(), start=1):
            if (role, name) not in other:
                changes.append(
                    {
                        "kind": kind,
                        "element": role,
                        "name": name,
                        "position": position,
                        side: item,
                    }
                )
    for key, item in new.items():
        if key in old:
            fields = _changed_values(old[key], item)
            if fields:
                change = {"kind": "changed", "element": key[0], "name": key[1], "fields": fields}
                added = [field for field, delta in fields.items() if "before" not in delta]
                removed = [field for field, delta in fields.items() if "after" not in delta]
                if added:
                    change["added_fields"] = added
                if removed:
                    change["removed_fields"] = removed
                changes.append(change)

    old_common = [key for key in old if key in new]
    new_common = [key for key in new if key in old]
    if old_common != new_common:
        changes.append(
            {
                "kind": "reordered",
                "element": "order",
                "before": [n for _, n in old],
                "after": [n for _, n in new],
            }
        )

    for field, delta in _changed_settings(before, after).items():
        change = {"kind": "changed", "element": "setting", "name": field, **delta}
        if field == "question_sampling":
            change["assignment_before_routing"] = {
                side: assignment
                for side, policy in delta.items()
                if (assignment := sampling_assignment(policy)) is not None
            }
        changes.append(change)
    return changes
