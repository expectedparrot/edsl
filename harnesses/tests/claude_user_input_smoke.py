"""Real Claude terminal + local Anthropic stub; requires mcp, pexpect and pyte.

Run with --claude /path/to/claude (tested with 2.1.337). No external model calls.
"""
import argparse
import http.server
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time

import pexpect
import pyte

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from edsl import Survey, QuestionMultipleChoice, QuestionCheckBox, QuestionFreeText
from edsl.harnesses.claude_code.configure import configure


class Screen(pyte.Screen):
    def report_device_status(self, *args, **kwargs):
        pass


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--claude', required=True)
    parser.add_argument('--unavailable', action='store_true', help='Verify that a failed MCP server stops inference')
    args = parser.parse_args()
    requests = []
    with tempfile.TemporaryDirectory(prefix='claude-edsl-') as temporary:
        work = Path(temporary).resolve()
        ep = work/'ep'
        ep.write_text(f'#!{sys.executable}\nimport os, sys\nos.environ["PYTHONPATH"]={str(ROOT)!r}\nos.execv(sys.executable, [sys.executable,"-m","edsl",*sys.argv[1:]])\n')
        ep.chmod(0o700)
        plugin = configure(work/'plugin', ep, work/'state')
        if args.unavailable:
            manifest_path = plugin/'.claude-plugin/plugin.json'
            manifest = json.loads(manifest_path.read_text())
            manifest['mcpServers']['forms']['args'][0] = str(work/'missing-server.py')
            manifest_path.write_text(json.dumps(manifest))
        Survey([
            QuestionMultipleChoice(question_name='goal', question_text='What should the bakery improve?', question_options=['Bread, cakes', 'Service']),
            QuestionCheckBox(question_name='topics', question_text='Which topics matter?', question_options=['Bread, cakes', 'Service', 'Prices'], min_selections=2),
            QuestionFreeText(question_name='notes', question_text='Other notes? Demo answers only.'),
        ]).git.save(work/'bakery-demo.ep')

        class Endpoint(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                data = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                tools = {t['name'] for t in data.get('tools', [])}
                main_call = 'Bash' in tools
                if main_call:
                    requests.append(data)
                call_tool = main_call and len(requests) in (1, 3)
                content = ([{'type': 'tool_use', 'id': 'toolu_demo', 'name': 'Bash', 'input': {
                    'command': f'{ep} ask bakery-demo.ep --output answers.{len(requests)}.json', 'description': 'Ask saved EDSL survey'}}]
                    if call_tool else [{'type': 'text', 'text': 'Survey received. Done.'}])
                message = {'id': 'msg_demo', 'type': 'message', 'role': 'assistant', 'model': data['model'],
                    'content': content, 'stop_reason': 'tool_use' if call_tool else 'end_turn', 'stop_sequence': None,
                    'usage': {'input_tokens': 10, 'output_tokens': 10}}
                self.send_response(200)
                self.send_header('Content-Type', 'text/event-stream' if data.get('stream') else 'application/json')
                self.end_headers()
                if not data.get('stream'):
                    self.wfile.write(json.dumps(message).encode())
                    return

                def event(name, value):
                    self.wfile.write((f'event: {name}\ndata: '+json.dumps({'type': name, **value})+'\n\n').encode())

                event('message_start', {'message': {**message, 'content': [], 'stop_reason': None}})
                for index, block in enumerate(content):
                    event('content_block_start', {'index': index, 'content_block': {**block, **({'input': {}} if call_tool else {'text': ''})}})
                    event('content_block_delta', {'index': index, 'delta': {'type': 'input_json_delta', 'partial_json': json.dumps(block['input'])}
                                                  if call_tool else {'type': 'text_delta', 'text': block['text']}})
                    event('content_block_stop', {'index': index})
                event('message_delta', {'delta': {'stop_reason': message['stop_reason'], 'stop_sequence': None}, 'usage': {'output_tokens': 10}})
                event('message_stop', {})

        server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Endpoint)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        config = work/'config'
        config.mkdir()
        (config/'.claude.json').write_text(json.dumps({'hasCompletedOnboarding': True, 'theme': 'dark',
            'projects': {str(work): {'hasTrustDialogAccepted': True}}, 'customApiKeyResponses': {'approved': ['test-key'], 'rejected': []}}))
        env = dict(os.environ, CLAUDE_CONFIG_DIR=str(config), ANTHROPIC_BASE_URL=f'http://127.0.0.1:{server.server_port}',
                   ANTHROPIC_API_KEY='test-key', CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC='1', DISABLE_AUTOUPDATER='1')
        env.pop('EP_USER_INPUT_DIR', None)
        env.pop('EP_WORKSPACE_ROOT', None)
        child = pexpect.spawn(args.claude, ['--setting-sources', '', '--plugin-dir', str(plugin),
            '--permission-mode', 'default', '--allowedTools', 'Bash', '--', 'Ask the demo survey using ep ask.'],
            env=env, cwd=str(work), encoding='utf8', dimensions=(50, 130))
        screen = Screen(130, 50)
        stream = pyte.Stream(screen)

        def drain(duration=.3):
            deadline = time.monotonic()+duration
            while time.monotonic() < deadline:
                try:
                    stream.feed(child.read_nonblocking(size=65536, timeout=.05))
                except pexpect.TIMEOUT:
                    pass

        def expect(text):
            deadline = time.monotonic()+60
            while time.monotonic() < deadline:
                drain(.1)
                view = '\n'.join(screen.display)
                if 'Yes, I trust' in view:
                    child.send('\r')
                    drain(.5)
                if text in view:
                    drain()
                    return
            print('\n'.join(screen.display), flush=True)
            raise AssertionError(f'Claude never displayed {text!r}')

        def send(keys):
            child.send(keys)
            drain(.4)

        try:
            if args.unavailable:
                expect('hook')
                drain(2)
                assert len(requests) == 0, 'Model ran despite a failed form service'
                print('PASS: unavailable MCP form service stops the turn before inference', flush=True)
                return
            expect('Question 1/3')
            assert len(requests) == 1, 'Model continued before user input'
            send('\x1b[C')
            expect('Bread, cakes')
            send('\r')
            send('\x1b[B')
            send('\r')
            expect('Question 2/3')
            send('\x1b[C')
            send(' ')
            send('\x1b[B')
            send(' ')
            send('\r')
            send('\x1b[B')
            send('\r')
            expect('Question 3/3')
            send('\x1b[200~Demo only — café\nSecond line\x1b[201~')
            send('\r')
            send('\x1b[B')
            send('\r')
            expect('Review your answers')
            assert len(requests) == 1, 'Model ran while reviewing answers'
            send('\x1b[C')
            send('\r')
            send('\r')
            expect('Survey received. Done.')
            assert len(requests) == 2
            receipt = json.loads((work/'answers.1.json').read_text())
            assert receipt['answers'] == {'goal': 'Bread, cakes', 'topics': ['Bread, cakes', 'Service'],
                                          'notes': 'Demo only — café\nSecond line'}, receipt
            assert 'user_survey_response' in json.dumps(requests[-1])
            print('PASS: native choices, checkboxes, multiline text, review, and model continuation', flush=True)

            send('Ask another demo survey.')
            send('\r')
            expect('Question 1/3')
            assert len(requests) == 3
            send('\x1b')
            expect('Survey paused.')
            drain(1)
            assert len(requests) == 3, 'Model continued after pause'
            send('Resume the pending survey')
            send('\r')
            expect('Question 1/3')
            assert len(requests) == 3, 'Model ran before the pending form was resolved'
            send('\x1b[B')  # Navigation.
            send('\x1b[C')
            send('\x1b[B')
            send('\x1b[B')  # Cancel survey.
            send('\r')
            send('\r')  # Accept this navigation action.
            expect('Cancel this survey without submitting answers?')
            send('\x1b[C')
            send('\x1b[B')
            send('\r')
            send('\r')
            deadline = time.monotonic()+20
            while time.monotonic() < deadline and len(requests) < 4:
                drain(.2)
            assert len(requests) == 4
            receipt = json.loads((work/'answers.3.json').read_text())
            assert receipt['status'] == 'cancelled' and receipt['answers'] == {}
            print('PASS: pause stops the model; resume collects input before inference; explicit cancellation', flush=True)
        finally:
            child.terminate(force=True)
            server.shutdown()


if __name__ == '__main__':
    main()
