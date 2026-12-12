"""Qualtrics choice definitions and response identities."""

from dataclasses import dataclass

from .randomization import position_list


def choice_definitions(raw):
    values = raw.get("Choices") or {}
    return (
        {str(i): c for i, c in enumerate(values)}
        if isinstance(values, list)
        else values
    )


def flagged(value):
    return str(value).lower() in ("true", "on", "1", "yes")


def simple_order(policy, kind):
    """The QSF editor can retain an explicit no-op or full-order policy."""
    return (
        isinstance(policy, dict)
        and policy.get("Type") == kind
        and not policy.keys() - {"Type", "Advanced", "TotalRandSubset"}
        and policy.get("Advanced") is None
        and policy.get("TotalRandSubset") in (None, "")
    )


def matrix_row_layout(q, raw):
    """Return ordered row IDs and pinned row IDs for a static Likert layout."""
    policy = raw.get("Randomization")
    if (
        q.type != "matrix_single"
        or raw.get("Selector") != "Likert"
        or raw.get("SubSelector") not in ("SingleAnswer", "DL")
        or not isinstance(policy, dict)
        or not policy.keys()
        <= {
            "Type",
            "Advanced",
            "TotalRandSubset",
            "ConsistentScaleReversal",
            "EvenPresentation",
        }
        or any(
            policy.get(k) not in (None, False, "false")
            for k in ("ConsistentScaleReversal", "EvenPresentation")
        )
        or policy.get("TotalRandSubset") not in (None, "")
        or any(
            raw.get(k)
            for k in (
                "DynamicChoices",
                "DynamicChoicesData",
                "DynamicAnswers",
                "DynamicAnswersData",
                "ChoiceDisplayLogic",
            )
        )
        or any(
            not isinstance(row, dict)
            or row.get("DisplayLogic")
            or flagged(row.get("TextEntry"))
            for row in choice_definitions(raw).values()
        )
    ):
        return None
    scale = raw.get("AnswerRandomization")
    if scale and scale != {"TotalRandSubset": ""} and not simple_order(scale, "None"):
        return None
    ids = [choice.id for choice in q.choices]
    if len(set(ids)) != len(ids):
        return None
    kind, advanced = policy.get("Type"), policy.get("Advanced")
    if advanced is None and kind in ("None", "All"):
        return ids, set(ids) if kind == "None" else set()
    if kind != "Advanced" or not isinstance(advanced, dict):
        return None
    if (
        advanced.keys()
        - {
            "FixedOrder",
            "RandomizeAll",
            "RandomSubSet",
            "ScaleReversal",
            "Undisplayed",
            "TotalRandSubset",
        }
        or any(
            advanced.get(k) for k in ("RandomSubSet", "ScaleReversal", "Undisplayed")
        )
        or advanced.get("TotalRandSubset") not in (None, "", 0, "0")
    ):
        return None
    slots = position_list(advanced.get("FixedOrder"))
    pool = position_list(advanced.get("RandomizeAll", []))
    if not isinstance(slots, list) or not isinstance(pool, list):
        return None
    marker = "{~Randomized~}"
    pinned = [str(slot) for slot in slots if slot != marker]
    pool = [str(cid) for cid in pool]
    if slots.count(marker) != len(pool) or sorted(pinned + pool) != sorted(ids):
        return None
    shuffled = iter(pool)
    return [next(shuffled) if slot == marker else str(slot) for slot in slots], set(pinned)


def simple_choice_draw(q, raw):
    """Return (shuffle all, subset size) for a static single-answer MC layout."""
    policy = raw.get("Randomization")
    if (
        q.type != "single_choice"
        or not isinstance(policy, dict)
        or set(policy) - {"Type", "Advanced", "TotalRandSubset"}
        or policy.get("Advanced")
        or any(
            raw.get(k)
            for k in ("DynamicChoices", "DynamicChoicesData", "ChoiceDisplayLogic")
        )
        or any(flagged(c.get("TextEntry")) for c in choice_definitions(raw).values())
    ):
        return False, None
    count = policy.get("TotalRandSubset")
    if policy.get("Type") == "All" and count in (None, ""):
        return True, None
    if (
        policy.get("Type") == "SubSet"
        and str(count).isascii()
        and str(count).isdecimal()
    ):
        size = int(count)
        if 1 <= size <= len(q.choices):
            return False, size
    return False, None


@dataclass
class CheckboxChoices:
    choices: dict[str, str]
    write_in_id: str | None = None

    def encode(self, answer):
        """Return selected source IDs and any text attached to the write-in choice."""
        if answer is None:
            return None
        if not isinstance(answer, list):
            raise ValueError("Expected a list of checkbox answer labels")
        ids = {label: cid for cid, label in self.choices.items()}
        prefix = (
            f"{self.choices[self.write_in_id]}:"
            if self.write_in_id is not None
            else None
        )
        selected = []
        values = {}
        for label in answer:
            if label in ids:
                cid = ids[label]
            elif prefix and label.casefold().startswith(prefix.casefold()):
                cid = self.write_in_id
                values[cid] = label[len(prefix) :].strip()
            else:
                raise ValueError(f"Unknown checkbox choice {label!r}")
            if cid in selected:
                raise ValueError(f"Multiple answers for a single source choice {cid}")
            selected.append(cid)
        return {"selected": selected, "write_ins": values}
