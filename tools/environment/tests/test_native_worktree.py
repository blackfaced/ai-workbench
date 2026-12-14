#!/usr/bin/env python3
"""Native-style Git creation: pre-config gate, no model and isolated HOME."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
from unittest import mock
import test_botmux_context as fixtures
TOOLS=fixtures.TOOLS


class Native(fixtures.Startup):
    def setUp(self):
        super().setUp()
        self.target=self.root/'native-checkout'
        shim=self.root/'shim/git';shim.parent.mkdir()
        shim.write_text('#!'+sys.executable+'\nimport sys,runpy\nsys.path.insert(0,'+repr(str(TOOLS))+')\nsys.argv=["native_worktree.py","--registry",'+repr(str(self.registry))+',"--git","--",*sys.argv[1:]]\nrunpy.run_path('+repr(str(TOOLS/'native_worktree.py'))+',run_name="__main__")\n');shim.chmod(0o755)
        registry=json.loads(self.registry.read_text());registry['native_worktree']={'git':'/usr/bin/git','shim':str(shim),'shim_sha256':hashlib.sha256(shim.read_bytes()).hexdigest(),'versions':{'codex':'fixture-native','trae':'fixture-native'}};registry['desktop_client']=str(self.native);self.registry.write_text(json.dumps(registry))
        native=self.native.read_text();self.native.write_text(native.split('\n',1)[0]+'\n'+'''import os,sys,subprocess,json
from pathlib import Path
if '--version' in sys.argv:print('fixture-native');sys.exit(0)
if '--worktree' in sys.argv:
 target=Path('''+repr(str(self.target))+''')
 if os.environ.get('ALLOCATE_EMPTY'):target.mkdir()
 subprocess.run(['git','worktree','add','--detach','--no-checkout',str(target),'HEAD'],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
 subprocess.run(['git','-C',str(target),'--work-tree=.','reset','--hard','--no-recurse-submodules','HEAD'],check=True,stdout=subprocess.DEVNULL)
 receipt=json.loads((target/'.ai-workbench/project-context/native-worktree-startup.json').read_text())
 print(json.dumps({'status':receipt['status'],'target':str(target),'first_start_private_loaded':'PROJECT_PRIVATE' in (target/'.codex/config.toml').read_text()}));sys.exit(0)
'''+native.split('\n',1)[1])
    def direct(self,*args):
        return subprocess.run([sys.executable,str(TOOLS/'cli_context.py'),'--registry',str(self.registry),'--client','codex','--',*args],cwd=self.repo,env=self.env,capture_output=True,text=True)
    def test_first_native_materialization_prepares_before_client_config(self):
        r=self.direct('--worktree','exec','prompt');self.assertEqual(r.returncode,0,r.stderr)
        self.assertTrue(json.loads(r.stdout.strip().splitlines()[-1])['first_start_private_loaded'])
        token=json.loads(next((self.root/'pending').glob('*.json')).read_text());self.assertEqual(token['status'],'PASS');self.assertEqual(token['target'],str(self.target))
    def test_native_preallocated_empty_directory_is_supported(self):
        self.env['ALLOCATE_EMPTY']='1'
        r=self.direct('--worktree','exec','prompt');self.assertEqual(r.returncode,0,r.stderr)
        self.assertTrue(json.loads(r.stdout.strip().splitlines()[-1])['first_start_private_loaded'])
    def test_desktop_setup_reuses_native_loading_and_identity(self):
        env=dict(self.env,CODEX_SOURCE_TREE_PATH=str(self.repo),CODEX_WORKTREE_PATH=str(self.wt))
        r=subprocess.run([sys.executable,str(TOOLS/'native_worktree.py'),'--registry',str(self.registry),'--desktop'],cwd=self.wt,env=env,capture_output=True,text=True)
        self.assertEqual(r.returncode,0,r.stderr);receipt=json.loads((self.wt/'.ai-workbench/project-context/native-worktree-startup.json').read_text());self.assertTrue(all(receipt['checks']['desktop'].values()))
        env['CODEX_SOURCE_TREE_PATH']=str(self.root);r=subprocess.run([sys.executable,str(TOOLS/'native_worktree.py'),'--registry',str(self.registry),'--desktop'],cwd=self.wt,env=env,capture_output=True,text=True);self.assertEqual(r.returncode,78)

    def test_desktop_refuses_read_only_receipt_before_provisioning(self):
        destination = self.wt/'.ai-workbench/project-context'
        destination.mkdir(parents=True)
        destination.chmod(0o500)
        try:
            env = dict(self.env, CODEX_SOURCE_TREE_PATH=str(self.repo), CODEX_WORKTREE_PATH=str(self.wt))
            result = subprocess.run(
                [sys.executable, str(TOOLS/'native_worktree.py'), '--registry', str(self.registry), '--desktop'],
                cwd=self.wt, env=env, capture_output=True, text=True,
            )
            self.assertEqual(result.returncode, 78, result.stdout + result.stderr)
            self.assertFalse((self.wt/'.codex/config.toml').exists())
            self.assertFalse((self.repo/'.codex/config.toml').exists())
            self.assertFalse((self.home/'.codex/config.toml').exists())
            self.assertFalse((destination/'native-worktree-startup.json').exists())
        finally:
            destination.chmod(0o700)

    def test_fixed_entry_startup_after_upgrade_and_rollback(self):
        first = self.managed_installer_upgrade()
        entry = self.installer.read_bytes()
        env = dict(self.env, CODEX_SOURCE_TREE_PATH=str(self.repo), CODEX_WORKTREE_PATH=str(self.wt))
        cases = (
            ('botmux', ['--check-cwd', str(self.wt)], 'botmux-startup.json'),
            ('cli', ['--client', 'codex', '--', 'fixture'], 'cli-startup.json'),
            ('native-worktree', ['--desktop'], 'native-worktree-startup.json'),
        )
        for action, version in ((None, first.name), ('install', 'second'), ('rollback', first.name)):
            with self.subTest(version=version, action=action):
                if action is not None:
                    result = subprocess.run(
                        [sys.executable, TOOLS / 'install_project_context.py', action,
                         '--root', first.parent, '--entry', self.installer, '--version', version],
                        env=env, capture_output=True, text=True,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.installer.read_bytes(), entry)
                for mode, args, receipt in cases:
                    result = subprocess.run(
                        [self.installer, '--startup', mode, '--registry', self.registry, *args],
                        cwd=self.wt, env=env, capture_output=True, text=True,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    evidence = json.loads((self.wt / '.ai-workbench/project-context' / receipt).read_text())
                    self.assertEqual(evidence['installer']['version'], version)
        registry = json.loads(self.registry.read_text())
        shim = Path(registry['native_worktree']['shim'])
        shim.write_text(
            '#!' + sys.executable + '\nimport os, sys\n'
            + 'entry = ' + repr(str(self.installer)) + '\n'
            + 'registry = ' + repr(str(self.registry)) + '\n'
            + 'os.execv(entry, [entry, "--startup", "git", "--registry", registry, "--", *sys.argv[1:]])\n'
        )
        registry['native_worktree']['shim_sha256'] = hashlib.sha256(shim.read_bytes()).hexdigest()
        declaration = json.loads(self.decl.read_text())
        declaration['rulesSource'] = {'directory': 'rules'}
        self.decl.write_text(json.dumps(declaration))
        project = next(iter(registry['projects'].values()))
        project.pop('pin')
        project['declaration_sha256'] = hashlib.sha256(self.decl.read_bytes()).hexdigest()
        self.registry.write_text(json.dumps(registry))

        first_rule = self.root / 'first.md'
        first_rule.write_text('First active rule.')
        second_rule = self.root / 'second.md'
        second_rule.write_text('Second active rule.')
        activate_rules = [self.installer, '--repo', self.repo, '--declaration', self.decl, '--activate-rules']
        result = subprocess.run([*activate_rules, first_rule], cwd=self.repo, env=env,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

        # Cross both activation boundaries after CLI preflight and before the
        # native process starts worktree materialization.
        activate_release = [sys.executable, TOOLS / 'install_project_context.py', 'rollback',
                            '--root', first.parent, '--entry', self.installer, '--version', 'second']
        branch = "if '--worktree' in sys.argv:\n"
        insert = ''.join(f' subprocess.run({[str(arg) for arg in argv]!r}, check=True, stdout=subprocess.DEVNULL)\n'
                         for argv in (activate_release, [*activate_rules, second_rule]))
        self.native.write_text(self.native.read_text().replace(branch, branch + insert, 1))
        result = subprocess.run(
            [self.installer, '--startup', 'cli', '--registry', self.registry,
             '--client', 'codex', '--', '--worktree', 'exec', 'fixture'],
            cwd=self.repo, env=env, capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        receipt = self.target / '.ai-workbench/project-context/native-worktree-startup.json'
        in_flight = json.loads(receipt.read_text())
        self.assertEqual(in_flight['installer']['version'], first.name)
        self.assertEqual(in_flight['pin'], hashlib.sha256(first_rule.read_bytes()).hexdigest())
        next_start = subprocess.run(
            [self.installer, '--startup', 'botmux', '--registry', self.registry, '--check-cwd', self.target],
            env=env, capture_output=True, text=True,
        )
        self.assertEqual(next_start.returncode, 0, next_start.stderr)
        evidence = json.loads(next_start.stdout)
        self.assertEqual(evidence['installer']['version'], 'second')
        self.assertEqual(evidence['pin'], hashlib.sha256(second_rule.read_bytes()).hexdigest())

    def register_private_skill(self):
        name = 'example-check'
        package = self.root / 'packages' / name
        package.mkdir(parents=True)
        (package / 'SKILL.md').write_text('---\nname: example-check\ndescription: Check a fixture.\n---\n')
        (package / 'guide.md').write_text('Companion material')
        registry = json.loads(self.registry.read_text())
        entry = next(iter(registry['projects'].values()))
        entry['private_skills'] = {name: {'source': str(package), 'files': {
            file.name: hashlib.sha256(file.read_bytes()).hexdigest() for file in package.iterdir()
        }}}
        with (self.repo / '.git/info/exclude').open('a') as excludes:
            excludes.write('/.agents/skills/\n/.claude/skills/\n')
        # Use the real discovery helper and JSON-RPC transport. This fixture
        # client advertises the package only if its worktree entry is readable.
        client = self.root / 'fixture-codex'
        client.write_text('#!' + sys.executable + '\n' + '''
import json, os, sys
from pathlib import Path
if sys.argv[1:] == ['app-server']:
    for line in sys.stdin:
        request = json.loads(line)
        if request['method'] == 'skills/list':
            root, = request['params']['cwds']
            path = Path(root) / '.agents/skills/example-check/SKILL.md'
            skills = [{'name': 'example-check', 'path': str(path),
                       'enabled': Path(sys.argv[0]).name != 'disabled-client'}] if path.is_file() else []
            print(json.dumps({'id': request['id'], 'result': {'data': [{'cwd': root, 'skills': skills}]}}), flush=True)
            break
else:
    native = ''' + repr(str(self.native)) + '''
    os.execv(native, [native, *sys.argv[1:]])
''')
        client.chmod(0o700)
        registry['clients']['codex'] = registry['desktop_client'] = str(client)
        self.registry.write_text(json.dumps(registry))
        return package

    def run_desktop(self):
        env = dict(self.env, CODEX_SOURCE_TREE_PATH=str(self.repo), CODEX_WORKTREE_PATH=str(self.wt))
        return subprocess.run([sys.executable, str(TOOLS / 'native_worktree.py'), '--desktop',
                               '--registry', str(self.registry)], cwd=self.wt, env=env, text=True, capture_output=True)

    def test_native_entries_run_without_botmux_adapter(self):
        tools = self.root / 'native-tools'
        tools.mkdir()
        for path in TOOLS.glob('*.py'):
            if path.name != 'botmux_context.py':
                shutil.copy2(path, tools / path.name)
        env = dict(self.env, CODEX_SOURCE_TREE_PATH=str(self.repo), CODEX_WORKTREE_PATH=str(self.wt))
        env.pop('PYTHONPATH', None)
        entries = [
            ('native_worktree.py', ['--desktop'], 'native-worktree-startup.json'),
            ('cli_context.py', ['--client', 'codex', '--', 'fixture prompt'], 'cli-startup.json'),
        ]
        for entry, args, receipt in entries:
            with self.subTest(entry=entry):
                result = subprocess.run(
                    [sys.executable, tools / entry, '--registry', self.registry, *args],
                    cwd=self.wt, env=env, text=True, capture_output=True,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                evidence = json.loads((self.wt / '.ai-workbench/project-context' / receipt).read_text())
                self.assertEqual(evidence['status'], 'PASS')

    def test_desktop_requires_team_guidance_in_user_input(self):
        desktop = self.root / 'desktop-client'
        desktop.write_text('#!' + sys.executable + '\n' + '''
import json, tomllib
from pathlib import Path
project = tomllib.loads(Path('.codex/config.toml').read_text())['developer_instructions']
team = Path('AGENTS.md').read_text()
print(json.dumps([{'role': 'developer', 'content': project + '\\n' + team},
                  {'role': 'user', 'content': team.splitlines()[0]}]))
''')
        desktop.chmod(0o755)
        registry = json.loads(self.registry.read_text())
        registry['desktop_client'] = str(desktop)
        self.registry.write_text(json.dumps(registry))

        result = self.run_desktop()
        self.assertEqual(result.returncode, 78, result.stderr)
        self.assertIn('Desktop native context loading failed: team_guidance', result.stderr)
        self.assertFalse((self.wt / '.ai-workbench/project-context/native-worktree-startup.json').exists())

    def test_desktop_private_skill_repeated_setup_and_package_drift(self):
        package = self.register_private_skill()
        for _ in range(2):
            result = self.run_desktop()
            self.assertEqual(result.returncode, 0, result.stderr)
            for client in ('.agents', '.claude'):
                link = self.wt / client / 'skills' / package.name
                self.assertTrue(link.is_symlink())
                self.assertEqual((link / 'guide.md').resolve(), package / 'guide.md')
        self.assertEqual(subprocess.check_output(['git', '-C', self.wt, 'status', '--porcelain'], env=self.env), b'')
        (package / 'guide.md').write_text('Changed after registration')
        self.assertEqual(self.run_desktop().returncode, 78)

    def test_private_skill_foreign_entry_preserved_before_setup(self):
        package = self.register_private_skill()
        occupied = self.wt / '.claude/skills' / package.name
        occupied.mkdir(parents=True)
        (occupied / 'SKILL.md').write_text('Branch guidance')
        self.git(self.wt, 'add', '-f', '.claude')
        self.assertEqual(self.run_desktop().returncode, 78)
        self.assertEqual((occupied / 'SKILL.md').read_text(), 'Branch guidance')
        self.assertFalse((self.wt / '.agents').exists())

    def test_desktop_disabled_skill_cannot_publish_pass(self):
        self.register_private_skill()
        registry = json.loads(self.registry.read_text())
        disabled = self.root / 'disabled-client'
        disabled.symlink_to(registry['desktop_client'])
        registry['desktop_client'] = str(disabled)
        self.registry.write_text(json.dumps(registry))
        result = self.run_desktop()
        self.assertEqual(result.returncode, 78, result.stderr)
        self.assertIn('absent or ambiguous', result.stderr)
        self.assertFalse((self.wt / '.ai-workbench/project-context/native-worktree-startup.json').exists())
    def test_native_project_settings_owned_idempotent_and_foreign_conflict(self):
        d=json.loads(self.decl.read_text());d['clientSettings']={'codex':{'project_doc_max_bytes':65536},'trae':{'project_doc_max_bytes':65536}};self.decl.write_text(json.dumps(d));reg=json.loads(self.registry.read_text());next(iter(reg['projects'].values()))['declaration_sha256']=hashlib.sha256(self.decl.read_bytes()).hexdigest();self.registry.write_text(json.dumps(reg))
        r=self.run_gate('--check-cwd',str(self.wt));self.assertEqual(r.returncode,0,r.stderr)
        p=self.wt/'.codex/config.toml';before=p.read_bytes();self.assertIn('project_doc_max_bytes = 65536',p.read_text())
        r=self.run_gate('--check-cwd',str(self.wt));self.assertEqual(r.returncode,0,r.stderr);self.assertEqual(before,p.read_bytes())
        foreign=self.root/'foreign';self.git(self.repo,'worktree','add','-q','--detach',str(foreign));f=foreign/'.codex/config.toml';f.parent.mkdir();f.write_text('project_doc_max_bytes=1024\n')
        r=self.run_gate('--check-cwd',str(foreign));self.assertEqual(r.returncode,78);self.assertEqual(f.read_text(),'project_doc_max_bytes=1024\n')

    def instrument_git_shim(self):
        registry = json.loads(self.registry.read_text())
        shim = Path(registry['native_worktree']['shim'])
        log_path = self.root / 'shim-invocations.jsonl'
        if log_path.exists():
            log_path.unlink()
        shim.write_text(
            '#!' + sys.executable + '\n'
            'import json, os, runpy, sys\n'
            'with open(' + repr(str(log_path)) + ', "a", encoding="utf-8") as handle:\n'
            '    handle.write(json.dumps({"argv": sys.argv[1:], "preparing": os.environ.get("AIWB_NATIVE_WORKTREE_PREPARING")}) + "\\n")\n'
            'sys.path.insert(0, ' + repr(str(TOOLS)) + ')\n'
            'sys.argv = ["native_worktree.py", "--registry", ' + repr(str(self.registry)) + ', "--git", "--", *sys.argv[1:]]\n'
            'runpy.run_path(' + repr(str(TOOLS / 'native_worktree.py')) + ', run_name="__main__")\n'
        )
        shim.chmod(0o755)
        registry['native_worktree']['shim_sha256'] = hashlib.sha256(shim.read_bytes()).hexdigest()
        self.registry.write_text(json.dumps(registry))
        return shim, log_path

    def test_worktree_materialization_does_not_recurse_through_git_shim(self):
        shim, log_path = self.instrument_git_shim()
        shim_link = self.root / 'shim-link'
        shim_link.symlink_to(shim.parent)
        extra_path = os.pathsep.join([str(shim_link), str(shim.parent) + '/', str(shim.parent)])
        native_text = self.native.read_text(encoding='utf-8')
        marker = "if '--worktree' in sys.argv:\n"
        self.native.write_text(
            native_text.replace(
                marker,
                marker + ' os.environ["PATH"]=' + repr(extra_path) + '+os.pathsep+os.environ["PATH"]\n',
                1,
            ),
            encoding='utf-8',
        )
        result = self.direct('--worktree', 'exec', 'prompt')
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout.strip().splitlines()[-1])
        self.assertEqual(payload['status'], 'PASS')
        self.assertTrue(payload['first_start_private_loaded'])
        token = json.loads(next((self.root / 'pending').glob('*.json')).read_text())
        self.assertEqual(token['status'], 'PASS')
        self.assertEqual(token['target'], str(self.target))

        invocations = [json.loads(line) for line in log_path.read_text(encoding='utf-8').splitlines()]
        self.assertEqual(
            [entry['argv'] for entry in invocations],
            [
                ['worktree', 'add', '--detach', '--no-checkout', str(self.target), 'HEAD'],
                ['-C', str(self.target), '--work-tree=.', 'reset', '--hard', '--no-recurse-submodules', 'HEAD'],
            ],
        )
        self.assertTrue(all(entry['preparing'] is None for entry in invocations))

    def test_git_shim_derecursion_preserves_blocking_identity_and_path_edge_cases(self):
        shim, log_path = self.instrument_git_shim()

        # 1. Tampering with shim/git without updating shim_sha256 still blocks startup.
        original = shim.read_text(encoding='utf-8')
        shim.write_text(original + '# tampered\n', encoding='utf-8')
        tampered = self.direct('--worktree', 'exec', 'prompt')
        self.assertEqual(tampered.returncode, 78, tampered.stderr)
        self.assertIn('registered source drift', tampered.stderr)
        self.assertFalse((self.root / 'pending').exists() and list((self.root / 'pending').glob('*.json')))
        shim.write_text(original, encoding='utf-8')

        # 2. Identity drift during materialization blocks, writes BLOCKED token/failure,
        #    withholds PASS/receipt, and does not recurse through shim/git.
        pending_dir = self.root / 'pending'
        pending_dir.mkdir(exist_ok=True, mode=0o700)
        token_path = pending_dir / 'drift-token.json'
        token_path.write_text(json.dumps({
            'status': 'MATERIALIZING',
            'source': str(self.repo),
            'common_dir': str(self.root / 'unrelated-common-dir'),
            'client': 'codex',
            'target': str(self.wt),
            'pid': os.getpid(),
            'rules_revision': None,
        }))
        env = dict(
            self.env,
            AIWB_NATIVE_WORKTREE_TOKEN=str(token_path),
            PATH=str(shim.parent) + os.pathsep + self.env['PATH'],
        )
        drift = subprocess.run(
            [str(shim), '-C', str(self.wt), '--work-tree=.', 'reset', '--hard', 'HEAD'],
            cwd=self.repo, env=env, capture_output=True, text=True,
        )
        self.assertEqual(drift.returncode, 78, drift.stderr)
        self.assertIn('native checkout identity drift', drift.stderr)
        self.assertEqual(json.loads(token_path.read_text())['status'], 'BLOCKED')
        self.assertFalse((self.wt / '.ai-workbench/project-context/native-worktree-startup.json').exists())
        failures = list((self.root / 'failures').glob('*.json'))
        self.assertTrue(failures)
        self.assertEqual(json.loads(failures[0].read_text())['status'], 'BLOCKED')
        invocations = [json.loads(line) for line in log_path.read_text(encoding='utf-8').splitlines()]
        self.assertEqual(len(invocations), 1)

        # 3. Path stripping edge cases: duplicates, symlinks, trailing slashes, empty/unset PATH.
        if str(TOOLS) not in sys.path:
            sys.path.insert(0, str(TOOLS))
        import native_worktree
        shim_link = self.root / 'shim-edge-link'
        shim_link.symlink_to(shim.parent)
        raw = os.pathsep.join([
            str(shim.parent),
            str(shim.parent) + '/',
            '/usr/bin',
            str(shim_link),
            str(shim_link) + '/',
            '/bin',
            str(shim.parent),
        ])
        self.assertEqual(native_worktree._strip_shim_from_path(shim.parent, raw), os.pathsep.join(['/usr/bin', '/bin']))
        self.assertEqual(native_worktree._strip_shim_from_path(shim.parent, ''), '')
        self.assertIsNone(native_worktree._strip_shim_from_path(shim.parent, None))

        registry = {'native_worktree': {'shim': str(shim)}}
        with mock.patch.dict(os.environ, {}, clear=True):
            native_worktree._disarm_shim_path(registry)
            self.assertNotIn('PATH', os.environ)
        with mock.patch.dict(os.environ, {'PATH': ''}, clear=True):
            native_worktree._disarm_shim_path(registry)
            self.assertEqual(os.environ['PATH'], '')
        with mock.patch.dict(os.environ, {'PATH': os.pathsep.join([str(shim.parent), str(shim_link) + '/'])}, clear=True):
            native_worktree._disarm_shim_path(registry)
            self.assertNotIn('PATH', os.environ)

    def test_sh_git_shim_fastpath_skips_python_after_pass_and_enforces_security_boundaries(self):
        import stat
        first = self.managed_installer_upgrade()
        self.assertTrue(first.is_dir())

        entry_log = self.root / 'entry-invocations.log'
        entry_proxy = self.root / 'logged-entry'
        entry_proxy.write_text(
            '#!/bin/sh\n'
            f'printf "%s\\n" "$*" >> {str(entry_log)!r}\n'
            f'exec {str(self.installer)!r} "$@"\n',
            encoding='utf-8',
        )
        entry_proxy.chmod(0o700)

        rendered = subprocess.run(
            [
                str(self.installer), '--startup', 'native-worktree',
                '--registry', str(self.registry),
                '--render-git-shim',
                '--entry', str(entry_proxy),
                '--real-git', '/usr/bin/git',
            ],
            env=self.env, capture_output=True, text=True,
        )
        self.assertEqual(rendered.returncode, 0, rendered.stderr)
        self.assertTrue(rendered.stdout.startswith('#!/bin/sh\n'))

        registry = json.loads(self.registry.read_text())
        shim = Path(registry['native_worktree']['shim'])
        shim.write_text(rendered.stdout, encoding='utf-8')
        shim.chmod(0o700)
        registry['native_worktree']['shim_sha256'] = hashlib.sha256(shim.read_bytes()).hexdigest()
        self.registry.write_text(json.dumps(registry))

        # Run a full native --worktree creation through the /bin/sh shim, then
        # execute follow-up Git commands inside the same session after PASS.
        follow_up = (
            " subprocess.run(['git', '-C', target, 'status', '--short'], check=True, stdout=subprocess.DEVNULL)\n"
            " subprocess.run(['git', '-C', target, 'rev-parse', 'HEAD'], check=True, stdout=subprocess.DEVNULL)\n"
            " subprocess.run(['git', '--version'], check=True, stdout=subprocess.DEVNULL)\n"
        )
        self.native.write_text(
            self.native.read_text(encoding='utf-8').replace(
                " subprocess.run(['git','-C',target,'--work-tree=.','reset','--hard','--no-recurse-submodules','HEAD'],check=True)\n",
                " subprocess.run(['git','-C',target,'--work-tree=.','reset','--hard','--no-recurse-submodules','HEAD'],check=True)\n"
                + follow_up,
                1,
            ),
            encoding='utf-8',
        )
        result = self.direct('--worktree', 'exec', 'prompt')
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout.strip().splitlines()[-1])
        self.assertEqual(payload['status'], 'PASS')
        self.assertTrue(payload['first_start_private_loaded'])

        tokens = list((self.root / 'pending').glob('*.json'))
        self.assertEqual(len(tokens), 1)
        token_path = tokens[0]
        self.assertEqual(json.loads(token_path.read_text())['status'], 'PASS')
        pass_marker = Path(str(token_path) + '.pass')
        self.assertTrue(pass_marker.is_file() and not pass_marker.is_symlink())
        self.assertEqual(stat.S_IMODE(pass_marker.stat().st_mode), 0o600)
        self.assertEqual(pass_marker.read_text(), 'PASS\n')

        # Only the 2 worktree creation Git calls should have entered Python;
        # all 3 post-PASS session Git calls must take the /bin/sh fast path.
        entry_calls = entry_log.read_text(encoding='utf-8').splitlines()
        self.assertEqual(len(entry_calls), 2, entry_calls)
        self.assertIn('worktree add', entry_calls[0])
        self.assertIn('reset --hard', entry_calls[1])

        # Additional post-PASS calls (including zero-arg git) stay on the /bin/sh fast path.
        fast_env = dict(self.env, AIWB_NATIVE_WORKTREE_TOKEN=str(token_path))
        rev = subprocess.run([str(shim), '-C', str(self.target), 'rev-parse', 'HEAD'],
                             env=fast_env, capture_output=True, text=True)
        self.assertEqual(rev.returncode, 0, rev.stderr)
        zero_arg = subprocess.run([str(shim)], env=fast_env, capture_output=True, text=True)
        self.assertNotIn('unbound variable', zero_arg.stderr)
        self.assertEqual(len(entry_log.read_text(encoding='utf-8').splitlines()), 2)

        # Unset token or AIWB_NATIVE_WORKTREE_PREPARING=1 also bypass Python.
        unset_env = dict(self.env)
        unset_env.pop('AIWB_NATIVE_WORKTREE_TOKEN', None)
        unset_res = subprocess.run([str(shim), '--version'], env=unset_env, capture_output=True, text=True)
        self.assertEqual(unset_res.returncode, 0, unset_res.stderr)
        prep_env = dict(self.env, AIWB_NATIVE_WORKTREE_TOKEN=str(self.root / 'pending/not-pass.json'),
                        AIWB_NATIVE_WORKTREE_PREPARING='1')
        prep_res = subprocess.run([str(shim), '--version'], env=prep_env, capture_output=True, text=True)
        self.assertEqual(prep_res.returncode, 0, prep_res.stderr)
        self.assertEqual(len(entry_log.read_text(encoding='utf-8').splitlines()), 2)

        # Security 1: Forged token outside pending/ (or via .. / subdir) with a .pass file
        # MUST NOT take fast path; it must fall through to Python and block (exit 78).
        outside_token = self.root / 'forged.json'
        outside_token.write_text(json.dumps({'status': 'PASS'}))
        Path(str(outside_token) + '.pass').write_text('PASS\n')
        nested_dir = self.root / 'pending' / 'sub'
        nested_dir.mkdir()
        nested_token = nested_dir / 'nested.json'
        nested_token.write_text(json.dumps({'status': 'PASS'}))
        Path(str(nested_token) + '.pass').write_text('PASS\n')
        for bad_token in (
            str(outside_token),
            str(self.root / 'pending') + '/../forged.json',
            str(nested_token),
        ):
            with self.subTest(bad_token=bad_token):
                before_count = len(entry_log.read_text(encoding='utf-8').splitlines())
                forged = subprocess.run(
                    [str(shim), '--version'],
                    env=dict(self.env, AIWB_NATIVE_WORKTREE_TOKEN=bad_token),
                    capture_output=True, text=True,
                )
                self.assertEqual(forged.returncode, 78, forged.stderr)
                self.assertIn('invalid native startup token', forged.stderr)
                self.assertEqual(len(entry_log.read_text(encoding='utf-8').splitlines()), before_count + 1)

        # Security 2: Symlink at ${TOKEN}.pass MUST NOT trigger fast path AND must
        # fail closed during materialization without writing PASS.
        sym_token = self.root / 'pending' / 'symlink-pass.json'
        sym_token.write_text(json.dumps({
            'status': 'MATERIALIZING',
            'source': str(self.repo),
            'common_dir': str(self.repo / '.git'),
            'client': 'codex',
            'target': str(self.wt),
            'pid': os.getpid(),
            'rules_revision': None,
        }))
        real_pass_target = self.root / 'real-pass-target'
        real_pass_target.write_text('PASS\n')
        sym_marker = Path(str(sym_token) + '.pass')
        sym_marker.symlink_to(real_pass_target)
        before_count = len(entry_log.read_text(encoding='utf-8').splitlines())
        sym_run = subprocess.run(
            [str(shim), '-C', str(self.wt), '--work-tree=.', 'reset', '--hard', 'HEAD'],
            cwd=self.repo,
            env=dict(self.env, AIWB_NATIVE_WORKTREE_TOKEN=str(sym_token)),
            capture_output=True, text=True,
        )
        self.assertEqual(sym_run.returncode, 78, sym_run.stderr)
        self.assertIn('symlink refused', sym_run.stderr)
        self.assertEqual(json.loads(sym_token.read_text())['status'], 'BLOCKED')
        self.assertEqual(len(entry_log.read_text(encoding='utf-8').splitlines()), before_count + 1)

        # Security 3: Tampering with /bin/sh shim without updating shim_sha256 still blocks startup.
        orig_shim = shim.read_text(encoding='utf-8')
        shim.write_text(orig_shim + '# tampered\n', encoding='utf-8')
        tampered = self.direct('--worktree', 'exec', 'prompt')
        self.assertEqual(tampered.returncode, 78, tampered.stderr)
        self.assertIn('registered source drift', tampered.stderr)
        shim.write_text(orig_shim, encoding='utf-8')

        # Edge case: Paths containing spaces and shell glob metacharacters ([brackets]).
        weird_dir = self.root / 'dir with spaces [1]'
        weird_dir.mkdir()
        weird_reg = weird_dir / 'registry.json'
        weird_pending = weird_dir / 'pending'
        weird_pending.mkdir(mode=0o700)
        weird_token = weird_pending / 'tok.json'
        weird_token.write_text(json.dumps({'status': 'PASS'}))
        Path(str(weird_token) + '.pass').write_text('PASS\n')
        weird_shim = weird_dir / 'git'
        if str(TOOLS) not in sys.path:
            sys.path.insert(0, str(TOOLS))
        import native_worktree
        weird_shim.write_text(
            native_worktree.render_git_shim(entry_proxy, weird_reg, '/usr/bin/git'),
            encoding='utf-8',
        )
        weird_shim.chmod(0o700)
        before_count = len(entry_log.read_text(encoding='utf-8').splitlines())
        weird_res = subprocess.run(
            [str(weird_shim), '--version'],
            env=dict(self.env, AIWB_NATIVE_WORKTREE_TOKEN=str(weird_token)),
            capture_output=True, text=True,
        )
        self.assertEqual(weird_res.returncode, 0, weird_res.stderr)
        self.assertEqual(len(entry_log.read_text(encoding='utf-8').splitlines()), before_count)


if __name__=='__main__':unittest.main()
