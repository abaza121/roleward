"""I4.09: local account deletion across every journey, credential, session and receipt (D-22).

Each test pins one clause of the delivery card.

* **One transaction over every journey.** A failure injected after the journeys and their derived
  families were removed rolls the whole transaction back; every row, the credential, the sessions
  and the prior receipts are exactly as they were.
* **Expected account version.** A stale account generation raises `STALE_VERSION` naming both
  versions, writes no receipt and removes nothing.
* **Nothing survives.** After deletion no journey of the account exists, no passage search
  returns its journey content, no `passage_fts` row of a deleted passage survives, readiness and
  the export's approved-plan read return the identical missing response, and the session token
  no longer authenticates. A fresh engine on the same file observes the same result.
* **Shared state is untouched.** The shared catalog, the account's journey-less public source and
  another account's whole inventory are byte-for-byte identical, before and after.
* **A foreign actor is refused identically.** An owner with no account, a missing owner and a second
  deletion of the same account produce the identical missing response, so absence is not an oracle.
* **The receipt is evidence, not content.** The account receipt states the measured count of every
  inventory family and a hash over those contents, carries no private title, plan, lesson, source or
  locator text, and stays readable because the `owners` anchor it is scoped to is deliberately kept.
* **The runtime is a thin, pure seam.** It refuses a journey-scoped request, a non-positive version
  and a naive instant without calling storage, and it rejects a receipt that does not describe the
  requested account deletion.

Everything is synthetic and offline. The database is a real migrated SQLite file copied from the
session template, so WAL, foreign keys, the busy timeout and the FTS5 triggers behave exactly as the
demo deployment does. No model is constructed and the suite's network guard blocks any attempt to
reach one.
"""

from __future__ import annotations

import ast
import json
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Final, cast

import pytest
import sqlalchemy as sa
from sqlalchemy import ColumnElement, Connection, Engine, Table, func, insert, select, text
from starlette.requests import Request

from roleward.adapters.persistence.deletion import (
    AccountDeletionFailure,
    SqliteJourneyDeletionStore,
)
from roleward.adapters.persistence.passages import SqlitePassageIndex
from roleward.adapters.persistence.projections import SqliteReadinessStore
from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.journal import NewEvent, append
from roleward.adapters.persistence.sqlite.metadata import (
    ACCOUNTS,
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
    SESSIONS,
    SKILL_PROFILES,
    SPEND_LEDGER,
)
from roleward.adapters.persistence.sqlite.store import (
    SqliteRecordStore,
    read_transaction,
    write_transaction,
)
from roleward.api.auth import AuthService, SignInThrottle, hash_session_token
from roleward.api.errors import failure_response
from roleward.engine.contracts.base import content_hash_of
from roleward.engine.contracts.deletion import DeletionCount, DeletionReceipt, DeletionTarget
from roleward.engine.contracts.enums import ErrorCode, SkillState
from roleward.engine.contracts.envelope import RecordVersion
from roleward.engine.contracts.evidence import EVIDENCE_POLICY_VERSION
from roleward.engine.contracts.knowledge import KnowledgeStatus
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
    ACCOUNT_DELETION_TABLES,
    AccountDeletionStore,
    account_receipt_counts,
    delete_account,
)
from roleward.engine.runtime.errors import RolewardError, ValidationFailure
from roleward.engine.runtime.evidence import SkillStateProjection
from roleward.engine.runtime.input_text import NormalisedText
from roleward.engine.runtime.projection import JourneyMilestone

#: The account under deletion, a second account that must stay byte for byte and one with no data.
OWNER: Final[str] = "owner:i4-account"
OTHER_OWNER: Final[str] = "owner:i4-account-other"
STRANGER_OWNER: Final[str] = "owner:i4-account-stranger"
MISSING_OWNER: Final[str] = "owner:i4-account-missing"

#: Two journeys of the account and one of the other account.
JOURNEY_ALPHA: Final[str] = "journey:0190f3a0-1000-7000-8000-00000000a001"
JOURNEY_BETA: Final[str] = "journey:0190f3a0-1000-7000-8000-00000000a002"
JOURNEY_OTHER: Final[str] = "journey:0190f3a0-1000-7000-8000-00000000a003"

#: The account generation is the highest journey version: beta is still at one, alpha is at two.
ALPHA_VERSION: Final[int] = 2
BETA_VERSION: Final[int] = 1
ACCOUNT_GENERATION: Final[int] = 2
STALE_GENERATION: Final[int] = 1

#: Plan, activity, pack and objective identities per journey.
PLAN_ALPHA: Final[str] = "plan:0190f3a0-1000-7000-8000-00000000b001"
PLAN_BETA: Final[str] = "plan:0190f3a0-1000-7000-8000-00000000b002"
PLAN_OTHER: Final[str] = "plan:0190f3a0-1000-7000-8000-00000000b003"
ACTIVITY_ALPHA: Final[str] = "activity:0190f3a0-1000-7000-8000-00000000c001"
ACTIVITY_BETA: Final[str] = "activity:0190f3a0-1000-7000-8000-00000000c002"
ACTIVITY_OTHER: Final[str] = "activity:0190f3a0-1000-7000-8000-00000000c003"
PACK_ALPHA: Final[str] = "pack:0190f3a0-1000-7000-8000-00000000d001"
PACK_BETA: Final[str] = "pack:0190f3a0-1000-7000-8000-00000000d002"
PACK_OTHER: Final[str] = "pack:0190f3a0-1000-7000-8000-00000000d003"
OBJECTIVE: Final[str] = "objective:i4-account-idempotency"

#: Captured sources: two journey-private texts, one account-scoped public source and another owner.
SOURCE_ALPHA: Final[str] = "source:0190f3a0-1000-7000-8000-00000000e001"
SOURCE_BETA: Final[str] = "source:0190f3a0-1000-7000-8000-00000000e002"
SOURCE_PUBLIC: Final[str] = "source:0190f3a0-1000-7000-8000-00000000e003"
SOURCE_OTHER: Final[str] = "source:0190f3a0-1000-7000-8000-00000000e004"

#: Requirement and run identities, including one journey-less run of the account.
REQUIREMENT_ALPHA: Final[str] = "requirement:0190f3a0-1000-7000-8000-00000000f001"
REQUIREMENT_BETA: Final[str] = "requirement:0190f3a0-1000-7000-8000-00000000f002"
RUN_ALPHA: Final[str] = "run:0190f3a0-1000-7000-8000-000000011001"
RUN_BETA: Final[str] = "run:0190f3a0-1000-7000-8000-000000011002"
RUN_OTHER: Final[str] = "run:0190f3a0-1000-7000-8000-000000011003"
RUN_PUBLIC: Final[str] = "run:0190f3a0-1000-7000-8000-000000011004"

#: Journal event identities per journey and the journey-less public event.
EVENT_ALPHA: Final[str] = "event:0190f3a0-1000-7000-8000-000000012001"
EVENT_BETA: Final[str] = "event:0190f3a0-1000-7000-8000-000000012002"
EVENT_OTHER: Final[str] = "event:0190f3a0-1000-7000-8000-000000012003"
EVENT_PUBLIC: Final[str] = "event:0190f3a0-1000-7000-8000-000000012004"

#: One session identifier for each account, plus a second session of the account under deletion.
SESSION_ALPHA: Final[str] = "session:0190f3a0-1000-7000-8000-000000013001"
SESSION_BETA: Final[str] = "session:0190f3a0-1000-7000-8000-000000013002"
SESSION_OTHER: Final[str] = "session:0190f3a0-1000-7000-8000-000000013003"
TOKEN_ALPHA: Final[str] = "synthetic-account-deletion-token-alpha"
TOKEN_BETA: Final[str] = "synthetic-account-deletion-token-beta"
TOKEN_OTHER: Final[str] = "synthetic-account-deletion-token-other"
CSRF_ALPHA: Final[str] = "synthetic-account-deletion-csrf-alpha"

#: Synthetic addresses; `example.test` is reserved and never a real person's address.
EMAIL_ALPHA: Final[str] = "account@example.test"
EMAIL_OTHER: Final[str] = "other@example.test"

