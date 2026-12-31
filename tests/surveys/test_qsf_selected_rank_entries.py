"""Only displayed checkbox selections supply independent rank entries."""

import json

import pytest
from click.testing import CliRunner

from edsl import QuestionCheckBox, Survey
from edsl.interop.qsf import import_qsf
from edsl.questions.exceptions import QuestionValueError
from tests.surveys.test_qsf_carry_forward import rank_pair
from tests.surveys.test_qsf_picture_options import pictures


def entries(trash=False, images=False):
    data = rank_pair(trash)
    target, parent = [e["Payload"] for e in data["SurveyElements"][:2]]
    target.pop("RecodeValues")
    target.update(Selector="VR", SubSelector="TX")
    parent["Randomization"] = dict(Type="Advanced", EvenPresentation=False, Advanced=dict(
        RandomSubSet=["3", "7", "5"], TotalRandSubset=2, FixedOrder=["{~SubSet~}"] * 2,
    ))
    if images:
        parent["Choices"] = {
            k: {"Display": "", "Image": {"Display": "hidden", "ImageLocation": gid}}
            for k, gid in zip(parent["ChoiceOrder"], ("IM_a", "IM_b", "IM_a"))
        }
    return data, parent, target


@pytest.mark.parametrize("trash", [False, True])
@pytest.mark.parametrize("images", [False, True])
def test_selected_rank_entries_after_reload(tmp_path, trash, images):
    data, _, _ = entries(trash, images)
    before = json.dumps(data)
    report = import_qsf(data, graphics=pictures(tmp_path)[1], include_archived_questions=True)
    assert json.dumps(data) == before
    if trash:
        assert not report.questions
        report = report.archived_questions.carry_forward_blocks["QID2"]
    saved = Survey.from_dict(report.survey.to_dict())
    parent = saved["consent"]
    assert parent.option_sample_size == parent.min_selections == parent.max_selections == 2
    binding = report.questions[-1]["selected_rank_entries"]
    assert list(binding) == ["7", "3", "5"]
    assert [r["option"] for r in binding.values()] == parent.question_options
    rows = [r["question"] for r in binding.values()]
    assert saved.question_names == ["consent", *rows]
    assert (1, 3) in saved.question_groups.values()
    rules = list(saved.rule_collection.non_default_rules)
    assert len(rules) == 3
    for selected in ([], [0, 2], [2, 1], [0, 1]):
        answers = {"consent.answer": [parent.question_options[i] for i in selected]}
        assert [i for i, rule in enumerate(rules) if not rule.evaluate(answers)] == sorted(selected)
    for option, row in zip(parent.question_options, rows):
        settings = report.humanize_schema["questions"][row]
        assert not settings["optional"] and not settings["format"]["show_total"]
        assert saved[row].question_type == "numerical"
        if images:
            field = parent.option_content[option][0]["field"]
            assert settings["prompt_content"][0]["field"] == field
            assert field in saved[row].question_text and "hidden" not in saved[row].question_text
        else:
            assert settings["format"]["label"] == option


@pytest.mark.parametrize("problem", ["missing", "balanced", "custom", "variable", "write_in", "mixed"])
def test_invalid_source_or_ranking_stays_in_review(problem, tmp_path):
    data, parent, child = entries(True, images=True)
    files = pictures(tmp_path)[1]
    if problem == "balanced":
        parent["Randomization"]["EvenPresentation"] = True
    elif problem == "missing":
        del files["IM_b"]
    elif problem == "custom":
        child["Validation"]["Settings"]["Type"] = "CustomValidation"
    elif problem == "variable":
        parent["Validation"]["Settings"]["MinChoices"] = 1
    elif problem == "write_in":
        parent["Choices"]["3"]["TextEntry"] = True
    else:
        child["Choices"] = {"1": {"Display": "Extra"}}
    result = import_qsf(data, graphics=files, include_archived_questions=True)
    assert not result.archived_questions.carry_forward_blocks


def test_sampling_requires_a_feasible_checkbox():
    for arg in [dict(min_selections=3), dict(max_selections=3), dict(use_code=True),
                dict(min_selections=2, max_selections=1), dict(exclusive_options=["A"])]:
        with pytest.raises(QuestionValueError):
            QuestionCheckBox("pick", "Pick", ["A", "B", "C"], option_sample_size=2, **arg)


def test_create_sampled_checkbox_from_cli(tmp_path):
    from edsl.__main__ import app

    path = tmp_path / "pick.ep"
    result = CliRunner().invoke(app, [
        "surveys", "create", "--question-type", "checkbox", "--question-name", "pick",
        "--question-text", "Pick two", "--option", "One", "--option", "Two", "--option", "Three",
        "--option-sample-size", "2", "--min-selections", "2", "--max-selections", "2",
        "--output", str(path),
    ])
    assert result.exit_code == 0, result.output
    assert Survey.git.load(path, sync_coop=False)["pick"].option_sample_size == 2


def test_sampled_picture_entries_in_local_runner(tmp_path):
    import re
    from edsl import Model
    from edsl.coop.coop_humanize_schema import HumanizeSchemaValidationError, validate_humanize_schema

    data, _, _ = entries(images=True)
    report = import_qsf(data, graphics=pictures(tmp_path)[1])
    survey = report.survey
    with pytest.raises(HumanizeSchemaValidationError, match="sampling"):
        validate_humanize_schema(survey, {"questions": {"consent": {"preselected_options": ["choice_7"]}}})

    def reply(user_prompt, system_prompt, files_list):
        fields = set(re.findall(r"<see file (\w+)>", user_prompt))
        assert fields and len(fields) == len(files_list)
        if "Which days" in user_prompt:
            offered = re.findall(r"choice_[0-9]+", user_prompt)
            assert len(offered) == 2
            return json.dumps(offered)
        assert len(fields) == 1
        return "2"

    row, = survey.by(report.scenario_list).by(Model("test", func=reply)).run(
        disable_remote_inference=True, disable_remote_cache=True, cache=False, stop_on_exceptions=True
    )
    shown = row["randomization"]["option_orders"]["consent"]
    assert len(shown) == 2 and row.answer["consent"] == shown
    for entry in report.questions[-1]["selected_rank_entries"].values():
        assert row.answer[entry["question"]] == (2 if entry["option"] in shown else None)
