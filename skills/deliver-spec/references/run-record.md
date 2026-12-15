# Delivery run record

Use the project Issue. Link this attempt entry from acceptance coverage and the checkpoint. Store raw receipts, responses and logs under the run ID in controlled project storage. Without tracker access or publication authority, retain a controlled draft and state its limits. No second ledger, tracked run file by default, implied publication, artifact commit or telemetry.

Only the parent writes. Initialize after confirmation. Before dispatch, open the attempt and request its ID, start/end evidence, effective model, outcome, finding/repair links and available usage in the existing handoff. Append results at handoff, batch acceptance and final or early stop. No extra agent, review or polling. On recovery reconcile open attempts against client evidence. Keep interrupted or unknown outcomes if completion is unclear. Append corrections and retests, preserving failures.

## Run context

- Run ID, confirmed execution start and stop, parent/spec revision, repositories and starting candidates.
- Client/version, Skill commit and dirty patch identity or installed digest. Give reasons for unknowns.
- Link the confirmed graph, batches, implement vs verify-existing children, concurrency and review policy. Record approved stages, models/efforts, round limits and escalation. Keep ordinary review unless staged review was approved.
- Link acceptance, integration guides, persistent evidence and checkpoint. Identify environments without credentials.
- For comparisons name both runs and differences in scope, risk, diff size, checks, environment and policy. Unrelated runs cannot establish savings.

## Attempts

One stable ID per implementation, repair, review, integration, check group or final acceptance attempt. Group tool calls. Link nested attempts to parents. Record observed model/effort as unknown if inherited and unverified. For workers include requested → effective feedback cadence and cadence reason (default, project record reference or failed `final-gate` escalation).

| Attempt / parent | Batch / Issues | Role / review stage / round | Client task ID and requested → effective model/effort | Start / end (ISO 8601 with timezone) | Candidate base → tip or complete patch | Outcome / reason | Evidence / usage reference |
| --- | --- | --- | --- | --- | --- | --- | --- |

- Before every executable check or client attempt bind commit, complete patch, relevant untracked and test/fixture digests, runtime/package identity and exact command/cwd here or in a linked manifest. Afterwards compare inputs, mark drift and append exit code, observation and log path/digest. Separate pre/post repair evidence. A later digest cannot identify earlier inputs. Leave gaps unknown. No evidence service, private ledgers or secrets.
- Record running, completed, failed, blocked, interrupted or unknown. Link verdict/results, including observed zero findings. Completed review alone cannot establish acceptance.
- Link each repair and re-review as a new attempt to its triggering findings. Explain escalations, retries and repeated checks. For reuse cite the original attempt and applicability instead of recording another execution.
- Use client/command timings. Label parent dispatch/receipt proxies. Leave unknown endpoints open. Include failed and stopped runs. Record observed wait intervals and causes (queue/capacity, approval, environment or blocker). Never infer precise timing or wait breakdowns from prose.

## Review findings

| Finding | Issue / location / root cause / severity | First stage, attempt, model and candidate | Disposition / evidence / decision owner | Repair candidate / verification attempt | Later confirmations / regressions |
| --- | --- | --- | --- | --- | --- |

Assign one stable ID per root cause. Link duplicates and sanitized reports. Classify each as confirmed defect, rejected with reason, duplicate, suggestion/out of scope or unresolved. Confirmation requires reproduction, failing assertion or concrete contract/call-path evidence. Worker agreement and edits alone prove nothing. Preserve disputes for the selected review policy. Verify repairs separately. Silence cannot establish zero defects.

## Usage and cost evidence

Link each client record by unique source ID and scope (attempt, task/session or run). Keep reported input, cached input and output tokens. Give provider cost and currency or label estimates with dated prices and calculation. Never substitute account totals, allocate shared totals without evidence or double count nested scopes.

Use `unknown — <reason>` for missing metrics. Report gaps without blocking delivery. Exclude prompts, conversations, hidden reasoning, secrets and raw API bodies. Use sanitized links. No client database copies or telemetry required.

## Summary at completion or stop

- Status, accepted candidate, evidence and blockers. Give elapsed time from confirmed start, batch boundaries and known waits. Separate summed attempts from elapsed time, especially for nested or parallel work.
- Count attempts by stage/model across implementation, repairs, reviews and tests. Include rounds, escalations and rerun reasons.
- By discovery stage/model give units and denominators for unique confirmed defects, rejections, duplicates, suggestions and unresolved reports. Leave unresolved reports unclassified as to correctness. Separate new findings from repeats. Check history for repair-introduced defects before calling a review miss. Recall requires a complete inventory.
- Give observed tokens/cost by scope and identify missing attempts. Separate estimates. Limit totals and comparisons to measured coverage.
- Append later escaped bug/lesson links with affected candidates when known. Preserve original acceptance. No background monitoring.
- Count externally prepared prompt pastes, repeated context explanations, requests for missing context, reminders and repeat requests for self-test reports. Separate product and permission decisions from avoidable context gathering. State observation window, unit (message or distinct request), timeouts and repeats. For observed handoffs record executor completion, parent receipt and next action. Report completion-to-action delay and coverage under the timing rules above. Link report and access status. Unseen preparation and missing history stay unknown. Synthetic runs cannot prove reduced effort.

Recover only evidenced facts from older runs.
