#!/usr/bin/env python3
"""Summarize explicitly supplied local delivery-usage records."""
import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
import gzip
import json
from pathlib import Path
import sys
from typing import Optional
import zlib


SCHEMA = "aiwb.usage.v1"
STAGES = ("entry", "coordination", "implementation", "approval", "rework", "rollback",
          "unattributed")
INPUT_PARTS = ("fresh_input_tokens", "cache_read_tokens", "cache_write_tokens")
PRICE_FIELDS = (*INPUT_PARTS, "output_tokens")
FIELDS = ("input_tokens", *INPUT_PARTS, "output_tokens", "reasoning_output_tokens", "total_tokens")


class Gap(ValueError):
    """A fixed report reason, independent of record contents."""


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise Gap("malformed_line")
        result[key] = value
    return result


def invalid_constant(value):
    raise Gap("malformed_line")


def load_json(data):
    return json.loads(data, object_pairs_hook=unique_object, parse_constant=invalid_constant)


def object_value(value):
    if not isinstance(value, dict):
        raise Gap("invalid_event")
    return value


def label(value):
    return value if isinstance(value, str) and value.strip() else None


def amount(value):
    if value is not None and (type(value) is not int or not 0 <= value < 2**63):
        raise Gap("invalid_count")
    return value


def fill_totals(usage):
    total_input = usage["input_tokens"]
    input_parts = [usage[key] for key in INPUT_PARTS]
    known_input = sum(count for count in input_parts if count is not None)
    if total_input is not None and (known_input > total_input or
                                   (None not in input_parts and known_input != total_input)):
        raise Gap("inconsistent_usage")
    if total_input is None and None not in input_parts:
        usage["input_tokens"] = known_input
    if (total_input is not None and usage["fresh_input_tokens"] is None
            and None not in input_parts[1:]):
        usage["fresh_input_tokens"] = total_input - known_input
    output = usage["output_tokens"]
    reasoning = usage["reasoning_output_tokens"]
    if output is not None and reasoning is not None and reasoning > output:
        raise Gap("inconsistent_usage")
    total_input = usage["input_tokens"]
    usage["total_tokens"] = None if total_input is None or output is None else total_input + output
    return usage


def normalize(usage, mode):
    usage = object_value(usage)
    tokens = {key: amount(usage.get(key)) for key in FIELDS
              if key not in ("total_tokens", "fresh_input_tokens")}
    tokens["fresh_input_tokens"] = None
    if mode == "split_input":
        tokens["fresh_input_tokens"], tokens["input_tokens"] = tokens["input_tokens"], None
    elif mode != "total_input":
        raise Gap("unknown_usage_mode")
    return fill_totals(tokens)


@dataclass
class Request:
    provider: str
    request_id: Optional[str]
    model: Optional[str]
    stage: Optional[str]
    usage: dict

    @classmethod
    def read(cls, event, *, allow_missing_id=False):
        provider = label(event.get("provider"))
        request_id = label(event.get("request_id"))
        if provider is None or (request_id is None and not allow_missing_id):
            raise Gap("missing_request_identity")
        stage = event.get("stage")
        if stage is not None and stage not in STAGES:
            raise Gap("unknown_stage")
        return cls(provider, request_id, label(event.get("model")), stage,
                   normalize(event.get("usage"), event.get("mode")))


def request_key(event):
    key = (label(event.get("provider")), label(event.get("request_id")))
    if None in key:
        raise Gap("missing_request_identity")
    return key


def reconcile(values):
    available = {value for value in values if value is not None}
    if len(available) > 1:
        raise Gap("conflicting_request")
    return next(iter(available), None)


def merge_requests(copies, gaps):
    first = copies[0]
    tokens = fill_totals({key: reconcile(copy.usage[key] for copy in copies) for key in FIELDS})
    request_id = reconcile(copy.request_id for copy in copies)
    try:
        stage = reconcile(copy.stage for copy in copies if copy.stage != "unattributed")
    except Gap:
        gaps["conflicting_stage"] += 1
        stage = None
    try:
        model = reconcile(copy.model for copy in copies)
    except Gap:
        gaps["conflicting_model"] += 1
        model = None
    return Request(first.provider, request_id, model, stage or "unattributed", tokens)


def counter_delta(current, previous):
    delta = {}
    for key in FIELDS:
        now, before = current[key], previous[key]
        if now is None or before is None:
            delta[key] = None
        elif now < before:
            raise Gap("counter_regression")
        else:
            delta[key] = now - before
    return fill_totals(delta)


