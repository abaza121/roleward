# Local production shape for the Roleward API (plan section 7.6, decision D-34). It is not a
# deployment: no cloud provider, TLS terminator, domain, managed database or worker topology is
# decided here, and nothing in this file may be read as authorising one.
#
# The build context is the repository root, because fixture mode needs the reviewed corpus under
# `evaluations/` and the API derives that root from its own package path (`/app/evaluations`). Every
# source is still copied by name and never with `COPY . .`, so no other file outside the named paths
# can enter a layer: no `.env`, no key, no `data/` database, no frontend source.
# `Dockerfile.dockerignore` in this directory keeps the developer's worktrees, build output, caches
# and tests out of the context for the same reason. Nothing here takes a build argument, so no
# credential can be baked into an image by one.
#
# Both base images are pinned by tag *and* multi-platform index digest. The tag says what a reader
# reviewed; the digest says which manifest list is actually pulled, so the same commit builds the same
# layers on an amd64 and an arm64 host. The Python base is 3.14, not the newer 3.13 the card's wording
# used as an example: `backend/pyproject.toml` requires `>=3.14` and `uv.lock` is resolved against it,
# so a 3.13 base could not run this project at all.
FROM python:3.14-slim@sha256:f57c4c23b985d95deea5bc5249e2f9c8a512b4cc9d5d3fd31900cbd2f5f0a604 AS builder

# `uv` comes from its own published image at the version the repository pins (0.10.9), rather than
# being pip-installed, so the toolchain is reviewed and digest-pinned exactly like the runtime base.
COPY --from=ghcr.io/astral-sh/uv:0.10.9@sha256:10902f58a1606787602f303954cea099626a4adb02acbac4c69920fe9d278f82 /uv /uvx /bin/

# The virtual environment is built at a fixed path that the runtime stage copies wholesale.
# `UV_PYTHON_DOWNLOADS=never` forbids uv from fetching a second interpreter inside the image: the base
# image's 3.14 is the only runtime, so a dependency that silently wanted another Python fails here.
# `UV_COMPILE_BYTECODE` pays the compile cost once at build time instead of on the first request.
ENV UV_PROJECT_ENVIRONMENT=/app/.venv \
    UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    UV_PYTHON_DOWNLOADS=never

WORKDIR /app/backend

# Dependency layer first, from the two files that define it and nothing else. `--frozen` refuses to
# re-resolve the lock, so the image can only contain the reviewed dependency set; `--no-dev` keeps
# pytest, ruff and mypy out of a served image. The project itself is not installed at this point
# because its Hatchling build needs the package sources, so this layer installs the pinned dependency
# set only and stays cached while application code changes.
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

# Application sources, copied by name rather than with `COPY . .`: `roleward` is the runtime package
# (prompt assets and contract schemas live inside it), `migrations` and `alembic.ini` are what the
# one-shot migrate service runs, and every other file in the backend directory — tests, caches, the
# exported `openapi.json` — has no place in an image. The second sync installs the project itself
# into the same environment now that its sources exist; the dependency layer is already cached.
#
# `evaluations/` ships because fixture mode is the default and the API composes its fixture research
# adapter from the reviewed scenario corpus at start-up; it fails closed, so an image without the
# corpus cannot serve a request at all. The tree is 474 KiB of synthetic reviewed fixtures with no
# secret in it, and it is read-only at run time. The path is `/app/evaluations` because the loader
# resolves the repository root from the installed package (`roleward/dev/fixtures.py`), which is
# `/app` in this image.
#
# The project is installed the way `uv sync` installs it by default locally — as an editable link to
# `/app/backend` — rather than with `--no-editable`. Both stages use the same absolute path, so the
# link stays valid after `/app` is copied to the runtime stage, and the image then resolves the
# package, its prompt assets and its contract schemas through exactly the layout `uv sync` produces in
# a developer checkout. The built image was started and served `/healthz` (recorded in
# `deploy/README.md`).
COPY backend/roleward ./roleward
COPY backend/migrations ./migrations
COPY backend/alembic.ini ./
COPY evaluations /app/evaluations
RUN uv sync --frozen --no-dev

# Runtime stage: the same base, no compiler toolchain, no `uv`, no lockfile and no test runner.
FROM python:3.14-slim@sha256:f57c4c23b985d95deea5bc5249e2f9c8a512b4cc9d5d3fd31900cbd2f5f0a604 AS runtime

# The console scripts in `/app/.venv/bin` are the only entry points the image offers, so `alembic`
# and `python -m roleward.dev` resolve for the migrate service without a wrapper script.
# `PYTHONIOENCODING=utf-8` makes the one permitted CLI print and the structured log lines encoding-
# independent of the container's locale; `PYTHONUNBUFFERED` keeps a crash visible in `docker logs`.
# The two `ROLEWARD_*` values are deployment paths, not secrets: they point at the one writable
# directory, which compose backs with a named volume, so a `docker run` with no environment is still
# self-consistent instead of writing beside the sources as root.
ENV PYTHONIOENCODING=utf-8 \
    PYTHONUNBUFFERED=1 \
    PATH=/app/.venv/bin:/usr/local/bin:/usr/local/sbin:/usr/sbin:/usr/bin:/sbin:/bin \
    ROLEWARD_DB_PATH=/app/data/roleward.sqlite3 \
    ROLEWARD_STORAGE_PATH=/app/data/private

# One unprivileged user owns the application and the single writable directory. Nothing in the image
# runs as root: a process that can write its own sources is a process that can be made to serve
# changed code. `/app/data` is created here so Docker seeds a fresh named volume with this ownership
# instead of an empty root-owned directory.
RUN groupadd --system --gid 10001 roleward \
    && useradd --system --uid 10001 --gid roleward --home-dir /app --no-create-home \
        --shell /usr/sbin/nologin roleward \
    && mkdir -p /app/data \
    && chown --recursive roleward:roleward /app/data

COPY --from=builder --chown=roleward:roleward /app /app

USER roleward

# The working directory is the backend tree, because `alembic.ini` anchors `script_location` to itself
# and `migrations/env.py` resolves `ROLEWARD_DB_PATH` against the process's working directory.
WORKDIR /app/backend

EXPOSE 8000

# Liveness, and only liveness: the probe asks the application's own `/healthz`, which reads no
# database, no filesystem and no provider, so a probe can never restart a process because the volume
# or the model was briefly unavailable. It asserts the answered body rather than merely a socket. The
# success envelope wraps the liveness document (`{"schema_version": 1, "status": "ok"}` — verified
# against a running process), so the probe checks the `status` member the route's `HealthResponse`
# model declares and accepts the envelope's version member rather than pinning the whole document.
# A Python one-liner is used deliberately: `curl` would mean installing a package for one request.
HEALTHCHECK --interval=10s --timeout=3s --start-period=10s --retries=5 \
    CMD ["python", "-c", "import json, urllib.request; body = json.load(urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=3)); raise SystemExit(0 if body.get('status') == 'ok' else 1)"]

# `--host 0.0.0.0` is a deliberate difference from the documented developer start. `python -m
# roleward.api` binds the loopback address by default, which is right for a developer shell and wrong
# for a container: a process bound to 127.0.0.1 inside its own network namespace cannot be reached
# through a published port. The port stays 8000, the port this image exposes. Compose publishes that
# port on the host's loopback interface only, so the container's wider bind is not a wider exposure,
# and no TLS certificate or domain sits in front of it — `deploy/README.md` records that limitation.
CMD ["python", "-m", "roleward.api", "--host", "0.0.0.0", "--port", "8000"]
