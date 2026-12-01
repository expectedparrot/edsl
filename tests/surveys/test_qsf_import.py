import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread

import pytest

from edsl import FileStore, Model, Survey
from edsl.interop.qsf import QSFImportWarning, import_qsf


def instrument():
    choice = {
        "QuestionID": "QID1",
        "DataExportTag": "consent",
        "QuestionText": "Participer au café ?",
        "QuestionType": "MC",
        "Selector": "SAVR",
        "ChoiceOrder": ["7", "3"],
        "Choices": {"3": {"Display": "Non"}, "7": {"Display": "Oui"}},
    }
    follow = {
        "QuestionID": "QID2",
        "DataExportTag": "feedback",
        "QuestionText": "Votre avis ?",
        "QuestionType": "TE",
        "Selector": "SL",
    }
    skip = {
        "Condition": "Selected",
        "ChoiceLocator": "q://QID1/SelectableChoice/3",
        "SkipToDestination": "ENDOFSURVEY",
    }
    return {
        "SurveyEntry": {"SurveyName": "Café"},
        "SurveyElements": [
            {"Element": "SQ", "PrimaryAttribute": "QID2", "Payload": follow},
            {"Element": "SQ", "PrimaryAttribute": "QID1", "Payload": choice},
            {
                "Element": "BL",
                "Payload": [
                    {
                        "ID": "BL_1",
                        "Description": "Test",
                        "BlockElements": [
                            {
                                "Type": "Question",
                                "QuestionID": "QID1",
                                "SkipLogic": [skip],
                            },
                            {"Type": "Page Break"},
                            {"Type": "Question", "QuestionID": "QID2"},
                        ],
                    }
                ],
            },
            {
                "Element": "FL",
                "Payload": {
                    "Type": "Root",
                    "Flow": [{"Type": "Block", "ID": "BL_1", "FlowID": "FL_2"}],
                },
            },
        ],
    }


def test_source_order_crosswalk_skip_and_package(tmp_path):
    qsf = instrument()
    report = import_qsf(qsf)
    assert report.diagnostics == []
    assert [(q["qid"], q["edsl_names"]) for q in report.questions] == [
        ("QID1", ["consent"]),
        ("QID2", ["feedback"]),
    ]
    survey = Survey.from_qsf(qsf, strict=True)
    path = tmp_path / "survey.ep"
    survey.save(str(path))
    loaded = Survey.load(str(path))
    assert loaded.to_dict() == survey.to_dict()
    assert loaded.questions[0].question_options == ["Oui", "Non"]
    assert list(loaded.question_groups.values()) == [(0, 0), (1, 1)]
    for consent, next_question in (("Oui", "feedback"), ("Non", None)):
        session = loaded.start_session()
        session.answer("consent", consent)
        session.forward()
        assert session.current_name == next_question
        result = loaded.by(
            Model(
                "test",
                canned_response={"consent": json.dumps(consent), "feedback": "ok"},
            )
        ).run(
            disable_remote_inference=True,
            disable_remote_cache=True,
            cache=False,
            progress_bar=False,
        )[
            0
        ]
        assert result.answer.get("feedback") == ("ok" if next_question else None)


def test_url_encoding_and_uploaded_content(tmp_path):
    content = json.dumps(instrument(), ensure_ascii=False).encode("cp1252")
    path = tmp_path / "cafe.qsf"
    path.write_bytes(content)
    upload = FileStore(str(path))

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(content)

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            for source in (
                path,
                f"http://127.0.0.1:{server.server_port}/survey.qsf",
                upload,
            ):
                survey = Survey.from_qsf(source, encoding="cp1252")
                assert survey.name == "Café"
                assert survey.questions[0].question_text == "Participer au café ?"
        finally:
            server.shutdown()
            thread.join()


