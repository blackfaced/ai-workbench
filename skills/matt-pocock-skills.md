# mattpocock/skills

- Type: skill collection
- Domain: coding
- Source: https://github.com/mattpocock/skills
- Status: optional upstream reference
- Use when: adding practical engineering skills for agent workflows, especially grilling, triage, domain modeling, and issue-driven development.

## Notes

Good reference for small, composable skills that keep the user in control of the process.
Review and select individual Skills, pin their upstream revision and activate only the intended projects/clients, directly or through an optional workspace manager. Follow the [installation policy](README.md#installation-policy); no all-Skills or user-global install is recommended. The environment tool records upstream ownership and does not install this collection. `setup-aiwb` includes a [standalone preparation and verification path](setup-aiwb/references/matt-project-baseline.md) for its selected dependency.

### Selected source handoff

The selected source revision is `5863806dd4e15c63174bee4e7515a4256792ecfa`. It covers `skills/productivity/grilling/` and the engineering packages `to-tickets`, `code-review`, `implement`, `diagnosing-bugs` and `pr`. The final three have the same Git trees as at the previous pin, `49dd158`. Keep each selected package's resources and the upstream license. The revised ticket writer uses the project's tracker instructions to attach child tickets and set blocking relationships.

`setup-matt-pocock-skills` uses the `GLOSSARY.md` and `GLOSSARY-MAP.md` convention at the fixed source revision in the source records. Reuse the project’s tracker, triage labels, and ADR locations when migrating its glossary. [Fixed source records](sources.lock.json) · [Upstream naming change](https://github.com/mattpocock/skills/commit/d80fa0f4ebe0c5714af0adf8670336065233ecc6)

### handoff

In Claude Code, type `/handoff [focus for the next session]`. The optional text guides a dated handoff document in the OS temporary directory. Keep the upstream argument hint, `disable-model-invocation: true` and the companion `agents/openai.yaml` intact.

Use the individual `handoff` [source record](sources.lock.json). To upgrade, review the package diff and license, then refresh only this record's full commit, subtree ID and resource list. Leave the collection pin unchanged.

From the AIWB root, check the selected project's discovery entry. For an existing user installation, pass its actual entry instead. The check follows the entry link and exits nonzero for missing, edited or extra files and executable-bit changes.

```sh
python3 -B tools/environment/check_upstream_skill.py handoff "$project_root/.claude/skills/handoff"
```

For a first install or an update, set `upstream` to a local Git clone of `mattpocock/skills` containing the pinned commit. Prepare only this package and its license in a private directory with Git, jq and Python 3.

```sh
(
  set -eu
  umask 077
  export GIT_NO_REPLACE_OBJECTS=1
  pin=$(jq -ec '.skills[] | select(.name == "handoff")' skills/sources.lock.json)
  rev=$(echo "$pin" | jq -r .revision)
  tree="$rev:$(echo "$pin" | jq -r .source_path)"
  test "$(git -C "$upstream" rev-parse "$tree")" = "$(echo "$pin" | jq -r .tree_digest)"
  stage=$(mktemp -d)
  git -C "$upstream" archive --prefix=handoff/ --output="$stage/package.tar" "$tree"
  tar -xf "$stage/package.tar" -C "$stage"
  git -C "$upstream" show "$rev:LICENSE" > "$stage/LICENSE"
  python3 -B tools/environment/check_upstream_skill.py handoff "$stage/handoff"
)
```

- Reuse a matching entry. For a missing project entry, place the verified `handoff/` directory at the checked path and retain the license in the project's third-party notices.
- For an update, verify the old tree against the owner's record, back up the package and record, then use the same owner to replace only that package and refresh its digest. Stop on an unowned entry, dangling link or local edits.
- Recheck the discovery path and confirm one `/handoff` in a fresh Claude Code session. Roll back only while the new tree still matches, restoring the previous package and its record together.

### retro

Use `/retro` in Claude Code or `$retro` in Codex and name the session you want reviewed. It proposes evidence-backed improvements to the agent's working environment for you to select. [Upstream guide](https://www.aihero.dev/skills-retro) · [Optional follow-up in deliver-spec](deliver-spec/SKILL.md#optional-session-retrospective)

### writing-for-agents

Use `/writing-for-agents` in Claude Code or `$writing-for-agents` in Codex when writing or revising a Skill, `AGENTS.md`, or another document agents read. `retro` also calls this Skill for its writing guidance.

For project activation, use the complete packages from the fixed source records. Reuse an existing enabled entry if its package tree matches the pin. Place a missing package under `.claude/skills/<name>/` for Claude Code or `.agents/skills/<name>/` for Codex and verify both entries in the target checkout's Skill picker. [Fixed source records](sources.lock.json) · [Claude Code Skill locations](https://code.claude.com/docs/en/skills)
