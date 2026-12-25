"""Disposable user configuration and scripted discovery. No client or model."""
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import unittest
from unittest.mock import patch

import test_knowledge_binding as binding
from test_execution_policy import git
import codex_knowledge as entry


class CodexFixture(unittest.TestCase):
    def setUp(self):
        self.fixture = f = binding.Binding()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.repo = f.repo
        self.home = Path.home() / 'selected codex'
        self.home.mkdir()
        os.environ['CODEX_HOME'] = str(self.home)
        self.regular = self.home / 'AGENTS.md'
        self.override = self.home / 'AGENTS.override.md'
        self.tree = f.root / 'linked'
        git(self.repo, 'worktree', 'add', '-q', '--detach', self.tree)

    def invoke(self, action, expected=0):
        return self.fixture.run_cli(action, tool=binding.TOOLS / 'codex_knowledge.py', rc=expected)

    def lookup(self, cwd, *args, expected=0):
        # Replay the exact prefix visible to a client, without shell interpolation.
        command = shlex.split(self.regular.read_text().split('`')[1])
        self.assertEqual(command[-1], 'resolve')
        result = subprocess.run([*command[:-1], *args], cwd=cwd, text=True,
                                capture_output=True, timeout=15)
        self.assertEqual(result.returncode, expected, result.stderr)
        return json.loads(result.stdout)


