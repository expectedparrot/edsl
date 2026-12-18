"""Translate Qualtrics Meta Info into a capture on its authored Humanize page."""

from collections import defaultdict
import re

from ...coop.coop_humanize_schema import (
    _is_background_question,
    validate_humanize_schema,
)
from ...coop.exceptions import HumanizeSchemaValidationError
from .randomization import uses_source_order
from .skips import automatic_page_size, paginated_pages, source_page_elements
from .timing import check_page_visibility, page_anchors

FIELDS = {
    "Browser": ("browser", "Browser"),
    "Version": ("version", "Version"),
    "Operating System": ("operating_system", "Operating System"),
    "Screen Resolution": ("screen_resolution", "Resolution"),
    "Flash Version": ("flash_version", "Flash Version"),
    "Java Support": ("java_support", "Java Support"),
    "User Agent": ("user_agent", "User Agent"),
}


def metadata_fields(raw, element):
    tag = raw.get("DataExportTag")
    if not isinstance(tag, str) or not tag.strip() or raw.get("Selector") != "Browser":
        raise ValueError("Missing export tag or unsupported metadata selector")
    choices = raw.get("Choices")
    config = raw.get("Configuration") or {}
    visibility = raw.get("DataVisibility") or {}
    if (
        not isinstance(choices, dict)
        or not isinstance(visibility, dict)
        or not isinstance(config, dict)
    ):
        raise ValueError("Malformed browser metadata declaration")
    if (
        element.raw.keys() - {"Type", "QuestionID"}
        or any(
            raw.get(k)
            for k in (
                "QuestionJS",
                "InPageDisplayLogic",
                "SkipLogic",
                "ChoiceDisplayLogic",
                "PrivateData",
                "Language",
                "ChoiceDataExportTags",
                "Randomization",
                "RecodeValues",
                "DynamicChoices",
                "DynamicChoicesData",
            )
        )
        or any(visibility.values())
        or config.keys() - {"QuestionDescriptionOption"}
        or raw.get("Validation")
        not in (None, "None", {}, {"Settings": {"Type": "None"}})
    ):
        raise ValueError("Browser metadata has custom behavior or export settings")
    ids = {}
    fields = {}
    for choice_id, choice in choices.items():
        label = choice.get("Display") if isinstance(choice, dict) else None
        if label not in FIELDS or FIELDS[label][0] in fields:
            raise ValueError("Unknown or repeated browser field")
        name, suffix = FIELDS[label]
        fields[name] = f"{tag}_{suffix}"
        ids[name] = str(choice_id)
    if not fields:
        raise ValueError("No declared browser fields")
    order = raw.get("ChoiceOrder")
    if order is not None:
        if not isinstance(order, list) or not order or any(type(i) not in (str, int) for i in order):
            raise ValueError("Browser field order and choices disagree")
        keys = list(map(str, order))
        if len(set(keys)) != len(keys) or not set(keys) <= choices.keys():
            raise ValueError("Browser field order and choices disagree")
        # ChoiceOrder controls display. A hidden Meta item has no visible
        # choices. Accept a partial order only for a complete, unmodified
        # set of standard input declarations and retain the discrepancy.
        if len(keys) < len(choices) and (
            len(fields) != len(FIELDS) or any(
                set(c) != {"Display", "TextEntry"} or type(c["TextEntry"]) is not int
                or c["TextEntry"] != 1 for c in choices.values()
            )
        ):
            raise ValueError("Browser field order and choices disagree")
    return fields, ids


def _order_details(raw, ids):
    order = raw.get("ChoiceOrder")
    if not order or len(order) == len(ids):
        return {}
    listed = set(map(str, order))
    return {
        "source_choice_order": list(order),
        "fields_outside_order": [name for name, key in ids.items() if key not in listed],
    }


