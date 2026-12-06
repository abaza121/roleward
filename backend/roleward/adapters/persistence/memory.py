"""The tutor's learner-memory read over SQLite (`TutorMemory`; T15; Engine Spec §4.3).

A tutor turn may read the learner's own accepted evidence and observations for the objective it
teaches, and nothing else. This adapter implements that one port:

* `relevant_evidence` returns the accepted `Evidence` records whose payload names the objective;
* `relevant_observations` returns the `Observation` records whose target is the objective's own
  skill or concept, plus the observations linked to evidence gathered for that objective.

Both reads list the scope's current records and then filter on the decoded contract value, so the
scope columns are filtered in the statement and a record of another owner or journey is never read.
The filter is deliberately a decoded-payload predicate rather than a JSON-path query: the stored
payload is the contract's own shape, and decoding it here keeps one definition of "relevant" instead
of a second one written in SQL that could drift from the contract.

The runtime bounds what reaches the prompt (newest few, omissions stated); this adapter returns
everything relevant in the scope, which is what the port specifies.
"""

from __future__ import annotations

from typing import Final

from sqlalchemy import Engine

from roleward.adapters.persistence.sqlite.store import SqliteRecordStore
from roleward.engine.contracts.assessment import Observation
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.evidence import Evidence
from roleward.engine.contracts.ids import ObjectiveId
from roleward.engine.contracts.planning import LearningObjective
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import (
    InvalidDocumentFailure,
    NotFoundFailure,
    RecordType,
    StoredRecord,
)

#: Fixed text a stored record of the memory types that is not its contract carries.
MEMORY_PAYLOAD_MESSAGE: Final[str] = (
    "the stored tutor-memory record is not the contract its record type names, so the turn cannot "
    "read it as learner memory"
)


class SqliteTutorMemory:
    """`TutorMemory` over the `records` table, filtered by the decoded contract payload."""

    def __init__(self, engine: Engine) -> None:
        """Bind the memory reads to one engine.

        Args:
            engine: Engine returned by `create_sqlite_engine`; it opens no connection here.
        """
        self._store = SqliteRecordStore(engine)

    def relevant_evidence(self, scope: Scope, objective_id: ObjectiveId) -> tuple[Evidence, ...]:
        """Return accepted evidence relevant to one objective in one scope.

        Args:
            scope: Owner and optional journey the caller is authorised for.
            objective_id: Objective the turn teaches; relevance is the payload's own field.

        Returns:
            The relevant evidence records, ordered by record identifier so two reads of the same
            state answer the same tuple. An objective with no evidence returns an empty tuple.

        Raises:
            InvalidDocumentFailure: If a stored record of the evidence type does not decode as an
                `Evidence` record.
        """
        return tuple(
            payload
            for payload in self._payloads(scope, RecordType.EVIDENCE, Evidence)
            if payload.objective_id == objective_id
        )

    def relevant_observations(
        self, scope: Scope, objective_id: ObjectiveId
    ) -> tuple[Observation, ...]:
        """Return observations relevant to one objective in one scope.

        Args:
            scope: Owner and optional journey the caller is authorised for.
            objective_id: Objective the turn teaches.

        Returns:
            The observations that target the objective's skill or concept, or that link to evidence
            gathered for the objective, in record-identifier order. An objective the scope does not
            hold returns an empty tuple rather than inventing relevance.

        Raises:
            InvalidDocumentFailure: If a stored record of the observation or evidence type does not
                decode as its contract.
        """
        objective = self._objective(scope, objective_id)
        if objective is None:
            return ()
        evidence_ids = {evidence.id for evidence in self.relevant_evidence(scope, objective_id)}
        return tuple(
            observation
            for observation in self._payloads(scope, RecordType.OBSERVATION, Observation)
            if objective.target_id in {observation.skill_id, observation.concept_id}
            or evidence_ids.intersection(observation.evidence_ids)
        )

    def _payloads[PayloadT](
        self, scope: Scope, record_type: RecordType, model: type[PayloadT]
    ) -> list[PayloadT]:
        """List one record type's current payloads inside the caller's scope.

        Args:
            scope: Owner and optional journey the caller is authorised for.
            record_type: Record type to list.
            model: Contract class each stored payload must be.

        Returns:
            The decoded payloads, ordered by record identifier.

        Raises:
            InvalidDocumentFailure: If a stored payload is not the contract the record type names.
        """
        payloads: list[PayloadT] = []
        for record in self._store.list(scope, record_type):
            if not isinstance(record.payload, model):
                raise InvalidDocumentFailure(
                    MEMORY_PAYLOAD_MESSAGE, record_id=record.record_id, field="payload"
                )
            payloads.append(record.payload)
        return payloads

    def _objective(self, scope: Scope, objective_id: ObjectiveId) -> LearningObjective | None:
        """Read one objective record, or report that the scope does not hold it.

        Args:
            scope: Owner and optional journey the objective belongs to.
            objective_id: Identifier to read.

        Returns:
            The stored objective, or `None` when no version is visible. The tutor turn treats an
            unknown objective as having no memory rather than failing the turn, because the turn's
            own lesson read is what authorises the objective.

        Raises:
            InvalidDocumentFailure: If the stored payload is not a `LearningObjective`.
        """
        try:
            stored: StoredRecord[StrictModel] = self._store.read(scope, objective_id)
        except NotFoundFailure:
            return None
        if not isinstance(stored.payload, LearningObjective):
            raise InvalidDocumentFailure(
                MEMORY_PAYLOAD_MESSAGE, record_id=objective_id, field="payload"
            )
        return stored.payload
