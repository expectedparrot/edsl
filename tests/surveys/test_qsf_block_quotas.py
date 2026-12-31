"""Balanced block reservations use one admission pool and independent completion counts."""

from copy import deepcopy
import json

from click.testing import CliRunner
import pytest

from edsl import Survey
from edsl.__main__ import app
from edsl.coop.coop_humanize_schema import validate_humanize_schema
from edsl.coop.exceptions import HumanizeSchemaValidationError
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument, randomizer
from tests.surveys.test_qsf_stratified_allocation import run


def logic(*terms):
    group = {"Type": "If"}
    for i, term in enumerate(terms):
        group[str(i)] = dict(Type="Expression", **term, **({"Conjuction": "And"} if i else {}))
    return {"Type": "BooleanExpression", "0": group}


def source(limits=(1, 1), *, require_age=True, closed=False):
    arms = [f"arm{i}" for i in range(len(limits))]
    data = instrument([[arm] for arm in arms] + [["age"]])
    elements = data["SurveyElements"]
    root = elements[-1]["Payload"]
    *blocks, tail = root["Flow"]
    root["Flow"] = [randomizer(blocks, SubSet=1, EvenPresentation=True), tail]
    definitions, flags = [], []
    for block, arm, limit in zip(blocks, arms, limits):
        target = block["ID"]
        key = "QO_" + arm
        exposed = dict(LogicType="Question", QuestionID="QID" + arm, Operator="Displayed",
                       ChoiceLocator=f"q://QID{arm}/DisplayableQuestion/1")
        tests = [exposed]
        if require_age:
            tests.append(dict(LogicType="Question", QuestionID="QIDage", Operator="NotEmpty",
                              ChoiceLocator="q://QIDage/ChoiceTextEntryValue"))
        definitions.append(dict(
            ID=key, Occurrences=limit, LogicType="Simple", QuotaAction="DontDisplayBlock",
            ActionElement=target, Logic=logic(*tests),
            ActionInfo=logic(dict(LogicType="QuotaAction", ActionType="DontDisplayBlock", HideBlock=target)),
        ))
        flags.append(dict(LogicType="Quota", QuotaID=key, Operator="QuotaMet", LeftOperand=f"qo://{key}/QuotaMet"))
    action = dict(LogicType="QuotaAction", ActionType="DontDisplaySurvey")
    if closed:
        action.update(ShowInactiveMessage=1, InactiveMessageLibrary="library", InactiveMessage="closed")
    definitions.append(dict(ID="QO_close", Occurrences=1, LogicType="Simple",
                            QuotaAction="DontDisplaySurvey", Logic=logic(*flags), ActionInfo=logic(action)))
    # Quota element order need not match the order of the blocks.
    for definition in reversed(definitions):
        elements.append(dict(Element="QO", PrimaryAttribute=definition["ID"], Payload=definition))
    elements.append(dict(Element="QG", Payload=dict(MultipleMatch="PlaceInAll", Quotas=[d["ID"] for d in definitions])))
    return data


def test_balanced_draw_removes_full_blocks_and_closes(tmp_path):
    data = source((1, 2, 1), closed=True)
    original = deepcopy(data)
    report = import_qsf(data, allocation_scope="wave", completion_messages={"library": {"closed": "Thanks!"}})
    assert data == original and not report.diagnostics
    *arms, entry = report.quotas
    assert [p["limit"] for p in arms] == [1, 2, 1]
    pool = entry["checks"][0]["question"]
    assert report.humanize_schema["survey"]["entry_quota"] == {
        "question": pool, "all_of": [p["machine"] for p in arms], "closed_text": "Thanks!",
    }
    plan, = report.assignments
    assert plan["eligible_question"] == pool
    path = tmp_path / "blocks.ep"
    report.survey.git.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    validate_humanize_schema(survey, report.humanize_schema)
    counts = [0, 0, 0]
    for i, age in enumerate(("", "24", "27", "31", "18", "30")):
        answer = run(survey, [(str(i), "", age)])[0].answer
        open_arms = [str(j) for j, p in enumerate(arms) if counts[j] < p["limit"]]
        assert answer[pool] == open_arms
        if not open_arms:
            assert not answer.get(plan["question"]) and not answer.get("age")
            continue
        chosen = answer[plan["question"]]
        assert chosen in open_arms
        for j, counter in enumerate(arms):
            assert (answer.get("arm" + str(j)) == "ok") == (str(j) == chosen)
            counted = bool(age) and str(j) == chosen
            assert (answer.get(counter["question"]) == "counted") == counted
            counts[j] += int(counted)
    assert counts == [1, 2, 1]


