"""ep humanize serve-local: the local runtime for human surveys with scripts and shared state."""

import json
from pathlib import Path
import os
import signal
import time
import urllib.error
import urllib.request

import pytest
from click.testing import CliRunner

from edsl import QuestionCompute, QuestionFreeText, QuestionMatrix, QuestionMultipleChoice, QuestionNumerical, Survey, SurveyMessage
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
    # Events were dropped, so the session is known to be incomplete, as coopr reports it.
    assert events[0]["session_state"] == "truncated"

    page = run.submit(rid, "game", 10)
    page = run.submit(rid, "player", "Ada")
    run.submit(rid, "comments", "fun")
    saved = [json.loads(line) for line in run.events_path.read_text().splitlines()]
    assert {e["session_state"] for e in saved} == {"truncated"}  # still missing the dropped two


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
        "ep.log('ready', {q: context.questionName, element: this.getQuestionContainer().className, of: this.getQuestionContainer().closest('[data-question-name]').dataset.questionName});\n"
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
        # Hooks get the question's container, as hosted surveys do, not the page area.
        assert run.events()[0]["payload"] == {"q": "game", "element": "edsl-question-container", "of": "game"}
    finally:
        instance.shutdown()


# ---- replacing the state definition --------------------------------------------------


def board_v2(commands=True):
    from edsl.sharedstate import local

    old = board_map().machine
    view = dict(old.view)
    view["top"] = field("scores").sorted_by(item="e", key=local("e").get("score"), descending=True).taken(2)
    machine = Machine(name=old.name, constants=old.constants, fields=old.fields,
                      commands=old.commands if commands else {}, view=view)
    return SharedStateMap(SharedState(board=machine), state_id="local-board-test")


def test_a_replacement_definition_is_used(tmp_path):
    run = LocalHumanizeRun(game_survey(), SCHEMA, output_dir=tmp_path, state_maps=[board_v2()])
    assert run.describe()["state_replaced"] == ["local-board-test"]
    finish(run, "Ada", 10)
    page = play(run, "Bo", 90)
    assert [e["name"] for e in page["shared_state"]["board"]["top"]] == ["Bo", "Ada"]
    assert "top" in json.dumps(run.results().shared_state["bindings"][0]["definition"])


def test_a_replacement_must_fit_the_survey(tmp_path):
    with pytest.raises(LocalRunError, match="command board.submit isn't in the replacement"):
        LocalHumanizeRun(game_survey(), SCHEMA, output_dir=tmp_path, state_maps=[board_v2(commands=False)])
    other = SharedStateMap(board_v2().definition, state_id="someone-else")
    with pytest.raises(LocalRunError, match="No step in this survey uses state_id 'someone-else'"):
        LocalHumanizeRun(game_survey(), SCHEMA, output_dir=tmp_path, state_maps=[other])


def test_a_changed_definition_over_existing_state_is_refused(tmp_path):
    first = LocalHumanizeRun(game_survey(), SCHEMA, output_dir=tmp_path)
    finish(first)
    first.close()
    with pytest.raises(LocalRunError, match="another definition.*--fresh-state"):
        LocalHumanizeRun(game_survey(), SCHEMA, output_dir=tmp_path, state_maps=[board_v2()])
    run = LocalHumanizeRun(game_survey(), SCHEMA, output_dir=tmp_path, state_maps=[board_v2()], fresh_state=True)
    assert play(run)["shared_state"]["board"]["plays"] == 1


