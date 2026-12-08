# Operations runbook

This is the operations document for the private beta of a **local, single-operator, fixture-backed**
build. It is written so an operator who has not read any other document can start, check, migrate,
back up, restore and stop the service, roll it back, answer an incident, take a tester's feedback and
explain the analytics position.

Every command below names the directory it runs from. Nothing here is a deployment: there is no cloud
host, no domain, no TLS certificate, no managed database and no second worker process
([limitations.md](limitations.md)). Where a step depends on a card that is not merged, the step says
so and the manual path that exists today is given instead.

**Conventions used throughout.**

- `<repo>` is the repository root. `<backend>` is `<repo>/backend`.
- Commands are shown for a POSIX shell inside the repository; a PowerShell operator sets environment
  variables with `$env:NAME='value'` and otherwise runs the same programs.
- `PYTHONIOENCODING=utf-8` is set for every Python command on Windows.
- `ROLEWARD_DB_PATH` is the SQLite file and `ROLEWARD_STORAGE_PATH` is the private storage directory,
  as [`.env.example`](../../../../.env.example) records them. **This document never prints a value an
  operator sets.** Copy `.env.example` to `.env` (gitignored) and fill it there.
- No command in this document is claimed as run unless the status table at the end of a step says it
  was. Where something is documented but unrun, the step says "not run here".

### The settings an operator sets

Names only, with what each one decides. `.env.example` holds the default of every line; this document
never prints a path, a key, a model identifier or an endpoint address.

| Setting | What it decides |
|---|---|
| `ROLEWARD_ENV` | Environment name. The `dev` value enables the dev-only fixture routes the shell's fixture screen calls; it is a local value and never an internet-facing one. |
| `ROLEWARD_LLM_MODE` | `fixture` (the default) answers from committed synthetic fixtures and opens no socket; `live` calls the configured provider and needs the three settings below. |
| `ROLEWARD_LLM_BASE_URL`, `ROLEWARD_LLM_MODEL`, `ROLEWARD_LLM_API_KEY` | The provider endpoint, model and credential. Empty in fixture mode. The key is a `SecretStr`: never rendered, logged, exported or pasted anywhere. |
| `ROLEWARD_DB_PATH` | The one SQLite file. Every backup, restore and migration step in this document reads it. |
| `ROLEWARD_STORAGE_PATH` | The private storage directory. The telemetry sink writes inside it. |
| `ROLEWARD_TELEMETRY_MODE` | `off` (the default) installs a sink that writes nothing and creates no directory; `local` appends one allowlisted JSON line per event (§10). |
| `ROLEWARD_SEARCH_MODE`, `ROLEWARD_SEARCH_PROVIDER`, `ROLEWARD_SEARCH_API_KEY` | Fixture search (the default) or the live provider family, and the optional paid-search credential. Not needed for the fixture build. |
| `ROLEWARD_AUTH_MAX_FAILURES`, `ROLEWARD_AUTH_FAILURE_WINDOW_SECONDS`, `ROLEWARD_AUTH_LOCKOUT_SECONDS` | The per-address sign-in throttle. Per process and in memory; a restart starts a fresh budget. |
| `ROLEWARD_OPERATION_LEASE_SECONDS`, `ROLEWARD_OPERATION_MAX_ATTEMPTS` | The operation-run lease and attempt cap. |
| `ROLEWARD_OWNER_*_LIMIT`, `ROLEWARD_RETRIEVAL_CEILING` | Per-owner operation ceilings and the passage ceiling of one retrieval. |
| `ROLEWARD_LIVE_BUDGET_USD` | The live-model budget ceiling. The setting may lower the milestone's hard cap but never raise it. |
| `ROLEWARD_SEARCH_MAX_*`, `ROLEWARD_SEARCH_TIMEOUT_SECONDS`, `ROLEWARD_LLM_TIMEOUT_SECONDS`, `ROLEWARD_LLM_MAX_RETRIES` | Request budgets and timeouts. |
| `ROLEWARD_DEPLOY_DB_PATH`, `ROLEWARD_DEPLOY_API_PORT`, `ROLEWARD_DEPLOY_WEB_PORT` | Read by `deploy/compose.yaml` only, never by the application. |

---

## 1. Start

