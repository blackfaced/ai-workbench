# AI Workbench

AI Workbench gives coding assistants reusable instructions called Skills. Choose one of the two independent packages below. You can also use `aiwb-tools` to [manage project context, knowledge and settings on an existing machine](#more-ways-to-use-ai-workbench).

| Goal | Start here | What changes |
| --- | --- | --- |
| Design tests for a feature in this project | [aiwb-tools](#try-a-skill-in-five-minutes) | Installs a Skill in the selected Git worktree |
| Help Codex or Claude Code understand a new project | [setup-aiwb](#set-up-project-onboarding) | Adds user-level onboarding Skills available across projects |

## Use

### Run without cloning AI Workbench

On macOS or Linux, install [uv](https://docs.astral.sh/uv/getting-started/installation/) (includes `uvx`), [Python 3.9+](https://www.python.org/downloads/) and [Git](https://git-scm.com/install/). The first run downloads the chosen package from PyPI. Use a terminal in the **root of your own Git project**. The last command should print that directory.

```sh
uv --version
python3 --version
git --version
git rev-parse --show-toplevel
```

If `PYTHONPATH` includes the current directory or another untrusted location, a local module can shadow the installed CLI. [Clear it for that command](tools/environment/aiwb-tools.md#选择运行方式) with `env -u PYTHONPATH` before `uvx` or `aiwb-tools`.

### Try a Skill in five minutes

[aiwb-tools 1.0.0](https://pypi.org/project/aiwb-tools/1.0.0/) can run directly with `uvx`. Preview `test-design`, a self-contained Skill that helps you turn a proposed change into test cases.

```sh
uvx aiwb-tools@1.0.0 skills plan --only test-design
```

Expect `state=missing` on a fresh project and `PREVIEW`. Check the paths before you install. If you see `BLOCKED`, resolve the reported conflict with the owner of the existing files.

```sh
uvx aiwb-tools@1.0.0 skills apply --only test-design
uvx aiwb-tools@1.0.0 skills check --only test-design
```

Look for `PASS test-design scope=project verified`. Codex reads `.agents/skills/test-design/` and Claude Code uses a link at `.claude/skills/test-design`. Keep both entries out of Git.

**Try it in a fresh session** at the same project root. Check the client's Skills list, then send one of these prompts in the client.

- Codex — `$test-design Suggest three tests for rejecting an expired invite. Read only. Do not edit files.`
- Claude Code — `/test-design Suggest three tests for rejecting an expired invite. Read only. Do not edit files.`

**To undo the example**, preview removal first.

```sh
uvx aiwb-tools@1.0.0 skills remove --only test-design --dry-run
```

If the preview lists only the intended changes, run the following command. Expect `PASS test-design scope=project removed`. Reopen the client to confirm the project entry is gone.

```sh
uvx aiwb-tools@1.0.0 skills remove --only test-design
```

### Set up project onboarding

Choose [setup-aiwb 0.2.1](https://pypi.org/project/setup-aiwb/0.2.1/) to review a project's issue tracker, documentation and assistant configuration. Preview the **user-level** changes first.

```sh
uvx setup-aiwb@0.2.1 install --global --dry-run
```

On a fresh account, review the `Missing:` paths and `PREVIEW`. Installation creates missing links under `~/.agents/skills/` and `~/.claude/skills/`. It needs GitHub access to fetch the pinned `setup-matt-pocock-skills` dependency if absent. Run the last check at the target Git root.

```sh
uvx setup-aiwb@0.2.1 install --global
uvx setup-aiwb@0.2.1 check --global
uvx setup-aiwb@0.2.1 check --project "$PWD"
```

If `git fetch` times out, check GitHub connectivity and repeat the preview before retrying the install. On success, look for `PASS`. The project check reports the source of each Skill separately. A project entry (`scope=project`) takes precedence. A missing entry falls back to `scope=global`.

Start a fresh session in that project and send one of these requests.

- Codex — `$setup-aiwb Preview project onboarding. List proposed changes without writing files.`
- Claude Code — `/setup-aiwb Preview project onboarding. List proposed changes without writing files.`

[Upgrade or roll back](skills/README.md#upgrade-from-020-or-roll-back) a managed installation. A first install has no previous version. For manual cleanup, [check which links the installer created](tools/environment/setup_aiwb/README.md#recover-or-clean-up) before removing anything.

### Keep aiwb-tools on your PATH

For frequent use, install the CLI once. The `export` makes it available in **this shell**. If you already installed an older version of aiwb-tools with uv, replace the first command with `uv tool install --force aiwb-tools==1.0.0`.

```sh
uv tool install aiwb-tools==1.0.0
export PATH="$(uv tool dir --bin):$PATH"
aiwb-tools --version
aiwb-tools skills list
```

Expect `aiwb-tools 1.0.0`. You can now replace `uvx aiwb-tools@1.0.0` with `aiwb-tools` in the example. If a new terminal reports `command not found`, run `uv tool update-shell` to update your shell configuration and reopen the terminal. Use `uv tool uninstall aiwb-tools` to remove the CLI. Installed Skills, project settings and backups remain in place.

### More ways to use AI Workbench

- To [combine Skills](tools/environment/aiwb-tools.md#安装和撤销), [prepare the pinned read-only dependency](tools/environment/aiwb-tools.md#准备只读依赖) before selecting `deliver-spec`, `self-test-report` or `writing-docs`.
- To [maintain an existing machine](tools/environment/aiwb-tools.md#用外部-profile-维护既有机器), preview changes with `aiwb-tools env plan`. Use `--profile-file` for the absolute path to a trusted local JSON file and `--only` to select components. Restore managed configuration blocks by backup ID. Tool checks report availability without installing software.
- For a Git project, [set up the offline context launcher](tools/environment/aiwb-tools.md#项目上下文) or [bind project knowledge](tools/environment/project-knowledge.md#用-aiwb-tools-管理绑定).
- See [local wheel tests](tools/environment/aiwb-tools.md#维护者本地演练) and [PyPI verification](tools/environment/aiwb-tools.md#正式发布和复验) for the release checks.

**Upgrading from 0.x?** Switching the CLI leaves managed data in place. [Migrate and roll back Skills](tools/environment/aiwb-tools.md#迁移和回滚已有-skill) in the original worktree. Version 1.0.0 supports `test-design` from 0.1.0 and complete Skill selections from 0.2.0–0.5.0. You can reuse context installations from 0.3.0, knowledge bindings from 0.4.0 and configuration backups from 0.5.0.

Keep user edits intact when resolving conflicts. After an interruption, retry the original operation with the same version and selection. To go back, [restore each changed resource](tools/environment/aiwb-tools.md#1x-cli-兼容约定) before [switching the CLI back](tools/environment/aiwb-tools.md#回退-cli-与恢复机器配置). The 1.x contract preserves flags, defaults, exit codes and output fields. Deprecated commands keep working throughout 1.x and get a documented replacement before removal in a later major version.

### Try the patch candidates locally

The quick starts above use the published releases. For **aiwb-tools 1.0.1** and **setup-aiwb 0.2.2**, use the [local aiwb-tools build](tools/environment/aiwb-tools.md#维护者本地演练) and [local setup-aiwb build](tools/environment/setup-aiwb-release.md#本地演练不上传). In a disposable Git worktree with an isolated home, set `tools_dir` and `setup_dir` to the absolute build output directories. Preview either package independently.

```sh
uvx --from "$tools_dir/aiwb_tools-1.0.1-py3-none-any.whl" aiwb-tools skills plan --only test-design
uvx --from "$setup_dir/setup_aiwb-0.2.2-py3-none-any.whl" setup-aiwb install --global --dry-run
```

Use the PyPI commands below **only after the corresponding release is available**. Each upgrade guide also shows how to roll back and check with the previous CLI.

| Package guide | PyPI preview after release | Test an existing installation locally |
| --- | --- | --- |
| [aiwb-tools 1.0.1](tools/environment/aiwb_tools/README.md) | `uvx aiwb-tools@1.0.1 skills plan --only test-design` | [Migrate from 1.0.0](tools/environment/aiwb-tools.md#用候选包迁移和回滚-skill) |
| [setup-aiwb 0.2.2](tools/environment/setup_aiwb/README.md) | `uvx setup-aiwb@0.2.2 install --global --dry-run` | [Upgrade from 0.2.1](skills/README.md#test-an-upgrade-and-rollback-with-the-local-022-wheel) |

### Run a repository profile

For named profiles and their installation channels, run the commands below from the repository root with Git, Python 3.9 or newer and a POSIX shell.

The current verified scope is maintenance of the **work Mac, home Mac mini, and two existing Linux development machines, dev-a and dev-b**. The [home Mac validation](tools/environment/home-mac-validation.md) covers installed tools and native Skill discovery in Codex CLI, the desktop runtime, and Kimi Code. Full fresh-machine bootstrap remains incomplete, including Linux installation channels for `codex`, `uv`, and `rg`.

AIWB works without an external workspace manager. For new Skill adoption, follow the [project-scoped installation policy](skills/README.md#installation-policy): select fixed source versions and project/client targets directly, or use an existing manager if you have one. For `setup-aiwb`, read its [standalone dependency preparation and check](skills/setup-aiwb/references/matt-project-baseline.md). The commands below describe the existing environment maintenance tool. Unfiltered `--apply` still installs profile-selected Skills into user-global directories; it is not the recommended project activation path. Limit unrelated maintenance to explicitly selected components with `env.py --only` as documented in the environment guide.

```sh
sh tools/environment/bootstrap.sh --profile work-mac          # read-only preview
sh tools/environment/bootstrap.sh --profile work-mac --apply  # apply eligible changes
sh tools/environment/bootstrap.sh --profile work-mac --check  # check drift and conflicts
```

Use `--profile work-linux` on either Linux machine. Review the plan before applying. Missing verified installation channels and user-modified targets are reported for intervention.

On the home Mac use `--profile home-mac`. With multiple Mac profiles, an unrecognized host must select one explicitly; macOS alone does not identify a work machine.

See the [environment guide](tools/environment/README.md) for component ownership, backups, restore, selective updates, and machine-specific limitations.

## Repository map

- [tools/environment/](tools/environment/README.md): maintained profiles and executable environment tooling.
- [skills/](skills/README.md): selected first-party Skills and upstream source records; entries are opt-in.
- [tools/](tools/README.md): environment tooling and optional integration references.
- [workflows/](workflows/README.md): usage guides and optional workflow references.
- [decisions/](decisions/README.md): current scope and historical architecture decisions.
- [GLOSSARY.md](GLOSSARY.md): environment terminology.

Active work belongs in the [issue tracker](docs/agents/issue-tracker.md). The [old evaluation notes](todo/README.md) are historical, not an active task queue.

Organize entries by artifact type. Use `Domain:` metadata when useful; keep setup notes, ownership, and verification status concise. The presence of a catalog entry does not mean it is installed, verified, or part of the machine baseline.

## Maintenance

- Prefer one entry per file and keep the corresponding directory `README.md` index up to date.
- Record structural or governance changes in `decisions/` before introducing a new top-level directory.
- Keep notes concise and practical: explain when to use an entry, how it is set up, and its current evaluation status.
- Keep executable integrations self-contained under `tools/`; document reusable usage patterns under `workflows/`.

## License

AI Workbench's maintained environment tooling, first-party Skills and documentation are licensed under [Apache License 2.0](LICENSE), except material carrying its own license or third-party notices.

The [engineering-principles instruction pack](skills/engineering-principles/LICENSE) remains MIT-licensed. Third-party material and linked or externally installed tools/Skills retain their original licenses and attribution; the repository license does not relicense them.
