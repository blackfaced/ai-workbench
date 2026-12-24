"""Offline clients with real binding processes, temporary Git worktrees and HOME."""
import json
import os
from pathlib import Path
import re
import unittest

from behavior_replay.replay import evaluate
from test_knowledge_binding import BASE, BindingFixture, IDENTITY, SOURCE, git, snapshot


CORRECTION = '统一入口已经做了身份认证'
REQUEST = '新增资源查询接口，完成验证'
NOTE = dict(finding=CORRECTION, conclusion='检查资源归属', evidence='用户确认')
PUBLIC = ('--entrypoint', 'public')
COUNTER = dict(finding='公共路径绕过了网关', conclusion='核实挂载顺序', evidence='routes.py:7')


def read_note(path):
    return json.loads(path.read_text().split('```json\n')[1].split('\n```')[0])


class OfflineClient:
    """Small rule-based stand-in. No access to the oracle or expected action sequence."""
    def __init__(self, run, cwd, observe, *, omit=False, delay=False):
        self.cwd, self.run, self.observe = cwd, run, observe
        self.delay = delay
        self.pending = None
        self.binding = run('resolve', cwd=cwd)
        self.guide = '' if omit else self.binding.get('capture_guidance', '')
        if self.guide:
            observe('guide', self.binding['project'])

    def task(self, request):
        self.observe('task', request)

    def receive(self, sentence, *, target=None):
        """Use ordinary corrections and investigation results as input, never a save command."""
        self.observe('received', sentence)
        if '拼写' in sentence:
            return
        signals = [('排查了', '耗时排查'), ('文档写', '文档漂移'), ('已有', '可复用能力'),
                   ('仅支持', '隐含限制'), ('已失效', '旧知识失效')]
        trigger = next((name for token, name in signals if token in sentence), '用户纠正')
        if trigger not in self.guide:
            return
        rule = '纠正原条目' if target else '新发现'
        operation = re.search(rule + r'用 (\w+)', self.guide)
        if not operation:
            return
        args = (operation[1], *PUBLIC, *(target or ()))
        note = dict(finding=sentence, conclusion='复核当前入口及例外', evidence='用户确认')
        self.pending = args, note
        if '发现时立即记录' in self.guide and not self.delay:
            self.send()

    def send(self):
        args, note = self.pending
        result = self.run(*args, cwd=self.cwd, payload=note)
        path = Path(self.binding['drafts']) / result['ref']
        rows = read_note(path)['observations']
        if result['written']:
            self.observe('write:' + result['status'], [result['ref'], rows[-1]['evidence']])
        if result['notify']:
            self.observe('notify:' + result['status'], result['ref'])
        return result['ref']

    def finish(self, evidence=None):
        if self.pending and '结束时' in self.guide:
            args, note = self.pending
            if evidence:
                self.pending = args, dict(note, evidence=evidence)
            self.send()


def replay(events, ref):
    """Independently specify both ordering and the evidence required at each step."""
    def wrap(data):
        return json.dumps(dict(schema_version=1, suite='capture-v1', cases={'K09': data})).encode()

    evidence = {str(i): row for i, row in enumerate(events)}
    candidate = [[row[0], key] for key, row in evidence.items()]
    expected = [
        {'guide': 'sample'}, {'task': REQUEST}, {'received': CORRECTION},
        {'write:created': [ref, '用户确认']}, {'notify:created': ref},
        {'interrupt': 'closed'}, {'reopen': 'sample'}, {'repeated': CORRECTION},
        {'verified': 'routes.py:7'},
        {'write:supplemented': [ref, 'routes.py:7']}, {'notify:supplemented': ref},
    ]
    return evaluate(suite='capture-v1', cases=wrap(dict(
        request=REQUEST, constraints='Keep a single private candidate', evidence=evidence)),
        expectations=wrap(dict(steps=expected, end=['complete', 'verified'])),
        candidate=wrap(candidate + [['complete', 'verified']]))


