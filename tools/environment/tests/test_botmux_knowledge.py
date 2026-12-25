"""Real Git and bash, two synthetic homes and a recording client. No Botmux daemon."""
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import unittest
from unittest.mock import patch

import test_botmux_context as startup
import test_execution_policy as execution
import test_knowledge_binding as binding
from test_knowledge_binding import BASE, DECL, PRIVATE, SOURCE, TOOLS, seed, snapshot
import botmux_context
import knowledge_binding


SHELL = 'cd -- "$1" && shift && exec /usr/bin/env "$@"'
ARGS = ['--model', 'quoted " $ ` value', '', '--', 'task']
# The stand-in uses a fixed resolver, just like a separately configured client.
# It has no project identifier, path to knowledge, or cwd hint.
CLIENT = """
import json, os, subprocess, sys
def resolve(*args):
    proc = subprocess.run([sys.executable, '-B', sys.argv[1], *args], capture_output=True, text=True)
    return json.loads(proc.stdout)
result = resolve('resolve')
if result['status'] == 'ok':
    item = resolve('discover', '--dimension', 'SECURITY')['items'][0]
    entry = ['--source', item['source'], '--id', item['id'], '--revision', item['revision']]
    result['body'] = resolve('read', *entry)['content']
    result['usable'] = resolve('check', *entry, '--entrypoint', 'public', '--environment',
                               'test', '--evidence', '{"gateway":"enabled"}')['reusable']
print(json.dumps(dict(cwd=os.getcwd(), args=sys.argv[2:], tag=os.getenv('TAG'), result=result)))
"""


