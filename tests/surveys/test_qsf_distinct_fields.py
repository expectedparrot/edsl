"""A shuffled assignment for each field must exclude values taken in other rounds."""

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_balanced_allocation import run
from tests.surveys.test_qsf_native_randomization import instrument, randomizer
from tests.surveys.test_qsf_piped_writes import write


def pool(prefix):
    keys = [f"{prefix}{i}" for i in range(3)]
    values = ["plain", "two words", "high-rise"]
    draws = []
    for i, key in enumerate(keys):
        arms = []
        for j, value in enumerate(values[i:] + values[:i]):
            first, second = [name for name in keys if name != key]
            test = dict(
                Type="Expression", LogicType="EmbeddedField",
                LeftOperand=first, Operator="NotEqualTo", RightOperand=value,
            )
            group = {
                "Type": "If", "0": test,
                "1": dict(test, LeftOperand=second, Conjuction="And"),
            }
            arms.append(dict(
                Type="Branch", FlowID=f"arm_{key}_{j}",
                BranchLogic={"Type": "BooleanExpression", "0": group},
                Flow=[write(f"{key}_{j}", **{key: value})],
            ))
        draws.append(randomizer(arms, key, SubSet=1, EvenPresentation=i != 1))
    return randomizer(draws, prefix)


def source(nested):
    data = instrument([["intro"], ["follow"], ["end"]])
    data["SurveyElements"][2]["Payload"]["QuestionText"] = "First was ${e://Field/red0}"
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    draw = randomizer([pool("red"), pool("blue")]) if nested else pool("red")
    gate = dict(
        Type="Expression", LogicType="EmbeddedField", LeftOperand="red0",
        Operator="EqualTo", RightOperand="plain",
    )
    flow[1:2] = [draw, dict(
        Type="Branch", FlowID="FL_gate",
        BranchLogic={"Type": "BooleanExpression", "0": {"Type": "If", "0": gate}},
        Flow=[flow[1]],
    )]
    return data, draw


@pytest.mark.parametrize("nested", [False, True])
def test_shuffled_fields_preserve_alternative_identity_and_scope(tmp_path, nested):
    data, _ = source(nested)
    report = import_qsf(data, allocation_scope=str(tmp_path))
    assert not report.diagnostics
    survey = Survey.from_dict(report.survey.to_dict())
    rounds = [a for a in report.assignments if a["kind"] == "distinct_field_round"]
    n = 2 if nested else 1
    assert len(rounds) == n * 3
    assert len({a["state_id"] for a in rounds}) == n
    assert len(survey.question_order["block_order"]) == (3 if nested else 1)
    for result in run(survey, [f"reader{i}" for i in range(4)]):
        answers = result.answer
        for start in range(0, len(rounds), 3):
            selected = {answers[r["question"]] for r in rounds[start:start + 3]}
            assert selected == {"plain", "two words", "high-rise"}
        first = answers[rounds[0]["fields"]["red0"]]
        assert answers.get("follow") == ("ok" if first == "plain" else None)
        assert f"First was {first}" in result["prompt"]["end_user_prompt"].text


@pytest.mark.parametrize("case", [
    "or", "partial", "hidden", "wrong_value", "duplicate", "extra", "overwrite",
    "mixed", "subset", "no_scope", "missing_test", "alias",
])
def test_unproven_exclusions_never_reserve_part_of_a_pool(case):
    data, outer = source(True)
    group = outer["Flow"][1]
    draw = group["Flow"][1]
    arm = draw["Flow"][0]
    tests = arm["BranchLogic"]["0"]
    if case == "or":
        tests["1"]["Conjuction"] = "Or"
    if case == "partial":
        tests["1"]["LeftOperand"] = tests["0"]["LeftOperand"]
    if case == "hidden":
        tests["0"]["_HiddenExpression"] = True
    if case == "wrong_value":
        tests["0"]["RightOperand"] = "other"
    if case == "duplicate":
        draw["Flow"][1] = arm
    if case == "extra":
        arm["Flow"].append(write("extra", field="extra"))
    if case in ("overwrite", "alias"):
        key = "blue1" if case == "overwrite" else "BLUE1"
        data["SurveyElements"][-1]["Payload"]["Flow"].append(write("later", **{key: "test"}))
    if case == "mixed":
        arm["Flow"][0]["EmbeddedData"][0]["Field"] = "other"
    if case == "subset":
        group["SubSet"] = 2
    if case == "missing_test":
        del tests["1"]
    report = import_qsf(data, allocation_scope=None if case == "no_scope" else "test")
    assert not any(a["kind"] == "distinct_field_round" for a in report.assignments)
    assert any(d.feature == "Randomizer" for d in report.diagnostics)


