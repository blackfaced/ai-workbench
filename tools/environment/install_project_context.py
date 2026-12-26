#!/usr/bin/env python3
"""Pinned, verified local installs. No project, trust or hook changes."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile

import context_io
from context_release import (
    LAUNCHER_FORMAT, STARTUP_MODES, owned_path, read_installation, read_manifest,
    release_command, select_installation, valid_version, verify_activation, verify_payload,
)

FILES = (
    'project_context.py', 'context_io.py', 'context_declaration.py',
    'context_restore.py', 'botmux_context.py', 'cli_context.py', 'native_worktree.py',
    'install_project_context.py', 'skills_discovery.py', 'context_evidence.py',
    'context_startup.py', 'context_release.py',
    'knowledge_binding.py', 'execution_policy.py', 'project_knowledge.py', 'knowledge_drafts.py',
)
HERE = Path(__file__).resolve().parent


def digest(data):
    return hashlib.sha256(data).hexdigest()


def encode_ledger(ledger):
    return (json.dumps(ledger, indent=2) + '\n').encode()


def active_launch_text(base, python):
    dispatcher = (HERE / 'context_release.py').read_text()
    return ('#!' + python + '\n' + dispatcher + '\nlaunch(Path(' + repr(str(base)) + '))\n').encode()


def guard_destination(path):
    context_io.guard(path)
    parent = path.parent
    while not parent.exists():
        parent = parent.parent
    context_io.guard(parent)
    if not parent.is_dir() or not os.access(parent, os.X_OK):
        raise RuntimeError('destination parent is not accessible: ' + str(parent))


def probe_release(root, manifest):
    for name in sorted({'project_context.py', *STARTUP_MODES.values()} & set(manifest['files'])):
        subprocess.run([*release_command(root, manifest, name), '--help'],
                       stdout=subprocess.DEVNULL, check=True)


def probe_launcher(content):
    shebang = content.partition(b'\n')[0].decode()
    interpreter = shebang[2:]
    if (not shebang.startswith('#!') or not Path(interpreter).is_absolute()
            or any(char.isspace() for char in interpreter)):
        raise RuntimeError('stable entry requires an absolute Python shebang without spaces')
    compile_entry = 'import sys; compile(sys.stdin.buffer.read(), "<stable entry>", "exec"); print("ready")'
    probe = subprocess.run([interpreter, '-EB', '-c', compile_entry], input=content,
                           stdout=subprocess.PIPE, check=True)
    if probe.stdout != b'ready\n':
        raise RuntimeError('stable entry interpreter cannot run Python')


def probe_python(python):
    # Test the resolved runtime, not the interpreter running the installer.
    script = """import sys
if sys.version_info < (3, 9):
    sys.exit(1)
try:
    import tomllib as parser
except ImportError:
    import tomli as parser
