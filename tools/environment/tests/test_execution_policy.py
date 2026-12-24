"""Offline execution-policy contracts. All checkouts and owner records are disposable."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ENV = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ENV))
import context_declaration
import execution_policy as policy

SECRET = 'synthetic-secret-never-echo'
EXPIRY = '2099-01-01T00:00:00Z'
SCOPE = dict(environment='sandbox', tier='test', account_ref='account-a', service='service-a',
             model='model-x', target='example-api', operation='generate', effects=['paid'], cleanup=None)
TASK = dict(dimension='money', unit='CNY', scope='task', amount='20')
ATTEMPT = dict(TASK, scope='attempt', amount='2')
GRANT = dict(id='private-marker-a', scope=SCOPE, expires_at=EXPIRY, limits=[ATTEMPT, TASK])


def git(repo, *args):
    return subprocess.run(['git', '-C', str(repo), *map(str, args)], text=True,
                          capture_output=True, check=True).stdout.strip()


class PolicyFixture(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        home = self.root / 'home'
        home.mkdir()
        env = patch.dict(os.environ, dict(HOME=str(home), PATH=os.environ['PATH'], GIT_CONFIG_NOSYSTEM='1',
                                          EXAMPLE_SECRET=SECRET, LC_ALL='C'), clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.repo = self.root / 'example'
        self.repo.mkdir()
        git(self.repo, 'init', '-q')
        # Checkout-isolation tests snapshot .git too. A detached maintenance
        # process after the fixture commit can create or remove maintenance.lock.
        git(self.repo, 'config', 'maintenance.auto', 'false')
        (self.repo / 'SECURITY.md').write_text('Use execution_policy.py query with the selected checkout.')
        git(self.repo, 'add', 'SECURITY.md')
        git(self.repo, '-c', 'user.name=Fixture', '-c', 'user.email=test@example.org', 'commit', '-qm', 'guide')
        self.store = policy.state_dir()

    def cli(self, action, payload=None, *, repo=None, code=0, revision=None, approved=False, project='sample'):
        cmd = [sys.executable, '-B', str(ENV / 'execution_policy.py'), action, '--project', project]
        if approved:
            cmd.append('--approved')
        if revision is not None:
            cmd.extend(['--revision', str(revision)])
        p = subprocess.run(cmd, cwd=repo or self.repo, input=json.dumps(payload), text=True, capture_output=True)
        self.assertNotIn(SECRET, p.stdout + p.stderr)
        self.assertEqual(p.returncode, code, p.stdout + p.stderr)
        self.assertEqual(p.stderr, '')
        return json.loads(p.stdout)

    def confirm(self, grant=GRANT, **kwargs):
        return self.cli('confirm', grant, approved=True, **kwargs)

    def query(self, scope=SCOPE, **kwargs):
        return self.cli('query', dict(scope=scope), **kwargs)

    def snapshot(self):
        return {p: (p.stat().st_mtime_ns, p.read_bytes() if p.is_file() else None)
                for p in Path.home().rglob('*')}


class ExecutionPolicy(PolicyFixture):
    def test_e01_preferences_override_reuse_expire_and_revoke(self):
        before = self.snapshot()
        self.assertEqual(self.query(code=1)['status'], 'missing')
        self.assertEqual(self.cli('show')['grants'], [])
        self.assertEqual(self.cli('confirm', GRANT, code=1)['status'], 'confirmation_required')
        self.assertEqual(self.snapshot(), before)
        pref = [dict(TASK, amount='9')]
        self.cli('prefer', pref, approved=True)
        denial = self.query(code=1)
        self.assertFalse(denial['matched'])
        self.assertEqual(denial['suggestions'], pref)
        original = self.confirm()
        self.assertEqual(original['limits'][1]['amount'], '20')
        before = self.snapshot()
        self.assertEqual(self.confirm(), original)
        self.assertEqual(self.query()['revision'], original['revision'])
        self.assertEqual(self.cli('show')['grants'][0]['decision']['source'], GRANT['id'])
        self.assertEqual(self.snapshot(), before)
        with patch.object(policy.io, 'utc_iso', return_value=EXPIRY):
            selected = policy.Policy(self.repo, 'sample')
            selected.load()
            self.assertEqual(selected.query(dict(scope=SCOPE))['status'], 'expired')
        revoked = self.cli('revoke', dict(id=GRANT['id']), revision=1, approved=True)
        self.assertEqual(revoked['revision'], 2)
        self.assertEqual(self.query(code=1)['status'], 'revoked')
        self.assertEqual(self.confirm(code=1)['status'], 'revoked')

    def test_e02_e08_only_owner_scope_no_knowledge_required(self):
        (self.repo / 'SECURITY.md').unlink()
        self.confirm()
        self.assertTrue(self.query()['matched'])
        for name in ('SECURITY.md', 'draft.json', 'receipt.json', 'synced-memory.json'):
            (self.repo / name).write_text(json.dumps(dict(GRANT, scope=dict(SCOPE, account_ref='account-b'))))
        for key, value in [('account_ref', 'account-b'), ('target', 'other'), ('operation', 'list'),
                           ('model', 'model-y'), ('environment', 'test2'), ('service', 'service-b'),
                           ('effects', []), ('tier', 'production')]:
            with self.subTest(key=key):
                self.assertEqual(self.query(dict(SCOPE, **{key: value}), code=1)['gaps'], [key])
        self.assertTrue(self.query()['matched'])
        extra = dict(SCOPE, effects=['temporary_write', 'paid'], cleanup='scratch', isolation_ref='isolated')
        self.assertIn('effects', self.query(extra, code=1)['gaps'])
        self.assertEqual(self.query(project='other', code=1)['status'], 'conflict')
        self.assertEqual(self.confirm(dict(GRANT, secret=SECRET), code=2)['status'], 'invalid')
        self.assertEqual(self.query(dict(SCOPE, api_key=SECRET), code=2)['status'], 'invalid')
        self.assertTrue(all(SECRET.encode() not in data for _, data in self.snapshot().values() if data))

    def test_e02_production_and_temporary_cleanup(self):
        prod = dict(SCOPE, tier='production', environment='live', operation='list', effects=[])
        self.assertFalse(self.query(prod, code=1)['matched'])
        self.confirm(dict(GRANT, scope=prod, limits=[]))
        self.assertTrue(self.query(prod)['matched'])
        for scope in (dict(prod, effects=['write']), dict(prod, effects=['temporary_write']),
                      dict(SCOPE, effects=['irreversible']), dict(SCOPE, effects=['write'])):
            self.assertEqual(self.query(scope, code=1)['status'], 'separate_confirmation')
            self.assertEqual(self.confirm(dict(GRANT, scope=scope), code=1)['status'], 'separate_confirmation')
        temp = dict(SCOPE, effects=['temporary_write'], cleanup='scratch', operation='create')
        self.assertEqual(self.confirm(dict(GRANT, scope=temp), code=2)['gaps'], ['isolation_ref'])
        temp['isolation_ref'] = 'isolated-namespace'
        self.confirm(dict(GRANT, id='temporary', scope=temp, limits=[]))
        cleanup = dict(run='r1', created_by_run='r1', namespace='scratch', resource='test-object')
        self.assertEqual(self.cli('query', dict(scope=temp, cleanup_request=cleanup))['cleanup'], 'scratch')
        for change in (dict(created_by_run='r2'), dict(namespace='shared')):
            denied = self.cli('query', dict(scope=temp, cleanup_request=dict(cleanup, **change)), code=1)
            self.assertEqual(denied['gaps'], ['cleanup_ownership'])

    def test_e09_startup_observations_never_authorize(self):
        original = self.confirm()
        before = self.snapshot()
        for status in ('available', 'unknown', 'insufficient'):
            startup = dict(identityRef='account-a', quota=status)
            evidence, blocker = context_declaration.startup_binding(dict(startupContext=startup))
            self.assertEqual(evidence['quota']['supplied_status'], status)
            self.assertEqual(bool(blocker), status == 'insufficient')
            self.assertEqual(self.query()['source'], original['source'])
            self.assertFalse(self.query(dict(SCOPE, account_ref='account-b'), code=1)['matched'])
        self.assertEqual(self.snapshot(), before)

    def test_e09_private_source_drift_and_stale_snapshot(self):
        original = self.confirm()
        base = self.store / original['binding']
        event, = base.glob('*.json')
        self.assertEqual(event.stat().st_mode & 0o777, 0o600)
        saved = event.read_bytes()
        event.chmod(0)
        self.assertEqual(self.query(code=1)['status'], 'unreadable')
        event.chmod(0o600)
        event.write_bytes(b'invalid ' + SECRET.encode())
        self.assertEqual(self.query(code=1)['status'], 'unreadable')
        event.write_bytes(saved)
        self.cli('revoke', dict(id=GRANT['id']), approved=True, revision=1)
        event.write_bytes(saved)  # Even the newest mtime does not win.
        self.assertEqual(self.query(code=1)['status'], 'revoked')
        self.assertEqual(self.cli('change', GRANT, approved=True, revision=1, code=1)['gaps'], ['revision'])
        latest = sorted(base.glob('*.json'))[-1]
        latest.write_bytes(saved)
        self.assertEqual(self.query(code=1)['status'], 'conflict')

    def test_e09_external_observation_is_separate_and_scoped(self):
        result = self.query(code=1)
        path = self.store / result['binding'] / 'quotas' / (result['external_quota']['key'] + '.json')
        for directory in [self.store, path.parent.parent, path.parent]:
            directory.mkdir(parents=True, mode=0o700)
        target = {k: SCOPE[k] for k in ('tier', 'environment', 'account_ref', 'service', 'model')}
        quota = dict(version=1, owner=os.getuid(), project='sample', binding=result['binding'], target=target,
                     revision='v1', source='provider', expires_at=EXPIRY,
                     remaining=[dict(TASK, service='service-a', scope='external', amount='1')])
        path.write_text(json.dumps(quota))
        path.chmod(0o600)
        self.assertEqual(self.query(code=1)['external_quota']['status'], 'observed')
        self.confirm()
        self.assertEqual(self.cli('show')['grants'][0]['grant']['quota_ref'], 'provider')
        self.assertEqual(self.query()['external_quota']['remaining'], quota['remaining'])
        self.assertEqual(self.query(dict(SCOPE, account_ref='account-b'), code=1)['external_quota']['status'],
                         'unknown')
        for change, expected in [(dict(owner=-1), 'conflict'), (dict(version=2), 'conflict'),
                                 (dict(target={}), 'conflict'), (dict(source='other'), 'conflict'),
                                 (dict(expires_at='2000-01-01T00:00:00Z'), 'expired')]:
            path.write_text(json.dumps(dict(quota, **change)))
            self.assertEqual(self.query(code=1)['status'], expected)
        path.unlink()
        self.assertEqual(self.query(code=1)['gaps'], ['external_quota'])
        self.assertEqual(self.cli('change', GRANT, approved=True, revision=1, code=1)['gaps'], ['external_quota'])

    def test_e12_linked_checkout_and_independent_clone(self):
        worktree = self.root / 'linked'
        clone = self.root / 'independent' / self.repo.name
        git(self.repo, 'worktree', 'add', '-q', '--detach', worktree)
        git(self.repo, 'clone', '-q', '--no-local', self.repo, clone)
        git(self.repo, 'remote', 'add', 'origin', self.repo)
        self.assertEqual(git(self.repo, 'remote', 'get-url', 'origin'), git(clone, 'remote', 'get-url', 'origin'))
        self.assertEqual(git(worktree, 'rev-parse', 'HEAD'), git(clone, 'rev-parse', 'HEAD'))
        self.assertIn('execution_policy.py query', (clone / 'SECURITY.md').read_text())
        self.cli('prefer', [TASK], approved=True)
        self.assertEqual(self.query(repo=worktree, code=1)['suggestions'], [TASK])
        original = self.confirm()
        before = self.snapshot()
        self.assertEqual(self.query(repo=worktree)['binding'], original['binding'])
        self.assertEqual(self.confirm(repo=worktree), original)
        missing = self.query(repo=clone, code=1)
        self.assertEqual(missing['status'], 'missing')
        self.assertNotIn(GRANT['id'], json.dumps(self.cli('show', repo=clone)))
        self.assertNotEqual(missing['binding'], original['binding'])
        self.assertEqual(before, self.snapshot())
        shutil.copytree(self.store / original['binding'], self.store / missing['binding'])
        self.assertEqual(self.query(repo=clone, code=1)['status'], 'conflict')
        self.assertTrue(self.query()['matched'])

    def test_e13_shared_total_service_cap_revision_and_unrelated_grant(self):
        first = self.confirm()
        scope_b = dict(SCOPE, account_ref='account-b', service='service-b', model='model-b')
        grant_b = dict(GRANT, id='b', scope=scope_b, limits=[TASK, TASK])
        second = self.confirm(grant_b)
        self.assertEqual(second['limits'], [first['limits'][1]])
        cap = dict(TASK, amount='1', scope='service', service='service-b')
        changed = self.cli('change', dict(grant_b, limits=[TASK, cap]), approved=True, revision=2)
        self.assertEqual(changed['revision'], 3)
        self.assertEqual(changed['limits'][1], second['limits'][0])
        self.assertEqual(changed['limits'][0]['service'], 'service-b')
        self.assertEqual(self.query()['limits'], first['limits'])
        self.assertEqual(self.query()['revision'], 1)
        other_model = dict(scope_b, model='another-model')
        count = dict(TASK, dimension='requests', unit='request', amount='3')
        inherited = self.confirm(dict(GRANT, id='c', scope=other_model, limits=[count]))
        self.assertEqual(inherited['limits'][:2], changed['limits'])
        self.assertEqual(inherited['limits'][2]['constraint_id'], 'task:requests')
        self.assertEqual(self.query()['policy_revision'], 4)
        self.cli('revoke', dict(id='b'), approved=True, revision=3)
        self.assertTrue(self.query()['matched'])
        self.assertEqual(self.query(scope_b, code=1)['status'], 'revoked')

    def test_e09_source_ownership_and_redirects(self):
        original = self.confirm()
        base = self.store / original['binding']
        path, = base.glob('*.json')
        copied = self.root / 'copy'
        path.rename(copied)
        path.symlink_to(copied)
        self.assertEqual(self.query(code=2)['status'], 'unreadable')
        with patch.dict(os.environ, {'GIT_DIR': str(self.repo / '.git')}):
            self.assertEqual(self.query(code=1)['gaps'], ['git_environment'])

    def test_e13_counts_only_and_no_empty_paid_authorization(self):
        self.assertEqual(self.confirm(dict(GRANT, limits=[]), code=2)['gaps'], ['limits.task'])
        count = dict(TASK, dimension='requests', unit='request', amount='3')
        receipt = self.confirm(dict(GRANT, limits=[count]))
        self.assertEqual(receipt['limits'], [dict(count, constraint_id='task:requests')])
        self.assertEqual(self.confirm(dict(GRANT, id='duplicate', limits=[count])), receipt)

    def test_e13_shared_ceiling_must_fit_existing_attempt_units_before_write(self):
        count = dict(TASK, dimension='requests', unit='request', amount='3')
        self.confirm(dict(GRANT, limits=[count, dict(ATTEMPT, unit='USD')]))
        original = self.query()
        before = self.snapshot()
        other = dict(GRANT, id='b', scope=dict(SCOPE, service='service-b'), limits=[TASK])
        self.assertEqual(self.confirm(other, code=1)['status'], 'conflict')
        self.assertEqual(self.query(), original)
        self.assertEqual(self.snapshot(), before)

        sibling = dict(GRANT, id='c', scope=dict(SCOPE, model='model-c'), limits=[count])
        current = self.confirm(sibling)
        before = self.snapshot()
        cap = dict(TASK, scope='service', service=SCOPE['service'])
        result = self.cli('change', dict(sibling, limits=[count, cap]), approved=True,
                          revision=current['revision'], code=1)
        self.assertEqual(result['gaps'], ['limits.unit'])
        self.assertEqual(self.snapshot(), before)

    def test_e13_ambiguous_and_inconsistent_limits(self):
        self.confirm()
        before = self.snapshot()
        for other in (dict(TASK, scope='daily'), dict(TASK, service='service-b'), dict(TASK, scope='service'),
                      dict(TASK, amount='50'), dict(TASK, unit='USD')):
            updated = dict(GRANT, id='b', scope=dict(SCOPE, service='service-b'), limits=[TASK, other])
            self.assertEqual(self.confirm(updated, code=1)['status'], 'conflict')
        self.assertEqual(self.confirm(dict(GRANT, id='other', scope=dict(SCOPE, service='service-b'),
                                           limits=[dict(TASK, amount='50')]), code=1)['status'], 'conflict')
        self.assertEqual(self.snapshot(), before)
        self.assertTrue(self.query()['matched'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
