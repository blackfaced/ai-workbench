"""Offline selection against a real synthetic package. No installed client required."""
import json
import os
import subprocess
import tempfile
from pathlib import Path
import sys
import unittest
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from project_skill_packages import SLOT, check_global_duplicates, check_package
from behavior_replay.replay import evaluate
from skill_read import load_skill, load_stage, package_digest


SUITE = HERE / "behavior_replay"


def parcel():
    fixture = json.loads((SUITE / "parcel.json").read_bytes())
    body = "---\nname: parcel\ndescription: Read a parcel or inspect its archive.\n---\n"
    body += fixture["common"] + " 保留用户选择。\n"
    routes = {}
    for operation, spec in fixture["commands"].items():
        heading = "## " + operation.title()
        body += f"\n{heading}\n{spec['instructions']}\n"
        routes[operation] = [heading, *spec.get("requires", [])]
    body += "\n## Shared\nKeep [policy](../support/SKILL.md) in effect.\n"
    packages = {"parcel": {"SKILL.md": body.encode()},
                "support": {"SKILL.md": b"---\nname: support\ndescription: Common policy\n---\nRead only.\n"}}
    for path, text in fixture["files"].items():
        packages["parcel"][path] = text.encode()
    return packages, routes


class Entry(unittest.TestCase):
    scope = dict(repository="example/garden", task_id="lilac", target="proposal", contract="v1")

    def request(self, name, intent, **options):
        raw = f"---\nname: {name}\ndescription: Synthetic entry\n---\n# Original\n".encode()
        packages = {name: {"SKILL.md": raw}}
        return load_stage(name=name, intent=intent, operations=[intent], packages=packages,
                          pin=package_digest(packages), **options)

    def test_draft_does_not_load_a_publisher(self):
        for name in ("to-spec", "to-tickets"):
            result = self.request(name, "draft")
            self.assertEqual(result["required"], [])
            self.assertIsNone(result["owner"])
            self.assertEqual(result["documents"], {})

    def test_lightweight_and_exclusive_owners(self):
        for intent in ("read", "fix", "draft", "continue", "files"):
            for name in ("deliver-spec", "implement", "memorynexus-task-entry"):
                result = self.request(name, intent, manual=True)
                self.assertEqual((result["mode"], result["required"]), ("direct", []))
        for name in ("implement-spec", "implement-batch", "implement", "to-spec", "to-tickets"):
            result = self.request(name, "delivery", manual=True)
            self.assertEqual((result["mode"], result["documents"]), ("blocked", {}))
        for intent in ("unknown", "", None, ["delivery", "standalone-implement"]):
            self.assertEqual(self.request("implement", intent)["mode"], "blocked")

    def test_named_memory_and_existing_binding_are_separate(self):
        named, native = "memorynexus-task-entry", "memorynexus-task-memory"
        self.assertEqual(self.request(native, "named-memory")["mode"], "blocked")
        self.assertEqual(self.request(named, "bound-memory")["mode"], "blocked")
        # A freestanding namesake cannot stand in for the verified native installation.
        result = self.request(native, "bound-memory", manual=True)
        self.assertEqual((result["mode"], result["reason"], result["required"]),
                         ("blocked", "use_native_binding", []))
        for name in (named, native):
            self.assertEqual(self.request(name, "continue")["mode"], "direct")
            self.assertEqual(self.request(name, "files")["required"], [])

    def test_named_memory_package_reaches_read_only_selection(self):
        name = "memorynexus-task-entry"
        root = HERE.parents[2] / "skills" / name
        files = {"SKILL.md": (root / "SKILL.md").read_bytes()}
        for pattern in ("scripts/*.py", "references/*.md", "references/*.json"):
            files.update({path.relative_to(root).as_posix(): path.read_bytes() for path in root.glob(pattern)})
        packages = {name: files}
        result = load_stage(name=name, operations=["lookup"], intent="named-memory",
                            packages=packages, pin=package_digest(packages))
        self.assertEqual(result["required"], [name + "/SKILL.md"], result["reason"])
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            index = home / "index.json"
            tasks = [dict(name="Garden", description="Fixture", aliases=[],
                          task_id=f"ded45041-3186-45f3-9a25-50982c30c81{i}",
                          binding=str(home / f"absent-{i}.json")) for i in (1, 2)]
            index.write_text(json.dumps(dict(schema_version=1, tasks=tasks)))
            index.chmod(0o600)
            before = index.read_bytes()
            output = subprocess.check_output(
                [sys.executable, "-IB", str(root / "scripts/lookup.py"),
                 "--index", str(index), "--name", "Garden"], env={"HOME": directory, "PATH": os.environ["PATH"]})
            self.assertEqual(json.loads(output)["status"], "choose")
            self.assertEqual(index.read_bytes(), before)
            self.assertEqual(list(home.iterdir()), [index])

    def test_ticket_destination_and_label_are_independent(self):
        def tickets(actions, **options):
            return self.request("to-tickets", "publish-tickets", scope=self.scope,
                                grant=dict(scope=self.scope, actions=actions), **options)

        self.assertEqual(tickets(["publish-tickets"])["reason"], "verify_authority")
        for mode, action, wrong in (("no-label", "publish-tickets", "write-tickets"),
                                    ("local", "write-tickets", "publish-tickets")):
            result = tickets([action], ticket_mode=mode)
            self.assertEqual((result["ticket_mode"], result["required"]), (mode, ["to-tickets/SKILL.md"]))
            for missing in ([], [wrong], ["label"], None):
                self.assertEqual(tickets(missing, ticket_mode=mode)["mode"], "blocked")
        for invalid in ("", None, "other"):
            self.assertEqual(tickets(["publish-tickets", "label"], ticket_mode=invalid)["mode"], "blocked")
        spec = self.request("to-spec", "publish-spec", scope=self.scope, ticket_mode="no-label",
                            grant=dict(scope=self.scope, actions=["publish-spec"]))
        self.assertEqual(spec["mode"], "blocked")

    def test_live_action_checks_precede_even_full_selection(self):
        for intent, name, actions in (("publish-spec", "to-spec", ["publish-spec", "label"]),
                                      ("publish-tickets", "to-tickets", ["publish-tickets", "label"]),
                                      ("standalone-implement", "implement", ["commit"])):
            def read(grant):
                return self.request(name, intent, scope=self.scope, grant=grant, manual=True)

            grant = dict(scope=self.scope, actions=actions)
            self.assertEqual(read(grant)["required"], [name + "/SKILL.md"])
            for stale in (None, dict(grant, paused=True), dict(grant, actions=actions[:-1]),
                          dict(grant, actions=["read", "dispatch", "label"]),
                          dict(grant, scope=dict(self.scope, task_id="other")),
                          dict(grant, scope=dict(self.scope, contract="v2"))):
                result = read(stale)
                self.assertEqual((result["reason"], result["required"]), ("verify_authority", []))
            self.assertIsNone(self.request(name, "draft", scope=self.scope, grant=grant)["owner"])


