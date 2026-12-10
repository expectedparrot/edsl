import json
import click
import pytest
from click.testing import CliRunner
from edsl.cli_commands.orchestration_author import register_author_commands
from edsl.cli_commands.orchestration_templates import register_template_commands
from edsl.workflows.expression_syntax import parse_expression
from edsl import QuestionNumerical, QuestionMultipleChoice, Survey


@pytest.fixture
def cli():
    group = click.Group()
    register_author_commands(group)
    register_template_commands(group)

    def invoke(*args, ok=True):
        result = CliRunner().invoke(group, list(map(str, args)))
        data = json.loads(result.output)
        assert (result.exit_code == 0) == ok, result.output
        assert data["status"] == ("ok" if ok else "error")
        return data

    return invoke


@pytest.mark.parametrize(
    "expression",
    [
        '__import__("os").system("true")',
        "answer.__class__",
        "[x for x in []]",
        "(lambda: 3)()",
        "value + 1",
        "sum(values=[])",
        'answer("x")',
        "1e999",
        'seeded_integer(1,2,"key")',
        'seeded_integer(true,2,"key","choose")',
        'seeded_integer(2,1,"key","choose")',
        'seeded_uniform(1,1,"key","choose")',
        'seeded_integer(1,2,"key","choose","choose")',
        '{"A": 1, "A": 2}',
        '{"A": value}',
        'order_statistic([1,2],true,"largest")',
        'order_statistic([1,2],0,"largest")',
        'order_statistic([1,2],1,"wrong")',
    ],
)
def test_expression_rejects_code_and_invalid_values(expression):
    with pytest.raises((ValueError, TypeError)):
        parse_expression(expression)


def test_expression_syntax_error_has_source_location():
    with pytest.raises(ValueError, match="line 1, column 4"):
        parse_expression("sum([1,2]")


def test_expression_preserves_dependencies_and_roundtrip():
    from edsl.workflows.definition import WorkflowExpression

    value = parse_expression(
        'map_answers("choose", "contribution", 10-value + 2*sum(answers("choose", "contribution"))/4)'
    )
    assert value.dependencies == {"choose"}
    assert WorkflowExpression.from_dict(value.to_dict()) == value
    from edsl.workflows.expression_syntax import format_expression

    assert parse_expression(format_expression(value)) == value


@pytest.mark.parametrize(
    "source",
    [
        "get_item([0, 1, 2, 4], 3)",
        'seeded_integer(1,100,"draw","choose")',
        'seeded_uniform(-1,1,"draw","choose","other")',
        "true",
        "false",
        "null",
        "[-1, 0, 3]",
        'get_item({"A":10,"B":8}, "B")',
        'order_statistic(answers("choose","bid"),2,"largest")',
        'map_answers("choose", "guess", if_else(contains(winners("choose", "guess", 20), participant), 12/length(winners("choose", "guess", 20)), 0))',
    ],
)
def test_collection_expression_roundtrip(source):
    from edsl.workflows.expression_syntax import format_expression

    expr = parse_expression(source)
    assert parse_expression(format_expression(expr)) == expr


