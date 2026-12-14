"""Assignments may read earlier field values without executing authored code."""

import json

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument, randomizer


def write(index, **fields):
    return {
        "Type": "EmbeddedData",
        "FlowID": f"FL_write_{index}",
        "EmbeddedData": [
            {"Field": key, "Type": "Custom", "Value": value}
            for key, value in fields.items()
        ],
    }


def example(even=True, count=1):
    data = instrument((("intro",), ("later",)))
    data["SurveyElements"][1]["Payload"]["QuestionText"] = "Read ${e://Field/message}"
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    flow.insert(
        0,
        randomizer(
            [
                write(0, label="O'Neil", code="01"),
                write(1, label="Renée", code="02"),
            ],
            "FL_entry",
            SubSet=1,
        ),
    )
    flow.insert(
        2,
        randomizer(
            [
                write(
                    2,
                    message="“${e://Field/label}” / ${e://Field/code} / ${e://Field/label}",
                ),
                write(3, message="${e://Field/code}"),
            ],
            "FL_followup",
            SubSet=count,
            EvenPresentation=even,
        ),
    )
    return data, flow


@pytest.mark.parametrize("even,count", [(True, 1), (False, 1), (True, 2), (False, 2)])
def test_assignment_renders_previous_answers_after_reload(tmp_path, even, count):
    data, _ = example(even, count)
    report = import_qsf(data, allocation_scope="test")
    assert not report.diagnostics
    entry, followup = report.assignments
    assert followup["field_inputs"] == entry["fields"]
    assert "${e://Field/" in json.dumps(followup)
    path = str(tmp_path / "survey.ep")
    report.survey.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    output = followup["fields"]["message"]
    for row in report.scenario_list:
        answers = {"scenario": row}
        for key, name in entry["fields"].items():
            answers[name] = survey[name].answer_question_directly(answers)
            assert answers[name]["answer"] == row[key]
        for index in (0, 1):
            if count == 2:
                order = ["FL_write_2", "FL_write_3"]
                if index == 0:
                    order.reverse()
                answers[followup["write_order"]] = {"answer": "|".join(order)}
            elif even:
                answers[followup["question"]] = {"answer": str(index)}
            else:
                answers[followup["draw"]] = {"answer": 0.25 + index / 2}
            expected = (
                row["code"]
                if index
                else f'“{row["label"]}” / {row["code"]} / {row["label"]}'
            )
            assert (
                survey[output].answer_question_directly(answers)["answer"] == expected
            )


@pytest.mark.parametrize("even", [True, False])
def test_declared_recipient_keeps_the_incoming_value_only_in_that_arm(even):
    data, flow = example(even)
    flow[2]["Flow"][1]["EmbeddedData"] = [{"Type": "Recipient", "Field": "message"}]
    report = import_qsf(data, allocation_scope="test")
    assert not report.diagnostics
    entry, followup = report.assignments
    item = report.survey[followup["fields"]["message"]]
    for row in ({}, {"message": "003"}):
        answers = {"scenario": row}
        for field, name in entry["fields"].items():
            answers[name] = {"answer": report.scenario_list[0][field]}
        answers[followup.get("question") or followup.get("draw")] = {
            "answer": "1" if even else 0.9
        }
        assert item.answer_question_directly(answers)["answer"] == row.get(
            "message", ""
        )
        answers[followup.get("question") or followup.get("draw")] = {
            "answer": "0" if even else 0.1
        }
        assert (
            item.answer_question_directly(answers)["answer"] == "“O'Neil” / 01 / O'Neil"
        )


@pytest.mark.parametrize(
    "source",
    [
        "${e://Field/missing}",
        "${e://Field/message}",
        "${e://Field/code} {{ answer }}",
        "${e://Field/code} <i>test</i>",
        "${e://Field/code} ${q://QIDintro/ChoiceTextEntryValue}",
    ],
)
def test_unresolved_or_mixed_pipes_are_not_treated_as_literals(source):
    data, flow = example()
    flow[2]["Flow"][0]["EmbeddedData"][0]["Value"] = source
    report = import_qsf(data, allocation_scope="test")
    assert any(
        d.feature == "Randomizer" and d.source_id == "FL_followup"
        for d in report.diagnostics
    )
    assert not any(plan.get("field_inputs") for plan in report.assignments)


