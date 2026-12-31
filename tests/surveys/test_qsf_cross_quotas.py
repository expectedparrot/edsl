"""A cross quota reads the selected source cell and counts the actual answers."""

from copy import deepcopy
from itertools import product
import json

from click.testing import CliRunner
import pytest

from edsl import Survey
from edsl.__main__ import app
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_quotas import quota_survey
from tests.surveys.test_qsf_stratified_allocation import branch, run, source


def grid():
    data = quota_survey(5)
    elements = data["SurveyElements"]
    root = elements[-3]["Payload"]
    age = source(nested=True)["SurveyElements"][1]
    elements.insert(1, age)
    blocks = next(e["Payload"] for e in elements if e["Element"] == "BL")
    blocks[0]["BlockElements"].append({"Type": "Question", "QuestionID": "QIDage"})
    test = root["Flow"][1]["BranchLogic"]["0"]["1"]
    test.update(QuotaType="Cross", SubQuotaID="0")
    quota = elements[-1]["Payload"]
    axes = []
    for qid in ("QIDgender", "QIDage"):
        group = {"Type": "If"}
        for i in range(2):
            term = branch(qid, i + 1, [], "unused")["BranchLogic"]["0"]["0"]
            group[str(i)] = dict(term, Conjuction="50%")
        axes.append({"Type": "BooleanExpression", "0": group})
    cells = [
        dict(ID=f"{i}X{j}", Occurrences=1.25, Logic={
            "Type": "BooleanExpression",
            "0": {"Type": "If", "0": deepcopy(axes[0]["0"][str(i)])},
            "1": {"Type": "AndIf", "0": deepcopy(axes[1]["0"][str(j)])},
        })
        for i, j in product(range(2), repeat=2)
    ]
    quota.update(LogicType="Cross", Logic=axes, CrossLogicDef=cells)
    return data, quota, test


def test_cross_quota_independent_counts_and_nonmatching_read(tmp_path):
    data, _, _ = grid()
    original = deepcopy(data)
    report = import_qsf(data, allocation_scope="cross")
    assert data == original
    assert not [d for d in report.diagnostics if d.feature in ("Quota", "BranchLogic")]
    assert [p["cell_id"] for p in report.quotas] == ["0X0", "0X1", "1X0", "1X1"]
    assert all(q["source_occurrences"] == 1.25 and q["limit"] == 2 for q in report.quotas)
    assert len({q["state_id"] for q in report.quotas}) == 4
    path = tmp_path / "grid.ep"
    report.survey.git.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)

    def submit(rid, gender, age, expected):
        answers = run(survey, [(rid, gender, age)])[0].answer
        assert [p["cell_id"] for p in report.quotas if answers.get(p["question"]) == "counted"] == expected
        return answers

    submit("a", "Woman", "Younger", ["0X0"])
    submit("b", "Woman", "Older", ["0X1"])
    submit("c", "Woman", "Younger", ["0X0"])
    # The branch tests cell zero for every woman, including older women.
    stopped = submit("d", "Woman", "Older", [])
    assert stopped[report.flow_endings[0]["question"]] == "QuotaMet"
    submit("e", "Man", "Younger", ["1X0"])
    assert submit("f", "Nonbinary", "Older", [])["end"] == "ok"


@pytest.mark.parametrize("case", ["coordinate", "percentage", "source", "hole", "scope", "duplicate", "unknown"])
def test_incomplete_cross_grid_never_partially_counts(case):
    data, quota, _ = grid()
    cells = quota["CrossLogicDef"]
    if case == "coordinate":
        cells.reverse()
    elif case == "percentage":
        cells[1]["Occurrences"] = 1.5
    elif case == "source":
        cells[0]["Logic"]["1"]["0"]["Operator"] = "NotSelected"
    elif case == "hole":
        cells.pop()
    elif case == "duplicate":
        quota["Logic"][0]["0"]["1"] = quota["Logic"][0]["0"]["0"]
    elif case == "unknown":
        cells[0]["extra"] = True
    report = import_qsf(data, allocation_scope=None if case == "scope" else "grid")
    assert not report.quotas
    assert any(d.feature == "Quota" for d in report.diagnostics)


@pytest.mark.parametrize("cell", [None, 0, "4", "0X0", "00"])
def test_unresolved_cell_blocks_all_records(cell):
    data, _, test = grid()
    test["SubQuotaID"] = cell
    report = import_qsf(data, allocation_scope="grid")
    assert any(d.feature == "BranchLogic" for d in report.diagnostics)
    assert not any(p.get("question") for p in report.quotas)


