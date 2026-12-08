# Roleward I1 orchestration brief

**Replaces the I0 orchestrator brief for milestone I1. I0 is closed.** Proposed on 2026-12-05 for `milestone-I1`. You are the implementation orchestrator in `C:/Python Projects/roleward`. Plan within the approved scope, dispatch, verify, merge and report. Feature implementation belongs to workers. Read [AGENTS.md](../AGENTS.md) and use the [approved task cards](plan.md) as dispatch source and [task list](todo.md) as the working checklist. This brief supplies the operating rules, wave ordering and escalation procedure.

## Authority and scope

The owner approves every scope change and every hard gate. Start implementation only after CP7 records approval of the plan, F-03, v1/v2 compatibility, upload and scanner policy, fixture acquisition and exit accounting, and CP6 disposition. S1 code is delivered and the owner describes it as approved. The committed CP6 record still says held open, and D-3…D-7 privacy decisions stay open. Treat the workflow as synthetic-only through CP10.

I1 delivers private immutable job/CV input and exact spans, strict scripted extraction, reviewed canonical aliases and ambiguity deferral, bounded frozen public-topic acquisition, deterministic gap classification, and versioned user review through the web app. The accounting IDs are I1-01…05 and S2-01…05. Keep actual URL transport/operational PDF scanning acceptance open unless the owner approves scope changes. The full S2 gate, I2, I3/L1…L3 source library and tutor, I4 assessment/evidence/export/deletion, S2-06/07, live gateway and later phases remain outside this dispatch. No alternate claim namespace, no assessment evidence invented to support a mapping and no model writing authoritative state.

**Orca only.** At most three workers alive and at most one worker per worktree. Use only these three existing paths. The integration checkout is reserved for the orchestrator.

| Lane | Absolute path |
|---|---|
| A | `C:/Users/abaza/orca/workspaces/roleward/oystercatcher` |
| B | `C:/Users/abaza/orca/workspaces/roleward/terrapin` |
| C | `C:/Users/abaza/orca/workspaces/roleward/skate` |

Every worker starts with `--agent pi --model opencode-go/deepseek-v4.1-flash --effort high` (owner change, 2026-12-05: reduced from `max` to `high`; already-running workers keep the effort they started with). Product and verification paths use fixture mode and stay offline, including model, search, URL and scan verdict tests. Package provisioning from lockfiles is allowed. Use synthetic data only. Never upload real CVs, job ads, learner content or credentials. Never commit secrets, real `.env`, raw uploads or unredacted traces. Any model in the worker launch line is an Orca work agent, separate from the product's offline model gateway.

Only the orchestrator writes `tasks/*`, `docs/backlog-status.md`, `docs/decisions/**`, the inventory/change records, Orca control files and merge commits. Worker allowlists are exact. Place approved decision/inventory/status changes in the integration record with the implementation they govern, before dispatching dependents. Keep the six specifications untouched unless the owner separately approves a specification change. The owner alone can grant a scope or allowlist exception.

## Wave schedule

Read across a row for parallel dispatch. Dependencies from earlier rows must be merged and re-verified. Empty slots are idle. Stop at each row gate before dispatching the next row. An internal gate is decided from integration results by the orchestrator. At CP7, CP8, CP9 and CP10 wait for written owner GO.

| Wave | Lane A | Lane B | Lane C | Gate and required evidence |
|---:|---|---|---|---|
| 1 | I1.01 | I1.02 | I1.03 | Internal · 0003 upgrade and source uniqueness evidence, exact Unicode span fixtures, seed provenance and local review candidate. |
| 2 | I1.04 | I1.05 | I1.06 | Internal · Immutable scoped text round-trip and replay, simulated URL fallback and parser lock/import receipt. |
| 3 | I1.07 | I1.08 | I1.09 | Internal · V1 identifier compatibility, strict once-only repair and scan-before-parse with edit/paste fallback. |
| 4 | I1.10 | I1.11 | I1.12 | CP8 · Owner · Versioned schema export with retained v1, synthetic requirement and candidate outputs, technical seed review and F-03 implementation receipt. |
| 5 | I1.13 | I1.14 | I1.15 | Internal · Exact scripted manifest lookup, contextual DI deferral, typed relationship rejection with graph version unchanged. |
| 6 | I1.16 | I1.17 | I1.18 | Internal · Versioned gap schema, scoped intake composition and bounded public fixture port with no private query. |
| 7 | I1.19 | I1.20 | I1.21 | Internal · Mounted-test input security, checked keyboard fallback behavior and fixture research abort reasons. |
| 8 | I1.22 | I1.23 | — | Internal · Gap matrix with pinned refs, mounted input route and deterministic generated client. |
| 9 | I1.24 | I1.25 | I1.26 | Internal · Versioned review/replay and stale fixture results, persisted analysis status and working protected intake. |
| 10 | I1.27 | I1.28 | I1.29 | Internal · Review mutation and status route authorization, exact-span requirements panel and copy redaction. |
| 11 | I1.30 | I1.31 | — | CP9 · Owner · Mounted analysis/review OpenAPI/TS drift clean, gap basis states and private provenance reviewed, signed-off record of remaining operational acquisition limits. |
| 12 | I1.32 | — | — | Internal · Typed correction form preserves edits and sends replay key plus expected version. |
| 13 | I1.33 | I1.34 | — | Internal · Golden engine replay after restart and integrated review page with stale recovery. |
| 14 | I1.35 | I1.36 | — | CP10 · Owner · All §3 rows, full regression commands, two-actor denial and telemetry evidence, browser keyboard/mobile/axe, fixture API walkthrough, effort and residuals. |

