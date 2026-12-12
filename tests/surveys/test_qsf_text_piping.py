import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_import import instrument


PIPE = "${q://QID1/ChoiceTextEntryValue}"


def source():
    data = instrument()
    follow, earlier, blocks, _ = data["SurveyElements"]
    block = blocks["Payload"][0]
    del block["BlockElements"][0]["SkipLogic"]
    earlier["Payload"] = {
        "QuestionID": "QID1",
        "DataExportTag": "my goal",
        "QuestionType": "TE",
        "Selector": "SL",
        "QuestionText": "Enter a goal",
    }
    follow["Payload"]["QuestionText"] = "You wrote «" + PIPE + "»."
    return data, block, follow["Payload"]


@pytest.mark.parametrize("answer", ["étudier", "{{ untouched }}", "", None])
def test_reopened_followup_repeats_the_submitted_text(tmp_path, answer):
    data, _, _ = source()
    result = import_qsf(data)
    assert not result.diagnostics
    path = tmp_path / "study.ep"
    result.survey.git.save(path)
    survey = Survey.git.load(path, sync_coop=False)
    name, follow = survey.question_names
    question = survey[follow].render({name: {"answer": answer}, "untouched": "wrong"})
    assert question.question_text == f"You wrote «{answer or ''}»."


@pytest.mark.parametrize(
    "variant", ["same_page", "later", "attribute", "repeat", "choice"]
)
def test_unproven_or_unsupported_pipes_keep_the_review_diagnostic(variant):
    data, block, follow = source()
    elements = block["BlockElements"]
    if variant == "same_page":
        elements.pop(1)
    elif variant == "later":
        elements.reverse()
    elif variant == "attribute":
        follow["QuestionText"] = f"""<span title='a > {PIPE}'>Your goal</span>"""
    elif variant == "repeat":
        elements.append(elements[0].copy())
    else:
        data["SurveyElements"][1] = instrument()["SurveyElements"][1]
    result = import_qsf(data)
    assert any(
        d.feature == "PipedText" and d.source_id == "QID2" for d in result.diagnostics
    )


def test_selected_choice_reuses_submitted_label_and_handles_an_absent_answer():
    from edsl.invigilators.prompt_constructor import PromptConstructor
    data = instrument()
    follow, _, blocks, _ = data["SurveyElements"]
    blocks["Payload"][0]["BlockElements"][0].pop("SkipLogic")
    follow["Payload"]["QuestionText"] = "Selected [${q://QID1/ChoiceGroup/SelectedChoices}]"
    report = import_qsf(data)
    question = report.survey["feedback"]
    for answers, expected in [
        ({"consent": {"answer": "Oui"}}, "Oui"),
        ({"consent": {"answer": "{{ literal }}"}}, "{{ literal }}"),
        ({"consent": {"answer": PromptConstructor._PLACEHOLDER_ANSWER}}, ""),
        ({}, ""),
    ]:
        assert question.render(answers).question_text == f"Selected [{expected}]"


@pytest.mark.parametrize("follow_inside_draw", [False, True])
def test_pipe_from_sampled_block_uses_only_answers_from_completed_draws(
    follow_inside_draw, tmp_path
):
    data, first, _ = source()
    _, _, blocks, flow = data["SurveyElements"]
    first["BlockElements"] = first["BlockElements"][:1]
    neutral = {
        "QuestionID": "QID3", "DataExportTag": "neutral",
        "QuestionType": "TE", "Selector": "SL", "QuestionText": "Other goal?",
    }
    data["SurveyElements"].append(
        {"Element": "SQ", "PrimaryAttribute": "QID3", "Payload": neutral}
    )
    for number in (2, 3):
        blocks["Payload"].append({
            "ID": f"BL_{number}",
            "BlockElements": [{"Type": "Question", "QuestionID": f"QID{number}"}],
        })
    placements = [
        {"Type": "Standard", "FlowID": f"FL_{n+1}", "ID": f"BL_{n}"}
        for n in (1, 2, 3)
    ]
    draw = {
        "Type": "BlockRandomizer", "FlowID": "FL_draw", "SubSet": 1,
        "Flow": [placements[0], placements[1 if follow_inside_draw else 2]],
    }
    flow["Payload"]["Flow"] = [draw, placements[2 if follow_inside_draw else 1]]
    report = import_qsf(data)
    report.survey.git.save(tmp_path / "draw.ep")
    survey = Survey.git.load(tmp_path / "draw.ep", sync_coop=False)
    target = survey["feedback"]
    if follow_inside_draw:
        assert PIPE in target.question_text
    else:
        assert target.render({"my_goal": {"answer": "{{ literal }}"}}).question_text == "You wrote «{{ literal }}»."
        assert target.render({}).question_text == "You wrote «»."


def test_repeated_destination_uses_source_only_on_visits_after_it():
    data, first, _ = source()
    _, _, blocks, flow = data["SurveyElements"]
    first["BlockElements"] = first["BlockElements"][:1]
    blocks["Payload"].append({
        "ID": "BL_2", "BlockElements": [{"Type": "Question", "QuestionID": "QID2"}]
    })
    (earlier,) = flow["Payload"]["Flow"]
    flow["Payload"]["Flow"] = [
        {"Type": "Standard", "FlowID": "FL_before", "ID": "BL_2"},
        earlier,
        {"Type": "Standard", "FlowID": "FL_after", "ID": "BL_2"},
    ]
    survey = import_qsf(data).survey
    assert PIPE in survey["feedback"].question_text
    assert survey["feedback_2"].render({"my_goal": {"answer": "goal"}}).question_text == "You wrote «goal»."
