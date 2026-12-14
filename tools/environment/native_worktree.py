#!/usr/bin/env python3
"""Synchronous context gate at native worktree materialization / Desktop setup."""
import argparse
import datetime
import hashlib
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import uuid
from context_evidence import match_prompt_input
import context_io
from context_release import ENTRY_ENV, GIT_RELEASE_ENV
import context_startup as context


def _resolve_dir(path):
    try:
        return Path(path).resolve()
    except (OSError, RuntimeError):
        return None


def _strip_shim_from_path(shim_dir, path_value):
    if path_value is None:
        return None
    if not path_value:
        return ''
    target = _resolve_dir(shim_dir)
    if target is None:
        return path_value
    kept = []
    for entry in path_value.split(os.pathsep):
        if _resolve_dir(entry or '.') == target:
            continue
        kept.append(entry)
    return os.pathsep.join(kept)


def _disarm_shim_path(registry):
    integration = registry.get('native_worktree') if isinstance(registry, dict) else None
    shim = integration.get('shim') if isinstance(integration, dict) else None
    if not isinstance(shim, str) or not shim:
        return
    current = os.environ.get('PATH')
    if not current:
        return
    stripped = _strip_shim_from_path(Path(shim).parent, current)
    if stripped:
        os.environ['PATH'] = stripped
    else:
        os.environ.pop('PATH', None)


def pass_marker_path(token_path):
    return Path(str(token_path) + '.pass')


def render_git_shim(entry, registry_path, real_git):
    """Render a pinned POSIX /bin/sh Git proxy with a post-PASS fast path."""
    entry_path = Path(entry)
    reg_path = Path(registry_path)
    git_path = Path(real_git)
    if not entry_path.is_absolute() or not reg_path.is_absolute() or not git_path.is_absolute():
        raise RuntimeError('native Git shim requires absolute entry, registry, and git paths')
    pending_dir = str(reg_path.parent.resolve() / 'pending')
    return (
        '#!/bin/sh\n'
        'set -e\n'
        'REAL_GIT=' + shlex.quote(str(git_path)) + '\n'
        'ENTRY=' + shlex.quote(str(entry_path)) + '\n'
        'REGISTRY=' + shlex.quote(str(reg_path)) + '\n'
        'PENDING_DIR=' + shlex.quote(pending_dir) + '\n'
        'TOKEN=${AIWB_NATIVE_WORKTREE_TOKEN-}\n'
        'if [ -z "$TOKEN" ] || [ "${AIWB_NATIVE_WORKTREE_PREPARING-}" = "1" ]; then\n'
        '  exec "$REAL_GIT" ${1+"$@"}\n'
        'fi\n'
        'case "$TOKEN" in\n'
        '  "$PENDING_DIR"/*)\n'
        '    NAME=${TOKEN#"$PENDING_DIR"/}\n'
        '    case "$NAME" in\n'
        '      ""|.|..|*/*) ;;\n'
        '      *)\n'
        '        PASS="${TOKEN}.pass"\n'
        '        if [ -f "$PASS" ] && [ ! -L "$PASS" ]; then\n'
        '          exec "$REAL_GIT" ${1+"$@"}\n'
        '        fi\n'
        '        ;;\n'
        '    esac\n'
        '    ;;\n'
        'esac\n'
        'exec "$ENTRY" --startup git --registry "$REGISTRY" -- ${1+"$@"}\n'
    )


def failure(registry, cwd, exc):
    key=hashlib.sha256(str(Path(cwd).resolve()).encode()).hexdigest()
    context_io.atomic_write(Path(registry).parent/'failures'/(key+'.json'),json.dumps({'status':'BLOCKED','error_code':'AIWB_CONTEXT_STARTUP_BLOCKED','cwd':str(Path(cwd).resolve()),'verified_at':datetime.datetime.now(datetime.timezone.utc).isoformat(),'reason':str(exc)},indent=2)+'\n')


