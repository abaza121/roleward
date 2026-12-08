"""Invariants for the search credential's two names and every rendering it must never reach.

The deployment environment this project is configured with exports `BRAVE_API_KEY`, while the
settings surface documents `ROLEWARD_SEARCH_API_KEY`. Card B5.07 accepts the first as an alias of
the second without adding a setting name, and this module proves the four consequences:

* either name alone selects Brave in live mode, and the live-Brave validator still refuses when
  neither is set;
* `ROLEWARD_SEARCH_API_KEY` wins when both are set, which is documented behaviour and not an
  accident of `os.environ` ordering;
* `SETTING_NAMES` still lists one name, so the alias is a field name and not a settings-surface
  change;
* no key, key prefix, key length or hash of a key appears in a `repr`, a `str`, a JSON dump, a
  settings error, an adapter limit or a captured log record.

The environment is set and restored by a fixture, so no test touches the developer's real `.env` and
no test depends on a variable the shell happened to export. The provider path is exercised through
`httpx.MockTransport` only: the suite's autouse network guard stays enabled.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from collections.abc import Iterator, Mapping
from typing import Final

import httpx
import pytest

from roleward.adapters.search import BraveSearchProvider, SearchHttp, build_search_provider
from roleward.adapters.search.providers import BRAVE_SEARCH_ENDPOINT, BRAVE_TOKEN_HEADER
from roleward.adapters.search.rights import (
    PROVIDER_RIGHTS,
    SearchProviderRights,
    SearchRightsStatus,
)
from roleward.api.settings import (
    ENV_PREFIX,
    SEARCH_API_KEY_NAMES,
    SETTING_NAMES,
    SearchMode,
    SearchProvider,
    Settings,
    SettingsError,
    load_settings,
)
from roleward.engine.ports.search import (
    PublicSearchQuery,
)

#: The prefixed name the project documents.
PREFIXED_KEY_NAME: Final[str] = "ROLEWARD_SEARCH_API_KEY"

#: The unprefixed name the deployment environment already exports.
ALIAS_KEY_NAME: Final[str] = "BRAVE_API_KEY"

#: A synthetic credential, planted so every rendering can be searched for it whole and in pieces.
SYNTHETIC_KEY: Final[str] = "synthetic-brave-key-9f2c4a71"

#: The prefix of that credential, which a truncated log line would expose.
SYNTHETIC_KEY_PREFIX: Final[str] = SYNTHETIC_KEY[:12]

#: A distinct second credential, so precedence cannot pass by both names sharing one value.
OTHER_KEY: Final[str] = "synthetic-brave-key-0b7d3e55"

#: One synthetic public query, enough to drive an adapter.
QUERY_TEXT: Final[str] = "python asyncio task cancellation"

#: Synthetic Brave endpoint host, which is what the double routes on.
BRAVE_HOST: Final[str] = "api.search.brave.com"

#: Synthetic page locator; it is not a real page.
BRAVE_PAGE: Final[str] = "https://synthetic-search.example.test/async-guide"

#: The credential's length as a standalone token, which a leaked size would print.
KEY_LENGTH_TOKEN: Final[re.Pattern[str]] = re.compile(rf"\b{len(SYNTHETIC_KEY)}\b")


def assert_no_key_material(rendering: str) -> None:
    """Prove one rendering carries neither the credential, its prefix, its length nor its digest.

    Args:
        rendering: Text produced by a `repr`, a `str`, a JSON dump, an error message or a log.
    """
    assert SYNTHETIC_KEY not in rendering
    assert SYNTHETIC_KEY_PREFIX not in rendering
    assert KEY_LENGTH_TOKEN.search(rendering) is None, "a rendering exposed the key's length"
    assert hashlib.sha256(SYNTHETIC_KEY.encode("utf-8")).hexdigest() not in rendering


@pytest.fixture
def clean_search_environment(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Remove both credential names and restore the process environment afterwards.

    Args:
        monkeypatch: pytest patcher, which restores every value this test set or removed.

    Yields:
        Control to the test, with both names unset so a developer's exported key cannot change a
        result.
    """
    monkeypatch.delenv(PREFIXED_KEY_NAME, raising=False)
    monkeypatch.delenv(ALIAS_KEY_NAME, raising=False)
    yield


def settings(**values: object) -> Settings:
    """Build settings from the process environment and explicit values, never from a `.env` file.

    Args:
        **values: Field values to override on top of the environment.

    Returns:
        The validated settings.

    Notes:
        `_env_file=None` keeps a developer's local file out of the result; the pydantic-settings
        stub does not declare that runtime keyword, so the suppression is the same one the settings
        tests use.
    """
    return Settings(_env_file=None, **values)  # pyright: ignore[reportCallIssue]


def live_brave() -> Settings:
    """Build a live Brave configuration from the current environment.

    Returns:
        The validated settings for the one combination that needs a credential.
    """
    return settings(search_mode=SearchMode.LIVE, search_provider=SearchProvider.BRAVE)


