"""Project test entry with isolated grants, a synthetic service and an independent consumer."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import sys
import threading
import unittest
from unittest.mock import patch

sys.dont_write_bytecode = True
import test_task_budget as fixture
from test_task_budget import B, COUNT, GRANT, SCOPE, TASK, git, money, row
import execution_policy as policy
import scoped_validation as validation


def sample(case='one', scope=SCOPE, **changes):
    return dict(dict(scope=scope, candidate='build-1', protocol='v1', request=case,
                     consumer='reader', upper=money(2)), **changes)


def receipt(actual, consumer=True, effects='clear', **extra):
    return dict(evidence='receipt', actual=actual, consumer=consumer, effects=effects, **extra)


class Service:
    def __init__(self):
        self.arrivals = []
        self.responses = {}
        self.resources = set()

    def receive(self, name, request):
        case = request['request']
        self.arrivals.append((name, request['scope']['service'], case))
        if 'cleanup_request' in request:
            self.resources.remove(request['cleanup_request']['resource'])
        elif 'temporary_write' in request['scope']['effects']:
            self.resources.add('item')
        return self.responses.get(case, {'status': 200, 'value': 42})


class Validation(fixture.PolicyFixture):
    meter = fixture.TaskBudget.meter
    begin = fixture.TaskBudget.begin

    def setUp(self):
        super().setUp()
        self.service = Service()
        self.events = []
        self.lookups = []
        self.found = {}

    def lookup(self, name):
        self.lookups.append(name)
        return self.found.get(name)

    def send(self, name, request, sent):
        reply = self.service.receive(name, request)
        sent('dispatch')
        if reply is None:
            raise TimeoutError()
        # HTTP success alone never proves that the application could use the response.
        usable = reply['status'] == 200 and isinstance(reply.get('value'), int)
        return receipt(reply.get('bill', request['upper']), usable)

    def integration(self, request, **changes):
        args = dict(repo=self.repo, project='sample', agent='agent', task='job', intent='integration',
                    sample=request, mode='synthetic', observe=lambda: deepcopy(request),
                    send=self.send, lookup=self.lookup, emit=self.events.append)
        return validation.validate(**dict(args, **changes))

    def test_e06_logic_design_and_consumer_mismatch(self):
        self.begin(TASK)
        self.assertEqual(self.integration(None)['status'], 'local')
        for intent in ('design', 'review'):
            self.assertEqual(self.integration(sample(), intent=intent)['status'], 'unverified')
        self.assertFalse(self.service.arrivals)
        self.service.responses['one'] = {'status': 200, 'value': 'wrong-type'}
        outcome = self.integration(sample())
        self.assertEqual((outcome['status'], outcome['consumer'], outcome['mode']), ('failed', False, 'synthetic'))
        self.assertEqual(len(self.service.arrivals), 1)
        self.assertEqual(row(self.meter('summary'))['confirmed'], '2')

    def test_e02_e04_denials_leave_other_checks_running(self):
        self.begin(TASK)
        wrong = dict(SCOPE, account_ref='other')
        self.assertEqual(self.integration(sample(scope=wrong))['gaps'], ['account_ref'])
        prod = dict(SCOPE, tier='production', effects=['write'])
        self.assertEqual(self.integration(sample(scope=prod))['reason'], 'separate_confirmation')
        result = self.integration(sample(upper={}))
        self.assertEqual(row(result)['reason'], 'unknown_upper')
        self.assertEqual(self.integration(sample())['status'], 'passed')
        self.assertEqual(len(self.service.arrivals), 1)

    def test_e05_eight_items_only_supported_retry_and_reconcile(self):
        self.begin(TASK)
        self.service.responses.update({'5': {'status': 500, 'bill': money(0)},
                                       '6': {'status': 500, 'bill': money(1)}, '7': None})
        cases = [sample(str(i)) for i in range(8)]
        batch = [self.integration(case) for case in cases]
        self.assertEqual([r['status'] for r in batch], ['passed'] * 5 + ['failed', 'failed', 'pending'])
        self.assertEqual([r['actual']['money']['amount'] for r in batch[5:7]], ['0', '1'])
        lost = batch[-1]['attempt']
        self.assertEqual(self.lookups, [lost])
        repeat = [self.integration(case) for case in cases]
        self.assertEqual([r['status'] for r in repeat], ['reused'] * 5 + ['failed', 'failed', 'pending'])
        self.assertEqual(len(self.service.arrivals), 8)
        self.assertEqual(self.integration(cases[7], hypothesis='try-fix')['status'], 'pending')
        self.assertEqual(self.lookups, [lost] * 3)
        retry = self.integration(cases[5], hypothesis='correct-format')
        self.assertTrue(retry['retry'])
        self.assertEqual(self.integration(cases[5], hypothesis='correct-format')['reason'], 'no_new_hypothesis')
        del self.service.responses['6']
        retry = self.integration(cases[6], hypothesis='valid-model')
        self.assertEqual((retry['retry'], retry['status']), (True, 'passed'))
        self.found[lost] = receipt(money(1))
        self.assertEqual(self.integration(cases[7])['status'], 'passed')
        self.assertEqual(self.integration(cases[7])['status'], 'reused')
        self.assertEqual([entry[2] for entry in self.service.arrivals[8:]], ['5', '6'])
        self.assertEqual(row(self.meter('summary'))['confirmed'], '14')

    def test_e11_matching_evidence_changes_and_reality(self):
        self.begin(TASK)
        prior = dict(mode='synthetic', sample=sample(), evidence='success', consumer=True,
                     status='passed', effects='clear')
        for change in (dict(status='pending'), dict(effects='residual'), dict(state='pending'), dict(consumer=None)):
            self.assertEqual(self.integration(sample(), prior=dict(prior, **change))['status'], 'pending')
        self.assertEqual(self.integration(sample(), prior=prior)['status'], 'reused')
        self.assertEqual(self.integration(sample(), prior=prior, observe=lambda: sample(candidate='old'))['reason'],
                         'changed')
        self.assertFalse(self.service.arrivals)
        other = dict(SCOPE, environment='second')
        self.confirm(dict(GRANT, id='second', limits=[TASK], scope=other))
        for request in (sample(protocol='v2'), sample(scope=other), sample(candidate='new'), sample(consumer='ui')):
            self.assertEqual(self.integration(request, prior=prior)['status'], 'passed')
            self.assertEqual(self.integration(request)['status'], 'reused')
        self.assertEqual(self.integration(sample(), prior=dict(prior, mode='real'))['status'], 'passed')
        self.assertEqual(len(self.service.arrivals), 5)

    def test_e11_drift_or_revocation_after_reserve_releases_only_unsent(self):
        self.begin(TASK)

        def revoke():
            self.cli('revoke', dict(id=GRANT['id']), approved=True, revision=2)

        def change():
            self.cli('change', dict(GRANT, limits=[TASK]), approved=True, revision=1)

        for drift in (sample('different'), sample(scope=B), sample(upper=money(3)), change, revoke):
            def emit(event):
                if event['event'] == 'reserved':
                    if callable(drift):
                        drift()
                    else:
                        observed.update(drift)

            observed = deepcopy(sample())
            result = self.integration(sample(), observe=lambda: observed, emit=emit)
            self.assertEqual(result['state'], 'unsent')
            ledger = self.meter('summary')
            self.assertEqual(ledger['attempts'][result['attempt']]['state'], 'unsent')
            if drift != revoke:
                self.assertEqual(row(ledger)['remaining'], '20')
        self.assertEqual(result['reason'], 'revoked')
        self.assertFalse(self.service.arrivals)

    def test_recover_interrupted_dispatch_by_lookup_only(self):
        self.begin(TASK)

        def interrupted(name, request, sent):
            self.service.receive(name, request)
            sent('dispatch')
            raise KeyboardInterrupt()

        with self.assertRaises(KeyboardInterrupt):
            self.integration(sample(), send=interrupted)
        name = self.service.arrivals[0][0]
        self.found[name] = receipt(money(1))
        self.assertEqual(self.integration(sample())['status'], 'passed')
        self.assertEqual(self.lookups, [name])
        self.assertEqual(len(self.service.arrivals), 1)

    def test_e10_same_task_reservations_and_external_arrivals(self):
        self.begin(TASK)
        self.integration(sample('initial', upper=money(17)))
        self.service.responses.update(a=None, b=None)
        meter = validation.budget.request
        barrier = threading.Barrier(2)
        probes = []

        def metered(selected, attempts, payload, reserve):
            if reserve:
                probes.append(payload['attempt'])
            return meter(selected, attempts, payload, reserve)

        def run(case):
            barrier.wait(timeout=10)
            return self.integration(sample(case))

        with patch.object(validation.budget, 'request', metered), ThreadPoolExecutor(max_workers=2) as pool:
            pair = list(pool.map(run, ['a', 'b']))
        self.assertEqual(len(set(probes)), 2)
        self.assertEqual({r['status'] for r in pair}, {'pending', 'unverified'})
        self.assertEqual(len(self.service.arrivals[1:]), 1)
        name, _, case = self.service.arrivals[1]
        self.assertIn(name, probes)
        self.assertEqual(row(self.meter('summary'))['remaining'], '1')
        self.found[name] = receipt(money(1))
        self.assertEqual(self.integration(sample(case))['status'], 'passed')
        self.assertEqual(row(self.meter('summary'))['remaining'], '2')

    def test_concurrent_identical_sample(self):
        self.begin(TASK)
        ready = threading.Event()
        finish = threading.Event()

        def first(name, request, sent):
            ready.set()
            finish.wait(timeout=10)
            return self.send(name, request, sent)

        with ThreadPoolExecutor(max_workers=1) as pool:
            job = pool.submit(self.integration, sample(), send=first)
            self.assertTrue(ready.wait(timeout=10))
            try:
                self.assertEqual(self.integration(sample(), hypothesis='other')['status'], 'pending')
            finally:
                finish.set()
            self.assertEqual(job.result()['status'], 'passed')
        self.assertEqual(len(self.service.arrivals), 1)

    def test_e12_automatic_query_linked_recovery_and_clone(self):
        self.begin(TASK)
        linked, clone = self.root / 'linked', self.root / 'clone'
        git(self.repo, 'worktree', 'add', '-q', '--detach', linked)
        git(self.repo, 'clone', '-q', self.repo, clone)
        trace = []
        query = policy.Policy.query
        receive = self.service.receive

        def audited(selected, request):
            trace.append('query')
            return query(selected, request)

        def received(*args):
            trace.append('arrived')
            return receive(*args)

        with patch.object(policy.Policy, 'query', audited), patch.object(self.service, 'receive', received):
            self.assertEqual(self.integration(sample(), repo=linked)['status'], 'passed')
        self.assertEqual(trace, ['query', 'query', 'arrived'])
        self.service.responses['lost'] = None
        self.assertEqual(self.integration(sample('lost'))['status'], 'pending')
        self.assertEqual(self.integration(sample('lost'), repo=linked)['status'], 'pending')
        self.assertEqual(row(self.meter('summary', repo=linked))['remaining'], '16')
        self.assertEqual(self.integration(sample('clone'), repo=clone)['status'], 'unverified')
        self.cli('revoke', dict(id=GRANT['id']), revision=1, approved=True)
        self.assertEqual(self.integration(sample('next'), repo=linked)['reason'], 'revoked')
        self.assertEqual(self.integration(None)['status'], 'local')
        self.assertEqual(len(self.service.arrivals), 2)

    def test_e13_service_cap_shared_total_and_revision(self):
        self.begin(TASK)
        cap = dict(TASK, scope='service', amount='1', service=B['service'])
        other = dict(GRANT, id='b', scope=B, limits=[TASK, cap])
        self.confirm(other)
        self.assertEqual(self.integration(sample('b', B))['gaps'], ['service:money:service-b'])
        self.integration(sample('a', upper=money(17)))
        self.service.responses['lost'] = None
        lost = self.integration(sample('lost'))
        self.cli('change', dict(other, limits=[TASK]), approved=True, revision=2)
        self.assertEqual(row(self.integration(sample('b', B)))['remaining'], '1')
        self.found[lost['attempt']] = receipt(money(2))
        self.integration(sample('lost'))
        self.assertEqual(self.integration(sample('b', B))['gaps'], ['task:money'])
        self.assertEqual([a[1] for a in self.service.arrivals], ['service-a'] * 2)

    def test_e14_final_request_event_order_and_only_reserved(self):
        self.begin(COUNT)
        def emit(event):
            self.events.append(event)
            if event['event'] == 'reserved' and row(event, 'task:requests')['remaining'] == '0':
                held = self.integration(sample('held', upper={}))
                self.assertFalse(row(held, 'task:requests')['exhausted'])

        for i in range(4):
            self.integration(sample(str(i), upper={}), emit=emit)
        self.assertEqual(len(self.service.arrivals), 3)
        self.assertEqual([e['event'] for e in self.events],
                         ['reserved', 'sent', 'reserved', 'sent', 'reserved', 'denied',
                          'sent', 'exhausted', 'denied'])
        self.assertEqual(self.events[-2]['limit']['confirmed'], '3')
        self.assertTrue(row(self.events[-1], 'task:requests')['exhausted'])

    def test_cleanup_requires_actual_creation_and_approved_namespace(self):
        scope = dict(SCOPE, effects=['temporary_write', 'paid'], cleanup='scratch', isolation_ref='isolated')
        self.confirm(dict(GRANT, scope=scope, limits=[COUNT]))
        self.meter('start')

        def create(name, request, sent):
            self.service.receive(name, request)
            return receipt({}, effects='residual', resource='item')

        initial = self.integration(sample('create', scope, upper={}), send=create)
        self.assertEqual(initial['effects'], 'residual')
        run = initial['attempt']
        clean = dict(run=run, created_by_run=run, resource='item', namespace='scratch')
        for changed in (dict(namespace='other'), dict(created_by_run='other'), dict(resource='old')):
            request = sample('remove', scope, upper={}, cleanup_request=dict(clean, **changed))
            self.assertEqual(self.integration(request)['status'], 'unverified')
        self.assertEqual(self.service.resources, {'item'})
        request = sample('remove', scope, upper={}, cleanup_request=clean)
        self.assertEqual(self.integration(request)['status'], 'passed')
        self.assertFalse(self.service.resources)
        self.assertEqual(self.integration(request)['status'], 'reused')
        self.assertEqual(self.integration(dict(request, candidate='new'))['status'], 'unverified')
        self.assertEqual(self.integration(sample('create', scope, upper={}))['effects'], 'clear')
        self.assertEqual(len(self.service.arrivals), 2)


if __name__ == '__main__':
    unittest.main(verbosity=2)
