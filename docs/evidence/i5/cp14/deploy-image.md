# Deploy image verification (B5.08 residual)

**Date:** 2026-12-07. **Orchestrator:** I5 run `run_87954e335d58`. **Tree:** integration checkout,
`milestone-i5`.

B5.08 built the local production shape while the Docker daemon was unavailable, so it validated the
compose file and the non-container commands and recorded honestly that no image was built. The
owner then made a working daemon available (server `29.10.1`, Compose `v5.8.1`). This receipt records
what the container check proved, and the one defect it found.

## Finding `F-I5-01` — the API image could not start in its default fixture mode

- **Symptom:** `docker compose up` left `api` restarting and `web` unstarted. `docker compose logs
  api` ended with
  `roleward.api.composition.CompositionError: the committed fixture research corpus is not the frozen
  fixture set its manifest describes` caused by
  `roleward.dev.fixtures.FixtureError: i2-i4: no scenario directory at /app/evaluations/scenarios/i2-i4`.
- **Cause:** `deploy/Dockerfile` used build context `backend/` and copied only backend sources, while
  the default `ROLEWARD_LLM_MODE=fixture` composes its fixture research adapter from
  `evaluations/` at application start. The loader resolves the repository root from the installed
  package (`roleward/dev/fixtures.py`, `parents[3]`), which is `/app` in the image, so the corpus is
  read from `/app/evaluations`. It was not there, and the composition correctly fails closed rather
  than starting without the corpus.
- **Why B5.08 did not catch it:** its `/healthz` evidence came from a process started **in the
  checkout**, where `evaluations/` exists. The defect only exists inside the container. Recorded as
  the reason a green local probe is not a container proof.
- **Fix:** the API build context is the repository root; `evaluations/` (474 KiB, 79 synthetic files,
  no secret) is copied to `/app/evaluations`; `deploy/Dockerfile.dockerignore` bounds the root
  context so no frontend, worktree, log, database or `.env` enters the transfer; every source is
  still copied by name, never `COPY . .`. `deploy/compose.yaml` names the root context for `migrate`
  and `api`; `deploy/README.md` replaces the recorded "no image was built" paragraph with these
  results and the corpus limitation.

## Container check

```text
docker buildx build --check -f deploy/Dockerfile .        -> Check complete, no warnings found.
docker buildx build --check -f deploy/web.Dockerfile .    -> Check complete, no warnings found.
cd deploy && docker compose build                         -> roleward-api:local (305 MB), roleward-web:local (93.9 MB)
cd deploy && docker compose up -d                         -> migrate exited 0, api healthy, web healthy
docker compose ps                                         -> api Up (healthy) 127.0.0.1:8000->8000/tcp
                                                             web Up (healthy) 127.0.0.1:8080->80/tcp
GET  http://127.0.0.1:8000/healthz                        -> 200 {"schema_version":1,"status":"ok"}
GET  http://127.0.0.1:8080/                               -> 200 text/html, <title>Roleward</title>
GET  http://127.0.0.1:8080/api/v1/meta                    -> 200 JSON through nginx's /api/ forward
GET  http://127.0.0.1:8080/api/v1/dev/fixtures            -> 200; scenario list incl. backend-01, gameplay-01
cd deploy && docker compose down -v                       -> exit 0; containers, network and volume removed
```

The `migrate` container's own log shows `{"checked": 5, "command": "check-migrations", "problems":
[], "status": "clean"}` followed by Alembic applying `0001` through `0005` and exiting 0, so the
`service_completed_successfully` condition was satisfied by a real migration.

## Still unverified

- Sign-in through the shape in a real browser: the cookie is `Secure` on plain-HTTP loopback; no
  browser was run against the container pair.
- Anything beyond one loopback-only machine: no TLS, no domain, no registry push, no multi-worker.
- The `web` image builds the frontend from the reviewed lockfile; its `dist` was served by nginx in
  the container, but no browser test ran against port 8080.
