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
