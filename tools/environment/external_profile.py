"""Data-only external Profiles for aiwb-tools. No host selection or shell probes."""
import argparse
from contextlib import contextmanager
import fcntl
from functools import partial
import hashlib
import json
import os
import re
import shutil
import stat
import sys

import env

IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")
BACKUP_ID = re.compile(r"[0-9]{8}T[0-9]{6}Z(?:-[0-9]+)?")
PENDING = "pending_config_block"


class Invalid(ValueError):
    """Only field names and fixed diagnostics, never user-supplied configuration text."""


def require(condition, reason):
    if not condition:
        raise Invalid(reason)


def identifier(value, field):
    require(isinstance(value, str) and IDENTIFIER.fullmatch(value), f"invalid {field}")
    return value


def fields(obj, allowed, where):
    require(isinstance(obj, dict), f"{where}: expected object")
    for name in obj.keys() - allowed:
        field = name if IDENTIFIER.fullmatch(name) else "field"
        raise Invalid(f"{where}: unsupported {field}")


def read_bytes(path):
    with env.open_safe_dir(os.path.dirname(path)) as (fd, _):
        name = os.path.basename(path)
        info = os.stat(name, dir_fd=fd, follow_symlinks=False)
        require(stat.S_ISREG(info.st_mode), "expected regular file without symlinks")
        return env.read_file_in_dir(fd, name)[0]


def read_json(path, where):
    try:
        raw = read_bytes(path)
    except FileNotFoundError:
        if where == "state":
            return {"components": {}}
        raise Invalid(f"{where}: file not found") from None
    except (OSError, RuntimeError, Invalid):
        raise Invalid(f"{where}: expected a readable regular file without symlinks") from None
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=env._unique_json_object,
                          parse_constant=env._reject_json_constant)
    except (ValueError, RecursionError):
        raise Invalid(f"{where}: invalid JSON or duplicate key") from None


def local_path(value, field):
    require(isinstance(value, str) and value.isprintable() and value.startswith(("/", "~/")),
            f"{field}: expected absolute or ~/ path")
    path = env.expand(value)
    require(not path.startswith("//") and os.path.normpath(path) == path, f"invalid {field}")
    return path


def target_path(value):
    path = local_path(value, "path")
    home = os.environ["HOME"]
    # Reserve both the state tree and its parents before any of them exist.
    relative = os.path.relpath(path, home).casefold()
    state = os.path.relpath(env.STATE_DIR, home).casefold()
    require(path != home and env._is_under(path, home)
            and not env._is_under(relative, state) and not env._is_under(state, relative),
            "path must be inside HOME and outside the environment state")
    return path


def check_target(path, profile_file=None):
    require(not env.symlink_ancestor(path), "path: symlink in parent directory")
    if os.path.lexists(path):
        info = os.lstat(path)
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "path: expected a file without links")
        if profile_file:
            require(not os.path.samefile(path, profile_file), "path overlaps profile-file")
    require(path != profile_file, "path overlaps profile-file")


