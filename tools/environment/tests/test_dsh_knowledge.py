"""Offline DSH instruction management and Git binding. No DSH installation needed."""
import json
import os
from pathlib import Path
import shlex
import subprocess
import unittest

import test_knowledge_binding as binding
from test_execution_policy import git
from test_project_knowledge import DECL, IDENTITY, SOURCE
import dsh_knowledge as dsh


class Fixture(binding.execution.PolicyFixture):
    run_cli = binding.Binding.run_cli
    commit = binding.Binding.commit
    public = binding.Binding.public

    def setUp(self):
        super().setUp()
        self.shared = self.root / 'private'
        self.drafts = self.root / 'drafts'
        self.shared.mkdir(mode=0o700)
        self.drafts.mkdir(mode=0o700)
        binding.seed(self.shared, binding.PRIVATE)
        self.team = (*binding.BASE, '--team', self.shared, '--drafts', self.drafts)
        (self.repo / 'AGENTS.md').write_text('Existing guidance')
        (self.repo / 'routes.py').write_text('# fixture')
        (self.repo / 'sub').mkdir()
        (self.repo / 'sub/file').write_text('fixture')
        (self.repo / '.git/info/exclude').write_text('/.worktrees/\n')
        self.home = self.root / 'harness home'
        self.shared_agents = self.root / 'shared agents'
        self.home.mkdir()
        self.shared_agents.mkdir()
        os.environ.update(DSH_HOME=str(self.home), DSH_AGENTS_HOME=str(self.shared_agents))
        self.target = self.home / 'AGENTS.md'
        self.target.write_bytes(b'DSH_USER_KEEP\r\n')
        self.other = self.shared_agents / 'AGENTS.md'
        self.other.write_text('SHARED_KEEP')
        self.profile = self.home / 'profiles/desktop'
        self.profile.mkdir(parents=True)
        (self.profile / 'cordis.patch.yml').write_text('# unrelated\n[]\n')

    def manage(self, *args, rc=0):
        return self.run_cli(*args, tool=Path(dsh.__file__), rc=rc)

    def projects(self):
        self.public()
        self.link = self.repo / '.worktrees/linked tree'
        git(self.repo, 'worktree', 'add', '-q', '--detach', self.link)
        self.clone = self.root / 'clone'
        self.b = self.root / 'second'
        for cwd in (self.clone, self.b):
            git(self.repo, 'clone', '-q', self.repo, cwd)
        git(self.repo, 'remote', 'add', 'origin', self.repo)
        (self.b / 'AGENTS.md').write_text('SECOND_TEAM_GUIDE')
        self.second = self.root / 'second source'
        self.second.mkdir(mode=0o700)
        binding.seed(self.second, 'SECOND_PRIVATE')
        self.run_cli('apply', *self.team)
        self.run_cli('apply', '--project', 'second', '--owner', 'maintainer', '--team', self.second, cwd=self.b)


