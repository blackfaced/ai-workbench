"""Offline Claude knowledge adapter checks. No native client or account."""
import json
from pathlib import Path
import shlex
import subprocess
import sys
import unittest
from unittest.mock import patch

import test_knowledge_binding as fixtures
from test_execution_policy import git
import claude_knowledge as ck


class ClaudeKnowledge(unittest.TestCase):
    def setUp(self):
        self.case = fixtures.Binding()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        self.repo = self.case.repo
        self.settings = Path.home() / '.claude/settings.json'
        self.settings.parent.mkdir()
        self.original = dict(permissions=dict(deny=['Read(./private)']), hooks=dict(
            SessionStart=[dict(hooks=[dict(type='command', command='echo existing')])],
            UserPromptSubmit=[], PreToolUse=[dict(hooks=[dict(type='command', command='echo original')])]))
        self.settings.write_text(json.dumps(self.original))

    def invoke(self, action, payload=None, code=0):
        p = subprocess.run([sys.executable, '-B', ck.SCRIPT, action], cwd=self.repo,
                           text=True, capture_output=True, input=json.dumps(payload), timeout=15)
        self.assertEqual(p.returncode, code, p.stderr + p.stdout)
        return json.loads(p.stdout) if p.stdout else {}

    def event(self, cwd, name='SessionStart', source='startup', session='fixture'):
        result = self.invoke('hook', dict(hook_event_name=name, session_id=session,
                                          source=source, cwd=str(cwd)))
        if not result:
            return ''
        text = result['hookSpecificOutput']['additionalContext']
        self.assertEqual(result, dict(hookSpecificOutput=dict(hookEventName=name, additionalContext=text)))
        self.assertNotIn(fixtures.PRIVATE, text)
        self.assertNotIn(str(self.case.drafts), text)
        return text

    def test_k07_preserves_hooks_native_denials_edits_and_backup(self):
        before = fixtures.snapshot(Path.home())
        self.invoke('check', code=1)
        self.assertFalse(self.invoke('plan')['installed'])
        self.assertEqual(before, fixtures.snapshot(Path.home()))
        record = self.invoke('apply')
        self.assertTrue(record['installed'])
        self.assertEqual(json.loads(Path(record['backup']).read_text())['before'], json.dumps(self.original))
        installed = fixtures.snapshot(Path.home())
        self.invoke('apply')
        self.invoke('check')
        self.assertEqual(installed, fixtures.snapshot(Path.home()))
        data = json.loads(self.settings.read_text())
        self.assertEqual(self.original['permissions'], data['permissions'])
        for event in ck.EVENTS:
            self.assertEqual(data['hooks'][event], self.original['hooks'].get(event, []) + [ck.GROUP])
        data['theme'] = 'light'
        self.settings.write_text(json.dumps(data))
        self.invoke('restore')
        self.assertEqual(json.loads(self.settings.read_text()), dict(self.original, theme='light'))
        self.invoke('restore')
        self.invoke('check', code=1)

    def test_new_settings_and_conflicting_changes(self):
        self.settings.unlink()
        self.invoke('apply')
        self.invoke('restore')
        self.assertFalse(self.settings.exists())
        self.invoke('apply')
        data = json.loads(self.settings.read_text())
        data['hooks']['SessionStart'][0]['hooks'][0]['command'] += ' edited'
        self.settings.write_text(json.dumps(data))
        for action in ('apply', 'check', 'restore'):
            self.invoke(action, code=1)
        self.assertEqual(self.settings.read_text(), json.dumps(data))

    def test_preserve_unowned_symlink_or_duplicate(self):
        self.settings.unlink()
        self.settings.symlink_to(self.repo / 'routes.py')
        self.invoke('apply', code=1)
        self.assertTrue(self.settings.is_symlink())
        self.settings.unlink()
        self.settings.write_text(json.dumps(dict(hooks=dict(SessionStart=[ck.GROUP]))))
        self.invoke('apply', code=1)
        self.invoke('restore', code=1)
        self.assertEqual(json.loads(self.settings.read_text())['hooks']['SessionStart'], [ck.GROUP])

    def test_k04_k07_worktrees_resume_compact_no_body_or_team_write(self):
        self.invoke('apply')
        self.case.run_cli('apply', *self.case.team)
        tree = self.repo / '.worktrees/manual tree'
        git(self.repo, 'worktree', 'add', '-q', '--detach', tree)
        before = fixtures.snapshot(self.repo)
        for checkout, start, source in ((self.repo, self.repo, 'startup'),
                                         (self.repo, self.repo / 'sub', 'clear'),
                                         (tree, tree, 'compact'), (tree, tree / 'sub', 'resume')):
            text = self.event(start, source=source)
            self.assertIn(json.dumps(str(checkout)), text)
            self.assertIn('"project": "sample"', text)
            self.assertIn(ck.PREFIX, text)
            self.assertEqual(self.event(start, 'UserPromptSubmit'), '')
        self.assertEqual(before, fixtures.snapshot(self.repo))
        self.assertEqual(self.event(tree, 'SessionEnd'), '')
        self.assertFalse(list((ck.state() / 'sessions').iterdir()))

    def test_k02_k03_follow_real_prefix_to_current_exception(self):
        self.invoke('apply')
        self.case.run_cli('apply', *self.case.team)
        text = self.event(self.repo)
        prefix = shlex.split(text.split('cwd use ')[1].splitlines()[0])

        def query(*args):
            return json.loads(subprocess.check_output([*prefix, *args], cwd=self.repo / 'sub'))

        locator = query('discover')['items'][0]
        selectors = (*fixtures.IDENTITY, '--revision', locator['revision'])
        entry = query('read', *selectors)
        self.assertTrue(entry['complete'])
        self.assertIn('ownership', entry['content']['Conclusion'])
        self.assertIn('bypass', entry['content']['Exceptions'])
        for route, expected in (('public', True), ('direct', False)):
            result = query('check', *selectors, '--entrypoint', route, '--environment', 'test',
                           '--evidence', '{"gateway":"enabled"}')
            self.assertEqual(result['reusable'], expected)

    def test_k07_k08_k17_switch_clone_missing_source_and_disable(self):
        self.invoke('apply')
        self.case.public()
        a = self.repo
        b = self.case.root / 'second'
        clone = self.case.root / 'clone'
        for target in (b, clone):
            git(a, 'clone', '-q', a, target)
        self.case.run_cli('apply', *self.case.team)
        self.case.run_cli('apply', '--project', 'other', '--owner', 'fixture', '--personal', 'AGENTS.md', cwd=b)
        self.assertEqual(self.event(clone), '')
        self.assertEqual(self.event(self.case.root), '')
        self.assertIn('"sample"', self.event(a))
        other = self.event(b, 'UserPromptSubmit')
        self.assertIn('"other"', other)
        self.assertNotIn(str(a), other)
        self.assertEqual(self.event(clone, 'UserPromptSubmit'), ck.RESET)
        self.assertEqual(self.event(clone, 'UserPromptSubmit'), '')
        self.assertEqual(self.event(clone), '')
        self.assertIn('"sample"', self.event(a, 'UserPromptSubmit'))
        self.case.shared.rename(self.case.root / 'moved')
        self.assertEqual(self.event(a, 'UserPromptSubmit'), ck.GAP)
        self.case.run_cli('disable')
        self.assertEqual(self.event(a, 'UserPromptSubmit'), ck.RESET)
        self.assertEqual(self.event(a), '')
        self.assertFalse(fixtures.snapshot(self.case.drafts))

    def test_history_after_end_does_not_restore_old_scope(self):
        self.invoke('apply')
        self.case.run_cli('apply', *self.case.team)
        self.assertIn('"sample"', self.event(self.repo))
        self.assertEqual(self.event(self.repo, 'SessionEnd'), '')
        self.case.run_cli('disable')
        clone = self.case.root / 'other'
        git(self.repo, 'clone', '-q', self.repo, clone)
        for source, cwd in (('resume', self.repo), ('resume', clone), ('compact', clone), ('fork', clone)):
            self.assertEqual(self.event(cwd, source=source), ck.RESET)
        self.assertEqual(self.event(clone), '')

    def test_k09_only_authorized_capture_guidance(self):
        self.invoke('apply')
        self.case.run_cli('apply', *self.case.team)
        msg = 'Synthetic correction -> capture via the approved inbox.'
        payload = dict(hook_event_name='SessionStart', session_id='fixture', cwd=str(self.repo))
        selected = ck.resolve(self.repo)
        for access in (['read'], ['read', 'draft']):
            with patch.object(ck, 'resolve', return_value=dict(selected, capture_guidance=msg, access=access)):
                text = ck.context(payload)
                self.assertEqual(text.endswith(msg), 'draft' in access)
                self.assertIn(ck.PREFIX, text)

    def test_malformed_input_never_controls_permission(self):
        for payload in (None, {}, dict(hook_event_name='PreToolUse'), ['invalid'],
                        dict(hook_event_name='SessionStart', session_id='test', cwd='relative')):
            self.assertFalse(self.invoke('hook', payload))


if __name__ == '__main__':
    unittest.main()
