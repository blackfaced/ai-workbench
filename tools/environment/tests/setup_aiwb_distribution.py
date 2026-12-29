#!/usr/bin/env python3
"""Exercise setup-aiwb's installed resource graph and update/restore contract.

Uses real profile components and the public installer in disposable HOME/source
copies. Native client loading requires the separate project pilot; these checks
do not replace that evidence. Standard library only, Python 3.9 compatible.
"""

from concurrent.futures import ThreadPoolExecutor
import copy
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from zipfile import ZipFile

sys.dont_write_bytecode = True

from regression import ENV_DIR, Sandbox, base_profile, isolated_env

sys.path.insert(0, ENV_DIR)
from build_setup_aiwb import finalize_wheel, stage as stage_wheel


REPO = Path(ENV_DIR).parent.parent
SOURCE = REPO / "skills/setup-aiwb"
_LOCAL = threading.local()


def require(ok, message):
    if not ok:
        raise AssertionError(message)
    line = "PASS " + message
    buf = getattr(_LOCAL, "lines", None)
    if buf is not None:
        buf.append(line)
    else:
        print(line)


def component(profile):
    data = json.loads((Path(ENV_DIR) / "profiles" / (profile + ".json")).read_text())
    entry = next((c for c in data["components"] if c["id"] == "setup-aiwb"), None)
    if entry is None:
        # work-* 已把 setup-aiwb 交回 Dev Tracker 的按项目激活；分发契约、升级
        # 与缺失资源控制仍用 home-mac 的同一组件验证。
        data = json.loads((Path(ENV_DIR) / "profiles" / "home-mac.json").read_text())
        entry = next(c for c in data["components"] if c["id"] == "setup-aiwb")
    return entry


def fixture(root, entry):
    box = Sandbox(str(root))
    shutil.copytree(SOURCE, Path(box.repo) / "skills/setup-aiwb")
    box.profile(base_profile([entry]))
    return box, Path(box.path(".agents", "skills", "setup-aiwb"))


def run(box, action, expected=0, *extra):
    rc, output = box.run(action, "--profile", "harness", "--only", "setup-aiwb", *extra)
    require(rc == expected, action + " exit=" + str(expected) + ("\n" + output if rc != expected else ""))


def missing_references(entry):
    """Follow installed Markdown references, including second-level guide links."""
    seen, missing, pending = set(), set(), [entry]
    while pending:
        path = pending.pop().resolve()
        if path in seen:
            continue
        seen.add(path)
        if not path.is_file():
            missing.add(path)
            continue
        if path.suffix != ".md":
            continue
        for link in re.findall(r"\]\(([^)#]+)(?:#[^)]*)?\)", path.read_text()):
            if not re.match(r"[a-zA-Z][a-zA-Z0-9+.-]*:", link):
                pending.append(path.parent / link)
    return missing


def fresh_install(root, profile):
    entry = component(profile)
    box, installed = fixture(root / profile, entry)
    run(box, "plan")
    require(not installed.exists(), profile + " plan leaves HOME unchanged")
    run(box, "apply")
    expected = (SOURCE / "SKILL.md").read_text()
    require((installed / "SKILL.md").read_text() == expected, profile + " rendered entry matches source")
    missing = missing_references(installed / "SKILL.md")
    require(not missing, profile + " installed reference graph is readable: " + str(sorted(map(str, missing))))
    for relative, source in entry["clients"]["shared"]["files"].items():
        require((installed / relative).read_bytes() == (REPO / source).read_bytes(), profile + " distributes " + relative)
    run(box, "check")
    backup, state = box.latest_backup(), box.state()
    run(box, "apply")
    require(state == box.state(), profile + " repeated apply is idempotent")
    note = installed / "owner-note.md"
    note.write_text("Keep this user-owned note.\n")
    rc, output = box.run("restore", "--backup", backup)
    managed = ["SKILL.md"] + list(entry["clients"]["shared"]["files"])
    require(rc == 0 and all(not (installed / p).exists() for p in managed), profile + " restore removes managed files: " + (output if rc else ""))
    require(note.read_text() == "Keep this user-owned note.\n", profile + " restore preserves user files")
    run(box, "apply")
    private_guide = installed / "references/project-context.md"
    edited = private_guide.read_text() + "\nOwner's local amendment.\n"
    private_guide.write_text(edited)
    run(box, "apply", expected=1)
    require(private_guide.read_text() == edited, profile + " update protects user-modified reference")
    run(box, "check", expected=1)