def aggregate(requests):
    totals = {"requests": len(requests)}
    missing = {}
    known = {}
    for key in FIELDS:
        values = [request.usage[key] for request in requests]
        unknown = values.count(None)
        subtotal = sum(value for value in values if value is not None)
        totals[key] = None if unknown else subtotal
        if unknown:
            missing[key] = unknown
            known[key] = subtotal
    totals["missing_values"] = missing
    totals["known_subtotals"] = known
    return totals


def read_prices(path):
    if path is None:
        return {}
    if not path.is_file():
        raise Gap("unreadable_price_table")
    rows = load_json(path.read_bytes())
    if not isinstance(rows, list):
        raise Gap("invalid_price_table")
    prices = {}
    for row in rows:
        row = object_value(row)
        key = (label(row.get("provider")), label(row.get("model")))
        if None in key or key in prices:
            raise Gap("invalid_price_table")
        rates = object_value(row.get("per_million_usd_micros"))
        if any(field not in PRICE_FIELDS for field in rates):
            raise Gap("invalid_price_table")
        prices[key] = {field: amount(value) for field, value in rates.items()}
    return prices


def estimate(request, prices):
    rates = prices.get((request.provider, request.model))
    if rates is None:
        return None
    result = 0
    for field in PRICE_FIELDS:
        tokens = request.usage[field]
        if tokens == 0:
            continue
        rate = rates.get(field)
        if rate is None or tokens is None:
            return None
        result += rate * tokens
    return result


def format_decimal(value, decimals):
    whole, fractional = divmod(value, 10**decimals)
    return f"{whole}.{fractional:0{decimals}d}".rstrip("0").rstrip(".")


def costs(requests, estimates, debits):
    keys = [(request.provider, request.request_id) for request in requests]
    estimated = [estimates[key] for key in keys if estimates[key] is not None]
    verified = [debits[key] for key in keys if key in debits]
    return {
        "estimated_usd": format_decimal(sum(estimated), 12) if estimated else None,
        "estimated_requests": len(estimated),
        "verified_debit_usd": format_decimal(sum(verified), 6) if verified else None,
        "verified_debit_requests": len(verified),
        "unknown_estimate_requests": len(keys) - len(estimated),
        "unknown_debit_requests": len(keys) - len(verified),
    }