#: Fixed instants, so a receipt and every stored column are reproducible across a rerun.
FIXED_TIME: Final[datetime] = datetime(2026, 12, 10, 9, 30, tzinfo=UTC)
FIXED_TIMESTAMP: Final[str] = FIXED_TIME.isoformat()
SESSION_EXPIRY: Final[datetime] = FIXED_TIME + timedelta(hours=12)
SESSION_EXPIRY_TEXT: Final[str] = SESSION_EXPIRY.isoformat()
OLD_RECEIPT_TIME: Final[datetime] = datetime(2026, 12, 1, 9, 30, tzinfo=UTC)

#: The maximum passage search limit, so every fixture passage of one scope is returned.
MAX_SEARCH: Final[int] = 50

#: Terms only one synthetic source contains, so a scope-filtered search is meaningful.
ALPHA_TERM: Final[str] = "zephyrquokka"
BETA_TERM: Final[str] = "auroracapybara"
PUBLIC_TERM: Final[str] = "publicbarracuda"
OTHER_TERM: Final[str] = "othermandrill"

#: The synthetic texts, each under the chunk budget so a source is one passage.
ALPHA_TEXT: Final[str] = (
    "Zephyrquokka passage: an idempotency key must be stored before the effect it guards."
)
BETA_TEXT: Final[str] = "Auroracapybara note: a replay returns the receipt of its first attempt."
PUBLIC_TEXT: Final[str] = "Publicbarracuda reference: HTTP methods may be safe or idempotent."
OTHER_TEXT: Final[str] = (
    "Othermandrill note: a pagination cursor rarely survives a concurrent write."
)

#: Private strings that must never reach the account receipt.
ACCOUNT_PRIVATE_TEXT: Final[str] = "Synthetic account private title that no receipt may repeat"
PLAN_MARKDOWN: Final[str] = "# Private plan markdown the account receipt must never repeat"
LESSON_BODY: Final[str] = "Lesson body naming the zephyrquokka passage it cites."
PRIVATE_LOCATOR: Final[str] = "private://synthetic/i4-account/job-text.txt"

#: The engine module this card extends, read for its purity and boundary assertions.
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
    "path": "/api/v1/account",
    "headers": [],
    "state": {"request_id": "request:i4-account-fixed"},
}


@dataclass(frozen=True, slots=True)
class Scenario:
    """The captured passages and public values the deletion is proved against.

    Attributes:
        alpha_passage_ids: Passage identifiers the alpha journey source produced.
        beta_passage_ids: Passage identifiers the beta journey source produced.
        public_passage_ids: Passage identifiers the account's journey-less public source produced.
        other_passage_ids: Passage identifiers of the other account's journey source.
        old_receipt_hash: Hash of the account's receipt seeded before this deletion.
        other_receipt_hash: Hash of the other account's receipt, which must stay.
    """

    alpha_passage_ids: tuple[str, ...]
    beta_passage_ids: tuple[str, ...]
    public_passage_ids: tuple[str, ...]
    other_passage_ids: tuple[str, ...]
    old_receipt_hash: str
    other_receipt_hash: str


@dataclass(frozen=True, slots=True)
class _RecordingAccountDeletionStore:
    """An `AccountDeletionStore` that records calls and returns one fixed receipt.

    Attributes:
        receipt: Receipt every call returns.
        calls: Scope, version and instant of each call, so a test can prove a refusal never
            reached storage.
    """

    receipt: DeletionReceipt
    calls: tuple[tuple[Scope, int, datetime], ...] = ()

    def delete_account(
        self, scope: Scope, expected_version: RecordVersion, *, deleted_at: datetime
    ) -> DeletionReceipt:
        """Record one call and return the fixed receipt.

        Args:
            scope: Authorisation the runtime passed.
            expected_version: Account generation the runtime passed.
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
    """Seed the account, its two journeys and every inventory family they own.

    Args:
        engine: This test's engine.

    Returns:
        The captured passage identifiers and the seeded receipt hashes.
    """
    return _seed(engine)


def _scope(owner_id: str, journey_id: str | None) -> Scope:
    """Build one authorisation scope for a synthetic principal.

    Args:
        owner_id: Owner the caller is authorised for.
        journey_id: Journey the caller is authorised for, or `None` for an owner scope.

    Returns:
        The scope every adapter method takes first.
    """
    return Scope(owner_id=owner_id, journey_id=journey_id)


def _plan(
    plan_id: str,
    activity_id: str,
    version: int,
    *,
    approval_state: PlanApprovalState = PlanApprovalState.APPROVED,
) -> PlanVersion:
    """Build one synthetic plan for a journey.

    Args:
        plan_id: `plan:<uuid7>` identifier the payload declares.
        activity_id: Activity identifier inside the one week.
        version: Record version the payload declares.
        approval_state: Whether this version is a draft or the approved plan.

    Returns:
        A valid plan with one activity that advances the synthetic objective.
    """
    return PlanVersion(
        id=plan_id,
        version=version,
        approval_state=approval_state,
        input_versions=(PlanInputVersion(kind=PlanInputKind.CONSTRAINTS, version=1),),
        objective_ids=(OBJECTIVE,),
        weeks=(
            PlanWeek(
                week=1,
                activities=(
                    Activity(
                        id=activity_id,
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


def _requirement(requirement_id: str, source_id: str, text: str) -> Requirement:
    """Build one synthetic requirement record of a journey snapshot.

    Args:
        requirement_id: `requirement:<uuid7>` identifier.
        source_id: Source snapshot the requirement was inferred from.
        text: Requirement wording.

    Returns:
        The requirement document the record store commits.
    """
    return Requirement(
        id=requirement_id,
        snapshot_id=source_id,
        text=text,
        priority=RequirementPriority.ESSENTIAL,
        basis=RequirementBasis.INFERRED,
        mapped_skill_ids=("skill:i4-account-idempotency",),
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
            PRIVATE_LOCATOR
            if visibility is SourceVisibility.JOURNEY_PRIVATE
            else f"public://{source_id}"
        ),
        access_state=SourceAccessState.AVAILABLE,
        reuse_policy=SourceReusePolicy.PERMITTED,
        extraction_status="indexed",
        content_hash=normalised.content_hash,
        fetched_at=FIXED_TIME,
        applicability="synthetic I4 account fixture",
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
        scope: Owner and journey the event is scoped to, or the owner scope for a public event.
        event: Event identifier, milestone and payload.
        occurred_at: Instant the event records.
    """
    with write_transaction(engine) as connection:
        append(connection, scope, event, occurred_at=occurred_at)


def _insert_owner_and_account(
    engine: Engine, owner_id: str, *, email: str, created_at: datetime = FIXED_TIME
) -> None:
    """Insert one owner anchor and its credential row.

    Args:
        engine: This test's engine.
        owner_id: Principal identifier to insert.
        email: Synthetic address the credential signs in with.
        created_at: Instant both rows record.
    """
    with write_transaction(engine) as connection:
        connection.execute(
            sa.insert(OWNERS).values(owner_id=owner_id, created_at=created_at.isoformat())
        )
        connection.execute(
            sa.insert(ACCOUNTS).values(
                owner_id=owner_id,
                email=email,
                password_hash="synthetic-not-a-password-hash",
                created_at=created_at.isoformat(),
            )
        )


def _insert_session(
    engine: Engine, session_id: str, owner_id: str, token: str, csrf_token: str
) -> None:
    """Insert one live synthetic server-side session for an account.

    Args:
        engine: This test's engine.
        session_id: `session:<uuid7>` identifier.
        owner_id: Account the session authenticates.
        token: Opaque cookie token; only its SHA-256 is stored.
        csrf_token: Token an unsafe request must echo.
    """
    with write_transaction(engine) as connection:
        connection.execute(
            sa.insert(SESSIONS).values(
                session_id=session_id,
                owner_id=owner_id,
                token_hash=hash_session_token(token),
                csrf_token=csrf_token,
                issued_at=FIXED_TIMESTAMP,
                expires_at=SESSION_EXPIRY_TEXT,
            )
        )