def brave_payload() -> Mapping[str, object]:
    """Build one synthetic Brave search document.

    Returns:
        The document the synthetic endpoint answers with.
    """
    return {
        "web": {
            "results": [
                {
                    "title": "Synthetic guide",
                    "url": BRAVE_PAGE,
                    "description": "Synthetic summary",
                }
            ]
        }
    }


def query() -> PublicSearchQuery:
    """Build one synthetic public query.

    Returns:
        The validated query.
    """
    return PublicSearchQuery(topic="Python async tasks", text=QUERY_TEXT)


def test_the_alias_is_one_field_name_and_never_a_second_setting() -> None:
    """`SETTING_NAMES` lists the prefixed name only, so the template gains no line."""
    assert PREFIXED_KEY_NAME in SETTING_NAMES
    assert ALIAS_KEY_NAME not in SETTING_NAMES
    assert len(SETTING_NAMES) == len(set(SETTING_NAMES))
    # The alias list is the field's names, prefixed first so precedence is visible in one place.
    assert SEARCH_API_KEY_NAMES[0] == PREFIXED_KEY_NAME
    assert ALIAS_KEY_NAME in SEARCH_API_KEY_NAMES
    assert len(SEARCH_API_KEY_NAMES) == len(set(SEARCH_API_KEY_NAMES))
    assert sum(1 for name in SEARCH_API_KEY_NAMES if name.startswith(ENV_PREFIX)) == 1
    # One field: the model exposes one credential attribute, not a second alias attribute.
    assert "search_api_key" in Settings.model_fields
    assert ALIAS_KEY_NAME not in Settings.model_fields


