"""Invariants of reviewed-catalog seeding and bounded alias resolution (I1-13).

The card has two halves and these tests are the gate for both.

**Seeding is transactional and repeatable.** The committed seed loads into the 0004 tables through
the catalog adapter: one catalog version, every reviewed entry and every surface claim, stored with
the normalised key beside the display text and the context, sense and domain a shortlist needs.
The same document loaded twice writes nothing the second and third time, a changed document
appends a new version while the earlier one stays readable, a re-recording of an existing version
is refused, and a row the schema refuses leaves no partial version behind. Seeding opens the
committed seed document and nothing from a reviewer-only tree, verified with an audit hook on
`open`.

**Resolution is exact, bounded and honest.** An unambiguous reviewed surface resolves to the
stable canonical identifier its claim already has; `DI` stays a shared surface that reports both
owners with their context and sense and defers; `DIP` is never read as `DI`, a longer reviewed
label is never reduced to a shorter one, and an in-word substring is never a match. An unknown
mention is `new` with no invented identifier and no shortlist. Resolution copies the entry's kind
and review status and has no field a level, coverage or maturity claim could occupy, which a
field-set assertion pins. It is deterministic and writes nothing: a SQL listener proves every
statement of a resolution is a read.

The tests are offline and synthetic: a migrated SQLite copy per test, the committed seed document,
and no network, provider call or credential (the suite's network guard stays active).
"""

from __future__ import annotations

import dataclasses
import json
import sys
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import MappingProxyType
from typing import Final, cast

import pytest
import sqlalchemy as sa
from sqlalchemy import Connection, Engine, RowMapping
from sqlalchemy import event as sa_event

from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.knowledge_catalog import (
    CatalogSeedConflict,
    CatalogWriteFailure,
    SqliteKnowledgeCatalog,
)
from roleward.adapters.persistence.sqlite.metadata import CANONICAL_ALIASES, CANONICAL_ENTRIES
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
from roleward.engine.runtime.entity_resolver import (
    MAX_SURFACE_CHARACTERS,
    MAX_SURFACE_TOKENS,
    EntityResolution,
    ResolutionCandidate,
    ResolutionOutcome,
    resolve_entity,
)
from roleward.engine.runtime.errors import ValidationFailure
from roleward.engine.runtime.knowledge_seed import (
    SEED_FILENAME,
    AliasContext,
    Applicability,
    PermissionBasis,
    Provenance,
    SeedCatalog,
    SeedEntry,
    Sense,
    load_committed_seed,
    normalise_surface,
)

#: Backend root, resolved from this file so no working directory is assumed.
BACKEND_ROOT: Final[Path] = Path(__file__).resolve().parents[2]

#: The committed seed document the adapter loads.
SEED_PATH: Final[Path] = BACKEND_ROOT / "roleward" / "engine" / SEED_FILENAME

#: Reviewed entries the committed seed holds, and the surface claims it declares.
#:
#: The claim count is one row per label plus one per reviewed alias; `DI` is two rows on one key,
#: which is the ambiguity the resolver has to report rather than merge.
ENTRY_COUNT: Final[int] = 43
CLAIM_COUNT: Final[int] = 129

#: Instant the adapter clock reports, so a seed's `created_at` column is reproducible.
FIXED_INSTANT: Final[datetime] = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)

#: Mode characters that would mean a write or an update rather than a read.
WRITE_MODE_FLAGS: Final[str] = "wax+"

#: Unambiguous reviewed surfaces and the identifier each must reuse.
UNIQUE_SURFACES: Final[tuple[tuple[str, str, str], ...]] = (
    ("constructor-based injection", "skill:constructor-injection", "skill"),
    ("framework DI", "skill:aspnet-core-dependency-injection", "skill"),
    ("DIP", "concept:dependency-inversion-principle", "concept"),
    ("dependency inversion", "concept:dependency-inversion-principle", "concept"),
    ("API idempotency", "skill:api-idempotency", "skill"),
    ("  CONSTRUCTOR-based   Injection  ", "skill:constructor-injection", "skill"),
)

#: The four DI-adjacent senses the seed keeps apart (IDD §3.5 example, T06).
DI_SENSE_SURFACES: Final[tuple[tuple[str, str, Sense], ...]] = (
    ("injecting dependencies", "skill:dependency-injection", Sense.TECHNIQUE),
    ("constructor-based injection", "skill:constructor-injection", Sense.TECHNIQUE),
    (
        "framework DI",
        "skill:aspnet-core-dependency-injection",
        Sense.FRAMEWORK_IMPLEMENTATION,
    ),
    ("DIP", "concept:dependency-inversion-principle", Sense.PRINCIPLE),
)

#: The four entries the DI senses must resolve to, by label.
DI_LABELS: Final[Mapping[str, str]] = MappingProxyType(
    {
        "dependency injection": "skill:dependency-injection",
        "constructor injection": "skill:constructor-injection",
        "ASP.NET Core dependency injection": "skill:aspnet-core-dependency-injection",
        "dependency inversion principle": "concept:dependency-inversion-principle",
    }
)

