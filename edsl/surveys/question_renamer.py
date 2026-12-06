"""Module for renaming questions in surveys.

This module provides functionality for renaming questions in a survey and automatically
updating all references throughout the survey structure.
"""

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .survey import Survey


class QuestionRenamer:
    """Handles renaming questions and updating all references in a survey."""

    @staticmethod
    def with_renamed_question(
        survey: "Survey", old_name: str, new_name: str
    ) -> "Survey":
        """Return a new survey with a question renamed and all references updated.

        This method creates a new survey with the specified question renamed. It also
        updates all references to the old question name in:
        - Rules and expressions (both old format 'q1' and new format '{{ q1.answer }}')
        - Memory plans (focal questions and prior questions)
        - Question text piping (e.g., {{ old_name.answer }})
        - Question options that use piping
        - Instructions that reference the question
        - Question groups (keys only, not ranges since those use indices)

        Args:
            survey: The Survey instance to rename a question in.
            old_name: The current name of the question to rename
            new_name: The new name for the question

        Returns:
            Survey: A new survey with the question renamed and all references updated

        Raises:
            SurveyError: If old_name doesn't exist, new_name already exists, or new_name is invalid

        Examples:
            >>> from edsl import Survey  # doctest: +SKIP
            >>> s = Survey.example()  # doctest: +SKIP
            >>> s_renamed = s.with_renamed_question("q0", "school_preference")  # doctest: +SKIP
            >>> s_renamed.get("school_preference").question_name  # doctest: +SKIP
            'school_preference'

            >>> # Rules are also updated
            >>> s_renamed.show_rules()  # doctest: +SKIP
        """
        from .exceptions import SurveyError

        # Validate inputs
        if old_name not in survey.question_name_to_index:
            raise SurveyError(f"Question '{old_name}' not found in survey.")

        if old_name == new_name:
            raise SurveyError(f"Question name '{new_name}' already exists in survey.")

        return QuestionRenamer.with_renamed_questions(survey, {old_name: new_name})

    @staticmethod
    def with_renamed_questions(survey: "Survey", names: dict[str, str]) -> "Survey":
        """Apply the mapping once to the original names, including for swaps."""
        from .exceptions import SurveyError

        existing = set(survey.question_names)
        missing = names.keys() - existing
        if missing:
            raise ValueError(f"The following question names in rename_dict do not exist in the survey: {missing}")

        occupied = existing.difference(names)
        for new_name in names.values():
            if not isinstance(new_name, str) or not new_name.isidentifier():
                raise SurveyError(f"New question name '{new_name}' is not a valid Python identifier.")
            if new_name in occupied:
                raise SurveyError(f"Question name '{new_name}' already exists in survey or is used twice in this rename.")
            if new_name in survey.question_groups or new_name in survey._instruction_names_to_instructions:
                raise SurveyError(f"Name {new_name!r} already belongs to a group or instruction.")
            occupied.add(new_name)

        # Work on serialized data so construction rebuilds rule and name caches.
        from copy import deepcopy

        data = deepcopy(survey.to_dict())

        def rename(name):
            return names.get(name, name)

        def rename_keys(mapping):
            return {rename(name): value for name, value in mapping.items()}

        def rename_names(names):
            return [rename(name) for name in names]

        # Match literals first. An answer label or an attribute with the same
        # spelling as the question is data, not a reference to the question.
        # A Jinja test name following "is" or "is not" also has its own namespace.
        literal = r"""(?:'(?:\\.|[^'\\])*'|"(?:\\.|[^"\\])*")"""
        attribute = r"[.|]\s*\w+"
        word = r"\b\w+\b"
        template = r"\{\{.*?\}\}|\{%.*?%\}"
        jinja_tokens = re.compile(
            "|".join((literal, attribute, r"\bis\s+(?:not\s+)?\w+", word))
        )

        def piping(text):
            return re.sub(
                template,
                lambda tag: jinja_tokens.sub(
                    lambda token: rename(token.group()), tag.group()
                ),
                text,
                flags=re.S,
            )

        # A rule can mix bare names, template tags and quoted text containing tags.
        rule_tokens = re.compile(
            "|".join((literal, template, attribute, word)), flags=re.S
        )

        def rule_reference(token):
            value = token.group()
            return piping(value) if value.startswith(("{", "'", '"')) else rename(value)

        def update_templates(value):
            if isinstance(value, str):
                return piping(value)
            if isinstance(value, list):
                return [update_templates(item) for item in value]
            if isinstance(value, dict):
                return {key: update_templates(item) for key, item in value.items()}
            return value

        items = data["questions"] = update_templates(data["questions"])
        for item in items:
            if "question_name" in item:
                item["question_name"] = rename(item["question_name"])

        data["question_groups"] = rename_keys(data["question_groups"])
        collection = data["rule_collection"]
        collection["question_name_to_index"] = rename_keys(
            collection["question_name_to_index"]
        )
        for rule in collection["rules"]:
            # Templates can also appear within quoted strings in rule expressions.
            rule["expression"] = rule_tokens.sub(rule_reference, rule["expression"])
            rule["question_name_to_index"] = rename_keys(rule["question_name_to_index"])

        memory = data["memory_plan"]
        memory["survey_question_names"] = rename_names(memory["survey_question_names"])
        memory["survey_question_texts"] = [piping(q.question_text) for q in survey.questions]
        memory["data"] = rename_keys(memory["data"])
        for entry in memory["data"].values():
            entry["prior_questions"] = rename_names(entry["prior_questions"])

        if "questions_to_randomize" in data:
            data["questions_to_randomize"] = rename_names(
                data["questions_to_randomize"]
            )
        if "options_to_pin" in data:
            data["options_to_pin"] = rename_keys(data["options_to_pin"])
        if "scale_direction_randomization" in data:
            policy = data["scale_direction_randomization"]
            policy["questions"] = rename_names(policy["questions"])
        if "question_sampling" in data:
            policy = data["question_sampling"]
            for key in ("eligible_questions", "required_questions"):
                policy[key] = rename_names(policy[key])
        for block in data.get("question_order", {}).get("blocks", []):
            block["questions"] = rename_names(block["questions"])

        def rename_answer_refs(value):
            if isinstance(value, list):
                return [rename_answer_refs(item) for item in value]
            if isinstance(value, dict):
                if set(value) == {"$answer"}:
                    return {"$answer": rename(value["$answer"])}
                return {key: rename_answer_refs(item) for key, item in value.items()}
            return value

        for stage, anchors in data.get("state_steps", {}).items():
            data["state_steps"][stage] = rename_answer_refs(rename_keys(anchors))
        renamed = type(survey).from_dict(data)
        for original, question in zip(survey.questions, renamed.questions):
            # Functional questions omit their text from to_dict(). Keep the
            # in-memory text and test controls that duplicate() also preserves.
            question.question_text = piping(original.question_text)
            for field in ("override_answer", "exception_to_throw"):
                if hasattr(original, field):
                    setattr(question, field, getattr(original, field))
        return renamed
