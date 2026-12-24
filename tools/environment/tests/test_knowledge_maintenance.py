"""Offline maintenance with fresh CLI processes, real checkouts and private state."""
import json
import shutil
import unittest

from test_knowledge_binding import BindingFixture, IDENTITY, PERSONAL, SOURCE, TOOLS, git, snapshot
from test_knowledge_capture import COUNTER, NOTE, PUBLIC, read_note
from test_project_knowledge import DECL, ENTRY


COMMAND = ('maintain', '--project', 'sample', '--binding-revision', '1', '--source', SOURCE)
CORRECTED = 'Verify gateway identity for registered routes. Always check resource ownership.'


class Maintenance(BindingFixture):
    def start(self, *, personal=False, feedback=True):
        if personal:
            self.public()
            self.run_cli('apply', *PERSONAL, '--drafts', self.drafts)
        else:
            self.run_cli('apply', *self.team)
        self.body = (self.repo if personal else self.shared) / SOURCE
        self.first = self.run_cli('read', *IDENTITY)
        self.r1 = self.first['revision']
        self.target = (*IDENTITY, '--revision', self.r1)
        receipt = (self.run_cli('feedback', *self.target, *PUBLIC, payload=COUNTER) if feedback
                   else self.run_cli('capture', *PUBLIC, payload=NOTE))
        self.note = self.drafts / receipt['ref']
        self.item = dict(id='auth', entrypoint='public', revision=self.r1,
                         ref=self.note.name, draft_revision=receipt['draft_revision'],
                         basis='verified', action='adopt', evidence='routes.py:1')
        self.fix = dict(self.item, content=dict(self.first['content'], Conclusion=CORRECTED))

    def batch(self, *items, flags=('--adopt',), **kwargs):
        return self.run_cli(*COMMAND, *flags, '--cwd', self.repo, payload=items, **kwargs)['items']

    def check(self, *args, route='public', evidence=None, revision=None, environment='test', **kwargs):
        return self.run_cli('check', *IDENTITY, '--revision', revision or self.r1,
                            '--entrypoint', route, '--environment', environment,
                            '--evidence', json.dumps({'gateway': 'enabled'} if evidence is None else evidence),
                            *args, **kwargs)

    def test_k09_k15_manual_scheduled_replay_and_history(self):
        self.start(feedback=False)
        before = snapshot(self.shared), snapshot(self.drafts)
        proposal = dict(self.fix, basis='inference')
        for cwd in (self.repo, self.root):
            result, = self.batch(proposal, cwd=cwd)
            self.assertEqual((result['status'], result['written']), ('pending', False))
        self.assertEqual(before, (snapshot(self.shared), snapshot(self.drafts)))
        self.assertEqual(self.batch(self.fix, flags=(), rc=1)[0]['status'], 'denied')
        self.body.write_bytes(b'Owner\r\n' + self.body.read_bytes().replace(b'\n', b'\r\n') + b'End\r\n')
        self.fix['basis'] = 'decision'
        self.fix['evidence'] = 'Confirmed by owner'
        accepted, repeated = self.batch(self.fix, self.fix)
        self.assertEqual([accepted['status'], repeated['status']], ['adopted', 'unchanged'])
        self.assertTrue(self.body.read_bytes().startswith(b'Owner\r\n'))
        self.assertTrue(self.body.read_bytes().endswith(b'End\r\n'))
        self.assertNotIn(NOTE['finding'], self.body.read_text())
        after = snapshot(self.shared), snapshot(self.drafts)
        replay, = self.batch(self.fix, cwd=self.root)
        self.assertFalse(replay['written'] or replay['notify'])
        self.assertEqual(after, (snapshot(self.shared), snapshot(self.drafts)))
        index, = self.run_cli('discover')['items']
        r2 = index['revision']
        self.assertNotEqual(r2, self.r1)
        self.assertEqual(accepted['revision'], r2)
        prior = read_note(self.note)['review']
        self.assertIn(self.first['content']['Conclusion'], prior['previous_block'])
        self.assertEqual((prior['previous_revision'], prior['revision']), (self.r1, r2))
        for _ in range(2):
            check = self.check(revision=r2)
            self.assertTrue(check['reusable'])
            self.assertEqual(check['content']['Conclusion'], CORRECTED)
        self.assertEqual(self.check(revision=r2, evidence={'gateway': 'removed'})['applicability'],
                         'preconditions_changed')
        self.assertEqual(self.check(rc=1)['status'], 'revision_changed')

    def test_k18_resolve_individually_and_reopen_after_correction(self):
        self.start()
        authority = self.body.read_bytes()
        self.assertEqual(self.check()['feedback'][0]['ref'], self.note.name)
        self.assertTrue(self.check(route='partner')['reusable'])
        extra = self.run_cli('feedback', *self.target, *PUBLIC,
                             payload=dict(COUNTER, finding='Another route bypasses authentication'))
        retain = dict(self.item, action='retain')
        self.assertEqual(self.batch(retain, flags=(), rc=1)[0]['status'], 'denied')
        self.assertEqual(self.batch(self.fix, rc=1)[0]['review'], [extra['ref']])
        self.assertEqual(self.batch(retain)[0]['status'], 'retained')
        self.assertFalse(self.batch(retain)[0]['notify'])
        self.assertEqual(read_note(self.note)['status'], 'resolved')
        self.assertEqual(self.body.read_bytes(), authority)
        self.assertEqual(self.check()['feedback'], [dict(ref=extra['ref'], reason='Another route bypasses authentication')])
        correction = dict(self.fix, ref=extra['ref'], draft_revision=extra['draft_revision'])
        result, = self.batch(correction)
        self.assertEqual(result['status'], 'adopted')
        self.assertTrue(self.check(revision=result['revision'])['reusable'])
        self.assertEqual(read_note(self.drafts / extra['ref'])['review']['action'], 'adopt')
        self.assertEqual(self.batch(correction)[0]['status'], 'unchanged')

    def test_k18_review_related_counterexamples_before_one_correction(self):
        self.start()
        second = self.run_cli('feedback', *self.target, '--entrypoint', 'partner',
                              payload=dict(COUNTER, finding='An exception also affects partners'))
        fix = dict(self.fix, reviewed={second['ref']: second['draft_revision']})
        more = self.run_cli('feedback', *self.target, '--entrypoint', 'partner',
                            '--ref', second['ref'], payload=dict(COUNTER, evidence='routes.py:8'))
        self.assertEqual(self.batch(fix, rc=1)[0]['status'], 'conflict')
        fix['reviewed'][second['ref']] = more['draft_revision']
        result, = self.batch(fix)
        self.assertEqual(result['status'], 'adopted')
        self.assertEqual(read_note(self.note)['review']['reviewed'], fix['reviewed'])
        self.assertTrue(self.check(route='partner', revision=result['revision'])['reusable'])
        self.assertEqual(self.batch(fix)[0]['status'], 'unchanged')

    def test_k18_rejected_counterexample_restores_match(self):
        self.start()
        self.assertEqual(self.check()['applicability'], 'conflict')
        self.assertEqual(self.batch(dict(self.item, action='retain'))[0]['status'], 'retained')
        self.assertTrue(self.check()['reusable'])

    def test_k12_drift_in_candidate_source_or_binding(self):
        self.start()
        more = self.run_cli('feedback', *self.target, *PUBLIC, payload=dict(COUNTER, evidence='routes.py:9'))
        self.assertEqual(self.batch(self.fix, rc=1)[0]['reason'], 'draft_changed')
        self.body.write_text(self.body.read_text().replace('Direct', 'External'))
        changed = snapshot(self.shared), snapshot(self.drafts)
        fix = dict(self.fix, draft_revision=more['draft_revision'])
        self.assertEqual(self.batch(fix, rc=1)[0]['status'], 'revision_changed')
        self.assertEqual(changed, (snapshot(self.shared), snapshot(self.drafts)))
        self.run_cli('disable')
        self.run_cli('restore', '--revision', '2')
        self.assertEqual(self.run_cli(*COMMAND, '--adopt', rc=1, payload=[fix])['reason'], 'binding_changed')

    def test_k14_inline_example_preserved_before_real_block(self):
        self.start()
        block = self.body.read_bytes().split(b'\n\n')[1].replace(b'\n', b'\r')
        example = b'Example: ' + block + b'\r'
        self.body.write_bytes(example + block)
        self.assertEqual(self.run_cli('read', *IDENTITY)['revision'], self.r1)
        accepted, = self.batch(self.fix)
        self.assertEqual(accepted['status'], 'adopted')
        self.assertTrue(self.body.read_bytes().startswith(example))
        self.assertNotIn(b'\n', self.body.read_bytes())
        self.assertEqual(self.check(revision=accepted['revision'])['content']['Conclusion'], CORRECTED)

    def test_k11_publication_separate_from_private_review_and_execution(self):
        self.start(personal=True)
        before = self.body.read_bytes()
        claim = dict(self.fix, content=dict(self.fix['content'], Conclusion='Quota available.'))
        self.assertEqual(self.query(code=1)['status'], 'missing')
        for flags in (('--adopt',), ('--publish',)):
            self.assertEqual(self.batch(claim, flags=flags, rc=1)[0]['status'], 'denied')
        self.assertEqual(before, self.body.read_bytes())
        self.assertEqual(self.batch(claim, flags=('--adopt', '--publish'))[0]['status'], 'adopted')
        self.assertIn('Quota available.', self.run_cli('read', *IDENTITY)['content']['Conclusion'])
        self.assertEqual(self.query(code=1)['status'], 'missing')
        self.assertNotIn(COUNTER['finding'], self.body.read_text())
        self.assertEqual(git(self.repo, 'diff', '--name-only'), SOURCE)

    def test_k14_contradictory_inputs_and_damaged_replacement(self):
        self.start(feedback=False)
        sibling = self.run_cli('capture', *PUBLIC, payload=dict(NOTE, finding='Another candidate'))
        competing = dict(self.fix, ref=sibling['ref'], draft_revision=sibling['draft_revision'],
                         content=dict(self.fix['content'], Conclusion='An incompatible proposal'))
        before = snapshot(self.shared), snapshot(self.drafts)
        for pair in ((competing, self.fix), (self.fix, competing)):
            results = self.batch(*pair, rc=1)
            self.assertEqual([row['status'] for row in results], ['conflict', 'conflict'])
        results = self.batch(self.fix, dict(self.item, action='expire'), rc=1)
        self.assertEqual([row['status'] for row in results], ['conflict', 'conflict'])
        result, = self.batch(dict(self.fix, conflict='ADR.md:7'), rc=1)
        self.assertEqual((result['status'], result['review']), ('conflict', 'ADR.md:7'))
        self.assertEqual(self.check('--conflict', 'ADR.md:7')['applicability'], 'conflict')
        for change in (dict(Evidence=['missing']), dict(Exceptions=''), dict(Conclusion='abc\n<!-- /knowledge auth -->'),
                       dict(Conclusion='token=synthetic'), dict(Preconditions={'environment': 'unknown'})):
            fix = dict(self.fix, content=dict(self.fix['content'], **change))
            self.assertFalse(self.batch(fix, rc=1)[0]['written'])
        for change in (dict(entrypoint='partner'), dict(id='wrong'), dict(ref='../private.md')):
            self.assertFalse(self.batch(dict(self.fix, **change), rc=1)[0]['written'])
        self.assertEqual(before, (snapshot(self.shared), snapshot(self.drafts)))

    def test_k02_k03_k12_branch_change_and_targeted_evidence(self):
        self.start(feedback=False)
        declaration = self.shared / DECL
        data = json.loads(declaration.read_text())
        data['knowledgeSources'][0]['entries'].append(dict(ENTRY, id='errors', topic='errors', dimension='DESIGN'))
        declaration.write_text(json.dumps(data))
        block = self.body.read_text().replace('knowledge auth', 'knowledge errors').replace(
            'gateway checks identity', 'boundary maps errors').replace('routes.py', 'mapping.py')
        self.body.write_text(self.body.read_text() + block)
        (self.repo / 'mapping.py').write_text('def map_error(): pass')
        self.commit()
        errors = ('--source', SOURCE, '--id', 'errors')
        r = self.run_cli('read', *errors)['revision']
        (self.repo / 'unrelated').write_text('unrelated')
        self.commit()
        (self.repo / 'routes.py').unlink()
        self.assertTrue(self.run_cli('check', *errors, '--revision', r, *PUBLIC, '--environment', 'test',
                                     '--evidence', '{"gateway":"enabled"}')['reusable'])
        self.assertEqual(self.check(rc=1)['missing'], ['routes.py'])
        git(self.repo, 'restore', 'routes.py')
        self.assertIn('Direct connections', self.check()['content']['Exceptions'])
        self.assertFalse(self.check('--max-bytes', '90', rc=1)['reusable'])
        self.assertEqual(self.check(route='direct')['applicability'], 'not_applicable')
        self.assertEqual(self.check(environment='other')['applicability'], 'not_applicable')
        self.assertEqual(self.check(evidence={})['applicability'], 'unverified')
        self.assertTrue(self.check()['reusable'])
        self.assertFalse(self.check(evidence={'gateway': 'removed'})['reusable'])
        self.assertEqual(self.batch(dict(self.item, action='expire'))[0]['status'], 'expired')
        r2 = self.run_cli('read', *IDENTITY)['revision']
        self.assertEqual(self.check(revision=r2)['reason'], 'expired')
        self.assertEqual(self.run_cli('read', *errors)['revision'], r)

    def test_k03_missing_security_coverage_and_current_identity(self):
        self.start(feedback=False)
        for conditions, observed, expected in (
                ({}, {}, 'unverified'),
                ({'identity': 'caller', 'owner': 'checked'}, {'owner': 'checked'}, 'unverified'),
                ({'identity': 'caller', 'owner': 'checked'}, {'identity': 'worker'}, 'preconditions_changed'),
                ({'identity': 'caller', 'owner': 'checked'}, {'identity': 'caller', 'owner': 'checked'}, 'match')):
            self.body.write_text(self.body.read_text().replace(
                next(line for line in self.body.read_text().splitlines() if line.startswith('{')),
                json.dumps(dict(conditions, environment='test'))))
            r = self.run_cli('read', *IDENTITY)['revision']
            checked = self.check(evidence=observed, revision=r)
            self.assertEqual(checked['applicability'], expected)
            self.assertEqual(checked['reusable'], expected == 'match')

    def test_k18_interrupted_after_publication_and_minimal_install(self):
        self.start()
        # Force the private finalization to fail in a subprocess after real publication.
        runner = self.root / 'interrupt.py'
        runner.write_text(f"""
import sys
sys.path.insert(0, {str(TOOLS)!r})
import knowledge_binding, knowledge_maintenance
def stop(*args):
    raise OSError
knowledge_maintenance.finish = stop
sys.exit(knowledge_binding.main())
""")
        result, = self.batch(self.fix, tool=runner, rc=1)
        self.assertEqual(result['reason'], 'finish_review')
        self.assertEqual(read_note(self.note)['status'], 'pending')
        body = self.body.stat().st_mtime_ns
        self.assertEqual(self.batch(self.fix)[0]['status'], 'adopted')
        self.assertEqual(read_note(self.note)['status'], 'resolved')
        self.assertEqual(self.body.stat().st_mtime_ns, body)
        copy = self.root / 'minimal'
        copy.mkdir()
        for script in TOOLS.glob('*.py'):
            if script.name != 'knowledge_maintenance.py':
                shutil.copyfile(script, copy / script.name)
        cli = copy / 'knowledge_binding.py'
        self.assertEqual(self.run_cli('resolve', tool=cli)['status'], 'ok')
        self.assertTrue(self.check(tool=cli, revision=result['revision'])['reusable'])
        self.assertEqual(self.run_cli(*COMMAND, tool=cli, payload=[self.fix], rc=1)['reason'],
                         'full_checkout_required')


if __name__ == '__main__':
    unittest.main(verbosity=2)
