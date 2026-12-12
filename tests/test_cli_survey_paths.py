"""Check actual CLI envelopes and routing on reopened local surveys."""

import json

import pytest
from click.testing import CliRunner

from edsl import Question, Survey
from edsl.__main__ import app
from edsl.base.git_accessor import GitBackedInstanceAccessor


def question(name, kind="free_text", **options):
    return Question(kind, question_name=name, question_text=name + "?", **options)


def check(survey_path, cases):
    path = survey_path.parent / "paths.json"
    path.write_text(json.dumps({"cases": cases}))
    reply = CliRunner().invoke(
        app, ["surveys", "check-paths", str(survey_path), "--cases", str(path)]
    )
    return reply.exit_code, json.loads(reply.output)


def case(name, expected, **answers):
    return {"name": name, "expected_path": expected, "answers": answers}


def test_reports_first_divergence_for_each_failure_and_checks_end(
    tmp_path, monkeypatch
):
    survey = Survey(
        [
            question("consent", "multiple_choice", question_options=["Yes", "No"]),
            question("rating", "numerical"),
            question("urgent"),
            question("routine"),
            question("closing"),
        ]
    )
    survey.add_stop_rule("consent", "{{ consent.answer }} == 'No'")
    survey.add_rule("rating", "{{ rating.answer }} <= 3", "urgent")
    # The more general rule wins. It makes a realistic broken fixture.
    survey.add_rule("rating", "{{ rating.answer }} <= 6", "routine")
    path = tmp_path / "triage.ep"
    survey.git.save(path, sync_coop=False)
    original = path.read_bytes()

    def reject_sync(*args, **kwargs):
        pytest.fail("check-paths contacted Coop")

    monkeypatch.setattr(
        GitBackedInstanceAccessor, "_coop_pull_if_remote_updated", reject_sync
    )
    declined = case("declines", ["consent"], consent="No")
    code, result = check(
        path,
        [
            declined,
            case(
                "zero",
                ["consent", "rating", "urgent", "closing"],
                consent="Yes",
                rating=0,
            ),
            case(
                "too short", ["consent", "rating", "routine"], consent="Yes", rating=3.5
            ),
            case("too long", ["consent", "rating"], consent="No"),
        ],
    )
    assert code == 5
    err = result["error"]
    assert err["code"] == "PATH_CHECK_FAILED" and "3 of 4" in err["message"]
    assert [
        (r["name"], r["after"], r["expected"], r["actual"]) for r in err["details"]
    ] == [
        ("zero", "rating", "urgent", "routine"),
        ("too short", "routine", None, "closing"),
        ("too long", "consent", "rating", None),
    ]
    code, result = check(
        path,
        [
            declined,
            case(
                "routine",
                ["consent", "rating", "routine", "closing"],
                consent="Yes",
                rating=3.5,
            ),
        ],
    )
    assert code == 0 and result["data"]["passed"] == 2
    assert result["data"]["cases"][1]["visited"] == [
        "consent",
        "rating",
        "routine",
        "closing",
    ]
    assert path.read_bytes() == original


def test_context_first_skip_and_answers_from_skipped_questions(tmp_path):
    path = tmp_path / "context.ep"
    survey = Survey([question("intro"), question("detail"), question("end")])
    survey.add_skip_rule("intro", "'{{ scenario.region }}' == 'West'")
    survey.add_stop_rule("detail", "'{{ persona.role }}' == 'manager'")
    survey.git.save(path, sync_coop=False)
    first = {
        **case("west manager", ["detail"]),
        "scenario": {"region": "West"},
        "agent": {"role": "manager"},
    }
    second = {
        **case("east staff", ["intro", "detail", "end"]),
        "scenario": {"region": "East"},
        "agent": {"role": "staff"},
    }
    assert check(path, [first, second])[0] == 0

    other = tmp_path / "skipped.ep"
    survey = Survey(
        [question("enter"), question("skipme"), question("follow"), question("end")]
    )
    survey.add_skip_rule("skipme", "True")
    survey.add_skip_rule("follow", "{{ skipme.answer }} == 'skip'")
    survey.git.save(other, sync_coop=False)
    assert (
        check(
            other, [case("unused answer", ["enter", "follow", "end"], skipme="skip")]
        )[0]
        == 0
    )


