# Roleward

**Prepare for what's next.**

![CI](https://github.com/abaza121/roleward/actions/workflows/ci.yml/badge.svg)
![Python 3.14](https://img.shields.io/badge/python-3.14-3776AB?logo=python&logoColor=white)
![Node 24](https://img.shields.io/badge/node-24-339933?logo=nodedotjs&logoColor=white)
![React 19](https://img.shields.io/badge/react-19-61DAFB?logo=react&logoColor=black)
![License](https://img.shields.io/badge/license-PolyForm%20Noncommercial-8B2B21)

Roleward turns a goal — a role you want, a project you're building, or a new stack — into a
time-boxed learning plan, then keeps what you have *finished* apart from what you can *show*.

It is a local-first application: a deterministic Python engine, one bounded language model attached
behind a single adapter, a React workspace, and SQLite underneath.

![A walkthrough of the workspace: landing, sign-in, setup, journey, goal and gap, path, plan, notebook, progress, export and data controls](docs/images/journey.gif)

<sub>Captured from the browser suite's fixture journey at 1280 × 800. Every name, advert and answer
is synthetic.</sub>

## What it does

- **Reads the job and the CV.** An advert and your experience become immutable, versioned snapshots
with quoted spans, so every later claim still points at text that exists.
- **Names the gap honestly.** Each goal target carries a *basis* and one *permitted claim*. A skill
your CV never mentions is `unknown` — not a gap.
- **Orders the work.** A topological sort over prerequisite edges produces `learn`, `practise`,
`assess` and `validate` steps. The order is reproducible, not a model's opinion.
- **Budgets the plan.** Activities are scheduled against your real weekly minutes and re-validated:
no week over capacity, no prerequisite out of order, no essential requirement quietly dropped.
- **Sources the lesson first.** Coverage of the objective's facets is checked against retrieved
passages before a word of teaching is written. No source, no lesson.
- **Judges the attempt, not the effort.** A saved answer is marked against a rubric frozen before
submission, and only accepted evidence moves a skill state.

## How it works

![Browser, server and provider zones: the engine facade is the only component with a write path to the record store](docs/images/architecture.png)

The browser renders; it decides nothing. Behind it sit a typed HTTP API and the engine — a
transport-free library of operations, where every call takes a validated request and an
owner-scoped context, and returns a validated result.

The model is reached through a single gateway interface, and nothing else opens a provider
connection. That one seam buys three things: the engine can be tested offline against a scripted
model, a provider can be swapped without touching a rule, and the provider has **no edge to the
store**. It can propose. It cannot persist.

## Defining a gap

![A matrix of four evidence bases against six gap classifications, with nine permitted intersections](docs/images/gap-matrix.png)

The tempting shortcut is to read a CV, notice a skill missing, and call that a gap. A missing
mention is not evidence of absence — it is evidence of nothing, and the difference matters to the
person who has the skill but never wrote it down.

Every gap record carries a **basis** (`documented`, `inferred transfer`, `self-reported`, `unknown`)
and a **classification**, and the contract permits nine of the twenty-four combinations. A basis that
cannot support a claim is not allowed to make it: a CV can establish *you have done this*, never
*you have not*.

A model is also allowed to suspect. `suspected` is reachable only from an inferred transfer or from
silence, it asserts nothing about coverage, and it buys a validation step rather than a study cycle —
a hunch becomes work to do, not a verdict about you.

Self-report is allowed one unusual permission — it can create a *confirmed* gap, because you may
tell Roleward you cannot do something and be believed enough to be scheduled for it. What it can
never do is satisfy a prerequisite or promote a state.

## Building a lesson

![A coverage decision either publishes a ready pack or triggers bounded research, which yields a limited pack or a refusal](docs/images/lesson-pack.png)

A model asked to explain dependency injection will produce something fluent and plausible. That is
the problem: fluent is not correct for your framework version, and a learner cannot check.

So the order is inverted. The objective is decomposed into observable facets, coverage is checked
against passages that were actually retrieved and indexed, and a source pack is published as
`ready`, `limited` or `blocked` before any teaching text exists. A blocked pack ends the branch; a
limited pack ships with its missing facets named.

Citations are then validated structurally — pack version, snapshot membership, offsets, excerpt,
claim span — repaired once, or downgraded to a stated limitation. A citation that fails is never
quietly dropped to make a sentence read better.

## Evidence, not completion

![Skill states: not assessed, familiar, practising, demonstrated and needs review, with a self-loop for activity that changes nothing](docs/images/skill-states.png)

Reading a lesson, finishing an exercise and revealing an answer all update an activity. None of them
touch a skill state, and no progress bar is allowed to imply otherwise.

`demonstrated` has exactly one route: a saved attempt, marked against the rubric frozen before you
submitted, returning criterion-level results the evidence policy accepts. The claim stays scoped to
what was tested — passing a rubric about dependency-injection lifetimes says nothing about senior
architecture.

## Quick start

### Prerequisites


| Tool                             | Version                  | Needed for                                    |
| -------------------------------- | ------------------------ | --------------------------------------------- |
| [uv](https://docs.astral.sh/uv/) | 0.10+                    | Provisions Python 3.14 from `.python-version` |
| Node.js                          | 24+                      | The web workspace                             |
| Docker                           | Compose v2 with BuildKit | Only the local container shape                |


No provider account is required. The default `fixture` mode answers from committed fixtures and
opens no socket. Commands below assume the repository root as the starting directory.

### 1. Configure

```bash
cp .env.example .env
```

`.env` is gitignored and every value has a working default. The provider keys stay empty — live mode
needs an explicit endpoint, model and key.

### 2. Run the API

```bash
cd backend
uv sync --frozen
uv run alembic upgrade head      # starting the API never migrates
uv run python -m roleward.api    # http://127.0.0.1:8000
```

`uv run python -m roleward.api --check` constructs the application, prints one confirmation line and
exits `0` without binding a port, so CI can prove the wiring.

### 3. Run the web app

```bash
cd frontend
npm ci
npm run dev                      # http://127.0.0.1:5173, proxies /api to :8000
```

Open the address and create an account. Registration is local; no email is sent.

### 4. Or run the container shape

```bash
docker compose -f deploy/compose.yaml up --build
docker compose -f deploy/compose.yaml down -v
```

Two images, a migrate step that must exit `0` before the API starts, and a `/healthz` check that
reads no database. It is a local production shape, not a deployment — see
[`deploy/README.md`](deploy/README.md) for ports, the volume and every limitation.

## Tests

The default suites are offline. An autouse fixture blocks outbound sockets and DNS lookups, so a
test that reaches the network fails rather than passing quietly.


| Suite              | Command                                                                                     | Last run on this tree   |
| ------------------ | ------------------------------------------------------------------------------------------- | ----------------------- |
| Backend            | `cd backend && uv run pytest`                                                               | 4,252 passed, 1 skipped |
| Web units          | `cd frontend && npm test -- --run`                                                          | 1,010 passed            |
| Browser            | `cd frontend && npm run test:e2e`                                                           | 131 passed              |
| Lint and types     | `cd backend && uv run ruff check . && uv run ruff format --check . && uv run mypy roleward` | clean                   |
| Web lint and types | `cd frontend && npm run lint && npm run typecheck`                                          | clean                   |


The browser suite drives the whole journey in Chromium — register, set a goal, read the gap, change
the path, study, submit an attempt, export, delete — and runs axe-core at every step, including a
375 px pass under reduced motion.

Live provider runs are opt-in (`ROLEWARD_ALLOW_NETWORK=1`, `pytest -m live`) and are never part of
the default gate.

## Project layout

```text
backend/          Python engine, adapters and the FastAPI transport
  roleward/engine/contracts/  Strict Pydantic contracts, exported as JSON Schema
  roleward/engine/runtime/    The operation facade
  roleward/adapters/          Model, search, extraction and persistence adapters
  roleward/api/               App, routes, auth, settings
  migrations/                 Alembic 0001–0007
  tests/                      Offline unit, invariant and integration suites
frontend/         React 19 + Vite workspace
  src/features/               One directory per journey page
  src/api/                    Client generated from the committed OpenAPI document
  tests/e2e/                  Playwright suites and their fixtures
deploy/           Dockerfiles, nginx config and the compose file
docs/             Specifications, decisions, evidence — and images/ for this README
evaluations/      Frozen synthetic scenarios, manifests and the locked split
reference/        The original curriculum skill, kept as a design reference
tasks/            Plans, task ledgers and handoff notes
```

`reference/` is not a runtime dependency and is excluded from type checking. `evaluations/` is
byte-frozen: a fixture change is a reviewed decision, checked by `roleward.dev check-fixtures`.