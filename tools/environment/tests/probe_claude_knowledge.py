"""Optional offline Claude Code request probe. Use a loopback-only network sandbox."""
import json
import os
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
from threading import Thread, Timer
import uuid

from test_execution_policy import git
from test_knowledge_binding import seed, PRIVATE, CLI
import claude_knowledge as ck


class Reply(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        req = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        if self.path.split('?')[0] != '/v1/messages':
            self.send_error(404)
            return
        self.server.inputs.append(str(req['messages']))
        usage = dict(input_tokens=1, output_tokens=1)
        msg = dict(id='msg_fixture', type='message', role='assistant', model=req['model'],
                   content=[], stop_reason=None, stop_sequence=None, usage=usage)
        events = [
            dict(type='message_start', message=msg),
            dict(type='content_block_start', index=0, content_block=dict(type='text', text='')),
            dict(type='content_block_delta', index=0, delta=dict(type='text_delta', text='Fixture')),
            dict(type='content_block_stop', index=0),
            dict(type='message_delta', delta=dict(stop_reason='end_turn', stop_sequence=None), usage=usage),
            dict(type='message_stop')]
        if getattr(self.server, 'switch', None) and req.get('stream'):
            cmd = 'cd ' + shlex.quote(str(self.server.switch))
            self.server.switch = None
            events[1]['content_block'] = dict(type='tool_use', id='toolu_' + uuid.uuid4().hex,
                                              name='Bash', input={})
            events[2]['delta'] = dict(type='input_json_delta', partial_json=json.dumps(dict(command=cmd)))
            events[4]['delta']['stop_reason'] = 'tool_use'
        body = ''.join('event: ' + e['type'] + '\ndata: ' + json.dumps(e) + '\n\n' for e in events)
        if not req.get('stream'):
            body = json.dumps(dict(msg, content=[dict(type='text', text='Fixture')], stop_reason='end_turn'))
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream' if req.get('stream') else 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body.encode())


def probe(server, root, claude):
    home = root / 'home'
    home.mkdir()
    url = f'http://127.0.0.1:{server.server_port}'
    os.environ.clear()
    os.environ.update(HOME=str(home), PATH='/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin',
                      GIT_CONFIG_NOSYSTEM='1', ANTHROPIC_API_KEY='synthetic', ANTHROPIC_BASE_URL=url,
                      CLAUDE_CONFIG_DIR=str(home / '.claude'), CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC='1',
                      DISABLE_AUTOUPDATER='1', SHELL='/bin/bash', LC_ALL='en_US.UTF-8')
    repo = root / 'sample'
    repo.mkdir()
    git(repo, 'init', '-q', '-b', 'main')
    (repo / 'routes.py').write_text('#fixture')
    seed(repo, 'PUBLIC_FIXTURE')
    (repo / 'CLAUDE.md').write_text('TEAM_FIXTURE .aiwb/project-context.json')
    (repo / 'sub').mkdir()
    (repo / 'sub/file').write_text('fixture')
    git(repo, 'add', '.')
    git(repo, '-c', 'user.name=Fixture', '-c', 'user.email=test@example.org', 'commit', '-qm', 'fixture')
    config = home / '.claude'
    config.mkdir()
    marker = "import json,sys; print('FIXTURE_' + json.load(sys.stdin)['source'])"
    hook = dict(type='command', command=shlex.join([sys.executable, '-c', marker]))
    settings = config / 'settings.json'
    before = json.dumps(dict(hooks=dict(SessionStart=[dict(hooks=[hook])])))
    settings.write_text(before)
    shared, second, clone = root / 'private', root / 'second', root / 'clone'
    shared.mkdir(mode=0o700)
    seed(shared, PRIVATE)
    for destination in (second, clone):
        git(repo, 'clone', '-q', repo, destination)

    def cli(tool, *args):
        return json.loads(subprocess.check_output([sys.executable, '-B', tool, *args], cwd=repo))

    def run(cwd, turns, *args):
        cmd = [claude, '-p', '--strict-mcp-config', '--setting-sources', 'user,project', '--no-chrome',
               '--verbose', '--output-format', 'stream-json', '--input-format', 'stream-json', *args]
        if any(turn[-1] for turn in turns):
            cmd += ['--tools', 'Bash', '--allowedTools', 'Bash(cd:*)', '--add-dir', second, clone]
        else:
            cmd += ['--tools', '']
        with subprocess.Popen(cmd, cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, text=True) as client:
            timer = Timer(60, client.kill)
            timer.start()
            try:
                for task, expected, source, mode, target in turns:
                    server.inputs, server.switch = [], target
                    user = dict(type='user', message=dict(role='user', content=task))
                    print(json.dumps(user), file=client.stdin, flush=True)
                    actual = None
                    for line in client.stdout:
                        data = json.loads(line)
                        if data.get('subtype') == 'init':
                            actual = Path(data['cwd'])
                        if data.get('type') == 'result':
                            break
                    if task == '/compact':
                        continue  # Verify the *next* task in this process.
                    assert actual == expected and server.inputs, (mode, 'cwd or request missing')
                    text = server.inputs[0]
                    assert task in text and PRIVATE not in text, (mode, 'task or isolation')
                    assert text.count('TEAM_FIXTURE') == text.count('FIXTURE_' + source) == 1, (mode, source)
                    n = text.count('Project knowledge only')
                    if mode in ('before', 'clone', 'restored'):
                        assert n == 0 and ck.PREFIX not in text and ck.RESET not in text
                    elif mode == 'revoked':
                        # The saved transcript still contains the prior startup guide.
                        assert n == 1 and text.count(ck.RESET) == 1
                        assert text.rfind(ck.RESET) > text.rfind('Project knowledge only')
                    elif mode == 'missing':
                        assert n == 0 and ck.GAP in text
                    elif mode == 'reset':
                        assert n == 2 and text.rfind(ck.RESET) > text.rfind('Project knowledge only')
                    else:
                        scope = str(expected.parent if expected.name == 'sub' else expected)
                        project = 'other' if mode == 'switch' else 'sample'
                        assert n == (2 if mode == 'switch' else 1)
                        current = text.rsplit('Project knowledge only', 1)[1]
                        assert f'"project": "{project}"' in current and json.dumps(scope) in current
                        assert ck.PREFIX in current
                    print('PASS', mode, actual.relative_to(root), source, 'guides_in_history', n, flush=True)
                client.stdin.close()
                assert client.wait(timeout=15) == 0
            finally:
                timer.cancel()
                if client.poll() is None:
                    client.kill()

    print(subprocess.check_output([claude, '--version'], cwd=repo, text=True).strip())
    cli(CLI, 'apply', '--project', 'sample', '--owner', 'fixture', '--team', shared)
    cli(CLI, 'apply', '--cwd', second, '--project', 'other', '--owner', 'fixture', '--personal', 'CLAUDE.md')
    task = 'Add a resource query and verify it.'
    run(repo, [(task, repo, 'startup', 'before', None)])
    cli(ck.SCRIPT, 'apply')
    sid = str(uuid.uuid4())
    run(repo, [(task, repo, 'startup', 'new', None)], '--session-id', sid)
    cli(ck.SCRIPT, 'apply')
    cli(ck.SCRIPT, 'check')
    run(repo, [('Review changes.', repo, 'resume', 'resume', None)], '--resume', sid)
    cli(CLI, 'disable')
    run(repo, [('Review again.', repo, 'resume', 'revoked', None)], '--resume', sid)
    cli(CLI, 'restore', '--revision', '2')
    manual, external = repo / '.worktrees/manual', root / 'external'
    for tree in (manual, external):
        git(repo, 'worktree', 'add', '-q', '--detach', tree)
        for start in (tree, tree / 'sub'):
            run(start, [(task, start, 'startup', tree.name, None)])
    native = repo / '.claude/worktrees/native'
    run(repo, [(task, native, 'startup', 'native', None)], '--worktree', 'native')
    run(native / 'sub', [(task, native / 'sub', 'startup', 'native', None)])
    run(clone, [(task, clone, 'startup', 'clone', None)])
    run(repo, [(task, repo, 'startup', 'stream', None),
               ('/compact', repo, '', '', None),
               ('Update wording.', repo, 'compact', 'compact', None),
               ('Change directory.', repo, 'compact', 'same', second),
               ('Review changes.', second, 'compact', 'switch', clone),
               ('Review again.', clone, 'compact', 'reset', None)])
    shared.rename(root / 'moved')
    run(repo, [(task, repo, 'startup', 'missing', None)])
    (root / 'moved').rename(shared)
    cli(ck.SCRIPT, 'restore')
    assert settings.read_text() == before
    run(repo, [(task, repo, 'startup', 'restored', None)])


if __name__ == '__main__':
    if not __debug__:
        sys.exit('Assertions required.')
    os.umask(0o077)
    with tempfile.TemporaryDirectory() as base, HTTPServer(('127.0.0.1', 0), Reply) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            probe(server, Path(base).resolve(), shutil.which('claude'))
        finally:
            server.shutdown()