def test_a_bare_unprefixed_name_is_not_read_as_a_setting(
    clean_search_environment: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only the two documented names populate the field; a third spelling stays unset."""
    monkeypatch.setenv("SEARCH_API_KEY", SYNTHETIC_KEY)

    configured = settings()

    assert configured.search_api_key.get_secret_value() == ""


def test_the_prefixed_name_alone_selects_brave(
    clean_search_environment: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A prefixed key satisfies the live-Brave validator on its own."""
    monkeypatch.setenv(PREFIXED_KEY_NAME, SYNTHETIC_KEY)

    configured = live_brave()

    assert configured.search_provider is SearchProvider.BRAVE
    assert configured.search_mode is SearchMode.LIVE
    assert configured.search_api_key.get_secret_value() == SYNTHETIC_KEY


def test_the_unprefixed_alias_alone_selects_brave(
    clean_search_environment: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The name the deployment environment exports satisfies the same validator on its own."""
    monkeypatch.setenv(ALIAS_KEY_NAME, SYNTHETIC_KEY)

    configured = live_brave()

    assert configured.search_provider is SearchProvider.BRAVE
    assert configured.search_api_key.get_secret_value() == SYNTHETIC_KEY


def test_the_prefixed_name_wins_when_both_are_set(
    clean_search_environment: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Precedence is documented behaviour: the prefixed setting is read first."""
    monkeypatch.setenv(ALIAS_KEY_NAME, OTHER_KEY)
    monkeypatch.setenv(PREFIXED_KEY_NAME, SYNTHETIC_KEY)

    configured = live_brave()

    assert configured.search_api_key.get_secret_value() == SYNTHETIC_KEY
    assert configured.search_api_key.get_secret_value() != OTHER_KEY


def test_a_blank_prefixed_name_falls_through_to_the_alias(
    clean_search_environment: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An empty value names an unset variable, so the alias is still read."""
    monkeypatch.setenv(PREFIXED_KEY_NAME, "")
    monkeypatch.setenv(ALIAS_KEY_NAME, SYNTHETIC_KEY)

    configured = live_brave()

    assert configured.search_api_key.get_secret_value() == SYNTHETIC_KEY


def test_neither_name_still_refuses_a_live_brave_search(clean_search_environment: None) -> None:
    """The validator is not relaxed by the alias: an unconfigured keyed family fails fast."""
    with pytest.raises(SettingsError) as refused:
        live_brave()

    message = str(refused.value)
    assert PREFIXED_KEY_NAME in message
    assert SYNTHETIC_KEY not in message
    assert OTHER_KEY not in message
    # The free family and fixture mode both stay valid without any key at all.
    assert settings(search_mode=SearchMode.LIVE, search_provider=SearchProvider.FREE)
    assert settings().search_api_key.get_secret_value() == ""


def brave_endpoint(recorded: list[httpx.Request]) -> httpx.MockTransport:
    """Build a synthetic Brave endpoint that records every request it answers.

    Args:
        recorded: List the handler appends each request to, supplied by the caller so the closure
            binds one list rather than a loop variable.

    Returns:
        A mocked transport answering the synthetic Brave document with a 200.
    """

    def handler(request: httpx.Request) -> httpx.Response:
        """Record one request and answer the synthetic Brave document."""
        recorded.append(request)
        return httpx.Response(
            200,
            headers={"content-type": "application/json"},
            content=json.dumps(brave_payload()).encode("utf-8"),
        )

    return httpx.MockTransport(handler)


def test_both_names_build_a_brave_adapter_that_sends_the_configured_key(
    clean_search_environment: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each name reaches Brave, and the credential travels in the header only."""
    for name in (PREFIXED_KEY_NAME, ALIAS_KEY_NAME):
        for other in (PREFIXED_KEY_NAME, ALIAS_KEY_NAME):
            if other != name:
                monkeypatch.delenv(other, raising=False)
        monkeypatch.setenv(name, SYNTHETIC_KEY)
        recorded: list[httpx.Request] = []

        configured = live_brave()
        provider = build_search_provider(
            configured.search_provider.value,
            api_key=configured.search_api_key,
            transport=brave_endpoint(recorded),
        )

        assert isinstance(provider, BraveSearchProvider)
        outcome = provider.search(query())
        assert len(outcome.results) == 1
        assert recorded[0].headers[BRAVE_TOKEN_HEADER] == SYNTHETIC_KEY
        assert str(recorded[0].url).startswith(BRAVE_SEARCH_ENDPOINT)
        assert SYNTHETIC_KEY not in repr(outcome)


def test_no_rendering_of_the_settings_carries_the_key_or_its_length(
    clean_search_environment: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`repr`, `str`, both JSON modes and the value repr are masked or free of the credential."""
    monkeypatch.setenv(ALIAS_KEY_NAME, SYNTHETIC_KEY)

    configured = live_brave()
    renderings = (
        repr(configured),
        str(configured),
        configured.model_dump_json(),
        json.dumps(configured.model_dump(mode="json")),
        repr(configured.search_api_key),
        str(configured.search_api_key),
        repr(type(configured).model_fields),
        repr(type(configured).model_fields["search_api_key"]),
    )
    for rendering in renderings:
        assert_no_key_material(rendering)
    # The field is still a `SecretStr`, which is the only representation that may hold the value.
    assert configured.model_dump(mode="json")["search_api_key"] == "**********"


def test_no_settings_error_or_validation_message_carries_the_key(
    clean_search_environment: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A refused configuration names settings only, whatever the credential looked like."""
    cases: tuple[dict[str, str], ...] = (
        # A live Brave search with an unrelated field invalid, so pydantic renders a failure.
        {
            ALIAS_KEY_NAME: SYNTHETIC_KEY,
            f"{ENV_PREFIX}LLM_TIMEOUT_SECONDS": "not-a-number",
        },
        # A credential past its documented ceiling.
        {ALIAS_KEY_NAME: SYNTHETIC_KEY * 100},
        # A base URL that mistook a credential for its user-information.
        {
            ALIAS_KEY_NAME: SYNTHETIC_KEY,
            f"{ENV_PREFIX}LLM_BASE_URL": f"https://{SYNTHETIC_KEY}@provider.example/v1",
        },
    )
    for environment in cases:
        for name in (PREFIXED_KEY_NAME, ALIAS_KEY_NAME):
            monkeypatch.delenv(name, raising=False)
        for name, value in environment.items():
            monkeypatch.setenv(name, value)
        with pytest.raises(SettingsError) as refused:
            load_settings(env_file=None)
        message = str(refused.value)
        assert_no_key_material(message)
        # A field failure is reduced to the setting names, so the message stays useful.
        assert ENV_PREFIX in message


def test_the_adapter_and_the_registry_carry_no_key_in_a_limit_or_a_log(
    clean_search_environment: None,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A refused provider is a typed limit, and no log record holds the credential."""
    monkeypatch.setenv(ALIAS_KEY_NAME, SYNTHETIC_KEY)
    configured = live_brave()
    endpoint = httpx.MockTransport(
        lambda _request: httpx.Response(
            429,
            headers={"content-type": "application/json"},
            content=json.dumps({"error": {"message": "Too many requests"}}).encode("utf-8"),
        )
    )
    adapter = BraveSearchProvider(
        SearchHttp.build(transport=endpoint), api_key=configured.search_api_key
    )

    with caplog.at_level(logging.DEBUG):
        outcome = adapter.search(query())

    assert outcome.limits[0].reason.value == "rate_limited"
    renderings = (
        repr(outcome),
        str(outcome),
        repr(outcome.limits),
        str(outcome.limits),
        repr(adapter),
        str(adapter),
        caplog.text,
        "".join(record.getMessage() for record in caplog.records),
    )
    for rendering in renderings:
        assert_no_key_material(rendering)


def test_the_registry_names_no_credential_at_all() -> None:
    """The reviewed table records rights, not secrets: no row carries a key or a token header."""
    rendered = (
        "\n".join(repr(row) for row in PROVIDER_RIGHTS.values())
        + "\n"
        + "\n".join(row.rights_statement for row in PROVIDER_RIGHTS.values())
    )
    assert SYNTHETIC_KEY not in rendered
    assert OTHER_KEY not in rendered
    assert BRAVE_TOKEN_HEADER.lower() not in rendered.casefold()
    assert "api_key" not in rendered.casefold()
    for row in PROVIDER_RIGHTS.values():
        assert type(row) is SearchProviderRights
        assert type(row.status) is SearchRightsStatus
        assert not hasattr(row, "api_key")
        assert not hasattr(row, "credential")