def test_structured_contracts_and_canonical_rehearsal_answers(cli, tmp_path):
    from edsl import QuestionBudget, QuestionMatrix

    draft = tmp_path / "draft.json"
    cli("author", "init", "--name", "Structured choices", "--output", draft)
    cli(
        "author",
        "participant",
        draft,
        "--name",
        "A",
        "--instruction",
        "Follow the rules.",
    )
    fixtures = [
        (
            "bids",
            QuestionMatrix(
                question_name="bid",
                question_text="Bid for two units.",
                question_items=["Unit 1", "Unit 2"],
                question_options=[10, 5, 0],
            ),
            "choice-table",
            ["--monotone"],
            {"bid": {"Unit 1": 10, "Unit 2": 5}},
            {"bid": {"Unit 1": 0, "Unit 2": 5}},
            "monotone",
        ),
        (
            "allocate",
            QuestionBudget(
                question_name="allocation",
                question_text="Allocate ten whole tokens.",
                question_options=["Resource", "Outside"],
                budget_sum=10,
            ),
            "allocation-vector",
            ["--whole-numbers"],
            {"allocation": {"Resource": 4, "Outside": 6}},
            {"allocation": {"Resource": 4.5, "Outside": 5.5}},
            "whole numbers",
        ),
        (
            "quiz",
            QuestionMultipleChoice(
                question_name="ready",
                question_text="Pick Ready to continue.",
                question_options=["Ready", "Retry"],
            ),
            "answer-key",
            [
                "--answer-json",
                'ready="Ready"',
                "--feedback",
                "ready=Review the instructions.",
            ],
            {"ready": "Ready"},
            {"ready": "Retry"},
            "Review the instructions",
        ),
    ]
    previous = []
    for step, question, kind, flags, valid, invalid, error in fixtures:
        path = tmp_path / f"{step}.json"
        path.write_text(json.dumps(Survey([question]).to_dict()))
        cli(
            "author",
            "step",
            draft,
            "--name",
            step,
            "--participant",
            "A",
            "--survey",
            path,
            *previous,
        )
        question_flag = (
            [] if kind == "answer-key" else ["--question", question.question_name]
        )
        cli(
            "author",
            "contract",
            draft,
            "--step",
            step,
            "--kind",
            kind,
            *question_flag,
            *flags,
        )
        before = draft.read_bytes()
        cli(
            "author",
            "case-answer",
            draft,
            "--case",
            "valid",
            "--step",
            step,
            "--participant",
            "A",
            "--answer-json",
            question.question_name + "=" + json.dumps(invalid[question.question_name]),
            ok=False,
        )
        cli(
            "author",
            "contract",
            draft,
            "--step",
            step,
            "--kind",
            kind,
            *question_flag,
            *flags,
            ok=False,
        )
        assert draft.read_bytes() == before
        cli(
            "author",
            "case-reject",
            draft,
            "--case",
            "valid",
            "--step",
            step,
            "--participant",
            "A",
            "--answers",
            json.dumps(invalid),
            "--error-contains",
            error,
        )
        cli(
            "author",
            "case-answer",
            draft,
            "--case",
            "valid",
            "--step",
            step,
            "--participant",
            "A",
            "--answer-json",
            question.question_name + "=" + json.dumps(valid[question.question_name]),
        )
        previous = ["--after", step]
    receipt = cli("author", "rehearse", draft, "--output", tmp_path / "run")
    result = receipt["data"]["rehearsals"][0]
    assert result["completed_items"] == 3 and result["rejected_responses"] == 3
    from edsl.cli_commands.orchestration_author import compile_draft, load_draft
    from edsl.workflows.explain import render_html

    report = render_html(compile_draft(load_draft(draft)))
    assert "Response rule:" in report
    assert "allocation: total = 10; nonnegative; whole numbers" in report
    assert "option positions cannot move left in subsequent rows" in report


