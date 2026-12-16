"""QSF mappings must preserve draws, execution, and review diagnostics."""

from copy import deepcopy
from itertools import permutations
import json

import pytest
from click.testing import CliRunner

from edsl import Model, Survey
from edsl.__main__ import app
from edsl.interop.qsf import import_qsf


def instrument(groups=(("a1", "a2"), ("b1", "b2"), ("c",))):
    questions, blocks, flow = [], [], []
    for i, names in enumerate(groups):
        elements = []
        for name in names:
            qid = f"QID{name}"
            elements.append({"Type": "Question", "QuestionID": qid})
            questions.append(
                {
                    "Element": "SQ",
                    "PrimaryAttribute": qid,
                    "Payload": {
                        "QuestionID": qid,
                        "DataExportTag": name,
                        "QuestionText": name,
                        "QuestionType": "TE",
                        "Selector": "SL",
                    },
                }
            )
        blocks.append(
            {"ID": f"BL_{i}", "Description": f"Block {i}", "BlockElements": elements}
        )
        flow.append({"Type": "Block", "ID": f"BL_{i}", "FlowID": f"FL_{i}"})
    return {
        "SurveyEntry": {},
        "SurveyElements": [
            *questions,
            {"Element": "BL", "Payload": blocks},
            {"Element": "FL", "Payload": {"Type": "Root", "Flow": flow}},
        ],
    }


def randomizer(children, name="FL_order", **settings):
    return {
        "Type": "BlockRandomizer",
        "FlowID": name,
        "SubSet": len(children),
        "EvenPresentation": False,
        "Flow": children,
        **settings,
    }


def test_missing_shuffle_member_preserves_survey_exit():
    from tests.surveys.test_qsf_import import instrument as consent_form

    data = consent_form()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    flow.append({"Type": "Block", "ID": "missing", "FlowID": "FL_missing"})
    shuffle(data)
    report = import_qsf(data)
    assert report.diagnostics
    session = report.survey.start_session()
    session.answer("consent", "Non")
    session.forward()
    assert session.current_name is None


def shuffle(data):
    root = data["SurveyElements"][-1]["Payload"]
    root["Flow"] = [randomizer(root["Flow"])]


def question_options(names, size=None):
    count = len(names) if size is None else size
    marker = "{~Randomized~}" if size is None else "{~SubSet~}"
    return {
        "RandomizeQuestions": "Advanced",
        "Randomization": {
            "EvenPresentation": False,
            "Advanced": {
                "QuestionsPerPage": "1",
                "FixedOrder": [marker] * count,
                "RandomizeAll": [f"QID{n}" for n in names] if size is None else [],
                "RandomSubSet": [f"QID{n}" for n in names] if size is not None else [],
                "TotalRandSubset": str(count),
                "Undisplayed": [],
            },
        },
    }


def set_options(data, names, size=None, index=0):
    options = question_options(names, size)
    data["SurveyElements"][-2]["Payload"][index]["Options"] = options
    return options


@pytest.mark.parametrize("even", [False, True])
def test_whole_blocks_keep_members_and_replay_after_package_round_trip(tmp_path, even):
    data = instrument()
    shuffle(data)
    data["SurveyElements"][-1]["Payload"]["Flow"][0]["EvenPresentation"] = even
    original = deepcopy(data)
    report = import_qsf(data)
    assert report.diagnostics == []
    assert data == original
    survey = report.as_survey(strict=True)
    assert len(report.assignments) == 1
    assert report.assignments[0]["kind"] == "block_order"
    path = tmp_path / "ordered.ep"
    survey.save(str(path))
    reopened = Survey.load(str(path))
    sequences = set()
    blocks = [("a1", "a2"), ("b1", "b2"), ("c",)]
    for seed in range(64):
        plan = survey.draw_question_plan(order_seed=seed)
        assert reopened.draw_question_plan(order_seed=seed) == plan
        sequences.add(tuple(plan["order"]))
    assert sequences == {sum(p, ()) for p in permutations(blocks)}


def test_nested_orders_and_within_block_shuffle():
    data = instrument()
    root = data["SurveyElements"][-1]["Payload"]
    a, b, c = root["Flow"]
    root["Flow"] = [randomizer([randomizer([a, b], "FL_inner"), c])]
    set_options(data, ["a1", "a2"])
    report = import_qsf(data)
    assert report.diagnostics == []
    assert len(report.survey.question_order["block_order"]) == 2
    sequences = {
        tuple(report.survey.draw_question_plan(order_seed=s)["order"])
        for s in range(128)
    }
    assert len(sequences) == 8
    for order in sequences:
        assert order.index("b2") == order.index("b1") + 1
        assert abs(order.index("a2") - order.index("a1")) == 1
        assert order[0] == "c" or order[-1] == "c"


def test_question_sampling_and_shuffle_keep_fixed_questions_and_replay(tmp_path):
    names = ["a", "b", "c", "d"]
    data = instrument([names, ["end"]])
    set_options(data, names, 2)
    report = import_qsf(data)
    assert report.diagnostics == []
    survey = report.as_survey(strict=True)
    assert survey.question_sampling["sample_size"] == 2
    path = tmp_path / "sample.ep"
    survey.save(str(path))
    loaded = Survey.load(str(path))
    orders = set()
    for seed in range(128):
        plan = survey.draw_question_plan(sampling_seed=seed, order_seed=seed)
        assert loaded.draw_question_plan(sampling_seed=seed, order_seed=seed) == plan
        assert len(plan["order"]) == 3 and plan["order"][-1] == "end"
        assert len(plan["unselected"]) == 2
        orders.add(tuple(plan["order"][:2]))
    assert orders == set(permutations(names, 2))


def test_imported_plan_runs_locally_and_records_actual_exposure():
    data = instrument()
    shuffle(data)
    survey = import_qsf(data).as_survey(strict=True)
    replies = {name: name for name in survey.question_names}
    results = survey.by(Model("test", canned_response=replies)).run(
        n=3,
        cache=False,
        disable_remote_inference=True,
        disable_remote_cache=True,
        progress_bar=False,
    )
    assert len(results) == 3
    for row in results:
        assert row.answer == replies
        record = row["randomization"]
        assert record["planned_block_order"]
        assert record["planned_question_order"] == record["exposure_order"]


@pytest.mark.parametrize(
    "settings",
    [
        {"SubSet": 2, "Count": 3},
        {"SubSet": 2, "EvenPresentation": True},
        {"EvenPresentation": "unknown"},
    ],
)
def test_unsupported_flow_draw_keeps_diagnostic(settings):
    data = instrument()
    root = data["SurveyElements"][-1]["Payload"]
    root["Flow"] = [randomizer(root["Flow"], **settings)]
    report = import_qsf(data)
    assert any(d.feature == "Randomizer" for d in report.diagnostics)
    assert report.survey.question_order["blocks"] == []


@pytest.mark.parametrize(
    "field,value",
    [
        ("FixedOrder", ["QIDa", "{~SubSet~}"]),
        ("Undisplayed", ["QIDc"]),
        ("QuestionsPerPage", "-2"),
        ("TotalRandSubset", 0),
        ("RandomSubSet", ["QIDa", "QIDa", "QIDc"]),
        ("RandomSubSet", [{}, "QIDb", "QIDc"]),
        ("QuestionsPerPage", True),
    ],
)
def test_unsupported_question_layout_stays_reviewable(field, value):
    data = instrument([["a", "b", "c"]])
    options = set_options(data, ["a", "b", "c"], 2)
    options["Randomization"]["Advanced"][field] = value
    report = import_qsf(data)
    assert any(d.feature == "RandomizeQuestions" for d in report.diagnostics)
    assert report.survey.question_order["blocks"] == []
    assert report.survey.question_sampling is None


@pytest.mark.parametrize("mode,count", [("RandomWithXPerPage", 3), ("RandomWithOnlyX", 2)])
def test_basic_block_draw_serves_the_authored_count_on_one_page(mode, count, tmp_path):
    data = instrument([["a", "b", "c"]])
    settings = {"QuestionsPerPage": 0, "FixedOrder": ["QIDold"]}
    if mode == "RandomWithOnlyX":
        settings["TotalRandSubset"] = str(count)
    block = data["SurveyElements"][-2]["Payload"][0]
    block["Options"] = {"RandomizeQuestions": mode, "Randomization": {"Advanced": settings}}
    block["BlockElements"].insert(1, {"Type": "Page Break"})
    original = deepcopy(data)
    report = import_qsf(data)
    survey = report.as_survey(strict=True)
    assert data == original
    path = tmp_path / "basic.ep"
    survey.save(str(path))
    survey = Survey.load(str(path))
    sequences = set()
    for seed in range(40):
        plan = survey.draw_question_plan(order_seed=seed, sampling_seed=seed)
        args = {"order": plan["order"], "unselected": plan["unselected"]}
        first = survey.next_group(**args)
        sequences.add(tuple(first["question_names"]))
        assert survey.next_group(first["group_name"], **args)["is_end"]
    assert sequences == set(permutations(("a", "b", "c"), count))


def test_omitted_root_type_in_legacy_exports_keeps_the_block_draw():
    data = instrument([["a", "b", "c"]])
    root = data["SurveyElements"][-1]["Payload"]
    del root["Type"]
    data["SurveyElements"][-2]["Payload"][0]["Options"] = {
        "RandomizeQuestions": "RandomWithXPerPage",
        "Randomization": {"Advanced": {"QuestionsPerPage": 0}},
    }
    report = import_qsf(data)
    report.as_survey(strict=True)
    assert report.source.flow.type == "root" and "Type" not in root
    assert report.survey.question_order["blocks"][0]["questions"] == ["a", "b", "c"]
    root["Flow"] = [{"Flow": root["Flow"]}]
    assert import_qsf(data).source.flow.children[0].type == "unknown"


