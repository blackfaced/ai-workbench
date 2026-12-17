---
name: deliver-spec
description: 交付或续接需要拆解依赖、协调实施与评审、整体验收的规格或关联 Issue 集。单点修复、只读问答和只写方案走项目轻量流程。自动选用仅启动只读核查与计划。
author: blackfaced
---

Own complex delivery end to end. Never launch `implement-spec`, `implement-batch` or a second implementation workflow. Keep upstream `implement` for explicit standalone use with commit authority.

For a question, small fix or draft, use the project directly and stop at the requested result. A draft grants no publication. Use `to-spec` or `to-tickets` only for requested publication with authority for the actual destination and effects, including labels when applicable. Publishing grants no implementation, dispatch or commit rights.

**First-turn hard gate:** Require explicit user confirmation of the concrete execution plan. Without it, inspect read-only, present the [execution plan](#confirm-the-execution-plan), ask for confirmation, and **end the turn** (zero edits, checks, or dispatches). A delivery request, skill invocation, or small edit is not confirmation. On resumption, reuse confirmation for unchanged remaining steps.

**Roles:** Parent coordinates and accepts; workers own one child Issue/worktree each; one integrator per batch reviews and integrates serially on one spec integration branch. Explicit Issue lists or an approved spec without a parent Issue are valid. Native client capabilities + Git only — never a scheduler, lock service, second tracker, or retired orchestrator.

Before searching, bind each selected worktree separately against Git root, origin and branch. Resolve broad or conflicting roots first. Use only an applicable index for that tree, then literal paths within it. Never follow links, nested checkouts or an ambient cwd. With AIWB source and a verified GitHub checkout, run:

```sh
python3 -B "$AIWB_ROOT/tools/delivery-check/scoped_search.py" --repository "$repository" --root "$verified_root" --path "$relative_path" -- "$literal"
```

Keep one native job handle. Prefer completion events to repeated status reads. Inspect the exit status and summary first, then read only the relevant failure details. Preserve timeout, lost-receipt and new-failure handling. Answer each new question first when responsive. Proactively report changed evidence, blockers and next steps over the permitted route. Combine repeated updates. Verify receipt, pickup, progress and completion separately for the current recipient and attempt.

## 1. Read-only preflight inspection

Start from goal + spec/Issue ref. Gather prerequisites, prior evidence, checkpoints, and relevant project lessons yourself (keep lessons in their owning repo; they inform, never override the spec). Group missing decisions or inaccessible facts into one owner request.

1. **Scope & graph:** Map every parent criterion to children or system verification (`to-tickets` if selected). Build a real-ID graph surfacing cycles, blockers, ambiguity, and gaps. Classify children: `implement`, `verify-existing`, or `blocked` (closed status, PR links, or agent claims are leads, not proof).
2. **Existing code:** Locate prior work by commit/patch vs baseline (included, other branch, partial). Verify instead of rewriting; other-branch code needs authorized integration + verification first.
3. **Tracer bullet:** For unresolved cross-layer/external assumptions, run the smallest real E2E slice first; gate dependents on its verified integration + parent acceptance. Mocks/probes give early feedback only; unavailable env/authority leaves dependents blocked.
4. **Backward compatibility:** Outranks maintainability, deduplication, and cleanliness unless a migration/breaking change is explicitly approved. Map real callers/entrypoints, record old observable behavior, prefer additive paths, and plan production-entrypoint regression per [references/spec-acceptance.md#backward-compatibility-coverage](references/spec-acceptance.md#backward-compatibility-coverage). Helper tests, source review, or "internal" claims never prove compatibility; unverifiable impact stays blocked unless owner approves a named gap + migration/rollback plan.
5. **Env & guides:** Run bounded read-only probes within authority; report `present`/`missing`/`unverified` separately (configured key/endpoint ≠ auth/connectivity). Never expose secrets (pass var names/credential providers). Find each repo's integration guide; plan updates via `setup-aiwb` (`skills/setup-aiwb/SKILL.md`) or report absence before dependent acceptance. Defer deploys, write probes, and billable calls to the plan.
6. **Harness & optional modes:** Verify concurrency, isolation, and exact model/effort IDs (mark unknown/inherited defaults `unverified`; never silently substitute). Load only when selected: Botmux [references/botmux.md](references/botmux.md) (roles read [completion-report contract](references/botmux.md#completion-report-contract) + dispatch root; decisions per [owner decisions](references/botmux.md#owner-decisions-and-notifications)), repo threads [references/threads.md](references/threads.md), staged review [references/staged-review.md](references/staged-review.md).
7. **Blockers:** Record missing facts, checked sources, and resume conditions; stop polling once exhausted; continue independent approved work.

## 2. Confirm the execution plan {#confirm-the-execution-plan}

Propose the smallest independently usable change. State what the user can do, what proves it and what can wait. Confirm any reduction to agreed scope before implementation. Default to one active implementation at a time. Keep required independent review, approvals and final checks. Stop when the agreed outcome is verified.

Reuse the confirmed goal, test boundary and other unchanged decisions for this repository and task. Present only outstanding decisions in a compact plan and **wait for confirmation** (no response ≠ approval):
- **Scope & Git:** Parent boundary, child classifications, Mermaid/edge-list graph, batches (incl. tracer bullet), blockers, overlap risks, base commit, integration branch, persistent worktree/evidence/checkpoint paths, starting patch.
- **Models & capacity:** Worker, integrator, and low-cost final executor models/efforts (explicit/`unverified`; never guess pricing/availability); max workers (reserving integrator/review capacity).
- **Verification & compat:** Checks, seams, guides, acceptance doc, [backward-compatibility coverage](references/spec-acceptance.md#backward-compatibility-coverage), [self-test report](references/spec-acceptance.md#self-test-report-and-delivery) location/readers/access, run-record path, review policy, per-role [feedback cadence](#development-feedback-loops) + evidence (or default).
- **Readiness & authority:** Env readiness (no secrets); for apps, first E2E slice, browser/API or human check, dev-service owner; explicit authority (commits/integration, merge, push, Issue updates/closure, deploy/data/API/cleanup), separating prior vs new grants.

Reconfirm only affected decisions on scope, dependency, model, permission or verification changes. Continue unaffected work. For versioned plans, AIWB's `tools/delivery-check/delivery_check.py` provides `pending_decisions`. Recheck current authority for each effect. Reuse valid grants without asking twice. Lead with a recommendation, outcome, cost/risk and diff, then alternatives. Record decisions against the plan revision and report milestones, blockers, failures or delivery.

## 3. Acceptance design & run record

After confirmation, before dispatch:
1. **Guides & test design:** Update guides via `setup-aiwb`; apply [test-design](../test-design/SKILL.md) (if missing, block dependent work and report — never skip). Reuse valid coverage in the acceptance record or use [references/spec-acceptance.md](references/spec-acceptance.md) (single result source; parent retains expected outcomes, authority, roles, and final acceptance). Apply [behavior-sequence coverage](references/spec-acceptance.md#behavior-sequence-coverage) and relevant `reflect-bug` lessons.
2. **Contract probe & identity contract:** Before dependent dispatch on cross-system changes, run the smallest authorized probe (IDs, auth role, entrypoint, response shape, pagination). For identity/auth/ownership changes, trace credential source → authoritative consumer → effective principal, resource owner, and permission/persistence effects via independent consumer code or runtime evidence (never same-source mocks/field names). Keep only the reusable verification method in the guide; record run result and evidence links in the attempt comment on the corresponding Issue (no per-run files or `docs/testing/runs/` default paths).
3. **Status & run record:** New cases start `NOT_RUN` (design readiness ≠ PASS); preserve revisions/statuses/failure history; track validity per [self-test-report](../self-test-report/SKILL.md); never weaken an oracle. Initialize [references/run-record.md](references/run-record.md) (parent sole writer; log starts before dispatch, append at boundaries, preserve failures/unknowns). **At completion or early stop**, return a direct link to the published attempt comment (timing, usage, findings); if tracker access/write authority is missing, retain a controlled draft and report publication as pending.

## 4. Batch execution & role handoffs

- **Worktrees & checkpoints:** Dispatch prerequisite-accepted children on the integration branch with fresh workers/worktrees per batch from the accepted commit. Verify cwd; never silently stash/commit user changes. Keep worktrees, patches, checkpoints, and evidence in persistent project paths (temp dirs for scratch only). Update checkpoints before dispatch/handoff/interruption; save unfinished work via authorized commits or recoverable patches (no credentials). Verify artifacts and Git state on recovery; missing artifacts invalidate claims — never reconstruct PASS from chat.
- **Verify-existing:** Assign directly to integrator; extract/review other-branch code, apply within authority, verify on tip; bounded repair only on gaps; inability to verify = `BLOCKED`/unverified.
- **Workers:** Run targeted checks; bug fixes prove regression first; behavior changes retain/add characterization checks and **must not delete or weaken old-behavior assertions**. Follow `tdd` if selected, else repo method; never invoke upstream `implement`. Return candidate ID/diff (incl. untracked), commands/results, and compat impact labeled **developer self-test** (never independent QA). For apps, verify the smallest E2E slice via the guide with browser/API or human check (Ready log / reachable page / test name ≠ PASS; mock ≠ real; pending human feedback = `NOT_RUN`).

### Prepare role handoffs {#prepare-role-handoffs}

Keep one named Case from `test-design` through worker checks (including optional `tdd`) to `self-test-report`. Reference its original evidence and give each execution its own Attempt. Design and reporting neither run checks nor establish independent QA.

Review one target against the full base SHA on both **Standards** (project rules) and **Spec** (acceptance criteria). For a working tree inspect committed, staged, unstaged and new files, even with an empty HEAD diff. Never commit just to prepare review. With a trusted AIWB checkout use:

```sh
python3 -B "$AIWB_ROOT/tools/delivery-check/review_candidate.py" --repository "$repo" --root "$checkout" --base "$base" --mode worktree
```

For a clean branch use `--mode branch`, for a fixed commit use `--mode fixed --commit "$sha"`. Supply actual patches and new file contents for both axes. Repeat with `--expect "$digest"` at handoff. Without the helper bind and compare equivalent patches and file digests. Empty or incomplete evidence cannot clear review. On drift repeat affected checks and review.

Reference checkpoint fields (no spec/chat copy): run/attempt, Issue/spec revision, role, invariants, scope, prerequisites, base/candidate/patch, worktree, ownership, model, repo rules, entrypoints/seams, unresolved facts + resume conditions, checks, evidence boundary, return route, authority, stop conditions.

**Mandatory review gate:** Give reviewers candidate artifacts + criteria (not worker chat). Every review handoff (ordinary and staged) must evaluate identity/auth/ownership impact under the contract-probe rule without prompting. Integrator rejects review completion lacking an explicit outcome: `verified with authoritative evidence`, `defect found`, `evidence missing (not passed)`, or `not applicable with a reason`. Specialist reviews never establish overall completion.

## 5. Serial integration & batch verification

- **Sole writer & review:** Integrator alone writes to the integration worktree and reviews the complete candidate against base and tip. Apply both axes above and any additional repo criteria. Use [staged review](references/staged-review.md) only if selected. Self-review ≠ independent acceptance.
- **Serial merge & checks:** Merge serially; return semantic conflicts/repairs to owning worker (reconcile to tip without rewriting others' branches); repeated failures without new evidence trigger diagnosis/replanning. Run batch-end checks + mandatory per-change gates; review test/gate edits (weaker check ≠ fix). Evidence requires commit/patch, command, exit status, scope/counts, env, and sanitized output; reuse only when code/config/deps/expectations/env are unchanged (cite origin/applicability). Parent inspects evidence and accepts the batch before next dispatch.

## 6. Development feedback loops {#development-feedback-loops}

Inside the client's native loop (no extra bots, scheduler, lock service, second tracker, or retired orchestrator):
- **Inner loop:** Worker demos a slice → **independent QA** checks candidate/callers/assertions against spec, runs the identity/contract check, verifies behavior evidence, and returns a verdict. **QA never repairs code, rewrites expectations, or weakens gates.** Parent routes defects to worker within repair budget; disputed findings keep evidence + owner; QA exit = verdict, not PASS.
- **Feedback path:** Before dependent expansion, expose a usable feedback path sized to the change's actual surface (HTTP/API + browser for frontends; CLI/library/doc-build/config-apply for non-HTTP) passing a baseline assertion per `setup-aiwb`. Never add HTTP/deploy/browser checks where absent — record narrowed path or `N/A` + reason under the applicability gate (no universal heavyweight process). Missing env/authority blocks only dependent work; failed/unverified slices block dependent expansion.
- **Outer loop:** After inner batches pass on tip, verify operating conditions on the identified candidate (startup/deploy, readiness/access, logs, recovery/cleanup) via existing commands and authorized targets (no prod deploy); route findings to setup, worker/QA, or diagnosis/parent.
- **WIP preview:** Authorized preview labeled `WIP` with candidate ID, known failures, unverified boundaries; feedback ≠ acceptance, never waives gates.
- **Feedback cadence:** Plan per-role `continuous` (QA/slice; default) or `final-gate` (QA/Issue). Change only after confirmation citing the project's own run records (not model branding/external benchmarks). Cadence never removes independent QA, batch checks, or final acceptance. On `final-gate` failure, escalate worker to `continuous` or a stronger confirmed model within repair budget and record it.

**Hard boundary:** Acceptance requires candidate-bound independent QA, required checks, and acceptance evidence; unrun checks, test names, and Ready logs ≠ PASS. Install/distribution/doc walkthroughs do not prove runtime behaviors.

## 7. Final acceptance & spec closeout

1. **Independent executor:** Dispatch a fresh acceptance-execution agent on the confirmed low-cost model (never silently substitute or treat same-context as independent). Verify the environment serves the final candidate.
2. **Execute & record:** Run cases sequentially (`PASS`/`FAIL`/`BLOCKED`/`NOT_RUN`) with observations, commands, candidate/env ID, timestamps, and sanitized evidence (reuse valid batch evidence only with origin/applicability). Missing evidence or unverified deployment cannot become `PASS`. Executor updates results only (never code, expectations, or gates) and stops affected cases on ambiguous oracles, side effects, or missing prerequisites. Persist sanitized evidence in project storage; no repo report file by default.
3. **Repairs & closeout:** Parent routes failures to workers, re-integrates, reruns affected cases, and retains failure history (required env blockers leave acceptance incomplete). Parent verifies every spec criterion (incl. cross-Issue gaps) and final-candidate evidence for all `PASS` rows (all children closed/passing ≠ parent acceptance). Return case counts, child outcomes, tested IDs, published attempt comment URL (or controlled draft with publication pending), unresolved items, remaining publication steps, and [self-test report entry and access status](references/spec-acceptance.md#self-test-report-and-delivery) (follow [writing-docs](../writing-docs/SKILL.md)). Distinguish integration branch, merged target, pushed changes, and closed Issues; keep worktrees until retained and cleanup authorized. Missing required evidence or agreed acceptance entry (project Issue suffices) leaves acceptance/delivery incomplete.

## 8. Optional retrospective

After troubled runs (repeated rework, hard discovery, missed checks, inaccessible tool info), briefly suggest [retro](https://www.aihero.dev/skills-retro) (skip on smooth runs; never auto-invoke/install/gate). Cite session evidence; prefer existing check/pointer → deterministic check → scoped reviewer guidance; keep proposals in owning repo. Use `reflect-bug` / `review-lessons` for escaped bugs and lessons.
