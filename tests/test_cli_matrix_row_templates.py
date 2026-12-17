import json

from click.testing import CliRunner

from edsl import Model, QuestionCheckBox, QuestionFreeText, QuestionMatrix, Survey
from edsl.__main__ import app


def invoke(*args):
    result = CliRunner().invoke(app, list(args))
    assert result.exit_code == 0, result.output
    return json.loads(result.output)


def test_wrapped_checkbox_rows_warn_and_repair(tmp_path):
    path = str(tmp_path / "library.ep")
    template = "{{ used.answer }}"
    invoke("surveys", "create", "--question-type", "checkbox", "--question-name", "used",
           "--question-text", "Which?", "--option", "A", "--option", "B", "-o", path)
    response = invoke("surveys", "add-question", path, "--question-type", "matrix",
                      "--question-name", "rate", "--question-text", "Rate each",
                      "--option", "Good", "--option", "Poor", "--question-item", template)
    warning, = response["warnings"]
    assert warning["code"] == "NESTED_MATRIX_ROWS" and warning["source_question"] == "used"
    assert invoke("validate", "--file", path)["warnings"] == [warning]
    assert invoke("surveys", "preview-prompt", path, "rate", "--answers", '{"used":["A","B"]}')["warnings"] == [warning]
    assert not invoke("surveys", "preview-prompt", path, "used")["warnings"]
    jobs = Survey.git.load(path).by(Model("test"))
    assert invoke("validate", "--json", json.dumps(jobs.to_dict()))["warnings"] == [warning]

    repaired = invoke("surveys", "update-question", path, "rate", "--patch", json.dumps(warning["patch"]))
    assert not repaired["warnings"]
    assert not invoke("validate", "--file", path)["warnings"]
    assert Survey.git.load(path)["rate"].question_items == template


def test_valid_dynamic_and_fixed_matrix_rows_are_preserved():
    from edsl.cli_commands.matrix_rows import matrix_row_warnings

    used = QuestionCheckBox(question_name="used", question_text="Which?", question_options=["A", "B"])
    label = QuestionFreeText(question_name="label", question_text="Name?")
    for rows in (["First", "Second"], ["{{ label.answer }}"], "{{ used.answer }}",
                 ["Selected services: {{ used.answer }}"], ["{{ scenario.service }}"]):
        matrix = QuestionMatrix(question_name="rate", question_text="Rate", question_options=["Yes", "No"], question_items=rows)
        assert not matrix_row_warnings(Survey([used, label, matrix]))
