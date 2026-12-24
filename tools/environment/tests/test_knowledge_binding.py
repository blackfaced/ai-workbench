"""Offline opt-in, checkout isolation and recovery. Only disposable repositories and HOME."""
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

import test_botmux_context as startup
import test_execution_policy as execution
from test_execution_policy import git
from test_project_knowledge import AUTH, DECL, ENTRY, IDENTITY, SOURCE


TOOLS = Path(__file__).resolve().parents[1]
CLI = TOOLS / 'knowledge_binding.py'
BASE = ('--project', 'sample', '--owner', 'maintainer')
PERSONAL = (*BASE, '--personal', 'AGENTS.md')
PRIVATE = 'PRIVATE_SYNTHETIC_281'


def snapshot(root):
    return {p.relative_to(root): p.read_bytes() if p.is_file() else None for p in root.rglob('*')}


def seed(source, marker):
    (source / '.aiwb').mkdir()
    (source / DECL).write_text(json.dumps(dict(lazyPolicy='complete', knowledgeSources=[
        dict(ref=SOURCE, entries=[ENTRY])])))
    (source / SOURCE).write_text(AUTH.replace('The gateway', marker + ' gateway'))


class BindingFixture(execution.PolicyFixture):
    def setUp(self):
        super().setUp()
        self.shared = self.root / 'private source'
        self.drafts = self.root / 'drafts'
        self.shared.mkdir(mode=0o700)
        self.drafts.mkdir(mode=0o700)
        self.team = (*BASE, '--team', self.shared, '--drafts', self.drafts)
        seed(self.shared, PRIVATE)
        (self.repo / 'AGENTS.md').write_text('Existing team guidance\n')
        (self.repo / 'routes.py').write_text('# fixture')
        (self.repo / 'sub').mkdir()
        (self.repo / 'sub/file').write_text('fixture')
        (self.repo / '.git/info/exclude').write_text('/.worktrees/\n/.aiwb/\n')
        self.commit()

    def commit(self):
        git(self.repo, 'add', '.')
        git(self.repo, '-c', 'user.name=Fixture', '-c', 'user.email=test@example.org',
            'commit', '-qm', 'fixture')

    def run_cli(self, *args, cwd=None, rc=0, tool=CLI, payload=None, audit=False):
        command = [sys.executable, '-B']
        if audit:
            command += ['-c', """
import runpy, sys
from pathlib import Path
forbidden = [Path(sys.argv[1]), Path(sys.argv[2])]
sys.argv = sys.argv[3:]
sys.path.insert(0, str(Path(sys.argv[0]).parent))
def guard(event, args):
    if event == 'open' and isinstance(args[0], str):
        assert not any(p in Path(args[0]).resolve().parents for p in forbidden), args[0]
sys.addaudithook(guard)
runpy.run_path(sys.argv[0], run_name='__main__')
""", self.shared, self.drafts]
        p = subprocess.run([*command, tool, *args], cwd=cwd or self.repo, text=True,
                           capture_output=True, input=json.dumps(payload), timeout=30)
        self.assertEqual(p.returncode, rc, p.stderr + p.stdout)
        return json.loads(p.stdout)

    def public(self):
        seed(self.repo, 'Old')
        (self.repo / 'AGENTS.md').write_text('Old guide ' + DECL)
        git(self.repo, 'add', '-f', DECL)
        self.commit()


