"""Preview and verify project Skill packages from a fixed AIWB Git revision."""

import json
import os
from pathlib import Path
import re
import runpy
import stat
import subprocess

from context_io import checkout_environment


COMMIT = re.compile(r"[0-9a-f]{40}")
NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
SLOT = Path(".agents/skills")


def git(root, *args):
    env = dict(checkout_environment(), GIT_NO_LAZY_FETCH="1", GIT_OPTIONAL_LOCKS="0")
    result = subprocess.run(
        ["git", "--no-replace-objects", "-C", str(root), *args], capture_output=True, env=env, timeout=20,
    )
    if result.returncode:
        raise ValueError(f"Git cannot read {' '.join(args)} from {root}")
    return result.stdout


def relative_path(path):
    if not isinstance(path, str) or any(part in ("", ".", "..") for part in path.split("/")):
        raise ValueError(f"invalid package path {path!r}")
    return path


def package_name(name):
    if not isinstance(name, str) or not NAME.fullmatch(name):
        raise ValueError(f"invalid package name {name!r}")
    return name


class PinnedSource:
    def __init__(self, root, revision):
        self.root = root
        self.revision = revision
        if not COMMIT.fullmatch(revision) or git(root, "cat-file", "-t", revision).strip() != b"commit":
            raise ValueError(f"expected a full AIWB commit SHA, got {revision!r}")

    def read(self, path):
        path = relative_path(path)
        # Require a regular versioned file. A Git symlink is also a blob.
        row = git(self.root, "ls-tree", self.revision, "--", ":(literal)" + path)
        if not row.startswith((b"100644 blob ", b"100755 blob ")):
            raise ValueError(f"missing or non-regular source resource {path} at {self.revision}")
        return git(self.root, "cat-file", "blob", f"{self.revision}:{path}")


def active_package(source, component, record, selected, root, render, frontmatter):
    name = package_name(component["name"])
    origin = component.get("source")
    if (not origin or not origin.startswith("repo:") or component.get("revision") != "in-repo"
            or (record and (record.get("source"), record.get("revision")) != (origin, "in-repo"))):
        raise ValueError(f"{name}: expected a first-party component at the AIWB commit with a consistent source record")
    mapping = component.get("clients", {}).get("shared")
    if mapping is None:
        raise ValueError(f"{name}: Profile has no shared package mapping for .agents/skills")
    files = dict(mapping.get("files", {}))
    if "SKILL.md" in files:
        raise ValueError(f"{name}: duplicate SKILL.md mapping")
    files["SKILL.md"] = component["body"]
    for destination in files:
        if any(parent.as_posix() in files for parent in Path(relative_path(destination)).parents):
            raise ValueError(f"{name}: package mappings share a file and parent path: {destination}")
    contents = {target: source.read(path) for target, path in files.items()}
    header = mapping.get("frontmatter")
    contents["SKILL.md"] = render(
        source.read(header).decode("utf-8") if header else None,
        contents["SKILL.md"].decode("utf-8"),
    ).encode("utf-8")
    data, error = frontmatter(contents["SKILL.md"].decode("utf-8"))
    if error or not data.get("description") or data.get("name", "").strip("'\"") != name:
        raise ValueError(f"{name}: invalid or mismatched SKILL.md frontmatter")
    for required in record.get("required_resources", []):
        if required not in files and required not in files.values():
            raise ValueError(f"{name}: required resource is absent from the package mapping: {required}")
    entry = root / SLOT / name
    return {
        "name": name, "role": "selected" if component["id"] in selected else "install-with",
        "target": str(entry), "source": origin, "revision": source.revision,
        "license": record.get("license") or "LICENSE",
        "files": files,
        **({"frontmatter": header} if header else {}),
    }, contents


def dependency_pin(name, records):
    # Some individual pins are recorded inside an upstream collection.
    record = records.get(name)
    if record is None:
        matches = [dict(parent, **parent["dependency_digests"][name])
                   for parent in records.values() if name in parent.get("dependency_digests", {})]
        if len(matches) != 1:
            raise ValueError(f"{name}: missing or ambiguous dependency source pin")
        record = matches[0]
    keys = ("source", "revision", "source_path", "tree_digest", "license")
    pin = {key: record.get(key) for key in keys}
    if (not isinstance(pin["revision"], str) or not COMMIT.fullmatch(pin["revision"])
            or not isinstance(pin["tree_digest"], str) or not COMMIT.fullmatch(pin["tree_digest"])
            or not pin["source"] or not pin["source_path"]):
        raise ValueError(f"{name}: dependency needs a fixed source, commit, path and tree")
    relative_path(pin["source_path"])
    return pin


def _reference_text(text):
    """Exclude only complete md/markdown examples. Never rewrite the package."""
    lines = text.splitlines(keepends=True)
    fence = None
    for i, line in enumerate(lines):
        raw = line.rstrip("\r\n")
        if fence:
            if re.fullmatch(r" {0,3}" + fence + fence[0] + r"*[ \t]*", raw):
                if example:
                    lines[start:i + 1] = ["\n"] * (i + 1 - start)
                fence = None
        elif match := re.fullmatch(r" {0,3}(`{3,}|~{3,})(.*)", raw):
            marker, info = match.groups()
            if marker[0] == "`" and "`" in info:
                continue
            fence, start = marker, i
            example = info.strip() in ("md", "markdown")
    if fence and example:
        raise ValueError("unclosed Markdown example")
    return "".join(lines)


