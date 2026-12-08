# I5 regression and drift receipt — `0d02e7f`

Every plan §10 gate, run in one clean shell against lane A's head, in the order the card's acceptance
block lists them. Each row records the command as it was typed, its exit code and the headline the
command itself printed. Nothing here is transcribed from another receipt, and no gate was skipped,
weakened or repaired to reach a pass.

## Head and tree state

| Fact | Value |
|---|---|
| Integration head the run was made at | `0d02e7fea8411de505671a86d20213a74b39f56e` (`Close the two browser-accessibility findings`) |
| Lane head the run was made at | `0d02e7f` — identical; `git rev-parse HEAD` and `git log --oneline -1` agree, so this lane carried no unmerged commit into the run |
| Branch | `i5-a` |
| Worktree | the dispatched lane worktree, not the integration checkout |
| `git status --porcelain` before the run | empty |
| `git status --porcelain` after the run | empty; the only path this card adds is the file you are reading |

## Environment

| Fact | Value |
|---|---|
| OS | Windows, build `10.0.26300.9974` |
| Python | 3.14.3 (`uv run python --version` in `backend/`, exit `0`) |
| uv | 0.10.9 |
| Backend tool pins | ruff 0.17.6, mypy 2.4.1 (compiled), pytest 9.2.0 — the versions `backend/pyproject.toml` pins and `uv.lock` resolves |
| Node / npm | 24.14.1 / 11.19.0 |
| Frontend stack | Vite 7.3.8, Vitest 5.1.2, Playwright 1.65.2, `@axe-core/playwright` 4.14.1, openapi-typescript 7.13.0, Chromium (the only Playwright project) |
| Python encoding | `PYTHONIOENCODING=utf-8` on every Python command |
| Database | temporary and outside the repository: two fresh files under a `mktemp -d` directory, one for the drift gates and one for `verify`; both removed after the run. No gate read or wrote the developer database in `backend/data/` |
| Storage | the browser suite's own `mktemp` directory, created and removed by the suite per run |
| `.env` files | absent in `backend/` and `frontend/`; no gate read a developer `.env` |
| `ROLEWARD_*` variables | none set in the shell. The suite ran in its default fixture mode and enforced its own offline contract — the browser fixture server forces `ROLEWARD_ENV=dev`, `ROLEWARD_LLM_MODE=fixture`, `ROLEWARD_SEARCH_MODE=fixture` and `ROLEWARD_TELEMETRY_MODE=off` over any inherited value |
| Live provider or network | **no.** No provider, search service or telemetry sink was reached; the `live` marker was deselected and the autouse socket guard stayed on because `ROLEWARD_ALLOW_NETWORK` was never set. The only sockets opened are loopback: the suite's own Vite server on `127.0.0.1:5173` and its own API on `127.0.0.1:8000` |
| Owner credential | `DEPLOY_API_KEY` was present in the process environment, as in earlier receipts. No command in this run reads it, echoes it or writes it |

## Backend, from `backend/`

| # | Command | Exit | What it printed |
|---|---|---|---|
| 1 | `uv run pytest -q -p no:randomly` | `0` | **3779 passed, 1 skipped, 4 deselected, 13 warnings in 148.01s (0:02:28)** |
| 2 | `uv run ruff check .` | `0` | `All checks passed!` |
| 3 | `uv run ruff format --check .` | `0` | `375 files already formatted` |
| 4 | `uv run mypy roleward` | `0` | `Success: no issues found in 182 source files` |
| 5 | `npx --no-install pyright` (repository root) | `0` | `0 errors, 0 warnings, 0 informations` |

**The skip, verbatim:**

```
SKIPPED [1] tests\invariants\test_fixtures_frozen.py:453: this platform cannot create a symbolic link for the test
```

That is the inherited Windows symlink guard; it is the same skip the [baseline](baseline.md) and the
CP13 receipt record.

