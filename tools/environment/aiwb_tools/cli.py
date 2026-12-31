"""Manage project resources and selected machine configuration. No network access or client startup."""
import argparse
import base64
import errno
import fcntl
from importlib.metadata import version
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from . import _io as io, _tree
from .catalog import (LEGACY, RELEASES, closure, digest, historical_skills, previous_packages, require,
                      skill_selection, validate, version_key)

NAME = "aiwb-tools"
HERE = Path(__file__).resolve().parent
SLOT = Path(".agents/skills")
CLAUDE = Path(".claude/skills")
PARENTS = (SLOT.parent, SLOT, CLAUDE.parent, CLAUDE)


def resources():
    return validate(json.loads((HERE / "source.json").read_bytes()), version(NAME),
                    lambda path: (HERE / path).read_bytes())


def project(path):
    root = Path(path).resolve(strict=True)
    top = io.git_checkout(root, "rev-parse", "--show-toplevel", capture_output=True, text=True)
    require(top.returncode == 0 and root != Path.home().resolve()
            and root == Path(top.stdout.rstrip("\n")).resolve(), f"expected exact Git project root: {root}")
    return root


def identity(path):
    info = path.lstat()
    return [info.st_dev, info.st_ino]


def storage(root):
    return Path.home().resolve() / ".local/share/aiwb-tools/projects" / io.sha256_text(str(root))


