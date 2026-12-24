"""Review explicitly selected private candidates against one bound Markdown source."""
import json
import re
import sys

import context_io as io
import knowledge_drafts as drafts
import project_knowledge as knowledge


REQUIRED = {'ref', 'draft_revision', 'entrypoint', 'id', 'revision', 'action', 'basis'}
ACTIONS = {'adopt': 'adopted', 'retain': 'retained', 'expire': 'expired'}
SUCCESS = (*ACTIONS.values(), 'pending', 'unchanged')


def replacement(repo, key, content):
    """Only reviewed formal sections may cross from private review to publication."""
    if not isinstance(content, dict) or set(content) != set(knowledge.SECTIONS):
        raise ValueError
    evidence = content['Evidence']
    if not isinstance(evidence, list) or not all(isinstance(line, str) for line in evidence):
        raise ValueError
    fields = dict(content, Evidence='\n'.join(evidence),
                  Preconditions=json.dumps(content['Preconditions'], ensure_ascii=False, sort_keys=True))
    if not all(isinstance(text, str) for text in fields.values()):
        raise ValueError
    body = '\n'.join('### ' + name + '\n' + fields[name] for name in knowledge.SECTIONS)
    if ('\r' in body or knowledge.BOUNDARY.search(body) or drafts.SENSITIVE.search(body)
            or knowledge.sections(repo, body) != (content, [])):
        raise ValueError
    return f'<!-- knowledge {key} confirmed -->\n{body}\n<!-- /knowledge {key} -->'


def document_edit(raw, old, proposed, project, source, entry):
    """Match only a real opening delimiter, including in CR and CRLF files."""
    pattern = r'(?<![^\r\n])' + r'(?:\r\n?|\n)'.join(map(re.escape, old.split('\n')))
    match = re.search(pattern, raw)
    if not match:
        raise ValueError
    newline = re.search(r'\r\n?|\n', match.group()).group()
    updated = raw[:match.start()] + proposed.replace('\n', newline) + raw[match.end():]
    text = updated.replace('\r\n', '\n').replace('\r', '\n')
    locator, actual, _, missing = knowledge.snapshot(project, source, entry, text)
    expected = knowledge.snapshot(project, source, entry, proposed)[0]['revision']
    if missing or actual != proposed or locator['revision'] != expected:
        raise ValueError
    return updated, expected


def review(provider, args, mode, item, result):
    key, ref, action = item['id'], item['ref'], item['action']
    source = args.source
    entry = provider.index.get((source, key))
    if not entry or item['entrypoint'] not in entry.get('entrypoints', []):
        return dict(result, status='denied', reason='outside_scope')
    target = dict(project=provider.project, entrypoint=item['entrypoint'])
    feedback = ref.startswith('feedback-')
    if feedback:
        target.update(source=source, id=key, revision=item['revision'])
    if not re.fullmatch(drafts.prefix(target) + r'[0-9a-f]{64}\.md', ref):
        raise ValueError
    candidate = provider.draft_dir / ref
    path = knowledge.local_file(provider.source_root, source)
    with io.locks([candidate, path]):
        draft, digest = drafts.load(candidate, target)
        current = provider.read(source, key)
        result.update(revision=current.get('revision'), review=current['review'])
        if not current['complete']:
            return dict(result, status=current['status'], reason='reread')
        if item.get('conflict'):
            return dict(result, status='conflict', reason='contract_conflict', review=item['conflict'])
        if item['basis'] == 'inference' or not item.get('evidence'):
            return dict(result, status='pending', reason='needs_confirmation', notify=False)
        if not args.adopt or (action != 'retain' and mode == 'personal' and not args.publish):
            return dict(result, status='denied', reason='adoption_or_publication')
        request = io.sha256_text(json.dumps([source, item], sort_keys=True))
        prior = draft.get('review')
        original = dict(draft, status='pending' if feedback else 'draft')
        original.pop('review', None)
        if io.sha256_text(drafts.render(original)) != item['draft_revision']:
            return dict(result, status='conflict', reason='draft_changed')
        if prior and prior['request'] == request and prior['revision'] == current['revision']:
            # Publication may have completed before the private receipt was finalized.
            if draft['status'] in ('pending', 'draft'):
                finish(candidate, digest, draft, feedback)
                return dict(result, status=ACTIONS[action], written=True)
            return dict(result, status='unchanged', notify=False)
        if current['revision'] != item['revision']:
            return dict(result, status='revision_changed', reason='reread')
        if prior and prior['request'] != request or draft['status'] in ('resolved', 'adopted'):
            return dict(result, status='conflict', reason='already_reviewed')
        if item['basis'] == 'verified':
            location = item['evidence'].split(':', 1)[0]
            if not knowledge.local_file(provider.repo, location).stat().st_size:
                return dict(result, status='pending', reason='missing_evidence', notify=False)
        if action == 'retain' and not feedback:
            raise ValueError
        if action != 'retain':
            # Changing this revision would also retire feedback for its other routes.
            others = {}
            for route in entry['entrypoints']:
                scope = dict(project=provider.project, source=source, id=key,
                             revision=item['revision'], entrypoint=route)
                others.update({row['ref']: row['draft_revision']
                               for row in drafts.pending(provider.draft_dir, scope) if row['ref'] != ref})
            if others != item.get('reviewed', {}):
                return dict(result, status='conflict', reason='pending_counterexample', review=sorted(others))
        raw = path.read_bytes().decode('utf-8')
        text = raw.replace('\r\n', '\n').replace('\r', '\n')
        locator, old, state, missing = knowledge.snapshot(provider.project, source, entry, text)
        if (missing or locator['revision'] != item['revision']
                or knowledge.load_index(provider.source_root).get((source, key)) != entry):
            return dict(result, status='revision_changed', reason='reread')
        proposed = old
        if action == 'expire':
            proposed = old.replace(f' {state} -->', ' expired -->', 1)
        if action == 'adopt':
            if current['content'] == item.get('content') and state == 'confirmed':
                return dict(result, status='conflict', reason='no_correction')
            proposed = replacement(provider.repo, key, item.get('content'))
        updated, after = document_edit(raw, old, proposed, provider.project, source, entry)
        if proposed != old:
            io.guard_write(path)
            if path.stat().st_nlink != 1:
                raise PermissionError
        # Keep the original block and its evidence private before editing the authority.
        # A prepared review is still pending, so interruption cannot clear a conflict.
        if not prior:
            draft['review'] = dict(request=request, source=source, id=key, action=action,
                                   previous_block=old, previous_revision=item['revision'],
                                   revision=after, basis=item['basis'], evidence=item['evidence'],
                                   reviewed=item.get('reviewed', {}), time=io.utc_iso())
        if proposed != old:
            if not prior:
                prepared = drafts.render(draft)
                io.atomic_write(candidate, prepared, expected=digest, mode=0o600)
                digest = io.sha256_text(prepared)
                result.update(written=True, reason='review_prepared')
            if (knowledge.load_index(provider.source_root).get((source, key)) != entry
                    or io.fingerprint(candidate) != digest):
                return dict(result, status='conflict', reason='review_changed')
            io.atomic_write(path, updated, expected=io.sha256_text(raw))
            result.update(revision=after, written=True, reason='finish_review')
        finish(candidate, digest, draft, feedback)
        result.pop('reason', None)
        return dict(result, status=ACTIONS[action], written=True)