class Binding(BindingFixture):
    def test_k05_branch_guide_and_authority_follow_checkout(self):
        self.public()
        old = self.repo / '.worktrees/old'
        git(self.repo, 'worktree', 'add', '-q', '-b', 'old', old)
        before = snapshot(old)
        self.run_cli('apply', *PERSONAL)
        for ref in ('AGENTS.md', SOURCE):
            file = self.repo / ref
            file.write_text(file.read_text().replace('Old', 'New'))
        self.commit()
        for root, marker in ((self.repo, 'New'), (old, 'Old')):
            selected = self.run_cli('resolve', cwd=root / 'sub')
            self.assertEqual(selected['checkout'], str(root))
            self.assertEqual(selected['differences'], [] if root == self.repo else ['AGENTS.md', SOURCE])
            self.assertIn(marker, (root / selected['guide']).read_text())
            self.assertIn(marker, self.run_cli('read', *IDENTITY, cwd=root)['content']['Conclusion'])
        self.assertEqual(snapshot(old), before)
        git(self.repo, 'rm', '--cached', SOURCE)
        self.assertEqual(self.run_cli('resolve', rc=1)['status'], 'inaccessible')

    def test_k06_no_team_changes_refresh_then_remove_worktree(self):
        trees = [self.repo, self.repo / '.worktrees/linked one', self.root / 'two']
        for tree in trees[1:]:
            git(self.repo, 'worktree', 'add', '-q', '--detach', tree)
        (self.repo / 'AGENTS.md').write_text('preserve dirty team instructions')
        (trees[1] / 'untracked').write_text('preserve')
        os.environ['GIT_OPTIONAL_LOCKS'] = '0'

        def state():
            return [(git(tree, 'status', '--porcelain'), git(tree, 'ls-files', '--stage'),
                     git(tree, 'rev-parse', 'HEAD'), snapshot(tree)) for tree in trees]

        before = state()
        self.run_cli('apply', *self.team)
        for marker in (PRIVATE, 'UPDATED'):
            if marker == 'UPDATED':
                body = self.shared / SOURCE
                body.write_text(body.read_text().replace(PRIVATE, marker))
            for tree in trees:
                result = self.run_cli('read', *IDENTITY, cwd=tree / 'sub')
                self.assertEqual(result['drafts'], str(self.drafts))
                self.assertIn(marker, result['content']['Conclusion'])
        self.assertEqual(state(), before)
        (trees[2] / 'routes.py').unlink()
        missing = self.run_cli('read', *IDENTITY, cwd=trees[2], rc=1)
        self.assertEqual(missing['missing'], ['routes.py'])
        git(trees[2], 'restore', 'routes.py')
        git(self.repo, 'worktree', 'remove', trees[2])
        for tree in trees[:2]:
            self.assertIn('UPDATED', self.run_cli('read', *IDENTITY, cwd=tree)['content']['Conclusion'])
        self.assertFalse(snapshot(self.drafts))

    def test_k08_clone_public_only_even_with_same_remote_and_name(self):
        self.public()
        clone = self.root / 'other' / self.repo.name
        git(self.repo, 'clone', '-q', self.repo, clone)
        git(self.repo, 'remote', 'add', 'origin', self.repo)
        self.assertEqual(git(self.repo, 'remote', '-v'), git(clone, 'remote', '-v'))
        self.assertEqual(git(self.repo, 'rev-parse', 'HEAD'), git(clone, 'rev-parse', 'HEAD'))
        self.confirm()
        self.assertEqual(self.run_cli('apply', *self.team)['binding'],
                         self.run_cli('show', '--project', 'sample', tool=TOOLS / 'execution_policy.py')['binding'])
        self.assertIn(PRIVATE, self.run_cli('read', *IDENTITY)['content']['Conclusion'])
        self.assertEqual(self.query(repo=clone, code=1)['status'], 'missing')
        self.assertIn(DECL, (clone / 'AGENTS.md').read_text())
        public = self.run_cli('read', '--repo', clone, *IDENTITY, cwd=clone, audit=True,
                              tool=TOOLS / 'project_knowledge.py')
        self.assertIn('Old', public['content']['Conclusion'])
        unrelated = self.root / 'example-suffix'
        git(self.repo, 'init', '-q', unrelated)
        git(unrelated, '-c', 'user.name=Fixture', '-c', 'user.email=test@example.org',
            'commit', '--allow-empty', '-qm', 'fixture')
        for root in (clone / 'sub', unrelated):
            for cmd in (['resolve'], ['discover'], ['read', *IDENTITY]):
                response = self.run_cli(*cmd, cwd=root, audit=True)
                self.assertEqual(response['status'], 'not_configured')
                self.assertFalse({'project', 'sources', 'drafts'} & response.keys())
                self.assertNotIn(PRIVATE, json.dumps(response))
        self.assertFalse(snapshot(self.drafts))

    def test_k08_two_devices_restore_drift_and_lost_access(self):
        home = Path.home()
        native = home / '.codex/config.toml'
        native.parent.mkdir()
        config = '[hooks]\nkeep=true\n[projects.example]\ntrust_level="trusted"\n'
        native.write_text(config)
        registered = self.run_cli('apply', *self.team)
        original = self.snapshot()
        self.assertFalse(self.run_cli('apply', *self.team)['changed'])
        self.assertEqual(self.snapshot(), original)
        os.environ['HOME'] = str(self.root / 'second')
        self.assertEqual(self.run_cli('resolve')['status'], 'not_configured')
        second = self.run_cli('apply', *BASE, '--team', self.shared)
        self.assertEqual(second['project'], registered['project'])
        self.assertEqual(second['access'], ['read'])
        self.assertIsNone(second['drafts'])
        os.environ['HOME'] = str(home)
        self.shared.chmod(0o755)
        self.assertEqual(self.run_cli('resolve', rc=1)['review'], str(self.shared))
        self.shared.chmod(0o700)
        self.assertEqual(self.run_cli('resolve')['drafts'], str(self.drafts))
        path = Path(registered['record'])
        path.write_text(path.read_text().replace('maintainer', 'edited'))
        edited = path.read_bytes()
        for command in [('restore', '--revision', '1'), ('apply', *self.team), ('disable',)]:
            refusal = self.run_cli(*command, rc=1)
            self.assertEqual(refusal['status'], 'conflict')
            self.assertEqual(refusal['review'], str(path))
            self.assertEqual(path.read_bytes(), edited)
        self.assertEqual(native.read_text(), config)

    def test_k08_refuse_private_paths_in_sibling_or_git_and_redirects(self):
        other = self.root / 'other'
        git(self.repo, 'worktree', 'add', '-q', '--detach', other)
        link = self.root / 'alias'
        link.symlink_to(self.shared)
        for folder in (self.repo / '.aiwb', other / '.aiwb', self.repo / '.git/private', link):
            if folder != link:
                folder.mkdir(mode=0o700)
                seed(folder, 'refused')
            for args in [('--team', folder), ('--team', self.shared, '--drafts', folder)]:
                self.assertEqual(self.run_cli('apply', *BASE, *args, rc=1)['status'], 'inaccessible')
        self.assertEqual(self.run_cli('resolve')['status'], 'not_configured')
        os.environ['GIT_DIR'] = str(self.repo / '.git')
        self.assertEqual(self.run_cli('resolve', cwd=other, rc=1)['status'], 'inaccessible')

    def test_k08_old_plan_cannot_reenable_after_disable(self):
        other = self.root / 'other'
        git(self.repo, 'worktree', 'add', '-q', '--detach', other)
        readonly = (*BASE, '--team', self.shared)
        first = self.run_cli('apply', *self.team, '--revision', '0')
        plan = self.run_cli('plan', *readonly)
        self.assertEqual(plan['revision'], first['revision'])
        self.run_cli('disable', cwd=other)
        before = self.snapshot()
        for flags in [[], ['--revision', str(plan['revision'])]]:
            self.assertEqual(self.run_cli('apply', *readonly, *flags, rc=1)['status'], 'conflict')
        self.assertEqual(self.run_cli('resolve')['status'], 'not_configured')
        self.assertEqual(before, self.snapshot())
        fresh = self.run_cli('plan', *readonly)
        self.run_cli('apply', *readonly, '--revision', str(fresh['revision']))
        self.assertEqual(self.run_cli('resolve', cwd=other)['access'], ['read'])

    def test_k16_knowledge_only_plan_apply_subdir_full_check_disable_restore(self):
        self.assertEqual(self.run_cli('resolve')['status'], 'not_configured')
        draft = self.shared / SOURCE
        draft.write_text(draft.read_text().replace('confirmed', 'draft'))
        self.assertFalse(self.snapshot())
        plan = self.run_cli('plan', *self.team)
        self.assertEqual([plan['owner'], plan['sources'], plan['revision']], ['maintainer', [SOURCE], 0])
        self.assertFalse(self.snapshot())
        draft.write_text(draft.read_text().replace('draft', 'confirmed'))
        self.run_cli('apply', *self.team)
        other = self.repo / '.worktrees/ide'
        git(self.repo, 'worktree', 'add', '-q', '--detach', other)
        before = self.snapshot()
        cwd = other / 'sub'
        index = self.run_cli('discover', '--cwd', cwd, '--dimension', 'SECURITY')
        self.assertEqual(index['checkout'], str(other))
        item = index['items'][0]
        args = (*IDENTITY, '--revision', item['revision'])
        self.assertTrue(self.run_cli('read', *args, cwd=cwd)['complete'])
        check = self.run_cli('check', *args, '--entrypoint', 'public', '--environment', 'test',
                             '--evidence', '{"gateway":"enabled"}', cwd=cwd)
        self.assertTrue(check['reusable'])
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.run_cli('disable')['revision'], 2)
        self.assertEqual(self.run_cli('resolve', cwd=cwd)['status'], 'not_configured')
        self.assertEqual(self.run_cli('restore', '--revision', '1', rc=1)['status'], 'conflict')
        self.run_cli('restore', '--revision', '2')
        self.assertEqual(self.run_cli('resolve', cwd=cwd)['status'], 'ok')

    def test_k17_private_startup_and_policy_are_independent(self):
        fixture = startup.Startup()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        os.environ.update(fixture.env)
        self.repo = fixture.repo
        self.confirm()
        self.assertTrue(self.query()['matched'])
        if sys.version_info >= (3, 11):
            launch = fixture.run_gate('--check-cwd', str(self.repo))
            self.assertEqual(launch.returncode, 0, launch.stderr)
        else:
            # On older Python an unavailable TOML parser must still block independently.
            (self.repo / '.codex').mkdir()
            (self.repo / '.codex/config.toml').write_text('key = "preserve"')
        plan = fixture.read_only_startup(self.repo)
        if sys.version_info >= (3, 11):
            self.assertEqual(plan.returncode, 0, plan.stderr)
        elif plan.returncode:
            self.assertEqual(json.loads(plan.stdout)['reason'], 'renderer_refused_plan')
        before = snapshot(self.repo)
        self.run_cli('apply', *self.team)
        self.assertEqual(plan.stdout, fixture.read_only_startup(self.repo).stdout)
        self.assertEqual(before, snapshot(self.repo))
        self.shared.rename(self.root / 'moved')
        self.assertEqual(self.run_cli('resolve', rc=1)['review'], str(self.shared))
        self.assertEqual(plan.stdout, fixture.read_only_startup(self.repo).stdout)
        self.cli('revoke', dict(id=execution.GRANT['id']), revision=1, approved=True)
        self.assertEqual(self.query(code=1)['status'], 'revoked')
        fixture.decl.write_text('changed pinned configuration')
        blocked = fixture.read_only_startup(self.repo)
        self.assertNotEqual(blocked.returncode, 0)
        self.assertIn('registered source drift', json.loads(blocked.stdout)['reason'])


if __name__ == '__main__':
    unittest.main()