@pytest.mark.parametrize("mode", ["RandomWithOnlyX", "Advanced"])
def test_one_of_n_blocks_draw_independently_after_reload(tmp_path, mode):
    data = instrument([["a", "b"], ["c", "d", "e"]])
    for index, block in enumerate(data["SurveyElements"][-2]["Payload"]):
        if mode == "Advanced":
            names = ["a", "b"] if index == 0 else ["c", "d", "e"]
            layout = set_options(data, names, 1, index=index)["Randomization"]["Advanced"]
            layout["FixedOrder"] = {"3": "{~SubSet~}"}
            if index == 0:
                layout.pop("QuestionsPerPage")
            else:
                layout["QuestionsPerPage"] = 0
            continue
        block["Options"] = {
            "RandomizeQuestions": "RandomWithOnlyX",
            "Randomization": {"Advanced": {"QuestionsPerPage": 0, "TotalRandSubset": 1}},
        }
    data["SurveyElements"].append({"Element": "SO", "Payload": {"QuestionsPerPage": "1"}})
    report = import_qsf(data)
    assert [d.feature for d in report.diagnostics] == ["SurveyOptions"]
    survey = report.survey
    path = tmp_path / "independent.ep"
    survey.save(str(path))
    survey = Survey.load(str(path))
    first, second = [a["draw"] for a in report.assignments if a["kind"] == "uniform_page_sample"]
    for i, left in enumerate(("a", "b")):
        for j, right in enumerate(("c", "d", "e")):
            answers = {first + ".answer": (i + .5) / 2, second + ".answer": (j + .5) / 3}
            page = survey.next_group(answers=answers)
            sequence = []
            while not page["is_end"]:
                sequence.extend(page["question_names"])
                page = survey.next_group(page["group_name"], answers=answers)
            assert sequence == [first, left, second, right]


def test_subset_that_fits_one_page_stays_on_one_page():
    data = instrument([["a", "b", "c"]])
    options = set_options(data, ["a", "b", "c"], 2)
    options["Randomization"]["Advanced"]["QuestionsPerPage"] = "2"
    report = import_qsf(data)
    assert report.diagnostics == []
    survey = Survey.from_dict(report.survey.to_dict())
    for seed in range(6):
        plan = survey.draw_question_plan(order_seed=seed, sampling_seed=seed)
        args = {"order": plan["order"], "unselected": plan["unselected"]}
        first = survey.next_group(**args)
        assert first["question_names"] == plan["order"] and len(plan["order"]) == 2
        assert survey.next_group(first["group_name"], **args)["is_end"]


def test_multiple_pools_draw_independently_after_reload():
    data = instrument([["a", "b"], ["c", "d"]])
    set_options(data, ["a", "b"], 1)
    set_options(data, ["c", "d"], 1, index=1)
    report = import_qsf(data)
    assert not report.diagnostics
    survey = Survey.from_dict(report.survey.to_dict())
    seen = set()
    for seed in range(32):
        plan = survey.draw_question_plan(sampling_seed=seed, order_seed=3)
        assert plan["order"] == plan["sampled"]
        assert set(plan["unselected"]) == set(survey.question_names) - set(plan["order"])
        seen.add(tuple(plan["order"]))
    assert seen == {(x, y) for x in "ab" for y in "cd"}


def test_single_question_pages_keep_their_sample_alongside_a_timed_draw():
    from tests.surveys.test_qsf_page_timers import source

    data = instrument([["a", "b"], ["c", "d"]])
    first = set_options(data, ["a", "b"], 1)["Randomization"]["Advanced"]
    first.update(QuestionsPerPage=0, FixedOrder=["QID3", "{~SubSet~}"])
    set_options(data, ["c", "d"], 1, index=1)
    block = data["SurveyElements"][-2]["Payload"][0]
    block["BlockElements"].append({"Type": "Question", "QuestionID": "QID3"})
    data["SurveyElements"].append(
        {"Element": "SQ", "PrimaryAttribute": "QID3", "Payload": source()[2]}
    )
    report = import_qsf(data)
    assert report.survey.question_sampling["eligible_questions"] == ["c", "d"]
    assert report.humanize_schema["survey"]["page_timers"] == [report.page_timers[0]["timer"]]
    survey = Survey.from_dict(report.survey.to_dict())
    outcomes = set()
    for seed in range(32):
        plan = survey.draw_question_plan(sampling_seed=seed, order_seed=1)
        page = survey.next_group(order=plan["order"], unselected=plan["unselected"])
        assert page["group_name"] == report.page_timers[0]["timer"]["page"]["group"]
        assert page["question_names"] == plan["order"][:1]
        outcomes.add(tuple(plan["order"]))
    assert outcomes == {(x, y) for x in "ab" for y in "cd"}


def test_dependency_rejection_preserves_original_pages_and_no_policy():
    data = instrument([["a", "b"]])
    set_options(data, ["a", "b"])
    data["SurveyElements"][-2]["Payload"][0]["BlockElements"].insert(
        1, {"Type": "Page Break"}
    )
    data["SurveyElements"][0]["Payload"].update(
        QuestionType="MC",
        Selector="SAVR",
        ChoiceOrder=["1", "2"],
        Choices={"1": {"Display": "yes"}, "2": {"Display": "no"}},
    )
    data["SurveyElements"][1]["Payload"]["DisplayLogic"] = {
        "Type": "BooleanExpression",
        "0": {
            "Type": "If",
            "0": {
                "Type": "Expression",
                "LogicType": "Question",
                "QuestionID": "QIDa",
                "ChoiceLocator": "q://QIDa/SelectableChoice/1",
                "Operator": "Selected",
            },
        },
    }
    report = import_qsf(data)
    assert any(
        d.feature == "RandomizeQuestions" and "permitted order" in d.message
        for d in report.diagnostics
    )
    assert report.survey.question_order["blocks"] == []
    assert len(report.survey.question_groups) == 2


@pytest.mark.parametrize("even", [False, True])
def test_sample_inside_whole_block_order(even, tmp_path):
    data = instrument()
    set_options(data, ["a1", "a2"], 1)
    shuffle(data)
    data["SurveyElements"][-1]["Payload"]["Flow"][0]["EvenPresentation"] = even
    report = import_qsf(data)
    survey = report.as_survey(strict=True)
    path = tmp_path / "nested.ep"
    survey.save(str(path))
    loaded = Survey.load(str(path))
    seen = set()
    for seed in range(64):
        plan = loaded.draw_question_plan(sampling_seed=seed, order_seed=seed)
        assert survey.draw_question_plan(sampling_seed=seed, order_seed=seed) == plan
        assert len(plan["sampled"]) == len(plan["unselected"]) == 1
        order = plan["order"]
        assert len(order) == 4
        assert order.index("b1") + 1 == order.index("b2")
        assert set(order) == {*plan["sampled"], "b1", "b2", "c"}
        seen.add(tuple(order))
    assert len(seen) == 12
    results = loaded.by(Model("test", canned_response="ok")).run(
        n=3, cache=False, disable_remote_inference=True,
        disable_remote_cache=True, progress_bar=False,
    )
    for row in results:
        record = row["randomization"]
        assert record["planned_question_order"] == record["exposure_order"]
        assert len(record["exposure_order"]) == 4
        assert len(record["unselected_questions"]) == 1


def test_conditional_shuffle_retains_review_and_obeys_branch():
    from tests.surveys.test_qsf_stratified_allocation import branch

    data = instrument([["start"], ["a", "b"], ["end"]])
    elements = data["SurveyElements"]
    elements[0]["Payload"].update(
        QuestionType="MC", Selector="SAVR", ChoiceOrder=["1", "2"],
        Choices={"1": {"Display": "yes"}, "2": {"Display": "no"}},
    )
    elements[1]["Payload"]["Language"] = {"DE": {"QuestionText": "Frage"}}
    flow = elements[-1]["Payload"]["Flow"]
    flow[1] = branch("QIDstart", 1, [flow[1]], "FL_guard")
    set_options(data, ["a", "b"], index=1)
    report = import_qsf(data)
    assert [d.feature for d in report.diagnostics] == ["Language"]
    survey = Survey.from_dict(report.survey.to_dict())
    seen = set()
    for seed in range(12):
        order = survey.draw_question_plan(order_seed=seed)["order"]
        seen.add(order[1])
        for answer, expected in [("yes", order[1]), ("no", "end")]:
            item = survey.next_question_with_instructions(
                "start", {"start": answer}, order=order
            )
            assert item.question_name == expected
    assert seen == {"a", "b"}


def test_sampled_local_run_records_unselected_and_exposed_questions():
    data = instrument([["a", "b", "c"], ["end"]])
    set_options(data, ["a", "b", "c"], 2)
    survey = import_qsf(data).as_survey(strict=True)
    results = survey.by(Model("test", canned_response="ok")).run(
        n=3,
        cache=False,
        disable_remote_inference=True,
        disable_remote_cache=True,
        progress_bar=False,
    )
    for row in results:
        record = row["randomization"]
        assert len(record["exposure_order"]) == 3
        assert record["planned_question_order"] == record["exposure_order"]
        assert record["exposure_order"][-1] == "end"
        assert sum(row.answer.get(name) == "ok" for name in ["a", "b", "c"]) == 2


@pytest.mark.parametrize("sample", [False, True])
def test_strict_cli_saves_supported_native_policy(tmp_path, sample):
    data = instrument()
    if sample:
        set_options(data, ["a1", "a2"], 1)
    else:
        shuffle(data)
    source, dest = tmp_path / "source.qsf", tmp_path / "import.ep"
    source.write_text(json.dumps(data))
    result = CliRunner().invoke(
        app, ["surveys", "import-qsf", str(source), "--output", str(dest), "--strict"]
    )
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["data"]["requires_review"] is False
    loaded = Survey.load(str(dest))
    assert loaded.question_order["blocks"]
    report = json.loads((tmp_path / "import.ep.qsf-report.json").read_text())
    assert report["assignments"][0]["kind"] == (
        "question_order" if sample else "block_order"
    )