def finish(path, digest, draft, feedback):
    draft['status'] = 'resolved' if feedback else 'adopted'
    io.atomic_write(path, drafts.render(draft), expected=digest, mode=0o600)


def run(provider, args, mode):
    try:
        batch = json.load(sys.stdin, object_pairs_hook=knowledge.unique)
        if not isinstance(batch, list) or not batch:
            raise ValueError
    except ValueError:
        return dict(status='invalid_input', written=False, notify=True)
    # Reject competing decisions before any writes. Never choose by submission order.
    unique = {}
    edits = {}
    conflicts = set()
    for item in batch:
        if isinstance(item, dict) and isinstance(item.get('ref'), str):
            ref = item['ref']
            if unique.setdefault(ref, item) != item:
                conflicts.add(ref)
            if (item.get('action') in ('adopt', 'expire') and item.get('basis') != 'inference'
                    and isinstance(item.get('id'), str) and isinstance(item.get('revision'), str)):
                target = (item['id'], item['revision'])
                previous = edits.setdefault(target, ref)
                if previous != ref:
                    conflicts.update((ref, previous))
    items = []
    for item in batch:
        result = dict(source=args.source, written=False, notify=True)
        try:
            if (not isinstance(item, dict) or not REQUIRED <= item.keys()
                    or set(item) - REQUIRED - {'content', 'conflict', 'evidence', 'reviewed'}
                    or not all(drafts.summary(v) for k, v in item.items() if k not in ('content', 'reviewed'))
                    or not isinstance(item.get('reviewed', {}), dict)
                    or 'reviewed' in item and item['action'] == 'retain'
                    or item['action'] not in ACTIONS or item['basis'] not in ('verified', 'decision', 'inference')
                    or 'content' in item and item['action'] != 'adopt'):
                raise ValueError
            result.update(ref=item['ref'], id=item['id'], previous_revision=item['revision'])
            if item['ref'] in conflicts:
                result.update(status='conflict', reason='competing_decisions')
            else:
                result = review(provider, args, mode, item, result)
        except ValueError:
            result.update(status='invalid_input', reason='review_request_or_content')
        except (OSError, RuntimeError):
            result.update(status='inaccessible')
        items.append(result)
    return dict(status='ok' if all(i['status'] in SUCCESS for i in items) else 'partial',
                items=items, written=any(i['written'] for i in items), notify=any(i['notify'] for i in items))
