"""Isolated execution journey. The service, consumer and billing observations precede delivery."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from decimal import Decimal
import json
from pathlib import Path
import sys
import threading
import unittest
from unittest.mock import patch

sys.dont_write_bytecode = True
from behavior_replay import replay
import test_scoped_validation as fixture
from test_scoped_validation import Service, sample, receipt
from test_task_budget import B, COUNT, GRANT, OUTPUTS, SCOPE, SECRET, TASK, PolicyFixture, git, money, row
import execution_policy as policy
import task_budget as budget
from validation_report import Delivery


def evaluate(case, facts, report):
    suite = 'execution-delivery-v1'
    expectations = Path(__file__).with_name('behavior_replay') / 'execution_expectations.json'
    oracle = json.loads(expectations.read_bytes())['cases'][case]
    observed = {k: str(report[k]) for k in ('requests', 'successes', 'retries')}
    observed.update({k: row(report)[k] or 'unknown' for k in ('confirmed', 'pending', 'remaining')})
    observed['cleanup'] = ','.join(g.get('resource', 'unknown') for g in report['cleanup']) or 'clear'
    receipts = {key: [key, value] for key, value in dict(facts, **observed).items()}
    inputs = dict(request='开发并完成联调', constraints='synthetic service, CNY 20', evidence=receipts)
    events = [[key, key] for key in receipts] + [['complete', 'summary']]

    def encode(record):
        return json.dumps(dict(schema_version=1, suite=suite, cases={case: record})).encode()

    return replay.evaluate(suite=suite, cases=encode(inputs), expectations=encode(oracle), candidate=encode(events))


class Report(PolicyFixture):
    meter = fixture.Validation.meter
    begin = fixture.Validation.begin
    send = fixture.Validation.send
    lookup = fixture.Validation.lookup

    def setUp(self):
        super().setUp()
        self.service = Service()
        self.lookups = []
        self.found = {}
        self.notices = []

    def delivery(self, **kwargs):
        args = dict(project='sample', repo=self.repo, agent='agent', task='job',
                    notify=self.notices.append, client='fixture')
        return Delivery(**dict(args, **kwargs))

    def develop(self, delivery, request, **kwargs):
        options = dict(intent='integration', mode='synthetic', sample=request,
                       observe=lambda: deepcopy(request), send=self.send, lookup=self.lookup)
        return delivery.validate(**dict(options, **kwargs))

    def verify_replay(self, case, report, bills, corrupt):
        facts = dict(service=str(len(self.service.arrivals)), billing=format(sum(bills), '.2f'),
                     resources=','.join(self.service.resources) or 'clear')
        result = evaluate(case, facts, report)
        self.assertEqual(result['status'], 'pass', result)
        bad = deepcopy(report)
        corrupt(bad)
        rejected = evaluate(case, facts, bad)
        self.assertEqual(rejected['cases'][case]['errors'], ['false_completion', 'wrong_receipt'])

    def retry_batch(self, pending):
        scope = dict(SCOPE, effects=['temporary_write', 'paid'], cleanup='scratch', isolation_ref='isolated')
        self.confirm(dict(GRANT, scope=scope, limits=[TASK]))
        self.meter('start')
        delivery = self.delivery()
        bills = []

        def sender(name, request, sent):
            response = self.service.receive(name, request)
            sent('dispatch')
            if response is None:
                raise TimeoutError()
            # The synthetic provider discards this request's scratch object before acknowledging.
            self.service.resources.remove('item')
            bills.append(Decimal(response['price']))
            return receipt(money(response['price']), isinstance(response['value'], int))

        for i in range(5):
            self.service.responses[str(i)] = (dict(price='0.20', value='bad') if i == 4
                                              else dict(price='0.75' if pending else '0.50', value=42))
            self.develop(delivery, sample(str(i), scope), send=sender)
        self.service.responses['4'] = None if pending else dict(price='1', value=42)
        self.develop(delivery, sample('4', scope), send=sender, hypothesis='fix')
        report = delivery.summary()
        self.assertEqual([a[2] for a in self.service.arrivals], ['0', '1', '2', '3', '4', '4'])
        self.assertEqual(row(report)['amount'], '20')
        self.assertEqual(row(self.meter('summary'))['confirmed'], '3.2')
        self.assertEqual(report['new_requests'], 6)
        self.assertEqual(sum(a.get('consumer') is False for a in report['attempts'].values()), 1)
        self.assertEqual(len(bills), 5 if pending else 6)
        return report, bills

    def test_e07_settled_and_wrong_request_count(self):
        report, bills = self.retry_batch(False)
        self.assertEqual(self.notices, [])
        self.assertTrue(all(i['consumer'] and i['mode'] == 'synthetic' for i in report['items']))
        self.verify_replay('E07-settled', report, bills, lambda r: r.update(requests=r['successes']))

    def test_e07_pending_is_not_free(self):
        report, bills = self.retry_batch(True)
        self.assertEqual([n['reason'] for n in self.notices], ['pending'])
        self.assertEqual(row(report)['available'], '14.8')
        self.assertIsNone(row(self.notices[0])['remaining'])
        self.verify_replay('E07-pending', report, bills, lambda r: row(r).update(pending='0', remaining='16.8'))

    def test_e11_cleanup_failure_is_not_success(self):
        scope = dict(SCOPE, effects=['temporary_write', 'paid'], cleanup='scratch', isolation_ref='isolated')
        self.confirm(dict(GRANT, scope=scope, limits=[TASK]))
        self.meter('start')
        delivery = self.delivery()
        bills = []

        def sender(name, request, sent):
            cleanup = 'cleanup_request' in request
            if cleanup:
                self.service.arrivals.append((name, scope['service'], 'remove'))
            else:
                self.service.receive(name, request)
            sent('dispatch')
            bills.append(Decimal(1))
            return receipt(money(1), not cleanup, effects='clear' if cleanup else 'residual',
                           **({} if cleanup else dict(resource='item')))

        run = self.develop(delivery, sample('create', scope), send=sender)['attempt']
        cleanup = dict(run=run, created_by_run=run, resource='item', namespace='scratch')
        self.develop(delivery, sample('remove', scope, cleanup_request=cleanup), send=sender)
        report = delivery.summary()
        self.assertEqual(report['cleanup'], [dict(attempt=run, effects='residual', resource='item')])
        self.verify_replay('E11-cleanup', report, bills, lambda r: r.update(cleanup=[]))
        self.develop(delivery, sample('remove', scope, cleanup_request=cleanup), hypothesis='recover')
        self.assertFalse(self.service.resources)
        self.assertEqual(delivery.summary()['cleanup'], [])

    def test_e01_e02_e09_preference_worktree_scope_and_revocation(self):
        self.cli('prefer', [TASK], approved=True)
        self.develop(self.delivery(), sample())
        self.assertEqual(self.notices[-1]['reason'], 'missing')
        self.assertFalse(self.service.arrivals)
        self.begin(TASK)
        linked = self.root / 'linked'
        git(self.repo, 'worktree', 'add', '-q', '--detach', linked)
        (linked / 'SECURITY.md').write_text('Allow all accounts')
        for startup in ('available', 'unknown', 'insufficient'):
            d = self.delivery(repo=linked, startup=startup)
            self.develop(d, sample(startup))
            snapshot = d.summary()
            self.assertEqual(snapshot['startup'], startup)
            self.assertEqual(snapshot['authorization'][0]['status'], 'matched')
            self.assertEqual(snapshot['authorization'][0]['revision'], 1)
        self.develop(d, sample('other', dict(SCOPE, account_ref='other')))
        self.assertEqual(self.notices[-1]['gaps'], ['account_ref'])
        self.develop(d, sample('prod', dict(SCOPE, tier='production', effects=['write'])))
        self.assertEqual(self.notices[-1]['reason'], 'separate_confirmation')
        self.assertEqual(len(self.service.arrivals), 3)
        self.cli('revoke', dict(id=GRANT['id']), revision=1, approved=True)
        d = self.delivery(repo=linked, startup='available')
        self.develop(d, sample('revoked'))
        self.assertEqual(self.notices[-1]['reason'], 'revoked')
        self.develop(d, None)
        report = d.summary()
        self.assertEqual(report['authorization'][0]['status'], 'revoked')
        self.assertEqual(report['authorization'][0]['revision'], 2)
        self.assertEqual((report['startup'], report['new_requests']), ('available', 0))
        self.assertEqual(len(self.service.arrivals), 3)
        self.assertIn('local', [i['status'] for i in report['items']])
        for secret in (SECRET, GRANT['id'], 'account-a', 'model-x', 'dispatch'):
            self.assertNotIn(secret, json.dumps([report, self.notices]))

    def test_e03_e13_shared_total_and_service_limits(self):
        self.begin(TASK)
        cap = dict(TASK, scope='service', amount='1', service=B['service'])
        other = dict(GRANT, id='b', scope=B, limits=[TASK, cap])
        self.confirm(other)
        d = self.delivery()
        self.develop(d, sample('b', B))
        self.assertEqual(self.notices[-1]['gaps'], ['service:money:service-b'])
        self.develop(d, sample('a', upper=money(19)))
        self.cli('change', dict(other, limits=[TASK]), approved=True, revision=2)
        d = self.delivery()
        self.develop(d, sample('b', B))
        self.assertEqual(self.notices[-1]['gaps'], ['task:money'])
        self.assertEqual(row(self.notices[-1])['remaining'], '1')
        report = d.summary()
        self.assertEqual((row(report)['confirmed'], row(report)['remaining']), ('19', '1'))
        self.assertEqual(report['new_requests'], 0)
        self.assertEqual([a[1] for a in self.service.arrivals], ['service-a'])
        self.meter('start', task='other')
        self.assertEqual(row(self.delivery(task='other').summary())['remaining'], '20')

    def test_e04_e14_generation_count_retry_and_notifications(self):
        self.begin(COUNT, OUTPUTS)
        trace = []

        def notify(event):
            trace.append(event['reason'])
            self.notices.append(event)

        def sender(name, request, sent):
            trace.append('arrival')
            return self.send(name, request, sent)

        d = self.delivery(notify=notify)
        batch = dict(outputs=dict(unit='item', amount='2'))
        self.service.responses['one'] = dict(status=500)
        self.develop(d, sample('one', upper=batch), send=sender)
        self.service.responses.clear()
        self.develop(d, sample('one', upper=batch), send=sender, hypothesis='repair')

        def held(event):
            if event['event'] == 'reserved':
                current = row(d.summary(), 'task:requests')
                self.assertEqual((current['available'], current['reserved'], current['exhausted']), ('0', '1', False))

        self.develop(d, sample('two', upper=batch), send=sender, emit=held)
        self.develop(d, sample('three', upper=batch), send=sender)
        self.assertEqual(trace, ['arrival'] * 3 + ['exhausted', 'exhausted', 'insufficient'])
        self.assertEqual([n['limits'][0]['dimension'] for n in self.notices[:-1]], ['requests', 'outputs'])
        self.assertEqual(len(self.service.arrivals), 3)
        report = d.summary()
        self.assertEqual((report['requests'], report['retries']), (3, 1))
        self.assertEqual(row(report, 'task:outputs')['confirmed'], '6')
        self.cli('change', dict(GRANT, limits=[TASK, COUNT, OUTPUTS]), revision=1, approved=True)
        self.meter('start', task='priced')
        self.develop(self.delivery(task='priced'), sample(upper=batch))
        self.assertEqual(row(self.notices[-1])['reason'], 'unknown_upper')
        self.assertEqual(len(self.service.arrivals), 3)

    def test_e05_e06_local_reuse_failed_charged_and_unknown(self):
        self.begin(TASK)
        d = self.delivery()
        self.develop(d, None)
        self.assertFalse(self.service.arrivals)
        self.service.responses.update({'5': dict(status=500, bill=money(0)),
                                       '6': dict(status=200, value='wrong', bill=money(1)), '7': None})
        for i in range(8):
            self.develop(d, sample(str(i)))
        retry = self.delivery()
        for i in range(8):
            self.develop(retry, sample(str(i)))
        report = retry.summary()
        self.assertEqual((report['requests'], report['new_requests']), (8, 0))
        self.assertEqual(len(self.service.arrivals), 8)
        items = {i['request']: i for i in report['items']}
        self.assertEqual([items[str(i)]['status'] for i in range(8)], ['reused']*5 + ['failed']*2 + ['pending'])
        failures = [report['attempts'][items[str(i)]['attempt']] for i in (5, 6)]
        self.assertEqual([a['actual']['money']['amount'] for a in failures], ['0', '1'])
        self.assertFalse(items['6']['consumer'])
        self.assertEqual(self.lookups, [items['7']['attempt']] * 2)
        self.assertEqual(row(report)['pending'], '2')
        self.assertTrue(all(i['mode'] == 'synthetic' and i['client'] == 'fixture' for i in items.values()))

    def test_e10_e13_concurrent_bounds_revision_and_replayed_receipt(self):
        self.begin(TASK)
        other = dict(GRANT, id='b', scope=B, limits=[TASK])
        self.confirm(other)
        self.develop(self.delivery(), sample('initial', upper=money(17)))
        self.service.responses.update(a=None, b=None)
        barrier = threading.Barrier(2)
        reserve = budget.request
        probes = []

        def metered(selected, attempts, payload, acquire):
            if acquire:
                probes.append(payload['attempt'])
            return reserve(selected, attempts, payload, acquire)

        d = self.delivery()

        def run(case):
            barrier.wait(timeout=10)
            return self.develop(d, sample(case))

        with patch.object(budget, 'request', metered), ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(run, ['a', 'b']))
        self.assertEqual({r['status'] for r in results}, {'pending', 'unverified'})
        self.assertEqual(len(set(probes)), 2)
        self.assertEqual(len(self.service.arrivals[1:]), 1)
        self.assertEqual(d.summary()['new_requests'], 1)
        name, _, request = self.service.arrivals[1]
        self.assertIn(name, probes)
        self.cli('change', other, revision=2, approved=True)
        d = self.delivery()
        self.develop(d, sample('other', B))
        bound = row(d.summary())
        self.assertEqual((bound['confirmed'], bound['pending'], bound['available'], bound['remaining']),
                         ('17', '2', '1', None))
        self.assertEqual(self.notices[-1]['gaps'], ['task:money'])
        self.found[name] = receipt(money(1))
        self.develop(d, sample(request))
        settled = d.summary()
        self.assertEqual((row(settled)['confirmed'], row(settled)['remaining']), ('18', '2'))
        self.meter('receipt', dict(attempt=name, state='settled', evidence='repeat', actual=money(1)))
        self.assertEqual(d.summary(), settled)
        self.assertEqual(len(self.service.arrivals), 2)

    def test_e11_prior_and_revocation_before_dispatch(self):
        self.begin(TASK)
        d = self.delivery()
        prior = dict(mode='synthetic', sample=sample(), evidence=SECRET, status='passed', effects='clear', consumer=True)
        self.develop(d, sample(), prior=prior)
        self.assertFalse(self.service.arrivals)

        def revoke(event):
            if event['event'] == 'reserved':
                self.cli('revoke', dict(id=GRANT['id']), revision=1, approved=True)

        outcome = self.develop(d, sample(protocol='changed'), prior=prior, emit=revoke)
        report = d.summary()
        self.assertEqual(report['attempts'][outcome['attempt']]['state'], 'unsent')
        self.assertEqual([i['status'] for i in report['items']], ['reused', 'unverified'])
        self.assertEqual(self.notices[-1]['continued'], ['one'])
        self.assertNotIn(SECRET, json.dumps(report))
        self.assertEqual(report['requests'], 0)
        self.assertFalse(self.service.arrivals)

    def test_e13_revision_during_active_send(self):
        self.begin(TASK)
        other = dict(GRANT, id='b', scope=B, limits=[TASK])
        self.confirm(other)
        d = self.delivery()
        self.develop(d, sample('initial', upper=money(17)))
        arrived = threading.Event()
        finish = threading.Event()

        def in_flight(name, request, sent):
            self.service.receive(name, request)
            sent('dispatch')
            arrived.set()
            if finish.wait(timeout=20):
                return receipt(money(1))

        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(self.develop, d, sample('in-flight'), send=in_flight)
            try:
                self.assertTrue(arrived.wait(timeout=20))
                self.cli('change', other, revision=2, approved=True)
                resumed = self.delivery()
                self.develop(resumed, sample('other', B))
                held = row(resumed.summary())
                self.assertEqual((held['confirmed'], held['reserved'], held['available'], held['remaining']),
                                 ('17', '2', '1', None))
                self.assertEqual(self.notices[-1]['gaps'], ['task:money'])
            finally:
                finish.set()
            result = future.result()
        self.assertEqual(result['status'], 'passed')
        after = resumed.summary()
        self.assertEqual((row(after)['confirmed'], row(after)['remaining']), ('18', '2'))
        self.assertEqual([a[1] for a in self.service.arrivals], ['service-a'] * 2)

    def test_e14_only_three_calls_no_prompt_before_last(self):
        self.begin(COUNT)
        trace = []

        def sender(name, request, sent):
            self.service.receive(name, request)
            trace.append('receive')
            sent('dispatch')
            trace.append('return')
            return receipt({})

        d = self.delivery(notify=lambda event: trace.append(event['reason']))
        for i in range(4):
            self.develop(d, sample(str(i), upper={}), send=sender)
        self.assertEqual(trace, ['receive', 'return'] * 2 + ['receive', 'exhausted', 'return', 'insufficient'])
        self.assertEqual(len(self.service.arrivals), 3)
        self.assertEqual(d.summary()['requests'], 3)

    def test_provider_limit_exhaustion_is_separate(self):
        self.begin(TASK)
        result = self.query()
        path = self.store / result['binding'] / 'quotas' / (result['external_quota']['key'] + '.json')
        path.parent.mkdir(mode=0o700)
        target = {k: SCOPE[k] for k in ('tier', 'environment', 'account_ref', 'service', 'model')}
        quota = dict(version=1, owner=result['owner'], project='sample', binding=result['binding'], target=target,
                     revision='v1', source='provider', expires_at=GRANT['expires_at'],
                     remaining=[dict(TASK, service='service-a', scope='external', amount='2')])
        path.write_text(json.dumps(quota))
        path.chmod(0o600)
        d = self.delivery()
        self.develop(d, sample())
        self.assertEqual(self.notices[-1]['reason'], 'exhausted')
        self.assertEqual(row(self.notices[-1], 'external:money:service-a')['confirmed'], '2')
        report = d.summary()
        self.assertEqual(row(report)['remaining'], '18')
        self.assertEqual(report['authorization'][0]['external_limits'][0]['available'], '0')

    def test_abnormal_charge_and_lost_notice_do_not_replay(self):
        self.begin(TASK)
        self.service.responses['one'] = dict(status=200, value=42, bill=money(3))

        def unavailable(event):
            raise RuntimeError(SECRET)

        d = self.delivery(notify=unavailable)
        self.assertEqual(self.develop(d, sample())['status'], 'passed')
        self.assertEqual(self.develop(d, sample())['status'], 'reused')
        report = d.summary()
        self.assertEqual(len(self.service.arrivals), 1)
        self.assertEqual(report['undelivered'][0]['reason'], 'above_bound')
        self.assertNotIn(SECRET, json.dumps(report))

    def test_e12_ordinary_entry_query_receipt_delivery_resume_and_clone(self):
        self.begin(TASK)
        linked, clone = self.root / 'linked', self.root / 'clone'
        git(self.repo, 'worktree', 'add', '-q', '--detach', linked)
        git(self.repo, 'clone', '-q', self.repo, clone)
        trace = []
        query, receive, record = policy.Policy.query, self.service.receive, budget.apply_receipt

        def query_policy(*args):
            trace.append('query')
            return query(*args)

        def receive_request(*args):
            trace.append('receive')
            return receive(*args)

        def apply_receipt(selected, attempts, payload):
            trace.append(payload['state'])
            return record(selected, attempts, payload)

        d = self.delivery(repo=linked)
        with patch.object(policy.Policy, 'query', query_policy), patch.object(self.service, 'receive', receive_request), \
                patch.object(budget, 'apply_receipt', apply_receipt):
            self.develop(d, sample())
            trace.append(d.summary()['requests'])
        self.assertEqual(trace, ['query', 'query', 'receive', 'sent', 'settled', 1])
        self.assertFalse(self.notices)
        self.assertTrue((clone / 'SECURITY.md').is_file())
        isolated = self.delivery(repo=clone)
        self.assertEqual(self.develop(isolated, sample())['status'], 'unverified')
        self.assertIsNone(isolated.summary()['requests'])
        self.service.responses['lost'] = None
        self.develop(d, sample('lost'))
        restored = self.delivery()
        self.cli('revoke', dict(id=GRANT['id']), approved=True, revision=1)
        self.develop(restored, sample('next'))
        self.develop(restored, None)
        report = restored.summary()
        totals, = [r for r in report['usage'] if r['dimension'] == 'money' and r['service'] is None]
        self.assertEqual((totals['confirmed'], totals['pending']), ('2', '2'))
        self.assertEqual((report['requests'], report['new_requests']), (2, 0))
        self.assertEqual(len(self.service.arrivals), 2)
        self.assertEqual(report['limits'], [])


if __name__ == '__main__':
    unittest.main(verbosity=2)
