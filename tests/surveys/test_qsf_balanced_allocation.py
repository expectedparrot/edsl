from collections import Counter
import json

from click.testing import CliRunner
import pytest

from edsl import Agent, AgentList, Model, Survey, Results
from edsl.__main__ import app
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument, randomizer


def balanced_source():
    data = instrument()
    root = data["SurveyElements"][-1]["Payload"]
    root["Flow"] = [randomizer(root["Flow"], SubSet=1, EvenPresentation=True)]
    return data


def run(survey, ids):
    return (
        survey.by(AgentList([Agent(traits={"respondent_id": rid}) for rid in ids]))
        .by(Model("test", canned_response="ok"))
        .run(
            cache=False,
            disable_remote_inference=True,
            disable_remote_cache=True,
            progress_bar=False,
            stop_on_exceptions=True,
        )
    )


def test_balanced_import_routes_and_saved_package_resumes(tmp_path):
    report = import_qsf(balanced_source(), allocation_scope="study")
    assert report.diagnostics == []
    audit = report.assignments[0]
    assert audit["kind"] == "balanced_allocation"
    assert audit["count_basis"] == "allocation_at_randomizer_entry"
    path = tmp_path / "balanced.ep"
    report.survey.save(str(path))
    survey = Survey.load(str(path))
    assert survey.to_dict() == report.survey.to_dict()
    ids = [f"R{i}" for i in range(9)]
    results = run(survey, ids)
    assert len(results) == 9
    assignments = {}
    for row in results:
        selected = row.answer[audit["question"]]
        assignments[row.agent.traits["respondent_id"]] = selected
        for alternative in audit["alternatives"]:
            for name in alternative["questions"]:
                assert row.answer.get(name) == (
                    "ok" if alternative["alternative"] == selected else None
                )
                assert row["randomization"]["exposure_events"][name]["presented"] == (
                    alternative["alternative"] == selected
                )
    assert Counter(assignments.values()) == {"0": 3, "1": 3, "2": 3}
    rerun = run(Survey.load(str(path)), ids[:3])
    for row in rerun:
        assert (
            row.answer[audit["question"]]
            == assignments[row.agent.traits["respondent_id"]]
        )
    result_path = tmp_path / "results.ep"
    results.save(str(result_path))
    restored = Results.load(str(result_path))
    assert restored.shared_state == results.shared_state
    from edsl.sharedstate import SQLiteStateBackend, SharedStateMap
    from pathlib import Path
    import tempfile

    step = survey._state_before_writes[audit["question"]][0]
    backend = SQLiteStateBackend(
        SharedStateMap(step.definition, state_id=step.state_id),
        Path(tempfile.gettempdir()) / "edsl-shared-state" / f"{step.state_id}.sqlite3",
    )
    state = backend.snapshot("study").state[audit["machine"]]
    assert state["counts"] == {"0": 3, "1": 3, "2": 3}
    assert state["assignments"] == assignments


def test_missing_scope_stays_a_review_finding():
    report = import_qsf(balanced_source())
    assert any("allocation_scope" in d.message for d in report.diagnostics)
    with pytest.raises(ValueError):
        report.as_survey(strict=True)


def test_balanced_subset_with_conflicting_counts_needs_review():
    data = balanced_source()
    data["SurveyElements"][-1]["Payload"]["Flow"][0].update(SubSet=2, Count=1)
    report = import_qsf(data, allocation_scope="study")
    assert any(d.feature == "Randomizer" for d in report.diagnostics)
    assert not report.survey._state_before_writes


def test_cli_opt_in_and_explicit_runtime_requirements(tmp_path):
    source = tmp_path / "source.qsf"
    source.write_text(json.dumps(balanced_source()))
    dest = tmp_path / "balanced.ep"
    result = CliRunner().invoke(
        app,
        [
            "surveys",
            "import-qsf",
            str(source),
            "--allocation-scope",
            "study",
            "--output",
            str(dest),
            "--strict",
        ],
    )
    assert result.exit_code == 0, result.output
    receipt = json.loads(result.output)["data"]
    assert receipt["allocations"][0]["respondent_id_field"] == "respondent_id"
    assert receipt["allocations"][0]["initial_counts"] == "zero"
    assert Survey.load(str(dest))._state_before_writes


def test_allocation_can_precede_exposure_and_resume_does_not_recount():
    report = import_qsf(balanced_source(), allocation_scope="study")
    audit = report.assignments[0]
    interrupted = Survey.from_dict(report.survey.to_dict())
    interrupted.add_stop_rule(audit["question"], "True")
    first = run(interrupted, ["R0"])
    chosen = first[0].answer[audit["question"]]
    assert chosen in {"0", "1", "2"}
    assert all(
        first[0].answer.get(q) is None
        for a in audit["alternatives"]
        for q in a["questions"]
    )
    assert all(
        not first[0]["randomization"]["exposure_events"][q]["presented"]
        for a in audit["alternatives"]
        for q in a["questions"]
    )
    resumed = run(report.survey, ["R0"])
    assert resumed[0].answer[audit["question"]] == chosen
    writes = [
        e for e in resumed.shared_state["bindings"][0]["events"] if e["kind"] == "write"
    ]
    assert writes and all(e["status"] == "noop" for e in writes)
    assert sum(writes[-1]["state"][audit["machine"]]["counts"].values()) == 1


