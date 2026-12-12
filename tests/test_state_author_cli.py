"""Primitive construction preserves native typing and atomic transition rules."""

import json
import pytest
from click.testing import CliRunner
from edsl.__main__ import app
from edsl.sharedstate.dsl import Machine
from edsl.sharedstate.dsl_runtime import Runtime
from edsl.sharedstate.expression_syntax import parse_expression


@pytest.mark.parametrize(
    "source",
    [
        '__import__("os")',
        'field("x").__class__',
        "[x for x in [1]]",
        "(lambda: 2)()",
        "get(**{})",
        "1e999",
        '{"x":1,"x":2}',
    ],
)
def test_state_notation_rejects_executable_syntax(source):
    with pytest.raises((ValueError, TypeError)):
        parse_expression(source)


def test_state_notation_reports_source_location():
    with pytest.raises(ValueError, match="line 1, column 4"):
        parse_expression('let("x", 1,\n field("x")')


def test_type_choices_may_reference_declared_constants():
    from edsl.sharedstate import dsl

    actual = parse_expression('map(text,choice(constant("grid")))', type_only=True)
    expected = dsl.StateType.map(
        dsl.StateType.text(), dsl.StateType.choice(dsl.constant("grid"))
    )
    assert actual.to_dict() == expected.to_dict()
    with pytest.raises(ValueError):
        parse_expression('map(text,choice(field("grid")))', type_only=True)


