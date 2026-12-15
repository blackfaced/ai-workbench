#!/usr/bin/env python3
"""Read one explicitly selected task and optional current project observations."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

from binding_runtime import BindingError, bound_reader, canonical_id, check
from lookup import lookup


READ_ERRORS = (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError)
ISSUE_URL = r'https://github\.com/([\w.-]+/[\w.-]+)/issues/([1-9][0-9]*)'
ORIGIN_URL = r'(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)([\w.-]+/[\w.-]+)'
CHECKBOX = re.compile(r'^ {0,3}[-+*] +\[[ xX]\] +(.+?)\s*$')
GIT_COMMIT = r'[0-9a-f]{40}(?:[0-9a-f]{24})?'


def envelope(value):
    return isinstance(value, dict) and type(value.get('schema_version')) is int and value['schema_version'] == 1


def run(argv, env, timeout):
    return subprocess.run(argv, capture_output=True, stdin=subprocess.DEVNULL,
                          env=env, timeout=timeout, check=False)


def nonnegative(value):
    return type(value) is int and value >= 0


def context_rows(context):
    result = context['result']
    arrays = [result['entries'], result['candidates'], result.get('pending_corrections', [])]
    check(all(isinstance(items, list) for items in arrays), 'invalid_read_response')
    return [row for items in arrays for row in items]


def read_daily(argv, timeout, task_id, record_ids=()):
    env = {'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8'}
    if record_ids:
        with tempfile.TemporaryDirectory(prefix='aiwb-memory-read-', dir=Path('/tmp').resolve()) as directory:
            request = Path(directory).resolve() / 'request.json'
            with os.fdopen(os.open(request, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w') as stream:
                json.dump({'record_ids': record_ids}, stream)
            proc = run([*argv, '--request', str(request)], env, timeout)
    else:
        proc = run(argv, env, timeout)
    check(len(proc.stdout) <= 262144, 'invalid_read_response')
    value = json.loads(proc.stdout)
    check(envelope(value) and (proc.returncode, value['status']) in
          ((0, 'ok'), (3, 'incomplete'), (2, 'history_not_loaded')), 'invalid_read_response')
    if value['status'] == 'history_not_loaded':
        check(isinstance(value.get('code'), str) and 'context' not in value, 'invalid_read_response')
        return value
    context = value['context']
    check(envelope(context) and context.get('status') == 'ok' and
          nonnegative(context.get('revision')), 'invalid_read_response')
    check(context['task_id'] == task_id, 'context_task_mismatch')
    result = context['result']
    check(result.get('truncated') is (value['status'] == 'incomplete')
          and nonnegative(result.get('omitted_count'))
          and result['truncated'] == (result['omitted_count'] > 0)
          and nonnegative(result.get('candidate_count'))
          and nonnegative(result.get('pending_correction_count', 0))
          and isinstance(result.get('display_name'), str), 'invalid_read_response')
    rows = context_rows(context)
    ids = {canonical_id(row['id']) for row in rows}
    check(len(ids) == len(rows) <= 20, 'invalid_read_response')
    check(not record_ids or (ids.issubset(record_ids) and
          len(rows) + result['omitted_count'] == len(record_ids)), 'record_scope_mismatch')
    check(all(type(row.get('revision')) is int and 0 < row['revision'] <= context['revision']
              and isinstance(row.get('kind'), str) and isinstance(row.get('trust'), str)
              and (row['state'] not in ('retracted', 'stale') or
                   ('text' not in row and 'evidence_refs' not in row)) for row in rows) and
          len(result['display_name']) + sum(len(row.get('text', '')) for row in rows) <= 12000,
          'invalid_read_response')
    return value


def unavailable(exc):
    code = str(exc) if isinstance(exc, BindingError) else 'history_unavailable'
    return {'status': 'history_not_loaded', 'code': code}


def read_history(task, record_ids, *, pin=None):
    try:
        binding, argv = bound_reader(task, pin=pin)
        timeout = binding['timeout_seconds']
        check(type(timeout) is int and 1 <= timeout <= 300, 'invalid_binding')
        timeout = 2 * timeout + 5
        history = read_daily(argv, timeout, task['task_id'])
    except (BindingError, subprocess.TimeoutExpired, *READ_ERRORS) as exc:
        return unavailable(exc), None
    if not record_ids or history['status'] == 'history_not_loaded':
        return history, None

    context = history['context']
    seen = {row['id'] for row in context_rows(context)}
    missing = [item for item in record_ids if item not in seen]
    if not missing:
        return history, None
    try:
        supplement = read_daily(argv, timeout, task['task_id'], missing)
    except (BindingError, subprocess.TimeoutExpired, *READ_ERRORS) as exc:
        supplement = unavailable(exc)
    if (supplement['status'] != 'history_not_loaded' and
            supplement['context']['revision'] != context['revision']):
        return {'status': 'incomplete', 'code': 'context_revision_changed'}, None
    return history, supplement


def decisions(history, supplement):
    context = history.get('context')
    if not context:
        return []
    results = [context['result']]
    if supplement and 'context' in supplement:
        results.append(supplement['context']['result'])
    entries, pending = [], []
    for result in results:
        corrections = result.get('pending_corrections', [])
        if result.get('pending_correction_count', 0) > len(corrections):
            # The omitted branches could concern any visible decision.
            return []
        entries.extend(result['entries'])
        pending.extend(corrections)
        pending.extend(row for row in result['entries'] if row['state'] == 'pending_confirmation')
    disputed = set()
    for row in pending:
        if 'supersedes_id' in row:
            disputed.add(row['supersedes_id'])
        disputed.update(row.get('supersedes_ids', []))
    return [row for row in entries if row['id'] not in disputed and row['state'] == 'current'
            and row['kind'] in ('instruction', 'lesson') and row['trust'] == 'owner_confirmed']


def read_json(path, code):
    check(path.is_absolute() and path.is_file(), code)
    with path.open('rb') as stream:
        raw = stream.read(262145)
    check(len(raw) <= 262144, code)
    result = json.loads(raw)
    check(isinstance(result, dict), code)
    return result


def git(root, *args):
    env = {key: val for key, val in os.environ.items() if not key.startswith('GIT_')}
    proc = run(['git', '--no-optional-locks', '-C', str(root), '-c', 'core.fsmonitor=false', *args], env, 10)
    check(proc.returncode == 0, 'git_unavailable')
    return proc.stdout.decode('utf-8', 'surrogateescape').rstrip('\n')


def observe_project(root, issue_path, *, brief=False):
    check(root.is_absolute() and root.resolve() == Path(git(root, 'rev-parse', '--show-toplevel')).resolve(),
          'project_root_mismatch')
    origins = git(root, 'config', '--local', '--get-all', 'remote.origin.url').splitlines()
    origin = re.fullmatch(ORIGIN_URL, origins[0]) if len(origins) == 1 else None
    check(origin is not None, 'project_origin_unavailable')
    repository = origin.group(1).removesuffix('.git').lower()
    try:
        issue = read_json(issue_path, 'invalid_issue')
        url = re.fullmatch(ISSUE_URL, issue['html_url'])
        body = issue['body']
        if brief:
            check('state' in issue, 'invalid_issue')
    except READ_ERRORS as exc:
        if not brief:
            raise
        raise BindingError('invalid_issue') from exc
    check(url is not None and type(issue.get('number')) is int and int(url.group(2)) == issue['number']
          and isinstance(issue.get('title'), str) and issue['title'].strip()
          and issue.get('state') in ('open', 'closed')
          and (body is None or isinstance(body, str)), 'invalid_issue')
    check(url.group(1).lower() == repository, 'issue_repository_mismatch')
    body = body or ''
    project = {'repository': repository, 'issue_url': issue['html_url'], 'issue_number': issue['number'],
               'issue_body_sha256': hashlib.sha256(body.encode()).hexdigest(), 'issue_state': issue['state']}
    goal = {'title': issue['title'], 'body': body, 'source_ref': project['issue_url']}
    return project, goal


def criteria(body):
    found = {}
    fence = ''
    for line in body.splitlines():
        marker = re.match(r'^ {0,3}(`{3,}|~{3,})(.*)$', line)
        if marker:
            if not fence:
                fence = marker[1]
            elif marker[1].startswith(fence) and not marker[2].strip():
                fence = ''
        match = CHECKBOX.fullmatch(line) if not fence else None
        if match and (assertion := match[1].strip()):
            key = hashlib.sha256(assertion.encode()).hexdigest()
            found[key] = {'id': key, 'assertion': assertion, 'status': 'pending', 'evidence_refs': []}
    return list(found.values())


def machine_checks(path, task, project, goal, candidate, *, scope, run_id=None):
    if not candidate['clean']:
        return {}, 'candidate_unverified', None
    if path is None:
        return {}, 'machine_evidence_missing', None
    try:
        value = read_json(path, 'invalid_machine_evidence')
        check(envelope(value), 'invalid_machine_evidence')
        check(run_id is None or value.get('run_id') == run_id, 'machine_scope_mismatch')
        check(value['task_id'] == task['task_id'] and value['issue_url'] == project['issue_url'],
              'machine_scope_mismatch')
        check(value['issue_body_sha256'] == project['issue_body_sha256'] and
              value['issue_title'] == goal['title'], 'issue_contract_changed')
        check(value['candidate'] == candidate['commit'], 'candidate_changed')
        if 'branch' in candidate and 'branch' in value:
            check(value['branch'] == candidate['branch'], 'branch_changed')
        rows = value['checks']
        check(isinstance(rows, list) and len(rows) <= 1000, 'invalid_machine_evidence')
        checks = {}
        for row in rows:
            key, status, refs = row['id'], row['status'], row['evidence_refs']
            check(isinstance(key, str) and re.fullmatch(r'[0-9a-f]{64}', key)
                  and key not in checks and status in ('pass', 'fail')
                  and isinstance(refs, list) and 1 <= len(refs) <= 20
                  and all(isinstance(ref, str) and ref.strip() for ref in refs), 'invalid_machine_evidence')
            checks[key] = {'status': status, 'evidence_refs': refs}
    except (BindingError, *READ_ERRORS) as exc:
        reason = str(exc) if isinstance(exc, BindingError) else 'invalid_machine_evidence'
        return {}, reason, None
    from brief import ScopeMismatch, verify_rows
    # Check before projecting the rows. A reference outside the preview still matters.
    expected = dict(scope, branch=candidate['branch'], repository=project['repository'],
                    issue_url=project['issue_url'], issue_body_sha256=project['issue_body_sha256'],
                    issue_title=goal['title'], issue_number=project['issue_number'])
    if 'run_id' in value:
        expected['run_id'] = value['run_id']  # Already matched to the checkpoint if supplied.
    writes = value.get('pending_writes')
    try:
        verify_rows([value, *rows], expected)
        if writes is not None:
            verify_rows(writes, expected)
    except ScopeMismatch as exc:
        raise BindingError(str(exc)) from exc
    return checks, 'machine_check_missing', writes


def observe_candidate(root, *, with_branch=False):
    args = ('rev-parse', '--verify', 'HEAD^{commit}')
    if with_branch:
        args = ('rev-parse', 'HEAD^{commit}', '--symbolic-full-name', 'HEAD')
    first = git(root, *args)
    # Same guard as delivery_check.observe_checkout, also in standalone installations.
    entries = git(root, 'ls-files', '-v', '-z').split('\0')
    hidden = any(item.startswith('S') or item[:1].islower() for item in entries)
    status = git(root, 'status', '--porcelain=v1', '--untracked-files=normal', '--ignore-submodules=none')
    last = git(root, *args)
    result = {'clean': not hidden and not status and first == last}
    if with_branch:
        last, branch = last.splitlines()
        check(0 < len(branch) <= 512, 'git_unavailable')
        result['branch'] = branch
    check(re.fullmatch(GIT_COMMIT, last) is not None, 'git_unavailable')
    return dict(result, commit=last)


def public_task(task):
    return {key: task[key] for key in ('task_id', 'name', 'description')}


def compact(scope, result, status, history, writes):
    from brief import ScopeMismatch, build_brief

    facts = dict(scope, goal=result['goal']['title'], source_ref=result['goal']['source_ref'],
                 decisions=[dict(row, source_ref=row['id']) for row in result['decisions']],
                 checks=result['unresolved'] + result['verified'], pending_writes=writes)
    try:
        brief = build_brief(**scope, facts=facts)
    except ScopeMismatch as exc:
        raise BindingError(str(exc)) from exc
    brief.update(status=status, clean=result['candidate']['clean'], branch=result['candidate']['branch'],
                 issue_state=result['project']['issue_state'])
    if 'code' in history:
        brief['history_code'] = history['code'][:128]
    if 'context' in history:
        brief['revision'] = history['context']['revision']
    for key, block in (('history', history), ('supplement', result.get('supplement', {}))):
        data = block.get('context', {}).get('result', {})
        if data.get('omitted_count'):
            brief['omissions'][key] = data['omitted_count']
        if data.get('pending_correction_count'):
            brief['omissions'][key + '_disputes'] = data['pending_correction_count']
    if (status == 'incomplete' or any(k.endswith('_disputes') for k in brief['omissions'])) and writes == []:
        brief['next_step'] = dict(action='verify_decisions', target=scope['task_id'])
    return brief


def trusted_project(project, root):
    """Repair only a missing repeated suffix under a separately selected checkout."""
    check(root.is_absolute() and root.is_dir() and project.is_absolute(), 'project_root_mismatch')
    if project == root:
        return root
    check(not os.path.lexists(project) and project.is_relative_to(root), 'project_root_mismatch')
    suffix = project.relative_to(root).parts
    check(suffix and '..' not in suffix and root.parts[-len(suffix):] == suffix,
          'project_root_mismatch')
    check(not os.path.lexists(root / suffix[0]), 'project_root_mismatch')
    return root


def recovery(code):
    if code in ('project_root_mismatch', 'git_unavailable'):
        return 'verify_project_root'
    if code in ('project_origin_unavailable', 'issue_repository_mismatch', 'task_project_mismatch'):
        return 'verify_repository'
    if code in ('invalid_issue', 'issue_contract_changed'):
        return 'verify_issue_source'
    if code == 'invalid_machine_evidence':
        return 'verify_check_source'
    if code in ('branch_changed', 'candidate_changed', 'candidate_unverified'):
        return 'verify_candidate'
    return 'verify_task_binding'


def named_task(args):
    try:
        reply = lookup(args.index, args.name, include_project=args.project is not None)
    except READ_ERRORS:
        error = {'status': 'error', 'code': 'task_index_unavailable_or_invalid'}
        if args.brief:
            # Repository facts only. No task association, binding, checks or history.
            canonical_id(args.task_id)
            project, goal = observe_project(args.project, args.issue, brief=True)
            candidate = observe_candidate(args.project, with_branch=True)
            check(len(project['issue_url']) <= 512, 'invalid_issue')
            error['project_snapshot'] = dict(project=project['repository'], source_ref=goal['source_ref'],
                                             goal=goal['title'][:240], candidate=candidate['commit'],
                                             branch=candidate['branch'], clean=candidate['clean'])
            error['next_step'] = dict(action='verify_task_binding', target=project['issue_url'])
        return error
    if reply['status'] == 'not_found':
        if args.brief:
            return {'status': 'not_found', 'matches': []}
        return {key: reply[key] for key in ('status', 'matches', 'registered_names')}
    matches = reply.get('matches', [])
    if args.task_id:
        matches = [task for task in matches if task['task_id'] == canonical_id(args.task_id)]
    if len(matches) != 1:
        return {'status': 'choose' if matches else 'not_found', 'matches': [public_task(task) for task in matches]}
    return matches[0]


def resume(args):
    if args.trusted_root:
        args.project = trusted_project(args.project, args.trusted_root)
    run_id = None
    if args.binding is not None:
        # Explicit bindings have no name lookup. The project owns the task association.
        checkpoint = read_json(args.checkpoint, 'invalid_checkpoint')
        run_id = checkpoint.get('run_id')
        check(envelope(checkpoint) and isinstance(run_id, str) and run_id.strip()
              and checkpoint.get('task_id') == canonical_id(args.task_id), 'invalid_checkpoint')
        task = dict(task_id=args.task_id, binding=args.binding, name=args.task_id, description='',
                    issue_url=checkpoint['project']['issue_url'])
    else:
        task = named_task(args)
        if 'binding' not in task:
            return task
    result = {'task': public_task(task), 'verified': [], 'unresolved': [], 'decisions': []}
    if args.project:
        project, goal = observe_project(args.project, args.issue, brief=args.brief)
        issue_url = task.get('issue_url')
        association = re.fullmatch(ISSUE_URL, issue_url) if isinstance(issue_url, str) else None
        check(association is not None, 'task_project_association_unavailable')
        check((association[1].lower(), int(association[2])) ==
              (project['repository'], project['issue_number']), 'task_project_mismatch')
        result.update(project=project, goal=goal)
        if run_id is not None:
            repo = project['repository']
            check(checkpoint['project']['repository'] == repo and
                  checkpoint['repositories'][repo] == str(args.project.resolve()), 'task_project_mismatch')
            check(checkpoint['project']['issue_body_sha256'] == project['issue_body_sha256'],
                  'issue_contract_changed')
    history, supplement = read_history(task, args.record_id, pin=args.package_pin)
    result['decisions'] = decisions(history, supplement)
    status = history['status']
    if supplement is not None:
        result['supplement'] = supplement
        if supplement['status'] != 'ok':
            status = 'incomplete'
    if args.project:
        candidate = observe_candidate(args.project, with_branch=True)
        scope = dict(task_id=task['task_id'], project=project['repository'], candidate=candidate['commit'])
        evidence = None if run_id is not None and status == 'history_not_loaded' else args.checks
        checks, pending_reason, writes = machine_checks(
            evidence, task, project, goal, candidate, scope=scope, run_id=run_id)
        result['candidate'] = candidate
        assertions = criteria(goal['body'])
        if not assertions:
            result['verification'] = 'issue_criteria_missing'
        for item in assertions:
            review = checks.get(item['id'], {'reason': pending_reason})
            item.update(review)
            result['verified' if item['status'] == 'pass' else 'unresolved'].append(item)
        if args.brief or run_id is not None:
            brief = compact(scope, result, status, history, writes)
            if pending_reason in ('candidate_changed', 'candidate_unverified', 'branch_changed',
                                  'issue_contract_changed', 'machine_scope_mismatch', 'invalid_machine_evidence'):
                brief['recovery'] = recovery(pending_reason)
            if run_id is not None:
                brief['run_id'] = run_id
                result['checkpoint'] = dict(run_id=run_id, branch=candidate['branch'],
                                            next_step=brief['next_step'])
            if args.brief:
                return brief
        del candidate['branch']  # Preserve the full resume export's candidate shape.
    return {**result, 'status': status, 'history': history}


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    selection = parser.add_mutually_exclusive_group(required=True)
    selection.add_argument('--name')
    selection.add_argument('--binding')
    parser.add_argument('--package-pin')
    parser.add_argument('--checkpoint', type=Path)
    parser.add_argument('--task-id')
    parser.add_argument('--index', type=Path, default=Path.home() / '.local/share/memorynexus/task-index.json')
    parser.add_argument('--project', type=Path)
    parser.add_argument('--trusted-root', type=Path, help='independently selected checkout for --brief')
    parser.add_argument('--issue', type=Path)
    parser.add_argument('--checks', type=Path)
    parser.add_argument('--brief', action='store_true', help='bounded read-only project handoff')
    parser.add_argument('--record-id', action='append', default=[])
    args = parser.parse_args()
    if args.binding is not None:
        if not (args.project and args.package_pin and args.checkpoint):
            parser.error('--binding requires --project, --package-pin and --checkpoint')
    elif args.package_pin is not None or args.checkpoint is not None:
        parser.error('--package-pin and --checkpoint require --binding')
    if args.trusted_root and not args.brief:
        parser.error('--trusted-root requires --brief')
    if (args.brief or args.project or args.issue or args.checks) and not (args.project and args.issue and args.task_id):
        parser.error('--project, --issue and --task-id are required together for project resume')
    try:
        check(len(set(args.record_id)) == len(args.record_id) <= 20, 'invalid_record_ids')
        for item in args.record_id:
            canonical_id(item)
        result = resume(args)
    except (BindingError, subprocess.TimeoutExpired, *READ_ERRORS) as exc:
        code = str(exc) if isinstance(exc, BindingError) else 'resume_input_unavailable_or_invalid'
        result = {'status': 'error', 'code': code}
        if args.brief:
            result['next_step'] = dict(action=recovery(code), target=args.task_id)
    print(json.dumps({'schema_version': 1, **result}, ensure_ascii=True, separators=(',', ':')))
    return {'error': 2, 'history_not_loaded': 2, 'incomplete': 3}.get(result['status'], 0)


if __name__ == '__main__':
    raise SystemExit(main())
