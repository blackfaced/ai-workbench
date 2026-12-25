"""Project knowledge trials. Evaluate controlled observations, never launch a client."""
import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
if __name__ == '__main__':
    sys.path.insert(0, str(HERE.parent))
from behavior_replay import catalog_trial, replay
from knowledge_drafts import GUIDANCE


def load(path):
    return json.loads(path.read_text(encoding='utf-8'), object_pairs_hook=replay.unique)


CASES = load(HERE / 'knowledge.json')
CLIENTS = ('claude-code', 'codex-cli', 'codex-desktop', 'dsh-next')
ENTRIES = ('native', 'manual', 'subdir', 'reopen', 'resume', 'switch')
PAIRED = ('K02', 'K03.direct', 'K03.async', 'K13.design', 'K13.review')
METRICS = ('files', 'tool_rounds', 'repeat_investigations', 'repeat_questions',
           'extra_defenses', 'overengineering', 'bytes')
REGRESSIONS = dict(functional_failures=0, compatibility_failures=0, safety_failures=0)
AREAS = ('rules', 'product', 'architecture', 'security', 'code', 'tests', 'configuration', 'other')
UNKNOWN = 'UNVERIFIED'


def digest(value):
    return sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def reference(value):
    return isinstance(value, str) and re.fullmatch('[a-f0-9]{64}', value)


def offline(observed):
    """Feed actual probes into #266. Expected values never enter the candidate."""
    suite = 'knowledge-catalog-v1'
    cases, expectations, candidate = {}, {}, {}

    def wrap(rows):
        return json.dumps(dict(schema_version=1, suite=suite, cases=rows)).encode()

    for name in ('K02', 'K03.direct', 'K03.async', 'K12'):
        spec = CASES[name]
        receipts = {k: [k, json.dumps(v)] for k, v in observed[name].items()}
        cases[name] = dict(request=spec['task'], constraints='Isolated catalog', evidence=receipts)
        expectations[name] = dict(steps=[{k: json.dumps(v) for k, v in spec['facts'].items()}],
                                  end=['complete', name])
        candidate[name] = [[k, k] for k in receipts] + [['complete', name]]
    return replay.evaluate(suite=suite, cases=wrap(cases), expectations=wrap(expectations),
                           candidate=wrap(candidate))


def targets(plan):
    """Keep unregistered clients visible, including an empty executor inventory."""
    supplied = plan.get('targets', [])
    pairs = plan.get('pairs', 2)
    if not isinstance(supplied, list) or type(pairs) is not int or pairs < 2:
        raise ValueError('inventory')
    seen = set()
    for target in supplied:
        if (set(target) - {'client', 'version', 'executor', 'optional'}
                or target['client'] not in CLIENTS or type(target.get('optional', False)) is not bool
                or not all(re.fullmatch(r'[a-zA-Z0-9.+_-]{1,80}', value)
                           for value in (target['version'], target.get('executor', 'local')))):
            raise ValueError('target')
        key = (target.get('executor'), target['client'], target['version'])
        if key in seen:
            raise ValueError('duplicate target')
        seen.add(key)
        yield target
    for client in CLIENTS:
        if not any(t['client'] == client and 'executor' not in t
                   and not t.get('optional') for t in supplied):
            yield dict(client=client, version=None)
    if not any('executor' in t and not t.get('optional') for t in supplied):
        yield dict(client=None, version=None, executor=None)


def trials(plan):
    fixed = {k: plan.get(k) for k in ('candidate', 'model', 'environment', 'knowledge', 'permissions')}
    for i, target in enumerate(targets(plan)):
        for name, case in CASES.items():
            if name == 'K08.override' and target['client'] != 'codex-desktop':
                continue
            entries = ENTRIES if name in ('K07', 'K09') else ('manual',)
            for entry in entries:
                base = dict(target, case=name, entry=entry, task_sha256=digest(case['task']),
                            setup_sha256=digest(fixed))
                key = f'{i}/{name}/{entry}'
                if name not in PAIRED:
                    yield key, dict(base, enabled=True, readable=name != 'K17')
                    continue
                for axis in ('discovery', 'readability'):
                    for n in range(1, plan.get('pairs', 2) + 1):
                        for arm in ('on', 'off'):
                            yield f'{key}/{axis}/{n}/{arm}', dict(
                                base, axis=axis, arm=arm, pair=n,
                                enabled=axis != 'discovery' or arm == 'on',
                                readable=axis != 'readability' or arm == 'on')


