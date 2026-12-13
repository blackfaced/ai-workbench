#!/usr/bin/env python3
"""POSIX locks and optimistic atomic writes for the project-context renderer."""
import contextlib
import hashlib
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import unicodedata
import fcntl

GIT_CHECKOUT_ENV = {'GIT_DIR', 'GIT_COMMON_DIR', 'GIT_WORK_TREE', 'GIT_INDEX_FILE'}


def checkout_environment():
    return {key: value for key, value in os.environ.items() if key not in GIT_CHECKOUT_ENV}


def git_checkout(root, *args, **options):
    """Run a Git observation against the selected directory and its own index."""
    return subprocess.run(['git', '-C', str(root), *args], env=checkout_environment(), timeout=20, **options)


def guard(path, *, writable=True):
    """Refuse symlinks at every ancestor and foreign/non-regular targets."""
    p = Path(os.path.abspath(path))
    for q in [p] + list(p.parents):
        if q.is_symlink():
            raise RuntimeError('symlink refused: %s' % q)
        if q.exists():
            st = q.stat()
            if q == p and not (stat.S_ISREG(st.st_mode) or stat.S_ISDIR(st.st_mode)):
                raise RuntimeError('non-regular target refused: %s' % q)
            if q == p and st.st_uid != os.getuid():
                raise RuntimeError('foreign-owned target refused: %s' % q)
    if writable and p.exists() and (not os.access(p, os.W_OK) or not p.stat().st_mode & 0o222):
        raise RuntimeError('read-only target refused: %s' % p)
    return str(p)


def fingerprint(path, *, writable=True):
    guard(path, writable=writable)
    p = Path(path)
    if not p.exists():
        return None
    if not p.is_file():
        raise RuntimeError('target is not a regular file: %s' % path)
    return hashlib.sha256(p.read_bytes()).hexdigest()


def guard_write(path, *, directory=False):
    """Check the target and the directory that must allow create/replace."""
    path = guard(path)
    target = Path(path)
    if target.exists() and target.is_dir() != directory:
        raise RuntimeError('unexpected write target type: %s' % path)
    parent = target if directory and target.is_dir() else target.parent
    guard(parent)
    while not parent.exists():
        parent = parent.parent
    if (not parent.is_dir() or not parent.stat().st_mode & 0o222
            or not os.access(parent, os.W_OK | os.X_OK)):
        raise RuntimeError('target parent is not a writable directory: %s' % parent)
    return path


def case_sensitive_lookup(parent):
    while not parent.exists():
        parent = parent.parent
    try:
        with os.scandir(parent) as entries:
            sample = next((entry for entry in entries
                           if entry.name.isascii() and entry.name.swapcase() != entry.name), None)
            if sample is None:
                return False
            original = (parent / sample.name).lstat()
            try:
                alternate = (parent / sample.name.swapcase()).lstat()
            except FileNotFoundError:
                return os.path.samestat(original, (parent / sample.name).lstat())
            return not os.path.samestat(original, alternate)
    except OSError:
        return False


def names_may_alias(parent, left, right):
    left_nfc, right_nfc = (unicodedata.normalize('NFC', name) for name in (left, right))
    if unicodedata.normalize('NFC', left_nfc.casefold()) != unicodedata.normalize('NFC', right_nfc.casefold()):
        return False
    if any(path.is_symlink() for path in (*reversed(parent.parents), parent)):
        return True
    observations = []
    for name in (left, right):
        try:
            observations.append((parent / name).lstat())
        except FileNotFoundError:
            observations.append(None)
        except OSError:
            return True
    if any(observations):
        return all(observations) and os.path.samestat(*observations)
    if left_nfc == right_nfc:
        return True  # Fresh Unicode normalization variants have no portable read-only probe.
    return not case_sensitive_lookup(parent)


def write_claims_overlap(first, second):
    """Compare exact paths, aliases and ancestor slots without creating probes."""
    parent = Path(first.anchor)
    for left, right in zip(first.parts[1:], second.parts[1:]):
        if left != right and not names_may_alias(parent, left, right):
            return False
        parent = parent / left
    return True


@contextlib.contextmanager
def locks(paths):
    """Sorted per-resource flock keys serialize different projects sharing trust.

    Cooperating writers hold these locks through planning, writes and ledger flush.
    Ordinary editors do not flock; atomic_write additionally compares a digest.
    """
    root = Path.home().resolve() / '.local/state/setup-aiwb/project-context-locks'
    guard(root)
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    handles = []
    try:
        for p in sorted(set(os.path.realpath(p) for p in paths)):
            key = root / (hashlib.sha256(p.encode()).hexdigest() + '.lock')
            guard(key)
            fd = os.open(str(key), os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
            h = os.fdopen(fd, 'a+')
            handles.append(h)
            fcntl.flock(h, fcntl.LOCK_EX)
        yield
    finally:
        for h in reversed(handles):
            fcntl.flock(h, fcntl.LOCK_UN)
            h.close()


_UNSET = object()


def atomic_write(path, data, expected=_UNSET, *, mode=None):
    """Unique same-directory temp, fsync, guard + digest before replace.

    No portable filesystem API provides CAS against non-cooperating editors. The
    check narrows, but cannot eliminate, the final check/rename race; report it.
    """
    path = guard_write(path)
    old = fingerprint(path) if expected is _UNSET else expected
    parent = os.path.dirname(path)
    os.makedirs(parent, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix='.aiwb-context-', dir=parent)
    try:
        with os.fdopen(fd, 'wb') as h:
            if mode is not None:
                os.fchmod(h.fileno(), mode)
            elif os.path.isfile(path):
                os.fchmod(h.fileno(), stat.S_IMODE(os.stat(path).st_mode))
            h.write(data if isinstance(data, bytes) else data.encode('utf-8'))
            h.flush()
            os.fsync(h.fileno())
        guard(path)
        if fingerprint(path) != old:
            raise RuntimeError('target drifted between observation and write: %s' % path)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