The API never migrates and never creates a database on start
(`backend/roleward/api/__main__.py` states the reason: a process that started against an unmigrated
file must fail a request rather than silently alter a schema). So a **first** start is
`§3 migrate` followed by `§1`, and every later start is `§1` alone.

### 1a. The local process shape

From `<backend>`, with `.env` already holding the operator's values:

```bash
cd backend
uv sync --frozen                     # recreate .venv exactly from uv.lock
uv run alembic upgrade head          # first start only; see §3 for the full migrate step
uv run python -m roleward.api        # binds 127.0.0.1:8000
```

`uv run python -m roleward.api --host 127.0.0.1 --port <port>` moves the bind address; the port must
be between 1 and 65535. `uv run python -m roleward.api --check` constructs the application from the
configured settings, prints one confirmation line and exits `0` without binding a socket — that is the
cheapest way to prove a configuration is loadable before serving it.

`uv sync --frozen` is the rule: it installs exactly `uv.lock`. A bare `uv sync` is only for a
deliberate dependency change followed by `uv lock`, which is a code review, not an operational step.

The web shell is a separate process during development: from `<repo>/frontend`, `npm run dev` serves
on port 5173 and proxies `/api` to the API above, so the browser talks to one origin.

### 1b. The container shape

The same pair can run as containers on one machine with a migrate step that must exit `0` before the
API is created. Run from the repository root:

```bash
docker compose -f deploy/compose.yaml config            # resolve the configuration; needs no daemon
docker compose -f deploy/compose.yaml up --build        # build, migrate, then serve
docker compose -f deploy/compose.yaml down              # stop, keeping the named volume
docker compose -f deploy/compose.yaml down -v           # stop and DISCARD the local database
```

`down -v` is the one command in this runbook that destroys data. The SQLite file, its `-wal`/`-shm`
companions and the private storage tree all live on the `roleward-data` volume, so `-v` removes all
three.

The API is published on `127.0.0.1:8000` and the shell on `127.0.0.1:8080`, both loopback only. There
is no TLS, no domain and no access control in front of them; do not republish either port on a routable
interface.

### 1c. What this machine actually did

| Step | Result |
|---|---|
| `docker compose -f deploy/compose.yaml config --quiet` | exit 0. The compose file parses and resolves. |
| `docker info --format '{{.ServerVersion}}'` | Docker server `29.10.1`; `docker compose version` reports `v5.8.1`. **The daemon is up.** An earlier reading of this machine, recorded in [`deploy/README.md`](../../../../deploy/README.md), found the daemon down and no image built; that was true then and is deliberately not restated as a current limitation. |
| `uv run python -m alembic upgrade head` against a temporary database | exit 0, revisions `0001`–`0005` applied. |
| `python -m roleward.api --host 127.0.0.1 --port <free port>` | served; `GET /healthz` and `GET /api/v1/meta` both answered `200`. |
| The same process stopped by terminating its PID | the port stopped answering (`URLError` on the next probe). |
| `docker compose -f deploy/compose.yaml up --build` | **not run in this card.** The image build is being verified separately, and `deploy/README.md` is the record for it; this pack does not claim a build or a container start. |

So the **process** shape is proved on this machine. The **container** shape is parsed and its daemon
verified present, but this card built no image and started no container: the outstanding check is one
`docker compose up --build`, recorded where the build happens rather than duplicated here.

---

## 2. Health check

Two probes, both unauthenticated and both cheap.

```bash
# liveness: does this process accept a request?
curl -s http://127.0.0.1:8000/healthz
# {"schema_version":1,"status":"ok"}

# composition: which mode and environment is this process running?
curl -s http://127.0.0.1:8000/api/v1/meta
```

`/healthz` reads **no** database, **no** filesystem and **no** provider, on purpose: a probe must never
restart a healthy process because the volume or the model was briefly unavailable. It therefore does
**not** tell you the database is migrated or reachable.

To check the database, use a read that touches it:

```bash
cd backend
uv run python -m roleward.dev verify        # migration head, stale-version rejection, receipt replay
uv run python -m roleward.dev check-migrations   # the recorded SHA-256 of every revision file
```

