#!/usr/bin/env python3
"""Prepare explicitly registered Git checkouts before Botmux's local shell exec.

Two bash launch contracts are supported:
  Botmux <= 3.56.0: -i -c SCRIPT _ CWD ENV... CLI ARGS...
  Botmux >= 3.57.2: -i -c '. "$1"' _ PANE-SCRIPT
The newer contract hands over a generated pane script whose first `set --` word
is the cwd, so the script is read but never executed to discover a cwd.

A launch this tool cannot recognise is announced as
AIWB_CONTEXT_LAUNCH_DEGRADED and the shell starts anyway: an unrecognised
contract means this tool has not caught up with a launch change, which must not
cost the owner a shell that has nothing wrong with its checkout. A cwd this tool
did resolve and then fails to prepare keeps the pane blocked (exit 78), because
that one does mean the checkout's context is not what the client loaded.
No prompt text, env values, or CLI arguments are persisted in receipts.
"""
import argparse
import datetime
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import context_io
from context_release import ENTRY_ENV
import context_startup


PANE_SCRIPT_LIMIT = 64 * 1024


def launch_cwd(args):
    """Return the checkout a supported Botmux bash launch refers to, else None.

    Botmux <= 3.56.0 passes the cwd as its own argument. Botmux 3.57.2 passes a
    single generated pane script instead; its first `set --` word is the cwd.
    The pane script is read as data and never executed, and anything that does
    not match a supported contract yields None for the degraded launch path.
    """
    if args[:2] != ['-i', '-c'] or len(args) < 5 or args[3] != '_':
        return None
    if len(args) >= 6:
        return args[4]
    script = Path(args[4])
    try:
        if script.is_symlink() or not script.is_file():
            return None
        if script.stat().st_size > PANE_SCRIPT_LIMIT:
            return None
        for line in script.read_text(encoding='utf-8').splitlines():
            if not line.startswith('set -- '):
                continue
            quote = line[7:8]
            if quote not in ("'", '"'):
                return None
            end = line.find(quote, 8)
            if end < 0:
                return None
            candidate = Path(line[8:end])
            return str(candidate) if candidate.is_absolute() else None
    except (OSError, UnicodeDecodeError):
        return None
    return None


def remember_degraded(registry, reason):
    """Retain an owner-local record for a launch that could not be preflighted."""
    try:
        root = Path(registry).resolve().parent
        context_io.guard(root)
        stamp = datetime.datetime.now(datetime.timezone.utc)
        key = hashlib.sha256(stamp.isoformat().encode()).hexdigest()
        context_io.atomic_write(root/'failures'/(key+'.json'), json.dumps({
            'status':'DEGRADED',
            'error_code':'AIWB_CONTEXT_LAUNCH_DEGRADED',
            'verified_at':stamp.isoformat(),
            'reason':reason}, indent=2)+'\n')
    except (RuntimeError, OSError):
        pass


def knowledge_status(cwd):
    """Check reachability on this host. Native clients resolve again in their own cwd."""
    try:
        import knowledge_binding
        result = knowledge_binding.run(argparse.Namespace(operation='resolve', cwd=Path(cwd)), {})
        if result['status'] == 'not_configured':
            return {'status': 'not_configured'}
        if result['status'] == 'ok':
            return dict(status='ok', project=result['project'], checkout=result['checkout'],
                        binding_revision=result['binding_revision'], source_count=len(result['sources']),
                        capture_guidance_available=bool(result.get('capture_guidance')))
    except Exception:
        # Only this optional lookup may degrade. Never echo private paths or errors.
        pass
    sys.stderr.write('AIWB_KNOWLEDGE_UNAVAILABLE: check the local binding and verify affected code; startup continues\n')
    return {'status': 'inaccessible'}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--registry', required=True)
    p.add_argument('--check-cwd')
    p.add_argument('--shell')
    p.add_argument('shell_args', nargs=argparse.REMAINDER)
    a = p.parse_args(argv)
    if a.check_cwd:
        receipt = context_startup.prepare(a.registry, a.check_cwd, receipt_name="botmux-startup.json", reuse=False)
        print(json.dumps(dict(receipt, knowledge=knowledge_status(a.check_cwd))))
        return 0
    args = a.shell_args
    if args[:1] == ['--']: args = args[1:]
    # A launch this tool cannot recognise is its own compatibility gap, not
    # evidence that the checkout's context is wrong: announce it, keep a receipt,
    # and still hand the owner a usable shell. Only a cwd this tool did resolve
    # and then fails to prepare keeps the pane blocked.
    cwd = launch_cwd(args)
    if not a.shell or Path(a.shell).name != 'bash' or cwd is None:
        reason = 'unsupported Botmux bash launch arguments'
        remember_degraded(a.registry, reason)
        sys.stderr.write('AIWB_CONTEXT_LAUNCH_DEGRADED: '+reason+'; starting the shell without preflight\n')
        os.environ.pop(ENTRY_ENV, None)
        os.execv(a.shell or '/bin/bash', [a.shell or '/bin/bash'] + args)
    try:
        context_startup.prepare(a.registry, cwd, receipt_name="botmux-startup.json", reuse=True)
    except (RuntimeError, OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        # Tmux can discard a failed pane before its stderr is read. Retain a
        # bounded, owner-local refusal record, never CLI args or prompt/env data.
        try:
            root = Path(a.registry).parent
            context_io.guard(root)
            key = hashlib.sha256(str(Path(cwd).resolve()).encode()).hexdigest()
            context_io.atomic_write(root/'failures'/(key+'.json'), json.dumps({'status':'BLOCKED', 'error_code':'AIWB_CONTEXT_STARTUP_BLOCKED', 'cwd':str(Path(cwd).resolve()), 'verified_at':datetime.datetime.now(datetime.timezone.utc).isoformat(), 'reason':str(exc)}, indent=2)+'\n')
        except (RuntimeError, OSError):
            pass
        raise
    knowledge_status(cwd)
    os.environ.pop(ENTRY_ENV, None)
    os.execv(a.shell, [a.shell] + args)


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (RuntimeError, OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        sys.stderr.write('AIWB_CONTEXT_STARTUP_BLOCKED: '+str(exc)+'\n')
        sys.exit(78)