class Discovery(CodexFixture):
    def test_install_restore_effective_slot_and_user_edits(self):
        config = self.home / 'config.toml'
        config.write_text('developer_instructions="keep"\n')
        self.regular.write_text('unrelated')
        original = ('x' * 262144 + '\r\nNo final newline').encode()
        self.override.write_bytes(original)
        before = self.fixture.snapshot()
        self.assertEqual(self.invoke('plan')['path'], str(self.override))
        self.invoke('check', 1)
        self.assertEqual(self.fixture.snapshot(), before)
        applied = self.invoke('apply')
        self.assertEqual(Path(applied['backup']).read_bytes(), original)
        installed = self.override.read_bytes()
        self.assertTrue(installed.endswith(original))
        before = self.fixture.snapshot()
        self.assertEqual(self.invoke('check')['status'], 'configured')
        self.assertFalse(self.invoke('apply')['changed'])
        self.assertEqual(self.fixture.snapshot(), before)
        self.override.write_bytes(installed.replace(b'discover', b'edited'))
        for action in ('apply', 'check', 'restore'):
            self.invoke(action, 1)
        self.override.write_bytes(installed + b' plus edit')
        self.invoke('restore')
        self.assertEqual(self.override.read_bytes(), original + b' plus edit')
        self.assertEqual(self.regular.read_text(), 'unrelated')
        self.assertEqual(config.read_text(), 'developer_instructions="keep"\n')

    def test_unowned_shadowed_and_redirected(self):
        self.override.write_text('   ')
        self.invoke('apply')
        self.override.write_text('now active')
        self.invoke('check', 1)
        self.invoke('apply', 1)
        self.invoke('restore')
        self.assertFalse(self.regular.exists())
        self.assertEqual(self.override.read_text(), 'now active')
        self.override.write_text(entry.instructions())
        self.invoke('apply', 1)
        self.override.unlink()
        self.regular.symlink_to(self.repo / 'AGENTS.md')
        self.invoke('apply', 1)
        os.environ['CODEX_HOME'] = str(self.repo)
        self.invoke('apply', 1)
        self.assertEqual(self.regular.read_text(), 'Existing team guidance\n')

    def test_k07_k08_k17_replay_real_prefix_not_model_behavior(self):
        f = self.fixture
        f.public()
        other = f.root / 'other'
        clone = f.root / 'clone'
        for target in (other, clone):
            git(self.repo, 'clone', '-q', self.repo, target)
        git(self.repo, 'remote', 'add', 'origin', self.repo)
        self.assertEqual(git(self.repo, 'remote', '-v'), git(clone, 'remote', '-v'))
        f.run_cli('apply', *f.team)
        f.run_cli('apply', '--project', 'another', '--owner', 'bob', '--personal', 'AGENTS.md', cwd=other)
        f.confirm()
        before = [binding.snapshot(p) for p in (self.repo, self.tree, clone)]
        self.invoke('apply')
        self.assertNotIn(binding.PRIVATE, self.regular.read_text())
        for cwd in (self.repo, self.tree / 'sub', other, clone):
            resolution = self.lookup(cwd, 'resolve')
            if cwd == clone:
                self.assertEqual(resolution['status'], 'not_configured')
                self.assertFalse({'project', 'sources', 'drafts', 'capture_guidance'} & resolution.keys())
                self.assertEqual(f.run_cli('resolve', audit=True, cwd=clone), resolution)
                public = f.run_cli('read', '--repo', clone, *binding.IDENTITY, cwd=clone, audit=True,
                                   tool=binding.TOOLS / 'project_knowledge.py')
                self.assertIn('Old', public['content']['Conclusion'])
                self.assertEqual(f.query(repo=clone, code=1)['status'], 'missing')
                continue
            self.assertEqual(resolution['project'], 'another' if cwd == other else 'sample')
            index = self.lookup(cwd, 'discover', '--dimension', 'SECURITY')
            item = index['items'][0]
            flags = ('--source', item['source'], '--id', item['id'], '--revision', item['revision'])
            read = self.lookup(cwd, 'read', *flags)
            self.assertTrue(read['complete'])
            self.assertIn('Async', read['content']['Exceptions'])
            self.assertEqual(binding.PRIVATE in read['content']['Conclusion'], cwd != other)
            invalid = self.lookup(cwd, 'check', *flags, '--entrypoint', 'public', '--environment', 'test',
                                  '--evidence', json.dumps(read['content']['Preconditions']), expected=1)
            self.assertEqual((invalid['status'], invalid['reason'], invalid['reusable']),
                             ('invalid_input', 'environment_in_evidence', False))
            self.assertIn('--environment', invalid['review'])
            for malformed in ('{"observed":["rule"]}', '{"gate":"a","gate":"b"}', '{'):
                invalid = self.lookup(cwd, 'check', *flags, '--entrypoint', 'public',
                                      '--environment', 'test', '--evidence', malformed, expected=1)
                self.assertEqual((invalid['status'], invalid['reason'], invalid['reusable']),
                                 ('invalid_input', 'invalid_evidence', False))
                self.assertIn('--evidence', invalid['review'])
            for route in ('public', 'async'):
                check = self.lookup(cwd, 'check', *flags, '--entrypoint', route, '--environment', 'test',
                                    '--evidence', '{"gateway":"enabled"}')
                self.assertEqual(check['reusable'], route == 'public')
        f.shared.rename(f.root / 'moved')
        self.assertEqual(self.lookup(self.tree, 'resolve', expected=1)['status'], 'inaccessible')
        self.assertEqual(before, [binding.snapshot(p) for p in (self.repo, self.tree, clone)])
        self.assertFalse(binding.snapshot(f.drafts))

    def test_k09_synthetic_resolve_delivery(self):
        # Substitute only the forthcoming resolver field in a disposable reviewed CLI.
        substitute = self.fixture.root / 'trusted copy' / 'knowledge_binding.py'
        substitute.parent.mkdir()
        guidance = 'On reusable corrections run capture in the authorized inbox.'
        substitute.write_text(f"""
import sys, subprocess, json
result = json.loads(subprocess.check_output([sys.executable, '-BEs', {str(binding.CLI)!r}, *sys.argv[1:]]))
if 'draft' in result.get('access', []):
    result['capture_guidance'] = {guidance!r}
print(json.dumps(result))
""")
        with patch.object(entry, 'BINDING', substitute):
            entry.manage('apply', self.home)
        self.assertNotIn(guidance, self.regular.read_text())
        self.assertNotIn('capture_guidance', self.lookup(self.tree, 'resolve'))
        self.fixture.run_cli('apply', *self.fixture.team)
        self.assertEqual(self.lookup(self.tree, 'resolve')['capture_guidance'], guidance)
        self.fixture.run_cli('apply', *binding.BASE, '--team', self.fixture.shared, '--revision', '1')
        self.assertNotIn('capture_guidance', self.lookup(self.tree, 'resolve'))


if __name__ == '__main__':
    unittest.main()
