"""Strict project declaration validation; project rules are never built in."""
import hashlib
import json
import os
import re
from pathlib import Path
import context_io


ROOT_FIELDS = {'version','tracker','commitConvention','knowledgeSources','lazyPolicy',
               'pack','additiveEntry','profiles','instructions','rulesSource','trust','clientSettings',
               'startupContext'}


def string(value, label):
    if not isinstance(value, str) or not value.strip() or '\x00' in value:
        raise RuntimeError('%s must be a non-empty string' % label)
    return value


def fields(value, allowed, label):
    if not isinstance(value, dict):
        raise RuntimeError('%s must be an object' % label)
    unknown = set(value) - set(allowed)
    if unknown:
        raise RuntimeError('unsupported %s fields: %s' % (label, sorted(unknown)))


DIMENSIONS = ('PRODUCT', 'DESIGN', 'SECURITY')


def knowledge_index(sources):
    """The declaration owns routing. Bodies and lifecycle stay in Markdown."""
    if not isinstance(sources, list):
        raise RuntimeError('knowledgeSources must be array')
    index = {}
    topics = set()
    for source in sources:
        fields(source, {'ref', 'load', 'entries'}, 'knowledgeSource')
        ref = string(source.get('ref'), 'knowledgeSource.ref')
        if source.get('load', 'on-demand') != 'on-demand':
            raise RuntimeError('unsupported source load')
        if 'entries' not in source:
            # Existing pointers can locate a document without asserting a rule.
            index.setdefault((ref, 'document'), {'id': 'document', 'when': 'on-demand'})
            continue
        entries = source['entries']
        if not isinstance(entries, list) or not entries:
            raise RuntimeError('knowledgeSource.entries must be a non-empty array')
        for entry in entries:
            fields(entry, {'id', 'topic', 'dimension', 'when', 'entrypoints'}, 'entry')
            key = string(entry.get('id'), 'entry.id')
            topic = string(entry.get('topic'), 'entry.topic')
            string(entry.get('when'), 'entry.when')
            if not re.fullmatch(r'[A-Za-z0-9_.-]+', key) or entry.get('dimension') not in DIMENSIONS:
                raise RuntimeError('invalid entry id or dimension')
            routes = entry.get('entrypoints')
            if not isinstance(routes, list) or not routes:
                raise RuntimeError('entry.entrypoints must be a non-empty array')
            for route in routes:
                string(route, 'entry.entrypoints')
            if topic in topics or 'topic' in index.get((ref, key), {}):
                raise RuntimeError('ambiguous knowledge authority or duplicate entry')
            topics.add(topic)
            index[ref, key] = entry
    return index