def test_first_question_can_be_conditionally_skipped_before_shuffled_block(tmp_path):
    survey = Survey([question(name) for name in ["consent", "fresh", "late"]])
    survey.add_skip_rule("consent", "'{{ scenario.channel }}' != 'web'")
    survey.randomize_question_order("screeners", ["fresh", "late"])
    path = tmp_path / "entry.ep"
    survey.git.save(path, sync_coop=False)
    block = {"any_order": ["fresh", "late"]}
    code, result = check(
        path,
        [
            {**case("web", ["consent", block]), "scenario": {"channel": "web"}},
            {**case("phone", [block]), "scenario": {"channel": "phone"}},
        ],
    )
    assert code == 0 and result["data"]["passed"] == 2


def test_missing_routing_answer_cannot_pass_by_default(tmp_path):
    survey = Survey([question("signed"), question("end")])
    survey.add_stop_rule("signed", "{{ signed.answer }} == 'no'")
    path = tmp_path / "unchecked.ep"
    survey.git.save(path, sync_coop=False)
    code, result = check(path, [case("missing", ["signed", "end"])])
    assert code == 5 and "Supply an answer" in result["error"]["details"][0]["message"]


@pytest.mark.parametrize(
    "cases",
    [
        [],
        [{"name": "bad", "expected_path": "consent"}],
        [{"name": "bad", "expected_path": [], "typo": {}}],
    ],
)
def test_invalid_cases(tmp_path, cases):
    path = tmp_path / "survey.ep"
    Survey.example().git.save(path, sync_coop=False)
    code, result = check(path, cases)
    assert code == 2 and result["error"]["code"] == "INVALID_PATH_CASES"


def test_empty_and_randomized_surveys(tmp_path):
    empty = tmp_path / "empty.ep"
    Survey([]).git.save(empty, sync_coop=False)
    assert check(empty, [case("empty", [])])[0] == 0
    randomized = Survey([question("a"), question("b")])
    randomized.randomize_question_order("pair", ["a", "b"])
    path = tmp_path / "random.ep"
    randomized.git.save(path, sync_coop=False)
    # A case that names no order must hold in both, so written order fails for b, a.
    code, result = check(path, [case("fixed", ["a", "b"])])
    assert code == 5 and result["error"]["code"] == "PATH_CHECK_FAILED"
    assert result["error"]["details"][0]["question_order"] == ["b", "a"]
    named = {**case("named", ["b", "a"]), "question_order": ["b", "a"]}
    assert check(path, [named])[0] == 0

    canonical = {"any_order": ["a", "b"]}
    reverse = {"any_order": ["b", "a"]}
    code, result = check(path, [case("shuffled", [reverse])])
    assert code == 0
    assert result["data"]["cases"][0]["visited"] == [canonical]

    for expected in [
        [{"any_order": ["a", "b", "c"]}],
        [{"any_order": ["a", "a"]}],
    ]:
        code, result = check(path, [case("wrong block", expected)])
        assert code == 5
        assert result["error"]["details"][0]["actual"] == canonical

    fixed = Survey([question("a"), question("b")])
    fixed.git.save(path, sync_coop=False)
    assert check(path, [case("missing shuffle", [canonical])])[0] == 5
    fixed.sample_questions(["a", "b"], sample_size=1)
    fixed.git.save(path, sync_coop=False)
    assert (
        check(path, [case("sample", ["a"])])[1]["error"]["code"]
        == "PATH_CHECK_FAILED"
    )


def test_shuffled_block_exit_bypass_and_unwanted_followup(tmp_path):
    names = ["consent", "outage", "restart", "equipment", "reliability", "closing"]
    survey = Survey([question(name) for name in names])
    survey.randomize_question_order("screeners", ["outage", "restart"])
    survey.add_rule("consent", "{{ consent.answer }} == 'skip'", "closing")
    survey.add_stop_rule("consent", "{{ consent.answer }} == 'no'")
    survey.add_block_exit_rule(
        "screeners",
        "{{ outage.answer }} != 'yes' or {{ restart.answer }} != 'yes'",
        "reliability",
    )
    path = tmp_path / "workshop.ep"
    survey.git.save(path, sync_coop=False)
    step = {"any_order": ["restart", "outage"]}
    cases = [
        case("opt out", ["consent"], consent="no"),
        case("bypass", ["consent", "closing"], consent="skip"),
    ]
    for outage in ["yes", "no"]:
        for restart in ["yes", "no"]:
            followup = "equipment" if outage == restart == "yes" else "reliability"
            cases.append(
                case(
                    f"{outage}/{restart}",
                    ["consent", step, followup, "closing"],
                    consent="yes",
                    outage=outage,
                    restart=restart,
                )
            )

    code, result = check(path, cases)
    assert code == 5
    (failure,) = result["error"]["details"]
    assert (
        failure["name"],
        failure["after"],
        failure["expected"],
        failure["actual"],
    ) == ("yes/yes", "equipment", "closing", "reliability")
    survey.add_rule("equipment", "True", "closing")
    survey.git.save(path, sync_coop=False)
    assert check(path, cases)[1]["data"]["passed"] == 6
    del cases[-1]["answers"]["restart"]
    assert (
        "Supply an answer for routing input 'restart'"
        in check(path, cases)[1]["error"]["message"]
    )


