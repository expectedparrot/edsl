"""Text entry labels on fixed-total questions must never become answer IDs."""

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument


def source(same_page=False):
    pages = [["first", "second"], ["allocate"]]
    data = instrument([sum(pages, [])] if same_page else pages)
    data["SurveyElements"][2]["Payload"].update(
        QuestionType="CS", Selector="VRTL", SubSelector="TX",
        Choices={
            "2": {"Display": "${q://QIDsecond/ChoiceTextEntryValue}"},
            "9": {"Display": "${q://QIDfirst/ChoiceTextEntryValue}"},
        },
        ChoiceOrder=["9", "2"],
        Validation={"Settings": {"Type": "ChoicesTotal", "ChoiceTotal": "100", "EnforceRange": "OFF"}},
    )
    return data


@pytest.mark.parametrize("values", [("A", "B"), ("Same", "Same"), ("", ""), ("{{ x }}", "<b>**")])
def test_budget_answers_use_authored_ids_after_round_trip(values):
    report = import_qsf(source())
    assert {d.feature for d in report.diagnostics} == {"Validation", "CS"}
    budget = Survey.from_dict(report.survey.to_dict())["allocate"]
    rendered = budget.render({key: {"answer": v} for key, v in zip(["first", "second"], values)})
    assert rendered.question_options == ["choice_9", "choice_2"]
    assert rendered.option_labels == {"choice_9": values[0], "choice_2": values[1]}
    assert rendered._translate_answer_code_to_answer([20, 80], {}) == [{"choice_9": 20}, {"choice_2": 80}]


@pytest.mark.parametrize("case", ["same_page", "unknown", "draw", "image"])
def test_unavailable_or_nonliteral_budget_labels_stay_under_review(case):
    data = source(same_page=case == "same_page")
    item = data["SurveyElements"][2]["Payload"]
    if case == "unknown":
        item["Choices"]["2"]["Display"] = "${q://QIDabsent/ChoiceTextEntryValue}"
    if case == "draw":
        item["ChoiceRandomization"] = {"Type": "RandomizeAll"}
    if case == "image":
        item["Choices"]["9"]["Display"] += '<img src="unknown">'
    report = import_qsf(data)
    assert not any(p.get("kind") == "choice_keys" for p in report.assignments)
    assert any(d.feature == "PipedText" for d in report.diagnostics)


def shuffled_budget():
    data = source()
    raw = data["SurveyElements"][2]["Payload"]
    raw.update(
        Choices={"9": {"Display": "Park"}, "2": {"Display": "Library"}},
        Configuration={"CSSliderMin": "0", "CSSliderMax": "100"},
        ClarifyingSymbolType="After", ClarifyingSymbol="%",
        Randomization={"Type": "All", "Advanced": None, "EvenPresentation": False},
    )
    raw["Validation"]["Settings"]["EnforceRange"] = "ON"
    return data, raw


@pytest.mark.parametrize("piped", [True, False])
def test_shuffled_total_keeps_amounts_with_the_displayed_keys(tmp_path, piped):
    data, raw = shuffled_budget()
    if piped:
        raw["Choices"] = source()["SurveyElements"][2]["Payload"]["Choices"]
    report = import_qsf(data)
    assert not any(d.feature in ("Randomization", "PipedText") for d in report.diagnostics)
    assert report.humanize_schema["questions"]["allocate"]["optional"]
    assert report.assignments[0]["keys"] == {"9": "choice_9", "2": "choice_2"}
    path = str(tmp_path / "allocation.ep")
    report.survey.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    assert survey.questions_to_randomize == ["allocate"]
    budget = survey["allocate"]
    assert budget.budget_sum == 100 and "percentage" in budget.question_text
    orders = set()
    for seed in range(10):
        drawn = budget.draw(random_seed=seed).render(
            {"first": {"answer": "Same"}, "second": {"answer": "Same"}}
        )
        orders.add(tuple(drawn.question_options))
        assert drawn.option_labels == (
            {"choice_9": "Same", "choice_2": "Same"} if piped else {"choice_9": "Park", "choice_2": "Library"}
        )
        amounts = drawn.create_response_model()(answer=[20, 80]).answer
        first, second = drawn.question_options
        assert drawn._translate_answer_code_to_answer(amounts, {}) == [{first: 20}, {second: 80}]
    assert orders == {("choice_9", "choice_2"), ("choice_2", "choice_9")}


@pytest.mark.parametrize("case", ["pinned", "subset", "filter", "entry", "max", "axis", "balanced"])
def test_unsupported_budget_draw_is_never_silently_a_permutation(case):
    data, raw = shuffled_budget()
    if case == "pinned":
        raw["Randomization"].update(Type="Advanced", Advanced={"FixedOrder": ["9", "2"]})
    elif case == "subset":
        raw["Randomization"]["TotalRandSubset"] = "1"
    elif case == "balanced":
        raw["Randomization"]["EvenPresentation"] = True
    elif case == "filter":
        raw["Choices"]["9"]["DisplayLogic"] = {"Type": "BooleanExpression"}
    elif case == "entry":
        raw["Choices"]["2"].update(TextEntry="true", TextEntryForceResponse="ON")
    elif case == "axis":
        raw["Labels"] = {"1": {"Display": "Unknown"}}
    else:
        raw["Configuration"]["CSSliderMax"] = "49"
    report = import_qsf(data)
    assert "allocate" not in report.survey.questions_to_randomize
    assert any(d.feature in ("CS", "Randomization") and d.category != "question_content"
               for d in report.diagnostics)


