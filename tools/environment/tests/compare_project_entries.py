"""Fixed offline reads. Run from the trusted checkout under test, with a local Matt Git source."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path.cwd() / "tools/environment/tests"))
from test_skill_read import DeliveryStages, Entry, HERE
from env import parse_frontmatter_text, render_skill
from project_skill_packages import PinnedSource, active_package, git
from skill_read import load_stage, package_digest


def upstream(repo, name):
    records = json.loads((HERE.parents[2] / "skills/sources.lock.json").read_bytes())["skills"]
    record = next(row for row in records if row["name"] == "matt-pocock-engineering-skills")
    source = PinnedSource(repo, record["revision"])
    root = source.revision + ":" + record["source_path"]
    assert git(repo, "rev-parse", root).decode().strip() == record["tree_digest"]
    group = "productivity" if name == "grilling" else "engineering"
    path = f"{group}/{name}"
    names = git(repo, "ls-tree", "-r", "--name-only", root + "/" + path).decode().splitlines()
    return {key: source.read(f"{record['source_path']}/{path}/{key}") for key in names}


def local(name):
    class Source:
        revision = "fixture"

        def read(self, path):
            return (HERE.parents[2] / path).read_bytes()

    profile = json.loads((HERE.parent / "profiles/home-mac.json").read_bytes())
    component = next(c for c in profile["components"] if c["id"] == name)
    return active_package(Source(), component, {}, {name}, HERE, render_skill, parse_frontmatter_text)[1]


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode()


def measure(case, packages, *reads):
    cards = {n: parse_frontmatter_text(files["SKILL.md"].decode())[0]["description"]
             for n, files in packages.items()}
    paths, size, required = [], 0, 0
    for read in reads:
        assert read["mode"] in ("direct", "selected", "full"), (case, read["reason"])
        docs = {p: read["documents"][p] for p in read["required"]}
        operations = ["preflight", "design", "review"] if case == "spec+review" else [case]
        data = encode(dict(cards=cards, owner=read["owner"], operations=operations, documents=docs))
        # Decode the actual local request in a separate process. Never evaluate its content.
        receipt = subprocess.check_output([sys.executable, "-IB", "-c",
            "import json,sys; print(json.dumps({p:len(s.encode()) for p,s in "
            "json.load(sys.stdin)['documents'].items()}))"], input=data)
        lengths = json.loads(receipt)
        assert list(lengths) == read["required"] and sum(lengths.values()) == read["required_bytes"]
        paths.extend(lengths)
        size += len(data)
        required += sum(lengths.values())
    print(json.dumps(dict(case=case, requests=len(reads), paths=paths, duplicate_paths=len(paths)-len(set(paths)),
                          card_bytes=len(encode(cards))*len(reads), required_bytes=required, request_bytes=size)))


def compare(repo, original):
    for intent in ("read", "fix"):
        direct = load_stage(intent=intent, name=None, operations=[intent], packages={}, pin=None)
        assert direct["mode"] == "direct"
        measure(intent, {}, direct)
    DeliveryStages.setUpClass()
    selected = DeliveryStages().stage("preflight", "design", "review", intent="delivery")
    assert selected["mode"] == "selected"
    measure("spec+review", DeliveryStages.packages, selected)
    for intent, owner, deps in [("handoff", "handoff-to-dev", []), ("clarify", "grilling", []),
                                ("steelman", "steelman-grill", ["grilling"])]:
        packages = {n: upstream(repo, n) if n == "grilling" else local(n) for n in [owner, *deps]}
        args = dict(packages=packages, pin=package_digest(packages), operations=[intent])
        if original:
            reads = [load_stage(name=n, manual=True, **args) for n in packages]
        else:
            policy = dict(sources={n: [package_digest({n: f})] for n, f in packages.items()},
                          capabilities=["fresh-context"])
            reads = [load_stage(name=owner, intent=intent, scope=Entry.scope, manual=intent == "clarify",
                                grant=dict(scope=Entry.scope, actions=["handoff"] if intent == "handoff" else []),
                                policy=policy, **args)]
        assert [p for r in reads for p in r["required"]] == [n + "/SKILL.md" for n in packages]
        measure(intent, packages, *reads)
    if not original:
        packages = {n: upstream(repo, n) for n in ("grill-with-docs", "grilling", "domain-modeling")}
        policy = dict(sources={n: [package_digest({n: f})] for n, f in packages.items()},
                      capabilities=["fresh-context", "skill-tool"])
        for manual in (False, True):
            result = load_stage(intent="grill-with-docs", name="grill-with-docs", operations=["grill-with-docs"],
                                packages=packages, pin=package_digest(packages), manual=manual, policy=policy,
                                scope=Entry.scope, grant=dict(scope=Entry.scope, actions=["write-domain"]))
            assert result["required"] == [n + "/SKILL.md" for n in packages], result["reason"]
        measure("grill-with-docs", packages, result)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without Python optimization.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("--original", action="store_true", help="use separate manual reads for the earlier checkout")
    args = parser.parse_args()
    compare(args.repo, args.original)
