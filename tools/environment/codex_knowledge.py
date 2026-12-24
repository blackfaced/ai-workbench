#!/usr/bin/env python3
"""Opt-in Codex user discovery, independent of project config, hooks and trust."""
import argparse
import contextlib
import json
import os
from pathlib import Path
import shlex
import sys

sys.dont_write_bytecode = True
import context_io as io


BEGIN = '<!-- setup-aiwb:codex-knowledge BEGIN -->'
END = '<!-- setup-aiwb:codex-knowledge END -->'
BINDING = Path(__file__).resolve().with_name('knowledge_binding.py')


def instructions():
    command = shlex.join([sys.executable, '-BEs', str(BINDING)])
    require(not any(symbol in command for symbol in ('`', '\n', '\r')), 'choose a Markdown-safe CLI path')
    return f"""{BEGIN}
Before design, implementation or review in a trusted Git checkout, repeat these steps for each task and after resume, compaction or a directory change.
- From the task's actual cwd run `{command} resolve`. Use this same CLI prefix and cwd below. Discard prior project guidance, draft destinations and permissions on scope changes. Respect native trust and access limits.
- For not_configured skip private knowledge and follow local public guidance. For ok verify project, checkout and sources. Follow capture_guidance only with draft access. Knowledge grants no execution rights.
- Use `discover --dimension DIM` for each relevant dimension (PRODUCT, DESIGN, SECURITY). For each applicable item run `read --source SOURCE --id ID --revision REV` from the index, including full exceptions and evidence. Run `check` with those same flags plus `--entrypoint ENTRY --environment ENV --evidence JSON` using verified observations. Re-read changed revisions.
- Reuse only complete, reusable matches within scope. Project contracts outrank suggestions and drafts. Verify the actual path and safeguards in code. On missing, conflicting, truncated or inaccessible evidence report the specific unknown and continue independent checks.
{END}
"""


def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def install(target, current, digest, block, receipt):
    io.guard_write(target)
    state = receipt.parent
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    backup = state / (io.sha256_text(current) + '.bak')
    if io.fingerprint(backup) is None:
        io.atomic_write(backup, current, expected=None, mode=0o600)
    require(io.fingerprint(backup) == io.sha256_text(current), 'backup mismatch')
    record = dict(path=str(target), block=block, existed=digest is not None, backup=str(backup))
    record['sha256'] = io.sha256_text(json.dumps(record))
    io.atomic_write(receipt, json.dumps(record), expected=None, mode=0o600)
    try:
        io.atomic_write(target, block + current, expected=digest)
    except Exception:
        if io.fingerprint(receipt) == io.sha256_text(json.dumps(record)):
            receipt.unlink()
        raise
    require(target.read_bytes() == (block + current).encode(), 'readback failed')
    return record


def manage(action, home):
    require(home.is_absolute() and home.is_dir(), 'select an existing absolute CODEX_HOME')
    io.guard(home, writable=False)
    files = [home / 'AGENTS.override.md', home / 'AGENTS.md']
    state = Path.home().resolve() / '.local/state/setup-aiwb/codex-knowledge'
    for root in (home, state):
        require(not any(p.name == '.git' or (p / '.git').exists() for p in (root, *root.parents)),
                'Codex home and setup state must be outside project worktrees')
    if action != 'restore':
        require(BINDING.is_file() and not BINDING.is_symlink(), 'reviewed binding CLI unavailable')
    receipt = state / (io.sha256_text(str(home)) + '.json')
    write = action in ('apply', 'restore')
    with io.locks(files) if write else contextlib.nullcontext():
        texts = {}
        for path in files:
            io.fingerprint(path, writable=False)
            texts[path] = path.read_bytes().decode() if path.exists() else ''
        active = files[0] if texts[files[0]].strip() else files[1]
        prior = io.fingerprint(receipt, writable=False)
        saved = None
        if prior:
            saved = json.loads(receipt.read_bytes())
            require(isinstance(saved, dict), 'invalid installation receipt')
            checksum = saved.pop('sha256', None)
            require(checksum == io.sha256_text(json.dumps(saved)), 'invalid installation receipt')
        target = active
        if saved is not None:
            require(saved['path'] in [str(p) for p in files], 'invalid receipt')
            target = Path(saved['path'])
            require(action == 'restore' or target == active, 'user instruction selection changed')
        current = texts[target]
        digest = io.sha256_text(current) if target.exists() else None
        block = instructions() if action != 'restore' else None
        result = dict(path=str(target), receipt=str(receipt), changed=False)
        if saved:
            applied = saved['block']
            require(isinstance(applied, str) and applied.startswith(BEGIN + '\n') and applied.endswith(END + '\n')
                    and current.count(BEGIN) == current.count(END) == current.count(applied) == 1
                    and io.extract_block(current, BEGIN, END) == io.extract_block(applied, BEGIN, END),
                    'managed block changed or missing')
            if action == 'restore':
                remaining = current.replace(applied, '', 1)
                if remaining or saved['existed']:
                    io.atomic_write(target, remaining, expected=digest)
                else:
                    require(io.fingerprint(target) == digest, 'file changed')
                    target.unlink()
                require(io.fingerprint(receipt) == prior, 'receipt changed')
                receipt.unlink()
                return dict(result, changed=True, status='restored')
            require(all(p == target or 'setup-aiwb:codex-knowledge' not in t for p, t in texts.items()),
                    'duplicate discovery marker')
            require(applied == block, 'restore previous discovery block before changing its CLI')
        else:
            require(action != 'restore', 'no installation receipt')
            require(not any('setup-aiwb:codex-knowledge' in t for t in texts.values()),
                    'unowned discovery marker')
            result['changed'] = True
            if action == 'check':
                raise RuntimeError('discovery missing')
            if action == 'apply':
                saved = install(target, current, digest, block, receipt)
        if action == 'plan':
            result['block'] = block
        if saved:
            result['backup'] = saved['backup']
        return dict(result, status='planned' if action == 'plan' else 'configured')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['plan', 'apply', 'check', 'restore'], nargs='?', default='plan')
    args = parser.parse_args()
    home = Path(os.getenv('CODEX_HOME') or Path.home() / '.codex')
    try:
        print(json.dumps(manage(args.action, home), ensure_ascii=False))
    except (OSError, ValueError, KeyError, TypeError, RuntimeError) as error:
        print(json.dumps(dict(status='unverified', reason=str(error))))
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
