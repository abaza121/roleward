"""HTTP routers.

`health` serves the unversioned liveness probe and `meta` serves `GET /api/v1/meta`, composed from
the engine's `describe_contracts` operation and the non-secret facts `create_app` derives from the
settings. F2 adds the dev-only fixture routes, gated on the `dev` environment.
"""