print(parser.loads("ready = true")["ready"])
"""
    result = subprocess.run([python, '-EB', '-c', script], cwd=Path(python).parent, capture_output=True)
    if result.returncode or result.stdout != b'True\n':
        raise RuntimeError('Python 3.9+ with TOML parser required; use Python 3.11+ or install tomli')


def prepare_release(root, python, registered):
    # Interrupted preparation can leave an unpublished directory. Reuse it
    # only if it is complete and matches the immutable requested source.
    files = {name: digest((HERE / name).read_bytes()) for name in FILES}
    provenance = None
    wheel = HERE / 'wheel-source.json'
    if wheel.exists():
        source = json.loads(wheel.read_bytes())
        if source['version'] != root.name or source['context']['files'] != files:
            raise RuntimeError('wheel version or context payload mismatch')
        provenance = dict(source_commit=source['revision'], source_dirty=source['context']['dirty'])
    probe_python(python)
    if registered is not None or root.exists():
        manifest = registered if registered is not None else json.loads(read_manifest(root))
        verify_payload(root, manifest)
        if manifest['files'] != files or (provenance and any(
                manifest.get(key) != value for key, value in provenance.items())):
            raise RuntimeError('immutable version collision; choose new version')
        if registered is None and manifest['python'] != python:
            raise RuntimeError('unregistered release interpreter differs; choose new version')
        return manifest

    root.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix='.stage-', dir=root.parent))
    try:
        for name in files:
            shutil.copy2(HERE / name, stage / name)
        manifest = {'version': root.name, 'files': files, 'python': python,
                    'source_commit': None, 'source_dirty': None}
        if provenance:
            manifest.update(provenance)
        else:
            revision = context_io.git_checkout(HERE, 'rev-parse', 'HEAD', capture_output=True, text=True)
            if revision.returncode == 0:
                manifest['source_commit'] = revision.stdout.strip()
                status = context_io.git_checkout(HERE, 'status', '--porcelain', capture_output=True,
                                                 text=True, check=True)
                manifest['source_dirty'] = bool(status.stdout.strip())
        (stage / 'release.json').write_bytes(encode_ledger(manifest))
        verify_payload(stage, manifest, version=root.name)
        probe_release(stage, manifest)
        stage.rename(root)
        return manifest
    finally:
        if stage.exists():
            shutil.rmtree(stage)


def verify_entry(entry):
    if not os.access(entry, os.X_OK):
        raise RuntimeError('stable entry is not executable')
    subprocess.run([str(entry), '--help'], stdout=subprocess.DEVNULL, check=True)


def check_installation(base, entry, version):
    if not entry.exists():
        raise RuntimeError('stable entry is missing')
    ledger = read_installation(base, entry)
    root, manifest, sha = verify_activation(base, ledger)
    probe_python(manifest['python'])
    verify_entry(entry)
    if version is not None and root.name != version:
        raise RuntimeError('active release is %s; requested %s' % (root.name, version))
    modes = sorted(mode for mode, name in STARTUP_MODES.items() if name in manifest['files'])
    return {'version': root.name, 'root': str(root), 'entry': str(entry), 'verified': True,
            'source_commit': manifest.get('source_commit'), 'source_dirty': manifest.get('source_dirty'),
            'python': manifest['python'], 'previous': ledger.get('previous'), 'release_sha256': sha,
            'startup_modes': modes if ledger.get('launcher') == LAUNCHER_FORMAT else []}


def activate(base, state, entry, version, python, install):
    guard_destination(state)
    guard_destination(entry)
    if base.exists():
        owned_path(base, stat.S_ISDIR)
    if entry.exists():
        owned_path(entry, stat.S_ISREG)
    if state.exists():
        owned_path(state, stat.S_ISREG)
    entry_sha = context_io.fingerprint(entry)
    before = state.read_bytes() if state.exists() else None
    registered = json.loads(before) if before is not None else {'entry': str(entry), 'versions': {}, 'active': None}
    ledger = select_installation(registered, entry, entry_sha)
    stable = entry_sha is not None and ledger.get('launcher') == LAUNCHER_FORMAT
    if stable:
        if not os.access(entry, os.X_OK):
            raise RuntimeError('stable entry is not executable')
        installed_launcher = entry.read_bytes()
        if digest(installed_launcher) != entry_sha:
            raise RuntimeError('stable entry drifted before activation')
        probe_launcher(installed_launcher)
    if entry_sha is not None and not stable:
        verify_activation(base, ledger)

    root = base / version
    context_io.guard(root)
    manifest = ledger['versions'].get(version)
    if install:
        manifest = prepare_release(root, python, manifest)
        ledger['versions'][version] = manifest
    elif manifest is None:
        raise RuntimeError('cannot roll back: release not registered in installation ledger')
    elif version == ledger.get('active') and not ledger.get('previous'):
        raise RuntimeError('cannot roll back: no previous release')
    verify_payload(root, manifest)
    if not install or manifest['python'] != python:
        probe_python(manifest['python'])
    probe_release(root, manifest)

    launcher = None if stable else active_launch_text(base, manifest['python'])
    if launcher is not None:
        probe_launcher(launcher)
    active = ledger['active']
    previous = ledger.get('previous') if version == active else active
    if previous not in ledger['versions']:
        previous = None
    target = {'active': version, 'previous': previous, 'launcher': LAUNCHER_FORMAT,
              'entry_sha256': entry_sha if stable else digest(launcher)}
    wanted = {**ledger, **target}
    expected = digest(before) if before is not None else None
    if stable:
        # Ordinary changes switch only the release pointer. Keep the launcher
        # and a same-version installation byte-for-byte stable.
        if wanted != registered:
            context_io.atomic_write(state, encode_ledger(wanted), expected=expected)
    elif entry_sha is None:
        context_io.atomic_write(state, encode_ledger(wanted), expected=expected)
        context_io.atomic_write(entry, launcher, expected=None, mode=0o755)
    else:
        # A pinned legacy launcher stays executable until its replacement is
        # installed. Either digest identifies a complete release mid-switch.
        staged = encode_ledger({**ledger, 'pending_entry': target})
        context_io.atomic_write(state, staged, expected=expected)
        context_io.atomic_write(entry, launcher, expected=entry_sha, mode=0o755)
        context_io.atomic_write(state, encode_ledger(wanted), expected=digest(staged))
    return {'version': version, 'root': str(root), 'entry': str(entry),
            'action': 'install' if install else 'rollback'}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['install', 'check', 'rollback'])
    parser.add_argument('--root', default=str(Path.home() / '.local/share/setup-aiwb-tools/releases'))
    parser.add_argument('--entry', default=str(Path.home() / '.local/bin/setup-aiwb-context'))
    parser.add_argument('--version')
    parser.add_argument('--python', default=sys.executable)
    args = parser.parse_args(argv)
    if args.version is not None and not valid_version(args.version):
        parser.error('invalid version')
    if args.action != 'check' and args.version is None:
        parser.error('--version is required for install and rollback')
    base = Path(os.path.abspath(args.root))
    entry = Path(os.path.abspath(args.entry))
    state = base / 'installation.json'
    if entry in (base, state) or entry in base.parents or state in entry.parents:
        raise RuntimeError('entry collides with the release directory or ledger')
    if args.version and (entry == base / args.version or base / args.version in entry.parents):
        raise RuntimeError('entry collides with the selected release payload')
    # Reject symlink aliases before choosing a lock identity, then re-check
    # ownership and writability under the shared writer lock.
    context_io.guard(base)
    context_io.guard(entry)
    with context_io.locks([str(base), str(entry)]):
        if args.action == 'check':
            report = check_installation(base, entry, args.version)
        else:
            report = activate(base, state, entry, args.version, os.path.realpath(args.python),
                              args.action == 'install')
    print(json.dumps(report))
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (RuntimeError, OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        sys.stderr.write('installation refused: %s\n' % exc)
        sys.exit(1)
