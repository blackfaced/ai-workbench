#!/usr/bin/env python3
"""Check and reserve local task limits, then reconcile attempt receipts. No service calls."""
import argparse
from contextlib import contextmanager
from decimal import Decimal, localcontext
import json
import sys
import subprocess

sys.dont_write_bytecode = True
import context_io as io
import execution_policy as policy
from execution_policy import Gap, fields, label, require


def measures(values):
    """Use the policy's dimensions, units and decimal grammar for usage, too."""
    require(isinstance(values, dict), 'usage')
    for item in values.values():
        fields(item, ('unit', 'amount'))
    items = policy.limits([dict(item, dimension=dim, scope='attempt') for dim, item in values.items()])
    for item in items:
        values[item['dimension']]['amount'] = item['amount']
    if 'requests' in values:
        require(Decimal(values['requests']['amount']) == 1, 'requests')
    return values


def number(value):
    return format(value.normalize(), 'f')


def balance(limit, attempts, quota=None):
    """One partition per attempt and dimension. A confirmed send counts immediately."""
    dim = limit['dimension']
    totals = dict(confirmed=Decimal(0), reserved=Decimal(0), pending=Decimal(0))
    unknown = []
    for name, attempt in attempts.items():
        state = attempt['state']
        if state == 'unsent' or limit['scope'] == 'attempt':
            continue
        if limit.get('service', attempt['service']) != attempt['service']:
            continue
        if limit['scope'] == 'external':
            if attempt['quota']['key'] != quota['key']:
                continue
            # A snapshot taken before settlement may still omit that charge.
            observed = attempt.get('settlement_quota')
            if state == 'settled' and observed and observed != quota:
                continue
        if state == 'settled':
            bucket, usage = 'confirmed', attempt['actual']
        elif dim == 'requests' and attempt['sent']:
            bucket, usage = 'confirmed', attempt['upper']
        else:
            bucket, usage = 'pending' if state == 'pending' else 'reserved', attempt['upper']
        item = usage.get(dim)
        if not item or item['unit'] != limit['unit']:
            unknown.append(name)
        else:
            totals[bucket] += Decimal(item['amount'])
    cap = Decimal(limit['amount'])
    free = cap - sum(totals.values())
    return dict(limit, **{k: number(v) for k, v in totals.items()},
                unknown=unknown, remaining=None if unknown else number(max(Decimal(0), free)),
                exhausted=totals['confirmed'] >= cap, over_limit=free < 0)


def evaluate(limits, attempts, quota, upper):
    rows = []
    gaps = []
    for limit in limits:
        row = balance(limit, attempts, quota)
        item = upper.get(row['dimension'])
        if not item or item['unit'] != row['unit']:
            row['reason'] = 'unknown_upper' if not item else 'unit_mismatch'
        elif row['unknown']:
            row['reason'] = 'unknown_history'
        elif row['over_limit'] or Decimal(item['amount']) > Decimal(row['remaining']):
            row['reason'] = 'insufficient'
        if 'reason' in row:
            gaps.append(row['constraint_id'])
        rows.append(row)
    return rows, gaps


def quota_reference(observation):
    return {k: observation[k] for k in ('key', 'source', 'revision') if k in observation}


def apply_receipt(selected, attempts, payload):
    fields(payload, ('attempt', 'state', 'evidence'), ('actual',))
    name = label(payload['attempt'], 'attempt')
    require(name in attempts, 'attempt', status='missing')
    attempt = attempts[name]
    state = payload['state']
    require(state in ('sent', 'unsent', 'pending', 'settled'), 'state')
    evidence = label(payload['evidence'], 'evidence')
    require(('actual' in payload) == (state == 'settled'), 'actual')
    if state == 'settled':
        actual = measures(payload['actual'])
        actual.setdefault('requests', attempt['upper']['requests'])
        for dim, bound in attempt['upper'].items():
            require(dim in actual and actual[dim]['unit'] == bound['unit'], 'actual.' + dim)
        if attempt['state'] == 'settled':
            require(actual == attempt['actual'], 'actual', status='conflict')
        else:
            attempt['actual'] = actual
            grant = selected.current.get(attempt['source'])
            if grant:
                observed = selected.quota(grant['grant']['scope'])
                if observed['status'] == 'observed' and observed['key'] == attempt['quota']['key']:
                    attempt['settlement_quota'] = quota_reference(observed)
    if attempt['state'] in ('settled', 'unsent'):
        # Late observations may not reverse a terminal receipt.
        require(state in (attempt['state'], 'pending') or
                (state == 'sent' and attempt['sent']), 'receipt', status='conflict')
        return
    require(state != 'unsent' or not attempt['sent'], 'sent', status='conflict')
    if state in ('sent', 'settled'):
        attempt['sent'] = True
    if state != 'sent' or attempt['state'] != 'pending':
        attempt['state'] = state
    attempt['evidence'].setdefault(state, evidence)


