"""Build and exercise aiwb-tools without upload credentials. Only Actions can publish."""
import argparse
from email.parser import BytesParser
from functools import partial
import json
import os
import re
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
from zipfile import ZipFile

from build_setup_aiwb import build_wheel, finalize_wheel
from env import parse_frontmatter_text, render_skill, selected_components
from install_project_context import FILES as CONTEXT_FILES
from aiwb_catalog import ENVIRONMENT_FILES, LEGACY, RELEASES, historical_skills, skill_selection, validate
from aiwb_pypi import NAME, PyPIVerification
from setup_aiwb.cli import fetch_baseline
from project_skill_packages import PinnedSource, active_package, dependency_pin, validate_references
from release_setup_aiwb import (HERE, ROOT, check_description, check_ref, filename, output, published, report,
                                require, sha, snapshot, version_tuple)

MODULE = "aiwb_tools"
SKILL = "test-design"

LESSON_SKILLS = ("reflect-bug", "review-lessons")
ROOTS = [SKILL, "deliver-spec", *LESSON_SKILLS]
VERIFIER = "skills/setup-aiwb/scripts/verify_matt_baseline.py"
BASE_CODE = {"__init__.py": "aiwb_tools/cli.py", "_io.py": "context_io.py", "catalog.py": "aiwb_catalog.py"}

CODE = {**BASE_CODE, "changes.py": "aiwb_tools/changes.py", "aiwb_skill_history.json": "aiwb_skill_history.json"}


def pinned_files(root, revision, *, local=False):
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
    for group, names in (("context", CONTEXT_FILES), ("environment", ENVIRONMENT_FILES)):
        mapping = {name: "tools/environment/" + name for name in names}
        files = {}
        dirty = False
        for name, path in mapping.items():
            # Only untagged rehearsals can use new or edited local modules.
            if local:
                file = HERE / name
                require(file.is_file() and not file.is_symlink(), f"invalid local {group} file: {name}")
                data = file.read_bytes()
                try:
                    dirty |= source.read(path) != data
                except ValueError:
                    dirty = True
            else:
                data = source.read(path)
            files[name] = sha(data)
            payload[group + "/" + name] = data
        manifest[group] = dict(files=files, mapping=mapping, license="Apache-2.0", dirty=dirty)
    validate(manifest, number, payload.__getitem__)
    payload["source.json"] = (json.dumps(manifest, sort_keys=True) + "\n").encode()
    payload["_tree.py"] = source.read(VERIFIER)
    for dest, src in CODE.items():
        payload[dest] = (HERE / src).read_bytes() if local else source.read("tools/environment/" + src)
    return payload


def package_version():
    import tomllib
    return tomllib.loads((HERE / MODULE / "pyproject.toml").read_text())["project"]["version"]


def stage(root, revision, dest, *, local=False):
    for path, data in pinned_files(root, revision, local=local).items():
        target = dest / "src" / MODULE / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    source = PinnedSource(root, revision)
    (dest / "LICENSE").write_bytes(source.read("LICENSE"))
    for name in ("pyproject.toml", "README.md"):
        data = (HERE / MODULE / name).read_bytes()
        if not local:
            require(data == source.read(f"tools/environment/{MODULE}/{name}"),
                    f"{name} differs from revision")
        (dest / name).write_bytes(data)


def history_before(number):
    """Never use the target or a later release as a migration source."""
    target = version_tuple(number)
    major, minor, patch = target
    for milestone, previous in (((1, 1, 0), "1.0.2"), ((1, 2, 0), "1.1.0")):
        if target >= milestone:
            require(previous in RELEASES, f"missing previous release: {previous}")
    if patch:
        previous = f"{major}.{minor}.{patch - 1}"
        require(previous in RELEASES, f"missing previous release: {previous}")
    return [pin for pin in RELEASES.values() if version_tuple(pin.version) < target]


def verify_pin(pin, source, wheel_sha):
    manifest_sha = sha((json.dumps(source, sort_keys=True) + "\n").encode())
    require(source["version"] == pin.version and source["revision"] == pin.revision
            and manifest_sha == pin.manifest_sha and wheel_sha == pin.wheel_sha,
            f"{pin.version}: unexpected wheel, revision or source manifest")


