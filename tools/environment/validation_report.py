"""Task delivery for ordinary scoped validations. Only exceptions go to notify."""
from copy import deepcopy
from decimal import Decimal
from types import SimpleNamespace

import execution_policy as policy
import scoped_validation as validation
import task_budget as budget


def select(values, *keys):
    return {k: values[k] for k in keys if k in values}


def limit_view(row):
    # The meter's remaining is room for another reservation, not a settled balance.
    view = dict(row, available=row['remaining'])
    if Decimal(row['reserved']) or Decimal(row['pending']):
        view['remaining'] = None
    return view


def authorization(selected, attempts, scopes):
    sources = {a['source'] for a in attempts.values()}
    result = []
    for name, event in selected.current.items():
        grant = event['grant']
        if name not in sources and grant['scope'] not in scopes:
            continue
        decision = selected.decision(event)
        source = select(decision, 'revision', 'policy_revision', 'status', 'expires_at', 'gaps')
        quota = decision['external_quota']
        source.update(source=budget.digest(name), service=grant['scope']['service'], external=quota['status'])
        if decision['matched']:
            source['per_attempt'] = [i for i in decision['limits'] if i['scope'] == 'attempt']
            source['external_limits'] = [limit_view(i) for i in validation.provider_limits(quota, attempts)]
        result.append(source)
    return result


def usage(attempts):
    """Include historical amounts even after revocation. Never sum across units."""
    totals = {}
    for attempt in attempts.values():
        if attempt['state'] == 'unsent':
            continue
        for dim, item in attempt.get('actual', attempt['upper']).items():
            confirmed = attempt['state'] == 'settled' or (dim == 'requests' and attempt['sent'])
            state = 'confirmed' if confirmed else ('pending' if attempt['state'] == 'pending' else 'reserved')
            for service in (None, attempt['service']):
                key = (dim, item['unit'], service)
                row = totals.setdefault(key, dict(confirmed=Decimal(0), reserved=Decimal(0), pending=Decimal(0)))
                row[state] += Decimal(item['amount'])
    return [dict(dimension=dim, unit=unit, service=service, **{k: budget.number(v) for k, v in amounts.items()})
            for (dim, unit, service), amounts in totals.items()]


def snapshot(selected, attempts, scopes, new):
    meter = budget.summary(selected, attempts)
    items = {}
    cleanup = []
    retries = 0
    for name, attempt in attempts.items():
        detail = meter['attempts'][name]
        if attempt['state'] == 'unsent':
            continue
        check = attempt.get('validation')
        if not check:
            cleanup.append(dict(attempt=name, effects='unknown'))
            continue
        outcome = validation.report(name, attempt)
        detail.update(select(outcome, 'retry', 'consumer', 'effects', 'resource', 'cleaned_by', 'status'))
        detail.update(select(check, 'mode', 'client', 'request', 'cleanup_of'))
        if attempt['sent'] and check['retry']:
            retries += 1
        if outcome.get('effects') != 'clear':
            cleanup.append(dict(attempt=name, effects=outcome.get('effects', 'unknown'),
                                **select(outcome, 'resource')))
        # A key may have multiple failed attempts but at most one final success.
        key = check['key']
        if key not in items or items[key]['status'] == 'failed':
            items[key] = dict(attempt=name, service=attempt['service'], mode=check.get('mode', 'unknown'),
                              **select(check, 'client', 'request'),
                              **select(outcome, 'status', 'consumer', 'effects', 'resource'))
    sent = {name for name, a in attempts.items() if a['sent']}
    return dict(ledger='verified', requests=len(sent), new_requests=len(new & sent), retries=retries,
                limits=[limit_view(row) for row in meter['limits']], usage=usage(attempts),
                authorization=authorization(selected, attempts, scopes), attempts=meter['attempts'],
                cleanup=cleanup, items=items)


