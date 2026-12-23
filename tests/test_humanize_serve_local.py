"""ep humanize serve-local: the local runtime for human surveys with scripts and shared state."""

import json
import os
import time
import urllib.error
import urllib.request

import pytest
from click.testing import CliRunner

from edsl import QuestionCompute, QuestionFreeText, QuestionMultipleChoice, QuestionNumerical, Survey
from edsl.humanize_local.session import MAX_PAYLOAD_CHARS, LocalHumanizeRun, LocalRunError
from edsl.sharedstate import (
    Command,
    Machine,
    SharedState,
    SharedStateMap,
    StateType,
    arg,
    assign,
    field,
    record,
    state_field,
)

ENTRY = StateType.record({"name": StateType.text(), "score": StateType.number(minimum=0)})


def board_map():
    machine = Machine(
        name="Board",
        constants={},
        fields={"scores": state_field(StateType.sequence(ENTRY), [])},
        commands={
            "submit": Command(
                inputs={"player": StateType.text(), "score": StateType.number(minimum=0)},
                effects=(
                    assign("scores", field("scores").appended(record(name=arg("player"), score=arg("score")))),
                ),
            )
        },
        view={"scores": field("scores"), "plays": field("scores").length()},
    )
    return SharedStateMap(SharedState(board=machine), state_id="local-board-test")


def game_survey():
    board = board_map().by("global").board
    game = QuestionNumerical(question_name="game", question_text="Play, then report your score.")
    name = QuestionFreeText(question_name="player", question_text="You scored {{ game.answer }}. Your name?")
    double = QuestionCompute(question_name="double", question_text="{{ game.answer * 2 }}")
    table = QuestionFreeText(
        question_name="comments",
        question_text="{{ shared_state.board.plays }} plays; latest {{ shared_state.board.scores[-1].name }}. Comments?",
    )
    return Survey([board.read(), game, name, board.submit(player=name.answer, score=game.answer),
                   double, board.read(), table])


HOOK = "ep.log('ready', {q: context.questionName});"
SCHEMA = {"questions": {"game": {"javascript": {"hooks": {"question.ready": HOOK}}},
                        "comments": {"optional": True}}}


def play(run, name="Ada", score=420):
    page = run.start()
    assert page["question_name"] == "game"
    page = run.submit(page["response_uuid"], "game", score)
    assert page["question"]["question_text"] == f"You scored {score}. Your name?"
    page = run.submit(page["response_uuid"], "player", name)
    return page


# ---- engine ---------------------------------------------------------------------


def test_flow_templates_state_and_compute(tmp_path):
    run = LocalHumanizeRun(game_survey(), SCHEMA, output_dir=tmp_path)
    page = play(run)
    assert page["question_name"] == "comments"
    assert page["answers"]["double"] == 840
    assert page["question"]["question_text"].startswith("1 plays; latest Ada.")
    assert page["optional"] is True
    assert [o["status"] for o in page["state_outcomes"]] == ["applied"]

    done = run.submit(page["response_uuid"], "comments", None, skip=True)
    assert done["status"] == "completed"
    record_ = json.loads(run.responses_path.read_text().splitlines()[0])
    assert record_["answers"] == {"game": 420, "player": "Ada", "double": 840, "comments": None}
    assert record_["path"] == ["game", "player", "double", "comments"]


def test_shared_state_persists_between_runs_unless_fresh(tmp_path):
    def visit(name, **options):
        run = LocalHumanizeRun(game_survey(), SCHEMA, output_dir=tmp_path, **options)
        try:
            return play(run, name=name)
        finally:
            run.close()

    visit("Ada")
    page = visit("Bo")
    assert page["shared_state"]["board"]["plays"] == 2

    page = visit("Cy", fresh_state=True)
    assert page["shared_state"]["board"]["plays"] == 1