#: Normalisation probes whose expected keys only the Unicode-correct rule produces.
#:
#: Each pair is written with escapes so the source file stays ASCII. `ß` becomes `ss`, `İ` becomes
#: `i` plus a combining dot, the full-width form becomes its composed equivalent, and the Greek
#: capital sigma becomes the ordinary small sigma rather than a final form.
NORMALISATION_PROBES: Final[tuple[tuple[str, str], ...]] = (
    ("Stra\u00dfe", "strasse"),
    ("\u0130stanbul", "i\u0307stanbul"),
    ("\uff26\uff55\uff4c\uff4c\uff08\uff37\uff49\uff44\uff54\uff48\uff09", "full(width)"),
    ("\u039f\u0394\u039f\u03a3", "\u03bf\u03b4\u03bf\u03c3"),
    ("a\t\n b", "a b"),
    ("\u216b", "xii"),
    ("e\u0301", "\u00e9"),
    ("\ufb01le", "file"),
)

#: Fields a resolution may have. A level, coverage, maturity, probability or proficiency column
#: would have to be added here deliberately, which is the point of pinning the set.
RESOLUTION_FIELDS: Final[tuple[str, ...]] = (
    "surface_key",
    "outcome",
    "canonical_id",
    "kind",
    "status",
    "shortlist",
    "rationale",
    "catalog_version",
    "context",
)

#: Fields a shortlist candidate may have, for the same reason.
CANDIDATE_FIELDS: Final[tuple[str, ...]] = (
    "canonical_id",
    "kind",
    "label",
    "domain",
    "status",
    "claim",
    "text",
    "context",
    "sense",
    "context_supported",
)


class _StubCatalog:
    """A read-only `KnowledgeCatalog` double holding claims the 0004 tables cannot store yet.

    `canonical_aliases` is keyed by `(alias, canonical_id, catalog_version)`, so one entry can hold
    exactly one row per key and therefore one sense per key. The `split` rule is about a surface
    one entry claims in several senses, which only a future schema or seed can express; this double
    keeps the decision rule total and provable without pretending the current tables can hold it.

    Args:
        claims: Reviewed claims the double reports, all of one catalog version.
    """

    def __init__(self, claims: Sequence[CatalogClaim]) -> None:
        """Store the claims this double answers with.

        Args:
            claims: Claims to report for the keys a lookup asks about.
        """
        self._claims = tuple(claims)

    def current_version(self) -> int | None:
        """Report the one catalog version the double holds.

        Returns:
            1, or `None` when it holds no claim.
        """
        return None if not self._claims else 1

    def claims_for_keys(self, keys: Sequence[str]) -> CatalogClaims:
        """Return the held claims whose key a lookup asked about.

        Args:
            keys: Normalised lookup keys.

        Returns:
            The matching claims, in the order they were supplied.
        """
        requested = set(keys)
        version = self.current_version()
        return CatalogClaims(
            catalog_version=version,
            claims=tuple(claim for claim in self._claims if claim.key in requested),
        )


class _SeedOpenRecorder:
    """Record every file open CPython reports while recording is switched on.

    CPython raises an `open` audit event for every `io.open`, which is the call behind `open` and
    `Path.read_bytes`, so the recorder sees the seed read whatever route the path took. Recording is
    inert until `start()` and again after `stop()`, so the hook that cannot be uninstalled does not
    observe the rest of the suite.
    """

    def __init__(self) -> None:
        """Create an inert recorder with no recorded opens."""
        self.opens: list[tuple[str, str]] = []
        self._active = False
        self._installed = False

    def install(self) -> None:
        """Install this recorder as an audit hook, at most once per process."""
        if not self._installed:
            sys.addaudithook(self._observe)
            self._installed = True

    def start(self) -> None:
        """Begin recording opens, discarding anything recorded earlier."""
        self.opens.clear()
        self._active = True

    def stop(self) -> None:
        """Stop recording, leaving the collected opens for the test to inspect."""
        self._active = False

    def _observe(self, event: str, args: tuple[object, ...]) -> None:
        """Audit callback: remember one open with its path and mode.

        Args:
            event: Audit event name; only `open` is recorded.
            args: Event arguments, `(path, mode, flags)`. A path that is neither `str` nor `bytes`
                is ignored rather than coerced, because the hook must never raise into the audited
                call.
        """
        if not self._active or event != "open" or len(args) < 2:
            return
        candidate = args[0]
        if isinstance(candidate, bytes):
            candidate = candidate.decode("utf-8", "replace")
        if not isinstance(candidate, str):
            return
        mode = args[1]
        self.opens.append((candidate, mode if isinstance(mode, str) else ""))


#: The one recorder for the session: an audit hook cannot be uninstalled, so there is one.
RECORDER: Final[_SeedOpenRecorder] = _SeedOpenRecorder()


class _StatementRecorder:
    """Collect every SQL statement an engine executes while it is attached.

    It is attached with SQLAlchemy's `before_cursor_execute` event for the length of one test, which
    is how the purity check sees the statement text a resolution really sent rather than trusting
    the adapter's docstring.
    """

    def __init__(self) -> None:
        """Create a recorder with no statements."""
        self.statements: list[str] = []

    def __call__(
        self,
        connection: Connection,
        cursor: object,
        statement: str,
        parameters: object,
        context: object,
        executemany: bool,
    ) -> None:
        """Event callback: remember one statement.

        Args:
            connection: Connection the statement runs on; unused.
            cursor: DBAPI cursor; unused.
            statement: SQL text SQLAlchemy is about to execute.
            parameters: Bound parameters; deliberately never recorded, because a value could be
                private text.
            context: Execution context; unused.
            executemany: Whether the statement runs as a batch; unused.
        """
        self.statements.append(statement)