def validate(decl, clients):
    fields(decl, ROOT_FIELDS, 'declaration')
    if 'version' in decl and (type(decl['version']) is not int or decl['version'] != 1):
        raise RuntimeError('unsupported declaration version')
    if 'trust' in decl and type(decl['trust']) is not bool:
        raise RuntimeError('trust must be boolean; declaration is not runtime authorization')
    tr = decl.get('tracker', {})
    fields(tr, {'kind','workItemIdRequired','idPattern'}, 'tracker')
    if 'kind' in tr: string(tr['kind'], 'tracker.kind')
    if 'workItemIdRequired' in tr and type(tr['workItemIdRequired']) is not bool:
        raise RuntimeError('workItemIdRequired must be boolean')
    if 'idPattern' in tr: string(tr['idPattern'], 'tracker.idPattern')
    if tr.get('workItemIdRequired') and not tr.get('idPattern'):
        raise RuntimeError('workItemIdRequired needs project-owned idPattern')
    cc = decl.get('commitConvention', {})
    fields(cc, {'carriesWorkItem'}, 'commitConvention')
    if 'carriesWorkItem' in cc and type(cc['carriesWorkItem']) is not bool:
        raise RuntimeError('carriesWorkItem must be boolean')
    if cc.get('carriesWorkItem') is False and tr.get('workItemIdRequired'):
        raise RuntimeError('conflicting project work-item requirements')
    if cc.get('carriesWorkItem') is True and not tr.get('workItemIdRequired'):
        raise RuntimeError('commit carriesWorkItem requires tracker.workItemIdRequired')
    if 'lazyPolicy' in decl and decl['lazyPolicy'] != 'complete':
        raise RuntimeError('unsupported lazyPolicy')
    knowledge_index(decl.get('knowledgeSources', []))
    fields(decl.get('pack', {}), {'source','revision'}, 'pack')
    if decl.get('pack') and set(decl['pack']) != {'source','revision'}:
        raise RuntimeError('pack needs both source and revision')
    for k,v in decl.get('pack', {}).items(): string(v, 'pack.'+k)
    settings = decl.get('clientSettings', {})
    fields(settings, set(clients), 'clientSettings')
    for client, values in settings.items():
        fields(values, {'project_doc_max_bytes'}, 'clientSettings.'+client)
        for value in values.values():
            if type(value) is not int or not 32768 <= value <= 1048576:
                raise RuntimeError('project document budget must be 32 KiB to 1 MiB')
    entry = decl.get('additiveEntry', {})
    fields(entry, {'clients','files','field','markerPrefix','tracked'}, 'additiveEntry')
    chosen = entry.get('clients', list(clients))
    if not isinstance(chosen,list) or not chosen or any(c not in clients for c in chosen) or len(set(chosen)) != len(chosen):
        raise RuntimeError('clients must be a non-empty unique supported list')
    fields(entry.get('files', {}), set(clients), 'additiveEntry.files')
    for c,p in entry.get('files', {}).items():
        if p != clients[c]: raise RuntimeError('custom native file paths unsupported; refusing to ignore')
    if entry.get('field', 'developer_instructions') != 'developer_instructions': raise RuntimeError('unsupported additive field')
    if entry.get('markerPrefix','setup-aiwb:') != 'setup-aiwb:': raise RuntimeError('unsupported markerPrefix')
    if entry.get('tracked') is True:
        raise RuntimeError('tracked native config requires explicit ownership reconciliation outside this renderer')
    if 'tracked' in entry and type(entry['tracked']) is not bool: raise RuntimeError('tracked must be boolean')
    profiles = decl.get('profiles', {})
    if not isinstance(profiles,dict): raise RuntimeError('profiles must be object')
    for name,body in profiles.items(): string(name,'profile'); string(body,'profile instructions')
    if 'instructions' in decl: string(decl['instructions'],'instructions')
    if 'startupContext' in decl:
        startup = decl['startupContext']
        fields(startup, {'identityRef', 'memoryRef', 'quota', 'quotaEvidenceRef'}, 'startupContext')
        for name in ('identityRef', 'memoryRef', 'quotaEvidenceRef'):
            if name in startup:
                string(startup[name], 'startupContext.' + name)
        if startup.get('quota', 'unknown') not in ('available', 'insufficient', 'unknown'):
            raise RuntimeError('unsupported startupContext quota observation')
    if 'rulesSource' in decl:
        source = decl['rulesSource']
        fields(source, {'path', 'sha256', 'directory'}, 'rulesSource')
        if 'directory' in source:
            fields(source, {'directory'}, 'managed rulesSource')
            string(source['directory'], 'rulesSource.directory')
        else:
            string(source.get('path'), 'rulesSource.path')
            if not re.fullmatch('[0-9a-f]{64}', str(source.get('sha256', ''))):
                raise RuntimeError('rulesSource requires sha256 pin')
    return chosen


