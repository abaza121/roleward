"""I4.07: hard, journey-scoped deletion and its hashed receipt (D-18; T27).

Each test pins one clause of the delivery card.

* **Expected version.** A stale expected journey version raises `STALE_VERSION` naming both
  versions, writes no receipt and leaves the journey, its records and its passages untouched.
* **One transaction.** A failure injected part of the way through the deletion rolls the whole
  transaction back; no family is half-deleted and the journey remains readable.
* **No retrieval remains.** After deletion the journey's passage terms return nothing, no passage
  row of the journey exists, and the FTS index holds no row for a deleted passage when it is queried
  directly rather than through the adapter.
* **No readiness or export remains.** The readiness read the progress card uses and the approved
  plan read the export begins with both return the identical `NOT_FOUND` failure, and the plan
  document and export cache rows are gone.
* **A citation becomes unavailable, not repainted.** A citation stored in the lesson projection
  before deletion no longer resolves; the historical citation set reports `unavailable` against the
  deleted snapshot, and no passage exists that could be substituted for it.
* **Shared state is untouched.** The shared catalog, the public/owner-scoped source records, their
  passages and index rows, and another journey's whole inventory are byte-for-byte identical.
* **A second actor is denied identically.** Deleting the same journey identifier as another owner
  produces exactly the same status, body and headers as an identifier that never existed.
* **The receipt is evidence, not content.** The stored receipt carries the measured count of every
  inventory family and a hash over those contents, is scoped to the owner and contains no title,
  payload, excerpt, locator or claim.
* **The runtime is a thin, pure seam.** It refuses an owner-scoped request, a non-positive version
  and a naive instant without calling storage, and it rejects a receipt that does not describe the
  requested deletion.

Everything is synthetic and offline. The database is a real migrated SQLite file copied from the
session template, so WAL, foreign keys, the busy timeout and the FTS5 triggers behave exactly as
the demo deployment does. No model is constructed and the suite's network guard blocks any attempt
to reach one.
"""

from __future__ import annotations

import ast
import json
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, cast

import pytest
from sqlalchemy import ColumnElement, Connection, Engine, Table, func, insert, select, text
from starlette.requests import Request

from roleward.adapters.persistence.deletion import (
    JourneyDeletionFailure,
    SqliteJourneyDeletionStore,
)
from roleward.adapters.persistence.passages import SqlitePassageIndex
from roleward.adapters.persistence.projections import SqliteReadinessStore
from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.journal import NewEvent, append
from roleward.adapters.persistence.sqlite.metadata import (
    CANONICAL_ALIASES,
    CANONICAL_ENTRIES,
    DELETION_RECEIPTS,
    EVENTS,
    GOALS,
    IDEMPOTENCY_KEYS,
    JOURNEYS,
    LESSONS,
    NOTEBOOKS,
    OPERATION_RUN_CHECKPOINTS,
    OPERATION_RUNS,
    OWNERS,
    PASSAGES,
    PLAN_DOCUMENTS,
    PROJECTIONS,
    RECORDS,
    SPEND_LEDGER,
)
from roleward.adapters.persistence.sqlite.store import (
    SqliteRecordStore,
    read_transaction,
    write_transaction,
)
from roleward.api.errors import failure_response
from roleward.engine.contracts.base import content_hash_of
from roleward.engine.contracts.deletion import DeletionCount, DeletionReceipt, DeletionTarget
from roleward.engine.contracts.enums import CoverageState, ErrorCode, SkillState
from roleward.engine.contracts.envelope import RecordVersion
from roleward.engine.contracts.evidence import EVIDENCE_POLICY_VERSION
from roleward.engine.contracts.knowledge import KnowledgeStatus
from roleward.engine.contracts.notebook import (
    Citation,
    CitationValidationState,
    CoverageFacet,
    CoverageReport,
    LessonSourcePack,
    LessonSourcePackStatus,
)
from roleward.engine.contracts.planning import (
    Activity,
    PlanApprovalState,
    PlanInputKind,
    PlanInputVersion,
    PlanVersion,
    PlanWeek,
)
from roleward.engine.contracts.requirements import (
    Requirement,
    RequirementBasis,
    RequirementPriority,
)
from roleward.engine.contracts.scope import Scope
from roleward.engine.contracts.sources import (
    SourceAccessState,
    SourceReusePolicy,
    SourceSnapshot,
    SourceSpan,
    SourceVisibility,
)
from roleward.engine.ports.passages import PassageQuery
from roleward.engine.ports.store import (
    CapturedSourceRecord,
    ConflictFailure,
    NotFoundFailure,
    canonical_json_bytes,
)
from roleward.engine.runtime.deletion import (
    JOURNEY_DELETION_TABLES,
    JourneyDeletionStore,
    delete_journey,
    receipt_counts,
)
from roleward.engine.runtime.errors import RolewardError, ValidationFailure
from roleward.engine.runtime.evidence import SkillStateProjection
from roleward.engine.runtime.input_text import NormalisedText
from roleward.engine.runtime.notebook import citation_availability
from roleward.engine.runtime.projection import JourneyMilestone

#: The two synthetic principals; the second proves a foreign journey is invisible and untouched.
OWNER: Final[str] = "owner:i4-deletion"
OTHER_OWNER: Final[str] = "owner:i4-deletion-other"

#: The authorised journey, another journey of another owner, and one that never existed.
JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-0000000d0001"
OTHER_JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-0000000d0002"
MISSING_JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-0000000d0003"

#: Plan, activity and pack identities the derived rows and the lesson citation pin.
PLAN: Final[str] = "plan:0190f3a0-0000-7000-8000-0000000d0011"
OTHER_PLAN: Final[str] = "plan:0190f3a0-0000-7000-8000-0000000d0012"
ACTIVITY: Final[str] = "activity:0190f3a0-0000-7000-8000-0000000d0021"
OTHER_ACTIVITY: Final[str] = "activity:0190f3a0-0000-7000-8000-0000000d0022"
PACK: Final[str] = "pack:0190f3a0-0000-7000-8000-0000000d0031"
OBJECTIVE: Final[str] = "objective:api-idempotency"

#: Captured sources: the journey's private posting, a public shared document, another owner's text.
JOURNEY_SOURCE: Final[str] = "source:0190f3a0-0000-7000-8000-0000000d0041"
PUBLIC_SOURCE: Final[str] = "source:0190f3a0-0000-7000-8000-0000000d0042"
OTHER_SOURCE: Final[str] = "source:0190f3a0-0000-7000-8000-0000000d0043"

#: The journey's requirement record, stored at two versions, and the two plan versions.
REQUIREMENT: Final[str] = "requirement:0190f3a0-0000-7000-8000-0000000d0051"
DRAFT_VERSION: Final[int] = 1
PLAN_VERSION: Final[int] = 2

#: Durable run state: the journey's run, another owner's run and an owner-scoped public run.
JOURNEY_RUN: Final[str] = "run:0190f3a0-0000-7000-8000-0000000d0061"
OTHER_RUN: Final[str] = "run:0190f3a0-0000-7000-8000-0000000d0062"
PUBLIC_RUN: Final[str] = "run:0190f3a0-0000-7000-8000-0000000d0063"

#: The three journal events: the journey's, another owner's and one with no journey scope.
JOURNEY_EVENT: Final[str] = "event:0190f3a0-0000-7000-8000-0000000d0071"
OTHER_EVENT: Final[str] = "event:0190f3a0-0000-7000-8000-0000000d0072"
PUBLIC_EVENT: Final[str] = "event:0190f3a0-0000-7000-8000-0000000d0073"

#: A `span:<uuid7>` identifier no rebuild mints, the unknown half of every probe.
UNKNOWN_PASSAGE: Final[str] = "span:0190f3a0-0000-7000-8000-0000000d00ff"

#: The search limit a test uses: the port's ceiling, so every fixture passage is returned.
MAX_SEARCH: Final[int] = 50

#: Fixed instants, so a receipt and every stored column are reproducible across a rerun.
FIXED_TIME: Final[datetime] = datetime(2026, 12, 9, 9, 30, tzinfo=UTC)
OLD_RECEIPT_TIME: Final[datetime] = datetime(2026, 12, 1, 9, 30, tzinfo=UTC)
FIXED_TIMESTAMP: Final[str] = FIXED_TIME.isoformat()

#: The journey's synthetic title, plan, lesson body and source text; none may reach the receipt.
JOURNEY_TITLE: Final[str] = "Synthetic I4 deletion journey with a private title"
PLAN_MARKDOWN: Final[str] = "# Private plan markdown that the receipt must never repeat"
LESSON_BODY: Final[str] = "Lesson body naming the zephyrquokka passage it cites."
CLAIM_TEXT: Final[str] = "A replayed request must return the receipt of its first attempt."

#: Terms only one synthetic source contains, so a scope-filtered search is meaningful.
JOURNEY_TERM: Final[str] = "zephyrquokka"
PUBLIC_TERM: Final[str] = "publicarctic"
OTHER_TERM: Final[str] = "othermarmot"

