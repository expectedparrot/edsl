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
                changes.append(
                    {
                        "kind": "changed",
                        "element": key[0],
                        "name": key[1],
                        "fields": fields,
                    }
                )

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

    old_settings = {k: v for k, v in before.items() if k != "questions"}
    new_settings = {k: v for k, v in after.items() if k != "questions"}
    for field, delta in _changed_values(old_settings, new_settings).items():
        changes.append(
            {"kind": "changed", "element": "setting", "name": field, **delta}
        )
    return changes
