"""Private input text: one normalisation, one hash and one exact half-open span space.

What this module owns
---------------------
Every private job or CV text enters Roleward as untrusted input and leaves as an immutable,
verifiable snapshot. Plan section 4 states the rule this module implements once: "Normalize text
once into UTF-8, with LF line endings and no whitespace trimming or Unicode composition. Use
half-open Unicode code-point offsets, generate/check exact excerpts against the same authorized
version".
`normalise_input_text` turns a submission into `NormalisedText`, `PrivateInputText` is the accepted,
typed submission, `CapturedSource` binds that text to the application-issued `source:<uuid7>`
identity and its version (LKRES section 3, Engine Spec section 3.1), and
`CapturedSource.verify_span` proves or refuses one proposed passage against that single capture.

Normalisation, once
-------------------
CRLF and a lone CR become LF, through the contract package's `normalise_source_text`, so an adapter
and a span test agree on one definition and that helper stays the only place line endings change.
Nothing else happens: no whitespace trimming, no Unicode composition or decomposition, no
replacement of undecodable bytes and no BOM stripping. A combining sequence keeps the code points
the author's encoder produced and a non-breaking space stays where it was, because offsets must keep
addressing the text the passage was read from (Engine Spec section 3.2). The saved text is that
normalised string and its UTF-8 bytes are what the hash covers.

Offsets
-------
A span is a half-open `[start, end)` pair of Unicode code-point offsets into the *saved* text: `end`
is exclusive and a three-byte CJK character or a four-byte astral character is one offset, not three
or four (Engine Spec section 3.2 "offsets are zero-based Unicode code point offsets in normalised
text, with exclusive end"). The empty span is accepted at both edges — `[0:0]` and `[len:len]` —
which is what proves the convention has no off-by-one; an empty span quotes nothing and is not a
citable passage, but it is a valid range. Proposal offsets are checked with `type(value) is int`
rather than `isinstance`, so a JSON `true` cannot pass as `1`.

Hash
----
`NormalisedText.content_hash` is lowercase hexadecimal SHA-256 over the exact stored UTF-8 bytes,
using the record store's single `HASH_ALGORITHM` instead of choosing a second digest.
`verify_text_hash` re-proves a re-read text against the hash recorded with it, so text that was
changed, truncated or re-decoded after capture cannot pass. The hash is an integrity check, never an
identity: the snapshot identifier is application-issued and independent of the content (ADR-004,
D-04).

Ceiling
-------
The CP7-approved upload policy caps private text at 128 KiB of UTF-8 (plan section 5, decisions
index "Input formats and safety"). The ceiling is checked against the submitted bytes and, through
the record invariant, against the stored bytes; normalisation only shrinks text, so a submission can
never be stored above the cap. Oversize input is refused rather than truncated, because truncation
would silently move every later offset.

Scope and identity
------------------
Neither record carries an owner, journey or schema field: scope comes from the authenticated
invocation and is applied by the store, never from a submitted payload (ADR-004, D-06). No
identifier is generated here either. `CapturedSource.bind` validates an identifier the caller
obtained from the `IdFactory` port against D-04's instance grammar, so a model's call-scoped
`temporary_id` (`t1`, `r2`), an uppercase UUID or a canonical `skill:` slug is refused instead of
being persisted.

Purity and errors
-----------------
Every function here is pure: no clock, no randomness, no storage, no environment and no IO, so the
same submission always yields the same text and the same hash, and a fixture manifest hashes
identically on every run. A refusal is the D-06 `ValidationFailure` with `INVALID_DOCUMENT`; it
carries only allowlisted details (`field`, `limit`) and its message states lengths and offsets,
never the private text (D-06, ADR-004).
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Final, Self

from pydantic import TypeAdapter, ValidationError

from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.ids import SourceId
from roleward.engine.contracts.sources import normalise_source_text
from roleward.engine.ports.store import HASH_ALGORITHM
from roleward.engine.runtime.errors import ErrorDetailValue, ValidationFailure

#: CP7-approved ceiling for one private text input, in UTF-8 bytes (plan section 5).
MAX_INPUT_TEXT_BYTES: Final[int] = 128 * 1024

#: Encoding of the bytes a text hash covers.
#:
#: It equals `CANONICAL_JSON_ENCODING` in `roleward.engine.ports.store`, the repository's one text
#: encoding for hashed content; a test pins the two together so they cannot drift apart.
TEXT_ENCODING: Final[str] = "utf-8"

#: D-04's `source:<uuid7>` grammar, reused from the contract package rather than restated here.
#: A `TypeAdapter` applies the grammar exactly as the contract does, so no second spelling of the
#: identifier shape exists in the engine runtime.
_SOURCE_ID_ADAPTER: Final[TypeAdapter[str]] = TypeAdapter(SourceId)


def _invalid(field: str, message: str, *, limit: int | None = None) -> ValidationFailure:
    """Build the D-06 refusal for one invalid private input.

    Args:
        field: Contract field the refusal is about; `field` is a D-06 allowlisted detail key.
        message: Safe text naming the rule that failed; it never quotes the private text.
        limit: Ceiling the input exceeded, when the refusal is about size.

    Returns:
        The failure to raise at the call site, so each refusal reads as one statement.
    """
    details: dict[str, ErrorDetailValue] = {"field": field}
    if limit is not None:
        details["limit"] = limit
    return ValidationFailure(ErrorCode.INVALID_DOCUMENT, message, details=details)


@dataclass(frozen=True, slots=True)
class NormalisedText:
    """One private text exactly as it is stored, proven by its own bytes.

    Construction is the invariant boundary: a `NormalisedText` is always non-empty, always already
    normalised and always inside the byte ceiling, so nothing downstream has to re-check a document
    and no caller can carry a raw submission by accident. Offsets address `text` itself and the hash
    covers `utf8_bytes`, both derived from the one field, so a text and its hash can never disagree.

    Attributes:
        text: The stored text: LF line endings, untrimmed, Unicode-composed exactly as submitted.
    """

    text: str

    def __post_init__(self) -> None:
        """Prove the text is storable before any caller can treat it as captured.

        Raises:
            ValidationFailure: If the text is empty, still carries a carriage return (a caller
                skipped `normalise_input_text`), has no UTF-8 encoding, or exceeds the byte ceiling.
        """
        # An empty document is not a source: there is nothing to snapshot, span or cite.
        if not self.text:
            raise _invalid(
                "text",
                "the private input text is empty; an empty document cannot be "
                "captured as a source snapshot",
            )
        # Line endings are checked through the one normaliser, so a stale rule cannot creep in here.
        if normalise_source_text(self.text) != self.text:
            raise _invalid(
                "text",
                "captured text must already carry LF line endings; normalise the submission once "
                "before capture so offsets cannot drift",
            )
        try:
            stored_bytes = self.utf8_bytes
        except UnicodeEncodeError as exc:
            raise _invalid(
                "text",
                "the text carries a lone surrogate and has no UTF-8 encoding; "
                "only encodable text can be captured",
            ) from exc
        if len(stored_bytes) > MAX_INPUT_TEXT_BYTES:
            raise _invalid(
                "text",
                f"the captured text is {len(stored_bytes)} bytes of UTF-8 but the ceiling is "
                f"{MAX_INPUT_TEXT_BYTES}",
                limit=MAX_INPUT_TEXT_BYTES,
            )

    @property
    def utf8_bytes(self) -> bytes:
        """Return the exact bytes that are stored and hashed.

        Returns:
            The text encoded as UTF-8 with no newline translation, which is what a snapshot keeps.
        """
        return self.text.encode(TEXT_ENCODING)

    @property
    def content_hash(self) -> str:
        """Return the lowercase hexadecimal SHA-256 of the stored bytes.

        Returns:
            Sixty-four lowercase hexadecimal characters; two equal texts always share it and one
            changed code point always changes it.
        """
        return hashlib.new(HASH_ALGORITHM, self.utf8_bytes).hexdigest()

    @property
    def byte_length(self) -> int:
        """Return the stored size in UTF-8 bytes, the size the ceiling applies to."""
        return len(self.utf8_bytes)

    @property
    def code_point_length(self) -> int:
        """Return the length in Unicode code points, which is the offset space of every span."""
        return len(self.text)


def normalise_input_text(raw: bytes | str) -> NormalisedText:
    """Decode, check and normalise one submission into the exact text that will be stored.

    The submission is untrusted. Bytes are decoded strictly as UTF-8 and text is encoded strictly,
    so an undecodable byte or a lone surrogate is refused instead of being replaced. The result is
    then proven by `NormalisedText`, which keeps the empty, carriage-return and ceiling rules in one
    place rather than repeating them here.

    Args:
        raw: Submitted text as bytes exactly as received, or as text an adapter already decoded.
            Both forms describe the same document and normalise to the same record.

    Returns:
        The normalised text, whose `content_hash` covers the bytes it would be stored as.

    Raises:
        ValidationFailure: If the submission is not strict UTF-8, exceeds the byte ceiling before or
            after normalisation, or is empty.
    """
    submitted = _submitted_bytes(raw)
    # The upload ceiling applies to what was submitted; normalisation can only shrink it, so this
    # check can refuse a submission that would have fitted, but never accept one that would not.
    if len(submitted) > MAX_INPUT_TEXT_BYTES:
        raise _invalid(
            "text",
            f"the submitted text is {len(submitted)} bytes of UTF-8 but the ceiling is "
            f"{MAX_INPUT_TEXT_BYTES}; oversize input is refused rather than truncated",
            limit=MAX_INPUT_TEXT_BYTES,
        )
    try:
        decoded = submitted.decode(TEXT_ENCODING)
    except UnicodeDecodeError as exc:
        raise _invalid(
            "text",
            "the submitted text is not valid UTF-8; decode it strictly instead of replacing bytes, "
            "so no offset points at a substituted character",
        ) from exc
    return NormalisedText(normalise_source_text(decoded))


def _submitted_bytes(raw: bytes | str) -> bytes:
    """Return one submission's UTF-8 bytes, refusing text this engine could never store.

    Args:
        raw: Submitted bytes or already-decoded text.

    Returns:
        The submission's UTF-8 bytes, which the pre-normalisation ceiling check measures.

    Raises:
        ValidationFailure: If a text submission cannot be encoded as UTF-8, which only happens for a
            lone surrogate — a value JSON can express and storage cannot.
    """
    if isinstance(raw, bytes):
        return raw
    try:
        return raw.encode(TEXT_ENCODING)
    except UnicodeEncodeError as exc:
        raise _invalid(
            "text",
            "the submitted text carries a lone surrogate and has no UTF-8 "
            "encoding; only encodable text can be captured",
        ) from exc


def verify_text_hash(*, text: str, content_hash: str) -> NormalisedText:
    """Prove one re-read text against the hash recorded with it.

    This is the re-read half of the snapshot contract: the stored text is hashed again and compared
    with the value saved beside it, so a changed, truncated or re-decoded text is caught instead of
    being trusted because it parsed.

    Args:
        text: Text read back from storage, exactly as stored.
        content_hash: Hash recorded with that text when the snapshot was captured.

    Returns:
        The re-read text, already proven to be storable and unchanged.

    Raises:
        ValidationFailure: If the re-read text is not storable at all, or its hash differs from the
            recorded value. The message names the field and none of the text.
    """
    restored = NormalisedText(text)
    if restored.content_hash != content_hash:
        raise _invalid(
            "content_hash",
            "the recorded content hash does not describe the stored "
            "text; the snapshot changed after capture and must be re-read or "
            "re-captured rather than trusted",
        )
    return restored


@dataclass(frozen=True, slots=True)
class PrivateInputText:
    """One accepted private text submission, before it has an authoritative identity.

    A submission is typed by what it is: Engine Spec section 3.2's snapshot example uses
    `"kind": "job_text"` and the extraction path needs the same distinction for a CV, so the kind is
    kept verbatim. It is the snapshot's own documented string; this record invents no vocabulary,
    because a closed one is a contract version event that E1 owns.

    Attributes:
        kind: Documented source kind of the text, for example `job_text`, exactly as the snapshot
            will record it.
        text: The normalised, hashed text exactly as it will be stored.
    """

    kind: str
    text: NormalisedText

    def __post_init__(self) -> None:
        """Refuse a kind no snapshot could record, so no label is silently rewritten.

        Raises:
            ValidationFailure: If `kind` is empty, only whitespace, or padded with whitespace the
                snapshot contract would strip. The accepted value is the snapshot's own string.
        """
        if not self.kind or self.kind != self.kind.strip():
            raise _invalid(
                "kind",
                "the private input needs a non-empty kind such as job_text, with no surrounding "
                "whitespace; the snapshot records the kind verbatim",
            )

    @classmethod
    def capture(cls, *, kind: str, raw: bytes | str) -> Self:
        """Accept one submission: normalise its text once and keep its kind.

        Args:
            kind: Documented source kind, for example `job_text`.
            raw: Submitted text as bytes exactly as received, or as decoded text.

        Returns:
            The accepted input, whose text is already in its stored form.

        Raises:
            ValidationFailure: If the text or the kind fails its rule.
        """
        return cls(kind=kind, text=normalise_input_text(raw))


@dataclass(frozen=True, slots=True)
class SpanProposal:
    """One untrusted span proposal, typically decoded from model output.

    The record only carries a proposal and asserts nothing: every field may be wrong — the snapshot
    may be another source's, the offsets may be reversed or outside the text, and the excerpt may be
    retyped — because `CapturedSource.verify_span` is what proves or refuses it. Keeping the raw
    proposal unvalidated lets one refusal path report which rule failed instead of failing at
    construction with an unrelated error.

    Attributes:
        snapshot_id: Snapshot the proposal claims to quote; it may name another source's or a
            call-scoped `temporary_id` such as `t1`.
        start: Claimed first code-point offset, inclusive.
        end: Claimed end offset, exclusive.
        excerpt: Quoted passage, or `None` to have the verified span derive it from the text.
    """

    snapshot_id: str
    start: int
    end: int
    excerpt: str | None = None


@dataclass(frozen=True, slots=True)
class VerifiedSpan:
    """One proposal proven against the capture it names, ready to become a `SourceSpan`.

    Attributes:
        snapshot_id: Snapshot identifier the text belongs to; it is the captured source's value,
            never the proposal's.
        start: First code-point offset, inclusive.
        end: End offset, exclusive; `start == end` is the valid empty span.
        excerpt: Exactly `stored_text[start:end]`, derived rather than trusted.
    """

    snapshot_id: str
    start: int
    end: int
    excerpt: str

    @property
    def code_point_length(self) -> int:
        """Return the excerpt width in code points, which is `end - start`."""
        return self.end - self.start


@dataclass(frozen=True, slots=True)
class CapturedSource:
    """One immutable captured source text, bound to the application-issued snapshot identity.

    `SourceSnapshot` carries a source's metadata and an opaque content hash but not its text, and
    Engine Spec section 3.1 keeps the exact text with the snapshot version. This record is that
    text half, and it can only be built from an accepted input and a D-04 identifier, so a passage
    is always verified against one version of one snapshot. The snapshot's `kind` is deliberately
    absent: the metadata record owns it, and a second copy here could disagree with the first.

    Attributes:
        source_id: Snapshot identifier (`source:<uuid7>`) the text belongs to. It is application
            issued; `bind` only validates the grammar and never generates a value.
        version: Monotonic snapshot version this capture records (LKRES section 3), so the same text
            at a later version is a different capture.
        text: The normalised, hashed text.
    """

    source_id: str
    version: int
    text: NormalisedText

    @classmethod
    def bind(cls, *, source_id: str, version: int, private_input: PrivateInputText) -> Self:
        """Bind one accepted input to the identity and version the store will record.

        Args:
            source_id: Application-issued `source:<uuid7>` identifier from the `IdFactory` port.
            version: Positive snapshot version the capture records.
            private_input: Accepted submission whose text is captured.

        Returns:
            The captured source, ready to be stored beside its snapshot metadata.

        Raises:
            ValidationFailure: If the identifier is not a D-04 `source:<uuid7>` value or the version
                is not a positive integer.
        """
        return cls(
            source_id=_checked_source_id(source_id),
            version=_checked_version(version),
            text=private_input.text,
        )

    @property
    def content_hash(self) -> str:
        """Return the hash of the captured bytes, the value a re-read is proven against."""
        return self.text.content_hash

    def verify_span(self, proposal: SpanProposal) -> VerifiedSpan:
        """Prove one proposed passage against this capture, or refuse it.

        Counting code points is arithmetic a model cannot do reliably, so the quoted text decides
        the offsets: when the range the proposal names does not hold the excerpt it quoted, the
        excerpt is located in this capture and the unique occurrence becomes the passage. Evidence
        stays proved — a quote that occurs nowhere, or more than once, is still refused rather than
        guessed at — and the excerpt of the verified span is always this capture's own slice.

        Args:
            proposal: Untrusted span proposal, typically model output.

        Returns:
            The verified span, whose excerpt is this capture's exact `[start:end]` slice.

        Raises:
            ValidationFailure: If the proposal names another snapshot, carries a non-integer
                offset, is reversed or outside the text and quotes nothing this capture holds, or
                quotes an excerpt that neither matches its offsets nor occurs exactly once.
                Details name the field; no excerpt text travels in the message.
        """
        if proposal.snapshot_id != self.source_id:
            raise _invalid(
                "snapshot_id",
                "the span names another snapshot; a passage may only "
                "quote the text of the snapshot it names",
            )
        # The capture is the only text a proposal can be proven against, so the offsets are checked
        # against this text's code-point length and never against a caller-supplied document.
        text = self.text.text
        if type(proposal.start) is not int or type(proposal.end) is not int:
            raise _invalid(
                "span",
                "span offsets must be integers; a JSON boolean or a quoted "
                "number is not a code-point offset",
            )
        start, end = _resolved_range(text, proposal)
        return VerifiedSpan(
            snapshot_id=self.source_id,
            start=start,
            end=end,
            excerpt=text[start:end],
        )


def _resolved_range(text: str, proposal: SpanProposal) -> tuple[int, int]:
    """Return the half-open range of `text` a proposal actually addresses.

    Args:
        text: The captured text the proposal is proved against.
        proposal: Span proposal whose offsets and excerpt may disagree.

    Returns:
        The proposal's own offsets when they are a half-open range inside the text and hold the
        excerpt it quoted, or the offsets of the excerpt's one occurrence in the text.

    Raises:
        ValidationFailure: If the offsets are not a half-open range inside the text and the excerpt
            is not found either, or if the offsets are inside the text but hold other text and the
            excerpt occurs nowhere or more than once. A repeated quote is ambiguous, so it is never
            resolved by picking an occurrence.
    """
    start, end = proposal.start, proposal.end
    in_range = 0 <= start <= end <= len(text)
    if in_range and (proposal.excerpt is None or text[start:end] == proposal.excerpt):
        return start, end
    located = _unique_occurrence(text, proposal.excerpt)
    if located is not None:
        return located
    if not in_range:
        raise _invalid(
            "span",
            f"the span [{start}:{end}] is not a half-open range inside the "
            f"{len(text)}-code-point text",
        )
    excerpt = proposal.excerpt or ""
    raise _invalid(
        "excerpt",
        f"the quoted excerpt of {len(excerpt)} code points does not equal the "
        f"{end - start} code points stored at [{start}:{end}] and does not occur exactly once in "
        "the captured text; a span must quote a passage the snapshot holds",
    )


def _unique_occurrence(text: str, excerpt: str | None) -> tuple[int, int] | None:
    """Return the one half-open range where an excerpt occurs in a text.

    Args:
        text: Text the excerpt is searched in.
        excerpt: Quoted passage, or `None` when the proposal quoted none.

    Returns:
        The offsets of the excerpt's single occurrence, or `None` when it is absent, empty or
        occurs more than once.
    """
    if not excerpt:
        return None
    first = text.find(excerpt)
    if first < 0 or text.find(excerpt, first + 1) >= 0:
        return None
    return first, first + len(excerpt)


def _checked_source_id(value: str) -> str:
    """Validate one application-issued snapshot identifier against D-04's grammar.

    Args:
        value: Candidate identifier, exactly as the `IdFactory` port returned it.

    Returns:
        The identifier unchanged; the grammar already fixes its spelling.

    Raises:
        ValidationFailure: If the value is not `source:<lowercase uuid7>`. The message never echoes
            the value, because a rejected value is untrusted text from a caller or a model.
    """
    try:
        return _SOURCE_ID_ADAPTER.validate_python(value)
    except ValidationError as exc:
        raise _invalid(
            "source_id",
            "the snapshot identifier must be an application-issued "
            "source:<uuid7> value; identifiers come from the IdFactory port and never "
            "from a caller or a model",
        ) from exc


def _checked_version(value: int) -> int:
    """Validate the positive snapshot version one capture records.

    Args:
        value: Candidate version.

    Returns:
        The version unchanged.

    Raises:
        ValidationFailure: If the value is not a positive integer. `type(value) is int` rather than
            `isinstance` refuses a JSON `true`, which `isinstance` would read as `1`.
    """
    if type(value) is not int or value < 1:
        raise _invalid(
            "version",
            "the captured source needs a positive integer version; a "
            "snapshot is versioned, never unversioned",
        )
    return value
