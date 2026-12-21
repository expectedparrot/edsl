from copy import deepcopy

import pytest

from edsl import Survey
from edsl.coop.coop_humanize_schema import validate_humanize_schema
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument
from tests.surveys.test_qsf_page_timers import source


def clips():
    data = instrument([["clip", "rating"], ["again", "response"]])
    timed, _, raw = source()
    for i, name in enumerate(("clip", "again")):
        prompt = data["SurveyElements"][2 * i]["Payload"]
        prompt.update(QuestionType="DB", Selector="TB", QuestionText=(
            '<div>&nbsp;</div><audio width="320" preload="auto" controls autoplay=true audioclass="qmedia">'
            '<source type="audio/mp4" src="${lm://Field/1}"></audio>'
        ), QuestionText_Unsafe='<img src="https://example.org/old.png">')
        block = data["SurveyElements"][4]["Payload"][i]
        block["Options"] = {"Looping": "Static", "LoopingOptions": {
            "Randomization": "All",
            "Static": {n: {"1": f"https://example.org/{name}/{n}.m4a"} for n in ("3", "7")},
        }}
        qid = "QIDclock" + str(i)
        block["BlockElements"].append({"Type": "Question", "QuestionID": qid})
        data["SurveyElements"].append(dict(timed["SurveyElements"][-1], PrimaryAttribute=qid,
                                          Payload=dict(raw, QuestionID=qid)))
    return data


def test_loop_player_and_repeated_export_tags():
    data = clips()
    original = deepcopy(data)
    report = import_qsf(data)
    assert data == original
    assert len(report.video_settings) == len(report.page_timers) == 4
    saved = Survey.from_dict(report.survey.to_dict())
    validate_humanize_schema(saved, report.humanize_schema)
    for row in report.questions:
        if not row["edsl_names"]:
            continue
        name, = row["edsl_names"]
        if name not in report.video_settings:
            continue
        url = f'https://example.org/{row["qid"][3:]}/{row["loop_row"]}.m4a'
        assert saved[name].question_text == f"[audio] [{url}]"
        assert report.video_settings[name]["media_player"] == dict(
            kind="audio", src=url, preload="auto", width=320, controls=True, autoplay=True
        )
    assert {d.source_id for d in report.diagnostics if d.feature == "VideoEditorDraft"} == {"QIDclip", "QIDagain"}
    assert {(r["timer"]["source"]["qid"], r["timer"]["source"]["loop_row"])
            for r in report.page_timers} == {(f"QIDclock{i}", row) for i in (0, 1) for row in ("3", "7")}


@pytest.mark.parametrize("bad", ["", "http://example.org/s.mp3", "javascript:void(0)", "https://e.org/\" onload=\"x",
                                 "https://user@example.org/s.mp3", "${e://Field/song}"])
def test_unusable_cell_keeps_whole_block_under_review(bad):
    data = clips()
    data["SurveyElements"][4]["Payload"][0]["Options"]["LoopingOptions"]["Static"]["7"]["1"] = bad
    report = import_qsf(data)
    assert any(d.source_id == "BL_0" and d.feature == "Looping" for d in report.diagnostics)
    assert len(report.video_settings) == 2


@pytest.mark.parametrize("bad", ['<source src="https://example.org/${lm://Field/1}">',
                                 '<source src="${lm://Field/1}" onerror="x">',
                                 '<source src="${lm://Field/1}"><source src="https://example.org/s.mp3">'])
def test_requires_complete_single_media_source(bad):
    data = clips()
    data["SurveyElements"][0]["Payload"]["QuestionText"] = "<audio controls>" + bad + "</audio>"
    report = import_qsf(data)
    assert any(d.source_id == "BL_0" and d.feature == "Looping" for d in report.diagnostics)


def test_cli_identifies_each_clip_visit(tmp_path):
    import json
    from click.testing import CliRunner
    from edsl.__main__ import app

    path = tmp_path / "clips.qsf"
    path.write_text(json.dumps(clips()))
    result = CliRunner().invoke(app, ["surveys", "import-qsf", str(path), "--output", str(tmp_path / "clips.ep")])
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)["data"]
    visits = data["loop_media_players"]
    assert len(visits) == 4
    timers = json.loads((tmp_path / "clips.ep.qsf-report.json").read_text())["page_timers"]
    for row in visits:
        assert data["media_players"][row["question"]]["src"].endswith("/" + row["loop_row"] + ".m4a")
        timer, = [t for t in timers if t["flow_id"] == row["flow_id"] and t["loop_row"] == row["loop_row"]]
        assert timer["timer"]["source"]["loop_row"] == row["loop_row"]
