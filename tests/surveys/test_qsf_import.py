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


def test_checkbox_matrix_exclusive_columns_are_per_row_and_follow_answer_ids():
    from edsl.questions.exceptions import QuestionAnswerValidationError

    data = instrument()
    data["SurveyElements"][0]["Payload"].update(
        QuestionType="Matrix", Selector="Likert", SubSelector="MultipleAnswer",
        Choices={"1": {"Display": "Breakfast"}, "2": {"Display": "Dinner"}},
        AnswerOrder=[7, 3, 9, 4],
        Answers={
            "3": {"Display": "Tea", "ExclusiveAnswer": False},
            "4": {"Display": "Coffee"},
            "7": {"Display": "Neither", "ExclusiveAnswer": True},
            "9": {"Display": "Unknown", "ExclusiveAnswer": "true"},
        },
    )
    matrix = Survey.from_dict(import_qsf(data).survey.to_dict()).questions[1]
    assert matrix.exclusive_options == ["Neither", "Unknown"]
    answer = {"Breakfast": ["Tea", "Coffee"], "Dinner": ["Neither"]}
    assert matrix._validate_answer({"answer": answer})["answer"] == answer
    for conflict in (["Neither", "Coffee"], ["Unknown", "Neither"]):
        with pytest.raises(QuestionAnswerValidationError):
            matrix._validate_answer({"answer": {**answer, "Dinner": conflict}})


