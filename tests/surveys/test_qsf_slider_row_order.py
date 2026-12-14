import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument


def slider_source(policy):
    data = instrument(groups=[("rating_1", "rating", "after")])
    source = data["SurveyElements"][1]["Payload"]
    source.update(
        QuestionType="Slider", Selector="HSLIDER",
        Choices={str(i): {"Display": f"Row {i}"} for i in (1, 2, 3)},
        ChoiceOrder=[1, 2, 3], Randomization=policy,
        Configuration={
            "CSSliderMin": 0, "CSSliderMax": 100, "CustomStart": True,
            "SliderStartPositions": {"1": 0, "2": 0.5, "3": 1},
        },
    )
    return data


@pytest.mark.parametrize("fixed", [False, True])
@pytest.mark.parametrize("selector", ["HSLIDER", "HBAR"])
def test_saved_row_slots_keep_prompts_and_starts_together(fixed, selector):
    policy = {"Type": "All", "EvenPresentation": False}
    if fixed:
        policy.update(Type="Advanced", Advanced={
            "FixedOrder": ["{~Randomized~}", "2", "{~Randomized~}"],
            "RandomizeAll": ["3", "1"],
        })
    data = slider_source(policy)
    data["SurveyElements"][1]["Payload"]["Selector"] = selector
    report = import_qsf(data)
    (plan,) = report.assignments
    names = plan["rows"]
    assert names == report.questions[1]["edsl_names"]
    assert "rating_1" not in names
    survey = Survey.from_dict(report.survey.to_dict())
    for i, name in enumerate(names, start=1):
        fmt = report.humanize_schema["questions"][name]["format"]
        assert fmt.get("appearance", "slider") == ("bar" if selector == "HBAR" else "slider")
        assert f"Row {i}" in survey[name].question_text
        assert report.humanize_schema["questions"][name]["format"]["initial_position"] == 50 * (i - 1)
    orders = set()
    for seed in range(24):
        order = survey.draw_question_plan(order_seed=seed)["order"]
        assert order[0] == "rating_1" and order[-1] == "after"
        assert set(order[1:-1]) == set(names)
        if fixed:
            assert order[2] == names[1]
        orders.add(tuple(order))
    assert len(orders) == (2 if fixed else 6)


@pytest.mark.parametrize("policy", [
    {"Type": "All", "EvenPresentation": True},
    {"Type": "Advanced", "Advanced": {"FixedOrder": ["1", "2"], "Undisplayed": ["3"]}},
])
def test_other_row_policies_retain_their_import_finding(policy):
    report = import_qsf(slider_source(policy))
    assert not report.assignments
    assert any(d.feature == "Randomization" for d in report.diagnostics)


@pytest.mark.parametrize("size", [0, 1])
@pytest.mark.parametrize("row_shuffle", [True, False])
def test_multi_row_question_moves_as_a_unit_inside_shuffled_blocks(size, row_shuffle):
    from tests.surveys.test_qsf_native_randomization import set_options, shuffle

    data = instrument([("intro", "rating", "follow"), ("outside",)])
    policy = {"Type": "All", "EvenPresentation": False} if row_shuffle else None
    raw = slider_source(policy)["SurveyElements"][1]["Payload"]
    if not row_shuffle:
        raw.pop("Randomization")
    data["SurveyElements"][1]["Payload"] = raw
    layout = set_options(data, ["rating", "follow"])["Randomization"]["Advanced"]
    layout.update(FixedOrder=["QIDintro", "{~Randomized~}", "{~Randomized~}"], QuestionsPerPage=size)
    shuffle(data)
    report = import_qsf(data)
    assert not report.diagnostics
    native = Survey.from_dict(report.survey.to_dict())
    rows = report.questions[1]["edsl_names"]
    assert len(rows) == 3
    seen = set()
    permutations = set()
    for seed in range(40):
        plan = native.draw_question_plan(order_seed=seed)
        order = plan["order"]
        assert order == report.survey.draw_question_plan(order_seed=seed)["order"]
        assert sorted(order) == sorted(native.question_names)
        positions = [order.index(r) for r in rows]
        assert max(positions) - min(positions) == 2
        assert order.index("intro") < min(positions + [order.index("follow")])
        assert order.index("outside") in (0, len(order) - 1)
        seen.add((order[0] == "outside", min(positions) < order.index("follow")))
        permutations.add(tuple(r for r in order if r in rows))
        group = native.get_question_group(rows[0])
        assert all(native.get_question_group(r) == group for r in rows)
        assert (native.get_question_group("follow") == group) == (size == 0)
    assert len(seen) == 4
    if row_shuffle:
        assert len(permutations) == 6
    else:
        assert permutations == {tuple(rows)}


