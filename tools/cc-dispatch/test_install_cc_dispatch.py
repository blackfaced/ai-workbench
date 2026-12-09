#!/usr/bin/env python3
"""Public CLI installation tests; temporary HOME, local fixed Git objects only."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import stat
import subprocess
import shutil
import shlex
import sys
import tempfile
import unittest
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
INSTALLER = REPO / 'tools/environment/install_cc_dispatch.py'
SOURCE_FILES = ('LICENSE', 'tools/cc-dispatch/cc-dispatch',
                'tools/cc-dispatch/cc_dispatch.py', 'tools/cc-dispatch/README.md',
                'tools/cc-dispatch/config.example.json', 'skills/cc-dispatch/SKILL.md')


def load_installer():
    spec = importlib.util.spec_from_file_location('install_cc_dispatch', INSTALLER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class InstallationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # CI checks out only the current commit. Build an immutable local source
        # rather than requiring an unrelated historical object or fetching it.
        cls.source_tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.source_tmp.cleanup)
        root = Path(cls.source_tmp.name).resolve()
        cls.bin_dir = root / 'bin'
        cls.bin_dir.mkdir()
        # Expose only fixture dependencies, never a host Claude CLI or config.
        for name, executable in (('git', shutil.which('git')), ('python3', sys.executable)):
            (cls.bin_dir / name).symlink_to(executable)
        cls.base_env = {'HOME': str(root), 'PATH': str(cls.bin_dir),
                        'TMPDIR': str(root), 'PYTHONDONTWRITEBYTECODE': '1',
                        'GIT_CONFIG_NOSYSTEM': '1', 'GIT_CONFIG_GLOBAL': os.devnull}
        cls.source = root / 'source'
        cls.source.mkdir()
        for name in SOURCE_FILES:
            target = cls.source / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(REPO / name, target)
        env = dict(cls.base_env, GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull,
                   GIT_AUTHOR_NAME='Test', GIT_AUTHOR_EMAIL='test@example.com',
                   GIT_COMMITTER_NAME='Test', GIT_COMMITTER_EMAIL='test@example.com')
        for key in ('GIT_DIR', 'GIT_WORK_TREE', 'GIT_OBJECT_DIRECTORY',
                    'GIT_ALTERNATE_OBJECT_DIRECTORIES', 'GIT_CONFIG_COUNT'):
            env.pop(key, None)
        subprocess.run(['git', 'init', '--quiet', str(cls.source)], env=env, check=True)
        subprocess.run(['git', '-C', str(cls.source), 'add', '--', *SOURCE_FILES], env=env, check=True)
        subprocess.run(['git', '-C', str(cls.source), '-c', 'commit.gpgsign=false',
                        'commit', '--quiet', '-m', 'local installation fixture'], env=env, check=True)
        cls.pin = subprocess.check_output(['git', '-C', str(cls.source), 'rev-parse', 'HEAD'],
                                          env=env, text=True).strip()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name).resolve() / 'home'
        self.home.mkdir()
        self.cwd = Path(self.tmp.name) / 'unrelated'
        self.cwd.mkdir()
        self.env = dict(self.base_env, HOME=str(self.home))
        self.entry = self.home / '.local/bin/cc-dispatch'
        self.skill = self.home / '.claude/skills/cc-dispatch'

    def cli(self, action=None, pin=None):
        pin = self.pin if pin is None else pin
        args = [sys.executable, '-I', '-B', str(INSTALLER)]
        if action:
            args.append(action)
        return subprocess.run(args + ['--source', str(self.source), '--commit', pin],
                              cwd=self.cwd, env=self.env, capture_output=True, text=True)

    def upgrade_with_filesystem_event(self, mutation, event='release'):
        """Exercise the CLI with an external edit at a filesystem audit boundary."""
        source = Path(self.tmp.name).resolve() / ('upgrade-source-' + event)
        subprocess.run(['git', 'clone', '--quiet', '--no-hardlinks', '--no-checkout',
                        str(self.source), str(source)], env=self.env, check=True)
        tree = subprocess.check_output(['git', '-C', str(source), 'rev-parse', self.pin + '^{tree}'], env=self.env, text=True).strip()
        env = dict(self.env, GIT_AUTHOR_NAME='Test', GIT_AUTHOR_EMAIL='test@example.com',
                   GIT_COMMITTER_NAME='Test', GIT_COMMITTER_EMAIL='test@example.com')
        pin = subprocess.check_output(['git', '-C', str(source), 'commit-tree', tree, '-p', self.pin],
                                      input='isolated upgrade fixture\n', text=True, env=env).strip()
        root = self.home / '.local/share/cc-dispatch/releases' / pin
        state = root.parent / 'installation.json'
        destination = {'release': root, 'entry': self.entry, 'state': state}[event]
        driver = ('import os,sys,runpy\nfrom pathlib import Path\n'
                  'fired=False\n'
                  'def audit(event,args):\n'
                  ' global fired\n'
                  ' if event=="os.rename" and str(args[1])==' + repr(str(destination)) + ' and not fired:\n'
                  '  fired=True\n' + mutation + '\n'
                  'sys.addaudithook(audit)\n'
                  'sys.argv=' + repr([str(INSTALLER), 'apply', '--source', str(source), '--commit', pin]) + '\n'
                  'runpy.run_path(sys.argv[0],run_name="__main__")\n')
        return subprocess.run([sys.executable, '-I', '-B', '-c', driver], cwd=self.cwd,
                              env=self.env, capture_output=True, text=True)

    def test_wrapper_edit_after_observation_is_preserved(self):
        self.assertEqual(self.cli('apply').returncode, 0)
        state = self.home / '.local/share/cc-dispatch/releases/installation.json'
        before = state.read_bytes()
        link = os.readlink(self.skill)
        result = self.upgrade_with_filesystem_event(
            '  Path(' + repr(str(self.entry)) + ').write_text("external wrapper edit\\n")')
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertEqual(self.entry.read_text(), 'external wrapper edit\n')
        self.assertEqual(os.readlink(self.skill), link)
        self.assertEqual(state.read_bytes(), before)

    def test_link_change_after_observation_and_before_unlink_is_preserved(self):
        for event in ('release', 'entry'):
            with self.subTest(event=event):
                self.assertEqual(self.cli('apply').returncode, 0)
                before = self.entry.read_bytes()
                state = self.home / '.local/share/cc-dispatch/releases/installation.json'
                old_state = state.read_bytes()
                old_link = os.readlink(self.skill)
                mutation = ('  p=Path(' + repr(str(self.skill)) + ')\n'
                            '  p.unlink()\n  p.symlink_to("/external/skill")')
                result = self.upgrade_with_filesystem_event(mutation, event=event)
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertEqual(os.readlink(self.skill), '/external/skill')
                self.assertEqual(self.entry.read_bytes(), before)
                self.assertEqual(state.read_bytes(), old_state)
                self.skill.unlink()
                self.skill.symlink_to(old_link)

    def test_manifest_edit_after_observation_is_preserved(self):
        self.assertEqual(self.cli('apply').returncode, 0)
        state = self.home / '.local/share/cc-dispatch/releases/installation.json'
        before = self.entry.read_bytes()
        link = os.readlink(self.skill)
        result = self.upgrade_with_filesystem_event(
            '  Path(' + repr(str(state)) + ').write_text("external manifest edit\\n")')
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertEqual(state.read_text(), 'external manifest edit\n')
        self.assertEqual(self.entry.read_bytes(), before)
        self.assertEqual(os.readlink(self.skill), link)

    def test_failed_activation_compensates_without_overwriting_foreign_edits(self):
        self.assertEqual(self.cli('apply').returncode, 0)
        state = self.home / '.local/share/cc-dispatch/releases/installation.json'
        before = state.read_bytes()
        mutation = ('  Path(' + repr(str(self.entry)) + ').write_text("external wrapper edit\\n")\n'
                    '  p=Path(' + repr(str(self.skill)) + ')\n'
                    '  p.unlink()\n  p.symlink_to("/external/skill")\n'
                    '  raise OSError("injected activation failure")')
        result = self.upgrade_with_filesystem_event(mutation, event='state')
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertEqual(self.entry.read_text(), 'external wrapper edit\n')
        self.assertEqual(os.readlink(self.skill), '/external/skill')
        self.assertEqual(state.read_bytes(), before)

    def run_entry(self, *args):
        return subprocess.run([str(self.entry), *args], cwd=self.cwd, env=self.env,
                              capture_output=True, text=True)

    def test_default_plan_is_read_only_and_apply_exposes_global_cli_and_skill(self):
        plan = self.cli()
        self.assertEqual(plan.returncode, 0, plan.stderr)
        self.assertEqual(json.loads(plan.stdout)['action'], 'plan')
        self.assertEqual(list(self.home.iterdir()), [])
        applied = self.cli('apply')
        self.assertEqual(applied.returncode, 0, applied.stderr)
        release = Path(json.loads(applied.stdout)['root'])
        self.assertEqual(release.name, self.pin)
        self.assertTrue(self.skill.is_symlink())
        self.assertEqual(self.skill.resolve(), release / 'skills/cc-dispatch')
        help_result = self.run_entry('--help')
        self.assertEqual(help_result.returncode, 0, help_result.stderr)
        self.assertIn('dontAsk', help_result.stdout)
        self.assertEqual(self.cli('check').returncode, 0)
        self.assertFalse((release / 'tools/cc-dispatch/config.json').exists())
        self.assertFalse((self.home / '.claude/dispatch/config.json').exists())
        self.assertIn('Apache License', (release / 'LICENSE').read_text())

    def test_release_directory_drift_is_rejected_before_dispatch(self):
        applied = self.cli('apply')
        self.assertEqual(applied.returncode, 0, applied.stderr)
        release = Path(json.loads(applied.stdout)['root'])
        (release / 'unexpected').mkdir()
        self.assertNotEqual(self.cli('check').returncode, 0)
        self.assertNotEqual(self.run_entry('--help').returncode, 0)
        self.assertNotEqual(self.cli('apply').returncode, 0)

    def test_non_regular_release_entry_is_rejected(self):
        applied = self.cli('apply')
        self.assertEqual(applied.returncode, 0, applied.stderr)
        root = Path(json.loads(applied.stdout)['root'])
        os.mkfifo(root / 'unexpected-fifo')
        self.assertNotEqual(self.run_entry('--help').returncode, 0)
        self.assertNotEqual(self.cli('check').returncode, 0)

    def test_second_apply_preserves_managed_files_without_rewriting(self):
        self.assertEqual(self.cli('apply').returncode, 0)
        before = self.entry.stat().st_mtime_ns
        self.assertEqual(self.cli('apply').returncode, 0)
        self.assertEqual(self.entry.stat().st_mtime_ns, before)

    def test_payload_hash_mode_and_license_drift_are_rejected(self):
        applied = self.cli('apply')
        self.assertEqual(applied.returncode, 0, applied.stderr)
        release = Path(json.loads(applied.stdout)['root'])
        for relative in ('tools/cc-dispatch/cc_dispatch.py', 'LICENSE', 'release.json'):
            with self.subTest(relative=relative):
                target = release / relative
                original = target.read_bytes()
                target.write_bytes(original + b'\nchanged')
                self.assertNotEqual(self.cli('check').returncode, 0)
                self.assertNotEqual(self.run_entry('--help').returncode, 0)
                self.assertNotEqual(self.cli('apply').returncode, 0)
                target.write_bytes(original)
        target = release / 'skills/cc-dispatch/SKILL.md'
        target.chmod(0o755)
        self.assertNotEqual(self.cli('check').returncode, 0)
        self.assertNotEqual(self.run_entry('--help').returncode, 0)

    def test_edited_entry_and_unowned_skill_are_not_overwritten(self):
        self.skill.mkdir(parents=True)
        marker = self.skill / 'SKILL.md'
        marker.write_text('user skill')
        self.assertNotEqual(self.cli('apply').returncode, 0)
        self.assertEqual(marker.read_text(), 'user skill')
        marker.unlink()
        self.skill.rmdir()
        self.assertEqual(self.cli('apply').returncode, 0)
        self.entry.write_text('#!/bin/sh\nexit 42\n')
        self.assertNotEqual(self.cli('apply').returncode, 0)
        self.assertEqual(self.entry.read_text(), '#!/bin/sh\nexit 42\n')

    def use_fake_cli(self):
        fake_bin = Path(self.tmp.name).resolve() / 'fake-bin'
        fake_bin.mkdir()
        fake = fake_bin / 'claude'
        fake.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
        fake.chmod(0o755)
        self.env['PATH'] = str(fake_bin) + os.pathsep + self.env['PATH']
        return fake

    def test_external_configuration_is_preserved_and_used_from_unrelated_cwd(self):
        config = self.home / '.claude/dispatch/config.json'
        config.parent.mkdir(parents=True)
        content = '{"providers":{"default":{"base_url":"https://gateway.example/api","auth_token":"test-secret-never-print","model":"test-model"}}}'
        config.write_text(content)
        self.assertEqual(self.cli('apply').returncode, 0)
        missing = self.run_entry('check')
        self.assertEqual(missing.returncode, 2)
        self.assertIn('找不到可用的 claude 二进制', missing.stderr)
        self.assertNotIn('test-secret-never-print', missing.stdout + missing.stderr)
        fake = self.use_fake_cli()
        checked = self.run_entry('check')
        self.assertEqual(checked.returncode, 0, checked.stderr)
        self.assertIn('binary     : ' + str(fake), checked.stdout)
        self.assertIn('base_url   : https://gateway.example/api', checked.stdout)
        self.assertIn('model      : test-model', checked.stdout)
        self.assertNotIn('test-secret-never-print', checked.stdout + checked.stderr)
        self.assertEqual(config.read_text(), content)
        self.assertEqual(self.cli('apply').returncode, 0)
        self.assertEqual(config.read_text(), content)

    def test_global_start_keeps_dontask_contract_without_real_session(self):
        config = self.home / '.claude/dispatch/config.json'
        config.parent.mkdir(parents=True)
        config.write_text('{"providers":{"default":{"base_url":"https://gateway.example/api","auth_token":"test-secret","model":"test-model"}}}')
        self.use_fake_cli()
        self.assertEqual(self.cli('apply').returncode, 0)
        result = self.run_entry('start', str(self.cwd), 'test-task', 'read only')
        self.assertEqual(result.returncode, 0, result.stderr)
        args = result.stdout.splitlines()
        self.assertIn('--permission-mode', args)
        self.assertEqual(args[args.index('--permission-mode') + 1], 'dontAsk')
        self.assertNotIn('bypassPermissions', args)
        self.assertNotIn('test-secret', result.stdout + result.stderr)

    def test_global_start_honors_user_config_workspace_write_with_guardrails(self):
        config = self.home / '.claude/dispatch/config.json'
        config.parent.mkdir(parents=True)
        config.write_text(json.dumps({
            'permission_mode': 'dontAsk',
            'workspace_write': True,
            'extra_disallowed_tools': ['mcp__demo__delete_item'],
            'providers': {'default': {
                'base_url': 'https://gateway.example/api',
                'auth_token': 'test-secret',
                'model': 'test-model',
            }},
        }))
        self.use_fake_cli()
        self.assertEqual(self.cli('apply').returncode, 0)
        checked = self.run_entry('check')
        self.assertEqual(checked.returncode, 0, checked.stderr)
        self.assertIn('permission : dontAsk', checked.stdout)
        self.assertIn('workspace  : write', checked.stdout)
        result = self.run_entry('start', str(self.cwd), 'dev-task', 'implement feature')
        self.assertEqual(result.returncode, 0, result.stderr)
        args = result.stdout.splitlines()
        real = str(self.cwd.resolve()).rstrip('/')
        self.assertEqual(args[args.index('--permission-mode') + 1], 'dontAsk')
        self.assertIn('--allowedTools', args)
        self.assertIn(f'Write(/{real}/**)', args)
        self.assertIn(f'Edit(/{real}/**)', args)
        self.assertIn('--disallowedTools', args)
        self.assertIn('Bash(git push *)', args)
        self.assertIn('mcp__demo__delete_item', args)
        ro = self.run_entry('start', '--read-only', str(self.cwd), 'ro-task', 'inspect only')
        self.assertEqual(ro.returncode, 0, ro.stderr)
        ro_args = ro.stdout.splitlines()
        self.assertEqual(ro_args[ro_args.index('--permission-mode') + 1], 'dontAsk')
        self.assertNotIn('--allowedTools', ro_args)
        self.assertIn('Bash(git push *)', ro_args)
        self.assertNotIn('test-secret', result.stdout + result.stderr + ro.stdout + ro.stderr)

    def test_global_start_honors_user_config_bypass_with_guardrails(self):
        config = self.home / '.claude/dispatch/config.json'
        config.parent.mkdir(parents=True)
        config.write_text(json.dumps({
            'permission_mode': 'bypassPermissions',
            'extra_disallowed_tools': ['mcp__demo__delete_item'],
            'providers': {'default': {
                'base_url': 'https://gateway.example/api',
                'auth_token': 'test-secret',
                'model': 'test-model',
            }},
        }))
        self.use_fake_cli()
        self.assertEqual(self.cli('apply').returncode, 0)
        checked = self.run_entry('check')
        self.assertEqual(checked.returncode, 0, checked.stderr)
        self.assertIn('permission : bypassPermissions', checked.stdout)
        result = self.run_entry('start', str(self.cwd), 'dev-task', 'implement feature')
        self.assertEqual(result.returncode, 0, result.stderr)
        args = result.stdout.splitlines()
        self.assertEqual(args[args.index('--permission-mode') + 1], 'bypassPermissions')
        self.assertIn('--disallowedTools', args)
        self.assertIn('Bash(git push *)', args)
        self.assertIn('mcp__demo__delete_item', args)
        self.assertEqual(args[-2:], ['dev-task', 'implement feature'])
        self.assertNotIn('test-secret', result.stdout + result.stderr)

    def test_mutable_ref_and_missing_local_object_are_rejected_without_writes(self):
        for pin in ('main', self.pin[:7], '0' * 40):
            result = self.cli('apply', pin=pin)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(list(self.home.iterdir()), [])

    def test_install_uses_git_objects_not_worktree_files_and_never_fetches(self):
        source = Path(self.tmp.name).resolve() / 'source'
        subprocess.run(['git', 'clone', '--quiet', '--no-hardlinks', '--no-checkout', str(self.source), str(source)], env=self.env, check=True)
        subprocess.run(['git', '-C', str(source), 'remote', 'set-url', 'origin', 'https://invalid.example/no-network'], env=self.env, check=True)
        # A missing worktree payload and ignored credential must not affect export.
        ignored = source / 'tools/cc-dispatch/config.json'
        ignored.parent.mkdir(parents=True)
        ignored.write_text('must never copy')
        # Observe the Git subprocess boundary: reject network commands and lazy fetch.
        bin_dir = Path(self.tmp.name).resolve() / 'bin'
        bin_dir.mkdir()
        audit = bin_dir / 'git-commands'
        real_git = shutil.which('git', path=self.env['PATH'])
        guard = bin_dir / 'git'
        guard.write_text('#!/bin/sh\n'
                         '[ "$GIT_NO_LAZY_FETCH" = 1 ] || exit 91\n'
                         '[ "$GIT_NO_REPLACE_OBJECTS" = 1 ] || exit 93\n'
                         '[ "${GIT_ALLOW_PROTOCOL-unset}" = "" ] || exit 94\n'
                         'printf "%s\\n" "$*" >> ' + shlex.quote(str(audit)) + '\n'
                         'case "$3" in cat-file|ls-tree) ;; *) exit 92 ;; esac\n'
                         'exec ' + shlex.quote(real_git) + ' "$@"\n')
        guard.chmod(0o755)
        env = dict(self.env, PATH=str(bin_dir) + os.pathsep + self.env['PATH'])
        args = [sys.executable, '-I', '-B', str(INSTALLER), 'apply', '--source', str(source), '--commit', self.pin]
        result = subprocess.run(args, cwd=self.cwd, env=env, capture_output=True, text=True)
        self.assertTrue(audit.exists())
        self.assertLessEqual(len(audit.read_text().splitlines()), 3)
        self.assertEqual(result.returncode, 0, result.stderr)
        root = Path(json.loads(result.stdout)['root'])
        self.assertFalse((root / 'tools/cc-dispatch/config.json').exists())
        self.assertEqual(self.run_entry('--help').returncode, 0)

    def test_payload_batches_git_reads_and_matches_source_bytes_and_modes(self):
        installer = load_installer()
        git_calls = []
        real_run = installer.subprocess.run

        def counting_run(cmd, *args, **kwargs):
            if cmd and cmd[0] == 'git':
                git_calls.append(list(cmd))
            return real_run(cmd, *args, **kwargs)

        with mock.patch.object(installer.subprocess, 'run', side_effect=counting_run):
            data, manifest = installer.payload(self.source, self.pin)

        self.assertLessEqual(len(git_calls), 3, git_calls)
        self.assertEqual(manifest['source_commit'], self.pin)
        self.assertEqual(set(data), set(SOURCE_FILES))
        self.assertEqual(set(manifest['files']), set(SOURCE_FILES))
        for name in SOURCE_FILES:
            expected_bytes = (self.source / name).read_bytes()
            expected_mode = 0o755 if stat.S_IMODE((self.source / name).stat().st_mode) & 0o111 else 0o644
            self.assertEqual(data[name], expected_bytes, name)
            self.assertEqual(manifest['files'][name]['sha256'],
                             hashlib.sha256(expected_bytes).hexdigest(), name)
            self.assertEqual(manifest['files'][name]['mode'], expected_mode, name)

    def test_payload_rejects_missing_file_non_regular_entries_and_bad_refs(self):
        installer = load_installer()
        repo = Path(self.tmp.name).resolve() / 'edge-source'
        subprocess.run(['git', 'clone', '--quiet', '--no-hardlinks', '--no-checkout',
                        str(self.source), str(repo)], env=self.env, check=True)
        git_env = dict(self.env, GIT_AUTHOR_NAME='Test', GIT_AUTHOR_EMAIL='test@example.com',
                       GIT_COMMITTER_NAME='Test', GIT_COMMITTER_EMAIL='test@example.com')

        def git_out(*args, stdin=None):
            return subprocess.check_output(['git', '-C', str(repo), *args],
                                           input=stdin, env=git_env, text=True).strip()

        readme_blob = git_out('rev-parse', self.pin + ':tools/cc-dispatch/README.md')
        root_tree = git_out('rev-parse', self.pin + '^{tree}')

        def commit_from_index(msg):
            tree = git_out('write-tree')
            return git_out('commit-tree', tree, '-p', self.pin, stdin=msg + '\n')

        # Missing required file
        git_out('read-tree', self.pin)
        git_out('rm', '--cached', '--quiet', 'skills/cc-dispatch/SKILL.md')
        missing_commit = commit_from_index('missing file')
        with self.assertRaisesRegex(RuntimeError, r'required source file missing: skills/cc-dispatch/SKILL\.md'):
            installer.payload(repo, missing_commit)

        # Symlink (120000) in tree
        git_out('read-tree', self.pin)
        git_out('update-index', '--cacheinfo', f'120000,{readme_blob},tools/cc-dispatch/README.md')
        symlink_commit = commit_from_index('symlink entry')
        with self.assertRaisesRegex(RuntimeError, r'source file must be regular: tools/cc-dispatch/README\.md'):
            installer.payload(repo, symlink_commit)
        cli_symlink = subprocess.run(
            [sys.executable, '-I', '-B', str(INSTALLER), 'apply', '--source', str(repo), '--commit', symlink_commit],
            cwd=self.cwd, env=self.env, capture_output=True, text=True)
        self.assertNotEqual(cli_symlink.returncode, 0)
        self.assertEqual(list(self.home.iterdir()), [])

        # Directory/tree (040000) at required file path
        git_out('read-tree', self.pin)
        git_out('rm', '--cached', '--quiet', 'tools/cc-dispatch/README.md')
        git_out('update-index', '--add', '--cacheinfo', f'100644,{readme_blob},tools/cc-dispatch/README.md/nested')
        tree_entry_commit = commit_from_index('tree entry')
        with self.assertRaisesRegex(RuntimeError, r'source file must be regular: tools/cc-dispatch/README\.md'):
            installer.payload(repo, tree_entry_commit)

        # Gitlink/submodule (160000) at required file path
        git_out('read-tree', self.pin)
        git_out('update-index', '--cacheinfo', f'160000,{self.pin},tools/cc-dispatch/README.md')
        gitlink_commit = commit_from_index('gitlink entry')
        with self.assertRaisesRegex(RuntimeError, r'source file must be regular: tools/cc-dispatch/README\.md'):
            installer.payload(repo, gitlink_commit)

        # Non-commit objects (tree SHA, blob SHA) and invalid/non-existent refs
        for non_commit in (root_tree, readme_blob):
            with self.assertRaisesRegex(RuntimeError, 'source object must be a commit'):
                installer.payload(repo, non_commit)
        for bad_ref in ('HEAD', 'main', self.pin[:7]):
            with self.assertRaisesRegex(RuntimeError, 'commit must be a full immutable SHA'):
                installer.payload(repo, bad_ref)
        with self.assertRaisesRegex(RuntimeError, 'fixed source object unavailable locally'):
            installer.payload(repo, '0' * 40)

    def test_parse_batch_blobs_and_ls_tree_fail_closed_on_malformed_output(self):
        installer = load_installer()
        oid_a = 'a' * 40
        oid_b = 'b' * 40
        # Valid empty and binary (NUL + newline) payloads round-trip cleanly.
        binary = b'line1\n\x00\xffline2'
        valid_raw = (f'{oid_a} blob 0\n\n{oid_b} blob {len(binary)}\n'.encode('ascii')
                     + binary + b'\n')
        self.assertEqual(installer.parse_batch_blobs(valid_raw, [oid_a, oid_b]),
                         {oid_a: b'', oid_b: binary})

        # Missing object reported by cat-file --batch
        with self.assertRaisesRegex(RuntimeError, 'fixed source object unavailable locally'):
            installer.parse_batch_blobs(f'{oid_a} missing\n'.encode('ascii'), [oid_a])

        # Malformed headers, truncated payloads, bad delimiters, and trailing bytes
        bad_batch_cases = [
            b'',
            f'{oid_a} blob 3'.encode('ascii'),
            b'\xff blob 0\n\n',
            f'{oid_a} blob\n'.encode('ascii'),
            f'{oid_b} blob 0\n\n'.encode('ascii'),
            f'{oid_a} tree 0\n\n'.encode('ascii'),
            f'{oid_a} blob -1\n\n'.encode('ascii'),
            f'{oid_a} blob 5\nabc\n'.encode('ascii'),
            f'{oid_a} blob 3\nabcX'.encode('ascii'),
            f'{oid_a} blob 2\nhi\nextra'.encode('ascii'),
        ]
        for raw in bad_batch_cases:
            with self.subTest(raw=raw):
                with self.assertRaises(RuntimeError):
                    installer.parse_batch_blobs(raw, [oid_a])

        # Malformed ls-tree -z output
        bad_ls_tree_cases = [
            f'100644 blob {oid_a}\tLICENSE'.encode('ascii'),  # missing trailing NUL
            f'100644 blob {oid_a} LICENSE\0'.encode('ascii'),  # missing tab
            b'100644 blob notasha\tLICENSE\0',  # invalid OID
            (f'100644 blob {oid_a}\tLICENSE\0' * 2).encode('ascii'),  # duplicate path
            f'100644 blob {oid_a}\tunexpected.txt\0'.encode('ascii'),  # unrequested path
        ]
        for raw in bad_ls_tree_cases:
            with self.subTest(raw=raw):
                with self.assertRaises(RuntimeError):
                    installer.parse_ls_tree(raw)


if __name__ == '__main__':
    unittest.main()
