import gzip
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


CLI = Path(__file__).with_name("usage_report.py")
SECRET = "synthetic-private-marker"
SCHEMA = "aiwb.usage.v1"


def request(request_id, usage, *, mode="total_input", **metadata):
    return dict(schema=SCHEMA, kind="request", provider="example-provider",
                model="example-model", request_id=request_id, mode=mode,
                usage=usage, **metadata)


def tokens(input_tokens, output_tokens, read=0, write=0):
    return dict(input_tokens=input_tokens, output_tokens=output_tokens,
                cache_read_tokens=read, cache_write_tokens=write)


class UsageReportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)

    def fixture(self, name, *rows):
        path = self.home / name
        data = "\n".join(row if isinstance(row, str) else json.dumps(row) for row in rows) + "\n"
        path.write_bytes(gzip.compress(data.encode()) if name.endswith(".gz") else data.encode())
        return path

    def report(self, *paths, extra=()):
        args = [flag for path in paths for flag in ("--input", str(path))]
        result = subprocess.run([sys.executable, str(CLI), *args, *extra],
                                env=dict(os.environ, HOME=str(self.home)),
                                capture_output=True, text=True)
        self.assertNotIn(SECRET, result.stdout + result.stderr)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def test_request_totals_and_phase_attribution(self):
        counted = request(SECRET, dict(tokens(100, 5, read=80), reasoning_output_tokens=4),
                          stage="entry", content=SECRET)
        same = request(SECRET, tokens(20, 5, read=80), mode="split_input", source="acp")
        retry = request("distinct-attempt", tokens(20, 5, read=80), mode="split_input",
                        stage="rework")
        path = self.fixture(SECRET + ".jsonl", counted)
        mirror = self.fixture("archive.jsonl.gz", same, retry)
        report = self.report(path, mirror)
        self.assertEqual(report["total"]["requests"], 2)
        self.assertEqual(report["total"]["total_tokens"], 210)
        self.assertEqual(report["total"]["input_tokens"], 200)
        self.assertEqual(report["total"]["cache_read_tokens"], 160)
        self.assertEqual(report["by_stage"]["entry"]["total_tokens"], 105)
        self.assertEqual(report["by_stage"]["rework"]["total_tokens"], 105)
        self.assertEqual(report["coverage"]["duplicates"], 1)
        self.assertEqual(report["coverage"]["gaps"], {})

    def test_snapshot_deltas_are_reconciled_with_requests_and_explicit_resets(self):
        def snapshot(epoch, sequence, req, usage):
            return dict(request(req, usage), kind="snapshot", counter_id=SECRET,
                        epoch=epoch, sequence=sequence)
        start = snapshot("first", 0, None, tokens(0, 0))
        one = snapshot("first", 1, "one", tokens(100, 5, read=80))
        two = snapshot("first", 2, "two", tokens(140, 9, read=80))
        missing_id = snapshot("first", 3, None, tokens(145, 10, read=80))
        reset = snapshot("second", 0, None, tokens(0, 0))
        three = snapshot("second", 1, "three", tokens(10, 3))
        decreased = snapshot("second", 2, "ambiguous-reset", tokens(5, 2))
        path = self.fixture("events.jsonl", one, start, missing_id,
                            request("one", tokens(20, 5, read=80), mode="split_input"),
                            "{malformed " + SECRET)
        mirror = self.fixture("archive.jsonl.gz", three, two, reset, one, decreased,
                              request(None, tokens(9, 1)))
        report = self.report(path, mirror)
        self.assertEqual(report["total"]["requests"], 3)
        self.assertEqual(report["total"]["total_tokens"], 162)
        self.assertEqual(report["coverage"]["duplicates"], 2)
        self.assertEqual(report["coverage"]["gaps"], {
            "counter_regression": 1, "malformed_line": 1, "missing_request_identity": 2,
        })


    def test_native_request_records_and_unsupported_sources(self):
        claude_usage = {"input_tokens": 20, "output_tokens": 5,
                        "cache_read_input_tokens": 75, "cache_creation_input_tokens": 5}
        claude = {"type": "assistant", "message": {"id": SECRET + "-msg",
                  "stop_reason": "tool_use", "model": SECRET, "usage": claude_usage}}
        partial = {"type": "assistant", "message": dict(claude["message"], stop_reason=None)}
        codex = {"type": "token_usage_record", "payload": {
            "response_id": SECRET + "-response", "model": SECRET,
            "usage": {"input_tokens": 100, "cached_input_tokens": 75,
                      "cache_write_input_tokens": 5, "output_tokens": 5,
                      "reasoning_output_tokens": 2, "total_tokens": 105},
            "thread_token_usage": {"total_tokens": 700},
        }}
        linked = dict(request(SECRET + "-response", tokens(20, 5, read=75, write=5),
                              mode="split_input", stage="implementation", source="acp"),
                      provider="codex", model=SECRET)
        acp = {"jsonrpc": "2.0", "method": "session/update", "params": {
            "sessionId": SECRET, "update": {"sessionUpdate": "usage_update", "used": 575,
                                           "size": 1000, "cost": {"amount": 0.5, "currency": "USD"}},
        }}
        incomplete = {"type": "assistant", "message": dict(partial["message"], id="without-final")}
        codex_legacy = {"type": "event_msg", "payload": {"type": "token_count", "info": {"total_token_usage": {}}}}
        path = self.fixture("native.jsonl", claude, partial, codex, linked, acp, incomplete,
                            codex_legacy, {"source": "trae", "model": SECRET, "usage": tokens(1, 2)})
        report = self.report(path)
        self.assertEqual(report["total"]["requests"], 2)
        self.assertEqual(report["total"]["total_tokens"], 210)
        self.assertEqual(report["total"]["cache_write_tokens"], 10)
        self.assertEqual(report["total"]["reasoning_output_tokens"], None)
        self.assertEqual(report["total"]["known_subtotals"]["reasoning_output_tokens"], 2)
        self.assertEqual(report["by_stage"]["unattributed"]["total_tokens"], 105)
        self.assertEqual(report["by_stage"]["implementation"]["total_tokens"], 105)
        self.assertEqual(report["coverage"]["duplicates"], 1)
        self.assertEqual(report["coverage"]["gaps"], {
            "incomplete_claude_request": 1, "unlinked_acp_usage": 1,
            "unlinked_codex_counter": 1, "unknown_trae_format": 1,
        })

    def test_estimates_are_separate_from_receipt_matched_debits(self):
        def debit(request_id, micros, receipt_id):
            return dict(schema=SCHEMA, kind="debit", provider="example-provider",
                        request_id=request_id, receipt_id=receipt_id, usd_micros=micros)
        price_table = self.home / (SECRET + "-prices.json")
        price_table.write_text(json.dumps([{
            "provider": "example-provider", "model": "example-model",
            "per_million_usd_micros": {
                "fresh_input_tokens": 20_000_000, "cache_read_tokens": 10_000_000,
                "cache_write_tokens": 100_000_000, "output_tokens": 40_000_000,
            },
        }]))
        one = request("priced", tokens(100, 5, read=80, write=5), stage="approval")
        two = request("missing-cache", {"input_tokens": 10, "output_tokens": 2}, stage="rollback")
        verified = debit("priced", 4500, SECRET)
        path = self.fixture("expenses.jsonl", one, two, verified, verified,
                            debit("unmatched", 9999, "unmatched-receipt"))
        report = self.report(path, extra=("--prices", str(price_table)))
        self.assertEqual(report["total"]["total_tokens"], 117)
        self.assertEqual(report["total"]["cache_read_tokens"], None)
        self.assertEqual(report["total"]["known_subtotals"]["cache_read_tokens"], 80)
        self.assertEqual(report["cost"], {
            "estimated_usd": "0.0018", "estimated_requests": 1,
            "verified_debit_usd": "0.0045", "verified_debit_requests": 1,
            "unknown_estimate_requests": 1, "unknown_debit_requests": 1,
            "unmatched_receipts": 1, "conflicting_receipts": 0,
        })

    def test_comparison_requires_matching_scope_model_and_complete_capture(self):
        current = self.fixture("current.jsonl", request("one", tokens(100, 5)))
        baseline = request("two", tokens(200, 10))
        reference = self.fixture("reference.jsonl", baseline)
        common = ("--scope", SECRET, "--against-scope", SECRET, "--complete-captures")
        comparison = self.report(current, extra=("--against", str(reference), *common))["comparison"]
        self.assertEqual(comparison, {"reference_over_current_tokens": "2", "tokens_saved": 105})
        different_model = self.fixture("different-model.jsonl", dict(baseline, model="different"))
        incomplete = self.fixture("incomplete.jsonl", baseline, "{malformed " + SECRET)
        for path, options, reason in (
            (reference, (), "capture_completeness_unconfirmed"),
            (reference, ("--scope", SECRET, "--against-scope", "elsewhere",
                         "--complete-captures"), "acceptance_scope_mismatch"),
            (different_model, common, "model_mismatch_or_unknown"),
            (incomplete, common, "incomplete_token_coverage"),
        ):
            with self.subTest(reason=reason):
                result = self.report(current, extra=("--against", str(path), *options))["comparison"]
                self.assertIn(reason, result["withheld"])
                self.assertNotIn("reference_over_current_tokens", result)

    def test_unknown_usage_and_conflicting_stages_stay_visible(self):
        same = request("one", tokens(100, 5), stage="coordination")
        other = dict(same, stage="approval")
        fixed = request("two", tokens(20, 2), stage="entry")
        invalid_gzip = self.home / (SECRET + ".jsonl.gz")
        invalid_gzip.write_text(SECRET)
        unclassified = self.fixture("unknown.jsonl", {"type": "user", "content": SECRET})
        path = self.fixture("main.jsonl", same, other, fixed, {"schema": SECRET, "kind": "request"})
        report = self.report(path, invalid_gzip, unclassified)
        self.assertEqual(report["total"]["total_tokens"], 127)
        self.assertEqual(report["by_stage"]["unattributed"]["total_tokens"], 105)
        self.assertEqual(report["coverage"]["gaps"], {
            "conflicting_stage": 1, "unknown_format": 1, "unreadable_input": 1,
            "no_usage_in_input": 1,
        })

    def test_argument_and_unreadable_input_diagnostics_keep_private_values_out(self):
        invalid = subprocess.run([sys.executable, str(CLI), "--" + SECRET],
                                 capture_output=True, text=True)
        self.assertEqual(invalid.returncode, 2)
        self.assertEqual(invalid.stderr, "invalid_arguments\n")
        path = self.home / (SECRET + ".jsonl")
        self.assertEqual(self.report(path)["coverage"]["gaps"], {"unreadable_input": 1})


if __name__ == "__main__":
    unittest.main()