def test_conditional_bounds_rejections_and_settled_join(cli, tmp_path):
    draft = tmp_path / "draft.json"
    cli("author", "init", "--name", "Conditional return", "--output", draft)
    for person in ["Sender", "Trustee"]:
        cli(
            "author",
            "participant",
            draft,
            "--name",
            person,
            "--instruction",
            "Follow the displayed rules.",
        )

    def saved(name, question):
        path = tmp_path / (name + ".json")
        path.write_text(json.dumps(Survey([question]).to_dict()))
        return path

    send = saved(
        "send",
        QuestionNumerical(
            question_name="sent",
            question_text="Send tokens.",
            min_value=0,
            max_value=10,
        ),
    )
    reply = saved(
        "reply",
        QuestionNumerical(
            question_name="returned",
            question_text="Received {{sent}}. Return up to the displayed limit.",
            min_value=0,
            max_value=30,
        ),
    )
    done = saved(
        "done",
        QuestionMultipleChoice(
            question_name="acknowledge",
            question_text="Done.",
            question_options=["Continue"],
        ),
    )
    cli(
        "author",
        "step",
        draft,
        "--name",
        "send",
        "--participant",
        "Sender",
        "--survey",
        send,
    )
    cli(
        "author",
        "step",
        draft,
        "--name",
        "return",
        "--participant",
        "Trustee",
        "--survey",
        reply,
        "--after",
        "send",
        "--when",
        'answer("send","sent") >= 1',
        "--bound",
        "returned",
        "0",
        '3*answer("send","sent")',
    )
    cli(
        "author",
        "bind-answer",
        draft,
        "--step",
        "return",
        "--question",
        "returned",
        "--placeholder",
        "sent",
        "--source",
        "send",
        "--source-question",
        "sent",
    )
    cli(
        "author",
        "step",
        draft,
        "--name",
        "done",
        "--group",
        "group-1",
        "--survey",
        done,
        "--after",
        "send",
        "--after-settled",
        "return",
    )
    for case, amount in [("positive", 4), ("zero", 0)]:
        cli(
            "author",
            "case-answer",
            draft,
            "--case",
            case,
            "--step",
            "send",
            "--participant",
            "Sender",
            "--answer-json",
            f"sent={amount}",
        )
        if amount:
            cli(
                "author",
                "case-reject",
                draft,
                "--case",
                case,
                "--step",
                "return",
                "--participant",
                "Trustee",
                "--answers",
                '{"returned":13}',
            )
            cli(
                "author",
                "case-answer",
                draft,
                "--case",
                case,
                "--step",
                "return",
                "--participant",
                "Trustee",
                "--answer-json",
                "returned=12",
            )
            cli(
                "author",
                "case-check",
                draft,
                "--case",
                case,
                "--step",
                "return",
                "--participant",
                "Trustee",
                "--bound",
                "returned",
                "max_value",
                "12",
                "--expect-text",
                "Received 4",
                "--forbid-text",
                "other group",
            )
        else:
            cli(
                "author",
                "case-check",
                draft,
                "--case",
                case,
                "--step",
                "return",
                "--participant",
                "Trustee",
                "--status",
                "skipped",
            )
        for person in ["Sender", "Trustee"]:
            cli(
                "author",
                "case-answer",
                draft,
                "--case",
                case,
                "--step",
                "done",
                "--participant",
                person,
                "--answer",
                "acknowledge=Continue",
            )
    before = draft.read_bytes()
    cli(
        "author",
        "case-check",
        draft,
        "--case",
        "zero",
        "--step",
        "send",
        "--participant",
        "Trustee",
        ok=False,
    )
    assert draft.read_bytes() == before
    output = tmp_path / "run"
    from edsl.cli_commands.orchestration_author import compile_draft, load_draft
    from edsl.workflows.explain import explain_data, render_html, condition_text

    experiment = compile_draft(load_draft(draft))
    explained = explain_data(experiment)
    returned = next(s for s in explained["steps"] if s["name"] == "return")
    assert returned["answer_bounds"]["returned"][1]["op"] == "multiply"
    assert 'answer("send", "sent")' in condition_text(returned["condition"], {})
    report = render_html(experiment)
    assert "Runtime bounds:" in report and "≤ returned ≤" in report
    receipt = cli("author", "rehearse", draft, "--output", output)
    assert [r["completed_items"] for r in receipt["data"]["rehearsals"]] == [4, 3]
    assert [r["rejected_responses"] for r in receipt["data"]["rehearsals"]] == [1, 0]
    from edsl.workflows.store import SQLiteWorkflowStore

    skipped = SQLiteWorkflowStore.read_recorded_item(
        output / "zero" / "workflow.sqlite", "experiment", "return", "Trustee"
    )
    assert (
        skipped["status"] == "skipped"
        and skipped["survey"] is None
        and skipped["answers"] is None
    )


