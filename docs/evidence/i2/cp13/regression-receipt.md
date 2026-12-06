# CP13 regression and drift receipt — `be824dc`

The plan §10 regression and drift gates, run from a clean shell against milestone commit
`be824dccea184556877181825545195de74eaff0` on 2026-12-06. Every command in this document was run;
each row records the exit code and the headline the command itself printed. Nothing here is
transcribed from another report, and no gate was weakened, skipped or repaired to reach a pass.

The run is offline and synthetic: the fixture-backed suite, the `live` marker deselected, and no
`ROLEWARD_LLM_*` variable (mode, base URL, model or key) set in any shell used here. The owner's
`DEPLOY_API_KEY` was present in the process environment but no command in this run reads it, and
the one live test that would bind it was deselected. No credential was read, echoed or committed.

## Tree state

| Check | Command | Result |
|---|---|---|
| Start tree clean | `git status --porcelain` | empty |
| Start commit | `git rev-parse --short HEAD` | `2878231`, the F-WEB-14b commit the card names |
| Lane fast-forwarded to the milestone branch | `git merge --ff-only milestone-i2-i4` | fast-forward `2878231..be824dc`; the changed files are the E2E fixture handler, the I2–I4 journey spec and the task ledger |
| Milestone head after the merge | `git rev-parse --short HEAD` | `be824dc` |
| Merge footprint | `git diff --stat 2878231 be824dc` | 3 files changed, 839 insertions(+), 73 deletions(-) |
| Tree clean after the run | `git status --porcelain` | empty at start and after the browser run; before committing, only this receipt was untracked |
| Whitespace clean | `git diff --check` | exit `0` |

The branch is `abaza121/i1-34-golden-journey` and its HEAD now equals the milestone tip, so no lane
commit remains unmerged and no lane-only change reached this run. The card changed no code, test,
configuration, generated artefact or other evidence file: the only addition is this receipt.

After the gates finished, the `milestone-i2-i4` ref advanced by one commit, `583f5d2`, whose only
change is `tasks/todo.md` (12 insertions, 1 deletion): `be824dc` remains its ancestor and no code,
test or configuration differs, so the results above hold for both tips. This lane keeps its commit
on `be824dc`, the commit the card names.

## Environment

| Fact | Value |
|---|---|
| Platform | Windows, `python`/`uv`/`node` on the PATH |
| Python | 3.14.3 (`uv run python --version`, exit `0`) |
| Package manager | uv 0.10.9; backend venv synced from `uv.lock`, `uv sync --frozen` audited 47 packages |
| Backend tool pins | ruff 0.17.6, mypy 2.4.1, pytest 9.2.0 (exact pins in `backend/pyproject.toml`, resolved by `uv.lock`) |
| Node / npm | 24.14.1 / 11.19.0 |
| Frontend build and test stack | Vite 7.3.8, Vitest 5.1.2, Playwright 1.65.2, openapi-typescript 7.13.0, Chromium build 1255 (present under `~/AppData/Local/ms-playwright`) |
| Frontend install | present and lockfile-exact: 413 committed lockfile entries = 1 root + 362 installed + 50 platform-optional packages for other operating systems; 0 installed entries missing from the lockfile and 0 version/resolved/integrity mismatches (`node …/lockfile-check.js`, exit `0`) |
| Python encoding | `PYTHONIOENCODING=utf-8` for every Python command |
| Migration database | fresh `…\rwcp13.bfiodM\cp13-migrate.db`, absent before `check-migrations` |
| Verify database | fresh `…\rwcp13.bfiodM\cp13-verify.db`, absent before `verify` |
| LLM mode / base URL / model / key | no `ROLEWARD_LLM_*` variable set; the suite ran in its default offline mode and the `live` test was deselected |
| Owner credential | `DEPLOY_API_KEY` present in the process environment, never referenced by any command, echoed or written |

Each command ran in its own shell from the directory named in its section. Row numbers order the
document by suite, not by execution time; the one order that matters — the build before the bundle
scan — is stated where it applies.

## Commands and results

### Backend, from `backend/`