def load_profile(path, only):
    require(os.path.isabs(path) and path == os.path.normpath(path), "--profile-file requires an absolute path")
    profile = read_json(path, "profile-file")
    fields(profile, {"profile", "components", "user_bin_dirs"}, "profile")
    identifier(profile.get("profile"), "profile")
    dirs = profile.get("user_bin_dirs", [])
    require(isinstance(dirs, list), "invalid user_bin_dirs")
    for item in dirs:
        local_path(item, "user_bin_dirs")
    components = profile.get("components")
    require(isinstance(components, list) and components, "expected non-empty components list")
    names = set()
    for comp in components:
        require(isinstance(comp, dict), "invalid component")
        cid = identifier(comp.get("id"), "component id")
        require(cid not in names, "duplicate component id")
        names.add(cid)
        common = {"id", "type", "install_with", "opt_in", "owner"}
        identifier(comp.get("owner", "ai-workbench"), "owner")
        require(isinstance(comp.get("opt_in", False), bool), "invalid opt_in")
        companions = comp.get("install_with", [])
        require(isinstance(companions, list), "invalid install_with")
        for child in companions:
            identifier(child, "install_with")
        if comp.get("type") == "config_block":
            fields(comp, common | {"path", "body"}, cid)
            comp["path"] = target_path(comp.get("path"))
            body = comp.get("body")
            require(isinstance(body, list) and body and all(
                isinstance(line, str) and line.splitlines() in ([], [line]) and "\0" not in line
                and env.MARKER not in line for line in body), f"{cid}: invalid body or embedded marker")
            try:
                "\n".join(body).encode("utf-8")
            except UnicodeEncodeError:
                raise Invalid(f"{cid}: body must be valid UTF-8") from None
        elif comp.get("type") == "tool":
            fields(comp, common | {"bin", "required"}, cid)
            identifier(comp.get("bin"), "bin")
            identifier(comp.get("owner"), "owner")
            require(isinstance(comp.get("required", False), bool), "invalid required")
        else:
            raise Invalid(f"{cid}: unsupported component type")
    # Validate the complete graph, but only observe the selected closure.
    env.selected_components(profile, names)
    for name in only:
        identifier(name, "--only")
    selected = env.selected_components(profile, only)
    targets = {}
    for comp in selected:
        if comp["type"] == "config_block":
            check_target(comp["path"], path)
            targets[comp["id"]] = comp["path"]
    paths = set(targets.values())
    for target in paths:
        require(not any(env._is_under(os.path.dirname(target), p) for p in paths),
                "path: a file cannot also be a parent directory")
    return profile, targets


def plan_tool(comp, ctx, plan):
    cid, name = comp["id"], comp["bin"]
    visible = shutil.which(name)
    installed = visible or env.find_on_disk(ctx, name)
    plan.observe(cid, [f"bin={name} owner={comp['owner']} path={installed or '-'}"])
    if visible:
        plan.note(cid, "visible on PATH")
    elif installed:
        plan.block(cid, "installed but not visible on PATH; check PATH")
    elif comp.get("required"):
        plan.block(cid, "required tool missing; no verified installation channel")
    else:
        plan.note(cid, "optional tool missing")


def check_block(state, comp, text):
    cid, path = comp["id"], comp["path"]
    begin, end = env.block_markers(comp)
    lines = (text or "").splitlines()
    current = env.extract_block(text or "", begin, end)
    if lines.count(begin) != int(current is not None) or lines.count(end) != int(current is not None):
        return "ambiguous or incomplete block markers"
    record = state["components"].get(cid)
    if record is None:
        return None if current is None else "unmanaged block"
    if record.get("path") != path or record.get("owner") != comp.get("owner", "ai-workbench"):
        return "component path or owner differs from receipt"
    if current is None or env.sha256_text(current) != record.get("sha256_after_apply"):
        return "managed block missing or edited"


def digest(data):
    return hashlib.sha256(data).hexdigest() if data is not None else None


def entry_digest(entry):
    return env.sha256_text(json.dumps(entry, sort_keys=True))


def load_state():
    env.ensure_state_boundary()
    state = read_json(env.STATE_PATH, "state")
    require(isinstance(state, dict) and isinstance(state.get("components"), dict)
            and all(isinstance(rec, dict) for rec in state["components"].values()), "invalid state")
    return state


@contextmanager
def checkpoint(state, action, entry, directory, before, after, record):
    """Journal one file transition. A retry can identify either side of os.replace."""
    require(PENDING not in state, "unfinished operation")
    state[PENDING] = dict(action=action, id=entry["component"], path=entry["original_path"],
                          backup=os.path.basename(directory), before=before, after=digest(after), record=record)
    env.save_state(state)
    try:
        yield
    except (OSError, RuntimeError):
        # A rejected replace/unlink changed nothing. Discard only our pending
        # operation. Abrupt termination instead leaves it available for retry.
        finish(state, written=False)
        raise
    finish(state)


def finish(state, written=True):
    change = state.pop(PENDING)
    if written:
        if change["record"] is None:
            state["components"].pop(change["id"], None)
        else:
            state["components"][change["id"]] = change["record"]
    env.save_state(state)