def test_typed_parameters_fail_before_output(cli, tmp_path):
    path = tmp_path / "experiment.json"
    for assignments in [
        ("players=true",),
        ("rounds=0",),
        ("rounds=2", "rounds=3"),
        ("unknown=3",),
    ]:
        args = [part for value in assignments for part in ("--set", value)]
        cli("templates", "build", "public-goods", *args, "--output", path, ok=False)
        assert not path.exists()
    cli(
        "templates",
        "build",
        "public-goods",
        "--set",
        "rounds=1",
        "--set",
        "players=3",
        "--output",
        path,
    )
    from edsl.workflows.experiment import WorkflowExperiment

    exp = WorkflowExperiment.load(path)
    assert len(exp.agents) == 3
    assert exp.metadata["template"]["parameters"]["rounds"] == 1
    description = cli("templates", "describe", "public-goods")["data"]
    assert "experiment" not in description
    assert description["parameters"]["players"]["minimum"] == 2


def test_private_public_goods_payoffs_and_typed_rehearsal(cli, tmp_path):
    draft = tmp_path / "draft.json"
    cli("author", "init", "--name", "Public goods", "--output", draft)
    for person in ["A", "B", "C"]:
        cli(
            "author",
            "participant",
            draft,
            "--name",
            person,
            "--instruction",
            "Maximize points.",
        )
    decision = tmp_path / "decision.json"
    decision.write_text(
        json.dumps(
            Survey(
                [
                    QuestionNumerical(
                        question_name="contribution",
                        question_text="Contribute 0 to 10.",
                        min_value=0,
                        max_value=10,
                    )
                ]
            ).to_dict()
        )
    )
    feedback = tmp_path / "feedback.json"
    feedback.write_text(
        json.dumps(
            Survey(
                [
                    QuestionMultipleChoice(
                        question_name="acknowledge",
                        question_text="Own payoff {{ workflow.derived['outcome']['payoffs'][participant.name] }}",
                        question_options=["Continue"],
                    )
                ]
            ).to_dict()
        )
    )
    cli(
        "author",
        "step",
        draft,
        "--name",
        "choose",
        "--group",
        "group-1",
        "--survey",
        decision,
        "--private",
    )
    before = draft.read_bytes()
    cli(
        "author",
        "derive",
        draft,
        "--name",
        "bad",
        "--field",
        'x=answer("choose","missing")',
        ok=False,
    )
    assert draft.read_bytes() == before
    cli(
        "author",
        "derive",
        draft,
        "--name",
        "outcome",
        "--field",
        'payoffs=map_answers("choose", "contribution", 10-value+2*sum(answers("choose", "contribution"))/3)',
    )
    cli(
        "author",
        "step",
        draft,
        "--name",
        "feedback",
        "--group",
        "group-1",
        "--survey",
        feedback,
        "--after",
        "choose",
    )
    for person, contribution, payoff in [("A", 0, 20), ("B", 5, 15), ("C", 10, 10)]:
        cli(
            "author",
            "case-answer",
            draft,
            "--case",
            "mixed",
            "--step",
            "choose",
            "--participant",
            person,
            "--answer-json",
            f"contribution={contribution}",
        )
        cli(
            "author",
            "case-answer",
            draft,
            "--case",
            "mixed",
            "--step",
            "feedback",
            "--participant",
            person,
            "--answer",
            "acknowledge=Continue",
            "--expect-text",
            f"Own payoff {payoff}",
            "--expect-payoff",
            "outcome",
            payoff,
        )
    run = tmp_path / "rehearsal"
    result = cli("author", "rehearse", draft, "--output", run)
    assert result["data"]["rehearsals"][0]["completed_items"] == 6
    assert result["data"]["rehearsals"][0]["model_calls"] == 0
    from edsl.workflows.experiment import WorkflowExperiment
    from edsl.workflows.visibility import visible_derived

    exp = WorkflowExperiment.load(run / "mixed" / "experiment.json")
    assert exp.workflow.step("choose").output_visibility == ()
    own = visible_derived(
        exp.workflow,
        exp.workflow.step("feedback"),
        {"name": "A", "role": "A", "group": "group-1"},
        {"outcome": {"payoffs": {"A": 20, "B": 15, "C": 10}}},
    )
    assert own == {"outcome": {"payoffs": {"A": 20}}}


