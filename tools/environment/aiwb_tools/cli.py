"""Manage one pinned, project-owned Skill. No network access or client startup."""
import argparse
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

from . import _io as io

NAME = "aiwb-tools"
SKILL = "test-design"
FILES = ("SKILL.md", "agents/openai.yaml", "assets/design-template.md")
HERE = Path(__file__).resolve().parent
PACKAGE = Path(".agents/skills") / SKILL
ALIAS = Path(".claude/skills") / SKILL
LINK = "../../.agents/skills/" + SKILL
PARENTS = (PACKAGE.parents[1], PACKAGE.parent, ALIAS.parents[1], ALIAS.parent)


def require(ok, message):
    if not ok:
        raise ValueError(message)


def resources():
    manifest = json.loads((HERE / "source.json").read_bytes())
    require(manifest["version"] == version(NAME) and manifest["name"] == SKILL
            and manifest["source"] == "repo:skills/" + SKILL
            and re.fullmatch("[0-9a-f]{40}", manifest["revision"])
            and set(manifest["files"]) == set(FILES), "invalid distribution manifest")
    for name in FILES:
        require(io.fingerprint(HERE / "skill" / name, writable=False) == manifest["files"][name],
                f"missing or modified distribution resource: {name}")
    return manifest


def project(path):
    root = Path(path).resolve(strict=True)
    top = io.git_checkout(root, "rev-parse", "--show-toplevel", capture_output=True, text=True)
    require(top.returncode == 0 and root != Path.home().resolve()
            and root == Path(top.stdout.rstrip("\n")).resolve(), f"expected exact Git project root: {root}")
    return root


def identity(path):
    info = path.lstat()
    return [info.st_dev, info.st_ino]