**The deselection.** `backend/pyproject.toml` sets `addopts = "-m 'not live'"`. `--collect-only` shows
`3780/3784 tests collected (4 deselected)`, and `-m live --collect-only` names exactly the four opt-in
tests: `tests/live/test_deploy_gateway.py::test_deploy_probe_and_one_bounded_smoke`,
`tests/live/test_i5_grounding.py::test_live_grounding_runs_once_and_records_a_sanitised_receipt`,
`tests/live/test_i5_grounding.py::test_the_sanitiser_scan_detects_a_planted_secret_and_planted_content`
and `tests/live/test_live_journey.py::test_the_live_journey_records_every_step_bounded_by_the_ledger`.
The count rose from 3091 at the baseline to 3779 because I5 added its own suites; the skip and the
marker are unchanged.

**The 13 warnings, verbatim, and both are pre-existing:**

```
.venv\Lib\site-packages\fastapi\testclient.py:1
  ...: StarletteDeprecationWarning: Using `httpx` with `starlette.testclient` is deprecated; install `httpx2` instead.
    from starlette.testclient import TestClient as TestClient  # noqa

tests/adapters/test_i2_i4_assets.py: 12 warnings
  ...: DeprecationWarning: The default datetime adapter is deprecated as of Python 3.12; see the sqlite3 documentation for suggested replacement recipes
    cursor.execute(statement, parameters)
```

## Drift gates, from `backend/`

`ROLEWARD_DB_PATH` named a fresh temporary file that did not exist before the block. Only `verify`
opens it; the other four gates read the committed revisions, schemas, OpenAPI document and fixtures
and touch no database. `verify` ran against a second fresh temporary file, so it migrated from
nothing to `0006` in front of the receipt instead of reading a developer database.

| # | Command | Exit | What it printed |
|---|---|---|---|
| 6 | `uv run python -m roleward.dev check-migrations` | `0` | `{"checked": 6, "command": "check-migrations", "manifest": "manifest.json", "problems": [], "status": "clean"}` |
| 7 | `uv run python -m roleward.dev export-schemas --check` | `0` | `{"command": "export-schemas", "mode": "check", "problems": [], "status": "clean"}` |
| 8 | `uv run python -m roleward.dev export-openapi --check` | `0` | `{"command": "export-openapi", "file": "openapi.json", "mode": "check", "problems": [], "status": "clean"}` |
| 9 | `uv run python -m roleward.dev check-fixtures` | `0` | `{"command": "check-fixtures", "problems": [], "scenarios": 3, "status": "clean"}` |
| 10 | `uv run python -m roleward.dev verify` | `0` | `status: clean`, `migrated: true`; `migration` **pass** (`current` / `head` both `0006`), `stale_version` **pass** (`STALE_VERSION`, expected 2, actual 1), `double_replay` **pass** (one record version, one event id), `problems: []` |

`check-migrations` reports six revisions where the baseline reported five: migration `0006`, *Add the
I5 goal layer: versioned goals, owner-scoped skill profiles and their pointers*, is new in this
milestone. The `verify` output names its database by absolute path; that field is not quoted here.

## Frontend, from `frontend/`

| # | Command | Exit | What it printed |
|---|---|---|---|
| 11 | `npm run typecheck` (`tsc --noEmit`) | `0` | no output — clean |
| 12 | `npm run lint` (`eslint .`) | `0` | no output — clean |
| 13 | `npm run test -- --run` | `0` | **Test Files 46 passed (46)**, **Tests 734 passed (734)**, 18.32 s |
| 14 | `npm run build` (`tsc --noEmit && vite build`) | `0` | `548 modules transformed`, `✓ built in 2.40s` |
| 15 | `npm run gen:api` then `git diff --exit-code -- frontend/src/api/generated.d.ts` | `0`, `0` | `openapi-typescript 7.13.0` regenerated `src/api/generated.d.ts` in 174.9 ms and left **no diff** |
| 16 | bundle secret scan over `dist/`, both CI patterns | `0` | `Scanned 3 file(s) under dist: no credential shape, no configuration term.` |

