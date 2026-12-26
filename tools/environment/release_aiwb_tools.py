"""Build and exercise aiwb-tools without upload credentials. Only Actions can publish."""
import argparse
from email.parser import BytesParser
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
from zipfile import ZipFile

from build_setup_aiwb import build_wheel, finalize_wheel
from env import parse_frontmatter_text, render_skill, selected_components
from aiwb_catalog import LEGACY, validate
from setup_aiwb.cli import fetch_baseline
from project_skill_packages import PinnedSource, active_package, dependency_pin, validate_references
from release_setup_aiwb import (HERE, ROOT, check_ref, filename, output, published, report,
                                require, sha, snapshot)

NAME = "aiwb-tools"
MODULE = "aiwb_tools"
SKILL = "test-design"
PREVIOUS_SHA = "9b7f7e23157f0fac66f73b083b668d4f5976a309148ad3adba07e9090ab561d2"
ROOTS = [SKILL, "deliver-spec"]
VERIFIER = "skills/setup-aiwb/scripts/verify_matt_baseline.py"
CODE = {"__init__.py": "aiwb_tools/cli.py", "_io.py": "context_io.py", "catalog.py": "aiwb_catalog.py"}


def pinned_files(root, revision):
    source = PinnedSource(root, revision)
    profile = json.loads(source.read("tools/environment/profiles/home-mac.json"))
    records = {item["name"]: item for item in json.loads(source.read("skills/sources.lock.json"))["skills"]}
    number = package_version()
    packages, files, pins = {}, {}, {}
    components = profile["components"]
    require(len({c["id"] for c in components}) == len(components), "ambiguous component mapping")
    for component in selected_components(profile, ROOTS):
        name = component["name"]
        require(component["type"] == "skill" and component["id"] == name and name not in packages,
                f"invalid Skill mapping: {name}")
        record = records.get(name, {})
        entry, resources = active_package(source, component, record, ROOTS, root,
                                          render_skill, parse_frontmatter_text)
        dependencies = sorted(set(component.get("depends_on", [])) | set(record.get("depends_on", [])))
        for ref in dependencies:
            pins[ref] = dependency_pin(ref, records)
        packages[name] = dict(name=name, version=number, source=entry["source"], revision=revision,
                              files={n: sha(data) for n, data in resources.items()},
                              mapping=entry["files"], license=entry["license"], depends_on=dependencies,
                              install_with=component.get("install_with", []))
        files[name] = resources
    validate_references(files)
    manifest = dict(version=number, revision=revision, packages=packages, references=pins)
    payload = {f"skills/{name}/{path}": data for name, resources in files.items()
               for path, data in resources.items()}
    validate(manifest, number, payload.__getitem__)
    payload["source.json"] = (json.dumps(manifest, sort_keys=True) + "\n").encode()
    payload["_tree.py"] = source.read(VERIFIER)
    payload.update({dest: (HERE / src).read_bytes() for dest, src in CODE.items()})
    return payload


def package_version():
    import tomllib
    return tomllib.loads((HERE / MODULE / "pyproject.toml").read_text())["project"]["version"]


def stage(root, revision, dest):
    for path, data in pinned_files(root, revision).items():
        target = dest / "src" / MODULE / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    (dest / "LICENSE").write_bytes(PinnedSource(root, revision).read("LICENSE"))
    shutil.copyfile(HERE / MODULE / "pyproject.toml", dest / "pyproject.toml")