@pytest.mark.parametrize("reveal", [False, True])
def test_simultaneous_matrix_reveals_outcome_after_both_choices(cli, tmp_path, reveal):
    draft = tmp_path / "draft.json"
    cli("author", "init", "--name", "Coordination", "--output", draft)
    for person in ["A", "B"]:
        cli(
            "author",
            "participant",
            draft,
            "--name",
            person,
            "--instruction",
            "Choose privately.",
        )
    choice = tmp_path / "choice.json"
    choice.write_text(
        json.dumps(
            Survey(
                [
                    QuestionMultipleChoice(
                        question_name="action",
                        question_text="Choose privately.",
                        question_options=["Opera", "Football"],
                    )
                ]
            ).to_dict()
        )
    )
    feedback = tmp_path / "feedback.json"
    feedback.write_text(
        json.dumps(
            Survey(
                [
                    QuestionMultipleChoice(
                        question_name="acknowledge",
                        question_text="Peer chose {{ workflow.participant_views.round.peer_responses[0].answers.action }}. Earned {{ workflow.derived['outcome']['payoffs'][participant.name] }}",
                        question_options=["Continue"],
                    )
                ]
            ).to_dict()
        )
    )
    cli(
        "author",
        "step",
        draft,
        "--name",
        "choose",
        "--group",
        "group-1",
        "--survey",
        choice,
    )
    cli(
        "author",
        "step",
        draft,
        "--name",
        "feedback",
        "--group",
        "group-1",
        "--survey",
        feedback,
        "--after",
        "choose",
        "--view",
        "round=choose",
    )
    cells = [
        ("Opera", "Opera", 3, 2),
        ("Opera", "Football", 0, 0),
        ("Football", "Opera", 0, 0),
        ("Football", "Football", 2, 3),
    ]
    flags = [part for cell in cells for part in ("--cell", *cell)]
    before = draft.read_bytes()
    cli(
        "author",
        "matrix",
        draft,
        "--name",
        "outcome",
        "--decision",
        "choose",
        "--feedback",
        "feedback",
        *flags[:-5],
        ok=False,
    )
    assert draft.read_bytes() == before
    cli(
        "author",
        "matrix",
        draft,
        "--name",
        "outcome",
        "--decision",
        "choose",
        "--feedback",
        "feedback",
        *flags,
        *(["--reveal-outcome"] if reveal else []),
    )
    for i, (first, second, x, y) in enumerate(cells):
        for person, action, peer, payoff in [
            ("A", first, second, x),
            ("B", second, first, y),
        ]:
            cli(
                "author",
                "case-answer",
                draft,
                "--case",
                f"cell-{i}",
                "--step",
                "choose",
                "--participant",
                person,
                "--answer",
                f"action={action}",
            )
            cli(
                "author",
                "case-answer",
                draft,
                "--case",
                f"cell-{i}",
                "--step",
                "feedback",
                "--participant",
                person,
                "--answer",
                "acknowledge=Continue",
                "--expect-text",
                f"Peer chose {peer}",
                "--expect-payoff",
                "outcome",
                payoff,
            )
    receipt = cli("author", "rehearse", draft, "--output", tmp_path / "run")
    assert len(receipt["data"]["rehearsals"]) == 4
    from edsl.cli_commands.orchestration_author import compile_draft, load_draft
    from edsl.workflows.live import LiveWorkflow

    exp = compile_draft(load_draft(draft))
    from edsl.workflows.matrix_presentation import matrix_presentation

    assert bool(matrix_presentation(exp).get("feedback")) == reveal
    with_run = LiveWorkflow(exp, tmp_path / "live")
    try:
        items = with_run.store.items(with_run.instance_id)
        first = next(
            i
            for i in items
            if i["step_name"] == "choose" and i["participant_id"] == "A"
        )
        with_run.submit("A", first["id"], {"action": "Opera"})
        assert all(
            i["status"] == "blocked"
            for i in with_run.store.items(with_run.instance_id)
            if i["step_name"] == "feedback"
        )
        second = next(
            i
            for i in with_run.store.items(with_run.instance_id)
            if i["step_name"] == "choose" and i["participant_id"] == "B"
        )
        from edsl.workflows.store import SQLiteWorkflowStore

        recorded = SQLiteWorkflowStore.read_recorded_item(
            tmp_path / "live" / "workflow.sqlite", with_run.instance_id, "choose", "B"
        )
        assert (
            recorded["survey"]["questions"][0]["question_text"] == "Choose privately."
        )
        with_run.submit("B", second["id"], {"action": "Football"})
        for person in ["A", "B"]:
            assert [i["step"] for i in with_run.snapshot(person)["items"]] == [
                "feedback"
            ]
    finally:
        with_run.close()


