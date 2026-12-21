#!/usr/bin/env python3
"""Verify the project's Matt package, or the pinned global copy for a new project.

Git object hashing matches the pinned upstream tree, including file modes and
extra/missing files. This proves package content, not client loading or ownership
for later updates. Python 3.9+, standard library only.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess

SOURCE = {
    "repository": "https://github.com/mattpocock/skills",
    "commit": "6634aff3416b6cd9cc6ac825ab68349096ff35eb",
    "path": "skills/engineering/setup-matt-pocock-skills",
    "tree": "6127a96e3b4cb8bdb3a5f088d3a549c20863c3e0",
}
# Preserve the previously distributed project baseline during global upgrades.
PROJECT_PIN = {
    "revision": "abeeaf95660ba9e8b7c753eb38f441ca707a8823",
    "tree_digest": "b644b684781fd5baae57f6be000a180a4d4448d7",
}
ENTRY = Path(".agents/skills/setup-matt-pocock-skills")


def object_id(kind, data):
    return hashlib.sha1(kind + b" " + str(len(data)).encode() + b"\0" + data).digest()


def tree_id(directory):
    entries = []
    for child in directory.iterdir():
        mode = child.lstat().st_mode
        name = os.fsencode(child.name)
        if stat.S_ISDIR(mode):
            entries.append((name + b"/", b"40000", name, tree_id(child)))
        elif stat.S_ISREG(mode):
            file_mode = b"100755" if mode & stat.S_IXUSR else b"100644"
            entries.append((name, file_mode, name, object_id(b"blob", child.read_bytes())))
        else:
            # This pinned package contains only regular files and directories.
            raise ValueError("package contains a symlink or non-regular file")
    content = b"".join(mode + b" " + name + b"\0" + digest
                       for _, mode, name, digest in sorted(entries))
    return object_id(b"tree", content)


def project_package(entry):
    """Resolve links without permitting an intermediate global discovery hop."""
    forbidden = set()
    for base in (".agents", ".codex", ".claude", ".trae"):
        path = Path.home() / base / "skills"
        forbidden.update((path, path.resolve()))
    path = entry
    for _ in range(40):
        if any(path == base or base in path.parents for base in forbidden):
            return None
        for prefix in (*reversed(path.parents), path):
            if prefix.is_symlink():
                target = Path(os.readlink(prefix))
                if not target.is_absolute():
                    target = prefix.parent / target
                path = Path(os.path.normpath(str(target / path.relative_to(prefix))))
                break
        else:
            return path.resolve(strict=True)
    raise ValueError("too many package symlinks")


def check_parents(entry):
    for directory in (entry.parent.parent, entry.parent):
        if directory.is_symlink() or (directory.exists() and not directory.is_dir()):
            raise ValueError(f"{directory}: linked or obstructed Skill directory")


def bootstrap_entry(entry):
    """Only an absent project slot permits the shared user entry."""
    check_parents(entry)
    try:
        entry.lstat()  # A broken link is still a project choice.
    except FileNotFoundError:
        shared = Path.home() / ".agents/skills" / entry.name
        check_parents(shared)
        if os.path.lexists(shared):
            return shared, "global"
    return entry, "project"


def verify(project):
    root = Path(project).expanduser().resolve(strict=True)
    result = {"status": "BLOCKED", "source": SOURCE,
              "project_entry": str(root / ENTRY / "SKILL.md"), "writes": False}
    proc = subprocess.run(["git", "-C", str(root), "rev-parse", "--show-toplevel"],
                          capture_output=True, text=True, timeout=10)
    if proc.returncode or Path(proc.stdout.strip()).resolve() != root or root == Path.home().resolve():
        return dict(result, code="INVALID_PROJECT_ROOT")
    entry, scope = bootstrap_entry(root / ENTRY)
    result.update(scope=scope, entry=str(entry / "SKILL.md"))
    if not entry.exists():
        return dict(result, code="DEPENDENCY_LINK_BROKEN" if entry.is_symlink()
                    else "PROJECT_DEPENDENCY_MISSING")
    package = project_package(entry) if scope == "project" else entry.resolve(strict=True)
    if package is None:
        return dict(result, code="GLOBAL_DEPENDENCY_REJECTED")
    result["resolved_package"] = str(package)
    if not package.is_dir() or not (package / "SKILL.md").is_file():
        return dict(result, code=f"{scope.upper()}_DEPENDENCY_INCOMPLETE")
    actual = tree_id(package).hex()
    result["actual_tree"] = actual
    if scope == "project" and actual == PROJECT_PIN["tree_digest"]:
        result["source"] = dict(SOURCE, commit=PROJECT_PIN["revision"], tree=actual)
    elif actual != SOURCE["tree"]:
        return dict(result, code="DEPENDENCY_TREE_MISMATCH")
    return dict(result, status="PASS", code=f"PINNED_{scope.upper()}_PACKAGE",
                verification="full Git tree: file names, bytes and modes")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True, help="exact target Git checkout root")
    args = parser.parse_args()
    try:
        result = verify(args.project)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        result = {"status": "BLOCKED", "code": "DEPENDENCY_UNREADABLE",
                  "reason": type(error).__name__, "writes": False}
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
