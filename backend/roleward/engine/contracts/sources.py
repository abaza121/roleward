"""Source snapshot and source span contracts.

A source snapshot is one immutable retrieved source version with its access, reuse, extraction and
visibility state (LKRES §3, Engine Spec §3.1). It is *not* a shared knowledge entity: the two
contracts share no field set, both reject unknown fields, and neither has an owner or journey field
of its own — the authorisation scope is carried separately. That difference is what T08 relies on: a
private CV or job text cannot be written as a `Skill`, and a shared entity cannot be written as a
snapshot. `SourceSnapshot.content_hash` keeps the value exactly as it was recorded, and
`normalise_content_hash` is the one boundary that turns the registry's `sha256:<hex>` display form
into the bare hexadecimal form the engine compares, so no committed fixture has to be rewritten.

`SourceSpan` fixes the citation invariant of Engine Spec §3.2. Offsets are zero-based Unicode
code-point indices into the *normalised* text with an exclusive end; `start < end`; the excerpt is
exactly `normalise_source_text(text)[start:end]`. `normalise_source_text` normalises line endings
once, so a CRLF adapter and an LF adapter agree on one offset space. A span is stored either through
the `SourceSpan.build` factory or after `verify_excerpt` has accepted the normalised text, so no
caller can persist an unverified or re-typed passage.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Final, Self

from pydantic import AwareDatetime, Field, StringConstraints, model_validator

from .base import StrictModel
from .enums import ErrorCode
from .envelope import RecordVersion
from .ids import SourceId
from .knowledge import ContractValidationError

#: Free-text title of a source, shown on a citation (LKRES §3).
SourceTitle = Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]

#: Optional publisher or site name of a source (LKRES §3).
SourcePublisher = Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]

#: Free-text description of what a source applies to, for example a target framework version.
SourceApplicability = Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]

#: Section or page locator of a passage, for display only (LKRES §3).
SourceLocator = Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]

#: Canonical URL or private file locator a snapshot was read from (LKRES §3 "canonical URL or
#: private file locator"; Engine Spec §3.1 `locator`).
#:
#: A documented non-empty string, not a URL type: LKRES §3 names two kinds of locator and no
#: specification fixes a URL grammar, so a private file locator must not be rejected for not parsing
#: as a URL. The locator is display and re-fetch provenance only; the engine never resolves it.
SnapshotLocator = Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]

#: Exact passage text; its content is proven against the snapshot's normalised text.
SourceExcerpt = Annotated[str, StringConstraints(min_length=1)]

#: Zero-based Unicode code-point offset into normalised text (Engine Spec §3.2).
SourceOffset = Annotated[int, Field(ge=0)]

#: Prefix the frozen evaluation registry writes before a source's bare SHA-256 digest.
#:
#: The registry records it for readability, while the engine stores, compares and verifies the bare
#: lowercase hexadecimal digest of the exact stored UTF-8 bytes. `normalise_content_hash` is the one
#: place the two forms meet, so the committed fixtures never have to be rewritten.
CONTENT_HASH_PREFIX: Final[str] = "sha256:"


class SourceAccessState(StrEnum):
    """Whether a source's content could be read (Engine Spec §3.2, LKRES §5, §7).

    Both members are named by a specification section; no paywall, robots or login state is
    invented.

    Attributes:
        AVAILABLE: The content was retrieved and may be used within its reuse policy (Engine Spec
            §3.2 `"access_status": "available"`).
        UNAVAILABLE: The content could not be read, so no excerpt may be stored and no coverage
            claimed (LKRES §5 `refresh_source` "unavailable status"; LKRES §7 "access unavailable").
    """

    AVAILABLE = "available"  # Engine Spec §3.2.
    UNAVAILABLE = "unavailable"  # LKRES §5, §7.


class SourceReusePolicy(StrEnum):
    """What may be stored and shown from a source (IDD §4.3, LKRES §4).

    Attributes:
        PERMITTED: Reuse is permitted, so full text and excerpts may be stored (LKRES §4 step 6,
            "permitted reuse").
        METADATA_ONLY: Rights or access do not allow storing content, so only metadata is kept and
            no excerpt is invented (IDD §4.3 "Store metadata-only where reuse is unavailable";
            LKRES §4 step 7 "metadata only").
    """

    PERMITTED = "permitted"  # LKRES §4 step 6.
    METADATA_ONLY = "metadata_only"  # IDD §4.3; LKRES §4 step 7.


class SourceVisibility(StrEnum):
    """Scope of one source record.

    Attributes:
        SHARED: A public document record that may be shared with other learners (IDD §3.4
            `"visibility": "shared"`; LKRES §3 "public document records may be shared only where
            permitted"). It is still a source record, never a shared knowledge entity.
        JOURNEY_PRIVATE: An uploaded or privately fetched source such as a CV or a job text (Engine
            Spec §3.2 `"scope": "journey_private"`; LKRES §3 private locators).
    """

    SHARED = "shared"  # IDD §3.4.
    JOURNEY_PRIVATE = "journey_private"  # Engine Spec §3.2.


class SourceSnapshot(StrictModel):
    """One immutable retrieved source version with its access and reuse state.

    Attributes:
        id: Snapshot identifier (`source:<uuid7>`). D-04 keeps the identifier independent of
            content, because normalisation and extraction changes legitimately change the hash; a
            material change creates a new snapshot (LKRES §4.1).
        version: Monotonic version of the source this snapshot captured. LKRES §3 lists `version`
            beside `sourceId` and Engine Spec §3.1 calls the snapshot an "immutable version". D-04
            never embeds a version inside an identifier, so it is a separate integer rather than a
            fragment of `id` (plan §17.2; finding F-04).
        kind: Record kind, for example `job_text` (Engine Spec §3.2) or `documentation` (IDD §3.2).
            LKRES §3 and Engine Spec §3.1 name the field but no specification enumerates its values,
            so it stays a non-empty string rather than an invented closed vocabulary: by plan §5 a
            closed vocabulary is a contract version event, and E1 owns one. E1 will introduce it
            here as a version bump, not as an incidental edit.
        title: Human-readable title, shown on a citation (LKRES §3).
        publisher: Publisher or site name when known (LKRES §3), otherwise `None`.
        locator: Canonical URL or private file locator the snapshot was read from (LKRES §3;
            Engine Spec §3.1 `locator`; finding F-04).
        access_state: Whether the content could be read (Engine Spec §3.2, LKRES §5, §7).
        reuse_policy: What may be stored and shown (IDD §4.3, LKRES §4).
        extraction_status: Extraction state of the snapshot. LKRES §3 names the field but
            enumerates no values, so this is a non-empty string, not an invented vocabulary: by
            plan §5 a closed vocabulary is a contract version event, and E1 owns one. E1 will
            introduce it here as a version bump, not as an incidental edit.
        content_hash: Hash of the fetched content, used to detect a material change (LKRES §4.1;
            D-04 records it beside the snapshot ID). No specification fixes an algorithm or
            encoding, so this is an opaque non-empty string; E1 fixes the format.
        fetched_at: Retrieval time; must carry a timezone, because refresh decisions compare it with
            a freshness horizon (LKRES §3, §4.1).
        applicability: What the content applies to, for example a target technology version
            (LKRES §3, §4.1). Required, so version-sensitive material cannot be cited silently as
            version-independent.
        visibility: Whether the record is a shareable public document or a journey-private source.
    """

    id: SourceId
    version: RecordVersion
    kind: Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]
    title: SourceTitle
    publisher: SourcePublisher | None = None
    locator: SnapshotLocator
    access_state: SourceAccessState
    reuse_policy: SourceReusePolicy
    extraction_status: Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]
    content_hash: Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]
    fetched_at: AwareDatetime
    applicability: SourceApplicability
    visibility: SourceVisibility


class CapturedPreviewLineage(StrictModel):
    """How one stored source text relates to the preview it was confirmed from.

    The value belongs to the storage envelope, not to the wire contract: it is referenced only by
    `CapturedSourceRecord` in `roleward.engine.ports.store`, so the frozen v1 `SourceSnapshot`
    schema and every other exported v1 document keep their bytes. It records identity and outcomes
    only — a digest and three facts — and never the previewed text, a PDF byte, a file path or a
    page's contents (D-06).

    Attributes:
        preview_content_hash: Lowercase SHA-256 of the text as it was previewed, before the learner
            confirmed it. An edited confirmation keeps this hash so the preview the saved text came
            from stays identifiable; an unedited one records the same hash as the stored text.
        edited: True when the saved text differs from the previewed text, derived by comparing this
            hash with the hash of the text that was actually stored.
        page_locators_retained: True only for an unedited confirmation whose page locators still
            reconstruct the saved text; `False` once the text was edited or a locator was dropped
            as stale.
        captured_at: Capture date the source reported when it has one, or `None`. The PDF preview
            path reports none today, so a confirmation stores `None`; the snapshot's commit instant
            is never substituted for it.
    """

    preview_content_hash: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
    edited: bool
    page_locators_retained: bool
    captured_at: AwareDatetime | None = None

    @model_validator(mode="after")
    def _retained_locators_belong_to_an_unedited_text(self) -> Self:
        """Refuse a lineage that claims retained locators for an edited text.

        Returns:
            The validated lineage unchanged.

        Raises:
            ValueError: If `page_locators_retained` is true while `edited` is true. An edited text
                has different offsets, so a locator kept for it would address text that is no
                longer stored.
        """
        if self.edited and self.page_locators_retained:
            raise ValueError(
                "a preview lineage cannot retain page locators for an edited text: the locators "
                "address the previewed offsets, not the saved text."
            )
        return self


def normalise_content_hash(recorded: str) -> str:
    """Return the engine form of one recorded snapshot content hash.

    The frozen evaluation registry writes a source's digest as `sha256:<hex>` for readability, while
    the engine compares and re-verifies the bare lowercase hexadecimal SHA-256 of the exact stored
    UTF-8 bytes. This helper is the single boundary between those two forms: it drops exactly
    `CONTENT_HASH_PREFIX` and changes nothing else, so a recorded value that is already bare hex is
    returned unchanged and a value in any other form stays unchanged — and therefore cannot pass a
    comparison against a text's own digest.

    Args:
        recorded: Content hash exactly as a snapshot recorded it: the registry form, bare hex, or
            any other opaque value the contract accepted.

    Returns:
        The bare hexadecimal digest the engine compares, or the recorded value unchanged when it
        carries no recognised prefix or nothing beyond the prefix — the normaliser never turns a
        non-empty recording into an empty digest.
    """
    bare = recorded.removeprefix(CONTENT_HASH_PREFIX)
    # The contract requires a non-empty content hash, so a recording of exactly the prefix is
    # not a registry form and is left alone; a comparison against a text digest then fails.
    return bare if bare else recorded


def normalise_source_text(text: str) -> str:
    """Normalise source line endings once, so every adapter shares one offset space.

    Only line endings change: CRLF and a lone CR become LF, in one pass, and nothing else — no
    Unicode normalisation, no whitespace collapsing and no trimming, because offsets must stay
    comparable with the text the passage came from (Engine Spec §3.2 "Normalise line endings once").

    Args:
        text: Source text exactly as an adapter decoded it.

    Returns:
        The text with `\\r\\n` and `\\r` replaced by `\\n`; already-normalised text is returned
        unchanged, so the helper is idempotent.
    """
    return text.replace("\r\n", "\n").replace("\r", "\n")


class SourceSpan(StrictModel):
    """One exact passage of a snapshot, valid against that snapshot's normalised text.

    The offsets are the citation contract: zero-based Unicode code-point indices with an exclusive
    end, addresses into `normalise_source_text` output (Engine Spec §3.2). A span whose excerpt does
    not match that slice is not a citation, so `build` derives the excerpt and `verify_excerpt`
    proves one supplied by a caller.

    Attributes:
        snapshot_id: Snapshot the passage belongs to.
        start: Code-point offset of the first excerpt character.
        end: Exclusive code-point offset of the last excerpt character; strictly greater than
            `start`.
        excerpt: Exactly `normalised_text[start:end]`. Construction also requires it to be
            `end - start` code points long, which catches a re-typed passage immediately; only
            `verify_excerpt` or `build` can prove its content.
        locator: Optional section or page locator, for display only (LKRES §3).
        index_state: Retrieval-index state of the passage. LKRES §3 names the field but enumerates
            no values, so it is a non-empty string rather than an invented vocabulary: by plan §5 a
            closed vocabulary is a contract version event, and E1 owns one. Index revocation
            behaviour itself stays L1-02 work.
    """

    snapshot_id: SourceId
    start: SourceOffset
    end: SourceOffset
    excerpt: SourceExcerpt
    locator: SourceLocator | None = None
    index_state: Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]

    @model_validator(mode="after")
    def _span_is_ordered_and_consistent(self) -> Self:
        """Require `start < end` and an excerpt exactly as wide as the span.

        Returns:
            The validated span unchanged.

        Raises:
            ValueError: If the span is empty or inverted, or if the excerpt width disagrees with the
                offsets — the first sign of an excerpt that was retyped rather than sliced.
        """
        if self.start >= self.end:
            raise ValueError(
                "source span must satisfy start < end with an exclusive end; got "
                f"start={self.start} and end={self.end}."
            )
        if len(self.excerpt) != self.end - self.start:
            raise ValueError(
                f"source span excerpt is {len(self.excerpt)} code points but "
                f"[{self.start}:{self.end}] is {self.end - self.start}; the excerpt must equal the "
                "slice of the normalised text."
            )
        return self

    @classmethod
    def build(
        cls,
        *,
        snapshot_id: SourceId,
        normalised_text: str,
        start: int,
        end: int,
        index_state: str,
        locator: str | None = None,
    ) -> SourceSpan:
        """Build a span whose excerpt is sliced from the normalised text.

        Args:
            snapshot_id: Snapshot the passage belongs to.
            normalised_text: Text already passed through `normalise_source_text`.
            start: Code-point offset of the first excerpt character.
            end: Exclusive code-point offset of the last excerpt character.
            index_state: Retrieval-index state of the passage.
            locator: Optional section or page locator.

        Returns:
            The constructed span, whose excerpt equals `normalised_text[start:end]`.

        Raises:
            ContractValidationError: If the text is not normalised or the offsets fall outside it;
                the excerpt is never guessed and never padded.
        """
        verified = normalise_source_text(normalised_text)
        if verified != normalised_text:
            raise ContractValidationError(
                ErrorCode.INVALID_DOCUMENT,
                "source span offsets address normalised text: pass text through "
                "normalise_source_text before building a span.",
            )
        if end > len(verified):
            raise ContractValidationError(
                ErrorCode.INVALID_DOCUMENT,
                f"source span [{start}:{end}] ends after the {len(verified)}-code-point text.",
            )
        return cls(
            snapshot_id=snapshot_id,
            start=start,
            end=end,
            excerpt=verified[start:end],
            locator=locator,
            index_state=index_state,
        )

    def verify_excerpt(self, normalised_text: str) -> SourceSpan:
        """Prove that `excerpt` is the slice of the normalised text at this span's offsets.

        Args:
            normalised_text: Text already passed through `normalise_source_text`.

        Returns:
            This span, so a verification can be chained into a commit.

        Raises:
            ContractValidationError: If the text is not normalised, if the span runs past the end of
                it, or if the slice differs from `excerpt`. The message reports offsets and lengths
                only: a source excerpt is private data and never appears in an error (D-06).
        """
        if normalise_source_text(normalised_text) != normalised_text:
            raise ContractValidationError(
                ErrorCode.INVALID_DOCUMENT,
                "source span offsets address normalised text: pass text through "
                "normalise_source_text before verifying a span.",
            )
        if self.end > len(normalised_text):
            raise ContractValidationError(
                ErrorCode.INVALID_DOCUMENT,
                f"source span [{self.start}:{self.end}] ends after the {len(normalised_text)}-"
                "code-point text.",
            )
        if normalised_text[self.start : self.end] != self.excerpt:
            raise ContractValidationError(
                ErrorCode.INVALID_DOCUMENT,
                f"source span excerpt does not equal normalised_text[{self.start}:{self.end}] "
                f"(excerpt {len(self.excerpt)} code points, slice "
                f"{len(normalised_text[self.start : self.end])}); a span must quote the exact "
                "normalised slice.",
            )
        return self
