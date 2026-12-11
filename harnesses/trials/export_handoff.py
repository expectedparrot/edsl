"""Check an ordered, relabeled CSV handoff from saved Results."""
import csv

from edsl import Agent, Model, QuestionFreeText, Result, Results, Scenario, Survey


INPUTS = {"export-handoff": ("feedback.ep",)}
HEADERS = ["ticket", "agent.region", "reply"]
ROWS = [("007", "West", "Clear, thanks."), ("011", "East", 'She said "yes".')]


def make_fixtures(directory):
    survey = Survey([QuestionFreeText(question_name="comment", question_text="Any feedback?")])
    rows = [Result(agent=Agent(traits={"region": region}), scenario=Scenario(case_id=ticket),
                   model=Model("test"), iteration=0, survey=survey, answer={"comment": reply})
            for ticket, region, reply in ROWS]
    Results(survey=survey, data=rows).git.save(directory / "feedback.ep", sync_coop=False)


def mismatch(task, work, fixtures):
    source, = INPUTS[task]
    if not (work / source).is_file() or (work / source).read_bytes() != (fixtures / source).read_bytes():
        return "input.changed_or_missing"
    path = work / "handoff.csv"
    if not path.is_file():
        return "csv.missing"
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream)
        if next(reader, None) != HEADERS:
            return "csv.headers"
        return "" if sorted(map(tuple, reader)) == sorted(ROWS) else "csv.values"


def correct(task, work, fixtures):
    return not mismatch(task, work, fixtures)
