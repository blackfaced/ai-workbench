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

## Review the selected candidate

Choose a trusted checkout and a full baseline commit. The manifest binds both the requested `base` and its unique `merge_base` with the target, as in a three-dot diff. Resolve unavailable or ambiguous history before review. `status=empty` has no change to review. Neither `empty` nor `observed` is a review verdict. Keep this local manifest with the existing review handoff. It lists paths and hashes, so give the reviewer access to the actual checkout or matching patch as well.

```sh
python3 -B tools/delivery-check/review_candidate.py --repository example/service-a \
  --root "$checkout" --base "$base_sha" --mode worktree
```

- `branch` compares the baseline to a clean, attached HEAD. Use `fixed --commit "$commit_sha"` for an immutable commit even when the checkout has moved.
- `worktree` binds the committed change, staged patch, unstaged patch and nonignored untracked files (including link targets as link text). Inspect every layer. Use an isolated checkout. Ignored inputs and nested repositories require separate evidence.
- Rerun with the same arguments and `--expect "$digest"` after review and before reusing the verdict. A changed candidate or unavailable input exits 2. Resolve the gap and repeat affected checks. A successful manifest comparison only establishes identity.

## Recheck a read handoff

Compare the project’s current plan with the confirmed record before repeating questions. In `delivery_check.py`, `pending_decisions(current=plan, confirmed=previous)` takes two mappings with `repository`, `task_id` and `decisions`. Use stable nonempty strings for decision names and values, including `goal` and `tests`. Version each affected decision when its prerequisites change. The function lists added, changed and removed names. A missing or unrelated confirmation leaves all current decisions open. An incomplete current plan raises `ValueError`. An empty list carries no authority.

For a positive read after a failed default lookup, a project adapter can import `read_handoff` from `delivery_check.py`. Supply the independently selected current scope and confirmed plan scope, each containing exactly `task_id`, `repository`, `target` and `contract` (the approved plan revision covering all conditions). A change requires reconfirmation. Reuse of the plan grants no access.

```python
decision = read_handoff(current=scope, confirmed=plan_scope, grant=live_grant, lookup=lookup)
```

Use a separately verified current read grant with `scope`, `access="read"`, `role` and a non-secret `reference`. Pass `None` for missing authority, a pause, fixed identity or an expected denial. This skips even the registry lookup. For eligible reads the caller's trusted `lookup(target)` returns the registered pair `[role, reference]`. Only `matched` returns that exact pair. On other outcomes verify the indicated gap and continue unaffected checks. The client retains control of the actual read and repeats the original assertion and compatibility checks.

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

For a required independent QA check, add `"independent_qa": {"author":"builder","designer":"planner","executor":"tester","expected":"ok"}` to its definition **before** obtaining the snapshot. Bind canonical principal IDs from verified assignments, with a different executor from both author and designer. Include the observed `executor`, `transport_status` and `observation` in the result alongside the existing fields. Only completed transport with the assigned executor, matching observation and valid result evidence can satisfy this check. Unverified identities must be omitted. The checker cannot authenticate identities or evidence supplied by the caller. Existing checks without this declaration retain their previous meaning and cannot establish independent QA.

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

### Retry after a dependency failure

Keep results in execution order, including the initial failure. Repeating an identical receipt preserves its first position. Conflicting reuse of an attempt ID is invalid. A downstream pass must follow the latest distinct passing attempts of all its prerequisites, even on an unchanged snapshot. A later prerequisite attempt leaves the old dependent pass pending with `dependency_retested`. Recheck those dependents in order and run final integration last. Unrelated valid evidence remains usable.

For example, if a consumer fails transiently and passes on retry with the same inputs, retain the producer's pass. An integration receipt from before the retry cannot certify the recovery. If the producer itself needs a new attempt, recheck its affected consumers first.

A checkout with assume-unchanged or skip-worktree entries cannot prove clean working files. The checker leaves dependent checks pending and preserves the index. Use a verified complete checkout when needed. Fixed-commit review can still inspect immutable Git objects.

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

For an [explicit binding](../../skills/memorynexus-task-entry/references/resume.md#用显式绑定继续项目任务),
use the same current run export for `--checkpoint` and `--record`. Keep the
full resume output private. The checker verifies the checkpoint run and
branch again. Resolve incomplete context, missing write information or uncertain
effects before passing on a repair. Inspect `repair` independently of the check
summary. Neither result authorizes a retry or confirms delivery.