def test_exposure_alone_excludes_full_arm():
    report = import_qsf(source((1, 1), require_age=False), allocation_scope="display")
    assert not report.diagnostics
    survey = Survey.from_dict(report.survey.to_dict())
    pool, draw = survey.question_names[:2]
    first, second, closed = [run(survey, [(rid, "", "")])[0].answer for rid in ("1", "2", "3")]
    assert set(first[pool]) == {"0", "1"}
    assert second[pool] == [second[draw]] and first[draw] != second[draw]
    assert not closed[pool] and not closed.get(draw)


def test_missing_counter_fails_closed_and_schema_rejects_wrong_bindings():
    report = import_qsf(source(), allocation_scope="wave")
    survey = report.survey
    name = survey.question_names[0]
    first, second = survey._state_reads[name]
    for view in ({}, {first.target: {"met": False}}, {first.target: {"met": False}, second.target: {}}):
        assert survey[name].answer_question_directly({"shared_state": view})["answer"] == []
    for targets in ([second.target, first.target], [first.target, first.target], [first.target], None):
        schema = deepcopy(report.humanize_schema)
        schema["survey"]["entry_quota"]["all_of"] = targets
        with pytest.raises(HumanizeSchemaValidationError):
            validate_humanize_schema(survey, schema)


@pytest.mark.parametrize("case", [
    "or", "missing", "different", "unknown", "unrelated", "conditional", "wrong_block",
    "wrong_field", "not_even", "other_threshold", "branch", "no_scope", "no_submission",
])
def test_ambiguous_closure_never_installs_partial_quota_writes(case):
    data = source()
    arm, _, _, _, root, entry, other, counter, group = [e["Payload"] for e in data["SurveyElements"]]
    draw, tail = root["Flow"]
    if case == "or":
        entry["Logic"]["0"]["1"]["Conjuction"] = "Or"
    elif case == "missing":
        del entry["Logic"]["0"]["1"]
    elif case == "different":
        entry["Logic"]["0"]["1"]["Operator"] = "QuotaNotMet"
    elif case == "unknown":
        entry["Logic"]["0"]["0"]["QuotaID"] = "QO_unknown"
    elif case == "unrelated":
        counter["ActionInfo"]["0"]["0"]["HideBlock"] = other["ActionElement"]
    elif case == "conditional":
        counter["ActionInfo"]["0"]["0"]["OnlyIfMet"] = True
    elif case == "wrong_block":
        counter["Logic"]["0"]["0"].update(QuestionID="QIDarm1", ChoiceLocator="q://QIDarm1/DisplayableQuestion/1")
    elif case == "wrong_field":
        counter["Logic"]["0"]["1"]["QuestionID"] = "QIDother"
    elif case == "not_even":
        draw["EvenPresentation"] = False
    elif case == "other_threshold":
        entry["Occurrences"] = 2
    elif case == "branch":
        arm["DisplayLogic"] = logic(dict(LogicType="Question", QuestionID="QIDage", Operator="NotEmpty"))
    elif case == "no_submission":
        root["Flow"].remove(tail)
    report = import_qsf(data, allocation_scope=None if case == "no_scope" else "test")
    assert any(d.feature == "Quota" for d in report.diagnostics)
    assert not any(w.command == "record" for writes in report.survey._state_before_writes.values() for w in writes)
    assert not ((report.humanize_schema or {}).get("survey") or {}).get("entry_quota")


def test_cli_reports_derived_closure(tmp_path):
    path = tmp_path / "quota.qsf"
    path.write_text(json.dumps(source()))
    result = CliRunner().invoke(app, [
        "surveys", "import-qsf", str(path), "--output", str(tmp_path / "survey.ep"),
        "--allocation-scope", "survey",
    ])
    assert result.exit_code == 0, result.output
    output = json.loads(result.output)["data"]
    first, second, close = output["completion_quotas"]
    assert [first["block_id"], second["block_id"]] == ["BL_0", "BL_1"]
    assert output["entry_quota"]["all_of"] == close["all_of"] == [first["machine"], second["machine"]]