#: The three source texts, each under the chunk budget so a source is one passage.
JOURNEY_TEXT: Final[str] = (
    "Zephyrquokka passage: an idempotency key must be stored before the effect it guards.\n\n"
    "Zephyrquokka passage two: a replayed request returns the receipt of its first attempt."
)
PUBLIC_TEXT: Final[str] = (
    "Publicarctic reference: HTTP semantics describe safe and idempotent request methods."
)
OTHER_TEXT: Final[str] = "Othermarmot note: pagination cursors rarely survive a concurrent write."

#: The private locator stored with the journey source, which must not appear in the receipt.
JOURNEY_LOCATOR: Final[str] = "private://synthetic/i4-deletion/job-text.txt"

#: The runtime module this card adds, read for its purity and boundary assertions.
DELETION_MODULE_PATH: Final[Path] = (
    Path(__file__).resolve().parents[2] / "roleward" / "engine" / "runtime" / "deletion.py"
)

#: Calls a pure orchestration module may not make: no clock, randomness, id minting or output.
FORBIDDEN_CALLS: Final[frozenset[str]] = frozenset(
    {"now", "utcnow", "today", "uuid1", "uuid4", "random", "monotonic", "print"}
)

#: Import roots that would leak a transport, storage or provider boundary into the engine.
FORBIDDEN_IMPORT_ROOTS: Final[frozenset[str]] = frozenset(
    {
        "fastapi",
        "httpx",
        "requests",
        "socket",
        "sqlalchemy",
        "starlette",
        "subprocess",
        "uvicorn",
    }
)

#: A minimal ASGI scope with a fixed correlation identifier, so two rendered failures compare.
_REQUEST_SCOPE: Final[dict[str, object]] = {
    "type": "http",
    "method": "DELETE",
    "path": "/api/v1/journeys/example",
    "headers": [],
    "state": {"request_id": "request:i4-deletion-fixed"},
}


@dataclass(frozen=True, slots=True)
class Scenario:
    """The synthetic journey and the historical values a citation is checked against.

    Attributes:
        pack: The frozen pack version stored in the journey's records.
        citation: The citation stored in the lesson's citation manifest.
        span: Historical span of the passage the citation names.
        snapshot: Snapshot metadata of the journey's private source.
        source_text: Exact text the journey source stored.
        journey_passage_ids: Passage identifiers the journey's source produced.
        old_receipt_hash: Hash of the receipt seeded before this deletion.
    """

    pack: LessonSourcePack
    citation: Citation
    span: SourceSpan
    snapshot: SourceSnapshot
    source_text: str
    journey_passage_ids: tuple[str, ...]
    old_receipt_hash: str


@dataclass(frozen=True, slots=True)
class _RecordingDeletionStore:
    """A `JourneyDeletionStore` that records its calls and returns one fixed receipt.

    Attributes:
        receipt: Receipt every call returns.
        calls: Scope, version and instant of each call, so a test can prove a refusal never
            reached storage.
    """

    receipt: DeletionReceipt
    calls: tuple[tuple[Scope, int, datetime], ...] = ()

    def delete_journey(
        self, scope: Scope, expected_version: RecordVersion, *, deleted_at: datetime
    ) -> DeletionReceipt:
        """Record one call and return the fixed receipt.

        Args:
            scope: Authorisation the runtime passed.
            expected_version: Journey version the runtime passed.
            deleted_at: Commit instant the runtime passed.

        Returns:
            The receipt this fake was built with.
        """
        calls: tuple[tuple[Scope, int, datetime], ...] = (
            *self.calls,
            (scope, expected_version, deleted_at),
        )
        object.__setattr__(self, "calls", calls)
        return self.receipt


@pytest.fixture()
def engine(migrated_db_path: Path) -> Iterator[Engine]:
    """Open one engine on this test's private migrated database.

    Args:
        migrated_db_path: Copy of the session's upgraded template.

    Yields:
        The engine; it is disposed afterwards so the file and its WAL sidecar are released.
    """
    created = create_sqlite_engine(migrated_db_path)
    try:
        yield created
    finally:
        created.dispose()


@pytest.fixture()
def scenario(engine: Engine) -> Scenario:
    """Seed the whole synthetic inventory and the historical citation values.

    Args:
        engine: This test's engine.

    Returns:
        The frozen values a citation and a receipt test compare against.
    """
    return _seed(engine)


def _scope(owner_id: str, journey_id: str | None) -> Scope:
    """Build one authorisation scope for a synthetic principal.

    Args:
        owner_id: Owner the caller is authorised for.
        journey_id: Journey the caller is authorised for, or `None` for an owner-scoped read.

    Returns:
        The scope every adapter method takes first.
    """
    return Scope(owner_id=owner_id, journey_id=journey_id)


def _plan(plan_id: str, version: int, state: PlanApprovalState) -> PlanVersion:
    """Build one week of synthetic plan for the journey or another owner's journey.

    Args:
        plan_id: `plan:<uuid7>` identifier the payload declares.
        version: Record version the payload declares.
        state: Whether this version is a draft or the approved plan.

    Returns:
        A valid plan with one activity that advances the synthetic objective.
    """
    return PlanVersion(
        id=plan_id,
        version=version,
        approval_state=state,
        input_versions=(PlanInputVersion(kind=PlanInputKind.CONSTRAINTS, version=1),),
        objective_ids=(OBJECTIVE,),
        weeks=(
            PlanWeek(
                week=1,
                activities=(
                    Activity(
                        id=ACTIVITY if plan_id == PLAN else OTHER_ACTIVITY,
                        title="Practice idempotent writes",
                        activity_type="practice",
                        objective_ids=(OBJECTIVE,),
                        minutes=60,
                        deliverable="A request key stored before its effect.",
                        rationale="The posting requires idempotent request handling.",
                    ),
                ),
            ),
        ),
        week_capacity_minutes=(120,),
        total_cap_minutes=120,
    )


def _requirement(text: str) -> Requirement:
    """Build one synthetic inferred requirement of the journey's job snapshot.

    Args:
        text: Requirement wording; the second version changes it so two record versions exist.

    Returns:
        A valid requirement whose inferred basis carries no source span.
    """
    return Requirement(
        id=REQUIREMENT,
        snapshot_id=JOURNEY_SOURCE,
        text=text,
        priority=RequirementPriority.ESSENTIAL,
        basis=RequirementBasis.INFERRED,
        mapped_skill_ids=("skill:api-idempotency",),
        review_status=KnowledgeStatus.ACCEPTED,
    )


def _snapshot(source_id: str, text: str, *, visibility: SourceVisibility) -> SourceSnapshot:
    """Build the metadata of one captured synthetic source.

    Args:
        source_id: Snapshot identifier.
        text: Exact source text, already normalised by the caller's `NormalisedText`.
        visibility: Whether the source is shared or journey-private.

    Returns:
        Snapshot metadata whose content hash is the text's own normalised hash.
    """
    normalised = NormalisedText(text)
    return SourceSnapshot(
        id=source_id,
        version=1,
        kind="job_text" if visibility is SourceVisibility.JOURNEY_PRIVATE else "documentation",
        title=f"Synthetic source {source_id}",
        locator=(
            JOURNEY_LOCATOR
            if visibility is SourceVisibility.JOURNEY_PRIVATE
            else f"public://{source_id}"
        ),
        access_state=SourceAccessState.AVAILABLE,
        reuse_policy=SourceReusePolicy.PERMITTED,
        extraction_status="indexed",
        content_hash=normalised.content_hash,
        fetched_at=FIXED_TIME,
        applicability="synthetic I4 deletion fixture",
        visibility=visibility,
    )


def _store_source(
    records: SqliteRecordStore,
    scope: Scope,
    source_id: str,
    text: str,
    *,
    visibility: SourceVisibility,
) -> CapturedSourceRecord:
    """Store one captured source through the real record store.

    Args:
        records: Scoped record store the snapshot is committed through.
        scope: Owner and journey the source belongs to.
        source_id: `source:<uuid7>` identifier to store.
        text: Exact source text to capture.
        visibility: Whether the source is shared or journey-private.

    Returns:
        The stored document, so its snapshot and text can back a citation.
    """
    normalised = NormalisedText(text)
    document = CapturedSourceRecord(
        snapshot=_snapshot(source_id, normalised.text, visibility=visibility),
        text=normalised.text,
    )
    records.put(scope, source_id, document, created_at=FIXED_TIME, expected_version=None)
    return document


def _append_event(
    engine: Engine, scope: Scope, event: NewEvent, occurred_at: datetime = FIXED_TIME
) -> None:
    """Append one synthetic journal event inside its own write transaction.

    Args:
        engine: This test's engine.
        scope: Owner and journey the event is scoped to.
        event: Event identifier, milestone and payload.
        occurred_at: Instant the event records.
    """
    with write_transaction(engine) as connection:
        append(connection, scope, event, occurred_at=occurred_at)