def test_templates_budget_and_rank_use_the_presented_choices(tmp_path):
    from edsl import QuestionBudget, QuestionRank

    survey = Survey([
        QuestionFreeText(question_name="player", question_text="Name?"),
        QuestionMultipleChoice(question_name="pick", question_text="Pick",
                               question_options=["{{ player.answer }}", "Other"]),
        QuestionBudget(question_name="split", question_text="Split", budget_sum=100,
                       question_options=["A", "B"]),
        QuestionRank(question_name="order", question_text="Rank", question_options=["A", "B"]),
    ])
    run = LocalHumanizeRun(survey, output_dir=tmp_path)
    rid = run.start()["response_uuid"]
    page = run.submit(rid, "player", "Ada")
    assert page["question"]["question_options"] == ["Ada", "Other"]
    assert "error" in run.submit(rid, "pick", "Unknown")
    assert run.submit(rid, "pick", "Ada")["question_name"] == "split"
    assert "error" in run.submit(rid, "split", [{"A": 40}, {"A": 60}])
    assert run.submit(rid, "split", [{"B": 60}, {"A": 40}])["answers"]["split"] == [40, 60]
    assert "error" in run.submit(rid, "order", {"A": 1, "B": 1})
    done = run.submit(rid, "order", {"A": 2, "B": 1})
    assert done["status"] == "completed" and done["answers"]["order"] == ["B", "A"]


CHOICES = ["apple", "banana", "cherry"]


@pytest.mark.parametrize(
    "kind, options, submitted, stored",
    [
        ("QuestionTopK", {}, ["apple", "banana"], ["apple", "banana"]),
        ("QuestionTopK", {"use_code": False}, ["apple", "banana"], ["apple", "banana"]),
        ("QuestionTopK", {"question_options": [10, 20, 30]}, ["10", "30"], [10, 30]),
        ("QuestionCheckBox", {"use_code": True}, ["apple", "cherry"], ["apple", "cherry"]),
        ("QuestionCheckBox", {"use_code": True, "question_options": [1, 2, 3]}, ["1", "3"], [1, 3]),
        ("QuestionDropdown", {"use_code": True}, ["banana"], ["banana"]),
        ("QuestionMultipleChoice", {"use_code": True}, "banana", "banana"),
        ("QuestionMultipleChoice", {"use_code": True, "question_options": [1, 2, 3]}, "1", 1),
        ("QuestionMultipleChoice", {"enumeration": "letters"}, "banana", "banana"),
        ("QuestionMultipleChoice", {"enumeration": "numeric_starts_with_1"}, "banana", "banana"),
        ("QuestionCheckBoxWithOther", {"use_code": True}, ["apple", "Other: fig"], ["apple", "Other: fig"]),
    ],
)
def test_coded_choices_store_the_option(tmp_path, kind, options, submitted, stored):
    import edsl.questions

    if kind == "QuestionTopK":
        options = {"min_selections": 2, "max_selections": 2, **options}
    question = getattr(edsl.questions, kind)(
        **{"question_name": "q", "question_text": "Pick", "question_options": CHOICES, **options})
    run = LocalHumanizeRun(Survey([question]), output_dir=tmp_path)
    rid = run.start()["response_uuid"]
    for invalid in ("unknown", "0", "A"):
        assert "error" in run.submit(rid, "q", [invalid] if isinstance(submitted, list) else invalid)
    done = run.submit(rid, "q", submitted)
    assert done["status"] == "completed" and done["answers"]["q"] == stored


def test_results_record_when_questions_were_shown_and_answered(tmp_path, monkeypatch):
    from edsl.humanize_local import session

    ticks = iter(range(60))
    monkeypatch.setattr(session, "_now", lambda: f"2026-01-01T00:00:{next(ticks):02d}.000Z")
    survey = Survey([QuestionFreeText(question_name=q, question_text=q) for q in ("one", "two", "three")])
    survey = survey.add_skip_rule("two", "{{ one.answer }} == 'skip'")
    run = LocalHumanizeRun(survey, {"questions": {"three": {"optional": True}}}, output_dir=tmp_path)
    rid = run.start()["response_uuid"]
    run.submit(rid, "one", "skip")
    run.submit(rid, "three", None, skip=True)

    record = run.results()[0]["randomization"]
    assert record["exposure_order"] == ["one", "three"]
    events = record["exposure_events"]
    assert [events[q]["answered"] for q in ("one", "two", "three")] == [True, False, False]
    assert events["one"]["started_at"] < events["one"]["answered_at"] < events["three"]["started_at"]
    assert events["two"]["started_at"] is None


