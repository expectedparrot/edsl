"""Cutoffs refer to submitted positions, independent of source ID or display order."""

import json
from itertools import permutations

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf, restore_rank_threshold
from tests.surveys.test_qsf_carry_forward import plain_pair
from tests.surveys.test_qsf_rank_extremes import with_live_question
from tests.test_cli_qsf import invoke


def pair(value="", trash=False):
    data = plain_pair(trash=trash)
    target, source = [e["Payload"] for e in data["SurveyElements"][:2]]
    source.update(QuestionType="RO", Selector="DND", SubSelector="TX")
    source["Validation"]["Settings"]["ForceResponse"] = "ON"
    target.update(QuestionType="RO", Selector="VR", SubSelector="TX")
    target["DynamicChoices"]["Locator"] = "q://QID1/ChoiceGroup/ChoicesWithValuesGreaterThan?v=" + value
    return data


@pytest.mark.parametrize("threshold", range(4))
def test_submitted_rank_threshold(threshold):
    data = pair(str(threshold))
    result = import_qsf(data)
    binding = result.questions[-1]["rank_threshold"]
    assert binding["threshold"] == threshold and binding["rank_question"] == "consent"
    assert list(binding["rows"]) == ["7", "3", "5"]
    survey = Survey.from_dict(result.survey.to_dict())
    rules = list(survey.rule_collection.non_default_rules)
    assert len(rules) == 3
    for order in permutations(survey["consent"].question_options):
        answers = {"consent.answer": list(order)}
        for row, rule in zip(binding["rows"].values(), rules, strict=True):
            assert rule.evaluate(answers) == (row["option"] in order[:threshold])
            positions = {key: order.index(key) + 1 for key in reversed(order)}
            assert rule.evaluate({"consent.answer": positions}) == (row["option"] in order[:threshold])
            assert survey[row["question"]].question_type == "numerical"
            assert not result.humanize_schema["questions"][row["question"]]["optional"]


def test_restore_from_cli(tmp_path):
    data = with_live_question(pair(trash=True))
    path = tmp_path / "pair.qsf"
    path.write_text(json.dumps(data))
    result, receipt = invoke(path, tmp_path / "live.ep", "--include-archived-questions")
    assert result.exit_code == 0, result.output
    info = receipt["data"]["rank_threshold_restoration"]["QID2"]
    assert info["minimum"] == 0 and info["maximum"] == 3 and info["locator"].endswith("?v=")
    archive = json.loads((tmp_path / "live.ep.qsf-report.json").read_text())["archived_questions"]
    template = archive["rank_threshold_templates"]["QID2"]
    before = json.dumps(template)
    for threshold in range(4):
        restored = restore_rank_threshold(template, threshold=threshold)
        assert restored.questions[-1]["rank_threshold"]["threshold"] == threshold
    for invalid in (False, -1, 4, "2", 1.5, None):
        with pytest.raises(ValueError):
            restore_rank_threshold(template, threshold=invalid)
    assert json.dumps(template) == before
    path.write_text(json.dumps(pair("2")))
    result, receipt = invoke(path, tmp_path / "bound.ep")
    assert result.exit_code == 0, result.output
    assert receipt["data"]["rank_thresholds"][0]["threshold"] == 2


@pytest.mark.parametrize("problem", ["", "1.2", "4", "-1", "optional", "same_page", "recode", "subset"])
def test_no_invented_binding(problem):
    data = pair("1" if problem.isalpha() or problem == "same_page" else problem)
    target, source, blocks, _ = [e["Payload"] for e in data["SurveyElements"]]
    if problem == "optional":
        source["Validation"]["Settings"]["ForceResponse"] = "OFF"
    elif problem == "same_page":
        blocks[0]["BlockElements"].pop(1)
    elif problem == "recode":
        target["RecodeValues"] = {"x7": "1"}
    elif problem == "subset":
        source["Randomization"] = {"Type": "SubSet", "TotalRandSubset": 2}
    result = import_qsf(data, include_archived_questions=True)
    assert not result.archived_questions.rank_threshold_templates
    assert not any(r.get("rank_threshold") for r in result.questions)
    assert any(d.feature == "DynamicChoices" for d in result.diagnostics)


def test_local_model_uses_submitted_order():
    from edsl import Model

    def reply(user_prompt, system_prompt, files_list):
        if "Which days work?" in user_prompt:
            return "[2, 0, 1]"
        return "27"

    result = import_qsf(pair("2"))
    row, = result.survey.by(Model("test", func=reply)).run(
        disable_remote_inference=True, disable_remote_cache=True, cache=False, stop_on_exceptions=True
    )
    assert len(row.answer["consent"]) == 3
    for entry in result.questions[-1]["rank_threshold"]["rows"].values():
        assert row.answer[entry["question"]] == (27 if entry["option"] == row.answer["consent"][-1] else None)
