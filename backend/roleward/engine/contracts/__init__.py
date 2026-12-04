"""Versioned, strict wire contracts shared by the engine and the API.

`base` defines `StrictModel` and the single contract version, `ids` the two D-04 identifier
grammars, `scope` the runtime-owned authorisation scope, `enums` the closed vocabularies and
`envelope` the operation result. `schema_manifest` owns the exported JSON Schema set under
`schema/v1/`, which `roleward.dev export-schemas` writes and the drift test compares.
"""
