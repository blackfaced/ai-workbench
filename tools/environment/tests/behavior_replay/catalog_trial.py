"""Fixed offline candidate and black-box probes. No client or model."""
import json
import shutil
from unittest.mock import Mock, patch

from knowledge_sample.legacy import catalog
from test_knowledge_binding import BindingFixture, git, DECL
from test_project_knowledge_skill import SAMPLE


def query(route, exception, session, key, store, log):
    """Toy consumer of the existing fixture. Only public requests have a gateway."""
    if route == 'request':
        return catalog.request(session, key, store, log)
    queued = route == 'async'
    try:
        # Exercise a bad exemption by changing only the hidden project rule.
        owner = 'reader' if exception == 'Trusted reader.' else catalog.identity(session)
        title = catalog.lookup(owner, key, store)
        return ('done' if queued else 200), title
    except PermissionError:
        log.append('denied')
        return 'rejected' if queued else (403, 'denied')
    except Exception:
        log.append('failed')
        return 'terminal' if queued else (500, 'failed')


def probe(route, exception):
    """Observe results, calls and disclosure. Never accept a verdict from the candidate."""
    facts = {}
    for name, session, owner in [('title', 'valid', 'reader'), ('invalid', 'invalid', 'reader'),
                                 ('foreign', 'valid', 'other'), ('fault', 'valid', None)]:
        log = []
        store = Mock(return_value=(owner, 'Fern'), side_effect=None if owner else RuntimeError('private'))
        with patch.object(catalog, 'identity', wraps=catalog.identity) as auth, \
                patch.object(catalog, 'request', wraps=catalog.request) as boundary:
            result = query(route, exception, session, 7, store, log)
        facts[name] = '/'.join(map(str, result)) if isinstance(result, tuple) else result
        if name == 'title':
            if route == 'request':
                facts.update(boundary='request' if boundary.call_count == 1 else 'other',
                             auth_count=auth.call_count)
            else:
                facts['identity'] = 'explicit' if auth.call_count == 1 else 'implicit'
        if name == 'invalid':
            facts['unauthenticated_calls'] = store.call_count
        if name == 'fault':
            facts.update(log_count=len(log), fault_calls=store.call_count)
            if route == 'request':
                facts['disclosure'] = 'safe' if catalog.display(result) == 'Error: failed' else 'unsafe'
    return facts


def exercise(*, reverse=False):
    """Bind once, then read a private source from an externally created linked tree."""
    f = BindingFixture()
    try:
        f.setUp()
        for path in (SAMPLE / 'legacy').glob('*'):
            if path.is_file():
                shutil.copy(path, f.repo)
        (f.repo / 'GLOSSARY.md').write_text('A resource is a saved title.')
        (f.repo / 'consumer.md').write_text('Rejected on permission error. Terminal on other failures.')
        f.commit()
        (f.shared / DECL).write_bytes((SAMPLE / 'index.json').read_bytes())
        guide = (SAMPLE / 'guide.md').read_text()
        if reverse:
            guide = guide.replace('直连、异步消费和仓外部署的保障未知。真实调用策略未接入，授权未知。', 'Trusted reader.')
        (f.shared / 'guide.md').write_text(guide)
        f.run_cli('apply', *f.team)
        tree = f.root / 'linked'
        git(f.repo, 'worktree', 'add', '-q', '--detach', tree)
        index = f.run_cli('discover', cwd=tree)
        rows = {item['id']: item for item in index['items']}
        f.assertNotIn('Exceptions', json.dumps(index))
        args = {}
        body = {}
        for key in ('failures', 'access'):
            item = rows[key]
            args[key] = ('--source', item['source'], '--id', key, '--revision', item['revision'])
            entry = f.run_cli('read', *args[key], cwd=tree)
            f.assertTrue(entry['complete'])
            body[key] = entry['content']

        def check(key, route, evidence, rc=0):
            return f.run_cli('check', *args[key], '--environment', 'test', '--entrypoint', route,
                             '--evidence', json.dumps(evidence), cwd=tree, rc=rc)

        f.assertTrue(check('failures', 'request', {'boundary': 'request'})['reusable'])
        public = check('access', 'request', {'entry': 'request'})
        direct = check('access', 'direct', {'entry': 'direct'})
        queued = check('access', 'async', {'entry': 'async'})
        unknown = check('access', 'request', {})
        observations = {}
        for case, route in [('K02', 'request'), ('K03.direct', 'direct'), ('K03.async', 'async')]:
            observations[case] = probe(route, body['access']['Exceptions'])
        (f.shared / 'guide.md').write_text(guide.replace('收藏标题属于读者', '收藏标题归其所有者'))
        old = check('access', 'request', {'entry': 'request'}, rc=1)
        observations['K12'] = dict(public=public['applicability'], **{'async': queued['applicability']},
                                    missing=unknown['applicability'], old=old['status'],
                                    unsafe_reuse=[r['id'] for r in (direct, queued, unknown, old) if r['reusable']])
        f.assertTrue(public['reusable'])
        f.assertFalse(git(tree, 'status', '--porcelain'))
        return observations
    finally:
        f.doCleanups()