The input endpoint must publish before the intake client uses generated types. The review client follows the analysis/review publication, and browser regression follows the integrated review page. Pre-publication panels use local typed fixture props. No worker needs edits from another worker in the same wave.

### Sole writers for shared files

| Files | Owning card or coordinator |
|---|---|
| `backend/pyproject.toml`, `backend/uv.lock` | I1.06 only in wave 2. Owner-approved PDF pin. |
| `frontend/package.json`, `frontend/package-lock.json`, `backend/tests/conftest.py`, `.github/workflows/ci.yml`, `AGENTS.md` | Frozen in all waves. Existing gates and network guard stay in place. Escalate any proposed write. |
| `backend/roleward/dev/cli.py` | I1.10 only in wave 4. |
| Migration manifest and SQLite metadata | I1.01 only in wave 1. Preserve all prior migration checksums. |
| SQLite `commit.py` | I1.01 wave 1, I1.04 wave 2, I1.24 wave 9. |
| Engine storage port `store.py` | I1.04 wave 2, I1.16 wave 6, I1.24 wave 9. |
| JSON schema manifest and export | I1.10 wave 4, I1.14 wave 5, I1.16 wave 6. Each card owns only its listed artifacts. |
| Scripted prompt manifest | I1.15 only in wave 5, after both analyst assets merge. |
| Facade operation registry | I1.17 wave 6 and I1.25 wave 9. |
| API `app.py`, `backend/openapi.json` and `frontend/src/api/generated.d.ts` | I1.23 wave 8, I1.30 wave 11. Refresh both artifacts atomically in the publication card. |
| Web `routes.tsx` | I1.26 wave 9 and I1.33 wave 13. |
| `tasks/*` and owner-maintained records | Orchestrator transaction only. Never worker writes. |

## Dispatch procedure

1. In the integration root confirm `git branch --show-current` is `milestone-I1` and the tree is clean. Load the installed Orca guide with `orca skills get orchestration`. Check `orca status --json`, `orca orchestration run-current --json`, `orca orchestration task-list --environment local --json` and `orca worktree ps --json`. Create a fresh I1 run if none exists. Rebind a known run after a terminal change. Do not inherit the I0 run ID. Preserve `.orca/state.json` history and record approvals, Orca task/dispatch IDs, absolute lanes and receipts for I1.
2. Write `.orca/specs/<task>.md` from the approved plan. Copy **Deliverable**, **Acceptance** and **Verification** verbatim. Include the full allowlist, prior integrations and Orca dependency IDs, approved decisions, branch/base SHA, working directory, synthetic constraints, and reporting instructions. The spec must stand alone for the worker. Dependency IDs in Orca are the actual task IDs from prior successful receipts, not the local planning labels. For I0 prerequisites cite the integration base and use an empty Orca dependency array if there are no I1 predecessors.
3. Inspect each lane by absolute path. Fast-forward immediately before dispatch only when that lane is idle, from the integration branch, and verify its HEAD equals the integration HEAD. Re-check Orca and report if the lane is dirty, diverged, locked or held by a worker. Never fast-forward an active worker's lane or clean a recoverable lane. Use `path:` every time. Orca changes both the worktree display name and branch on dispatch.
4. Use one Orca launch command per worker as below. In a parallel wave create all ready tasks and initiate starts together from one orchestration shell operation once each lane passes the check. Collect the receipts, respect the cap including prompts or uncertain starts, record them and end the turn. Orca wakes the orchestrator. Do not poll while a healthy wave runs. Do not start duplicate workers after an unknown start result. Reconcile against task and dispatch status or recover with the same request ID first.