class BotmuxKnowledge(execution.PolicyFixture):
    run_cli = binding.Binding.run_cli

    def setUp(self):
        super().setUp()
        self.shared = self.root / 'source'
        self.drafts = self.root / 'drafts'
        self.shared.mkdir(mode=0o700)
        self.drafts.mkdir(mode=0o700)
        seed(self.shared, PRIVATE)
        (self.repo / 'routes.py').write_text('# fixture')
        seed(self.repo, 'PUBLIC')
        (self.repo / 'AGENTS.md').write_text('Tracked guide ' + DECL)
        self.git = execution.git
        (self.repo / '.git/info/exclude').write_text('/.worktrees/\n')
        self.git(self.repo, 'add', '.')
        self.git(self.repo, '-c', 'user.name=Fixture', '-c', 'user.email=test@example.org',
                 'commit', '-qm', 'fixture')
        self.run_cli('apply', *BASE, '--team', self.shared, '--drafts', self.drafts)
        self.registry = self.root / 'registry.json'
        self.registry.write_text(json.dumps(dict(version=1, projects={})))
        self.gate = [sys.executable, '-B', TOOLS / 'botmux_context.py', '--registry', self.registry]
        self.client = ['TAG=preserved', sys.executable, '-B', '-c', CLIENT,
                       str(TOOLS / 'knowledge_binding.py'), *ARGS]
        self.trace = self.root / 'opens'
        # Audit both the launch gate and the client, including its resolver subprocesses.
        (self.root / 'sitecustomize.py').write_text(f"""
import os, sys
from pathlib import Path
def audit(event, args):
    if event == 'open' and isinstance(args[0], str):
        path = Path(args[0]).resolve()
        if str(path.parent) in {list(map(str, [self.shared, self.shared / '.aiwb', self.drafts]))!r}:
            print(path.name, file=out, flush=True)
    if event == 'os.exec':
        print('exec', file=out, flush=True)
out = open({str(self.trace)!r}, 'a')
sys.addaudithook(audit)
""")
        os.environ.update(PYTHONPATH=str(self.root), PYTHONDONTWRITEBYTECODE='1')

    def launch(self, target, *, pane=False, gate=True):
        args = ['-i', '-c', SHELL, '_', str(target), *self.client]
        if pane:
            script = self.root / 'pane.sh'
            script.write_text("set -- '" + str(target) + "' " + shlex.join(self.client) + '\n' + SHELL + '\n')
            args = ['-i', '-c', '. "$1"', '_', str(script)]
        command = [*self.gate, '--shell', '/bin/bash', '--'] if gate else ['/bin/bash']
        self.trace.write_text('')
        p = subprocess.run([*command, *args], cwd=self.root, text=True, capture_output=True, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr)
        observed = json.loads(p.stdout)
        self.assertEqual(observed['cwd'], str(target))
        self.assertEqual(observed['args'], ARGS)
        self.assertEqual(observed['tag'], 'preserved')
        return observed['result'], p.stderr

    def test_k07_executor_only_before_exec_both_launch_contracts(self):
        launcher = self.root / 'launcher'
        launcher.mkdir(mode=0o700)
        seed(launcher, 'LAUNCHER_ONLY')
        with patch.dict(os.environ, HOME=str(self.root / 'other-home')):
            self.run_cli('apply', *BASE, '--team', launcher)
            self.assertIn('LAUNCHER_ONLY', self.run_cli('read', '--source', SOURCE, '--id', 'auth')['content']['Conclusion'])
        guidance = self.run_cli('resolve').get('capture_guidance')
        for pane, name in enumerate(('manual', 'picker selection')):
            target = self.repo / '.worktrees' / name
            self.git(self.repo, 'worktree', 'add', '-q', '--detach', target)
            before = snapshot(target)
            result, stderr = self.launch(target, pane=pane)
            events = self.trace.read_text().splitlines()
            boundary = events.index('exec')
            self.assertEqual(set(events[:boundary]), {'project-context.json'})
            self.assertIn(SOURCE, events[boundary + 1:])
            self.assertEqual(result['checkout'], str(target))
            self.assertIn(PRIVATE, result['body']['Conclusion'])
            self.assertIn('Async consumers', result['body']['Exceptions'])
            self.assertTrue(result['usable'])
            self.assertEqual(result['drafts'], str(self.drafts))
            self.assertEqual(result.get('capture_guidance'), guidance)
            self.assertNotIn('LAUNCHER_ONLY', json.dumps(result) + stderr)
            self.assertNotIn(PRIVATE, stderr)
            self.assertEqual(snapshot(target), before)
        self.assertFalse(snapshot(self.drafts))

    def test_k09_only_advertise_availability_of_optional_capture_guidance(self):
        selected = self.run_cli('resolve')
        selected['capture_guidance'] = 'SYNTHETIC_CAPTURE_TRIGGER ' + str(self.drafts)
        with patch.object(knowledge_binding, 'run', return_value=selected):
            summary = botmux_context.knowledge_status(self.repo)
        self.assertTrue(summary['capture_guidance_available'])
        self.assertNotIn('SYNTHETIC_CAPTURE_TRIGGER', json.dumps(summary))
        self.assertNotIn(str(self.drafts), json.dumps(summary))

    def test_k08_same_commit_clone_public_only(self):
        clone = self.root / 'other' / self.repo.name
        self.git(self.repo, 'clone', '-q', self.repo, clone)
        self.git(self.repo, 'remote', 'add', 'origin', self.repo)
        for args in (('remote', '-v'), ('rev-parse', 'HEAD')):
            self.assertEqual(self.git(self.repo, *args), self.git(clone, *args))
        self.confirm()
        self.assertTrue(self.query()['matched'])
        result, stderr = self.launch(clone, pane=True)
        self.assertEqual(self.trace.read_text().splitlines(), ['exec'])
        self.assertEqual(result['status'], 'not_configured')
        self.assertFalse({'project', 'drafts', 'sources', 'capture_guidance'} & result.keys())
        self.assertNotIn(PRIVATE, json.dumps(result) + stderr)
        self.assertEqual(self.query(repo=clone, code=1)['status'], 'missing')
        self.assertIn(DECL, (clone / 'AGENTS.md').read_text())
        public = self.run_cli('read', '--repo', clone, '--source', SOURCE, '--id', 'auth',
                              cwd=clone, tool=TOOLS / 'project_knowledge.py', audit=True)
        self.assertIn('PUBLIC', public['content']['Conclusion'])
        self.assertFalse(snapshot(self.drafts))

    def test_k08_unmanaged_unknown_and_missing_source(self):
        result, _ = self.launch(self.repo, gate=False)
        self.assertEqual(result['status'], 'ok')
        self.assertNotIn('exec', self.trace.read_text())
        self.trace.write_text('')
        p = subprocess.run([*self.gate, '--shell', '/bin/bash', '--', '-c', 'printf "%s" "$1"', '_', ARGS[1]],
                           cwd=self.repo, capture_output=True, text=True)
        self.assertEqual((p.returncode, p.stdout), (0, ARGS[1]))
        self.assertIn('AIWB_CONTEXT_LAUNCH_DEGRADED', p.stderr)
        self.assertEqual(self.trace.read_text().splitlines(), ['exec'])
        record, = (self.root / 'failures').glob('*.json')
        self.assertEqual(json.loads(record.read_text())['status'], 'DEGRADED')
        self.assertNotIn(ARGS[1], record.read_text())
        self.shared.rename(self.root / 'moved')
        result, warning = self.launch(self.repo)
        self.assertEqual(result['status'], 'inaccessible')
        self.assertIn('AIWB_KNOWLEDGE_UNAVAILABLE', warning)
        self.assertNotIn(str(self.shared), warning)

    def test_k07_diagnostics_and_independent_refusal(self):
        fixture = startup.Startup()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        os.environ.update(fixture.env)
        self.run_cli('apply', *BASE, '--team', self.shared, cwd=fixture.repo)
        # The renderer and the fixed entry require a TOML parser.
        if sys.version_info >= (3, 11):
            fixture.managed_installer_upgrade()
            gate = [fixture.installer, '--startup', 'botmux', '--registry', fixture.registry]
        else:
            gate = [sys.executable, '-B', TOOLS / 'botmux_context.py', '--registry', fixture.registry]
        diagnostic = subprocess.run([*gate, '--check-cwd', self.repo], capture_output=True, text=True)
        self.assertEqual(diagnostic.returncode, 0, diagnostic.stderr)
        self.assertEqual(json.loads(diagnostic.stdout)['knowledge'], {'status': 'not_configured'})
        if sys.version_info >= (3, 11):
            check = subprocess.run([*gate, '--check-cwd', fixture.wt], capture_output=True, text=True)
            self.assertEqual(check.returncode, 0, check.stderr)
            summary = json.loads(check.stdout)['knowledge']
            self.assertEqual(summary, dict(status='ok', project='sample', checkout=str(fixture.wt),
                                           source_count=1, binding_revision=1, capture_guidance_available=False))
            self.assertNotIn(str(self.shared), check.stdout)
            receipt = fixture.wt / '.ai-workbench/project-context/botmux-startup.json'
            self.assertNotIn('knowledge', json.loads(receipt.read_text()))
            before = receipt.read_bytes()
            self.shared.rename(self.root / 'moved')
            self.gate = gate
            result, warning = self.launch(fixture.wt)
            self.assertIn('AIWB_KNOWLEDGE_UNAVAILABLE', warning)
            self.assertEqual(result['status'], 'inaccessible')
            self.assertEqual(receipt.read_bytes(), before)
        fixture.doc.unlink()
        blocked = subprocess.run([*gate, '--shell', '/bin/bash', '--', '-i', '-c',
                                  'echo started', '_', fixture.wt, 'unused'], capture_output=True, text=True)
        self.assertEqual(blocked.returncode, 78, blocked.stderr)
        self.assertIn('AIWB_CONTEXT_STARTUP_BLOCKED', blocked.stderr)
        self.assertNotIn('started', blocked.stdout)


if __name__ == '__main__':
    unittest.main()