def inspect_wheel(wheel, number, revision=None, *, local=False):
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
        if number in RELEASES:
            verify_pin(RELEASES[number], source, sha(wheel.read_bytes()))
        if number == LEGACY["version"]:
            require(source == LEGACY, "unknown legacy wheel")
            expected.update(MODULE + "/" + n for n in ("__init__.py", "_io.py", "source.json"))
            expected.update(MODULE + "/skill/" + n for n in source["files"])
        else:
            validate(source, number, lambda path: z.read(MODULE + "/" + path))
            if number != "0.2.0":
                require(local or not source["context"]["dirty"], "dirty context in release wheel")
                require(set(source["context"]["files"]) == set(CONTEXT_FILES), "incomplete context payload")
                expected.update(MODULE + "/context/" + n for n in CONTEXT_FILES)
                if version_tuple(number) >= (0, 5, 0):
                    require(local or not source["environment"]["dirty"], "dirty environment in release wheel")
                    expected.update(MODULE + "/environment/" + n for n in ENVIRONMENT_FILES)
            code = CODE if version_tuple(number) >= (1, 1, 0) else BASE_CODE
            expected.update(MODULE + "/" + n for n in (*code, "_tree.py", "source.json"))
            expected.update(f"{MODULE}/skills/{name}/{n}" for name, pkg in source["packages"].items()
                            for n in pkg["files"])
        require(len(set(z.namelist())) == len(z.namelist()) and
                {f.filename for f in z.infolist() if not f.is_dir()} == expected, "unexpected wheel contents")
        require(z.read(info + "licenses/LICENSE").strip(), "missing license")
        if revision:
            check_description(meta, HERE / MODULE / "README.md")
            require(source["revision"] == revision and all(z.read(MODULE + "/" + n) == data
                    for n, data in pinned_files(ROOT, revision, local=local).items())
                    and z.read(info + "licenses/LICENSE") == PinnedSource(ROOT, revision).read("LICENSE"),
                    "wheel differs from candidate")
        return source


def baseline(fixtures, number):
    previous = fixtures / filename(number, NAME)
    payload = published(number, RELEASES[number].wheel_sha, name=NAME)
    require(payload is not None, f"{number} unavailable on PyPI")
    previous.write_bytes(payload)
    return inspect_wheel(previous, number)


def prior_cli(fixtures, number):
    return ["uvx", "--from", str(fixtures / filename(number, NAME)), NAME]


def smoke(number, source, wheel=None, *, verification=None):
    require((wheel is None) == (verification is not None), "choose local wheel or PyPI verification")
    with tempfile.TemporaryDirectory() as temp:
        fixtures = Path(temp)
        scenario = partial(exercise, number, source, fixtures, wheel, verification=verification)
        pins = history_before(number)
        if number != LEGACY["version"]:
            baseline(fixtures, LEGACY["version"])
            # Only the release harness prepares the passive dependency. The CLI
            # never fetches it, nor is the upstream package included in the wheel.
            name, = source["references"]
            pin = source["references"][name]
            require(pin["source"] == "https://github.com/mattpocock/skills", "unexpected reference origin")
            verifier = runpy.run_path(str(ROOT / VERIFIER))
            verifier["SOURCE"] = dict(repository=pin["source"], commit=pin["revision"],
                                      path=pin["source_path"], tree=pin["tree_digest"])
            fetch_baseline(fixtures / name, verifier)
        previous_context = None
        if version_tuple(number) >= (1, 0, 0):
            history = {}
            for pin in pins:
                prior = pin.version
                if prior == LEGACY["version"]:
                    continue  # The singleton uses a file backup instead of a selection.
                old = baseline(fixtures, prior)
                require(historical_skills(prior) == dict(packages=old["packages"], references=old["references"]),
                        f"{prior}: historical Skill manifest mismatch")
                history[prior] = old
            scenario(fresh_context=True)
            for old in history.values():
                if "context" in old:
                    scenario(previous_context=old, history=history)
            return
        if "context" in source:
            baseline(fixtures, "0.2.0")
            if version_tuple(number) >= (0, 5, 0):
                previous_context = baseline(fixtures, "0.4.0")
            elif version_tuple(number) >= (0, 4, 0):
                previous_context = baseline(fixtures, "0.3.0")
            scenario(fresh_context=True)
        scenario(previous_context=previous_context)