@pytest.fixture()
def engine(migrated_db_path: Path) -> Iterator[Engine]:
    """Yield one engine over this test's private copy of the migrated database.

    Args:
        migrated_db_path: Copy of the session's upgraded template, built by `tests/conftest.py`.

    Yields:
        The engine; it is disposed afterwards so the file and its WAL sidecar are released.
    """
    created = create_sqlite_engine(migrated_db_path)
    try:
        yield created
    finally:
        created.dispose()


@pytest.fixture()
def seeded(engine: Engine) -> SqliteKnowledgeCatalog:
    """Seed the committed catalog once and return the adapter over it.

    Args:
        engine: Migrated engine this test owns.

    Returns:
        The adapter, with catalog version 1 stored and a fixed clock.
    """
    catalog = SqliteKnowledgeCatalog(engine, clock=lambda: FIXED_INSTANT)
    catalog.seed_committed_catalog()
    return catalog


def _counts(engine: Engine) -> tuple[int, int]:
    """Count the stored entry rows and claim rows.

    Args:
        engine: Engine to read through.

    Returns:
        `(entries, claims)` across every catalog version.
    """
    with engine.connect() as connection:
        entries = connection.execute(
            sa.select(sa.func.count()).select_from(CANONICAL_ENTRIES)
        ).scalar_one()
        claims = connection.execute(
            sa.select(sa.func.count()).select_from(CANONICAL_ALIASES)
        ).scalar_one()
    return int(entries), int(claims)


def _versions(engine: Engine) -> tuple[int, ...]:
    """List the stored catalog versions in order.

    Args:
        engine: Engine to read through.

    Returns:
        The distinct `catalog_version` values, ascending.
    """
    with engine.connect() as connection:
        rows = connection.execute(
            sa.select(CANONICAL_ENTRIES.c.catalog_version)
            .distinct()
            .order_by(CANONICAL_ENTRIES.c.catalog_version)
        ).all()
    return tuple(int(row[0]) for row in rows)


def _created_at(engine: Engine) -> tuple[str, ...]:
    """List the distinct `created_at` values stored in the two catalog tables.

    Args:
        engine: Engine to read through.

    Returns:
        The distinct timestamps, so a second seed can be shown not to rewrite a row.
    """
    with engine.connect() as connection:
        rows = connection.execute(
            sa.select(CANONICAL_ENTRIES.c.created_at)
            .union(sa.select(CANONICAL_ALIASES.c.created_at))
            .order_by("created_at")
        ).all()
    return tuple(str(row[0]) for row in rows)


def _definitions(engine: Engine) -> dict[tuple[str, int], str]:
    """Read every stored entry's definition by identifier and catalog version.

    Args:
        engine: Engine to read through.

    Returns:
        Mapping from `(canonical_id, catalog_version)` to the stored definition.
    """
    with engine.connect() as connection:
        rows = connection.execute(
            sa.select(
                CANONICAL_ENTRIES.c.canonical_id,
                CANONICAL_ENTRIES.c.catalog_version,
                CANONICAL_ENTRIES.c.definition,
            )
        ).all()
    return {(row[0], int(row[1])): str(row[2]) for row in rows}


def _entry(engine: Engine, canonical_id: str, catalog_version: int) -> RowMapping:
    """Read one stored entry row.

    Args:
        engine: Engine to read through.
        canonical_id: Identifier of the entry.
        catalog_version: Catalog version the row must belong to.

    Returns:
        The row, mapped by column name.
    """
    with engine.connect() as connection:
        return (
            connection.execute(
                sa.select(
                    CANONICAL_ENTRIES.c.canonical_id,
                    CANONICAL_ENTRIES.c.kind,
                    CANONICAL_ENTRIES.c.label,
                    CANONICAL_ENTRIES.c.definition,
                    CANONICAL_ENTRIES.c.status,
                    CANONICAL_ENTRIES.c.provenance,
                    CANONICAL_ENTRIES.c.created_at,
                    CANONICAL_ENTRIES.c.reviewed_at,
                ).where(
                    CANONICAL_ENTRIES.c.canonical_id == canonical_id,
                    CANONICAL_ENTRIES.c.catalog_version == catalog_version,
                )
            )
            .mappings()
            .one()
        )


def _claims(engine: Engine, key: str, catalog_version: int = 1) -> Sequence[RowMapping]:
    """Read every stored claim on one normalised key.

    Args:
        engine: Engine to read through.
        key: Normalised lookup key.
        catalog_version: Catalog version to read; defaults to the first reviewed version.

    Returns:
        The matching rows, ordered by canonical identifier.
    """
    with engine.connect() as connection:
        return (
            connection.execute(
                sa.select(
                    CANONICAL_ALIASES.c.alias,
                    CANONICAL_ALIASES.c.canonical_id,
                    CANONICAL_ALIASES.c.status,
                    CANONICAL_ALIASES.c.note,
                )
                .where(
                    CANONICAL_ALIASES.c.alias == key,
                    CANONICAL_ALIASES.c.catalog_version == catalog_version,
                )
                .order_by(CANONICAL_ALIASES.c.canonical_id)
            )
            .mappings()
            .all()
        )