def upgrade(root):
    current = component("work-mac")
    old = copy.deepcopy(current)
    for relative in ("references/project-context.md", "references/integration-setup.md",
                     "references/error-observability.md"):
        old["clients"]["shared"]["files"].pop(relative)
    # Keep the historical split format explicit in this upgrade fixture.
    old["clients"]["shared"]["frontmatter"] = "skills/setup-aiwb/legacy.frontmatter.md"
    box, installed = fixture(root / "upgrade", old)
    body = Path(box.repo) / "skills/setup-aiwb/SKILL.md"
    header = (SOURCE / "SKILL.md").read_text().split("---", 2)[1]
    body.with_name("legacy.frontmatter.md").write_text("---" + header + "---\n")
    original = (SOURCE / "references/integration-setup.md").read_text().replace(
        "(integration-guide.md)", "(references/integration-guide.md)")
    body.write_text(original)
    run(box, "apply")
    guide_before = (installed / "references/integration-guide.md").read_bytes()
    body.write_text((SOURCE / "SKILL.md").read_text())
    box.profile(base_profile([current]))
    run(box, "apply")
    run(box, "check")
    require(not missing_references(installed / "SKILL.md"), "old integration-only installation upgrades with readable references")
    require((installed / "references/integration-guide.md").read_bytes() == guide_before,
            "upgrade preserves the existing integration guide")
    require((installed / "references/integration-setup.md").read_text().replace(
        "(integration-guide.md)", "(references/integration-guide.md)") == original,
        "upgrade retains the previous integration instructions")


def missing_resource_control(root):
    for relative in ("references/project-context.md", "references/error-observability.md"):
        broken = copy.deepcopy(component("work-mac"))
        broken["clients"]["shared"]["files"].pop(relative)
        box, installed = fixture(root / ("missing-" + Path(relative).stem), broken)
        run(box, "apply")
        missing = missing_references(installed / "SKILL.md")
        require(missing == {(installed / relative).resolve()},
                "reference detector catches omitted " + relative + " even when apply succeeds")


def upstream_baseline_contract():
    body = (SOURCE / "SKILL.md").read_text()
    context = (SOURCE / "references/project-context.md").read_text()
    lock = json.loads((REPO / "skills/sources.lock.json").read_text())
    entries = {entry["name"]: entry for entry in lock["skills"]}
    upstream = entries["setup-matt-pocock-skills"]
    setup = entries["setup-aiwb"]
    require("resolve, validate and read the passive upstream dependency" in body
            and "Do not invoke it by Skill name" in body,
            "setup-aiwb reads the passive project dependency instead of invoking by name")
    require("references/matt-project-baseline.md" in body,
            "setup-aiwb reaches the fixed project dependency contract")
    dependency = (SOURCE / "references/matt-project-baseline.md").read_text()
    require("<project-root>/.agents/skills/setup-matt-pocock-skills/SKILL.md" in dependency,
            "dependency contract names the only accepted project entry")
    require("~/.agents/skills/setup-matt-pocock-skills/SKILL.md" in dependency
            and "No workspace manager or activation registry is required" in dependency
            and "resolved_package" in dependency,
            "contract specifies the global bootstrap path and the verified result")
    for required in ("agents/openai.yaml", "domain.md", "issue-tracker-github.md",
                     "issue-tracker-gitlab.md", "issue-tracker-local.md", "triage-labels.md"):
        require(required in dependency, "dependency contract requires " + required)
    require("Continue only independent requests such as a guide-only update" in body,
            "a missing project dependency blocks only dependent setup")
    require("docs/agents/issue-tracker.md" in context and "docs/agents/domain.md" in context
            and "`GLOSSARY.md` or `GLOSSARY-MAP.md`" in context,
            "project context reuses tracker and upstream glossary outputs")
    require(upstream["project_pin"]["revision"] == "abeeaf95660ba9e8b7c753eb38f441ca707a8823"
            and upstream["project_pin"]["tree_digest"] == "b644b684781fd5baae57f6be000a180a4d4448d7"
            and upstream["source_path"] == "skills/engineering/setup-matt-pocock-skills",
            "existing projects retain the previous reviewed baseline")
    require({name for name, entry in entries.items() if entry.get("global_bootstrap")}
            == {"setup-aiwb", "setup-matt-pocock-skills"}, "only the setup pair can bootstrap globally")
    from test_matt_baseline import verifier
    require(verifier.SOURCE == {"repository": upstream["source"],
                              "commit": upstream["revision"],
                              "path": upstream["source_path"],
                              "tree": upstream["tree_digest"]} and verifier.PROJECT_PIN == upstream["project_pin"],
            "bundled verifier pin matches the source registry")
    require("scripts/verify_matt_baseline.py" in dependency
            and "Prepare a missing package directly" in dependency
            and "git archive" in dependency,
            "standalone path includes a verifier and ordinary Git preparation")
    require(setup.get("depends_on") == ["setup-matt-pocock-skills"],
            "setup-aiwb declares the upstream setup dependency")
    for profile in ("work-mac", "work-linux", "home-mac"):
        entry = component(profile)
        require("install_with" not in entry,
                profile + " legacy profile does not take over project activation")
        require(entry["clients"]["shared"]["files"].get("references/matt-project-baseline.md")
                == "skills/setup-aiwb/references/matt-project-baseline.md",
                profile + " distributes the project dependency contract")
        require(entry["clients"]["shared"]["files"].get("scripts/verify_matt_baseline.py")
                == "skills/setup-aiwb/scripts/verify_matt_baseline.py",
                profile + " distributes the standalone verifier")



