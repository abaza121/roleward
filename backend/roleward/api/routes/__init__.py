"""HTTP routers.

`health` serves the unversioned liveness probe and `meta` serves `GET /api/v1/meta`, composed from
the engine's `describe_contracts` operation and the non-secret facts `create_app` derives from the
settings. `dev_fixtures` serves the two dev-only fixture routes, and `create_app` registers it only
when `ROLEWARD_ENV=dev`, so outside that environment the paths do not exist and the framework's
unknown-route handler answers with the standard failure envelope.
"""