def test_reports_unresolved_source_flow_and_question_ids():
    data = instrument()
    root = data["SurveyElements"][-1]["Payload"]
    root["Flow"].append({"Type": "WebService", "FlowID": "FL_8"})
    data["SurveyElements"][1]["Payload"]["QuestionJS"] = "source script"
    report = import_qsf(data)
    assert {(d.source_id, d.feature) for d in report.diagnostics} == {
        ("FL_8", "WebService"),
        ("QID1", "QuestionJS"),
    }
    with pytest.warns(QSFImportWarning, match="FL_8"):
        assert Survey.from_qsf(data).question_names == ["consent", "feedback"]
    with pytest.raises(ValueError, match="QID1"):
        Survey.from_qsf(data, strict=True)


def test_repeated_block_occurrences_have_distinct_response_names():
    data = instrument()
    root = data["SurveyElements"][-1]["Payload"]
    root["Flow"].append({"Type": "Standard", "FlowID": "FL_3", "ID": "BL_1"})
    report = import_qsf(data)
    assert [(q["flow_id"], q["edsl_names"]) for q in report.questions] == [
        ("FL_2", ["consent"]),
        ("FL_2", ["feedback"]),
        ("FL_3", ["consent_2"]),
        ("FL_3", ["feedback_2"]),
    ]


def test_pick_one_joint_fields_and_conditional_followup(monkeypatch):
    from types import SimpleNamespace
    from edsl.questions import question_random

    ds = instrument()
    ds["SurveyElements"][2]["Payload"][0]["BlockElements"] = [
        {"Type": "Question", "QuestionID": "QID2"}
    ]
    root = ds["SurveyElements"][-1]["Payload"]
    (block,) = root["Flow"]
    children = [
        {
            "Type": "EmbeddedData",
            "EmbeddedData": [
                {"Field": "condition", "Value": label},
                {"Field": "color", "Value": color},
            ],
        }
        for label, color in (("alpha", "red"), ("beta", "blue"))
    ]
    root["Flow"] = [
        {"FlowID": "FL_3", "Type": "BlockRandomizer", "SubSet": 1, "Flow": children},
        {
            "Type": "Branch",
            "FlowID": "FL_4",
            "BranchLogic": {
                "Type": "BooleanExpression",
                "0": {
                    "Type": "If",
                    "0": {
                        "Type": "Expression",
                        "LogicType": "EmbeddedField",
                        "LeftOperand": "condition",
                        "Operator": "EqualTo",
                        "RightOperand": "alpha",
                    },
                },
            },
            "Flow": [block],
        },
    ]
    survey = Survey.from_qsf(ds, strict=True)
    for fraction, label, color, answered in (
        (0.2, "alpha", "red", True),
        (0.8, "beta", "blue", False),
    ):
        monkeypatch.setattr(
            question_random, "random", SimpleNamespace(random=lambda: fraction)
        )
        result = survey.by(Model("test", canned_response="sample")).run(
            disable_remote_cache=True,
            disable_remote_inference=True,
            cache=False,
            progress_bar=False,
        )[0]
        assert (result.answer["condition"], result.answer["color"]) == (label, color)
        assert (result.answer.get("feedback") is not None) == answered


def test_multi_answer_likert_uses_native_checkbox_grid():
    data = instrument()
    raw = data["SurveyElements"][0]["Payload"]
    raw.update(
        QuestionType="Matrix",
        Selector="Likert",
        SubSelector="MultipleAnswer",
        Choices={"1": {"Display": "Breakfast"}, "2": {"Display": "Dinner"}},
        Answers={"3": {"Display": "Tea"}, "4": {"Display": "Coffee"}},
    )
    matrix = import_qsf(data).survey.questions[1]
    assert matrix.question_type == "checkbox_matrix"
    value = {"Breakfast": ["Tea", "Coffee"], "Dinner": []}
    assert matrix._validate_answer({"answer": value})["answer"] == value