def git(root, env, *args):
    return subprocess.check_output(
        ["git", "-C", str(root), *args], env=env, text=True, stderr=subprocess.STDOUT,
    ).strip()


def project_package_fixture(root):
    root.mkdir()
    source = root / "fixture-aiwb"
    project = root / "fixture project"
    home = root / "project-home"
    for directory in (source, project, home):
        directory.mkdir()
    env = isolated_env(str(home))
    shutil.copytree(Path(ENV_DIR), source / "tools/environment")
    shutil.copytree(REPO / "skills", source / "skills")
    shutil.copy2(REPO / "LICENSE", source / "LICENSE")
    for repository in (source, project):
        git(repository, env, "init", "-q")
        git(repository, env, "add", ".")
        git(repository, env, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
            "commit", "--allow-empty", "-qm", "Fixture")
    revision = git(source, env, "rev-parse", "HEAD")
    return source, project, home, env, revision


def package_cli(source, project, env, revision, verb, *selected):
    command = [
        sys.executable, "-B", str(source / "tools/environment/env.py"), verb,
        "--project", str(project), "--revision", revision, "--profile", "home-mac",
    ]
    for name in selected:
        command.extend(("--only", name))
    return subprocess.run(command, env=env, capture_output=True, text=True)


def project_package_preview(root):
    source, project, home, env, revision = project_package_fixture(root / "preview")
    # An unrelated working copy edit must not replace the pinned source.
    (source / "skills/setup-aiwb/SKILL.md").unlink()
    bootstrap = subprocess.run(
        ["sh", str(source / "tools/environment/bootstrap.sh"), "--project", str(project),
         "--revision", revision, "--profile", "home-mac", "--only", "setup-aiwb"],
        env=env, capture_output=True, text=True,
    )
    require(bootstrap.returncode == 0 and json.loads(bootstrap.stdout)["project"] == str(project.resolve()),
            "bootstrap preserves the exact project root containing spaces")
    result = package_cli(source, project, env, revision, "plan", "setup-aiwb", "deliver-spec")
    require(result.returncode == 0, "read-only project package preview uses the pinned source"
            + (": " + result.stdout + result.stderr if result.returncode else ""))
    preview = json.loads(result.stdout)
    packages = {entry["name"]: entry for entry in preview["packages"]}
    require(set(packages) == {"setup-aiwb", "deliver-spec", "test-design", "self-test-report", "writing-docs"},
            "project preview selects the complete install_with closure")
    setup = packages["setup-aiwb"]
    require(setup["revision"] == revision
            and setup["files"]["agents/openai.yaml"] == "skills/setup-aiwb/clients/openai.yaml"
            and setup["files"]["references/matt-project-baseline.md"]
            == "skills/setup-aiwb/references/matt-project-baseline.md",
            "project preview maps fixed body, references and client metadata")
    require(packages["deliver-spec"]["files"]["agents/openai.yaml"]
            == "skills/deliver-spec/clients/openai.yaml",
            "project preview maps the second skill's client metadata")
    passive = {entry["name"]: entry for entry in preview["dependencies"]}
    require(passive["setup-matt-pocock-skills"]["revision"] == "6634aff3416b6cd9cc6ac825ab68349096ff35eb"
            and passive["setup-matt-pocock-skills"]["role"] == "reference-only"
            and not (project / ".agents").exists() and not list(home.iterdir()),
            "project preparation exposes the pinned passive dependency without activating or writing")


