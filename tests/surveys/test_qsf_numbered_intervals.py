"""Numbered answers follow the source row even when both phases shuffle."""

import base64
from copy import deepcopy
import json

import pytest

from edsl import FileStore, QuestionFreeText, Survey
from edsl.interop.qsf import import_qsf
from edsl.surveys.question_plan import block_positions


def instrument():
    rows = ("2", "5", "9")
    table = {key: {"1": f"https://library.qualtrics.com/CP/Graphic.php?IM=IM_{key}"} for key in rows}
    graphics = {
        f"IM_{key}": FileStore(
            base64_string=base64.b64encode(("photo" + key).encode()).decode(),
            suffix="png",
            mime_type="image/png",
            binary=True,
            extracted_text="",
        )
        for key in rows
    }
    elements = []
    blocks = []

    def add(qid, text, **kwargs):
        raw = dict(QuestionID=qid, DataExportTag=qid, QuestionText=text, QuestionType="DB", Selector="TB")
        raw.update(kwargs)
        elements.append(dict(Element="SQ", PrimaryAttribute=qid, Payload=raw))
        return raw

    def block(key, ids, **options):
        blocks.append(
            dict(
                ID="BL_" + key,
                Description=key,
                Options=options,
                BlockElements=[dict(Type="Question", QuestionID=q) for q in ids],
            )
        )
        return dict(Type="Block", ID="BL_" + key, FlowID="FL_" + key)

    add("QID1", "Your tolerance is $e{-1 + 2 * ${rand://int/1:5}}.")
    base = dict(
        Type="Expression",
        QuestionID="QID2",
        LogicType="Question",
        QuestionIsInLoop="yes",
        LoopAndMergeLoops="BL_source,any",
        FunctionName="evaluateAnyInArrayFunction",
        LoopTarget="evaluateAnyInArrayFunction",
        ChoiceLocator="q://QID2/ChoiceTextEntryValue",
        LeftOperand="q://QID2/ChoiceTextEntryValue",
    )
    logic = {
        "Type": "BooleanExpression",
        "0": {
            "Type": "If",
            "0": dict(base, Operator="GreaterThan", RightOperand="0"),
            "1": dict(base, Operator="LessThanOrEqual", RightOperand="9", Conjuction="And"),
        },
    }
    add(
        "QID2",
        "Width?",
        QuestionType="TE",
        Selector="SL",
        Validation=dict(
            Settings=dict(Type="CustomValidation", ForceResponse="ON", CustomValidation=dict(Logic=logic))
        ),
    )
    loop = block(
        "source",
        ["QID1", "QID2"],
        Looping="Static",
        LoopingOptions=dict(Static=table, Randomization="All"),
    )
    pages = []
    values = []
    for i, key in enumerate(rows):
        url = table[key]["1"]
        target = 40 + i
        locator = f"q://{key}_QID2/ChoiceTextEntryValue"
        text = f'<img src="{url}"><br>Width ' + "${" + locator + "}"
        text += f". Bounds $e{{{target} - {locator}}} and $e{{{target} + {locator}}}."
        if i == 0:
            draft = text
        if i == 2:
            text = text.rsplit(locator, 1)[0] + locator.replace("QID2", "QID9") + "}."
        qid = f"QID{10+i}"
        add(qid, text, QuestionText_Unsafe=draft)
        pages.append(block(key, [qid]))
        values.append(
            dict(Field=f"target{key}", Type="Custom", Value="${q://" + key + "_QID1/QuestionText}")
        )
    draw = dict(Type="BlockRandomizer", FlowID="FL_draw", SubSet=3, EvenPresentation=False, Flow=pages)
    save = dict(Type="EmbeddedData", FlowID="FL_save", EmbeddedData=values)
    elements.extend(
        [
            dict(Element="BL", Payload=blocks),
            dict(Element="FL", Payload=dict(Type="Root", Flow=[loop, draw, save])),
        ]
    )
    return dict(SurveyEntry=dict(SurveyName="Widths"), SurveyElements=elements), graphics