def test_draw_once_and_count_browser_characters(tmp_path):
    survey = Survey([QuestionFreeText(question_name=q, question_text=q) for q in ("one", "two")])
    survey = survey.sample_questions(["one", "two"], sample_size=1)
    run = LocalHumanizeRun(survey, output_dir=tmp_path)
    page = run.start()
    rid, name = page["response_uuid"], page["question_name"]
    assert run.page(rid)["question_name"] == name
    receipt = run.log(rid, name, [
        {"event_name": "ok", "payload": "字" * 3998},
        {"event_name": "too_big", "payload": "😀" * 2000},
    ])
    assert receipt["accepted"] == 1 and len(receipt["dropped"]) == 1
    assert run.submit(rid, name, "ok")["status"] == "completed"


def test_unicode_hook_route(server, tmp_path):
    survey = Survey([QuestionFreeText(question_name="café", question_text="Name?")])
    server.run = LocalHumanizeRun(survey, output_dir=tmp_path / "unicode")
    status, _, script = request(server, server.prefix + "hooks/caf%C3%A9.js")
    assert status == 200 and "Hooks" in script


def test_state_paths_and_history_are_isolated(tmp_path):
    run = LocalHumanizeRun(game_survey(), SCHEMA, output_dir=tmp_path)
    for state_id in ("../old", str(tmp_path / "old"), r"C:\old"):
        assert run._state_path(state_id).parent == run.state_dir
    page = play(run)
    run.submit(page["response_uuid"], "comments", "complete")
    run.close()
    fresh = LocalHumanizeRun(game_survey(), SCHEMA, output_dir=tmp_path, fresh_state=True)
    assert not fresh.responses_path.exists()
    archive, = tmp_path.glob("previous-*")
    assert (archive / "responses.jsonl").is_file()
    assert list((archive / "state").glob("*.sqlite3"))


def test_invalid_answers_and_required_questions(tmp_path):
    run = LocalHumanizeRun(game_survey(), SCHEMA, output_dir=tmp_path)
    page = run.start()
    rid = page["response_uuid"]
    assert run.submit(rid, "game", "lots")["error"].startswith("Please enter a valid answer")
    assert run.submit(rid, "game", None, skip=True) == {"error": "game isn't optional."}
    with pytest.raises(LocalRunError, match="isn't the current question"):
        run.submit(rid, "player", "Ada")


def test_option_labels_map_back_to_typed_options(tmp_path):
    survey = Survey([
        QuestionMultipleChoice(question_name="pick", question_text="Pick", question_options=[1, 2, 3]),
        QuestionFreeText(question_name="why", question_text="Why {{ pick.answer + 1 }}?"),
    ])
    run = LocalHumanizeRun(survey, output_dir=tmp_path)
    page = run.start()
    assert page["question"]["question_options"] == ["1", "2", "3"]
    page = run.submit(page["response_uuid"], "pick", "2")
    assert page["answers"]["pick"] == 2
    assert page["question"]["question_text"] == "Why 3?"


def test_skip_rules_are_followed(tmp_path):
    survey = Survey([
        QuestionMultipleChoice(question_name="likes", question_text="Like it?", question_options=["yes", "no"]),
        QuestionFreeText(question_name="why_not", question_text="Why not?"),
        QuestionFreeText(question_name="end", question_text="Anything else?"),
    ]).add_rule("likes", "{{ likes.answer }} == 'yes'", "end")
    run = LocalHumanizeRun(survey, output_dir=tmp_path)
    page = run.start()
    assert run.submit(page["response_uuid"], "likes", "yes")["question_name"] == "end"