@pytest.mark.parametrize("field_type", ["String", "Nominal"])
@pytest.mark.parametrize(("even", "method"), [(True, "balanced"), (False, "randomize")])
def test_initial_field_rows_are_an_attachment(tmp_path, field_type, even, method):
    from edsl import ScenarioList

    data = instrument(groups=(("followup",),))
    data["SurveyElements"][0]["Payload"][
        "QuestionText"
    ] = "Name something ${e://Field/color}."
    root = data["SurveyElements"][-1]["Payload"]
    rows = [{"arm": "01", "color": "red"}, {"arm": "02", "color": "blue"}]
    children = [
        {
            "Type": "EmbeddedData",
            "EmbeddedData": [
                {"Field": k, "Value": v, "VariableType": field_type}
                for k, v in row.items()
            ],
        }
        for row in rows
    ]
    draw = randomizer(children, SubSet=1, EvenPresentation=even)
    (block,) = root["Flow"]
    branch = {
        "Type": "Branch",
        "FlowID": "FL_gate",
        "Flow": [block],
        "BranchLogic": {
            "Type": "BooleanExpression",
            "0": {
                "Type": "If",
                "0": {
                    "Type": "Expression",
                    "LogicType": "EmbeddedField",
                    "LeftOperand": "arm",
                    "Operator": "EqualTo",
                    "RightOperand": "01",
                },
            },
        },
    }
    root["Flow"] = [draw, branch]
    report = import_qsf(data)
    assert [dict(row) for row in report.scenario_list] == rows
    question = report.survey["followup"]
    assert question.question_text == "Name something {{ scenario['color'] }}."
    assert not any(d.feature == "PipedText" for d in report.diagnostics)
    assert report.scenario_list_method == method
    with pytest.raises(ValueError, match="attached ScenarioList"):
        report.as_survey()
    results = (
        report.survey.by(ScenarioList.from_dict(report.scenario_list.to_dict()))
        .by(Model("test", canned_response="yes"))
        .run(
            cache=False,
            disable_remote_inference=True,
            disable_remote_cache=True,
            progress_bar=False,
            stop_on_exceptions=True,
        )
    )
    assert [
        (r.answer["qsf_arm"], r.answer["qsf_color"], r.answer.get("followup"))
        for r in results
    ] == [("01", "red", "yes"), ("02", "blue", None)]
    assert "Name something red." in results[0]["prompt"]["followup_user_prompt"].text
    qsf = tmp_path / "source.qsf"
    qsf.write_text(json.dumps(data))
    destination = tmp_path / "survey.ep"
    run = CliRunner().invoke(
        app, ["surveys", "import-qsf", str(qsf), "--output", str(destination)]
    )
    assert run.exit_code == 0, run.output
    saved = json.loads((tmp_path / "survey.ep.qsf-report.json").read_text())
    assert saved["scenario_list_method"] == method
    assert [dict(row) for row in ScenarioList.from_dict(saved["scenario_list"])] == rows
    data["SurveyElements"][0]["Payload"][
        "QuestionText"
    ] = "Unknown ${e://Field/external}."
    assert any(d.feature == "PipedText" for d in import_qsf(data).diagnostics)
    data["SurveyElements"][0]["Payload"]["DataExportTag"] = "color"
    colliding = import_qsf(data)
    assert colliding.questions[0]["edsl_names"] == ["color_2"]
    assert (
        colliding.survey.by(colliding.scenario_list).scenarios
        == colliding.scenario_list
    )
    children[0]["EmbeddedData"][0]["VariableType"] = "MultiValueNominal"
    assert import_qsf(data).scenario_list is None
    children[0]["EmbeddedData"][0]["VariableType"] = field_type
    root["Flow"] = [block, draw, branch]
    assert import_qsf(data).scenario_list is None
    root["Flow"] = [draw, branch]
    children[0]["EmbeddedData"][0]["Value"] = "${q://QID1/ChoiceGroup/SelectedChoices}"
    assert import_qsf(data).scenario_list is None


def test_archive_keeps_unused_questions_out_of_the_live_survey(tmp_path):
    data = instrument(groups=(("active",), ("old", "removed"), ("legacy",)))
    blocks = next(e["Payload"] for e in data["SurveyElements"] if e["Element"] == "BL")
    flow = next(e["Payload"] for e in data["SurveyElements"] if e["Element"] == "FL")
    flow["Flow"] = [flow["Flow"][0]]
    blocks[2]["Type"] = "Trash"
    blocks[2]["BlockElements"].append({"Type": "Question", "QuestionID": "QIDactive"})
    blocks[1]["BlockElements"].pop()
    removed = next(
        e["Payload"]
        for e in data["SurveyElements"]
        if e.get("PrimaryAttribute") == "QIDremoved"
    )
    removed["QuestionType"] = "Captcha"

    ordinary = import_qsf(data)
    report = import_qsf(data, include_archived_questions=True)
    assert ordinary.archived_questions is None
    assert report.survey.to_dict() == ordinary.survey.to_dict()
    assert report.diagnostics == ordinary.diagnostics
    assert report.humanize_schema == ordinary.humanize_schema
    assert report.survey.question_names == ["active"]
    bank = report.archived_questions
    assert bank.survey.question_names == ["old", "legacy"]
    rows = {r["qid"]: r for r in bank.questions}
    assert rows["QIDold"]["locations"] == [
        {"scope": "unused block", "block_id": "BL_1"}
    ]
    assert rows["QIDlegacy"]["locations"] == [{"scope": "trash", "block_id": "BL_2"}]
    assert rows["QIDremoved"]["locations"] == [{"scope": "unplaced", "block_id": None}]
    assert rows["QIDremoved"]["edsl_names"] == []
    assert bank.humanize_schema is None
    assert any(d.source_id == "QIDremoved" for d in bank.diagnostics)
    path = tmp_path / "archive.ep"
    bank.survey.save(str(path), sync_coop=False)
    assert (
        Survey.git.load(str(path), sync_coop=False).to_dict() == bank.survey.to_dict()
    )
    source, target = tmp_path / "archive.qsf", tmp_path / "live.json"
    source.write_text(json.dumps(data))
    command = CliRunner().invoke(
        app,
        [
            "surveys",
            "import-qsf",
            str(source),
            "-o",
            str(target),
            "--include-archived-questions",
        ],
    )
    assert command.exit_code == 0, command.output
    saved = json.loads((tmp_path / "live.json.qsf-report.json").read_text())
    assert saved["archived_questions"]["questions"] == bank.questions
    assert (
        Survey.from_dict(saved["archived_questions"]["survey"]).to_dict()
        == bank.survey.to_dict()
    )


def test_archive_keeps_turnstile_settings_with_the_correct_survey(tmp_path):
    data = instrument(groups=(("live_verify",), ("old_verify",)))
    for element in data["SurveyElements"][:2]:
        element["Payload"].update(QuestionType="Captcha", Selector="V2")
    data["SurveyElements"][-1]["Payload"]["Flow"].pop()
    source = tmp_path / "verification.qsf"
    source.write_text(json.dumps(data))
    output = tmp_path / "live.ep"
    command = CliRunner().invoke(
        app,
        [
            "surveys",
            "import-qsf",
            str(source),
            "-o",
            str(output),
            "--include-archived-questions",
        ],
    )
    # The ordinary CLI guard still requires publication with Humanize.
    assert command.exit_code != 0 and not output.exists()
    saved = json.loads((tmp_path / "live.ep.qsf-report.json").read_text())
    for document, name in [
        (saved, "live_verify"),
        (saved["archived_questions"], "old_verify"),
    ]:
        assert document["humanize_schema"] == {
            "questions": {name: {"human_verification": "turnstile"}}
        }
        restored = Survey.from_dict(document["survey"])
        assert restored.question_names == [name]
        assert restored[name].question_type == "survey_message"


@pytest.mark.parametrize(
    "case",
    [
        None,
        "missing block",
        "nested sample",
        "omitted matrix",
        "omitted message",
        "script",
    ],
)
def test_even_full_order_timer_requires_an_executable_page_order(tmp_path, case):
    from tests.surveys.test_qsf_page_timers import source

    data = instrument()
    blocks = data["SurveyElements"][-2]["Payload"]
    root = data["SurveyElements"][-1]["Payload"]
    data["SurveyElements"][0]["Payload"]["Validation"] = {
        "Settings": {"ForceResponse": "ON", "ForceResponseType": "ON"}
    }
    matrix = data["SurveyElements"][0]["Payload"]
    matrix.update(
        QuestionType="Matrix",
        Selector="Likert",
        SubSelector="SingleAnswer",
        Choices={"1": {"Display": "First"}, "2": {"Display": "Second"}},
        Answers={"1": {"Display": "Low"}, "2": {"Display": "High"}},
    )
    if case == "omitted matrix":
        matrix["Answers"] = {}
    elif case == "omitted message":
        data["SurveyElements"][1]["Payload"].update(
            QuestionType="DB", Selector="TB", QuestionText=""
        )
    elif case == "script":
        matrix["QuestionJS"] = (
            "Qualtrics.SurveyEngine.addOnload(function(){this.hideNextButton();});"
        )
    _, _, timer_source = source()
    blocks[1]["BlockElements"].append({"Type": "Question", "QuestionID": "QID3"})
    if case == "missing block":
        root["Flow"].append({"Type": "Block", "ID": "missing", "FlowID": "FL_missing"})
    elif case == "nested sample":
        set_options(data, ["a1", "a2"], 1)
    root["Flow"] = [randomizer(root["Flow"], EvenPresentation=True)]
    data["SurveyElements"].insert(
        0, {"Element": "SQ", "PrimaryAttribute": "QID3", "Payload": timer_source}
    )
    report = import_qsf(data)
    assert any(d.feature == "Validation" for d in report.diagnostics)
    if case != "omitted matrix":
        assert any(
            d.feature == "Matrix" and d.category == "question_content"
            for d in report.diagnostics
        )
    if case not in (None, "nested sample"):
        assert report.humanize_schema is None
        assert "unresolved block order" in report.page_timers[0]["reason"]
        return

    path = tmp_path / "even-order.ep"
    report.survey.save(str(path))
    survey = Survey.load(str(path))
    (timer,) = report.humanize_schema["survey"]["page_timers"]
    orders = set()
    for seed in range(96):
        plan = survey.draw_question_plan(sampling_seed=seed, order_seed=seed)
        order = plan["order"]
        group = None
        pages = []
        for _ in range(4):
            page = survey.next_group(group, order=order, unselected=plan["unselected"])
            if page["is_end"]:
                break
            group = page["group_name"]
            members = tuple(page["question_names"])
            assert (timer["page"]["group"] == group) == (members == ("b1", "b2"))
            pages.append(members)
        assert page["is_end"]
        a = ("a1", "a2")
        if case == "nested sample":
            assert len(plan["sampled"]) == 1
            assert set(plan["sampled"] + plan["unselected"]) == set(a)
            a = tuple(plan["sampled"])
        assert sorted(pages) == [a, ("b1", "b2"), ("c",)]
        orders.add(tuple(pages))
    assert len(orders) == (12 if case == "nested sample" else 6)