def commit_fixture(source, env):
    git(source, env, "add", ".")
    git(source, env, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
        "commit", "--allow-empty", "-qm", "Fixture")
    return git(source, env, "rev-parse", "HEAD")


def handoff_check(root):
    source, project, _, env, _ = project_package_fixture(root / "handoff")
    lock_file = source / "skills/sources.lock.json"
    lock = json.loads(lock_file.read_bytes())
    pin, = [row for row in lock["skills"] if row["name"] == "handoff"]
    require(pin["source"] == "https://github.com/mattpocock/skills"
            and pin["source_path"] == "skills/productivity/handoff"
            and pin["required_resources"] == ["SKILL.md", "agents/openai.yaml"]
            and all(re.fullmatch("[0-9a-f]{40}", pin[key]) for key in ("revision", "tree_digest")),
            "handoff pins its own complete upstream package")
    package = project / "handoff"
    (package / "agents").mkdir(parents=True)
    for path in pin["required_resources"]:
        (package / path).write_text("fixture\n")
    pin["revision"] = commit_fixture(project, env)
    pin["tree_digest"] = git(project, env, "rev-parse", "HEAD:handoff")
    lock_file.write_text(json.dumps(lock))
    link = project / "entry"
    link.symlink_to(package)
    command = [sys.executable, "-B", source / "tools/environment/check_upstream_skill.py", "handoff", link]
    result = subprocess.run(command, env=env, capture_output=True, text=True)
    require(result.returncode == 0 and pin["tree_digest"] in result.stdout, "linked handoff matches Git")
    companion = package / "agents/openai.yaml"
    companion.write_text("local edit\n")
    result = subprocess.run(command, env=env, capture_output=True, text=True)
    require(result.returncode == 1 and pin["tree_digest"] in result.stderr
            and companion.read_text() == "local edit\n", "handoff detects and preserves companion drift")


def wheel_record(root):
    wheel = root / "input.whl"
    output = root / "output.whl"
    record = "example.dist-info/RECORD"
    for data in (b"abc", b"bad"):
        with ZipFile(wheel, "w") as archive:
            archive.writestr("example.py", data)
            archive.writestr(record, f"example.py,sha256={hashlib.sha256(b'abc').hexdigest()},3\n{record},,\n")
        if data == b"abc":
            finalize_wheel(wheel, output)
            with ZipFile(output) as archive:
                require(archive.read("example.py") == data and archive.read(record).decode() ==
                        f"example.py,sha256=ungWv48Bz-pBQUDeXa4iI7ADYaOWF3qctBD_YfIAFa0,3\n{record},,\n",
                        "wheel uses unpadded base64url with unchanged payload")
            final = root / "unchanged.whl"
            finalize_wheel(output, final)
            require(output.read_bytes() == final.read_bytes(), "standard RECORD needs no rewrite")
        else:
            try:
                finalize_wheel(wheel, root / "invalid.whl")
            except ValueError as error:
                require("RECORD mismatch" in str(error), "reject changed wheel payload")
            else:
                raise AssertionError("accepted mismatched RECORD")


