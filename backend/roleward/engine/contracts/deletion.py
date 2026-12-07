"""Journey and account deletion request and receipt contracts (plan §7.1, §7.2; I4.07/I4.09).

The owner decision O-4 implements deletion and rights fully: a local journey **and account** delete
with derived-data cleanup and "a hashed receipt", while a deployed or provider-side purge stays a
recorded limitation. Plan §7.2 stores that receipt in `deletion_receipts` as an "owner-scoped hashed
receipt after a journey or account delete; no private payload".

The contract is deliberately narrow, because a receipt is the one record that survives the data it
describes:

* **No private payload is representable.** A receipt counts rows per store table and records the
  digest of its own contents. It has no field for a source excerpt, a response, a title, a locator
  a learner identifier, and `extra="forbid"` refuses one added by mistake, so a receipt can be kept
  and read after the journey it names is gone.
* **The hash is checkable.** `deletion_receipt_hash` is the one canonical digest over the target,
  counts and the deletion instant, and `build` is the only constructor that computes it. A tampered
  count no longer matches, which is what makes the receipt evidence rather than a claim.
* **A deletion is never accidental.** `DeletionRequest.confirmed` is `Literal[True]`: the API layer
  refuses an unconfirmed request before it becomes one of these, so no code path can construct an
  unconfirmed deletion and believe it was confirmed (I4.09 "the same confirmation and CSRF rules").

Deleting the rows themselves is I4.07/I4.09's transactional work; this module performs no I/O, opens
no connection and reads no clock. The instant a deletion happened is supplied by the caller, so the
digest of a receipt is reproducible in a test.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import AwareDatetime, Field, StringConstraints, model_validator

from .base import ContentHash, StrictModel, content_hash_of
from .envelope import RecordVersion
from .ids import JourneyId, SourceId

#: Rows one family of stored data lost, never negative (I4.07 "one transaction deleting records").
RowCount = Annotated[int, Field(ge=0, strict=True)]

#: One store table or registered record type whose rows a deletion removed.
#:
#: A documented string rather than a closed enum: the store owns its table names and the additive
#: `RecordType` members land with the migration (plan §7.2; X.04), so closing this vocabulary here
#: would make every later table a contract change.
TableName = Annotated[str, StringConstraints(min_length=1)]


class DeletionTarget(StrEnum):
    """What one deletion removes (plan §7.1; O-4 "journey and account deletion").

    Attributes:
        JOURNEY: One journey and its derived data; the shared catalogue and public sources stay
            untouched (Engine Spec §4.2 `delete_journey`).
        ACCOUNT: Every journey of one owner plus credentials and sessions (I4.09).
    """

    JOURNEY = "journey"  # Engine Spec §4.2 `delete_journey`.
    ACCOUNT = "account"  # I4.09 account deletion; O-4.


class DeletionRequest(StrictModel):
    """One confirmed request to delete a journey or an account (I4.07; I4.09).

    Engine Spec §4.2 gives `delete_journey` the "authorised owner/journey" and I4.07 adds the
    journey version, so a request is only accepted for the version the learner was looking at. An
    account deletion names no journey, and a journey deletion must name one: the model refuses the
    half-stated case instead of letting a store guess.

    Attributes:
        target: Whether this deletes one journey or the whole account.
        journey_id: `journey:<uuid7>` journey to delete, required for a journey deletion and absent
            for an account deletion.
        expected_version: Version the caller last saw, so a delete cannot remove a journey that
            changed after the learner decided (I4.07 "expected journey version").
        confirmed: Always true. The API refuses an unconfirmed request before it reaches this model,
            so an unconfirmed deletion is not representable (I4.09 confirmation rules).
    """

    target: DeletionTarget
    journey_id: JourneyId | None = None
    expected_version: RecordVersion
    confirmed: Literal[True]

    @model_validator(mode="after")
    def _target_names_exactly_what_it_deletes(self) -> Self:
        """Require a journey identifier exactly for a journey deletion.

        Returns:
            The validated request unchanged.

        Raises:
            ValueError: If a journey deletion names no journey, or an account deletion names one. A
                request that is ambiguous about its target cannot be executed safely.
        """
        if self.target is DeletionTarget.JOURNEY and self.journey_id is None:
            raise ValueError(
                "a journey deletion names the journey it deletes; Engine Spec §4.2 scopes "
                "`delete_journey` to one owner/journey, so the request cannot leave it unstated."
            )
        if self.target is DeletionTarget.ACCOUNT and self.journey_id is not None:
            raise ValueError(
                "an account deletion names no journey; it removes every journey of the owner "
                "(I4.09), so a journey identifier here would describe a different operation."
            )
        return self


class DeletionCount(StrictModel):
    """How many stored rows of one family a deletion removed.

    Attributes:
        table: Store table or registered record type the count is about.
        rows: Rows removed, never negative. Zero is legitimate: a journey that never had a
            projection removes none, and the receipt still states the family was considered.
    """

    table: TableName
    rows: RowCount


class DeleteSourceResult(StrictModel):
    """The content-free receipt one source deletion returns (plan §7.3; B5.04).

    A source deletion removes retrieval material, not what the learner proved. It deletes the
    stored source payload, its passages and their lexical index rows, and it leaves every evidence,
    attempt and evaluation row untouched. The passages a historical citation quoted are then gone,
    so the citation can no longer be resolved — this document states that honestly in
    `citations_available` instead of letting a reader discover it from a broken reference.

    It is a receipt and not a payload: it echoes the identifier the caller asked to remove and
    reports two row counts. It has no field for a title, a locator, an excerpt, a passage or a
    claim, and `extra="forbid"` refuses one added by mistake, so it can be kept and rendered after
    the source it describes is gone. It carries the instant the transaction committed so a reader
    can place the deletion in time without reading a log.

    Attributes:
        source_id: `source:<uuid7>` identifier the deletion removed, echoed so a caller confirms
            the target it asked for rather than trusting the request it just sent.
        removed_passages: Passage rows the transaction removed. The `passages_fts_*` trigger removes
            their index rows in the same transaction, so this count is also the retrieval material
            that is no longer reachable.
        removed_records: `records` row versions the transaction removed. A captured source has
            exactly one immutable version (D-04), so a stored source states `1`; the field is
            counted rather than assumed, so a row that was already gone states `0`.
        citations_available: Always `False`. A citation that quoted a removed passage cannot be
            resolved afterwards, and a receipt claiming otherwise would promise text this deletion
            made unreachable.
        deleted_at: Instant the deletion committed, supplied by the caller's clock.
    """

    source_id: SourceId
    removed_passages: RowCount
    removed_records: RowCount
    citations_available: Literal[False] = False
    deleted_at: AwareDatetime


def deletion_receipt_hash(
    *,
    target: DeletionTarget,
    journey_id: str | None,
    counts: Sequence[DeletionCount],
    deleted_at: datetime,
) -> str:
    """Return the canonical digest of one receipt's contents.

    The payload is built from the receipt's own fields in a fixed shape — sorted keys, no
    insignificant whitespace, the instant in ISO 8601 — so two producers of the same receipt compute
    the same digest on every platform. Nothing about the deleted content is hashed, only what was
    counted and when.

    Args:
        target: Whether the deletion removed a journey or an account.
        journey_id: The journey identifier, or `None` for an account deletion.
        counts: Row counts per table, in the order the receipt records them.
        deleted_at: Instant the deletion committed, from the caller's clock.

    Returns:
        The lowercase SHA-256 digest over the canonical JSON payload.
    """
    payload = {
        "counts": [{"rows": count.rows, "table": count.table} for count in counts],
        "deleted_at": deleted_at.isoformat(),
        "journey_id": journey_id,
        "target": target.value,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return content_hash_of(canonical)


class DeletionReceipt(StrictModel):
    """The hashed receipt one deletion leaves behind (plan §7.2; I4.07; I4.09).

    It states what was removed and when, and it verifies itself: `receipt_hash` is the digest of the
    receipt's own contents, so a later reader can prove the counts were not edited. It carries no
    private payload at all, which is why it can outlive the journey it describes (plan §7.2 "no
    private payload"; IDD §9 "Preserve only permitted audit metadata").

    Attributes:
        target: Whether the deletion removed a journey or an account.
        journey_id: The journey that was removed, or `None` for an account deletion.
        counts: One count per store family the deletion touched, at least one, each table once.
        deleted_at: Instant the deletion committed, supplied by the caller's clock.
        receipt_hash: Canonical digest of this receipt's target, journey, counts and instant.
    """

    target: DeletionTarget
    journey_id: JourneyId | None = None
    counts: tuple[DeletionCount, ...] = Field(min_length=1)
    deleted_at: AwareDatetime
    receipt_hash: ContentHash

    @classmethod
    def build(
        cls,
        *,
        target: DeletionTarget,
        journey_id: JourneyId | None,
        counts: Sequence[DeletionCount],
        deleted_at: datetime,
    ) -> DeletionReceipt:
        """Build a receipt and compute its own digest.

        Args:
            target: Whether the deletion removed a journey or an account.
            journey_id: The journey that was removed, or `None` for an account deletion.
            counts: One count per store family the deletion touched.
            deleted_at: Instant the deletion committed, from the caller's clock.

        Returns:
            The receipt carrying the digest of exactly these contents, so a caller never supplies a
            hash it computed differently.
        """
        return cls(
            target=target,
            journey_id=journey_id,
            counts=tuple(counts),
            deleted_at=deleted_at,
            receipt_hash=deletion_receipt_hash(
                target=target,
                journey_id=journey_id,
                counts=counts,
                deleted_at=deleted_at,
            ),
        )

    @model_validator(mode="after")
    def _receipt_is_consistent_and_verifiable(self) -> Self:
        """Require a coherent target, one count per table and a hash that describes this receipt.

        Returns:
            The validated receipt unchanged.

        Raises:
            ValueError: If the target and journey identifier disagree, if a table is counted twice,
                or if `receipt_hash` is not the digest of this receipt's contents. A receipt that
                does not verify is not evidence that a deletion ran.
        """
        if self.target is DeletionTarget.JOURNEY and self.journey_id is None:
            raise ValueError(
                "a journey deletion receipt names the journey it removed; Engine Spec §4.2 scopes "
                "`delete_journey` to one owner/journey."
            )
        if self.target is DeletionTarget.ACCOUNT and self.journey_id is not None:
            raise ValueError(
                "an account deletion receipt names no journey; it records the removal of every "
                "journey of the owner (I4.09)."
            )
        tables = [count.table for count in self.counts]
        if len(set(tables)) != len(tables):
            raise ValueError(
                "a deletion receipt counts each store family once; I4.07 deletes each family "
                "transaction, so counting one twice would misstate what was removed."
            )
        expected = deletion_receipt_hash(
            target=self.target,
            journey_id=self.journey_id,
            counts=self.counts,
            deleted_at=self.deleted_at,
        )
        if self.receipt_hash != expected:
            raise ValueError(
                "the receipt hash does not describe this receipt's counts; plan §7.2 stores a "
                "receipt, so an edited count must not verify."
            )
        return self
