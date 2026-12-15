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
from skill_read import load_skill, package_digest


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
        def run(ops, *, duplicate=False, save=False, partial=False):
            events = []
            files = sorted(p.name for p in (self.root / SLOT).iterdir() if (p / "SKILL.md").is_file())
            events.append(("discover", files))
            routes = dict(self.plan["routes"])
            routes["lookup"] = [item for op in ops for item in routes.pop(op)]
            result = self.load("lookup", plan=dict(self.plan, routes=routes))
            for selected in ([result, self.load("lookup", manual=True)] if duplicate else [result]):
                events.append(("select", selected["mode"]))
                for path, text in selected["documents"].items():
                    if text.strip():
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
            self.assertEqual(judge(run(ops), expected), [])
            self.assertIn("duplicate_action", judge(run(ops, duplicate=True), expected))
            self.assertIn("unexpected_action", judge(run(ops, save=True), expected))
            self.assertIn("missing_action", judge(run(ops, partial=True), expected))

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