def test_unreached_randomizer_does_not_allocate():
    data = instrument([["intro"], ["a"], ["b"]])
    root = data["SurveyElements"][-1]["Payload"]
    root["Flow"] = [
        root["Flow"][0],
        randomizer(root["Flow"][1:], SubSet=1, EvenPresentation=True),
    ]
    report = import_qsf(data, allocation_scope="study")
    report.survey.add_stop_rule("intro", "True")
    results = run(report.survey, ["R0"])
    assert results[0].answer["intro"] == "ok"
    assert results[0].answer.get(report.assignments[0]["question"]) is None
    assert all(not b["events"] for b in results.shared_state.get("bindings", []))


@pytest.mark.parametrize("traits", [{}, {"respondent_id": ""}, {"respondent_id": None}])
def test_missing_identity_cannot_enter_an_alternative(traits):
    report = import_qsf(balanced_source(), allocation_scope="study")
    results = (
        report.survey.by(Agent(traits=traits))
        .by(Model("test", canned_response="ok"))
        .run(
            cache=False,
            disable_remote_inference=True,
            disable_remote_cache=True,
            progress_bar=False,
            stop_on_exceptions=False,
        )
    )
    assert all(
        row.answer.get(q) is None
        for row in results
        for a in report.assignments[0]["alternatives"]
        for q in a["questions"]
    )
    for binding in (results.shared_state or {}).get("bindings", []):
        for event in binding["events"]:
            if event["kind"] == "write":
                assert event["status"] != "applied"


def test_multiple_randomizers_have_separate_ledgers():
    data = instrument([["a"], ["b"], ["c"], ["d"]])
    root = data["SurveyElements"][-1]["Payload"]
    root["Flow"] = [
        randomizer(root["Flow"][:2], "FL_first", SubSet=1, EvenPresentation=True),
        randomizer(root["Flow"][2:], "FL_second", SubSet=1, EvenPresentation=True),
    ]
    report = import_qsf(data, allocation_scope="study")
    assert report.diagnostics == []
    assert len({a["state_id"] for a in report.assignments}) == 2
    results = run(report.survey, [f"R{i}" for i in range(4)])
    for audit in report.assignments:
        assert Counter(row.answer[audit["question"]] for row in results) == {
            "0": 2,
            "1": 2,
        }


@pytest.mark.parametrize("scope", ["", " ", 42])
def test_invalid_scope(scope):
    with pytest.raises(ValueError, match="allocation_scope"):
        import_qsf(balanced_source(), allocation_scope=scope)


def test_reached_treatment_rows_survive_reload_and_keep_their_source_values(tmp_path):
    data = instrument(groups=(("consent",), ("task",)))
    elements = data["SurveyElements"]
    first, task = [e["Payload"] for e in elements if e["Element"] == "SQ"]
    first.update(
        QuestionType="MC",
        Selector="SAVR",
        Choices={"1": {"Display": "Continue"}, "2": {"Display": "Exit"}},
        ChoiceOrder=["1", "2"],
    )
    elements[-2]["Payload"][0]["BlockElements"][0]["SkipLogic"] = [
        {
            "Condition": "Selected",
            "ChoiceLocator": "q://QIDconsent/SelectableChoice/2",
            "SkipToDestination": "ENDOFSURVEY",
        }
    ]
    task["QuestionText"] = "Assigned ${e://Field/code} (${e://Field/label})."
    rows = [{"code": "01", "label": "Blue"}, {"code": "10", "label": "Green"}]
    arms = [
        {
            "Type": "EmbeddedData",
            "FlowID": f"FL_arm{i}",
            "EmbeddedData": [
                {
                    "Field": key,
                    "Type": "Custom",
                    "VariableType": "Nominal",
                    "Value": val,
                }
                for key, val in row.items()
            ],
        }
        for i, row in enumerate(rows)
    ]
    flow = elements[-1]["Payload"]["Flow"]
    flow.insert(1, randomizer(arms, SubSet=1, EvenPresentation=True))
    assert not import_qsf(data).assignments
    report = import_qsf(data, allocation_scope="reach-test")
    assert report.scenario_list is None
    (audit,) = report.assignments
    assert [a["values"] for a in audit["alternatives"]] == rows
    assert (
        report.survey["task"].question_text
        == "Assigned {{ qsf_code.answer }} ({{ qsf_label.answer }})."
    )
    path = tmp_path / "reached.ep"
    report.survey.save(str(path), sync_coop=False)
    loaded = Survey.git.load(str(path), sync_coop=False)

    def respond(ids, answer):
        model = Model(
            "test", canned_response={"consent": json.dumps(answer), "task": "ok"}
        )
        return (
            loaded.by(AgentList([Agent(traits={"respondent_id": rid}) for rid in ids]))
            .by(model)
            .run(
                cache=False,
                disable_remote_inference=True,
                disable_remote_cache=True,
                progress_bar=False,
                stop_on_exceptions=True,
            )
        )

    stopped = respond(["early"], "Exit")
    assert stopped[0].answer.get(audit["question"]) is None
    assert all(not b["events"] for b in stopped.shared_state["bindings"])
    observed = {}
    for response in respond(["one", "two"], "Continue"):
        index = int(response.answer[audit["question"]])
        values = {key: response.answer[name] for key, name in audit["fields"].items()}
        assert values == rows[index]
        assert response.answer["task"] == "ok"
        observed[response.agent.traits["respondent_id"]] = index
    assert set(observed.values()) == {0, 1}
    again = respond(["one"], "Continue")
    assert int(again[0].answer[audit["question"]]) == observed["one"]
    writes = [
        e for e in again.shared_state["bindings"][0]["events"] if e["kind"] == "write"
    ]
    assert writes[-1]["status"] == "noop"