def _insert_plan_document(engine: Engine, plan_id: str, journey_id: str, version: int) -> None:
    """Insert one stored eight-section plan document for the synthetic plan version.

    Args:
        engine: This test's engine.
        plan_id: Plan identifier the document projects.
        journey_id: Journey the document is scoped to.
        version: Exact plan version the document projects.
    """
    with engine.begin() as connection:
        connection.execute(
            insert(PLAN_DOCUMENTS).values(
                plan_id=plan_id,
                version=version,
                owner_id=OWNER if journey_id == JOURNEY else OTHER_OWNER,
                journey_id=journey_id,
                markdown=PLAN_MARKDOWN,
                sections=[],
                appendices=[],
                narratives=[],
                content_hash=content_hash_of(PLAN_MARKDOWN),
                created_at=FIXED_TIMESTAMP,
            )
        )


def _insert_notebook(engine: Engine, journey_id: str, plan_id: str, version: int) -> None:
    """Insert the one notebook row of one synthetic journey.

    Args:
        engine: This test's engine.
        journey_id: Journey the notebook belongs to.
        plan_id: Selected plan identifier.
        version: Selected plan version.
    """
    with engine.begin() as connection:
        connection.execute(
            insert(NOTEBOOKS).values(
                journey_id=journey_id,
                owner_id=OWNER if journey_id == JOURNEY else OTHER_OWNER,
                plan_id=plan_id,
                plan_version=version,
                selected_snapshot_ids=[JOURNEY_SOURCE if journey_id == JOURNEY else OTHER_SOURCE],
                excluded_snapshot_ids=[PUBLIC_SOURCE],
                active_packs=[{"pack_id": PACK, "version": 1}] if journey_id == JOURNEY else [],
                note_ids=[],
                version=1,
                updated_at=FIXED_TIMESTAMP,
            )
        )


def _insert_lesson(engine: Engine, citation: Citation) -> None:
    """Insert the journey's frozen lesson row with the citation manifest a reader stored.

    Args:
        engine: This test's engine.
        citation: Citation the lesson body cites, stored as canonical contract JSON.
    """
    with engine.begin() as connection:
        connection.execute(
            insert(LESSONS).values(
                activity_id=ACTIVITY,
                version=1,
                owner_id=OWNER,
                journey_id=JOURNEY,
                pack_id=PACK,
                pack_version=1,
                objective_id=OBJECTIVE,
                objective_version=1,
                rubric_id="rubric:api-idempotency",
                rubric_version="1",
                body=LESSON_BODY,
                exercise="Store a request key before its effect.",
                citation_manifest=[citation.model_dump(mode="json")],
                content_hash=content_hash_of(LESSON_BODY),
                created_at=FIXED_TIMESTAMP,
            )
        )
        connection.execute(
            insert(LESSONS).values(
                activity_id=OTHER_ACTIVITY,
                version=1,
                owner_id=OTHER_OWNER,
                journey_id=OTHER_JOURNEY,
                pack_id=PACK,
                pack_version=1,
                objective_id=OBJECTIVE,
                objective_version=1,
                rubric_id="rubric:api-idempotency",
                rubric_version="1",
                body="Another owner's lesson body.",
                exercise="Another owner's exercise.",
                citation_manifest=[],
                content_hash=content_hash_of("Another owner's lesson body."),
                created_at=FIXED_TIMESTAMP,
            )
        )


def _insert_projection(
    engine: Engine,
    *,
    owner_id: str,
    journey_id: str,
    kind: str,
    key: str,
    payload: Mapping[str, object],
    content_hash: str | None = None,
) -> None:
    """Insert one derived projection row, including the export cache under `kind=export`.

    Args:
        engine: This test's engine.
        owner_id: Owner the row is scoped to.
        journey_id: Journey the row is scoped to.
        kind: Projection family (`skill_state`, `readiness`, `export`).
        key: Key inside the family.
        payload: JSON-shaped derived payload.
        content_hash: Exact hash to store, or `None` to hash the payload as canonical JSON. A
            skill projection supplies its own `content_hash`, because the readiness read verifies
            it against the projection model rather than against this test's encoding.
    """
    with engine.begin() as connection:
        connection.execute(
            insert(PROJECTIONS).values(
                owner_id=owner_id,
                journey_id=journey_id,
                kind=kind,
                key=key,
                watermark=1,
                payload=dict(payload),
                content_hash=(
                    content_hash
                    if content_hash is not None
                    else content_hash_of(json.dumps(payload, sort_keys=True))
                ),
                updated_at=FIXED_TIMESTAMP,
            )
        )


def _insert_run(
    engine: Engine, run_id: str, owner_id: str, journey_id: str | None, operation: str
) -> None:
    """Insert one completed synthetic operation run.

    Args:
        engine: This test's engine.
        run_id: `run:<uuid7>` identifier to store.
        owner_id: Owner the run is scoped to.
        journey_id: Journey the run is scoped to, or `None` for an owner-scoped run.
        operation: Registered operation name the run recorded.
    """
    with engine.begin() as connection:
        connection.execute(
            insert(OPERATION_RUNS).values(
                run_id=run_id,
                operation=operation,
                owner_id=owner_id,
                journey_id=journey_id,
                idempotency_key=f"replay-{run_id[-4:]}",
                input_versions={"expected_versions": {}},
                status="complete",
                attempt_count=0,
                lease_owner=None,
                lease_expires_at=None,
                started_at=FIXED_TIMESTAMP,
                finished_at=FIXED_TIMESTAMP,
            )
        )


def _insert_checkpoint(
    engine: Engine, run_id: str, owner_id: str, journey_id: str | None, stage: str
) -> None:
    """Insert one resumable checkpoint of a synthetic operation run.

    Args:
        engine: This test's engine.
        run_id: Run the checkpoint belongs to.
        owner_id: Owner the checkpoint is scoped to.
        journey_id: Journey the checkpoint is scoped to, or `None`.
        stage: Operation step the checkpoint captured.
    """
    with engine.begin() as connection:
        connection.execute(
            insert(OPERATION_RUN_CHECKPOINTS).values(
                run_id=run_id,
                checkpoint_seq=1,
                owner_id=owner_id,
                journey_id=journey_id,
                stage=stage,
                payload={"step": 1},
                created_at=FIXED_TIMESTAMP,
            )
        )


def _insert_idempotency_key(
    engine: Engine, owner_id: str, operation: str, key: str, run_id: str
) -> None:
    """Insert one replay guard pointing at a synthetic operation run.

    Args:
        engine: This test's engine.
        owner_id: Owner the guard is scoped to.
        operation: Registered operation the guard replay-protects.
        key: Caller-supplied replay key, unique per owner and operation.
        run_id: Run identifier the guard stored.
    """
    with engine.begin() as connection:
        connection.execute(
            insert(IDEMPOTENCY_KEYS).values(
                owner_id=owner_id,
                operation=operation,
                key=key,
                request_hash=content_hash_of(f"{operation}:{key}"),
                run_id=run_id,
                response_hash=None,
                created_at=FIXED_TIMESTAMP,
            )
        )


def _insert_spend(engine: Engine, owner_id: str, journey_id: str | None, run_id: str) -> None:
    """Insert one synthetic live-spend row for an operation run.

    Args:
        engine: This test's engine.
        owner_id: Owner the ledger row is scoped to.
        journey_id: Journey the row is scoped to, or `None`.
        run_id: Run the spend belongs to.
    """
    with engine.begin() as connection:
        connection.execute(
            insert(SPEND_LEDGER).values(
                owner_id=owner_id,
                journey_id=journey_id,
                run_id=run_id,
                model="synthetic-fixture-model",
                basis="reported",
                input_tokens=10,
                output_tokens=5,
                cached_input_tokens=0,
                cost_micro_usd=1,
                recorded_at=FIXED_TIMESTAMP,
            )
        )


def _insert_catalog(engine: Engine) -> None:
    """Insert one reviewed canonical entry and its normalised alias into the shared catalog.

    Args:
        engine: This test's engine.
    """
    with engine.begin() as connection:
        connection.execute(
            insert(CANONICAL_ENTRIES).values(
                canonical_id="skill:api-idempotency",
                catalog_version=1,
                kind="skill",
                label="API idempotency",
                definition="Storing a request key before the effect it guards.",
                status="accepted",
                provenance={"note": "synthetic I4 deletion fixture"},
                created_at=FIXED_TIMESTAMP,
                reviewed_at=FIXED_TIMESTAMP,
            )
        )
        connection.execute(
            insert(CANONICAL_ALIASES).values(
                alias="api idempotency",
                canonical_id="skill:api-idempotency",
                catalog_version=1,
                status="approved",
                note=None,
                created_at=FIXED_TIMESTAMP,
            )
        )


