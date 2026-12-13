"""Exercise the local explorer without a browser, credentials, or inference."""

import json
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest
from click.testing import CliRunner

from edsl import Model
from edsl.__main__ import app
from edsl.examples.shared_state import appointment_booking as booking
from edsl.questions.exceptions import QuestionAnswerValidationError
from edsl.runner import Runner
from edsl.sharedstate.explorer import Explorer, EXAMPLES


@pytest.mark.parametrize("name", EXAMPLES)
def test_example_scripts(name):
    source = Explorer.example(name)
    json.dumps(source.info(), allow_nan=False)
    events = source.simulate(auto=True)
    json.dumps(events, allow_nan=False)
    assert any(e["kind"] == "write" for e in events)
    assert all("answer" in e for e in events if e["kind"] == "question")
    if name == "second_price_auction":
        assert events[-1]["state"]["auction"]["seller_cash"] == 70


def test_branching_reruns_from_fresh_state():
    source = Explorer.example("appointment_booking")
    first, second = source.people[:2]

    def path(decision):
        return source.simulate(
            [dict(first, answers={"slot": "09:00", "confirmation": decision}), second]
        )

    confirmed = path("Confirm")
    assert "09:00" not in confirmed[-1]["options"]
    assert "09:00" in path("Release")[-1]["options"]
    assert path("Confirm") == confirmed
    assert "09:00" in confirmed[3]["view"]["options"]
    assert confirmed[3]["before"] != confirmed[3]["state"]
    with pytest.raises(QuestionAnswerValidationError):
        path("Unknown")


def test_scoped_machine():
    source = Explorer(
        next(iter(Explorer.example("appointment_booking").machines.values()))
    )

    def hold(name, scope):
        return dict(
            command="hold",
            scope=scope,
            inputs=dict(respondent_id=name, slot="09:00", reservation_id=name),
        )

    events = source.simulate(commands=[hold("a", "X"), hold("b", "X"), hold("b", "Y")])
    assert events[3]["state"] == events[1]["state"]
    assert events[5]["version"] == 1
    assert set(events[5]["state"]["bookings"]) == {"b"}


def test_saved_sources_and_replay(tmp_path):
    from edsl.cli_shared import load_any_object

    survey, _, schedule = booking.build_survey()
    job = survey.by(booking.demo_agents()).by(Model("test"))
    results = Runner(interview_schedule=schedule).submit(job, cache=False).results()
    for name, obj in [("survey", survey), ("job", job), ("results", results)]:
        path = str(tmp_path / f"{name}.ep")
        obj.git.save(path, sync_coop=False)
        source = Explorer(load_any_object(path, preview=True))
        events = source.simulate(
            people=Explorer.example("appointment_booking").people
            if name == "survey"
            else None
        )
        if name == "results":
            assert source.mode == "replay"
            assert (
                events[0]["view"]
                == results.shared_state["bindings"][0]["events"][0]["value"]
            )
            assert any(e["observed"] for e in events)
        else:
            assert events[-1]["label"] == "slot"


def test_local_server():
    source = Explorer.example("appointment_booking")
    server = source.survey.explore(people=source.people, open_browser=False)
    try:
        with urlopen(server.url, timeout=5) as page:
            assert b"app.js" in page.read()
        req = Request(
            server.url + "api", data=b"{}", headers={"Content-Type": "application/json"}
        )
        with urlopen(req, timeout=5) as response:
            assert json.load(response)[-1]["label"] == "slot"
        req.add_header("Origin", "https://example.org")
        with pytest.raises(HTTPError) as err:
            urlopen(req, timeout=5)
        assert err.value.code == 403
    finally:
        server.close()


def test_cli_excludes_conflicting_sources(tmp_path):
    path = tmp_path / "machine.json"
    path.write_text("{}")
    result = CliRunner().invoke(
        app, ["state", "explore", "--machine", str(path), "--example", EXAMPLES[0]]
    )
    assert result.exit_code == 2
    assert json.loads(result.output)["error"]["code"] == "USAGE_ERROR"


def test_role_routing_and_scoped_state():
    from edsl.examples.shared_state.economic_game_ultimatum import build_survey

    survey, _ = build_survey("test")
    source = Explorer(survey)
    assert "role" in source.people[0]["traits"]
    people = [
        dict(traits=dict(role=role, name=role, pair_id="X"), answers=answers)
        for role, answers in [
            ("proposer", {"offer": 25}),
            ("responder", {"decision": "accept"}),
        ]
    ]
    events = source.simulate(people)
    questions = [e for e in events if e["kind"] == "question"]
    assert [q["label"] for q in questions] == ["offer", "decision"]
    assert "$25" in questions[1]["text"]
    assert events[-1]["complete"]


def test_pairs_reveal_offers_and_settle_independently():
    source = Explorer.example("ultimatum_game")
    events = source.simulate(auto=True)
    payouts = [e["answer"] for e in events if e["label"] == "payout"]
    assert payouts == ["Proposer $60, responder $40", "Proposer $0, responder $0"]
    pair = source.people[:2]
    branch = source.simulate([dict(pair[0], answers={"offer": 0}), pair[1]])
    assert branch[-1]["label"] == "decision"
    assert "Ana offers you $0" in branch[-1]["text"]


def test_poll_changes_followers_when_early_votes_change():
    source = Explorer.example("activity_poll")
    original = source.simulate(auto=True)
    people = source.people.copy()
    people[0] = dict(people[0], answers={"activity": "sailing"})
    branch = source.simulate(people, auto=True)
    assert original[-1]["view"]["counts"] == {"hike": 4, "sailing": 1}
    assert branch[-1]["view"]["counts"] == {"hike": 1, "sailing": 4}