def standalone_setup(root):
    """Exercise staged wheel code without uv, a registry or a network connection."""
    source, project, home, env, _ = project_package_fixture(root / "standalone")
    upstream = root / "local-upstream"
    upstream.mkdir()
    git(upstream, env, "init", "-q")
    (upstream / "LICENSE").write_text("Fixture license\n")
    vendor = upstream / "package"
    vendor.mkdir()
    (vendor / "SKILL.md").write_text("---\ndisable-model-invocation: true\n---\n")
    (vendor / "domain.md").write_text("Synthetic resource\n")
    commit = commit_fixture(upstream, env)
    tree = git(upstream, env, "rev-parse", "HEAD:package")
    lock = source / "skills/sources.lock.json"
    records = json.loads(lock.read_text())
    pin, = [row for row in records["skills"] if row["name"] == "setup-matt-pocock-skills"]
    script = source / "skills/setup-aiwb/scripts/verify_matt_baseline.py"
    text = script.read_text()
    for key, value in dict(source=upstream.resolve().as_uri(), revision=commit,
                           source_path="package", tree_digest=tree).items():
        text = text.replace(pin[key], value)
        pin[key] = value
    script.write_text(text)
    lock.write_text(json.dumps(records))
    revision = commit_fixture(source, env)

    def wheel(number, commit):
        stage = root / ("wheel-" + number)
        stage_wheel(source, commit, stage)
        metadata = stage / f"src/setup_aiwb-{number}.dist-info"
        metadata.mkdir()
        (metadata / "METADATA").write_text(f"Name: setup-aiwb\nVersion: {number}\n")
        return str((stage / "src").resolve())

    old_version, new_version = "0.2.1", "0.2.2"
    original = wheel(old_version, revision)
    with (source / "skills/setup-aiwb/SKILL.md").open("a") as skill:
        skill.write("\nUpdated fixture.\n")
    candidate = wheel(new_version, commit_fixture(source, env))
    metadata = (Path(candidate).parent / "pyproject.toml").read_text().splitlines()
    require(f'version = "{new_version}"' in metadata, "candidate version matches distribution metadata")
    readme = (Path(candidate).parent / "README.md").read_bytes()
    require('readme = "README.md"' in metadata and readme == (Path(ENV_DIR) / "setup_aiwb/README.md").read_bytes()
            and f"uvx setup-aiwb@{new_version} install --global".encode() in readme,
            "staged setup README describes this distribution")
    env["PYTHONPATH"] = original
    source.rename(source.with_name("checkout-hidden"))

    def cli(*args, expected=0, interrupt=False):
        code = "import setup_aiwb; "
        if interrupt:
            code += ('from unittest.mock import patch; '
                     'patch("setup_aiwb.os.replace", side_effect=OSError("interrupted")).start(); ')
        result = subprocess.run([sys.executable, "-B", "-c", code + "raise SystemExit(setup_aiwb.main())", *args],
                                cwd=project, env=env, capture_output=True, text=True)
        require(result.returncode == expected, f"standalone {args} exit={expected}" +
                (result.stdout + result.stderr if result.returncode != expected else ""))
        return result.stdout + result.stderr

    def snapshot():
        return {p: (p.lstat().st_mtime_ns, os.readlink(p) if p.is_symlink() else
                    p.read_bytes() if p.is_file() else None) for p in home.rglob("*")}

    before = snapshot()
    cli("install", "--global", "--dry-run")
    cli("check", "--global", expected=1)
    require(snapshot() == before, "preview and missing check are read-only")
    shared = home / ".agents/skills"
    active = shared / "setup-aiwb"
    passive = shared / pin["name"]
    shared.mkdir(parents=True)
    active.write_text("user file")
    cli("install", "--global", expected=1)
    require(active.read_text() == "user file" and not passive.exists(), "unmanaged entry kept")
    active.unlink()
    hidden = upstream.rename(root / "hidden-upstream")
    before = snapshot()
    require("fetch failed" in cli("install", "--global", expected=1) and snapshot() == before,
            "failed fetch leaves discovery and installation untouched")
    hidden.rename(upstream)
    cli("install", "--global")
    upstream.rename(hidden)
    receipt = home / ".local/share/setup-aiwb" / old_version / "installation.json"
    require(json.loads(receipt.read_text())["skill"]["revision"] == revision
            and receipt.with_name("LICENSE.matt").is_file() and not missing_references(active / "SKILL.md")
            and (active / "templates/project-context.schema.json").is_file(),
            "standalone mapping, provenance and license are complete")
    before = snapshot()
    cli("install", "--global")
    cli("check", "--global")
    require("scope=global" in cli("check", "--project", str(project.resolve()))
            and snapshot() == before and not (project / ".agents").exists(),
            "repeat install and checks need no source or writes")

    def blocked(action):
        before = snapshot()
        cli(action, "--global", expected=1)
        require(snapshot() == before, f"{action} preserves conflicts and unrelated files")

    env["PYTHONPATH"] = candidate
    previous = receipt.parent
    release = previous.parent / new_version
    backup = release / "backup" / old_version
    other = shared / "unrelated"
    other.write_text("keep me")
    before = snapshot()
    cli("update", "--global", "--dry-run")
    require(snapshot() == before, "upgrade preview is read-only")
    managed = previous / active.name / "SKILL.md"
    content = managed.read_bytes()
    managed.write_text("user edit")
    blocked("update")
    managed.write_bytes(content)
    record = receipt.read_bytes()
    unowned = json.loads(record)
    del unowned["created_links"][str(active)]
    receipt.write_text(json.dumps(unowned))
    blocked("update")
    receipt.write_bytes(record)
    foreign = home / "other-manager"
    shutil.copytree(active, foreign)
    active.unlink()
    active.symlink_to(foreign)
    blocked("update")
    active.unlink()
    active.symlink_to(managed.parent)
    alias = home / ".claude/skills/setup-aiwb"
    alias.unlink()
    alias.symlink_to(managed.parent)
    blocked("update")
    alias.unlink()
    alias.symlink_to(active)

    def contents(path):
        return {p.relative_to(path): p.read_bytes() for p in path.rglob("*") if p.is_file()}

    initial = contents(previous)
    require("interrupted" in cli("update", "--global", expected=1, interrupt=True)
            and active.resolve() == managed.parent.resolve() and contents(backup) == initial,
            "interruption before switch leaves a complete backup and the original active")
    env["PYTHONPATH"] = original
    cli("check", "--global")
    env["PYTHONPATH"] = candidate
    cli("update", "--global")
    cli("check", "--global")
    require(alias.resolve() == (release / active.name).resolve()
            and (active / "SKILL.md").read_bytes() != content, "retry activates the new package for both clients")
    before = snapshot()
    cli("rollback", "--global", "--dry-run")
    require(snapshot() == before, "rollback preview is read-only")
    active.unlink()
    active.symlink_to(foreign)
    blocked("rollback")
    active.unlink()
    active.symlink_to(release / active.name)
    for path in (active / "SKILL.md", managed, backup / "installation.json"):
        data = path.read_bytes()
        path.write_text("user edit")
        blocked("rollback")
        path.write_bytes(data)
    require("interrupted" in cli("rollback", "--global", expected=1, interrupt=True),
            "interrupted rollback keeps the updated release active")
    cli("check", "--global")
    cli("rollback", "--global")
    require(contents(previous) == initial and alias.resolve() == managed.parent.resolve()
            and other.read_text() == "keep me" and contents(foreign) == contents(managed.parent),
            "rollback restores the original bytes and preserves unrelated packages")
    cli("update", "--global")
    cli("rollback", "--global")
    env["PYTHONPATH"] = original
    cli("check", "--global")
    local = project / ".agents/skills"
    shutil.copytree(passive, local / pin["name"])
    mixed = cli("check", "--project", str(project.resolve()))
    require("scope=global" in mixed and "scope=project" in mixed, "resolve both scopes independently")
    shutil.copytree(active, local / active.name)
    require(cli("check", "--project", str(project.resolve())).count("scope=project") == 2,
            "project entries take precedence")
    (local / active.name / "SKILL.md").unlink()
    cli("check", "--project", str(project.resolve()), expected=1)
    (passive / "domain.md").write_text("user edit")
    before = snapshot()
    cli("install", "--global", expected=1)
    cli("check", "--global", expected=1)
    require(snapshot() == before, "baseline drift blocks reinstall without replacing edits")
    link = home / ".claude/skills/setup-aiwb"
    link.unlink()
    link.symlink_to(root / "missing")
    cli("install", "--global", expected=1)
    require(link.is_symlink() and not link.exists(), "broken link is preserved")


