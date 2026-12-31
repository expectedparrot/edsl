"""A budget recap uses submitted amount keys. Archived copies need explicit inputs."""

from copy import deepcopy
import json

from click.testing import CliRunner
import pytest

from edsl import Survey
from edsl.__main__ import app
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument


def example(archive=False):
    data = instrument([["pay"], ["recap"]])
    source, table, _, flow = data["SurveyElements"]
    source["Payload"].update(
        QuestionType="CS", Selector="VRTL", SubSelector="TX",
        Choices={"9": {"Display": "Other"}, "2": {"Display": "Schools"}},
        ChoiceOrder=["2", "9"],
        Validation={"Settings": {"Type": "ChoicesTotal", "ChoiceTotal": "100"}},
    )
    table["Payload"].update(
        QuestionType="MC", Selector="SAVR", SubSelector="TX", Choices=[], ChoiceOrder=[],
        QuestionText=(
            '<span style="font-size:18px;">You spent $100.</span><div>&nbsp;</div>'
            '<div><style type="text/css">.a .shade{background-color:#abc123}</style>'
            '<table class="a"><tbody><tr><th>Group</th><th>Allocation</th></tr>'
            '<tr><td>Other</td><td class="shade">${q://QIDpay/ChoiceNumericEntryValue/9}</td></tr>'
            '<tr><td>Schools</td><td>${q://QIDpay/ChoiceNumericEntryValue/2}</td></tr>'
            '</tbody></table><br></div>'
        ),
        QuestionText_Unsafe="Older draft",
        Validation={"Settings": {"ForceResponse": "OFF", "Type": "None"}},
    )
    if archive:
        flow["Payload"]["Flow"].pop()
    return data


@pytest.mark.parametrize("archive", [False, True])
def test_budget_table_reuses_only_known_rows(archive):
    data = example(archive)
    original = deepcopy(data)
    report = import_qsf(data, include_archived_questions=True)
    assert data == original
    bank = report.archived_questions if archive else report
    assert ("recap" in report.survey.question_names) != archive
    cells = bank.questions[-1]["budget_recap"]
    assert [(c["row"], c["column"], c["choice"], c["index"]) for c in cells] == [(1, 2, "9", 1), (2, 2, "2", 0)]
    saved = Survey.from_dict(bank.survey.to_dict())["recap"]
    assert saved.question_type == "survey_message"
    for amounts in ([0, 100], {"Other": 100, "Schools": 0}, [{"Other": 100}, {"Schools": 0}]):
        context = {"scenario": {"QIDpay": amounts}} if archive else {"pay": {"answer": amounts}}
        rendered = saved.render(context).question_text
        assert rendered == ("You spent $100.\n\n| Group | Allocation |\n| --- | --- |\n"
                            "| Other | 100 |\n| Schools | 0 |")
    assert all(line.startswith('.edsl-survey-item[data-question-name="recap"] .edsl-question-text ')
               for line in bank.message_css["recap"].splitlines())
    assert "td:nth-child(2) { background-color: #abc123;" in bank.humanize_schema["survey"]["custom_css"]


@pytest.mark.parametrize("old,new", [
    ("Value/9", "Value/4"), ("QIDpay", "QIDfuture"), ("<td>", '<td rowspan="2">'),
    ("<br>", "<input/>"), ("$100", "{{ pay.answer }}"), ("#abc123", "url(x)"),
    ("Schools", "a|b"), ("</table>", ""), ("<td>Schools</td>", ""),
])
def test_incomplete_or_unsafe_tables_remain_under_review(old, new):
    data = example()
    table = data["SurveyElements"][1]["Payload"]
    table["QuestionText"] = table["QuestionText"].replace(old, new)
    assert not import_qsf(data).questions[-1]["edsl_names"]


def test_required_choice_and_future_budget_never_become_recaps():
    data = example()
    data["SurveyElements"][1]["Payload"]["Validation"]["Settings"]["ForceResponse"] = "ON"
    assert not import_qsf(data).questions[-1]["edsl_names"]
    data = example()
    data["SurveyElements"][-1]["Payload"]["Flow"].reverse()
    assert not import_qsf(data).questions[0]["edsl_names"]


@pytest.mark.parametrize("archived", [False, True])
def test_cli_reports_the_input_for_each_cell(tmp_path, archived):
    src = tmp_path / "input.qsf"
    src.write_text(json.dumps(example(archived)))
    result = CliRunner().invoke(app, [
        "surveys", "import-qsf", str(src), "--include-archived-questions",
        "--output", str(tmp_path / "study.ep"),
    ])
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)["data"]
    key = "archived_budget_recaps" if archived else "budget_recaps"
    assert data[key]["recap"][0] == dict(row=1, column=2, source="QIDpay", choice="9",
                                         option="Other", index=1, question="pay")
