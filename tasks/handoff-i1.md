# I1 handoff — state, decisions and remaining work

Written 2026-12-05 for a fresh orchestrator. It replaces this conversation's context; read it with
[plan](plan.md), [todo](todo.md), [backlog status](../docs/backlog-status.md),
[`.orca/state.json`](../.orca/state.json) and the CP8/CP9 packs.

## Where things stand

- Branch `milestone-I1`, integration head `8a927ae` at the time of writing (plus whatever merges the
  incoming orchestrator finds). The tree is clean; the full backend suite and type/lint/schema gates
  were green at the last integration.
- Orca run `run_5455665ee918`, lane cap 4. Worker settings: `--agent pi --model
  opencode-go/deepseek-v4.1-flash --effort high` (owner reduced effort from `max`; running workers
  keep their start effort).
- Lanes: A `oystercatcher` (holds I1.33-pre2, idle), B `terrapin` (idle), C `skate` (holds I1.33,
  idle), D `comber` (running I1.34, `task_43cc0b84e545`).
- The four-spec rule: six specs untouched; worker allowlists exact; only the owner grants scope or
  allowlist exceptions. The owner approved the boundary-change test rule and several one-line
  exceptions; all are recorded in `docs/backlog-status.md` and the decision log.

## Done and merged (I1 cards)

| Card | Commit / merge | Note |
|---|---|---|
| I1.01–03 | `1278944`, `0c64750`, `307e9cc` | migration 0004, exact text/spans, canonical seed |
| I1.04–06 | `fe94a93`, `966a680`, `11feea0` | scoped ingestion, URL fixtures, pypdf 7.2.0 |
| I1.07–09 | `675db31`, `0a4baa6`, `e875e2b` | claim v2, extraction runner, PDF preview |
| I1.10–12 | `6f2b278`, `d5734aa`, `de96afe` | v2 claim schema, job/candidate analysts |
| I1.13–15 | `5a04514` (+`81e4353`), `bb6a668`, `2bca41d` | resolver, RelationV2, scripted assets |
| I1.16 | `fa5f174` (+`b0efba8` carry fix) | GapAnalysis v2, claim/gap registration |
| I1.17 | `394fb50` (+`60a07a0` lineage) | intake service, persisted preview lineage |
| I1.18–21 | `1df7c8f`, `139b50c`, `7b93490`, `e4bf33c` | topics, routes, intake fields, research |
| I1.22 | `f5d20d9` | gap policy, four bases |
| I1.23–26 | `078b8d1`, `76187d1`, `bffd7a9` | contract publication, review/analysis mounts, intake page |
| I1.27–29 | `f77344f`, `a03f873`, `a3fa22b` | review routes, analysis routes, requirements panel |
| I1.30–32 | `76187d1`, `b0efba8` fixes, `d01b0b4` | mounted contracts; CP9 fixes; correction form |
| I1.31 | `2b20432` | candidate mappings |
| I1.33-pre | `ae48f97` | gaps read, profile ref, start body |

CP7 and CP8 are recorded as passed (owner GO; owner is the seed reviewer and accepted the corrected
seed). CP9 is **not** passed. CP10 not started. The I1 task ledger in `docs/backlog-status.md` now
covers rows through I1.26; add 27–36 and the CP9/CP10 results at close.

## Current blocker — analysis authority and mapping (ADR-008, owner-directed)

`analyse_gaps` reads stored `Requirement`/`CompetencyClaim` records; nothing mints them, job
requirements carry no skill, and the accepted seed lacked `C#`/distributed-systems coverage. The owner
directed **ADR-008**: the LLM proposes the canonical mapping and the gap classification; the
application validates, persists and reviews. The deterministic policy becomes a validator and
truthfulness gate, not the classifier.

The card sequence (do not let a route invent mappings, and do not map sentences with substring
heuristics):

1. **Seed addendum** — add `skill:csharp` and `skill:distributed-systems` with own-words definitions,
   aliases, domain/applicability and provenance; update counts/tests; the owner is the reviewer.
2. **Catalog-aware analysts v2** — `analyse-job/v2` and `analyse-candidate/v2` return canonical skill
   **slugs** (never UUIDs) plus rationale for requirements/claims/transfer endpoints; a v2
   `backend-01` response; new manifest entries; v1 assets stay readable. Validation rejects a slug
   that is not in the pinned catalog version, and re-derives every span.
