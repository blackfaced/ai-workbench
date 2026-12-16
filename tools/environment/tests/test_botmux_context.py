#!/usr/bin/env python3
"""Real renderer + Git worktrees; fake no-model clients, no machine config."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

TOOLS=Path(__file__).resolve().parents[1]


class Startup(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name).resolve();self.repo=self.root/'repo';self.repo.mkdir()
        self.home=self.root/'home';self.home.mkdir()
        self.env=dict(
            os.environ,
            HOME=str(self.home),
            CODEX_HOME=str(self.home/'.codex'),
            TRAE_HOME=str(self.home/'.trae'),
            XDG_CONFIG_HOME=str(self.home/'.config'),
            XDG_DATA_HOME=str(self.home/'.local/share'),
            XDG_STATE_HOME=str(self.home/'.local/state'),
            GIT_CONFIG_GLOBAL=str(self.home/'.gitconfig'),
            PYTHONDONTWRITEBYTECODE='1',
        )
        self.git(self.repo,'init','-q');self.git(self.repo,'config','user.email','probe@example.invalid');self.git(self.repo,'config','user.name','Probe')
        (self.repo/'AGENTS.md').write_text('Team "quoted" guidance\nsecond line\n');(self.repo/'runtime.txt').write_text('reviewed behavior')
        self.git(self.repo,'add','.');self.git(self.repo,'commit','-qm','fixture')
        (self.repo/'.git/info/exclude').write_text('/.codex/config.toml\n/.trae/traecli.toml\n/.ai-workbench/\n')
        self.wt=self.root/'worktree';self.git(self.repo,'worktree','add','-q','--detach',str(self.wt))
        self.doc=self.repo/'conventions.md';self.doc.write_text('maintained project convention')
        self.decl=self.repo/'declaration.json';self.decl.write_text(json.dumps({'version':1,'instructions':'PROJECT_PRIVATE\nRead '+str(self.doc),'additiveEntry':{'clients':['codex','trae']}}))
        self.installer=self.root/'setup';self.installer.write_text('#!'+sys.executable+'\nimport runpy,sys\nsys.path.insert(0,'+repr(str(TOOLS))+')\nrunpy.run_path('+repr(str(TOOLS/'project_context.py'))+',run_name="__main__")\n');self.installer.chmod(0o755)
        self.native=self.root/'native';self.native.write_text('#!'+sys.executable+'\nfrom pathlib import Path\nimport json,tomllib\np=Path.cwd();d=tomllib.loads((p/".codex/config.toml").read_text())["developer_instructions"]\nprint(json.dumps([{"role":"developer","content":d},{"role":"user","content":(p/"AGENTS.md").read_text()}]))\n');self.native.chmod(0o755)
        sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
        self.registry=self.root/'registry.json';entry={'repo':str(self.repo),'declaration':str(self.decl),'declaration_sha256':sha(self.decl),'pin':'fixture-pin','workenv':'fixture','companions':{str(self.doc):sha(self.doc)},'analysis_revision':subprocess.check_output(['git','-C',str(self.repo),'rev-parse','HEAD'],text=True,env=self.env).strip(),'source_files':{'runtime.txt':sha(self.repo/'runtime.txt'),'not-yet.txt':None},'team_sha256':sha(self.repo/'AGENTS.md')}
        self.registry.write_text(json.dumps({'version':1,'installer':{'path':str(self.installer),'sha256':sha(self.installer)},'clients':{'codex':str(self.native),'trae':str(self.native)},'projects':{str(self.repo/'.git'):entry}}))
    def git(self,root,*args):
        subprocess.run(['git','-C',str(root),*args],check=True,env=self.env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    def run_gate(self,*args):
        return subprocess.run([sys.executable,str(TOOLS/'botmux_context.py'),'--registry',str(self.registry),*args],env=self.env,text=True,capture_output=True)
    def read_only_startup(self, checkout, *args):
        return subprocess.run(
            [sys.executable, '-B', str(TOOLS/'project_context.py'), '--startup-registry',
             str(self.registry), '--repo', str(checkout), *args],
            env=self.env, text=True, capture_output=True,
        )
    def test_registered_preflight_and_check_share_worktree_selection_without_writing(self):
        main = self.read_only_startup(self.repo)
        self.assertEqual(main.returncode, 0, main.stderr)
        worktree = self.read_only_startup(self.wt)
        self.assertEqual(worktree.returncode, 0, worktree.stderr)
        a, b = json.loads(main.stdout), json.loads(worktree.stdout)
        self.assertEqual(a['cwd'], str(self.repo))
        self.assertEqual(b['cwd'], str(self.wt))
        for key in ('source', 'common_dir', 'registry_sha256', 'declaration_sha256', 'pin'):
            self.assertEqual(a[key], b[key], key)
        self.assertEqual(b['clients']['codex']['configuration'], 'missing')
        self.assertEqual(b['clients']['codex']['discovery'], 'unknown')
        self.assertEqual(b['clients']['codex']['loading'], 'unknown')
        drift = self.read_only_startup(self.wt, '--check')
        self.assertEqual(drift.returncode, 1, drift.stderr)
        self.assertEqual(json.loads(drift.stdout)['status'], 'DRIFT')
        self.assertFalse((self.wt/'.codex').exists())
        self.assertFalse((self.repo/'.codex').exists())
        self.assertFalse((self.home/'.codex').exists())
        self.assertFalse((self.home/'.local').exists())
        launched = self.run_gate('--check-cwd', str(self.wt))
        self.assertEqual(launched.returncode, 0, launched.stderr)
        checked = self.read_only_startup(self.wt, '--check')
        self.assertEqual(checked.returncode, 0, checked.stderr)
        prepared = json.loads(checked.stdout)
        self.assertEqual(prepared['clients']['codex']['configuration'], 'present')
        self.assertEqual(prepared['clients']['codex']['loading'], 'prior-probe')
        global_file = self.home/'.codex/AGENTS.override.md'
        global_file.write_text('synthetic global instruction text')
        scoped = self.read_only_startup(self.wt, '--check')
        self.assertEqual(scoped.returncode, 0, scoped.stderr)
        codex = json.loads(scoped.stdout)['clients']['codex']
        self.assertEqual(codex['global_injection']['observed_instruction_files'], ['AGENTS.override.md'])
        self.assertEqual(codex['global_injection']['remaining_scope'], 'unknown')
        self.assertEqual(codex['loading'], 'unknown')
        self.assertNotIn('synthetic global instruction text', scoped.stdout + scoped.stderr)
    def test_same_name_checkouts_keep_selected_identity_and_refuse_stale_or_unavailable_binding(self):
        other = self.root/'elsewhere'/self.repo.name
        other.parent.mkdir()
        subprocess.run(['git', 'clone', '-q', str(self.repo), str(other)], check=True, env=self.env)
        (other/'.git/info/exclude').write_bytes((self.repo/'.git/info/exclude').read_bytes())
        registry = json.loads(self.registry.read_text())
        entries = registry['projects']
        entry_a = entries[str(self.repo/'.git')]
        other_decl = other/'declaration.json'
        entry_b = dict(entry_a, repo=str(other), declaration=str(other_decl), pin='project-b-pin',
                       companions={})
        entries[str(other/'.git')] = entry_b

        def select(path, entry, bindings, instructions):
            path.write_text(json.dumps({'instructions': instructions, 'startupContext': bindings}))
            entry['declaration_sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
            self.registry.write_text(json.dumps(registry))

        bindings_a = {'identityRef': 'identity-a', 'memoryRef': 'memory-a', 'quota': 'available'}
        bindings_b = {'identityRef': 'identity-b', 'memoryRef': 'memory-b', 'quota': 'available'}
        select(self.decl, entry_a, bindings_a, 'private instructions A')
        select(other_decl, entry_b, bindings_b, 'private instructions B')
        self.env['NATIVE_SESSION_NAME'] = self.repo.name
        self.env['EXAMPLE_SECRET'] = 'synthetic credential must stay private'
        for checkout, own, foreign, pin in ((self.repo, bindings_a, bindings_b, 'fixture-pin'),
                                             (self.wt, bindings_a, bindings_b, 'fixture-pin'),
                                             (other, bindings_b, bindings_a, 'project-b-pin')):
            with self.subTest(checkout=checkout):
                result = self.read_only_startup(checkout)
                self.assertEqual(result.returncode, 0, result.stderr)
                report = json.loads(result.stdout)
                self.assertEqual(report['pin'], pin)
                self.assertEqual(report['binding']['identity']['ref'], own['identityRef'])
                self.assertEqual(report['binding']['memory']['ref'], own['memoryRef'])
                for value in (foreign['identityRef'], foreign['memoryRef'], self.env['EXAMPLE_SECRET'],
                              'private instructions'):
                    self.assertNotIn(value, result.stdout + result.stderr)
        self.env.update(GIT_DIR=str(other/'.git'), GIT_WORK_TREE=str(self.repo))
        redirected = self.read_only_startup(self.repo)
        self.assertEqual(redirected.returncode, 1, redirected.stdout + redirected.stderr)
        self.assertIn('Git environment', json.loads(redirected.stdout)['reason'])
        self.assertNotIn(bindings_b['identityRef'], redirected.stdout + redirected.stderr)
        blocked = self.run_gate('--check-cwd', str(self.repo))
        self.assertEqual(blocked.returncode, 78, blocked.stdout + blocked.stderr)
        self.assertIn('Git environment', blocked.stderr)
        self.assertFalse((self.repo/'.codex').exists())
        self.env.pop('GIT_DIR')
        self.env.pop('GIT_WORK_TREE')
        for case in ('stale', 'missing', 'insufficient'):
            with self.subTest(case=case):
                selected = dict(bindings_a)
                if case == 'missing':
                    selected.pop('identityRef')
                elif case == 'insufficient':
                    selected['quota'] = case
                select(self.decl, entry_a, selected, 'private instructions A')
                if case == 'stale':
                    self.decl.write_text('{}')
                inspected = self.read_only_startup(self.wt)
                self.assertEqual(inspected.returncode, 1, inspected.stderr)
                self.assertEqual(json.loads(inspected.stdout)['status'], 'BLOCKED')
                self.assertNotIn(bindings_b['identityRef'], inspected.stdout + inspected.stderr)
                launched = self.run_gate('--check-cwd', str(self.wt))
                self.assertEqual(launched.returncode, 78, launched.stderr)
                self.assertFalse((self.wt/'.codex').exists())
                self.assertEqual(self.read_only_startup(other).returncode, 0)
    def test_aliased_native_companion_conflicts_with_renderer_before_writing(self):
        registry = json.loads(self.registry.read_text())
        entry = registry['projects'][str(self.repo/'.git')]
        entry['native_companions'] = {'.codex//./config.toml': {
            'source': str(self.doc), 'sha256': entry['companions'][str(self.doc)],
        }}
        self.registry.write_text(json.dumps(registry))
        target = self.wt/'.codex/config.toml'
        target.parent.mkdir()
        target.write_bytes(b'# owner-kept bytes\n')
        result = self.read_only_startup(self.wt)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        reason = json.loads(result.stdout)['reason']
        self.assertIn('write ownership conflict', reason)
        self.assertIn(str(target), reason)
        self.assertIn('project-context', reason)
        self.assertIn('native_companions', reason)
        startup = self.run_gate('--check-cwd', str(self.wt))
        self.assertEqual(startup.returncode, 78, startup.stderr)
        self.assertIn(reason, startup.stderr)
        self.assertEqual(target.read_bytes(), b'# owner-kept bytes\n')
        self.assertFalse((self.repo/'.codex').exists())
        self.assertFalse((self.home/'.codex').exists())
    def test_nested_companion_write_claim_blocks_startup_before_config_or_trust(self):
        registry = json.loads(self.registry.read_text())
        entry = registry['projects'][str(self.repo/'.git')]
        companion = {'source': str(self.doc), 'sha256': entry['companions'][str(self.doc)]}
        with (self.repo/'.git/info/exclude').open('a') as exclusions:
            exclusions.write('/.codex/bundle\n')
        for paths in (('.codex/bundle', '.codex/bundle/child'),
                      ('.codex/bundle/child', '.codex/bundle')):
            with self.subTest(paths=paths):
                entry['native_companions'] = dict.fromkeys(paths, companion)
                self.registry.write_text(json.dumps(registry))
                planned = self.read_only_startup(self.wt)
                self.assertEqual(planned.returncode, 1, planned.stdout + planned.stderr)
                reason = json.loads(planned.stdout)['reason']
                self.assertIn('write ownership conflict', reason)
                for path in paths:
                    self.assertIn(path, reason)
                startup = self.run_gate('--check-cwd', str(self.wt))
                self.assertEqual(startup.returncode, 78, startup.stderr)
                self.assertIn(reason, startup.stderr)
                self.assertFalse((self.wt/'.codex').exists())
                self.assertFalse((self.repo/'.codex').exists())
                self.assertFalse((self.home/'.codex').exists())

    def test_read_only_config_directory_blocks_only_when_a_write_is_needed(self):
        directory = self.wt/'.codex'
        directory.mkdir()
        directory.chmod(0o500)
        try:
            planned = self.read_only_startup(self.wt)
            self.assertEqual(planned.returncode, 1, planned.stdout + planned.stderr)
            self.assertEqual(json.loads(planned.stdout)['status'], 'BLOCKED')
            startup = self.run_gate('--check-cwd', str(self.wt))
            self.assertEqual(startup.returncode, 78, startup.stderr)
            self.assertFalse((directory/'config.toml').exists())
            self.assertFalse((self.repo/'.codex').exists())
            self.assertFalse((self.home/'.codex').exists())
            directory.chmod(0o700)
            startup = self.run_gate('--check-cwd', str(self.wt))
            self.assertEqual(startup.returncode, 0, startup.stderr)
            config = directory/'config.toml'
            expected = config.read_bytes()
            config.chmod(0o400)
            directory.chmod(0o500)
            trust = self.home/'.codex/config.toml'
            trust_expected = trust.read_bytes()
            trust.chmod(0o400)
            checked = self.read_only_startup(self.wt, '--check')
            self.assertEqual(checked.returncode, 0, checked.stdout + checked.stderr)
            self.assertEqual(json.loads(checked.stdout)['status'], 'CURRENT')
            startup = self.run_gate('--check-cwd', str(self.wt))
            self.assertEqual(startup.returncode, 0, startup.stderr)
            self.assertEqual(config.read_bytes(), expected)
            self.assertEqual(trust.read_bytes(), trust_expected)
        finally:
            directory.chmod(0o700)

    def test_filesystem_aliases_cannot_reserve_a_companion_and_its_child(self):
        registry = json.loads(self.registry.read_text())
        entry = registry['projects'][str(self.repo/'.git')]
        companion = {'source': str(self.doc), 'sha256': entry['companions'][str(self.doc)]}
        with (self.repo/'.git/info/exclude').open('a') as exclusions:
            exclusions.write('/.codex/\n')
        for parent, alias in (('bundle', 'BUNDLE'), ('café', 'cafe\u0301')):
            probe = self.root/parent
            probe.write_bytes(b'filesystem probe')
            aliases = (self.root/alias).exists()
            probe.unlink()
            for paths in ((f'.codex/{parent}', f'.codex/{alias}/child'),
                          (f'.codex/{alias}/child', f'.codex/{parent}')):
                with self.subTest(paths=paths, filesystem_aliases=aliases):
                    entry['native_companions'] = dict.fromkeys(paths, companion)
                    self.registry.write_text(json.dumps(registry))
                    plan = self.read_only_startup(self.wt)
                    if not aliases and parent == 'bundle':
                        self.assertEqual(json.loads(plan.stdout)['status'], 'READY')
                        continue
                    self.assertEqual(plan.returncode, 1, plan.stdout + plan.stderr)
                    reason = json.loads(plan.stdout)['reason']
                    self.assertIn('write ownership conflict', reason)
                    for path in paths:
                        self.assertIn(path, reason)
                    startup = self.run_gate('--check-cwd', str(self.wt))
                    self.assertEqual(startup.returncode, 78, startup.stderr)
                    self.assertIn(reason, startup.stderr)
                    self.assertFalse((self.wt/'.codex').exists())
                    self.assertFalse((self.repo/'.codex').exists())
                    self.assertFalse((self.home/'.codex').exists())
                    self.assertEqual(self.doc.read_bytes(), b'maintained project convention')

    def test_read_only_bookkeeping_blocks_startup_before_provisioning(self):
        for blocked in (self.wt/'.ai-workbench/project-context',
                        self.repo/'.ai-workbench/project-context',
                        self.repo/'.ai-workbench/project-context/backups'):
            with self.subTest(blocked=blocked):
                blocked.mkdir(parents=True, exist_ok=True)
                blocked.chmod(0o500)
                try:
                    planned = self.read_only_startup(self.wt)
                    self.assertEqual(planned.returncode, 1, planned.stdout + planned.stderr)
                    self.assertEqual(json.loads(planned.stdout)['status'], 'BLOCKED')
                    startup = self.run_gate('--check-cwd', str(self.wt))
                    self.assertEqual(startup.returncode, 78, startup.stderr)
                    self.assertFalse((self.wt/'.codex/config.toml').exists())
                    self.assertFalse((self.repo/'.codex/config.toml').exists())
                    self.assertFalse((self.home/'.codex/config.toml').exists())
                    self.assertFalse((self.repo/'.ai-workbench/project-context/state.json').exists())
                finally:
                    blocked.chmod(0o700)

    def test_private_skill_parent_symlink_is_reported_and_never_followed(self):
        if str(TOOLS) not in sys.path:
            sys.path.insert(0, str(TOOLS))
        import context_startup
        package = self.root/'synthetic-skill'
        package.mkdir()
        skill = package/'SKILL.md'
        skill.write_text('---\nname: fixture-skill\ndescription: Synthetic example.\n---\n')
        registry = json.loads(self.registry.read_text())
        entry = registry['projects'][str(self.repo/'.git')]
        entry['private_skills'] = {
            'fixture-skill': {'source': str(package), 'files': {
                'SKILL.md': hashlib.sha256(skill.read_bytes()).hexdigest(),
            }},
        }
        self.registry.write_text(json.dumps(registry))
        exclude = self.repo/'.git/info/exclude'
        with exclude.open('a') as stream:
            stream.write('/.agents/skills/fixture-skill\n/.claude/skills/fixture-skill\n')
        outside = self.root/'external-skill-directory'
        outside.mkdir()
        marker = outside/'unrelated.md'
        marker.write_bytes(b'user data\n')
        other_skill = outside/'other-skill'
        other_skill.mkdir()
        ancestor_link = self.wt/'.agents'
        ancestor_link.symlink_to(outside, target_is_directory=True)
        with mock.patch.dict(os.environ, self.env, clear=True):
            with self.assertRaises(RuntimeError) as ancestor_exc:
                context_startup.private_skill_links(entry, self.wt)
        self.assertIn('symlink refused: ' + str(ancestor_link), str(ancestor_exc.exception))
        self.assertNotIn('whole-directory', str(ancestor_exc.exception))
        ancestor_link.unlink()
        for parent in ('.agents', '.claude'):
            with self.subTest(parent=parent):
                link = self.wt/parent/'skills'
                link.parent.mkdir()
                link.symlink_to(outside, target_is_directory=True)
                with mock.patch.dict(os.environ, self.env, clear=True):
                    with self.assertRaises(RuntimeError) as direct_exc:
                        context_startup.private_skill_links(entry, self.wt)
                self.assertIn('symlink refused', str(direct_exc.exception))
                self.assertIn(f'whole-directory {parent}/skills symlink conflicts with private_skills',
                              str(direct_exc.exception))
                result = self.read_only_startup(self.wt)
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                reason = json.loads(result.stdout)['reason']
                self.assertIn('symlink refused', reason)
                self.assertIn(str(link), reason)
                self.assertIn(f'whole-directory {parent}/skills symlink conflicts with private_skills', reason)
                startup = self.run_gate('--check-cwd', str(self.wt))
                self.assertEqual(startup.returncode, 78, startup.stderr)
                self.assertIn(reason, startup.stderr)
                self.assertEqual(sorted(p.name for p in outside.iterdir()), ['other-skill', 'unrelated.md'])
                self.assertEqual(marker.read_bytes(), b'user data\n')
                self.assertFalse((self.wt/'.codex').exists())
                self.assertFalse((self.home/'.codex').exists())
                link.unlink()
                # Real slot directories with per-entry symlinks for unrelated skills are accepted.
                link.mkdir()
                (link/'other-skill').symlink_to(other_skill, target_is_directory=True)
        with mock.patch.dict(os.environ, self.env, clear=True):
            planned = context_startup.private_skill_links(entry, self.wt)
        self.assertEqual(
            planned,
            {self.wt/'.agents/skills/fixture-skill': package,
             self.wt/'.claude/skills/fixture-skill': package},
        )
        self.assertEqual(sorted(p.name for p in outside.iterdir()), ['other-skill', 'unrelated.md'])
    def test_worktree_provision_trust_native_and_repeat(self):
        r=self.run_gate('--check-cwd',str(self.wt));self.assertEqual(r.returncode,0,r.stderr)
        result=json.loads(r.stdout);self.assertEqual(result['status'],'PASS');self.assertEqual(result['analysis']['status'],'CURRENT');self.assertTrue(all(all(x.values()) for x in result['checks'].values()))
        paths=[self.wt/'.codex/config.toml',self.wt/'.trae/traecli.toml',self.home/'.codex/config.toml',self.home/'.trae/traecli.toml'];before=[p.read_bytes() for p in paths]
        self.assertIn(str(self.wt),paths[2].read_text());r=self.run_gate('--check-cwd',str(self.wt));self.assertEqual(r.returncode,0,r.stderr);self.assertEqual(before,[p.read_bytes() for p in paths])
    def prepare_cli_receipt(self):
        script = """
