"""Opt-in live smoke for the Deploy gateway: one capability probe and one bounded generation.

This module is the one place the repository may contact the owner's Deploy account. It never runs in
CI and never runs in the default suite: pytest's `addopts` excludes the `live` marker, the autouse
offline network guard stays installed unless the operator opts out, and the module skips when its
environment is absent.

Required environment, matching plan §"The Deploy provider is configured and priced":

* `ROLEWARD_ALLOW_NETWORK=1`, so the session network guard stays out of the way.
* `ROLEWARD_LLM_MODE=live`, `ROLEWARD_LLM_BASE_URL` and `ROLEWARD_LLM_MODEL`, the server-side
  settings the adapter reads rather than a code fallback.
* `ROLEWARD_LLM_API_KEY` or the owner's `DEPLOY_API_KEY`. The key is placed into the process
  environment for the settings model and is never printed, asserted by value or written to a file.
  A failure message here can only name a status, a closed failure kind or a token count.

The prompt, context and response are synthetic. The test proves the probe records its measurement,
that the provider reports usage, and that one bounded synthetic completion validates into a strict
proposal. It does not print a prompt or response body.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Final

import pytest

from roleward.adapters.llm.live import LiveGateway
from roleward.api.settings import LlmMode, Settings, load_settings
from roleward.engine.contracts.base import StrictModel
from roleward.engine.ports.model_gateway import GenerationLimits

#: Marker so a reporting tool can see the module is opt-in even when it is collected.
pytestmark = pytest.mark.live

#: Environment variables the live test requires; no value is ever printed.
REQUIRED_SETTINGS: Final[tuple[str, ...]] = (
    "ROLEWARD_LLM_BASE_URL",
    "ROLEWARD_LLM_MODEL",
)

#: Synthetic task slug and prompt written into a throwaway prompt tree.
LIVE_TASK: Final[str] = "live-probe"

#: Synthetic prompt asset text. It asks for one JSON object and contains no real data.
LIVE_PROMPT: Final[str] = (
    "# Live smoke (prompt version v1)\n\n"
    "## Purpose\n\n"
    "Return exactly one JSON object with a single `value` field whose value is the word `ok`.\n\n"
    "## Output\n\n"
    "Return the JSON object and nothing else.\n"
)

#: Synthetic context. It names no learner, CV, job advert or account.
LIVE_CONTEXT: Final[str] = 'Return {"value": "ok"}.'


class LiveSmokeProposal(StrictModel):
    """Minimal strict output model the live smoke validates against."""

    value: str


def _live_settings(monkeypatch: pytest.MonkeyPatch) -> Settings:
    """Load the live configuration from the process environment or skip the test.

    Args:
        monkeypatch: pytest patcher used to place the owner's Deploy credential into the one
            setting the adapter reads, without writing it to a file or printing it.

    Returns:
        The validated live settings.

    Raises:
        SettingsError: When the configured endpoint or model is malformed. That is a
            configuration defect in an explicitly live run, not a reason to skip.
    """
    if os.environ.get("ROLEWARD_ALLOW_NETWORK") != "1":
        pytest.skip(
            "live suite needs ROLEWARD_ALLOW_NETWORK=1; the offline network guard is active"
        )
    key = os.environ.get("ROLEWARD_LLM_API_KEY") or os.environ.get("DEPLOY_API_KEY")
    if not key:
        pytest.skip(
            "live suite needs ROLEWARD_LLM_API_KEY or the owner's DEPLOY_API_KEY; "
            "it never reads a key from a file or a report"
        )
    monkeypatch.setenv("ROLEWARD_LLM_API_KEY", key)
    if os.environ.get("ROLEWARD_LLM_MODE") != "live":
        pytest.skip("live suite needs ROLEWARD_LLM_MODE=live")
    missing = [name for name in REQUIRED_SETTINGS if not os.environ.get(name)]
    if missing:
        pytest.skip(f"live suite needs {', '.join(missing)}; it never invents an endpoint or model")
    return load_settings(env_file=None)


def _write_live_prompt(tmp_path: Path) -> None:
    """Write the synthetic prompt asset under a throwaway prompt tree.

    Args:
        tmp_path: Test's private temporary directory, used as the prompt root.
    """
    directory = tmp_path / "tasks" / LIVE_TASK / "v1"
    directory.mkdir(parents=True)
    (directory / "prompt.md").write_text(LIVE_PROMPT, encoding="utf-8")


def test_deploy_probe_and_one_bounded_smoke(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Probe Deploy, then validate one synthetic completion and record its reported usage.

    Args:
        monkeypatch: pytest patcher for the one key environment variable.
        tmp_path: Test's private temporary directory.
        caplog: Log capture used to prove the credential never reaches a log record.
    """
    settings = _live_settings(monkeypatch)
    _write_live_prompt(tmp_path)
    gateway = LiveGateway(
        base_url=settings.llm_base_url,
        model=settings.llm_model,
        api_key=settings.llm_api_key,
        timeout_seconds=settings.llm_timeout_seconds,
        max_retries=settings.llm_max_retries,
        prompts_root=tmp_path,
    )
    secret = settings.llm_api_key.get_secret_value()

    def mentions_secret(record: logging.LogRecord) -> bool:
        """Report whether one log record carries the configured credential.

        Args:
            record: Captured log record.

        Returns:
            True when the credential text appears in the rendered message or its arguments.
        """
        return secret in record.getMessage() or secret in str(record.__dict__)

    try:
        with caplog.at_level(logging.DEBUG, logger="roleward.adapters.llm.live"):
            record = gateway.probe()
            result = gateway.generate(
                LIVE_TASK,
                LIVE_CONTEXT,
                LiveSmokeProposal,
                GenerationLimits(max_output_tokens=1024, max_context_tokens=2048),
            )
    finally:
        gateway.close()

    assert settings.llm_mode is LlmMode.LIVE
    assert record.supports_max_tokens is True
    assert record.reports_token_usage is True
    assert record.usage.input_tokens is not None
    assert isinstance(record.findings, tuple)
    findings = {finding.value for finding in record.findings}
    if not record.supports_json_mode:
        assert "json_mode_unsupported" in findings
    if not record.supports_streaming:
        assert "streaming_unsupported" in findings
    assert result.model_version == record.model
    assert result.prompt_version == "v1"
    assert result.repairs == 0
    assert result.usage.input_tokens is not None
    assert result.usage.input_tokens > 0
    assert result.usage.output_tokens is not None
    assert result.usage.output_tokens > 0
    assert isinstance(result.output, LiveSmokeProposal)
    assert len(result.output.value) > 0
    assert not any(mentions_secret(record) for record in caplog.records)
