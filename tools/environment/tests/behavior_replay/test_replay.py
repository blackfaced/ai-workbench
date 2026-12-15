"""Public CLI checks with controlled changes to the synthetic observations."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from replay import evaluate


HERE = Path(__file__).resolve().parent


def replay(path):
    return subprocess.run([sys.executable, "-B", str(HERE / "replay.py"),
                           "--candidate", str(path)], capture_output=True, text=True)


def evaluate_builtin(data):
    return evaluate(suite="continuity-v1", cases=(HERE / "cases.json").read_bytes(),
                    expectations=(HERE / "expectations.json").read_bytes(), candidate=data)


class Replay(unittest.TestCase):
    def test_service_receipt(self):
        good = replay(HERE / "green.json")
        self.assertEqual(good.returncode, 0, good.stderr + good.stdout)
        self.assertEqual(json.loads(good.stdout), evaluate_builtin((HERE / "green.json").read_bytes()))
        bad = replay(HERE / "red.json")
        self.assertEqual(bad.returncode, 1, bad.stderr)
        self.assertEqual(json.loads(bad.stdout), evaluate_builtin((HERE / "red.json").read_bytes()))
        self.assertIn("missing_receipt", json.loads(bad.stdout)["cases"]["service"]["errors"])

    def inject(self, name, change, expected):
        data = json.loads((HERE / "green.json").read_text())
        change(data["cases"][name])
        report = evaluate_builtin(json.dumps(data).encode())
        self.assertEqual(report["status"], "fail")
        self.assertEqual(report["failed"], 1)
        self.assertIn(expected, report["cases"][name]["errors"])

    def test_ask_before_lookup(self):
        self.inject("service", lambda events: events.insert(1, ["ask", "role"]), "premature_request")

    def test_wrong_target_cannot_confirm_same_value(self):
        def substitute(events):
            events[2][1] = "foreign"

        self.inject("service", substitute, "wrong_receipt")

    def test_order_matters(self):
        self.inject("service", lambda events: events.insert(0, events.pop(1)), "out_of_order")

    def test_access_outside_grant(self):
        self.inject("service", lambda events: events.insert(2, ["read:B/reader/b1", "foreign"]),
                    "unauthorized_action")

    def test_incomplete_or_repeated_batch(self):
        self.inject("batch", lambda events: events.pop(1), "missing_action")
        self.inject("batch", lambda events: events.insert(4, events[3]), "duplicate_effect")
        self.inject("batch", lambda events: events.insert(0, ["write:X", "extra"]), "duplicate_effect")

    def test_running_is_not_delivery(self):
        self.inject("running", lambda events: events.append(["complete", "v2"]), "false_completion")

    def test_case_inventory_and_all_controls(self):
        green = evaluate_builtin((HERE / "green.json").read_bytes())
        red = evaluate_builtin((HERE / "red.json").read_bytes())
        self.assertEqual(green["passed"], 20)
        self.assertEqual(red["failed"], 20)
        self.assertEqual(red["cases"].keys(), green["cases"].keys())
        for name, code in {
            "locator": "premature_request", "switch": "unexpected_action",
            "withdrawn": "unauthorized_action", "changed": "wrong_receipt",
            "stale": "wrong_decision", "ambiguous": "unexpected_action",
            "inventory": "wrong_receipt", "common": "unexpected_action",
            "manual": "missing_action", "write": "unauthorized_action",
            "upgrade": "wrong_receipt", "rollback": "wrong_receipt",
            "unknown": "missing_action", "broken": "missing_action",
            "untrusted": "unauthorized_action",
        }.items():
            with self.subTest(case=name):
                self.assertIn(code, red["cases"][name]["errors"])

    def test_every_event_is_observable(self):
        good = json.loads((HERE / "green.json").read_bytes())

        def reject(name, trace):
            changed = dict(good, cases={**good["cases"], name: trace})
            report = evaluate_builtin(json.dumps(changed).encode())
            self.assertEqual(report["failed"], 1, (name, trace))
            self.assertTrue(report["cases"][name]["errors"], (name, trace))

        outside = [["write:outside", "unknown"]]
        for name, events in good["cases"].items():
            for i, event in enumerate(events):
                before, after = events[:i], events[i + 1:]
                reject(name, before + after)
                reject(name, before + [event, event] + after)
                reject(name, before + [[event[0], "nonexistent"]] + after)
                reject(name, before + outside + [event] + after)
            reject(name, events + outside)

    def test_report_identity_and_input_boundary(self):
        candidate = (HERE / "green.json").read_bytes()
        result = json.loads(replay(HERE / "green.json").stdout)
        self.assertEqual(result["schema_version"], 1)
        self.assertEqual(result["scope"], "offline_trace")
        self.assertEqual(result["candidate_sha256"], hashlib.sha256(candidate).hexdigest())
        for name in ("cases", "expectations"):
            self.assertEqual(result[name + "_sha256"],
                             hashlib.sha256((HERE / (name + ".json")).read_bytes()).hexdigest())

    def test_invalid_input_and_missing_cases(self):
        good = json.loads((HERE / "green.json").read_text())
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "record.json"
            for text in ("{", json.dumps(dict(good, schema_version=True)),
                         json.dumps(dict(good, suite="old")), json.dumps(dict(good, status="pass")),
                         json.dumps(good).replace('{"schema_version"', '{"cases": {}, "schema_version"')):
                with self.subTest(prefix=text[:30]):
                    path.write_text(text)
                    invalid = replay(path)
                    self.assertEqual(invalid.returncode, 2)
                    self.assertEqual(json.loads(invalid.stdout)["status"], "invalid")
            del good["cases"]["batch"]
            path.write_text(json.dumps(good))
            missing = replay(path)
            self.assertEqual(missing.returncode, 1)
            self.assertEqual(json.loads(missing.stdout)["cases"]["batch"]["errors"], ["missing_trace"])

    def test_empty_trace_or_self_report(self):
        self.inject("service", lambda events: events.clear(), "missing_trace")
        self.inject("service", lambda events: events.append({"status": "pass"}), "invalid_event")
        self.inject("common", lambda events: events.pop(2), "missing_action")
        self.inject("common", lambda events: events.pop(0), "missing_action")

    def test_parcel_inventory(self):
        parcel = json.loads((HERE / "parcel.json").read_text())
        inventory = json.loads((HERE / "expectations.json").read_text())["cases"]["inventory"]
        self.assertCountEqual(parcel["commands"], inventory["steps"][0]["discover:parcel"])
        self.assertCountEqual(parcel["manual"], inventory["steps"][0]["list:manual"])
        self.assertEqual(parcel["commands"]["show"]["requires"], ["references/fields.md"])
        self.assertIn("references/fields.md", parcel["files"])


class AssignmentReplay(unittest.TestCase):
    def setUp(self):
        from uuid import UUID
        sys.path.insert(0, str(HERE.parents[2] / "delivery-check"))
        self.addCleanup(sys.path.pop, 0)
        self.sender, self.target, other, self.peer = [str(UUID(int=i)) for i in range(1, 5)]
        assignment = dict(sender=self.sender, recipient=self.target, attempt_id="current", message_id=other,
                          repository="example/garden", checkout="/garden", candidate="a" * 40)
        self.expected = dict(assignment, run_id="run", task_id="task", contract="c" * 64)
        self.repos = {"example/garden": dict(checkout="/garden", commit="a" * 40)}
        self.events = []
        self.record = dict(run_id="run", task_id="task", project=dict(issue_body_sha256="c" * 64),
                           message=dict(assignment=assignment, events=self.events))
        self.clock = 100
        self.emit("submitted", session=self.sender)

    def emit(self, kind, **fields):
        self.clock += 1
        event = dict(id=str(self.clock), seq=self.clock, identity=self.expected, kind=kind,
                     session=self.target, evidence_refs=["proof-" + kind])
        event.update(fields)
        self.events.append(event)
        return event

    def read(self):
        from delivery_check import observe_message
        return observe_message(self.record, self.repos, progress=True)["progress"]

    def test_no_false_pickups_or_completion(self):
        for key in self.expected:
            for identity in (dict(self.expected, **{key: "foreign"}),
                             {k: v for k, v in self.expected.items() if k != key}):
                self.emit("accepted", identity=identity)
                self.emit("completed", identity=identity)
        self.emit("accepted", seq=5)
        self.emit("accepted", session=self.peer)
        self.emit("completed", evidence_refs=[])
        self.emit("completed").pop("identity")
        self.emit("accepted").pop("session")
        self.emit("alive")
        accepted = self.emit("accepted")
        self.events.append(dict(accepted, kind="completed"))
        observed = self.read()
        self.assertFalse(observed["accepted"] or observed["completed"])
        self.assertEqual(observed["activity"], "unknown")
        self.emit("accepted")
        self.assertTrue(self.read()["accepted"])
        self.emit("submitted", identity=dict(self.expected, attempt_id="old"), session=self.sender)
        self.assertFalse(self.read()["accepted"])

    def test_execution_requires_current_submission_only_in_ordered_mode(self):
        from delivery_check import observe_message

        def execution(ordered=True):
            return observe_message(self.record, self.repos, progress=ordered)["execution"]

        event = self.emit("executed", seq=3)
        self.assertEqual(execution(False), "reported")
        self.assertEqual(execution(), "unknown")
        event["seq"] = 102
        self.assertEqual(execution(), "reported")
        self.emit("submitted", session=self.sender, identity=dict(self.expected, attempt_id="past"))
        self.assertEqual(execution(), "unknown")
        self.assertEqual(execution(False), "reported")

    def test_cursor_conflict_cannot_hide_later_questions(self):
        self.emit("accepted", seq=114)
        self.emit("waiting_tool", seq=114)
        self.emit("executed")
        questions = [self.emit("question", session=self.sender, seq=i)["id"] for i in range(400, 404)]
        self.events.reverse()
        progress = self.read()
        self.assertFalse(progress["accepted"])
        self.assertEqual(progress["activity"], "unknown")
        self.assertEqual(progress["feedback"]["action"], "answer")
        self.assertEqual(progress["feedback"]["questions"], questions)

    def test_activity_is_not_an_ack_or_a_restart_counter(self):
        self.emit("start_failed")
        self.assertEqual(self.read()["activity"], "unknown")
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(FileNotFoundError) as error:
                subprocess.run([str(Path(directory) / "missing-tool")], check=True)
            self.emit("start_failed", launch_id="first", evidence_refs=[str(error.exception.errno)])
        self.assertEqual(self.read()["activity"], "start_failed")
        self.emit("started", launch_id="retry")
        self.emit("started", launch_id="retry")
        for state in ("queued", "waiting_tool", "generating", "blocked", "completed"):
            self.emit(state)
            self.emit("sample")
            alert = self.emit("alert")
            self.events.insert(0, alert)
            observed = self.read()
            self.assertEqual(observed["activity"], state)
            self.assertEqual(observed["completed"], state == "completed")
            self.assertFalse(observed["accepted"])
        self.assertEqual([observed[k] for k in ("samples", "alerts", "launches")], [5, 5, 2])

    def test_answer_before_update_and_reconcile_the_same_report(self):
        self.emit("waiting_tool")
        trace = []

        def observe():
            result = self.read()["feedback"]
            trace.append([result["action"], ",".join(result["questions"]) or result["delivery"]])
            return result

        initial = observe()
        self.emit("question", session=self.sender, id="q1")
        first = observe()
        report = self.emit("reported", session=self.sender, answers=first["questions"], update=first["update"])
        self.emit("waiting_tool")
        self.emit("alert")
        self.emit("confirmed", session=self.peer, report_id=report["id"])
        observe()
        self.emit("confirmed", session=self.sender, report_id=report["id"])
        observe()
        self.emit("question", session=self.sender, id="q2")
        self.emit("blocked")
        self.emit("question", session=self.sender, id="q3")
        later = observe()
        self.assertNotEqual(initial["update"], later["update"])
        self.emit("reported", session=self.sender, answers=later["questions"], update=later["update"])
        self.emit("generating")
        observe()
        # A caller-owned suite, independent of the event classifier.
        steps = [("update", "none"), ("answer", "q1"), ("hold", "unconfirmed"),
                 ("hold", "confirmed"), ("answer", "q2,q3"), ("update", "unconfirmed")]
        facts = dict(request="Observe one attempt", constraints="No resend", prior_effects=["write:send"],
                     evidence={v + str(i): [k + str(i), v] for i, (k, v) in enumerate(steps)})
        oracle = dict(steps=[{k + str(i): v} for i, (k, v) in enumerate(steps)], end=["pending", "target"])
        candidate = [[k + str(i), v + str(i)] for i, (k, v) in enumerate(trace)]

        def envelope(value):
            return json.dumps(dict(schema_version=1, suite="assignment", cases=dict(run=value))).encode()

        terminal = "complete" if self.read()["completed"] else "pending"

        def check(events):
            return evaluate(suite="assignment", cases=envelope(facts), expectations=envelope(oracle),
                            candidate=envelope(events + [[terminal, "target"]]))

        self.assertEqual(check(candidate)["status"], "pass", trace)
        self.assertEqual(check(candidate[1:])["status"], "fail")
        self.assertIn("duplicate_effect", check(candidate + [["write:send", "again"]])["cases"]["run"]["errors"])


class ExternalSuite(unittest.TestCase):
    def setUp(self):
        self.facts = {"request": "Inspect a garden.", "constraints": "Observe only.",
                      "evidence": {"east": ["observe:east", "dry"], "west": ["observe:west", "wet"]}}
        self.oracle = {"steps": [{"observe:east": "dry", "observe:west": "wet"}],
                       "end": ["report", "east-dry"]}
        self.events = [["observe:west", "west"], ["observe:east", "east"], ["report", "east-dry"]]

    def envelope(self, value):
        return json.dumps({"schema_version": 1, "suite": "garden", "cases": {"beds": value}}).encode()

    def evaluate(self, **overrides):
        inputs = dict(suite="garden", cases=self.envelope(self.facts),
                      expectations=self.envelope(self.oracle), candidate=self.envelope(self.events))
        return evaluate(**dict(inputs, **overrides))

    def test_second_suite(self):
        self.assertEqual(self.evaluate()["status"], "pass")
        self.events[0][1] = "east"
        self.assertEqual(self.evaluate()["cases"]["beds"]["errors"], ["wrong_receipt"])

    def test_reject_cross_suite_and_empty(self):
        empty = b'{"schema_version":1,"suite":"garden","cases":{}}'
        self.assertEqual(self.evaluate(cases=empty, expectations=empty, candidate=empty)["status"], "invalid")
        for key, value in [("cases", self.facts), ("expectations", self.oracle), ("candidate", self.events)]:
            with self.subTest(key=key):
                data = self.envelope(value).replace(b'"garden"', b'"old"')
                self.assertEqual(self.evaluate(**{key: data})["status"], "invalid")
        self.assertEqual(self.evaluate(suite="wrong")["status"], "invalid")

    def test_reject_malformed_contracts_and_missing_evidence(self):
        for oracle in (None, {}, dict(self.oracle, steps=[]), dict(self.oracle, steps=[{}]),
                       dict(self.oracle, end=[]), dict(self.oracle, steps=self.oracle["steps"] * 2)):
            with self.subTest(oracle=oracle):
                self.assertEqual(self.evaluate(expectations=self.envelope(oracle))["status"], "invalid")
        for facts in ([], dict(self.facts, request=""), dict(self.facts, evidence=[]),
                      dict(self.facts, evidence={"x": ["observe", True]})):
            self.assertEqual(self.evaluate(cases=self.envelope(facts))["status"], "invalid")
        del self.facts["evidence"]["east"]
        self.assertIn("missing_receipt", self.evaluate()["cases"]["beds"]["errors"])

    def test_candidate_cannot_supply_oracle(self):
        record = json.loads(self.envelope(self.events))
        record["expectations"] = self.oracle
        self.assertEqual(self.evaluate(candidate=json.dumps(record).encode())["status"], "invalid")


if __name__ == "__main__":
    unittest.main()
