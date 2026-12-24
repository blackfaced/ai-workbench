---
name: setup-aiwb
description: 基于 setup-matt-pocock-skills 建立的 tracker、triage 与 Domain Docs 基线，按项目配置和验证客户端上下文、私有规则及 worktree/Botmux 启动入口，分析并固化错误处理与可观测性约定，维护集成测试手册；项目接入、单独启停项目知识、约定维护或 deliver-spec 缺少测试方法时使用。
---

Set up or maintain the target project's agent context and reusable integration-test guide. Use the project's actual rules, tools and entry points; keep per-run results in its existing Issue. This is a Skill, not the retired `aiwb setup` CLI; the selected client continues to own planning and execution.

## Establish the engineering baseline

For project onboarding or full project setup, resolve, validate and read the passive upstream dependency through [Matt project baseline](references/matt-project-baseline.md) first. Use the project's package when present. Only an absent project entry permits the pinned global package. Do not invoke it by Skill name. Read `SKILL.md` and its relative resources from the verifier's `resolved_package` after a PASS. Let that package explore, confirm and update the project's tracker, applicable triage labels, Domain Docs and instruction pointers.

Reuse existing outputs when they match the current project and its tracker and domain choices. On verification failure, report the selected path and error and stop baseline-dependent work. Continue only independent requests such as a guide-only update. Preserve the installation owner's control over updates.

After the baseline is established, read [project context setup](references/project-context.md) and extend those project-owned facts with AIWB's client loading, private context, worktree/Botmux, error/observability and integration-test guidance. Preserve the upstream ownership boundary and link to its outputs instead of copying them.

## Choose the requested setup

- For optional project knowledge, including knowledge-only setup, source changes or recovery, follow [knowledge binding](references/project-context.md#optional-project-knowledge). Offer it during full setup and proceed only on opt-in. Independent knowledge work needs no baseline installation.
- For project onboarding, private project rules, client loading, or worktree/Botmux context, read [project context setup](references/project-context.md). Establish the project boundary before configuring its workflow.
- For a reusable integration-test guide, including `deliver-spec` requests for missing test methods, read [integration setup](references/integration-setup.md) and use [the guide outline](references/integration-guide.md). Keep reusable instructions in the repository guide and execution results in the existing Issue. This remains independently usable; a guide-only request does not require changing client configuration.
- For optional real-call authorization during onboarding or an independent policy check, use [execution policy](references/integration-setup.md#optional-execution-policy). Leave local tests and mocks on their existing permissions.
- For project error handling and observability conventions, read [error and observability setup](references/error-observability.md). Inspect current call paths and relevant recent fixes before recording project-owned reuse points and verification methods. Include this analysis in project onboarding/maintenance when runtime behavior is in scope; a configuration-only repair can reuse valid evidence or state why it is unaffected.
- For full project setup, cover the applicable context, engineering conventions and integration guide. Reuse maintained project documents and link them from the effective context rather than copying their contents.

## Ownership and completion

Discover the repository's actual tracker, commit conventions, required skills, testing and deployment sources. Personal and team repositories can use different conventions; a machine-wide work policy is not evidence that a project requires a particular tracker or work-item ID. Resolve conflicts with the project's owner and applicable rules. Never invent a missing ID or silently relax a team requirement.

Show a bounded plan with target files, owners, effective client entry points and validation before applying configuration. Existing authorization covers its stated scope; ask only for an unresolved choice or an action outside that scope. Preserve team-owned `AGENTS.md`, unrelated configuration, hooks and trust records. Back up affected owned content before changes; recognize existing managed content and update it in place so repeated setup is idempotent. Do not replace a whole client config to install one instruction field.

Report changed paths, source revisions, backup/recovery paths and observed versus unverified results. Separate client context loading, environment readiness and behavior acceptance. A configured file, successful installation, or an agent's assertion that it read the rules is not proof of the corresponding outcome. Project setup does not authorize global-rule removal, client installation, deployment or shared access changes unless those actions were included in the user's request.
