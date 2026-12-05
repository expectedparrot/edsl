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


@pytest.mark.parametrize('enumeration', ['none', 'numeric_starts_with_0', 'numeric_starts_with_1', 'letters', 'letters_lower'])
def test_choice_labels_validate_with_all_enumerations(tmp_path, monkeypatch, enumeration):
    survey = Survey([QuestionMultipleChoice(question_name='color', question_text='Color?',
        question_options=['Red', 'Blue'], enumeration=enumeration)])
    result, mailbox, _ = make_request(tmp_path, monkeypatch, survey)
    assert result.exit_code == 0, result.output
    request = json.loads((mailbox/'pending.json').read_text())
    response = {'request_id': request['request_id'], 'answers': {
        'color': {'status': 'answered', 'value': 'Blue'}}}
    assert complete_request(mailbox, response)['answers'] == {'color': 'Blue'}


@pytest.mark.parametrize('plan', ['question_sampling', 'question_order', 'state_steps'])
def test_rejects_unsupported_saved_plans(tmp_path, monkeypatch, plan):
    survey = Survey([QuestionFreeText(question_name=n, question_text=n) for n in ['a', 'b']])
    if plan == 'question_sampling':
        survey.sample_questions(['a', 'b'], sample_size=1)
    elif plan == 'question_order':
        survey.randomize_question_order('block', ['a', 'b'])
    else:
        from edsl.examples.shared_state.shared_state_activity_poll import build_survey
        survey = build_survey('ask-rejection-test')
    result, mailbox, _ = make_request(tmp_path, monkeypatch, survey)
    assert result.exit_code == 5, result.output
    assert plan in json.loads(result.output)['error']['message']
    assert not (mailbox/'pending.json').exists()


@pytest.mark.parametrize('question_type', ['multiple_choice', 'checkbox'])
def test_rejects_probabilistic_questions_before_request(tmp_path, monkeypatch, question_type):
    from edsl import ProbabilisticResponse
    cls = QuestionMultipleChoice if question_type == 'multiple_choice' else QuestionCheckBox
    contract = ProbabilisticResponse() if question_type == 'multiple_choice' else ProbabilisticResponse(
        representation='inclusion_probabilities', joint_model='independent')
    survey = Survey([cls(question_name='choice', question_text='Choose',
                        question_options=['A', 'B'], probabilistic_response=contract)])
    result, mailbox, _ = make_request(tmp_path, monkeypatch, survey)
    assert result.exit_code == 5, result.output
    assert 'probabilistic_response' in json.loads(result.output)['error']['message']
    assert not (mailbox/'pending.json').exists()


def response_for(request, status='answered'):
    return {'request_id': request['request_id'], 'status': status, 'answers': {} if status == 'cancelled' else {
        'goal': {'status': 'answered', 'value': 'A, B'},
        'topics': {'status': 'answered', 'value': ['C']},
        'notes': {'status': 'skipped'}}}


@pytest.mark.parametrize('status', ['answered', 'cancelled'])
def test_exact_retry_preserves_receipt_and_newer_pending_request(tmp_path, monkeypatch, status):
    result, mailbox, path = make_request(tmp_path, monkeypatch)
    assert result.exit_code == 0, result.output
    request = json.loads((mailbox/'pending.json').read_text())
    response = response_for(request, status)
    first = complete_request(mailbox, response)
    receipt = (tmp_path/'answers.json').read_bytes()
    assert complete_request(mailbox, response) == first
    # New work must survive late redelivery of the earlier response.
    next_result = CliRunner().invoke(app, ['ask', str(path), '--output', str(tmp_path/'next.json')])
    assert next_result.exit_code == 0, next_result.output
    pending_bytes = (mailbox/'pending.json').read_bytes()
    assert complete_request(mailbox, response) == first
    assert (mailbox/'pending.json').read_bytes() == pending_bytes
    assert (tmp_path/'answers.json').read_bytes() == receipt
    conflicting = response_for(request, 'cancelled' if status == 'answered' else 'answered')
    with pytest.raises(ValueError, match='conflicts'):
        complete_request(mailbox, conflicting)
    assert (mailbox/'pending.json').read_bytes() == pending_bytes
    assert (tmp_path/'answers.json').read_bytes() == receipt