def startup_binding(decl):
    """Describe explicit reference presence and the owner's quota observation."""
    startup = decl.get('startupContext', {})
    evidence = {}
    for field in ('identity', 'memory'):
        reference = startup.get(field + 'Ref')
        evidence[field] = ({'status': 'reference-present', 'ref': reference} if reference else
                           {'status': 'missing' if 'startupContext' in decl else 'unknown'})
    evidence['quota'] = {'supplied_status': startup.get('quota', 'unknown')}
    if 'quotaEvidenceRef' in startup:
        evidence['quota']['ref'] = startup['quotaEvidenceRef']
    blocker = None
    if evidence['identity']['status'] == 'missing':
        blocker = 'selected project identity reference is missing'
    elif evidence['quota']['supplied_status'] == 'insufficient':
        blocker = 'selected project reports insufficient quota'
    return evidence, blocker


def project_source_path(repo, value):
    path = Path(value)
    if not path.is_absolute():
        root = Path(repo).resolve()
        path = root / path
        if os.path.commonpath([str(root), str(path.resolve())]) != str(root):
            raise RuntimeError('relative rule source escapes project')
    return Path(context_io.guard(path))


def managed_rule_directory(decl, repo):
    value = decl.get('rulesSource', {}).get('directory')
    return project_source_path(repo, value) if value is not None else None


def managed_rule_snapshot(directory, revision=None):
    if revision is None:
        marker = Path(context_io.guard(directory / 'active.json'))
        state = json.loads(marker.read_bytes())
        if (not isinstance(state, dict) or set(state) != {'version', 'sha256'}
                or type(state['version']) is not int or state['version'] != 1):
            raise RuntimeError('invalid managed rules activation')
        revision = state['sha256']
    if not isinstance(revision, str) or not re.fullmatch(r'[0-9a-f]{64}', revision):
        raise RuntimeError('invalid managed rules revision')
    path = Path(context_io.guard(directory / 'releases' / (revision + '.md')))
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != revision:
        raise RuntimeError('managed rule source digest mismatch')
    text = raw.decode('utf-8').replace('\r\n', '\n').replace('\r', '\n')
    return revision, string(text, 'rules')


def activate_rules(directory, source):
    raw = Path(context_io.guard(source)).read_bytes()
    string(raw.decode('utf-8'), 'rules')
    revision = hashlib.sha256(raw).hexdigest()
    marker = directory / 'active.json'
    with context_io.locks([str(marker)]):
        before = context_io.fingerprint(marker)
        if before is not None and managed_rule_snapshot(directory)[0] == revision:
            return revision
        snapshot = directory / 'releases' / (revision + '.md')
        existing = context_io.fingerprint(snapshot)
        if existing is None:
            context_io.atomic_write(snapshot, raw, expected=None)
        elif existing != revision:
            raise RuntimeError('managed rule source digest mismatch')
        context_io.atomic_write(marker, json.dumps({'version': 1, 'sha256': revision}) + '\n',
                                expected=before)
    return revision


def rule_text(decl, profile, repo, *, managed_text=None):
    parts = []
    direct = decl.get('profiles', {}).get(profile, decl.get('instructions'))
    if direct: parts.append(direct)
    source = decl.get('rulesSource')
    if source and 'directory' in source:
        if managed_text is None:
            _, managed_text = managed_rule_snapshot(managed_rule_directory(decl, repo))
        parts.append(managed_text)
    elif source:
        path = project_source_path(repo, source['path'])
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != source['sha256']:
            raise RuntimeError('project rule source digest mismatch')
        parts.append(raw.decode('utf-8'))
    tr = decl.get('tracker', {})
    if tr.get('workItemIdRequired'):
        parts.append('Tracker: %s. Every commit / MR must carry project work-item pattern %s.' % (tr.get('kind','project'),tr['idPattern']))
    for source in decl.get('knowledgeSources', []):
        parts.append('Load owning project source on demand: '+source['ref'])
    if decl.get('lazyPolicy') == 'complete':
        parts.append('Resolve and verify the complete project source chain before acting.')
    if decl.get('pack'):
        pack=decl['pack']
        parts.append('Selected instruction pack: %s @ %s.' % (pack.get('source','project'),pack.get('revision','unspecified')))
    if not parts:
        return None
    return '\n'.join(parts)
