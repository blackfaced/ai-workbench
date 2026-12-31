"""Confirmed, per-file transitions between two pinned project Skill catalogs."""
import base64
import os
from pathlib import Path
import re
import tempfile

from . import CLAUDE, HERE, PARENTS, SLOT, Installation, conflict_check, encoded, identity, io, references
from .catalog import closure, digest, require, skill_selection


def describe(source, target, roots):
    """Compare the two closures, including changes that do not affect file bytes."""
    left, right = (skill_selection(c, roots) for c in (source, target))
    for name in sorted(left["packages"].keys() | right["packages"].keys()):
        before, after = (c["packages"].get(name, {}) for c in (left, right))
        role = "selected" if name in roots else "install-with"
        print(f"{name} role={role} entry={CLAUDE / name} -> {SLOT / name}")
        for field in ("install_with", "depends_on"):
            if before.get(field) != after.get(field):
                print(f"{name} {field}={before.get(field)} -> {after.get(field)}")
        for path in sorted(before.get("files", {}).keys() | after.get("files", {}).keys()):
            a, b = (p.get("files", {}).get(path) for p in (before, after))
            x, y = (p.get("mapping", {}).get(path) for p in (before, after))
            change = ("add" if not a else "remove" if not b else "modify" if a != b
                      else "remap" if x != y else "keep")
            print(f"{change} {SLOT / name / path} sha256={a} -> {b} mapping={x} -> {y}")
    for ref in sorted(left["references"].keys() | right["references"].keys()):
        print(f"{ref} reference-only: {left['references'].get(ref)} -> {right['references'].get(ref)}")


def layout(catalog, roots):
    """Only these relative paths may be changed. Never take paths from a journal."""
    nodes = {}
    for name in sorted(closure(catalog["packages"], roots)):
        base = SLOT / name
        nodes[str(base)] = "dir"
        nodes[str(CLAUDE / name)] = "../../" + str(base)
        for rel, checksum in catalog["packages"][name]["files"].items():
            for parent in Path(rel).parents:
                path = str(base / parent)
                require(nodes.setdefault(path, "dir") == "dir", f"conflicting directory: {path}")
            path = str(base / rel)
            require(path not in nodes, f"conflicting file: {path}")
            nodes[path] = checksum
    require(len({path.casefold() for path in nodes}) == len(nodes), "ambiguous Skill paths")
    return nodes


def verify_node(path, value, expected):
    io.guard(path.parent, writable=False)
    if value is None:
        require(not os.path.lexists(path), f"unexpected entry: {path}")
        return
    require(identity(path) == expected, f"replaced entry: {path}")
    if value.startswith("../"):
        require(path.is_symlink() and os.readlink(path) == value, f"changed alias: {path}")
    elif value == "dir":
        io.guard(path, writable=False)
        require(path.is_dir(), f"invalid directory: {path}")
    else:
        require(io.fingerprint(path, writable=False) == value, f"modified resource: {path}")


def receipts(root, packages, active, ids, original):
    result = {}
    for name in active:
        unit = Installation(root, packages[name])
        result[name] = dict(installation=unit.expected, phase="active",
                            created=original.get(name, {}).get("created", {}),
                            identity=ids[str(SLOT / name)], alias_identity=ids[str(CLAUDE / name)],
                            resources={p: ids[str(SLOT / name / p)] for p in unit.files})
    return result


def refresh_history(project, state, restored):
    """Old CLIs require historical receipts to match the inode of each restored file.

    Copy the already verified receipt-only chain bottom-up with the new identities.
    Keep all original, content-addressed backups intact, including the 0.1 singleton.
    """
    if "migration" not in state:
        return state
    backup = project.read_backup(state["migration"])
    for name, old in backup["receipts"].items():
        backup["receipts"][name] = dict(restored[name], installation=old["installation"])
    backup["selection"] = refresh_history(project, backup["selection"], restored)
    return dict(state, migration=project.write_backup(backup))


def capture(project, old, records):
    files = {}
    for name, record in records.items():
        files[name] = {}
        for rel, checksum in record["installation"]["source"]["files"].items():
            raw = (project.root / SLOT / name / rel).read_bytes()
            require(digest(raw) == checksum, f"{name}: changed during backup: {rel}")
            files[name][rel] = base64.b64encode(raw).decode()
    return dict(release=project.release, selection=old, receipts=records, files=files)


def verify_backup(project, prior, backup):
    require(set(backup) == {"release", "selection", "receipts", "files"}, "invalid content backup")
    old = backup["selection"]
    names = closure(prior["packages"], old["roots"])
    records, files = backup["receipts"], backup["files"]
    require(set(records) == set(files) == names, "invalid backup selection")
    for name in names:
        unit = Installation(project.root, prior["packages"][name])
        record = records[name]
        require(set(record) == {"installation", "phase", "created", "identity", "alias_identity", "resources"}
                and isinstance(record["created"], dict) and set(record["created"]) <= set(map(str, PARENTS))
                and record["installation"] == unit.expected and record["phase"] == "active"
                and record["resources"].keys() == files[name].keys() == unit.files.keys()
                and all(digest(base64.b64decode(files[name][p], validate=True)) == checksum
                        for p, checksum in unit.files.items()), f"{name}: invalid backup resources")
    project.verify_history(old, records, files)