def test_fund_closes_at_threshold():
    source = Explorer.example("crowdfunding")
    events = source.simulate(auto=True)
    assert events[-1]["person"] == 3
    assert events[-1]["answer"] == "Funded at $100"
    assert events[-1]["complete"]
    people = [dict(p, answers={"pledge": 0}) for p in source.people]
    unfunded = source.simulate(people)
    assert unfunded[-1]["person"] == 4
    assert unfunded[-1]["answer"] == "$100 to go"


def test_completion_statistics_only_include_prior_finishes():
    source = Explorer.example("survey_statistics")
    assert source.info()["timed"]
    first = source.simulate()
    assert first[-1]["text"] == "How do you usually get around your neighborhood?"
    assert first[0]["view"] == dict(
        completed=0, average_seconds=None, median_seconds=None
    )
    partial = source.simulate([dict(source.people[0], answers={"travel": "Walk"})])
    assert not any(e["kind"] == "write" for e in partial)
    events = source.simulate(auto=True)
    reads = [e for e in events if e["kind"] == "read"]
    assert [e["view"]["completed"] for e in reads] == [0, 1, 2, 3, 4]
    assert reads[3]["view"] == dict(completed=3, average_seconds=17, median_seconds=15)
    assert "1 person has completed" in next(
        e["text"] for e in events if e["person"] == 1 and e["kind"] == "question"
    )


def test_completion_statistics_deduplicate_and_isolate_studies():
    source = Explorer.example("survey_statistics")
    first, second = source.people[:2]
    first = dict(
        first,
        elapsed_seconds=9.5,
        answers={"travel": "Bike", "priority": "Safer crossings"},
    )
    duplicate = dict(first, elapsed_seconds=31)
    events = source.simulate([first, duplicate, second])
    assert events[-1]["view"] == dict(
        completed=1, average_seconds=9.5, median_seconds=9.5
    )
    assert "9.5 s" in events[-1]["text"]
    other = dict(second, traits=dict(second["traits"], study_id="other"))
    assert source.simulate([first, other])[-1]["view"]["completed"] == 0


@pytest.mark.parametrize("leader", [0, 1])
def test_parallel_booking_conflict(leader):
    source = Explorer.example("parallel_booking")
    source.people[leader]["traits"]["turn"] = -1
    events = source.simulate()
    choices = [e for e in events if e["label"] == "slot"]
    assert [e["version"] for e in choices] == [0, 0]
    assert choices[0]["options"] == choices[1]["options"]
    winner, loser = [e for e in events if e["label"] == "hold"]
    assert winner["person"] == leader
    assert winner["status"] == "applied"
    assert loser["status"] == "rejected"
    assert loser["reason"] == "slot_unavailable"
    assert loser["state"] == winner["state"]
    assert loser["inputs"]["slot"] in loser["view"]["options"]
    assert [e["person"] for e in events if e["label"] == "confirmation"] == [leader]
    assert events[-1]["answer"] == "confirmed"


def test_parallel_booking_distinct_slots():
    source = Explorer.example("parallel_booking")
    source.people[1]["answers"]["slot"] = "10:00"
    events = source.simulate()
    assert [e["version"] for e in events] == sorted(e["version"] for e in events)
    assert [e["status"] for e in events if e["label"] == "hold"] == [
        "applied",
        "applied",
    ]
    assert len(events[-1]["state"]["bookings"]) == 2
    assert all(
        b["status"] == "confirmed" for b in events[-1]["state"]["bookings"].values()
    )


@pytest.mark.parametrize("leader", [0, 1])
def test_parallel_quota_and_separate_groups(leader):
    source = Explorer.example("parallel_quota")
    source.people[leader]["traits"]["turn"] = -1
    events = source.simulate()
    assert [x["person"] for x in events if x["label"] == "experience"] == [leader]
    assert [x["reason"] for x in events if x.get("reason")] == ["type_quota_full"]
    source.people[1]["answers"]["respondent_type"] = "B"
    assert len([x for x in source.simulate() if x["label"] == "experience"]) == 2


@pytest.mark.parametrize("leader", [0, 1])
def test_parallel_market_rejects_stale_quotes(leader):
    source = Explorer.example("parallel_market")
    source.people[leader]["traits"]["turn"] = -1
    events = source.simulate()
    purchases = [x for x in events if x["label"] == "buy"]
    assert purchases[0]["person"] == leader
    assert purchases[1]["reason"] == "stale_quote"
    assert purchases[1]["state"] == purchases[0]["state"]
    assert events[-1]["view"]["price"] == 20 + 5 * purchases[0]["inputs"]["quantity"]
    source.people[leader]["answers"]["quantity"] = 0
    assert all(
        x["status"] == "applied" for x in source.simulate() if x["label"] == "buy"
    )


def test_parallel_poll_keeps_both_votes():
    source = Explorer.example("parallel_poll")
    for order in [0, -1]:
        source.people[1]["traits"]["turn"] = order
        events = source.simulate()
        assert [x["view"]["votes"] for x in events if x["kind"] == "read"][:2] == [
            {},
            {},
        ]
        assert events[-1]["view"]["counts"] == {"hike": 1, "sailing": 1}
    source.people[1]["answers"]["activity"] = "hike"
    assert source.simulate()[-1]["view"]["counts"] == {"hike": 2}
