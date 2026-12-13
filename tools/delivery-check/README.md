# Local cross-repository checks

Domain: coding

Use this optional checker when a project's existing delivery run records identify
the Git checkouts, consumed artifacts and independent checks. The checker reads
explicit local inputs and prints JSON. The client runs tests and owns approval,
cancellation, replay decisions and final acceptance.

```sh
python3 -B tools/delivery-check/delivery_check.py --record /absolute/run-record-export.json \
  --resume /absolute/resume-result.json
python3 -B tools/delivery-check/test_delivery_check.py -v
```

The second command creates two temporary Git repositories and an isolated HOME.
It exercises a producer field rename, the resulting consumer failure, repair and
final integration. It also exercises unavailable evidence, destination receipt
filtering, a successful write with a lost response, and the temporary resume
handoff. The fixture uses local commands and synthetic events.

## Reconcile check evidence

Export the relevant observations from the project's
[existing run record](../../skills/deliver-spec/references/run-record.md). The
schema-1 input has these fields.

| Field | Source |
| --- | --- |
| `schema_version` | `1`. |
| `run_id`, `task_id` | Current run identifier and stable task UUID. |
| `project` | `repository` in lowercase `owner/name` form, `issue_url` of the current GitHub Issue, and `issue_body_sha256` of its observed body. |
| `repositories` | GitHub repository IDs mapped to absolute checkout roots. The checker verifies each checkout's local `origin`, current commit and clean status. |
| `checks` | Required check IDs mapped to definitions. Include `repository`, checkout-relative `test`, checkout-relative `fixtures`, exact `command` argv, `runtime` identity, `requires` check IDs, and `consumes` artifact edges. An edge contains the producer `repository`, its checkout-relative `export` path and the consumer's checkout-relative `input` path. Provide empty arrays for observed empty dependency and fixture sets. Set `final: true` on required integration checks. Nonfinal checks with a known complete input closure may provide `input_closure`. |
| `results` | Independently observed rows in run-record order, with `check`, unique `attempt_id`, `snapshot`, `status` (`pass` or `fail`), nonempty `evidence_refs`, and an `assertion` for a failure. Keep prior attempts in the existing record. |

Read the check's `snapshot` from the checker before running the declared command
in its checkout. Recheck the snapshot before recording the result. Use the hash
only if both observations match and the project has verified the evidence source.
Use the observed execution log, exit result and runtime from that attempt. The
checker binds the exact commit and checkout, declared command and runtime, test
and fixture bytes, and both sides of each consumed artifact by default.

A nonfinal check that reads a complete known set of checkout files can use
`"input_closure": {"complete": true, "paths": ["relative/additional-input"]}`.
The project verifies that the test, fixtures, listed paths and consumed artifacts
cover everything the command reads from its checkouts. These files must be regular
tracked files, and the checker compares their identity, mode and observed bytes.
Use an empty `paths` array when the test, fixtures and consumed artifacts already
cover the set. This lets evidence survive unrelated commits. Keep the full commit
binding when the project's inputs are uncertain. Missing inputs, unknown
dependencies or unexecuted required checks stay pending.

The output records evidence that still applies by `attempt_id` and gives the
current `rerun` set. Each final check requires the nonfinal checks, plus any
explicit prerequisites, and its snapshot includes every declared repository's
current clean candidate. A final check must be declared before the result can be
`checks_passed`. If the declared dependencies cannot establish applicability,
use the project's complete acceptance path. Exit zero means the query returned
a status, which can be pending. Invalid record input returns exit two.

## Inspect uncertain delivery

Populate the optional `message` object from the
[bound native assignment](../../skills/deliver-spec/references/threads.md#discover-and-bind)
in the existing checkpoint. The object has these fields.

- `assignment` with `attempt_id`, `repository`, `checkout` (canonical absolute
  root), `candidate` (current commit) and full UUIDs for `sender`, `recipient`
  and `message_id`.
- `events` from the observed native source. Each event has `id`, `kind`
  (`submitted` or `executed`), originating `session`, and `identity` containing
  the exact assignment plus `run_id`, `task_id` and `contract` (the Issue body
  SHA-256). Execution requires `evidence_refs`. Keep previous submission events
  so reused native message IDs remain detectable.
- `destination_transcript` for a Claude Code receipt, supplied as the absolute
  canonical path to the independently selected recipient's `<UUID>.jsonl`.
  Before dispatch, observe the transcript at a complete record boundary.
  Attach `destination_boundary` with `path`, prefix byte length `offset` and
  prefix `sha256` to that assignment's submission event. A receipt must be after
  the verified boundary and carry the assignment's cwd in the receipt record.
  A missing boundary, ambiguous reused UUID or missing receipt cwd leaves
  `received: false` (no verified current receipt).
- `effect` for a file result, with the checkout-relative `path` and the expected
  SHA-256 recorded for this operation and candidate before dispatch. On its
  submission event, include `effect_before` with the same `path` and observed
  pre-dispatch `sha256` (JSON null if the file was absent).

Read `submitted`, `received`, `execution` and independent checks separately.
While the checkout and HEAD still match the assignment, destination readback
accepts a dirty checkout. A file matching the expected digest and differing from
the recorded pre-dispatch state gives `present`. Use that result to skip replay.
After HEAD moves, or if the effect's association is unavailable or ambiguous,
the result stays `unknown`. Consult the project's authoritative readback before
considering replay. Independent checks still require a clean candidate.

Pass `--resume` with an export from
[task resume](../../skills/memorynexus-task-entry/references/resume.md#使用恢复结果).
For the matching task, Issue contract and live commit, the `repair` payload
contains the candidate, failed assertions and their evidence references. A
mismatch stays pending. Approval and cancellation use the live client.
