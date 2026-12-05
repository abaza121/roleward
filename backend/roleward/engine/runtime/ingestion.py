"""The scoped `ingest_source` operation: capture private text once, then read that exact snapshot.

What this module owns
---------------------
Engine Spec section 4.2 gives `ingest_source` one job: take authorised private text and return the
snapshot it was stored as. `SourceIngestionService.ingest_source` is that operation's engine-side
implementation. It accepts an already-typed `PrivateInputText` (the submission `I1.02`'s
`input_text` module normalised and hashed) plus the descriptive metadata a `SourceSnapshot`
requires, and a `Scope` the runtime derived from the authenticated principal. It never accepts an
identifier, an owner or a journey: the `source:<uuid7>` identity is minted here through the injected
identifier source, and every row is written with the caller's scope.

The service is deliberately not registered in the operation catalogue yet. Registering
`ingest_source` on the facade is `I1.17`'s job; this module states the operation's persistence
contract so that registration only has to bind a payload model, a result model and a handler to it.

One snapshot, one version
-------------------------
A captured source is immutable (Engine Spec section 3.1; ADR-004 D-04). The stored document is a
`CapturedSourceRecord`: the `SourceSnapshot` metadata nested beside the exact normalised text, with
`records.version = 1` and `snapshot.version = 1`. `snapshot.content_hash` is the SHA-256 of the
stored UTF-8 bytes, computed once by `NormalisedText`; nothing here recomputes or re-spells that
hash. A changed text is a *new* submission with a *new* identifier, never version 2 of the old one:
`require_single_version` refuses that write as a typed document failure, and the partial unique
index `uq_records_source_single_version` is the database backstop.

Replay and identifier allocation
--------------------------------
The commit path owns idempotency, exactly as it does for a journey create. `ingest_source` first
asks `CapturedSourceCommitter.stored_source_commit` whether the caller's key already committed a
snapshot in this scope:

* if it did, the stored identifier and the stored retrieval instant are reused to rebuild the same
  request, so an identical retry *replays* the original receipt and returns the same snapshot;
* if it did not, the identifier source mints a fresh `source:<uuid7>` and the current instant
  becomes the snapshot's `fetched_at`.

The second commit still decides replay versus `IDEMPOTENCY_CONFLICT` by comparing request hashes, so
the same key with *different* text is a typed conflict that writes nothing, and the earlier bytes
stay readable. Because the retry rebuilds `fetched_at` from storage, the request hash is stable even
though the retry reads a fresh clock: no second idempotency rule is invented here.

Scope, failures and privacy
---------------------------
Every read and write takes the caller's `Scope` first and filters inside the statement, so another
owner's snapshot and a snapshot that does not exist raise the identical `NotFoundFailure` (D-06, no
existence oracle). A failure raises a typed D-06 family before any content reaches storage: a bad
submission is `ValidationFailure` with only `field` in its details, a stale version is the store's
`STALE_VERSION`, a foreign identifier is `NOT_FOUND`. Failure text names fields and versions, never
the submitted text, an excerpt or a hash fragment, and this module writes no logs at all — so no
action log can carry content either.

Transaction boundary
--------------------
Three steps, and only the last opens a write transaction: read the stored receipt (a deferred read),
prepare the snapshot and document as plain values, then one `BEGIN IMMEDIATE` commit. No model,
search or HTTP call happens inside the commit; the text was normalised before this service was
called, and the clock is read once, before the write. The receipt read and the commit are separate
short transactions, which is what lets a failed commit leave the prior snapshot, its receipt and its
history exactly as they were.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final

from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.ids import RunId, SourceId
from roleward.engine.contracts.scope import Scope
from roleward.engine.contracts.sources import (
    CapturedPreviewLineage,
    SourceAccessState,
    SourceReusePolicy,
    SourceSnapshot,
    SourceVisibility,
)
from roleward.engine.ports.store import (
    CapturedSourceCommitter,
    CapturedSourceRecord,
    CommittedSource,
    InvalidDocumentFailure,
    RecordStore,
    SourceCommitRequest,
)
from roleward.engine.runtime.errors import ValidationFailure
from roleward.engine.runtime.input_text import (
    CapturedSource,
    NormalisedText,
    PrivateInputText,
    verify_text_hash,
)

#: Registered operation name the capture commits under (Engine Spec section 4.2).
#:
#: It is the operation name `I1.17` will register; using it here already binds the run row and the
#: idempotency key to the name the facade will look up.
INGEST_SOURCE_OPERATION: Final[str] = "ingest_source"

#: Prefix of a captured-source identifier (D-04's instance grammar).
SOURCE_ID_PREFIX: Final[str] = "source:"

#: Version every freshly captured source snapshot records.
#:
#: A captured source has exactly one immutable version; a changed text is a new identifier, so this
#: is not a counter that later submissions increment.
CAPTURED_SOURCE_VERSION: Final[int] = 1

#: Extraction state a freshly captured text records.
#:
#: No specification enumerates this field's values (LKRES section 3 names it only), so this is the
#: honest state of a text that has been stored and not yet extracted, not an invented vocabulary
#: member; `E1` owns the closed set as a contract version event.
INITIAL_EXTRACTION_STATUS: Final[str] = "not_extracted"

#: Safe text a submission without usable descriptive metadata carries.
INVALID_METADATA_MESSAGE: Final[str] = (
    "The source submission needs a non-blank title, locator and applicability; the snapshot "
    "records them verbatim."
)


def utc_now() -> datetime:
    """Return the current instant from the process clock.

    Returns:
        The current timezone-aware UTC instant. It is injected into `SourceIngestionService` so a
        test can freeze the clock, and it is read before the commit transaction opens, never inside
        it.
    """
    return datetime.now(UTC)


def mint_source_id() -> SourceId:
    """Mint one captured-source identifier in D-04's instance grammar.

    Returns:
        `source:` followed by a lowercase UUIDv7, for example
        `source:0190f3a0-1111-7000-8000-000000000000`.
    """
    return f"{SOURCE_ID_PREFIX}{uuid.uuid7()}"


def mint_run_id() -> RunId:
    """Mint one operation-run identifier for the capture's commit receipt.

    Returns:
        `run:` followed by a lowercase UUIDv7. The facade mints its own run identifiers, so `I1.17`
        may inject that source instead; the default keeps this service usable on its own, exactly as
        the journey application service does.
    """
    return f"run:{uuid.uuid7()}"


def _invalid_metadata(field: str) -> ValidationFailure:
    """Build the D-06 refusal for one unusable submission field.

    Args:
        field: Contract field the refusal is about; `field` is a D-06 allowlisted detail key.

    Returns:
        The failure to raise at the call site, so each refusal reads as one statement.
    """
    return ValidationFailure(
        ErrorCode.INVALID_DOCUMENT, INVALID_METADATA_MESSAGE, details={"field": field}
    )


@dataclass(frozen=True, slots=True)
class SourceSubmission:
    """One accepted private text plus the descriptive metadata a snapshot records.

    The text is already typed: `private_input` is the normalised, hashed submission `I1.02`
    defined, so this record never re-decodes or re-normalises it. The remaining fields are the
    `SourceSnapshot` values no deterministic rule can derive — a display title, the locator the text
    came from and what it applies to — and they are validated here so a blank value is a typed
    refusal rather than a raw model error.

    Attributes:
        private_input: Accepted job or CV text, with its documented kind and stored form.
        title: Human-readable title shown on a citation (LKRES section 3).
        locator: Canonical URL or private file locator the text was read from; display and
            re-fetch provenance only, never resolved here.
        applicability: What the content applies to, for example a target role or technology version.
        publisher: Publisher or site name when known, otherwise `None`.
    """

    private_input: PrivateInputText
    title: str
    locator: str
    applicability: str
    publisher: str | None = None

    def __post_init__(self) -> None:
        """Refuse descriptive metadata a snapshot could not record.

        Raises:
            ValidationFailure: If the title, locator or applicability is blank, or the publisher is
                present but blank. The message names the rule and the field; it never repeats a
                submitted value.
        """
        for field, value in (
            ("title", self.title),
            ("locator", self.locator),
            ("applicability", self.applicability),
        ):
            if not value.strip():
                raise _invalid_metadata(field)
        if self.publisher is not None and not self.publisher.strip():
            raise _invalid_metadata("publisher")


@dataclass(frozen=True, slots=True, kw_only=True)
class ConfirmedSourceSubmission(SourceSubmission):
    """One accepted private text plus the server-derived lineage of its confirmed preview.

    The base `SourceSubmission` is the engine's paste shape and deliberately has no lineage field,
    so no caller-constructed paste carries one. The confirm path wraps the already-validated
    submission in this subtype, which lets the intake service pass the server-derived lineage
    through the one `ingest_source` boundary without widening the paste contract. Every inherited
    field keeps the metadata validation of `SourceSubmission.__post_init__`.

    Attributes:
        lineage: Server-derived lineage of the preview the learner confirmed.
    """

    lineage: CapturedPreviewLineage


@dataclass(frozen=True, slots=True)
class IngestedSource:
    """One captured source exactly as it was stored, read back through the owning scope.

    Attributes:
        run_id: Receipt run identifier of the attempt that committed the snapshot, or `None` for a
            read: reading writes no operation run.
        snapshot: The stored `SourceSnapshot` metadata, including the identifier, snapshot version
            and applicability.
        captured: The exact stored text bound to that identifier and version. Its `content_hash` is
            the hash of the stored UTF-8 bytes and its `text` is the text those offsets address.
        created_at: Commit time the stored row carries, timezone-aware.
        replayed: True when the result came from a stored receipt instead of a new write.
        lineage: Server-derived preview lineage stored with the snapshot, or `None` when the text
            was pasted and no preview was confirmed.
    """

    run_id: RunId | None
    snapshot: SourceSnapshot
    captured: CapturedSource
    created_at: datetime
    replayed: bool
    lineage: CapturedPreviewLineage | None = None

    @property
    def source_id(self) -> str:
        """Return the application-issued `source:<uuid7>` snapshot identifier."""
        return self.captured.source_id

    @property
    def version(self) -> int:
        """Return the immutable snapshot version, always `1` for a captured source."""
        return self.captured.version

    @property
    def text(self) -> str:
        """Return the exact stored text: LF line endings, untrimmed, as captured."""
        return self.captured.text.text

    @property
    def content_hash(self) -> str:
        """Return the SHA-256 of the exact stored UTF-8 bytes."""
        return self.captured.content_hash


class SourceIngestionService:
    """Capture and read immutable private source text over one scoped store and commit path.

    One instance holds no storage state of its own: the store and the committer are injected ports,
    so the same service runs against SQLite in the application and a fake in a test. It is safe to
    build per request while those collaborators share an engine.

    Attributes:
        _store: Scope-filtered record reads.
        _committer: The captured-source commit boundary and its receipt lookup.
        _new_source_id: Source of snapshot identifiers, called only for content no key has stored.
        _new_run_id: Source of operation-run identifiers, called once per commit attempt.
        _clock: Source of every timestamp the service writes, read before the transaction opens.
    """

    def __init__(
        self,
        *,
        store: RecordStore,
        committer: CapturedSourceCommitter,
        new_source_id: Callable[[], SourceId] = mint_source_id,
        new_run_id: Callable[[], RunId] = mint_run_id,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        """Bind the service to one store, one committer and its identifier and clock sources.

        Args:
            store: Scope-filtered record store the scoped read uses.
            committer: Captured-source commit boundary and receipt lookup.
            new_source_id: Source of `source:<uuid7>` identifiers; defaults to `mint_source_id`.
            new_run_id: Source of operation-run identifiers; defaults to `mint_run_id`.
            clock: Source of the current instant; defaults to `utc_now`.
        """
        self._store = store
        self._committer = committer
        self._new_source_id = new_source_id
        self._new_run_id = new_run_id
        self._clock = clock

    def ingest_source(
        self, scope: Scope, submission: SourceSubmission, idempotency_key: str
    ) -> IngestedSource:
        """Store one private text as an immutable, scoped source snapshot.

        Args:
            scope: Owner and optional journey the snapshot is scoped to, derived by the runtime from
                the authenticated principal. It is required and never read from the submission.
            submission: Accepted private text plus the snapshot's descriptive metadata, and the
                server-derived preview lineage when it is a `ConfirmedSourceSubmission`.
            idempotency_key: Caller-supplied replay key, unique per owner and operation.

        Returns:
            The committed snapshot: its identifier, immutable version, exact text and text hash, or
            the identical stored snapshot when this key and request already committed.
            `replayed` tells the caller which happened.

        Raises:
            ValidationFailure: If the submitted metadata is blank. The field travels in `details`;
                no submitted text appears in the message.
            ConflictFailure: `STALE_VERSION` if the identifier already has a version, or
                `IDEMPOTENCY_CONFLICT` if the key already committed a different text. Nothing is
                written.
            NotFoundFailure: If the scope names a journey this owner does not have, or the
                identifier belongs to another owner. Identical to what a read raises (D-06).
            InvalidDocumentFailure: If a stored receipt or document no longer decodes, or the
                stored text's hash no longer matches its snapshot.
            ValueError: If the injected clock returns a naive instant. That is a composition defect,
                not a domain outcome (D-06).
        """
        now = self._clock()
        if now.utcoffset() is None:
            raise ValueError("the ingestion clock must return a timezone-aware instant")
        # The confirm path carries the server-derived lineage on its own submission subtype, so
        # this one method stores pastes and confirmations through the same commit boundary.
        lineage = submission.lineage if isinstance(submission, ConfirmedSourceSubmission) else None
        stored = self._committer.stored_source_commit(
            scope, INGEST_SOURCE_OPERATION, idempotency_key
        )
        if stored is None:
            # No key has committed this request yet, so this is where an identifier is allocated:
            # a retry reuses the stored one instead of minting a second identity for the same text.
            source_id = self._new_source_id()
            fetched_at = now
        else:
            source_id = stored.snapshot.id
            fetched_at = stored.snapshot.fetched_at
        record = _captured_source_record(
            submission, source_id=source_id, fetched_at=fetched_at, lineage=lineage
        )
        committed = self._committer.commit_source(
            scope,
            SourceCommitRequest(
                operation=INGEST_SOURCE_OPERATION,
                idempotency_key=idempotency_key,
                record=record,
                run_id=self._new_run_id(),
                started_at=now,
                finished_at=now,
            ),
        )
        return _ingested(committed, submission.private_input.text, lineage=lineage)

    def read_source(
        self, scope: Scope, source_id: SourceId, version: int | None = None
    ) -> IngestedSource:
        """Read one captured snapshot inside the caller's scope.

        Args:
            scope: Owner and optional journey the caller is authorised for. The statement filters
                on it, so a foreign snapshot is not fetched at all.
            source_id: Snapshot identifier to read.
            version: Exact record version to read, or `None` for the current one. A captured source
                has exactly one version, so both read the same snapshot.

        Returns:
            The exact stored text with its hash, version, identifier and snapshot metadata.

        Raises:
            NotFoundFailure: If no such snapshot is visible in the scope; another owner's snapshot
                and an unknown identifier raise the identical failure.
            InvalidDocumentFailure: If the stored document is not a captured source, disagrees with
                its row identity, or its text no longer matches the recorded hash.
            ValidationFailure: If the stored text itself is no longer storable, for example it was
                edited to carry a carriage return.
        """
        record = self._store.read(scope, source_id, version)
        payload = record.payload
        if not isinstance(payload, CapturedSourceRecord):
            raise InvalidDocumentFailure(
                "the stored record is not a captured source document",
                record_id=record.record_id,
                field="payload",
            )
        if payload.snapshot.id != record.record_id or payload.snapshot.version != record.version:
            # The document and its row are two halves of one identity; either disagreeing means the
            # row was changed outside the store, so the text cannot be trusted as that snapshot's.
            raise InvalidDocumentFailure(
                "the stored source snapshot disagrees with its row identity",
                record_id=record.record_id,
                field="version",
            )
        restored = verify_text_hash(text=payload.text, content_hash=payload.snapshot.content_hash)
        captured = CapturedSource.bind(
            source_id=record.record_id,
            version=payload.snapshot.version,
            private_input=PrivateInputText(kind=payload.snapshot.kind, text=restored),
        )
        return IngestedSource(
            run_id=None,
            snapshot=payload.snapshot,
            captured=captured,
            created_at=record.created_at,
            replayed=False,
            lineage=payload.lineage,
        )


def _captured_source_record(
    submission: SourceSubmission,
    *,
    source_id: str,
    fetched_at: datetime,
    lineage: CapturedPreviewLineage | None,
) -> CapturedSourceRecord:
    """Build the immutable document one submission is stored as.

    Args:
        submission: Accepted private text and its descriptive metadata.
        source_id: Application-issued `source:<uuid7>` identifier; never derived from the text.
        fetched_at: Retrieval instant for the snapshot, from the caller's clock or from storage on a
            replay.
        lineage: Server-derived preview lineage to store beside the text, or `None` for a paste.

    Returns:
        The snapshot metadata with the exact normalised text beside it. The text hash is the one
        `NormalisedText` computed, and the version is the single captured version.

    Notes:
        Every value is prepared here, before the commit opens its write transaction. The snapshot is
        private and available by construction: a pasted job or CV text is author-supplied content
        the learner asked the product to store, and no rights or access decision can turn it into a
        metadata-only source.
    """
    return CapturedSourceRecord(
        snapshot=SourceSnapshot(
            id=source_id,
            version=CAPTURED_SOURCE_VERSION,
            kind=submission.private_input.kind,
            title=submission.title,
            publisher=submission.publisher,
            locator=submission.locator,
            access_state=SourceAccessState.AVAILABLE,
            reuse_policy=SourceReusePolicy.PERMITTED,
            extraction_status=INITIAL_EXTRACTION_STATUS,
            content_hash=submission.private_input.text.content_hash,
            fetched_at=fetched_at,
            applicability=submission.applicability,
            visibility=SourceVisibility.JOURNEY_PRIVATE,
        ),
        text=submission.private_input.text.text,
        lineage=lineage,
    )


def _ingested(
    committed: CommittedSource,
    text: NormalisedText,
    *,
    lineage: CapturedPreviewLineage | None,
) -> IngestedSource:
    """Bind one commit result to the accepted text it stored.

    Args:
        committed: Receipt values the commit path returned or replayed.
        text: Normalised text this attempt submitted; on a replay the commit path has proven it
            equal to the stored text by matching the request hash.
        lineage: Server-derived preview lineage this attempt submitted. The request hash covers the
            stored document, so a replay can only happen when this value equals the stored one.

    Returns:
        The ingested snapshot with the exact text and the receipt's run identifier.

    Raises:
        InvalidDocumentFailure: If the committed snapshot's hash does not describe the submitted
            text. The request hash proves they agree, so a disagreement means a stored row was
            changed outside the commit path.
    """
    if committed.snapshot.content_hash != text.content_hash:
        raise InvalidDocumentFailure(
            "the committed snapshot does not describe the submitted text",
            record_id=committed.snapshot.id,
            field="content_hash",
        )
    captured = CapturedSource.bind(
        source_id=committed.snapshot.id,
        version=committed.snapshot.version,
        private_input=PrivateInputText(kind=committed.snapshot.kind, text=text),
    )
    return IngestedSource(
        run_id=committed.run_id,
        snapshot=committed.snapshot,
        captured=captured,
        created_at=committed.created_at,
        replayed=committed.replayed,
        lineage=lineage,
    )