class Installation:
    def __init__(self, root, source):
        self.root = root
        self.name = source["name"]
        self.package = root / SLOT / self.name
        self.alias = root / CLAUDE / self.name
        self.link = "../../" + str(SLOT / self.name)
        self.receipt = storage(root) / (self.name + ".json")
        self.expected = dict(project=str(root), source=source, package=str(SLOT / self.name),
                             alias=str(CLAUDE / self.name), link=self.link)
        self.files = source["files"]

    def guard_targets(self):
        for rel in PARENTS:
            path = self.root / rel
            io.guard(path, writable=False)
            require(not path.exists() or path.is_dir(), f"expected directory: {path}")
        tracked = io.git_checkout(self.root, "ls-files", "-z", "--", str(SLOT / self.name), str(CLAUDE / self.name),
                                  capture_output=True, check=True)
        require(not tracked.stdout, "project tracks a target in Git; keep it under its existing owner")
        self.token = io.fingerprint(self.receipt, writable=False)

    def inspect(self):
        self.guard_targets()
        if self.token is None:
            for path in (self.package, self.alias):
                require(not os.path.lexists(path), f"unmanaged entry: {path}")
            return None
        data = json.loads(self.receipt.read_bytes())
        require(isinstance(data, dict) and set(data) == {
            "installation", "identity", "created", "resources", "alias_identity", "phase"
        } and isinstance(data["resources"], dict) and data["resources"].keys() == self.files.keys(),
                f"invalid receipt format: {self.receipt}")
        require(data["installation"] == self.expected, f"receipt differs from pinned release: {self.receipt}")
        require(isinstance(data["created"], dict) and set(data["created"]) <= set(map(str, PARENTS)),
                "invalid receipt directories")
        phase = data["phase"]
        require(phase in ("installing", "active", "removing"), "unknown receipt phase")
        if os.path.lexists(self.package):
            io.guard(self.package, writable=False)
            require(self.package.is_dir() and identity(self.package) == data["identity"],
                    f"package replaced: {self.package}")
            allowed = set(self.files) | {str(parent) for p in self.files for parent in Path(p).parents}
            for file in self.package.rglob("*"):
                rel = str(file.relative_to(self.package))
                require(rel in allowed and not file.is_symlink(), f"unexpected resource: {file}")
                if rel not in self.files:
                    require(file.is_dir(), f"invalid package directory: {file}")
            for name in self.files:
                file = self.package / name
                actual = io.fingerprint(file, writable=False)
                if phase == "removing" and actual is None:
                    continue
                require(actual == self.files[name] and identity(file) == data["resources"][name],
                        f"missing, replaced or modified resource: {file}")
        else:
            require(phase != "active", f"missing package: {self.package}")
        if os.path.lexists(self.alias):
            require(self.alias.is_symlink() and os.readlink(self.alias) == self.link and self.package.is_dir()
                    and identity(self.alias) == data["alias_identity"],
                    f"conflicting client entry: {self.alias}")
        else:
            require(phase != "active", f"missing client entry: {self.alias}")
        return data

    def record(self, data, phase):
        data["phase"] = phase
        io.atomic_write(self.receipt, json.dumps(data, sort_keys=True) + "\n", self.token, mode=0o600)
        self.token = io.fingerprint(self.receipt, writable=False)

    def apply(self, data, parents, restored=None):
        if data and data["phase"] == "active":
            return "unchanged"
        require(not data or data["phase"] == "installing", "finish interrupted remove first")
        # Journal identities before exposing either entry. A retry can finish
        # an interrupted install without adopting a matching third-party copy.
        io.guard_write(self.receipt)
        with tempfile.TemporaryDirectory(prefix=".aiwb-", dir=self.root) as tmp:
            if not self.package.exists():
                stage = Path(tmp) / self.name
                for name in self.files:
                    file = stage / name
                    file.parent.mkdir(parents=True, exist_ok=True)
                    file.write_bytes(restored[name] if restored is not None else
                                     (HERE / "skills" / self.name / name).read_bytes())
                    require(io.fingerprint(file) == self.files[name], f"staged resource differs: {name}")
                created = dict(data["created"] if data else parents)
                for rel in PARENTS:
                    path = self.root / rel
                    io.guard(path)
                    if not path.exists():
                        path.mkdir()
                        created[str(rel)] = identity(path)
                data = dict(installation=self.expected, identity=identity(stage), created=created,
                            resources={name: identity(stage / name) for name in self.files}, alias_identity=None)
                self.record(data, "installing")
                io.guard_write(self.package, directory=True)
                require(not os.path.lexists(self.package), "package appeared during install")
                stage.rename(self.package)
            if data["alias_identity"] is None or not os.path.lexists(self.alias):
                io.guard(self.alias.parent)
                link = Path(tmp) / "alias"
                link.symlink_to(self.link)
                data["alias_identity"] = identity(link)
                self.record(data, "installing")
                os.link(link, self.alias, follow_symlinks=False)
        require(self.inspect() == data and self.alias.is_symlink(), "installation changed during apply")
        self.record(data, "active")
        return "installed"

    def remove(self, data):
        if data["phase"] != "removing":
            self.record(data, "removing")
        require(self.inspect() == data, "installation changed during removal")
        if self.alias.is_symlink():
            require(identity(self.alias) == data["alias_identity"] and os.readlink(self.alias) == self.link,
                    f"client entry changed: {self.alias}")
            self.alias.unlink()
        if self.package.exists():
            for name in self.files:
                file = self.package / name
                if file.exists():
                    require(io.fingerprint(file) == self.files[name] and identity(file) == data["resources"][name],
                            f"resource changed: {file}")
                    file.unlink()
            folders = {parent for p in self.files for parent in Path(p).parents if parent != Path(".")}
            for folder in sorted(folders, key=lambda p: len(p.parts), reverse=True):
                path = self.package / folder
                if path.is_dir():
                    path.rmdir()
            self.package.rmdir()
        for rel in reversed(PARENTS):
            path = self.root / rel
            if path.is_dir() and data["created"].get(str(rel)) == identity(path):
                io.guard(path)
                try:
                    path.rmdir()
                except OSError as exc:
                    if exc.errno != errno.ENOTEMPTY:
                        raise
        require(io.fingerprint(self.receipt) == self.token, "receipt changed during removal")
        self.receipt.unlink()
        return "removed"


def conflict_check(root, name):
    home = Path.home()
    for base in (home / ".agents", Path(os.environ.get("CODEX_HOME") or home / ".codex"),
                 Path(os.environ.get("CLAUDE_CONFIG_DIR") or home / ".claude"), root / ".codex"):
        other = base / "skills" / name
        require(not os.path.lexists(other), f"conflicting same-name Skill: {other}")


