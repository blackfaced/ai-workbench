"""Prepare registered checkouts before native client startup."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from context_evidence import match_prompt_input
import context_declaration
import context_io
from context_release import ENTRY_ENV, read_release, release_command
from project_context import CLIENTS, global_trust_path, instruction_text, trust_statuses

RECEIPTS = ('botmux-startup.json', 'cli-startup.json', 'native-worktree-startup.json')
SKILL_SLOTS = ('.agents/skills', '.claude/skills')


def digest(path):
    return context_io.fingerprint(path, writable=False)


def git(root, *args):
    r = context_io.git_checkout(root, *args, capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError('Git identity check failed')
    return r.stdout.strip()


def git_tracked(root, paths):
    """Return the subset of relative POSIX paths tracked by Git (exact or directory prefix)."""
    unique = list(dict.fromkeys(paths))
    if not unique:
        return set()
    if any(not p or '\0' in p for p in unique):
        raise RuntimeError('invalid Git path')
    r = context_io.git_checkout(
        root, 'ls-files', '-z', '--', *(':(literal)' + p for p in unique),
        capture_output=True, text=True, encoding='utf-8',
    )
    if r.returncode:
        raise RuntimeError('Git identity check failed')
    tracked_files = [p for p in r.stdout.split('\0') if p]
    if not tracked_files:
        return set()
    exact = set(tracked_files)
    ancestors = set()
    for item in tracked_files:
        parts = item.split('/')
        for i in range(1, len(parts)):
            ancestors.add('/'.join(parts[:i]))
    return {rel for rel in unique if rel in exact or rel in ancestors}


def git_ignored(root, paths):
    """Return the subset of relative POSIX paths ignored by Git."""
    unique = list(dict.fromkeys(paths))
    if not unique:
        return set()
    if any(not p or '\0' in p for p in unique):
        raise RuntimeError('invalid Git path')
    payload = '\0'.join(unique) + '\0'
    r = context_io.git_checkout(
        root, 'check-ignore', '--stdin', '-z',
        input=payload, capture_output=True, text=True, encoding='utf-8',
    )
    if r.returncode not in (0, 1):
        raise RuntimeError('Git ignore check failed')
    if r.returncode == 1 or not r.stdout:
        return set()
    return {p for p in r.stdout.split('\0') if p}


def read_json(path):
    context_io.guard(path, writable=False)
    return json.loads(Path(path).read_text())


def pinned(path, sha):
    if not sha or digest(path) != sha:
        raise RuntimeError('registered source drift: ' + str(path))


def registered_target(registry, cwd):
    """Use actual checkout and Git common-dir identity, including from a subdirectory."""
    if registry.get('version') != 1:
        raise RuntimeError('unsupported startup registry')
    cwd = Path(cwd).resolve()
    arguments = ('rev-parse', '--path-format=absolute', '--show-toplevel', '--git-common-dir', '--git-path', 'index')
    try:
        selection = git(cwd, *arguments)
        root, common, _ = selection.splitlines()
    except RuntimeError:
        if (cwd / '.git').exists():
            raise RuntimeError('checkout Git identity is unavailable')
        return None
    common = str(Path(common).resolve(strict=True))
    entry = registry['projects'].get(common)
    if entry is not None and context_io.GIT_CHECKOUT_ENV.intersection(os.environ):
        effective = subprocess.run(['git', '-C', str(cwd), *arguments], capture_output=True, text=True, timeout=20)
        paths = tuple(Path(path).resolve() for path in selection.splitlines())
        effective_paths = tuple(Path(path).resolve() for path in effective.stdout.splitlines())
        if effective.returncode or effective_paths != paths:
            raise RuntimeError('Git environment redirects the selected checkout or index')
    return (Path(root).resolve(), common, entry) if entry is not None else None


def _validate_private_skill_slots(entry, target):
    packages = entry.get('private_skills', {})
    if not isinstance(packages, dict):
        raise RuntimeError('private_skills must map names to pinned packages')
    slots = []
    for name, package in packages.items():
        if not re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*', name):
            raise RuntimeError('invalid private skill name')
        if not isinstance(package, dict) or not isinstance(package.get('source'), str):
            raise RuntimeError('invalid private skill registration: ' + name)
        source = Path(package['source'])
        if not source.is_absolute() or source.resolve(strict=True) != source or not source.is_dir():
            raise RuntimeError('private skill requires a canonical package directory: ' + name)
        files = {}
        for path in source.rglob('*'):
            if path.is_symlink() or not (path.is_dir() or path.is_file()):
                raise RuntimeError('unsupported private skill package entry: ' + name)
            if path.is_file():
                files[path.relative_to(source).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
        if 'SKILL.md' not in files or files != package.get('files'):
            raise RuntimeError('private skill package differs from registration: ' + name)
        for discovery in SKILL_SLOTS:
            rel = f'{discovery}/{name}'
            dest = target / rel
            try:
                context_io.guard(dest.parent, writable=False)
            except RuntimeError as exc:
                slot_dir = Path(os.path.abspath(dest.parent))
                if (str(exc) == f'symlink refused: {slot_dir}'
                        and not any(ancestor.is_symlink() for ancestor in slot_dir.parents)):
                    raise RuntimeError(
                        f'{exc}; whole-directory {discovery} symlink conflicts with private_skills '
                        f'(replace with a real directory and per-entry symlinks)'
                    ) from exc
                raise
            slots.append((rel, dest, source))
    return slots


def _resolve_private_skill_links(slots, target, *, tracked=None, ignored=None):
    if not slots:
        return {}
    rels = [rel for rel, _, _ in slots]
    if tracked is None:
        tracked = git_tracked(target, rels)
    if ignored is None:
        ignored = git_ignored(target, rels)
    links = {}
    for rel, dest, source in slots:
        if rel in tracked or rel not in ignored:
            raise RuntimeError('private skill entry must be untracked and excluded: ' + rel)
        if dest == source or (dest.is_symlink() and dest.resolve() == source):
            continue
        if dest.exists() or dest.is_symlink():
            raise RuntimeError('private skill entry conflict: ' + rel)
        context_io.guard_write(dest)
        links[dest] = source
    return links


def private_skill_links(entry, target, *, tracked=None, ignored=None):
    """Preflight every registered package and both discovery entries before writing."""
    slots = _validate_private_skill_slots(entry, target)
    return _resolve_private_skill_links(slots, target, tracked=tracked, ignored=ignored)


def verify_private_skills(entry, target, binary):
    packages = entry.get('private_skills', {})
    if not packages:
        return {}
    probe = Path(__file__).with_name('skills_discovery.py')
    result = subprocess.run([sys.executable, str(probe), str(binary), str(target)],
                            cwd=target, capture_output=True, text=True, timeout=60)
    if result.returncode:
        raise RuntimeError('private skill discovery failed')
    inventory = [row.split('\t', 1) for row in result.stdout.splitlines()]
    for name, package in packages.items():
        paths = {Path(path).resolve() for skill, path in inventory if skill == name}
        if paths != {Path(package['source']) / 'SKILL.md'}:
            raise RuntimeError('private skill absent or ambiguous in client discovery: ' + name)
    return {name: True for name in packages}


def _probe_prompt_input(executable, options, cwd, *, instructions, rule_pin, team):
    raw = run([executable, *options, 'debug', 'prompt-input',
               'Read-only startup context verification.'], cwd)
    return match_prompt_input(
        json.loads(raw), project_instructions=instructions,
        rule_pin=rule_pin, team_guidance=team,
    )


def verify_native_clients(entry, target, native_cwd, clients, probe_options,
                          *, instructions, rule_pin, team):
    """Run read-only native prompt-input and private-skill probes in parallel."""
    client_order = list(clients.items())
    has_private_skills = bool(entry.get('private_skills')) and 'codex' in clients
    max_workers = max(1, len(client_order) + (1 if has_private_skills else 0))
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        prompt_futures = {
            client: pool.submit(
                _probe_prompt_input, executable, probe_options[client], native_cwd,
                instructions=instructions, rule_pin=rule_pin, team=team,
            )
            for client, executable in client_order
        }
        skills_future = (
            pool.submit(verify_private_skills, entry, target, clients['codex'])
            if has_private_skills else None
        )
        checks = {}
        probe_warnings = []
        for client, _ in client_order:
            checks[client] = prompt_futures[client].result()
            # Project instructions and rule pin are core context: their
            # absence blocks startup. Team guidance (AGENTS.md) is best-effort:
            # clients may truncate oversized AGENTS.md during prompt assembly,
            # so a missing full-text match warns instead of blocking.
            hard = [k for k, v in checks[client].items() if not v and k != 'team_guidance']
            if hard:
                raise RuntimeError('native context loading failed: ' + client + ' (' + ', '.join(hard) + ')')
            if not checks[client]['team_guidance']:
                probe_warnings.append('team guidance not fully loaded: ' + client)
            if client == 'codex' and skills_future is not None:
                checks[client]['private_skills'] = skills_future.result()
    return checks, probe_warnings


def active_installer(base, path, expected, actual, version=None):
    root, manifest, manifest_sha = read_release(base, path, version)
    status = 'UPGRADED' if expected and actual != expected else 'CURRENT'
    evidence = {'status': status, 'version': root.name, 'expected': expected,
                'actual': actual, 'release_sha256': manifest_sha}
    return evidence, release_command(root, manifest, 'project_context.py')


def installer_status(path, expected):
    """A verified owner-managed upgrade is advisory, not source corruption."""
    actual = digest(path)
    stable_entry = os.environ.get(ENTRY_ENV)
    if stable_entry:
        if str(path) != stable_entry:
            raise RuntimeError('startup entry differs from registered installer')
        # The entry already selected this module's release. Resolve the same
        # retained version even if another process has changed active.
        root = Path(__file__).resolve().parent
        return active_installer(root.parent, path, expected, actual, root.name)
    if actual == expected and expected:
        return {'status': 'CURRENT', 'expected': expected, 'actual': actual}, [str(path)]
    if not actual:
        raise RuntimeError('registered installer missing: ' + str(path))
    # Authenticate a changed entry through the managed release reader before
    # executing any replacement.
    base = Path.home() / '.local/share/setup-aiwb-tools/releases'
    return active_installer(base, path, expected, actual)


def run(command, cwd, *, environment=None):
    r = subprocess.run(command, cwd=cwd, env=environment, stdin=subprocess.DEVNULL,
                       capture_output=True, text=True, timeout=60)
    if r.returncode:
        # Renderer diagnostics can contain private instruction text. Keep them
        # out of both the TUI and receipt; identify the failed phase instead.
        phase = 'native prompt-input' if any(command[i:i+2] == ['debug','prompt-input'] for i in range(len(command)-1)) else ('check' if '--check' in command else 'apply')
        raise RuntimeError('preflight command failed: %s %s (exit %d)' % (Path(command[0]).name, phase, r.returncode))
    return r.stdout


def analysis_status(entry, target):
    """Analysis applicability is evidence, not permission to start a client."""
    revision = entry.get('analysis_revision')
    if revision is not None and (not isinstance(revision, str) or len(revision) not in (40, 64) or any(c not in '0123456789abcdef' for c in revision)):
        raise RuntimeError('analysis revision must be an immutable commit id')
    files = entry['source_files']
    for rel in files:
        if Path(rel).is_absolute() or '..' in Path(rel).parts:
            raise RuntimeError('invalid analysis source path')
    result = {'revision': revision, 'target_revision': git(target, 'rev-parse', 'HEAD'),
              'status': 'UNVERIFIED', 'reason': 'baseline_missing',
              'checked_files': 0, 'differences': []}
    if not revision or not files:
        return result
    if result['target_revision'] != revision:
        # A parallel/older branch need not contain the baseline's modules.
        # Do not compare that branch against another revision's file inventory.
        result['reason'] = 'different_revision'
        return result
    for rel, sha in files.items():
        actual = digest(target / rel)
        if actual != sha:
            result['differences'].append({'path': rel, 'expected': sha, 'actual': actual})
    result['checked_files'] = len(files)
    result['status'] = 'STALE' if result['differences'] else 'CURRENT'
    result['reason'] = 'working_tree_changed' if result['differences'] else 'matches_baseline'
    return result


def launch_identity(path):
    """Size and mtime of the resolved client; an update edits both."""
    try:
        resolved = Path(path).resolve(strict=True)
        st = resolved.stat()
    except (OSError, RuntimeError):
        return None
    return {'path': str(resolved), 'size': st.st_size, 'mtime_ns': st.st_mtime_ns}


def global_instructions(client):
    """Observe known instruction file slots without opening them."""
    if client != 'codex':
        return {}
    root = Path(os.environ.get('CODEX_HOME') or Path.home()/'.codex')
    return {name: launch_identity(root/name) for name in ('AGENTS.md', 'AGENTS.override.md')}


def project_trust_digest(source, target, clients):
    """Hash the registered checkout trust decisions in both clients."""
    checkouts = {str(source), str(target)}
    trust = {}
    try:
        for client in clients:
            path = Path(global_trust_path(client))
            context_io.guard(path, writable=False)
            try:
                text = path.read_text(encoding='utf-8')
            except FileNotFoundError:
                text = ''
            trust[client] = trust_statuses(text, checkouts)
    except (OSError, RuntimeError, ValueError, TypeError, AttributeError):
        # Let the normal renderer and native checks handle unreadable config.
        return None
    return hashlib.sha256(json.dumps(trust, sort_keys=True).encode()).hexdigest()


def verified_fingerprint(registry_path, declaration, target, head, team_hash, clients,
                         companions, installer_sha, *, client_options_sha256,
                         project_trust_sha256, rule_pin):
    """Record the inputs to compare on a later startup."""
    return {
        'registry_sha256': digest(registry_path),
        'declaration_sha256': digest(declaration),
        'installer_sha256': installer_sha,
        'rule_pin': rule_pin,
        'target_head': head,
        'team_sha256': team_hash,
        'native_configs': {rel: digest(target / rel) for rel in ['.codex/config.toml', '.trae/traecli.toml']},
        'clients': {name: launch_identity(path) for name, path in clients.items()},
        'global_instructions': {name: global_instructions(name) for name in clients},
        'client_options_sha256': client_options_sha256,
        'project_trust_sha256': project_trust_sha256,
        'companions': {str(dest.relative_to(target)): digest(dest) for src, dest, current in companions},
    }


def reusable_receipt(path, fingerprint, native_cwd):
    """Return a prior PASS receipt only while everything it verified still holds."""
    try:
        prior = read_json(path)
    except (OSError, ValueError, RuntimeError):
        return None
    if (not isinstance(prior, dict) or prior.get('status') != 'PASS'
            or not isinstance(prior.get('verified_at'), str)):
        return None
    if prior.get('launch_fingerprint') != fingerprint:
        return None
    if prior.get('native_cwd') != str(native_cwd):
        return None
    checks = prior.get('checks')
    if not isinstance(checks, dict) or any(not isinstance(checks.get(client), dict) for client in fingerprint['clients']):
        return None
    return prior


def expected_project_instructions(decl, source, rule_pin, workenv, managed_text=None):
    directory = context_declaration.managed_rule_directory(decl, source)
    if directory is None:
        return decl['instructions']
    if managed_text is None:
        _, managed_text = context_declaration.managed_rule_snapshot(directory, rule_pin)
    rules = context_declaration.rule_text(decl, 'project', source, managed_text=managed_text)
    return instruction_text(rule_pin, workenv, rules).strip('\n')


def inspect_startup(registry_path, cwd, *, check=False):
    """Report current preparation evidence without applying or probing a client."""
    return prepare(registry_path, cwd, receipt_name=None, inspect=True, check=check)


def inspection(command, source, target, selected, report, fingerprint, *, check, pending):
    current = {}
    receipt_paths = [target / '.ai-workbench/project-context' / name for name in RECEIPTS]
    if fingerprint['project_trust_sha256'] is not None and not pending:
        for path in receipt_paths:
            candidate = reusable_receipt(path, fingerprint, selected)
            if candidate and candidate['verified_at'] > current.get('verified_at', ''):
                current = candidate
                report['native_observation'] = {'receipt': str(path), 'verified_at': candidate['verified_at']}
    report['clients'] = {}
    for client, binary in fingerprint['clients'].items():
        config = fingerprint['native_configs'][CLIENTS[client]]
        observed = current.get('checks', {}).get(client, {})
        report['clients'][client] = {
            'binary': binary,
            'configuration': 'present' if config else 'missing',
            'discovery': 'prior-probe' if observed.get('private_skills') else 'unknown',
            'loading': 'prior-probe' if observed.get('project_instructions') else 'unknown',
            'global_injection': {
                'observed_instruction_files': [name for name, entry in
                                               fingerprint['global_instructions'][client].items() if entry],
                'remaining_scope': 'unknown',
            },
        }
    report['status'] = 'READY'
    options = dict(cwd=source, env=context_io.checkout_environment(), stdin=subprocess.DEVNULL,
                   capture_output=True, timeout=60)
    plan = subprocess.run([*command, '--dry-run'], **options)
    if plan.returncode:
        report.update(status='BLOCKED', reason='renderer_refused_plan')
        return report
    if not current:
        reason = None
        for path in receipt_paths:
            try:
                context_io.guard_write(path)
                break
            except RuntimeError as exc:
                reason = str(exc)
        else:
            report.update(status='BLOCKED', reason=reason)
            return report
    if check:
        result = subprocess.run([*command, '--check', '--dry-run'], **options)
        report['status'] = 'DRIFT' if result.returncode or pending else 'CURRENT'
    return report


def prepare(registry_path, cwd, *, receipt_name, native_cwd=None, client_options=None,
            reuse=False, persist_receipt=True, rules_revision=None, inspect=False, check=False):
    """Prepare a registered checkout and return its native startup receipt."""
    registry_hash = digest(registry_path)
    registry = read_json(registry_path)
    selected = Path(cwd).resolve(strict=True)
    # Only an exact Git common-dir registration grants project/trust writes.
    registration = registered_target(registry, selected)
    if registration is None:
        return {'status': 'unregistered', 'cwd': str(selected)}
    target, common, entry = registration
    if target != selected and not inspect:
        raise RuntimeError('registered startup requires the checkout root')
    source = Path(entry['repo'])
    if source.resolve() != source:
        raise RuntimeError('source repository must use its canonical path')
    if source != target and str(Path(git(source, 'rev-parse', '--path-format=absolute', '--git-common-dir')).resolve()) != common:
        raise RuntimeError('source repository identity drift')
    declaration = Path(entry['declaration'])
    installer = Path(registry['installer']['path'])
    # Serialize preparation across entry points and older pinned releases,
    # which use this same lock key. Renderer locks protect shared trust files.
    warnings = []
    lock = nullcontext() if inspect else context_io.locks([str(source / '.ai-workbench/botmux-startup')])
    with lock:
        pinned(registry_path, registry_hash)
        installed, renderer = installer_status(installer, registry['installer'].get('sha256'))
        installer_identity = installed.get('release_sha256', installed['actual'])
        if installed['status'] == 'UPGRADED':
            warnings.append('verified installer version differs from startup registration: ' + installed['version'])
        pinned(declaration, entry['declaration_sha256'])
        decl = read_json(declaration)
        declared_clients = context_declaration.validate(decl, CLIENTS)
        binding, blocked_binding = context_declaration.startup_binding(decl)
        if blocked_binding:
            if inspect:
                return {'status': 'BLOCKED', 'reason': blocked_binding, 'binding': binding,
                        'source': str(source), 'cwd': str(target), 'common_dir': common}
            raise RuntimeError(blocked_binding)
        rules_directory = context_declaration.managed_rule_directory(decl, source)
        if rules_directory is None:
            rule_pin, managed_text = entry['pin'], None
        else:
            rule_pin, managed_text = context_declaration.managed_rule_snapshot(rules_directory, rules_revision)
        for path, sha in entry['companions'].items():
            pinned(Path(path), sha)
        analysis = analysis_status(entry, target)
        team_path = target / 'AGENTS.md'
        team_copy = False
        if entry.get('private_team_guidance') is True:
            # Some owners maintain locally excluded AGENTS.md. Provision only
            # this explicitly registered artifact, never a tracked team file.
            pinned(source / 'AGENTS.md', entry['team_sha256'])
            for root in dict.fromkeys((source, target)):
                if 'AGENTS.md' in git_tracked(root, ['AGENTS.md']):
                    raise RuntimeError('private guidance is Git-tracked')
                if 'AGENTS.md' not in git_ignored(root, ['AGENTS.md']):
                    raise RuntimeError('private guidance is not locally excluded')
            team_copy = digest(team_path) is None
        team_hash = entry['team_sha256'] if team_copy else digest(team_path)
        team = ((source / 'AGENTS.md') if team_copy else team_path).read_text().strip()
        if not team:
            raise RuntimeError('team guidance is empty')
        if team_hash != entry['team_sha256']:
            tracked_team = 'AGENTS.md' in git_tracked(target, ['AGENTS.md'])
            if entry.get('private_team_guidance') is True or not tracked_team:
                raise RuntimeError('private team guidance requires refresh')
            # Tracked guidance belongs to the selected checkout, including its
            # local edits. Verify native loading of this content; never replace it.
        for client, executable in registry['clients'].items():
            if client not in ['codex', 'trae'] or not Path(executable).is_absolute():
                raise RuntimeError('unsupported client registration')
            if not Path(executable).is_file() or not os.access(executable, os.X_OK):
                raise RuntimeError('registered client executable unavailable: ' + client)
        if set(registry['clients']) != {'codex', 'trae'}:
            raise RuntimeError('both native clients must be verified')
        # Existing common-dir exclusions are shared by all worktrees. Never
        # add a broad ignore or trust a parent directory at startup.
        client_paths = list(CLIENTS.values())
        for rel in client_paths:
            context_io.guard(target / rel, writable=False)
        skill_slots = _validate_private_skill_slots(entry, target)
        write_targets = {}

        def claim(path, owner):
            for claimed, claimant in write_targets.items():
                if context_io.write_claims_overlap(path, claimed):
                    raise RuntimeError(f'write ownership conflict: {path} ({owner}), {claimed} ({claimant})')
            write_targets[path] = owner

        for client in declared_clients:
            for checkout in dict.fromkeys((source, target)):
                claim(checkout / CLIENTS[client], 'project-context:' + client)
            claim(Path(global_trust_path(client)), 'project-context:trust:' + client)
        if entry.get('private_team_guidance') is True:
            claim(team_path, 'startup registry:private_team_guidance')
        for slot in SKILL_SLOTS:
            for name in entry.get('private_skills', {}):
                claim(target / slot / name, 'startup registry:private_skills')
        companions = []
        for rel, artifact in entry.get('native_companions', {}).items():
            if artifact.get('worktrees_only') is True and target == source:
                continue
            relative = Path(rel)
            parts = relative.parts
            if len(parts) < 2 or parts[0] not in ['.trae','.codex'] or '..' in parts:
                raise RuntimeError('invalid native companion target')
            owner = 'startup registry:native_companions:' + rel
            rel, dest = relative.as_posix(), target / relative
            claim(dest, owner)
            if rel in CLIENTS.values():
                raise RuntimeError('invalid native companion target')
            context_io.guard(dest, writable=False)
            companions.append((rel, dest, artifact))
        skill_rels = [rel for rel, _, _ in skill_slots]
        companion_rels = [rel for rel, _, _ in companions]
        ignored = git_ignored(target, [*client_paths, *skill_rels, *companion_rels])
        tracked = git_tracked(target, [*skill_rels, *companion_rels])
        for rel in client_paths:
            if rel not in ignored:
                raise RuntimeError('private native path is not locally excluded')
        skill_links = _resolve_private_skill_links(skill_slots, target, tracked=tracked, ignored=ignored)
        copies = []
        for rel, dest, artifact in companions:
            src = Path(artifact['source'])
            current = digest(dest)
            pinned(src, artifact['sha256'])
            if rel in tracked:
                raise RuntimeError('native companion is Git-tracked: ' + rel)
            if rel not in ignored:
                raise RuntimeError('native companion is not locally excluded: ' + rel)
            if current is not None and current != artifact['sha256'] and artifact.get('seed_only') is not True:
                raise RuntimeError('native companion conflict; preserve existing file: ' + rel)
            if current is None:
                context_io.guard_write(dest)
            copies.append((src, dest, current))
        if team_copy:
            context_io.guard_write(team_path)
        command = [*renderer, '--repo', str(source), '--declaration',
                   str(declaration), '--profile', 'project', '--pin', rule_pin,
                   '--workenv', entry['workenv']]
        if rules_directory is not None:
            command += ['--managed-rules-revision', rule_pin]
        if target != source:
            command += ['--worktree', str(target)]
        # Registry installation is explicit owner authorization for the exact
        # checkout selected within this registered Git repository.
        command += ['--manage-trust']
        if not inspect and receipt_name not in RECEIPTS:
            raise RuntimeError('unsupported receipt name')
        probe_options = {
            client: list((client_options or {}).get(client, ()))
            for client in registry['clients']
        }
        options_sha = hashlib.sha256(json.dumps(probe_options, sort_keys=True).encode()).hexdigest()
        trust_sha = project_trust_digest(source, target, registry['clients']) if reuse or inspect else None
        if inspect:
            fingerprint = verified_fingerprint(registry_path, declaration, target,
                                               analysis['target_revision'], team_hash, registry['clients'],
                                               copies, installer_identity, client_options_sha256=options_sha,
                                               project_trust_sha256=trust_sha, rule_pin=rule_pin)
            project = {'cwd': str(target), 'native_cwd': str(selected), 'source': str(source),
                       'common_dir': common, 'target_head': analysis['target_revision'], 'pin': rule_pin,
                       'registry_sha256': registry_hash, 'declaration_sha256': fingerprint['declaration_sha256'],
                       'installer': installed, 'private_guidance_pending': team_copy,
                       'declaration': str(declaration), 'binding': binding, 'declared_clients': declared_clients,
                       'write_targets': {str(path): owner for path, owner in write_targets.items()}}
            pending = bool(skill_links or team_copy or any(current is None for _, _, current in copies))
            return inspection(command, source, target, selected, project, fingerprint, check=check, pending=pending)
        if trust_sha is not None:
            # A direct CLI launch repeats this preflight many times a day; rerun
            # the expensive apply/check/native-loading path only when something
            # it verified has actually changed.
            prior_fingerprint = verified_fingerprint(registry_path, declaration, target,
                                                     analysis['target_revision'], team_hash,
                                                     registry['clients'], copies, installer_identity,
                                                     client_options_sha256=options_sha,
                                                     project_trust_sha256=trust_sha, rule_pin=rule_pin)
            prior = reusable_receipt(target / '.ai-workbench/project-context' / receipt_name,
                                     prior_fingerprint, native_cwd or target)
            if (prior is not None and not team_copy and not skill_links and
                    set(prior['checks']['codex'].get('private_skills', {})) == set(entry.get('private_skills', {}))):
                # A user-level disable or name collision can change discovery
                # without changing the checkout or its native configuration.
                verify_private_skills(entry, target, registry['clients']['codex'])
                if project_trust_digest(source, target, registry['clients']) == trust_sha:
                    return prior
        output = target / '.ai-workbench/project-context' / receipt_name
        if persist_receipt:
            context_io.guard_write(output)
        renderer_environment = context_io.checkout_environment()
        run(command + ['--apply'], source, environment=renderer_environment)
        # The renderer may provision missing trust. Observe it before checking
        # and probing so a later edit cannot become part of this PASS.
        trust_sha = project_trust_digest(source, target, registry['clients'])
        run(command + ['--check'], source, environment=renderer_environment)
        if team_copy:
            context_io.atomic_write(team_path, (source / 'AGENTS.md').read_bytes(), expected=None)
        for src, dest, current in copies:
            if current is None:
                context_io.atomic_write(dest, src.read_bytes(), expected=None)
        for dest, package in skill_links.items():
            context_io.guard_write(dest)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.symlink_to(package, target_is_directory=True)
        instructions = expected_project_instructions(decl, source, rule_pin, entry['workenv'], managed_text)
        checks, probe_warnings = verify_native_clients(
            entry, target, native_cwd or target, registry['clients'], probe_options,
            instructions=instructions, rule_pin=rule_pin, team=team,
        )
        warnings.extend(probe_warnings)
        if trust_sha is not None and trust_sha != project_trust_digest(source, target, registry['clients']):
            raise RuntimeError('project trust changed during startup verification')
        receipt = {'status':'PASS', 'verified_at':datetime.datetime.now(datetime.timezone.utc).isoformat(),
                   'cwd':str(target), 'source':str(source), 'common_dir':common,
                   'target_head':analysis['target_revision'], 'pin':rule_pin,
                   'analysis':analysis, 'team_guidance':{'sha256':team_hash, 'differs_from_registration':team_hash != entry['team_sha256']},
                   'binding':binding,
                   'registry_sha256':digest(registry_path), 'declaration_sha256':digest(declaration),
                   'installer':installed, 'checks':checks, 'warnings':warnings, 'native_companions': {str(dest.relative_to(target)): {'sha256':digest(dest), 'source':str(src), 'created':current is None} for src,dest,current in copies}}
        receipt['native_cwd'] = str(native_cwd or target)
        receipt['private_guidance_created'] = team_copy
        # Re-read after the writes above: the next launch compares against what
        # this pass actually left on disk, not what it was about to write.
        receipt['launch_fingerprint'] = verified_fingerprint(registry_path, declaration, target,
                                                             analysis['target_revision'], team_hash,
                                                             registry['clients'], copies, installer_identity,
                                                             client_options_sha256=options_sha,
                                                             project_trust_sha256=trust_sha, rule_pin=rule_pin)
        if persist_receipt:
            context_io.atomic_write(output, json.dumps(receipt, indent=2)+'\n')
        # Verified upgrades and normal branch changes remain visible in the
        # receipt; they do not require a terminal notice on every launch.
        if analysis['status'] != 'CURRENT' and analysis['reason'] != 'different_revision':
            sys.stderr.write('AIWB_CONTEXT_ANALYSIS_' + analysis['status'] + ': ' + analysis['reason'] + '; startup continues; verify current checkout before using linked analysis. Evidence: ' + str(output) + '\n')
        return receipt