def test_cli_state_option_reads_a_package_at_a_ref(tmp_path):
    from edsl.__main__ import app

    package = tmp_path / "board.ep"
    board_map().git.save(package, sync_coop=False)
    first = SharedStateMap.git.load(package, sync_coop=False).git.commit
    board_v2().git.save(package, message="add top", sync_coop=False)
    survey_path = tmp_path / "survey.json"
    survey_path.write_text(json.dumps(game_survey().to_dict()))
    out = tmp_path / "out"

    runner = CliRunner()
    base = ["humanize", "serve-local", str(survey_path), "--schema", _schema_file(tmp_path), "--output", str(out)]
    result = runner.invoke(app, base + ["--state", f"{package}@{first}", "--export-results"])
    assert json.loads(result.output)["error"]["code"] == "NO_RESPONSES"  # loaded fine; nobody played yet
    result = runner.invoke(app, base + ["--state", str(package), "--export-results"])
    assert "another definition" in json.loads(result.output)["error"]["message"]
    result = runner.invoke(app, base + ["--state", str(tmp_path / "missing.ep")])
    assert json.loads(result.output)["error"]["code"] == "FILE_NOT_FOUND"


@pytest.mark.skipif(os.name == "nt", reason="POSIX signals")
def test_background_server_stops_on_interrupt(tmp_path, monkeypatch):
    """A script's background job inherits an ignored SIGINT."""
    from types import SimpleNamespace

    from edsl.__main__ import app

    survey_path = tmp_path / "survey.json"
    survey_path.write_text(json.dumps(Survey([QuestionFreeText(question_name="q", question_text="Q?")]).to_dict()))
    stopped = []
    monkeypatch.setattr("edsl.humanize_local.server.serve", lambda *_args, **_kwargs: SimpleNamespace(
        url="http://127.0.0.1/", shutdown=lambda: stopped.append(True)))

    def interrupt(_seconds):
        os.kill(os.getpid(), signal.SIGINT)
        raise AssertionError("SIGINT was ignored")

    monkeypatch.setattr(time, "sleep", interrupt)
    previous = {s: signal.getsignal(s) for s in (signal.SIGINT, signal.SIGTERM)}
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        result = CliRunner().invoke(app, ["humanize", "serve-local", str(survey_path), "--no-browser",
                                          "--output", str(tmp_path / "out")])
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)
    assert result.exception is None, result.output
    assert stopped and '"stopped": true' in result.output


# ---- settings the pinned renderer can't show -------------------------------------------


def layout_survey():
    ends = {"speed": {"1": "Slow", "3": "Fast"}}
    matrix = {"question_text": "Rate it.", "question_items": ["speed"], "question_options": ["1", "2", "3"]}
    return Survey([
        QuestionMatrix(question_name="scale", cell_labels=ends, **matrix),
        QuestionMatrix(question_name="cards", item_labels={"speed": "Speed"}, **matrix),
        QuestionMatrix(question_name="grid", **matrix),
        QuestionNumerical(question_name="age", question_text="Age?", min_value=0, max_value=100),
        QuestionMultipleChoice(question_name="color", question_text="Color?", question_options=["Red", "Blue"]),
        QuestionFreeText(question_name="why", question_text="Why?"),
    ])


LAYOUT_SCHEMA = {"questions": {
    "scale": {"format": {"type": "bipolar"}},
    "cards": {"format": {"type": "drag_and_drop", "one_by_one": True}},
    "grid": {"format": {"type": "table"}},
    "age": {"format": {"type": "slider", "min": 0, "max": 100, "step": 1}},
    "color": {"format": {"type": "dropdown"}},
    "why": {"optional": True},
}}


def test_says_which_settings_the_page_cannot_show(tmp_path):
    run = LocalHumanizeRun(layout_survey(), LAYOUT_SCHEMA, output_dir=tmp_path)
    notes = run.not_shown()
    assert [note.split(":")[0] for note in notes] == ["scale", "cards", "age", "color"]
    assert "the 'bipolar' format (the page shows 'table'), cell_labels." in notes[0]
    assert "the 'drag_and_drop' format (the page shows 'table'), item_labels." in notes[1]
    assert "the 'slider' format (the page shows 'input')." in notes[2]
    assert "the 'dropdown' format (the page shows 'radio')." in notes[3]
    # Each page carries its own note, and follows an edited schema.
    page = run.start()
    assert page["not_shown"] == notes[:1]
    run.reload_schema({})
    assert "bipolar" not in run.page(page["response_uuid"])["not_shown"][0]