class Installation:
    def __init__(self, root, source):
        self.root = root
        self.package = root / PACKAGE
        self.alias = root / ALIAS
        self.receipt = (Path.home().resolve() / ".local/share/aiwb-tools/projects"
                        / io.sha256_text(str(root)) / (SKILL + ".json"))
        self.expected = dict(project=str(root), source=source, package=str(PACKAGE),
                             alias=str(ALIAS), link=LINK)
        self.files = source["files"]

    def inspect(self):
        for rel in PARENTS:
            path = self.root / rel
            io.guard(path, writable=False)
            require(not path.exists() or path.is_dir(), f"expected directory: {path}")
        tracked = io.git_checkout(self.root, "ls-files", "-z", "--", str(PACKAGE), str(ALIAS),
                                  capture_output=True, check=True)
        require(not tracked.stdout, "project tracks a target in Git; keep it under its existing owner")
        self.token = io.fingerprint(self.receipt, writable=False)
        if self.token is None:
            for path in (self.package, self.alias):
                require(not os.path.lexists(path), f"unmanaged entry: {path}")
            return None
        data = json.loads(self.receipt.read_bytes())
        require(data["installation"] == self.expected, f"receipt differs from pinned release: {self.receipt}")
        require(isinstance(data["created"], dict) and set(data["created"]) <= set(map(str, PARENTS)),
                "invalid receipt directories")
        phase = data["phase"]
        require(phase in ("installing", "active", "removing"), "unknown receipt phase")
        if os.path.lexists(self.package):
            io.guard(self.package, writable=False)
            require(self.package.is_dir() and identity(self.package) == data["identity"],
                    f"package replaced: {self.package}")
            allowed = set(FILES) | {"assets", "agents"}
            for file in self.package.rglob("*"):
                rel = str(file.relative_to(self.package))
                require(rel in allowed and not file.is_symlink(), f"unexpected resource: {file}")
                if rel not in FILES:
                    require(file.is_dir(), f"invalid package directory: {file}")
            for name in FILES:
                file = self.package / name
                actual = io.fingerprint(file, writable=False)
                if phase == "removing" and actual is None:
                    continue
                require(actual == self.files[name] and identity(file) == data["resources"][name],
                        f"missing, replaced or modified resource: {file}")
        else:
            require(phase != "active", f"missing package: {self.package}")
        if os.path.lexists(self.alias):
            require(self.alias.is_symlink() and os.readlink(self.alias) == LINK and self.package.is_dir()
                    and identity(self.alias) == data["alias_identity"],
                    f"conflicting client entry: {self.alias}")
        else:
            require(phase != "active", f"missing client entry: {self.alias}")
        return data

    def record(self, data, phase):
        data["phase"] = phase
        io.atomic_write(self.receipt, json.dumps(data, sort_keys=True) + "\n", self.token, mode=0o600)
        self.token = io.fingerprint(self.receipt, writable=False)

    def apply(self, data):
        if data and data["phase"] == "active":
            return "unchanged"
        require(not data or data["phase"] == "installing", "finish interrupted remove first")
        # Journal identities before exposing either entry. A retry can finish
        # an interrupted install without adopting a matching third-party copy.
        io.guard_write(self.receipt)
        with tempfile.TemporaryDirectory(prefix=".aiwb-", dir=self.root) as tmp:
            if not self.package.exists():
                stage = Path(tmp) / SKILL
                for name in FILES:
                    file = stage / name
                    file.parent.mkdir(parents=True, exist_ok=True)
                    file.write_bytes((HERE / "skill" / name).read_bytes())
                    require(io.fingerprint(file) == self.files[name], f"staged resource differs: {name}")
                created = data["created"] if data else {}
                for rel in PARENTS:
                    path = self.root / rel
                    io.guard(path)
                    if not path.exists():
                        path.mkdir()
                        created[str(rel)] = identity(path)
                data = dict(installation=self.expected, identity=identity(stage), created=created,
                            resources={name: identity(stage / name) for name in FILES}, alias_identity=None)
                self.record(data, "installing")
                io.guard_write(self.package, directory=True)
                require(not os.path.lexists(self.package), "package appeared during install")
                stage.rename(self.package)
            if data["alias_identity"] is None or not os.path.lexists(self.alias):
                io.guard(self.alias.parent)
                link = Path(tmp) / "alias"
                link.symlink_to(LINK)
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
            self.alias.unlink()
        if self.package.exists():
            for name in FILES:
                file = self.package / name
                if file.exists():
                    require(io.fingerprint(file) == self.files[name] and identity(file) == data["resources"][name],
                            f"resource changed: {file}")
                    file.unlink()
            for folder in ("assets", "agents"):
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

    def run(self, action, preview):
        data = self.inspect()
        state = data["phase"] if data else "missing"
        if action != "remove":
            home = Path.home()
            for base in (home / ".agents", Path(os.environ.get("CODEX_HOME") or home / ".codex"),
                         Path(os.environ.get("CLAUDE_CONFIG_DIR") or home / ".claude"), self.root / ".codex"):
                other = base / "skills" / SKILL
                require(not os.path.lexists(other), f"conflicting same-name Skill: {other}")
        if action == "plan":
            return state
        if action == "check":
            require(state == "active", f"{state}: {self.package}")
            return "verified"
        if action == "remove":
            require(data, "no installation owned by aiwb-tools")
            return "would remove" if preview else self.remove(data)
        return self.apply(data)


def main(argv=None):
    parser = argparse.ArgumentParser(prog=NAME, description=__doc__)
    parser.add_argument("--version", action="version", version=f"{NAME} {version(NAME)}")
    skills = parser.add_subparsers(required=True).add_parser("skills")
    actions = skills.add_subparsers(dest="action", required=True)
    actions.add_parser("list")
    for verb in ("plan", "apply", "check", "remove"):
        sub = actions.add_parser(verb)
        sub.add_argument("--only", choices=[SKILL], required=True)
        sub.add_argument("--project", default=".", help="exact target Git root (default: current directory)")
        if verb == "remove":
            sub.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    try:
        source = resources()
        print(f"{SKILL} source={source['source']} revision={source['revision']} version={source['version']}")
        if args.action == "list":
            return 0
        root = project(args.project)
        install = Installation(root, source)
        preview = args.action == "plan" or getattr(args, "dry_run", False)
        if preview:
            print(f"project={root}\nreceipt={install.receipt}")
            for name in FILES:
                print(f"{install.package / name} sha256={source['files'][name]}")
            print(f"{install.alias} -> {LINK}")
        fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX if args.action in ("apply", "remove") and not preview else fcntl.LOCK_SH)
            result = install.run(args.action, preview)
        finally:
            os.close(fd)
        print(f"{'PREVIEW' if preview else 'PASS'} {SKILL} scope=project {result}")
        return 0
    except (ValueError, RuntimeError, KeyError, TypeError, OSError, subprocess.SubprocessError) as exc:
        print(f"BLOCKED: {exc}", file=sys.stderr)
        return 1
