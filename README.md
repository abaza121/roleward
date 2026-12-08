# Roleward — Starter Kit v0.3

**Prepare for what's next.**

Roleward is a job-specific, source-grounded AI learning workspace that turns a candidate's experience and target role into a feasible curriculum, guided practice and evidence-linked readiness report.

## Current state

Milestone **I0** (contracts and repository foundation) and the first half of delivery phase 1 are
implemented, merged and reviewed; the approved plan, its task list and the exit-criteria evidence are
in [`tasks/plan.md`](tasks/plan.md), [`tasks/todo.md`](tasks/todo.md) and
[`docs/backlog-status.md`](docs/backlog-status.md). Milestone **I1** (ingestion, extraction, gap
analysis) is planned on branch `milestone-I1` and not started here.

What exists and works today:

| Area | What is implemented |
|---|---|
| Contracts | Strict, frozen Pydantic models for knowledge, sources, journeys, planning, evidence, notebook/packs and the operation envelope, exported to committed JSON Schema with a drift gate |
| Persistence | SQLAlchemy 2.1 Core over SQLite, Alembic `0001`–`0003`, scoped record store, append-only journal, deterministic projection rebuild, idempotent commit path |
| Engine | Transport-free operation facade with an enforced import boundary, typed error model, scripted model gateway with exact fixture resolution, structural citation validation |
| API | FastAPI app with typed settings, request IDs, security headers, exhaustive error mapping, `/healthz`, `/api/v1/meta`, dev-only fixture routes, local authentication with sessions and CSRF, owner-scoped journeys, OpenAPI export |
| Web | React 19 + Vite 7 shell with routing, accessible layout, safe Markdown/GFM rendering with citation anchors, journey constraint form with resume |
| Fixtures | Frozen synthetic `backend-01` and `gameplay-01` scenarios, a locked 24-pairing split, reviewer protocol, deterministic pack hashes |
| Privacy and telemetry | Data inventory, retention decision in ADR-007, local allowlisted telemetry sink with redaction |

There is **no product analysis yet**: no job/CV ingestion, requirement extraction, gap analysis or
learning plan. Those are I1 and later milestones. Only synthetic fixture data is accepted; the
no-real-personal-data rule in [`docs/privacy/sign-off-checklist.md`](docs/privacy/sign-off-checklist.md)
still applies.

## Confirmed stack

| Area | Decision |
|---|---|
| Product / repository | Roleward / `roleward` |
| Intelligence engine | Python |
| HTTP API | FastAPI |
| User interface | React + TypeScript + Vite; browser only for learners |
| Demo database | SQLite |
| LLM API | OpenAI-compatible Chat Completions, configurable base URL/model/key |
| Document retrieval | Lexical baseline; proposed SQLite FTS5 |
| Search provider | Undecided; separate adapter |
| Graph/semantic memory | Optional experiments, not alpha dependencies |

## Set up the backend

