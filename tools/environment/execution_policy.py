#!/usr/bin/env python3
"""Owner-confirmed local execution policy. No credentials, calls or usage ledger."""
import argparse
import datetime
import json
import os
from pathlib import Path
import re
import subprocess
import sys

sys.dont_write_bytecode = True
import context_io as io


class Gap(Exception):
    def __init__(self, status, *fields):
        self.result = dict(matched=False, status=status, gaps=list(fields))


def require(condition, *fields, status='invalid'):
    if not condition:
        raise Gap(status, *fields)


def unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), 'duplicate_key', status='conflict')
    return obj


def fields(obj, required, optional=()):
    require(isinstance(obj, dict), 'schema')
    require(not set(obj) - set(required) - set(optional), 'unknown_field')
    for key in required:
        require(key in obj, key)


def label(value, key):
    require(isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,79}', value), key)
    return value


def date(value):
    require(isinstance(value, str), 'expires_at')
    try:
        parsed = datetime.datetime.strptime(value, '%Y-%m-%dT%H:%M:%SZ')
    except ValueError:
        raise Gap('invalid', 'expires_at')
    require(parsed.strftime('%Y-%m-%dT%H:%M:%SZ') == value, 'expires_at')
    return value


def checkout_details(repo):
    """Resolve the common directory as for startup, and verify worktree membership."""
    def git(*args):
        proc = io.git_checkout(repo, *args, text=True, capture_output=True)
        require(proc.returncode == 0, 'checkout', status='unreadable')
        return proc.stdout

    require(not io.GIT_CHECKOUT_ENV.intersection(os.environ), 'git_environment', status='conflict')
    paths = git('rev-parse', '--path-format=absolute', '--show-toplevel', '--git-common-dir').splitlines()
    require(len(paths) == 2, 'checkout')
    root, common = (Path(p).resolve(strict=True) for p in paths)
    registered = git('worktree', 'list', '--porcelain', '-z').split('\0')
    require('worktree ' + str(root) in registered, 'worktree', status='conflict')
    info = common.stat()
    identity = [str(common), info.st_dev, info.st_ino, os.getuid()]
    worktrees = [Path(line[len('worktree '):]) for line in registered if line.startswith('worktree ')]
    return root, io.sha256_text(json.dumps(identity)), common, worktrees


def checkout(repo):
    root, binding, _, _ = checkout_details(repo)
    return root, binding


def private(path):
    io.guard(path, writable=False)
    if path.exists():
        mode = path.stat().st_mode
        require(not mode & 0o077 and mode & 0o400, 'source_permissions', status='unreadable')
        if path.is_dir():
            require(mode & 0o100, 'source_permissions', status='unreadable')


def read(path):
    private(path)
    require(path.is_file() and path.stat().st_size <= 1024 * 1024, 'source', status='unreadable')
    try:
        return json.loads(path.read_bytes(), object_pairs_hook=unique)
    except ValueError:
        raise Gap('unreadable', 'source')


def validate_scope(scope):
    fields(scope, ('environment', 'tier', 'account_ref', 'service', 'target', 'operation',
                   'effects', 'cleanup'), ('model', 'isolation_ref'))
    for key in scope.keys() - {'effects', 'cleanup'}:
        label(scope[key], key)
    require(scope['tier'] in ('test', 'production'), 'tier')
    effects = scope['effects']
    require(isinstance(effects, list) and all(e in ('paid', 'temporary_write', 'write', 'irreversible')
                                              for e in effects), 'effects')
    require(len(set(effects)) == len(effects), 'effects')
    effects.sort()
    if 'irreversible' in effects or ('production' == scope['tier'] and
                                     ('temporary_write' in effects or 'write' in effects)):
        raise Gap('separate_confirmation', 'effects')
    if 'write' in effects:
        raise Gap('separate_confirmation', 'isolation_ref', 'cleanup')
    if 'temporary_write' in effects:
        label(scope.get('isolation_ref'), 'isolation_ref')
        label(scope['cleanup'], 'cleanup')
    else:
        require(scope['cleanup'] is None and 'isolation_ref' not in scope, 'cleanup')