def test_says_it_cannot_show_human_verification(tmp_path):
    survey = Survey([
        SurveyMessage(question_name="hello", question_text="Hello."),
        SurveyMessage(question_name="verify", question_text="Please verify."),
    ])
    schema = {"questions": {"verify": {"human_verification": "turnstile"}}}
    notes = LocalHumanizeRun(survey, schema, output_dir=tmp_path).not_shown()
    assert len(notes) == 1
    assert notes[0].startswith("verify: serve-local can't show the human verification check.")


def test_cli_warns_about_settings_the_page_cannot_show(tmp_path, monkeypatch):
    from edsl.__main__ import app
    from edsl.humanize_local import server

    class Stopped:
        url = "http://127.0.0.1/"

        def shutdown(self):
            pass

    monkeypatch.setattr(server, "serve", lambda *args, **options: Stopped())
    monkeypatch.setattr(time, "sleep", lambda seconds: (_ for _ in ()).throw(KeyboardInterrupt))
    survey_path, schema_path = tmp_path / "survey.json", tmp_path / "humanize.json"
    survey_path.write_text(json.dumps(layout_survey().to_dict()))
    schema_path.write_text(json.dumps(LAYOUT_SCHEMA))
    base = ["humanize", "serve-local", str(survey_path), "--schema", str(schema_path), "--no-browser"]
    started, _ = json.JSONDecoder().raw_decode(CliRunner().invoke(app, base).output)
    assert len(started["warnings"]) == 4 and "'bipolar'" in started["warnings"][0]


# ---- watching files, resuming, drawer --------------------------------------------------


def test_watcher_reloads_schema_and_flags_survey_changes(tmp_path):
    import os
    from edsl.humanize_local.server import Watcher

    schema_path = tmp_path / "humanize.json"
    schema_path.write_text(json.dumps(SCHEMA))
    survey_path = tmp_path / "survey.json"
    survey_path.write_text("{}")
    run = LocalHumanizeRun(game_survey(), SCHEMA, output_dir=tmp_path / "out")
    watcher = Watcher(run, survey=survey_path, schema=schema_path,
                      load_schema=lambda: json.loads(schema_path.read_text()))
    assert watcher.check() == {"version": 0, "changed": []}

    def touch(path, text):
        path.write_text(text)
        stamp = time.time() + watcher.version + 5
        os.utime(path, (stamp, stamp))

    edited = json.loads(json.dumps(SCHEMA))
    edited["questions"]["game"]["javascript"]["hooks"]["question.ready"] = "ep.log('v2');"
    touch(schema_path, json.dumps(edited))
    result = watcher.check()
    assert result["version"] == 1 and result["changed"][-1]["reloaded"] is True
    assert run.hooks("game") == {"question.ready": "ep.log('v2');"}

    touch(schema_path, json.dumps({"questions": {"nope": {"optional": True}}}))
    assert "Kept the previous schema" in watcher.check()["changed"][-1]["error"]
    assert run.hooks("game") == {"question.ready": "ep.log('v2');"}

    touch(survey_path, "{ }")
    assert "Restart serve-local" in watcher.check()["changed"][-1]["error"]

    # Two files changed at once: the page shows as many notes as the version grew.
    before = watcher.version
    touch(schema_path, json.dumps({"questions": {"nope": {"optional": True}}}))
    touch(survey_path, "{  }")
    result = watcher.check()
    assert result["version"] == before + 2
    assert all(note["error"] for note in result["changed"][-2:])


