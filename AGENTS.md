# AGENTS.md

This repository maintains personal development environments. The primary entry point is `tools/environment/bootstrap.sh`.

## Collaboration Rules

- Keep top-level organization by artifact type, not by life domain.
- Put agent skills and reusable instruction packs under `skills/`.
- Put MCP servers, plugins, CLIs, browser tools, and integrations under `tools/`.
- Put repeatable usage patterns and multi-step processes under `workflows/`.
- Track active work in the issue tracker; `todo/` contains historical evaluation notes.
- Record repository governance and structure decisions under `decisions/`.
- Use `Domain:` metadata for fields like `coding`, `investing`, `research`, `learning`, and `ops`.
- Prefer one entry per file plus a directory `README.md` index.
- Do not create new top-level directories without adding or updating an ADR.
- Keep entries concise and practical: when to use, setup notes, evaluation status, and personal observations.
- Treat engineering skills as lightweight and opt-in; do not impose a heavyweight process framework by default.
- Before proposing changes, gather bounded evidence of relevant implementation, tests, call paths, and base behavior. Do not assume a reusable pattern is absent.
- Let the selected client own planning, subagents, tool use, review, and rework; environment tooling configures capabilities without reproducing the client agent loop.

## Confidentiality boundary

This repository is personal and public-facing. Nothing produced here may disclose the owner's employer, work projects, or work materials.

- Never write employer-identifying details into this repository: internal project, service, repository, or system names; internal hostnames, URLs, doc links, or ticket IDs; customer, business, or production data; internal credentials, tokens, or account identifiers; colleague names or contact details.
- Work repositories, work machines, and work chat/document sources are not inputs for this repository. Do not copy their code, docs, configs, logs, or data here, and do not paste them into commits, issues, PRs, or artifacts derived from this repository.
- Generalize instead of importing: a transferable lesson may be described by its mechanism (what failed, why, how it was verified) with all project identifiers, exact hostnames, and business specifics removed. If a lesson cannot be de-identified, keep it in the owning work environment rather than here.
- When working in this repository, do not surface work context in replies, file contents, commit messages, or examples. Use neutral placeholders (`example-service`, `service-a`, `<internal-host>`) instead of real names.
- Before confirming a squash merge, review the final commit title and body. Remove any `Co-authored-by` trailer containing a work email or other employer-identifying information. With `gh pr merge --squash`, pass the reviewed title with `--subject` and any reviewed body with `--body-file`.
- This boundary overrides convenience: if a task cannot be completed without work material, stop and keep the work-side part in the work environment.

## Reusable knowledge boundary

- Keep Skills, templates, and tools reusable across repositories. Discover target-specific facts from that repository's rules, code, documentation, and configured tools; do not bake them into AIWB instructions.
- Keep business architecture, deployment commands, test accounts, incident details, lesson records, and handoff artifacts with the owning project or its approved artifact location. AIWB may define their format and lifecycle, not maintain a second copy of their contents.
- Promote a project lesson into a generic Skill rule only when its transferable mechanism is supported by evidence. Remove project identifiers, retain applicability limits, and avoid turning one incident into an unconditional global requirement.
- Personal machine profiles remain part of AIWB's environment-maintenance purpose; project-specific service deployments and credentials do not belong in those profiles.

## Environment changes

- Default to read-only planning. Keep plan, apply, and check on the same component logic.
- Prove ownership before overwriting or removing managed files; preserve user edits and unrelated configuration. Explicit force must still retain a recoverable backup.
- Keep restore guarded and configuration-block aware. Do not promise package downgrade or restoration of external installer side effects.
- Register installation channels only after verification; missing channels must remain visible failures.
- Preserve one source of truth for Skills and external rules. Client discovery failures must fail checks, never pass as an empty inventory.
- For Skill adoption or installation advice, follow `skills/README.md#installation-policy`: fixed source versions and project-owned activation, with no required external manager. Legacy Profile targets are not the recommended activation scope; preserve existing installs unless migration is authorized.
- Validate changes with `python3 tools/environment/tests/regression.py`. Keep tests isolated from real machine configuration.
- Report maintenance, fresh installation, and inaccessible-machine coverage separately.

## Agent skills

### Issue tracker

Issues live in GitHub repository `blackfaced/ai-workbench`; external pull requests are not a triage surface. See `docs/agents/issue-tracker.md`.

When resuming an in-flight single issue or rechecking a revised target, start from the original issue and follow [the single-issue handoff](workflows/single-issue-trial.md#接手进行中的单票).

### Triage labels

Use the five configured canonical triage labels. See `docs/agents/triage-labels.md`.

### Domain docs

Use root `GLOSSARY.md` for environment terminology and `decisions/` for scope decisions. See `docs/agents/domain.md`.