def _note(row: RowMapping) -> Mapping[str, object]:
    """Decode one stored claim note.

    Args:
        row: Claim row from `_claims`.

    Returns:
        The stored JSON object as a plain mapping.
    """
    parsed: object = json.loads(str(row["note"]))
    assert isinstance(parsed, dict)
    # The cast gives the loop variables a type: a bare `dict` hit here is `dict[Unknown, Unknown]`.
    checked = cast("Mapping[str, object]", parsed)
    return dict(checked)


def _versioned(seed: SeedCatalog, version: int, *, entry_id: str, definition: str) -> SeedCatalog:
    """Build a changed catalog version from the committed one, in memory.

    Args:
        seed: Catalog loaded from the committed document.
        version: Version the changed catalog declares.
        entry_id: Entry whose definition changes.
        definition: Replacement definition text.

    Returns:
        A catalog with one changed definition and its identifier index rebuilt. The derived alias
        index is unchanged because labels and aliases are unchanged, and the adapter never reads it.
    """
    entries = tuple(
        entry.model_copy(update={"definition": definition}) if entry.id == entry_id else entry
        for entry in seed.entries
    )
    return replace(
        seed,
        version=version,
        entries=entries,
        by_id=MappingProxyType({entry.id: entry for entry in entries}),
    )


def _unicode_probe_entry() -> SeedEntry:
    """Build one synthetic entry whose alias needs the Unicode-correct key rule.

    Returns:
        A `skill:` entry with the alias `Straße`, whose key is `strasse` under case folding and
        `straße` under a plain lowercase. Nothing here is real learner data.
    """
    return SeedEntry(
        id="skill:unicode-alias-probe",
        label="Unicode alias probe",
        definition=(
            "A synthetic entry that proves the catalog keeps one lookup key for a surface form "
            "whatever case or compatibility form a mention uses."
        ),
        domain="backend-engineering",
        applicability=Applicability(context="a synthetic resolver probe"),
        alias_contexts=(
            AliasContext(
                text="Stra\u00dfe",
                context="a synthetic probe of the alias key rule",
                sense=Sense.TECHNIQUE,
            ),
        ),
        provenance=Provenance(
            publisher="Roleward test fixtures",
            reference="I1-13 resolver invariant",
            version="1",
            licence="Authored in this repository for the test suite",
            permission_basis=PermissionBasis.SPECIFICATION_REFERENCE,
        ),
    )


def _single_entry_catalog(seed: SeedCatalog, entry: SeedEntry, *, version: int) -> SeedCatalog:
    """Build a one-entry catalog version for a targeted seeding probe.

    Args:
        seed: Catalog loaded from the committed document, used for the header values.
        entry: The one entry the version holds.
        version: Version the probe catalog declares.

    Returns:
        A catalog with the header's domains, the probe entry and a consistent surface index. It is a
        synthetic probe, so no reviewer-only data is involved.
    """
    keys: dict[str, tuple[str, ...]] = {normalise_alias_key(entry.label): (entry.id,)}
    for alias_context in entry.alias_contexts:
        keys[normalise_alias_key(alias_context.text)] = (entry.id,)
    return SeedCatalog(
        document=seed.document,
        version=version,
        comment=seed.comment,
        change_note="Synthetic single-entry probe for the I1-13 invariants.",
        review_status=seed.review_status,
        domains=seed.domains,
        entries=(entry,),
        alias_index=MappingProxyType(keys),
        ambiguous_surfaces=(),
        by_id=MappingProxyType({entry.id: entry}),
    )


def test_the_adapter_stores_every_reviewed_entry_and_surface_claim(
    engine: Engine, seeded: SqliteKnowledgeCatalog
) -> None:
    """One seeding call writes one version holding every reviewed entry and claim."""
    assert seeded.current_version() == 1
    assert _counts(engine) == (ENTRY_COUNT, CLAIM_COUNT)
    assert _versions(engine) == (1,)
    with engine.connect() as connection:
        rows = connection.execute(
            sa.select(CANONICAL_ENTRIES.c.kind, CANONICAL_ENTRIES.c.status)
        ).all()
    assert {str(row[0]) for row in rows} == {"skill", "concept"}
    assert {str(row[1]) for row in rows} == {KnowledgeStatus.PENDING_REVIEW.value}


def test_seeding_the_same_document_twice_keeps_one_catalog_version(engine: Engine) -> None:
    """A repeated seed is a no-op, even from a second adapter with a later clock."""
    first = SqliteKnowledgeCatalog(engine, clock=lambda: FIXED_INSTANT).seed_committed_catalog()
    counts_after_first = _counts(engine)
    stamps_after_first = _created_at(engine)
    again = SqliteKnowledgeCatalog(engine, clock=lambda: FIXED_INSTANT).seed_committed_catalog()
    later = SqliteKnowledgeCatalog(
        engine, clock=lambda: FIXED_INSTANT.replace(year=2027)
    ).seed_committed_catalog()
    assert first == CatalogSeedReceipt(
        catalog_version=1,
        outcome=CatalogWrite.WRITTEN,
        entry_count=ENTRY_COUNT,
        alias_count=CLAIM_COUNT,
    )
    assert again.outcome is CatalogWrite.UNCHANGED
    assert later.outcome is CatalogWrite.UNCHANGED
    assert again.catalog_version == 1
    assert _counts(engine) == counts_after_first
    assert _created_at(engine) == stamps_after_first
    assert _versions(engine) == (1,)