def test_numbered_pipes_and_different_first_rows_after_reload():
    data, graphics = instrument()
    original = deepcopy(data)
    report = import_qsf(data, graphics=graphics)
    assert data == original
    survey = Survey.from_dict(report.survey.to_dict())
    assert not [
        d
        for d in report.diagnostics
        if d.feature in ("PipedText", "Looping", "Randomizer", "EmbeddedData")
    ]
    (rows,) = [a for a in report.assignments if a["kind"] == "loop_rows"]
    recaps = [a for a in report.assignments if a["kind"] == "loop_feedback"]
    assert len(recaps) == 3
    assert [a["recovered_operand"] for a in recaps if "recovered_operand" in a] == [
        dict(witness_id="QID10", referenced_id="QID9", local_id="QID2")
    ]
    assert any(d.feature == "EntryReference" for d in report.diagnostics)
    firsts = set()
    for seed in range(16):
        plan = survey.draw_question_plan(order_seed=seed, sampling_seed=seed)
        order = plan["block_order"][rows["order"]]
        firsts.add(order[0])
        for key, row in rows["rows"].items():
            width = survey[row["questions"][1]].render(
                {"run": {"block_positions": block_positions(plan["block_order"])}}
            )
            assert isinstance(width, QuestionFreeText)
            assert "numeric_range" not in width.to_dict()
            for answer in ("09.0", "0", "no estimate"):
                assert width._validate_answer({"answer": answer})["answer"] == answer
    assert len(firsts) == 3
    answers = {"loop_" + key + "_QID2": {"answer": key + ".250"} for key in rows["rows"]}
    for i, key in enumerate(("2", "5", "9")):
        question = survey[f"QID{10+i}"]
        text = question.render(
            dict(answers, scenario={"qsf_graphic_IM_" + key: "photo" + key})
        ).question_text
        assert "photo" + key in text and key + ".250" in text
        assert f"{40+i-int(key)-.25} and {40+i+int(key)+.25}" in text
    draws = [a for a in report.assignments if a["kind"] == "prompt_integer"]
    assert len({a["draw"] for a in draws}) == 3
    for key, record in zip(rows["rows"], draws):
        assert survey["loop_" + key + "_QID1"].question_text == survey["qsf_target" + key].question_text
        result = survey[record["question"]].answer_question_directly({record["draw"]: {"answer": 0.999}})
        assert result["answer"] == 9


@pytest.mark.parametrize("change", ["range", "scope", "optional", "disjunction", "draw", "attribute"])
def test_unsafe_loop_not_expanded(change):
    data, graphics = instrument()
    prompt, entry, *_ = [e["Payload"] for e in data["SurveyElements"]]
    settings = entry["Validation"]["Settings"]
    term = settings["CustomValidation"]["Logic"]["0"]["1"]
    if change == "range":
        term["RightOperand"] = "0"
    elif change == "scope":
        term["LoopAndMergeLoops"] = "BL_else,any"
    elif change == "optional":
        settings["ForceResponse"] = "OFF"
    elif change == "disjunction":
        term["Conjuction"] = "Or"
    elif change == "draw":
        prompt["QuestionText"] = "$e{1 / ${rand://int/1:9}}"
    else:
        prompt["QuestionText"] = '<span title="${rand://int/1:5}">x</span>'
    report = import_qsf(data, graphics=graphics)
    assert any(d.feature == "Looping" for d in report.diagnostics)


@pytest.mark.parametrize("change", ["no_copy", "other_text", "misaligned", "different_id"])
def test_unproven_recovery_keeps_the_malformed_reference(change):
    data, graphics = instrument()
    first, second, last = [e["Payload"] for e in data["SurveyElements"][2:5]]
    if change == "no_copy":
        last.pop("QuestionText_Unsafe")
    elif change == "other_text":
        second["QuestionText"] += "Different question"
    elif change == "misaligned":
        last["QuestionText"] = last["QuestionText"].replace("IM_9", "IM_5")
    else:
        last["QuestionText"] = last["QuestionText"].replace("9_QID9", "9_QID88")
    report = import_qsf(data, graphics=graphics)
    assert any(d.feature == "PipedText" and d.source_id == "QID12" for d in report.diagnostics)
    assert not any(a.get("recovered_operand") for a in report.assignments)