def user_agent_comparison(test, compiler, preceding):
    """Recognize an exact field locator on an earlier, submitted metadata page."""
    qid = test.get("QuestionID")
    compiler_raw = compiler.raw
    raw = compiler_raw[qid]
    page_size = automatic_page_size(compiler.source.options.raw)
    if page_size is None:
        return None
    value = test.get("RightOperand")
    operator = test.get("Operator")
    if (
        operator not in ("Contains", "DoesNotContain")
        or not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9 ._/-]{1,128}", value)
        or not value.strip() or test.get("QuestionIDFromLocator", qid) != qid
        or test.get("QuestionIsInLoop") not in (None, "no")
        or raw.get("DisplayLogic")
        or test.keys() - {
            "Type", "LogicType", "QuestionID", "QuestionIDFromLocator", "QuestionIsInLoop",
            "ChoiceLocator", "LeftOperand", "Operator", "RightOperand", "Description",
            "Conjunction", "Conjuction",
        }
    ):
        return None
    for block, _, _, rows, eligibility, _ in compiler.occurrences:
        if block.id not in preceding or qid not in rows or qid in eligibility or not uses_source_order(block):
            continue
        element = next(e for e in block.elements if e.question_id == qid)
        # An isolated item never obtains a measurement.
        if not any(
            element in page and any(rows.get(e.question_id, (None, []))[1] for e in page)
            for _, page, _ in paginated_pages(block, compiler_raw, page_size)
        ):
            return None
        try:
            _, ids = metadata_fields(raw, element)
        except (TypeError, ValueError):
            return None
        if "user_agent" not in ids:
            return None
        locator = f"q://{qid}/ChoiceTextEntryValue/{ids['user_agent']}"
        if test.get("ChoiceLocator") == locator and test.get("LeftOperand", locator) == locator:
            return ("in" if operator == "Contains" else "not in"), value
    return None


def _terminal_captures(records, root, endings):
    """A reused closing block has one logical observation across its exits."""
    if not root or len(records) < 2 or any("capture" not in r for r in records):
        return {}
    first = records[0]
    block = first["block_id"]
    pages = set()
    for r in records:
        capture = r["capture"]
        if (r["qid"] != first["qid"] or r["block_id"] != block
                or r["source_page"] != first["source_page"] or capture.get("user_agent_field")
                or capture["fields"] != first["capture"]["fields"] or capture["page"] in pages):
            return {}
        pages.add(capture["page"])

    # Count every occurrence, even under unsupported containers. Only plain
    # root and branch sequences have a guaranteed immediate successor here.
    visits = {}
    pending = [(root, True)]
    while pending:
        parent, ordered = pending.pop()
        for i, child in enumerate(parent.children):
            pending.append((child, ordered and child.type == "branch"))
            if child.type not in ("standard", "block") or child.block_id != block:
                continue
            if not ordered or child.id in visits or i + 1 == len(parent.children):
                return {}
            end = parent.children[i + 1]
            if (end.type != "end_survey" or not end.id
                    or (end.id not in endings and end is not root.children[-1])):
                return {}
            visits[child.id] = end.id
    if len(visits) == len(records) and visits.keys() == {r["flow_id"] for r in records}:
        return visits
    return {}