def prepare(stage, source, target, before_ids, backup, rollback):
    """Stage on the project volume so each new inode is known before it becomes visible."""
    ids = {}
    for rel, value in target.items():
        if source.get(rel) == value:
            ids[rel] = before_ids[rel]
            continue
        slot = stage / digest(rel.encode())
        if value == "dir":
            slot.mkdir()
        elif value.startswith("../"):
            slot.symlink_to(value)
        else:
            name, *path = Path(rel).relative_to(SLOT).parts
            data = (base64.b64decode(backup["files"][name]["/".join(path)], validate=True) if rollback
                    else (HERE / "skills" / name / Path(*path)).read_bytes())
            require(digest(data) == value, f"invalid source file: {rel}")
            slot.write_bytes(data)
        ids[rel] = identity(slot)
    return ids


def operations(source, target):
    # Clear obsolete paths bottom-up, install directories before files and aliases last.
    removed = sorted(source.keys() - target.keys(), key=lambda p: (-len(Path(p).parts), p))
    changed = sorted((p for p in target if target[p] != source.get(p)),
                     key=lambda p: (target[p].startswith("../"), len(Path(p).parts), p))
    return removed + changed


def change_node(root, stage, rel, source, target, before, after):
    path = root / rel
    verify_node(path, source.get(rel), before.get(rel))
    io.guard(path.parent)
    if rel not in target:
        if source[rel] == "dir":
            path.rmdir()
        else:
            path.unlink()
    else:
        slot = stage / digest(rel.encode())
        verify_node(slot, target[rel], after[rel])
        slot.replace(path)
    verify_node(path, target.get(rel), after.get(rel))


def write_receipt(unit, before, after):
    expected = digest(encoded(before)) if before else None
    if after:
        io.atomic_write(unit.receipt, encoded(after), expected, mode=0o600)
    else:
        require(io.fingerprint(unit.receipt) == expected, f"changed registration: {unit.name}")
        unit.receipt.unlink()


def resume(project, stage, units, source, target, records, final, preview):
    """A crash can separate one filesystem change from its progress checkpoint."""
    journal = project.state["pending"]
    before, after = journal["before"], journal["after"]
    paths = operations(source, target)
    names = sorted(units)
    steps = paths + names
    done = journal["done"]
    require(type(done) is int and 0 <= done <= len(steps), "invalid migration progress")
    # Validate the entire prefix and suffix before resuming, including unmodified files.
    indexes = {key: i for i, key in enumerate(steps)}
    staged = set()
    for key in sorted(source.keys() | target.keys() | units.keys()):
        index = indexes.get(key, -1)
        applied = index < done
        if key in units:
            token = units[key].token
            start, end = (digest(encoded(group[key])) if key in group else None for group in (records, final))
            if index == done and token == end:
                applied = True
            require(token == (end if applied else start), f"changed receipt: {key}")
        else:
            path = project.root / key
            slot = stage / digest(key.encode())
            if index == done and (not os.path.lexists(slot) if key in target else not os.path.lexists(path)):
                applied = True
            node, ids = (target, after) if applied else (source, before)
            verify_node(path, node.get(key), ids.get(key))
            if not applied and key in target:
                verify_node(slot, target[key], after[key])
                staged.add(slot.name)
        if index == done and applied:
            journal["done"] = done + 1
    if stage.exists():
        require({p.name for p in stage.iterdir()} == staged, "unexpected staged files")
    else:
        require(journal["done"] == len(steps), "missing staging directory")
    for unit in units.values():
        if unit.package.is_dir():
            for path in unit.package.rglob("*"):
                rel = str(path.relative_to(project.root))
                require(rel in source or rel in target, f"unexpected resource: {path}")
    if preview:
        return
    if journal["done"] != done:
        project.save()
    for i in range(journal["done"], len(steps)):
        key = steps[i]
        if key in units:
            write_receipt(units[key], records.get(key), final.get(key))
        else:
            change_node(project.root, stage, key, source, target, before, after)
        journal["done"] = i + 1
        project.save()
    for name, unit in units.items():
        require(unit.inspect() == final.get(name), f"incomplete transition: {name}")
    if stage.exists():
        stage.rmdir()


