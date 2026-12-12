from copy import deepcopy

import pytest
from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_import import instrument


def with_fields(value, extra=()):
    data = instrument()
    root = data["SurveyElements"][-1]["Payload"]
    root["Flow"].insert(
        0,
        {
            "FlowID": "FL_draw",
            "Type": "EmbeddedData",
            "EmbeddedData": [
                {"Field": "code", "Type": "Custom", "Value": value},
                *extra,
            ],
        },
    )
    return data


def test_independent_draws_keep_values_through_save_and_reload(tmp_path):
    data = with_fields(
        "${rand://int/-2:2}",
        [
            {
                "Field": "other",
                "Type": "Custom",
                "Value": "${rand://int/1000000:9999999}",
            },
            {"Field": "label", "Type": "Custom", "Value": "control"},
            {"Field": "incoming", "Type": "Recipient"},
        ],
    )
    before = deepcopy(data)
    report = import_qsf(data)
    assert data == before
    package = tmp_path / "sample.ep"
    report.survey.git.save(package)
    survey = Survey.git.load(package, sync_coop=False)
    first, second = [p for p in report.assignments if p.get("kind") == "random_integer"]
    assert first["draw"] != second["draw"]
    for p, expected in ((first, [-2, 0, 2]), (second, [1000000, 5500000, 9999999])):
        q = survey[p["question"]]
        assert [
            q.answer_question_directly({p["draw"]: {"answer": u}})["answer"]
            for u in (0, 0.5, 1 - 2**-53)
        ] == expected
    assert survey["qsf_label"].answer_question_directly({})["answer"] == "control"
    assert (
        survey["qsf_incoming"].answer_question_directly(
            {"scenario": {"incoming": "007"}}
        )["answer"]
        == "007"
    )


@pytest.mark.parametrize(
    "value",
    [
        "${rand://float/0:1}",
        "${rand://int/2:1}",
        "${rand://int/0:${e://Field/x}}",
        "${rand://int/1:99999999999999999}",
    ],
)
def test_untranslated_expressions_keep_the_flow_finding(value):
    report = import_qsf(with_fields(value))
    assert not any(p.get("kind") == "random_integer" for p in report.assignments)
    assert any(d.source_id == "FL_draw" for d in report.diagnostics)
