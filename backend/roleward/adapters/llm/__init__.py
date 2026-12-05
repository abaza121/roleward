"""Model gateway adapters: the offline scripted gateway now, Chat Completions later.

`scripted` is the fixture-backed implementation of `roleward.engine.ports.model_gateway` and
`capabilities` holds its static capability record. The live OpenAI-compatible adapter may be
created in I5-02/E0 only; no HTTP call is made at I0 (ADR-005).
"""

from .capabilities import SCRIPTED_CAPABILITIES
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
    "MissingFixtureError",
    "ScriptedGateway",
    "load_prompt_manifest",
]
