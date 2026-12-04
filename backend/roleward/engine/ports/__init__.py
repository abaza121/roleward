"""Protocols describing what the engine needs from its surroundings.

`model_gateway` declares what every model backend must offer: one typed `generate`, a streaming
member reserved for S4-02 and a static capability record. `store` declares the scope-aware record
store the commit path and the application shell depend on — reads and lists filtered inside the
statement, an optimistic `put`, the typed `journeys` read model — together with the repository's one
canonical JSON encoding and its SHA-256 content hash, which C4's request hash reuses instead of
defining a second encoder.

The three D-06 failures the store raises (`NotFoundFailure`, `ConflictFailure` and
`InvalidDocumentFailure`) live in `store` until B5 adds `roleward.engine.runtime.errors` as their
canonical home; that module then owns the classes and this package re-exports the same names, so a
caller never has to change an import.
"""

from .model_gateway import (
    ERROR_DETAIL_KEYS,
    Capabilities,
    FailureKind,
    GenerationLimits,
    ModelGateway,
    ModelGatewayError,
    ModelResult,
    TutorStream,
)
from .store import (
    RECORD_MODELS,
    ConflictFailure,
    InvalidDocumentFailure,
    JourneyRecord,
    NotFoundFailure,
    RecordStore,
    RecordType,
    StoredRecord,
    canonical_json_bytes,
    payload_content_hash,
)

__all__ = [
    "ERROR_DETAIL_KEYS",
    "RECORD_MODELS",
    "Capabilities",
    "ConflictFailure",
    "FailureKind",
    "GenerationLimits",
    "InvalidDocumentFailure",
    "JourneyRecord",
    "ModelGateway",
    "ModelGatewayError",
    "ModelResult",
    "NotFoundFailure",
    "RecordStore",
    "RecordType",
    "StoredRecord",
    "TutorStream",
    "canonical_json_bytes",
    "payload_content_hash",
]
