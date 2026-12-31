"""An assigned direction changes heading order without moving individual options."""

import json
import random

import pytest
from click.testing import CliRunner

from edsl import Model, QuestionCheckBox, Survey
from edsl.__main__ import app
from edsl.interop.qsf import import_qsf
from edsl.questions.exceptions import QuestionErrors
from edsl.surveys.option_draw import present_scale
from tests.surveys.test_qsf_choice_slots import authored
from tests.surveys.test_qsf_stratified_allocation import branch


def grouped():
    data = authored("MAVR")
    raw = data["SurveyElements"][0]["Payload"]
    raw.update(
        ChoiceGroupOrder=["cg_1", "cg_2"],
        ChoiceGroups={
            key: dict(GroupLabel=heading, ChoiceGroupOrder=ids, Options={"Selection": "MAWithinQuestion"})
            for key, heading, ids in (("cg_1", "Other", ["5", "4"]), ("cg_2", "<b>Colors</b>", ["2", "3", "1"]))
        },
        Randomization={
            "Type": "Advanced", "ConsistentScaleReversal": True, "EvenPresentation": False,
            "Advanced": {"ScaleReversal": ["cg_2", "cg_1"], "FixedOrder": ["{~ScaleReversal~}"] * 2},
        },
        Validation={"Settings": {
            "Type": "ChoiceRange", "MinChoices": "2", "MaxChoices": "2", "ForceResponse": "ON",
            "CustomValidation": {"Logic": {"Type": "BooleanExpression"}},
        }},
    )
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    flow[1] = branch("QIDanswer", "3", [flow[1]], "FL_blue")
    return data


def test_group_draw_retains_choice_ids_and_selection_limit_across_groups(tmp_path):
    report = import_qsf(grouped())
    assert not any(d.feature in ("Randomization", "BranchLogic") for d in report.diagnostics)
    path = tmp_path / "groups.ep"
    report.survey.git.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    q = survey["answer"]
    assert q.min_selections == q.max_selections == 2
    assert q.question_html_content.index("<strong>Colors</strong>") < q.question_html_content.index("<strong>Other</strong>")
    assert q.option_labels["choice_3"] == "Blue" and q.option_groups["choice_3"] == "Colors"
    for direction, order in (("forward", "23154"), ("reverse", "54231")):
        assert present_scale(q.question_options, direction, groups=q.option_groups) == ["choice_" + n for n in order]
    assert survey.next_question("follow", {"answer": ["choice_3", "choice_4"]}).question_name == "last"
    assert survey.next_question("follow", {"answer": ["choice_1", "choice_4"]}) != survey["last"]


@pytest.mark.parametrize("fault", ["missing", "overlap", "slots", "selection", "dynamic", "heading", "balance"])
def test_partial_or_ambiguous_groups_require_review(fault):
    data = grouped()
    raw = data["SurveyElements"][0]["Payload"]
    group = raw["ChoiceGroups"]["cg_1"]
    if fault == "missing":
        group["ChoiceGroupOrder"].pop()
    elif fault == "overlap":
        group["ChoiceGroupOrder"].append("1")
    elif fault == "slots":
        raw["Randomization"]["Advanced"]["FixedOrder"].append("1")
    elif fault == "selection":
        group["Options"]["Selection"] = "SAWithinGroup"
    elif fault == "dynamic":
        raw["Choices"]["1"]["TextEntry"] = True
    elif fault == "heading":
        group["GroupLabel"] = "${e://Field/title}"
    else:
        raw["Randomization"]["EvenPresentation"] = True
    report = import_qsf(data)
    assert not report.survey.scale_direction_randomization
    assert any(d.feature == "Randomization" for d in report.diagnostics)


def test_model_prompt_and_saved_direction_use_the_same_headings(monkeypatch):
    monkeypatch.setattr(random, "getrandbits", lambda bits: 0)
    prompts = []

    def answer(user_prompt, system_prompt, files_list):
        prompts.append(user_prompt)
        return json.dumps(["choice_3", "choice_4"])

    q = import_qsf(grouped()).survey["answer"]
    survey = Survey([q]).randomize_scale_direction("answer", consistent=True)
    result = survey.by(Model("test", func=answer)).run(
        disable_remote_inference=True, disable_remote_cache=True, cache=False, stop_on_exception=True,
    )
    assert result.select("question_options.answer").to_list() == [["choice_" + k for k in "54231"]]
    assert result.select("answer.answer").to_list() == [["choice_3", "choice_4"]]
    text = prompts[0]
    assert text.index("Group: Other") < text.index("choice_5") < text.index("Group: Colors") < text.index("choice_2")


def test_incomplete_group_headings_and_interleaved_options_fail():
    for groups in ({"a": "A"}, {"a": "A", "b": "B", "c": "A"}):
        with pytest.raises(QuestionErrors, match="option_groups|contiguous"):
            QuestionCheckBox("items", "Choose", ["a", "b", "c"], option_groups=groups)


def test_cli_records_the_group_order_and_members(tmp_path):
    source, report = tmp_path / "groups.qsf", tmp_path / "report.json"
    source.write_text(json.dumps(grouped()))
    result = CliRunner().invoke(app, [
        "surveys", "import-qsf", str(source), "--output", str(tmp_path / "groups.ep"), "--report", str(report)
    ])
    assert result.exit_code == 0, result.output
    plans = json.loads(result.stdout)["data"]["choice_group_reversals"]
    assert plans == json.loads(report.read_text())["choice_group_reversals"]
    assert plans[0]["groups"][0] == dict(id="cg_2", label="Colors", choices=["2", "3", "1"])
