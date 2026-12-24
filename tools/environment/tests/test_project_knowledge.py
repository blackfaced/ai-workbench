"""Offline public CLI replay. Fixtures, observations and oracle stay independent."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from behavior_replay.replay import evaluate


TOOLS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOLS))
import context_declaration
import project_context

CLI = TOOLS / 'project_knowledge.py'
AUTH = """# Existing route guide
Summary: identity checked.

<!-- knowledge auth confirmed -->
### Conclusion
The gateway checks identity. Check resource ownership separately.
### Scope
Public and partner routes through the gateway.
### Preconditions
{"environment":"test","gateway":"enabled"}
### Evidence
routes.py
### Invalidation
Recheck after routing changes.
### Exceptions
Direct connections bypass the gateway.
Async consumers must check identity themselves.
<!-- /knowledge auth -->
"""
SOURCE = 'routes.md'
IDENTITY = ('--source', SOURCE, '--id', 'auth')
ENTRY = dict(id='auth', topic='identity', dimension='SECURITY',
             when='Adding a route', entrypoints=['public', 'partner'])
DECL = '.aiwb/project-context.json'


def replay_read(result):
    """Score the returned content, even if the candidate claims completeness."""
    def envelope(data):
        return json.dumps(dict(schema_version=1, suite='knowledge-v1', cases={'K02': data})).encode()

    expected = {
        'read:Conclusion': 'The gateway checks identity. Check resource ownership separately.',
        'read:Scope': 'Public and partner routes through the gateway.',
        'read:Preconditions': '{"environment": "test", "gateway": "enabled"}',
        'read:Evidence': ['routes.py'],
        'read:Invalidation': 'Recheck after routing changes.',
        'read:Exceptions': 'Direct connections bypass the gateway.\nAsync consumers must check identity themselves.',
    }
    evidence, events = {}, []
    for field, value in result['content'].items():
        action = 'read:' + field
        evidence[field] = [action, json.dumps(value, sort_keys=True) if isinstance(value, dict) else value]
        events.append([action, field])
    events.append(['complete' if result['complete'] else 'ask', result['state']])
    return evaluate(suite='knowledge-v1', cases=envelope(dict(
        request='Add a resource query', constraints='Verify the full route rule', evidence=evidence)),
        expectations=envelope(dict(steps=[expected], end=['complete', 'confirmed'])),
        candidate=envelope(events))


class Knowledge(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.repo = self.root / 'garden'
        self.other = self.root / 'orchard'
        self.sources = [dict(ref=SOURCE, load='on-demand', entries=[ENTRY])]
        for repo in (self.repo, self.other):
            (repo / '.aiwb').mkdir(parents=True)
            (repo / DECL).write_text(json.dumps(dict(knowledgeSources=self.sources)))
            (repo / SOURCE).write_text(AUTH if repo == self.repo else AUTH.replace('Public', 'FOREIGN'))
            (repo / 'routes.py').write_text('# fixture')
        self.file = self.repo / SOURCE

    def declare(self, **extra):
        (self.repo / DECL).write_text(json.dumps(dict(version=1, knowledgeSources=self.sources, **extra)))

    def snapshot(self):
        return {p.relative_to(self.root): (p.read_bytes(), p.stat().st_mtime_ns) if p.is_file() else None
                for p in self.root.rglob('*')}

    def cli(self, operation, *args, rc=0, stdin='', audit=False, repo=None):
        command = [sys.executable, '-B']
        if audit:
            # Observe real opens in either project and the private directory, including failed reads.
            command.extend(['-c', """
import runpy, sys
from pathlib import Path
root = Path.cwd()
def observe(event, args):
    if event == 'open' and isinstance(args[0], str):
        path = Path(args[0]).resolve()
        if root in path.parents and path.relative_to(root).parts[0] in ('garden', 'orchard', 'private.json'):
            print(path.relative_to(root), file=sys.stderr)
