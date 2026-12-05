# CP11 — I2–I4 entry

Gate: plan §3 entry conditions and owner decision O-1 ("the owner finishes the I1 sign-off before I2
starts"). Baseline run offline from the integration worktree at `6305ba9` on `milestone-i2-i4`, with
fixture mode, no credentials and synthetic data only.

**Status: passed 2026-12-05 — owner sign-off recorded.** CP11 is the only entry gate and it is not
delegated; the wave-0 dispatch follows this signature.

## §3 entry conditions

| Condition | Evidence | Result |
|---|---|---|
| I1 CP10 passed by the owner | [I1 CP10 record](../../i1/cp10/README.md): reviewer `owner`, decision `passed`, 2026-12-05, conditions `none`, eleven residuals accepted as recorded | **met** |
| I1.39 and I1.40 merged; requirements/claims and the validated gap analysis persist | `milestone-I1` tip `d22ec41` is the parent of the integration HEAD; the I1 card ledger in [backlog status](../../../backlog-status.md) records both merged, and the I1 regression suite below runs from the integration tree | **met** |
| Backend suite, ruff, mypy, Pyright and the schema/OpenAPI/migration/fixture gates green | baseline table below | **met** |
| Four idle lanes fast-forwarded to the integration head | lane table below: all four at `6305ba9`, clean, `git diff --stat milestone-i2-i4` empty | **met** |
| `DEPLOY_API_KEY` present; Deploy endpoint and `zai-org/glm-5.3-flash` authorized | owner decision O-3 and D-19; the key itself is never read, printed or recorded here. Live cards read it from the process environment at call time | **met by owner record; checked again at LIVE.01** |
| No real personal data | synthetic `backend-01` fixtures only; `check-fixtures` clean over 2 scenarios; the secret-handling suite passes against the fresh build | **met** |
| Egress to the free search hosts allowed | owner decision O-7: Learn, MDN, Wikipedia and Stack Exchange are the free default; Brave stays optional | **met by owner record; checked again at SEARCH.03** |

No I1 card is carried into I2. `CLEANUP-I1` is merged in the integration history (`251bd7f`), so the
I1.33R naming precondition is satisfied.

## Baseline at `6305ba9`

Backend, from `backend/`, with a fresh temporary `ROLEWARD_DB_PATH` for the migration and `verify`
steps:

| Command | Result |
|---|---|
| `uv sync --frozen` | audited 45 packages, lockfile unchanged |
| `uv run ruff check .` | all checks passed |
| `uv run ruff format --check .` | 178 files already formatted |
| `uv run mypy roleward` | success, 90 source files |
| `uv run pytest -q` | **1739 passed, 1 skipped**, 1 warning in 41.40 s |
| `uv run python -m roleward.dev check-migrations` | clean, 4 revisions, no problems |
| `uv run python -m roleward.dev export-schemas --check` | clean, no problems |
| `uv run python -m roleward.dev export-openapi --check` | clean, no problems |
| `uv run python -m roleward.dev check-fixtures` | clean, 2 scenarios |
| `uv run python -m roleward.dev verify` | clean: migration `0004`→head **pass**, stale version **pass**, double replay **pass** |
| `uv run pytest tests/security/test_secret_handling.py -q` (after the build) | 8 passed |
| `npx --no-install pyright` (repository root) | 0 errors, 0 warnings, 0 informations |

Frontend, from `frontend/`:

| Command | Result |
|---|---|
| `npm ci` | installed; one advisory: `esbuild@0.28.2` postinstall is not covered by the allowScripts list. Pre-existing, not introduced here |
| `npm run gen:api` | regenerated from `backend/openapi.json` |
| `git diff --exit-code -- src/api/generated.d.ts` | **no diff** — committed client matches the export |
| `npm run typecheck` | clean |
| `npm run lint` | clean |
| `npm run test -- --run` | **243 passed**, 18 files |
| `npm run build` | clean, **665.22 kB / 203.40 kB gzip**, one pre-existing chunk-size advisory (F-10) |

**Advisories and skips.** One platform skip (`test_fixtures_frozen.py:453`, Windows cannot create the
symbolic link that case needs). One warning, a Starlette `httpx` TestClient deprecation emitted by
FastAPI. One build advisory, the chunk over Rollup's 500 kB threshold. All three are unchanged from
I1 and are recorded, not waived. There is **no pre-existing failure**.

## Lane sync

`orca status --json` reports the app running and the runtime ready. All four worktrees are worktrees of
this repository, so the lane refs share one object database.

| Lane | Prior branch / HEAD | Unique content | Action | Backup ref |
|---|---|---|---|---|
| A `oystercatcher` | `abaza121/i1-33-prereq-gap-reads` / `4584e9d` | none (`--is-ancestor` true) | `merge --ff-only` | `refs/backup/i2-lane-oystercatcher-4584e9de61bd…` |
| B `terrapin` | `abaza121/i1-37-seed-addendum` / `c2f4b06` | one lane-side merge, `c2f4b06`; no lane-only path (`git diff --diff-filter=A` empty); every feature commit already an ancestor of the integration head | `reset --hard` after backup | `refs/backup/i2-lane-terrapin-c2f4b0607001…` |
| C `skate` | `abaza121/i1-c-canonical-seed` / `5baf97b` | one lane-side merge, `5baf97b`; no lane-only path; its only content delta is an **earlier draft** of the CP9 gate record whose sign-off block reads `pending`, while the integration copy records the owner's pass | `reset --hard` after backup | `refs/backup/i2-lane-skate-5baf97b543936…` |
| D `comber` | `abaza121/i1-34-golden-journey` / `e5a4638` | none (`--is-ancestor` true) | `merge --ff-only` | `refs/backup/i2-lane-comber-e5a46381209a…` |

Before each action `git status --porcelain` was empty. Because the B and C deltas pointed backwards —
the lanes were missing I1.34 golden, I1.35 isolation, the CP10 record and the CLEANUP-I1 rename — the
resets **added** integration content and discarded only superseded copies; the backup refs keep the
prior tips recoverable. All four lanes now report `6305ba9`, the lane branch name they had before, an
empty `status --porcelain`, and an empty `git diff --stat milestone-i2-i4`.

## Contract and storage freeze

Plan §7 is adopted as the coordination artifact before dispatch: the §7.1 contract models, the single
additive revision `0005_i2_i4_derived` in §7.2, the sixteen §7.3 operations, the §7.4 scripted assets
and the §7.5 serialization points. No semantic change after this record without an orchestrator,
decision-log and backlog-status update. The six specification files and `reference/` stay untouched.

## Run, approvals and budgets

| Field | Value |
|---|---|
| Orca run | `run_b885cf08e710` — "Implement the approved Roleward I2–I4 plan", environment `local`, bound, zero tasks |
| Integration | branch `milestone-i2-i4`, worktree `C:/Python Projects/roleward`, HEAD `6305ba9`, clean |
| Worker cap | 4, one worker per lane |
| Worker settings | agent `pi`, model `opencode-go/deepseek-v4.1-flash`, effort `max` |
| Live model budget | **$30 USD** shared across smoke, prompt optimization and any live regression (D-20, O-3) |
| Search budget | request-budgeted, no USD: 9 queries/run, 10 results/query, 5 sources/topic, 2 MiB/source, 30 s/fetch, one transient retry, URL-hash cache (D-24, O-7) |
| Owner approvals | plan approved 2026-12-05: O-1…O-7 and D-11…D-25; CP10 passed 2026-12-05 |
| Data | synthetic only; no real CV, job advert, learner content, account or secret |

## Sign-off

| Field | Value |
|---|---|
| Gate | CP11 — I2–I4 entry |
| Reviewer | owner |
| Decision | **passed** |
| Date | 2026-12-05 |
| Conditions | none. The §3 entry conditions are accepted on the evidence shown above; the two advisories (the Windows symlink skip and the pre-existing chunk-size advisory) and the npm `esbuild` postinstall advisory are recorded, not waived |

The owner authorized dispatch on 2026-12-05 after reading this pack. Wave 0 starts with the serial
contract card on lane A and fans out as the dependencies in `tasks/todo.md` unlock.
