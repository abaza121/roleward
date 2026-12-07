"""SQLite persistence for the derived goal gap and the approved learning path (I5.04–I5.06).

`SqliteGoalGapStore` implements the engine's `GoalGapStore` port over the tables the goal layer
already has: the authoritative `records` rows a derivation folds (`EVIDENCE`, `OBJECTIVE` and the
evaluations their verdicts came from), the `events` head the report stamps, and one derived
`projections` row of kind `goal_gap`. `SqliteSkillPathStore` adds the `skill_path` cache a path
change writes (Q-I5-015): the current version, one exact version, and one idempotent append.
Nothing is added to the schema — migration 0006 states both `kind` values — and this module
supplies the read and the write behind them.

What it reuses, and why nothing is re-implemented
-------------------------------------------------
The scope predicates, the row decoder, the timestamp helpers, the watermark narrowing, the
projection select, the cache predicate and the idempotent cache write all come from the two
adapters that already own them: `roleward.adapters.persistence.sqlite.store` for records and
transactions, and `roleward.adapters.persistence.projections` for the `projections` family. Reusing
`_decode_record` means a gap read proves every record it folded was not changed outside the commit
path, exactly as a `records.read` does; reusing `_store_cache` means the gap's no-write replay, its
stale-watermark refusal and its hash verification are the same rules the readiness and next-action
caches follow, so a fourth derived family cannot drift from the other three.

One read, one watermark
-----------------------
`gap_records` reads the journal head first and then the evidence, evaluation, observation and
objective rows inside one deferred transaction. The head fixes the transaction's snapshot, so every
record the derivation folds was committed at or below the watermark it stamps; separate reads would
let a commit land between the head and the rows and produce a report whose watermark does not cover
its own evidence. Rows are then ordered by identifier, so two derivations of one record set fold the
same inputs in the same order.

The aggregate a record was minted under
---------------------------------------
An `Evidence` row names the attempt it came from but not the verdict it rested on, and only a `met`
verdict on independent work demonstrates a skill. As in `SqliteProjectionStore`, each evidence row
is joined to the evaluation of its attempt and the aggregate travels beside the record
(`AcceptedEvidence`); when one attempt carries several evaluations, the latest by `evaluated_at`
and then by identifier decides, so the fold input never depends on row order.

One derived row, never a version
--------------------------------
A gap is derived state, so a changed payload replaces the row rather than adding a version, and two
writes of one payload are one write: the second returns the stored document with `written=False`.
The row is keyed by the four pinned versions (`gap_key`) and carries the watermark, the payload and
its content hash. A read that finds a payload whose own versions, hash or watermark disagree with
the row is a document failure rather than a served report, because a gap that cannot name the
versions it was computed from is not a coverage claim anyone can check.

A path is versioned, so its key names its version too
-----------------------------------------------------
ADR-014 §8 keeps prior paths addressable after a change is approved, so the `skill_path` family is
the one projections row set that is keyed by a version as well as by its pins: `path_key` folds the
path version into the same canonical JSON hash the gap uses. A second derivation at the same pins
therefore cannot overwrite the version a learner already read, and the replay rule is the one the
other derived families follow — an identical content hash returns the stored row with
`written=False` and does not touch its instant.

What this adapter does not do
-----------------------------
It traverses no graph, folds no coverage, orders no steps, chooses no objective, mints no identifier
and writes no skill-state, evidence, profile or goal row: the caller supplies the derived document
and the commit instant. It also reads no clock — a cache row's instant arrives from the caller's own
source.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Final

from sqlalchemy import Engine, Select, select
from sqlalchemy.engine import RowMapping

from roleward.adapters.persistence.projections import (
    _aggregates_by_attempt,  # pyright: ignore[reportPrivateUsage]
    _cache_statement,  # pyright: ignore[reportPrivateUsage]
    _record_statement,  # pyright: ignore[reportPrivateUsage]
    _require_payload,  # pyright: ignore[reportPrivateUsage]
    _require_text,  # pyright: ignore[reportPrivateUsage]
    _require_watermark,  # pyright: ignore[reportPrivateUsage]
    _store_cache,  # pyright: ignore[reportPrivateUsage]
    _watermark_statement,  # pyright: ignore[reportPrivateUsage]
)
from roleward.adapters.persistence.sqlite.metadata import PROJECTIONS
from roleward.adapters.persistence.sqlite.store import (
    _decode_record,  # pyright: ignore[reportPrivateUsage]
    _parse_timestamp,  # pyright: ignore[reportPrivateUsage]
    _timestamp_text,  # pyright: ignore[reportPrivateUsage]
    read_transaction,
    write_transaction,
)
from roleward.engine.contracts.assessment import EventWatermark, Observation
from roleward.engine.contracts.envelope import RecordVersion
from roleward.engine.contracts.evidence import Evidence
from roleward.engine.contracts.goal_gap import GoalGap
from roleward.engine.contracts.path import SkillPathVersion
from roleward.engine.contracts.planning import LearningObjective
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import (
    InvalidDocumentFailure,
    RecordType,
    payload_content_hash,
)
from roleward.engine.runtime.evidence import AcceptedEvidence
from roleward.engine.runtime.goal_gap import (
    GOAL_GAP_PROJECTION_KIND,
    GapRecords,
    GoalGapWrite,
    StoredGoalGap,
    gap_content_hash,
    gap_key,
)
from roleward.engine.runtime.path_change import (
    SKILL_PATH_PROJECTION_KIND,
    SkillPathWrite,
    StoredSkillPath,
    path_key,
)

#: Safe text a stored gap payload that is not the document its key names carries.
INVALID_GOAL_GAP_MESSAGE: Final[str] = (
    "the stored goal-gap payload is not the document its key names, so it cannot be read as "
    "derived state"
)

#: Safe text a stored gap whose hash no longer describes its payload carries.
GOAL_GAP_HASH_MESSAGE: Final[str] = (
    "the stored goal-gap content hash does not describe its stored payload, so the row was changed "
    "outside the goal-gap port"
)

#: Safe text a stored gap whose watermark column and payload disagree carries.
GOAL_GAP_WATERMARK_MESSAGE: Final[str] = (
    "the stored goal-gap watermark column and its payload disagree, so neither can be trusted as "
    "the journal head this report was built through"
)


class SqliteGoalGapStore:
    """`GoalGapStore` over the `records`, `events` and `projections` tables.

    One instance wraps one engine and caches no row, so it is safe to build per request while the
    engine and its pool are shared. It owns no clock and no identifier factory: the commit instant
    arrives on each write.

    Args:
        engine: Engine returned by ``create_sqlite_engine``, already migrated to revision `0006`.
    """

    def __init__(self, engine: Engine) -> None:
        """Store the engine every statement runs on.

        Args:
            engine: Engine returned by ``create_sqlite_engine``.
        """
        self._engine = engine

    def gap_records(self, scope: Scope) -> GapRecords:
        """Read the evidence, observations, objectives and watermark one derivation needs.

        Args:
            scope: Journey-scoped authorisation; its owner and journey filter every statement.

        Returns:
            The journal head and the fold inputs, all read inside one transaction and ordered by
            identifier so a rebuild folds the same values in the same order.

        Raises:
            ValueError: If the scope names no journey; a gap belongs to one journey.
            InvalidDocumentFailure: If a stored record no longer decodes as its contract, or the
                journal head is not a non-negative integer.
        """
        _require_journey_scope(scope)
        with read_transaction(self._engine) as connection:
            # The head is read first so the transaction's snapshot is fixed by it: every record read
            # below was committed at or below the watermark the report will claim.
            head = connection.execute(_watermark_statement(scope)).one()
            evidence_rows = connection.execute(_record_statement(scope, RecordType.EVIDENCE)).all()
            evaluation_rows = connection.execute(
                _record_statement(scope, RecordType.EVALUATION)
            ).all()
            observation_rows = connection.execute(
                _record_statement(scope, RecordType.OBSERVATION)
            ).all()
            objective_rows = connection.execute(
                _record_statement(scope, RecordType.OBJECTIVE)
            ).all()
        watermark = _require_watermark(head[0])
        aggregates = _aggregates_by_attempt(evaluation_rows)
        accepted: list[AcceptedEvidence] = []
        for row in evidence_rows:
            evidence = _require_payload(_decode_record(row), Evidence)
            # A record with no attempt came from no evaluation, so it carries no verdict and the
            # fold can never read it as a demonstration.
            aggregate = None if evidence.attempt_id is None else aggregates.get(evidence.attempt_id)
            accepted.append(AcceptedEvidence(evidence=evidence, aggregate=aggregate))
        observations = tuple(
            _require_payload(_decode_record(row), Observation) for row in observation_rows
        )
        objectives = tuple(
            _require_payload(_decode_record(row), LearningObjective) for row in objective_rows
        )
        return GapRecords(
            watermark=watermark,
            evidence=tuple(sorted(accepted, key=_evidence_id)),
            observations=tuple(sorted(observations, key=_observation_id)),
            objectives=tuple(sorted(objectives, key=_objective_id)),
        )

    def stored_gap(self, scope: Scope, key: str) -> StoredGoalGap | None:
        """Read the gap filed under one pinned-version key, if any.

        Args:
            scope: Journey-scoped authorisation. A foreign journey holds no row of this owner, so it
                reads exactly like a scope that holds none.
            key: Page key `gap_key` built from the four pinned versions.

        Returns:
            The stored document with its re-verified hash and update instant, or `None` when this
            scope holds no gap for the key.

        Raises:
            ValueError: If the scope names no journey.
            InvalidDocumentFailure: If the stored payload no longer decodes as a goal gap, names
                other versions than its key, or disagrees with its stored hash or watermark column.
        """
        _require_journey_scope(scope)
        with read_transaction(self._engine) as connection:
            row = (
                connection.execute(_cache_statement(scope, GOAL_GAP_PROJECTION_KIND, key))
                .mappings()
                .one_or_none()
            )
        if row is None:
            return None
        return _stored_gap(row, key)

    def store_gap(self, scope: Scope, gap: GoalGap, *, stored_at: datetime) -> GoalGapWrite:
        """File one gap under the versions it was derived from, idempotently.

        Args:
            scope: Journey-scoped authorisation the row's columns are written from.
            gap: The derived document; its own fields supply the key, the watermark and the payload.
            stored_at: Commit instant supplied by the caller's clock; it must carry a timezone.

        Returns:
            The row now stored and whether this call wrote it. An existing row with the same content
            hash is returned unchanged, so a replay writes no second row and does not touch the
            row's instant.

        Raises:
            ValueError: If the scope names no journey or `stored_at` is naive.
            NotFoundFailure: If the scope names a journey this owner does not have.
            ConflictFailure: `STALE_VERSION` if the stored row was built at a newer watermark;
                derived state never moves back to an older journal head.
            InvalidDocumentFailure: If the stored row cannot be decoded while comparing.
        """
        _require_journey_scope(scope)
        key = gap_key(gap.goal_version, gap.graph_version, gap.profile_version, gap.policy_version)
        with write_transaction(self._engine) as connection:
            write = _store_cache(
                connection,
                scope,
                kind=GOAL_GAP_PROJECTION_KIND,
                key=key,
                watermark=gap.watermark,
                state=gap.model_dump(mode="json"),
                content_hash=gap_content_hash(gap),
                updated_at_text=_timestamp_text(stored_at),
                verified_hash=lambda row: _stored_gap(row, key).content_hash,
            )
        return GoalGapWrite(
            stored=StoredGoalGap(
                gap=gap,
                content_hash=gap_content_hash(gap),
                updated_at=_parse_timestamp(
                    write.updated_at_text, field="updated_at", record_id=None
                ),
            ),
            written=write.written,
        )


def _stored_gap(row: RowMapping, key: str) -> StoredGoalGap:
    """Decode one stored gap row and prove it is the document its key names.

    Args:
        row: Mapping row of the cache select.
        key: Pinned-version key the row was read under.

    Returns:
        The decoded document, its verified hash and its update instant.

    Raises:
        InvalidDocumentFailure: If the payload does not decode as a goal gap, names other versions
            than its key, disagrees with its stored hash, or with its watermark column.
    """
    try:
        gap = GoalGap.model_validate(row.payload)
    except ValueError as error:
        raise InvalidDocumentFailure(INVALID_GOAL_GAP_MESSAGE, field="payload") from error
    if key != gap_key(gap.goal_version, gap.graph_version, gap.profile_version, gap.policy_version):
        raise InvalidDocumentFailure(INVALID_GOAL_GAP_MESSAGE, field="payload")
    stored_hash = _require_text(row.content_hash, field="content_hash")
    if payload_content_hash(gap.model_dump(mode="json")) != stored_hash:
        raise InvalidDocumentFailure(GOAL_GAP_HASH_MESSAGE, field="content_hash")
    if gap.watermark != _require_watermark(row.watermark):
        raise InvalidDocumentFailure(GOAL_GAP_WATERMARK_MESSAGE, field="watermark")
    return StoredGoalGap(
        gap=gap,
        content_hash=stored_hash,
        updated_at=_parse_timestamp(row.updated_at, field="updated_at", record_id=None),
    )


def _evidence_id(accepted: AcceptedEvidence) -> str:
    """Return the identifier one accepted record is ordered by.

    Args:
        accepted: Fold input.

    Returns:
        The evidence record's identifier, so a set of inputs folds in one order.
    """
    return accepted.evidence.id


def _observation_id(observation: Observation) -> str:
    """Return the identifier one observation is ordered by.

    Args:
        observation: Observation of the journey.

    Returns:
        Its identifier, so the retraction helper reads a deterministic input.
    """
    return observation.id


def _objective_id(objective: LearningObjective) -> str:
    """Return the identifier one learning objective is ordered by.

    Args:
        objective: Current objective record of the journey.

    Returns:
        Its identifier, so two derivations fold the objectives in the same order.
    """
    return objective.id


def _require_journey_scope(scope: Scope) -> None:
    """Refuse an owner-scoped request, which no goal-gap row can answer.

    Args:
        scope: Authorisation scope the call was made under.

    Raises:
        ValueError: If the scope names no journey. The `projections` table's `journey_id` is part of
            its primary key and `NOT NULL`, so an owner-scoped gap does not exist; reading one as if
            it might would invent a row shape.
    """
    if scope.journey_id is None:
        raise ValueError(
            "a goal gap belongs to one journey; an owner-scoped Scope has no gap row to read or "
            "write."
        )


#: Safe text a stored path payload that is not the path its key names carries.
INVALID_SKILL_PATH_MESSAGE: Final[str] = (
    "the stored skill-path payload is not the path version its key names, so it cannot be read as "
    "derived state"
)

#: Safe text a stored path whose hash no longer describes its payload carries.
SKILL_PATH_HASH_MESSAGE: Final[str] = (
    "the stored skill-path content hash does not describe its stored payload, so the row was "
    "changed outside the skill-path port"
)


class SqliteSkillPathStore(SqliteGoalGapStore):
    """`SkillPathStore` over the `projections` and `events` tables (I5.06; Q-I5-015).

    The class extends `SqliteGoalGapStore` rather than repeating it because a path change reads the
    gap that derivation already serves: extending keeps one scope predicate, one row decoder and one
    cache writer behind both families, so the derived path cannot drift from the derived gap.

    The path row is the one projections family keyed by a version as well as by its pins
    (`path_key`), which is what keeps a superseded path addressable after a change was approved.

    Args:
        engine: Engine returned by ``create_sqlite_engine``, already migrated to revision `0006`.
    """

    def current_path(self, scope: Scope) -> StoredSkillPath | None:
        """Read the highest stored path version of the scope's journey, if any.

        Args:
            scope: Journey-scoped authorisation; a foreign journey reads no row.

        Returns:
            The current path version with its verified hash and update instant, or `None` when this
            journey holds no path version yet.

        Raises:
            ValueError: If the scope names no journey.
            InvalidDocumentFailure: If the highest row no longer decodes, disagrees with its own
                hash, or is filed under a key its document does not name.
        """
        _require_journey_scope(scope)
        with read_transaction(self._engine) as connection:
            rows = connection.execute(_path_versions_statement(scope)).mappings().all()
        if not rows:
            return None
        # The stored version is the max over the decoded documents rather than over the row keys: a
        # key is a hash, so it orders nothing, and the document is the only statement of its own
        # version.
        stored = tuple(_stored_path(row, _require_text(row.key, field="key")) for row in rows)
        return max(stored, key=lambda candidate: candidate.path.version)

    def stored_path(self, scope: Scope, version: RecordVersion) -> StoredSkillPath | None:
        """Read one exact stored path version of the scope's journey, if any.

        Args:
            scope: Journey-scoped authorisation; a foreign journey reads no row.
            version: Exact path version to read; a superseded version stays readable after a change
                was applied.

        Returns:
            That version with its verified hash and update instant, or `None` when it is not stored.

        Raises:
            ValueError: If the scope names no journey.
            InvalidDocumentFailure: If the matched row no longer decodes, disagrees with its own
                hash, or is filed under a key its document does not name.
        """
        _require_journey_scope(scope)
        with read_transaction(self._engine) as connection:
            rows = connection.execute(_path_versions_statement(scope)).mappings().all()
        for row in rows:
            stored = _stored_path(row, _require_text(row.key, field="key"))
            if stored.path.version == version:
                return stored
        return None

    def store_path(
        self,
        scope: Scope,
        path: SkillPathVersion,
        *,
        watermark: EventWatermark,
        stored_at: datetime,
    ) -> SkillPathWrite:
        """File one path version under its own version and pins, idempotently.

        Args:
            scope: Journey-scoped authorisation the row's columns are written from.
            path: The approved path document; its own fields supply the key and the payload.
            watermark: Journal head the path's inputs were read at, which is the head the stored gap
                beside it carries.
            stored_at: Commit instant supplied by the caller's clock; it must carry a timezone.

        Returns:
            The row now stored and whether this call wrote it. A replay of one document returns the
            stored row with `written=False`, writes no second row and does not touch its instant.

        Raises:
            ValueError: If the scope names no journey or `stored_at` is naive.
            NotFoundFailure: If the scope names a journey this owner does not have.
            InvalidDocumentFailure: If the stored row cannot be decoded while comparing.
        """
        _require_journey_scope(scope)
        key = path_key(path)
        state = path.model_dump(mode="json")
        # One digest of one payload, computed once: the row's `content_hash` column and the write's
        # own return value must be the same bytes, and a second computation could only disagree.
        content_hash = payload_content_hash(state)
        with write_transaction(self._engine) as connection:
            write = _store_cache(
                connection,
                scope,
                kind=SKILL_PATH_PROJECTION_KIND,
                key=key,
                watermark=watermark,
                state=state,
                content_hash=content_hash,
                updated_at_text=_timestamp_text(stored_at),
                # The key is known here: this call computed it, so the row read back is checked
                # against exactly the key it was filed under.
                verified_hash=lambda row: _stored_path(row, key).content_hash,
            )
        return SkillPathWrite(
            stored=StoredSkillPath(
                path=path,
                content_hash=content_hash,
                updated_at=_parse_timestamp(
                    write.updated_at_text, field="updated_at", record_id=None
                ),
            ),
            written=write.written,
        )


def _path_versions_statement(scope: Scope) -> Select[*tuple[Any, ...]]:
    """Build the statement that lists every stored path version of one scope.

    Args:
        scope: Journey-scoped authorisation; a foreign journey reads no row.

    Returns:
        The cache columns of the `skill_path` family, restricted to the scope so a foreign journey
        reads nothing. The rows are not ordered by key: a key is a digest and orders nothing, so the
        caller reads versions from the decoded documents themselves.
    """
    return select(
        PROJECTIONS.c.key,
        PROJECTIONS.c.watermark,
        PROJECTIONS.c.payload,
        PROJECTIONS.c.content_hash,
        PROJECTIONS.c.updated_at,
    ).where(
        PROJECTIONS.c.owner_id == scope.owner_id,
        PROJECTIONS.c.journey_id == scope.journey_id,
        PROJECTIONS.c.kind == SKILL_PATH_PROJECTION_KIND,
    )


def _stored_path(row: RowMapping, key: str) -> StoredSkillPath:
    """Decode one stored path row and prove it is the document its key names.

    Args:
        row: Mapping row of the path-family list select, or of the cache select inside a write.
        key: Page key `path_key` the row is filed under.

    Returns:
        The decoded path document, its verified hash and its update instant.

    Raises:
        InvalidDocumentFailure: If the payload does not decode as a path, disagrees with its stored
            hash, or is filed under a key its own pins and version do not produce.
    """
    try:
        path = SkillPathVersion.model_validate(row.payload)
    except ValueError as error:
        raise InvalidDocumentFailure(INVALID_SKILL_PATH_MESSAGE, field="payload") from error
    stored_hash = _require_text(row.content_hash, field="content_hash")
    if payload_content_hash(path.model_dump(mode="json")) != stored_hash:
        raise InvalidDocumentFailure(SKILL_PATH_HASH_MESSAGE, field="content_hash")
    if path_key(path) != key:
        raise InvalidDocumentFailure(INVALID_SKILL_PATH_MESSAGE, field="key")
    return StoredSkillPath(
        path=path,
        content_hash=stored_hash,
        updated_at=_parse_timestamp(row.updated_at, field="updated_at", record_id=None),
    )
