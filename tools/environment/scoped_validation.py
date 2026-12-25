"""One evidence gap in an existing project test. The test owns transport and approvals."""
from copy import deepcopy
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import task_budget as budget
from execution_policy import Gap, fields, label, require, validate_scope


def sample_key(sample, mode):
    fields(sample, ('scope', 'candidate', 'protocol', 'request', 'consumer', 'upper'), ('cleanup_request',))
    for key in ('candidate', 'protocol', 'request', 'consumer'):
        label(sample[key], key)
    validate_scope(sample['scope'])
    # A lower price doesn't invalidate a working consumer or justify another send.
    return budget.digest([mode, {k: v for k, v in sample.items() if k != 'upper'}])


def observe_match(sample, observe):
    current = deepcopy(observe())
    require(isinstance(current, dict), 'observation', status='unverified')
    validate_scope(current.get('scope'))
    differences = sorted(k for k in sample.keys() | current.keys() if sample.get(k) != current.get(k))
    require(not differences, *differences, status='changed')


def report(name, attempt):
    check = attempt['validation']
    result = dict(attempt=name, retry=check['retry'], state=attempt['state'], sent=attempt['sent'],
                  **check.get('result', {}))
    if 'actual' in attempt:
        result['actual'] = attempt['actual']
    if 'cleaned_by' in check:
        result.update(cleaned_by=check['cleaned_by'], effects='clear')
    if attempt['state'] != 'settled' or result.get('effects') != 'clear':
        return dict(result, status='pending')
    if result.get('consumer') is None:
        return dict(result, status='unverified', gaps=['consumer'])
    return dict(result, status='passed' if result['consumer'] else 'failed')


def provider_limits(quota, attempts):
    return [budget.balance(dict(item, constraint_id=':'.join(budget.policy.limit_key(item))),
                           attempts, budget.quota_reference(quota))
            for item in quota.get('remaining', [])]


def record(args, name, state, evidence, emit, outcome=None):
    receipt = dict(attempt=name, state=state, evidence=evidence)
    with budget.ledger(args) as (selected, attempts):
        require(name in attempts, 'attempt', status='unverified')
        attempt = attempts[name]
        was_sent = attempt['sent']
        quota = {}
        if 'revision' in attempt['quota'] and attempt['source'] in selected.current:
            observed = selected.decision(selected.current[attempt['source']])['external_quota']
            if observed['status'] == 'observed' and observed['key'] == attempt['quota']['key']:
                quota = observed

        def balances():
            return budget.summary(selected, attempts)['limits'] + provider_limits(quota, attempts)

        before = {row['constraint_id'] for row in balances() if row['exhausted']}
        was_settled = attempt['state'] == 'settled'
        if outcome is not None:
            fields(outcome, ('evidence', 'actual', 'consumer', 'effects'), ('resource',))
            require(type(outcome['consumer']) is bool or outcome['consumer'] is None, 'consumer')
            require(outcome['effects'] in ('clear', 'residual', 'unknown'), 'effects')
            detail = {k: outcome[k] for k in ('evidence', 'consumer', 'effects')}
            if 'resource' in outcome:
                detail['resource'] = label(outcome['resource'], 'resource')
            check = attempt['validation']
            previous = check.get('result')
            if previous:
                require(previous['consumer'] is None or previous['consumer'] is detail['consumer'],
                        'consumer', status='conflict')
                require(previous.get('resource') in (None, detail.get('resource')), 'resource', status='conflict')
            check['result'] = detail
            if check.get('cleanup_of') and detail['consumer'] and detail['effects'] == 'clear':
                attempts[check['cleanup_of']]['validation']['cleaned_by'] = name
            receipt['actual'] = outcome['actual']
        budget.apply_receipt(selected, attempts, receipt)
        rows = balances()
        result = report(name, attempt)
    if result['sent'] and not was_sent:
        emit(dict(event='sent', attempt=name))
    for row in rows:
        if row['exhausted'] and row['constraint_id'] not in before:
            emit(dict(event='exhausted', attempt=name, limit=row))
    if outcome and not was_settled:
        for dim, bound in attempt['upper'].items():
            if Decimal(result['actual'][dim]['amount']) > Decimal(bound['amount']):
                emit(dict(event='above_bound', attempt=name, dimension=dim, limits=rows))
    return result


def resolve(args, name, lookup, emit, outcome=None, existing=None):
    if outcome is None:
        emit(dict(event='lookup', attempt=name))
        outcome = lookup(name) if lookup else None
    if outcome is None:
        # The original sender may still be active. Never alter a live reservation
        # just because another caller has not found a receipt yet.
        if existing is not None:
            return existing
        return record(args, name, 'pending', 'no-receipt', emit)
    return record(args, name, 'settled', outcome['evidence'], emit, outcome)


def denied(decision, emit, **extra):
    result = dict(status='unverified', reason=decision['status'], gaps=decision['gaps'], **extra)
    if 'limits' in decision:
        result['limits'] = decision['limits']
    emit(dict(result, event='denied'))
    return result


def history(attempts, key):
    return {name: attempt for name, attempt in attempts.items()
            if attempt.get('validation', {}).get('key') == key and attempt['state'] != 'unsent'}


