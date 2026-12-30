"""Bounded visibility checks for the aiwb-tools verify job only."""
from html.parser import HTMLParser
import json
import re
import subprocess
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urldefrag
from urllib.request import Request, urlopen

from release_setup_aiwb import filename, report, require, sha, version_tuple

NAME = "aiwb-tools"
SIMPLE = f"https://pypi.org/simple/{NAME}/"
BACKOFF = (10, 20, 40, 60)


class NotVisible(Exception):
    """Only a known propagation failure can enter the wait loop."""


class SimpleLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.files = []
        self.link = None

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.link = dict(attrs)

    def handle_data(self, data):
        if self.link is not None:
            url, fragment = urldefrag(self.link["href"])
            algorithm, _, digest = fragment.partition("=")
            self.files.append(dict(filename=data.strip(), url=url, hashes={algorithm: digest},
                                   yanked="data-yanked" in self.link))

    def handle_endtag(self, tag):
        if tag == "a":
            self.link = None


class PyPIVerification:
    """One monotonic deadline across the release, both indexes and all clean installs."""

    def __init__(self, version, digest):
        version_tuple(version)
        require(re.fullmatch("[0-9a-f]{64}", digest), "invalid expected SHA-256")
        self.version = version
        self.digest = digest
        self.wheel = filename(version, NAME)
        self.start = time.monotonic()
        self.deadline = self.start + 15 * 60
        self.retries = 0
        self.waited = 0

    def stats(self):
        return (f"{NAME} {self.version} retries={self.retries} waited={self.waited:.1f}s "
                f"elapsed={time.monotonic() - self.start:.1f}s")

    def wait(self, stage, attempt):
        count = 0
        reason = "deadline reached before request"
        while (remaining := self.deadline - time.monotonic()) > 0:
            count += 1
            if count > 1:
                self.retries += 1
            try:
                result = attempt(remaining, count > 1)
            except NotVisible as exc:
                reason = str(exc)
            except subprocess.TimeoutExpired as exc:
                if time.monotonic() < self.deadline:
                    raise
                reason = str(exc)
                break
            else:
                if time.monotonic() <= self.deadline:
                    return result
                reason = "request exceeded the shared deadline"
                break
            delay = min(BACKOFF[min(self.retries, len(BACKOFF) - 1)], self.deadline - time.monotonic())
            if delay <= 0:
                break
            report(f"WAIT {self.stats()} stage={stage} attempt={count} delay={delay:.1f}s reason={reason}")
            before = time.monotonic()
            time.sleep(min(delay, max(0, self.deadline - before)))
            self.waited += time.monotonic() - before
        raise TimeoutError(f"{self.stats()} stage={stage} attempts={count} last={reason}. "
                           "PyPI visibility budget exhausted. Check the release and rerun only `verify`.")

    @staticmethod
    def fetch(url, remaining, accept):
        try:
            with urlopen(Request(url, headers={"Accept": accept}), timeout=min(30, remaining)) as response:
                return response.read()
        except (URLError, TimeoutError) as exc:
            if isinstance(exc, HTTPError) and exc.code not in (404, 429) and exc.code < 500:
                raise
            if isinstance(exc, URLError) and isinstance(exc.reason, PermissionError):
                raise
            raise NotVisible(str(exc) or type(exc).__name__) from exc

    def download(self):
        url = f"https://pypi.org/pypi/{NAME}/{self.version}/json"
        data = json.loads(self.wait("version", lambda left, _: self.fetch(url, left, "application/json")))
        require(data["info"]["name"] == NAME and data["info"]["version"] == self.version,
                "wrong PyPI release")
        require(len(data["urls"]) == 1, "expected exactly one PyPI release file")
        item, = data["urls"]
        require(item["filename"] == self.wheel and not item["yanked"]
                and item.get("digests", {}).get("sha256") == self.digest, "PyPI release conflicts with expected wheel")
        self.url = item["url"]
        require(self.url.startswith("https://files.pythonhosted.org/") and self.url.endswith("/" + self.wheel),
                "unexpected PyPI wheel URL")
        payload = self.wait("wheel", lambda left, _: self.fetch(self.url, left, "application/octet-stream"))
        require(sha(payload) == self.digest, "PyPI wheel digest mismatch")
        return payload

    def check_index(self):
        def probe(remaining, _):
            data = json.loads(self.fetch(SIMPLE, remaining, "application/vnd.pypi.simple.v1+json"))
            require(data["name"] == NAME, "wrong Simple project")
            self.check_files(data["files"])

        def html(remaining, _):
            parser = SimpleLinks()
            parser.feed(self.fetch(SIMPLE, remaining, "text/html").decode())
            parser.close()
            require(parser.files, "no Simple file links")
            self.check_files(parser.files)

        self.wait("simple-json", probe)
        self.wait("simple-html", html)

    def check_files(self, files):
        require(isinstance(files, list), "malformed Simple file list")
        matches = [item for item in files if item["url"] == self.url or
                   re.search(rf"-{re.escape(self.version)}(?:-|\.tar\.gz$|\.zip$)", item["filename"])]
        if not matches:
            raise NotVisible(f"{self.wheel} absent")
        require(len(matches) == 1, "multiple Simple files for the target version")
        item, = matches
        require(item["filename"] == self.wheel and item["url"] == self.url
                and not item.get("yanked") and item.get("hashes", {}).get("sha256") == self.digest,
                "Simple index conflicts with expected wheel")

    def resolve(self, cmd, *, cwd, env):
        """Only resolve a read-only uvx version probe or an exact tool install."""
        pin = f"{NAME}=={self.version}"
        uvx = cmd == ["uvx", f"{NAME}@{self.version}", "--version"]
        install = ["uv", "tool", "install"]
        require(uvx or cmd in (install + [pin], install + ["--force", pin]), "unsafe resolver command")
        stage = "uvx" if uvx else "uv-tool-reinstall" if "--force" in cmd else "uv-tool-install"
        # Exact uv 0.8.4 solver diagnostic. Additional output or hints are ambiguous.
        kind = "tool dependencies" if uvx else "dependencies"
        missing = (f"× No solution found when resolving {kind}: ╰─▶ Because there is no version of {pin} "
                   f"and you require {pin}, we can conclude that your requirements are unsatisfiable.")

        def attempt(remaining, retry):
            args = cmd
            if retry:
                pos = 1 if uvx else 3
                args = cmd[:pos] + ["--refresh-package", NAME] + cmd[pos:]
            result = subprocess.run(args, cwd=cwd, env=env, text=True, capture_output=True,
                                    timeout=min(120, remaining))
            if result.returncode == 1 and not result.stdout and " ".join(result.stderr.split()) == missing:
                raise NotVisible(f"no version of {pin}")
            require(result.returncode == 0, f"{stage} exit {result.returncode}: "
                    + (result.stdout + result.stderr)[-1000:])
            if uvx:
                require(result.stdout.strip() == f"{NAME} {self.version}", "wrong uvx version")
            return result.stdout + result.stderr

        return self.wait(stage, attempt)
