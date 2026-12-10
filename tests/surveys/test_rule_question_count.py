"""The rule DAG must account for every question after editing and reopening."""
import pytest

from edsl import QuestionFreeText, Survey
from edsl.surveys.base import EndOfSurvey


def question(name):
    return QuestionFreeText(question_name=name, question_text=name)


def test_edit_count_and_stop_dependencies_survive_package(tmp_path):
    survey = Survey([question("start")])
    survey.add_stop_rule("start", "{{ start.answer }} == 'stop'")
    survey.add_question(question("last"))
    survey.add_question(question("middle"), index=1)
    assert survey.rule_collection.num_questions == 3
    assert survey.rule_collection.dag == {1: {0}, 2: {0}}
    path = tmp_path / "survey.ep"
    survey.git.save(path, sync_coop=False)
    reopened = Survey.git.load(path, sync_coop=False)
    assert reopened.to_dict()["rule_collection"]["num_questions"] == 3
    assert reopened.rule_collection.dag == {1: {0}, 2: {0}}
    assert reopened.next_question("start", {"start": "stop"}) == EndOfSurvey
    reopened.delete_question("middle")
    assert reopened.rule_collection.num_questions == 2
    assert reopened.rule_collection.dag == {1: {0}}


@pytest.mark.parametrize("stale", [None, 1, 99])
def test_legacy_count_normalized_without_changing_routes(stale):
    survey = Survey([question("a"), question("b"), question("c")])
    survey.add_stop_rule("a", "{{ a.answer }} == 'stop'")
    raw = survey.to_dict()
    raw["rule_collection"]["num_questions"] = stale
    loaded = Survey.from_dict(raw)
    assert loaded.rule_collection.num_questions == 3
    assert loaded.rule_collection.dag == {1: {0}, 2: {0}}
    assert loaded.to_dict()["rule_collection"]["rules"] == raw["rule_collection"]["rules"]


def test_empty_and_incremental_count():
    survey = Survey()
    assert survey.rule_collection.num_questions == 0
    survey.add_question(question("a"))
    assert survey.rule_collection.num_questions == 1
    survey.delete_question("a")
    assert survey.rule_collection.num_questions == 0