def reserve(args, sample, key, hypothesis, mode, emit):
    name = uuid4().hex
    payload = dict(attempt=name, scope=sample['scope'], upper=sample['upper'])
    if 'cleanup_request' in sample:
        payload['cleanup_request'] = sample['cleanup_request']
    with budget.ledger(args) as (selected, attempts):
        prior = history(attempts, key)
        for old, attempt in prior.items():
            result = report(old, attempt)
            if result['status'] == 'passed':
                return dict(result, status='reused')
            if result['status'] != 'failed':
                return result
        if prior and (not hypothesis or any(a['validation']['hypothesis'] == hypothesis for a in prior.values())):
            return dict(result, reason='no_new_hypothesis')
        cleanup_of = None
        if 'cleanup_request' in payload:
            cleanup = payload['cleanup_request']
            fields(cleanup, ('run', 'created_by_run', 'namespace', 'resource'))
            origin = attempts.get(label(cleanup['run'], 'run'), {}).get('validation', {})
            created = origin.get('result', {})
            cleanup_of = cleanup['run']
            require(origin.get('scope') == budget.digest([mode, sample['scope']])
                    and created.get('resource') == cleanup['resource'] and created.get('effects') == 'residual'
                    and not origin.get('cleaned_by') and not origin.get('cleanup_of'),
                    'creation_evidence', status='uncovered')
            require(not any(a.get('validation', {}).get('cleanup_of') == cleanup_of and a['state'] != 'unsent'
                            and n not in prior for n, a in attempts.items()), 'cleanup_history', status='conflict')
        decision, code = budget.request(selected, attempts, deepcopy(payload), True)
        if not code:
            attempts[name]['validation'] = dict(
                key=key, mode=mode, client=args.client, request=sample['request'],
                scope=budget.digest([mode, sample['scope']]),
                retry=bool(prior), hypothesis=hypothesis, cleanup_of=cleanup_of)
    if code:
        return denied(decision, emit, attempt=name)
    return dict(status='reserved', payload=payload, decision=decision)


def preflight(args, payload, previous):
    # Re-evaluate the very same reservation, counting it exactly once.
    name = payload['attempt']
    with budget.ledger(args) as (selected, attempts):
        own = attempts.get(name)
        require(own and own['state'] == 'reserved', 'reservation', status='conflict')
        if 'cleanup_request' in payload:
            origin = attempts[payload['cleanup_request']['run']]['validation']
            require(not origin.get('cleaned_by') and origin['result']['effects'] == 'residual',
                    'creation_evidence', status='changed')
        others = {k: v for k, v in attempts.items() if k != name}
        decision, code = budget.request(selected, others, deepcopy(payload), False)
        if code:
            return decision
        changed = [k for k in ('source', 'revision', 'policy_revision', 'external_quota')
                   if previous[k] != decision[k]]
        require(not changed, *changed, status='changed')


def execute(args, sample, key, observe, send, lookup, emit, hypothesis, mode):
    # A status lookup reads existing receipts and side-effect evidence only.
    with budget.ledger(args) as (_, attempts):
        prior = history(attempts, key)
    for old, attempt in prior.items():
        result = report(old, attempt)
        if result['status'] == 'passed':
            return dict(result, status='reused')
        if result['status'] != 'failed':
            result = resolve(args, old, lookup, emit, existing=result)
            if result['status'] != 'failed':
                return result

    require(callable(send), 'sender')
    reservation = reserve(args, sample, key, hypothesis, mode, emit)
    if reservation['status'] != 'reserved':
        return reservation
    payload, decision = reservation['payload'], reservation['decision']
    name = payload['attempt']
    try:
        emit(dict(event='reserved', attempt=name, limits=decision['limits']))
        observe_match(sample, observe)
        refusal = preflight(args, payload, decision)
    except Gap as error:
        refusal = error.result
    except Exception:
        refusal = dict(status='unverified', gaps=['preflight'])
    if refusal:
        record(args, name, 'unsent', 'before-dispatch', emit)
        return denied(refusal, emit, attempt=name, state='unsent', sent=False)

    def sent(evidence):
        record(args, name, 'sent', evidence, emit)

    try:
        outcome = send(name, sample, sent)
    except Exception:
        outcome = None
    # Once control passed to the transport, absence of a response never proves non-send.
    try:
        return resolve(args, name, lookup, emit, outcome)
    except Exception:
        return record(args, name, 'pending', 'unverified-receipt', emit)


def validate(*, repo, project, agent, task, intent, sample=None, mode, observe=None, send=None,
             lookup=None, hypothesis=None, prior=None, emit=lambda event: None, client='unspecified'):
    """Call from the project's ordinary test for each minimum external sample."""
    if sample is None:
        return dict(status='local', mode='local')
    if intent not in ('integration', 'development', 'validation'):
        return dict(status='unverified', reason='intent', mode=mode)
    try:
        require(mode in ('real', 'synthetic'), 'mode')
        label(client, 'client')
        if hypothesis is not None:
            label(hypothesis, 'hypothesis')
        sample = deepcopy(sample)
        key = sample_key(sample, mode)
        observe_match(sample, observe)
        if prior and prior.get('mode') == mode and sample_key(deepcopy(prior['sample']), mode) == key:
            if (prior.get('status') == 'passed' and prior.get('effects') == 'clear'
                    and prior.get('consumer') is True and prior.get('state', 'settled') == 'settled'):
                return dict(status='reused', mode=mode, evidence=label(prior['evidence'], 'evidence'), consumer=True)
            return dict(status='pending', reason='prior_evidence', mode=mode)
        args = SimpleNamespace(repo=repo, project=project, agent=agent, task=task, action='validation', client=client)
        result = execute(args, sample, key, observe, send, lookup, emit, hypothesis, mode)
    except Gap as error:
        result = denied(error.result, emit)
    except Exception:
        result = denied(dict(status='unverified', gaps=['source_or_adapter']), emit)
    return dict(result, mode=mode)
