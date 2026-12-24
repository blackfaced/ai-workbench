"""Install the setup pair once per user or verify its files without writes."""
import argparse
import hashlib
from importlib.metadata import version
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
SKILL = HERE / "skill"
NAME = "setup-aiwb"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def resources():
    source = json.loads((HERE / "source.json").read_text())
    for name, expected in source["files"].items():
        if digest(SKILL / name) != expected:
            raise ValueError(f"wheel resource differs: {name}")
    return source, runpy.run_path(str(SKILL / "scripts/verify_matt_baseline.py"))


def fetch_baseline(dest, verifier):
    pin = verifier["SOURCE"]
    with tempfile.TemporaryDirectory() as tmp:
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env["GIT_TERMINAL_PROMPT"] = "0"

        def git(*args):
            result = subprocess.run(["git", *args], cwd=tmp, env=env, capture_output=True, timeout=90)
            if result.returncode:
                raise ValueError(f"upstream git {args[0]} failed: {result.stderr.decode(errors='replace').strip()}")
            return result.stdout

        git("init", "--bare", "-q")
        git("fetch", "--no-tags", "--depth=1", pin["repository"], pin["commit"])
        tree = pin["commit"] + ":" + pin["path"]
        if git("rev-parse", tree).decode().strip() != pin["tree"]:
            raise ValueError("upstream Git tree differs from pin")
        # Export only regular blobs. Keep attribution outside the verified tree.
        for row in git("ls-tree", "-rz", pin["tree"]).split(b"\0"):
            if not row:
                continue
            meta, name = row.split(b"\t", 1)
            mode, kind, oid = meta.split()
            path = Path(os.fsdecode(name))
            if kind != b"blob" or mode not in (b"100644", b"100755") or path.is_absolute() or ".." in path.parts:
                raise ValueError(f"invalid upstream entry: {name!r}")
            target = dest / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(git("cat-file", "blob", oid.decode()))
            target.chmod(0o755 if mode == b"100755" else 0o644)
        if verifier["tree_id"](dest).hex() != pin["tree"]:
            raise ValueError("exported baseline differs from pin")
        (dest.parent / "LICENSE.matt").write_bytes(git("show", pin["commit"] + ":LICENSE"))


def check_skill(path, source):
    for rel, expected in source["files"].items():
        file = path / rel
        if not file.is_file() or digest(file) != expected:
            raise ValueError(f"{file}: missing or differs from pinned resource")
    for file in path.rglob("*"):
        if file.is_symlink() or (not file.is_dir() and str(file.relative_to(path)) not in source["files"]):
            raise ValueError(f"{file}: unexpected package entry")


def check_project(root, source, verifier):
    result = verifier["verify"](root)
    if result["status"] != "PASS":
        raise ValueError(f'{result["project_entry"]}: {result["code"]}')
    entry, scope = verifier["bootstrap_entry"](root.resolve() / ".agents/skills" / NAME)
    package = verifier["project_package"](entry) if scope == "project" else entry.resolve(strict=True)
    if package is None:
        raise ValueError(f"{entry}: project entry resolves through global discovery")
    check_skill(package, source)
    print(f'PASS {NAME} scope={scope} {verifier["ENTRY"].name} scope={result["scope"]}')


def inspect(home, release, source, verifier):
    """All destinations are checked before fetching or creating anything."""
    shared = home / ".agents/skills"
    missing = {}
    for name in (NAME, verifier["ENTRY"].name):
        entry = shared / name
        claude = home / ".claude/skills" / name
        for path in (entry, claude):
            verifier["check_parents"](path)
        if os.path.lexists(entry):
            package = entry.resolve(strict=True)
            if not package.is_dir():
                raise ValueError(f"{entry}: not a directory")
            if name == NAME:
                check_skill(package, source)
            elif verifier["tree_id"](package).hex() != verifier["SOURCE"]["tree"]:
                raise ValueError(f"{entry}: baseline Git tree differs from pin")
        else:
            missing[entry] = release / name
        codex = Path(os.environ.get("CODEX_HOME") or home / ".codex") / "skills" / name
        for other in (codex, claude):
            if os.path.lexists(other):
                if not other.is_symlink() or other.resolve(strict=True) != entry.resolve(strict=True):
                    raise ValueError(f"{other}: conflicting client entry")
            elif other == claude:
                missing[other] = entry
    return missing


