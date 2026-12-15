"""Read-only review manifest. Never stage, commit or follow untracked links."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

from delivery_check import COMMIT, digest_json, file_digest, git, git_bytes, observe_checkout


def revision(root, value):
    if (not value or not re.fullmatch(COMMIT, value)
            or git(root, "rev-parse", "--verify", value + "^{commit}") != value):
        raise ValueError("expected_full_commit")
    return value


def paths(data):
    return [os.fsdecode(name) for name in data.split(b"\0") if name]


def patch(root, *revisions):
    args = ("diff", "--no-ext-diff", "--no-textconv", "--no-renames", "--ignore-submodules=none")
    names = git_bytes(root, *args, "--name-only", "-z", *revisions, "--")
    data = git_bytes(root, *args, "--binary", "--full-index", *revisions, "--")
    return {"paths": paths(names), "sha256": hashlib.sha256(data).hexdigest()}


def manifest(args):
    root = args.root
    checkout = observe_checkout(args.repository, root)
    root = root.resolve()
    base = revision(root, args.base)
    if args.mode == "fixed":
        tip = revision(root, args.commit)
    else:
        if args.commit is not None:
            raise ValueError("unexpected_commit")
        tip = checkout["commit"]
    try:
        bases = git(root, "merge-base", "--all", base, tip).splitlines()
    except subprocess.CalledProcessError as exc:
        raise ValueError("merge_base_unavailable") from exc
    if len(bases) != 1:
        raise ValueError("ambiguous_merge_base")
    result = dict(repository=args.repository, mode=args.mode, base=base, merge_base=bases[0],
                  commit=tip, committed=patch(root, bases[0], tip))
    if args.mode != "fixed":
        entries = paths(git_bytes(root, "ls-files", "-v", "-z"))
        if any(item.startswith("S") or item[0].islower() for item in entries):
            raise ValueError("hidden_worktree_entries")
        result["ref"] = git(root, "rev-parse", "--symbolic-full-name", "HEAD")
        if args.mode == "branch" and (not checkout["clean"] or result["ref"] == "HEAD"):
            raise ValueError("use_worktree_or_fixed")
    if args.mode == "worktree":
        if git_bytes(root, "ls-files", "--unmerged", "-z"):
            raise ValueError("unresolved_index")
        result.update(staged=patch(root, "--cached", tip), unstaged=patch(root))
        if any((root / path).is_dir() for path in result["unstaged"]["paths"]):
            raise ValueError("nested_worktree_unverified")
        new = {}
        for name in paths(git_bytes(root, "ls-files", "-z", "--others", "--exclude-standard")):
            file = root / name
            if file.is_symlink():
                digest = hashlib.sha256(os.fsencode(os.readlink(file))).hexdigest()
            else:
                digest = file_digest(root, name)
            new[name] = {"mode": file.lstat().st_mode, "sha256": digest}
        result["untracked"] = new
    changed = any(result.get(layer, {}).get("paths") for layer in ("committed", "staged", "unstaged"))
    result["status"] = "observed" if changed or result.get("untracked") else "empty"
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--repository", required=True)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--base", required=True)
    parser.add_argument("--mode", choices=["branch", "worktree", "fixed"], required=True)
    parser.add_argument("--commit")
    parser.add_argument("--expect")
    args = parser.parse_args()
    try:
        result = manifest(args)
        digest = digest_json(result)
        if manifest(args) != result or (args.expect is not None and digest != args.expect):
            raise ValueError("candidate_changed")
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        reason = str(exc) if isinstance(exc, ValueError) else "checkout_unavailable"
        print(json.dumps(dict(status="error", reason=reason)))
        return 2
    print(json.dumps(dict(result, digest=digest), sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
