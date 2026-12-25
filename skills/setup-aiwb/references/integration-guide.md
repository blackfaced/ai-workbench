# Repository integration testing — outline

Adapt this outline to the existing repository guide. Keep reusable prerequisites, commands, environment boundaries and cleanup procedures in the guide; link the Issue for changing run/candidate identities and results rather than accumulating per-run reports here. Remove inapplicable sections; unresolved values are UNVERIFIED, not executable defaults.

## Scope and sources

- Repository/service boundary; links to related repository guides.
- Maintained scripts, package scripts, CI, chart/values sources; exact working directories.
- Last verified source commit/date; draft versus verified setup paths.

## Environment

- Required tools/versions and service dependencies.
- Required variable names and authorized credential retrieval methods (never values).
- Test account/data source; isolated databases, bucket prefixes, queues, and API targets.
- Target context/namespace/release or local ports; allowed effects and remaining shared resources.

## Prepare and identify the candidate

- Build/start or image-build/deploy command, with parameter meanings and source links.
- Candidate commit, image digest where applicable, deployed service/version check.
- Readiness/health command, bounded wait, and access/port-forward method.
- Missing setup or unverifiable identity and its impact on acceptance.
- For a retained development service: owner, worktree/commit or patch identity, process/session, URL/port, authorized access method, update/reload procedure and review window. Link the existing run record for changing values rather than duplicating them.

## Execute and collect evidence

- Existing integration-test commands or browser/API entry points; required real versus simulated dependencies.
- Observable success/failure criteria, expected exit codes, relevant logs/artifacts.
- Link the project's error/observability conventions: applicable precise-code and unknown-error checks, correlation and retry/counting assertions, telemetry-failure isolation and user-message checks. Identify the actual log/metric/trace query entry; distinguish local emission, collection/query and dashboard/alert evidence, including known access or delivery gaps.
- For opted-in projects, identify the ordinary test command that invokes scoped validation, matching evidence, minimum external samples and consumer assertions. Describe how to recover the task and check uncertain effects.
- Timeout/stop conditions; authorized real API or billable operations.
- First usable slice and browser actions/assertions; when human verification is selected, the user-facing URL, steps, expected behavior and feedback evidence. Distinguish environment readiness, simulated dependencies and real behavior verification.

## Clean up and recover

- Run-owned process/resource/data identifiers; cleanup commands and ownership checks.
- Resources intentionally retained and recovery steps after partial failure.

## Verification record

For scoped validation, deliver one task summary by client and service. Separate reused, simulated, real and unverified results. Compare passed items with sent requests and retries, consumer assertions, confirmed usage, outstanding bounds and cleanup gaps. Preserve configured units and omit exact balances while settlement is uncertain. Keep private grants and raw receipts out of the record.

Append this record in the Issue comments, linked to stable case/attempt IDs; preserve prior outcomes and controlled evidence references.

| Date | Source/candidate | Environment | Operation | Result | Evidence / unresolved issue |
| --- | --- | --- | --- | --- | --- |
