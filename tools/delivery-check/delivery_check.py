#!/usr/bin/env python3
"""Reconcile candidate-bound checks from an explicit local project run record."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import stat
import subprocess


GIT_ORIGIN = r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)([\w.-]+/[\w.-]+)"
COMMIT = r"[0-9a-f]{40}(?:[0-9a-f]{24})?"
DIGEST = r"[0-9a-f]{64}"
UUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
ISSUE = r"https://github\.com/([\w.-]+/[\w.-]+)/issues/[1-9][0-9]*"


def digest_json(value):
    encoded = json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode()).hexdigest()


def strings(value, nonempty=False):
    return isinstance(value, list) and (not nonempty or bool(value)) and all(
        isinstance(item, str) and bool(item.strip()) for item in value
    )


def read_json(path):
    if not path.is_absolute():
        raise ValueError("expected an absolute input path")
    with path.open(encoding="utf-8") as stream:
        value = json.load(stream)
    if not isinstance(value, dict) or type(value.get("schema_version")) is not int or value["schema_version"] != 1:
        raise ValueError("expected a schema_version 1 object")
    return value


def git_bytes(root, *args):
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_NO_LAZY_FETCH="1",
               GIT_NO_REPLACE_OBJECTS="1")
    argv = ["git", "--no-optional-locks", "-C", str(root), "-c", "core.fsmonitor=false", *args]
    return subprocess.check_output(
        argv, stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10, env=env,
    )


def git(root, *args):
    return git_bytes(root, *args).decode("utf-8", "surrogateescape").strip()


def verify_origin(repository, root):
    origins = git(root, "config", "--local", "--get-all", "remote.origin.url").splitlines()
    origin = re.fullmatch(GIT_ORIGIN, origins[0]) if len(origins) == 1 else None
    if not origin or origin[1].removesuffix(".git").lower() != repository:
        raise ValueError("checkout origin mismatch")


def observe_checkout(repository, root):
    if not root.is_absolute() or Path(git(root, "rev-parse", "--show-toplevel")).resolve() != root.resolve():
        raise ValueError("checkout root mismatch")
    verify_origin(repository, root)
    head = ("rev-parse", "HEAD^{commit}", "--symbolic-full-name", "HEAD")
    first = git(root, *head)
    entries = git_bytes(root, "ls-files", "-v", "-z").split(b"\0")
    hidden = any(item.startswith(b"S") or item[:1].islower() for item in entries)
    status = git(root, "status", "--porcelain=v1", "--untracked-files=normal", "--ignore-submodules=none")
    last = git(root, *head)
    commit, branch = last.splitlines()
    if not re.fullmatch(COMMIT, commit) or first != last:
        raise ValueError("unstable checkout")
    return {"commit": commit, "branch": branch, "checkout": str(root.resolve()), "clean": not status and not hidden,
            "hidden": hidden}


def observe_repositories(repositories):
    observed = {}
    for repository, checkout in repositories.items():
        try:
            observed[repository] = observe_checkout(repository, Path(checkout))
        except (OSError, ValueError, subprocess.SubprocessError):
            observed[repository] = None
    return observed


def file_stamp(stat):
    return (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)


def file_digest(root, pathname):
    path = Path(pathname)
    if path.is_absolute() or ".." in path.parts or ".git" in path.parts:
        raise ValueError("expected a checkout-relative artifact")
    file = root / path
    if file.resolve() != file or not file.is_file():
        raise ValueError("artifact unavailable or not a regular checkout file")
    with file.open("rb") as stream:
        before = file_stamp(os.fstat(stream.fileno()))
        digest = hashlib.sha256()
        for chunk in iter(lambda: stream.read(65536), b""):
            digest.update(chunk)
        if file_stamp(file.stat()) != before:
            raise ValueError("artifact_changed_during_read")
    return digest.hexdigest()


def active_results(rows):
    attempts = {}
    for row in rows:
        attempt = row["attempt_id"]
        if not isinstance(attempt, str) or not attempt.strip():
            raise ValueError("missing result attempt identity")
        if attempt in attempts and attempts[attempt] != row:
            raise ValueError("conflicting result attempt identity")
        attempts[attempt] = row
    active = {}
    for row in attempts.values():
        if (row["status"] not in ("pass", "fail") or
                not re.fullmatch(DIGEST, row["snapshot"]) or not strings(row["evidence_refs"], nonempty=True) or
                (row["status"] == "fail" and not strings([row.get("assertion")], nonempty=True))):
            raise ValueError("invalid independent check result")
        active[row["check"], row["snapshot"]] = row
    # First occurrence defines order. An identical replay cannot refresh a receipt.
    return active, {attempt: i for i, attempt in enumerate(attempts)}


def observe_check(check, repositories):
    candidate = repositories.get(check["repository"])
    if not candidate:
        raise ValueError("checkout_unverified")
    if (not strings(check.get("command"), nonempty=True) or not strings([check.get("runtime")]) or
            not strings(check.get("fixtures")) or not isinstance(check.get("consumes"), list)):
        raise ValueError("check_conditions_unknown")
    root = Path(candidate["checkout"])
    files = {name: file_digest(root, name) for name in [check["test"], *check["fixtures"]]}
    consumed = []
    for dependency in check["consumes"]:
        producer = repositories.get(dependency["repository"])
        if not producer:
            raise ValueError("producer_unverified")
        produced = file_digest(Path(producer["checkout"]), dependency["export"])
        actual = file_digest(root, dependency["input"])
        if produced != actual:
            raise ValueError("consumed_artifact_mismatch")
        consumed.append({
            "repository": dependency["repository"], "export": dependency["export"],
            "input": dependency["input"], "producer": producer, "sha256": actual,
        })
    return {"candidate": candidate, "files": files, "consumed": consumed}


def tracked_input(candidate, name):
    root = Path(candidate["checkout"])
    if Path(name).as_posix() != name:
        raise ValueError("input_closure_unknown")
    entry = git(root, "ls-tree", "-z", candidate["commit"], "--", f":(literal){name}")
    tracked = re.fullmatch(r"(100644|100755) blob (" + COMMIT + r")\t" + re.escape(name) + "\0", entry)
    if not tracked:
        raise ValueError("closure_input_untracked")
    if bool((root / name).stat().st_mode & stat.S_IXUSR) != (tracked[1] == "100755"):
        raise ValueError("closure_input_mode_mismatch")
    return tracked.groups()


def snapshot_inputs(check, identity):
    candidate = identity["candidate"]
    closure = check["input_closure"]
    if (not isinstance(closure, dict) or closure.get("complete") is not True
            or not strings(closure.get("paths"))):
        raise ValueError("input_closure_unknown")
    root = Path(candidate["checkout"])
    files = dict(identity["files"])
    for name in closure["paths"]:
        files[name] = file_digest(root, name)
    tracked = {name: [sha, tracked_input(candidate, name)] for name, sha in files.items()}
    consumed = []
    for artifact in identity["consumed"]:
        producer = artifact["producer"]
        consumed.append({
            **artifact,
            "producer": producer["checkout"],
            "versions": [tracked_input(producer, artifact["export"]),
                         tracked_input(candidate, artifact["input"])],
        })
    return {"checkout": candidate["checkout"], "files": tracked, "consumed": consumed}


def pending_decisions(*, current, confirmed):
    """Compare independently versioned plan decisions. Returns no action grants."""
    def valid(plan):
        if not isinstance(plan, dict) or set(plan) != {"repository", "task_id", "decisions"}:
            return False
        items = plan["decisions"]
        return (strings([plan["repository"], plan["task_id"]])
                and isinstance(items, dict) and {"goal", "tests"} <= items.keys()
                and strings(list(items)) and strings(list(items.values())))

    if not valid(current):
        raise ValueError("incomplete current plan")
    now = current["decisions"]
    if not valid(confirmed) or any(current[k] != confirmed[k] for k in ("repository", "task_id")):
        return sorted(now)
    before = confirmed["decisions"]
    return sorted(key for key in now.keys() | before.keys() if now.get(key) != before.get(key))


def read_handoff(*, current, confirmed, grant, lookup):
    """Compare a confirmed plan with a separately verified, live read grant.

    The caller supplies an exact scope and a target-specific public reference
    lookup. Never probe data or search other identities here.
    """
    if (not isinstance(current, dict) or set(current) != {"task_id", "repository", "target", "contract"}
            or not strings(list(current.values())) or current != confirmed):
        return {"plan": "reconfirm", "status": "scope_changed"}
    target = current["target"]
    result = {"plan": "reuse", "target": target}
    if (not isinstance(grant, dict) or set(grant) != {"scope", "access", "role", "reference"}
            or grant["scope"] != current
            or grant.get("access") != "read"
            or not strings([grant.get("role"), grant.get("reference")])):
        return dict(result, status="verify_read_authority")
    try:
        registration = lookup(target)
    except (OSError, KeyError, ValueError):
        return dict(result, status="registration_unavailable")
    if registration != [grant["role"], grant["reference"]]:
        return dict(result, status="verify_registration")
    return dict(result, status="matched", role=grant["role"], reference=grant["reference"])


def independent_result(policy, result):
    """A project supplies verified principal IDs and the oracle before execution."""
    if not isinstance(policy, dict):
        return False
    ids = [policy.get("author"), policy.get("designer"), policy.get("executor")]
    if not strings(ids) or not strings([policy.get("expected")]):
        return False
    author, designer, executor = [value.strip().casefold() for value in ids]
    return (not {author, designer, executor} & {"unknown", "n/a", "none", "unverified", "-"}
            and executor not in (author, designer)
            and result.get("executor") == policy["executor"]
            and result.get("transport_status") == "completed"
            and result.get("observation") == policy["expected"])


def assess(record, repositories):
    checks = record["checks"]
    results, order = active_results(record["results"])
    final = [name for name, check in checks.items() if check.get("final") is True]
    nonfinal = [name for name in checks if name not in final]
    project = record["project"]
    scope = [record["run_id"], record["task_id"], project]
    observed = {}
    visiting = set()

    def visit(name):
        if name in observed:
            return observed[name]
        item = {"status": "pending", "snapshot": None, "requires": []}
        if name in visiting or name not in checks:
            return {**item, "reason": "dependency_unknown"}
        visiting.add(name)
        check = checks[name]
        dependencies = check.get("requires")
        if strings(dependencies):
            if name in final:
                dependencies = list(dict.fromkeys([*dependencies, *nonfinal]))
            item["requires"] = dependencies
            prerequisite = {other: visit(other) for other in dependencies}
            try:
                identity = observe_check(check, repositories)
                item.update(identity)
                foreign = {
                    checks[key]["repository"] for key in dependencies if key in checks
                    and checks[key]["repository"] != check["repository"]
                }
                consumed_repositories = {artifact["repository"] for artifact in identity["consumed"]}
                dependency_unknown = any(not result["snapshot"] for result in prerequisite.values())
                if dependency_unknown or (name not in final and not foreign <= consumed_repositories):
                    item["reason"] = "dependency_unknown"
                else:
                    snapshots = {key: value["snapshot"] for key, value in prerequisite.items()}
                    inputs = identity
                    if name in final:
                        if any(value is None for value in repositories.values()):
                            raise ValueError("checkout_unverified")
                        inputs = {**identity, "integration_candidates": repositories}
                    elif "input_closure" in check:
                        inputs = snapshot_inputs(check, identity)
                    item["snapshot"] = digest_json([scope, name, check, inputs, snapshots])
                    result = results.get((name, item["snapshot"]))
                    if any(result["status"] != "pass" for result in prerequisite.values()):
                        item["reason"] = "dependency_not_passed"
                    elif result and result["status"] == "pass" and any(
                            order[result["attempt_id"]] <= order[dep["attempt_id"]]
                            for dep in prerequisite.values()):
                        item["reason"] = "dependency_retested"
                    elif (result and result["status"] == "pass" and "independent_qa" in check
                          and not independent_result(check["independent_qa"], result)):
                        item["reason"] = "independent_evidence_unverified"
                    elif result:
                        item.update({key: result[key] for key in ("status", "attempt_id", "evidence_refs")})
                        if result["status"] == "fail":
                            item["assertion"] = result["assertion"]
                    else:
                        item["reason"] = "current_check_unexecuted"
            except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError) as exc:
                item["reason"] = str(exc) if isinstance(exc, ValueError) else "check_conditions_unknown"
        else:
            item["reason"] = "dependency_unknown"
        visiting.remove(name)
        observed[name] = item
        return item

    ordered = [*nonfinal, *final]
    for name in ordered:
        visit(name)
    rerun = [name for name in ordered if observed[name]["status"] != "pass"]
    return {
        "status": "checks_passed" if final and not rerun else "pending",
        "checks": observed,
        "required_final": final,
        "rerun": rerun,
        **({} if final else {"reason": "final_integration_undeclared"}),
    }


def progress_events(matching, sender, recipient, submission, reused):
    """Order evidence by native cursor, never by arrival time or aggregate status."""
    seq = submission.get("seq")
    valid = type(seq) is int and seq >= 0
    ordered = sorted((e for e in matching if e is not submission
                      and e.get("session") in (sender, recipient)
                      and type(e.get("seq")) is int and e["seq"] >= (seq if valid else 0)),
                     key=lambda e: e["seq"])
    cursors = {e["seq"] for e in ordered}
    if reused or not valid or seq in cursors or len(cursors) != len(ordered):
        # Question IDs survive an ambiguous activity timeline. Never infer an answer.
        return [e for e in ordered if e["session"] == sender and e.get("kind") == "question"]
    return ordered


def next_feedback(events, sender, update):
    questions = {}
    report = None
    delivery = "none"
    for event in events:
        if event.get("session") != sender or not strings(event.get("evidence_refs"), nonempty=True):
            continue
        kind = event.get("kind")
        if kind == "question":
            questions[event["id"]] = None
        elif kind == "reported" and strings(event.get("answers", [])):
            for question in event.get("answers", []):
                questions.pop(question, None)
            report = event
            delivery = "unconfirmed"
        elif kind == "confirmed" and report and event.get("report_id") == report["id"]:
            delivery = "confirmed"
    action = "hold"
    if questions:
        action = "answer"
    elif update and (not report or update != report.get("update")):
        action = "update"
    return {"action": action, "questions": list(questions), "update": update, "delivery": delivery}


def observe_progress(events, recipient, sender=None):
    accepted = completed = False
    activity = "unknown"
    refs = []
    launches = set()
    samples = alerts = 0
    for event in events:
        kind = event.get("kind")
        if event.get("session") != recipient or not strings(event.get("evidence_refs"), nonempty=True):
            continue
        if kind == "sample":
            samples += 1
        elif kind == "alert":
            alerts += 1
        elif kind == "accepted":
            accepted = True
        elif kind in ("started", "start_failed", "queued", "waiting_tool", "generating",
                      "blocked", "completed"):
            if kind in ("started", "start_failed"):
                if not strings([event.get("launch_id")]):
                    continue
                launches.add(event["launch_id"])
            activity, refs = kind, event["evidence_refs"]
            completed = kind == "completed"
    update = digest_json([accepted, activity, refs]) if accepted or refs else None
    return {"accepted": accepted, "activity": activity, "evidence_refs": refs,
            "feedback": next_feedback(events, sender, update),
            "completed": completed, "samples": samples, "alerts": alerts, "launches": len(launches)}


def observe_message(record, repositories, *, progress=False):
    message = record["message"]
    unknown = {"submitted": False, "received": False, "execution": "unknown", "effect": "unknown"}
    if progress:
        unknown["progress"] = observe_progress([], None)
    assignment = message["assignment"]
    if progress and not strings([assignment.get(key) for key in (
            "repository", "candidate", "checkout", "attempt_id", "sender", "recipient", "message_id")]):
        return unknown
    candidate = repositories.get(assignment["repository"])
    if not candidate or (assignment["candidate"], assignment["checkout"]) != (
        candidate["commit"], candidate["checkout"]
    ):
        return unknown
    sender, recipient, message_id = (assignment[key] for key in ("sender", "recipient", "message_id"))
    if sender == recipient or not all(re.fullmatch(UUID, value) for value in (sender, recipient, message_id)):
        raise ValueError("invalid message identity")
    if not strings([assignment["attempt_id"]]):
        raise ValueError("invalid assignment attempt")
    expected = {
        **assignment, "run_id": record["run_id"], "task_id": record["task_id"],
        "contract": record["project"]["issue_body_sha256"],
    }
    events = {}
    conflicts = set()
    for event in message.get("events", []):
        identity = event.get("id")
        if not strings([identity]):
            if progress:
                continue
            raise ValueError("invalid event identity")
        if identity in events and events[identity] != event:
            conflicts.add(identity)
        events[identity] = event
    matching = [
        event for key, event in events.items() if key not in conflicts and event.get("identity") == expected
    ]
    submissions = [
        event for event in matching if event.get("kind") == "submitted" and event.get("session") == sender
    ]
    result = {
        **unknown,
        "submitted": bool(submissions),
    }
    reused = any(
        event.get("kind") == "submitted" and event.get("identity") != expected
        and isinstance(event.get("identity"), dict) and event["identity"].get("message_id") == message_id
        for event in message.get("events", [])
    )
    if progress:
        current = submissions[0] if len(submissions) == 1 else {}
        matching = progress_events(matching, sender, recipient, current, reused)
        result["progress"] = observe_progress(matching, recipient, sender)
    executions = [
        event for event in matching if event.get("kind") == "executed" and event.get("session") == recipient
        and strings(event.get("evidence_refs"), nonempty=True)
    ]
    if len(executions) == 1:
        result["execution"] = "reported"
    if len(submissions) != 1:
        return result
    submission = submissions[0]
    effect = message.get("effect")
    before = submission.get("effect_before")
    if (isinstance(effect, dict) and isinstance(before, dict)
            and before.get("path") == effect.get("path") and "sha256" in before
            and (before["sha256"] is None or isinstance(before["sha256"], str)
                 and re.fullmatch(DIGEST, before["sha256"]))
            and before["sha256"] != effect.get("sha256")):
        try:
            observed = file_digest(Path(candidate["checkout"]), effect["path"])
            if observed == effect["sha256"]:
                result["effect"] = "present"
        except (KeyError, OSError, TypeError, ValueError, RuntimeError):
            pass
    boundary = submission.get("destination_boundary")
    path = message.get("destination_transcript")
    if (not reused and isinstance(path, str) and isinstance(boundary, dict)
            and boundary.get("path") == path and type(boundary.get("offset")) is int
            and boundary["offset"] >= 0 and isinstance(boundary.get("sha256"), str)
            and re.fullmatch(DIGEST, boundary["sha256"])):
        log = Path(path)
        source = Path(__file__).resolve().parents[1] / "cc-dispatch/cc_dispatch.py"
        if source.is_file():
            dispatch = runpy.run_path(str(source))
            try:
                if (log.is_absolute() and log.name == f"{recipient}.jsonl"
                        and log.resolve() == log and log.is_file()):
                    transcript = dispatch["read_preflight_transcript"](
                        log, message_id, after=(boundary["offset"], boundary["sha256"]),
                    )
                    result["received"] = any(
                        Path(cwd) == Path(candidate["checkout"])
                        for cwd in transcript["received_directories"]
                    )
            except (dispatch["DispatchError"], OSError, RuntimeError, ValueError):
                pass
    return result


def select_scope(record):
    if not strings([record["run_id"]]) or not re.fullmatch(UUID, record["task_id"]):
        raise ValueError("invalid run or task identity")
    project = record["project"]
    issue = re.fullmatch(ISSUE, project["issue_url"])
    if (not issue or issue[1].lower() != project["repository"]
            or project["repository"] not in record["repositories"]
            or not re.fullmatch(DIGEST, project["issue_body_sha256"])):
        raise ValueError("invalid project identity")
    return {key: project[key] for key in ("repository", "issue_url", "issue_body_sha256")}


def repair_input(path, record, repositories):
    try:
        resumed = read_json(path)
        if resumed.get("status") not in ("ok", "incomplete", "history_not_loaded"):
            raise ValueError("project observations unavailable")
        project = record["project"]
        if (resumed["task"]["task_id"] != record["task_id"]
                or any(resumed["project"].get(key) != value for key, value in project.items())):
            return {"status": "pending", "reason": "resume_scope_mismatch"}
        current = repositories.get(project["repository"])
        if not current or not current["clean"] or resumed["candidate"] != {"commit": current["commit"], "clean": True}:
            return {"status": "pending", "reason": "resume_candidate_mismatch"}
        if "checkpoint" in resumed:
            checkpoint = resumed["checkpoint"]
            if checkpoint["run_id"] != record["run_id"] or checkpoint["branch"] != current["branch"]:
                return {"status": "pending", "reason": "resume_scope_mismatch"}
            action = checkpoint["next_step"]["action"]
            if resumed["status"] != "ok" or action not in ("inspect_failure", "review_evidence",
                                                           "verify_assertion", "verify_criteria"):
                return {"status": "pending", "reason": "reconcile_checkpoint"}
        failures = []
        for assertion in resumed["unresolved"]:
            if assertion["status"] != "fail":
                continue
            if not strings([assertion["assertion"]]) or not strings(assertion["evidence_refs"], nonempty=True):
                raise ValueError("invalid failed assertion")
            failures.append({key: assertion[key] for key in ("assertion", "evidence_refs")})
        return {"candidate": current["commit"], "failures": failures}
    except (OSError, ValueError, TypeError, AttributeError, KeyError):
        return {"status": "pending", "reason": "resume_observations_unavailable"}


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--record", type=Path, required=True)
    parser.add_argument("--resume", type=Path)
    parser.add_argument("--progress", action="store_true", help="reconcile ordered assignment events")
    args = parser.parse_args()
    try:
        record = read_json(args.record)
        record["project"] = select_scope(record)
        repositories = observe_repositories(record["repositories"])
        candidates = {
            name: {key: value[key] for key in ("commit", "checkout")} if value and value["clean"] else None
            for name, value in repositories.items()
        }
        result = assess(record, candidates)
        if "message" in record:
            result["message"] = observe_message(record, repositories, progress=args.progress)
        if args.resume:
            result["repair"] = repair_input(args.resume, record, repositories)
        if observe_repositories(record["repositories"]) != repositories:
            result = {"status": "pending", "reason": "checkout_changed_during_observation"}
    except (OSError, ValueError, TypeError, AttributeError, KeyError, RecursionError):
        result = {"status": "error", "reason": "invalid_or_unavailable_run_record"}
    print(json.dumps({"schema_version": 1, **result}, sort_keys=True))
    return 2 if result["status"] == "error" else 0


if __name__ == "__main__":
    raise SystemExit(main())
