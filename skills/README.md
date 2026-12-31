# Skills

Agent skills and reusable instruction packs.

Skills are lightweight and opt-in: use one only when the owner requests it or a
narrow task clearly needs it. They are suggestions, not a mandatory workflow
framework.

## Installation policy

Default to **project-scoped activation**. The [two setup Skills](#global-setup-for-new-projects) can also be enabled once per user so a new project can start without installing its own setup tools. AIWB maintains reusable first-party content, templates and source records. The project owner selects projects, clients and fixed revisions directly or through an optional workspace manager. Upstream content keeps its original owner. Reuse the installation owner's update and rollback mechanism.

For each selected Skill, hand off its source repository, full commit SHA (or an immutable release plus content digest), source path, required companions/resources, license and verification limits. `sources.lock.json` includes historical installation observations and unpinned entries; it is not a ready-to-apply project manifest. Resolve unpinned sources before activation, without relabeling old evidence as current verification.

First-party `SKILL.md` files include their YAML frontmatter (`name`, `description` and existing invocation policy) followed by the instructions; this complete file is the single source of truth and needs no header assembly. Preserve relative references and declared resources, and map client-specific policy files such as `clients/openai.yaml` to the client's expected `agents/openai.yaml` location from the same revision. A directly readable `SKILL.md` does not by itself make an unadapted source directory a complete client package. Read the corresponding component in `tools/environment/profiles/*.json` for resource mappings and `install_with` companions; those profiles describe the legacy installer, not a project's activation scope. Older pinned revisions may still use split frontmatter and must be assembled according to their own revision; do not prepend an extra header to an inline source.

Activate one canonical package through the target client's verified project discovery entry. Select actual repository roots, not a common parent directory; verify new sessions and new worktrees separately. Preserve project rules, reject unmanaged same-name conflicts, and record source/digest, targets, backups and rollback in the existing project setup record or optional manager. For a standalone `setup-aiwb` dependency, follow its [preparation and read-only check](setup-aiwb/references/matt-project-baseline.md). A link on disk does not prove client discovery or behavior acceptance. Official self-managed or project-entry-less clients remain explicit exceptions, not a reason to activate all Skills globally.

Existing user-global installations stay unchanged until a separately authorized migration has verified project discovery and protected user edits. The [environment tool](../tools/environment/README.md#skill-installation-scope) still supports legacy profile-selected installs; this policy does not change its executable defaults or retire its recovery support.

### Global setup for new projects

Use `/setup-aiwb` in Claude Code or `$setup-aiwb` in Codex from the target Git root. Each setup package resolves independently. The project entry takes precedence. Only a missing entry permits the matching package under `~/.agents/skills`. Resolve broken links or drift with the owner before continuing. The upstream `setup-matt-pocock-skills` keeps its explicit invocation policy. AIWB reads it by verified path.

#### Install from PyPI

On macOS or Linux, prepare Git, uv and Python 3.9+ to install [setup-aiwb 0.2.2](https://pypi.org/project/setup-aiwb/0.2.2/) without an AIWB checkout. If `PYTHONPATH` includes the current directory or an untrusted location, prefix the commands with `env -u PYTHONPATH`.

For a fresh installation, preview the user-level changes first. If you use an older release, follow the [upgrade instructions](#upgrade-from-021-or-roll-back).

```sh
uvx setup-aiwb@0.2.2 install --global --dry-run
```

Review the `PREVIEW` result and the `Missing:` paths. If they match the intended changes, install and verify both packages.

```sh
uvx setup-aiwb@0.2.2 install --global
uvx setup-aiwb@0.2.2 check --global
```

Expect `PASS setup-aiwb 0.2.2 scope=global`. A missing Matt package requires network access to GitHub. The installer verifies its pinned Git tree, keeps the upstream license alongside it and links the two packages into `~/.agents/skills` and `~/.claude/skills`. New files and the installation record live under `~/.local/share/setup-aiwb/0.2.2/`. Matching packages keep their existing owners. On a conflict, inspect the reported path with its owner.

From the exact target Git root, run `uvx setup-aiwb@0.2.2 check --project "$PWD"`. Expect `PASS` and a separate `scope=global` or `scope=project` for each package. A failed check exits nonzero and leaves existing files intact. In fresh client sessions, request a read-only onboarding preview with `$setup-aiwb` in Codex and `/setup-aiwb` in Claude Code. Verify the proposed tracker and glossary locations before allowing project changes.

A first install has no previous version. Follow the [cleanup instructions](../tools/environment/setup_aiwb/README.md#recover-or-clean-up) to identify links created by this installation.

#### Upgrade from 0.2.1 or roll back

Use the same account that installed 0.2.1. For older installations, [upgrade through 0.2.1](#upgrade-from-020-or-roll-back) first. Check the current installation and review the update preview.

```sh
uvx setup-aiwb@0.2.1 check --global
uvx setup-aiwb@0.2.2 update --global --dry-run
```

The upgrade requires a shared `setup-aiwb` link owned by 0.2.1. It checks the recorded links, file hashes and pinned Matt package, then copies the entire managed 0.2.1 directory to `~/.local/share/setup-aiwb/0.2.2/backup/0.2.1/`. Keep both directories and any earlier directory that still provides the pinned Matt package. Both clients follow a single atomic switch of `~/.agents/skills/setup-aiwb`.

Run the update and check both scopes from the root of your target Git worktree.

```sh
uvx setup-aiwb@0.2.2 update --global
uvx setup-aiwb@0.2.2 check --global
uvx setup-aiwb@0.2.2 check --project "$PWD"
```

To return to 0.2.1, preview the rollback first.

```sh
uvx setup-aiwb@0.2.2 rollback --global --dry-run
```

Confirm the target and backup path, then restore the link and check it with 0.2.1.

```sh
uvx setup-aiwb@0.2.2 rollback --global
uvx setup-aiwb@0.2.1 check --global
```

Rollback verifies both versions and compares the original with the backup before switching the link back to 0.2.1. The inactive version and backup remain available for a retry. After an interruption, check the active version and retry the intended operation if the switch is still pending. If a check reports a changed file or another owner's link, save your edits separately and resolve the conflict with its owner before retrying. Neither operation overwrites a conflict.

#### Upgrade from 0.2.0 or roll back

If 0.1.0 owns the shared entry, run `uvx setup-aiwb@0.2.0 update --global --dry-run` first, then repeat without `--dry-run` and check with `uvx setup-aiwb@0.2.0 check --global`. Keep all earlier version directories for rollback and any dependencies they still provide.

Review the preview before updating a working 0.2.0 installation.

```sh
uvx setup-aiwb@0.2.1 update --global --dry-run
uvx setup-aiwb@0.2.1 update --global
uvx setup-aiwb@0.2.1 check --global
```

To continue to 0.2.2, [use the verified 0.2.1 installation](#upgrade-from-021-or-roll-back). To return from 0.2.1 to 0.2.0, review the preview, restore the previous entry and check it with 0.2.0.

```sh
uvx setup-aiwb@0.2.1 rollback --global --dry-run
uvx setup-aiwb@0.2.1 rollback --global
uvx setup-aiwb@0.2.0 check --global
```

#### Test an upgrade and rollback with the local 0.2.2 wheel

To test a local build separately from the PyPI installation, start with a working 0.2.1 installation in a disposable home. For earlier releases, [upgrade through 0.2.1](#upgrade-from-020-or-roll-back) first. Build the candidate from the AIWB root, or set `wheel` to the absolute path of an existing local wheel. Only the build needs an AIWB checkout.

```sh
out_dir="$(mktemp -d)" || exit 1
python3.11 -B tools/environment/build_setup_aiwb.py --revision "$(git rev-parse HEAD)" --out-dir "$out_dir" || exit 1
wheel="$out_dir/setup_aiwb-0.2.2-py3-none-any.whl"
```

For a fresh test in a new shell, set `wheel` to the absolute path above and prepare the baseline. Keep this temporary home for the entire test. Skip this block if you already have a disposable 0.2.1 installation.

```sh
trial="$(mktemp -d)" || exit 1
trial="$(cd "$trial" && pwd -P)" || exit 1
mkdir "$trial/home" "$trial/project" || exit 1
unset PYTHONPATH CODEX_HOME
export HOME="$trial/home" UV_CACHE_DIR="$trial/cache" UV_NO_CONFIG=1
cd "$trial/project" && git init -q || exit 1
uvx setup-aiwb@0.2.1 install --global || exit 1
```

At the test project's root, review each preview before applying it. Keep the local wheel for rollback.

```sh
uvx setup-aiwb@0.2.1 check --global
uvx --from "$wheel" setup-aiwb update --global --dry-run
uvx --from "$wheel" setup-aiwb update --global
uvx --from "$wheel" setup-aiwb check --global
uvx --from "$wheel" setup-aiwb check --project "$PWD"
uvx --from "$wheel" setup-aiwb rollback --global --dry-run
uvx --from "$wheel" setup-aiwb rollback --global
uvx setup-aiwb@0.2.1 check --global
```

The [ownership, backup and recovery checks](#upgrade-from-021-or-roll-back) also apply to local wheels.

For the automated no-upload rehearsal and the published wheel checks, see the [release guide](../tools/environment/setup-aiwb-release.md).

#### Rebuild and test the 0.1.0 wheel

Run from the AIWB root with the 0.1.0 installer sources. The release used Python 3.11, uv 0.8.4 and the following fixed commit for Skill resources. In a separate disposable home, test the original wheel with `uvx --from "$wheel" setup-aiwb install --global` and `uvx --from "$wheel" setup-aiwb check --global`.

```sh
out_dir="$(mktemp -d)"
python3.11 -B tools/environment/build_setup_aiwb.py --revision 95a19253289fdcd3e77af865c3ecf54cf08f8fe8 --out-dir "$out_dir"
wheel="$out_dir/setup_aiwb-0.1.0-py3-none-any.whl"
```

#### Install manually from source

Select a clean, pinned AIWB checkout. From its root:

1. Run `python3 -B tools/environment/env.py plan --profile home-mac --only setup-aiwb` and review all proposed changes. With installation authority, repeat with `apply` in place of `plan`. Save the backup ID for `env.py restore`. This selects only the setup mapping.
2. Prepare the complete [Matt baseline](setup-aiwb/references/matt-project-baseline.md#prepare-a-missing-package-directly) under `~/.agents/skills/setup-matt-pocock-skills` from the current [source pin](sources.lock.json). Keep the license beside the vendor package. Check it with `python3 -B tools/environment/check_upstream_skill.py setup-matt-pocock-skills ~/.agents/skills/setup-matt-pocock-skills`.
3. For Claude Code, link each missing `~/.claude/skills/<name>` to its shared package. Reuse matching entries and preserve unknown files and links. Verify the commands in a fresh client session. To roll back, remove only the links created here that still point to the verified packages, then use each owner's recovery procedure.
4. In a fresh Git checkout, run `python3 -B ~/.agents/skills/setup-aiwb/scripts/verify_matt_baseline.py --project "$PWD"`. Expect `PASS` and `scope=global` without project writes. A project-local baseline uses `scope=project` and can retain its previous reviewed `project_pin`.

### Preview and check a fixed project package

Without an AIWB checkout, run `uvx aiwb-tools@1.1.0 skills list` or install the CLI from [PyPI](https://pypi.org/project/aiwb-tools/1.1.0/) with `uv tool install aiwb-tools==1.1.0`. The [installation guide](../tools/environment/aiwb-tools.md#安装和撤销) covers `test-design`, `deliver-spec`, `self-test-report` and `writing-docs`, including pinned references and guarded removal.

Until you migrate, check or remove Skills with the original CLI. Follow the [0.1.0 upgrade](../tools/environment/aiwb-tools.md#从正式-010-升级和回滚) or [migrate the full selection from 0.2.0–0.5.0 or 1.0.0–1.0.2](../tools/environment/aiwb-tools.md#迁移和回滚已有-skill). If a preview prints a `plan_id`, [review the changes and pass the ID to `--accept-plan`](../tools/environment/aiwb-tools.md#有文件映射或依赖变化时).

For [each rollback](../tools/environment/aiwb-tools.md#连续升级和逐级回滚), use the CLI that performed that update, then check with the restored version.

The [local 1.2.0 candidate](../tools/environment/aiwb-tools.md#用候选包迁移和回滚-skill) also offers [`reflect-bug`](reflect-bug/SKILL.md) with an offline lesson outline and [`review-lessons`](review-lessons/SKILL.md) with its own fallback format. Install either explicitly with `skills apply --only <name>` and invoke it manually. Upgrading a 1.1.0 project preserves the original selection. Remove any newly added Skills with the candidate before rolling back to 1.1.0.

The read-only source workflow below covers a wider set of Skills.

Use the environment tool from a Git checkout of AIWB. Choose a full commit SHA from that checkout and the exact target project's Git root. The example uses the `home-mac` Profile as the source of shared file mappings for `setup-aiwb`, `deliver-spec` and its companions. The Profile name here selects mappings on any host.

```sh
python3 "$aiwb_checkout/tools/environment/env.py" plan --project "$project_root" \
  --revision "$aiwb_revision" --profile home-mac --only setup-aiwb --only deliver-spec
python3 "$aiwb_checkout/tools/environment/env.py" check --project "$project_root" \
  --revision "$aiwb_revision" --profile home-mac --only setup-aiwb --only deliver-spec
```

1. A `PREVIEW` lists the selected package targets, fixed file mappings, `install_with` companions and reference-only dependencies. Targets default to the project's `.agents/skills` directory. The two setup entries report their selected `scope`. A target marked `missing` still needs preparation. Resolve source, resource and same-name conflicts before placing files.
2. With project write authority, prepare missing project packages in staging. For each destination in `files`, read its source at the pinned revision using `git --no-replace-objects -C "$aiwb_checkout" show "${aiwb_revision}:<source-path>"` and place the bytes at the mapped relative destination. If the preview reports a separate `frontmatter`, use the split format from that revision. Keep the source license in the project's third-party notices or beside the package directory. Place the complete package in the specified project slot after rechecking ownership. For the passive setup dependency, use its [pinned Git tree procedure](setup-aiwb/references/matt-project-baseline.md). Reference-only dependencies remain outside the activation selection.
3. Run the matching `check` after preparation. `VERIFIED` covers package files and pinned dependency trees for this checkout. An existing byte match permits verification only. Updates and rollback remain the responsibility of the current installation owner. Use a new client session to verify discovery, and a representative task to verify behavior. In a new worktree, verify the worktree's own project entries.

### Read one operation from a verified package

For a large Skill, a project can call [skill_read.py](../tools/environment/skill_read.py) explicitly. Keep the original activation, manual entries and approval rules. Check the discovered path first. If user and project names collide, respect the user's choice and resolve the source before selecting text. A listing alone cannot establish precedence.

Put the trusted checkout's `tools/environment` on the caller's import path. At preparation, record `package_digest(expected)` from the **verified** mapping alongside the source revision and a reviewed plan. Use the complete mapped bytes from the pinned package and companions, including non-Markdown resources. Never derive the trusted pin from an unchecked installation. After the project check above, pass the current snapshot as `packages[package_name][relative_path]` (bytes).

```python
from skill_read import load_skill

# The project stores this plan against the reviewed digest.
plan = {"pin": reviewed_digest, "catalog": "## Commands",
        "routes": {"show": ["references/show.md"], "put": ["references/put.md"]}}
result = load_skill(name="parcel", operation=operation, packages=packages,
                    pin=current_trusted_digest, plan=plan, manual=requested_full)
```

- List only optional files or exact `## Heading` sections of the entry under each operation. Leave shared rules and dependencies unlisted. The optional `catalog` names a section of single-line bullets like `- [show](references/show.md)`. Map every bullet target. The matching lines survive with their original text. Use top-level ATX headings and inline relative file links. Leave unsupported layouts on the original path.
- `selected` returns the chosen Markdown with package-relative names. `full` keeps the verified originals available locally on manual full selection, unknown operation, missing or conflicting plan, or a newly verified version with an old plan. Start with `documents["parcel/SKILL.md"]` and follow relevant links on demand. **Never inject the entire full document map into a prompt.** Restore a previous revision with its matching resources and pin.
- `blocked` returns no text if the snapshot fails verification. Check `reason` and recover the trusted source before retrying. No mode permits execution or grants write access. `characters` and UTF-8 `bytes` measure the returned Markdown inventory against `full_characters` and `full_bytes`. Verification still inspects the complete snapshot.

Run `AIWB_REPORT_SKILL_SIZES=1 python3 -B tools/environment/tests/test_skill_read.py -v` for the offline project, local read receipts and size comparison. Client discovery and model behavior require separate observation.

### Read a stage once

Use `load_stage` for a list of operations on the **same verified snapshot**. Pass the user's chosen `name` as the sole workflow owner. Other Skills supply references. For example, pass `operations=["show", "archive"]` with the corresponding routes instead of building a combined route by hand. Shared files expand once. Keep separate execution, current authority and complete receipts for every operation, including repeats.

For delivery, use the [reviewed plan](../tools/environment/delivery-stage.json) with the shared packages for `deliver-spec`, `test-design`, `self-test-report` and `writing-docs` from the [profile](../tools/environment/profiles/home-mac.json) at the same pinned revision. See [DeliveryStages](../tools/environment/tests/test_skill_read.py) for the mapped bytes, including rendered entries.

```python
import json
from skill_read import load_stage

plan = json.loads((env_dir / "delivery-stage.json").read_bytes())
result = load_stage(intent="delivery", name="deliver-spec", operations=["review"], packages=packages,
                    pin=current_trusted_digest, plan=plan, manual=requested_full)
if result["mode"] == "blocked":
    raise ValueError(result["reason"])
initial = {path: result["documents"][path] for path in result["required"]}
```

Choose `preflight`, `design`, `review`, `closeout` or `retro`. Confirmation, role boundaries, review and feedback rules stay common. In `selected`, unlisted companions are required. An `on_demand` path joins the initial read for its listed operations. An empty list leaves it for explicit use, e.g. open `deliver-spec/references/staged-review.md` when that mode or the default review axes apply. Follow necessary references from the local inventory. In `full`, start again from the chosen original entry only. Never append it to a selection. Reverify after a version change.

Run `python3 -B tools/environment/tests/compare_skill_stage.py` for fixed offline requests. It counts UTF-8 card, initial text and serialized request bytes, repeated paths and direct subprocesses (including fixture setup). The delivery comparison holds companions fixed and runs local checks. It cannot measure model tokens or client behavior.

### Select one workflow before loading

Pass `intent` from the current user request separately from the suggested package name and its section list. Only consume `required` on `selected` or `full`. The client controls actions and approvals. Omitting the intent and authority inputs preserves the original text-only API.

| Intent | Entry or result |
|---|---|
| `draft`, `read`, `fix`, `files`, ordinary `continue` | `direct` with no workflow text. Use the project and its current task record. |
| `delivery` | `deliver-spec` alone. Check the plan, then recheck authority before each dispatch, commit or publication. |
| `publish-spec` | `to-spec` requires `publish-spec` and `label`. |
| `publish-tickets` | `to-tickets` defaults to `ticket_mode="tracker"` with `publish-tickets` and `label`. Explicit `"no-label"` requires only `publish-tickets`. A local file tracker uses `"local"` and `write-tickets` only. Carry the returned mode into the original invocation, explicitly suppress labels or use local files as selected. |
| `standalone-implement` | Only for explicit independent `implement` with `commit` authority. With project policy, verify `skill-tool` and `parallel-review` for its upstream review step. |
| `named-memory` | Load `memorynexus-task-entry` for name lookup. Never create a binding or infer write authority from history. |
| `bound-memory` | Skip the generic loader and [open the verified native entry](memorynexus-task-entry/references/setup.md#显式绑定). A Skill subtree passed to `load_stage` returns `blocked / use_native_binding`. |

For the publishing and standalone implementation rows, supply `scope` with exactly `repository`, `task_id`, `target` and `contract` (nonempty strings identifying the current destination, operation and revision). Pass a separately verified live `grant={"scope": approved_scope, "actions": approved_actions}` with a list of action names. Include the destination and authorized effects in the contract. Missing authority, ambiguous intent or competing workflow packages return `blocked`. Resolve the reported gap before loading. Manual full text cannot override this check. Recheck before acting, including any ticket relationships. See [plan reuse and independent read authority](../tools/delivery-check/README.md#recheck-a-read-handoff).

### Optional project combinations

Use one row for one explicit request. Pass the original owner name, `operations=[intent]`, no section plan and the complete mapped packages for exactly that row. The new intents require a project `policy`. Existing callers can omit it. Manual mode keeps the originals and their required entries together. Load each path in `required` once, follow relevant local references and keep one conversation for the decisions. Reuse the [confirmed scope](../tools/delivery-check/README.md#recheck-a-read-handoff) and ask only about changed or unresolved choices.

| Intent | Owner | Other entries to read | Current evidence or grant |
|---|---|---|---|
| `clarify` | `grilling` | — | `fresh-context` for fact finding |
| `grill-me` | `grill-me` | `grilling` | Explicit compatibility alias. Requires `skill-tool` and `fresh-context`. |
| `steelman` | `steelman-grill` | `grilling` | `fresh-context`. Add alternatives in the same interview. |
| `grill-with-docs` | `grill-with-docs` | `grilling`, `domain-modeling` | `skill-tool`, `fresh-context`, grant `write-domain` |
| `design` / `domain` | `codebase-design` / `domain-modeling` respectively | — | Design vocabulary is read-only. Domain updates require `write-domain`. |
| `test-design` / `tdd` / `review` | `test-design` / `tdd` / `code-review` respectively | — | Original review requires `parallel-review`. Keep review separate from execution. |
| `write-agents` / `write-docs` | `writing-for-agents` / `writing-docs` respectively | Human writing reads `writing-for-agents` for style only | For proposals use the project format. Request design vocabulary only if needed. |
| `report` | `self-test-report` | `writing-docs`, `writing-for-agents` | Summarize existing results. No execution or acceptance. |
| `retro` | `retro` | `writing-for-agents` | `skill-tool` for session retrospective |
| `reflect` / `lessons` | `reflect-bug` / `review-lessons` respectively | — | Analyze one escape or maintain the lesson index. |
| `setup` | `setup-aiwb` | passive `setup-matt-pocock-skills` | Grant `setup` and `verified-baseline` from the [project verifier](setup-aiwb/references/matt-project-baseline.md). Read the passive entry by path. |
| `handoff` / `launch` / `resume` | `handoff-to-dev` | — | Each requires its own same-named grant. Starting or resuming a verified handoff also needs `remote-launch` or `remote-resume` respectively. |
| `collect` | `collect-from-dev` | — | Grant `collect`. Consult the [handoff record](handoff-to-dev/references/handoff.md) when needed. Recheck integration separately. |

Use `draft` for a plan or ticket breakdown without publication. Use the publishing rows above only for the requested destination and effects. Keep the original named Skills available independently. Choosing an entry never grants project writes, delegation, remote access or invocation of a helper.

```python
# Verified by the caller for this checkout and client. Example assumes fresh contexts are supported.
policy = {"sources": observed_sources, "capabilities": ["fresh-context"]}
result = load_stage(intent="steelman", name="steelman-grill", operations=["steelman"],
                    packages=packages, pin=trusted_pair_digest, policy=policy)
```

Supply the trusted combined pin independently of discovery. For each selected name, `observed_sources[name]` lists one `package_digest({name: files})` **per observed match**. Verify the expected project path, package contents and activation first. Keep duplicates even for identical bytes. For a passive entry use the verified project mapping. Unavailable discovery, an unexpected path or an unresolved conflict stops that selection. Never assume a project copy wins. A picker or `skills/list` entry cannot establish support for native Skill calls, parallel review, isolated contexts or remote execution.

On `blocked`, surface the missing capability, source or grant. Continue independent work. For example, prepare an authorized handoff without launch, or offer direct clarification without claiming the upstream interview ran. Do not silently switch owners, start a second interview or infer a grant from `continue`. For an explicit original read, keep the same checks. Only closed `md` and `markdown` example fences exclude illustrative links from file resolution. Verify real resources against the fixed source.

For offline comparison, run `python3 -IB tools/environment/tests/compare_project_entries.py "$matt_checkout"` from the trusted candidate with the pinned Matt Git objects available locally. Run that same script by absolute path with `--original` from the trusted earlier checkout to measure separate original reads. It measures initial local JSON requests. Run `compare_skill_stage.py` for the execution probes. Neither measures client billing or user effort.

## Index

- [单 Issue 轻量试用](../workflows/single-issue-trial.md) — 装好后做一个小 Issue，复用项目流程并区分试用与验收。

- [reflect-bug](reflect-bug/SKILL.md) — 分析漏测原因并记录有证据、有适用边界的项目经验教训.
- [first-principles-review](first-principles-review/SKILL.md) — 手动评审指定对象，用第一性原理和百倍目标探索提升空间。默认只读。
- [review-lessons](review-lessons/SKILL.md) — 核对项目经验的有效性，合并重复项并保留历史证据与来源.
- [handoff-to-dev](handoff-to-dev/SKILL.md) — 核对工作快照与目标环境，把当前任务安全交接到指定开发机.
- [collect-from-dev](collect-from-dev/SKILL.md) — 核对远端候选与测试证据，在独立本地工作树取回开发结果.


- [project-knowledge](project-knowledge/SKILL.md) — 独立初始化项目知识、复核假设或更新产品阶段。按[项目激活策略](#installation-policy)从本仓固定提交直接选用 `skills/project-knowledge/SKILL.md` 单文件包，保留 [LICENSE](../LICENSE)。如需[核对条目](../tools/environment/project-knowledge.md)，从同一提交运行只读工具。未加入默认 Profile。
- [setup-aiwb](setup-aiwb/SKILL.md) — compose with upstream `setup-matt-pocock-skills` for the tracker, triage and Domain Docs baseline, then configure and verify project context for clients and worktrees, derive error/observability conventions and maintain integration-test guides.

- [deliver-spec](deliver-spec/SKILL.md) — plan, implement, review and verify a spec; see its [project activation and usage guide](../workflows/implement-batch.md).
- [test-design](test-design/SKILL.md) — 独立测试设计与质量审查；从需求、旧合同和真实入口补齐断言、数据与证据边界。
- [self-test-report](self-test-report/SKILL.md) — 自测报告编写、更新与证据审查；独立使用或由 deliver-spec 引用，复用同一验收记录。
- [handoff](matt-pocock-skills.md#handoff) — 显式调用 `/handoff`，按下一会话的重点生成交接文档。
- [retro](matt-pocock-skills.md#retro) — 显式复盘困难的开发会话，提出有证据的环境改进。
- [writing-for-agents](matt-pocock-skills.md#writing-for-agents) — 编写和调整 Skill、`AGENTS.md` 等给 agent 读的文档。
- [writing-docs](writing-docs/SKILL.md) — 技术文档写作与增量编辑；专用 Skill 复用结构保留、语言与改后核验约定，引用上游 `writing-for-agents`。
- [cc-dispatch](cc-dispatch/SKILL.md) — 跨目录派发 Claude Code 后台会话；续跑前核验 session 归属，配置与凭据从本地文件读取。

- [steelman-grill](steelman-grill/SKILL.md) — managed first-party Skill; requires upstream `grilling`.
- [viral-clip-doctrine](viral-clip-doctrine/SKILL.md) — 抖音投流爆款剪辑的方案层管线（钩子—气口—指派—收敛—包装—合规），不预设执行工具。
- [Science Explainer Video](science-explainer-video.md) — 个人原创科普视频技能包；含科学核验、短视频分镜、代码动画、FFmpeg 合成与依赖检查，按项目启用。
- [Source records](sources.lock.json) — includes explicitly unverified upstream entries; not a complete dependency lock.
- [MemoryNexus task memory](memorynexus.md) — optional upstream daily task entry; fixed source delivery and project/client acceptance remain required.
- [MemoryNexus 读/记入口](memorynexus-task-entry/SKILL.md) — 按本机任务名称定位，复用上游绑定读写；同名先选，个人目录不入 Git。
- [Archify](archify.md) — upstream-owned typed, explorable diagrams; existing local installation.
- [Diagram Design](diagram-design.md) — opt-in trial for additional diagram types and document figures.
- [Anthropic Skills](anthropic-skills.md)
- [mattpocock/skills](matt-pocock-skills.md)
- [Anatomy](anatomy.md) — upstream open skill; explorable 3D cutaway models and narrated explainers; installed to DoubaoWork, discovery pending.

## Distributable instruction packs

- [Engineering principles](engineering-principles/README.md) — canonical generic rules consumed at a fixed commit by downstream; not an automatically invoked Skill.