def test_a_changed_seed_appends_a_reviewed_version_instead_of_rewriting(
    engine: Engine, seeded: SqliteKnowledgeCatalog
) -> None:
    """A changed catalog arrives as a new version and leaves the earlier one readable."""
    committed = load_committed_seed()
    original = _definitions(engine)[("skill:api-idempotency", 1)]
    changed = "Writing a request handler so a repeated request changes stored state once."
    receipt = SqliteKnowledgeCatalog(engine, clock=lambda: FIXED_INSTANT).record_catalog(
        _versioned(committed, 2, entry_id="skill:api-idempotency", definition=changed)
    )
    assert receipt.outcome is CatalogWrite.WRITTEN
    assert receipt.catalog_version == 2
    assert _versions(engine) == (1, 2)
    definitions = _definitions(engine)
    assert definitions[("skill:api-idempotency", 1)] == original
    assert definitions[("skill:api-idempotency", 2)] == changed
    assert (
        definitions[("skill:concurrency-fundamentals", 2)]
        == definitions[("skill:concurrency-fundamentals", 1)]
    )
    assert _counts(engine) == (ENTRY_COUNT * 2, CLAIM_COUNT * 2)
    assert seeded.current_version() == 2


def test_rewriting_a_stored_version_is_refused_and_changes_nothing(
    engine: Engine, seeded: SqliteKnowledgeCatalog
) -> None:
    """Re-recording a stored version with different content is a typed refusal, not an update."""
    committed = load_committed_seed()
    original = _definitions(engine)[("skill:api-idempotency", 1)]
    rewritten = _versioned(
        committed, 1, entry_id="skill:api-idempotency", definition="A rewritten reviewed entry."
    )
    with pytest.raises(CatalogSeedConflict) as raised:
        SqliteKnowledgeCatalog(engine).record_catalog(rewritten)
    assert isinstance(raised.value, ValidationFailure)
    assert raised.value.code is ErrorCode.INVALID_DOCUMENT
    assert raised.value.details["field"] == "catalog_version"
    assert _counts(engine) == (ENTRY_COUNT, CLAIM_COUNT)
    assert _definitions(engine)[("skill:api-idempotency", 1)] == original


def test_a_refused_seed_rolls_back_the_whole_version(engine: Engine) -> None:
    """A row the schema refuses leaves no entry and no claim of that version behind."""
    committed = load_committed_seed()
    duplicated = replace(committed, version=2, entries=(committed.entries[0], committed.entries[0]))
    with pytest.raises(CatalogWriteFailure) as raised:
        SqliteKnowledgeCatalog(engine, clock=lambda: FIXED_INSTANT).record_catalog(duplicated)
    assert raised.value.code is ErrorCode.INVALID_DOCUMENT
    assert _counts(engine) == (0, 0)
    assert _versions(engine) == ()


def test_seeding_opens_the_committed_seed_and_no_reviewer_tree(engine: Engine) -> None:
    """Seeding reads exactly the committed document, in read mode, and no annotation path."""
    before = (SEED_PATH.read_bytes(), SEED_PATH.stat().st_mtime_ns)
    RECORDER.install()
    RECORDER.start()
    try:
        receipt = SqliteKnowledgeCatalog(
            engine, clock=lambda: FIXED_INSTANT
        ).seed_committed_catalog()
    finally:
        RECORDER.stop()
    assert receipt.outcome is CatalogWrite.WRITTEN
    opened = RECORDER.opens
    # The positive control: the adapter really did read the committed document.
    assert [path for path, _ in opened if path.endswith(SEED_FILENAME)]
    assert not [
        opened_open for opened_open in opened if any(f in opened_open[1] for f in WRITE_MODE_FLAGS)
    ]
    for marker in ("evaluations", "annotation", "heldout"):
        assert not [path for path, _ in opened if marker in path.casefold()]
    assert (SEED_PATH.read_bytes(), SEED_PATH.stat().st_mtime_ns) == before


def test_a_stored_claim_keeps_its_key_its_display_text_and_its_explanation(
    engine: Engine, seeded: SqliteKnowledgeCatalog
) -> None:
    """One shared key holds two explained claims, and a label claim says it is a label."""
    assert seeded.current_version() == 1
    rows = _claims(engine, "di")
    assert [str(row["canonical_id"]) for row in rows] == [
        "skill:aspnet-core-dependency-injection",
        "skill:dependency-injection",
    ]
    notes = [_note(row) for row in rows]
    assert [note["claim"] for note in notes] == [AliasClaimKind.ALIAS.value] * 2
    assert [note["text"] for note in notes] == ["DI", "DI"]
    assert {str(note["sense"]) for note in notes} == {
        Sense.FRAMEWORK_IMPLEMENTATION.value,
        Sense.TECHNIQUE.value,
    }
    assert {str(note["domain"]) for note in notes} == {"backend-engineering"}
    assert all(str(note["context"]).strip() for note in notes)
    assert {str(note["claim"]) for note in notes}.isdisjoint({"label"})
    for row, note in zip(rows, notes, strict=True):
        assert str(row["alias"]) == normalise_alias_key(str(note["text"]))
        assert str(row["alias"]) != str(note["text"])
        assert str(row["status"]) == KnowledgeStatus.PENDING_REVIEW.value

    label = _claims(engine, normalise_alias_key("Dependency injection"))
    assert len(label) == 1
    assert _note(label[0]) == {
        "claim": AliasClaimKind.LABEL.value,
        "domain": "backend-engineering",
        "text": "Dependency injection",
    }


