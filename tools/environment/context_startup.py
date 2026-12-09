"""Prepare registered checkouts before native client startup."""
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
from context_release import ENTRY_ENV, LAUNCHER_FORMAT, read_release, release_command
from project_context import CLIENTS, global_trust_path, instruction_text, trust_statuses


def digest(path):
    return context_io.fingerprint(path)


def git(root, *args):
    r = subprocess.run(['git', '-C', str(root), *args], capture_output=True,
                       text=True, timeout=20)
    if r.returncode:
        raise RuntimeError('Git identity check failed')
    return r.stdout.strip()


def read_json(path):
    context_io.guard(path)
    return json.loads(Path(path).read_text())


def pinned(path, sha):
    if not sha or digest(path) != sha:
        raise RuntimeError('registered source drift: ' + str(path))


def private_skill_links(entry, target):
    """Preflight every registered package and both discovery entries before writing."""
    links = {}
    packages = entry.get('private_skills', {})
    if not isinstance(packages, dict):
        raise RuntimeError('private_skills must map names to pinned packages')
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
        for discovery in ('.agents/skills', '.claude/skills'):
            rel = f'{discovery}/{name}'
            dest = target / rel
            context_io.guard(dest.parent)
            if git(target, 'ls-files', '--', rel) or subprocess.run(
                ['git', '-C', str(target), 'check-ignore', '-q', '--', rel]
            ).returncode:
                raise RuntimeError('private skill entry must be untracked and excluded: ' + rel)
            if dest == source or (dest.is_symlink() and dest.resolve() == source):
                continue
            if dest.exists() or dest.is_symlink():
                raise RuntimeError('private skill entry conflict: ' + rel)
            links[dest] = source
    return links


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
    # The stable entry changes on install/rollback. Authenticate it against
    # its installation ledger and immutable payload, never execute an unknown
    # replacement merely to discover whether it is a valid installer.
    import install_project_context as install
    base = Path.home() / '.local/share/setup-aiwb-tools/releases'
    ledger = read_json(base / 'installation.json')
    if ledger.get('launcher') == LAUNCHER_FORMAT:
        return active_installer(base, path, expected, actual)
    version = ledger.get('active')
    if (ledger.get('entry') != str(path) or actual != ledger.get('entry_sha256')
            or not isinstance(version, str) or not version
            or Path(version).name != version or version in ['.', '..']):
        raise RuntimeError('registered installer is not a verified managed release: ' + str(path))
    root = base / version
    manifest = install.verify(root)
    if manifest != ledger.get('versions', {}).get(version):
        raise RuntimeError('installer release differs from installation ledger')
    launcher = install.launch_text(root, manifest['python'], digest(root / 'release.json'))
    if hashlib.sha256(launcher.encode()).hexdigest() != actual:
        raise RuntimeError('registered installer launcher differs from managed release')
    return {'status': 'UPGRADED', 'version': version, 'expected': expected, 'actual': actual}, [str(path)]


