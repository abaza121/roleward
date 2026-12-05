"""Private input text tests: one normalisation, one hash and exact half-open span verification.

I1.02 acceptance: the exact stored UTF-8 text is hashed, and CRLF, non-ASCII, combining characters
and edge offsets round-trip without trimming or index drift. Oversize, invalid, empty and falsely
quoted input are refused, a span that names another snapshot is refused, and no record accepts a
caller scope or a model-generated identifier.

Every fixture is synthetic and built from explicit escapes rather than source line endings, so a
CRLF checkout of this file cannot change a fixture (`.gitattributes`; plan-review finding F-02). No
test reads storage, a clock, a provider or the network: the pytest network guard stays in force.
"""

from __future__ import annotations

import hashlib
import inspect
import json
import re
from dataclasses import FrozenInstanceError, fields
from typing import Final

import pytest

from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.sources import normalise_source_text
from roleward.engine.ports import store as store_port
from roleward.engine.runtime.errors import ValidationFailure
from roleward.engine.runtime.input_text import (
    MAX_INPUT_TEXT_BYTES,
    TEXT_ENCODING,
    CapturedSource,
    NormalisedText,
    PrivateInputText,
    SpanProposal,
    normalise_input_text,
    verify_text_hash,
)

#: Snapshot identifiers used by the fixtures; both are valid D-04 `source:<uuid7>` values.
SOURCE_ID: Final[str] = "source:0190f3a0-6666-7000-8000-abcdefabcdef"
OTHER_SOURCE_ID: Final[str] = "source:0190f3a0-7777-7000-8000-abcdefabcdef"

#: Synthetic job text with two CRLF terminators, a BMP apostrophe and one astral character.
CRLF_JOB_TEXT: Final[str] = "Design reliable APIs.\r\nShip it \U0001f980 today.\r\nDone."

#: The text CRLF_JOB_TEXT is stored as: two CRLF terminators become two LF terminators.
LF_JOB_TEXT: Final[str] = "Design reliable APIs.\nShip it \U0001f980 today.\nDone."


def _captured(
    raw: str | bytes = CRLF_JOB_TEXT,
    *,
    source_id: str = SOURCE_ID,
    version: int = 1,
) -> CapturedSource:
    """Capture one synthetic submission under a D-04 snapshot identifier.

    Args:
        raw: Submitted text as bytes or as decoded text.
        source_id: Application-issued snapshot identifier the capture binds to.
        version: Snapshot version the capture records.

    Returns:
        The captured source, as the ingest path would store it.
    """
    accepted = PrivateInputText.capture(kind="job_text", raw=raw)
    return CapturedSource.bind(source_id=source_id, version=version, private_input=accepted)


def test_crlf_input_is_stored_with_lf_line_endings_only() -> None:
    """A CRLF submission is normalised once, so the saved text is the LF text."""
    normalised = normalise_input_text(CRLF_JOB_TEXT)

    assert normalised.text == LF_JOB_TEXT
    assert "\r" not in normalised.text
    # Each CRLF terminator saved one byte and one code point: nothing else about the text moved.
    assert normalised.byte_length == len(CRLF_JOB_TEXT.encode("utf-8")) - 2
    assert normalised.code_point_length == len(CRLF_JOB_TEXT) - 2


def test_a_lone_carriage_return_is_a_line_ending_in_the_same_offset_space() -> None:
    """A lone CR is a line ending too, so one offset space covers every adapter's text."""
    normalised = normalise_input_text("first\rsecond\r\nthird")

    assert normalised.text == "first\nsecond\nthird"
    assert normalised.code_point_length == 18


def test_normalisation_is_idempotent_and_accepts_bytes_or_decoded_text() -> None:
    """A second pass changes nothing, and bytes and decoded text describe the same record."""
    once = normalise_input_text(CRLF_JOB_TEXT)
    twice = normalise_input_text(once.text)
    from_bytes = normalise_input_text(CRLF_JOB_TEXT.encode("utf-8"))

    assert twice == once
    assert twice.content_hash == once.content_hash
    assert from_bytes == once


