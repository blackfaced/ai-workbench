# setup-aiwb

Give Codex and Claude Code a reusable guide for setting up a project's issue tracker, documentation and assistant configuration. Install the guide once for your user account, then ask for a preview in each repository. For individual project Skills such as `test-design`, use [aiwb-tools](https://pypi.org/project/aiwb-tools/) independently.

## Preview and install

On macOS or Linux, prepare [uv](https://docs.astral.sh/uv/getting-started/installation/), [Python 3.9+](https://www.python.org/downloads/) and [Git](https://git-scm.com/install/). You can start without an AI Workbench checkout. The first `uvx` run needs PyPI access. If `PYTHONPATH` includes the current directory or an untrusted location, prefix the commands with `env -u PYTHONPATH`.

```sh
uvx setup-aiwb@0.2.2 install --global --dry-run
```

Review the `Missing:` paths and the `PREVIEW` result. The installer adds missing entries for `setup-aiwb` and its pinned dependency, `setup-matt-pocock-skills`, under `~/.agents/skills/` and `~/.claude/skills/`. It needs GitHub access to fetch a missing dependency and verifies its Git tree before activation. Existing matching packages retain their owners.

If these are the user-level changes you want, run the following commands.

```sh
uvx setup-aiwb@0.2.2 install --global
uvx setup-aiwb@0.2.2 check --global
```

Expect `PASS setup-aiwb 0.2.2 scope=global` followed by the source revision. The installer keeps its files and record under `~/.local/share/setup-aiwb/0.2.2/`. Your project files stay unchanged.

## Check the project and try the guide

Change to the **root of your own Git worktree** and run the project check.

```sh
uvx setup-aiwb@0.2.2 check --project "$PWD"
```

Look for `PASS` and a scope for each package. Each valid project entry reports `scope=project`. Only a missing project entry falls back to `scope=global`. If a local entry is broken or modified, resolve it with its owner before proceeding.

Open a fresh session in this worktree. Look for `setup-aiwb` in the client and try one of these requests.

- Codex — `$setup-aiwb Preview project onboarding. List proposed changes without writing files.`
- Claude Code — `/setup-aiwb Preview project onboarding. List proposed changes without writing files.`

Review the proposed tracker and documentation locations before allowing edits. The guide reads its dependency automatically.

## Upgrade from 0.2.1 or roll back

Use the account that installed 0.2.1. If you still use 0.2.0 or earlier, [upgrade to 0.2.1 first](https://github.com/blackfaced/ai-workbench/blob/main/skills/README.md#upgrade-from-020-or-roll-back).

```sh
uvx setup-aiwb@0.2.1 check --global
uvx setup-aiwb@0.2.2 update --global --dry-run
```

Review the paths. The update backs up 0.2.1 under `~/.local/share/setup-aiwb/0.2.2/backup/0.2.1/` and switches the shared `setup-aiwb` link. Keep the old directories and backup for rollback and any shared dependency.

```sh
uvx setup-aiwb@0.2.2 update --global
uvx setup-aiwb@0.2.2 check --global
```

To undo the upgrade, review the rollback preview first, then switch back and check with 0.2.1.

```sh
uvx setup-aiwb@0.2.2 rollback --global --dry-run
uvx setup-aiwb@0.2.2 rollback --global
uvx setup-aiwb@0.2.1 check --global
```

## Recover or clean up

- **Git fetch timed out** — Check that Git can reach GitHub, then repeat the preview and install. The installer verifies the downloaded dependency before creating any links.
- **Conflict or failed check** — Keep existing files and links intact. Check the reported path, ownership and [pinned dependency](https://github.com/blackfaced/ai-workbench/blob/main/skills/setup-aiwb/references/matt-project-baseline.md). Recheck both scopes after resolving the conflict.
- **First install** — There is no previous version to roll back to. For manual cleanup, review `created_links` in `~/.local/share/setup-aiwb/0.2.2/installation.json`. Remove only links created by this installation that still point to their recorded targets. Keep shared dependencies in use by other projects and preserve edited files. If ownership is unclear, stop and check with the owner.
