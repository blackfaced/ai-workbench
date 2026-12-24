#!/usr/bin/env python3
"""Opt-in DSH NEXT discovery in the harness-only instruction file."""
import argparse
import contextlib
import json
import os
from pathlib import Path
import shlex
import sys

sys.dont_write_bytecode = True
import context_io as io


BINDING = Path(__file__).resolve().with_name('knowledge_binding.py')
MARK = 'setup-aiwb:dsh-knowledge'
BEGIN, END = (f'<!-- {MARK} {side} -->' for side in ('BEGIN', 'END'))


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def instructions():
    require(BINDING.is_file() and not BINDING.is_symlink(), 'binding CLI unavailable')
    command = shlex.join([sys.executable, '-BEs', str(BINDING)])
    require(not any(c in command for c in '\n\r`<>'), 'choose a Markdown-safe CLI path')
    return f"""{BEGIN}
Before each design, implementation or review decision in a trusted Git project, including after resume, compaction or a Session working directory change:
- From the actual task cwd run `{command} resolve`. Use that same CLI and cwd below. Discard previous project rules, draft destinations and permissions on scope changes. Respect native trust, denials and independent startup checks.
- For not_configured use only local public guidance. For ok verify project, checkout and approved sources. Follow returned capture_guidance only with draft access. Knowledge grants no execution rights.
- Run `discover --dimension DIM` for relevant PRODUCT, DESIGN or SECURITY decisions. Use each relevant index item for `read --source SOURCE --id ID --revision REV`. Read full exceptions and evidence. Verify safeguards against current code and run `check` with those flags plus `--entrypoint ENTRY --environment ENV --evidence JSON` from observations.
- Re-read changed revisions. Reuse only complete, reusable matches within scope. Project contracts outrank drafts and general advice. On missing, truncated, conflicting or inaccessible information report the specific unknown, check the affected path and continue independent work.
{END}
"""


def budget(text, shared, args):
    io.guard(shared, writable=False)
    if shared.exists():
        require(shared.is_file() and shared.stat().st_size <= args.max_source_bytes, 'check shared AGENTS.md')
    other = shared.read_bytes().decode() if shared.exists() else ''
    require(MARK not in other, 'duplicate or misplaced discovery in shared agents home')
    # Reserve space for the local baseline introduction and headings. Only a real
    # request can establish the effective Profile, framing and plugin activation.
    sizes = [len(s.encode()) for s in (text, other)]
    reserve = 1024 + len(str(shared).encode()) + len(str(args.home).encode())
    require(max(sizes) <= args.max_source_bytes and sum(sizes) + reserve <= args.max_bytes,
            'insufficient instruction budget, check both global files and Profile')


def manage(args):
    home = args.home
    target = home / 'AGENTS.md'
    shared = Path(os.getenv('DSH_AGENTS_HOME') or Path.home() / '.agents') / 'AGENTS.md'
    state = Path.home().resolve() / '.local/state/setup-aiwb/dsh-knowledge'
    receipt = state / (io.sha256_text(str(target)) + '.json')
    require(home.is_absolute() and home.is_dir() and '..' not in home.parts, 'select an existing absolute DSH_HOME')
    io.guard(home, writable=False)
    for path in (home, state):
        require(not any(p.name == '.git' or (p / '.git').exists() for p in (path, *path.parents)),
                'DSH home and setup state must be outside worktrees')
    other_homes = [shared.parent, Path.home(), Path.home() / '.agents', Path.home() / '.codex',
                   Path.home() / '.claude', Path(os.getenv('CODEX_HOME') or Path.home() / '.codex')]
    require(shared.is_absolute() and all(not io.write_claims_overlap(target, path.resolve() / 'AGENTS.md')
                                         for path in other_homes), 'select a dedicated DSH home')
    write = args.action in ('apply', 'restore')
    with io.locks([target]) if write else contextlib.nullcontext():
        digest = io.fingerprint(target, writable=write)
        require(not digest or target.stat().st_nlink == 1, 'shared instruction file')
        current = target.read_bytes().decode() if digest else ''
        prior = io.fingerprint(receipt, writable=write)
        result = dict(path=str(target), receipt=str(receipt), changed=False)
        if prior:
            saved = json.loads(receipt.read_bytes())
            require(isinstance(saved, dict) and saved.get('path') == str(target), 'invalid receipt')
            checksum = saved.pop('sha256', None)
            require(checksum == io.sha256_text(json.dumps(saved)), 'invalid receipt')
            block = saved['block']
            require(block.startswith(BEGIN + '\n') and block.endswith(END + '\n')
                    and current.count(MARK) == 2 and current.count(block) == 1, 'owned block changed or missing')
            result['backup'] = saved['backup']
            if args.action == 'restore':
                remaining = current.replace(block, '', 1)
                if remaining or saved['existed']:
                    io.atomic_write(target, remaining, expected=digest)
                else:
                    require(io.fingerprint(target) == digest, 'instruction file changed')
                    target.unlink()
                require(io.fingerprint(receipt) == prior, 'receipt changed')
                receipt.unlink()
                return dict(result, status='restored', changed=True)
            require(block == instructions(), 'restore previous block before changing the CLI')
        else:
            require(args.action != 'restore', 'no installation receipt')
            require(MARK not in current, 'unowned discovery marker')
            require(args.action != 'check', 'discovery missing')
            block = instructions()
            result['changed'] = True
        proposed = current if prior else block + current
        budget(proposed, shared, args)
        if args.action == 'plan':
            return dict(result, status='planned', block=block)
        if not prior:
            state.mkdir(mode=0o700, parents=True, exist_ok=True)
            backup = state / (io.sha256_text(current) + '.bak')
            if io.fingerprint(backup) is None:
                io.atomic_write(backup, current, expected=None, mode=0o600)
            require(io.fingerprint(backup) == io.sha256_text(current), 'backup mismatch')
            result['backup'] = str(backup)
            record = dict(path=str(target), backup=str(backup), existed=bool(digest), block=block)
            record['sha256'] = io.sha256_text(json.dumps(record))
            raw = json.dumps(record)
            io.atomic_write(receipt, raw, expected=None, mode=0o600)
            try:
                io.atomic_write(target, proposed, expected=digest)
            except Exception:
                if io.fingerprint(receipt) == io.sha256_text(raw):
                    receipt.unlink()
                raise
            require(target.read_bytes() == proposed.encode(), 'readback failed')
        return dict(result, status='configured')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', nargs='?', default='plan', choices=('plan', 'apply', 'check', 'restore'))
    parser.add_argument('--max-bytes', type=int, default=65536)
    parser.add_argument('--max-source-bytes', type=int, default=1048576)
    parser.set_defaults(home=Path(os.getenv('DSH_HOME') or Path.home() / '.dsh'))
    try:
        print(json.dumps(manage(parser.parse_args()), ensure_ascii=False))
    except (OSError, ValueError, RuntimeError, TypeError, KeyError, AttributeError) as error:
        print(json.dumps(dict(status='unverified', reason=str(error))))
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