def resume(state, args, targets):
    if PENDING not in state:
        return
    change = state[PENDING]
    cid = identifier(change["id"], "pending id")
    path = target_path(change["path"])
    require(change["action"] == args.action and (
        (args.action == "apply" and targets.get(cid) == path) or
        (args.action == "restore" and not args.dry_run and args.backup == change["backup"])),
        "interrupted write; retry the original apply or restore")
    check_target(path)
    try:
        actual = digest(read_bytes(path))
    except FileNotFoundError:
        actual = None
    require(actual in (change["before"], change["after"]), "target changed since interrupted write")
    if args.action == "apply" and actual == change["after"]:
        directory, entries = read_manifest(change["backup"])
        record = change["record"]
        require(record["backup_dir"] == directory and record["path"] == path
                and any(e["component"] == cid and e["original_path"] == path
                        and e["sha256_after_apply"] == actual
                        and entry_digest(e) == record["backup_entry_sha256"] for e in entries),
                "interrupted apply: backup differs from receipt")
    print(f"recovered {cid} backup={change['backup']}")
    finish(state, actual == change["after"])


def prepare_apply(ctx, comp, entry, updated):
    record = dict(path=comp["path"], owner=comp.get("owner", "ai-workbench"), version=None,
                  sha256_after_apply=env.sha256_text(entry["block"]["applied_body"]),
                  backup_dir=ctx.backup.dir, applied_at=env.utc_iso(), backup_entry_sha256=entry_digest(entry))
    return checkpoint(ctx.state, "apply", entry, ctx.backup.dir, entry["sha256"], updated, record)


def plan_block(comp, ctx, plan):
    env.plan_config_block(comp, ctx, plan, verify=partial(check_block, ctx.state, comp),
                          journal=partial(prepare_apply, ctx, comp))


def maintain(args, profile, state):
    ctx = env.Context(profile, profile["profile"], state=state)
    plan = env.build_plan(ctx, set(args.only), planners={"config_block": plan_block, "tool": plan_tool})
    print("selected=" + ",".join(sorted(set(args.only))) +
          " install_with=" + ",".join(sorted(ctx.planned_ids - set(args.only))))
    for cid, lines in plan.obs:
        print(f"[{cid}]", *lines)
    for label, items in (("note", plan.notes), ("blocked", plan.blocked), ("change", plan.changes)):
        for cid, message, *_ in items:
            print(f"{label} [{cid}] {message}")
    if args.action == "plan":
        return 0
    if args.action == "check":
        return int(bool(plan.changes or plan.blocked))
    if not plan.changes and not plan.blocked:
        print("unchanged")
    try:
        for cid, _, action in plan.changes:
            action()
            print(f"applied [{cid}]")
    finally:
        if ctx.backup.dir:
            print(f"backup={os.path.basename(ctx.backup.dir)}")
    return int(bool(plan.blocked))


def read_manifest(backup):
    """Validate the entire batch before allowing any v2 entry to be restored."""
    require(BACKUP_ID.fullmatch(backup), "invalid backup ID")
    directory = os.path.join(env.BACKUP_ROOT, backup)
    data = read_json(os.path.join(directory, "manifest.json"), "manifest")
    require(data["version"] == env.MANIFEST_VERSION and isinstance(data["entries"], list)
            and data["entries"], "expected non-empty v2 backup")
    seen = set()
    for entry in data["entries"]:
        require(entry["kind"] == "config_block", "unsupported backup entry")
        cid = identifier(entry["component"], "backup component")
        require(cid not in seen, "repeated backup component")
        seen.add(cid)
        path = target_path(entry["original_path"])
        require(path == entry["original_path"], "expected absolute backup target")
        check_target(path)
        dirs = env._entry_created_dirs(entry)
        require(not entry["existed"] or not dirs, "existing file cannot have new parent directories")
        parent = os.path.dirname(path)
        for created in reversed(dirs):
            require(created == parent and parent != os.environ["HOME"], "invalid created directories")
            parent = os.path.dirname(parent)
        block = entry["block"]
        begin, end = env.block_markers({"id": cid})
        require((block["begin"], block["end"]) == (begin, end)
                and isinstance(block["applied_body"], str) and env.MARKER not in block["applied_body"]
                and isinstance(block["inserted_blank_after"], bool)
                and env._is_valid_sha256(entry["sha256_after_apply"])
                and isinstance(entry["existed"], bool), "invalid block metadata")
        if entry["existed"]:
            name = entry["backup_file"]
            require(isinstance(name, str) and os.path.basename(name) == name and name not in ("", ".", ".."),
                    "invalid backup file")
            original = read_bytes(os.path.join(directory, name))
            require(digest(original) == entry["sha256"], "damaged backup file")
            previous = env.extract_block(original.decode("utf-8"), begin, end)
        else:
            require(entry["backup_file"] is None and entry["sha256"] is None, "invalid new file backup")
            previous = None
        require(previous == block["previous_body"], "backup block does not match original")
        before = entry["state_before"]
        if previous is None:
            require(before == {}, "unexpected prior ownership")
        else:
            require(set(before) == {cid} and before[cid]["path"] == path
                    and before[cid].get("owner")
                    and before[cid]["sha256_after_apply"] == env.sha256_text(previous),
                    "invalid prior ownership")
    return directory, data["entries"]


