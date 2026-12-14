import contextlib
import importlib.util
import hashlib
import io
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.dont_write_bytecode = True

HOOK = Path(__file__).with_name('confirm.py')
SPEC = importlib.util.spec_from_file_location('readonly_queries', HOOK)
policy = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(policy)

_STRIPPED_ENV_KEYS = ('AIWB_CLAUDE_CONFIRM_TIMING', 'RIPGREP_CONFIG_PATH')
_SAVED_MODULE_ENV = {}


def setUpModule():
    _SAVED_MODULE_ENV.clear()
    for key in _STRIPPED_ENV_KEYS:
        if key in os.environ:
            _SAVED_MODULE_ENV[key] = os.environ.pop(key)


def tearDownModule():
    for key in _STRIPPED_ENV_KEYS:
        if key in _SAVED_MODULE_ENV:
            os.environ[key] = _SAVED_MODULE_ENV[key]
        else:
            os.environ.pop(key, None)
    _SAVED_MODULE_ENV.clear()


def _isolated_hook_env(directory, extra=None):
    home = Path(directory)
    env = dict(
        os.environ,
        HOME=str(home),
        XDG_CONFIG_HOME=str(home / '.config'),
        XDG_DATA_HOME=str(home / '.local/share'),
        XDG_STATE_HOME=str(home / '.local/state'),
        GIT_CONFIG_GLOBAL=str(home / '.gitconfig'),
        PYTHONDONTWRITEBYTECODE='1',
    )
    for key in _STRIPPED_ENV_KEYS:
        env.pop(key, None)
    if extra:
        env.update(extra)
    return env


def invoke_in_process(command, mode='acceptEdits', tool='Bash', cwd='/tmp', rules=None, scripts=()):
    event = {'tool_name': tool, 'tool_input': {'command': command, 'timeout': 1000},
             'permission_mode': mode, 'cwd': str(cwd), 'hook_event_name': 'PreToolUse'}
    stdout = io.StringIO()
    effective_rules = RULES if rules is None else rules
    env_patch = {'AIWB_CLAUDE_CONFIRM_TIMING': '0'}
    with mock.patch.dict(os.environ, env_patch, clear=False), \
         mock.patch.object(policy.sys, 'argv', [str(HOOK)]), \
         mock.patch.object(policy.sys, 'stdin', io.StringIO(json.dumps(event))), \
         mock.patch.object(policy, 'load_policy', return_value=(effective_rules, list(scripts))), \
         contextlib.redirect_stdout(stdout):
        rc = policy.main()
    if rc != 0:
        raise AssertionError(f'confirm.main() exited with {rc}')
    raw = stdout.getvalue()
    return json.loads(raw)['hookSpecificOutput'] if raw else {}


def decision(command, tool='Bash'):
    result = invoke_in_process(command, tool=tool, rules=[])
    return result.get('permissionDecision')