def exercise(number, source, fixtures, wheel, *, fresh_context=False, previous_context=None, history=None,
             verification=None):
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

            uvx = ["uvx", f"{NAME}@{number}"]

            def run(cmd, expected=0, *, stdin=None, cwd=project, extra_path=None):
                child = env if extra_path is None else dict(env, PATH=str(extra_path) + os.pathsep + env["PATH"])
                if verification:
                    if cmd[:3] == ["uv", "tool", "install"] and cmd[-1] == f"{NAME}=={number}":
                        return verification.resolve(cmd, cwd=cwd, env=child)
                    if cmd[:2] == uvx and not cache.exists():
                        # Re-resolve after deliberate cache eviction. Never replay a project operation.
                        verification.resolve([*uvx, "--version"], cwd=cwd, env=child)
                result = subprocess.run(cmd, cwd=cwd, env=child, text=True, capture_output=True,
                                        input=stdin, timeout=120)
                require(result.returncode == expected, f"{cmd[0]} {cmd[-1]} exit {result.returncode}: "
                        + result.stderr[-500:])
                return result.stdout + result.stderr

            prior = previous_context["version"] if history else None
            seed = prior_cli(fixtures, prior) if prior else None
            machine = "environment" in source and not fresh_context and (not history or "environment" in previous_context)
            if not machine:
                run(["git", "init", "-q"])
            (project / "README.md").write_text("unrelated\n")
            initial = snapshot(project)
            local = base / wheel.name if wheel else None
            if local:
                shutil.copyfile(wheel, local)
            if persistent:
                run(["uv", "tool", "install", str(local) if wheel else f"{NAME}=={number}"])
                command = [str(base / "bin" / NAME)]
                if verification:
                    require(run([*command, "--version"]).strip() == f"{NAME} {number}", "wrong installed CLI")
            else:
                command = ["uvx", "--from", str(local), NAME] if wheel else uvx
                if verification:
                    verification.resolve([*uvx, "--version"], cwd=project, env=env)

            require(snapshot(project) == initial, "CLI installation modified project")
            if machine:
                environment_smoke(run, command, home, cache, seed, prior)
                require(snapshot(project) == initial, "machine maintenance changed working directory")
                run(["git", "init", "-q"])
                initial = snapshot(project)
                if seed:
                    contract_smoke(run, seed, command, home, prior)
            if fresh_context:
                fresh_install(run, command, project, home, source, local, env)
                continue

            if history and prior != "0.3.0":
                personal = base / "personal"
                personal.mkdir()
                run(["git", "init", "-q"], cwd=personal)
                knowledge_smoke(run, command, personal, home, cache, seed, personal=True)
            if previous_context and prior != "0.3.0":
                knowledge_smoke(run, command, project, home, cache, seed)
                initial = snapshot(project)
                if persistent and "environment" in source and not history:
                    cli_cycle(run, command, project, home, fixtures, local, number, previous_context["version"])
            # Run the all-version Skill matrix once, with the latest predecessor.
            if history and prior != next(reversed(history)):
                recovery(run, command, project, home, source, fixtures, previous_context,
                         cycle=persistent and machine, local=local)
                continue

            def skill(action, *args, expected=0):
                return run([*command, "skills", action, "--only", SKILL, *args], expected)

            require(f"{NAME} {number}" in run([*command, "--version"]).splitlines(), "version mismatch")
            listing = run([*command, "skills", "list"])
            require(SKILL in listing, "missing Skill")
            require(source["revision"] in skill("plan") and "missing" in skill("check", expected=1),
                    "missing installation did not fail check")
            require(snapshot(project) == initial and not (home / ".local/share/aiwb-tools").exists(),
                    "preview modified project or created a receipt")
            if version_tuple(number) >= (1, 2, 0):
                require([line.split()[0] for line in listing.splitlines()] == sorted(source["packages"]),
                        "Skill list differs from the wheel")
                lesson_smoke(run, command, project, source)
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
            if history:
                migration_smoke(run, command, project, home, fixtures, history, source)

            previous = fixtures / filename(LEGACY["version"], NAME)
            old = ["uvx", "--from", str(previous), NAME, "skills"]
            selection = ["--only", SKILL]
            run([*old, "apply", *selection])
            for action in ("update", "rollback"):
                records = home / ".local/share/aiwb-tools"
                before = snapshot(project), snapshot(records)
                skill(action, "--dry-run")
                require((snapshot(project), snapshot(records)) == before, f"{action} preview changed files")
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

            if "context" in source:
                recovery(run, command, project, home, source, fixtures, previous_context,
                         cycle=bool(persistent and history), local=local)


def lesson_smoke(run, command, project, source):
    """Exercise both new roots without any other Skill or passive reference."""
    initial = snapshot(project)
    for name in LESSON_SKILLS:
        package = source["packages"][name]
        require(not package["install_with"] and not package["depends_on"], f"{name} is not independent")
        pick = ["--only", name]
        skills = [*command, "skills"]
        run([*skills, "plan", *pick])
        require(snapshot(project) == initial, "lesson preview wrote project files")
        run([*skills, "apply", *pick])
        run([*skills, "check", *pick])
        require("unchanged" in run([*skills, "apply", *pick]), "repeat changed lesson installation")
        for directory in (".agents/skills", ".claude/skills"):
            require({p.name for p in (project / directory).iterdir()} == {name}, "unexpected Skill entry")
        run([*skills, "remove", *pick])
        require(snapshot(project) == initial, "lesson removal changed project")
    report(f"PASS {Path(command[0]).name} standalone reflect-bug and review-lessons")


def contract_smoke(run, old, command, home, prior):
    """Compare public outcomes across CLI versions."""
    project = home.parent / "unmanaged"
    project.mkdir()
    run(["git", "init", "-q"], cwd=project)
    entry = project / ".agents/skills" / SKILL
    entry.mkdir(parents=True)
    (entry / "SKILL.md").write_text("user-owned\n")
    # context check takes its usual per-path lock, outside managed state.
    managed = (project, home / ".local/share", home / ".local/bin", home / ".local/state/setup-aiwb/knowledge",
               home / ".config", home / ".ai-workbench", home / ".codex", home / ".trae")
    initial = [snapshot(path) for path in managed]
    for cli in (old, command):
        require(NAME in run([*cli, "--version"]), "missing CLI version")
        for group in ("skills", "context", "knowledge", "env"):
            run([*cli, group, "--help"])
            run([*cli, group], 2)
        run([*cli, "context", "check"], 1)
        response = run([*cli, "knowledge", "resolve"], cwd=project)
        require(json.loads(next(line for line in response.splitlines() if line.startswith("{")))["status"]
                == "not_configured", "absent binding changed status")
        run([*cli, "skills", "apply"], 2, cwd=project)
        for verb in ("apply", "check"):
            require("BLOCKED:" in run([*cli, "skills", verb, "--only", SKILL], 1, cwd=project),
                    "unmanaged Skill was not blocked")
        require([snapshot(path) for path in managed] == initial, "check or refusal changed managed data")
    report(f"PASS {Path(command[0]).name} {prior} / candidate help, usage, absent state and ownership conflict")