`check-migrations` prints one JSON line: `{"checked": <n>, ..., "status": "clean"}` when the revision
files match the manifest, and a non-empty `problems` list when they do not. A non-clean result means a
migration file changed after release; treat it as a release blocker, not a warning.

For the container shape, `docker compose ps` shows both health checks: the API's own `/healthz` probe
and nginx answering `/nginx-health`.

**In this build's run:** `GET /healthz` answered `200` with `{"schema_version":1,"status":"ok"}`,
`GET /api/v1/meta` answered `200`, `check-migrations` reported clean over five revisions, and
`roleward.dev verify` against a fresh temporary database exited `0`: it migrated the file, reported
`"migrated": true` and passed all three probes (`migration`, `stale_version`, `double_replay`).

---

## 3. Migrate

Migrations are the **only** way the schema changes, and they are an explicit step, never automatic.
Run from `<backend>`:

```bash
cd backend
uv run python -m roleward.dev check-migrations   # refuse a revision file that changed after release
uv run alembic upgrade head                      # apply pending revisions
```

The two commands are joined with `&&` in the container shape, so a failed manifest check stops before
the upgrade. Either failure exits non-zero and the container shape refuses to start the API.

**Before any migration on data you care about, take a backup (§4).** A forward migration that goes
wrong is recovered by restoring the copy, not by editing rows.

**What this build's run proved:** `check-migrations` clean over five revisions and
`alembic upgrade head` exit 0 on a fresh temporary database, applying `0001`–`0005`. A second
`upgrade head` on the same file was a no-op, and `roleward.dev verify` on a fresh file reported the
head `0005` with the probes green (§2).

---

## 4. Back up

Today there is exactly one documented backup: a `VACUUM INTO` copy of the SQLite file. There is **no
schedule, no retention enforcement and no `backup` command yet — those land in B5.03.** The manual
procedure and its proof are in [backup-drill.md](backup-drill.md); this section is the operational
summary.

```bash
# stop writes first: quiesce the API process (§6) so no writer is mid-transaction
cd backend
uv run python - <<'PY'
"""Copy the configured database to a dated file with VACUUM INTO."""
import os, pathlib, sqlite3
from datetime import UTC, datetime

source = pathlib.Path(os.environ["ROLEWARD_DB_PATH"])
stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
target = source.with_name(f"{source.stem}-backup-{stamp}.sqlite3")
if target.exists():
    raise SystemExit(f"{target.name} already exists; refusing to overwrite a backup")
connection = sqlite3.connect(source)
connection.execute("VACUUM INTO ?", (str(target),))
connection.close()
print("wrote", target.name, target.stat().st_size, "bytes")
PY
```

Three rules:

1. **Quiesce first.** `VACUUM INTO` takes a consistent snapshot, but a copy taken across an in-flight
   write is a copy of an unknown moment. Stop the API, or accept that the copy is as of the moment it
   started.
2. **The copy is not encrypted and holds everything** — accounts, sessions, journeys, private uploads
   and the spend ledger. Treat a backup file with the same care as the live database.
3. **The 14-day value is an obligation, not behaviour.** Nothing expires a backup file. Until B5.03
   lands, the operator deletes old copies by hand and records that deletion.

Move the copy off the volume you are about to change before a migration or a restore, and keep its date
stamp in the name: the restore step (§5) reads the newest copy by that pattern, and a copy without one is
not findable.

**In this build's run:** a `VACUUM INTO` copy of a freshly migrated database was taken, and
`PRAGMA integrity_check` on the copy returned `ok`. Copy size was 286,720 bytes for an empty schema. No
schedule exists and none was claimed. The exact drill, with its four checks and their results, is in
[backup-drill.md](backup-drill.md) §3.

---

## 5. Restore

A restore is: stop the API, keep the damaged file, put the copy in the configured path, prove the copy,
then start. Full drill with every assertion in [backup-drill.md](backup-drill.md).