def test_page_reports_payload_bytes_and_events_for_resuming(server):
    _, _, raw = request(server, server.prefix + "api", {"action": "start"})
    rid = json.loads(raw)["response_uuid"]
    request(server, server.prefix + "api", {"action": "log", "response_uuid": rid, "question_name": "game",
                                            "events": [{"event_name": "a", "payload": {"x": 1}}]})
    _, _, raw = request(server, server.prefix + "api", {"action": "page", "response_uuid": rid})
    page = json.loads(raw)
    assert (page["events"], page["payload_bytes"]) == (1, len('{"x":1}'))  # compact, as coopr counts
    _, _, raw = request(server, server.prefix + "api", {"action": "events", "response_uuid": rid})
    assert [e["event_name"] for e in json.loads(raw)["events"]] == ["a"]
    _, _, raw = request(server, server.prefix + "api", {"action": "version"})
    assert json.loads(raw) == {"version": 0, "changed": []}


def _browser_or_skip():
    channel = os.environ.get("EDSL_OFFLINE_BROWSER")
    if not channel:
        pytest.skip("Set EDSL_OFFLINE_BROWSER=chrome to run the installed browser.")
    return channel, pytest.importorskip("playwright.sync_api")


def test_browser_reload_resumes_and_script_edits_reload(tmp_path):
    channel, playwright = _browser_or_skip()
    from edsl.humanize_local.server import Watcher, serve

    script = tmp_path / "game.js"
    script.write_text("ep.log('v1');")
    run = LocalHumanizeRun(game_survey(), output_dir=tmp_path / "out",
                           script_files={"game": {"question.ready": script}})
    instance = serve(run, open_browser=False, watcher=Watcher(run, scripts=[script]))
    try:
        with playwright.sync_playwright() as p, p.chromium.launch(channel=channel) as browser:
            page = browser.new_page(viewport={"width": 800, "height": 900})
            page.set_default_timeout(10000)
            page.goto(instance.url)
            page.wait_for_selector('body[data-hooks-done="game"]')
            rid = page.get_attribute("body", "data-response-uuid")
            assert page.is_hidden("#dev")  # narrow window: drawer starts closed
            page.click("#dev-toggle")
            assert page.is_visible("#dev")

            page.reload()
            page.wait_for_selector('body[data-hooks-done="game"]')
            assert page.get_attribute("body", "data-response-uuid") == rid
            page.locator("#event-log", has_text="same respondent").wait_for()

            script.write_text("ep.log('v2');")
            page.locator("#event-log", has_text="script changed").wait_for()
            page.locator("#event-log", has_text="game · v2").wait_for()
            deadline = time.time() + 5  # events are sent in batches
            while len(run.events(rid)) < 3 and time.time() < deadline:
                time.sleep(0.1)
        assert [e["event_name"] for e in run.events(rid)] == ["v1", "v1", "v2"]
    finally:
        instance.shutdown()


def test_check_mode_reports_and_shares_state(tmp_path):
    _browser_or_skip()
    from edsl.__main__ import app

    survey_path = tmp_path / "survey.json"
    survey_path.write_text(json.dumps(game_survey().to_dict()))
    answers = tmp_path / "answers.json"
    answers.write_text(json.dumps({"player": ["Ada", "Bo"], "game": [5, 50]}))
    good = tmp_path / "good.js"
    good.write_text("ep.log('ready');")
    base = ["humanize", "serve-local", str(survey_path), "--optional", "comments", "--check"]

    result = CliRunner().invoke(app, base + ["--javascript", f"game:question.ready={good}", "--respondents", "2",
                                             "--answers", str(answers), "--output", str(tmp_path / "ok")])
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)["data"]
    assert data["ok"] and data["pages_checked"] == 6
    assert [s["name"] for s in data["shared_state"]["board"]["scores"]] == ["Ada", "Bo"]
    assert all(Path(p["screenshot"]).exists() for p in data["pages"])

    bad = tmp_path / "bad.js"
    bad.write_text("ep.log('big', 'x'.repeat(5000)); throw new Error('boom');")
    result = CliRunner().invoke(app, base + ["--javascript", f"game:question.ready={bad}", "--output", str(tmp_path / "bad")])
    assert result.exit_code != 0
    problems = json.loads(result.output)["data"]["pages"][0]["problems"]
    assert any("boom" in p for p in problems) and any("limit is 4000" in p for p in problems)