def release_path(home, number):
    path = home / ".local/share/setup-aiwb" / number
    for parent in (path, *path.parents):
        if parent == home:
            break
        if parent.is_symlink() or (parent.exists() and not parent.is_dir()):
            raise ValueError(f"{parent}: linked or obstructed installation directory")
    return path


def install(release, missing, source, verifier):
    if release.exists():
        raise ValueError(f"{release}: installation already exists with missing entries; inspect before repair")
    # No changes to discovery paths until the entire payload has been verified.
    with tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp)
        links = {str(path): str(target) for path, target in missing.items()}
        if release / NAME in missing.values():
            for rel in source["files"]:
                file = stage / NAME / rel
                file.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(SKILL / rel, file)
            check_skill(stage / NAME, source)
        dependency = verifier["ENTRY"].name
        if release / dependency in missing.values():
            fetch_baseline(stage / dependency, verifier)
        receipt = {"version": release.name, "skill": source, "baseline": verifier["SOURCE"],
                   "created_links": links,
                   "sha256": {str(f.relative_to(stage)): digest(f) for f in stage.rglob("*") if f.is_file()}}
        (stage / "installation.json").write_text(json.dumps(receipt, indent=2) + "\n")
        shutil.copytree(stage, release)  # Exclusive creation, even for concurrent installs.
    created = []
    try:
        for path in missing:
            path.parent.mkdir(parents=True, exist_ok=True)
            verifier["check_parents"](path)
            path.symlink_to(links[str(path)])
            created.append(path)
    except (OSError, ValueError):
        for path in reversed(created):
            if path.is_symlink() and os.readlink(path) == links[str(path)]:
                path.unlink()
        raise


def check_receipt(release, source, verifier):
    record = release / "installation.json"
    if record.is_symlink() or not record.is_file():
        raise ValueError(f"{record}: missing or linked installation record")
    receipt = json.loads(record.read_text())
    if (receipt["version"] != release.name or receipt["skill"] != source
            or receipt["baseline"] != verifier["SOURCE"]):
        raise ValueError(f"{record}: different installation version or source")
    for path, target in receipt["created_links"].items():
        if not Path(path).is_symlink() or os.readlink(path) != target:
            raise ValueError(f"{path}: managed link missing or changed")
    actual = {str(f.relative_to(release)): digest(f) for f in release.rglob("*")
              if f != record and not f.is_symlink() and f.is_file()}
    if actual != receipt["sha256"]:
        raise ValueError(f"{release}: installed files differ from installation record")


def run(args):
    source, verifier = resources()
    if args.project:
        return check_project(args.project, source, verifier)
    home = Path.home()
    release = release_path(home, version(NAME))
    missing = inspect(home, release, source, verifier)
    if release.exists():
        check_receipt(release, source, verifier)
    for path in missing:
        print(f"Missing: {path}", flush=True)
    if missing and args.action == "check":
        raise ValueError("setup incomplete")
    if missing and not args.dry_run:
        install(release, missing, source, verifier)
        check_receipt(release, source, verifier)
        if inspect(home, release, source, verifier):
            raise ValueError("setup incomplete after install")
    status = "PREVIEW" if args.dry_run else "PASS"
    print(f"{status} {NAME} {release.name} scope=global source={source['revision']}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["install", "check"])
    scope = parser.add_mutually_exclusive_group(required=True)
    scope.add_argument("--global", action="store_true", help="user-level Codex and Claude Code entries")
    scope.add_argument("--project", type=Path, help="check effective Skills at this Git root")
    parser.add_argument("--dry-run", action="store_true", help="preview installation without fetching or writing")
    args = parser.parse_args()
    if (args.action == "install" and args.project) or (args.action == "check" and args.dry_run):
        parser.error("use install --global [--dry-run] or check (--global | --project ROOT)")
    try:
        run(args)
    except (OSError, KeyError, ValueError, TypeError, AttributeError, RuntimeError, subprocess.SubprocessError) as error:
        print(f"BLOCKED: {error}", file=sys.stderr)
        return 1
    return 0