def test_exact_axis_on_text_entry_is_compatible_with_a_total():
    data, raw = shuffled_budget()
    raw["Randomization"] = {"Type": "None", "Advanced": None}
    raw["Configuration"].update(CSSliderMax=4, TextPosition="inline")
    raw["Validation"]["Settings"]["ChoiceTotal"] = "4"
    raw["Labels"] = {str(i + 1): {"Display": str(i)} for i in range(5)}
    report = import_qsf(data)
    assert report.survey["allocate"].budget_sum == 4
    assert not report.survey.questions_to_randomize
    raw["Labels"]["3"]["Display"] = "3"
    assert "allocate" not in import_qsf(data).survey.question_names


@pytest.mark.parametrize("shuffle", [True, False])
@pytest.mark.parametrize("force", ["OFF", "ON"])
def test_budget_row_text_is_a_separate_answer_on_the_same_page(tmp_path, shuffle, force):
    import json
    from edsl.coop.coop_humanize_schema import validate_humanize_schema
    from tests.test_cli_qsf import invoke

    data, raw = shuffled_budget()
    if not shuffle:
        raw["Randomization"]["Type"] = "None"
    raw["Choices"]["2"]["TextEntry"] = "true"
    raw["Validation"]["Settings"]["ForceResponse"] = force
    report = import_qsf(data)
    survey = Survey.from_dict(report.survey.to_dict())
    schema = report.humanize_schema
    validate_humanize_schema(survey, schema)
    row = report.questions[-1]
    assert row["edsl_names"] == ["allocate"]
    assert row["row_text_questions"] == {"2": "allocate_text_2"}
    owner = schema["questions"]["allocate"]
    assert owner.get("optional", False) == (force == "OFF")
    key = "choice_2" if shuffle else "Library"
    assert owner["row_text_questions"] == {key: "allocate_text_2"}
    assert survey["allocate_text_2"].question_type == "free_text"
    assert schema["questions"]["allocate_text_2"]["optional"]
    assert survey["allocate"].create_response_model()(answer=[70, 30]).answer == [70, 30]
    assert ("allocate" in survey.questions_to_randomize) == shuffle
    source = tmp_path / "input.qsf"
    source.write_text(json.dumps(data))
    result, receipt = invoke(source, tmp_path / "saved.ep")
    assert result.exit_code == 0, result.output
    assert receipt["data"]["budget_row_inputs"][0]["row_text_questions"] == row["row_text_questions"]
    assert "matrix_row_inputs" not in receipt["data"]


def test_archived_budget_keeps_unlabelled_write_ins_out_of_live_questions():
    from edsl.coop.coop_humanize_schema import validate_humanize_schema

    data, raw = shuffled_budget()
    raw.pop("Randomization")
    raw["Validation"]["Settings"]["EnforceRange"] = "OFF"
    for option in raw["Choices"].values():
        option.update(Display="&nbsp;", TextEntry=True)
    data["SurveyElements"][-1]["Payload"]["Flow"].pop()
    data["SurveyElements"][-2]["Payload"][-1]["Type"] = "Trash"
    report = import_qsf(data, include_archived_questions=True)
    assert "allocate" not in report.survey.question_names
    archive = report.archived_questions
    validate_humanize_schema(archive.survey, archive.humanize_schema)
    assert archive.survey.question_names == ["allocate", "allocate_text_9", "allocate_text_2"]
    assert archive.humanize_schema["questions"]["allocate"]["row_text_questions"] == {
        "[9]": "allocate_text_9", "[2]": "allocate_text_2",
    }


def test_only_active_choices_total_controls_the_budget():
    from edsl.questions.exceptions import QuestionAnswerValidationError

    data, raw = shuffled_budget()
    raw["Randomization"] = {"Type": "None", "Advanced": None, "TotalRandSubset": ""}
    settings = raw["Validation"]["Settings"]
    settings["CustomValidation"] = {"Logic": {"Type": "BooleanExpression"}}
    report = import_qsf(data)
    model = report.survey["allocate"].create_response_model()
    assert model(answer=[65, 35]).answer == [65, 35]
    with pytest.raises(QuestionAnswerValidationError):
        model(answer=[55, 35])
    assert any("inactive CustomValidation" in d.message for d in report.diagnostics)
    settings["Type"] = "CustomValidation"
    assert not import_qsf(data).questions[-1]["edsl_names"]


@pytest.mark.parametrize("policy", ["None", "All"])
def test_per_option_limits_apply_on_reload_and_after_shuffle(policy):
    from copy import deepcopy

    data, raw = shuffled_budget()
    raw["Randomization"] = {"Type": policy, "Advanced": None}
    raw["Configuration"].update(CSSliderMin="10", CSSliderMax=80, NumDecimals="0",
                                SliderStartPositions={"2": 0.3, "9": 0})
    before = deepcopy(data)
    report = import_qsf(data)
    assert data == before
    saved = Survey.from_dict(report.survey.to_dict())
    assert report.humanize_schema["questions"]["allocate"]["optional"]
    record, = [r for r in report.questions if "allocate" in r["edsl_names"]]
    assert record["budget_limits"] == dict(min_value=10, max_value=80, budget_sum=100)
    for seed in range(4):
        item = saved["allocate"].draw(random_seed=seed)
        assert item.min_value == 10 and item.max_value == 80
        validate = item.create_response_model()
        assert validate(answer=[80, 20]).answer == [80, 20]
        with pytest.raises(ValueError):
            validate(answer=[81, 19])
    raw["Validation"]["Settings"]["EnforceRange"] = "OFF"
    item = import_qsf(data).survey["allocate"]
    assert item.min_value is None and item.max_value is None
    assert item.create_response_model()(answer=[100, 0]).answer == [100, 0]
