# Project context: fixed-version installation and maintenance

The project context installer implements [ADR 0013](../../decisions/0013-project-owned-agent-context.md). [ADR 0014](../../decisions/0014-project-context-declaration.md) records the safety and compatibility contract. Installation leaves agent sessions and worktree hooks untouched.

## Install only the tool

Use [aiwb-tools 1.0.2 from PyPI](https://pypi.org/project/aiwb-tools/1.0.2/) without cloning AIWB. Prepare Git, uv and a durable Python 3.11+ interpreter outside the CLI installation and uv cache. The following commands install and check the fixed launcher. [Project knowledge](project-knowledge.md#用-aiwb-tools-管理绑定) and [machine configuration](aiwb-tools.md#用外部-profile-维护既有机器) work directly through the CLI without this launcher.

```sh
uvx aiwb-tools@1.0.2 context install --python "$(command -v python3.11)"
uvx aiwb-tools@1.0.2 context check --version 1.0.2
```

For a [persistent CLI](aiwb-tools.md#选择运行方式), run `uv tool install aiwb-tools==1.0.2` and replace `uvx aiwb-tools@1.0.2` above with `aiwb-tools`. Use `uv tool install --force aiwb-tools==1.0.2` to replace an older version of the CLI installed with uv.

Switching the CLI alone leaves the fixed launcher unchanged. To upgrade a launcher from 0.3.0, 0.4.0, 0.5.0, 1.0.0 or 1.0.1, run both commands above. Check that `verified` is `true`, `source_dirty` is `false` and `version` is `"1.0.2"`. Keep the returned `previous` value for rollback.

To test a **local wheel** separately, set `wheel` to the absolute path of the [1.0.2 build](aiwb-tools.md#维护者本地演练) in an [isolated shell](aiwb-tools.md#用本地-wheel-验证离线启动). For an upgrade test, install the official 1.0.1 launcher in that same home first using its downloaded wheel. Keep both wheels outside the uv cache.

```sh
uvx --from "$wheel" aiwb-tools context install --python "$(command -v python3.11)"
uvx --from "$wheel" aiwb-tools context check --version 1.0.2
```

If `previous` is `"1.0.1"`, test rollback with `uvx --from "$wheel" aiwb-tools context rollback --version 1.0.1` and verify it with `uvx --from "$wheel" aiwb-tools context check --version 1.0.1`. See [project context](aiwb-tools.md#项目上下文) for offline use. The package and source installers share the same fixed entry and release ledger.

For a reviewed AIWB source revision, run these commands from the repository root.

```sh
python3.11 tools/environment/install_project_context.py install --version <immutable-version>
python3.11 tools/environment/install_project_context.py check
```

The fixed entry is `~/.local/bin/setup-aiwb-context`. Releases and the installation ledger live in `~/.local/share/setup-aiwb-tools/releases/`. The installer verifies the proposed release before activating it. The fixed entry verifies the selected release at startup. The CLI and its Git worktree preparation share the release selected when the CLI started, even if an upgrade activates another release in the meantime.

`check` verifies the executable entry and reports the active `version`, manifest `release_sha256`, available `startup_modes` and registered `previous` rollback candidate, if any. Add `--version <expected-version>` to make a different active version fail the check. The source commit, dirty flag and payload hashes identify each release.

Use a new immutable version for an upgrade. Repeating an install of the active version with the same payload keeps the previous rollback candidate. Set the shell variable `previous` to the value of the `previous` field from `context check`, for example `previous=1.0.1` after upgrading from 1.0.1 to 1.0.2. A first install reports `null` and has no rollback target.

```sh
uvx aiwb-tools@1.0.2 context rollback --version "$previous"
uvx aiwb-tools@1.0.2 context check --version "$previous"
```

From a source checkout, use the same retained version with the source installer.

```sh
python3.11 tools/environment/install_project_context.py rollback --version <retained-version>
python3.11 tools/environment/install_project_context.py check --version <retained-version>
```

An edited launcher, manifest or payload is refused. After a process interruption, run `check` to identify the release that can start, then repeat the interrupted install or select a retained release. An interrupted first install can leave a verified release prepared with no executable entry. During migration from the old version-pinned launcher, `check` follows the launcher actually installed. Later upgrades and rollbacks switch the ledger atomically, keeping the launcher file in place.

Existing version-pinned launchers and retained release manifests remain usable for migration and rollback. The fixed launcher exposes only the entry points present in its selected release. Keep version-pinned launcher recognition while an installation still uses that launcher or needs to migrate from it. Keep retained releases and the installer inside them for as long as they serve as rollback candidates. Tool rollback selects a release. Project settings have their own [snapshot restore](#worktrees-exclusions-and-restore). The owner handles external installer side effects and model sessions separately.

## Project-owned rules

Private native configuration is not Git-tracked. Keep a project-owned declaration at `.aiwb/project-context.json` or pass `--declaration` / `AIWB_PROJECT_DECLARATION`. Example (replace the example policy with the project's actual source):

```json
{
  "version": 1,
  "instructions": "Example project policy: preserve the team's guidance and use this project's tracker.",
  "additiveEntry": {"clients": ["codex", "trae"]}
}
```

Use `rulesSource` with a local `path` and its exact `sha256`, or opt in to a fixed directory with `"rulesSource": {"directory": ".aiwb/rules"}`. Relative paths stay within the project. An explicit activation publishes a verified snapshot and selects it. To roll back the rules, activate a previously reviewed file with the same command.

```sh
setup-aiwb-context --repo <project> --declaration <project-declaration> --activate-rules <reviewed-rules-file>
```

`profiles` maps selected legacy profile names to project-owned strings. The `context_declaration.py` validator checks tracker, knowledge-source, lazy-policy and pack inputs. It refuses unknown fields, invalid values, incomplete sources and unsupported native paths.

```sh
setup-aiwb-context --repo <project> --declaration <project-declaration>             # plan
setup-aiwb-context --repo <project> --declaration <project-declaration> --apply
setup-aiwb-context --repo <project> --declaration <project-declaration> --check
```

Historical `none`, `owned-full`, `legacy-only`, marker IDs, `--pin`, `--workenv`, `--worktree`, v2 ledgers and backup layout remain recognizable. Existing owned legacy blocks can be checked/retained without a declaration; that confirms ownership/no observed edit, **not** an up-to-date policy source. New provisioning or policy updates need project text. Existing external callers are not automatically switched to the new entry. For the same legacy text/provenance use explicit `--pin` and `--workenv` from its recorded source.

## Trust is an independent permission

Default: no user-level trust mutation, even when a non-none profile or declaration `trust: true` requests it. After the owner authorizes the exact checkout(s), add `--manage-trust`. Existing untrusted values are preserved and block preflight. Do not mark a parent/all-projects trusted. `--no-manage-trust` remains supported. A declaration cannot authorize itself.

## Worktrees, exclusions and restore

Explicitly pass each new `--worktree <path>` before opening its native client; new worktrees do not inherit untracked config. The tool does not auto-scan Git worktrees. Validate real cwd and realpath trust independently. Keep native config and `.ai-workbench/` in the owning repo's local exclusion entries; installation does not change excludes. Git-tracked native files are refused to avoid writing private rules into team content.

Project ledger/backups: `<project>/.ai-workbench/project-context/`. Restore with `setup-aiwb-context --repo <project> --restore <backup-name> [--dry-run]`. It validates snapshot identity, paths, hashes, current managed blocks and trust-table content. New trust snapshots preserve other projects; legacy whole-file snapshots keep their strict whole-file drift guard. `--force` is restore-only and never bypasses apply ownership guards. Before a forced restore changes a target, it saves the current file and component ledger record in a new v2 snapshot and prints its `recovery backup` path. That snapshot can be restored with the same command; `--dry-run` creates no recovery snapshot. Reconcile conflicts before retrying; preserve backup material.

TOML parser required on every write/check. Python 3.11+ supplies `tomllib`; older Python needs an explicitly provisioned `tomli`. No parser means refusal, not a placement-only PASS. Cooperating operations lock by ledger/native/trust resources; ordinary editor races are checked by a pre-replace digest but the final check/rename race cannot be eliminated portably. This is not a transaction across multiple files; an I/O failure can leave a backed-up applied prefix. Plans may create diagnostic lock files only, not project/trust configuration.

## Inspect registered startup

Use the same registry as the active startup entry and pass the directory from which the client would start.

```sh
setup-aiwb-context --startup-registry "$registry" --repo "$cwd"
setup-aiwb-context --startup-registry "$registry" --repo "$cwd" --check
```

Both commands select the configuration by Git common directory and use the startup renderer's read-only plan. The output identifies the actual worktree, registered declaration, rules pin, verified installer identity and target owners. Git environment overrides that redirect the checkout or index cause a refusal. The plan returns `READY` when preparation is feasible. `--check` reports `CURRENT` for up-to-date configuration and `DRIFT` for pending changes. A refusal or an unregistered checkout exits nonzero.

Preparation reserves both a file's path and its use as a parent of any other claimed path. Existing directory entries can distinguish case variants on a case-sensitive filesystem. When the filesystem offers no read-only evidence to distinguish case or Unicode normalization variants, treat them as conflicting. Before applying changes, preparation checks writability of the required project ledger, backup destination and startup receipt. A reusable verified receipt can still be read from a read-only destination. The inspector checks general receipt availability, and each launcher checks its own receipt destination before preparing a fresh receipt.

In the pinned project declaration, `startupContext` optionally selects an `identityRef` and `memoryRef`. Use opaque references. A missing identity reference in this opt-in object blocks registered preparation. The project may record a `quota` observation of `available`, `insufficient` or `unknown` and a `quotaEvidenceRef`. An explicit `insufficient` observation blocks preparation for that project until the owner updates the pinned declaration. The report records reference presence and the supplied observation. Native clients retain authentication and authorization. For field presence checks in separately selected credential sources, use [managed preflight](managed-preflight.md).

`configuration` describes file presence. `discovery` and `loading` can report `prior-probe` only with a matching startup receipt and time. The inspector launches no client. It can identify known Codex global instruction file slots from metadata and marks the remaining global scope `unknown`.

## Authorized Botmux startup integration

The installed release also carries `botmux_context.py`. Its opt-in [startup gate](../../skills/setup-aiwb/references/botmux-startup.md) uses Botmux's existing local launch-shell slot to call this renderer before native client exec. Project/trust writes remain limited to registered Git common-dir identities and the exact selected checkout. It does not install a Git hook or create an agent loop.

## Authorized direct CLI startup

The installed `cli_context.py` reuses the same preparation function through an owner-managed PATH wrapper for `codex` and `traex`. See [direct terminal startup](../../skills/setup-aiwb/references/botmux-startup.md#direct-terminal-startup) for argument scope, native update preservation, shell ownership, verification and rollback. Native installer symlinks remain intact. Existing worktrees reuse reviewed project facts and undergo configuration/trust/loading checks; automatic setup does not rerun project analysis.

## Native worktree and Desktop entry points

`native_worktree.py` reuses the registered preparation function at the native CLI materialization boundary and through Desktop Local Environment setup. See [native entry contracts](../../skills/setup-aiwb/references/botmux-startup.md#native-cli-worktree-creation). The declaration may include bounded per-client `clientSettings.project_doc_max_bytes`; the renderer manages it in the existing owned block, preserves sufficient user-owned settings and refuses conflicts. This keeps Desktop loading independent of terminal-only command flags.

## Verification

```sh
python3.11 tools/environment/tests/test_project_context_render.py
python3.11 tools/environment/tests/test_project_context_boundaries.py
python3 tools/environment/tests/regression.py
```

Use actual clients' `debug prompt-input` in isolated HOME/repositories for team/private presence, absent-file and unrelated-project negative controls. It is no-model loading evidence, not model behavior acceptance. Keep raw prompt/config contents private; retain sanitized booleans, client identity and candidate payload hashes. Installation lifecycle checks, local client loading, multi-host operating acceptance, harness/Zed auto-creation and Botmux first-task loading are distinct. Existing sessions and hooks stay untouched until their separate authorized verification.
