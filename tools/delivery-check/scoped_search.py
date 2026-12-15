"""Find files containing one literal under an explicitly selected Git worktree."""
import argparse
import json
import os
from pathlib import Path
import stat
import subprocess
import time

from delivery_check import git, git_bytes, verify_origin


def local_path(root, name):
    relative = Path(name)
    if not name or relative.is_absolute() or ".." in relative.parts:
        raise ValueError("expected a checkout-relative path")
    path = root
    for part in relative.parts:
        path /= part
        mode = path.lstat().st_mode
        if part.casefold() == ".git" or not (stat.S_ISREG(mode) or stat.S_ISDIR(mode)):
            raise ValueError("not a local search input")
        if stat.S_ISDIR(mode):
            try:
                (path / ".git").lstat()
            except FileNotFoundError:
                continue
            raise ValueError("nested checkout")
    return path


def search_bound(root: Path, path: str, literal: str) -> dict:
    """Caller verifies repository identity. Never inherit a root or follow an alias."""
    if (not root.is_absolute() or root.resolve(strict=True) != root or not literal
            or not (root / ".git").exists() or (root / ".git").is_symlink()
            or Path(git(root, "rev-parse", "--show-toplevel")) != root):
        raise ValueError("unverified search")
    target = local_path(root, path)
    names = git_bytes(root, "--literal-pathspecs", "ls-files", "-z", "--cached", "--others",
                      "--exclude-standard", "--", str(target.relative_to(root)))
    matches = []
    remaining = 8 * 1024 * 1024
    deadline = time.monotonic() + 2
    needle = literal.encode()
    partial = False
    for index, raw in enumerate(names.split(b"\0", 1001)):
        if not raw:
            continue
        if index >= 1000 or time.monotonic() >= deadline or len(matches) >= 20 or not remaining:
            partial = True
            break
        name = os.fsdecode(raw)
        try:
            file = local_path(root, name)
            file.relative_to(target)
        except (FileNotFoundError, ValueError):
            continue  # Deleted entry, link or nested worktree.
        if not file.is_file():
            continue
        with file.open("rb") as stream:
            data = stream.read(min(remaining, 1024 * 1024))
            remaining -= len(data)
            partial |= os.fstat(stream.fileno()).st_size > len(data)
        if needle in data:
            matches.append(name)
    return {"status": "partial" if partial else "matched" if matches else "no_match",
            "matches": matches}


EXIT = {"matched": 0, "no_match": 1, "partial": 3, "failed": 2, "unverified": 2}


def collect(job, timeout):
    """Poll the caller's Popen handle. Only the client can launch or retry."""
    try:
        output, _ = job.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"status": "running", "pid": job.pid}
    try:
        result = json.loads(output)
        if EXIT[result["status"]] == job.returncode:
            return result
    except (ValueError, KeyError, TypeError):
        pass
    return {"status": "failed"}


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--repository", required=True)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--path", required=True)
    parser.add_argument("literal")
    try:
        args = parser.parse_args()
        if not args.root.is_absolute() or args.root.resolve(strict=True) != args.root or not (args.root / ".git").exists():
            raise ValueError("unverified root")
        verify_origin(args.repository, args.root)
        result = search_bound(args.root, args.path, args.literal)
    except (ValueError, FileNotFoundError, NotADirectoryError, RuntimeError):
        result = {"status": "unverified"}
    except subprocess.CalledProcessError as error:
        result = {"status": "unverified" if error.returncode == 1 else "failed"}
    except (OSError, subprocess.TimeoutExpired):
        result = {"status": "failed"}
    print(json.dumps(result))
    return EXIT[result["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
