"""Resolve the private task binding and verify the package before running it."""
import hashlib
import json
import os
from pathlib import Path
import stat
import uuid


class BindingError(Exception):
    pass


def check(condition, code):
    if not condition:
        raise BindingError(code)


def canonical_id(value):
    check(type(value) is str and str(uuid.UUID(value)) == value, 'invalid_identity')
    return value


def private_binding(path):
    path = Path(path)
    check(path.is_absolute() and path.resolve() == path, 'invalid_binding')
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(path, flags), 'rb') as stream:
        info = os.fstat(stream.fileno())
        check(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()
              and not info.st_mode & 0o077, 'invalid_binding')
        raw = stream.read(32769)
    check(len(raw) <= 32768, 'invalid_binding')
    value = json.loads(raw)
    check(isinstance(value, dict), 'invalid_binding')
    return value


def checked_path(value, code):
    path = Path(value)
    check(path.is_absolute() and path.resolve(strict=True) == path, code)
    info = path.lstat()
    check(info.st_uid in (0, os.getuid()) and not info.st_mode & 0o022, code)
    return path


def file_digest(path, limit, code):
    check(path.is_file() and path.stat().st_size <= limit, code)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def package_digest(package):
    code = 'invalid_package_pin'
    check(package.is_dir(), code)
    inventory = []
    for entry in sorted(package.rglob('*')):
        checked_path(entry, code)
        if not entry.is_dir():
            inventory.append({'path': entry.relative_to(package).as_posix(),
                              'sha256': file_digest(entry, 8 * 1024 * 1024, code)})
    raw = json.dumps(inventory, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(raw.encode()).hexdigest()


def bound_reader(task, *, pin=None):
    binding = private_binding(task['binding'])
    check(type(binding.get('schema_version')) is int and binding['schema_version'] == 1
          and binding.get('task_id') == task['task_id'], 'binding_task_mismatch')
    package = checked_path(binding['package'], 'invalid_package_pin')
    check(package_digest(package) == binding['package_sha256'], 'invalid_package_pin')
    if pin is not None:
        native_resources(binding, pin)
    check((package / 'daily.py').is_file(), 'daily_read_unsupported')
    python = checked_path(binding['python'], 'invalid_python_pin')
    check(python.is_file() and os.access(python, os.X_OK), 'invalid_python_pin')
    argv = [str(python), '-I', '-S', '-B', str(package / 'daily.py'), 'read',
            '--binding', task['binding']]
    return binding, argv


def native_resources(binding, pin):
    # The trusted installation manifest is independent of the mutable binding.
    check(binding['package_sha256'] == pin, 'invalid_package_pin')
    parent = Path(binding['package']) / 'integrations/task-memory'
    entry = parent / 'memorynexus-task-memory'
    required = (entry / 'SKILL.md', parent / 'PROTOCOL.md', entry / 'references/daily-interface.md')
    for path in required:
        check(path.is_file() and path.stat().st_size > 0, 'missing_native_resource')
        checked_path(path, 'invalid_package_pin')
    return required


def bound_entry(task, *, pin):
    """Return native reading paths for an explicit binding, without running the helper."""
    canonical_id(task['task_id'])
    binding, _ = bound_reader(task)
    return native_resources(binding, pin)