def test_log_limits_and_event_shape(tmp_path):
    run = LocalHumanizeRun(game_survey(), SCHEMA, output_dir=tmp_path)
    page = run.start()
    rid = page["response_uuid"]
    result = run.log(rid, "game", [
        {"event_name": "ok", "payload": {"a": 1}},
        {"event_name": "x" * 300, "payload": None},
        {"event_name": "", "payload": 1},
        {"event_name": "big", "payload": "y" * MAX_PAYLOAD_CHARS},
    ])
    assert result["accepted"] == 2 and len(result["dropped"]) == 2
    events = run.events(rid)
    assert [e["client_seq"] for e in events] == [0, 1]
    assert len(events[1]["event_name"]) == 200
    assert set(events[0]) == {
        "id", "received_at", "client_ts", "response_uuid", "log_session_uuid", "session_state",
        "client_seq", "question_name", "event_name", "payload", "hook_event", "event_type", "source",
    }
    assert events[0]["session_state"] == "unknown"

    page = run.submit(rid, "game", 10)
    page = run.submit(rid, "player", "Ada")
    run.submit(rid, "comments", "fun")
    saved = [json.loads(line) for line in run.events_path.read_text().splitlines()]
    assert {e["session_state"] for e in saved} == {"complete"}


def test_script_files_are_reread(tmp_path):
    script = tmp_path / "game.js"
    script.write_text("ep.log('v1');")
    run = LocalHumanizeRun(game_survey(), output_dir=tmp_path / "out",
                           script_files={"game": {"question.ready": script}})
    assert run.hooks("game") == {"question.ready": "ep.log('v1');"}
    script.write_text("ep.log('v2');")
    assert run.hooks("game") == {"question.ready": "ep.log('v2');"}


def test_refuses_what_humanize_refuses(tmp_path):
    with pytest.raises(LocalRunError, match="references a question|not in the survey|nope"):
        LocalHumanizeRun(game_survey(), {"questions": {"nope": {"optional": True}}}, output_dir=tmp_path)


# ---- server -----------------------------------------------------------------------


@pytest.fixture
def server(tmp_path, monkeypatch):
    from edsl.humanize_local import server as server_module

    monkeypatch.setattr(server_module, "renderer_assets", lambda: ("/* renderer */", "/* styles */"))
    run = LocalHumanizeRun(game_survey(), SCHEMA, output_dir=tmp_path)
    instance = server_module.serve(run, open_browser=False)
    yield instance
    instance.shutdown()


def request(server, path, body=None, headers=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        server.origin + path, data=data,
        headers={"Content-Type": "application/json", **(headers or {})},
    )
    with urllib.request.urlopen(req, timeout=10) as response:
        return response.status, dict(response.headers), response.read().decode()


def test_server_serves_pages_hooks_and_api(server):
    status, headers, html = request(server, server.prefix)
    assert status == 200 and "renderer.js" in html
    csp = headers["Content-Security-Policy"]
    assert "script-src 'self' https://cdnjs.cloudflare.com" in csp and "connect-src 'self'" in csp
    assert "unsafe-eval" not in csp

    _, _, hook = request(server, server.prefix + "hooks/game.js")
    assert '"question.ready": function (context, ep) {' in hook and HOOK in hook

    _, _, raw = request(server, server.prefix + "api", {"action": "start"})
    page = json.loads(raw)
    assert page["question_name"] == "game" and page["hooks"] == ["question.ready"]
    assert page["context"] == {"questionName": "game", "questionType": "numerical", "isPreview": False}
    _, _, raw = request(server, server.prefix + "api", {
        "action": "log", "response_uuid": page["response_uuid"], "question_name": "game",
        "events": [{"event_name": "ready", "payload": {"q": "game"}}]})
    assert json.loads(raw)["accepted"] == 1
    _, _, raw = request(server, server.prefix + "api", {
        "action": "submit", "response_uuid": page["response_uuid"], "question_name": "game", "value": 5})
    assert json.loads(raw)["question_name"] == "player"


