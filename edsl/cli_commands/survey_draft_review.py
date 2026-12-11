"""Review a text questionnaire and apply independently authored corrections."""

import json
from pathlib import Path

import click

from edsl.cli_shared import EXIT_ERROR, EXIT_USAGE, EXIT_VALIDATION, error, output, private_output


REVIEW_GUIDE = [
    "Read the introduction, routing, scale conventions and any supplied design brief before marking individual items.",
    "For each finding, quote the wording or options, identify who would have trouble answering, and explain how that would distort the data. Use the project's flaw taxonomy when provided.",
    "Keep a working item verbatim. A possible style improvement, an unrequested new variable or a hypothetical use of the data is insufficient evidence of a measurement problem.",
    "Repair the demonstrated problem with the smallest fieldable change. Preserve the construct, respondent population, reference period and response metric wherever possible. When splitting a question, retain both concepts.",
    "Check the revised instrument as a respondent: follow each relevant route, read the actual scale, and verify that every substantive edit corresponds to a finding.",
]


def apply_draft_edits(source, edits):
    if not isinstance(edits, list):
        raise ValueError("Expected a JSON list of edits with original and replacement text.")
    spans = []
    for number, edit in enumerate(edits, 1):
        if not isinstance(edit, dict):
            raise ValueError(f"Edit {number} must be an object.")
        original, replacement = edit.get("original"), edit.get("replacement")
        if not isinstance(original, str) or not original or not isinstance(replacement, str):
            raise ValueError(f"Edit {number} requires nonempty original text and a string replacement.")
        start = source.find(original)
        if start < 0 or source.find(original, start + 1) >= 0:
            raise ValueError(f"Edit {number} must match exactly once. Include an item ID or surrounding text.")
        spans.append((start, start + len(original), replacement))
    pieces = []
    cursor = 0
    for start, end, replacement in sorted(spans):
        if start < cursor:
            raise ValueError("Two edits overlap in the original draft.")
        pieces.extend((source[cursor:start], replacement))
        cursor = end
    pieces.append(source[cursor:])
    return "".join(pieces)


@click.command("review-draft")
@click.argument("draft", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--edits", type=click.Path(exists=True, dir_okay=False, path_type=Path),
              help="JSON list of exact original and replacement passages.")
@click.option("--output", "-o", "destination", type=click.Path(dir_okay=False, path_type=Path),
              help="Save the edited questionnaire to a separate text file.")
def review_draft(draft, edits, destination):
    """Read a UTF-8 text or Markdown questionnaire with offline review guidance."""
    if bool(edits) != bool(destination):
        error("USAGE_ERROR", "Supply both --edits and --output to save a revision.", exit_code=EXIT_USAGE)
    if destination and destination.resolve() in (draft.resolve(), edits.resolve()):
        error("USAGE_ERROR", "Choose an output separate from both inputs.", exit_code=EXIT_USAGE)
    try:
        source = draft.read_bytes().decode("utf-8")
        if not source.strip() or "\0" in source:
            raise ValueError("Expected a nonempty text questionnaire.")
        if edits is None:
            output({"source": str(draft), "review_guide": REVIEW_GUIDE, "instrument": source,
                    "edit_help": "ep surveys review-draft --help"})
            return
        changes = json.loads(edits.read_text(encoding="utf-8"))
        revised = apply_draft_edits(source, changes)
        with private_output(destination) as temp:
            temp.write_bytes(revised.encode("utf-8"))
        output({"source": str(draft), "edits_applied": len(changes), "saved": {"path": str(destination)}})
    except ValueError as exc:
        error("VALIDATION_ERROR", str(exc), exit_code=EXIT_VALIDATION)
    except OSError as exc:
        error("FILE_ERROR", str(exc), exit_code=EXIT_ERROR)
