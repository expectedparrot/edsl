"""Translate Qualtrics Meta Info into a capture on its authored Humanize page."""

from collections import Counter, defaultdict

from ...coop.coop_humanize_schema import (
    _is_background_question,
    validate_humanize_schema,
)
from ...coop.exceptions import HumanizeSchemaValidationError
from .randomization import uses_source_order
from .skips import source_page_elements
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
    order = raw.get("ChoiceOrder")
    if order is not None and (
        not isinstance(order, list) or sorted(map(str, order)) != sorted(choices)
    ):
        raise ValueError("Browser field order and choices disagree")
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
    return fields, ids


def bind_browser_metadata(
    survey, occurrences, raw_questions, options, *, in_page_conditions=(), submitted_followups=()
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
        for number, element in source_page_elements(block, raw_questions):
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
                    if not uses_source_order(block) or options.get(
                        "QuestionsPerPage"
                    ) not in (None, "", "0", 0):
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
                    if len(page) == 1 and not raw.get("DisplayLogic"):
                        record["inactive_template"] = _template(raw, qid, fields, ids)
                        continue
                    if any(not rows.get(e.question_id, (None, []))[1] for e in members):
                        raise ValueError("Source page has an unmapped member")
                    items = [item for e in members for item in rows[e.question_id][1]]
                    group = groups.get(tuple(item.question_name for item in items))
                    if (
                        not group
                        or not any(not _is_background_question(item) for item in items)
                        or any(item.question_type == "interview" for item in items)
                    ):
                        raise ValueError(
                            "Browser metadata requires its visible source page"
                        )
                    anchors = page_anchors(members, rows, in_page_conditions)
                    check_page_visibility(raw, anchors, rows, raw_questions, domains)
                    record.update(
                        choice_ids=ids,
                        capture=dict(key="qsf_" + qid, page=group, fields=fields),
                    )
                except (ValueError, TypeError) as exc:
                    record["reason"] = str(exc)
    counts = Counter(r["export_tag"] for r in records)
    for r in records:
        if ("capture" in r or "inactive_template" in r) and counts[r["export_tag"]] > 1:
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
    )


def bind_metadata_to_page(template, page):
    """Activate an inactive metadata item on an explicitly chosen Humanize page."""
    from ...coop.browser_metadata import BrowserMetadataCapture

    capture = BrowserMetadataCapture(
        key=template["key"], fields=template["fields"], page=page
    )
    return capture.model_dump()