@pytest.mark.parametrize("question_type", ["multiple_choice", "dropdown"])
@pytest.mark.parametrize("use_code", [True, False])
def test_check_simulates_displayed_options(tmp_path, question_type, use_code):
    from edsl.humanize_local.check import _answer_for
    from edsl.questions.question_registry import get_question_class

    options = ["Red", "Green"]
    question = get_question_class(question_type)(
        question_name="pick", question_text="Pick", question_options=options, use_code=use_code)
    run = LocalHumanizeRun(Survey([question]), output_dir=tmp_path)
    rid = run.start()["response_uuid"]
    page = run.submit(rid, "pick", _answer_for(run, rid, "pick", 0, {}))
    answer = page["answers"]["pick"]
    assert set(answer if isinstance(answer, list) else [answer]) <= set(options)


def test_check_simulates_filled_in_options(tmp_path):
    from edsl.humanize_local.check import _answer_for

    survey = Survey([
        QuestionFreeText(question_name="player", question_text="Name?"),
        QuestionMultipleChoice(question_name="pick", question_text="Pick",
                               question_options=["{{ player.answer }}", "{{ player.answer }} again"]),
    ])
    run = LocalHumanizeRun(survey, output_dir=tmp_path)
    rid = run.start()["response_uuid"]
    run.submit(rid, "player", "Ada")
    page = run.submit(rid, "pick", _answer_for(run, rid, "pick", 0, {}))
    assert page["status"] == "completed" and page["answers"]["pick"] in ("Ada", "Ada again")


def test_check_simulates_budget_and_rank(tmp_path):
    from edsl import QuestionBudget, QuestionRank
    from edsl.humanize_local.check import _answer_for

    survey = Survey([
        QuestionBudget(question_name="spend", question_text="Split", question_options=["A", "B"], budget_sum=10),
        QuestionRank(question_name="words", question_text="Rank", question_options=["A", "B"], num_selections=2),
        QuestionRank(question_name="numbers", question_text="Rank", question_options=[10, 20], num_selections=2),
    ])
    run = LocalHumanizeRun(survey, output_dir=tmp_path)
    page = run.start()
    rid = page["response_uuid"]
    for name in survey.question_names:
        page = run.submit(rid, name, _answer_for(run, rid, name, 0, {}))
        assert "error" not in page, page
    assert sum(page["answers"]["spend"]) == 10
    assert sorted(page["answers"]["words"]) == ["A", "B"] and sorted(map(str, page["answers"]["numbers"])) == ["10", "20"]


def test_check_reports_hook_cleanup_errors(tmp_path):
    channel, _ = _browser_or_skip()
    from edsl.humanize_local.check import run_check
    from edsl.humanize_local.server import serve

    script = tmp_path / "game.js"
    script.write_text("ep.log('ready'); return () => { throw new Error('cleanup boom'); };")
    run = LocalHumanizeRun(game_survey(), output_dir=tmp_path / "out",
                           script_files={"game": {"question.ready": script}})
    instance = serve(run, open_browser=False)
    try:
        report = run_check(run, instance.url, answers={"game": 5}, settle=0.5, channel=channel)
    finally:
        instance.shutdown()
    assert [page["question"] for page in report["pages"]] == ["game", "player", "comments"]
    assert any("cleanup boom" in problem for problem in report["pages"][0]["problems"])
    assert report["pages_with_problems"] == 1


