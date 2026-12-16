"""Resolve only independently corroborated text entries in pick-one alternatives."""

from copy import deepcopy
import json

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_import import instrument
from tests.test_cli_qsf import invoke


def pipe(qid):
    return "${q://" + qid + "/ChoiceTextEntryValue}"


def alternatives(reference="QID4"):
    data = instrument()
    elements = data["SurveyElements"]
    entry, rating, blocks, flow = [e["Payload"] for e in elements]
    entry.update(QuestionText="Votre objectif ?", QuestionText_Unsafe="Your goal?")
    rating.update(QuestionText="Votre avis. " + pipe(reference),
                  QuestionText_Unsafe="Rate " + pipe("QID2"))
    block = blocks[0]
    block["BlockElements"].reverse()
    del block["BlockElements"][2]["SkipLogic"]
    other = deepcopy(block)
    other["ID"] = "BL_copy"
    blocks.append(other)
    for i in (0, 2):
        e = deepcopy(elements[i // 2])
        q = e["Payload"]
        q["QuestionID"] = e["PrimaryAttribute"] = "QID" + str(4 - i // 2)
        other["BlockElements"][i]["QuestionID"] = q["QuestionID"]
        q["DataExportTag"] += "_copy"
        if i:
            q.update(QuestionText="Votre avis " + pipe("QID4"),
                     QuestionText_Unsafe="Rate " + pipe("QID4"))
        elements.append(e)
    flow["Flow"] = [dict(Type="BlockRandomizer", SubSet=1, FlowID="FL_draw",
                         Flow=flow["Flow"] + [dict(Type="Block", ID="BL_copy", FlowID="FL_copy")])]
    return data


@pytest.mark.parametrize("ref", ["QID4", "QID999"])
def test_entry_receipt_and_saved_draw(ref, tmp_path):
    data = alternatives(ref)
    original = deepcopy(data)
    report = import_qsf(data)
    assert data == original
    proof, = [r for r in report.questions if "recovered_entry_pipe" in r]
    assert proof["recovered_entry_pipe"] == dict(
        referenced_id=ref, local_id="QID2", witness_id="QID3", witness_entry="QID4", draw_id="FL_draw"
    )
    assert any(d.feature == "EntryReference" for d in report.diagnostics)
    assert not any(d.feature in ("Randomizer", "PipedText") for d in report.diagnostics)
    saved = Survey.from_dict(report.survey.to_dict())
    guards = {saved.questions[r.current_q].question_name: r.expression
              for r in saved.rule_collection if r.before_rule}
    assert guards["feedback"] == guards["consent"] != guards["consent_copy"]
    assert guards["feedback_copy"] == guards["consent_copy"]
    for suffix in ("", "_copy"):
        text = saved["consent" + suffix].question_text
        assert "feedback" + suffix + ".answer" in text and "Votre avis" in text
        assert "Rate " not in text and "${q://" not in text
    path = tmp_path / "source.qsf"
    path.write_text(json.dumps(data))
    output, receipt = invoke(path, tmp_path / "copy.ep")
    assert output.exit_code == 0, output.output
    assert receipt["data"]["recovered_entry_pipes"] == [
        dict(qid="QID1", flow_id="FL_2", **proof["recovered_entry_pipe"])
    ]


@pytest.mark.parametrize("change", ["valid", "draft", "wording", "witness", "two", "slot",
                                    "entry", "same_page", "attribute", "repeated", "defined"])
def test_reject_ambiguous_or_unnecessary_repair(change):
    data = alternatives()
    entry, rating, blocks, root, twin, proof = [e["Payload"] for e in data["SurveyElements"]]
    if change == "valid":
        rating["QuestionText"] = "Votre avis " + pipe("QID2")
    elif change == "draft":
        rating.pop("QuestionText_Unsafe")
    elif change == "wording":
        proof["QuestionText"] = "Different " + pipe("QID4")
    elif change == "witness":
        proof["QuestionText_Unsafe"] = "Rate " + pipe("QID2")
    elif change == "two":
        root["Flow"][0]["SubSet"] = 2
    elif change == "slot":
        blocks[1]["BlockElements"].reverse()
    elif change == "entry":
        twin["QuestionText_Unsafe"] = "Different"
    elif change == "same_page":
        for block in blocks:
            del block["BlockElements"][1]
    elif change == "attribute":
        rating["QuestionText"] = '<div title="' + pipe("QID4") + '">Votre avis</div>'
    elif change == "repeated":
        root["Flow"].append(dict(Type="Block", ID="BL_copy", FlowID="FL_more"))
    else:
        rating["QuestionText"] = "Votre avis " + pipe("QID3")
    report = import_qsf(data)
    assert not any("recovered_entry_pipe" in r for r in report.questions)
