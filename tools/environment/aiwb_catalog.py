"""Validate the pinned distribution graph independently of the project state."""
import hashlib
import json
import re

ENVIRONMENT_FILES = ("env.py", "external_profile.py")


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

# (source revision, SHA-256 of canonical source.json) from the official wheels.
# These releases share the exact same Skill bytes, dependency pins and mappings.
# The release harness checks this against each wheel, including the candidate.
SKILL_RELEASES = {
    "0.2.0": ("4395572d5dc6726ee0a3eaf32b202902a1a41090",
              "f4c1b0092a76f321f6f4f47ce8cfc61143d5e3ded44f93928116ea9ffa609403"),
    "0.3.0": ("3003eb073c6ecb6e2d8c350864f90a7c8f66b649",
              "cc07d8388fd221959f26f832627cd221f9cb8f90a4bf5d453b1195641643d4d3"),
    "0.4.0": ("046f8ae15fdc2efa7f3e4537866355d85adaefba",
              "d22f62f301ae2af5cce024f6a4efee6324d19185a572dd22b26f4679e37bdf62"),
    "0.5.0": ("624ff0c1e9b81299c2518133701e3f92525f3808",
              "2184e2676863fe21546b632209cba66d8f57dcfeacf90c38f7db0982dbbe110f"),
    "1.0.0": ("afcd3dfb3ffa802a15f3b267f8e4024dabffabbd",
              "2cd298ac2d791c4d41ec238c746613145039a53daaf74e2c0a8463f18bcc6a89"),
}
SHARED_SKILLS = "c3166bdb782207658675703abc67362a95446457c96e1915cabfa2b50f6b59df"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def previous_packages(catalog, version):
    """Reconstruct only proven, byte-identical packages, never trust a receipt as a manifest."""
    require(version in SKILL_RELEASES, "unsupported Skill release; check with the original CLI")
    packages = {name: {k: v for k, v in pkg.items() if k not in ("version", "revision")}
                for name, pkg in catalog["packages"].items()}
    shared = dict(packages=packages, references=catalog["references"])
    require(digest((json.dumps(shared, sort_keys=True) + "\n").encode()) == SHARED_SKILLS,
            "Skill files or dependencies differ; cannot migrate receipts in place")
    return {name: dict(pkg, version=version, revision=SKILL_RELEASES[version][0])
            for name, pkg in packages.items()}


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
            require(all(part not in ("", ".", "..") for part in path.split("/")),
                    f"invalid resource path: {path}")
            require(digest(read(f"skills/{name}/{path}")) == expected,
                    f"missing or modified distribution resource: {name}/{path}")
    for name, pin in pins.items():
        require(re.fullmatch("[0-9a-f]{40}", pin["tree_digest"])
                and re.fullmatch("[0-9a-f]{40}", pin["revision"]) and pin["license"],
                f"invalid fixed reference: {name}")
    return manifest
