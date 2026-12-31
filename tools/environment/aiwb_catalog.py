"""Validate the pinned distribution graph independently of the project state."""
import hashlib
import json
from pathlib import Path
import re
from typing import NamedTuple

ENVIRONMENT_FILES = ("env.py", "external_profile.py")
SHARED_SKILLS = "c3166bdb782207658675703abc67362a95446457c96e1915cabfa2b50f6b59df"


# The first release had one receipt, without a selection or a catalog.
LEGACY = {
    "version": "0.1.0", "name": "test-design", "source": "repo:skills/test-design",
    "revision": "70719c11d8dce4ed6da4565d1ab2b1da501174b3",
    "files": {
        "SKILL.md": "3db198f350ea04d0e1fc3632915fb94a630fb6bfe53c9d3f8a39ae086e0043b5",
        "agents/openai.yaml": "da68867ffec2c4f3caa70662da28d600dff006bd9c086aceb066c79448a45606",
        "assets/design-template.md": "856972094edb0ac0998c6ad8f8ac95152391dbf98e91e639fef9bc6ce8060888",
    },
}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


class Release(NamedTuple):
    version: str
    revision: str
    manifest_sha: str
    wheel_sha: str


def version_key(number):
    require(re.fullmatch(r"(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}", number),
            "expected a stable X.Y.Z version")
    return tuple(map(int, number.split(".")))


def index_releases(entries):
    """Reject duplicate or out-of-order pins before building the lookup."""
    releases = {}
    previous = ()
    for pin in entries:
        key = version_key(pin.version)
        require(key > previous and re.fullmatch("[0-9a-f]{40}", pin.revision)
                and all(re.fullmatch("[0-9a-f]{64}", value) for value in (pin.manifest_sha, pin.wheel_sha)),
                f"invalid or out-of-order release: {pin.version}")
        releases[pin.version] = pin
        previous = key
    return releases


# Official wheels in ascending release order. 0.1.0 uses a singleton receipt.
# The release harness checks the canonical source.json and each wheel separately.
RELEASES = index_releases((
    Release(LEGACY["version"], LEGACY["revision"],
            "0105dccd99275b7dd4e77c7fc388d61ae918e6be78dcf18dff90beb888604ed0",
            "9b7f7e23157f0fac66f73b083b668d4f5976a309148ad3adba07e9090ab561d2"),
    Release("0.2.0", "4395572d5dc6726ee0a3eaf32b202902a1a41090",
            "f4c1b0092a76f321f6f4f47ce8cfc61143d5e3ded44f93928116ea9ffa609403",
            "ce2c30090dd68d9d843e8e75e1f5d31374f3c38953e4019215858223847d6a87"),
    Release("0.3.0", "3003eb073c6ecb6e2d8c350864f90a7c8f66b649",
            "cc07d8388fd221959f26f832627cd221f9cb8f90a4bf5d453b1195641643d4d3",
            "680dd543fe7499d42c567af929db29d50280fb94c12621ce745a5be10f9165a9"),
    Release("0.4.0", "046f8ae15fdc2efa7f3e4537866355d85adaefba",
            "d22f62f301ae2af5cce024f6a4efee6324d19185a572dd22b26f4679e37bdf62",
            "7ff2fe0b4de874320bf1747e0fd41a782a78647a2d33e9196119ced59959e924"),
    Release("0.5.0", "624ff0c1e9b81299c2518133701e3f92525f3808",
            "2184e2676863fe21546b632209cba66d8f57dcfeacf90c38f7db0982dbbe110f",
            "2956bf37de6ed689d078226fa2948cb16e700938a47fbb41bc395c7c106161f6"),
    Release("1.0.0", "afcd3dfb3ffa802a15f3b267f8e4024dabffabbd",
            "2cd298ac2d791c4d41ec238c746613145039a53daaf74e2c0a8463f18bcc6a89",
            "85ca69a6720a87e66f577305c9b5097801f7571b2d1a0a5a3f98716b567123df"),
    Release("1.0.1", "d734262cdc6f29cbfd3d2f8bd830160d9483079c",
            "c4a9a6f71cdf4e82b34b319df8b89b7cd1b963abd1f4f85fd7b0b8770216fd98",
            "01e1c18c26bf9cd9ac49a5a7af2ca7c57c97b4dc72748289a691728f1627908c"),
    Release("1.0.2", "3948ba778c2d8061990278e055fab29fcb478cf8",
            "cc9953589ac7cc8fad35d75c60428dd129c2c45e44e2ce7f75ef57c5becf8193",
            "037258b4c902d38a49732a496074a8045be6c26621d00e8163a6b572cacff922"),
    Release("1.1.0", "edcf4a2ca53350a54dd954c7cee7d872b70accbe",
            "038f57f51ca9c03a67a81107124728529ed97328436228286d9d2bbed662a54d",
            "ac64ad87ab55a6b43ade49e1ed987c5367c1e6d4173b3272ab2f88a98d2650ef"),
))