class Ledger:
    def __init__(self):
        self.requests = defaultdict(list)
        self.counters = defaultdict(lambda: defaultdict(list))
        self.claude_partial = set()
        self.receipts = defaultdict(set)
        self.formats = Counter()
        self.gaps = Counter()
        self.inputs = 0
        self.duplicates = 0

    def add_request(self, request):
        self.requests[request.provider, request.request_id].append(request)

    def ingest(self, event):
        event = object_value(event)
        if event.get("schema") == SCHEMA:
            self.ingest_normalized(event)
        elif "schema" in event:
            raise Gap("unknown_format")
        elif event.get("source") == "trae":
            self.formats["trae_unknown"] += 1
            raise Gap("unknown_trae_format")
        elif event.get("type") == "assistant":
            self.ingest_claude(event)
        elif event.get("type") == "token_usage_record":
            self.ingest_codex(event)
        elif event.get("type") == "event_msg":
            payload = object_value(event.get("payload"))
            if payload.get("type") == "token_count" and payload.get("info") is not None:
                self.formats["codex_counter"] += 1
                raise Gap("unlinked_codex_counter")
        elif event.get("jsonrpc") == "2.0":
            self.ingest_acp(event)
        elif event.get("type") not in ("user", "system", "result", "stream_event", "session_meta",
                                       "turn_context", "response_item", "compacted"):
            raise Gap("unknown_format")

    def ingest_normalized(self, event):
        self.formats["aiwb_usage_v1"] += 1
        kind = event.get("kind")
        if kind == "request":
            self.add_request(Request.read(event))
        elif kind == "snapshot":
            self.add_snapshot(event)
        elif kind == "debit":
            key = request_key(event)
            receipt = label(event.get("receipt_id"))
            micros = amount(event.get("usd_micros"))
            if receipt is None or micros is None:
                raise Gap("invalid_receipt")
            self.receipts[key].add((receipt, micros))
        elif kind == "gap":
            raise Gap("declared_missing_usage")
        else:
            raise Gap("unknown_event")

    def ingest_claude(self, event):
        self.formats["claude_assistant"] += 1
        message = object_value(event.get("message"))
        request_id = label(message.get("id"))
        if request_id is None:
            raise Gap("missing_request_identity")
        if not label(message.get("stop_reason")) or event.get("aborted") or event.get("error"):
            self.claude_partial.add(("anthropic", request_id))
            return
        usage = object_value(message.get("usage"))
        record = Request.read({
            "provider": "anthropic", "request_id": request_id, "model": message.get("model"),
            "mode": "split_input",
            "usage": {"input_tokens": usage.get("input_tokens"),
                      "output_tokens": usage.get("output_tokens"),
                      "cache_read_tokens": usage.get("cache_read_input_tokens"),
                      "cache_write_tokens": usage.get("cache_creation_input_tokens")},
        })
        self.add_request(record)

    def ingest_codex(self, event):
        self.formats["codex_token_usage_record"] += 1
        payload = object_value(event.get("payload"))
        usage = object_value(payload.get("usage"))
        record = Request.read({
            "provider": "codex", "request_id": payload.get("response_id"), "model": payload.get("model"),
            "mode": "total_input",
            "usage": {"input_tokens": usage.get("input_tokens"),
                      "output_tokens": usage.get("output_tokens"),
                      "cache_read_tokens": usage.get("cached_input_tokens"),
                      "cache_write_tokens": usage.get("cache_write_input_tokens"),
                      "reasoning_output_tokens": usage.get("reasoning_output_tokens")},
        })
        stated_total = amount(usage.get("total_tokens"))
        if stated_total is not None and record.usage["total_tokens"] not in (None, stated_total):
            raise Gap("inconsistent_usage")
        self.add_request(record)

    def ingest_acp(self, event):
        params = event.get("params")
        if event.get("method") == "session/update" and isinstance(params, dict):
            update = object_value(params.get("update"))
            if update.get("sessionUpdate") == "usage_update":
                self.formats["acp_usage_update"] += 1
                raise Gap("unlinked_acp_usage")
        result = event.get("result")
        if isinstance(result, dict) and "usage" in result:
            self.formats["acp_usage_result"] += 1
            raise Gap("unlinked_acp_usage")

    def add_snapshot(self, event):
        counter = label(event.get("counter_id"))
        epoch = label(event.get("epoch"))
        sequence = amount(event.get("sequence"))
        if counter is None or epoch is None or sequence is None:
            raise Gap("missing_counter_identity")
        record = Request.read(event, allow_missing_id=True)
        if sequence == 0 and record.request_id is not None:
            raise Gap("invalid_counter_baseline")
        self.counters[record.provider, counter, epoch][sequence].append(record)

    def process_counter(self, snapshots):
        previous = None
        previous_sequence = -1
        for sequence, copies in sorted(snapshots.items()):
            try:
                current = merge_requests(copies, self.gaps)
            except Gap:
                self.gaps["conflicting_snapshot"] += 1
                previous = None
                continue
            self.duplicates += len(copies) - 1
            if sequence > 0:
                if previous is None or previous_sequence != sequence - 1:
                    self.gaps["missing_counter_sample"] += 1
                else:
                    try:
                        usage = counter_delta(current.usage, previous.usage)
                    except Gap as exc:
                        self.gaps[str(exc)] += 1
                        break
                    if current.request_id is None:
                        self.gaps["missing_request_identity"] += 1
                    else:
                        self.add_request(replace(current, usage=usage))
            previous, previous_sequence = current, sequence

    def read(self, path):
        self.inputs += 1
        if path.suffix not in (".jsonl", ".gz"):
            self.gaps["unsupported_file_format"] += 1
            return
        opener = gzip.open if path.suffix == ".gz" else open
        observations = sum(self.formats.values()) + sum(self.gaps.values())
        try:
            if not path.is_file():
                raise OSError
            with opener(path, "rb") as stream:
                found = False
                for line in stream:
                    if not line.strip():
                        continue
                    found = True
                    try:
                        self.ingest(load_json(line))
                    except Gap as exc:
                        self.gaps[str(exc)] += 1
                    except (ValueError, RecursionError):
                        self.gaps["malformed_line"] += 1
                if not found:
                    self.gaps["empty_input"] += 1
                elif observations == sum(self.formats.values()) + sum(self.gaps.values()):
                    self.gaps["no_usage_in_input"] += 1
        except (OSError, EOFError, zlib.error, ValueError):
            self.gaps["unreadable_input"] += 1

    def finish(self, prices):
        for snapshots in self.counters.values():
            self.process_counter(snapshots)
        requests = []
        for copies in self.requests.values():
            try:
                requests.append(merge_requests(copies, self.gaps))
                self.duplicates += len(copies) - 1
            except Gap as exc:
                self.gaps[str(exc)] += 1
        missing_claude = self.claude_partial - {
            (request.provider, request.request_id) for request in requests
        }
        if missing_claude:
            self.gaps["incomplete_claude_request"] = len(missing_claude)
        if not requests and not self.gaps:
            self.gaps["no_request_records"] += 1
        estimates = {(request.provider, request.request_id): estimate(request, prices)
                     for request in requests}
        receipt_claims = Counter((provider, receipt) for (provider, _), receipts in self.receipts.items()
                                 for receipt in {receipt for receipt, _ in receipts})
        debits = {}
        for key, receipts in self.receipts.items():
            if len(receipts) == 1:
                receipt, micros = next(iter(receipts))
                if receipt_claims[key[0], receipt] == 1:
                    debits[key] = micros
        by_stage = {}
        for stage in STAGES:
            group = [request for request in requests if request.stage == stage]
            by_stage[stage] = dict(aggregate(group), cost=costs(group, estimates, debits))
        report = {
            "total": aggregate(requests),
            "by_stage": by_stage,
            "cost": dict(costs(requests, estimates, debits),
                         unmatched_receipts=len(self.receipts.keys() - estimates.keys()),
                         conflicting_receipts=len(self.receipts) - len(debits)),
            "coverage": {"inputs": self.inputs, "formats": dict(self.formats),
                         "duplicates": self.duplicates, "gaps": dict(self.gaps)},
        }
        return report, {(request.provider, request.model) for request in requests}