```bash
# 1. stop writes
#    (container shape: docker compose -f deploy/compose.yaml stop api)

# 2. move the current file aside rather than overwriting it
cd backend
uv run python - <<'PY'
"""Move the live database and its WAL companions aside so the copy can be restored."""
import os, pathlib, shutil
live = pathlib.Path(os.environ["ROLEWARD_DB_PATH"])
damaged = live.with_name(live.name + ".damaged")
shutil.move(str(live), str(damaged))
for suffix in ("-wal", "-shm"):
    companion = pathlib.Path(str(live) + suffix)
    if companion.exists():
        shutil.move(str(companion), str(damaged) + suffix)
print("moved the live file aside")
PY

# 3. restore the newest copy to the configured path and prove it
uv run python - <<'PY'
"""Restore the newest backup copy and assert integrity, head and table count."""
import os, pathlib, shutil, sqlite3

live = pathlib.Path(os.environ["ROLEWARD_DB_PATH"])
copies = sorted(live.parent.glob(f"{live.stem}-backup-*.sqlite3"))
if not copies:
    raise SystemExit("no backup copy found; do not invent one")
newest = copies[-1]
shutil.copy2(newest, live)
connection = sqlite3.connect(live)
print("restored from:", newest.name)
print("integrity_check:", connection.execute("PRAGMA integrity_check").fetchone()[0])
print("foreign_key_check rows:", len(connection.execute("PRAGMA foreign_key_check").fetchall()))
print("head:", connection.execute("SELECT version_num FROM alembic_version").fetchone()[0])
tables = [
    row[0]
    for row in connection.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
    )
]
print("table count:", len(tables))
connection.close()
PY

# 4. bring the schema to head if the copy predates a revision, then start (§1)
uv run alembic upgrade head
```

A restored copy that reports `integrity_check: ok`, zero foreign-key violations, a head of `0005` and
25 application tables is a good copy for this build.

**In this build's run:** the three blocks §4 and §5 print were executed in order against a temporary
database, exactly as written: the dated copy was written (286,720 bytes), the live file was moved aside,
the newest copy was restored, and the restored file reported `integrity_check: ok`, 0 foreign-key
violations, head `0005` and 25 tables. `alembic upgrade head` against a copy exited 0 with integrity
still `ok`. It was **not** proved against a copy that held learner data, and no live restore was
performed on this machine's shared database.

---

## 6. Stop

