"""Tables share the recorded, private observation used by humans and models."""

from copy import deepcopy
import json

import pytest
from edsl.__main__ import app
from edsl.cli_commands.orchestration_author import compile_draft
from edsl.workflows.live import LiveWorkflow
from edsl.workflows.observation_tables import (
    render_tables,
    validate_tables,
    tables_text,
)
from edsl.workflows.templates import route_ai_players
from test_author_observe import draft
from test_live_observations import CONFIG, observation_experiment, task, submit

TABLE = {
    "name": "account",
    "title": "Your account",
    "target": "ledger",
    "fields": [
        {"field": "total", "label": "Public total"},
        {"field": "private", "label": "Own value"},
        {"field": "message", "label": "Literal message"},
    ],
}


def test_tables_preserve_values_empty_rows_and_literal_strings():
    specs = [
        TABLE,
        {
            "name": "orders",
            "title": "Orders",
            "target": "ledger",
            "rows": "orders",
            "columns": [{"field": "price", "label": "Price"}],
            "empty_text": "No orders",
        },
        {
            "name": "prices",
            "title": "Prices",
            "target": "ledger",
            "rows": "prices",
            "columns": [{"field": ".", "label": "Price"}],
            "empty_text": "No trades",
        },
    ]
    validate_tables(specs, ["ledger"])
    view = {
        "ledger": {
            "total": 0,
            "private": 23,
            "message": "{{ 2+2 }} <script>bad()</script>",
            "orders": [],
            "prices": [0, 2.5],
        }
    }
    tables = render_tables(specs, view)
    assert tables[0]["rows"][0] == ["Public total", "0"]
    assert tables[0]["rows"][2][1] == view["ledger"]["message"]
    assert tables[1]["rows"] == []
    assert tables[2]["rows"] == [["0"], ["2.5"]]
    assert "No orders" in tables_text(tables)


@pytest.mark.parametrize(
    "patch",
    [
        {"target": "hidden"},
        {"extra": True},
        {"name": ""},
        {"fields": []},
        {"fields": [{"field": "x", "label": "X"}, {"field": "x", "label": "Again"}]},
        {"fields": [{"field": "x", "label": 5}]},
        {"rows": "orders"},
    ],
)
def test_invalid_declarations_are_rejected(patch):
    with pytest.raises(ValueError):
        validate_tables([{**TABLE, **patch}], ["ledger"])


def test_private_table_is_recorded_as_shown_before_later_state_change(tmp_path):
    run = LiveWorkflow(
        observation_experiment({**CONFIG, "tables": [TABLE]}), tmp_path / "run"
    )
    try:
        a, b = task(run, "a"), task(run, "b")
        assert b["observation"]["tables"][0]["rows"][1] == ["Own value", "23"]
        assert "Own value | 17" not in b["observation"]["text"]
        submit(run, "a", a, 7)
        latest = task(run, "b")
        assert latest["observation"]["tables"][0]["rows"][0] == ["Public total", "7"]
        assert latest["questions"] == b["questions"]
        submit(run, "b", b, 2)  # Intentionally submit the earlier display.
        saved = run.store.submission_observation(b["id"])
        assert saved["display"]["tables"] == b["observation"]["tables"]
        assert "Public total | 0" in saved["display"]["text"]
        recalled = task(run, "b")["participant_history"][0]["question_text"]
        assert "Public total | 0" in recalled
        assert "Public total | 9" not in recalled
    finally:
        run.close()


def test_actual_model_prompt_contains_current_table_and_no_other_private_value(
    tmp_path,
):
    exp = route_ai_players(
        observation_experiment({**CONFIG, "tables": [TABLE]}),
        count=1,
        model="test",
        service="test",
        parameters={"canned_response": {"amount": 2, "ack": "Continue"}},
    )
    run = LiveWorkflow(exp, tmp_path / "run")
    try:
        a = task(run, "a")
        submit(run, "a", a, 7)
        item = next(
            i
            for i in run.store.items(run.instance_id, step_name="move")
            if i["participant_id"] == "b"
        )
        assert run.advance_automatic()
        result = next((tmp_path / "run/results").glob(item["id"] + "-*.json"))
        prompt = json.dumps(json.loads(result.read_text())["data"][0]["prompt"])
        assert "Public total | 7" in prompt and "Own value | 23" in prompt
        assert "Own value | 17" not in prompt
        assert "{{ 2 + 2 }}" in prompt
        assert run.store.submission_observation(item["id"])["display"]["tables"][0][
            "rows"
        ][0] == ["Public total", "7"]
    finally:
        run.close()


def test_cli_constructs_table_from_fields_and_rejects_invalid_edits(draft):
    runner, path = draft

    def call(command, *flags):
        return runner.invoke(
            app,
            ["orchestration", "author", command, str(path), "--step", "move", *flags],
        )

    r = call(
        "observe",
        "--target",
        "ledger",
        "--title",
        "Current state",
        "--text",
        "Current values.",
    )
    assert r.exit_code == 0, r.output
    r = call(
        "observe-table",
        "--name",
        "account",
        "--title",
        "Your account",
        "--target",
        "ledger",
        "--field",
        "total=Public total",
        "--field",
        "own=Own value",
    )
    assert r.exit_code == 0, r.output
    exp = compile_draft(json.loads(path.read_text()))
    assert exp.workflow.steps[0].metadata["live_observation"]["tables"][0][
        "fields"
    ] == [
        {"field": "total", "label": "Public total"},
        {"field": "own", "label": "Own value"},
    ]
    before = path.read_bytes()
    for flags in [
        ["--name", "account", "--target", "ledger", "--field", "total=Total"],
        ["--name", "new", "--target", "hidden", "--field", "total=Total"],
        ["--name", "new", "--target", "ledger", "--rows", "orders"],
        ["--name", "new", "--target", "ledger", "--field", "bad"],
        [
            "--name",
            "new",
            "--target",
            "ledger",
            "--field",
            "total=Total",
            "--rows",
            "orders",
            "--column",
            "price=Price",
        ],
    ]:
        r = call("observe-table", "--title", "Table", *flags)
        assert r.exit_code == 5, r.output
        assert path.read_bytes() == before


