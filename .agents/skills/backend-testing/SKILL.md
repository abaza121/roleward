---
name: backend-testing
description: Designs, runs and interprets Python backend tests for Roleward (FastAPI API, engine, SQLite persistence, adapters). Use when adding or changing backend code, when a test fails, when proving authorization scoping, idempotency, migrations, schema drift or streaming behaviour, or when asked whether backend behaviour is correct. Covers pytest commands, offline fixtures, the scripted model gateway and the evidence required before claiming a pass.
---

# Backend testing

## Ground rules

- A test run is the only evidence that backend behaviour works. "It should work" is not a result.
- This repository is specifications first. If `backend/pyproject.toml` or `uv.lock` is missing, the A2
  scaffold has not landed: say so and stop. Do not create a parallel runner, `requirements.txt`, a
  second virtual environment or ad-hoc scripts.
- Follow the `test-driven-development` skill: write the failing test first, then the smallest change
  that passes, then refactor. For a bug, reproduce it before fixing it.
- Offline, deterministic, synthetic data only. No live provider, no real CVs or job descriptions, no
  network. The live suite is out of scope until the project explicitly enables it.

## Commands

Run from the repository root; the venv is managed by uv.

```bash
uv sync --frozen                              # after a lockfile or dependency change
uv run pytest -q                              # default suite; live tests excluded implicitly
uv run pytest tests/contract -q               # narrowest layer first
uv run pytest tests/api -q -k idempotency     # one behaviour
uv run pytest -m live                         # opt-in only, needs ROLEWARD_LIVE_TESTS=1 + credentials
uv run ruff check . && uv run ruff format --check .
uv run mypy roleward
uv run python -m roleward.dev check-migrations
(cd backend && uv run alembic upgrade head && uv run alembic check)
uv run python -m roleward.dev verify --db ./test.sqlite3
```

Report the exact command you ran and its result. Never claim a suite passed if it was not executed, and
never report a partial or skipped run as green.

## Layers and where a change belongs

Prefer the lowest layer that can prove the behaviour; climb only when the risk is cross-layer.

| Layer | Location | Proves |
| --- | --- | --- |
| Contract/unit | `tests/contract` | Strict models, validators, typed errors, IDs, clock. |
| Persistence/invariants | `tests/persistence`, `tests/invariants` | Scope filters, short transactions, migrations, FK and uniqueness, append-only history. |
| Adapters | `tests/adapters` | Scripted gateway, invalid output, one bounded repair, unknown usage, redaction. |
| API | `tests/api` | Envelope, status and error mapping, OpenAPI snapshot, streaming final content. |
| Security | `tests/security` | Owner/journey isolation, no secrets in logs or telemetry. |
| Architecture | `tests/architecture/test_boundaries.py` | Engine imports no FastAPI or frontend code; adapters stay behind ports. |

## Fixtures you must reuse

- SQLite in `tmp_path` (or `ROLEWARD_DB_PATH`), never a shared `data/` database. Set WAL, foreign keys
  and a bounded busy timeout as the application does; run migrations rather than calling
  `create_all`.
- `ScriptedGateway` keyed by `(task, prompt_version, output_schema, call_index)`. Assert on the
  request the engine produced, not on a hand-written JSON blob.
- Injected `IdFactory` and clock so fixture manifests hash identically between runs.
- Fixture search adapter; if a behaviour needs a URL, it belongs behind a replaceable adapter and a
  recorded fixture, not a live fetch.
- The socket guard fixture stays enabled. Opt out only in a test that explicitly exists to prove the
  guard, and say so in the docstring.

## Coverage checklist for a change

- **Contracts:** unknown fields rejected; enum and version handling; schema export is stable
  (`uv run python -m roleward.dev export-schemas` then `git diff --exit-code`).
- **Persistence:** every scoped query filters owner/journey before returning rows; no write
  transaction is held across a model, search or HTTP call; deletion removes derived indexes.
- **Idempotency:** replaying the same key returns the recorded result; a conflicting payload fails
  with the documented typed error, not a generic 500.
- **Adapter:** invalid model output is repaired at most once, then fails as `INVALID_MODEL_OUTPUT`;
  missing usage is recorded as unknown, never as zero; secrets never appear in logs or stored payloads.
- **API:** envelope and error codes match the spec; OpenAPI/TypeScript client drift is caught; streamed
  chunks are provisional and only the final validated content is authoritative.
- **Authorization:** a test that requests another owner's or journey's record must fail closed, and a
  missing scope must not default to "all".

## Failure triage

1. Re-run the narrowest failing test and read the whole traceback before editing anything.
2. Classify: wrong test, wrong implementation, wrong fixture, or a specification ambiguity. Only the
   middle two are code changes.
3. Check whether the failure predates your change (`git stash` or a baseline run) and say so.
4. Do not weaken assertions, add `skip`/`xfail`, broaden `pytest.raises`, or delete a test to reach
   green. If a test encodes the wrong behaviour, change it and explain the specification basis.
5. If the engine spec and the implementation disagree, stop and cite the section; do not silently pick
   one.

## Evidence to report

Command(s) run, pass/fail counts, the decisive output lines, files changed, behaviour left unproven
(for example the live provider path), and any pre-existing failure you did not cause. Link the test to
the acceptance criterion or backlog ID it satisfies.