**The build advisory, verbatim, and it is pre-existing:**

```
dist/assets/index-CFqCs5UW.js   1,120.04 kB │ gzip: 315.40 kB
(!) Some chunks are larger than 500 kB after minification. Consider:
- Using dynamic import() to code-split the application
- Use build.rollupOptions.output.manualChunks to improve chunking: https://rollupjs.org/configuration-options/#output-manualchunks
- Adjust chunk size limit for this warning via build.chunkSizeWarningLimit.
```

**The suite's console notices, verbatim, and they are pre-existing:** five repetitions of
`Not implemented: HTMLCanvasElement's getContext() method: without installing the canvas npm package`
— the Mermaid/diagram path rendering under `jsdom` — plus Vitest's environment-timing hint
(`jsdom was created 46 times · 98.94s total, 48% of tracked time`, suggesting `pool: 'vmThreads'` or
`isolate: false`). Neither is a failure and neither is a result of this milestone: both come from the
test harness (JSDOM and the diagram renderer), not from the application's behaviour.

**The bundle scan is the CI scan, word for word.** `.github/workflows/ci.yml` (the frontend job,
"Scan the built bundle for secret-shaped content") fails closed when `dist` is absent or holds no
JavaScript, then greps `dist` twice with two constants that are the same strings as
`backend/tests/security/test_secret_handling.py`:

```
credential_pattern='sk_live_|sk_test_|sk-proj-|sk-[A-Za-z0-9]{20,}'
configuration_terms='VITE_|ROLEWARD_|api_key|Bearer '
```

Run here with those two patterns, the same `grep -rIlE` form and the same fail-closed preconditions:
`dist` exists, holds **1** JavaScript file, **1** CSS file and **1** HTML file — **3 files** in total —
and neither pattern matched any of them. The scan is a text scan; it cannot prove the absence of a
string it was not given, and `test_the_built_bundle_carries_no_credential_shape_or_configuration_term`
in the backend security suite is the second, independent check of the same surface.

## Browser, from `frontend/`

**Port pre-check, before the suite started.** `curl -s -m 2 http://127.0.0.1:8000/healthz` produced no
output and exited `28` (timeout), and `netstat -ano | grep LISTENING` showed no listener on `:8000`,
so the port `frontend/tests/e2e/fixtures/api-server.ts` owns was free. Nothing foreign held it, so the
browser gate ran rather than being deferred: the `i2-i4-journey.spec.ts` tests that need the mounted
application passed, which is only possible if that module started the fixture API on the port. A
separate Vite development server from another checkout is listening on `[::1]:5173`; it does not
answer `127.0.0.1:5173` (the address `playwright.config.ts` pins), so it never served a page to this
run. It was reported and left running, never killed.

| # | Command | Exit | What it printed |
|---|---|---|---|
| 17 | `npm run test:e2e` (`playwright test`, all specs) | `0` | `Running 98 tests using 8 workers`, **98 passed (52.3s)** |

Per spec, counted from the reporter's own `ok` lines:

| Spec | Tests |
|---|---|
| `tests/e2e/i2-i4-mobile.spec.ts` | 21 |
| `tests/e2e/shell.spec.ts` | 17 |
| `tests/e2e/i2-i4-journey.spec.ts` | 10 |
| `tests/e2e/i1-journey.spec.ts` | 10 |
| `tests/e2e/notebook-layout.spec.ts` | 10 |
| `tests/e2e/i5-journey.spec.ts` | 9 |
| `tests/e2e/landing.spec.ts` | 8 |
| `tests/e2e/i5-mobile.spec.ts` | 8 |
| `tests/e2e/i5-golden.spec.ts` | 5 |

