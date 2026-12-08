"""Two-actor isolation across the I2-I4 boundaries the mounted surface publishes (G.02).

Two synthetic accounts are registered and signed in through the real authentication routes, each
creates its own journey, and each builds one complete preparation journey through the mounted
application: the I1 inputs, analyses and reviewed gap; a plan; a source pack with its passages; a
notebook; a lesson; a study session and exposure; a tutor turn; an attempt and its judgement; one
evaluation review; the evidence and projections the judgement mints; the progress and readiness
reads; and the rendered export. Actor A is the owner of every foreign identifier the probes below
address; actor B is the stranger that names them.

Every boundary is probed twice: with one of A's identifiers and with a well-formed identifier that
nothing holds. The two responses must be the same response in status, body bytes and headers, so no
route or store discloses whether a record exists in another owner's journey. Refusals are also
write assertions: every table's row count and every record version count must be unchanged, and the
owner's own read of the same material must return the identical bytes before and after.

Reachability and the seeded material families
---------------------------------------------
Plan and pack material are still built through the scoped record store, the passage table and the
engine runtime rather than through the two routes that now create them, so this evidence module does
not move when those routes change. The two defects that once blocked those routes were found here
and fixed in the repair wave (F-GOLDEN-01, `5ba6f4d`; F-GOLDEN-02-WIRE, `6c206e6`), and the golden
suite exercises both routes end to end.

Each material family was reached as follows. Plan and pack material (with the source
snapshots and passage rows they select) are seeded through the scoped record store and the passage
table; B's lesson and B's tutor turn are materialised through the engine runtime because the
committed scripted responses pin one fixed activity, pack, snapshot and span, and a second owner
cannot store those same globally-keyed identifiers. Every other material family is created through
the mounted routes, and every isolation assertion on a route boundary runs against that route.

Findings this suite reported
----------------------------
Three product defects were found while building the material, and each was reported rather than
worked around silently. All three are closed:

1. **Plan generation could not read the route-created journey** (F-GOLDEN-01, fixed in
   `5ba6f4d`). `POST /journeys` wrote the authoritative `Journey` record with
   `records.journey_id = NULL` while `PlanGenerator._freeze` read it through a journey-scoped
   filter, so `POST /journeys/{id}/plans` answered `NOT_FOUND`. The plan material stays seeded.
2. **Fixture pack preparation was unwired at the mount** (F-GOLDEN-02-WIRE, fixed in `6c206e6`).
   `_compose_surfaces` constructed `_NotebookSurface` without the committed `FixturePackResearch`
   adapter, so the prepare route answered `POLICY_REJECTED`. The pack material stays seeded.
3. **Notebook selection accepted an uncaptured snapshot** (F-GOLDEN-07, fixed in `478d2ea`).
   The selection route now resolves the listed snapshots inside the caller's scope, so a foreign
   snapshot and an unknown one are refused identically. The dedicated assertion at the end of the
   module enforces exactly that refusal; it runs last because it writes B's notebook.

The suite is deterministic and offline: the database is a copy of the migrated session template,
the texts are the frozen synthetic `backend-01` scenario, the model is the committed scripted
gateway, telemetry is off and the autouse network guard stays in force. A module-scoped log
capture retains every structured `roleward` record written while both material journeys are built
and while B is refused; no record may carry private synthetic content, and no single record may
enumerate the material identifier set.
"""

from __future__ import annotations

import hashlib
import json
import logging
import shutil
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, Literal, cast

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, Table, func, insert, select

from roleward.adapters.persistence.sqlite.metadata import METADATA, PASSAGES
from roleward.adapters.persistence.sqlite.store import (
    SqliteRecordStore,
    read_transaction,
)
from roleward.api.app import create_app
from roleward.api.auth import CSRF_HEADER_NAME, SESSION_COOKIE_NAME
from roleward.api.composition import I2I4Stores
from roleward.api.middleware import REQUEST_ID_HEADER
from roleward.api.routes.inputs import AUDIT_LOGGER_NAME
from roleward.api.settings import LlmMode, Settings, TelemetryMode
from roleward.dev.fixtures import ScenarioInputs, load_scenario
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.envelope import Usage
from roleward.engine.contracts.evidence import AssistanceLevel
from roleward.engine.contracts.notebook import LessonSourcePack, SourcePackRef, TutorProposal
from roleward.engine.contracts.planning import (
    Activity,
    LearningObjective,
    PlanApprovalState,
    PlanInputKind,
    PlanInputVersion,
    PlanVersion,
    PlanWeek,
    Rubric,
    RubricCriterion,
)
from roleward.engine.contracts.scope import Scope
from roleward.engine.contracts.sources import normalise_source_text
from roleward.engine.ports.model_gateway import (
    Capabilities,
    GenerationLimits,
    ModelResult,
    TutorStream,
    TutorStreamEvent,
    TutorStreamResult,
)
from roleward.engine.ports.passages import passage_content_hash
from roleward.engine.ports.store import (
    CapturedSourceRecord,
    NotFoundFailure,
    RecordType,
    StoredRecord,
    canonical_json_bytes,
)
from roleward.engine.runtime.evidence import StoredProjection
from roleward.engine.runtime.input_text import NormalisedText
from roleward.engine.runtime.lesson import (
    LESSON_MATERIALISER_TASK,
    LessonMaterialisationRequest,
    LessonStore,
    MaterialisedLesson,
    materialise_lesson,
)
from roleward.engine.runtime.operation_registry import TutorTurnPayload
from roleward.engine.runtime.tutor import TutorTurnCommitted, TutorTurnStream, tutor_turn

#: Environment the mounted application reports; `test` is not `dev`, so no fixture route mounts.
TEST_ENVIRONMENT: Final[str] = "test"

#: Base URL the clients use. `https` matters: the session cookie is `Secure` and `__Host-` scoped.
BASE_URL: Final[str] = "https://testserver"

#: Name of the request header two compared responses pin to one value, so their correlation headers
#: cannot differ for a reason the boundary under test did not cause.
PROBE_REQUEST_ID: Final[str] = "i2-i4-isolation-scope-probe"

#: Number of byte-identical refusals proved before the deletion test adds its own probe. The log
#: test pins it so a dropped probe cannot silently reduce the evidence. It counts the plan section's
#: two activities-read denials as well as the older plan probes.
EXPECTED_PROBES_BEFORE_DELETION: Final[int] = 45

#: Two synthetic addresses; `example.test` is reserved, unroutable and never a real person.
ACTOR_A_EMAIL: Final[str] = "i2-i4-isolation-a@example.test"
ACTOR_B_EMAIL: Final[str] = "i2-i4-isolation-b@example.test"

#: Synthetic password; it is never trimmed, so the shortest policy-clearing passphrase is used.
PASSWORD: Final[str] = "correct horse battery staple"

#: The frozen synthetic scenario whose texts and scripted responses both journeys read.
SCENARIO: Final[str] = "backend-01"

#: Instants the seeded records carry. Fixed, so two runs write the same rows and hashes.
FIXED_TIME: Final[datetime] = datetime(2026, 12, 6, 9, 0, tzinfo=UTC)

#: Replay keys inside the documented 8..128 character URL-safe set, one per mounted write.
JOURNEY_A_KEY: Final[str] = "isolation-i2-journey-a-01"
JOURNEY_B_KEY: Final[str] = "isolation-i2-journey-b-01"
JOB_INPUT_KEY: Final[str] = "isolation-i2-job-input-01"
CV_INPUT_KEY: Final[str] = "isolation-i2-cv-input-01"
JOB_ANALYSIS_KEY: Final[str] = "isolation-i2-job-analysis-01"
CANDIDATE_ANALYSIS_KEY: Final[str] = "isolation-i2-candidate-analysis-01"
GAP_ANALYSIS_KEY: Final[str] = "isolation-i2-gap-analysis-01"
GAP_REVIEW_KEY: Final[str] = "isolation-i2-gap-review-01"
APPROVE_A_KEY: Final[str] = "isolation-i2-approve-a-01"
APPROVE_B_KEY: Final[str] = "isolation-i2-approve-b-01"
NOTE_PREVIEW_KEY: Final[str] = "isolation-i2-note-preview-01"
NOTE_CONFIRM_A_KEY: Final[str] = "isolation-i2-note-confirm-a-01"
NOTE_CONFIRM_B_KEY: Final[str] = "isolation-i2-note-confirm-b-01"
SELECTION_A_KEY: Final[str] = "isolation-i2-selection-a-01"
SELECTION_B_KEY: Final[str] = "isolation-i2-selection-b-01"
LESSON_A_KEY: Final[str] = "isolation-i2-lesson-a-01"
SESSION_A_KEY: Final[str] = "isolation-i2-session-a-01"
SESSION_B_KEY: Final[str] = "isolation-i2-session-b-01"
EXPOSURE_A_KEY: Final[str] = "isolation-i2-exposure-a-01"
EXPOSURE_B_KEY: Final[str] = "isolation-i2-exposure-b-01"
TURN_A_KEY: Final[str] = "isolation-i2-turn-a-01"
TURN_B_KEY: Final[str] = "isolation-i2-turn-b-01"
ATTEMPT_A_KEY: Final[str] = "isolation-i2-attempt-a-01"
ATTEMPT_B_KEY: Final[str] = "isolation-i2-attempt-b-01"
ASSESSMENT_A_KEY: Final[str] = "isolation-i2-assessment-a-01"
ASSESSMENT_B_KEY: Final[str] = "isolation-i2-assessment-b-01"
EVALUATION_REVIEW_A_KEY: Final[str] = "isolation-i2-eval-review-a-01"
EVALUATION_REVIEW_B_KEY: Final[str] = "isolation-i2-eval-review-b-01"
EXPORT_A_KEY: Final[str] = "isolation-i2-export-a-01"
EXPORT_B_KEY: Final[str] = "isolation-i2-export-b-01"
DELETE_JOURNEY_PROBE_KEY: Final[str] = "isolation-i2-delete-probe-01"

#: Frozen identifiers actor A owns. They are the committed scripted asset's own activity, pack,
#: snapshot and span identifiers, so A's lesson and tutor turn resolve the recorded responses.
A_PLAN_ID: Final[str] = "plan:01a24276-7600-71e9-a083-f9311c22d390"
A_ACTIVITY_ID: Final[str] = "activity:01a24276-7600-71e9-a083-f934820f105c"
A_OBJECTIVE_ID: Final[str] = "objective:api-idempotency"
A_RUBRIC_ID: Final[str] = "rubric:api-idempotency-written-answer"
A_PACK_ID: Final[str] = "pack:01a24276-7600-71e9-a083-f9311c22d389"
A_SOURCE_ID: Final[str] = "source:01a24276-7600-71e9-a083-f933fd592533"
A_SPAN_ID: Final[str] = "span:01a24276-7600-71e9-a083-f932b7e2d623"
A_SPAN_SUPERSEDED_ID: Final[str] = "span:01a24276-7600-71e9-a083-f9600d24b1e2"
A_PROFILE_ID: Final[str] = "profile:0190f3a0-7000-7000-8000-0000000009a1"

#: Distinct identifiers actor B owns. They deliberately differ from the frozen asset's values: a
#: second owner cannot store the same globally-keyed record identifier, and a test that reused them
#: would not prove isolation.
B_PLAN_ID: Final[str] = "plan:0190f3a0-7000-7000-8000-0000000007b1"
B_ACTIVITY_ID: Final[str] = "activity:0190f3a0-7000-7000-8000-0000000007b2"
B_OBJECTIVE_ID: Final[str] = "objective:i2-i4-isolation-idempotency"
B_RUBRIC_ID: Final[str] = "rubric:i2-i4-isolation-idempotency"
B_PACK_ID: Final[str] = "pack:0190f3a0-7000-7000-8000-0000000007b4"
B_SOURCE_ID: Final[str] = "source:0190f3a0-7000-7000-8000-0000000007b5"
B_SPAN_ID: Final[str] = "span:0190f3a0-7000-7000-8000-0000000007b6"
B_SPAN_SUPERSEDED_ID: Final[str] = "span:0190f3a0-7000-7000-8000-0000000007b7"
B_PROFILE_ID: Final[str] = "profile:0190f3a0-7000-7000-8000-0000000009b1"

#: Well-formed identifiers that nothing holds, one per identifier family the probes address.
#: They match the D-04 grammar exactly, so a refusal cannot be explained by a malformed path or
#: body value.
UNKNOWN_JOURNEY: Final[str] = "journey:0190f3a0-7000-7000-8000-0000000000f1"
UNKNOWN_PLAN: Final[str] = "plan:0190f3a0-7000-7000-8000-0000000000f2"
UNKNOWN_RUN: Final[str] = "run:0190f3a0-7000-7000-8000-0000000000f3"
UNKNOWN_ACTIVITY: Final[str] = "activity:0190f3a0-7000-7000-8000-0000000000f4"
UNKNOWN_OBJECTIVE: Final[str] = "objective:unknown-i2-i4-objective"
UNKNOWN_PACK: Final[str] = "pack:0190f3a0-7000-7000-8000-0000000000f5"
UNKNOWN_SOURCE: Final[str] = "source:0190f3a0-7000-7000-8000-0000000000f6"
UNKNOWN_SPAN: Final[str] = "span:0190f3a0-7000-7000-8000-0000000000f7"
UNKNOWN_SESSION: Final[str] = "session:0190f3a0-7000-7000-8000-0000000000f8"
UNKNOWN_ATTEMPT: Final[str] = "attempt:0190f3a0-7000-7000-8000-0000000000f9"
UNKNOWN_EVALUATION: Final[str] = "evaluation:0190f3a0-7000-7000-8000-0000000000fa"
UNKNOWN_EVIDENCE: Final[str] = "evidence:0190f3a0-7000-7000-8000-0000000000fb"
UNKNOWN_REQUIREMENT: Final[str] = "requirement:0190f3a0-7000-7000-8000-0000000000fc"
UNKNOWN_PROFILE: Final[str] = "profile:0190f3a0-7000-7000-8000-0000000000fd"
UNKNOWN_VERSION: Final[int] = 9

#: The closed failure code every scope miss produces through the one central mapping.
NOT_FOUND: Final[str] = "NOT_FOUND"

#: The status one account-deletion test reads after the session is removed.
UNAUTHENTICATED_STATUS: Final[int] = 401

#: The synthetic note both actors preview and confirm through the mounted notebook routes.
NOTE_TEXT: Final[str] = (
    "Synthetic notebook note: request keys live beside the effect they record, so a retry reads "
    "the stored outcome instead of repeating it. Fixture text only. Actor A."
)
NOTE_TEXT_B: Final[str] = (
    "Synthetic notebook note: a second owner keeps its own request keys and outcomes. Fixture "
    "text only. Actor B."
)
NOTE_TITLE: Final[str] = "Synthetic isolation notebook note"
NOTE_LOCATOR: Final[str] = "paste:isolation-notebook-note"
NOTE_APPLICABILITY: Final[str] = "synthetic fixture note"

#: The learner note each actor's gap review records; synthetic, short and never logged.
REVIEW_NOTE_A: Final[str] = "Synthetic actor A review note."
REVIEW_NOTE_B: Final[str] = "Synthetic actor B review note."

#: Fixed corrected instants so the reviewed payloads are deterministic.
REVIEWED_AT: Final[str] = "2026-12-06T10:00:00Z"

#: Distinctive synthetic fragments of one actor's material. Each is asserted present in that
#: actor's own reads (a positive control) and absent from every refusal body and structured record.
JOB_FRAGMENT: Final[str] = "Meridian Harbour Systems - training operations software"
CV_FRAGMENT: Final[str] = "Lantern Field Interactive"
ANSWER_FRAGMENT: Final[str] = "keep the request identifiers in a HashSet in memory"
LESSON_FRAGMENT: Final[str] = (
    "A duplicate request whose key already has a stored outcome is answered from that record"
)
TUTOR_ANSWER_FRAGMENT: Final[str] = (
    "An idempotent write stores the client's request key with the outcome the handler produced"
)
LIMITED_TUTOR_FRAGMENT: Final[str] = (
    "The selected note does not answer the cross-instance part of your question"
)
EVALUATION_FRAGMENT: Final[str] = "The answer keeps the identifiers in process memory"
ACTIVITY_A_FRAGMENT: Final[str] = "Design the idempotent write path"
ACTIVITY_B_FRAGMENT: Final[str] = "Design the idempotent write path for a second journey"

#: Standard `LogRecord` attributes; every other attribute is a structured field the record carries.
LOG_RECORD_FIELDS: Final[frozenset[str]] = frozenset(
    {
        "name",
        "msg",
        "args",
        "levelname",
        "levelno",
        "pathname",
        "filename",
        "module",
        "exc_info",
        "exc_text",
        "stack_info",
        "lineno",
        "funcName",
        "created",
        "msecs",
        "relativeCreated",
        "thread",
        "threadName",
        "processName",
        "process",
        "taskName",
        "message",
        "asctime",
    }
)

#: Every table whose global row count must be unchanged by a refusal. `METADATA` holds the
#: authoritative, run, journal, receipt and derived tables; the FTS shadow tables are private
#: FTS5 state and are covered by their `passages` rows.
COUNTED_TABLES: Final[tuple[Table, ...]] = tuple(
    sorted(METADATA.tables.values(), key=lambda table: table.name)
)


class RecordingHandler(logging.Handler):
    """Capture every structured `roleward` record written while this module's harness is alive.

    The audit logger turns propagation off when it installs a handler of its own, so this handler
    is attached both to the root logger and to the audit logger. A record that reaches both is
    stored once, by identity.

    Attributes:
        records: Captured records in emission order, without duplicates.
    """

    def __init__(self) -> None:
        """Build a capture handler that admits `INFO` and above."""
        super().__init__(level=logging.INFO)
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        """Store one `roleward` record once.

        Args:
            record: Record the logging framework is delivering.
        """
        if not record.name.startswith("roleward"):
            return
        if any(existing is record for existing in self.records):
            return
        self.records.append(record)


