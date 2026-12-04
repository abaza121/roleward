"""Static capability record the scripted gateway reports.

Technical Design section 5 requires a backend to state tested support for streaming, native JSON
schema or JSON mode, tool calls, token fields and context limits, because native structured output
is a capability rather than a guarantee. The scripted backend answers from committed fixtures, so
this record claims only that: no streaming, no provider-side JSON guarantee, no tool calls, no token
accounting of its own and no context window, because it never tokenises a prompt.

`probed=False` marks the record as a declaration, not a measurement. Live capability probing and the
live adapter's own record arrive with I5-02/E0 (plan section 7), so nothing here is copied from an
untested provider.
"""

from __future__ import annotations

from typing import Final

from roleward.engine.ports.model_gateway import Capabilities

#: The single capability record for the offline, fixture-backed backend.
#:
#: `supports_json_mode` stays False even though most fixtures hold JSON: one fixture is deliberately
#: malformed so the suite proves the repair path (T14), so no caller may assume parseable output.
SCRIPTED_CAPABILITIES: Final[Capabilities] = Capabilities(
    provider="fixture",
    model="scripted-fixture-v1",
    supports_streaming=False,
    supports_native_json_schema=False,
    supports_json_mode=False,
    supports_tool_calls=False,
    reports_token_usage=False,
    context_window_tokens=None,
    max_output_tokens=None,
    probed=False,
)
