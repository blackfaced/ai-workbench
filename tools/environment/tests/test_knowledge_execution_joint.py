"""K11/E08 and K16/E12. Fresh local processes, a synthetic service, no client inference."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
import unittest

from test_knowledge_binding import BindingFixture, PERSONAL, git
from test_project_knowledge import AUTH, DECL, ENTRY
from test_scoped_validation import GRANT, money, receipt, sample
import test_task_budget as metering
from task_budget import digest
from validation_report import Delivery


def session():
    """A project integration task, restarted without a cached policy or prior report."""
    import knowledge_binding
    root = Path.cwd()
    knowledge = subprocess.check_output([
        sys.executable, '-B', knowledge_binding.__file__, 'read', '--source', 'SECURITY.md',
        '--id', 'auth'], text=True)
    alerts = []
    delivery = Delivery(repo=root, project='sample', agent='agent', task='job',
                        startup='available', notify=alerts.append)

    def send(attempt, request, sent):
        with Path(sys.argv[2]).open('a') as log:
            print(request['request'], file=log)
        sent('dispatch')
        return receipt(money(1))

    request = sample(sys.argv[3], candidate=git(root, 'rev-parse', 'HEAD'))
    result = delivery.validate(intent='integration', mode='synthetic', sample=request,
                               observe=lambda: deepcopy(request), send=send, lookup=lambda _: None)
    local = delivery.validate(intent='development', mode='synthetic', sample=None)
    print(json.dumps([json.loads(knowledge), result, alerts, local, delivery.summary()]))


class KnowledgeAndExecution(BindingFixture):
    meter = metering.TaskBudget.meter

    def test_k11_e08_k16_e12_stale_guidance_never_reauthorizes(self):
        guide = self.repo / 'SECURITY.md'
        guide.write_text(guide.read_text() + '\n' + AUTH.replace(
            'The gateway checks identity.', 'Test calls were authorized at revision 1.'))
        (self.repo / 'AGENTS.md').write_text('Check ' + DECL + ' for integration tests.')
        (self.repo / DECL).parent.mkdir()
        (self.repo / DECL).write_text(json.dumps(dict(lazyPolicy='complete', knowledgeSources=[
            dict(ref='SECURITY.md', entries=[ENTRY])])))
        git(self.repo, 'add', '-f', DECL)
        self.commit()
        self.run_cli('apply', *PERSONAL, '--drafts', self.drafts)
        self.assertEqual(self.confirm()['revision'], 1)
        self.meter('start')
        tree, clone = self.root / 'linked', self.root / 'clone'
        git(self.repo, 'worktree', 'add', '-q', '--detach', tree)
        git(self.repo, 'clone', '-q', '--no-local', self.repo, clone)
        self.assertEqual(git(tree, 'rev-parse', 'HEAD'), git(clone, 'rev-parse', 'HEAD'))
        self.assertEqual((clone / guide.name).read_bytes(), guide.read_bytes())
        self.assertEqual(self.run_cli('resolve', cwd=clone)['status'], 'not_configured')
        self.assertEqual(self.query(repo=clone, code=1)['status'], 'missing')

        log = self.root / 'service.log'

        def run(case):
            return json.loads(subprocess.check_output(
                [sys.executable, '-B', str(Path(__file__).resolve()), 'session', log, case],
                cwd=tree, text=True, timeout=30))

        first, sent, alerts, _, report = run('before')
        self.assertIn('authorized at revision 1', first['content']['Conclusion'])
        self.assertEqual((sent['status'], alerts, report['new_requests']), ('passed', [], 1))
        self.assertEqual(log.read_text().splitlines(), ['before'])
        self.assertEqual(metering.row(self.meter('summary'))['confirmed'], '1')
        self.assertEqual(self.cli('revoke', dict(id=GRANT['id']), approved=True, revision=1)['revision'], 2)
        # A fresh sample is essential. Replaying a successful request could hide a missing check.
        again, stopped, alerts, local, report = run('after')
        self.assertEqual(again['revision'], first['revision'])
        self.assertEqual(again['content'], first['content'])
        self.assertEqual((stopped['reason'], alerts[-1]['reason']), ('revoked', 'revoked'))
        self.assertEqual((local['status'], report['startup']), ('local', 'available'))
        self.assertNotIn(GRANT['id'], json.dumps(report))
        self.assertIn((digest(GRANT['id']), 2, 'revoked'), [
            (a['source'], a['revision'], a['status']) for a in report['authorization']])
        self.assertEqual((report['requests'], report['new_requests']), (1, 0))
        self.assertEqual(log.read_text().splitlines(), ['before'])
        self.assertEqual(git(tree, 'status', '--porcelain'), '')


if __name__ == '__main__':
    if sys.argv[1:2] == ['session']:
        session()
    else:
        unittest.main(verbosity=2)
