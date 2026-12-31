"""Offline project installation and release checks. No registries, clients or remote Git."""
from contextlib import ExitStack, redirect_stderr, redirect_stdout
import fnmatch
import io
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import aiwb_catalog as catalog
import aiwb_pypi as pypi
import release_aiwb_tools as release
from release_setup_aiwb import published, sha, snapshot
from test_project_knowledge import AUTH, DECL, ENTRY, IDENTITY, SOURCE

VERSION = "1.2.0"
NAME = "aiwb-tools"
SKILL = "test-design"
WORKFLOW = release.ROOT / ".github/workflows/publish-aiwb-tools.yml"


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args], text=True,
                                   env={"PATH": os.environ["PATH"], "GIT_CONFIG_NOSYSTEM": "1",
                                        "GIT_CONFIG_GLOBAL": os.devnull}).strip()


class Projects(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        source = root / "fixture"
        profile = "tools/environment/profiles/home-mac.json"
        names = [profile, "skills/sources.lock.json", "LICENSE", release.VERIFIER]
        names.extend("tools/environment/" + name for name in release.CONTEXT_FILES)
        names.extend("tools/environment/" + name for name in release.ENVIRONMENT_FILES)
        names.extend("tools/environment/" + name for name in release.CODE.values())
        names.extend(("tools/environment/aiwb_tools/pyproject.toml", "tools/environment/aiwb_tools/README.md"))
        for component in release.selected_components(json.loads((release.ROOT / profile).read_text()), release.ROOTS):
            names.append(component["body"])
            names.extend(component["clients"]["shared"]["files"].values())
        for name in names:
            (source / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(release.ROOT / name, source / name)
        git(source, "init", "-q")
        git(source, "add", ".")
        git(source, "-c", "user.name=Fixture", "-c", "user.email=test@example.invalid", "commit", "-qm", "base")
        cls.revision = git(source, "rev-parse", "HEAD")
        (source / "skills/test-design/SKILL.md").write_text("dirty resource")
        (source / "tools/environment/project_context.py").write_text("dirty renderer")
        (source / "tools/environment/external_profile.py").write_text("dirty environment")
        (source / "tools/environment/aiwb_tools/cli.py").write_text("dirty cli")
        with patch.object(release, "package_version", return_value=VERSION):
            release.stage(source, cls.revision, root)
        cls.stage = root
        source.rename(root / "hidden")
        metadata = root / "src" / f"aiwb_tools-{VERSION}.dist-info"
        metadata.mkdir()
        (metadata / "METADATA").write_text(f"Name: {NAME}\nVersion: {VERSION}\n")
        sys.path.insert(0, str(root / "src"))
        cls.addClassCleanup(sys.path.pop, 0)
        import aiwb_tools
        cls.cli = aiwb_tools

    def test_package_readme_is_staged(self):
        self.assertIn('readme = "README.md"', (self.stage / "pyproject.toml").read_text())
        readme = (self.stage / "README.md").read_bytes()
        self.assertEqual(readme, (release.HERE / "aiwb_tools/README.md").read_bytes())
        self.assertIn(f"uvx {NAME}@{VERSION} skills plan".encode(), readme)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.home = self.base / "home"
        self.root = self.base / "sample project"
        self.home.mkdir()
        self.root.mkdir()
        git(self.root, "init", "-q")
        (self.root / "AGENTS.md").write_text("keep")
        env = patch.dict(os.environ, {"HOME": str(self.home), "PATH": os.environ["PATH"],
                                      "GIT_CONFIG_NOSYSTEM": "1"}, clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.catalog = self.cli.resources()
        self.unit = self.cli.Installation(self.root, self.catalog["packages"][SKILL])
        self.package = self.unit.package
        self.alias = self.unit.alias
        self.receipt = self.unit.receipt

    def invoke(self, verb, *args, rc=0, name=SKILL):
        buf = io.StringIO()
        with redirect_stdout(buf), redirect_stderr(buf):
            code = self.cli.main(["skills", verb, "--only", name, "--project", str(self.root), *args])
        self.assertEqual(code, rc, buf.getvalue())
        return buf.getvalue()

    def blocked(self, *verbs):
        before = snapshot(self.base)
        for verb in verbs:
            self.assertIn("BLOCKED", self.invoke(verb, rc=1))
            self.assertEqual(before, snapshot(self.base))

    def staged(self, *args, rc=0, cwd=None, stdin=None, **extra):
        runner = ("import sys; sys.path.insert(0, sys.argv.pop(1)); "
                  "import aiwb_tools; sys.exit(aiwb_tools.main(sys.argv[1:]))")
        result = subprocess.run([sys.executable, "-IB", "-c", runner, self.cli.HERE.parent,
                                 *args], env=dict(os.environ, **extra), cwd=cwd or self.root,
                                input=stdin, text=True, capture_output=True)
        self.assertEqual(result.returncode, rc, result.stdout + result.stderr)
        return result

    def context(self, *args, **kwargs):
        result = self.staged("context", *args, **kwargs)
        return result.stderr if result.returncode else json.loads(result.stdout)

    def knowledge(self, *args, **kwargs):
        return json.loads(self.staged("knowledge", *args, **kwargs).stdout)

    def seed_knowledge(self, root):
        (root / DECL).parent.mkdir()
        (root / DECL).write_text(json.dumps(dict(version=1, lazyPolicy="complete", knowledgeSources=[
            dict(ref=SOURCE, entries=[ENTRY])])))
        (root / SOURCE).write_text(AUTH)
        (self.root / "routes.py").write_text("# fixture\n")
        git(self.root, "add", ".")
        # Background Git maintenance can change .git during the read-only snapshot check.
        git(self.root, "-c", "maintenance.auto=false", "-c", "user.name=Fixture",
            "-c", "user.email=test@example.invalid", "commit", "-qm", "seed")

    def environment(self, action, *names, rc=0, **extra):
        return self.staged("env", action, "--profile-file", self.home / "demo.json",
                           *(arg for name in names for arg in ("--only", name)),
                           rc=rc, cwd=self.base, **extra).stdout

    def config(self, *items, **fields):
        profile = self.home / "demo.json"
        profile.write_text(json.dumps(dict(profile="demo", components=items, **fields)))
        return profile

    def backups(self):
        return sorted((self.home / ".ai-workbench/environment/backups").iterdir())

    def restore_env(self, directory, preview=False, rc=0):
        return self.staged("env", "restore", "--backup", directory.name,
                           *(["--dry-run"] if preview else []), rc=rc, cwd=self.base).stdout

    def test_env_explicit_selection_and_static_probes(self):
        block = dict(type="config_block", id="example", path="~/settings", body=["color=auto"])
        tool = dict(type="tool", id="tool", owner="user", bin="demo-missing", required=True)
        profile = self.config(block, tool, user_bin_dirs=["~/bin"])
        marker = self.home / "ran"
        (self.base / "env.py").write_text("raise SystemExit(42)")
        (self.home / "bin").mkdir()
        initial = snapshot(self.base)
        self.staged("env", "apply", "--profile-file", profile, rc=2)
        self.staged("env", "apply", "--only", "example", rc=2)
        self.staged("env", "apply", "--profile", profile, "--only", "example", rc=2)
        self.environment("apply", "unknown", rc=2)
        self.assertNotIn("demo-missing", self.environment("plan", "example", PYTHONPATH=str(self.base)))
        self.assertIn("no verified", self.environment("plan", "tool"))
        self.environment("check", "tool", rc=1)
        self.environment("apply", "tool", rc=1)
        self.assertEqual(snapshot(self.base), initial)
        exe = self.home / "bin/demo-missing"
        exe.write_text(f'#!/bin/sh\ntouch "{marker}"\n')
        exe.chmod(0o700)
        self.assertIn("not visible", self.environment("check", "tool", rc=1))
        self.assertIn(str(exe), self.environment("check", "tool", PATH=str(exe.parent)))
        self.assertFalse(marker.exists())
        self.config(dict(block, install_with=["companion"]),
                    dict(block, id="companion", path="~/extra", opt_in=True, install_with=["tool"]), tool)
        out = self.environment("apply", "example", "tool", "tool", rc=1)
        self.assertIn("install_with=companion", out)
        self.assertIn("blocked [tool]", out)
        self.assertTrue((self.home / "extra").exists())
        self.assertTrue((self.home / "settings").exists())
        backup, = self.backups()
        self.restore_env(backup)
        self.assertFalse((self.home / "settings").exists())
        self.assertFalse((self.home / "extra").exists())
        self.assertFalse(marker.exists())

    def test_env_invalid_profile_before_any_write(self):
        block = dict(id="demo", type="config_block", path="~/demo.conf", body=["keep"])
        other = dict(block, id="second")
        for items in ([block, dict(other, install_with=["missing"])],
                      [dict(block, install_with=["second"]), dict(other, install_with=["demo"])]):
            self.config(*items)
            before = snapshot(self.base)
            self.environment("apply", "demo", rc=2)
            self.assertEqual(snapshot(self.base), before)
        for items in ([block, block],
                      [block, dict(other, type="installer")], [block, dict(other, version_cmd="SENSITIVE")],
                      [dict(block, body=["# ai-workbench:other BEGIN"])], [dict(block, body=["two\nlines"])],
                      [dict(block, id="x;y")], [dict(block, path="relative")],
                      [dict(block, path="~/../escape")], [dict(block, path=str(self.base / "outside"))],
                      [dict(block, path="~/.ai-workbench")],
                      [dict(block, path="~/.AI-WORKBENCH/Environment/state.json")],
                      [dict(block, path="~/.ai-workbench/environment/backups/note")],
                      [dict(block, path="~/demo.json")]):
            self.config(*items)
            before = snapshot(self.base)
            self.environment("apply", "demo", rc=1)
            self.assertEqual(snapshot(self.base), before)
        self.config(block, dict(other, path="~/demo.conf/child"))
        self.environment("apply", "demo", "second", rc=1)
        self.assertFalse((self.home / "demo.conf").exists())
        marker = self.home / "should-not-run"
        for field in ("install_cmd", "update_cmd", "version_cmd"):
            invalid = dict(id="other", type="tool", bin="demo", owner="user", **{field: f"touch {marker}"})
            profile = self.config(block, invalid)
            result = self.staged("env", "apply", "--profile-file", profile, "--only", "demo", rc=1)
            self.assertIn(field, result.stderr)
            self.assertNotIn(str(marker), result.stderr)
            self.assertFalse(marker.exists())
            self.assertFalse((self.home / "demo.conf").exists())
        profile = self.config(block, shell="SENSITIVE")
        for raw in (profile.read_text(), '{"components":[],"components":[]}', '{"profile":"SENSITIVE"'):
            profile.write_text(raw)
            res = self.staged("env", "apply", "--profile-file", profile, "--only", "demo", rc=1)
            self.assertNotIn("SENSITIVE", res.stdout + res.stderr)
        profile.unlink()
        self.environment("apply", "demo", rc=1)
        profile.mkdir()
        self.environment("apply", "demo", rc=1)
        self.assertFalse((self.home / ".ai-workbench").exists())

    def test_env_symlinks_and_state_boundary(self):
        block = dict(id="demo", type="config_block", path="~/demo.conf", body=["keep"])
        outside = self.base / "outside"
        outside.write_text("private\n")
        (self.home / "demo.conf").symlink_to(outside)
        os.link(outside, self.home / "hard-link")
        (self.home / "alias").symlink_to(self.base)
        for path in ["~/demo.conf", "~/alias/outside", "~/hard-link"]:
            self.config(dict(block, path=path))
            before = snapshot(self.base)
            self.environment("apply", "demo", rc=1)
            self.assertEqual(snapshot(self.base), before)
        self.config(dict(block, path="~/safe"))
        (self.home / ".ai-workbench").symlink_to(self.base)
        self.environment("apply", "demo", rc=1)
        self.assertFalse((self.home / "safe").exists())
        self.assertEqual(outside.read_text(), "private\n")

    def test_env_lifecycle_ownership_and_user_edits(self):
        conf = self.home / "example config"
        original = b"theme=dark\r\npreserve=1\r\n"
        conf.write_bytes(original)
        conf.chmod(0o600)
        block = dict(id="color", type="config_block", path="~/example config", body=["color=auto"])
        self.config(block)
        self.environment("check", "color", rc=1)
        self.environment("apply", "color")
        first, = self.backups()
        before = snapshot(self.base)
        self.environment("check", "color")
        self.assertIn("unchanged", self.environment("apply", "color"))
        self.assertEqual(before, snapshot(self.base))
        for changes in (dict(owner="foreign"), dict(path="~/unrelated")):
            self.config(dict(block, **changes))
            before = snapshot(self.base)
            self.environment("apply", "color", rc=1)
            self.assertEqual(before, snapshot(self.base))
        profile = self.config(dict(block, body=["color=always"]))
        self.environment("apply", "color")
        second, = set(self.backups()) - {first}
        self.restore_env(first, rc=1)
        conf.write_bytes(conf.read_bytes() + b"font=mono\r\n")
        applied = conf.read_bytes()
        conf.write_bytes(applied.replace(b"always", b"edited"))
        before = snapshot(self.base)
        for preview in (True, False):
            self.assertIn("skipped", self.restore_env(second, preview, rc=1))
        self.environment("apply", "color", rc=1)
        self.assertEqual(before, snapshot(self.base))
        conf.write_bytes(applied)
        profile.unlink()
        before = snapshot(self.base)
        self.restore_env(second, preview=True)
        self.assertEqual(before, snapshot(self.base))
        self.restore_env(second)
        self.assertIn(b"color=auto", conf.read_bytes())
        self.config(block)
        self.environment("check", "color")
        self.restore_env(first)
        self.assertEqual(conf.read_bytes(), original + b"font=mono\r\n")
        self.assertEqual(conf.stat().st_mode & 0o777, 0o600)
        self.environment("check", "color", rc=1)

    def test_env_unmanaged_markers_and_shared_file(self):
        block = dict(id="one", type="config_block", path="~/example", body=["value=1"])
        self.config(block, dict(block, id="two", body=["value=2"]))
        path = self.home / "example"
        marker = "# ai-workbench:one BEGIN\nvalue=1\n# ai-workbench:one END\n"
        for text in (marker, marker * 2, marker.splitlines()[0]):
            path.write_text(text)
            before = snapshot(self.base)
            self.environment("apply", "one", rc=1)
            self.assertEqual(before, snapshot(self.base))
        path.write_text("original")
        self.environment("apply", "one", "two")
        self.environment("check", "one", "two")
        first, = self.backups()
        self.restore_env(first)
        self.assertEqual(path.read_text(), "original")
        path.unlink()
        self.environment("apply", "one")
        path.write_text(path.read_text() + "mine\n")
        self.restore_env(next(iter(set(self.backups()) - {first})))
        self.assertEqual(path.read_text(), "mine\n")

    def test_env_manifest_integrity_and_whole_batch_validation(self):
        block = dict(id="one", type="config_block", path="~/first", body=["value=1"])
        (self.home / "first").write_text("keep\n")
        self.config(block, dict(block, id="two", path="~/second"))
        self.environment("apply", "one", "two")
        backup, = self.backups()
        manifest = backup / "manifest.json"
        original = manifest.read_text()
        first = json.loads(original)["entries"][0]
        for change in (dict(kind="file"), dict(original_path=str(self.base / "outside")),
                       dict(backup_file="../outside"), dict(created_dirs=[str(self.base)]),
                       dict(block=dict(first["block"], previous_body="modified"))):
            data = json.loads(original)
            data["entries"][0].update(change)
            manifest.write_text(json.dumps(data))
            before = snapshot(self.base)
            for preview in (True, False):
                self.restore_env(backup, preview, rc=1)
            self.assertEqual(before, snapshot(self.base))
        manifest.write_text(original)
        backup_file = backup / first["backup_file"]
        backup_file.unlink()
        backup_file.symlink_to(self.home / "first")
        before = snapshot(self.base)
        self.restore_env(backup, rc=1)
        self.assertEqual(snapshot(self.base), before)
        backup_file.unlink()
        (backup / first["backup_file"]).write_text("broken")
        before = snapshot(self.base)
        self.restore_env(backup, rc=1)
        self.staged("env", "restore", "--backup", "../other", rc=1)
        self.assertEqual(before, snapshot(self.base))

    def test_env_conflicting_batch_retry_and_receipt_loss(self):
        block = dict(id="one", type="config_block", path="~/first", body=["value=1"])
        self.config(block, dict(block, id="two", path="~/second"))
        self.environment("apply", "one", "two")
        backup, = self.backups()
        receipt = backup.parent.parent / "state.json"
        saved = receipt.read_bytes()
        self.assertNotIn(b"value=1", saved)
        receipt.unlink()
        before = snapshot(self.base)
        self.assertIn("ownership", self.restore_env(backup, rc=1))
        self.assertEqual(before, snapshot(self.base))
        receipt.write_text("{")
        before = snapshot(self.base)
        self.environment("apply", "one", "two", rc=1)
        self.restore_env(backup, rc=1)
        self.assertEqual(before, snapshot(self.base))
        receipt.write_bytes(saved)
        first, second = self.home / "first", self.home / "second"
        applied = first.read_bytes()
        first.write_bytes(applied.replace(b"value=1", b"value=2"))
        before = snapshot(self.base)
        preview = self.restore_env(backup, preview=True, rc=1)
        self.assertIn("would restore", preview)
        self.assertIn("skipped", preview)
        self.assertEqual(before, snapshot(self.base))
        self.assertIn("restored", self.restore_env(backup, rc=1))
        self.assertFalse(second.exists())
        self.assertIn("value=2", first.read_text())
        first.write_bytes(applied)
        self.assertIn("skipped", self.restore_env(backup))
        self.assertFalse(first.exists())
        self.assertFalse(json.loads(receipt.read_bytes())["components"])

    def test_env_source_and_wheel_interop(self):
        profile = self.config(dict(id="block", type="config_block", path="~/example", body=["color=auto"]))
        source = self.base / "source"
        (source / "profiles").mkdir(parents=True)
        shutil.copyfile(release.HERE / "env.py", source / "env.py")
        shutil.copyfile(profile, source / "profiles/demo.json")

        def legacy(*args):
            return subprocess.run([sys.executable, "-IB", source / "env.py", *args],
                                  cwd=self.base, capture_output=True, check=True)

        legacy("apply", "--profile", "demo", "--only", "block")
        first, = self.backups()
        self.environment("check", "block")
        self.restore_env(first)
        self.assertFalse((self.home / "example").exists())
        self.environment("apply", "block")
        second, = set(self.backups()) - {first}
        legacy("check", "--profile", "demo", "--only", "block")
        legacy("restore", "--backup", second.name)
        self.assertFalse((self.home / "example").exists())
        self.environment("apply", "block")

    def inject_env(self, code, *args, rc):
        runner = ("import sys; sys.path.insert(0, sys.argv.pop(1)); import external_profile as ext\n"
                  + textwrap.dedent(code) + "\nsys.exit(ext.main())")
        result = subprocess.run([sys.executable, "-IB", "-c", runner, self.cli.HERE / "environment", *args],
                                cwd=self.base, capture_output=True, text=True)
        self.assertEqual(result.returncode, rc, result.stdout + result.stderr)
        return result.stdout

    def test_env_edits_between_backup_and_replace_or_unlink(self):
        profile = self.config(dict(id="block", type="config_block", path="~/settings", body=["managed"]))
        target = self.home / "settings"
        edit = """
            from pathlib import Path
            original = ext.env.require_unchanged
            def changed(fd, name, expected):
                with (Path.home() / name).open("a") as stream:
                    stream.write("edited\\n")
                original(fd, name, expected)
            ext.env.require_unchanged = changed
        """
        target.write_text("mine\n")
        self.inject_env(edit, "apply", "--profile-file", profile, "--only", "block", rc=1)
        self.assertEqual(target.read_text(), "mine\nedited\n")
        for existed in (True, False):
            if not existed:
                target.unlink()
            previous = set(self.backups())
            self.environment("apply", "block")
            backup, = set(self.backups()) - previous
            original = target.read_text()
            self.assertIn("failed", self.inject_env(edit, "restore", "--backup", backup.name, rc=1))
            self.assertEqual(target.read_text(), original + "edited\n")
            self.restore_env(backup)
            self.assertEqual(target.read_text(), ("mine\nedited\n" if existed else "") + "edited\n")

    def test_env_interruption_on_both_sides_of_replacement(self):
        profile = self.config(dict(id="color", type="config_block", path="~/example", body=["color=auto"]))
        path = self.home / "example"
        path.write_text("theme=dark\n")

        def crash(where, *args):
            self.inject_env("def stop(*a, **kw): raise SystemExit(73)\n" + where, *args, rc=73)

        apply = ["apply", "--profile-file", profile, "--only", "color"]
        crash("ext.prepare_apply = stop", *apply)
        crash("ext.env.require_unchanged = stop", *apply)
        self.assertEqual(path.read_text(), "theme=dark\n")
        # Let the retry clear the pre-replace journal and stop after the actual write.
        after = "finish = ext.finish\next.finish = lambda state, written=True: stop() if written else finish(state, False)"
        crash(after, *apply)
        self.assertIn("color=auto", path.read_text())
        before = snapshot(self.base)
        self.environment("check", "color", rc=1)
        self.assertEqual(snapshot(self.base), before)
        saved = path.read_bytes()
        path.write_text("edited\n")
        self.environment("apply", "color", rc=1)
        self.assertEqual(path.read_text(), "edited\n")
        path.write_bytes(saved)
        backup = self.backups()[-1]
        manifest = backup / "manifest.json"
        original = manifest.read_bytes()
        manifest.write_text("{}")
        self.environment("apply", "color", rc=1)
        manifest.write_bytes(original)
        self.assertIn("recovered", self.environment("apply", "color"))
        self.environment("check", "color")
        crash("ext.env.require_unchanged = stop", "restore", "--backup", backup.name)
        self.assertEqual(path.read_bytes(), saved)
        crash(after, "restore", "--backup", backup.name)
        self.assertEqual(path.read_text(), "theme=dark\n")
        self.assertIn("recovered", self.restore_env(backup))
        self.environment("apply", "color")

    def test_env_pinned_runtime(self):
        source = self.catalog["environment"]
        self.assertFalse(source["dirty"])
        self.assertEqual(set(source["files"]), {"env.py", "external_profile.py"})
        for name in source["files"]:
            path = self.cli.HERE / "environment" / name
            contents = path.read_bytes()
            try:
                path.write_text("raise SystemExit(42)")
                result = self.staged("env", "restore", "--backup", "invalid", rc=1)
                self.assertIn("modified environment", result.stderr)
            finally:
                path.write_bytes(contents)

    def test_knowledge_checkout_and_source_interop(self):
        (self.root / "AGENTS.md").write_text("See " + DECL)
        self.seed_knowledge(self.root)
        sub = self.root / "sub"
        sub.mkdir()
        # Neither cwd nor a caller-supplied PYTHONPATH may supply the engine.
        (sub / "project_knowledge.py").write_text("raise SystemExit(42)")
        opts = ("--project", "garden", "--owner", "alice", "--personal", "AGENTS.md")
        before = snapshot(self.base)
        plan = self.knowledge("plan", *opts, cwd=sub, PYTHONPATH=str(sub))
        self.assertEqual((plan["revision"], plan["checkout"]), (0, str(self.root)))
        self.assertEqual(snapshot(self.base), before)
        source = [sys.executable, "-EB", release.HERE / "knowledge_binding.py"]
        subprocess.run([*source, "apply", *opts, "--revision", "0"], cwd=sub, check=True, capture_output=True)
        linked = self.base / "linked"
        git(self.root, "worktree", "add", "-q", "--detach", linked)
        (linked / SOURCE).write_text(AUTH.replace("The gateway", "Another gateway"))
        original = snapshot(self.base)
        item, = self.knowledge("discover", cwd=sub)["items"]
        read = self.knowledge("read", *IDENTITY, "--cwd", linked)
        self.assertIn("Another gateway", read["content"]["Conclusion"])
        self.assertEqual(self.knowledge("read", *IDENTITY, "--revision", item["revision"],
                                        cwd=linked, rc=1)["status"], "revision_changed")
        self.assertEqual(self.knowledge("read", *IDENTITY, "--max-bytes", "1", rc=1)["status"], "incomplete")
        self.assertEqual(snapshot(self.base), original)
        self.knowledge("disable", cwd=sub)
        result = subprocess.check_output([*source, "resolve"], cwd=linked)
        self.assertEqual(json.loads(result)["status"], "not_configured")

    def test_knowledge_team_binding_and_private_drafts(self):
        shared, drafts = self.base / "private source", self.base / "drafts"
        for path in (shared, drafts):
            path.mkdir(mode=0o700)
        self.seed_knowledge(shared)
        clone = self.base / "clone"
        git(self.root, "clone", "-q", ".", clone)
        opts = ("--project", "garden", "--owner", "alice", "--team", shared)
        initial = snapshot(self.root)
        self.knowledge("apply", *opts, "--revision", "0")
        self.assertEqual(self.knowledge("resolve", cwd=clone)["status"], "not_configured")
        note = json.dumps(dict(finding="case", conclusion="check", evidence="routes.py:1"))
        capture = ("capture", "--entrypoint", "public", "--event", "probe")
        self.assertEqual(self.knowledge(*capture, stdin=note, rc=1)["status"], "denied")
        self.assertFalse(snapshot(drafts))
        self.knowledge("apply", *opts, "--drafts", drafts, "--revision", "1")
        self.assertEqual(self.knowledge(*capture, stdin=note)["status"], "created")
        self.assertEqual(self.knowledge(*capture, stdin=note)["status"], "unchanged")
        item, = self.knowledge("discover", "--dimension", "SECURITY")["items"]
        target = (*IDENTITY, "--revision", item["revision"], "--entrypoint", "public")
        check = ("check", *target, "--environment", "test")
        self.assertEqual(self.knowledge(*check)["applicability"], "unverified")
        check += ("--evidence", '{"gateway":"enabled"}')
        self.assertTrue(self.knowledge(*check)["reusable"])
        self.assertTrue(self.knowledge("feedback", *target, stdin=note)["written"])
        self.assertEqual(self.knowledge(*check)["applicability"], "conflict")
        saved = snapshot(drafts)
        revision = self.knowledge("disable")["revision"]
        self.assertFalse(self.knowledge(*capture, stdin=note, rc=1)["written"])
        self.assertEqual(self.knowledge("restore", "--revision", "1", rc=1)["status"], "conflict")
        self.knowledge("restore", "--revision", str(revision))
        self.assertEqual(self.knowledge("resolve")["drafts"], str(drafts))
        self.assertEqual(snapshot(drafts), saved)
        self.assertEqual(snapshot(self.root), initial)

    def test_knowledge_scope_and_payload(self):
        help_text = self.staged("knowledge", "apply", "--help").stdout
        self.assertIn("aiwb-tools knowledge apply", help_text)
        self.assertIn("--personal", help_text)
        self.assertIn("--team", help_text)
        self.staged("knowledge", "maintain", rc=2)
        self.staged("knowledge", "apply", "--project", "garden", rc=2)
        engine = self.cli.HERE / "context/knowledge_binding.py"
        self.addCleanup(engine.write_bytes, engine.read_bytes())
        engine.write_text("raise SystemExit(42)")
        self.assertIn("modified context", self.staged("knowledge", "resolve", rc=1).stderr)
        for field in ("mapping", "files"):
            del self.catalog["context"][field][engine.name]
        with self.assertRaisesRegex(ValueError, "invalid context manifest"):
            self.cli.validate(self.catalog, VERSION, lambda path: (self.cli.HERE / path).read_bytes())
        self.assertFalse((self.home / ".local").exists())

    def test_pinned_context_resources(self):
        context = self.catalog["context"]
        self.assertFalse(context["dirty"])
        self.assertEqual(set(context["files"]), set(release.CONTEXT_FILES))
        renderer = self.cli.HERE / "context/project_context.py"
        original = renderer.read_bytes()
        self.assertEqual(original, (release.HERE / renderer.name).read_bytes())
        self.addCleanup(renderer.write_bytes, original)
        renderer.write_bytes(b"raise SystemExit(0)")
        self.assertIn("modified context", self.context("install", rc=1))
        renderer.unlink()
        self.context("install", rc=1)
        self.assertFalse((self.home / ".local").exists())

    def test_context_refuses_unsafe_inputs(self):
        self.context("install", "--version", "other", rc=2)
        self.context("rollback", rc=2)
        self.context("rollback", "--version", "../escape", rc=2)
        bad = self.base / "python"
        bad.write_text("#!/bin/sh\nexit 1\n")
        bad.chmod(0o755)
        self.assertIn("durable", self.context("install", "--python", bad, rc=1, UV_CACHE_DIR=str(self.base)))
        self.assertIn("TOML", self.context("install", "--python", bad, rc=1))
        entry = self.home / ".local/bin/setup-aiwb-context"
        self.assertFalse(entry.exists())
        entry.parent.mkdir(parents=True)
        entry.write_text("user owned")
        self.assertIn("takeover", self.context("install", rc=1))
        self.assertEqual(entry.read_text(), "user owned")

    def test_context_from_project_keeps_installer_and_project_separate(self):
        initial = snapshot(self.root)
        self.assertIn("missing", self.context("check", rc=1))
        if sys.version_info < (3, 11):
            # The portability job runs without tomli in its isolated HOME.
            probe = subprocess.run([os.path.realpath(sys.executable), "-EB", "-c", "import tomli"],
                                   cwd=self.base, capture_output=True)
            if probe.returncode:
                self.assertIn("TOML", self.context("install", rc=1))
                self.assertEqual(initial, snapshot(self.root))
                return
        self.context("install", "--python", sys.executable)
        status = self.context("check", "--version", VERSION)
        self.assertEqual(status["source_commit"], self.revision)
        self.assertFalse(status["source_dirty"])
        self.assertIsNone(status["previous"])
        self.assertIn("no previous", self.context("rollback", "--version", VERSION, rc=1))
        self.assertIn("requested", self.context("check", "--version", "other", rc=1))
        release_dir = Path(status["root"])
        files = snapshot(release_dir.parent)
        self.context("install", "--python", self.base / "missing", rc=1)
        self.context("install", "--python", shutil.which("false"), rc=1)
        self.assertEqual(snapshot(release_dir.parent), files)
        self.context("check")
        (release_dir / "context_io.py").unlink()
        self.context("check", rc=1)
        self.context("install", rc=1)
        self.assertEqual(initial, snapshot(self.root))

    def test_lifecycle(self):
        initial = snapshot(self.base)
        self.assertIn(self.revision, self.invoke("plan"))
        self.assertIn("missing", self.invoke("check", rc=1))
        self.assertEqual(initial, snapshot(self.base))
        before = snapshot(self.root)
        self.invoke("apply")
        for path, src in self.catalog["packages"][SKILL]["mapping"].items():
            self.assertEqual((self.alias / path).read_bytes(), (release.ROOT / src).read_bytes())
        installed = snapshot(self.base)
        stamp = self.receipt.stat().st_mtime_ns
        self.assertIn("unchanged", self.invoke("apply"))
        self.assertIn("verified", self.invoke("check"))
        self.assertIn("would remove", self.invoke("remove", "--dry-run"))
        self.assertEqual(installed, snapshot(self.base))
        self.assertEqual(stamp, self.receipt.stat().st_mtime_ns)
        self.invoke("remove")
        self.assertEqual(before, snapshot(self.root))
        self.assertFalse(self.receipt.exists())

    def test_cli_contract(self):
        commands = {
            "skills": "list plan apply check remove update rollback",
            "context": "install check rollback",
            "knowledge": "plan apply resolve discover read check disable restore capture feedback",
            "env": "plan apply check restore",
        }
        initial = snapshot(self.base)
        self.assertEqual(self.staged("--version").stdout, f"{NAME} {VERSION}\n")
        root_help = self.staged("--help").stdout
        for group, actions in commands.items():
            with self.subTest(group=group):
                self.assertIn(group, root_help)
                help_text = self.staged(group, "--help").stdout
                for action in actions.split():
                    self.assertIn(action, help_text)
                error = self.staged(group, rc=2)
                self.assertEqual(error.stdout, "")
                self.assertIn("usage:", error.stderr)
        error = self.staged("skills", "check", "--only", SKILL, rc=1)
        self.assertIn("BLOCKED:", error.stderr)
        self.assertIn("PREVIEW", self.staged("skills", "plan", "--only", SKILL).stdout)
        response = self.staged("knowledge", "resolve")
        self.assertEqual(json.loads(response.stdout)["status"], "not_configured")
        self.assertEqual(response.stderr, "")
        self.assertEqual(initial, snapshot(self.base))

    def test_target_and_selection(self):
        child = self.root / "sub"
        child.mkdir()
        self.root = child
        self.blocked("plan", "apply")
        self.root = self.home
        self.blocked("apply")
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.cli.main(["skills", "apply"])

    def test_unmanaged_even_if_identical_and_tracked_missing(self):
        shutil.copytree(self.cli.HERE / "skills" / SKILL, self.package)
        self.blocked("plan", "apply", "remove")
        git(self.root, "add", "-f", ".agents")
        shutil.rmtree(self.package)
        self.blocked("apply")

    def test_parent_link_and_global_collision(self):
        (self.root / ".claude").symlink_to(self.home)
        self.blocked("apply")
        (self.root / ".claude").unlink()
        (self.home / self.cli.SLOT / SKILL).mkdir(parents=True)
        self.blocked("apply", "plan")

    def test_drift_and_broken_alias(self):
        self.invoke("apply")
        body = self.package / "SKILL.md"
        body.write_text("user edit")
        self.blocked("check", "apply", "remove")
        body.unlink()
        self.blocked("check", "remove")
        body.write_bytes((self.cli.HERE / "skills/test-design/SKILL.md").read_bytes())
        self.alias.unlink()
        self.alias.symlink_to("dangling")
        self.blocked("apply", "remove", "check")

    def test_other_manager_and_unrelated_files(self):
        self.alias.parent.mkdir(parents=True)
        other = self.alias.parent / "other"
        other.write_text("preserve")
        self.invoke("apply")
        original = self.alias.rename(self.root / "saved")
        self.alias.symlink_to(self.unit.link)
        self.blocked("apply", "check", "remove")
        self.alias.unlink()
        original.rename(self.alias)
        self.invoke("remove")
        self.assertEqual(other.read_text(), "preserve")

    def test_record_and_extra_resource(self):
        self.invoke("apply")
        extra = self.package / "custom"
        extra.write_text("extra")
        self.blocked("check", "remove")
        extra.unlink()
        self.receipt.write_text("{}")
        self.blocked("apply", "remove", "check")

    def test_interrupted_apply_and_remove_retry(self):
        before = snapshot(self.root)
        with patch.object(os, "link", side_effect=OSError("interrupt")):
            self.assertIn("interrupt", self.invoke("apply", rc=1))
        self.assertIn("installing", self.invoke("check", rc=1))
        self.invoke("apply")
        self.invoke("check")
        original = Path.unlink

        def interrupt(path, *args, **kwargs):
            if path.name == "openai.yaml":
                raise OSError("interrupt")
            original(path, *args, **kwargs)

        with patch.object(Path, "unlink", interrupt):
            self.assertIn("interrupt", self.invoke("remove", rc=1))
        self.blocked("apply", "check")
        self.invoke("remove")
        self.assertEqual(before, snapshot(self.root))

    def test_tampered_distribution(self):
        file = self.cli.HERE / "skills/test-design/SKILL.md"
        saved = file.read_bytes()
        self.addCleanup(file.write_bytes, saved)
        file.write_bytes(b"changed")
        self.blocked("apply", "plan")

    def reference(self):
        entry = self.root / self.cli.SLOT / "writing-for-agents"
        entry.mkdir(parents=True)
        body = entry / "SKILL.md"
        body.write_text("pinned upstream")
        self.catalog["references"][entry.name]["tree_digest"] = self.cli._tree.tree_id(entry).hex()
        override = patch.object(self.cli, "resources", return_value=self.catalog)
        override.start()
        self.addCleanup(override.stop)
        return body

    def legacy(self):
        # An actual byte change is required even if both releases ship
        # identical Skill text. Release smoke separately uses the PyPI CLI.
        package = self.catalog["packages"][SKILL]
        contents = {name: (self.cli.HERE / "skills" / SKILL / name).read_bytes() + b"\nold\n"
                    for name in package["files"]}
        old = dict(release.LEGACY, files={p: sha(b) for p, b in contents.items()})
        override = patch.object(self.cli, "LEGACY", old)
        override.start()
        self.addCleanup(override.stop)
        unit = self.cli.Installation(self.root, old)
        self.assertIsNone(unit.inspect())
        unit.apply(None, {}, contents)
        return unit

    def test_independent_lesson_skills(self):
        names = {"reflect-bug", "review-lessons"}
        packages = self.catalog["packages"]
        self.assertEqual(set(packages), {SKILL, "deliver-spec", "self-test-report", "writing-docs"} | names)
        listing = self.staged("skills", "list").stdout
        self.assertEqual([line.split()[0] for line in listing.splitlines()], sorted(packages))
        original = snapshot(self.root)
        for name in sorted(names):
            with self.subTest(name=name):
                package = packages[name]
                self.assertEqual(package["install_with"], [])
                self.assertEqual(package["depends_on"], [])
                self.assertEqual(package["mapping"]["agents/openai.yaml"], f"skills/{name}/clients/openai.yaml")
                before = snapshot(self.base)
                self.assertIn("PREVIEW", self.invoke("plan", name=name))
                self.assertEqual(before, snapshot(self.base))
                self.invoke("apply", name=name)
                installed = self.package.parent / name
                self.assertEqual(set(installed.parent.iterdir()), {installed})
                self.assertEqual(os.readlink(self.alias.parent / name), f"../../.agents/skills/{name}")
                self.assertIn("disable-model-invocation: true", (installed / "SKILL.md").read_text())
                self.assertIn("allow_implicit_invocation: false", (installed / "agents/openai.yaml").read_text())
                if name == "reflect-bug":
                    self.assertTrue((installed / "references/lesson.md").read_bytes())
                before = snapshot(self.base)
                self.assertIn("unchanged", self.invoke("apply", name=name))
                self.invoke("check", name=name)
                self.invoke("remove", "--dry-run", name=name)
                self.assertEqual(before, snapshot(self.base))
                self.invoke("remove", name=name)
                self.assertEqual(original, snapshot(self.root))

    def test_lesson_batch_conflict_and_selective_remove(self):
        extra = ("--only", "review-lessons")
        alias = self.alias.parent / "review-lessons"
        alias.parent.mkdir(parents=True)
        alias.write_text("unmanaged")
        before = snapshot(self.base)
        self.invoke("apply", *extra, name="reflect-bug", rc=1)
        self.assertEqual(before, snapshot(self.base))
        alias.unlink()
        self.invoke("apply", *extra, name="reflect-bug")
        self.invoke("remove", name="reflect-bug")
        self.invoke("check", name="review-lessons")
        self.assertFalse((self.package.parent / "reflect-bug").exists())
        (alias / "SKILL.md").write_text("user edits")
        before = snapshot(self.base)
        self.invoke("remove", name="review-lessons", rc=1)
        self.assertEqual(before, snapshot(self.base))

    def test_graph(self):
        packages = self.catalog["packages"]
        self.assertEqual(self.cli.closure(packages, [SKILL]), {SKILL})
        self.assertEqual(self.cli.closure(packages, ["deliver-spec"]),
                         {"deliver-spec", "writing-docs", "self-test-report", SKILL})
        self.assertEqual(set(self.catalog["references"]), {"writing-for-agents"})
        self.invoke("apply", "--only", "unknown", rc=1)
        for child in ("unknown", "deliver-spec"):
            packages[SKILL]["install_with"] = [child]
            with self.assertRaises(ValueError):
                self.cli.closure(packages, ["deliver-spec"])
        self.assertFalse(self.package.exists())

    def previous_catalog(self, number):
        # The release harness also verifies the real wheels, including earlier 0.x.
        pin = release.RELEASES[number]
        old = dict(version=number, revision=pin.revision, **self.cli.historical_skills(number))
        if release.version_tuple(number) >= (0, 5, 0):
            old.update(context=self.catalog["context"], environment=self.catalog["environment"])
        self.assertEqual(sha(self.cli.encoded(old)), pin.manifest_sha)
        return old

    def previous_selection(self, *roots, number="0.2.0"):
        old = self.previous_catalog(number)
        if set(roots) != {SKILL}:
            pin = old["references"]["writing-for-agents"]
            ref = self.root / self.cli.SLOT / "writing-for-agents"
            ref.mkdir(parents=True)
            mock = patch.object(self.cli._tree, "tree_id", return_value=bytes.fromhex(pin["tree_digest"]))
            mock.start()
            self.addCleanup(mock.stop)
        with redirect_stdout(io.StringIO()):
            self.cli.Project(self.root, old).run("apply", set(roots), False)
        return old

    def test_patch_upgrade_preserves_previous_migration(self):
        original = self.previous_selection(SKILL)
        stable = self.previous_catalog("1.0.0")
        path = self.receipt.parent / "selection.json"
        before = path.read_bytes()
        with redirect_stdout(io.StringIO()):
            self.cli.Project(self.root, stable).run("update", {SKILL}, False)
        migrated = path.read_bytes()
        key = json.loads(migrated)["migration"]
        backup = self.receipt.parent / "backups" / (key + ".json")
        data = backup.read_bytes()
        backup.write_bytes(b"damaged")
        self.blocked("plan", "update")
        backup.write_bytes(data)
        self.assertIn("upgrade available from 1.0.0", self.invoke("plan"))
        self.invoke("update")
        self.invoke("check")
        backup.unlink()
        self.blocked("rollback")
        backup.write_bytes(data)
        self.invoke("rollback")
        self.assertEqual(path.read_bytes(), migrated)
        with redirect_stdout(io.StringIO()):
            self.cli.Project(self.root, stable).run("rollback", {SKILL}, False)
            self.assertEqual(path.read_bytes(), before)
            self.assertEqual(self.cli.Project(self.root, original).run("check", {SKILL}, False), "verified")

    def test_patch_upgrade_from_fresh_stable_install(self):
        old = self.previous_selection("deliver-spec", SKILL, number="1.0.0")
        extra = ("--only", "deliver-spec")
        self.blocked("update")
        self.invoke("update", *extra)
        self.invoke("check", *extra)
        self.invoke("rollback", *extra)
        with redirect_stdout(io.StringIO()):
            self.assertEqual(self.cli.Project(self.root, old).run("check", {SKILL, "deliver-spec"}, False), "verified")

    def change_fixture(self, mutate):
        """Isolated target resources. Leave the published pins and the shared test stage alone."""
        root = self.base / "changed-wheel" / "aiwb_tools"
        shutil.copytree(self.cli.HERE.parent, root.parent)
        manifest = json.loads((root / "source.json").read_bytes())
        mutate(manifest, root / "skills")
        (root / "source.json").write_bytes(self.cli.encoded(manifest))
        from aiwb_tools import changes
        for module in (self.cli, changes):
            here = patch.object(module, "HERE", root)
            here.start()
            self.addCleanup(here.stop)

    @staticmethod
    def revised_template(manifest, root):
        pkg = manifest["packages"][SKILL]
        for path in ("assets/design-template.md", "SKILL.md"):
            file = root / SKILL / path
            file.write_bytes(file.read_bytes() + b"\nRevision for upgrade test.\n")
            pkg["files"][path] = sha(file.read_bytes())

    def confirmed(self, action, *args, name=SKILL):
        before = snapshot(self.base)
        preview = self.invoke(action, "--dry-run", *args, name=name)
        self.assertIn("PREVIEW", preview)
        self.assertEqual(before, snapshot(self.base))
        key, = [line[8:] for line in preview.splitlines() if line.startswith("plan_id=")]
        self.assertEqual(len(key), 64)
        return ("--accept-plan", key)

    def test_changed_files_require_exact_preview_and_restore(self):
        self.previous_selection(SKILL, number="1.0.2")
        installed = snapshot(self.root)
        retained = [self.alias, self.package, self.package / "agents/openai.yaml"]
        identities = [self.cli.identity(p) for p in retained]
        self.change_fixture(self.revised_template)
        before = snapshot(self.base)
        self.assertIn("modify .agents/skills/test-design/assets/design-template.md", self.invoke("plan"))
        confirm = self.confirmed("update")
        self.assertIn("accept-plan", self.invoke("update", rc=1))
        self.invoke("update", "--accept-plan", "0" * 64, rc=1)
        self.assertEqual(self.staged("skills", "update", "--only", SKILL, "--accept-plan", "bad", rc=2).returncode, 2)
        self.invoke("apply", rc=1)
        self.assertEqual(snapshot(self.base), before)
        path = self.package / "SKILL.md"
        saved = path.read_bytes()
        path.write_bytes(b"user edit")
        self.invoke("update", *confirm, rc=1)
        self.assertEqual(path.read_bytes(), b"user edit")
        path.write_bytes(saved)
        self.invoke("update", *confirm)
        self.invoke("check")
        self.assertIn(b"Revision for upgrade test", path.read_bytes())
        after = snapshot(self.base)
        self.assertIn("unchanged", self.invoke("update"))
        self.invoke("rollback", *confirm, rc=1)
        self.assertEqual(snapshot(self.base), after)
        rollback = self.confirmed("rollback")
        path.write_bytes(b"user edit")
        self.invoke("rollback", *rollback, rc=1)
        self.assertEqual(path.read_bytes(), b"user edit")
        path.write_bytes(saved + b"\nRevision for upgrade test.\n")
        self.invoke("rollback", *rollback)
        self.assertEqual(installed, snapshot(self.root))
        self.assertEqual(identities, [self.cli.identity(p) for p in retained])

    def test_change_mapping_add_remove_and_preserve_history(self):
        old = self.previous_selection(SKILL, number="0.5.0")
        steps = [self.previous_catalog(n) for n in ("1.0.0", "1.0.1", "1.0.2")]
        with redirect_stdout(io.StringIO()):
            for c in steps:
                self.cli.Project(self.root, c).run("update", {SKILL}, False)

        def relocate(manifest, root):
            pkg = manifest["packages"][SKILL]
            old, new = "assets/design-template.md", "templates/v2/design.md"
            pkg["files"][new] = pkg["files"].pop(old)
            pkg["mapping"][new] = pkg["mapping"].pop(old)
            pkg["mapping"]["agents/openai.yaml"] = "skills/test-design/clients/new.yaml"
            (root / SKILL / new).parent.mkdir(parents=True)
            (root / SKILL / old).rename(root / SKILL / new)

        self.change_fixture(relocate)
        before = snapshot(self.root)
        plan = self.invoke("plan")
        for action in ("remap", "add", "remove"):
            self.assertIn(action + " .agents/skills/test-design/", plan)
        self.invoke("update", *self.confirmed("update"))
        self.assertFalse((self.package / "assets").exists())
        self.assertTrue((self.package / "templates/v2/design.md").is_file())
        self.invoke("check")
        self.invoke("rollback", *self.confirmed("rollback"))
        self.assertEqual(snapshot(self.root), before)
        with redirect_stdout(io.StringIO()):
            for c in reversed(steps):
                project = self.cli.Project(self.root, c)
                project.run("check", {SKILL}, False)
                project.run("rollback", {SKILL}, False)
            self.cli.Project(self.root, old).run("remove", {SKILL}, False)

    def test_change_group_preserves_explicit_root_and_reference(self):
        self.previous_selection("deliver-spec", SKILL, number="1.0.2")
        extra = ("--only", "deliver-spec")
        before = snapshot(self.root)

        def shrink(manifest, root):
            manifest["packages"]["deliver-spec"]["install_with"] = []

        self.change_fixture(shrink)
        self.invoke("update", "--dry-run", rc=1)
        self.invoke("update", *extra, *self.confirmed("update", *extra))
        self.invoke("check", *extra)
        self.assertTrue(self.package.is_dir())
        self.assertFalse((self.package.parent / "self-test-report").exists())
        self.invoke("rollback", *extra, *self.confirmed("rollback", *extra))
        self.assertEqual(snapshot(self.root), before)

    def test_change_reference_pin_by_direction(self):
        self.previous_selection("deliver-spec", number="1.0.2")
        pin = self.catalog["references"]["writing-for-agents"]
        def repin(manifest, root):
            manifest["references"]["writing-for-agents"]["tree_digest"] = "a" * 40
        self.change_fixture(repin)
        before = snapshot(self.base)
        self.assertIn("reference differs", self.invoke("update", "--dry-run", name="deliver-spec", rc=1))
        self.assertEqual(before, snapshot(self.base))
        with patch.object(self.cli._tree, "tree_id", return_value=bytes.fromhex("a" * 40)):
            self.invoke("update", *self.confirmed("update", name="deliver-spec"), name="deliver-spec")
            self.assertIn(pin["tree_digest"], self.invoke("rollback", "--dry-run", name="deliver-spec", rc=1))
        self.invoke("rollback", *self.confirmed("rollback", name="deliver-spec"), name="deliver-spec")
        self.assertTrue((self.package.parent / "writing-for-agents").exists())

    def test_expanded_catalog_preserves_previous_selection_and_rollback(self):
        old = self.previous_selection(SKILL, number="1.1.0")
        before = snapshot(self.base)
        files = {p: p.lstat().st_ino for p in [self.alias, self.package, *self.package.rglob("*")]}
        self.invoke("update", "--only", "reflect-bug", rc=1)
        self.assertNotIn("plan_id=", self.invoke("update", "--dry-run"))
        self.assertEqual(before, snapshot(self.base))
        self.invoke("update")
        self.assertEqual(set(self.package.parent.iterdir()), {self.package})
        self.assertEqual(set(self.alias.parent.iterdir()), {self.alias})
        self.assertEqual({p.name for p in self.receipt.parent.glob("*.json")}, {"selection.json", SKILL + ".json"})
        self.assertEqual(files, {p: p.lstat().st_ino for p in files})
        migrated = snapshot(self.base)
        self.assertIn("unchanged", self.invoke("update"))
        self.invoke("apply", name="reflect-bug")
        self.invoke("check", "--only", "reflect-bug")
        with_extra = snapshot(self.base)
        for args in (("--dry-run",), ("--only", "reflect-bug")):
            self.assertIn("remove --only reflect-bug", self.invoke("rollback", *args, rc=1))
            self.assertEqual(with_extra, snapshot(self.base))
        self.invoke("remove", name="reflect-bug")
        self.assertEqual(migrated, snapshot(self.base))
        self.assertNotIn("plan_id=", self.invoke("rollback", "--dry-run"))
        self.invoke("rollback")
        self.assertEqual(files, {p: p.lstat().st_ino for p in files})
        with redirect_stdout(io.StringIO()):
            self.assertEqual(self.cli.Project(self.root, old).run("check", {SKILL}, False), "verified")

    def test_change_unselected_skill_still_receipt_only(self):
        self.previous_selection(SKILL, number="1.0.2")
        def other(manifest, root):
            manifest["packages"]["deliver-spec"]["install_with"] = []
        self.change_fixture(other)
        self.assertNotIn("plan_id=", self.invoke("update", "--dry-run"))
        self.invoke("update")
        self.invoke("rollback")

    def test_change_cross_project_and_preflight_failures(self):
        old = self.previous_selection(SKILL, number="1.0.2")
        other = self.base / "other"
        other.mkdir()
        git(other, "init", "-q")
        with redirect_stdout(io.StringIO()):
            self.cli.Project(other, old).run("apply", {SKILL}, False)
        self.change_fixture(self.revised_template)
        confirm = self.confirmed("update")
        before = snapshot(self.base)
        self.invoke("update", "--project", str(other), *confirm, rc=1)
        with patch.object(self.cli.io, "atomic_write", side_effect=OSError("out of space")):
            self.assertIn("out of space", self.invoke("update", *confirm, rc=1))
        self.assertEqual(snapshot(self.base), before)
        with redirect_stdout(io.StringIO()):
            self.assertEqual(self.cli.Project(self.root, old).run("check", {SKILL}, False), "verified")
        self.invoke("update", *confirm)
        key = json.loads((self.receipt.parent / "selection.json").read_bytes())["migration"]
        backup = self.receipt.parent / "backups" / (key + ".json")
        backup.write_bytes(b"damaged")
        self.blocked("rollback", "update")

    def test_change_conflicts_never_write(self):
        self.previous_selection(SKILL, number="1.0.2")
        self.change_fixture(self.revised_template)
        git(self.root, "add", "-f", ".agents")
        self.blocked("plan", "update")
        git(self.root, "rm", "-qr", "--cached", ".agents")
        self.alias.unlink()
        self.alias.symlink_to("other")
        self.blocked("plan", "update")

    def test_change_invalid_mapping(self):
        self.previous_selection(SKILL, number="1.0.2")

        def escape(manifest, root):
            manifest["packages"][SKILL]["mapping"]["SKILL.md"] = "skills/test-design/../foreign"

        self.change_fixture(escape)
        self.blocked("plan", "update")

    def test_change_expand_group_requires_reference_and_empty_slot(self):
        self.previous_selection(SKILL, number="1.0.2")
        def expand(manifest, root):
            manifest["packages"][SKILL]["install_with"] = ["writing-docs"]
        self.change_fixture(expand)
        self.blocked("plan", "update")
        ref = "writing-for-agents"
        (self.package.parent / ref).mkdir()
        pin = self.catalog["references"][ref]
        tree = patch.object(self.cli._tree, "tree_id", return_value=bytes.fromhex(pin["tree_digest"]))
        tree.start()
        self.addCleanup(tree.stop)
        before = snapshot(self.root)
        extra = self.package.parent / "writing-docs"
        extra.mkdir()
        self.blocked("plan", "update")
        extra.rmdir()
        self.invoke("update", *self.confirmed("update"))
        self.invoke("check")
        self.assertTrue(extra.is_dir())
        self.invoke("rollback", *self.confirmed("rollback"))
        self.assertEqual(snapshot(self.root), before)

    def test_change_interruption_detects_pending_edit(self):
        self.previous_selection(SKILL, number="1.0.2")
        self.change_fixture(self.revised_template)
        from aiwb_tools import changes
        confirm = self.confirmed("update")
        with patch.object(changes, "change_node", side_effect=OSError("interrupted")):
            self.invoke("update", *confirm, rc=1)
        path = self.package / "SKILL.md"
        saved = path.read_bytes()
        path.write_text("user edit")
        before = snapshot(self.base)
        self.invoke("update", "--dry-run", rc=1)
        self.invoke("update", *confirm, rc=1)
        self.assertEqual(snapshot(self.base), before)
        path.write_bytes(saved)
        self.assertEqual(confirm, self.confirmed("update"))
        self.invoke("update", *confirm)
        self.invoke("check")

    def test_change_interrupt_each_checkpoint(self):
        self.previous_selection("deliver-spec", number="1.0.2")

        def drop(manifest, root):
            self.revised_template(manifest, root)
            manifest["packages"]["deliver-spec"]["install_with"] = [SKILL]

        self.change_fixture(drop)
        from aiwb_tools import changes
        before = snapshot(self.root)
        for verb in ("update", "rollback"):
            confirm = self.confirmed(verb, name="deliver-spec")
            for function, kind in (("change_node", "file"), ("change_node", "alias"), ("write_receipt", "receipt")):
                original = getattr(changes, function)
                def interrupt(*args):
                    original(*args)
                    if kind == "receipt" or (kind == "alias") == args[2].startswith(".claude/"):
                        raise OSError("injected stop")
                with patch.object(changes, function, interrupt):
                    self.assertIn("injected stop", self.invoke(verb, *confirm, name="deliver-spec", rc=1))
                self.invoke("check", name="deliver-spec", rc=1)
                self.invoke(verb, "--accept-plan", "0" * 64, name="deliver-spec", rc=1)
            self.invoke(verb, *confirm, name="deliver-spec")
        self.assertEqual(snapshot(self.root), before)

    def test_latest_patch_keeps_all_earlier_backups(self):
        roots = {SKILL}
        original = self.previous_selection(SKILL, number="0.5.0")
        path = self.receipt.parent / "selection.json"
        steps = []
        with redirect_stdout(io.StringIO()):
            for version in ("1.0.0", "1.0.1"):
                target = self.previous_catalog(version)
                steps.append((target, path.read_bytes(), self.receipt.read_bytes()))
                self.cli.Project(self.root, target).run("update", roots, False)
        saved = snapshot(self.root)
        first = json.loads(steps[1][1])["migration"]
        backup = path.parent / "backups" / (first + ".json")
        data = backup.read_bytes()
        backup.unlink()
        self.blocked("plan", "update")
        backup.write_bytes(data)
        self.assertIn("1.0.1", self.invoke("plan"))
        steps.append((self.catalog, path.read_bytes(), self.receipt.read_bytes()))
        self.invoke("update")
        self.invoke("check")
        backup.write_bytes(b"damaged")
        self.blocked("update", "rollback")
        backup.write_bytes(data)
        with redirect_stdout(io.StringIO()):
            for target, selection, receipt in reversed(steps):
                self.cli.Project(self.root, target).run("check", roots, False)
                self.cli.Project(self.root, target).run("rollback", roots, False)
                self.assertEqual((path.read_bytes(), self.receipt.read_bytes()), (selection, receipt))
                self.assertEqual(snapshot(self.root), saved)
            self.cli.Project(self.root, original).run("check", roots, False)
            self.cli.Project(self.root, original).run("remove", roots, False)
        self.assertFalse(self.package.exists())

    def test_nested_migration_requires_original_legacy_files(self):
        self.legacy()
        with redirect_stdout(io.StringIO()):
            for version in ("0.5.0", "1.0.1"):
                self.cli.Project(self.root, self.previous_catalog(version)).run("update", {SKILL}, False)
                if version == "0.5.0":
                    backup, = (self.receipt.parent / "backups").glob("*.json")
        data = backup.read_bytes()
        backup.write_bytes(b"damaged")
        self.blocked("plan", "update")
        backup.write_bytes(data)
        self.invoke("update")
        backup.unlink()
        self.blocked("rollback")
        backup.write_bytes(data)
        self.invoke("rollback")

    def test_reject_inconsistent_but_rehashed_previous_backup(self):
        self.previous_selection(SKILL, number="1.0.0")
        target = self.previous_catalog("1.0.1")
        with redirect_stdout(io.StringIO()):
            self.cli.Project(self.root, target).run("update", {SKILL}, False)
        path = self.receipt.parent / "selection.json"
        current = json.loads(path.read_bytes())
        folder = path.parent / "backups"
        saved = (folder / (current["migration"] + ".json")).read_bytes()
        for change in ("same-version", "project", "roots", "pending", "receipts", "files"):
            with self.subTest(change=change):
                payload = json.loads(saved)
                old = payload["selection"]
                if change == "same-version":
                    old["release"] = current["release"]
                elif change == "project":
                    old["release"]["project"] = "/elsewhere"
                elif change == "roots":
                    old["roots"] = []
                elif change == "pending":
                    old["pending"] = dict(action="update", only=[SKILL])
                elif change == "receipts":
                    payload["receipts"][SKILL]["identity"] = [0, 0]
                else:
                    payload["files"][SKILL]["SKILL.md"] = "invalid"
                encoded = self.cli.encoded(payload)
                key = sha(encoded)
                (folder / (key + ".json")).write_bytes(encoded)
                path.write_bytes(self.cli.encoded(dict(current, migration=key)))
                self.blocked("plan", "update")

    def test_complete_migration_keeps_original_files_and_ownership(self):
        old = self.previous_selection("deliver-spec", SKILL)
        extra = ("--only", "deliver-spec")
        path = self.receipt.parent / "selection.json"
        initial = snapshot(self.base)
        original = path.read_bytes()
        files = {p: self.cli.identity(p) for p in self.package.rglob("*")}
        self.assertIn("upgrade available from 0.2.0", self.invoke("plan"))
        self.blocked("apply", "check", "remove", "rollback")
        self.assertIn("missing=['deliver-spec']", self.invoke("update", rc=1))
        self.assertIn("extra=['writing-docs']", self.invoke("update", *extra, "--only", "writing-docs", rc=1))
        preview = self.invoke("update", *extra, "--dry-run")
        for value in ("0.2.0", VERSION, "install-with", "reference-only", "backup="):
            self.assertIn(value, preview)
        self.assertEqual(initial, snapshot(self.base))
        update = self.invoke("update", *extra)
        backup, = (self.receipt.parent / "backups").glob("*.json")
        for output in (preview, update):
            self.assertIn(f"backup={backup}", output)
        self.invoke("check", *extra)
        migrated = snapshot(self.base)
        self.assertIn("unchanged", self.invoke("update", *extra))
        self.invoke("rollback", rc=1)
        preview = self.invoke("rollback", *extra, "--dry-run")
        self.assertIn(f"source={self.catalog['revision']} target={old['revision']}", preview)
        self.assertEqual(migrated, snapshot(self.base))
        self.invoke("rollback", *extra)
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(files, {p: self.cli.identity(p) for p in files})
        with redirect_stdout(io.StringIO()):
            self.assertEqual(self.cli.Project(self.root, old).run("check", {SKILL, "deliver-spec"}, False), "verified")

    def test_migration_refuses_unproven_origin_or_selection(self):
        self.previous_selection(SKILL)
        path = self.receipt.parent / "selection.json"
        state = json.loads(path.read_bytes())
        for change in (dict(release=dict(state["release"], catalog="0" * 64)),
                       dict(release=dict(state["release"], project="/another")),
                       dict(release=dict(state["release"], version="2.0.0")),
                       dict(pending=dict(action="apply", only=[SKILL])), dict(format=99)):
            path.write_bytes(self.cli.encoded(dict(state, **change)))
            self.blocked("update", "apply", "check")
        path.write_bytes(self.cli.encoded(state))
        data = json.loads(self.receipt.read_bytes())
        self.receipt.write_bytes(self.cli.encoded(dict(data, format=99)))
        self.blocked("update", "plan")
        data["installation"]["source"]["revision"] = "0" * 40
        self.receipt.write_bytes(self.cli.encoded(data))
        self.blocked("update", "plan")

    def test_migration_checks_whole_group_before_changing_receipts(self):
        self.previous_selection("deliver-spec")
        edit = self.package.parent / "writing-docs/SKILL.md"
        original = edit.read_bytes()
        edit.write_text("user changed last package")
        before = snapshot(self.base)
        for flags in (["--dry-run"], []):
            self.invoke("update", *flags, name="deliver-spec", rc=1)
            self.assertEqual(before, snapshot(self.base))
        edit.write_bytes(original)
        self.invoke("update", name="deliver-spec")
        self.invoke("check", name="deliver-spec")
        self.alias.unlink()
        self.alias.symlink_to("broken")
        before = snapshot(self.base)
        self.invoke("rollback", name="deliver-spec", rc=1)
        self.assertEqual(before, snapshot(self.base))

    def test_migration_refuses_incomplete_registration(self):
        self.previous_selection("deliver-spec", SKILL)
        path = self.receipt.parent / "selection.json"
        state = json.loads(path.read_bytes())
        path.write_bytes(self.cli.encoded(dict(state, roots=[SKILL])))
        before = snapshot(self.base)
        self.assertIn("receipt outside selection", self.invoke("update", rc=1))
        self.assertEqual(before, snapshot(self.base))

    def test_migration_retry_partial_receipts_and_final_selection(self):
        self.check_migration_retry("0.2.0")

    def test_patch_retry_partial_receipts_and_final_selection(self):
        self.check_migration_retry("1.0.1")

    def check_migration_retry(self, number):
        old = self.previous_selection("deliver-spec", SKILL, number=number)
        extra = ("--only", "deliver-spec")
        writer = self.cli.io.atomic_write
        def interrupt(path, content, *args, **kwargs):
            if path.name == "test-design.json":
                raise OSError("between receipts")
            return writer(path, content, *args, **kwargs)
        def before_commit(path, content, *args, **kwargs):
            if path.name == "selection.json" and "pending" not in json.loads(content):
                raise OSError("before commit")
            return writer(path, content, *args, **kwargs)
        initial = snapshot(self.root)
        for verb in ("update", "rollback"):
            for failure in (interrupt, before_commit):
                with patch.object(self.cli.io, "atomic_write", side_effect=failure):
                    self.invoke(verb, *extra, rc=1)
                self.blocked("check", "remove", verb)
                before = snapshot(self.base)
                wrong = "update" if verb == "rollback" else "rollback"
                self.invoke(wrong, *extra, rc=1)
                with self.assertRaises(ValueError), redirect_stdout(io.StringIO()):
                    self.cli.Project(self.root, old).run(verb, {SKILL, "deliver-spec"}, False)
                self.invoke(verb, *extra, "--dry-run")
                self.assertEqual(before, snapshot(self.base))
            self.invoke(verb, *extra)
            self.assertEqual(snapshot(self.root), initial)
        self.assertEqual(len(list((self.receipt.parent / "backups").glob("*.json"))), 1)

    def test_migration_missing_reference(self):
        self.previous_selection("deliver-spec", SKILL)
        (self.package.parent / "writing-for-agents").rmdir()
        before = snapshot(self.base)
        self.assertIn("missing or invalid reference", self.invoke("update", "--only", "deliver-spec", rc=1))
        self.assertEqual(snapshot(self.base), before)

    def test_migration_conflicting_new_roots(self):
        self.previous_selection("deliver-spec")
        self.invoke("update", name="deliver-spec")
        self.invoke("apply")
        self.assertIn("complete selection", self.invoke("rollback", name="deliver-spec", rc=1))
        self.invoke("remove", rc=1)  # Still required by deliver-spec.

    def test_migration_damaged_backup(self):
        self.previous_selection(SKILL)
        preview = self.invoke("update", "--dry-run")
        backup = Path(next(line[7:] for line in preview.splitlines() if line.startswith("backup=")))
        backup.parent.mkdir()
        backup.write_bytes(b"damaged")
        before = snapshot(self.base)
        for flags in (["--dry-run"], []):
            self.assertIn("existing backup damaged", self.invoke("update", *flags, rc=1))
            self.assertEqual(before, snapshot(self.base))
        backup.unlink()
        self.invoke("update")
        backup.write_bytes(b"damaged")
        before = snapshot(self.base)
        for flags in (["--dry-run"], []):
            for action in ("update", "rollback"):
                self.assertIn("backup missing or damaged", self.invoke(action, *flags, rc=1))
                self.assertEqual(before, snapshot(self.base))

    def test_reference_failure_before_any_write(self):
        before = snapshot(self.base)
        self.assertIn("reference-only", self.invoke("apply", "--only", "deliver-spec", rc=1))
        self.assertEqual(before, snapshot(self.base))
        ref = self.reference()
        ref.write_text("changed")
        before = snapshot(self.base)
        self.invoke("apply", "--only", "deliver-spec", rc=1)
        self.assertEqual(before, snapshot(self.base))
        self.invoke("apply")
        self.invoke("check")

    def test_batch_selection_and_removal(self):
        self.reference()
        before = snapshot(self.base)
        extra = ("--only", "deliver-spec")
        self.assertIn("install-with", self.invoke("plan", *extra))
        self.assertEqual(before, snapshot(self.base))
        self.invoke("apply", *extra, *extra)
        installed = snapshot(self.base)
        self.assertIn("unchanged", self.invoke("apply", "--only", SKILL, name="deliver-spec"))
        self.assertIn("required by", self.invoke("remove", rc=1))
        self.invoke("remove", "--dry-run", name="deliver-spec")
        self.assertEqual(installed, snapshot(self.base))
        self.invoke("remove", name="deliver-spec")
        self.invoke("check")
        self.invoke("remove")
        self.assertEqual((self.root / "AGENTS.md").read_text(), "keep")
        self.assertEqual({p.name for p in self.package.parent.iterdir()}, {"writing-for-agents"})
        self.assertFalse(self.alias.parent.exists())

    def test_explicit_selection_survives_companion_removal(self):
        self.reference()
        initial = snapshot(self.root)
        self.invoke("apply", name="deliver-spec")
        self.invoke("remove", name="deliver-spec")
        self.assertEqual(initial, snapshot(self.root))
        self.invoke("apply")
        self.invoke("apply", name="deliver-spec")
        self.invoke("remove", name="deliver-spec")
        self.invoke("check")
        self.invoke("remove")
        self.assertEqual(initial, snapshot(self.root))

    def test_batch_conflict_and_retry(self):
        ref = self.reference()
        other = self.root / self.cli.CLAUDE / "writing-docs"
        other.parent.mkdir(parents=True)
        other.write_text("owned elsewhere")
        before = snapshot(self.base)
        self.invoke("apply", name="deliver-spec", rc=1)
        self.assertEqual(before, snapshot(self.base))
        other.unlink()
        original = os.link

        def interrupt(src, dst, **kw):
            if Path(dst).name == SKILL:
                raise OSError("power loss")
            return original(src, dst, **kw)

        with patch.object(os, "link", interrupt):
            self.assertIn("power loss", self.invoke("apply", name="deliver-spec", rc=1))
        self.invoke("check", name="deliver-spec", rc=1)
        self.invoke("apply", rc=1)
        self.invoke("apply", name="deliver-spec")
        self.invoke("check", name="deliver-spec")
        self.assertEqual(ref.read_text(), "pinned upstream")

    def test_legacy_transition_and_recovery(self):
        old = self.legacy()
        before = snapshot(self.root)
        all_files = snapshot(self.base)
        self.invoke("update", "--dry-run")
        self.invoke("apply", rc=1)
        self.assertEqual(all_files, snapshot(self.base))
        for verb in ("update", "rollback"):
            with patch.object(os, "link", side_effect=OSError("interrupted transition")):
                self.assertIn("interrupted transition", self.invoke(verb, rc=1))
            self.invoke("check", rc=1)
            self.invoke(verb)
            if verb == "update":
                self.assertNotEqual(before, snapshot(self.root))
                self.invoke("check")
                self.assertIn("unchanged", self.invoke("update"))
                upgraded = snapshot(self.base)
                self.invoke("rollback", "--dry-run")
                self.assertEqual(upgraded, snapshot(self.base))
        self.assertEqual(before, snapshot(self.root))
        self.assertEqual(old.inspect()["phase"], "active")
        self.invoke("update")
        self.invoke("rollback")
        old.remove(old.inspect())
        self.assertFalse(self.package.exists())

    def test_backup_failure_drift_and_damage(self):
        self.legacy()
        with patch.object(self.cli.io, "atomic_write", side_effect=OSError("disk full")):
            self.blocked("update")
        self.invoke("update")
        file = self.package / "SKILL.md"
        saved = file.read_bytes()
        file.write_text("personal edits")
        self.blocked("rollback")
        file.write_bytes(saved)
        backup, = (self.receipt.parent / "backups").glob("*.json")
        backup.write_text("damaged")
        self.blocked("rollback")

    def test_new_dependents_block_rollback(self):
        self.reference()
        self.legacy()
        self.invoke("update")
        self.invoke("apply", name="deliver-spec")
        self.blocked("rollback")
        self.invoke("remove", name="deliver-spec")
        self.invoke("rollback")

    def test_unrelated_roots_and_shared_directories(self):
        self.reference()
        initial = snapshot(self.root)
        self.invoke("apply", name="writing-docs")
        self.legacy()
        self.invoke("update")
        self.invoke("rollback")
        self.invoke("check", name="writing-docs")
        self.invoke("update")
        self.invoke("remove", name="writing-docs")
        self.invoke("remove")
        self.assertEqual(initial, snapshot(self.root))

    def test_independent_install_order(self):
        self.reference()
        initial = snapshot(self.root)
        self.invoke("apply")
        self.invoke("apply", name="writing-docs")
        self.invoke("remove")
        self.invoke("remove", name="writing-docs")
        self.assertEqual(initial, snapshot(self.root))

    def test_group_migration(self):
        self.reference()
        old = self.legacy()
        before = snapshot(self.root)
        self.invoke("update", "--only", "deliver-spec")
        backup, = (self.receipt.parent / "backups").glob("*.json")
        saved = json.loads(backup.read_bytes())
        self.assertEqual(saved["receipt"]["installation"]["source"]["version"], "0.1.0")
        self.assertEqual(saved["release"]["version"], VERSION)
        self.assertEqual(saved["restore"], [NAME, "skills", "rollback", "--project", str(self.root),
                                            "--only", "deliver-spec", "--only", SKILL])
        self.invoke("check", name="deliver-spec")
        self.blocked("rollback")
        self.invoke("rollback", "--only", "deliver-spec")
        self.assertEqual(old.inspect()["phase"], "active")
        self.assertEqual(before, snapshot(self.root))


class Verification(unittest.TestCase):
    wheel = release.filename(VERSION, NAME)
    payload = b"fixture"
    digest = sha(payload)
    url = "https://files.pythonhosted.org/packages/" + wheel
    metadata = f"https://pypi.org/pypi/{NAME}/{VERSION}/json"
    uvx = ["uvx", f"{NAME}@{VERSION}", "--version"]
    install = ["uv", "tool", "install", f"{NAME}=={VERSION}"]
    reinstall = ["uv", "tool", "install", "--force", f"{NAME}=={VERSION}"]

    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.summary = Path(stack.enter_context(tempfile.TemporaryDirectory())) / "summary"
        self.now = 0
        self.delays = []
        self.args = ["release", "verify", "--version", VERSION, "--sha256", self.digest]
        self.log = io.StringIO()
        stack.enter_context(patch.dict(os.environ, GITHUB_STEP_SUMMARY=str(self.summary)))
        stack.enter_context(patch.object(sys, "argv", self.args))
        stack.enter_context(redirect_stdout(self.log))
        fake = stack.enter_context(patch.object(pypi, "time"))
        fake.monotonic.side_effect = lambda: self.now
        fake.sleep.side_effect = self.sleep
        self.http = stack.enter_context(patch.object(pypi, "urlopen"))
        self.verify = pypi.PyPIVerification(VERSION, self.digest)

    def sleep(self, seconds):
        self.assertGreater(seconds, 0)
        self.assertLessEqual(seconds, 60)
        self.delays.append(seconds)
        self.now += seconds

    def record(self, **changes):
        item = dict(filename=self.wheel, url=self.url, digests={"sha256": self.digest}, yanked=False)
        item.update(changes)
        return io.BytesIO(json.dumps(dict(info=dict(name=NAME, version=VERSION), urls=[item])).encode())

    def index(self, **changes):
        item = dict(filename=self.wheel, url=self.url, hashes={"sha256": self.digest})
        item.update(changes)
        return io.BytesIO(json.dumps(dict(name=NAME, files=[item])).encode())

    def html(self, version=VERSION, attrs=""):
        url = self.url.replace(VERSION, version)
        return io.BytesIO(f'<a href="{url}#sha256={self.digest}" {attrs}>{url.split("/")[-1]}</a>'.encode())

    def missing(self, cmd):
        kind = "tool dependencies" if cmd[0] == "uvx" else "dependencies"
        return (f"  × No solution found when resolving {kind}:\n"
                f"  ╰─▶ Because there is no version of aiwb-tools=={VERSION} and you require\n"
                f"      aiwb-tools=={VERSION}, we can conclude that your requirements are\n"
                "      unsatisfiable.\n")

    def test_ready_or_delayed_reaches_both_clean_entries_once(self):
        for delayed in (False, True):
            with self.subTest(delayed=delayed):
                self.http.reset_mock()
                responses = [self.record(), io.BytesIO(self.payload), self.index(), self.html()]
                if delayed:
                    old = self.wheel.replace(VERSION, "1.0.0")
                    responses = [HTTPError(self.metadata, 404, "absent", {}, None), responses[0],
                                 HTTPError(self.url, 429, "busy", {}, None), responses[1],
                                 self.index(filename=old, url=self.url.replace(self.wheel, old)), responses[2],
                                 self.html("1.0.0"), responses[3]]
                self.http.side_effect = responses
                homes, actions, misses = set(), [], []

                def inspect(wheel, number):
                    self.assertEqual((wheel.name, wheel.read_bytes(), number), (self.wheel, self.payload, VERSION))
                    self.assertEqual(self.http.call_args[0][0].full_url, self.url)
                    return {"revision": "1" * 40}

                def process(cmd, *, env, **kwargs):
                    if cmd in (self.uvx, self.install):
                        home, cache = Path(env["HOME"]), Path(env["UV_CACHE_DIR"])
                        self.assertFalse(any(home.iterdir()))
                        self.assertFalse(cache.exists())
                        self.assertEqual(env["UV_DEFAULT_INDEX"], "https://pypi.org/simple")
                        self.assertNotIn("UV_OFFLINE", env)
                        homes.add(home)
                        if delayed:
                            misses.append(cmd)
                            return subprocess.CompletedProcess(cmd, 1, "", self.missing(cmd))
                    if "--refresh-package" in cmd:
                        pos = cmd.index("--refresh-package")
                        self.assertEqual(cmd[pos + 1], NAME)
                        self.assertEqual(cmd[:pos] + cmd[pos + 2:], misses[-1])
                    if cmd[0] == "uvx":
                        Path(env["UV_CACHE_DIR"]).mkdir(exist_ok=True)
                    if cmd[-1] == "apply":
                        actions.append(cmd[0])
                    return subprocess.CompletedProcess(cmd, 0, f"{NAME} {VERSION}\n", "")

                def smoke(number, source, *, verification):
                    self.assertEqual(self.http.call_args[0][0].get_header("Accept"), "text/html")
                    release.exercise(number, source, None, None, fresh_context=True, verification=verification)

                with patch.object(release, "inspect_wheel", side_effect=inspect), \
                        patch.object(release, "smoke", side_effect=smoke) as scenarios, \
                        patch.object(subprocess, "run", side_effect=process), \
                        patch.object(release, "fresh_install",
                                     side_effect=lambda run, cli, *_: run([*cli, "skills", "apply"])):
                    release.main()
                scenarios.assert_called_once()
                self.assertEqual(len(homes), 2)
                self.assertEqual(len(actions), 2)
                self.assertEqual(misses, [self.uvx, self.install] if delayed else [])
                self.assertEqual(self.delays, [10, 20, 40, 60, 60, 60] if delayed else [])
                stats = "retries=6 waited=250.0s elapsed=250.0s" if delayed else "retries=0 waited=0.0s"
                self.assertIn(stats, self.summary.read_text())

    def test_eviction_and_force_switch_retry_only_the_new_resolver(self):
        attempts = []

        def process(cmd, *, env, **kwargs):
            attempts.append(cmd)
            if cmd == self.reinstall or (cmd == self.uvx and attempts.count(cmd) == 2):
                return subprocess.CompletedProcess(cmd, 1, "", self.missing(cmd))
            if cmd[0] == "uvx":
                Path(env["UV_CACHE_DIR"]).mkdir(exist_ok=True)
            return subprocess.CompletedProcess(cmd, 0, f"{NAME} {VERSION}\n", "")

        def exercise(run, cli, project, home, source, local, env):
            run([*cli, "skills", "apply"])
            if cli[0] == "uvx":
                shutil.rmtree(env["UV_CACHE_DIR"])
                run([*cli, "skills", "check"])
            else:
                run(["uv", "tool", "install", "--force", "old.whl"])
                run(self.reinstall)
            run([*cli, "skills", "remove"])

        with patch.object(subprocess, "run", side_effect=process), \
                patch.object(release, "fresh_install", side_effect=exercise):
            release.exercise(VERSION, {}, None, None, fresh_context=True, verification=self.verify)
        self.assertEqual(self.delays, [10, 20])
        self.assertEqual([cmd for cmd in attempts if "--refresh-package" in cmd],
                         [["uvx", "--refresh-package", NAME, *self.uvx[1:]],
                          ["uv", "tool", "install", "--refresh-package", NAME, *self.reinstall[3:]]])
        self.assertEqual([cmd[-1] for cmd in attempts if cmd[-1] in ("apply", "check", "old.whl", "remove")],
                         ["apply", "check", "remove", "apply", "old.whl", "remove"])

    def test_project_errors_are_never_replayed_even_with_resolver_text(self):
        for args in (["skills", "update"], ["context", "rollback"], ["env", "restore"]):
            with self.subTest(args=args):
                operations = []

                def process(cmd, *, env, **kwargs):
                    if cmd[2:] == args:
                        operations.append(cmd)
                        return subprocess.CompletedProcess(cmd, 1, "", self.missing(self.uvx))
                    if cmd == self.uvx:
                        Path(env["UV_CACHE_DIR"]).mkdir()
                    return subprocess.CompletedProcess(cmd, 0, f"{NAME} {VERSION}\n", "")

                with patch.object(subprocess, "run", side_effect=process), \
                        patch.object(release, "fresh_install", side_effect=lambda run, cli, *_: run(cli + args)), \
                        self.assertRaisesRegex(ValueError, "No solution found"):
                    release.exercise(VERSION, {}, None, None, fresh_context=True, verification=self.verify)
                self.assertEqual(operations, [self.uvx[:2] + args])
                self.assertFalse(self.delays)

    def test_shared_deadline_includes_requests_and_reinstall(self):
        self.http.side_effect = [TimeoutError("timeout"), self.record(), io.BytesIO(self.payload)]
        self.verify.download()
        self.now += 885

        def late(cmd, *, timeout, **kwargs):
            self.assertEqual(timeout, 5)
            self.now += 3
            return subprocess.CompletedProcess(cmd, 1, "", self.missing(cmd))

        with patch.object(subprocess, "run", side_effect=late) as process, \
                self.assertRaisesRegex(TimeoutError, "uv-tool-reinstall.*attempts=1.*no version"):
            self.verify.resolve(self.reinstall, cwd=None, env={})
        process.assert_called_once()
        self.assertEqual(self.now, 900)
        self.assertEqual(self.delays, [10, 2])

    def test_resolver_timeout_at_shared_deadline_and_shorter_timeout(self):
        def timeout(cmd, *, timeout, **kwargs):
            self.now += timeout
            raise subprocess.TimeoutExpired(cmd, timeout)

        with patch.object(subprocess, "run", side_effect=timeout):
            with self.assertRaises(subprocess.TimeoutExpired):
                self.verify.resolve(self.install, cwd=None, env={})
            self.now = 899
            with self.assertRaisesRegex(TimeoutError, "uv-tool-install.*timed out.*rerun only"):
                self.verify.resolve(self.install, cwd=None, env={})
        self.assertEqual(self.now, 900)
        self.assertFalse(self.delays)

    def test_persistent_absence_exits_nonzero_with_actionable_summary(self):
        def absent(request, timeout):
            self.assertLessEqual(timeout, 900 - self.now)
            self.now += min(4, timeout)
            raise HTTPError(request.full_url, 404, "missing", {}, None)

        self.http.side_effect = absent
        with self.assertRaises(SystemExit) as stopped:
            runpy.run_path(str(release.HERE / "release_aiwb_tools.py"), run_name="__main__")
        self.assertEqual(stopped.exception.code, 1)
        self.assertEqual(self.now, 900)
        for output in (self.log.getvalue(), self.summary.read_text()):
            self.assertNotIn("PASS", output)
            self.assertNotIn("upload", output)
            for value in ("FAILED", VERSION, "stage=version", f"attempts={self.http.call_count}",
                          "elapsed=900.0s", f"waited={sum(self.delays):.1f}s", "404", "rerun only"):
                self.assertIn(value, output)

    def test_network_error_classes_and_immediate_conflicts(self):
        self.http.side_effect = [URLError("temporary"), HTTPError(self.metadata, 503, "busy", {}, None),
                                 self.record(), io.BytesIO(self.payload)]
        self.assertEqual(self.verify.download(), self.payload)
        self.assertEqual(self.delays, [10, 20])
        for reply in ([self.record(filename="other.whl")], [self.record(yanked=True)],
                      [self.record(digests={"sha256": "0" * 64})], [self.record(), io.BytesIO(b"wrong")],
                      [HTTPError(self.metadata, 403, "denied", {}, None)]):
            self.http.side_effect = reply
            with self.assertRaises((ValueError, HTTPError)):
                self.verify.download()
        for reply in (self.index(hashes={"sha256": "0" * 64}), self.index(yanked="reason"),
                      self.index(filename="other.whl"), self.index(url="https://example.invalid/other")):
            self.http.side_effect = [reply]
            with self.assertRaisesRegex(ValueError, "Simple"):
                self.verify.check_index()
        for html in (self.html(attrs="data-yanked"), io.BytesIO(self.html().getvalue().replace(b"sha256=", b"")),
                     io.BytesIO(self.html().getvalue().replace(b">aiwb_tools-", b">other-"))):
            self.http.side_effect = [self.index(), html]
            with self.assertRaisesRegex(ValueError, "Simple"):
                self.verify.check_index()
        self.assertEqual(self.delays, [10, 20])

    def test_bad_manifest_stops_before_simple_or_smoke(self):
        self.http.side_effect = [self.record(), io.BytesIO(self.payload)]
        with patch.object(release, "inspect_wheel", side_effect=ValueError("bad manifest")), \
                patch.object(release, "smoke") as smoke, self.assertRaisesRegex(ValueError, "bad manifest"):
            release.main()
        smoke.assert_not_called()
        self.assertEqual(self.http.call_count, 2)
        self.assertFalse(self.delays)

    def test_ambiguous_or_incompatible_installs_are_not_retried(self):
        missing = self.missing(self.uvx)
        for code, out, err in [(1, "", "requires Python >=3.12"), (1, "", "dependency conflicts"),
                               (1, "", missing.replace(VERSION, "1.0.0")), (1, "started", missing),
                               (1, "", missing + "permission denied"), (2, "", missing),
                               (0, NAME + " 1.0.10", "")]:
            with self.subTest(err=err), patch.object(subprocess, "run", return_value=subprocess.CompletedProcess(
                    self.uvx, code, out, err)) as process, self.assertRaises(ValueError):
                self.verify.resolve(self.uvx, cwd=None, env={})
            process.assert_called_once()
        for cmd in (self.uvx[:2] + ["skills", "update"], self.uvx[:2] + ["env", "restore"],
                    ["uvx", "--from", "wheel", NAME], self.install[:-1] + [NAME + "==1.0.0"]):
            with patch.object(subprocess, "run") as process, self.assertRaises(ValueError):
                self.verify.resolve(cmd, cwd=None, env={})
            process.assert_not_called()
        self.assertFalse(self.delays)


class Release(unittest.TestCase):
    def test_release_history_is_strictly_older_and_complete(self):
        pins = list(release.RELEASES.values())
        self.assertEqual([p.version for p in pins],
                         ["0.1.0", "0.2.0", "0.3.0", "0.4.0", "0.5.0", "1.0.0", "1.0.1", "1.0.2", "1.1.0"])
        for index, target in enumerate([p.version for p in pins] + [VERSION]):
            self.assertEqual(list(release.history_before(target)), pins[:index])
        for invalid in (pins + pins[-1:], list(reversed(pins))):
            with self.assertRaises(ValueError):
                catalog.index_releases(invalid)
        for missing in ("1.0.2", "1.1.0"):
            with patch.dict(release.RELEASES):
                del release.RELEASES[missing]
                with self.assertRaisesRegex(ValueError, missing):
                    release.history_before(VERSION)

    def test_release_pins_verify_all_three_inputs(self):
        source = dict(version="1.0.1", revision="a" * 40)
        pin = catalog.Release(source["version"], source["revision"],
                              sha((json.dumps(source, sort_keys=True) + "\n").encode()), sha(b"wheel"))
        release.verify_pin(pin, source, sha(b"wheel"))
        for field, size in (("revision", 40), ("manifest_sha", 64), ("wheel_sha", 64)):
            with self.subTest(field=field), self.assertRaises(ValueError):
                release.verify_pin(pin._replace(**{field: "0" * size}), source, sha(b"wheel"))

    def test_manual_verification_never_builds_or_publishes(self):
        workflow = WORKFLOW.read_text()
        build, rest = workflow.split("\n  candidate:\n")[1].split("\n  publish:\n")
        publish, verify = rest.split("\n  verify:\n")
        for job in (build, publish):
            guard = job.split("runs-on:")[0]
            self.assertIn("github.event_name == 'push' && github.ref_type == 'tag'", guard)
            self.assertNotIn("workflow_dispatch", guard)
        for item in ("github.event_name == 'workflow_dispatch'", "timeout-minutes: 20",
                     "inputs.version ||", "inputs.sha256 ||", 'verify --version "$VERSION" --sha256 "$DIGEST"'):
            self.assertIn(item, verify)
        for item in ("id-token: write", "pypi-publish", "release_aiwb_tools.py candidate"):
            self.assertNotIn(item, verify)

    def test_tag_isolation_and_publish_permissions(self):
        workflow = WORKFLOW.read_text()
        old = (WORKFLOW.parent / "publish-setup-aiwb.yml").read_text()
        tag = NAME + "-v" + VERSION
        for spec, prefix in [(workflow, NAME), (old, "setup-aiwb")]:
            pattern = spec.split("tags: ['")[1].split("']")[0]
            for ref in ("main", "v0.2.0", "setup-aiwb-v0.2.2", tag):
                self.assertEqual(fnmatch.fnmatchcase(ref, pattern), ref.startswith(prefix + "-v"))
        self.assertEqual(workflow.count("id-token: write"), 1)
        publish = workflow.split("\n  publish:\n")[1].split("\n  verify:\n")[0]
        for rule in ("github.event_name == 'push'", "github.ref_type == 'tag'",
                     "needs.candidate.result == 'success'", "needs.candidate.outputs.upload == 'true'",
                     "environment: pypi-aiwb-tools", "id-token: write"):
            self.assertIn(rule, publish)
        self.assertNotIn("actions/checkout", publish)
        for wrong in ("setup-aiwb-v0.1.0", "aiwb-tools-v0.1.1", "aiwb-tools-v0.2.0-rc1"):
            with self.assertRaises(ValueError):
                release.check_ref(wrong, "a" * 40, VERSION, prefix=NAME + "-v")

    def test_upload_step(self):
        block = WORKFLOW.read_text().split("- name: Check exact upload contents\n")[1].split("\n      - ")[0]
        script = textwrap.dedent(block.split("run: |\n")[1])
        with tempfile.TemporaryDirectory() as tmp:
            dist = Path(tmp) / "dist"
            dist.mkdir()
            wheel = dist / release.filename(VERSION, NAME)
            wheel.write_bytes(b"tested")
            env = dict(os.environ, VERSION=VERSION, DIGEST=sha(b"tested"),
                       GITHUB_STEP_SUMMARY=str(Path(tmp) / "summary"))
            for tag, rc in [("setup-aiwb-v0.1.0", 1), (NAME + "-v" + VERSION, 0), (NAME + "-v" + VERSION, 1)]:
                result = subprocess.run(["bash", "-e", "-c", script], env=dict(env, GITHUB_REF_NAME=tag), cwd=tmp)
                self.assertEqual(result.returncode, rc)
                if not rc:
                    wheel.write_bytes(b"modified")

    @patch("release_setup_aiwb.download")
    def test_gate_uses_only_own_project(self, download):
        url = f"https://pypi.org/pypi/aiwb-tools/{VERSION}/json"
        download.side_effect = HTTPError(url, 404, "missing", None, None)
        digest = sha(b"wheel")
        self.assertIsNone(published(VERSION, digest, name=NAME))
        download.assert_called_once_with(url)
        record = dict(filename=release.filename(VERSION, NAME), digests={"sha256": digest},
                      yanked=False, url="https://files.pythonhosted.org/fixture")
        download.side_effect = [json.dumps({"urls": [record]}), b"wheel"]
        self.assertEqual(published(VERSION, digest, name=NAME), b"wheel")
        download.side_effect = [json.dumps({"urls": [record]})]
        with self.assertRaises(ValueError):
            published(VERSION, "0"*64, name=NAME)


if __name__ == "__main__":
    unittest.main()