def _insert_receipt(engine: Engine, receipt: DeletionReceipt) -> None:
    """Insert one already-valid receipt row, as a receipt written before this deletion.

    Args:
        engine: This test's engine.
        receipt: Contract-valid receipt whose hash and counts are stored unchanged.
    """
    with engine.begin() as connection:
        connection.execute(
            insert(DELETION_RECEIPTS).values(
                owner_id=OWNER,
                receipt_hash=receipt.receipt_hash,
                target=receipt.target.value,
                journey_id=receipt.journey_id,
                counts=[count.model_dump(mode="json") for count in receipt.counts],
                deleted_at=receipt.deleted_at.isoformat(),
            )
        )


def _seed(engine: Engine) -> Scenario:
    """Seed owners, journeys, records, derived rows, catalog rows and the historical citation.

    Args:
        engine: This test's engine.

    Returns:
        The historical pack, citation, span, snapshot, source text and passage identifiers.

    Notes:
        Sources are stored through the record store and passages through the real rebuild, so the
        row set has the same scope columns, hashes and trigger-maintained index rows the
        application writes. Every other row is inserted with an explicit column list.
    """
    with engine.begin() as connection:
        for owner_id in (OWNER, OTHER_OWNER):
            connection.execute(insert(OWNERS).values(owner_id=owner_id, created_at=FIXED_TIMESTAMP))
        connection.execute(
            insert(JOURNEYS).values(
                journey_id=JOURNEY,
                owner_id=OWNER,
                mode="career_transition",
                status="active",
                title=JOURNEY_TITLE,
                target_date=None,
                hours_per_week=6,
                capacity_minutes=[360, 360],
                updated_at=FIXED_TIMESTAMP,
                version=PLAN_VERSION,
                active_plan_id=PLAN,
                active_plan_version=PLAN_VERSION,
                profile_version=1,
                job_snapshot_id=JOURNEY_SOURCE,
            )
        )
        connection.execute(
            insert(JOURNEYS).values(
                journey_id=OTHER_JOURNEY,
                owner_id=OTHER_OWNER,
                mode="career_transition",
                status="active",
                title="Synthetic other-journey title",
                target_date=None,
                hours_per_week=4,
                capacity_minutes=[240, 240],
                updated_at=FIXED_TIMESTAMP,
                version=1,
                active_plan_id=OTHER_PLAN,
                active_plan_version=1,
                profile_version=None,
                job_snapshot_id=OTHER_SOURCE,
            )
        )

    records = SqliteRecordStore(engine)
    journey_scope = _scope(OWNER, JOURNEY)
    records.put(
        journey_scope,
        PLAN,
        _plan(PLAN, DRAFT_VERSION, PlanApprovalState.PROPOSED),
        created_at=FIXED_TIME,
        expected_version=None,
    )
    records.put(
        journey_scope,
        PLAN,
        _plan(PLAN, PLAN_VERSION, PlanApprovalState.APPROVED),
        created_at=FIXED_TIME,
        expected_version=DRAFT_VERSION,
    )
    records.put(
        journey_scope,
        REQUIREMENT,
        _requirement("Store a request key before its effect."),
        created_at=FIXED_TIME,
        expected_version=None,
    )
    records.put(
        journey_scope,
        REQUIREMENT,
        _requirement("Store a request key before its effect and replay the stored receipt."),
        created_at=FIXED_TIME,
        expected_version=1,
    )
    records.put(
        _scope(OTHER_OWNER, OTHER_JOURNEY),
        OTHER_PLAN,
        _plan(OTHER_PLAN, 1, PlanApprovalState.APPROVED),
        created_at=FIXED_TIME,
        expected_version=None,
    )

    journey_document = _store_source(
        records,
        journey_scope,
        JOURNEY_SOURCE,
        JOURNEY_TEXT,
        visibility=SourceVisibility.JOURNEY_PRIVATE,
    )
    _store_source(
        records,
        _scope(OWNER, None),
        PUBLIC_SOURCE,
        PUBLIC_TEXT,
        visibility=SourceVisibility.SHARED,
    )
    _store_source(
        records,
        _scope(OTHER_OWNER, OTHER_JOURNEY),
        OTHER_SOURCE,
        OTHER_TEXT,
        visibility=SourceVisibility.JOURNEY_PRIVATE,
    )

    index = SqlitePassageIndex(engine, clock=lambda: FIXED_TIME)
    index.rebuild(journey_scope)
    index.rebuild(_scope(OWNER, None))
    index.rebuild(_scope(OTHER_OWNER, OTHER_JOURNEY))
    journey_passages = index.search(
        journey_scope, PassageQuery(text=JOURNEY_TERM, limit=MAX_SEARCH)
    )
    assert journey_passages, "the journey's term must be indexed before the deletion proves it gone"
    passage = journey_passages[0]
    span = SourceSpan(
        snapshot_id=JOURNEY_SOURCE,
        start=passage.span_start,
        end=passage.span_end,
        excerpt=passage.text,
        index_state="indexed",
    )
    pack = LessonSourcePack(
        id=PACK,
        version=1,
        activity_id=ACTIVITY,
        objective_id=OBJECTIVE,
        objective_version=1,
        selected_snapshot_ids=(JOURNEY_SOURCE,),
        coverage=CoverageReport(
            facets=(
                CoverageFacet(
                    facet="idempotency",
                    status=CoverageState.COVERED,
                    passage_ids=(passage.passage_id,),
                ),
            )
        ),
        policy_version="source-selection/1",
        status=LessonSourcePackStatus.READY,
    )
    citation = Citation(
        pack_id=PACK,
        pack_version=1,
        snapshot_id=JOURNEY_SOURCE,
        span_id=passage.passage_id,
        claim_start=0,
        claim_end=len(CLAIM_TEXT),
        validation=CitationValidationState.VALIDATED,
    )
    records.put(journey_scope, PACK, pack, created_at=FIXED_TIME, expected_version=None)

    _insert_plan_document(engine, PLAN, JOURNEY, PLAN_VERSION)
    _insert_plan_document(engine, OTHER_PLAN, OTHER_JOURNEY, 1)
    _insert_notebook(engine, JOURNEY, PLAN, PLAN_VERSION)
    _insert_notebook(engine, OTHER_JOURNEY, OTHER_PLAN, 1)
    _insert_lesson(engine, citation)
    skill_projection = SkillStateProjection(
        skill_id="skill:api-idempotency",
        state=SkillState.NOT_ASSESSED,
        scope="http-api:apply",
        policy_version=EVIDENCE_POLICY_VERSION,
        watermark=1,
        required_objective_ids=(OBJECTIVE,),
        missing_objective_ids=(OBJECTIVE,),
    )
    _insert_projection(
        engine,
        owner_id=OWNER,
        journey_id=JOURNEY,
        kind="skill_state",
        key=json.dumps(
            {"scope": "http-api:apply", "skill_id": "skill:api-idempotency"},
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        ),
        payload=skill_projection.as_state(),
        content_hash=skill_projection.content_hash,
    )
    _insert_projection(
        engine,
        owner_id=OWNER,
        journey_id=JOURNEY,
        kind="readiness",
        key=f"{PLAN}@{PLAN_VERSION}",
        payload={"plan_id": PLAN, "plan_version": PLAN_VERSION},
    )
    _insert_projection(
        engine,
        owner_id=OWNER,
        journey_id=JOURNEY,
        kind="export",
        key=f"{PLAN}@{PLAN_VERSION}",
        payload={"plan_id": PLAN, "plan_version": PLAN_VERSION, "artifact": "obsidian"},
    )
    _insert_projection(
        engine,
        owner_id=OTHER_OWNER,
        journey_id=OTHER_JOURNEY,
        kind="skill_state",
        key="skill:csharp@csharp:apply",
        payload={"skill_id": "skill:csharp", "state": "practising"},
    )
    _insert_projection(
        engine,
        owner_id=OTHER_OWNER,
        journey_id=OTHER_JOURNEY,
        kind="export",
        key=f"{OTHER_PLAN}@1",
        payload={"plan_id": OTHER_PLAN, "plan_version": 1},
    )
    _insert_run(engine, JOURNEY_RUN, OWNER, JOURNEY, "generate_plan")
    _insert_run(engine, OTHER_RUN, OTHER_OWNER, OTHER_JOURNEY, "generate_plan")
    _insert_run(engine, PUBLIC_RUN, OWNER, None, "preview_source_pdf")
    _insert_checkpoint(engine, JOURNEY_RUN, OWNER, JOURNEY, "requirements_validated")
    _insert_checkpoint(engine, OTHER_RUN, OTHER_OWNER, OTHER_JOURNEY, "requirements_validated")
    _insert_checkpoint(engine, PUBLIC_RUN, OWNER, None, "preview_rendered")
    _insert_idempotency_key(engine, OWNER, "generate_plan", "key-journey-delete", JOURNEY_RUN)
    _insert_idempotency_key(engine, OTHER_OWNER, "generate_plan", "key-other-delete", OTHER_RUN)
    _insert_idempotency_key(engine, OWNER, "preview_source_pdf", "key-public-delete", PUBLIC_RUN)
    _insert_spend(engine, OWNER, JOURNEY, JOURNEY_RUN)
    _insert_spend(engine, OTHER_OWNER, OTHER_JOURNEY, OTHER_RUN)
    _insert_spend(engine, OWNER, None, PUBLIC_RUN)
    _append_event(
        engine,
        journey_scope,
        NewEvent(
            event_id=JOURNEY_EVENT,
            event_type=JourneyMilestone.PLAN_APPROVED,
            aggregate_type="plan",
            aggregate_id=PLAN,
            payload={"plan_id": PLAN},
            aggregate_version=PLAN_VERSION,
            operation_run_id=JOURNEY_RUN,
        ),
    )
    _append_event(
        engine,
        _scope(OTHER_OWNER, OTHER_JOURNEY),
        NewEvent(
            event_id=OTHER_EVENT,
            event_type=JourneyMilestone.PLAN_APPROVED,
            aggregate_type="plan",
            aggregate_id=OTHER_PLAN,
            payload={"plan_id": OTHER_PLAN},
            aggregate_version=1,
            operation_run_id=OTHER_RUN,
        ),
    )
    _append_event(
        engine,
        _scope(OWNER, None),
        NewEvent(
            event_id=PUBLIC_EVENT,
            event_type=JourneyMilestone.LESSON_MATERIALISED,
            aggregate_type="activity",
            aggregate_id=ACTIVITY,
            payload={"activity_id": ACTIVITY},
            aggregate_version=1,
            operation_run_id=PUBLIC_RUN,
        ),
    )
    _insert_catalog(engine)

    old_counts = {name: 0 for name in JOURNEY_DELETION_TABLES}
    old_counts["journeys"] = 1
    old_receipt = DeletionReceipt.build(
        target=DeletionTarget.JOURNEY,
        journey_id=JOURNEY,
        counts=receipt_counts(old_counts),
        deleted_at=OLD_RECEIPT_TIME,
    )
    _insert_receipt(engine, old_receipt)
    return Scenario(
        pack=pack,
        citation=citation,
        span=span,
        snapshot=journey_document.snapshot,
        source_text=journey_document.text,
        journey_passage_ids=tuple(item.passage_id for item in journey_passages),
        old_receipt_hash=old_receipt.receipt_hash,
    )