@pytest.mark.parametrize('failure_point', ['archive', 'clear_pending'])
def test_completion_recovers_after_interrupted_acknowledgement(tmp_path, monkeypatch, failure_point):
    import edsl.cli_commands.ask as ask_module
    result, mailbox, _ = make_request(tmp_path, monkeypatch)
    assert result.exit_code == 0, result.output
    request = json.loads((mailbox/'pending.json').read_text())
    response = response_for(request)
    with monkeypatch.context() as patch:
        if failure_point == 'archive':
            write = ask_module.write_json
            def fail_archive(path, data, **kwargs):
                if str(path).endswith('.completed.json'):
                    raise OSError('simulated interrupted archival')
                return write(path, data, **kwargs)
            patch.setattr(ask_module, 'write_json', fail_archive)
        else:
            unlink = Path.unlink
            def fail_unlink(path, *args, **kwargs):
                if path == mailbox/'pending.json':
                    raise OSError('simulated interruption before clearing pending')
                return unlink(path, *args, **kwargs)
            patch.setattr(Path, 'unlink', fail_unlink)
        with pytest.raises(OSError):
            complete_request(mailbox, response)
    assert (mailbox/'pending.json').exists()
    receipt_bytes = (tmp_path/'answers.json').read_bytes()
    complete_request(mailbox, response)
    assert (tmp_path/'answers.json').read_bytes() == receipt_bytes
    assert not (mailbox/'pending.json').exists()


@pytest.mark.parametrize('exclusive', [True, False])
def test_atomic_publication_and_private_permissions(tmp_path, monkeypatch, exclusive):
    import os
    import stat
    import edsl.cli_commands.ask as ask_module
    target = tmp_path/'receipt.json'
    if not exclusive:
        target.write_text('{"old": true}')
    dump = ask_module.json.dump
    observed = []
    def inspect_write(data, stream, **kwargs):
        observed.append(True)
        if os.name != 'nt':
            assert stat.S_IMODE(os.fstat(stream.fileno()).st_mode) == 0o600
        assert json.loads(target.read_text()) == {'old': True} if target.exists() else exclusive
        dump(data, stream, **kwargs)
        # Even fully buffered bytes must not become visible under the final name.
        assert json.loads(target.read_text()) == {'old': True} if target.exists() else exclusive
    monkeypatch.setattr(ask_module.json, 'dump', inspect_write)
    old_umask = os.umask(0o022)
    try:
        ask_module.write_json(target, {'new': 'private'}, exclusive=exclusive)
    finally:
        os.umask(old_umask)
    assert observed
    assert json.loads(target.read_text()) == {'new': 'private'}
    if os.name != 'nt':
        assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert list(tmp_path.glob('*.tmp')) == []


@pytest.mark.parametrize('existing', [True, False])
def test_failed_serialization_never_publishes_partial_json(tmp_path, existing):
    from edsl.cli_commands.ask import write_json
    target = tmp_path/'receipt.json'
    if existing:
        target.write_text('{"old": true}')
    with pytest.raises(TypeError):
        write_json(target, {'bad': object()})
    assert json.loads(target.read_text()) == {'old': True} if existing else not target.exists()
    assert not list(tmp_path.glob('*.tmp'))


def test_exclusive_publish_has_one_winner(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from edsl.cli_commands.ask import write_json
    barrier = Barrier(2)
    target = tmp_path/'pending.json'
    def publish(value):
        barrier.wait(timeout=5)
        try:
            write_json(target, {'value': value}, exclusive=True)
            return value
        except FileExistsError:
            return None
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(publish, ['one', 'two']))
    winners = [r for r in results if r is not None]
    assert len(winners) == 1
    assert json.loads(target.read_text()) == {'value': winners[0]}
    assert not list(tmp_path.glob('*.tmp'))


def test_concurrent_identical_completions_return_same_receipt(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    result, mailbox, _ = make_request(tmp_path, monkeypatch)
    assert result.exit_code == 0, result.output
    response = response_for(json.loads((mailbox/'pending.json').read_text()))
    barrier = Barrier(2)
    def complete():
        barrier.wait(timeout=5)
        return complete_request(mailbox, response)
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(complete) for _ in range(2)]
        receipts = [future.result(timeout=10) for future in futures]
    assert receipts[0] == receipts[1]
    assert not (mailbox/'pending.json').exists()
    assert len(list(mailbox.glob('*.completed.json'))) == 1