def grouped_source():
    data = balanced_source()
    draw = data["SurveyElements"][-1]["Payload"]["Flow"][0]
    first, second, third = draw["Flow"]
    draw["Flow"] = [
        {
            "Type": "Group",
            "FlowID": "FL_arm",
            "Flow": [first, {"Type": "Group", "FlowID": "FL_nested", "Flow": [second]}],
        },
        third,
    ]
    return data


def test_balanced_group_is_one_arm_with_ordered_blocks(tmp_path):
    report = import_qsf(grouped_source(), allocation_scope="group_test")
    assert report.diagnostics == []
    (audit,) = report.assignments
    first, second = audit["alternatives"]
    assert first["flow_id"] == "FL_arm"
    assert first["block_ids"] == ["BL_0", "BL_1"]
    assert first["questions"] == ["a1", "a2", "b1", "b2"]
    assert second["block_id"] == "BL_2"
    package = str(tmp_path / "grouped.ep")
    report.survey.save(package)
    results = run(Survey.load(package), ["one", "two", "three", "four"])
    assert Counter(row.answer[audit["question"]] for row in results) == {"0": 2, "1": 2}
    for row in results:
        for arm in (first, second):
            presented = row.answer[audit["question"]] == arm["alternative"]
            for name in arm["questions"]:
                assert (row.answer.get(name) == "ok") == presented


@pytest.mark.parametrize(
    "change", ["empty", "branch", "field", "guarded_group", "autofill", "missing_block"]
)
def test_incomplete_group_never_reserves_a_partial_arm(change):
    data = grouped_source()
    arm = data["SurveyElements"][-1]["Payload"]["Flow"][0]["Flow"][0]
    if change == "empty":
        arm["Flow"][1]["Flow"] = []
    elif change == "autofill":
        arm["Flow"][0]["Autofill"] = ["custom"]
    elif change == "missing_block":
        arm["Flow"][0]["ID"] = "BL_missing"
    elif change == "guarded_group":
        arm["BranchLogic"] = {"Type": "BooleanExpression"}
    else:
        arm["Flow"].append(
            {
                "Type": "Branch" if change == "branch" else "EmbeddedData",
                "FlowID": "FL_extra",
            }
        )
    report = import_qsf(data, allocation_scope="group_test")
    assert any(d.feature == "Randomizer" for d in report.diagnostics)
    assert not report.survey._state_before_writes


def balanced_page_source():
    from tests.surveys.test_qsf_page_timers import shuffled_prompts_page

    data, block, layout = shuffled_prompts_page()
    layout.update(
        RandomSubSet=layout.pop("RandomizeAll"),
        TotalRandSubset=1,
        FixedOrder=["QIDintro", "{~SubSet~}", "QID3", "QIDoutro"],
    )
    block["Options"]["Randomization"]["EvenPresentation"] = True
    return data


def test_even_question_page_allocates_only_on_entry_and_reuses_the_choice(tmp_path):
    data = balanced_page_source()
    form = next(
        e["Payload"]
        for e in data["SurveyElements"]
        if e.get("PrimaryAttribute") == "QIDa"
    )
    form.update(
        Selector="FORM",
        Choices={"1": {"Display": "First"}, "2": {"Display": "Second"}},
        ChoiceOrder=[1, 2],
    )
    flow = next(
        e["Payload"]["Flow"] for e in data["SurveyElements"] if e["Element"] == "FL"
    )
    flow.reverse()
    report = import_qsf(data, allocation_scope="timed_page")
    (assignment,) = report.assignments
    (timer,) = report.humanize_schema["survey"]["page_timers"]
    group = timer["page"]["group"]
    gate = assignment["question"]
    path = str(tmp_path / "even.ep")
    report.survey.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    assert len(assignment["alternatives"]["QIDa"]) == 2
    for qid, members in assignment["alternatives"].items():
        prior = survey.next_group()["group_name"]
        gate_page = survey.next_group(prior)["group_name"]
        page = survey.next_group(gate_page, {gate + ".answer": qid})
        assert page["group_name"] == group
        assert page["question_names"] == ["intro", *members, "outro"]

    stopped = Survey.from_dict(survey.to_dict())
    stopped.add_stop_rule("next_page", "True")
    early = run(stopped, ["early"])
    assert all(not b["events"] for b in early.shared_state.get("bindings", []))
    ids = ["R0", "R1", "R2", "R3"]
    results = run(survey, ids)
    selected = {r.agent.traits["respondent_id"]: r.answer[gate] for r in results}
    assert Counter(selected.values()) == {"QIDa": 2, "QIDb": 2}
    for row in results:
        for qid, members in assignment["alternatives"].items():
            assert all(
                row.answer.get(name) == ("ok" if row.answer[gate] == qid else None)
                for name in members
            )
    resumed = run(Survey.git.load(path, sync_coop=False), ["R0"])
    assert resumed[0].answer[gate] == selected["R0"]
    events = resumed.shared_state["bindings"][0]["events"]
    assert all(e["status"] == "noop" for e in events if e["kind"] == "write")