def run(command, cwd):
    r = subprocess.run(command, cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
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
    except OSError:
        return None
    return {'path': str(resolved), 'size': st.st_size, 'mtime_ns': st.st_mtime_ns}


def project_trust_digest(source, target, clients):
    """Hash the registered checkout trust decisions in both clients."""
    checkouts = {str(source), str(target)}
    trust = {}
    try:
        for client in clients:
            path = Path(global_trust_path(client))
            context_io.guard(path)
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
    if prior.get('status') != 'PASS':
        return None
    if prior.get('launch_fingerprint') != fingerprint:
        return None
    if prior.get('native_cwd') != str(native_cwd):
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


def prepare(registry_path, cwd, *, receipt_name, native_cwd=None, client_options=None,
            reuse=False, persist_receipt=True, rules_revision=None):
    """Prepare a registered checkout and return its native startup receipt."""
    registry_hash = digest(registry_path)
    registry = read_json(registry_path)
    if registry.get('version') != 1:
        raise RuntimeError('unsupported startup registry')
    target = Path(cwd).resolve(strict=True)
    # Only an exact Git common-dir registration grants project/trust writes.
    try:
        common = str(Path(git(target, 'rev-parse', '--path-format=absolute',
                              '--git-common-dir')).resolve(strict=True))
    except RuntimeError:
        if (target / '.git').exists():
            raise RuntimeError('checkout Git identity is unavailable')
        return {'status': 'unregistered', 'cwd': str(target)}
    entry = registry['projects'].get(common)
    if entry is None:
        return {'status': 'unregistered', 'cwd': str(target)}
    if git(target, 'rev-parse', '--show-toplevel') != str(target):
        raise RuntimeError('registered startup requires the checkout root')
    source = Path(entry['repo'])
    if source.resolve() != source:
        raise RuntimeError('source repository must use its canonical path')
    if str(Path(git(source, 'rev-parse', '--path-format=absolute', '--git-common-dir')).resolve()) != common:
        raise RuntimeError('source repository identity drift')
    declaration = Path(entry['declaration'])
    installer = Path(registry['installer']['path'])
    # Serialize preparation across entry points and older pinned releases,
    # which use this same lock key. Renderer locks protect shared trust files.
    warnings = []
    with context_io.locks([str(source / '.ai-workbench/botmux-startup')]):
        pinned(registry_path, registry_hash)
        installed, renderer = installer_status(installer, registry['installer'].get('sha256'))
        installer_identity = installed.get('release_sha256', installed['actual'])
        if installed['status'] == 'UPGRADED':
            warnings.append('verified installer version differs from startup registration: ' + installed['version'])
        pinned(declaration, entry['declaration_sha256'])
        decl = read_json(declaration)
        context_declaration.validate(decl, CLIENTS)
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
            for root in {source, target}:
                if subprocess.run(['git','-C',str(root),'ls-files','--error-unmatch','--','AGENTS.md'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0:
                    raise RuntimeError('private guidance is Git-tracked')
                if subprocess.run(['git','-C',str(root),'check-ignore','-q','AGENTS.md']).returncode:
                    raise RuntimeError('private guidance is not locally excluded')
            team_copy = digest(team_path) is None
        team_hash = entry['team_sha256'] if team_copy else digest(team_path)
        team = ((source / 'AGENTS.md') if team_copy else team_path).read_text().strip()
        if not team:
            raise RuntimeError('team guidance is empty')
        if team_hash != entry['team_sha256']:
            tracked = subprocess.run(['git','-C',str(target),'ls-files','--error-unmatch','--','AGENTS.md'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
            if entry.get('private_team_guidance') is True or not tracked:
                raise RuntimeError('private team guidance requires refresh')
            # Tracked guidance belongs to the selected checkout, including its
            # local edits. Verify native loading of this content; never replace it.
        for client, executable in registry['clients'].items():
            if client not in ['codex', 'trae'] or not Path(executable).is_absolute():
                raise RuntimeError('unsupported client registration')
        if set(registry['clients']) != {'codex', 'trae'}:
            raise RuntimeError('both native clients must be verified')
        # Existing common-dir exclusions are shared by all worktrees. Never
        # add a broad ignore or trust a parent directory at startup.
        for rel in ['.codex/config.toml', '.trae/traecli.toml']:
            if subprocess.run(['git','-C',str(target),'check-ignore','-q',rel]).returncode:
                raise RuntimeError('private native path is not locally excluded')
        skill_links = private_skill_links(entry, target)
        copies = []
        for rel, artifact in entry.get('native_companions', {}).items():
            if artifact.get('worktrees_only') is True and target == source:
                continue
            parts = Path(rel).parts
            if len(parts) < 2 or parts[0] not in ['.trae','.codex'] or '..' in parts or rel in ['.codex/config.toml','.trae/traecli.toml']:
                raise RuntimeError('invalid native companion target')
            src, dest = Path(artifact['source']), target / rel
            pinned(src, artifact['sha256'])
            if subprocess.run(['git','-C',str(target),'ls-files','--error-unmatch','--',rel], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0:
                raise RuntimeError('native companion is Git-tracked: ' + rel)
            if subprocess.run(['git','-C',str(target),'check-ignore','-q',rel]).returncode:
                raise RuntimeError('native companion is not locally excluded: ' + rel)
            current = digest(dest)
            if current is not None and current != artifact['sha256'] and artifact.get('seed_only') is not True:
                raise RuntimeError('native companion conflict; preserve existing file: ' + rel)
            copies.append((src, dest, current))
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
        if receipt_name not in ['botmux-startup.json', 'cli-startup.json', 'native-worktree-startup.json']:
            raise RuntimeError('unsupported receipt name')
        probe_options = {
            client: list((client_options or {}).get(client, ()))
            for client in registry['clients']
        }
        options_sha = hashlib.sha256(json.dumps(probe_options, sort_keys=True).encode()).hexdigest()
        trust_sha = project_trust_digest(source, target, registry['clients']) if reuse else None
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
        run(command + ['--apply'], source)
        # The renderer may provision missing trust. Observe it before checking
        # and probing so a later edit cannot become part of this PASS.
        trust_sha = project_trust_digest(source, target, registry['clients'])
        run(command + ['--check'], source)
        if team_copy:
            context_io.atomic_write(team_path, (source / 'AGENTS.md').read_bytes(), expected=None)
        for src, dest, current in copies:
            if current is None:
                context_io.atomic_write(dest, src.read_bytes(), expected=None)
        for dest, package in skill_links.items():
            context_io.guard(dest.parent)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.symlink_to(package, target_is_directory=True)
        instructions = expected_project_instructions(decl, source, rule_pin, entry['workenv'], managed_text)
        checks = {}
        for client, executable in registry['clients'].items():
            raw = run([executable, *probe_options[client], 'debug', 'prompt-input',
                       'Read-only startup context verification.'], native_cwd or target)
            checks[client] = match_prompt_input(
                json.loads(raw), project_instructions=instructions,
                rule_pin=rule_pin, team_guidance=team,
            )
            # Project instructions and rule pin are core context: their
            # absence blocks startup. Team guidance (AGENTS.md) is best-effort:
            # clients may truncate oversized AGENTS.md during prompt assembly,
            # so a missing full-text match warns instead of blocking.
            hard = [k for k, v in checks[client].items() if not v and k != 'team_guidance']
            if hard:
                raise RuntimeError('native context loading failed: ' + client + ' (' + ', '.join(hard) + ')')
            if not checks[client]['team_guidance']:
                warnings.append('team guidance not fully loaded: ' + client)
            if client == 'codex' and entry.get('private_skills'):
                checks[client]['private_skills'] = verify_private_skills(entry, target, executable)
        if trust_sha is not None and trust_sha != project_trust_digest(source, target, registry['clients']):
            raise RuntimeError('project trust changed during startup verification')
        receipt = {'status':'PASS', 'verified_at':datetime.datetime.now(datetime.timezone.utc).isoformat(),
                   'cwd':str(target), 'source':str(source), 'common_dir':common,
                   'target_head':analysis['target_revision'], 'pin':rule_pin,
                   'analysis':analysis, 'team_guidance':{'sha256':team_hash, 'differs_from_registration':team_hash != entry['team_sha256']},
                   'registry_sha256':digest(registry_path), 'declaration_sha256':digest(declaration),
                   'installer':installed, 'checks':checks, 'warnings':warnings, 'native_companions': {str(dest.relative_to(target)): {'sha256':digest(dest), 'source':str(src), 'created':current is None} for src,dest,current in copies}}
        if receipt_name not in ['botmux-startup.json', 'cli-startup.json', 'native-worktree-startup.json']:
            raise RuntimeError('unsupported receipt name')
        receipt['native_cwd'] = str(native_cwd or target)
        receipt['private_guidance_created'] = team_copy
        # Re-read after the writes above: the next launch compares against what
        # this pass actually left on disk, not what it was about to write.
        receipt['launch_fingerprint'] = verified_fingerprint(registry_path, declaration, target,
                                                             analysis['target_revision'], team_hash,
                                                             registry['clients'], copies, installer_identity,
                                                             client_options_sha256=options_sha,
                                                             project_trust_sha256=trust_sha, rule_pin=rule_pin)
        output = target / '.ai-workbench/project-context' / receipt_name
        if persist_receipt:
            context_io.atomic_write(output, json.dumps(receipt, indent=2)+'\n')
        # Verified upgrades and normal branch changes remain visible in the
        # receipt; they do not require a terminal notice on every launch.
        if analysis['status'] != 'CURRENT' and analysis['reason'] != 'different_revision':
            sys.stderr.write('AIWB_CONTEXT_ANALYSIS_' + analysis['status'] + ': ' + analysis['reason'] + '; startup continues; verify current checkout before using linked analysis. Evidence: ' + str(output) + '\n')
        return receipt