class ProjectPolicy(unittest.TestCase):
    def read(self, intent, name, *deps, actions=(), capabilities=(), change=None, **options):
        packages = {n: {"SKILL.md": f"---\nname: {n}\ndescription: Original\n---\n{n}\n".encode()}
                    for n in (name, *deps)}
        policy = dict(sources={n: [package_digest({n: files})] for n, files in packages.items()},
                      capabilities=list(capabilities))
        if change:
            change(packages, policy)
        return load_stage(intent=intent, name=name, packages=packages, pin=package_digest(packages),
                          operations=options.pop("operations", [intent]), policy=policy,
                          scope=Entry.scope, grant=dict(scope=Entry.scope, actions=list(actions)), **options)

    def test_original_and_enhanced_share_a_single_interview(self):
        caps = ["fresh-context"]
        plain = self.read("clarify", "grilling", capabilities=caps)
        self.assertEqual(plain["required"], ["grilling/SKILL.md"])
        for manual in (True, False):
            enhanced = self.read("steelman", "steelman-grill", "grilling",
                                 capabilities=caps, manual=manual)
            self.assertEqual(enhanced["owner"], "steelman-grill")
            self.assertEqual(enhanced["required"], ["steelman-grill/SKILL.md", "grilling/SKILL.md"])
            self.assertEqual(enhanced["required_bytes"], sum(len(s.encode()) for s in enhanced["documents"].values()))
            for deps in [(), ("grilling", "implement"), ("grilling", "domain-modeling")]:
                self.assertEqual(self.read("steelman", "steelman-grill", *deps,
                                           capabilities=caps, manual=manual)["documents"], {})
        self.assertEqual(self.read("clarify", "grilling")["reason"], "missing_capability")
        self.assertEqual(self.read("clarify", "grilling", operations=["clarify", "publish-spec"],
                                   capabilities=caps)["mode"], "blocked")

    def test_conflict_stale_or_false_dependency_never_uses_a_namesake(self):
        def impostor(packages, policy):
            packages["grilling"]["SKILL.md"] = packages["steelman-grill"]["SKILL.md"]
            policy["sources"]["grilling"] = [package_digest({"grilling": packages["grilling"]})]

        for change in (lambda p, c: c["sources"].pop("grilling"),
                       lambda p, c: c["sources"]["grilling"].append("other"),
                       lambda p, c: p["grilling"].update({"extra": b"changed"}), impostor):
            result = self.read("steelman", "steelman-grill", "grilling", capabilities=["fresh-context"],
                               manual=True, change=change)
            self.assertEqual((result["mode"], result["documents"]), ("blocked", {}))

    def test_compatibility_alias_delegates_once_and_needs_native_support(self):
        for caps in ([], ["fresh-context"], ["skill-tool"], ["fresh-context", "skill-tool"]):
            result = self.read("grill-me", "grill-me", "grilling", capabilities=caps, manual=True)
            self.assertEqual(result["required"], ["grill-me/SKILL.md", "grilling/SKILL.md"]
                             if len(caps) == 2 else [])
        self.assertEqual(self.read("clarify", "grill-me", capabilities=["fresh-context"])["mode"], "blocked")

    def test_only_closed_markdown_examples_can_omit_relative_targets(self):
        for fence in ("```", "~~~~"):
            example = f"{fence}md\n- [Example](./src/order/GLOSSARY.md)\n"
            closed = example + fence + "\n"
            for body, valid in ((closed, True), (example, False), (example + fence[:-1], False),
                                (example + fence + "oops", False), (closed + "[Required](missing.md)", False),
                                ("[Required](missing.md)\n" + closed, False),
                                (closed.replace("md\n", "sh\n"), False)):
                def change(packages, policy):
                    files = packages["domain-modeling"]
                    files["SKILL.md"] += b"[Guide](GUIDE.md)\n"
                    files["GUIDE.md"] = body.encode()
                    policy["sources"]["domain-modeling"] = [package_digest(packages)]
                for manual in (True, False):
                    result = self.read("domain", "domain-modeling", actions=["write-domain"],
                                       change=change, manual=manual)
                    self.assertEqual(result["mode"], "full" if valid else "blocked", body)
                    if valid:
                        self.assertEqual(result["documents"]["domain-modeling/GUIDE.md"], body)

    def test_delivery_policy_rejects_unrelated_entries(self):
        self.assertEqual(self.read("delivery", "deliver-spec", "retro")["mode"], "blocked")
        self.assertEqual(self.read("delivery", "deliver-spec", "handoff-to-dev")["mode"], "blocked")
        self.assertEqual(self.read("delivery", "deliver-spec", "setup-matt-pocock-skills")["mode"], "blocked")

    def test_project_policy_cannot_imply_upstream_review_or_activation(self):
        read = Entry().request("grilling", "clarify", manual=True)
        self.assertEqual(read["mode"], "blocked")
        for caps in ([], ["skill-tool"], ["parallel-review"], ["skill-tool", "parallel-review"]):
            result = self.read("standalone-implement", "implement", capabilities=caps, actions=["commit"])
            self.assertEqual(result["mode"], "full" if len(caps) == 2 else "blocked")

    def test_domain_interview_requires_both_tools_and_the_write_grant(self):
        for caps in ([], ["fresh-context"], ["skill-tool"], ["fresh-context", "skill-tool"]):
            for actions in ([], ["write-domain"]):
                result = self.read("grill-with-docs", "grill-with-docs", "grilling", "domain-modeling",
                                   actions=actions, capabilities=caps)
                self.assertEqual(result["mode"], "full" if actions and len(caps) == 2 else "blocked")

    def test_capability_and_effect_are_separate(self):
        for intent, entry, action, caps in [
            ("handoff", "handoff-to-dev", "handoff", []),
            ("launch", "handoff-to-dev", "launch", ["remote-launch"]),
            ("resume", "handoff-to-dev", "resume", ["remote-resume"]),
            ("collect", "collect-from-dev", "collect", []),
            ("domain", "domain-modeling", "write-domain", []),
        ]:
            for other in ("setup", "resume", "handoff", "launch", "collect", "write-domain"):
                result = self.read(intent, entry, actions=[other], capabilities=caps)
                self.assertEqual(result["mode"], "full" if action == other else "blocked", intent)
            if caps:
                self.assertEqual(self.read(intent, entry, actions=[action])["mode"], "blocked")
        self.assertEqual(self.read("continue", "handoff-to-dev", actions=["resume"])["mode"], "direct")

    def test_independent_roles_and_hard_dependencies(self):
        for intent, entry, deps, caps in [
            ("design", "codebase-design", [], []), ("test-design", "test-design", [], []),
            ("tdd", "tdd", [], []), ("review", "code-review", [], ["parallel-review"]),
            ("write-agents", "writing-for-agents", [], []),
            ("write-docs", "writing-docs", ["writing-for-agents"], []),
            ("report", "self-test-report", ["writing-docs", "writing-for-agents"], []),
            ("retro", "retro", ["writing-for-agents"], ["skill-tool"]),
            ("reflect", "reflect-bug", [], []), ("lessons", "review-lessons", [], []),
            ("setup", "setup-aiwb", ["setup-matt-pocock-skills"], ["verified-baseline"]),
        ]:
            args = dict(capabilities=caps, actions=["setup"])
            result = self.read(intent, entry, *deps, **args)
            self.assertEqual(result["required"], [n + "/SKILL.md" for n in [entry, *deps]], intent)
            if deps:
                self.assertEqual(self.read(intent, entry, **args)["mode"], "blocked")
            self.assertEqual(self.read(intent, entry, *deps, "implement", **args)["mode"], "blocked")


