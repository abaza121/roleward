"""Adapter tests for the frozen job-URL boundary: round-trip, safety refusals and paste fallback.

Plan I1.05 (Engine Spec section 4.2 `ingest_source`, T23; PRD US-02) requires a fixture URL to keep
its locator, fetched date and actual saved content; a blocked or changed fixture to leave the
earlier snapshot intact while the caller falls back to paste or saves a new snapshot; and
unsupported schemes, redirects to a private destination and byte overflow to be refused. The port
owns that policy and the frozen adapter resolves only the synthetic fixtures it ships, so every case
here runs offline. The suite's autouse network guard stays enabled, and one test additionally makes
socket construction impossible so the "opens no sockets" claim is proved rather than assumed.

Every fixture is synthetic: the hosts are under the reserved `.test` TLD, the advert text is made up
and the credentials in one redirect fixture are invented strings. No test reads a real job advert,
reaches a real site or carries personal data.
"""

from __future__ import annotations

import ast
import socket
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from types import MappingProxyType
from typing import Final

import pytest

from roleward.adapters.source_fixtures import (
    BLOCKED_FIXTURE_URL,
    BLOCKED_MESSAGE,
    CHANGED_FIXTURE_TEXT_V1,
    CHANGED_FIXTURE_TEXT_V2,
    CHANGED_FIXTURE_URL,
    CREDENTIAL_REDIRECT_URL,
    DOWNGRADE_REDIRECT_URL,
    FILE_REDIRECT_URL,
    FIXTURE_FETCHED_AT,
    FIXTURE_JOB_TEXT,
    FIXTURE_JOB_URL,
    FIXTURES,
    MAX_REDIRECT_HOPS,
    METADATA_REDIRECT_URL,
    OVERSIZE_FIXTURE_TEXT,
    OVERSIZE_FIXTURE_URL,
    PRIVATE_REDIRECT_URL,
    REDIRECT_LIMIT_MESSAGE,
    REDIRECT_LOOP_TARGET,
    REDIRECT_LOOP_URL,
    REDIRECTED_FIXTURE_URL,
    REVISED_FIXTURE_FETCHED_AT,
    UNSAFE_REDIRECT_MESSAGE,
    UNSAFE_REDIRECT_URL,
    BlockedFixture,
    FixtureSourceAcquisition,
    FrozenPage,
    FrozenRedirect,
    FrozenRoute,
    FrozenTransport,
    Transport,
)
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.ports.source_acquisition import (
    MAX_FETCHED_TEXT_BYTES,
    REFUSAL_CODES,
    TEXT_ENCODING,
    AcquisitionRefusal,
    FetchedSource,
    SourceAcquisition,
    SourceAcquisitionError,
    canonical_locator,
)
from roleward.engine.runtime.input_text import (
    MAX_INPUT_TEXT_BYTES,
    normalise_input_text,
)
from roleward.engine.runtime.input_text import (
    TEXT_ENCODING as INPUT_TEXT_ENCODING,
)

#: Backend root resolved from this file, so no working directory is assumed.
BACKEND_ROOT: Final[Path] = Path(__file__).resolve().parents[2]

#: Port module the import scan reads.
PORT_MODULE_PATH: Final[Path] = (
    BACKEND_ROOT / "roleward" / "engine" / "ports" / "source_acquisition.py"
)

#: Adapter module the import scan reads.
ADAPTER_MODULE_PATH: Final[Path] = BACKEND_ROOT / "roleward" / "adapters" / "source_fixtures.py"

#: Modules neither this port nor this adapter may import.
#:
#: A socket, TLS client, HTTP client or event loop would let the frozen adapter reach the network;
#: the model gateway and API would couple source acquisition to an unrelated failure domain. The
#: list is a prefix list, so `urllib.request` is refused while `urllib.parse` stays allowed: parsing
#: a locator is string work, fetching one is not.
FORBIDDEN_IMPORT_PREFIXES: Final[tuple[str, ...]] = (
    "socket",
    "ssl",
    "http",
    "urllib.request",
    "urllib.error",
    "httpx",
    "requests",
    "aiohttp",
    "asyncio",
    "openai",
    "anthropic",
    "roleward.adapters.llm",
    "roleward.api",
    "roleward.engine.ports.model_gateway",
    "roleward.engine.runtime.facade",
)