def _count_scoped(connection: Connection, table: Table, scope: Scope) -> int:
    """Count the rows of one journey-scoped family outside the adapter.

    Args:
        connection: Read or write connection.
        table: Table whose rows are counted.
        scope: Owner and journey authorisation; its journey must be set.

    Returns:
        The number of scoped rows.

    Raises:
        AssertionError: If the scope names no journey, which no inventory count here accepts.
    """
    journey_id = scope.journey_id
    assert journey_id is not None, "an inventory count is journey-scoped"
    statement = (
        select(func.count())
        .select_from(table)
        .where(table.c.owner_id == scope.owner_id, table.c.journey_id == journey_id)
    )
    return int(connection.execute(statement).scalar_one())


def _inventory_counts(engine: Engine, scope: Scope) -> dict[str, int]:
    """Measure every inventory family with the same predicates the deletion uses.

    Args:
        engine: This test's engine.
        scope: Owner and journey the rows belong to.

    Returns:
        Rows per `JOURNEY_DELETION_TABLES` name, including the FTS rows of the journey's passages
        and the replay guards linked through the journey's run identifiers.
    """
    with read_transaction(engine) as connection:
        run_ids = tuple(
            str(row[0])
            for row in connection.execute(
                select(OPERATION_RUNS.c.run_id).where(
                    OPERATION_RUNS.c.owner_id == scope.owner_id,
                    OPERATION_RUNS.c.journey_id == scope.journey_id,
                )
            ).all()
        )
        keys = 0
        if run_ids:
            keys = int(
                connection.execute(
                    select(func.count())
                    .select_from(IDEMPOTENCY_KEYS)
                    .where(
                        IDEMPOTENCY_KEYS.c.owner_id == scope.owner_id,
                        IDEMPOTENCY_KEYS.c.run_id.in_(run_ids),
                    )
                ).scalar_one()
            )
        fts = int(
            connection.execute(
                text(
                    "SELECT count(*) FROM passage_fts WHERE passage_id IN "
                    "(SELECT passage_id FROM passages WHERE owner_id = :owner_id "
                    "AND journey_id = :journey_id)"
                ),
                {"owner_id": scope.owner_id, "journey_id": scope.journey_id},
            ).scalar_one()
        )
        return {
            "records": _count_scoped(connection, RECORDS, scope),
            "events": _count_scoped(connection, EVENTS, scope),
            "operation_runs": _count_scoped(connection, OPERATION_RUNS, scope),
            "operation_run_checkpoints": _count_scoped(
                connection, OPERATION_RUN_CHECKPOINTS, scope
            ),
            "idempotency_keys": keys,
            "plan_documents": _count_scoped(connection, PLAN_DOCUMENTS, scope),
            "notebooks": _count_scoped(connection, NOTEBOOKS, scope),
            "lessons": _count_scoped(connection, LESSONS, scope),
            "goals": _count_scoped(connection, GOALS, scope),
            "passages": _count_scoped(connection, PASSAGES, scope),
            "passage_fts": fts,
            "projections": _count_scoped(connection, PROJECTIONS, scope),
            "spend_ledger": _count_scoped(connection, SPEND_LEDGER, scope),
            "journeys": _count_scoped(connection, JOURNEYS, scope),
        }


def _rows(
    connection: Connection, table: Table, *predicates: ColumnElement[bool]
) -> tuple[bytes, ...]:
    """Read rows outside the adapter and serialise each canonically, for a byte comparison.

    Args:
        connection: Read connection.
        table: Table whose rows are read.
        predicates: SQLAlchemy predicates selecting the rows.

    Returns:
        One canonical JSON byte string per row, sorted so row order cannot make two identical
        inventories differ.
    """
    statement = select(table).where(*predicates)
    rows = connection.execute(statement).mappings().all()
    return tuple(sorted(canonical_json_bytes(dict(row)) for row in rows))


def _other_state(engine: Engine) -> dict[str, tuple[bytes, ...]]:
    """Capture every row a journey deletion must not touch, canonically and byte for byte.

    Args:
        engine: This test's engine.

    Returns:
        Canonical row bytes for the shared catalog, the public/owner-scoped rows, another
        owner's journey inventory and the receipts of that other owner.
    """
    with read_transaction(engine) as connection:
        other_run_ids = tuple(
            str(row[0])
            for row in connection.execute(
                select(OPERATION_RUNS.c.run_id).where(
                    OPERATION_RUNS.c.owner_id == OTHER_OWNER,
                    OPERATION_RUNS.c.journey_id == OTHER_JOURNEY,
                )
            ).all()
        )
        key_rows = (
            _rows(
                connection,
                IDEMPOTENCY_KEYS,
                IDEMPOTENCY_KEYS.c.owner_id == OTHER_OWNER,
                IDEMPOTENCY_KEYS.c.run_id.in_(other_run_ids),
            )
            if other_run_ids
            else ()
        )
        return {
            "catalog_entries": _rows(connection, CANONICAL_ENTRIES),
            "catalog_aliases": _rows(connection, CANONICAL_ALIASES),
            "journeys_other": _rows(
                connection,
                JOURNEYS,
                JOURNEYS.c.owner_id == OTHER_OWNER,
                JOURNEYS.c.journey_id == OTHER_JOURNEY,
            ),
            "records_other": _rows(
                connection,
                RECORDS,
                RECORDS.c.owner_id == OTHER_OWNER,
                RECORDS.c.journey_id == OTHER_JOURNEY,
            ),
            "records_public": _rows(
                connection,
                RECORDS,
                RECORDS.c.owner_id == OWNER,
                RECORDS.c.journey_id.is_(None),
            ),
            "events_other": _rows(
                connection,
                EVENTS,
                EVENTS.c.owner_id == OTHER_OWNER,
                EVENTS.c.journey_id == OTHER_JOURNEY,
            ),
            "events_public": _rows(
                connection,
                EVENTS,
                EVENTS.c.owner_id == OWNER,
                EVENTS.c.journey_id.is_(None),
            ),
            "runs_other": _rows(
                connection,
                OPERATION_RUNS,
                OPERATION_RUNS.c.owner_id == OTHER_OWNER,
                OPERATION_RUNS.c.journey_id == OTHER_JOURNEY,
            ),
            "runs_public": _rows(
                connection,
                OPERATION_RUNS,
                OPERATION_RUNS.c.owner_id == OWNER,
                OPERATION_RUNS.c.journey_id.is_(None),
            ),
            "checkpoints_other": _rows(
                connection,
                OPERATION_RUN_CHECKPOINTS,
                OPERATION_RUN_CHECKPOINTS.c.owner_id == OTHER_OWNER,
                OPERATION_RUN_CHECKPOINTS.c.journey_id == OTHER_JOURNEY,
            ),
            "checkpoints_public": _rows(
                connection,
                OPERATION_RUN_CHECKPOINTS,
                OPERATION_RUN_CHECKPOINTS.c.owner_id == OWNER,
                OPERATION_RUN_CHECKPOINTS.c.journey_id.is_(None),
            ),
            "idempotency_other": key_rows,
            "idempotency_public": _rows(
                connection,
                IDEMPOTENCY_KEYS,
                IDEMPOTENCY_KEYS.c.owner_id == OWNER,
                IDEMPOTENCY_KEYS.c.run_id == PUBLIC_RUN,
            ),
            "plan_documents_other": _rows(
                connection,
                PLAN_DOCUMENTS,
                PLAN_DOCUMENTS.c.owner_id == OTHER_OWNER,
                PLAN_DOCUMENTS.c.journey_id == OTHER_JOURNEY,
            ),
            "notebooks_other": _rows(
                connection,
                NOTEBOOKS,
                NOTEBOOKS.c.owner_id == OTHER_OWNER,
                NOTEBOOKS.c.journey_id == OTHER_JOURNEY,
            ),
            "lessons_other": _rows(
                connection,
                LESSONS,
                LESSONS.c.owner_id == OTHER_OWNER,
                LESSONS.c.journey_id == OTHER_JOURNEY,
            ),
            "passages_other": _rows(
                connection,
                PASSAGES,
                PASSAGES.c.owner_id == OTHER_OWNER,
                PASSAGES.c.journey_id == OTHER_JOURNEY,
            ),
            "passages_public": _rows(
                connection,
                PASSAGES,
                PASSAGES.c.owner_id == OWNER,
                PASSAGES.c.journey_id.is_(None),
            ),
            "projections_other": _rows(
                connection,
                PROJECTIONS,
                PROJECTIONS.c.owner_id == OTHER_OWNER,
                PROJECTIONS.c.journey_id == OTHER_JOURNEY,
            ),
            "spend_other": _rows(
                connection,
                SPEND_LEDGER,
                SPEND_LEDGER.c.owner_id == OTHER_OWNER,
                SPEND_LEDGER.c.journey_id == OTHER_JOURNEY,
            ),
            "spend_public": _rows(
                connection,
                SPEND_LEDGER,
                SPEND_LEDGER.c.owner_id == OWNER,
                SPEND_LEDGER.c.journey_id.is_(None),
            ),
            "receipts_other": _rows(
                connection,
                DELETION_RECEIPTS,
                DELETION_RECEIPTS.c.owner_id == OTHER_OWNER,
            ),
        }


