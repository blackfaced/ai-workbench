# AI Workbench

Manage project Skills, context and knowledge with [aiwb-tools from PyPI](#run-without-cloning-ai-workbench). You can also check tools and restore selected configuration on an existing machine, or [run a repository profile](#run-a-repository-profile) from a checkout.

## Use

### Run without cloning AI Workbench

On macOS or Linux, use uv and Python 3.9+ to run [aiwb-tools 1.0.0](https://pypi.org/project/aiwb-tools/1.0.0/). Project operations also require Git.

If `PYTHONPATH` includes the current directory, a local `aiwb_tools.py` can load before the installed package. Prefix a command with `env -u PYTHONPATH` to [clear the variable for that invocation](tools/environment/aiwb-tools.md#选择运行方式).

Try the CLI with `uvx` to see what's available without applying a profile or changing a project.

```sh
uvx aiwb-tools@1.0.0 --version
uvx aiwb-tools@1.0.0 skills list
uvx aiwb-tools@1.0.0 env --help
```

For a persistent installation, put uv's tool bin directory on `PATH`. Install the CLI and check that it reports `aiwb-tools 1.0.0`. If you already have an older CLI, see the [upgrade instructions](tools/environment/aiwb-tools.md#选择运行方式).

```sh
uv tool install aiwb-tools==1.0.0
aiwb-tools --version
aiwb-tools env --help
```

- To [maintain an existing machine](tools/environment/aiwb-tools.md#用外部-profile-维护既有机器), preview changes with `aiwb-tools env plan`. Use `--profile-file` for the absolute path to a trusted local JSON file and `--only` to select components. Restore managed configuration blocks by backup ID. Tool checks report availability without installing software.
- For a Git project, [install and remove Skills](tools/environment/aiwb-tools.md#安装和撤销), [set up the offline context launcher](tools/environment/aiwb-tools.md#项目上下文) or [bind project knowledge](tools/environment/project-knowledge.md#用-aiwb-tools-管理绑定).
- See [local wheel tests](tools/environment/aiwb-tools.md#维护者本地演练) and [PyPI verification](tools/environment/aiwb-tools.md#正式发布和复验) for the release checks.

**Upgrading from 0.x?** Switching the CLI leaves managed data in place. [Migrate and roll back Skills](tools/environment/aiwb-tools.md#迁移和回滚已有-skill) in the original worktree. Version 1.0.0 supports `test-design` from 0.1.0 and complete Skill selections from 0.2.0–0.5.0. You can reuse context installations from 0.3.0, knowledge bindings from 0.4.0 and configuration backups from 0.5.0.

Keep user edits intact when resolving conflicts. After an interruption, retry the original operation with the same version and selection. To go back, [restore each changed resource](tools/environment/aiwb-tools.md#1x-cli-兼容约定) before [switching the CLI back](tools/environment/aiwb-tools.md#回退-cli-与恢复机器配置). The 1.x contract preserves flags, defaults, exit codes and output fields. Deprecated commands keep working throughout 1.x and get a documented replacement before removal in a later major version.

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