class HookTests(unittest.TestCase):
    def test_branch_and_worktree_creation(self):
        for command in [
            'git branch feature/example', 'git branch feature/example origin/main',
            'git branch --track feature/example origin/main',
            'git -C /tmp -Cexample branch --no-track --create-reflog feature/example HEAD',
            'git switch -c feature/example', 'git switch --create=feature/example origin/main',
            'git switch -qcfeature/example --track=direct origin/main',
            'git checkout -b feature/example', 'git checkout -qbfeature/example origin/main',
            'git worktree add /tmp/new', 'git worktree add /tmp/new existing-branch',
            'git worktree add -b feature/example /tmp/new origin/main',
            'git worktree add -bfeature/example --track /tmp/new origin/main',
            'git worktree add --detach --no-checkout /tmp/new HEAD',
            'git worktree add --lock --reason "temporary checkout" /tmp/new HEAD',
            'git -C /tmp/example -c gc.auto=0 fetch origin main && '
            'git -C /tmp/example worktree add -b fix/example /tmp/new origin/main',
            'git worktree add -b fix/example /tmp/new HEAD 2>&1 | tail -10',
            'git branch fix/example && git branch --list',
            'for name in feature/a feature/b; do git branch "$name"; done',
            "ssh devbox 'git -C /tmp/example worktree add -b fix/example /tmp/new HEAD'",
        ]:
            with self.subTest(command=command):
                self.assertEqual(decision(command), 'allow')

    def test_branch_and_worktree_overrides_defer_without_hook_restrictions(self):
        for command in [
            'git branch --force existing HEAD', 'git branch -f existing HEAD',
            'git branch -D existing', 'git branch -m old new', 'git branch -C old new',
            'git switch -C existing HEAD', 'git switch --force-create existing',
            'git switch -c new --discard-changes', 'git switch -c new --merge',
            'git checkout -B existing HEAD', 'git checkout -b new -f',
            'git checkout -b new --pathspec-from-file=/tmp/paths',
            'git worktree add --force /tmp/new main', 'git worktree add -B existing /tmp/new HEAD',
            'git worktree remove /tmp/new', 'git worktree prune', 'git worktree move /tmp/a /tmp/b',
            'git worktree add -b one -b two /tmp/new', 'git worktree add -b',
            'git worktree add', 'git switch -c', 'git switch -c one -c two',
            'git branch one HEAD extra', 'git worktree add /tmp/new HEAD extra',
            'git -c core.hooksPath=/tmp/hooks worktree add /tmp/new',
            'git worktree add /tmp/new && rm -rf example',
            'git worktree add /tmp/new | sh', 'git branch new > /tmp/result',
        ]:
            with self.subTest(command=command):
                self.assertIsNone(decision(command))

    def test_creation_approval_executes_in_temporary_repository(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repo, tree = root / 'source', root / 'new worktree'
            repo.mkdir()
            env = dict(os.environ, HOME=directory, GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull)
            def git(path, *args):
                return subprocess.run(['git', '-C', str(path), *args], env=env,
                                      capture_output=True, text=True, check=True)
            git(repo, 'init', '-q')
            git(repo, 'config', 'user.name', 'Example User')
            git(repo, 'config', 'user.email', 'test@example.invalid')
            git(repo, 'config', 'core.hooksPath', os.devnull)
            git(repo, 'config', 'commit.gpgSign', 'false')
            (repo / 'sample.txt').write_text('committed\n')
            git(repo, 'add', 'sample.txt')
            git(repo, 'commit', '-qm', 'Example')
            commit = git(repo, 'rev-parse', 'HEAD').stdout
            prefix = 'git -C ' + shlex.quote(str(repo)) + ' '
            for suffix in ['branch created HEAD', 'switch -c switched HEAD',
                           'checkout -b checked HEAD',
                           'worktree add -b linked ' + shlex.quote(str(tree)) + ' HEAD']:
                command = prefix + suffix
                result = invoke(HOOK, command)
                self.assertEqual(result.get('permissionDecision'), 'allow')
                subprocess.run(result.get('updatedInput', {}).get('command', command),
                               shell=True, executable='/bin/bash', env=env,
                               capture_output=True, text=True, check=True)
            for branch in ['created', 'switched', 'checked', 'linked']:
                self.assertEqual(git(repo, 'rev-parse', branch).stdout, commit)
            self.assertEqual(git(repo, 'branch', '--show-current').stdout.strip(), 'checked')
            self.assertEqual(git(tree, 'branch', '--show-current').stdout.strip(), 'linked')
            self.assertEqual((tree / 'sample.txt').read_text(), 'committed\n')

    def test_fetch_with_repository_options_and_composition(self):
        for command in [
            'git fetch', 'git fetch origin feature/example',
            'git -C /tmp/example fetch origin main',
            'git -C /tmp -Cexample -c gc.auto=0 fetch origin main',
            'git -cgc.auto=0 -C /tmp/example fetch --tags origin',
            'git fetch --all --no-tags --verbose',
            'git fetch --depth=1 --deepen 2 --jobs=2 origin main',
            'git fetch --no-auto-maintenance --no-recurse-submodules origin',
            'git -C /tmp/example fetch origin main 2>&1 | tail -20',
            'cd /tmp/example && git fetch origin main && git status --short',
            "for remote in origin upstream; do git fetch \"$remote\"; done",
            "ssh devbox 'git -C /tmp/example -c gc.auto=0 fetch origin main'",
        ]:
            with self.subTest(command=command):
                self.assertEqual(decision(command), 'allow')

    def test_fetch_does_not_approve_overrides_or_unrecognized_chains(self):
        for command in [
            'git fetch --prune', 'git fetch -p', 'git fetch --prune-tags',
            'git fetch --force origin main', 'git fetch -f origin main',
            'git fetch origin +main:refs/heads/main', 'git fetch --update-head-ok',
            'git fetch --upload-pack=/tmp/helper origin', 'git fetch --stdin',
            'git fetch --depth', 'git fetch --depth=-1 origin',
            'git -c core.sshCommand=/tmp/helper fetch origin main',
            'git -c alias.download=fetch download origin main',
            'git --exec-path=/tmp fetch origin main',
            'git fetch origin main && rm -rf example',
            'git fetch origin main && git worktree remove /tmp/new',
            'git fetch origin main | sh', 'git fetch origin main > /tmp/result',
        ]:
            with self.subTest(command=command):
                self.assertIsNone(decision(command))

    def test_fetch_approval_executes_against_local_remote(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, target = root / 'source', root / 'target'
            env = dict(os.environ, HOME=directory, GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull)
            def git(path, *args):
                return subprocess.run(['git', '-C', str(path), *args], env=env,
                                      capture_output=True, text=True, check=True)
            for repo in (source, target):
                repo.mkdir()
                git(repo, 'init', '-q')
                git(repo, 'config', 'core.hooksPath', os.devnull)
                git(repo, 'config', 'commit.gpgSign', 'false')
            git(source, 'config', 'user.name', 'Example User')
            git(source, 'config', 'user.email', 'test@example.invalid')
            git(source, 'commit', '--allow-empty', '-qm', 'Example')
            git(source, 'branch', 'example')
            git(target, 'remote', 'add', 'origin', str(source))
            command = 'git -C ' + shlex.quote(str(target)) + ' -c gc.auto=0 fetch origin example'
            result = invoke(HOOK, command)
            self.assertEqual(result['permissionDecision'], 'allow')
            executed = result.get('updatedInput', {}).get('command', command)
            subprocess.run(executed, shell=True, executable='/bin/bash', env=env,
                           capture_output=True, text=True, check=True)
            self.assertEqual(git(target, 'rev-parse', 'FETCH_HEAD').stdout,
                             git(source, 'rev-parse', 'example').stdout)

    def test_routine_push_scripts_ssh_and_sensitive_operations(self):
        allowed = ['git push', 'git -C /tmp/example push --force origin main',
                   'python3 script.py', 'bash script.sh', 'node script.js',
                   'uv run --no-sync python script.py',
                   "ssh devbox 'git status --short'", 'ssh devbox git push',
                   "ssh -p 22 devbox 'python3 script.py'"]
        blocked = ['rm -rf example', 'git push --delete origin old',
                   'git push --prune origin', 'git push origin :old',
                   'gh pr merge 1', 'lark-cli im message +send --text hello',
                   "ssh devbox 'rm -rf example'", "ssh devbox 'gh pr merge 1'",
                   "ssh devbox 'lark-cli im message +send --text hello'",
                   'ssh -o ProxyCommand=example devbox git status',
                   "ssh devbox 'git push; rm -rf example'"]
        for command in allowed:
            with self.subTest(command=command):
                self.assertEqual(decision(command), 'allow')
        for command in blocked:
            with self.subTest(command=command):
                self.assertIsNone(decision(command))

    def test_discovery_and_chains(self):
        command = "PYTHONPATH=src:scripts .venv/bin/python -m unittest discover -s tests -p 'test_example.py' -v"
        self.assertEqual(decision(command), 'allow')
        self.assertEqual(decision(command + ' && ' + command), 'allow')
        self.assertEqual(decision("python3 -m unittest discover -s tests -p 'test_*.py'"), 'allow')

    def test_files_runners_and_selectors(self):
        for command in ['python3 test_x.py', '.venv/bin/python tools/tests/test_x.py -v',
                        'python3 -- "/tmp/test_spaced file.py"', 'python -m unittest',
                        'python3 -m unittest -v tests.test_x.Suite', 'python -m unittest discover',
                        'pytest', '.venv/bin/pytest -q tests/test_x.py::Suite::test_one',
                        'python3 -m pytest tests && pytest -q', "PYTHONPATH=src pytest -k 'smoke and (fast or local)'",
                        'uv run --no-sync python -B -m pytest', 'uv run pytest tests']:
            with self.subTest(command=command):
                self.assertEqual(decision(command), 'allow')

    def test_non_test_segments_and_wrappers(self):
        for command in ['python3 -c "import os; os.system(\'git push\')"', 'python3 -m other',
                        'pytest | sh', 'pytest > log', 'pytest & git status',
                        'pytest $(date)', 'pytest ; rm a',
                        'pytest &&', 'python -m pytest_extra', 'python3 -test_x.py']:
            with self.subTest(command=command):
                self.assertIsNone(decision(command))

    def test_defer_other_commands(self):
        base = "python3 -m unittest discover -s tests -p 'test_example.py'"
        for command in [base + '; rm -rf build',
                        'python3 -c "import os; os.system(\'git push\')"', base + ' $(echo x)']:
            with self.subTest(command=command):
                self.assertIsNone(decision(command))
        self.assertIsNone(decision('dir', 'PowerShell'))
        self.assertEqual(decision('ls'), 'allow')
        self.assertEqual(decision('echo pytest'), 'allow')


@unittest.skipUnless(hasattr(os, 'O_NOFOLLOW') and hasattr(os, 'getuid'), 'requires POSIX file checks')
class TimingTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        state = Path(directory.name) / 'state'
        self.log = state / 'ai-workbench' / 'claude-confirm-timing.jsonl'
        self.env = dict(
            os.environ,
            HOME=directory.name,
            XDG_CONFIG_HOME=str(Path(directory.name) / '.config'),
            XDG_DATA_HOME=str(Path(directory.name) / '.local/share'),
            XDG_STATE_HOME=str(state),
            GIT_CONFIG_GLOBAL=str(Path(directory.name) / '.gitconfig'),
            PYTHONDONTWRITEBYTECODE='1',
        )
        self.env.pop('AIWB_CLAUDE_CONFIRM_TIMING', None)
        self.env.pop('RIPGREP_CONFIG_PATH', None)

    def invoke_hook(self, command, enabled=None, args=()):
        env = self.env.copy()
        if enabled is not None:
            env['AIWB_CLAUDE_CONFIRM_TIMING'] = enabled
        event = {'tool_name': 'Bash', 'tool_input': {'command': command}}
        return subprocess.run([sys.executable, '-B', str(HOOK), *args], input=json.dumps(event),
                              env=env, text=True, capture_output=True, timeout=5, check=True).stdout

    def test_timing_requires_explicit_opt_in(self):
        stdout = self.invoke_hook('git status --short')
        self.assertEqual(json.loads(stdout)['hookSpecificOutput']['permissionDecision'], 'allow')
        self.assertEqual(self.invoke_hook('git status --short', '0'), stdout)
        self.assertFalse(self.log.parent.exists())

    def test_timing_records_stages_and_preserves_decisions(self):
        command = 'git status --short'
        self.assertEqual(self.invoke_hook(command, '1'), self.invoke_hook(command))
        self.assertEqual(self.invoke_hook('unrecognized-command', '1'), '')
        rows = [json.loads(line) for line in self.log.read_text().splitlines()]
        self.assertEqual([row['stage'] for row in rows], [
            'process_start', 'stdin_wait', 'stdin_read', 'result_write_start', 'result_written', 'exit',
            'process_start', 'stdin_wait', 'stdin_read', 'exit',
        ])
        for call in (rows[:6], rows[6:]):
            elapsed = [row['elapsed_ms'] for row in call]
            self.assertEqual(elapsed[0], 0)
            self.assertEqual(elapsed, sorted(elapsed))
            self.assertEqual(len({row['pid'] for row in call}), 1)
            for row in call:
                self.assertEqual(set(row), {'pid', 'ppid', 'stage', 'time_unix_ns', 'elapsed_ms'})
        self.assertEqual(self.log.stat().st_mode & 0o077, 0)

    def test_unavailable_log_preserves_decision(self):
        self.log.parent.mkdir(parents=True)
        target = self.log.with_name('existing.jsonl')
        target.write_text('keep this')
        self.log.symlink_to(target)
        self.assertEqual(self.invoke_hook('git status --short', '1'), self.invoke_hook('git status --short'))
        self.assertEqual(target.read_text(), 'keep this')

    def test_policy_check_does_not_start_timing(self):
        self.assertIn('Read-query policy valid', self.invoke_hook('', '1', args=('--check-policy',)))
        self.assertFalse(self.log.parent.exists())


RULES = [
    {'prefix': ['example-cli', 'catalog', 'entries', 'list'],
     'flags': ['--json', '--refresh', '-j'], 'value_options': ['--jq'], 'max_positionals': 0},
    {'prefix': ['example-cli', 'inventory', 'items', 'list'],
     'flags': ['--json'], 'value_options': ['--group', '--item-ids'], 'max_positionals': 0},
    {'prefix': ['document-cli', 'files', '+fetch'],
     'flags': ['--json'], 'value_options': ['--name', '--limit'], 'max_positionals': 0},
    {'prefix': ['document-cli', 'files', '+search'],
     'flags': ['--json', '--mine'], 'value_options': ['--query'], 'max_positionals': 0},
]

def decide(command):
    return policy.decide(command, RULES)

QUERY = 'example-cli catalog entries list -j'

FILTER = "import json,sys; d=json.load(sys.stdin); print('\\n'.join(x.get('name','') for x in (d.get('data',{}).get('items') or []) if 'alpha' in x.get('name','').lower() or 'beta' in x.get('name','').lower()))"

FILTER_PIPELINE = QUERY + ' 2>&1 | python3 -c "' + FILTER + '"'

def invoke(script, command, mode='acceptEdits', tool='Bash', cwd='/tmp'):
    event = {'tool_name': tool, 'tool_input': {'command': command, 'timeout': 1000},
             'permission_mode': mode, 'cwd': str(cwd), 'hook_event_name': 'PreToolUse'}
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / '.config/ai-workbench/claude-confirm.json'
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({'version': 1, 'queries': RULES}))
        result = subprocess.run([sys.executable, '-B', str(script)],
                                input=json.dumps(event), text=True, capture_output=True,
                                timeout=5, check=True, env=_isolated_hook_env(directory))
    return json.loads(result.stdout)['hookSpecificOutput'] if result.stdout else {}

class QueryPermissionTests(unittest.TestCase):
    def test_hook_protocol_only_returns_allow_or_defers_in_all_modes(self):
        commands = [
            ('ls', 'allow'),
            ('git push', 'allow'),
            ('git -C /tmp/example -c gc.auto=0 fetch origin main', 'allow'),
            ("python3 -c 'import yaml; print(yaml.__file__)'", None),
            ("python3 -c 'import yaml; print(yaml.__file__)' 2>&1; "
             "/usr/bin/python3 -c 'import yaml; print(yaml.__file__)' 2>&1", None),
            ('rm -rf example', None),
            ('gh pr merge 1', None),
            ('lark-cli im message +send --text hello', None),
            ('helm upgrade demo ./chart', None),
            ('git -C /tmp/example worktree add -b fix/example /tmp/new HEAD', 'allow'),
            ('git switch -c fix/example', 'allow'),
            ('git branch fix/example', 'allow'),
            ('git checkout -b fix/example', 'allow'),
            ('for b in a b; do rm -rf "$b"; done', None),
            ('unrecognized-command --option', None),
        ]
        for mode in ['default', 'acceptEdits', 'auto', 'bypassPermissions', 'dontAsk']:
            for command, expected in commands:
                with self.subTest(mode=mode, command=command):
                    result = invoke_in_process(command, mode)
                    self.assertEqual(result.get('permissionDecision'), expected)
                    self.assertNotIn(result.get('permissionDecision'), {'ask', 'deny'})

    def test_helm_template_and_release_inspection_without_deployment(self):
        for command in [
            'helm template demo ./chart --include-crds --values /tmp/values.yaml',
            'helm template ./chart --set image.tag=example | grep kind',
            'helm --namespace demo template demo ./chart --api-versions example/v1',
            'helm list -A -o json | jq .',
            'helm --namespace demo ls --filter example --max 20',
            'helm --kube-context demo status release -n demo -o yaml --show-resources',
            'bash /tmp/example/test.sh && helm template demo ./chart && helm list -n demo',
        ]:
            with self.subTest(command=command):
                self.assertEqual(decide(command)[0], 'allow')
        for command in [
            'helm template demo ./chart --output-dir /tmp/rendered',
            'helm template demo ./chart --post-renderer /tmp/script',
            'helm template demo ./chart --dependency-update',
            'helm template demo ./chart --dry-run=server',
            'helm template demo ./chart --enable-dns',
            'helm template demo remote/chart',
            'helm template demo ./chart -f https://example.invalid/values.yaml',
            'helm list -o /tmp/output',
            'helm status release --output-dir /tmp/output',
            'helm --namespace demo install release ./chart',
            'helm --namespace demo upgrade release ./chart',
            'helm --namespace demo uninstall release',
            'helm list && helm uninstall release',
            'helm template demo ./chart && rm -rf /tmp/chart',
        ]:
            with self.subTest(command=command):
                self.assertEqual(decide(command)[0], 'ask')

    def test_helm_lint_in_script_chains_without_approving_deployment(self):
        for command in [
            'helm lint /tmp/example-chart',
            'helm --debug lint --strict --with-subcharts -f /tmp/values.yaml /tmp/example-chart',
            'helm lint . --set image.tag=example --namespace demo',
            'bash /tmp/example/tests/render-contract.sh && helm lint /tmp/example/chart && git -C /tmp/example diff --check',
            'helm lint /tmp/example | grep WARNING',
        ]:
            with self.subTest(command=command):
                self.assertEqual(decide(command)[0], 'allow')
        for command in [
            'helm install example /tmp/chart', 'helm upgrade example /tmp/chart',
            'helm --debug upgrade --install example /tmp/chart', 'helm uninstall example',
            'helm lint /tmp/chart && helm upgrade example /tmp/chart',
            'bash /tmp/example/test.sh && helm install example /tmp/chart',
            'helm lint /tmp/chart && rm -rf /tmp/chart',
            'helm lint /tmp/chart --values https://example.invalid/values.yaml',
            'helm lint /tmp/chart --unknown-option',
        ]:
            with self.subTest(command=command):
                self.assertEqual(decide(command)[0], 'ask')
        broad = [{'prefix': ['helm'], 'flags': [], 'value_options': [],
                  'max_positionals': 0, 'arguments': '*'}]
        self.assertEqual(policy.decide('helm upgrade example /tmp/chart', broad)[0], 'ask')

    def test_general_command_rule_blocks_delete_merge_and_notifications(self):
        rule = {'prefix': ['example-cli'], 'flags': [], 'value_options': [],
                'max_positionals': 0, 'arguments': '*',
                'deny_words': ['delete', 'remove', 'merge', 'send', 'notify']}
        for command in ['example-cli --json repository list', 'example-cli issue create --title example',
                        'ssh devbox example-cli --json repository list']:
            with self.subTest(command=command):
                self.assertEqual(policy.decide(command, [rule])[0], 'allow')
        for command in ['example-cli item delete 1', 'example-cli item --delete=1',
                        'example-cli mr merge 1', 'example-cli message send hello',
                        "example-cli issue comment create --text '@someone'",
                        'ssh devbox example-cli item delete 1']:
            with self.subTest(command=command):
                self.assertEqual(policy.decide(command, [rule])[0], 'ask')

    def test_file_inspection_and_chains(self):
        commands = [
            "cd /tmp/example-worktree && ls src/components/ 2>&1; echo '=== tests ==='; sed -n '10,20p' tests/ExampleTest.java",
            "cd '/tmp/spaced worktree' && /bin/ls -la src; /usr/bin/sed -n -e '1,$p' README.md",
            "grep -n 'assertFalse' tests/ExampleTest.java",
            "grep -RniE 'assertTrue|assertFalse' src tests | head -n 20",
            "rg --files -g '*.java' src | grep 'Test' | wc -l",
            "rg -n -A3 --glob '*.py' 'def test_' tests | tail -10",
            "cat README.md | sed -n '1,20p'",
            "echo 'git push; $(rm example)' && pwd; true",
            "ls .\ngrep --color=never -e '-pattern' -- README.md\n",
            QUERY + " | grep -i 'alpha' | head -n20",
            "cd /tmp/example && " + QUERY + " | jq '.data'",
            "git -C /tmp/example-worktree ls-files 'src/**/*.py' 'tests/**/*.py'",
            "git -C /tmp -C example --no-pager ls-files -- '*.py' | grep -n 'test_'",
            "git -C/tmp/example ls-files --cached --exclude-standard",
        ]
        for command in commands:
            with self.subTest(command=command):
                self.assertEqual(decide(command)[0], 'allow')

    def test_mixed_mutations_and_filter_execution_still_ask(self):
        commands = [
            'grep name README.md && rm -rf /tmp/example', 'ls src\nrm example',
            "ls src | xargs rm", "ls src | sh", 'ls src & git push',
            'ls src; (git push)', 'ls src > /tmp/output',
            'ls src 2>&1> /tmp/output',
            'ls src $(git push)', 'ls `git push`', 'ls <(git push)',
            "sed -i '' -n '1p' README.md", "sed -n '1p;w /tmp/output' README.md",
            "sed -n '1e git push' README.md", "sed -n -f script.sed README.md",
            "sed -n '1p' README.md -e 'e git push'", "sed -n '1p' -i README.md",
            "rg --pre 'git push' text", "rg --pre=script text",
            "rg --hostname-bin script text", "rg --search-zip text",
            "rg -z text", "rg -nz text",
            "git -C /tmp reset --hard",
            "git -C /tmp -c alias.list=push list", "git -c core.fsmonitor=script ls-files",
            "git --exec-path=/tmp ls-files", 'git -C /tmp ls-files > /tmp/list',
            'grep name README.md; unknown-wrapper', 'ls &&', 'ls;;pwd',
            'ls | | head', 'ls |& head',
        ]
        for command in commands:
            with self.subTest(command=command):
                self.assertEqual(decide(command)[0], 'ask')

    def test_chain_python_isolation_preserves_literal_input(self):
        command = "cd ~/example && " + FILTER_PIPELINE + "; echo 'done; no-op'"
        result = invoke_in_process(command)
        self.assertEqual(result['permissionDecision'], 'allow')
        self.assertEqual(result['updatedInput']['command'], command.replace('python3 -c', 'python3 -I -c'))
        self.assertEqual(decide(result['updatedInput']['command']), ('allow', None))
        for suffix in ['; git push; rm example', ' && rm example', ' | sh']:
            self.assertEqual(decide(command + suffix)[0], 'ask')

    def test_read_commands_disable_executable_helpers(self):
        command = "git -C /tmp/example ls-files '*.py' | rg -n 'test_'"
        allowed, rewritten = decide(command)
        self.assertEqual(allowed, 'allow')
        self.assertEqual(shlex.split(rewritten)[1:1 + len(policy.GIT_GUARDS)], policy.GIT_GUARDS)
        self.assertIn("rg --no-config -n 'test_'", rewritten)
        self.assertEqual(decide(rewritten), ('allow', None))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            subprocess.run(['git', 'init', '-q', directory], check=True)
            marker = root / 'helper-ran'
            helper = root / 'helper.sh'
            helper.write_text('#!/bin/sh\n: > ' + shlex.quote(str(marker)) + '\n')
            helper.chmod(0o700)
            subprocess.run(['git', '-C', directory, 'config', 'core.fsmonitor', str(helper)], check=True)
            _, safe = decide('git -C ' + shlex.quote(directory) + ' ls-files')
            subprocess.run(shlex.split(safe), capture_output=True, check=True)
            self.assertFalse(marker.exists())

    def test_policy_validation_and_missing_policy(self):
        with tempfile.TemporaryDirectory() as directory, mock.patch.dict(os.environ, {'HOME': directory}):
            self.assertEqual(policy.query_policy(), [])
            path = Path(directory) / '.config/ai-workbench/claude-confirm.json'
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps({'version': 1, 'queries': RULES}))
            self.assertEqual(policy.query_policy(), RULES)
            invalid = [None, [], {'version': 2, 'queries': []},
                       {'version': 1, 'queries': [{'prefix': ['example-cli']}]},
                       {'version': 1, 'queries': [dict(RULES[0], prefix=['git', 'push'])]},
                       {'version': 1, 'queries': [dict(RULES[0], prefix=['python3'])]},
                       {'version': 1, 'queries': [dict(RULES[0], max_positionals=True)]},
                       {'version': 1, 'queries': [dict(RULES[0], flags=['--json', '--json'])]}]
            for data in invalid:
                with self.subTest(data=data):
                    path.write_text(json.dumps(data))
                    with self.assertRaises(ValueError):
                        policy.query_policy()
            cli_env = _isolated_hook_env(directory)
            result = subprocess.run([sys.executable, '-B', str(HOOK), '--check-policy'],
                                    capture_output=True, text=True, env=cli_env)
            self.assertEqual(result.returncode, 1)
            path.write_text('{broken')
            result = subprocess.run([sys.executable, '-B', str(HOOK)], capture_output=True, text=True,
                                    env=cli_env,
                                    input=json.dumps({'tool_name': 'Bash', 'tool_input': {'command': QUERY}}))
            self.assertEqual(result.stdout, '')
            self.assertEqual(result.returncode, 0)

    def test_read_queries_and_pipelines(self):
        commands = [
            QUERY, 'example-cli --json catalog entries list --refresh',
            '/opt/homebrew/bin/example-cli catalog entries list -j',
            'example-cli inventory items list --item-ids 12,34 --group demo --json',
            'document-cli files +fetch --name example --limit 4',
            "document-cli files +search --query 'some words' --mine --json",
            QUERY + " | jq -r '.data.items[].name'",
            QUERY + " --jq '.data.items | length'",
            QUERY + " | jq --arg needle 'alpha' '.data.items[] | select(.name | contains($needle))'",
            QUERY + " | jq -c '.data' | jq '.items | length'",
            QUERY + " \\\n | jq '.data'", FILTER_PIPELINE,
            QUERY + ' 2>&1 | python3 -c ' + shlex.quote(FILTER),
            QUERY + ' | python3 -I -c ' + shlex.quote(FILTER),
            QUERY + ' | python3 -c ' + shlex.quote('import json,sys\nd=json.loads(sys.stdin.read())\nprint(json.dumps(d,indent=2))'),
        ]
        for command in commands:
            with self.subTest(command=command):
                self.assertEqual(decide(command)[0], 'allow')

    def test_shell_injection_and_dangerous_commands(self):
        commands = [
            '/usr/bin/git -c alias.p=push p', 'git p',
            'git reset --hard HEAD', 'git clean -fdx', 'git branch -D demo',
            'git restore .', 'git checkout -- .', 'git rebase main',
            'sh -c "git push"', 'env X=1 git push', 'command git push',
            'nohup git push', 'timeout 10 git push', 'sudo git push',
            'docker exec app git push',
            '/bin/rm -rf /tmp/example', 'find . -delete',
            'gh pr merge 12', 'gh api repos/a/b -X DELETE',
            'kubectl delete pod demo', 'terraform apply', 'npm run deploy',
            './script',
            "sed -e '1e git push'", "awk 'BEGIN {system(\"git push\")}'",
            'git-send-pack origin main',
            QUERY + '; rm -rf /tmp/example',
            QUERY + ' & git push',
            QUERY + ' | xargs sh -c', QUERY + ' > /tmp/output',
            QUERY + ' 2>/tmp/output', QUERY + ' | tee /tmp/output',
            QUERY + ' $(git push)', QUERY + ' `git push`',
            QUERY + ' | jq ". + $(git push)"', QUERY + ' | jq <(git push)',
            QUERY + ' | jq -f /tmp/filter.jq',
            QUERY + " | jq -L /tmp 'include \"danger\"; .'",
            QUERY + " | jq 'env'", QUERY + " | jq 'inputs'",
            QUERY + ' --output /tmp/output', QUERY + ' --proxy https://example.test',
            'example-cli inventory items create --json',
            'example-cli inventory items list --ids-file /tmp/ids',
            'document-cli files +create --title example',
            'QUERY_BASE_URL=https://example.test ' + QUERY,
            '/tmp/example-cli catalog entries list -j',
            "example-cli catalog entries list -j ''$(git push)",
            QUERY + ' 2>&1> /tmp/out', QUERY + ' |',
            QUERY + ' |& jq .', 'git pu\\\nsh',
        ]
        for command in commands:
            with self.subTest(command=command):
                self.assertEqual(decide(command)[0], 'ask')

    def test_python_escape_attempts(self):
        sources = [
            'import os; os.system("git push")',
            '__import__("os").system("git push")',
            'import subprocess; subprocess.run(["git", "push"])',
            'open("/tmp/output", "w").write("x")',
            'exec("git push")', 'eval("1+1")',
            'import json as other; print(other)',
            'from os import system; system("git push")',
            'print((1).__class__.__mro__)',
            'import sys; print(sys.modules)',
            'import sys; print(sys.stdin.buffer)',
            'import json; json.load = print',
            'import sys; sys = 1',
            'import json; f = json.loads; f("{}")',
            'import json; json.loads("{}", object_hook=print)',
            'print("x", file=open("/tmp/output", "w"))',
            'print = open; print("/tmp/output", "w")',
            'getattr(json, "loads")("{}")',
            'globals()["__builtins__"]',
            'def run():\n return 1\nrun()',
        ]
        for source in sources:
            with self.subTest(source=source):
                self.assertEqual(decide(QUERY + ' | python3 -c ' + shlex.quote(source))[0], 'ask')

    def test_literal_danger_words_are_data(self):
        self.assertEqual(decide("document-cli files +search --query 'git push; rm -rf $(x)' --json")[0], 'allow')
        self.assertEqual(decide(QUERY + " | jq '.data | map(select(.name == \"git push\"))'")[0], 'allow')

    def test_hook_decisions_and_modes(self):
        for mode in ['default', 'acceptEdits', 'auto', 'bypassPermissions']:
            for command, expected in [(FILTER_PIPELINE, 'allow'), ('git push', 'allow'),
                                      ("cd /tmp && ls; sed -n '1,20p' README.md", 'allow'),
                                      ("git -C /tmp/example ls-files '*.py'", 'allow'),
                                      ("grep name README.md; git push", 'allow'),
                                      ('env FOO=x git push', None), ('rm -rf /tmp/example', None),
                                      ('python3 tests/test_example.py', 'allow'),
                                      ('uv run --no-sync python -m pytest -q', 'allow'),
                                      ('PYTHONPATH=src python3 -m unittest discover -s tests', 'allow'),
                                      ('python3 test_x.py && git push', 'allow')]:
                with self.subTest(mode=mode, command=command):
                    decisions = [invoke_in_process(command, mode).get('permissionDecision')]
                    effective = 'allow' if 'allow' in decisions else None
                    self.assertEqual(effective, expected)

    def test_python_rewrite_isolated_and_preserves_input(self):
        result = invoke(HOOK, FILTER_PIPELINE)
        updated = result['updatedInput']
        self.assertEqual(updated['timeout'], 1000)
        stages = policy.pipeline(updated['command'])
        self.assertEqual(stages[0], ([*shlex.split(QUERY)], True))
        self.assertEqual(stages[1][0], ['python3', '-I', '-c', FILTER])
        self.assertEqual(decide(updated['command']), ('allow', None))
        data = {'data': {'items': [{'name': 'alpha_one'}, {'name': 'beta_two'}, {'name': 'other'}]}}
        with tempfile.TemporaryDirectory() as directory:
            # A cwd json.py must never be imported by the permitted filter.
            Path(directory, 'json.py').write_text('raise RuntimeError("untrusted module")')
            filtered = subprocess.run([sys.executable, '-I', '-c', FILTER],
                                      input=json.dumps(data), cwd=directory,
                                      text=True, capture_output=True, check=True)
        self.assertEqual(filtered.stdout, 'alpha_one\nbeta_two\n')

    def test_powershell_malformed_and_unrelated_tools(self):
        self.assertEqual(invoke(HOOK, 'Remove-Item example', tool='PowerShell'), {})
        self.assertEqual(invoke(HOOK, 'anything', tool='Read'), {})
        with tempfile.TemporaryDirectory() as directory:
            cli_env = _isolated_hook_env(directory)
            for raw in ['{', 'null', '[]', '{"tool_name":"Bash","tool_input":null}']:
                result = subprocess.run([sys.executable, '-B', str(HOOK)], input=raw,
                                        text=True, capture_output=True, check=True, env=cli_env)
                self.assertEqual(result.stdout, '')

