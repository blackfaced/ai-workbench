#!/usr/bin/env python3
"""New project-owned rules, explicit trust, concurrency and install boundaries."""
import hashlib
import importlib
import json
import os
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

TOOLS=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(TOOLS))
import project_context as pc
import context_io


class Boundaries(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name).resolve();self.repo=self.root/'repo';self.repo.mkdir()
        self.home=self.root/'home';self.home.mkdir()
        self.env=dict(
            os.environ,
            HOME=str(self.home),
            CODEX_HOME=str(self.home/'.codex'),
            XDG_CONFIG_HOME=str(self.home/'.config'),
            XDG_DATA_HOME=str(self.home/'.local/share'),
            XDG_STATE_HOME=str(self.home/'.local/state'),
            GIT_CONFIG_GLOBAL=str(self.home/'.gitconfig'),
            PYTHONDONTWRITEBYTECODE='1',
        )
        self.decl=self.repo/'context.json'
        self.decl.write_text(json.dumps({'instructions':'PROJECT_PRIVATE_TEST','additiveEntry':{'clients':['codex']}}))
    def run_pc(self,*extra,repo=None,decl=True):
        args=[sys.executable,str(TOOLS/'project_context.py'),'--repo',str(repo or self.repo)]
        if decl: args+=['--declaration',str(self.decl)]
        return subprocess.run(args+list(extra),env=self.env,capture_output=True,text=True)
    def config(self,repo=None): return (repo or self.repo)/'.codex/config.toml'
    def backups(self): return sorted((self.repo/'.ai-workbench/project-context/backups').iterdir())
    def test_project_owned_not_builtin(self):
        p=self.run_pc('--apply');self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        text=self.config().read_text();self.assertIn('PROJECT_PRIVATE_TEST',text)
        self.assertNotIn('m-<id>',text)
    def test_trust_default_off_even_declaration_true(self):
        d=json.loads(self.decl.read_text());d['trust']=True;self.decl.write_text(json.dumps(d))
        self.assertEqual(self.run_pc('--apply').returncode,0)
        self.assertFalse((self.home/'.codex/config.toml').exists())
    def test_unknown_fields_and_false_types_block(self):
        for d in [{'instructions':'x','files':'oops'},{'instructions':'x','trust':'false'}, {'tracker':{'kind':'foo','workItemIdRequired':True}}, {'instructions':'x','additiveEntry':{'files':{'codex':'elsewhere'}}}]:
            self.decl.write_text(json.dumps(d));self.assertNotEqual(self.run_pc('--apply').returncode,0)
        self.assertFalse(self.config().exists())
    def test_literal_delimiter_encoded(self):
        self.decl.write_text(json.dumps({'instructions':"contains ''' and a quotation \""}))
        p=self.run_pc('--apply');self.assertEqual(p.returncode,0,p.stderr)
        import tomllib
        self.assertIn("contains '''",tomllib.loads(self.config().read_text())['developer_instructions'])
    def test_parser_missing_no_write(self):
        with patch.object(pc,'load_toml_parser',return_value=None):
            plan=pc.build_plan(str(self.repo),'project','pin','project',['codex'],[],'rule')
            self.assertTrue(plan['blocked']);self.assertFalse(plan['changes'])
        self.assertFalse(self.config().exists())
    def test_no_duplicate_owned_block_adoption(self):
        self.assertEqual(self.run_pc('--apply').returncode,0)
        text=self.config().read_text();self.config().write_text(text+text)
        self.assertNotEqual(self.run_pc('--apply').returncode,0)
    def test_legacy_no_declaration_retains_owned(self):
        self.decl.write_text(json.dumps({'profiles':{'owned-full':'LEGACY_PROJECT_OWNED'}}))
        self.assertEqual(self.run_pc('--profile','owned-full','--apply').returncode,0)
        before=self.config().read_bytes()
        self.assertEqual(self.run_pc('--profile','owned-full','--check',decl=False).returncode,0)
        self.assertEqual(before,self.config().read_bytes())
    def test_rules_source_pin(self):
        source=self.repo/'rules.txt';source.write_text('rule from project')
        self.decl.write_text(json.dumps({'rulesSource':{'path':'rules.txt','sha256':hashlib.sha256(source.read_bytes()).hexdigest()}}))
        self.assertEqual(self.run_pc('--apply').returncode,0)
        source.write_text('changed');self.assertNotEqual(self.run_pc('--apply').returncode,0)
    def test_same_project_concurrent(self):
        cmd=[sys.executable,str(TOOLS/'project_context.py'),'--repo',str(self.repo),'--declaration',str(self.decl),'--apply']
        jobs=[subprocess.Popen(cmd,env=self.env,stdout=subprocess.PIPE,stderr=subprocess.PIPE) for _ in range(5)]
        for p in jobs:
            out,err=p.communicate(timeout=60);self.assertEqual(p.returncode,0,err+out)
        self.assertEqual(self.config().read_text().count('# setup-aiwb:project-context BEGIN'),1)
        self.assertEqual(self.run_pc('--check').returncode,0)
    def test_different_projects_share_trust(self):
        repos=[self.repo,self.root/'repo2'];repos[1].mkdir()
        jobs=[]
        for r in repos:
            cmd=[sys.executable,str(TOOLS/'project_context.py'),'--repo',str(r),'--declaration',str(self.decl),'--manage-trust','--apply']
            jobs.append(subprocess.Popen(cmd,env=self.env,stdout=subprocess.PIPE,stderr=subprocess.PIPE))
        for p in jobs:
            out,err=p.communicate(timeout=60);self.assertEqual(p.returncode,0,err+out)
        import tomllib
        trust=tomllib.loads((self.home/'.codex/config.toml').read_text())['projects']
        for r in repos:self.assertEqual(trust[str(r)]['trust_level'],'trusted')
    def test_explicit_untrusted_preserved(self):
        g=self.home/'.codex/config.toml';g.parent.mkdir();g.write_text('[projects.'+json.dumps(str(self.repo))+']\ntrust_level="untrusted"\n')
        before=g.read_bytes()
        for flags in [(), ('--no-manage-trust',), ('--manage-trust',)]:
            for mode in [(), ('--check',), ('--apply',)]:
                with self.subTest(flags=flags,mode=mode):
                    p=self.run_pc(*(flags+mode))
                    self.assertNotEqual(p.returncode,0,p.stdout+p.stderr)
                    self.assertIn('existing trust_level untrusted',p.stdout)
                    self.assertEqual(before,g.read_bytes());self.assertFalse(self.config().exists())
                    self.assertFalse((self.repo/'.ai-workbench').exists())
    def test_untrusted_worktree_blocks_default_apply_before_any_write(self):
        wt=self.root/'wt';wt.mkdir()
        g=self.home/'.codex/config.toml';g.parent.mkdir()
        g.write_text('[projects.'+json.dumps(str(wt))+']\ntrust_level="untrusted"\n')
        p=self.run_pc('--worktree',str(wt),'--apply')
        self.assertNotEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertFalse(self.config().exists());self.assertFalse(self.config(wt).exists())
        self.assertFalse((self.repo/'.ai-workbench').exists())
    def test_all_profile_transitions_and_restore(self):
        import itertools
        import tomllib
        markers={'project':'project-context','owned-full':'owned-work-rules','legacy-only':'legacy-commit-id'}
        self.decl.write_text(json.dumps({'instructions':'PROJECT_PRIVATE_TEST'}))
        for source,target in itertools.permutations(['none','project','owned-full','legacy-only'],2):
            with self.subTest(source=source,target=target):
                repo=self.root/(source+'-to-'+target);repo.mkdir()
                configs=[repo/'.codex/config.toml',repo/'.trae/traecli.toml']
                for config in configs:
                    config.parent.mkdir();config.write_text('model="fixture"\n[extra]\nkeep=true\n')
                p=self.run_pc('--profile',source,'--apply',repo=repo)
                self.assertEqual(p.returncode,0,p.stdout+p.stderr)
                before=[config.read_bytes() for config in configs]
                p=self.run_pc('--profile',target,'--apply',repo=repo)
                self.assertEqual(p.returncode,0,p.stdout+p.stderr)
                snapshot=sorted((repo/'.ai-workbench/project-context/backups').iterdir())[-1]
                after=[config.read_bytes() for config in configs]
                for config in configs:
                    text=config.read_text();parsed=tomllib.loads(text)
                    self.assertEqual(parsed['model'],'fixture');self.assertTrue(parsed['extra']['keep'])
                    self.assertEqual('developer_instructions' in parsed,target!='none')
                    for profile,marker in markers.items():
                        self.assertEqual(text.count('# setup-aiwb:'+marker+' BEGIN'),int(profile==target))
                self.assertEqual(self.run_pc('--profile',target,'--check',repo=repo).returncode,0)
                self.assertEqual(self.run_pc('--profile',target,'--apply',repo=repo).returncode,0)
                self.assertEqual([config.read_bytes() for config in configs],after)
                p=self.run_pc('--restore',snapshot.name,repo=repo)
                self.assertEqual(p.returncode,0,p.stdout+p.stderr)
                self.assertEqual([config.read_bytes() for config in configs],before)
                self.assertEqual(self.run_pc('--profile',source,'--check',repo=repo).returncode,0)
    def test_alias_cleanup_cannot_borrow_another_clients_legacy_ownership(self):
        import tomllib
        alias=self.root/'alias';alias.symlink_to(self.repo,target_is_directory=True)
        self.decl.write_text(json.dumps({'instructions':'PROJECT_PRIVATE_TEST'}))
        globals=[self.home/'.codex/config.toml',self.home/'.trae/traecli.toml']
        for config in globals:
            config.parent.mkdir();config.write_text('[projects.'+json.dumps(str(alias))+']\ntrust_level="trusted"\n')
        state=self.repo/'.ai-workbench/project-context/state.json';state.parent.mkdir(parents=True)
        # Legacy v2 records lack optional owner/client fields; the exact key
        # still proves only Codex ownership, never ownership of Trae's table.
        state.write_text(json.dumps({'components':{'trust::codex::'+str(alias):{
            'project_abs':str(alias),'trust_level':'trusted'}}}))
        p=self.run_pc('--manage-trust','--apply');self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertNotIn(str(alias),tomllib.loads(globals[0].read_text())['projects'])
        self.assertEqual(tomllib.loads(globals[1].read_text())['projects'][str(alias)],{'trust_level':'trusted'})
        p=self.run_pc('--manage-trust','--check');self.assertEqual(p.returncode,0,p.stdout+p.stderr)
    def test_alias_cleanup_refuses_conflicting_owner_or_client(self):
        alias=self.root/'alias';alias.symlink_to(self.repo,target_is_directory=True)
        g=self.home/'.codex/config.toml';g.parent.mkdir()
        text='[projects.'+json.dumps(str(alias))+']\ntrust_level="trusted"\n'
        text+='[projects.'+json.dumps(str(self.repo))+']\ntrust_level="trusted"\n'
        state=self.repo/'.ai-workbench/project-context/state.json';state.parent.mkdir(parents=True)
        for conflicting in [{'owner':'another-tool'},{'client':'trae'}]:
            with self.subTest(conflicting=conflicting):
                g.write_text(text)
                record={'project_abs':str(alias),'trust_level':'trusted',**conflicting}
                state.write_text(json.dumps({'components':{'trust::codex::'+str(alias):record}}))
                p=self.run_pc('--profile','none','--manage-trust','--apply')
                self.assertEqual(p.returncode,0,p.stdout+p.stderr);self.assertEqual(g.read_text(),text)
    def test_foreign_edit_force_cannot_takeover(self):
        self.assertEqual(self.run_pc('--apply').returncode,0)
        self.config().write_text(self.config().read_text().replace('PROJECT_PRIVATE_TEST','edited'))
        self.assertNotEqual(self.run_pc('--apply','--force').returncode,0)
        self.assertIn('edited',self.config().read_text())
    def test_drift_between_plan_apply(self):
        self.assertEqual(self.run_pc('--apply').returncode,0)
        plan=pc.build_plan(str(self.repo),'project','other-pin','project',['codex'],[],'new-rule')
        cid,_,s=plan['changes'][0];s['cid_key']=cid
        self.config().write_text(self.config().read_text()+'# human\n')
        with self.assertRaisesRegex(RuntimeError,'drift'):pc.execute_change(pc.Ctx(str(self.repo)),s)
        self.assertIn('# human',self.config().read_text())
    def test_corrupt_snapshot_fails_before_first_restore(self):
        self.decl.write_text(json.dumps({'instructions': 'FIRST'}))
        self.assertEqual(self.run_pc('--apply').returncode, 0)
        self.decl.write_text(json.dumps({'instructions': 'SECOND'}))
        self.assertEqual(self.run_pc('--apply').returncode, 0)
        backup = self.backups()[-1]
        entries = json.loads((backup / 'manifest.json').read_text())['entries']
        self.assertEqual(len(entries), 2)
        (backup / entries[0]['backup_file']).write_bytes(b'corrupt')
        for options in (['--dry-run'], []):
            result = self.run_pc('--restore', backup.name, *options)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('digest mismatch', result.stderr)
            self.assertEqual(self.run_pc('--check').returncode, 0)

    def test_interrupted_apply_reports_written_component_and_recovery(self):
        self.decl.write_text(json.dumps({'instructions': 'BOTH'}))
        write = context_io.atomic_write
        def fail_second(path, *args, **kwargs):
            if Path(path).name == 'traecli.toml':
                raise OSError('simulated interrupted write')
            return write(path, *args, **kwargs)
        output = StringIO()
        with patch.dict(os.environ, self.env, clear=True), redirect_stdout(output), \
                patch.object(context_io, 'atomic_write', side_effect=fail_second):
            rc = pc.main(['--repo', str(self.repo), '--declaration', str(self.decl), '--apply'])
        self.assertEqual(rc, 1, output.getvalue())
        self.assertIn('::codex::', output.getvalue())
        self.assertIn('simulated interrupted write', output.getvalue())
        self.assertIn('--restore ' + self.backups()[-1].name + ' --dry-run', output.getvalue())
        self.assertIn('BOTH', self.config().read_text())
        self.assertFalse((self.repo / '.trae/traecli.toml').exists())
        self.assertNotEqual(self.run_pc('--check').returncode, 0)

    def test_restore_update_preserves_crlf_and_outside(self):
        self.config().parent.mkdir();self.config().write_bytes(b'base=true\r\n')
        self.assertEqual(self.run_pc('--apply').returncode,0)
        first=self.config().read_bytes()
        self.decl.write_text(json.dumps({'instructions':'NEW'}));self.assertEqual(self.run_pc('--apply').returncode,0)
        self.config().write_bytes(self.config().read_bytes()+b'# human\r\n')
        p=self.run_pc('--restore',self.backups()[-1].name);self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertEqual(self.config().read_bytes(),first+b'# human\r\n')
    def test_trust_restore_does_not_clobber_other_projects(self):
        self.assertEqual(self.run_pc('--manage-trust','--apply').returncode,0)
        b=self.backups()[-1].name
        g=self.home/'.codex/config.toml';g.write_text(g.read_text()+'\n[projects."/unrelated"]\ntrust_level="untrusted"\n')
        p=self.run_pc('--restore',b);self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertIn('/unrelated',g.read_text());self.assertNotIn(str(self.repo),g.read_text())
    def test_force_restore_saves_current_config_and_ledger_before_delete(self):
        self.assertEqual(self.run_pc('--apply').returncode,0)
        original=self.backups()[-1]
        self.config().write_text(self.config().read_text().replace('PROJECT_PRIVATE_TEST','HUMAN_EDIT_ONLY_COPY'))
        edited=self.config().read_bytes()
        state=self.repo/'.ai-workbench/project-context/state.json';ledger=json.loads(state.read_text())
        for flags in [(), ('--force','--dry-run')]:
            p=self.run_pc('--restore',original.name,*flags)
            self.assertEqual(p.returncode,0 if flags else 1,p.stdout+p.stderr)
            self.assertEqual(self.config().read_bytes(),edited);self.assertEqual(len(self.backups()),1)
        p=self.run_pc('--restore',original.name,'--force');self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertFalse(self.config().exists());self.assertEqual(len(self.backups()),2)
        recovery=self.backups()[-1];manifest=json.loads((recovery/'manifest.json').read_text())
        entry=manifest['entries'][0]
        self.assertEqual((recovery/entry['backup_file']).read_bytes(),edited)
        self.assertEqual(entry['state_before'],ledger['components'])
        p=self.run_pc('--restore',recovery.name);self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertEqual(self.config().read_bytes(),edited);self.assertEqual(json.loads(state.read_text()),ledger)
    def test_force_restore_saves_edited_trust_and_preserves_other_projects(self):
        self.assertEqual(self.run_pc('--manage-trust','--apply').returncode,0)
        original=self.backups()[-1]
        g=self.home/'.codex/config.toml'
        g.write_text(g.read_text().replace('"trusted"','"untrusted"')+'\n[projects."/unrelated"]\ntrust_level="trusted"\n')
        edited=g.read_bytes();state=self.repo/'.ai-workbench/project-context/state.json';ledger=json.loads(state.read_text())
        p=self.run_pc('--restore',original.name,'--force');self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertNotIn(str(self.repo),g.read_text());self.assertIn('/unrelated',g.read_text())
        recovery=self.backups()[-1];manifest=json.loads((recovery/'manifest.json').read_text())
        trust=next(e for e in manifest['entries'] if e['kind']=='trust')
        self.assertEqual((recovery/trust['backup_file']).read_bytes(),edited)
        p=self.run_pc('--restore',recovery.name);self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        import tomllib
        self.assertEqual(tomllib.loads(g.read_text()),tomllib.loads(edited.decode()))
        self.assertEqual(json.loads(state.read_text()),ledger)
    def test_force_restore_backup_failure_preserves_current_file(self):
        self.assertEqual(self.run_pc('--apply').returncode,0)
        original=self.backups()[-1]
        self.config().write_text(self.config().read_text().replace('PROJECT_PRIVATE_TEST','HUMAN_EDIT_ONLY_COPY'))
        edited=self.config().read_bytes();state=self.repo/'.ai-workbench/project-context/state.json';ledger=state.read_bytes()
        with patch.dict(os.environ,self.env),patch.object(pc.ProjectBackup,'save',side_effect=OSError('backup unavailable')):
            with self.assertRaisesRegex(OSError,'backup unavailable'):
                pc.main(['--repo',str(self.repo),'--restore',original.name,'--force'])
        self.assertEqual(self.config().read_bytes(),edited);self.assertEqual(state.read_bytes(),ledger)
    def test_restore_manifest_path_escape_rejected(self):
        self.assertEqual(self.run_pc('--apply').returncode,0)
        b=self.backups()[-1];m=json.loads((b/'manifest.json').read_text());m['entries'][0]['original_path']=str(self.root/'victim.toml')
        (b/'manifest.json').write_text(json.dumps(m));self.assertNotEqual(self.run_pc('--restore',b.name).returncode,0)
        self.assertFalse((self.root/'victim.toml').exists())
    def test_install_upgrade_rollback_immutable_and_edited_entry(self):
        base=self.root/'releases';entry=self.root/'bin/context';installer=TOOLS/'install_project_context.py'
        def run(action,version):
            return subprocess.run([sys.executable,str(installer),action,'--root',str(base),'--entry',str(entry),'--version',version],env=self.env,capture_output=True,text=True)
        for a,v in [('install','test-v1'),('check','test-v1'),('install','test-v2'),('check','test-v2'),('rollback','test-v1'),('check','test-v1')]:
            p=run(a,v);self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertEqual(json.loads((base/'installation.json').read_text())['active'], 'test-v1')
        self.assertNotIn(str(TOOLS),entry.read_text())
        manifest=base/'test-v1/release.json'
        original=manifest.read_bytes();manifest.write_text('{}')
        p=subprocess.run([str(entry),'--help'],env=self.env,capture_output=True)
        self.assertNotEqual(p.returncode,0)
        manifest.write_bytes(original)
        for name in ('context_evidence.py', 'context_startup.py'):
            with self.subTest(payload=name):
                payload = base / 'test-v1' / name
                original = payload.read_bytes()
                payload.write_text('tampered')
                p = run('check', 'test-v1')
                self.assertNotEqual(p.returncode, 0)
                self.assertIn(f'installed payload drift: {name}', p.stderr)
                payload.write_bytes(original)
        entry.write_text(entry.read_text()+'# user edit\n');self.assertNotEqual(run('rollback','test-v2').returncode,0)

    def test_startup_entry_follows_activation_without_rewriting_launcher(self):
        root = self.root / 'releases'
        entry = self.root / 'bin' / 'setup-aiwb-context'
        def activate(action, version):
            result = subprocess.run(
                [sys.executable, TOOLS / 'install_project_context.py', action,
                 '--root', root, '--entry', entry, '--version', version],
                env=self.env, capture_output=True, text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)

        activate('install', 'first')
        launcher = entry.read_bytes(), entry.stat().st_ino
        for action, version in (('install', 'second'), ('rollback', 'first')):
            activate(action, version)
            self.assertEqual((entry.read_bytes(), entry.stat().st_ino), launcher)
            self.assertEqual(json.loads((root / 'installation.json').read_text())['active'], version)
            for mode in ('botmux', 'cli', 'native-worktree'):
                result = subprocess.run([entry, '--startup', mode, '--help'], env=self.env,
                                        capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn('--registry', result.stdout)
    def test_upgrade_different_payload_and_deleted_source(self):
        import install_project_context as installer
        source=self.root/'source';source.mkdir()
        for name in installer.FILES: shutil.copy2(TOOLS/name,source/name)
        base=self.root/'versions';entry=self.root/'bin/pinned'
        def install(v):
            return subprocess.run([sys.executable,str(source/'install_project_context.py'),'install','--root',str(base),'--entry',str(entry),'--version',v],env=self.env,capture_output=True,text=True)
        self.assertEqual(install('v1').returncode,0)
        launcher = entry.read_bytes()
        with (source/'project_context.py').open('a') as h:h.write('\n# changed candidate payload\n')
        added = 'fixture_payload.py'
        (source / added).write_text('FIXTURE = True\n')
        installer_source = source / 'install_project_context.py'
        code = installer_source.read_text()
        anchor = "'context_startup.py', 'context_release.py',"
        self.assertEqual(code.count(anchor), 1)
        installer_source.write_text(code.replace(anchor, anchor + repr(added) + ','))
        self.assertNotEqual(install('v1').returncode,0)
        self.assertEqual(install('v2').returncode,0)
        one=json.loads((base/'v1/release.json').read_text());two=json.loads((base/'v2/release.json').read_text())
        self.assertNotEqual(one['files']['project_context.py'],two['files']['project_context.py'])
        self.assertIn(added, two['files'])
        self.assertEqual(entry.read_bytes(), launcher)
        shutil.rmtree(source)
        self.assertEqual(subprocess.run([str(entry),'--help'],env=self.env,capture_output=True).returncode,0)
        p=subprocess.run([sys.executable,str(base/'v2/install_project_context.py'),'rollback','--root',str(base),'--entry',str(entry),'--version','v1'],env=self.env,capture_output=True)
        self.assertEqual(p.returncode,0,p.stderr)
        self.assertEqual(json.loads((base/'installation.json').read_text())['active'], 'v1')
        self.assertEqual(entry.read_bytes(), launcher)
        self.assertEqual(subprocess.run([str(entry),'--help'],env=self.env,capture_output=True).returncode,0)
    def test_install_check_requires_present_executable_working_entry(self):
        base=self.root/'releases';entry=self.root/'bin/context';installer=TOOLS/'install_project_context.py'
        def run(action):
            return subprocess.run([sys.executable,str(installer),action,'--root',str(base),'--entry',str(entry),
                                   '--version','v1'],env=self.env,capture_output=True,text=True)
        p=run('install');self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        p=run('check');self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        launcher=entry.read_bytes();ledger=(base/'installation.json').read_bytes()
        for broken in ['missing-entry','non-executable']:
            with self.subTest(broken=broken):
                entry.write_bytes(launcher);entry.chmod(0o755)
                if broken=='missing-entry':entry.unlink()
                else:entry.chmod(0o644)
                p=run('check');self.assertNotEqual(p.returncode,0,p.stdout+p.stderr)
                self.assertNotIn('"verified": true',p.stdout)
                self.assertEqual((base/'installation.json').read_bytes(),ledger)
        # Model an installed interpreter that later stops working/disappears.
        # Keep the release, launcher and ledger identities consistent, so a
        # payload/hash check alone cannot detect the runtime failure.
        python=self.root/'retired-python';shutil.copyfile(shutil.which('false'),python);python.chmod(0o755)
        manifest=base/'v1/release.json';release=json.loads(manifest.read_text());release['python']=str(python)
        manifest.write_text(json.dumps(release,indent=2)+'\n')
        state=json.loads(ledger);state['versions']['v1']=release
        (base/'installation.json').write_text(json.dumps(state));ledger=(base/'installation.json').read_bytes()
        for broken in ['failed-launch','missing-python']:
            with self.subTest(broken=broken):
                if broken=='missing-python':python.unlink()
                p=run('check');self.assertNotEqual(p.returncode,0,p.stdout+p.stderr)
                self.assertNotIn('"verified": true',p.stdout)
                self.assertEqual((base/'installation.json').read_bytes(),ledger)

    def release_args(self, action, version):
        args = [str(TOOLS / 'install_project_context.py'), action,
                '--root', str(self.root / 'releases'), '--entry', str(self.root / 'bin/context')]
        return args if version is None else [*args, '--version', version]

    def release_cli(self, action, version):
        return subprocess.run([sys.executable, *self.release_args(action, version)],
                              env=self.env, capture_output=True, text=True)

    def interrupt_release(self, action, version, target, when):
        # Kill the process at the filesystem replacement boundary. In particular,
        # this does not exercise an exception handler or run a graceful cleanup.
        stop = '''
import os, runpy, signal, sys
from pathlib import Path
target, when, *sys.argv = sys.argv[1:]
sys.path.insert(0, str(Path(sys.argv[0]).parent))
replace = os.replace
def interrupted_replace(src, dst):
    hit = str(dst) == target
    if hit and when == 'before': os.kill(os.getpid(), signal.SIGKILL)
    replace(src, dst)
    if hit and when == 'after': os.kill(os.getpid(), signal.SIGKILL)
os.replace = interrupted_replace
runpy.run_path(sys.argv[0], run_name='__main__')
'''
        cp = subprocess.run([sys.executable, '-c', stop, str(target), when,
                             *self.release_args(action, version)], env=self.env,
                            capture_output=True, text=True)
        self.assertEqual(cp.returncode, -9, cp.stdout + cp.stderr)

    def test_interrupted_first_entry_is_executable_and_retryable(self):
        entry = self.root / 'bin/context'
        self.interrupt_release('install', 'first', entry, 'after')
        ready = subprocess.run([sys.executable, entry, '--help'], env=self.env,
                               capture_output=True, text=True)
        self.assertEqual(ready.returncode, 0, ready.stderr)
        self.assertTrue(os.access(entry, os.X_OK))
        for action in ('check', 'install', 'check'):
            checked = self.release_cli(action, 'first')
            self.assertEqual(checked.returncode, 0, checked.stderr)
            self.assertEqual(json.loads(checked.stdout)['version'], 'first')

    def install_legacy_fixture(self):
        from context_release import legacy_launch_text

        root = self.root / 'releases/legacy'
        root.mkdir(parents=True)
        files = ('project_context.py', 'env.py', 'context_io.py', 'context_declaration.py',
                 'context_restore.py', 'install_project_context.py')
        for name in files:
            (root / name).write_text('print("Legacy context")\n' if name == 'project_context.py' else '')
        release = {'version': 'legacy', 'python': os.path.realpath(sys.executable),
                   'files': {name: hashlib.sha256((root / name).read_bytes()).hexdigest() for name in files}}
        manifest = json.dumps(release).encode()
        (root / 'release.json').write_bytes(manifest)
        content = legacy_launch_text(root, release['python'], hashlib.sha256(manifest).hexdigest()).encode()
        entry = self.root / 'bin/context'
        entry.parent.mkdir()
        entry.write_bytes(content)
        entry.chmod(0o755)
        (root.parent / 'installation.json').write_text(json.dumps({
            'entry': str(entry), 'entry_sha256': hashlib.sha256(content).hexdigest(),
            'active': 'legacy', 'previous': None, 'versions': {'legacy': release},
        }))
        return entry

    def test_interrupted_legacy_switch_selects_the_installed_entry(self):
        entry = self.install_legacy_fixture()
        self.interrupt_release('install', 'current', entry, 'before')
        old = self.release_cli('check', 'legacy')
        self.assertEqual(old.returncode, 0, old.stderr)
        self.assertEqual(json.loads(old.stdout)['version'], 'legacy')
        self.interrupt_release('install', 'current', entry, 'after')
        new = self.release_cli('check', 'current')
        self.assertEqual(new.returncode, 0, new.stderr)
        self.assertEqual(json.loads(new.stdout)['version'], 'current')
        rolled_back = self.release_cli('rollback', 'legacy')
        self.assertEqual(rolled_back.returncode, 0, rolled_back.stderr)
        ready = subprocess.run([entry, '--help'], env=self.env, capture_output=True, text=True)
        self.assertEqual(ready.returncode, 0, ready.stderr)
        self.assertEqual(ready.stdout.strip(), 'Legacy context')

    def test_install_rejects_unwritable_or_foreign_entry_before_staging(self):
        entry = self.root / 'bin/context'
        entry.parent.mkdir()
        entry.parent.chmod(0o555)
        try:
            refused = self.release_cli('install', 'new')
            self.assertNotEqual(refused.returncode, 0, refused.stdout)
            self.assertFalse((self.root / 'releases').exists())
        finally:
            entry.parent.chmod(0o755)
        entry.write_text('Another writer\n')
        refused = self.release_cli('install', 'new')
        self.assertNotEqual(refused.returncode, 0, refused.stdout)
        self.assertIn('refusing takeover', refused.stderr)
        self.assertEqual(entry.read_text(), 'Another writer\n')
        self.assertFalse((self.root / 'releases').exists())

    def test_check_reports_active_release_capabilities_without_expected_version(self):
        entry = self.install_legacy_fixture()
        for expected, previous, modes in (
            ('legacy', None, []), ('current', 'legacy', ['botmux', 'cli', 'git', 'native-worktree']),
        ):
            if previous:
                upgrade = self.release_cli('install', 'current')
                self.assertEqual(upgrade.returncode, 0, upgrade.stderr)
            observed = self.release_cli('check', None)
            self.assertEqual(observed.returncode, 0, observed.stderr)
            report = json.loads(observed.stdout)
            self.assertEqual(report['version'], expected)
            self.assertEqual(report['entry'], str(entry))
            self.assertEqual(report['previous'], previous)
            self.assertEqual(report['startup_modes'], modes)
            self.assertTrue(report['verified'])
            self.assertRegex(report['release_sha256'], r'^[0-9a-f]{64}$')

    def test_interrupted_upgrade_preserves_one_release_and_same_version_retry(self):
        installed = self.release_cli('install', 'first')
        self.assertEqual(installed.returncode, 0, installed.stderr)
        entry = self.root / 'bin/context'
        state = self.root / 'releases/installation.json'
        original_entry = entry.stat().st_ino, entry.read_bytes()
        for when, version in (('before', 'first'), ('after', 'second')):
            with self.subTest(interruption=when):
                self.interrupt_release('install', 'second', state, when)
                checked = self.release_cli('check', version)
                self.assertEqual(checked.returncode, 0, checked.stderr)
                self.assertEqual(json.loads(checked.stdout)['version'], version)
                self.assertEqual((entry.stat().st_ino, entry.read_bytes()), original_entry)
        before = state.stat().st_ino, state.read_bytes()
        retry = self.release_cli('install', 'second')
        self.assertEqual(retry.returncode, 0, retry.stderr)
        self.assertEqual((state.stat().st_ino, state.read_bytes()), before)

    def test_concurrent_upgrades_keep_each_release_available_for_rollback(self):
        first = self.release_cli('install', 'first')
        self.assertEqual(first.returncode, 0, first.stderr)
        versions = ('second', 'third')
        processes = [subprocess.Popen([sys.executable, *self.release_args('install', version)],
                                      env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                      text=True) for version in versions]
        for process in processes:
            stdout, stderr = process.communicate(timeout=30)
            self.assertEqual(process.returncode, 0, stdout + stderr)
        current = self.release_cli('check', None)
        self.assertEqual(current.returncode, 0, current.stderr)
        active = json.loads(current.stdout)
        self.assertEqual({active['version'], active['previous']}, set(versions))
        rolled_back = self.release_cli('rollback', active['previous'])
        self.assertEqual(rolled_back.returncode, 0, rolled_back.stderr)
        restored = self.release_cli('check', active['previous'])
        self.assertEqual(restored.returncode, 0, restored.stderr)

    def test_damaged_retained_candidate_never_replaces_active_release(self):
        base = self.root / 'releases'
        for action, version in (('install', 'first'), ('install', 'second'), ('rollback', 'first')):
            prepared = self.release_cli(action, version)
            self.assertEqual(prepared.returncode, 0, prepared.stderr)
        state = base / 'installation.json'
        before = state.read_bytes()
        target = base / 'second/context_release.py'
        original = target.read_bytes()
        for failure in ('missing', 'changed', 'symlink'):
            with self.subTest(failure=failure):
                target.unlink()
                if failure == 'changed':
                    target.write_bytes(b'# changed')
                elif failure == 'symlink':
                    target.symlink_to(base / 'first/context_release.py')
                refused = self.release_cli('rollback', 'second')
                self.assertNotEqual(refused.returncode, 0, refused.stdout)
                self.assertEqual(state.read_bytes(), before)
                current = self.release_cli('check', 'first')
                self.assertEqual(current.returncode, 0, current.stderr)
                if target.exists() or target.is_symlink():
                    target.unlink()
                target.write_bytes(original)

        ledger = json.loads(before)
        ledger['active'] = 'unregistered-version'
        state.write_text(json.dumps(ledger))
        refused = self.release_cli('check', None)
        self.assertNotEqual(refused.returncode, 0, refused.stdout)
        self.assertIn('not registered', refused.stderr)
        recovered = self.release_cli('rollback', 'first')
        self.assertEqual(recovered.returncode, 0, recovered.stderr)
        self.assertEqual(self.release_cli('check', 'first').returncode, 0)

    def test_actual_tracked_config_refused(self):
        subprocess.run(['git','init',str(self.repo)],env=self.env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True)
        self.config().parent.mkdir();self.config().write_text('team=true\n')
        subprocess.run(['git','-C',str(self.repo),'add','.codex/config.toml'],env=self.env,check=True)
        self.assertNotEqual(self.run_pc('--apply').returncode,0)
        self.assertEqual(self.config().read_text(),'team=true\n')
    def test_real_git_worktree(self):
        subprocess.run(['git','init',str(self.repo)],env=self.env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True)
        (self.repo/'AGENTS.md').write_text('TEAM_TEST_GUIDANCE')
        subprocess.run(['git','-C',str(self.repo),'add','AGENTS.md'],env=self.env,check=True)
        subprocess.run(['git','-C',str(self.repo),'-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','-m','fixture'],env=self.env,stdout=subprocess.DEVNULL,check=True)
        wt=self.root/'wt';subprocess.run(['git','-C',str(self.repo),'worktree','add','--detach',str(wt)],env=self.env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True)
        p=self.run_pc('--worktree',str(wt),'--apply');self.assertEqual(p.returncode,0,p.stderr)
        self.assertIn('PROJECT_PRIVATE_TEST',self.config(wt).read_text());self.assertEqual((wt/'AGENTS.md').read_text(),'TEAM_TEST_GUIDANCE')

    def test_release_excludes_env_py_and_runs_end_to_end_without_env(self):
        import install_project_context as installer
        base = self.root / 'releases'
        entry = self.root / 'bin/context'
        installed = self.release_cli('install', 'v1')
        self.assertEqual(installed.returncode, 0, installed.stdout + installed.stderr)
        release_dir = base / 'v1'
        manifest = json.loads((release_dir / 'release.json').read_text())
        ledger = json.loads((base / 'installation.json').read_text())
        self.assertNotIn('env.py', installer.FILES)
        self.assertNotIn('env.py', manifest['files'])
        self.assertNotIn('env.py', ledger['versions']['v1']['files'])
        self.assertEqual(set(manifest['files']), set(installer.FILES))
        self.assertFalse((release_dir / 'env.py').exists())

        # Verify release modules import cleanly with no env.py on sys.path.
        probe_env = {k: v for k, v in self.env.items() if k != 'PYTHONPATH'}
        probe = subprocess.run(
            [sys.executable, '-I', '-B', '-c',
             'import sys; sys.path.insert(0, sys.argv[1]); '
             'import context_io, project_context, context_restore, context_startup, install_project_context; '
             'assert "env" not in sys.modules, "unexpected env import"; print("ok")',
             str(release_dir)],
            env=probe_env, capture_output=True, text=True,
        )
        self.assertEqual(probe.returncode, 0, probe.stdout + probe.stderr)
        self.assertEqual(probe.stdout.strip(), 'ok')

        # Exercise apply, check, foreign-edit guard, force-restore, recovery-restore,
        # legacy trust restore_guard, and die() through the installed stable entry.
        def run_entry(*extra):
            return subprocess.run(
                [str(entry), '--repo', str(self.repo), *extra],
                env=self.env, capture_output=True, text=True,
            )

        p = run_entry('--declaration', str(self.decl), '--manage-trust', '--apply')
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        p = run_entry('--declaration', str(self.decl), '--manage-trust', '--check')
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        original_backup = self.backups()[-1]

        # Edit managed block: apply must refuse, --restore --force must recover cleanly.
        self.config().write_text(self.config().read_text().replace('PROJECT_PRIVATE_TEST', 'EDITED_IN_RELEASE'))
        edited = self.config().read_bytes()
        refused = run_entry('--declaration', str(self.decl), '--apply')
        self.assertNotEqual(refused.returncode, 0, refused.stdout + refused.stderr)
        restored = run_entry('--restore', original_backup.name, '--force')
        self.assertEqual(restored.returncode, 0, restored.stdout + restored.stderr)
        self.assertFalse(self.config().exists())
        recovery = self.backups()[-1]
        recovered = run_entry('--restore', recovery.name)
        self.assertEqual(recovered.returncode, 0, recovered.stdout + recovered.stderr)
        self.assertEqual(self.config().read_bytes(), edited)

        # Missing / malformed declaration exits via context_io.die with rc=2.
        missing = run_entry('--declaration', str(self.repo / 'missing.json'))
        self.assertEqual(missing.returncode, 2, missing.stdout + missing.stderr)
        bad_decl = self.repo / 'bad.json'
        bad_decl.write_text('{not-json')
        malformed = run_entry('--declaration', str(bad_decl))
        self.assertEqual(malformed.returncode, 2, malformed.stdout + malformed.stderr)

        # Legacy trust snapshot (without table_before) exercises context_io.restore_guard.
        g = self.home / '.codex/config.toml'
        before_bytes = b'model = "o4"\n'
        applied_bytes = b'model = "o4"\n\n[projects."/legacy"]\ntrust_level = "trusted"\n'
        g.write_bytes(applied_bytes)
        legacy_snap = self.repo / '.ai-workbench/project-context/backups/legacy-trust-snap'
        legacy_snap.mkdir(parents=True)
        (legacy_snap / '000_trust').write_bytes(before_bytes)
        (legacy_snap / 'manifest.json').write_text(json.dumps({
            'version': context_io.MANIFEST_VERSION,
            'created_at': context_io.utc_iso(),
            'entries': [{
                'component': 'trust::codex::' + str(self.repo),
                'kind': 'trust',
                'original_path': str(g),
                'existed': True,
                'backup_file': '000_trust',
                'sha256': hashlib.sha256(before_bytes).hexdigest(),
                'sha256_after_apply': hashlib.sha256(applied_bytes).hexdigest(),
                'block': {'begin': '[projects."/legacy"]', 'end': 'trust_level = "trusted"'},
                'state_before': {},
            }],
        }))
        g.write_bytes(applied_bytes + b'# drifted\n')
        drifted = run_entry('--restore', legacy_snap.name)
        self.assertNotEqual(drifted.returncode, 0, drifted.stdout + drifted.stderr)
        self.assertIn('# drifted', g.read_text())
        g.write_bytes(applied_bytes)
        ok = run_entry('--restore', legacy_snap.name)
        self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
        self.assertEqual(g.read_bytes(), before_bytes)

    def test_active_v1_upgrade_and_rollback_with_legacy_env_py_release(self):
        import install_project_context as installer
        base = self.root / 'releases'
        entry = self.root / 'bin/context'

        # Stage an older active-v1 release whose release.json still packages env.py.
        old_root = base / 'with-env'
        old_root.mkdir(parents=True)
        old_files = (*installer.FILES, 'env.py')
        for name in old_files:
            shutil.copy2(TOOLS / name, old_root / name)
        old_manifest = {
            'version': 'with-env',
            'files': {name: hashlib.sha256((old_root / name).read_bytes()).hexdigest() for name in old_files},
            'python': os.path.realpath(sys.executable),
            'source_commit': None,
            'source_dirty': None,
        }
        (old_root / 'release.json').write_bytes(installer.encode_ledger(old_manifest))
        launcher = installer.active_launch_text(base, old_manifest['python'])
        entry.parent.mkdir(parents=True, exist_ok=True)
        entry.write_bytes(launcher)
        entry.chmod(0o755)
        (base / 'installation.json').write_bytes(installer.encode_ledger({
            'entry': str(entry),
            'entry_sha256': hashlib.sha256(launcher).hexdigest(),
            'launcher': installer.LAUNCHER_FORMAT,
            'active': 'with-env',
            'previous': None,
            'versions': {'with-env': old_manifest},
        }))
        launcher_identity = (entry.read_bytes(), entry.stat().st_ino)

        # Older release with env.py checks cleanly and refuses immutable version reuse.
        checked_old = self.release_cli('check', 'with-env')
        self.assertEqual(checked_old.returncode, 0, checked_old.stderr)
        collision = self.release_cli('install', 'with-env')
        self.assertNotEqual(collision.returncode, 0, collision.stdout)
        self.assertIn('immutable version collision', collision.stderr)

        # Upgrade to a new release without env.py keeps active-v1 launcher byte-identical.
        upgraded = self.release_cli('install', 'no-env')
        self.assertEqual(upgraded.returncode, 0, upgraded.stderr)
        self.assertEqual((entry.read_bytes(), entry.stat().st_ino), launcher_identity)
        new_manifest = json.loads((base / 'no-env/release.json').read_text())
        self.assertNotIn('env.py', new_manifest['files'])
        self.assertFalse((base / 'no-env/env.py').exists())
        checked_new = self.release_cli('check', 'no-env')
        self.assertEqual(checked_new.returncode, 0, checked_new.stderr)

        # Tampering with env.py inside the retained older release blocks rollback to it.
        old_env_path = old_root / 'env.py'
        old_env_bytes = old_env_path.read_bytes()
        old_env_path.write_bytes(b'# tampered env\n')
        refused = self.release_cli('rollback', 'with-env')
        self.assertNotEqual(refused.returncode, 0, refused.stdout)
        self.assertIn('installed payload drift: env.py', refused.stderr)
        old_env_path.write_bytes(old_env_bytes)

        # Clean rollback back to the older release with env.py succeeds without touching launcher.
        rolled = self.release_cli('rollback', 'with-env')
        self.assertEqual(rolled.returncode, 0, rolled.stderr)
        self.assertEqual((entry.read_bytes(), entry.stat().st_ino), launcher_identity)
        checked_back = self.release_cli('check', 'with-env')
        self.assertEqual(checked_back.returncode, 0, checked_back.stderr)

    def test_context_io_shared_primitives(self):
        import warnings
        self.assertEqual(context_io.MANIFEST_VERSION, 2)
        with warnings.catch_warnings():
            warnings.simplefilter('error', DeprecationWarning)
            self.assertRegex(context_io.utc_stamp(), r'^\d{8}T\d{6}Z$')
            self.assertRegex(context_io.utc_iso(), r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$')
            self.assertEqual(context_io.utc_iso(0), '1970-01-01T00:00:00Z')
        sample = self.root / 'sample.txt'
        sample.write_text('alpha\nBEGIN\nline1\nline2\nEND\nomega\n', encoding='utf-8')
        text = context_io.read_text(str(sample))
        self.assertEqual(context_io.sha256_text(text), context_io.sha256_file(str(sample)))
        self.assertEqual(context_io.extract_block(text, 'BEGIN', 'END'), 'line1\nline2')
        self.assertIsNone(context_io.extract_block(text, 'MISSING', 'END'))
        self.assertIsNone(context_io.extract_block(text, 'BEGIN', 'MISSING'))
        self.assertEqual(context_io.current_shape(str(sample)), ('file', context_io.sha256_file(str(sample))))
        self.assertEqual(context_io.current_shape(str(self.root / 'absent')), ('absent', None))
        self.assertIsNone(context_io.restore_guard({
            'original_path': str(sample),
            'sha256_after_apply': context_io.sha256_file(str(sample)),
        }))
        self.assertIsNotNone(context_io.restore_guard({
            'original_path': str(sample),
            'sha256_after_apply': '0' * 64,
        }))
        self.assertIsNone(context_io.restore_guard({'original_path': str(self.root / 'absent')}))
        self.assertIsNotNone(context_io.restore_guard({'original_path': str(sample)}))


if __name__=='__main__':unittest.main(verbosity=2)