@pytest.mark.parametrize("count", [None, 2])
def test_one_question_per_page_draws_preserve_other_timed_groups(tmp_path, count):
    from tests.surveys.test_qsf_page_timers import source

    data = instrument([["a", "b", "c"], ["read"]])
    set_options(data, ["a", "b", "c"], count)
    _, _, raw = source()
    data["SurveyElements"][-2]["Payload"][1]["BlockElements"].append(
        {"Type": "Question", "QuestionID": raw["QuestionID"]}
    )
    data["SurveyElements"].insert(
        0, {"Element": "SQ", "PrimaryAttribute": raw["QuestionID"], "Payload": raw}
    )
    report = import_qsf(data)
    (timer,) = report.humanize_schema["survey"]["page_timers"]
    path = str(tmp_path / "random-pages.ep")
    report.survey.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    observed = set()
    for seed in range(64):
        plan = survey.draw_question_plan(order_seed=seed, sampling_seed=seed)
        current = None
        visited = []
        for _ in range(5):
            group = survey.next_group(
                current, order=plan["order"], unselected=plan["unselected"]
            )
            if group["is_end"]:
                break
            current = group["group_name"]
            (item,) = group["question_names"]
            assert (current == timer["page"]["group"]) == (item == "read")
            visited.append(item)
        assert group["is_end"] and visited == plan["order"]
        assert visited[-1] == "read"
        observed.add(tuple(visited[:-1]))
    assert observed == set(permutations(("a", "b", "c"), count or 3))


@pytest.mark.parametrize("with_draw", [False, True])
def test_initial_fixed_fields_survive_attachment_and_control_routing(
    tmp_path, with_draw
):
    from edsl import ScenarioList

    data = instrument(groups=(("followup",), ("skipped",)))
    root = data["SurveyElements"][-1]["Payload"]
    first, second = root["Flow"]
    literal = {
        "Type": "EmbeddedData",
        "FlowID": "FL_site",
        "EmbeddedData": [
            {"Field": "site", "Type": "Custom", "Value": "007"},
            {"Field": "external", "Type": "Recipient"},
        ],
    }

    def gated(block, operator):
        return {
            "Type": "Branch",
            "Flow": [block],
            "BranchLogic": {
                "Type": "BooleanExpression",
                "0": {
                    "Type": "If",
                    "0": {
                        "Type": "Expression",
                        "LogicType": "EmbeddedField",
                        "LeftOperand": "site",
                        "Operator": operator,
                        "RightOperand": "007",
                    },
                },
            },
        }

    arms = [
        {"Type": "EmbeddedData", "EmbeddedData": [{"Field": "arm", "Value": arm}]}
        for arm in ["01", "02"]
    ]
    draw = randomizer(arms, SubSet=1, EvenPresentation=True)
    root["Flow"] = (
        [literal]
        + ([draw] if with_draw else [])
        + [
            gated(first, "EqualTo"),
            gated(second, "NotEqualTo"),
        ]
    )
    data["SurveyElements"][0]["Payload"]["QuestionText"] = "Site ${e://Field/site}"
    report = import_qsf(data)
    assert report.scenario_list_method == (
        "balanced" if with_draw else "single_scenario"
    )
    assert [dict(row) for row in report.scenario_list] == (
        [{"site": "007", "arm": "01"}, {"site": "007", "arm": "02"}]
        if with_draw
        else [{"site": "007"}]
    )
    assert any(
        d.source_id == "FL_site" and "recipient" in d.message
        for d in report.diagnostics
    )
    survey_path, rows_path = (str(tmp_path / p) for p in ("survey.ep", "rows.ep"))
    report.survey.save(survey_path, sync_coop=False)
    report.scenario_list.save(rows_path, sync_coop=False)
    survey = Survey.git.load(survey_path, sync_coop=False)
    rows = ScenarioList.git.load(rows_path, sync_coop=False)
    results = (
        survey.by(rows)
        .by(Model("test", canned_response="ok"))
        .run(
            cache=False,
            disable_remote_inference=True,
            disable_remote_cache=True,
            progress_bar=False,
            stop_on_exceptions=True,
        )
    )
    for result, row in zip(results, rows):
        assert result.answer["qsf_site"] == "007"
        assert (
            result.answer["followup"] == "ok" and result.answer.get("skipped") is None
        )
        assert "Site 007" in result["prompt"]["followup_user_prompt"].text
        if with_draw:
            assert result.answer["qsf_arm"] == row["arm"]
    assert len(results) == len(rows)


@pytest.mark.parametrize(
    "variant", ["later", "overwritten", "expression", "hidden", "numeric", "script"]
)
def test_nonconstant_embedded_writes_are_not_initial_scenario_values(variant):
    from copy import deepcopy

    data = instrument(groups=(("live",),))
    root = data["SurveyElements"][-1]["Payload"]
    node = {
        "Type": "EmbeddedData",
        "FlowID": "FL_code",
        "EmbeddedData": [{"Field": "site", "Value": "01"}],
    }
    (block,) = root["Flow"]
    root["Flow"] = [node, block]
    if variant == "later":
        root["Flow"] = [block, node]
    elif variant == "overwritten":
        root["Flow"].append(deepcopy(node))
    elif variant == "expression":
        node["EmbeddedData"][0]["Value"] = "$e{1 + 1}"
    elif variant == "script":
        data["SurveyElements"][0]["Payload"][
            "QuestionJS"
        ] = "Qualtrics.SurveyEngine.setEmbeddedData(nameFromInput, newValue);"
    elif variant == "hidden":
        node["EmbeddedData"][0]["DataVisibility"] = ["Private"]
    else:
        node["EmbeddedData"][0]["VariableType"] = "Scale"
    assert import_qsf(data).scenario_list is None


@pytest.mark.parametrize("at_entry", [True, False])
def test_full_embedded_shuffle_keeps_the_order_and_last_assignment(tmp_path, at_entry):
    from edsl import ScenarioList

    data = instrument(groups=(("intro",), ("followup",)))
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    ids = ["FL_alpha", "FL_beta", "FL_gamma"]
    writes = [
        {"code": "01", "color": "red"},
        {"code": "02", "color": "red"},
        {"code": "01", "color": "blue"},
    ]
    if not at_entry:
        del writes[1]["color"]
    children = [
        {
            "Type": "EmbeddedData",
            "FlowID": flow_id,
            "EmbeddedData": [
                {"Field": key, "Type": "Custom", "Value": value}
                for key, value in row.items()
            ],
        }
        for flow_id, row in zip(ids, writes)
    ]
    flow.insert(0 if at_entry else 1, randomizer(children, EvenPresentation=True))
    report = import_qsf(data)
    (plan,) = report.assignments
    path = str(tmp_path / "survey.ep")
    report.survey.save(path, sync_coop=False)
    saved = Survey.git.load(path, sync_coop=False)
    if at_entry:
        assert (
            report.scenario_list_method == "randomize"
            and len(report.scenario_list) == 3
        )
        rows = ScenarioList.from_dict(report.scenario_list.to_dict())
    else:
        assert report.scenario_list is None
    for order in permutations(ids):
        pool = ids.copy()
        answers = {}
        if at_entry:
            pool.remove(order[-1])
            answers["scenario"] = next(
                row for row in rows if row[plan["last_writer_field"]] == order[-1]
            )
        for name, flow_id in zip(plan["order_draws"], order):
            answers[name] = {"answer": (pool.index(flow_id) + 0.5) / len(pool)}
            pool.remove(flow_id)
        order_name = plan["write_order"]
        answers[order_name] = saved[order_name].answer_question_directly(answers)
        assert answers[order_name]["answer"] == "|".join(order)
        expected = {}
        for flow_id in order:
            expected.update(writes[ids.index(flow_id)])
        for key, name in plan["fields"].items():
            assert (
                saved[name].answer_question_directly(answers)["answer"] == expected[key]
            )

    for malformed in ("duplicate_id", "external_writer", "dynamic"):
        bad = deepcopy(data)
        nodes = bad["SurveyElements"][-1]["Payload"]["Flow"]
        group = next(n for n in nodes if n["Type"] == "BlockRandomizer")
        if malformed == "duplicate_id":
            group["Flow"][0]["FlowID"] = group["Flow"][1]["FlowID"]
        elif malformed == "external_writer":
            nodes.append(deepcopy(group["Flow"][0]))
        else:
            group["Flow"][0]["EmbeddedData"][0]["Value"] = "${e://Field/external}"
        assert not any("write_order" in a for a in import_qsf(bad).assignments)


@pytest.mark.parametrize(
    "script, placement, attached",
    [
        ("this.hideNextButton();", "unused", True),
        ("Qualtrics.SurveyEngine.setEmbeddedData('site', 'new');", "trash", True),
        ("this.hideNextButton();", "nested", False),
        ("this.hideNextButton();", "shared", False),
        ("// The author left this empty.\n/* nothing */", "live", True),
        (
            "Qualtrics.SurveyEngine.addOnReady(function() { /* empty */ });",
            "live",
            True,
        ),
        (
            "Qualtrics.SurveyEngine.addOnload(function(){ // comment\n });\n"
            "Qualtrics.SurveyEngine.addOnUnload(function(){});",
            "live",
            True,
        ),
        (
            "Qualtrics.SurveyEngine.addOnReady(function(){ this.hideNextButton(); });",
            "live",
            False,
        ),
        ("// empty\u2028this.hideNextButton();", "live", False),
        ("/* unclosed comment", "live", False),
        ('"https://example.org"; changeField();', "live", False),
        ("Qualtrics.SurveyEngine.addOnReady(function(){}); run();", "live", False),
    ],
)
def test_scripts_only_guard_fields_when_their_code_can_run(script, placement, attached):
    data = instrument(groups=(("first",), ("other",)))
    elements = data["SurveyElements"]
    blocks, root = elements[-2]["Payload"], elements[-1]["Payload"]
    first, second = root["Flow"]
    root["Flow"] = [
        {"Type": "EmbeddedData", "EmbeddedData": [{"Field": "site", "Value": "001"}]},
        first,
    ]
    if placement == "nested":
        root["Flow"].append({"Type": "Group", "Flow": [second]})
    if placement == "shared":
        blocks[0]["BlockElements"].extend(blocks[1]["BlockElements"])
    if placement == "trash":
        blocks[1]["Type"] = "Trash"
    question = elements[0 if placement == "live" else 1]["Payload"]
    question["QuestionJS"] = script
    report = import_qsf(data, include_archived_questions=True)
    assert (report.scenario_list is not None) == attached
    if attached:
        assert report.scenario_list[0]["site"] == "001"
    assert question["QuestionJS"] == script
    if placement in ("unused", "trash"):
        assert any(
            d.feature == "QuestionJS" for d in report.archived_questions.diagnostics
        )