def _insert_journey(
    engine: Engine,
    *,
    journey_id: str,
    owner_id: str,
    title: str,
    version: int,
    plan_id: str,
    snapshot_id: str,
    status: str = "active",
) -> None:
    """Insert one synthetic journey projection row.

    Args:
        engine: This test's engine.
        journey_id: Journey identifier.
        owner_id: Owner the journey belongs to.
        title: Synthetic display title.
        version: Optimistic version the row reports.
        plan_id: Active approved plan identifier.
        snapshot_id: Job source snapshot the journey is scoped to.
        status: Journey status; only one `active` row may exist per owner.
    """
    with write_transaction(engine) as connection:
        connection.execute(
            sa.insert(JOURNEYS).values(
                journey_id=journey_id,
                owner_id=owner_id,
                mode="career_transition",
                status=status,
                title=title,
                target_date=None,
                hours_per_week=6,
                capacity_minutes=[360, 360],
                updated_at=FIXED_TIMESTAMP,
                version=version,
                active_plan_id=plan_id,
                active_plan_version=version,
                profile_version=1,
                job_snapshot_id=snapshot_id,
            )
        )


def _insert_plan_document(
    engine: Engine, plan_id: str, owner_id: str, journey_id: str, version: int
) -> None:
    """Insert one stored eight-section plan document for a synthetic plan version.

    Args:
        engine: This test's engine.
        plan_id: Plan identifier the document projects.
        owner_id: Owner the document is scoped to.
        journey_id: Journey the document is scoped to.
        version: Exact plan version the document projects.
    """
    with write_transaction(engine) as connection:
        connection.execute(
            insert(PLAN_DOCUMENTS).values(
                plan_id=plan_id,
                version=version,
                owner_id=owner_id,
                journey_id=journey_id,
                markdown=PLAN_MARKDOWN,
                sections=[],
                appendices=[],
                narratives=[],
                content_hash=content_hash_of(PLAN_MARKDOWN),
                created_at=FIXED_TIMESTAMP,
            )
        )


def _insert_notebook(
    engine: Engine, owner_id: str, journey_id: str, plan_id: str, version: int
) -> None:
    """Insert the one notebook row of one synthetic journey.

    Args:
        engine: This test's engine.
        owner_id: Owner the notebook is scoped to.
        journey_id: Journey the notebook belongs to.
        plan_id: Selected plan identifier.
        version: Selected plan version.
    """
    with write_transaction(engine) as connection:
        connection.execute(
            insert(NOTEBOOKS).values(
                journey_id=journey_id,
                owner_id=owner_id,
                plan_id=plan_id,
                plan_version=version,
                selected_snapshot_ids=[],
                excluded_snapshot_ids=[],
                active_packs=[],
                note_ids=[],
                version=1,
                updated_at=FIXED_TIMESTAMP,
            )
        )