def arm(registry_path, target, entry, options, client, *, rules_revision=None):
    registry=context.read_json(registry_path)
    integration=registry.get('native_worktree')
    if not isinstance(integration,dict):raise RuntimeError('native worktree integration is not installed')
    git=Path(integration['git']);shim=Path(integration['shim'])
    if not git.is_absolute() or not git.is_file() or not shim.is_file():raise RuntimeError('native Git entry unavailable')
    context.pinned(shim,integration['shim_sha256'])
    expected=integration.get('versions',{}).get(client)
    observed=context.run([registry['clients'][client],'--version'],target).strip().splitlines()[0]
    if not expected or observed != expected:
        raise RuntimeError('native worktree client version requires revalidation: '+client)
    root=Path(registry_path).resolve().parent/'pending';root.mkdir(exist_ok=True,mode=0o700)
    path=root/(uuid.uuid4().hex+'.json')
    state = {'status': 'ARMED', 'source': str(target),
             'common_dir': context.git(target, 'rev-parse', '--path-format=absolute', '--git-common-dir'),
             'client': client, 'target': None, 'pid': os.getpid(), 'rules_revision': rules_revision}
    context_io.atomic_write(path, json.dumps(state, indent=2) + '\n')
    # Scoped to this native process tree. No global Git hook/PATH replacement.
    os.environ['AIWB_NATIVE_WORKTREE_TOKEN']=str(path)
    os.environ['AIWB_NATIVE_WORKTREE_OPTIONS']=json.dumps(options)
    if os.environ.get(ENTRY_ENV):
        os.environ[GIT_RELEASE_ENV] = Path(__file__).resolve().parent.name
    rest = _strip_shim_from_path(shim.parent, os.environ.get('PATH'))
    os.environ['PATH'] = str(shim.parent) + (os.pathsep + rest if rest else '')


def prepare(registry_path, target, options=None, desktop=False, *, rules_revision=None):
    target=Path(target).resolve(strict=True)
    _disarm_shim_path(context.read_json(registry_path))
    output = target/'.ai-workbench/project-context/native-worktree-startup.json'
    context_io.guard_write(output)
    receipt=context.prepare(registry_path,target,receipt_name='native-worktree-startup.json',native_cwd=target,
                            client_options=options,persist_receipt=False,rules_revision=rules_revision)
    if receipt['status']!='PASS':raise RuntimeError('native worktree repository is not registered')
    if desktop:
        registry=context.read_json(registry_path);entry=registry['projects'][receipt['common_dir']]
        binary=registry.get('desktop_client')
        if not binary or not Path(binary).is_absolute():raise RuntimeError('Desktop native client is not registered')
        messages=json.loads(context.run([binary,'debug','prompt-input','Read-only Desktop startup context verification.'],target))
        decl=context.read_json(entry['declaration']);team=(target/'AGENTS.md').read_text().strip()
        instructions = context.expected_project_instructions(
            decl, Path(receipt['source']), receipt['pin'], entry['workenv'],
        )
        checks = match_prompt_input(
            messages, project_instructions=instructions,
            rule_pin=receipt['pin'], team_guidance=team,
        )
        if not all(checks.values()):raise RuntimeError('Desktop native context loading failed: '+', '.join(k for k,v in checks.items() if not v))
        if entry.get('private_skills'):
            checks['private_skills'] = context.verify_private_skills(entry, target, binary)
        receipt['checks']['desktop']=checks
        receipt['verified_at'] = datetime.datetime.now(datetime.timezone.utc).isoformat()
    context_io.atomic_write(output,json.dumps(receipt,indent=2)+'\n')
    return receipt


