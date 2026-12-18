"""Compare one installed or staged Skill with its full Git tree in sources.lock.json."""
import argparse
import json
from pathlib import Path
import runpy
import sys

from project_skill_packages import dependency_pin


SKILLS = Path(__file__).resolve().parents[2] / "skills"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name", help="individual upstream source record")
    parser.add_argument("package", type=Path, help="exact package directory or discovery link")
    args = parser.parse_args()
    try:
        records = json.loads((SKILLS / "sources.lock.json").read_bytes())["skills"]
        matches = [row for row in records if row["name"] == args.name]
        if len(matches) != 1:
            raise ValueError("expected one individual source record")
        pin = dependency_pin(args.name, {args.name: matches[0]})
        tree_id = runpy.run_path(str(SKILLS / "setup-aiwb/scripts/verify_matt_baseline.py"))["tree_id"]
        package = args.package.expanduser().resolve(strict=True)
        actual = tree_id(package).hex()
        if actual != pin["tree_digest"]:
            raise ValueError(f"{package}: expected {pin['tree_digest']}, found {actual}")
    except (OSError, RuntimeError, KeyError, ValueError) as error:
        print(f"{args.name}: {error}", file=sys.stderr)
        return 1
    print(f"{args.name} {pin['revision']}:{pin['source_path']} {actual} {package}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
