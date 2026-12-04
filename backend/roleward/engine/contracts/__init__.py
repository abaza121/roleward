"""Versioned, strict wire contracts shared by the engine and the API.

`base` defines `StrictModel` and the single contract version, `ids` the two D-04 identifier
grammars, `scope` the runtime-owned authorisation scope, `enums` the closed vocabularies and
`envelope` the operation result. `knowledge` adds the canonical shared entities, the typed relation
edge and the pure relation-graph validator; `sources` adds the source snapshot and the citation span
with its normalised-text offsets. The journey-scoped set follows: `journey` the journey record and
its integer-minute constraints, `profile` the reviewed profile version with its experience claims
and corrections, `requirements` the job snapshot, explicit-or-inferred requirement and gap
classification, `planning` objectives, plan versions and the pure `validate_schedule`, and
`evidence` the evidence vocabulary with the skill-state transition table held as data.
`schema_manifest` owns the exported JSON Schema set under `schema/v1/`, which
`roleward.dev export-schemas` writes and the drift test compares.

The package exports no names directly: import the module that owns a contract, so a reader can see
whether a value is a shared knowledge entity, a journey-private source record or an operation
envelope.
"""