def migration_smoke(run, command, project, home, fixtures, history, source):
    """Each source CLI must be able to check and remove the recovered installation."""
    prepared = snapshot(project)
    records = home / ".local/share/aiwb-tools/projects"
    single = ["--only", SKILL]
    def expected_tree(catalog, roots):
        expected = dict(prepared)
        for name, package in skill_selection(catalog, roots)["packages"].items():
            for rel, checksum in package["files"].items():
                path = Path(".agents/skills") / name / rel
                expected[str(path)] = ("file", checksum)
                for parent in path.parents:
                    if parent != Path("."):
                        expected[str(parent)] = ("directory",)
            expected[".claude"] = expected[".claude/skills"] = ("directory",)
            expected[".claude/skills/" + name] = ("link", "../../.agents/skills/" + name)
        return expected

    def transition(prior, verb, pick):
        operation = [*command, "skills", verb, *pick]
        roots = pick[1::2]
        old = history[prior]
        start, end = (old, source) if verb == "update" else (source, old)
        before = expected_tree(start, roots)
        require(snapshot(project) == before, "invalid source tree")
        state = snapshot(records)
        preview = run([*operation, "--dry-run"])
        if skill_selection(start, roots) != skill_selection(end, roots):
            match = re.search(r"^plan_id=([a-f0-9]{64})$", preview, re.M)
            require(match and "backup=" in preview, "content change missing plan")
            run(operation, 1)
            operation += ["--accept-plan", match[1]]
        else:
            require("plan_id=" not in preview, "unselected changes require confirmation")
        require(snapshot(records) == state and snapshot(project) == before, "preview/refusal wrote files")
        run(operation)
        require(snapshot(project) == expected_tree(end, roots), "unexpected project or reference changes")

    for prior in history:
        old = [*prior_cli(fixtures, prior), "skills"]
        for pick in (single, [*single, "--only", "deliver-spec"]):
            run([*old, "apply", *pick])
            run([*old, "check", *pick])
            before, original = snapshot(project), snapshot(records)
            require(prior in run([*command, "skills", "plan", *pick]), "no migration hint")
            run([*command, "skills", "apply", *pick], 1)
            if len(pick) > len(single):
                run([*command, "skills", "update", *single], 1)
            require(snapshot(records) == original and snapshot(project) == before, "refusal changed state")
            transition(prior, "update", pick)
            run([*command, "skills", "check", *pick])
            state = snapshot(records)
            require("unchanged" in run([*command, "skills", "update", *pick]) and snapshot(records) == state,
                    "second update changed state")
            if prior == "1.1.0" and pick == single:
                skills = [*command, "skills"]
                extra = ["--only", "reflect-bug"]
                run([*skills, "apply", *extra])
                run([*skills, "check", *pick, *extra])
                added = snapshot(project), snapshot(records)
                require("remove --only reflect-bug" in run([*skills, "rollback", *pick, "--dry-run"], 1),
                        "rollback did not explain how to remove the new selection")
                run([*skills, "remove", *extra, "--dry-run"])
                require((snapshot(project), snapshot(records)) == added, "preview changed selection")
                run([*skills, "remove", *extra])
                require(snapshot(records) == state, "removing a new root lost the upgrade record")
                report(f"PASS {Path(command[0]).name} add and remove reflect-bug after {prior} migration")
            transition(prior, "rollback", pick)
            run([*old, "check", *pick])
            run([*old, "remove", *pick])
            require(snapshot(project) == prepared, "old CLI did not restore initial project")
        report(f"PASS {Path(command[0]).name} {prior} single + group migration, rollback, original check/remove")

    last_zero = next(v for v in reversed(history) if version_tuple(v)[0] == 0)
    stable = [v for v in history if version_tuple(v)[0] == 1]
    chains = [[LEGACY["version"], last_zero]]
    if stable:
        chains.append([last_zero, *stable])
    if "1.0.2" in stable:
        chains.append([LEGACY["version"], last_zero, "1.0.2"])
    for chain in chains:
        clis = [prior_cli(fixtures, v) for v in chain] + [command]
        run([*clis[0], "skills", "apply", *single])
        run([*clis[0], "skills", "check", *single])
        for cli in clis[1:]:
            if cli == command:
                transition(chain[-1], "update", single)
            else:
                run([*cli, "skills", "update", *single])
            run([*cli, "skills", "check", *single])
        for cli, restored in zip(reversed(clis[1:]), reversed(clis[:-1])):
            if cli == command:
                transition(chain[-1], "rollback", single)
            else:
                run([*cli, "skills", "rollback", *single])
            run([*restored, "skills", "check", *single])
        run([*clis[0], "skills", "remove", *single])
        require(snapshot(project) == prepared, "nested rollback lost original installation")
        report(f"PASS {Path(command[0]).name} {' -> '.join(chain)} -> candidate, "
               "stepwise rollback, check at each version and original remove")


