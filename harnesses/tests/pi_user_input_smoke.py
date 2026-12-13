"""Drive real Pi terminal UI against a local model stub; no external model calls.

Requires EDSL's dependencies, pexpect, and Pi 1.8+ installed separately.
Run: python harnesses/tests/pi_user_input_smoke.py --pi /path/to/pi
"""
import argparse
import http.server
import json
import os
import re
from pathlib import Path
import sys
import tempfile
import threading
import time
import uuid

import pexpect

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from edsl import Survey, QuestionMultipleChoice, QuestionCheckBox, QuestionFreeText


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--pi', required=True)
    args = parser.parse_args()
    requests = []

    class Endpoint(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            requests.append(body)
            if body['messages'][-1]['role'] == 'tool':
                delta, finish = {'content': 'Survey received. Done.'}, 'stop'
            else:
                delta = {'tool_calls': [{'index': 0, 'id': 'call_' + uuid.uuid4().hex,
                    'type': 'function', 'function': {'name': 'bash', 'arguments': json.dumps({
                        'command': 'ep ask brief.ep --output model.answers.json'})}}]}
                finish = 'tool_calls'
            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream')
            self.end_headers()
            for value, reason in [({'role': 'assistant'}, None), (delta, None), ({}, finish)]:
                chunk = {'id': 'completion', 'object': 'chat.completion.chunk', 'created': int(time.time()),
                    'model': 'test-model', 'choices': [{'index': 0, 'delta': value, 'finish_reason': reason}]}
                self.wfile.write(('data: ' + json.dumps(chunk) + '\n\n').encode())
            self.wfile.write(b'data: [DONE]\n\n')
            self.wfile.flush()

    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Endpoint)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    children = []
    try:
        with tempfile.TemporaryDirectory(prefix='pi-user-input-smoke-') as directory:
            work = Path(directory)
            agent = work/'agent'
            agent.mkdir()
            (agent/'settings.json').write_text(json.dumps({'quietStartup': True, 'defaultProjectTrust': 'always'}))
            (agent/'models.json').write_text(json.dumps({'providers': {'edsl-test': {
                'baseUrl': f'http://127.0.0.1:{server.server_port}/v1', 'api': 'openai-completions',
                'apiKey': 'test-only', 'models': [{'id': 'test-model', 'reasoning': False,
                'input': ['text'], 'contextWindow': 128000, 'maxTokens': 4096}]}}}))
            # A wrapper permits an acknowledged CLI completion followed by a lost transport reply.
            ep = work/'ep'
            ep.write_text(f'#!{sys.executable}\n' + f'''import os, subprocess, sys
from pathlib import Path
env = dict(os.environ, PYTHONPATH={str(ROOT)!r})
result = subprocess.run([sys.executable, '-m', 'edsl', *sys.argv[1:]], env=env, capture_output=True)
marker = Path({str(work/'lose-ack')!r})
if sys.argv[1:3] == ['user-input', 'respond'] and marker.exists() and result.returncode == 0:
    marker.unlink()
    print('simulated lost acknowledgement')
    raise SystemExit(1)
sys.stdout.buffer.write(result.stdout)
sys.stderr.buffer.write(result.stderr)
raise SystemExit(result.returncode)
''')
            ep.chmod(0o700)
            extension = work/'extension.ts'
            extension.write_text(f'import register from {json.dumps(str(ROOT/"edsl/harnesses/pi/user-input.ts"))};\n'
                                 f'export default pi => register(pi, {json.dumps(str(ep))});\n')
            Survey([
                QuestionMultipleChoice(question_name='goal', question_text='What should the bakery improve?',
                                       question_options=['Bread, cakes', 'Service'], enumeration='letters'),
                QuestionCheckBox(question_name='topics', question_text='Which topics matter?',
                                 question_options=['Bread, cakes', 'Service', 'Prices'], min_selections=2),
                QuestionFreeText(question_name='notes', question_text='Any other notes? Demo answers only.'),
            ]).git.save(work/'brief.ep')
            env = dict(os.environ, PI_CODING_AGENT_DIR=str(agent), PI_OFFLINE='1',
                       PATH=str(work) + os.pathsep + os.environ['PATH'])
            env.pop('EP_USER_INPUT_DIR', None)
            env.pop('EP_WORKSPACE_ROOT', None)

            def start(name='session'):
                child = pexpect.spawn(str(Path(args.pi).absolute()), ['--no-extensions', '--no-skills',
                    '--no-prompt-templates', '-e', str(extension), '--provider', 'edsl-test', '--model', 'test-model',
                    '--session', str(work/f'{name}.jsonl')], cwd=str(work), env=env,
                    encoding='utf-8', timeout=35, dimensions=(45, 120))
                children.append(child)
                child.expect('test-model')
                # Allow session_start to finish before dispatching a slash command.
                time.sleep(1.2)
                return child

            def expect(child, text):
                try:
                    ansi = r'(?:\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07]*(?:\x07|\x1b\\))*'
                    child.expect(ansi.join(re.escape(char) for char in text))
                except pexpect.TIMEOUT:
                    screen = re.sub(r'\x1b\][^\x07]*(?:\x07|\x1b\\)', '', child.before)
                    screen = re.sub(r'\x1b\[[0-?]*[ -/]*[@-~]', '', screen)
                    print('Terminal tail:', screen[-6000:], flush=True)
                    raise

            def send(child, text):
                child.send(text)

            def stop(child):
                child.sendcontrol('d')
                child.expect(pexpect.EOF)

            child = start()
            send(child, 'Ask the demo survey\r')
            expect(child, 'question 1/3')
            assert len(requests) == 1, 'Model continued before human input'
            send(child, '\r')
            expect(child, 'question 2/3')
            send(child, '\r')
            expect(child, 'Please choose the required number')
            send(child, ' \x1b[B \r')
            expect(child, 'Write an answer')
            send(child, '\r')
            expect(child, 'ctrl+j newline')
            send(child, 'Demo only — café\nSecond line\r')
            expect(child, 'Submit answers')
            assert len(requests) == 1, 'Model called while review was open'
            send(child, '\r')
            expect(child, 'Survey received. Done.')
            assert len(requests) == 2
            result = json.loads((work/'model.answers.json').read_text())
            assert result['answers'] == {'goal': 'Bread, cakes', 'topics': ['Bread, cakes', 'Service'],
                                         'notes': 'Demo only — café\nSecond line'}
            assert 'user_survey_response' in json.dumps(requests[-1])
            print('PASS: real Pi waits, renders all types, validates bounds, preserves values, and resumes', flush=True)

            send(child, '/edsl-ask brief.ep\r')
            expect(child, 'question 1/3')
            send(child, '\r')
            expect(child, 'question 2/3')
            send(child, '\x1b')
            time.sleep(.3)
            stop(child)
            other = start('other-session')
            send(other, '/edsl-respond\r')
            expect(other, 'No EDSL survey is pending.')
            stop(other)
            child = start()
            send(child, '/edsl-respond\r')
            expect(child, 'question 2/3')  # First answer restored from adapter-owned draft.
            send(child, '\x13')  # Explicitly skip the checkbox question.
            expect(child, 'Write an answer')
            send(child, '\r')
            expect(child, 'ctrl+j newline')
            send(child, '\r')  # Explicit empty answer is not a skip.
            expect(child, 'Submit answers')
            send(child, '\r')
            expect(child, 'The user answered')
            saved = [json.loads(p.read_text()) for p in work.glob('brief.answers.*.json')]
            assert saved[-1]['answers']['notes'] == '' and saved[-1]['skipped'] == ['topics']
            assert len(requests) == 2, 'Manual administration made model calls'
            print('PASS: restart recovery, session isolation, explicit empty text and skipping', flush=True)

            send(child, '/edsl-ask brief.ep\r')
            expect(child, 'question 1/3')
            send(child, '\x18')
            expect(child, 'Cancel this survey?')
            send(child, '\r')
            expect(child, 'The user cancelled')
            saved = [json.loads(p.read_text()) for p in work.glob('brief.answers.*.json')]
            assert any(r['status'] == 'cancelled' and r['answers'] == {} for r in saved)
            print('PASS: explicit cancellation creates a distinct receipt', flush=True)

            (work/'lose-ack').touch()
            send(child, '/edsl-ask brief.ep\r')
            expect(child, 'question 1/3')
            send(child, '\x13')
            expect(child, 'question 2/3')
            send(child, '\x13')
            expect(child, 'Write an answer')
            send(child, '\x1b[B\r')
            expect(child, 'Submit answers')
            send(child, '\r')
            expect(child, 'Input retained')
            before = {p: p.read_bytes() for p in work.glob('brief.answers.*.json')}
            stop(child)
            child = start()
            send(child, '/edsl-respond\r')
            expect(child, 'The user answered')
            # Pi may redraw an earlier completion from history before this retry
            # finishes. Verify durable acknowledgement, not transcript text alone.
            deadline = time.monotonic() + 15
            while list(agent.glob('edsl-user-input/*/draft.json')) and time.monotonic() < deadline:
                try:
                    child.read_nonblocking(size=65536, timeout=.1)
                except pexpect.TIMEOUT:
                    pass
            assert before == {p: p.read_bytes() for p in work.glob('brief.answers.*.json')}
            assert not list(agent.glob('edsl-user-input/*/draft.json'))
            assert len(requests) == 2
            stop(child)
            print('PASS: lost acknowledgement survives restart and retries without duplicate output or questions', flush=True)
    finally:
        for child in children:
            if child.isalive():
                child.terminate(force=True)
        server.shutdown()


if __name__ == '__main__':
    main()
