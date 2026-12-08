# CP13 regression receipt — merged head

This receipt records the full gate at the merged integration head after the owner's analyze-route commit
and the seven pending lane merges. Every command below was run in `C:/Python Projects/roleward` on
2026-12-06, in the order listed, with `PYTHONIOENCODING=utf-8`.

## Merges that produced this head

| Commit | Subject | Source |
|---|---|---|
| `edbe992` | Add the plan, adjust specs and introduce live analysis | owner, integration checkout |
| `f249cbb` | Publish the real streaming flag and stop the fixture session expiring | lane B, F-CP13-01 |
| `919c98a` | Add the offline exit evidence pack and operator demo | lane D, G.06 |
| `419b79a` | State the teaching stance each assistance level means | lane C, P.05 |
| `1798263` | Select and record at most three targeted diagnostic probes | lane D, P.06 |
| `0852108` | Stop the API fixtures seeding sessions that expire with the clock | lane C, F-FIXTURE-01 |
| `2fa3a44` | Add plan revision diff and proposed revision commit | lane A, P.04b |
| `f610980` | Publish the three plan revision contracts the parser requires | lane A, P.04-SCHEMA |
| `417c83f` | Make the shell and the I2-I4 pages usable on a phone | lane E, P.03 |

All nine merged with `--no-ff` and no conflicted file. `git status --porcelain` was empty before the gate
and empty after it, except `tasks/plan-i5.md` and `tasks/todo-i5.md`, which the owner was editing while
the gate ran and which are not part of these merges.

## Results

| # | Command (from `backend/` unless stated) | Result |
|---|---|---|
| 1 | `uv run ruff check .` | `All checks passed!` |
| 2 | `uv run ruff format --check .` | `306 files already formatted` |
| 3 | `uv run mypy roleward` | `Success: no issues found in 152 source files` |
| 4 | `uv run pytest -q` | **3085 passed, 1 skipped, 1 deselected**, 13 warnings, 107.01 s. The skip is the Windows symlink case in `test_fixtures_frozen.py`; the deselection is the `live` marker |
| 5 | `check-migrations` (fresh temporary `ROLEWARD_DB_PATH`) | clean, 5 revisions |
| 6 | `export-schemas --check` | clean, no problem |
| 7 | `export-openapi --check` | clean, no problem |
| 8 | `check-fixtures` | clean, 3 scenarios |
| 9 | `verify` (same fresh database) | clean, `migrated: true`, migration / stale_version / double_replay all `pass` |
| 10 | `npx --no-install pyright` (repository root) | `0 errors, 0 warnings, 0 informations` |
| 11 | `npm run gen:api` (from `frontend/`) | regenerated, **no diff** in `src/api/generated.d.ts` |
| 12 | `npm run typecheck` | clean |
| 13 | `npm run lint` | clean |
| 14 | `npm run test -- --run` | **536 passed in 32 files** |
| 15 | `npm run build` | green in 3.34 s; the pre-existing Rollup chunk advisory (I-10/F-10) is unchanged |
| 16 | `npm run test:e2e` | **47 passed in 17.7 s**: 21 mobile (P.03), 16 shell, 10 I2–I4 journey |

## Live receipts (wave 5 remainder)

Both commands read the owner's `DEPLOY_API_KEY` from the environment, never echo it, and write no prompt
or response text. The ledger was a copy of the shared database, so the $30 cap was in force against the
recorded charges without writing into a lane's file.

| # | Command (from `backend/`) | Result |
|---|---|---|
| 17 | `pytest -m live tests/live/test_deploy_gateway.py -q` with `ROLEWARD_ALLOW_NETWORK=1`, `ROLEWARD_LLM_MODE=live`, base URL `https://api-cdn.deploy.com/api/v1`, model `zai-org/glm-5.3-flash` | **1 passed in 10.72 s** — the probe measured the endpoint and one bounded generation validated into `LiveSmokeProposal`, with no key in any log record |
| 18 | `python -m roleward.dev live-smoke --budget-usd 30 --db <ledger copy> --report ../docs/evidence/i2/cp13/live-smoke.json` | **exit 0, status `complete`**, probe findings `none`, 6 budget checks, 2 ledger records, **123 micro-USD** recorded, remaining **29,999,444 of 30,000,000** |

The plan §10 command pair now has an execution record, so criterion 13's "the plan's own `-m live` smoke
was never run" clause is closed. What remains open there is unchanged and honest: no live call has
reached the $30 cap, so the refusal is proved by the offline budget tests and not by a live refusal; and
the live JSON-format trial still returns no visible content.

## What this receipt does not claim

- **No live golden path yet.** A live journey through plan → lesson → tutor → assessment has not been
  demonstrated; the harness is LIVE.07 and had not landed when this receipt was written. Criterion 10
  stays partial and the live criterion keeps its limited wording.
- **No deployed environment.** Fixture mode, one migrated local database, loopback only.
- **Playwright stubs one suite.** `i2-i4-mobile.spec.ts` stubs the API at the HTTP boundary because the
  I2–I4 journey spec owns the fixture server; the journey, shell and mobile specs all passed in this run,
  but the mobile proof is a stubbed-data proof.

## Second run — after the corpus, the export copy and the browser proof

Two more lane commits landed after the table above (`58c7c44`/`0782f92` corpus, `dd8d24b` export copy,
`cb9e8f3` corpus metrics), so the affected checks were re-run at the final head:

| # | Command | Result at the final head |
|---|---|---|
| 19 | `uv run pytest -q` (backend) | **3085 passed, 1 skipped, 1 deselected** in 117.30 s |
| 20 | `npm run test -- --run` | **536 passed in 32 files** |
| 21 | `npm run test:e2e` | **57 passed in 32.2 s** — the run that was blocked while another checkout held port 8000 |
| 22 | `uv run pytest tests/invariants/test_i5_corpus_metrics.py -q` | **6 passed**; recall@5 19/19, support precision 26/78, both pinned to the committed report |
| 23 | `uv run pytest tests/invariants/test_i2_i4_corpus.py` etc. | **65 passed** across corpus, golden, isolation, label-isolation and splits |

The browser count rose from 47 to 57 because the mobile spec, the journey spec's export step and the
corpus-driven page assertions grew with the merged cards. Support precision is reported as **not met** and
is a corpus/retrieval finding, not a card defect: the top-five window the retrieval returns includes
pack-selected passages a question does not label.

**Criterion 10 remains partial** — no live plan→lesson→tutor→assessment journey is recorded yet; the LIVE.07
harness is still building. Everything else in the pack is now evidenced at a committed head.
