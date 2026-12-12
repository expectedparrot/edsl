import csv
import io

import pytest

from edsl import (
    Model,
    QuestionCompute,
    QuestionFreeText,
    Scenario,
    ScenarioList,
    Survey,
)


@pytest.mark.parametrize("package", [False, True])
def test_text_compute_survives_persistence_routing_and_export(tmp_path, package):
    values = ["hello", "1", "0", "001", " 1 ", "", "   "]
    survey = Survey(
        [
            QuestionCompute(
                question_name="code",
                question_text="{{ scenario.value }}",
                result_type="text",
            ),
            QuestionFreeText(
                question_name="matched", question_text="The text comparison matched."
            ),
        ]
    )
    survey.add_stop_rule("code", "{{ code.answer }} != '{{ scenario.value }}'")
    if package:
        path = str(tmp_path / "survey.ep")
        survey.git.save(path)
        survey = Survey.git.load(path, sync_coop=False)
    else:
        path = str(tmp_path / "survey.json.gz")
        survey.save(path)
        survey = Survey.load(path)

    results = (
        survey.by(ScenarioList([Scenario({"value": value}) for value in values]))
        .by(Model("test", canned_response="matched"))
        .run(
            disable_remote_inference=True,
            disable_remote_cache=True,
            cache=False,
            stop_on_exception=True,
        )
    )

    rows = results.select("scenario.value", "answer.code", "answer.matched").to_list()
    assert rows == [(value, value, "matched") for value in values]
    exported = results.select("scenario.value", "answer.code").to_csv()
    assert list(csv.reader(io.StringIO(exported.text)))[1:] == [
        [value, value] for value in values
    ]