def test_construct_and_replay_typed_ledger(tmp_path):
    path = tmp_path / "ledger.json"
    runner = CliRunner()

    def cli(command, *args, ok=True):
        result = runner.invoke(app, ["state", command, *map(str, args)])
        payload = json.loads(result.output)
        assert (result.exit_code == 0) == ok, result.output
        assert payload["status"] == ("ok" if ok else "error")
        return payload

    cli("init", "--name", "Resource ledger", "--output", path)
    cli("constant", path, "--name", "budget", "--value", "10")
    cli(
        "field",
        path,
        "--name",
        "stock",
        "--type",
        "number(minimum=0)",
        "--initial",
        'constant("budget")',
    )
    cli(
        "field",
        path,
        "--name",
        "claims",
        "--type",
        "map(text,number(minimum=0))",
        "--initial",
        "{}",
    )
    cli(
        "command",
        path,
        "--name",
        "take",
        "--input",
        "actor=text",
        "--input",
        "amount=number(minimum=0)",
    )
    cli(
        "effect",
        path,
        "--command",
        "take",
        "--assert",
        'not contains(field("claims"),arg("actor"))',
        "duplicate",
    )
    cli(
        "effect",
        path,
        "--command",
        "take",
        "--assert",
        'arg("amount") <= field("stock")',
        "overdraw",
    )
    cli(
        "effect",
        path,
        "--command",
        "take",
        "--put",
        "claims",
        'arg("actor")',
        'arg("amount")',
    )
    cli(
        "effect",
        path,
        "--command",
        "take",
        "--set",
        "stock",
        'field("stock") - arg("amount")',
    )
    cli(
        "view",
        path,
        "--field",
        'remaining=field("stock")',
        "--field",
        'total=sum(values(field("claims")))',
    )
    cli("complete", path, "--when", 'field("stock") == 0')
    before = path.read_bytes()
    cli("effect", path, "--command", "take", "--set", "missing", "1", ok=False)
    cli("view", path, "--field", 'leak=arg("amount")', ok=False)
    cli(
        "field",
        path,
        "--name",
        "bad",
        "--type",
        "integer",
        "--initial",
        "true",
        ok=False,
    )
    cli(
        "field",
        path,
        "--name",
        "x",
        "--type",
        "number",
        "--initial",
        'field("missing")',
        ok=False,
    )
    assert path.read_bytes() == before
    machine = Machine.from_json(path.read_text())
    runtime = Runtime()
    state = runtime.initial_state(machine)
    state = runtime.execute(machine, state, "take", {"actor": "A", "amount": 3}).state
    assert state == {"stock": 7, "claims": {"A": 3}}
    for actor, amount, code in [("A", 1, "duplicate"), ("B", 8, "overdraw")]:
        result = runtime.execute(
            machine, state, "take", {"actor": actor, "amount": amount}
        )
        assert (
            result.event["status"] == "rejected" and result.event["reason_code"] == code
        )
        assert result.state == state
        assert state == {"stock": 7, "claims": {"A": 3}}
    with pytest.raises(Exception):
        runtime.execute(machine, state, "take", {"actor": "B", "amount": True})
    state = runtime.execute(machine, state, "take", {"actor": "B", "amount": 7}).state
    assert runtime.complete(machine, state)
    assert runtime.render_view(machine, state) == {"remaining": 0, "total": 10}
    transitions = tmp_path / "transitions.json"
    transitions.write_text(
        json.dumps([{"command": "take", "inputs": {"actor": "A", "amount": 10}}])
    )
    replay = cli("simulate", "--file", path, "--transitions", transitions)
    assert replay["data"]["final_state"] == {"stock": 0, "claims": {"A": 10}}

    # Bind the same machine to two isolated groups through authoring commands.
    draft = tmp_path / "draft.json"

    def ep(*args, ok=True):
        result = runner.invoke(app, list(map(str, args)))
        payload = json.loads(result.output)
        assert (result.exit_code == 0) == ok, result.output
        return payload

    def author(command, *args, **kwargs):
        return ep("orchestration", "author", command, draft, *args, **kwargs)

    ep(
        "orchestration",
        "author",
        "init",
        "--name",
        "Scoped resource",
        "--output",
        draft,
    )
    author("state", "--name", "resource", "--machine", f"ledger={path}")
    decision = tmp_path / "choice.json"
    feedback = tmp_path / "feedback.json"
    ep(
        "surveys",
        "create",
        "--question-type",
        "numerical",
        "--question-name",
        "amount",
        "--min-value",
        "0",
        "--max-value",
        "10",
        "--question-text",
        "Request tokens.",
        "--no-include-comment",
        "--output",
        decision,
    )
    ep(
        "surveys",
        "create",
        "--question-type",
        "multiple_choice",
        "--question-name",
        "acknowledge",
        "--option",
        "Continue",
        "--question-text",
        "Remaining stock: {{ shared_state.ledger.remaining }}",
        "--no-include-comment",
        "--output",
        feedback,
    )
    for group, amounts, stock in [("one", [3, 7], 0), ("two", [2, 3], 5)]:
        choose, done = f"{group}-take", f"{group}-done"
        author(
            "participant",
            "--name",
            f"{group}-observer",
            "--group",
            group,
            "--instruction",
            "Observe only.",
            "--trait",
            'job="observer"',
        )
        for slot in ["A", "B"]:
            author(
                "participant",
                "--name",
                f"{group}-{slot}",
                "--group",
                group,
                "--instruction",
                "Follow the resource rules.",
                "--trait",
                f'slot="{slot}"',
                "--trait",
                'job="claimant"',
            )
        author(
            "step",
            "--name",
            choose,
            "--group",
            group,
            "--where",
            'job="claimant"',
            "--survey",
            decision,
            "--private",
        )
        before = draft.read_bytes()
        author(
            "state-write",
            "--step",
            choose,
            "--state",
            "resource",
            "--machine",
            "ledger",
            "--scope",
            group,
            "--command",
            "take",
            "--input-answer",
            "amount=missing",
            "--input-trait",
            "actor=slot",
            ok=False,
        )
        assert draft.read_bytes() == before
        author(
            "state-write",
            "--step",
            choose,
            "--state",
            "resource",
            "--machine",
            "ledger",
            "--scope",
            group,
            "--command",
            "take",
            "--input-answer",
            "amount=amount",
            "--input-trait",
            "actor=slot",
        )
        author(
            "state-read",
            "--step",
            choose,
            "--state",
            "resource",
            "--machine",
            "ledger",
            "--scope",
            group,
        )
        author(
            "case-view",
            "--case",
            "isolation",
            "--step",
            choose,
            "--participant",
            f"{group}-A",
            "--machine",
            "ledger",
            "--equals",
            '{"remaining":10,"total":0}',
        )
        author(
            "step",
            "--name",
            done,
            "--group",
            group,
            "--where",
            'job="claimant"',
            "--survey",
            feedback,
            "--after",
            choose,
        )
        author(
            "state-read",
            "--step",
            done,
            "--state",
            "resource",
            "--machine",
            "ledger",
            "--scope",
            group,
        )
        for slot, amount in zip(["A", "B"], amounts):
            person = f"{group}-{slot}"
            author(
                "case-event",
                "--case",
                "isolation",
                "--step",
                choose,
                "--participant",
                person,
                "--status",
                "applied",
            )
            author(
                "case-view",
                "--case",
                "isolation",
                "--step",
                done,
                "--participant",
                person,
                "--machine",
                "ledger",
                "--equals",
                json.dumps({"remaining": stock, "total": 10 - stock}),
            )
            author(
                "case-answer",
                "--case",
                "isolation",
                "--step",
                choose,
                "--participant",
                person,
                "--answer-json",
                f"amount={amount}",
            )
            author(
                "case-answer",
                "--case",
                "isolation",
                "--step",
                done,
                "--participant",
                person,
                "--answer",
                "acknowledge=Continue",
                "--expect-text",
                f"Remaining stock: {stock}",
            )
        if group == "one":
            author(
                "case-reject",
                "--case",
                "isolation",
                "--step",
                choose,
                "--participant",
                "one-B",
                "--answers",
                '{"amount":11}',
                "--error-contains",
                "question constraints",
            )
        author(
            "case-state",
            "--case",
            "isolation",
            "--state",
            "resource",
            "--machine",
            "ledger",
            "--scope",
            group,
            "--field",
            f"stock={stock}",
            "--field",
            "claims=" + json.dumps(dict(zip(["A", "B"], amounts))),
        )
    receipt = author("rehearse", "--output", tmp_path / "run")
    check = receipt["data"]["rehearsals"][0]
    assert check["completed_items"] == 8 and check["state_checks"] == 2
    assert check["view_checks"] == 6
    assert check["event_checks"] == 4
    assert check["rejected_responses"] == 1 and check["model_calls"] == 0

    # A valid response can request a transition that the machine rejects. That
    # business event completes the interview item but leaves the resource intact.
    # It is distinct from case-reject's invalid-form/retry semantics.
    for group, amounts, stock in [("one", [3, 8], 7), ("two", [2, 3], 5)]:
        for slot, amount in zip(["A", "B"], amounts):
            rejected = group == "one" and slot == "B"
            author(
                "case-event",
                "--case",
                "business-rejection",
                "--step",
                f"{group}-take",
                "--participant",
                f"{group}-{slot}",
                "--status",
                "rejected" if rejected else "applied",
                *(["--reason", "overdraw"] if rejected else []),
            )
            author(
                "case-answer",
                "--case",
                "business-rejection",
                "--step",
                f"{group}-take",
                "--participant",
                f"{group}-{slot}",
                "--answer-json",
                f"amount={amount}",
            )
            author(
                "case-answer",
                "--case",
                "business-rejection",
                "--step",
                f"{group}-done",
                "--participant",
                f"{group}-{slot}",
                "--answer",
                "acknowledge=Continue",
                "--expect-text",
                f"Remaining stock: {stock}",
            )
        claims = {"A": 3} if group == "one" else {"A": 2, "B": 3}
        author(
            "case-state",
            "--case",
            "business-rejection",
            "--state",
            "resource",
            "--machine",
            "ledger",
            "--scope",
            group,
            "--field",
            f"stock={stock}",
            "--field",
            "claims=" + json.dumps(claims),
        )
    receipt = author("rehearse", "--output", tmp_path / "business-run")
    assert len(receipt["data"]["rehearsals"]) == 2
    assert all(c["event_checks"] == 4 for c in receipt["data"]["rehearsals"])

    before_events = draft.read_bytes()
    for extra in [
        ["--participant", "outsider", "--status", "applied"],
        ["--participant", "one-A", "--status", "applied", "--write-index", "1"],
        ["--participant", "one-A", "--status", "rejected"],
        ["--participant", "one-A", "--status", "applied", "--reason", "overdraw"],
        ["--participant", "one-A", "--status", "applied"],  # duplicate
    ]:
        author(
            "case-event", "--case", "isolation", "--step", "one-take", *extra, ok=False
        )
        assert draft.read_bytes() == before_events

    # Check the event itself, not the item's completed status or final balance.
    for index, (status, reason) in enumerate(
        [("applied", None), ("rejected", "wrong_code")]
    ):
        data = json.loads(before_events)
        case = next(c for c in data["cases"] if c["name"] == "business-rejection")
        check = next(c for c in case["expected_events"] if c["participant"] == "one-B")
        check.update(status=status, reason_code=reason)
        draft.write_text(json.dumps(data))
        failed = author(
            "rehearse", "--output", tmp_path / f"bad-event-{index}", ok=False
        )
        assert (
            "Incorrect state event one-take/one-B write 0 (ledger.take)"
            in failed["error"]["message"]
        )
        assert "overdraw" in failed["error"]["message"]
    draft.write_bytes(before_events)

    # Validate assignment/read binding before saving, and compare exact saved
    # views: a correct subset must not conceal an extra exposed field.
    before = draft.read_bytes()
    for person, machine, expected in [
        ("outsider", "ledger", "{}"),
        ("one-A", "unknown", "{}"),
        ("one-A", "ledger", "[]"),
    ]:
        author(
            "case-view",
            "--case",
            "isolation",
            "--step",
            "one-take",
            "--participant",
            person,
            "--machine",
            machine,
            "--equals",
            expected,
            ok=False,
        )
        assert draft.read_bytes() == before
    for index, expected in enumerate(
        [
            {"remaining": 10},
            {"remaining": 0, "total": 10},
            {"remaining": 10, "total": 0, "secret": None},
        ]
    ):
        author(
            "case-view",
            "--case",
            "isolation",
            "--step",
            "one-take",
            "--participant",
            "one-A",
            "--machine",
            "ledger",
            "--equals",
            json.dumps(expected),
        )
        failed = author(
            "rehearse", "--output", tmp_path / f"bad-view-{index}", ok=False
        )
        assert (
            "Incorrect opening view one-take/one-A.ledger" in failed["error"]["message"]
        )
        draft.write_bytes(before)

    # Two writes in one response have separate identities. The repeat is a
    # recorded business rejection, not a second withdrawal or a transport retry.
    author(
        "state-write",
        "--step",
        "one-take",
        "--state",
        "resource",
        "--machine",
        "ledger",
        "--scope",
        "one",
        "--command",
        "take",
        "--input-answer",
        "amount=amount",
        "--input-trait",
        "actor=slot",
    )
    for case in ["isolation", "business-rejection"]:
        for person in ["one-A", "one-B"]:
            reason = (
                "overdraw"
                if case == "business-rejection" and person == "one-B"
                else "duplicate"
            )
            author(
                "case-event",
                "--case",
                case,
                "--step",
                "one-take",
                "--participant",
                person,
                "--write-index",
                "1",
                "--status",
                "rejected",
                "--reason",
                reason,
            )
    receipt = author("rehearse", "--output", tmp_path / "two-write-run")
    assert all(c["event_checks"] == 6 for c in receipt["data"]["rehearsals"])


