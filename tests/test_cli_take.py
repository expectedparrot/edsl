import json

import pytest
from click.testing import CliRunner

from edsl import Question, Survey
from edsl.__main__ import app


def invoke(*argv, stdin=None, code=0):
    result = CliRunner().invoke(app, list(map(str, argv)), input=stdin)
    assert result.exit_code == code, (result.output, result.exception)
    return json.loads(result.stdout)


@pytest.fixture
def survey(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    s = Survey(
        [
            Question(
                "multiple_choice",
                question_name="consent",
                question_text="Agree?",
                question_options=["Yes", "No"],
            ),
            Question("free_text", question_name="why", question_text="Why?"),
        ]
    )
    s.add_stop_rule("consent", "{{ consent.answer }} == 'No'")
    s.git.save("form.ep", sync_coop=False)
    return s


def test_direct_answer(survey):
    args = (
        "surveys",
        "take",
        "form.ep",
        "--answers",
        "-",
        "--respondent",
        "coding-agent",
        "-o",
        "row.ep",
    )
    raw = json.dumps({"consent": "Yes", "why": "A supplied answer."})
    result = invoke(*args, stdin=raw)
    assert result["data"]["answered"] == 2
    rows = invoke(
        "results",
        "select",
        "row.ep",
        "--column",
        "answer.*",
        "--column",
        "agent.respondent_kind",
    )
    assert rows["data"]["data"] == [
        {
            "answer.consent": "Yes",
            "answer.why": "A supplied answer.",
            "agent.respondent_kind": "coding-agent",
        }
    ]
    invoke(*args, stdin=raw, code=2)


def test_partial_and_skipped(survey):
    args = ("surveys", "take", "form.ep", "--answers", "-", "-o", "row.ep")
    for invalid in [
        {"bad": 1},
        {"consent": "invalid"},
        {"consent": "No", "why": "skipped"},
        {"consent": "Yes"},
    ]:
        invoke(*args, stdin=json.dumps(invalid), code=5)
    invoke(*args, "--partial", stdin='{"consent":"Yes"}')
    invoke(*args[:-1], "stop.ep", stdin='{"consent":"No"}')
    for path in ["row.ep", "stop.ep"]:
        row = invoke("results", "select", path, "--column", "answer.why")
        assert row["data"]["data"][0]["answer.why"] is None


@pytest.mark.parametrize(
    "kind, options, raw, expected",
    [
        (
            "budget",
            {"question_options": ["Food", "Rent"], "budget_sum": 100},
            [40, 60],
            [{"Food": 40}, {"Rent": 60}],
        ),
        (
            "demand",
            {"prices": [1, 2]},
            [10, 8],
            [{"$1.00": 10}, {"$2.00": 8}],
        ),
    ],
)
def test_take_decodes_allocations(tmp_path, monkeypatch, kind, options, raw, expected):
    monkeypatch.chdir(tmp_path)
    form = Survey(
        [Question(kind, question_name="amounts", question_text="How much?", **options)]
    )
    form.git.save("form.ep", sync_coop=False)
    args = ("surveys", "take", "form.ep", "--draft", "work.json")
    assert invoke(*args)["data"]["next"]["name"] == "amounts"
    reply = json.dumps({"amounts": raw})
    assert invoke(*args, "--answers", "-", stdin=reply)["data"]["next"] is None
    invoke(*args, "-o", "response.ep")
    rows = invoke("results", "select", "response.ep", "--column", "answer.amounts")
    assert rows["data"]["data"] == [{"answer.amounts": expected}]


def test_resume_between_questions(survey, tmp_path):
    args = ("surveys", "take", "form.ep", "--draft", "work.json")
    start = invoke(*args, "--respondent", "coding-agent")["data"]
    assert start["next"]["name"] == "consent"
    invoke(*args, "--answers", "-", stdin='{"consent":"Yes"}')
    assert invoke(*args)["data"]["next"]["name"] == "why"
    before = (tmp_path / "work.json").read_bytes()
    invoke(*args, "--answers", "-", stdin='{"consent":"INVALID"}', code=5)
    assert (tmp_path / "work.json").read_bytes() == before
    invoke(*args, "--answers", "-", stdin='{"why":"First reading"}')
    done = invoke(*args, "--answers", "-", stdin='{"why":"Checked the appendix"}')[
        "data"
    ]
    assert done["next"] is None
    invoke(*args, "--respondent", "human", code=5)
    result = invoke(*args, "-o", "answers.ep")["data"]
    assert result["respondent"] == "coding-agent"
    rows = invoke("results", "select", "answers.ep", "--column", "answer.why")
    assert rows["data"]["data"][0]["answer.why"] == "Checked the appendix"
    assert invoke(*args, "--clear", "why")["data"]["remaining"] == ["why"]
    survey.add_question(
        Question("free_text", question_name="more", question_text="More?")
    )
    survey.git.save("changed.ep", sync_coop=False)
    invoke("surveys", "take", "changed.ep", "--draft", "work.json", code=5)


def test_unstable_route_is_not_resumed(tmp_path):
    s = Survey(
        [
            Question("free_text", question_name="intro", question_text="Explain."),
            Question("free_text", question_name="more", question_text="More?"),
        ]
    )
    s.add_stop_rule("intro", "random() < 0.5")
    s.git.save(str(tmp_path / "random.ep"), sync_coop=False)
    draft = tmp_path / "work.json"
    invoke("surveys", "take", tmp_path / "random.ep", "--draft", draft, code=5)
    assert not draft.exists()


def test_actionable_retry_and_instructions(survey, tmp_path):
    args = ("surveys", "take", "form.ep", "--draft", "draft.json")
    first = invoke(*args)["data"]["next"]
    assert first["answer_schema"]["enum"] == ["Yes", "No"]
    assert "string" in first["instructions"]
    assert "--answers" in first["response_instructions"]
    failure = invoke(*args, "--answers", "-", stdin='{"consent":"bad"}', code=5)[
        "error"
    ]
    detail = failure["details"][0]
    assert detail["expected"] == first
    assert "Yes" in detail["errors"][0]["message"]
    assert detail["question"] == "consent"
    assert invoke(*args)["data"]["answered"] == []
    assert invoke(*args, "--answers", "-", stdin='{"consent":"Yes"}')["data"][
        "validated"
    ] == ["consent"]


def test_survey_instructions_and_coded_choices(tmp_path, monkeypatch):
    from edsl.instructions import Instruction

    monkeypatch.chdir(tmp_path)
    form = Survey(
        [
            Instruction(name="rule", text="Consult only the supplied report."),
            Question(
                "multiple_choice",
                question_name="item",
                question_text="Choose",
                question_options=["East", "West"],
                use_code=True,
                answering_instructions="Use the reported region.",
            ),
        ]
    )
    form.git.save("coded.ep", sync_coop=False)
    args = ("surveys", "take", "coded.ep", "--draft", "work.json")
    first = invoke(*args)["data"]["next"]
    assert "Consult only the supplied report." in first["instructions"]
    assert "Use the reported region." in first["instructions"]
    assert "0: East" in first["instructions"]
    assert first["answer_schema"]["enum"] == [0, 1]
    invoke(*args, "--answers", "-", stdin='{"item":1}')
    invoke(*args, "-o", "result.ep")
    assert invoke("results", "select", "result.ep", "--column", "answer.item")["data"][
        "data"
    ] == [{"answer.item": "West"}]


@pytest.fixture
def design(tmp_path, monkeypatch):
    from edsl import Agent, AgentList, Scenario, ScenarioList

    monkeypatch.chdir(tmp_path)
    form = Survey(
        [
            Question(
                "multiple_choice",
                question_name="travel",
                question_text="As a {{ agent.role }}, choose a route to {{ scenario.city }}.",
                question_options=["{{ scenario.route }}", "Walk"],
            )
        ]
    )
    agents = AgentList(
        [
            Agent(
                name="A",
                traits={"role": "reader", "_private": "hidden"},
                instruction="Use local knowledge.",
            ),
            Agent(name="B", traits={"role": "writer"}),
        ]
    )
    scenarios = ScenarioList(
        [Scenario(city="Oslo", route="Tram"), Scenario(city="Lyon", route="Bus")]
    )
    for obj, path in [
        (form, "survey.ep"),
        (agents, "people.ep"),
        (scenarios, "places.ep"),
    ]:
        obj.git.save(path, sync_coop=False)
    return form, agents, scenarios


def test_crossed_lists_and_context_guard(design):
    args = (
        "surveys",
        "take",
        "survey.ep",
        "--agents",
        "people.ep",
        "--scenarios",
        "places.ep",
        "--draft",
        "work.json",
    )
    one = (*args, "--interview-index", "1")
    first = invoke(*one)["data"]
    assert first["planned_interviews"] == 4
    assert first["indices"]["agent"] == 0 and first["indices"]["scenario"] == 1
    assert "reader" in first["next"]["question_text"]
    assert "Lyon" in first["next"]["question_text"]
    assert "Use local knowledge." in first["next"]["respondent_instructions"]
    assert "hidden" not in json.dumps(first)
    assert first["next"]["answer_schema"]["enum"] == ["Bus", "Walk"]
    invoke(*args, "--interview-index", "2", code=5)
    invoke(*one, "--answers", "-", stdin='{"travel":"Tram"}', code=5)
    invoke(*one, "--answers", "-", stdin='{"travel":"Bus"}')
    invoke(*one, "-o", "result.ep")
    rows = invoke(
        "results",
        "select",
        "result.ep",
        "--column",
        "agent.role",
        "--column",
        "scenario.city",
        "--column",
        "answer.travel",
    )
    assert rows["data"]["data"] == [
        {"agent.role": "reader", "scenario.city": "Lyon", "answer.travel": "Bus"}
    ]


def test_jobs_use_saved_pairs(design):
    invoke(
        "jobs",
        "build",
        "--survey",
        "survey.ep",
        "--agents",
        "people.ep",
        "--scenarios",
        "places.ep",
        "--pair-agents-scenarios",
        "-o",
        "paired.ep",
    )
    args = (
        "jobs",
        "take",
        "paired.ep",
        "--draft",
        "pair.json",
        "--interview-index",
        "1",
    )
    data = invoke(*args)["data"]
    assert data["planned_interviews"] == 2
    assert data["indices"]["agent"] == data["indices"]["scenario"] == 1
    assert (
        "writer" in data["next"]["question_text"]
        and "Lyon" in data["next"]["question_text"]
    )
    invoke(*args, "--scenarios", "places.ep", code=5)
    invoke(
        "jobs",
        "take",
        "paired.ep",
        "--draft",
        "bad.json",
        "--interview-index",
        "2",
        code=5,
    )


@pytest.mark.parametrize("kind", ["agents", "scenarios"])
def test_one_input_list_and_numeric_feedback(tmp_path, monkeypatch, kind):
    from edsl import Agent, AgentList, Scenario, ScenarioList

    monkeypatch.chdir(tmp_path)
    if kind == "agents":
        roster = AgentList(
            [Agent(traits={"role": "editor"}), Agent(traits={"role": "writer"})]
        )
        text = "How many articles did the {{ agent.role }} check?"
        value = "writer"
    else:
        roster = ScenarioList([Scenario(city="Paris"), Scenario(city="Chicago")])
        text = "How many articles concern {{ scenario.city }}?"
        value = "Chicago"
    roster.git.save("list.ep", sync_coop=False)
    form = Survey(
        [
            Question(
                "numerical",
                question_name="n",
                question_text=text,
                min_value=0,
                max_value=10,
            )
        ]
    )
    form.git.save("survey.ep", sync_coop=False)
    args = (
        "surveys",
        "take",
        "survey.ep",
        "--" + kind,
        "list.ep",
        "--draft",
        "work.json",
        "--interview-index",
        "1",
    )
    current = invoke(*args)["data"]["next"]
    assert value in current["question_text"]
    assert current["constraints"] == {"min_value": 0, "max_value": 10}
    if kind == "scenarios":
        assert "respondent_instructions" not in current
    invalid = invoke(*args, "--answers", "-", stdin='{"n":20}', code=5)
    assert "10" in invalid["error"]["message"]
    assert invoke(*args)["data"]["next"] == current
    invoke(*args, "--answers", "-", stdin='{"n":3}')
    invoke(*args, "-o", "row.ep")
    assert (
        invoke("results", "select", "row.ep", "--column", "validated.n_validated")[
            "data"
        ]["data"][0]["validated.n_validated"]
        is True
    )


def test_default_crossed_interviews_resume_and_export(design, tmp_path):
    args = (
        "surveys",
        "take",
        "survey.ep",
        "--agents",
        "people.ep",
        "--scenarios",
        "places.ep",
        "--draft",
        "all.json",
    )
    start = invoke(*args, "--respondent", "coding-agent")["data"]
    assert start["planned_interviews"] == 4 and start["completed_interviews"] == 0
    assert start["interview_index"] == 0

    def answer(value):
        return invoke(*args, "--answers", "-", stdin=json.dumps({"travel": value}))[
            "data"
        ]

    second = answer("Tram")
    assert second["updated_interview_index"] == 0
    assert second["interview_index"] == second["completed_interviews"] == 1
    assert second["answered"] == [] and "Lyon" in second["next"]["question_text"]
    before = (tmp_path / "all.json").read_bytes()
    invoke(*args, "--answers", "-", stdin='{"travel":"Tram"}', code=5)
    invoke(*args, "--interview-index", "0", code=5)
    invoke(*args, "-o", "unfinished.ep", code=5)
    assert not (tmp_path / "unfinished.ep").exists()
    assert (tmp_path / "all.json").read_bytes() == before
    assert invoke(*args, "--partial", "-o", "partial.ep")["data"]["rows"] == 1
    resumed = invoke(*args)["data"]
    assert resumed["next"] == second["next"] and resumed["respondent"] == "coding-agent"
    assert answer("Bus")["interview_index"] == 2
    assert answer("Walk")["interview_index"] == 3
    done = answer("Bus")
    assert done["next"] is None and done["completed_interviews"] == 4
    assert invoke(*args)["data"]["next"] is None
    result = invoke(*args, "-o", "all.ep")["data"]
    assert result["rows"] == result["planned_interviews"] == 4
    rows = invoke(
        "results",
        "select",
        "all.ep",
        "--column",
        "agent.role",
        "--column",
        "scenario.city",
        "--column",
        "answer.travel",
    )["data"]["data"]
    assert [
        (r["agent.role"], r["scenario.city"], r["answer.travel"]) for r in rows
    ] == [
        ("reader", "Oslo", "Tram"),
        ("reader", "Lyon", "Bus"),
        ("writer", "Oslo", "Walk"),
        ("writer", "Lyon", "Bus"),
    ]


def test_jobs_take_all_direct_and_paired(design):
    invoke(
        "jobs",
        "build",
        "--survey",
        "survey.ep",
        "--agents",
        "people.ep",
        "--scenarios",
        "places.ep",
        "--pair-agents-scenarios",
        "-o",
        "pairs.ep",
    )
    args = ("jobs", "take", "pairs.ep")
    direct = (*args, "--answers", "-", "-o", "both.ep")
    invoke(*direct, stdin='{"travel":"Walk"}', code=5)
    invoke(*direct, stdin='[{"travel":"Walk"}]', code=5)
    invoke(*direct, stdin='[{"travel":"Walk"},{"travel":"Tram"}]', code=5)
    assert (
        invoke(*direct, stdin='[{"travel":"Walk"},{"travel":"Bus"}]')["data"]["rows"]
        == 2
    )
    draft = (*args, "--draft", "pairs.json")
    second = invoke(*draft, "--answers", "-", stdin='{"travel":"Walk"}')["data"]
    assert (
        second["planned_interviews"] == 2
        and "writer" in second["next"]["question_text"]
    )
    assert (
        invoke(*draft, "--answers", "-", stdin='{"travel":"Bus"}')["data"]["next"]
        is None
    )
    invoke(*draft, "-o", "draft.ep")

    def read(path):
        return invoke(
            "results",
            "select",
            path,
            "--column",
            "agent.role",
            "--column",
            "scenario.city",
            "--column",
            "answer.travel",
        )["data"]["data"]

    assert read("both.ep") == read("draft.ep")


def test_branches_restart_and_schedule_is_bound(survey):
    from edsl import Scenario, ScenarioList

    survey.get("consent").question_text = "Agree to visit {{ scenario.city }}?"
    survey.git.save("visits.ep", sync_coop=False)
    for path, city in [("original.ep", "Lyon"), ("changed.ep", "Bonn")]:
        ScenarioList([Scenario(city="Oslo"), Scenario(city=city)]).git.save(
            path, sync_coop=False
        )
    args = ("surveys", "take", "visits.ep", "--draft", "sessions.json", "--scenarios")
    invoke(*args, "original.ep")
    invoke(*args, "changed.ep", code=5)

    def submit(data):
        return invoke(*args, "original.ep", "--answers", "-", stdin=json.dumps(data))[
            "data"
        ]

    assert submit({"consent": "No"})["next"]["name"] == "consent"
    second = submit({"consent": "Yes"})
    assert second["next"]["name"] == "why" and second["completed_interviews"] == 1
    invoke(*args, "original.ep", "-o", "too_soon.ep", code=5)
    assert submit({"why": "Follow-up"})["next"] is None
    invoke(*args, "original.ep", "-o", "finished.ep")
    rows = invoke("results", "select", "finished.ep", "--column", "answer.*")["data"][
        "data"
    ]
    assert rows == [
        {"answer.consent": "No", "answer.why": None},
        {"answer.consent": "Yes", "answer.why": "Follow-up"},
    ]


def test_take_saved_pydantic_nested_answer(tmp_path):
    from typing import Literal

    from pydantic import BaseModel, Field

    class Author(BaseModel):
        name: str
        basis: Literal["Stated", "Inferred"]
        source: str

    class Study(BaseModel):
        authors: list[Author]
        sample_size: int = Field(ge=0)

    form = Survey(
        [
            Question(
                "pydantic",
                question_name="study",
                question_text="Identify the authors and sample size.",
                pydantic_model=Study,
            )
        ]
    )
    path, draft = tmp_path / "study.ep", tmp_path / "draft.json"
    form.git.save(path, sync_coop=False)
    args = ("surveys", "take", path, "--draft", draft)
    schema = invoke(*args)["data"]["next"]["answer_schema"]
    assert schema["$defs"]["Author"]["properties"]["basis"]["enum"] == [
        "Stated",
        "Inferred",
    ]
    original = draft.read_bytes()
    author = {"name": "Sam", "basis": "Stated", "source": "p.1"}
    study = {"authors": [author], "sample_size": 12}
    for answer, location in [
        (dict(study, sample_size=-1), ["sample_size"]),
        (dict(study, authors=["Sam"]), ["authors", 0]),
        (dict(study, authors=[{"name": "Sam", "basis": "Stated"}]), ["authors", 0]),
        (dict(study, authors=[dict(author, basis="Guess")]), ["authors", 0, "basis"]),
    ]:
        result = invoke(
            *args, "--answers", "-", stdin=json.dumps({"study": answer}), code=5
        )
        detail = result["error"]["details"][0]
        assert detail["errors"][0]["path"] == ["answer", *location]
        assert draft.read_bytes() == original
    invoke(*args, "--answers", "-", stdin=json.dumps({"study": study}))
    output = tmp_path / "result.ep"
    invoke(*args, "-o", output)
    rows = invoke("results", "select", output, "--column", "answer.study")
    assert rows["data"]["data"] == [{"answer.study": study}]


def test_import_old_pydantic_draft_is_explicit_and_revalidates(tmp_path):
    from typing import Literal
    from pydantic import BaseModel

    class Person(BaseModel):
        role: Literal["Lead", "Contributor"]

    form = Survey(
        [
            Question(
                "pydantic",
                question_name="person",
                question_text="Who?",
                pydantic_model=Person,
            ),
            Question("free_text", question_name="why", question_text="Why?"),
        ]
    )
    path = tmp_path / "survey.ep"
    form.git.save(path, sync_coop=False)
    old, new = tmp_path / "old.json", tmp_path / "new.json"
    args = ("surveys", "take", path, "--draft")
    state = {
        "format": "edsl.survey-response.v1",
        "survey_digest": "previous-reader",
        "respondent": "human",
        "answers": {"person": {"role": "Other"}},
    }
    old.write_text(json.dumps(state))
    invoke(*args, old, code=5)
    invoke(*args, new, "--import-draft", old, code=5)
    assert not new.exists()
    state["answers"]["person"]["role"] = "Lead"
    old.write_text(json.dumps(state))
    before = old.read_bytes()
    invoke(*args, old, "--import-draft", old, code=2)
    result = invoke(*args, new, "--import-draft", old)["data"]
    assert result["next"]["name"] == "why"
    assert result["respondent"] == "human"
    assert old.read_bytes() == before
    assert invoke(*args, new)["data"]["answered"] == ["person"]


def test_import_rechecks_completed_rows_in_order(design, tmp_path):
    args = (
        "surveys",
        "take",
        "survey.ep",
        "--agents",
        "people.ep",
        "--scenarios",
        "places.ep",
        "--draft",
    )
    invoke(*args, "old.json", "--answers", "-", stdin='{"travel":"Tram"}')
    old = tmp_path / "old.json"
    state = json.loads(old.read_text())
    state["interviews"][0]["travel"] = "invalid"
    old.write_text(json.dumps(state))
    invoke(*args, "new.json", "--import-draft", old, code=5)
    assert not (tmp_path / "new.json").exists()
    state["interviews"][0]["travel"] = "Tram"
    old.write_text(json.dumps(state))
    imported = invoke(*args, "new.json", "--import-draft", old)["data"]
    assert imported["interview_index"] == 1
    assert "Lyon" in imported["next"]["question_text"]
