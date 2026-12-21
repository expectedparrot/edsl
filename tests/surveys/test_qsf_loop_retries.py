"""Branch-local Loop & Merge exits after a successful attempt."""

import json
from copy import deepcopy

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf


def source():
    questions, blocks, flow = [], [], []

    def add(qid, text, *terms, entry=False):
        raw = dict(
            QuestionID=qid,
            DataExportTag=qid,
            QuestionText=text,
            QuestionType="TE" if entry else "DB",
            Selector="SL" if entry else "TB",
        )
        if terms:
            group = {str(i): term for i, term in enumerate(terms)}
            raw["DisplayLogic"] = {"Type": "BooleanExpression", "0": dict(group, Type="If")}
        if entry:
            raw["Validation"] = dict(
                Settings=dict(
                    ForceResponse="ON",
                    Type="ContentType",
                    ContentType="ValidNumber",
                    CustomValidation={"Logic": f"q://{qid}/ChoiceTextEntryValue"},
                )
            )
        questions.append(dict(Element="SQ", PrimaryAttribute=qid, Payload=raw))

    def condition(qid, op, **extra):
        base = f"q://{qid}/"
        term = dict(
            Type="Expression",
            LogicType="Question",
            QuestionID=qid,
            QuestionIsInLoop="yes",
            LoopAndMergeLoops="current",
            LoopTarget="none",
            Operator=op,
            ChoiceLocator=base + "DisplayableQuestion/1",
            LeftOperand=base + "QuestionDisplayed",
        )
        if op == "EqualTo":
            term.update(
                LeftOperand=base + "ChoiceTextEntryValue", ChoiceLocator=base + "ChoiceTextEntryValue"
            )
        return dict(term, **extra)

    for index in range(2):
        gate, a, b, end = ids = [f"QID{i+4*index}" for i in range(1, 5)]
        title = f"Success {index}"
        add(
            gate,
            "Try again",
            condition(
                end,
                "NotDisplayed",
                LoopAndMergeLoops="BL_0,all",
                LoopTarget="evaluateAllInArrayFunction",
                FunctionName="evaluateAllInArrayFunction",
                Description=title + " (All Loops)",
            ),
        )
        for key in (a, b):
            add(key, key, condition(gate, "Displayed"), entry=True)
        add(
            end,
            title,
            condition(a, "EqualTo", RightOperand="0"),
            condition(b, "EqualTo", RightOperand=str(index + 1), Conjuction="And"),
        )
        elements = [dict(Type="Question", QuestionID=key) for key in ids]
        elements[0]["SkipLogic"] = [
            dict(
                QuestionID=gate,
                Condition="NotDisplayed",
                SkipToDestination="ENDOFBLOCK",
                Locator=f"q://{gate}/ChoiceDisplayed",
                ChoiceLocator=f"q://{gate}/DisplayableQuestion/1",
            )
        ]
        options = dict(
            Looping="Static", LoopingOptions=dict(Static={str(i): {"1": i} for i in (1, 2, 3)})
        )
        blocks.append(dict(ID=f"BL_{index}", BlockElements=elements, Options=options))
    add("QID9", "Done")
    blocks.append(dict(ID="BL_2", BlockElements=[dict(Type="Question", QuestionID="QID9")]))
    for i, block in enumerate(blocks):
        flow.append(dict(Type="Block", ID=block["ID"], FlowID=f"FL_{i}"))
    return dict(
        SurveyEntry=dict(SurveyName="Checks"),
        SurveyElements=[
            *questions,
            dict(Element="BL", Payload=blocks),
            dict(Element="FL", Payload=dict(Type="Root", Flow=flow)),
        ],
    )


def test_retry_round_trip():
    data = source()
    before = deepcopy(data)
    report = import_qsf(data)
    assert data == before
    assert [d.source_id for d in report.diagnostics if d.feature == "LoopReference"] == ["QID5"]
    assert not any(
        d.feature in ("Looping", "Page", "DisplayLogic", "SkipLogic") for d in report.diagnostics
    )
    survey = Survey.from_dict(report.survey.to_dict())
    names = survey.question_names
    assert len(names) == 25
    for start, target in ((0, 1), (12, 2)):
        for i in range(start, start + 12, 4):
            gate, a, b, success = names[i : i + 4]
            assert (i + 1, i + 2) in survey.question_groups.values()
            for values, expected in [
                ((0, target), success),
                ((0, 0), names[i + 4]),
                ((1, target), names[i + 4]),
            ]:
                answers = {a: values[0], b: values[1]}
                assert survey.next_question(b, answers).question_name == expected
            assert survey.next_question(success, {}).question_name == names[start + 12]


@pytest.mark.parametrize(
    "problem",
    [
        "wrong_id",
        "missing_caption",
        "wrong_table",
        "shuffle",
        "other_exit",
        "optional",
        "other_read",
        "live",
        "wrong_scope",
        "other_operator",
    ],
)
def test_ambiguous_attempts_stay_under_review(problem):
    data = source()
    elements = data["SurveyElements"]
    second = elements[-2]["Payload"][1]
    gate, a, b, end, after = [e["Payload"] for e in elements[4:9]]
    test = gate["DisplayLogic"]["0"]["0"]
    if problem == "wrong_id":
        test["QuestionIDFromLocator"] = "QID4"
    elif problem == "missing_caption":
        del test["Description"]
    elif problem == "wrong_table":
        second["Options"]["LoopingOptions"]["Static"]["1"]["1"] = 9
    elif problem == "shuffle":
        second["Options"]["LoopingOptions"]["Randomization"] = "All"
    elif problem == "other_exit":
        second["BlockElements"][0]["SkipLogic"][0]["SkipToDestination"] = "ENDOFSURVEY"
    elif problem == "optional":
        a["Validation"]["Settings"]["ForceResponse"] = "OFF"
    elif problem == "other_read":
        after["QuestionText"] = "${q://QID6/ChoiceTextEntryValue}"
    elif problem == "live":
        b["DisplayLogic"]["inPage"] = True
    elif problem == "wrong_scope":
        test["LoopAndMergeLoops"] = "BL_0,any"
    else:
        end["DisplayLogic"]["0"]["1"]["Operator"] = "NotEqualTo"
    report = import_qsf(data)
    assert any(d.feature == "Looping" and d.source_id == "BL_1" for d in report.diagnostics)
    assert not any(p.get("retry") and p["block_id"] == "BL_1" for p in report.assignments)


def test_cli_exposes_copied_gate(tmp_path):
    from tests.test_cli_qsf import invoke

    path = tmp_path / "checks.qsf"
    path.write_text(json.dumps(source()))
    result, receipt = invoke(path, tmp_path / "checks.ep")
    assert result.exit_code == 0, result.output
    first, second = receipt["data"]["loop_rows"]
    assert "referenced_block" not in first["retry"]
    assert second["retry"] == dict(
        gate="QID5", entries=["QID6", "QID7"], success="QID8", referenced_block="BL_0"
    )