def test_map_and_type_notation_compile_to_native_data():
    from edsl.sharedstate.dsl import encode, decode

    for source, type_only in [
        ("map(text,optional(sequence(number(minimum=0))))", True),
        ('record({"role":text,"balance":number},allow_extra=false)', True),
        (
            'map_items(field("claims"),key="k",value="v",key_expr=local("k"),value_expr=local("v")*2)',
            False,
        ),
        (
            'choose(length(field("claims"))>=2 and field("stock")>0,field("stock"),0)',
            False,
        ),
    ]:
        value = parse_expression(source, type_only=type_only)
        assert encode(decode(encode(value))) == encode(value)


@pytest.mark.parametrize(
    "source,expected",
    [
        ("number(minimum=-1,maximum=495)", {"minimum": -1, "maximum": 495}),
        ("integer(minimum=-3,maximum=-1)", {"minimum": -3, "maximum": -1}),
        ("number(minimum=-0.25,maximum=1)", {"minimum": -0.25, "maximum": 1}),
        ("choice([-1,0,1])", {"options": [-1, 0, 1]}),
    ],
)
def test_negative_literal_type_parameters(source, expected):
    value = parse_expression(source, type_only=True)
    assert value.kwargs == expected


@pytest.mark.parametrize(
    "source",
    ["number(minimum=-1e999)", "number(minimum=-true)", 'number(minimum=-field("x"))'],
)
def test_negative_type_literals_do_not_admit_nonfinite_or_runtime_expressions(source):
    with pytest.raises(ValueError):
        parse_expression(source, type_only=True)


def test_map_lookup_omitted_default_serializes_native_null():
    actual = parse_expression('get({"A":12},"B")')
    explicit = parse_expression('get({"A":12},"B",null)')
    assert actual.to_dict() == explicit.to_dict()
    assert Runtime().evaluate(actual, {}) is None
    assert Runtime().evaluate(parse_expression('get({"A":12},"A")'), {}) == 12