def test_unreached_balanced_page_inside_a_treatment_arm_keeps_its_counter():
    data = balanced_page_source()
    root = next(e["Payload"] for e in data["SurveyElements"] if e["Element"] == "FL")
    root["Flow"] = [randomizer(root["Flow"], SubSet=1, EvenPresentation=True)]
    report = import_qsf(data, allocation_scope="nested_page")
    page = next(a for a in report.assignments if a["kind"] == "balanced_page_sample")
    results = run(report.survey, [f"reader-{i}" for i in range(8)])
    counts = Counter()
    for row in results:
        chosen = row.answer.get(page["question"])
        if row.answer.get("next_page") is None:
            counts[chosen] += 1
            assert row.answer[page["alternatives"][chosen][0]] == "ok"
        else:
            assert chosen is None and row.answer.get("intro") is None
    assert counts == {"QIDa": 2, "QIDb": 2}


def subset_field_source():
    names = [[f"item_{i}_{value}"] for i in range(4) for value in ("A", "B")]
    data = instrument(names)
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]

    def write(i, value):
        return {
            "Type": "EmbeddedData",
            "FlowID": f"FL_write_{i}_{value}",
            "EmbeddedData": [{"Field": f"item{i}", "Value": value, "Type": "Custom"}],
        }

    conditions = []
    for j, block in enumerate(flow):
        test = {
            "LogicType": "EmbeddedField",
            "Type": "Expression",
            "LeftOperand": f"item{j//2}",
            "Operator": "EqualTo",
            "RightOperand": ("A", "B")[j % 2],
        }
        conditions.append(
            {
                "Type": "Branch",
                "FlowID": f"FL_branch{j}",
                "Flow": [block],
                "BranchLogic": {
                    "Type": "BooleanExpression",
                    "0": {"Type": "If", "0": test},
                },
            }
        )
    flow[:] = [
        *(write(i, "A") for i in range(4)),
        randomizer(
            [write(i, "B") for i in range(4)],
            "FL_subset",
            SubSet=2,
            EvenPresentation=True,
        ),
        randomizer(conditions, "FL_pages", SubSet=4, EvenPresentation=True),
    ]
    return data


def sparse_subset_source(defaults=0):
    data = subset_field_source()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    del flow[defaults:4]
    pages = flow[-1]
    pages["Flow"] = pages["Flow"][1::2]
    pages["SubSet"] = 2
    return data


@pytest.mark.parametrize("defaults", [0, 2, 4])
def test_balanced_subset_fields_choose_and_shuffle_all_eligible_blocks(tmp_path, defaults):
    data = subset_field_source() if defaults == 4 else sparse_subset_source(defaults)
    report = import_qsf(data, allocation_scope="subset")
    (plan,) = [p for p in report.assignments if p["kind"] == "balanced_subset_writes"]
    assert any(
        p.get("flow_id") == "FL_pages" and p["kind"] == "block_order"
        for p in report.assignments
    )
    assert plan.get("blank_defaults", []) == [f"item{i}" for i in range(defaults, 4)]
    path = str(tmp_path / "subset.ep")
    report.survey.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    ids = [f"person-{i}" for i in range(4)]
    assignments = {}
    for result in run(survey, ids):
        answer = result.answer
        indices = answer[plan["question"]].strip("|").split("|")
        assert len(set(indices)) == len(indices) == 2
        assignments[result.agent.traits["respondent_id"]] = indices
        for i in range(4):
            value = "B" if str(i) in indices else ("A" if i < defaults else "")
            assert answer[plan["fields"][f"item{i}"]] == value
            for label in (("A", "B") if defaults == 4 else ("B",)):
                assert answer.get(f"item_{i}_{label}") == (
                    "ok" if label == value else None
                )
    assert Counter(i for pair in assignments.values() for i in pair) == dict.fromkeys(
        "0123", 2
    )
    for result in run(Survey.git.load(path, sync_coop=False), ids[:1]):
        assert (
            result.answer[plan["question"]].strip("|").split("|") == assignments[ids[0]]
        )


@pytest.mark.parametrize("case", ["duplicate", "missing", "wrong count", "alias", "no scope"])
def test_sparse_subset_rejects_unproved_membership(case):
    data = sparse_subset_source()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    pages = flow[-1]
    if case == "duplicate":
        pages["Flow"][0]["BranchLogic"]["0"]["0"]["LeftOperand"] = "item1"
    elif case == "missing":
        pages["Flow"].pop()
    elif case == "wrong count":
        pages["SubSet"] = 3
    elif case == "alias":
        flow.append({
            "Type": "EmbeddedData", "FlowID": "FL_extra",
            "EmbeddedData": [{"Field": "Item0", "Value": "X", "Type": "Custom"}],
        })
    report = import_qsf(data, allocation_scope=None if case == "no scope" else "subset")
    assert not any(
        p["kind"] == "block_order" and p["flow_id"] == "FL_pages"
        for p in report.assignments
    )
    assert any(d.feature == "Randomizer" for d in report.diagnostics)


def test_guarded_sparse_subset_inside_full_shuffle():
    data = sparse_subset_source()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    pages = flow.pop()
    guard = subset_field_source()["SurveyElements"][-1]["Payload"]["Flow"][-1]["Flow"][0]
    guard["BranchLogic"]["0"]["0"]["RightOperand"] = "B"
    sibling = guard["Flow"][0]
    guard["Flow"] = [pages]
    flow.append(randomizer([guard, sibling], "FL_outer", SubSet=2))
    report = import_qsf(data, allocation_scope="subset")
    assert {p["flow_id"] for p in report.assignments if p["kind"] == "block_order"} == {
        "FL_outer", "FL_pages"
    }
    for result in run(report.survey, ["first", "second"]):
        shown = [key for key, answer in result.answer.items() if key.endswith("_B") and answer]
        assert len(shown) == (2 if result.answer["qsf_item0"] == "B" else 0)