def _receipt_rows(engine: Engine, owner_id: str) -> tuple[Mapping[str, object], ...]:
    """Read every stored receipt of one owner, newest first by hash.

    Args:
        engine: This test's engine.
        owner_id: Owner the receipts are scoped to.

    Returns:
        The receipt columns as plain mappings.
    """
    with read_transaction(engine) as connection:
        rows = (
            connection.execute(
                select(DELETION_RECEIPTS)
                .where(DELETION_RECEIPTS.c.owner_id == owner_id)
                .order_by(DELETION_RECEIPTS.c.receipt_hash)
            )
            .mappings()
            .all()
        )
    return tuple(dict(row) for row in rows)


def _projection_rows(engine: Engine, scope: Scope, kind: str) -> tuple[Mapping[str, object], ...]:
    """Read the derived projection rows of one kind and journey, outside the adapter.

    Args:
        engine: This test's engine.
        scope: Owner and journey authorisation.
        kind: Projection family to read.

    Returns:
        The matching rows as plain mappings, or an empty tuple.
    """
    journey_id = scope.journey_id
    assert journey_id is not None, "a projection read is journey-scoped"
    with read_transaction(engine) as connection:
        rows = (
            connection.execute(
                select(PROJECTIONS).where(
                    PROJECTIONS.c.owner_id == scope.owner_id,
                    PROJECTIONS.c.journey_id == journey_id,
                    PROJECTIONS.c.kind == kind,
                )
            )
            .mappings()
            .all()
        )
    return tuple(dict(row) for row in rows)


def _plan_document_rows(engine: Engine, scope: Scope) -> tuple[Mapping[str, object], ...]:
    """Read the stored plan documents of one journey, outside the adapter.

    Args:
        engine: This test's engine.
        scope: Owner and journey authorisation.

    Returns:
        The matching document rows as plain mappings, or an empty tuple.
    """
    journey_id = scope.journey_id
    assert journey_id is not None, "a plan-document read is journey-scoped"
    with read_transaction(engine) as connection:
        rows = (
            connection.execute(
                select(PLAN_DOCUMENTS).where(
                    PLAN_DOCUMENTS.c.owner_id == scope.owner_id,
                    PLAN_DOCUMENTS.c.journey_id == journey_id,
                )
            )
            .mappings()
            .all()
        )
    return tuple(dict(row) for row in rows)


def _stored_citation(engine: Engine) -> Citation | None:
    """Read the citation manifest the journey's lesson row stored, if the row still exists.

    Args:
        engine: This test's engine.

    Returns:
        The one stored citation decoded through its contract model, or `None` when the lesson row
        was removed by the deletion.

    Raises:
        AssertionError: If the lesson row exists but its manifest does not hold exactly one
            citation; the fixture stores the historical citation before deletion.
    """
    with read_transaction(engine) as connection:
        rows = (
            connection.execute(
                select(LESSONS.c.citation_manifest).where(
                    LESSONS.c.activity_id == ACTIVITY, LESSONS.c.version == 1
                )
            )
            .scalars()
            .all()
        )
    if not rows:
        return None
    manifest = cast(list[object], rows[0])
    assert len(manifest) == 1, "the fixture lesson carries exactly one citation"
    return Citation.model_validate(manifest[0])


def _fts_holds(engine: Engine, passage_id: str) -> bool:
    """Report whether the FTS index itself holds a row for one passage identifier.

    Args:
        engine: This test's engine.
        passage_id: `span:<uuid7>` identifier to probe, bypassing the adapter.

    Returns:
        True when the index row exists.
    """
    with read_transaction(engine) as connection:
        row = connection.execute(
            text("SELECT passage_id FROM passage_fts WHERE passage_id = :passage_id"),
            {"passage_id": passage_id},
        ).first()
    return row is not None


def _fts_total(engine: Engine) -> int:
    """Count every row the FTS index holds, bypassing the adapter.

    Args:
        engine: This test's engine.

    Returns:
        The number of `passage_fts` rows.
    """
    with read_transaction(engine) as connection:
        return int(connection.execute(text("SELECT count(*) FROM passage_fts")).scalar_one())


def _count_passages(engine: Engine) -> int:
    """Count every stored passage row, in every scope.

    Args:
        engine: This test's engine.

    Returns:
        The number of `passages` rows.
    """
    with read_transaction(engine) as connection:
        return int(connection.execute(select(func.count()).select_from(PASSAGES)).scalar_one())


def _catalog_counts(engine: Engine) -> tuple[int, int]:
    """Count the shared catalog's entry and alias rows.

    Args:
        engine: This test's engine.

    Returns:
        Entry count and alias count.
    """
    with read_transaction(engine) as connection:
        entries = int(
            connection.execute(select(func.count()).select_from(CANONICAL_ENTRIES)).scalar_one()
        )
        aliases = int(
            connection.execute(select(func.count()).select_from(CANONICAL_ALIASES)).scalar_one()
        )
    return (entries, aliases)


def _serialised(error: RolewardError) -> bytes:
    """Render one failure as the canonical bytes two failures must match to be indistinguishable.

    Args:
        error: Failure a scoped probe raised.

    Returns:
        The canonical JSON of its code, message, details and retryability.
    """
    return canonical_json_bytes(
        {
            "code": error.code.value,
            "message": error.message,
            "details": dict(error.details),
            "retryable": error.retryable,
        }
    )


def _failure_surface(error: RolewardError) -> tuple[int, bytes, dict[str, str]]:
    """Render one typed failure through the API's single failure renderer.

    Args:
        error: Failure to render; its message and details are already safe by construction.

    Returns:
        The HTTP status, the exact response body bytes and the response headers, which is what a
        client observes and what two identical denials must agree on.
    """
    request = Request(dict(_REQUEST_SCOPE))
    response = failure_response(error, request)
    return (response.status_code, cast(bytes, response.body), dict(response.headers))


def _delete(
    engine: Engine, scope: Scope, expected_version: int, deleted_at: datetime
) -> DeletionReceipt:
    """Invoke the runtime deletion over the real SQLite adapter.

    Args:
        engine: This test's engine.
        scope: Owner and journey authorisation.
        expected_version: Version the caller last saw.
        deleted_at: Commit instant supplied by the caller's clock.

    Returns:
        The receipt the adapter wrote.
    """
    store: JourneyDeletionStore = SqliteJourneyDeletionStore(engine)
    return delete_journey(scope, expected_version, store=store, deleted_at=deleted_at)