@pytest.mark.parametrize("blank", ["&nbsp;", "&nbsp", '<p><span style="font-size: 22px;">&nbsp;</span></p>'])
def test_single_unlabelled_row_survives_deleted_slider_slots(blank):
    data = slider_source({"Type": "Advanced", "Advanced": {
        "FixedOrder": ["{~Randomized~}"] * 2,
        "RandomizeAll": ["1", "2"],
    }})
    source = data["SurveyElements"][1]["Payload"]
    source.update(QuestionText=blank, Choices={"1": {"Display": "&nbsp;"}}, ChoiceOrder=[1])
    source["Configuration"]["SliderStartPositions"] = {"1": 0.25}
    report = import_qsf(data)
    assert not any(d.feature == "Randomization" for d in report.diagnostics)
    assert not report.assignments
    survey = Survey.from_dict(report.survey.to_dict())
    assert survey["rating"].question_text == "Select a value from 0 to 100."
    fmt = report.humanize_schema["questions"]["rating"]["format"]
    assert fmt["show_prompt"] is False
    assert fmt["initial_position"] == 25
    assert "default_value" not in fmt


def test_surplus_slider_slots_cannot_discard_a_live_row():
    data = slider_source({"Type": "Advanced", "Advanced": {
        "FixedOrder": ["{~Randomized~}"] * 4,
        "RandomizeAll": ["1", "2", "4"],
    }})
    report = import_qsf(data)
    assert any(d.feature == "Randomization" for d in report.diagnostics)
    assert not report.assignments


@pytest.mark.parametrize("overrides", [
    {"default_value": 0}, {"initial_position": 0}, {"appearance": "gauge"},
    {"max": 9, "step": 1}, {"keyboard_start": "left"},
])
def test_midpoint_keyboard_start_requires_an_unanswered_selectable_midpoint(overrides):
    from edsl.coop.coop_humanize_schema import NumericalFormatSliderSchema

    with pytest.raises(ValueError):
        NumericalFormatSliderSchema(**{"keyboard_start": "midpoint", **overrides})


def test_midpoint_start_keeps_shuffled_row_id_and_links_to_runnable_guide(tmp_path):
    import json
    import re
    import shlex
    from pathlib import Path
    from click.testing import CliRunner
    from edsl.__main__ import app
    from tests.test_cli_qsf import invoke

    data = slider_source({"Type": "All"})
    raw = data["SurveyElements"][1]["Payload"]
    raw["Configuration"]["SliderStartPositions"] = {"1": 0, "3": 1, "8": 0.25}
    path = tmp_path / "slider.qsf"
    path.write_text(json.dumps(data))
    result, response = invoke(path, tmp_path / "slider.ep")
    assert result.exit_code == 0, result.output
    start, = response["data"]["midpoint_keyboard_starts"]
    assert start["midpoint_keyboard_starts"] == {"2": "rating_2"}
    runner = CliRunner()
    guide = runner.invoke(app, shlex.split(response["data"]["slider_start_guide"])[1:])
    assert guide.exit_code == 0, guide.output
    text = json.loads(guide.output)["data"]["files"][0]["content"]
    with runner.isolated_filesystem(temp_dir=tmp_path):
        Path("starts.json").write_text(re.search(r"```json\n(.*?)\n```", text, re.S)[1])
        commands = re.findall(r"^ep .*", text, re.MULTILINE)
        assert len(commands) == 5
        for command in commands:
            reply = runner.invoke(app, shlex.split(command)[1:])
            assert reply.exit_code == 0, reply.output


def test_archived_slider_shuffles_separately_and_preserves_missing_start_on_its_row():
    from edsl.coop.coop_humanize_schema import validate_humanize_schema

    data = instrument(groups=[("rating", "note"), ("live",)])
    raw = data["SurveyElements"][0]["Payload"]
    raw.update(slider_source({"Type": "All"})["SurveyElements"][1]["Payload"])
    del raw["Configuration"]["SliderStartPositions"]["2"]
    data["SurveyElements"][-1]["Payload"]["Flow"].pop(0)
    report = import_qsf(data, include_archived_questions=True)
    assert report.survey.question_names == ["live"]
    assert not report.survey.question_order["blocks"]
    assert not report.slider_settings
    bank = report.archived_questions
    saved = Survey.from_dict(bank.survey.to_dict())
    validate_humanize_schema(saved, bank.humanize_schema)
    assert bank.humanize_schema["survey"]["presentation"] == "group"
    assert list(saved.question_groups.values()) == [(0, 2), (3, 3)]
    assert bank.questions[0]["midpoint_keyboard_starts"] == {"2": "rating_2"}
    orders = {tuple(saved.draw_question_plan(order_seed=i)["order"]) for i in range(60)}
    assert len(orders) == 6
    assert all(order[-1] == "note" for order in orders)