def environment_smoke(run, command, home, cache, seed, prior):
    """No checkout, launcher, personal profile or access to a real user's configuration."""
    target = home / ".config/aiwb-demo/settings.conf"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("theme=dark\n")
    profile = home / "demo.json"
    block = dict(id="demo-block", type="config_block", path="~/.config/aiwb-demo/settings.conf",
                 body=["color=auto"])
    tool = dict(id="demo-tool", type="tool", bin="aiwb-demo-missing", owner="user", required=True)
    profile.write_text(json.dumps(dict(profile="demo", components=[block, tool])))
    state = home / ".ai-workbench/environment"
    require(not state.exists(), "CLI installation created environment state")

    def op(action, *ids, expected=0, extra_path=None, cli=command):
        only = [arg for cid in ids for arg in ("--only", cid)]
        return run([*cli, "env", action, "--profile-file", profile, *only], expected, extra_path=extra_path)

    def apply(cli=command):
        output = op("apply", block["id"], cli=cli)
        return next(line.split("=", 1)[1] for line in output.splitlines() if line.startswith("backup="))

    initial = snapshot(home)
    require("demo-tool" not in op("plan", block["id"]), "unselected tool was probed")
    op("check", block["id"], expected=1)
    for cli in ([seed, command] if seed else [command]):
        require("blocked [demo-tool]" in op("plan", tool["id"], cli=cli), "missing tool looked installable")
        for action in ("check", "apply"):
            op(action, tool["id"], expected=1, cli=cli)
    require(snapshot(home) == initial, "preview or blocked tool changed home")
    binary = home / "bin" / tool["bin"]
    binary.parent.mkdir(exist_ok=True)
    binary.write_text('#!/bin/sh\ntouch "$HOME/unexpected-probe"\n')
    binary.chmod(0o700)
    profile.write_text(json.dumps(dict(profile="demo", components=[block, tool], user_bin_dirs=["~/bin"])))
    require("not visible" in op("check", tool["id"], expected=1), "did not diagnose PATH")
    require(str(binary) in op("check", tool["id"], extra_path=binary.parent)
            and not (home / "unexpected-probe").exists(), "tool not found or executed")
    binary.unlink()
    first = apply(seed or command)
    if cache.exists():
        shutil.rmtree(cache)
    installed = snapshot(home)
    op("check", block["id"])
    require("unchanged" in op("apply", block["id"]) and snapshot(home) == installed,
            "non-idempotent configuration")
    with target.open("a") as stream:
        stream.write("font=mono\n")
    if seed:
        old_state = (state / "state.json").read_bytes()
        profile.write_text(profile.read_text().replace("color=auto", "color=always"))
        newer = apply()
        require("color=always" in target.read_text(), "configuration not upgraded")
        saved = snapshot(home)
        run([*command, "env", "restore", "--backup", newer, "--dry-run"])
        require(snapshot(home) == saved, "update preview wrote configuration")
        run([*command, "env", "restore", "--backup", newer])
        profile.write_text(profile.read_text().replace("color=always", "color=auto"))
        op("check", block["id"], cli=seed)
        require((state / "state.json").read_bytes() == old_state, "old environment receipt not restored")
    undo = [*command, "env", "restore", "--backup", first]
    edited = snapshot(home)
    run([*undo, "--dry-run"], cwd=home)
    require(snapshot(home) == edited, "restore preview modified home")
    run(undo, cwd=home)
    if seed:
        report(f"PASS {prior} environment check, candidate update, reverse restore of both v2 backups")
    require(target.read_text() == "theme=dark\nfont=mono\n" and
            not json.loads((state / "state.json").read_text())["components"], "first reversal failed")
    require("change [demo-block]" in op("plan", block["id"]), "missing change after restore")
    for cli in ([seed, command] if seed else [command]):
        mixed = op("apply", block["id"], tool["id"], expected=1, cli=cli)
        require("blocked [demo-tool]" in mixed and "applied [demo-block]" in mixed and "backup=" in mixed,
                "lost partial apply result")
        if cli is seed:
            backup = next(line[7:] for line in mixed.splitlines() if line.startswith("backup="))
            run([*cli, "env", "restore", "--backup", backup])
    op("check", block["id"])
    original = target.read_bytes()
    profile.write_text(profile.read_text().replace("color=auto", "color=always"))
    update = apply()
    require("color=always" in target.read_text(), "update not applied")
    applied = target.read_bytes()
    target.write_bytes(applied.replace(b"color=always", b"color=user"))
    edited = snapshot(home)
    for options in (["--dry-run"], []):
        run([*command, "env", "restore", "--backup", update, *options], 1)
        require(snapshot(home) == edited, "restore ignored user edit")
    target.write_bytes(applied)
    run([*command, "env", "restore", "--backup", update])
    profile.write_text(profile.read_text().replace("color=always", "color=auto"))
    op("check", block["id"])
    require(target.read_bytes() == original, "configuration update did not roll back")
    report(f"PASS {Path(command[0]).name} external Profile, selective maintenance, PATH, missing tool, "
           "mixed result, cache eviction, user edits and first/update restore")