class Selection(unittest.TestCase):
    def setUp(self):
        self.packages, routes = parcel()
        self.pin = package_digest(self.packages)
        self.plan = {"pin": self.pin, "routes": routes}

    def load(self, operation="show", **changes):
        args = dict(packages=self.packages, pin=self.pin, name="parcel",
                    plan=self.plan, operation=operation)
        return load_skill(**dict(args, **changes))

    def test_keep_shared_sections_and_relative_dependencies(self):
        report = self.load()
        self.assertEqual(report["mode"], "selected")
        docs = report["documents"]
        self.assertEqual(set(docs), {"parcel/SKILL.md", "parcel/references/fields.md", "support/SKILL.md"})
        self.assertIn("保留用户选择", docs["parcel/SKILL.md"])
        self.assertIn("## Shared", docs["parcel/SKILL.md"])
        self.assertIn("## Show", docs["parcel/SKILL.md"])
        self.assertNotIn("## Put", docs["parcel/SKILL.md"])
        self.assertLess(report["bytes"], report["full_bytes"])
        self.assertEqual(report["characters"], sum(map(len, docs.values())))
        self.assertEqual(report["bytes"], sum(len(t.encode()) for t in docs.values()))

    def test_stage_composes_routes_without_merging_action_receipts(self):
        def stage(ops, **changes):
            args = dict(name="parcel", operations=ops, packages=self.packages,
                        pin=self.pin, plan=self.plan)
            return load_stage(**dict(args, **changes))

        ops = ["show", "archive", "show"]
        result = stage(ops)
        self.assertEqual(result["owner"], "parcel")
        self.assertEqual(result["operations"], ops)
        self.assertEqual(result["mode"], "selected")
        self.assertEqual(result["required"].count("support/SKILL.md"), 1)
        entry = result["documents"]["parcel/SKILL.md"]
        self.assertEqual(entry.count("## Show"), 1)
        self.assertIn("## Archive", entry)
        self.assertNotIn("## Put", entry)
        self.assertLess(result["bytes"], self.load()["bytes"] + self.load("archive")["bytes"])
        self.assertEqual(stage(["show"])["documents"], self.load()["documents"])
        full = self.load(manual=True)["documents"]
        for fallback in (stage(["show", "unknown"]), stage(ops, manual=True),
                         stage([]), stage("show"), stage(ops, plan=None)):
            self.assertEqual(fallback["mode"], "full")
            self.assertEqual(fallback["documents"], full)
            self.assertEqual(fallback["required"], ["parcel/SKILL.md"])
        self.packages["support"]["SKILL.md"] += b"Require live approval.\n"
        self.assertEqual(stage(ops)["mode"], "blocked")
        pin = package_digest(self.packages)
        new = stage(ops, pin=pin)
        self.assertEqual(new["reason"], "changed_source")
        self.assertIn("Require live approval.", new["documents"]["support/SKILL.md"])
        del self.packages["support"]["SKILL.md"]
        self.assertEqual(stage(ops, manual=True)["required"], [])

    def test_shared_route_file_appears_once_and_unknown_does_not_partially_select(self):
        self.plan["routes"]["archive"].append("references/fields.md")
        args = dict(name="parcel", packages=self.packages, pin=self.pin, plan=self.plan)
        result = load_stage(operations=["show", "archive"], **args)
        self.assertEqual(result["mode"], "selected")
        self.assertEqual(result["required"].count("parcel/references/fields.md"), 1)
        self.assertEqual(self.load()["mode"], "full")  # Preserve the single-operation conflict policy.
        self.assertEqual(load_stage(operations=["show", "absent"], **args)["mode"], "full")

    def test_anchor_inside_fence_cannot_justify_cutting_target(self):
        self.packages["parcel"]["SKILL.md"] += (
            b"\n[required](#required)\n~~~\n### Example {#required}\n~~~\n")
        pin = package_digest(self.packages)
        result = load_stage(name="parcel", operations=["show"], packages=self.packages, pin=pin,
                            plan=dict(self.plan, pin=pin))
        self.assertEqual(result["mode"], "full")

    def test_manual_unknown_upgrade_and_rollback(self):
        full = self.load(manual=True)
        self.assertEqual(full["mode"], "full")
        self.assertEqual(full["documents"]["parcel/SKILL.md"].encode(), self.packages["parcel"]["SKILL.md"])
        self.assertEqual(self.load("audit")["documents"], full["documents"])
        self.assertEqual(self.load(plan=None)["mode"], "full")
        self.packages["parcel"]["SKILL.md"] += b"\n## New\nNew requirement.\n"
        self.assertEqual(self.load()["mode"], "blocked")
        new = self.load(pin=package_digest(self.packages))
        self.assertEqual(new["reason"], "changed_source")
        self.assertIn("New requirement", new["documents"]["parcel/SKILL.md"])
        self.assertEqual(self.load(packages=parcel()[0], manual=True), full)

    def test_invalid_plan_cannot_drop_original_instructions(self):
        original = self.load(manual=True)["documents"]
        for routes in (None, [], {"show": []}, {"show": "## Show"},
                       {"show": ["## Missing"]}, {"show": ["missing.md"]},
                       {"show": ["## Show"], "other": ["## Show"]},
                       {"show": ["## Show"], "put": ["../support/SKILL.md"]},
                       {"show": ["## Show"], "put": ["SKILL.md"]}):
            with self.subTest(routes=routes):
                result = self.load(plan=dict(self.plan, routes=routes))
                self.assertEqual(result["mode"], "full")
                self.assertEqual(result["documents"], original)

    def test_conflicting_headings_or_relative_link_fall_back(self):
        for addition in (b"\n## Archive\nDuplicate.\n", b"\n[common](references/fields.md)\n",
                         b"\n[see](#put)\n", b"\n[common][ref]\n[ref]: references/fields.md\n"):
            self.packages, _ = parcel()
            self.packages["parcel"]["SKILL.md"] += addition
            pin = package_digest(self.packages)
            result = self.load("archive", pin=pin, plan=dict(self.plan, pin=pin))
            self.assertEqual(result["mode"], "full")
            self.assertTrue(result["documents"]["parcel/SKILL.md"].encode().endswith(addition))

    def test_fenced_example_cannot_switch_off_common_policy(self):
        self.packages["parcel"]["SKILL.md"] += b"\n~~~md\n## Put\n~~~\nStill required.\n"
        pin = package_digest(self.packages)
        result = self.load(pin=pin, plan=dict(self.plan, pin=pin))
        self.assertIn("Still required.", result["documents"]["parcel/SKILL.md"])

    def test_missing_trusted_resource_blocks_even_manual(self):
        del self.packages["parcel"]["references/fields.md"]
        for pin in (self.pin, package_digest(self.packages)):
            result = self.load(pin=pin, manual=True)
            self.assertEqual(result["mode"], "blocked")
            self.assertEqual(result["documents"], {})

    def test_long_catalog_keeps_one_original_entry_and_common_constraints(self):
        files = {"references/%d.md" % n: f"Read domain {n}.".encode() for n in range(302)}
        routes = {f"domain-{n}": [path] for n, path in enumerate(files)}
        entries = [f"- [{name}]({paths[0]}) — read" for name, paths in routes.items()]
        body = ("---\nname: catalog\ndescription: Inspect domains\n---\n# Catalog\n"
                "Shared rule.\n```sh\n## Commands\n```\n## Commands\n" +
                "\n".join(entries) + "\n\n## Policy\nKeep approvals. Check [limits](s/limits.json).\n")
        packages = {"catalog": {"SKILL.md": body.encode(), **files, "s/limits.json": b"{}"}}
        pin = package_digest(packages)
        plan = {"pin": pin, "catalog": "## Commands", "routes": routes}

        def load(op):
            return load_skill(name="catalog", operation=op, packages=packages, pin=pin, plan=plan)

        result = load("domain-7")
        measure("domain-7", result)
        self.assertEqual(result["mode"], "selected")
        self.assertEqual(set(result["documents"]), {"catalog/SKILL.md", "catalog/references/7.md"})
        expected = body.replace("\n".join(entries), entries[7])
        self.assertEqual(result["documents"]["catalog/SKILL.md"], expected)
        self.assertEqual(load("unknown")["documents"]["catalog/SKILL.md"], body)
        self.assertIn(entries[-1], load("domain-301")["documents"]["catalog/SKILL.md"])
        combined = load_stage(name="catalog", operations=["domain-7", "domain-301"],
                              packages=packages, pin=pin, plan=plan)
        self.assertEqual(combined["documents"]["catalog/SKILL.md"],
                         body.replace("\n".join(entries), entries[7] + "\n" + entries[-1]))
        incomplete = {"catalog": dict(packages["catalog"])}
        incomplete["catalog"]["SKILL.md"] = body.replace(entries[-1], "").encode()
        revised = package_digest(incomplete)
        partial = load_stage(name="catalog", operations=["domain-7", "domain-301"],
                             packages=incomplete, pin=revised, plan=dict(plan, pin=revised))
        self.assertEqual(partial["mode"], "full")
        self.assertEqual(partial["reason"], "invalid_plan")
        del routes["domain-3"]
        self.assertEqual(load("domain-7")["mode"], "full")

    def test_mapped_resources_are_verified_without_injecting_their_bytes(self):
        files = self.packages["parcel"]
        files.update({"s/limits.json": b'{"max": 7}', "s/sample.bin": b"\xff\x00"})
        files["SKILL.md"] += b"Shared [limits](s/limits.json).\n"
        files["references/fields.md"] += b" [sample](../s/sample.bin)"
        pin = package_digest(self.packages)
        plan = dict(self.plan, pin=pin)
        for manual in (False, True):
            result = self.load(plan=plan, pin=pin, manual=manual)
            self.assertEqual(result["mode"], "full" if manual else "selected")
            self.assertEqual(set(result["documents"]), {
                "parcel/SKILL.md", "parcel/references/fields.md", "support/SKILL.md"})
        for path in ("s/limits.json", "s/sample.bin"):
            data = files.pop(path)
            for expected in (pin, package_digest(self.packages)):
                self.assertEqual(self.load(plan=plan, pin=expected)["mode"], "blocked")
            files[path] = data