- **Process shape:** terminate the server process. On Windows, find the listener and end it:

  ```bash
  netstat -ano | grep "127.0.0.1:<port>" | grep LISTENING
  taskkill //F //PID <pid>
  ```

  Prefer a graceful stop (Ctrl-C in the serving terminal, or the service manager's stop signal) so the
  SQLite WAL is checkpointed; `taskkill //F` is the fallback when the terminal is gone. Confirm the port
  no longer answers before you take a backup or move the file.

- **Container shape:** `docker compose -f deploy/compose.yaml down` stops everything and keeps the
  volume; `down -v` also deletes it. `stop` alone stops containers without removing them.

- **Nothing else holds state.** The live search cache is in-process memory, so it ends with the
  process. There is no scheduler, no background job and no queue to drain.

---

## 7. Rollback

Two different rollbacks, and they are not interchangeable.

### 7a. Application rollback (the routine one)

An application change is rolled back by serving the previous revision of the code against the same
database:

1. **Check the schema.** If the release you are backing out also moved the schema, the older code may
   not understand the newer file. Either keep the newer schema (if the old code tolerates it) or
   restore the pre-release copy (§5). Compare with `alembic current` and `alembic heads`.
2. **Stop the process** (§6).
3. **Reinstate the previous tree and its locked dependencies:**

   ```bash
   cd <repo>
   git log --oneline -n 5          # identify the revision you are returning to
   git checkout <previous-revision>
   cd backend && uv sync --frozen   # install exactly that revision's uv.lock
   ```

   In the container shape, rebuild the images from that revision instead; there is no registry, so
   the images exist only on the machine that built them.
4. **Start** (§1) and **health-check** (§2).
5. **Record** the rollback: the from and to revisions, the reason, the database file you served and
   whether a restore was needed.

A rollback that needs a schema change and a data change is not a rollback; it is a restore. Say which
one you did.

### 7b. Schema rollback (the one you should avoid)

The repository treats migrations as **forward-only and reviewed**; each revision file's SHA-256 is
recorded in `backend/migrations/manifest.json`, so editing an applied revision is refused by
`check-migrations`. That is the rule, and the documented recovery is **restore the pre-change copy**,
not run the schema backwards over data you intend to keep.

Alembic still carries one `downgrade()` per revision, and this card exercised one on a scratch database:
`alembic downgrade -1` from `0005` exited 0, the head became `0004` and integrity stayed `ok`. Downgrade
drops every object the revision created — for `0005` that is the whole I2–I4 derived set — so **on a
database you care about, treat downgrade as a last resort that destroys derived data**, and only after a
verified backup.

If you do use it:

```bash
cd backend
uv run python -m roleward.dev check-migrations   # nothing changed since release
alembic downgrade -1                             # or: alembic downgrade <revision>
uv run python -m roleward.dev verify
```

Then state in the incident record exactly which revisions were reversed and which data families the
downgrade removed.

---

## 8. Incident response

This build has **one operator** — the owner — and no on-call rotation, no paging, no monitoring service
and no second responder. That is a limitation, not an arrangement: the steps below name the one role
that exists, and every "owner" step is the same person. A private beta with a real tester must not run
without that person reachable, because nobody else can stop the process or restore a copy.

### 8a. Severity and first action

| Severity | Example | First action |
|---|---|---|
| S1 — data exposure suspected | A response returned another account's journey, a private upload or a prompt body | **Stop the service now (§6).** Preserve the database file and the log stream; do not clean up. Notify the owner and, if a tester's data was involved, the tester. |
| S2 — data loss or corruption | `integrity_check` not `ok`, a restore needed, a deletion removed the wrong scope | Stop writes, back up the damaged file, restore the newest good copy (§5), then investigate from the preserved file. |
| S3 — service unavailable | `/healthz` fails, the port is closed, the database is unmigrated | Check §2, then the process's own log stream. Restart or roll forward; no tester notification unless it lasts. |
| S4 — single request failing | One route answers a typed error, one operation refuses | Reproduce with the request identifier (`X-Request-ID`, see §8c), read the log line for that identifier, fix and re-release. |

An S1 or S2 is reported to the owner immediately and recorded even when it turns out to be a false
alarm.

### 8b. Who owns each step

| Step | Owner | What it produces |
|---|---|---|
| Detect | Operator (owner) | The failing probe, the tester report or the log line, with its request identifier |
| Decide severity | Operator | One of S1–S4, written down with the time |
| Contain | Operator | The service stopped, the volume untouched, the damaged file preserved |
| Preserve evidence | Operator | A copy of the database file and the log stream for the affected window, kept outside the repository |
| Assess scope | Operator | Which accounts and journeys were affected; whether a backup copy or telemetry file also holds it |
| Notify | Operator | The affected tester, in writing, when their data was involved |
| Fix | Operator | A code change on a branch, or a restore, with the reason recorded |
| Recover | Operator | Service restarted, probes green, a restore proved if one was needed |
| Record | Operator | A short written incident record: time, severity, cause, what was exposed or lost, what changed |
| Follow-up | Owner | The card or limitation entry the incident creates |

### 8c. What is logged

| Stream | What one record carries | Where it goes |
|---|---|---|
| Access log (`roleward.api.middleware`) | Request identifier, method, path, final status, duration in milliseconds | The process's log stream |
| Telemetry, when `ROLEWARD_TELEMETRY_MODE=local` | A closed event name, UTC time, request identifier, matched route template, status, duration, and the typed error code on a failure | `<storage>/telemetry/events-YYYY-MM-DD.jsonl` |
| Input audit (`roleward.api.inputs.audit`) | Action, outcome, typed error code, request / journey / input identifiers, content hash | The process's log stream |
| Budget decision (`roleward.engine.runtime.budget`) | Operation family, decision, ceiling and the count in the window | The process's log stream |
| Failure envelope, to the client | The typed error code and its allowlisted details | The HTTP response |

A request identifier is the join key: every response carries it in the `X-Request-ID` header, the
access log line for that request carries the same value, the telemetry record carries it and the
failure envelope's response carries it in the same header. It is **not** a member of the failure body:
the browser shell does not display it, so a tester reaching it needs the browser's network panel to read
the response header, or the operator reads it from the access log line for the reported moment and route.
Nothing about content is needed to make that join.

### 8d. What is never logged

- Request or response **bodies**, cookies, query strings, form values and **request headers other than
  `X-Request-ID`**. That one inbound header is read, and only when it already matches the correlation
  identifier's own pattern (`^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$`); anything else is replaced with a fresh
  random identifier. It is an opaque correlation value, never content.
- The **email address**, the password, the **session token**, the CSRF value, the owner or journey
  identifier in telemetry.
- **Prompt text, model output, candidate or CV text, job-advert text, notes, answers, source excerpts
  and passage text.** The telemetry record has no field that could carry them, and the engines' budget,
  audit and access records name no content.
- **Credentials**: the provider key and the search key are `SecretStr` settings, masked by every
  rendering, and never written to a log, an error, an artefact or an export.
- **Paths inside a telemetry record.** A telemetry route field is the matched route *template* or the
  fixed `<unmatched>` string, never the requested path.

An operator who needs content to debug must reproduce it from a **synthetic** fixture, not from a
tester's data.

---

## 9. Support and tester feedback

### 9a. The channel

There is **no in-product feedback control, no chat widget and no third-party embed.** A tester reports a
problem through the channel the owner gave them at invitation (a direct message or an issue in a private
tracker). This section does not name an address: the owner sets one channel per cohort and tells each
tester in the invitation.

No tester is invited until they have been told, in writing:

1. This is a private beta of a build that holds **synthetic or tester-created data only**; real CVs and
   real job adverts are not enabled yet ([limitations.md](limitations.md), D-3…D-7).
2. What the build does and does not claim: it prepares, it never certifies and never predicts a hiring
   outcome.
3. How to get their data out (the plan export) and how to have it deleted (account deletion, plus a
   written request for any backup copy).
4. That feedback is read by the owner only, and that a report may be quoted in a follow-up record with
   any personal detail removed.

### 9b. The report template

Ask for five things, and nothing else: what you were doing, what you expected, what happened, the
**request identifier** from the response's `X-Request-ID` header when the tester can reach it (the
browser's network panel shows it; the page itself does not), and the browser and screen size. When the
tester cannot get the header, ask for the approximate time and the page they were on instead, and find
the request identifier in the access log. The request identifier is the one field that makes an incident
traceable; a screenshot alone is not.

The owner never asks a tester to paste their CV, job advert, answers or account email into a report.

### 9c. How a report is recorded

1. **Triage into one of three buckets:** defect, accessibility problem, or product feedback.
2. **Write one entry per report** in the owner's own tracker, holding: date, bucket, severity if a
   defect, the affected route template, the request identifier, one sentence of reproduction, and the
   outcome (released, accepted as a limitation, or declined with a reason).
3. **Strip personal detail before it leaves the tracker.** No account email, no CV or advert text, no
   answer text, no source excerpt and no screenshot showing one.
4. **A defect that reproduces becomes a card**, and the entry links it. A defect that does not reproduce
   stays in the tracker with what was tried.
5. **An accepted limitation is added to** [limitations.md](limitations.md) **in the same change that
   accepts it**, so a tester is never told something the pack contradicts.
6. **Nothing from a tester's report is committed to this repository** except a value already stripped of
   personal detail.

There is no feedback **analytics**: no counter of reports, no satisfaction score and no per-tester
event. The tracker's count is the count.

---

## 10. Analytics plan

### 10a. The stance

- **No anonymous tracking.** There is no analytics SDK, no tag manager, no tracking pixel, no
  fingerprinting and no session recording in the browser bundle. The shell's document declares no
  third-party script, `deploy/nginx.conf` sets no tracking header and no `Server` banner, and the API's
  content security policy allows no resource at all. A search of the shell's sources for analytics
  clients returns nothing.
- **No third-party embed.** No hosted chat, no hosted map, no embedded video and no remote font: a
  tester's browser talks to one origin, the same origin that serves the shell.
- **One local event sink**, off by default. `ROLEWARD_TELEMETRY_MODE=local` appends one canonical JSON
  line per event to `<ROLEWARD_STORAGE_PATH>/telemetry/events-YYYY-MM-DD.jsonl`. It opens no socket,
  starts no thread, schedules no work and writes no database row. `off` is the default and produces no
  file and no directory.
- **Server-chosen facts only.** A record is a closed event name, a UTC instant, a request identifier and
  the few typed facts its event's allowlist row permits. There is no free-text field, no caller-supplied
  event name and no payload member; a record carrying a field outside its row is refused when it is
  constructed.

### 10b. The allowlisted events and fields

The vocabulary is closed in `backend/roleward/api/telemetry.py`. `ALLOWED_FIELDS` is the one allowlist,
and a test fails if a new event is added without a row.

| Event | Fields it may carry |
|---|---|
| `request_completed` | method, route template, status, duration |
| `request_failed` | method, route template, status, duration, typed error code |
| `account_registered` | route template, status |
| `session_started` | route template, status |
| `session_ended` | route template, status |
| `journey_created` | route template, status |
| `journey_updated` | route template, status |
| `plan_generated` | route template, status, operation name |
| `plan_approved` | route template, status, operation name |
| `source_pack_prepared` | route template, status, operation name |
| `notebook_sources_selected` | route template, status, operation name |
| `retrieval_completed` | route template, status, operation name, passage count |
| `lesson_materialised` | route template, status, operation name |
| `study_session_started` | route template, status, operation name |
| `tutor_turn_committed` | route template, status, operation name |
| `attempt_submitted` | route template, status, operation name |
| `attempt_assessed` | route template, status, operation name |
| `evaluation_reviewed` | route template, status, operation name |
| `exposure_recorded` | route template, status, operation name |
| `journey_exported` | route template, status, operation name |
| `journey_deleted` | route template, status, operation name |
| `budget_refused` | route template, status, operation name, typed error code |

Each record also carries its event name, its UTC instant and the request identifier. Every field above
except those three is optional and is absent when the event does not have it.

**No field can carry content.** There is no member for a message, an answer, a title, a query, an
excerpt, an email, an owner or journey identifier, a token, a ceiling or a provider payload.

The M5 domain events a later card will add (`onboarding_step_reached`, `onboarding_step_completed`,
`skill_profile_saved`, `goal_saved`, `goal_targets_revised`, `learning_path_derived`,
`path_change_previewed`, `path_change_applied`, `path_step_skipped`) are **pending X5.07** and do not
exist in this build. Do not read this table as their allowlist.

### 10c. Reading the sink

```bash
# count today's events without printing any line
cd backend
uv run python - <<'PY'
"""Print per-event counts from one telemetry file, never a record body."""
import collections, json, os, pathlib
directory = pathlib.Path(os.environ["ROLEWARD_STORAGE_PATH"]) / "telemetry"
for path in sorted(directory.glob("events-*.jsonl")):
    counts = collections.Counter(
        json.loads(line)["event"] for line in path.read_text(encoding="utf-8").splitlines() if line
    )
    print(path.name, dict(sorted(counts.items())))
PY
```

Retention of these files is **30 days as an obligation**, implemented only as a callable helper
(`purge_expired`) that nothing calls. Until B5.01 lands, an operator deletes old files by hand; see
[retention.md](retention.md).

**Run here:** the sink was exercised on this machine with `ROLEWARD_TELEMETRY_MODE=local` against a
temporary storage path and a temporary database. Two requests produced exactly two lines in
`events-<utc-day>.jsonl`: `request_completed` for `GET /healthz` (200) and `request_failed` for
`GET /api/v1/journeys` (401, `error_code: UNAUTHENTICATED`). Each line carried the event, the UTC
instant, the request identifier, the method, the route template, the status and the duration — and no
path parameter, header, body, email, token or identifier of an owner or journey. That is the allowlist
holding in practice, not just in the table. The counting block above was run separately against a
three-line synthetic file and printed `{'request_completed': 2, 'request_failed': 1}` without echoing a
record body.

### 10d. How a tester's feedback is recorded, in one sentence

A tester's report is recorded as an entry in the owner's tracker holding the bucket, the route
template, the request identifier and one line of reproduction — never their content, their address or
their account email — and a defect that reproduces becomes a card, while an accepted limitation is
added to [limitations.md](limitations.md) in the same change.

### 10e. What this build cannot tell you

No funnel, no retention cohort, no per-tester activity, no page-view count, no dwell time and no
satisfaction score. The build deliberately cannot answer "how many testers reached the export", because
the telemetry record carries no owner or journey identifier. If the beta needs an answer to that
question, the owner counts it from invitations and reports, and writes down that it is a manual count.