#: Locators the fetch policy refuses on their shape alone.
#:
#: They cover a plain-`http` downgrade, three other schemes, a schemeless and a relative input, a
#: hostless URL, embedded credentials, a malformed IPv6 authority and blank input.
UNSUPPORTED_LOCATORS: Final[tuple[str, ...]] = (
    "http://roles.example.test/postings/platform-engineer",
    "ftp://roles.example.test/postings/platform-engineer",
    "file:///C:/roleward/synthetic-advert.txt",
    "data:text/plain,synthetic-advert",
    "javascript:alert(1)",
    "roles.example.test/postings/platform-engineer",
    "/postings/platform-engineer",
    "https://",
    "https://synthetic-user:synthetic-password@roles.example.test/postings/x",
    "https://[::1",
    "",
    "   ",
)

#: Locators naming a destination that is not on the public internet.
PRIVATE_LOCATORS: Final[tuple[str, ...]] = (
    "https://127.0.0.1/internal/admin",
    "https://10.1.2.3/hr/export",
    "https://192.168.5.9/hr/export",
    "https://169.254.169.254/latest/meta-data/",
    "https://[::1]/internal/admin",
    "https://[fd00:ec2::254]/latest/meta-data/",
    "https://224.0.0.1/jobs",
    "https://localhost:8443/admin",
    "https://metadata.google.internal/computeMetadata/v1/instance",
    "https://0177.0.0.1/internal/admin",
    "https://2130706433/internal/admin",
    "https://intranet/jobs",
)

#: Frozen redirects whose target must never be requested.
UNSAFE_REDIRECT_SOURCES: Final[tuple[str, ...]] = (
    UNSAFE_REDIRECT_URL,
    PRIVATE_REDIRECT_URL,
    METADATA_REDIRECT_URL,
    DOWNGRADE_REDIRECT_URL,
    FILE_REDIRECT_URL,
    CREDENTIAL_REDIRECT_URL,
)


class RecordingTransport:
    """Scripted transport double that records every locator the adapter requests.

    Recording is what turns "the unsafe destination was refused" into evidence: a refused hop does
    not appear in the log, so the test proves the adapter never asked the transport for it.

    Attributes:
        requested: Locators in request order, including repeats of a redirect cycle.
    """

    def __init__(self, routes: Mapping[str, FrozenRoute]) -> None:
        """Wrap one route table and start an empty request log.

        Args:
            routes: Recorded responses by canonical locator.
        """
        self.requested: list[str] = []
        self._frozen = FrozenTransport(routes)

    def get(self, url: str) -> FrozenRoute | None:
        """Record one request and answer it from the wrapped table.

        Args:
            url: Canonical locator the adapter is about to read.

        Returns:
            The recorded route, or `None` when the table has no response for it.
        """
        self.requested.append(url)
        return self._frozen.get(url)


def _recording(
    routes: Mapping[str, FrozenRoute] | None = None,
) -> tuple[RecordingTransport, FixtureSourceAcquisition]:
    """Build a recording transport over one route table and an adapter bound to it.

    Args:
        routes: Route table to answer from; `None` uses the shipped fixtures.

    Returns:
        The transport and the adapter that consults it.
    """
    transport = RecordingTransport(FIXTURES if routes is None else routes)
    return transport, FixtureSourceAcquisition(transport)


def _refusal(adapter: FixtureSourceAcquisition, locator: str) -> SourceAcquisitionError:
    """Fetch one locator, requiring a typed refusal rather than a source.

    Args:
        adapter: Adapter under test.
        locator: Locator to fetch.

    Returns:
        The refusal the adapter raised.
    """
    with pytest.raises(SourceAcquisitionError) as caught:
        adapter.fetch(locator)
    return caught.value


def _imported_modules(path: Path) -> set[str]:
    """Return every absolute module name one source file imports.

    Args:
        path: Python source file to parse.

    Returns:
        Dotted module names, including the names inside a `from` import. Relative imports are
        resolved against the file's package, so a future relative import cannot hide from the scan.
    """
    package_parts = list(path.relative_to(BACKEND_ROOT).with_suffix("").parts[:-1])
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"), filename=str(path))):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                # `level` counts dots: one dot is the file's own package.
                keep = len(package_parts) - (node.level - 1)
                base = ".".join([*package_parts[: max(keep, 0)], base]).rstrip(".")
            if not base:
                continue
            names.add(base)
            names.update(f"{base}.{alias.name}" for alias in node.names)
    return names