def rank_instrument():
    data = instrument()
    source = data["SurveyElements"][1]["Payload"]
    source.update(
        QuestionType="RO",
        Selector="VR",
        SubSelector="TX",
        QuestionText="Rank two.",
        DataExportTag="preference",
        Choices={
            "19": {"Display": "Tea"},
            "2": {"Display": "Juice"},
            "8": {"Display": "Water"},
        },
        ChoiceOrder=[2, 19, 8],
        Randomization={"Type": "All", "Advanced": None, "TotalRandSubset": ""},
        Validation={
            "Settings": {
                "ForceResponse": "ON",
                "Type": "ConsecutiveNumberRange",
                "MinConsecutiveChoices": "2",
                "MaxConsecutiveChoices": "2",
            }
        },
    )
    data["SurveyElements"][2]["Payload"][0]["BlockElements"] = [
        {"Type": "Question", "QuestionID": "QID1"}
    ]
    return data


def test_rank_source_columns_and_displayed_codes(tmp_path):
    import random

    report = import_qsf(rank_instrument())
    rank = report.rankings["preference"]
    assert list(rank.choices) == ["2", "19", "8"]
    assert report.source.questions[1].type == "rank"
    survey = report.as_survey(strict=True)
    assert survey.questions_to_randomize == ["preference"]
    path = str(tmp_path / "rank.ep")
    survey.save(path)
    # Force the option permutation through the runner's real assignment path.
    from unittest.mock import patch

    with patch.object(
        random, "sample", side_effect=lambda items, k: list(reversed(items))[:k]
    ):
        (row,) = (
            Survey.load(path)
            .by(Model("test", canned_response={"preference": "[0, 1]"}))
            .run(
                cache=False,
                disable_remote_cache=True,
                disable_remote_inference=True,
                stop_on_exception=True,
            )
        )
    order = row.data["question_to_attributes"]["preference"]["question_options"]
    assert order != list(rank.choices.values())
    assert row.answer["preference"] == order[:2]
    prompt = row.data["prompt"]["preference_user_prompt"].text
    assert [prompt.index(label) for label in order] == sorted(
        prompt.index(label) for label in order
    )
    cells = {"8": "1", "2": "", "19": "2"}
    assert rank.decode(cells) == ["Water", "Tea"]
    assert rank.encode(rank.decode(cells)) == cells
    empty = dict.fromkeys(cells, "NA")
    assert rank.decode(empty, blank="NA") is None
    assert rank.encode(None, blank="NA") == empty
    for invalid in (
        {"8": "1"},
        {"8": "1", "2": "1", "19": ""},
        dict(cells, **{"8": "3"}),
    ):
        with pytest.raises(ValueError):
            rank.decode(invalid)


@pytest.mark.parametrize(
    "bounds", [{}, {"MinConsecutiveChoices": "1", "MaxConsecutiveChoices": "2"}]
)
def test_ambiguous_rank_remains_a_converter_finding(bounds):
    data = rank_instrument()
    data["SurveyElements"][1]["Payload"]["Validation"]["Settings"] = {
        "Type": "ConsecutiveNumberRange",
        **bounds,
    }
    report = import_qsf(data)
    assert not report.rankings
    assert any(
        d.category == "import_review" and "bounds" in d.message
        for d in report.diagnostics
    )


@pytest.mark.parametrize(
    "question_type,selector,subselector,source_choice,feature",
    [
        ("RO", "DND", "TX", {"TextEntry": True}, "RankChoiceTextEntry"),
        ("MC", "MAVR", None, {"ExclusiveAnswer": True}, "ExclusiveCheckboxChoice"),
    ],
)
def test_native_gaps_have_source_identity(
    question_type, selector, subselector, source_choice, feature
):
    data = rank_instrument()
    q = data["SurveyElements"][1]["Payload"]
    q.update(
        QuestionType=question_type,
        Selector=selector,
        SubSelector=subselector,
        Answers={"1": {"Display": "Good"}, "2": {"Display": "Bad"}},
        Validation={"Settings": {"ForceResponse": "OFF", "Type": "None"}},
    )
    q["Choices"]["19"].update(source_choice)
    report = import_qsf(data)
    (gap,) = [d for d in report.diagnostics if d.category == "native_gap"]
    assert (gap.source_id, gap.feature) == ("QID1", feature)
    if source_choice:
        assert "19" in gap.message
    if question_type == "RO":
        assert not report.survey.questions
    with pytest.raises(ValueError):
        Survey.from_qsf(data, strict=True)