def _insert_lesson(
    engine: Engine,
    *,
    owner_id: str,
    journey_id: str,
    activity_id: str,
    pack_id: str,
    body: str,
) -> None:
    """Insert one frozen lesson row without a citation manifest.

    Args:
        engine: This test's engine.
        owner_id: Owner the lesson is scoped to.
        journey_id: Journey the lesson belongs to.
        activity_id: Activity the lesson freezes.
        pack_id: Source pack the lesson was materialised from.
        body: Synthetic lesson body.
    """
    with write_transaction(engine) as connection:
        connection.execute(
            insert(LESSONS).values(
                activity_id=activity_id,
                version=1,
                owner_id=owner_id,
                journey_id=journey_id,
                pack_id=pack_id,
                pack_version=1,
                objective_id=OBJECTIVE,
                objective_version=1,
                rubric_id="rubric:i4-account-idempotency",
                rubric_version="1",
                body=body,
                exercise="Store a request key before its effect.",
                citation_manifest=[],
                content_hash=content_hash_of(body),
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
        content_hash: Exact hash to store, or `None` to hash the payload as canonical JSON.
    """
    with write_transaction(engine) as connection:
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
    with write_transaction(engine) as connection:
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
    with write_transaction(engine) as connection:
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
    with write_transaction(engine) as connection:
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
    with write_transaction(engine) as connection:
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
    with write_transaction(engine) as connection:
        connection.execute(
            insert(CANONICAL_ENTRIES).values(
                canonical_id="skill:i4-account-idempotency",
                catalog_version=1,
                kind="skill",
                label="API idempotency",
                definition="Storing a request key before the effect it guards.",
                status="accepted",
                provenance={"note": "synthetic I4 account fixture"},
                created_at=FIXED_TIMESTAMP,
                reviewed_at=FIXED_TIMESTAMP,
            )
        )
        connection.execute(
            insert(CANONICAL_ALIASES).values(
                alias="api idempotency",
                canonical_id="skill:i4-account-idempotency",
                catalog_version=1,
                status="approved",
                note=None,
                created_at=FIXED_TIMESTAMP,
            )
        )


def _insert_receipt(engine: Engine, owner_id: str, receipt: DeletionReceipt) -> None:
    """Insert one already-valid receipt row, as a receipt written before this deletion.

    Args:
        engine: This test's engine.
        owner_id: Owner the receipt is scoped to.
        receipt: Contract-valid receipt whose hash and counts are stored unchanged.
    """
    with write_transaction(engine) as connection:
        connection.execute(
            insert(DELETION_RECEIPTS).values(
                owner_id=owner_id,
                receipt_hash=receipt.receipt_hash,
                target=receipt.target.value,
                journey_id=receipt.journey_id,
                counts=[count.model_dump(mode="json") for count in receipt.counts],
                deleted_at=receipt.deleted_at.isoformat(),
            )
        )


def _seed(engine: Engine) -> Scenario:
    """Seed the account, its two journeys, every derived family, the catalog and receipts.

    Args:
        engine: This test's engine.

    Returns:
        The passage identifiers and receipt hashes a probe needs before and after deletion.

    Notes:
        Sources are stored through the record store and passages through the real rebuild, so the
        row set has the same scope columns, hashes and trigger-maintained index rows the application
        writes. Every other row is inserted with an explicit column list.
    """
    _insert_owner_and_account(engine, OWNER, email=EMAIL_ALPHA)
    _insert_owner_and_account(engine, OTHER_OWNER, email=EMAIL_OTHER)
    # The stranger anchor exists but holds no credential row: an account with no data to delete.
    with write_transaction(engine) as connection:
        connection.execute(
            sa.insert(OWNERS).values(owner_id=STRANGER_OWNER, created_at=FIXED_TIMESTAMP)
        )
    _insert_session(engine, SESSION_ALPHA, OWNER, TOKEN_ALPHA, CSRF_ALPHA)
    # A second session of the same account proves every session is removed, not just the current.
    _insert_session(engine, SESSION_BETA, OWNER, TOKEN_BETA, "synthetic-account-deletion-csrf-beta")
    _insert_session(
        engine, SESSION_OTHER, OTHER_OWNER, TOKEN_OTHER, "synthetic-account-deletion-csrf-other"
    )
    _insert_journey(
        engine,
        journey_id=JOURNEY_ALPHA,
        owner_id=OWNER,
        title=ACCOUNT_PRIVATE_TEXT,
        version=ALPHA_VERSION,
        plan_id=PLAN_ALPHA,
        snapshot_id=SOURCE_ALPHA,
    )
    _insert_journey(
        engine,
        journey_id=JOURNEY_BETA,
        owner_id=OWNER,
        title="Synthetic account beta journey title",
        version=BETA_VERSION,
        plan_id=PLAN_BETA,
        snapshot_id=SOURCE_BETA,
        status="paused",
    )
    _insert_journey(
        engine,
        journey_id=JOURNEY_OTHER,
        owner_id=OTHER_OWNER,
        title="Synthetic other account journey title",
        version=1,
        plan_id=PLAN_OTHER,
        snapshot_id=SOURCE_OTHER,
    )

    records = SqliteRecordStore(engine)
    alpha_scope = _scope(OWNER, JOURNEY_ALPHA)
    beta_scope = _scope(OWNER, JOURNEY_BETA)
    other_scope = _scope(OTHER_OWNER, JOURNEY_OTHER)
    records.put(
        alpha_scope,
        PLAN_ALPHA,
        _plan(PLAN_ALPHA, ACTIVITY_ALPHA, 1, approval_state=PlanApprovalState.PROPOSED),
        created_at=FIXED_TIME,
        expected_version=None,
    )
    records.put(
        alpha_scope,
        PLAN_ALPHA,
        _plan(PLAN_ALPHA, ACTIVITY_ALPHA, ALPHA_VERSION),
        created_at=FIXED_TIME,
        expected_version=1,
    )
    records.put(
        beta_scope,
        PLAN_BETA,
        _plan(PLAN_BETA, ACTIVITY_BETA, BETA_VERSION),
        created_at=FIXED_TIME,
        expected_version=None,
    )
    records.put(
        other_scope,
        PLAN_OTHER,
        _plan(PLAN_OTHER, ACTIVITY_OTHER, 1),
        created_at=FIXED_TIME,
        expected_version=None,
    )
    records.put(
        alpha_scope,
        REQUIREMENT_ALPHA,
        _requirement(REQUIREMENT_ALPHA, SOURCE_ALPHA, "Store a request key before its effect."),
        created_at=FIXED_TIME,
        expected_version=None,
    )
    records.put(
        beta_scope,
        REQUIREMENT_BETA,
        _requirement(REQUIREMENT_BETA, SOURCE_BETA, "Replay returns the first receipt."),
        created_at=FIXED_TIME,
        expected_version=None,
    )

    _store_source(
        records, alpha_scope, SOURCE_ALPHA, ALPHA_TEXT, visibility=SourceVisibility.JOURNEY_PRIVATE
    )
    _store_source(
        records, beta_scope, SOURCE_BETA, BETA_TEXT, visibility=SourceVisibility.JOURNEY_PRIVATE
    )
    _store_source(
        records, _scope(OWNER, None), SOURCE_PUBLIC, PUBLIC_TEXT, visibility=SourceVisibility.SHARED
    )
    _store_source(
        records, other_scope, SOURCE_OTHER, OTHER_TEXT, visibility=SourceVisibility.JOURNEY_PRIVATE
    )

    index = SqlitePassageIndex(engine, clock=lambda: FIXED_TIME)
    index.rebuild(alpha_scope)
    index.rebuild(beta_scope)
    index.rebuild(_scope(OWNER, None))
    index.rebuild(other_scope)
    alpha_passages = index.search(alpha_scope, PassageQuery(text=ALPHA_TERM, limit=MAX_SEARCH))
    beta_passages = index.search(beta_scope, PassageQuery(text=BETA_TERM, limit=MAX_SEARCH))
    public_passages = index.search(
        _scope(OWNER, None), PassageQuery(text=PUBLIC_TERM, limit=MAX_SEARCH)
    )
    other_passages = index.search(other_scope, PassageQuery(text=OTHER_TERM, limit=MAX_SEARCH))
    assert alpha_passages and beta_passages and public_passages and other_passages
    alpha_passage_ids = tuple(item.passage_id for item in alpha_passages)
    beta_passage_ids = tuple(item.passage_id for item in beta_passages)
    public_passage_ids = tuple(item.passage_id for item in public_passages)
    other_passage_ids = tuple(item.passage_id for item in other_passages)

    _insert_plan_document(engine, PLAN_ALPHA, OWNER, JOURNEY_ALPHA, ALPHA_VERSION)
    _insert_plan_document(engine, PLAN_BETA, OWNER, JOURNEY_BETA, BETA_VERSION)
    _insert_plan_document(engine, PLAN_OTHER, OTHER_OWNER, JOURNEY_OTHER, 1)
    _insert_notebook(engine, OWNER, JOURNEY_ALPHA, PLAN_ALPHA, ALPHA_VERSION)
    _insert_notebook(engine, OWNER, JOURNEY_BETA, PLAN_BETA, BETA_VERSION)
    _insert_notebook(engine, OTHER_OWNER, JOURNEY_OTHER, PLAN_OTHER, 1)
    _insert_lesson(
        engine,
        owner_id=OWNER,
        journey_id=JOURNEY_ALPHA,
        activity_id=ACTIVITY_ALPHA,
        pack_id=PACK_ALPHA,
        body=LESSON_BODY,
    )
    _insert_lesson(
        engine,
        owner_id=OWNER,
        journey_id=JOURNEY_BETA,
        activity_id=ACTIVITY_BETA,
        pack_id=PACK_BETA,
        body="Synthetic beta lesson body.",
    )
    _insert_lesson(
        engine,
        owner_id=OTHER_OWNER,
        journey_id=JOURNEY_OTHER,
        activity_id=ACTIVITY_OTHER,
        pack_id=PACK_OTHER,
        body="Synthetic other lesson body.",
    )
    skill_projection = SkillStateProjection(
        skill_id="skill:i4-account-idempotency",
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
        journey_id=JOURNEY_ALPHA,
        kind="skill_state",
        key=json.dumps(
            {"scope": "http-api:apply", "skill_id": "skill:i4-account-idempotency"},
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
        journey_id=JOURNEY_ALPHA,
        kind="readiness",
        key=f"{PLAN_ALPHA}@{ALPHA_VERSION}",
        payload={"plan_id": PLAN_ALPHA, "plan_version": ALPHA_VERSION},
    )
    _insert_projection(
        engine,
        owner_id=OWNER,
        journey_id=JOURNEY_ALPHA,
        kind="export",
        key=f"{PLAN_ALPHA}@{ALPHA_VERSION}",
        payload={"plan_id": PLAN_ALPHA, "plan_version": ALPHA_VERSION, "artifact": "obsidian"},
    )
    _insert_projection(
        engine,
        owner_id=OWNER,
        journey_id=JOURNEY_BETA,
        kind="readiness",
        key=f"{PLAN_BETA}@{BETA_VERSION}",
        payload={"plan_id": PLAN_BETA, "plan_version": BETA_VERSION},
    )
    _insert_projection(
        engine,
        owner_id=OWNER,
        journey_id=JOURNEY_BETA,
        kind="export",
        key=f"{PLAN_BETA}@{BETA_VERSION}",
        payload={"plan_id": PLAN_BETA, "plan_version": BETA_VERSION, "artifact": "obsidian"},
    )
    _insert_projection(
        engine,
        owner_id=OTHER_OWNER,
        journey_id=JOURNEY_OTHER,
        kind="export",
        key=f"{PLAN_OTHER}@1",
        payload={"plan_id": PLAN_OTHER, "plan_version": 1},
    )
    _insert_run(engine, RUN_ALPHA, OWNER, JOURNEY_ALPHA, "generate_plan")
    _insert_run(engine, RUN_BETA, OWNER, JOURNEY_BETA, "generate_plan")
    _insert_run(engine, RUN_OTHER, OTHER_OWNER, JOURNEY_OTHER, "generate_plan")
    _insert_run(engine, RUN_PUBLIC, OWNER, None, "preview_source_pdf")
    _insert_checkpoint(engine, RUN_ALPHA, OWNER, JOURNEY_ALPHA, "requirements_validated")
    _insert_checkpoint(engine, RUN_BETA, OWNER, JOURNEY_BETA, "requirements_validated")
    _insert_checkpoint(engine, RUN_OTHER, OTHER_OWNER, JOURNEY_OTHER, "requirements_validated")
    _insert_checkpoint(engine, RUN_PUBLIC, OWNER, None, "preview_rendered")
    _insert_idempotency_key(engine, OWNER, "generate_plan", "key-alpha-account", RUN_ALPHA)
    _insert_idempotency_key(engine, OWNER, "generate_plan", "key-beta-account", RUN_BETA)
    _insert_idempotency_key(engine, OTHER_OWNER, "generate_plan", "key-other-account", RUN_OTHER)
    _insert_idempotency_key(engine, OWNER, "preview_source_pdf", "key-public-account", RUN_PUBLIC)
    _insert_spend(engine, OWNER, JOURNEY_ALPHA, RUN_ALPHA)
    _insert_spend(engine, OWNER, JOURNEY_BETA, RUN_BETA)
    _insert_spend(engine, OTHER_OWNER, JOURNEY_OTHER, RUN_OTHER)
    _insert_spend(engine, OWNER, None, RUN_PUBLIC)
    _append_event(
        engine,
        alpha_scope,
        NewEvent(
            event_id=EVENT_ALPHA,
            event_type=JourneyMilestone.PLAN_APPROVED,
            aggregate_type="plan",
            aggregate_id=PLAN_ALPHA,
            payload={"plan_id": PLAN_ALPHA},
            aggregate_version=ALPHA_VERSION,
            operation_run_id=RUN_ALPHA,
        ),
    )
    _append_event(
        engine,
        beta_scope,
        NewEvent(
            event_id=EVENT_BETA,
            event_type=JourneyMilestone.PLAN_APPROVED,
            aggregate_type="plan",
            aggregate_id=PLAN_BETA,
            payload={"plan_id": PLAN_BETA},
            aggregate_version=BETA_VERSION,
            operation_run_id=RUN_BETA,
        ),
    )
    _append_event(
        engine,
        other_scope,
        NewEvent(
            event_id=EVENT_OTHER,
            event_type=JourneyMilestone.PLAN_APPROVED,
            aggregate_type="plan",
            aggregate_id=PLAN_OTHER,
            payload={"plan_id": PLAN_OTHER},
            aggregate_version=1,
            operation_run_id=RUN_OTHER,
        ),
    )
    _append_event(
        engine,
        _scope(OWNER, None),
        NewEvent(
            event_id=EVENT_PUBLIC,
            event_type=JourneyMilestone.LESSON_MATERIALISED,
            aggregate_type="activity",
            aggregate_id=ACTIVITY_ALPHA,
            payload={"activity_id": ACTIVITY_ALPHA},
            aggregate_version=1,
            operation_run_id=RUN_PUBLIC,
        ),
    )
    _insert_catalog(engine)

    old_counts = {name: 0 for name in ACCOUNT_DELETION_TABLES}
    old_counts["journeys"] = 1
    old_counts["deletion_receipts"] = 1
    old_receipt = DeletionReceipt.build(
        target=DeletionTarget.JOURNEY,
        journey_id=JOURNEY_ALPHA,
        counts=tuple(
            DeletionCount(table=name, rows=old_counts[name]) for name in ACCOUNT_DELETION_TABLES
        ),
        deleted_at=OLD_RECEIPT_TIME,
    )
    _insert_receipt(engine, OWNER, old_receipt)

    other_counts = {name: 0 for name in ACCOUNT_DELETION_TABLES}
    other_counts["journeys"] = 1
    other_receipt = DeletionReceipt.build(
        target=DeletionTarget.JOURNEY,
        journey_id=JOURNEY_OTHER,
        counts=tuple(
            DeletionCount(table=name, rows=other_counts[name]) for name in ACCOUNT_DELETION_TABLES
        ),
        deleted_at=OLD_RECEIPT_TIME,
    )
    _insert_receipt(engine, OTHER_OWNER, other_receipt)

    return Scenario(
        alpha_passage_ids=alpha_passage_ids,
        beta_passage_ids=beta_passage_ids,
        public_passage_ids=public_passage_ids,
        other_passage_ids=other_passage_ids,
        old_receipt_hash=old_receipt.receipt_hash,
        other_receipt_hash=other_receipt.receipt_hash,
    )


def _count_owned_journey(connection: Connection, table: Table, owner_id: str) -> int:
    """Count one owner's journey-scoped rows of a family outside the adapter.

    Args:
        connection: Read or write connection.
        table: Table whose rows are counted.
        owner_id: Owner the rows are scoped to.

    Returns:
        The number of rows whose journey is not `NULL`.
    """
    statement = (
        select(func.count())
        .select_from(table)
        .where(table.c.owner_id == owner_id, table.c.journey_id.is_not(None))
    )
    return int(connection.execute(statement).scalar_one())


def _count_owner(connection: Connection, table: Table, owner_id: str) -> int:
    """Count one owner's rows of a family without a journey column.

    Args:
        connection: Read or write connection.
        table: Table whose rows are counted.
        owner_id: Owner the rows are scoped to.

    Returns:
        The number of owned rows.
    """
    statement = select(func.count()).select_from(table).where(table.c.owner_id == owner_id)
    return int(connection.execute(statement).scalar_one())


def _account_inventory(engine: Engine, owner_id: str) -> dict[str, int]:
    """Measure every account inventory family with the same predicates the deletion uses.

    Args:
        engine: This test's engine.
        owner_id: Account whose inventory is measured.

    Returns:
        Rows per `ACCOUNT_DELETION_TABLES` name, including the FTS rows of the owner's journey
        passages, the replay guards linked through the owner's journey runs, the account rows and
        the owner-scoped skill profile. The goal family is counted across every journey of the
        owner, because an account deletion removes all of them.
    """
    with read_transaction(engine) as connection:
        run_ids = tuple(
            str(row[0])
            for row in connection.execute(
                select(OPERATION_RUNS.c.run_id).where(
                    OPERATION_RUNS.c.owner_id == owner_id,
                    OPERATION_RUNS.c.journey_id.is_not(None),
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
                        IDEMPOTENCY_KEYS.c.owner_id == owner_id,
                        IDEMPOTENCY_KEYS.c.run_id.in_(run_ids),
                    )
                ).scalar_one()
            )
        fts = int(
            connection.execute(
                text(
                    "SELECT count(*) FROM passage_fts WHERE passage_id IN "
                    "(SELECT passage_id FROM passages WHERE owner_id = :owner_id "
                    "AND journey_id IS NOT NULL)"
                ),
                {"owner_id": owner_id},
            ).scalar_one()
        )
        return {
            "records": _count_owned_journey(connection, RECORDS, owner_id),
            "events": _count_owned_journey(connection, EVENTS, owner_id),
            "operation_runs": _count_owned_journey(connection, OPERATION_RUNS, owner_id),
            "operation_run_checkpoints": _count_owned_journey(
                connection, OPERATION_RUN_CHECKPOINTS, owner_id
            ),
            "idempotency_keys": keys,
            "plan_documents": _count_owned_journey(connection, PLAN_DOCUMENTS, owner_id),
            "notebooks": _count_owned_journey(connection, NOTEBOOKS, owner_id),
            "lessons": _count_owned_journey(connection, LESSONS, owner_id),
            "goals": _count_owned_journey(connection, GOALS, owner_id),
            "passages": _count_owned_journey(connection, PASSAGES, owner_id),
            "passage_fts": fts,
            "projections": _count_owned_journey(connection, PROJECTIONS, owner_id),
            "spend_ledger": _count_owned_journey(connection, SPEND_LEDGER, owner_id),
            "journeys": _count_owner(connection, JOURNEYS, owner_id),
            "accounts": _count_owner(connection, ACCOUNTS, owner_id),
            "sessions": _count_owner(connection, SESSIONS, owner_id),
            "deletion_receipts": _count_owner(connection, DELETION_RECEIPTS, owner_id),
            # The profile is owner-scoped and has no journey column, so it is counted for the owner
            # alone and never joined to a journey.
            "skill_profiles": _count_owner(connection, SKILL_PROFILES, owner_id),
        }


def _journey_inventory(engine: Engine, scope: Scope) -> dict[str, int]:
    """Measure every journey-table family of one journey, ignoring account-level rows.

    Args:
        engine: This test's engine.
        scope: Owner and journey the rows belong to.

    Returns:
        Rows per journey family name, so a test can prove one journey is fully gone.
    """
    journey_id = scope.journey_id
    assert journey_id is not None, "a journey inventory count is journey-scoped"
    with read_transaction(engine) as connection:
        run_ids = tuple(
            str(row[0])
            for row in connection.execute(
                select(OPERATION_RUNS.c.run_id).where(
                    OPERATION_RUNS.c.owner_id == scope.owner_id,
                    OPERATION_RUNS.c.journey_id == journey_id,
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
                {"owner_id": scope.owner_id, "journey_id": journey_id},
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
            "passages": _count_scoped(connection, PASSAGES, scope),
            "passage_fts": fts,
            "projections": _count_scoped(connection, PROJECTIONS, scope),
            "spend_ledger": _count_scoped(connection, SPEND_LEDGER, scope),
            "journeys": _count_scoped(connection, JOURNEYS, scope),
        }


def _count_scoped(connection: Connection, table: Table, scope: Scope) -> int:
    """Count the rows of one journey-scoped family outside the adapter.

    Args:
        connection: Read or write connection.
        table: Table whose rows are counted.
        scope: Owner and journey authorisation; its journey must be set.

    Returns:
        The number of scoped rows.
    """
    journey_id = scope.journey_id
    assert journey_id is not None, "an inventory count is journey-scoped"
    statement = (
        select(func.count())
        .select_from(table)
        .where(table.c.owner_id == scope.owner_id, table.c.journey_id == journey_id)
    )
    return int(connection.execute(statement).scalar_one())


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
    """Capture every row the account deletion must not touch, canonically and byte for byte.

    Args:
        engine: This test's engine.

    Returns:
        Canonical row bytes for the shared catalog, the account's journey-less public source and
        its rows, the other account's whole inventory and its receipts.
    """
    with read_transaction(engine) as connection:
        other_run_ids = tuple(
            str(row[0])
            for row in connection.execute(
                select(OPERATION_RUNS.c.run_id).where(
                    OPERATION_RUNS.c.owner_id == OTHER_OWNER,
                    OPERATION_RUNS.c.journey_id == JOURNEY_OTHER,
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
            "owners": _rows(connection, OWNERS),
            "catalog_entries": _rows(connection, CANONICAL_ENTRIES),
            "catalog_aliases": _rows(connection, CANONICAL_ALIASES),
            "accounts_other": _rows(connection, ACCOUNTS, ACCOUNTS.c.owner_id == OTHER_OWNER),
            "sessions_other": _rows(connection, SESSIONS, SESSIONS.c.owner_id == OTHER_OWNER),
            "journeys_other": _rows(
                connection,
                JOURNEYS,
                JOURNEYS.c.owner_id == OTHER_OWNER,
                JOURNEYS.c.journey_id == JOURNEY_OTHER,
            ),
            "records_other": _rows(
                connection,
                RECORDS,
                RECORDS.c.owner_id == OTHER_OWNER,
                RECORDS.c.journey_id == JOURNEY_OTHER,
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
                EVENTS.c.journey_id == JOURNEY_OTHER,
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
                OPERATION_RUNS.c.journey_id == JOURNEY_OTHER,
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
                OPERATION_RUN_CHECKPOINTS.c.journey_id == JOURNEY_OTHER,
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
                IDEMPOTENCY_KEYS.c.run_id == RUN_PUBLIC,
            ),
            "plan_documents_other": _rows(
                connection,
                PLAN_DOCUMENTS,
                PLAN_DOCUMENTS.c.owner_id == OTHER_OWNER,
                PLAN_DOCUMENTS.c.journey_id == JOURNEY_OTHER,
            ),
            "notebooks_other": _rows(
                connection,
                NOTEBOOKS,
                NOTEBOOKS.c.owner_id == OTHER_OWNER,
                NOTEBOOKS.c.journey_id == JOURNEY_OTHER,
            ),
            "lessons_other": _rows(
                connection,
                LESSONS,
                LESSONS.c.owner_id == OTHER_OWNER,
                LESSONS.c.journey_id == JOURNEY_OTHER,
            ),
            "passages_other": _rows(
                connection,
                PASSAGES,
                PASSAGES.c.owner_id == OTHER_OWNER,
                PASSAGES.c.journey_id == JOURNEY_OTHER,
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
                PROJECTIONS.c.journey_id == JOURNEY_OTHER,
            ),
            "spend_other": _rows(
                connection,
                SPEND_LEDGER,
                SPEND_LEDGER.c.owner_id == OTHER_OWNER,
                SPEND_LEDGER.c.journey_id == JOURNEY_OTHER,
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
    """Read every stored receipt of one owner, ordered by hash.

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


def _delete_account(
    engine: Engine, scope: Scope, expected_version: int, deleted_at: datetime
) -> DeletionReceipt:
    """Invoke the runtime account deletion over the real SQLite adapter.

    Args:
        engine: This test's engine.
        scope: Owner authorisation.
        expected_version: Account generation the caller last saw.
        deleted_at: Commit instant supplied by the caller's clock.

    Returns:
        The receipt the adapter wrote.
    """
    store: AccountDeletionStore = SqliteJourneyDeletionStore(engine)
    return delete_account(scope, expected_version, store=store, deleted_at=deleted_at)


def _sign_in_throttle() -> SignInThrottle:
    """Build a throttle the session-resolution probe can use without sleeping.

    Returns:
        A throttle with positive bounds and no failed attempt recorded.
    """
    return SignInThrottle(
        max_failures=3,
        failure_window=timedelta(minutes=1),
        lockout=timedelta(minutes=1),
    )


def test_a_stale_account_generation_is_refused_and_writes_nothing(
    engine: Engine, scenario: Scenario
) -> None:
    """A changed account is refused as STALE_VERSION naming both versions; every row remains."""
    scope = _scope(OWNER, None)
    before = _account_inventory(engine, OWNER)
    before_receipts = _receipt_rows(engine, OWNER)
    before_other = _other_state(engine)

    with pytest.raises(ConflictFailure) as caught:
        _delete_account(engine, scope, expected_version=STALE_GENERATION, deleted_at=FIXED_TIME)

    assert caught.value.code is ErrorCode.STALE_VERSION
    assert dict(caught.value.details) == {
        "expected_version": STALE_GENERATION,
        "actual_version": ACCOUNT_GENERATION,
    }
    assert caught.value.retryable is True
    assert _account_inventory(engine, OWNER) == before
    assert _receipt_rows(engine, OWNER) == before_receipts
    assert _other_state(engine) == before_other
    assert scenario.old_receipt_hash in {str(row["receipt_hash"]) for row in before_receipts}
    # The first journey is still readable after the refusal, so the stale answer is not invented.
    assert (
        SqliteRecordStore(engine).read_journey(_scope(OWNER, JOURNEY_ALPHA), JOURNEY_ALPHA).version
        == ALPHA_VERSION
    )


def test_an_injected_failure_after_the_journeys_rolls_the_whole_account_deletion_back(
    engine: Engine, scenario: Scenario
) -> None:
    """A driver refusal at the credential leaves every journey, session and receipt untouched."""
    scope = _scope(OWNER, None)
    before = _account_inventory(engine, OWNER)
    before_receipts = _receipt_rows(engine, OWNER)
    before_other = _other_state(engine)
    with engine.begin() as connection:
        connection.exec_driver_sql(
            "CREATE TRIGGER trg_i4_account_abort BEFORE DELETE ON accounts BEGIN "
            "SELECT RAISE(ABORT, 'injected account deletion failure'); END"
        )
    try:
        with pytest.raises(AccountDeletionFailure) as caught:
            _delete_account(
                engine, scope, expected_version=ACCOUNT_GENERATION, deleted_at=FIXED_TIME
            )
    finally:
        with engine.begin() as connection:
            connection.exec_driver_sql("DROP TRIGGER trg_i4_account_abort")

    assert caught.value.code is ErrorCode.INVALID_DOCUMENT
    assert dict(caught.value.details) == {}
    assert _account_inventory(engine, OWNER) == before
    assert _receipt_rows(engine, OWNER) == before_receipts
    assert _other_state(engine) == before_other
    for journey_id in (JOURNEY_ALPHA, JOURNEY_BETA):
        assert SqliteRecordStore(engine).read_journey(
            _scope(OWNER, journey_id), journey_id
        ).version in {ALPHA_VERSION, BETA_VERSION}
    with read_transaction(engine) as connection:
        assert (
            connection.execute(
                select(ACCOUNTS.c.owner_id).where(ACCOUNTS.c.owner_id == OWNER)
            ).first()
            is not None
        )
        assert (
            connection.execute(
                select(SESSIONS.c.session_id).where(SESSIONS.c.owner_id == OWNER)
            ).all()
            != []
        )


def test_the_whole_account_is_removed_and_no_retrieval_or_export_remains(
    engine: Engine, scenario: Scenario
) -> None:
    """The receipt counts equal the measured rows, every family empties and no search matches."""
    scope = _scope(OWNER, None)
    alpha_scope = _scope(OWNER, JOURNEY_ALPHA)
    beta_scope = _scope(OWNER, JOURNEY_BETA)
    before = _account_inventory(engine, OWNER)
    index = SqlitePassageIndex(engine, clock=lambda: FIXED_TIME)
    assert index.search(alpha_scope, PassageQuery(text=ALPHA_TERM, limit=MAX_SEARCH)) != ()
    assert index.search(beta_scope, PassageQuery(text=BETA_TERM, limit=MAX_SEARCH)) != ()
    for passage_id in (*scenario.alpha_passage_ids, *scenario.beta_passage_ids):
        assert _fts_holds(engine, passage_id) is True

    receipt = _delete_account(
        engine, scope, expected_version=ACCOUNT_GENERATION, deleted_at=FIXED_TIME
    )

    assert {count.table: count.rows for count in receipt.counts} == before
    empty = {name: 0 for name in ACCOUNT_DELETION_TABLES}
    empty["deletion_receipts"] = 1
    assert _account_inventory(engine, OWNER) == empty
    assert _journey_inventory(engine, alpha_scope) == {
        name: 0 for name in _journey_inventory(engine, alpha_scope)
    }
    assert _journey_inventory(engine, beta_scope) == {
        name: 0 for name in _journey_inventory(engine, beta_scope)
    }
    for query_scope, term in (
        (alpha_scope, ALPHA_TERM),
        (beta_scope, BETA_TERM),
        (_scope(OWNER, None), ALPHA_TERM),
        (_scope(OWNER, None), BETA_TERM),
    ):
        assert index.search(query_scope, PassageQuery(text=term, limit=MAX_SEARCH)) == ()
    for passage_id in (*scenario.alpha_passage_ids, *scenario.beta_passage_ids):
        assert _fts_holds(engine, passage_id) is False
    # No FTS row survives without its passage: the index size equals the surviving rows.
    assert _fts_total(engine) == _count_passages(engine)
    for journey_id in (JOURNEY_ALPHA, JOURNEY_BETA):
        with pytest.raises(NotFoundFailure):
            SqliteRecordStore(engine).read_journey(_scope(OWNER, journey_id), journey_id)


@pytest.mark.usefixtures("scenario")
def test_no_readiness_or_export_read_or_row_survives_the_deletion(engine: Engine) -> None:
    """Both journeys' readiness and approved-plan reads share one missing response afterwards."""
    alpha_scope = _scope(OWNER, JOURNEY_ALPHA)
    beta_scope = _scope(OWNER, JOURNEY_BETA)
    readiness = SqliteReadinessStore(engine)
    records = SqliteRecordStore(engine)
    assert readiness.readiness_records(alpha_scope, None).plan.version == ALPHA_VERSION
    assert readiness.readiness_records(beta_scope, None).plan.version == BETA_VERSION
    assert isinstance(records.read(alpha_scope, PLAN_ALPHA, ALPHA_VERSION).payload, PlanVersion)
    assert isinstance(records.read(beta_scope, PLAN_BETA, BETA_VERSION).payload, PlanVersion)
    assert _projection_rows(engine, alpha_scope, "export")
    assert _projection_rows(engine, beta_scope, "export")

    _delete_account(
        engine, _scope(OWNER, None), expected_version=ACCOUNT_GENERATION, deleted_at=FIXED_TIME
    )

    errors: list[NotFoundFailure] = []
    for scope, plan_id, version in (
        (alpha_scope, PLAN_ALPHA, ALPHA_VERSION),
        (beta_scope, PLAN_BETA, BETA_VERSION),
    ):
        with pytest.raises(NotFoundFailure) as readiness_error:
            readiness.readiness_records(scope, None)
        with pytest.raises(NotFoundFailure) as export_error:
            records.read(scope, plan_id, version)
        errors.extend((readiness_error.value, export_error.value))
    assert all(type(error) is NotFoundFailure for error in errors)
    assert len({_serialised(error) for error in errors}) == 1
    assert _projection_rows(engine, alpha_scope, "export") == ()
    assert _projection_rows(engine, beta_scope, "export") == ()


def test_every_session_stops_authenticating_and_a_restart_resurrects_nothing(
    engine: Engine, scenario: Scenario, migrated_db_path: Path
) -> None:
    """Both sessions of the account die; a fresh engine on the same file sees no deleted row."""
    auth = AuthService(engine, throttle=_sign_in_throttle())
    assert auth.resolve(TOKEN_ALPHA) is not None
    assert auth.resolve(TOKEN_BETA) is not None
    assert auth.resolve(TOKEN_OTHER) is not None

    _delete_account(
        engine, _scope(OWNER, None), expected_version=ACCOUNT_GENERATION, deleted_at=FIXED_TIME
    )

    assert auth.resolve(TOKEN_ALPHA) is None
    assert auth.resolve(TOKEN_BETA) is None
    assert auth.resolve(TOKEN_OTHER) is not None
    other_receipts = _receipt_rows(engine, OTHER_OWNER)
    # Restart: dispose the engine, reopen the same file and every deletion is still committed.
    engine.dispose()
    reopened = create_sqlite_engine(migrated_db_path)
    try:
        assert AuthService(reopened, throttle=_sign_in_throttle()).resolve(TOKEN_ALPHA) is None
        assert AuthService(reopened, throttle=_sign_in_throttle()).resolve(TOKEN_BETA) is None
        assert AuthService(reopened, throttle=_sign_in_throttle()).resolve(TOKEN_OTHER) is not None
        assert _account_inventory(reopened, OWNER)["journeys"] == 0
        assert _account_inventory(reopened, OWNER)["deletion_receipts"] == 1
        assert (
            SqlitePassageIndex(reopened).search(
                _scope(OWNER, JOURNEY_ALPHA), PassageQuery(text=ALPHA_TERM, limit=MAX_SEARCH)
            )
            == ()
        )
        assert _receipt_rows(reopened, OTHER_OWNER) == other_receipts
    finally:
        reopened.dispose()


def test_the_shared_catalog_public_source_and_another_account_stay_byte_for_byte(
    engine: Engine, scenario: Scenario
) -> None:
    """Only the deleted account changes; the catalog, public source and other account do not."""
    before = _other_state(engine)
    before_catalog = _catalog_counts(engine)
    index = SqlitePassageIndex(engine, clock=lambda: FIXED_TIME)
    before_public = tuple(
        item.passage_id
        for item in index.search(
            _scope(OWNER, None), PassageQuery(text=PUBLIC_TERM, limit=MAX_SEARCH)
        )
    )
    before_other = tuple(
        item.passage_id
        for item in index.search(
            _scope(OTHER_OWNER, JOURNEY_OTHER),
            PassageQuery(text=OTHER_TERM, limit=MAX_SEARCH),
        )
    )
    assert before_public == scenario.public_passage_ids
    assert before_other == scenario.other_passage_ids

    _delete_account(
        engine, _scope(OWNER, None), expected_version=ACCOUNT_GENERATION, deleted_at=FIXED_TIME
    )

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
                _scope(OTHER_OWNER, JOURNEY_OTHER),
                PassageQuery(text=OTHER_TERM, limit=MAX_SEARCH),
            )
        )
        == before_other
    )
    assert isinstance(
        SqliteRecordStore(engine).read(_scope(OWNER, None), SOURCE_PUBLIC).payload,
        CapturedSourceRecord,
    )
    assert isinstance(
        SqliteRecordStore(engine).read(_scope(OTHER_OWNER, JOURNEY_OTHER), SOURCE_OTHER).payload,
        CapturedSourceRecord,
    )