def test_seeded_cli_draws_wait_for_commit_and_replay(cli, tmp_path):
    from edsl.cli_commands.orchestration_author import compile_draft, load_draft
    from edsl.workflows.live import LiveWorkflow

    draft = tmp_path / "draft.json"
    cli(
        "author",
        "init",
        "--name",
        "Lottery",
        "--seed",
        "test-private-seed",
        "--output",
        draft,
    )
    cli(
        "author",
        "participant",
        draft,
        "--name",
        "A",
        "--instruction",
        "Choose a lottery.",
    )
    survey = tmp_path / "choose.ep"
    Survey(
        [
            QuestionMultipleChoice(
                question_name="choice",
                question_text="Choose before the draw.",
                question_options=["A", "B"],
            )
        ]
    ).save(str(survey))
    cli(
        "author",
        "step",
        draft,
        "--name",
        "choose",
        "--participant",
        "A",
        "--survey",
        survey,
    )
    old = draft.read_bytes()
    cli(
        "author",
        "derive",
        draft,
        "--name",
        "outcome",
        "--field",
        'draw=seeded_integer(1,100,"payment","missing")',
        ok=False,
    )
    assert draft.read_bytes() == old
    cli(
        "author",
        "derive",
        draft,
        "--name",
        "outcome",
        "--field",
        'draw=seeded_integer(1,100,"payment","choose")',
    )
    feedback = tmp_path / "feedback.ep"
    Survey(
        [
            QuestionMultipleChoice(
                question_name="ack",
                question_text="Draw: {{ workflow.derived['outcome']['draw'] }}",
                question_options=["Continue"],
            )
        ]
    ).save(str(feedback))
    cli(
        "author",
        "step",
        draft,
        "--name",
        "feedback",
        "--participant",
        "A",
        "--survey",
        feedback,
        "--after",
        "choose",
    )
    exp = compile_draft(load_draft(draft))
    assert exp.metadata["seed"] == "test-private-seed"
    outcomes = []
    for index in range(2):
        run = LiveWorkflow(exp, tmp_path / f"run-{index}")
        try:
            snapshot = run.snapshot("A")
            assert "test-private-seed" not in json.dumps(snapshot)
            assert "Draw:" not in json.dumps(snapshot)
            assert [i["step"] for i in snapshot["items"]] == ["choose"]
            run.submit(
                "A", snapshot["items"][0]["id"], {"choice": "A" if index == 0 else "B"}
            )
            snapshot = run.snapshot("A")
            assert [i["step"] for i in snapshot["items"]] == ["feedback"]
            outcomes.append(snapshot["items"][0]["questions"][0]["question_text"])
        finally:
            run.close()
    assert outcomes[0] == outcomes[1]
    assert outcomes[0].startswith("Draw: ")


