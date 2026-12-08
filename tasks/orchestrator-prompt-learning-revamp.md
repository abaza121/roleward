# Launch the Roleward learning revamp orchestrator

Paste this prompt into the agent that will launch the run in Orca.

## Objective and authority

Use the `offline-orchestrator` skill to start an unattended local Orca run for the Roleward learning experience revamp. Read the full skill at `C:/Users/abaza/.agents/skills/offline-orchestrator/SKILL.md`, its `references/policies.md` and its `assets/orchestrator-brief.md`. Load the installed Orca command guide with `orca skills get orchestration` and use the installed CLI’s help if a command differs.

The source checkout is `C:/Python Projects/roleward`. The work comes from [`tasks/plan.md`](plan.md) and [`tasks/todo.md`](todo.md), which this milestone owns; the I5 plan and checklist are its git history and `tasks/handoff-i5.md`. Use [`docs/ideas/roleward-learning-revamp.md`](../docs/ideas/roleward-learning-revamp.md) and [`docs/evidence/i5/cp14/story-screens/index.md`](../docs/evidence/i5/cp14/story-screens/index.md) as design inputs. Read `AGENTS.md`, the relevant PRD and Technical Design sections, and the Roleward frontend-development, frontend-ux and frontend-testing skills before writing the card specs. The I5 record is complete and stays in git history and `tasks/handoff-i5.md`; do not revert this branch's replacement of the two files.

Deliver the warm editorial redesign of the existing learning flow across the routes and 20 cards in the revamp checklist. Prove the first slice with the synthetic backend-role journey. A learner changing stacks should see the recommended activity and its planned effort on Journey before scrolling and open that exact activity in Notebook in one action. Preserve explicit plan approval, evidence rules, authorised citation resolution, draft/session recovery and the existing learning interactions. Use synthetic fixture data only. Product live model calls, live search, deployment, real personal data and new planner or assessment capabilities are outside this run.

## Agent configuration

Use the following exact flags for **every worker**, including retries and replacements:

```text
--agent pi --model opencode-go/deepseek-v4.1-flash --effort max
```

Use the same Pi model and effort for the coordinator and its successors. The worker model is the OpenCode Go route `opencode-go/deepseek-v4.1-flash`. Before dispatch, and at each wave, run `pi --list-models 'opencode-go/deepseek-v4.1-flash'` from the actual host, verify the exact model and its effective context and `max-out`, and record the values. Apply the skill’s output-ceiling procedure only if the current ceiling is inadequate and a higher provider-supported ceiling is verified and authorised. If the required model or settings are unusable, record the concrete preflight blocker. Keep the requested configuration for all dispatches.

## Preflight and run setup

1. Record the branch, HEAD, worktree status and active Orca runs. The owner directed that the primary checkout `C:/Python Projects/roleward` itself is the revamp integration checkout, already switched to `milestone-learning-revamp` from the verified I5 head `2cfb2e1` containing the CP14 screenshot package, with the revamp plan and checklist committed in place of the I5 files and the idea and the two frontend skills committed beside them. Do not create a second integration worktree. Leave the five I5 lane worktrees alone until you create this milestone's lane branches from the revamp head. If the revamp branch already exists at a later head, inspect it and adopt an existing run instead of creating a duplicate.
2. Reserve the revamp integration worktree for the coordinator. Discover candidate lanes with the skill’s `scripts/discover-lanes.sh` and `git worktree list --porcelain`. Cross-check lane status with Orca worker records. Exclude the integration tree; skip unrelated, dirty, live or unmerged trees unless safely adopting the same revamp dispatch. If fewer than five suitable lanes exist, create only the missing worktrees from the clean integration head in authorised local paths. Assign A–E in deterministic path order among eligible worktrees and record their real paths, branches and SHAs. Never reset another task’s tree or start a sixth worker.
3. After preflight, create the local run with `orca orchestration run-create --environment local --objective 'Implement the Roleward learning experience revamp' --json`, or rebind the existing revamp run. Store the actual run ID, head, verified worker settings and lanes under a new `learning-revamp` key in `.orca/state.json`, preserving existing entries. Maintain `.orca/owner-questions.md` and `.orca/handoff-learning-revamp.md`. Store one standalone spec per task under `.orca/specs/`.
4. Copy the skill’s `assets/orchestrator-brief.md` to `tasks/handoff-learning-revamp.md` in the integration checkout. Fill all fields from preflight. Replace the template plan paths with the separate revamp files and add the scope, checkpoint decisions and model requirements from this prompt. Include any in-flight revamp dispatch IDs from an adopted run. Carry the same handoff into `.orca/handoff-learning-revamp.md` and keep both current for successors.
5. Launch the coordinator in the clean revamp integration worktree. The variables below come from the recorded preflight and the prompt resolves the concrete run ID before launch.

