# I5 baseline receipt — `milestone-i5` at `d9c32de`

Recorded by the orchestrator at the start of the I5 run, before any I5 card was dispatched, from the
integration checkout `C:/Python Projects/roleward` on branch `milestone-i5`.

## Head

`d9c32de` (`Hand the I5 plan to its orchestrator with an exit-proof brief`). It is the I2–I4 merged
head `bca076c` plus two docs-only commits (`16c76e6`, `d9c32de`) that archive the combined milestone
records and add the I5 plan, card ledger and handoff. `git status --porcelain` is empty.

## Backend (`cd backend`, `PYTHONIOENCODING=utf-8`)

| Command | Result |
|---|---|
| `uv run pytest -q -p no:randomly` | **3091 passed, 1 skipped, 1 deselected** in 117.62 s (the skip is the Windows symlink platform guard; the deselected test is the `live` marker) |
| `uv run ruff check .` | all checks passed |
| `uv run ruff format --check .` | 307 files already formatted |
| `uv run mypy roleward` | success, no issues in 152 source files |
| `npx --no-install pyright` (from the repo root) | 0 errors, 0 warnings, 0 informations |
| `uv run python -m roleward.dev check-migrations` | clean, 5 revisions, no problems |
| `uv run python -m roleward.dev export-schemas --check` | clean |
| `uv run python -m roleward.dev export-openapi --check` | clean |
| `uv run python -m roleward.dev check-fixtures` | clean, 3 scenarios |

## Frontend (`cd frontend`)

| Command | Result |
|---|---|
| `npm run typecheck` | clean |
| `npm run lint` | clean |
| `npm run test -- --run` | **536 passed** in 17.07 s |
| `npm run build` | built in 2.31 s (the pre-existing chunk-size advisory only) |
| `npm run gen:api` then `git diff --exit-code -- src/api/generated.d.ts` | no diff |
| `npm run test:e2e` | **57 passed** in 31.5 s, port 8000 free, the suite started its own fixture API |

## What this means for I5

The baseline is green, so any red gate after this point is caused by an I5 change and not by the
inherited tree. The two carried-over cards (`P.04-ROUTE` on lane A, `LIVE.07` on lane D) were still
in flight in their lanes when this receipt was taken; their commits are verified and merged against
this head by the orchestrator and the gate is re-run at the merge.

## Carrier references

- The I2–I4 merged-head gate: `docs/evidence/i2/cp13/regression-receipt-merged.md`.
- The live receipts for that milestone: `docs/evidence/i2/cp13/` (`live-smoke`, gateway).
