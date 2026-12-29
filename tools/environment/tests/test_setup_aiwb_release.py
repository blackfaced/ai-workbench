"""Offline release checks. No real tags, package uploads or network access."""
import base64
from email.parser import BytesParser
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import release_setup_aiwb as release
import regression

VERSION = "0.2.0"
REVISION = "a" * 40
WHEEL = release.filename(VERSION)
PAYLOAD = b"example wheel"
DIGEST = release.sha(PAYLOAD)
URL = "https://pypi.org/pypi/setup-aiwb/0.2.0/json"
FILE_URL = "https://files.pythonhosted.org/packages/" + WHEEL


def metadata(**changes):
    item = dict(filename=WHEEL, url=FILE_URL, digests={"sha256": DIGEST}, yanked=False)
    item.update(changes)
    return json.dumps({"urls": [item]}).encode()


class FailureSummary(unittest.TestCase):
    @staticmethod
    def step_script(marker):
        workflow = (release.ROOT / ".github/workflows/publish-setup-aiwb.yml").read_text()
        step = workflow.split(marker + "\n", 1)[1].split("\n      - ", 1)[0]
        return textwrap.dedent(step.split("run: |\n", 1)[1])

    def test_regression_reports_first_check_without_log_details(self):
        with tempfile.TemporaryDirectory() as tmp:
            summary = Path(tmp) / "summary"
            env = {"AIWB_REGRESSION_SUMMARY": str(summary), "AIWB_TEST_JOBS": "1"}
            with patch.dict(os.environ, env), patch("sys.stdout", new_callable=io.StringIO), \
                    patch.object(regression.tempfile, "mkdtemp", return_value=tmp), \
                    patch.object(regression, "_run_sequential"), \
                    patch.object(regression, "FAILS", ["check <entry>\nprivate detail", "another check"]):
                self.assertEqual(regression.main(), 1)
            result = summary.read_text()
            self.assertIn("Failed checks: 2", result)
            self.assertIn("check &lt;entry&gt;", result)
            self.assertNotIn("private detail", result)

    def test_regression_crash_preserves_exit_code(self):
        script = self.step_script("id: regression")
        with tempfile.TemporaryDirectory() as tmp:
            summary = Path(tmp) / "summary"
            env = dict(os.environ, GITHUB_STEP_SUMMARY=str(summary))
            result = subprocess.run(["bash", "-e", "-c", "python() { return 7; }\n" + script],
                                    cwd=tmp, env=env)
            self.assertEqual(result.returncode, 7)
            self.assertIn("exit 7", summary.read_text())

    def test_upload_checks_report_cause_and_stop(self):
        # Exercise the actual inline check. The publishing job has no source checkout.
        script = self.step_script("- name: Check exact upload contents")
        with tempfile.TemporaryDirectory() as tmp:
            dist = Path(tmp) / "dist"
            dist.mkdir()
            summary = Path(tmp) / "summary"
            wheel = dist / WHEEL
            wheel.write_bytes(PAYLOAD)

            def run(reason=None, tag=release.TAG + VERSION):
                summary.write_text("")
                env = dict(os.environ, GITHUB_STEP_SUMMARY=str(summary), GITHUB_REF_NAME=tag,
                           VERSION=VERSION, DIGEST=DIGEST)
                result = subprocess.run(["bash", "-e", "-c", script], cwd=tmp, env=env,
                                        capture_output=True, text=True)
                self.assertEqual(result.returncode, int(reason is not None), result.stderr)
                if reason:
                    self.assertIn(reason, summary.read_text())
                else:
                    self.assertEqual(summary.read_text(), "")

            run()
            run("tag", "setup-aiwb-v0.1.0")
            wheel.write_bytes(b"corrupt")
            run("SHA-256")
            extra = dist / ".extra"
            extra.touch()
            run("unexpected")
            extra.unlink()
            wheel.unlink()
            run("missing")
            wheel.symlink_to(summary)
            run("symlink")