def git_proxy(registry_path,args):
    registry=context.read_json(registry_path);real=registry['native_worktree']['git']
    _disarm_shim_path(registry)
    token=os.environ.get('AIWB_NATIVE_WORKTREE_TOKEN')
    if not token or os.environ.get('AIWB_NATIVE_WORKTREE_PREPARING')=='1':os.execv(real,[real,*args])
    path=Path(token)
    if path.parent.resolve()!= (Path(registry_path).parent/'pending').resolve():raise RuntimeError('invalid native startup token')
    state=context.read_json(path)
    if state['status'] not in ['ARMED','MATERIALIZING']:os.execv(real,[real,*args])
    # Native 0.162/0.210 create via add --no-checkout then --work-tree=. reset.
    creation=next((i for i in range(len(args)-1) if args[i:i+2]==['worktree','add']),None)
    materialize='reset' in args and '--hard' in args
    if creation is not None:
        tail=args[creation+2:]
        # Both verified clients pass the absolute checkout then a commit/ref.
        paths=[Path(x) for x in tail if x.startswith('/')]
        if len(paths)!=1 or '--no-checkout' not in tail:raise RuntimeError('unsupported native worktree creation contract')
        context_io.guard(paths[0])
        target=paths[0].resolve()
        # TraeX allocates an empty directory before invoking Git. Preserve any
        # existing content; an empty owner-writable native allocation is safe.
        if target.exists() and (not target.is_dir() or any(target.iterdir())):
            raise RuntimeError('native checkout target contains existing content')
        state['target']=str(target);state['status']='MATERIALIZING'
        context_io.atomic_write(path,json.dumps(state,indent=2)+'\n')
    effective=Path.cwd()
    for i,value in enumerate(args[:-1]):
        if value == '-C':effective=(effective/args[i+1]).resolve()
    result=subprocess.run([real,*args])
    if result.returncode:return result.returncode
    if materialize and state.get('target') and effective.resolve()==Path(state['target']).resolve():
        target=Path(state['target'])
        try:
            if context.git(target,'rev-parse','--path-format=absolute','--git-common-dir')!=state['common_dir']:raise RuntimeError('native checkout identity drift')
            os.environ['AIWB_NATIVE_WORKTREE_PREPARING']='1'
            options=json.loads(os.environ.get('AIWB_NATIVE_WORKTREE_OPTIONS','{}'))
            receipt=prepare(registry_path, target, options, rules_revision=state.get('rules_revision'))
            marker=pass_marker_path(path)
            context_io.guard_write(marker)
            if marker.exists():
                raise RuntimeError('unexpected native startup pass marker')
            state.update(status='PASS',verified_at=receipt['verified_at'])
            context_io.atomic_write(path,json.dumps(state,indent=2)+'\n')
            context_io.atomic_write(marker,'PASS\n',expected=None,mode=0o600)
        except (RuntimeError,OSError,ValueError,KeyError,subprocess.SubprocessError) as exc:
            state.update(status='BLOCKED');context_io.atomic_write(path,json.dumps(state,indent=2)+'\n');failure(registry_path,target,exc);raise
    return 0


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--registry',required=True);p.add_argument('--desktop',action='store_true');p.add_argument('--git',action='store_true');p.add_argument('--render-git-shim',action='store_true');p.add_argument('--entry');p.add_argument('--real-git');p.add_argument('--cwd');p.add_argument('args',nargs=argparse.REMAINDER);a=p.parse_args(argv)
    if a.render_git_shim:
        if not a.entry or not a.real_git:
            raise RuntimeError('--render-git-shim requires --entry and --real-git')
        sys.stdout.write(render_git_shim(a.entry, a.registry, a.real_git))
        return 0
    if a.git:return git_proxy(a.registry,a.args[1:] if a.args[:1]==['--'] else a.args)
    if not a.desktop:raise RuntimeError('startup mode required')
    target=Path(a.cwd or os.environ.get('CODEX_WORKTREE_PATH') or Path.cwd()).resolve()
    try:
        source=os.environ.get('CODEX_SOURCE_TREE_PATH')
        if not source:
            raise RuntimeError('Desktop source/destination identity is unavailable')
        _disarm_shim_path(context.read_json(a.registry))
        if context.git(source,'rev-parse','--path-format=absolute','--git-common-dir')!=context.git(target,'rev-parse','--path-format=absolute','--git-common-dir'):raise RuntimeError('Desktop source/destination identity is unavailable')
        prepare(a.registry,target,desktop=True)
    except (RuntimeError,OSError,ValueError,KeyError,subprocess.SubprocessError) as exc:failure(a.registry,target,exc);raise
    return 0


if __name__=='__main__':
    try:sys.exit(main())
    except (RuntimeError,OSError,ValueError,KeyError,subprocess.SubprocessError) as exc:
        sys.stderr.write('AIWB_CONTEXT_STARTUP_BLOCKED: '+str(exc)+'\n');sys.exit(78)