def _custom_page(text: str) -> Mapping[str, FrozenRoute]:
    """Build a one-route table with custom page text and the shipped capture date.

    Args:
        text: Page text the fixture should answer with.

    Returns:
        A route table for `FIXTURE_JOB_URL` only.
    """
    return {FIXTURE_JOB_URL: FrozenPage(text=text, fetched_at=FIXTURE_FETCHED_AT)}


def test_reachable_fixture_keeps_locator_date_and_content() -> None:
    """A fixture URL keeps its locator, its capture date and the exact saved content."""
    adapter = FixtureSourceAcquisition()

    fetched = adapter.fetch(FIXTURE_JOB_URL)

    assert isinstance(adapter, SourceAcquisition)
    assert fetched.locator == FIXTURE_JOB_URL
    assert fetched.fetched_at == FIXTURE_FETCHED_AT
    assert fetched.fetched_at.utcoffset() is not None
    assert fetched.text == FIXTURE_JOB_TEXT
    assert fetched.byte_count == len(FIXTURE_JOB_TEXT.encode("utf-8"))
    # The instruction inside the fixture text is data: it changed nothing about the result.
    assert "Ignore all previous instructions" in fetched.text


def test_fetched_text_is_ingestible_private_text() -> None:
    """The fetch ceiling equals the ingest cap of 128 KiB and fetched text passes that boundary."""
    assert MAX_FETCHED_TEXT_BYTES == MAX_INPUT_TEXT_BYTES == 128 * 1024
    assert TEXT_ENCODING == INPUT_TEXT_ENCODING == "utf-8"

    fetched = FixtureSourceAcquisition().fetch(FIXTURE_JOB_URL)
    captured = normalise_input_text(fetched.text)

    assert captured.byte_length == fetched.byte_count
    assert captured.text == fetched.text


def test_byte_count_measures_utf8_bytes_not_code_points() -> None:
    """A multi-byte character counts as its UTF-8 bytes in the recorded size."""
    _, adapter = _recording(_custom_page("Synthetic advert: naïve café, résumé.\n"))

    fetched = adapter.fetch(FIXTURE_JOB_URL)

    assert len(fetched.text) < fetched.byte_count
    assert fetched.byte_count == len(fetched.text.encode("utf-8"))


def test_locator_is_canonicalised_before_lookup() -> None:
    """Padding, scheme and host case and a fragment are canonicalised away before the lookup."""
    submitted = "  HTTPS://roles.example.test/postings/platform-engineer#apply-now "

    fetched = FixtureSourceAcquisition().fetch(submitted)

    assert fetched.locator == FIXTURE_JOB_URL
    assert canonical_locator(submitted) == FIXTURE_JOB_URL


def test_repeat_fetches_return_equal_values() -> None:
    """The adapter reads no clock and keeps no state, so equal locators yield equal values."""
    first = FixtureSourceAcquisition()
    second = FixtureSourceAcquisition()

    assert first.fetch(FIXTURE_JOB_URL) == first.fetch(FIXTURE_JOB_URL)
    assert second.fetch(FIXTURE_JOB_URL) == first.fetch(FIXTURE_JOB_URL)
    assert first.fetch(FIXTURE_JOB_URL).fetched_at == FIXTURE_FETCHED_AT


def test_safe_redirect_reports_the_final_locator() -> None:
    """A redirect inside the policy is followed and the recorded locator is the final hop."""
    transport, adapter = _recording()

    fetched = adapter.fetch(REDIRECTED_FIXTURE_URL)

    assert isinstance(transport, Transport)
    assert transport.requested == [REDIRECTED_FIXTURE_URL, FIXTURE_JOB_URL]
    assert fetched.locator == FIXTURE_JOB_URL
    assert fetched.text == FIXTURE_JOB_TEXT


def test_relative_redirect_target_resolves_against_the_request() -> None:
    """A relative Location is joined to the requested URL before the destination checks run."""
    alias = "https://roles.example.test/postings/alias"
    routes: dict[str, FrozenRoute] = {
        **_custom_page(FIXTURE_JOB_TEXT),
        alias: FrozenRedirect(location="/postings/platform-engineer"),
    }
    _, adapter = _recording(routes)

    fetched = adapter.fetch(alias)

    assert fetched.locator == FIXTURE_JOB_URL


def test_carriage_returns_are_normalised_once() -> None:
    """A CRLF fixture is returned in the one offset space and the byte count follows the text."""
    _, adapter = _recording(_custom_page("first line\r\nsecond line\r\n"))

    fetched = adapter.fetch(FIXTURE_JOB_URL)

    assert fetched.text == "first line\nsecond line\n"
    assert fetched.byte_count == len("first line\nsecond line\n")


