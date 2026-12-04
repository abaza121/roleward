"""Protocols describing what the engine needs from its surroundings.

`model_gateway` declares what every model backend must offer: one typed `generate`, a streaming
member reserved for S4-02 and a static capability record. Store, clock and identifier ports land
with C1, which owns the persistence seam.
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

__all__ = [
    "ERROR_DETAIL_KEYS",
    "Capabilities",
    "FailureKind",
    "GenerationLimits",
    "ModelGateway",
    "ModelGatewayError",
    "ModelResult",
    "TutorStream",
]
