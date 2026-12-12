"""Answer-based QSF branches allocate only in the reached stratum."""

from collections import Counter
from copy import deepcopy
import json

from click.testing import CliRunner
import pytest

from edsl import Agent, AgentList, Model, Survey
from edsl.__main__ import app
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument, randomizer


def branch(qid, choice, children, flow_id):
    return {
        "Type": "Branch",
        "FlowID": flow_id,
        "BranchLogic": {
            "Type": "BooleanExpression",
            "0": {
                "Type": "If",
                "0": {
                    "Type": "Expression",
                    "LogicType": "Question",
                    "QuestionID": qid,
                    "QuestionIsInLoop": "no",
                    "Operator": "Selected",
                    "ChoiceLocator": f"q://{qid}/SelectableChoice/{choice}",
                },
            },
        },
        "Flow": children,
    }


def source(nested=False):
    data = instrument(
        [
            ["gender", "age"] if nested else ["gender"],
            ["control"],
            ["treatment"],
            ["end"],
        ]
    )
    categories = {
        "gender": ["Woman", "Man", "Nonbinary", "Prefer not to answer"],
        "age": ["Younger", "Older"],
    }
    for e in data["SurveyElements"]:
        q = e.get("Payload", {})
        if e["Element"] == "SQ" and q["DataExportTag"] in categories:
            options = categories[q["DataExportTag"]]
            q.update(
                QuestionType="MC",
                Selector="SAVR",
                ChoiceOrder=[str(i) for i in range(1, len(options) + 1)],
                Choices={str(i): {"Display": x} for i, x in enumerate(options, 1)},
            )
    root = data["SurveyElements"][-1]["Payload"]
    intro, a, b, end = root["Flow"]
    branches = []
    for gender in range(1, 4):
        children = []
        for age in [1, 2] if nested else [None]:
            key = f"{gender}_{age}"
            blocks = [dict(a, FlowID=f"FL_a_{key}"), dict(b, FlowID=f"FL_b_{key}")]
            draw = randomizer(blocks, f"FL_draw_{key}", SubSet=1, EvenPresentation=True)
            children.append(
                branch("QIDage", age, [draw], f"FL_age_{key}") if nested else draw
            )
        branches.append(branch("QIDgender", gender, children, f"FL_gender_{gender}"))
    root["Flow"] = [intro, *branches, end]
    return data


def answer(self, question, scenario):
    if question.question_name in ("gender", "age"):
        return self.traits[f"scripted_{question.question_name}"]
    return "ok"


def run(survey, profiles):
    people = AgentList()
    for rid, gender, age in profiles:
        person = Agent(
            traits={
                "respondent_id": rid,
                "scripted_gender": gender,
                "scripted_age": age,
            }
        )
        person.add_direct_question_answering_method(answer)
        people.append(person)
    return (
        survey.by(people)
        .by(Model("test"))
        .run(
            cache=False,
            disable_remote_inference=True,
            disable_remote_cache=True,
            progress_bar=False,
            stop_on_exceptions=True,
        )
    )


@pytest.mark.parametrize("nested", [False, True])
def test_answer_based_strata_balance_independently_and_skip_other_ledgers(
    tmp_path, nested
):
    report = import_qsf(source(nested), allocation_scope="study")
    assert report.diagnostics == []
    assert len(report.assignments) == (6 if nested else 3)
    assert all(a["eligibility"] for a in report.assignments)
    path = tmp_path / "stratified.ep"
    report.survey.save(str(path))
    survey = Survey.load(str(path))
    profiles = []
    for gi, gender in enumerate(["Woman", "Man", "Nonbinary", "Prefer not to answer"]):
        for age in ["Younger", "Older"] if nested else ["Younger"]:
            profiles.extend((f"{gender}-{age}-{i}", gender, age) for i in range(gi + 3))
    results = run(survey, profiles)
    by_stratum = {}
    original = {}
    for row in results:
        reached = [
            (a, row.answer.get(a["question"]))
            for a in report.assignments
            if row.answer.get(a["question"]) is not None
        ]
        gender = row.answer["gender"]
        assert len(reached) == (0 if gender == "Prefer not to answer" else 1)
        assert row.answer["end"] == "ok"
        if reached:
            audit, selected = reached[0]
            key = (gender, row.answer.get("age"))
            by_stratum.setdefault(key, Counter())[selected] += 1
            original[row.agent.traits["respondent_id"]] = (audit["question"], selected)
        for audit in report.assignments:
            selected = row.answer.get(audit["question"])
            for alt in audit["alternatives"]:
                for name in alt["questions"]:
                    expected = selected == alt["alternative"]
                    assert (
                        row["randomization"]["exposure_events"][name]["answered"]
                        == expected
                    )
                    assert row.answer.get(name) == ("ok" if expected else None)
    assert len(by_stratum) == (6 if nested else 3)
    for counts in by_stratum.values():
        assert abs(counts["0"] - counts["1"]) <= 1
    # Writes must belong only to respondents whose answers entered that branch.
    for binding in results.shared_state["bindings"]:
        audit = next(
            a for a in report.assignments if a["state_id"] == binding["state_id"]
        )
        writes = [e for e in binding["events"] if e["kind"] == "write"]
        assert writes
        state = writes[-1]["state"][audit["machine"]]
        expected = {
            rid: selected
            for rid, (question, selected) in original.items()
            if question == audit["question"]
        }
        assert state["assignments"] == expected
        assert sum(state["counts"].values()) == len(expected)
    repeated = run(Survey.load(str(path)), profiles[:2])
    for row in repeated:
        name, selected = original[row.agent.traits["respondent_id"]]
        assert row.answer[name] == selected
    assert all(
        e["status"] == "noop"
        for b in repeated.shared_state["bindings"]
        for e in b["events"]
        if e["kind"] == "write"
    )


