"""Build only the setup-aiwb wheel, using Skill resources from a full AIWB commit."""
import argparse
import base64
import csv
import hashlib
import io
import json
from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile
from zipfile import ZipFile

from env import parse_frontmatter_text, render_skill
from project_skill_packages import PinnedSource, active_package, dependency_pin, validate_references

HERE = Path(__file__).resolve().parent
NAME = "setup-aiwb"


def stage(root, revision, dest):
    source = PinnedSource(root, revision)
    profile = json.loads(source.read("tools/environment/profiles/home-mac.json"))
    records = {row["name"]: row for row in json.loads(source.read("skills/sources.lock.json"))["skills"]}
    component, = [row for row in profile["components"] if row["id"] == NAME]
    _, files = active_package(source, component, records[NAME], [NAME], root,
                              render_skill, parse_frontmatter_text)
    # The standalone distribution also ships the schema omitted by legacy Profiles.
    schema = "templates/project-context.schema.json"
    files[schema] = source.read(f"skills/{NAME}/{schema}")
    validate_references({NAME: files})
    package = dest / "src/setup_aiwb"
    for path, data in files.items():
        target = package / "skill" / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    verifier = runpy.run_path(str(package / "skill/scripts/verify_matt_baseline.py"))
    dependency, = records[NAME]["depends_on"]
    pin = dependency_pin(dependency, records)
    if (verifier["ENTRY"].name != dependency or
            verifier["SOURCE"] != dict(repository=pin["source"], commit=pin["revision"],
                                        path=pin["source_path"], tree=pin["tree_digest"]) or
            verifier["PROJECT_PIN"] != records[dependency]["project_pin"]):
        raise ValueError("baseline verifier and fixed dependency record disagree")
    manifest = {"revision": revision, "source": records[NAME]["source"],
                "files": {p: hashlib.sha256(data).hexdigest() for p, data in files.items()}}
    (package / "source.json").write_text(json.dumps(manifest, sort_keys=True) + "\n")
    (dest / "LICENSE").write_bytes(source.read("LICENSE"))
    shutil.copyfile(HERE / "setup_aiwb/cli.py", package / "__init__.py")
    for name in ("pyproject.toml", "README.md"):
        shutil.copyfile(HERE / "setup_aiwb" / name, dest / name)


def finalize_wheel(wheel, destination):
    """uv 0.8.4 emits hex SHA-256 in RECORD. Verify before converting to unpadded base64url."""
    with ZipFile(wheel) as archive:
        record, = [name for name in archive.namelist() if name.endswith(".dist-info/RECORD")]
        rows = list(csv.reader(io.StringIO(archive.read(record).decode())))
        if {row[0] for row in rows} != {f.filename for f in archive.infolist() if not f.is_dir()}:
            raise ValueError("wheel RECORD file list mismatch")
        changed = False
        for row in rows:
            name, recorded, size = row
            if name == record:
                continue
            data = archive.read(name)
            digest = hashlib.sha256(data)
            expected = "sha256=" + base64.urlsafe_b64encode(digest.digest()).decode().rstrip("=")
            if int(size) != len(data) or recorded not in (expected, "sha256=" + digest.hexdigest()):
                raise ValueError(f"wheel RECORD mismatch: {name}")
            if recorded != expected:
                row[1] = expected
                changed = True
        if not changed:
            shutil.copyfile(wheel, destination)
            return
        output = io.StringIO()
        csv.writer(output, lineterminator="\n").writerows(rows)
        with ZipFile(destination, "w") as result:
            for info in archive.infolist():
                result.writestr(info, output.getvalue().encode() if info.filename == record else archive.read(info))


def build_wheel(stage_package, revision, out_dir):
    with tempfile.TemporaryDirectory() as tmp:
        stage_package(HERE.parents[1], revision, Path(tmp))
        dist = Path(tmp) / "dist"
        subprocess.run(["uv", "build", "--wheel", "--out-dir", str(dist), tmp], check=True)
        wheel, = dist.glob("*.whl")
        out_dir.mkdir(parents=True, exist_ok=True)
        destination = out_dir / wheel.name
        finalize_wheel(wheel, destination)
        return destination


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--out-dir", required=True, type=Path)
    args = parser.parse_args()
    print(build_wheel(stage, args.revision, args.out_dir))


if __name__ == "__main__":
    main()
