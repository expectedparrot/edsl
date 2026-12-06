"""Qualtrics choice definitions and response identities."""

from dataclasses import dataclass


def choice_definitions(raw):
    values = raw.get("Choices") or {}
    return (
        {str(i): c for i, c in enumerate(values)}
        if isinstance(values, list)
        else values
    )


def flagged(value):
    return str(value).lower() in ("true", "on", "1", "yes")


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