def test_browser_script_edits_keep_the_draft_answer(tmp_path):
    channel, playwright = _browser_or_skip()
    from edsl.humanize_local.server import Watcher, serve

    script = tmp_path / "name.js"
    script.write_text("ep.log('v1');")
    survey = Survey([QuestionFreeText(question_name="name", question_text="Name?")])
    run = LocalHumanizeRun(survey, output_dir=tmp_path / "out", script_files={"name": {"question.ready": script}})
    instance = serve(run, open_browser=False, watcher=Watcher(run, scripts=[script]))
    try:
        with playwright.sync_playwright() as p, p.chromium.launch(channel=channel) as browser:
            page = browser.new_page(viewport={"width": 1400, "height": 900})
            page.set_default_timeout(10000)
            page.goto(instance.url)
            page.locator("#event-log", has_text="v1").wait_for()
            page.fill("#respondent textarea", "Half an answer")
            page.wait_for_timeout(1200)  # the page has polled at least once
            script.write_text("ep.log('v2');")
            page.locator("#event-log", has_text="name · v2").wait_for()
            assert page.input_value("#respondent textarea") == "Half an answer"
    finally:
        instance.shutdown()


@pytest.mark.parametrize("leave", ["next", "close"])
def test_browser_reports_events_dropped_after_the_last_batch(tmp_path, leave):
    channel, playwright = _browser_or_skip()
    from edsl.humanize_local.server import serve

    script = tmp_path / "name.js"
    script.write_text("ep.log('ok'); window.logBig = () => ep.log('big', 'x'.repeat(5000));")
    survey = Survey([QuestionFreeText(question_name="name", question_text="Name?")])
    run = LocalHumanizeRun(survey, output_dir=tmp_path / "out", script_files={"name": {"question.ready": script}})
    instance = serve(run, open_browser=False)

    def wait_until(condition):
        deadline = time.monotonic() + 5
        while not condition() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert condition()

    try:
        with playwright.sync_playwright() as p, p.chromium.launch(channel=channel) as browser:
            page = browser.new_page(viewport={"width": 1400, "height": 900})
            page.set_default_timeout(10000)
            page.goto(instance.url)
            wait_until(lambda: len(run.events()) == 1)
            page.fill("#respondent textarea", "Ada")
            if leave == "next":
                page.evaluate("() => { window.logBig(); document.querySelector('.edsl-next-button').click(); }")
                wait_until(run.completed_records)
            else:
                page.evaluate("() => window.addEventListener('pagehide', window.logBig)")
                page.goto("about:blank")
            wait_until(lambda: run.events()[0]["session_state"] == "truncated")
    finally:
        instance.shutdown()


def test_compare_listens_before_opening_the_page(tmp_path):
    from edsl.humanize_local.compare import walk

    calls = []

    class Page:
        def on(self, event, handler):
            calls.append(event)

        def goto(self, url):
            calls.append("goto")

        def wait_for_selector(self, *args, **kwargs):
            raise TimeoutError

    assert walk(Page(), "http://x.test", game_survey(), {}, label="local", shots=tmp_path)["finished"] is False
    assert calls == ["console", "pageerror", "goto"]


def test_browser_compare_fills_dropdowns_and_displayed_options(tmp_path):
    channel, _ = _browser_or_skip()
    from edsl import QuestionDropdown
    from edsl.humanize_local.compare import compare
    from edsl.humanize_local.server import serve

    survey = Survey([
        QuestionDropdown(question_name="city", question_text="Where?", question_options=["Oslo", "Lima", "New Lima"]),
        QuestionMultipleChoice(question_name="again", question_text="Again?",
                               question_options=["Yes, {{ city.answer }}", "No, not {{ city.answer }}"]),
    ])
    runs = [LocalHumanizeRun(survey, output_dir=tmp_path / name) for name in ("here", "there")]
    servers = [serve(run, open_browser=False) for run in runs]
    try:
        report = compare(survey, servers[0].url, servers[1].url, answers={"city": "Lima"}, settle=0.3,
                         screenshots=tmp_path / "shots", channel=channel, run=runs[0])
    finally:
        for server in servers:
            server.shutdown()
    assert report["same"], report
    answers = [run.completed_records()[0]["answers"] for run in runs]
    assert answers[0] == answers[1] and "Lima" in str(answers[0]["city"]) and "Lima" in answers[0]["again"]