def validate_references(packages):
    files = {f"{name}/{relative}": content
             for name, mapped in packages.items() for relative, content in mapped.items()}
    for path, content in files.items():
        if not path.endswith(".md"):
            continue
        # The mapped documents use inline Markdown links for package resources.
        for link in re.findall(r"\]\(([^)#\s]+)(?:#[^)]*)?\)", _reference_text(content.decode("utf-8"))):
            if re.match(r"[a-zA-Z][a-zA-Z0-9+.-]*:", link):
                continue
            destination = os.path.normpath(os.path.join(os.path.dirname(path), link))
            if destination not in files:
                raise ValueError(f"{path}: linked resource {link} is absent from the package mapping ({destination})")


def package_directory(target, resolve, *, global_entry=False):
    if not os.path.lexists(target):
        return None
    try:
        path = target.resolve(strict=True) if global_entry else resolve(target)
    except FileNotFoundError as error:
        raise ValueError(f"{target}: dangling package entry") from error
    if path is None or not path.is_dir():
        raise ValueError(f"{target}: project package entry points to a global or non-directory target")
    return path


def check_package(target, resolved, expected):
    for relative, content in expected.items():
        file = resolved / relative
        if any(parent.is_symlink() for parent in [file, *file.parents]
               if parent != resolved and resolved in parent.parents):
            raise ValueError(f"{target / relative}: linked package resource")
        if not file.is_file() or file.read_bytes() != content:
            raise ValueError(f"{target / relative}: missing or differs from pinned package; existing entry kept")
    for file in sorted(resolved.rglob("*")):
        mode = file.lstat().st_mode
        if not stat.S_ISDIR(mode) and file.relative_to(resolved).as_posix() not in expected:
            raise ValueError(f"{target / file.relative_to(resolved)}: additional resource in existing package")


def check_global_duplicates(target, resolved, *, shared_bootstrap=False):
    roots = [Path.home() / ".agents/skills",
             Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").expanduser() / "skills"]
    for base in roots:
        if shared_bootstrap and base == Path.home() / SLOT:
            continue
        other = base / target.name
        if os.path.lexists(other) and (not other.is_symlink() or other.resolve() != resolved):
            raise ValueError(f"{target}: same-name Skill also present at {other}; resolve ownership first")


def inspect_entry(entry, verifier, record, expected=None):
    target = Path(entry["target"])
    bootstrap = record.get("global_bootstrap") is True
    if bootstrap:
        target, entry["scope"] = verifier["bootstrap_entry"](target)
        entry["target"] = str(target)
    else:
        verifier["check_parents"](target)
    resolved = package_directory(target, verifier["project_package"], global_entry=entry.get("scope") == "global")
    if expected is not None:
        check_global_duplicates(target, resolved, shared_bootstrap=bootstrap)
    if resolved is None:
        entry["state"] = "missing"
        return
    if expected is not None:
        check_package(target, resolved, expected)
    else:
        actual = verifier["tree_id"](resolved).hex()
        previous = record.get("project_pin", {})
        if entry.get("scope") == "project" and actual == previous.get("tree_digest"):
            name = entry["name"]
            entry.update(dependency_pin(name, {name: dict(record, revision=previous["revision"],
                                                          tree_digest=actual)}))
        if actual != entry["tree_digest"]:
            raise ValueError(f"{target}: passive dependency differs from the pinned Git tree")
    entry["state"] = "matches"
    entry["resolved"] = str(resolved)


def run(args, source_root, select, render, frontmatter):
    report = {"status": "BLOCKED", "writes": False, "packages": [], "dependencies": [],
              "client_discovery": "not_checked", "skill_execution": "not_checked"}
    try:
        root = Path(args.project).expanduser().resolve(strict=True)
        top = git(root, "rev-parse", "--show-toplevel").decode().strip()
        if root != Path(top).resolve() or root == Path.home().resolve():
            raise ValueError(f"expected the exact target Git checkout root: {root}")
        report["project"] = str(root)
        source = PinnedSource(source_root, args.revision)
        profile = json.loads(source.read(f"tools/environment/profiles/{package_name(args.profile)}.json"))
        records = {record["name"]: record for record in json.loads(
            source.read("skills/sources.lock.json"))["skills"]}
        known_ids = [component["id"] for component in profile["components"]]
        if len(known_ids) != len(set(known_ids)):
            raise ValueError(f"{args.profile}: duplicate component IDs")
        components = select(profile, args.only)
        names = set()
        dependencies = set()
        expected = {}
        for component in components:
            if component["type"] != "skill":
                raise ValueError(f'{component["id"]}: project package selection supports Skill components only')
            name = component["name"]
            if name in names:
                raise ValueError(f"{name}: multiple components claim the same project package")
            names.add(name)
            package, expected[name] = active_package(
                source, component, records.get(name, {}), args.only, root, render, frontmatter)
            report["packages"].append(package)
            dependencies.update(component.get("depends_on", []))
            dependencies.update(records.get(name, {}).get("depends_on", []))
        for name in sorted(dependencies - names):
            package_name(name)
            report["dependencies"].append({"name": name, "role": "reference-only",
                                           "target": str(root / SLOT / name),
                                           **dependency_pin(name, records)})
        validate_references(expected)
        verifier = runpy.run_path(str(Path(source_root) / "skills/setup-aiwb/scripts/verify_matt_baseline.py"))
        failures = []
        for entry in report["packages"] + report["dependencies"]:
            try:
                name = entry["name"]
                inspect_entry(entry, verifier, records.get(name, {}), expected.get(name))
            except (OSError, ValueError, RuntimeError) as error:
                entry["state"] = "conflict"
                entry["error"] = str(error)
                failures.append(str(error))
            if entry["state"] == "missing" and args.verb == "check":
                failures.append(f'{entry["target"]}: missing project package')
        if failures:
            report["errors"] = failures
        else:
            report["status"] = "PREVIEW" if args.verb == "plan" else "VERIFIED"
    except (OSError, KeyError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        report["error"] = str(error)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 1 if report["status"] == "BLOCKED" else 0
