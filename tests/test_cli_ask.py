import json
from pathlib import Path

from click.testing import CliRunner
import pytest

from edsl import Survey, QuestionFreeText, QuestionMultipleChoice, QuestionCheckBox
from edsl.__main__ import app
from edsl.cli_commands.ask import complete_request


def make_request(tmp_path, monkeypatch, survey=None):
    mailbox = tmp_path / 'mailbox'
    monkeypatch.setenv('EP_USER_INPUT_DIR', str(mailbox))
    monkeypatch.setenv('EP_WORKSPACE_ROOT', str(tmp_path))
    survey = survey or Survey([
        QuestionMultipleChoice(question_name='goal', question_text='Choose', question_options=['A, B', 'C']),
        QuestionCheckBox(question_name='topics', question_text='Choose', question_options=['A, B', 'C']),
        QuestionFreeText(question_name='notes', question_text='Notes?'),
    ])
    path = tmp_path / 'brief.ep'
    survey.git.save(path)
    result = CliRunner().invoke(app, ['ask', str(path), '--output', str(tmp_path/'answers.json')])
    return result, mailbox, path


def test_survey_snapshot_typed_answers_and_skips(tmp_path, monkeypatch):
    result, mailbox, path = make_request(tmp_path, monkeypatch)
    assert result.exit_code == 0, result.output
    request = json.loads((mailbox/'pending.json').read_text())
    assert request['survey']['edsl_class_name'] == 'Survey'
    path.write_bytes(b'changed after asking')
    receipt = complete_request(mailbox, {'request_id': request['request_id'], 'answers': {
        'goal': {'status': 'answered', 'value': 'A, B'},
        'topics': {'status': 'answered', 'value': ['A, B', 'C']},
        'notes': {'status': 'skipped'},
    }})
    assert receipt['answers']['topics'] == ['A, B', 'C']
    assert receipt['skipped'] == ['notes']
    saved = json.loads((tmp_path/'answers.json').read_text())
    assert saved['survey_sha256'] == request['survey_sha256']
    assert not (mailbox/'pending.json').exists()


def test_stale_and_invalid_answers_leave_request_pending(tmp_path, monkeypatch):
    result, mailbox, _ = make_request(tmp_path, monkeypatch)
    assert result.exit_code == 0, result.output
    request = json.loads((mailbox/'pending.json').read_text())
    for response in [{'request_id': 'stale', 'status': 'cancelled'},
                     {'request_id': request['request_id'], 'answers': {}},
                     {'request_id': request['request_id'], 'answers': {
                         'goal': {'status': 'answered', 'value': 'not an option'},
                         'topics': {'status': 'skipped'}, 'notes': {'status': 'skipped'}}}]:
        with pytest.raises(ValueError):
            complete_request(mailbox, response)
        assert (mailbox/'pending.json').exists()
        assert not (tmp_path/'answers.json').exists()


def test_cancel_has_distinct_receipt(tmp_path, monkeypatch):
    result, mailbox, _ = make_request(tmp_path, monkeypatch)
    assert result.exit_code == 0, result.output
    request = json.loads((mailbox/'pending.json').read_text())
    receipt = complete_request(mailbox, {'request_id': request['request_id'], 'status': 'cancelled'})
    assert receipt['status'] == 'cancelled' and receipt['answers'] == {}


def test_rejects_routing_and_no_host(tmp_path, monkeypatch):
    survey = Survey([QuestionFreeText(question_name='a', question_text='A?'),
                     QuestionFreeText(question_name='b', question_text='B?')])
    survey.add_stop_rule('a', "a == 'stop'")
    result, mailbox, path = make_request(tmp_path, monkeypatch, survey)
    assert result.exit_code == 5, result.output
    assert not (mailbox/'pending.json').exists()
    monkeypatch.delenv('EP_USER_INPUT_DIR')
    result = CliRunner().invoke(app, ['ask', str(path), '--output', str(tmp_path/'answers.json')])
    assert result.exit_code == 2
    assert json.loads(result.output)['error']['code'] == 'USER_INPUT_UNAVAILABLE'


def test_accepts_incrementally_created_survey(tmp_path, monkeypatch):
    survey = Survey([QuestionFreeText(question_name='a', question_text='A?')])
    survey.add_question(QuestionFreeText(question_name='b', question_text='B?'))
    result, mailbox, _ = make_request(tmp_path, monkeypatch, survey)
    assert result.exit_code == 0, result.output
    assert len(json.loads((mailbox/'pending.json').read_text())['survey']['questions']) == 2


def test_enforces_selection_bounds_and_preserves_multiline_text(tmp_path, monkeypatch):
    survey = Survey([
        QuestionCheckBox(question_name='topics', question_text='Topics?', question_options=['A', 'B'], min_selections=2),
        QuestionFreeText(question_name='notes', question_text='Notes?')])
    result, mailbox, _ = make_request(tmp_path, monkeypatch, survey)
    assert result.exit_code == 0, result.output
    request = json.loads((mailbox/'pending.json').read_text())
    response = {'request_id': request['request_id'], 'answers': {
        'topics': {'status': 'answered', 'value': ['A']},
        'notes': {'status': 'answered', 'value': 'First line\nQ: literal text\nA: still the same answer'}}}
    with pytest.raises(ValueError, match='constraints'):
        complete_request(mailbox, response)
    response['answers']['topics']['value'] = ['A', 'B']
    receipt = complete_request(mailbox, response)
    assert receipt['answers']['notes'] == response['answers']['notes']['value']