def test_conditional_chain_short_circuits_skipped_predecessor(cli, tmp_path):
    from edsl.cli_commands.orchestration_author import compile_draft, load_draft
    from edsl.workflows.live import LiveWorkflow

    draft = tmp_path / "search.json"
    cli("author", "init", "--name", "Search branch", "--output", draft)
    cli("author", "participant", draft, "--name", "A", "--instruction", "Choose.")
    survey = tmp_path / "action.ep"
    Survey(
        [
            QuestionMultipleChoice(
                question_name="action",
                question_text="Accept or Continue?",
                question_options=["Accept", "Continue"],
            )
        ]
    ).save(str(survey))
    previous = []
    for i in range(1, 4):
        cli(
            "author",
            "step",
            draft,
            "--name",
            f"draw{i}",
            "--participant",
            "A",
            "--survey",
            survey,
            *previous,
        )
        previous = [
            "--after",
            f"draw{i}",
            "--when",
            f'answer("draw{i}","action")=="Continue"',
        ]
    final = tmp_path / "final.ep"
    Survey(
        [
            QuestionMultipleChoice(
                question_name="ack",
                question_text="Finished.",
                question_options=["Continue"],
            )
        ]
    ).save(str(final))
    cli(
        "author",
        "step",
        draft,
        "--name",
        "feedback",
        "--participant",
        "A",
        "--survey",
        final,
        "--after-settled",
        "draw3",
    )
    experiment = compile_draft(load_draft(draft))
    for stop in range(1, 4):
        run = LiveWorkflow(experiment, tmp_path / f"run-{stop}")
        try:
            for i in range(1, stop + 1):
                item = run.snapshot("A")["items"][0]
                assert item["step"] == f"draw{i}"
                run.submit(
                    "A", item["id"], {"action": "Accept" if i == stop else "Continue"}
                )
            assert [i["step"] for i in run.snapshot("A")["items"]] == ["feedback"]
            status = {
                i["step_name"]: i["status"] for i in run.store.items(run.instance_id)
            }
            assert all(status[f"draw{i}"] == "skipped" for i in range(stop + 1, 4))
        finally:
            run.close()


def test_group_trait_assignment_filters_rehearsals_and_matrix_players(cli, tmp_path):
    draft = tmp_path / "draft.json"
    question = tmp_path / "choose.json"
    feedback = tmp_path / "feedback.json"
    Survey(
        [
            QuestionMultipleChoice(
                question_name="action",
                question_text="Choose.",
                question_options=["A", "B"],
            )
        ]
    ).save(question)
    Survey(
        [
            QuestionMultipleChoice(
                question_name="acknowledge",
                question_text="Done.",
                question_options=["Continue"],
            )
        ]
    ).save(feedback)
    cli("author", "init", "--name", "Scoped employers", "--output", draft)
    for name, group, job in [
        ("Worker", "one", "worker"),
        ("E1", "one", "employer"),
        ("E2", "one", "employer"),
        ("Other", "two", "employer"),
    ]:
        cli(
            "author",
            "participant",
            draft,
            "--name",
            name,
            "--group",
            group,
            "--instruction",
            "Play.",
            "--trait",
            f'job="{job}"',
            "--trait",
            "active=true",
        )
    before = draft.read_bytes()
    for flags in [
        ["--participant", "E1", "--where", 'job="employer"'],
        ["--group", "one", "--where", 'job="missing"'],
        ["--group", "one", "--where", 'role="Worker"'],
        ["--group", "one", "--where", 'job="employer"', "--where", 'job="worker"'],
        ["--group", "one", "--where", "unknown=null"],
    ]:
        cli(
            "author",
            "step",
            draft,
            "--name",
            "bad",
            "--survey",
            question,
            *flags,
            ok=False,
        )
        assert draft.read_bytes() == before
    cli(
        "author",
        "step",
        draft,
        "--name",
        "choose",
        "--survey",
        question,
        "--group",
        "one",
        "--where",
        'job="employer"',
        "--where",
        "active=true",
    )
    cli(
        "author",
        "step",
        draft,
        "--name",
        "done",
        "--survey",
        feedback,
        "--group",
        "one",
        "--where",
        'job="employer"',
        "--after",
        "choose",
    )
    cli(
        "author",
        "matrix",
        draft,
        "--name",
        "pay",
        "--decision",
        "choose",
        "--feedback",
        "done",
        "--cell",
        "A",
        "A",
        2,
        2,
        "--cell",
        "A",
        "B",
        0,
        0,
        "--cell",
        "B",
        "A",
        0,
        0,
        "--cell",
        "B",
        "B",
        1,
        1,
    )
    before = draft.read_bytes()
    for person in ["Worker", "Other"]:
        cli(
            "author",
            "case-answer",
            draft,
            "--case",
            "both",
            "--step",
            "choose",
            "--participant",
            person,
            "--answer",
            "action=A",
            ok=False,
        )
        assert draft.read_bytes() == before
    for person in ["E1", "E2"]:
        cli(
            "author",
            "case-answer",
            draft,
            "--case",
            "both",
            "--step",
            "choose",
            "--participant",
            person,
            "--answer",
            "action=A",
        )
        cli(
            "author",
            "case-answer",
            draft,
            "--case",
            "both",
            "--step",
            "done",
            "--participant",
            person,
            "--answer",
            "acknowledge=Continue",
        )
    result = cli("author", "rehearse", draft, "--output", tmp_path / "run")
    assert result["data"]["rehearsals"][0]["completed_items"] == 4


