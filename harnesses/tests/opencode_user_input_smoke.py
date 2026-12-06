"""Real OpenCode TUI + local model stub. No external model calls.

Requires pexpect, pyte, and EDSL dependencies. Pass --opencode /path/to/opencode.
"""
import argparse
import http.server
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import threading
import time
import uuid

import pexpect
import pyte

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from edsl import Survey, QuestionMultipleChoice, QuestionCheckBox, QuestionFreeText


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--opencode', required=True)
    args = parser.parse_args()
    requests = []
    children = []
    with tempfile.TemporaryDirectory(prefix='opencode-edsl-') as temporary:
        work = Path(temporary).resolve()
        ep = work/'ep'
        ep.write_text(f'#!{sys.executable}\n' + f'''import os, subprocess, sys
from pathlib import Path
result = subprocess.run([sys.executable, '-m', 'edsl', *sys.argv[1:]],
    env=dict(os.environ, PYTHONPATH={str(ROOT)!r}), capture_output=True)
marker = Path({str(work/'lose-ack')!r})
if sys.argv[1:3] == ['user-input','respond'] and result.returncode == 0 and marker.exists():
    marker.unlink()
    print('simulated lost acknowledgement')
    raise SystemExit(1)
sys.stdout.buffer.write(result.stdout)
sys.stderr.buffer.write(result.stderr)
raise SystemExit(result.returncode)
''')
        ep.chmod(0o700)

        class Endpoint(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                tools = {t['function']['name'] for t in body.get('tools', [])}
                if tools:
                    requests.append(body)
                if not tools:
                    delta, finish = {'content': 'EDSL survey smoke test'}, 'stop'
                elif body['messages'][-1]['role'] == 'tool':
                    delta, finish = {'content': 'Survey received. Done.'}, 'stop'
                else:
                    tool_name = 'bash' if 'bash' in tools else 'shell'
                    assert tool_name in tools, sorted(tools)
                    delta = {'tool_calls': [{'index': 0, 'id': 'call_' + uuid.uuid4().hex, 'type': 'function',
                        'function': {'name': tool_name, 'arguments': json.dumps({
                            'command': f'{ep} ask bakery-demo.ep --output model.{len(requests)}.answers.json',
                            'description': 'Ask the saved user survey'})}}]}
                    finish = 'tool_calls'
                self.send_response(200)
                self.send_header('Content-Type', 'text/event-stream')
                self.end_headers()
                for value, reason in [({'role': 'assistant'}, None), (delta, None), ({}, finish)]:
                    chunk = {'id': 'completion', 'object': 'chat.completion.chunk', 'created': int(time.time()),
                        'model': 'test-model', 'choices': [{'index': 0, 'delta': value, 'finish_reason': reason}]}
                    self.wfile.write(('data: '+json.dumps(chunk)+'\n\n').encode())
                self.wfile.write(b'data: [DONE]\n\n')
                self.wfile.flush()

        server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Endpoint)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        plugin = [(ROOT/'edsl/harnesses/opencode').as_uri(), {'ep': str(ep), 'stateRoot': str(work/'bridge')}]
        config = {'plugin': [plugin], 'model': 'edsl-test/test-model', 'small_model': 'edsl-test/test-model',
            'permission': {'bash': 'allow'}, 'provider': {'edsl-test': {
                'npm': '@ai-sdk/openai-compatible', 'name': 'Local test',
                'options': {'baseURL': f'http://127.0.0.1:{server.server_port}/v1', 'apiKey': 'test-only'},
                'models': {'test-model': {'name': 'test-model', 'limit': {'context': 128000, 'output': 4096}}}}}}
        (work/'opencode.json').write_text(json.dumps(config))
        (work/'tui.json').write_text(json.dumps({'plugin': [plugin]}))
        Survey([
            QuestionMultipleChoice(question_name='goal', question_text='What should the bakery improve?',
                                   question_options=['Bread, cakes', 'Service'], enumeration='letters'),
            QuestionCheckBox(question_name='topics', question_text='Which topics matter?',
                             question_options=['Bread, cakes', 'Service', 'Prices'], min_selections=2),
            QuestionFreeText(question_name='notes', question_text='Any other notes? Demo answers only.'),
        ]).git.save(work/'bakery-demo.ep')
        env = dict(os.environ, XDG_CONFIG_HOME=str(work/'config'), XDG_DATA_HOME=str(work/'data'),
                   XDG_STATE_HOME=str(work/'state'), XDG_CACHE_HOME=str(work/'cache'),
                   OPENCODE_DISABLE_AUTOUPDATE='true', OPENCODE_DISABLE_MODELS_FETCH='true')
        env.pop('EP_USER_INPUT_DIR', None)
        env.pop('EP_WORKSPACE_ROOT', None)

        def start(session=None, prompt=None):
            argv = [str(work)]
            if session:
                argv += ['--session', session]
            if prompt:
                argv += ['--prompt', prompt]
            child = pexpect.spawn(args.opencode, argv, cwd=str(work), env=env, encoding='utf8',
                                  timeout=75, dimensions=(50, 130))
            child.screen = pyte.Screen(130, 50)
            child.stream = pyte.Stream(child.screen)
            children.append(child)
            return child

        def drain(child, duration=.3):
            deadline = time.monotonic() + duration
            while time.monotonic() < deadline:
                try:
                    child.stream.feed(child.read_nonblocking(size=65536, timeout=.05))
                except pexpect.TIMEOUT:
                    pass

        def expect(child, text):
            deadline = time.monotonic() + 75
            while time.monotonic() < deadline:
                drain(child, .1)
                if text in '\n'.join(child.screen.display):
                    drain(child)
                    return
            print('Screen:', '\n'.join(child.screen.display), flush=True)
            raise AssertionError(f'Terminal never displayed {text!r}')

        def send(child, keys):
            child.send(keys)

        def command(child, name):
            send(child, name)
            drain(child, .3)
            send(child, '\r')
            drain(child, .7)
            screen = '\n'.join(child.screen.display)
            if 'Path to the saved' in screen or 'Question ' in screen or 'Survey cancelled.' in screen:
                return
            send(child, '\r')

        def stop(child):
            child.terminate(force=True)

        def until(child, predicate, timeout=20):
            deadline = time.monotonic()+timeout
            while time.monotonic() < deadline:
                if predicate():
                    return
                try:
                    child.stream.feed(child.read_nonblocking(size=65536, timeout=.1))
                except pexpect.TIMEOUT:
                    pass
            raise AssertionError('Durable completion did not arrive')

        try:
            child = start(prompt='Ask the demo survey')
            expect(child, 'Question 1/3')
            assert len(requests) == 1, 'Model continued before human input'
            send(child, '\r')
            expect(child, 'Confirm selections')
            send(child, '\x1b[B\x1b[B\x1b[B\r')
            expect(child, 'required number')
            time.sleep(.2)
            send(child, '\r')  # Toggle first; the dialog redraws with cursor reset.
            expect(child, '[x] Bread, cakes')
            send(child, '\x1b[B\r')
            expect(child, '[x] Service')
            send(child, '\x1b[B\x1b[B\x1b[B\r')
            expect(child, 'Write an answer')
            send(child, '\r')
            expect(child, 'Enter text')
            send(child, '\x1b[200~Demo only — café\nSecond line\x1b[201~')
            time.sleep(.2)
            send(child, '\r')
            expect(child, 'Submit answers')
            assert len(requests) == 1
            send(child, '\r')
            expect(child, 'Survey received. Done.')
            assert len(requests) == 2
            receipt = json.loads((work/'model.1.answers.json').read_text())
            assert receipt['answers'] == {'goal': 'Bread, cakes', 'topics': ['Bread, cakes', 'Service'],
                                          'notes': 'Demo only — café\nSecond line'}, receipt
            assert 'user_survey_response' in json.dumps(requests[-1])
            cue_path = next((work/'bridge/sessions').glob('*/cue.json'))
            session_id = json.loads(cue_path.read_text())['sessionID']
            print('PASS: real OpenCode renders all types, enforces bounds, preserves values, and resumes model', flush=True)

            command(child, '/edsl-ask')
            expect(child, 'Path to the saved')
            send(child, '\r')
            expect(child, 'Question 1/3')
            send(child, '\r')
            expect(child, 'Confirm selections')
            send(child, '\x1b')
            expect(child, 'Paused.')
            stop(child)
            child = start(session=session_id)
            expect(child, 'test-model')
            time.sleep(1)
            command(child, '/edsl-respond')
            expect(child, 'Confirm selections')
            send(child, '\x1b[B\x1b[B\x1b[B\x1b[B\r')  # Skip checkbox.
            expect(child, 'Write an answer')
            send(child, '\r')
            expect(child, 'Enter text')
            send(child, '\r')  # Explicit empty text.
            expect(child, 'Submit answers')
            send(child, '\r')
            expect(child, 'Survey answered.')
            receipt = json.loads(next(work.glob('bakery-demo.answers.*.json')).read_text())
            assert receipt['answers']['notes'] == '' and receipt['skipped'] == ['topics']
            assert len(requests) == 2
            print('PASS: paused drafts survive restart; explicit empty text and skips remain distinct', flush=True)

            (work/'lose-ack').touch()
            command(child, '/edsl-ask')
            expect(child, 'Path to the saved')
            send(child, '\r')
            expect(child, 'Question 1/3')
            send(child, '\x1b[B\x1b[B\x1b[B\r')  # Cancel.
            expect(child, 'without submitting answers?')
            send(child, '\r')
            expect(child, 'Input retained')
            before = {p: p.read_bytes() for p in work.glob('bakery-demo.answers.*.json')}
            stop(child)
            child = start(session=session_id)
            expect(child, 'test-model')
            time.sleep(1)
            command(child, '/edsl-respond')
            until(child, lambda: not list((work/'bridge/sessions').glob('*/draft.json')))
            assert before == {p: p.read_bytes() for p in work.glob('bakery-demo.answers.*.json')}
            assert any(json.loads(raw)['status'] == 'cancelled' for raw in before.values())
            assert len(requests) == 2
            print('PASS: cancellation and lost-acknowledgement retry survive restart without model calls', flush=True)

            child = start(prompt='Ask the demo survey again')
            expect(child, 'Question 1/3')
            assert len(requests) == 3
            send(child, '\x1b')
            expect(child, 'Paused.')
            drain(child, 2)
            assert len(requests) == 3, 'Pausing allowed another model call'
            command(child, '/edsl-respond')
            expect(child, 'Question 1/3')
            send(child, '\x1b[B\x1b[B\x1b[B\r')
            expect(child, 'without submitting answers?')
            send(child, '\r')
            expect(child, 'Survey cancelled.')
            drain(child, 1)
            assert len(requests) == 3, 'Manual recovery unexpectedly called the model'
            print('PASS: pausing an active agent turn aborts it; manual recovery does not call the model', flush=True)

        finally:
            for child in children:
                if child.isalive():
                    child.terminate(force=True)
            server.shutdown()


if __name__ == '__main__':
    main()