@pytest.mark.parametrize("nested", [False, True])
def test_unbalanced_draw_in_a_false_branch_shows_no_alternative(nested):
    data = source(nested)

    def make_unbalanced(node):
        if node["Type"] == "BlockRandomizer":
            node["EvenPresentation"] = False
        for child in node.get("Flow", []):
            make_unbalanced(child)

    make_unbalanced(data["SurveyElements"][-1]["Payload"])
    report = import_qsf(data)
    assert report.diagnostics == []
    survey = report.survey
    # The fourth gender has no branch, so this person reaches no draw.
    results = run(
        survey,
        [("in", "Woman", "Younger"), ("out", "Prefer not to answer", "Younger")],
    )
    arms = {
        result.agent.traits["respondent_id"]: [
            name
            for name in survey.question_names
            if name.startswith(("control", "treatment"))
            and result.answer.get(name) is not None
        ]
        for result in results
    }
    assert len(arms["in"]) == 1
    assert arms["out"] == []


def test_unsupported_branch_never_installs_an_unconditional_allocator():
    data = source()
    logic = data["SurveyElements"][-1]["Payload"]["Flow"][1]["BranchLogic"]
    logic["0"]["0"]["Operator"] = "UnknownPredicate"
    report = import_qsf(data, allocation_scope="study")
    assert any(d.feature == "BranchLogic" for d in report.diagnostics)
    assert len(report.assignments) == 2
    with pytest.raises(ValueError):
        report.as_survey(strict=True)


def test_conditional_cli_import_passes_strict_and_reports_eligibility(tmp_path):
    path, output = tmp_path / "source.qsf", tmp_path / "survey.ep"
    path.write_text(json.dumps(source()))
    reply = CliRunner().invoke(
        app,
        [
            "surveys",
            "import-qsf",
            str(path),
            "--output",
            str(output),
            "--allocation-scope",
            "study",
            "--strict",
        ],
    )
    assert reply.exit_code == 0, reply.output
    allocations = json.loads(reply.output)["data"]["allocations"]
    assert len(allocations) == 3 and all(a["eligibility"] for a in allocations)


def test_local_model_exposes_only_the_chosen_treatment():
    report = import_qsf(source(), allocation_scope="study")
    survey = report.as_survey(strict=True)
    for gender in ["Woman", "Man", "Prefer not to answer"]:
        replies = {name: "ok" for name in survey.question_names}
        replies["gender"] = json.dumps(gender)
        results = (
            survey.by(Agent(traits={"respondent_id": gender}))
            .by(Model("test", canned_response=replies))
            .run(
                cache=False,
                disable_remote_inference=True,
                disable_remote_cache=True,
                progress_bar=False,
                stop_on_exceptions=True,
            )
        )
        row = results[0]
        assert row.answer["gender"] == gender
        for audit in report.assignments:
            selected = row.answer.get(audit["question"])
            for alt in audit["alternatives"]:
                for name in alt["questions"]:
                    assert row["randomization"]["exposure_events"][name][
                        "presented"
                    ] == (selected == alt["alternative"])


def test_overlapping_authored_branches_are_not_made_exclusive():
    data = source()
    branches = data["SurveyElements"][-1]["Payload"]["Flow"]
    branches[2]["BranchLogic"] = deepcopy(branches[1]["BranchLogic"])
    report = import_qsf(data, allocation_scope="study")
    assert report.diagnostics == []
    results = run(report.survey, [("one", "Woman", "Younger")])
    assert [
        results[0].answer.get(a["question"]) is not None for a in report.assignments
    ] == [True, True, False]


def test_declined_answer_creates_no_allocation_events():
    report = import_qsf(source(), allocation_scope="study")
    results = run(report.survey, [("one", "Prefer not to answer", "Younger")])
    assert results[0].answer["end"] == "ok"
    assert all(not binding["events"] for binding in results.shared_state["bindings"])