def test_a_stored_entry_keeps_its_domain_and_citation(
    engine: Engine, seeded: SqliteKnowledgeCatalog
) -> None:
    """An entry stores its reviewed domain, applicability and citation, and no fake date."""
    assert seeded.current_version() == 1
    row = _entry(engine, "skill:api-idempotency", 1)
    provenance = row["provenance"]
    assert isinstance(provenance, dict)
    assert provenance["domain"] == {"slug": "backend-engineering", "label": "Backend engineering"}
    assert provenance["seed"] == {"document": "roleward.knowledge-seed", "version": 1}
    assert provenance["citation"]["publisher"] == "IETF"
    assert provenance["citation"]["retrieved_on"] is None
    assert provenance["applicability"]["context"]
    assert row["reviewed_at"] is None
    assert row["kind"] == "skill"


@pytest.mark.parametrize(("surface", "canonical_id", "kind"), UNIQUE_SURFACES)
def test_an_unambiguous_reviewed_surface_resolves_to_its_stable_identifier(
    surface: str, canonical_id: str, kind: str, seeded: SqliteKnowledgeCatalog
) -> None:
    """One reviewed claim on the surface is reused as the identifier it already has."""
    resolution = resolve_entity(seeded, surface=surface)
    assert resolution.outcome is ResolutionOutcome.REUSE
    assert resolution.canonical_id == canonical_id
    assert resolution.kind == kind
    assert resolution.status is KnowledgeStatus.PENDING_REVIEW
    assert resolution.deferred is False
    assert resolution.catalog_version == 1
    assert resolution.shortlist
    assert all(candidate.canonical_id == canonical_id for candidate in resolution.shortlist)
    assert canonical_id in resolution.rationale


def test_the_four_di_senses_resolve_to_four_distinct_entries(
    seeded: SqliteKnowledgeCatalog,
) -> None:
    """Dependency injection, constructor injection, framework DI and DIP stay distinct."""
    labelled = {surface: resolve_entity(seeded, surface=surface) for surface in DI_LABELS}
    assert {resolution.canonical_id for resolution in labelled.values()} == set(DI_LABELS.values())
    for surface, expected_id in DI_LABELS.items():
        resolution = labelled[surface]
        assert resolution.outcome is ResolutionOutcome.REUSE
        assert resolution.canonical_id == expected_id
        assert resolution.deferred is False
    for surface, expected_id, sense in DI_SENSE_SURFACES:
        resolution = resolve_entity(seeded, surface=surface)
        assert resolution.outcome is ResolutionOutcome.REUSE
        assert resolution.canonical_id == expected_id
        assert {candidate.sense for candidate in resolution.shortlist} == {sense}


def test_a_shared_surface_reports_every_owner_and_defers(
    seeded: SqliteKnowledgeCatalog,
) -> None:
    """Bare `DI` is ambiguous: both owners, their context and sense, and no chosen identifier."""
    resolution = resolve_entity(seeded, surface="DI")
    assert resolution.outcome is ResolutionOutcome.AMBIGUOUS
    assert resolution.canonical_id is None
    assert resolution.kind is None
    assert resolution.status is None
    assert resolution.deferred is True
    assert resolution.surface_key == "di"
    assert [candidate.canonical_id for candidate in resolution.shortlist] == [
        "skill:aspnet-core-dependency-injection",
        "skill:dependency-injection",
    ]
    assert {candidate.sense for candidate in resolution.shortlist} == {
        Sense.FRAMEWORK_IMPLEMENTATION,
        Sense.TECHNIQUE,
    }
    assert {candidate.claim for candidate in resolution.shortlist} == {AliasClaimKind.ALIAS}
    assert all(candidate.context for candidate in resolution.shortlist)
    assert {candidate.domain for candidate in resolution.shortlist} == {"backend-engineering"}
    assert {candidate.status for candidate in resolution.shortlist} == {
        KnowledgeStatus.PENDING_REVIEW
    }
    assert "'di'" in resolution.rationale
    assert "2 canonical entries" in resolution.rationale
    for candidate in resolution.shortlist:
        assert candidate.canonical_id in resolution.rationale


def test_context_is_carried_but_never_breaks_a_tie(seeded: SqliteKnowledgeCatalog) -> None:
    """A context that supports one claim is recorded, and the shared surface still defers."""
    context = (
        "The review asked about the ASP.NET Core service configuration where the framework "
        "container is meant and the registration lives in Program.cs."
    )
    resolution = resolve_entity(seeded, surface="DI", context=context)
    assert resolution.outcome is ResolutionOutcome.AMBIGUOUS
    assert resolution.canonical_id is None
    assert resolution.context == context
    supported = {
        candidate.canonical_id: candidate.context_supported for candidate in resolution.shortlist
    }
    assert supported == {
        "skill:aspnet-core-dependency-injection": True,
        "skill:dependency-injection": False,
    }