def test_second_request_preserves_pending_survey(tmp_path, monkeypatch):
    result, mailbox, path = make_request(tmp_path, monkeypatch)
    assert result.exit_code == 0, result.output
    pending_bytes = (mailbox/'pending.json').read_bytes()
    second = CliRunner().invoke(app, ['ask', str(path), '--output', str(tmp_path/'next.json')])
    assert second.exit_code == 2, second.output
    assert json.loads(second.output)['error']['code'] == 'USER_INPUT_PENDING'
    assert (mailbox/'pending.json').read_bytes() == pending_bytes
    assert not list(mailbox.glob('*.tmp'))


@pytest.mark.parametrize('failure', ['mkdir', 'write'])
def test_mailbox_io_failures_return_json_envelope(tmp_path, monkeypatch, failure):
    import edsl.cli_commands.ask as ask_module
    survey_path = tmp_path/'brief.ep'
    Survey([QuestionFreeText(question_name='notes', question_text='Notes?')]).git.save(survey_path)
    mailbox = tmp_path/'mailbox'
    monkeypatch.setenv('EP_USER_INPUT_DIR', str(mailbox))
    monkeypatch.setenv('EP_WORKSPACE_ROOT', str(tmp_path))
    if failure == 'mkdir':
        mailbox.write_text('not a directory')
    else:
        def fail_write(*args, **kwargs):
            raise PermissionError('mailbox is not writable')
        monkeypatch.setattr(ask_module, 'write_json', fail_write)
    result = CliRunner().invoke(app, ['ask', str(survey_path), '--output', str(tmp_path/'answers.json')])
    assert result.exit_code == 1, result.output
    envelope = json.loads(result.output)
    assert envelope['status'] == 'error'
    assert envelope['error']['code'] == 'USER_INPUT_IO_ERROR'
    assert envelope['error']['suggestion']


@pytest.mark.parametrize('source', ['file', 'json', 'stdin'])
def test_host_cli_round_trip_and_retry(tmp_path, monkeypatch, source):
    result, mailbox, _ = make_request(tmp_path, monkeypatch)
    assert result.exit_code == 0, result.output
    runner = CliRunner()
    pending = runner.invoke(app, ['user-input', 'pending'])
    assert pending.exit_code == 0, pending.output
    data = json.loads(pending.output)['data']
    assert data['state'] == 'awaiting_user'
    response = response_for(data['request'])
    response['answers']['notes'] = {'status': 'answered', 'value': 'Café\n東京'}
    raw = json.dumps(response, ensure_ascii=False)
    if source == 'file':
        path = tmp_path/'response.json'
        path.write_text(raw, encoding='utf-8')
        arguments = ['--file', str(path)]
    elif source == 'json':
        arguments = ['--json', raw]
    else:
        arguments = ['--file', '-']
    command = ['user-input', 'respond', *arguments]
    completed = runner.invoke(app, command, input=raw if source == 'stdin' else None)
    assert completed.exit_code == 0, completed.output
    receipt = json.loads(completed.output)['data']
    assert receipt['answers'] == {'goal': 'A, B', 'topics': ['C'], 'notes': 'Café\n東京'}
    assert json.loads((tmp_path/'answers.json').read_text(encoding='utf-8'))['answers'] == receipt['answers']
    retried = runner.invoke(app, command, input=raw if source == 'stdin' else None)
    assert retried.exit_code == 0, retried.output
    assert json.loads(retried.output)['data'] == receipt
    idle = runner.invoke(app, ['user-input', 'pending'])
    assert idle.exit_code == 0, idle.output
    assert json.loads(idle.output)['data'] == {'state': 'idle', 'request': None}


def test_host_cli_explicit_directory_cancel_and_conflict(tmp_path, monkeypatch):
    result, mailbox, _ = make_request(tmp_path, monkeypatch)
    assert result.exit_code == 0, result.output
    # An explicit directory must take precedence over the environment.
    monkeypatch.setenv('EP_USER_INPUT_DIR', str(tmp_path/'other-mailbox'))
    runner = CliRunner()
    pending = runner.invoke(app, ['user-input', 'pending', '--directory', str(mailbox)])
    assert pending.exit_code == 0, pending.output
    request = json.loads(pending.output)['data']['request']
    command = ['user-input', 'respond', '--directory', str(mailbox), '--json']
    cancelled = runner.invoke(app, [*command, json.dumps(response_for(request, 'cancelled'))])
    assert cancelled.exit_code == 0, cancelled.output
    assert json.loads(cancelled.output)['data']['status'] == 'cancelled'
    conflicting = runner.invoke(app, [*command, json.dumps(response_for(request))])
    assert conflicting.exit_code == 5, conflicting.output
    assert json.loads(conflicting.output)['error']['code'] == 'VALIDATION_ERROR'
    assert json.loads((tmp_path/'answers.json').read_text())['status'] == 'cancelled'


