# Matt project baseline dependency

`setup-matt-pocock-skills` disables model invocation. Read the verified package by path. No workspace manager or activation registry is required.

## Choose the baseline

1. Use `<project-root>/.agents/skills/setup-matt-pocock-skills/SKILL.md` when the project entry exists. The verifier accepts the current pin and the previous reviewed project pin. A broken link, incomplete package or unrecognized tree blocks setup. Preserve it for the project owner.
2. Only when the project entry is absent, check `~/.agents/skills/setup-matt-pocock-skills/SKILL.md` against the current pin. A fresh checkout can use this package without writing to the project.

Resolve each worktree independently. Never search other checkouts or client directories. An entry may be a copy or a link to a fixed vendor release. Keep project links out of user discovery directories.

## Verify without a manager

Run the bundled [read-only verifier](../scripts/verify_matt_baseline.py), using the exact checkout root as `--project`. Resolve the script relative to this Skill's own directory, not the target project's cwd:

```sh
python3 "$setup_skill_dir/scripts/verify_matt_baseline.py" --project "$project_root"
```

On PASS, use `scope`, `source` and `resolved_package` to identify the selected directory and exact upstream revision. The script checks the complete Git tree including names, bytes and executable modes. It does not write files, fetch sources, load client sessions or grant ownership for later updates.

For the current pin, the package contains `SKILL.md`, `agents/openai.yaml`, `domain.md`, `issue-tracker-github.md`, `issue-tracker-gitlab.md`, `issue-tracker-local.md` and `triage-labels.md`. Preserve upstream metadata and relative resources unchanged. A package name or equality with an unverified global copy does not establish identity; a match to the pinned upstream Git tree does. Existing manager records may supplement this check but their absence is not a failure.

## Prepare a missing package directly

If both entries are missing, use ordinary Git and the fixed source identity from the verifier. Prepare a project entry when project writes are authorized. Prepare the shared entry only with explicit global installation authority.

1. Obtain that commit from the stated upstream repository into a fresh staging checkout, or reuse an explicitly selected checkout containing that object. Confirm `git rev-parse '<commit>:<source-path>'` equals the pinned tree. Do not use an unversioned download or search global Skill copies.
2. Export exactly the package subtree with `git archive '<commit>:<source-path>'`; retain upstream license/attribution beside the vendor checkout or in the project's existing third-party notices, outside the hashed package. Keep the upstream body external to AIWB's maintained sources.
3. Place the complete package at the authorized entry. Check with `lexists` before writing. Preserve existing files, links and edits. Use the existing owner's update and recovery procedure. For a direct first install, retain the commit, package path and verification output. Rollback removes only newly created, still-matching entries.
4. Run the verifier again, then read `SKILL.md` and its selected references from the verified location. On repeat setup, a valid package needs no write, fetch or registry migration.

With read-only authority, show the missing package and this bounded preparation plan without writing. Network failure, damaged content or an unsupported target remains a concrete dependency gap; only baseline-dependent setup stops. Continue independent guide-only work and keep global installations untouched. Do not create another installer, manifest service or manager-selection step.

## Use the baseline

Follow the upstream exploration, recommendation and confirmation steps within the user's scope. Migrate legacy `CONTEXT.md` or `CONTEXT-MAP.md` files only when they are domain glossaries. Preserve glossary text and ADR locations and update affected links. Keep all setup outputs in the target project. Report the selected scope, path, verified source and whether the baseline was reused or updated. Client discovery and model behavior require separate evidence.