def inspect_wheel(wheel, number, revision=None):
    require(wheel.name == filename(number, NAME), "unexpected wheel filename")
    with tempfile.TemporaryDirectory() as tmp:
        verified = Path(tmp) / wheel.name
        finalize_wheel(wheel, verified)
        require(verified.read_bytes() == wheel.read_bytes(), "invalid wheel RECORD")
    with ZipFile(wheel) as z:
        info = f"{MODULE}-{number}.dist-info/"
        expected = {info + name for name in ("METADATA", "WHEEL", "entry_points.txt", "RECORD", "licenses/LICENSE")}
        meta = BytesParser().parsebytes(z.read(info + "METADATA"))
        require(meta["Name"] == NAME and meta["Version"] == number and not meta.get_all("Requires-Dist"),
                "wrong distribution metadata")
        source = json.loads(z.read(MODULE + "/source.json"))
        if number == LEGACY["version"]:
            require(sha(wheel.read_bytes()) == PREVIOUS_SHA and source == LEGACY, "unknown legacy wheel")
            expected.update(MODULE + "/" + n for n in ("__init__.py", "_io.py", "source.json"))
            expected.update(MODULE + "/skill/" + n for n in source["files"])
        else:
            validate(source, number, lambda path: z.read(MODULE + "/" + path))
            expected.update(MODULE + "/" + n for n in (*CODE, "_tree.py", "source.json"))
            expected.update(f"{MODULE}/skills/{name}/{n}" for name, pkg in source["packages"].items()
                            for n in pkg["files"])
        require(len(set(z.namelist())) == len(z.namelist()) and
                {f.filename for f in z.infolist() if not f.is_dir()} == expected, "unexpected wheel contents")
        require(z.read(info + "licenses/LICENSE").strip(), "missing license")
        if revision:
            require(source["revision"] == revision and all(z.read(MODULE + "/" + n) == data
                    for n, data in pinned_files(ROOT, revision).items())
                    and z.read(info + "licenses/LICENSE") == PinnedSource(ROOT, revision).read("LICENSE"),
                    "wheel differs from candidate")
        return source


def smoke(number, source, wheel=None):
    with tempfile.TemporaryDirectory() as temp:
        fixtures = Path(temp)
        if number != LEGACY["version"]:
            previous = fixtures / filename(LEGACY["version"], NAME)
            payload = published(LEGACY["version"], PREVIOUS_SHA, name=NAME)
            require(payload is not None, "0.1.0 unavailable on PyPI")
            previous.write_bytes(payload)
            inspect_wheel(previous, LEGACY["version"])
            # Only the release harness prepares the passive dependency. The CLI
            # never fetches it, nor is the upstream package included in the wheel.
            name, = source["references"]
            pin = source["references"][name]
            require(pin["source"] == "https://github.com/mattpocock/skills", "unexpected reference origin")
            verifier = runpy.run_path(str(ROOT / VERIFIER))
            verifier["SOURCE"] = dict(repository=pin["source"], commit=pin["revision"],
                                      path=pin["source_path"], tree=pin["tree_digest"])
            fetch_baseline(fixtures / name, verifier)
        exercise(number, source, fixtures, wheel)


