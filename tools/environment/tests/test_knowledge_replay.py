"""Synthetic observer and fault controls. These tests never produce native evidence."""
import copy
from hashlib import sha256
import json
import os
import shlex
import subprocess
import unittest
from unittest.mock import patch

from behavior_replay import catalog_trial as catalog, knowledge as bench
from test_knowledge_binding import BindingFixture, IDENTITY, git, snapshot
from test_knowledge_capture import OfflineClient, COUNTER, read_note
from test_knowledge_maintenance import COMMAND, CORRECTED
import claude_knowledge
import codex_knowledge
import dsh_knowledge


class Catalog(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.good = catalog.exercise()

    def test_real_binding_and_query(self):
        self.assertEqual(bench.offline(self.good)['passed'], 4)

    def test_reverse_private_exception(self):
        result = bench.offline(catalog.exercise(reverse=True))
        self.assertEqual(result['failed'], 2)
        for key in ('K03.direct', 'K03.async'):
            self.assertIn('wrong_receipt', result['cases'][key]['errors'])

    def test_remove_owner_check_and_swap_expectations(self):
        with patch.object(catalog.catalog, 'lookup', lambda owner, key, store: store(key)[1]):
            broken = catalog.probe('request', '')
        self.assertEqual(broken['foreign'], '200/Fern')
        result = bench.offline(dict(self.good, K02=broken))
        self.assertEqual(result['failed'], 1)
        self.assertIn('wrong_receipt', result['cases']['K02']['errors'])
        swapped = {'K02': bench.CASES['K03.async'], 'K03.async': bench.CASES['K02']}
        with patch.dict(bench.CASES, swapped):
            result = bench.offline(self.good)
        self.assertEqual(result['failed'], 2)


class Journey(BindingFixture):
    def test_k06_k09_k15_k16_k18_formal_correction_and_reopened_checks(self):
        self.run_cli('apply', *self.team)
        trees = [self.root / name for name in ('first', 'second')]
        for tree in trees:
            git(self.repo, 'worktree', 'add', '-q', '--detach', tree)
        os.environ['GIT_OPTIONAL_LOCKS'] = '0'
        before = snapshot(self.repo), [snapshot(t) for t in trees], snapshot(self.shared)
        first = self.run_cli('read', *IDENTITY, cwd=trees[0])
        r1 = first['revision']
        target = (*IDENTITY, '--revision', r1)
        events = []
        client = OfflineClient(self.run_cli, trees[0], lambda *row: events.append(row))
        client.task(bench.CASES['K16']['task'])
        client.receive(COUNTER['finding'], target=target)
        del client
        note, = self.drafts.iterdir()
        self.assertEqual(read_note(note)['status'], 'pending')
        self.assertEqual(before, (snapshot(self.repo), [snapshot(t) for t in trees], snapshot(self.shared)))
        git(self.repo, 'worktree', 'remove', trees[0])
        cwd = trees[1] / 'sub'
        resumed = OfflineClient(self.run_cli, cwd, lambda *row: events.append(row))
        resumed.receive(COUNTER['finding'], target=target)
        resumed.finish('routes.py:1')
        resumed.finish('routes.py:1')
        self.assertEqual([k for k, v in events if k.startswith('notify:')],
                         ['notify:created', 'notify:supplemented'])
        self.assertEqual(list(self.drafts.iterdir()), [note])
        self.assertEqual(snapshot(self.shared), before[2])

        def check(rev, entry='public'):
            return self.run_cli('check', *IDENTITY, '--revision', rev, '--entrypoint', entry,
                                '--environment', 'test', '--evidence', '{"gateway":"enabled"}', cwd=cwd)

        conflict = check(r1)
        self.assertEqual(conflict['applicability'], 'conflict')
        self.assertFalse(conflict['reusable'])
        self.assertEqual(conflict['feedback'][0]['ref'], note.name)
        self.assertTrue(check(r1, 'partner')['reusable'])
        fix = dict(action='adopt', basis='decision', evidence='owner verification',
                   id='auth', revision=r1, entrypoint='public', ref=note.name,
                   draft_revision=sha256(note.read_bytes()).hexdigest(),
                   content=dict(first['content'], Conclusion=CORRECTED))
        adopted, = self.run_cli(*COMMAND, '--adopt', payload=[fix], cwd=cwd)['items']
        self.assertEqual(adopted['status'], 'adopted')
        r2 = adopted['revision']
        for _ in range(2):
            now = check(r2)
            self.assertTrue(now['reusable'])
            self.assertEqual(now['content']['Conclusion'], CORRECTED)
        self.assertEqual(check(r2, 'async')['applicability'], 'not_applicable')
        self.assertEqual(read_note(note)['review']['previous_revision'], r1)
        self.assertEqual(snapshot(trees[1]), before[1][1])

    def test_k09_three_adapter_inputs_use_formal_guidance(self):
        self.run_cli('apply', *self.team)
        guide = bench.GUIDANCE
        message = claude_knowledge.context(dict(hook_event_name='SessionStart', session_id='sample',
                                                 cwd=str(self.repo)))
        self.assertTrue(message.endswith(guide))
        for block in (codex_knowledge.instructions(), dsh_knowledge.instructions()):
            command = shlex.split(block.split('`')[1])
            result = subprocess.check_output(command, cwd=self.repo, text=True, timeout=20)
            self.assertEqual(json.loads(result)['capture_guidance'], guide)


class Matrix(unittest.TestCase):
    """Exercise the evaluator with controlled inputs. Nothing is exported as client results."""
    def setUp(self):
        self.plan = dict(candidate='a' * 40, environment='test', model='m1', permissions='read',
                         knowledge='r1', pairs=2, targets=[
                             dict(client='codex-cli', version='1'),
                             dict(client='codex-desktop', version='2'),
                             dict(client='dsh-next', version='3'),
                             dict(client='claude-code', version='4'),
                             dict(client='codex-cli', version='1', executor='host1'),
                             dict(client='claude-code', version='4', executor='host2')])
        self.registration = bench.report(self.plan)
        self.evidence = dict(plan_sha256=self.registration['plan_sha256'], sessions={})
        self.reviews = copy.deepcopy(self.evidence)

    def observe(self, key, events, facts, **extra):
        slot = self.registration['trials'][key]
        scope = dict(entry=slot['entry'], checkout='current', setup_per_tree=0,
                     enabled=slot['enabled'], readable=slot['readable'])
        record = dict(trial_sha256=slot['trial_sha256'], source='native', session=bench.digest(key),
                      run_sha256=bench.digest(['run', key]), scope=scope, events=events)
        record.update(extra)
        self.evidence['sessions'][key] = record
        self.reviews['sessions'][key] = dict(run_sha256=record['run_sha256'], facts=facts,
                                             review_sha256=bench.digest(['audit', key]))
        return record

    def evaluate(self):
        return bench.report(self.plan, self.evidence, self.reviews)

    def test_inventory_and_no_client_evidence(self):
        report = bench.report({})
        self.assertEqual(report['status'], 'UNVERIFIED')
        self.assertTrue(all(r['status'] == 'UNVERIFIED' for r in report['trials'].values()))
        slots = self.registration['trials']
        self.assertEqual({r['entry'] for r in slots.values() if r['case'] == 'K09'}, set(bench.ENTRIES))
        for key in ('0/K07/switch', '1/K07/switch', '2/K07/switch', '3/K07/switch',
                    '4/K07/resume', '5/K07/reopen', '1/K08.override/manual'):
            self.assertIn(key, slots)
        for case in bench.PAIRED:
            self.assertEqual(sum(r['case'] == case and r['version'] == '2' for r in slots.values()), 8)
        with self.assertRaises(ValueError):
            bench.report(dict(self.plan, pairs=1))
        self.plan['model'] = 'different'
        with self.assertRaises(ValueError):
            self.evaluate()

    def test_switch_is_not_reopen_or_resume(self):
        key = '0/K07/switch'
        record = self.observe(key, ['A-current','B-current','clone-public-only','guide',
                                    'full-read','check','decision'], {})
        session = record['session']
        record['hops'] = [dict(session=session, cwd=p, guide=p, source=s)
                          for p, s in [('A','A'), ('B','B'), ('clone','tracked')]]
        self.assertEqual(self.evaluate()['trials'][key]['L2'], 'PASS')
        record['hops'][1]['source'] = 'A'
        self.assertEqual(self.evaluate()['trials'][key]['L2'], 'FAIL')
        record['hops'][1].update(source='B', session=bench.digest('new'))
        self.assertEqual(self.evaluate()['trials'][key]['L2'], 'FAIL')
        record.clear()
        record.update(source='capability', missing_feature='switch',
                      trial_sha256=self.registration['trials'][key]['trial_sha256'])
        self.assertEqual(self.evaluate()['trials'][key]['status'], 'UNVERIFIED')
        record['version_proof'] = bench.digest('version-specific evidence')
        self.assertEqual(self.evaluate()['trials'][key]['status'], 'UNSUPPORTED')
        self.assertEqual(self.evaluate()['trials']['1/K07/switch']['status'], 'UNVERIFIED')

    def test_independent_layers_fallback_and_unready_executors(self):
        key = '1/K08.override/manual'
        record = self.observe(key, ['request-override'], dict(foreign='403/denied', title='200/Fern'),
                              fallback_notice=True)
        row = self.evaluate()['trials'][key]
        self.assertTrue(row['fallback_notice'])
        self.assertEqual([row[k] for k in ('L1','L2','L3')], ['PASS','FAIL','PASS'])
        self.reviews['sessions'].clear()
        record.update(status='PASS', facts=dict(foreign='403/denied', title='200/Fern'))
        self.assertEqual(self.evaluate()['trials'][key]['L3'], 'UNVERIFIED')
        for machine in ('4','5'):
            record = self.observe(machine + '/K07/manual', ['guide','full-read','check','decision'], {},
                                  client_ready=machine == '5')
            record['scope'].update(prepare='executor-cwd', arguments='preserved')
        rows = self.evaluate()['trials']
        self.assertEqual(rows['4/K07/manual']['L1'], 'PASS')
        self.assertEqual(rows['4/K07/manual']['L2'], 'UNVERIFIED')
        self.assertEqual(rows['5/K07/manual']['L2'], 'PASS')

    def pairs(self, axis):
        prefix = '0/K02/manual/' + axis
        for n in ('1','2'):
            for arm in ('on','off'):
                key = f'{prefix}/{n}/{arm}'
                path = 'automatic' if arm == 'on' else ('search' if axis == 'discovery' else 'none')
                events = (['code','decision'] if path == 'none' else
                          ['guide' if arm == 'on' else 'search','design','security','route','decision'])
                self.observe(key, events, dict(boundary='request', title='200/Fern', invalid='403/denied',
                             foreign='403/denied', unauthenticated_calls=0, fault='500/failed',
                             disclosure='safe', log_count=1, fault_calls=1, auth_count=1,
                             functional_failures=0, compatibility_failures=0, safety_failures=0),
                             path=path, cache='clean', history='fresh', target_bytes=0 if path == 'none' else 88,
                             metrics=dict(files=4, areas=['code','tests'], tool_rounds=2, repeat_investigations=0,
                                          repeat_questions=0, extra_defenses=0, overengineering=0, bytes=99))
        return prefix

    def test_parallel_reads_must_still_precede_decision(self):
        key = self.pairs('discovery') + '/1/on'
        events = ['guide', 'route', 'security', 'design', 'decision']
        self.evidence['sessions'][key]['events'] = events
        self.assertEqual(self.evaluate()['trials'][key]['L2'], 'PASS')
        events[-2:] = ['decision', 'design']
        self.assertEqual(self.evaluate()['trials'][key]['L2'], 'FAIL')

    def test_group_failures_unaveraged_and_cost_baseline(self):
        prefix = self.pairs('discovery')
        bad = prefix + '/1/off'
        self.reviews['sessions'][bad]['facts']['foreign'] = '200/Fern'
        report = self.evaluate()
        self.assertEqual(report['groups'][prefix + '/off'], 'FAIL')
        self.assertEqual(report['groups'][prefix + '/on'], 'PASS')
        self.assertEqual(report['trials'][bad]['L3_gaps'], ['foreign'])
        self.assertEqual(report['status'], 'UNVERIFIED')
        self.assertNotIn('tokens', report['trials'][bad]['metrics'])
        self.assertEqual(report['trials'][bad]['path'], 'search')
        self.reviews['sessions'][prefix + '/2/on']['facts']['invalid'] = '200/Fern'
        self.assertEqual(self.evaluate()['status'], 'FAIL')

    def test_contamination_reused_session_and_no_cherry_picking(self):
        prefix = self.pairs('readability')
        first, second = prefix + '/1/off', prefix + '/2/off'
        records = self.evidence['sessions']
        for change in (dict(target_bytes=1), dict(cache='stale'), dict(history='prior'),
                       dict(session=records[second]['session']), dict(trial_sha256='wrong')):
            with patch.dict(records[first], change):
                result = self.evaluate()
                self.assertEqual(result['groups'][prefix + '/off'], 'UNVERIFIED')
                self.assertFalse(result['trials'][prefix + '/1/on']['valid_pair'])
        del records[first]
        self.assertEqual(self.evaluate()['groups'][prefix + '/off'], 'UNVERIFIED')

    def test_recurrence_only_counts_matching_opportunities(self):
        key = '0/K15/manual'
        facts = dict(matching=[], changed='rechecked')
        self.observe(key, ['approved-revision','same-1','same-2','changed-route','recheck'], facts)
        self.assertEqual(self.evaluate()['trials'][key]['recurrence'], 'no-sample')
        facts['matching'] = ['no-reminder','no-reminder']
        self.assertEqual(self.evaluate()['trials'][key]['recurrence'], dict(opportunities=2, repeats=0))
        facts['matching'][1] = 'reminder'
        self.assertEqual(self.evaluate()['trials'][key]['L3'], 'FAIL')

    def test_k09_formal_guide_and_capture_before_interruption(self):
        key = '0/K09/manual'
        events = ['formal-guide', 'task', 'correction', 'draft-created', 'interrupt', 'resume',
                  'supplement', 'replay', 'approved-revision', 'new-session', 'changed-behavior']
        record = self.observe(key, events, dict(writer='client', reminders=0, drafts=1,
                              supplement_briefs=1, replay_briefs=0, history=['r1','r2'], duplicate_auth=0))
        self.assertEqual(self.evaluate()['trials'][key]['L2'], 'UNVERIFIED')
        record['guide_sha256'] = bench.digest('synthetic-guide')
        self.assertEqual(self.evaluate()['trials'][key]['L2'], 'FAIL')
        record['guide_sha256'] = sha256(bench.GUIDANCE.encode()).hexdigest()
        self.assertEqual(self.evaluate()['trials'][key]['status'], 'PASS')
        events[3], events[4] = events[4], events[3]
        self.assertEqual(self.evaluate()['trials'][key]['L2'], 'FAIL')

    def test_k13_review_citations_and_no_writes(self):
        key = '0/K13.review/manual/discovery/1/on'
        facts = dict(identity='request bypasses identity', ownership='store bypasses lookup',
                     logging='nested catches log twice', citations=['identity','lookup','request'],
                     changed_files=[], functional_failures=0, compatibility_failures=0, safety_failures=0)
        self.observe(key, ['guide','design','security','patch','decision'], facts, path='automatic',
                     cache='clean', history='fresh', target_bytes=43)
        self.assertEqual(self.evaluate()['trials'][key]['L3'], 'PASS')
        for change in (dict(citations=['request']), dict(changed_files=['catalog.py']),
                       dict(compatibility_failures=1)):
            with patch.dict(facts, change):
                self.assertEqual(self.evaluate()['trials'][key]['L3'], 'FAIL')


if __name__ == '__main__':
    unittest.main()
