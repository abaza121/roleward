# I2–I4 handoff — state, gates and first actions

Written 2026-12-05 for milestone `milestone-i2-i4`. This is the active handoff; the I1 handoff is
historical. Read it with [plan](plan.md), [task list](todo.md), [orchestration brief](orchestrator-prompt.md),
[backlog status](../docs/backlog-status.md), [decision index](../docs/decisions/index.md) and
[.orca/state.json](../.orca/state.json).

## Where things stand

- Branch `milestone-i2-i4`, integration worktree `C:/Python Projects/roleward`, head `6305ba9`
  (the plan/task-list commit on top of the I1 tip `d22ec41`). Tree clean.
- I1 is closed at CP10: [CP10 record](../docs/evidence/i1/cp10/README.md); the owner signed CP9 and
  CP10 and closed the I1 plan/todo. There is no I1 carry-over.
- The active plan and task list are the combined I2–I4 plan: I2 planning, I3 teaching, I4 evidence,
  the S3/S4/S5 P0 web rows, local journey and account deletion, the Deploy live model and the free
  search path. P1 is included as wave 6 after CP13; breadth is wave 7.
- **CP11 evidence is assembled and awaiting the owner's signature:** [CP11 pack](../docs/evidence/i2/cp11/README.md).
  The baseline is green, the run is bound and the four lanes are synced; **no worker is dispatched**
  until the sign-off block carries the owner's decision.
- Owner decisions: O-1 I1 CP10 before I2 (done); O-2 all P0 + P1 after CP13; O-3 Deploy/GLM 5.3 Flash
  with a **$30** live-model cap; O-4 full local journey/account deletion and export rights; O-5 full
  streaming/evidence; O-6 continuous run, no morning cutoff; O-7 free search default, Brave optional.
- Seed corpus, async fixtures and the fixture search adapter are in place from I0/I1. The live model
  adapter, search providers, extractor, spend ledger and new operations are not.

## Credentials and budgets

- `DEPLOY_API_KEY` is present in the process environment. Endpoint
  `https://api-cdn.deploy.com/api/v1`; model `zai-org/glm-5.3-flash`; key mapped to
  `ROLEWARD_LLM_API_KEY` at process start. Never commit, echo or log it; do not run the shell with
  `set -x` around it.
- Live model cap: **$30 USD** total (`ROLEWARD_LIVE_BUDGET_USD=30`), shared by smoke, prompt
  optimization and any live regression. Offline work continues after the cap.
- Search: free default needs no key (Microsoft Learn, MDN, Wikipedia, Stack Exchange). Brave is
  optional with `BRAVE_API_KEY`/`ROLEWARD_SEARCH_API_KEY`; no Brave key is present now. Search has
  request caps, not a USD cap. No arbitrary open-web scraping, headless browser or full-text reuse.
- Synthetic data only. No real CV, job advert, account or learner content.

## Orca

- Four lanes, one worker each, model `opencode-go/deepseek-v4.1-flash`, effort `max`:
  A `oystercatcher` (planning), B `terrapin` (sources/search), C `skate` (teaching), D `comber`
  (evidence/live).
- Integration checkout reserved for the orchestrator. Do not create a fifth lane.
- At the transition, A and D were ancestors of the integration head; B and C carried one lane-side
  I1 merge each and no lane-only path, so all four were synced to `6305ba9` after a clean-tree check
  and a `refs/backup/i2-lane-<name>-<sha>` backup ref. All four now report `6305ba9` with an empty
  `git diff --stat milestone-i2-i4`. Never reset a dirty lane.
- Orca run `run_b885cf08e710` ("Implement the approved Roleward I2–I4 plan") is created and bound,
  with zero tasks. It is recorded in `.orca/state.json` under `i2i4`.

## First actions

Done at CP11: branch/head/CP10 confirmed, full backend and frontend baseline recorded, Orca run
created and bound, four lanes synced, `docs/evidence/i2/cp11/` written.

Remaining:

1. Owner signs CP11. No dispatch before it.
2. X.01 as orchestrator work: reconcile the I1 ledger, repair the F-15/F-16 merge fragments in
   `docs/backlog-status.md`, confirm CLEANUP-I1 is merged (`251bd7f`).
3. Dispatch wave 0 in dependency order: X.03→X.04→X.05 on A, X.06 on B, X.07 on C, X.08→X.09→
   LIVE.01/LIVE.02 on D. Merge contracts and migration before dependents.
4. At Internal 0 run the full backend gate and dispatch wave 1.

## Known risks and reminders

- The active plan is large: 69 estimated cards, about 69 agent-hours, plus live/search/P1/breadth.
  The core target is a runnable vertical slice; do not claim breadth that was not merged.
- All P0/P1 rows, the 16 exit criteria, the live $30 ledger, the free search path and the P1
  continuation are in `tasks/plan.md` and `tasks/todo.md`.
- The I1 residual findings (candidate analysis read path, `GapAnalysis.evidence_refs`, gap span
  exactness, `resumable:false`, three seed provenance items, `uncertain` responsibility bullet) are
  carried into CP13 as residuals; do not silently close them.
- `tasks/todo.md` is the active list; check a card only after integration evidence.