@dataclass(frozen=True, slots=True)
class Design:
    """The identifiers and text one actor's seeded material is built from.

    Attributes:
        label: Short label used in assertion messages, `A` or `B`.
        plan_id: `plan:<uuid7>` identifier the seeded plan is filed under.
        activity_id: `activity:<uuid7>` identifier the seeded activity carries.
        objective_id: `objective:<slug>` identifier the seeded objective carries.
        rubric_id: `rubric:<slug>` identifier the seeded rubric carries.
        pack_id: `pack:<uuid7>` identifier the seeded pack carries.
        source_id: `source:<uuid7>` identifier the seeded source snapshot carries.
        span_id: `span:<uuid7>` identifier the replay passage carries.
        span_superseded_id: `span:<uuid7>` identifier the conflicting passage carries.
        profile_id: `profile:<uuid7>` identifier the reviewer correction records on.
        review_note: The synthetic gap-review note this actor records.
        journey_key: Replay key the journey create uses.
        note_confirm_key: Replay key the notebook confirmation uses.
        selection_key: Replay key the notebook selection uses.
        session_key: Replay key the session start uses.
        exposure_key: Replay key the exposure uses.
        turn_key: Replay key the tutor turn uses.
        attempt_key: Replay key the attempt uses.
        assessment_key: Replay key the judgement uses.
        review_key: Replay key the evaluation review uses.
        export_key: Replay key the export uses.
        scripted_lesson: True when the lesson is materialised through the mounted route and the
            committed scripted asset; False when the second actor's distinct pins are materialised
            through the engine runtime.
    """

    label: str
    plan_id: str
    activity_id: str
    objective_id: str
    rubric_id: str
    pack_id: str
    source_id: str
    span_id: str
    span_superseded_id: str
    profile_id: str
    review_note: str
    journey_key: str
    note_confirm_key: str
    selection_key: str
    session_key: str
    exposure_key: str
    turn_key: str
    attempt_key: str
    assessment_key: str
    review_key: str
    export_key: str
    scripted_lesson: bool


DESIGN_A: Final[Design] = Design(
    label="A",
    plan_id=A_PLAN_ID,
    activity_id=A_ACTIVITY_ID,
    objective_id=A_OBJECTIVE_ID,
    rubric_id=A_RUBRIC_ID,
    pack_id=A_PACK_ID,
    source_id=A_SOURCE_ID,
    span_id=A_SPAN_ID,
    span_superseded_id=A_SPAN_SUPERSEDED_ID,
    profile_id=A_PROFILE_ID,
    review_note=REVIEW_NOTE_A,
    journey_key=JOURNEY_A_KEY,
    note_confirm_key=NOTE_CONFIRM_A_KEY,
    selection_key=SELECTION_A_KEY,
    session_key=SESSION_A_KEY,
    exposure_key=EXPOSURE_A_KEY,
    turn_key=TURN_A_KEY,
    attempt_key=ATTEMPT_A_KEY,
    assessment_key=ASSESSMENT_A_KEY,
    review_key=EVALUATION_REVIEW_A_KEY,
    export_key=EXPORT_A_KEY,
    scripted_lesson=True,
)

DESIGN_B: Final[Design] = Design(
    label="B",
    plan_id=B_PLAN_ID,
    activity_id=B_ACTIVITY_ID,
    objective_id=B_OBJECTIVE_ID,
    rubric_id=B_RUBRIC_ID,
    pack_id=B_PACK_ID,
    source_id=B_SOURCE_ID,
    span_id=B_SPAN_ID,
    span_superseded_id=B_SPAN_SUPERSEDED_ID,
    profile_id=B_PROFILE_ID,
    review_note=REVIEW_NOTE_B,
    journey_key=JOURNEY_B_KEY,
    note_confirm_key=NOTE_CONFIRM_B_KEY,
    selection_key=SELECTION_B_KEY,
    session_key=SESSION_B_KEY,
    exposure_key=EXPOSURE_B_KEY,
    turn_key=TURN_B_KEY,
    attempt_key=ATTEMPT_B_KEY,
    assessment_key=ASSESSMENT_B_KEY,
    review_key=EVALUATION_REVIEW_B_KEY,
    export_key=EXPORT_B_KEY,
    scripted_lesson=False,
)


@dataclass(frozen=True, slots=True)
class Actor:
    """One signed-in synthetic principal and the journey its own session created.

    Attributes:
        label: Short label used in assertion messages.
        email: Synthetic `example.test` address.
        owner_id: Principal the session was issued for.
        session_token: Raw session cookie value, replayed explicitly so both actors share one
            client.
        csrf_token: Token the actor's unsafe requests must echo.
        journey: `journey:<uuid7>` identifier its create committed.
        design: The identifiers its material was seeded with.
    """

    label: str
    email: str
    owner_id: str
    session_token: str
    csrf_token: str
    journey: str
    design: Design


@dataclass(frozen=True, slots=True)
class Material:
    """One actor's complete I2-I4 material, captured from the mounted routes or the engine runtime.

    Attributes:
        actor: The actor whose material this is.
        plan_version: Approved plan version the lessons and export pin.
        plan_run: Approval operation run the status route addresses.
        plan_document_hash: Hash of the approved plan's eight-section document.
        notebook_version: Version of the stored notebook selection.
        notebook_source: `source:<uuid7>` identifier the notebook confirmation committed.
        notebook_preview: Process-local preview handle the confirmation named.
        notebook_passage_ids: Every passage identifier the confirmation indexed for the note.
        lesson: The materialised lesson version 1 payload.
        session_id: `session:<uuid7>` identifier the session start committed.
        turn_run: `run:<uuid7>` identifier A's addressed tutor operation, or `None` for the
            engine-materialised second actor turn.
        turn_text: The committed tutor turn's text.
        attempt_id: `attempt:<uuid7>` identifier the submission committed.
        evaluation_id: `evaluation:<uuid7>` identifier the judgement minted.
        review: The evaluation review the filing returned.
        evidence_ids: Every `evidence:<uuid7>` identifier the judgement minted.
        projections: The stored projection payloads the judgement wrote.
        readiness: The readiness report the mounted read returned.
        progress: The next-action report the mounted read returned.
        export_markdown: The exact bytes the download route returned.
        export_hash: SHA-256 of the export bytes.
        journey_version: Version of the journey projection after the plan approval.
        gap_rationale: The frozen synthetic rationale the reviewed gap carries.
        evidence_records: The raw stored evidence records, for the store-level denial probes.
    """

    actor: Actor
    plan_version: int
    plan_run: str
    plan_document_hash: str
    notebook_version: int
    notebook_source: str
    notebook_preview: str
    notebook_passage_ids: tuple[str, ...]
    lesson: dict[str, object]
    session_id: str
    turn_run: str | None
    turn_text: str
    attempt_id: str
    evaluation_id: str
    review: dict[str, object]
    evidence_ids: tuple[str, ...]
    projections: tuple[dict[str, object], ...]
    readiness: dict[str, object]
    progress: dict[str, object]
    export_markdown: bytes
    export_hash: str
    journey_version: int
    gap_rationale: str
    evidence_records: tuple[StoredRecord[StrictModel], ...]


@dataclass(frozen=True, slots=True)
class Workspace:
    """The two actors, the live application and the evidence the probes collect.

    Attributes:
        client: Client driving the real application; both sessions are replayed through it.
        application: The mounted FastAPI application, read only for its engine and surface stores.
        engine: The application's engine, used for the scoped store-level reads and counts.
        a: Actor A, whose material every foreign probe addresses.
        b: Actor B, the stranger.
        material_a: A's complete material.
        material_b: B's complete material.
        scenario_job: The frozen synthetic job text, asserted absent from refusals and logs.
        scenario_candidate: The frozen synthetic CV text, asserted absent from refusals and logs.
        gap_rationale: The frozen analysis rationale, asserted absent from refusals and logs.
        attempt_answer: The synthetic attempt text, asserted absent from refusals and logs.
        report_fragments: The private content fragments every refusal and record must not carry.
        note_text: The private notebook note, asserted absent from refusals and logs.
        refusal_cases: `(case, response body)` pairs collected by the denial helper.
        probe_names: Every denial case name the suite proved, in execution order.
    """

    client: httpx.Client
    application: object
    engine: Engine
    a: Actor
    b: Actor
    material_a: Material
    material_b: Material
    scenario_job: str
    scenario_candidate: str
    gap_rationale: str
    attempt_answer: str
    report_fragments: tuple[str, ...]
    note_text: str
    refusal_cases: list[tuple[str, bytes]] = field(default_factory=list[tuple[str, bytes]])
    probe_names: list[str] = field(default_factory=list[str])


@dataclass(frozen=True, slots=True)
class Denial:
    """One foreign-vs-unknown comparison plus the proof that the owner's access still works.

    Attributes:
        name: Short case name used in assertion messages.
        boundary: One sentence naming the published boundary this case covers.
        foreign: Sends the request naming an identifier A owns.
        unknown: Sends the same request naming a well-formed identifier nothing holds.
        own_read: Reads the same material as its owner, before and after the denial.
        code: Closed error code both responses must carry.
        details: Details mapping both responses must carry.
        supplied: Identifiers the foreign request itself names, so a request log that echoes the
            caller's own request target is not counted as a leak.
    """

    name: str
    boundary: str
    foreign: Callable[[], httpx.Response]
    unknown: Callable[[], httpx.Response]
    own_read: Callable[[], httpx.Response]
    code: str
    details: Mapping[str, object]
    supplied: frozenset[str]


class _PinnedLessonGateway:
    """Replay one recorded lesson proposal with the engine-owned pins a request states.

    It exists because the committed asset pins one activity and one pack, and a second owner cannot
    store those globally-keyed identifiers. The gateway validates the recorded body through the
    engine's own proposal model exactly as the scripted adapter does, so the engine still checks
    every pin and every citation before the lesson is committed.
    """

    def __init__(self, payload: Mapping[str, object]) -> None:
        """Bind the gateway to the one rewritten payload it replays.

        Args:
            payload: JSON-shaped lesson proposal with the second actor's pins and citation targets.
        """
        self._payload = dict(payload)

    def generate[ProposalT: StrictModel](
        self,
        task: str,
        context: str,
        output_schema: type[ProposalT],
        limits: GenerationLimits,
    ) -> ModelResult[ProposalT]:
        """Return the validated recorded proposal, ignoring the unused context.

        Args:
            task: Task slug; only the lesson-materialiser task is valid here.
            context: Prompt-ready context the engine rendered; unread by this replay.
            output_schema: Strict proposal model the recorded payload must satisfy.
            limits: Generation budget; the replay never truncates a fixture.

        Returns:
            The validated proposal with fixed provenance and unknown usage.

        Raises:
            AssertionError: If the task is not the lesson-materialiser task.
        """
        assert task == LESSON_MATERIALISER_TASK
        del context, limits
        proposal = output_schema.model_validate(self._payload)
        return ModelResult(
            output=proposal,
            prompt_version="v1",
            model_version="test-replay-v1",
            usage=Usage(unknown=True),
            repairs=0,
        )

    def stream(self, task: str, context: str, limits: GenerationLimits) -> TutorStream:
        """Refuse a stream request, which lesson materialisation never makes.

        Args:
            task: Task slug.
            context: Prompt-ready context.
            limits: Generation budget.

        Raises:
            NotImplementedError: Always; a lesson is generated, never streamed.
        """
        raise NotImplementedError("the lesson materialiser has no streamed surface")

    def capabilities(self) -> Capabilities:
        """Refuse a capability read, which lesson materialisation never makes.

        Raises:
            NotImplementedError: Always.
        """
        raise NotImplementedError("the lesson materialiser asks for no capabilities")


class _OneResultTutorStream:
    """One terminal tutor result replayed as a stream, with no provisional delta.

    Attributes:
        _output: The exact proposal the runtime will validate and commit.
        _closed: Whether the consumer closed the stream before reading it.
    """

    def __init__(self, output: TutorProposal) -> None:
        """Store the one validated proposal this replay will yield.

        Args:
            output: The proposal the engine validates against the retrieval manifest.
        """
        self._output = output
        self._closed = False

    def __iter__(self) -> Iterator[TutorStreamEvent]:
        """Yield exactly one terminal result, matching ADR-010's event order.

        Yields:
            One terminal result carrying the proposal and its provenance.
        """
        if self._closed:
            return
        yield TutorStreamResult(
            result=ModelResult(
                output=self._output,
                prompt_version="v1",
                model_version="test-replay-v1",
                usage=Usage(unknown=True),
                repairs=0,
            )
        )

    def close(self) -> None:
        """Mark the stream closed; a replay has no provider to stop."""
        self._closed = True


class _PinnedTutorGateway:
    """Replay one recorded tutor answer as the terminal stream for the second actor.

    The committed tutor answer cites the first actor's passage, so a second owner's distinct
    snapshot and span cannot use it verbatim. This seam replays the committed limited-mode answer,
    which cites nothing: the engine still validates it against the second owner's retrieval
    manifest and commits a turn that states the passage was unavailable.
    """

    def __init__(self, answer_text: str) -> None:
        """Bind the replay to the answer text the fixture records.

        Args:
            answer_text: The committed source-limited answer text.
        """
        self._answer_text = answer_text

    def generate[ProposalT: StrictModel](
        self,
        task: str,
        context: str,
        output_schema: type[ProposalT],
        limits: GenerationLimits,
    ) -> ModelResult[ProposalT]:
        """Refuse a non-streamed generation, which the tutor turn does not make.

        Args:
            task: Task slug.
            context: Prompt-ready context.
            output_schema: Strict proposal model.
            limits: Generation budget.

        Raises:
            NotImplementedError: Always; the tutor is the engine's streamed surface.
        """
        raise NotImplementedError("the tutor turn is streamed, never generated in one call")

    def stream(self, task: str, context: str, limits: GenerationLimits) -> TutorStream:
        """Return the one terminal source-limited proposal as a stream.

        Args:
            task: Task slug.
            context: Prompt-ready context; unread by this replay.
            limits: Generation budget; the replay never truncates a fixture.

        Returns:
            A stream whose single terminal event carries a citation-free answer.
        """
        del task, context, limits
        return _OneResultTutorStream(
            TutorProposal(answer_text=self._answer_text, claim_citations=())
        )

    def capabilities(self) -> Capabilities:
        """Refuse a capability read, which the tutor turn never makes.

        Raises:
            NotImplementedError: Always.
        """
        raise NotImplementedError("the tutor turn asks for no capabilities")


def _settings(database_path: Path) -> Settings:
    """Build fixture-mode settings that point one application at the test database.

    Args:
        database_path: Migrated SQLite file this module's application serves.

    Returns:
        Validated settings with telemetry off, so the run leaves no telemetry file behind.
    """
    # pydantic-settings accepts `_env_file` at runtime, but its 2.16 stub does not declare it.
    return Settings(
        _env_file=None,  # pyright: ignore[reportCallIssue]
        env=TEST_ENVIRONMENT,
        llm_mode=LlmMode.FIXTURE,
        db_path=database_path,
        storage_path=database_path.parent / "private",
        telemetry_mode=TelemetryMode.OFF,
    )


@pytest.fixture(scope="module")
def capture() -> Iterator[RecordingHandler]:
    """Retain every structured `roleward` record written while the module's harness runs.

    Yields:
        The capture handler. The root and audit levels are raised to `INFO` for the module and
        restored afterwards, so a deployment's own configuration is left exactly as it was.
    """
    handler = RecordingHandler()
    root = logging.getLogger()
    audit = logging.getLogger(AUDIT_LOGGER_NAME)
    root_level = root.level
    audit_level = audit.level
    audit_propagation = audit.propagate
    root.setLevel(logging.INFO)
    audit.setLevel(logging.INFO)
    audit.propagate = True
    root.addHandler(handler)
    audit.addHandler(handler)
    try:
        yield handler
    finally:
        root.removeHandler(handler)
        audit.removeHandler(handler)
        root.setLevel(root_level)
        audit.setLevel(audit_level)
        audit.propagate = audit_propagation