@pytest.mark.parametrize(
    "case",
    [
        "missing default",
        "extra writer",
        "unproved gate",
        "inconsistent count",
        "script",
    ],
)
def test_subset_requires_known_writes_and_proven_branch_cardinality(case):
    data = subset_field_source()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    if case == "missing default":
        flow.pop(0)
    elif case == "extra writer":
        flow.append(dict(flow[0], FlowID="FL_extra"))
    elif case == "unproved gate":
        flow[-1]["Flow"][1]["BranchLogic"]["0"]["0"]["RightOperand"] = "A"
    elif case == "inconsistent count":
        flow[-2]["Count"] = 1
    else:
        data["SurveyElements"][0]["Payload"]["QuestionJS"] = "updateFields();"
    report = import_qsf(data, allocation_scope="subset")
    assert not any(
        p["kind"] == "block_order" and p["flow_id"] == "FL_pages"
        for p in report.assignments
    )
    assert any(d.feature == "Randomizer" for d in report.diagnostics)


def test_even_one_slot_draw_keeps_independent_counters_across_page_limits():
    from tests.surveys.test_qsf_native_randomization import set_options

    data = instrument([["a", "b"], ["c", "d"]])
    for i, names in enumerate((["a", "b"], ["c", "d"])):
        config = set_options(data, names, 1, index=i)["Randomization"]
        config["EvenPresentation"] = True
        config["Advanced"]["FixedOrder"] = {"1": "{~SubSet~}"}
    data["SurveyElements"].append({"Element": "SO", "Payload": {"QuestionsPerPage": "1"}})
    assert not import_qsf(data).assignments
    report = import_qsf(data, allocation_scope="independent_slots")
    assert [d.feature for d in report.diagnostics] == ["SurveyOptions"]
    survey = Survey.from_dict(report.survey.to_dict())
    left, right = report.assignments
    assert left["state_id"] != right["state_id"]
    results = run(survey, ["R0", "R1", "R2", "R3"])
    for plan in (left, right):
        selections = Counter(row.answer[plan["question"]] for row in results)
        assert selections == {qid: 2 for qid in plan["alternatives"]}
        for row in results:
            for qid, members in plan["alternatives"].items():
                shown = row.answer[plan["question"]] == qid
                assert all((row.answer.get(name) == "ok") == shown for name in members)


def allocated_labels(*, grouped=False):
    data = instrument((("before",), ("left",), ("right",), ("after",)))
    root = data["SurveyElements"][-1]["Payload"]
    before, left, right, after = root["Flow"]
    arms = []
    for index, block in enumerate([left, right]):
        write = {
            "Type": "EmbeddedData", "FlowID": f"FL_write{index}",
            "EmbeddedData": [
                {"Type": "Custom", "Field": key, "Value": f"arm{index}_{j}"}
                for j, key in enumerate(("aid-type", "aid type", "1", "aid_type"))
            ],
        }
        arms.append(
            {"Type": "Group", "FlowID": f"FL_arm{index}", "Flow": [write, block]}
            if grouped else write
        )
    root["Flow"] = [before, randomizer(arms, SubSet=1, EvenPresentation=True), after]
    data["SurveyElements"][3]["Payload"]["QuestionText"] = (
        "${e://Field/aid-type} ${e://Field/aid%20type} ${e://Field/1} ${e://Field/aid_type}"
    )
    return data


@pytest.mark.parametrize("grouped", [False, True])
def test_allocated_labels_preserve_original_keys_and_distinct_answers(tmp_path, grouped):
    data = allocated_labels(grouped=grouped)
    report = import_qsf(data, allocation_scope="field_names")
    (plan,) = [p for p in report.assignments if p.get("kind") == "balanced_allocation"]
    fields = plan["fields"]
    assert set(fields) == {"aid-type", "aid type", "1", "aid_type"}
    assert len(set(fields.values())) == 4
    assert all(name.isidentifier() for name in fields.values())
    path = str(tmp_path / "fields.ep")
    report.survey.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    results = run(survey, [str(i) for i in range(4)])
    assert Counter(row.answer[plan["question"]] for row in results) == {"0": 2, "1": 2}
    for row in results:
        arm = row.answer[plan["question"]]
        values = {name: {"answer": row.answer[name]} for name in fields.values()}
        text = survey["after"].render(values).question_text
        assert text == " ".join(f"arm{arm}_{i}" for i in range(4))
        if grouped:
            assert (row.answer.get("left") == "ok") == (arm == "0")
            assert (row.answer.get("right") == "ok") == (arm == "1")


def test_unsafe_scenario_keys_still_require_allocation_scope():
    data = allocated_labels()
    data["SurveyElements"][-1]["Payload"]["Flow"].pop(0)
    report = import_qsf(data)
    assert report.scenario_list is None
    assert any("allocation_scope" in d.message for d in report.diagnostics)


def test_explicit_empty_block_counts_toward_balance_and_rejoins():
    data = instrument([[], ["treatment"], ["finish"]])
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    flow[:2] = [randomizer(flow[:2], SubSet=1, EvenPresentation=True)]
    report = import_qsf(data, allocation_scope="study")
    assert not report.diagnostics
    (assignment,) = report.assignments
    assert assignment["alternatives"][0]["questions"] == []
    saved = Survey.from_dict(report.survey.to_dict())
    rows = run(saved, [f"user-{i}" for i in range(8)])
    assert Counter(r.answer[assignment["question"]] for r in rows) == {"0": 4, "1": 4}
    for row in rows:
        assert row.answer["finish"] == "ok"
        assert (row.answer.get("treatment") == "ok") == (row.answer[assignment["question"]] == "1")


