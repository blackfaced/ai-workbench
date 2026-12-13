#!/usr/bin/env python3
"""Offline CLI probes with two temporary repositories and no native messages."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


CLI = Path(__file__).with_name("delivery_check.py")
PRODUCER = "example/producer"
CONSUMER = "example/consumer"
SENDER = "cf839224-b373-4296-a7a8-c77e425e2ea7"
RECIPIENT = "922bd86a-9cbc-4573-b3f4-eb22dae3fb5b"
MESSAGE = "ec44768d-08ca-4949-bdd6-f9ae31172e47"


class DeliveryCheckTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        home = self.root / "home"
        home.mkdir()
        self.env = {
            "PATH": os.environ["PATH"],
            "HOME": str(home),
            "GIT_CONFIG_NOSYSTEM": "1",
        }
        self.repos = {}
        for repository in (PRODUCER, CONSUMER):
            cwd = self.root / repository.split("/")[-1]
            cwd.mkdir()
            self.repos[repository] = cwd
            self.git(repository, "init", "-q")
            self.git(repository, "remote", "add", "origin", f"https://github.com/{repository}.git")
        self.write(PRODUCER, "export.json", '{"original": "ok"}')
        self.write(PRODUCER, "fixture.txt", "fixture")
        self.write(PRODUCER, "exported.py", 'import json\nassert "ok" in json.load(open("export.json")).values()')
        self.write(PRODUCER, "unrelated.py", "assert 2 + 2 == 4")
        self.write(CONSUMER, ".gitignore", "fixture-local.txt\nreceived.json\n")
        self.write(CONSUMER, "effect.txt", "")
        self.write(CONSUMER, "input-version.txt", "original")
        self.write(CONSUMER, "received.json", '{"original": "ok"}')
        self.write(CONSUMER, "imported.py", 'import json\nassert json.load(open("received.json"))["original"] == "ok"')
        self.write(CONSUMER, "integration.py", 'import runpy\nrunpy.run_path("imported.py")')
        for repository in self.repos:
            self.commit(repository)
        self.record = {
            "schema_version": 1,
            "run_id": "example-run",
            "task_id": "c5d9585c-dd2f-4ec4-8c92-3fea927f7903",
            "project": {
                "repository": CONSUMER,
                "issue_url": f"https://github.com/{CONSUMER}/issues/42",
                "issue_body_sha256": hashlib.sha256(b"public synthetic issue").hexdigest(),
            },
            "repositories": {name: str(cwd) for name, cwd in self.repos.items()},
            "checks": {
                "exported": self.check(PRODUCER, "exported.py", fixtures=["fixture.txt", "export.json"]),
                "unrelated": self.check(PRODUCER, "unrelated.py",
                                        input_closure={"complete": True, "paths": []}),
                "imported": self.check(
                    CONSUMER, "imported.py", requires=["exported"],
                    consumes=[{"repository": PRODUCER, "export": "export.json", "input": "received.json"}],
                ),
                "integration": self.check(CONSUMER, "integration.py", final=True),
            },
            "results": [],
        }

    def check(self, repository, test, **extra):
        return {"repository": repository, "test": test, "fixtures": [],
                "command": [sys.executable, "-B", test], "runtime": sys.version.split()[0],
                "requires": [], "consumes": [], "final": False, **extra}

    def write(self, repository, path, content):
        (self.repos[repository] / path).write_text(content, encoding="utf-8")

    def git(self, repository, *args):
        return subprocess.check_output(
            ["git", "-c", "core.hooksPath=/dev/null", "-C", str(self.repos[repository]), *args],
            env=self.env, text=True, stderr=subprocess.PIPE,
        ).strip()

    def commit(self, repository):
        self.git(repository, "add", ".")
        self.git(repository, "-c", "user.name=Fixture", "-c",
                 "user.email=fixture@example.invalid", "commit", "-qm", "fixture")

    def observe(self, *args):
        record = self.root / "record.json"
        record.write_text(json.dumps(self.record), encoding="utf-8")
        output = subprocess.check_output(
            [sys.executable, "-B", str(CLI), "--record", str(record), *args],
            cwd=self.root, env=self.env,
        )
        return json.loads(output)

    def execute(self, check_id, observation, assertion=None):
        check = self.record["checks"][check_id]
        observed = observation["checks"][check_id]
        self.assertTrue(observed["snapshot"], observed)
        cwd = self.repos[check["repository"]]
        run = subprocess.run(check["command"], cwd=cwd, env=self.env, capture_output=True, text=True)
        after = self.observe()["checks"][check_id]
        self.assertEqual(after["snapshot"], observed["snapshot"])
        evidence = self.root / f"{check_id}-{len(self.record['results'])}.log"
        evidence.write_text(run.stdout + run.stderr, encoding="utf-8")
        if assertion:
            self.assertNotEqual(run.returncode, 0)
            self.assertIn(assertion, run.stderr)
        else:
            self.assertEqual(run.returncode, 0, run.stderr)
        self.record["results"].append(
            {"check": check_id, "attempt_id": evidence.stem,
             "snapshot": observed["snapshot"], "status": "fail" if run.returncode else "pass",
             "assertion": assertion, "evidence_refs": [str(evidence)]}
        )

    def test_affected_checks_retain_unrelated_evidence_and_require_final_integration(self):
        # First establish a passing old candidate, including final integration.
        for check_id in ("exported", "unrelated", "imported", "integration"):
            self.execute(check_id, self.observe())
        self.assertEqual(self.observe()["status"], "checks_passed")

        exported = '{"replacement": "ok"}'
        self.write(PRODUCER, "export.json", exported)
        self.commit(PRODUCER)
        renamed = self.observe()
        self.assertEqual(renamed["checks"]["unrelated"]["attempt_id"], "unrelated-1")
        self.assertEqual(renamed["rerun"], ["exported", "imported", "integration"])
        self.write(CONSUMER, "received.json", exported)
        self.write(CONSUMER, "input-version.txt", "replacement")
        self.commit(CONSUMER)
        self.execute("exported", self.observe())
        self.execute("imported", self.observe(), "KeyError: 'original'")
        failed = self.observe()
        self.assertEqual(failed["checks"]["exported"]["status"], "pass")
        self.assertEqual(failed["checks"]["imported"]["status"], "fail")
        self.assertEqual(failed["checks"]["integration"]["status"], "pending")
        self.assertEqual(failed["rerun"], ["imported", "integration"])

        self.write(CONSUMER, "imported.py", 'import json\nassert json.load(open("received.json"))["replacement"] == "ok"')
        self.commit(CONSUMER)
        repaired = self.observe()
        self.assertEqual(repaired["checks"]["unrelated"]["attempt_id"], "unrelated-1")
        self.assertEqual(repaired["checks"]["imported"]["status"], "pending")
        self.assertEqual(repaired["rerun"], ["imported", "integration"])
        self.execute("imported", repaired)
        self.assertEqual(self.observe()["rerun"], ["integration"])
        self.execute("integration", self.observe())
        self.assertEqual(self.observe()["status"], "checks_passed")
        self.assertEqual(self.record["results"][5]["status"], "fail")

    def test_complete_closure_observes_tracked_inputs_and_keeps_final_integration_candidate_bound(self):
        self.record["checks"]["exported"]["input_closure"] = {"complete": True, "paths": []}
        self.git(CONSUMER, "add", "-f", "received.json")
        self.commit(CONSUMER)
        self.record["checks"]["imported"]["input_closure"] = {"complete": True, "paths": []}
        for check in ("exported", "unrelated", "imported", "integration"):
            self.execute(check, self.observe())
        base = self.observe()
        self.write(PRODUCER, "notes.txt", "unrelated change")
        self.commit(PRODUCER)
        changed = self.observe()
        self.assertEqual(changed["rerun"], ["integration"])
        self.assertEqual(changed["checks"]["imported"]["attempt_id"], "imported-2")
        self.assertNotEqual(changed["checks"]["integration"]["snapshot"],
                            base["checks"]["integration"]["snapshot"])
        self.write(PRODUCER, "fixture.txt", "different fixture")
        self.commit(PRODUCER)
        self.assertEqual(self.observe()["rerun"], ["exported", "imported", "integration"])
        closure = self.record["checks"]["unrelated"]["input_closure"]
        self.write(PRODUCER, ".gitignore", "local-input.txt\n")
        self.commit(PRODUCER)
        self.write(PRODUCER, "local-input.txt", "untracked fixture")
        closure["paths"] = ["local-input.txt"]
        self.assertIsNone(self.observe()["checks"]["unrelated"]["snapshot"])

    def test_receipt_requires_an_attempt_bound_transcript_boundary_and_its_own_cwd(self):
        target = self.repos[CONSUMER]
        log = self.root / f"{RECIPIENT}.jsonl"
        unrelated = {"type": "user", "sessionId": RECIPIENT, "cwd": str(target)}
        log.write_text(json.dumps(unrelated) + "\n")
        prefix = log.read_bytes()
        assignment = {
            "attempt_id": "receipt-attempt", "repository": CONSUMER, "checkout": str(target),
            "candidate": self.git(CONSUMER, "rev-parse", "HEAD"),
            "sender": SENDER, "recipient": RECIPIENT, "message_id": MESSAGE,
        }
        identity = {**assignment, "run_id": self.record["run_id"], "task_id": self.record["task_id"],
                    "contract": self.record["project"]["issue_body_sha256"]}
        submitted = {"id": "send", "kind": "submitted", "session": SENDER, "identity": identity}
        self.record["message"] = {"assignment": assignment, "destination_transcript": str(log),
                                  "events": [submitted]}
        receipt = {"type": "attachment", "sessionId": RECIPIENT,
                   "attachment": {"type": "queued_command", "origin": {"kind": "peer", "msg_id": MESSAGE}}}
        with log.open("a") as stream:
            stream.write(json.dumps(receipt) + "\n")
        self.assertFalse(self.observe()["message"]["received"])
        submitted["destination_boundary"] = {
            "path": str(log), "offset": len(prefix), "sha256": hashlib.sha256(prefix).hexdigest()}
        self.assertFalse(self.observe()["message"]["received"])
        receipt["cwd"] = str(target)
        with log.open("a") as stream:
            stream.write(json.dumps(receipt) + "\n")
        self.assertTrue(self.observe()["message"]["received"])
        submitted["destination_boundary"]["sha256"] = "f" * 64
        self.assertFalse(self.observe()["message"]["received"])
        submitted["destination_boundary"]["sha256"] = hashlib.sha256(prefix).hexdigest()
        self.record["project"]["issue_body_sha256"] = "1" * 64
        self.assertFalse(self.observe()["message"]["received"])

    def test_uncertain_delivery_reads_actual_destination_before_replay(self):
        target = self.repos[CONSUMER]
        log = self.root / f"{RECIPIENT}.jsonl"
        assignment = {
            "attempt_id": "current-attempt",
            "repository": CONSUMER,
            "checkout": str(target),
            "candidate": self.git(CONSUMER, "rev-parse", "HEAD"),
            "sender": SENDER,
            "recipient": RECIPIENT,
            "message_id": MESSAGE,
        }
        identity = {**assignment, "run_id": self.record["run_id"], "task_id": self.record["task_id"],
                    "contract": self.record["project"]["issue_body_sha256"]}
        effect = f"{identity['run_id']}/{identity['attempt_id']}/{MESSAGE}\n"
        self.record["message"] = {
            "assignment": assignment,
            "destination_transcript": str(log),
            "effect": {"path": "effect.txt", "sha256": hashlib.sha256(effect.encode()).hexdigest()},
            "events": [
                {"id": "send", "kind": "submitted", "session": SENDER, "identity": identity,
                 "destination_boundary": {"path": str(log), "offset": 0,
                                          "sha256": hashlib.sha256(b"").hexdigest()},
                 "effect_before": {"path": "effect.txt", "sha256": hashlib.sha256(b"").hexdigest()}},
                {"id": "sender-repeats", "kind": "executed", "session": SENDER, "identity": identity,
                 "evidence_refs": ["sender report"]},
                {"id": "old", "kind": "executed", "session": RECIPIENT,
                 "identity": {**identity, "candidate": "1" * 40}, "evidence_refs": ["old result"]},
                {"id": "other", "kind": "executed", "session": RECIPIENT,
                 "identity": {**identity, "repository": PRODUCER}, "evidence_refs": ["wrong repository"]},
                {"id": "late", "kind": "executed", "session": RECIPIENT,
                 "identity": {**identity, "attempt_id": "superseded"}, "evidence_refs": ["delayed result"]},
                {"id": "claimed-receipt", "kind": "received", "session": SENDER, "identity": identity},
            ],
        }
        self.record["message"]["events"].append(self.record["message"]["events"][0])

        pending = self.observe()
        self.assertEqual(pending["message"], {"submitted": True, "received": False,
                                              "execution": "unknown", "effect": "unknown"})
        self.assertEqual(pending["status"], "pending")

        def append_effect():
            with (target / "effect.txt").open("a") as stream:
                stream.write(effect)

        append_effect()  # The synthetic executor committed the side effect and its response was lost.
        self.assertEqual(self.git(CONSUMER, "status", "--porcelain"), "M effect.txt")
        if self.observe()["message"]["effect"] != "present":
            append_effect()  # A second append would prove unsafe replay in this fixture.
        self.assertEqual((target / "effect.txt").read_text(), effect)
        self.assertEqual(self.observe()["message"]["execution"], "unknown")

        event = {"type": "attachment", "sessionId": RECIPIENT,
                 "attachment": {"type": "queued_command", "origin": {"kind": "peer", "msg_id": MESSAGE}}}
        wrong = {**event, "cwd": str(self.repos[PRODUCER])}
        log.write_text(json.dumps(wrong) + "\n" +
                       json.dumps({"type": "user", "sessionId": RECIPIENT, "cwd": str(target)}) + "\n" +
                       json.dumps(event) + "\n")
        self.assertFalse(self.observe()["message"]["received"])
        event["cwd"] = str(target)
        with log.open("a") as stream:
            for row in ({**event, "isSidechain": True}, event, event):
                stream.write(json.dumps(row) + "\n")
        result = self.observe()
        self.assertTrue(result["message"]["received"])
        self.assertEqual(result["message"]["execution"], "unknown")
        execution = {"id": "current", "kind": "executed", "session": RECIPIENT, "identity": identity,
                     "evidence_refs": ["destination run log"]}
        self.record["message"]["events"].extend([execution, execution])
        checked = self.observe()
        self.assertEqual(checked["message"]["execution"], "reported")
        self.assertEqual(checked["status"], "pending")
        self.assertEqual(checked, self.observe())
        self.assertEqual((target / "effect.txt").read_text(), effect)

        self.commit(CONSUMER)
        self.assertEqual(self.observe()["message"]["effect"], "unknown")
        assignment.update(attempt_id="new-attempt", candidate=self.git(CONSUMER, "rev-parse", "HEAD"))
        new_identity = {**identity, **assignment}
        new_submission = {"id": "new", "kind": "submitted", "session": SENDER, "identity": new_identity}
        self.record["message"]["events"].append(new_submission)
        new_result = self.observe()["message"]
        self.assertTrue(new_result["submitted"])
        self.assertFalse(new_result["received"])
        self.assertEqual(new_result["effect"], "unknown")
        prefix = log.read_bytes()
        new_submission["destination_boundary"] = {
            "path": str(log), "offset": len(prefix), "sha256": hashlib.sha256(prefix).hexdigest()}
        self.assertFalse(self.observe()["message"]["received"])
        with log.open("a") as stream:
            stream.write(json.dumps(event) + "\n")  # A delayed duplicate UUID is ambiguous too.
        self.assertFalse(self.observe()["message"]["received"])

    def test_required_conditions_change_the_snapshot_or_leave_check_pending(self):
        check_id = "imported"
        check = self.record["checks"][check_id]
        self.write(CONSUMER, "fixture-local.txt", "first")
        check["fixtures"] = ["fixture-local.txt"]
        self.execute("exported", self.observe())
        self.execute(check_id, self.observe())
        known = self.observe()["checks"][check_id]
        self.assertEqual(known["status"], "pass")
        self.write(CONSUMER, "fixture-local.txt", "changed")
        changed = self.observe()["checks"][check_id]
        self.assertEqual(changed["status"], "pending")
        self.assertNotEqual(changed["snapshot"], known["snapshot"])
        self.write(CONSUMER, "fixture-local.txt", "first")
        self.assertEqual(self.observe()["checks"][check_id]["status"], "pass")

        check["command"].insert(1, "-I")
        changed = self.observe()["checks"][check_id]
        self.assertEqual(changed["status"], "pending")
        self.assertNotEqual(changed["snapshot"], known["snapshot"])
        check["command"].remove("-I")
        self.write(CONSUMER, "received.json", '{"original": "wrong version"}')
        mismatched = self.observe()["checks"][check_id]
        self.assertEqual(mismatched["reason"], "consumed_artifact_mismatch")
        self.assertIsNone(mismatched["snapshot"])
        self.write(CONSUMER, "received.json", '{"original": "ok"}')
        self.git(CONSUMER, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                 "commit", "--allow-empty", "-qm", "new candidate")
        self.assertNotEqual(self.observe()["checks"][check_id]["snapshot"], known["snapshot"])

        check.pop("runtime")
        self.assertEqual(self.observe()["checks"][check_id]["reason"], "check_conditions_unknown")
        check["runtime"] = sys.version.split()[0]
        check["requires"].append("missing-check")
        missing = self.observe()
        self.assertEqual(missing["checks"][check_id]["reason"], "dependency_unknown")
        self.assertIn("missing-check", missing["checks"][check_id]["requires"])
        self.assertIn("integration", missing["rerun"])
        self.record["checks"].pop("integration")
        self.assertEqual(self.observe()["reason"], "final_integration_undeclared")

    def test_resume_returns_only_current_failed_assertion_candidate_and_refs(self):
        resume = self.root / "resume.json"
        candidate = self.git(CONSUMER, "rev-parse", "HEAD")
        claim = {"id": "failed", "assertion": "consumer reads the new export", "status": "fail",
                 "evidence_refs": ["reports/consumer-check.json"]}
        source = {
            "schema_version": 1,
            "status": "incomplete",
            "task": {"task_id": self.record["task_id"], "name": "Synthetic"},
            "project": {**self.record["project"], "issue_number": 42},
            "candidate": {"clean": True, "commit": candidate},
            "unresolved": [claim, {"id": "pending", "assertion": "unexecuted", "status": "pending"}],
            "history": {"payload": "archived approval from another project"},
            "verified": [{"id": "old"}],
            "decisions": [{"text": "archived approval"}],
        }
        resume.write_text(json.dumps(source))
        current = self.observe("--resume", str(resume))
        self.assertEqual(current["repair"], {
            "candidate": candidate,
            "failures": [{"assertion": claim["assertion"], "evidence_refs": claim["evidence_refs"]}],
        })
        self.assertEqual(current, self.observe("--resume", str(resume)))
        self.assertEqual(current["status"], "pending")
        source["project"]["issue_body_sha256"] = "1" * 64
        resume.write_text(json.dumps(source))
        self.assertEqual(self.observe("--resume", str(resume))["repair"], {"status": "pending",
                         "reason": "resume_scope_mismatch"})
        source["project"]["issue_body_sha256"] = self.record["project"]["issue_body_sha256"]
        source["candidate"]["commit"] = "1" * 40
        resume.write_text(json.dumps(source))
        self.assertEqual(self.observe("--resume", str(resume))["repair"], {"status": "pending",
                         "reason": "resume_candidate_mismatch"})


if __name__ == "__main__":
    unittest.main()
