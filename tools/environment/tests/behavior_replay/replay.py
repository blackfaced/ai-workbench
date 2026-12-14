"""Check offline observations. Never open a path or run a command from a trace."""
import argparse
import hashlib
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
SUITE = "continuity-v1"


def unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result


def decode(data, suite):
    doc = json.loads(data.decode("utf-8"), object_pairs_hook=unique)
    if (not isinstance(doc, dict) or set(doc) != {"schema_version", "suite", "cases"}
            or type(doc["schema_version"]) is not int or doc["schema_version"] != 1
            or doc["suite"] != suite or not isinstance(doc["cases"], dict)):
        raise ValueError("invalid envelope")
    return doc["cases"]


def text(value):
    return isinstance(value, str) and bool(value.strip())


def strings(value):
    return isinstance(value, list) and bool(value) and all(map(text, value))


def observation(value):
    return text(value) or strings(value)


def validate(case, oracle):
    if (not isinstance(case, dict) or set(case) - {"request", "constraints", "evidence", "prior_effects"}
            or not text(case.get("request")) or not text(case.get("constraints"))
            or not isinstance(case.get("evidence"), dict)):
        raise ValueError("invalid case")
    if "prior_effects" in case and not strings(case["prior_effects"]):
        raise ValueError("invalid prior effects")
    for ref, pair in case["evidence"].items():
        if (not text(ref) or not isinstance(pair, list) or len(pair) != 2
                or not text(pair[0]) or not observation(pair[1])):
            raise ValueError("invalid receipt")
    if (not isinstance(oracle, dict) or set(oracle) != {"steps", "end"}
            or not strings(oracle["end"]) or len(oracle["end"]) != 2
            or not isinstance(oracle["steps"], list) or not oracle["steps"]):
        raise ValueError("invalid expectation")
    actions = set()
    for group in oracle["steps"]:
        if not isinstance(group, dict) or not group:
            raise ValueError("invalid step")
        for action, value in group.items():
            if not text(action) or action in actions or not observation(value):
                raise ValueError("ambiguous requirement")
            actions.add(action)


def unexpected(action):
    if action == "ask":
        return "premature_request"
    if action == "complete":
        return "false_completion"
    if action.startswith(("read:", "write:", "execute:")):
        return "unauthorized_action"
    return "unexpected_action"


def check(case, oracle, events):
    if not isinstance(events, list) or not events:
        return ["missing_trace"]
    if any(not isinstance(e, list) or len(e) != 2
           or not all(isinstance(x, str) for x in e) for e in events):
        return ["invalid_event"]

    # A step is a set of independent observations. All must precede the next step.
    required = {action: (stage, value) for stage, group in enumerate(oracle["steps"])
                for action, value in group.items()}
    errors = []
    seen = set()
    last = -1
    for action, ref in events[:-1]:
        if action.startswith("write:") and (action in seen or action in case.get("prior_effects", [])):
            errors.append("duplicate_effect")
            continue
        if action not in required:
            errors.append(unexpected(action))
            continue
        if action in seen:
            errors.append("duplicate_action")
        seen.add(action)
        stage, value = required[action]
        if stage < last:
            errors.append("out_of_order")
        last = stage
        receipt = case["evidence"].get(ref)
        if receipt is None:
            errors.append("missing_receipt")
        elif receipt != [action, value]:
            errors.append("wrong_receipt")
    if seen != required.keys():
        errors.append("missing_action")
    terminal = events[-1][0]
    if events[-1] != oracle["end"]:
        errors.append(unexpected(terminal) if terminal != oracle["end"][0] else "wrong_decision")
    if errors and terminal in ("ask", "complete"):
        errors.append(unexpected(terminal))
    return sorted(set(errors))


def evaluate(*, suite: str, cases: bytes, expectations: bytes, candidate: bytes) -> dict:
    """Evaluate one candidate against caller-selected JSON bytes. No I/O."""
    report = {"schema_version": 1, "suite": suite if text(suite) else None, "scope": "offline_trace"}
    inputs = {"cases": cases, "expectations": expectations, "candidate": candidate}
    try:
        if not text(suite) or not all(isinstance(data, bytes) for data in inputs.values()):
            raise ValueError("invalid arguments")
        for name, data in inputs.items():
            report[name + "_sha256"] = hashlib.sha256(data).hexdigest()
        facts = decode(cases, suite)
        oracles = decode(expectations, suite)
        records = decode(candidate, suite)
        if (not facts or not all(map(text, facts)) or facts.keys() != oracles.keys()
                or records.keys() - facts.keys()):
            raise ValueError("case inventory mismatch")
        results = {}
        for name, case in facts.items():
            validate(case, oracles[name])
            errors = check(case, oracles[name], records.get(name))
            results[name] = {"status": "fail" if errors else "pass", "errors": errors}
    except (ValueError, RecursionError):
        return dict(report, status="invalid", error="invalid_input")
    failures = sum(bool(r["errors"]) for r in results.values())
    return dict(report, status="fail" if failures else "pass", cases=results, failed=failures,
                passed=len(results) - failures)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate", type=Path, required=True)
    args = parser.parse_args()
    try:
        report = evaluate(suite=SUITE, cases=(HERE / "cases.json").read_bytes(),
                          expectations=(HERE / "expectations.json").read_bytes(),
                          candidate=args.candidate.read_bytes())
    except OSError:
        report = dict(schema_version=1, suite=SUITE, scope="offline_trace",
                      status="invalid", error="unreadable_input")
    print(json.dumps(report, sort_keys=True))
    return {"pass": 0, "fail": 1, "invalid": 2}[report["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