def already_restored(entry, record):
    cid = entry["component"]
    if record != entry["state_before"].get(cid):
        return False
    try:
        text = read_bytes(entry["original_path"]).decode("utf-8")
    except FileNotFoundError:
        text = ""
    block = entry["block"]
    begin, end = block["begin"], block["end"]
    expected = block["previous_body"]
    lines = text.splitlines()
    return (lines.count(begin) == lines.count(end) == int(expected is not None)
            and env.extract_block(text, begin, end) == expected)


def restore(args, state):
    directory, entries = read_manifest(args.backup)
    resume(state, args, {})
    components = state["components"]
    for entry in entries:
        record = components.get(entry["component"])
        if record and record.get("backup_dir") == directory:
            require(record["path"] == entry["original_path"]
                    and record["sha256_after_apply"] == env.sha256_text(entry["block"]["applied_body"])
                    and ("backup_entry_sha256" not in record or record["backup_entry_sha256"] == entry_digest(entry)),
                    "manifest differs from receipt")
    require({cid for cid, rec in components.items() if rec.get("backup_dir") == directory}
            <= {e["component"] for e in entries}, "incomplete backup")

    def prepare(entry, current, updated):
        return checkpoint(state, "restore", entry, directory, digest(current), updated,
                          entry["state_before"].get(entry["component"]))

    failed = False
    for entry in reversed(entries):
        cid = entry["component"]
        print(f"[{cid}] {entry['original_path']}")
        record = components.get(cid)
        if not record or record.get("backup_dir") != directory:
            if already_restored(entry, record):
                print("skipped: no active change from this backup")
                continue
            print("skipped: missing or conflicting ownership")
            failed = True
            continue
        outcome = env.restore_config_block(entry, entry["original_path"], False, lambda _: None,
                                           dry_run=args.dry_run, journal=prepare)
        if outcome == env.RESTORE_OK:
            print("would restore" if args.dry_run else "restored")
        else:
            print(f"{outcome}: block missing, edited or inaccessible")
            failed = True
            if PENDING in state:
                break
    return int(failed)


def main():
    parser = argparse.ArgumentParser(prog="aiwb-tools env", description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    for action in ("plan", "apply", "check"):
        cmd = commands.add_parser(action, allow_abbrev=False)
        cmd.add_argument("--profile-file", required=True, help="absolute path to trusted local JSON")
        cmd.add_argument("--only", required=True, action="append", metavar="ID")
    cmd = commands.add_parser("restore", allow_abbrev=False)
    cmd.add_argument("--backup", required=True, help="backup ID printed by apply")
    cmd.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    try:
        home = os.environ.get("HOME", "")
        require(os.path.isabs(home) and home == os.path.normpath(home) and home != "/"
                and not os.path.islink(home), "expected absolute HOME directory")
        # A directory lock also covers the first install without creating a lock file on reads.
        with env.open_safe_dir(home) as (fd, _):
            write = args.action == "apply" or (args.action == "restore" and not args.dry_run)
            fcntl.flock(fd, fcntl.LOCK_EX if write else fcntl.LOCK_SH)
            state = load_state()
            if args.action == "restore":
                return restore(args, state)
            profile, targets = load_profile(args.profile_file, args.only)
            resume(state, args, targets)
            return maintain(args, profile, state)
    except Invalid as exc:
        print(f"BLOCKED: {exc}", file=sys.stderr)
    except (OSError, RuntimeError, ValueError, TypeError, KeyError, RecursionError, AttributeError) as exc:
        print(f"BLOCKED: {args.action} could not validate or access profile, target, state or backup "
              f"({type(exc).__name__})", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
