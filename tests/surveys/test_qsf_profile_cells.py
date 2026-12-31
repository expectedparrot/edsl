from copy import deepcopy

import pytest

from edsl import Survey, QuestionMatrix
from edsl.interop.qsf import import_qsf
from edsl.questions.exceptions import QuestionCreationValidationError
from tests.surveys.test_qsf_matrix_statement_order import matrix_source


def profile():
    data, raw = matrix_source()
    raw.update(
        Selector="Profile", AnswerOrder=[4, 7],
        Answers={key: {"7": {"Display": "B" + key}, "4": {"Display": "A" + key}}
                 for key in raw["Choices"]},
    )
    return data, raw


def test_profile_labels_keep_source_row_and_column_ids_after_reload(tmp_path):
    data, raw = profile()
    raw["Answers"]["2"]["4"]["Display"] = "85<br/>|<br/>76"
    original = deepcopy(data)
    report = import_qsf(data)
    assert not report.diagnostics
    assert original == data
    path = tmp_path / "cells.ep"
    report.survey.git.save(path)
    matrix, = Survey.git.load(path, sync_coop=False).questions
    assert matrix.randomize_items
    assert matrix.question_options == ["[4]", "[7]"]
    assert {k: list(row.values()) for k, row in matrix.cell_labels.items()} == {
        "Juice": ["85\n|\n76", "B2"], "Tea": ["A19", "B19"], "Water": ["A8", "B8"]
    }
    assert matrix._validate_answer({"answer": {"Juice": "[4]"}})["answer"] == {"Juice": "[4]"}
    assert "B19" in matrix.question_html_content
    assert "B19" in matrix._markdown_answer("human")
    assert "B19" in str(matrix.get_instructions().render(matrix.data))


@pytest.mark.parametrize("labels", [{"A": ["x", "y"]}, {"A": ["x"], "B": ["y"]}])
def test_bad_cell_dimensions_are_rejected(labels):
    with pytest.raises(QuestionCreationValidationError):
        QuestionMatrix("m", "Pick one.", ["A", "B"], ["1", "2"], cell_labels=labels)


@pytest.mark.parametrize("pool", [["19", "2", "8"], ["19", "2", "8", "3"]])
def test_full_random_pool_survives_deleted_statement(pool):
    data, raw = matrix_source()
    raw["Randomization"] = {"Type": "Advanced", "Advanced": {
        "FixedOrder": ["{~Randomized~}"] * 4, "RandomizeAll": pool}}
    report = import_qsf(data)
    matrix, = report.survey.questions
    assert not report.diagnostics
    assert matrix.randomize_items
    assert set(matrix.question_items) == {"Water", "Tea", "Juice"}
