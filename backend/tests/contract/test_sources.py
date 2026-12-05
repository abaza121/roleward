"""Source contract tests: snapshot state, citation spans and private-to-shared separation.

B2 acceptance: a span's excerpt must equal the slice of the normalised text, so no citation can be
invented or retyped. The tests cover CRLF normalisation and a non-BMP (astral) code point, because
Engine Spec §3.2 defines offsets in Unicode code points of normalised text rather than in bytes or
UTF-16 units. T08's source half is here too: a journey-private snapshot is a different contract from
a shared entity, so a private source cannot be written as shared.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from roleward.engine.contracts import schema_manifest
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.knowledge import ContractValidationError, KnowledgeStatus, Skill
from roleward.engine.contracts.sources import (
    SourceAccessState,
    SourceReusePolicy,
    SourceSnapshot,
    SourceSpan,
    SourceVisibility,
    normalise_source_text,
)

#: Snapshot and span identifiers used by the synthetic fixtures; both are valid D-04 values.
SOURCE_ID = "source:0190f3a0-6666-7000-8000-abcdefabcdef"
OTHER_SOURCE_ID = "source:0190f3a0-7777-7000-8000-abcdefabcdef"

#: Synthetic job text with one CRLF line ending, a BMP apostrophe and one astral emoji.
JOB_TEXT = "Design reliable HTTP APIs.\r\nC# experience required. Ship it \U0001f980 now."

#: The same synthetic text after line-ending normalisation.
NORMALISED_JOB_TEXT = normalise_source_text(JOB_TEXT)


def _snapshot(
    identifier: str = SOURCE_ID,
    access_state: SourceAccessState = SourceAccessState.AVAILABLE,
    visibility: SourceVisibility = SourceVisibility.JOURNEY_PRIVATE,
) -> SourceSnapshot:
    """Build one synthetic source snapshot.

    Args:
        identifier: Snapshot identifier.
        access_state: Whether the content could be read.
        visibility: Whether the record is a shareable public document or a private source.

    Returns:
        A valid snapshot carrying synthetic text only.
    """
    return SourceSnapshot(
        id=identifier,
        version=1,
        kind="job_text",
        title="Synthetic backend job description",
        publisher="Synthetic Publisher",
        locator="file:///synthetic/job-description.txt",
        access_state=access_state,
        reuse_policy=SourceReusePolicy.PERMITTED,
        extraction_status="extracted",
        content_hash="synthetic-content-hash-0001",
        fetched_at=datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC),
        applicability="Version-independent",
        visibility=visibility,
    )


def test_snapshot_round_trips_through_json() -> None:
    """Dumping and re-validating a snapshot preserves every value and enum member."""
    original = _snapshot()

    restored = SourceSnapshot.model_validate_json(original.model_dump_json())

    assert restored == original
    assert restored.access_state is SourceAccessState.AVAILABLE
    assert restored.reuse_policy is SourceReusePolicy.PERMITTED
    assert restored.visibility is SourceVisibility.JOURNEY_PRIVATE
    assert restored.publisher == "Synthetic Publisher"
    assert restored.fetched_at == original.fetched_at
    assert restored.fetched_at.utcoffset() == timedelta(0)


def test_snapshot_rejects_unknown_fields() -> None:
    """An adapter cannot add a field the contract does not define."""
    payload = _snapshot().model_dump()
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        SourceSnapshot.model_validate({**payload, "normalised_text": "not part of this contract"})


def test_snapshot_rejects_owner_and_journey_fields() -> None:
    """T08: the scope is separate, so a snapshot payload cannot claim an owner or journey."""
    payload = _snapshot().model_dump()
    for scoped_field in ("owner_id", "journey_id"):
        with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
            SourceSnapshot.model_validate({**payload, scoped_field: "not-part-of-the-payload"})
    assert not {"owner_id", "journey_id"} & set(SourceSnapshot.model_fields)


def test_private_source_cannot_be_written_as_a_shared_entity() -> None:
    """T08: the two contracts share no field set, so neither can be narrowed into the other."""
    with pytest.raises(ValidationError):
        Skill.model_validate(_snapshot().model_dump())
    with pytest.raises(ValidationError):
        SourceSnapshot.model_validate(
            Skill(
                id="skill:api-idempotency",
                label="API idempotency",
                definition="Design operations so a retry does not repeat an unexpected effect",
                status=KnowledgeStatus.PROPOSED,
            ).model_dump()
        )


def test_source_vocabularies_are_closed_and_specification_named() -> None:
    """Access, reuse and visibility accept only the members a specification section names."""
    assert [member.value for member in SourceAccessState] == ["available", "unavailable"]
    assert [member.value for member in SourceReusePolicy] == ["permitted", "metadata_only"]
    assert [member.value for member in SourceVisibility] == ["shared", "journey_private"]

    payload = _snapshot().model_dump()
    for field, invalid in (
        ("access_state", "paywalled"),
        ("reuse_policy", "metadata-only"),
        ("visibility", "private"),
    ):
        with pytest.raises(ValidationError):
            SourceSnapshot.model_validate({**payload, field: invalid})


@pytest.mark.parametrize("field", ["kind", "extraction_status", "index_state", "content_hash"])
def test_open_vocabulary_fields_still_reject_an_empty_value(field: str) -> None:
    """A field whose vocabulary E1 has not named yet is still a required, non-empty string."""
    payload = _snapshot().model_dump()
    for empty in ("", "   "):
        with pytest.raises(ValidationError):
            SourceSnapshot.model_validate({**payload, field: empty})


def test_span_index_state_rejects_an_empty_value() -> None:
    """The span's index state is a non-empty string until E1 names its vocabulary."""
    with pytest.raises(ValidationError):
        SourceSpan(
            snapshot_id=SOURCE_ID,
            start=0,
            end=4,
            excerpt="Desi",
            index_state="",
        )