def references(root, catalog, selected):
    refs = {ref for name in selected for ref in catalog["packages"][name]["depends_on"]}
    for name in sorted(refs):
        pin = catalog["references"][name]
        path = root / SLOT / name
        hint = (f"{name} reference-only: prepare {path} from {pin['source']} "
                f"at {pin['revision']} path={pin['source_path']} tree={pin['tree_digest']}")
        print(hint)
        _tree.check_parents(path)
        resolved = _tree.project_package(path) if path.exists() else None
        require(resolved and resolved.is_dir(), f"missing or invalid reference; {hint}")
        require(_tree.tree_id(resolved).hex() == pin["tree_digest"], f"reference differs; {hint}")


def encoded(value):
    return (json.dumps(value, sort_keys=True) + "\n").encode()


class Project:
    """A root selection and one resumable operation, under the Git root lock.

    Per-package receipts prove ownership. Only the selection records which
    packages were explicitly requested. Commit that selection last.
    """
    def __init__(self, root, catalog):
        self.root = root
        self.catalog = catalog
        self.packages = catalog["packages"]
        self.path = storage(root) / "selection.json"
        self.token = io.fingerprint(self.path, writable=False)
        self.release = dict(project=str(root), version=catalog["version"], catalog=digest(encoded(catalog)))
        self.state = (json.loads(self.path.read_bytes()) if self.token else
                      dict(release=self.release, roots=[], backup=None))
        require(isinstance(self.state, dict) and {"release", "roots", "backup"} <= self.state.keys() and
                set(self.state) <= {"release", "roots", "created", "backup", "pending", "upgrade_roots", "migration"},
                "unknown selection format; check with the original CLI")
        require(self.state["release"]["project"] == str(root), "selection belongs to a different project")
        self.roots = set(self.state["roots"])
        require(self.state["roots"] == sorted(self.roots), "invalid selection roots")
        self.active = closure(self.packages, self.roots)
        self.pending = self.state.get("pending")
        if "pending" in self.state:
            require(isinstance(self.pending, dict) and self.pending.get("action") in
                    ("apply", "remove", "update", "rollback") and isinstance(self.pending.get("only"), list)
                    and self.pending["only"], "invalid interrupted operation; check with the original CLI")
        if "migration" in self.state:
            require(self.state["backup"] is None and isinstance(self.state["migration"], str)
                    and re.fullmatch("[0-9a-f]{64}", self.state["migration"])
                    and self.state.get("upgrade_roots") and set(self.state["upgrade_roots"]) <= self.roots,
                    "invalid migration record")
        require(isinstance(self.state.get("created", {}), dict)
                and set(self.state.get("created", {})) <= set(map(str, PARENTS)),
                "invalid selection directories")

    def save(self):
        raw = encoded(self.state)
        io.atomic_write(self.path, raw, self.token, mode=0o600)
        self.token = digest(raw)

    def inspect(self, name):
        unit = Installation(self.root, self.packages[name])
        if name == LEGACY["name"] and io.fingerprint(unit.receipt, writable=False):
            if json.loads(unit.receipt.read_bytes())["installation"]["source"] == LEGACY:
                unit = Installation(self.root, LEGACY)
        return unit, unit.inspect()

    def backup(self, names, unit, data):
        files = {}
        for path, expected in LEGACY["files"].items():
            raw = (unit.package / path).read_bytes()
            require(digest(raw) == expected, f"changed during backup: {path}")
            files[path] = base64.b64encode(raw).decode()
        restore = [NAME, "skills", "rollback", "--project", str(self.root)]
        for name in sorted(names):
            restore.extend(["--only", name])
        return self.write_backup(dict(release=self.release, receipt=data, files=files,
                                      roots=sorted(names), restore=restore))

    def write_backup(self, data, *, preview=False):
        payload = encoded(data)
        key = digest(payload)
        path = self.path.parent / "backups" / (key + ".json")
        token = io.fingerprint(path, writable=False)
        if token is None:
            io.guard_write(path)
            if not preview:
                io.atomic_write(path, payload, None, mode=0o600)
        else:
            require(token == key, "existing backup damaged")
        return key

    def read_backup(self, key):
        require(key and re.fullmatch("[0-9a-f]{64}", key), "no verified backup for this update")
        path = self.path.parent / "backups" / (key + ".json")
        require(io.fingerprint(path, writable=False) == key, f"backup missing or damaged: {path}")
        raw = path.read_bytes()
        require(digest(raw) == key, f"backup changed: {path}")
        return json.loads(raw)

    def restore_files(self, key, names, release=None):
        payload = self.read_backup(key)
        release = release or self.release
        require(payload["release"] == release and payload["roots"] == sorted(names)
                and payload["receipt"]["installation"] == Installation(self.root, LEGACY).expected,
                "rollback requires the original project and complete update selection")
        require(isinstance(payload["files"], dict), "invalid backup format")
        files = {k: base64.b64decode(v, validate=True) for k, v in payload["files"].items()}
        require({k: digest(v) for k, v in files.items()} == LEGACY["files"], "invalid backup resources")
        if release == self.release:
            print(f"backup={self.path.parent / 'backups' / (key + '.json')} "
                  f"from={LEGACY['version']} to={release['version']}")
        return files

    def migration_sources(self, old, roots, target, *, rollback=False):
        """Prove one step from an older, published selection to its successor."""
        release = old["release"]
        version = release["version"]
        packages = previous_packages(self.catalog, version)
        require(version_key(version) < version_key(target) and
                release == dict(project=str(self.root), version=version, catalog=RELEASES[version].manifest_sha),
                "unknown project, catalog or migration order; check with the original CLI")
        require("pending" not in old, f"finish interrupted operation with aiwb-tools {version} first")
        if rollback:
            added = self.roots - packages.keys()
            if added:
                options = " ".join("--only " + name for name in sorted(added))
                raise ValueError(f"aiwb-tools {version} lacks newly selected Skills; preview skills remove "
                                 f"{options} --dry-run, remove those selections, then retry rollback")
        require({"roots", "created", "backup", "release"} <= old.keys()
                and old.keys() <= {"roots", "created", "backup", "release", "upgrade_roots", "migration"}
                and roots and old["roots"] == sorted(roots) and old["created"] == self.state["created"],
                "rollback requires the original project and complete selection")
        return packages

    def verify_history(self, old, receipts, files):
        """Walk strictly older backups. The selected group may have grown between updates."""
        while "migration" in old:
            release = old["release"]
            group = old["upgrade_roots"]
            require(version_key(release["version"]) >= (1, 0, 0) and old["backup"] is None
                    and group and group == sorted(set(group)) and set(group) <= set(old["roots"]),
                    "invalid previous migration")
            payload = self.read_backup(old["migration"])
            earlier = payload["selection"]
            packages = self.migration_sources(earlier, group, release["version"])
            # Receipt-only updates preserve files and identities. Reconstruct the
            # exact earlier group from inspected resources, never from its backup.
            names = closure(packages, group)
            expected = {name: dict(receipts[name], installation=Installation(self.root, packages[name]).expected)
                        for name in names}
            require(payload == dict(release=release, selection=earlier, receipts=expected,
                                    files={name: files[name] for name in names}),
                    "invalid previous migration backup")
            old = earlier
        if old["backup"] is not None or "upgrade_roots" in old:
            group = old["upgrade_roots"]
            require(isinstance(group, list) and group == sorted(set(group))
                    and LEGACY["name"] in group and set(group) <= set(old["roots"]), "invalid previous update group")
            self.restore_files(old["backup"], group, old["release"])

    def guard_selection(self, names):
        # The original 0.1.0 singleton can coexist independently.
        for name in self.packages.keys() - names:
            path = self.path.parent / (name + ".json")
            if io.fingerprint(path, writable=False) is not None:
                require(name == LEGACY["name"] and json.loads(path.read_bytes())["installation"]["source"] == LEGACY,
                        f"{name}: receipt outside selection; check with the original CLI")

    def migration_receipts(self, packages, backup, rollback):
        """Preflight the whole group, including writes finished before an interruption."""
        self.guard_selection(self.active)
        references(self.root, self.catalog, self.active)
        receipts, files, writes = {}, {}, []
        repeated = backup is not None and not rollback and not self.pending
        for name in sorted(self.active):
            conflict_check(self.root, name)
            prior = Installation(self.root, packages[name])
            current = Installation(self.root, self.packages[name])
            source, target = (current, prior) if rollback else (prior, current)
            role = "selected" if name in self.roots else "install-with"
            print(f"{name} role={role} source={source.expected['source']['revision']} "
                  f"target={target.expected['source']['revision']}")
            original = prior.inspect() if backup is None else backup["receipts"][name]
            require(original and original["phase"] == "active" and original["installation"] == prior.expected,
                    f"{name}: missing or invalid original receipt")
            before = dict(original, installation=source.expected)
            after = dict(original, installation=target.expected)
            if repeated or (self.pending and io.fingerprint(target.receipt, writable=False) == digest(encoded(after))):
                require(target.inspect() == after, f"{name}: changed since migration")
            else:
                if backup is not None:
                    require(source.inspect() == before, f"{name}: receipt or resources changed")
                io.guard_write(source.receipt)
                writes.append((source, before, after))
            receipts[name] = original
            files[name] = {}
            for path, checksum in prior.files.items():
                data = (prior.package / path).read_bytes()
                require(digest(data) == checksum, f"{name}: changed during backup: {path}")
                files[name][path] = base64.b64encode(data).decode()
        return receipts, files, writes

    def migrate(self, action, names, preview, accept_plan):
        """Choose the transition from the verified catalogs, never from a caller flag."""
        first = self.state["release"] != self.release
        if first:
            old = self.state
            backup = None
        else:
            backup = self.read_backup(self.state["migration"])
            require(backup["release"] == self.release, "migration backup belongs to another release")
            old = backup["selection"]
            require(self.state["upgrade_roots"] == old["roots"], "migration selection differs from backup")
        rollback = action == "rollback"
        packages = self.migration_sources(old, self.roots, self.release["version"], rollback=rollback and not first)
        version = old["release"]["version"]
        options = " ".join("--only " + name for name in sorted(self.roots))
        if first:
            require(action in ("plan", "update"),
                    f"installed with aiwb-tools {version}; use that version or skills update {options} --dry-run")
        if action != "plan":
            require(names == self.roots, f"complete selection required: missing={sorted(self.roots - names)} "
                    f"extra={sorted(names - self.roots)}; use --only for each root: {options}")
        print(f"project={self.root}\nselection={self.path}")
        print(f"transition={action} {version} {'<-' if rollback else '->'} {self.release['version']} "
              f"roots={sorted(self.roots)}")
        prior = historical_skills(version)
        if skill_selection(prior, self.roots) != skill_selection(self.catalog, self.roots):
            from .changes import transition
            return transition(self, prior, old, backup, action, preview, accept_plan)
        require(accept_plan is None, "no content change for the accepted plan")
        if self.pending:
            require(self.pending == dict(action=action, only=sorted(names), migration=self.state["migration"]),
                    "invalid interrupted migration")
        receipts, files, writes = self.migration_receipts(packages, backup, rollback)
        self.verify_history(old, receipts, files)
        payload = dict(release=self.release, selection=old, receipts=receipts, files=files)
        if backup is not None:
            require(payload == backup, "migration backup differs from installed resources")
            if not self.pending and not rollback:
                return "unchanged"
        if action == "plan":
            print(f"upgrade available from {version}; use skills update {options} --dry-run")
            return "planned"
        io.guard_write(self.path)
        key = self.write_backup(payload, preview=preview) if first else self.state["migration"]
        print(f"backup={self.path.parent / 'backups' / (key + '.json')}")
        if preview:
            return "would " + action
        if not self.pending:
            self.state = dict(release=self.release, roots=old["roots"], created=old["created"], backup=None,
                              upgrade_roots=old["roots"], migration=key,
                              pending=dict(action=action, only=sorted(names), migration=key))
            self.save()
        for unit, before, after in writes:
            require(unit.inspect() == before, f"{unit.name}: changed since preflight")
            io.atomic_write(unit.receipt, encoded(after), unit.token, mode=0o600)
        for name in sorted(self.active):
            unit = Installation(self.root, (packages if rollback else self.packages)[name])
            require(unit.inspect() == dict(receipts[name], installation=unit.expected),
                    f"{name}: incomplete migration")
        require(self.read_backup(key) == payload, "migration backup changed during update")
        if rollback:
            self.state = old
        else:
            self.state.pop("pending")
        self.save()
        return "rolled back" if rollback else "updated"

    def preflight(self, selected, action, preview):
        migrating = action in ("update", "rollback")
        removing = action in ("remove", "rollback")
        legacy = LEGACY["name"]
        # Inspect the full affected set before writing any entry or receipt.
        entries = {}
        parents = dict(self.state.get("created", {}))
        for name in sorted(selected):
            if not removing or (action == "rollback" and name == legacy):
                conflict_check(self.root, name)
            unit, data = self.inspect(name)
            entries[name] = unit, data
            old = unit.expected["source"] == LEGACY
            if data:
                parents.update(data["created"])
            if self.pending:
                require(not old or migrating, "incompatible 0.1.0 installation during retry")
                continue
            require(not data or data["phase"] == "active", "finish interrupted operation with original CLI")
            if old:
                if action == "plan":
                    print(f"{name} upgrade available from 0.1.0; use skills update")
                else:
                    require(action == "update" and not (selected & self.active),
                            "0.1.0 installation; use skills update --only test-design")
            else:
                require(bool(data) == (name in self.active), f"{name}: missing package or selection record")
            if preview:
                print(f"{name} state={data['phase'] if data else 'missing'} receipt={unit.receipt}")
        return entries, parents

    def change(self, targets, entries, parents, action, restored):
        legacy = LEGACY["name"]
        removing = action in ("remove", "rollback")
        for name in sorted(targets):
            unit, data = entries[name]
            require(unit.inspect() == data, f"{name}: changed since preflight")
            destination = self.packages[name]
            if removing:
                destination = LEGACY if action == "rollback" and name == legacy else None
            if data and unit.expected["source"] != destination:
                unit.remove(data)
                data = None
            if destination:
                dest = Installation(self.root, destination)
                require(dest.inspect() == data, f"{name}: unexpected target")
                dest.apply(data, parents, restored if destination == LEGACY else None)
                record = dest.inspect()
                require(record and record["phase"] == "active", f"{name}: incomplete activation")
                parents.update(record["created"])
        # Verify the whole batch again before declaring it complete.
        for name in sorted(entries):
            unit, record = self.inspect(name)
            if name in targets and removing and not (action == "rollback" and name == legacy):
                require(not record, f"{name}: removal incomplete")
            else:
                expected = LEGACY if action == "rollback" and name == legacy else self.packages[name]
                require(record and record["phase"] == "active" and unit.expected["source"] == expected,
                        f"{name}: incomplete transition")

    def run(self, action, names, preview, accept_plan=None):
        selected = closure(self.packages, names)
        operation = dict(action=action, only=sorted(names))
        if self.state["release"] != self.release:
            return self.migrate(action, names, preview, accept_plan)
        if "migration" in self.state:
            if self.pending and "migration" in self.pending:
                require(action in ("update", "rollback")
                        and self.pending["only"] == sorted(names) and self.pending["action"] == action
                        and self.pending["migration"] == self.state["migration"],
                        f"interrupted migration; retry skills {self.pending['action']} with the original selection")
                return self.migrate(action, names, preview, accept_plan)
            if not self.pending and action in ("rollback", "update"):
                return self.migrate(action, names, preview, accept_plan)
        require(accept_plan is None, "no content change for the accepted plan")
        if self.pending:
            phase = {"apply": "installing", "remove": "removing", "update": "updating", "rollback": "rolling back"}
            require(self.pending == operation,
                    f"interrupted while {phase[self.pending['action']]}; retry "
                    f"skills {self.pending['action']} --only " + " --only ".join(self.pending["only"]))
        legacy = LEGACY["name"]
        migrating = action in ("update", "rollback")
        removing = action in ("remove", "rollback")
        if preview:
            print(f"project={self.root}\nselection={self.path}")
        for name in sorted(selected):
            role = "selected" if name in names else "install-with"
            pkg = self.packages[name]
            print(f"{name} role={role} version={pkg['version']} revision={pkg['revision']}")
            if preview:
                for file, checksum in pkg["files"].items():
                    print(f"{self.root / SLOT / name / file} sha256={checksum}")
                print(f"{self.root / CLAUDE / name} -> {self.root / SLOT / name}")
        if not removing:
            references(self.root, self.catalog, selected)
        if removing:
            remaining = self.roots - names
            kept = closure(self.packages, remaining)
            dependents = sorted(n for n in remaining if closure(self.packages, [n]) & names)
            require(not dependents, f"still required by {dependents}")
            require(names <= self.roots, "no explicit installation owned by aiwb-tools")
            targets = self.active - kept
            if preview:
                restore = {legacy} if action == "rollback" else set()
                print(f"remove={sorted(targets - restore)} keep={sorted(selected & kept)}")
                if restore:
                    print(f"restore={legacy} version={LEGACY['version']} revision={LEGACY['revision']}")
                    for path, checksum in LEGACY["files"].items():
                        print(f"{self.root / SLOT / legacy / path} sha256={checksum}")
        else:
            remaining = self.roots | names
            targets = selected
        if migrating:
            require(legacy in names, "0.1.0 migration requires explicit --only test-design")
            print(f"transition={action} 0.1.0 {'<-' if removing else '->'} {self.catalog['version']}")
            if removing:
                require(not (selected & kept), "rollback group shared by newer selections")

        entries, parents = self.preflight(selected, action, preview)
        if action == "plan":
            return "planned"
        if action == "check":
            require(selected <= self.active, f"missing: {sorted(selected - self.active)}")
            return "verified"
        if not self.pending:
            if action in ("apply", "update") and names <= self.roots:
                return "unchanged"
            if action == "update":
                require(entries[legacy][0].expected["source"] == LEGACY,
                        "no supported 0.1.0 installation; use skills apply")
                if not preview:
                    self.state["backup"] = self.backup(names, *entries[legacy])
        restored = None
        if migrating and (self.pending or not preview or removing):
            restored = self.restore_files(self.state["backup"], names)
        if preview:
            if action == "update":
                print(f"backup directory={self.path.parent / 'backups'}")
            return "would " + action
        if not self.pending:
            if action == "update":
                self.state["upgrade_roots"] = sorted(names)
            self.state["pending"] = operation
            self.save()

        self.change(targets, entries, parents, action, restored)
        self.state.pop("pending")
        self.state["roots"] = sorted(remaining)
        self.state["created"] = parents
        if not remaining:
            require(io.fingerprint(self.path) == self.token, "selection changed")
            self.path.unlink()
        else:
            if not set(self.state.get("upgrade_roots", [])) <= remaining:
                self.state.pop("upgrade_roots", None)
                self.state.pop("migration", None)
                self.state["backup"] = None
            self.save()
        return {"apply": "installed", "remove": "removed", "update": "updated",
                "rollback": "rolled back"}[action]