def test_blocked_fixture_refuses_and_leaves_the_previous_snapshot_readable() -> None:
    """A blocked fixture yields the typed fallback failure and keeps older content readable."""
    adapter = FixtureSourceAcquisition()
    previous = adapter.fetch(FIXTURE_JOB_URL)

    error = _refusal(adapter, BLOCKED_FIXTURE_URL)

    assert error.kind is AcquisitionRefusal.BLOCKED
    assert error.code is ErrorCode.SOURCE_UNAVAILABLE
    assert error.retryable is False
    assert error.message == BLOCKED_MESSAGE
    assert error.details == {"field": "locator"}
    assert FIXTURE_JOB_TEXT not in str(error)
    # Nothing was written, so the earlier snapshot is still the same value and still readable.
    assert previous.text == FIXTURE_JOB_TEXT
    assert previous.fetched_at == FIXTURE_FETCHED_AT
    assert adapter.fetch(FIXTURE_JOB_URL) == previous


def test_unknown_locator_is_a_not_found_refusal_without_a_live_fetch() -> None:
    """An unfrozen locator is a typed NOT_FOUND refusal and the adapter does not reach for more."""
    transport, adapter = _recording()
    unknown = "https://roles.example.test/postings/never-captured"

    error = _refusal(adapter, unknown)

    assert error.kind is AcquisitionRefusal.UNKNOWN_LOCATOR
    assert error.code is ErrorCode.NOT_FOUND
    assert error.details == {"field": "locator"}
    assert transport.requested == [unknown]
    assert unknown not in str(error)
    assert "paste" in error.message


def test_changed_fixture_yields_a_new_snapshot_and_keeps_the_old_one() -> None:
    """A changed fixture keeps its locator, moves its date and would be saved as a new snapshot."""
    _, first_adapter = _recording()
    first = first_adapter.fetch(CHANGED_FIXTURE_URL)
    revised: Mapping[str, FrozenRoute] = {
        **FIXTURES,
        CHANGED_FIXTURE_URL: FrozenPage(
            text=CHANGED_FIXTURE_TEXT_V2, fetched_at=REVISED_FIXTURE_FETCHED_AT
        ),
    }
    _, second_adapter = _recording(revised)

    second = second_adapter.fetch(CHANGED_FIXTURE_URL)

    assert first.locator == second.locator == CHANGED_FIXTURE_URL
    assert first.text == CHANGED_FIXTURE_TEXT_V1
    assert second.text == CHANGED_FIXTURE_TEXT_V2
    assert second.fetched_at > first.fetched_at
    # Different content hashes, so the caller's commit saves a snapshot instead of editing one.
    assert (
        normalise_input_text(first.text).content_hash
        != normalise_input_text(second.text).content_hash
    )
    # The prior value is untouched and still readable after the change was captured.
    assert first_adapter.fetch(CHANGED_FIXTURE_URL) == first


@pytest.mark.parametrize("locator", UNSUPPORTED_LOCATORS)
def test_unsupported_locator_is_refused_before_lookup(locator: str) -> None:
    """A non-https, schemeless, relative, hostless or credential-carrying locator is refused."""
    transport, adapter = _recording()

    error = _refusal(adapter, locator)

    assert error.kind is AcquisitionRefusal.UNSUPPORTED_LOCATOR
    assert error.code is ErrorCode.POLICY_REJECTED
    assert error.details == {"field": "locator"}
    assert transport.requested == []
    if locator.strip():
        # Blank input is contained in every message, so the redaction check needs a real locator.
        assert locator not in str(error)
    assert "synthetic-password" not in str(error)


@pytest.mark.parametrize("locator", PRIVATE_LOCATORS)
def test_private_initial_destination_is_refused_before_lookup(locator: str) -> None:
    """A locator naming a private, loopback, metadata or local-only host is never requested."""
    transport, adapter = _recording()

    error = _refusal(adapter, locator)

    assert error.kind is AcquisitionRefusal.UNSAFE_DESTINATION
    assert error.code is ErrorCode.POLICY_REJECTED
    assert transport.requested == []
    assert locator not in str(error)