def cli_cycle(run, command, project, home, fixtures, local, number, previous):
    """Changing the installed CLI must leave all separately managed data alone."""
    old = fixtures / filename(previous, NAME)
    target = local or f"{NAME}=={number}"
    paths = (project, home / ".local/state/setup-aiwb/knowledge", home / ".ai-workbench/environment",
             home / ".config/aiwb-demo", home.parent / "drafts")
    if version_tuple(previous) >= (0, 5, 0):
        paths += (home / ".local/share/aiwb-tools", home / ".local/share/setup-aiwb-tools", home / ".local/bin")

    def managed():
        return [snapshot(path) for path in paths] + [(home / "demo.json").read_bytes()]

    original = managed()
    require(all(original), "missing maintenance or project fixture")
    run(["uv", "tool", "uninstall", NAME])
    require(not Path(command[0]).exists() and managed() == original, "CLI uninstall modified managed data")
    for spec, expected in ((old, previous), (target, number), (old, previous), (target, number)):
        run(["uv", "tool", "install", "--force", spec])
        require(run([*command, "--version"]).strip() == f"{NAME} {expected}", "wrong installed CLI")
        require(managed() == original, "CLI switch modified managed data")
    run([*command, "env", "check", "--profile-file", home / "demo.json", "--only", "demo-block"])
    report(f"PASS installed CLI uninstall, {previous} -> {number} -> {previous} -> {number}, managed data stable")


def knowledge_smoke(run, command, project, home, cache, seed=None, *, personal=False):
    """Exercise the wheel alone, before installing any Skill or context entry."""
    sample = HERE / "tests/knowledge_sample"
    shared = project if personal else home.parent / "private source"
    drafts = home.parent / ("personal drafts" if personal else "drafts")
    if personal:
        (project / "AGENTS.md").write_text("See .aiwb/project-context.json\n")
    else:
        shared.mkdir(mode=0o700)
    drafts.mkdir(mode=0o700)
    (shared / ".aiwb").mkdir()
    shutil.copyfile(sample / "index.json", shared / ".aiwb/project-context.json")
    shutil.copyfile(sample / "guide.md", shared / "guide.md")
    for name in ("ADR.md", "catalog.py", "test_catalog.py"):
        shutil.copyfile(sample / "legacy" / name, project / name)
    run(["git", "add", "."], cwd=project)
    # Background Git maintenance can change .git during the read-only snapshot check.
    run(["git", "-c", "maintenance.auto=false", "-c", "user.name=Fixture",
         "-c", "user.email=test@example.invalid", "commit", "-qm", "seed"], cwd=project)
    initial, authority = snapshot(project), snapshot(shared)

    def knowledge(action, *args, expected=0, stdin=None, cli=command):
        output = run([*cli, "knowledge", action, *args], expected, stdin=stdin, cwd=project)
        return json.loads(next(line for line in output.splitlines() if line.startswith("{")))

    opts = ["--project", "sample", "--owner", "maintainer"]
    opts += ["--personal", "AGENTS.md"] if personal else ["--team", shared]
    plan = knowledge("plan", *opts, cli=seed or command)
    record = Path(plan["record"])
    require(plan["revision"] == 0 and plan["access"] == ["read"] and not record.exists()
            and plan["checkout"] == str(project) and snapshot(project) == initial, "unsafe knowledge plan")
    knowledge("apply", *opts, "--revision", "0", cli=seed or command)
    original = record.read_bytes()
    if cache.exists():
        shutil.rmtree(cache)
    require(knowledge("resolve")["source_root"] == str(shared), "knowledge depends on CLI cache")
    item, = knowledge("discover", "--dimension", "SECURITY")["items"]
    require(item["id"] == "access" and item["source"] == "guide.md" and "content" not in item,
            "incorrect knowledge index")
    target = ["--source", item["source"], "--id", item["id"], "--revision", item["revision"]]
    read = knowledge("read", *target)
    require(read["complete"] and read["content"]["Exceptions"] and not read["reusable"], "incomplete read")
    check = [*target, "--entrypoint", "request", "--environment", "test"]
    require(knowledge("check", *check)["applicability"] == "unverified", "missing evidence accepted")
    check += ["--evidence", '{"entry":"request"}']
    require(knowledge("check", *check)["reusable"], "matching evidence rejected")
    if seed:
        guide = shared / item["source"]
        text = guide.read_bytes()
        try:
            conclusion = read["content"]["Conclusion"].encode()
            guide.write_bytes(text.replace(conclusion, conclusion + b" (changed)", 1))
            stale = knowledge("read", *target, expected=1)
            require(stale["status"] == "revision_changed" and not stale["reusable"],
                    "stale knowledge was reused")
        finally:
            guide.write_bytes(text)
    require(record.read_bytes() == original, "query rewrote knowledge binding")
    disabled = knowledge("disable")
    require(knowledge("resolve")["status"] == "not_configured", "disable ignored")
    knowledge("restore", "--revision", str(disabled["revision"]))
    require(knowledge("check", *check)["reusable"], "binding not restored")

    note = json.dumps(dict(finding="fixture", conclusion="verify access", evidence="catalog.py:1"))
    capture = ["capture", "--entrypoint", "request", "--event", "sample"]
    denied = knowledge(*capture, stdin=note, expected=1)
    require(denied["status"] == "denied" and not denied["written"] and not snapshot(drafts),
            "read-only binding allowed capture")
    opts += ["--drafts", drafts]
    plan = knowledge("plan", *opts)
    knowledge("apply", *opts, "--revision", str(plan["revision"]))
    require(knowledge(*capture, stdin=note, cli=seed or command)["written"]
            and knowledge(*capture, stdin=note)["status"] == "unchanged", "draft replay failed")
    feedback = ["feedback", *target, "--entrypoint", "request", "--event", "sample-feedback"]
    require(knowledge(*feedback, stdin=note)["written"]
            and knowledge(*feedback, stdin=note)["status"] == "unchanged", "feedback replay failed")
    result = knowledge("check", *check)
    require(result["applicability"] == "conflict" and not result["reusable"], "counterexample ignored")
    saved = snapshot(drafts)
    disabled = knowledge("disable")
    require(not knowledge(*capture, stdin=note, expected=1)["written"] and snapshot(drafts) == saved,
            "draft changed after disable")
    knowledge("restore", "--revision", str(disabled["revision"]))
    require(knowledge("resolve")["drafts"] == str(drafts) and snapshot(drafts) == saved,
            "restoring the binding changed drafts or lost access")
    require(snapshot(project) == initial and snapshot(shared) == authority
            and not (home / ".local/bin/setup-aiwb-context").exists(), "knowledge modified unrelated state")
    report(f"PASS {Path(command[0]).name} {'personal' if personal else 'team'} knowledge "
           "binding, read/check, private drafts, disable/restore")


