#!/usr/bin/env python3
"""Local KnowledgeProvider for an explicitly selected project."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

sys.dont_write_bytecode = True
import context_declaration
import context_io
import knowledge_drafts as drafts
from project_context import CLIENTS


DECLARATION = '.aiwb/project-context.json'
SECTIONS = ('Conclusion', 'Scope', 'Preconditions', 'Evidence', 'Invalidation', 'Exceptions')
STATES = ('confirmed', 'draft', 'expired', 'superseded', 'conflict')
TARGET = ('project', 'source', 'id', 'revision', 'entrypoint')
BOUNDARY = re.compile(r'^<!-- /?knowledge .*$', re.M)


def unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError('duplicate key')
    return result


def strings(value):
    return isinstance(value, dict) and all(
        k.strip() and isinstance(v, str) and v.strip() for k, v in value.items())


def local_file(repo, ref):
    path = Path(ref)
    if path.is_absolute() or '..' in path.parts or str(path) != ref or '\x00' in ref:
        raise PermissionError
    path = repo / path
    context_io.guard(path, writable=False)
    if not path.is_file() or not path.stat().st_mode & 0o444:
        raise PermissionError
    return path


def load_index(repo):
    path = repo / DECLARATION
    try:
        context_io.guard(path, writable=False)
        path.lstat()
    except FileNotFoundError:
        return {}
    except RuntimeError as exc:
        raise PermissionError from exc
    decl = json.loads(local_file(repo, DECLARATION).read_text('utf-8'), object_pairs_hook=unique)
    context_declaration.validate(decl, CLIENTS)
    return context_declaration.knowledge_index(decl.get('knowledgeSources', []))


def snapshot(project, source, entry, text):
    """Hash only this entry, including its routing and closing delimiter."""
    key = entry['id']
    locator = dict(project=project, source=source, **entry)
    block, state = text, 'unknown'
    missing = []
    if 'topic' not in entry:
        missing.append('entry_declaration')
    else:
        starts = list(re.finditer(r'^<!-- knowledge ' + re.escape(key) + r' (\S+) -->$', text, re.M))
        if len(starts) != 1:
            missing.append('unique_start')
        else:
            start = starts[0]
            end = '<!-- /knowledge ' + key + ' -->'
            stop = BOUNDARY.search(text, start.end())
            block = text[start.start():stop.end() if stop else None]
            if not stop or stop.group() != end:
                missing.append('end')
            state = start[1]
            if state not in STATES:
                missing.append('state')
    payload = json.dumps([locator, block], sort_keys=True).encode()
    locator['revision'] = hashlib.sha256(payload).hexdigest()
    return locator, block, state, missing


def sections(repo, block):
    parts = re.split(r'^### (.+)$', block, flags=re.M)
    body = {}
    missing = ['section_layout'] if parts[0].strip() else []
    for title, value in zip(parts[1::2], parts[2::2]):
        if title not in SECTIONS or title in body:
            missing.append('section_layout')
        body[title] = value.strip()
    missing.extend(name for name in SECTIONS if not body.get(name))
    if missing:
        return {}, missing
    try:
        required = json.loads(body['Preconditions'], object_pairs_hook=unique)
        if not strings(required) or 'environment' not in required or 'unknown' in required.values():
            raise ValueError
    except ValueError:
        return {}, ['Preconditions']
    evidence = [line.strip() for line in body['Evidence'].splitlines() if line.strip()]
    for ref in evidence:
        try:
            with local_file(repo, ref).open('rb') as handle:
                if not handle.read(1):
                    missing.append(ref)
        except (OSError, RuntimeError):
            missing.append(ref)
    body.update(Preconditions=required, Evidence=evidence)
    return body, missing


class KnowledgeProvider:
    def __init__(self, repo, project, index, *, source_root=None, draft_dir=None):
        # Evidence always belongs to the active checkout, even for private documents.
        self.source_root = source_root or repo
        self.repo = repo
        self.project = project
        self.index = index
        self.draft_dir = draft_dir

    def discover(self, dimension=None, entrypoint=None):
        items, errors, documents = [], [], {}
        dimensions = {dimension} if dimension else set(context_declaration.DIMENSIONS)
        for (source, key), entry in self.index.items():
            if dimension and entry.get('dimension') != dimension:
                continue
            if entrypoint and entrypoint not in entry.get('entrypoints', []):
                continue
            try:
                if source not in documents:
                    documents[source] = local_file(self.source_root, source).read_text('utf-8')
            except (OSError, RuntimeError, UnicodeError):
                errors.append(dict(source=source, id=key, status='inaccessible'))
                continue
            locator, _, _, missing = snapshot(self.project, source, entry, documents[source])
            items.append(locator)
            if not missing:
                dimensions.discard(entry['dimension'])
            elif 'topic' in entry:
                errors.append(dict(source=source, id=key, status='incomplete', missing=missing))
        status = 'ok' if items else 'no_match'
        if errors:
            status = 'inaccessible' if not items else 'partial'
        if not self.index:
            status = 'not_configured'
        return dict(status=status, project=self.project, items=items,
                    unknown=sorted(dimensions), errors=errors)

    def read(self, source, key, revision=None, budget=None):
        result = dict(project=self.project, source=source, id=key, complete=False,
                      reusable=False, state='unknown', review=source + '#' + key)
        entry = self.index.get((source, key))
        if not entry:
            return dict(result, status='not_found' if self.index else 'not_configured',
                        review=DECLARATION)
        try:
            text = local_file(self.source_root, source).read_text('utf-8')
        except (OSError, RuntimeError, UnicodeError):
            return dict(result, status='inaccessible')
        locator, block, state, missing = snapshot(self.project, source, entry, text)
        result.update(locator)
        if revision is not None and revision != result['revision']:
            return dict(result, status='revision_changed', reason='reread')
        if budget is not None and len(block.encode()) > budget:
            missing.append('byte_budget')
        if missing:
            return dict(result, status='incomplete', missing=missing)
        content, missing = sections(self.repo, '\n'.join(block.split('\n')[1:-1]))
        if missing:
            return dict(result, status='incomplete', missing=missing)
        return dict(result, status='ok', state=state, complete=True, content=content)

    def check(self, source, key, revision, entrypoint, environment, evidence, feedback,
              *, conflict=None, budget=None):
        result = self.read(source, key, revision, budget)
        result.update(entrypoint=entrypoint, environment=environment)
        if not result['complete']:
            return dict(result, applicability='unverified', reason=result.get('reason', result['status']))
        content = result['content']
        required = content['Preconditions']
        result['review'] = content['Evidence']
        if entrypoint not in result['entrypoints'] or environment not in ('unknown', required['environment']):
            return dict(result, applicability='not_applicable', reason='outside_scope')
        if self.draft_dir:
            target = {k: result[k] for k in TARGET}
            try:
                feedback = [*feedback, *drafts.pending(self.draft_dir, target)]
            except (OSError, RuntimeError, ValueError):
                return dict(result, status='inaccessible', applicability='unverified',
                            reason='review_feedback', review=str(self.draft_dir))
        conflicts = [row for row in feedback if row['status'] == 'pending'
                     and all(row[k] == result[k] for k in TARGET)]
        if conflicts:
            return dict(result, applicability='conflict', reason='pending_counterexample',
                        feedback=[dict(reason=row['reason'], ref=row['ref']) for row in conflicts])
        if conflict:
            return dict(result, applicability='conflict', reason='contract_conflict', conflict=conflict)
        if result['state'] != 'confirmed':
            return dict(result, applicability='conflict' if result['state'] == 'conflict' else 'unverified',
                        reason=result['state'])
        observed = {k: v for k, v in dict(evidence, environment=environment).items() if v != 'unknown'}
        changed = sorted(k for k in required if k in observed and observed[k] != required[k])
        if changed:
            return dict(result, applicability='preconditions_changed', reason='mismatch', dependencies=changed)
        unknown = sorted(required.keys() - observed.keys())
        if unknown:
            return dict(result, applicability='unverified', reason='missing_evidence', dependencies=unknown)
        if result['dimension'] == 'SECURITY' and len(required) == 1:
            return dict(result, applicability='unverified', reason='missing_coverage')
        return dict(result, applicability='match', reason='verified', reusable=True)

    def capture(self, entrypoint, note, *, event=None, ref=None):
        target = dict(project=self.project, entrypoint=entrypoint)
        return drafts.save(self.draft_dir, target, note, event, ref)

    def feedback(self, source, key, revision, entrypoint, note, *, event=None, ref=None):
        current = self.read(source, key, revision)
        if not current['complete']:
            return dict(status=current['status'], review=current['review'],
                        revision=current.get('revision'), written=False, notify=True)
        if entrypoint not in current['entrypoints']:
            return dict(status='invalid_input', reason='outside_scope', review=current['review'],
                        written=False, notify=True)
        target = dict(project=self.project, source=source, id=key, revision=revision, entrypoint=entrypoint)
        return drafts.save(self.draft_dir, target, note, event, ref)


WRITES = ('capture', 'feedback')


def run(args):
    repo = args.repo.resolve(strict=True)
    if not repo.is_dir():
        raise OSError
    project = context_declaration.string(args.project if args.project is not None else str(repo), 'project')
    if args.operation in WRITES:
        # The explicit directory reader has no authority over the private binding.
        return dict(status='unsupported', operation=args.operation, written=False)
    return query(KnowledgeProvider(repo, project, load_index(repo)), args)


def query(provider, args):
    if args.operation in WRITES:
        try:
            payload = sys.stdin.read(16385)
            if len(payload) > 16384:
                raise ValueError
            note = json.loads(payload, object_pairs_hook=unique)
            target = (args.source, args.id, args.revision) if args.operation == 'feedback' else ()
            return getattr(provider, args.operation)(*target, args.entrypoint, note,
                                                    ref=args.ref, event=args.event)
        except ValueError:
            return dict(status='invalid_input', written=False, notify=True,
                        review='redacted_summary_or_draft')
    if args.operation == 'discover':
        return provider.discover(args.dimension, args.entrypoint)
    if args.operation == 'read':
        return provider.read(args.source, args.id, args.revision, args.max_bytes)
    try:
        evidence = json.loads(args.evidence, object_pairs_hook=unique)
    except (ValueError, RecursionError):
        evidence = None
    if not strings(evidence):
        return dict(status='invalid_input', complete=False, reusable=False,
                    applicability='unverified', reason='invalid_evidence',
                    review='Pass --evidence as a JSON object of verified non-empty string values '
                           'keyed by distinct preconditions. Pass environment only via --environment.')
    if 'environment' in evidence:
        return dict(status='invalid_input', complete=False, reusable=False,
                    applicability='unverified', reason='environment_in_evidence',
                    review='Pass environment only via --environment. Omit it from --evidence.')
    feedback = json.load(sys.stdin, object_pairs_hook=unique) if args.visible_feedback else []
    if not isinstance(feedback, list):
        raise ValueError
    for row in feedback:
        if (not strings(row) or not set(TARGET + ('status', 'reason', 'ref')) <= row.keys()
                or row['status'] not in ('pending', 'resolved')):
            raise ValueError
    return provider.check(args.source, args.id, args.revision, args.entrypoint,
                          args.environment, evidence, feedback, conflict=args.conflict,
                          budget=args.max_bytes)


def query_arguments(cmd, name, *, bound=False):
    if bound and name in WRITES:
        cmd.add_argument('--entrypoint', required=True)
        cmd.add_argument('--ref', help='existing private candidate reference')
        cmd.add_argument('--event', help='stable observation ID, reused on redelivery')
    if name == 'discover':
        cmd.add_argument('--dimension', choices=context_declaration.DIMENSIONS)
        cmd.add_argument('--entrypoint')
    if name in ('read', 'check') or bound and name == 'feedback':
        cmd.add_argument('--source', required=True)
        cmd.add_argument('--id', required=True)
        cmd.add_argument('--revision', required=name != 'read')
    if name in ('read', 'check'):
        cmd.add_argument('--max-bytes', type=int)
    if name == 'check':
        cmd.add_argument('--entrypoint', required=True)
        cmd.add_argument('--environment', required=True)
        cmd.add_argument('--evidence', default='{}',
                         help='verified dependencies as a JSON object of non-empty strings, excluding --environment')
        cmd.add_argument('--conflict', help='observed contradiction with a contract or constraint')
        cmd.add_argument('--visible-feedback', action='store_true', help='read authorized JSON array from stdin')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='operation', required=True)
    for name in ('discover', 'read', 'check', 'capture', 'feedback'):
        cmd = commands.add_parser(name)
        query_arguments(cmd, name)
        cmd.add_argument('--repo', type=Path, required=True)
        cmd.add_argument('--project', help='caller-selected project ID (default: checkout path)')
    args = parser.parse_args()
    try:
        result = run(args)
    except (OSError, RuntimeError, ValueError, RecursionError) as exc:
        result = dict(status='inaccessible' if isinstance(exc, OSError) else 'invalid_input',
                      reusable=False, complete=False, review=DECLARATION if isinstance(exc, OSError)
                      else 'arguments_or_declaration')
        if args.operation == 'check':
            result.update(applicability='unverified', reason=result['status'])
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0 if result['status'] in ('ok', 'no_match', 'not_configured') else 1


if __name__ == '__main__':
    sys.exit(main())
