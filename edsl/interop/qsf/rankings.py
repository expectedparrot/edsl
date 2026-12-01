"""Qualtrics rank questions use one response cell per source choice."""

from dataclasses import dataclass


@dataclass
class RankColumns:
    """Map source choice IDs to the answer labels in one imported rank question."""

    choices: dict[str, str]
    count: int

    def decode(self, cells: dict[str, str], *, blank: str = "") -> list[str] | None:
        """Decode per-choice cells keyed by original choice ID, including blank cells."""
        if cells.keys() != self.choices.keys():
            raise ValueError("Rank columns must match the source choice IDs")
        positions = {}
        for choice_id, cell in cells.items():
            if cell == blank:
                continue
            if not isinstance(cell, str) or not cell.isascii() or not cell.isdecimal():
                raise ValueError(f"Invalid rank for choice {choice_id}: {cell!r}")
            position = int(cell)
            if position in positions or not 1 <= position <= self.count:
                raise ValueError(f"Duplicate or out-of-range rank {position}")
            positions[position] = self.choices[choice_id]
        if not positions:
            return None
        if len(positions) != self.count:
            raise ValueError(f"Expected {self.count} ranked choices")
        return [positions[i] for i in range(1, self.count + 1)]

    def encode(self, answer: list[str] | None, *, blank: str = "") -> dict[str, str]:
        """Encode ordered EDSL answer labels, retaining every unranked source column."""
        cells = dict.fromkeys(self.choices, blank)
        if answer is None:
            return cells
        if len(answer) != self.count or len(set(answer)) != self.count:
            raise ValueError(f"Expected {self.count} distinct ranked choices")
        ids = {label: choice_id for choice_id, label in self.choices.items()}
        for position, label in enumerate(answer, start=1):
            if label not in ids:
                raise ValueError(f"Unknown rank choice {label!r}")
            cells[ids[label]] = str(position)
        return cells


def fixed_rank_count(settings, option_count):
    if settings.get("Type") == "ConsecutiveNumberRange":
        low = str(settings.get("MinConsecutiveChoices", ""))
        high = str(settings.get("MaxConsecutiveChoices", ""))
        if low == high and low.isascii() and low.isdecimal():
            count = int(low)
            if 1 <= count <= option_count:
                return count
    raise ValueError(
        "Rank needs equal, explicit consecutive-choice bounds; review the source"
    )


def shuffles_all_choices(raw):
    policy = raw.get("Randomization")
    return (
        raw.get("QuestionType") == "RO"
        and isinstance(policy, dict)
        and policy.get("Type") == "All"
        and not policy.get("Advanced")
        and not policy.get("TotalRandSubset")
        and set(policy) <= {"Type", "Advanced", "TotalRandSubset"}
    )