def historical_skills(version):
    """0.2.0 through 1.1.0 share one pinned file map, independently of the current wheel."""
    require(version in RELEASES and version != LEGACY["version"] and version_key(version) <= (1, 1, 0),
            "unsupported Skill release; check with the original CLI")
    shared = json.loads(Path(__file__).with_name("aiwb_skill_history.json").read_bytes())
    require(digest((json.dumps(shared, sort_keys=True) + "\n").encode()) == SHARED_SKILLS,
            "invalid historical Skill manifest")
    for package in shared["packages"].values():
        package.update(version=version, revision=RELEASES[version].revision)
    return shared


def previous_packages(catalog, version):
    require(version_key(version) < version_key(catalog["version"]), "unsupported Skill release")
    return historical_skills(version)["packages"]


def skill_selection(catalog, roots):
    """Only compare the actual selection, excluding the release identity."""
    group = closure(catalog["packages"], roots)
    packages = {name: {k: v for k, v in catalog["packages"][name].items() if k not in ("version", "revision")}
                for name in group}
    pins = {ref: catalog["references"][ref] for pkg in packages.values() for ref in pkg["depends_on"]}
    return dict(packages=packages, references=pins)


def closure(packages, names):
    selected = set()

    def include(name, path):
        require(name in packages, f"unknown Skill: {name}")
        require(name not in path, f"install_with cycle: {path + [name]}")
        if name not in selected:
            for child in packages[name]["install_with"]:
                include(child, path + [name])
            selected.add(name)

    for name in sorted(names):
        include(name, [])
    return selected


def validate(manifest, number, read):
    packages, pins = manifest["packages"], manifest["references"]
    require(manifest["version"] == number and re.fullmatch("[0-9a-f]{40}", manifest["revision"])
            and packages and not packages.keys() & pins.keys(), "invalid distribution manifest")
    groups = [] if number == "0.2.0" else ["context"]
    if number not in ("0.2.0", "0.3.0", "0.4.0"):
        groups.append("environment")
    for group in groups:
        runtime = manifest[group]
        files = runtime["files"]
        if group == "environment":
            require(set(files) == set(ENVIRONMENT_FILES), "invalid environment module list")
        else:
            require({"install_project_context.py", "project_context.py", "context_release.py",
                     "knowledge_binding.py", "project_knowledge.py", "knowledge_drafts.py",
                     "execution_policy.py", "context_io.py", "context_declaration.py"} <= files.keys(),
                    "invalid context manifest")
        require(runtime["license"] == "Apache-2.0" and isinstance(runtime["dirty"], bool)
                and files.keys() == runtime["mapping"].keys(), f"invalid {group} manifest")
        for name, expected in files.items():
            require(re.fullmatch(r"[a-z][a-z0-9_]*\.py", name)
                    and runtime["mapping"][name] == "tools/environment/" + name,
                    f"invalid {group} mapping: {name}")
            require(digest(read(group + "/" + name)) == expected, f"modified {group} resource: {name}")
    for name in [*packages, *pins]:
        require(re.fullmatch("[a-z0-9]+(-[a-z0-9]+)*", name), "invalid package name")
    closure(packages, packages)
    for name, package in packages.items():
        files = package["files"]
        require(package["name"] == name and package["source"] == "repo:skills/" + name
                and package["version"] == number and package["revision"] == manifest["revision"]
                and set(package["depends_on"]) <= pins.keys()
                and "SKILL.md" in files and files.keys() == package["mapping"].keys(),
                f"invalid package: {name}")
        for path, expected in files.items():
            mapping = package["mapping"][path]
            require(isinstance(mapping, str) and mapping.startswith("skills/" + name + "/")
                    and all(part not in ("", ".", "..") for part in mapping.split("/")),
                    f"invalid resource mapping: {mapping}")
            require(all(part not in ("", ".", "..") for part in path.split("/")),
                    f"invalid resource path: {path}")
            require(digest(read(f"skills/{name}/{path}")) == expected,
                    f"missing or modified distribution resource: {name}/{path}")
    for name, pin in pins.items():
        require(re.fullmatch("[0-9a-f]{40}", pin["tree_digest"])
                and re.fullmatch("[0-9a-f]{40}", pin["revision"]) and pin["license"],
                f"invalid fixed reference: {name}")
    return manifest
