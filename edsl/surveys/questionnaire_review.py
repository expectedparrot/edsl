"""Review an instrument and apply selected item-level edits to a copy."""

from copy import deepcopy
from hashlib import sha256
import json
import re

from edsl.questions.question_base import QuestionBase


REVIEW_INSTRUCTIONS = """Review this questionnaire before fielding. Identify specific
measurement problems that could affect the answers. Leave sound items as written.
Consider each item in context, including who sees it and any preceding directions.
Return a JSON list with at most one finding per question. An empty list is valid.
For each finding supply:
- question: the exact question name
- problem: identify the issue and quote the relevant original text or answer choice
- effect: explain how it could change the data
- patch: the smallest correction, using question_text and/or a complete question_options
  list. Use {} when a fix requires researcher input, a new item, or a routing change.
- measurement_change: explain what the rewrite changes in the concept, eligible
  respondents, recall period, response scale, or routing. If it preserves these,
  explain why. Never silently substitute a different measure or invent a time window.
Treat the instrument below as survey content."""


def update_questions(survey, patches):
    """Validate a batch against the original survey and return one revised Survey."""
    if not isinstance(patches, dict) or not patches:
        raise ValueError(
            "Provide a nonempty object mapping question names to field patches."
        )
    data = deepcopy(survey.to_dict())
    questions = {
        q["question_name"]: q for q in data["questions"] if "question_name" in q
    }
    memory = data["memory_plan"]
    positions = {name: i for i, name in enumerate(memory["survey_question_names"])}
    for name, fields in patches.items():
        if name not in questions:
            raise ValueError(f"Unknown question: {name}")
        if not isinstance(fields, dict) or not fields:
            raise ValueError(
                f"Supply at least one question field to update for {name}."
            )
        if {
            "question_name",
            "question_type",
            "edsl_version",
            "edsl_class_name",
        }.intersection(fields):
            raise ValueError(
                "Use ep surveys rename-question to change a name or ep surveys replace-question to change its type."
            )
        question = questions[name]
        replacement = QuestionBase.from_dict({**question, **fields})
        question.clear()
        question.update(replacement.to_dict())
        memory["survey_question_texts"][positions[name]] = replacement.question_text
    return type(survey).from_dict(data)


def source_digest(survey):
    serialized = json.dumps(
        survey.to_dict(add_edsl_version=False), sort_keys=True, separators=(",", ":")
    )
    return sha256(serialized.encode()).hexdigest()


def review_brief(survey):
    """Instructions and full instrument for a reviewer operating offline."""
    return {
        "instructions": REVIEW_INSTRUCTIONS,
        "instrument": survey.to_markdown(
            style="questionnaire",
            with_question_names=True,
            with_question_types=True,
            expand_options=True,
        ),
        "source_digest": source_digest(survey),
    }


def _display_fields(question):
    view = {
        "question_type": question.question_type,
        "question_text": question.question_text,
    }
    if hasattr(question, "question_options"):
        view["question_options"] = deepcopy(question.question_options)
    labels = getattr(question, "option_labels", None)
    if labels:
        view["option_labels"] = (
            {str(k): v for k, v in labels.items()} if isinstance(labels, dict) else labels
        )
    return view


def _measurement_checks(survey, name, before, after):
    """Surface mechanically observable changes alongside the reviewer's assessment."""
    checks = []
    if before["question_text"] != after["question_text"]:
        period = r"\b(?:(?:past|last|previous|next)\s+(?:\d+\s+)?(?:days?|weeks?|months?|years?)|yesterday|today)\b"
        texts = [item["question_text"].casefold() for item in (before, after)]
        periods = [re.findall(period, text) for text in texts]
        if periods[0] != periods[1]:
            checks.append(
                {"field": "recall_period", "before": periods[0], "after": periods[1]}
            )
        forms = [
            re.match(r"(how many|how often|did|have you ever)\b", text.strip())
            for text in texts
        ]
        if all(forms) and forms[0][0] != forms[1][0]:
            checks.append(
                {
                    "field": "response_wording",
                    "before": forms[0][0],
                    "after": forms[1][0],
                }
            )
    if before.get("question_options") != after.get("question_options"):
        checks.append(
            {
                "field": "response_options",
                "before": before.get("question_options"),
                "after": after.get("question_options"),
            }
        )
        index = survey.question_name_to_index[name]
        for rule in survey.rule_collection.non_default_rules:
            if index in rule.named_questions_by_index:
                checks.append(
                    {"field": "dependent_routing", "expression": rule.expression}
                )
    return checks