def project_package_check(root):
    source, project, home, env, _ = project_package_fixture(root / "check")
    vendor = source / "synthetic-baseline"
    vendor.mkdir()
    (vendor / "SKILL.md").write_text(
        "---\nname: setup-matt-pocock-skills\ndescription: Synthetic baseline.\n---\n")
    (vendor / "domain.md").write_text("Synthetic domain resource.\n")
    vendor_revision = commit_fixture(source, env)
    lock_file = source / "skills/sources.lock.json"
    lock = json.loads(lock_file.read_text())
    upstream = next(entry for entry in lock["skills"] if entry["name"] == "setup-matt-pocock-skills")
    upstream.update(revision=vendor_revision, source_path="synthetic-baseline",
                    tree_digest=git(source, env, "rev-parse", vendor_revision + ":synthetic-baseline"))
    lock_file.write_text(json.dumps(lock))
    revision = commit_fixture(source, env)
    preview = package_cli(source, project, env, revision, "plan", "setup-aiwb")
    require(preview.returncode == 0, "fresh project preview allows missing project targets")
    mapping = json.loads(preview.stdout)["packages"][0]["files"]
    slot = project / ".agents/skills"
    package = slot / "setup-aiwb"
    # Project-owner materialization from the reported pinned mapping.
    for relative, origin in mapping.items():
        target = package / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source / origin, target)
    global_baseline = home / ".agents/skills/setup-matt-pocock-skills"
    shutil.copytree(vendor, global_baseline)
    shared = home / ".agents/skills/setup-aiwb"
    package.rename(shared)
    result = package_cli(source, project, env, revision, "check", "setup-aiwb")
    evidence = json.loads(result.stdout)
    require(result.returncode == 0 and not package.exists()
            and [p["scope"] for p in evidence["packages"] + evidence["dependencies"]] == ["global", "global"],
            "verified shared setup packages bootstrap a project without creating project entries")
    (shared / "SKILL.md").write_text("global owner edit")
    result = package_cli(source, project, env, revision, "check", "setup-aiwb")
    require(result.returncode == 1 and str(shared / "SKILL.md") in result.stdout,
            "global setup body must match the selected AIWB revision")
    shutil.copy2(source / mapping["SKILL.md"], shared / "SKILL.md")
    shutil.copytree(shared, package)
    baseline = slot / "setup-matt-pocock-skills"
    baseline.symlink_to(project / "absent")
    result = package_cli(source, project, env, revision, "check", "setup-aiwb")
    require(result.returncode == 1 and baseline.is_symlink(), "a broken project link blocks fallback")
    baseline.unlink()
    baseline.symlink_to(vendor, target_is_directory=True)
    (global_baseline / "domain.md").write_text("changed global copy")
    result = package_cli(source, project, env, revision, "check", "setup-aiwb")
    require(result.returncode == 0, "check verifies prepared body, mapped files and pinned passive package"
            + (": " + result.stdout + result.stderr if result.returncode else ""))
    evidence = json.loads(result.stdout)
    require(all(p["scope"] == "project" for p in evidence["packages"] + evidence["dependencies"])
            and evidence["status"] == "VERIFIED" and evidence["client_discovery"] == "not_checked"
            and evidence["skill_execution"] == "not_checked",
            "prepared package evidence keeps client visibility and execution unverified")
    upstream["project_pin"] = {"revision": vendor_revision, "tree_digest": upstream["tree_digest"]}
    upstream.update(revision=revision, tree_digest="0" * 40)
    lock_file.write_text(json.dumps(lock))
    previous = package_cli(source, project, env, commit_fixture(source, env), "check", "setup-aiwb")
    require(previous.returncode == 0
            and json.loads(previous.stdout)["dependencies"][0]["revision"] == vendor_revision,
            "project verification reports the matching previous project revision")
    shutil.rmtree(shared)
    resource = package / "references/error-observability.md"
    owner_bytes = b"Owner's local reference.\n"
    resource.write_bytes(owner_bytes)
    result = package_cli(source, project, env, revision, "plan", "setup-aiwb")
    require(result.returncode == 1 and "references/error-observability.md" in result.stdout
            and resource.read_bytes() == owner_bytes,
            "plan locates same-name ownership conflict and preserves user content")
    shutil.copy2(source / mapping["references/error-observability.md"], resource)
    global_active = home / ".codex/skills/setup-aiwb"
    shutil.copytree(package, global_active)
    result = package_cli(source, project, env, revision, "plan", "setup-aiwb")
    require(result.returncode == 1 and str(global_active) in result.stdout,
            "same-name independent global copy conflicts and stays untouched")
    shutil.rmtree(global_active)
    inherited = root / "linked-worktree"
    git(project, env, "worktree", "add", "--detach", str(inherited))
    result = package_cli(source, inherited, env, revision, "check", "setup-aiwb")
    require(result.returncode == 1 and str(inherited / ".agents/skills/setup-aiwb") in result.stdout,
            "fresh worktree cannot borrow its source checkout's package")
    (inherited / ".agents/skills").mkdir(parents=True)
    shutil.copytree(package, inherited / ".agents/skills/setup-aiwb")
    (inherited / ".agents/skills/setup-matt-pocock-skills").symlink_to(vendor, target_is_directory=True)
    result = package_cli(source, inherited, env, revision, "check", "setup-aiwb")
    require(result.returncode == 0, "explicit project-owned worktree entries verify")



