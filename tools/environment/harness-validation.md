# Kimi and MiniMax: project loading and worktrees

Domain: coding, ops

This procedure verifies a selected client's actual loading behavior. Active work and
remaining acceptance items belong to [issue #153](https://github.com/blackfaced/ai-workbench/issues/153).

## Prepare the checkout before opening the client

Select the exact repository or worktree root as the client's workspace. Prepare
project Skills from fixed source revisions using the [installation policy](../../skills/README.md#installation-policy),
preserving complete metadata and referenced resources. Global discovery does not
prove a project-local package or its dependencies are available.

Keep team rules under their existing owner. The installed `setup-aiwb-context`
renderer supports Codex and Trae. Kimi and MiniMax can consume root `AGENTS.md`
and project Skills through their own workspace loaders.

## Observed on the home Mac

| Client and condition | Native evidence |
| --- | --- |
| Kimi Code 2.5.2, fresh task (2026-11-29) | The session's `agents/main/wire.jsonl` contained the root rule marker and project Skill name in `profile.bind.systemPrompt`. A real Git worktree received its own marker. The no-tool replies reproduced the expected markers and Skill names. The unrelated checkout's bound prompt contained neither fixture value. |
| MiniMax Code 3.1.19, package prepared before opening (2026-11-29) | The session's `llm-call.json` contained the rule marker and Skill in `systemPrompt`. An independently opened Git worktree received its own rule marker and its checked-out Skill. |
| MiniMax Code 3.1.19, package added after the first turn (2026-11-29) | The first turn's system prompt omitted the Skill. On the next turn of the same conversation, the runtime appended a `skill-availability-update` outside the user's typed text. A fresh conversation at the same path included the Skill in its initial system prompt. |
| MiniMax Code 3.1.19, package removed (2026-12-01) | A fresh conversation kept the workspace rule and omitted the Skill. The check removed only the fixture and opened the next conversation in the same directory without the **刷新** control in **插件・技能**; the Skill was already absent in that session's native `systemPrompt`, so the manual refresh is not required for a fresh conversation. |

The earlier Kimi 0.41.0 and MiniMax 3.1.6 checks covered preinstalled packages.
Late-added roots were missing in earlier MiniMax trials. The 3.1.19 result applies
to the local GUI and the tested directory layout. Use a fresh task or inspect the
next turn's native update before restarting any client.

## Verify presence and absence

1. Use a disposable worktree from a recorded commit. Preserve the primary checkout's
   status and instruction-file digest. Avoid application databases and deployments.
2. Prepare a uniquely named, valid project Skill before starting the client.
   Append a harmless random marker to the disposable worktree's instructions.
3. Start a fresh client at that exact root. Inspect its native catalog and saved
   startup context. Kimi ACP advertises command names; MiniMax's saved model-call
   context records the injected catalog. Neither alone proves Skill execution.
4. Ask a bounded, read-only model probe to report the already loaded marker and
   Skill names without tools. Keep the marker value out of the user prompt. Compare
   the response with native input and tool-execution records.
5. Run an empty-directory control: global Skills may remain visible, while the
   project marker and project Skill must be absent. Remove the owned probe and
   verify another fresh session no longer receives it. For a removal check, delete
   only the probe and open the next conversation in the same directory before using
   any refresh control, so the observation separates the removal from the refresh.
6. Record client version, source identity, exact workspace, observed and unverified
   results in the local evidence receipt. Publish only a sanitized summary. Restore
   owned fixtures and remove clean temporary worktrees.

An authentication error is a failed probe, not an empty Skill inventory. Repair
login through the client's normal flow and rerun the affected cases. Preserve the
first failure. Keep native worktree creation, untracked configuration provisioning,
Botmux startup and full `setup-aiwb` onboarding as separate acceptance items.
