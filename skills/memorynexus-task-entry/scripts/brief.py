"""Bounded projection of caller-verified observations, with no I/O or permission grants."""
import hashlib


def field(value, limit=512):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError('invalid_brief_field')
    return value


class ScopeMismatch(ValueError):
    def __init__(self):
        super().__init__('brief_scope_mismatch')


def verify_rows(items, scope):
    if not isinstance(items, list) or not all(isinstance(row, dict) for row in items):
        raise ValueError('invalid_brief_rows')
    for row in items:
        if any(row.get(key, expected) != expected for key, expected in scope.items()):
            raise ScopeMismatch()
    return items


def build_brief(*, task_id: str, project: str, candidate: str, facts: dict) -> dict:
    """Match the caller's independent selection before showing any supplied fact."""
    scope = dict(task_id=task_id, project=project, candidate=candidate)
    if not isinstance(facts, dict) or any(field(v) != facts.get(k) for k, v in scope.items()):
        raise ScopeMismatch()
    source = field(facts.get('source_ref'))
    omissions = {}

    def preview(value, key):
        value = field(value, 262144)
        if len(value) > 240:
            omissions[key] = omissions.get(key, 0) + 1
            return value[:239] + '…'
        return value

    def first(items, key):
        if len(items) > 4:
            omissions[key] = len(items) - 4
        return items[:4]

    current = [d for d in verify_rows(facts.get('decisions', []), scope) if d.get('state', 'current') == 'current']
    decisions = [dict(text=preview(d.get('text'), 'decision_text'), source_ref=field(d.get('source_ref')))
                 for d in first(current, 'decisions')]
    decision_refs = [field(d.get('source_ref')) for i, d in enumerate(current)
                     if i >= 4 or len(d['text']) > 240][:4]
    checks = []
    for item in verify_rows(facts.get('checks', []), scope):
        refs = item.get('evidence_refs', [])
        status = item.get('status')
        if not isinstance(refs, list) or status not in ('pass', 'fail', 'pending'):
            raise ValueError('invalid_brief_check')
        if not refs:
            status = 'pending'
        check = dict(assertion=preview(item.get('assertion'), 'assertion_text'), status=status,
                     evidence_refs=[field(ref) for ref in refs[:1]])
        check['id'] = hashlib.sha256(item['assertion'].encode()).hexdigest()
        if len(refs) > 1:
            check['more_refs'] = len(refs) - 1
        if 'reason' in item:
            check['reason'] = field(item['reason'])
        checks.append(check)
    checks.sort(key=lambda row: ('fail', 'pending', 'pass').index(row['status']))
    checks = first(checks, 'checks')

    writes = None
    if facts.get('pending_writes') is not None:
        writes = [dict(id=field(w.get('id')), source_ref=field(w.get('source_ref')))
                  for w in first(verify_rows(facts.get('pending_writes', []), scope), 'pending_writes')]
    if writes:
        action, target = 'verify_effect', writes[0]['source_ref']
    elif writes is None:
        action, target = 'inspect_run_record', source
    elif decision_refs:
        action, target = 'verify_decisions', decision_refs[0]
    elif not checks:
        action, target = 'verify_criteria', source
    elif checks[0]['status'] == 'fail':
        action, target = 'inspect_failure', checks[0]['evidence_refs'][0]
    elif checks[0]['status'] == 'pending':
        action = 'verify_assertion'
        target = checks[0]['id'] if checks[0]['assertion'].endswith('…') else checks[0]['assertion']
    else:
        action, target = 'review_evidence', source
    return dict(schema_version=1, **scope, goal=preview(facts.get('goal'), 'goal'), source_ref=source,
                decisions=decisions, decision_refs=decision_refs, checks=checks,
                pending_writes=writes, omissions=omissions,
                next_step=dict(action=action, target=target))