class Delivery:
    """One reporting window in a stable task. The caller delivers summary() once."""
    def __init__(self, *, repo, project, agent, task, notify, startup='unknown', client='unspecified'):
        policy.require(startup in ('available', 'unknown', 'insufficient'), 'startup')
        policy.require(callable(notify), 'notify')
        self.identity = dict(repo=repo, project=project, agent=policy.label(agent, 'agent'),
                             task=policy.label(task, 'task'))
        self.client = policy.label(client, 'client')
        self.startup = startup
        self.notify = notify
        self.scopes = []
        self.new = set()
        self.checks = {}
        self.undelivered = []

    def _read(self):
        args = SimpleNamespace(action='summary', **self.identity)
        try:
            with budget.ledger(args) as (selected, attempts):
                return snapshot(selected, attempts, self.scopes, self.new)
        except (policy.Gap, RuntimeError, ValueError, OSError, KeyError, TypeError):
            return dict(ledger='unverified', requests=None, new_requests=None, retries=None,
                        limits=[], usage=[], authorization=[], attempts={}, cleanup=None, items={})

    def validate(self, *, intent, mode, sample=None, emit=lambda event: None, **options):
        """Run scoped validation without changing the project's sender, lookup or event stream."""
        target = dict(mode=mode if mode in ('synthetic', 'real') else 'unknown', client=self.client)
        key = 'local'
        if sample is not None:
            try:
                copy = deepcopy(sample)
                key = validation.sample_key(copy, mode)
                self.scopes.append(copy['scope'])
                target.update(service=copy['scope']['service'], request=copy['request'])
            except (policy.Gap, ValueError, TypeError):
                key = 'invalid'
                target['mode'] = 'unknown'

        def alert(reason, action, **details):
            notice = dict(target, reason=reason, next_action=action, startup=self.startup,
                          continued=[i.get('request', 'local') for i in self.checks.copy().values()
                                     if i['status'] in ('passed', 'reused', 'local')],
                          independent='continue_independent_checks', **details)
            try:
                self.notify(notice)
            except Exception:
                # A failed user-facing sink cannot turn a successful send into a timeout.
                self.undelivered.append(notice)

        def observe_event(event):
            kind = event['event']
            if kind == 'reserved':
                self.new.add(event['attempt'])
            elif kind == 'exhausted':
                alert(kind, 'stop_affected_requests', limits=[limit_view(event['limit'])])
            elif kind == 'above_bound':
                alert(kind, 'check_charge', dimension=event['dimension'],
                      limits=[limit_view(row) for row in event['limits']])
            emit(event)

        result = validation.validate(**self.identity, client=self.client, intent=intent, mode=mode,
                                     sample=sample, emit=observe_event, **options)
        status = result['status']
        item = dict(target, **select(result, 'status', 'reason', 'gaps', 'attempt', 'consumer', 'effects', 'resource'))
        if result.get('gaps') == ['task'] and key != 'invalid':
            # A first visit or an independent clone may lack both policy and ledger.
            try:
                selected = policy.Policy(self.identity['repo'], self.identity['project'])
                selected.load()
                decision = selected.query(dict(scope=copy['scope']))
                if not decision['matched']:
                    item.update(reason=decision['status'], gaps=decision['gaps'] + ['task'])
            except (policy.Gap, RuntimeError, OSError, ValueError):
                pass
        if status == 'local':
            item['mode'] = 'local'
        if status == 'reused' and 'evidence' in result:
            item['evidence_ref'] = budget.digest(result['evidence'])
        self.checks[key] = item
        if status == 'pending':
            alert(result.get('effects', 'pending'), 'verify_effects_and_receipt_before_retry',
                  limits=self._read()['limits'], **select(result, 'attempt', 'resource'))
        elif status == 'unverified':
            reason = item.get('reason', 'unverified')
            action = 'reduce_sample_or_stop' if reason == 'insufficient' else 'verify_only_gaps'
            limits = ([limit_view(row) for row in result['limits']] if 'limits' in result
                      else self._read()['limits'])
            alert(reason, action, limits=limits, gaps=item.get('gaps', [reason]))
        return result

    def summary(self):
        report = self._read()
        items = report.pop('items')
        for key, item in self.checks.items():
            # Prefer a late receipt or cleanup recorded after the original return.
            if key not in items or item['status'] in ('reused', 'unverified'):
                items[key] = item
        return dict(report, agent=self.identity['agent'], task=self.identity['task'], startup=self.startup,
                    items=list(items.values()), undelivered=list(self.undelivered),
                    successes=sum(i['status'] in ('passed', 'reused') for i in items.values()))