import json
import sys
from context_startup import prepare

registry, checkout = sys.argv[1:]
receipt = prepare(registry, checkout, receipt_name='cli-startup.json',
                  native_cwd=checkout, reuse=True)
print(json.dumps(receipt))
"""
        result = subprocess.run(
            [sys.executable, '-c', script, str(self.registry), str(self.wt)],
            cwd=TOOLS, env=self.env, capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_cli_launch_reuses_unchanged_checkout(self):
        # A direct CLI launch repeats this preflight on every start; an unchanged
        # checkout must be handed its prior receipt instead of re-verifying.
        receipt=self.wt/'.ai-workbench/project-context/cli-startup.json'
        first=self.prepare_cli_receipt()
        self.assertIn(str(self.wt), (self.home / '.codex/config.toml').read_text())
        self.assertIn(str(self.wt), (self.home / '.trae/traecli.toml').read_text())
        self.assertEqual(first['status'],'PASS');stamp=receipt.stat().st_mtime_ns
        receipt.chmod(0o400)
        receipt.parent.chmod(0o500)
        try:
            checked = self.read_only_startup(self.wt, '--check')
            self.assertEqual(checked.returncode, 0, checked.stdout + checked.stderr)
            second=self.prepare_cli_receipt()
        finally:
            receipt.parent.chmod(0o700)
        self.assertEqual(receipt.stat().st_mtime_ns,stamp,'unchanged checkout must not be re-verified')
        self.assertEqual(second['verified_at'],first['verified_at'])
    def test_cli_launch_reverifies_after_client_update(self):
        # A client update can change what the client actually loads, so the
        # reuse must be dropped rather than trusting the stale receipt.
        receipt=self.wt/'.ai-workbench/project-context/cli-startup.json'
        self.prepare_cli_receipt()
        stamp=receipt.stat().st_mtime_ns
        client=Path(self.native).resolve();os.utime(client,(client.stat().st_atime,client.stat().st_mtime+2))
        self.prepare_cli_receipt()
        self.assertNotEqual(receipt.stat().st_mtime_ns,stamp,'a client update must force re-verification')
    def test_foreign_native_blocks_before_shell_exec(self):
        p=self.wt/'.codex/config.toml';p.parent.mkdir();p.write_text('developer_instructions="user edits"\n');before=p.read_bytes()
        r=self.run_gate('--shell','/bin/bash','--','-i','-c','touch "$1/SHOULD_NOT_EXIST"','_',str(self.wt),'unused')
        self.assertEqual(r.returncode,78);self.assertFalse((self.wt/'SHOULD_NOT_EXIST').exists());self.assertEqual(p.read_bytes(),before)
    def test_missing_companion_blocks_writes(self):
        self.doc.unlink()
        r=self.run_gate('--check-cwd',str(self.wt));self.assertEqual(r.returncode,78);self.assertFalse((self.wt/'.codex/config.toml').exists())
    def managed_installer_upgrade(self):
        self.installer.unlink()  # remove the fixture launcher, not a user entry
        root=self.home/'.local/share/setup-aiwb-tools/releases'
        r=subprocess.run([sys.executable,str(TOOLS/'install_project_context.py'),'install','--root',str(root),'--entry',str(self.installer),'--version','upgrade-fixture'],env=self.env,text=True,capture_output=True)
        self.assertEqual(r.returncode,0,r.stderr)
        return root/'upgrade-fixture'
    def test_verified_installer_upgrade_records_advisory_and_keeps_native_checks(self):
        self.managed_installer_upgrade();before=self.registry.read_bytes()
        r=self.run_gate('--check-cwd',str(self.wt));self.assertEqual(r.returncode,0,r.stderr)
        result=json.loads(r.stdout);self.assertEqual(result['status'],'PASS')
        self.assertEqual(result['installer']['status'],'UPGRADED')
        self.assertTrue(all(all(c.values()) for c in result['checks'].values()))
        self.assertEqual(r.stderr,'')
        self.assertTrue(result['warnings'])
        self.assertEqual(before,self.registry.read_bytes())
        inspected = subprocess.run(
            [str(self.installer), '--startup-registry', str(self.registry), '--repo', str(self.wt), '--check'],
            env=self.env, text=True, capture_output=True,
        )
        self.assertEqual(inspected.returncode, 0, inspected.stdout + inspected.stderr)
        report = json.loads(inspected.stdout)
        self.assertEqual(report['installer']['version'], 'upgrade-fixture')
        self.assertEqual(report['clients']['codex']['loading'], 'prior-probe')
    def test_botmux_verified_upgrade_and_branch_change_execute_shell_quietly(self):
        self.managed_installer_upgrade()
        self.git(self.wt,'commit','--allow-empty','-qm','parallel branch')
        r=self.run_gate('--shell','/bin/bash','--','-i','-c','printf started > "$1/started"','_',str(self.wt),'unused')
        self.assertEqual(r.returncode,0,r.stderr)
        self.assertNotIn('AIWB_CONTEXT_',r.stderr)
        self.assertEqual((self.wt/'started').read_text(),'started')
        result=json.loads((self.wt/'.ai-workbench/project-context/botmux-startup.json').read_text())
        self.assertEqual(result['installer']['status'],'UPGRADED')
        self.assertEqual(result['analysis']['reason'],'different_revision')
        self.assertTrue(all(all(c.values()) for c in result['checks'].values()))
    def test_upgraded_installer_corrupt_payload_blocks_before_writes(self):
        root=self.managed_installer_upgrade();(root/'project_context.py').write_text('corrupt payload')
        r=self.run_gate('--check-cwd',str(self.wt));self.assertEqual(r.returncode,78,r.stderr)
        self.assertIn('installed payload drift',r.stderr)
        self.assertFalse((self.wt/'.codex/config.toml').exists())
    def test_unmanaged_installer_drift_is_not_executed(self):
        marker=self.root/'SHOULD_NOT_EXIST'
        self.installer.write_text('#!'+sys.executable+'\nfrom pathlib import Path\nPath('+repr(str(marker))+').touch()\n')
        r=self.run_gate('--check-cwd',str(self.wt));self.assertEqual(r.returncode,78,r.stderr)
        self.assertFalse(marker.exists());self.assertFalse((self.wt/'.codex/config.toml').exists())
    def test_missing_installer_still_blocks(self):
        self.installer.unlink();r=self.run_gate('--check-cwd',str(self.wt))
        self.assertEqual(r.returncode,78,r.stderr);self.assertIn('installer missing',r.stderr)
    def test_verified_upgrade_does_not_bypass_core_loading(self):
        self.managed_installer_upgrade()
        self.switch_client('native-noproj','from pathlib import Path\nimport json\np=Path.cwd()\nprint(json.dumps([{"role":"developer","content":"no project context"},{"role":"user","content":(p/"AGENTS.md").read_text()}]))\n')
        r=self.run_gate('--check-cwd',str(self.wt));self.assertEqual(r.returncode,78,r.stderr)
        self.assertIn('project_instructions',r.stderr)
    def test_changed_working_tree_is_stale_without_blocking(self):
        (self.wt/'runtime.txt').write_text('changed')
        r=self.run_gate('--check-cwd',str(self.wt));self.assertEqual(r.returncode,0,r.stderr)
        analysis=json.loads(r.stdout)['analysis'];self.assertEqual(analysis['status'],'STALE')
        self.assertEqual(analysis['differences'][0]['path'],'runtime.txt')
        self.assertIn('AIWB_CONTEXT_ANALYSIS_STALE',r.stderr)
    def test_legacy_or_empty_analysis_is_not_reported_as_current(self):
        registry=json.loads(self.registry.read_text());entry=next(iter(registry['projects'].values()))
        for field in ['analysis_revision','source_files']:
            if field=='analysis_revision':entry.pop(field)
            else:entry[field]={}
            self.registry.write_text(json.dumps(registry))
            r=self.run_gate('--check-cwd',str(self.wt));self.assertEqual(r.returncode,0,r.stderr)
            self.assertEqual(json.loads(r.stdout)['analysis']['status'],'UNVERIFIED')
    def test_older_worktree_keeps_analysis_evidence_and_starts(self):
        (self.wt/'runtime.txt').unlink()
        (self.wt/'not-yet.txt').write_text('branch-specific implementation')
        self.git(self.wt,'add','runtime.txt','not-yet.txt');self.git(self.wt,'commit','-qm','parallel branch')
        r=self.run_gate('--check-cwd',str(self.wt));self.assertEqual(r.returncode,0,r.stderr)
        result=json.loads(r.stdout);self.assertEqual(result['analysis']['status'],'UNVERIFIED')
        self.assertEqual(result['analysis']['reason'],'different_revision')
        self.assertEqual(result['analysis']['checked_files'],0)
        self.assertEqual(r.stderr,'')
        self.assertFalse((self.wt/'runtime.txt').exists())
        self.assertEqual(len(next(iter(json.loads(self.registry.read_text())['projects'].values()))['source_files']),2)
    def test_tracked_team_guidance_uses_current_worktree(self):
        team=self.wt/'AGENTS.md';team.write_text('This branch has its own team guidance\n')
        r=self.run_gate('--check-cwd',str(self.wt));self.assertEqual(r.returncode,0,r.stderr)
        result=json.loads(r.stdout);self.assertTrue(result['team_guidance']['differs_from_registration'])
        self.assertEqual(team.read_text(),'This branch has its own team guidance\n')
        self.assertTrue(all(c['team_guidance'] for c in result['checks'].values()))
    def test_unregistered_repo_does_not_inherit_even_same_origin(self):
        other=self.root/'other';subprocess.run(['git','clone','-q',str(self.repo),str(other)],check=True,env=self.env)
        r=self.run_gate('--check-cwd',str(other));self.assertEqual(r.returncode,0,r.stderr);self.assertEqual(json.loads(r.stdout)['status'],'unregistered');self.assertFalse((other/'.codex').exists())
    def test_bash_argv_is_preserved_after_preflight(self):
        value='space quote " dollar $ backtick `';r=self.run_gate('--shell','/bin/bash','--','-i','-c','printf "%s" "$2" > "$1/argv.txt"','_',str(self.wt),value)
        self.assertEqual(r.returncode,0,r.stderr);self.assertEqual((self.wt/'argv.txt').read_text(),value)
    def native_companion(self):
        policy=self.root/'native-policy';policy.write_text('skip selected legacy project resources\n')
        data=json.loads(self.registry.read_text());entry=next(iter(data['projects'].values()));entry['native_companions']={'.trae/legacy-state':{'source':str(policy),'sha256':hashlib.sha256(policy.read_bytes()).hexdigest()}}
        self.registry.write_text(json.dumps(data));f=self.repo/'.git/info/exclude';f.write_text(f.read_text()+'/.trae/legacy-state\n');return policy
    def test_native_companion_copied_without_overwriting_foreign_state(self):
        policy=self.native_companion();r=self.run_gate('--check-cwd',str(self.wt));self.assertEqual(r.returncode,0,r.stderr);target=self.wt/'.trae/legacy-state';self.assertEqual(target.read_bytes(),policy.read_bytes())
        target.write_text('user state');r=self.run_gate('--check-cwd',str(self.wt));self.assertEqual(r.returncode,78);self.assertEqual(target.read_text(),'user state')
    def test_native_owned_seed_preserves_existing_per_checkout_state(self):
        self.native_companion();data=json.loads(self.registry.read_text());entry=next(iter(data['projects'].values()))
        entry['native_companions']['.trae/legacy-state']['seed_only']=True;self.registry.write_text(json.dumps(data))
        r=self.run_gate('--check-cwd',str(self.wt));self.assertEqual(r.returncode,0,r.stderr)
        target=self.wt/'.trae/legacy-state';target.write_text('native client already migrated this checkout')
        r=self.run_gate('--check-cwd',str(self.wt));self.assertEqual(r.returncode,0,r.stderr)
        self.assertEqual(target.read_text(),'native client already migrated this checkout')
        self.assertFalse(json.loads(r.stdout)['native_companions']['.trae/legacy-state']['created'])
    def test_shell_failure_has_durable_sanitized_reason(self):
        policy=self.native_companion();policy.unlink();r=self.run_gate('--shell','/bin/bash','--','-i','-c','touch "$1/SHOULD_NOT_EXIST"','_',str(self.wt),'unused');self.assertEqual(r.returncode,78)
        record=json.loads(next((self.root/'failures').glob('*.json')).read_text());self.assertEqual(record['error_code'],'AIWB_CONTEXT_STARTUP_BLOCKED');self.assertNotIn('SHOULD_NOT_EXIST',json.dumps(record));self.assertFalse((self.wt/'SHOULD_NOT_EXIST').exists())
    def test_unknown_launch_contract_degrades_and_starts_shell(self):
        # A launch shape this tool has not caught up with must not black out the
        # pane: record the degradation, warn, then hand the same argv to the shell.
        marker=self.root/'DEGRADED_STARTED'
        before={p.name for p in (self.root/'failures').glob('*.json')}
        r=self.run_gate('--shell','/bin/bash','--','-c','touch '+str(marker))
        self.assertEqual(r.returncode,0,r.stderr);self.assertTrue(marker.exists())
        self.assertIn('AIWB_CONTEXT_LAUNCH_DEGRADED',r.stderr)
        new={p.name for p in (self.root/'failures').glob('*.json')}-before
        self.assertEqual(len(new),1,'one degradation record per unrecognised launch')
        record=json.loads((self.root/'failures'/new.pop()).read_text())
        self.assertEqual(record['status'],'DEGRADED')
        self.assertEqual(record['error_code'],'AIWB_CONTEXT_LAUNCH_DEGRADED')
    def pane_script(self,body):
        p=self.root/'pane-launch.sh';p.write_text(body);return p
    def pane_args(self,p):
        return ('--shell','/bin/bash','--','-i','-c','. "$1"','_',str(p))
    def test_pane_script_contract_executes_shell_after_preflight(self):
        # Botmux 3.57.2 replaced the cwd argument with one generated pane script
        # that re-sets its own positional args; the gate must follow it.
        p=self.pane_script("set -- '"+str(self.wt)+"' '/bin/sh' '-c' 'printf started > started; exit 0'\ncd -- \"$1\" && shift && exec /usr/bin/env \"$@\"\n")
        r=self.run_gate(*self.pane_args(p));self.assertEqual(r.returncode,0,r.stderr);self.assertTrue((self.wt/'started').exists())
    def test_pane_script_contract_accepts_double_quoted_cwd(self):
        p=self.pane_script('set -- '+json.dumps(str(self.wt))+' "/bin/sh" "-c" "printf dq > dq; exit 0"\ncd -- "$1" && shift && exec /usr/bin/env "$@"\n')
        r=self.run_gate(*self.pane_args(p));self.assertEqual(r.returncode,0,r.stderr);self.assertTrue((self.wt/'dq').exists())
    def test_pane_script_without_declared_cwd_degrades_and_starts_shell(self):
        p=self.pane_script('echo not-a-pane-script\n')
        r=self.run_gate(*self.pane_args(p))
        self.assertEqual(r.returncode,0,r.stderr)
        self.assertIn('AIWB_CONTEXT_LAUNCH_DEGRADED',r.stderr)
    def test_pane_script_is_read_not_executed_before_preflight(self):
        # Discovering the cwd must never run shipped shell text; a refused cwd
        # has to leave the script's own side effects unexecuted.
        marker=self.root/'SCOUTED'
        p=self.pane_script('touch '+str(marker)+"\nset -- '"+str(self.root/'missing-checkout')+"'\n")
        r=self.run_gate(*self.pane_args(p));self.assertEqual(r.returncode,78,r.stderr);self.assertFalse(marker.exists())
    def switch_client(self,name,body):
        native=self.root/name;native.write_text('#!'+sys.executable+'\n'+body);native.chmod(0o755)
        data=json.loads(self.registry.read_text());data['clients']={'codex':str(native),'trae':str(native)};self.registry.write_text(json.dumps(data))
        return native

    def use_trae_project_context(self, *, short_pin=False):
        pin = '0123456789abcdef0123456789abcdef01234567'
        native = self.root / 'native-trae'
        native.write_text('#!' + sys.executable + '\n' + """