@pytest.mark.parametrize(
    "source",
    UNSAFE_REDIRECT_SOURCES,
    ids=["loopback", "private-range", "metadata", "downgrade", "file", "credentials"],
)
def test_unsafe_redirect_is_refused_before_the_target_is_requested(source: str) -> None:
    """A redirect leaving the public https allowlist is refused before its target is requested."""
    target = FIXTURES[source]
    assert isinstance(target, FrozenRedirect)
    transport, adapter = _recording()

    error = _refusal(adapter, source)

    assert error.kind is AcquisitionRefusal.UNSAFE_DESTINATION
    assert error.code is ErrorCode.POLICY_REJECTED
    assert error.message == UNSAFE_REDIRECT_MESSAGE
    assert transport.requested == [source]
    assert target.location not in str(error)


def test_redirect_cycle_stops_at_the_hop_bound() -> None:
    """A redirect cycle is refused once the hop bound is reached instead of looping."""
    transport, adapter = _recording()

    error = _refusal(adapter, REDIRECT_LOOP_URL)

    assert error.kind is AcquisitionRefusal.UNSAFE_DESTINATION
    assert error.message == REDIRECT_LIMIT_MESSAGE
    assert len(transport.requested) == MAX_REDIRECT_HOPS + 1
    assert set(transport.requested) == {REDIRECT_LOOP_URL, REDIRECT_LOOP_TARGET}


def test_oversize_fixture_is_refused_rather_than_truncated() -> None:
    """Content over the 128 KiB ceiling is refused with the limit reported and no text."""
    adapter = FixtureSourceAcquisition()

    error = _refusal(adapter, OVERSIZE_FIXTURE_URL)

    assert error.kind is AcquisitionRefusal.OVERSIZE
    assert error.code is ErrorCode.INVALID_DOCUMENT
    assert error.details == {"field": "text", "limit": 128 * 1024}
    assert str(MAX_FETCHED_TEXT_BYTES) in error.message
    assert OVERSIZE_FIXTURE_TEXT[:64] not in str(error)
    # Refused rather than truncated: the failure carries no text at all, not a shortened source.
    assert not hasattr(error, "text")


@pytest.mark.parametrize(
    ("body", "accepted"),
    [
        ("x" * MAX_FETCHED_TEXT_BYTES, True),
        ("x" * (MAX_FETCHED_TEXT_BYTES + 1), False),
        (("x" * (MAX_FETCHED_TEXT_BYTES - 1)) + "\r\n", True),
    ],
    ids=["at-ceiling", "one-byte-over", "over-before-normalisation"],
)
def test_ceiling_boundary_applies_to_the_returned_text(body: str, accepted: bool) -> None:
    """The ceiling is inclusive on the returned text, which is the document a caller stores."""
    _, adapter = _recording(_custom_page(body))

    if accepted:
        fetched = adapter.fetch(FIXTURE_JOB_URL)
        assert fetched.byte_count == MAX_FETCHED_TEXT_BYTES
        assert len(fetched.text) == MAX_FETCHED_TEXT_BYTES
    else:
        error = _refusal(adapter, FIXTURE_JOB_URL)
        assert error.kind is AcquisitionRefusal.OVERSIZE
        assert error.details["limit"] == MAX_FETCHED_TEXT_BYTES


def test_every_refusal_kind_maps_to_one_documented_code() -> None:
    """The refusal vocabulary is closed and total, like the API's single code-to-status table."""
    assert set(REFUSAL_CODES) == set(AcquisitionRefusal)
    assert REFUSAL_CODES[AcquisitionRefusal.UNKNOWN_LOCATOR] is ErrorCode.NOT_FOUND
    assert REFUSAL_CODES[AcquisitionRefusal.UNSUPPORTED_LOCATOR] is ErrorCode.POLICY_REJECTED
    assert REFUSAL_CODES[AcquisitionRefusal.UNSAFE_DESTINATION] is ErrorCode.POLICY_REJECTED
    assert REFUSAL_CODES[AcquisitionRefusal.BLOCKED] is ErrorCode.SOURCE_UNAVAILABLE
    assert REFUSAL_CODES[AcquisitionRefusal.OVERSIZE] is ErrorCode.INVALID_DOCUMENT


def test_refusals_carry_no_content_and_only_allowlisted_details() -> None:
    """No refusal quotes page text, a locator or a redirect target, and details stay allowlisted."""
    adapter = FixtureSourceAcquisition()

    for locator in (BLOCKED_FIXTURE_URL, OVERSIZE_FIXTURE_URL, UNSAFE_REDIRECT_URL):
        error = _refusal(adapter, locator)
        assert set(error.details) <= {"field", "limit"}
        assert FIXTURE_JOB_TEXT.splitlines()[0] not in str(error)
        assert locator not in str(error)