def test_snapshot_requires_a_timezone_aware_fetch_time() -> None:
    """A naive timestamp cannot be compared with a freshness horizon, so it is rejected."""
    payload = _snapshot().model_dump() | {"fetched_at": datetime(2026, 1, 2, 3, 4, 5)}
    with pytest.raises(ValidationError, match="timezone"):
        SourceSnapshot.model_validate(payload)


def test_normalisation_collapses_line_endings_once() -> None:
    """CRLF and a lone CR become LF, and a second pass changes nothing."""
    assert normalise_source_text("first\r\nsecond\rthird\nfourth") == "first\nsecond\nthird\nfourth"
    assert normalise_source_text(NORMALISED_JOB_TEXT) == NORMALISED_JOB_TEXT
    assert "\r" not in NORMALISED_JOB_TEXT
    # Nothing else may change: offsets must stay comparable with the adapter's own text.
    assert NORMALISED_JOB_TEXT.startswith("Design reliable HTTP APIs.\nC# experience")


def test_build_derives_the_excerpt_from_the_normalised_text() -> None:
    """The factory slices the excerpt, so a caller never types it."""
    span = SourceSpan.build(
        snapshot_id=SOURCE_ID,
        normalised_text=NORMALISED_JOB_TEXT,
        start=0,
        end=25,
        index_state="indexed",
        locator="line 1",
    )

    assert span.excerpt == "Design reliable HTTP APIs"
    assert span.verify_excerpt(NORMALISED_JOB_TEXT) is span
    assert span.locator == "line 1"


def test_span_offsets_are_code_points_across_a_normalised_newline() -> None:
    """A CRLF input shares one offset space after normalisation, and raw text is refused."""
    newline_offset = NORMALISED_JOB_TEXT.index("\n")
    span = SourceSpan.build(
        snapshot_id=SOURCE_ID,
        normalised_text=NORMALISED_JOB_TEXT,
        start=newline_offset - 3,
        end=newline_offset + 3,
        index_state="indexed",
    )

    assert span.excerpt == "Is.\nC#"
    assert span.verify_excerpt(NORMALISED_JOB_TEXT) is span
    # The raw CRLF text has an extra code unit and one more character: offsets would silently drift.
    with pytest.raises(ContractValidationError, match="address normalised text"):
        span.verify_excerpt(JOB_TEXT)


def test_span_offsets_count_astral_code_points() -> None:
    """An astral character is one code point, so it occupies one offset like any other."""
    emoji_offset = NORMALISED_JOB_TEXT.index("\U0001f980")
    span = SourceSpan.build(
        snapshot_id=SOURCE_ID,
        normalised_text=NORMALISED_JOB_TEXT,
        start=emoji_offset,
        end=emoji_offset + 1,
        index_state="indexed",
    )

    assert span.excerpt == "\U0001f980"
    assert span.end - span.start == 1
    assert len("\U0001f980".encode()) == 4  # Four UTF-8 bytes, still one code point.
    assert span.verify_excerpt(NORMALISED_JOB_TEXT) is span