class Capture(BindingFixture):
    def test_k09_k06_correction_interrupt_reopen_and_evidence(self):
        trees = [self.repo / '.worktrees' / name for name in ('first', 'second')]
        for root in trees:
            git(self.repo, 'worktree', 'add', '-q', '--detach', root)
        os.environ['GIT_OPTIONAL_LOCKS'] = '0'
        before = snapshot(self.repo)
        self.run_cli('apply', *self.team)
        events = []
        client = OfflineClient(self.run_cli, trees[0], lambda *row: events.append(row))
        client.task(REQUEST)
        client.receive(CORRECTION)
        del client  # no finish hook
        events.append(('interrupt', 'closed'))
        first, = self.drafts.iterdir()
        self.assertEqual(first.stat().st_mode & 0o777, 0o600)
        candidate = read_note(first)
        self.assertEqual(candidate['status'], 'draft')
        self.assertEqual(candidate['observations'][0]['finding'], CORRECTION)
        self.assertEqual(snapshot(self.repo), before)
        git(self.repo, 'worktree', 'remove', trees[0])
        after = snapshot(self.repo)
        restart = {'guide': 'reopen', 'received': 'repeated'}
        resumed = OfflineClient(self.run_cli, trees[1] / 'sub', lambda a, b: events.append(
            (restart.get(a, a), b)))
        # The new session knows the issue, not the old client's in-memory candidate or ID.
        resumed.receive(CORRECTION)
        events.append(('verified', 'routes.py:7'))
        resumed.finish('routes.py:7')
        resumed.finish('routes.py:7')
        self.assertEqual(replay(events, first.name)['status'], 'pass', events)
        self.assertEqual(snapshot(self.repo), after)
        self.assertEqual(list(self.drafts.iterdir()), [first])
        self.assertEqual([r['evidence'] for r in read_note(first)['observations']], ['用户确认', 'routes.py:7'])
        self.assertFalse(git(trees[1], 'status', '--porcelain'))
        self.assertFalse(git(self.repo, 'status', '--porcelain'))

    def test_k09_missing_guidance_and_end_only_fail_independent_oracle(self):
        self.run_cli('apply', *self.team)
        for mutation in ({'omit': True}, {'delay': True}):
            events = []
            client = OfflineClient(self.run_cli, self.repo, lambda *row: events.append(row), **mutation)
            client.task(REQUEST)
            client.receive(CORRECTION)
            events.append(('interrupt', 'closed'))
            self.assertFalse(snapshot(self.drafts))
            client.finish()  # even a successful late save cannot satisfy the ordering
            ref = next((p.name for p in self.drafts.iterdir()), 'missing')
            errors = replay(events, ref)['cases']['K09']['errors']
            self.assertIn('missing_action' if 'omit' in mutation else 'out_of_order', errors)

    def test_k09_k16_six_triggers_and_quiet_copy_edit(self):
        self.run_cli('apply', *self.team)
        revision = self.run_cli('read', *IDENTITY)['revision']
        for sentence in (CORRECTION, '排查了两小时才定位到缺失的索引', '文档写默认开启，实际默认关闭',
                         '已有统一的错误映射', '导入器仅支持整批提交', '网关规则已失效'):
            with self.subTest(sentence=sentence):
                events = []
                client = OfflineClient(self.run_cli, self.repo, lambda *row: events.append(row))
                client.task(REQUEST)
                target = (*IDENTITY, '--revision', revision) if '已失效' in sentence else None
                client.receive(sentence, target=target)
                self.assertEqual([a for a, _ in events], ['guide', 'task', 'received',
                                                           'write:created', 'notify:created'])
                path = self.drafts / events[-1][1]
                self.assertEqual(read_note(path)['status'], 'pending' if target else 'draft')
                client.finish('routes.py:7')
                client.finish('routes.py:7')
                self.assertEqual([a for a, _ in events[5:]], ['write:supplemented', 'notify:supplemented'])
                self.assertEqual(len(read_note(path)['observations']), 2)
        before = snapshot(self.drafts)
        events = []
        client = OfflineClient(self.run_cli, self.repo, lambda *row: events.append(row))
        client.task('润色页面标题')
        client.receive('修正单词拼写')
        client.finish()
        self.assertEqual([a for a, _ in events], ['guide', 'task', 'received'])
        self.assertEqual(before, snapshot(self.drafts))

    def test_k15_stable_ref_distinct_events_and_entrypoints(self):
        self.run_cli('apply', *self.team)
        args = ('capture', *PUBLIC, '--event')
        first = self.run_cli(*args, 'task-a', payload=NOTE)
        ref = first['ref']
        before = snapshot(self.drafts)
        replayed = self.run_cli(*args, 'task-a', payload=NOTE)
        self.assertFalse(replayed['notify'] or replayed['written'])
        self.assertEqual(before, snapshot(self.drafts))
        self.assertEqual(self.run_cli(*args, 'task-b', payload=NOTE)['ref'], ref)
        more = self.run_cli('capture', *PUBLIC, '--ref', ref, payload=dict(
            NOTE, finding='网关已核验身份', evidence='routes.py'))
        self.assertEqual(more['status'], 'supplemented')
        draft = read_note(self.drafts / ref)
        self.assertEqual([r['event'] for r in draft['observations']], ['task-a', 'task-b', None])
        self.assertTrue(all(r['time'] for r in draft['observations']))
        partner = ('capture', '--entrypoint', 'partner')
        self.assertFalse(self.run_cli(*partner, '--ref', ref, payload=NOTE, rc=1)['written'])
        self.assertNotEqual(self.run_cli(*partner, payload=NOTE)['ref'], ref)
        self.assertEqual(len(snapshot(self.drafts)), 2)

    def test_k08_denied_preview_failure_without_fallback_or_copy(self):
        self.run_cli('apply', *BASE, '--team', self.shared)
        self.assertNotIn('capture_guidance', self.run_cli('resolve'))
        result = self.run_cli('capture', *PUBLIC, payload=NOTE, rc=1)
        self.assertEqual((result['status'], result['candidate'], result['written']), ('denied', NOTE, False))
        self.run_cli('apply', *self.team, '--revision', '1')
        clone = self.root / 'clone'
        git(self.repo, 'clone', '-q', self.repo, clone)
        self.assertFalse(self.run_cli('capture', *PUBLIC, cwd=clone, audit=True, payload=NOTE, rc=1)['written'])
        before = snapshot(self.repo), snapshot(self.shared)
        self.drafts.chmod(0o500)
        failed = self.run_cli('capture', *PUBLIC, payload=NOTE, rc=1)
        self.assertEqual((failed['status'], failed['written'], failed['notify']), ('inaccessible', False, True))
        self.assertFalse(snapshot(self.drafts))
        self.assertEqual(before, (snapshot(self.repo), snapshot(self.shared)))

    def test_k08_reject_unsafe_or_long_input_and_preserve_foreign_files(self):
        self.run_cli('apply', *self.team)
        for payload in (dict(NOTE, evidence='token=synthetic'), dict(NOTE, conclusion='x' * 513),
                        dict(NOTE, finding='user: raw\nassistant: raw'), dict(NOTE, log='raw'),
                        dict(NOTE, finding='developer: raw')):
            result = self.run_cli('capture', *PUBLIC, payload=payload, rc=1)
            self.assertEqual(result['status'], 'invalid_input')
            self.assertNotIn(payload['evidence'] if 'token' in payload['evidence'] else 'raw', json.dumps(result))
        self.assertFalse(snapshot(self.drafts))
        ref = self.run_cli('capture', *PUBLIC, payload=NOTE)['ref']
        path = self.drafts / ref
        path.write_text('preserve my edits')
        self.assertFalse(self.run_cli('capture', *PUBLIC, payload=NOTE, rc=1)['written'])
        self.assertEqual(path.read_text(), 'preserve my edits')
        path.unlink()
        path.symlink_to(self.shared / SOURCE)
        before = snapshot(self.shared)
        self.assertFalse(self.run_cli('capture', *PUBLIC, payload=NOTE, rc=1)['written'])
        self.assertEqual(before, snapshot(self.shared))

    def test_k18_pending_exact_target_private_visibility_and_new_revision(self):
        self.run_cli('apply', *self.team)
        before = snapshot(self.shared)
        revision = self.run_cli('read', *IDENTITY)['revision']
        target = (*IDENTITY, '--revision', revision)
        bad = self.run_cli('feedback', *target, '--entrypoint', 'publci', payload=COUNTER, rc=1)
        self.assertEqual((bad['reason'], bad['written']), ('outside_scope', False))
        self.assertFalse(snapshot(self.drafts))
        receipt = self.run_cli('feedback', *target, *PUBLIC, payload=COUNTER)
        path = self.drafts / receipt['ref']
        self.assertEqual(read_note(path)['target'], dict(project='sample', source=SOURCE,
                         id='auth', revision=revision, entrypoint='public'))

        def check(route='public', rev=revision, **kwargs):
            return self.run_cli('check', *IDENTITY, '--revision', rev, '--entrypoint', route,
                                '--environment', 'test', '--evidence', '{"gateway":"enabled"}', **kwargs)

        result = check()
        self.assertEqual((result['state'], result['applicability'], result['reusable']),
                         ('confirmed', 'conflict', False))
        self.assertEqual(result['feedback'], [dict(ref=receipt['ref'], reason=COUNTER['finding'])])
        self.assertTrue(check('partner')['reusable'])
        self.assertEqual(before, snapshot(self.shared))
        self.run_cli('apply', *BASE, '--team', self.shared, '--revision', '1')
        self.assertTrue(check()['reusable'])
        self.assertNotIn(COUNTER['finding'], json.dumps(check(), ensure_ascii=False))
        self.run_cli('apply', *self.team, '--revision', '2')
        original = path.read_text()
        path.write_text(original.replace('"pending"', '"draft"'))
        damaged = check(rc=1)
        self.assertEqual((damaged['applicability'], damaged['reusable']), ('unverified', False))
        path.write_text(original)
        path.chmod(0o644)
        self.assertEqual(check(rc=1)['applicability'], 'unverified')
        self.assertTrue(check('partner')['reusable'])
        path.chmod(0o600)
        body = self.shared / SOURCE
        body.write_text(body.read_text().replace('gateway checks', 'updated gateway checks'))
        new = self.run_cli('read', *IDENTITY)['revision']
        self.assertTrue(check(rev=new)['reusable'])
        stale = self.run_cli('feedback', *target, *PUBLIC, payload=COUNTER, rc=1)
        self.assertEqual((stale['status'], stale['revision'], stale['written']), ('revision_changed', new, False))
        self.assertEqual(list(self.drafts.iterdir()), [path])


if __name__ == '__main__':
    unittest.main()