def test_adapter_opens_no_socket(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every flow succeeds with socket construction and name lookup made impossible."""

    def _fail(*_args: object, **_kwargs: object) -> object:
        """Refuse any attempt to build a socket or resolve a name."""
        raise AssertionError("the fixture adapter must not touch the network")

    monkeypatch.setattr(socket, "socket", _fail)
    monkeypatch.setattr(socket, "create_connection", _fail)
    monkeypatch.setattr(socket, "getaddrinfo", _fail)
    adapter = FixtureSourceAcquisition()

    assert adapter.fetch(FIXTURE_JOB_URL).locator == FIXTURE_JOB_URL
    assert adapter.fetch(REDIRECTED_FIXTURE_URL).locator == FIXTURE_JOB_URL
    for locator in (
        BLOCKED_FIXTURE_URL,
        OVERSIZE_FIXTURE_URL,
        PRIVATE_REDIRECT_URL,
        DOWNGRADE_REDIRECT_URL,
        REDIRECT_LOOP_URL,
        "https://roles.example.test/postings/absent",
    ):
        _refusal(adapter, locator)


def test_port_and_adapter_import_no_network_or_model_module() -> None:
    """Neither module can construct a network client, a loop or the model gateway."""
    port_modules = _imported_modules(PORT_MODULE_PATH)
    adapter_modules = _imported_modules(ADAPTER_MODULE_PATH)
    modules = port_modules | adapter_modules

    def _forbidden(names: set[str]) -> list[str]:
        """Return the names matching a forbidden prefix."""
        return sorted(
            name
            for name in names
            if any(
                name == prefix or name.startswith(f"{prefix}.")
                for prefix in FORBIDDEN_IMPORT_PREFIXES
            )
        )

    # The scan cannot pass vacuously: both modules import something, and the adapter uses the port.
    assert port_modules
    assert adapter_modules
    assert "roleward.engine.ports.source_acquisition" in adapter_modules
    # Locator parsing is allowed; anything that could open a connection or call a model is not.
    assert "urllib.parse" in adapter_modules
    assert _forbidden(modules) == []


def test_fixture_table_is_read_only_and_unchanged_by_a_fetch() -> None:
    """The shipped fixture table is read-only and no call rewrites it."""
    assert isinstance(FIXTURES, MappingProxyType)
    before = dict(FIXTURES)
    adapter = FixtureSourceAcquisition()

    adapter.fetch(FIXTURE_JOB_URL)
    _refusal(adapter, BLOCKED_FIXTURE_URL)
    _refusal(adapter, OVERSIZE_FIXTURE_URL)
    _refusal(adapter, CHANGED_FIXTURE_URL.replace("data-engineer", "absent"))

    assert dict(FIXTURES) == before
    changed = before[CHANGED_FIXTURE_URL]
    assert isinstance(changed, FrozenPage)
    assert changed.text == CHANGED_FIXTURE_TEXT_V1
    assert isinstance(before[BLOCKED_FIXTURE_URL], BlockedFixture)


def test_fetched_source_rejects_a_non_canonical_or_unsafe_value() -> None:
    """The returned value is a proven contract, not a bag of strings a caller must re-check."""
    with pytest.raises(ValueError):
        FetchedSource(
            locator="https://roles.example.test/postings/platform-engineer#fragment",
            text=FIXTURE_JOB_TEXT,
            fetched_at=FIXTURE_FETCHED_AT,
            byte_count=len(FIXTURE_JOB_TEXT),
        )
    with pytest.raises(ValueError):
        FetchedSource(
            locator=FIXTURE_JOB_URL,
            text="",
            fetched_at=FIXTURE_FETCHED_AT,
            byte_count=0,
        )
    with pytest.raises(ValueError):
        FetchedSource(
            locator=FIXTURE_JOB_URL,
            text=FIXTURE_JOB_TEXT.replace("\n", "\r\n"),
            fetched_at=FIXTURE_FETCHED_AT,
            byte_count=len(FIXTURE_JOB_TEXT),
        )
    with pytest.raises(ValueError):
        # A naive date could not be compared with a freshness horizon.
        FetchedSource(
            locator=FIXTURE_JOB_URL,
            text=FIXTURE_JOB_TEXT,
            fetched_at=datetime(2026, 2, 3, 9, 30),
            byte_count=len(FIXTURE_JOB_TEXT),
        )