def test_case_answer_rejects_empty_required_text_atomically(cli, tmp_path):
    from edsl import QuestionFreeText

    draft = tmp_path / "draft.json"
    survey = tmp_path / "message.json"
    QuestionFreeText(
        question_name="message", question_text="Message."
    ).to_survey().save(survey)
    cli("author", "init", "--name", "Text", "--output", draft)
    cli("author", "participant", draft, "--name", "P", "--instruction", "Reply.")
    cli(
        "author",
        "step",
        draft,
        "--name",
        "required",
        "--participant",
        "P",
        "--survey",
        survey,
    )
    before = draft.read_bytes()
    result = cli(
        "author",
        "case-answer",
        draft,
        "--case",
        "blank",
        "--step",
        "required",
        "--participant",
        "P",
        "--answer",
        "message=",
        ok=False,
    )
    assert "enter text" in result["error"]["message"]
    assert draft.read_bytes() == before
    cli(
        "author",
        "step",
        draft,
        "--name",
        "optional",
        "--participant",
        "P",
        "--survey",
        survey,
        "--optional-text",
        "message",
        "--after",
        "required",
    )
    cli(
        "author",
        "case-answer",
        draft,
        "--case",
        "blank",
        "--step",
        "required",
        "--participant",
        "P",
        "--answer",
        "message=Hello",
    )
    cli(
        "author",
        "case-answer",
        draft,
        "--case",
        "blank",
        "--step",
        "optional",
        "--participant",
        "P",
        "--answer",
        "message=",
    )
    result = cli("author", "rehearse", draft, "--output", tmp_path / "run")
    assert result["data"]["rehearsals"][0]["completed_items"] == 2


@pytest.mark.parametrize(
    "source,expected",
    [
        ("2 != 3", True),
        ("2 != 2", False),
        ("2 < 3", True),
        ("2 < 2", False),
        ("3 > 2", True),
        ("2 > 2", False),
        ("not true", False),
        ("not false", True),
        ("true and false or true", True),
        ("not (true or false)", False),
        ("false and 1/0 > 0", False),
        ("true or 1/0 > 0", True),
        ("true and true and false", False),
        ("false or false or true", True),
    ],
)
def test_boolean_syntax_runs_as_serializable_lazy_expressions(source, expected):
    from edsl.workflows.coordinator import WorkflowCoordinator
    from edsl.workflows.definition import WorkflowExpression
    from edsl.workflows.expression_syntax import format_expression

    expression = parse_expression(source)
    restored = WorkflowExpression.from_dict(expression.to_dict())
    assert restored == expression
    assert parse_expression(format_expression(expression)) == expression
    # Constants need no store; use the actual runtime evaluator, including its
    # lazy if_else branches (the division by zero must never execute).
    runtime = object.__new__(WorkflowCoordinator)
    assert runtime._evaluate_expression("test", restored) is expected


def test_boolean_syntax_preserves_all_source_dependencies():
    source = 'answer("a","choice") != "Finish" and (answer("b","bid") > 3 or answer("c","bid") < 2)'
    assert parse_expression(source).dependencies == {"a", "b", "c"}
    # Chained comparisons remain unsupported; require explicit conjunctions.
    with pytest.raises(ValueError):
        parse_expression("1 < 2 < 3")
