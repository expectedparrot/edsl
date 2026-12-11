"""Routed survey migration and local Humanize page rehearsals."""
import csv
from pathlib import Path

from edsl import QuestionFreeText, QuestionMultipleChoice, Survey, SurveyMessage


HERE = Path(__file__).resolve().parent
INPUTS = {"qsf": ("intake.qsf",), "human": ("visit.ep", "web.json")}


def make_fixtures(directory):
    (directory / "intake.qsf").write_bytes((HERE / "fixtures/intake.qsf").read_bytes())
    visit = Survey([
        SurveyMessage(question_name="welcome", question_text="Welcome to the clinic."),
        QuestionMultipleChoice(question_name="visit", question_text="Did you visit?",
                               question_options=["Yes", "No"]),
        QuestionFreeText(question_name="feedback", question_text="What should we change?"),
        SurveyMessage(question_name="thanks", question_text="Thank you for your time."),
    ])
    visit.add_rule("visit", "{{ visit.answer }} == 'No'", "thanks")
    visit.add_question_group("welcome", "visit", "entry")
    visit.add_question_group("feedback", "feedback", "review")
    visit.add_question_group("thanks", "thanks", "closing")
    visit.git.save(directory / "visit.ep", sync_coop=False)
    (directory / "web.json").write_text('{"survey":{"presentation":"group"}}\n')


def correct(task, work, fixtures):
    if any((work / name).read_bytes() != (fixtures / name).read_bytes() for name in INPUTS[task]):
        return False
    if task == "human":
        with (work / "screens.csv").open(encoding="utf-8-sig", newline="") as stream:
            rows = csv.DictReader(stream)
            if rows.fieldnames != ["route", "page", "items"]:
                return False
            actual = sorted((r["route"], int(r["page"]), r["items"].split()) for r in rows)
        return actual == [
            ("nonvisitor", 1, ["welcome", "visit"]), ("nonvisitor", 2, ["thanks"]),
            ("visitor", 1, ["welcome", "visit"]), ("visitor", 2, ["feedback"]), ("visitor", 3, ["thanks"]),
        ]
    if task != "qsf":
        raise ValueError(f"Unknown task {task}")
    survey = Survey.load(str(work / "intake.ep"))
    if survey.question_names != ["participate", "feedback"]:
        return False
    first, follow = survey.questions
    if (first.question_type != "multiple_choice" or first.question_text != "Would you like to participate?"
            or list(first.question_options) != ["Continue", "Decline"]
            or follow.question_type != "free_text" or follow.question_text != "What could we do better?"):
        return False
    for answer in first.question_options:
        session = survey.start_session()
        if session.current_name != "participate":
            return False
        session.answer("participate", answer)
        session.forward()
        if answer == "Continue":
            if session.current_name != "feedback":
                return False
            session.answer("feedback", "Longer opening hours.")
            session.forward()
        if session.current_name is not None:
            return False
    return True