def test_a_second_actor_and_a_missing_account_get_the_identical_denial(
    engine: Engine, scenario: Scenario
) -> None:
    """No probe can tell a live account, a foreign one and a missing one apart."""
    store = SqliteJourneyDeletionStore(engine)
    before = _account_inventory(engine, OWNER)
    before_other = _other_state(engine)

    # While the account exists, an owner with no credential and a missing owner are one answer.
    with pytest.raises(NotFoundFailure) as stranger:
        store.delete_account(
            _scope(STRANGER_OWNER, None), ACCOUNT_GENERATION, deleted_at=FIXED_TIME
        )
    with pytest.raises(NotFoundFailure) as missing:
        store.delete_account(_scope(MISSING_OWNER, None), 1, deleted_at=FIXED_TIME)
    assert _failure_surface(stranger.value) == _failure_surface(missing.value)
    assert _account_inventory(engine, OWNER) == before
    assert _other_state(engine) == before_other

    _delete_account(
        engine, _scope(OWNER, None), expected_version=ACCOUNT_GENERATION, deleted_at=FIXED_TIME
    )

    with pytest.raises(NotFoundFailure) as deleted_account:
        store.delete_account(_scope(OWNER, None), ACCOUNT_GENERATION, deleted_at=FIXED_TIME)
    with pytest.raises(NotFoundFailure) as foreign_again:
        store.delete_account(
            _scope(STRANGER_OWNER, None), ACCOUNT_GENERATION, deleted_at=FIXED_TIME
        )
    with pytest.raises(NotFoundFailure) as missing_again:
        store.delete_account(_scope(MISSING_OWNER, None), 1, deleted_at=FIXED_TIME)

    surfaces = (
        _failure_surface(stranger.value),
        _failure_surface(missing.value),
        _failure_surface(deleted_account.value),
        _failure_surface(foreign_again.value),
        _failure_surface(missing_again.value),
    )
    assert surfaces[0] == surfaces[1] == surfaces[2] == surfaces[3] == surfaces[4]
    status, body, headers = surfaces[0]
    assert status == 404
    assert body == surfaces[1][1]
    assert headers == surfaces[1][2]
    # The other account's credential, sessions, journeys and receipt all remain readable.
    assert _account_inventory(engine, OTHER_OWNER)["accounts"] == 1
    assert _account_inventory(engine, OTHER_OWNER)["journeys"] == 1
    assert scenario.other_receipt_hash in {
        str(row["receipt_hash"]) for row in _receipt_rows(engine, OTHER_OWNER)
    }