3. **Gap analyst v1** — a prompt over the pinned requirements, claims, catalog decisions and optional
   evidence returns typed findings with basis, classification, depth, uncertainty, rationale,
   mapping, refs and exact spans, covering every requirement. `analyse_gaps` becomes the
   validator/composer: refs/versions exist and are scoped, spans re-derive, slugs are catalog
   members, basis/class combinations hold, omission is unknown, no mastery/assessment field, one
   repair, budgets and redaction from ADR-005.
4. **Persist + map** — mint private, scoped `Requirement`/`CompetencyClaim` records from the validated
   analysts with application IDs, `pending_review`, exact spans/refs and the validated canonical
   `mapped_skill_ids`; unresolved stays visible; re-runs reuse stable logical records.
5. **Gap start (I1.33-pre2)** — add `kind: "gaps"` over the two completed runs, persist the
   run/result/checkpoints, serve the published gaps read; the start body property set is pinned at
   `test_i1_analysis_registration.py:1032-1035` and must change with OpenAPI/types.
6. **Resume I1.33** — wire the full page; then I1.35, I1.36, CP9/CP10.

## Other recorded findings to carry

- `GapAnalysis` has no `evidence_refs`; accepted-evidence lineage is not stored (deliberate; state it
  at CP10).
- Gap span exactness is delegated to the caller; no route exposes `analyse_gaps` from arbitrary
  spans today. Re-check after the mapping card.
- Candidate analysis has **no HTTP read path** (detail serves job runs only). Decide a candidate read
  or accept the absence.
- A complete-but-unrendered run reports `resumable: false`; service can re-render.
- `ValidationFailure`'s docstring lists only the older codes; the review-route docstring was fixed.
- The status read is metadata only (`result_available`); the detail route is the only text read.
- `analysis_reviewed` journey milestone is not appended (closed vocabulary outside the card).
- Test/route docstrings still say “unmounted”/“four routers”; fix in the docs pass.
- Three seed provenance items need a source that can be opened (OWASP revision, *Game Feel* chapter,
  resource-modelling reference); recorded debt, not invented.
- I1.11’s responsibility bullet is `uncertain` vs the gold `essential`; CP8 accepted as recorded.
- The CP8 seed has no C#/Technology arm; the addendum starts that coverage.
- `store.put` single-version guard and lineage are done; concurrent identical ingests can still
  conflict (journey-style race recovery not copied).

## Traps and conventions

- Lane bases lag the integration; always merge `milestone-I1` into the idle lane before dispatch and
  verify `git diff --stat milestone-I1` is empty. Do not reset a lane with uncommitted work.
- Never run the backend bundle-scan test concurrently with `npm run build`; the race fails on a
  half-written `dist`.
- v1 schema bytes are frozen and digest-pinned (`8c6b2c10…`, 48 files). Add v2 documents; publish
  `ErrorCode` as `ErrorCodeV2.json` via the manifest name override. Update the two exact v2 inventory
  assertions with any new v2 schema (the boundary-change rule allows this).
- Seed status is `accepted`; an addendum needs the owner/reviewer record and count updates.
- The scripted adapter re-reads fixture call index 0 on a new `generate`; semantic repair is proven
  with a stub, not the manifest.
- Merge commits: imperative, truthful, no milestone/task IDs; 72-char subject. One logical change.
- Allowlist exceptions: owner only; record them in `docs/backlog-status.md` before dispatch.

## Ready-to-use commands

```bash
cd backend && uv run pytest -q
uv run ruff check . && uv run ruff format --check . && uv run mypy
uv run python -m roleward.dev export-schemas --check
uv run python -m roleward.dev export-openapi --check
uv run python -m roleward.dev check-migrations
cd ../frontend && npm run typecheck && npm run lint && npm run test -- --run && npm run build
npx --no-install pyright
```

Orca: `run-use --id run_5455665ee918`; task/spec receipts in `.orca/receipts`, specs in
`.orca/specs`, lane/spec records in `.orca/state.json`.

## Handoff checklist for the new orchestrator

1. Confirm the branch, run and lanes; read the CP9 memos (`docs/evidence/i1/cp9/`).
2. Dispatch the seed addendum (owner-approved) and the job-analyst v2 + persist/map card; keep them
   on separate lanes, then PRE2, then resume I1.33.
3. Re-run the affected full gates and update the ledger after each merge.
4. At CP9, use the two pre-review memos, the fixes and the operational-limits list; the owner must
   sign. At CP10, assemble §3 evidence, two-actor denial, browser/axe, fixture API walkthrough,
   effort/residuals, and the final portal page.
