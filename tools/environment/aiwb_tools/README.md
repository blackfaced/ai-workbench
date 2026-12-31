# aiwb-tools

Install a Skill in one Git worktree, configure project context, connect a knowledge source or maintain selected settings on an existing machine. You can use this CLI without cloning AI Workbench. For a user-level project onboarding guide, see the separate [setup-aiwb package](https://pypi.org/project/setup-aiwb/).

## Try one project Skill

On macOS or Linux, use [uv](https://docs.astral.sh/uv/getting-started/installation/), [Python 3.9+](https://www.python.org/downloads/) and [Git](https://git-scm.com/install/). The first run needs access to PyPI. For a [local candidate](https://github.com/blackfaced/ai-workbench/blob/main/tools/environment/aiwb-tools.md#用候选包迁移和回滚-skill), replace `uvx aiwb-tools@1.1.0` with `uvx --from "$wheel" aiwb-tools` using the verified wheel path. If `PYTHONPATH` contains the working directory or another untrusted directory, prefix commands with `env -u PYTHONPATH` to prevent local modules from shadowing the CLI.

Run these commands at the **root of your Git project**. The `test-design` Skill helps turn a feature description into test cases. It has no extra Skill dependencies.

```sh
uvx aiwb-tools@1.1.0 --version
uvx aiwb-tools@1.1.0 skills list
uvx aiwb-tools@1.1.0 skills plan --only test-design
```

Expect `aiwb-tools 1.1.0` and a `PREVIEW` with `state=missing` on first use. Review the targets, then install and check.

```sh
uvx aiwb-tools@1.1.0 skills apply --only test-design
uvx aiwb-tools@1.1.0 skills check --only test-design
```

`PASS test-design scope=project verified` means the files and client entries matched the installation record. Keep the managed directory `.agents/skills/test-design/` and its link `.claude/skills/test-design` out of Git. To check discovery, start a new session in this worktree, look for the Skill and send one of these requests.

- Codex — `$test-design Suggest three tests for rejecting an expired invite. Read only. Do not edit files.`
- Claude Code — `/test-design Suggest three tests for rejecting an expired invite. Read only. Do not edit files.`

## Remove the example

Preview removal from the same worktree. If you see `BLOCKED`, preserve your edits and resolve the reported ownership or content conflict first.

```sh
uvx aiwb-tools@1.1.0 skills remove --only test-design --dry-run
```

After reviewing the preview, run the command below. Expect `PASS test-design scope=project removed`.

```sh
uvx aiwb-tools@1.1.0 skills remove --only test-design
```

## Install the CLI for repeated use

```sh
uv tool install aiwb-tools==1.1.0
export PATH="$(uv tool dir --bin):$PATH"
aiwb-tools --version
```

The `export` covers this shell. For `command not found` in new terminals, run `uv tool update-shell` and reopen your terminal. Replace `uvx aiwb-tools@1.1.0` with `aiwb-tools` in the examples.

To upgrade a CLI installed with uv, use `uv tool install --force aiwb-tools==1.1.0`. To uninstall it, use `uv tool uninstall aiwb-tools`. Switching or removing the CLI leaves managed resources and backups intact.

## Upgrade a project from 1.0.2

Changing the CLI leaves existing Skill records with their original version. In the original worktree, use the same account and specify **every explicitly selected Skill** on each command. For a project that selected only `test-design`, start with the following preview.

```sh
uvx aiwb-tools@1.0.2 skills check --only test-design
uvx aiwb-tools@1.1.0 skills update --only test-design --dry-run
```

Review the complete selection and backup path. If the preview prints a `plan_id`, review each file and dependency change, then append `--accept-plan "$update_id"` to the update below, setting `update_id` to that exact digest. Re-run the preview if anything changes. Receipt-only upgrades keep the original commands.

```sh
uvx aiwb-tools@1.1.0 skills update --only test-design
uvx aiwb-tools@1.1.0 skills check --only test-design
```

To undo this update, review the rollback preview first. If the rollback preview prints a `plan_id`, set `rollback_id` to that new digest and append `--accept-plan "$rollback_id"` to the rollback command. Verify the restored selection with the original CLI. Preserve local edits separately and resolve any conflict before retrying. External references must be prepared independently for the target version.

```sh
uvx aiwb-tools@1.1.0 skills rollback --only test-design --dry-run
uvx aiwb-tools@1.1.0 skills rollback --only test-design
uvx aiwb-tools@1.0.2 skills check --only test-design
```

If you previously upgraded from 1.0.1 to 1.0.2, keep both backups. After the 1.0.2 check passes, use 1.0.2 to preview and undo that earlier update, then check with 1.0.1. Repeat with the matching CLI and selection for each earlier step. See [multi-Skill selection and earlier versions](https://github.com/blackfaced/ai-workbench/blob/main/tools/environment/aiwb-tools.md#迁移和回滚已有-skill).

## Next steps

- [Prepare the pinned writing-for-agents dependency](https://github.com/blackfaced/ai-workbench/blob/main/tools/environment/aiwb-tools.md#准备只读依赖) before selecting `deliver-spec`, `self-test-report` or `writing-docs`. The CLI only verifies that dependency.
- [Install the offline context launcher](https://github.com/blackfaced/ai-workbench/blob/main/tools/environment/aiwb-tools.md#项目上下文) or [bind a project knowledge source](https://github.com/blackfaced/ai-workbench/blob/main/tools/environment/project-knowledge.md#用-aiwb-tools-管理绑定).
- [Use an external Profile](https://github.com/blackfaced/ai-workbench/blob/main/tools/environment/aiwb-tools.md#用外部-profile-维护既有机器) to check tool paths and restore managed configuration blocks. Software installation is separate.
