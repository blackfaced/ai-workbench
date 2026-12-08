#!/usr/bin/env python3
"""Direct launches reuse real renderer; isolated HOME and recording native CLI."""
import importlib.util
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
import test_botmux_context as fixtures
TOOLS = fixtures.TOOLS
sys.path.insert(0,str(TOOLS))
import cli_context


class Direct(fixtures.Startup):
    # Inherited tests also exercise the shared implementation after refactoring.
    def setUp(self):
        super().setUp()
        old=self.native.read_text()
        body=old.split('\n',1)[1]
        self.native.write_text('#!'+sys.executable+'\nimport sys,os,json\nfrom pathlib import Path\nif "debug" not in sys.argv:\n Path(os.environ["CLI_RECORD"]).write_text(json.dumps({"args":sys.argv[1:],"cwd":os.getcwd(),"stdin":sys.stdin.read()})); sys.exit(23)\n'+'sys.stdin.read()\n'+body)
        self.env['CLI_RECORD']=str(self.root/'native-record.json')
    def direct(self,*args,cwd=None,input=None):
        extra = {'input': input} if input is not None else {'stdin': subprocess.DEVNULL}
        return subprocess.run([sys.executable,str(TOOLS/'cli_context.py'),'--registry',str(self.registry),'--client','codex','--',*args],cwd=cwd or self.wt,env=self.env,text=True,capture_output=True,**extra)
    def test_trae_verified_upgrade_and_branch_change_execute_native_quietly(self):
        self.managed_installer_upgrade()
        self.git(self.wt,'commit','--allow-empty','-qm','parallel branch')
        args=['exec','literal prompt']
        for _ in range(2):
            r=subprocess.run([sys.executable,str(TOOLS/'cli_context.py'),'--registry',str(self.registry),'--client','trae','--',*args],cwd=self.wt,env=self.env,text=True,capture_output=True,stdin=subprocess.DEVNULL)
            self.assertEqual(r.returncode,23,r.stderr)
            self.assertEqual(r.stderr,'')
            self.assertEqual(json.loads((self.root/'native-record.json').read_text())['args'],args)
            receipt=json.loads((self.wt/'.ai-workbench/project-context/cli-startup.json').read_text())
            self.assertEqual(receipt['status'],'PASS')
            self.assertEqual(receipt['installer']['status'],'UPGRADED')
            self.assertEqual(receipt['analysis']['reason'],'different_revision')
            self.assertTrue(all(all(c.values()) for c in receipt['checks'].values()))
    def test_direct_fresh_worktree_before_exec_and_original_arguments(self):
        args=['exec','--model','a model','literal --cd /other $ ` quote "']
        r=self.direct(*args);self.assertEqual(r.returncode,23,r.stderr)
        self.assertEqual(json.loads((self.root/'native-record.json').read_text()),{'args':args,'cwd':str(self.wt),'stdin':''})
        self.assertEqual(json.loads((self.wt/'.ai-workbench/project-context/cli-startup.json').read_text())['status'],'PASS')

    def test_changed_diagnostic_options_recheck_before_native_exec(self):
        hidden_context = 'fixture-without-project-context'
        body = self.native.read_text()
        self.native.write_text(body.replace(
            'print(json.dumps(',
            f'if {hidden_context!r} in sys.argv: d = "fixture context absent"\nprint(json.dumps(',
        ))
        initial = self.direct('--profile', 'fixture-with-context', 'exec', 'prompt')
        self.assertEqual(initial.returncode, 23, initial.stderr)
        receipt = self.wt / '.ai-workbench/project-context/cli-startup.json'
        self.assertNotIn('fixture-with-context', receipt.read_text())
        native_record = self.root / 'native-record.json'
        native_record.unlink()

        result = self.direct('--profile', hidden_context, 'exec', 'prompt')

        self.assertEqual(result.returncode, 78, result.stderr)
        self.assertIn('native context loading failed: codex', result.stderr)
        self.assertFalse(native_record.exists())

    def test_changed_project_trust_rechecks_before_native_exec(self):
        start = self.direct('exec', 'prompt')
        self.assertEqual(start.returncode, 23, start.stderr)
        native_record = self.root / 'native-record.json'
        native_record.unlink()
        for config, checkout in (('.codex/config.toml', self.wt), ('.trae/traecli.toml', self.repo)):
            with self.subTest(config=config, checkout=checkout.name):
                path = self.home / config
                original = path.read_text()
                table = f'[projects.{json.dumps(str(checkout))}]\n'
                trusted = table + 'trust_level = "trusted"'
                self.assertIn(trusted, original)
                edited = original.replace(trusted, table + 'trust_level = "untrusted"')
                path.write_text(edited)
                try:
                    result = self.direct('exec', 'prompt')
                    self.assertEqual(result.returncode, 78, result.stderr)
                    self.assertIn('preflight command failed: setup apply', result.stderr)
                    self.assertFalse(native_record.exists())
                    self.assertEqual(path.read_text(), edited)
                finally:
                    path.write_text(original)

    def test_same_startup_inputs_reuse_receipt(self):
        options = ('--profile', 'fixture-with-context', 'exec')
        start = self.direct(*options, 'first prompt')
        self.assertEqual(start.returncode, 23, start.stderr)
        receipt = self.wt / '.ai-workbench/project-context/cli-startup.json'
        original = receipt.read_bytes()
        self.assertEqual(json.loads(original)['status'], 'PASS')
        stamp = receipt.stat().st_mtime_ns
        config = self.home / '.codex/config.toml'
        with config.open('a') as stream:
            stream.write(f'\n[projects.{json.dumps(str(self.root / "unrelated"))}]\ntrust_level = "untrusted"\n')

        result = self.direct(*options, 'another prompt')

        self.assertEqual(result.returncode, 23, result.stderr)
        self.assertEqual(receipt.read_bytes(), original)
        self.assertEqual(receipt.stat().st_mtime_ns, stamp)
        native = json.loads((self.root / 'native-record.json').read_text())
        self.assertEqual(native['args'], [*options, 'another prompt'])

    def test_rule_directory_activation_refreshes_startup_without_registry_pin(self):
        self.decl.write_text(json.dumps({
            'rulesSource': {'directory': 'owned-rules'},
            'additiveEntry': {'clients': ['codex', 'trae']},
        }))
        registry = json.loads(self.registry.read_text())
        project = next(iter(registry['projects'].values()))
        project.pop('pin')
        project['declaration_sha256'] = hashlib.sha256(self.decl.read_bytes()).hexdigest()
        registry_text = json.dumps(registry)
        self.registry.write_text(registry_text)
        source = self.root / 'rules.md'
        receipt_path = self.wt / '.ai-workbench/project-context/cli-startup.json'
        project_config = self.wt / '.codex/config.toml'
        for raw in (b'First activated rule.', b'Second activated rule.\r\nKeep this line.', b'First activated rule.'):
            source.write_bytes(raw)
            result = subprocess.run(
                [self.installer, '--repo', self.repo, '--declaration', self.decl, '--activate-rules', source],
                env=self.env, capture_output=True, text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            result = self.direct('exec', 'fixture')
            self.assertEqual(result.returncode, 23, result.stderr)
            revision = hashlib.sha256(raw).hexdigest()
            receipt = json.loads(receipt_path.read_text())
            self.assertEqual(receipt['pin'], revision)
            self.assertIn(revision, project_config.read_text())
            self.assertIn(raw.decode().replace('\r\n', '\n'), project_config.read_text())
            self.assertEqual(self.registry.read_text(), registry_text)
        snapshot = self.repo / 'owned-rules' / 'releases' / (revision + '.md')
        snapshot.write_text('unapproved edit')
        previous = project_config.read_bytes()
        result = self.direct('exec', 'fixture')
        self.assertEqual(result.returncode, 78, result.stderr)
        self.assertIn('managed rule source digest mismatch', result.stderr)
        self.assertEqual(project_config.read_bytes(), previous)

    def test_interactive_and_piped_stdin_survive_preflight(self):
        for args in [[],['exec','-']]:
            r=self.direct(*args,input='private piped prompt with $ and `\n')
            self.assertEqual(r.returncode,23,r.stderr)
            self.assertEqual(json.loads((self.root/'native-record.json').read_text())['stdin'],'private piped prompt with $ and `\n')
    def test_excluded_private_guidance_provision_and_conflict(self):
        self.git(self.repo,'rm','--cached','AGENTS.md')
        self.git(self.repo,'commit','-qm','private guidance')
        self.git(self.repo,'worktree','remove',str(self.wt))
        self.git(self.repo,'worktree','add','-q','--detach',str(self.wt),'HEAD')
        excludes=self.repo/'.git/info/exclude';excludes.write_text(excludes.read_text()+'/AGENTS.md\n')
        self.assertFalse((self.wt/'AGENTS.md').exists())
        r=self.direct('exec','prompt');self.assertEqual(r.returncode,78)
        registry=json.loads(self.registry.read_text());next(iter(registry['projects'].values()))['private_team_guidance']=True
        self.registry.write_text(json.dumps(registry))
        r=self.direct('exec','prompt');self.assertEqual(r.returncode,23,r.stderr)
        self.assertEqual((self.wt/'AGENTS.md').read_bytes(),(self.repo/'AGENTS.md').read_bytes())
        (self.wt/'AGENTS.md').write_text('foreign guidance')
        (self.root/'native-record.json').unlink()
        r=self.direct('exec','prompt');self.assertEqual(r.returncode,78)
        self.assertEqual((self.wt/'AGENTS.md').read_text(),'foreign guidance')
        self.assertFalse((self.root/'native-record.json').exists())
    def test_project_document_budget_defaults_are_scoped_and_bounded(self):
        registry=json.loads(self.registry.read_text());entry=next(iter(registry['projects'].values()))
        entry['client_defaults']={'codex':{'project_doc_max_bytes':65536}}
        self.registry.write_text(json.dumps(registry))
        r=self.direct('exec','prompt');self.assertEqual(r.returncode,23,r.stderr)
        self.assertEqual(json.loads((self.root/'native-record.json').read_text())['args'],['-c','project_doc_max_bytes=65536','exec','prompt'])
        r=self.direct('exec','prompt',cwd=self.root);self.assertEqual(r.returncode,23,r.stderr)
        self.assertEqual(json.loads((self.root/'native-record.json').read_text())['args'],['exec','prompt'])
        entry['client_defaults']['codex']['project_doc_max_bytes']=999999999
        self.registry.write_text(json.dumps(registry));r=self.direct('exec','prompt');self.assertEqual(r.returncode,78)
    def test_cd_variants_and_prompt_boundary(self):
        for option in [['-C',str(self.wt)],['--cd='+str(self.wt)],['-C'+str(self.wt)]]:
            with self.subTest(option=option):
                r=self.direct(*option,'exec','--json','prompt',cwd=self.root);self.assertEqual(r.returncode,23,r.stderr)
        selected,_,_,_=cli_context.launch_options(['exec','prompt','--cd','/bad'],self.wt)
        self.assertEqual(selected,str(self.wt))
        selected,_,_,_=cli_context.launch_options(['-c','key=--cd','--cd',str(self.wt),'prompt'],self.root)
        self.assertEqual(selected,str(self.wt))
    def test_help_and_update_do_not_apply(self):
        for args in [['--help'],['update'],['exec','--help']]:
            r=self.direct(*args);self.assertEqual(r.returncode,23,r.stderr)
        self.assertFalse((self.wt/'.codex/config.toml').exists())
    def test_unknown_and_internal_worktree_block_only_registered(self):
        for args in [['--worktree'],['-w=name'],['exec','--unknown']]:
            r=self.direct(*args);self.assertEqual(r.returncode,78,r.stderr)
            self.assertFalse((self.root/'native-record.json').exists())
            r=self.direct(*args,cwd=self.root);self.assertEqual(r.returncode,23,r.stderr)
            (self.root/'native-record.json').unlink()
        self.assertFalse((self.wt/'.codex/config.toml').exists())
    def test_conflict_preserved_no_native_exec_durable_failure(self):
        path=self.wt/'.codex/config.toml';path.parent.mkdir();path.write_text('developer_instructions="FOREIGN"\n')
        r=self.direct('exec','private prompt');self.assertEqual(r.returncode,78)
        self.assertFalse((self.root/'native-record.json').exists());self.assertIn('FOREIGN',path.read_text())
        evidence=next((self.root/'failures').glob('*.json')).read_text();self.assertNotIn('private prompt',evidence)
    def test_same_origin_clone_and_non_git_no_setup(self):
        other=self.root/'clone';subprocess.run(['git','clone','-q',str(self.repo),str(other)],check=True,env=self.env)
        for cwd in [other,self.root]:
            r=self.direct('exec','prompt',cwd=cwd);self.assertEqual(r.returncode,23,r.stderr);self.assertFalse((cwd/'.codex').exists())
    def test_subdirectory_prepares_root_without_chdir(self):
        nested=self.wt/'nested';nested.mkdir()
        # Real native loaders discover root config. Fixture only needs to emulate
        # this lookup; no application model is involved.
        s=self.native.read_text().replace('p=Path.cwd();d=', 'p=Path(subprocess.check_output(["git","rev-parse","--show-toplevel"],text=True).strip());d=')
        self.native.write_text(s.replace('import sys,os,json','import sys,os,json,subprocess'))
        r=self.direct('exec','prompt',cwd=nested);self.assertEqual(r.returncode,23,r.stderr)
        self.assertEqual(json.loads((self.root/'native-record.json').read_text())['cwd'],str(nested))


if __name__=='__main__':unittest.main()