def test_server_refuses_other_paths_and_origins(server):
    for path in ("/", "/elsewhere/", server.prefix + "hooks/missing.js"):
        with pytest.raises(urllib.error.HTTPError) as caught:
            request(server, path)
        assert caught.value.code in (403, 404)
    with pytest.raises(urllib.error.HTTPError) as caught:
        request(server, server.prefix + "api", {"action": "start"}, headers={"Origin": "https://evil.example"})
    assert caught.value.code == 403


# ---- CLI ----------------------------------------------------------------------------


def test_cli_rejects_bad_javascript_specs(tmp_path):
    from edsl.__main__ import app

    path = tmp_path / "survey.json"
    path.write_text(json.dumps(game_survey().to_dict()))
    result = CliRunner().invoke(app, ["humanize", "serve-local", str(path), "--javascript", "game=x.js", "--no-browser"])
    assert result.exit_code != 0
    assert "QUESTION:HOOK=FILE" in result.output


# ---- opt-in browser run with the real renderer ---------------------------------------


def test_browser_run_with_real_renderer(tmp_path):
    channel = os.environ.get("EDSL_OFFLINE_BROWSER")
    if not channel:
        pytest.skip("Set EDSL_OFFLINE_BROWSER=chrome to run the installed browser.")
    playwright = pytest.importorskip("playwright.sync_api")
    from edsl.humanize_local.server import serve

    script = tmp_path / "game.js"
    script.write_text(
        "const input = this.getQuestionContainer().querySelector('input');\n"
        "const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;\n"
        "set.call(input, '42'); input.dispatchEvent(new Event('input', {bubbles: true}));\n"
        "ep.log('ready', {q: context.questionName});\n"
        "try { eval('1'); } catch (e) { ep.log('eval_blocked'); }\n"
    )
    run = LocalHumanizeRun(game_survey(), {"questions": {"comments": {"optional": True}}},
                           output_dir=tmp_path / "out", script_files={"game": {"question.ready": script}})
    instance = serve(run, open_browser=False)
    try:
        with playwright.sync_playwright() as p, p.chromium.launch(channel=channel) as browser:
            page = browser.new_page()
            page.set_default_timeout(10000)
            page.goto(instance.url)
            # The page's CSP forbids eval, so wait with locators, not wait_for_function.
            page.locator("#event-log", has_text="eval_blocked").wait_for()
            assert "script-src" in page.inner_text("#problems")
            page.click(".edsl-next-button")
            page.get_by_text("You scored 42.").wait_for()
            page.fill("#respondent textarea", "Robot")
            page.click(".edsl-next-button")
            page.get_by_text("latest Robot").wait_for()
            page.click("#skip")
            page.wait_for_selector("#done", state="visible")
        record_ = json.loads(run.responses_path.read_text().splitlines()[-1])
        assert record_["answers"]["game"] == 42 and record_["answers"]["player"] == "Robot"
        assert [e["event_name"] for e in run.events()] == ["ready", "eval_blocked"]
    finally:
        instance.shutdown()


def test_browser_saves_events_logged_as_the_page_closes(tmp_path):
    channel = os.environ.get("EDSL_OFFLINE_BROWSER")
    if not channel:
        pytest.skip("Set EDSL_OFFLINE_BROWSER=chrome to run the installed browser.")
    playwright = pytest.importorskip("playwright.sync_api")
    from edsl.humanize_local.server import serve

    script = tmp_path / "game.js"
    script.write_text(
        "for (let i = 0; i < 30; i++) ep.log('early', {i, text: 'x'.repeat(3000)});\n"
        "window.addEventListener('pagehide', () => {\n"
        "  for (let i = 0; i < 10; i++) ep.log('late', {i, text: 'x'.repeat(3000)});\n"
        "}, {capture: true});\n"
    )
    run = LocalHumanizeRun(game_survey(), output_dir=tmp_path / "out",
                           script_files={"game": {"question.ready": script}})
    instance = serve(run, open_browser=False)
    try:
        with playwright.sync_playwright() as p, p.chromium.launch(channel=channel) as browser:
            page = browser.new_page()
            page.goto(instance.url)
            page.locator("#event-log", has_text="early").wait_for()
            page.goto("about:blank")
            deadline = time.monotonic() + 5
            while len(run.events()) < 40 and time.monotonic() < deadline:
                time.sleep(0.05)
        events = run.events()
        assert [e["payload"]["i"] for e in events if e["event_name"] == "early"] == list(range(30))
        assert sorted(e["payload"]["i"] for e in events if e["event_name"] == "late") == list(range(10))
    finally:
        instance.shutdown()