def test_host_cli_idle_and_unconfigured_mailbox(tmp_path, monkeypatch):
    monkeypatch.delenv('EP_USER_INPUT_DIR', raising=False)
    runner = CliRunner()
    absent = tmp_path/'absent'
    idle = runner.invoke(app, ['user-input', 'pending', '--directory', str(absent)])
    assert idle.exit_code == 0, idle.output
    assert json.loads(idle.output)['data'] == {'state': 'idle', 'request': None}
    assert not absent.exists()
    for command in [['user-input', 'pending'], ['user-input', 'respond', '--json', '{}']]:
        result = runner.invoke(app, command)
        assert result.exit_code == 2, result.output
        assert json.loads(result.output)['error']['code'] == 'USER_INPUT_UNAVAILABLE'


@pytest.mark.parametrize('arguments,code,exit_code', [
    ([], 'USAGE_ERROR', 2),
    (['--file', '-', '--json', '{}'], 'USAGE_ERROR', 2),
    (['--json', '{'], 'INVALID_JSON', 2),
    (['--json', '[]'], 'VALIDATION_ERROR', 5),
    (['--json', '{}'], 'VALIDATION_ERROR', 5),
    (['--file', 'absent-response.json'], 'FILE_NOT_FOUND', 3),
])
def test_host_cli_bad_input_preserves_pending(tmp_path, monkeypatch, arguments, code, exit_code):
    result, mailbox, _ = make_request(tmp_path, monkeypatch)
    assert result.exit_code == 0, result.output
    before = (mailbox/'pending.json').read_bytes()
    result = CliRunner().invoke(app, ['user-input', 'respond', *arguments])
    assert result.exit_code == exit_code, result.output
    assert json.loads(result.output)['error']['code'] == code
    assert (mailbox/'pending.json').read_bytes() == before
    assert not (tmp_path/'answers.json').exists()


@pytest.mark.parametrize('failure', ['io', 'busy', 'invalid_json', 'invalid_protocol'])
def test_host_cli_pending_errors_are_json(tmp_path, monkeypatch, failure):
    import edsl.cli_commands.ask as ask_module
    from filelock import Timeout
    mailbox = tmp_path/'mailbox'
    monkeypatch.setenv('EP_USER_INPUT_DIR', str(mailbox))
    if failure in ('io', 'busy'):
        def fail_read(directory):
            if failure == 'io':
                raise PermissionError('mailbox is not readable')
            raise Timeout('mailbox lock')
        monkeypatch.setattr(ask_module, 'read_pending', fail_read)
        code = 'USER_INPUT_IO_ERROR' if failure == 'io' else 'USER_INPUT_BUSY'
        exit_code = 1
    else:
        mailbox.mkdir()
        (mailbox/'pending.json').write_text('{' if failure == 'invalid_json' else '[]')
        code = 'INVALID_JSON' if failure == 'invalid_json' else 'VALIDATION_ERROR'
        exit_code = 2 if failure == 'invalid_json' else 5
    result = CliRunner().invoke(app, ['user-input', 'pending'])
    assert result.exit_code == exit_code, result.output
    assert json.loads(result.output)['error']['code'] == code


@pytest.mark.parametrize('failure', ['io', 'busy'])
def test_host_cli_completion_failures_leave_pending(tmp_path, monkeypatch, failure):
    import edsl.cli_commands.ask as ask_module
    from filelock import Timeout
    result, mailbox, _ = make_request(tmp_path, monkeypatch)
    assert result.exit_code == 0, result.output
    before = (mailbox/'pending.json').read_bytes()
    response = response_for(json.loads(before))
    if failure == 'io':
        def fail_write(*args, **kwargs):
            raise PermissionError('response output is not writable')
        monkeypatch.setattr(ask_module, 'write_json', fail_write)
    else:
        def fail_lock(*args, **kwargs):
            raise Timeout('mailbox lock')
        monkeypatch.setattr(ask_module, 'FileLock', fail_lock)
    result = CliRunner().invoke(app, ['user-input', 'respond', '--json', json.dumps(response)])
    assert result.exit_code == 1, result.output
    code = 'USER_INPUT_IO_ERROR' if failure == 'io' else 'USER_INPUT_BUSY'
    assert json.loads(result.output)['error']['code'] == code
    assert (mailbox/'pending.json').read_bytes() == before
    assert not (tmp_path/'answers.json').exists()