def repeated_source():
    data = instrument([["intro"], ["alpha"], ["beta"], ["end"]])
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    writes, branches = [], []
    for key, page in zip(("alpha_code", "beta_code"), flow[1:3]):
        step = write(key, **{key: "one"})
        step["EmbeddedData"].append(dict(Field=key, Type="Custom", Value="two"))
        writes.append(step)
        test = dict(
            Type="Expression", LogicType="EmbeddedField", LeftOperand=key,
            Operator="EqualTo", RightOperand="one",
        )
        group = {
            "Type": "If", "0": test,
            "1": dict(test, RightOperand="two", Conjunction="Or"),
        }
        branches.append(dict(
            Type="Branch", FlowID=f"gate_{key}", Flow=[page],
            BranchLogic={"Type": "BooleanExpression", "0": group},
        ))
    flow[1:3] = [randomizer(writes), *branches]
    return data, flow


def test_full_shuffle_preserves_each_write_when_all_codes_follow_same_path():
    data, _ = repeated_source()
    report = import_qsf(data, allocation_scope="repeated")
    assert not report.diagnostics
    steps = [a for a in report.assignments if a.get("invariant_routing")]
    assert [a["entry_index"] for a in steps] == [0, 1, 0, 1]
    survey = Survey.from_dict(report.survey.to_dict())
    for result in run(survey, ["reader1", "reader2"]):
        values = [result.answer[next(iter(a["fields"].values()))] for a in steps]
        assert values == ["one", "two", "one", "two"]
        assert result.answer["alpha"] == result.answer["beta"] == "ok"


@pytest.mark.parametrize("case", ["subset", "partial", "hidden", "and", "other", "prompt", "pipe", "earlier", "same_id"])
def test_repeated_declarations_reject_ambiguous_readers(case):
    data, flow = repeated_source()
    group = flow[2]["BranchLogic"]["0"]
    if case == "subset":
        flow[1]["SubSet"] = 1
    elif case == "partial":
        del group["1"]
    elif case == "hidden":
        group["0"]["_HiddenExpression"] = True
    elif case == "and":
        group["1"]["Conjunction"] = "And"
    elif case == "other":
        group["1"]["LeftOperand"] = "beta_code"
    elif case == "earlier":
        flow[1], flow[2] = flow[2], flow[1]
    elif case == "same_id":
        flow[1]["Flow"][1]["FlowID"] = flow[1]["Flow"][0]["FlowID"]
    elif case == "prompt":
        data["SurveyElements"][3]["Payload"]["QuestionText"] = "${e://Field/alpha_code}"
    else:
        flow.append(write("later", alias="${e://Field/alpha_code}"))
    report = import_qsf(data, allocation_scope="repeated")
    assert not any(a.get("invariant_routing") for a in report.assignments)
    assert any(d.feature == "Randomizer" for d in report.diagnostics)


def test_slider_row_reads_reserved_value_and_uses_portable_picture(tmp_path):
    from PIL import Image
    from edsl import FileStore

    path = tmp_path / "stimulus.png"
    Image.new("RGB", (3, 2), "red").save(path)
    data, _ = source(False)
    data["SurveyElements"][2]["Payload"].update(
        QuestionType="Slider", Selector="HSLIDER",
        QuestionText=(
            '<img src="https://example.qualtrics.com/CP/Graphic.php?IM=IM_trial" '
            'style="width: 97px; height: 64px; float: left;">'
        ),
        Choices={"9": {"Display": "Rate <strong>${e://Field/red0}</strong>"}},
        ChoiceOrder=["9"],
        Configuration={"CSSliderMin": 0, "CSSliderMax": 100, "NumDecimals": 0},
    )
    report = import_qsf(data, allocation_scope="rows", graphics={"IM_trial": FileStore(str(path))})
    item = Survey.from_dict(report.survey.to_dict())["end"]
    assert "Rate {{ qsf_red0.answer | verbatim }}" in item.question_text
    assert "![]({{ scenario.qsf_graphic_IM_trial }})" in item.question_text
    assert report.message_css["end"] == (
        '.edsl-survey-item[data-question-name="end"] .edsl-question-image:nth-of-type(1) '
        '{ width: 97px; height: 64px; float: left; max-width: 100%; }'
    )
    assert report.scenario_list[0]["qsf_graphic_IM_trial"].base64_string == FileStore(str(path)).base64_string
    assert not any(d.feature == "PipedText" for d in report.diagnostics)
