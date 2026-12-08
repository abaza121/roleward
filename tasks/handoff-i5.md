# Orchestrator handoff — Roleward I5 (closed)

The I5 card set is complete. This file replaces the run brief: it records what merged, what the
evidence proves, what remains for the owner, and where the next milestone starts.

## 1. State

- Integration branch **`milestone-i5`**, head **`83538bb`** (the regression receipt), plus this
  close-out commit. The card ledger is [`todo.md`](todo.md): every row names its merge commit and the
  gate that proved it. The milestone accounting is
  [`docs/backlog-status.md`](../docs/backlog-status.md#i5--goal-layer-e0-evidence-and-beta-readiness).
- Run `run_87954e335d58`, five lanes (`oystercatcher`/i5-a, `terrapin`/i5-b, `skate`/i5-c,
  `comber`/i5-d, `sandworm`/i5-e), all idle and clean at the integration head. `.orca/state.json`
  key `i5` and `.orca/owner-questions.md` hold the operational record.
- **No work is in flight.** No worker is dispatched; no card is partially applied.

## 2. What is merged

Forty-eight cards plus three repair cards. The grouped merge list is in
`docs/backlog-status.md`; the short version:

- **Goal layer:** contracts and `schema/v4` (X5.03), migration `0006` (X5.04), the ten operations
  (X5.05), client seams (X5.06), telemetry and retention settings (X5.07), and I5.01–I5.14 — the
  owner-scoped profile, the journey-scoped goal and target revisions, the gap, the deterministic
  path, the preview/apply pair, the fold, the US-14 read, observation minting, the catalogue reads,
  the unmounted routes, isolation, the golden engine journeys and the private notes.
- **Mounted surface:** W5.09a mounts profile, goal and catalogue exactly once, wires the goal-catalogue
  start-up seed and republishes `openapi.json` and `generated.d.ts`; the path read now files the
  version it derives (F-PATH-FILE-01), so progress, preview and apply work on a fresh journey.
- **Beta readiness:** retention purge, profile coverage in account deletion, backup/restore drill,
  journey and source deletion, the operational URL acquisition, the fail-closed scanner port, the
  search rights registry, the local production shape, the operations pack, the grounding benchmark and
  its receipt, the bounded live smoke and the E0 report.
- **Web:** public landing, five-step rail, skill step, goal and gap page, gap editor, path and
  progress page, path-change approval with the shared `DiffReview`, the wired routes and reconciled
  client, the three-goal browser journey, the mobile/reduced-motion proof, the chat-first notebook,
  the notes panel and one-click Start learning.
- **Golden and regression:** isolation across every new boundary, mounted golden journeys with both
  deletions, the browser golden with a 24-image capture pack, the two browser-found accessibility
  fixes, and the full regression receipt.

## 3. What the evidence proves

`docs/evidence/i5/cp14/` holds: the baseline, the offline benchmark (`citation.support` unmeasured),
the live grounding smoke (`provider_family: free`), the live journey receipt (the candidate analysis
was refused, so the journey stopped before plan/lesson/tutor/assessment), the mounted golden journeys,
the browser golden with `screens/` and its manifest, the regression receipt and the owner-requested
`story-screens/` walk. `docs/evidence/i5/cp15/` holds the backup drill and the operations pack.

Gate at the final head (`docs/evidence/i5/cp14/regression.md`): **3,779 backend passed**, 1 platform
skip, 4 live deselected; ruff check and format clean (375 files); mypy 182; pyright 0/0/0; five drift
gates and `verify` clean on a fresh temporary database; frontend typecheck, lint, **734 Vitest in 46
files**, build, `gen:api` no diff, bundle scan clean; **98 Playwright** passed.

## 4. Open limitations — state these, do not smooth them

- **F-I5-ASSETS-01 / F-I5-GOLDEN-02:** a project, new-stack or gameplay goal cannot reach a plan. The
  scripted adapter resolves one response per `(task, prompt_version, schema, call_index)`, only the
  assessor registers a request-selected family, and the planner's rendered context carries no goal
  identifier. Such a goal reaches goal, gap and path, and `GET .../path/progress` answers once a path
  version exists, but there is no plan. L5.05 and L5.06 are parked on this; the prose in
  `test_i5_golden.py`, `docs/evidence/i5/cp14/golden.md` and the E0 report says so.
- **Benchmark:** the aggregate rule disagrees with one pending label (F-I5-BENCH-01), and no reviewed
  citation-support judgement exists, so `citation.support` is unmeasured (F-I5-BENCH-02).
- **Live:** the smoke recorded `provider_family: free` beside `configured_family: brave` because no
  Brave credential was present; the Brave arm is unproved. A 1,500-token default completion ceiling
  truncates this model for some tasks (Q-I5-029). The live journey's candidate analysis was refused
  `INVALID_MODEL_OUTPUT`.
- **Latent flakes:** F-I5-05 (`test_the_report_writer_replaces_the_file_atomically` on Windows),
  F-I5-06 (`SkillProfileStep.test.tsx` unreadable-profile retry) and F-I5-07 (`GapEditor.test.tsx`
  stale-revision) each failed once under full parallel load and passed in isolation and on rerun.
- **Not deployed:** hosting, TLS, domain, managed database, provider-side purge, backup expiry, the
  deployed scanner and real-data enablement are owner-gated. The local compose shape was proved
  without a Docker daemon, so no image was built.

## 5. Owner gates

**CP14 (goal layer and E0 evidence) and CP15 (beta readiness) are open.** Their pass/partial matrix is
in `tasks/todo.md`; the owner reviews the goal layer, the seed acceptance, the landing-page visual
(the screenshot packages are the baseline) and the benchmark. No card in this milestone claims either
signoff.

## 6. Where the next milestone starts

The learning-experience revamp runs on branch **`milestone-learning-revamp`**, cut from this head, with
`tasks/plan.md` and `tasks/todo.md` replaced by the revamp plan and checklist, the idea document and
the two frontend skills committed, and its own run and handoff. Nothing in this branch is reset or
deleted: the revamp starts from a green, verified head.
