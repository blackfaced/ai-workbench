"""Optional macOS DSH NEXT packaged headless probe. Synthetic SSE, loopback only."""
import http.server
import json
import os
from pathlib import Path
import plistlib
import subprocess
import threading
import unittest

import test_dsh_knowledge as fixture


APP = Path('/Applications/DSH NEXT.app/Contents')
TASK = '新增资源查询并验证'
CAPTURE = 'On a reusable correction use knowledge_binding.py capture for the approved draft inbox.'
USER = 'DSH_USER_KEEP'


class Reply(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        if self.path != '/v1/messages':
            return self.send_error(400)
        payload = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        messages = payload['messages']
        # Exclude the separate session-title request. Never persist prompts.
        task = messages[0]['content'][0].get('text') == TASK
        if task:
            self.server.requests.append(json.dumps(messages, ensure_ascii=False))
        # One scripted read exercises tool-result transport only, never model initiative.
        read = task and self.server.sample and len(self.server.requests) == 1
        block = dict(type='text', text='')
        delta = dict(type='text_delta', text='OK')
        if read:
            block = dict(type='tool_use', name='read', id='sample', input={})
            delta = dict(type='input_json_delta', partial_json=json.dumps(dict(file_path=self.server.sample)))
        message = dict(id='sample', type='message', role='assistant', model=payload['model'], content=[],
                       stop_reason=None, stop_sequence=None, usage=dict(input_tokens=1, output_tokens=1))
        events = [
            dict(type='message_start', message=message),
            dict(type='content_block_start', index=0, content_block=block),
            dict(type='content_block_delta', index=0, delta=delta),
            dict(type='content_block_stop', index=0),
            dict(type='message_delta', delta=dict(stop_reason='tool_use' if read else 'end_turn',
                                                  stop_sequence=None), usage=dict(output_tokens=2)),
            dict(type='message_stop'),
        ]
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.end_headers()
        for event in events:
            self.wfile.write(('event: ' + event['type'] + '\ndata: ' + json.dumps(event) + '\n\n').encode())


class Native(fixture.Fixture):
    def setUp(self):
        super().setUp()
        self.projects()
        self.manage('apply')
        self.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Reply)
        self.addCleanup(self.server.server_close)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.shutdown)
        address = '127.0.0.1:%s' % self.server.server_port
        self.env = dict(os.environ, ELECTRON_RUN_AS_NODE='1', DEEPSEEK_API_KEY='sk-' + '0' * 32,
                        DEEPSEEK_BASE_URL='http://' + address, DSH_TELEMETRY_MODE='DISABLED')
        policy = '(version 1)(allow default)(deny network*)(allow network-outbound (remote ip "localhost:%s"))' % self.server.server_port
        self.cli = ['/usr/bin/sandbox-exec', '-p', policy, APP / 'MacOS/DSH NEXT',
                    APP / 'Resources/app.asar/lib/desktop-cli.js']
        version = plistlib.loads((APP / 'Info.plist').read_bytes())['CFBundleShortVersionString']
        cli_version = self.invoke(self.link, '--version').strip()
        self.assertEqual((version, cli_version), ('2.0.29-next', '0.3.0-rc.3'))
        self.cli.extend(['--profile', 'headless'])
        config = self.invoke(self.link, '--dump-config')
        self.assertTrue("id: agent-instructions\n  name: '@deepseek-ai/dsh-agent-instructions'\n  config:\n    maxBytes: 65536" in config)
        print('DSH NEXT', version, 'dsh', cli_version, 'headless agent-instructions maxBytes=65536')

    def invoke(self, cwd, *args, rc=0):
        result = subprocess.run([*self.cli, *args], cwd=cwd, env=self.env, capture_output=True,
                                timeout=25, text=True)
        self.assertEqual(result.returncode, rc, 'unexpected DSH exit')
        if rc:
            self.assertTrue('was recorded in' in result.stderr + result.stdout, 'expected cwd mismatch')
        return result.stdout

    def request(self, cwd, *args, sample=None, loaded=True):
        self.server.sample = sample
        self.server.requests = []
        output = self.invoke(cwd, *args, '--json', TASK)
        session = json.loads(output.splitlines()[0])
        self.assertEqual(session['cwd'], str(cwd))
        self.assertEqual(len(self.server.requests), 2 if sample else 1)
        first = self.server.requests[0]
        self.assertEqual(any(fixture.dsh.instructions().strip() in part.get('text', '')
                             for part in json.loads(first)[0]['content']), loaded)
        for text in self.server.requests:
            for private in (fixture.binding.PRIVATE, 'SECOND_PRIVATE'):
                self.assertTrue(private not in text)
        if loaded:
            for mark in (USER, 'SHARED_KEEP', 'SECOND_TEAM_GUIDE' if cwd == self.b else fixture.DECL):
                self.assertTrue(mark in first, mark)
            self.assertEqual('SECOND_TEAM_GUIDE' in first, cwd == self.b)
        return session['sessionId']

    def test_native(self):
        before = [fixture.binding.snapshot(p) for p in (self.link, self.b, self.clone, self.drafts)]
        session = self.request(self.link)
        self.request(self.link / 'sub')
        self.request(self.b)
        self.request(self.clone)
        self.assertTrue(CAPTURE not in self.server.requests[0])
        print('K07/K08 manual worktree, subdirectory, B and independent clone initial input PASS')
        self.target.write_text(self.target.read_text() + '\nRESUMED_MARKER')
        self.assertEqual(self.request(self.link, '--session-id', session), session)
        self.assertTrue('RESUMED_MARKER' in self.server.requests[0])
        self.server.requests = []
        self.invoke(self.b, '--session-id', session, '--json', TASK, rc=1)
        self.assertFalse(self.server.requests)
        print('K07 same-cwd resume refresh PASS, cross-cwd resume rejected before request')
        sample = self.root / 'synthetic.json'
        resolved = self.run_cli('resolve', cwd=self.link)
        self.assertIn('draft', resolved['access'])
        sample.write_text(json.dumps(dict(resolved, capture_guidance=CAPTURE)))
        self.request(self.link, sample=str(sample))
        self.assertTrue(CAPTURE not in self.server.requests[0])
        self.assertTrue(CAPTURE in self.server.requests[1], 'synthetic capture not delivered')
        print('K09 synthetic read result delivery PASS')
        patch = self.root / 'disable.yml'
        patch.write_text('- id: agent-instructions\n  disabled: true\n')
        self.request(self.link, '--patch', patch, loaded=False)
        self.assertTrue(USER not in self.server.requests[0])
        self.other.write_text('x' * 66000)
        self.request(self.link, loaded=False)
        self.assertTrue('Workspace instruction budget' in self.server.requests[0])
        self.manage('check', rc=1)
        self.assertTrue([fixture.binding.snapshot(p) for p in (self.link, self.b, self.clone, self.drafts)] == before)
        print('K06/K08 disabled and budget negative controls, repository and draft isolation PASS')


if __name__ == '__main__':
    os.umask(0o077)
    unittest.main()