def project_package_negative_controls(root):
    source, project, home, env, revision = project_package_fixture(root / "controls")
    result = package_cli(source, project, env, "HEAD", "plan", "setup-aiwb")
    require(result.returncode == 1 and "full AIWB commit" in result.stdout,
            "source aliases cannot substitute for a full revision")
    result = package_cli(source, project, env, revision, "plan", "implement-batch")
    require(result.returncode != 0 and "implement-batch" in result.stderr,
            "retired entry cannot be selected in the project preview")
    profile = source / "tools/environment/profiles/home-mac.json"
    original = json.loads(profile.read_text())
    broken = copy.deepcopy(original)
    entry = next(c for c in broken["components"] if c["id"] == "setup-aiwb")
    entry["clients"]["shared"]["files"].pop("references/error-observability.md")
    profile.write_text(json.dumps(broken))
    result = package_cli(source, project, env, commit_fixture(source, env), "plan", "setup-aiwb")
    require(result.returncode == 1 and "references/error-observability.md" in result.stdout,
            "preview catches a pinned source reference omitted from the distribution map")
    profile.write_text(json.dumps(original))
    (source / "skills/setup-aiwb/clients/openai.yaml").unlink()
    result = package_cli(source, project, env, commit_fixture(source, env), "plan", "setup-aiwb")
    require(result.returncode == 1 and "clients/openai.yaml" in result.stdout,
            "preview catches a missing client metadata file at the pinned source")