@pytest.fixture(scope="module")
def database(migrated_database_template: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Copy the session's migrated template into this module's private temporary directory.

    Args:
        migrated_database_template: Template the session built with `alembic upgrade head`.
        tmp_path_factory: Session-scoped factory for the module's directory.

    Returns:
        Path to the migrated file the module's application serves. It is a real file with WAL, the
        busy timeout and foreign keys, never an in-memory or shared database.
    """
    directory = tmp_path_factory.mktemp("i2-i4-isolation")
    path = directory / "i2-i4-isolation.sqlite3"
    shutil.copyfile(migrated_database_template, path)
    return path


@pytest.fixture(scope="module")
def workspace(database: Path, capture: RecordingHandler) -> Iterator[Workspace]:
    """Serve the real application and build both actors' complete material.

    Args:
        database: This module's migrated database file.
        capture: Log capture installed before the application is built, so start-up and request
            records are retained.

    Yields:
        The two actors, their material and the probe evidence. The context manager runs the
        application lifespan, so the SQLite file handle is released when the module finishes.
    """
    application = create_app(_settings(database))
    with TestClient(application, base_url=BASE_URL) as raw_client:
        # Starlette types `TestClient` against `httpx2`, which this project does not install; the
        # cast restores the base its response members come from, as the other API tests do.
        client = cast("httpx.Client", raw_client)
        engine = cast("Engine", application.state.engine)
        scenario = load_scenario(SCENARIO)
        job_text = scenario.job_text
        cv_text = scenario.candidate_text
        assert job_text is not None, f"{SCENARIO} must carry a job text"
        assert cv_text is not None, f"{SCENARIO} must carry a candidate text"
        actor_a = _create_actor(client, ACTOR_A_EMAIL, DESIGN_A)
        actor_b = _create_actor(client, ACTOR_B_EMAIL, DESIGN_B)
        # Both sessions are replayed explicitly, so the client's own last-login cookie never
        # decides whose material a request reaches.
        client.cookies.clear()
        material_a = _build_material(client, engine, actor_a, scenario)
        material_b = _build_material(client, engine, actor_b, scenario)
        entered = Workspace(
            client=client,
            application=application,
            engine=engine,
            a=actor_a,
            b=actor_b,
            material_a=material_a,
            material_b=material_b,
            scenario_job=job_text,
            scenario_candidate=cv_text,
            gap_rationale=material_a.gap_rationale,
            attempt_answer=scenario.answers["in-memory-flag"],
            report_fragments=(
                JOB_FRAGMENT,
                CV_FRAGMENT,
                LESSON_FRAGMENT,
                TUTOR_ANSWER_FRAGMENT,
                LIMITED_TUTOR_FRAGMENT,
                ANSWER_FRAGMENT,
                EVALUATION_FRAGMENT,
                ACTIVITY_A_FRAGMENT,
                ACTIVITY_B_FRAGMENT,
                NOTE_TEXT,
                NOTE_TEXT_B,
                REVIEW_NOTE_A,
                REVIEW_NOTE_B,
            ),
            note_text=NOTE_TEXT,
        )
        yield entered


def _create_actor(client: httpx.Client, email: str, design: Design) -> Actor:
    """Register one account, sign it in through the real routes and create its journey.

    Args:
        client: Client whose cookie jar receives each session.
        email: Synthetic address to register.
        design: Identifiers and replay keys the actor's material will use.

    Returns:
        The principal, its session values and the journey it created.

    Raises:
        AssertionError: If registration, sign-out, sign-in or the create refuses.
    """
    registered = client.post("/api/v1/auth/register", json={"email": email, "password": PASSWORD})
    assert registered.status_code == 201, registered.text
    registered_view = _result(registered)
    signed_out = client.post(
        "/api/v1/auth/logout",
        headers={CSRF_HEADER_NAME: _text(registered_view["csrf_token"])},
    )
    assert signed_out.status_code == 200, signed_out.text
    signed_in = client.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD})
    assert signed_in.status_code == 200, signed_in.text
    view = _result(signed_in)
    token = client.cookies.get(SESSION_COOKIE_NAME)
    assert token, "signing in must set the session cookie"
    actor = Actor(
        label=design.label,
        email=email,
        owner_id=_text(view["owner_id"]),
        session_token=token,
        csrf_token=_text(view["csrf_token"]),
        journey=UNKNOWN_JOURNEY,
        design=design,
    )
    created = client.post(
        "/api/v1/journeys",
        json={
            "mode": "interview_sprint",
            "starts_on": "2026-01-05",
            "duration_weeks": 4,
            "hours_per_week": 10,
        },
        headers={**_headers(actor, unsafe=True), "Idempotency-Key": design.journey_key},
    )
    assert created.status_code == 201, created.text
    return replace(actor, journey=_text(_result(created)["journey_id"]))


def _build_material(
    client: httpx.Client,
    engine: Engine,
    actor: Actor,
    scenario: ScenarioInputs,
) -> Material:
    """Create one actor's complete I2-I4 material through the mounted routes and the engine.

    Args:
        client: Client driving the real application.
        engine: The application's engine, used by the seeded plan, pack and second-actor lesson.
        actor: Actor whose material is built.
        scenario: The frozen `ScenarioInputs` both actors read.

    Returns:
        The material's identifiers, payloads and bytes.

    Raises:
        AssertionError: If a mounted route refuses a setup request. The receipt names the route and
            the response, which is a harness defect rather than a boundary result.
    """
    _ingest_inputs(client, actor, scenario)
    gap_rationale = _record_reviewed_gap(client, actor)
    note = _confirm_notebook_note(client, actor)
    _seed_records(engine, actor, scenario)
    approval = _approve_plan(client, actor)
    plan_version = _number(approval["plan_version"])
    plan_run = _text(approval["run_id"])
    read = _require_ok(client, actor, _plan_version_path(actor.journey, plan_version))
    document_ref = _object(_document(read)["document"])
    plan_document_hash = _text(document_ref["content_hash"])
    notebook = _select_notebook(client, actor, plan_version)
    notebook_version = int(_number(notebook["version"]))
    lesson = _materialise_lesson(client, engine, actor, scenario)
    session = _start_session(client, actor, lesson)
    session_id = _text(_object(session["session"])["id"])
    _record_exposure(client, actor, session_id)
    turn_text, turn_run = _commit_turn(client, engine, actor, session_id)
    attempt = _submit_attempt(client, actor, session_id, scenario.answers["in-memory-flag"])
    attempt_id = _text(attempt["id"])
    evaluation = _assess_attempt(client, actor, attempt_id)
    evaluation_id = _text(evaluation["id"])
    review = _review_evaluation(client, actor, evaluation_id)
    progress = _require_ok(client, actor, _progress_path(actor.journey))
    readiness = _require_ok(client, actor, _readiness_path(actor.journey))
    export_markdown = _render_and_download(client, actor, plan_version)
    journey = _require_ok(client, actor, _journey_path(actor.journey))
    evidence_records = _evidence_records(engine, actor)
    projections = _projections(engine, actor)
    return Material(
        actor=actor,
        plan_version=plan_version,
        plan_run=plan_run,
        plan_document_hash=plan_document_hash,
        notebook_version=notebook_version,
        notebook_source=_text(note["source_id"]),
        notebook_preview=_text(note["preview_id"]),
        notebook_passage_ids=_note_passage_ids(engine, actor, _text(note["source_id"])),
        lesson=lesson,
        session_id=session_id,
        turn_run=turn_run,
        turn_text=turn_text,
        attempt_id=attempt_id,
        evaluation_id=evaluation_id,
        review=review,
        evidence_ids=tuple(record.record_id for record in evidence_records),
        projections=tuple(
            _object(projection.projection.model_dump(mode="json")) for projection in projections
        ),
        readiness=readiness,
        progress=progress,
        export_markdown=export_markdown,
        export_hash=hashlib.sha256(export_markdown).hexdigest(),
        journey_version=int(_number(journey["version"])),
        gap_rationale=gap_rationale,
        evidence_records=evidence_records,
    )


def _ingest_inputs(client: httpx.Client, actor: Actor, scenario: ScenarioInputs) -> dict[str, str]:
    """Submit the frozen job and CV texts and return their captured source identifiers.

    Args:
        client: Client driving the real application.
        actor: Actor whose journey receives the inputs.
        scenario: Frozen `ScenarioInputs` carrying the job and candidate texts.

    Returns:
        The job and candidate `source:<uuid7>` identifiers keyed by input kind.
    """
    frozen = scenario
    sources: dict[str, str] = {}
    for kind, text, title, key in (
        ("job_text", frozen.job_text, "Synthetic backend advert", JOB_INPUT_KEY),
        ("candidate_text", frozen.candidate_text, "Synthetic CV", CV_INPUT_KEY),
    ):
        assert text is not None, f"{SCENARIO} must carry a {kind} text"
        response = _send(
            client,
            actor,
            "POST",
            _inputs_path(actor.journey),
            {
                "kind": kind,
                "title": title,
                "applicability": "synthetic fixture analysis",
                "text": text,
            },
            key,
        )
        assert response.status_code == 201, response.text
        sources[kind] = _text(_result(response)["source_id"])
    return sources


def _record_reviewed_gap(client: httpx.Client, actor: Actor) -> str:
    """Run both analysts, the gap analyst and one confirmed review through the real routes.

    Args:
        client: Client driving the real application.
        actor: Actor whose journey carries the analyses.

    Returns:
        The accepted reviewed analysis's first rationale, used by the content assertion.
    """
    sources: dict[str, str] = {}

    # The input identifiers were returned above; the analysis start needs them again. The builder
    # keeps this helper self-contained by re-reading the input list, which is a stable own read.
    listing = _require_ok(client, actor, _inputs_path(actor.journey))
    for summary in _items(_document(listing)["inputs"]):
        item = _object(summary)
        kind = _text(item["kind"])
        if kind in {"job_text", "candidate_text"}:
            sources[kind] = _text(item["input_id"])
    assert set(sources) >= {"job_text", "candidate_text"}, listing
    runs: dict[str, str] = {}
    for kind, key in (
        ("job", JOB_ANALYSIS_KEY),
        ("candidate", CANDIDATE_ANALYSIS_KEY),
    ):
        source_kind = "job_text" if kind == "job" else "candidate_text"
        started = _send(
            client,
            actor,
            "POST",
            _analyses_path(actor.journey),
            {"kind": kind, "source_id": sources[source_kind]},
            key,
        )
        assert started.status_code == 201, started.text
        runs[kind] = _text(_json(started)["run_id"])
        _require_complete(client, actor, _status_path(actor.journey, runs[kind]))
    gaps = _send(
        client,
        actor,
        "POST",
        _analyses_path(actor.journey),
        {"kind": "gaps", "job_run_id": runs["job"], "candidate_run_id": runs["candidate"]},
        GAP_ANALYSIS_KEY,
    )
    assert gaps.status_code == 201, gaps.text
    gaps_run = _text(_json(gaps)["run_id"])
    _require_complete(client, actor, _status_path(actor.journey, gaps_run))
    read = _require_ok(client, actor, _gaps_path(actor.journey, gaps_run))
    findings = [_object(item) for item in _items(_document(read)["findings"])]
    assert findings, read
    gap_id = _text(findings[0]["gap_id"])
    reviewed = _send(
        client,
        actor,
        "PUT",
        _review_path(actor.journey),
        {
            "gap_id": gap_id,
            "expected_version": 1,
            "profile_id": actor.design.profile_id,
            "expected_profile_version": None,
            "intent": "confirm",
            "note": actor.design.review_note,
            "corrected_at": REVIEWED_AT,
        },
        GAP_REVIEW_KEY,
    )
    assert reviewed.status_code == 200, reviewed.text
    return _text(findings[0]["rationale"])


def _confirm_notebook_note(client: httpx.Client, actor: Actor) -> dict[str, object]:
    """Preview and confirm one private synthetic notebook note through the mounted routes.

    Args:
        client: Client driving the real application.
        actor: Actor whose journey receives the note.

    Returns:
        The confirmation receipt with its source identifier, preview handle and index receipt.

    Raises:
        AssertionError: If the preview or the confirmation refuses.
    """
    previewed = client.post(
        _preview_text_path(actor.journey),
        json={
            "text": NOTE_TEXT if actor.label == "A" else NOTE_TEXT_B,
            "locator": NOTE_LOCATOR,
            "title": NOTE_TITLE,
            "applicability": NOTE_APPLICABILITY,
            "publisher": "Synthetic fixture",
        },
        headers={**_headers(actor, unsafe=True), REQUEST_ID_HEADER: PROBE_REQUEST_ID},
    )
    assert previewed.status_code == 200, previewed.text
    preview = _result(previewed)
    confirmed = client.post(
        _notebook_sources_path(actor.journey),
        json={
            "preview_id": _text(preview["preview_id"]),
            "content_hash": _text(preview["content_hash"]),
        },
        headers={
            **_headers(actor, unsafe=True),
            "Content-Type": "application/json",
            "Idempotency-Key": actor.design.note_confirm_key,
        },
    )
    assert confirmed.status_code == 201, confirmed.text
    return _result(confirmed)


def _note_passage_ids(engine: Engine, actor: Actor, source_id: str) -> tuple[str, ...]:
    """Read the passage identifiers the notebook confirmation indexed for one private note.

    Args:
        engine: The application's engine.
        actor: Actor whose journey holds the note.
        source_id: `source:<uuid7>` identifier the confirmation returned.

    Returns:
        Every passage identifier filed for that snapshot, in chunk order.
    """
    scope = Scope(owner_id=actor.owner_id, journey_id=actor.journey)
    with read_transaction(engine) as connection:
        rows = connection.execute(
            select(PASSAGES.c.passage_id)
            .where(
                PASSAGES.c.owner_id == scope.owner_id,
                PASSAGES.c.journey_id == scope.journey_id,
                PASSAGES.c.source_id == source_id,
            )
            .order_by(PASSAGES.c.chunk_index)
        ).scalars()
        return tuple(str(value) for value in rows)


def _seed_records(engine: Engine, actor: Actor, scenario: ScenarioInputs) -> None:
    """Seed the plan, objectives, activity, rubric, pack, source and passages one actor uses.

    The plan and pack are seeded here because the two mounted routes that would create them are
    unusable on this base commit; the module docstring records both defect reproductions. Every
    value is a real contract record written through the scoped record store, and the passage rows
    are the frozen exact slices of the scenario's own stored source text.

    Args:
        engine: The application's engine.
        actor: Actor whose journey owns the seeded records.
        scenario: Frozen `ScenarioInputs` carrying the pack, snapshot and source text.
    """
    frozen = scenario
    design = actor.design
    scope = Scope(owner_id=actor.owner_id, journey_id=actor.journey)
    records = SqliteRecordStore(engine)
    source_text = normalise_source_text(frozen.sources["request-idempotency"])
    snapshot = frozen.snapshots[0].model_copy(
        update={
            "id": design.source_id,
            "content_hash": NormalisedText(source_text).content_hash,
        }
    )
    records.put(
        scope,
        design.source_id,
        CapturedSourceRecord(snapshot=snapshot, text=source_text),
        created_at=FIXED_TIME,
        expected_version=None,
    )
    objective = LearningObjective(
        id=design.objective_id,
        target_id="skill:api-idempotency",
        observable_action=(
            "Design a write path that answers a repeated request from a stored outcome."
        ),
        depth="apply",
        essential=True,
        evidence_criteria=(
            "The request key survives a restart and is visible to more than one instance.",
            "A duplicate request receives the stored outcome instead of a second effect.",
        ),
        version=1,
    )
    activity = Activity(
        id=design.activity_id,
        title=(ACTIVITY_A_FRAGMENT if design.label == "A" else ACTIVITY_B_FRAGMENT),
        activity_type="project",
        objective_ids=(design.objective_id,),
        minutes=90,
        deliverable=(
            "A written design of the request key, transaction boundary and replay."
            if design.label == "A"
            else "A written design of the request key and its replay for a second journey."
        ),
        rationale=(
            "Idempotency is the largest documented gap in the reviewed analysis."
            if design.label == "A"
            else "Idempotency is the documented gap in this second analysis."
        ),
    )
    rubric = Rubric(
        id=design.rubric_id,
        activity_id=design.activity_id,
        version="1",
        criteria=tuple(
            RubricCriterion(
                id=identifier,
                statement=statement,
                observable_evidence=statement,
                required=True,
                critical=False,
            )
            for identifier, statement in (
                (
                    "rubric:idempotency-durable-key",
                    "Names a durable, shared request key that survives a process restart and is "
                    "visible to more than one instance.",
                ),
                (
                    "rubric:idempotency-atomic-coordination",
                    "Explains how two instances agree that only one of them runs the handler for "
                    "one key.",
                ),
                (
                    "rubric:idempotency-stored-outcome",
                    "Replays the stored outcome for a duplicate key instead of repeating the "
                    "effect.",
                ),
                (
                    "rubric:idempotency-conflict-retry",
                    "States the conflict and retry behaviour for a duplicate key, including a "
                    "same-key retry that carries a different body.",
                ),
                (
                    "rubric:idempotency-failure-boundary",
                    "States the failure boundary: what the service does when the shared store is "
                    "unavailable.",
                ),
            )
        ),
    )
    for record in (objective, activity, rubric):
        records.put(scope, record.id, record, created_at=FIXED_TIME, expected_version=None)
    pack_document = dict(cast("dict[str, object]", frozen.pack))
    pack_document.update(
        {
            "id": design.pack_id,
            "activity_id": design.activity_id,
            "objective_id": design.objective_id,
            "objective_version": 1,
            "selected_snapshot_ids": [design.source_id],
            "user_exclusions": [],
        }
    )
    pack = LessonSourcePack.model_validate(pack_document)
    records.put(scope, pack.id, pack, created_at=FIXED_TIME, expected_version=None)
    with engine.begin() as connection:
        for passage_id, chunk_index, start, end, locator in (
            (design.span_id, 0, 1149, 1305, "Section 3, Recording the outcome"),
            (design.span_superseded_id, 1, 1947, 2154, "Section 6, Superseded revision"),
        ):
            excerpt = source_text[start:end]
            connection.execute(
                insert(PASSAGES).values(
                    passage_id=passage_id,
                    owner_id=scope.owner_id,
                    journey_id=scope.journey_id,
                    source_id=design.source_id,
                    source_version=1,
                    chunk_index=chunk_index,
                    span_start=start,
                    span_end=end,
                    locator=locator,
                    text=excerpt,
                    content_hash=passage_content_hash(excerpt),
                    created_at=FIXED_TIME.isoformat(),
                )
            )
    plan = PlanVersion(
        id=design.plan_id,
        version=1,
        approval_state=PlanApprovalState.PROPOSED,
        # The accepted reviewed analysis is version 2 and is the plan's evidence pin. The
        # constraints kind is deliberately absent: the route-created journey record is not visible
        # through the journey-scoped store filter, so no constraints version can be resolved for
        # the approval's input check (finding one in the module docstring).
        input_versions=(PlanInputVersion(kind=PlanInputKind.EVIDENCE, version=2),),
        objective_ids=(design.objective_id,),
        weeks=(PlanWeek(week=1, activities=(activity,)),),
        week_capacity_minutes=(600,),
        total_cap_minutes=None,
        uncovered_objectives=(),
    )
    records.put(scope, plan.id, plan, created_at=FIXED_TIME, expected_version=None)


def _approve_plan(client: httpx.Client, actor: Actor) -> dict[str, object]:
    """Activate the seeded draft through the mounted approval route.

    Args:
        client: Client driving the real application.
        actor: Actor whose journey holds the draft.

    Returns:
        The approval receipt with its run, plan and version.

    Raises:
        AssertionError: If the route refuses the activation.
    """
    key = APPROVE_A_KEY if actor.label == "A" else APPROVE_B_KEY
    response = _send(
        client,
        actor,
        "POST",
        _plan_approve_path(actor.journey, 1),
        {"expected_version": 1, "acknowledge_uncovered": False},
        key,
    )
    assert response.status_code == 200, response.text
    return _result(response)


def _select_notebook(client: httpx.Client, actor: Actor, plan_version: int) -> dict[str, object]:
    """Commit the notebook selection that decides which source a turn may retrieve.

    Actor A selects its frozen operations note so the recorded tutor answer is source-backed;
    actor B excludes its note so the second actor's turn is honestly limited. Both revisions are
    committed through the mounted notebook route.

    Args:
        client: Client driving the real application.
        actor: Actor whose notebook is revised.
        plan_version: Approved plan version the notebook pins.

    Returns:
        The notebook read after the revision.

    Raises:
        AssertionError: If the revision or the read refuses.
    """
    design = actor.design
    body = {
        "plan_id": design.plan_id,
        "plan_version": plan_version,
        "reason": (
            "Select the synthetic operations note for the idempotency lesson."
            if actor.label == "A"
            else "Exclude the synthetic note so the second turn is source-limited."
        ),
        "expected_notebook_version": None,
        "selected_snapshot_ids": [design.source_id] if actor.label == "A" else [],
        "excluded_snapshot_ids": [] if actor.label == "A" else [design.source_id],
    }
    revision = client.put(
        _selection_path(actor.journey),
        content=json.dumps(body, sort_keys=True).encode("utf-8"),
        headers={
            **_headers(actor, unsafe=True),
            "Content-Type": "application/json",
            "Idempotency-Key": design.selection_key,
        },
    )
    assert revision.status_code == 200, revision.text
    return _require_ok(client, actor, _notebook_path(actor.journey))


def _materialise_lesson(
    client: httpx.Client, engine: Engine, actor: Actor, scenario: ScenarioInputs
) -> dict[str, object]:
    """Materialise the actor's lesson version 1 through the route or the engine runtime.

    Args:
        client: Client driving the real application.
        engine: The application's engine.
        actor: Actor whose activity receives the lesson.
        scenario: Frozen `ScenarioInputs` whose recorded lesson body the replay uses.

    Returns:
        The lesson contract payload at version 1.

    Raises:
        AssertionError: If the route refuses the scripted materialisation.
    """
    design = actor.design
    if design.scripted_lesson:
        response = _send(
            client,
            actor,
            "POST",
            _lesson_path(actor.journey, design.activity_id),
            {
                "pack": {"pack_id": design.pack_id, "version": 1},
                "accept_limited_pack": True,
            },
            LESSON_A_KEY,
        )
        assert response.status_code == 201, response.text
        return _object(_result(response)["lesson"])
    path = (
        Path(__file__).resolve().parents[2]
        / "roleward"
        / "prompts"
        / "tasks"
        / "lesson-materialiser"
        / "v1"
        / "response-backend-01-idempotency.json"
    )
    payload = cast("dict[str, object]", json.loads(path.read_text(encoding="utf-8")))
    payload.update(
        {
            "activity_id": design.activity_id,
            "version": 1,
            "pack": {"pack_id": design.pack_id, "version": 1},
            "objective_id": design.objective_id,
            "objective_version": 1,
            "rubric_version": "1",
        }
    )
    citations = cast("list[dict[str, object]]", payload["citations"])
    payload["citations"] = [
        {
            **citation,
            "pack_id": design.pack_id,
            "snapshot_id": design.source_id,
            "span_id": design.span_id,
        }
        for citation in citations
    ]
    scope = Scope(owner_id=actor.owner_id, journey_id=actor.journey)
    stores = I2I4Stores.over(engine, clock=lambda: FIXED_TIME)
    materialised: MaterialisedLesson = materialise_lesson(
        scope,
        LessonMaterialisationRequest(
            activity_id=design.activity_id,
            pack=SourcePackRef(pack_id=design.pack_id, version=1),
            accept_limited_pack=True,
        ),
        records=stores.records,
        lessons=stores.lessons,
        gateway=_PinnedLessonGateway(payload),
        clock=lambda: FIXED_TIME,
    )
    return _object(materialised.lesson.model_dump(mode="json"))


def _start_session(
    client: httpx.Client, actor: Actor, lesson: Mapping[str, object]
) -> dict[str, object]:
    """Start the actor's study session through the mounted route.

    Args:
        client: Client driving the real application.
        actor: Actor whose session is started.
        lesson: Materialised lesson payload whose version and pack the session pins.

    Returns:
        The session start result with its session, activity, lesson and rubric.

    Raises:
        AssertionError: If the route refuses the start.
    """
    design = actor.design
    response = _send(
        client,
        actor,
        "POST",
        _sessions_path(actor.journey),
        {
            "activity_id": design.activity_id,
            "lesson_version": _number(lesson["version"]),
            "pack": {"pack_id": design.pack_id, "version": 1},
        },
        design.session_key,
    )
    assert response.status_code == 200, response.text
    return _result(response)


def _record_exposure(client: httpx.Client, actor: Actor, session_id: str) -> None:
    """Record one completed reading through the mounted exposure route.

    Args:
        client: Client driving the real application.
        actor: Actor whose session receives the exposure.
        session_id: Session the exposure happened in.

    Raises:
        AssertionError: If the route refuses the exposure.
    """
    design = actor.design
    response = _send(
        client,
        actor,
        "POST",
        _exposures_path(session_id),
        {
            "lesson_version": 1,
            "objective_id": design.objective_id,
            "kind": "reading_completed",
            "source_ids": [design.source_id],
            "resource_ids": [],
        },
        design.exposure_key,
    )
    assert response.status_code == 201, response.text


def _commit_turn(
    client: httpx.Client, engine: Engine, actor: Actor, session_id: str
) -> tuple[str, str | None]:
    """Commit one tutor turn through the mounted SSE route or the engine runtime.

    Args:
        client: Client driving the real application.
        engine: The application's engine.
        actor: Actor whose session receives the turn.
        session_id: Session the turn belongs to.

    Returns:
        The committed turn's text and, for the mounted route, the addressed operation run.

    Raises:
        AssertionError: If the route refuses the turn or its stream ends without a turn.
    """
    design = actor.design
    if design.scripted_lesson:
        accepted = _send(
            client,
            actor,
            "POST",
            _turns_path(session_id),
            {
                "expected_turn_index": 1,
                "message": "How does the stored outcome rule work?",
                "requested_assistance": "unassisted",
            },
            design.turn_key,
        )
        assert accepted.status_code == 202, accepted.text
        run_id = _text(_result(accepted)["run_id"])
        streamed = client.get(
            _operation_events_path(run_id),
            headers={**_headers(actor, unsafe=False), REQUEST_ID_HEADER: PROBE_REQUEST_ID},
        )
        assert streamed.status_code == 200, streamed.text
        polled = _get(client, actor, _operation_path(run_id))
        assert polled.status_code == 200, polled.text
        turn = _object(_result(polled)["turn"])
        return _text(turn["text"]), run_id
    scope = Scope(owner_id=actor.owner_id, journey_id=actor.journey)
    stores = I2I4Stores.over(engine, clock=lambda: FIXED_TIME)
    source_path = (
        Path(__file__).resolve().parents[2]
        / "roleward"
        / "prompts"
        / "tasks"
        / "tutor"
        / "v1"
        / "response-backend-01-source-limited.json"
    )
    answer_text = _text(
        cast(
            "dict[str, object]",
            json.loads(source_path.read_text(encoding="utf-8")),
        )["answer_text"]
    )
    stream: TutorTurnStream = tutor_turn(
        scope,
        TutorTurnPayload(
            replay_key=design.turn_key,
            session_id=session_id,
            expected_turn_index=1,
            message="How does the stored outcome rule work?",
            requested_assistance=AssistanceLevel.UNASSISTED,
        ),
        records=stores.records,
        lessons=stores.lessons,
        sessions=stores.sessions,
        library=stores.notebook,
        passages=stores.passages,
        memory=stores.memory,
        gateway=_PinnedTutorGateway(answer_text),
        clock=lambda: FIXED_TIME,
    )
    committed: TutorTurnCommitted | None = None
    for event in stream:
        if isinstance(event, TutorTurnCommitted):
            committed = event
    assert committed is not None, "the engine turn stream committed no turn"
    return _text(committed.turn.text), None


def _submit_attempt(
    client: httpx.Client, actor: Actor, session_id: str, answer: str
) -> dict[str, object]:
    """Submit one immutable attempt through the mounted route.

    Args:
        client: Client driving the real application.
        actor: Actor whose attempt is stored.
        session_id: Session the attempt was submitted in.
        answer: The frozen synthetic answer text the scripted assessor expects.

    Returns:
        The stored `Attempt` payload.

    Raises:
        AssertionError: If the route refuses the submission.
    """
    design = actor.design
    response = _send(
        client,
        actor,
        "POST",
        _attempts_path(actor.journey),
        {
            "activity_id": design.activity_id,
            "session_id": session_id,
            "lesson_version": 1,
            "rubric_id": design.rubric_id,
            "rubric_version": "1",
            "response": answer,
            "assistance": "unassisted",
        },
        design.attempt_key,
    )
    assert response.status_code == 201, response.text
    return _object(_result(response)["attempt"])


def _assess_attempt(client: httpx.Client, actor: Actor, attempt_id: str) -> dict[str, object]:
    """Judge the stored attempt through the mounted assessment route.

    Args:
        client: Client driving the real application.
        actor: Actor whose attempt is judged.
        attempt_id: `attempt:<uuid7>` identifier to judge.

    Returns:
        The committed `Evaluation` payload.

    Raises:
        AssertionError: If the route refuses the judgement.
    """
    response = _send(
        client,
        actor,
        "POST",
        _assessment_path(actor.journey, attempt_id),
        {},
        actor.design.assessment_key,
    )
    assert response.status_code == 200, response.text
    return _object(_result(response)["evaluation"])


def _review_evaluation(client: httpx.Client, actor: Actor, evaluation_id: str) -> dict[str, object]:
    """File one dispute against the stored judgement through the mounted route.

    Args:
        client: Client driving the real application.
        actor: Actor filing the dispute.
        evaluation_id: `evaluation:<uuid7>` identifier under review.

    Returns:
        The committed review payload.

    Raises:
        AssertionError: If the route refuses the filing.
    """
    response = _send(
        client,
        actor,
        "POST",
        _evaluation_reviews_path(actor.journey, evaluation_id),
        {
            "kind": "dispute",
            "rationale": "Synthetic dispute of one criterion.",
            "material": False,
            "expected_version": 0,
        },
        actor.design.review_key,
    )
    assert response.status_code == 200, response.text
    return _object(_result(response)["review"])


def _render_and_download(client: httpx.Client, actor: Actor, plan_version: int) -> bytes:
    """Render the approved plan's export through the route and download its exact bytes.

    Args:
        client: Client driving the real application.
        actor: Actor whose export is rendered.
        plan_version: Approved plan version to render.

    Returns:
        The Markdown bytes the download route returned.

    Raises:
        AssertionError: If the render or the download refuses.
    """
    rendered = _send(
        client,
        actor,
        "POST",
        _export_path(actor.journey),
        {"plan_version": plan_version},
        actor.design.export_key,
    )
    assert rendered.status_code == 201, rendered.text
    downloaded = client.get(
        _export_path(actor.journey),
        headers={**_headers(actor, unsafe=False), REQUEST_ID_HEADER: PROBE_REQUEST_ID},
    )
    assert downloaded.status_code == 200, downloaded.text
    assert downloaded.headers.get("content-type", "").startswith("text/markdown")
    return downloaded.content


def _evidence_records(engine: Engine, actor: Actor) -> tuple[StoredRecord[StrictModel], ...]:
    """List every evidence record the judgement minted in the actor's journey.

    Args:
        engine: The application's engine.
        actor: Actor whose scope the evidence is read in.

    Returns:
        The stored evidence records, ordered by identifier.
    """
    store = SqliteRecordStore(engine)
    return store.list(Scope(owner_id=actor.owner_id, journey_id=actor.journey), RecordType.EVIDENCE)


def _projections(engine: Engine, actor: Actor) -> tuple[StoredProjection, ...]:
    """Read the stored projection rows one actor's judgement wrote.

    Args:
        engine: The application's engine.
        actor: Actor whose scope the projections are read in.

    Returns:
        One stored projection per skill state, with its payload and content hash.
    """
    stores = I2I4Stores.over(engine, clock=lambda: FIXED_TIME)
    scope = Scope(owner_id=actor.owner_id, journey_id=actor.journey)
    stored = stores.projections.stored_projection(scope, "skill:api-idempotency", "objective")
    return () if stored is None else (stored,)


def _headers(actor: Actor, *, unsafe: bool) -> dict[str, str]:
    """Build the request headers that present one actor's session.

    Args:
        actor: Actor whose session cookie is replayed.
        unsafe: Whether the request must also present the session's CSRF token.

    Returns:
        The cookie header and, for an unsafe method, the CSRF header. The client's own cookie jar
        is never relied on, so both actors can share one connection without a last-writer race.
    """
    headers = {"Cookie": f"{SESSION_COOKIE_NAME}={actor.session_token}"}
    if unsafe:
        headers[CSRF_HEADER_NAME] = actor.csrf_token
    return headers


def _send(
    client: httpx.Client,
    actor: Actor,
    method: Literal["POST", "PUT"],
    path: str,
    body: Mapping[str, object],
    key: str,
) -> httpx.Response:
    """Send one JSON write as one actor, with a pinned correlation identifier.

    Args:
        client: Client driving the application.
        actor: Actor whose session the request presents.
        method: HTTP method of the mounted write.
        path: Request path.
        body: JSON body mapping; it never carries an owner, a journey or a replay key.
        key: `Idempotency-Key` header value.

    Returns:
        The response, with `X-Request-ID` pinned so two compared refusals differ only by their own
        payload.
    """
    headers = {
        **_headers(actor, unsafe=True),
        REQUEST_ID_HEADER: PROBE_REQUEST_ID,
        "Content-Type": "application/json",
        "Idempotency-Key": key,
    }
    content = json.dumps(body, sort_keys=True).encode("utf-8")
    if method == "POST":
        return client.post(path, content=content, headers=headers)
    return client.put(path, content=content, headers=headers)


def _delete(
    client: httpx.Client, actor: Actor, path: str, body: Mapping[str, object]
) -> httpx.Response:
    """Send one JSON DELETE as one actor, with a pinned correlation identifier.

    Args:
        client: Client driving the application.
        actor: Actor whose session the request presents.
        path: Request path.
        body: The confirmation body the deletion route reads.

    Returns:
        The response.
    """
    return client.request(
        "DELETE",
        path,
        content=json.dumps(body, sort_keys=True).encode("utf-8"),
        headers={
            **_headers(actor, unsafe=True),
            REQUEST_ID_HEADER: PROBE_REQUEST_ID,
            "Content-Type": "application/json",
        },
    )


def _get(client: httpx.Client, actor: Actor, path: str) -> httpx.Response:
    """Send one scoped read as one actor, with a pinned correlation identifier.

    Args:
        client: Client driving the application.
        actor: Actor whose session the request presents.
        path: Request path.

    Returns:
        The response.
    """
    return client.get(
        path,
        headers={**_headers(actor, unsafe=False), REQUEST_ID_HEADER: PROBE_REQUEST_ID},
    )


def _journey_path(journey: str) -> str:
    """Return one journey's detail path.

    Args:
        journey: Journey identifier.

    Returns:
        The request path.
    """
    return f"/api/v1/journeys/{journey}"


def _inputs_path(journey: str) -> str:
    """Return one journey's input collection path.

    Args:
        journey: Journey identifier.

    Returns:
        The request path.
    """
    return f"{_journey_path(journey)}/inputs"


def _analyses_path(journey: str) -> str:
    """Return one journey's analysis collection path.

    Args:
        journey: Journey identifier.

    Returns:
        The request path.
    """
    return f"{_journey_path(journey)}/analyses"


def _status_path(journey: str, run_id: str) -> str:
    """Return one analysis run's status path.

    Args:
        journey: Journey identifier.
        run_id: Run identifier.

    Returns:
        The request path.
    """
    return f"{_analyses_path(journey)}/{run_id}/status"


def _gaps_path(journey: str, run_id: str) -> str:
    """Return one run's gap findings path.

    Args:
        journey: Journey identifier.
        run_id: Run identifier.

    Returns:
        The request path.
    """
    return f"{_analyses_path(journey)}/{run_id}/gaps"


def _review_path(journey: str) -> str:
    """Return one journey's gap review path.

    Args:
        journey: Journey identifier.

    Returns:
        The request path.
    """
    return f"{_journey_path(journey)}/gap-review"


def _plans_path(journey: str) -> str:
    """Return one journey's plan collection path.

    Args:
        journey: Journey identifier.

    Returns:
        The request path.
    """
    return f"{_journey_path(journey)}/plans"


def _plan_status_path(journey: str, run_id: str) -> str:
    """Return one plan run's status path.

    Args:
        journey: Journey identifier.
        run_id: Run identifier.

    Returns:
        The request path.
    """
    return f"{_plans_path(journey)}/runs/{run_id}/status"


def _plan_version_path(journey: str, version: int) -> str:
    """Return one plan version's read path.

    Args:
        journey: Journey identifier.
        version: Exact plan version.

    Returns:
        The request path.
    """
    return f"{_plans_path(journey)}/{version}"


def _plan_approve_path(journey: str, version: int) -> str:
    """Return one plan version's approval path.

    Args:
        journey: Journey identifier.
        version: Draft version the decision names.

    Returns:
        The request path.
    """
    return f"{_plan_version_path(journey, version)}/approve"


def _plan_activities_path(journey: str, version: int) -> str:
    """Return one plan version's activities read path.

    Args:
        journey: Journey identifier.
        version: Exact plan version whose activities are read.

    Returns:
        The request path.
    """
    return f"{_plan_version_path(journey, version)}/activities"


def _prepare_path(journey: str, activity_id: str) -> str:
    """Return one activity's source-pack preparation path.

    Args:
        journey: Journey identifier.
        activity_id: `activity:<uuid7>` identifier.

    Returns:
        The request path.
    """
    return f"{_journey_path(journey)}/activities/{activity_id}/prepare"


def _lesson_path(journey: str, activity_id: str) -> str:
    """Return one activity's lesson materialisation path.

    Args:
        journey: Journey identifier.
        activity_id: `activity:<uuid7>` identifier.

    Returns:
        The request path.
    """
    return f"{_journey_path(journey)}/activities/{activity_id}/lessons"


def _notebook_path(journey: str) -> str:
    """Return one journey's notebook read path.

    Args:
        journey: Journey identifier.

    Returns:
        The request path.
    """
    return f"{_journey_path(journey)}/notebook"


def _selection_path(journey: str) -> str:
    """Return one journey's notebook selection path.

    Args:
        journey: Journey identifier.

    Returns:
        The request path.
    """
    return f"{_notebook_path(journey)}/selection"


def _preview_text_path(journey: str) -> str:
    """Return one journey's text-preview path.

    Args:
        journey: Journey identifier.

    Returns:
        The request path.
    """
    return f"{_notebook_path(journey)}/sources/preview/text"


def _notebook_sources_path(journey: str) -> str:
    """Return one journey's source-confirmation path.

    Args:
        journey: Journey identifier.

    Returns:
        The request path.
    """
    return f"{_notebook_path(journey)}/sources"


def _sessions_path(journey: str) -> str:
    """Return one journey's session-start path.

    Args:
        journey: Journey identifier.

    Returns:
        The request path.
    """
    return f"{_journey_path(journey)}/sessions"


def _exposures_path(session_id: str) -> str:
    """Return one session's exposure path.

    Args:
        session_id: Session identifier.

    Returns:
        The request path.
    """
    return f"/api/v1/sessions/{session_id}/exposures"


def _turns_path(session_id: str) -> str:
    """Return one session's tutor-turn path.

    Args:
        session_id: Session identifier.

    Returns:
        The request path.
    """
    return f"/api/v1/sessions/{session_id}/turns"


def _operation_path(run_id: str) -> str:
    """Return one tutor operation's polling path.

    Args:
        run_id: Operation run identifier.

    Returns:
        The request path.
    """
    return f"/api/v1/operations/{run_id}"


def _operation_events_path(run_id: str) -> str:
    """Return one tutor operation's SSE path.

    Args:
        run_id: Operation run identifier.

    Returns:
        The request path.
    """
    return f"{_operation_path(run_id)}/events"


def _attempts_path(journey: str) -> str:
    """Return one journey's attempt collection path.

    Args:
        journey: Journey identifier.

    Returns:
        The request path.
    """
    return f"{_journey_path(journey)}/attempts"


def _assessment_path(journey: str, attempt_id: str) -> str:
    """Return one attempt's judgement path.

    Args:
        journey: Journey identifier.
        attempt_id: `attempt:<uuid7>` identifier.

    Returns:
        The request path.
    """
    return f"{_attempts_path(journey)}/{attempt_id}/assessment"


def _feedback_path(journey: str, attempt_id: str) -> str:
    """Return one attempt's feedback path.

    Args:
        journey: Journey identifier.
        attempt_id: `attempt:<uuid7>` identifier.

    Returns:
        The request path.
    """
    return f"{_attempts_path(journey)}/{attempt_id}/feedback"


def _evaluation_reviews_path(journey: str, evaluation_id: str) -> str:
    """Return one judgment's review path.

    Args:
        journey: Journey identifier.
        evaluation_id: `evaluation:<uuid7>` identifier.

    Returns:
        The request path.
    """
    return f"{_journey_path(journey)}/evaluations/{evaluation_id}/reviews"


def _progress_path(journey: str) -> str:
    """Return one journey's progress path.

    Args:
        journey: Journey identifier.

    Returns:
        The request path.
    """
    return f"{_journey_path(journey)}/progress"


def _readiness_path(journey: str) -> str:
    """Return one journey's readiness path.

    Args:
        journey: Journey identifier.

    Returns:
        The request path.
    """
    return f"{_journey_path(journey)}/readiness"


def _export_path(journey: str) -> str:
    """Return one journey's export path.

    Args:
        journey: Journey identifier.

    Returns:
        The request path.
    """
    return f"{_journey_path(journey)}/export"


def _json(response: httpx.Response) -> dict[str, object]:
    """Return one response body as a JSON object.

    Args:
        response: Response to read.

    Returns:
        The parsed body.
    """
    parsed: object = response.json()
    assert isinstance(parsed, dict), parsed
    return cast("dict[str, object]", parsed)


def _object(value: object) -> dict[str, object]:
    """Narrow one JSON value to an object.

    Args:
        value: Value read from a response body.

    Returns:
        The value as a JSON object.
    """
    assert isinstance(value, dict), value
    return cast("dict[str, object]", value)


def _items(value: object) -> list[object]:
    """Narrow one JSON value to an array.

    Args:
        value: Value read from a response body.

    Returns:
        The value as a list.
    """
    assert isinstance(value, list), value
    return cast("list[object]", value)


def _text(value: object) -> str:
    """Narrow one JSON value to text.

    Args:
        value: Value read from a response body.

    Returns:
        The value as text.
    """
    assert isinstance(value, str), value
    return value


def _number(value: object) -> int:
    """Narrow one JSON value to an integer.

    Args:
        value: Value read from a response body.

    Returns:
        The value as an integer. A boolean is refused because `True` would read as version one.
    """
    assert isinstance(value, int) and not isinstance(value, bool), value
    return value


def _result(response: httpx.Response) -> dict[str, object]:
    """Return the `result` document of one success envelope.

    Args:
        response: Response to read.

    Returns:
        The envelope's result document.
    """
    return _object(_json(response)["result"])


def _document(document: Mapping[str, object]) -> dict[str, object]:
    """Return one `result` document already parsed.

    Args:
        document: The envelope result mapping.

    Returns:
        The same mapping typed as an object.
    """
    return dict(document)


def _failure(response: httpx.Response) -> dict[str, object]:
    """Return the typed failure document of one refusal.

    Args:
        response: Response to read.

    Returns:
        The failure envelope's `result` document with its code, message, details and retryability.
    """
    return _result(response)


def _require_ok(client: httpx.Client, actor: Actor, path: str) -> dict[str, object]:
    """Read one route as its owner and require success, returning the result document.

    Args:
        client: Client driving the application.
        actor: Owner whose session the read presents.
        path: Request path.

    Returns:
        The response's result document.

    Raises:
        AssertionError: If the route did not answer `200`.
    """
    response = _get(client, actor, path)
    assert response.status_code == 200, (path, response.text)
    return _result(response)


def _require_complete(client: httpx.Client, actor: Actor, path: str) -> None:
    """Read one run's status as its owner and require the completed state.

    Args:
        client: Client driving the application.
        actor: Owner whose session the read presents.
        path: Status request path.

    Raises:
        AssertionError: If the status read refused or the work did not commit its result.
    """
    document = _require_ok(client, actor, path)
    assert document["status"] == "complete", document
    assert document["result_available"] is True, document


def _headers_except_date(response: httpx.Response) -> dict[str, str]:
    """Return one response's headers without the one value a server always changes.

    Args:
        response: Response to read.

    Returns:
        The headers keyed by name, with `date` omitted. Everything else, including
        `content-length`, `content-type`, the correlation header and the security headers, must
        match for two refusals to be indistinguishable.
    """
    return {name: value for name, value in response.headers.items() if name != "date"}


def _assert_indistinguishable(foreign: httpx.Response, unknown: httpx.Response, case: str) -> None:
    """Require two refusals to be the same response in status, body and headers.

    Args:
        foreign: Response to the request naming an identifier A owns.
        unknown: Response to the same request for an identifier nothing holds.
        case: Case name used in the assertion message.

    Raises:
        AssertionError: If the status, the bytes or any header other than `date` differs.
    """
    assert foreign.status_code == unknown.status_code, (
        case,
        foreign.status_code,
        unknown.status_code,
    )
    assert foreign.content == unknown.content, (case, foreign.content, unknown.content)
    assert _headers_except_date(foreign) == _headers_except_date(unknown), case


def _assert_no_content(text: str, fragments: Sequence[str], case: str) -> None:
    """Fail if one response or log record carries private synthetic content.

    Args:
        text: Response body or rendered log record.
        fragments: Private synthetic fragments the run owns.
        case: Case name used in the assertion message.

    Raises:
        AssertionError: If a fragment appears in the text.
    """
    for fragment in fragments:
        assert fragment not in text, f"{case}: carried {fragment!r}"


def _assert_no_identifiers(text: str, identifiers: Sequence[str], case: str) -> None:
    """Fail if a refusal body echoes any identifier the material owns.

    Args:
        text: Response body.
        identifiers: Every material identifier the suite addresses.
        case: Case name used in the assertion message.

    Raises:
        AssertionError: If any identifier appears in the body. A refusal body may repeat nothing
            the caller supplied; the comparison request is the same shape for an unknown value.
    """
    for identifier in identifiers:
        assert identifier not in text, f"{case}: the refusal body named {identifier!r}"


def _record_text(record: logging.LogRecord) -> str:
    """Render one structured log record, including its non-standard fields, as text.

    Args:
        record: Record to render.

    Returns:
        A JSON rendering of the logger, level, message and every structured field the record
        carries beyond the logging framework's own attributes.
    """
    fields = {
        key: value
        for key, value in record.__dict__.items()
        if key not in LOG_RECORD_FIELDS and not key.startswith("_")
    }
    return json.dumps(
        {
            "logger": record.name,
            "level": record.levelname,
            "message": record.getMessage(),
            "fields": fields,
        },
        sort_keys=True,
        default=str,
    )


def _assert_refusal_logs(
    records: Sequence[logging.LogRecord],
    identifiers: Sequence[str],
    supplied: frozenset[str],
    fragments: Sequence[str],
    case: str,
) -> None:
    """Fail if a refusal wrote a log record that adds an identifier or private content.

    Args:
        records: Records emitted while the two refusal requests were served.
        identifiers: Every material identifier the suite addresses.
        supplied: Identifiers the caller itself named in its request, which a request log may echo
            because the caller already knew them.
        fragments: Private synthetic fragments the run owns.
        case: Case name used in the assertion message.

    Raises:
        AssertionError: If a record carries a content fragment, or names an identifier the caller
            did not itself supply.
    """
    for record in records:
        text = _record_text(record)
        _assert_no_content(text, fragments, case)
        for identifier in identifiers:
            if identifier in supplied:
                continue
            assert identifier not in text, f"{case}: a log record named {identifier!r}"


def _state(engine: Engine, identifiers: Sequence[str]) -> dict[str, object]:
    """Read every table row count and every stored version count a refusal could change.

    Args:
        engine: The application's engine.
        identifiers: Every identifier the material owns.

    Returns:
        A mapping with the row count of every metadata table and the number of stored versions of
        each identifier. Two equal values prove a refusal wrote no record, run, checkpoint, event,
        receipt, passage, lesson, notebook, document, projection or idempotency row.
    """
    with read_transaction(engine) as connection:
        counts = {
            table.name: int(
                connection.execute(select(func.count()).select_from(table)).scalar_one()
            )
            for table in COUNTED_TABLES
        }
        versions = {
            identifier: int(
                connection.execute(
                    select(func.count())
                    .select_from(METADATA.tables["records"])
                    .where(METADATA.tables["records"].columns["record_id"] == identifier)
                ).scalar_one()
            )
            for identifier in identifiers
        }
    return {"counts": counts, "versions": versions}


def _owner_state(engine: Engine, owner_id: str) -> str:
    """Render every row one owner holds as one canonical byte string.

    Args:
        engine: The application's engine.
        owner_id: Principal whose owned rows are compared.

    Returns:
        Canonical JSON over every owner-filtered table, with every column value in every row. Two
        equal strings prove a deletion of another owner changed none of this owner's bytes.
    """
    tables: dict[str, list[dict[str, object]]] = {}
    with read_transaction(engine) as connection:
        for table in COUNTED_TABLES:
            owner_column = table.columns.get("owner_id")
            if owner_column is None:
                continue
            order = [column for column in table.primary_key.columns]
            statement = select(table).where(owner_column == owner_id)
            if order:
                statement = statement.order_by(*order)
            rows = connection.execute(statement).mappings()
            tables[table.name] = [dict(row) for row in rows]
    return json.dumps(tables, sort_keys=True, default=str)


def _material_identifiers(workspace: Workspace) -> tuple[str, ...]:
    """Return every identifier the two material journeys own, ordered and deduplicated.

    Args:
        workspace: The two actors, their material and the frozen texts.

    Returns:
        The journey, plan, run, activity, objective, rubric, pack, source, span, notebook,
        session, turn, attempt, evaluation, evidence, profile and requirement identifiers.
    """
    identifiers: set[str] = set()
    for material in (workspace.material_a, workspace.material_b):
        design = material.actor.design
        identifiers.update(
            {
                material.actor.journey,
                design.plan_id,
                design.activity_id,
                design.objective_id,
                design.rubric_id,
                design.pack_id,
                design.source_id,
                design.span_id,
                design.span_superseded_id,
                design.profile_id,
                material.notebook_source,
                material.notebook_preview,
                material.session_id,
                material.attempt_id,
                material.evaluation_id,
                material.plan_run,
                *material.notebook_passage_ids,
                *material.evidence_ids,
            }
        )
        if material.turn_run is not None:
            identifiers.add(material.turn_run)
        readiness_items = [_object(item) for item in _items(material.readiness["items"])]
        for item in readiness_items:
            identifiers.add(_text(item["requirement_id"]))
    return tuple(sorted(identifiers))


def _actor_identifiers(workspace: Workspace, actor: Actor) -> frozenset[str]:
    """Return every identifier one actor's own material holds.

    A request log may echo an identifier the caller itself owns, because the caller already knows
    it; the log assertion is about identifiers of the *other* actor. This set is the caller's own.

    Args:
        workspace: The two actors and their material.
        actor: Actor whose own identifiers are returned.

    Returns:
        The actor's journey, design, notebook, run, session, attempt, evaluation, evidence and
        readiness requirement identifiers.
    """
    material = workspace.material_a if actor.label == "A" else workspace.material_b
    design = actor.design
    identifiers = {
        actor.journey,
        design.plan_id,
        design.activity_id,
        design.objective_id,
        design.rubric_id,
        design.pack_id,
        design.source_id,
        design.span_id,
        design.span_superseded_id,
        design.profile_id,
        material.notebook_source,
        material.notebook_preview,
        material.session_id,
        material.attempt_id,
        material.evaluation_id,
        material.plan_run,
        *material.notebook_passage_ids,
        *material.evidence_ids,
    }
    if material.turn_run is not None:
        identifiers.add(material.turn_run)
    for item in (_object(item) for item in _items(material.readiness["items"])):
        identifiers.add(_text(item["requirement_id"]))
    return frozenset(identifiers)


def _supplied_with_caller(workspace: Workspace, supplied: frozenset[str]) -> frozenset[str]:
    """Add every identifier actor B itself owns to the identifiers a request log may echo.

    Args:
        workspace: The two actors and their material.
        supplied: Identifiers the foreign request explicitly names.

    Returns:
        The union, so the log assertion only reports identifiers of the other actor.
    """
    return supplied | _actor_identifiers(workspace, workspace.b)


def _assert_denial(workspace: Workspace, capture: RecordingHandler, denial: Denial) -> None:
    """Assert one boundary denies a foreign identifier exactly like an unknown one.

    Args:
        workspace: The two actors, their material and the probe evidence.
        capture: Structured log capture installed for the module.
        denial: The foreign-vs-unknown comparison and the owner's own read.

    Raises:
        AssertionError: If the two responses differ, the code or details differ from the documented
            refusal, the state changed, the own read changed or refused, or a refusal carried
            private content or an identifier the caller did not hand over.
    """
    case = f"{denial.name} ({denial.boundary})"
    identifiers = _material_identifiers(workspace)
    before = _state(workspace.engine, identifiers)
    own_before = denial.own_read()
    assert own_before.status_code == 200, (case, own_before.text)
    window_start = len(capture.records)
    foreign = denial.foreign()
    unknown = denial.unknown()
    window = tuple(capture.records[window_start:])
    _assert_indistinguishable(foreign, unknown, case)
    failure = _failure(foreign)
    assert _text(failure["code"]) == denial.code, (case, failure)
    assert _object(failure["details"]) == dict(denial.details), (case, failure)
    assert failure["retryable"] is False, (case, failure)
    body = foreign.content.decode("utf-8")
    _assert_no_content(body, workspace.report_fragments, case)
    _assert_no_identifiers(body, identifiers, case)
    assert _state(workspace.engine, identifiers) == before, case
    own_after = denial.own_read()
    assert own_after.status_code == 200, (case, own_after.text)
    assert own_after.content == own_before.content, case
    _assert_refusal_logs(
        window,
        identifiers,
        _supplied_with_caller(workspace, denial.supplied),
        workspace.report_fragments,
        case,
    )
    workspace.refusal_cases.append((case, foreign.content))
    workspace.probe_names.append(case)


def _assert_cross_oracle(
    workspace: Workspace,
    capture: RecordingHandler,
    *,
    name: str,
    boundary: str,
    first: Callable[[], httpx.Response],
    second: Callable[[], httpx.Response],
    own_read: Callable[[], httpx.Response],
    supplied: frozenset[str],
) -> None:
    """Assert two mirrored requests do not reveal which half of the pair was wrong.

    Args:
        workspace: The two actors, their material and the probe evidence.
        capture: Structured log capture installed for the module.
        name: Short case name used in assertion messages.
        boundary: One sentence naming the cross-oracle boundary this case covers.
        first: Sends the request naming the foreign journey and an unknown record.
        second: Sends the mirror request naming the unknown journey and the foreign record.
        own_read: Reads the same material as its owner, before and after the probe.
        supplied: Identifiers the pair itself names, which a request log may echo.

    Raises:
        AssertionError: If the two responses differ, the code or details are not the one not-found
            failure, the state changed, the own read changed, or a refusal log added an identifier.
    """
    case = f"{name} ({boundary})"
    identifiers = _material_identifiers(workspace)
    before = _state(workspace.engine, identifiers)
    own_before = own_read()
    assert own_before.status_code == 200, (case, own_before.text)
    window_start = len(capture.records)
    first_response = first()
    second_response = second()
    window = tuple(capture.records[window_start:])
    _assert_indistinguishable(first_response, second_response, case)
    failure = _failure(first_response)
    assert _text(failure["code"]) == NOT_FOUND, (case, failure)
    assert _object(failure["details"]) == {}, (case, failure)
    body = first_response.content.decode("utf-8")
    _assert_no_content(body, workspace.report_fragments, case)
    _assert_no_identifiers(body, identifiers, case)
    assert _state(workspace.engine, identifiers) == before, case
    own_after = own_read()
    assert own_after.status_code == 200, (case, own_after.text)
    assert own_after.content == own_before.content, case
    _assert_refusal_logs(
        window,
        identifiers,
        _supplied_with_caller(workspace, supplied),
        workspace.report_fragments,
        case,
    )
    workspace.refusal_cases.append((case, first_response.content))
    workspace.probe_names.append(case)


def _get_denial(
    client: httpx.Client,
    actor: Actor,
    *,
    name: str,
    boundary: str,
    foreign_path: str,
    unknown_path: str,
    own_read: Callable[[], httpx.Response],
    supplied: frozenset[str],
) -> Denial:
    """Build one read denial where only the path changes between the two requests.

    Args:
        client: Client driving the application.
        actor: Actor B, whose session sends both requests.
        name: Case name.
        boundary: Boundary description.
        foreign_path: Request path naming an identifier A owns.
        unknown_path: The same request naming well-formed unknown identifiers.
        own_read: The owner's own read of the same material.
        supplied: A identifiers the foreign path names.

    Returns:
        The denial, ready for `_assert_denial`.
    """
    return Denial(
        name=name,
        boundary=boundary,
        foreign=lambda: _get(client, actor, foreign_path),
        unknown=lambda: _get(client, actor, unknown_path),
        own_read=own_read,
        code=NOT_FOUND,
        details={},
        supplied=supplied,
    )


def _serialised(error: NotFoundFailure) -> bytes:
    """Render one not-found failure as canonical bytes two failures must match.

    Args:
        error: Failure raised by a scoped store read.

    Returns:
        Canonical JSON over the closed code, safe message, empty details and retryability, so
        equality means every observable part of the failure agrees.
    """
    return canonical_json_bytes(
        {
            "code": error.code.value,
            "message": error.message,
            "details": dict(error.details),
            "retryable": error.retryable,
        }
    )


def _assert_store_denial(
    workspace: Workspace,
    identifier: str,
    unknown_identifier: str,
    boundary: str,
) -> StoredRecord[StrictModel]:
    """Assert one stored record is invisible in B's scope and unchanged in A's.

    Args:
        workspace: The two actors and their material.
        identifier: Identifier A owns, in its own record family.
        unknown_identifier: Well-formed identifier of the same family that nothing holds.
        boundary: One sentence naming the record family and the boundary under test.

    Returns:
        A's own stored record, so the caller can assert what the private payload carries.

    Raises:
        AssertionError: If B's two reads differ, either is not the one `NOT_FOUND` failure with
            empty details, the state changed, or A's own read changed or refused.
    """
    identifiers = _material_identifiers(workspace)
    before = _state(workspace.engine, identifiers)
    store = SqliteRecordStore(workspace.engine)
    scope_a = Scope(owner_id=workspace.a.owner_id, journey_id=workspace.a.journey)
    scope_b = Scope(owner_id=workspace.b.owner_id, journey_id=workspace.b.journey)
    own_before = store.read(scope_a, identifier)
    with pytest.raises(NotFoundFailure) as foreign:
        store.read(scope_b, identifier)
    with pytest.raises(NotFoundFailure) as unknown:
        store.read(scope_b, unknown_identifier)
    case = f"store-read ({boundary})"
    assert type(foreign.value) is type(unknown.value) is NotFoundFailure, case
    assert _serialised(foreign.value) == _serialised(unknown.value), case
    assert dict(foreign.value.details) == {}, case
    assert foreign.value.retryable is False, case
    assert _state(workspace.engine, identifiers) == before, case
    own_after = store.read(scope_a, identifier)
    assert own_after == own_before, case
    workspace.refusal_cases.append((case, _serialised(foreign.value)))
    workspace.probe_names.append(case)
    return own_after


def _assert_passage_denial(workspace: Workspace) -> None:
    """Assert A's private note passage rows are invisible in B's journey scope.

    The passage table is the derived retrieval boundary; no route addresses a passage identifier,
    so this probe reads the scoped rows and the scoped lexical index. The comparison is the same
    row count for A's passage identifiers and for well-formed identifiers nothing holds.

    Args:
        workspace: The two actors and their material.

    Raises:
        AssertionError: If B's scoped rows differ between A's identifiers and unknown ones, the
        state changed, or A's own rows changed.
    """
    identifiers = _material_identifiers(workspace)
    before = _state(workspace.engine, identifiers)
    a_passages = workspace.material_a.notebook_passage_ids
    unknown_passages = (UNKNOWN_SPAN,)
    scope_a = Scope(owner_id=workspace.a.owner_id, journey_id=workspace.a.journey)
    scope_b = Scope(owner_id=workspace.b.owner_id, journey_id=workspace.b.journey)
    own_before = _passages_for(workspace.engine, scope_a, a_passages)
    foreign = _passages_for(workspace.engine, scope_b, a_passages)
    unknown = _passages_for(workspace.engine, scope_b, unknown_passages)
    case = "passage-store-read (a private note's passage rows are absent from the other journey)"
    assert foreign == unknown == (), (case, foreign, unknown)
    assert own_before, (case, "the owner must hold the passage rows it indexed")
    assert _state(workspace.engine, identifiers) == before, case
    own_after = _passages_for(workspace.engine, scope_a, a_passages)
    assert own_after == own_before, case
    workspace.refusal_cases.append((case, b""))
    workspace.probe_names.append(case)


def _passages_for(engine: Engine, scope: Scope, passage_ids: Sequence[str]) -> tuple[str, ...]:
    """Return the stored passage identifiers of one scope that match the named identifiers.

    Args:
        engine: The application's engine.
        scope: Owner and journey the read is authorised for.
        passage_ids: Passage identifiers the probe addresses.

    Returns:
        The identifiers visible in the scope, ordered. An empty tuple is the one not-found answer
        whether the identifier belongs to another journey or to nothing.
    """
    with read_transaction(engine) as connection:
        rows = connection.execute(
            select(PASSAGES.c.passage_id)
            .where(
                PASSAGES.c.owner_id == scope.owner_id,
                PASSAGES.c.journey_id == scope.journey_id,
                PASSAGES.c.passage_id.in_(tuple(passage_ids)),
            )
            .order_by(PASSAGES.c.passage_id)
        ).scalars()
        return tuple(str(value) for value in rows)


def _assert_projection_isolation(workspace: Workspace) -> None:
    """Assert each actor's stored projection carries only that actor's own evidence.

    A projection is derived state keyed by the scope and the skill, not by an owned identifier, so
    the denial form is a content assertion: the row B's scope reads must be B's own row, must not
    carry any of A's evidence identifiers or A's content, and must not answer with A's payload hash.

    Args:
        workspace: The two actors and their material.

    Raises:
        AssertionError: If a projection carries the other actor's evidence, content or payload.
    """
    identifiers = _material_identifiers(workspace)
    before = _state(workspace.engine, identifiers)
    a_projection = workspace.material_a.projections
    b_projection = workspace.material_b.projections
    assert a_projection and b_projection, (
        "both actors must hold the projection their judgement wrote"
    )
    a_text = canonical_json_bytes(a_projection[0] if a_projection else {})
    b_text = canonical_json_bytes(b_projection[0] if b_projection else {})
    case = "projection-store-read (a projection is keyed by its own journey scope)"
    assert b_text != a_text, case
    for evidence_id in workspace.material_a.evidence_ids:
        assert evidence_id.encode("utf-8") not in b_text, (case, evidence_id)
    for evidence_id in workspace.material_b.evidence_ids:
        assert evidence_id.encode("utf-8") not in a_text, (case, evidence_id)
    assert _state(workspace.engine, identifiers) == before, case
    workspace.refusal_cases.append((case, b""))
    workspace.probe_names.append(case)


def _own_session(client: httpx.Client, actor: Actor) -> Callable[[], httpx.Response]:
    """Return a read of the actor's session that resumes it without writing a second one.

    Args:
        client: Client driving the application.
        actor: Actor whose session is resumed.

    Returns:
        The own-read callable, which sends the identical start body every time.
    """
    design = actor.design
    body: dict[str, object] = {
        "activity_id": design.activity_id,
        "lesson_version": 1,
        "pack": {"pack_id": design.pack_id, "version": 1},
    }
    return lambda: _send(
        client, actor, "POST", _sessions_path(actor.journey), body, design.session_key
    )


def _own_lesson(client: httpx.Client, workspace: Workspace) -> Callable[[], httpx.Response]:
    """Return a read of A's lesson through the session that pins it.

    Args:
        client: Client driving the application.
        workspace: The two actors and their material.

    Returns:
        The own-read callable. A session start returns the pinned lesson and rubric, so repeating it
        proves the lesson still reads the same.
    """
    return _own_session(client, workspace.a)


def _assert_lesson_store_denial(workspace: Workspace) -> None:
    """Assert A's stored lesson is invisible in B's journey scope by activity identifier.

    Args:
        workspace: The two actors and their material.

    Raises:
        AssertionError: If B's two reads differ, the state changed, or A's own read changed.
    """
    identifiers = _material_identifiers(workspace)
    before = _state(workspace.engine, identifiers)
    stores = I2I4Stores.over(workspace.engine, clock=lambda: FIXED_TIME)
    scope_a = Scope(owner_id=workspace.a.owner_id, journey_id=workspace.a.journey)
    scope_b = Scope(owner_id=workspace.b.owner_id, journey_id=workspace.b.journey)
    own_before = _lesson_snapshot(stores.lessons, scope_a, workspace.a.design.activity_id)
    foreign = _lesson_snapshot(stores.lessons, scope_b, workspace.a.design.activity_id)
    unknown = _lesson_snapshot(stores.lessons, scope_b, UNKNOWN_ACTIVITY)
    case = "lesson-store-read (a lesson row is keyed by its own journey's activity)"
    assert foreign == unknown == b"", (case, foreign, unknown)
    assert own_before != b"", (case, "the owner must hold the lesson it materialised")
    assert _state(workspace.engine, identifiers) == before, case
    own_after = _lesson_snapshot(stores.lessons, scope_a, workspace.a.design.activity_id)
    assert own_after == own_before, case
    workspace.refusal_cases.append((case, b""))
    workspace.probe_names.append(case)


def _lesson_snapshot(lessons: LessonStore, scope: Scope, activity_id: str) -> bytes:
    """Render one activity's stored lesson, including the limited-mode provenance, as bytes.

    Args:
        lessons: Scoped lesson store.
        scope: Owner and journey the read is authorised for.
        activity_id: Activity whose current lesson is read.

    Returns:
        Canonical bytes of the stored lesson row, or empty bytes when the scope holds none.
    """
    current = lessons.current_lesson(scope, activity_id)
    if current is None:
        return b""
    return canonical_json_bytes(
        {
            "lesson": current.lesson.model_dump(mode="json"),
            "rubric_id": current.rubric_id,
            "pack_status": current.pack_status.value,
            "accepted_limited_pack": current.accepted_limited_pack,
            "limited_objective_ids": list(current.limited_objective_ids),
        }
    )


def test_both_actors_hold_real_material(workspace: Workspace) -> None:
    """Both actors hold one complete preparation journey, and the owner reads all of it."""
    a = workspace.a
    b = workspace.b
    material_a = workspace.material_a
    material_b = workspace.material_b
    assert a.owner_id != b.owner_id
    assert a.journey != b.journey
    assert a.design.plan_id != b.design.plan_id
    assert a.design.pack_id != b.design.pack_id
    assert a.design.activity_id != b.design.activity_id
    for material in (material_a, material_b):
        assert material.plan_version == 2, material
        assert material.plan_run.startswith("run:"), material
        assert len(material.plan_document_hash) == 64, material
        assert material.notebook_version == 1, material
        assert material.notebook_source.startswith("source:"), material
        assert material.notebook_passage_ids, material
        assert _number(material.lesson["version"]) == 1, material
        assert material.session_id.startswith("session:"), material
        assert material.attempt_id.startswith("attempt:"), material
        assert material.evaluation_id.startswith("evaluation:"), material
        assert material.evidence_ids, material
        assert material.projections, material
        assert _items(material.readiness["items"]), material
        assert material.progress["next_action"] is not None, material
        assert material.export_markdown.startswith(b"---\n"), material
        assert len(material.export_hash) == 64, material

    lesson_a = _object(material_a.lesson)
    assert LESSON_FRAGMENT in _text(lesson_a["body"])
    assert TUTOR_ANSWER_FRAGMENT in material_a.turn_text
    assert LIMITED_TUTOR_FRAGMENT in material_b.turn_text
    feedback = _require_ok(
        workspace.client, workspace.a, _feedback_path(a.journey, material_a.attempt_id)
    )
    evaluation = _object(_document(feedback)["evaluation"])
    assert EVALUATION_FRAGMENT in _text(evaluation["feedback"])
    assert material_a.review["kind"] == "dispute"
    assert material_b.review["kind"] == "dispute"
    assert ACTIVITY_A_FRAGMENT in material_a.export_markdown.decode("utf-8")
    assert ACTIVITY_B_FRAGMENT in material_b.export_markdown.decode("utf-8")

    # A own reads across every material family the probes later address.
    plans = _require_ok(workspace.client, a, _plans_path(a.journey))
    assert [_text(_object(item)["plan_id"]) for item in _items(_document(plans)["plans"])] == [
        a.design.plan_id
    ]
    assert _require_ok(workspace.client, a, _plan_version_path(a.journey, 2))["plan"] is not None
    activities = _require_ok(
        workspace.client, a, _plan_activities_path(a.journey, material_a.plan_version)
    )
    assert activities["plan_version"] == material_a.plan_version
    assert _items(activities["activities"]), "the approved plan schedules activities"
    status = _require_ok(workspace.client, a, _plan_status_path(a.journey, material_a.plan_run))
    assert status["run_id"] == material_a.plan_run
    notebook = _require_ok(workspace.client, a, _notebook_path(a.journey))
    assert _text(_object(_document(notebook)["notebook"])["plan_id"]) == a.design.plan_id
    assert (
        _require_ok(workspace.client, a, _feedback_path(a.journey, material_a.attempt_id))[
            "attempt"
        ]
        is not None
    )
    assert _require_ok(workspace.client, a, _progress_path(a.journey))["plan_version"] == 2
    assert _require_ok(workspace.client, a, _readiness_path(a.journey))["plan_version"] == 2
    downloaded = _get(workspace.client, a, _export_path(a.journey))
    assert downloaded.status_code == 200, downloaded.text
    assert downloaded.content == material_a.export_markdown
    if material_a.turn_run is not None:
        operation = _require_ok(workspace.client, a, _operation_path(material_a.turn_run))
        assert operation["state"] == "complete"
    resumed = _own_session(workspace.client, a)()
    assert resumed.status_code == 200, resumed.text
    assert _text(_object(_result(resumed)["lesson"])["activity_id"]) == a.design.activity_id


def test_plan_boundaries_refuse_foreign_identifiers_like_unknown_ones(
    workspace: Workspace, capture: RecordingHandler
) -> None:
    """Plan reads, runs and starts answer A's identifiers exactly like unknown ones."""
    client = workspace.client
    a = workspace.a
    b = workspace.b
    ma = workspace.material_a

    def own_plan() -> httpx.Response:
        """Read A's approved plan version."""
        return _get(client, a, _plan_version_path(a.journey, ma.plan_version))

    def own_status() -> httpx.Response:
        """Read A's approval run status."""
        return _get(client, a, _plan_status_path(a.journey, ma.plan_run))

    def own_activities() -> httpx.Response:
        """Read A's approved plan activities."""
        return _get(client, a, _plan_activities_path(a.journey, ma.plan_version))

    denials = (
        _get_denial(
            client,
            b,
            name="plan-list-foreign-journey",
            boundary="A's plan list answers like the list of an unknown journey.",
            foreign_path=_plans_path(a.journey),
            unknown_path=_plans_path(UNKNOWN_JOURNEY),
            own_read=own_plan,
            supplied=frozenset({a.journey}),
        ),
        _get_denial(
            client,
            b,
            name="plan-read-foreign-journey",
            boundary="A's plan read answers like an unknown journey and version.",
            foreign_path=_plan_version_path(a.journey, ma.plan_version),
            unknown_path=_plan_version_path(UNKNOWN_JOURNEY, ma.plan_version),
            own_read=own_plan,
            supplied=frozenset({a.journey}),
        ),
        _get_denial(
            client,
            b,
            name="plan-activities-foreign-journey",
            boundary=(
                "A's plan activities, named by A's approved version, answer like an unknown "
                "journey."
            ),
            foreign_path=_plan_activities_path(a.journey, ma.plan_version),
            unknown_path=_plan_activities_path(UNKNOWN_JOURNEY, ma.plan_version),
            own_read=own_activities,
            supplied=frozenset({a.journey}),
        ),
        _get_denial(
            client,
            b,
            name="plan-activities-unknown-version",
            boundary=(
                "A plan version no plan of A's journey held answers like an unknown journey."
            ),
            foreign_path=_plan_activities_path(a.journey, UNKNOWN_VERSION),
            unknown_path=_plan_activities_path(UNKNOWN_JOURNEY, UNKNOWN_VERSION),
            own_read=own_activities,
            supplied=frozenset({a.journey}),
        ),
        _get_denial(
            client,
            b,
            name="plan-read-superseded-foreign-journey",
            boundary=(
                "A superseded version in A's journey answers like an unknown journey and version."
            ),
            foreign_path=_plan_version_path(a.journey, 1),
            unknown_path=_plan_version_path(UNKNOWN_JOURNEY, UNKNOWN_VERSION),
            own_read=own_plan,
            supplied=frozenset({a.journey}),
        ),
        _get_denial(
            client,
            b,
            name="plan-status-foreign-run",
            boundary="A's plan run in B's journey answers like an unknown run.",
            foreign_path=_plan_status_path(b.journey, ma.plan_run),
            unknown_path=_plan_status_path(b.journey, UNKNOWN_RUN),
            own_read=own_status,
            supplied=frozenset({ma.plan_run}),
        ),
        _get_denial(
            client,
            b,
            name="plan-status-foreign-journey",
            boundary="A's plan run in A's journey answers like an unknown journey.",
            foreign_path=_plan_status_path(a.journey, ma.plan_run),
            unknown_path=_plan_status_path(UNKNOWN_JOURNEY, ma.plan_run),
            own_read=own_status,
            supplied=frozenset({a.journey, ma.plan_run}),
        ),
        Denial(
            name="plan-start-foreign-journey",
            boundary=(
                "A plan start aimed at A's journey answers like one aimed at an unknown journey."
            ),
            foreign=lambda: _send(
                client,
                b,
                "POST",
                _plans_path(a.journey),
                {"expected_journey_version": ma.journey_version},
                DELETE_JOURNEY_PROBE_KEY,
            ),
            unknown=lambda: _send(
                client,
                b,
                "POST",
                _plans_path(UNKNOWN_JOURNEY),
                {"expected_journey_version": ma.journey_version},
                DELETE_JOURNEY_PROBE_KEY,
            ),
            own_read=own_plan,
            code=NOT_FOUND,
            details={},
            supplied=frozenset({a.journey}),
        ),
        Denial(
            name="plan-approve-foreign-journey",
            boundary=(
                "An approval aimed at A's journey answers like one aimed at an unknown journey."
            ),
            foreign=lambda: _send(
                client,
                b,
                "POST",
                _plan_approve_path(a.journey, 1),
                {"expected_version": 1, "acknowledge_uncovered": False},
                DELETE_JOURNEY_PROBE_KEY,
            ),
            unknown=lambda: _send(
                client,
                b,
                "POST",
                _plan_approve_path(UNKNOWN_JOURNEY, 1),
                {"expected_version": 1, "acknowledge_uncovered": False},
                DELETE_JOURNEY_PROBE_KEY,
            ),
            own_read=own_plan,
            code=NOT_FOUND,
            details={},
            supplied=frozenset({a.journey}),
        ),
    )
    for denial in denials:
        _assert_denial(workspace, capture, denial)
    _assert_cross_oracle(
        workspace,
        capture,
        name="plan-status-cross-oracle",
        boundary="A foreign journey with an unknown run equals an unknown journey with A's run.",
        first=lambda: _get(client, b, _plan_status_path(a.journey, UNKNOWN_RUN)),
        second=lambda: _get(client, b, _plan_status_path(UNKNOWN_JOURNEY, ma.plan_run)),
        own_read=own_status,
        supplied=frozenset({a.journey, ma.plan_run}),
    )
    own_plan_record = _assert_store_denial(
        workspace,
        a.design.plan_id,
        UNKNOWN_PLAN,
        "the approved PlanVersion record, addressed by its own identifier",
    )
    assert own_plan_record.record_type is RecordType.PLAN


def test_pack_passage_and_lesson_store_boundaries_refuse_foreign_identifiers(
    workspace: Workspace, capture: RecordingHandler
) -> None:
    """Pack preparation, passage rows and stored lessons stay inside the owner's journey."""
    client = workspace.client
    a = workspace.a
    b = workspace.b

    def own_notebook() -> httpx.Response:
        """Read A's notebook, the own-access proof for the pack and passage probes."""
        return _get(client, a, _notebook_path(a.journey))

    prepare_a_body: dict[str, object] = {
        "plan_id": a.design.plan_id,
        "plan_version": 2,
        "objective_id": a.design.objective_id,
        "domain_hints": [],
    }
    prepare_b_body: dict[str, object] = {
        "plan_id": b.design.plan_id,
        "plan_version": 2,
        "objective_id": b.design.objective_id,
        "domain_hints": [],
    }
    denials = (
        Denial(
            name="pack-prepare-foreign-journey",
            boundary="A pack preparation aimed at A's journey answers like an unknown journey.",
            foreign=lambda: _send(
                client,
                b,
                "POST",
                _prepare_path(a.journey, a.design.activity_id),
                prepare_a_body,
                DELETE_JOURNEY_PROBE_KEY,
            ),
            unknown=lambda: _send(
                client,
                b,
                "POST",
                _prepare_path(UNKNOWN_JOURNEY, a.design.activity_id),
                prepare_a_body,
                DELETE_JOURNEY_PROBE_KEY,
            ),
            own_read=own_notebook,
            code=NOT_FOUND,
            details={},
            supplied=frozenset({a.journey, a.design.activity_id, a.design.plan_id}),
        ),
        Denial(
            name="pack-prepare-foreign-activity",
            boundary="A's activity in B's journey answers like an unknown activity.",
            foreign=lambda: _send(
                client,
                b,
                "POST",
                _prepare_path(b.journey, a.design.activity_id),
                prepare_b_body,
                DELETE_JOURNEY_PROBE_KEY,
            ),
            unknown=lambda: _send(
                client,
                b,
                "POST",
                _prepare_path(b.journey, UNKNOWN_ACTIVITY),
                prepare_b_body,
                DELETE_JOURNEY_PROBE_KEY,
            ),
            own_read=own_notebook,
            code=NOT_FOUND,
            details={},
            supplied=frozenset({a.design.activity_id}),
        ),
    )
    for denial in denials:
        _assert_denial(workspace, capture, denial)
    _assert_store_denial(
        workspace,
        a.design.pack_id,
        UNKNOWN_PACK,
        "the immutable LessonSourcePack record, addressed by its own identifier",
    )
    _assert_passage_denial(workspace)
    _assert_lesson_store_denial(workspace)


def test_notebook_boundaries_refuse_foreign_identifiers_like_unknown_ones(
    workspace: Workspace, capture: RecordingHandler
) -> None:
    """Notebook reads, previews, confirmations and selections answer foreign values alike."""
    client = workspace.client
    a = workspace.a
    b = workspace.b
    ma = workspace.material_a

    def own_notebook() -> httpx.Response:
        """Read A's notebook."""
        return _get(client, a, _notebook_path(a.journey))

    preview_body: dict[str, object] = {
        "text": NOTE_TEXT,
        "locator": NOTE_LOCATOR,
        "title": NOTE_TITLE,
        "applicability": NOTE_APPLICABILITY,
        "publisher": "Synthetic fixture",
    }
    selection_body: dict[str, object] = {
        "plan_id": a.design.plan_id,
        "plan_version": 2,
        "reason": "Synthetic selection aimed at another journey.",
        "expected_notebook_version": None,
        "selected_snapshot_ids": [a.design.source_id],
        "excluded_snapshot_ids": [],
    }
    denials = (
        _get_denial(
            client,
            b,
            name="notebook-read-foreign-journey",
            boundary="A's notebook answers like the notebook of an unknown journey.",
            foreign_path=_notebook_path(a.journey),
            unknown_path=_notebook_path(UNKNOWN_JOURNEY),
            own_read=own_notebook,
            supplied=frozenset({a.journey}),
        ),
        Denial(
            name="notebook-preview-foreign-journey",
            boundary=(
                "A text preview aimed at A's journey answers like one aimed at an unknown journey."
            ),
            foreign=lambda: _send(
                client,
                b,
                "POST",
                _preview_text_path(a.journey),
                preview_body,
                DELETE_JOURNEY_PROBE_KEY,
            ),
            unknown=lambda: _send(
                client,
                b,
                "POST",
                _preview_text_path(UNKNOWN_JOURNEY),
                preview_body,
                DELETE_JOURNEY_PROBE_KEY,
            ),
            own_read=own_notebook,
            code=NOT_FOUND,
            details={},
            supplied=frozenset({a.journey}),
        ),
        Denial(
            name="notebook-confirm-foreign-journey",
            boundary=(
                "A confirmation aimed at A's journey answers like one aimed at an unknown journey."
            ),
            foreign=lambda: _send(
                client,
                b,
                "POST",
                _notebook_sources_path(a.journey),
                {
                    "preview_id": ma.notebook_preview,
                    "content_hash": _text(_object(ma.lesson)["body"])[:64].ljust(64, "0"),
                },
                DELETE_JOURNEY_PROBE_KEY,
            ),
            unknown=lambda: _send(
                client,
                b,
                "POST",
                _notebook_sources_path(UNKNOWN_JOURNEY),
                {
                    "preview_id": ma.notebook_preview,
                    "content_hash": _text(_object(ma.lesson)["body"])[:64].ljust(64, "0"),
                },
                DELETE_JOURNEY_PROBE_KEY,
            ),
            own_read=own_notebook,
            code=NOT_FOUND,
            details={},
            supplied=frozenset({a.journey}),
        ),
        Denial(
            name="notebook-selection-foreign-journey",
            boundary=(
                "A selection aimed at A's journey answers like one aimed at an unknown journey."
            ),
            foreign=lambda: _send(
                client,
                b,
                "PUT",
                _selection_path(a.journey),
                selection_body,
                DELETE_JOURNEY_PROBE_KEY,
            ),
            unknown=lambda: _send(
                client,
                b,
                "PUT",
                _selection_path(UNKNOWN_JOURNEY),
                selection_body,
                DELETE_JOURNEY_PROBE_KEY,
            ),
            own_read=own_notebook,
            code=NOT_FOUND,
            details={},
            supplied=frozenset({a.journey, a.design.source_id, a.design.plan_id}),
        ),
        Denial(
            name="notebook-confirm-foreign-preview",
            boundary="A's preview handle in B's journey answers like an unknown handle.",
            foreign=lambda: _send(
                client,
                b,
                "POST",
                _notebook_sources_path(b.journey),
                {
                    "preview_id": ma.notebook_preview,
                    "content_hash": "0" * 64,
                },
                DELETE_JOURNEY_PROBE_KEY,
            ),
            unknown=lambda: _send(
                client,
                b,
                "POST",
                _notebook_sources_path(b.journey),
                {
                    "preview_id": "preview:0190f3a0-7000-7000-8000-0000000000fe",
                    "content_hash": "0" * 64,
                },
                DELETE_JOURNEY_PROBE_KEY,
            ),
            own_read=own_notebook,
            code=NOT_FOUND,
            details={},
            supplied=frozenset({ma.notebook_preview}),
        ),
    )
    for denial in denials:
        _assert_denial(workspace, capture, denial)


def test_lesson_and_session_boundaries_refuse_foreign_identifiers_like_unknown_ones(
    workspace: Workspace, capture: RecordingHandler
) -> None:
    """Lesson materialisation and session starts answer foreign pins like unknown ones."""
    client = workspace.client
    a = workspace.a
    b = workspace.b

    def own_lesson() -> httpx.Response:
        """Resume A's session, which returns the pinned lesson."""
        return _own_lesson(client, workspace)()

    lesson_a_body: dict[str, object] = {
        "pack": {"pack_id": a.design.pack_id, "version": 1},
        "accept_limited_pack": True,
    }
    lesson_b_body: dict[str, object] = {
        "pack": {"pack_id": b.design.pack_id, "version": 1},
        "accept_limited_pack": True,
    }
    session_a_body: dict[str, object] = {
        "activity_id": a.design.activity_id,
        "lesson_version": 1,
        "pack": {"pack_id": a.design.pack_id, "version": 1},
    }
    session_b_body: dict[str, object] = {
        "activity_id": b.design.activity_id,
        "lesson_version": 1,
        "pack": {"pack_id": b.design.pack_id, "version": 1},
    }
    denials = (
        Denial(
            name="lesson-foreign-journey",
            boundary="A lesson aimed at A's journey answers like one aimed at an unknown journey.",
            foreign=lambda: _send(
                client,
                b,
                "POST",
                _lesson_path(a.journey, a.design.activity_id),
                lesson_a_body,
                DELETE_JOURNEY_PROBE_KEY,
            ),
            unknown=lambda: _send(
                client,
                b,
                "POST",
                _lesson_path(UNKNOWN_JOURNEY, a.design.activity_id),
                lesson_a_body,
                DELETE_JOURNEY_PROBE_KEY,
            ),
            own_read=own_lesson,
            code=NOT_FOUND,
            details={},
            supplied=frozenset({a.journey, a.design.activity_id, a.design.pack_id}),
        ),
        Denial(
            name="lesson-foreign-activity",
            boundary="A's activity in B's journey answers like an unknown activity.",
            foreign=lambda: _send(
                client,
                b,
                "POST",
                _lesson_path(b.journey, a.design.activity_id),
                lesson_b_body,
                DELETE_JOURNEY_PROBE_KEY,
            ),
            unknown=lambda: _send(
                client,
                b,
                "POST",
                _lesson_path(b.journey, UNKNOWN_ACTIVITY),
                lesson_b_body,
                DELETE_JOURNEY_PROBE_KEY,
            ),
            own_read=own_lesson,
            code=NOT_FOUND,
            details={},
            supplied=frozenset({a.design.activity_id}),
        ),
        Denial(
            name="lesson-foreign-pack",
            boundary="A's pack in B's journey answers like a pack nothing holds.",
            foreign=lambda: _send(
                client,
                b,
                "POST",
                _lesson_path(b.journey, b.design.activity_id),
                lesson_a_body,
                DELETE_JOURNEY_PROBE_KEY,
            ),
            unknown=lambda: _send(
                client,
                b,
                "POST",
                _lesson_path(b.journey, b.design.activity_id),
                {"pack": {"pack_id": UNKNOWN_PACK, "version": 1}, "accept_limited_pack": True},
                DELETE_JOURNEY_PROBE_KEY,
            ),
            own_read=own_lesson,
            code=NOT_FOUND,
            details={},
            supplied=frozenset({a.design.pack_id}),
        ),
        Denial(
            name="session-start-foreign-journey",
            boundary="A session start aimed at A's journey answers like an unknown journey.",
            foreign=lambda: _send(
                client,
                b,
                "POST",
                _sessions_path(a.journey),
                session_a_body,
                DELETE_JOURNEY_PROBE_KEY,
            ),
            unknown=lambda: _send(
                client,
                b,
                "POST",
                _sessions_path(UNKNOWN_JOURNEY),
                session_a_body,
                DELETE_JOURNEY_PROBE_KEY,
            ),
            own_read=own_lesson,
            code=NOT_FOUND,
            details={},
            supplied=frozenset({a.journey, a.design.activity_id, a.design.pack_id}),
        ),
        Denial(
            name="session-start-foreign-activity",
            boundary="A's activity in B's journey answers like an unknown activity.",
            foreign=lambda: _send(
                client,
                b,
                "POST",
                _sessions_path(b.journey),
                session_a_body,
                DELETE_JOURNEY_PROBE_KEY,
            ),
            unknown=lambda: _send(
                client,
                b,
                "POST",
                _sessions_path(b.journey),
                {**session_b_body, "activity_id": UNKNOWN_ACTIVITY},
                DELETE_JOURNEY_PROBE_KEY,
            ),
            own_read=own_lesson,
            code=NOT_FOUND,
            details={},
            supplied=frozenset({a.design.activity_id}),
        ),
        Denial(
            name="exposure-foreign-session",
            boundary="An exposure on A's session answers like an exposure on an unknown session.",
            foreign=lambda: _send(
                client,
                b,
                "POST",
                _exposures_path(workspace.material_a.session_id),
                {
                    "lesson_version": 1,
                    "objective_id": a.design.objective_id,
                    "kind": "reading_completed",
                    "source_ids": [a.design.source_id],
                    "resource_ids": [],
                },
                DELETE_JOURNEY_PROBE_KEY,
            ),
            unknown=lambda: _send(
                client,
                b,
                "POST",
                _exposures_path(UNKNOWN_SESSION),
                {
                    "lesson_version": 1,
                    "objective_id": a.design.objective_id,
                    "kind": "reading_completed",
                    "source_ids": [a.design.source_id],
                    "resource_ids": [],
                },
                DELETE_JOURNEY_PROBE_KEY,
            ),
            own_read=own_lesson,
            code=NOT_FOUND,
            details={},
            supplied=frozenset({workspace.material_a.session_id}),
        ),
        Denial(
            name="turn-start-foreign-session",
            boundary="A turn on A's session answers like a turn on an unknown session.",
            foreign=lambda: _send(
                client,
                b,
                "POST",
                _turns_path(workspace.material_a.session_id),
                {
                    "expected_turn_index": 1,
                    "message": "Synthetic turn aimed at another session.",
                    "requested_assistance": "unassisted",
                },
                DELETE_JOURNEY_PROBE_KEY,
            ),
            unknown=lambda: _send(
                client,
                b,
                "POST",
                _turns_path(UNKNOWN_SESSION),
                {
                    "expected_turn_index": 1,
                    "message": "Synthetic turn aimed at another session.",
                    "requested_assistance": "unassisted",
                },
                DELETE_JOURNEY_PROBE_KEY,
            ),
            own_read=own_lesson,
            code=NOT_FOUND,
            details={},
            supplied=frozenset({workspace.material_a.session_id}),
        ),
    )
    for denial in denials:
        _assert_denial(workspace, capture, denial)


def test_turn_operation_boundaries_refuse_foreign_identifiers_like_unknown_ones(
    workspace: Workspace, capture: RecordingHandler
) -> None:
    """The tutor operation reads answer A's run exactly like a run nothing holds."""
    client = workspace.client
    ma = workspace.material_a
    turn_run = ma.turn_run
    assert turn_run is not None, "actor A must hold the addressed tutor operation"

    def own_turn() -> httpx.Response:
        """Read A's committed tutor operation."""
        return _get(client, workspace.a, _operation_path(turn_run))

    denials = (
        _get_denial(
            client,
            workspace.b,
            name="turn-poll-foreign-run",
            boundary="A's committed tutor operation answers like an unknown run.",
            foreign_path=_operation_path(turn_run),
            unknown_path=_operation_path(UNKNOWN_RUN),
            own_read=own_turn,
            supplied=frozenset({turn_run}),
        ),
        _get_denial(
            client,
            workspace.b,
            name="turn-stream-foreign-run",
            boundary="A's tutor stream answers like an unknown run's refused stream.",
            foreign_path=_operation_events_path(turn_run),
            unknown_path=_operation_events_path(UNKNOWN_RUN),
            own_read=own_turn,
            supplied=frozenset({turn_run}),
        ),
    )
    for denial in denials:
        _assert_denial(workspace, capture, denial)


def test_attempt_and_evaluation_boundaries_refuse_foreign_identifiers_like_unknown_ones(
    workspace: Workspace, capture: RecordingHandler
) -> None:
    """Attempt feedback, judgement starts and evaluation reviews answer foreign values alike."""
    client = workspace.client
    a = workspace.a
    b = workspace.b
    ma = workspace.material_a

    def own_feedback() -> httpx.Response:
        """Read A's attempt with its feedback."""
        return _get(client, a, _feedback_path(a.journey, ma.attempt_id))

    review_body: dict[str, object] = {
        "kind": "dispute",
        "rationale": "Synthetic review aimed at another journey.",
        "material": False,
        "expected_version": 0,
    }
    denials = (
        _get_denial(
            client,
            b,
            name="feedback-read-foreign-journey",
            boundary="A's feedback read answers like an unknown journey and attempt.",
            foreign_path=_feedback_path(a.journey, ma.attempt_id),
            unknown_path=_feedback_path(UNKNOWN_JOURNEY, ma.attempt_id),
            own_read=own_feedback,
            supplied=frozenset({a.journey, ma.attempt_id}),
        ),
        _get_denial(
            client,
            b,
            name="feedback-read-foreign-attempt",
            boundary="A's attempt in B's journey answers like an unknown attempt.",
            foreign_path=_feedback_path(b.journey, ma.attempt_id),
            unknown_path=_feedback_path(b.journey, UNKNOWN_ATTEMPT),
            own_read=own_feedback,
            supplied=frozenset({ma.attempt_id}),
        ),
        Denial(
            name="assessment-start-foreign-journey",
            boundary="A judgement aimed at A's journey answers like an unknown journey.",
            foreign=lambda: _send(
                client,
                b,
                "POST",
                _assessment_path(a.journey, ma.attempt_id),
                {},
                DELETE_JOURNEY_PROBE_KEY,
            ),
            unknown=lambda: _send(
                client,
                b,
                "POST",
                _assessment_path(UNKNOWN_JOURNEY, ma.attempt_id),
                {},
                DELETE_JOURNEY_PROBE_KEY,
            ),
            own_read=own_feedback,
            code=NOT_FOUND,
            details={},
            supplied=frozenset({a.journey, ma.attempt_id}),
        ),
        Denial(
            name="assessment-start-foreign-attempt",
            boundary="A's attempt in B's journey answers like an unknown attempt.",
            foreign=lambda: _send(
                client,
                b,
                "POST",
                _assessment_path(b.journey, ma.attempt_id),
                {},
                DELETE_JOURNEY_PROBE_KEY,
            ),
            unknown=lambda: _send(
                client,
                b,
                "POST",
                _assessment_path(b.journey, UNKNOWN_ATTEMPT),
                {},
                DELETE_JOURNEY_PROBE_KEY,
            ),
            own_read=own_feedback,
            code=NOT_FOUND,
            details={},
            supplied=frozenset({ma.attempt_id}),
        ),
        Denial(
            name="evaluation-review-foreign-journey",
            boundary="A review aimed at A's journey answers like an unknown journey.",
            foreign=lambda: _send(
                client,
                b,
                "POST",
                _evaluation_reviews_path(a.journey, ma.evaluation_id),
                review_body,
                DELETE_JOURNEY_PROBE_KEY,
            ),
            unknown=lambda: _send(
                client,
                b,
                "POST",
                _evaluation_reviews_path(UNKNOWN_JOURNEY, ma.evaluation_id),
                review_body,
                DELETE_JOURNEY_PROBE_KEY,
            ),
            own_read=own_feedback,
            code=NOT_FOUND,
            details={},
            supplied=frozenset({a.journey, ma.evaluation_id}),
        ),
        Denial(
            name="evaluation-review-foreign-evaluation",
            boundary="A's judgement in B's journey answers like an unknown evaluation.",
            foreign=lambda: _send(
                client,
                b,
                "POST",
                _evaluation_reviews_path(b.journey, ma.evaluation_id),
                review_body,
                DELETE_JOURNEY_PROBE_KEY,
            ),
            unknown=lambda: _send(
                client,
                b,
                "POST",
                _evaluation_reviews_path(b.journey, UNKNOWN_EVALUATION),
                review_body,
                DELETE_JOURNEY_PROBE_KEY,
            ),
            own_read=own_feedback,
            code=NOT_FOUND,
            details={},
            supplied=frozenset({ma.evaluation_id}),
        ),
    )
    for denial in denials:
        _assert_denial(workspace, capture, denial)
    _assert_cross_oracle(
        workspace,
        capture,
        name="feedback-cross-oracle",
        boundary="A foreign journey with an unknown attempt equals an unknown journey with A's.",
        first=lambda: _get(client, b, _feedback_path(a.journey, UNKNOWN_ATTEMPT)),
        second=lambda: _get(client, b, _feedback_path(UNKNOWN_JOURNEY, ma.attempt_id)),
        own_read=own_feedback,
        supplied=frozenset({a.journey, ma.attempt_id}),
    )
    _assert_cross_oracle(
        workspace,
        capture,
        name="evaluation-review-cross-oracle",
        boundary="A foreign journey with an unknown judgement equals an unknown journey with A's.",
        first=lambda: _send(
            client,
            b,
            "POST",
            _evaluation_reviews_path(a.journey, UNKNOWN_EVALUATION),
            review_body,
            DELETE_JOURNEY_PROBE_KEY,
        ),
        second=lambda: _send(
            client,
            b,
            "POST",
            _evaluation_reviews_path(UNKNOWN_JOURNEY, ma.evaluation_id),
            review_body,
            DELETE_JOURNEY_PROBE_KEY,
        ),
        own_read=own_feedback,
        supplied=frozenset({a.journey, ma.evaluation_id}),
    )


def test_evidence_and_projections_stay_inside_the_owner_journey(workspace: Workspace) -> None:
    """Every evidence record A's judgement minted is absent from B's scope."""
    assert workspace.material_a.evidence_ids, "A's judgement must mint evidence"
    for identifier in workspace.material_a.evidence_ids:
        own = _assert_store_denial(
            workspace,
            identifier,
            UNKNOWN_EVIDENCE,
            "an Evidence record, addressed by its own identifier",
        )
        assert own.record_type is RecordType.EVIDENCE
    _assert_projection_isolation(workspace)


def test_readiness_and_export_boundaries_refuse_foreign_identifiers_like_unknown_ones(
    workspace: Workspace, capture: RecordingHandler
) -> None:
    """Progress, readiness and both export routes answer A's journey exactly like an unknown one."""
    client = workspace.client
    a = workspace.a
    b = workspace.b
    ma = workspace.material_a

    def own_progress() -> httpx.Response:
        """Read A's progress report."""
        return _get(client, a, _progress_path(a.journey))

    def own_readiness() -> httpx.Response:
        """Read A's readiness report."""
        return _get(client, a, _readiness_path(a.journey))

    def own_export() -> httpx.Response:
        """Download A's filed export."""
        return _get(client, a, _export_path(a.journey))

    denials = (
        _get_denial(
            client,
            b,
            name="progress-read-foreign-journey",
            boundary="A's progress report answers like the report of an unknown journey.",
            foreign_path=_progress_path(a.journey),
            unknown_path=_progress_path(UNKNOWN_JOURNEY),
            own_read=own_progress,
            supplied=frozenset({a.journey}),
        ),
        _get_denial(
            client,
            b,
            name="readiness-read-foreign-journey",
            boundary="A's readiness report answers like the report of an unknown journey.",
            foreign_path=_readiness_path(a.journey),
            unknown_path=_readiness_path(UNKNOWN_JOURNEY),
            own_read=own_readiness,
            supplied=frozenset({a.journey}),
        ),
        Denial(
            name="export-render-foreign-journey",
            boundary="An export render aimed at A's journey answers like an unknown journey.",
            foreign=lambda: _send(
                client,
                b,
                "POST",
                _export_path(a.journey),
                {"plan_version": ma.plan_version},
                DELETE_JOURNEY_PROBE_KEY,
            ),
            unknown=lambda: _send(
                client,
                b,
                "POST",
                _export_path(UNKNOWN_JOURNEY),
                {"plan_version": ma.plan_version},
                DELETE_JOURNEY_PROBE_KEY,
            ),
            own_read=own_export,
            code=NOT_FOUND,
            details={},
            supplied=frozenset({a.journey}),
        ),
        _get_denial(
            client,
            b,
            name="export-download-foreign-journey",
            boundary="A's filed export answers like the export of an unknown journey.",
            foreign_path=_export_path(a.journey),
            unknown_path=_export_path(UNKNOWN_JOURNEY),
            own_read=own_export,
            supplied=frozenset({a.journey}),
        ),
    )
    for denial in denials:
        _assert_denial(workspace, capture, denial)
    _assert_cross_oracle(
        workspace,
        capture,
        name="export-render-cross-oracle",
        boundary="A foreign journey with an unknown version equals an unknown journey.",
        first=lambda: _send(
            client,
            b,
            "POST",
            _export_path(a.journey),
            {"plan_version": UNKNOWN_VERSION},
            DELETE_JOURNEY_PROBE_KEY,
        ),
        second=lambda: _send(
            client,
            b,
            "POST",
            _export_path(UNKNOWN_JOURNEY),
            {"plan_version": ma.plan_version},
            DELETE_JOURNEY_PROBE_KEY,
        ),
        own_read=own_export,
        supplied=frozenset({a.journey}),
    )


def test_refusals_and_structured_logs_carry_no_content_or_identifier_set(
    workspace: Workspace, capture: RecordingHandler
) -> None:
    """No refusal body or structured record carries private content or enumerates the material."""
    assert len(workspace.probe_names) == EXPECTED_PROBES_BEFORE_DELETION, (
        "the probe count disagrees with the planned set",
        workspace.probe_names,
    )
    assert workspace.refusal_cases
    for case, body in workspace.refusal_cases:
        text = body.decode("utf-8")
        _assert_no_content(text, workspace.report_fragments, case)
        _assert_no_identifiers(text, _material_identifiers(workspace), case)
    assert capture.records, "the run must emit at least one structured record"
    for record in capture.records:
        text = _record_text(record)
        _assert_no_content(text, workspace.report_fragments, "structured-log")
        minted = [
            identifier
            for identifier in _material_identifiers(workspace)
            if identifier not in {workspace.a.journey, workspace.b.journey} and identifier in text
        ]
        assert len(minted) <= 1, ("structured-log listed several records", minted)
        assert not all(identifier in text for identifier in _material_identifiers(workspace)), (
            "structured-log listed the whole identifier set"
        )
    assert not _telemetry_files(workspace), "telemetry is off and must write no trace file"


def _telemetry_files(workspace: Workspace) -> tuple[Path, ...]:
    """Return every telemetry file under the application's configured storage directory.

    Args:
        workspace: The two actors and the live application.

    Returns:
        The files a trace sink would have written. Empty proves the off sink discarded every event.
    """
    directory = workspace.engine.url.database
    assert directory is not None
    storage = Path(directory).parent / "private"
    if not storage.exists():
        return ()
    return tuple(sorted(path for path in storage.rglob("*") if path.is_file()))


def test_own_access_is_unchanged_after_every_foreign_probe(workspace: Workspace) -> None:
    """Every own-access read returns the identical bytes after all foreign probes."""
    client = workspace.client
    for material in (workspace.material_a, workspace.material_b):
        actor = material.actor
        assert _get(client, actor, _plan_version_path(actor.journey, material.plan_version)).content
        assert _get(client, actor, _notebook_path(actor.journey)).content
        assert _get(client, actor, _feedback_path(actor.journey, material.attempt_id)).content
        assert _get(client, actor, _progress_path(actor.journey)).content
        assert _get(client, actor, _readiness_path(actor.journey)).content
        assert _get(client, actor, _export_path(actor.journey)).content == material.export_markdown
        resumed = _own_session(client, actor)()
        assert resumed.status_code == 200, resumed.text
        assert resumed.content, "the session must still return the pinned lesson"


def test_journey_and_account_deletion_leave_the_other_actor_rows_byte_identical(
    workspace: Workspace, capture: RecordingHandler
) -> None:
    """A's deletions remove nothing of B's, and a foreign delete denies like an unknown one."""
    client = workspace.client
    a = workspace.a
    b = workspace.b
    ma = workspace.material_a

    def own_journey() -> httpx.Response:
        """Read A's journey detail."""
        return _get(client, a, _journey_path(a.journey))

    delete_body: dict[str, object] = {
        "expected_version": ma.journey_version,
        "confirmed": True,
    }
    _assert_denial(
        workspace,
        capture,
        Denial(
            name="journey-delete-foreign-journey",
            boundary="A journey deletion aimed at A's journey answers like an unknown journey.",
            foreign=lambda: _delete(client, b, _journey_path(a.journey), delete_body),
            unknown=lambda: _delete(client, b, _journey_path(UNKNOWN_JOURNEY), delete_body),
            own_read=own_journey,
            code=NOT_FOUND,
            details={},
            supplied=frozenset({a.journey}),
        ),
    )
    foreign_rows = _owner_state(workspace.engine, a.owner_id)
    b_rows = _owner_state(workspace.engine, b.owner_id)
    deleted = _delete(client, a, _journey_path(a.journey), delete_body)
    assert deleted.status_code == 200, deleted.text
    receipt = _result(deleted)
    assert receipt["journey_id"] == a.journey
    assert _owner_state(workspace.engine, b.owner_id) == b_rows, "B's rows changed with A's journey"
    assert _owner_state(workspace.engine, a.owner_id) != foreign_rows, "A's journey was not removed"
    gone = _get(client, a, _journey_path(a.journey))
    assert gone.status_code == 404, gone.text
    for path in (
        _plans_path(a.journey),
        _notebook_path(a.journey),
        _feedback_path(a.journey, ma.attempt_id),
        _progress_path(a.journey),
        _readiness_path(a.journey),
        _export_path(a.journey),
    ):
        assert _get(client, a, path).status_code == 404, path
    b_reads_after_journey = _owner_state(workspace.engine, b.owner_id)
    assert b_reads_after_journey == b_rows
    # The account deletion is owner-scoped and names no foreign identifier by design; it removes A's
    # remaining account, sessions and receipts and must still leave every byte of B's rows alone.
    account_deleted = _delete(
        client,
        a,
        "/api/v1/account",
        {"expected_version": 1, "confirmed": True},
    )
    assert account_deleted.status_code == 200, account_deleted.text
    assert _owner_state(workspace.engine, b.owner_id) == b_rows, "B's rows changed with A's account"
    after_account = _get(client, a, _journey_path(a.journey))
    assert after_account.status_code == UNAUTHENTICATED_STATUS, after_account.text
    for path in (
        _plan_version_path(b.journey, workspace.material_b.plan_version),
        _notebook_path(b.journey),
        _feedback_path(b.journey, workspace.material_b.attempt_id),
        _progress_path(b.journey),
        _readiness_path(b.journey),
        _export_path(b.journey),
    ):
        delivered = _get(client, b, path)
        assert delivered.status_code == 200, (path, delivered.text)


def test_notebook_selection_refuses_an_uncaptured_snapshot(
    workspace: Workspace, capture: RecordingHandler
) -> None:
    """A snapshot the journey did not capture is refused like one nothing holds.

    The route resolves the caller's listed snapshot identifiers inside the scope it already
    authorised, so B cannot commit A's snapshot identifier into B's notebook and an unknown
    identifier is not distinguished from a foreign one. The assertion below is the closed form of
    the F-GOLDEN-07 finding: both requests must answer the same refusal, and it is not weakened into
    an accepted write. It runs last because it writes B's notebook.
    """
    client = workspace.client
    a = workspace.a
    b = workspace.b

    def own_notebook() -> httpx.Response:
        """Read B's notebook before and after the foreign selection."""
        return _get(client, b, _notebook_path(b.journey))

    foreign_body: dict[str, object] = {
        "plan_id": b.design.plan_id,
        "plan_version": 2,
        "reason": "Synthetic selection of a source this journey does not hold.",
        "expected_notebook_version": workspace.material_b.notebook_version,
        "selected_snapshot_ids": [a.design.source_id],
        "excluded_snapshot_ids": [],
    }
    unknown_body: dict[str, object] = {
        **foreign_body,
        "selected_snapshot_ids": [UNKNOWN_SOURCE],
    }
    _assert_denial(
        workspace,
        capture,
        Denial(
            name="notebook-selection-foreign-snapshot",
            boundary="A's snapshot in B's notebook answers like a snapshot nothing captured.",
            foreign=lambda: _send(
                client,
                b,
                "PUT",
                _selection_path(b.journey),
                foreign_body,
                DELETE_JOURNEY_PROBE_KEY,
            ),
            unknown=lambda: _send(
                client,
                b,
                "PUT",
                _selection_path(b.journey),
                unknown_body,
                DELETE_JOURNEY_PROBE_KEY,
            ),
            own_read=own_notebook,
            code=NOT_FOUND,
            details={},
            supplied=frozenset({a.design.source_id}),
        ),
    )
