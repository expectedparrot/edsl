"""Exercise the adapter against the public CLI with scripted human form replies."""
import asyncio
import json
from pathlib import Path

from click.testing import CliRunner
import pytest

from edsl import Survey, QuestionMultipleChoice, QuestionCheckBox, QuestionFreeText
from edsl.__main__ import app
from edsl.harnesses.claude_code import adapter


@pytest.fixture
def bridge(tmp_path, monkeypatch):
    def cli(ep, cwd, args, **env):
        result = CliRunner().invoke(app, args, env=env)
        data = json.loads(result.output)
        if result.exit_code or data['status'] != 'ok':
            error = data['error']
            raise adapter.CLIError(error['code'], error['message'])
        return data

    monkeypatch.setattr(adapter, 'run_cli', cli)
    survey = Survey([
        QuestionMultipleChoice(question_name='goal', question_text='Goal?', question_options=['Bread, cakes', 'Service'], enumeration='letters'),
        QuestionCheckBox(question_name='topics', question_text='Topics?', question_options=['Bread, cakes', 'Service'], min_selections=2),
        QuestionFreeText(question_name='notes', question_text='Notes?'),
    ])
    survey.git.save(tmp_path/'survey.ep')
    root = tmp_path/'private'
    state = adapter.state_directory(root, 'session-1', tmp_path)
    cli('ep', tmp_path, ['ask', str(tmp_path/'survey.ep'), '--output', str(tmp_path/'answers.json')],
        EP_USER_INPUT_DIR=str(state/'mailbox'), EP_WORKSPACE_ROOT=str(tmp_path))
    return adapter.Adapter('ep', root), state, tmp_path, cli


def collect(bridge, replies, session='session-1'):
    service, state, work, _ = bridge
    calls = []
    answers = iter(replies)

    async def elicit(message, schema):
        calls.append((message, schema))
        return next(answers)

    result = asyncio.run(service.collect(session, str(work), elicit))
    return result, calls


def accepted(**content):
    return {'action': 'accept', 'content': content}


def test_real_cli_validates_labels_bounds_and_multiline(bridge):
    result, calls = collect(bridge, [accepted(answer='Bread, cakes'),
        accepted(answer=['Bread, cakes']),  # Invalid minimum; the form repeats.
        accepted(answer=['Bread, cakes', 'Service']), accepted(answer='café\nSecond line'),
        accepted(action='Submit answers')])
    assert 'hookSpecificOutput' in result
    assert calls[2][0].startswith(calls[1][0]) and 'Please provide a valid answer' in calls[2][0]
    assert calls[1][1]['properties']['answer']['type'] == 'array'
    receipt = json.loads((bridge[2]/'answers.json').read_text())
    assert receipt['answers'] == {'goal': 'Bread, cakes', 'topics': ['Bread, cakes', 'Service'], 'notes': 'café\nSecond line'}
    assert not (bridge[1]/'draft.json').exists()


@pytest.mark.parametrize('dismiss', ['cancel', 'decline'])
def test_dismissal_pauses_and_completed_drafts_resume(bridge, dismiss):
    result, _ = collect(bridge, [accepted(answer='Service'), {'action': dismiss}])
    assert result['continue'] is False
    assert not (bridge[2]/'answers.json').exists()
    bridge = (adapter.Adapter('ep', bridge[0].root), *bridge[1:])
    result, calls = collect(bridge, [accepted(navigation='Skip this question'), accepted(answer=''), accepted(action='Submit answers')])
    assert calls[0][0].startswith('Question 2/3')
    receipt = json.loads((bridge[2]/'answers.json').read_text())
    assert receipt['answers'] == {'goal': 'Service', 'notes': ''}
    assert receipt['skipped'] == ['topics']


def test_cancel_requires_confirmation(bridge):
    result, _ = collect(bridge, [accepted(navigation='Cancel survey'), accepted(action='Keep it pending')])
    assert result['continue'] is False
    assert not (bridge[2]/'answers.json').exists()
    result, _ = collect(bridge, [accepted(navigation='Cancel survey'), accepted(action='Cancel survey')])
    receipt = json.loads((bridge[2]/'answers.json').read_text())
    assert receipt['status'] == 'cancelled' and receipt['answers'] == {}


def test_lost_acknowledgement_retries_exact_submission_after_restart(bridge, monkeypatch):
    real_cli = bridge[3]
    lost = False

    def cli(ep, cwd, args, **env):
        nonlocal lost
        result = real_cli(ep, cwd, args, **env)
        if args[:2] == ['user-input', 'respond'] and not lost:
            lost = True
            raise adapter.CLIError('INVALID_CLI_OUTPUT', 'Lost acknowledgement')
        return result

    monkeypatch.setattr(adapter, 'run_cli', cli)
    result, _ = collect(bridge, [accepted(navigation='Cancel survey'), accepted(action='Cancel survey')])
    assert result['continue'] is False
    original = (bridge[2]/'answers.json').read_bytes()
    assert adapter.read(bridge[1]/'draft.json')['submission']['status'] == 'cancelled'
    bridge = (adapter.Adapter('ep', bridge[0].root), *bridge[1:])
    result, calls = collect(bridge, [])
    assert not calls and 'hookSpecificOutput' in result
    assert (bridge[2]/'answers.json').read_bytes() == original
    assert not (bridge[1]/'draft.json').exists()


def test_another_session_cannot_pick_up_the_request(bridge):
    result, calls = collect(bridge, [], session='session-2')
    assert result == {} and calls == []
    assert not (bridge[2]/'answers.json').exists()


def test_edit_answers_restarts_questionnaire(bridge):
    result, calls = collect(bridge, [accepted(answer='Service'), accepted(navigation='Skip this question'),
        accepted(answer='Old'), accepted(action='Edit answers'), accepted(answer='Bread, cakes'),
        accepted(navigation='Skip this question'), accepted(answer='New'), accepted(action='Submit answers')])
    receipt = json.loads((bridge[2]/'answers.json').read_text())
    assert receipt['answers']['notes'] == 'New'
    assert calls[4][0].startswith('Question 1/3')


def test_cli_failure_stops_turn_without_answering(bridge, monkeypatch):
    def broken(*args, **kwargs):
        raise OSError('No executable')
    monkeypatch.setattr(adapter, 'run_cli', broken)
    result, calls = collect(bridge, [])
    assert result['continue'] is False and calls == []
    assert not (bridge[2]/'answers.json').exists()


def test_directory_change_does_not_lose_pending_session(bridge):
    service, state, work, _ = bridge
    adapter.save(adapter.binding_path(service.root, 'session-1'), {'workspace_root': str(work)})
    other_directory = work/'subdirectory'
    other_directory.mkdir()
    seen = []

    async def elicit(message, schema):
        seen.append(message)
        return {'action': 'cancel'}

    result = asyncio.run(service.collect('session-1', str(other_directory), elicit))
    assert result['continue'] is False and seen[0].startswith('Question 1/3')
