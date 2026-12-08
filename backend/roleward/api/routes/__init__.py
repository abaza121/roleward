"""HTTP routers.

Fourteen router modules are registered by `create_app`, and one more is registered only in
development. `health` serves the unversioned liveness probe, `meta` serves `GET /api/v1/meta`
composed from the engine's `describe_contracts` operation and the non-secret facts `create_app`
derives from the settings, `auth` serves the four `/api/v1/auth` session routes, `journeys` serves
the four owner-scoped `/api/v1/journeys` routes that create, list, read and replace one account's
active journey, and `inputs` serves the four authenticated input routes.

The I2–I4 surface is mounted unconditionally beside them: `plans` serves the five plan routes,
`notebook` the seven pack, notebook, selection and source-admission routes, `sessions` the six
lesson, session, exposure and tutor-turn routes, `assessment` the four attempt, judgement, feedback
and review routes, `readiness` the two derived reads, `export` the render and download, and
`deletion` the journey and account deletions. Each of those modules also states the protocol its
routes are served through; `create_app` publishes the storage-backed implementation on `app.state`
under the attribute named beside that protocol, so a route reaches storage only through a surface.

`dev_fixtures` serves the two dev-only fixture routes. `create_app` registers `dev_fixtures` only
when `ROLEWARD_ENV=dev`, so outside that environment the paths do not exist and the framework's
unknown-route handler answers with the standard failure envelope.

Every router in this package is mounted exactly once, and `backend/openapi.json` is generated from
that mounted table. A module that declares a route without being included here publishes nothing to
a client, which is why the registration tests in `tests/api` compare the declared table with the
document rather than trusting either alone.
"""