def test_compare_preview_url_and_answers():
    from edsl.humanize_local.compare import answers_for, preview_url

    assert preview_url("https://x.test/respond/human-surveys/abc?token=t&save_response=true") == \
        "https://x.test/respond/human-surveys/abc?token=t&save_response=false"
    given = answers_for(game_survey(), {"player": ["Ada", "Bo"], "game": 7})
    assert given["player"] == "Ada" and given["game"] == 7 and given["double"] is None


def test_compare_differences_separate_renderer_and_state_noise():
    from edsl.humanize_local.compare import _differences

    def page(**layout):
        base = {"container_class": "edsl-question-container", "width": 768, "height": 300, "elements": 4,
                "canvases": 0, "inputs": ["textarea"], "edsl_classes": ["edsl-question"],
                "elements_below_next": 0, "bottom_below_first_screen": False, "next_top": 400}
        return {"layout": {**base, **layout}, "events": [], "errors": []}

    diffs, minor = _differences(page(), page(elements=6))
    assert diffs == [] and "wrapper" in minor[0]
    diffs, _ = _differences(page(canvases=0, height=80), page(canvases=1, height=548))
    assert any("canvases" in d for d in diffs) and any("height" in d for d in diffs)
    diffs, minor = _differences(page(height=250), page(height=460, edsl_classes=["edsl-question", "edsl-table"]),
                                shows_state=True)
    assert diffs == [] and len(minor) == 2
    a, b = page(), page()
    a["events"] = [{"event_name": "ready", "payload_keys": ["x"]}]
    b["events"] = [{"event_name": "ready", "payload_keys": ["x", "y"]}]
    diffs, _ = _differences(a, b)
    assert "payload keys" in diffs[0]


def test_browser_compare_against_another_server(tmp_path):
    """Two local servers stand in for local and hosted: same script, then a different one."""
    _browser_or_skip()
    from edsl.humanize_local.compare import compare
    from edsl.humanize_local.server import serve

    def start(name, body):
        script = tmp_path / f"{name}.js"
        script.write_text(body)
        run = LocalHumanizeRun(game_survey(), output_dir=tmp_path / name,
                               script_files={"game": {"question.ready": script}})
        return run, serve(run, open_browser=False)

    draw = ("const c = document.createElement('canvas'); this.getQuestionContainer().appendChild(c);"
            "ep.log('ready', {w: 1});")
    run, here = start("here", draw)
    _, same = start("same", draw)
    _, other = start("other", "ep.log('ready', {w: 1, extra: 2});")
    answers = {"game": 5, "player": "Ada", "comments": "ok"}
    try:
        report = compare(run.survey, here.url, same.url, answers=answers, settle=0.5,
                         screenshots=tmp_path / "shots-same", reads_state=set(run.survey._state_reads))
        assert report["same"], report["pages"]
        assert report["path"]["local"] == ["game", "player", "comments"]
        game = report["pages"][0]
        assert [e["event_name"] for e in game["local"]["events"]] == ["ready"]
        assert game["local"]["layout"]["canvases"] == 1

        report = compare(run.survey, here.url, other.url, answers=answers, settle=0.5,
                         screenshots=tmp_path / "shots-other")
        assert not report["same"] and report["pages_differing"] == ["game"]
        diffs = report["pages"][0]["differences"]
        assert any("canvases: 1 local, 0 hosted" in d for d in diffs)
        assert any("payload keys" in d for d in diffs)
    finally:
        for server in (here, same, other):
            server.shutdown()


