# Orca handoff for milestone-ux

Read this file, [plan-ux.md](plan-ux.md), [todo-ux.md](todo-ux.md) and [AGENTS.md](../AGENTS.md). The other plans are earlier work. The owner approved the local implementation, seven reusable lanes, and unattended dispatch.

## Run and models

- The local Orca run ID, initial integration SHA and lane mappings are under `ux` in `.orca/state.json`. Read them before acting. The integration worktree is `C:/Users/abaza/orca/workspaces/roleward/milestone-ux` on `milestone-ux`, branched from `6415e62b788f8dd229b3e4cde5a8d6923daf0059` on `milestone-learning-revamp`.
- The coordinator uses Pi with `opencode-go/deepseek-v4.1-flash` at effort `max`. Use Pi with the same model at effort `high` for every worker. Preflight verified 1M context, 384K max output and thinking support on this host. Recheck with `pi --list-models 'opencode-go/deepseek-v4.1-flash'` before waves or after a terminal/provider failure. Preserve the requested model and effort.
- Bind coordination in PowerShell using `orca orchestration run-use --environment local --id $uxRunId --json`, check success, then issue the command in the same invocation. Also pass `--run $uxRunId` where supported. Read mail with `orca orchestration check --run $uxRunId --terminal $env:ORCA_TERMINAL_HANDLE --json`; recover consumed mail via `inbox`.
- The product live-provider and search budget is zero. Use synthetic fixtures, scripted responses and local offline verification.

## Lanes

The launcher discovered idle candidates from Git worktrees and Orca worker accounting. Six prior milestone lanes were reusable. The next clean, merged, idle candidate replaces the dirty prior lane. The owner's seven-lane instruction applies to this run. All paths below are under `C:/Users/abaza/orca/workspaces/roleward/`.

| Lane | Existing directory | Existing branch at preflight | Create new local branch |
| --- | --- | --- | --- |
| A | barramundi | abaza121/barramundi | ux-a |
| B | blobfish | lr-f | ux-b |
| C | comber | lr-d | ux-c |
| D | oystercatcher | lr-a | ux-d |
| E | sandworm | lr-e | ux-e |
| F | skate | lr-c | ux-f |
| G | terrapin | lr-b | ux-g |

Exclude the integration checkout, the original checkout, dirty `prawn` and `journey-eval`, unmerged `eelgrass`, and unrelated spare worktrees. There is no adopted dispatch. Recheck worktree cleanliness, ancestry and active worker records immediately before reuse. For each usable worktree create the new branch in place from the committed integration head with `git -C $uxLanePath switch -c $uxLaneBranch $uxIntegrationHead`. Preserve the old branch and commits. If a mapped lane becomes unusable, record it and apply the same checks to the next idle, clean, merged spare before assigning it. One card per lane, no workers in the integration worktree.

## First actions

1. Confirm the bound run, current local head and clean integration tree. Check dependencies in each existing checkout; use normal pinned install commands with local caches where possible. The integration checkout was created with setup skipped. Avoid sharing mutable dependency directories or stopping someone else's service.
2. Confirm the seven existing worktrees as above. Create and dispatch ready cards UX-01 through UX-07 to lanes A–G. All seven are independent. Apps may start workers as terminals or chats according to local settings. Use supervised worker receipts and `worker-read`.
3. Store one settled spec under `.orca/specs/ux/` per dispatch, with the task scope, starting SHA, file allowlist, commands and expected outcomes. Include the instruction “Your first action is a tool call that writes the first task file. Commit only your changes and report the SHA.” Use the named task dependencies and their real Orca IDs. For an existing worktree, pass its exact selector.

```powershell
orca orchestration worker-start --environment local --run $uxRunId --task $uxTaskId --worktree "path:$uxLanePath" --agent pi --model 'opencode-go/deepseek-v4.1-flash' --effort high --json
```

## Verification and unattended operation

- When a worker reports back, check its exact commit paths against the allowlist. Verify in the integration checkout before closing a card. Merge with a descriptive imperative subject and `--no-ff`; run focused acceptance and affected gates. Record worker/merge SHAs, commands and output in `.orca/state.json` and [todo-ux.md](todo-ux.md). Run backend and affected frontend integration gates at wave close. Use one integration browser process at a time because it binds port 5173. Write factual evidence and keep failures visible.
- Dispatch ready cards as soon as their prerequisites pass. A red gate goes to the lane that caused it for a bounded repair. Preserve previous work and authoritative state, commit only explicit paths, do not weaken tests, and do not hand-edit generated assets. Keep the run local.
- Never wait for an owner reply. Put the question, card ID, options, recommendation, action taken and reversibility in `.orca/owner-questions.md`, then take the reversible recommendation. Park a card if progress requires destroying another person's work, publishing an irreversible contract, exceeding the approved budget, or widening the approved scope. Give the lane another ready card. If a tool or provider fails, check bounded output, recover or reassess within the same settings and continue independent cards. End only when all cards are accounted for or every remaining card is parked with a concrete finding.
- Prefer event-driven dispatch and worker messages. Check a worker that ended silently for commits before retrying. If a stopped dispatch fences a card, stop that dispatch, mark the task ready and then start it again. A retry of an actual failure uses its recorded dispatch ID.

## Handover at half context

At every wave close update `.orca/handoff-ux.md`. At 50% of the context window, or about forty substantive turns if the indicator is unavailable, record the current run, lane branches and SHAs, in-flight dispatch IDs, merged and parked cards, questions, ready cards and lessons. Flush `.orca/state.json`. Launch a successor on the same integration checkout with Pi, `opencode-go/deepseek-v4.1-flash`, effort `max`, and a prompt to read this file and the live handoff and continue the same run. End the prior coordinator turn without starting duplicate work.
