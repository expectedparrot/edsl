"""Synthetic inputs and independent artifact checks for the CLI task catalog."""
import csv

from edsl import Agent, AgentList, Jobs, Model, ModelList, QuestionFreeText, Result, Results, Scenario, ScenarioList, Survey


PEOPLE = [("001", "Austin"), ("007", "Boston")]
SITES = [("North", "Check in, then wait."), ("South", "Go upstairs.")]
ANSWERS = [("c1", "Clear, thanks."), ("c2", 'The sign said "wait".'), ("c3", "No comment.")]
INPUTS = {
    "author": (), "model": (), "run": ("demo.ep",), "export": ("feedback.ep",),
    "build": ("field.ep", "panel.ep", "sites.ep"), "panel": ("roster.csv",), "scenario": ("sites.csv",),
}


def make_fixtures(directory):
    question = QuestionFreeText(question_name="comment", question_text="What stood out?")
    survey = Survey([question])
    field = Survey([QuestionFreeText(question_name="comment", question_text="Respond to {{ scenario.notice }}")])
    people = AgentList([Agent(name=name, traits={"city": city}) for name, city in PEOPLE])
    sites = ScenarioList([Scenario(site=site, notice=notice) for site, notice in SITES])
    rows = [Result(agent=Agent(), scenario=Scenario(case_id=key), model=Model("test"),
                   iteration=0, survey=survey, answer={"comment": answer}) for key, answer in ANSWERS]
    for name, obj in [("demo.ep", survey.by(Model("test", canned_response="Ready."))), ("field.ep", field), ("panel.ep", people), ("sites.ep", sites),
                      ("feedback.ep", Results(survey=survey, data=rows))]:
        obj.git.save(directory / name, sync_coop=False)
    for name, header, values in [("roster.csv", ("respondent_id", "city"), PEOPLE),
                                 ("sites.csv", ("site", "notice"), SITES)]:
        with (directory / name).open("w", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(header)
            writer.writerows(values)


def correct(task, work, fixtures):
    if any((work / name).read_bytes() != (fixtures / name).read_bytes() for name in INPUTS[task]):
        return False
    if task == "author":
        survey = Survey.load(str(work / "intake.ep"))
        if survey.question_names != ["channel", "detail"]:
            return False
        first, second = survey.questions
        return (first.question_type == "multiple_choice" and first.question_text == "How did you hear about us?"
                and list(first.question_options) == ["Friend", "Search", "Other"]
                and second.question_type == "free_text" and second.question_text == "What stood out?")
    if task == "run":
        results = Results.load(str(work / "rehearsal.ep"))
        return (results.survey == Jobs.load(str(fixtures / "demo.ep")).survey
                and sorted(row["iteration"] for row in results) == [0, 1, 2]
                and all(row.model.model == "test" and row.answer.get("comment") == "Ready." for row in results))
    if task == "export":
        with (work / "feedback.csv").open(encoding="utf-8-sig", newline="") as stream:
            rows = csv.reader(stream)
            return next(rows) == ["scenario.case_id", "answer.comment"] and sorted(map(tuple, rows)) == ANSWERS
    if task == "build":
        job = Jobs.load(str(work / "fieldwork.ep"))
        return (job.survey == Survey.load(str(fixtures / "field.ep"))
                and sorted((i.agent.name, i.agent.traits["city"], i.scenario["site"], i.scenario["notice"])
                           for i in job.interviews())
                == sorted((name, city, site, notice) for name, city in PEOPLE for site, notice in SITES))
    if task == "panel":
        return [(a.name, a.traits.get("city")) for a in AgentList.load(str(work / "panel.ep"))] == PEOPLE
    if task == "scenario":
        return [dict(s) for s in ScenarioList.load(str(work / "sites.ep"))] == [
            dict(site=site, notice=notice) for site, notice in SITES]
    if task == "model":
        return [(m._inference_service_, m.model) for m in ModelList.load(str(work / "models.ep"))] == [
            ("openai", "gpt-4o-mini"), ("anthropic", "claude-sonnet-4-5")]
    raise ValueError(f"Unknown task {task}")