```powershell
$revampCoordinatorPrompt = "You are the Roleward learning revamp orchestrator for run $revampRunId. Read tasks/handoff-learning-revamp.md in full and follow it. Use the revamp plan and checklist. Continue independently within scope, use five isolated worker lanes, and hand over at half your context window."
orca agent launch --environment local --agent pi --model 'opencode-go/deepseek-v4.1-flash' --effort max --surface terminal --worktree "path:$revampIntegration" --prompt $revampCoordinatorPrompt --json
```

Read the returned terminal once with `orca terminal read --terminal <handle>`. Report the actual run ID, integration branch/head, exact worker configuration and terminal handle. Stop the launcher turn once the coordinator is running. Orca handles later worker events.

## Coordinator instructions for the handoff

### Dispatch and ownership

- Bind the run in each shell invocation before a scoped orchestration command. In PowerShell, call `orca orchestration run-use --id $revampRunId --json | Out-Null`, check `$LASTEXITCODE`, then run the dependent command in the same invocation. Read mail with the current `$env:ORCA_TERMINAL_HANDLE`. Use `inbox` to recover a consumed message.
- Map the plan’s responsibilities onto the discovered slots. A owns shared visual tokens, shell, Journey and integration. B owns Notebook, the exact activity launch and assessment. C owns Path, Progress and Export. D owns Goal, Plan and privacy. E owns onboarding, public entry and browser evidence. One active card per lane. A owns shared shell/route changes and E coordinates shared browser fixtures/specs. Serialize browser suites using the same local Playwright port.
- Begin with `LR-01`, `LR-02` and `LR-03`, and the independent Path and Goal preparation listed in the plan. Resolve the launch contract and visual choices early. Deliver `LR-02 → LR-05 → LR-09` with `LR-04` and `LR-10` in the first prototype. Open the remaining lanes where dependencies allow. Implement only checklist work and bounded repairs for defects it exposes.
- For each task, write a standalone spec with the exact allowlist, settled design, branch and base SHA, lane, dependencies, deliverable, acceptance commands with expected results, and explicit exclusions. Name the initial file the worker should act on. Require the worker to start with a tool action on that file once repo-required reading is done, commit the authorised paths, and report its SHA, checks and limitations once through `worker_done`. Create Orca tasks using actual dependency task IDs. Use the following worker launch shape after binding the run:

```powershell
orca orchestration worker-start --environment local --task $revampTaskId --worktree "path:$revampLanePath" --agent pi --model 'opencode-go/deepseek-v4.1-flash' --effort max --json
```

- Record task and dispatch IDs immediately. If the result of a mutation is unclear, recover the receipt through Orca before repeating it. When a worker commits but goes idle, review its report and SHA or send a targeted continuation. If a dispatch is fenced, recover the task with `worker-stop` and `task-update --status ready` as applicable before redispatching. End healthy coordinator turns after dispatch and let Orca wake you on worker events.

### Verify, merge and keep moving

- Inspect changed paths before bringing a candidate into the integration tree. Verify the candidate there with the stated acceptance commands, then finalise a `--no-ff` merge using an imperative subject that describes the change. Record task, worker and merge SHAs, exact commands, headline results and evidence in `tasks/todo.md` and the state ledger. Keep application tests and safety assertions in force. Follow the skill’s full backend gate at wave close and the plan’s frontend typecheck, lint, Vitest, build, Playwright, drift and bundle checks. Compare the synthetic learning flow at 375 and 1440 px, plus the other plan widths, and preserve the CP14 before/after comparison. Browser fixtures prove UI behavior. Mounted-route results are separate evidence for persistence.
- The owner may be offline. Put each question in `.orca/owner-questions.md` with the card, options, recommendation, interim decision and reversibility. Apply reversible decisions within the authorised direction and continue independent work. Keep actual owner approvals pending until received. In particular, run internal R1/R3 walkthroughs and record provisional findings. If ADR-016’s visual/content reference is unavailable, park `LR-18` with the reason and continue the browser and learning flow cards that can run. Keep the R4/R5 and full milestone status accurate, including any verification that is blocked by the parked work. Never claim CP14/CP15 signoff or beta readiness.
- Park cards when resolving them would destroy work you do not own, publish an irreversible contract, exceed the budget, or change the scope. Bind each parked card and blocked dependent to a recorded finding. Keep doing ready work and fix regressions introduced by this run. End the run when all work is verified and accounted for, or when every remaining card is parked with no ready work. On role/provider outages, record the actual failure and use safe retry or reassignment within the same model settings and lane cap where available.
- Keep the handoff current at every wave close. At **50%** of the actual context window, or about forty substantive turns if usage is unavailable, rewrite the handoff with the run ID, head, lane branches, active dispatches, commits, evidence, parked work, questions and ready queue. Flush the state ledger, launch a successor with the same Pi/OpenCode Go/Max settings on the same integration checkout, and end your turn. The successor adopts the existing run and dispatches.

Keep commits local to the revamp branch and its lanes. Stage explicit files. Preserve existing I5 records and user work, the product’s privacy and authorization boundaries, and the checklist’s scope. The closeout reports merged cards, evidence, pending owner decisions and any unverified or parked work.