def check_context(run, command, home, source):
    number = source["version"]
    output = run([*command, "context", "check", "--version", number])
    status = json.loads(next(line for line in output.splitlines() if line.startswith("{")))
    root = home / ".local/share/setup-aiwb-tools/releases" / number
    require(status["verified"] and status["version"] == number and status["root"] == str(root)
            and status["entry"] == str(home / ".local/bin/setup-aiwb-context")
            and status["source_commit"] == source["revision"]
            and status["source_dirty"] == source["context"]["dirty"]
            and status["release_sha256"] == sha((root / "release.json").read_bytes())
            and json.loads((root / "release.json").read_bytes())["files"] == source["context"]["files"],
            "wrong context release or provenance")
    return status


def declaration(project):
    path = project / ".aiwb/project-context.json"
    path.parent.mkdir()
    path.write_text(json.dumps(dict(version=1, instructions="CONTEXT_FIXTURE_ONE", trust=True,
                                    additiveEntry=dict(clients=["codex", "trae"]))))
    return path


def fresh_install(run, command, project, home, source, local, env):
    entry = home / ".local/bin/setup-aiwb-context"
    require(not entry.exists(), "CLI installation created a launcher")
    run([*command, "context", "check"], 1)
    declaration(project)
    initial = snapshot(project)
    run([*command, "context", "install", "--python", sys.executable])
    status = check_context(run, command, home, source)
    require(status["previous"] is None and snapshot(project) == initial, "unexpected project or rollback state")
    run([*command, "context", "rollback", "--version", source["version"]], 1)
    run([*command, "context", "check", "--version", "missing"], 1)

    # Remove only these temporary fixtures. The original artifact stays intact.
    for path in (Path(env["UV_CACHE_DIR"]), Path(env["UV_TOOL_DIR"]), home.parent / "bin"):
        if path.exists():
            shutil.rmtree(path)
    if local:
        local.unlink()
    env.update(UV_OFFLINE="1", UV_NO_INDEX="1")
    run([entry, "--help"])
    render = [entry, "--repo", project]
    require("profile=project" in run(render), "missing project preview")
    run([*render, "--check"], 1)
    require(snapshot(project) == initial, "preview/check wrote project files")
    run([*render, "--apply"])
    applied = snapshot(project)
    run([*render, "--check"])
    run([*render, "--apply"])
    require(snapshot(project) == applied, "second apply changed project")
    for name in (".codex/config.toml", ".trae/traecli.toml"):
        require("CONTEXT_FIXTURE_ONE" in (project / name).read_text() and not (home / name).exists(),
                "missing project config or unexpected global trust")
    report(f"PASS {Path(command[0]).name} standalone preview/apply/check after CLI, cache and wheel removal")


def seed_context(run, home, fixtures, previous_context):
    if previous_context:
        number = previous_context["version"]
        cli = ["uvx", "--from", str(fixtures / filename(number, NAME)), NAME]
        run([*cli, "context", "install", "--python", sys.executable])
        check_context(run, cli, home, previous_context)
        return number
    # Keep the original 0.3.0 verification path: 0.2.0 had no launcher.
    seed = home.parent / "seed"
    seed.mkdir()
    for name in CONTEXT_FILES:
        shutil.copyfile(HERE / name, seed / name)
    renderer = seed / "project_context.py"
    renderer.write_bytes(b'print("CONTEXT_RELEASE_A")\n' + renderer.read_bytes())
    run([sys.executable, "-EB", seed / "install_project_context.py", "install", "--version", "fixture-A"])
    shutil.rmtree(seed)
    require("CONTEXT_RELEASE_A" in run([home / ".local/bin/setup-aiwb-context", "--help"]),
            "old launcher not live")
    return "fixture-A"