def test_the_hash_covers_the_exact_stored_utf8_bytes() -> None:
    """The recorded hash is SHA-256 over the normalised bytes, not over the raw submission."""
    normalised = normalise_input_text(CRLF_JOB_TEXT)

    expected = hashlib.sha256(LF_JOB_TEXT.encode("utf-8")).hexdigest()

    assert normalised.content_hash == expected
    assert re.fullmatch(r"[0-9a-f]{64}", normalised.content_hash) is not None
    assert normalised.content_hash != hashlib.sha256(CRLF_JOB_TEXT.encode("utf-8")).hexdigest()


def test_non_ascii_and_astral_text_round_trips_without_index_drift() -> None:
    """Code points, not bytes or UTF-16 units, are the offsets a passage is addressed with."""
    text = "Caf\u00e9 \u65e5\u672c\u8a9e \U0001f980"
    normalised = normalise_input_text(text)
    captured = _captured(text)
    emoji_offset = text.index("\U0001f980")

    verified = captured.verify_span(SpanProposal(SOURCE_ID, emoji_offset, emoji_offset + 1))

    assert normalised.text == text
    assert normalised.code_point_length == len(text)
    assert normalised.byte_length == len(text.encode("utf-8"))
    assert normalised.byte_length > normalised.code_point_length
    assert verified.excerpt == "\U0001f980"
    assert verified.code_point_length == 1
    assert len("\U0001f980".encode("utf-8")) == 4  # Four stored bytes, still one offset.


def test_combining_characters_are_neither_composed_nor_decomposed() -> None:
    """Unicode composition is never applied, so an author's code points and their hash survive."""
    decomposed = "Cafe\u0301"
    composed = "Caf\u00e9"

    decomposed_text = normalise_input_text(decomposed)
    composed_text = normalise_input_text(composed)

    assert decomposed_text.text == decomposed
    assert composed_text.text == composed
    assert decomposed_text.code_point_length == len(decomposed) == 5
    assert composed_text.code_point_length == len(composed) == 4
    assert decomposed_text.content_hash != composed_text.content_hash


def test_whitespace_and_edge_padding_are_never_trimmed() -> None:
    """Leading and trailing whitespace is part of the document, so it is stored and hashed."""
    padded = "  Line one. \t\n\nLine two.  \n"

    normalised = normalise_input_text(padded)

    assert normalised.text == padded
    assert normalised.byte_length == len(padded.encode("utf-8"))
    assert normalised.content_hash == hashlib.sha256(padded.encode("utf-8")).hexdigest()


def test_input_at_the_byte_ceiling_is_accepted() -> None:
    """The CP7 ceiling is inclusive: exactly 128 KiB of UTF-8 is storable."""
    normalised = normalise_input_text("a" * MAX_INPUT_TEXT_BYTES)

    assert normalised.byte_length == MAX_INPUT_TEXT_BYTES
    assert normalised.code_point_length == MAX_INPUT_TEXT_BYTES