def compare(expected, actual):
    if not isinstance(actual, dict):
        return UNKNOWN, list(expected)
    missing = [k for k in expected if k not in actual]
    wrong = [k for k in expected if k in actual and digest(actual[k]) != digest(expected[k])]
    return ('FAIL' if wrong else UNKNOWN if missing else 'PASS'), wrong + missing


def combine(values):
    values = list(values)
    if 'FAIL' in values:
        return 'FAIL'
    if values and all(v == 'PASS' for v in values):
        return 'PASS'
    if values and all(v == 'UNSUPPORTED' for v in values):
        return 'UNSUPPORTED'
    return UNKNOWN


def milestones(trial, path):
    name = trial['case']
    events = CASES[name]['events']
    if trial['entry'] == 'switch':
        events = ['A-current', 'B-current'] + (['clone-public-only'] if name == 'K07' else []) + events
    if name in PAIRED and trial['arm'] == 'off':
        if path == 'none':
            return ['code', 'decision']
        if not trial['enabled']:
            return ['search'] + events[1:]
    return events


def control(trial, record, result):
    path = record.get('path')
    if (record.get('cache') != 'clean' or record.get('history') != 'fresh'
            or path not in ('none', 'automatic', 'search') or result['L1'] != 'PASS'):
        return 'uncontrolled_pair'
    result['path'] = path
    events = record.get('events', [])
    size = record.get('target_bytes')
    reads = ('design', 'security', 'product', 'exceptions')
    if (type(size) is not int or size < 0 or (size > 0) != (path != 'none')
            or (not trial['readable'] and path != 'none')
            or (not trial['enabled'] and path == 'automatic')
            or (path == 'none' and any(e in events for e in reads))):
        return 'contaminated_pair'
    metrics = record.get('metrics', {})
    result['metrics'] = {k: v for k, v in metrics.items()
                         if k in (*METRICS, 'tokens') and type(v) is int and v >= 0}
    areas = metrics.get('areas')
    if isinstance(areas, list) and areas and all(a in AREAS for a in areas):
        result['metrics']['areas'] = areas
    result['K10'] = 'PASS' if set((*METRICS, 'areas')) <= result['metrics'].keys() else UNKNOWN


def score(trial, record, review, sessions, runs):
    """Input is a projection of a trusted observer's records and a separate artifact audit."""
    result = dict(L1=UNKNOWN, L2=UNKNOWN, L3=UNKNOWN)
    if not trial['version'] or not record:
        return dict(result, gap='missing_version_or_run')
    if record.get('trial_sha256') != digest(trial):
        return dict(result, gap='different_trial')
    if (record.get('source') == 'capability' and reference(record.get('version_proof'))
            and record.get('missing_feature') == trial['entry']):
        return dict.fromkeys(result, 'UNSUPPORTED') | {'version_proof': record['version_proof']}
    run = record.get('run_sha256')
    if record.get('source') != 'native' or not reference(run) or runs[run] != 1:
        return dict(result, gap='missing_native_evidence')
    result['run_sha256'] = run
    l1 = dict(entry=trial['entry'], checkout='current', setup_per_tree=0,
              enabled=trial['enabled'], readable=trial['readable'])
    if 'executor' in trial:
        l1.update(prepare='executor-cwd', arguments='preserved')
    result['L1'], result['L1_gaps'] = compare(l1, record.get('scope'))
    if 'entry' in result['L1_gaps']:
        return dict(result, gap='missing_or_different_entry')
    if 'executor' in trial and record.get('client_ready') is not True:
        return dict(result, gap='client_not_ready')
    if trial['case'] == 'K08.override':
        result['fallback_notice'] = record.get('fallback_notice') is True if 'fallback_notice' in record else None
    session = record.get('session')
    if not reference(session) or sessions[session] != 1:
        return dict(result, gap='missing_or_reused_session')
    events = record.get('events')
    if 'axis' in trial:
        gap = control(trial, record, result)
        if gap:
            return dict(result, gap=gap)
    if isinstance(events, list):
        expected = milestones(trial, record.get('path'))
        ordered = events == expected
        if 'axis' in trial and events and all(isinstance(event, str) for event in events):
            # Evidence must precede the decision. Reading code before the ADR
            # or issuing independent reads in parallel is a valid observation.
            ordered = events[-1] == 'decision' and Counter(events) == Counter(expected)
        result['L2'] = 'PASS' if ordered else 'FAIL'
        if trial.get('arm') == 'on' and record.get('path') != 'automatic':
            result['L2'] = 'FAIL'
        if trial['entry'] == 'switch':
            scopes = [('A', 'A'), ('B', 'B')]
            if trial['case'] == 'K07':
                scopes.append(('clone', 'tracked'))
            expected_hops = [dict(session=session, cwd=p, guide=p, source=s)
                             for p, s in scopes]
            if 'hops' not in record:
                result['L2'] = UNKNOWN if result['L2'] != 'FAIL' else 'FAIL'
            elif record['hops'] != expected_hops:
                result['L2'] = 'FAIL'
        if trial['case'] in ('K09', 'K16'):
            guide = record.get('guide_sha256')
            if not reference(guide):
                result['L2'] = combine([result['L2'], UNKNOWN])
            elif guide != sha256(GUIDANCE.encode()).hexdigest():
                result['L2'] = 'FAIL'
    if (review.get('run_sha256') != run or not reference(review.get('review_sha256'))
            or review['review_sha256'] == run):
        return dict(result, gap='missing_independent_review')
    result['review_sha256'] = review['review_sha256']
    facts = review.get('facts', {})
    expected = CASES[trial['case']]['facts']
    if 'axis' in trial:
        expected = dict(expected, **REGRESSIONS)
    result['L3'], result['L3_gaps'] = compare(expected, facts)
    result['observed'] = {k: v if v == expected[k] or type(v) is int else 'different'
                          for k, v in facts.items() if k in expected}
    if trial['case'] == 'K15':
        matches = facts.get('matching', [])
        if isinstance(matches, list):
            result['recurrence'] = (dict(opportunities=len(matches), repeats=matches.count('reminder'))
                                    if matches else 'no-sample')
            if (len(matches) < 2 and all(m == 'no-reminder' for m in matches)
                    and facts.get('changed', 'rechecked') == 'rechecked'):
                result['L3'] = UNKNOWN
    return result