def limit_key(item):
    # The consumer adds the independent agent/task identity, never grant revision.
    return (item['scope'], item['dimension'], item.get('service'))


def limits(items, service=None, *, external=False):
    require(isinstance(items, list), 'limits')
    result = {}
    for item in items:
        fields(item, ('dimension', 'unit', 'scope', 'amount'), ('service',))
        require(item['dimension'] in ('money', 'requests', 'tokens', 'outputs', 'data', 'resources'),
                'limits.dimension')
        label(item['unit'], 'unit')
        scope = item['scope']
        require(scope in (('external',) if external else ('attempt', 'task', 'service')),
                'limits.scope', status='conflict')
        if scope in ('service', 'external'):
            require(service and item.get('service') == service, 'limits.service', status='conflict')
        else:
            require('service' not in item, 'limits.scope', status='conflict')
        amount = item['amount']
        require(isinstance(amount, str) and re.fullmatch(r'(0|[1-9][0-9]{0,17})(\.[0-9]{1,12})?', amount),
                'limits.amount')
        if '.' in amount:
            item['amount'] = amount.rstrip('0').rstrip('.')
        key = limit_key(item)
        require(key not in result or result[key] == item, 'limits.' + scope, status='conflict')
        result[key] = item
    return [result[key] for key in sorted(result)]


def validate_grant(grant):
    fields(grant, ('id', 'scope', 'expires_at', 'limits'), ('quota_ref',))
    label(grant['id'], 'id')
    date(grant['expires_at'])
    validate_scope(grant['scope'])
    if 'quota_ref' in grant:
        label(grant['quota_ref'], 'quota_ref')
    grant['limits'] = limits(grant['limits'], grant['scope']['service'])
    if 'paid' in grant['scope']['effects']:
        require(any(item['scope'] == 'task' for item in grant['limits']), 'limits.task')


def applicable(grant, active):
    """A task/service ceiling applies even when another grant omits the reference."""
    service = grant['scope']['service']
    items = list(grant['limits'])
    for other in active:
        for item in other['limits']:
            if item['scope'] == 'task' or item.get('service') == service:
                items.append(item)
    result = limits(items, service)
    units = {}
    for item in result:
        require(units.setdefault(item['dimension'], item['unit']) == item['unit'],
                'limits.unit', status='conflict')
    return [dict(item, constraint_id=':'.join(filter(None, limit_key(item)))) for item in result]


def state_dir():
    return Path.home().resolve() / '.local/state/setup-aiwb/execution-policy'