@pytest.mark.parametrize("even", [False, True])
@pytest.mark.parametrize("at_entry", [False, True])
def test_one_arm_writes_only_its_own_fields(tmp_path, even, at_entry):
    from edsl import ScenarioList

    data = instrument(groups=(("intro",), ("follow",)))
    data["SurveyElements"][1]["Payload"][
        "QuestionText"
    ] = "Values: ${e://Field/a} / ${e://Field/b}"
    root = data["SurveyElements"][-1]["Payload"]
    inputs = {
        "Type": "EmbeddedData",
        "FlowID": "FL_in",
        "EmbeddedData": [{"Type": "Recipient", "Field": "b"}],
    }
    alternatives = [{"a": "01", "both": "left"}, {"b": "02", "both": "right"}]
    arms = [
        {
            "Type": "EmbeddedData",
            "FlowID": f"FL_write{i}",
            "EmbeddedData": [
                {"Type": "Custom", "Field": k, "Value": v} for k, v in row.items()
            ],
        }
        for i, row in enumerate(alternatives)
    ]
    draw = randomizer(arms, SubSet=1, EvenPresentation=even)
    intro, follow = root["Flow"]
    root["Flow"] = (
        [inputs, draw, intro, follow] if at_entry else [inputs, intro, draw, follow]
    )
    report = import_qsf(data, allocation_scope="sparse_test")
    path = str(tmp_path / "survey.ep")
    report.survey.save(path)
    survey = Survey.load(path)
    (plan,) = [p for p in report.assignments if p.get("fields")]
    if at_entry:
        row_path = str(tmp_path / "treatment.ep")
        report.scenario_list.save(row_path, sync_coop=False)
        rows = ScenarioList.load(row_path)
        assert [dict(row) for row in rows] == alternatives
        assert report.scenario_list_method == ("balanced" if even else "randomize")
        results = (
            survey.by(rows)
            .by(Model("test", canned_response="ok"))
            .run(
                cache=False,
                disable_remote_inference=True,
                disable_remote_cache=True,
                stop_on_exceptions=True,
                progress_bar=False,
            )
        )
        assert {
            (r.answer[plan["fields"]["a"]], r.answer[plan["fields"]["b"]])
            for r in results
        } == {("01", ""), ("", "02")}
    else:
        assert report.scenario_list is None
    for i, row in enumerate(alternatives):
        incoming = {"b": "contact"}
        context = {"scenario": incoming | row if at_entry else incoming}
        if not at_entry:
            draw_name = plan.get("question") or plan["draw"]
            context[draw_name] = {"answer": str(i) if even else (i + 0.5) / 2}
        actual = {
            field: survey[name].answer_question_directly(context)["answer"]
            for field, name in plan["fields"].items()
        }
        assert actual == {"a": "", **incoming, **row}


def test_unbalanced_draw_keeps_grouped_and_shuffled_alternatives():
    data = instrument([["a"], ["b"], ["c"], ["d"], ["end"]])
    root = data["SurveyElements"][-1]["Payload"]
    a, b, c, d, end = root["Flow"]
    group = {"Type": "Group", "FlowID": "FL_group", "Flow": [c, d]}
    root["Flow"] = [
        randomizer([randomizer([a, b], "FL_shuffle"), group], SubSet=1),
        end,
    ]
    report = import_qsf(data)
    assert not report.diagnostics
    survey = Survey.from_dict(report.survey.to_dict())
    (draw,) = [p["draw"] for p in report.assignments if "draw" in p]
    seen = set()
    for seed in range(16):
        order = survey.draw_question_plan(order_seed=seed)["order"]
        for index, value in enumerate((0.25, 0.75)):
            current = survey.next_group(order=order)
            visible = []
            while not current["is_end"]:
                visible.extend(n for n in current["question_names"] if n != draw)
                current = survey.next_group(
                    current["group_name"], {draw: value}, order=order
                )
            assert visible[-1] == "end"
            if index == 0:
                assert sorted(visible[:-1]) == ["a", "b"]
                seen.add(tuple(visible[:-1]))
            else:
                assert visible[:-1] == ["c", "d"]
    assert seen == {("a", "b"), ("b", "a")}


def test_nested_unbalanced_draw_is_unanswered_in_the_other_arm():
    data = instrument([["a"], ["b"], ["c"], ["end"]])
    root = data["SurveyElements"][-1]["Payload"]
    a, b, c, end = root["Flow"]
    root["Flow"] = [
        randomizer([randomizer([a, b], "FL_inner", SubSet=1), c], SubSet=1),
        end,
    ]
    report = import_qsf(data)
    assert not report.diagnostics
    survey = Survey.from_dict(report.survey.to_dict())
    draws = {p["flow_id"]: p["draw"] for p in report.assignments if "draw" in p}
    for outer, inner, expected in [
        (0.75, None, "c"),
        (0.25, 0.75, "b"),
        (0.25, 0.25, "a"),
    ]:
        answers = {draws["FL_order"]: outer}
        if inner is not None:
            answers[draws["FL_inner"]] = inner
        page = survey.next_group()
        visible = []
        while not page["is_end"]:
            visible.extend(page["question_names"])
            page = survey.next_group(page["group_name"], answers)
        assert [n for n in visible if n not in draws.values()] == [expected, "end"]
        assert (draws["FL_inner"] in visible) == (inner is not None)


def test_full_shuffle_filters_branch_and_visits_one_inner_alternative():
    from tests.surveys.test_qsf_stratified_allocation import branch

    data = instrument([["entry"], ["a"], ["b"], ["conditional"], ["fixed"], ["end"]])
    question = data["SurveyElements"][0]["Payload"]
    question.update(
        QuestionType="MC",
        Selector="SAVR",
        Choices={"1": {"Display": "Yes"}, "2": {"Display": "No"}},
        ChoiceOrder=[1, 2],
    )
    root = data["SurveyElements"][-1]["Payload"]
    entry, a, b, optional, fixed, end = root["Flow"]
    root["Flow"] = [
        entry,
        randomizer(
            [
                randomizer([a, b], "FL_inner", SubSet=1),
                branch("QIDentry", 1, [optional], "FL_optional"),
                fixed,
            ]
        ),
        end,
    ]
    report = import_qsf(data)
    assert not report.diagnostics
    survey = Survey.from_dict(report.survey.to_dict())
    (inner,) = [p["draw"] for p in report.assignments if p.get("flow_id") == "FL_inner"]
    observed = set()
    for seed in range(30):
        order = survey.draw_question_plan(order_seed=seed)["order"]
        for entry in ("Yes", "No"):
            for value in (0.25, 0.75):
                answers = {"entry": entry, inner: value}
                page = survey.next_group(order=order)
                visited = []
                while not page["is_end"]:
                    visited.extend(n for n in page["question_names"] if n != inner)
                    page = survey.next_group(page["group_name"], answers, order=order)
                assert visited[0] == "entry" and visited[-1] == "end"
                expected = ["a" if value < 0.5 else "b", "fixed"]
                if entry == "Yes":
                    expected.append("conditional")
                assert sorted(visited[1:-1]) == sorted(expected)
                observed.add(tuple(visited[1:-1]))
    assert len(observed) == 2 * (6 + 2)


@pytest.mark.parametrize(
    "unsupported", ["unresolved branch", "side effect", "unequal draw"]
)
def test_composite_shuffle_only_accepts_known_members_and_eligibility(unsupported):
    from tests.surveys.test_qsf_stratified_allocation import branch

    data = instrument([["a"], ["b"], ["c"], ["end"]])
    root = data["SurveyElements"][-1]["Payload"]
    a, b, c, end = root["Flow"]
    conditional = branch("QIDexternal", 1, [c], "FL_unknown")
    if unsupported == "side effect":
        child = {
            "Type": "Group",
            "FlowID": "FL_action",
            "Flow": [c, {"Type": "WebService", "FlowID": "FL_call"}],
        }
    elif unsupported == "unequal draw":
        child = randomizer([a, b, c], "FL_subset", SubSet=2)
    else:
        child = conditional
    root["Flow"] = [randomizer([randomizer([a, b], "FL_inner", SubSet=1), child]), end]
    report = import_qsf(data)
    assert any(
        d.source_id == "FL_order" and d.feature == "Randomizer"
        for d in report.diagnostics
    )
    assert all(p.get("source_id") != "FL_order" for p in report.assignments)


@pytest.mark.parametrize(
    "policy, needs_review",
    [
        ({"TotalRandSubset": ""}, False),
        ({"TotalRandSubset": "1"}, True),
        ({"TotalRandSubset": "", "Unrecognized": "on"}, True),
    ],
)
def test_empty_choice_subset_without_an_enabled_draw_keeps_source_order(
    policy, needs_review
):
    from tests.surveys.test_qsf_import import instrument

    data = instrument()
    data["SurveyElements"][1]["Payload"]["Randomization"] = policy
    report = import_qsf(data)
    assert (
        any(
            d.feature == "Randomization" and d.source_id == "QID1"
            for d in report.diagnostics
        )
        == needs_review
    )
    question = report.survey["consent"]
    assert question.question_options == ["Oui", "Non"]
    assert question.option_sample_size is None


@pytest.mark.parametrize("subset", [False, True])
def test_indexed_question_pool_matches_the_list_form_after_reload(subset):
    data = instrument([("first", "second", "third")])
    options = set_options(data, ["first", "second", "third"], size=2 if subset else None)
    source = deepcopy(data)
    layout = options["Randomization"]["Advanced"]
    key = "RandomSubSet" if subset else "RandomizeAll"
    layout[key] = {"10": "QIDthird", "7": "QIDsecond", "0": "QIDfirst"}
    baseline = import_qsf(source).as_survey(strict=True)
    actual = Survey.from_dict(import_qsf(data).as_survey(strict=True).to_dict())
    for seed in range(16):
        seeds = {"order_seed": seed, "sampling_seed": seed}
        assert actual.draw_question_plan(**seeds) == baseline.draw_question_plan(**seeds)


def test_indexed_singleton_preserves_its_fixed_slot_in_a_shuffled_flow():
    data = instrument([("a", "b"), ("c",)])
    shuffle(data)
    options = set_options(data, ["a", "b"])
    layout = options["Randomization"]["Advanced"]
    layout.update(
        FixedOrder={"12": "QIDa", "2": "{~Randomized~}"},
        RandomizeAll={"8": "QIDb"},
        QuestionsPerPage=0,
        TotalRandSubset=0,
    )
    report = import_qsf(data)
    survey = Survey.from_dict(report.as_survey(strict=True).to_dict())
    orders = {tuple(survey.draw_question_plan(order_seed=s)["order"]) for s in range(12)}
    assert orders == {("b", "a", "c"), ("c", "b", "a")}