def test_input_above_the_byte_ceiling_is_refused_with_the_limit() -> None:
    """Oversize input is refused rather than truncated, so no offset can move silently."""
    oversize = ("a" * (MAX_INPUT_TEXT_BYTES + 1), "\u00e9" * (MAX_INPUT_TEXT_BYTES // 2 + 1))

    for submission in oversize:
        with pytest.raises(ValidationFailure) as caught:
            normalise_input_text(submission)
        assert caught.value.code is ErrorCode.INVALID_DOCUMENT
        assert caught.value.details["field"] == "text"
        assert caught.value.details["limit"] == MAX_INPUT_TEXT_BYTES
        assert caught.value.retryable is False


def test_oversize_submitted_bytes_are_refused_before_normalisation() -> None:
    """The upload ceiling applies to what was submitted, not only to what would be stored."""
    submitted = b"\r\n" * (MAX_INPUT_TEXT_BYTES // 2 + 1)

    # The fixture is only meaningful if the normalised form would have fitted the ceiling.
    assert len(submitted) == MAX_INPUT_TEXT_BYTES + 2
    assert len(normalise_source_text(submitted.decode("utf-8"))) <= MAX_INPUT_TEXT_BYTES

    with pytest.raises(ValidationFailure) as caught:
        normalise_input_text(submitted)
    assert caught.value.details["field"] == "text"
    assert caught.value.details["limit"] == MAX_INPUT_TEXT_BYTES


@pytest.mark.parametrize("empty", ["", b""])
def test_empty_input_is_refused(empty: str | bytes) -> None:
    """An empty document has nothing to snapshot, span or cite, so it is not a source."""
    with pytest.raises(ValidationFailure) as caught:
        normalise_input_text(empty)

    assert caught.value.code is ErrorCode.INVALID_DOCUMENT
    assert caught.value.details["field"] == "text"


def test_undecodable_bytes_are_refused_instead_of_replaced() -> None:
    """A strict UTF-8 decode is required: a substituted character would move every later offset."""
    with pytest.raises(ValidationFailure) as caught:
        normalise_input_text(b"synthetic \xff job text")

    assert caught.value.details["field"] == "text"
    # The refusal names the field and the rule, never the submitted text (D-06).
    assert "synthetic" not in str(caught.value)


def test_a_lone_surrogate_is_refused_because_it_has_no_utf8_encoding() -> None:
    """Text JSON can express but UTF-8 cannot encode is not a document this engine can store."""
    with pytest.raises(ValidationFailure) as caught:
        normalise_input_text("synthetic \ud800 job text")

    assert caught.value.details["field"] == "text"
    assert "synthetic" not in str(caught.value)


def test_captured_text_can_never_be_built_from_unnormalised_text() -> None:
    """The record refuses a carriage return, so raw text cannot be carried as a capture."""
    with pytest.raises(ValidationFailure) as caught:
        NormalisedText("first\r\nsecond")

    assert caught.value.details["field"] == "text"


def test_a_re_read_text_is_proven_against_its_recorded_hash() -> None:
    """Re-reading the stored columns proves the snapshot still holds the bytes it was saved with."""
    captured = _captured()
    stored = json.loads(
        json.dumps(
            {"content_hash": captured.content_hash, "text": captured.text.text},
            ensure_ascii=False,
        )
    )

    reread = verify_text_hash(text=stored["text"], content_hash=stored["content_hash"])

    assert reread.text == captured.text.text
    assert reread.content_hash == captured.content_hash

    with pytest.raises(ValidationFailure) as caught:
        verify_text_hash(text=captured.text.text + " ", content_hash=captured.content_hash)
    assert caught.value.details["field"] == "content_hash"

    with pytest.raises(ValidationFailure) as caught_hash:
        verify_text_hash(text=captured.text.text, content_hash="0" * 64)
    assert caught_hash.value.details["field"] == "content_hash"


def test_edge_offsets_include_the_empty_span_at_the_start_and_at_the_end() -> None:
    """The half-open convention has no off-by-one: both empty edge spans are valid ranges."""
    captured = _captured("Synthetic line.\nSecond line.")
    length = captured.text.code_point_length
    cases = ((0, 0, ""), (length, length, ""), (0, length, captured.text.text))

    for start, end, expected in cases:
        verified = captured.verify_span(SpanProposal(SOURCE_ID, start, end))
        assert verified.snapshot_id == SOURCE_ID
        assert verified.start == start
        assert verified.end == end
        assert verified.excerpt == expected
        assert verified.code_point_length == end - start


def test_offsets_are_code_points_not_utf8_bytes() -> None:
    """A three-byte CJK character occupies one offset, so slicing by offsets stays exact."""
    captured = _captured("\u65e5\u672c\u8a9e text")

    verified = captured.verify_span(SpanProposal(SOURCE_ID, 0, 3))

    assert verified.excerpt == "\u65e5\u672c\u8a9e"
    assert verified.code_point_length == 3
    assert len("\u65e5\u672c\u8a9e".encode("utf-8")) == 9


def test_a_span_over_a_normalised_newline_matches_the_stored_text_only() -> None:
    """The same offsets address different code points in the raw CRLF text, so one space is used."""
    captured = _captured(CRLF_JOB_TEXT)
    stored_text = captured.text.text
    newline = stored_text.index("\n")
    expected = stored_text[newline - 3 : newline + 3]

    verified = captured.verify_span(SpanProposal(SOURCE_ID, newline - 3, newline + 3))

    assert verified.excerpt == expected
    assert "\n" in verified.excerpt
    assert CRLF_JOB_TEXT[newline - 3 : newline + 3] != expected


def test_a_span_that_names_another_snapshot_is_refused() -> None:
    """A passage crossing snapshots is not evidence for either: the capture proves its own text."""
    captured = _captured(source_id=SOURCE_ID)
    foreign_ids = (OTHER_SOURCE_ID, "t1", "source:0190F3A0-6666-7000-8000-abcdefabcdef")

    for foreign_id in foreign_ids:
        with pytest.raises(ValidationFailure) as caught:
            captured.verify_span(SpanProposal(foreign_id, 0, 1))
        assert caught.value.code is ErrorCode.INVALID_DOCUMENT
        assert caught.value.details["field"] == "snapshot_id"
        # Neither identifier is echoed: one of them may belong to another actor's record.
        assert foreign_id not in str(caught.value)
        assert OTHER_SOURCE_ID not in str(caught.value)


@pytest.mark.parametrize(
    ("start", "end"),
    [(-1, 2), (3, 2), (0, 6), (6, 6), (True, 2), (2, True)],
)
def test_reversed_out_of_range_and_non_integer_offsets_are_refused(start: int, end: int) -> None:
    """A half-open range must satisfy 0 <= start <= end <= length, with real integer offsets."""
    captured = _captured("abcde")

    with pytest.raises(ValidationFailure) as caught:
        captured.verify_span(SpanProposal(SOURCE_ID, start, end))

    assert caught.value.details["field"] == "span"


def test_a_falsely_quoted_excerpt_is_refused_and_never_echoed() -> None:
    """A retyped or truncated quote is not a citation; the private excerpt stays out of errors."""
    captured = _captured("Synthetic backend job text.")
    retyped = "Synthetic backend job text!"

    with pytest.raises(ValidationFailure) as caught:
        captured.verify_span(SpanProposal(SOURCE_ID, 0, len(retyped), excerpt=retyped))
    assert caught.value.details["field"] == "excerpt"
    assert "Synthetic" not in str(caught.value)

    with pytest.raises(ValidationFailure) as caught_width:
        captured.verify_span(SpanProposal(SOURCE_ID, 0, 6, excerpt="Synth"))
    assert caught_width.value.details["field"] == "excerpt"


def test_an_omitted_excerpt_is_derived_from_the_captured_slice() -> None:
    """A proposal without a quote is accepted, and the excerpt comes from the stored text."""
    captured = _captured("Synthetic backend job text.")

    verified = captured.verify_span(SpanProposal(SOURCE_ID, 10, 17))

    assert verified.excerpt == "backend"


def test_the_records_carry_no_owner_journey_or_schema_scope() -> None:
    """Scope is supplied by the authorised invocation, never by a record or a payload."""
    accepted = PrivateInputText.capture(kind="job_text", raw="Synthetic job text.")
    captured = CapturedSource.bind(source_id=SOURCE_ID, version=1, private_input=accepted)
    scoped_names = {"owner_id", "journey_id", "principal_id", "schema_version"}

    assert not scoped_names & {field.name for field in fields(accepted)}
    assert not scoped_names & {field.name for field in fields(captured)}
    assert not scoped_names & set(inspect.signature(PrivateInputText.capture).parameters)
    assert not scoped_names & set(inspect.signature(CapturedSource.bind).parameters)


def test_a_model_generated_or_malformed_identifier_is_refused() -> None:
    """Only an application-issued source:<uuid7> value is stored, and it is never echoed."""
    accepted = PrivateInputText.capture(kind="job_text", raw="Synthetic job text.")
    refused = (
        "t1",
        "r2",
        "skill:api-idempotency",
        "source:0190F3A0-6666-7000-8000-abcdefabcdef",
        "source:0190f3a0-6666-4000-8000-abcdefabcdef",
    )

    for identifier in refused:
        with pytest.raises(ValidationFailure) as caught:
            CapturedSource.bind(source_id=identifier, version=1, private_input=accepted)
        assert caught.value.code is ErrorCode.INVALID_DOCUMENT
        assert caught.value.details["field"] == "source_id"
        assert identifier not in str(caught.value)


def test_the_captured_version_must_be_a_positive_integer() -> None:
    """A snapshot is versioned; zero, a negative version and a JSON true are not versions."""
    accepted = PrivateInputText.capture(kind="job_text", raw="Synthetic job text.")

    for version in (0, -1, True):
        with pytest.raises(ValidationFailure) as caught:
            CapturedSource.bind(source_id=SOURCE_ID, version=version, private_input=accepted)
        assert caught.value.details["field"] == "version"

    assert CapturedSource.bind(source_id=SOURCE_ID, version=7, private_input=accepted).version == 7


def test_the_private_input_kind_is_required_and_never_rewritten() -> None:
    """Every input states what its text is; a padded label is refused, not quietly stripped."""
    for refused_kind in ("", "   ", "\t\n", " job_text ", "job_text\n"):
        with pytest.raises(ValidationFailure) as caught:
            PrivateInputText.capture(kind=refused_kind, raw="Synthetic job text.")
        assert caught.value.details["field"] == "kind"

    assert PrivateInputText.capture(kind="job_text", raw="Synthetic.").kind == "job_text"


def test_a_captured_source_round_trips_through_its_stored_columns() -> None:
    """Stored text and hash survive a JSON round trip and still prove the same snapshot."""
    captured = _captured("\u65e5\u672c\u8a9e \U0001f980 line.\r\nSecond line.")
    recorded = json.dumps(
        {
            "content_hash": captured.content_hash,
            "source_id": captured.source_id,
            "text": captured.text.text,
            "version": captured.version,
        },
        ensure_ascii=False,
        sort_keys=True,
    )

    stored = json.loads(recorded)
    reread = verify_text_hash(text=stored["text"], content_hash=stored["content_hash"])

    assert reread.text == captured.text.text
    assert reread.byte_length == captured.text.byte_length
    assert reread.content_hash == captured.content_hash
    assert "\r" not in reread.text


def test_the_records_are_immutable() -> None:
    """A captured snapshot version cannot be edited in place: a change is a new capture."""
    captured = _captured()
    attribute = "version"

    with pytest.raises(FrozenInstanceError):
        setattr(captured, attribute, 2)


def test_the_hash_reuses_the_record_stores_digest_and_encoding() -> None:
    """The text hash is the store's digest over the store's encoding, so neither can drift."""
    normalised = normalise_input_text(CRLF_JOB_TEXT)
    expected = hashlib.new(
        store_port.HASH_ALGORITHM, normalised.text.encode(store_port.CANONICAL_JSON_ENCODING)
    ).hexdigest()

    assert TEXT_ENCODING == store_port.CANONICAL_JSON_ENCODING
    assert normalised.content_hash == expected
