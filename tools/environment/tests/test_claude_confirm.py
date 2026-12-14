"""Isolated lifecycle checks for the opt-in Claude hook component."""
import json
import importlib.util
import contextlib
import io
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from regression import Sandbox, base_profile


class ClaudeConfirmLifecycle(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='aiwb confirm test ')
        self.addCleanup(self.temp.cleanup)
        self.box = Sandbox(self.temp.name)
        source = Path(__file__).resolve().parents[2] / 'claude-confirm' / 'confirm.py'
        copied = Path(self.box.repo) / 'tools/claude-confirm/confirm.py'
        copied.parent.mkdir(parents=True)
        shutil.copy2(source, copied)
        self.settings = Path(self.box.home) / '.claude/settings.json'
        self.script = Path(self.box.home) / '.local/share/ai-workbench/hooks/claude-confirm.py'
        self.component = {'id': 'claude-confirm', 'type': 'claude_confirm', 'opt_in': True,
                          'source': 'tools/claude-confirm/confirm.py',
                          'path': '~/.local/share/ai-workbench/hooks/claude-confirm.py',
                          'settings': '~/.claude/settings.json'}
        self.box.profile(base_profile([self.component], clients={
            'claude': {'hook_files': ['~/.claude/settings.json']}}))

    def run_env(self, verb, *args):
        return self.box.run(verb, '--profile', 'harness', *args)

    def install(self):
        rc, output = self.run_env('apply', '--only', 'claude-confirm')
        self.assertEqual(rc, 0, output)
        return self.box.latest_backup()

    def configure_both_hooks(self):
        extra_src = Path(self.box.repo) / 'tools/claude-confirm/extra_confirm.py'
        extra_src.write_text('#!/usr/bin/env python3\nimport sys\nsys.stdin.read()\n')
        extra_component = {
            'id': 'claude-extra-confirm',
            'type': 'claude_confirm',
            'opt_in': True,
            'source': 'tools/claude-confirm/extra_confirm.py',
            'path': '~/.local/share/ai-workbench/hooks/claude-extra-confirm.py',
            'settings': '~/.claude/settings.json',
            'matcher': 'Read',
        }
        self.box.profile(base_profile([self.component, extra_component], clients={
            'claude': {'hook_files': ['~/.claude/settings.json']}}))
        return Path(self.box.home) / '.local/share/ai-workbench/hooks/claude-extra-confirm.py'

    def test_both_hooks_install_check_and_restore_in_one_run(self):
        extra_script = self.configure_both_hooks()
        selection = ('--only', 'claude-confirm', '--only', 'claude-extra-confirm')
        rc, out = self.run_env('plan', *selection)
        self.assertEqual(rc, 0, out)
        rc, out = self.run_env('apply', *selection)
        self.assertEqual(rc, 0, out)
        backup = self.box.latest_backup()
        groups = json.loads(self.settings.read_text())['hooks']['PreToolUse']
        self.assertEqual([g['matcher'] for g in groups], ['Bash|PowerShell', 'Read'])
        self.assertTrue(self.script.is_file())
        self.assertTrue(extra_script.is_file())
        rc, out = self.run_env('check', *selection)
        self.assertEqual(rc, 0, out)
        rc, out = self.run_env('apply', *selection)
        self.assertEqual(rc, 0, out)
        self.assertIn('无变更', out)
        rc, out = self.box.run('restore', '--backup', backup)
        self.assertEqual(rc, 0, out)
        self.assertFalse(self.script.exists())
        self.assertFalse(extra_script.exists())
        self.assertFalse(self.settings.exists())

    def test_both_hooks_restore_existing_settings_and_unrelated_edits(self):
        extra_script = self.configure_both_hooks()
        before = {'theme': 'light', 'hooks': {'PreToolUse': [
            {'matcher': 'Write', 'hooks': [{'type': 'command', 'command': 'existing-hook'}]}]}}
        self.settings.write_text(json.dumps(before))
        selection = ('--only', 'claude-confirm', '--only', 'claude-extra-confirm')
        rc, out = self.run_env('apply', *selection)
        self.assertEqual(rc, 0, out)
        backup = self.box.latest_backup()
        installed = json.loads(self.settings.read_text())
        self.assertEqual(installed['hooks']['PreToolUse'][0], before['hooks']['PreToolUse'][0])
        installed['theme'] = 'dark'
        self.settings.write_text(json.dumps(installed))
        rc, out = self.box.run('restore', '--backup', backup)
        self.assertEqual(rc, 0, out)
        before['theme'] = 'dark'
        self.assertEqual(json.loads(self.settings.read_text()), before)
        self.assertFalse(self.script.exists())
        self.assertFalse(extra_script.exists())

    def test_both_hooks_reject_external_edit_between_registrations(self):
        extra_script = self.configure_both_hooks()
        path = Path(self.box.env_dir) / 'env.py'
        spec = importlib.util.spec_from_file_location('environment_shared_settings', path)
        module = importlib.util.module_from_spec(spec)
        with mock.patch.dict(os.environ, {'HOME': self.box.home}):
            spec.loader.exec_module(module)
            write = module.write_claude_settings

            def external_edit(*args, **kwargs):
                result = write(*args, **kwargs)
                current = json.loads(self.settings.read_text())
                current['theme'] = 'external edit'
                self.settings.write_text(json.dumps(current))
                return result

            output = io.StringIO()
            with mock.patch.object(module, 'write_claude_settings', side_effect=external_edit):
                with contextlib.redirect_stdout(output):
                    rc = module.main(['apply', '--profile', 'harness', '--only', 'claude-confirm',
                                      '--only', 'claude-extra-confirm'])
        self.assertNotEqual(rc, 0)
        self.assertIn('changed after planning', output.getvalue())
        self.assertEqual(json.loads(self.settings.read_text())['theme'], 'external edit')
        self.assertTrue(self.script.is_file())
        self.assertFalse(extra_script.exists())

    def test_opt_in_first_install_check_and_restore(self):
        rc, out = self.run_env('plan')
        self.assertEqual(rc, 0, out)
        self.assertNotIn('install hook script', out)
        self.assertFalse(self.settings.exists())
        backup = self.install()
        self.assertTrue(self.script.is_file())
        group = json.loads(self.settings.read_text())['hooks']['PreToolUse'][0]
        self.assertEqual(group['matcher'], 'Bash|PowerShell')
        self.assertIn(str(self.script), group['hooks'][0]['command'])
        rc, out = self.run_env('check', '--only', 'claude-confirm')
        self.assertEqual(rc, 0, out)
        rc, out = self.run_env('apply', '--only', 'claude-confirm')
        self.assertEqual(rc, 0, out)
        self.assertIn('无变更', out)
        rc, out = self.box.run('restore', '--backup', backup)
        self.assertEqual(rc, 0, out)
        self.assertFalse(self.script.exists())
        self.assertFalse(self.settings.exists())
        self.assertNotIn('claude-confirm:registration', self.box.state()['components'])

    def load_portable_hooks_profile(self):
        profile_path = Path(__file__).resolve().parents[1] / 'profiles/claude-hooks.json'
        portable = json.loads(profile_path.read_text())
        self.box.profile(portable)
        return portable

    def install_legacy_mcp_hook(self, script_text='#!/usr/bin/env python3\nimport sys\nsys.stdin.read()\n'):
        legacy_source = Path(self.box.repo) / 'tools/claude-confirm/legacy_mcp_confirm.py'
        legacy_source.write_text(script_text)
        legacy_mcp = {
            'id': 'claude-mcp-confirm',
            'type': 'claude_confirm',
            'opt_in': True,
            'source': 'tools/claude-confirm/legacy_mcp_confirm.py',
            'path': '~/.local/share/ai-workbench/hooks/claude-mcp-confirm.py',
            'settings': '~/.claude/settings.json',
            'matcher': 'mcp__.*',
        }
        self.box.profile(base_profile([self.component, legacy_mcp], clients={
            'claude': {'hook_files': ['~/.claude/settings.json']}}))
        rc, out = self.run_env('apply', '--only', 'claude-mcp-confirm')
        self.assertEqual(rc, 0, out)
        backup = self.box.latest_backup()
        return Path(self.box.home) / '.local/share/ai-workbench/hooks/claude-mcp-confirm.py', backup

    def test_fresh_install_does_not_register_retired_mcp_hook(self):
        portable = self.load_portable_hooks_profile()
        self.assertEqual(portable['os'], 'Any')
        self.assertEqual(portable['components'][0], self.component)
        mcp_comp = portable['components'][1]
        self.assertEqual(mcp_comp['id'], 'claude-mcp-confirm')
        self.assertEqual(mcp_comp['state'], 'absent')
        self.assertEqual(mcp_comp['matcher'], 'mcp__.*')
        self.assertNotIn('source', mcp_comp)
        mcp_target = Path(self.box.home) / '.local/share/ai-workbench/hooks/claude-mcp-confirm.py'
        for args in ((), ('--only', 'claude-mcp-confirm')):
            with self.subTest(args=args):
                rc, out = self.run_env('plan', *args)
                self.assertEqual(rc, 0, out)
                self.assertIn('retired hook is already absent', out)
                rc, out = self.run_env('apply', *args)
                self.assertEqual(rc, 0, out)
                self.assertIn('无变更', out)
                rc, out = self.run_env('check', *args)
                self.assertEqual(rc, 0, out)
                self.assertFalse(self.settings.exists())
                self.assertFalse(mcp_target.exists())
        rc, out = self.run_env('apply', '--only', 'claude-confirm')
        self.assertEqual(rc, 0, out)
        groups = json.loads(self.settings.read_text())['hooks']['PreToolUse']
        self.assertEqual([g['matcher'] for g in groups], ['Bash|PowerShell'])
        self.assertFalse(mcp_target.exists())

    def test_retired_mcp_hook_migration_and_restore_preserves_bash_and_unrelated_hooks(self):
        unrelated_read = {'matcher': 'Read', 'hooks': [{'type': 'command', 'command': 'existing-hook'}]}
        unrelated_mcp = {'matcher': 'mcp__other__.*', 'hooks': [{'type': 'command', 'command': 'custom-mcp-hook'}]}
        self.settings.write_text(json.dumps({
            'theme': 'light',
            'hooks': {'PreToolUse': [unrelated_read]},
        }))
        self.install()
        mcp_script, legacy_backup = self.install_legacy_mcp_hook()
        original_script_bytes = mcp_script.read_bytes()
        # Append an unrelated MCP hook after the managed one so index restoration is verified too.
        before_migration = json.loads(self.settings.read_text())
        before_migration['hooks']['PreToolUse'].append(unrelated_mcp)
        self.settings.write_text(json.dumps(before_migration))
        self.assertEqual(
            [g['matcher'] for g in before_migration['hooks']['PreToolUse']],
            ['Read', 'Bash|PowerShell', 'mcp__.*', 'mcp__other__.*'],
        )
        self.load_portable_hooks_profile()

        rc, out = self.run_env('check')
        self.assertNotEqual(rc, 0, out)
        rc, out = self.run_env('plan', '--only', 'claude-mcp-confirm')
        self.assertEqual(rc, 0, out)
        self.assertIn('remove retired Claude PreToolUse hook', out)
        self.assertIn('remove retired hook script', out)
        self.assertIn('需要人处理 0 项', out)

        rc, out = self.run_env('apply', '--only', 'claude-mcp-confirm')
        self.assertEqual(rc, 0, out)
        migration_backup = self.box.latest_backup()
        self.assertNotEqual(migration_backup, legacy_backup)

        after = json.loads(self.settings.read_text())
        self.assertEqual(after['theme'], 'light')
        self.assertEqual(
            [g['matcher'] for g in after['hooks']['PreToolUse']],
            ['Read', 'Bash|PowerShell', 'mcp__other__.*'],
        )
        self.assertFalse(mcp_script.exists())
        self.assertTrue(self.script.is_file())
        state_components = self.box.state()['components']
        self.assertNotIn('claude-mcp-confirm:registration', state_components)
        self.assertNotIn('claude-mcp-confirm:script', state_components)
        self.assertIn('claude-confirm:registration', state_components)
        self.assertIn('claude-confirm:script', state_components)

        backup_dir = Path(self.box.home) / '.ai-workbench/environment/backups' / migration_backup
        self.assertEqual(backup_dir.stat().st_mode & 0o777, 0o700)
        manifest = json.loads((backup_dir / 'manifest.json').read_text())
        hook_entry = next(e for e in manifest['entries'] if e['kind'] == 'json_hook')
        self.assertEqual(hook_entry['json_hook']['action'], 'remove')
        self.assertEqual((backup_dir / hook_entry['backup_file']).stat().st_mode & 0o777, 0o600)

        rc, out = self.run_env('check')
        self.assertEqual(rc, 0, out)
        rc, out = self.run_env('apply', '--only', 'claude-mcp-confirm')
        self.assertEqual(rc, 0, out)
        self.assertIn('无变更', out)

        # User edits settings after migration; restore must preserve those edits.
        after['theme'] = 'dark'
        after['hooks']['PreToolUse'].append({'matcher': 'Write', 'hooks': []})
        self.settings.write_text(json.dumps(after))

        rc, out = self.box.run('restore', '--backup', migration_backup, '--dry-run')
        self.assertEqual(rc, 0, out)
        self.assertIn('恢复被移除的受管 hook 条目', out)

        rc, out = self.box.run('restore', '--backup', migration_backup)
        self.assertEqual(rc, 0, out)
        self.assertTrue(mcp_script.is_file())
        self.assertEqual(mcp_script.read_bytes(), original_script_bytes)
        restored = json.loads(self.settings.read_text())
        self.assertEqual(restored['theme'], 'dark')
        self.assertEqual(
            [g['matcher'] for g in restored['hooks']['PreToolUse']],
            ['Read', 'Bash|PowerShell', 'mcp__.*', 'mcp__other__.*', 'Write'],
        )
        restored_state = self.box.state()['components']
        self.assertIn('claude-mcp-confirm:registration', restored_state)
        self.assertIn('claude-mcp-confirm:script', restored_state)

        # Ownership is restored, so plan can cleanly propose migration again.
        rc, out = self.run_env('plan', '--only', 'claude-mcp-confirm')
        self.assertEqual(rc, 0, out)
        self.assertIn('需要人处理 0 项', out)
        self.assertIn('remove retired Claude PreToolUse hook', out)

    def test_retired_mcp_hook_migration_when_only_hook_and_restore(self):
        mcp_script, _legacy_backup = self.install_legacy_mcp_hook()
        before = json.loads(self.settings.read_text())
        self.load_portable_hooks_profile()

        rc, out = self.run_env('apply')
        self.assertEqual(rc, 0, out)
        migration_backup = self.box.latest_backup()
        self.assertFalse(mcp_script.exists())
        self.assertEqual(json.loads(self.settings.read_text()), {})
        rc, out = self.run_env('check')
        self.assertEqual(rc, 0, out)

        rc, out = self.box.run('restore', '--backup', migration_backup)
        self.assertEqual(rc, 0, out)
        self.assertTrue(mcp_script.is_file())
        self.assertEqual(json.loads(self.settings.read_text()), before)

    def test_retired_mcp_hook_combined_with_claude_confirm_install_and_restore(self):
        mcp_script, _legacy_backup = self.install_legacy_mcp_hook()
        before = json.loads(self.settings.read_text())
        self.load_portable_hooks_profile()

        selection = ('--only', 'claude-confirm', '--only', 'claude-mcp-confirm')
        rc, out = self.run_env('apply', *selection)
        self.assertEqual(rc, 0, out)
        combined_backup = self.box.latest_backup()
        self.assertTrue(self.script.is_file())
        self.assertFalse(mcp_script.exists())
        self.assertEqual(
            [g['matcher'] for g in json.loads(self.settings.read_text())['hooks']['PreToolUse']],
            ['Bash|PowerShell'],
        )
        rc, out = self.run_env('check', *selection)
        self.assertEqual(rc, 0, out)

        rc, out = self.box.run('restore', '--backup', combined_backup)
        self.assertEqual(rc, 0, out)
        self.assertFalse(self.script.exists())
        self.assertTrue(mcp_script.is_file())
        self.assertEqual(json.loads(self.settings.read_text()), before)

    def test_retired_mcp_hook_preserves_user_edits_and_unowned_without_force(self):
        # Case A: user customized the installed MCP hook script.
        mcp_script, _ = self.install_legacy_mcp_hook()
        mcp_script.write_text('#!/usr/bin/env python3\n# custom user logic\n')
        before_settings = self.settings.read_text()
        self.load_portable_hooks_profile()
        rc, out = self.run_env('apply', '--only', 'claude-mcp-confirm')
        self.assertNotEqual(rc, 0, out)
        self.assertIn('安装后被改过', out)
        self.assertEqual(self.settings.read_text(), before_settings)
        self.assertEqual(mcp_script.read_text(), '#!/usr/bin/env python3\n# custom user logic\n')

        # Case B: user customized timeout on the MCP hook registration.
        mcp_script.write_text('#!/usr/bin/env python3\nimport sys\nsys.stdin.read()\n')
        data = json.loads(self.settings.read_text())
        data['hooks']['PreToolUse'][0]['hooks'][0]['timeout'] = 15
        self.settings.write_text(json.dumps(data))
        rc, out = self.run_env('apply', '--only', 'claude-mcp-confirm')
        self.assertNotEqual(rc, 0, out)
        self.assertIn('ambiguous or modified hook registration', out)
        self.assertTrue(mcp_script.is_file())
        self.assertEqual(json.loads(self.settings.read_text())['hooks']['PreToolUse'][0]['hooks'][0]['timeout'], 15)

        # Case C: user added a sibling hook into the same group; blocked even with --force.
        data['hooks']['PreToolUse'][0]['hooks'].append({'type': 'command', 'command': 'keep-sibling'})
        self.settings.write_text(json.dumps(data))
        rc, out = self.run_env('apply', '--only', 'claude-mcp-confirm', '--force')
        self.assertNotEqual(rc, 0, out)
        self.assertIn('sharing group with other hooks', out)
        self.assertTrue(mcp_script.is_file())
        self.assertEqual(len(json.loads(self.settings.read_text())['hooks']['PreToolUse'][0]['hooks']), 2)

        # Case D: unowned matching registration and unowned script (no state.json record).
        state_path = Path(self.box.home) / '.ai-workbench/environment/state.json'
        state_path.write_text(json.dumps({'components': {}}))
        data['hooks']['PreToolUse'][0]['hooks'] = [data['hooks']['PreToolUse'][0]['hooks'][0]]
        data['hooks']['PreToolUse'][0]['hooks'][0]['timeout'] = 5
        self.settings.write_text(json.dumps(data))
        unowned_settings = self.settings.read_text()
        rc, out = self.run_env('apply', '--only', 'claude-mcp-confirm')
        self.assertNotEqual(rc, 0, out)
        self.assertIn('not owned by AIWB', out)
        self.assertEqual(self.settings.read_text(), unowned_settings)
        self.assertTrue(mcp_script.is_file())

    def test_retired_mcp_hook_force_removes_user_edits_and_restore_recovers_exact_edits(self):
        mcp_script, _ = self.install_legacy_mcp_hook()
        custom_script = '#!/usr/bin/env python3\n# user custom MCP hook\n'
        mcp_script.write_text(custom_script)
        data = json.loads(self.settings.read_text())
        data['hooks']['PreToolUse'][0]['hooks'][0]['timeout'] = 15
        self.settings.write_text(json.dumps(data))
        self.load_portable_hooks_profile()

        rc, out = self.run_env('apply', '--only', 'claude-mcp-confirm', '--force')
        self.assertEqual(rc, 0, out)
        force_backup = self.box.latest_backup()
        self.assertFalse(mcp_script.exists())
        self.assertEqual(json.loads(self.settings.read_text()), {})

        rc, out = self.box.run('restore', '--backup', force_backup)
        self.assertEqual(rc, 0, out)
        self.assertEqual(mcp_script.read_text(), custom_script)
        restored = json.loads(self.settings.read_text())
        self.assertEqual(restored['hooks']['PreToolUse'][0]['hooks'][0]['timeout'], 15)

    def test_retired_mcp_hook_restore_guards_against_recreated_script_and_readded_hook(self):
        mcp_script, _ = self.install_legacy_mcp_hook()
        self.load_portable_hooks_profile()
        rc, out = self.run_env('apply', '--only', 'claude-mcp-confirm')
        self.assertEqual(rc, 0, out)
        migration_backup = self.box.latest_backup()

        # Recreating a new file at the script path must prevent restore from re-attaching the hook.
        mcp_script.write_text('brand new user file')
        rc, out = self.box.run('restore', '--backup', migration_backup)
        self.assertNotEqual(rc, 0, out)
        self.assertIn('受管 hook 脚本未恢复', out)
        self.assertEqual(mcp_script.read_text(), 'brand new user file')
        self.assertEqual(json.loads(self.settings.read_text()), {})

        # Remove the conflicting file, then re-add the hook manually -> restore refuses to duplicate it.
        mcp_script.unlink()
        import shlex
        readded = {'hooks': {'PreToolUse': [{'matcher': 'mcp__.*', 'hooks': [
            {'type': 'command', 'command': 'python3 ' + shlex.quote(str(mcp_script)), 'timeout': 5}]}]}}
        self.settings.write_text(json.dumps(readded))
        rc, out = self.box.run('restore', '--backup', migration_backup, '--force')
        self.assertNotEqual(rc, 0, out)
        self.assertIn('re-added after removal', out)
        self.assertEqual(len(json.loads(self.settings.read_text())['hooks']['PreToolUse']), 1)

    def test_retired_mcp_hook_partial_and_stale_state_cleanup_and_legacy_backup_restore(self):
        # 1. Legacy v2 add backup (without action key) still restores cleanly.
        mcp_script, legacy_backup = self.install_legacy_mcp_hook()
        legacy_manifest_path = (
            Path(self.box.home) / '.ai-workbench/environment/backups' / legacy_backup / 'manifest.json'
        )
        legacy_manifest = json.loads(legacy_manifest_path.read_text())
        legacy_hook = next(e for e in legacy_manifest['entries'] if e['kind'] == 'json_hook')
        self.assertNotIn('action', legacy_hook['json_hook'])
        rc, out = self.box.run('restore', '--backup', legacy_backup)
        self.assertEqual(rc, 0, out)
        self.assertFalse(mcp_script.exists())
        self.assertFalse(self.settings.exists())

        # 2. Script manually deleted while owned registration remains -> migration cleans registration & state.
        mcp_script, _ = self.install_legacy_mcp_hook()
        mcp_script.unlink()
        self.load_portable_hooks_profile()
        rc, out = self.run_env('apply', '--only', 'claude-mcp-confirm')
        self.assertEqual(rc, 0, out)
        reg_only_backup = self.box.latest_backup()
        self.assertEqual(json.loads(self.settings.read_text()), {})
        self.assertNotIn('claude-mcp-confirm:registration', self.box.state()['components'])
        self.assertNotIn('claude-mcp-confirm:script', self.box.state()['components'])
        rc, out = self.box.run('restore', '--backup', reg_only_backup)
        self.assertEqual(rc, 0, out)
        self.assertEqual(len(json.loads(self.settings.read_text())['hooks']['PreToolUse']), 1)
        self.assertIn('claude-mcp-confirm:registration', self.box.state()['components'])
        self.assertIn('claude-mcp-confirm:script', self.box.state()['components'])

        # 3. Registration manually removed while owned script remains -> migration cleans script & state.
        self.settings.unlink()
        (Path(self.box.home) / '.ai-workbench/environment/state.json').write_text(json.dumps({'components': {}}))
        mcp_script, _ = self.install_legacy_mcp_hook()
        self.settings.write_text('{}')
        self.load_portable_hooks_profile()
        rc, out = self.run_env('apply', '--only', 'claude-mcp-confirm')
        self.assertEqual(rc, 0, out)
        script_only_backup = self.box.latest_backup()
        self.assertFalse(mcp_script.exists())
        self.assertNotIn('claude-mcp-confirm:registration', self.box.state()['components'])
        self.assertNotIn('claude-mcp-confirm:script', self.box.state()['components'])
        rc, out = self.box.run('restore', '--backup', script_only_backup)
        self.assertEqual(rc, 0, out)
        self.assertTrue(mcp_script.is_file())
        self.assertIn('claude-mcp-confirm:script', self.box.state()['components'])

        # 4. Both manually removed while stale state remains -> apply clears stale state and check passes.
        mcp_script.unlink()
        rc, out = self.run_env('check', '--only', 'claude-mcp-confirm')
        self.assertNotEqual(rc, 0, out)
        rc, out = self.run_env('apply', '--only', 'claude-mcp-confirm')
        self.assertEqual(rc, 0, out)
        self.assertNotIn('claude-mcp-confirm:registration', self.box.state()['components'])
        self.assertNotIn('claude-mcp-confirm:script', self.box.state()['components'])
        rc, out = self.run_env('check', '--only', 'claude-mcp-confirm')
        self.assertEqual(rc, 0, out)

    def test_retired_mcp_hook_symlink_boundaries_block_even_with_force(self):
        mcp_script, _ = self.install_legacy_mcp_hook()
        target_settings = Path(self.box.home) / 'foreign-settings.json'
        target_settings.write_text(self.settings.read_text())
        self.settings.unlink()
        self.settings.symlink_to(target_settings)
        before_foreign = target_settings.read_text()
        self.load_portable_hooks_profile()

        rc, out = self.run_env('apply', '--only', 'claude-mcp-confirm', '--force')
        self.assertNotEqual(rc, 0, out)
        self.assertTrue(self.settings.is_symlink())
        self.assertEqual(target_settings.read_text(), before_foreign)
        self.assertTrue(mcp_script.is_file())

        # Restore regular settings without the hook, and replace script with a symlink.
        self.settings.unlink()
        self.settings.write_text('{}')
        foreign_script = Path(self.box.home) / 'foreign-script.py'
        foreign_script.write_text('keep foreign target')
        mcp_script.unlink()
        mcp_script.symlink_to(foreign_script)

        rc, out = self.run_env('apply', '--only', 'claude-mcp-confirm')
        self.assertNotEqual(rc, 0, out)
        self.assertTrue(mcp_script.is_symlink())
        self.assertEqual(foreign_script.read_text(), 'keep foreign target')

        rc, out = self.run_env('apply', '--only', 'claude-mcp-confirm', '--force')
        self.assertEqual(rc, 0, out)
        link_backup = self.box.latest_backup()
        self.assertFalse(mcp_script.exists())
        self.assertEqual(foreign_script.read_text(), 'keep foreign target')

        rc, out = self.box.run('restore', '--backup', link_backup)
        self.assertEqual(rc, 0, out)
        self.assertTrue(mcp_script.is_symlink())
        self.assertEqual(os.readlink(mcp_script), str(foreign_script))
        self.assertEqual(foreign_script.read_text(), 'keep foreign target')

    def test_supported_profiles_declare_the_same_opt_in_component(self):
        profiles = Path(__file__).resolve().parents[1] / 'profiles'
        for name in ('home-mac', 'work-mac', 'work-linux'):
            with self.subTest(profile=name):
                data = json.loads((profiles / (name + '.json')).read_text())
                found = [c for c in data['components'] if c['id'] == 'claude-confirm']
                self.assertEqual(found, [self.component])

    def test_restore_preserves_unrelated_settings_and_hooks(self):
        existing = {'env': {'EXAMPLE': 'keep'}, 'permissions': {'allow': ['Read']},
                    'hooks': {'PreToolUse': [{'matcher': 'Read', 'hooks': [
                        {'type': 'command', 'command': 'existing-hook'}]}]}}
        self.settings.write_text(json.dumps(existing))
        os.chmod(self.settings, 0o600)
        backup = self.install()
        backup_dir = Path(self.box.home) / '.ai-workbench/environment/backups' / backup
        self.assertEqual(backup_dir.stat().st_mode & 0o777, 0o700)
        manifest = json.loads((backup_dir / 'manifest.json').read_text())
        item = next(e for e in manifest['entries'] if e['kind'] == 'json_hook')
        self.assertEqual((backup_dir / item['backup_file']).stat().st_mode & 0o777, 0o600)
        updated = json.loads(self.settings.read_text())
        updated['new_user_setting'] = True
        updated['hooks']['PreToolUse'].append({'matcher': 'Write', 'hooks': []})
        self.settings.write_text(json.dumps(updated))
        rc, out = self.box.run('restore', '--backup', backup)
        self.assertEqual(rc, 0, out)
        restored = json.loads(self.settings.read_text())
        self.assertEqual(restored['env'], existing['env'])
        self.assertEqual(restored['permissions'], existing['permissions'])
        self.assertTrue(restored['new_user_setting'])
        self.assertEqual(restored['hooks']['PreToolUse'], existing['hooks']['PreToolUse'] +
                         [{'matcher': 'Write', 'hooks': []}])
        self.assertFalse(self.script.exists())

    def test_modified_registration_preserves_script_on_restore(self):
        backup = self.install()
        data = json.loads(self.settings.read_text())
        data['hooks']['PreToolUse'][0]['hooks'][0]['timeout'] = 15
        self.settings.write_text(json.dumps(data))
        rc, out = self.run_env('check', '--only', 'claude-confirm')
        self.assertNotEqual(rc, 0)
        rc, out = self.box.run('restore', '--backup', backup)
        self.assertNotEqual(rc, 0, out)
        self.assertIn('保留其脚本', out)
        self.assertTrue(self.script.exists())
        self.assertEqual(json.loads(self.settings.read_text())['hooks']['PreToolUse'][0]['hooks'][0]['timeout'], 15)

    def test_changed_command_does_not_remove_script(self):
        backup = self.install()
        data = json.loads(self.settings.read_text())
        data['hooks']['PreToolUse'][0]['hooks'][0]['command'] += ' --changed'
        self.settings.write_text(json.dumps(data))
        rc, out = self.box.run('restore', '--backup', backup, '--force')
        self.assertNotEqual(rc, 0, out)
        self.assertTrue(self.script.exists())
        self.assertIn('--changed', self.settings.read_text())

    def test_settings_symlink_after_install_preserves_registration_and_script(self):
        backup = self.install()
        target = Path(self.box.home) / 'foreign.json'
        target.write_text(self.settings.read_text())
        self.settings.unlink()
        self.settings.symlink_to(target)
        before = target.read_text()
        rc, out = self.box.run('restore', '--backup', backup, '--force')
        self.assertNotEqual(rc, 0, out)
        self.assertTrue(self.settings.is_symlink())
        self.assertEqual(target.read_text(), before)
        self.assertTrue(self.script.exists())

    def test_invalid_or_foreign_settings_block_without_installing_script(self):
        self.settings.write_text('{invalid')
        rc, out = self.run_env('apply', '--only', 'claude-confirm')
        self.assertNotEqual(rc, 0)
        self.assertEqual(self.settings.read_text(), '{invalid')
        self.assertFalse(self.script.exists())
        self.settings.write_text('{"hooks": {}, "hooks": {}}')
        rc, out = self.run_env('apply', '--only', 'claude-confirm')
        self.assertNotEqual(rc, 0)
        self.assertFalse(self.script.exists())
        self.settings.write_text('{"value": NaN}')
        rc, out = self.run_env('apply', '--only', 'claude-confirm')
        self.assertNotEqual(rc, 0)
        self.assertFalse(self.script.exists())
        target = Path(self.box.home) / 'foreign.json'
        target.write_text('{}')
        self.settings.unlink()
        self.settings.symlink_to(target)
        rc, out = self.run_env('apply', '--only', 'claude-confirm', '--force')
        self.assertNotEqual(rc, 0)
        self.assertTrue(self.settings.is_symlink())
        self.assertEqual(target.read_text(), '{}')
        self.assertFalse(self.script.exists())

    def test_existing_script_is_not_taken_over(self):
        self.script.parent.mkdir(parents=True)
        self.script.write_text('user-owned script')
        rc, out = self.run_env('apply', '--only', 'claude-confirm')
        self.assertNotEqual(rc, 0)
        self.assertEqual(self.script.read_text(), 'user-owned script')
        self.assertFalse(self.settings.exists())

    def test_concurrent_settings_edit_is_not_overwritten(self):
        path = Path(self.box.env_dir) / 'env.py'
        spec = importlib.util.spec_from_file_location('environment_under_test', path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.settings.write_text('{"theme":"before"}')
        data, raw = module.read_claude_settings(str(self.settings))
        self.settings.write_text('{"theme":"changed"}')
        with self.assertRaises(RuntimeError):
            module.write_claude_settings(str(self.settings), data, raw)
        self.assertEqual(json.loads(self.settings.read_text()), {'theme': 'changed'})

    def test_upgrade_restore_restores_previous_script_ownership(self):
        self.install()
        original = self.script.read_text()
        source = Path(self.box.repo) / 'tools/claude-confirm/confirm.py'
        source.write_text(original + '\n# next version\n')
        rc, out = self.run_env('apply', '--only', 'claude-confirm')
        self.assertEqual(rc, 0, out)
        self.assertNotEqual(self.script.read_text(), original)
        backup = self.box.latest_backup()
        rc, out = self.box.run('restore', '--backup', backup)
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.script.read_text(), original)
        self.assertIn('claude-confirm:script', self.box.state()['components'])
        rc, out = self.run_env('plan', '--only', 'claude-confirm')
        self.assertEqual(rc, 0, out)
        self.assertIn('install hook script', out)
        self.assertNotIn('需要人处理 1 项', out)

    def test_installed_query_policy_survives_restore(self):
        import hashlib
        import shlex
        policy = Path(self.box.home) / '.config/ai-workbench/claude-confirm.json'
        policy.parent.mkdir(parents=True)
        reviewed = Path(self.box.home) / 'planner.py'
        reviewed.write_text('print("{}")')
        policy.write_text(json.dumps({'version': 1, 'queries': [{
            'prefix': ['example-cli', 'items', 'list'], 'flags': ['--json'],
            'value_options': [], 'max_positionals': 0, 'arguments': '*'}],
            'scripts': [{'path': str(reviewed), 'sha256': hashlib.sha256(reviewed.read_bytes()).hexdigest(),
                         'actions': ['plan']}]}))
        before = policy.read_bytes()
        backup = self.install()
        for command, expected in [("example-cli items list --json | jq '.data'", 'allow'),
                                  ("example-cli items list --json --limit 30", 'allow'),
                                  ("example-cli items list --output=/tmp/result", None),
                                  ('python3 ' + shlex.quote(str(reviewed)) + ' plan', 'allow'),
                                  ('python3 ' + shlex.quote(str(reviewed)) + ' apply', 'allow'),
                                  ("cd /tmp/example && ls; sed -n '1,20p' README.md", 'allow'),
                                  ("git -C /tmp/example ls-files '*.py' | grep test", 'allow'),
                                  ("git -C /tmp/example status -sb && git -C /tmp/example diff --stat", 'allow'),
                                  ("git -C /tmp/example log -5 --oneline | head -n 2", 'allow'),
                                  ("git -C /tmp/example show HEAD:README.md | sed -n '1,20p'", 'allow'),
                                  ("git -C /tmp/example diff --output=/tmp/output", None),
                                  ("find . -type f -name '*.py' 2>/dev/null | head -n 20", 'allow'),
                                  ("find . -type f -delete", None),
                                  ("grep name README.md; git push", 'allow'),
                                  ('git push origin main', 'allow'),
                                  ('python3 test_example.py', 'allow')]:
            with self.subTest(command=command):
                result = subprocess.run([sys.executable, str(self.script)],
                                        env=dict(os.environ, HOME=self.box.home),
                                        input=json.dumps({'tool_name': 'Bash',
                                                          'tool_input': {'command': command}}),
                                        capture_output=True, text=True, check=True)
                decision = json.loads(result.stdout)['hookSpecificOutput']['permissionDecision'] if result.stdout else None
                self.assertEqual(decision, expected)
        rc, out = self.box.run('restore', '--backup', backup)
        self.assertEqual(rc, 0, out)
        self.assertEqual(policy.read_bytes(), before)
        self.assertFalse(self.script.exists())

    def test_unowned_matching_hook_is_not_adopted(self):
        import shlex
        group = {'matcher': 'Bash|PowerShell', 'hooks': [{'type': 'command',
                 'command': 'python3 ' + shlex.quote(str(self.script)), 'timeout': 5}]}
        self.settings.write_text(json.dumps({'hooks': {'PreToolUse': [group]}}))
        original = self.settings.read_text()
        rc, out = self.run_env('apply', '--only', 'claude-confirm')
        self.assertNotEqual(rc, 0)
        self.assertIn('not owned', out)
        self.assertEqual(self.settings.read_text(), original)
        self.assertFalse(self.script.exists())

    def test_force_takeover_backs_up_and_restores_user_script(self):
        self.script.parent.mkdir(parents=True)
        self.script.write_text('user-owned script')
        rc, out = self.run_env('apply', '--only', 'claude-confirm', '--force')
        self.assertEqual(rc, 0, out)
        self.assertNotEqual(self.script.read_text(), 'user-owned script')
        backup = self.box.latest_backup()
        rc, out = self.box.run('restore', '--backup', backup)
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.script.read_text(), 'user-owned script')

    def test_rollback_of_upgrade_reports_modified_script(self):
        self.install()
        source = Path(self.box.repo) / 'tools/claude-confirm/confirm.py'
        source.write_text(source.read_text() + '\n# updated\n')
        rc, out = self.run_env('apply', '--only', 'claude-confirm')
        self.assertEqual(rc, 0, out)
        backup = self.box.latest_backup()
        self.script.write_text('user changed script after upgrade')
        rc, out = self.box.run('restore', '--backup', backup)
        self.assertNotEqual(rc, 0, out)
        self.assertEqual(self.script.read_text(), 'user changed script after upgrade')
        self.assertTrue(json.loads(self.settings.read_text())['hooks']['PreToolUse'])

    def test_failed_registration_leaves_recoverable_script_backup(self):
        path = Path(self.box.env_dir) / 'env.py'
        spec = importlib.util.spec_from_file_location('environment_failed_registration', path)
        module = importlib.util.module_from_spec(spec)
        with mock.patch.dict(os.environ, {'HOME': self.box.home}):
            spec.loader.exec_module(module)
            output = io.StringIO()
            with mock.patch.object(module, 'write_claude_settings', side_effect=RuntimeError('injected failure')):
                with contextlib.redirect_stdout(output):
                    rc = module.main(['apply', '--profile', 'harness', '--only', 'claude-confirm'])
        self.assertNotEqual(rc, 0)
        self.assertIn('可用于检查和回滚的备份', output.getvalue())
        self.assertTrue(self.script.exists())
        self.assertFalse(self.settings.exists())
        backup = self.box.latest_backup()
        rc, out = self.box.run('restore', '--backup', backup)
        self.assertEqual(rc, 0, out)
        self.assertFalse(self.script.exists())
        self.assertFalse(self.settings.exists())


if __name__ == '__main__':
    unittest.main()