One of those 98 is a **deliberate expected failure**:
`tests/e2e/i5-golden.spec.ts:1348 test_a_console_error_or_unexpected_status_fails_the_run`. It marks
itself `test.fail()` and provokes a console error, an uncaught page error and a `501`, so the run
proves its console/status gate is not vacuous; Playwright reports it as passed, which is why the
suite is green. The file's four axe audit lines are all clean, verbatim:
`axe default: 0 critical or serious, 0 lower-impact`, `axe empty: …`, `axe needs-input: …`,
`axe error: 0 critical or serious, 0 lower-impact`.

## The S6-04-equivalent local checks, and where each one lives

| Check | Suite | Path | Result in this run |
|---|---|---|---|
| Prompt injection stays data | the security suite and the four injection invariants | `backend/tests/security/` (73 tests) plus `test_an_instruction_in_context_or_response_remains_data` (`tests/adapters/test_scripted_gateway.py`), `test_the_injection_answer_keeps_the_instruction_as_data` (`tests/adapters/test_i2_i4_assets.py`), `test_an_instruction_in_the_cv_stays_quoted_data` (`tests/invariants/test_i1_candidate_extraction.py`), `test_prompt_injection_in_the_job_text_stays_source_text` (`tests/invariants/test_i1_job_extraction.py`), `test_an_injected_instruction_stays_data_and_cannot_cite_an_unavailable_source` (`tests/invariants/test_i3_tutor.py`), `test_the_injected_instruction_is_present_and_marked_as_untrusted_data` (`tests/invariants/test_backend_fixture.py`) | `73 passed`; the six named injection tests were re-run as one selection: `6 passed` |
| Two-actor denial | `backend/tests/invariants/test_i5_isolation.py` | the same file G5.02 extended | `16 passed` |
| Accessibility | axe at every impact level, inside the browser suite | `landing.spec.ts`, `shell.spec.ts`, `i1-journey.spec.ts`, `i2-i4-mobile.spec.ts`, `i2-i4-journey.spec.ts`, `i5-golden.spec.ts`, `i5-mobile.spec.ts`, `notebook-layout.spec.ts` | 26 of the 98 passing tests are axe audits; every one reported zero violations |
| 375 px | `frontend/tests/e2e/i5-mobile.spec.ts`, plus the older mobile and notebook specs | `i5-mobile.spec.ts` (8 tests at `375 × 812`), `i2-i4-mobile.spec.ts` (21), `notebook-layout.spec.ts` (a `375 × 667` block), `landing.spec.ts`, `i1-journey.spec.ts` | part of the 98 passed; the I5 file also proves 200 % zoom |
| Browser regression | the whole browser suite above | `frontend/tests/e2e/*.spec.ts` | `98 passed` |

The card names `RevisionDiff.test.tsx` as a P1 suite to name once merged. That file exists in no
commit on any branch in this repository, and `frontend/src/features/plan/` holds no `RevisionDiff`
component. The P1 diff review that did land is `frontend/src/features/path/DiffReview.tsx`, exercised
through `frontend/src/features/path/PathChange.tsx` by
`frontend/src/features/path/PathChange.test.tsx` — **10 passed** in isolation and inside the 734. The
other three P1 suites, re-run individually so a receipt names them rather than inferring them from the
full run:

| Suite | Result |
|---|---|
| `backend/tests/invariants/test_i5_plan_revision.py` | `11 passed` |
| `backend/tests/invariants/test_i5_tutor_modes.py` | `12 passed` |
| `backend/tests/invariants/test_i5_diagnostic.py` | `13 passed` |

## `F-I5-05`'s Windows flake, watched

`backend/tests/invariants/test_i5_benchmark.py::test_the_report_writer_replaces_the_file_atomically`
flaked once on Windows in an earlier wave. The module was run twice in this session of the same head,
in the same shell:

| Run | Command | Exit | Result |
|---|---|---|---|
| 1 | `uv run pytest -q -p no:randomly tests/invariants/test_i5_benchmark.py` | `0` | `24 passed in 3.55s` |
| 2 | the same command | `0` | `24 passed in 4.82s` |