| # | Command | Exit | Headline numbers |
|---|---|---|---|
| 1 | `uv sync --frozen` | `0` | audited 47 packages, 3 ms, nothing installed — venv already matched `uv.lock` |
| 2 | `uv run ruff check .` | `0` | `All checks passed!` |
| 3 | `uv run ruff format --check .` | `0` | 303 files already formatted |
| 4 | `uv run mypy roleward` | `0` | no issues in 152 source files |
| 5 | `uv run pytest -q` | `0` | 3043 passed, 1 skipped, 1 deselected, 13 warnings, 87.64 s |
| 6 | `uv run pytest tests/invariants/test_i2_i4_golden.py tests/invariants/test_i2_i4_isolation.py -q` | `0` | 22 passed, 1 warning, 3.42 s |
| 7 | `uv run python -m roleward.dev check-migrations` | `0` | 5 revisions checked, `problems: []`, `status: clean` |
| 8 | `uv run python -m roleward.dev export-schemas --check` | `0` | `problems: []`, `status: clean` |
| 9 | `uv run python -m roleward.dev export-openapi --check` | `0` | `problems: []`, `status: clean`, file `openapi.json` |
| 10 | `uv run python -m roleward.dev check-fixtures` | `0` | 3 scenarios, `problems: []`, `status: clean` |
| 11 | `uv run python -m roleward.dev verify` | `0` | migrated, 3 of 3 probes pass, `problems: []`, `status: clean` |

Rows 7 and 11 ran with `ROLEWARD_DB_PATH` pointed at the fresh temporary files named above.

### Frontend and browser, from `frontend/`

| # | Command | Exit | Headline numbers |
|---|---|---|---|
| 12 | `npm run gen:api` | `0` | regenerated from `../backend/openapi.json`, openapi-typescript 7.13.0, 131.9 ms |
| 13 | `git diff --exit-code -- src/api/generated.d.ts` | `0` | no diff — the committed client equals the regenerated one |
| 14 | `npm run typecheck` | `0` | `tsc --noEmit`, no output |
| 15 | `npm run lint` | `0` | `eslint .`, no output |
| 16 | `npm run test -- --run` | `0` | 30 test files, 507 tests passed, 14.22 s |
| 17 | `npm run build` | `0` | `tsc --noEmit` plus `vite build`, 491 modules, 1.96 s, sizes below |
| 18 | `npm run test:e2e` | `0` | 36 tests in 3 files passed, 8 workers, 25.2 s |
| 19 | `npx playwright install chromium` | `0` | no output: Chromium 1255 already installed, nothing downloaded |

Row 19 is the plan §10 browser prerequisite, run because the browser suite depends on it; it
reported an already-satisfied install rather than a fresh download.

### Secret scan and strict types

| # | Command | Directory | Exit | Headline numbers |
|---|---|---|---|---|
| 20 | `uv run pytest tests/security/test_secret_handling.py -q` | `backend/` | `0` | 8 passed, 1 warning, 5.25 s |
| 21 | `npx --no-install pyright` | repository root | `0` | 0 errors, 0 warnings, 0 informations |

Row 20 ran after row 17, so the bundle sweep scanned the freshly built `frontend/dist` rather than
an absent directory: 3 files (`index.html`, one CSS asset, one JavaScript asset), 0 credential-shaped
and 0 configuration-term offenders against 1 credential pattern and 4 configuration terms
(`VITE_`, `ROLEWARD_`, `api_key`, `Bearer `).

### Preparation and inspection commands

| # | Command | Exit | Result |
|---|---|---|---|
| 22 | `npx playwright test --list` | `0` | 36 tests in 3 files (i1 journey 10, I2–I4 journey 10, shell 16) |
| 23 | `uv run pytest -m live --collect-only -q` | `0` | 1 of 3045 tests collected, 3044 deselected; collection only, no test body executed |
| 24 | `uv run python --version` | `0` | Python 3.14.3 |
| 25 | `node C:/Users/abaza/AppData/Local/Temp/rwcp13.bfiodM/lockfile-check.js C:/Users/abaza/orca/workspaces/roleward/comber/frontend` | `0` | 413 committed entries, 362 installed, 50 platform-optional not applicable, 0 missing, 0 mismatched fields |
| 26 | `curl -s -o /dev/null -w "http_code=%{http_code}\n" --max-time 3 http://127.0.0.1:5173/` | `7` | `http_code=000`: no server on the IPv4 address the suite probes; re-probed after the suite, unchanged from before it |
| 27 | `curl -s -o /dev/null -w "http_code=%{http_code}\n" --max-time 3 "http://[::1]:5173/"` | `0` | `http_code=200`: the other checkout's dev server answers on the IPv6 loopback, unchanged from before the suite |

