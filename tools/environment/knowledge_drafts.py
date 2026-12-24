"""Private Markdown candidates. Only the checkout binding selects a directory."""
import json
import os
import re

import context_io as io


GUIDANCE = (
    '遇到用户纠正、耗时排查、文档漂移、可复用能力、隐含限制、旧知识失效时判断能否复用。'
    '跳过一次性拼写等琐事。发现时立即记录，新发现用 capture，纠正原条目用 feedback --source 来源 --id 条目 --revision 已读修订。'
    '两者加 --entrypoint 当前入口，标准输入 JSON 仅含 finding（发现）、conclusion（初步结论或疑问）、evidence（依据）三个短字符串，'
    '排除凭据、原始会话和日志。仅写登记私人草稿箱，无需逐条询问，采纳和发布另行授权。'
    '结束时查漏、补证和去重。同一问题沿用 --ref 草稿引用，独立复发用 --event 观察ID，重放沿用该ID。'
    '无权只展示候选，失败说明未保存，不换位置。仅新增、实质补证、订正、失效或失败时简报。'
)
SENSITIVE = re.compile(
    r'(?i)\b(?:authorization|cookie|password|passwd|secret|token|api[_-]?key)\s*[:=]|'
    r'\bbearer\s+\S+|-----BEGIN .*PRIVATE KEY|://[^/\s]+:[^/\s]+@|'
    r'\b(?:sk-|gh[pousr]_|github_pat_)[\w-]{10,}|(?:^|\s)(?:user|assistant|system|developer)\s*:')
FIELDS = {'finding', 'conclusion', 'evidence'}


def summary(value):
    return (isinstance(value, str) and value.strip() and value.isprintable()
            and len(value) <= 512 and not SENSITIVE.search(value))


def validate(note, entrypoint, event):
    if (not isinstance(note, dict) or set(note) != FIELDS or not summary(entrypoint)
            or not all(map(summary, note.values())) or event is not None and not summary(event)):
        raise ValueError('use short, redacted summaries')


def prefix(target):
    kind = 'feedback' if 'revision' in target else 'capture'
    return kind + '-' + io.sha256_text(json.dumps(target, sort_keys=True)) + '-'


def render(draft):
    return '# Private knowledge candidate\n\n```json\n' + json.dumps(
        draft, ensure_ascii=False, indent=2, sort_keys=True) + '\n```\n'


def load(path, target):
    io.guard(path, writable=False)
    st = path.stat()
    if (not path.is_file() or st.st_nlink != 1 or st.st_mode & 0o077
            or not st.st_mode & 0o400):
        raise PermissionError
    states = ('pending', 'resolved') if 'revision' in target else ('draft', 'adopted')
    raw = path.read_bytes()
    draft = json.loads(raw.decode('utf-8').partition('```json\n')[2].removesuffix('\n```\n'))
    if (not isinstance(draft, dict) or render(draft).encode() != raw
            or set(draft) - {'review'} != {'ref', 'target', 'status', 'observations'}
            or draft['ref'] != path.name or draft['target'] != target
            or draft['status'] not in states
            or not isinstance(draft['observations'], list) or not draft['observations']):
        raise ValueError('review draft')
    if 'review' in draft:
        review = draft['review']
        if (not isinstance(review, dict) or set(review) - {'reviewed'} != {
                'request', 'previous_block', 'previous_revision', 'revision', 'source', 'id',
                'action', 'basis', 'evidence', 'time'} or not all(
                    isinstance(value, str) and value for k, value in review.items() if k != 'reviewed')
                or not isinstance(review.get('reviewed', {}), dict)):
            raise ValueError('review decision')
    elif draft['status'] == 'adopted':
        raise ValueError('missing decision')
    for row in draft['observations']:
        if (not isinstance(row, dict) or set(row) != FIELDS | {'time', 'event'}
                or not summary(row['time'])):
            raise ValueError('review observation')
        validate({k: row[k] for k in FIELDS}, target['entrypoint'], row['event'])
    if path.name != reference(target, draft['observations'][0]['finding']):
        raise ValueError('review candidate reference')
    return draft, io.sha256_text(raw.decode())


def reference(target, finding):
    return prefix(target) + io.sha256_text(' '.join(finding.split())) + '.md'


def save(directory, target, note, event, ref):
    validate(note, target['entrypoint'], event)
    if directory is None:
        return dict(status='denied', written=False, notify=True, candidate=note)
    scope = prefix(target)
    if ref is not None and not re.fullmatch(scope + r'[0-9a-f]{64}\.md', ref):
        return dict(status='invalid_input', written=False, notify=True)
    path = directory / (ref or reference(target, note['finding']))
    with io.locks([path]):
        io.guard(path)
        if path.exists():
            draft, digest = load(path, target)
            if 'review' in draft or draft['status'] == 'resolved':
                return dict(status='conflict', written=False, notify=True, ref=path.name)
        elif ref is not None:
            return dict(status='not_found', written=False, notify=True)
        else:
            draft = dict(ref=path.name, target=target, observations=[],
                         status='pending' if 'revision' in target else 'draft')
            digest = None
        rows = draft['observations']
        observation = dict(note, event=event)
        for row in rows:
            if all(row[k] == v for k, v in observation.items()):
                return dict(status='unchanged', ref=path.name, draft_revision=digest, written=False, notify=False)
            if event is not None and row['event'] == event:
                return dict(status='conflict', ref=path.name, written=False, notify=True)
        rows.append(dict(observation, time=io.utc_iso()))
        text = render(draft)
        io.atomic_write(path, text, expected=digest, mode=0o600)
        return dict(status='created' if len(rows) == 1 else 'supplemented',
                    ref=path.name, draft_revision=io.sha256_text(text), written=True, notify=True)


def pending(directory, target):
    """Never open a different project's, entrypoint's or revision's feedback."""
    scope = prefix(target)
    for name in sorted(os.listdir(directory)):
        if re.fullmatch(scope + r'[0-9a-f]{64}\.md', name):
            draft, digest = load(directory / name, target)
            if draft['status'] == 'pending':
                yield dict(target, status='pending', ref=name, draft_revision=digest,
                           reason=draft['observations'][0]['finding'])