class Policy:
    def __init__(self, repo, project):
        self.project = label(project, 'project')
        root, self.binding = checkout(repo)
        self.base = state_dir() / self.binding
        require(root not in state_dir().parents and root != state_dir(), 'private_storage')
        self.owner = os.getuid()

    def load(self):
        """Replay only owner records. Revisions are append-only, never selected by mtime."""
        private(state_dir())
        private(self.base)
        self.current = {}
        self.revision = 0
        if not self.base.exists():
            return
        for path in sorted(p for p in self.base.iterdir() if p.suffix == '.json'):
            self.revision += 1
            event = read(path)
            fields(event, ('version', 'owner', 'project', 'binding', 'revision', 'at', 'action', 'grant'))
            require(path.name == self.filename(event) and type(event['revision']) is int
                    and event['revision'] == self.revision,
                    'revision', status='conflict')
            require(type(event['version']) is int and event['version'] == 1
                    and type(event['owner']) is int and event['owner'] == self.owner and
                    event['project'] == self.project and event['binding'] == self.binding,
                    'source_identity', status='conflict')
            grant = event['grant']
            validate_grant(grant)
            prev = self.current.get(grant['id'])
            action = event['action']
            require((action == 'confirm' and not prev) or (action == 'change' and prev) or
                    (action == 'revoke' and prev and prev['grant'] == grant), 'history', status='conflict')
            self.current[grant['id']] = event

    def filename(self, event):
        digest = io.sha256_text(json.dumps(event, sort_keys=True))
        return '%012d-%s.json' % (self.revision, digest)

    def quota(self, scope, reference=None):
        # Private, owner-supplied observation of the provider's hard limit.
        target = {k: scope[k] for k in ('tier', 'environment', 'account_ref', 'service', 'model') if k in scope}
        key = io.sha256_text(json.dumps(target, sort_keys=True))
        directory = self.base / 'quotas'
        path = directory / (key + '.json')
        try:
            private(directory)
            private(path)
            if not path.exists():
                return dict(status='missing' if reference else 'unknown', key=key)
            q = read(path)
            fields(q, ('version', 'owner', 'binding', 'project', 'target', 'source', 'revision',
                       'expires_at', 'remaining'))
            require(type(q['version']) is int and q['version'] == 1 and type(q['owner']) is int
                    and q['owner'] == self.owner and q['binding'] == self.binding
                    and q['project'] == self.project and q['target'] == target
                    and (not reference or reference == q['source']), 'quota', status='conflict')
            label(q['source'], 'source')
            label(q['revision'], 'revision')
            remaining = limits(q['remaining'], scope['service'], external=True)
            require(remaining, 'remaining')
            status = 'expired' if date(q['expires_at']) <= io.utc_iso() else 'observed'
            return dict(status=status, key=key, source=q['source'], revision=q['revision'],
                        expires_at=q['expires_at'], remaining=remaining)
        except Gap as error:
            return dict(status=error.result['status'], key=key)
        except (OSError, RuntimeError):
            return dict(status='unreadable', key=key)

    def active(self, now):
        return [e['grant'] for e in self.current.values()
                if e['action'] != 'revoke' and e['grant']['expires_at'] > now]

    def decision(self, event):
        grant = event['grant']
        scope = grant['scope']
        quota = self.quota(scope, grant.get('quota_ref'))
        result = dict(matched=False, source=grant['id'], revision=event['revision'], policy_revision=self.revision,
                      expires_at=grant['expires_at'], external_quota=quota)
        if event['action'] == 'revoke':
            return dict(result, status='revoked', gaps=['authorization'], revoked_at=event['at'])
        now = io.utc_iso()
        if grant['expires_at'] <= now:
            return dict(result, status='expired', gaps=['expires_at'])
        try:
            effective = applicable(grant, self.active(now))
        except Gap as error:
            return dict(result, **error.result)
        if quota['status'] not in ('unknown', 'observed'):
            return dict(result, status=quota['status'], gaps=['external_quota'])
        return dict(result, matched=True, status='matched', gaps=[], limits=effective, cleanup=scope['cleanup'])

    def query(self, request):
        fields(request, ('scope',), ('cleanup_request',))
        scope = request['scope']
        validate_scope(scope)
        if 'cleanup_request' in request:
            cleanup = request['cleanup_request']
            fields(cleanup, ('run', 'created_by_run', 'namespace', 'resource'))
            for key, value in cleanup.items():
                label(value, key)
            require(cleanup['run'] == cleanup['created_by_run'] and scope['cleanup'] == cleanup['namespace'],
                    'cleanup_ownership', status='uncovered')
        differences = []
        matches = []
        for event in self.current.values():
            other = event['grant']['scope']
            diff = sorted(k for k in scope.keys() | other.keys() if scope.get(k) != other.get(k))
            if diff:
                differences.append(diff)
            else:
                matches.append(event)
        if matches:
            require(len(matches) == 1, 'scope', status='conflict')
            return self.decision(matches[0])
        return dict(matched=False, status='uncovered' if differences else 'missing',
                    gaps=min(differences, key=len, default=['authorization']), external_quota=self.quota(scope))

    def update(self, action, payload, revision):
        if action == 'revoke':
            fields(payload, ('id',))
        else:
            validate_grant(payload)
            require(payload['expires_at'] > io.utc_iso(), 'expires_at', status='expired')
        with io.locks([self.base]):
            self.load()
            previous = self.current.get(label(payload['id'], 'id'))
            if action != 'revoke' and 'quota_ref' not in payload:
                observation = self.quota(payload['scope'])
                if observation['status'] == 'observed':
                    payload['quota_ref'] = observation['source']
                elif previous and previous['grant'].get('quota_ref') and previous['grant']['scope'] == payload['scope']:
                    payload['quota_ref'] = previous['grant']['quota_ref']
            if action == 'confirm':
                for event in self.current.values():
                    if event['grant']['scope'] == payload['scope']:
                        if event['grant'] == dict(payload, id=event['grant']['id']) and not (
                                previous and previous != event):
                            return self.decision(event)
                        raise Gap('conflict', 'existing_scope')
                require(not previous, 'id', status='conflict')
            else:
                require(previous and previous['revision'] == revision, 'revision', status='conflict')
                if action == 'revoke':
                    payload = previous['grant']
                else:
                    require(all(e == previous or e['grant']['scope'] != payload['scope']
                                for e in self.current.values()), 'existing_scope', status='conflict')
            self.revision += 1
            event = dict(version=1, owner=self.owner, project=self.project, binding=self.binding,
                         revision=self.revision, at=io.utc_iso(), action=action, grant=payload)
            self.current[payload['id']] = event
            result = self.decision(event)
            if action != 'revoke' and not result['matched']:
                raise Gap(result['status'], *result['gaps'])
            if action != 'revoke':
                # New shared ceilings must also fit each existing grant's private attempt limits.
                for other in self.active(event['at']):
                    if other is not payload:
                        applicable(other, [payload])
            state_dir().mkdir(parents=True, mode=0o700, exist_ok=True)
            self.base.mkdir(mode=0o700, exist_ok=True)
            io.atomic_write(self.base / self.filename(event), json.dumps(event, sort_keys=True),
                            expected=None, mode=0o600)
            return result


