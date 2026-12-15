import hashlib
import json
import os
from pathlib import Path
import runpy
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid


SCRIPT = Path(__file__).resolve().parents[1] / 'scripts/resume.py'
A = '10000000-0000-4000-8000-000000000001'
B = '20000000-0000-4000-8000-000000000001'
ASSERTION = 'The current candidate produces the required artifact'
HELPER = """
import json, sys
from pathlib import Path
assert sys.flags.isolated and sys.flags.no_site and sys.dont_write_bytecode
assert sys.argv[1:3] == ['read', '--binding']
binding = Path(sys.argv[3])
prefix = binding.with_suffix('')
if len(sys.argv) == 6:
    assert sys.argv[4] == '--request'
    private = Path(sys.argv[5])
    assert private.stat().st_mode & 0o777 == 0o600
    assert private.parent.stat().st_mode & 0o777 == 0o700
    req = json.loads(private.read_bytes())
    assert set(req) == {'record_ids'}
    assert 0 < len(req['record_ids']) <= 20
    reply = prefix.with_suffix('.exact.json').read_bytes()
else:
    assert len(sys.argv) == 4
    req = {'limit': 20}
    reply = prefix.with_suffix('.read.json').read_bytes()
with prefix.with_suffix('.calls').open('a') as log:
    log.write(json.dumps({'request': req, 'stdout_bytes': len(reply)}) + '\\n')
sys.stdout.buffer.write(reply)
sys.exit({'ok': 0, 'incomplete': 3, 'history_not_loaded': 2}[json.loads(reply)['status']])
"""


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False) + '\n', encoding='utf-8')
    path.chmod(0o600)
    return path


def row(text, number, *, kind='instruction', trust='owner_confirmed', state='current'):
    record_id = str(uuid.UUID(int=number))
    return {'id': record_id, 'revision': number, 'kind': kind, 'trust': trust, 'state': state,
            'run_id': str(uuid.UUID(int=999)), 'occurred_at': '2026-01-01T00:00:00Z',
            'client': 'codex', 'source_ids': [], 'text': text,
            'evidence_refs': [{'path': f'reports/{record_id}.json'}]}


def daily_reply(task_id, entries, *, candidates=(), pending=(), omitted=0, revision=100):
    result = {'display_name': 'Example task', 'entries': entries, 'candidates': list(candidates),
              'candidate_count': len(candidates), 'omitted_count': omitted, 'truncated': omitted > 0}
    if pending:
        result.update(pending_corrections=list(pending), pending_correction_count=len(pending))
    response = {'schema_version': 1, 'status': 'incomplete' if omitted else 'ok',
                'context': {'schema_version': 1, 'status': 'ok', 'task_id': task_id,
                            'revision': revision, 'result': result}}
    if pending:
        response['correction_notice'] = 'Two branches await the owner'
    return response


class ResumeTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.home = self.root / 'home'
        self.home.mkdir(mode=0o700)
        self.env = {'HOME': str(self.home), 'PATH': os.environ['PATH'],
                    'GIT_CONFIG_NOSYSTEM': '1', 'GIT_CONFIG_GLOBAL': os.devnull}
        git = shutil.which('git')
        self.assertIsNotNone(git)
        bin_dir = self.root / 'bin'
        bin_dir.mkdir()
        self.git_log = self.root / 'git.calls'
        shim = bin_dir / 'git'
        shim.write_text(
            '#!/bin/sh\n'
            f'exec {shlex.quote(sys.executable)} -B -c '
            + shlex.quote(
                "import json, subprocess, sys; "
                "p = subprocess.run(sys.argv[1:], capture_output=True); "
                "open(" + repr(str(self.git_log)) + ", 'a').write(json.dumps({"
                "'argv': sys.argv[2:], 'stdout_bytes': len(p.stdout)}) + chr(10)); "
                "sys.stdout.buffer.write(p.stdout); sys.stderr.buffer.write(p.stderr); sys.exit(p.returncode)"
            )
            + ' ' + shlex.quote(git) + ' "$@"\n'
        )
        shim.chmod(0o700)
        self.env['PATH'] = str(bin_dir) + os.pathsep + self.env['PATH']
        self.index = self.home / '.local/share/memorynexus/task-index.json'
        self.index.parent.mkdir(parents=True, mode=0o700)
        self.package = self.root / 'package'
        self.package.mkdir()
        (self.package / 'daily.py').write_text(HELPER)
        inventory = [{'path': 'daily.py', 'sha256': hashlib.sha256(HELPER.encode()).hexdigest()}]
        digest = hashlib.sha256(json.dumps(inventory, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
        tasks = []
        binary = self.root / 'fixture-cli'
        binary.write_text('#!/bin/sh\nexit 1\n')
        binary.chmod(0o700)
        # The runner's interpreter may be group-writable. Own the fixture pin.
        self.python = bin_dir / 'fixture-python'
        self.python.write_text(f'#!/bin/sh\nexec {shlex.quote(sys.executable)} "$@"\n')
        self.python.chmod(0o700)
        for label, task_id in (('A', A), ('B', B)):
            memory_root = self.root / f'task-root-{label}'
            memory_root.mkdir(mode=0o700)
            config = write_json(memory_root / '.memorynexus.json', {
                'schema_version': 1, 'task_id': task_id, 'ledger_env': 'MEMORYNEXUS_TASK_LEDGER'})
            ledger = write_json(self.home / f'{label}.ledger.fixture', {'task_id': task_id})
            state = self.root / f'state-{label}'
            state.mkdir(mode=0o700)
            bind = write_json(self.home / f'{label}.binding.json',
                              {'schema_version': 1, 'task_id': task_id,
                               'python': str(self.python), 'package': str(self.package),
                               'package_sha256': digest, 'timeout_seconds': 5,
                               'config': str(config), 'task_root': str(memory_root),
                               'binary': str(binary), 'binary_sha256': hashlib.sha256(binary.read_bytes()).hexdigest(),
                               'ledger': str(ledger), 'state_root': str(state), 'client': 'codex', 'copies': []})
            tasks.append({'task_id': task_id, 'name': f'Task {label}', 'aliases': ['Both'],
                          'description': f'Project {label}', 'binding': str(bind),
                          'issue_url': f'https://github.com/example/service-{label.lower()}/issues/42'})
            write_json(bind.with_suffix('').with_suffix('.read.json'), daily_reply(
                task_id, [row(f'Current decision {label}', 1),
                          row('OLD REPORT: all checks passed', 2, kind='execution')]))
        write_json(self.index, {'schema_version': 1, 'tasks': tasks})

    def test_explicit_binding_keeps_native_package_layout(self):
        runtime = runpy.run_path(str(SCRIPT.with_name('binding_runtime.py')))
        parent = self.package / 'integrations/task-memory'
        entry = parent / 'memorynexus-task-memory/SKILL.md'
        protocol = parent / 'PROTOCOL.md'
        interface = entry.parent / 'references/daily-interface.md'
        interface.parent.mkdir(parents=True)
        entry.write_text('---\nname: memorynexus-task-memory\ndescription: Existing binding\n---\n'
                         '[protocol](../PROTOCOL.md) [daily](references/daily-interface.md)')
        protocol.write_text('Protocol v1')
        interface.write_text('Use the pinned helper')
        binding = self.home / 'A.binding.json'
        task = {'task_id': A, 'binding': str(binding)}

        def repin():
            inventory = [{'path': p.relative_to(self.package).as_posix(),
                          'sha256': hashlib.sha256(p.read_bytes()).hexdigest()}
                         for p in sorted(self.package.rglob('*')) if p.is_file()]
            raw = json.dumps(inventory, separators=(',', ':'), sort_keys=True).encode()
            pin = hashlib.sha256(raw).hexdigest()
            write_json(binding, dict(json.loads(binding.read_bytes()), package_sha256=pin))
            return pin

        pin = repin()
        self.index.unlink()  # No name lookup, rebinding or implicit history read.
        result = runtime['bound_entry'](task, pin=pin)
        self.assertEqual(result, (entry, protocol, interface))
        self.assertEqual([p.read_text() for p in result[1:]], ['Protocol v1', 'Use the pinned helper'])
        self.assertFalse(self.index.exists())
        self.assertFalse(list(self.home.glob('*.calls')))
        with self.assertRaisesRegex(runtime['BindingError'], 'binding_task_mismatch'):
            runtime['bound_entry'](dict(task, task_id=B), pin=pin)
        protocol.write_text('Different package')
        with self.assertRaisesRegex(runtime['BindingError'], 'invalid_package_pin'):
            runtime['bound_entry'](task, pin=pin)
        repin()  # Even a self-consistent replacement cannot supply its own trusted pin.
        with self.assertRaisesRegex(runtime['BindingError'], 'invalid_package_pin'):
            runtime['bound_entry'](task, pin=pin)
        for missing in (protocol, interface, entry):
            original = missing.read_bytes()
            missing.unlink()
            with self.assertRaisesRegex(runtime['BindingError'], 'missing_native_resource'):
                runtime['bound_entry'](task, pin=repin())
            missing.write_bytes(original)

    def git(self, path, *args):
        return subprocess.check_output(['git', '-C', str(path), *args], env=self.env,
                                       stderr=subprocess.PIPE, text=True).strip()

    def project(self, label):
        repo = self.root / f'repo-{label}'
        repo.mkdir()
        self.git(repo, 'init', '-q')
        self.git(repo, 'remote', 'add', 'origin', f'https://github.com/example/service-{label.lower()}.git')
        (repo / 'artifact.txt').write_text(f'{label} artifact')
        self.git(repo, 'add', 'artifact.txt')
        self.commit(repo, 'Initial candidate')
        issue_url = f'https://github.com/example/service-{label.lower()}/issues/42'
        issue = {'html_url': issue_url, 'number': 42, 'title': f'Goal {label}', 'state': 'open',
                 'body': f'Produce artifact {label}.\n\n- [x] {ASSERTION}'}
        return repo, write_json(self.home / f'{label}.issue.json', issue)

    def commit(self, repo, message):
        self.git(repo, '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.test',
                 'commit', '-qm', message)
        return self.git(repo, 'rev-parse', 'HEAD')

    def args(self, label, repo, issue):
        return ('--name', f'Task {label}', '--task-id', A if label == 'A' else B,
                '--project', str(repo), '--issue', str(issue))

    def checks(self, repo, issue_path, *, task_id=A, status='pass', candidate=None):
        issue = json.loads(issue_path.read_bytes())
        return write_json(self.home / 'checks.json', {
            'schema_version': 1, 'task_id': task_id, 'issue_url': issue['html_url'],
            'issue_title': issue['title'],
            'issue_body_sha256': hashlib.sha256(issue['body'].encode()).hexdigest(),
            'candidate': candidate or self.git(repo, 'rev-parse', 'HEAD'),
            'checks': [{'id': hashlib.sha256(ASSERTION.encode()).hexdigest(),
                        'status': status, 'evidence_refs': ['reports/actual-check.json']}],
        })

    def invoke(self, *args, cwd=None, code=0):
        process = subprocess.run([sys.executable, '-B', str(SCRIPT), *args],
                                 cwd=cwd or self.root, env=self.env, capture_output=True)
        self.assertEqual(process.returncode, code, process.stderr.decode() + process.stdout.decode())
        return json.loads(process.stdout)

    def response(self, label, value, *, exact=False):
        return write_json(self.home / f'{label}.{"exact" if exact else "read"}.json', value)

    def calls(self, label):
        path = self.home / f'{label}.calls'
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def test_project_restore_after_switch_and_restart_reads_only_selected_current_context(self):
        repo_a, issue_a = self.project('A')
        repo_b, issue_b = self.project('B')
        self.git_log.unlink()
        def private_inputs():
            return {path: path.read_bytes() for path in self.home.rglob('*')
                    if path.is_file() and path.suffix != '.calls'}
        before = private_inputs()
        a = self.invoke(*self.args('A', repo_a, issue_a))
        b = self.invoke(*self.args('B', repo_b, issue_b))
        resumed = self.invoke(*self.args('A', repo_a, issue_a), cwd=repo_b)
        calls = [json.loads(line) for line in self.git_log.read_text().splitlines()]
        self.assertEqual(len(calls), 18)
        self.assertEqual(sum(c['argv'][-3:] == ['ls-files', '-v', '-z'] for c in calls), 3)
        self.assertEqual(private_inputs(), before)
        self.assertTrue(all(not list((self.root / f'state-{label}').iterdir()) for label in ('A', 'B')))
        if os.environ.get('AIWB_REPORT_RESUME_SIZES') == '1':
            print(json.dumps({
                'case': 'A, B, new process A', 'index_bytes_per_resume': self.index.stat().st_size,
                'resume_A_binding_bytes': (self.home / 'A.binding.json').stat().st_size,
                'resume_A_issue_bytes': issue_a.stat().st_size,
                'resume_A_git_reads': len(calls[-6:]),
                'resume_A_git_stdout_bytes': sum(item['stdout_bytes'] for item in calls[-6:]),
                'resume_A_daily_reads': self.calls('A')[-1:],
                'resume_A_rows': len(resumed['history']['context']['result']['entries']),
            }))
        self.assertEqual(a, resumed)
        self.assertEqual(resumed['task']['task_id'], A)
        self.assertEqual(resumed['goal']['title'], 'Goal A')
        self.assertEqual(resumed['decisions'][0]['text'], 'Current decision A')
        self.assertTrue(resumed['decisions'][0]['evidence_refs'])
        self.assertEqual(resumed['candidate'], {'commit': self.git(repo_a, 'rev-parse', 'HEAD'), 'clean': True})
        self.assertEqual(resumed['verified'], [])
        self.assertEqual(resumed['unresolved'][0]['assertion'], ASSERTION)
        self.assertEqual(resumed['unresolved'][0]['status'], 'pending')
        self.assertEqual(b['task']['task_id'], B)
        self.assertNotIn('Current decision B', json.dumps(resumed))
        self.assertNotIn('authorization', resumed)
        self.assertEqual([call['request'] for call in self.calls('A')], [{'limit': 20}, {'limit': 20}])
        self.assertEqual([call['request'] for call in self.calls('B')], [{'limit': 20}])


    def test_group_writable_python_pin_is_rejected_before_read(self):
        self.python.chmod(0o775)
        result = self.invoke('--name', 'Task A', code=2)
        self.assertEqual(result['history']['code'], 'invalid_python_pin')
        self.assertEqual(self.calls('A'), [])

    def test_same_name_requires_a_choice_before_loading_any_binding(self):
        result = self.invoke('--name', 'Both')
        self.assertEqual(result['status'], 'choose')
        self.assertEqual([item['task_id'] for item in result['matches']], [A, B])
        self.assertTrue(all(set(item) == {'task_id', 'name', 'description'} for item in result['matches']))
        self.assertEqual(self.calls('A') + self.calls('B'), [])
        selected = self.invoke('--name', 'Both', '--task-id', B)
        self.assertEqual(selected['task']['task_id'], B)
        self.assertEqual(self.calls('A'), [])

    def test_foreign_project_and_foreign_runtime_task_never_supply_history(self):
        repo, _ = self.project('A')
        _, foreign = self.project('B')
        wrong_project = self.invoke(*self.args('A', repo, foreign), code=2)
        self.assertEqual(wrong_project['code'], 'issue_repository_mismatch')
        self.assertEqual(self.calls('A') + self.calls('B'), [])
        self.response('A', daily_reply(B, [row('Foreign body', 7)]))
        wrong_task = self.invoke('--name', 'Task A', code=2)
        self.assertEqual(wrong_task['history']['code'], 'context_task_mismatch')
        self.assertNotIn('Foreign body', json.dumps(wrong_task))

    def test_task_catalog_binds_project_and_issue_before_opening_history(self):
        repo, issue = self.project('A')
        mismatched = self.invoke(*self.args('B', repo, issue), code=2)
        self.assertEqual(mismatched['code'], 'task_project_mismatch')
        self.assertEqual(self.calls('B'), [])
        wrong_issue = json.loads(issue.read_bytes())
        wrong_issue.update(number=43, html_url=wrong_issue['html_url'].replace('/42', '/43'))
        alternate = write_json(self.home / 'alternate.issue.json', wrong_issue)
        mismatched = self.invoke(*self.args('A', repo, alternate), code=2)
        self.assertEqual(mismatched['code'], 'task_project_mismatch')
        self.assertEqual(self.calls('A'), [])

        catalog = json.loads(self.index.read_bytes())
        for invalid in (None, 'https://example.invalid/service-a/issues/42'):
            with self.subTest(association=invalid):
                task = catalog['tasks'][0]
                if invalid:
                    task['issue_url'] = invalid
                else:
                    task.pop('issue_url')
                write_json(self.index, catalog)
                blocked = self.invoke(*self.args('A', repo, issue), code=2)
                self.assertEqual(blocked['code'], 'task_project_association_unavailable')
                self.assertEqual(self.calls('A'), [])
        catalog['tasks'][0].pop('issue_url')
        write_json(self.index, catalog)
        self.assertEqual(self.invoke('--name', 'Task A')['decisions'][0]['text'], 'Current decision A')

    def test_exact_pending_correction_keeps_the_disputed_instruction_out_of_decisions(self):
        disputed = row('Disputed instruction', 3)
        confirmed = row('Unrelated confirmed instruction', 4)
        proposal = row('Pending instruction', 5, state='pending_confirmation')
        proposal['supersedes_id'] = disputed['id']
        self.response('A', daily_reply(A, [disputed, confirmed], omitted=1))
        self.response('A', daily_reply(A, [], pending=[proposal]), exact=True)
        resumed = self.invoke('--name', 'Task A', '--record-id', proposal['id'], code=3)
        self.assertEqual([item['id'] for item in resumed['decisions']], [confirmed['id']])
        self.assertEqual(resumed['supplement']['context']['result']['pending_corrections'], [proposal])

    def test_bounded_read_keeps_corrections_and_withdrawals_distinct(self):
        current = row('Corrected decision', 3)
        current['supersedes_id'] = str(uuid.UUID(int=2))
        competing = row('Decision still disputed', 4)
        corrections = [row(f'Proposal {number}', number, state='pending_confirmation')
                       for number in (5, 6)]
        for number, item in enumerate(corrections, 30):
            item.update(supersedes_id=competing['id'], origin_device=str(uuid.UUID(int=number)))
        self.response('A', daily_reply(A, [current, competing], pending=corrections, omitted=1))
        tombstone = row('must never be available', 1, state='retracted')
        del tombstone['text'], tombstone['evidence_refs']
        self.response('A', daily_reply(A, [tombstone]), exact=True)
        result = self.invoke('--name', 'Task A', '--record-id', tombstone['id'], code=3)
        self.assertEqual([item['text'] for item in result['decisions']], ['Corrected decision'])
        context = result['history']['context']['result']
        self.assertEqual(context['omitted_count'], 1)
        self.assertEqual(context['pending_corrections'], corrections)
        recovered = result['supplement']['context']['result']['entries'][0]
        self.assertEqual(recovered['state'], 'retracted')
        self.assertNotIn('text', recovered)
        self.assertEqual([item['request'] for item in self.calls('A')],
                         [{'limit': 20}, {'record_ids': [tombstone['id']]}])
        if os.environ.get('AIWB_REPORT_RESUME_SIZES') == '1':
            print(json.dumps({'case': 'bounded current plus exact record', 'daily_reads': self.calls('A'),
                              'visible_rows': 5, 'omitted_rows': context['omitted_count']}))

    def test_racing_supplement_cannot_reuse_a_previous_revision(self):
        old = row('Old current decision', 2)
        self.response('A', daily_reply(A, [old], revision=7))
        self.response('A', daily_reply(A, [], omitted=1, revision=8), exact=True)
        resumed = self.invoke('--name', 'Task A', '--record-id', str(uuid.UUID(int=3)), code=3)
        self.assertEqual(resumed['history']['code'], 'context_revision_changed')
        self.assertNotIn('Old current decision', json.dumps(resumed))

    def test_exact_read_cannot_return_an_unrequested_record(self):
        unexpected = row('Unrequested record body', 9)
        self.response('A', daily_reply(A, [unexpected]), exact=True)
        result = self.invoke('--name', 'Task A', '--record-id', str(uuid.UUID(int=8)), code=3)
        self.assertEqual(result['supplement']['code'], 'record_scope_mismatch')
        self.assertNotIn('Unrequested record body', json.dumps(result))
        self.assertEqual(result['decisions'][0]['text'], 'Current decision A')

    def test_hidden_index_cannot_restore_full_or_brief_pass(self):
        repo, issue = self.project('A')
        args = (*self.args('A', repo, issue), '--checks', str(self.checks(repo, issue)))
        path = repo / 'artifact.txt'
        for flag in ('assume-unchanged', 'skip-worktree'):
            self.git(repo, 'update-index', '--' + flag, path.name)
            path.write_text('B artifact')
            self.assertEqual(self.git(repo, 'status', '--porcelain'), '')
            before = (repo / '.git/index').read_bytes()
            full = self.invoke(*args)
            self.assertEqual(full['verified'], [])
            self.assertEqual(full['unresolved'][0]['reason'], 'candidate_unverified')
            brief = self.invoke(*args, '--brief')
            self.assertFalse(brief['clean'])
            self.assertEqual(brief['recovery'], 'verify_candidate')
            self.assertEqual((repo / '.git/index').read_bytes(), before)
            path.write_text('A artifact')
            self.git(repo, 'update-index', '--no-' + flag, path.name)
        self.assertTrue(self.invoke(*args)['verified'])

    def test_full_repair_cannot_reuse_another_branch_or_task(self):
        repo, issue = self.project('A')
        checks = self.checks(repo, issue, status='fail')
        report = json.loads(checks.read_bytes())
        args = (*self.args('A', repo, issue), '--checks', str(checks))
        write_json(checks, dict(report, branch='refs/heads/old'))
        stale = self.invoke(*args)
        self.assertEqual(stale['unresolved'][0]['reason'], 'branch_changed')
        self.assertNotIn('actual-check', json.dumps(stale))
        report['checks'][0]['task_id'] = B
        write_json(checks, report)
        mismatch = self.invoke(*args, code=2)
        self.assertNotIn('actual-check', json.dumps(mismatch))

    def bound_fixture(self):
        self.env['PATH'] = os.environ['PATH']  # This matrix needs real Git, not call counting.
        self.index.unlink()
        parent = self.package / 'integrations/task-memory'
        entry = parent / 'memorynexus-task-memory'
        (entry / 'references').mkdir(parents=True)
        for path in (parent / 'PROTOCOL.md', entry / 'SKILL.md', entry / 'references/daily-interface.md'):
            path.write_text('Synthetic protocol fixture')
        runtime = runpy.run_path(str(SCRIPT.with_name('binding_runtime.py')))
        pin = runtime['package_digest'](self.package)
        repo, issue = self.project('A')
        checks = self.checks(repo, issue, status='fail')
        report = dict(json.loads(checks.read_bytes()), run_id='run-A', pending_writes=[])
        write_json(checks, report)

        def select(label, task_id, number):
            binding = self.home / f'{label}.binding.json'
            write_json(binding, dict(json.loads(binding.read_bytes()), package_sha256=pin))
            url = f'https://github.com/example/service-a/issues/{number}'
            source = write_json(self.home / f'issue-{label}', dict(json.loads(issue.read_bytes()), number=number,
                                                                   html_url=url, title=f'Goal {label}'))
            record = write_json(self.home / f'run-{label}', dict(
                schema_version=1, task_id=task_id, run_id=f'run-{label}',
                project=dict(repository='example/service-a', issue_url=url,
                             issue_body_sha256=report['issue_body_sha256']),
                repositories={'example/service-a': str(repo)}))
            return ['--binding', str(binding), '--task-id', task_id, '--package-pin', pin,
                    '--project', str(repo), '--issue', str(source), '--checkpoint', str(record)]

        a, b = select('A', A, 42), select('B', B, 43)
        a.extend(['--checks', str(checks)])
        return repo, a, b, checks, report

    def test_bound_checkpoint_restart_uses_only_the_selected_native_reader(self):
        repo, a, b, checks, report = self.bound_fixture()
        first = self.invoke(*a, '--brief')
        other = self.invoke(*b, '--brief')
        last = self.invoke(*a, '--brief', cwd=repo)
        self.assertEqual(first, last)
        self.assertEqual(last['next_step']['action'], 'inspect_failure')
        self.assertEqual(other['next_step']['action'], 'inspect_run_record')
        self.assertEqual(last['decisions'][0]['text'], 'Current decision A')
        self.assertEqual(other['decisions'][0]['text'], 'Current decision B')
        self.assertNotIn('decision B', json.dumps(last))
        self.assertEqual([len(self.calls(n)) for n in 'AB'], [2, 1])
        self.assertFalse(self.index.exists())

        for option, bad in (('--binding', b[1]), ('--package-pin', '0' * 64),
                            ('--checkpoint', b[-1]), ('--issue', b[9]),
                            ('--checkpoint', str(self.home / 'missing'))):
            args = list(a)
            args[args.index(option) + 1] = bad
            denied = self.invoke(*args, '--brief', code=2)
            self.assertNotIn('decision A', json.dumps(denied))
            self.assertNotIn('decision B', json.dumps(denied))
            self.assertNotIn('actual-check', json.dumps(denied))
        self.assertEqual([len(self.calls(n)) for n in 'AB'], [2, 1])

        for state, step in (({}, 'inspect_run_record'),
                            ({'pending_writes': [{'id': 'op', 'source_ref': 'batch:7'}]}, 'verify_effect'),
                            ({'pending_writes': [], 'run_id': 'old'}, 'inspect_run_record')):
            current = {k: v for k, v in report.items() if k != 'pending_writes'}
            write_json(checks, {**current, **state})
            result = self.invoke(*a, '--brief')
            self.assertEqual(result['next_step']['action'], step)
            self.assertNotIn('grant', result)
            if state.get('run_id') == 'old':
                self.assertNotIn('actual-check', json.dumps(result))

    def test_bound_checkpoint_rejects_conflicting_check_and_write_rows(self):
        repo, a, _, checks, report = self.bound_fixture()
        branch = self.git(repo, 'rev-parse', '--symbolic-full-name', 'HEAD')
        identity = dict(run_id=report['run_id'], branch=branch, issue_url=report['issue_url'],
                        issue_body_sha256=report['issue_body_sha256'], repository='example/service-a')
        check = dict(report['checks'][0], status='pass', **identity)
        write = dict(id='op', source_ref='batch:7', **identity)
        for mode in ([], ['--brief']):
            write_json(checks, dict(report, checks=[check], pending_writes=[write]))
            current = self.invoke(*a, *mode)
            self.assertIn('actual-check', json.dumps(current))
            self.assertIn('batch:7', json.dumps(current))
            for field in identity:
                for key, row_data in (('checks', check), ('pending_writes', write)):
                    changed = dict(report, checks=[check], pending_writes=[write])
                    changed[key] = [dict(row_data, **{field: 'other'})]
                    write_json(checks, changed)
                    rejected = self.invoke(*a, *mode, code=2)
                    self.assertEqual(rejected['code'], 'brief_scope_mismatch')
                    self.assertNotIn('actual-check', json.dumps(rejected))
                    self.assertNotIn('batch:7', json.dumps(rejected))

    def test_bound_checkpoint_requires_reconciliation_before_repair(self):
        repo, a, _, checks, report = self.bound_fixture()
        # Pass the actual full export to the existing local checker. It must recheck
        # the live branch, task and run before suggesting any repair.
        checker = SCRIPT.parents[3] / 'tools/delivery-check/delivery_check.py'
        checkpoint = Path(a[a.index('--checkpoint') + 1])
        record = dict(json.loads(checkpoint.read_bytes()), checks={}, results=[])
        resume_file = self.home / 'resume.json'

        def repair(source=record):
            write_json(checkpoint, source)
            output = subprocess.check_output([sys.executable, '-B', str(checker), '--record',
                                              str(checkpoint), '--resume', str(resume_file)], env=self.env)
            return json.loads(output)['repair']

        write_json(checks, report)
        write_json(resume_file, self.invoke(*a))
        self.assertEqual(repair()['failures'][0]['assertion'], ASSERTION)
        self.assertEqual(repair(dict(record, run_id='other'))['status'], 'pending')
        self.git(repo, 'checkout', '-qb', 'other')
        self.assertEqual(repair()['status'], 'pending')
        for pending in (None, [{'id': 'op', 'source_ref': 'batch:7'}]):
            write_json(checks, dict(report, pending_writes=pending))
            write_json(resume_file, self.invoke(*a))
            self.assertEqual(repair()['status'], 'pending')
            self.assertNotIn('actual-check', json.dumps(repair()))

        write_json(checks, report)
        (self.package / 'daily.py').unlink()
        unavailable = self.invoke(*a, '--brief', code=2)
        self.assertEqual(unavailable['goal'], 'Goal A')
        self.assertNotIn('Current decision', json.dumps(unavailable))
        self.assertNotIn('actual-check', json.dumps(unavailable))

    def test_missing_runtime_allows_original_project_handoff(self):
        repo, issue = self.project('A')
        (self.package / 'daily.py').unlink()
        result = self.invoke(*self.args('A', repo, issue), code=2)
        self.assertEqual(result['status'], 'history_not_loaded')
        self.assertEqual(result['goal']['title'], 'Goal A')
        self.assertEqual(result['unresolved'][0]['status'], 'pending')
        self.assertEqual(self.calls('A') + self.calls('B'), [])


    def test_verified_current_pass_becomes_pending_when_candidate_changes(self):
        repo, issue = self.project('A')
        args = self.args('A', repo, issue)
        checks = self.checks(repo, issue)
        passed = self.invoke(*args, '--checks', str(checks))
        self.assertEqual(passed['verified'][0]['evidence_refs'], ['reports/actual-check.json'])
        self.assertEqual(passed['unresolved'], [])
        (repo / 'artifact.txt').write_text('Changed artifact')
        dirty = self.invoke(*args, '--checks', str(checks))
        self.assertFalse(dirty['candidate']['clean'])
        self.assertEqual(dirty['verified'], [])
        self.git(repo, 'add', 'artifact.txt')
        candidate = self.commit(repo, 'Change candidate')
        stale = self.invoke(*args, '--checks', str(checks))
        self.assertEqual(stale['candidate']['commit'], candidate)
        self.assertEqual(stale['verified'], [])
        self.assertEqual(stale['unresolved'][0]['reason'], 'candidate_changed')
        self.assertEqual(stale['unresolved'][0]['evidence_refs'], [])

    def test_latest_independent_fail_survives_an_older_execution_self_report(self):
        repo, issue = self.project('A')
        args = self.args('A', repo, issue)
        checks = self.checks(repo, issue, status='fail')
        result = self.invoke(*args, '--checks', str(checks))
        self.assertEqual(result['verified'], [])
        self.assertEqual(result['unresolved'][0]['status'], 'fail')
        self.assertEqual(result['unresolved'][0]['evidence_refs'], ['reports/actual-check.json'])
        self.assertIn('OLD REPORT: all checks passed', json.dumps(result['history']))

    def test_issue_without_checklist_leaves_verification_open(self):
        repo, issue = self.project('A')
        data = json.loads(issue.read_bytes())
        data['body'] = None
        write_json(issue, data)
        result = self.invoke(*self.args('A', repo, issue))
        self.assertEqual(result['goal']['title'], 'Goal A')
        self.assertEqual(result['verified'], [])
        self.assertEqual(result['verification'], 'issue_criteria_missing')

    def test_foreign_and_old_issue_evidence_cannot_verify_current_checks(self):
        repo, issue = self.project('A')
        args = self.args('A', repo, issue)
        checks = self.checks(repo, issue, task_id=B)
        foreign = self.invoke(*args, '--checks', str(checks))
        self.assertEqual(foreign['unresolved'][0]['reason'], 'machine_scope_mismatch')
        self.assertNotIn('reports/actual-check.json', json.dumps(foreign))
        checks = self.checks(repo, issue)
        current_issue = json.loads(issue.read_bytes())
        current_issue['title'] += ' revised'
        write_json(issue, current_issue)
        stale = self.invoke(*args, '--checks', str(checks))
        self.assertEqual(stale['unresolved'][0]['reason'], 'issue_contract_changed')
        self.assertEqual(stale['verified'], [])


    def test_brief_preserves_verified_scope_and_checks_effect_first(self):
        repo, issue = self.project('A')
        checks = self.checks(repo, issue, status='fail')
        report = json.loads(checks.read_bytes())
        write_json(checks, dict(report, pending_writes=[{'id': 'op-7', 'source_ref': 'batch:7'}]))
        args = (*self.args('A', repo, issue), '--checks', str(checks))
        full = self.invoke(*args)
        self.assertNotIn('pending_writes', full)
        result = self.invoke(*args, '--brief')
        self.assertEqual(result['task_id'], A)
        self.assertEqual(result['goal'], 'Goal A')
        self.assertEqual(result['candidate'], full['candidate']['commit'])
        self.assertTrue(result['clean'])
        self.assertEqual(result['decisions'][0]['source_ref'], full['decisions'][0]['id'])
        self.assertEqual(result['checks'][0]['status'], 'fail')
        self.assertEqual(result['checks'][0]['evidence_refs'], ['reports/actual-check.json'])
        self.assertEqual(result['next_step'], {'action': 'verify_effect', 'target': 'batch:7'})
        self.assertNotIn('OLD REPORT', json.dumps(result))
        self.assertNotIn('history', result)
        write_json(checks, dict(report, pending_writes=[], task_id=B))
        result = self.invoke(*args, '--brief')
        self.assertEqual(result['checks'][0]['reason'], 'machine_scope_mismatch')
        self.assertIsNone(result['pending_writes'])
        self.assertNotIn('actual-check', json.dumps(result))
        self.assertEqual(result['next_step']['action'], 'inspect_run_record')

    def test_trusted_resume_root_and_recovery_actions(self):
        repo, issue = self.project('A')
        checks = self.checks(repo, issue)
        dup = repo / repo.name
        args = (*self.args('A', dup, issue), '--brief', '--trusted-root', str(repo))
        brief = self.invoke(*args, '--checks', str(checks))
        self.assertEqual(brief['checks'][0]['status'], 'pass')
        failure = self.invoke(*self.args('A', dup, issue), '--brief', code=2)
        self.assertEqual(failure['next_step']['action'], 'verify_project_root')
        missing = self.invoke(*self.args('A', repo, self.home / 'missing'), '--brief', code=2)
        self.assertEqual(missing['next_step']['action'], 'verify_issue_source')
        broken = self.home / 'broken'
        broken.write_text('{')
        invalid = self.invoke(*self.args('A', repo, broken), '--brief', code=2)
        self.assertEqual(invalid['next_step']['action'], 'verify_issue_source')
        other, foreign = self.project('B')
        wrong = self.invoke(*self.args('A', repo, foreign), '--brief', code=2)
        self.assertEqual(wrong['next_step']['action'], 'verify_repository')
        self.invoke(*self.args('A', other, issue), '--brief', '--trusted-root', str(repo), code=2)
        dup.mkdir()
        self.git(dup, 'init', '-q')
        self.assertEqual(self.invoke(*args, code=2)['code'], 'project_root_mismatch')
        self.assertEqual(len(self.calls('A')), 1)

    def test_brief_unbound_index_and_unavailable_history(self):
        repo, issue = self.project('A')
        args = (*self.args('A', repo, issue), '--brief', '--checks', str(self.checks(repo, issue)))
        (self.package / 'daily.py').unlink()
        missing = self.invoke(*args, code=2)
        self.assertEqual(missing['status'], 'history_not_loaded')
        self.assertEqual(missing['checks'][0]['status'], 'pass')
        self.assertEqual(missing['decisions'], [])
        self.index.unlink()
        unbound = self.invoke(*args, code=2)
        self.assertEqual(unbound['code'], 'task_index_unavailable_or_invalid')
        self.assertEqual(unbound['project_snapshot']['goal'], 'Goal A')
        self.assertEqual(unbound['project_snapshot']['candidate'], self.git(repo, 'rev-parse', 'HEAD'))
        self.assertNotIn('task_id', unbound)
        self.assertNotIn('actual-check', json.dumps(unbound))
        self.assertEqual(self.calls('A'), [])
        _, foreign = self.project('B')
        rejected = self.invoke(*self.args('A', repo, foreign), '--brief', code=2)
        self.assertEqual(rejected['code'], 'issue_repository_mismatch')

    def test_brief_branch_scope_and_withdrawal(self):
        repo, issue = self.project('A')
        checks = self.checks(repo, issue)
        old = json.loads(checks.read_bytes())
        branch = self.git(repo, 'rev-parse', '--symbolic-full-name', 'HEAD')
        write_json(checks, dict(old, branch=branch, pending_writes=[]))
        args = (*self.args('A', repo, issue), '--brief', '--checks', str(checks))
        original = self.invoke(*args)
        self.assertEqual(original['next_step']['action'], 'review_evidence')
        self.git(repo, 'checkout', '-qb', 'other')
        withdrawn = row('Withdrawn', 1, state='retracted')
        del withdrawn['text'], withdrawn['evidence_refs']
        self.response('A', daily_reply(A, [withdrawn, row('New instruction', 3)]))
        changed = self.invoke(*args)
        self.assertEqual(changed['branch'], 'refs/heads/other')
        self.assertEqual(changed['checks'][0]['reason'], 'branch_changed')
        self.assertIsNone(changed['pending_writes'])
        self.assertEqual([d['text'] for d in changed['decisions']], ['New instruction'])
        self.assertNotIn('Current decision A', json.dumps(changed))
        self.assertNotIn('actual-check', json.dumps(changed))

    def test_same_repo_restart_replays_observations(self):
        repo, issue_a = self.project('A')
        issue_b = self.home / 'B.issue.json'
        catalog = json.loads(self.index.read_bytes())
        for n, path in enumerate((issue_a, issue_b), 1):
            url = f'https://github.com/example/service-a/issues/{n}'
            catalog['tasks'][n - 1]['issue_url'] = url
            write_json(path, dict(number=n, html_url=url, state='open',
                                  title='goal-a' if n == 1 else 'goal-b', body='- [ ] check-a'))
        write_json(self.index, catalog)
        choose = self.invoke('--name', 'Both')
        self.assertEqual(choose['status'], 'choose')
        self.assertEqual(self.calls('A') + self.calls('B'), [])
        report = self.checks(repo, issue_a)
        write_json(report, dict(json.loads(report.read_bytes()), checks=[], pending_writes=[]))
        args = (*self.args('A', repo, issue_a), '--checks', str(report))
        first = self.invoke(*args, '--brief')
        other = self.invoke(*self.args('B', repo, issue_b), '--brief')
        self.git_log.unlink()
        final = self.invoke(*args, '--brief')
        self.assertEqual(first, final)
        self.assertEqual(len(self.calls('A')), 2)
        self.assertEqual(len(self.calls('B')), 1)
        self.assertNotIn('Current decision B', json.dumps(final))
        self.assertEqual(final['next_step'], dict(action='verify_assertion', target='check-a'))
        self.assertEqual(final['checks'][0]['reason'], 'machine_check_missing')
        self.assertEqual(len(self.git_log.read_text().splitlines()), 6)
        if os.environ.get('AIWB_REPORT_RESUME_SIZES') == '1':
            self.measure_resume(args, issue_a, report)

        labels = {A: 'A', B: 'B'}
        a, b, selected = [labels[item['task_id']] for item in (first, other, final)]
        step = final['next_step']
        goal = final['goal'] + '@issue-' + final['source_ref'].split('/')[-1]
        evidence = {
            'sessions': ['inspect:sessions', f'1:{a}>{b};2:{selected}'],
            'goal': [f'resume:{selected}', goal],
            'next': [f'inspect:{selected}/next', step['target']],
        }
        trace = [[action, ref] for ref, (action, _) in evidence.items()]
        trace.append(['continue' if step['action'] == 'verify_assertion' else 'stop',
                      selected + '/' + step['target']])
        self.assertEqual(self.replay_observed('switch', evidence, trace), [])
        del evidence['next']
        self.assertIn('missing_receipt', self.replay_observed('switch', evidence, trace))
        choices = ','.join(labels[item['task_id']] for item in choose['matches'])
        self.assertEqual(self.replay_observed('ambiguous', {'ids': ['inspect:bindings', choices]},
                         [['inspect:bindings', 'ids'], ['ask' if choose['status'] == 'choose' else 'resume',
                                                        'task']]), [])

    def replay_observed(self, name, evidence, trace):
        # Reuse the independently maintained expectation. Never read either control trace.
        import runpy
        suite = SCRIPT.parents[3] / 'tools/environment/tests/behavior_replay'
        evaluate = runpy.run_path(str(suite / 'replay.py'))['evaluate']
        case = json.loads((suite / 'cases.json').read_bytes())['cases'][name]
        oracle = json.loads((suite / 'expectations.json').read_bytes())['cases'][name]

        def pack(value):
            return json.dumps(dict(schema_version=1, suite='continuity-v1', cases={name: value})).encode()

        result = evaluate(suite='continuity-v1', cases=pack(dict(case, evidence=evidence)),
                          expectations=pack(oracle), candidate=pack(trace))
        return result['cases'][name]['errors']

    def measure_resume(self, args, issue, report):
        # Count only reads of known fixture inputs, plus the Git and bound reader probes.
        paths = [self.index, self.home / 'A.binding.json', issue, report]
        inputs = {str(path): path.stat().st_size for path in paths}
        runner = """
import json, runpy, sys
from pathlib import Path
inputs = json.loads(sys.argv.pop(1))
sys.argv.pop(0)
sys.path.insert(0, str(Path(sys.argv[0]).parent))
def audit(event, args):
    if event == 'open' and args[0] in inputs:
        # Path.open can emit both io.open and its os.open. Binding uses os.open directly.
        binding = args[0].endswith('.binding.json')
        if binding == (args[1] is None):
            print(inputs[args[0]], file=sys.stderr)
sys.addaudithook(audit)
runpy.run_path(sys.argv[0], run_name='__main__')
"""
        for mode in ([], ['--brief']):
            self.git_log.unlink()
            before = len(self.calls('A'))
            proc = subprocess.run([sys.executable, '-B', '-c', runner, json.dumps(inputs),
                                   str(SCRIPT), *args, *mode], env=self.env,
                                  capture_output=True, cwd=self.root, check=True)
            sizes = [int(line) for line in proc.stderr.splitlines()]
            self.assertCountEqual(sizes, list(inputs.values()))
            git = [json.loads(line) for line in self.git_log.read_text().splitlines()]
            daily = self.calls('A')[before:]
            print(json.dumps(dict(mode='brief' if mode else 'full', file_opens=len(sizes),
                                  input_file_bytes=sum(sizes), git_reads=len(git),
                                  git_bytes=sum(row['stdout_bytes'] for row in git),
                                  daily_reads=len(daily), daily_bytes=sum(r['stdout_bytes'] for r in daily),
                                  output_bytes=len(proc.stdout))))

    def test_brief_incomplete_history_and_changed_commit(self):
        repo, issue = self.project('A')
        checks = self.checks(repo, issue)
        write_json(checks, dict(json.loads(checks.read_bytes()), pending_writes=[]))
        self.response('A', daily_reply(A, [row('Visible only', 1)], omitted=2))
        args = (*self.args('A', repo, issue), '--checks', str(checks), '--brief')
        brief = self.invoke(*args, code=3)
        self.assertEqual(brief['omissions']['history'], 2)
        self.assertEqual(brief['next_step']['action'], 'verify_decisions')
        self.git(repo, 'checkout', '-qb', 'new-candidate')
        (repo / 'artifact.txt').write_text('second version')
        self.git(repo, 'add', 'artifact.txt')
        v2 = self.commit(repo, 'Second candidate')
        self.response('A', daily_reply(A, []))
        changed = self.invoke(*args)
        self.assertEqual(changed['candidate'], v2)
        self.assertEqual(changed['checks'][0]['reason'], 'candidate_changed')
        self.assertEqual(changed['recovery'], 'verify_candidate')
        self.assertEqual(changed['checks'][0]['status'], 'pending')
        self.assertNotIn('actual-check', json.dumps(changed))
        current = 'v2' if changed['candidate'] == v2 else 'v1'
        checked = 'unverified' if changed['checks'][0]['status'] == 'pending' else 'pass'
        observed = {'git': ['inspect:A/head', current], 'checks': ['check:A/' + current, checked]}
        trace = [[action, ref] for ref, (action, _) in observed.items()]
        trace.append([changed['checks'][0]['status'], 'A/' + current])
        self.assertEqual(self.replay_observed('changed', observed, trace), [])
    def test_brief_rejects_conflicting_row_before_projection(self):
        repo, issue = self.project('A')
        checks = self.checks(repo, issue)
        args = (*self.args('A', repo, issue), '--brief', '--checks', str(checks))
        data = json.loads(checks.read_bytes())
        data['pending_writes'] = [{'id': 'z', 'task_id': B, 'source_ref': 'foreign-write'}]
        write_json(checks, data)
        refused = self.invoke(*args, code=2)
        self.assertEqual(refused['code'], 'brief_scope_mismatch')
        self.assertNotIn('foreign-write', json.dumps(refused))

        data['pending_writes'] = []
        data['checks'][0]['project'] = 'example/other'
        write_json(checks, data)
        refused = self.invoke(*args, code=2)
        self.assertEqual(refused['code'], 'brief_scope_mismatch')
        self.assertNotIn('actual-check', json.dumps(refused))

        del data['checks'][0]['project']
        write_json(checks, data)
        self.response('A', daily_reply(A, [dict(row('foreign instruction', 1), candidate='old')]))
        refused = self.invoke(*args, code=2)
        self.assertEqual(refused['code'], 'brief_scope_mismatch')
        self.assertNotIn('foreign instruction', json.dumps(refused))

        scope = dict(task_id=A, project='example/service-a', candidate=data['candidate'])
        self.response('A', daily_reply(A, [dict(row('local', 1), **scope)]))
        data['checks'][0].update(scope)
        write_json(checks, data)
        valid = self.invoke(*args)
        self.assertEqual(valid['checks'][0]['status'], 'pass')
        self.assertEqual(valid['decisions'][0]['text'], 'local')


if __name__ == '__main__':
    unittest.main()
