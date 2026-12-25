"""Offline release checks. No real tags, package uploads or network access."""
import base64
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import release_setup_aiwb as release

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


class Release(unittest.TestCase):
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