def context_arguments(args, source):
    command = [args.action]
    if args.action == "install":
        python = Path(args.python).resolve(strict=True)
        cache = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
        data = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share"))
        transient = [Path(os.environ.get("UV_CACHE_DIR", cache / "uv")),
                     Path(os.environ.get("UV_TOOL_DIR", data / "uv/tools"))]
        if sys.prefix != sys.base_prefix:
            transient.append(Path(sys.prefix))
        require(not any(path.resolve() in python.parents for path in transient),
                "choose a durable --python outside the uv cache and CLI environment")
        command.extend(["--version", source["version"], "--python", str(python)])
    elif args.version is not None:
        command.extend(["--version", args.version])
    return command


def run_payload(args, source):
    # Both scripts use absolute imports. Stage only verified modules, ignore
    # PYTHONPATH and keep the caller's cwd for Git knowledge discovery.
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        group = "environment" if args.group == "env" else "context"
        for name, expected in source[group]["files"].items():
            data = (HERE / group / name).read_bytes()
            require(digest(data) == expected, f"modified {group} resource: {name}")
            (root / name).write_bytes(data)
        python = [sys.executable, "-EsB"]
        if args.group == "env":
            return subprocess.run([*python, root / "external_profile.py", args.action, *args.options],
                                  cwd=root).returncode
        if args.group == "knowledge":
            # argparse derives usage and error messages from the script basename.
            entry = (root / "knowledge_binding.py").rename(root / f"{NAME} knowledge")
            return subprocess.run([*python, entry, args.action, *args.options]).returncode
        (root / "wheel-source.json").write_text(json.dumps(source))
        return subprocess.run([*python, root / "install_project_context.py",
                               *context_arguments(args, source)], cwd=root).returncode