# ---- Results export -------------------------------------------------------------------


def finish(run, name="Ada", score=420):
    page = play(run, name=name, score=score)
    run.log(page["response_uuid"], "game", [{"event_name": "game_over", "payload": {"score": score}}])
    return run.submit(page["response_uuid"], "comments", "fun")


def test_results_match_hosted_human_results(tmp_path):
    import warnings

    run = LocalHumanizeRun(game_survey(), SCHEMA, output_dir=tmp_path)
    finish(run, "Ada", 420)
    finish(run, "Bo", 99)
    run.start()  # an unfinished response is left out
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        results = run.results()
    rows = results.select("agent.response_uuid", "agent.response_status", "answer.game", "answer.player").to_dicts()
    assert [(r["game"], r["player"], r["response_status"]) for r in rows] == [(420, "Ada", "complete"), (99, "Bo", "complete")]
    bindings = results.shared_state["bindings"]
    assert [b["state_id"] for b in bindings] == ["local-board-test"]
    assert bindings[0]["entry_snapshots"][0]["state"] == {"board": {"scores": []}}
    assert bindings[0]["exit_snapshots"][0]["state"]["board"]["scores"] == [
        {"name": "Ada", "score": 420}, {"name": "Bo", "score": 99}]


def test_exports_keep_displayed_choices_and_history(tmp_path, monkeypatch):
    from edsl import Results

    survey = Survey([
        QuestionFreeText(question_name="player", question_text="Name?"),
        QuestionMultipleChoice(question_name="pick", question_text="Pick",
                               question_options=["{{ player.answer }}", "Other"]),
    ])
    run = LocalHumanizeRun(survey, output_dir=tmp_path)
    for player in ("Ada", "Bo"):
        rid = run.start()["response_uuid"]
        run.submit(rid, "player", player)
        run.submit(rid, "pick", player)
        saved = run.save_results()
        if player == "Ada":
            first_commit = saved["commit"]
    reopened = Results.git.load(saved["path"], sync_coop=False)
    assert [row.get_question_options("pick") for row in reopened] == [
        ["Ada", "Other"], ["Bo", "Other"]
    ]
    assert len(Results.git.load(saved["path"], ref=first_commit, sync_coop=False)) == 1

    def fail():
        raise LocalRunError("export failed")

    monkeypatch.setattr(run, "_build_results", fail)
    with pytest.raises(LocalRunError, match="export failed"):
        run.save_results()
    assert len(Results.git.load(saved["path"], sync_coop=False)) == 2