def test_cli_reports_both_source_identifiers(tmp_path):
    data, _, _ = grid()
    path = tmp_path / "grid.qsf"
    path.write_text(json.dumps(data))
    result = CliRunner().invoke(app, [
        "surveys", "import-qsf", str(path), "--allocation-scope", "grid",
        "-o", str(tmp_path / "out.json"),
    ])
    assert result.exit_code == 0, result.output
    plans = json.loads(result.output)["data"]["completion_quotas"]
    assert [(p["subquota_id"], p["cell_id"]) for p in plans] == [
        ("0", "0X0"), ("1", "0X1"), ("2", "1X0"), ("3", "1X1")
    ]


def automatic_grid():
    data, quota, _ = grid()
    elements = data["SurveyElements"]
    root = next(e["Payload"] for e in elements if e["Element"] == "FL")
    root["Flow"].pop(1)
    age = next(e["Payload"] for e in elements if e.get("PrimaryAttribute") == "QIDage")
    age.pop("ChoiceOrder")
    age.pop("Choices")
    age.update(QuestionType="TE", Selector="SL", Validation={"Settings": {
        "ForceResponse": "ON", "Type": "ContentType", "ContentType": "ValidNumber",
        "ValidNumber": {"Min": "0", "Max": "100", "NumDecimals": "0"},
    }})
    bounds = {"Type": "If"}
    for i, (operator, operand) in enumerate([("GreaterThanOrEqual", "18"), ("LessThanOrEqual", "29")]):
        bounds[str(i)] = dict(Type="Expression", LogicType="Question", QuestionID="QIDage",
                              ChoiceLocator="q://QIDage/ChoiceTextEntryValue", Operator=operator,
                              RightOperand=operand, Conjuction="50%" if not i else "And")
    quota["Logic"][1]["0"] = bounds
    quota.update(QuotaAction="EndCurrentSurvey", EndSurveyOptions={
        "CountQuotas": "No", "IgnoreResponse": "Yes", "ResponseFlag": "QuotaMet",
    })
    cells = quota["CrossLogicDef"] = quota["CrossLogicDef"][::2]
    for cell in cells:
        cell["Logic"]["1"] = dict(deepcopy(bounds), Type="AndIf")
    cells[0].update(Occurrences=1, OverrideOccurrences=1)
    return data, quota


def test_automatic_cross_quota_with_interval_and_override(tmp_path):
    data, _ = automatic_grid()
    original = deepcopy(data)
    report = import_qsf(data, allocation_scope="automatic_grid")
    assert data == original
    assert not [d for d in report.diagnostics if d.feature == "Quota"]
    first, second = report.quotas
    assert first["percentage_target"] == 1.25
    assert first["limit"] == first["override_occurrences"] == 1
    assert second["source_occurrences"] == 1.25 and second["limit"] == 2
    stop = first["exit_question"]
    assert stop == second["exit_question"]
    assert report.humanize_schema["survey"]["discard_on_exit"] == [stop]
    path = tmp_path / "auto.ep"
    report.survey.git.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    for i, (gender, age, expected) in enumerate([
        ("Woman", 17, None), ("Woman", 18, first), ("Woman", 29, "full"),
        ("Woman", 30, None), ("Man", 24, second), ("Man", 29, second), ("Man", 18, "full"),
    ]):
        answers = run(survey, [(str(i), gender, age)])[0].answer
        assert (answers.get(stop) == "QuotaMet") == (expected == "full")
        assert [p for p in report.quotas if answers.get(p["question"]) == "counted"] == (
            [expected] if expected in report.quotas else []
        )


@pytest.mark.parametrize("bad", ["mismatch", "implicit", "bool", "join", "reversed", "other", "stale", "axis"])
def test_automatic_grid_fails_as_a_unit(bad):
    data, quota = automatic_grid()
    cells = quota["CrossLogicDef"]
    if bad == "mismatch":
        cells[0]["OverrideOccurrences"] = 2
    elif bad == "implicit":
        cells[0].pop("OverrideOccurrences")
    elif bad == "bool":
        cells[0]["OverrideOccurrences"] = True
    elif bad == "axis":
        quota["Logic"][0]["0"]["0"]["Conjuction"] = "101%"
    elif bad == "stale":
        cells[1]["Logic"]["1"]["1"]["RightOperand"] = "28"
    else:
        bounds = quota["Logic"][1]["0"]
        if bad == "join":
            bounds["1"]["Conjuction"] = "Or"
        elif bad == "reversed":
            bounds["0"]["RightOperand"] = "30"
        else:
            bounds["1"]["QuestionID"] = "QIDother"
        for cell in cells:
            cell["Logic"]["1"] = dict(deepcopy(bounds), Type="AndIf")
    report = import_qsf(data, allocation_scope="automatic_grid")
    assert not report.quotas
    assert any(d.feature == "Quota" for d in report.diagnostics)