def test_frozen_tables_use_opening_view_and_recall_the_same_cells(tmp_path):
    from edsl.workflows.experiment import WorkflowExperiment

    raw = observation_experiment().to_dict()
    metadata = raw["workflow"]["steps"][0]["metadata"]
    metadata.pop("live_observation")
    metadata["view_tables"] = [TABLE]
    run = LiveWorkflow(WorkflowExperiment.from_dict(raw), tmp_path / "run")
    try:
        a, b = task(run, "a"), task(run, "b")
        assert "observation" not in b
        assert b["view_tables"][0]["rows"][0] == ["Public total", "0"]
        assert b["questions"][0]["display_text"] == "Choose an amount from 0 to 10."
        run.submit("a", a["id"], {"amount": 7})
        assert task(run, "b")["view_tables"] == b["view_tables"]
        saved = run.store.rendered_item(b["id"])
        assert "Public total | 0" in saved["survey"]["questions"][0]["question_text"]
        run.submit("b", b["id"], {"amount": 2})
        recall = task(run, "b")["participant_history"][0]["question_text"]
        assert "Public total | 0" in recall and "Own value | 23" in recall
        assert "Own value | 17" not in recall
    finally:
        run.close()


def test_frozen_table_model_prompt_has_same_projected_cells(tmp_path):
    from edsl.workflows.experiment import WorkflowExperiment

    raw = observation_experiment().to_dict()
    raw["workflow"]["steps"][0]["metadata"] = {"view_tables": [TABLE]}
    exp = route_ai_players(
        WorkflowExperiment.from_dict(raw),
        count=1,
        model="test",
        service="test",
        parameters={"canned_response": {"amount": 2, "ack": "Continue"}},
    )
    run = LiveWorkflow(exp, tmp_path / "run")
    try:
        a = task(run, "a")
        run.submit("a", a["id"], {"amount": 7})
        item = next(
            i
            for i in run.store.items(run.instance_id, step_name="move")
            if i["participant_id"] == "b"
        )
        assert run.advance_automatic()
        result = next((tmp_path / "run/results").glob(item["id"] + "-*.json"))
        prompt = json.dumps(json.loads(result.read_text())["data"][0]["prompt"])
        # The LLM item was opened when it became ready, before A submitted.
        assert "Public total | 0" in prompt and "Own value | 23" in prompt
        assert "Public total | 7" not in prompt
        assert (
            run.store.rendered_item(item["id"])["shared_state"]["ledger"]["total"] == 0
        )
        assert "Own value | 17" not in prompt and "{{ 2 + 2 }}" in prompt
    finally:
        run.close()


def test_cli_frozen_table_and_question_label_keep_original_survey(draft):
    runner, path = draft
    before = json.loads(path.read_text())["steps"][0]["survey"]
    for command, flags in [
        (
            "view-table",
            [
                "--name",
                "account",
                "--title",
                "Your account",
                "--target",
                "ledger",
                "--field",
                "total=Public total",
                "--field",
                "own=Own value",
            ],
        ),
        (
            "question-display",
            [
                "--question",
                "amount",
                "--label",
                "Amount",
                "--details-title",
                "Rules",
                "--collapsed",
            ],
        ),
    ]:
        result = runner.invoke(
            app,
            ["orchestration", "author", command, str(path), "--step", "move", *flags],
        )
        assert result.exit_code == 0, result.output
    data = json.loads(path.read_text())
    assert data["steps"][0]["survey"] == before
    exp = compile_draft(data)
    assert (
        exp.workflow.steps[0].metadata["question_presentation"]["amount"]["collapsed"]
        is True
    )
    saved = path.read_bytes()
    for command, flags in [
        (
            "view-table",
            [
                "--name",
                "secret",
                "--title",
                "Secret",
                "--target",
                "ledger",
                "--field",
                "private=Other accounts",
            ],
        ),
        ("question-display", ["--question", "missing", "--label", "Amount"]),
        ("question-display", ["--question", "amount", "--label", "Replacement"]),
    ]:
        result = runner.invoke(
            app,
            ["orchestration", "author", command, str(path), "--step", "move", *flags],
        )
        assert result.exit_code == 5, result.output
        assert path.read_bytes() == saved


def test_table_fields_cannot_reach_hidden_state_and_frozen_live_mix_is_rejected():
    from edsl.workflows.experiment import WorkflowExperiment

    for metadata in [
        {
            "live_observation": {
                **CONFIG,
                "tables": [
                    {**TABLE, "fields": [{"field": "moves", "label": "Hidden moves"}]}
                ],
            }
        },
        {"view_tables": [TABLE], "live_observation": CONFIG},
        {
            "question_presentation": {
                "unknown": {"label": "X", "details_title": "Rules", "collapsed": False}
            }
        },
        {
            "question_presentation": {
                "amount": {"label": "X", "details_title": "Rules", "collapsed": 1}
            }
        },
    ]:
        raw = observation_experiment().to_dict()
        raw["workflow"]["steps"][0]["metadata"] = metadata
        with pytest.raises(ValueError):
            WorkflowExperiment.from_dict(raw)