def test_a_stale_expected_version_is_refused_and_writes_nothing(
    engine: Engine, scenario: Scenario
) -> None:
    """A changed journey is refused as STALE_VERSION naming both versions; every row remains."""
    scope = _scope(OWNER, JOURNEY)
    before = _inventory_counts(engine, scope)
    before_receipts = _receipt_rows(engine, OWNER)
    before_other = _other_state(engine)

    with pytest.raises(ConflictFailure) as caught:
        _delete(engine, scope, expected_version=DRAFT_VERSION, deleted_at=FIXED_TIME)

    assert caught.value.code is ErrorCode.STALE_VERSION
    assert dict(caught.value.details) == {
        "expected_version": DRAFT_VERSION,
        "actual_version": PLAN_VERSION,
    }
    assert caught.value.retryable is True
    assert _inventory_counts(engine, scope) == before
    assert _receipt_rows(engine, OWNER) == before_receipts
    assert _other_state(engine) == before_other
    assert scenario.old_receipt_hash in {str(row["receipt_hash"]) for row in before_receipts}
    # The journey is still readable after the refusal, so the stale answer describes a real row.
    assert SqliteRecordStore(engine).read_journey(scope, JOURNEY).version == PLAN_VERSION


def test_an_injected_failure_part_way_rolls_the_whole_deletion_back(
    engine: Engine, scenario: Scenario
) -> None:
    """A driver refusal after derived families were deleted leaves every row exactly as it was."""
    scope = _scope(OWNER, JOURNEY)
    before = _inventory_counts(engine, scope)
    before_receipts = _receipt_rows(engine, OWNER)
    before_other = _other_state(engine)
    with engine.begin() as connection:
        connection.exec_driver_sql(
            "CREATE TRIGGER trg_i4_deletion_abort BEFORE DELETE ON events BEGIN "
            "SELECT RAISE(ABORT, 'injected deletion failure'); END"
        )
    try:
        with pytest.raises(JourneyDeletionFailure) as caught:
            _delete(engine, scope, expected_version=PLAN_VERSION, deleted_at=FIXED_TIME)
    finally:
        with engine.begin() as connection:
            connection.exec_driver_sql("DROP TRIGGER trg_i4_deletion_abort")

    assert caught.value.code is ErrorCode.INVALID_DOCUMENT
    assert dict(caught.value.details) == {}
    assert _inventory_counts(engine, scope) == before
    assert _receipt_rows(engine, OWNER) == before_receipts
    assert _other_state(engine) == before_other
    assert scenario.old_receipt_hash in {
        str(row["receipt_hash"]) for row in _receipt_rows(engine, OWNER)
    }


def test_the_whole_inventory_is_removed_and_no_retrieval_remains(
    engine: Engine, scenario: Scenario
) -> None:
    """The receipt counts equal the measured rows, every family is empty, and no search matches."""
    scope = _scope(OWNER, JOURNEY)
    before = _inventory_counts(engine, scope)
    index = SqlitePassageIndex(engine, clock=lambda: FIXED_TIME)
    assert index.search(scope, PassageQuery(text=JOURNEY_TERM, limit=MAX_SEARCH)) != ()
    for passage_id in scenario.journey_passage_ids:
        assert _fts_holds(engine, passage_id) is True

    receipt = _delete(engine, scope, expected_version=PLAN_VERSION, deleted_at=FIXED_TIME)

    assert {count.table: count.rows for count in receipt.counts} == before
    assert _inventory_counts(engine, scope) == {name: 0 for name in JOURNEY_DELETION_TABLES}
    assert index.search(scope, PassageQuery(text=JOURNEY_TERM, limit=MAX_SEARCH)) == ()
    assert (
        index.search(_scope(OWNER, None), PassageQuery(text=JOURNEY_TERM, limit=MAX_SEARCH)) == ()
    )
    for passage_id in scenario.journey_passage_ids:
        assert _fts_holds(engine, passage_id) is False
    with pytest.raises(NotFoundFailure):
        index.read(scope, scenario.citation.span_id)
    # No FTS row survives without its passage: the index size equals the surviving rows.
    assert _fts_total(engine) == _count_passages(engine)
    with pytest.raises(NotFoundFailure):
        SqliteRecordStore(engine).read(scope, PLAN, PLAN_VERSION)


@pytest.mark.usefixtures("scenario")
def test_no_readiness_or_export_read_or_row_survives_the_deletion(engine: Engine) -> None:
    """The readiness read and the export's approved-plan read share one missing response."""
    scope = _scope(OWNER, JOURNEY)
    readiness = SqliteReadinessStore(engine)
    records = SqliteRecordStore(engine)
    assert readiness.readiness_records(scope, None).plan.version == PLAN_VERSION
    assert isinstance(records.read(scope, PLAN, PLAN_VERSION).payload, PlanVersion)
    assert _projection_rows(engine, scope, "export")
    assert _plan_document_rows(engine, scope)

    _delete(engine, scope, expected_version=PLAN_VERSION, deleted_at=FIXED_TIME)

    with pytest.raises(NotFoundFailure) as readiness_error:
        readiness.readiness_records(scope, None)
    with pytest.raises(NotFoundFailure) as export_error:
        records.read(scope, PLAN, PLAN_VERSION)

    assert type(readiness_error.value) is NotFoundFailure
    assert type(export_error.value) is NotFoundFailure
    assert _serialised(readiness_error.value) == _serialised(export_error.value)
    assert _projection_rows(engine, scope, "export") == ()
    assert _plan_document_rows(engine, scope) == ()


def test_a_stored_citation_to_a_deleted_passage_reports_unavailable_not_different_text(
    engine: Engine, scenario: Scenario
) -> None:
    """The citation stored in the lesson manifest stops resolving; it is never repointed."""
    scope = _scope(OWNER, JOURNEY)
    stored = _stored_citation(engine)
    assert stored is not None
    assert stored == scenario.citation
    before = citation_availability(
        stored,
        pack=scenario.pack,
        claim_text=CLAIM_TEXT,
        passages={scenario.citation.span_id: scenario.span},
        snapshots={JOURNEY_SOURCE: scenario.snapshot},
        source_texts={JOURNEY_SOURCE: scenario.source_text},
    )
    assert before.outcome is CitationValidationState.VALIDATED
    assert before.addressable is True

    _delete(engine, scope, expected_version=PLAN_VERSION, deleted_at=FIXED_TIME)

    assert _stored_citation(engine) is None
    after = citation_availability(
        stored,
        pack=scenario.pack,
        claim_text=CLAIM_TEXT,
        passages={stored.span_id: scenario.span},
        snapshots={},
        source_texts={},
    )

    assert after.outcome is CitationValidationState.UNAVAILABLE
    assert after.addressable is False
    assert after.citation == stored
    assert after.citation.snapshot_id == stored.snapshot_id
    assert after.citation.span_id == stored.span_id
    assert "deleted" in after.reason or "revoked" in after.reason
    with pytest.raises(NotFoundFailure):
        SqlitePassageIndex(engine).read(scope, stored.span_id)
    with read_transaction(engine) as connection:
        remaining = connection.execute(
            text("SELECT passage_id FROM passages WHERE passage_id = :passage_id"),
            {"passage_id": stored.span_id},
        ).first()
        from_index = connection.execute(
            text("SELECT passage_id FROM passage_fts WHERE passage_id = :passage_id"),
            {"passage_id": stored.span_id},
        ).first()
        source_row = connection.execute(
            text("SELECT record_id FROM records WHERE record_id = :source_id"),
            {"source_id": stored.snapshot_id},
        ).first()
    assert remaining is None
    assert from_index is None
    assert source_row is None


@pytest.mark.usefixtures("scenario")
def test_the_shared_catalog_public_source_and_another_journey_stay_byte_for_byte(
    engine: Engine,
) -> None:
    """Only the deleted journey changes; the catalog, public rows and other journey do not."""
    scope = _scope(OWNER, JOURNEY)
    index = SqlitePassageIndex(engine, clock=lambda: FIXED_TIME)
    before = _other_state(engine)
    before_catalog = _catalog_counts(engine)
    before_public = tuple(
        item.passage_id
        for item in index.search(
            _scope(OWNER, None), PassageQuery(text=PUBLIC_TERM, limit=MAX_SEARCH)
        )
    )
    before_other = tuple(
        item.passage_id
        for item in index.search(
            _scope(OTHER_OWNER, OTHER_JOURNEY), PassageQuery(text=OTHER_TERM, limit=MAX_SEARCH)
        )
    )
    assert before_public and before_other

    _delete(engine, scope, expected_version=PLAN_VERSION, deleted_at=FIXED_TIME)

    assert _other_state(engine) == before
    assert _catalog_counts(engine) == before_catalog
    assert (
        tuple(
            item.passage_id
            for item in index.search(
                _scope(OWNER, None), PassageQuery(text=PUBLIC_TERM, limit=MAX_SEARCH)
            )
        )
        == before_public
    )
    assert (
        tuple(
            item.passage_id
            for item in index.search(
                _scope(OTHER_OWNER, OTHER_JOURNEY), PassageQuery(text=OTHER_TERM, limit=MAX_SEARCH)
            )
        )
        == before_other
    )
    assert isinstance(
        SqliteRecordStore(engine).read(_scope(OWNER, None), PUBLIC_SOURCE).payload,
        CapturedSourceRecord,
    )
    assert isinstance(
        SqliteRecordStore(engine).read(_scope(OTHER_OWNER, OTHER_JOURNEY), OTHER_SOURCE).payload,
        CapturedSourceRecord,
    )


