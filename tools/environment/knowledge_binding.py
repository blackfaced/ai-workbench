#!/usr/bin/env python3
"""Opt-in project knowledge keyed by the actual Git checkout. Never starts a client."""
import argparse
import contextlib
import json
import os
from pathlib import Path
import subprocess
import sys

sys.dont_write_bytecode = True
import context_io as io
import execution_policy as policy
import project_knowledge as knowledge


QUERIES = ('discover', 'read', 'check', *knowledge.WRITES)


class BindingError(ValueError):
    pass


def require(condition, field):
    if not condition:
        raise BindingError(field)


def git(root, *args):
    result = io.git_checkout(root, '--literal-pathspecs', *args, capture_output=True, text=True)
    require(result.returncode == 0, 'checkout')
    return result.stdout


def record(identity, history):
    payload = dict(version=1, **identity, history=history)
    digest = io.sha256_text(json.dumps(payload, sort_keys=True))
    return json.dumps(dict(payload, sha256=digest), sort_keys=True) + '\n'


def load(path, identity):
    """A single atomic owner record retains previous settings, never document bodies."""
    policy.private(path.parent)
    policy.private(path)
    if not path.exists():
        return [None], None
    require(path.is_file(), 'record')
    raw = path.read_bytes()
    try:
        data = json.loads(raw, object_pairs_hook=knowledge.unique)
    except ValueError as exc:
        raise BindingError('record') from exc
    history = data.get('history') if isinstance(data, dict) else None
    require(isinstance(history, list) and len(history) > 1 and history[0] is None
            and raw == record(identity, history).encode(), 'record')
    return history, io.sha256_text(raw.decode())


def outside(path, roots):
    require(path.is_absolute() and '..' not in path.parts, 'absolute path')
    io.guard(path, writable=False)
    require(not any(io.write_claims_overlap(path, tree) for tree in roots), 'outside checkout')


def private_directory(path, roots):
    outside(path, roots)
    policy.private(path)
    require(path.is_dir(), 'directory')


def tracked(root, paths, baseline):
    """Only inspect Git metadata. Never check out or copy the reference branch."""
    actual = git(root, 'ls-files', '-z', '--', *paths).split('\0')
    require(set(paths) <= set(actual), 'tracked')
    comparison = io.git_checkout(root, '--literal-pathspecs', 'diff-tree', '-r', '--name-only', '-z',
                                 '--no-ext-diff', '--no-textconv', baseline, 'HEAD', '--', *paths,
                                 text=True, capture_output=True)
    if comparison.returncode:
        return dict(reference=baseline, differences=None)
    return dict(reference=baseline, differences=sorted(filter(None, comparison.stdout.split('\0'))))


def proposed(args, root):
    project = policy.label(args.project, 'project')
    require(args.owner.strip() and args.drafts != '', 'owner or drafts')
    config = dict(project=project, owner=args.owner, drafts=args.drafts,
                  access=['read', 'draft'] if args.drafts else ['read'])
    if args.team is not None:
        return dict(config, mode='team', source_root=args.team)
    require(args.personal, 'guide')
    branch = git(root, 'rev-parse', '--symbolic-full-name', 'HEAD').strip()
    if branch == 'HEAD':
        branch = git(root, 'rev-parse', 'HEAD').strip()
    return dict(config, mode='personal', guide=args.personal, baseline=branch)


def inspect(config, root, roots, result):
    source = Path(config.get('source_root', root))
    if config['mode'] == 'team':
        result['review'] = str(source)
        private_directory(source, roots)
    declaration = source / knowledge.DECLARATION
    result['review'] = str(declaration)
    index = knowledge.load_index(source)
    require(index, 'index')
    refs = sorted({ref for ref, _ in index})
    if config['mode'] == 'personal':
        guide = config['guide']
        result['review'] = str(root / guide)
        files = [guide, knowledge.DECLARATION, *refs]
        result.update(tracked(root, files, config['baseline']))
        text = knowledge.local_file(root, guide).read_text('utf-8')
        require(knowledge.DECLARATION in text, 'guide')
    for ref in refs:
        result['review'] = str(source / ref)
        knowledge.local_file(source, ref)
    drafts = None
    if config['drafts']:
        require('draft' in config['access'], 'draft access')
        drafts = Path(config['drafts'])
        result['review'] = str(drafts)
        private_directory(drafts, roots)
        require(not any(io.write_claims_overlap(drafts, source / ref) for ref in refs),
                'drafts overlap an authoritative source')
        require(drafts.stat().st_mode & 0o200 and os.access(drafts, os.W_OK), 'drafts')
    del result['review']
    result.update(config, source_root=str(source), sources=refs)
    return knowledge.KnowledgeProvider(root, config['project'], index, source_root=source, draft_dir=drafts)