def test_invalid_indexed_pool_key_keeps_the_question_order_under_review():
    data = instrument([("a", "b")])
    layout = set_options(data, ["a", "b"])["Randomization"]["Advanced"]
    layout["RandomizeAll"] = {"first": "QIDa", "second": "QIDb"}
    report = import_qsf(data)
    assert any(d.feature == "RandomizeQuestions" for d in report.diagnostics)
    assert not report.survey.question_order["blocks"]


@pytest.mark.parametrize("even", [False, True])
def test_question_metadata_preserves_shuffle_and_review_findings(even):
    data = instrument()
    shuffle(data)
    elements = data["SurveyElements"]
    elements[-1]["Payload"]["Flow"][0]["EvenPresentation"] = even
    elements[0]["Payload"]["Language"] = {"DE": {"QuestionText": "Frage"}}
    elements[2]["Payload"]["GradingData"] = [{"Answer": "yes", "Points": 1}]
    report = import_qsf(data)
    assert {(d.source_id, d.feature) for d in report.diagnostics} == {
        ("QIDa1", "Language"), ("QIDb1", "GradingData")
    }
    with pytest.raises(ValueError):
        report.as_survey(strict=True)
    reopened = Survey.from_dict(report.survey.to_dict())
    blocks = [("a1", "a2"), ("b1", "b2"), ("c",)]
    orders = set()
    for seed in range(64):
        plan = reopened.draw_question_plan(order_seed=seed)
        assert plan == report.survey.draw_question_plan(order_seed=seed)
        orders.add(tuple(plan["order"]))
    assert orders == {sum(p, ()) for p in permutations(blocks)}


def test_question_metadata_does_not_mask_untranslated_display_logic():
    data = instrument()
    shuffle(data)
    first = data["SurveyElements"][0]["Payload"]
    first["Language"] = {"DE": {"QuestionText": "Frage"}}
    first["DisplayLogic"] = {"Type": "Unsupported"}
    report = import_qsf(data)
    assert {"Language", "DisplayLogic", "Randomizer"} <= {
        d.feature for d in report.diagnostics
    }
    assert not report.assignments


@pytest.mark.parametrize("kind,selector,policy", [
    ("DB", "TB", {"Type": "All", "Advanced": None, "TotalRandSubset": ""}),
    ("TE", "SL", {"Type": "All", "EvenPresentation": False}),
    ("TE", "SL", {"TotalRandSubset": ""}),
    ("Slider", "HSLIDER", {"Type": "All", "ConsistentScaleReversal": False}),
])
def test_empty_choice_order_preserves_the_surrounding_shuffle(kind, selector, policy):
    data = instrument([["first"], ["second"]])
    shuffle(data)
    raw = data["SurveyElements"][0]["Payload"]
    raw.update(QuestionType=kind, Selector=selector, Randomization=policy)
    if kind == "Slider":
        raw.update(
            Choices={"8": {"Display": "rating"}}, ChoiceOrder=[8],
            Configuration={"CSSliderMin": 0, "CSSliderMax": 10, "NumDecimals": 0},
        )
    original = deepcopy(data)
    report = import_qsf(data)
    assert data == original
    assert not any(d.feature in ("Randomization", "Randomizer") for d in report.diagnostics)
    survey = Survey.from_dict(report.survey.to_dict())
    if kind == "Slider":
        assert report.slider_settings["first"]["format"]["max"] == 10
    assert {
        tuple(survey.draw_question_plan(order_seed=seed)["order"])
        for seed in range(20)
    } == {("first", "second"), ("second", "first")}


@pytest.mark.parametrize("setting", [
    {"EvenPresentation": True}, {"ConsistentScaleReversal": True},
    {"Advanced": {"Undisplayed": ["8"]}}, {"TotalRandSubset": "1"},
    {"Type": "ScaleReversal"}, {"UnknownSetting": False},
])
def test_nontrivial_choice_policy_on_text_still_requires_review(setting):
    data = instrument([["first"], ["second"]])
    shuffle(data)
    data["SurveyElements"][0]["Payload"]["Randomization"] = {"Type": "All", **setting}
    report = import_qsf(data)
    assert {"Randomizer", "Randomization"} <= {d.feature for d in report.diagnostics}


def grouped_fields():
    data = instrument((("intro",), ("left",), ("right",)))
    root = data["SurveyElements"][-1]["Payload"]
    for question in data["SurveyElements"][1:3]:
        question["Payload"]["QuestionText"] += " ${e://Field/phrase}"
    arms = [
        {
            "Type": "Group",
            "Description": "Condition",
            "FlowID": f"FL_arm_{i}",
            "Flow": [
                {
                    "Type": "EmbeddedData",
                    "FlowID": f"FL_fields_{i}",
                    "EmbeddedData": [
                        {"Field": "condition", "Value": f"0{i}"},
                        {"Field": "phrase", "Value": phrase},
                    ],
                }
            ],
        }
        for i, phrase in enumerate(("first", "second"))
    ]
    intro, *blocks = root["Flow"]
    draw = randomizer(arms, "FL_fields", SubSet=1)
    del draw["EvenPresentation"]
    root["Flow"] = [draw, intro, randomizer(blocks, "FL_order")]
    return data, root["Flow"], arms


def test_grouped_literal_rows_at_entry_preserve_tuples_and_the_next_shuffle():
    data, _, _ = grouped_fields()
    report = import_qsf(data)
    assert not report.diagnostics
    assert report.scenario_list_method == "randomize"
    assert [(r["condition"], r["phrase"]) for r in report.scenario_list] == [
        ("00", "first"),
        ("01", "second"),
    ]
    assert [p["kind"] for p in report.assignments] == ["scenario_list", "block_order"]
    assert report.source.flow.children[0].children[0].id == "FL_arm_0"
    for name in ("left", "right"):
        assert "scenario['phrase']" in report.survey[name].question_text


@pytest.mark.parametrize("at_entry", [True, False])
def test_grouped_literal_rows_draw_once_at_the_randomizer(at_entry):
    data, flow, arms = grouped_fields()
    # A direct write may be a sibling of a grouped write.
    arms[1] = arms[1]["Flow"][0]
    if not at_entry:
        flow[0], flow[1] = flow[1], flow[0]
    report = import_qsf(data, attach_random_rows=not at_entry)
    assert not report.diagnostics
    assert report.scenario_list is None
    assignment, order = report.assignments
    assert order["kind"] == "block_order"
    survey = report.survey
    draw = assignment["draw"]
    assert survey.question_names.index(draw) == (0 if at_entry else 1)
    for value, expected in [(0.0, ("00", "first")), (0.5, ("01", "second"))]:
        answers = {draw: {"answer": value}}
        assert (
            tuple(
                survey[assignment["fields"][key]].answer_question_directly(answers)[
                    "answer"
                ]
                for key in ("condition", "phrase")
            )
            == expected
        )


@pytest.mark.parametrize("unsupported", ["group", "extra", "field", "writer"])
def test_grouped_literal_draw_preserves_unresolved_flow(unsupported):
    data, flow, arms = grouped_fields()
    write = arms[0]["Flow"][0]
    if unsupported == "group":
        arms[0]["BranchLogic"] = {"Type": "BooleanExpression"}
    elif unsupported == "extra":
        arms[0]["Flow"].append({"Type": "EndSurvey", "FlowID": "FL_early"})
    elif unsupported == "field":
        write["EmbeddedData"][0]["FlowOnly"] = True
    else:
        flow.append(dict(write, FlowID="FL_later"))
    report = import_qsf(data)
    assert report.scenario_list is None
    assert any(
        d.feature == "Randomizer" and d.source_id == "FL_fields"
        for d in report.diagnostics
    )


@pytest.mark.parametrize("one_of_one", [False, True])
def test_single_grouped_default_is_not_a_random_assignment(one_of_one):
    data, flow, arms = grouped_fields()
    if one_of_one:
        del arms[1:]
    else:
        flow[0] = arms[0]
    report = import_qsf(data)
    assert not report.diagnostics
    assert report.scenario_list_method == "single_scenario"
    assert [dict(row) for row in report.scenario_list] == [
        {"condition": "00", "phrase": "first"}
    ]
    assert [a["kind"] for a in report.assignments] == ["scenario_list", "block_order"]
    assert "scenario['phrase']" in report.survey["right"].question_text


def test_full_subset_permutations_keep_fixed_prompts_on_each_page(tmp_path):
    data = instrument([["intro", "a", "b", "header", "c"], ["finish"]])
    layout = set_options(data, ["a", "b", "c"], 3)["Randomization"]["Advanced"]
    layout.update(
        QuestionsPerPage="3",
        FixedOrder=["QIDintro", "{~SubSet~}", "{~SubSet~}", "QIDheader", "{~SubSet~}"],
    )
    report = import_qsf(data)
    path = tmp_path / "pages.ep"
    report.as_survey(strict=True).git.save(path)
    survey = Survey.git.load(path, sync_coop=False)
    seen = set()
    for seed in range(50):
        plan = survey.draw_question_plan(order_seed=seed)
        assert not plan["unselected"]
        order = plan["order"]
        first = survey.next_group(order=order)
        second = survey.next_group(first["group_name"], order=order)
        assert first["question_names"][0] == "intro"
        assert second["question_names"][0] == "header"
        assert survey.next_group(second["group_name"], order=order)["question_names"] == ["finish"]
        seen.add(tuple(first["question_names"][1:] + second["question_names"][1:]))
    assert seen == set(permutations(["a", "b", "c"]))


@pytest.mark.parametrize("case", ["partial", "duplicate", "missing"])
def test_invalid_or_partial_multi_page_subset_is_not_a_full_permutation(case):
    data = instrument([["intro", "a", "b", "c"]])
    layout = set_options(data, ["a", "b", "c"], 3)["Randomization"]["Advanced"]
    layout["QuestionsPerPage"] = 2
    layout["FixedOrder"].insert(0, "QIDintro")
    if case == "partial":
        layout["TotalRandSubset"] = 2
        layout["FixedOrder"].pop()
    elif case == "duplicate":
        layout["RandomSubSet"][2] = "QIDb"
    else:
        layout["FixedOrder"].pop()
    report = import_qsf(data)
    assert any(d.feature == "RandomizeQuestions" for d in report.diagnostics)
    assert not report.survey.question_order["blocks"]


