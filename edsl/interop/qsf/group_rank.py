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


def group_rank_question(raw, name, css):
    """Compile an ordered choice pool with total or per-group count validation."""
    import re
    from html import unescape

    from ...questions import QuestionGroupRank
    from .choices import choice_definitions, simple_order
    from .prompt_content import styled_prompt
    from .questions import display

    selector = raw.get("SubSelector")
    config = raw.get("Configuration") or {}
    visibility = raw.get("DataVisibility") or {}
    if (
        raw.get("Selector") != "DragAndDrop"
        or selector not in ("NoColumns", "Columns")
        or not isinstance(config, dict)
        or config.keys()
        - {"QuestionDescriptionOption", "Stack", "StackItemsInGroups", "NumColumns"}
        or config.get("Stack")
        or config.get("StackItemsInGroups")
        or (selector == "Columns" and str(config.get("NumColumns", 2)) != "2")
        or any(
            raw.get(k)
            for k in (
                "QuestionJS",
                "Language",
                "GradingData",
                "DefaultChoices",
                "DynamicChoices",
                "DynamicChoicesData",
                "AnswerRandomization",
                "RecodeValues",
                "VariableNaming",
                "ChoiceDisplayLogic",
            )
        )
        or not isinstance(visibility, dict)
        or any(visibility.values())
    ):
        raise ValueError("Group/rank presentation or dynamic choices require review")
    order_policy = raw.get("Randomization")
    if order_policy and not simple_order(order_policy, "All"):
        raise ValueError("Group/rank choice order requires review")

    def label(value):
        if not isinstance(value, str) or re.search(r"<[!?/a-zA-Z]|\$\{|\{[{%#]", value):
            raise ValueError("Group/rank label needs rich or piped content")
        return unescape(value).strip()

    definitions = choice_definitions(raw)
    order = raw.get("ChoiceOrder")
    if (
        not isinstance(definitions, dict)
        or not isinstance(order, list)
        or len(order) != len(definitions)
        or set(map(str, order)) != definitions.keys()
    ):
        raise ValueError("Group/rank source choice IDs and order do not agree")
    choices = {}
    for cid in map(str, order):
        item = definitions[cid]
        if not isinstance(item, dict) or any(
            value for key, value in item.items() if key != "Display"
        ):
            raise ValueError("Group/rank choice has additional behavior")
        choices[cid] = label(item.get("Display"))
    raw_groups = raw.get("Groups")
    if not isinstance(raw_groups, list) or str(len(raw_groups)) != str(
        raw.get("NumberOfGroups")
    ):
        raise ValueError("Group/rank groups do not match the declared count")
    groups = [label(g) for g in raw_groups]
    validation = raw.get("Validation") or {}
    if not isinstance(validation, dict) or validation.keys() - {"Settings"}:
        raise ValueError("Group/rank validation requires review")
    settings = validation.get("Settings", {})
    if not isinstance(settings, dict):
        raise ValueError("Invalid group/rank validation settings")
    force = settings.get("ForceResponse", "OFF")
    kind = settings.get("Type", "None")
    if (
        force not in ("ON", "OFF")
        or settings.keys() - {"Type", "ForceResponse", "MinChoices", "MaxChoices"}
        or kind not in ("None", "ChoiceRange", "GroupChoiceRange")
    ):
        raise ValueError("Group/rank validation requires review")
    limits = {}
    if kind == "None":
        if force == "ON" or any(settings.get(k) for k in ("MinChoices", "MaxChoices")):
            raise ValueError("Group/rank required placement needs an explicit range")
    else:
        total = kind == "ChoiceRange"
        for key, target in (
            ("MinChoices", "min_items" if total else "min_per_group"),
            ("MaxChoices", "max_items" if total else "max_per_group"),
        ):
            value = settings.get(key)
            if value in (None, ""):
                continue
            if not str(value).isascii() or not str(value).isdecimal():
                raise ValueError("Invalid group/rank bound")
            limits[target] = int(value)
    if force == "ON":
        limits["min_items"] = max(1, limits.get("min_items", 0))
    text = raw.get("QuestionText") or ""
    if not isinstance(text, str):
        raise ValueError("Invalid group/rank prompt")
    prompt = display(text)
    if not prompt or any(token in text for token in ("${", "{{", "{%", "{#")):
        raise ValueError("Group/rank prompt needs a static stimulus")
    if any(
        display(raw[k]) != prompt
        for k in ("QuestionText_Safe", "QuestionText_Unsafe")
        if raw.get(k)
    ):
        raise ValueError("Group/rank alternate prompt differs from the current text")
    question = QuestionGroupRank(name, prompt, list(choices.values()), groups, **limits)
    mapping = GroupRankColumns(choices, groups)
    presentation = {
        "optional": force == "OFF",
        "columns": 2 if selector == "Columns" else 1,
    }
    if re.search(r"<[a-zA-Z]", text):
        content, rules = styled_prompt(text, name)
        presentation["prompt_content"] = content
        css[name] = rules
    return question, mapping, presentation