@pytest.mark.parametrize(
    "settings,optional",
    [
        ({"ForceResponse": "OFF", "ForceResponseType": "ON", "Type": "None"}, True),
        ({"ForceResponse": "ON", "Type": "None"}, False),
        ({"ForceResponse": "ON", "ForceResponseType": "RequestResponse"}, False),
        ({"ForceResponse": "OFF", "ForceResponseType": "RequestResponse"}, False),
        ({"ForceResponse": "OFF", "Type": "CustomValidation"}, False),
        ({"ForceResponse": "OFF", "CustomValidation": {"Logic": "example"}}, False),
        ({}, False),
    ],
)
def test_matrix_row_requirement_from_qsf(settings, optional):
    data = rank_instrument()
    source = data["SurveyElements"][1]["Payload"]
    source.pop("Randomization")
    source.update(
        QuestionType="Matrix",
        Selector="Likert",
        SubSelector="SingleAnswer",
        Answers={"1": {"Display": "Low"}, "2": {"Display": "High"}},
        Validation={"Settings": settings},
    )
    report = import_qsf(data)
    (matrix,) = report.survey.questions
    assert matrix.allow_partial is optional
    if optional:
        assert report.diagnostics == []
        assert matrix._validate_answer({"answer": {"Tea": "Low"}})["answer"] == {
            "Tea": "Low"
        }
    else:
        assert any(d.source_id == "QID1" for d in report.diagnostics)


def test_chou_matrix_source_columns():
    """Replay the original 20 coded cells when the OSF corpus is installed."""
    import csv
    import os
    from collections import Counter
    from pathlib import Path

    directory = os.environ.get("EDSL_QSF_CORPUS")
    if not directory:
        pytest.skip("Set EDSL_QSF_CORPUS to the OSF downloads directory")
    base = Path(directory)
    report = import_qsf(base / "d73z5/3f49d/Chou_et_al_2016_-_Study_3.qsf")
    src = next(q for q in report.source.questions if q.id == "QID10")
    (name,) = next(q["edsl_names"] for q in report.questions if q["qid"] == src.id)
    matrix = report.survey[name]
    assert matrix.allow_partial
    rows = {c.id: label for c, label in zip(src.choices, matrix.question_items)}
    scale = {
        c.recode or c.id: label for c, label in zip(src.scale, matrix.question_options)
    }
    codes = {v: k for k, v in scale.items()}
    counts = Counter()
    with (base / "microdata/3h7a8/chou raw - coded responses.csv").open(
        encoding="utf-8-sig"
    ) as f:
        reader = csv.DictReader(f)
        next(reader)
        import_ids = {
            key: json.loads(v)["ImportId"]
            for key, v in next(reader).items()
            if "QID10_" in v
        }
        columns = {key: rows[v.removeprefix("QID10_")] for key, v in import_ids.items()}
        assert len(set(columns.values())) == len(rows) == len(columns) == 20
        for record in reader:
            sparse = {
                label: scale[record[col]]
                for col, label in columns.items()
                if record[col]
            }
            if not sparse:
                counts["blank"] += 1
                continue
            received = matrix._validate_answer({"answer": sparse})["answer"]
            assert {
                col: codes[received[label]] if label in received else ""
                for col, label in columns.items()
            } == {col: record[col] for col in columns}
            counts["complete" if len(received) == len(rows) else "partial"] += 1
    assert counts == {"complete": 633, "partial": 25, "blank": 115}, counts
