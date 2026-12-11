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


def mismatch(task, work, fixtures):
    """Return the first failed acceptance check. Labels contain only evaluator-owned text."""
    for name in INPUTS[task]:
        path = work / name
        if not path.is_file():
            return f"input.{name}.missing"
        if path.read_bytes() != (fixtures / name).read_bytes():
            return f"input.{name}.modified"
    output = work / ("screens.csv" if task == "human" else "intake.ep")
    if not output.is_file():
        return f"output.{output.name}.missing"
    if task == "human":
        return _screen_mismatch(output)
    return _migration_mismatch(output)


def _screen_mismatch(output):
    pages = {"nonvisitor": [["welcome", "visit"], ["thanks"]],
             "visitor": [["welcome", "visit"], ["feedback"], ["thanks"]]}
    observed = {}
    with output.open(encoding="utf-8-sig", newline="") as stream:
        rows = csv.DictReader(stream)
        if rows.fieldnames != ["route", "page", "items"]:
            return "screens.headers"
        for row in rows:
            route = row["route"]
            if route not in pages:
                return "screens.unknown_route"
            try:
                page = int(row["page"])
            except (TypeError, ValueError):
                return f"screens.{route}.page_number"
            if not 1 <= page <= len(pages[route]):
                return f"screens.{route}.unexpected_page"
            if (route, page) in observed:
                return f"screens.{route}.page_{page}.duplicate"
            observed[route, page] = (row["items"] or "").split()
    for route, sequence in pages.items():
        for page, items in enumerate(sequence, start=1):
            if (route, page) not in observed:
                return f"screens.{route}.page_{page}.missing"
            if observed[route, page] != items:
                return f"screens.{route}.page_{page}.items"
    return ""


def _migration_mismatch(output):
    survey = Survey.load(str(output))
    if survey.question_names != ["participate", "feedback"]:
        return "survey.question_names_or_order"
    first, follow = survey.questions
    checks = [
        ("participate.type", first.question_type, "multiple_choice"),
        ("participate.text", first.question_text, "Would you like to participate?"),
        ("participate.options", getattr(first, "question_options", None), ["Continue", "Decline"]),
        ("feedback.type", follow.question_type, "free_text"),
        ("feedback.text", follow.question_text, "What could we do better?"),
    ]
    for field, actual, expected in checks:
        if actual != expected:
            return f"survey.{field}"
    for answer in first.question_options:
        session = survey.start_session()
        if session.current_name != "participate":
            return f"route.{answer}.expected_participate"
        session.answer("participate", answer)
        session.forward()
        if answer == "Continue":
            if session.current_name != "feedback":
                return "route.Continue.expected_feedback"
            session.answer("feedback", "Longer opening hours.")
            session.forward()
        if session.current_name is not None:
            return f"route.{answer}.expected_end"
    return ""


def correct(task, work, fixtures):
    return not mismatch(task, work, fixtures)
