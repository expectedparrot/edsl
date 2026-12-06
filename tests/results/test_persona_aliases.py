import pytest

from edsl import Agent, AgentList, Model, Persona, PersonaList, QuestionCompute, Results
from edsl.results.exceptions import ResultsColumnNotFoundError


def test_persona_survey_and_saved_result_selection(tmp_path):
    assert Persona is Agent
    assert PersonaList is AgentList
    panel = PersonaList([Persona(age=27), Persona(age=53)])
    question = QuestionCompute(question_name="reported_age", question_text="{{ persona.age }}")
    results = question.by(panel).by(Model("test")).run(
        disable_remote_inference=True, disable_remote_cache=True, stop_on_exception=True
    )
    path = tmp_path / "study.ep"
    results.git.save(path, sync_coop=False)

    for study in (results, Results.git.load(path)):
        selected = study.select(["persona.age", "answer.reported_age", "agent.age"])
        assert selected.keys() == ["persona.age", "answer.reported_age", "agent.age"]
        assert sorted(selected.to_list()) == [(27, 27, 27), (53, 53, 53)]
        assert study.select("persona.age").to_list() == study.select("agent.age").to_list()
        profile = study.select("agent.*")
        alias = study.select("persona.*")
        assert alias.keys() == [k.replace("agent.", "persona.", 1) for k in profile.keys()]
        assert alias.to_list() == profile.to_list()
        assert "agent.age" in study.columns and "persona.age" not in study.columns
        with pytest.raises(ResultsColumnNotFoundError, match=r"persona\.missing"):
            study.select("persona.missing")