def test_a_longer_reviewed_surface_is_never_reduced_to_a_shorter_one(
    seeded: SqliteKnowledgeCatalog,
) -> None:
    """The framework label and `DIP` match their own keys, not the shorter key inside them."""
    framework = resolve_entity(seeded, surface="ASP.NET Core dependency injection")
    assert framework.outcome is ResolutionOutcome.REUSE
    assert framework.canonical_id == "skill:aspnet-core-dependency-injection"
    assert framework.surface_key == "asp.net core dependency injection"

    nested = resolve_entity(seeded, surface="Choosing ASP.NET Core dependency injection")
    assert nested.outcome is ResolutionOutcome.REUSE
    assert nested.canonical_id == "skill:aspnet-core-dependency-injection"
    assert nested.surface_key == "asp.net core dependency injection"

    dip = resolve_entity(seeded, surface="DIP")
    assert dip.outcome is ResolutionOutcome.REUSE
    assert dip.canonical_id == "concept:dependency-inversion-principle"
    assert dip.kind == "concept"


@pytest.mark.parametrize(
    "surface",
    ["idempoten", "dipping", "constructor-based", "constructors", "api-idempotenc"],
)
def test_an_in_word_substring_is_never_a_match(
    surface: str, seeded: SqliteKnowledgeCatalog
) -> None:
    """A mention that only contains a reviewed key inside a token is unknown, not a match."""
    resolution = resolve_entity(seeded, surface=surface)
    assert resolution.outcome is ResolutionOutcome.NEW
    assert resolution.canonical_id is None
    assert resolution.shortlist == ()


def test_two_reviewed_surfaces_in_one_mention_stay_ambiguous(
    seeded: SqliteKnowledgeCatalog,
) -> None:
    """Two same-length keys with different owners are a conflict to defer, not a pick."""
    resolution = resolve_entity(seeded, surface="rollback broadphase")
    assert resolution.outcome is ResolutionOutcome.AMBIGUOUS
    assert resolution.canonical_id is None
    assert resolution.deferred is True
    assert resolution.surface_key == "rollback broadphase"
    assert {candidate.canonical_id for candidate in resolution.shortlist} == {
        "skill:client-side-prediction",
        "skill:broad-phase-collision-detection",
    }
    assert "2 reviewed surfaces" in resolution.rationale
    assert "'rollback'" in resolution.rationale
    assert "'broadphase'" in resolution.rationale
    assert "2 canonical entries" in resolution.rationale


def test_competing_senses_of_one_entry_are_split_not_merged() -> None:
    """One entry claiming one surface in two senses is a split, and no sense is chosen."""
    base = CatalogClaim(
        key="competing probe",
        text="competing probe",
        canonical_id="skill:competing-sense-probe",
        kind="skill",
        label="Competing sense probe",
        domain="backend-engineering",
        status=KnowledgeStatus.PENDING_REVIEW,
        claim=AliasClaimKind.ALIAS,
        context="review of the probe as a working technique",
        sense=Sense.TECHNIQUE,
        catalog_version=1,
    )
    other = replace(
        base,
        context="review of the probe as an observed working habit",
        sense=Sense.PRACTICE,
    )
    resolution = resolve_entity(_StubCatalog((base, other)), surface="competing probe")
    assert resolution.outcome is ResolutionOutcome.SPLIT
    assert resolution.canonical_id is None
    assert resolution.kind is None
    assert resolution.status is None
    assert resolution.deferred is True
    assert {candidate.canonical_id for candidate in resolution.shortlist} == {
        "skill:competing-sense-probe"
    }
    assert {candidate.sense for candidate in resolution.shortlist} == {
        Sense.TECHNIQUE,
        Sense.PRACTICE,
    }
    assert "2 different senses" in resolution.rationale


def test_an_unknown_mention_is_new_and_invents_no_identifier(
    seeded: SqliteKnowledgeCatalog,
) -> None:
    """Nothing claims the mention, so the outcome is `new` and carries no identifier."""
    resolution = resolve_entity(seeded, surface="Kubernetes operator reconciliation")
    assert resolution.outcome is ResolutionOutcome.NEW
    assert resolution.canonical_id is None
    assert resolution.kind is None
    assert resolution.status is None
    assert resolution.shortlist == ()
    assert resolution.deferred is True
    assert resolution.catalog_version == 1
    assert resolution.surface_key == "kubernetes operator reconciliation"
    assert "'kubernetes operator reconciliation'" in resolution.rationale


def test_an_empty_catalog_resolves_everything_as_new(engine: Engine) -> None:
    """Before any seed there is no version to read and no claim to reuse."""
    resolution = resolve_entity(
        SqliteKnowledgeCatalog(engine), surface="constructor-based injection"
    )
    assert resolution.outcome is ResolutionOutcome.NEW
    assert resolution.catalog_version is None
    assert resolution.canonical_id is None
    assert resolution.shortlist == ()


