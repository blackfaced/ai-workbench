"""Build and exercise aiwb-tools without upload credentials. Only Actions can publish."""
import argparse
from email.parser import BytesParser
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from zipfile import ZipFile

from build_setup_aiwb import build_wheel, finalize_wheel
from env import parse_frontmatter_text, render_skill
from project_skill_packages import PinnedSource, active_package, validate_references
from release_setup_aiwb import (HERE, ROOT, check_ref, filename, output, published, report,
                                require, sha, snapshot)

NAME = "aiwb-tools"
MODULE = "aiwb_tools"
SKILL = "test-design"
MAPPING = {"SKILL.md": "skills/test-design/SKILL.md",
           "agents/openai.yaml": "skills/test-design/clients/openai.yaml",
           "assets/design-template.md": "skills/test-design/assets/design-template.md"}


def pinned_files(root, revision):
    source = PinnedSource(root, revision)
    # Read the existing mapping at build time. Ship neither Profiles nor the raw catalog.
    profile = json.loads(source.read("tools/environment/profiles/home-mac.json"))
    component, = [c for c in profile["components"] if c["id"] == SKILL]
    record, = [c for c in json.loads(source.read("skills/sources.lock.json"))["skills"]
               if c["name"] == SKILL]
    entry, files = active_package(source, component, record, [SKILL], root,
                                  render_skill, parse_frontmatter_text)
    require(entry["name"] == SKILL and entry["files"] == MAPPING and not entry.get("frontmatter")
            and not component.get("install_with") and not component.get("depends_on")
            and not record.get("depends_on"), "review changed Skill mapping or dependencies")
    validate_references({SKILL: files})
    return files


def package_version():
    import tomllib
    return tomllib.loads((HERE / MODULE / "pyproject.toml").read_text())["project"]["version"]


def stage(root, revision, dest):
    files = pinned_files(root, revision)
    package = dest / "src" / MODULE
    for path, data in files.items():
        target = package / "skill" / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    manifest = dict(name=SKILL, version=package_version(), source="repo:skills/" + SKILL,
                    revision=revision, files={name: sha(data) for name, data in files.items()})
    (package / "source.json").write_text(json.dumps(manifest, sort_keys=True) + "\n")
    (dest / "LICENSE").write_bytes(PinnedSource(root, revision).read("LICENSE"))
    shutil.copyfile(HERE / MODULE / "pyproject.toml", dest / "pyproject.toml")
    shutil.copyfile(HERE / MODULE / "cli.py", package / "__init__.py")
    shutil.copyfile(HERE / "context_io.py", package / "_io.py")


def inspect_wheel(wheel, number, revision=None):
    require(wheel.name == filename(number, NAME), "unexpected wheel filename")
    with tempfile.TemporaryDirectory() as tmp:
        verified = Path(tmp) / wheel.name
        finalize_wheel(wheel, verified)
        require(verified.read_bytes() == wheel.read_bytes(), "invalid wheel RECORD")
    with ZipFile(wheel) as z:
        info = f"{MODULE}-{number}.dist-info/"
        expected = {info + name for name in ("METADATA", "WHEEL", "entry_points.txt", "RECORD", "licenses/LICENSE")}
        expected.update(MODULE + "/" + name for name in ("__init__.py", "_io.py", "source.json"))
        expected.update(MODULE + "/skill/" + name for name in MAPPING)
        require(len(set(z.namelist())) == len(z.namelist()) and
                {f.filename for f in z.infolist() if not f.is_dir()} == expected, "unexpected wheel contents")
        meta = BytesParser().parsebytes(z.read(info + "METADATA"))
        require(meta["Name"] == NAME and meta["Version"] == number and not meta.get_all("Requires-Dist"),
                "wrong distribution metadata")
        source = json.loads(z.read(MODULE + "/source.json"))
        files = {name: z.read(MODULE + "/skill/" + name) for name in MAPPING}
        require(source["version"] == number and source["name"] == SKILL
                and source["source"] == "repo:skills/" + SKILL and re.fullmatch("[0-9a-f]{40}", source["revision"])
                and source["files"] == {n: sha(b) for n, b in files.items()}, "wrong resource manifest")
        require(z.read(info + "licenses/LICENSE").strip(), "missing license")
        if revision:
            require(source["revision"] == revision and files == pinned_files(ROOT, revision)
                    and z.read(info + "licenses/LICENSE") == PinnedSource(ROOT, revision).read("LICENSE")
                    and z.read(MODULE + "/__init__.py") == (HERE / MODULE / "cli.py").read_bytes()
                    and z.read(MODULE + "/_io.py") == (HERE / "context_io.py").read_bytes(),
                    "wheel differs from candidate")
        return source


def smoke(number, source, wheel=None):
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
            for name, digest in source["files"].items():
                require(sha((shared / name).read_bytes()) == digest, "installed file mismatch")
            require("PASS" in skill("check") and "unchanged" in skill("apply"), "idempotence failed")
            require("PREVIEW" in skill("remove", "--dry-run") and snapshot(project) == installed,
                    "repeated install or removal preview changed project")
            skill("remove")
            require(snapshot(project) == initial, "remove did not restore project")
            report("PASS " + ("uv tool install" if persistent else "uvx") +
                   " list, plan, apply, check, repeat, remove")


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