class Discovery(Fixture):
    def test_k06_install_once_restore_preserves_edits_profile_and_team(self):
        before = [binding.snapshot(p) for p in (self.repo, self.shared_agents, self.profile)]
        original = self.target.read_bytes()
        proposal = self.manage()
        self.assertEqual(self.target.read_bytes(), original)
        self.assertFalse(Path(proposal['receipt']).exists())
        self.manage('check', rc=1)
        saved = self.manage('apply')
        self.assertEqual(Path(saved['backup']).read_bytes(), original)
        self.assertEqual(self.target.read_bytes(), proposal['block'].encode() + original)
        self.assertFalse(self.manage('apply')['changed'])
        self.assertFalse(self.manage('check')['changed'])
        self.target.write_bytes(self.target.read_bytes() + b'new edit')
        self.manage('restore')
        self.assertEqual(self.target.read_bytes(), original + b'new edit')
        self.assertEqual([binding.snapshot(p) for p in (self.repo, self.shared_agents, self.profile)], before)

    def test_k08_budget_shared_home_and_ownership(self):
        before = self.target.read_bytes()
        self.manage('apply', '--max-source-bytes', '100', rc=1)
        self.other.write_text('界' * 21500)
        self.manage('apply', rc=1)
        self.assertEqual(self.target.read_bytes(), before)
        self.other.write_text('ok')
        os.environ['CODEX_HOME'] = str(self.root / 'custom codex')
        for directory in (self.repo, self.shared_agents, Path.home() / '.agents', Path.home() / '.codex',
                          Path(os.environ['CODEX_HOME'])):
            directory.mkdir(exist_ok=True)
            before = binding.snapshot(directory)
            os.environ['DSH_HOME'] = str(directory)
            self.manage('apply', rc=1)
            self.assertEqual(binding.snapshot(directory), before)
        os.environ['DSH_HOME'] = str(self.home)
        self.target.unlink()
        self.target.symlink_to(self.other)
        self.manage('apply', rc=1)
        self.target.unlink()
        self.target.write_text(dsh.instructions())
        self.manage('apply', rc=1)
        self.target.unlink()
        self.manage('apply')
        self.manage('restore')
        self.assertFalse(self.target.exists())
        self.assertEqual(self.other.read_text(), 'ok')

    def test_k17_user_edits_and_receipt_drift(self):
        receipt = Path(self.manage('apply')['receipt'])
        original = self.target.read_text()
        dirty = original.replace('resolve', 'edited')
        self.target.write_text(dirty)
        for action in ('apply', 'check', 'restore'):
            self.manage(action, rc=1)
            self.assertEqual(self.target.read_text(), dirty)
        self.target.write_text(original)
        receipt.write_text('{}')
        self.manage('restore', rc=1)
        self.assertEqual(self.target.read_text(), original)

    def test_k07_k08_k09_current_command_and_private_isolation(self):
        self.projects()
        self.confirm()
        before = [binding.snapshot(p) for p in (self.link, self.clone, self.b)]
        self.manage('apply')
        block = self.target.read_text()
        self.assertIn('capture_guidance', block)
        self.assertNotIn(binding.PRIVATE, block)
        self.assertNotIn(str(self.drafts), block)
        command = shlex.split(block.split('`')[1])
        for cwd, name, marker in ((self.link / 'sub', 'sample', binding.PRIVATE),
                                  (self.b, 'second', 'SECOND_PRIVATE'), (self.clone, None, None)):
            result = subprocess.run(command, cwd=cwd, capture_output=True, text=True, check=True)
            actual = json.loads(result.stdout)
            self.assertEqual(actual.get('project'), name)
            self.assertEqual(actual['checkout'], str(self.link if name == 'sample' else cwd))
            if name:
                item = self.run_cli('discover', '--dimension', 'SECURITY', cwd=cwd)['items'][0]
                selected = (*IDENTITY, '--revision', item['revision'])
                content = self.run_cli('read', *selected, cwd=cwd)['content']
                self.assertIn(marker, content['Conclusion'])
                self.assertIn('Direct connections', content['Exceptions'])
                check = self.run_cli('check', *selected, '--entrypoint', 'public', '--environment', 'test',
                                     '--evidence', '{"gateway":"enabled"}', cwd=cwd)
                self.assertTrue(check['reusable'])
                continue
            self.assertEqual(actual['status'], 'not_configured')
            self.assertFalse({'sources', 'drafts', 'capture_guidance'} & actual.keys())
            for op in ('resolve', 'discover'):
                self.assertEqual(self.run_cli(op, cwd=cwd, audit=True)['status'], 'not_configured')
            self.assertIn(DECL, (cwd / 'AGENTS.md').read_text())
            read = self.run_cli('read', '--repo', cwd, *IDENTITY, tool=binding.TOOLS / 'project_knowledge.py',
                                cwd=cwd, audit=True)
            self.assertIn('Old', read['content']['Conclusion'])
            self.assertEqual(self.query(repo=cwd, code=1)['status'], 'missing')
        self.assertFalse(binding.snapshot(self.drafts))
        self.assertEqual([binding.snapshot(p) for p in (self.link, self.clone, self.b)], before)
        (self.shared / SOURCE).unlink()
        self.assertEqual(self.run_cli('resolve', cwd=self.link, rc=1)['status'], 'inaccessible')
        self.assertEqual(self.manage('check')['status'], 'configured')


if __name__ == '__main__':
    unittest.main()