def test_session_state_follows_coopr(tmp_path):
    run = LocalHumanizeRun(game_survey(), output_dir=tmp_path)
    clean, lossy = run.start()["response_uuid"], run.start()["response_uuid"]
    run.log(clean, "game", [{"event_name": "ok", "payload": {}}])
    run.log(lossy, "game", [{"event_name": "ok", "payload": {}}], client_dropped=1)
    assert {e["session_state"] for e in run.events(clean)} == {"unknown"}  # not ended yet
    for rid in (clean, lossy):
        run.submit(rid, "game", 1); run.submit(rid, "player", "A"); run.submit(rid, "comments", "c")
    saved = {e["response_uuid"]: e["session_state"]
             for e in map(json.loads, run.events_path.read_text().splitlines())}
    assert saved == {clean: "complete", lossy: "truncated"}


def test_restart_ignores_old_submissions_and_hooks(tmp_path):
    channel, playwright = _browser_or_skip()
    from edsl.humanize_local.server import serve

    hook = tmp_path / "game.js"
    hook.write_text("window.firstHook = window.firstHook || ep; ep.log('ready');")
    run = LocalHumanizeRun(game_survey(), output_dir=tmp_path / "out",
                           script_files={"game": {"question.ready": hook}})
    instance = serve(run, open_browser=False)
    try:
        with playwright.sync_playwright() as p, p.chromium.launch(channel=channel) as browser:
            page = browser.new_page(viewport={"width": 1400, "height": 900})
            page.set_default_timeout(10000)
            page.goto(instance.url)
            page.wait_for_selector('body[data-hooks-done="game"]')
            first = page.get_attribute("body", "data-response-uuid")
            # Hold the old response after the server has accepted its answer.
            page.evaluate("""() => {
                const send = window.fetch;
                window.fetch = async (url, options) => {
                    const result = await send(url, options);
                    if (options?.body && JSON.parse(options.body).action === "submit") {
                        await new Promise(resolve => { window.release = resolve; });
                    }
                    return result;
                };
            }""")
            page.locator("#respondent input").first.fill("42")
            page.click(".edsl-next-button")
            page.wait_for_function("() => !!window.release")
            page.click("#restart")
            page.wait_for_function("""first => document.body.dataset.responseUuid !== first &&
                document.body.dataset.hooksDone === 'game'""", arg=first)
            second = page.get_attribute("body", "data-response-uuid")
            page.evaluate("() => { window.firstHook.log('late'); window.release(); }")
            page.wait_for_timeout(650)  # Includes the 400ms event flush.
            assert page.get_attribute("body", "data-response-uuid") == second
            assert [event["event_name"] for event in run.events(second)] == ["ready"]
    finally:
        instance.shutdown()


# Browsers deliver about 64 KB after a page closes, so each case leaves less than that.
@pytest.mark.parametrize("early, late, wait", [(30, 10, True), (12, 4, False)], ids=["sent", "queued"])
def test_browser_saves_events_logged_as_the_page_closes(tmp_path, early, late, wait):
    channel = os.environ.get("EDSL_OFFLINE_BROWSER")
    if not channel:
        pytest.skip("Set EDSL_OFFLINE_BROWSER=chrome to run the installed browser.")
    playwright = pytest.importorskip("playwright.sync_api")
    from edsl.humanize_local.server import serve

    script = tmp_path / "game.js"
    script.write_text(
        f"for (let i = 0; i < {early}; i++) ep.log('early', {{i, text: 'x'.repeat(3000)}});\n"
        "window.addEventListener('pagehide', () => {\n"
        f"  for (let i = 0; i < {late}; i++) ep.log('late', {{i, text: 'x'.repeat(3000)}});\n"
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

            def wait_for_events(count):
                deadline = time.monotonic() + 5
                while len(run.events()) < count and time.monotonic() < deadline:
                    time.sleep(0.05)

            if wait:
                wait_for_events(early)
                assert [e["payload"]["i"] for e in run.events()] == list(range(early))
            page.goto("about:blank")
            wait_for_events(early + late)
        events = run.events()
        assert sorted(e["payload"]["i"] for e in events if e["event_name"] == "early") == list(range(early))
        assert sorted(e["payload"]["i"] for e in events if e["event_name"] == "late") == list(range(late))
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
