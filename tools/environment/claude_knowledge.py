#!/usr/bin/env python3
"""Opt-in Claude user hooks. Only the setup commands manage settings."""
import argparse
import contextlib
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys

sys.dont_write_bytecode = True
import context_io as io
import env
import knowledge_binding as binding

SCRIPT = Path(__file__).resolve()
EVENTS = ('SessionStart', 'UserPromptSubmit', 'SessionEnd')
PREFIX = shlex.join([sys.executable, '-EsB', str(SCRIPT.with_name('knowledge_binding.py'))])
GROUP = dict(hooks=[dict(type='command', command=shlex.join(
    [sys.executable, '-EsB', str(SCRIPT), 'hook']), timeout=10)])
RESET = 'Discard earlier project knowledge and draft access. No active knowledge binding here.'
GAP = ('Project knowledge unavailable. Discard previous scope, report affected unknowns and '
       'verify the relevant code and tests. Continue independent checks.')


def state():
    return Path.home().resolve() / '.local/state/setup-aiwb/claude-knowledge'


def guidance(result):
    if result.get('status') == 'not_configured':
        return ''
    if result.get('status') != 'ok':
        return GAP if 'binding' in result else ''
    scope = json.dumps({key: result[key] for key in ('project', 'checkout', 'binding_revision')})
    message = (
        f'Project knowledge only for {scope}. Discard earlier scopes. In the actual cwd use {PREFIX}\n'
        'Before design, implementation or review decisions run discover. For each relevant item '
        'read --source S --id I --revision R using its current values. Require complete content '
        'including exceptions and evidence. Verify actual code and run check with the same selectors '
        'plus --entrypoint E --environment ENV --evidence JSON. Reuse only if reusable and in scope. '
        'Keep project contracts over drafts or generic advice. Report gaps, conflicts and truncation, '
        'verify affected code and reread changed revisions. Skip unrelated bodies. No execution grant.')
    capture = result.get('capture_guidance')
    if 'draft' in result['access'] and isinstance(capture, str) and capture:
        message += '\n' + capture
    return message


def resolve(cwd):
    result = {}
    try:
        return binding.run(argparse.Namespace(operation='resolve', cwd=cwd), result)
    except (OSError, RuntimeError, ValueError, binding.policy.Gap, subprocess.SubprocessError):
        return dict(result, status='inaccessible')


def context(event):
    """Keep only a digest to distinguish a scope change from another prompt."""
    name = event.get('hook_event_name')
    session = event.get('session_id')
    if name not in EVENTS or not isinstance(session, str) or not session:
        return ''
    directory = state() / 'sessions'
    path = directory / io.sha256_text(session)
    binding.policy.private(state())
    binding.policy.private(directory)
    binding.policy.private(path)
    old = io.fingerprint(path)
    if name == 'SessionEnd':
        if old:
            env.safe_unlink(path, expect_symlink=False)
        return ''
    cwd = Path(event['cwd'])
    if not cwd.is_absolute():
        return ''
    message = guidance(resolve(cwd))
    if not message:
        if old:
            env.safe_unlink(path, expect_symlink=False)
            return RESET
        # SessionEnd may already have cleared the digest while history survives.
        if name == 'SessionStart' and event.get('source') in ('resume', 'compact', 'fork'):
            return RESET
        return ''
    signature = io.sha256_text(message)
    if old == io.sha256_text(signature):
        return message if name == 'SessionStart' else ''
    state().mkdir(parents=True, exist_ok=True, mode=0o700)
    directory.mkdir(exist_ok=True, mode=0o700)
    io.atomic_write(path, signature, expected=old, mode=0o600)
    return message


def hook():
    try:
        event = json.load(sys.stdin)
        message = context(event)
        if message:
            print(json.dumps(dict(hookSpecificOutput=dict(
                hookEventName=event['hook_event_name'], additionalContext=message))))
    except (OSError, RuntimeError, KeyError, TypeError, AttributeError, ValueError, binding.policy.Gap):
        print('Project knowledge lookup failed. Verify affected code independently.', file=sys.stderr)
    return 0


def setup(action):
    home = Path.home().resolve()
    settings = home / '.claude/settings.json'
    if Path(os.environ.get('CLAUDE_CONFIG_DIR', settings.parent)) != settings.parent:
        raise ValueError('expected the default Claude configuration directory')
    backup = state() / 'registration.json'
    io.guard(settings, writable=False)
    binding.policy.private(state())
    binding.policy.private(backup)
    data, raw = env.read_claude_settings(settings)
    hooks = data.get('hooks', {})
    installed = backup.exists()
    original = {}
    if installed:
        record = json.loads(backup.read_bytes())
        if record.get('group') != GROUP or record.get('events') != list(EVENTS):
            raise ValueError('registration differs from this installation')
        original = json.loads(record['before']) if record['before'] is not None else {}
    for name in EVENTS:
        groups = hooks.get(name, [])
        if not isinstance(groups, list) or any(not isinstance(g, dict) for g in groups):
            raise ValueError(f'invalid {name} hooks')
        matches = [g for g in groups if SCRIPT.name in json.dumps(g)]
        if matches != ([GROUP] if installed else []):
            raise ValueError(f'unowned, changed or duplicate {name} registration')
    if action == 'restore' and installed:
        for name in EVENTS:
            hooks[name].remove(GROUP)
            if not hooks[name] and name not in original.get('hooks', {}):
                del hooks[name]
        if not hooks and 'hooks' not in original:
            del data['hooks']
        if not data and record['before'] is None:
            if env.read_claude_settings(settings)[1] != raw:
                raise ValueError('settings changed during restore')
            env.safe_unlink(settings, expect_symlink=False)
        elif data == original:
            io.atomic_write(settings, record['before'], expected=io.sha256_text(raw))
        else:
            env.write_claude_settings(settings, data, raw)
        env.safe_unlink(backup, expect_symlink=False)
        installed = False
    elif action == 'apply' and not installed:
        for name in EVENTS:
            data.setdefault('hooks', {}).setdefault(name, []).append(GROUP)
        backup.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        io.atomic_write(backup, json.dumps(dict(group=GROUP, events=EVENTS, before=raw)),
                        expected=None, mode=0o600)
        try:
            env.write_claude_settings(settings, data, raw)
        except (OSError, ValueError, RuntimeError):
            env.safe_unlink(backup, expect_symlink=False)
            raise
        installed = True
    print(json.dumps(dict(settings=str(settings), backup=str(backup), installed=installed,
                          events=EVENTS, group=GROUP)))
    return int(action == 'check' and (not installed or data.get('disableAllHooks', False)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['plan', 'apply', 'check', 'restore', 'hook'], nargs='?', default='plan')
    action = parser.parse_args().action
    if action == 'hook':
        return hook()
    try:
        with io.locks([state()]) if action in ('apply', 'restore') else contextlib.nullcontext():
            return setup(action)
    except (OSError, RuntimeError, ValueError, binding.policy.Gap, KeyError, TypeError, AttributeError) as exc:
        print(f'Cannot {action} Claude knowledge hooks: {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