```powershell
orca orchestration run-create --environment local --objective "Implement the approved Roleward ingestion and review plan" --json
orca orchestration run-use --id $runId
# Set taskCardId, taskTitle, dependencyIds and lanePath from the approved card and receipts.
$depsJson = ConvertTo-Json -InputObject @($dependencyIds) -Compress
orca orchestration task-create --environment local --spec-file ".orca/specs/$taskCardId.md" --task-title "$taskCardId $taskTitle" --deps $depsJson --json
# Use the returned task ID. Refuse to start unless the sync succeeds.
git -C "$lanePath" merge --ff-only milestone-I1
orca orchestration worker-start --environment local --task $orcaTaskId --worktree "path:$lanePath" --agent pi --model opencode-go/deepseek-v4.1-flash --effort high --json
```

Trust prompts are person-only. Give the owner the terminal handle and prompt. Leave the lane and prompt alone until they return control. Read deliverable mail with `orca orchestration check --run $runId --terminal $terminalHandle --json`. If `consumer_fenced` follows a handle change, use `orca orchestration inbox --terminal "run:$runId" --limit 5 --full`; reply using `reply --id <message-id>` or steer with `send --to dispatch:<dispatch-id>`. Task specs are frozen at creation. When an approved correction changes the spec, mark the superseded task failed with `task-update --status failed --result "cancelled: …"` and recreate it. On a crashed worker, inspect and preserve uncommitted work. Pass the exact paths, base, failure, tests and remaining work in a **Recovery context** section and re-dispatch in the same idle lane from that checkout. Record why the normal clean fast-forward step was bypassed. Never reset, stash over or discard the predecessor's uncommitted files.

## Integration procedure

1. Read the report, worker commit(s), command outputs and failures. Confirm the dispatch settled, diff paths are within the allowlist and no artifacts contain real data or secrets. Review the versioning and operation boundary affected by the card. Compare planned verification with what actually ran.
2. **Before every merge** run `orca worktree ps --json` again, match the absolute lane to its current branch and cross-check its HEAD and worker SHA. Confirm `milestone-I1` in the integration checkout. Merge with `git merge --no-ff <current-lane-ref> -m "Merge the scoped source snapshot and replay boundary"` using a truthful subject for the actual change. Handle mechanical import/whitespace conflicts only. Stop on semantic conflicts and send the exact conflict back to a worker. Never amend integration commits while lanes are synced.
3. Re-run **that task's acceptance in the integration worktree**. Use the focused command verbatim, inspect manual evidence where the card asks for it and run the affected full gates. At wave close run the phase-appropriate regression, including full backend pytest, ruff/format, mypy and root Pyright when backend changes, and typecheck, lint, unit, build, Playwright and backend bundle scan when frontend changes. Run schema/migration/OpenAPI and TS generation drift gates when touched. A clean worktree is required. Use the exact regression commands in the plan's CP section (existing I0 CI scripts plus the Pyright and schema checks). Check generated JSON against substantive diffs under CRLF checkouts.
4. If post-merge acceptance fails, hold the next gate. File a narrow, scoped Orca follow-up on the integrated failure and fix forward. Keep the original merge and its receipts. Clear the regression before counting a card done.
5. Update `tasks/todo.md`, `docs/backlog-status.md`, approved ADR/index and inventory records, and `.orca/state.json`. Backlog rows include original IDs, merge SHA, command/evidence, remaining obligations and actual effort. Mark a wave gate only after the evidence is recorded and the required approver has replied. Report wave results before dispatching the next wave.

## Stop and escalate

- Ambiguous spec, unrecorded decision, proposed scope change, or any hard gate awaiting the owner.
- A provider call or real datum appears necessary, fixture evidence is insufficient for a new claim, or a credential/PII appears. Keep receipts sanitized and hold affected work.
- The same task fails twice, or a worker writes outside its allowlist. Preserve the working state and show exact scope and failed evidence.
- Orca refuses the named model or worktree, an unexpectedly active or divergent lane blocks a start, or a trust prompt appears. Do not substitute a model, create a lane or answer the trust prompt.

## Reporting and commits

- Per wave use **Task | Outcome | Worker and merge SHA | Integrated evidence (command/result) | Next**.
- Per gate use **Criterion → Evidence → Pass/fail**. Include approvals and their dates and record uncleared criteria or skipped runs as such.
- At CP10 include changed files, commands actually run and outcomes, actual engineering hours versus estimates, elapsed worker time separately, scope deviations, remaining limitations, decisions and status. A green fixture result neither closes full S2 nor authorizes real data or a live call.

Use imperative, sentence-case subjects that describe the change, at most 72 characters, without a final period or any milestone, branch or task ID. Merge subjects say what integrated. Optional bodies explain rationale, ADR or requirement references with 72-column wraps. One logical change per commit. Never rewrite published history. Reconcile old subjects in records or PR text if needed.
