"""Count flow-referenced QSF features in a directory of QSFs without executing surveys."""

import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path

from edsl import QuestionCheckBox, QuestionMatrix, QuestionRank
from edsl.questions.exceptions import QuestionAnswerValidationError
from edsl.interop.qsf.choices import choice_definitions, flagged
from edsl.surveys.qsf_parser import QSFParser


def inspect_questions(data):
    source = QSFParser(data).parse()
    # Source block references establish potential exposure, including conditional arms.
    # Unlinked definitions and trash blocks are common in archived instruments.
    block_ids = set()
    pending = [source.flow]
    while pending:
        node = pending.pop()
        if node.type in ("standard", "block"):
            block_ids.add(node.block_id)
        pending.extend(node.children)
    qids = {
        element.question_id
        for block in source.blocks
        if block.id in block_ids and block.type != "trash"
        for element in block.elements
        if element.kind == "question"
    }
    raw = {
        e["Payload"].get("QuestionID", e["PrimaryAttribute"]): e["Payload"]
        for e in data["SurveyElements"]
        if e["Element"] == "SQ"
    }
    findings = []
    for q in source.questions:
        if q.id not in qids:
            continue
        item = raw[q.id]
        choices = choice_definitions(item).values()
        if item.get("QuestionType") == "RO" and any(
            flagged(c.get("TextEntry")) for c in choices if isinstance(c, dict)
        ):
            findings.append(("RankChoiceTextEntry", q.id))
        if q.type == "multi_choice" and any(
            flagged(c.get("ExclusiveAnswer")) for c in choices if isinstance(c, dict)
        ):
            findings.append(("ExclusiveCheckboxChoice", q.id))
    return findings


def native_controls():
    """Exercise EDSL directly so a source parser failure cannot masquerade as a feature gap."""
    checkbox = QuestionCheckBox(
        question_name="choice",
        question_text="Select all that apply.",
        question_options=["A", "B", "None"],
        use_code=False,
        exclusive_options=["None"],
    )
    rank = QuestionRank(
        question_name="rank",
        question_text="Rank the trips.",
        question_options=["X", "Y"],
        choice_fields={"X": {"type": "number"}, "Y": {"type": "number"}},
        num_selections=2,
        use_code=False,
    )
    response = rank.response_model.model_validate(
        {"answer": {"ranking": ["Y", "X"], "choice_values": {"X": 15, "Y": 30}}}
    ).model_dump()
    matrix = {}
    for mode, settings in [
        ("standard", {}),
        ("permissive", {"permissive": True}),
        ("optional_rows", {"allow_partial": True}),
    ]:
        question = QuestionMatrix(
            question_name="rating",
            question_text="Rate each row.",
            question_items=["X", "Y"],
            question_options=["A", "B"],
            **settings,
        )
        observations = {}
        for kind, value in [
            ("complete", {"X": "A", "Y": "B"}),
            ("partial", {"X": "A"}),
        ]:
            try:
                observations[kind] = question._validate_answer({"answer": value})[
                    "answer"
                ]
            except QuestionAnswerValidationError:
                observations[kind] = "rejected"
        matrix[mode] = observations
    try:
        mixed = checkbox._validate_answer({"answer": ["A", "None"]})["answer"]
    except QuestionAnswerValidationError:
        mixed = "rejected"
    return {
        "checkbox_mixed_answer": mixed,
        "matrix_answers": matrix,
        "rank_response": response,
    }


def audit(directory):
    seen = set()
    counts = Counter()
    instruments = Counter()
    examples = defaultdict(list)
    errors = Counter()
    failures = []
    files = 0
    for path in sorted(directory.rglob("*")):
        if path.suffix.lower() != ".qsf" or not path.is_file():
            continue
        files += 1
        content = path.read_bytes()
        digest = hashlib.sha256(content).digest()
        if digest in seen:
            continue
        seen.add(digest)
        try:
            findings = inspect_questions(json.loads(content))
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            errors[type(error).__name__] += 1
            if len(failures) < 5:
                failures.append([str(path.relative_to(directory)), str(error)])
            continue
        instruments.update({feature for feature, _ in findings})
        for feature, source_id in findings:
            counts[feature] += 1
            if len(examples[feature]) < 3:
                examples[feature].append([str(path.relative_to(directory)), source_id])
    return dict(
        native_controls=native_controls(),
        files=files,
        unique=len(seen),
        parsed=len(seen) - sum(errors.values()),
        errors=errors,
        error_examples=failures,
        instruments=instruments,
        questions=counts,
        examples=examples,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    if not args.directory.is_dir():
        parser.error("directory must be an existing folder of QSF files")
    print(json.dumps(audit(args.directory), indent=2, sort_keys=True))