def _workers(limit):
    raw = os.environ.get("AIWB_TEST_JOBS")
    if raw:
        try:
            return max(1, min(int(raw), limit))
        except ValueError:
            pass
    return max(1, min(os.cpu_count() or 1, limit))


def _run_matt_baseline(root):
    home = root / "matt-baseline-home"
    home.mkdir(parents=True, exist_ok=True)
    env = dict(
        os.environ,
        HOME=str(home),
        XDG_CONFIG_HOME=str(home / ".config"),
        XDG_DATA_HOME=str(home / ".local/share"),
        XDG_STATE_HOME=str(home / ".local/state"),
        GIT_CONFIG_GLOBAL=str(home / ".gitconfig"),
        PYTHONDONTWRITEBYTECODE="1",
    )
    proc = subprocess.run(
        [sys.executable, "-B", str(Path(__file__).with_name("test_matt_baseline.py"))],
        env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    buf = getattr(_LOCAL, "lines", None)
    if proc.stdout:
        if buf is not None:
            buf.append(proc.stdout.rstrip("\n"))
        else:
            print(proc.stdout, end="")
    if proc.returncode:
        raise AssertionError("test_matt_baseline.py failed (rc=%d):\n%s" % (proc.returncode, proc.stdout))


def _capture(fn, *args):
    _LOCAL.lines = []
    try:
        fn(*args)
        return _LOCAL.lines
    finally:
        _LOCAL.lines = None


def main():
    upstream_baseline_contract()
    with tempfile.TemporaryDirectory(prefix="aiwb-setup-distribution-") as directory:
        root = Path(directory)
        tasks = [
            (_run_matt_baseline, (root,)),
            (project_package_preview, (root,)),
            (wheel_record, (root,)),
            (standalone_setup, (root,)),
            (handoff_check, (root,)),
            (project_package_check, (root,)),
            (project_package_negative_controls, (root,)),
            (fresh_install, (root, "work-mac")),
            (fresh_install, (root, "work-linux")),
            (fresh_install, (root, "home-mac")),
            (upgrade, (root,)),
            (missing_resource_control, (root,)),
        ]
        workers = _workers(len(tasks))
        if workers <= 1:
            for fn, args in tasks:
                fn(*args)
        else:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futures = [pool.submit(_capture, fn, *args) for fn, args in tasks]
                for future in futures:
                    for line in future.result():
                        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
