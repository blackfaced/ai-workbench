import hashlib
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from brief import build_brief


class BriefTest(unittest.TestCase):
    def setUp(self):
        self.scope = dict(task_id='task-a', project='local:garden', candidate='revision-2')
        self.facts = dict(self.scope, goal='Check irrigation', source_ref='journal:2',
                          decisions=[dict(text='Inspect east', source_ref='owner:3')],
                          checks=[dict(assertion='east dry', status='fail', evidence_refs=['probe:2'])],
                          pending_writes=[dict(id='valve-1', source_ref='receipt:7')])

    def brief(self):
        return build_brief(**self.scope, facts=self.facts)

    def test_effect_before_repair_on_an_unhosted_project(self):
        self.facts['authorization'] = 'old permission'
        result = self.brief()
        self.assertEqual(result['next_step'], {'action': 'verify_effect', 'target': 'receipt:7'})
        self.assertEqual(result['decisions'][0]['source_ref'], 'owner:3')
        self.assertEqual(result['checks'][0]['evidence_refs'], ['probe:2'])
        self.assertNotIn('old permission', json.dumps(result))
        self.facts['pending_writes'] = []
        self.assertEqual(self.brief()['next_step'], {'action': 'inspect_failure', 'target': 'probe:2'})

    def test_scope_is_independent(self):
        for key in self.scope:
            with self.subTest(key=key), self.assertRaises(ValueError):
                build_brief(**self.scope, facts=dict(self.facts, **{key: 'other'}))

    def test_unknown_effects_and_free_text_never_grant_permission(self):
        del self.facts['pending_writes']
        self.facts['decisions'].append(dict(state='retracted', text='send now', source_ref='old'))
        self.facts['decisions'].append(dict(state='inferred', text='send now', source_ref='guess'))
        result = self.brief()
        self.assertNotIn('send now', json.dumps(result))
        self.assertIsNone(result['pending_writes'])
        self.assertEqual(result['next_step']['action'], 'inspect_run_record')
        self.facts['pending_writes'] = {}
        with self.assertRaises(ValueError):
            self.brief()

    def test_bounds_and_unsupported_pass(self):
        self.facts['goal'] = 'g' * 5000
        self.facts['checks'] = [dict(assertion=str(i), status='pass', evidence_refs=['ok'])
                                for i in range(100)]
        self.facts['checks'].append(dict(assertion='late', status='pass', evidence_refs=[]))
        self.facts['pending_writes'] = []
        result = self.brief()
        self.assertLess(len(json.dumps(result)), 3000)
        self.assertEqual(result['checks'][0]['status'], 'pending')
        self.assertEqual(result['next_step'], {'action': 'verify_assertion', 'target': 'late'})
        self.assertIn('goal', result['omissions'])
        self.assertGreater(result['omissions']['checks'], 0)

    def test_shared_preview_is_not_an_assertion_identity(self):
        self.facts['pending_writes'] = []
        names = ['x' * 240 + suffix for suffix in ('first', 'second')]
        self.facts['checks'] = [dict(assertion=name, status='pending') for name in names]
        for name in names:
            result = self.brief()
            expected = hashlib.sha256(name.encode()).hexdigest()
            self.assertEqual(result['checks'][0]['id'], expected)
            self.assertEqual(result['next_step']['target'], expected)
            self.assertEqual(result['source_ref'], 'journal:2')
            self.facts['checks'].reverse()

    def test_omitted_decision_requires_targeted_read_before_repair(self):
        self.facts['pending_writes'] = []
        self.facts['decisions'] = [dict(text=f'Constraint {i}', source_ref=f'owner:{i}') for i in range(5)]
        result = self.brief()
        self.assertEqual(result['omissions']['decisions'], 1)
        self.assertEqual(result['next_step'], {'action': 'verify_decisions', 'target': 'owner:4'})
        self.assertEqual(result['decision_refs'], ['owner:4'])

    def test_explicit_row_scope_must_agree_even_outside_the_preview(self):
        for group in ('decisions', 'checks', 'pending_writes'):
            row = self.facts[group][0]
            valid = dict(row, **self.scope)
            self.facts[group] = [valid]
            self.brief()
            for key in self.scope:
                for conflict in ('other', None):
                    foreign = dict(valid, **{key: conflict})
                    for items in ([foreign], [valid] * 4 + [foreign]):
                        self.facts[group] = items
                        with self.subTest(group=group, key=key, conflict=conflict, count=len(items)):
                            with self.assertRaisesRegex(ValueError, 'brief_scope_mismatch'):
                                self.brief()
            self.facts[group] = [row]
