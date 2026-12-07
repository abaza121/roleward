# Local production shape

This directory holds a **local-only production shape** for Roleward: a container image for the API, a
container image for the built browser shell, and one compose file that runs the API, the schema step
and the shell together on a single machine. It is not a deployment. No cloud provider, domain, TLS
certificate, managed database or worker topology is decided here; those stay owner-gated and are
recorded in plan section 7.6 and decision D-34.

```text
deploy/
├── Dockerfile                    API image: multi-stage, non-root, /healthz health check
├── Dockerfile.dockerignore       build context for the API image (context is the repository root)
├── web.Dockerfile                web image: Node builder stage, nginx runtime stage
├── web.Dockerfile.dockerignore   build context for the web image (context is the repository root)
├── nginx.conf                    minimal server block: SPA fallback, same-origin /api/ forward
├── compose.yaml                  api, migrate and web, one named volume
└── README.md                     this file
```

## Prerequisites

- Docker Engine or Docker Desktop with the Compose v2 plugin (`docker compose version`) and BuildKit
  enabled (the default since Docker 23). Verified against Docker CLI 29.10.1 and Compose v5.8.1.
  BuildKit is not optional here: each image's Dockerfile sits beside the context rather than inside
  it, which the legacy builder cannot do.
- Roughly 2 GB of free disk space for the two images and the volume.
- No model provider account and no key. The shape runs `ROLEWARD_LLM_MODE=fixture`, which answers
  from the committed fixtures and opens no socket. Nothing here reads `ROLEWARD_LLM_API_KEY`.

The repository root `.env` is **not** passed into any container and is not required. Compose
interpolates three deployment variables — `ROLEWARD_DEPLOY_DB_PATH`, `ROLEWARD_DEPLOY_API_PORT`,
`ROLEWARD_DEPLOY_WEB_PORT` — from the shell or from an optional gitignored `deploy/.env`. Their
documented defaults work as-is; `.env.example` records them.

## The three commands

Run all of them from the repository root.

```bash
# 1. render the resolved configuration without a daemon and check it parses
docker compose -f deploy/compose.yaml config

# 2. build both images and start the shape (migrate runs first and must exit 0)
docker compose -f deploy/compose.yaml up --build

# 3. stop everything and delete the named volume, discarding the local database
docker compose -f deploy/compose.yaml down -v
```

`down` without `-v` keeps the volume, so a second `up` reuses the migrated database. `down -v` is
therefore the one command that discards local data — the SQLite file, its `-wal`/`-shm` companions
and the private storage tree all live on that volume.

## Ports

| Service | Host address            | Container port | Notes                                        |
| ------- | ----------------------- | -------------- | -------------------------------------------- |
| `api`   | `127.0.0.1:8000`        | `8000`         | JSON API; `/healthz` is the liveness route.  |
| `web`   | `127.0.0.1:8080`        | `80`           | The built SPA; forwards `/api/` to `api:8000`. |

Both published ports are bound to the loopback interface on purpose. Publishing on `0.0.0.0` would
put an unauthenticated fixture API on every network interface of the machine, and this shape has no
TLS and no access control in front of it.

## The volume

One named volume, `roleward-data`, is mounted at `/app/data` in both the `migrate` and `api` services.
It holds `roleward.sqlite3` and the private storage tree at `private/`, which is the one directory the
image makes writable, owned by the non-root user the image runs as. Nothing outside that mount is
writable, so the migration process and the server share exactly one durable location.

## The migration step, and why it runs first

The application never migrates: `python -m roleward.api` builds the application and nothing else
(`backend/roleward/api/__main__.py` states the reason). Schema changes stay an explicit Alembic step,
so a server that started against an unmigrated database fails a request rather than silently altering
a schema.

The `migrate` service is that explicit step, and it runs the two commands the repository already
documents:

```bash
python -m roleward.dev check-migrations   # verify backend/migrations/manifest.json
alembic upgrade head                      # apply pending revisions
```

