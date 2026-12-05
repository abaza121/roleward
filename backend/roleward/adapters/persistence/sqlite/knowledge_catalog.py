"""SQLite implementation of the reviewed knowledge catalog: transactional seeding and key lookup.

The shared canonical vocabulary already has a schema (`canonical_entries` and `canonical_aliases`,
revision 0004) and a reviewed document with a strict loader
(`roleward.engine.runtime.knowledge_seed`). This adapter is the only code that moves one into the
other and the only code that reads it back for resolution; it adds no table, column or migration.

Alias keys, display text and the normalisation that separates them
-----------------------------------------------------------------
`canonical_aliases.alias` is a lookup *key*, not prose. Every row this module writes holds
`normalise_alias_key(display_text)` — the one rule the port states: NFKC, case folding, collapsed
whitespace — and the reviewed spelling a person typed is stored beside it in `note`, because a
reviewer reading the table must be able to see `ASP.NET Core DI` rather than `asp.net core di` and a
shortlist must be able to quote it.

The 0004 comment and `metadata.py` describe the column as "NFKC, ASCII lowercase"; this
adapter does not implement ASCII lowercase, because `.lower()` and `casefold()` disagree on `ß`,
`İ` and the Greek sigma, and a key has to be one string on every platform and every writing system.
The stricter, Unicode-correct rule wins, and the difference is reported for a documentation
correction rather than silently written into the reviewed data.

`note` also carries what the schema has no column for and a shortlist needs to explain itself:
whether the row is the entry's published label or one of its aliases, the display text, the reviewed
context, the sense, and the entry's domain. It is a compact JSON object with a fixed key set
(`claim`, `text`, `domain`, and `context`/`sense` for an alias), written through the repository's
one canonical encoder so two runs of the same seed produce the same bytes. It holds reviewed seed
text only: no CV, job advert, learner message or other private text ever reaches these rows.

`canonical_entries.provenance` likewise holds the seed's own citation block, its domain (slug and
label, since the table has no domain column) and the applicability the card asks a resolver not to
inflate: a resolved entry keeps the kind, the review status and the stated applicability, and gains
no level, coverage or maturity of its own.

The review-status columns carry the contract's `KnowledgeStatus` value (`pending_review` in seed
version 1). The 0004 migration and `metadata.py` describe the alias column with the illustrative
words `candidate`, `approved` and `rejected`; one closed vocabulary that the entity contract owns is
testable and keeps an entry and its claims in step, so the contract's value is what is stored and
that comment is a second documentation correction rather than a second vocabulary here.

Seeding is transactional and repeatable
---------------------------------------
`record_catalog` runs inside the repository's one `BEGIN IMMEDIATE` write transaction
(`store.write_transaction`) and writes every entry and every claim of one catalog version there, so
a failure leaves the catalog exactly as it was. A version whose rows are already stored with the
same content is a no-op (`CatalogWrite.UNCHANGED`): the same committed seed can be loaded on every
start-up and the tables still hold one version, not forty-three duplicate entries. Content equality
deliberately ignores `created_at` — the timestamp records when a row was first written, and a
second load at a later instant is still the same reviewed vocabulary, not a change.

A changed catalog arrives as a new version of the reviewed document, and the new version has its own
row set because `catalog_version` is part of both primary keys. Re-recording an *existing* version
with different content is refused (`CatalogSeedConflict`) instead of updating rows in place: the
reviewed set is what an earlier resolution was pinned to, and rewriting it would silently change the
meaning of a decision already made (ADR-004 D-04).

Reads are bounded and side-effect free
--------------------------------------
`claims_for_keys` reads one catalog version with one indexed `IN` query and never writes, opens no
write transaction and takes no lock beyond SQLite's shared read. It returns every claim on the keys
it was asked about, including two claims on one key from two entries — that is how `DI` stays a
deferred ambiguity instead of an arbitrary winner (IDD §3.5 step 3, T06). Malformed stored content
raises `InvalidDocumentFailure` naming the column, never the value: a reviewer has to repair the
catalog, and an error message is not the place to quote it.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final, cast

from sqlalchemy import Connection, Engine, RowMapping, func, insert, select
from sqlalchemy.exc import IntegrityError

from roleward.adapters.persistence.sqlite.metadata import CANONICAL_ALIASES, CANONICAL_ENTRIES
from roleward.adapters.persistence.sqlite.store import read_transaction, write_transaction
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.knowledge import KnowledgeStatus
from roleward.engine.ports.knowledge_catalog import (
    MAX_LOOKUP_KEYS,
    AliasClaimKind,
    CatalogClaim,
    CatalogClaims,
    CatalogSeedReceipt,
    CatalogWrite,
    normalise_alias_key,
)
from roleward.engine.ports.store import InvalidDocumentFailure, canonical_json_bytes
from roleward.engine.runtime.errors import ValidationFailure
from roleward.engine.runtime.knowledge_seed import (
    SeedCatalog,
    SeedEntry,
    Sense,
    load_committed_seed,
)

#: Safe text a re-recording of an already stored catalog version carries.
CATALOG_VERSION_CONFLICT_MESSAGE: Final[str] = (
    "The reviewed catalog version is already stored with different content; a changed catalog is a "
    "new version of the reviewed document, not an edit to a version already stored."
)

#: Safe text a refused row write carries; it names the identifier rule and never a row value.
CATALOG_WRITE_FAILURE_MESSAGE: Final[str] = (
    "The catalog rows could not be written inside one transaction, so nothing was stored; a "
    "reviewed catalog holds one row per canonical identifier and per surface claim."
)

#: Columns a claim read selects, labelled so the two joined tables cannot shadow each other.
#:
#: Written out rather than `SELECT *` so a metadata change cannot silently widen what is decoded.
_CLAIM_SELECT: Final = select(
    CANONICAL_ALIASES.c.alias.label("alias"),
    CANONICAL_ALIASES.c.canonical_id.label("canonical_id"),
    CANONICAL_ALIASES.c.catalog_version.label("catalog_version"),
    CANONICAL_ALIASES.c.status.label("alias_status"),
    CANONICAL_ALIASES.c.note.label("note"),
    CANONICAL_ENTRIES.c.kind.label("kind"),
    CANONICAL_ENTRIES.c.label.label("entry_label"),
    CANONICAL_ENTRIES.c.status.label("entry_status"),
).select_from(
    CANONICAL_ALIASES.join(
        CANONICAL_ENTRIES,
        (CANONICAL_ALIASES.c.canonical_id == CANONICAL_ENTRIES.c.canonical_id)
        & (CANONICAL_ALIASES.c.catalog_version == CANONICAL_ENTRIES.c.catalog_version),
    )
)


class CatalogSeedConflict(ValidationFailure):
    """The catalog version is already stored with different content; nothing was written.

    A reviewed version is immutable once stored (ADR-004 D-04), so a caller that changes the seed
    must publish a new version of the document. The failure is typed, carries no row value, and its
    detail names the column a reviewer has to look at rather than the data in it.
    """

    def __init__(self) -> None:
        """Build the fixed conflict failure."""
        super().__init__(
            ErrorCode.INVALID_DOCUMENT,
            CATALOG_VERSION_CONFLICT_MESSAGE,
            details={"field": "catalog_version"},
        )


class CatalogWriteFailure(ValidationFailure):
    """The catalog rows were refused by the schema, so the whole version was rolled back.

    The loader rejects a duplicate identifier or a conflicting claim before this adapter sees the
    catalog, so this is the defensive path for a hand-built `SeedCatalog` or a schema disagreement.
    Nothing of the attempted version remains: the insert runs in the caller's one write transaction,
    which the failure rolls back.
    """

    def __init__(self) -> None:
        """Build the fixed write failure."""
        super().__init__(
            ErrorCode.INVALID_DOCUMENT,
            CATALOG_WRITE_FAILURE_MESSAGE,
            details={"field": "canonical_id"},
        )


@dataclass(frozen=True, slots=True)
class _EntryIntent:
    """One `canonical_entries` row this adapter intends to store, before timestamps.

    Attributes:
        canonical_id: D-04 canonical identifier of the entry.
        kind: Canonical kind the identifier's prefix declares.
        label: Reviewed display label.
        definition: Reviewed definition, in the repository's own words.
        status: Review lifecycle the seed document publishes its entries under.
        provenance: Citation, domain and applicability of the entry, stored as JSON.
    """

    canonical_id: str
    kind: str
    label: str
    definition: str
    status: str
    provenance: Mapping[str, object]

    def fingerprint(self) -> tuple[str, ...]:
        """Return every stored content column, so a re-seed can be compared without writes.

        Returns:
            The row's canonical content, with the JSON column encoded by the repository's one
            canonical encoder. `created_at` is not part of it: it records when the row was first
            written, not what the reviewed vocabulary says.
        """
        return _entry_fingerprint(
            self.canonical_id, self.kind, self.label, self.definition, self.status, self.provenance
        )

    def params(self, catalog_version: int, created_at: str) -> dict[str, object]:
        """Render the row values one insert statement binds.

        Args:
            catalog_version: Reviewed catalog version the row belongs to.
            created_at: Timestamp text the caller's clock supplied.

        Returns:
            Column name to value, with `reviewed_at` left `None`: no reviewer is recorded for a
            document that is still `pending_review`, and inventing a date would be fake provenance.
        """
        return {
            "canonical_id": self.canonical_id,
            "catalog_version": catalog_version,
            "kind": self.kind,
            "label": self.label,
            "definition": self.definition,
            "status": self.status,
            "provenance": dict(self.provenance),
            "created_at": created_at,
            "reviewed_at": None,
        }


@dataclass(frozen=True, slots=True)
class _AliasIntent:
    """One `canonical_aliases` row this adapter intends to store, before timestamps.

    Attributes:
        alias: Normalised lookup key, as `normalise_alias_key` produces it.
        canonical_id: Entry that claims the surface form.
        status: Review lifecycle of that entry, copied so the claim states its own review state.
        note: JSON explanation: claim kind, display text, domain and, for an alias, context/sense.
    """

    alias: str
    canonical_id: str
    status: str
    note: Mapping[str, object]

    def fingerprint(self) -> tuple[str, ...]:
        """Return the row's content columns for a write-free re-seed comparison.

        Returns:
            The key, owner, status and canonical encoding of the claim's explanation.
        """
        return _alias_fingerprint(self.alias, self.canonical_id, self.status, self.note)

    def params(self, catalog_version: int, created_at: str) -> dict[str, object]:
        """Render the row values one insert statement binds.

        Args:
            catalog_version: Reviewed catalog version the claim belongs to.
            created_at: Timestamp text the caller's clock supplied.

        Returns:
            Column name to value for one alias claim row.
        """
        return {
            "alias": self.alias,
            "canonical_id": self.canonical_id,
            "catalog_version": catalog_version,
            "status": self.status,
            "note": _canonical_text(self.note),
            "created_at": created_at,
        }


@dataclass(frozen=True, slots=True)
class _CatalogPlan:
    """Every row one reviewed catalog version writes, ordered deterministically.

    Attributes:
        version: Reviewed catalog version the rows belong to.
        entries: Entry rows, ordered by canonical identifier.
        aliases: Claim rows, ordered by key and then canonical identifier.
    """

    version: int
    entries: tuple[_EntryIntent, ...]
    aliases: tuple[_AliasIntent, ...]

    def entry_fingerprints(self) -> frozenset[tuple[str, ...]]:
        """Return the content of every planned entry row.

        Returns:
            A set, because row order is irrelevant to whether a version is already stored.
        """
        return frozenset(intent.fingerprint() for intent in self.entries)

    def alias_fingerprints(self) -> frozenset[tuple[str, ...]]:
        """Return the content of every planned claim row.

        Returns:
            A set, because row order is irrelevant to whether a version is already stored.
        """
        return frozenset(intent.fingerprint() for intent in self.aliases)


@dataclass(frozen=True, slots=True)
class _StoredVersion:
    """What one catalog version currently holds, as content fingerprints.

    Attributes:
        entries: Content of every stored entry row of the version.
        aliases: Content of every stored claim row of the version.
    """

    entries: frozenset[tuple[str, ...]]
    aliases: frozenset[tuple[str, ...]]

    def is_empty(self) -> bool:
        """Report whether the version holds no row at all.

        Returns:
            True when neither table has a row for the version, so the version is free to write.
        """
        return not self.entries and not self.aliases


def _entry_fingerprint(
    canonical_id: object,
    kind: object,
    label: object,
    definition: object,
    status: object,
    provenance: object,
) -> tuple[str, ...]:
    """Fingerprint one entry row's content, from a planned intent or a stored row.

    Args:
        canonical_id: Canonical identifier, narrowed by this function.
        kind: Canonical kind.
        label: Display label.
        definition: Reviewed definition.
        status: Review lifecycle value.
        provenance: Provenance value, either the planned mapping or the decoded JSON column.

    Returns:
        The row's content as text fields and the canonical encoding of its provenance.

    Raises:
        InvalidDocumentFailure: If a field is not text, or the provenance is not a JSON object.
    """
    return (
        _stored_text(canonical_id, field="canonical_id"),
        _stored_text(kind, field="kind"),
        _stored_text(label, field="label"),
        _stored_text(definition, field="definition"),
        _stored_text(status, field="status"),
        _canonical_text(_stored_json_object(provenance, field="provenance")),
    )


def _alias_fingerprint(
    alias: object, canonical_id: object, status: object, note: object
) -> tuple[str, str, str, str]:
    """Fingerprint one claim row's content, from a planned intent or a stored row.

    Args:
        alias: Normalised lookup key.
        canonical_id: Entry that claims the surface form.
        status: Review lifecycle value the claim was written with.
        note: Claim explanation, either the planned mapping or the decoded JSON column.

    Returns:
        The row's content as text fields and the canonical encoding of its explanation.

    Raises:
        InvalidDocumentFailure: If a field is not text, or the note is not a JSON object.
    """
    return (
        _stored_text(alias, field="alias"),
        _stored_text(canonical_id, field="canonical_id"),
        _stored_text(status, field="status"),
        _canonical_text(_stored_json_object(note, field="note")),
    )


def _canonical_text(value: Mapping[str, object]) -> str:
    """Encode a JSON object as the canonical text the reviewed tables store.

    Args:
        value: JSON-shaped mapping, already narrowed by `_stored_json_object`.

    Returns:
        UTF-8 canonical JSON decoded to text: sorted keys, no insignificant whitespace and no
        non-ASCII escapes, so two runs of one seed produce identical bytes.
    """
    return canonical_json_bytes(dict(value)).decode("utf-8")


def _stored_text(value: object, *, field: str) -> str:
    """Narrow one stored or planned text column.

    Args:
        value: Candidate value read from a row or built by the planner.
        field: Column name reported when the value is unusable.

    Returns:
        The value, which is text and not empty.

    Raises:
        InvalidDocumentFailure: If the value is not text or is blank, naming the column and never
            quoting the value.
    """
    if not isinstance(value, str) or not value:
        raise InvalidDocumentFailure(f"stored catalog {field} is empty or not text", field=field)
    return value


def _stored_int(value: object, *, field: str) -> int:
    """Narrow one stored integer column.

    Args:
        value: Candidate value read from a row.
        field: Column name reported when the value is unusable.

    Returns:
        The value as an integer.

    Raises:
        InvalidDocumentFailure: If the value is not an integer, naming the column.
    """
    if isinstance(value, bool) or not isinstance(value, int):
        raise InvalidDocumentFailure(f"stored catalog {field} is not an integer", field=field)
    return value


def _stored_status(value: object, *, field: str) -> KnowledgeStatus:
    """Narrow one stored review lifecycle value to the contract's closed vocabulary.

    Args:
        value: Candidate value read from a row.
        field: Column name reported when the value is unusable.

    Returns:
        The matching `KnowledgeStatus` member.

    Raises:
        InvalidDocumentFailure: If the value is not text or names no member, naming the column.
    """
    text = _stored_text(value, field=field)
    try:
        return KnowledgeStatus(text)
    except ValueError as exc:
        raise InvalidDocumentFailure(
            f"stored catalog {field} names no review status", field=field
        ) from exc


def _stored_json_object(value: object, *, field: str) -> Mapping[str, object]:
    """Narrow one stored JSON value to an object mapping.

    Args:
        value: Column value, either the mapping the SQLAlchemy `JSON` type decodes or the canonical
            JSON text the `note` column stores.
        field: Column name reported when the value is unusable.

    Returns:
        The mapping, unchanged when the column was already decoded.

    Raises:
        InvalidDocumentFailure: If the value is neither a JSON object nor text that parses to one,
            naming the column. Guessing at a malformed value would hide a storage defect from the
            reviewer who has to repair it.
    """
    if isinstance(value, str):
        try:
            parsed: object = json.loads(value)
        except json.JSONDecodeError as exc:
            raise InvalidDocumentFailure(
                f"stored catalog {field} is not valid JSON", field=field
            ) from exc
        value = parsed
    if not isinstance(value, Mapping):
        raise InvalidDocumentFailure(f"stored catalog {field} is not a JSON object", field=field)
    # The declared mapping type gives the loop variables a type: a bare `Mapping` hit here is
    # `Mapping[Unknown, Unknown]`, which this module's strict check does not accept.
    return dict(cast("Mapping[str, object]", value))


def _claimed_kind(value: object) -> AliasClaimKind:
    """Narrow one claim kind read from a stored note.

    Args:
        value: Candidate value read from the decoded note.

    Returns:
        The matching `AliasClaimKind` member.

    Raises:
        InvalidDocumentFailure: If the value names no claim kind.
    """
    text = _stored_text(value, field="note.claim")
    try:
        return AliasClaimKind(text)
    except ValueError as exc:
        raise InvalidDocumentFailure(
            "stored catalog note.claim names no claim kind", field="note.claim"
        ) from exc


def _sense(value: object) -> Sense:
    """Narrow one sense value read from a stored note to the seed's closed vocabulary.

    Args:
        value: Candidate value read from the decoded note.

    Returns:
        The matching `Sense` member.

    Raises:
        InvalidDocumentFailure: If the value is not text or names no sense, naming the field and
            never quoting the value.
    """
    text = _stored_text(value, field="note.sense")
    try:
        return Sense(text)
    except ValueError as exc:
        raise InvalidDocumentFailure(
            "stored catalog note.sense names no sense", field="note.sense"
        ) from exc


def _utc_now() -> datetime:
    """Return the current instant with a timezone, the default catalog clock.

    Returns:
        A timezone-aware UTC datetime.
    """
    return datetime.now(UTC)


def _timestamp_text(moment: datetime) -> str:
    """Render one instant as the ISO-8601 UTC text the schema stores.

    Args:
        moment: Caller-supplied instant; it must carry a timezone.

    Returns:
        The instant in UTC, as ISO-8601 text.

    Raises:
        ValueError: If the clock returned a naive datetime, which no stored column could attribute
            to an instant. That is a composition defect, not a domain outcome.
    """
    if moment.tzinfo is None:
        raise ValueError("the catalog clock must return a timezone-aware instant")
    return moment.astimezone(UTC).isoformat()


def _plan(catalog: SeedCatalog) -> _CatalogPlan:
    """Turn one loaded seed catalog into the rows it writes, without touching the database.

    Args:
        catalog: Validated seed catalog from `roleward.engine.runtime.knowledge_seed`.

    Returns:
        Every entry and claim row of the catalog's version, ordered deterministically.

    Raises:
        InvalidDocumentFailure: If an entry names a domain the catalog header does not declare. The
            loader already enforces this, so a failure here means a hand-built catalog, and writing
            it would store an entry with no reviewed scope.
    """
    domain_labels = {domain.slug: domain.label for domain in catalog.domains}
    status = catalog.review_status.value
    entries: dict[str, _EntryIntent] = {}
    aliases: list[_AliasIntent] = []
    for entry in catalog.entries:
        domain_label = domain_labels.get(entry.domain)
        if domain_label is None:
            raise InvalidDocumentFailure(
                f"entry {entry.id} names a domain the catalog header does not declare",
                field="domain",
            )
        entries[entry.id] = _EntryIntent(
            canonical_id=entry.id,
            kind=entry.id.partition(":")[0],
            label=entry.label,
            definition=entry.definition,
            status=status,
            provenance=_provenance(entry.domain, domain_label, catalog, entry),
        )
        aliases.append(
            _AliasIntent(
                alias=normalise_alias_key(entry.label),
                canonical_id=entry.id,
                status=status,
                note={
                    "claim": AliasClaimKind.LABEL.value,
                    "text": entry.label,
                    "domain": entry.domain,
                },
            )
        )
        for alias_context in entry.alias_contexts:
            aliases.append(
                _AliasIntent(
                    alias=normalise_alias_key(alias_context.text),
                    canonical_id=entry.id,
                    status=status,
                    note={
                        "claim": AliasClaimKind.ALIAS.value,
                        "text": alias_context.text,
                        "context": alias_context.context,
                        "sense": alias_context.sense.value,
                        "domain": entry.domain,
                    },
                )
            )
    return _CatalogPlan(
        version=catalog.version,
        entries=tuple(sorted(entries.values(), key=lambda intent: intent.canonical_id)),
        aliases=tuple(sorted(aliases, key=lambda intent: (intent.alias, intent.canonical_id))),
    )


def _provenance(
    domain_slug: str, domain_label: str, catalog: SeedCatalog, entry: SeedEntry
) -> Mapping[str, object]:
    """Build the JSON provenance one reviewed entry stores.

    Args:
        domain_slug: Domain key the entry declares.
        domain_label: Human-readable label of that domain.
        catalog: Catalog the entry was loaded from, for the seed's document and version.
        entry: The validated seed entry whose citation, domain and applicability are stored.

    Returns:
        The seed document's own citation, the domain the table has no column for, and the
        applicability the entry was reviewed with. `retrieved_on` stays `None` when version 1
        recorded no fetch, which is honest provenance rather than a fabricated date (IDD §4.2).
    """
    provenance = entry.provenance
    citation: dict[str, object] = {
        "publisher": provenance.publisher,
        "reference": provenance.reference,
        "version": provenance.version,
        "licence": provenance.licence,
        "permission_basis": provenance.permission_basis.value,
        "retrieved_on": (
            None if provenance.retrieved_on is None else provenance.retrieved_on.isoformat()
        ),
    }
    return {
        "seed": {"document": catalog.document, "version": catalog.version},
        "domain": {"slug": domain_slug, "label": domain_label},
        "applicability": {
            "context": entry.applicability.context,
            "technology": entry.applicability.technology,
            "version_range": entry.applicability.version_range,
        },
        "citation": citation,
    }


def _stored_version(connection: Connection) -> int | None:
    """Read the highest stored catalog version.

    Args:
        connection: Open connection inside a read or write transaction.

    Returns:
        The highest `catalog_version`, or `None` when no entry is stored yet.
    """
    read = select(func.max(CANONICAL_ENTRIES.c.catalog_version))
    value: object = connection.execute(read).scalar_one_or_none()
    return None if value is None else _stored_int(value, field="catalog_version")


def _stored_version_rows(connection: Connection, catalog_version: int) -> _StoredVersion:
    """Read the content fingerprints of one stored catalog version.

    Args:
        connection: Open connection inside the write transaction.
        catalog_version: Version whose rows are compared before a write.

    Returns:
        The stored entry and claim fingerprints of that version; both empty when it is not stored.
    """
    entry_rows = (
        connection.execute(
            select(
                CANONICAL_ENTRIES.c.canonical_id,
                CANONICAL_ENTRIES.c.kind,
                CANONICAL_ENTRIES.c.label,
                CANONICAL_ENTRIES.c.definition,
                CANONICAL_ENTRIES.c.status,
                CANONICAL_ENTRIES.c.provenance,
            ).where(CANONICAL_ENTRIES.c.catalog_version == catalog_version)
        )
        .mappings()
        .all()
    )
    alias_rows = (
        connection.execute(
            select(
                CANONICAL_ALIASES.c.alias,
                CANONICAL_ALIASES.c.canonical_id,
                CANONICAL_ALIASES.c.status,
                CANONICAL_ALIASES.c.note,
            ).where(CANONICAL_ALIASES.c.catalog_version == catalog_version)
        )
        .mappings()
        .all()
    )
    return _StoredVersion(
        entries=frozenset(
            _entry_fingerprint(
                row["canonical_id"],
                row["kind"],
                row["label"],
                row["definition"],
                row["status"],
                row["provenance"],
            )
            for row in entry_rows
        ),
        aliases=frozenset(
            _alias_fingerprint(row["alias"], row["canonical_id"], row["status"], row["note"])
            for row in alias_rows
        ),
    )


def _claim(row: RowMapping) -> CatalogClaim:
    """Build one port claim from one joined alias/entry row.

    Args:
        row: Mapped row of `_CLAIM_SELECT`, with alias and entry columns labelled apart.

    Returns:
        The claim the resolver reads, with its explanation restored from the stored note.

    Raises:
        InvalidDocumentFailure: If the stored note is not an object, names no claim kind, carries no
            sense for an alias claim, or a column is not the text or integer it must be.
    """
    note = _stored_json_object(row["note"], field="note")
    claim = _claimed_kind(note.get("claim"))
    context: str | None
    sense: Sense | None
    if claim is AliasClaimKind.LABEL:
        context = None
        sense = None
    else:
        context = _stored_text(note.get("context"), field="note.context")
        sense = _sense(note.get("sense"))
    return CatalogClaim(
        key=_stored_text(row["alias"], field="alias"),
        text=_stored_text(note.get("text"), field="note.text"),
        canonical_id=_stored_text(row["canonical_id"], field="canonical_id"),
        kind=_stored_text(row["kind"], field="kind"),
        label=_stored_text(row["entry_label"], field="label"),
        domain=_stored_text(note.get("domain"), field="note.domain"),
        status=_stored_status(row["entry_status"], field="status"),
        claim=claim,
        context=context,
        sense=sense,
        catalog_version=_stored_int(row["catalog_version"], field="catalog_version"),
    )


class SqliteKnowledgeCatalog:
    """`KnowledgeCatalog` and `KnowledgeCatalogSeeder` over the 0004 canonical tables.

    One instance wraps one engine and holds no cached vocabulary, so it is safe to build per request
    while the engine and its pool are shared; `clock` is the only injectable collaborator and exists
    so a test can pin the timestamp a seed writes.

    Args:
        engine: Engine returned by `create_sqlite_engine`, already migrated to revision 0004.
        clock: Caller-supplied clock for the `created_at` column; defaults to the current UTC
            instant.
    """

    def __init__(self, engine: Engine, *, clock: Callable[[], datetime] | None = None) -> None:
        """Store the engine and the clock this adapter writes timestamps from.

        Args:
            engine: Engine returned by `create_sqlite_engine`.
            clock: Optional timezone-aware clock; it is called once per written version.
        """
        self._engine = engine
        self._clock = _utc_now if clock is None else clock

    def current_version(self) -> int | None:
        """Return the highest stored catalog version.

        Returns:
            The reviewed version a resolution reads, or `None` while the catalog is empty.
        """
        with read_transaction(self._engine) as connection:
            return _stored_version(connection)

    def claims_for_keys(self, keys: Sequence[str]) -> CatalogClaims:
        """Read every claim on the given keys of the current catalog version.

        Args:
            keys: Normalised lookup keys, at most `MAX_LOOKUP_KEYS` of them.

        Returns:
            The matching claims ordered by key and canonical identifier, with the version read. A
            key no entry claims contributes nothing; a key two entries claim contributes both.

        Raises:
            ValueError: If more than `MAX_LOOKUP_KEYS` keys are requested, which would turn one
                bounded lookup into an unbounded query.
            InvalidDocumentFailure: If a stored row is not the reviewed content this adapter wrote.
        """
        requested = tuple(dict.fromkeys(keys))
        if len(requested) > MAX_LOOKUP_KEYS:
            raise ValueError(
                f"a catalog lookup asks for at most {MAX_LOOKUP_KEYS} keys, not {len(requested)}"
            )
        with read_transaction(self._engine) as connection:
            version = _stored_version(connection)
            if version is None or not requested:
                return CatalogClaims(catalog_version=version, claims=())
            rows = (
                connection.execute(
                    _CLAIM_SELECT.where(
                        CANONICAL_ALIASES.c.catalog_version == version,
                        CANONICAL_ALIASES.c.alias.in_(requested),
                    ).order_by(
                        CANONICAL_ALIASES.c.alias,
                        CANONICAL_ALIASES.c.canonical_id,
                    )
                )
                .mappings()
                .all()
            )
        return CatalogClaims(catalog_version=version, claims=tuple(_claim(row) for row in rows))

    def record_catalog(self, catalog: SeedCatalog) -> CatalogSeedReceipt:
        """Write one reviewed catalog version, or prove it is already stored unchanged.

        Args:
            catalog: Loaded seed catalog whose `version` becomes the catalog version.

        Returns:
            The receipt of the write, or of the no-op when the same content is already stored.

        Raises:
            CatalogSeedConflict: If the version is already stored with different content. Nothing
                is written.
            CatalogWriteFailure: If the schema refuses a row. The transaction is rolled back, so the
                catalog is left exactly as it was.
            InvalidDocumentFailure: If the catalog names a domain its header does not declare, or a
                stored row of the version is not the content this adapter writes.
        """
        plan = _plan(catalog)
        with write_transaction(self._engine) as connection:
            stored = _stored_version_rows(connection, plan.version)
            if not stored.is_empty():
                if (
                    stored.entries == plan.entry_fingerprints()
                    and stored.aliases == plan.alias_fingerprints()
                ):
                    return CatalogSeedReceipt(
                        catalog_version=plan.version,
                        outcome=CatalogWrite.UNCHANGED,
                        entry_count=len(plan.entries),
                        alias_count=len(plan.aliases),
                    )
                raise CatalogSeedConflict()
            created_at = _timestamp_text(self._clock())
            self._write(connection, plan, created_at)
        return CatalogSeedReceipt(
            catalog_version=plan.version,
            outcome=CatalogWrite.WRITTEN,
            entry_count=len(plan.entries),
            alias_count=len(plan.aliases),
        )

    def seed_committed_catalog(self) -> CatalogSeedReceipt:
        """Load the committed seed document and record it.

        Returns:
            The receipt of the write or of the no-op, so a start-up path can log whether the
            vocabulary changed.

        Raises:
            KnowledgeSeedError: If the committed document is missing, unreadable or invalid.
            CatalogSeedConflict: If the stored version disagrees with the committed document.
            CatalogWriteFailure: If the schema refuses a row.
        """
        return self.record_catalog(load_committed_seed())

    def _write(self, connection: Connection, plan: _CatalogPlan, created_at: str) -> None:
        """Insert every row of one planned version inside the caller's transaction.

        Args:
            connection: Open connection inside the write transaction.
            plan: Rows to write.
            created_at: Timestamp text the caller's clock supplied.

        Raises:
            CatalogWriteFailure: If the schema refuses an insert. The caller's transaction is rolled
                back, so no partial version remains.
        """
        try:
            connection.execute(
                insert(CANONICAL_ENTRIES),
                [intent.params(plan.version, created_at) for intent in plan.entries],
            )
            connection.execute(
                insert(CANONICAL_ALIASES),
                [intent.params(plan.version, created_at) for intent in plan.aliases],
            )
        except IntegrityError as exc:
            raise CatalogWriteFailure() from exc