Prerequisites: [uv](https://docs.astral.sh/uv/) (verified with 0.10.9). `uv` provisions Python 3.14
from `.python-version`, so no separate interpreter install is needed on a machine that uv can manage.

```bash
cd backend
uv sync --frozen              # recreate backend/.venv exactly from uv.lock
uv run pytest                 # offline suite; live tests are excluded by default
uv run ruff check .           # lint
uv run ruff format --check .  # formatting
uv run mypy roleward          # strict type check
```

`uv.lock` is the source of truth for the resolved dependency set; the exact pins and their
constraints are recorded in `tasks/plan.md` §4.4. `uv sync` without `--frozen` is only for a
deliberate dependency change followed by `uv lock`.

The test suite never touches the network. An autouse fixture blocks outbound socket connections and
DNS lookups; only loopback stays available. A live run must be opted into explicitly with
`ROLEWARD_ALLOW_NETWORK=1`, and no live suite exists yet.

Local settings are read from the environment. Copy `.env.example` to `.env` (gitignored) before
configuring anything; `.env.example` holds placeholders only. No provider key is required for the
default `fixture` mode, and no real `.env` file may be committed.

### Run the API locally

Starting the service runs no migration and creates no database: migrate the configured file first,
explicitly, from `backend/`.

```bash
# 1. migrate the configured database once, before the first start
ROLEWARD_DB_PATH=./data/local.sqlite3 uv run alembic upgrade head
# 2. construct the application from the configured settings without binding a socket
uv run python -m roleward.api --check
# 3. serve on 127.0.0.1:8000, the address the browser proxy targets
uv run python -m roleward.api
```

`--host` and `--port` move the bind address (the port must be between 1 and 65535), for example
`uv run python -m roleward.api --port 8123`. The Vite dev server in `frontend/` (`npm run dev`)
proxies `/api` to `http://127.0.0.1:8000`, so during development the browser only talks to one
origin. `--check` constructs the application, prints one confirmation line and exits `0`, so a CI
job can prove the wiring without opening a port.

This is a local development server only: no TLS, one process and no reverse proxy. Production
authentication and hosting remain open decisions.

### Run the local production shape

The API and the built web shell can also run as containers on one machine, with a migrate step that
must succeed before the API starts and a `/healthz` health check on the API:

```bash
docker compose -f deploy/compose.yaml config      # resolve the configuration, no daemon needed
docker compose -f deploy/compose.yaml up --build  # build both images, migrate, then serve
docker compose -f deploy/compose.yaml down -v     # stop and discard the local database volume
```

It is a local production shape, not a deployment: no TLS, domain, cloud provider or managed database.
[`deploy/README.md`](deploy/README.md) documents the ports, the volume, the migration step, the health
check, the limitations and exactly what was verified on this machine.

Before any tester is invited, read the [beta operations pack](docs/evidence/i5/cp15/README.md): the
runbook, rollback and incident steps, the retention schedule, the backup drill, the analytics position
and every open limitation.

## Read in order

1. [MVP PRD](docs/job-readiness-platform-mvp-prd.md) — product scope and acceptance criteria.
2. [Intelligence Design](docs/job-readiness-platform-intelligence-design.md) — knowledge model, evidence policy, LLM roles.
3. [Intelligence Engine Specification](docs/job-readiness-platform-intelligence-engine-spec.md) — operations, contracts, milestones, evaluations.
4. [Learning Knowledge and Research Specification](docs/job-readiness-platform-learning-knowledge-research-spec.md) — source packs, retrieval, citations, NotebookLM-style tutor.
5. [Technical Design](docs/roleward-technical-design.md) — concrete demo stack, module boundaries, persistence, API and Markdown workspace.
6. [Delivery Backlog](docs/job-readiness-platform-delivery-backlog.md) — task-level estimates and release gates.
7. [AGENTS.md](AGENTS.md) — repository instructions for coding agents.
8. [Kickoff Prompt](KICKOFF.md) — first planning handoff, no implementation until a plan is accepted.

The five inherited specification filenames are intentionally unchanged so existing Obsidian links, requirement IDs and references remain valid. Open `docs/` as a vault or copy its Markdown files into a single vault folder. The original personalised curriculum skill ZIP under `reference/` is unchanged and includes its pre-existing validator and PDF helper; it is a design reference, not a runtime dependency of Roleward.

## Delivery assumptions

Technical alpha: 180–240 hours. Complete engine: 502 hours. Full private beta: 892 hours, or 1,071 hours including 20% contingency. These are carried-forward, unvalidated effort estimates, not fixed calendar commitments. The web UI is the learner interface; the CLI/test harness is for developers. Re-estimate after I0 and the first live provider/retrieval spike. Production infrastructure, exact model, search vendor, authentication approach, budget and dependency versions still require decisions.

## Authority

PRD governs product scope; IDD governs intelligence and evidence policy; Engine Spec governs runtime contracts and general tests; LKRES governs source-specific contracts; Technical Design governs selected stack and implementation boundaries; Delivery Backlog governs sequencing and estimates. AGENTS.md and kickoff instructions implement these, not override them. If a substantive conflict remains, record it in an ADR and seek resolution before changing a requirement. Original design pack v0.2.1 remains unchanged outside this archive.