@pytest.mark.parametrize("case", ["reference", "omitted", "layout", "unknown"])
def test_missing_block_contents_are_not_a_blank_arm(case):
    data = instrument([[], ["treatment"]])
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    flow[:] = [randomizer(list(flow), SubSet=1, EvenPresentation=True)]
    blank = data["SurveyElements"][-2]["Payload"][0]
    if case == "reference":
        blank.update(SubType="Reference", ReferencedBlockID="LB_missing")
    elif case == "omitted":
        del blank["BlockElements"]
    elif case == "layout":
        blank["Options"] = {"RandomizeQuestions": "Advanced"}
    else:
        blank["CustomAction"] = True
    report = import_qsf(data, allocation_scope="study")
    assert any(d.feature == "Randomizer" for d in report.diagnostics)


def independent_samples():
    data = subset_field_source()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    extra = randomizer([
        {"Type": "EmbeddedData", "FlowID": f"FL_extra{i}",
         "EmbeddedData": [{"Field": f"extra{i}", "Type": "Custom", "Value": "Y"}]}
        for i in range(3)
    ], "FL_extra", SubSet=2, EvenPresentation=True)
    flow[-2] = randomizer([flow[-2], extra], "FL_outer", EvenPresentation=True)
    return data


def test_shuffled_independent_balanced_subsets(tmp_path):
    report = import_qsf(independent_samples(), allocation_scope="independent")
    assert not report.diagnostics
    draws = [p for p in report.assignments if p["kind"] == "balanced_subset_writes"]
    assert [p["flow_id"] for p in draws] == ["FL_subset", "FL_extra"]
    assert all(p["parent_flow_id"] == "FL_outer" for p in draws)
    assert len({p["state_id"] for p in draws}) == 2
    order, = [p for p in report.assignments if p.get("flow_id") == "FL_outer"]
    assert list(order["blocks"].values()) == [[p["question"], *p["fields"].values()] for p in draws]
    filename = str(tmp_path / "options.ep")
    report.survey.save(filename, sync_coop=False)
    survey = Survey.git.load(filename, sync_coop=False)
    assert len({tuple(survey.draw_question_plan(order_seed=i)["block_order"][order["name"]])
                for i in range(32)}) == 2
    counts = Counter()
    ids = [f"person-{i}" for i in range(6)]
    reserved = {}
    for result in run(survey, ids + ids):
        person = result.agent.traits["respondent_id"]
        answer = result.answer
        picks = [answer[p["question"]] for p in draws]
        assert reserved.setdefault(person, picks) == picks
        for p, prefix, default, value in zip(draws, ["item", "extra"], ["A", ""], ["B", "Y"]):
            chosen = set(answer[p["question"]].strip("|").split("|"))
            assert len(chosen) == 2
            for i in range(len(p["fields"])):
                key = f"{prefix}{i}"
                selected = str(i) in chosen
                counts[key] += selected
                label = value if selected else default
                assert answer[p["fields"][key]] == label
                if prefix == "item":
                    for option in ["A", "B"]:
                        assert bool(answer.get(f"item_{i}_{option}")) == (option == label)
    assert counts == {**{f"item{i}": 6 for i in range(4)}, **{f"extra{i}": 8 for i in range(3)}}


@pytest.mark.parametrize("case", ["overlap", "alias", "duplicate", "partial", "dynamic", "no scope"])
def test_independent_samples_require_full_proof(case):
    data = independent_samples()
    parent = data["SurveyElements"][-1]["Payload"]["Flow"][-2]
    first, second = parent["Flow"]
    row = second["Flow"][0]["EmbeddedData"][0]
    if case in ("overlap", "alias"):
        row["Field"] = "item0" if case == "overlap" else "Item0"
    elif case == "duplicate":
        second["FlowID"] = first["FlowID"]
    elif case == "partial":
        parent["SubSet"] = 1
    elif case == "dynamic":
        row["Value"] = "${e://Field/item0}"
    report = import_qsf(data, allocation_scope=None if case == "no scope" else "check")
    assert report.diagnostics
    assert not any(p.get("kind") == "balanced_subset_writes" for p in report.assignments)


def shuffled_pages_with_field(guard=None):
    data = instrument([["tea"], ["coffee"], ["follow"]])
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    field = {"Type": "EmbeddedData", "FlowID": "FL_flag",
             "EmbeddedData": [{"Field": "flag", "Type": "Custom", "Value": "on"}]}
    shuffle = randomizer([flow[0], field, flow[1]], EvenPresentation=True)

    def branch(name, key, child):
        condition = {"LogicType": "EmbeddedField", "Type": "Expression",
                     "LeftOperand": key, "Operator": "EqualTo", "RightOperand": "on"}
        return {"Type": "Branch", "FlowID": name, "Flow": [child],
                "BranchLogic": {"Type": "BooleanExpression", "0": {"Type": "If", "0": condition}}}

    flow[:] = [shuffle, branch("FL_follow", "flag", flow[-1])]
    if guard:
        flow[0] = branch("FL_check", "enabled", shuffle)
        flow.insert(0, {"Type": "EmbeddedData", "FlowID": "FL_enabled",
                        "EmbeddedData": [{"Field": "enabled", "Type": "Custom", "Value": guard}]})
    return data