def test_choose_question_or_group_mode(tmp_path):
    path = tmp_path / "test.ep"
    Survey.example().git.save(path, sync_coop=False)
    for flags in [
        [],
        ["--paths", "{}"],
        ["--schema", str(path)],
        ["--cases", str(path), "--paths", "{}"],
    ]:
        result = CliRunner().invoke(app, ["surveys", "check-paths", str(path), *flags])
        assert (
            result.exit_code == 2
            and json.loads(result.output)["error"]["code"] == "USAGE_ERROR"
        )


def test_route_hint_from_current_local_survey_replays_independent_cases(tmp_path):
    import shlex

    runner = CliRunner()
    path = tmp_path / "team's survey.ep"
    survey = Survey([question("join"), question("followup")])
    survey.git.save(path, sync_coop=False)
    commands = [("surveys", "questions"), ("surveys", "show")]
    for cmd in commands:
        assert "path_check" not in json.loads(runner.invoke(app, [*cmd, str(path)]).stdout)["data"]
    survey.add_stop_rule("join", "{{ join.answer }} == 'No'")
    survey.git.save(path, sync_coop=False)
    for cmd in commands:
        r = runner.invoke(app, [*cmd, str(path)])
        assert r.exit_code == 0, r.output
        hint = json.loads(r.stdout)["data"]["path_check"]
        argv = shlex.split(hint["command_template"])
        cases_path = tmp_path / "brief.json"
        cases_path.write_text(json.dumps({"cases": [case("declines", ["join"], join="No")]}))
        argv[argv.index("EXPECTED_PATHS.json")] = str(cases_path)
        checked = runner.invoke(app, argv[1:])
        assert checked.exit_code == 0, checked.output
    past = runner.invoke(app, ["surveys", "questions", str(path), "--ref", "HEAD"])
    assert past.exit_code == 0 and "path_check" not in json.loads(past.stdout)["data"]


def test_first_skip_runs_once_in_assertions_and_named_traces(tmp_path):
    path = tmp_path / "start.ep"
    survey = Survey([question(name) for name in ("intro", "detail", "close")])
    survey.add_skip_rule("intro", "True")
    survey.git.save(path, sync_coop=False)
    assert check(path, [case("first skip", ["detail", "close"])])[0] == 0
    reply = CliRunner().invoke(app, ["surveys", "check-paths", str(path), "--routes", '{"probe":{}}'])
    assert reply.exit_code == 0, reply.output
    assert json.loads(reply.output)["data"]["routes"] == [{"name": "probe", "visited": ["detail", "close"]}]


def test_named_routes_reject_underdetermined_paths(tmp_path):
    for name, condition, message in [
        ("chance", "random() < 0.5", "randomized"),
        ("filter", "'{{ [0, 1] | random }}' == '1'", "randomized"),
        ("block_filter", "'{% set pick = [0, 1] | random %}{{ pick }}' == '1'", "randomized"),
        ("agent", "'{{ agent.role }}' == 'staff'", "context"),
        ("answer", "{{ first.answer }} == 'stop'", "Supply an answer"),
    ]:
        path = tmp_path / f"{name}.ep"
        survey = Survey([question("first"), question("end")])
        survey.add_stop_rule("first", condition)
        survey.git.save(path, sync_coop=False)
        reply = CliRunner().invoke(app, ["surveys", "check-paths", str(path), "--routes", '{"sample":{}}'])
        assert reply.exit_code == 5 and message in json.loads(reply.output)["error"]["message"], reply.output