def test_a_second_actor_gets_the_identical_missing_response(
    engine: Engine, scenario: Scenario
) -> None:
    """A second actor cannot tell an existing journey from one that never existed."""
    scope = _scope(OWNER, JOURNEY)
    store = SqliteJourneyDeletionStore(engine)
    before = _inventory_counts(engine, scope)
    before_receipts = _receipt_rows(engine, OWNER)

    # While the journey still exists, the foreign actor's refusal and the unknown-identifier
    # refusal must be the same response, and neither attempt may change a row.
    with pytest.raises(NotFoundFailure) as foreign_before:
        store.delete_journey(_scope(OTHER_OWNER, JOURNEY), PLAN_VERSION, deleted_at=FIXED_TIME)
    with pytest.raises(NotFoundFailure) as missing_before:
        store.delete_journey(
            _scope(OTHER_OWNER, MISSING_JOURNEY), PLAN_VERSION, deleted_at=FIXED_TIME
        )
    assert _failure_surface(foreign_before.value) == _failure_surface(missing_before.value)
    assert _inventory_counts(engine, scope) == before
    assert _receipt_rows(engine, OWNER) == before_receipts
    assert SqliteRecordStore(engine).read_journey(scope, JOURNEY).version == PLAN_VERSION

    _delete(engine, scope, expected_version=PLAN_VERSION, deleted_at=FIXED_TIME)

    with pytest.raises(NotFoundFailure) as foreign_after:
        store.delete_journey(_scope(OTHER_OWNER, JOURNEY), PLAN_VERSION, deleted_at=FIXED_TIME)
    with pytest.raises(NotFoundFailure) as missing_after:
        store.delete_journey(
            _scope(OTHER_OWNER, MISSING_JOURNEY), PLAN_VERSION, deleted_at=FIXED_TIME
        )
    with pytest.raises(NotFoundFailure) as second_attempt:
        store.delete_journey(scope, PLAN_VERSION, deleted_at=FIXED_TIME)

    surfaces = (
        _failure_surface(foreign_before.value),
        _failure_surface(missing_before.value),
        _failure_surface(foreign_after.value),
        _failure_surface(missing_after.value),
        _failure_surface(second_attempt.value),
    )
    assert surfaces[0] == surfaces[1] == surfaces[2] == surfaces[3] == surfaces[4]
    status, body, headers = surfaces[0]
    assert status == 404
    assert body == surfaces[1][1]
    assert headers == surfaces[1][2]
    assert _receipt_rows(engine, OTHER_OWNER) == ()
    assert scenario.old_receipt_hash in {
        str(row["receipt_hash"]) for row in _receipt_rows(engine, OWNER)
    }


def test_the_receipt_counts_a_hash_and_owner_scope_survive_without_private_content(
    engine: Engine, scenario: Scenario
) -> None:
    """The persisted receipt states measured counts, verifies its hash and repeats no content."""
    scope = _scope(OWNER, JOURNEY)
    before = _inventory_counts(engine, scope)
    receipt = _delete(engine, scope, expected_version=PLAN_VERSION, deleted_at=FIXED_TIME)
    rows = _receipt_rows(engine, OWNER)
    new_rows = [row for row in rows if row["receipt_hash"] == receipt.receipt_hash]

    assert len(new_rows) == 1
    assert len(rows) == 2, "the receipt written before this deletion is not deleted either"
    row = new_rows[0]
    assert row["owner_id"] == OWNER
    assert row["target"] == DeletionTarget.JOURNEY.value
    assert row["journey_id"] == JOURNEY
    assert row["deleted_at"] == FIXED_TIMESTAMP
    assert receipt.journey_id == JOURNEY
    counts = tuple(
        DeletionCount.model_validate(entry) for entry in cast(list[object], row["counts"])
    )
    assert {count.table: count.rows for count in counts} == before
    assert tuple(count.table for count in counts) == JOURNEY_DELETION_TABLES
    rebuilt = DeletionReceipt.build(
        target=DeletionTarget.JOURNEY,
        journey_id=JOURNEY,
        counts=counts,
        deleted_at=datetime.fromisoformat(str(row["deleted_at"])),
    )
    assert rebuilt.receipt_hash == row["receipt_hash"] == receipt.receipt_hash
    assert len(str(row["receipt_hash"])) == 64
    assert _receipt_rows(engine, OTHER_OWNER) == ()

    receipt_text = b"\n".join(canonical_json_bytes(dict(item)) for item in rows).decode("utf-8")
    for private in (
        JOURNEY_TITLE,
        PLAN_MARKDOWN,
        LESSON_BODY,
        JOURNEY_TEXT,
        PUBLIC_TEXT,
        OTHER_TEXT,
        CLAIM_TEXT,
        JOURNEY_LOCATOR,
        REQUIREMENT,
    ):
        assert private not in receipt_text
    assert scenario.old_receipt_hash in {str(item["receipt_hash"]) for item in rows}


def test_the_runtime_refuses_an_owner_scoped_or_ill_formed_request() -> None:
    """A request that cannot describe a journey deletion never reaches the storage port."""
    counts: dict[str, int] = {name: 0 for name in JOURNEY_DELETION_TABLES}
    counts["journeys"] = 1
    valid = DeletionReceipt.build(
        target=DeletionTarget.JOURNEY,
        journey_id=JOURNEY,
        counts=receipt_counts(counts),
        deleted_at=FIXED_TIME,
    )
    store = _RecordingDeletionStore(valid)
    port: JourneyDeletionStore = store

    with pytest.raises(ValueError):
        delete_journey(_scope(OWNER, None), PLAN_VERSION, store=port, deleted_at=FIXED_TIME)
    with pytest.raises(ValueError):
        delete_journey(_scope(OWNER, JOURNEY), 0, store=port, deleted_at=FIXED_TIME)
    with pytest.raises(ValueError):
        delete_journey(
            _scope(OWNER, JOURNEY),
            PLAN_VERSION,
            store=port,
            deleted_at=datetime(2026, 12, 9, 9, 30),
        )
    assert store.calls == ()

    wrong_journey = DeletionReceipt.build(
        target=DeletionTarget.JOURNEY,
        journey_id=OTHER_JOURNEY,
        counts=receipt_counts(counts),
        deleted_at=FIXED_TIME,
    )
    mismatched = _RecordingDeletionStore(wrong_journey)
    with pytest.raises(ValidationFailure) as caught:
        delete_journey(
            _scope(OWNER, JOURNEY),
            PLAN_VERSION,
            store=mismatched,
            deleted_at=FIXED_TIME,
        )
    assert caught.value.code is ErrorCode.INVALID_DOCUMENT
    assert dict(caught.value.details) == {"field": "deletion_receipt"}
    assert len(mismatched.calls) == 1


def test_the_runtime_module_is_pure_and_engine_only() -> None:
    """The runtime imports no adapter, transport or clock and calls no impure function."""
    source = DELETION_MODULE_PATH.read_text(encoding="utf-8")
    tree = ast.parse(source)
    imports = _imported_modules(tree)
    calls = _called_names(tree)

    assert "roleward.adapters" not in " ".join(imports)
    for module in imports:
        root = module.split(".", 1)[0]
        assert root not in FORBIDDEN_IMPORT_ROOTS
        assert not (root == "roleward" and not module.startswith("roleward.engine"))
    assert calls & FORBIDDEN_CALLS == frozenset()
    assert "import sqlalchemy" not in source
    assert "import fastapi" not in source


def _imported_modules(tree: ast.Module) -> tuple[str, ...]:
    """Collect every module name one parsed runtime module imports.

    Args:
        tree: Parsed module.

    Returns:
        Absolute module names, plus the roots of plain `import` statements.
    """
    modules: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            modules.append(node.module)
    return tuple(modules)


def _called_names(tree: ast.Module) -> frozenset[str]:
    """Collect the function names a parsed runtime module calls.

    Args:
        tree: Parsed module.

    Returns:
        Called attribute names and plain function names, so a clock or print call is detectable.
    """
    names: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if isinstance(node.func, ast.Attribute):
            names.add(node.func.attr)
        elif isinstance(node.func, ast.Name):
            names.add(node.func.id)
    return frozenset(names)
