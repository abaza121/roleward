"""Protect the provider diagnostic's output boundary and finite request matrix."""

import json
from decimal import Decimal

import pytest

from roleward.dev.provider_probe import ProbeCase, build_matrix, render_request, render_response
from roleward.engine.runtime.llm_pricing import DEPLOY_DEEPSEEK_ALIASES, DEPLOY_DEEPSEEK_MODEL


def test_matrix_pairs_one_format_trial_with_the_largest_plain_call() -> None:
    """Pair both prompt sizes at the owner-approved ADR-013 ceiling.

    The largest plain request and the JSON-format request share the ceiling verified live.
    """
    cases = build_matrix()

    assert len(cases) == len(set(cases)) == 9
    assert [case.max_tokens for case in cases if case.prompt == "ordinary"] == [
        512,
        2_048,
        8_192,
        65_536,
    ]
    assert [case.max_tokens for case in cases if case.prompt == "large" and not case.json_mode] == [
        512,
        2_048,
        8_192,
        65_536,
    ]
    assert [case for case in cases if case.json_mode] == [ProbeCase("large", 65_536, True)]


def test_only_allowlisted_metadata_leaves_the_response_renderer() -> None:
    """Response, refusal, reasoning, header-like values and unknown keys remain private."""
    sample = {
        "id": "fe71f40b-aaeb-4d75-83c3-6115c4fdb83b",
        "model": "zai-org/glm-5.3-flash",
        "choices": [
            {
                "message": {
                    "content": "VISIBLE-MARKER",
                    "reasoning_content": "REASONING-MARKER",
                    "thinking": None,
                    "refusal": "REFUSAL-MARKER",
                    "authorization": "KEY-MARKER",
                },
                "finish_reason": "stop",
            }
        ],
        "usage": {
            "prompt_tokens": 23,
            "completion_tokens": 39,
            "total_tokens": 62,
            "completion_tokens_details": {"reasoning_tokens": 12, "PRIVATE-KEY": 9342},
            "cost": Decimal("0.000008"),
            "input_tokens": "USAGE-MARKER",
            "UNKNOWN-KEY": "UNKNOWN-VALUE",
        },
        "headers": {"x-request-id": "HEADER-MARKER"},
    }

    result = render_response(200, sample)

    assert result == {
        "http_status": 200,
        "finish_reason": "stop",
        "usage": {
            "prompt_tokens": 23,
            "completion_tokens": 39,
            "total_tokens": 62,
            "completion_tokens_details": {"reasoning_tokens": 12},
            "completion_tokens_details_unrecognised_keys": 1,
            "cost": "0.000008",
            "input_tokens": None,
            "unrecognised_keys": 1,
        },
        "content_length": 14,
        "reasoning_fields": {"reasoning_content": 16, "thinking": None},
        "model": "zai-org/glm-5.3-flash",
        "request_id": "fe71f40b-aaeb-4d75-83c3-6115c4fdb83b",
        "outcome": "refused",
    }
    serialized = json.dumps(result)
    assert "MARKER" not in serialized
    assert "9342" not in serialized


def test_request_renderer_exposes_only_roles_and_lengths() -> None:
    """Synthetic message text stays out of the request evidence."""
    case = ProbeCase("large", 16_384, json_mode=True)

    result = render_request(case, (("system", "RULE-MARKER"), ("user", "é")))

    assert result == {
        "model": DEPLOY_DEEPSEEK_MODEL,
        "messages": [{"role": "system", "characters": 11}, {"role": "user", "characters": 1}],
        "max_tokens": 16_384,
        "response_format_requested": True,
    }
    assert "RULE-MARKER" not in json.dumps(result)


def test_the_request_renderer_measures_the_model_live_mode_defaults_to() -> None:
    """The diagnostic asks about the route a deployment will use, not a retired one."""
    assert render_request(ProbeCase("ordinary", 512), (("system", "x"),))["model"] == (
        DEPLOY_DEEPSEEK_MODEL
    )
    assert DEPLOY_DEEPSEEK_MODEL in DEPLOY_DEEPSEEK_ALIASES


@pytest.mark.parametrize(
    ("status", "content", "finish_reason", "outcome"),
    [
        (200, None, "length", "empty-with-length"),
        (200, "", "length", "empty-with-length"),
        (200, "visible", "length", "answered"),
        (200, "visible", "stop", "answered"),
        (200, "", "content_filter", "refused"),
        (403, "error", "stop", "refused"),
        (None, None, None, "transport error"),
    ],
)
def test_outcomes_retain_empty_ceiling_and_refusal_distinctions(
    status: int | None, content: str | None, finish_reason: str | None, outcome: str
) -> None:
    """An empty length response differs from a partial visible answer and a refusal."""
    document = {
        "choices": [{"message": {"content": content}, "finish_reason": finish_reason}],
        "model": "untrusted free text",
        "id": "untrusted id text",
    }

    result = render_response(status, document)

    assert result["outcome"] == outcome
    assert result["content_length"] == len(content or "")
    assert result["model"] is None
    assert result["request_id"] is None