def run(args, result):
    root, key, common, worktrees = policy.checkout_details(args.cwd)
    identity = dict(common_dir=str(common), binding=key, uid=os.getuid())
    result.update(cwd=str(args.cwd.resolve()), checkout=str(root), common_dir=str(common),
                  binding=key)
    roots = [common, *worktrees]
    base = Path.home().resolve() / '.local/state/setup-aiwb'
    path = base / 'knowledge' / (key + '.json')
    result['review'] = str(path)
    outside(base, roots)
    action = args.operation
    write = action in ('apply', 'disable', 'restore')
    # Serialize saving against revocation. Leave unrelated checkouts untouched.
    saving = action in knowledge.WRITES or action == 'maintain'
    with io.locks([path]) if write or (saving and path.exists()) else contextlib.nullcontext():
        history, digest = load(path, identity)
        current = selected = history[-1]
        revision = len(history) - 1
        result.update(binding_revision=revision)
        if action == 'apply' and args.revision is not None and args.revision != revision:
            return dict(result, status='conflict')
        if action in ('apply', 'plan'):
            selected = proposed(args, root)
            # Repeating setup from another worktree must not silently rebase the comparison.
            if current and selected['mode'] == current['mode'] == 'personal':
                selected['baseline'] = current['baseline']
        elif action == 'disable':
            selected = None
        elif action == 'restore':
            if not revision or revision != args.revision:
                return dict(result, status='conflict')
            selected = history[-2]
        elif current is None:
            del result['review']
            if saving:
                return dict(result, status='denied', written=False, notify=True)
            return dict(result, status='not_configured')
        if action == 'maintain':
            if args.project != current['project'] or not current['drafts']:
                return dict(result, status='denied', written=False, notify=True)
            if args.binding_revision != revision:
                return dict(result, status='conflict', reason='binding_changed', written=False, notify=True)
        if selected:
            result.update(project=selected['project'], owner=selected['owner'])
            result['head'] = git(root, 'rev-parse', 'HEAD').strip()
            provider = inspect(selected, root, roots, result)
            if action == 'maintain':
                try:
                    import knowledge_maintenance
                except ModuleNotFoundError:
                    return dict(result, status='inaccessible', reason='full_checkout_required',
                                written=False, notify=True)
                return dict(result, **knowledge_maintenance.run(provider, args, current['mode']))
            if action in QUERIES:
                return dict(result, **knowledge.query(provider, args))
        if action == 'resolve':
            if provider.draft_dir:
                result['capture_guidance'] = knowledge.drafts.GUIDANCE
            return dict(result, status='ok')
        result.pop('review', None)
        changed = selected != current
        result.update(status='ok', record=str(path), changed=changed, revision=revision)
        if write and changed:
            if action == 'apply' and revision and args.revision is None:
                return dict(result, status='conflict')
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            io.atomic_write(path, record(identity, history + [selected]), expected=digest, mode=0o600)
            result.update(revision=revision + 1, binding_revision=revision + 1)
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='operation', required=True)
    for name in ('plan', 'apply', 'resolve', 'disable', 'restore', 'maintain', *QUERIES):
        cmd = commands.add_parser(name)
        cmd.add_argument('--cwd', type=Path, default=Path.cwd())
        if name in ('plan', 'apply'):
            cmd.add_argument('--project', required=True)
            cmd.add_argument('--owner', required=True)
            selection = cmd.add_mutually_exclusive_group(required=True)
            selection.add_argument('--personal', metavar='TRACKED_GUIDE')
            selection.add_argument('--team', metavar='PRIVATE_DIRECTORY')
            cmd.add_argument('--drafts', metavar='PRIVATE_DIRECTORY')
        if name == 'maintain':
            cmd.add_argument('--project', required=True)
            cmd.add_argument('--binding-revision', type=int, required=True)
            cmd.add_argument('--source', required=True)
            cmd.add_argument('--adopt', action='store_true', help='authorized to decide this batch')
            cmd.add_argument('--publish', action='store_true', help='authorized to edit tracked knowledge')
        if name in ('restore', 'apply'):
            cmd.add_argument('--revision', type=int, required=name == 'restore')
        knowledge.query_arguments(cmd, name, bound=True)
    args = parser.parse_args()
    context = dict(review='checkout')
    try:
        result = run(args, context)
    except (OSError, RuntimeError, ValueError, policy.Gap, subprocess.SubprocessError) as exc:
        result = dict(context, status='inaccessible', reusable=False, complete=False)
        if isinstance(exc, BindingError):
            result['reason'] = str(exc)
            if str(exc) == 'record' and args.operation in ('restore', 'apply', 'disable'):
                result['status'] = 'conflict'
        elif isinstance(exc, policy.Gap):
            result['gaps'] = exc.result['gaps']
        if args.operation in knowledge.WRITES or args.operation == 'maintain':
            result.update(written=False, notify=True)
        if args.operation == 'check':
            result['applicability'] = 'unverified'
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0 if result['status'] in ('ok', 'not_configured', 'no_match', 'created', 'supplemented', 'unchanged') else 1


if __name__ == '__main__':
    sys.exit(main())
