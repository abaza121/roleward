"""Model gateway adapters: the offline scripted gateway and the Deploy live gateway.

`scripted` is the fixture-backed implementation of `roleward.engine.ports.model_gateway` and
`capabilities` holds both its static record and the measured record the live capability probe
returns. `live` is the OpenAI-compatible Chat Completions adapter ADR-013 and D-19 authorise: it is
selected by `ROLEWARD_LLM_MODE=live`, performs its own bounded capability probe and never runs in
the fixture mode the offline suite uses.
"""

from .capabilities import (
    SCRIPTED_CAPABILITIES,
    LiveProbeRecord,
    ProbeFinding,
    declared_live_capabilities,
)
from .live import (
    LiveFailureKind,
    LiveGateway,
    LiveProviderError,
    ProviderUsage,
)
from .scripted import (
    DEFAULT_PROMPT_VERSION,
    PROMPTS_ROOT,
    MissingFixtureError,
    ScriptedGateway,
    load_prompt_manifest,
)

__all__ = [
    "DEFAULT_PROMPT_VERSION",
    "PROMPTS_ROOT",
    "SCRIPTED_CAPABILITIES",
    "LiveFailureKind",
    "LiveGateway",
    "LiveProbeRecord",
    "LiveProviderError",
    "MissingFixtureError",
    "ProbeFinding",
    "ProviderUsage",
    "ScriptedGateway",
    "declared_live_capabilities",
    "load_prompt_manifest",
]