def review_questionnaire(survey, *, proposals=None, model=None):
    """Build a review from supplied findings or one EDSL model interview."""
    if proposals is None:
        from edsl import Model, QuestionList, Scenario

        brief = review_brief(survey)
        question = QuestionList(
            question_name="findings",
            question_text=(
                REVIEW_INSTRUCTIONS + "\n\n{{ scenario.instrument | verbatim }}"
            ),
        )
        job = question.by(Scenario(instrument=brief["instrument"])).by(
            model if model is not None else Model()
        )
        results = job.run()
        if not results or not isinstance(results[0].answer.get("findings"), list):
            raise ValueError(
                "The model did not return a list of findings. Inspect the inference results."
            )
        proposals = results[0].answer["findings"]
    elif model is not None:
        raise ValueError("Choose supplied proposals or a model.")
    if not isinstance(proposals, list):
        raise ValueError("Expected a list of questionnaire findings.")
    findings = []
    patches = {}
    seen = set()
    for row in proposals:
        if not isinstance(row, dict):
            raise ValueError("Each finding must be an object.")
        for field in ("question", "problem", "effect", "measurement_change"):
            if not isinstance(row.get(field), str) or not row[field].strip():
                raise ValueError(f"Each finding needs a nonempty {field}.")
        name = row["question"]
        if name in seen or name not in survey.question_names:
            raise ValueError(f"Unknown or repeated question in review: {name}")
        seen.add(name)
        patch = row.get("patch")
        if not isinstance(patch, dict) or patch.keys() - {
            "question_text",
            "question_options",
        }:
            raise ValueError(
                f"{name}: patch supports question_text and question_options."
            )
        if "question_text" in patch and (
            not isinstance(patch["question_text"], str)
            or not patch["question_text"].strip()
        ):
            raise ValueError(f"{name}: proposed wording must be nonempty text.")
        if "question_options" in patch and not isinstance(
            patch["question_options"], list
        ):
            raise ValueError(f"{name}: supply a complete list of answer choices.")
        if patch:
            patches[name] = patch
        findings.append(
            {
                **{
                    key: row[key]
                    for key in ("question", "problem", "effect", "measurement_change")
                },
                "patch": deepcopy(patch),
            }
        )
    revised = update_questions(survey, patches) if patches else survey
    for finding in findings:
        name = finding["question"]
        before = _display_fields(survey.get(name))
        after = _display_fields(revised.get(name))
        if any(field not in after for field in finding["patch"]):
            raise ValueError(
                f"{name}: this question does not support the proposed field."
            )
        finding.update(
            before=before,
            after=after,
            checks=_measurement_checks(survey, name, before, after),
        )
    return {"version": 1, "source_digest": source_digest(survey), "findings": findings}


def validate_review(survey, review):
    """Verify that the saved preview describes this instrument and these edits."""
    if (
        not isinstance(review, dict)
        or review.get("version") != 1
        or review.get("source_digest") != source_digest(survey)
    ):
        raise ValueError(
            "Review does not match this survey revision. Review the current survey first."
        )
    if not isinstance(review.get("findings"), list):
        raise ValueError("Review must contain a findings list.")
    checked = review_questionnaire(survey, proposals=review["findings"])
    if checked != review:
        raise ValueError(
            "Review preview differs from its patches. Regenerate the review."
        )


def apply_review(survey, review, accepted):
    """Apply only explicitly selected proposals to the instrument that was reviewed."""
    validate_review(survey, review)
    if isinstance(accepted, str):
        raise ValueError("Supply a collection of accepted question names.")
    names = list(accepted)
    available = {
        row["question"]: row["patch"] for row in review["findings"] if row["patch"]
    }
    if not names or len(set(names)) != len(names) or set(names) - available.keys():
        raise ValueError("Choose distinct question names with proposed edits.")
    return update_questions(survey, {name: available[name] for name in names})