def exercise(number, source, fixtures, wheel):
    for persistent in (False, True):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp).resolve()
            home, project, cache = base / "home", base / "project", base / "cache"
            home.mkdir()
            project.mkdir()
            env = dict(PATH=os.environ["PATH"], HOME=str(home), TMPDIR=str(base),
                       UV_NO_CONFIG="1", UV_PYTHON_DOWNLOADS="never", UV_CACHE_DIR=str(cache),
                       UV_TOOL_DIR=str(base / "tools"), UV_TOOL_BIN_DIR=str(base / "bin"),
                       GIT_CONFIG_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0")
            if wheel:
                env.update(UV_OFFLINE="1", UV_NO_INDEX="1")
            else:
                env["UV_DEFAULT_INDEX"] = "https://pypi.org/simple"

            def run(cmd, expected=0):
                result = subprocess.run(cmd, cwd=project, env=env, text=True, capture_output=True, timeout=120)
                require(result.returncode == expected, f"{cmd[0]} {cmd[-1]} exit {result.returncode}: "
                        + result.stderr[-500:])
                return result.stdout + result.stderr

            run(["git", "init", "-q"])
            (project / "README.md").write_text("unrelated\n")
            initial = snapshot(project)
            if persistent:
                run(["uv", "tool", "install", str(wheel) if wheel else f"{NAME}=={number}"])
                command = [str(base / "bin" / NAME)]
            else:
                command = ["uvx", "--from", str(wheel), NAME] if wheel else ["uvx", f"{NAME}@{number}"]

            def skill(action, *args, expected=0):
                return run([*command, "skills", action, "--only", SKILL, *args], expected)

            require(f"{NAME} {number}" in run([*command, "--version"]), "version mismatch")
            require(SKILL in run([*command, "skills", "list"]), "missing Skill")
            require(source["revision"] in skill("plan") and "missing" in skill("check", expected=1),
                    "missing installation did not fail check")
            require(snapshot(project) == initial and not (home / ".local/share/aiwb-tools").exists(),
                    "preview modified project or created a receipt")
            skill("apply")
            installed = snapshot(project)
            if not persistent:
                shutil.rmtree(cache)
            shared = project / ".agents/skills" / SKILL
            alias = project / ".claude/skills" / SKILL
            require(alias.resolve(strict=True) == shared and not shared.is_symlink(), "invalid activation")
            for name, digest in source.get("packages", {SKILL: source})[SKILL]["files"].items():
                require(sha((shared / name).read_bytes()) == digest, "installed file mismatch")
            require("PASS" in skill("check") and "unchanged" in skill("apply"), "idempotence failed")
            require("PREVIEW" in skill("remove", "--dry-run") and snapshot(project) == installed,
                    "repeated install or removal preview changed project")
            skill("remove")
            require(snapshot(project) == initial, "remove did not restore project")
            report("PASS " + ("uv tool install" if persistent else "uvx") +
                   " list, plan, apply, check, repeat, remove")
            if number == LEGACY["version"]:
                continue

            passive, = source["references"]
            target = project / ".agents/skills" / passive
            companion = ["--only", "deliver-spec"]
            require("reference-only" in skill("apply", *companion, expected=1) and snapshot(project) == initial,
                    "missing reference did not block entire install")
            shutil.copytree(fixtures / passive, target)
            prepared = snapshot(project)
            skill("plan", *companion)
            skill("apply", *companion)
            skill("check", *companion)
            run([*command, "skills", "remove", *companion, "--dry-run"])
            run([*command, "skills", "remove", *companion])
            skill("check")
            skill("remove")
            require(snapshot(project) == prepared, "removal changed passive reference or project")

            previous = fixtures / filename(LEGACY["version"], NAME)
            old = ["uvx", "--from", str(previous), NAME, "skills"]
            selection = ["--only", SKILL]
            run([*old, "apply", *selection])
            for action in ("update", "rollback"):
                before = snapshot(project)
                skill(action, "--dry-run")
                require(snapshot(project) == before, f"{action} preview changed files")
                skill(action)
                if action == "update":
                    skill("check")
                    if cache.exists():
                        shutil.rmtree(cache)
                else:
                    run([*old, "check", *selection])
            skill("update")
            skill("check")
            skill("rollback")
            run([*old, "remove", *selection])
            require(snapshot(project) == prepared, "rollback + old CLI remove did not restore project")
            report("PASS " + ("uv tool install" if persistent else "uvx") +
                   " multi-Skill, reference-only, 0.1.0 update, rollback twice, old CLI check/remove")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="mode", required=True)
    build = commands.add_parser("candidate")
    build.add_argument("--revision", required=True)
    build.add_argument("--out-dir", type=Path, required=True)
    build.add_argument("--tag", help="validate an existing release event (never creates a tag)")
    for mode in ("gate", "verify"):
        sub = commands.add_parser(mode)
        sub.add_argument("--version", required=True)
        sub.add_argument("--sha256", required=True)
    args = parser.parse_args()
    if args.mode == "candidate":
        number = package_version()
        tag = NAME + "-v" + number
        check_ref(tag if args.tag is None else args.tag, args.revision, number, prefix=NAME + "-v")
        report(f"tag={args.tag or 'local'} commit={args.revision}")
        out = args.out_dir.resolve()
        require(not out.exists() or not any(out.iterdir()), "use an empty output directory")
        wheel = build_wheel(stage, args.revision, out)
        source = inspect_wheel(wheel, number, args.revision)
        digest = sha(wheel.read_bytes())
        output(version=number, digest=digest)
        smoke(number, source, wheel)
        require(sha(wheel.read_bytes()) == digest, "candidate changed during acceptance")
        report(str(wheel))
        if args.tag is None:
            return report("PASS local candidate only (no tag or upload)")
    else:
        number = args.version
        payload = published(number, args.sha256, attempts=1 if args.mode == "gate" else 8, name=NAME)
        if args.mode == "gate":
            return output(upload="true" if payload is None else "false")
        with tempfile.TemporaryDirectory() as tmp:
            wheel = Path(tmp) / filename(number, NAME)
            wheel.write_bytes(payload)
            source = inspect_wheel(wheel, number)
        report(f"source={source['revision']} SHA-256 {args.sha256}")
        smoke(number, source)
    report(f"[PyPI {number}](https://pypi.org/project/{NAME}/{number}/)")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        report(f"FAILED {type(exc).__name__}: {exc}")
        sys.exit(1)