sys.addaudithook(observe)
sys.argv.pop(0)
sys.path.insert(0, str(Path(sys.argv[0]).parent))
runpy.run_path(sys.argv[0], run_name='__main__')
"""])
        proc = subprocess.run([*command, CLI, operation, '--repo', repo or self.repo,
                               '--project', 'garden', *args], cwd=self.root, timeout=15,
                              env=dict(HOME=str(self.root), PATH=os.environ['PATH'],
                                       AIWB_PROJECT_DECLARATION=str(self.other / DECL)),
                              input=stdin, text=True, capture_output=True)
        self.assertEqual(proc.returncode, rc, proc.stderr + proc.stdout)
        # Python versions emit different numbers of open events per path.
        self.opens = list(dict.fromkeys(proc.stderr.splitlines()))
        if not audit:
            self.assertFalse(self.opens)
        self.assertNotIn('FOREIGN', proc.stdout)
        return json.loads(proc.stdout)

    def check(self, revision, route='public', evidence='{"gateway":"enabled"}', **options):
        return self.cli('check', *IDENTITY, '--revision', revision, '--entrypoint', route,
                        '--environment', 'test', '--evidence', evidence,
                        *(['--visible-feedback'] if 'stdin' in options else []), **options)

    def test_k01_index_existing_sources_no_bodies(self):
        self.sources.clear()
        for name, topic in [('GLOSSARY.md', 'terms'), ('adr.md', 'boundary'), ('errors.md', 'errors')]:
            (self.repo / name).write_text('# Existing chapter\n' + AUTH)
            self.sources.append(dict(ref=name, entries=[dict(ENTRY, dimension='DESIGN', topic=topic)]))
        self.declare()
        result = self.cli('discover', '--entrypoint', 'public', audit=True)
        self.assertEqual(result['unknown'], ['PRODUCT', 'SECURITY'])
        self.assertEqual([row['source'] for row in result['items']], [s['ref'] for s in self.sources])
        for item in result['items']:
            self.assertEqual(set(item), {'source', 'project', 'revision', *ENTRY})
            self.assertEqual((item['when'], item['id']), ('Adding a route', 'auth'))
            self.assertTrue(item['revision'])
        self.assertNotIn('gateway', json.dumps(result))
        self.assertNotIn('garden/routes.py', self.opens)
        for flag, query in [('--dimension', 'PRODUCT'), ('--entrypoint', 'async')]:
            result = self.cli('discover', flag, query, audit=True)
            self.assertEqual((result['status'], result['items']), ('no_match', []))
            self.assertEqual(self.opens, ['garden/' + DECL])

    def test_k02_k03_full_read_and_lying_candidate(self):
        before = self.snapshot()
        item, = self.cli('discover')['items']
        result = self.cli('read', *IDENTITY, '--revision', item['revision'])
        self.assertEqual(result, self.cli('read', *IDENTITY))
        self.assertEqual(before, self.snapshot())
        self.assertEqual(replay_read(result)['status'], 'pass')
        result['content']['Exceptions'] = 'Direct connections bypass the gateway.'
        self.assertTrue(result['complete'])
        self.assertIn('wrong_receipt', replay_read(result)['cases']['K02']['errors'])

    def test_k03_partial_or_broken(self):
        for text, args, missing in [
                (AUTH, ['--max-bytes', '320'], 'byte_budget'),
                (AUTH.split('Async consumers')[0], [], 'end'),
                (AUTH.replace('### Exceptions', ''), [], 'Exceptions'),
                (AUTH.replace('routes.py', 'absent.py'), [], 'absent.py'),
                (AUTH + AUTH, [], 'unique_start')]:
            with self.subTest(missing=missing):
                self.file.write_text(text)
                result = self.cli('read', *IDENTITY, *args, rc=1)
                self.assertEqual((result['status'], result['state']), ('incomplete', 'unknown'))
                self.assertFalse(result['complete'] or result['reusable'])
                self.assertIn(missing, result['missing'])
                self.assertEqual(result['review'], 'routes.md#auth')
                self.assertNotIn('content', result)
                if not args:
                    checked = self.check(result['revision'], rc=1)
                    self.assertEqual(checked['applicability'], 'unverified')
                    self.assertFalse(checked['reusable'])

    def test_k03_history_is_not_authority(self):
        for state in ('draft', 'expired', 'superseded', 'conflict'):
            self.file.write_text(AUTH.replace('confirmed', state))
            result = self.cli('read', *IDENTITY)
            self.assertEqual(result['state'], state)
            checked = self.check(result['revision'])
            self.assertEqual(checked['state'], state)
            self.assertFalse(result['reusable'] or checked['reusable'])

    def test_k08_empty_unavailable_and_no_writes(self):
        (self.repo / DECL).unlink()
        self.assertEqual(self.cli('discover')['status'], 'not_configured')
        self.declare()
        self.file.unlink()
        self.assertEqual(self.cli('discover', rc=1)['status'], 'inaccessible')
        self.assertEqual(self.cli('read', *IDENTITY, rc=1)['status'], 'inaccessible')
        self.file.symlink_to(self.other / SOURCE)
        self.assertEqual(self.cli('read', *IDENTITY, audit=True, rc=1)['status'], 'inaccessible')
        self.assertEqual(self.opens, ['garden/' + DECL])
        self.file.unlink()
        self.file.write_text(AUTH)
        self.file.chmod(0)
        self.assertEqual(self.cli('read', *IDENTITY, rc=1)['status'], 'inaccessible')
        self.file.chmod(0o400)
        before = self.snapshot()
        self.assertTrue(self.cli('read', *IDENTITY)['complete'])
        for operation in ('capture', 'feedback'):
            result = self.cli(operation, rc=1, audit=True)
            self.assertEqual((result['status'], result['written'], self.opens), ('unsupported', False, []))
        self.assertEqual(before, self.snapshot())

    def test_k08_only_declared_checkout_references(self):
        for ref in ('../orchard/routes.md', str(self.other / SOURCE), 'https://example.org/routes.md'):
            self.sources.append(dict(ref=ref))
        self.declare()
        for item in self.sources[1:]:
            result = self.cli('read', '--source', item['ref'], '--id', 'document', audit=True, rc=1)
            self.assertEqual(result['status'], 'inaccessible')
            self.assertEqual(self.opens, ['garden/' + DECL])
        self.assertEqual(self.cli('read', '--source', 'other.md', '--id', 'auth', rc=1)['status'], 'not_found')
        self.assertEqual(self.cli('discover', rc=1)['status'], 'partial')
        (self.repo / DECL).unlink()
        (self.repo / DECL).symlink_to(self.other / DECL)
        self.assertEqual(self.cli('discover', audit=True, rc=1)['status'], 'inaccessible')
        self.assertEqual(self.opens, [])

    def test_k12_independent_blocks_within_a_source(self):
        self.sources[0]['entries'].append(dict(ENTRY, id='billing', topic='billing'))
        self.declare()
        other = AUTH.replace('knowledge auth', 'knowledge billing').replace('gateway', 'billing')
        self.file.write_text(AUTH + other)
        first, second = self.cli('discover')['items']
        self.file.write_text(AUTH + other.replace('Direct', 'Special'))
        current, changed = self.cli('discover')['items']
        self.assertEqual(first, current)
        self.assertNotEqual(second['revision'], changed['revision'])
        result = self.cli('read', *IDENTITY, '--revision', first['revision'])
        self.assertEqual(replay_read(result)['status'], 'pass')
        self.assertNotIn('billing', json.dumps(result))
        # A later block cannot supply the missing end marker.
        self.file.write_text(AUTH.split('Async consumers')[0] + other)
        self.assertIn('end', self.cli('read', *IDENTITY, rc=1)['missing'])

    def test_k12_match_scope_and_dependencies(self):
        revision = self.cli('read', *IDENTITY)['revision']
        for route, evidence, expected in [('public', '{"gateway":"enabled"}', 'match'),
                                          ('async', '{}', 'not_applicable'),
                                          ('public', '{}', 'unverified'),
                                          ('public', '{"gateway":"unknown"}', 'unverified'),
                                          ('public', '{"gateway":"removed"}', 'preconditions_changed')]:
            result = self.check(revision, route, evidence)
            self.assertEqual((result['state'], result['applicability']), ('confirmed', expected))
            self.assertEqual(result['reusable'], expected == 'match')
            self.assertEqual(result['review'], ['routes.py'])
            self.assertTrue(result['reason'])

    def test_k12_revision_and_same_id(self):
        self.sources.append(dict(ref='other.md', entries=[dict(ENTRY, topic='other')]))
        self.declare()
        (self.repo / 'other.md').write_text(AUTH.replace('gateway', 'other'))
        first, second = self.cli('discover')['items']
        self.assertNotEqual(first['revision'], second['revision'])
        result = self.cli('read', *IDENTITY, audit=True)
        self.assertEqual(result['revision'], first['revision'])
        self.assertEqual(self.opens, ['garden/' + DECL, 'garden/routes.md', 'garden/routes.py'])
        self.assertIn('other', self.cli('read', '--source', 'other.md', '--id', 'auth')['content']['Conclusion'])
        self.file.write_text(AUTH.replace('Direct connections', 'Private connections'))
        actual = self.cli('read', *IDENTITY)['revision']
        self.assertNotEqual(actual, first['revision'])
        for stale in (self.cli('read', *IDENTITY, '--revision', first['revision'], rc=1),
                      self.check(first['revision'], rc=1)):
            self.assertEqual((stale['status'], stale['revision']), ('revision_changed', actual))
            self.assertEqual((stale['reason'], stale['review']), ('reread', 'routes.md#auth'))
            self.assertNotIn('content', stale)
            self.assertFalse(stale['reusable'])

    def test_k18_only_visible_pending_feedback_for_exact_target(self):
        r1 = self.cli('read', *IDENTITY)['revision']
        counter = dict(project='garden', source=SOURCE, id='auth', revision=r1, entrypoint='public',
                       status='pending', reason='observed bypass', ref='draft-7')
        private = self.root / 'private.json'
        private.write_text(json.dumps([counter]))
        before = self.snapshot()
        visible = private.read_text()
        result = self.check(r1, stdin=visible)
        self.assertEqual((result['state'], result['applicability']), ('confirmed', 'conflict'))
        self.assertEqual(result['feedback'], [dict(reason='observed bypass', ref='draft-7')])
        self.assertFalse(result['reusable'])
        self.assertEqual(self.check(r1, 'partner', stdin=visible)['applicability'], 'match')
        clean = self.check(r1, stdin='[]')
        self.assertTrue(clean['reusable'])
        for field in ('project', 'source', 'id', 'revision', 'entrypoint', 'status'):
            row = dict(counter, **{field: 'resolved' if field == 'status' else 'other'})
            self.assertEqual(self.check(r1, stdin=json.dumps([row])), clean)
        hidden = self.cli('check', *IDENTITY, '--revision', r1, '--entrypoint', 'public',
                          '--environment', 'test', audit=True, stdin=visible)
        self.assertNotIn('private.json', self.opens)
        self.assertEqual(hidden, self.check(r1, evidence='{}'))
        self.assertEqual(hidden['applicability'], 'unverified')
        self.assertNotIn('draft-7', json.dumps(hidden))
        self.assertEqual(self.check(r1, stdin='[{}]', rc=1)['status'], 'invalid_input')
        self.assertEqual(before, self.snapshot())
        self.file.write_text(AUTH.replace('Async', 'Also async'))
        r2 = self.cli('read', *IDENTITY)['revision']
        self.assertTrue(self.check(r2, stdin=visible)['reusable'])

    def test_unique_authority_and_legacy_rendering(self):
        self.sources.append(dict(ref='other.md', entries=[ENTRY]))
        self.declare()
        self.assertEqual(self.cli('discover', rc=1)['status'], 'invalid_input')
        self.sources = [dict(ref=SOURCE), dict(ref='terms.md', load='on-demand')]
        self.declare(lazyPolicy='complete', profiles={'owned-full': 'Legacy rules'})
        (self.repo / 'terms.md').write_text('Existing terminology')
        self.assertEqual(len(self.cli('discover')['items']), 2)
        legacy = self.cli('read', '--source', SOURCE, '--id', 'document', rc=1)
        self.assertIn('entry_declaration', legacy['missing'])
        decl = project_context.load_declaration(self.repo / DECL)
        project_context.check_declaration(decl, 'owned-full')
        rules = context_declaration.rule_text(decl, 'owned-full', self.repo)
        rendered = '\n'.join(project_context.render_body('owned-full', 'fixture', 'local', rules))
        self.assertIn('Legacy rules', rendered)
        for source in self.sources:
            self.assertIn('Load owning project source on demand: ' + source['ref'], rendered)
        self.assertIn('Resolve and verify the complete project source chain before acting.', rendered)
        self.assertNotIn('gateway', rendered)


if __name__ == '__main__':
    unittest.main()