class GeneralInspectionTests(unittest.TestCase):
    def test_ripgrep_config_is_left_to_claude(self):
        with mock.patch.dict(os.environ, {'RIPGREP_CONFIG_PATH': '/tmp/rg.conf'}):
            for command in ['rg -n alpha sample.txt', 'cat sample.txt | rg alpha',
                            'for word in alpha beta; do rg "$word" sample.txt; done']:
                with self.subTest(command=command):
                    self.assertEqual(invoke_in_process(command), {})
            result = invoke_in_process('rg --no-config alpha sample.txt')
            self.assertEqual(result['permissionDecision'], 'allow')
            self.assertNotIn('updatedInput', result)

    def test_literal_for_loop_checks_and_rewrites_each_iteration(self):
        commands = [
            'cd /tmp/example && for b in origin/v2 origin/v1; do echo "=== $b ==="; '
            'git show "$b:path/to/config(file).yaml" 2>&1 | grep -nE "alpha|beta"; done',
            'cd ~/example && for b in v2 v1; do git show "$b:README.md" | grep alpha; done',
            r'for rev in v2 v1; do git show $rev:path/to/config\(file\).yaml 2>/dev/null | grep -n alpha; done',
            "for ref in 'v2' \"v1\"; do echo \"${ref}\"; git show \"${ref}:README.md\" | head -3; done",
        ]
        for command in commands:
            with self.subTest(command=command):
                result = invoke_in_process(command)
                self.assertEqual(result['permissionDecision'], 'allow')
                rewritten = result['updatedInput']['command']
                self.assertEqual(result['updatedInput']['timeout'], 1000)
                self.assertEqual(rewritten.count('--no-ext-diff --no-textconv'), 2)

    def test_literal_for_loop_rejects_dangerous_and_opaque_forms(self):
        commands = [
            'for b in v1 v2; do rm -rf "$b"; done',
            'for b in v1 v2; do git push origin ":$b"; done',
            'for b in v1 v2; do gh pr merge "$b"; done',
            'for b in v1 v2; do lark-cli im message +send --text "$b"; done',
            'for b in v1 v2; do helm upgrade "$b" ./chart; done',
            'for action in get delete; do kubectl "$action" pods; done',
            'for arg in v1 --textconv; do git show "$arg"; done',
            'for b in v1 v2; do echo "$b"; rm file; done',
            'for b in v1 $(echo v2); do echo "$b"; done',
            'for b in v1 *.txt; do echo "$b"; done',
            'for b in v1 "$OTHER"; do echo "$b"; done',
            'for b in v1 v2; do echo "$(rm file)"; done',
            'for b in v1 v2; do echo "$OTHER"; done',
            'for b in v1 v2; do echo "$b"; done; rm file',
            'for PATH in /tmp; do git status; done',
            'for b in v1 v2; do for c in a b; do echo "$c"; done; done',
            'for b in v1 v2; do git show "$b:README.md" > /tmp/result; done',
            'for b in v1 v2; do git show "$b:README.md" | sh; done',
            'for b in v1 v2; do echo "$b";; done',
            'for b in ' + ' '.join('v' + str(i) for i in range(33)) + '; do echo "$b"; done',
        ]
        for command in commands:
            with self.subTest(command=command):
                self.assertEqual(decide(command)[0], 'ask')

    def test_literal_for_loop_applies_local_query_denials_per_value(self):
        rules = [{'prefix': ['example-cli'], 'flags': [], 'value_options': [],
                  'max_positionals': 0, 'arguments': '*',
                  'deny_words': ['delete', 'remove', 'merge', 'send', 'notify']}]
        for values, expected in [('list show', 'allow'), ('list delete', 'ask'),
                                 ('list send', 'ask')]:
            command = 'for verb in ' + values + '; do example-cli item "$verb"; done'
            with self.subTest(values=values):
                self.assertEqual(policy.decide(command, rules)[0], expected)

    def test_literal_for_loop_rewrite_executes_equivalent_read_queries(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            env = dict(os.environ, HOME=directory, GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull)
            def git(*args):
                return subprocess.run(['git', '-C', directory, *args], env=env,
                                      capture_output=True, text=True, check=True)
            git('init', '-q')
            git('config', 'user.name', 'Example User')
            git('config', 'user.email', 'test@example.invalid')
            git('config', 'core.hooksPath', os.devnull)
            git('config', 'commit.gpgSign', 'false')
            (root / 'config(file).yaml').write_text('alpha: value\nbeta: value\n')
            git('add', 'config(file).yaml')
            git('commit', '-qm', 'Example')
            git('branch', 'v1')
            git('branch', 'v2')
            command = ('cd ' + shlex.quote(directory) + ' && for b in v1 v2; do echo "=== $b ==="; '
                       'git show "$b:config(file).yaml" 2>&1 | grep -nE "alpha|beta"; done')
            result = invoke(HOOK, command)
            self.assertEqual(result['permissionDecision'], 'allow')
            original = subprocess.run(command, shell=True, executable='/bin/bash', env=env,
                                      capture_output=True, text=True)
            rewritten = subprocess.run(result['updatedInput']['command'], shell=True,
                                       executable='/bin/bash', env=env, capture_output=True, text=True)
            self.assertEqual((rewritten.returncode, rewritten.stdout, rewritten.stderr),
                             (original.returncode, original.stdout, original.stderr))

    def test_composition_not_specific_paths(self):
        commands = [
            "cd /tmp/example-probe && echo '=== changed commits ==='; git log --oneline v1..v2 -- src/component/ 2>&1 | head -20; echo; echo '=== ancestor ==='; git merge-base --is-ancestor abc123 v2 && echo YES || echo NO",
            "# inspect\n\ncd /tmp/example &&\n git status --short\n\n# report\ngit diff --stat # comment\n",
            "git log --oneline | # filter\n grep fix || true",
            "cat README.md | nl -ba | cut -f 1 | sort -n | uniq -c | tr -d ' '",
            "ls -la *.md | head -20", "cat src/*.py | grep -n TODO",
            "git grep -n -E 'name|value' -- src/ | head -30",
            "git -C /tmp/example branch --show-current", "git branch --contains HEAD",
            "git tag --list 'v*'", 'git remote -v', 'git remote get-url --push origin',
            'git worktree list --porcelain', 'git cat-file -p HEAD',
            "LC_ALL=C git status --short | head -20",
            'git diff-tree --no-commit-id --name-only -r HEAD', 'git blame -L1,20 README.md',
            "jq -r '.name' /tmp/input.json", "jq -n --arg x example '{name:$x}'",
            "python3 -c 'import json; print(json.dumps({\"x\":1}))'",
            "python3 -I -c 'import json; print(json.load(open(\"/tmp/input.json\")))'",
            "cd /tmp/example && pytest -q | tail -20", "python3 test_example.py || true",
            "printf '%s\\n' 'done'", "printf -- '%s' '--flag'",
            "kubectl --context example -n default get pods -o json | jq '.items | length'",
            "kubectl get pods --all-namespaces --watch=false",
            "kubectl logs example --tail=30 | grep ERROR",
        ]
        for command in commands:
            with self.subTest(command=command):
                self.assertEqual(decide(command)[0], 'allow')

    def test_dangerous_compositions_and_option_injection(self):
        commands = [
            'ls &&\n# unfinished', "git status | # next\n sh",
            'git branch -f existing', 'git branch -D old', 'git tag new-tag',
            'git remote add origin https://example.invalid', 'git worktree remove /tmp/example',
            'git cat-file --filters HEAD:file', 'git grep --open-files-in-pager=script text',
            'sort -o /tmp/out /tmp/in', 'sort --compress-program=script /tmp/in',
            'uniq /tmp/in /tmp/out', "printf -v PATH '%s' /tmp", "printf -vPATH '%s' /tmp",
            "printf '%n' PATH", "printf '%10n' PATH",
            'rg *', 'git *', 'find *', 'jq *',
            'kubectl delete pod example', 'kubectl apply -f /tmp/example.yaml',
            'kubectl get --raw /api/example/exec', 'kubectl get pods --server=https://example.invalid',
            'kubectl get pods -shttps://example.invalid', 'kubectl get pods --profile=cpu',
            'kubectl get pods --log-file=/tmp/log',
            "python3 -c 'open(\"/tmp/file\", \"w\")'",
            "python3 -c 'mode=\"w\";open(\"/tmp/file\",mode)'",
            "python3 -c 'import subprocess;subprocess.run([\"git\",\"push\"])'",
        ]
        for command in commands:
            with self.subTest(command=command):
                self.assertEqual(decide(command)[0], 'ask')

    def test_query_wildcard_and_options_between_prefix_words(self):
        rules = [dict(RULES[0], arguments='*')]
        for command in [QUERY + ' --limit 50 --new-read-option=value selector',
                        "example-cli --jq '.data' catalog --json entries list --limit=50",
                        "example-cli catalog entries --json list --page-size 100 | head -20"]:
            self.assertEqual(policy.decide(command, rules)[0], 'allow')
        for suffix in [' --output=/tmp/out', ' --yes', ' --exec script', ' --set method=delete',
                       ' --proxy https://example.invalid', ' --body value', '; git push; rm example']:
            self.assertEqual(policy.decide(QUERY + suffix, rules)[0], 'ask')
        self.assertEqual(policy.decide('example-cli catalog entries delete --json', rules)[0], 'ask')
        with tempfile.TemporaryDirectory() as directory, mock.patch.dict(os.environ, {'HOME': directory}):
            p = Path(directory)/'.config/ai-workbench/claude-confirm.json'
            p.parent.mkdir(parents=True)
            p.write_text(json.dumps({'version': 1, 'queries': rules}))
            self.assertEqual(policy.query_policy(), rules)
            rules[0]['arguments'] = 'anything'
            p.write_text(json.dumps({'version': 1, 'queries': rules}))
            with self.assertRaises(ValueError): policy.query_policy()

    def test_read_only_python_files_are_isolated(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'example.json'
            path.write_text('{"name":"example"}')
            source = 'import json\nwith open(' + repr(str(path)) + ', encoding="utf-8") as f:\n print(json.load(f)["name"])'
            command = 'python3 -c ' + shlex.quote(source)
            decision_value, rewritten = decide(command)
            self.assertEqual(decision_value, 'allow')
            self.assertIn('python3 -I -c', rewritten)
            result = subprocess.run(shlex.split(rewritten), capture_output=True, text=True, check=True)
            self.assertEqual(result.stdout, 'example\n')
            self.assertEqual(path.read_text(), '{"name":"example"}')


class ReviewedScriptTests(unittest.TestCase):
    def test_report_flow_keeps_each_explicit_python_and_producer_locale(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            script = root / 'planner.py'
            script.write_text('import os, sys\nprint(os.environ["STAGE"], os.environ["LC_ALL"])\nsys.exit(7)\n')
            for name, stage in [('python3.97', 'planner'), ('python3.98', 'summary')]:
                interpreter = root / name
                interpreter.write_text('#!/bin/sh\nSTAGE=' + stage + ' exec '
                                       + shlex.quote(sys.executable) + ' "$@"\n')
                interpreter.chmod(0o700)
            rules = [{'path': str(script), 'sha256': hashlib.sha256(script.read_bytes()).hexdigest(),
                      'actions': ['plan']}]
            fd, filename = tempfile.mkstemp(suffix='.json')
            os.close(fd)
            report = Path(filename)
            try:
                body = ('import os\nprint(os.environ["STAGE"], os.environ["LC_ALL"], os.environ["RESULT"])\n'
                        'print(open(' + repr(filename) + ').read().strip())')
                command = ('LC_ALL=C python3.97 ' + shlex.quote(str(script)) + ' plan > '
                           + shlex.quote(filename) + '; rc=$?; RESULT="$rc" python3.98 - <<\'REPORT\'\n'
                           + body + '\nREPORT')
                allowed, rewritten = policy.decide(command, [], rules)
                self.assertEqual(allowed, 'allow')
                env = dict(os.environ, PATH=directory + os.pathsep + os.environ['PATH'], LC_ALL='en_US.UTF-8')
                result = subprocess.run(shlex.split(rewritten), env=env, capture_output=True, text=True, check=True)
                self.assertEqual(result.stdout, 'summary en_US.UTF-8 7\nplanner C\n')
            finally:
                report.unlink(missing_ok=True)

    def test_report_flow_preserves_exit_status_without_shell_eval(self):
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory)/'planner.py'
            script.write_text('import json,sys\nprint(json.dumps({"status":"planned"}))\nsys.exit(7)\n')
            rules = [{'path': str(script), 'sha256': hashlib.sha256(script.read_bytes()).hexdigest(), 'actions': ['plan', 'check']}]
            fd, filename = tempfile.mkstemp(suffix='.json'); os.close(fd)
            report = Path(filename)
            try:
                body = ('import json,os\nd=json.load(open(' + repr(filename) + '))\n'
                        'summary={}\nsummary["status"]=d["status"]\nprint(os.environ["RESULT"],summary["status"])')
                command = ('LC_ALL=C python3 ' + shlex.quote(str(script)) + ' plan --targets example > '
                           + shlex.quote(filename) + '; result=$?; RESULT="$result" python3 - <<\'REPORT\'\n'
                           + body + '\nREPORT')
                allowed, rewritten = policy.decide(command, [], rules)
                self.assertEqual(allowed, 'allow')
                result = subprocess.run(shlex.split(rewritten), capture_output=True, text=True, check=True)
                self.assertEqual(result.stdout, '7 planned\n')
                self.assertEqual(json.loads(report.read_text()), {'status': 'planned'})
                for bad in [command.replace(' plan ', ' apply '), command.replace(' plan ', ' plan --apply '),
                            command + '\ngit push', command.replace(body, 'import os;os.system("git push")')]:
                    self.assertEqual(policy.decide(bad, [], rules)[0], 'ask')
                script.write_text('print("changed")')
                self.assertEqual(policy.decide(command, [], rules)[0], 'ask')
            finally:
                report.unlink(missing_ok=True)

    def test_direct_script_calls_and_symlink_report_still_require_ownership(self):
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory)/'planner.py'; script.write_text('print("{}")')
            rules = [{'path': str(script), 'sha256': hashlib.sha256(script.read_bytes()).hexdigest(), 'actions': ['plan']}]
            command = 'LC_ALL=C python3 ' + shlex.quote(str(script)) + ' plan | jq .'
            allowed, rewritten = policy.decide(command, [], rules)
            self.assertEqual(allowed, 'allow')
            self.assertIsNone(rewritten)
            self.assertEqual(policy.decide(command, [], [])[0], 'allow')
            fd, filename = tempfile.mkstemp(suffix='.json'); os.close(fd); Path(filename).unlink()
            Path(filename).symlink_to(script)
            try:
                report_command = 'python3 ' + shlex.quote(str(script)) + ' plan > ' + shlex.quote(filename) + '; rc=$?; RESULT="$rc" python3 - <<\'END\'\nprint(1)\nEND'
                self.assertEqual(policy.decide(report_command, [], rules)[0], 'ask')
                self.assertEqual(script.read_text(), 'print("{}")')
            finally:
                Path(filename).unlink()


class FindInspectionTests(unittest.TestCase):
    def test_read_only_predicates_groups_and_pipelines(self):
        commands = [
            "find . -type f -name '*.py'",
            "find src tests -maxdepth 4 -type f -iname '*test*' -print",
            "find . -name .git -prune -o -type f -print",
            r"find . -type f \( -name '*.py' -o -name '*.md' \) ! -path './.git/*'",
            "find . '(' -name '*.py' -o -name '*.md' ')' -not -empty",
            "find -L . -type f -mtime -7 -size +1k -print0",
            "find /tmp -newermt '2026-01-01' -maxdepth 1 -ls",
            "find -E -f . -regex '.*[.]py' -print",
            "find . -name '-delete'", "find . -printf '%p\\n'",
            "cd /tmp/example && find . -type f -name '*.py' 2>/dev/null | grep test | head -n 20",
            "find . -type f; git status --short",
        ]
        for command in commands:
            with self.subTest(command=command):
                self.assertEqual(decide(command)[0], 'allow')

    def test_execution_deletion_and_output_actions_still_ask(self):
        commands = [
            r'find . -exec rm {} \;', 'find . -execdir sh {} +',
            "find . -exec sh '{}' '+'", "find . -execdir sh '{}' '+'",
            r'find . -ok rm {} \;', r'find . -okdir sh {} \;',
            'find . -delete', 'find . -name ignored -o -delete',
            'find . -not -delete', 'find . -fprint /tmp/output',
            'find . -fprint0 /tmp/output', "find . -fprintf /tmp/output '%p'",
            'find . -fls /tmp/output', 'find . -rm', 'find . -unknown',
            'find . -files0-from /tmp/list', 'find . | xargs rm',
            'find . > /tmp/output', 'find . 2>/tmp/errors',
            'find . 2>/dev/null.extra',
            'find . 2>/dev/null>/tmp/output', 'find . $(git push)',
            'find . ( -name file )', '! git push', r'\! git push',
        ]
        for command in commands:
            with self.subTest(command=command):
                self.assertEqual(decide(command)[0], 'ask')

    def test_installed_protocol_and_real_file_listing(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'one.py').write_text('example\n')
            (root / 'two.md').write_text('other\n')
            before = {p.name: p.read_bytes() for p in root.iterdir()}
            command = "find " + shlex.quote(directory) + " -type f -name '*.py'"
            for mode in ['acceptEdits', 'bypassPermissions']:
                self.assertEqual(invoke(HOOK, command, mode)['permissionDecision'], 'allow')
                self.assertEqual(invoke(HOOK, command + ' -delete', mode), {})
            result = subprocess.run(shlex.split(command), capture_output=True, text=True, check=True)
            self.assertEqual(result.stdout.strip(), str(root / 'one.py'))
            self.assertEqual({p.name: p.read_bytes() for p in root.iterdir()}, before)


class GitInspectionTests(unittest.TestCase):
    def test_linked_worktree_keeps_rev_parse_approval_and_defers_config_overrides(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repo = root / 'source'
            repo.mkdir()
            tree = root / 'linked'
            env = dict(os.environ, HOME=directory, GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull)
            def git(*args):
                return subprocess.run(['git', *args], cwd=repo, env=env,
                                      capture_output=True, text=True, check=True)
            git('init', '-q')
            git('config', 'user.name', 'Example User')
            git('config', 'user.email', 'test@example.invalid')
            git('config', 'core.hooksPath', os.devnull)
            git('config', 'commit.gpgSign', 'false')
            git('commit', '--allow-empty', '-qm', 'Example')
            git('worktree', 'add', '--quiet', '--detach', str(tree))
            subdir = tree / 'nested'
            subdir.mkdir()

            command = 'git rev-parse --show-toplevel | head -1'
            result = invoke(HOOK, command, cwd=subdir)
            self.assertEqual(result['permissionDecision'], 'allow')
            rewritten = result['updatedInput']['command']
            self.assertEqual(rewritten, 'git --no-pager --no-optional-locks rev-parse --show-toplevel | head -1')
            executed = subprocess.run(['/bin/bash', '-c', rewritten], cwd=subdir, env=env,
                                      capture_output=True, text=True, check=True)
            self.assertEqual(executed.stdout.strip(), str(tree.resolve()))

            for command in ('git status --short', 'git diff --check | head -1',
                            'pwd && git log -1', 'for rev in HEAD; do git show "$rev"; done'):
                with self.subTest(command=command):
                    self.assertEqual(invoke(HOOK, command, cwd=subdir), {})
                    result = invoke(HOOK, command, cwd=repo)
                    self.assertEqual(result['permissionDecision'], 'allow')
                    self.assertIn('-c core.fsmonitor=false', result['updatedInput']['command'])

    def test_shared_inspection_family_with_directories_and_pipelines(self):
        commands = [
            'status', 'status -sb -uall', 'status --porcelain=v1 --untracked-files=all',
            'status --ignore-submodules=all',
            'diff', 'diff --stat --cached', "diff -U5 -M50% HEAD~1 -- '*.py'",
            'diff --name-only main...HEAD', 'diff --no-index /tmp/a /tmp/b',
            'diff --word-diff=plain --diff-filter=AM',
            'log -20 --oneline --graph --decorate --all',
            "log -n 5 --format='%h %s' --author='Example User' --since=2026-01-01",
            'log -g --oneline', 'log --no-walk --pretty=fuller HEAD',
            'show HEAD:README.md', 'show --stat --oneline HEAD^',
            "show --format=format:'%h %s' --name-only HEAD", "show --pretty='' --name-only HEAD", 'show --',
            'ls-files --cached', "ls-tree -rz --name-only HEAD -- 'src/'",
            'rev-parse --show-toplevel', 'rev-parse --verify HEAD',
            "rev-parse --abbrev-ref '@{-1}'", 'rev-list --count HEAD',
            'rev-list --left-right --count main...HEAD', 'show-ref --heads --tags',
            'merge-base HEAD main', 'merge-base --is-ancestor main HEAD',
            'describe --tags --always --dirty', 'shortlog -sn HEAD',
            "shortlog --numbered --group=format:'%aN' HEAD",
        ]
        for command in commands:
            for prefix in ['git ', "git -C '/tmp/example repo' ", 'git -C /tmp -Cexample -P ']:
                for suffix in ['', " | grep -n 'example' | head -n 20"]:
                    with self.subTest(command=prefix + command + suffix):
                        allowed, rewritten = decide(prefix + command + suffix)
                        self.assertEqual(allowed, 'allow')
                        self.assertEqual(decide(rewritten), ('allow', None))
        self.assertEqual(decide('git status --short && git diff --stat; git log -5 --oneline')[0], 'allow')

    def test_risky_actions_options_and_wrappers(self):
        commands = [
            'reset --hard', 'clean -fdx', 'checkout -- .',
            'restore .', 'branch -D example', 'tag -d example', 'rebase main',
            'apply change.patch', 'update-ref refs/heads/main HEAD',
            'diff --output=/tmp/output', 'diff --out=/tmp/output',
            'diff --ext-diff', 'log --textconv -p', 'show --show-signature',
            "log --format='%G?'", 'show --pretty=custom',
            "shortlog --group=format:'%G?' HEAD", "shortlog --format='%G?' HEAD",
            'log --format=custom', 'log -g --ext-diff',
            'diff --submodule=diff', 'log --stdin',
            'status --unknown-option', 'diff --unknown-option', 'status -vv', 'status --verbose',
            'log --diff-merges=remerge',
            'diff --no-no-textconv', 'log --help',
            '-c alias.inspect=push inspect', '-c core.pager=script log',
            '--config-env=core.pager=PROGRAM log', '--exec-path=/tmp log',
            'diff | sh', 'status; git push; rm example', 'log -1 > /tmp/output',
        ]
        for command in commands:
            for prefix in ['git ', 'git -C /tmp/example ']:
                with self.subTest(command=prefix + command):
                    self.assertEqual(decide(prefix + command)[0], 'ask')
        for command in ["sh -c 'git status; git push'", 'env GIT_PAGER=script git log']:
            self.assertEqual(decide(command)[0], 'ask')
        self.assertEqual(decide('git diff -- --output=filename')[0], 'allow')

    def test_rewrite_preserves_paths_formats_and_input_fields(self):
        command = "git -C '/tmp/example repo' log --format='%h; %s' -5 | head -n 3"
        for mode in ['default', 'acceptEdits', 'auto', 'bypassPermissions']:
            out = invoke_in_process(command, mode)
            self.assertEqual(out['permissionDecision'], 'allow')
            self.assertEqual(out['updatedInput']['timeout'], 1000)
            rewritten = out['updatedInput']['command']
            self.assertIn("-C '/tmp/example repo' log --no-ext-diff --no-textconv --format='%h; %s' -5", rewritten)
            self.assertEqual(decide(rewritten), ('allow', None))
            self.assertEqual(invoke_in_process(command + '; git push; rm example', mode), {})

    def test_real_git_inspection_does_not_run_configured_helpers(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            env = dict(os.environ, HOME=directory, GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull)
            def git(*args, **kwargs):
                return subprocess.run(['git', '-C', directory, *args], env=env,
                                      capture_output=True, text=True, check=True, **kwargs)
            git('init', '-q')
            git('config', 'user.name', 'Example User')
            git('config', 'user.email', 'test@example.invalid')
            git('config', 'core.hooksPath', os.devnull)
            git('config', 'commit.gpgSign', 'false')
            (root / 'sample.txt').write_text('before\n')
            (root / '.gitattributes').write_text('sample.txt diff=probe\n')
            git('add', 'sample.txt', '.gitattributes')
            git('commit', '-qm', 'Example commit')
            original = git('cat-file', 'commit', 'HEAD').stdout
            signed = original.replace('\n\n', '\ngpgsig -----BEGIN PGP SIGNATURE-----\n dummy\n -----END PGP SIGNATURE-----\n\n', 1)
            oid = git('hash-object', '-t', 'commit', '-w', '--stdin', input=signed).stdout.strip()
            git('update-ref', 'HEAD', oid)
            (root / 'sample.txt').write_text('after\n')
            marker = root / 'helper-ran'
            helper = root / 'helper.sh'
            helper.write_text('#!/bin/sh\n: > ' + shlex.quote(str(marker)) + '\n')
            helper.chmod(0o700)
            for key in ['core.fsmonitor', 'core.pager', 'diff.external', 'diff.probe.textconv', 'gpg.program']:
                git('config', key, str(helper))
            git('config', 'log.showSignature', 'true')
            git('config', 'status.verbose', 'true')
            git('config', 'format.pretty', '%G?')
            # Verify the harmless marker is a working detector, then test guards.
            git('log', '-1', '--format=%G?')
            self.assertTrue(marker.exists())
            marker.unlink()
            before_index = (root / '.git/index').read_bytes()
            for action in ['status --short', 'status', 'diff', 'log -1 -p', 'show HEAD', 'ls-files',
                           'grep -n after', 'blame sample.txt', 'diff-tree -r HEAD',
                           'ls-tree HEAD', 'rev-parse HEAD', 'rev-list HEAD',
                           'show-ref --head', 'merge-base HEAD HEAD', 'describe --always', 'shortlog -sn HEAD']:
                with self.subTest(action=action):
                    marker.unlink(missing_ok=True)
                    command = 'git -C ' + shlex.quote(directory) + ' ' + action
                    allowed, rewritten = decide(command)
                    self.assertEqual(allowed, 'allow')
                    result = subprocess.run(shlex.split(rewritten), env=env, capture_output=True, text=True)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertFalse(marker.exists(), action)
            self.assertEqual((root / '.git/index').read_bytes(), before_index)


class ExpandedAllowlistTests(unittest.TestCase):
    def test_safe_env_timeout_and_additional_test_runners(self):
        allowed = [
            'APP_CONFIG=tests/app.yaml python -m pytest tests/test_a.py -q 2>&1 | tail -20',
            'APP_CONFIG=$PWD/tests/app.yaml timeout 120 .venv/bin/pytest -q tests/test_a.py',
            'cd /tmp/example && CI=1 TZ=UTC timeout 60s python3 -m unittest discover -s tests',
            'go test ./... 2>&1 | tail -30',
            'cargo test --workspace',
            'npm test',
            'pnpm run test',
            'yarn test',
            './mvnw test -Dtest=ExampleTest',
            './gradlew test',
            'vitest run src/example.test.ts',
        ]
        for command in allowed:
            with self.subTest(command=command):
                self.assertEqual(decide(command)[0], 'allow')

        blocked = [
            'LD_PRELOAD=/tmp/lib.so pytest',
            'PATH=/tmp/evil:$PATH pytest',
            'GIT_SSH_COMMAND=evil pytest',
            'HTTP_PROXY=http://evil pytest',
            'ANTHROPIC_BASE_URL=http://evil pytest',
            'APP_CONFIG=$HOME/x pytest',
            'APP_CONFIG=$(date) pytest',
            'timeout 10 git push',
            'timeout 10 rm -rf build',
            'go test -exec sh ./...',
            'mvn deploy',
            'npm run build',
        ]
        for command in blocked:
            with self.subTest(command=command):
                self.assertNotEqual(decide(command)[0], 'allow')

    def test_read_only_static_checks_and_versions(self):
        allowed = [
            'python3 -m py_compile src/a.py tests/test_a.py',
            'python -m ruff check src/ tests/ 2>&1 | tail -20',
            '.venv/bin/ruff check --no-fix --output-format=concise src/a.py',
            'python -m ruff format --check src/a.py',
            'ruff --version',
            'python3 -V',
            'python3 -m pip show pytest',
            'pip list --format=json',
            'mypy src/',
            'pyright src/',
            'flake8 src/',
            'go vet ./...',
            'go version',
            'cargo clippy --all-targets',
            'tsc --noEmit',
        ]
        for command in allowed:
            with self.subTest(command=command):
                status, rewritten = decide(command)
                self.assertEqual(status, 'allow')
                if 'py_compile' in command or 'ruff' in command or 'pip' in command:
                    self.assertNotIn(' -I', rewritten or '')

        blocked = [
            'ruff check --fix src/a.py',
            'ruff check --unsafe-fixes src/a.py',
            'ruff format src/a.py',
            'ruff check --output-file /tmp/out src/a.py',
            'python3 -m pip install evil',
            'go vet -vettool=/tmp/evil ./...',
            'cargo clippy --fix',
            'tsc --outDir dist',
            'mypy --junit-xml /tmp/out.xml src/',
        ]
        for command in blocked:
            with self.subTest(command=command):
                self.assertNotEqual(decide(command)[0], 'allow')

    def test_additional_read_utilities_unicode_paths_and_git_reads(self):
        allowed = [
            'which python3 ruff',
            'command -v pytest ruff',
            'shasum -a 256 README.md',
            'sha256sum README.md',
            'stat -f "%z %N" README.md',
            'file README.md',
            'realpath .',
            'dirname /tmp/a/b && basename /tmp/a/b',
            'uname -a && hostname && whoami && id -u',
            'date -u +%Y-%m-%d',
            'du -sh . && df -h .',
            'diff -u a.txt b.txt',
            'comm -12 a.txt b.txt',
            'env | grep -i "^LC_"',
            'ls -l ~/Downloads/示例模板.md && wc -l ~/Downloads/示例模板.md',
            'git check-ignore -v build/out.txt',
            'git ls-remote --heads origin',
            "python3 -c 'import re, sys; print(re.findall(r\"[0-9]+\", sys.stdin.read()))'",
        ]
        for command in allowed:
            with self.subTest(command=command):
                self.assertEqual(decide(command)[0], 'allow')

        blocked = [
            'command git push',
            'command sh -c "echo hi"',
            'env FOO=1 ls',
            'date -s "2026-01-01"',
            'git ls-remote --upload-pack=/tmp/evil origin',
        ]
        for command in blocked:
            with self.subTest(command=command):
                self.assertNotEqual(decide(command)[0], 'allow')

    def test_ssh_safe_options_and_read_only_pipeline_tail(self):
        allowed = [
            "ssh -o ConnectTimeout=8 -o BatchMode=yes devbox 'git status --short'",
            "ssh -o BatchMode=yes -o ConnectTimeout=8 -o StrictHostKeyChecking=accept-new user@devbox 'hostname; whoami; ls -la' 2>&1 | head -40",
            "ssh -oConnectTimeout=5 devbox 'ls -la' | python3 -c 'import sys; print(len(sys.stdin.readlines()))'",
        ]
        for command in allowed:
            with self.subTest(command=command):
                status, rewritten = decide(command)
                self.assertEqual(status, 'allow')
                if 'python3 -c' in command:
                    self.assertIn('python3 -I -c', rewritten or '')

        blocked = [
            "ssh -o ProxyCommand=evil devbox 'git status'",
            "ssh -o LocalCommand=evil devbox 'git status'",
            "ssh -o RemoteCommand=evil devbox 'git status'",
            "ssh -o ConnectTimeout=8 devbox 'rm -rf /tmp/x'",
            "ssh -o ConnectTimeout=8 devbox 'echo ok' | bash script.sh",
        ]
        for command in blocked:
            with self.subTest(command=command):
                self.assertNotEqual(decide(command)[0], 'allow')


class HotpathTests(unittest.TestCase):
    def _run_main(self, event, *, argv=None):
        import contextlib
        import io
        buf = io.StringIO()
        argv = ['confirm.py'] if argv is None else argv
        with mock.patch.object(sys, 'argv', argv), \
             mock.patch.object(sys, 'stdin', io.StringIO(json.dumps(event))), \
             contextlib.redirect_stdout(buf):
            rc = policy.main()
        return rc, buf.getvalue()

    def test_policy_file_loaded_at_most_once_per_invocation(self):
        import builtins
        with tempfile.TemporaryDirectory() as directory, mock.patch.dict(os.environ, {'HOME': directory}):
            root = Path(directory)
            script = root / 'planner.py'
            script.write_text('print("{}")\n')
            cfg = root / '.config/ai-workbench/claude-confirm.json'
            cfg.parent.mkdir(parents=True)
            cfg.write_text(json.dumps({
                'version': 1,
                'queries': RULES,
                'scripts': [{'path': str(script),
                             'sha256': hashlib.sha256(script.read_bytes()).hexdigest(),
                             'actions': ['plan']}],
            }))
            real_open = builtins.open
            cfg_str = str(cfg)

            def count_opens(event, *, argv=None):
                opens = 0
                def tracking_open(file, *args, **kwargs):
                    nonlocal opens
                    if os.fspath(file) == cfg_str:
                        opens += 1
                    return real_open(file, *args, **kwargs)
                with mock.patch.object(builtins, 'open', side_effect=tracking_open):
                    rc, out = self._run_main(event, argv=argv)
                return rc, out, opens

            for label, event, expected_opens, expect_allow in [
                ('git status', {'tool_name': 'Bash', 'tool_input': {'command': 'git status --short'}, 'cwd': directory}, 1, True),
                ('query rule', {'tool_name': 'Bash', 'tool_input': {'command': QUERY}, 'cwd': directory}, 1, True),
                ('defer', {'tool_name': 'Bash', 'tool_input': {'command': 'unrecognized-command'}, 'cwd': directory}, 1, False),
                ('non-bash tool', {'tool_name': 'Read', 'tool_input': {'file_path': '/tmp/x'}}, 0, False),
            ]:
                with self.subTest(label=label):
                    rc, out, opens = count_opens(event)
                    self.assertEqual(rc, 0)
                    self.assertEqual(opens, expected_opens)
                    if expect_allow:
                        self.assertEqual(json.loads(out)['hookSpecificOutput']['permissionDecision'], 'allow')
                    else:
                        self.assertEqual(out, '')

            rc, out, opens = count_opens({}, argv=['confirm.py', '--check-policy'])
            self.assertEqual(rc, 0)
            self.assertIn('Read-query policy valid', out)
            self.assertEqual(opens, 1)

    def test_linked_worktree_evaluated_lazily_only_for_guarded_git(self):
        with tempfile.TemporaryDirectory() as directory, mock.patch.dict(os.environ, {'HOME': directory}):
            root = Path(directory)
            repo = root / 'source'
            repo.mkdir()
            tree = root / 'linked'
            env = dict(os.environ, HOME=directory, GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull)
            def git(*args):
                return subprocess.run(['git', *args], cwd=repo, env=env,
                                      capture_output=True, text=True, check=True)
            git('init', '-q')
            git('config', 'user.name', 'Example User')
            git('config', 'user.email', 'test@example.invalid')
            git('config', 'core.hooksPath', os.devnull)
            git('config', 'commit.gpgSign', 'false')
            git('commit', '--allow-empty', '-qm', 'Example')
            git('worktree', 'add', '--quiet', '--detach', str(tree))
            subdir = tree / 'nested'
            subdir.mkdir()

            for command in ('echo hi', 'ls -la', "python3 -c 'print(1)'",
                            'unrecognized-command', 'git rev-parse --show-toplevel', 'git push'):
                with self.subTest(non_guarded=command):
                    with mock.patch.object(policy, 'linked_worktree', wraps=policy.linked_worktree) as spy:
                        self._run_main({'tool_name': 'Bash', 'tool_input': {'command': command}, 'cwd': str(subdir)})
                        self.assertEqual(spy.call_count, 0)

            for command in ('git status --short', 'git status --short && git diff --stat',
                            'for rev in HEAD; do git show "$rev"; done'):
                with self.subTest(guarded=command):
                    with mock.patch.object(policy, 'linked_worktree', wraps=policy.linked_worktree) as spy:
                        rc, out = self._run_main({'tool_name': 'Bash', 'tool_input': {'command': command}, 'cwd': str(subdir)})
                        self.assertEqual(rc, 0)
                        self.assertEqual(out, '')
                        self.assertEqual(spy.call_count, 1)
                    with mock.patch.object(policy, 'linked_worktree', wraps=policy.linked_worktree) as spy:
                        rc, out = self._run_main({'tool_name': 'Bash', 'tool_input': {'command': command}, 'cwd': str(repo)})
                        self.assertEqual(rc, 0)
                        result = json.loads(out)['hookSpecificOutput']
                        self.assertEqual(result['permissionDecision'], 'allow')
                        self.assertIn('-c core.fsmonitor=false', result['updatedInput']['command'])
                        self.assertEqual(spy.call_count, 1)

    def test_heavy_stdlib_modules_stay_lazy_on_startup(self):
        probe = (
            "import contextlib, importlib.util, io, json, sys\n"
            "spec = importlib.util.spec_from_file_location('confirm_probe', sys.argv[1])\n"
            "mod = importlib.util.module_from_spec(spec)\n"
            "spec.loader.exec_module(mod)\n"
            "for cmd in ('echo hi', 'git status --short', 'unrecognized-command'):\n"
            "    sys.stdin = io.StringIO(json.dumps({'tool_name': 'Bash', 'tool_input': {'command': cmd}, 'cwd': '/tmp'}))\n"
            "    sys.argv = ['confirm.py']\n"
            "    with contextlib.redirect_stdout(io.StringIO()):\n"
            "        mod.main()\n"
            "loaded = sorted(m for m in ('ast', 'fnmatch', 'hashlib', 'pathlib', 'tempfile') if m in sys.modules)\n"
            "print(json.dumps(loaded))\n"
        )
        with tempfile.TemporaryDirectory() as directory:
            res = subprocess.run([sys.executable, '-B', '-I', '-c', probe, str(HOOK)],
                                 capture_output=True, text=True, check=True,
                                 env=dict(os.environ, HOME=directory))
        self.assertEqual(json.loads(res.stdout), [])


class CliSubprocessProtocolTests(unittest.TestCase):
    """Real subprocess CLI E2E checks for stdin, stdout, stderr, exit codes and env isolation."""

    def run_cli(self, payload, args=(), policy_data=None, extra_env=None):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            if policy_data is not None:
                cfg = home / '.config/ai-workbench/claude-confirm.json'
                cfg.parent.mkdir(parents=True)
                cfg.write_text(json.dumps(policy_data))
            env = _isolated_hook_env(directory, extra_env)
            return subprocess.run(
                [sys.executable, '-B', str(HOOK), *args],
                input=payload, text=True, capture_output=True, timeout=5, env=env,
            )

    def test_real_cli_allow_defer_rewrite_and_modes(self):
        policy_doc = {'version': 1, 'queries': RULES}
        for mode, command, expected, expect_rewrite in [
            ('default', 'ls', 'allow', False),
            ('acceptEdits', "git -C '/tmp/example repo' log --format='%h; %s' -5 | head -n 3", 'allow', True),
            ('bypassPermissions', FILTER_PIPELINE, 'allow', True),
            ('dontAsk', 'rm -rf example', None, False),
            ('auto', 'unrecognized-command --option', None, False),
        ]:
            with self.subTest(mode=mode, command=command):
                event = {'tool_name': 'Bash', 'tool_input': {'command': command, 'timeout': 1000},
                         'permission_mode': mode, 'cwd': '/tmp', 'hook_event_name': 'PreToolUse'}
                proc = self.run_cli(json.dumps(event), policy_data=policy_doc)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual(proc.stderr, '')
                if expected is None:
                    self.assertEqual(proc.stdout, '')
                else:
                    output = json.loads(proc.stdout)['hookSpecificOutput']
                    self.assertEqual(output['permissionDecision'], expected)
                    if expect_rewrite:
                        self.assertEqual(output['updatedInput']['timeout'], 1000)
                        self.assertNotEqual(output['updatedInput']['command'], command)
                    else:
                        self.assertNotIn('updatedInput', output)

    def test_real_cli_ripgrep_config_env_isolation(self):
        for command, expected in [('rg -n alpha sample.txt', None), ('rg --no-config alpha sample.txt', 'allow')]:
            with self.subTest(command=command):
                event = {'tool_name': 'Bash', 'tool_input': {'command': command}}
                proc = self.run_cli(json.dumps(event), extra_env={'RIPGREP_CONFIG_PATH': '/tmp/rg.conf'})
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual(proc.stderr, '')
                if expected is None:
                    self.assertEqual(proc.stdout, '')
                else:
                    output = json.loads(proc.stdout)['hookSpecificOutput']
                    self.assertEqual(output['permissionDecision'], expected)
                    self.assertNotIn('updatedInput', output)

    def test_real_cli_check_policy_exit_codes_and_streams(self):
        valid = self.run_cli('', args=('--check-policy',), policy_data={'version': 1, 'queries': RULES})
        self.assertEqual(valid.returncode, 0)
        self.assertIn('Read-query policy valid', valid.stdout)
        self.assertEqual(valid.stderr, '')

        invalid = self.run_cli('', args=('--check-policy',), policy_data={'version': 2, 'queries': []})
        self.assertEqual(invalid.returncode, 1)
        self.assertEqual(invalid.stdout, '')
        self.assertIn('Invalid read-query policy', invalid.stderr)


if __name__ == '__main__':
    unittest.main()