def test_shutdown_drains_requests(server, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    entered, release = Event(), Event()
    original = server.run.submit

    def submit(*args, **kwargs):
        entered.set()
        assert release.wait(5)
        return original(*args, **kwargs)

    page = play(server.run)
    monkeypatch.setattr(server.run, "submit", submit)
    with ThreadPoolExecutor(2) as pool:
        pending = pool.submit(request, server, server.prefix + "api", {
            "action": "submit", "response_uuid": page["response_uuid"],
            "question_name": "comments", "value": "final",
        })
        assert entered.wait(5)
        stopping = pool.submit(server.shutdown)
        try:
            assert not stopping.done()
        finally:
            release.set()
        stopping.result(timeout=5)
        assert server.run.results()[0].answer["comments"] == "final"
        assert pending.result()[0] == 200


def test_results_need_a_completed_response(tmp_path):
    run = LocalHumanizeRun(game_survey(), SCHEMA, output_dir=tmp_path)
    with pytest.raises(LocalRunError, match="No completed"):
        run.results()


def test_export_results_and_event_summary_cli(tmp_path):
    from edsl.__main__ import app

    survey_path = tmp_path / "survey.json"
    survey_path.write_text(json.dumps(game_survey().to_dict()))
    out = tmp_path / "out"
    run = LocalHumanizeRun(game_survey(), SCHEMA, output_dir=out)
    finish(run, "Ada", 420)

    runner = CliRunner()
    export = ["humanize", "serve-local", str(survey_path), "--output", str(out),
              "--schema", _schema_file(tmp_path), "--export-results"]
    busy = runner.invoke(app, export)
    assert "Another local run" in json.loads(busy.output)["error"]["message"]
    run.close()
    result = runner.invoke(app, export)
    assert result.exit_code == 0, result.output
    saved = json.loads(result.output)["data"]["results"]
    assert saved["responses"] == 1 and (out / "results.ep").exists()

    summary = runner.invoke(app, ["results", "event-summary", str(out / "results.ep"), "--events",
                                  str(out / "events.jsonl"), "--question", "game", "--event", "game_over",
                                  "-o", str(tmp_path / "summary.csv")])
    assert summary.exit_code == 0, summary.output
    data = json.loads(summary.output)["data"]
    assert (data["eligible_responses"], data["observed"]) == (1, 1)

    state = runner.invoke(app, ["results", "state", "--file", str(out / "results.ep")])
    assert json.loads(state.output)["data"]["binding_count"] == 1


def test_one_run_at_a_time_uses_an_output_folder(tmp_path):
    first = LocalHumanizeRun(game_survey(), SCHEMA, output_dir=tmp_path)
    finish(first)
    before = first.events_path.read_text()
    for options in ({}, {"fresh_state": True}):
        with pytest.raises(LocalRunError, match="Another local run"):
            LocalHumanizeRun(game_survey(), SCHEMA, output_dir=tmp_path, **options)
    assert first.events_path.read_text() == before and not list(tmp_path.glob("previous-*"))

    first.close()
    second = LocalHumanizeRun(game_survey(), SCHEMA, output_dir=tmp_path)
    finish(second, "Bo")
    assert len(second.events()) == 2


def test_results_leave_out_responses_to_other_questions(tmp_path):
    def answer(text, value):
        run = LocalHumanizeRun(Survey([QuestionFreeText(question_name="q", question_text=text)]), output_dir=tmp_path)
        if value:
            run.submit(run.start()["response_uuid"], "q", value)
        return run

    answer("Old wording?", "old").close()
    empty = answer("New wording?", None)
    with pytest.raises(LocalRunError, match="1 from another version"):
        empty.save_results()
    empty.close()

    run = answer("New wording?", "new")
    assert [row.answer["q"] for row in run.results()] == ["new"]
    saved = run.save_results()
    assert (saved["responses"], saved["other_version_responses"]) == (1, 1)
    assert len(run.responses_path.read_text().splitlines()) == 2


def test_labelled_scale_runs_and_matches_after_reloading(tmp_path):
    from edsl import QuestionLinearScale

    survey = Survey([QuestionLinearScale(question_name="q", question_text="Rate it", question_options=[1, 2, 3],
                                         option_labels={1: "Bad", 3: "Good"})])
    run = LocalHumanizeRun(survey, output_dir=tmp_path)
    run.submit(run.start()["response_uuid"], "q", "3")
    run.close()
    reloaded = Survey.from_dict(json.loads(json.dumps(survey.to_dict())))
    assert LocalHumanizeRun(reloaded, output_dir=tmp_path).results()[0].answer["q"] == 3


def test_default_folder_keeps_version_suffixes(tmp_path):
    from edsl.__main__ import app

    for version in ("v1", "v2"):
        path = tmp_path / f"pilot.{version}.json"
        path.write_text(json.dumps(game_survey().to_dict()))
        CliRunner().invoke(app, ["humanize", "serve-local", str(path), "--export-results"])
    assert sorted(p.name for p in tmp_path.glob("*-local")) == ["pilot.v1-local", "pilot.v2-local"]


def _schema_file(tmp_path):
    path = tmp_path / "humanize.json"
    path.write_text(json.dumps(SCHEMA))
    return str(path)