def test_piped_output_can_feed_another_draw():
    data, flow = example()
    flow.insert(
        3,
        randomizer(
            [
                write(4, prompt="Read: ${e://Field/message}"),
                write(5, prompt="Skip"),
            ],
            "FL_chain",
            SubSet=1,
        ),
    )
    report = import_qsf(data, allocation_scope="test")
    assert not report.diagnostics
    _, first, second = report.assignments
    assert second["field_inputs"] == first["fields"]
    answer = report.survey[second["fields"]["prompt"]].answer_question_directly(
        {
            first["fields"]["message"]: {"answer": "02"},
            second["draw"]: {"answer": 0.0},
        }
    )
    assert answer["answer"] == "Read: 02"


def test_recipient_side_effects_are_not_silently_removed():
    data, flow = example()
    flow[2]["Flow"][1]["EmbeddedData"] = [
        {"Type": "Recipient", "Field": "message", "AnalyzeText": True}
    ]
    report = import_qsf(data, allocation_scope="test")
    assert any(d.feature == "Randomizer" for d in report.diagnostics)


@pytest.mark.parametrize("even", [True, False])
def test_same_branch_can_pipe_a_draw_into_a_second_draw(even):
    from tests.surveys.test_qsf_conditional_literals import stratified_rows
    from tests.surveys.test_qsf_stratified_allocation import run

    data, flow = stratified_rows(even)
    for i, arm in enumerate(flow[1:3]):
        arm["Flow"].append(randomizer(
            [write(f"{i}a", offer="A ${e://Field/site}"),
             write(f"{i}b", offer="B ${e://Field/site}")],
            f"FL_offer_{i}", SubSet=1, EvenPresentation=even,
        ))
    flow[-1] = flow[-1]["Flow"][0]
    end = next(e["Payload"] for e in data["SurveyElements"] if e["Element"] == "SQ"
               and e["Payload"]["DataExportTag"] == "end")
    end.update(QuestionType="MC", Selector="SAVR", ChoiceOrder=[1, 2],
               Choices={"1": {"Display": "Choose ${e://Field/offer}"}, "2": {"Display": "Skip"}})
    report = import_qsf(data, allocation_scope="staged")
    assert not [d for d in report.diagnostics if d.feature in ("Randomizer", "PipedText")]
    initial, first, later, second, labels = report.assignments
    assert first["field_inputs"] == initial["fields"]
    assert second["field_inputs"] == later["fields"]
    assert labels["kind"] == "choice_keys"
    survey = Survey.from_dict(report.survey.to_dict())
    # Rehearse only the assignment steps with the scripted free-text respondent.
    end.update(QuestionType="TE", Selector="SL", QuestionText="Read ${e://Field/offer}")
    del end["Choices"], end["ChoiceOrder"]
    rehearsal = import_qsf(data, allocation_scope="staged")
    for row in run(rehearsal.survey, [
        ("both", "Woman", "Older"), ("first", "Woman", "Younger"),
        ("second", "Man", "Older"), ("neither", "Man", "Younger"),
    ]):
        a = row.answer
        before, after = (a[p["fields"]["offer"]] for p in (first, second))
        if a["gender"] == "Woman":
            assert before[2:] == a[initial["fields"]["site"]]
        else:
            assert before == ""
        if a["age"] == "Older":
            assert after[2:] == a[later["fields"]["site"]]
        else:
            assert after == before
        selected = survey["end"].render({second["fields"]["offer"]: {"answer": after}})
        assert selected.option_labels["choice_1"].strip() == ("Choose " + after).strip()


def test_draw_cannot_use_a_source_under_a_different_guard():
    from tests.surveys.test_qsf_conditional_literals import stratified_rows

    data, flow = stratified_rows(True)
    flow[2]["Flow"] = [randomizer([
        write("a", offer="A ${e://Field/site}"), write("b", offer="B ${e://Field/site}"),
    ], "FL_other", SubSet=1, EvenPresentation=True)]
    report = import_qsf(data, allocation_scope="staged")
    assert any(d.source_id == "FL_other" and d.feature == "Randomizer" for d in report.diagnostics)
