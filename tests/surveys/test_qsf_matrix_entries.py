"""Matrix row text is a distinct answer, even after a row shuffle."""

import json
import pytest

from edsl import Survey
from edsl.coop.coop_humanize_schema import validate_humanize_schema
from edsl.coop.exceptions import HumanizeSchemaValidationError
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_matrix_statement_order import cell_branch_source
from tests.surveys.test_qsf_stratified_allocation import exposure_route


def source(sub="SingleAnswer", force="OFF"):
    data = cell_branch_source()
    questions = data["SurveyElements"]
    rating = questions[0]["Payload"]
    rating["SubSelector"] = sub
    rating["Validation"]["Settings"]["ForceResponse"] = force
    for choice in rating["Choices"].values():
        choice.update(TextEntry="true", Display="Other")
    flow = questions[-1]["Payload"]["Flow"]
    locator = "q://QIDrating/ChoiceTextEntryValue/8"
    for branch, operator in zip(flow[1:3], ("Contains", "DoesNotContain")):
        branch["BranchLogic"]["0"]["0"].update(
            Operator=operator,
            LeftOperand=locator,
            ChoiceLocator=locator,
            IgnoreCase=1,
            RightOperand="blue",
        )
    return data


@pytest.mark.parametrize("sub", ["SingleAnswer", "MultipleAnswer", "DL"])
@pytest.mark.parametrize("force", ["ON", "OFF"])
def test_shuffled_rating_keeps_its_text_and_uses_source_id_after_reload(
    sub, force, tmp_path
):
    report = import_qsf(source(sub, force))
    assert not [
        d for d in report.diagnostics if d.feature in ("MatrixTextEntry", "BranchLogic")
    ]
    path = tmp_path / "inputs.ep"
    report.survey.git.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    validate_humanize_schema(survey, report.humanize_schema)
    config = report.humanize_schema["questions"]
    assert report.humanize_schema["survey"]["presentation"] == "group"
    assert config["rating"].get("optional", False) == (force == "OFF")
    names = report.questions[0]["row_text_questions"]
    assert names == {"8": "rating_text_8", "2": "rating_text_2"}
    assert config["rating"]["row_text_questions"] == {
        f"Other [{k}]": v for k, v in names.items()
    }
    assert all(config[n]["optional"] for n in names.values())
    assert survey["rating"].randomize_items
    assert survey["rating"].question_type == (
        "checkbox_matrix" if sub == "MultipleAnswer" else "matrix"
    )
    for text, shown in [("Blue sky", "yes"), ("Red", "no"), ("", "no"), (None, "no")]:
        answers = {"rating_text_8": text, "rating_text_2": "blue"}
        assert exposure_route(survey, answers) == [
            "rating",
            *names.values(),
            shown,
            "finish",
        ]


@pytest.mark.parametrize(
    "problem",
    ["unknown", "duplicate", "wrong_page", "wrong_type", "carousel", "single"],
)
def test_invalid_write_in_settings_rejected(problem):
    report = import_qsf(source())
    schema = report.humanize_schema
    config = schema["questions"]["rating"]
    rows = config["row_text_questions"]
    if problem == "unknown":
        rows["missing"] = rows.pop("Other [8]")
    elif problem == "duplicate":
        rows["Other [2]"] = rows["Other [8]"]
    elif problem == "wrong_page":
        rows["Other [2]"] = "finish"
    elif problem == "wrong_type":
        rows["Other [8]"] = "rating"
    elif problem == "carousel":
        config["format"] = {"type": "carousel"}
    else:
        schema["survey"]["presentation"] = "question"
    with pytest.raises(HumanizeSchemaValidationError):
        validate_humanize_schema(report.survey, schema)


@pytest.mark.parametrize("case", ["bad_operand", "bad_id", "required", "disabled"])
def test_unsupported_or_unbound_inputs_do_not_invent_branches(case):
    data = source()
    raw = data["SurveyElements"][0]["Payload"]
    test = data["SurveyElements"][-1]["Payload"]["Flow"][1]["BranchLogic"]["0"]["0"]
    if case == "bad_operand":
        test["LeftOperand"] = "q://QIDrating/ChoiceTextEntryValue/2"
    elif case == "bad_id":
        test["QuestionIDFromLocator"] = "QIDother"
    elif case == "required":
        raw["Choices"]["8"]["TextEntryForceResponse"] = "ON"
    else:
        raw["Choices"]["8"]["TextEntry"] = "false"
    report = import_qsf(data)
    assert any(d.feature == "BranchLogic" for d in report.diagnostics)
    if case == "required":
        assert any(d.feature == "MatrixTextEntry" for d in report.diagnostics)


def test_matrix_text_source_in_cli_and_piped_prompt(tmp_path):
    from tests.test_cli_qsf import invoke

    data = source()
    data["SurveyElements"][3]["Payload"][
        "QuestionText"
    ] = "Earlier: ${q://QIDrating/ChoiceTextEntryValue/2}"
    survey = import_qsf(data).survey
    rendered = survey["finish"].render({"rating_text_2": {"answer": "{{ raw }}"}})
    assert rendered.question_text == "Earlier: {{ raw }}"
    path = tmp_path / "source.qsf"
    path.write_text(json.dumps(data))
    result, envelope = invoke(path, tmp_path / "draft.ep")
    assert result.exit_code == 0, result.output
    (record,) = envelope["data"]["matrix_row_inputs"]
    assert record["row_text_questions"]["2"] == "rating_text_2"
    assert "matrix-write-ins.md" in envelope["data"]["matrix_row_guide"]