@pytest.mark.parametrize("guard", [None, "on", "off"])
def test_moving_write_and_later_branch(guard):
    report = import_qsf(shuffled_pages_with_field(guard))
    assert not report.diagnostics
    plan, = [p for p in report.assignments if p["kind"] == "shuffled_literal_write"]
    assert plan["parent_flow_id"] == "FL_order"
    survey = Survey.from_dict(report.survey.to_dict())
    assert len({tuple(survey.draw_question_plan(order_seed=i)["order"]) for i in range(64)}) == 6
    jobs = survey.by(Model("test", canned_response="ok"))
    if guard:
        jobs = jobs.by(report.scenario_list)
    result = jobs.run(cache=False, disable_remote_inference=True, disable_remote_cache=True,
                      progress_bar=False, stop_on_exceptions=True)[0]
    assert result.answer[plan["fields"]["flag"]] == ("on" if guard != "off" else "")
    for key in ("tea", "coffee", "follow"):
        assert bool(result.answer.get(key)) == (guard != "off")


@pytest.mark.parametrize("case", ["sibling", "partial", "duplicate", "opaque"])
def test_moving_write_requires_independent_pages(case):
    data = shuffled_pages_with_field()
    parent = data["SurveyElements"][-1]["Payload"]["Flow"][0]
    if case == "sibling":
        data["SurveyElements"][0]["Payload"]["QuestionText"] = "How was ${e://Field/flag}?"
    elif case == "partial":
        parent["SubSet"] = 2
    elif case == "duplicate":
        parent["Flow"][1]["FlowID"] = parent["Flow"][0]["FlowID"]
    else:
        parent["Flow"][1]["Type"] = "WebService"
    report = import_qsf(data)
    assert report.diagnostics
    assert not any(p.get("kind") == "shuffled_literal_write" for p in report.assignments)


@pytest.mark.parametrize("source, recipe", [
    (independent_samples, "independent-samples"),
    (shuffled_pages_with_field, "shuffled-page-fields"),
])
def test_shuffled_assignment_import_recommends_recipe(tmp_path, source, recipe):
    qsf = tmp_path / "source.qsf"
    qsf.write_text(json.dumps(source()))
    result = CliRunner().invoke(app, [
        "surveys", "import-qsf", str(qsf), "--allocation-scope", "study",
        "--output", str(tmp_path / "survey.ep"), "--strict",
    ])
    assert result.exit_code == 0, result.output
    receipt = json.loads(result.output)["data"]
    assert receipt["randomization_guides"][0].endswith(f"/{recipe}.md")
    if recipe == "independent-samples":
        assert [p["parent_flow_id"] for p in receipt["allocations"]] == ["FL_outer"] * 2
    else:
        write, = receipt["shuffled_literal_writes"]
        assert write["parent_flow_id"] == "FL_order" and set(write["fields"]) == {"flag"}


def balanced_questions(size):
    bank = ["a", "ab", "c"]
    names = ["intro", *bank, "outro"] if size == 0 else bank
    data = instrument([names, ["after"]])
    block = data["SurveyElements"][-2]["Payload"][0]
    slots = ["{~SubSet~}"] * 2
    block["Options"] = {
        "RandomizeQuestions": "Advanced",
        "Randomization": {"EvenPresentation": True, "Advanced": {
            "QuestionsPerPage": size,
            "FixedOrder": ["QIDintro", *slots, "QIDoutro"] if size == 0 else slots,
            "RandomSubSet": ["QIDc", "QIDa", "QIDab"],
            "TotalRandSubset": 2,
        }},
    }
    return data


@pytest.mark.parametrize("size", [0, 1])
def test_balance_question_membership_before_shuffling(tmp_path, size):
    data = balanced_questions(size)
    root = data["SurveyElements"][-1]["Payload"]
    root["Flow"] = [randomizer(root["Flow"])]
    report = import_qsf(data, allocation_scope="reviews")
    assert report.diagnostics == []
    sample, order, outer = report.assignments
    assert outer["kind"] == "block_order"
    assert sample["sample_size"] == 2
    assert sample["companion_order"] == order["name"]
    assert order["sample_size"] == 3
    gate = sample["question"]
    path = str(tmp_path / "reviews.ep")
    report.survey.git.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    seen = set()
    for seed in range(16):
        plan = survey.draw_question_plan(order_seed=seed)["order"]
        start = plan.index(gate)
        bank = plan[start + 1:start + (4 if size else 6)]
        if not size:
            assert bank[0] == "intro" and bank[-1] == "outro"
            bank = bank[1:-1]
        assert set(bank) == {"a", "ab", "c"}
        seen.add((start, tuple(bank)))
    assert {start for start, _ in seen} == {0, 1}
    assert len({bank for _, bank in seen}) > 1
    results = run(survey, [f"R{i}" for i in range(6)])
    counts = Counter()
    for row in results:
        chosen = row.answer[gate].strip("|").split("|")
        assert len(set(chosen)) == len(chosen) == 2
        counts.update(chosen)
        for qid, (name,) in sample["alternatives"].items():
            assert row.answer.get(name) == ("ok" if qid in chosen else None)
    assert counts == {"QIDa": 4, "QIDab": 4, "QIDc": 4}