Two clean runs and one clean run inside the full 3779-test suite are the evidence; they do not prove
the flake is gone, because one earlier failure and three later passes are both thin. `F-I5-05` stays
open as a watch item.

## Issues, advisories and flakes seen

| # | What | Status | Reproduce with |
|---|---|---|---|
| 1 | Starlette's `httpx2` deprecation warning from `fastapi/testclient.py` | pre-existing | `uv run pytest -q -p no:randomly` in `backend/` |
| 2 | SQLAlchemy's default `datetime` adapter `DeprecationWarning`, 12 occurrences from `tests/adapters/test_i2_i4_assets.py` | pre-existing | the same command |
| 3 | Vite's >500 kB chunk advisory on `dist/assets/index-*.js` (1,120.04 kB, 315.40 kB gzipped) | pre-existing | `npm run build` in `frontend/` |
| 4 | Five `HTMLCanvasElement.getContext` "Not implemented" console notices from the diagram path under `jsdom`, and Vitest's `jsdom was created 46 times` timing hint | pre-existing, not a failure | `npm run test -- --run` in `frontend/` |
| 5 | `F-I5-05`: `test_the_report_writer_replaces_the_file_atomically` flaked once on Windows earlier in the milestone | open, watched — two clean module runs here | `uv run pytest -q tests/invariants/test_i5_benchmark.py` twice, in `backend/` |
| 6 | The developer database `backend/data/roleward.sqlite3` (gitignored, not created by this run) records revision `0005` while the code is at `0006`, so `verify` against it reports `the database records revision 0005; this code is at 0006, so run alembic upgrade head before verifying` | local environment only, not a gate result: this receipt's `verify` ran against a fresh temporary database and was clean | `uv run python -m roleward.dev verify` in `backend/` with no `ROLEWARD_DB_PATH`, then `uv run alembic upgrade head` |
| 7 | A Vite development server from another checkout listens on `[::1]:5173` and does not answer `127.0.0.1:5173` | harmless here; reported, not killed | `curl -s -m 2 http://127.0.0.1:5173/` (refused) versus `curl -s -m 2 http://[::1]:5173/` |

No regression this milestone introduced was found, so nothing was repaired from this card, and no
gate was re-run into a pass.

## Deployed-only checks — CP15 limitations, not passes

These are on the S6-04 checklist and cannot be proved offline from this worktree. None of them was
run here, and each is recorded as a limitation in the CP15 pack rather than as evidence:

| Check | Why it is not a pass here | Where it belongs |
|---|---|---|
| `/healthz` under compose | needs the Docker daemon and a built image pair; the [deploy-image receipt](deploy-image.md) covers the container run, this offline gate does not | [CP15 operations](../cp15/operations.md) |
| Image build | a network-fetching build, not an offline gate | [CP15 operations](../cp15/operations.md), [limitations](../cp15/limitations.md) (`L5`) |
| TLS and a domain | no certificate, no host, no DNS; loopback plain HTTP only | [CP15 limitations](../cp15/limitations.md) (`L1`) |
| Provider-side purge | owner-gated and not implemented; no code calls a provider deletion interface | [CP15 limitations](../cp15/limitations.md) (`L10`), [retention](../cp15/retention.md) |

## What this receipt does not prove

It proves that the gates the plan lists are green at `0d02e7f`, with the counts above, on one Windows
machine. It does not prove any live provider call — the four `live` tests were deselected and no key
was read; it does not prove behaviour on real learner data — every fixture is synthetic and offline;
and it does not prove a deployment, because nothing here built an image, started a container, or
reached anything but loopback. A green gate is a statement about this tree at this commit, no more.

## Related receipts

- The pre-run gate at the milestone baseline: [baseline.md](baseline.md).
- The pack this receipt joins: [README.md](README.md).
- The CP13 shape this document follows: [the merged CP13 receipt](../../i2/cp13/regression-receipt-merged.md).