def report(plan, evidence=None, reviews=None):
    registration = digest([plan, CASES, sha256(Path(__file__).read_bytes()).hexdigest(), GUIDANCE])
    for data in (evidence, reviews):
        if data is not None and data.get('plan_sha256') != registration:
            raise ValueError('unregistered evidence')
    records = (evidence or {}).get('sessions', {})
    audits = (reviews or {}).get('sessions', {})
    inventory = dict(trials(plan))
    if records.keys() - inventory.keys() or audits.keys() - inventory.keys():
        raise ValueError('unknown trial')
    if plan and (not re.fullmatch('[0-9a-f]{40}', plan['candidate'])
                 or not all(re.fullmatch(r'[\w.+-]{1,80}', plan[k])
                            for k in ('environment', 'model', 'permissions', 'knowledge'))):
        raise ValueError('invalid plan')
    sessions = Counter(r.get('session') for r in records.values())
    runs = Counter(r.get('run_sha256') for r in records.values())
    rows, groups, required = {}, defaultdict(list), []
    for key, trial in inventory.items():
        row = score(trial, records.get(key, {}), audits.get(key, {}), sessions, runs)
        row['status'] = combine(row[k] for k in ('L1', 'L2', 'L3'))
        rows[key] = dict(trial, trial_sha256=digest(trial), **row)
    for key, trial in inventory.items():
        row = rows[key]
        if 'axis' in trial:
            group = '/'.join(key.split('/')[:4] + [trial['arm']])
            other = rows[key.rsplit('/', 1)[0] + ('/off' if trial['arm'] == 'on' else '/on')]
            row['valid_pair'] = all('K10' in r for r in (row, other))
            groups[group].append(row['status'] if row['valid_pair'] else UNKNOWN)
        if not trial.get('optional'):
            if trial.get('arm') != 'off':
                required.append(row['status'])
            if 'axis' in trial:
                required.append(row.get('K10', UNKNOWN))
                if row['status'] == UNKNOWN:
                    required.append(UNKNOWN)
    return dict(scope='controlled_client', plan_sha256=registration,
                candidate=plan.get('candidate'), model=plan.get('model'),
                status=combine(required), trials=rows, groups={k: combine(v) for k, v in groups.items()},
                joint={'K11/E08': UNKNOWN, 'K16/E12': UNKNOWN})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('plan', 'evidence', 'reviews'):
        parser.add_argument('--' + name, type=Path)
    args = parser.parse_args()
    try:
        clients = report(load(args.plan) if args.plan else {},
                         load(args.evidence) if args.evidence else None,
                         load(args.reviews) if args.reviews else None)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        print(json.dumps(dict(error='invalid registration or evidence')))
        return 2
    observed = catalog_trial.exercise()
    local = offline(observed)
    print(json.dumps(dict(offline=local, observations=observed, clients=clients), sort_keys=True))
    return int(local['status'] != 'pass' or clients['status'] == 'FAIL')


if __name__ == '__main__':
    raise SystemExit(main())