def test_balanced_questions_require_scope_and_stable_page_boundaries():
    data = balanced_questions(0)
    assert any(d.feature == "RandomizeQuestions" for d in import_qsf(data).diagnostics)
    layout = data["SurveyElements"][-2]["Payload"][0]["Options"]["Randomization"]["Advanced"]
    layout["QuestionsPerPage"] = 2
    assert any(d.feature == "RandomizeQuestions" for d in import_qsf(data).diagnostics)
    report = import_qsf(data, allocation_scope="reviews")
    assert not report.diagnostics
    sample, = [p for p in report.assignments if p["kind"] == "balanced_slot_sample"]
    first, second = sample["runs"]
    survey = report.survey
    groups = list(survey.question_groups)
    gate = sample["question"]
    group = next(k for k in groups if survey.question_groups[k] == (0, 0))
    for seed in range(4):
        order = survey.draw_question_plan(order_seed=seed)["order"]
        answers = {gate: "|QIDab|QIDa|"}
        page = survey.next_group(group, answers, order=order)
        assert page["question_names"] == ["intro", first["members"]["QIDab"]]
        answers.update(dict.fromkeys(page["question_names"], "ok"))
        page = survey.next_group(page["group_name"], answers, order=order)
        assert page["question_names"] == [second["members"]["QIDa"], "outro"]


def sampled_visits():
    from copy import deepcopy

    data = instrument([["a", "b"], ["x", "y"]])
    blocks, root = [e["Payload"] for e in data["SurveyElements"][-2:]]
    for block in blocks:
        block["Options"] = {"RandomizeQuestions": "Advanced", "Randomization": {
            "EvenPresentation": True, "Advanced": {
                "FixedOrder": ["{~SubSet~}"], "RandomizeAll": [], "TotalRandSubset": 1,
                "RandomSubSet": [e["QuestionID"] for e in block["BlockElements"]],
                "Undisplayed": [], "QuestionsPerPage": 0,
            },
        }}
    target = root["Flow"].pop()
    for name in ("a", "b"):
        child = deepcopy(target)
        child["FlowID"] += name
        test = dict(Type="Expression", LogicType="Question", QuestionID="QID" + name,
                    ChoiceLocator=f"q://QID{name}/DisplayableQuestion/1", Operator="Displayed")
        root["Flow"].append(dict(Type="Branch", FlowID="FL_arm_" + name, Flow=[child],
                                 BranchLogic={"Type": "BooleanExpression", "0": {"Type": "If", "0": test}}))
    return data


def test_exclusive_page_visits_balance_against_one_saved_allocator():
    data = sampled_visits()
    report = import_qsf(data, allocation_scope="revisited")
    first, left, right = report.assignments
    assert left["state_id"] == right["state_id"] != first["state_id"]
    assert left["question"] != right["question"]
    survey = Survey.from_dict(report.survey.to_dict())
    results = run(survey, [f"reader-{i}" for i in range(10)])
    outcomes = Counter()
    for row in results:
        active, skipped = (left, right) if row.answer[first["question"]] == "QIDa" else (right, left)
        choice = row.answer[active["question"]]
        assert row.answer[active["alternatives"][choice][0]] == "ok"
        assert row.answer.get(skipped["question"]) is None
        outcomes[choice] += 1
    assert outcomes == {"QIDx": 5, "QIDy": 5}
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    flow[-1]["BranchLogic"] = flow[-2]["BranchLogic"]
    bad = import_qsf(data, allocation_scope="ambiguous")
    assert any(d.feature == "RandomizeQuestions" for d in bad.diagnostics)


def followup_visits():
    data = sampled_visits()
    extra = instrument([["seen", "absent"]])["SurveyElements"]
    blocks, root = [e["Payload"] for e in data["SurveyElements"][-2:]]
    blocks.append(dict(extra[-2]["Payload"][0], ID="BL_follow"))
    for branch in root["Flow"][1:]:
        branch["Flow"].append(dict(Type="Block", ID="BL_follow", FlowID=branch["FlowID"] + "_follow"))
    for item, op in zip(extra[:2], ("Displayed", "NotDisplayed")):
        test = dict(Type="Expression", LogicType="Question", QuestionID="QIDx",
                    ChoiceLocator="q://QIDx/DisplayableQuestion/1", Operator=op)
        item["Payload"]["DisplayLogic"] = {"Type": "BooleanExpression", "0": {"Type": "If", "0": test}}
    data["SurveyElements"][-2:-2] = extra[:2]
    return data


def test_sample_followups_read_only_the_current_branch_gate():
    report = import_qsf(followup_visits(), allocation_scope="visits")
    assert not any(d.feature == "DisplayLogic" for d in report.diagnostics)
    first, left, right = report.assignments
    survey = Survey.from_dict(report.survey.to_dict())
    results = run(survey, [f"reader-{i}" for i in range(8)])
    for row in results:
        active = left if row.answer[first["question"]] == "QIDa" else right
        target = "QIDseen" if row.answer[active["question"]] == "QIDx" else "QIDabsent"
        for q in report.questions:
            if q["qid"] in ("QIDseen", "QIDabsent"):
                show = q["flow_id"] == "FL_arm_" + row.answer[first["question"]][-1] + "_follow"
                expected = "ok" if show and q["qid"] == target else None
                assert row.answer.get(q["edsl_names"][0]) == expected


def test_followup_before_its_sample_cannot_borrow_an_earlier_arm():
    data = followup_visits()
    data["SurveyElements"][-1]["Payload"]["Flow"][-1]["Flow"].reverse()
    report = import_qsf(data, allocation_scope="visits")
    assert [d.source_id for d in report.diagnostics if d.feature == "DisplayLogic"] == [
        "QIDseen", "QIDabsent"
    ]