def summary(selected, attempts):
    current = {}
    for grant in selected.active(io.utc_iso()):
        for item in grant['limits']:
            if item['scope'] != 'attempt':
                key = ':'.join(filter(None, policy.limit_key(item)))
                current[key] = dict(item, constraint_id=key)
    rows = [balance(item, attempts) for item in current.values()]
    visible = ('service', 'revision', 'policy_revision', 'upper', 'actual', 'state', 'sent')
    return dict(limits=rows, attempts={name: {k: a[k] for k in visible if k in a}
                                       for name, a in attempts.items()})


def request(selected, attempts, payload, reserve):
    fields(payload, ('scope', 'attempt', 'upper'), ('cleanup_request',))
    query = {k: payload[k] for k in ('scope', 'cleanup_request') if k in payload}
    decision = selected.query(query)
    if not decision['matched']:
        return dict(decision, allowed=False), 1
    name = label(payload['attempt'], 'attempt')
    require(name not in attempts, 'attempt', status='duplicate')
    external = decision['external_quota']
    quota = quota_reference(external)
    limits = decision.pop('limits')
    for item in external.get('remaining', []):
        limits.append(dict(item, constraint_id=':'.join(policy.limit_key(item))))
    upper = measures(payload['upper'])
    unit = next((i['unit'] for i in limits if i['dimension'] == 'requests'), 'request')
    upper.setdefault('requests', dict(unit=unit, amount='1'))
    rows, gaps = evaluate(limits, attempts, quota, upper)
    result = dict(decision, attempt=name, allowed=not gaps, gaps=gaps, limits=rows)
    if gaps:
        return dict(result, status='insufficient'), 1
    if not reserve:
        return dict(result, status='available'), 0
    attempts[name] = dict(state='reserved', sent=False, evidence={}, upper=upper,
                          service=query['scope']['service'], quota=quota, limits=limits,
                          **{k: decision[k] for k in ('source', 'revision', 'policy_revision')})
    return dict(result, status='reserved', limits=[balance(i, attempts, quota) for i in limits]), 0


def digest(obj):
    return io.sha256_text(json.dumps(obj, sort_keys=True))


@contextmanager
def ledger(args):
    """One locked read/modify/write transaction. Never hold across service calls."""
    selected = policy.Policy(args.repo, args.project)
    identity = dict(version=1, binding=selected.binding, owner=selected.owner, project=selected.project,
                    agent=label(args.agent, 'agent'), task=label(args.task, 'task'))
    directory = selected.base / 'tasks' / digest(identity)
    path = directory / 'usage.json'
    # Use the policy writer's lock so authorization refresh, check and reservation
    # are one transaction, even across services, revisions and linked worktrees.
    with io.locks([selected.base]), localcontext() as ctx:
        ctx.prec = 50
        selected.load()
        policy.private(directory.parent)
        policy.private(directory)
        policy.private(path)
        original = io.fingerprint(path, writable=False)
        if args.action == 'start':
            require(selected.revision, 'authorization', status='missing')
            require(not directory.exists(), 'task', status='duplicate')
            directory.parent.mkdir(mode=0o700, exist_ok=True)
            directory.mkdir(mode=0o700)
            attempts = {}
        else:
            require(original, 'task', status='unverified')
            record = json.loads(path.read_bytes(), object_pairs_hook=policy.unique)
            fields(record, ('identity', 'attempts', 'digest'))
            checksum = record.pop('digest')
            require(record['identity'] == identity and digest(record) == checksum
                    and isinstance(record['attempts'], dict), 'task', status='unverified')
            attempts = record['attempts']
        yield selected, attempts
        if args.action != 'summary':
            record = dict(identity=identity, attempts=attempts)
            record['digest'] = digest(record)
            data = json.dumps(record, sort_keys=True)
            if io.sha256_text(data) != original:
                io.atomic_write(path, data, expected=original, mode=0o600)


def run(args, payload):
    with ledger(args) as (selected, attempts):
        if args.action in ('check', 'reserve'):
            result, code = request(selected, attempts, payload, args.action == 'reserve')
            if code or args.action == 'check':
                return result, code
        else:
            if args.action == 'receipt':
                apply_receipt(selected, attempts, payload)
            result = dict(summary(selected, attempts), allowed=False, status=args.action)
        return result, 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('start', 'summary', 'check', 'reserve', 'receipt'))
    parser.add_argument('--repo', default='.')
    for key in ('project', 'agent', 'task'):
        parser.add_argument('--' + key, required=True)
    args = parser.parse_args()
    try:
        payload = None if args.action in ('start', 'summary') else json.load(sys.stdin, object_pairs_hook=policy.unique)
        return run(args, payload)
    except Gap as error:
        return dict(error.result, allowed=False), 2 if error.result['status'] == 'invalid' else 1
    except (RuntimeError, OSError, ValueError, subprocess.SubprocessError):
        return dict(allowed=False, status='unreadable', gaps=['source']), 2


if __name__ == '__main__':
    response, code = main()
    print(json.dumps(response, sort_keys=True))
    sys.exit(code)
