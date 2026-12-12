"""Map the group and rank columns of a Qualtrics Pick, Group, & Rank item."""

from dataclasses import dataclass


@dataclass
class GroupRankColumns:
    """Group codes follow source order from zero. Positions start at one per group."""

    choices: dict[str, str]
    groups: list[str]

    def __post_init__(self):
        if not self.choices or len(set(self.choices.values())) != len(self.choices):
            raise ValueError("A choice needs a unique label for group/rank export.")
        if not self.groups or len(set(self.groups)) != len(self.groups):
            raise ValueError("A group needs a unique label for group/rank export.")

    def decode(self, group_cells, rank_cells, *, blank=""):
        """Decode a numeric export, retaining unassigned items and blank responses."""
        if (
            group_cells.keys() != self.choices.keys()
            or rank_cells.keys() != self.choices.keys()
        ):
            raise ValueError("Group and rank columns must match the source choice IDs.")
        positions = {group: {} for group in self.groups}
        for cid, label in self.choices.items():
            group_cell, rank_cell = group_cells[cid], rank_cells[cid]
            if group_cell == rank_cell == blank:
                continue
            for cell in (group_cell, rank_cell):
                if (
                    not isinstance(cell, str)
                    or not cell.isascii()
                    or not cell.isdecimal()
                ):
                    raise ValueError(
                        f"Expected both a group and a rank for choice {cid}."
                    )
            group, rank = int(group_cell), int(rank_cell)
            if str(group) != group_cell or str(rank) != rank_cell:
                raise ValueError("Expected canonical integer group and rank codes.")
            if group >= len(self.groups) or rank < 1:
                raise ValueError(
                    f"Group or rank outside the source domain for choice {cid}."
                )
            members = positions[self.groups[group]]
            if rank in members:
                raise ValueError("Duplicate rank within a group.")
            members[rank] = label
        if not any(positions.values()):
            return None
        result = {}
        for group, members in positions.items():
            if set(members) != set(range(1, len(members) + 1)):
                raise ValueError("Ranks within a group must be consecutive.")
            result[group] = [members[i] for i in range(1, len(members) + 1)]
        return result

    def encode(self, answer, *, blank=""):
        """Return (group cells, rank cells), each keyed by the authored choice ID."""
        groups, ranks = dict.fromkeys(self.choices, blank), dict.fromkeys(
            self.choices, blank
        )
        if answer is None:
            return groups, ranks
        if not isinstance(answer, dict) or answer.keys() != set(self.groups):
            raise ValueError("Answer must contain each source group.")
        ids = {label: cid for cid, label in self.choices.items()}
        assigned = set()
        for index, group in enumerate(self.groups):
            if not isinstance(answer[group], list):
                raise ValueError("Each group needs an ordered list of choices.")
            for rank, label in enumerate(answer[group], start=1):
                if not isinstance(label, str) or label not in ids or label in assigned:
                    raise ValueError("Unknown or repeated group/rank choice.")
                assigned.add(label)
                groups[ids[label]] = str(index)
                ranks[ids[label]] = str(rank)
        return groups, ranks
