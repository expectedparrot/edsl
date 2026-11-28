import csv
import json

from click.testing import CliRunner

from edsl import Agent, AgentList
from edsl.__main__ import app


def run(panel, plan, *args, code=0):
    result = CliRunner().invoke(
        app,
        ["agents", "check-quotas", str(panel), "--quotas", str(plan), *map(str, args)],
    )
    assert result.exit_code == code, result.output
    return json.loads(result.output)


def test_checks_joint_cells_and_writes_exceptions(tmp_path):
    panel = tmp_path / "panel.ep"
    AgentList(
        [
            Agent(traits={"clinic": "001", "shift": "PM"}),
            Agent(traits={"clinic": "1", "shift": "AM"}),
        ]
    ).git.save(panel)
    before = panel.read_bytes()
    plan = tmp_path / "quota.csv"
    plan.write_text("clinic,shift,count\n001,AM,1\n1,PM,1\n")
    mismatch = run(panel, plan, code=5)["error"]
    (report,) = mismatch["details"]
    assert mismatch["code"] == "QUOTA_MISMATCH"
    assert report["target_total"] == report["agent_count"] == 2
    assert report["exception_count"] == 4
    assert report["cells_checked"] == 4
    assert report["marginals_match"] == {"clinic": True, "shift": True}
    out = tmp_path / "exceptions.csv"
    (saved,) = run(panel, plan, "--output", out, code=5)["error"]["details"]
    assert (
        saved["exceptions"] == report["exceptions"]
        and not saved["exceptions_truncated"]
    )
    with out.open(newline="") as f:
        assert list(csv.reader(f)) == [
            ["clinic", "shift", "target", "actual"],
            ["001", "AM", "1", "0"],
            ["001", "PM", "0", "1"],
            ["1", "AM", "0", "1"],
            ["1", "PM", "1", "0"],
        ]
    plan.write_text(
        "clinic,shift,goal,notes\n001,PM,1,ready\n1,AM,1,ready\n1,PM,0,empty\n"
    )
    ok = run(
        panel,
        plan,
        "--by",
        "clinic",
        "--by",
        "shift",
        "--count-column",
        "goal",
        "--output",
        out,
    )
    assert ok["data"]["exception_count"] == 0
    assert out.read_text() == "clinic,shift,target,actual\n"
    assert before == panel.read_bytes()


def test_invalid_plan_or_roster_preserves_previous_report(tmp_path):
    panel = tmp_path / "panel.ep"
    AgentList([Agent(traits={"site": "A"})]).git.save(panel)
    plan = tmp_path / "quota.csv"
    out = tmp_path / "report.csv"
    out.write_text("previous report\n")
    for text in [
        "site,count\nA,1\nA,2\n",
        "site,count\nA,-1\n",
        "site,count\nA,\n",
        "site,site,count\nA,B,1\n",
        "site,count\nA,2,extra\n",
        "unknown,count\nA,2\n",
        "site,count,target\nA,1,1\n",
    ]:
        plan.write_text(text)
        assert (
            run(panel, plan, "-o", out, code=5)["error"]["code"] == "VALIDATION_ERROR"
        )
        assert out.read_text() == "previous report\n"
    assert run(panel, plan, "-o", plan, code=2)["error"]["code"] == "USAGE_ERROR"


def test_large_exception_report_keeps_full_csv_and_identifies_wrong_margin(tmp_path):
    panel = tmp_path / "panel.ep"
    AgentList([Agent(traits={"site": "A", "team": "X"})]).git.save(panel)
    plan = tmp_path / "quota.csv"
    plan.write_text("site,team,count\n" + "".join(f"{i},X,1\n" for i in range(11)))
    out = tmp_path / "report.csv"
    (report,) = run(panel, plan, "-o", out, code=5)["error"]["details"]
    assert report["exception_count"] == 12
    assert report["marginals_match"] == {"site": False, "team": False}
    assert len(report["exceptions"]) == 10 and report["exceptions_truncated"]
    with out.open(newline="") as f:
        assert len(list(csv.DictReader(f))) == 12