class Release(unittest.TestCase):
    def test_candidate_description_matches_markdown(self):
        with tempfile.TemporaryDirectory() as tmp:
            readme = Path(tmp) / "README.md"
            readme.write_bytes(b"# Quick start\n")
            for kind, body in (("text/markdown", b""), ("text/plain", readme.read_bytes()),
                               ("text/markdown", b"Other package")):
                meta = BytesParser().parsebytes(f"Description-Content-Type: {kind}\n\n".encode() + body)
                with self.assertRaises(ValueError):
                    release.check_description(meta, readme)
            meta = BytesParser().parsebytes(b"Description-Content-Type: text/markdown; charset=UTF-8\n\n"
                                             + readme.read_bytes())
            release.check_description(meta, readme)

    def test_tag_and_version(self):
        for tag in ("main", "v0.2.0", "setup-aiwb-v0.2.1", "setup-aiwb-v0.2.0-rc1"):
            with self.subTest(tag=tag), self.assertRaises(ValueError):
                release.check_ref(tag, REVISION, VERSION)
        for version in ("latest", "0.2", "00.2.0", "0.2.0\n", "0.2.0/../"):
            with self.subTest(version=version), self.assertRaises(ValueError):
                release.version_tuple(version)

    def test_checkout_and_main_ancestry(self):
        tag = release.TAG + VERSION
        with patch.object(subprocess, "check_output", return_value=REVISION), patch.object(subprocess, "run") as git:
            with self.assertRaises(ValueError):
                release.check_ref(tag, "b" * 40, VERSION)
            git.assert_not_called()
            git.side_effect = subprocess.CalledProcessError(1, "git")
            with self.assertRaises(subprocess.CalledProcessError):
                release.check_ref(tag, REVISION, VERSION)
            git.assert_called_once_with(["git", "merge-base", "--is-ancestor", REVISION, "origin/main"],
                                        cwd=release.ROOT, check=True)

    def test_verified_wheel_and_predecessor(self):
        info = "setup_aiwb-0.2.0.dist-info/"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / WHEEL
            files = {
                info + "METADATA": b"Name: setup-aiwb\nVersion: 0.2.0\n",
                info + "licenses/LICENSE": b"License",
                "setup_aiwb/__init__.py": b'PREVIOUS = "0.1.0"',
                "setup_aiwb/skill/SKILL.md": b"Skill",
                "setup_aiwb/source.json": json.dumps(dict(revision=REVISION,
                    files={"SKILL.md": release.sha(b"Skill")})).encode(),
            }

            def generate(corrupt=False):
                record = info + "RECORD"
                rows = []
                with ZipFile(path, "w") as z:
                    for name, data in files.items():
                        digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip("=")
                        rows.append(f"{name},sha256={digest},{len(data)}")
                        z.writestr(name, data + b"!" if corrupt else data)
                    z.writestr(record, "\n".join(rows + [record + ",,"]))

            generate()
            self.assertEqual(release.inspect_wheel(path, VERSION)[1], "0.1.0")
            generate(corrupt=True)
            with self.assertRaisesRegex(ValueError, "RECORD"):
                release.inspect_wheel(path, VERSION)
            for key, data in [(info + "METADATA", b"Name: setup-aiwb\nVersion: 0.3.0\n"),
                              (info + "licenses/LICENSE", b""),
                              ("setup_aiwb/skill/SKILL.md", b"changed"),
                              ("setup_aiwb/__init__.py", b'PREVIOUS = "0.2.0"')]:
                with self.subTest(key=key), patch.dict(files, {key: data}):
                    generate()
                    with self.assertRaises(ValueError):
                        release.inspect_wheel(path, VERSION)

    @patch.object(release, "download")
    def test_only_missing_release_allows_upload(self, get):
        get.side_effect = HTTPError(URL, 404, "missing", None, None)
        self.assertIsNone(release.published(VERSION, DIGEST))
        get.side_effect = [metadata(), PAYLOAD]
        self.assertEqual(release.published(VERSION, DIGEST), PAYLOAD)
        for responses in [[metadata(), HTTPError(FILE_URL, 404, "missing", None, None)],
                          [HTTPError(URL, 403, "denied", None, None)], [TimeoutError()]]:
            get.side_effect = responses
            with self.assertRaises(OSError):
                release.published(VERSION, DIGEST)

    @patch.object(release, "download")
    def test_conflicts_fail_without_retry(self, get):
        for responses in [[metadata(filename="other.whl")], [metadata(yanked=True)],
                          [metadata(digests={"sha256": "0" * 64})], [metadata(), b"different"]]:
            get.side_effect = responses
            with self.assertRaises(ValueError):
                release.published(VERSION, DIGEST, attempts=3)

    @patch.object(release.time, "sleep")
    @patch.object(release, "download")
    def test_bounded_visibility_retry(self, get, sleep):
        missing = HTTPError(URL, 404, "missing", None, None)
        get.side_effect = [missing, metadata(), PAYLOAD]
        self.assertEqual(release.published(VERSION, DIGEST, attempts=2), PAYLOAD)
        sleep.assert_called_once()
        get.side_effect = [missing, missing]
        with self.assertRaises(HTTPError):
            release.published(VERSION, DIGEST, attempts=2)


if __name__ == "__main__":
    unittest.main()