def recovery(run, command, project, home, source, fixtures, previous_context, *, cycle=False, local=None):
    cross_version = version_tuple(source["version"]) >= (1, 0, 0)
    skill_version = previous_context["version"] if cross_version else "0.2.0"
    old = [*prior_cli(fixtures, skill_version), "skills"]
    selection = ["--only", SKILL]
    run([*old, "apply", *selection])
    receipts = home / ".local/share/aiwb-tools"
    records = snapshot(receipts)
    bindings = home / ".local/state/setup-aiwb/knowledge"
    registered = snapshot(bindings)
    require(not previous_context or registered or (cross_version and skill_version == "0.3.0"),
            "missing binding before tool upgrade")
    previous = seed_context(run, home, fixtures, previous_context)
    entry = home / ".local/bin/setup-aiwb-context"
    launcher = entry.read_bytes()
    install = [*command, "context", "install", "--python", sys.executable]
    tools = home / ".local/share/setup-aiwb-tools"

    def activate():
        initial = snapshot(project)
        run(install)
        run(install)
        status = check_context(run, command, home, source)
        require(status["previous"] == previous and snapshot(project) == initial and snapshot(bindings) == registered
                and "CONTEXT_RELEASE_A" not in run([entry, "--help"]), "failed to switch to candidate")
        return status, snapshot(tools)

    if not cross_version:
        status, installed = activate()
    decl = declaration(project)
    first = decl.read_text()
    render = [entry, "--repo", project]
    run([*render, "--apply"])
    configs = [project / name for name in (".codex/config.toml", ".trae/traecli.toml")]
    original = [path.read_bytes() for path in configs]
    backups = project / ".ai-workbench/project-context/backups"
    before = set(backups.iterdir())
    decl.write_text(first.replace("FIXTURE_ONE", "FIXTURE_TWO"))
    run([*render, "--apply"])
    backup, = set(backups.iterdir()) - before
    changed = snapshot(project)
    if cross_version:
        # Restore a real pre-upgrade project snapshot with the new launcher.
        if cycle:
            cli_cycle(run, command, project, home, fixtures, local, source["version"], previous)
        status, installed = activate()
        run([*render, "--check"])
    rollback = ["--version", status["previous"]]
    run([*command, "context", "rollback", *rollback])
    if previous_context:
        check_context(run, command, home, previous_context)
        run([*render, "--check"])
    else:
        run([*command, "context", "check", *rollback])
        require("CONTEXT_RELEASE_A" in run([entry, "--help"]), "old launcher not restored")
    require(snapshot(project) == changed and snapshot(bindings) == registered and snapshot(receipts) == records,
            "tool rollback modified project, knowledge or Skills")
    run(install)
    check_context(run, command, home, source)
    require(snapshot(project) == changed and snapshot(tools) == installed and entry.read_bytes() == launcher
            and snapshot(bindings) == registered,
            "reactivation changed project or tool state")

    restore = [*render, "--restore", backup.name]
    run([*restore, "--dry-run"])
    require(snapshot(project) == changed, "restore preview modified project")
    run(restore)
    require([path.read_bytes() for path in configs] == original and "FIXTURE_TWO" in decl.read_text(),
            "restore changed declaration or did not restore managed files")
    run([*render, "--check"], 1)
    decl.write_text(first)
    run([*render, "--check"])
    check_context(run, command, home, source)
    require(snapshot(tools) == installed and entry.read_bytes() == launcher and snapshot(receipts) == records
            and snapshot(bindings) == registered
            and not any((home / d).exists() for d in (".codex", ".trae")), "restore changed tools, Skills or trust")
    run([*old, "check", *selection])
    run([*old, "remove", *selection])
    report(f"PASS {Path(command[0]).name} {previous} -> {source['version']} -> {previous} -> "
           f"{source['version']}, independent project restore, {skill_version} check/remove")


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
        local = args.tag is None
        wheel = build_wheel(partial(stage, local=local), args.revision, out)
        source = inspect_wheel(wheel, number, args.revision, local=local)
        report(f"context source_dirty={source['context']['dirty']}")
        report(f"environment source_dirty={source['environment']['dirty']}")
        digest = sha(wheel.read_bytes())
        output(version=number, digest=digest)
        smoke(number, source, wheel)
        require(sha(wheel.read_bytes()) == digest, "candidate changed during acceptance")
        report(str(wheel))
        if args.tag is None:
            return report("PASS local candidate only (no tag or upload)")
    else:
        number = args.version
        if args.mode == "gate":
            payload = published(number, args.sha256, name=NAME)
            return output(upload="true" if payload is None else "false")
        verification = PyPIVerification(number, args.sha256)
        with tempfile.TemporaryDirectory() as tmp:
            wheel = Path(tmp) / filename(number, NAME)
            wheel.write_bytes(verification.download())
            source = inspect_wheel(wheel, number)
        report(f"source={source['revision']} SHA-256 {args.sha256}")
        verification.check_index()
        smoke(number, source, verification=verification)
        report(f"PyPI verification complete: {verification.stats()}")
    report(f"[PyPI {number}](https://pypi.org/project/{NAME}/{number}/)")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        report(f"FAILED {type(exc).__name__}: {exc}")
        sys.exit(1)