def test_the_receipt_states_counts_and_a_hash_without_private_content(
    engine: Engine, scenario: Scenario
) -> None:
    """The persisted account receipt verifies, stays owner-scoped and repeats no content."""
    before = _account_inventory(engine, OWNER)
    receipt = _delete_account(
        engine, _scope(OWNER, None), expected_version=ACCOUNT_GENERATION, deleted_at=FIXED_TIME
    )
    rows = _receipt_rows(engine, OWNER)

    assert len(rows) == 1, "every receipt retained before this deletion was removed"
    row = rows[0]
    assert row["owner_id"] == OWNER
    assert row["target"] == DeletionTarget.ACCOUNT.value
    assert row["journey_id"] is None
    assert row["deleted_at"] == FIXED_TIMESTAMP
    assert receipt.target is DeletionTarget.ACCOUNT
    assert receipt.journey_id is None
    counts = tuple(
        DeletionCount.model_validate(entry) for entry in cast(list[object], row["counts"])
    )
    assert {count.table: count.rows for count in counts} == before
    assert tuple(count.table for count in counts) == ACCOUNT_DELETION_TABLES
    rebuilt = DeletionReceipt.build(
        target=DeletionTarget.ACCOUNT,
        journey_id=None,
        counts=counts,
        deleted_at=datetime.fromisoformat(str(row["deleted_at"])),
    )
    assert rebuilt.receipt_hash == row["receipt_hash"] == receipt.receipt_hash
    assert len(str(row["receipt_hash"])) == 64
    assert _receipt_rows(engine, OTHER_OWNER) != ()
    assert scenario.other_receipt_hash in {
        str(item["receipt_hash"]) for item in _receipt_rows(engine, OTHER_OWNER)
    }

    # The receipt survives because the `owners` anchor it is scoped to is kept, not because a
    # deleted credential or session still exists. That is the ownership decision this card records.
    with read_transaction(engine) as connection:
        anchors = connection.execute(
            select(func.count()).select_from(OWNERS).where(OWNERS.c.owner_id == OWNER)
        ).scalar_one()
        credentials = connection.execute(
            select(func.count()).select_from(ACCOUNTS).where(ACCOUNTS.c.owner_id == OWNER)
        ).scalar_one()
        sessions = connection.execute(
            select(func.count()).select_from(SESSIONS).where(SESSIONS.c.owner_id == OWNER)
        ).scalar_one()
    assert anchors == 1
    assert credentials == 0
    assert sessions == 0

    receipt_text = b"\n".join(canonical_json_bytes(dict(item)) for item in rows).decode("utf-8")
    for private in (
        ACCOUNT_PRIVATE_TEXT,
        "Synthetic account beta journey title",
        PLAN_MARKDOWN,
        LESSON_BODY,
        ALPHA_TEXT,
        BETA_TEXT,
        PUBLIC_TEXT,
        OTHER_TEXT,
        PRIVATE_LOCATOR,
        SOURCE_ALPHA,
        REQUIREMENT_ALPHA,
    ):
        assert private not in receipt_text