def test_span_excerpt_must_equal_the_slice_of_normalised_text() -> None:
    """A retyped excerpt of the same width is still not a citation, so verification rejects it."""
    span = SourceSpan.build(
        snapshot_id=SOURCE_ID,
        normalised_text=NORMALISED_JOB_TEXT,
        start=0,
        end=25,
        index_state="indexed",
    )
    retyped = span.model_copy(update={"excerpt": "Design reliable HTTP API."})

    with pytest.raises(ContractValidationError, match="does not equal normalised_text") as caught:
        retyped.verify_excerpt(NORMALISED_JOB_TEXT)
    assert caught.value.code is ErrorCode.INVALID_DOCUMENT
    # The message reports offsets and lengths, never the private excerpt itself (D-06).
    assert "Design reliable" not in str(caught.value)


def test_span_rejects_an_excerpt_of_the_wrong_width() -> None:
    """A hand-written excerpt whose width disagrees with its offsets fails at construction."""
    with pytest.raises(ValidationError, match="must equal the slice of the normalised text"):
        SourceSpan(
            snapshot_id=SOURCE_ID,
            start=0,
            end=25,
            excerpt="Design versioned HTTP",
            index_state="indexed",
        )


@pytest.mark.parametrize(("start", "end"), [(5, 5), (9, 4), (0, 0)])
def test_span_requires_start_before_end(start: int, end: int) -> None:
    """An empty or inverted span is rejected: the end offset is exclusive and comes after start."""
    with pytest.raises(ValidationError):
        SourceSpan(
            snapshot_id=SOURCE_ID,
            start=start,
            end=end,
            excerpt="x" * max(end - start, 1),
            index_state="indexed",
        )


def test_span_rejects_a_negative_offset() -> None:
    """Offsets are zero-based, so a negative value is not an offset."""
    with pytest.raises(ValidationError):
        SourceSpan(
            snapshot_id=SOURCE_ID,
            start=-1,
            end=4,
            excerpt="Desi",
            index_state="indexed",
        )


def test_span_end_past_the_text_is_rejected() -> None:
    """A span that runs past the normalised text is rejected rather than silently truncated."""
    span = SourceSpan(
        snapshot_id=SOURCE_ID,
        start=0,
        end=4,
        excerpt="Desi",
        index_state="indexed",
    )
    with pytest.raises(ContractValidationError, match="ends after the"):
        span.verify_excerpt("Des")
    with pytest.raises(ContractValidationError, match="ends after the"):
        SourceSpan.build(
            snapshot_id=SOURCE_ID,
            normalised_text="Design",
            start=0,
            end=7,
            index_state="indexed",
        )


def test_build_rejects_unnormalised_text() -> None:
    """A caller must normalise once; the factory never re-slices silently."""
    with pytest.raises(ContractValidationError, match="address normalised text"):
        SourceSpan.build(
            snapshot_id=SOURCE_ID,
            normalised_text=JOB_TEXT,
            start=0,
            end=25,
            index_state="indexed",
        )


@pytest.mark.parametrize(
    "identifier",
    [
        "span:0190f3a0-8888-7000-8000-abcdefabcdef",  # A span ID is not a snapshot ID.
        "synthetic-job-text",  # Free text is not a persisted identifier.
        "source:job-001:v1",  # Not the D-04 instance grammar.
    ],
)
def test_span_requires_a_d04_snapshot_identifier(identifier: str) -> None:
    """A span points at a D-04 snapshot identifier, so no free-form citation string is accepted."""
    with pytest.raises(ValidationError):
        SourceSpan(
            snapshot_id=identifier,
            start=0,
            end=4,
            excerpt="Desi",
            index_state="indexed",
        )


def test_spans_of_two_snapshots_are_distinct_records() -> None:
    """Two spans over identical text stay separate records when they cite different snapshots."""
    first = SourceSpan.build(
        snapshot_id=SOURCE_ID,
        normalised_text=NORMALISED_JOB_TEXT,
        start=0,
        end=25,
        index_state="indexed",
    )
    second = SourceSpan.build(
        snapshot_id=OTHER_SOURCE_ID,
        normalised_text=NORMALISED_JOB_TEXT,
        start=0,
        end=25,
        index_state="indexed",
    )

    assert first.excerpt == second.excerpt
    assert first.snapshot_id != second.snapshot_id
    assert first != second


def test_source_models_are_registered_in_the_schema_manifest() -> None:
    """Both source contracts are exported, so a schema reader sees the same shapes."""
    exported = {schema_manifest.export_name(target) for target in schema_manifest.SCHEMA_EXPORTS}
    assert {"SourceSnapshot.json", "SourceSpan.json"} <= exported
