"""Read-only release gates and isolated setup-aiwb smoke tests. Never uploads."""
import argparse
import ast
from email.parser import BytesParser
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.request import urlopen
from zipfile import ZipFile

from build_setup_aiwb import finalize_wheel

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
NAME = "setup-aiwb"
TAG = NAME + "-v"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def version_tuple(text):
    require(re.fullmatch(r"(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}", text),
            "expected a stable X.Y.Z version")
    return tuple(map(int, text.split(".")))


def filename(version, name=NAME):
    return f"{name.replace('-', '_')}-{version}-py3-none-any.whl"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def report(line):
    print(line, flush=True)
    if os.getenv("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as stream:
            print("- " + line, file=stream)


def output(**values):
    for key, value in values.items():
        report(f"{key}={value}")
        if os.getenv("GITHUB_OUTPUT"):
            with open(os.environ["GITHUB_OUTPUT"], "a") as stream:
                print(f"{key}={value}", file=stream)


def check_ref(tag, revision, version, *, prefix=TAG):
    version_tuple(version)
    require(tag == prefix + version, "tag does not match pyproject.toml")
    require(re.fullmatch("[0-9a-f]{40}", revision), "expected a full commit SHA")
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    require(head == revision, "checkout differs from requested commit")
    subprocess.run(["git", "merge-base", "--is-ancestor", revision, "origin/main"], cwd=ROOT, check=True)


def check_description(metadata, readme):
    """Check new candidates only. Earlier PyPI wheels had no long description."""
    kind = metadata.get("Description-Content-Type", "").split(";")[0].strip().lower()
    require(kind == "text/markdown", "expected a Markdown wheel description")
    body = metadata.get_payload(decode=True)
    require(body and body.strip() and body.strip() == readme.read_bytes().strip(),
            "missing wheel description or different from package README")


def inspect_wheel(wheel, version, revision=None):
    require(wheel.name == filename(version), "unexpected wheel filename")
    with tempfile.TemporaryDirectory() as tmp:
        verified = Path(tmp) / wheel.name
        finalize_wheel(wheel, verified)
        require(verified.read_bytes() == wheel.read_bytes(), "non-standard RECORD encoding")
    with ZipFile(wheel) as z:
        require(len(set(z.namelist())) == len(z.namelist()), "duplicate wheel entries")
        info = f"setup_aiwb-{version}.dist-info"
        metadata = BytesParser().parsebytes(z.read(info + "/METADATA"))
        require(metadata["Name"] == NAME and metadata["Version"] == version, "wheel metadata mismatch")
        license_data = z.read(info + "/licenses/LICENSE")
        source = json.loads(z.read("setup_aiwb/source.json"))
        cli = z.read("setup_aiwb/__init__.py")
        require(license_data.strip() and re.fullmatch("[0-9a-f]{40}", source["revision"]), "missing provenance")
        if revision:
            check_description(metadata, HERE / "setup_aiwb/README.md")
            require(source["revision"] == revision and license_data == (ROOT / "LICENSE").read_bytes()
                    and cli == (HERE / "setup_aiwb/cli.py").read_bytes(), "wheel differs from checkout")
        files = {path[len("setup_aiwb/skill/"):]: sha(z.read(path)) for path in z.namelist()
                 if path.startswith("setup_aiwb/skill/") and not path.endswith("/")}
        require("SKILL.md" in files and files == source["files"], "Skill manifest mismatch")
    # Read the target CLI's supported predecessor without executing the distribution.
    predecessors = [ast.literal_eval(node.value) for node in ast.parse(cli).body
                    if isinstance(node, ast.Assign) and any(
                        isinstance(t, ast.Name) and t.id == "PREVIOUS" for t in node.targets)]
    require(len(predecessors) == 1, "expected one supported PREVIOUS version in target CLI")
    previous = predecessors[0]
    require(version_tuple(previous) < version_tuple(version), "invalid upgrade source")
    return source, previous


def download(url):
    with urlopen(url, timeout=30) as response:
        return response.read()


def published(version, expected, attempts=1, *, name=NAME):
    """Only an absent version permits upload. Retry propagation errors, never a conflict."""
    version_tuple(version)
    require(re.fullmatch("[0-9a-f]{64}", expected), "invalid expected SHA-256")
    metadata_url = f"https://pypi.org/pypi/{name}/{version}/json"
    for attempt in range(attempts):
        try:
            data = json.loads(download(metadata_url))
            item, = data["urls"]
            require(item["filename"] == filename(version, name) and not item["yanked"]
                    and item["digests"]["sha256"] == expected, "existing PyPI release conflicts with candidate")
            require(item["url"].startswith("https://files.pythonhosted.org/"), "unexpected wheel host")
            payload = download(item["url"])
            require(sha(payload) == expected, "PyPI wheel digest mismatch")
            return payload
        except (URLError, TimeoutError) as exc:
            if isinstance(exc, HTTPError):
                if exc.code == 404 and attempts == 1 and exc.filename == metadata_url:
                    return None
                if exc.code not in (404, 429) and exc.code < 500:
                    raise
            if attempt + 1 == attempts:
                raise
            time.sleep(10)


def snapshot(root):
    return {str(p.relative_to(root)): ("link", os.readlink(p)) if p.is_symlink()
            else ("file", sha(p.read_bytes())) if p.is_file() else ("directory",)
            for p in root.rglob("*")}


def smoke(version, source, previous, wheel=None):
    """Use separate clean homes and uv caches for first install and upgrade."""
    target = ["--from", str(wheel.resolve()), NAME] if wheel else [f"{NAME}@{version}"]
    old = [f"{NAME}@{previous}"]
    for fresh in (True, False):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            home, project = base / "home", base / "project"
            home.mkdir()
            project.mkdir()
            env = dict(HOME=str(home), PATH=os.environ["PATH"], TMPDIR=str(base),
                       UV_DEFAULT_INDEX="https://pypi.org/simple", UV_NO_CONFIG="1",
                       UV_CACHE_DIR=str(base / "cache"), UV_TOOL_DIR=str(base / "tools"),
                       UV_PYTHON_DOWNLOADS="never", GIT_CONFIG_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0")
            subprocess.run(["git", "init", "-q"], cwd=project, env=env, check=True)
            initial_project = snapshot(project)

            def run(tool, action, *scope):
                cmd = ["uvx", *tool, action, *(scope or ("--global",))]
                print(*cmd, flush=True)
                result = subprocess.run(cmd, cwd=project, env=env, timeout=180, check=True,
                                        stdout=subprocess.PIPE, text=True)
                print(result.stdout, end="", flush=True)
                require("PASS" in result.stdout, "missing CLI success")
                return result.stdout

            shared = home / ".agents/skills"
            releases = home / ".local/share" / NAME
            current = releases / version
            prior = releases / previous
            run(target if fresh else old, "install")
            if not fresh:
                run(old, "check")
                (shared / "unrelated").write_text("keep")
                original = snapshot(prior)
                require("installation.json" in original, "missing previous installation record")
                entries = snapshot(shared), snapshot(home / ".claude/skills")
                run(target, "update")
                require(snapshot(current / "backup" / previous) == original, "backup differs from original")
            run(target, "check")
            require(run(target, "check", "--project", str(project)).count("scope=global") == 2,
                    "project did not resolve both global packages")
            receipt = json.loads((current / "installation.json").read_bytes())
            require(receipt["version"] == version and receipt["skill"] == source
                    and (shared / NAME).resolve() == (home / ".claude/skills" / NAME).resolve() == current / NAME,
                    "unexpected active release")
            if not fresh:
                run(target, "rollback")
                run(old, "check")
                require(snapshot(prior) == original and entries == (snapshot(shared), snapshot(home / ".claude/skills")),
                        "rollback changed files or discovery entries")
            require(snapshot(project) == initial_project, "target project changed")
            report("PASS fresh installation" if fresh else "PASS upgrade, backup and rollback")


def candidate(args):
    import tomllib

    version = tomllib.loads((HERE / "setup_aiwb/pyproject.toml").read_text())["project"]["version"]
    check_ref(args.tag, args.revision, version)
    report(f"tag={args.tag} commit={args.revision}")
    args.out_dir = args.out_dir.resolve()
    require(not args.out_dir.exists() or not any(args.out_dir.iterdir()), "use an empty output directory")
    subprocess.run([sys.executable, "-B", str(HERE / "build_setup_aiwb.py"), "--revision", args.revision,
                    "--out-dir", str(args.out_dir)], cwd=ROOT, check=True)
    wheel = args.out_dir / filename(version)
    source, previous = inspect_wheel(wheel, version, args.revision)
    digest = sha(wheel.read_bytes())
    output(version=version, previous=previous, digest=digest)
    report(f"[PyPI {version}](https://pypi.org/project/{NAME}/{version}/)")
    smoke(version, source, previous, wheel)
    require(sha(wheel.read_bytes()) == digest, "wheel changed during acceptance")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="mode", required=True)
    build = commands.add_parser("candidate")
    build.add_argument("--tag", required=True)
    build.add_argument("--revision", required=True)
    build.add_argument("--out-dir", type=Path, required=True)
    for mode in ("gate", "verify"):
        command = commands.add_parser(mode)
        command.add_argument("--version", required=True)
        command.add_argument("--sha256", required=True)
    args = parser.parse_args()
    if args.mode == "candidate":
        return candidate(args)
    version = args.version
    payload = published(version, args.sha256, attempts=1 if args.mode == "gate" else 8)
    if args.mode == "gate":
        return output(upload="true" if payload is None else "false")
    with tempfile.TemporaryDirectory() as tmp:
        wheel = Path(tmp) / filename(version)
        wheel.write_bytes(payload)
        source, previous = inspect_wheel(wheel, version)
    report(f"[PyPI {version}](https://pypi.org/project/{NAME}/{version}/) SHA-256 {args.sha256}")
    report(f"previous={previous} source={source['revision']}")
    smoke(version, source, previous)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        report(f"FAILED {type(exc).__name__}: {exc}")
        sys.exit(1)