def test_an_account_with_no_journey_still_deletes_its_credential_and_receipts(
    engine: Engine,
) -> None:
    """An empty account has generation one and still commits its credential removal and receipt."""
    empty_owner = "owner:i4-account-empty"
    _insert_owner_and_account(engine, empty_owner, email="empty@example.test")
    before = _account_inventory(engine, empty_owner)
    assert before["accounts"] == 1

    receipt = _delete_account(engine, _scope(empty_owner, None), 1, FIXED_TIME)

    assert {count.table: count.rows for count in receipt.counts} == before
    assert _account_inventory(engine, empty_owner)["accounts"] == 0
    assert _account_inventory(engine, empty_owner)["deletion_receipts"] == 1
    with pytest.raises(NotFoundFailure):
        SqliteJourneyDeletionStore(engine).delete_account(
            _scope(empty_owner, None), 1, deleted_at=FIXED_TIME
        )


def test_the_runtime_refuses_a_journey_scope_or_ill_formed_request() -> None:
    """A request that cannot describe an account deletion never reaches the storage port."""
    counts: dict[str, int] = {name: 0 for name in ACCOUNT_DELETION_TABLES}
    counts["accounts"] = 1
    valid = DeletionReceipt.build(
        target=DeletionTarget.ACCOUNT,
        journey_id=None,
        counts=account_receipt_counts(counts),
        deleted_at=FIXED_TIME,
    )
    store = _RecordingAccountDeletionStore(valid)
    port: AccountDeletionStore = store

    with pytest.raises(ValueError):
        delete_account(
            _scope(OWNER, JOURNEY_ALPHA), ACCOUNT_GENERATION, store=port, deleted_at=FIXED_TIME
        )
    with pytest.raises(ValueError):
        delete_account(_scope(OWNER, None), 0, store=port, deleted_at=FIXED_TIME)
    with pytest.raises(ValueError):
        delete_account(
            _scope(OWNER, None),
            ACCOUNT_GENERATION,
            store=port,
            deleted_at=datetime(2026, 12, 10, 9, 30),
        )
    assert store.calls == ()

    wrong_target = DeletionReceipt.build(
        target=DeletionTarget.JOURNEY,
        journey_id=JOURNEY_ALPHA,
        counts=account_receipt_counts(counts),
        deleted_at=FIXED_TIME,
    )
    mismatched = _RecordingAccountDeletionStore(wrong_target)
    with pytest.raises(ValidationFailure) as caught:
        delete_account(
            _scope(OWNER, None),
            ACCOUNT_GENERATION,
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