def bind_browser_metadata(
    survey, occurrences, raw_questions, options, *, in_page_conditions=(), submitted_followups=(),
    layout_blocks=(), user_agent_fields=None, sampled_pages=None,
    terminal_flow=None, endings=(),
):
    if not any(q.get("QuestionType") == "Meta" for q in raw_questions.values()):
        return []
    names = survey.question_names
    groups = {
        tuple(names[a : b + 1]): group
        for group, (a, b) in survey.question_groups.items()
    }
    records = []
    for block, flow_id, _, rows, eligibility, domains in occurrences:
        pages = defaultdict(list)
        page_size = 0 if (flow_id, block.id) in layout_blocks else automatic_page_size(options)
        for number, element in source_page_elements(block, raw_questions, page_size or 0):
            pages[number].append(element)
        for number, page in pages.items():

            def kind(e):
                return raw_questions.get(e.question_id, {}).get("QuestionType")

            # Ordinary follow-ups read a submitted answer. The importer has
            # already placed them behind an implicit submit boundary. A Meta
            # item before that boundary belongs to the decision page only.
            cut = next((
                i for i, e in enumerate(page)
                if (items := rows.get(e.question_id, (None, []))[1])
                and items[0].question_name in submitted_followups
            ), len(page))
            for element in (e for e in page if kind(e) == "Meta"):
                qid = element.question_id
                raw = raw_questions[qid]
                record = dict(
                    qid=qid,
                    block_id=block.id,
                    flow_id=flow_id,
                    source_page=number,
                    export_tag=raw.get("DataExportTag"),
                )
                records.append(record)
                try:
                    fields, ids = metadata_fields(raw, element)
                    record.update(_order_details(raw, ids))
                    fixed_order = uses_source_order(block)
                    sampled = (sampled_pages or {}).get((flow_id, block.id))
                    if page_size is None or not (fixed_order or sampled):
                        raise ValueError("Source page order or pagination needs review")
                    segment = page
                    if cut < len(page) and element in page[:cut] and not raw.get("DisplayLogic"):
                        segment = page[:cut]
                        record["submitted_before"] = page[cut].question_id
                    members = [e for e in segment if kind(e) not in {"Meta", "Timing"}]
                    for e in segment:
                        if e.question_id in eligibility:
                            raise ValueError(eligibility[e.question_id])
                    # A Meta item samples the browser only when its page is
                    # displayed. An isolated item cannot cause a page visit.
                    # Check the source, never the number of converted prompts.
                    if len(page) == 1 and not raw.get("DisplayLogic") and not page_size and not sampled:
                        record["inactive_template"] = _template(raw, qid, fields, ids)
                        continue
                    if any(not rows.get(e.question_id, (None, []))[1] for e in members):
                        raise ValueError("Source page has an unmapped member")
                    items = [item for e in members for item in rows[e.question_id][1]]
                    names_on_page = tuple(item.question_name for item in items)
                    if sampled and sampled != names_on_page:
                        raise ValueError("Browser metadata does not cover the sampled page")
                    group = groups.get(names_on_page)
                    if (
                        not group
                        or not any(not _is_background_question(item) for item in items)
                        or any(item.question_type == "interview" for item in items)
                    ):
                        raise ValueError(
                            "Browser metadata requires its visible source page"
                        )
                    anchors = page_anchors(members, rows, in_page_conditions)
                    if check_page_visibility(
                        raw, anchors, rows, raw_questions, domains, allow_empty_route=True
                    ):
                        record["skip_if_empty"] = True
                    record.update(
                        choice_ids=ids,
                        capture=dict(key="qsf_" + qid, page=group, fields=fields),
                    )
                    if user_agent_fields and qid in user_agent_fields:
                        record["capture"]["user_agent_field"] = user_agent_fields[qid]
                except (ValueError, TypeError) as exc:
                    record["reason"] = str(exc)
    by_tag = defaultdict(list)
    for r in records:
        by_tag[r["export_tag"]].append(r)
    for group in by_tag.values():
        if len(group) == 1:
            continue
        terminal = _terminal_captures(group, terminal_flow, endings)
        for r in group:
            if terminal:
                r["capture"]["shared_across_pages"] = True
                r["end_flow_id"] = terminal[r["flow_id"]]
                continue
            if "capture" not in r and "inactive_template" not in r:
                continue
            r.pop("capture", None)
            r.pop("inactive_template", None)
            r["reason"] = "Export tag or source placement is repeated"
    captures = [r["capture"] for r in records if "capture" in r]
    if captures:
        try:
            validate_humanize_schema(
                survey,
                {"survey": {"presentation": "group", "browser_metadata": captures}},
            )
        except HumanizeSchemaValidationError as exc:
            for r in records:
                if r.pop("capture", None):
                    r["reason"] = str(exc).splitlines()[0]
    return records


def deleted_metadata_template(raw, element):
    if raw.get("DisplayLogic"):
        raise ValueError("Deleted metadata has a page-dependent display condition")
    fields, ids = metadata_fields(raw, element)
    return _template(raw, element.question_id, fields, ids)


def _template(raw, qid, fields, ids):
    return dict(
        qid=qid,
        key="qsf_" + qid,
        export_tag=raw["DataExportTag"],
        choice_ids=ids,
        fields=fields,
        **_order_details(raw, ids),
    )


def bind_metadata_to_page(template, page):
    """Activate an inactive metadata item on an explicitly chosen Humanize page."""
    from ...coop.browser_metadata import BrowserMetadataCapture

    capture = BrowserMetadataCapture(
        key=template["key"], fields=template["fields"], page=page
    )
    return capture.model_dump(exclude_none=True)
