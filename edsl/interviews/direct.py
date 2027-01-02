"""Render questions and validate raw answers from a direct respondent."""

import json
from dataclasses import dataclass
from hashlib import sha256

from jinja2 import StrictUndefined, TemplateError


def has_dynamic_options(question):
    from edsl.questions.question_base_gen_mixin import TemplateRenderer

    declared = getattr(question, "question_options", None)
    return isinstance(declared, (str, dict)) or (
        isinstance(declared, list)
        and any(TemplateRenderer.has_jinja_syntax(v) for v in declared)
    )


@dataclass
class DirectInterview:
    survey: object
    agent: object
    scenario: object
    index: int
    count: int
    indices: dict
    iteration: int
    contextual: bool

    def summary(self):
        if not self.contextual:
            return {}
        return {
            "interview_index": self.index,
            "planned_interviews": self.count,
            "indices": self.indices,
            "iteration": self.iteration,
        }

    def digest(self):
        from edsl.surveys.questionnaire_review import source_digest

        original = source_digest(self.survey)
        if not self.contextual:
            return original
        payload = [
            original,
            self.summary(),
            self.agent.to_dict(add_edsl_version=False),
            self.scenario.to_dict(add_edsl_version=False),
        ]
        return sha256(
            json.dumps(payload, sort_keys=True, default=str).encode()
        ).hexdigest()

    def replacements(self):
        scenario = {k: v for k, v in self.scenario.items() if not k.startswith("_")}
        traits = self.agent.visible_traits
        return {**scenario, "scenario": scenario, "agent": traits, "persona": traits}

    def route_context(self):
        return {
            f"{prefix}.{k}": v
            for prefix, values in (
                ("agent", self.agent.visible_traits),
                ("scenario", self.scenario),
            )
            for k, v in values.items()
        }

    def render(self, question, answers=None):
        from edsl.utilities.jinja import make_environment
        from edsl.questions.question_base_gen_mixin import TemplateRenderer

        if not question.parameters and not has_dynamic_options(question):
            return question
        try:
            context = self.replacements()
            for name, value in (answers or {}).items():
                context[name] = {"answer": value}
            rendered = question.render(
                context,
                jinja_env=make_environment(undefined=StrictUndefined),
            )
        except (TemplateError, ValueError, TypeError, AttributeError) as exc:
            raise ValueError(
                f"Cannot render {question.question_name!r}. Check the scenario and agent fields. {exc}"
            ) from exc
        if TemplateRenderer.has_jinja_syntax(
            rendered.question_text
        ) or has_dynamic_options(rendered):
            raise ValueError(
                f"Question {question.question_name!r} needs rendered wording or options."
            )
        return rendered


def question_contract(interview, q):
    """Show the participant instructions and the raw JSON value expected by the response model."""
    from edsl.prompts import Prompt

    name = q.question_name
    context = interview.replacements()
    survey = interview.survey
    instructions = [
        Prompt(i.text).render(context).text
        for i in survey._relevant_instructions(survey.get(name))
    ]
    # The direct-response API takes an answer only, never a second line of commentary.
    prompt = (
        q.get_instructions()
        .render({**context, **q.data, "include_comment": False})
        .text
    )
    instructions.append(
        "\n".join(line.strip() for line in prompt.splitlines() if line.strip())
    )
    result = {
        "name": name,
        "question_text": q.question_text,
        "question_type": q.question_type,
        "question_options": getattr(q, "question_options", None),
        "instructions": "\n\n".join(instructions),
    }
    if hasattr(q, "question_items"):
        result["question_items"] = q.question_items
    if interview.contextual and (
        interview.agent.visible_traits
        or interview.agent.instruction != interview.agent.default_instruction
    ):
        agent = interview.agent
        result["respondent_instructions"] = "\n".join(
            filter(None, [agent.instruction, agent.prompt().text])
        )
    # Some restrictions only run in EDSL validators and are absent from JSON Schema.
    limits = {
        k: v
        for k, v in q.data.items()
        if k
        in {
            "min_value",
            "max_value",
            "min_selections",
            "max_selections",
            "num_selections",
            "budget_sum",
            "min_list_items",
            "max_list_items",
            "permissive",
        }
        and v is not None
    }
    if limits:
        result["constraints"] = limits
    schema = q.response_model.model_json_schema(mode="validation")
    if "answer" in schema.get("properties", {}):
        result["answer_schema"] = {**schema["properties"]["answer"]}
        if "$defs" in schema:
            result["answer_schema"]["$defs"] = schema["$defs"]
    return result


def decode_answer(interview, question, value):
    validated = question.response_model.model_validate({"answer": value})
    raw = validated.model_dump(mode="json")["answer"]
    return question._translate_answer_code_to_answer(raw, interview.replacements())