def comparison(current, reference, current_models, reference_models, args):
    withheld = []
    if not args.complete_captures:
        withheld.append("capture_completeness_unconfirmed")
    if not label(args.scope) or not label(args.against_scope):
        withheld.append("acceptance_scope_unknown")
    elif args.scope != args.against_scope:
        withheld.append("acceptance_scope_mismatch")
    if (len(current_models) != 1 or current_models != reference_models
            or next(iter(current_models))[1] is None):
        withheld.append("model_mismatch_or_unknown")
    current_tokens = current["total"]["total_tokens"]
    reference_tokens = reference["total"]["total_tokens"]
    if (current["coverage"]["gaps"] or reference["coverage"]["gaps"]
            or current_tokens is None or reference_tokens is None):
        withheld.append("incomplete_token_coverage")
    if current_tokens == 0 or reference_tokens == 0:
        withheld.append("empty_token_total")
    if withheld:
        return {"withheld": withheld}
    # Integer arithmetic rounds the positive ratio half up at six decimal places.
    factor = (2 * reference_tokens * 10**6 + current_tokens) // (2 * current_tokens)
    return {"reference_over_current_tokens": format_decimal(factor, 6),
            "tokens_saved": reference_tokens - current_tokens}


def report_paths(paths, prices, invalid_price_table):
    ledger = Ledger()
    if invalid_price_table:
        ledger.gaps["invalid_price_table"] += 1
    for path in paths:
        ledger.read(path)
    return ledger.finish(prices)


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, "invalid_arguments\n")


def main():
    parser = Parser(prog="usage_report.py", description=__doc__, allow_abbrev=False)
    parser.add_argument("--input", required=True, action="append", type=Path,
                        help="Path to a JSONL or gzip JSONL input. Repeat for one delivery.")
    parser.add_argument("--prices", type=Path, help="Path to an optional local USD price table.")
    parser.add_argument("--against", type=Path, action="append",
                        help="Reference delivery input path. Repeat for multiple files.")
    parser.add_argument("--scope", help="Acceptance scope of the current delivery.")
    parser.add_argument("--against-scope", help="Acceptance scope of the reference delivery.")
    parser.add_argument("--complete-captures", action="store_true",
                        help="Assert external confirmation of full capture in both deliveries.")
    args = parser.parse_args()
    if args.against is None and (args.scope or args.against_scope or args.complete_captures):
        parser.error(None)
    invalid_price_table = False
    try:
        prices = read_prices(args.prices)
    except (OSError, ValueError, RecursionError):
        prices = {}
        invalid_price_table = True
    report, models = report_paths(args.input, prices, invalid_price_table)
    if args.against:
        reference, reference_models = report_paths(args.against, prices, invalid_price_table)
        report["reference"] = reference
        report["comparison"] = comparison(report, reference, models, reference_models, args)
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    sys.exit(main())
