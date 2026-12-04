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
    guide = invoke(*shlex.split(command)[1:])["files"][0]["content"]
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