They run from `/app/backend` because `alembic.ini` anchors `script_location` to itself. The two
commands are joined with `&&`, so a failed manifest check stops before the upgrade, and either failure
exits non-zero. The `api` service declares:

```yaml
depends_on:
  migrate:
    condition: service_completed_successfully
```

That is the contract that matters. `service_started` would let the API race the migration;
`service_completed_successfully` means the API container is not created unless the migration process
exited 0. An unmigrated database therefore cannot serve requests through this shape.

## Health checks

- **API.** The image's `HEALTHCHECK` asks the application's own `GET /healthz` and requires a `200`
  whose body carries `"status": "ok"` — the member the route's `HealthResponse` model declares. A
  running process answered `{"schema_version":1,"status":"ok"}`, so the probe accepts the success
  envelope's version member rather than pinning the whole document to one literal. The probe is a
  one-line `urllib` request, so it needs no `curl` package, and the route it calls reads no database,
  no filesystem and no provider — a probe can never restart a healthy process because the volume or
  the model was briefly unavailable. `compose.yaml` repeats the same probe, so `docker compose ps`
  and `depends_on: service_healthy` both see the result.
- **Web.** nginx answers `/nginx-health` with `ok`, which proves the server can serve a request
  without touching the document root or the API.

## What was verified, and what was not

The daemon was unavailable when this shape was written, so the first version of this file recorded
that no image was built. It is available now (server `29.10.1`, Compose `v5.8.1`), both images build
and the whole shape runs. Building it found one real defect and it is fixed here: the API image's
build context was `backend/`, while fixture mode — the default — composes its fixture research from
the reviewed corpus under `evaluations/`. The API container therefore exited at start-up with
`i2-i4: no scenario directory at /app/evaluations/scenarios/i2-i4` and compose never reached
`healthy`. The context is now the repository root, `evaluations/` is copied to `/app/evaluations`,
and the Dockerfile still copies every path by name, so nothing outside the named paths enters a
layer. A `/healthz` answer from a process started in the checkout never proved this: the defect only
appeared in the container.

What was run against the running daemon, and what it proved:

| Command | Result |
| --- | --- |
| `docker buildx build --check -f deploy/Dockerfile .` | `Check complete, no warnings found.` |
| `docker buildx build --check -f deploy/web.Dockerfile .` | `Check complete, no warnings found.` |
| `cd deploy && docker compose build` | exit 0; built `roleward-api:local` (305 MB) and `roleward-web:local` (93.9 MB) from the digest-pinned bases. |
| `cd deploy && docker compose up -d` | exit 0; `migrate` ran `check-migrations` (`{"checked": 5, "status": "clean"}`) and `alembic upgrade head` (`0001` → `0005`) and exited 0; `api` reached `healthy` through its own `HEALTHCHECK`; `web` reached `healthy`. |
| `GET http://127.0.0.1:8000/healthz` | `200`, body `{"schema_version":1,"status":"ok"}`. |
| `GET http://127.0.0.1:8080/` | `200 text/html`, `<title>Roleward</title>`: nginx serves the built shell. |
| `GET http://127.0.0.1:8080/api/v1/meta` | `200` JSON through nginx's same-origin `/api/` forward. |
| `GET http://127.0.0.1:8080/api/v1/dev/fixtures` | `200`; the API lists its committed synthetic scenarios, so fixture mode answers inside the container. |
| `cd deploy && docker compose down -v` | exit 0; containers, network and the named volume removed. |

The same table for the non-container checks B5.08 recorded, which still hold:

| Command | Result |
| --- | --- |
| `docker compose -f deploy/compose.yaml config` | exit 0; printed the fully resolved configuration: three services, both builds, every interpolated default, the `depends_on` conditions, both published loopback ports and the named volume. |
| `docker compose -f deploy/compose.yaml config --quiet` | exit 0. |
| `docker buildx imagetools inspect` on `python:3.14-slim`, `node:24-slim`, `nginx:1.29-alpine`, `ghcr.io/astral-sh/uv:0.10.9` | registry reachable, each tag resolved to a multi-platform index digest, which is what the `FROM` lines pin. |
| `cd backend && uv run python -m roleward.api --check` | exit 0; printed `Roleward API application constructed from the configured settings; no server was started`. |
| `cd backend && ROLEWARD_DB_PATH=./.deploy-smoke.sqlite3 uv run alembic upgrade head` | exit 0; applied `0001` through `0005` to a fresh file, so the exact command the `migrate` service runs works from `backend/`. A second run was a no-op. |
| `cd backend && uv run python -m roleward.dev check-migrations` | exit 0; `{"checked": 5, ..., "status": "clean"}`. |
| `cd backend && ROLEWARD_DB_PATH=./.deploy-smoke.sqlite3 uv run python -m roleward.api --host 127.0.0.1 --port 8123` | served; `GET /healthz` answered `200` with `{"schema_version":1,"status":"ok"}`. |
| `cd frontend && npm run build` | exit 0; `dist/index.html` plus `assets/index-*.js` and `assets/index-*.css`. |
| `cd frontend && npx --no-install vite preview --port 4179` | served; `GET /` returned `<!doctype html>` and the hashed CSS asset returned `200`. |
| `deploy/nginx.conf` parsed by `crossplane` as an `http { }` block with `check_ctx` and `check_args` | `status: ok`, no errors. This is a syntax and directive-context check by a third-party parser, **not** `nginx -t`: no nginx binary was available on this machine. |
| `cd backend && uv build --wheel` | exit 0; the Hatchling build works from the copied sources, and the wheel carries `roleward/prompts/manifest.json` and the contract schema files, which is where the image's prompt assets come from. |

So: the compose file parses and resolves, the non-container runs still work, and — the check that was
missing — both images build, the migration step exits 0, the API reaches healthy and answers
`/healthz`, and nginx serves the built shell and forwards `/api/` to it. Still unverified: sign-in
through the shape in a browser, and anything beyond one loopback-only machine.

## Limitations

- **Local only.** One machine, one compose project, one SQLite file. Nothing here is designed to be
  exposed to a network, and it must not be described as a deployment.
- **No TLS, no domain, no cloud provider.** Both published ports are plain HTTP on the loopback
  interface. There is no certificate, no reverse proxy terminating TLS, no DNS name and no hosting
  decision.
- **No managed database.** SQLite on a local Docker volume, as the whole repository assumes. There is
  no Postgres, no connection pool, no backup, replication or failover story.
- **No multi-worker.** One uvicorn process serves the API, and the per-address sign-in throttle is in
  memory, so a second process would start a fresh budget (S4-04 owns global rate limiting). One nginx
  process serves static files.
- **Images are built, but never pushed.** There is no registry, no tag scheme beyond `:local`, no
  image signing and no release pipeline, so `roleward-api:local` and `roleward-web:local` exist only
  on the machine that built them. Both were built here and the whole shape ran from them.
- **No real authentication for external use.** The shape runs `ROLEWARD_ENV=dev` to enable the
  fixture routes the shell's fixture screen uses, and it forwards `/api/` from nginx to the API. That
  is acceptable on a loopback-only developer machine and is not an internet-facing configuration.
- **One hard dependency between the two services.** The web container's `/api/` forward names
  `api:8000`, a service on this compose file's own bridge network. A shell served from anywhere else
  has no API behind it until someone decides how the two are addressed.
- **The fixture corpus is baked into the API image.** Fixture mode is the default and the composition
  fails closed without the corpus, so `evaluations/` is copied to `/app/evaluations` at build time.
  It is synthetic, reviewed, 474 KiB and read-only at run time; a change to the corpus is an image
  rebuild, not a volume edit. The corpus is not a secret and carries no real personal data.
- **Sign-in is unverified in a browser.** The session cookie is `HttpOnly`, `Secure` and
  `SameSite=Lax`. Browsers make a localhost exception for `Secure` cookies over plain HTTP, so sign-in
  through this shape may well work — but nothing here ran a browser against it, so treat it as
  unverified rather than either broken or working. Verified here: `/healthz`, the served document and
  a same-origin `/api/` read.