def test_strict_import_reports_unenforced_source_range(tmp_path):
    from tests.test_cli_qsf import invoke

    # Isolate the text question from the feedback and graphic review findings.
    data, _ = instrument()
    elements = data["SurveyElements"]
    entry = elements[1]
    blocks, flow = elements[-2:]
    blocks["Payload"] = blocks["Payload"][:1]
    block = blocks["Payload"][0]
    block["BlockElements"] = block["BlockElements"][1:]
    block["Options"]["LoopingOptions"]["Static"] = {"1": {"1": "A"}, "2": {"1": "B"}}
    flow["Payload"]["Flow"] = flow["Payload"]["Flow"][:1]
    data["SurveyElements"] = [entry, blocks, flow]
    lower = "+0008.99999999999999999"
    entry["Payload"]["Validation"]["Settings"]["CustomValidation"]["Logic"]["0"]["0"]["RightOperand"] = lower
    path = tmp_path / "width.qsf"
    path.write_text(json.dumps(data))
    destination = tmp_path / "width.ep"
    report = tmp_path / "review.json"
    result, receipt = invoke(path, destination, "--strict", "--report", str(report))
    assert result.exit_code == 5
    assert receipt["error"]["code"] == "QSF_REVIEW_REQUIRED"
    assert not destination.exists()
    summary = receipt["error"]["details"][0]
    assert summary["loop_rows"][0]["first_visit_ranges"] == {"QID2": {"gt": lower, "lte": "9"}}
    findings = json.loads(report.read_text())["diagnostics"]
    assert any(
        d["source_id"] == "QID2" and d["feature"] == "Validation"
        and "not enforced" in d["message"]
        for d in findings
    )


def test_cli_lists_range_and_recovery(tmp_path):
    from PIL import Image
    from tests.test_cli_qsf import invoke

    data, graphics = instrument()
    path = tmp_path / "feedback.qsf"
    path.write_text(json.dumps(data))
    options = []
    for i, key in enumerate(graphics):
        image = tmp_path / (key + ".png")
        Image.new("RGB", (2, 2), (i, 0, 0)).save(image)
        options.extend(["--graphic", key, str(image)])
    result, receipt = invoke(path, tmp_path / "feedback.ep", *options)
    assert result.exit_code == 0, result.output
    summary = receipt["data"]
    assert summary["loop_rows"][0]["first_visit_ranges"] == {"QID2": {"gt": "0", "lte": "9"}}
    assert summary["loop_feedback"][-1]["recovered_operand"]["witness_id"] == "QID10"
    assert summary["loop_prompt_fields"][0]["sources"]["target9"] == ["9", "QID1"]


def test_runner_accepts_unrestricted_text_on_every_visit():
    from edsl import Model
    from edsl.runner import Runner
    from edsl.runner.render import RenderService

    data, graphics = instrument()
    root = data["SurveyElements"][-1]["Payload"]
    root["Flow"] = root["Flow"][:1]
    survey = import_qsf(data, graphics=graphics).survey
    runner = Runner()
    handle = runner.submit(survey.by(Model("test", canned_response="no estimate")), cache=False)
    job = runner.service._jobs.get_definition(handle.job_id)
    (interview_id,) = job.interview_ids
    interview = runner.service._interviews.get_definition(handle.job_id, interview_id)
    renderer = RenderService(runner._storage)
    names = [n for n in interview.question_order if n.endswith("_QID2")]
    checked = []
    for task_id in interview.task_ids:
        task = runner.service._tasks.get_definition(handle.job_id, interview_id, task_id)
        if task.question_name not in names:
            continue
        prompt = renderer.render_task(handle.job_id, interview_id, task_id)
        assert "numeric_range" not in prompt.resolved_question
        assert "Enter a number" not in prompt.user_prompt
        checked.append(task.question_name)
    assert len(checked) == 3
    results = handle.results(stop_on_exception=True)
    assert all(results[0]["answer"][name] == "no estimate" for name in names)
