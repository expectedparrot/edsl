import csv
import json
import shlex

from click.testing import CliRunner

from edsl import (
    Agent,
    Model,
    QuestionFreeText,
    QuestionInterview,
    Results,
    Scenario,
    Survey,
)
from edsl.__main__ import app
from edsl.results.result import Result


def test_inspected_recipe_exports_verbatim_respondent_turns(tmp_path):
    survey = Survey(
        [
            QuestionInterview(
                question_name="debrief",
                question_text="What changed?",
                interview_guide="Ask about experiences.",
            )
        ]
    )
    answers = [
        [
            {
                "role": "interviewer",
                "content": [{"type": "text", "text": "Opening question"}],
            },
            {
                "role": "respondent",
                "content": [
                    {"type": "text", "text": "First, a sign."},
                    {"type": "text", "text": "Then “sortie”."},
                ],
            },
            {
                "role": "interviewer",
                "content": [{"type": "text", "text": "Follow-up?"}],
            },
            {
                "role": "respondent",
                "content": [{"type": "text", "text": 'She said "yes".'}],
            },
        ],
        [],
        None,
        [{"role": "respondent", "content": [{"type": "text", "text": "Last reply."}]}],
    ]
    model = Model("test")

    def row(survey, id_, key, answer):
        return Result(
            agent=Agent(traits={"participant_id": id_}),
            scenario=Scenario(),
            model=model,
            iteration=0,
            survey=survey,
            answer={key: answer},
        )

    path = tmp_path / "interviews.ep"
    Results(
        survey=survey,
        data=[
            row(survey, id_, "debrief", answer)
            for id_, answer in zip(("007", "B", "C", "07"), answers)
        ],
    ).git.save(path, sync_coop=False)
    runner = CliRunner()

    def invoke(*args):
        result = runner.invoke(app, list(map(str, args)))
        assert result.exit_code == 0, result.output
        return json.loads(result.stdout)["data"]

    command = invoke("inspect", path)["commands"]["export_interview_quotes_guide"]
    guide = invoke(*shlex.split(command)[1:], "--json")["files"][0]["content"]
    query = guide.split("```sql\n", 1)[1].split("\n```", 1)[0]
    dest = tmp_path / "quotes.csv"
    assert (
        invoke("results", "sql", path, "--query", query, "--output", dest)["row_count"]
        == 3
    )
    with dest.open(newline="") as stream:
        assert list(csv.reader(stream)) == [
            ["Participant", "Turn", "Quote"],
            ["007", "2", "First, a sign.\nThen “sortie”."],
            ["007", "4", 'She said "yes".'],
            ["07", "1", "Last reply."],
        ]
    assert (
        "export_interview_quotes_guide"
        not in invoke("inspect", path, "--ref", "HEAD")["commands"]
    )
    ordinary = Survey(
        [QuestionFreeText(question_name="note", question_text="Any comments?")]
    )
    other = tmp_path / "ordinary.ep"
    Results(survey=ordinary, data=[row(ordinary, "007", "note", "Okay")]).git.save(
        other, sync_coop=False
    )
    assert "export_interview_quotes_guide" not in invoke("inspect", other)["commands"]


def test_native_turn_export(tmp_path):
    survey = Survey(
        [
            QuestionInterview(
                question_name=name,
                question_text="What happened?",
                interview_guide="Ask why.",
            )
            for name in ("warmup", "exit")
        ]
    )
    model = Model("test")

    def save(rows, path):
        records = [
            Result(
                agent=Agent(traits={"rider": rider}),
                model=model,
                scenario=Scenario(),
                survey=survey,
                iteration=i,
                answer={
                    "exit": turns,
                    "warmup": [{"role": "respondent", "text": "private warmup"}],
                },
            )
            for i, (rider, turns) in enumerate(rows)
        ]
        Results(survey=survey, data=records).git.save(path, sync_coop=False)

    turns = [
        {"role": "interviewer", "text": "What changed?"},
        {
            "role": "respondent",
            "content": [
                {"type": "text", "text": " First,“yes”."},
                {"type": "text", "text": "\nLast. "},
            ],
        },
    ]
    src, output = tmp_path / "pilot.ep", tmp_path / "quotes.csv"
    save([("007", turns), ("07", None), ("007", turns), ("03", [])], src)

    def invoke(path, *args, code=0):
        r = CliRunner().invoke(
            app,
            [
                "results",
                "interview-turns",
                str(path),
                "--id",
                "agent.rider",
                "-o",
                str(output),
                *args,
            ],
        )
        assert r.exit_code == code, r.output
        return json.loads(r.stdout)

    d = invoke(src, "--question", "exit", "--id-heading", "Rider")["data"]
    assert (
        d["turn_count"],
        d["contributing_participants"],
        d["total_participants"],
        d["result_rows"],
    ) == (2, 1, 3, 4)
    with output.open(newline="") as f:
        assert list(csv.reader(f)) == [
            ["Rider", "Turn", "Quote"],
            ["007", "2", " First,“yes”.\n\nLast. "],
            ["007", "2", " First,“yes”.\n\nLast. "],
        ]
    invoke(src, "--question", "exit", "--role", "interviewer")
    with output.open(newline="") as f:
        assert list(csv.reader(f)) == [
            ["Participant", "Turn", "Quote"],
            ["007", "1", "What changed?"],
            ["007", "1", "What changed?"],
        ]
    previous = output.read_bytes()
    bad = tmp_path / "bad.ep"
    save(
        [
            ("good", turns),
            (
                "bad",
                [{"role": "respondent", "content": [{"type": "text", "text": 42}]}],
            ),
        ],
        bad,
    )
    assert "row 2" in invoke(bad, "--question", "exit", code=5)["error"]["message"]
    assert output.read_bytes() == previous
    assert "exit" in invoke(src, "--question", "missing", code=5)["error"]["message"]
    assert output.read_bytes() == previous
    output.unlink()
    output.symlink_to(src)
    before = src.read_bytes()
    invoke(src, "--question", "exit", code=2)
    assert src.read_bytes() == before



def test_participant_counts_match_exported_numeric_identifiers(tmp_path):
    survey = Survey([QuestionInterview(question_name="debrief", question_text="Why?", interview_guide="Ask why.")])
    rows = [Result(agent=Agent(name=value), model=Model("test"), scenario=Scenario(), survey=survey,
                   iteration=i, answer={"debrief": [{"role": "respondent", "text": "Reply"}]})
            for i, value in enumerate([7, 7.0, "7", "007", 7.0])]
    source, target = tmp_path / "interviews.ep", tmp_path / "quotes.csv"
    Results(survey=survey, data=rows).git.save(source, sync_coop=False)
    result = CliRunner().invoke(app, ["results", "interview-turns", str(source), "--question", "debrief",
                                     "--id", "agent.agent_name", "-o", str(target)])
    assert result.exit_code == 0, result.output
    with target.open(newline="") as stream:
        identifiers = {row["Participant"] for row in csv.DictReader(stream)}
    assert identifiers == {"7", "7.0", "007"}
    data = json.loads(result.output)["data"]
    assert data["total_participants"] == data["contributing_participants"] == len(identifiers)
