"""Fresh isolated CLI input evidence. No Desktop, tools, model or task completion."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

from test_codex_knowledge import CodexFixture, binding, git
from context_evidence import match_prompt_input

TEAM = 'Existing team guidance'
PRIVATE = 'LOCAL_CONFIG_MARKER'
USER = 'USER_RULE_MARKER'
REQUEST = 'COMMAND_OVERRIDE_MARKER'
HOOK = 'UNAPPROVED_HOOK_MARKER'
TASK = 'Add a resource query and verify it.'


def probe(client, native):
    f = CodexFixture()
    try:
        f.setUp()
        return observe(f, client, native)
    finally:
        f.doCleanups()


def observe(f, client, native):
    def run(*args, cwd=f.repo):
        return subprocess.run([client, *args], cwd=cwd, timeout=45, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True)

    version = run('--version')
    if version.returncode:
        raise RuntimeError('cannot identify CLI')
    f.fixture.run_cli('apply', *f.fixture.team)
    clone = f.fixture.root / 'clone'
    git(f.repo, 'clone', '-q', f.repo, clone)
    git(f.repo, 'remote', 'add', 'origin', f.repo)
    # This local additive setting exists only at the root of a disposable fixture.
    (f.repo / '.codex').mkdir()
    (f.repo / '.codex/config.toml').write_text(f'developer_instructions="{PRIVATE}"\n')
    f.regular.write_text('x' * 262144 + USER)
    block = f.invoke('plan')['block'].strip()
    f.invoke('apply')
    (f.home / 'hooks.json').write_text(json.dumps({'hooks': {
        event: [{'hooks': [{'type': 'command', 'command': 'echo ' + HOOK}]}]
        for event in ('SessionStart', 'UserPromptSubmit')}}))
    config = f.home / 'config.toml'
    trust = ''.join(f'[projects."{root}"]\ntrust_level="trusted"\n' for root in (f.repo, clone))
    config.write_text(trust)
    checks = []

    def record(label, cwd, messages, code, *, team=True, local=False, user=True,
               request=False, discovery=True, native_creation=False):
        matched = match_prompt_input(messages, project_instructions=PRIVATE,
                                     rule_pin=REQUEST, team_guidance=block)
        content = json.dumps([m for m in messages if m.get('role') == 'user'])
        observed = dict(pointer=matched['team_guidance'], team=TEAM in content,
                        local=matched['project_instructions'], original=USER in content,
                        override=matched['rule_pin'], cwd=f'<cwd>{cwd}</cwd>' in content,
                        hook=HOOK in content, private=binding.PRIVATE in json.dumps(messages))
        expected = dict(pointer=discovery, team=team, local=local, original=user,
                        override=request, cwd=True, hook=False, private=False)
        scope = dict(status='skipped')
        if label != 'untrusted':
            scope = f.fixture.run_cli('resolve', cwd=cwd, audit=cwd == clone)
        if label == 'untrusted':
            binding_ok = scope['status'] == 'skipped'
        elif cwd == clone:
            binding_ok = scope['status'] == 'not_configured'
        else:
            binding_ok = scope['status'] == 'ok' and scope.get('project') == 'sample'
        passed = (observed == expected and binding_ok
                  and code == (1 if native_creation else 0))
        checks.append(dict(path=label, exit=code, observed=observed, expected=expected,
                           binding=scope['status'], passed=passed))

    def debug(label, cwd, *args, start=None, **expected):
        result = run(*args, 'debug', 'prompt-input', TASK, cwd=start or cwd)
        record(label, cwd, json.loads(result.stdout or '[]'), result.returncode, **expected)

    debug('root', f.repo, local=True)
    debug('subdir', f.repo / 'sub', local=True)
    debug('cd', f.repo, '-C', str(f.repo), start=clone, local=True)
    debug('manual-worktree', f.tree)
    debug('same-remote-clone', clone)
    debug('command-override', f.repo, '-c', f'developer_instructions="{REQUEST}"', request=True)
    debug('tiny-budget', f.repo, '-c', 'project_doc_max_bytes=2', local=True, team=False)
    config.write_text(trust.replace('="trusted"', '="untrusted"'))
    debug('untrusted', f.repo, team=False)
    config.write_text(trust)
    f.override.write_text('REPLACES_USER_INSTRUCTIONS')
    debug('shadowed', f.repo, discovery=False, user=False, local=True)
    f.invoke('check', 1)
    f.override.unlink()
    if native:
        # Invalid transport fails before network I/O. Only accept the expected local failure.
        config.write_text('''model = "fixture"
model_provider = "fixture"
[model_providers.fixture]
name = "offline"
base_url = "offline://fixture/v1"
wire_api = "responses"
request_max_retries = 0
stream_max_retries = 0
''' + trust)
        result = run('--no-daemon', '--worktree', 'exec', '--json', TASK)
        if 'builder error' not in result.stdout:
            raise RuntimeError('missing expected offline transport failure')
        logs = list((f.home / 'sessions').rglob('rollout-*.jsonl'))
        if len(logs) != 1:
            raise RuntimeError('expected one isolated rollout')
        rows = [json.loads(line) for line in logs[0].read_text().splitlines()]
        cwd = Path(next(r['payload']['cwd'] for r in rows if r['type'] == 'session_meta'))
        if cwd in (f.repo, clone, f.tree) or cwd.parent.parent != f.home / 'worktrees':
            raise RuntimeError('unexpected native checkout')
        messages = [r['payload'] for r in rows if r['type'] == 'response_item']
        record('native-worktree', cwd, messages, result.returncode, native_creation=True)
    return dict(version=version.stdout.strip(), checks=checks)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--codex', type=Path, required=True)
    parser.add_argument('--native-worktree', action='store_true')
    args = parser.parse_args()
    result = probe(args.codex.resolve(strict=True), args.native_worktree)
    print(json.dumps(result))
    sys.exit(0 if all(c['passed'] for c in result['checks']) else 1)
