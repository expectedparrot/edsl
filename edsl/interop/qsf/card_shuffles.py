"""Review a missing picture deck order in a balanced choice experiment."""

from .parallel_shuffles import infer_parallel_shuffle


def _deck(q):
    """Match one image-only pool with a single destination and an exact pick count."""
    if (q.get("QuestionType") != "PGR" or q.get("Selector") != "DragAndDrop"
            or q.get("SubSelector") != "Columns" or q.get("NumberOfGroups") != 1
            or any(q.get(k) for k in (
                "DefaultChoices", "DynamicChoices", "ChoiceDisplayLogic", "SkipLogic", "DisplayLogic",
                "InPageDisplayLogic", "Language", "GradingData", "AnswerRandomization", "QuestionJS",
            ))):
        return
    config = q.get("Configuration", {})
    if (not isinstance(config, dict)
            or config.keys() - {"QuestionDescriptionOption", "Stack", "StackItemsInGroups"}
            or any(config.get(k, False) is not False for k in ("Stack", "StackItemsInGroups"))):
        return
    groups = q.get("Groups")
    if (not isinstance(groups, list) or len(groups) != 1 or not isinstance(groups[0], str)
            or not groups[0].strip()):
        return
    choices = q.get("Choices")
    order = q.get("ChoiceOrder")
    if (not isinstance(choices, dict) or not isinstance(order, list)
            or sorted(map(str, order)) != sorted(choices)):
        return
    for item in choices.values():
        if (not isinstance(item, dict) or item.keys() - {"Image", "Display"}
                or item.get("Display") or not isinstance(item.get("Image"), dict)
                or not item["Image"].get("ImageLocation")):
            return
    validation = q.get("Validation")
    if not isinstance(validation, dict) or set(validation) != {"Settings"}:
        return
    rule = validation["Settings"]
    if (not isinstance(rule, dict) or rule.keys() - {"Type", "ForceResponse", "MinChoices", "MaxChoices"}
            or rule.get("Type") not in ("GroupChoiceRange", "ChoiceRange")
            or rule.get("ForceResponse") not in ("ON", "OFF")
            or rule.get("MinChoices") != rule.get("MaxChoices")
            or len(str(rule.get("MinChoices"))) > len(str(len(order)))
            or not str(rule.get("MinChoices")).isdecimal()
            or not 0 < int(rule["MinChoices"]) < len(order)):
        return
    return groups[0], rule["ForceResponse"]


def infer_card_shuffles(source, data, placements, layouts):
    """Require a single missing order and unanimous shuffles in parallel arms."""
    return infer_parallel_shuffle(
        source, data, placements, layouts, question_type="PGR",
        profile=lambda items: _deck(items[0]) if len(items) == 1 else None,
    )
