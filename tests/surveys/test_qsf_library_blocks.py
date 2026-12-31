from copy import deepcopy
import json

from click.testing import CliRunner
import pytest

from edsl import Survey
from edsl.__main__ import app
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument


def material():
    parent = instrument([[], ["local"]])
    target, _ = parent["SurveyElements"][-2]["Payload"]
    target.update(Type="Standard", SubType="Reference", LibraryID="UR_x", ReferencedBlockID="LB_y")
    donor = instrument([["unused"], ["a", "b"]])
    blocks = donor["SurveyElements"][-2]["Payload"]
    blocks[1].update(Type="Standard")
    blocks[1]["BlockElements"].insert(1, {"Type": "Page Break"})
    donor["SurveyElements"][-2]["Payload"] = {"0": blocks[0], "1": blocks[1]}
    return parent, donor


def test_exact_block_only_and_both_documents_are_preserved():
    host, donor = material()
    before = deepcopy((host, donor))
    draft = import_qsf(host)
    assert any(d.feature == "LibraryBlock" for d in draft.diagnostics)
    sources = {"BL_0": (donor, "BL_1")}
    report = import_qsf(host, library_blocks=sources, include_archived_questions=True)
    assert report.library_blocks == {"BL_0": {
        "library_id": "UR_x", "referenced_block_id": "LB_y",
        "source_block_id": "BL_1", "question_ids": ["QIDa", "QIDb"],
    }}
    assert not any(d.feature == "LibraryBlock" for d in report.diagnostics)
    assert [(x["flow_id"], x["qid"]) for x in report.questions] == [
        ("FL_0", "QIDa"), ("FL_0", "QIDb"), ("FL_1", "QIDlocal"),
    ]
    assert [el.kind for el in report.source.blocks[0].elements] == ["question", "page_break", "question"]
    survey = Survey.from_qsf(host, library_blocks=sources)
    assert Survey.from_dict(survey.to_dict()).question_names == ["a", "b", "local"]
    assert (host, donor) == before


@pytest.mark.parametrize("case", ["unknown", "live", "absent", "duplicate", "collision", "settings",
                                  "ambiguous", "nested", "trash", "changed_id"])
def test_do_not_guess_the_binding(case):
    host, donor = material()
    target, _ = host["SurveyElements"][-2]["Payload"]
    block = donor["SurveyElements"][-2]["Payload"]["1"]
    key = "BL_0"
    if case == "unknown":
        key = "BL_unknown"
    elif case == "live":
        target["BlockElements"].append({"Type": "Question", "QuestionID": "QIDlocal"})
    elif case == "absent":
        donor["SurveyElements"].pop(1)
    elif case == "duplicate":
        donor["SurveyElements"].append(deepcopy(donor["SurveyElements"][1]))
    elif case == "collision":
        host["SurveyElements"].append(deepcopy(donor["SurveyElements"][1]))
    elif case == "settings":
        target["Options"] = {"RandomizeQuestions": "Advanced"}
        block["Options"] = {"RandomizeQuestions": "false"}
    elif case == "ambiguous":
        donor["SurveyElements"][-2]["Payload"]["2"] = deepcopy(block)
    elif case == "nested":
        block["ReferencedBlockID"] = "LB_z"
    elif case == "trash":
        block["Type"] = "Trash"
    else:
        donor["SurveyElements"][1]["PrimaryAttribute"] = "QIDchanged"
    with pytest.raises(ValueError):
        import_qsf(host, library_blocks={key: (donor, "BL_1")})


def test_cli_supplies_local_qsf_and_rejects_duplicate_binding(tmp_path):
    host, donor = material()
    paths = [tmp_path / name for name in ("host.qsf", "donor.qsf")]
    for path, data in zip(paths, [host, donor]):
        path.write_text(json.dumps(data))
    args = ["surveys", "import-qsf", str(paths[0]), "--output", str(tmp_path / "test.ep")]
    binding = ["--library-block", "BL_0", str(paths[1]), "BL_1"]
    runner = CliRunner()
    bad = runner.invoke(app, args + binding * 2)
    assert bad.exit_code != 0 and "only once" in bad.output
    run = runner.invoke(app, args + binding)
    assert run.exit_code == 0, run.output
    summary = json.loads(run.output)["data"]
    assert summary["missing_library_blocks"] == []
    assert summary["library_blocks"]["BL_0"]["question_ids"] == ["QIDa", "QIDb"]