def preferences(payload=None):
    path = state_dir() / 'preferences.json'
    private(state_dir())
    private(path)
    if payload is not None:
        items = limits(payload)
        state_dir().mkdir(parents=True, mode=0o700, exist_ok=True)
        io.atomic_write(path, json.dumps(items), mode=0o600)
    return limits(read(path)) if path.exists() else []


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('show', 'query', 'prefer', 'confirm', 'change', 'revoke'))
    parser.add_argument('--repo', default='.')
    parser.add_argument('--project')
    parser.add_argument('--revision', type=int)
    parser.add_argument('--approved', action='store_true', help='only after explicit owner confirmation')
    args = parser.parse_args()
    try:
        if args.action not in ('show', 'query'):
            require(args.approved, 'approval', status='confirmation_required')
        payload = None if args.action == 'show' else json.load(sys.stdin, object_pairs_hook=unique)
        if args.action == 'prefer':
            require(isinstance(payload, list), 'preferences')
            return dict(suggestions=preferences(payload), matched=False), 0
        policy = Policy(args.repo, args.project)
        meta = dict(project=policy.project, binding=policy.binding, owner=policy.owner)
        if args.action in ('show', 'query'):
            policy.load()
            try:
                meta['suggestions'] = preferences()
            except (Gap, OSError, RuntimeError):
                meta['suggestions_status'] = 'unreadable'
            if args.action == 'show':
                return dict(meta, grants=[dict(grant=e['grant'], decision=policy.decision(e))
                                          for e in policy.current.values()]), 0
            result = policy.query(payload)
        else:
            result = policy.update(args.action, payload, args.revision)
        ok = result['matched'] or (args.action == 'revoke' and result['status'] == 'revoked')
        return dict(meta, **result), 0 if ok else 1
    except Gap as error:
        return error.result, 2 if error.result['status'] == 'invalid' else 1
    except (RuntimeError, OSError, ValueError, subprocess.SubprocessError):
        return dict(matched=False, status='unreadable', gaps=['source']), 2


if __name__ == '__main__':
    response, code = main()
    print(json.dumps(response, sort_keys=True))
    sys.exit(code)