def test_resolution_copies_kind_and_status_and_adds_nothing(
    seeded: SqliteKnowledgeCatalog,
) -> None:
    """A concept stays a concept, a pending entry stays pending and no claim field exists."""
    assert tuple(field.name for field in dataclasses.fields(EntityResolution)) == RESOLUTION_FIELDS
    assert tuple(field.name for field in dataclasses.fields(ResolutionCandidate)) == (
        CANDIDATE_FIELDS
    )
    concept = resolve_entity(seeded, surface="DIP")
    assert concept.kind == "concept"
    assert concept.status is KnowledgeStatus.PENDING_REVIEW
    skill = resolve_entity(seeded, surface="API idempotency")
    assert skill.kind == "skill"
    assert skill.status is KnowledgeStatus.PENDING_REVIEW
    for prohibited in ("level", "coverage", "maturity", "probability", "proficiency", "score"):
        assert prohibited not in RESOLUTION_FIELDS
        assert not hasattr(concept, prohibited)
        assert not hasattr(skill, prohibited)


def test_resolution_is_deterministic_and_writes_nothing(
    engine: Engine, seeded: SqliteKnowledgeCatalog
) -> None:
    """Two resolutions agree, every statement they run is a read, and no row changes."""
    before = _counts(engine)
    recorder = _StatementRecorder()
    sa_event.listen(engine, "before_cursor_execute", recorder)
    try:
        first = resolve_entity(seeded, surface="DI", context="a .NET service configuration")
        second = resolve_entity(seeded, surface="DI", context="a .NET service configuration")
    finally:
        sa_event.remove(engine, "before_cursor_execute", recorder)
    assert first == second
    assert recorder.statements
    assert all(statement.lstrip().upper().startswith("SELECT") for statement in recorder.statements)
    assert _counts(engine) == before


def test_a_mention_beyond_the_bound_is_refused_not_truncated(
    seeded: SqliteKnowledgeCatalog,
) -> None:
    """A passage is refused with its field and limit rather than resolved in part."""
    many_tokens = " ".join(f"token{index}" for index in range(MAX_SURFACE_TOKENS + 1))
    with pytest.raises(ValidationFailure) as token_failure:
        resolve_entity(seeded, surface=many_tokens)
    assert token_failure.value.code is ErrorCode.INVALID_DOCUMENT
    assert token_failure.value.details == {"field": "surface", "limit": MAX_SURFACE_TOKENS}

    with pytest.raises(ValidationFailure) as character_failure:
        resolve_entity(seeded, surface="x" * (MAX_SURFACE_CHARACTERS + 1))
    assert character_failure.value.code is ErrorCode.INVALID_DOCUMENT
    assert character_failure.value.details == {
        "field": "surface",
        "limit": MAX_SURFACE_CHARACTERS,
    }

    with pytest.raises(ValidationFailure) as empty_failure:
        resolve_entity(seeded, surface="  \t ")
    assert empty_failure.value.code is ErrorCode.INVALID_DOCUMENT
    assert empty_failure.value.details == {"field": "surface"}


@pytest.mark.parametrize(("text", "expected"), NORMALISATION_PROBES)
def test_alias_keys_use_the_one_unicode_normalisation_rule(text: str, expected: str) -> None:
    """The adapter's key rule is NFKC plus case folding, and the frozen loader still agrees."""
    assert normalise_alias_key(text) == expected
    assert normalise_surface(text) == expected


def test_a_non_ascii_alias_resolves_through_the_stored_key(engine: Engine) -> None:
    """`Straße` stores `strasse`, so `STRASSE` resolves; an ASCII-lowercase key would not."""
    entry = _unicode_probe_entry()
    committed = load_committed_seed()
    catalog = SqliteKnowledgeCatalog(engine, clock=lambda: FIXED_INSTANT)
    receipt = catalog.record_catalog(_single_entry_catalog(committed, entry, version=1))
    assert receipt.outcome is CatalogWrite.WRITTEN
    assert [str(row["canonical_id"]) for row in _claims(engine, "strasse")] == [entry.id]
    assert _claims(engine, "stra\u00dfe") == []
    for surface in ("Stra\u00dfe", "STRASSE", "  strasse  "):
        resolution = resolve_entity(catalog, surface=surface)
        assert resolution.outcome is ResolutionOutcome.REUSE
        assert resolution.canonical_id == entry.id


def test_the_catalog_refuses_more_keys_than_the_lookup_bound(
    seeded: SqliteKnowledgeCatalog,
) -> None:
    """The read seam cannot be turned into an unbounded query, and an empty read still reports."""
    with pytest.raises(ValueError):
        seeded.claims_for_keys([f"key {index}" for index in range(MAX_LOOKUP_KEYS + 1)])
    empty = seeded.claims_for_keys([])
    assert empty == CatalogClaims(catalog_version=1, claims=())


def test_resolution_reads_only_the_current_catalog_version(
    engine: Engine, seeded: SqliteKnowledgeCatalog
) -> None:
    """A later version replaces the vocabulary a resolution reads; nothing is unioned across it."""
    committed = load_committed_seed()
    catalog = SqliteKnowledgeCatalog(engine, clock=lambda: FIXED_INSTANT)
    catalog.record_catalog(_single_entry_catalog(committed, _unicode_probe_entry(), version=2))
    resolution = resolve_entity(catalog, surface="API idempotency")
    assert resolution.outcome is ResolutionOutcome.NEW
    assert resolution.catalog_version == 2
    probe = resolve_entity(catalog, surface="Stra\u00dfe")
    assert probe.outcome is ResolutionOutcome.REUSE
    assert probe.canonical_id == "skill:unicode-alias-probe"
    assert probe.catalog_version == 2
