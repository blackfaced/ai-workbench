"""Offline project installation and release checks. No registries, clients or remote Git."""
from contextlib import redirect_stderr, redirect_stdout
import fnmatch
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import release_aiwb_tools as release
from release_setup_aiwb import published, sha, snapshot

VERSION = "0.1.0"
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
        for name in [*release.MAPPING.values(), "skills/sources.lock.json", "LICENSE",
                     "tools/environment/profiles/home-mac.json"]:
            (source / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(release.ROOT / name, source / name)
        git(source, "init", "-q")
        git(source, "add", ".")
        git(source, "-c", "user.name=Fixture", "-c", "user.email=test@example.invalid", "commit", "-qm", "base")
        cls.revision = git(source, "rev-parse", "HEAD")
        (source / release.MAPPING["SKILL.md"]).write_text("dirty resource")
        with patch.object(release, "package_version", return_value=VERSION):
            release.stage(source, cls.revision, root)
        source.rename(root / "hidden")
        metadata = root / "src" / f"aiwb_tools-{VERSION}.dist-info"
        metadata.mkdir()
        (metadata / "METADATA").write_text(f"Name: {NAME}\nVersion: {VERSION}\n")
        sys.path.insert(0, str(root / "src"))
        cls.addClassCleanup(sys.path.pop, 0)
        import aiwb_tools
        cls.cli = aiwb_tools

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
        self.package = self.root / self.cli.PACKAGE
        self.alias = self.root / self.cli.ALIAS
        self.receipt = self.cli.Installation(self.root, self.cli.resources()).receipt

    def invoke(self, verb, *args, rc=0):
        buf = io.StringIO()
        with redirect_stdout(buf), redirect_stderr(buf):
            code = self.cli.main(["skills", verb, "--only", SKILL, "--project", str(self.root), *args])
        self.assertEqual(code, rc, buf.getvalue())
        return buf.getvalue()

    def blocked(self, *verbs):
        before = snapshot(self.base)
        for verb in verbs:
            self.assertIn("BLOCKED", self.invoke(verb, rc=1))
            self.assertEqual(before, snapshot(self.base))

    def test_lifecycle(self):
        initial = snapshot(self.base)
        self.assertIn(self.revision, self.invoke("plan"))
        self.assertIn("missing", self.invoke("check", rc=1))
        self.assertEqual(initial, snapshot(self.base))
        before = snapshot(self.root)
        self.invoke("apply")
        for path, src in release.MAPPING.items():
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
        shutil.copytree(self.cli.HERE / "skill", self.package)
        self.blocked("plan", "apply", "remove")
        git(self.root, "add", "-f", ".agents")
        shutil.rmtree(self.package)
        self.blocked("apply")

    def test_parent_link_and_global_collision(self):
        (self.root / ".claude").symlink_to(self.home)
        self.blocked("apply")
        (self.root / ".claude").unlink()
        (self.home / self.cli.PACKAGE).mkdir(parents=True)
        self.blocked("apply", "plan")

    def test_drift_and_broken_alias(self):
        self.invoke("apply")
        body = self.package / "SKILL.md"
        body.write_text("user edit")
        self.blocked("check", "apply", "remove")
        body.unlink()
        self.blocked("check", "remove")
        body.write_bytes((self.cli.HERE / "skill/SKILL.md").read_bytes())
        self.alias.unlink()
        self.alias.symlink_to("dangling")
        self.blocked("apply", "remove", "check")

    def test_other_manager_and_unrelated_files(self):
        self.alias.parent.mkdir(parents=True)
        other = self.alias.parent / "other"
        other.write_text("preserve")
        self.invoke("apply")
        original = self.alias.rename(self.root / "saved")
        self.alias.symlink_to(self.cli.LINK)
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
        file = self.cli.HERE / "skill/SKILL.md"
        saved = file.read_bytes()
        self.addCleanup(file.write_bytes, saved)
        file.write_bytes(b"changed")
        self.blocked("apply", "plan")


class Release(unittest.TestCase):
    def test_tag_isolation_and_publish_permissions(self):
        workflow = WORKFLOW.read_text()
        old = (WORKFLOW.parent / "publish-setup-aiwb.yml").read_text()
        tag = NAME + "-v" + VERSION
        for spec, prefix in [(workflow, NAME), (old, "setup-aiwb")]:
            pattern = spec.split("tags: ['")[1].split("']")[0]
            for ref in ("main", "v0.1.0", "setup-aiwb-v0.2.1", tag):
                self.assertEqual(fnmatch.fnmatchcase(ref, pattern), ref.startswith(prefix + "-v"))
        self.assertEqual(workflow.count("id-token: write"), 1)
        publish = workflow.split("\n  publish:\n")[1].split("\n  verify:\n")[0]
        for rule in ("github.event_name == 'push'", "github.ref_type == 'tag'",
                     "needs.candidate.result == 'success'", "needs.candidate.outputs.upload == 'true'",
                     "environment: pypi-aiwb-tools", "id-token: write"):
            self.assertIn(rule, publish)
        self.assertNotIn("actions/checkout", publish)
        for wrong in ("setup-aiwb-v0.1.0", "aiwb-tools-v0.1.1", "aiwb-tools-v0.1.0-rc1"):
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
            for tag, rc in [("setup-aiwb-v0.1.0", 1), ("aiwb-tools-v0.1.0", 0), ("aiwb-tools-v0.1.0", 1)]:
                result = subprocess.run(["bash", "-e", "-c", script], env=dict(env, GITHUB_REF_NAME=tag), cwd=tmp)
                self.assertEqual(result.returncode, rc)
                if not rc:
                    wheel.write_bytes(b"modified")

    @patch("release_setup_aiwb.download")
    def test_gate_uses_only_own_project(self, download):
        url = "https://pypi.org/pypi/aiwb-tools/0.1.0/json"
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