Rows 22–27 are the inspection steps behind the counts and environment claims above; none of them
runs a test body or contacts a provider.

## Backend totals

**3045 collected = 3043 passed + 1 skipped + 1 deselected.** The arithmetic is stated because it
proves nothing else was silently filtered: the collection total from row 23 is 3045, and the default
suite's own summary accounts for all 3045.

| Outcome | Count | Reason |
|---|---|---|
| passed | 3043 | — |
| skipped | 1 | `tests/invariants/test_fixtures_frozen.py:453`, test `test_symbolic_link_inside_a_scenario_fails`: the platform cannot create a symbolic link, so that case is skipped by the test itself. Pre-existing Windows privilege limitation, recorded at CP11 and unchanged here. |
| deselected | 1 | the single `live`-marked test in `tests/live/test_deploy_gateway.py`, excluded by the committed `addopts = -m 'not live'`. Never executed; no provider call in this card. |
| warnings | 13 | 1 × `StarletteDeprecationWarning` from `fastapi/testclient.py:1` (`httpx` TestClient) and 12 × SQLAlchemy `DeprecationWarning` (default datetime adapter, Python 3.12+) raised through `tests/adapters/test_i2_i4_assets.py`. Both are dependency-level and pre-existing. |

The I2–I4 invariant pair (row 6) passed all 22 of its tests in 3.42 s, with the one Starlette warning
and no skip.

## Frontend and browser totals

| Suite | Files | Tests | Result |
|---|---|---|---|
| Vitest (`vitest --run`) | 30 | 507 | 507 passed, 0 failed, 0 skipped |
| Playwright (`playwright test`) | 3 | 36 | 36 passed, 0 failed |

The Playwright run covers every browser spec in the tree, not only the journey: `i1-journey.spec.ts`
(10), `i2-i4-journey.spec.ts` (10) and `shell.spec.ts` (16). The I2–I4 journey's own ten are the
seven per-route axe checks, the keyboard-only route sweep, the register→analyse→plan→study→assess→export
journey and the account-deletion test, and all ten passed.

## Build artefacts

`npm run build` transformed 491 modules and finished in 1.96 s:

| Artefact | Size | Gzip |
|---|---|---|
| `dist/index.html` | 0.41 kB (405 bytes) | 0.27 kB |
| `dist/assets/index-ClB4vwuA.css` | 62.05 kB (62 051 bytes) | 8.36 kB |
| `dist/assets/index-D_n6fc-Z.js` | 920.57 kB (920 567 bytes) | 265.33 kB |

Vite printed its chunk advisory on the JavaScript asset:

```text
(!) Some chunks are larger than 500 kB after minification. Consider:
- Using dynamic import() to code-split the application
- Use build.rollupOptions.output.manualChunks to improve chunking: https://rollupjs.org/configuration-options/#output-manualchunks
- Adjust chunk size limit for this warning via build.chunkSizeWarningLimit.
```

