"""Developer reindex and drift verification for the derived passage index.

Two developer commands, not learner operations:

``reindex_passages``
    Rebuilds the index from the authoritative source records of one database: every scope that
    holds a current ``source`` record is re-read, its passages planned from the stored text, and the
    index written through :class:`roleward.adapters.persistence.passages.SqlitePassageIndex`.
    Identifiers of boundaries that are already stored are reused, so running the command twice
    writes nothing the second time, and a chunk whose source text changed is rewritten in place.

``verify_passages``
    Recomputes the plan for the same scopes and compares it with the stored rows without writing
    anything. Missing, extra and stale-text chunks are reported with the two index digests, so a
    reviewer can see *that* the index drifted and *which* boundaries did.

Both commands print one machine-readable JSON summary line and exit non-zero on drift, matching the
repository's other checks. They never contact a model, a search provider or the network, and they
open no route: the application never exposes a rebuild to a learner.

Scopes are enumerated from the store, not invented here. A scope is one owner, and a source record
whose journey column is set is indexed under that journey; an owner-scoped run therefore covers
both journey-scoped and owner-scoped sources of the owner, which is exactly what the adapter's
owner-scoped statement sees. ``--owner`` narrows a run to one owner and ``--journey`` narrows it
further to one of that owner's journeys.

A failed scope does not stop the others: its typed failure or database error is recorded as a
problem string (safe text only, never a stored excerpt) and the command still reports what the other
scopes did, because a partially rebuilt index with a named failure is more useful than an aborted
one.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Final

from sqlalchemy import Engine, select
from sqlalchemy.exc import SQLAlchemyError

from roleward.adapters.persistence.passages import SqlitePassageIndex
from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.metadata import RECORDS
from roleward.adapters.persistence.sqlite.store import read_transaction
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.passages import PassageDrift
from roleward.engine.ports.store import RecordType
from roleward.engine.runtime.errors import RolewardError

#: Most drift entries one verification prints. The count is always complete; the list is bounded so
#: one badly stale index cannot print a summary line of unbounded size.
MAX_REPORTED_DRIFT: Final[int] = 20


@dataclass(frozen=True, slots=True)
class ScopedDrift:
    """One drift entry together with the scope it was found in.

    Attributes:
        owner_id: Owner whose index holds the disagreement.
        journey_id: Journey of that owner, or `None` for an owner-scoped comparison.
        drift: What disagreed.
    """

    owner_id: str
    journey_id: str | None
    drift: PassageDrift

    def as_summary(self) -> dict[str, object]:
        """Render this entry as one JSON-serialisable object.

        Returns:
            The scope identifiers beside the drift's kind, source version and chunk position. No
            passage text, prompt or personal data is included.
        """
        return {
            "owner_id": self.owner_id,
            "journey_id": self.journey_id,
            "kind": self.drift.kind.value,
            "source_id": self.drift.source_id,
            "source_version": self.drift.source_version,
            "chunk_index": self.drift.chunk_index,
        }


@dataclass(frozen=True, slots=True)
class PassageReindexReport:
    """What one reindex run did across every scope it visited.

    Attributes:
        database: Database file the run indexed.
        scope_count: Scopes the run rebuilt.
        source_count: Authoritative source versions it read.
        written: Passages inserted.
        updated: Passages rewritten in place, keeping their identifiers.
        unchanged: Passages whose stored row already matched the plan.
        removed: Passages deleted because their boundary is no longer produced.
        problems: Safe descriptions of scopes that failed, empty when every scope rebuilt.
    """

    database: str
    scope_count: int
    source_count: int
    written: int
    updated: int
    unchanged: int
    removed: int
    problems: tuple[str, ...]

    @property
    def status(self) -> str:
        """Return the machine-readable status of the run.

        Returns:
            ``"clean"`` when every scope rebuilt, ``"drift"`` when at least one failed.
        """
        return "drift" if self.problems else "clean"

    def as_summary(self) -> dict[str, object]:
        """Render the report as one JSON-serialisable summary object.

        Returns:
            The command name, the database, the counts and the problem list.
        """
        return {
            "command": "reindex-passages",
            "database": self.database,
            "scopes": self.scope_count,
            "sources": self.source_count,
            "written": self.written,
            "updated": self.updated,
            "unchanged": self.unchanged,
            "removed": self.removed,
            "problems": list(self.problems),
            "status": self.status,
        }


@dataclass(frozen=True, slots=True)
class PassageVerifyReport:
    """What one verification found across every scope it visited.

    Attributes:
        database: Database file the run verified.
        scope_count: Scopes the run compared.
        source_count: Authoritative source versions it read.
        expected_count: Passages the current source text should produce.
        stored_count: Passages the scopes actually store.
        drift: The disagreements found, bounded to :data:`MAX_REPORTED_DRIFT` entries.
        drift_count: Total disagreements found, including any past the printed bound.
        problems: Safe descriptions of scopes that could not be compared.
    """

    database: str
    scope_count: int
    source_count: int
    expected_count: int
    stored_count: int
    drift: tuple[ScopedDrift, ...]
    drift_count: int
    problems: tuple[str, ...]

    @property
    def status(self) -> str:
        """Return the machine-readable status of the run.

        Returns:
            ``"clean"`` only when nothing drifted and every scope compared.
        """
        return "drift" if self.drift_count or self.problems else "clean"

    def as_summary(self) -> dict[str, object]:
        """Render the report as one JSON-serialisable summary object.

        Returns:
            The command name, the database, the counts, the drift entries and the problem list.
        """
        return {
            "command": "verify-passages",
            "database": self.database,
            "scopes": self.scope_count,
            "sources": self.source_count,
            "expected": self.expected_count,
            "stored": self.stored_count,
            "drift_count": self.drift_count,
            "drift": [entry.as_summary() for entry in self.drift],
            "problems": list(self.problems),
            "status": self.status,
        }


def reindex_passages(
    database: Path,
    *,
    owner_id: str | None = None,
    journey_id: str | None = None,
) -> PassageReindexReport:
    """Rebuild the derived passage index of one database from its authoritative sources.

    Args:
        database: SQLite file holding the migrated schema.
        owner_id: Owner to reindex, or `None` for every owner that stores a source record.
        journey_id: Journey of that owner to reindex, or `None` for the whole owner. A journey needs
            its owner: an owner is what every statement is scoped by.

    Returns:
        The counts of what the run wrote and the scopes that failed.

    Raises:
        ValueError: If ``journey_id`` is given without ``owner_id``.
    """
    if journey_id is not None and owner_id is None:
        raise ValueError("a journey-scoped reindex needs its owner")
    engine = create_sqlite_engine(database)
    sources = written = updated = unchanged = removed = 0
    problems: list[str] = []
    completed = 0
    try:
        scopes = _scopes(engine, owner_id=owner_id, journey_id=journey_id)
        index = SqlitePassageIndex(engine)
        for scope in scopes:
            try:
                receipt = index.rebuild(scope)
            except (RolewardError, SQLAlchemyError) as error:
                problems.append(_problem(scope, error))
                continue
            completed += 1
            sources += receipt.source_count
            written += receipt.written
            updated += receipt.updated
            unchanged += receipt.unchanged
            removed += receipt.removed
            if not receipt.current:
                problems.append(
                    f"{_scope_label(scope)}: the committed rows do not match the plan that was "
                    "written, so the index digest disagrees"
                )
    except SQLAlchemyError as error:
        # A database that cannot be read or is not migrated is a problem to report, not a crash:
        # the command's contract is one summary line either way.
        problems.append(_database_problem(error))
    finally:
        engine.dispose()
    return PassageReindexReport(
        database=str(database),
        scope_count=completed,
        source_count=sources,
        written=written,
        updated=updated,
        unchanged=unchanged,
        removed=removed,
        problems=tuple(problems),
    )


def verify_passages(
    database: Path,
    *,
    owner_id: str | None = None,
    journey_id: str | None = None,
) -> PassageVerifyReport:
    """Report how the derived passage index of one database differs from a rebuild.

    Args:
        database: SQLite file holding the migrated schema.
        owner_id: Owner to verify, or `None` for every owner that stores a source record.
        journey_id: Journey of that owner to verify, or `None` for the whole owner.

    Returns:
        The drift found, bounded for printing but counted in full, and the scopes that failed.

    Raises:
        ValueError: If ``journey_id`` is given without ``owner_id``.
    """
    if journey_id is not None and owner_id is None:
        raise ValueError("a journey-scoped verification needs its owner")
    engine = create_sqlite_engine(database)
    sources = expected = stored = 0
    drift: list[ScopedDrift] = []
    drift_count = 0
    problems: list[str] = []
    completed = 0
    try:
        scopes = _scopes(engine, owner_id=owner_id, journey_id=journey_id)
        index = SqlitePassageIndex(engine)
        for scope in scopes:
            try:
                verification = index.verify(scope)
            except (RolewardError, SQLAlchemyError) as error:
                problems.append(_problem(scope, error))
                continue
            completed += 1
            sources += verification.source_count
            expected += verification.expected_count
            stored += verification.stored_count
            drift_count += len(verification.drift)
            for entry in verification.drift:
                if len(drift) < MAX_REPORTED_DRIFT:
                    drift.append(
                        ScopedDrift(
                            owner_id=scope.owner_id, journey_id=scope.journey_id, drift=entry
                        )
                    )
            if not verification.current and not verification.drift:
                problems.append(
                    f"{_scope_label(scope)}: the stored index digest disagrees with the plan while "
                    "no boundary drifted, which means two rows share one boundary key"
                )
    except SQLAlchemyError as error:
        problems.append(_database_problem(error))
    finally:
        engine.dispose()
    return PassageVerifyReport(
        database=str(database),
        scope_count=completed,
        source_count=sources,
        expected_count=expected,
        stored_count=stored,
        drift=tuple(drift),
        drift_count=drift_count,
        problems=tuple(problems),
    )


def _scopes(engine: Engine, *, owner_id: str | None, journey_id: str | None) -> tuple[Scope, ...]:
    """Enumerate the scopes a developer command visits.

    Args:
        engine: Engine over the database being reindexed or verified.
        owner_id: Owner the caller named, or `None` for every owner with a source record.
        journey_id: Journey the caller named, or `None` for the whole owner.

    Returns:
        One scope per owner in `owner_id` order. A named owner is used as given, even when it stores
        no source, so the command reports an empty rebuild rather than silently doing nothing.

    Notes:
        The owner list comes from the database rather than from an argument, so a developer run
        covers the demo database's real content without naming principals by hand. Only the owner
        column is read: no source text, no journey title and no personal data leaves this statement.
    """
    if owner_id is not None:
        return (Scope(owner_id=owner_id, journey_id=journey_id),)
    with read_transaction(engine) as connection:
        owners = connection.execute(
            select(RECORDS.c.owner_id)
            .where(RECORDS.c.record_type == RecordType.SOURCE.value)
            .distinct()
            .order_by(RECORDS.c.owner_id)
        ).scalars()
        return tuple(Scope(owner_id=owner, journey_id=None) for owner in owners.all())


def _scope_label(scope: Scope) -> str:
    """Render one scope as a short label for a problem line.

    Args:
        scope: Scope the problem belongs to.

    Returns:
        The owner identifier, with the journey appended when the scope names one. Identifiers are
        not private content, so naming them is what makes a failed scope actionable.
    """
    if scope.journey_id is None:
        return scope.owner_id
    return f"{scope.owner_id}/{scope.journey_id}"


def _database_problem(error: SQLAlchemyError) -> str:
    """Render a database-wide failure as one safe problem line.

    Args:
        error: Failure raised while the database was being opened or enumerated.

    Returns:
        The exception class only. A driver message can quote the statement and its bound parameters,
        so it is never copied into a summary that may be pasted into an issue.
    """
    return f"database: {type(error).__name__}"


def _problem(scope: Scope, error: Exception) -> str:
    """Render one failed scope as safe problem text.

    Args:
        scope: Scope whose rebuild or verification failed.
        error: The failure. A typed engine failure carries safe text; a database error is reported
            by its class only, because its message can quote the statement it ran.

    Returns:
        A problem line naming the scope and the failure, with no stored text and no parameter value.
    """
    if isinstance(error, RolewardError):
        return f"{_scope_label(scope)}: {error.message}"
    return f"{_scope_label(scope)}: {type(error).__name__}"