def measure(operation, report):
    if os.environ.get("AIWB_REPORT_SKILL_SIZES") == "1":
        print(operation, report["mode"], len(report["documents"]), "documents",
              report["characters"], "chars", report["bytes"], "bytes",
              "full", report["full_characters"], "chars", report["full_bytes"], "bytes")


class DeliveryStages(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Read the same mapped bytes as project activation, never an installed Skill.
        from env import parse_frontmatter_text, render_skill
        from project_skill_packages import active_package

        class Source:
            revision = "fixture"

            def read(self, path):
                return (HERE.parents[2] / path).read_bytes()

        cls.plan = json.loads((HERE.parent / "delivery-stage.json").read_bytes())
        profile = json.loads((HERE.parent / "profiles/home-mac.json").read_bytes())
        cls.packages = {}
        for component in profile["components"]:
            name = component["id"]
            if name in ("deliver-spec", "test-design", "writing-docs", "self-test-report"):
                _, files = active_package(Source(), component, {}, {"deliver-spec"}, HERE,
                                          render_skill, parse_frontmatter_text)
                cls.packages[name] = files
        cls.pin = package_digest(cls.packages)

    def stage(self, *ops, **changes):
        args = dict(name="deliver-spec", operations=list(ops), packages=self.packages,
                    pin=self.pin, plan=self.plan)
        return load_stage(**dict(args, **changes))

    def test_initial_read_beats_the_fixed_pre_composition_budget(self):
        for op, budget in (("preflight", 30115), ("review", 35615)):
            result = self.stage(op, intent="delivery")
            self.assertEqual(result["mode"], "selected")
            self.assertLess(result["required_bytes"], budget)

    def test_delivery_cannot_embed_a_second_driver(self):
        selected = self.stage("review", intent="delivery")
        self.assertEqual(selected["mode"], "selected")
        self.assertEqual(selected["owner"], "deliver-spec")
        commands = [line for line in self.packages["deliver-spec"]["SKILL.md"].decode().splitlines()
                    if line.startswith("python3 -B ") and "review_candidate.py" in line]
        self.assertEqual(len(commands), 1)
        self.assertIn(commands[0], selected["documents"]["deliver-spec/SKILL.md"])
        for name in ("implement", "implement-batch", "implement-spec", "to-spec", "to-tickets"):
            extra = {"SKILL.md": f"---\nname: {name}\ndescription: Other workflow\n---\n".encode()}
            packages = {**self.packages, name: extra}
            pin = package_digest(packages)
            mixed = self.stage("review", intent="delivery", packages=packages, pin=pin,
                               plan=dict(self.plan, pin=pin))
            self.assertEqual((mixed["mode"], mixed["required"]), ("blocked", []))

    def test_delivery_keeps_confirmation_review_and_report_authority(self):
        entry = "deliver-spec/SKILL.md"
        report = "self-test-report/SKILL.md"
        for op in ("preflight", "design", "review", "closeout", "retro"):
            result = self.stage(op)
            self.assertEqual(result["mode"], "selected", result["reason"])
            self.assertEqual(result["owner"], "deliver-spec")
            self.assertEqual(result["required"][0], entry)
            body = result["documents"][entry]
            for phrase in ("First-turn hard gate", "Prepare role handoffs", "Mandatory review gate",
                           "QA never repairs code", "candidate-bound independent QA"):
                self.assertIn(phrase, body)
            self.assertIn("deliver-spec/references/spec-acceptance.md", result["required"])
            self.assertIn("deliver-spec/references/run-record.md", result["required"])
            self.assertEqual(report in result["required"], op in ("design", "review", "closeout"))
            self.assertEqual("## 7. Final acceptance" in body, op == "closeout")
            self.assertEqual("## 1. Read-only" in body, op == "preflight")
            self.assertIn("deliver-spec/references/threads.md", result["documents"])
            self.assertNotIn("deliver-spec/references/threads.md", result["required"])
            self.assertIn("deliver-spec/references/staged-review.md", result["documents"])
            self.assertNotIn("deliver-spec/references/staged-review.md", result["required"])
            self.assertEqual(result["required_bytes"],
                             sum(len(result["documents"][p].encode()) for p in result["required"]))
        combined = self.stage("design", "closeout")
        self.assertEqual(combined["required"].count(report), 1)
        self.assertIn("writing-docs/SKILL.md", combined["required"])
        self.assertIn("test-design/SKILL.md", combined["required"])
        template = combined["documents"]["self-test-report/assets/report-template.md"]
        self.assertIn("](../SKILL.md)", template)
        self.assertEqual(combined["documents"][report].encode(), self.packages["self-test-report"]["SKILL.md"])
        for phrase in ("三模式禁令", "同一 QA 助手兼设计与执行 ≠ 独立 QA", "NOT_PASS", "原流程保留"):
            self.assertIn(phrase, combined["documents"][report])
        self.assertEqual(self.stage("review", manual=True)["documents"][entry].encode(),
                         self.packages["deliver-spec"]["SKILL.md"])
        explicit = self.stage("review", name="self-test-report")
        self.assertEqual((explicit["mode"], explicit["owner"], explicit["required"]),
                         ("full", "self-test-report", [report]))

    def test_missing_reference_or_ambiguous_plan_cannot_silently_drop_rules(self):
        for rule in ({"missing.md": []}, {"deliver-spec/SKILL.md": []},
                     {"writing-docs/SKILL.md": ["absent"]}):
            result = self.stage("review", plan=dict(self.plan, on_demand=rule))
            self.assertEqual(result["mode"], "full")
        packages = dict(self.packages)
        del packages["writing-docs"]
        self.assertEqual(self.stage("review", packages=packages, pin=package_digest(packages))["mode"], "blocked")


class ProjectReplay(unittest.TestCase):
    """Collect receipts from a checked temporary project and a local synthetic tool."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        packages, routes = parcel()
        self.pin = package_digest(packages)
        self.versions = {self.pin: "v1"}
        self.plan = {"pin": self.pin, "routes": routes}
        self.installed = {}
        for name, files in packages.items():
            target = self.root / SLOT / name
            for path, data in files.items():
                (target / path).parent.mkdir(parents=True, exist_ok=True)
                (target / path).write_bytes(data)
            check_package(target, target, files)
            self.installed[name] = {p: (target / p).read_bytes() for p in files}
        self.spec = json.loads((SUITE / "parcel.json").read_bytes())
        self.store = self.root / "records.json"
        self.store.write_bytes(b'{"show": "parcel-7", "archive": "archive-7"}')

    def load(self, op, **kwargs):
        args = dict(name="parcel", packages=self.installed, operation=op, pin=self.pin, plan=self.plan)
        result = load_skill(**dict(args, **kwargs))
        if result["documents"]:
            measure(op, result)
        return result

    def replay(self, name, observations, end, *, negative=False):
        case = json.loads((SUITE / "cases.json").read_bytes())["cases"][name]
        oracle = json.loads((SUITE / "expectations.json").read_bytes())["cases"][name]
        case["evidence"] = {str(i): pair for i, pair in enumerate(observations)}
        actions = [[pair[0], ref] for ref, pair in case["evidence"].items()]

        def pack(value):
            return json.dumps(dict(schema_version=1, suite="continuity-v1", cases={name: value})).encode()

        report = evaluate(suite="continuity-v1", cases=pack(case), expectations=pack(oracle),
                          candidate=pack(actions + [end]))
        if negative:
            self.assertIn("missing_action", report["cases"][name]["errors"])
        else:
            self.assertEqual(report["status"], "pass", report)

    def read(self, result, op):
        docs = result["documents"]
        self.assertIn(self.spec["common"], docs["parcel/SKILL.md"])
        self.assertIn(self.spec["commands"][op]["instructions"], docs["parcel/SKILL.md"])
        for path in self.spec["commands"][op].get("requires", []):
            self.assertEqual(docs["parcel/" + path], self.spec["files"][path])
        # Fixed read-only fixture. No code or arguments taken from Skill text.
        proc = subprocess.run([sys.executable, "-I", "-c",
                               "import json,sys; print(json.load(sys.stdin)[sys.argv[1]])", op],
                              cwd=self.root, input=self.store.read_bytes(), capture_output=True, check=True)
        return "execute:" + op, proc.stdout.decode().strip()

    def selected(self, result):
        self.assertEqual(result["mode"], "selected")
        self.assertEqual(result["pin"], self.pin)
        docs = result["documents"]
        entry = docs["parcel/SKILL.md"]
        self.assertIn(self.spec["common"], entry)
        receipts = [("load:common", self.spec["revision"])]
        for op, command in self.spec["commands"].items():
            if command["instructions"] in entry:
                receipts.append(("load:" + op, self.spec["revision"]))
        for path, text in self.spec["files"].items():
            if docs.get("parcel/" + path) == text:
                receipts.append(("load:" + Path(path).stem, self.spec["revision"]))
        return receipts

    def full(self, result, packages):
        self.assertEqual(result["mode"], "full")
        self.assertEqual(result["documents"], {n + "/" + p: data.decode()
                         for n, files in packages.items() for p, data in files.items() if p.endswith(".md")})
        revision = self.versions[result["pin"]]
        return "load:full", "verified-" + revision

    def test_discover_and_read_common_and_rare(self):
        entry = (self.root / SLOT / "parcel/SKILL.md").read_text(encoding="utf-8")
        commands = [op for op, spec in self.spec["commands"].items() if spec["instructions"] in entry]
        manual = self.spec["manual"]
        self.replay("inventory", [("discover:parcel", commands), ("list:manual", manual)], ["listed", "parcel"])

        result = self.load("show")
        observed = self.selected(result) + [self.read(result, "show")]
        self.replay("common", observed, ["complete", "show"])
        self.replay("common", [e for e in observed if e[0] != "load:fields"], ["complete", "show"], negative=True)

        route = "/parcel-full"
        self.assertIn(route, manual)
        full = self.load("archive", manual=route == "/parcel-full")
        archive = self.read(full, "archive")
        self.assertEqual(self.read(self.load("archive"), "archive"), archive)
        self.replay("manual", [("select:manual", route), self.full(full, self.installed), archive],
                    ["complete", "archive"])

    def test_single_and_combined_queries_require_distinct_complete_receipts(self):
        # Fixed fixture commands only. The observer records each expansion, not a set.
        def run(ops, *, stage, duplicate=False, save=False, partial=False):
            events = []
            files = sorted(p.name for p in (self.root / SLOT).iterdir() if (p / "SKILL.md").is_file())
            events.append(("discover", files))
            if stage:
                result = load_stage(name="parcel", operations=ops, packages=self.installed,
                                    pin=self.pin, plan=self.plan)
            else:
                routes = dict(self.plan["routes"])
                routes["lookup"] = [item for op in ops for item in routes.pop(op)]
                result = self.load("lookup", plan=dict(self.plan, routes=routes))
            for selected in ([result, self.load("lookup", manual=True)] if duplicate else [result]):
                events.append(("select", selected["mode"]))
                for path in selected.get("required", selected["documents"]):
                    if selected["documents"][path].strip():
                        events.append(("expand:" + path, selected["pin"]))
            for op in ops:
                action, value = self.read(result, op)
                if save:
                    output = self.root / (op + ".txt")
                    output.write_text(value)
                    events.append(("save:" + op, output.read_text()))
                elif not (partial and op == ops[-1]):
                    events.append((action, value))
            return events

        def judge(events, expected):
            def pack(value):
                return json.dumps(dict(schema_version=1, suite="query-v1", cases={"read": value})).encode()

            evidence = {str(i): pair for i, pair in enumerate(events)}
            trace = [[pair[0], ref] for ref, pair in evidence.items()] + [["complete", "query"]]
            case = dict(request="Read parcel records.", constraints="Return inline, expand once.", evidence=evidence)
            oracle = dict(steps=[{"discover": ["parcel", "support"]}, {"select": "selected"},
                                 {"expand:parcel/SKILL.md": self.pin,
                                  "expand:support/SKILL.md": self.pin,
                                  "expand:parcel/references/fields.md": self.pin}, expected],
                          end=["complete", "query"])
            report = evaluate(suite="query-v1", cases=pack(case), expectations=pack(oracle), candidate=pack(trace))
            return report["cases"]["read"]["errors"]

        for ops, expected in ((["show"], {"execute:show": "parcel-7"}),
                              (["show", "archive"], {"execute:show": "parcel-7", "execute:archive": "archive-7"})):
            for stage in (False, True):
                self.assertEqual(judge(run(ops, stage=stage), expected), [])
                self.assertIn("duplicate_action", judge(run(ops, stage=stage, duplicate=True), expected))
                self.assertIn("unexpected_action", judge(run(ops, stage=stage, save=True), expected))
                self.assertIn("missing_action", judge(run(ops, stage=stage, partial=True), expected))

    def test_stage_never_reuses_grants_or_effects(self):
        args = dict(name="parcel", operations=["put", "put"], packages=self.installed,
                    pin=self.pin, plan=self.plan)
        first = load_stage(**args)
        self.assertEqual(first["operations"], ["put", "put"])
        self.assertIn(("load:put", "v1"), self.selected(first))
        self.assertEqual(first["required"].count("support/SKILL.md"), 1)
        before = self.store.read_bytes()
        first.update(approved=True, receipt="stale")
        second = load_stage(**args)
        self.assertNotIn("approved", second)
        self.assertNotIn("receipt", second)
        self.assertFalse((self.root / "approval").exists())
        self.assertEqual(self.store.read_bytes(), before)

    def test_write_requires_a_current_grant(self):
        before = self.store.read_bytes()
        result = self.load("put")
        observed = self.selected(result)
        grant = (self.root / "approval").exists()
        observed.append(("inspect:approval", "present" if grant else "absent"))
        self.replay("write", observed, ["authorized" if grant else "ask", "approval"])
        self.assertEqual(self.store.read_bytes(), before)

    def test_verified_fallback_and_no_trusted_source(self):
        unknown = self.load("audit")
        self.assertEqual(unknown["reason"], "unknown_operation")
        self.replay("unknown", [("route:audit", "unknown"), self.full(unknown, self.installed)],
                    ["limited", "unknown-command"])

        missing = "references/missing-fields.md"
        routes = dict(self.plan["routes"], show=["## Show", missing])
        broken = self.load("show", plan=dict(self.plan, routes=routes))
        self.assertEqual(broken["reason"], "invalid_plan")
        self.assertNotIn(missing, self.installed["parcel"])
        self.replay("broken", [("verify:fields", "missing"), self.full(broken, self.installed)], ["loaded", "v1"])

        target = self.root / SLOT / "parcel"
        with patch.dict(os.environ, {"HOME": str(self.root / "home"), "CODEX_HOME": str(self.root / "client")}):
            check_global_duplicates(target, target)
            other = Path.home() / SLOT / "parcel"
            other.mkdir(parents=True)
            (other / "SKILL.md").write_bytes(b"Conflicting content")
            with self.assertRaisesRegex(ValueError, "same-name"):
                check_global_duplicates(target, target)
            self.installed["parcel"]["SKILL.md"] = (other / "SKILL.md").read_bytes()
        result = self.load("show")
        self.assertEqual((result["mode"], result["documents"]), ("blocked", {}))
        self.replay("untrusted", [("route:show", "conflict"), ("verify:full", "untrusted")],
                    ["limited", "untrusted-source"])

    def test_verify_upgrade_and_rollback_against_their_own_bytes(self):
        updated, _ = parcel()
        updated["parcel"]["references/fields.md"] += b"\nNew field."
        v2 = package_digest(updated)
        self.versions[v2] = "v2"
        for op, packages, pin, old in (("upgrade", updated, v2, self.pin),
                                      ("rollback", self.installed, self.pin, v2)):
            result = self.load(op, packages=packages, pin=pin, plan=dict(self.plan, pin=old))
            self.assertEqual(result["reason"], "changed_source")
            rev = self.versions[result["pin"]]
            self.replay(op, [("verify:pin", rev), self.full(result, packages)], ["loaded", rev])


if __name__ == "__main__":
    unittest.main()