**This advisory is pre-existing.** It is recorded as F-10 at I1 CP10 (`docs/evidence/i1/cp10/README.md`,
which already named a 665.22 kB main chunk over Rollup's 500 kB threshold) and carried unchanged
through CP11. The size grew to 920.57 kB because the I2–I4 routes and Markdown stack merged on the
milestone branch before this card; this card adds no code, so the advisory is inherited, not introduced.

## Migration head and drift gates

`check-migrations` reported `{"checked": 5, "manifest": "manifest.json", "problems": [], "status": "clean"}`.
The migration head is revision **`0005`**, file `migrations/versions/0005_i2_i4_derived.py` (sha256
`70952d6e4c88119e0b8c8b28f55dfa2dd9c499a923e5a3ea030031db46cf3d49` in `manifest.json`), on the chain
`0001 → 0002 → 0003 → 0004 → 0005`.

| Gate | Verdict |
|---|---|
| `check-migrations` | clean: 5 revisions, no problems |
| `export-schemas --check` | clean: committed JSON Schema set matches the contract manifest, no problems |
| `export-openapi --check` | clean: committed `openapi.json` matches the export, no problems |
| `check-fixtures` | clean: 3 scenarios, no problems |
| generated client | no drift: regeneration left `src/api/generated.d.ts` byte-identical |
| `verify` on the fresh database | clean: `migrated: true`, 3 of 3 probes pass, no problems |

`verify`'s three checks, verbatim from its machine-readable summary:

| Check | Facts | Status |
|---|---|---|
| `migration` | current `0005`, head `0005` | `pass` |
| `stale_version` | rejected as `STALE_VERSION` with actual version 1 against expected 2 | `pass` |
| `double_replay` | replayed the stored record with no new version: `profile:0190f3a0-0000-7000-8000-0000000000f1` content hash `1421c57384683e287c76104482ae9b6d585770f3b7822768dc83c2c58f7e0768`, event `event:0190f3a0-0000-7000-8000-0000000000f3`, record version 1, run `run:0190f3a0-0000-7000-8000-0000000000f4` | `pass` |

`verify` also confirmed the fresh database started empty and migrated from `0001` upward: the run
logged each upgrade `0001`–`0005` before the probes, so the migration path was exercised from an
absent file, not from a pre-built one.

## Lint, types and secret scan verdicts

| Tool | Verdict |
|---|---|
| ruff lint | `All checks passed!` over the backend tree |
| ruff format | `303 files already formatted` — no file would change |
| mypy | `Success: no issues found in 152 source files` |
| Pyright (strict config, repository root) | `0 errors, 0 warnings, 0 informations` |
| secret-handling suite | 8 of 8 passed; bundle sweep found 0 offenders in 3 built files |

## Failures and commands not run

**Failures: none.** Every gate command exited `0`, and no command was retried, adjusted or re-run to
reach that state. The one non-zero exit in this document is row 26 (`curl`, exit `7`), the expected
connection-refused result of probing an address where no server listens; it reports an environment
state, not a failed gate, and is the evidence behind the last section's note. There is therefore no
gate failure output to record.

Deliberate omissions, each stated so it is not mistaken for a pass:

1. **`npm ci`** (listed by plan §10) was **not run**. The card's command list omits it, and this
   worktree already held a lockfile-exact install — 362 installed packages, 0 missing from the
   committed lockfile, 0 version/resolved/integrity mismatches (row 25), with Chromium already present.
   `npm ci` deletes `node_modules` and reinstalls it, so running it would have rewritten the
   dependency tree for no evidential gain, and this card is scoped to recording state, not
   reinstalling it. The install is evidenced by row 25 rather than assumed.
2. **`npm run test:e2e -- tests/e2e/i2-i4-journey.spec.ts`** (plan §10's scoped form) was **not run
   separately**. The card specifies the full `npm run test:e2e`, a superset that includes those ten
   tests; the full run passed all 36, so the scoped result is subsumed, not claimed as its own run.
3. **Live-marked tests were never executed.** They appear only as the 1 deselected test of 3045 and
   as collection counts from row 23 (`--collect-only`); no test body from `tests/live` ran. No
   `ROLEWARD_LLM_*` variable was set, so there was no live configuration to bind, and the card made
   no provider request.

## Pre-existing issues and environment notes

Nothing below was caused by this card, which changes no code.

| Item | Detail |
|---|---|
| Windows symlink skip | `test_fixtures_frozen.py:453`; the platform cannot create the symbolic link the case needs. Same skip recorded at I1 CP10 and CP11. |
| Dependency deprecation warnings | 1 Starlette `httpx` TestClient deprecation, 12 SQLAlchemy default-datetime-adapter deprecations. Emitted by installed dependencies, not by repository code. |
| Chunk-size advisory (F-10) | JavaScript asset at 920.57 kB against Rollup's 500 kB threshold; inherited from I1 and grown by milestone content, not by this card. |
| Stale dev server on `[::1]:5173` | Probed before the browser run: `http://127.0.0.1:5173/` answered `000` and `http://[::1]:5173/` answered `200`; re-probed after it with the same result (rows 26–27). The `200` comes from an earlier Vite dev server of a different checkout (`C:\Python Projects\roleward\frontend`, PID 40236) listening on the IPv6 loopback only. The Playwright config probes the IPv4 address, so the readiness check could not reuse that server and Playwright started this tree's own; after the run only the stale IPv6 listener remained, so the suite left no process behind. |
| Test-output directories | `frontend/test-results`, `frontend/playwright-report` and `frontend/dist` were rewritten by the documented commands; all three are ignored by git, and the tracked tree stayed clean. |

## Acceptance

`docs/evidence/i2/cp13/regression-receipt.md` exists, names `be824dc` and every line in it is a
command actually run in this card. `git diff --check` is clean and the card's diff touches only this
file.
