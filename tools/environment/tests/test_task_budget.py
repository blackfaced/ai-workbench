"""Offline task metering across fresh CLI processes and isolated Git checkouts."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
import subprocess
import sys
import threading
import unittest

sys.dont_write_bytecode = True
from test_execution_policy import ENV, EXPIRY, GRANT, SCOPE, SECRET, TASK, PolicyFixture, git

COUNT = dict(dimension='requests', unit='request', scope='task', amount='3')
B = dict(SCOPE, service='service-b', model='model-b', account_ref='account-b')
OUTPUTS = dict(dimension='outputs', unit='item', scope='task', amount='6')


def money(amount):
    return dict(money=dict(unit='CNY', amount=str(amount)))


def row(result, key='task:money'):
    match, = [i for i in result['limits'] if i['constraint_id'] == key]
    return match


class TaskBudget(PolicyFixture):
    def meter(self, action, payload=None, *, task='job', agent='agent', repo=None, code=0, barrier=None):
        cmd = [sys.executable, '-B', str(ENV / 'task_budget.py'), action,
               '--project', 'sample', '--agent', agent, '--task', task]
        with subprocess.Popen(cmd, cwd=repo or self.repo, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True) as proc:
            if barrier:
                barrier.wait(timeout=20)
            out, err = proc.communicate(json.dumps(payload), timeout=30)
        self.assertNotIn(SECRET, out + err)
        self.assertIn(proc.returncode, code if isinstance(code, tuple) else (code,), out + err)
        self.assertEqual(err, '')
        result = json.loads(out)
        self.assertEqual(result['allowed'], proc.returncode == 0 and action in ('check', 'reserve'))
        return result

    def request(self, name, upper=None, scope=SCOPE, *, action='reserve', **kwargs):
        return self.meter(action, dict(attempt=name, upper=upper or {}, scope=scope), **kwargs)

    def receipt(self, name, state, actual=None, **kwargs):
        payload = dict(attempt=name, state=state, evidence='proof-' + state)
        if actual is not None:
            payload['actual'] = actual
        return self.meter('receipt', payload, **kwargs)

    def begin(self, *limits):
        self.confirm(dict(GRANT, limits=list(limits)))
        self.meter('start')

    def spend(self, amount, **kwargs):
        self.request('first', money(amount), **kwargs)
        self.receipt('first', 'settled', money(amount), **kwargs)

    def test_e03_linked_recovery_independent_tasks_attempt_and_retry(self):
        self.begin(*GRANT['limits'])
        self.assertEqual(self.request('large', money(3), code=1)['gaps'], ['attempt:money'])
        for n in range(10):
            name = 'batch-' + str(n)
            self.request(name, money(2))
            self.receipt(name, 'settled', money(2 if n < 9 else 1))
        linked = self.root / 'linked'
        git(self.repo, 'worktree', 'add', '-q', '--detach', linked)
        for action in ('check', 'reserve'):
            result = self.request('retry', money(2), repo=linked, action=action, code=1)
            self.assertEqual(result['gaps'], ['task:money'])
            self.assertEqual(row(result)['remaining'], '1')
        for identity in (dict(task='other'), dict(agent='other')):
            self.meter('start', **identity)
            self.assertEqual(row(self.request('batch-0', money(2), **identity))['remaining'], '18')
            self.receipt('batch-0', 'settled', money(2), **identity)
            self.assertEqual(row(self.meter('summary', **identity))['confirmed'], '2')
        self.assertEqual(row(self.meter('summary'))['confirmed'], '19')

    def test_e03_e04_unverified_identity_and_corrupt_or_missing_usage(self):
        self.begin(COUNT)
        self.request('one')
        for kwargs in (dict(agent='lost'), dict(task='unknown')):
            self.assertEqual(self.request('two', code=1, **kwargs)['status'], 'unverified')
        self.assertEqual(self.meter('start', code=1)['status'], 'duplicate')
        path, = self.store.rglob('usage.json')
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        saved = json.loads(path.read_text())
        path.write_text(json.dumps(dict(saved, attempts={})))
        self.assertEqual(self.request('two', code=1)['status'], 'unverified')
        path.unlink()
        self.assertEqual(self.meter('summary', code=1)['status'], 'unverified')
        self.assertEqual(self.request('two', code=1)['status'], 'unverified')
        self.assertEqual(self.meter('start', code=1)['status'], 'duplicate')
        self.assertFalse(path.exists())

    def test_e04_e14_counts_only_and_final_slot(self):
        self.begin(COUNT)
        for name in ('one', 'retry'):
            self.request(name)
            self.receipt(name, 'sent')
        held = row(self.request('cancel'), 'task:requests')
        self.assertEqual((held['confirmed'], held['reserved'], held['remaining'], held['exhausted']),
                         ('2', '1', '0', False))
        self.meter('receipt', dict(attempt='cancel', state='unsent'), code=2)
        self.request('third', code=1)
        released = self.receipt('cancel', 'unsent')
        self.assertEqual(row(released, 'task:requests')['remaining'], '1')
        self.request('third')
        sent = self.receipt('third', 'sent')
        used = row(sent, 'task:requests')
        self.assertEqual((used['confirmed'], used['reserved'], used['exhausted']), ('3', '0', True))
        self.assertEqual(self.receipt('third', 'sent'), sent)
        self.receipt('third', 'unsent', code=1)
        self.assertEqual(self.request('fourth', code=1)['gaps'], ['task:requests'])
        self.assertEqual(row(self.receipt('third', 'pending'), 'task:requests')['confirmed'], '3')

    def test_e04_independent_dimensions_and_unknown_price(self):
        tokens = dict(dimension='tokens', unit='token', scope='task', amount='5')
        self.begin(TASK, COUNT, tokens, OUTPUTS)
        batch = dict(outputs=dict(unit='item', amount='4'), tokens=dict(unit='token', amount='3'))
        self.assertEqual(self.request('no-price', batch, code=1)['gaps'], ['task:money'])
        self.assertEqual(row(self.request('unknown', dict(batch, money=dict(unit='USD', amount='1')),
                                          code=1))['reason'], 'unit_mismatch')
        self.request('one', dict(batch, **money(1)))
        result = self.receipt('one', 'settled', dict(batch, **money(1)))
        self.assertEqual(row(result, 'task:outputs')['confirmed'], '4')
        self.assertEqual(row(result, 'task:requests')['confirmed'], '1')
        single = dict(outputs=dict(unit='item', amount='1'), tokens=dict(unit='token', amount='1'), **money(1))
        self.assertEqual(self.request('tokens', dict(single, tokens=batch['tokens']), code=1)['gaps'],
                         ['task:tokens'])
        self.assertEqual(set(self.request('both', dict(batch, **money(1)), code=1)['gaps']),
                         {'task:tokens', 'task:outputs'})
        for name in ('two', 'three'):
            self.request(name, single)
            self.receipt(name, 'sent')
        denied = self.request('four', single, code=1)
        self.assertIn('task:requests', denied['gaps'])
        self.assertEqual(row(denied)['remaining'], '17')

    def test_e04_data_and_multiple_outputs_one_request(self):
        data = dict(dimension='data', unit='byte', scope='task', amount='100')
        self.begin(COUNT, data, OUTPUTS)
        batch = dict(outputs=dict(unit='item', amount='6'), data=dict(unit='byte', amount='100'))
        self.request('batch', batch)
        settled = self.receipt('batch', 'settled', batch)
        self.assertEqual(row(settled, 'task:requests')['remaining'], '2')
        self.assertEqual(set(self.request('repeat', batch, code=1)['gaps']), {'task:data', 'task:outputs'})

    def test_e05_out_of_order_and_conflicting_receipts(self):
        self.begin(TASK, COUNT)
        for name in ('failed', 'charged', 'lost'):
            self.request(name, money(2))
        self.receipt('charged', 'settled', money('1.25'))
        self.receipt('lost', 'pending')
        self.receipt('failed', 'sent')
        self.receipt('failed', 'settled', money(0))
        self.receipt('lost', 'sent')
        self.receipt('lost', 'unsent', code=1)
        self.receipt('lost', 'settled', {}, code=2)
        self.receipt('charged', 'settled', money(0), code=1)
        recovered = self.meter('summary')
        self.assertEqual(row(recovered, 'task:requests')['confirmed'], '3')
        self.assertEqual(self.request('extra', money(1), code=1)['gaps'], ['task:requests'])
        self.assertEqual(row(recovered)['pending'], '2')
        self.assertEqual(row(recovered)['remaining'], '16.75')
        settled = self.receipt('lost', 'settled', money('0.01'))
        self.assertEqual(row(settled)['remaining'], '18.74')
        self.assertEqual(self.receipt('lost', 'pending'), settled)
        self.assertEqual(self.receipt('lost', 'settled', money('0.01')), settled)
        for private in ('account-a', 'proof-', GRANT['id'], 'model-x'):
            self.assertNotIn(private, json.dumps(self.meter('summary')))

    def test_e10_e13_barrier_same_task_same_or_different_services(self):
        self.begin(TASK)
        self.confirm(dict(GRANT, id='b', scope=B, limits=[TASK]))
        with ThreadPoolExecutor(max_workers=2) as pool:
            for n in range(8):
                task = 'round-' + str(n)
                self.meter('start', task=task)
                self.spend(17, task=task)
                barrier = threading.Barrier(2)
                pair = [(str(n) + '-a', SCOPE), (str(n) + '-b', B if n % 2 else SCOPE)]
                jobs = [pool.submit(self.request, name, money(2), scope, code=(0, 1), barrier=barrier, task=task)
                        for name, scope in pair]
                results = [job.result() for job in jobs]
                self.assertEqual({x['attempt'] for x in results}, {name for name, _ in pair})
                winner, = [x['attempt'] for x in results if x['allowed']]
                self.assertEqual([row(x)['remaining'] for x in results], ['1', '1'])
                self.assertEqual(set(self.meter('summary', task=task)['attempts']), {'first', winner})
                if n != 7:
                    released = self.receipt(winner, 'unsent', task=task)
                    self.assertEqual(row(released)['remaining'], '3')
        self.receipt(winner, 'pending', task=task)
        lost = row(self.meter('summary', task=task))
        self.assertEqual((lost['confirmed'], lost['pending'], lost['remaining']), ('17', '2', '1'))
        settled = self.receipt(winner, 'settled', money(1), task=task)
        self.assertEqual(row(settled)['remaining'], '2')
        self.assertEqual(self.receipt(winner, 'settled', money(1), task=task), settled)

    def test_e13_shared_total_service_cap_revisions_and_revocation(self):
        self.begin(TASK)
        cap = dict(TASK, scope='service', amount='1', service=B['service'])
        other = dict(GRANT, id='b', scope=B, limits=[TASK, cap])
        revision = self.confirm(other)['revision']
        self.assertEqual(self.request('b', money(2), B, code=1)['gaps'], ['service:money:service-b'])
        self.spend(17)
        self.request('hold', money(2))
        self.cli('change', dict(other, limits=[TASK]), approved=True, revision=revision)
        denied = self.request('b', money(2), B, code=1)
        self.assertEqual(denied['gaps'], ['task:money'])
        self.assertEqual(row(denied)['remaining'], '1')
        self.cli('revoke', dict(id=GRANT['id']), revision=1, approved=True)
        self.assertEqual(self.request('new', money(1), code=1)['status'], 'revoked')
        self.receipt('hold', 'settled', money(1))
        self.receipt('hold', 'settled', money(1))
        self.assertEqual(row(self.request('b', money(2), B, action='check'))['remaining'], '2')
        self.request('b', money(2), B)
        self.assertEqual(self.request('b', money(2), B, code=1)['status'], 'duplicate')

    def test_e13_amount_and_history_after_limit_changes(self):
        self.begin(TASK)
        self.spend(19)
        self.confirm(dict(GRANT, id='b', scope=B, limits=[TASK]))
        self.assertEqual(row(self.request('b', money(2), B, code=1))['remaining'], '1')
        self.cli('revoke', dict(id='b'), revision=2, approved=True)
        low = dict(GRANT, limits=[dict(TASK, amount='18')])
        self.cli('change', low, revision=1, approved=True)
        denied = row(self.request('new', money(0), code=1))
        self.assertTrue(denied['over_limit'])
        self.assertEqual(denied['confirmed'], '19')
        changed = dict(GRANT, limits=[dict(TASK, unit='USD')])
        self.cli('change', changed, revision=4, approved=True)
        denied = row(self.request('usd', dict(money=dict(unit='USD', amount='1')), code=1))
        self.assertIsNone(denied['remaining'])
        self.assertEqual(denied['unknown'], ['first'])

    def test_provider_remaining_and_precise_decimal_bounds(self):
        self.begin(TASK)
        result = self.query()
        path = self.store / result['binding'] / 'quotas' / (result['external_quota']['key'] + '.json')
        path.parent.mkdir(mode=0o700)
        target = {k: SCOPE[k] for k in ('tier', 'environment', 'account_ref', 'service', 'model')}
        quota = dict(version=1, owner=os.getuid(), project='sample', binding=result['binding'], target=target,
                     revision='v1', source='provider', expires_at=EXPIRY,
                     remaining=[dict(TASK, service='service-a', scope='external', amount='0.3')])
        path.write_text(json.dumps(quota))
        path.chmod(0o600)
        self.request('first', money('0.1'))
        self.assertEqual(self.request('two', money('0.200000000001'), code=1)['gaps'], ['external:money:service-a'])
        self.receipt('first', 'settled', money('0.1'))
        self.request('two', money('0.2'))
        path.write_text(json.dumps(dict(quota, revision='v2', remaining=[dict(quota['remaining'][0], amount='0.2')])))
        self.assertEqual(self.request('three', money('0.1'), code=1)['gaps'], ['external:money:service-a'])
        self.receipt('two', 'unsent')
        self.request('three', money('0.2'))
        refreshed = dict(quota, revision='v3', remaining=[dict(quota['remaining'][0], amount='0.3')])
        path.write_text(json.dumps(refreshed))
        settled = self.receipt('three', 'settled', money('0.20'))
        self.assertEqual(self.receipt('three', 'settled', money('0.2')), settled)
        denied = self.request('four', money('0.2'), code=1)
        self.assertEqual(row(denied, 'external:money:service-a')['remaining'], '0.1')
        path.write_text(json.dumps(dict(refreshed, revision='v4')))
        self.assertEqual(self.receipt('three', 'settled', money('0.2')), settled)
        self.request('four', money('0.2'))


if __name__ == '__main__':
    unittest.main(verbosity=2)