def transition(project, prior, old, backup, action, preview, accepted):
    rollback = action == "rollback"
    pending = project.pending
    source_catalog, target_catalog = (project.catalog, prior) if rollback else (prior, project.catalog)
    describe(source_catalog, target_catalog, project.roots)
    source, target = (layout(c, project.roots) for c in (source_catalog, target_catalog))
    previous, following = (closure(c["packages"], project.roots) for c in (source_catalog, target_catalog))
    project.guard_selection(previous | following)
    io.guard_write(project.path)
    io.guard_write(project.root, directory=True)
    units = {}
    for name in sorted(previous | following):
        conflict_check(project.root, name)
        package = target_catalog["packages"][name] if name in following else source_catalog["packages"][name]
        unit = units[name] = Installation(project.root, package)
        unit.guard_targets()
        io.guard_write(unit.receipt)
    references(project.root, target_catalog, following)
    if backup is not None:
        verify_backup(project, prior, backup)
        key = project.state["migration"]
        if not pending and not rollback:
            require(accepted is None, "already updated; plan no longer applies")
            for name, unit in units.items():
                entry = unit.inspect()
                require(entry and entry["phase"] == "active" if name in following else entry is None,
                        f"{name}: changed since migration")
            return "unchanged"

    if pending:
        require(set(pending) == {"action", "only", "migration", "plan_id", "before", "after",
                                 "stage", "identity", "done"}, "invalid migration journal")
        before = pending["before"]
        require(set(before) == source.keys() and pending["after"].keys() == target.keys(),
                "invalid pending selection")
        records = receipts(project.root, source_catalog["packages"], previous, before, backup["receipts"])
    else:
        records = {}
        for name in sorted(units):
            if name in previous:
                record = Installation(project.root, source_catalog["packages"][name]).inspect()
                require(record and record["phase"] == "active", f"{name}: missing active installation")
                records[name] = record
            else:
                require(units[name].inspect() is None, f"{name}: existing entry outside selection")
        before = {rel: identity(project.root / rel) for rel in source}
        if backup is None:
            backup = capture(project, old, records)
            verify_backup(project, prior, backup)
            key = project.write_backup(backup, preview=True)
        for rel in operations(source, target):
            path = project.root / rel
            io.guard_write(path.parent, directory=True)
            if rel in source and not source[rel].startswith("../"):
                io.guard_write(path, directory=source[rel] == "dir")
            if rel in source and rel in target:
                require(source[rel] != "dir" and target[rel] != "dir", f"file/directory collision: {path}")
    require(records == receipts(project.root, source_catalog["packages"], previous, before, backup["receipts"]),
            "source ownership differs from backup")
    direction = "rollback" if rollback else "update"
    plan_id = digest(encoded(dict(action=direction, root=identity(project.root), backup=key,
                                  source=records, paths=before, target=project.release)))
    print(f"backup={project.path.parent / 'backups' / (key + '.json')}\nplan_id={plan_id}")
    if pending:
        require(pending["plan_id"] == plan_id, "interrupted operation changed")
    if preview and not pending:
        return "planned" if action == "plan" else "would " + direction
    require(preview or accepted == plan_id,
            f"review skills {direction} --dry-run and supply --accept-plan PLAN_ID")
    if not pending:
        if not rollback:
            require(project.write_backup(backup) == key, "backup changed")
        token = project.token
        stage = Path(tempfile.mkdtemp(prefix=".aiwb-change-", dir=project.root))
        try:
            after = prepare(stage, source, target, before, backup, rollback)
            pending = dict(action=direction, only=sorted(project.roots), migration=key, plan_id=plan_id,
                           before=before, after=after, stage=stage.name, identity=identity(stage), done=0)
            project.state = dict(release=project.release, roots=old["roots"], created=old["created"],
                                 backup=None, upgrade_roots=old["roots"], migration=key, pending=pending)
            project.save()
        except BaseException:
            # Never discard staged files after the journal has become visible.
            if io.fingerprint(project.path, writable=False) == token:
                for child in stage.iterdir():
                    if child.is_symlink() or child.is_file():
                        child.unlink()
                    else:
                        child.rmdir()
                stage.rmdir()
            raise
    require(re.fullmatch(r"\.aiwb-change-[a-z0-9_]{8}", pending["stage"]), "invalid staging path")
    stage = project.root / pending["stage"]
    io.guard(stage)
    if stage.exists():
        require(identity(stage) == pending["identity"], "replaced staging directory")
    final = receipts(project.root, target_catalog["packages"], following, pending["after"], backup["receipts"])
    restored = refresh_history(project, old, final) if rollback and not preview else None
    require(project.read_backup(key) == backup, "backup changed before migration")
    resume(project, stage, units, source, target, records, final, preview)
    if preview:
        return "would resume " + direction
    references(project.root, target_catalog, following)
    require(project.read_backup(key) == backup, "backup changed during migration")
    if rollback:
        project.state = restored
    else:
        project.state.pop("pending")
    project.save()
    return "rolled back" if rollback else "updated"