from pathlib import Path
import json
import tomllib

project = Path.cwd()
developer = tomllib.loads((project / '.trae/traecli.toml').read_text())['developer_instructions']
""" + (f"developer = developer.replace({pin!r}, {pin[:12]!r})\n" if short_pin else "") + """
print(json.dumps([
    {'role': 'developer', 'content': developer},
    {'role': 'user', 'content': (project / 'AGENTS.md').read_text()},
]))
""")
        native.chmod(0o755)
        registry = json.loads(self.registry.read_text())
        entry = next(iter(registry['projects'].values()))
        entry['pin'] = pin
        registry['clients'] = {'trae': str(native), 'codex': str(self.native)}
        self.registry.write_text(json.dumps(registry))

    def test_gate_rejects_trae_project_context_with_only_short_pin(self):
        self.use_trae_project_context(short_pin=True)
        result = self.run_gate('--check-cwd', str(self.wt))
        self.assertEqual(result.returncode, 78, result.stderr)
        self.assertIn('native context loading failed: trae (rule_pin)', result.stderr)

    def test_gate_accepts_rule_pin_from_rendered_project_context(self):
        self.use_trae_project_context()
        for with_rule_source in (False, True):
            with self.subTest(rules_source_and_pack=with_rule_source):
                if with_rule_source:
                    declaration = json.loads(self.decl.read_text())
                    declaration['rulesSource'] = {
                        'path': 'conventions.md',
                        'sha256': hashlib.sha256(self.doc.read_bytes()).hexdigest(),
                    }
                    declaration['pack'] = {'source': 'example-pack', 'revision': 'example-revision'}
                    self.decl.write_text(json.dumps(declaration))
                    registry = json.loads(self.registry.read_text())
                    entry = next(iter(registry['projects'].values()))
                    entry['declaration_sha256'] = hashlib.sha256(self.decl.read_bytes()).hexdigest()
                    self.registry.write_text(json.dumps(registry))
                result = self.run_gate('--check-cwd', str(self.wt))
                self.assertEqual(result.returncode, 0, result.stderr)
                receipt = json.loads(result.stdout)
                self.assertEqual(receipt['status'], 'PASS')
                self.assertTrue(receipt['checks']['trae']['project_instructions'])
                self.assertTrue(receipt['checks']['trae']['rule_pin'])
                if with_rule_source:
                    config = (self.wt / '.trae/traecli.toml').read_text()
                    self.assertIn(self.doc.read_text(), config)
                    self.assertIn('Selected instruction pack: example-pack @ example-revision.', config)

    def test_team_guidance_truncated_warns_without_blocking(self):
        # Oversized AGENTS.md can be truncated by the client during prompt
        # assembly; a missing full-text team match warns instead of blocking.
        self.switch_client('native-trunc','from pathlib import Path\nimport json,tomllib\np=Path.cwd();d=tomllib.loads((p/".codex/config.toml").read_text())["developer_instructions"]\nprint(json.dumps([{"role":"developer","content":d},{"role":"user","content":(p/"AGENTS.md").read_text()[:20]}]))\n')
        r=self.run_gate('--check-cwd',str(self.wt));self.assertEqual(r.returncode,0,r.stderr)
        result=json.loads(r.stdout);self.assertEqual(result['status'],'PASS')
        self.assertFalse(result['checks']['codex']['team_guidance'])
        self.assertTrue(result['checks']['codex']['project_instructions'])
        self.assertTrue(result['checks']['codex']['rule_pin'])
        self.assertIn('team guidance not fully loaded: codex',result['warnings'])
    def test_core_context_missing_still_blocks(self):
        # Project instructions are core context; their absence must keep
        # blocking even though team guidance is now best-effort. Provisioning
        # runs before native load verification, so the config file may already
        # exist; startup must still be refused.
        self.switch_client('native-noproj','from pathlib import Path\nimport json\np=Path.cwd()\nprint(json.dumps([{"role":"developer","content":"no project context"},{"role":"user","content":(p/"AGENTS.md").read_text()}]))\n')
        r=self.run_gate('--check-cwd',str(self.wt));self.assertEqual(r.returncode,78,r.stderr)
        self.assertIn('project_instructions',r.stderr)


class BotmuxShellReuse(unittest.TestCase):
    setUp = Startup.setUp
    git = Startup.git
    run_gate = Startup.run_gate
    pane_script = Startup.pane_script
    pane_args = Startup.pane_args

    def record_installer_runs(self):
        log = self.root / 'installer.log'
        self.installer.write_text(
            '#!' + sys.executable + '\n'
            'import runpy, sys\n'
            'from pathlib import Path\n'
            f'with Path({str(log)!r}).open("a", encoding="utf-8") as fh:\n'
            '    fh.write(" ".join(sys.argv[1:]) + "\\n")\n'
            f'sys.path.insert(0, {str(TOOLS)!r})\n'
            f'runpy.run_path({str(TOOLS / "project_context.py")!r}, run_name="__main__")\n'
        )
        self.installer.chmod(0o755)
        registry = json.loads(self.registry.read_text())
        registry['installer']['sha256'] = hashlib.sha256(self.installer.read_bytes()).hexdigest()
        self.registry.write_text(json.dumps(registry))
        return log

    def shell_launch(self, command):
        return self.run_gate('--shell', '/bin/bash', '--', '-i', '-c', command, '_', str(self.wt), 'unused')

    def test_shell_reuses_receipt_and_check_cwd_always_reverifies(self):
        log = self.record_installer_runs()
        receipt = self.wt / '.ai-workbench/project-context/botmux-startup.json'

        first = self.shell_launch('printf first > "$1/out"')
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual((self.wt / 'out').read_text(), 'first')
        first_data = json.loads(receipt.read_text())
        self.assertEqual(first_data['status'], 'PASS')
        stamp = receipt.stat().st_mtime_ns
        calls = log.read_text().splitlines()
        self.assertEqual(len(calls), 2)
        self.assertTrue(any('--apply' in line for line in calls))
        self.assertTrue(any('--check' in line for line in calls))

        second = self.shell_launch('printf second > "$1/out"')
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual((self.wt / 'out').read_text(), 'second')
        self.assertEqual(receipt.stat().st_mtime_ns, stamp)
        self.assertEqual(json.loads(receipt.read_text())['verified_at'], first_data['verified_at'])
        self.assertEqual(len(log.read_text().splitlines()), 2)

        pane = self.pane_script(
            "set -- '" + str(self.wt) + "' '/bin/sh' '-c' 'printf pane > out; exit 0'\n"
            'cd -- "$1" && shift && exec /usr/bin/env "$@"\n'
        )
        third = self.run_gate(*self.pane_args(pane))
        self.assertEqual(third.returncode, 0, third.stderr)
        self.assertEqual((self.wt / 'out').read_text(), 'pane')
        self.assertEqual(receipt.stat().st_mtime_ns, stamp)
        self.assertEqual(len(log.read_text().splitlines()), 2)

        diag = self.run_gate('--check-cwd', str(self.wt))
        self.assertEqual(diag.returncode, 0, diag.stderr)
        diag_data = json.loads(diag.stdout)
        self.assertEqual(diag_data['status'], 'PASS')
        self.assertNotEqual(diag_data['verified_at'], first_data['verified_at'])
        self.assertEqual(len(log.read_text().splitlines()), 4)

    def test_shell_drift_invalidates_reuse_and_reprepares_or_blocks(self):
        log = self.record_installer_runs()
        receipt = self.wt / '.ai-workbench/project-context/botmux-startup.json'

        initial = self.shell_launch('printf ok > "$1/out"')
        self.assertEqual(initial.returncode, 0, initial.stderr)
        first_data = json.loads(receipt.read_text())
        self.assertEqual(len(log.read_text().splitlines()), 2)

        # HEAD revision drift invalidates reuse and re-prepares.
        self.git(self.wt, 'commit', '--allow-empty', '-qm', 'head drift')
        after_head = self.shell_launch('printf head > "$1/out"')
        self.assertEqual(after_head.returncode, 0, after_head.stderr)
        self.assertEqual((self.wt / 'out').read_text(), 'head')
        head_data = json.loads(receipt.read_text())
        self.assertNotEqual(head_data['target_head'], first_data['target_head'])
        self.assertEqual(len(log.read_text().splitlines()), 4)

        # Companion file drift blocks before shell exec.
        orig_doc = self.doc.read_bytes()
        self.doc.write_text('drifted companion')
        try:
            blocked = self.shell_launch('touch "$1/SHOULD_NOT_EXIST"')
            self.assertEqual(blocked.returncode, 78, blocked.stderr)
            self.assertFalse((self.wt / 'SHOULD_NOT_EXIST').exists())
            self.assertEqual(len(log.read_text().splitlines()), 4)
        finally:
            self.doc.write_bytes(orig_doc)

        # Declaration drift blocks before shell exec.
        orig_decl = self.decl.read_bytes()
        self.decl.write_text(json.dumps({'version': 1, 'instructions': 'DRIFTED', 'additiveEntry': {'clients': ['codex', 'trae']}}))
        try:
            blocked = self.shell_launch('touch "$1/SHOULD_NOT_EXIST"')
            self.assertEqual(blocked.returncode, 78, blocked.stderr)
            self.assertFalse((self.wt / 'SHOULD_NOT_EXIST').exists())
        finally:
            self.decl.write_bytes(orig_decl)

        # Trust state drift invalidates reuse and blocks before shell exec.
        codex_global = self.home / '.codex/config.toml'
        orig_trust = codex_global.read_text()
        table = f'[projects.{json.dumps(str(self.wt))}]\n'
        self.assertIn(table + 'trust_level = "trusted"', orig_trust)
        codex_global.write_text(orig_trust.replace(table + 'trust_level = "trusted"', table + 'trust_level = "untrusted"'))
        try:
            blocked = self.shell_launch('touch "$1/SHOULD_NOT_EXIST"')
            self.assertEqual(blocked.returncode, 78, blocked.stderr)
            self.assertFalse((self.wt / 'SHOULD_NOT_EXIST').exists())
            self.assertGreater(len(log.read_text().splitlines()), 4)
        finally:
            codex_global.write_text(orig_trust)

        # Private guidance deletion invalidates reuse and re-provisions AGENTS.md.
        self.git(self.repo, 'rm', '--cached', 'AGENTS.md')
        self.git(self.repo, 'commit', '-qm', 'private guidance')
        self.git(self.repo, 'worktree', 'remove', '--force', str(self.wt))
        self.git(self.repo, 'worktree', 'add', '-q', '--detach', str(self.wt), 'HEAD')
        excludes = self.repo / '.git/info/exclude'
        excludes.write_text(excludes.read_text() + '/AGENTS.md\n')
        registry = json.loads(self.registry.read_text())
        next(iter(registry['projects'].values()))['private_team_guidance'] = True
        self.registry.write_text(json.dumps(registry))
        self.assertFalse((self.wt / 'AGENTS.md').exists())

        provisioned = self.shell_launch('printf prov > "$1/out"')
        self.assertEqual(provisioned.returncode, 0, provisioned.stderr)
        self.assertEqual((self.wt / 'AGENTS.md').read_bytes(), (self.repo / 'AGENTS.md').read_bytes())
        before_delete_calls = len(log.read_text().splitlines())

        (self.wt / 'AGENTS.md').unlink()
        reprovisioned = self.shell_launch('printf reprov > "$1/out"')
        self.assertEqual(reprovisioned.returncode, 0, reprovisioned.stderr)
        self.assertEqual((self.wt / 'AGENTS.md').read_bytes(), (self.repo / 'AGENTS.md').read_bytes())
        self.assertEqual(len(log.read_text().splitlines()), before_delete_calls + 2)

    def test_shell_reuse_runs_live_private_skill_discovery_and_blocks_disabled(self):
        log = self.record_installer_runs()
        discovery_log = self.root / 'app-server.log'
        disable_flag = self.root / 'disable-skill'
        name = 'example-check'
        package = self.root / 'packages' / name
        package.mkdir(parents=True)
        (package / 'SKILL.md').write_text('---\nname: example-check\ndescription: Check fixture.\n---\n')
        (package / 'guide.md').write_text('Companion material')

        with (self.repo / '.git/info/exclude').open('a', encoding='utf-8') as excludes:
            excludes.write('/.agents/skills/\n/.claude/skills/\n')

        client = self.root / 'fixture-codex'
        client.write_text(
            '#!' + sys.executable + '\n'
            'import json, os, sys\n'
            'from pathlib import Path\n'
            'if sys.argv[1:] == ["app-server"]:\n'
            f'    with Path({str(discovery_log)!r}).open("a", encoding="utf-8") as fh:\n'
            '        fh.write("probe\\n")\n'
            '    for line in sys.stdin:\n'
            '        request = json.loads(line)\n'
            '        if request["method"] == "skills/list":\n'
            '            root, = request["params"]["cwds"]\n'
            '            path = Path(root) / ".agents/skills/example-check/SKILL.md"\n'
            f'            enabled = not Path({str(disable_flag)!r}).exists()\n'
            '            skills = [{"name": "example-check", "path": str(path), "enabled": enabled}] if path.is_file() else []\n'
            '            print(json.dumps({"id": request["id"], "result": {"data": [{"cwd": root, "skills": skills}]}}), flush=True)\n'
            '            break\n'
            'else:\n'
            f'    native = {str(self.native)!r}\n'
            '    os.execv(native, [native, *sys.argv[1:]])\n'
        )
        client.chmod(0o700)

        registry = json.loads(self.registry.read_text())
        entry = next(iter(registry['projects'].values()))
        entry['private_skills'] = {
            name: {
                'source': str(package),
                'files': {f.name: hashlib.sha256(f.read_bytes()).hexdigest() for f in package.iterdir()},
            }
        }
        registry['clients']['codex'] = str(client)
        self.registry.write_text(json.dumps(registry))

        receipt = self.wt / '.ai-workbench/project-context/botmux-startup.json'
        first = self.shell_launch('printf s1 > "$1/out"')
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(len(log.read_text().splitlines()), 2)
        self.assertEqual(len(discovery_log.read_text().splitlines()), 1)
        stamp = receipt.stat().st_mtime_ns

        # Repeat --shell reuses the receipt without re-running project_context.py,
        # while still executing live app-server private skill discovery.
        second = self.shell_launch('printf s2 > "$1/out"')
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual((self.wt / 'out').read_text(), 's2')
        self.assertEqual(receipt.stat().st_mtime_ns, stamp)
        self.assertEqual(len(log.read_text().splitlines()), 2)
        self.assertEqual(len(discovery_log.read_text().splitlines()), 2)

        # User-level disable (without changing checkout/config/binary) must block.
        disable_flag.write_text('disabled')
        blocked = self.shell_launch('touch "$1/SHOULD_NOT_EXIST"')
        self.assertEqual(blocked.returncode, 78, blocked.stderr)
        self.assertIn('absent or ambiguous', blocked.stderr)
        self.assertFalse((self.wt / 'SHOULD_NOT_EXIST').exists())
        self.assertEqual(len(discovery_log.read_text().splitlines()), 3)


class BatchAndParallelStartup(unittest.TestCase):
    setUp = Startup.setUp
    git = Startup.git
    run_gate = Startup.run_gate

    def _import_startup(self):
        if str(TOOLS) not in sys.path:
            sys.path.insert(0, str(TOOLS))
        import context_io
        import context_startup
        return context_io, context_startup

    def _add_private_skills(self, names):
        registry = json.loads(self.registry.read_text())
        entry = next(iter(registry['projects'].values()))
        skills = entry.setdefault('private_skills', {})
        packages = {}
        for name in names:
            package = self.root / 'packages' / name
            package.mkdir(parents=True, exist_ok=True)
            skill = package / 'SKILL.md'
            skill.write_text(f'---\nname: {name}\ndescription: Synthetic fixture.\n---\n')
            skills[name] = {
                'source': str(package),
                'files': {'SKILL.md': hashlib.sha256(skill.read_bytes()).hexdigest()},
            }
            packages[name] = package
        self.registry.write_text(json.dumps(registry))
        return packages

    def _add_companions(self, rels):
        registry = json.loads(self.registry.read_text())
        entry = next(iter(registry['projects'].values()))
        companions = entry.setdefault('native_companions', {})
        sources = {}
        for idx, rel in enumerate(rels):
            src = self.root / f'companion-src-{idx}.txt'
            src.write_text(f'companion fixture {idx}\n')
            companions[rel] = {
                'source': str(src),
                'sha256': hashlib.sha256(src.read_bytes()).hexdigest(),
            }
            sources[rel] = src
        self.registry.write_text(json.dumps(registry))
        return sources

    def _install_discovery_codex(self, skill_names, *, script_extra='', disable_flag=None):
        client = self.root / 'fixture-codex-discovery'
        client.write_text(
            '#!' + sys.executable + '\n'
            'import json, os, sys, time\n'
            'from pathlib import Path\n'
            f'skill_names = {list(skill_names)!r}\n'
            f'disable_flag = {str(disable_flag) if disable_flag else None!r}\n'
            + script_extra +
            'if sys.argv[1:] == ["app-server"]:\n'
            '    for line in sys.stdin:\n'
            '        req = json.loads(line)\n'
            '        if req["method"] == "skills/list":\n'
            '            root, = req["params"]["cwds"]\n'
            '            enabled = not (disable_flag and Path(disable_flag).exists())\n'
            '            skills = [\n'
            '                {"name": n, "path": str(Path(root) / ".agents/skills" / n / "SKILL.md"), "enabled": enabled}\n'
            '                for n in skill_names\n'
            '                if (Path(root) / ".agents/skills" / n / "SKILL.md").is_file()\n'
            '            ]\n'
            '            print(json.dumps({"id": req["id"], "result": {"data": [{"cwd": root, "skills": skills}]}}), flush=True)\n'
            '            break\n'
            'else:\n'
            f'    native = {str(self.native)!r}\n'
            '    os.execv(native, [native, *sys.argv[1:]])\n'
        )
        client.chmod(0o700)
        registry = json.loads(self.registry.read_text())
        registry['clients']['codex'] = str(client)
        self.registry.write_text(json.dumps(registry))
        return client

    def test_batched_git_helpers_edge_cases_and_env_stripping(self):
        context_io, context_startup = self._import_startup()
        # Empty path lists must return set() without spawning Git.
        with mock.patch.object(context_io, 'git_checkout', side_effect=AssertionError('unexpected git call')):
            self.assertEqual(context_startup.git_tracked(self.wt, []), set())
            self.assertEqual(context_startup.git_ignored(self.wt, []), set())

        # Invalid paths fail closed before spawning Git.
        for bad in ('', 'a\0b'):
            with self.assertRaisesRegex(RuntimeError, 'invalid Git path'):
                context_startup.git_tracked(self.wt, [bad])
            with self.assertRaisesRegex(RuntimeError, 'invalid Git path'):
                context_startup.git_ignored(self.wt, [bad])

        # Exact files, directory prefixes, sibling prefixes, and glob metacharacters.
        (self.wt / '.claude/skills/tracked-dir').mkdir(parents=True)
        (self.wt / '.claude/skills/tracked-dir/SKILL.md').write_text('tracked')
        (self.wt / '.trae').mkdir(parents=True)
        (self.wt / '.trae/legacy-state').write_text('tracked file')
        (self.wt / '.trae/a').write_text('plain')
        self.git(self.wt, 'add', '-f', '.claude/skills/tracked-dir/SKILL.md', '.trae/legacy-state', '.trae/a')

        with mock.patch.dict(os.environ, self.env, clear=True):
            real_git = context_io.git_checkout
            calls = []

            def spy(root, *args, **options):
                calls.append(args)
                return real_git(root, *args, **options)

            with mock.patch.object(context_io, 'git_checkout', side_effect=spy):
                tracked = context_startup.git_tracked(self.wt, [
                    '.claude/skills/tracked-dir',
                    '.claude/skills/untracked-dir',
                    '.trae/legacy',
                    '.trae/legacy-state',
                    '.trae/[a]',
                    '.trae/a',
                ])
            self.assertEqual(len(calls), 1)
            self.assertEqual(tracked, {'.claude/skills/tracked-dir', '.trae/legacy-state', '.trae/a'})

            # check-ignore: none ignored (rc=1 -> empty set), partial ignored, and GIT_CHECKOUT_ENV stripping.
            self.assertEqual(context_startup.git_ignored(self.wt, ['.trae/not-ignored']), set())
            other = self.root / 'other-git'
            other.mkdir()
            self.git(other, 'init', '-q')
            redirected = dict(
                self.env,
                GIT_DIR=str(other / '.git'),
                GIT_WORK_TREE=str(other),
                GIT_INDEX_FILE=str(other / '.git/index'),
                GIT_COMMON_DIR=str(other / '.git'),
            )
            with mock.patch.dict(os.environ, redirected, clear=True):
                self.assertEqual(
                    context_startup.git_ignored(self.wt, ['.codex/config.toml', '.trae/traecli.toml', '.trae/unignored']),
                    {'.codex/config.toml', '.trae/traecli.toml'},
                )
                self.assertEqual(
                    context_startup.git_tracked(self.wt, ['.trae/legacy-state', '.trae/missing']),
                    {'.trae/legacy-state'},
                )

            # Fatal Git exit codes (rc=128 in non-git directory) fail closed.
            nongit = self.root / 'nongit'
            nongit.mkdir()
            with self.assertRaisesRegex(RuntimeError, 'Git ignore check failed'):
                context_startup.git_ignored(nongit, ['.codex/config.toml'])
            with self.assertRaisesRegex(RuntimeError, 'Git identity check failed'):
                context_startup.git_tracked(nongit, ['.codex/config.toml'])

    def test_prepare_batches_git_checks_and_preserves_refusal_edges(self):
        context_io, context_startup = self._import_startup()
        skill_names = ['example-one', 'example-two', 'example-three']
        companion_rels = ['.trae/comp-a', '.trae/comp-b', '.codex/comp-c']
        self._add_private_skills(skill_names)
        self._add_companions(companion_rels)
        self._install_discovery_codex(skill_names)
        with (self.repo / '.git/info/exclude').open('a', encoding='utf-8') as excludes:
            excludes.write('/.agents/skills/\n/.claude/skills/\n')
            for rel in companion_rels:
                excludes.write('/' + rel + '\n')

        with mock.patch.dict(os.environ, self.env, clear=True):
            real_git = context_io.git_checkout
            recorded = []

            def spy(root, *args, **options):
                recorded.append((Path(root), args[0]))
                return real_git(root, *args, **options)

            # Cold prepare with 3 private skills (6 slots) + 3 companions + 2 clients:
            # must run only 1 check-ignore and 1 ls-files on target.
            with mock.patch.object(context_io, 'git_checkout', side_effect=spy):
                first = context_startup.prepare(
                    str(self.registry), str(self.wt),
                    receipt_name='cli-startup.json', native_cwd=str(self.wt), reuse=True,
                )
            self.assertEqual(first['status'], 'PASS')
            self.assertEqual([cmd for _, cmd in recorded if cmd == 'check-ignore'], ['check-ignore'])
            self.assertEqual([cmd for _, cmd in recorded if cmd == 'ls-files'], ['ls-files'])

            # Hot reuse prepare also runs only 1 check-ignore and 1 ls-files.
            recorded.clear()
            with mock.patch.object(context_io, 'git_checkout', side_effect=spy):
                second = context_startup.prepare(
                    str(self.registry), str(self.wt),
                    receipt_name='cli-startup.json', native_cwd=str(self.wt), reuse=True,
                )
            self.assertEqual(second['verified_at'], first['verified_at'])
            self.assertEqual([cmd for _, cmd in recorded if cmd == 'check-ignore'], ['check-ignore'])
            self.assertEqual([cmd for _, cmd in recorded if cmd == 'ls-files'], ['ls-files'])

            # Standalone private_skill_links(entry, target) also batches across all 6 slots.
            entry_data = next(iter(json.loads(self.registry.read_text())['projects'].values()))
            recorded.clear()
            with mock.patch.object(context_io, 'git_checkout', side_effect=spy):
                self.assertEqual(context_startup.private_skill_links(entry_data, self.wt), {})
            self.assertEqual([cmd for _, cmd in recorded if cmd == 'check-ignore'], ['check-ignore'])
            self.assertEqual([cmd for _, cmd in recorded if cmd == 'ls-files'], ['ls-files'])

            # Edge 1: unignored client path -> exact refusal message.
            exclude_file = self.repo / '.git/info/exclude'
            saved_exclude = exclude_file.read_text()
            try:
                exclude_file.write_text(saved_exclude.replace('/.trae/traecli.toml\n', ''))
                with self.assertRaisesRegex(RuntimeError, 'private native path is not locally excluded'):
                    context_startup.prepare(str(self.registry), str(self.wt), receipt_name='cli-startup.json')
            finally:
                exclude_file.write_text(saved_exclude)

            # Edge 2: unignored private skill slot -> exact refusal message.
            try:
                exclude_file.write_text(saved_exclude.replace('/.claude/skills/\n', ''))
                with self.assertRaisesRegex(RuntimeError, r'private skill entry must be untracked and excluded: \.claude/skills/example-one'):
                    context_startup.prepare(str(self.registry), str(self.wt), receipt_name='cli-startup.json')
            finally:
                exclude_file.write_text(saved_exclude)

            # Edge 3: broken symlink conflict at private skill slot -> exact refusal message.
            broken = self.wt / '.claude/skills/example-two'
            broken.unlink()
            broken.symlink_to(self.root / 'deleted-target')
            try:
                with self.assertRaisesRegex(RuntimeError, r'private skill entry conflict: \.claude/skills/example-two'):
                    context_startup.prepare(str(self.registry), str(self.wt), receipt_name='cli-startup.json')
            finally:
                broken.unlink()

            # Edge 4: unignored companion -> exact refusal message.
            try:
                exclude_file.write_text(saved_exclude.replace('/.trae/comp-b\n', ''))
                with self.assertRaisesRegex(RuntimeError, r'native companion is not locally excluded: \.trae/comp-b'):
                    context_startup.prepare(str(self.registry), str(self.wt), receipt_name='cli-startup.json')
            finally:
                exclude_file.write_text(saved_exclude)

            # Edge 5: tracked companion -> exact refusal message.
            self.git(self.wt, 'add', '-f', '.trae/comp-b')
            try:
                with self.assertRaisesRegex(RuntimeError, r'native companion is Git-tracked: \.trae/comp-b'):
                    context_startup.prepare(str(self.registry), str(self.wt), receipt_name='cli-startup.json')
            finally:
                self.git(self.wt, 'rm', '--cached', '-q', '.trae/comp-b')

            # Edge 6: 0 skills and 0 companions -> 1 check-ignore, 0 ls-files.
            registry = json.loads(self.registry.read_text())
            entry = next(iter(registry['projects'].values()))
            entry.pop('private_skills', None)
            entry.pop('native_companions', None)
            self.registry.write_text(json.dumps(registry))
            recorded.clear()
            with mock.patch.object(context_io, 'git_checkout', side_effect=spy):
                minimal = context_startup.prepare(
                    str(self.registry), str(self.wt),
                    receipt_name='cli-startup.json', native_cwd=str(self.wt), reuse=False,
                )
            self.assertEqual(minimal['status'], 'PASS')
            self.assertEqual([cmd for _, cmd in recorded if cmd == 'check-ignore'], ['check-ignore'])
            self.assertEqual([cmd for _, cmd in recorded if cmd == 'ls-files'], [])

    def test_companion_parent_symlink_refused_before_git_batch(self):
        outside = self.root / 'outside-dir'
        outside.mkdir()
        self._add_companions(['.trae/comp-link'])
        with (self.repo / '.git/info/exclude').open('a', encoding='utf-8') as excludes:
            excludes.write('/.trae/comp-link\n')
        link = self.wt / '.trae'
        link.symlink_to(outside, target_is_directory=True)
        result = self.run_gate('--check-cwd', str(self.wt))
        self.assertEqual(result.returncode, 78, result.stderr)
        self.assertIn('symlink refused', result.stderr)
        self.assertEqual(list(outside.iterdir()), [])

    def test_native_probes_execute_in_parallel_via_rendezvous_barrier(self):
        # All three read-only probes (codex prompt-input, trae prompt-input, and
        # codex app-server private skill discovery) must overlap in time: each
        # creates a marker file and waits up to 5s for all three markers to appear.
        # Sequential execution would deterministically time out on the first probe.
        skill_name = 'example-parallel'
        self._add_private_skills([skill_name])
        with (self.repo / '.git/info/exclude').open('a', encoding='utf-8') as excludes:
            excludes.write('/.agents/skills/\n/.claude/skills/\n')
        barrier_dir = self.root / 'probe-barrier'
        barrier_dir.mkdir()
        expected_roles = ['codex-prompt', 'trae-prompt', 'codex-skills']

        def make_barrier_client(client_name):
            path = self.root / f'barrier-{client_name}'
            path.write_text(
                '#!' + sys.executable + '\n'
                'import json, sys, time, tomllib\n'
                'from pathlib import Path\n'
                f'barrier = Path({str(barrier_dir)!r})\n'
                f'expected = {expected_roles!r}\n'
                f'client_name = {client_name!r}\n'
                f'skill_name = {skill_name!r}\n'
                'role = "codex-skills" if sys.argv[1:] == ["app-server"] else f"{client_name}-prompt"\n'
                '(barrier / role).write_text("ready")\n'
                'deadline = time.monotonic() + 5.0\n'
                'while not all((barrier / name).exists() for name in expected):\n'
                '    if time.monotonic() > deadline:\n'
                '        sys.stderr.write("barrier timeout for " + role + "\\n")\n'
                '        sys.exit(42)\n'
                '    time.sleep(0.01)\n'
                'if sys.argv[1:] == ["app-server"]:\n'
                '    for line in sys.stdin:\n'
                '        req = json.loads(line)\n'
                '        if req["method"] == "skills/list":\n'
                '            root, = req["params"]["cwds"]\n'
                '            sp = Path(root) / ".agents/skills" / skill_name / "SKILL.md"\n'
                '            skills = [{"name": skill_name, "path": str(sp), "enabled": True}] if sp.is_file() else []\n'
                '            print(json.dumps({"id": req["id"], "result": {"data": [{"cwd": root, "skills": skills}]}}), flush=True)\n'
                '            break\n'
                'else:\n'
                '    p = Path.cwd()\n'
                '    cfg = ".codex/config.toml" if client_name == "codex" else ".trae/traecli.toml"\n'
                '    d = tomllib.loads((p / cfg).read_text())["developer_instructions"]\n'
                '    print(json.dumps([{"role": "developer", "content": d}, {"role": "user", "content": (p / "AGENTS.md").read_text()}]))\n'
            )
            path.chmod(0o700)
            return path

        registry = json.loads(self.registry.read_text())
        registry['clients'] = {
            'codex': str(make_barrier_client('codex')),
            'trae': str(make_barrier_client('trae')),
        }
        self.registry.write_text(json.dumps(registry))

        result = self.run_gate('--check-cwd', str(self.wt))
        self.assertEqual(result.returncode, 0, result.stderr)
        receipt = json.loads(result.stdout)
        self.assertEqual(receipt['status'], 'PASS')
        self.assertTrue(receipt['checks']['codex']['project_instructions'])
        self.assertTrue(receipt['checks']['codex']['private_skills'][skill_name])
        self.assertTrue(receipt['checks']['trae']['project_instructions'])
        self.assertEqual(sorted(p.name for p in barrier_dir.iterdir()), sorted(expected_roles))

    def test_parallel_probes_preserve_deterministic_error_and_warning_order(self):
        # 1. Both clients truncate AGENTS.md; codex sleeps briefly so trae finishes
        #    first, yet warnings must follow deterministic registry['clients'] order.
        def make_client(name, *, sleep_sec=0.0, drop_proj=False, drop_pin=False, truncate_team=False, fail_skills=False):
            path = self.root / f'det-{name}-{int(sleep_sec*1000)}-{int(drop_proj)}-{int(drop_pin)}-{int(truncate_team)}-{int(fail_skills)}'
            path.write_text(
                '#!' + sys.executable + '\n'
                'import json, sys, time, tomllib\n'
                'from pathlib import Path\n'
                f'if sys.argv[1:] == ["app-server"]:\n'
                f'    for line in sys.stdin:\n'
                f'        req = json.loads(line)\n'
                f'        if req["method"] == "skills/list":\n'
                f'            root, = req["params"]["cwds"]\n'
                f'            skills = [] if {fail_skills!r} else [{{"name": "example-det", "path": str(Path(root) / ".agents/skills/example-det/SKILL.md"), "enabled": True}}]\n'
                f'            print(json.dumps({{"id": req["id"], "result": {{"data": [{{"cwd": root, "skills": skills}}]}}}}), flush=True)\n'
                f'            break\n'
                f'    sys.exit(0)\n'
                f'if {sleep_sec!r}: time.sleep({sleep_sec!r})\n'
                'p = Path.cwd()\n'
                f'cfg = ".codex/config.toml" if {name!r} == "codex" else ".trae/traecli.toml"\n'
                'd = tomllib.loads((p / cfg).read_text())["developer_instructions"]\n'
                f'if {drop_proj!r}: d = "fixture-pin"\n'
                f'elif {drop_pin!r}: d = d.replace("fixture-pin", "missing")\n'
                'team = (p / "AGENTS.md").read_text()\n'
                f'if {truncate_team!r}: team = team[:5]\n'
                'print(json.dumps([{"role": "developer", "content": d}, {"role": "user", "content": team}]))\n'
            )
            path.chmod(0o700)
            return path

        self._add_private_skills(['example-det'])
        with (self.repo / '.git/info/exclude').open('a', encoding='utf-8') as excludes:
            excludes.write('/.agents/skills/\n/.claude/skills/\n')

        registry = json.loads(self.registry.read_text())
        registry['clients'] = {
            'codex': str(make_client('codex', sleep_sec=0.05, truncate_team=True)),
            'trae': str(make_client('trae', sleep_sec=0.0, truncate_team=True)),
        }
        self.registry.write_text(json.dumps(registry))
        warn_run = self.run_gate('--check-cwd', str(self.wt))
        self.assertEqual(warn_run.returncode, 0, warn_run.stderr)
        warn_receipt = json.loads(warn_run.stdout)
        self.assertEqual(
            warn_receipt['warnings'],
            ['team guidance not fully loaded: codex', 'team guidance not fully loaded: trae'],
        )
        self.assertEqual(list(warn_receipt['checks'].keys()), ['codex', 'trae'])

        # 2. Both clients fail core checks (and app-server fails fast); first
        #    client in registry['clients'] order (codex) must win deterministically.
        receipt_path = self.wt / '.ai-workbench/project-context/botmux-startup.json'
        receipt_path.unlink()
        registry['clients'] = {
            'codex': str(make_client('codex', sleep_sec=0.05, drop_proj=True, fail_skills=True)),
            'trae': str(make_client('trae', sleep_sec=0.0, drop_pin=True)),
        }
        self.registry.write_text(json.dumps(registry))
        both_fail = self.run_gate('--check-cwd', str(self.wt))
        self.assertEqual(both_fail.returncode, 78, both_fail.stderr)
        self.assertIn('native context loading failed: codex (project_instructions)', both_fail.stderr)
        self.assertFalse(receipt_path.exists())

        # 3. Prompt-input succeeds for both, but private skill discovery fails -> blocks.
        registry['clients'] = {
            'codex': str(make_client('codex', fail_skills=True)),
            'trae': str(make_client('trae')),
        }
        self.registry.write_text(json.dumps(registry))
        skill_fail = self.run_gate('--check-cwd', str(self.wt))
        self.assertEqual(skill_fail.returncode, 78, skill_fail.stderr)
        self.assertIn('private skill absent or ambiguous in client discovery: example-det', skill_fail.stderr)
        self.assertFalse(receipt_path.exists())

        # 4. Codex prompt-input + private skill discovery succeed, trae fails -> blocks.
        registry['clients'] = {
            'codex': str(make_client('codex')),
            'trae': str(make_client('trae', drop_pin=True)),
        }
        self.registry.write_text(json.dumps(registry))
        trae_fail = self.run_gate('--check-cwd', str(self.wt))
        self.assertEqual(trae_fail.returncode, 78, trae_fail.stderr)
        self.assertIn('native context loading failed: trae (rule_pin)', trae_fail.stderr)
        self.assertFalse(receipt_path.exists())


class FixtureIsolation(unittest.TestCase):
    def test_standalone_startup_tests_ignore_caller_gitconfig(self):
        with tempfile.TemporaryDirectory(prefix='aiwb-caller-git-') as caller_home:
            home = Path(caller_home).resolve()
            (home / '.gitconfig').write_text(
                '[commit]\n\tgpgsign = true\n[gpg]\n\tprogram = /nonexistent-gpg-binary\n'
            )
            env = dict(
                os.environ,
                HOME=str(home),
                XDG_CONFIG_HOME=str(home / '.config'),
                GIT_CONFIG_GLOBAL=str(home / '.gitconfig'),
                PYTHONDONTWRITEBYTECODE='1',
            )
            result = subprocess.run(
                [
                    sys.executable, '-m', 'unittest',
                    'test_botmux_context.Startup.test_unregistered_repo_does_not_inherit_even_same_origin',
                ],
                cwd=Path(__file__).resolve().parent,
                env=env,
                text=True,
                capture_output=True,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__=='__main__':unittest.main()