def test_checkbox_matrix_exclusive_selection_satisfies_minimum():
    from edsl.questions.question_checkbox_matrix import QuestionCheckboxMatrix
    from edsl.questions.exceptions import QuestionErrors

    spec = dict(question_name="days", question_text="Which days?", question_items=["A", "B"],
                question_options=["Mon", "Tue", "None"], min_selections=2)
    matrix = QuestionCheckboxMatrix(**spec, exclusive_options=["None"])
    answer = {"A": ["None"], "B": ["Mon", "Tue"]}
    assert matrix._validate_answer({"answer": answer})["answer"] == answer
    for _ in range(10):
        matrix._validate_answer(matrix._simulate_answer())
    for invalid in (["Wed"], ["Mon", "Mon"], "Mon"):
        with pytest.raises(QuestionErrors):
            QuestionCheckboxMatrix(**spec, exclusive_options=invalid)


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
        random.Random,
        "sample",
        side_effect=lambda items, k: list(reversed(items))[:k],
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
    "settings,optional",
    [
        ({"ForceResponse": "OFF", "ForceResponseType": "ON", "Type": "None"}, True),
        ({"ForceResponse": "ON", "Type": "None"}, False),
        ({"ForceResponse": "ON", "ForceResponseType": "RequestResponse"}, True),
        ({"ForceResponse": "OFF", "ForceResponseType": "RequestResponse"}, True),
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
        if settings.get("ForceResponseType") == "RequestResponse":
            presentation = report.humanize_schema["questions"][matrix.question_name]
            assert presentation["optional"] is True
            assert presentation.get("request_response", False) is (settings["ForceResponse"] == "ON")
        else:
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


def test_exclusive_checkbox_writein_uses_source_choice_ids(tmp_path):
    from edsl import Results
    from edsl.questions.exceptions import QuestionAnswerValidationError
    from edsl.coop.coop_humanize_schema import (
        with_native_question_defaults,
        validate_humanize_schema,
    )

    data = rank_instrument()
    raw = data["SurveyElements"][1]["Payload"]
    raw.update(
        QuestionType="MC",
        Selector="MAVR",
        Validation={"Settings": {"ForceResponse": "OFF"}},
    )
    raw.pop("Randomization")
    raw["Choices"]["19"]["ExclusiveAnswer"] = True
    raw["Choices"]["8"]["TextEntry"] = True
    report = import_qsf(data)
    path = str(tmp_path / "checkbox.ep")
    report.survey.save(path)
    survey = Survey.load(path)
    q = survey.questions[0]
    assert q.exclusive_options == ["Tea"] and q.other_option_text == "Water"
    schema = with_native_question_defaults(survey, None)
    validate_humanize_schema(survey, schema)
    assert schema["questions"][q.question_name] == {"exclusive_options": ["Tea"]}
    q.use_code = True
    reply = [q.question_options.index("Juice"), "Water: sparkling"]
    run = survey.by(
        Model("test", canned_response={q.question_name: json.dumps(reply)})
    ).run(
        cache=False,
        disable_remote_cache=True,
        disable_remote_inference=True,
        progress_bar=False,
    )
    path = str(tmp_path / "result.ep")
    run.save(path)
    answer = Results.load(path)[0].answer[q.question_name]
    assert answer == ["Juice", "Water: sparkling"]
    assert report.checkboxes[q.question_name].encode(answer) == {
        "selected": ["2", "8"],
        "write_ins": {"8": "sparkling"},
    }
    mixed = {"answer": [q.question_options.index("Tea"), "Water: sparkling"]}
    with pytest.raises(QuestionAnswerValidationError) as invalid:
        q._validate_answer(mixed)
    assert invalid.value.data == mixed
    for _ in range(20):
        q._validate_answer(q._simulate_answer(human_readable=False))


def test_rank_attached_values_follow_labels_in_shuffled_interview(tmp_path):
    from edsl import Results
    from edsl.questions.exceptions import QuestionAnswerValidationError
    from unittest.mock import patch
    import random

    data = rank_instrument()
    q = data["SurveyElements"][1]["Payload"]
    q["Choices"]["2"].update(
        TextEntry="true", TextEntryValidation="ValidNumber", TextEntryForceResponse=True
    )
    q["Choices"]["8"]["TextEntry"] = True
    report = import_qsf(data)
    survey = report.as_survey(strict=True)
    path = str(tmp_path / "rank.ep")
    survey.save(path)
    survey = Survey.load(path)
    with patch.object(
        random.Random,
        "sample",
        side_effect=lambda items, k: list(reversed(items))[:k],
    ):
        reply = {"ranking": [0, 2], "choice_values": {"Juice": 0, "Water": "sparkling"}}
        results = survey.by(
            Model("test", canned_response={"preference": json.dumps(reply)})
        ).run(
            cache=False,
            disable_remote_cache=True,
            disable_remote_inference=True,
            progress_bar=False,
        )
    path = str(tmp_path / "rank-results.ep")
    results.save(path)
    result = Results.load(path)[0]
    assert result.answer["preference"] == {
        "ranking": ["Water", "Juice"],
        "choice_values": reply["choice_values"],
    }
    assert "choice_values" in result["prompt"]["preference_user_prompt"].text
    crosswalk = report.rankings["preference"]
    cells = ({"2": "2", "19": "", "8": "1"}, {"2": "0", "8": "sparkling"})
    assert crosswalk.encode_response(result.answer["preference"]) == cells
    assert crosswalk.decode_response(*cells) == result.answer["preference"]
    human = Results.from_human_responses(
        survey,
        [
            {
                "response_uuid": "human",
                "response_json_string": json.dumps(
                    {
                        "preference": {
                            "answer": result.answer["preference"],
                            "question_presented": True,
                        }
                    }
                ),
            }
        ],
    )
    human_path = str(tmp_path / "human.ep")
    human.save(human_path)
    assert (
        crosswalk.encode_response(Results.load(human_path)[0].answer["preference"])
        == cells
    )
    q = survey.questions[0]
    for invalid in [
        {"ranking": [0, 0], "choice_values": {"Juice": 0}},
        {"ranking": [0, 1], "choice_values": {}},
        {"ranking": [0, 1], "choice_values": {"Juice": 0, "Water": "unranked"}},
        {"ranking": [0, 2], "choice_values": {"Juice": False}},
    ]:
        with pytest.raises(QuestionAnswerValidationError):
            q._validate_answer({"answer": invalid})


def test_osf_attached_rank_and_checkbox_examples():
    import os
    from pathlib import Path
    from edsl.questions.exceptions import QuestionAnswerValidationError

    if not os.environ.get("EDSL_QSF_CORPUS"):
        pytest.skip("Set EDSL_QSF_CORPUS to the OSF downloads directory")
    base = Path(os.environ["EDSL_QSF_CORPUS"])
    for file_id, qid in [("ag57m", "QID6"), ("vefw8", "QID408"), ("2j54x", "QID125")]:
        report = import_qsf(next(base.glob(f"*/{file_id}/*.qsf")))
        (name,) = next(q["edsl_names"] for q in report.questions if q["qid"] == qid)
        q = report.survey[name]
        if qid == "QID125":
            assert q.exclusive_options == ["None of the above"]
            assert "social support" in q.other_option_text
            assert q.question_options.count(q.other_option_text) == 1
            assert q.inline_other == "optional"
            mapping = report.checkboxes[name]
            assert mapping.encode(["None of the above"])["selected"] == ["7"]
            assert mapping.encode([q.other_option_text + ": club"]) == {
                "selected": ["8"],
                "write_ins": {"8": "club"},
            }
            continue
        columns = report.rankings[name]
        cells = {cid: str(pos) for pos, cid in enumerate(columns.choices, start=1)}
        if qid == "QID6":
            assert len(q.choice_fields) == 10
            values = dict.fromkeys(cells, "0")
            assert all(
                field["minimum"] == 0 and field["maximum"] == 500 and field["required"]
                for field in q.choice_fields.values()
            )
            with pytest.raises(QuestionAnswerValidationError):
                columns.decode_response(cells, dict(values, **{"1": "501"}))
        else:
            assert q.choice_fields == {"Other": {"type": "text"}}
            values = {"5": ""}
        assert columns.encode_response(columns.decode_response(cells, values)) == (
            cells,
            values,
        )


def test_unknown_attached_rank_validation_keeps_source_identity():
    data = rank_instrument()
    raw = data["SurveyElements"][1]["Payload"]
    raw["Choices"]["19"].update(TextEntry=True, TextEntryValidation="ValidEmailAddress")
    report = import_qsf(data)
    assert not report.rankings
    assert any(
        d.source_id == "QID1"
        and "Choice 19" in d.message
        and "ValidEmailAddress" in d.message
        for d in report.diagnostics
    )


@pytest.mark.parametrize(
    "policy,expected",
    [
        ({"Type": "SubSet", "TotalRandSubset": "1"}, 1),
        ({"Type": "SubSet", "TotalRandSubset": "3"}, None),
        ({"Type": "SubSet", "TotalRandSubset": "1", "Advanced": {"Fixed": [7]}}, None),
    ],
)
def test_simple_single_choice_subset_and_unsupported_variants(policy, expected):
    data = instrument()
    data["SurveyElements"][1]["Payload"]["Randomization"] = policy
    report = import_qsf(data)
    question = report.survey["consent"]
    assert question.option_sample_size == expected
    assert question.question_options == ["Oui", "Non"]
    assert any(d.feature == "Randomization" for d in report.diagnostics) == (
        expected is None
    )


def test_movie_vacuum_source_draws():
    from pathlib import Path
    import os

    directory = os.environ.get("EDSL_QSF_CORPUS")
    if not directory:
        pytest.skip("Set EDSL_QSF_CORPUS to the OSF downloads directory")
    report = import_qsf(
        Path(directory) / "3tmb6/rjefs/Choice_Self_Expression_Study_3.qsf"
    )
    sources = {q.id: q for q in report.source.questions}
    names = {q["qid"]: q["edsl_names"][0] for q in report.questions if q["edsl_names"]}
    for qid, size in (("QID4", 30), ("QID5", 3), ("QID6", 30), ("QID7", 3)):
        question = report.survey[names[qid]]
        assert len(question.question_options) == 30
        assert question.option_sample_size == (3 if size == 3 else None)
        assert (question.question_name in report.survey.questions_to_randomize) == (
            size == 30
        )
        source_ids = {
            label: choice.id
            for label, choice in zip(question.question_options, sources[qid].choices)
        }
        assert len(set(source_ids.values())) == 30
        # Run the arm in isolation. Balanced assignment to arms is a separate flow policy.
        arm = report.survey.subset(question.question_name)

        def first_option(user_prompt, system_prompt, files_list):
            return json.dumps(
                min((s for s in source_ids if s in user_prompt), key=user_prompt.index)
            )

        row = arm.by(Model("test", func=first_option)).run(
            disable_remote_inference=True,
            disable_remote_cache=True,
            cache=False,
            stop_on_exception=True,
        )[0]
        shown = row["randomization"]["option_orders"][question.question_name]
        assert len({source_ids[label] for label in shown}) == size
        assert source_ids[row.answer[question.question_name]] == source_ids[shown[0]]
    assert not any(
        d.feature == "Randomization" and d.source_id in names
        for d in report.diagnostics
    )


@pytest.mark.parametrize("selector", ["SAVR", "MAVR"])
@pytest.mark.parametrize(
    "settings,checks",
    [
        ({"TextEntryForceResponse": "ON"}, ["TextEntryForceResponse"]),
        (
            {"TextEntryValidation": "ValidNumber"},
            ["TextEntryValidation", "ValidNumber"],
        ),
        ({"TextEntryValidation": "None", "TextEntryForceResponse": "OFF"}, []),
        (
            {"TextEntryForceResponse": True, "TextEntryValidation": "ValidNumber"},
            ["TextEntryForceResponse", "ValidNumber"],
        ),
    ],
)
def test_mc_write_in_checks_in_strict_import(selector, settings, checks):
    data = rank_instrument()
    raw = data["SurveyElements"][1]["Payload"]
    raw.update(
        QuestionType="MC",
        Selector=selector,
        Validation={"Settings": {"ForceResponse": "OFF"}},
    )
    raw.pop("Randomization")
    raw["Choices"]["8"].update(TextEntry=True, **settings)
    report = import_qsf(data)
    question = report.survey.questions[0]
    assert question.other_option_text == "Water"
    required = "TextEntryForceResponse" in checks
    if selector == "MAVR":
        assert question.inline_other == ("required" if required else "optional")
    elif required:
        assert question.write_in_options == {"Water": "required"}
    checks = [check for check in checks if check != "TextEntryForceResponse"]
    if checks:
        assert any(
            d.source_id == "QID1"
            and "Choice 8 (Water)" in d.message
            and all(check in d.message for check in checks)
            for d in report.diagnostics
        )
        with pytest.raises(ValueError, match="write-in checks"):
            report.as_survey(strict=True)
    else:
        report.as_survey(strict=True)


@pytest.mark.parametrize(
    "places, valid, invalid", [(0, "2.00", "2.01"), (2, "2.50", "2.501")]
)
def test_imported_numeric_precision_survives_package(tmp_path, places, valid, invalid):
    from edsl.questions.exceptions import QuestionAnswerValidationError

    data = instrument()
    raw = data["SurveyElements"][0]["Payload"]
    raw["Validation"] = {
        "Settings": {
            "Type": "ContentType",
            "ContentType": "ValidNumber",
            "ValidNumber": {"Min": "-3", "Max": "4", "NumDecimals": str(places)},
        }
    }
    report = import_qsf(data)
    path = tmp_path / "numeric.ep"
    report.as_survey(strict=True).save(str(path))
    question = Survey.load(str(path)).questions[1]
    assert (
        question.question_type,
        question.min_value,
        question.max_value,
        question.max_decimal_places,
    ) == ("numerical", -3, 4, places)
    assert question._validate_answer({"answer": valid})["answer"] == float(valid)
    for answer in [invalid, "Final answer: 2.00000000000000001", "5"]:
        with pytest.raises(QuestionAnswerValidationError):
            question._validate_answer({"answer": answer})


def test_nps_scale_uses_numeric_answers_and_source_choice_ids():
    data = instrument()
    raw = data["SurveyElements"][1]["Payload"]
    raw.update(
        Selector="NPS",
        Choices=[{"Display": str(n)} for n in range(11)],
        ChoiceOrder=list(range(11)),
        ColumnLabels=[{"Display": s} for s in ("Never", "Sometimes", "Daily")],
    )
    report = import_qsf(data)
    survey = Survey.from_dict(report.survey.to_dict())
    item = survey.questions[0]
    assert item.question_type == "linear_scale"
    assert item.question_options == list(range(11))
    assert item.option_labels == {0: "Never", 5: "Sometimes", 10: "Daily"}
    assert report.skips[0]["choice"] == 3
    for value, next_question in ((0, "feedback"), (3, None), (10, "feedback")):
        session = survey.start_session()
        session.answer("consent", value)
        session.forward()
        assert session.current_name == next_question


@pytest.mark.parametrize(
    "change",
    [
        {"RecodeValues": {"2": "20"}},
        {"ChoiceOrder": list(reversed(range(11)))},
        {"QuestionJS": "custom choices"},
        {"ColumnLabels": [{"Display": "{{ label }}"}]},
        {"DynamicChoices": {"Type": "Dynamic"}},
    ],
)
def test_unsupported_nps_configuration_keeps_question_in_review(change):
    data = instrument()
    raw = data["SurveyElements"][1]["Payload"]
    raw.update(
        Selector="NPS",
        Choices=[{"Display": str(n)} for n in range(11)],
        ChoiceOrder=list(range(11)),
    )
    raw.update(change)
    report = import_qsf(data)
    assert report.questions[0]["edsl_names"] == []
    assert any("NPS" in diagnostic.message for diagnostic in report.diagnostics)


def choice_free_passage():
    data = instrument()
    raw = data["SurveyElements"][1]["Payload"]
    raw.update(
        Choices=[],
        ChoiceOrder=[],
        QuestionText="Read the passage.<br>Then continue.",
        Validation={"Settings": {"ForceResponse": "OFF", "ForceResponseType": "ON"}},
    )
    del data["SurveyElements"][2]["Payload"][0]["BlockElements"][0]["SkipLogic"]
    return data, raw


@pytest.mark.parametrize("policy", [{}, {"TotalRandSubset": ""}, {"Type": "All"}])
def test_choice_free_passage_round_trip(tmp_path, policy):
    data, raw = choice_free_passage()
    raw["Randomization"] = policy
    report = import_qsf(data)
    assert raw["Randomization"] == policy
    assert report.questions[0]["edsl_names"] == ["consent"]
    package = str(tmp_path / "reading.ep")
    report.survey.save(package)
    survey = Survey.load(package)
    assert survey.question_names == ["consent", "feedback"]
    message = survey.questions[0]
    assert message.question_type == "survey_message"
    assert message.question_text == "Read the passage.\nThen continue."
    assert message.answer_question_directly()["answer"] == "continued"


@pytest.mark.parametrize(
    "changes",
    [
        {"DynamicChoices": {"Locator": "q://QID2/ChoiceGroup/AllChoices"}},
        {"Randomization": {"TotalRandSubset": "1"}},
        {"Randomization": {"TotalRandSubset": "", "Advanced": {"Pool": [1]}}},
        {"Choices": None},
        {"ChoiceOrder": ["4"]},
        {"Selector": "NPS"},
        {"Validation": {"Settings": {"ForceResponse": "ON"}}},
        {"QuestionJS": "this.clickNextButton();"},
        {"QuestionText_Unsafe": "<script>buildChoices()</script>"},
        {"QuestionText": '<img src="stimulus.png">'},
        {"QuestionText": "${e://Field/word}"},
        {"DataVisibility": {"Hidden": True}},
        {"QuestionText": "<br>"},
    ],
)
def test_incomplete_or_interactive_choice_bank_stays_unmapped(changes):
    data, raw = choice_free_passage()
    raw.update(changes)
    report = import_qsf(data)
    assert report.questions[0]["edsl_names"] == []


@pytest.mark.parametrize("archived", [False, True])
def test_choice_free_message_uses_authored_text_and_styles(tmp_path, archived):
    data, raw = choice_free_passage()
    raw.update(
        QuestionText='Read <span style="text-decoration:underline;letter-spacing:1px">this passage</span>.',
        QuestionText_Unsafe="<b>Obsolete instructions</b>",
    )
    if archived:
        data["SurveyElements"][2]["Payload"][0]["BlockElements"].pop(0)
    report = import_qsf(data, include_archived_questions=True)
    bank = report.archived_questions if archived else report
    path = str(tmp_path / "passage.ep")
    bank.survey.save(path, sync_coop=False)
    restored = Survey.git.load(path, sync_coop=False)
    assert restored["consent"].question_text == "Read this passage."
    assert restored["consent"].question_type == "survey_message"
    assert bank.humanize_schema["questions"]["consent"]["prompt_content"] == [
        "Read ",
        {"tag": "span", "style_id": 1, "children": ["this passage"]},
        ".",
    ]
    assert (
        "text-decoration: underline; letter-spacing: 1px;"
        in bank.message_css["consent"]
    )
    assert raw["QuestionText_Unsafe"] == "<b>Obsolete instructions</b>"


@pytest.mark.parametrize("force, optional", [("ON", False), ("OFF", True)])
def test_drag_ranking_starts_unanswered_and_exports_source_positions(force, optional):
    data, raw = choice_free_passage()
    raw.update(
        QuestionType="RO",
        Selector="DND",
        Choices={"7": {"Display": "Seven"}, "3": {"Display": "Three"}},
        ChoiceOrder=["7", "3"],
        Randomization={"Type": "All"},
        Validation={"Settings": {"Type": "None", "ForceResponse": force}},
    )
    report = import_qsf(data)
    survey = Survey.from_dict(report.survey.to_dict())
    assert survey["consent"].num_selections == 2
    assert "consent" in survey.questions_to_randomize
    settings = {"initial_ranking": "empty", "optional": optional}
    assert report.humanize_schema["questions"]["consent"] == settings
    rank = report.rankings["consent"]
    assert rank.encode(None) == {"7": "", "3": ""}
    assert rank.encode({"Seven": 2, "Three": 1}) == {"7": "2", "3": "1"}
    for bad in ({"Seven": 2, "Three": 2}, {"Seven": 1, "Three": True}):
        with pytest.raises(ValueError):
            rank.encode(bad)
    assert rank.decode({"7": "2", "3": "1"}) == ["Three", "Seven"]
    with pytest.raises(ValueError):
        rank.decode({"7": "1", "3": ""})

    data["SurveyElements"][2]["Payload"][0]["BlockElements"].pop(0)
    archive = import_qsf(data, include_archived_questions=True).archived_questions
    assert archive.humanize_schema["questions"]["consent"] == settings


@pytest.mark.parametrize("selector", ["SB", "RB", "VR", "HR"])
def test_rank_all_preserves_choice_ids_and_blank_response(tmp_path, selector):
    data, raw = choice_free_passage()
    raw.update(
        QuestionType="RO",
        Selector=selector,
        Choices={"7": {"Display": "Seven"}, "3": {"Display": "Three"}},
        ChoiceOrder=["7", "3"],
        Validation={"Settings": {"Type": "Consecutive"}},
    )
    report = import_qsf(data)
    rank = report.rankings["consent"]
    path = str(tmp_path / "rank.ep")
    report.survey.save(path)
    q = Survey.load(path).questions[0]
    assert q.question_type == "rank" and q.num_selections == 2
    assert rank.decode({"7": "2", "3": "1"}) == ["Three", "Seven"]
    assert rank.encode(["Three", "Seven"]) == {"7": "2", "3": "1"}
    assert rank.decode(rank.encode(None)) is None
    with pytest.raises(ValueError):
        rank.decode({"7": "1", "3": ""})


@pytest.mark.parametrize(
    "changes",
    [
        {"DynamicChoices": {"Type": "Dynamic"}},
        {"Randomization": {"Type": "SubSet", "TotalRandSubset": 1}},
        {"Validation": {"Settings": {"Type": "None"}}},
        {"QuestionJS": "this.hideChoice(7)"},
    ],
)
def test_rank_all_requires_fixed_source_domain(changes):
    data, raw = choice_free_passage()
    raw.update(
        QuestionType="RO",
        Selector="RB",
        Choices={"7": {"Display": "Seven"}, "3": {"Display": "Three"}},
        ChoiceOrder=["7", "3"],
        Validation={"Settings": {"Type": "Consecutive"}},
    )
    raw.update(changes)
    assert not import_qsf(data).questions[0]["edsl_names"]


def test_bounded_constant_sum_preserves_range_order_and_optional_submission(tmp_path):
    from edsl.questions.exceptions import QuestionAnswerValidationError

    data = instrument()
    q = data["SurveyElements"][1]["Payload"]
    q.update(
        QuestionType="CS",
        Selector="VRTL",
        SubSelector="TX",
        Configuration={"CSSliderMin": "0", "CSSliderMax": 100},
        ClarifyingSymbolType="After",
        ClarifyingSymbol="%",
        Validation={
            "Settings": {
                "Type": "ChoicesTotal",
                "ChoiceTotal": "100",
                "EnforceRange": "ON",
            }
        },
    )
    block = data["SurveyElements"][2]["Payload"][0]
    block["BlockElements"][0].pop("SkipLogic")
    report = import_qsf(data)
    saved = str(tmp_path / "budget.ep")
    report.survey.save(saved, sync_coop=False)
    restored = Survey.git.load(saved, sync_coop=False)["consent"]
    assert restored.question_options == ["Oui", "Non"]
    assert restored.budget_sum == 100 and "percentage" in restored.question_text
    assert report.humanize_schema["questions"]["consent"] == {"optional": True}
    validate = restored.create_response_model()
    assert validate(answer=[99.25, 0.75]).answer == [99.25, 0.75]
    assert validate(answer=[0, 100]).answer == [0, 100]
    for invalid in [[-1, 101], [80, 30], [20, 60]]:
        with pytest.raises(QuestionAnswerValidationError):
            validate(answer=invalid)
    q["Validation"]["Settings"]["ForceResponse"] = "ON"
    assert "consent" not in import_qsf(data).humanize_schema["questions"]
    q["Configuration"]["CSSliderMax"] = "150"
    assert import_qsf(data).survey["consent"].question_type == "budget"
    for key, value in [
        ("CSSliderMin", 51),
        ("CSSliderMax", 49),
        ("CSSliderMin", -1),
        ("CSSliderMax", "not a number"),
    ]:
        q["Configuration"] = {"CSSliderMin": 0, "CSSliderMax": 100, key: value}
        assert "consent" not in import_qsf(data).survey.question_names
    q["Configuration"] = {"CSSliderMin": 0, "CSSliderMax": 100}
    q["DefaultChoices"] = {"7": {"Value": "50"}}
    assert "consent" not in import_qsf(data).survey.question_names


@pytest.mark.parametrize(("force", "size", "hint"), [
    ("ON", "Medium", True), ("OFF", "Large", False), (None, "Small", None)
])
def test_import_freehand_drawing_live_and_archived(tmp_path, force, size, hint):
    from edsl import QuestionDrawing
    from edsl.coop.coop_humanize_schema import validate_humanize_schema

    data, raw = choice_free_passage()
    raw.update(
        QuestionType="Draw", Selector="Signature", QuestionText="Draw the trend.",
        Configuration={"BoxSize": size}, Validation={},
    )
    if force:
        raw["Validation"]["Settings"] = {"ForceResponse": force}
    if hint is not None:
        raw["Configuration"]["ShowBackgroundText"] = hint
    live = import_qsf(data)
    data["SurveyElements"][2]["Payload"][0]["BlockElements"].pop(0)
    archive = import_qsf(data, include_archived_questions=True).archived_questions
    for package in (live, archive):
        path = str(tmp_path / "drawing.ep")
        package.survey.save(path)
        saved = Survey.load(path)
        question = saved["consent"]
        assert isinstance(question, QuestionDrawing)
        assert question.background == "blank" and question.lines is None
        assert question.question_text == "Draw the trend."
        assert package.humanize_schema["questions"]["consent"] == {
            "drawing_size": size.lower(), "optional": force != "ON",
            "show_background_text": bool(hint),
        }
        validate_humanize_schema(saved, package.humanize_schema)
        sketch = {"strokes": [{"points": [[25, 20], [75, 50]]}]}
        assert question.render_drawing(sketch).mime_type == "image/svg+xml"


@pytest.mark.parametrize("unsupported", [
    {"Configuration": {"BoxSize": "Unknown"}},
    {"Configuration": {"ShowBackgroundText": "false"}},
    {"Configuration": {"Image": "IM_1"}},
    {"QuestionText": "<img src='graph.png'>Trace this curve"},
    {"Selector": "Trace"},
    {"Validation": {"Settings": {"Type": "Custom"}}},
])
def test_custom_drawing_stays_in_review(unsupported):
    data, raw = choice_free_passage()
    raw.update(QuestionType="Draw", Selector="Signature")
    raw.update(unsupported)
    report = import_qsf(data)
    assert not report.questions[0]["edsl_names"]
    assert not report.drawing_settings


@pytest.mark.parametrize(("force", "optional"), [("ON", False), ("OFF", True)])
def test_file_upload_live_and_archived(tmp_path, force, optional):
    from edsl.coop.coop_humanize_schema import validate_humanize_schema

    data, raw = choice_free_passage()
    raw.update(
        QuestionType="FileUpload",
        Selector="FileUpload",
        Validation={"Settings": {"Type": "None", "ForceResponse": force}},
    )
    live = import_qsf(data)
    data["SurveyElements"][2]["Payload"][0]["BlockElements"].pop(0)
    archive = import_qsf(data, include_archived_questions=True).archived_questions
    for package in (live, archive):
        path = str(tmp_path / "upload.ep")
        package.survey.save(path)
        restored = Survey.load(path)
        assert restored["consent"].question_type == "file_upload"
        settings = package.humanize_schema["questions"]["consent"]
        assert settings["optional"] is optional
        assert settings["max_files"] == 1
        assert settings["max_file_size_bytes"] == 52428800
        assert "exe" in settings["blocked_extensions"]
        validate_humanize_schema(restored, package.humanize_schema)


@pytest.mark.parametrize(
    "setting",
    [
        {"Configuration": {"VideoUpload": True}},
        {"Validation": {"Settings": {"Type": "ContentType", "ContentType": "PDF"}}},
        {"QuestionText": "<script>showPrompt()</script>Upload"},
    ],
)
def test_custom_file_upload_remains_in_review(setting):
    data, raw = choice_free_passage()
    raw.update(QuestionType="FileUpload", Selector="FileUpload")
    raw.update(setting)
    report = import_qsf(data)
    assert not report.questions[0]["edsl_names"]
    assert "consent" not in report.humanize_schema["questions"]


def test_plain_emphasis_uses_native_markdown_without_humanize_settings():
    data, raw = choice_free_passage()
    raw.pop("Choices")
    raw["QuestionText"] = 'Read the headline:<br><br><b>Headline:&nbsp;</b>"Study *A*"'
    result = import_qsf(data)
    message = result.survey["consent"]
    assert message.question_type == "survey_message"
    assert "**Headline" in message.question_text
    assert r"\*A\*" in message.question_text
    assert "consent" not in result.humanize_schema["questions"]


def test_plain_textless_archive_uses_native_nonbreaking_space():
    data, raw = choice_free_passage()
    raw.update(QuestionType="DB", Selector="TB", QuestionText="&nbsp;")
    data["SurveyElements"][2]["Payload"][0]["BlockElements"].pop(0)
    bank = import_qsf(data, include_archived_questions=True).archived_questions
    assert bank.survey["consent"].question_text == "\u00a0"
    assert "consent" not in bank.humanize_schema["questions"]


@pytest.mark.parametrize("archived", [True, False])
def test_scoped_message_css_is_in_existing_survey_settings(archived):
    from edsl.coop.coop_humanize_schema import validate_humanize_schema

    data, raw = choice_free_passage()
    text = (
        '<p><span style="font-size:16px">First line</span></p><p><b>Next line</b></p>'
    )
    raw.update(QuestionText=text, QuestionText_Safe=text)
    if archived:
        data["SurveyElements"][2]["Payload"][0]["BlockElements"].pop(0)
    result = import_qsf(data, include_archived_questions=True)
    bank = result.archived_questions if archived else result
    schema = bank.humanize_schema
    nodes = schema["questions"]["consent"]["prompt_content"]
    assert nodes[0]["children"][0] == {"tag": "span", "style_id": 1, "children": ["First line"]}
    assert '[data-question-name="consent"]' in schema["survey"]["custom_css"]
    assert "font-size: 16px;" in schema["survey"]["custom_css"]
    assert bank.survey["consent"].question_text == "First line\n\n**Next line**"
    validate_humanize_schema(bank.survey, schema)
    if archived:
        assert not result.message_css


def test_different_styles_inside_unmarked_text_survive_as_inline_content():
    data, raw = choice_free_passage()
    raw["QuestionText"] = 'Read <span style="color:red">this</span> first.'
    report = import_qsf(data)
    assert report.survey["consent"].question_text == "Read this first."
    assert report.message_prompts["consent"] == [
        "Read ", {"tag": "span", "style_id": 1, "children": ["this"]}, " first."
    ]


def test_underlined_text_and_unordered_list_use_scoped_markdown_styles():
    data, raw = choice_free_passage()
    text = "<p><em>Use <u>this</u> pen.</em></p><ul><li>A &amp; B</li><li>C</li></ul>"
    raw.update(QuestionText=text, QuestionText_Safe=text)
    result = import_qsf(data)
    prompt = result.survey["consent"].question_text
    assert "__this__" in prompt
    assert "- A &#38; B\n- C" in prompt
    css = result.humanize_schema["survey"]["custom_css"]
    assert (
        "p:nth-child(1) strong { font-weight: inherit; text-decoration: underline; }"
        in css
    )
    assert not result.humanize_schema["questions"]
