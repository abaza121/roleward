"""HTTP routers.

Four routers are registered unconditionally, and `create_app` registers a fifth only in development:
`health` serves the unversioned liveness probe, `meta` serves `GET /api/v1/meta` composed from the
engine's `describe_contracts` operation and the non-secret facts `create_app` derives from the
settings, `auth` serves the four `/api/v1/auth` session routes, `journeys` serves the four
owner-scoped `/api/v1/journeys` routes that create, list, read and replace one account's active
journey, and `dev_fixtures` serves the two dev-only fixture routes. `create_app` registers
`dev_fixtures` only when `ROLEWARD_ENV=dev`, so outside that environment the paths do not exist and
the framework's unknown-route handler answers with the standard failure envelope.
"""