def main(argv=None):
    parser = argparse.ArgumentParser(prog=NAME, description=__doc__)
    parser.add_argument("--version", action="version", version=f"{NAME} {version(NAME)}")
    groups = parser.add_subparsers(dest="group", required=True)
    environment = groups.add_parser("env", help="maintain selected components from a local JSON profile")
    environment.add_argument("action", choices=("plan", "apply", "check", "restore"))
    environment.add_argument("options", nargs=argparse.REMAINDER, help="use ACTION --help for options")
    context = groups.add_parser("context", help="manage the standalone setup-aiwb-context entry")
    operations = context.add_subparsers(dest="action", required=True)
    operations.add_parser("install").add_argument("--python", default=sys.executable,
                                                  help="durable Python with tomllib or tomli")
    operations.add_parser("check").add_argument("--version")
    operations.add_parser("rollback").add_argument("--version", required=True)
    knowledge = groups.add_parser("knowledge", help="bind and query project knowledge, optionally save private drafts")
    # Keep the source parser and its JSON/exit codes. Publishing and maintaining
    # authoritative content require a full checkout and are not CLI operations.
    knowledge.add_argument("action", choices=("plan", "apply", "resolve", "discover", "read",
                                              "check", "disable", "restore", "capture", "feedback"))
    knowledge.add_argument("options", nargs=argparse.REMAINDER, help="use ACTION --help for options")
    skills = groups.add_parser("skills")
    actions = skills.add_subparsers(dest="action", required=True)
    actions.add_parser("list")
    for verb in ("plan", "apply", "check", "remove", "update", "rollback"):
        sub = actions.add_parser(verb)
        sub.add_argument("--only", action="append", required=True)
        sub.add_argument("--project", default=".", help="exact target Git root (default: current directory)")
        if verb in ("remove", "update", "rollback"):
            sub.add_argument("--dry-run", action="store_true")
        if verb in ("update", "rollback"):
            sub.add_argument("--accept-plan", metavar="SHA256",
                             help="confirm the exact content change shown by this action's --dry-run")
    args = parser.parse_args(argv)
    accepted = getattr(args, "accept_plan", None)
    if accepted is not None and (args.dry_run or not re.fullmatch("[0-9a-f]{64}", accepted)):
        parser.error("--accept-plan requires a SHA-256 from a separate --dry-run")
    try:
        source = resources()
        if args.group in ("context", "knowledge", "env"):
            return run_payload(args, source)
        if args.action == "list":
            for name, package in sorted(source["packages"].items()):
                print(f"{name} source={package['source']} revision={source['revision']} "
                      f"version={source['version']} install_with={package['install_with']} "
                      f"depends_on={package['depends_on']}")
            return 0
        root = project(args.project)
        preview = args.action == "plan" or getattr(args, "dry_run", False)
        names = set(args.only)
        fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX if args.action != "check" and not preview else fcntl.LOCK_SH)
            result = Project(root, source).run(args.action, names, preview, accepted)
        finally:
            os.close(fd)
        print(f"{'PREVIEW' if preview else 'PASS'} {','.join(sorted(names))} scope=project {result}")
        return 0
    except (ValueError, RuntimeError, KeyError, TypeError, AttributeError, OSError, subprocess.SubprocessError) as exc:
        print(f"BLOCKED: {exc}", file=sys.stderr)
        return 1