def positioned_bank(size=1, *, balanced=False):
    data = instrument([["intro", "lead", "a", "b", "c", "tail", "end"]])
    opts = set_options(data, ["c", "a", "b"], 1)["Randomization"]
    opts["EvenPresentation"] = balanced
    opts["Advanced"].update(
        FixedOrder=["QIDintro", "QIDlead", "{~SubSet~}", "QIDtail", "QIDend"],
        QuestionsPerPage=size,
    )
    return data


@pytest.mark.parametrize("size", [1, 2, 3, 4])
@pytest.mark.parametrize("balanced", [True, False])
def test_sample_gate_precedes_its_page_and_preserves_later_pages(size, balanced):
    data = positioned_bank(size, balanced=balanced)
    original = deepcopy(data)
    report = import_qsf(data, allocation_scope="study")
    assert data == original and not report.diagnostics
    plan, = report.assignments
    gate = plan["question" if balanced else "draw"]
    survey = Survey.from_dict(report.survey.to_dict())
    for index, choice in enumerate("abc"):
        answers = {gate + ".answer": "QID" + choice if balanced else (index + .5) / 3}
        pages = []
        page = survey.next_group(answers=answers)
        while not page["is_end"]:
            pages.append(page["question_names"])
            page = survey.next_group(page["group_name"], answers=answers)
        visible = ["intro", "lead", choice, "tail", "end"]
        expected = [visible[i:i + size] for i in range(0, len(visible), size)]
        expected.insert(2 // size, [gate])
        assert pages == expected


def test_positioned_balance_uses_persistent_allocator(tmp_path):
    from collections import Counter
    from tests.surveys.test_qsf_balanced_allocation import run

    data = positioned_bank(2, balanced=True)
    assert not import_qsf(data).assignments
    report = import_qsf(data, allocation_scope="study")
    plan, = report.assignments
    path = str(tmp_path / "sample.ep")
    report.survey.save(path)
    survey = Survey.load(path)
    results = run(survey, [f"reader-{i}" for i in range(6)])
    assert Counter(r.answer[plan["question"]] for r in results) == dict.fromkeys(plan["alternatives"], 2)
    for row in results:
        chosen = row.answer[plan["question"]]
        assert all(row.answer[name] == "ok" for name in ("intro", "lead", "tail", "end"))
        assert [name for name in "abc" if row.answer.get(name)] == plan["alternatives"][chosen]


@pytest.mark.parametrize("change", [
    {"RandomSubSet": ["QIDa", "QIDa", "QIDb"]},
    {"RandomSubSet": ["QIDa", "QIDb", "QIDunknown"]},
    {"Undisplayed": ["QIDa"]}, {"TotalRandSubset": 2},
])
def test_positioned_bank_requires_exact_slot_and_membership(change):
    data = positioned_bank()
    data["SurveyElements"][-2]["Payload"][0]["Options"]["Randomization"]["Advanced"].update(change)
    report = import_qsf(data)
    assert not report.assignments
    assert any(d.feature == "RandomizeQuestions" for d in report.diagnostics)


@pytest.mark.parametrize("case", ["extra", "fixed", "missing", "subset", "unknown"])
def test_extra_shuffle_slots_require_a_complete_single_pool(case):
    data = instrument([["a", "b", "c"]])
    size = 2 if case == "subset" else None
    layout = set_options(data, ["b", "c", "a"], size)["Randomization"]["Advanced"]
    slots = layout["FixedOrder"]
    if case == "missing":
        slots.pop()
    else:
        slots.extend([slots[0], slots[0]])
    if case == "fixed":
        slots[-1] = "QIDa"
    if case == "unknown":
        layout["RandomizeAll"][0] = "QIDold"
    original = deepcopy(data)
    report = import_qsf(data)
    assert data == original
    if case != "extra":
        assert any(d.feature == "RandomizeQuestions" for d in report.diagnostics)
        assert not report.survey.question_order["blocks"]
        return
    survey = Survey.from_dict(report.as_survey(strict=True).to_dict())
    assert sorted(survey.question_groups.values()) == [(0, 0), (1, 1), (2, 2)]
    orders = {tuple(survey.draw_question_plan(order_seed=i)["order"]) for i in range(100)}
    assert len(orders) == 6 and all(sorted(order) == ["a", "b", "c"] for order in orders)


@pytest.mark.parametrize("sample", [True, False])
def test_nps_export_note_preserves_randomization(sample):
    data = instrument()
    data["SurveyElements"][0]["Payload"].update(
        QuestionType="MC",
        Selector="NPS",
        Choices=[{"Display": str(n)} for n in range(11)],
        ChoiceOrder=list(range(11)),
        ColumnLabels=[{"Display": "Recommend"}],
    )
    if sample:
        set_options(data, ["a1", "a2"], size=1)
    else:
        shuffle(data)
    report = import_qsf(data)
    survey = report.as_survey(strict=True)
    assert report.questions[0]["notes"]
    orders = {tuple(survey.draw_question_plan(order_seed=i)["order"]) for i in range(64)}
    assert len(orders) == (2 if sample else 6)


def deleted_slot_source():
    data = instrument([["intro", "a", "b", "end"], ["other"]])
    options = set_options(data, ["a", "b", "99"])
    options["Randomization"]["Advanced"].update(
        FixedOrder=["QIDintro", *(["{~Randomized~}"] * 4), "QIDend"],
        QuestionsPerPage=0, TotalRandSubset=0,
    )
    shuffle(data)
    return data


@pytest.mark.parametrize("trash", [False, True])
def test_contiguous_one_page_draw_drops_only_deleted_slots(trash):
    source = deleted_slot_source()
    if trash:
        deleted = instrument([["99"]])["SurveyElements"][0]
        source["SurveyElements"].insert(0, deleted)
        source["SurveyElements"][-2]["Payload"].append({
            "ID": "BL_trash", "Type": "Trash",
            "BlockElements": [{"Type": "Question", "QuestionID": "QID99"}],
        })
    before = deepcopy(source)
    report = import_qsf(source)
    assert not report.diagnostics
    assert source == before
    survey = Survey.from_dict(report.survey.to_dict())
    seen = set()
    for seed in range(48):
        order = survey.draw_question_plan(order_seed=seed)["order"]
        start = order.index("intro")
        assert order[start + 3] == "end"
        assert set(order[start + 1:start + 3]) == {"a", "b"}
        assert order.index("other") in (0, 4)
        seen.add(tuple(order))
    assert len(seen) == 4


@pytest.mark.parametrize("case", ["split", "missing", "elsewhere", "duplicate", "pages", "unused"])
def test_ambiguous_extra_slots_require_review(case):
    source = deleted_slot_source()
    layout = source["SurveyElements"][-2]["Payload"][0]["Options"]["Randomization"]["Advanced"]
    if case == "split":
        layout["FixedOrder"][0], layout["FixedOrder"][1] = layout["FixedOrder"][1], "QIDintro"
    elif case == "missing":
        layout["RandomizeAll"].remove("QIDb")
    elif case == "elsewhere":
        layout["RandomizeAll"][-1] = "QIDother"
    elif case == "duplicate":
        layout["RandomizeAll"][-1] = "QIDa"
    elif case == "pages":
        layout["QuestionsPerPage"] = 3
    else:
        source["SurveyElements"].insert(0, instrument([["99"]])["SurveyElements"][0])
    report = import_qsf(source)
    assert any(d.feature == "RandomizeQuestions" for d in report.diagnostics)
    assert not report.survey.question_order["blocks"]


def test_independent_draws_validate_once_and_replay_like_separate_orders(monkeypatch):
    data = instrument([(n,) for n in "abcdef"])
    root = data["SurveyElements"][-1]["Payload"]
    children = root["Flow"]
    root["Flow"] = [
        randomizer(children[:3], "FL_first", SubSet=2),
        randomizer(children[3:], "FL_second"),
    ]
    calls = []
    validate = Survey._validate_question_order

    def record(self, plan):
        if plan.get("block_order"):
            calls.append(len(plan["block_order"]))
        return validate(self, plan)

    with monkeypatch.context() as m:
        m.setattr(Survey, "_validate_question_order", record)
        report = import_qsf(data)
    assert report.diagnostics == []
    assert calls == [2]
    survey = report.as_survey(strict=True)
    expected = import_qsf(instrument([(n,) for n in "abcdef"])).survey
    for order in report.assignments:
        expected.randomize_block_order(
            order["name"], order["blocks"], sample_size=order.get("sample_size")
        )
    assert survey.question_order == expected.question_order
    for seed in range(12):
        seeds = dict(order_seed=seed, sampling_seed=seed)
        assert survey.draw_question_plan(**seeds) == expected.draw_question_plan(**seeds)


def test_invalid_batch_keeps_original_order_and_reports_failed_draw(monkeypatch):
    from edsl.surveys.exceptions import SurveyError

    survey = import_qsf(instrument([(n,) for n in "abcdef"])).survey
    survey.randomize_block_order("initial", {"x": ["a"], "y": ["b"]})
    initial = deepcopy(survey.question_order)
    good = ("new", {"i": ["c"], "j": ["d"]}, None)
    for bad in [good, ("invalid", {"u": ["e"], "v": ["missing"]}, None)]:
        with pytest.raises(SurveyError):
            survey._add_block_orders([good, bad])
        assert survey.question_order == initial

    data = instrument([(n,) for n in "abcd"])
    root = data["SurveyElements"][-1]["Payload"]
    children = root["Flow"]
    root["Flow"] = [
        randomizer(children[:2], "FL_first"),
        randomizer(children[2:], "FL_second"),
    ]
    validate = Survey._validate_question_order

    def reject_second(self, plan):
        if len(plan.get("block_order", [])) == 2:
            raise SurveyError("incompatible second draw")
        return validate(self, plan)

    monkeypatch.setattr(Survey, "_validate_question_order", reject_second)
    report = import_qsf(data)
    assert [a["source_id"] for a in report.assignments] == ["FL_first"]
    assert len(report.survey.question_order["block_order"]) == 1
    assert any(
        d.source_id == "FL_second" and "incompatible second draw" in d.message
        for d in report.diagnostics
    )


def repeated_shuffle():
    data = instrument([["a", "b", "c"], ["end"]])
    block = data["SurveyElements"][-2]["Payload"][0]
    block["Options"] = {
        "RandomizeQuestions": "RandomWithXPerPage",
        "Randomization": {"Advanced": {"QuestionsPerPage": "0", "FixedOrder": ["QIDold"]}},
    }
    block["BlockElements"].append(dict(block["BlockElements"][0]))
    return data, block


def test_repeated_shuffle_keeps_a_separate_answer_for_every_position(tmp_path):
    data, block = repeated_shuffle()
    original = deepcopy(data)
    report = import_qsf(data)
    assert data == original
    survey = report.as_survey(strict=True)
    path = tmp_path / "repeated.ep"
    survey.git.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    shuffle, = [a for a in report.assignments if "source_placements" in a]
    assert shuffle["source_placements"] == ["QIDa", "QIDb", "QIDc", "QIDa"]
    names = shuffle["questions"]
    assert names == survey.question_names[:-1]
    assert len(set(names)) == 4 and [survey[n].question_text for n in names] == ["a", "b", "c", "a"]
    shown = set()
    for seed in range(200):
        plan = survey.draw_question_plan(order_seed=seed)
        first = survey.next_group(order=plan["order"])
        shown.add(tuple(first["question_names"]))
        assert plan["order"][-1] == "end"
    assert shown == set(permutations(names))


@pytest.mark.parametrize("case", ["subset", "pages", "display", "timing", "script", "skip", "balanced"])
def test_ambiguous_repeated_slots_stay_in_review(case):
    data, block = repeated_shuffle()
    options = block["Options"]
    raw = data["SurveyElements"][0]["Payload"]
    if case == "subset":
        options["RandomizeQuestions"] = "RandomWithOnlyX"
        options["Randomization"]["Advanced"]["TotalRandSubset"] = 2
    elif case == "pages":
        options["Randomization"]["Advanced"]["QuestionsPerPage"] = 1
    elif case == "display":
        raw["DisplayLogic"] = {"Type": "BooleanExpression"}
    elif case == "script":
        raw["QuestionJS"] = "alert(1)"
    elif case == "skip":
        block["BlockElements"][0]["SkipLogic"] = [{"Condition": "Selected"}]
    elif case == "balanced":
        options["Randomization"]["EvenPresentation"] = True
    else:
        raw.update(QuestionType="Timing", Selector="PageTimer")
    report = import_qsf(data, allocation_scope="check")
    assert any(d.feature == "RandomizeQuestions" for d in report.diagnostics)
    assert not any("source_placements" in a for a in report.assignments)


@pytest.mark.parametrize("feature", ["PipedText", "Randomization", "DefaultChoices"])
@pytest.mark.parametrize("count", [2, 3])
def test_question_review_preserves_only_the_surrounding_draw(feature, count):
    data = instrument()
    payload = data["SurveyElements"][0]["Payload"]
    if feature == "PipedText":
        payload["QuestionText"] = "Earlier answer: ${q://QIDmissing/ChoiceTextEntryValue}"
    else:
        payload.update(QuestionType="MC", Selector="SAVR", ChoiceOrder=[1, 2],
                       Choices={"1": {"Display": "A"}, "2": {"Display": "B"}})
        payload[feature] = ({"Type": "Advanced", "Advanced": None}
                            if feature == "Randomization" else {"3": {"Selected": True}})
    shuffle(data)
    data["SurveyElements"][-1]["Payload"]["Flow"][0]["SubSet"] = count
    report = import_qsf(data)
    assert {d.feature for d in report.diagnostics} == {feature}
    with pytest.raises(ValueError, match=feature):
        report.as_survey(strict=True)
    plan, = [a for a in report.assignments if a["kind"] == "block_order"]
    assert plan["question_reviews"] == [{"qid": "QIDa1", "feature": feature}]
    survey = Survey.from_dict(report.survey.to_dict())
    blocks = [("a1", "a2"), ("b1", "b2"), ("c",)]
    orders = {tuple(survey.draw_question_plan(order_seed=i, sampling_seed=i)["order"])
              for i in range(64)}
    assert orders == {sum(p, ()) for p in permutations(blocks, count)}


def test_unresolved_question_eligibility_still_blocks_the_outer_draw():
    data = instrument()
    shuffle(data)
    payload = data["SurveyElements"][0]["Payload"]
    payload.update(QuestionText="${q://QIDmissing/ChoiceTextEntryValue}",
                   DisplayLogic={"Type": "Unknown"})
    report = import_qsf(data)
    assert {"Randomizer", "PipedText", "DisplayLogic"} <= {d.feature for d in report.diagnostics}
    assert not report.survey.question_order.get("block_order")


@pytest.mark.parametrize("conflict", [None, "indexed", "unknown", "unreferenced", "dynamic"])
def test_single_essay_answer_with_old_form_order(conflict):
    data = instrument([["a1"], ["a2"], ["other"]])
    elements = data["SurveyElements"]
    essay = elements[0]["Payload"]
    essay.update(Selector="ESTB", Randomization="All", ChoiceOrder=[1, 2], Choices={
        str(i): dict(Display=str(i), TextEntry="on", TextEntryLength="Essay") for i in (1, 2)
    })
    follow = elements[1]["Payload"]
    follow["QuestionText"] = "You wrote ${q://QIDa1/ChoiceTextEntryValue}"
    if conflict == "indexed":
        follow["QuestionText"] += " ${q://QIDa1/ChoiceTextEntryValue/2}"
    elif conflict == "unreferenced":
        follow["QuestionText"] = "Follow-up"
    elif conflict == "unknown":
        essay["Choices"]["1"]["Logic"] = True
    elif conflict == "dynamic":
        essay["DynamicChoices"] = True
    flow = elements[-1]["Payload"]["Flow"]
    flow[:] = [randomizer([
        {"Type": "Group", "FlowID": "essay", "Flow": flow[:2]}, flow[2]
    ])]
    report = import_qsf(data)
    assert essay["Randomization"] == "All"
    rows = [a for a in report.assignments if a.get("kind") == "inactive_essay_order"]
    if conflict:
        assert not rows
        assert any(d.feature == "Randomization" for d in report.diagnostics)
    else:
        assert rows == [dict(kind="inactive_essay_order", source_id="QIDa1", choice_ids=[1, 2])]
        assert {d.feature for d in report.diagnostics}.isdisjoint({"Randomization", "Randomizer"})
        assert report.survey["a2"].render({"a1": {"answer": "literal"}}).question_text == "You wrote literal"


def test_answer_pipe_split_across_inert_editor_spans():
    from edsl.interop.qsf.piping import pipe_text

    binding = {("QID1", "ChoiceTextEntryValue", None): "entry"}
    split = '${q://QID1/</span><span style="color:red">ChoiceTextEntryValue}'
    plain = "${q://QID1/ChoiceTextEntryValue}"
    expected = pipe_text(plain, binding, prompt=True)
    assert "entry.answer" in expected and "verbatim" in expected
    assert pipe_text(split, binding, prompt=True) == expected
    assert pipe_text(split, binding) == split
    assert pipe_text(split, {}, prompt=True) == split
    for untouched in [
        split.replace("color:red", "background:url(x)"),
        split.replace("</span>", ""),
        split.replace("span style", "span onclick"),
        split.replace("ChoiceText", "<br>ChoiceText"),
        "<!--" + split + "-->",
        "<img alt='" + split + "'>",
    ]:
        assert pipe_text(untouched, binding, prompt=True) == untouched


@pytest.mark.parametrize("at_entry", [True, False])
def test_balanced_grouped_fields_keep_arm_ids_and_case_sensitive_tuple(at_entry):
    data, flow, arms = grouped_fields()
    flow[0]["EvenPresentation"] = True
    if not at_entry:
        flow[0], flow[1] = flow[1], flow[0]
    for i, arm in enumerate(arms):
        arm["Flow"][0]["EmbeddedData"].append({"Field": "PHRASE", "Value": str(i)})
    data["SurveyElements"][1]["Payload"]["QuestionText"] += " / ${e://Field/PHRASE}"
    result = import_qsf(data, allocation_scope="experiment")
    assert not result.diagnostics
    plan, order = result.assignments
    assert order["kind"] == "block_order"
    if at_entry:
        assert result.scenario_list_method == "balanced"
        assert [(r["phrase"], r["PHRASE"]) for r in result.scenario_list] == [
            ("first", "0"), ("second", "1"),
        ]
        return
    assert result.scenario_list is None
    assert plan["kind"] == "balanced_allocation"
    assert [arm["flow_id"] for arm in plan["alternatives"]] == ["FL_arm_0", "FL_arm_1"]
    survey = Survey.from_dict(result.survey.to_dict())
    assert survey.question_names.index(plan["question"]) == 1
    for i, phrase in enumerate(("first", "second")):
        context = {plan["question"]: {"answer": str(i)}}
        for key, name in plan["fields"].items():
            context[name] = survey[name].answer_question_directly(context)
            assert context[name]["answer"] == plan["alternatives"][i]["values"][key]
        assert survey["left"].render(context).question_text.endswith(f"{phrase} / {i}")


@pytest.mark.parametrize("unsupported", ["branch", "extra", "no_scope", "writer", "count"])
def test_balanced_grouped_fields_preserve_additional_actions_or_require_review(unsupported):
    data, flow, arms = grouped_fields()
    flow[0]["EvenPresentation"] = True
    flow[0], flow[1] = flow[1], flow[0]
    if unsupported == "branch":
        arms[0]["BranchLogic"] = {"Type": "BooleanExpression"}
    elif unsupported == "extra":
        arms[0]["Flow"].append({"Type": "EndSurvey", "FlowID": "FL_end"})
    elif unsupported == "writer":
        flow.append(dict(arms[0]["Flow"][0], FlowID="FL_other"))
    elif unsupported == "count":
        flow[1]["Count"] = 2
    result = import_qsf(data, allocation_scope=None if unsupported == "no_scope" else "experiment")
    if unsupported == "extra":
        # The general arm compiler must retain the exit after the write.
        first, second = result.assignments[0]["alternatives"]
        assert first["questions"] == ["qsf_end_survey"] and second["questions"] == []
        assert first["fields_flow_ids"] == ["FL_fields_0"]
        return
    assert not any(plan.get("flow_id") == "FL_fields" for plan in result.assignments)
    assert any(d.feature == "Randomizer" and d.source_id == "FL_fields" for d in result.diagnostics)
