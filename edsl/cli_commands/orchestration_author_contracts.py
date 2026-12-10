"""Declare response constraints from the actual survey question."""

import json
import click
from edsl import Survey
from edsl.workflows.structured import (
    AllocationVector,
    ChoiceTable,
    StrategyTable,
    AnswerKey,
)
from .orchestration_author import edit, named


def register_contract_commands(author):
    @author.command("contract")
    @click.option("--step", required=True)
    @click.option("--question")
    @click.option(
        "--kind",
        required=True,
        type=click.Choice(
            ["choice-table", "strategy-table", "allocation-vector", "answer-key"]
        ),
    )
    @click.option(
        "--monotone",
        is_flag=True,
        help="Matrix choices must progress in the displayed option order.",
    )
    @click.option(
        "--whole-numbers", is_flag=True, help="Allocation entries must be integral."
    )
    @click.option(
        "--answer-json",
        multiple=True,
        help="QUESTION=JSON expected answer for an answer key.",
    )
    @click.option(
        "--feedback",
        multiple=True,
        help="QUESTION=TEXT retry guidance for an answer key.",
    )
    @edit
    def contract(
        data, step, question, kind, monotone, whole_numbers, answer_json, feedback
    ):
        row = named(data["steps"], step)
        survey = Survey.from_dict(row["survey"])
        if kind == "answer-key":
            if question or monotone or whole_numbers:
                raise ValueError(
                    "Answer keys use --answer-json and optional --feedback"
                )
            values, messages = {}, {}
            for entries, result, decode in [
                (answer_json, values, json.loads),
                (feedback, messages, str),
            ]:
                for binding in entries:
                    key, separator, value = binding.partition("=")
                    if not separator or not key or key in result:
                        raise ValueError("Use unique QUESTION=VALUE bindings")
                    result[key] = decode(value)
            value = AnswerKey(values, messages)
            value.validate_survey(survey)
        else:
            if answer_json or feedback:
                raise ValueError("Answer/feedback flags apply only to answer keys")
            matches = [q for q in survey.questions if q.question_name == question]
            if len(matches) != 1:
                raise ValueError("Supply a known --question")
            q = matches[0]
            if kind in {"choice-table", "strategy-table"}:
                if q.question_type != "matrix" or whole_numbers:
                    raise ValueError(
                        "Choice/strategy tables require a matrix question and do not use --whole-numbers"
                    )
                cls = ChoiceTable if kind == "choice-table" else StrategyTable
                value = cls(
                    q.question_name,
                    q.question_text,
                    q.question_items,
                    q.question_options,
                    require_monotone=monotone,
                )
            else:
                if q.question_type != "budget" or monotone:
                    raise ValueError(
                        "Allocation contracts require a budget question and do not use --monotone"
                    )
                budget = q.budget_sum
                if type(budget) not in (int, float) or not float(budget).is_integer():
                    raise ValueError(
                        "Allocation contract requires a whole-number budget"
                    )
                value = AllocationVector(
                    q.question_name,
                    q.question_text,
                    q.question_options,
                    int(budget),
                    exact=not q.permissive,
                    whole_numbers=whole_numbers,
                )
        contracts = row["metadata"].setdefault("response_contracts", [])
        if any(
            c.get("type") == value.to_dict()["type"]
            and (kind == "answer-key" or c.get("question_name") == question)
            for c in contracts
        ):
            raise ValueError("This contract is already declared")
        contracts.append(value.to_dict())
