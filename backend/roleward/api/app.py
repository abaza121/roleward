"""The application factory: the API composition root and nothing more.

`create_app(settings)` wires the transport to the engine and returns a configured FastAPI
application. Building it opens no database, creates no directory and contacts no provider, so
building one for a test, an OpenAPI export or a process start has no side effect beyond reading the
prompt manifest, which is a packaged asset validated once at startup, and configuring how the input
audit record is delivered (see `inputs.configure_audit_delivery`). What a *start* does is stated
below: the lifespan records the committed reviewed catalog before the first request is served.

Three boundaries are deliberately visible here:

* **Explicit scope.** `/api/v1/meta` is the one route that still receives `DEV_SCOPE` through the
  router closure: a development-only principal recorded in ADR-004 (D-05) that exists to exercise
  the seam, authenticates nobody and grants no user data. Every authentication route in H1 resolves
  its own principal from the session cookie, so no route reads a scope from a request body, a query
  parameter or a header, and H2 adds the journey-scoped dependencies beside them. The journey,
  input, analysis, review and I2–I4 routers likewise take their owner and journey from the session
  and the path only, mounted here in every environment rather than behind the dev flag, so every
  authenticated route is scoped exactly as the journey routes are.
* **No import-time app.** This module defines no module-level `app`. Reading the environment at
  import would make importing the module a startup event and would let a developer's `.env` decide
  whether a test module can even be imported. The process entry point constructs `Settings` once
  (with `roleward.api.settings.load_settings`) and passes it to `create_app`.
* **No secret reachable from a route.** The settings object is not stored on the application and is
  not passed to a route. `create_app` copies only the mode and environment name into the meta
  context, so the provider key, base URL and model are not reachable from request handling at all.
  The database engine it does hold on `app.state` carries the configured file path and nothing else,
  the telemetry sink it holds carries the configured storage path that the local mode writes under,
  and the sign-in throttle it holds is a derived, secret-free collaborator: three integers and a
  clock, built from the auth settings rather than being the settings. None of them opens, creates or
  lists anything while the application is built.

The interactive documentation pages are disabled: they are HTML that needs inline scripts, while
every response on this origin carries a CSP that admits no script (plan section 8). The OpenAPI
document itself is still generated from the routes and is exported to a committed file by F2. The
application publishes it with every inline schema definition hoisted into `components.schemas`,
because a request body declared through `openapi_extra` carries document-root pointers that a path
item cannot resolve; without that step the pinned client generator refuses the document instead of
generating from it. The relocation changes no property, bound or description and repeats to the
same document.

The database engine is created once, held on the application and disposed in the lifespan. Creating
it opens no connection and creates no file, which is what keeps `create_app` side-effect free and
lets `/healthz` and `/api/v1/meta` answer on a host whose configured database does not exist. A
test that enters `with TestClient(...) as client` runs the lifespan and therefore releases the file
handle on every platform when the block exits.

The I2–I4 surface is composed here, and only here
-----------------------------------------------
`create_app` is the one place the plan, notebook, session, assessment, readiness, export and
deletion routers are mounted, and the one place their storage-backed implementations are published
on `app.state`. Each surface implements the protocol its service module declares and resolves an
owner or journey record through the same store the routes' guards read, so an unauthenticated
request is refused before a surface is called and a foreign journey is the identical `NOT_FOUND` an
absent one raises. The composition itself (`roleward.api.composition`) binds the sixteen I2–I4
operation handlers for the facade; the surfaces call the engine runtimes with the stores, gateway,
clock and identifier authority that composition built, so a route still reaches no model, provider
or SQLite statement itself.

The operation-family ceilings are wired at the same seam
The composition derives one `OwnerOperationLedger` from `Settings.owner_operation_ceilings`, and
this module gives that same instance to the mounted plan runner and to the notebook, session and
export surfaces. A plan generation is admitted by the runner before it claims a run; a research
run is admitted by the research adapter before any search starts; a tutor turn and an export are
admitted before their runtimes read or write. A reuse or a replay under the same `Idempotency-Key`
keeps its one slot, an operation with no counted family is untouched, and the counters never read
or change the live-model USD ledger.

The worker's dispatch budget is composed here, with the worker
--------------------------------------------------------------
A queued dispatch reserves its spend hold before it writes the dispatch marker and settles the hold
after the provider call, and INF-A05 left that admission optional at the worker's constructor. This
factory therefore supplies it: when `analysis_worker_enabled` is true the worker is built with one
`DispatchBudget` whose port is a `SqliteSpendReservations` over the application's own engine and
whose ceiling is the documented worst case of one extraction attempt, priced from the Engine Spec
token ceilings at the published rates. The port borrows the engine the application already holds and
reads the ledger rows that engine already stores, so no second engine, database file, table or
setting exists. With the setting false nothing is constructed: the start returns before the worker
or its port is built, so an operator who switches the executor off keeps the synchronous analysis
path and opens no connection for either.

The review strategy is composed at the same seam, from the published flag: the worker is handed
`ReviewOptions(two_way_enabled=settings.analysis_review_two_way_enabled)`, so an operator who sets
`ROLEWARD_ANALYSIS_REVIEW_TWO_WAY_ENABLED` gets the overlap the setting documents, and a default
deployment composes the serial chain (`False`) it ships. Nothing else about the worker changes, and
the overlap still needs the aggregate admission above, which this factory supplies.

Mounting is additive: the routes mounted before this surface keep their paths, status codes and
payloads, and each new router is included exactly once after the deeper journey-bound patterns so
no shallow pattern shadows it. `backend/openapi.json` and `frontend/src/api/generated.d.ts` are
generated from this factory, so a route that exists only in a router module is invisible to every
client; the registration tests prove the published table and the mounted table are the same.

The reviewed catalog is seeded by the lifespan, not by a request
----------------------------------------------------------------
The shared vocabulary every analyst attempt reads is the stored reviewed catalog, and nothing on a
request path writes it. The lifespan therefore records the committed seed document once, through
the catalog adapter's existing write seam and before the application serves its first request, so a
migrated database serves an analysis surface with a reviewed vocabulary whether or not a test ever
seeded it. The write is idempotent — the adapter reports an unchanged version instead of writing a
second one — so a restart over the same file adds nothing.

One failure is tolerated: a database that is not migrated. A process whose configured database file
does not exist, or records no migration revision, skips the seed with one structured record and
starts exactly as before, so `/healthz` and `/api/v1/meta` still answer on a host the migration gate
has not seen yet. Nothing else is caught: a present schema that refuses the seed fails the start
instead of serving a surface whose first analysis would be refused for want of a vocabulary.
"""

from __future__ import annotations

import hashlib
import logging
import threading
import uuid
from collections.abc import AsyncGenerator, Callable, Iterator, Mapping
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from types import MappingProxyType
from typing import Final, cast

from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import Engine, inspect

from roleward.adapters.extract.html import SafeHtmlExtractor
from roleward.adapters.llm.live import LiveGateway, ProbeOnFirstCall
from roleward.adapters.llm.scripted import ScriptedGateway, load_prompt_manifest
from roleward.adapters.persistence.evaluations import (
    EvaluationReceiptCommit,
    evaluation_request_document,
)
from roleward.adapters.persistence.goals import SqliteGoalStore
from roleward.adapters.persistence.paths import SqliteGoalGapStore, SqliteSkillPathStore
from roleward.adapters.persistence.plans import SqlitePlanRevisionStore
from roleward.adapters.persistence.projections import (
    SqlitePathProgressStore,
    SqliteProjectionStore,
)
from roleward.adapters.persistence.skill_profile import SqliteSkillProfileStore
from roleward.adapters.persistence.spend_reservations import (
    SqliteSpendReservations,
    sqlite_spend_ledger,
)
from roleward.adapters.persistence.sqlite.analysis_runs import SqliteAnalysisRuns
from roleward.adapters.persistence.sqlite.analysis_work_items import AnalysisWorkItemStore
from roleward.adapters.persistence.sqlite.commit import SqliteCommitter
from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.knowledge_catalog import SqliteKnowledgeCatalog
from roleward.adapters.persistence.sqlite.store import SqliteRecordStore
from roleward.adapters.search.composite import build_search_provider
from roleward.api.analysis import (
    ANALYSIS_GATEWAY_ATTRIBUTE,
    ANALYST_PROMPT_VERSION,
    CANDIDATE_PROMPT_VERSION,
    TaskPinnedGateway,
    build_analysis_service,
)
from roleward.api.analysis_timing import (
    ANALYSIS_TIMING_PROFILE_ATTRIBUTE,
    AnalysisTimingProfile,
    load_timing_profile,
)
from roleward.api.analysis_worker import (
    ANALYSIS_WORKER_LOGGER_NAME,
    AnalysisWorker,
    DispatchBudget,
    ReviewOptions,
    WorkerLimits,
)
from roleward.api.assessment import (
    ASSESSMENT_SURFACE_ATTRIBUTE,
    AssessmentSurface,
    AttemptAssessmentResult,
    AttemptFeedback,
    AttemptSubmissionBody,
    AttemptSubmissionResult,
    EvaluationReviewBody,
    EvaluationReviewFiling,
)
from roleward.api.auth import SignInThrottle
from roleward.api.catalog import CatalogService
from roleward.api.composition import (
    DEFAULT_EVIDENCE_SCOPE,
    DEFAULT_OPERATION_HOLDER,
    FIXTURE_RESEARCH_MISSING_MESSAGE,
    LIVE_RESEARCH_UNAVAILABLE_MESSAGE,
    I2I4Stores,
    RuntimeLimits,
    build_fixture_research,
    compose_i2_i4,
)
from roleward.api.deletion import DELETION_SURFACE_ATTRIBUTE, DeletionResult, DeletionSurface
from roleward.api.errors import register_error_handlers
from roleward.api.export import (
    EXPORT_SURFACE_ATTRIBUTE,
    ExportRenderResult,
    ExportSurface,
    StoredExport,
)
from roleward.api.goal import GOAL_SURFACE_ATTRIBUTE, GoalSurface
from roleward.api.middleware import add_http_middleware
from roleward.api.notebook import (
    NOTEBOOK_ADMISSION_ATTRIBUTE,
    NOTEBOOK_SURFACE_ATTRIBUTE,
    NotebookDocument,
    NotebookNoteBody,
    NotebookSelectionBody,
    NotebookSelectionResult,
    NotebookSourceView,
    NotebookSurface,
    PackPreparationResult,
    PackPrepareBody,
    PackSourceView,
    PassageExcerpt,
    build_notebook_admission_service,
)
from roleward.api.plans import (
    PLAN_SURFACE_ATTRIBUTE,
    PlanRevisionProposal,
    PlanSurface,
    ScheduledPlanActivity,
    StoredPlanActivities,
    StoredPlanRevision,
    StoredPlanVersion,
)
from roleward.api.profile import PROFILE_SURFACE_ATTRIBUTE, ProfileSurface
from roleward.api.readiness import READINESS_SURFACE_ATTRIBUTE, ReadinessSurface
from roleward.api.routes import (
    analysis,
    analysis_operations,
    assessment,
    auth,
    catalog,
    deletion,
    dev_fixtures,
    export,
    goal,
    health,
    inputs,
    journeys,
    meta,
    notebook,
    plans,
    profile,
    readiness,
    review,
    sessions,
)
from roleward.api.routes.catalog import CATALOG_SERVICE_ATTRIBUTE
from roleward.api.routes.meta import MetaContext, build_identifier
from roleward.api.sessions import (
    SESSION_SURFACE_ATTRIBUTE,
    ExposureRecordBody,
    ExposureResult,
    LessonMaterialisationBody,
    LessonMaterialisationResult,
    SessionStartBody,
    SessionStartResult,
    SessionSurface,
    TurnOperationState,
    TurnStartBody,
    TutorTurnOperation,
)
from roleward.api.settings import LlmMode, SearchProvider, Settings
from roleward.api.telemetry import build_sink
from roleward.engine.contracts.assessment import (
    Attempt,
    Evaluation,
    EvaluationReview,
    Observation,
    ReadinessReport,
)
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.evidence import Evidence
from roleward.engine.contracts.export import SourceManifestEntry
from roleward.engine.contracts.ids import (
    ActivityId,
    AttemptId,
    EvaluationId,
    NoteId,
    ObjectiveId,
    PlanId,
    RunId,
    SessionId,
    SpanId,
)
from roleward.engine.contracts.knowledge import ContractValidationError
from roleward.engine.contracts.notebook import (
    LearningNotebook,
    LessonSourcePackStatus,
    NotebookNoteList,
    NotebookNoteVersion,
    ResearchBudget,
    SessionDraft,
    SourceEvaluationDecision,
    StudySession,
    StudySessionStatus,
)
from roleward.engine.contracts.planning import (
    Activity,
    LearningObjective,
    PlanApprovalState,
    PlanVersion,
    Rubric,
)
from roleward.engine.contracts.research import RESEARCH_QUERY_TASK
from roleward.engine.contracts.scope import Scope
from roleward.engine.contracts.sources import (
    SourceAccessState,
    SourceReusePolicy,
    SourceSnapshot,
)
from roleward.engine.ports.knowledge_catalog import CatalogSeedReceipt, CatalogWrite
from roleward.engine.ports.model_gateway import (
    MAX_ANALYSIS_CALLS,
    MAX_EXTRACTION_CONTEXT_TOKENS,
    MAX_EXTRACTION_OUTPUT_TOKENS,
    ModelGateway,
)
from roleward.engine.ports.store import (
    InvalidDocumentFailure,
    NotFoundFailure,
    RecordStore,
    RecordType,
    payload_content_hash,
)
from roleward.engine.runtime import candidate_analysis, gap_analysis, job_analysis
from roleward.engine.runtime.assessment import (
    ASSESSOR_TASK,
    assess_attempt,
    classify_assistance,
    review_note_key,
    submission_method,
    submit_attempt,
)
from roleward.engine.runtime.deletion import delete_account, delete_journey
from roleward.engine.runtime.errors import (
    ConflictFailure,
    PermissionFailure,
    RolewardError,
    ValidationFailure,
)
from roleward.engine.runtime.evidence import (
    EvaluationReviewRequest,
    project_skill_state,
    record_evaluation_evidence,
    review_evaluation,
)
from roleward.engine.runtime.export import export_journey
from roleward.engine.runtime.extraction import ExtractionLimits
from roleward.engine.runtime.facade import OperationFacade
from roleward.engine.runtime.goal import GoalService
from roleward.engine.runtime.goal_catalog import GoalCatalog, load_goal_catalog, seed_goal_catalog
from roleward.engine.runtime.goal_gap import GoalGapService
from roleward.engine.runtime.ingestion import SourceIngestionService, mint_run_id
from roleward.engine.runtime.knowledge_seed import load_committed_seed
from roleward.engine.runtime.learning_path import LearningPathService
from roleward.engine.runtime.lesson import (
    LESSON_MATERIALISER_TASK,
    LessonMaterialisationRequest,
    materialise_lesson,
)
from roleward.engine.runtime.llm_pricing import CallCeiling
from roleward.engine.runtime.notebook import (
    LivePackResearch,
    NotebookNoteRequest,
    NotebookSelectionRequest,
    PackPreparationRequest,
    PackResearch,
    PackResearchRequest,
    PackResearchResult,
    PackSearchMode,
    RetrievalBudget,
    list_notes,
    prepare_source_pack,
    resolve_pack_search_mode,
    save_note,
    select_notebook_sources,
)
from roleward.engine.runtime.operation_registry import (
    ASSESS_ATTEMPT,
    EXPORT_JOURNEY,
    GENERATE_PLAN,
    PREPARE_SOURCE_PACK,
    TUTOR_TURN,
    AssessAttemptPayload,
    GetNextActionPayload,
    GetReadinessPayload,
    NextActionReport,
    OperationHandler,
    SubmitAttemptPayload,
    TutorTurnPayload,
)
from roleward.engine.runtime.path_change import PathChangeService
from roleward.engine.runtime.path_progress import PathProgressService
from roleward.engine.runtime.plan_projection import persist_plan_document
from roleward.engine.runtime.planning import (
    PLANNER_TASK,
    CatalogueEntry,
    GeneratePlanRequest,
    PlanApproval,
    PlanApprovalRequest,
    PlanDraft,
    PlanGenerator,
    PlanRevisionRequest,
    ReviewedCatalogue,
    approve_plan,
    mint_generated_id,
    propose_revision,
)
from roleward.engine.runtime.progress import ProgressReportService
from roleward.engine.runtime.readiness import get_next_action, get_readiness
from roleward.engine.runtime.runner import (
    OperationRunner,
    OwnerOperationBudgetFailure,
    OwnerOperationLedger,
    RunSnapshot,
)
from roleward.engine.runtime.session import (
    ASSISTANCE_STRENGTH,
    ExposureRequest,
    RecordedExposure,
    StartedSession,
    StartSessionRequest,
    assistance_for_next_attempt,
    record_exposure,
    start_session,
)
from roleward.engine.runtime.skill_profile import SkillProfileService
from roleward.engine.runtime.tutor import (
    TUTOR_TASK,
    TutorTurnCommitted,
    TutorTurnEvent,
    TutorTurnStream,
    tutor_turn,
)

#: Development-only owner identifier for the meta probe (ADR-004, D-05).
#:
#: It exists to exercise scope and isolation in the one route that reaches the engine without a
#: session, and it authenticates nobody: `DEV_SCOPE` grants no user data, names no account and is
#: not accepted from any request. The authentication routes never use it.
DEV_PRINCIPAL_OWNER_ID: Final[str] = "dev-principal"

#: Scope the meta probe uses when it reaches the engine. Journey-bound operations pass the journey
#: explicitly once one exists; the meta probe is owner-scoped, so the journey is explicitly `None`
#: rather than absent.
DEV_SCOPE: Final[Scope] = Scope(owner_id=DEV_PRINCIPAL_OWNER_ID, journey_id=None)

#: Key of the JSON Schema definitions block pydantic emits beside an inline schema fragment.
INLINE_DEFINITIONS_KEY: Final[str] = "$defs"

#: Pointer prefix an inline fragment's nested-model references carry: document-root relative, so it
#: does not resolve from the path item the fragment is published under.
INLINE_DEFINITIONS_REF_PREFIX: Final[str] = "#/$defs/"

#: Pointer prefix a published component is referenced by.
COMPONENT_REF_PREFIX: Final[str] = "#/components/schemas/"

#: Table the migration gate reads its recorded revision from.
#:
#: Alembic creates and owns it, so its presence is the one fact that separates a migrated database
#: from a file the gate has never seen. The start-up seed asks for the same record the gate reports
#: rather than guessing from the database's size or from the tables it happens to find.
MIGRATION_RECORD_TABLE: Final[str] = "alembic_version"

#: Logger the one start-up catalog record is written to.
CATALOG_LOGGER_NAME: Final[str] = "roleward.api.catalog"

#: Event of the record a start writes when it stored the committed catalog for the first time.
CATALOG_SEEDED_EVENT: Final[str] = "catalog_seeded"

#: Event of the record a start writes when the committed catalog was already stored unchanged.
CATALOG_SEEDED_UNCHANGED_EVENT: Final[str] = "catalog_seeded_unchanged"

#: Event of the record a start writes when it skipped seeding an unmigrated database.
CATALOG_SEED_SKIPPED_EVENT: Final[str] = "catalog_seeded_skipped"

#: Fixed reason the skipped record carries.
#:
#: It names the one tolerated case, so an operator reads why the vocabulary is absent without the
#: record holding a database path, a statement or any reviewed text.
CATALOG_SEED_SKIP_REASON: Final[str] = "the database holds no migrated schema"

_CATALOG_LOGGER: Final[logging.Logger] = logging.getLogger(CATALOG_LOGGER_NAME)

#: Name of the one thread the queued-analysis executor runs on (INF-A04).
#:
#: The name is the only process-visible fact about the worker a test or an operator needs: exactly
#: one thread carries it when the setting is on, and none carries it when the setting is off.
ANALYSIS_WORKER_THREAD_NAME: Final[str] = "roleward-analysis-worker"

#: Longest shutdown waits for that thread to observe the stop event, in seconds.
#:
#: The loop waits at most one idle poll between ticks, so this bound is an order of magnitude above
#: what a healthy worker needs; a longer wait would hold the process open without recovering a
#: thread that already skipped its stop flag.
ANALYSIS_WORKER_JOIN_SECONDS: Final[float] = 5.0

#: Event of the record a start writes when the worker is configured but cannot run.
ANALYSIS_WORKER_SKIPPED_EVENT: Final[str] = "analysis_worker_skipped"

#: Fixed reason the skipped-start record carries; it names no path and no stored content.
ANALYSIS_WORKER_SKIPPED_REASON: Final[str] = "the database holds no migrated schema"

_ANALYSIS_WORKER_LOGGER: Final[logging.Logger] = logging.getLogger(ANALYSIS_WORKER_LOGGER_NAME)

#: Logger the one start-up record about the optional analysis timing profile is written to (UX-12).
TIMING_PROFILE_LOGGER_NAME: Final[str] = "roleward.api.analysis_timing"

#: Event of the record a start writes when the configured timing profile was loaded and is used.
TIMING_PROFILE_LOADED_EVENT: Final[str] = "analysis_timing_profile_loaded"

#: Event of the record a start writes when a configured timing profile was refused.
#:
#: It carries the closed refusal reason and nothing else: no path, no document, no value and no
#: model identifier, so a start-up log cannot disclose the configuration it reports on.
TIMING_PROFILE_REFUSED_EVENT: Final[str] = "analysis_timing_profile_refused"

_TIMING_PROFILE_LOGGER: Final[logging.Logger] = logging.getLogger(TIMING_PROFILE_LOGGER_NAME)


def _definition_comparison_copy(value: object) -> object:
    """Return a copy of one schema value with every inline reference repointed.

    Two generated copies of the same model can differ only in where their nested references point:
    a body declared through `openapi_extra` references its nested models under a local `$defs`
    block while an already-published component references them under `components.schemas`. The
    relocation rewrites exactly those pointers, so equality is asserted on the relocated form and
    a genuine difference — a property, bound, format or description — still fails loudly.

    Args:
        value: Any schema value; the value itself is never mutated.

    Returns:
        The copy, with every `#/$defs/<name>` reference expressed as `#/components/schemas/<name>`.
        Scalars and lists are copied deeply enough that no original value is shared.
    """
    if isinstance(value, dict):
        mapping = cast("dict[str, object]", value)
        copy = {key: _definition_comparison_copy(child) for key, child in mapping.items()}
        reference = mapping.get("$ref")
        if isinstance(reference, str) and reference.startswith(INLINE_DEFINITIONS_REF_PREFIX):
            copy["$ref"] = COMPONENT_REF_PREFIX + reference.removeprefix(
                INLINE_DEFINITIONS_REF_PREFIX
            )
        return copy
    if isinstance(value, list):
        return [_definition_comparison_copy(item) for item in cast("list[object]", value)]
    return value


def _schema_objects_with_inline_definitions(value: object) -> list[dict[str, object]]:
    """Collect every schema object in a JSON document that carries an inline `$defs` block.

    Args:
        value: Any value of the generated document; `create_app` passes the whole document.

    Returns:
        The mappings that hold a `$defs` member, outermost first. The list is materialised before
        the caller changes anything, so popping a block cannot disturb the traversal.
    """
    found: list[dict[str, object]] = []
    if isinstance(value, dict):
        mapping = cast("dict[str, object]", value)
        children = list(mapping.values())
        if INLINE_DEFINITIONS_KEY in mapping:
            found.append(mapping)
    elif isinstance(value, list):
        children = list(cast("list[object]", value))
    else:
        return found
    for child in children:
        found.extend(_schema_objects_with_inline_definitions(child))
    return found


def _repoint_inline_definition_refs(value: object) -> None:
    """Point every inline definition reference at the component it was published as.

    Args:
        value: Any value of the generated document, mutated in place when it is a mapping or a
            list. A reference is only rewritten when it names an inline definition; a reference to
            a component, a scalar or an external document is left exactly as it was.
    """
    if isinstance(value, dict):
        mapping = cast("dict[str, object]", value)
        reference = mapping.get("$ref")
        if isinstance(reference, str) and reference.startswith(INLINE_DEFINITIONS_REF_PREFIX):
            mapping["$ref"] = COMPONENT_REF_PREFIX + reference.removeprefix(
                INLINE_DEFINITIONS_REF_PREFIX
            )
        children = list(mapping.values())
    elif isinstance(value, list):
        children = list(cast("list[object]", value))
    else:
        return
    for child in children:
        _repoint_inline_definition_refs(child)


def _hoist_inline_definitions(document: dict[str, object]) -> None:
    """Publish every inline `$defs` entry as a component schema and repoint its references.

    A request body declared through `openapi_extra` is a JSON Schema fragment that pydantic builds
    on its own, so its nested models sit under a local `$defs` block and are referenced with
    document-root pointers such as `#/$defs/PreviewProvenance`. Those pointers do not resolve from
    the path item the fragment is embedded in, which makes the pinned `openapi-typescript` refuse
    the document instead of generating a client from it. Hoisting each entry into
    `components.schemas` and rewriting the pointers relocates the same schemas: no property, bound,
    format or description changes, and the request body still describes exactly what the routes
    validate.

    Args:
        document: Generated OpenAPI document; mutated in place so the exporter, the committed file
            and a served document stay byte-comparable.

    Raises:
        RuntimeError: If `components` is not an object, an inline block is not an object, or a
            definition's name is already published with a different body. A real collision fails
            the publication loudly rather than publishing one schema under another's name.
    """
    components_value = document.setdefault("components", {})
    if not isinstance(components_value, dict):
        raise RuntimeError("the OpenAPI document's components member is not an object")
    schemas_value = cast("dict[str, object]", components_value).setdefault("schemas", {})
    if not isinstance(schemas_value, dict):
        raise RuntimeError("the OpenAPI document's components.schemas member is not an object")
    schemas = cast("dict[str, object]", schemas_value)
    for container in _schema_objects_with_inline_definitions(document):
        definitions_value = container.pop(INLINE_DEFINITIONS_KEY)
        if not isinstance(definitions_value, dict):
            raise RuntimeError("an inline schema definitions block is not an object")
        for name, definition in cast("dict[str, object]", definitions_value).items():
            published = schemas.get(name)
            if published is not None and _definition_comparison_copy(
                published
            ) != _definition_comparison_copy(definition):
                raise RuntimeError(
                    f"the inline schema definition {name!r} collides with a published component"
                )
            schemas[name] = definition
    _repoint_inline_definition_refs(document)


class _PublishingApplication(FastAPI):
    """Application whose generated document is dereferenceable by the pinned client generator.

    It changes no routing and no request handling; the only thing it adds is the publication step
    `_hoist_inline_definitions` performs, so a body declared through `openapi_extra` is published
    as reusable components rather than as pointers the document cannot resolve.
    """

    def openapi(self) -> dict[str, object]:
        """Generate the document and publish its inline definitions as component schemas.

        Returns:
            The application's OpenAPI document, cached by the base implementation, with every
            inline `$defs` block relocated to `components.schemas` and every pointer to it
            rewritten to the new location.
        """
        document = cast("dict[str, object]", super().openapi())
        _hoist_inline_definitions(document)
        return document


def new_run_id() -> RunId:
    """Mint one operation run identifier for the facade.

    Returns:
        A fresh lowercase `run:<uuid7>` value. D-04 requires identifiers to come from an injected
        authority; the ids port that will own this generation is not implemented in the tasks this
        shell depends on, so the composition root supplies the only implementation the API calls.
        It is replaced when that port lands, without changing a route.
    """
    return f"run:{uuid.uuid7()}"


def _mint_note_id() -> NoteId:
    """Mint one private notebook note identifier for a note create.

    Returns:
        A fresh lowercase `note:<uuid7>` value, which is D-04's identifier space for a private note.
        The runtime receives this authority as its `new_note_id` argument, so a note identifier is
        never generated inside the engine, and a route can never choose one: an update names the
        note it rewrites and a create has none to name.
    """
    return f"note:{uuid.uuid7()}"


def _migrated_schema_present(engine: Engine, database_path: Path) -> bool:
    """Report whether the configured database holds the migrated schema.

    Args:
        engine: Engine over the configured database. It is only opened for a file that already
            exists, because opening a SQLite path that names no file creates it.
        database_path: Configured database file, including `:memory:` or a path whose directory is
            absent.

    Returns:
        True when the file exists and records a migration revision. False for a database that is not
        migrated: a missing file, a file that is not a database yet, and the in-memory sentinel all
        report no schema.

    Notes:
        The probe reads the same record the migration gate reports and writes nothing: the inspector
        asks the schema whether `alembic_version` exists. A file that exists but holds no schema is
        therefore skipped as an unmigrated database instead of being seeded into an implicit file,
        and no directory or database file is created for a process that starts without one. A
        schema recorded at an older revision is reported as migrated — the tables the seed writes
        arrive in one revision — so an incomplete schema fails the seed rather than being skipped.
    """
    if not database_path.is_file():
        return False
    return inspect(engine).has_table(MIGRATION_RECORD_TABLE)


def _receipt_fields(receipt: CatalogSeedReceipt) -> dict[str, int]:
    """Build the closed field set of one start-up catalog record.

    Args:
        receipt: Receipt the seeding call returned for the committed document.

    Returns:
        The catalog version and the entry and claim counts of that version, so an operator can see
        what the start recorded without any database path, statement or reviewed text.
    """
    return {
        "catalog_version": receipt.catalog_version,
        "entry_count": receipt.entry_count,
        "alias_count": receipt.alias_count,
    }


def _seed_reviewed_catalog(engine: Engine, database_path: Path, catalog: GoalCatalog) -> None:
    """Record the committed reviewed catalog once, before the process serves a request.

    The vocabulary write goes through `seed_goal_catalog`, which delegates to the same catalog
    adapter `seed_committed_catalog` uses and then reports the composed graph and template versions
    beside it. Seeding the composed catalogue rather than the bare seed is what makes the one
    start-up write describe every reviewed document this build serves: the graph edges and the goal
    templates are read-only data with no table of their own (plan §7.4), so the receipt's version
    and counts stay the vocabulary's and the composition's versions are logged from the same call.

    Args:
        engine: Engine the application holds for the configured database.
        database_path: Configured database file, used to recognise an unmigrated database without
            opening and thereby creating it.
        catalog: The one loaded reviewed catalogue this application serves. It is the instance the
            I5 handlers were built over and `CatalogService` projects, so the start writes exactly
            the documents a request will read.

    Raises:
        CatalogSeedConflict: If the stored version holds different content from the committed
            document. A reviewed version is immutable, so the start fails instead of overwriting it.
        CatalogWriteFailure: If the schema refuses a catalog row, in which case nothing of the
            version was stored.
        KnowledgeSeedError: If the committed seed document is missing, unreadable or invalid. That
            is a broken build, and a process must not serve an analysis surface without it.

    Notes:
        The write is only skipped when the migration gate has no record for the database, and the
        skip is one record that names the fixed reason. A second start over the same database asks
        the adapter for the same version, receives the no-op receipt, and writes nothing; the entry
        and claim counts are unchanged and the tables still hold one version.
    """
    if not _migrated_schema_present(engine, database_path):
        _CATALOG_LOGGER.info(CATALOG_SEED_SKIPPED_EVENT, extra={"reason": CATALOG_SEED_SKIP_REASON})
        return
    seeded = seed_goal_catalog(catalog, catalog_store=SqliteKnowledgeCatalog(engine))
    event = (
        CATALOG_SEEDED_EVENT
        if seeded.vocabulary.outcome is CatalogWrite.WRITTEN
        else CATALOG_SEEDED_UNCHANGED_EVENT
    )
    _CATALOG_LOGGER.info(event, extra=_receipt_fields(seeded.vocabulary))


def _build_lifespan(
    engine: Engine,
    database_path: Path,
    catalog: GoalCatalog,
    *,
    settings: Settings,
    gateway: ModelGateway | None,
) -> Callable[[FastAPI], AbstractAsyncContextManager[None]]:
    """Build the application lifespan that seeds the catalog and releases the engine.

    Args:
        engine: The engine `create_app` created and stored on the application.
        database_path: Configured database file the engine was built for; the start-up seed reads
            it to tell an unmigrated database from a migrated one without creating a file.
        catalog: The one loaded reviewed catalogue `create_app` composes, which is what the seed
            writes and what every goal-layer request reads.
        settings: Validated settings. The analysis-worker setting and its lease decide whether and
            how this process starts the one executor, and the configured live budget is the cap its
            dispatch holds are taken against.
        gateway: The composed live model gateway, or `None` in fixture mode. The executor's service
            resolves the committed scripted adapters itself when this is `None`, exactly as a
            request does.

    Returns:
        A lifespan that records the committed reviewed catalog at start-up, optionally runs the one
        queued-analysis executor, and disposes the engine at shutdown. Disposal closes the pooled
        connections, which releases the SQLite file handle and checkpoints the WAL sidecar; it is a
        no-op for an engine that never opened a connection.

    Notes:
        The seed runs before the first request is served, because every analyst attempt reads the
        stored vocabulary and a request path must never write it. It is idempotent, so a restart
        over the same database is a no-op receipt rather than a second version. The one tolerated
        failure is an unmigrated database, which is skipped with one record so the process still
        answers `/healthz`; any other failure propagates out of startup.

        The worker is composed from the engine and stores this application already owns, so it can
        never address a second database, and its dispatch budget is a reservation port over that
        same engine, so every dispatched call holds its spend before its marker and settles once
        after it. It starts only after the catalog seed and only when the
        `ROLEWARD_ANALYSIS_WORKER_ENABLED` setting is true, which is the default: a single-process
        deployment is the only supported topology, and its one worker thread is what a queued
        review needs in order to run at all. With the flag set to false no worker is built, no
        reservation port is constructed, no thread is started and no connection is opened for one.
        Shutdown sets the stop event, joins the one thread within `ANALYSIS_WORKER_JOIN_SECONDS`,
        and then disposes the engine; it starts and stops nothing else.
    """

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncGenerator[None]:
        """Record the reviewed catalog, serve requests, then dispose the engine.

        Args:
            application: Application being served; the engine, settings and gateway are captured
                here, and the composed worker is published on its state for operators and tests.

        Yields:
            Control while the process serves requests, only after the catalog write or its
            documented skip has completed and any worker this deployment configured is running.
        """
        _seed_reviewed_catalog(engine, database_path, catalog)
        stop = threading.Event()
        _, thread = _start_analysis_worker(
            application,
            engine=engine,
            database_path=database_path,
            settings=settings,
            gateway=gateway,
            stop=stop,
        )
        try:
            yield
        finally:
            stop.set()
            if thread is not None:
                thread.join(timeout=ANALYSIS_WORKER_JOIN_SECONDS)
            engine.dispose()

    return lifespan


def _start_analysis_worker(
    application: FastAPI,
    *,
    engine: Engine,
    database_path: Path,
    settings: Settings,
    gateway: ModelGateway | None,
    stop: threading.Event,
) -> tuple[AnalysisWorker | None, threading.Thread | None]:
    """Start the one queued-analysis executor this deployment configured, or start nothing.

    Args:
        application: Application the composed worker is published on, so a test or an operator can
            see whether this process runs one without inspecting threads.
        engine: The application's engine; the worker's stores and service borrow its pool.
        database_path: Configured database file, used to tell an unmigrated database apart: the
            queue table only exists on a migrated one, so starting a poll over a database that has
            no schema would log a failure twice a second forever.
        settings: Validated settings; `analysis_worker_enabled` is the one gate.
        gateway: The composed live model gateway, or `None` to use the committed scripted adapters.
        stop: Event the executor waits on between ticks and that shutdown sets.

    Returns:
        The composed worker and its thread, or `(None, None)` when this deployment runs none. The
        worker is published on `application.state.analysis_worker` either way, so `None` there
        states the same fact as the absent thread.
    """
    if not settings.analysis_worker_enabled:
        application.state.analysis_worker = None
        return None, None
    if not _migrated_schema_present(engine, database_path):
        _ANALYSIS_WORKER_LOGGER.info(
            ANALYSIS_WORKER_SKIPPED_EVENT,
            extra={"reason": ANALYSIS_WORKER_SKIPPED_REASON},
        )
        application.state.analysis_worker = None
        return None, None
    worker = _build_analysis_worker(engine=engine, settings=settings, gateway=gateway)
    thread = threading.Thread(
        target=worker.run,
        args=(stop,),
        name=ANALYSIS_WORKER_THREAD_NAME,
        daemon=True,
    )
    thread.start()
    application.state.analysis_worker = worker
    return worker, thread


#: Conservative token envelope of one extraction call, priced at the published rates: the Engine
#: Spec prompt and completion ceilings of a single call, with no cache discount assumed. It is also
#: the charge the reservation port records for one ledger row whose usage is unknown.
_ANALYSIS_CALL_CEILING: Final[CallCeiling] = CallCeiling(
    context_tokens=MAX_EXTRACTION_CONTEXT_TOKENS,
    output_tokens=MAX_EXTRACTION_OUTPUT_TOKENS,
)

#: Conservative envelope of one queued dispatch: every call the run's budget permits, each at the
#: per-call ceiling above. It prices what the attempt may bill, never what a provider replied.
_ANALYSIS_DISPATCH_CEILING: Final[CallCeiling] = replace(
    _ANALYSIS_CALL_CEILING, calls=MAX_ANALYSIS_CALLS
)


def _build_analysis_worker(
    *, engine: Engine, settings: Settings, gateway: ModelGateway | None
) -> AnalysisWorker:
    """Compose the executor over the application's own engine, run store and service.

    Args:
        engine: The application's engine. The registry, the run store, the analysis service and the
            spend reservation port are all built over it, so the worker reads and holds the same
            rows the routes wrote.
        settings: Validated settings; the worker's lease, the budget its dispatches are held
            against and the review strategy it asks the split for come from here.
        gateway: The composed live gateway, or `None` in fixture mode so the service resolves the
            committed scripted adapters over this engine's reviewed catalog.

    Returns:
        One worker bound to one holder identity, which embeds a process-local random value so two
        processes never claim under the same name, to one dispatch budget whose port reserves
        before the marker and settles after the call, and to the review strategy the published
        two-way flag selects — serial unless an operator opted in. Building it opens no connection
        and calls no model: the first claim is the first statement.
    """
    runs = SqliteAnalysisRuns(engine)
    return AnalysisWorker(
        work_items=AnalysisWorkItemStore(engine),
        runs=runs,
        service=build_analysis_service(
            store=SqliteRecordStore(engine),
            runs=runs,
            catalog=SqliteKnowledgeCatalog(engine),
            new_run_id=mint_run_id,
            clock=_utc_now,
            gateway=gateway,
            limits=ExtractionLimits() if gateway is not None else None,
        ),
        clock=_utc_now,
        holder=f"analysis-worker:{uuid.uuid4().hex}",
        limits=WorkerLimits(lease_seconds=settings.analysis_worker_lease_seconds),
        budget=_dispatch_budget(engine, settings),
        review=ReviewOptions(two_way_enabled=settings.analysis_review_two_way_enabled),
    )


def _dispatch_budget(engine: Engine, settings: Settings) -> DispatchBudget:
    """Build the one spend budget a queued dispatch reserves and settles through.

    The port is the aggregate SQLite one, built over the application's engine, so its hold is taken
    against the same database and the same ledger rows the routes read and no second engine, file
    or table exists. Its cap is the configured live-model budget, which is the scope the live
    guard counts against; its unknown-call charge is the per-call ceiling above, so admission and
    the guard price an unreported call the same way. The hold covers the run's whole call ceiling,
    because an attempt that dies after its dispatch marker may have made every call it was allowed.

    Args:
        engine: The application's engine, borrowed by the port and by its ledger read.
        settings: Validated settings; the cap is the configured `ROLEWARD_LIVE_BUDGET_USD`.

    Returns:
        The port and the worst-case micro-USD ceiling one dispatch holds. Building it opens no
        connection: the first `reserve` is the first statement.
    """
    return DispatchBudget(
        reservations=SqliteSpendReservations(
            engine,
            cap_micro_usd=settings.live_budget_micro_usd,
            per_call_ceiling_micro_usd=replace(
                _ANALYSIS_CALL_CEILING, model=settings.llm_model
            ).per_call_micro_usd,
        ),
        max_cost_micros=replace(
            _ANALYSIS_DISPATCH_CEILING, model=settings.llm_model
        ).estimate_micro_usd,
        ledger=sqlite_spend_ledger(engine),
    )


# --- The mounted operation surfaces (card X.10b) ---------------------------------------------
#
# `create_app` publishes one storage-backed surface on `app.state` beside each router the transport
# mounts, and each surface implements the protocol its service module declares. Every method takes
# the caller's `Scope` first and filters with it inside the read or commit it runs, so a record of
# another owner or journey is the identical `NotFoundFailure` an absent one raises. Building a
# surface opens no connection: the SQLite adapters borrow the application's pooled engine only when
# a method executes a statement, which is what keeps `create_app` side-effect free.
#
# A surface dispatches an operation through the engine runtime that owns it, beside the composition
# X.10a bound for the facade. The runtime is called with the store set, gateway, clock and
# identifier authority this module composed, so no route reaches a model, a provider or storage
# itself: it calls the surface, the surface calls the engine, and the engine commits through its
# port.

#: Prefix every surface mints its operation-run identifiers under (D-04).
RUN_ID_PREFIX: Final[str] = "run"

#: Fixed message an unapproved plan version is refused with; it names no stored content.
PLAN_NOT_APPROVED_MESSAGE: Final[str] = (
    "the named plan version is not approved, so it cannot serve a working read or render; the "
    "learner activates a version before the surface reads it."
)

#: Fixed message a plan version that more than one plan of the journey holds is reported with.
PLAN_VERSION_AMBIGUOUS_MESSAGE: Final[str] = (
    "more than one plan of this journey holds the requested version, so the read cannot say which "
    "lineage the caller meant; it names the ambiguity instead of choosing one."
)


def _utc_now() -> datetime:
    """Return the current timezone-aware instant every mounted surface stamps.

    Returns:
        One UTC instant. It is timezone-aware because every stored instant the engine writes is
        required to carry a timezone, and a naive value would be stored as local time on one host
        and as UTC on another.
    """
    return datetime.now(UTC)


def _mint_run_id() -> RunId:
    """Mint one ``run:<uuid7>`` identifier for an operation a surface dispatches itself.

    Returns:
        A fresh lowercase identifier. The facade mints its own per call; a surface that calls the
        runtime directly supplies the same shape, so a persisted provenance row records an
        identifier from one grammar rather than two.
    """
    return f"{RUN_ID_PREFIX}:{uuid.uuid7()}"


def _replay_admission_run_id(operation: str, scope: Scope, replay_key: str) -> RunId:
    """Derive the stable admission token one replayable operation is counted under.

    An operation addressed by an `Idempotency-Key` is one logical run: a client retry and a
    replayed response must not spend a second slot, while a request under a different key is a
    new operation. The token is derived from the scope, the operation and the key, so both
    requests name the same ledger entry. It is a uuid7-shaped admission token and not a persisted
    run identifier; the response still reports the run the operation itself minted.

    Args:
        operation: Registered operation name the admission is counted against.
        scope: Owner and journey whose counter the admission belongs to.
        replay_key: Caller-supplied `Idempotency-Key` value, already validated by the route.

    Returns:
        A deterministic ``run:<uuid7>`` token for this scope, operation and replay key.
    """
    material = "\x1f".join((operation, scope.owner_id, scope.journey_id or "", replay_key))
    digest = hashlib.sha256(material.encode("utf-8")).digest()
    raw = bytearray(digest[:16])
    # Stamp the UUIDv7 version and RFC 4122 variant bits so the token keeps the run-id grammar.
    raw[6] = (raw[6] & 0x0F) | 0x70
    raw[8] = (raw[8] & 0x3F) | 0x80
    return f"{RUN_ID_PREFIX}:{uuid.UUID(bytes=bytes(raw))}"


class _OperationBudgetStop(Exception):
    """Carry an exhausted operation ceiling out of a runtime that would swallow it.

    `prepare_source_pack` treats a `RolewardError` from its research adapter as a recoverable
    research outcome and records a non-ready pack. The admission refusal must not become a
    successful, limited pack, so the wrapper raises this marker instead; the surface catches it
    and re-raises the typed failure the error mapper renders as the 429.

    Attributes:
        failure: The `OwnerOperationBudgetFailure` the admission raised.
    """

    def __init__(self, failure: OwnerOperationBudgetFailure) -> None:
        """Store the refusal that must reach the caller unchanged.

        Args:
            failure: The typed family refusal the ledger raised.
        """
        super().__init__(str(failure))
        self.failure = failure


class _AdmittedResearch:
    """`PackResearch` wrapper that admits one research-run slot before any research starts.

    It runs only when the preparation actually needs research: a reused pack never calls its
    research adapter, so reuse spends no slot. The admission happens before the wrapped adapter
    is consulted, which is what makes an exhausted ceiling refuse the run before any search,
    fetch, capture or commit.

    Attributes:
        _research: The configured fixture or live adapter.
        _admit: Callback that admits one run and returns its identifier, raising the marker when
            the ceiling is exhausted.
    """

    def __init__(self, *, research: PackResearch, admit: Callable[[], RunId]) -> None:
        """Bind the adapter and the admission callback.

        Args:
            research: The adapter the selected search mode supplies.
            admit: Callback that admits the run before research starts.
        """
        self._research = research
        self._admit = admit

    def research(self, request: PackResearchRequest, /) -> PackResearchResult:
        """Admit one research run, then run the configured adapter.

        Args:
            request: The public-safe research request the runtime built.

        Returns:
            The adapter's result, unchanged.

        Raises:
            _OperationBudgetStop: If the owner and journey have spent the research ceiling; no
                adapter call and no write happened.
        """
        self._admit()
        return self._research.research(request)


def _stored_plan(records: RecordStore, scope: Scope, plan_id: PlanId, version: int) -> PlanVersion:
    """Read one exact plan version and require its payload to be a `PlanVersion`.

    Args:
        records: Scope-filtered record store the plan is read through.
        scope: Owner and journey the plan belongs to.
        plan_id: `plan:<uuid7>` identifier to read.
        version: Exact version to read.

    Returns:
        The stored plan version.

    Raises:
        NotFoundFailure: If the version is not visible in the scope.
        InvalidDocumentFailure: If the stored payload is not a plan version.
    """
    stored = records.read(scope, plan_id, version)
    if not isinstance(stored.payload, PlanVersion):
        raise InvalidDocumentFailure(
            "the stored plan payload is not a PlanVersion",
            record_id=plan_id,
            field="payload",
        )
    return stored.payload


def _plan_at_version(records: RecordStore, scope: Scope, version: int) -> PlanVersion:
    """Read the plan version the scope's journey holds at `version`, current or superseded.

    A version stays readable after a later version supersedes it: the record is immutable history,
    so an approval that superseded the draft the learner reviewed must not make that draft
    unreadable, and a retried approval still finds the version it is replaying.

    Args:
        records: Scope-filtered record store the plan lineages are listed and read through.
        scope: Owner and journey the plan belongs to.
        version: Exact plan version the caller named.

    Returns:
        The stored plan version at that version.

    Raises:
        NotFoundFailure: If no plan of the journey holds that version.
        ValidationFailure: `AMBIGUOUS_ENTITY` if more than one plan of the journey holds it. The
            read names the ambiguity rather than choosing a lineage the caller did not mean.
        InvalidDocumentFailure: If a stored payload is not a plan version.
    """
    candidates: list[PlanVersion] = []
    # A current version stands for one lineage; a version it superseded is reached by an exact read
    # of the same record identifier. Listing only current versions is what made a superseded draft
    # unreadable, so every lineage a current version represents is asked for the named version.
    for record in records.list(scope, RecordType.PLAN):
        if not isinstance(record.payload, PlanVersion):
            raise InvalidDocumentFailure(
                "the stored plan payload is not a PlanVersion",
                record_id=record.record_id,
                field="payload",
            )
        if record.version == version:
            candidates.append(record.payload)
            continue
        if record.version < version:
            # The lineage never reached this version, so it cannot hold it.
            continue
        try:
            superseded = records.read(scope, record.record_id, version)
        except NotFoundFailure:
            continue
        if not isinstance(superseded.payload, PlanVersion):
            raise InvalidDocumentFailure(
                "the stored plan payload is not a PlanVersion",
                record_id=superseded.record_id,
                field="payload",
            )
        candidates.append(superseded.payload)
    if not candidates:
        raise NotFoundFailure()
    if len(candidates) > 1:
        raise ValidationFailure(
            ErrorCode.AMBIGUOUS_ENTITY,
            PLAN_VERSION_AMBIGUOUS_MESSAGE,
            details={"field": "version"},
        )
    return candidates[0]


def _proposed_revision(base: PlanVersion, revised: PlanRevisionProposal) -> PlanVersion:
    """Build the plan version one revision proposes, from the base and the submitted content.

    Four facts a revision must not choose come from the base version rather than from the body: the
    plan identifier, the version written (always the base's successor), the frozen input pin and the
    `PROPOSED` approval state. The content itself — objectives, weeks, capacities and declared
    omissions — is the learner's, because that is the decision they are making. Building the value
    here rather than accepting one from the wire is what makes those four facts unreachable from a
    request body.

    Args:
        base: The exact approved version the learner is revising, already read in their scope.
        revised: The submitted content, already validated as a model by the route.

    Returns:
        The proposed plan version, which the engine re-validates as a schedule and as the base's
        single successor before anything is written.

    Raises:
        ValidationFailure: `INVALID_DOCUMENT` if the revision changes the number of study weeks. A
            revision compares two versions week by week, so changing the plan's length is a new plan
            rather than a revision of this one (PRD US-09).
    """
    if len(revised.weeks) != len(base.weeks):
        raise ValidationFailure(
            ErrorCode.INVALID_DOCUMENT,
            f"the base version has {len(base.weeks)} study weeks and the revision has "
            f"{len(revised.weeks)}; a revision compares the two week by week, so changing the "
            "length of the plan is a new plan rather than a revision of this one (PRD US-09).",
            details={"field": "weeks"},
        )
    return PlanVersion(
        id=base.id,
        version=base.version + 1,
        approval_state=PlanApprovalState.PROPOSED,
        input_versions=base.input_versions,
        objective_ids=revised.objective_ids,
        weeks=revised.weeks,
        week_capacity_minutes=revised.week_capacity_minutes,
        total_cap_minutes=revised.total_cap_minutes,
        uncovered_objectives=revised.uncovered_objectives,
    )


def _approved_plan(stores: I2I4Stores, scope: Scope, version: int | None) -> PlanVersion:
    """Read the requested approved plan version, or the journey's active one.

    Args:
        stores: The store set whose pointer, record store and plan rows are read.
        scope: Owner and journey-scoped authorisation.
        version: Exact approved version, or `None` for the journey's active pointer.

    Returns:
        The approved plan version.

    Raises:
        NotFoundFailure: If the journey holds no active plan, or the requested version is not
            visible in the scope.
        PermissionFailure: `POLICY_REJECTED` when the named version is still a draft.
        InvalidDocumentFailure: If the pointer or the stored plan cannot be decoded.
    """
    if version is None:
        pointer = stores.pointers.active_plan(scope)
        if pointer is None:
            raise NotFoundFailure()
        plan = _stored_plan(stores.records, scope, pointer[0], pointer[1])
    else:
        plan = _plan_at_version(stores.records, scope, version)
    if plan.approval_state is not PlanApprovalState.APPROVED:
        raise PermissionFailure(
            ErrorCode.POLICY_REJECTED,
            PLAN_NOT_APPROVED_MESSAGE,
            details={"record_id": plan.id, "field": "approval_state"},
        )
    return plan


def _stored_objective(
    records: RecordStore, scope: Scope, objective_id: ObjectiveId
) -> LearningObjective:
    """Read one objective record and require its payload to be a `LearningObjective`.

    Args:
        records: Scope-filtered record store the objective is read through.
        scope: Owner and journey the objective belongs to.
        objective_id: Objective to read.

    Returns:
        The stored objective, at the version it holds.

    Raises:
        NotFoundFailure: If the objective is not visible in the scope.
        InvalidDocumentFailure: If the stored payload is not an objective.
    """
    stored = records.read(scope, objective_id)
    if not isinstance(stored.payload, LearningObjective):
        raise InvalidDocumentFailure(
            "the stored objective payload is not a LearningObjective",
            record_id=objective_id,
            field="payload",
        )
    return stored.payload


def _stored_activity(records: RecordStore, scope: Scope, activity_id: ActivityId) -> Activity:
    """Read one activity record and require its payload to be an `Activity`.

    Args:
        records: Scope-filtered record store the activity is read through.
        scope: Owner and journey the activity belongs to.
        activity_id: Activity to read.

    Returns:
        The stored activity.

    Raises:
        NotFoundFailure: If the activity is not visible in the scope.
        InvalidDocumentFailure: If the stored payload is not an activity.
    """
    stored = records.read(scope, activity_id)
    if not isinstance(stored.payload, Activity):
        raise InvalidDocumentFailure(
            "the stored activity payload is not an Activity",
            record_id=activity_id,
            field="payload",
        )
    return stored.payload


def _stored_rubric(records: RecordStore, scope: Scope, activity_id: ActivityId) -> Rubric | None:
    """Read the frozen rubric of one activity, when one is stored.

    Args:
        records: Scope-filtered record store the rubric list is read through.
        scope: Owner and journey the rubric belongs to.
        activity_id: Activity whose rubric is wanted.

    Returns:
        The stored rubric, or `None` when no rubric is frozen for the activity yet.

    Raises:
        InvalidDocumentFailure: If a stored rubric payload is not a `Rubric`.
    """
    for record in records.list(scope, RecordType.RUBRIC):
        if not isinstance(record.payload, Rubric):
            raise InvalidDocumentFailure(
                "the stored rubric payload is not a Rubric",
                record_id=record.record_id,
                field="payload",
            )
        if record.payload.activity_id == activity_id:
            return record.payload
    return None


def _activity_in_plan(plan: PlanVersion, activity_id: ActivityId) -> Activity:
    """Find one scheduled activity of a plan version.

    Args:
        plan: The plan version to search.
        activity_id: Activity the caller named.

    Returns:
        The scheduled activity.

    Raises:
        NotFoundFailure: If the plan schedules no activity with that identifier. A foreign activity
            and an unscheduled one answer identically.
    """
    for week in plan.weeks:
        for activity in week.activities:
            if activity.id == activity_id:
                return activity
    raise NotFoundFailure()


def _evidence_records(records: RecordStore, scope: Scope) -> tuple[Evidence, ...]:
    """List the journey's current evidence records for an export.

    Args:
        records: Scope-filtered record store the evidence records are listed through.
        scope: Owner and journey-scoped authorisation.

    Returns:
        The current evidence payloads, in identifier order.

    Raises:
        InvalidDocumentFailure: If a stored evidence payload does not decode as its contract.
    """
    found: list[Evidence] = []
    for record in records.list(scope, RecordType.EVIDENCE):
        if not isinstance(record.payload, Evidence):
            raise InvalidDocumentFailure(
                "the stored evidence payload is not an Evidence record",
                record_id=record.record_id,
                field="payload",
            )
        found.append(record.payload)
    return tuple(found)


def _attempt_records(records: RecordStore, scope: Scope) -> tuple[Attempt, ...]:
    """List the journey's current attempts for an export.

    Args:
        records: Scope-filtered record store the attempts are listed through.
        scope: Owner and journey-scoped authorisation.

    Returns:
        The current attempt payloads, in identifier order.

    Raises:
        InvalidDocumentFailure: If a stored attempt payload does not decode as its contract.
    """
    found: list[Attempt] = []
    for record in records.list(scope, RecordType.ATTEMPT):
        if not isinstance(record.payload, Attempt):
            raise InvalidDocumentFailure(
                "the stored attempt payload is not an Attempt record",
                record_id=record.record_id,
                field="payload",
            )
        found.append(record.payload)
    return tuple(found)


def _review_decision(snapshot: SourceSnapshot) -> SourceEvaluationDecision:
    """Derive the reviewed decision an export manifest states for one snapshot.

    Args:
        snapshot: The captured snapshot the entry describes.

    Returns:
        `REJECTED` for unreadable content, `LIMITED` for metadata-only reuse and `ACCEPTED` for a
        readable, reusable snapshot. No source evaluation is stored by the preparation path, so the
        manifest states the decision the snapshot's own access and reuse state supports rather
        than inventing a review.
    """
    if snapshot.access_state is SourceAccessState.UNAVAILABLE:
        return SourceEvaluationDecision.REJECTED
    if snapshot.reuse_policy is not SourceReusePolicy.PERMITTED:
        return SourceEvaluationDecision.LIMITED
    return SourceEvaluationDecision.ACCEPTED


def _source_manifest(stores: I2I4Stores, scope: Scope) -> tuple[SourceManifestEntry, ...]:
    """Derive the metadata-only source manifest one export publishes.

    Args:
        stores: The store set whose packs and captured sources are read.
        scope: Owner and journey-scoped authorisation.

    Returns:
        One entry per captured source, naming every pack that selected it. A source no pack
        selected keeps empty `objective_ids`, which the export omits with a warning rather than
        printing a private snapshot's subject.

    Raises:
        InvalidDocumentFailure: If a stored source record does not decode.
    """
    packs = stores.notebook.packs(scope)
    entries: list[SourceManifestEntry] = []
    for record in stores.lessons.source_records(scope):
        snapshot = record.snapshot
        selecting = tuple(pack for pack in packs if snapshot.id in pack.selected_snapshot_ids)
        entries.append(
            SourceManifestEntry(
                snapshot_id=snapshot.id,
                version=snapshot.version,
                title=snapshot.title,
                publisher=snapshot.publisher,
                locator=snapshot.locator,
                fetched_at=snapshot.fetched_at,
                access_state=snapshot.access_state,
                reuse_policy=snapshot.reuse_policy,
                review=_review_decision(snapshot),
                pack_ids=tuple(pack.id for pack in selecting),
                objective_ids=tuple(pack.objective_id for pack in selecting),
                unresolved_facets=tuple(
                    facet for pack in selecting for facet in pack.unresolved_facets
                ),
            )
        )
    return tuple(entries)


class _PlanSurface:
    """`PlanSurface` over the plan committers, the document store and the run repository.

    The surface owns one reviewed-catalogue read: a generation validates a proposal against the
    stored vocabulary, so the catalogue is read once per process and reused, and a store that
    records a different version than the committed seed is refused rather than validated against
    another process's vocabulary.

    Attributes:
        _stores: The store set the plan reads and commits go through.
        _gateway: Model gateway a generation calls outside every transaction.
        _runner: Durable runner the generation claims its attempt through.
        _clock: Injected instant source every write and receipt stamps.
        _revisions: `PlanRevisionStore` over the same engine, the surface's only port binding.
        _catalogue: Reviewed catalogue the first generation read, cached for later generations.
    """

    def __init__(
        self,
        *,
        stores: I2I4Stores,
        gateway: ModelGateway,
        runner: OperationRunner,
        clock: Callable[[], datetime],
    ) -> None:
        """Bind the plan surface to one store set, gateway, runner and clock.

        Args:
            stores: The SQLite adapters built over the application's engine.
            gateway: Model gateway the planner calls.
            runner: Durable runner the generation leases and fences its attempt through.
            clock: Injected instant source, which also stamps a revision's receipt.
        """
        self._stores = stores
        self._gateway = gateway
        self._runner = runner
        self._clock = clock
        self._revisions = SqlitePlanRevisionStore(stores.engine, clock=clock)
        self._catalogue: ReviewedCatalogue | None = None

    def start_generation(self, scope: Scope, *, replay_key: str) -> PlanDraft:
        """Generate and commit one draft plan version for the scope's journey.

        Args:
            scope: Owner and journey the generation runs in; the journey must be set.
            replay_key: `Idempotency-Key` value that makes the start replayable.

        Returns:
            The committed draft, read back from the exact versions its receipt names.

        Raises:
            NotFoundFailure: If the journey or a reviewed input is not visible in the scope.
            PermissionFailure: `POLICY_REJECTED` when the scope names no journey, which is a
                composition defect at the call site rather than a learner outcome.
            RolewardError: Whatever the generation runtime raises, unchanged.
        """
        _require_journey_scope(scope)
        run_id = _mint_run_id()
        # A stored receipt needs no run row: the generator returns it before it claims anything.
        if self._stores.plans.stored_draft(scope, GENERATE_PLAN, replay_key) is None:
            self._stores.pins.pin_run(
                scope,
                run_id=run_id,
                operation=GENERATE_PLAN,
                idempotency_key=replay_key,
                started_at=self._clock(),
            )
        generator = PlanGenerator(
            store=self._stores.records,
            committer=self._stores.plans,
            gateway=self._gateway,
            lessons=self._stores.lessons,
            runner=self._runner,
            clock=self._clock,
            new_run_id=_mint_run_id,
            record_ids=mint_generated_id,
        )
        draft = generator.generate_plan(
            GeneratePlanRequest(
                scope=scope,
                replay_key=replay_key,
                run_id=run_id,
                holder=DEFAULT_OPERATION_HOLDER,
                catalogue=self._reviewed_catalogue(),
            )
        )
        # The draft's own version gets a filed document too, so the review page and the export read
        # the same bytes. A replay returns the identical stored document from the port.
        persist_plan_document(
            self._stores.documents,
            scope,
            draft.plan,
            objectives=draft.objectives,
        )
        return draft

    def plan_versions(self, scope: Scope) -> tuple[PlanVersion, ...]:
        """List the current plan versions the scope's journey holds.

        Args:
            scope: Owner and journey to list inside.

        Returns:
            The current plan versions, ordered by plan identifier so two reads of one state answer
            the same tuple.

        Raises:
            NotFoundFailure: If the scope names a journey this owner does not have.
            InvalidDocumentFailure: If a stored payload is not a plan version.
        """
        plans: list[PlanVersion] = []
        for record in self._stores.records.list(scope, RecordType.PLAN):
            if not isinstance(record.payload, PlanVersion):
                raise InvalidDocumentFailure(
                    "the stored plan payload is not a PlanVersion",
                    record_id=record.record_id,
                    field="payload",
                )
            plans.append(record.payload)
        return tuple(sorted(plans, key=lambda plan: plan.id))

    def read_plan(self, scope: Scope, version: int) -> StoredPlanVersion:
        """Read one exact plan version and the document filed for it.

        Args:
            scope: Owner and journey the plan belongs to; a foreign plan is not found.
            version: Exact version to read.

        Returns:
            The stored plan version with the document filed under that version, or `None`.

        Raises:
            NotFoundFailure: If the version is not visible in the scope, identical to an absent
                one.
            InvalidDocumentFailure: If more than one plan carries that version, or a stored plan or
                document no longer decodes.
        """
        plan = _plan_at_version(self._stores.records, scope, version)
        document = self._stores.documents.stored_document(scope, plan.id, plan.version)
        return StoredPlanVersion(plan=plan, document=document)

    def read_activities(self, scope: Scope, version: int) -> StoredPlanActivities:
        """Read one exact plan version's scheduled activities with their rubric references.

        Args:
            scope: Owner and journey the plan and its rubrics belong to; a foreign plan is not
                found.
            version: Exact plan version to read.

        Returns:
            The stored plan version with one entry per scheduled activity in plan order, each
            carrying the current rubric frozen for it or `None` when none exists.

        Raises:
            NotFoundFailure: If the version is not visible in the scope, identical to an absent
                one.
            InvalidDocumentFailure: If a stored plan or rubric payload does not decode, or one
                activity is judged by two current rubrics.
            ValidationFailure: `AMBIGUOUS_ENTITY` if more than one plan holds that version.
        """
        plan = _plan_at_version(self._stores.records, scope, version)
        # Plan §7.1 keys one rubric per activity, so the current rubric rows are indexed once by the
        # activity they judge. A second rubric for one activity is ambiguous, not a choice to make.
        rubrics: dict[ActivityId, Rubric] = {}
        for record in self._stores.records.list(scope, RecordType.RUBRIC):
            rubric = record.payload
            if not isinstance(rubric, Rubric):
                raise InvalidDocumentFailure(
                    "the stored rubric payload is not a Rubric",
                    record_id=record.record_id,
                    field="payload",
                )
            if rubric.activity_id in rubrics:
                raise InvalidDocumentFailure(
                    f"activity {rubric.activity_id} is judged by two current rubrics; plan §7.1 "
                    "keys one rubric per activity, so the version a client would name is "
                    "ambiguous.",
                    record_id=rubric.activity_id,
                    field="rubric",
                )
            rubrics[rubric.activity_id] = rubric
        # The plan's own order is the answer: weeks as the plan orders them, activities as each
        # week schedules them. A reading activity keeps the `None` the join found, never an
        # invented rubric, because the lesson route refuses an unassessable activity by design.
        activities = tuple(
            ScheduledPlanActivity(
                week=week.week, activity=activity, rubric=rubrics.get(activity.id)
            )
            for week in plan.weeks
            for activity in week.activities
        )
        return StoredPlanActivities(plan=plan, activities=activities)

    def approve(
        self,
        scope: Scope,
        *,
        version: int,
        acknowledge_uncovered: bool,
        replay_key: str,
    ) -> PlanApproval:
        """Activate one reviewed draft version, idempotently and under its expected versions.

        Args:
            scope: Owner and journey the plan and the journey pointer belong to.
            version: Exact draft version the learner reviewed.
            acknowledge_uncovered: Whether the learner accepted the plan's omissions.
            replay_key: `Idempotency-Key` value that makes the decision replayable.

        Returns:
            The approved version with its receipt.

        Raises:
            ConflictFailure: `STALE_VERSION` or `IDEMPOTENCY_CONFLICT`; nothing is written.
            PermissionFailure: `POLICY_REJECTED` when the named version is not a draft or an
                uncovered essential objective was not acknowledged.
            NotFoundFailure: If the plan, its objectives or the journey are not visible.
        """
        plan = _plan_at_version(self._stores.records, scope, version)
        started_at = self._clock()
        approval = approve_plan(
            scope,
            PlanApprovalRequest(
                plan_id=plan.id,
                plan_version=version,
                acknowledge_uncovered=acknowledge_uncovered,
            ),
            approvals=self._stores.approvals,
            idempotency_key=replay_key,
            run_id=_mint_run_id(),
            started_at=started_at,
            finished_at=self._clock(),
        )
        # The approved version gets its own filed document: an export or a read of the working plan
        # names that version, so the projection is rendered from the plan the learner activated.
        persist_plan_document(
            self._stores.documents,
            scope,
            approval.plan,
            objectives=tuple(
                _stored_objective(self._stores.records, scope, objective_id)
                for objective_id in approval.plan.objective_ids
            ),
        )
        return approval

    def propose_revision(
        self,
        scope: Scope,
        *,
        version: int,
        revised: PlanRevisionProposal,
        reason: str,
        replay_key: str,
    ) -> StoredPlanRevision:
        """Propose one revision of an approved plan version, without activating it.

        The base version is resolved through `_plan_at_version`, the same scoped read an approval
        uses, so a foreign version and a version that never existed are the one `NOT_FOUND`. The
        proposed version is built from that base — its identifier, its successor version, the
        `PROPOSED` state and its frozen input pin — and from the body's content only, which is what
        stops a learner from revising a plan they did not read or claiming an approval they never
        gave. The objectives the content declares are read at their current version, because the
        question the scheduler asks is whether an objective is essential now.

        Args:
            scope: Owner and journey the plan and the revision belong to.
            version: Exact approved version the learner is revising.
            revised: The proposed content.
            reason: The learner's stated reason for the revision.
            replay_key: `Idempotency-Key` value that makes the proposal replayable.

        Returns:
            The proposed version read back from the record its receipt names, with the receipt, the
            recorded diff and the version the journey still works through.

        Raises:
            ConflictFailure: `STALE_VERSION` with both versions when the base moved on, and
                `IDEMPOTENCY_CONFLICT` when the key already recorded another revision; nothing is
                written either way.
            PermissionFailure: `POLICY_REJECTED` when the base is not approved or the revised
                content is not schedulable against the objectives it declares.
            ValidationFailure: `INVALID_DOCUMENT` when the two versions are not one revision of one
                plan, the revision changes nothing, it drops an objective without a reason, or the
                content declares an objective this scope does not hold.
            NotFoundFailure: If the plan or the journey is not visible in the scope.
            RolewardError: `AMBIGUOUS_ENTITY` if more than one body of plan records in the journey
                holds that version; a revision never picks one of them.
        """
        _require_journey_scope(scope)
        base = _plan_at_version(self._stores.records, scope, version)
        proposed = _proposed_revision(base, revised)
        # The objective records decide which objectives are essential, so they are read here, in the
        # caller's scope, and the scheduler is given the set the content declares rather than one
        # this surface would have to invent.
        objectives = self._stores.approvals.stored_objectives(scope, proposed.objective_ids)
        missing = sorted(set(proposed.objective_ids) - set(objectives))
        if missing:
            raise InvalidDocumentFailure(
                f"the revision declares objective {missing[0]}, which this scope does not hold; a "
                "revision cannot be validated against an objective storage cannot read.",
                record_id=missing[0],
                field="objective_ids",
            )
        try:
            revision = propose_revision(
                scope,
                PlanRevisionRequest(
                    replay_key=replay_key,
                    plan_id=base.id,
                    base_version=version,
                    revised=proposed,
                    reason=reason,
                ),
                revisions=self._revisions,
                essential_objective_ids=tuple(
                    identifier
                    for identifier, objective in objectives.items()
                    if objective.essential
                ),
            )
        except ContractValidationError as error:
            # A schedule or diff violation the contract validators raise is the typed
            # `INVALID_DOCUMENT` refusal a client acts on, not an unhandled 500.
            raise ValidationFailure(error.code, str(error)) from error
        # The journey pointer is read after the commit, so a revision that had moved it could not
        # hide behind a value read before. A revision never writes it (US-10).
        active = self._stores.pointers.active_plan(scope)
        return StoredPlanRevision(
            revision=revision,
            active_plan_version=None if active is None else active[1],
        )

    def run_status(self, scope: Scope, run_id: RunId) -> RunSnapshot:
        """Read one plan run's persisted lifecycle state inside the caller's scope.

        Args:
            scope: Owner and journey the run belongs to; another actor's run is not found.
            run_id: Run to read.

        Returns:
            The stored run with its checkpoint history.

        Raises:
            NotFoundFailure: If the run is not visible in this owner and journey.
            InvalidDocumentFailure: If a stored run row cannot be decoded.
        """
        return self._stores.runs.snapshot(scope, run_id)

    def _reviewed_catalogue(self) -> ReviewedCatalogue:
        """Read the stored reviewed catalogue as the value a generation validates against.

        Returns:
            The catalogue with its stored version and the committed seed's entries.

        Raises:
            InvalidDocumentFailure: If no reviewed catalogue is stored, or the stored version is
                not the committed seed's. A generation must not validate a proposal against a
                vocabulary another process reviewed.
        """
        if self._catalogue is not None:
            return self._catalogue
        version = SqliteKnowledgeCatalog(self._stores.engine).current_version()
        if version is None:
            raise InvalidDocumentFailure(
                "this database holds no reviewed catalogue version, so a plan cannot be validated "
                "against a vocabulary nobody reviewed.",
                field="catalog_version",
            )
        seed = load_committed_seed()
        if seed.version != version:
            raise InvalidDocumentFailure(
                "the stored reviewed catalogue version is not the committed seed's, so a proposal "
                "would be validated against a different vocabulary than the one this build ships.",
                field="catalog_version",
            )
        self._catalogue = ReviewedCatalogue(
            version=version,
            entries=tuple(
                CatalogueEntry(
                    id=entry.id,
                    label=entry.label,
                    definition=entry.definition,
                    status=seed.review_status,
                )
                for entry in seed.entries
            ),
        )
        return self._catalogue


class _ReadinessSurface:
    """`ReadinessSurface` over the readiness projection cache."""

    def __init__(self, *, stores: I2I4Stores, clock: Callable[[], datetime]) -> None:
        """Bind the two derived reads to the store set and the injected clock.

        Args:
            stores: The store set whose readiness cache both folds write through.
            clock: Injected instant source the cache rows are stamped with.
        """
        self._stores = stores
        self._clock = clock

    def next_action(self, scope: Scope, plan_version: int | None) -> NextActionReport:
        """Fold and cache the one activity the learner should work on next.

        Args:
            scope: Owner and journey the recommendation belongs to.
            plan_version: Exact approved plan version, or `None` for the active one.

        Returns:
            The recommendation report the engine folded.

        Raises:
            RolewardError: Whatever the readiness runtime raises, unchanged.
        """
        _require_journey_scope(scope)
        return get_next_action(
            scope,
            GetNextActionPayload(plan_version=plan_version),
            store=self._stores.readiness,
            clock=self._clock,
        )

    def readiness(self, scope: Scope, plan_version: int | None) -> ReadinessReport:
        """Fold and cache one deterministic readiness report for an approved plan version.

        Args:
            scope: Owner and journey the report belongs to.
            plan_version: Exact approved plan version, or `None` for the active one.

        Returns:
            The readiness report the engine folded; `narration` is always `None` because this read
            calls no model.

        Raises:
            RolewardError: Whatever the readiness runtime raises, unchanged.
        """
        _require_journey_scope(scope)
        return get_readiness(
            scope,
            GetReadinessPayload(plan_version=plan_version),
            store=self._stores.readiness,
            clock=self._clock,
        )


class _ExportSurface:
    """`ExportSurface` over the plan documents, the export renderer and the filing store.

    Attributes:
        _stores: The store set whose records, documents, notebook and export filing are read.
        _clock: Injected instant source the render and its filing stamp.
        _operations: Per-owner export ceiling the render is admitted against before it runs.
    """

    def __init__(
        self,
        *,
        stores: I2I4Stores,
        clock: Callable[[], datetime],
        operations: OwnerOperationLedger,
    ) -> None:
        """Bind the export render and the stored-note read to the store set and clock.

        Args:
            stores: The store set whose records, documents, notebook and export filing are read.
            clock: Injected instant source the render and its filing stamp.
            operations: Per-owner operation ledger whose export family admits each render.
        """
        self._stores = stores
        self._clock = clock
        self._operations = operations

    def render(
        self,
        scope: Scope,
        *,
        plan_version: int | None,
        replay_key: str,
    ) -> ExportRenderResult:
        """Render one approved plan version's note and file it under its version.

        The render is deterministic for a plan version, so a second call produces the same
        Markdown and the same content hash. A note already filed with that hash is reported as a
        replay and is not written again; the store's own commit is idempotent per plan version, so
        no second note can exist either.

        Args:
            scope: Owner and journey the export belongs to.
            plan_version: Exact approved plan version, or `None` for the active one.
            replay_key: `Idempotency-Key` value the transport required; the filing is keyed by the
                plan version, so the key is carried but never widens a write.

        Returns:
            The rendered export, the run that produced it and whether a note already held it.

        Raises:
            NotFoundFailure: If the plan version, its document or a record the document needs is
                not visible in the scope.
            PermissionFailure: `POLICY_REJECTED` when the named version is not approved.
            OwnerOperationBudgetFailure: `BUDGET_EXCEEDED` when the owner and journey have spent
                the export ceiling; nothing was rendered or filed.
            RolewardError: Whatever the export runtime raises, unchanged.
        """
        _require_journey_scope(scope)
        plan = _approved_plan(self._stores, scope, plan_version)
        document = self._stores.documents.stored_document(scope, plan.id, plan.version)
        if document is None:
            raise NotFoundFailure()
        # The admission is keyed on the replay key, so a retried render keeps its one slot. It
        # happens before the render and its filing, so an exhausted ceiling stops the request
        # before any artefact is produced.
        admission = self._operations.admit(
            scope,
            operation=EXPORT_JOURNEY,
            run_id=_replay_admission_run_id(EXPORT_JOURNEY, scope, replay_key),
            now=self._clock(),
        )
        try:
            export = export_journey(
                document,
                plan,
                clock=self._clock,
                source_manifest=_source_manifest(self._stores, scope),
                evidence=_evidence_records(self._stores.records, scope),
                attempts=_attempt_records(self._stores.records, scope),
            )
            filed = self._stores.exports.stored_export(scope, plan.id, plan.version)
            replayed = filed is not None and filed.content_hash == export.content_hash
            if filed is None:
                self._stores.exports.store_export(scope, export, stored_at=self._clock())
        except Exception:
            # Nothing was committed under this acknowledgement, so give back the slot instead of
            # charging the owner for an export that never reached the client.
            self._operations.release(scope, admission)
            raise
        return ExportRenderResult(run_id=_mint_run_id(), export=export, replayed=replayed)

    def stored(self, scope: Scope, plan_version: int | None) -> StoredExport:
        """Read the note filed for one approved plan version, or the active version.

        Args:
            scope: Owner and journey the export belongs to.
            plan_version: Exact approved plan version, or `None` for the active one.

        Returns:
            The stored note with the version and content hash that name the download.

        Raises:
            NotFoundFailure: If no note is filed for that version, or the journey or version is
                not visible in the scope. A missing export is never an empty file.
            PermissionFailure: `POLICY_REJECTED` when the named version is not approved.
            InvalidDocumentFailure: If the stored note no longer decodes or its hash disagrees with
                the Markdown it carries.
        """
        _require_journey_scope(scope)
        plan = _approved_plan(self._stores, scope, plan_version)
        note = self._stores.exports.stored_export(scope, plan.id, plan.version)
        if note is None:
            raise NotFoundFailure()
        return StoredExport(
            plan_id=plan.id,
            plan_version=plan.version,
            markdown=note.markdown,
            content_hash=note.content_hash,
        )


class _DeletionSurface:
    """`DeletionSurface` over the transactional journey and account deletion stores."""

    def __init__(self, *, stores: I2I4Stores, clock: Callable[[], datetime]) -> None:
        """Bind the two deletions to the store set and the injected clock.

        Args:
            stores: The store set whose journey and account deletion adapters are called.
            clock: Injected instant source the receipts are stamped with.
        """
        self._stores = stores
        self._clock = clock

    def delete_journey(self, scope: Scope, *, expected_version: int) -> DeletionResult:
        """Delete one journey and its derived rows, then return the receipt it wrote.

        Args:
            scope: Owner and journey authorisation; the journey must be the scope's own.
            expected_version: Version the learner last saw, compared under the write lock.

        Returns:
            The verified receipt with its run identifier.

        Raises:
            NotFoundFailure: If the scope names a journey this owner does not have.
            ConflictFailure: `STALE_VERSION` if the stored version is not the expected one.
            ValidationFailure: If storage refused a row and rolled the transaction back.
        """
        receipt = delete_journey(
            scope,
            expected_version,
            store=self._stores.deletions,
            deleted_at=self._clock(),
        )
        return DeletionResult(run_id=_mint_run_id(), receipt=receipt)

    def delete_account(self, scope: Scope, *, expected_version: int) -> DeletionResult:
        """Delete one account's journeys and retained data, then return the receipt it wrote.

        Args:
            scope: Owner authorisation; it must name no journey.
            expected_version: Account generation the caller last saw.

        Returns:
            The verified receipt with its run identifier.

        Raises:
            NotFoundFailure: If the scope names an account this application does not hold.
            ConflictFailure: `STALE_VERSION` if the stored account generation moved on.
            ValidationFailure: If storage refused a row and rolled the transaction back.
        """
        receipt = delete_account(
            scope,
            expected_version,
            store=self._stores.accounts,
            deleted_at=self._clock(),
        )
        return DeletionResult(run_id=_mint_run_id(), receipt=receipt)


def _require_journey_scope(scope: Scope) -> None:
    """Refuse a journey-bound surface call whose scope names no journey.

    Args:
        scope: Authorisation value the request proved.

    Raises:
        PermissionFailure: `ACCESS_DENIED` when the scope names no journey. That is an
            application defect at the call site, typed so the central mapper answers it rather
            than an unhandled 500.
    """
    if scope.journey_id is None:
        raise PermissionFailure(
            ErrorCode.ACCESS_DENIED,
            "this operation belongs to one journey and the authorisation scope names none, so the "
            "request is refused rather than answered against another journey.",
        )


class _NotebookSurface:
    """`NotebookSurface` over the notebook library, the passage index and the research seam.

    The search mode is a configuration fact, not a request value: `fixture` reaches only the
    committed fixture adapter and `live` only the configured live adapter, and a mode or adapter
    that is not available is refused as `POLICY_REJECTED` rather than silently substituted.

    Attributes:
        _stores: The store set whose notebook library, passage index and lessons are read.
        _clock: Injected instant source every commit stamps.
        _limits: Secret-free limits the research budget is narrowed by.
        _operations: Per-owner research ceiling an actual research run is admitted against.
        _search_api_key: Optional live search credential, never read unless a live adapter is built.
        _fixture_research: The committed fixture research adapter the composition supplied, or
            `None` when it supplied none; a fixture preparation then refuses `POLICY_REJECTED`
            rather than inventing a source.
        _live_research: Live research adapter, built lazily on the first live preparation.
    """

    def __init__(
        self,
        *,
        stores: I2I4Stores,
        clock: Callable[[], datetime],
        limits: RuntimeLimits,
        operations: OwnerOperationLedger,
        search_api_key: SecretStr | None = None,
        fixture_research: PackResearch | None = None,
    ) -> None:
        """Bind the notebook operations to the store set, the limits and the search seam.

        Args:
            stores: The SQLite adapters built over the application's engine.
            clock: Injected instant source.
            limits: Secret-free runtime limits; the research budget cannot exceed them.
            operations: Per-owner operation ledger whose research family admits a run before it
                starts.
            search_api_key: Live search credential held as `SecretStr`, or `None` when the
                configured family needs none.
            fixture_research: The committed fixture research adapter `fixture` search mode
                researches through, or `None` when the composition supplied none. The default
                keeps the refusal: a fixture preparation without one is `POLICY_REJECTED` rather
                than a source invented from nothing.
        """
        self._stores = stores
        self._clock = clock
        self._limits = limits
        self._operations = operations
        self._search_api_key: SecretStr | None = search_api_key
        self._fixture_research: PackResearch | None = fixture_research
        self._live_research: LivePackResearch | None = None

    def prepare_pack(
        self, scope: Scope, activity_id: ActivityId, request: PackPrepareBody
    ) -> PackPreparationResult:
        """Prepare or reuse one immutable source-pack version for the scope's journey.

        Args:
            scope: Owner and journey the pack belongs to.
            activity_id: Activity the path names and the pack serves.
            request: The approved plan version, objective, public domain hints and the learner's
                explicit research-again request.

        Returns:
            The committed or reused pack with its sources and research run.

        Raises:
            NotFoundFailure: If the plan version, activity or objective is not visible in the
                scope.
            PermissionFailure: `POLICY_REJECTED` when the selected search mode has no adapter.
            ValidationFailure: `INVALID_DOCUMENT` when the named objective is not the activity's.
            ConflictFailure: If the current pack changed between the read and the commit.
            InvalidDocumentFailure: If a stored source, pack or selection no longer decodes.
            OwnerOperationBudgetFailure: `BUDGET_EXCEEDED` when the owner and journey have spent
                the research ceiling and this request needs a research run. A reused pack is not
                a research run and spends no slot.
        """
        _require_journey_scope(scope)
        plan = _approved_plan(self._stores, scope, request.plan_version)
        activity = _activity_in_plan(plan, activity_id)
        objective = _stored_objective(self._stores.records, scope, request.objective_id)
        if objective.id not in activity.objective_ids:
            raise ValidationFailure(
                ErrorCode.INVALID_DOCUMENT,
                "the objective the request names is not the one the activity teaches, so the pack "
                "could not say which objective it serves.",
                details={"field": "objective_id"},
            )
        rubric = _stored_rubric(self._stores.records, scope, activity.id)
        mode = resolve_pack_search_mode(self._limits.search_mode.value)
        research = self._fixture_adapter() if mode is PackSearchMode.FIXTURE else None
        live = self._live_adapter() if mode is PackSearchMode.LIVE else None
        admitted_run_id: RunId | None = None

        def admit_research_run() -> RunId:
            """Admit one research run and return the identifier its record must carry.

            Returns:
                The run identifier this research run is counted under.

            Raises:
                _OperationBudgetStop: If the research ceiling is exhausted. The marker keeps
                    `prepare_source_pack` from turning the typed refusal into a limited pack.
            """
            nonlocal admitted_run_id
            if admitted_run_id is not None:
                return admitted_run_id
            candidate = _mint_run_id()
            try:
                self._operations.admit(
                    scope,
                    operation=PREPARE_SOURCE_PACK,
                    run_id=candidate,
                    now=self._clock(),
                )
            except OwnerOperationBudgetFailure as failure:
                raise _OperationBudgetStop(failure) from failure
            admitted_run_id = candidate
            return candidate

        admitted = (
            _AdmittedResearch(research=research, admit=admit_research_run)
            if research is not None
            else None
        )
        admitted_live = (
            _AdmittedResearch(research=live, admit=admit_research_run) if live is not None else None
        )
        try:
            preparation = prepare_source_pack(
                scope,
                PackPreparationRequest(
                    plan_id=plan.id,
                    plan_version=plan.version,
                    activity_id=activity.id,
                    objective=objective,
                    rubric=rubric,
                    domain_hints=request.domain_hints,
                    budget=self._research_budget(),
                    research_again=request.research_again,
                ),
                library=self._stores.notebook,
                index=self._stores.passages,
                research=admitted,
                clock=self._clock,
                new_pack_id=lambda: f"pack:{uuid.uuid7()}",
                new_run_id=admit_research_run,
                search_mode=mode,
                live_research=admitted_live,
            )
        except _OperationBudgetStop as stop:
            raise stop.failure from None
        return PackPreparationResult(
            pack=preparation.pack,
            activity_id=activity.id,
            sources=tuple(
                PackSourceView(
                    snapshot=source.snapshot,
                    evaluation=source.evaluation,
                    stored=source.stored,
                    excerpt_available=source.excerpt_available,
                    coverage_passage_ids=source.coverage_passage_ids,
                    card=source.card,
                )
                for source in preparation.sources
            ),
            reused=preparation.reused,
            researched=preparation.researched,
            research_run=preparation.research_run,
            search_mode=preparation.search_mode,
            library_source_count=preparation.library_source_count,
        )

    def read_notebook(self, scope: Scope) -> NotebookDocument:
        """Read the journey's one notebook, with the sources it selects and excludes.

        Args:
            scope: Owner and journey to read inside.

        Returns:
            The stored notebook, its version and one metadata-only view per listed source. A
            journey with no notebook yet answers with an empty first revision pinned to its active
            approved plan.

        Raises:
            NotFoundFailure: If the journey, or the active plan a first revision needs, is not
                visible in the caller's scope.
            InvalidDocumentFailure: If a stored notebook or source row no longer decodes, or a
                listed snapshot is not captured.
        """
        _require_journey_scope(scope)
        journey_id = scope.journey_id
        if journey_id is None:  # pragma: no cover - `_require_journey_scope` already proved it
            raise NotFoundFailure()
        stored = self._stores.notebook.current_notebook(scope)
        if stored is None:
            plan = _approved_plan(self._stores, scope, None)
            empty = LearningNotebook(
                journey_id=journey_id,
                plan_id=plan.id,
                plan_version=plan.version,
            )
            return NotebookDocument(notebook=empty, version=1, sources=())
        snapshots = {
            record.snapshot.id: record.snapshot
            for record in self._stores.lessons.source_records(scope)
        }
        views: list[NotebookSourceView] = []
        for snapshot_id, selected in (
            *((identifier, True) for identifier in stored.notebook.selected_snapshot_ids),
            *((identifier, False) for identifier in stored.notebook.excluded_snapshot_ids),
        ):
            snapshot = snapshots.get(snapshot_id)
            if snapshot is None:
                raise InvalidDocumentFailure(
                    "the stored notebook lists a snapshot no captured source holds, so the "
                    "selection cannot be shown against the source it named.",
                    record_id=snapshot_id,
                    field="selected_snapshot_ids",
                )
            views.append(
                NotebookSourceView(
                    snapshot=snapshot,
                    selected=selected,
                    excluded=not selected,
                    available=_snapshot_is_readable(snapshot),
                )
            )
        return NotebookDocument(
            notebook=stored.notebook, version=stored.version, sources=tuple(views)
        )

    def select_sources(
        self, scope: Scope, request: NotebookSelectionBody
    ) -> NotebookSelectionResult:
        """Commit one new version of the journey's notebook selection.

        Args:
            scope: Owner and journey the notebook belongs to.
            request: The plan pin, the approved selection and exclusions, and the version replaced.

        Returns:
            The committed revision and the stored selection it produced.

        Raises:
            NotFoundFailure: If the journey, the plan version or a named snapshot is not visible.
            ConflictFailure: `STALE_VERSION` when the expected version no longer matches.
            ValidationFailure: `INVALID_DOCUMENT` when a source cannot be selected or excluded.
            InvalidDocumentFailure: If a stored notebook or source row no longer decodes.
        """
        _require_journey_scope(scope)
        revision = select_notebook_sources(
            scope,
            NotebookSelectionRequest(
                plan_id=request.plan_id,
                plan_version=request.plan_version,
                reason=request.reason,
                expected_notebook_version=request.expected_notebook_version,
                selected_snapshot_ids=request.selected_snapshot_ids,
                excluded_snapshot_ids=request.excluded_snapshot_ids,
            ),
            library=self._stores.notebook,
            clock=self._clock,
        )
        stored = self._stores.notebook.current_notebook(scope)
        if stored is None:  # pragma: no cover - a committed revision always stores one
            raise InvalidDocumentFailure(
                "the committed notebook revision is not readable back from storage",
                record_id=revision.journey_id,
                field="notebook",
            )
        return NotebookSelectionResult(
            revision=revision,
            notebook=stored.notebook,
            version=stored.version,
        )

    def read_passage(self, scope: Scope, span_id: SpanId) -> PassageExcerpt:
        """Read the stored passage one citation names, inside the caller's journey.

        Args:
            scope: Owner and journey to read inside.
            span_id: `span:<uuid7>` passage the citation names.

        Returns:
            The stored excerpt with its snapshot, version, locator, hash and instant.

        Raises:
            NotFoundFailure: If no passage with that identifier is stored for this owner and
                journey, identical to another owner's or another journey's row.
            InvalidDocumentFailure: If the stored row no longer decodes as a passage whose hash
                describes its own text.
        """
        _require_journey_scope(scope)
        stored = self._stores.lessons.stored_passage(scope, span_id)
        # The row stores an ISO-8601 instant as text and the wire document types it as an aware
        # instant, so a stamp that no longer parses is a storage defect, never a bad request.
        try:
            created_at = datetime.fromisoformat(stored.created_at)
        except ValueError as error:
            raise InvalidDocumentFailure(
                "the stored passage instant is not an ISO-8601 timestamp", field="created_at"
            ) from error
        if created_at.utcoffset() is None:
            raise InvalidDocumentFailure(
                "the stored passage instant carries no timezone offset", field="created_at"
            )
        return PassageExcerpt(
            span_id=stored.passage_id,
            snapshot_id=stored.source_id,
            source_version=stored.source_version,
            locator=stored.locator,
            text=stored.text,
            content_hash=stored.content_hash,
            created_at=created_at,
        )

    def save_note(
        self, scope: Scope, note_id: NoteId | None, request: NotebookNoteBody
    ) -> NotebookNoteVersion:
        """Create or rewrite one private note and answer with its stored version.

        The note is stored exactly as written and it is never evidence: this method writes one
        `NotebookNote` record and the notebook version that references it, appends no event and
        records no assistance, so no fold can read the save as work done (LKRES §3, §8).

        Args:
            scope: Owner and journey the note belongs to.
            note_id: `note:<uuid7>` identifier the request rewrites, or `None` to create one.
            request: The note text, its optional references and the version being replaced.

        Returns:
            The stored note, read back through the frozen `NotebookNoteVersion` document.

        Raises:
            NotFoundFailure: If the journey is not visible in the scope, or the identifier names
                another journey's note: the identical failure an unknown identifier raises.
            ConflictFailure: `STALE_VERSION` when the expected version is not the stored one; both
                versions travel in the details and the stored note keeps its text.
            ValidationFailure: `INVALID_DOCUMENT` for a blank or oversize note, and
                `UNKNOWN_REFERENCE` for a source or objective this journey does not hold.
            InvalidDocumentFailure: If a stored note or notebook row no longer decodes.
        """
        _require_journey_scope(scope)
        saved = save_note(
            scope,
            NotebookNoteRequest(
                text=request.text,
                note_id=note_id,
                expected_version=request.expected_version,
                source_id=request.source_id,
                objective_id=request.objective_id,
            ),
            library=self._stores.notebook,
            clock=self._clock,
            new_note_id=_mint_note_id,
        )
        return NotebookNoteVersion(
            id=saved.note.id,
            text=saved.note.text,
            source_id=saved.note.source_id,
            objective_id=saved.note.objective_id,
            version=saved.version,
        )

    def list_notes(self, scope: Scope) -> NotebookNoteList:
        """Read the journey's private notes, newest first, with the version each one carries.

        Args:
            scope: Owner and journey to read inside.

        Returns:
            The listing of every note the journey holds, newest first, through the frozen
            `NotebookNoteList` document. A note removed with its journey is simply absent.

        Raises:
            NotFoundFailure: If the journey is not visible in the scope, identically to an unknown
                one.
            InvalidDocumentFailure: If a stored note row no longer decodes.
        """
        _require_journey_scope(scope)
        return list_notes(scope, library=self._stores.notebook)

    def _fixture_adapter(self) -> PackResearch:
        """Return the configured fixture research adapter.

        Returns:
            The adapter supplied at construction.

        Raises:
            PermissionFailure: `POLICY_REJECTED` when none is configured, because a fixture
                preparation that needs research cannot invent a source.
        """
        if self._fixture_research is None:
            raise PermissionFailure(
                ErrorCode.POLICY_REJECTED,
                FIXTURE_RESEARCH_MISSING_MESSAGE,
                details={"field": "search_mode"},
            )
        return self._fixture_research

    def _live_adapter(self) -> LivePackResearch:
        """Build or return the live research adapter the configuration selects.

        Returns:
            The adapter over the configured search family and the safe extractor.

        Raises:
            PermissionFailure: `POLICY_REJECTED` when the configured family has no credential, so
                a live run would contact nobody and report a fixture result as live.
        """
        if self._live_research is not None:
            return self._live_research
        provider = build_search_provider(
            self._limits.search_provider.value,
            api_key=self._search_api_key,
            timeout_seconds=self._limits.search_timeout_seconds,
        )
        if provider is None:
            raise PermissionFailure(
                ErrorCode.POLICY_REJECTED,
                LIVE_RESEARCH_UNAVAILABLE_MESSAGE,
                details={"field": "search_provider"},
            )
        extractor = SafeHtmlExtractor(
            timeout_seconds=float(self._limits.search_timeout_seconds),
            max_source_bytes=self._limits.search_max_source_bytes,
            max_retries=self._limits.search_max_retries,
            allow_brave=self._limits.search_provider is SearchProvider.BRAVE,
        )
        self._live_research = LivePackResearch(
            provider=provider,
            extractor=extractor,
            new_source_id=lambda: f"source:{uuid.uuid7()}",
        )
        return self._live_research

    def _research_budget(self) -> ResearchBudget:
        """Derive one bounded research run's budget from the operator's limits.

        Returns:
            The budget narrowed by `RuntimeLimits`; no value can exceed the published default.
        """
        return ResearchBudget(
            max_queries=min(3, self._limits.search_max_queries_per_run),
            max_fetched_sources=min(5, self._limits.search_max_sources_per_topic),
            max_missing_topics=min(3, self._limits.search_max_queries_per_run),
            max_results_per_query=min(10, self._limits.search_max_results_per_query),
            max_extracted_bytes_per_source=min(
                2 * 1024 * 1024, self._limits.search_max_source_bytes
            ),
            max_fetch_seconds=min(30, self._limits.search_timeout_seconds),
        )


def _snapshot_is_readable(snapshot: SourceSnapshot) -> bool:
    """Report whether a snapshot's content may still be read under its own policy.

    Args:
        snapshot: Captured snapshot metadata.

    Returns:
        True when the content was retrieved and its reuse policy permits reading it. A
        metadata-only or unavailable source is reported as not readable, so the notebook list never
        promises an excerpt that cannot be shown.
    """
    return (
        snapshot.access_state is SourceAccessState.AVAILABLE
        and snapshot.reuse_policy is SourceReusePolicy.PERMITTED
    )


class _AssessmentSurface:
    """`AssessmentSurface` over the attempt and evaluation stores and the model gateway.

    Submission and assessment mirror the composition's handlers: a submission carries the
    assistance the learner already received, an assessment files its replay receipt before the
    model call and records the evidence its judgement supports afterwards, and the feedback read
    folds the current judgement and its reviews without rewriting either.

    Attributes:
        _stores: The store set the attempts, evaluations and projections go through.
        _gateway: Model gateway the assessor calls outside every transaction.
        _clock: Injected instant source every commit stamps.
    """

    def __init__(
        self,
        *,
        stores: I2I4Stores,
        gateway: ModelGateway,
        clock: Callable[[], datetime],
    ) -> None:
        """Bind the assessment surface to the store set, gateway and clock.

        Args:
            stores: The SQLite adapters built over the application's engine.
            gateway: Model gateway the assessor calls.
            clock: Injected instant source.
        """
        self._stores = stores
        self._gateway = gateway
        self._clock = clock

    def submit_attempt(
        self,
        scope: Scope,
        *,
        replay_key: str,
        submission: AttemptSubmissionBody,
    ) -> AttemptSubmissionResult:
        """Save one immutable attempt under the caller's replay key.

        Args:
            scope: Owner and journey the attempt belongs to.
            replay_key: `Idempotency-Key` value that makes the submission replayable.
            submission: The learner's answer and the exact lesson and rubric versions they saw.

        Returns:
            The stored attempt with its derived method and classification, and whether this call
            replayed an earlier commit.

        Raises:
            ConflictFailure: `STALE_VERSION` or `IDEMPOTENCY_CONFLICT`; nothing is written.
            RolewardError: Whatever the attempt runtime raises, unchanged.
        """
        _require_journey_scope(scope)
        payload = SubmitAttemptPayload(
            replay_key=replay_key,
            activity_id=submission.activity_id,
            session_id=submission.session_id,
            lesson_version=submission.lesson_version,
            rubric_id=submission.rubric_id,
            rubric_version=submission.rubric_version,
            response=submission.response,
            assistance=submission.assistance,
        )
        # Assistance the learner already received outranks the level the body claims, so a retry
        # after a revealed hint cannot present itself as an independent answer.
        received = assistance_for_next_attempt(
            scope, payload.activity_id, exposures=self._stores.sessions
        )
        if received is not None and ASSISTANCE_STRENGTH.index(received) > ASSISTANCE_STRENGTH.index(
            payload.assistance
        ):
            payload = payload.model_copy(update={"assistance": received})
        run_id = _mint_run_id()
        submitted = submit_attempt(
            scope,
            payload,
            run_id=run_id,
            records=self._stores.records,
            lessons=self._stores.lessons,
            attempts=self._stores.attempts,
            clock=self._clock,
            new_attempt_id=lambda: f"attempt:{uuid.uuid7()}",
        )
        return AttemptSubmissionResult(
            run_id=run_id,
            attempt=submitted.attempt,
            method=submitted.method,
            assistance=submitted.assistance,
            replayed=submitted.replayed,
        )

    def assess_attempt(
        self, scope: Scope, *, attempt_id: AttemptId, replay_key: str
    ) -> AttemptAssessmentResult:
        """Judge one stored attempt against the frozen rubric it named.

        Args:
            scope: Owner and journey the attempt belongs to.
            attempt_id: Attempt to judge.
            replay_key: `Idempotency-Key` value that makes the assessment request replayable.

        Returns:
            The committed judgement with the run that produced it.

        Raises:
            NotFoundFailure: If the attempt or a record it pins is not visible in the scope.
            ConflictFailure: `STALE_VERSION` or `IDEMPOTENCY_CONFLICT`; nothing is written.
            ProviderFailure: `INVALID_MODEL_OUTPUT` or `PROVIDER_UNAVAILABLE`.
            InvalidDocumentFailure: If a stored record no longer decodes.
        """
        _require_journey_scope(scope)
        payload = AssessAttemptPayload(replay_key=replay_key, attempt_id=attempt_id)
        request_hash = payload_content_hash(
            evaluation_request_document(
                scope=scope,
                operation=ASSESS_ATTEMPT,
                attempt_id=attempt_id,
                replay_key=replay_key,
            )
        )
        receipt = self._stores.evaluations.stored_receipt(scope, ASSESS_ATTEMPT, replay_key)
        if receipt is not None:
            if receipt.request_hash != request_hash:
                raise ConflictFailure(
                    ErrorCode.IDEMPOTENCY_CONFLICT,
                    "this replay key already committed a judgement of another attempt, so nothing "
                    "is judged again; a key names one assessment.",
                    details={"operation": ASSESS_ATTEMPT},
                )
            evaluation = _stored_evaluation(self._stores.records, scope, receipt.evaluation_id)
            return AttemptAssessmentResult(
                run_id=evaluation.provenance.run_id, evaluation=evaluation
            )
        started_at = self._clock()
        run_id = _mint_run_id()
        evaluation = assess_attempt(
            scope,
            payload,
            run_id=run_id,
            records=self._stores.records,
            lessons=self._stores.lessons,
            attempts=self._stores.attempts,
            gateway=self._gateway,
            clock=self._clock,
            new_evaluation_id=lambda: f"evaluation:{uuid.uuid7()}",
            # The judgement, the suspected observations it mints and the suspicions a `met`
            # aggregate resolves are one transaction, so a judgement never names a row that was
            # never stored (Q-I5-014).
            evaluations=self._stores.evaluations,
            new_observation_id=lambda: f"observation:{uuid.uuid7()}",
        )
        instant = self._clock()
        self._record_evaluation_evidence(scope, evaluation, instant)
        self._stores.evaluations.commit_receipt(
            scope,
            EvaluationReceiptCommit(
                operation=ASSESS_ATTEMPT,
                replay_key=replay_key,
                request_hash=request_hash,
                run_id=run_id,
                evaluation_id=evaluation.id,
                started_at=started_at,
                finished_at=self._clock(),
            ),
        )
        return AttemptAssessmentResult(run_id=run_id, evaluation=evaluation)

    def feedback(self, scope: Scope, attempt_id: AttemptId) -> AttemptFeedback:
        """Read one stored attempt with the judgement and reviews that stand for it.

        Args:
            scope: Owner and journey the attempt belongs to.
            attempt_id: Attempt whose feedback is read.

        Returns:
            The attempt, its derived provenance and the current judgement and reviews. An attempt
            that was never judged answers with `evaluation=None`.

        Raises:
            NotFoundFailure: If the attempt is not visible in the scope.
            InvalidDocumentFailure: If a stored attempt, judgement or review note no longer decodes.
        """
        _require_journey_scope(scope)
        attempt = self._stores.attempts.stored_attempt(scope, attempt_id)
        evaluation = self._current_evaluation(scope, attempt)
        reviews = () if evaluation is None else self._reviews(scope, evaluation)
        return AttemptFeedback(
            attempt=attempt,
            method=submission_method(attempt),
            assistance=classify_assistance(attempt.assistance),
            evaluation=evaluation,
            reviews=reviews,
        )

    def review_evaluation(
        self,
        scope: Scope,
        *,
        evaluation_id: EvaluationId,
        replay_key: str,
        review: EvaluationReviewBody,
    ) -> EvaluationReviewFiling:
        """Record one dispute or correction against one stored judgement.

        Args:
            scope: Owner and journey the judgement belongs to.
            evaluation_id: Judgment under review.
            replay_key: `Idempotency-Key` value that makes the review replayable.
            review: The learner's kind, rationale, materiality claim and expected version.

        Returns:
            The filing with the review it committed, or the already-filed review on a repeat.

        Raises:
            NotFoundFailure: If the judgement or the attempt it judged is not visible.
            ConflictFailure: `STALE_VERSION` when a different review already stands.
            RolewardError: Whatever the review runtime raises, unchanged.
        """
        _require_journey_scope(scope)
        evaluation = _stored_evaluation(self._stores.records, scope, evaluation_id)
        # A judgement carries at most one review of each kind, so only a note of the requested kind
        # makes this call a replay; a note of another kind would still be refused as a stale
        # request by the runtime's own version guard.
        previously_filed = any(
            filed.kind is review.kind for filed in self._reviews(scope, evaluation)
        )
        result = review_evaluation(
            scope,
            EvaluationReviewRequest(
                replay_key=replay_key,
                evaluation_id=evaluation_id,
                kind=review.kind,
                rationale=review.rationale,
                material=review.material,
                expected_version=review.expected_version,
            ),
            records=self._stores.records,
            attempts=self._stores.attempts,
            projections=self._stores.projections,
            clock=self._clock,
            new_evidence_id=lambda: f"evidence:{uuid.uuid7()}",
            new_observation_id=lambda: f"observation:{uuid.uuid7()}",
        )
        return EvaluationReviewFiling(
            run_id=_mint_run_id(),
            review=result.review,
            superseding_evaluation=result.superseding_evaluation,
            replayed=previously_filed,
        )

    def _record_evaluation_evidence(
        self, scope: Scope, evaluation: Evaluation, instant: datetime
    ) -> None:
        """Mint the evidence and reproject the skill states one judgement supports.

        Args:
            scope: Owner and journey the records are scoped to.
            evaluation: The committed judgement.
            instant: Commit instant from the caller's clock.

        Raises:
            RolewardError: Whatever the evidence policy raises, unchanged, so a projection defect
                fails the assessment rather than leaving evidence unfiled.
        """
        attempt = self._stores.attempts.stored_attempt(scope, evaluation.attempt_id)
        activity = _stored_activity(self._stores.records, scope, attempt.activity_id)
        objectives = tuple(
            _stored_objective(self._stores.records, scope, objective_id)
            for objective_id in activity.objective_ids
        )
        record_evaluation_evidence(
            records=self._stores.records,
            scope=scope,
            evaluation=evaluation,
            attempt=attempt,
            objectives=objectives,
            projection_scope=DEFAULT_EVIDENCE_SCOPE,
            new_evidence_id=lambda: f"evidence:{uuid.uuid7()}",
            recorded_at=instant,
        )
        targets = tuple(
            sorted(
                {
                    objective.target_id
                    for objective in objectives
                    if objective.target_id.startswith("skill:")
                }
            )
        )
        for skill_id in targets:
            required = tuple(
                objective.id for objective in objectives if objective.target_id == skill_id
            )
            project_skill_state(
                self._stores.projections,
                scope,
                skill_id=skill_id,
                projection_scope=DEFAULT_EVIDENCE_SCOPE,
                required_objective_ids=required,
                stored_at=instant,
            )

    def _current_evaluation(self, scope: Scope, attempt: Attempt) -> Evaluation | None:
        """Read the judgement that currently stands for one attempt.

        Args:
            scope: Owner and journey the judgement belongs to.
            attempt: Attempt whose judgement is wanted.

        Returns:
            The newest stored judgement of that attempt, or `None` when it was never judged.
            A superseding judgement is newer than the one it replaced, so this reports it.

        Raises:
            InvalidDocumentFailure: If a stored evaluation payload is not an evaluation.
        """
        found: list[tuple[datetime, str, Evaluation]] = []
        for record in self._stores.records.list(scope, RecordType.EVALUATION):
            if not isinstance(record.payload, Evaluation):
                raise InvalidDocumentFailure(
                    "the stored evaluation payload is not an Evaluation",
                    record_id=record.record_id,
                    field="payload",
                )
            if record.payload.attempt_id == attempt.id:
                found.append((record.created_at, record.record_id, record.payload))
        if not found:
            return None
        return max(found, key=lambda entry: (entry[0], entry[1]))[2]

    def _reviews(self, scope: Scope, evaluation: Evaluation) -> tuple[EvaluationReview, ...]:
        """Read every review note one judgement carries, oldest first.

        Args:
            scope: Owner and journey the notes must be visible in.
            evaluation: Judgement whose reviews are read.

        Returns:
            The reviews as their contract views; empty when none was filed.

        Raises:
            InvalidDocumentFailure: If a stored observation row does not decode.
        """
        reviews: list[EvaluationReview] = []
        for record in self._stores.records.list(scope, RecordType.OBSERVATION):
            if not isinstance(record.payload, Observation):
                raise InvalidDocumentFailure(
                    "a stored observation row did not decode as an observation record",
                    record_id=record.record_id,
                    field="payload",
                )
            key = review_note_key(record.payload)
            if key is None or key.evaluation_id != evaluation.id:
                continue
            reviews.append(
                EvaluationReview(
                    evaluation_id=key.evaluation_id,
                    attempt_id=evaluation.attempt_id,
                    kind=key.kind,
                    rationale=record.payload.statement,
                    material=key.material,
                    superseding_evaluation_id=key.resolved_by,
                    requested_at=key.requested_at,
                )
            )
        return tuple(sorted(reviews, key=lambda review: (review.requested_at, review.kind.value)))


def _stored_evaluation(
    records: RecordStore, scope: Scope, evaluation_id: EvaluationId
) -> Evaluation:
    """Read one stored judgement and require its payload to be an `Evaluation`.

    Args:
        records: Scope-filtered record store the judgement is read through.
        scope: Owner and journey the judgement belongs to.
        evaluation_id: Judgment to read.

    Returns:
        The stored evaluation.

    Raises:
        NotFoundFailure: If the judgement is not visible in the scope.
        InvalidDocumentFailure: If the stored payload is not an evaluation.
    """
    stored = records.read(scope, evaluation_id)
    if not isinstance(stored.payload, Evaluation):
        raise InvalidDocumentFailure(
            "the stored evaluation payload is not an Evaluation",
            record_id=evaluation_id,
            field="payload",
        )
    return stored.payload


class _TurnOperation:
    """`TutorTurnOperation` over one engine stream and the session it will commit into.

    The wrapper reports the run identifier it minted, the session the turn belongs to and a closed
    state it derives from the events it has already yielded. It never invents a result: the
    committed turn is the engine's terminal event and the draft is read back from the session row
    the engine wrote when the stream was closed early.

    Attributes:
        _stream: The engine's provisional-then-validated stream.
        _run_id: Identifier this operation is addressed by.
        _session_id: Session the turn belongs to.
        _draft_reader: Reader that returns the saved draft after an interrupted stream.
        _state: Closed state at the moment it is read.
        _committed: Terminal validated result, or `None`.
        _draft: Interrupted draft retained by the session, or `None`.
        _failure: Typed refusal the stream ended in, or `None`.
    """

    def __init__(
        self,
        *,
        stream: TutorTurnStream,
        run_id: RunId,
        session_id: SessionId,
        draft_reader: Callable[[], SessionDraft | None],
    ) -> None:
        """Wrap one engine stream as an addressable operation.

        Args:
            stream: The engine's provisional-then-validated stream.
            run_id: Identifier the operation is addressed by.
            session_id: Session the turn belongs to.
            draft_reader: Callable that reads the session's saved draft after an interruption.
        """
        self._stream = stream
        self._run_id = run_id
        self._session_id = session_id
        self._draft_reader = draft_reader
        self._state: TurnOperationState = TurnOperationState.RUNNING
        self._committed: TutorTurnCommitted | None = None
        self._draft: SessionDraft | None = None
        self._failure: RolewardError | None = None

    @property
    def run_id(self) -> RunId:
        """Return the operation's `run:<uuid7>` identifier."""
        return self._run_id

    @property
    def session_id(self) -> SessionId:
        """Return the session the turn belongs to."""
        return self._session_id

    @property
    def state(self) -> TurnOperationState:
        """Return the operation's state at this read."""
        return self._state

    def events(self) -> Iterator[TutorTurnEvent]:
        """Yield the stream's provisional deltas and, when validated, its committed turn.

        Yields:
            The engine's events unchanged.

        Raises:
            RolewardError: The typed refusal the stream ended in, after recording it as `failed`.
        """
        try:
            for event in self._stream:
                if isinstance(event, TutorTurnCommitted):
                    self._committed = event
                    self._state = TurnOperationState.COMPLETE
                yield event
            if self._state is TurnOperationState.RUNNING:
                self._state = TurnOperationState.INTERRUPTED
        except RolewardError as error:
            self._failure = error
            self._state = TurnOperationState.FAILED
            raise

    def close(self) -> None:
        """Stop the stream as a dropped connection does and retain its text as a draft.

        Closing is what the SSE route calls in its `finally` block, so a client that disconnects
        mid-answer leaves no committed turn and the collected text is readable from the session
        row the engine wrote. Calling it twice is harmless.
        """
        self._stream.close()
        if self._committed is None and self._state is TurnOperationState.RUNNING:
            self._state = TurnOperationState.INTERRUPTED
        if self._state is TurnOperationState.INTERRUPTED and self._draft is None:
            self._draft = self._draft_reader()

    @property
    def committed(self) -> TutorTurnCommitted | None:
        """Return the committed terminal result, or `None`."""
        return self._committed

    @property
    def draft(self) -> SessionDraft | None:
        """Return the interrupted draft, or `None`."""
        return self._draft

    @property
    def failure(self) -> RolewardError | None:
        """Return the typed refusal the stream ended in, or `None`."""
        return self._failure


class _SessionSurface:
    """`SessionSurface` over the lesson and session stores, the tutor runtime and its registry.

    The operation registry is process-local and lives on this surface, because the route that
    addresses an operation by run identifier is not necessarily the route that started it. An
    operation stays readable after its stream ends, which is what lets a polling client recover a
    committed turn.

    **Known protocol gap.** The session routes name a session in the path, but the surface protocol
    they call carries only the scope: the journey. This surface therefore resolves the session from
    the scope and the request instead of from a path value. For an exposure the lesson version and
    objective identify it; for a turn, the journey's single active session is used, and a journey
    holding two active sessions is refused as an explicit ambiguity rather than resolved to a
    guessed one. A follow-up card must add the session identifier to the protocol to lift that
    limitation.

    Attributes:
        _stores: The store set the lessons, sessions and evidence go through.
        _gateway: Model gateway the tutor and lesson runtimes call.
        _clock: Injected instant source every commit stamps.
        _limits: Secret-free limits the retrieval budget is narrowed by.
        _operations: Per-owner tutor-turn ceiling each started turn is admitted against.
        _operations_by_run: Started tutor-turn operations by run identifier, with their owner.
    """

    def __init__(
        self,
        *,
        stores: I2I4Stores,
        gateway: ModelGateway,
        clock: Callable[[], datetime],
        limits: RuntimeLimits,
        operations: OwnerOperationLedger,
    ) -> None:
        """Bind the session operations to the store set, gateway, clock and limits.

        Args:
            stores: The SQLite adapters built over the application's engine.
            gateway: Model gateway the lesson and tutor operations call.
            clock: Injected instant source.
            limits: Secret-free limits; the retrieval ceiling narrows every turn's manifest.
            operations: Per-owner operation ledger whose tutor family admits each started turn.
        """
        self._stores = stores
        self._gateway = gateway
        self._clock = clock
        self._limits = limits
        self._operations = operations
        self._operations_by_run: dict[RunId, tuple[str, _TurnOperation]] = {}

    def session_scope(self, scope: Scope, session_id: SessionId) -> Scope:
        """Resolve one session identifier to the journey-scoped scope it belongs to.

        Args:
            scope: Owner-scoped authorisation derived from the session cookie.
            session_id: Session identifier named by the path.

        Returns:
            The journey-scoped scope the stored session belongs to, with both values read from the
            stored row rather than from a request field.

        Raises:
            NotFoundFailure: If the session is not visible in the caller's owner scope.
            InvalidDocumentFailure: If the stored row is not a session record or carries no
                journey.
        """
        record = self._stores.records.read(scope, session_id)
        if record.record_type is not RecordType.SESSION or not isinstance(
            record.payload, StudySession
        ):
            raise InvalidDocumentFailure(
                "the stored row is not a study-session record",
                record_id=session_id,
                field="record_type",
            )
        if record.journey_id is None:
            raise InvalidDocumentFailure(
                "a study session belongs to one journey and the stored row names none",
                record_id=session_id,
                field="journey_id",
            )
        return Scope(owner_id=record.owner_id, journey_id=record.journey_id)

    def materialise_lesson(
        self, scope: Scope, activity_id: ActivityId, request: LessonMaterialisationBody
    ) -> LessonMaterialisationResult:
        """Materialise or replay one frozen lesson version for the scope's journey.

        Args:
            scope: Owner and journey the lesson belongs to.
            activity_id: Activity the path names and the lesson teaches.
            request: The exact pack version and the limited-pack acceptance.

        Returns:
            The stored lesson with its pins and generation provenance.

        Raises:
            NotFoundFailure: If the activity or the exact pack version is not visible.
            PermissionFailure: `POLICY_REJECTED` for a blocked or unaccepted limited pack.
            RolewardError: Whatever the lesson runtime raises, unchanged.
        """
        _require_journey_scope(scope)
        materialised = materialise_lesson(
            scope,
            LessonMaterialisationRequest(
                activity_id=activity_id,
                pack=request.pack,
                accept_limited_pack=request.accept_limited_pack,
            ),
            records=self._stores.records,
            lessons=self._stores.lessons,
            gateway=self._gateway,
            clock=self._clock,
        )
        limited = (
            (materialised.lesson.objective_id,)
            if materialised.pack.status is LessonSourcePackStatus.LIMITED
            else ()
        )
        return LessonMaterialisationResult(
            lesson=materialised.lesson,
            rubric_id=materialised.rubric.id,
            pack_status=materialised.pack.status,
            accepted_limited_pack=request.accept_limited_pack,
            limited_objective_ids=limited,
            prompt_version=materialised.prompt_version,
            model_version=materialised.model_version,
            usage=materialised.usage,
            replayed=materialised.replayed,
        )

    def start_session(self, scope: Scope, request: SessionStartBody) -> SessionStartResult:
        """Start or resume the session of one activity through one lesson version.

        Args:
            scope: Owner and journey the session belongs to.
            request: The activity, exact lesson version and pack to pin on a new session.

        Returns:
            The session with its lesson, rubric, saved draft and last completed turn.

        Raises:
            NotFoundFailure: If the activity, lesson version or pack is not visible.
            RolewardError: Whatever the session runtime raises, unchanged.
        """
        _require_journey_scope(scope)
        started = start_session(
            scope,
            StartSessionRequest(
                activity_id=request.activity_id,
                lesson_version=request.lesson_version,
                pack=request.pack,
            ),
            records=self._stores.records,
            lessons=self._stores.lessons,
            sessions=self._stores.sessions,
            clock=self._clock,
            new_session_id=lambda: f"session:{uuid.uuid7()}",
        )
        return _session_start_result(started)

    def record_exposure(
        self, scope: Scope, request: ExposureRecordBody, *, replay_key: str
    ) -> ExposureResult:
        """Record one completed reading, viewed hint or viewed direct solution.

        Args:
            scope: Owner and journey the exposure belongs to.
            request: The session's lesson version, objective, closed kind and references.
            replay_key: `Idempotency-Key` value that makes the append replayable.

        Returns:
            The appended event with the assistance the next attempt must carry.

        Raises:
            NotFoundFailure: If no active session works through the named lesson and objective.
            ConflictFailure: `STALE_VERSION` or `IDEMPOTENCY_CONFLICT`.
            ValidationFailure: `INVALID_DOCUMENT` when the objective is not the lesson's.
        """
        _require_journey_scope(scope)
        session = self._active_session_for(scope, request)
        recorded = record_exposure(
            scope,
            ExposureRequest(
                session_id=session.id,
                lesson_version=request.lesson_version,
                objective_id=request.objective_id,
                kind=request.kind,
                replay_key=replay_key,
                source_ids=request.source_ids,
                resource_ids=request.resource_ids,
            ),
            lessons=self._stores.lessons,
            exposures=self._stores.sessions,
            clock=self._clock,
            new_event_id=lambda: f"event:{uuid.uuid7()}",
            new_run_id=_mint_run_id,
        )
        return _exposure_result(recorded)

    def start_turn(
        self, scope: Scope, request: TurnStartBody, *, replay_key: str
    ) -> TutorTurnOperation:
        """Answer one learner turn and return its provisional-then-validated operation.

        Args:
            scope: Owner and journey the session belongs to.
            request: The expected turn index, message and assistance the learner requests.
            replay_key: `Idempotency-Key` value that makes the turn replayable.

        Returns:
            The operation handle whose stream the two read routes address.

        Raises:
            NotFoundFailure: If the journey holds no active session or a pinned record is missing.
            ConflictFailure: `IDEMPOTENCY_CONFLICT` or `STALE_VERSION` from the turn guard.
            OwnerOperationBudgetFailure: `BUDGET_EXCEEDED` when the owner and journey have spent
                the tutor-turn ceiling; nothing was read for the turn, no model was called and
                nothing was written.
            RolewardError: Whatever the tutor runtime raises before the stream is returned.
        """
        _require_journey_scope(scope)
        # The admission is keyed on the replay key, so a retry of the same turn keeps its slot and
        # a different turn spends a new one. It runs before the session, lesson and pack reads so
        # an exhausted ceiling stops the turn before any of that work.
        admission = self._operations.admit(
            scope,
            operation=TUTOR_TURN,
            run_id=_replay_admission_run_id(TUTOR_TURN, scope, replay_key),
            now=self._clock(),
        )
        try:
            session = self._sole_active_session(scope)
            payload = TutorTurnPayload(
                replay_key=replay_key,
                session_id=session.id,
                expected_turn_index=request.expected_turn_index,
                message=request.message,
                requested_assistance=request.requested_assistance,
            )
            run_id = _mint_run_id()
            stream = tutor_turn(
                scope,
                payload,
                records=self._stores.records,
                lessons=self._stores.lessons,
                sessions=self._stores.sessions,
                library=self._stores.notebook,
                passages=self._stores.passages,
                memory=self._stores.memory,
                gateway=self._gateway,
                clock=self._clock,
                retrieval_budget=RetrievalBudget(max_passages=self._limits.retrieval_ceiling),
                new_event_id=lambda: f"event:{uuid.uuid7()}",
                new_run_id=lambda: run_id,
            )
        except Exception:
            # The runtime raised before it returned a stream, so no model call was started and no
            # turn was committed: the owner is not charged for a turn that never ran.
            self._operations.release(scope, admission)
            raise
        session_scope_value = Scope(owner_id=scope.owner_id, journey_id=scope.journey_id)
        operation = _TurnOperation(
            stream=stream,
            run_id=run_id,
            session_id=session.id,
            draft_reader=lambda: _session_draft(self._stores, session_scope_value, session.id),
        )
        self._operations_by_run[run_id] = (scope.owner_id, operation)
        return operation

    def operation(self, scope: Scope, run_id: RunId) -> TutorTurnOperation:
        """Read one addressed tutor-turn operation inside the caller's owner scope.

        Args:
            scope: Owner-scoped authorisation derived from the session cookie.
            run_id: Run identifier named by the path.

        Returns:
            The operation with its current state, its committed turn or its retained draft.

        Raises:
            NotFoundFailure: If the run is not visible in the caller's owner scope, identical to
                an unknown identifier.
        """
        entry = self._operations_by_run.get(run_id)
        if entry is None or entry[0] != scope.owner_id:
            raise NotFoundFailure()
        return entry[1]

    def _active_sessions(self, scope: Scope) -> tuple[StudySession, ...]:
        """List the journey's active study sessions, in identifier order.

        Args:
            scope: Owner and journey the sessions belong to.

        Returns:
            The stored sessions whose status is `active`.

        Raises:
            InvalidDocumentFailure: If a stored session row does not decode.
        """
        sessions: list[StudySession] = []
        for record in self._stores.records.list(scope, RecordType.SESSION):
            if not isinstance(record.payload, StudySession):
                raise InvalidDocumentFailure(
                    "the stored session payload is not a StudySession",
                    record_id=record.record_id,
                    field="payload",
                )
            if record.payload.status is StudySessionStatus.ACTIVE:
                sessions.append(record.payload)
        return tuple(sorted(sessions, key=lambda session: session.id))

    def _active_session_for(self, scope: Scope, request: ExposureRecordBody) -> StudySession:
        """Resolve the one active session the exposure's lesson and objective belong to.

        Args:
            scope: Owner and journey the exposure belongs to.
            request: The exposure whose lesson version and objective identify the session.

        Returns:
            The active session working through the named lesson for that objective.

        Raises:
            NotFoundFailure: If no active session matches.
            InvalidDocumentFailure: If more than one matches, because an exposure of one lesson
                cannot be filed against two sessions.
        """
        objective = _stored_objective(self._stores.records, scope, request.objective_id)
        matches: list[StudySession] = []
        for session in self._active_sessions(scope):
            if session.lesson_version != request.lesson_version:
                continue
            activity = _stored_activity(self._stores.records, scope, session.activity_id)
            if objective.id in activity.objective_ids:
                matches.append(session)
        if not matches:
            raise NotFoundFailure()
        if len(matches) > 1:
            raise InvalidDocumentFailure(
                "more than one active session works through this lesson for this objective, so "
                "the exposure cannot say which one it belongs to; the surface protocol carries "
                "no session identifier.",
                field="session_id",
            )
        return matches[0]

    def _sole_active_session(self, scope: Scope) -> StudySession:
        """Resolve the journey's one active session for a learner turn.

        Args:
            scope: Owner and journey the turn belongs to.

        Returns:
            The stored active session.

        Raises:
            NotFoundFailure: If the journey holds no active session.
            InvalidDocumentFailure: If it holds more than one. The protocol carries no session
                identifier, so the ambiguity is named rather than guessed.
        """
        sessions = self._active_sessions(scope)
        only: StudySession | None = next(iter(sessions), None)
        if only is None:
            raise NotFoundFailure()
        if len(sessions) > 1:
            raise InvalidDocumentFailure(
                "this journey holds more than one active study session, and the session protocol "
                "carries no identifier for the turn to name; the request is refused rather than "
                "interleaved into a session the learner did not choose.",
                field="session_id",
            )
        return only


def _session_start_result(started: StartedSession) -> SessionStartResult:
    """Project one engine `StartedSession` as the session-start wire document.

    Args:
        started: The runtime's result, with the stored row and everything a learner resumes with.

    Returns:
        The wire document: the stored session and version, the activity, pinned lesson, rubric,
        resumption reason, lesson state and last completed turn.
    """
    return SessionStartResult(
        session=started.session,
        version=started.stored.version,
        activity=started.activity,
        lesson=started.lesson.lesson,
        rubric=started.rubric,
        resumed=started.resumed,
        resumption=started.resumption,
        lesson_state=started.lesson_state,
        latest_lesson_version=started.latest_lesson_version,
        last_turn=started.last_turn,
    )


def _session_draft(stores: I2I4Stores, scope: Scope, session_id: SessionId) -> SessionDraft | None:
    """Read the saved draft one session holds, after an interrupted stream.

    Args:
        stores: The store set whose session rows are read.
        scope: Journey-scoped authorisation the session belongs to.
        session_id: Session whose draft is read.

    Returns:
        The stored draft, or `None` when the interruption wrote nothing.
    """
    return stores.sessions.stored_session(scope, session_id).session.draft


def _exposure_result(recorded: RecordedExposure) -> ExposureResult:
    """Project one engine `RecordedExposure` as the exposure wire document.

    Args:
        recorded: The runtime's result: the committed event and what it means for the next attempt.

    Returns:
        The wire document, with the event's own provenance and the strongest assistance recorded.
    """
    payload = recorded.stored.payload
    return ExposureResult(
        event_id=recorded.event_id,
        session_id=payload.session_id,
        activity_id=payload.activity_id,
        lesson_version=payload.lesson_version,
        objective_id=payload.objective_id,
        objective_version=payload.objective_version,
        kind=payload.kind,
        assistance=payload.assistance,
        next_attempt_assistance=recorded.next_attempt_assistance,
        source_ids=payload.source_ids,
        resource_ids=payload.resource_ids,
        observed_at=recorded.stored.occurred_at,
        replayed=recorded.replayed,
    )


@dataclass(frozen=True, slots=True)
class _MountedSurfaces:
    """The ten surfaces, three I5 collaborators, admission service and ledger published on `state`.

    It exists so the factory sets every attribute from one composed value rather than rebuilding a
    store set per router, and so the admission service's process-wide preview registry is the one
    instance the preview and confirmation routes share. `operations` is the same family ledger the
    plan runner and the notebook, session and export surfaces admit against. `goal_catalog` is the
    one loaded catalogue the I5 handlers were built over and the catalogue service projects from,
    and `i5_handlers` is the mapping the application threads into the engine composition.
    `analysis_timing_profile` is the one optional estimate table this process read at startup, or
    `None` when no profile was configured or the configured one was refused.
    """

    plan: PlanSurface
    notebook: NotebookSurface
    notebook_admission: object
    session: SessionSurface
    assessment: AssessmentSurface
    readiness: ReadinessSurface
    export: ExportSurface
    deletion: DeletionSurface
    profile: ProfileSurface
    goal: GoalSurface
    catalog: CatalogService
    goal_catalog: GoalCatalog
    i5_handlers: Mapping[str, OperationHandler]
    facade: OperationFacade
    operations: OwnerOperationLedger
    analysis_gateway: ModelGateway | None
    analysis_timing_profile: AnalysisTimingProfile | None


#: Prompt version each task pins in a live deployment.
#:
#: Each task pins the newest version whose output contract is written against the proposal model the
#: runtime validates now: an exact field list, no unknown field, booleans spelled as booleans. The
#: planner pins v5, which adds the taught-objective context (ADR-017 decision 4); the gap analyst
#: pins v2, which adds the sixth classification (decision 2). The remaining tasks pin v2, and the
#: ones with no such asset keep v1. The fixture composition keeps its own pins, because its
#: recorded responses are frozen and the offline corpus is what makes those runs reproducible; the
#: gap analyst is the one task whose two pins differ, so a live deployment loads its v2 prompt while
#: a scripted run replays the v1 response the manifest records.
LIVE_TASK_PROMPT_VERSIONS: Final[Mapping[str, str]] = {
    job_analysis.TASK: ANALYST_PROMPT_VERSION,
    candidate_analysis.CANDIDATE_TASK: CANDIDATE_PROMPT_VERSION,
    gap_analysis.GAP_ANALYST_TASK.name: "v2",
    PLANNER_TASK: "v5",
    LESSON_MATERIALISER_TASK: "v2",
    ASSESSOR_TASK: "v2",
    RESEARCH_QUERY_TASK: "v1",
    TUTOR_TASK: "v1",
}


def _build_model_gateway(settings: Settings) -> ModelGateway:
    """Return the gateway the configured mode serves, without contacting a provider.

    A live deployment resolves one adapter per task tree, because the model gateway port pins one
    prompt version per deployment while the runtime pins a different version per task. A fixture
    deployment resolves one scripted member per task tree for the same reason, so a replayed
    response always carries the prompt version the run recorded.

    Args:
        settings: Validated settings. Live mode requires a base URL, a model and (optionally) a
            credential, which `Settings` already proved; fixture mode needs none of them.

    Returns:
        The task-pinned scripted adapter set in fixture mode, or the task-pinned live composition in
        live mode. Construction opens no socket: each live adapter measures on its first generation,
        never here, so `create_app` and `--check` stay offline.
    """
    if settings.llm_mode is not LlmMode.LIVE:
        # The scripted members are pinned per task exactly as the live ones are, because a review
        # records each stage's prompt version and replays that stage's recorded response: one
        # unpinned member would answer a v4 job run with a v1 document and a v5 candidate run with
        # the same one, which the runner refuses as an invalid proposal.
        return TaskPinnedGateway(
            {
                task: ScriptedGateway(prompt_version=version)
                for task, version in LIVE_TASK_PROMPT_VERSIONS.items()
            }
        )

    def adapter(prompt_version: str) -> ProbeOnFirstCall:
        """Build one probe-on-first-call live adapter at a pinned prompt version.

        Args:
            prompt_version: Versioned prompt directory the task tree pins.

        Returns:
            The wrapped adapter, which contacts nothing until its first generation.
        """
        return ProbeOnFirstCall(
            LiveGateway(
                base_url=settings.llm_base_url,
                model=settings.llm_model,
                api_key=settings.llm_api_key,
                timeout_seconds=settings.llm_timeout_seconds,
                max_retries=settings.llm_max_retries,
                prompt_version=prompt_version,
            )
        )

    return TaskPinnedGateway(
        {task: adapter(version) for task, version in LIVE_TASK_PROMPT_VERSIONS.items()}
    )


def _goal_layer_stores(engine: Engine, *, clock: Callable[[], datetime]) -> I2I4Stores:
    """Build the store set the I5 handlers and the mounted surfaces both read through.

    `I2I4Stores.over` leaves the two X5.04 protocol members unset, because its own card could not
    name an adapter the goal-layer cards had not written. Both exist now, so the application fills
    them here and the goal, gap, path and progress handlers bind over the same store set the plan,
    notebook, session and export surfaces use: one adapter set, one engine, one database view.

    Args:
        engine: The application's engine; building the adapters opens no connection.
        clock: Instant source the goal rows' `created_at` is stamped with. It is the same clock the
            services are built over, so the row and the document it stores agree on one instant.

    Returns:
        The store set with the owner-scoped profile store and the journey-scoped goal store set.
    """
    return replace(
        I2I4Stores.over(engine, clock=clock),
        profiles=SqliteSkillProfileStore(engine),
        goals=SqliteGoalStore(engine, clock=clock),
    )


def _load_analysis_timing_profile(
    settings: Settings, *, clock: Callable[[], datetime]
) -> AnalysisTimingProfile | None:
    """Read the configured timing profile once, or compose no profile at all.

    Composition calls this at startup, before any request is served, so the estimate has exactly one
    source for the life of the process and no request path opens a file. The configured value is an
    optional operator path: unset or empty means the feature is off, and nothing is read.

    Args:
        settings: Validated, frozen settings; `analysis_timing_file` is the one member read here.
        clock: Injected instant source the profile's age is measured against, so a test can pin it.

    Returns:
        The loaded, immutable profile, or `None` when no path is configured or the configured
        document was refused. Every refusal is recorded as one closed reason beside this return, and
        the process keeps running: a bad file degrades the countdown, never the request path.
    """
    configured = settings.analysis_timing_file
    if configured is None:
        # The documented default. No file is opened, so a deployment that never configured a profile
        # cannot be slowed or broken by one.
        return None
    loaded = load_timing_profile(configured, now=clock())
    if loaded.profile is None:
        _TIMING_PROFILE_LOGGER.warning(
            TIMING_PROFILE_REFUSED_EVENT,
            extra={"reason": None if loaded.refusal is None else loaded.refusal.value},
        )
        return None
    _TIMING_PROFILE_LOGGER.info(
        TIMING_PROFILE_LOADED_EVENT,
        extra={"fingerprints": loaded.profile.covered_fingerprints},
    )
    return loaded.profile


def _compose_i5_handlers(
    *, stores: I2I4Stores, catalogue: GoalCatalog, clock: Callable[[], datetime]
) -> Mapping[str, OperationHandler]:
    """Bind the six I5 goal-layer services over one store set, catalogue and clock.

    The mapping is the `i5_handlers` seam X5.05 built, filled with every I5 handler this build
    implements. The two catalogue reads are not here: `list_skill_catalog` and
    `list_goal_templates` answer from the published `CatalogService` rather than through the
    facade, because `GoalCatalog` already projects both documents once at construction — the
    service that would return them is a projection of a projection. `delete_source`, `save_note`
    and `list_notes` are served by the intake and notebook surfaces the I2–I4 catalogues already
    own, so they stay unbound here and are the visible gap `unbound_operations` reports.

    Args:
        stores: The store set both catalogues and every mounted surface read through.
        catalogue: The one loaded reviewed catalogue, so a handler's template or graph read is the
            document the catalogue service published rather than a second parse of the same bytes.
        clock: Injected instant source; no service reads it inside a write transaction.

    Returns:
        One handler per I5 operation this build implements, keyed by its registered name.

    Raises:
        ValueError: If the store set carries no profile or goal store, which is the composition
            defect `_goal_layer_stores` exists to prevent.
    """
    profiles = stores.profiles
    goals = stores.goals
    if profiles is None or goals is None:
        raise ValueError(
            "the I5 handlers need the profile and goal stores; compose them through "
            "_goal_layer_stores rather than over the default store set"
        )
    bindings: dict[str, OperationHandler] = {}
    bindings.update(SkillProfileService(store=profiles, clock=clock).handlers())
    bindings.update(
        GoalService(goals=goals, catalog=catalogue, records=stores.records, clock=clock).handlers()
    )
    bindings.update(
        GoalGapService(
            goals=goals,
            catalog=catalogue,
            profiles=profiles,
            gaps=SqliteGoalGapStore(stores.engine),
            clock=clock,
        ).handlers()
    )
    # One path store for both path services: the current read files the version it derives and the
    # change preview and approval read and write the same family, so two adapters here would be two
    # views of one row set that could disagree about which version is current.
    paths = SqliteSkillPathStore(stores.engine)
    bindings.update(
        LearningPathService(
            goals=goals,
            profiles=profiles,
            catalog=catalogue,
            paths=paths,
            clock=clock,
        ).handlers()
    )
    bindings.update(
        PathProgressService(paths=SqlitePathProgressStore(stores.engine), clock=clock).handlers()
    )
    bindings.update(
        PathChangeService(
            goals=goals,
            profiles=profiles,
            catalog=catalogue,
            paths=paths,
            clock=clock,
        ).handlers()
    )
    return MappingProxyType(bindings)


def _compose_surfaces(
    *, settings: Settings, engine: Engine, clock: Callable[[], datetime]
) -> _MountedSurfaces:
    """Build the engine composition and every surface one application serves.

    Args:
        settings: Validated, frozen settings; nothing secret reaches a surface.
        engine: The application's engine. Building the stores and surfaces over it opens no
            connection.
        clock: Injected instant source every surface stamps writes with.

    Returns:
        The composed surfaces, including the notebook admission service, its one preview
        registry, the one operation-family ledger the mounted routes and the plan runner share, the
        three I5 collaborators and the handler mapping the engine composition binds.

    Raises:
        CompositionError: If live mode is configured without a usable gateway, which the
            composition refuses at construction, or if fixture mode's committed corpus cannot be
            verified and read, which refuses rather than fabricating a source at the first
            preparation.
    """
    gateway = _build_model_gateway(settings)
    # Fixture search mode researches through the committed corpus, so its adapter is built once
    # here and handed to both seams below: the catalogue operation and the mounted notebook
    # surface then answer from the same frozen sources. Live mode reads no corpus, so it composes
    # without one and `compose_i2_i4` keeps its explicit-refusal default.
    fixture_research: PackResearch | None = None
    if resolve_pack_search_mode(settings.search_mode.value) is PackSearchMode.FIXTURE:
        fixture_research = build_fixture_research()
    # One store set, one catalogue, one handler mapping: the I2-I4 surfaces, the I5 handlers and
    # the two published I5 surfaces all read the same adapters and the same loaded document.
    stores = _goal_layer_stores(engine, clock=clock)
    catalogue = load_goal_catalog()
    i5_handlers = _compose_i5_handlers(stores=stores, catalogue=catalogue, clock=clock)
    bound = compose_i2_i4(
        settings=settings,
        engine=engine,
        gateway=gateway,
        clock=clock,
        new_run_id=new_run_id,
        fixture_research=fixture_research,
        i5_handlers=i5_handlers,
        goal_catalog=catalogue,
        stores=stores,
    )
    operations = bound.composition.operation_ledger
    runner = bound.composition.build_operation_runner(repository=stores.runs, clock=clock)
    admission = build_notebook_admission_service(
        store=stores.records,
        ingestion=SourceIngestionService(store=stores.records, committer=SqliteCommitter(engine)),
        index=stores.passages,
        new_run_id=new_run_id,
    )
    return _MountedSurfaces(
        plan=_PlanSurface(stores=stores, gateway=gateway, runner=runner, clock=clock),
        notebook=_NotebookSurface(
            stores=stores,
            clock=clock,
            limits=bound.composition.limits,
            operations=operations,
            search_api_key=settings.search_api_key,
            fixture_research=fixture_research,
        ),
        notebook_admission=admission,
        session=_SessionSurface(
            stores=stores,
            gateway=gateway,
            clock=clock,
            limits=bound.composition.limits,
            operations=operations,
        ),
        assessment=_AssessmentSurface(stores=stores, gateway=gateway, clock=clock),
        readiness=_ReadinessSurface(stores=stores, clock=clock),
        export=_ExportSurface(stores=stores, clock=clock, operations=operations),
        deletion=_DeletionSurface(stores=stores, clock=clock),
        # Both I5 surfaces dispatch through the composition's one facade, so an operation the
        # routes call is the operation the catalogue bound rather than a service a route reached.
        profile=ProfileSurface(facade=bound.composition.facade),
        goal=GoalSurface(
            facade=bound.composition.facade,
            # The US-14 read is not a catalogue operation: it folds the same path-progress store
            # `get_progress` reads and the journey's stored skill states, so both members of
            # `PathProgressResult` come from one store rather than two that could disagree.
            progress=ProgressReportService(
                paths=SqlitePathProgressStore(engine),
                skills=SqliteProjectionStore(engine),
            ),
        ),
        catalog=CatalogService(seed=catalogue.seed, goal_catalog=catalogue),
        goal_catalog=catalogue,
        i5_handlers=i5_handlers,
        # The meta route dispatches `describe_contracts` through this same facade, so the
        # application builds one facade rather than a second one that missed the I5 binding.
        facade=bound.composition.facade,
        operations=operations,
        # Only a live deployment publishes a gateway here. Fixture mode keeps the per-request
        # task-pinned scripted adapters, which read the reviewed catalog and must not be built
        # before the database is migrated.
        analysis_gateway=gateway if settings.llm_mode is LlmMode.LIVE else None,
        # The optional estimate table is read once here, at composition, and never per request.
        analysis_timing_profile=_load_analysis_timing_profile(settings, clock=clock),
    )


def create_app(settings: Settings) -> FastAPI:
    """Build the HTTP application for one validated configuration.

    Args:
        settings: Validated, frozen settings. They are read here, not stored, and only the derived
            non-secret mode and environment name are handed to the meta route. The one value the
            application keeps is the database engine built from `settings.db_path`.

    Returns:
        A configured application with the strict security headers, the request-ID and access-log
        middleware, the failure-envelope handlers, the liveness and meta routes, the four
        authentication routes, the four journey routes, the four authenticated input routes — whose
        audit record is delivered under the default logging configuration — the three analysis and
        two review routes, and the thirty I2–I4 routes: five plan, seven notebook, six session,
        four assessment, two readiness, two export and two deletion operations. The I5 goal-layer
        surface is mounted beside them in the same unconditional way: two profile routes, eight
        journey-bound goal, gap, path and progress routes, and two reviewed-catalogue reads. The
        ten storage-backed surfaces and the catalogue service behind those routes, plus the one I5
        handler mapping and the one loaded goal catalogue, are published on `app.state` beside the
        engine. Building it opens no database connection, creates no telemetry file or directory and
        makes no external call; the lifespan it carries records the committed reviewed catalog and
        the reviewed graph and template documents once when the process starts serving, and skips
        that write on an unmigrated database. The one file it may read is the optional analysis
        timing profile, and only when `ROLEWARD_ANALYSIS_TIMING_PATH` names one: it is read once at
        this point so the estimate has a single source, nothing is created or written, and a
        document it cannot use is recorded as one closed reason instead of stopping the process.

    Raises:
        MissingFixtureError: If the packaged prompt manifest is absent. That is a broken build, and
            failing at startup is what keeps `/api/v1/meta` from reporting a version nothing
            verified.
        pydantic.ValidationError: If the prompt manifest does not satisfy its contract.
    """
    # Validate the prompt asset index once: a broken set fails the process, not a request.
    prompt_manifest = load_prompt_manifest()
    build_id = build_identifier()
    # Building the engine opens no connection and creates no file; the lifespan's catalog seed is
    # the first statement the process runs. Holding it on the application is what lets one lifespan
    # dispose it.
    engine = create_sqlite_engine(settings.db_path)
    # The ten storage-backed surfaces and the three I5 collaborators are composed before the
    # application exists, so the lifespan can seed the one loaded catalogue this build serves and
    # any composition defect fails before a process starts accepting requests.
    surfaces = _compose_surfaces(settings=settings, engine=engine, clock=_utc_now)
    application = _PublishingApplication(
        title="Roleward API",
        version=build_id,
        description=(
            "Job-specific, source-grounded learning workspace API. "
            "Errors use the documented failure envelope, never a traceback."
        ),
        docs_url=None,
        redoc_url=None,
        debug=False,
        lifespan=_build_lifespan(
            engine,
            settings.db_path,
            surfaces.goal_catalog,
            settings=settings,
            gateway=surfaces.analysis_gateway,
        ),
    )
    application.state.engine = engine
    # One throttle per application: every request to this app shares the counters, and a caller that
    # built settings with different bounds (or a test) gets exactly the throttle those settings ask
    # for. It holds no secret, so no credential becomes reachable from request handling.
    application.state.sign_in_throttle = SignInThrottle.from_settings(settings)
    # The sink is selected from the closed mode and holds only the directory it may write under. The
    # `off` default installs a sink that discards every record, so this adds no file, directory or
    # log line to a default deployment.
    application.state.telemetry_sink = build_sink(settings.telemetry_mode, settings.storage_path)
    # The middleware stack is installed before the handlers so registration order stays visible in
    # one place; Starlette builds it on first use.
    add_http_middleware(application)
    register_error_handlers(application)
    # The input audit record is an INFO event on its own logger, which the default root level would
    # discard. This sets that one logger's level and, when the process configured no logging at all,
    # gives it the handler that delivers it; no root level changes and no other logger starts
    # emitting, so building the application adds no unrelated log volume.
    inputs.configure_audit_delivery()
    # The ten storage-backed surfaces are published before any router that resolves one is
    # included, so an accessor can never find the application half-composed. Each is a structural
    # implementation of its service module's protocol, and building one opens no connection. The I5
    # surfaces and the handler mapping come from the same composition above, so their routes
    # dispatch the handlers this application bound rather than a second wiring built for a route.
    # The one ledger the mounted routes admit against is published beside the surfaces, so a test
    # or an operator can read the family counters without reaching a private collaborator.
    application.state.operation_ledger = surfaces.operations
    setattr(application.state, ANALYSIS_GATEWAY_ATTRIBUTE, surfaces.analysis_gateway)
    # One immutable estimate table, or `None`, composed from settings before the first request. A
    # status route reads it from here, so no request opens the configured file and no refusal can
    # surface as a request-time error.
    setattr(
        application.state,
        ANALYSIS_TIMING_PROFILE_ATTRIBUTE,
        surfaces.analysis_timing_profile,
    )
    setattr(application.state, PLAN_SURFACE_ATTRIBUTE, surfaces.plan)
    setattr(application.state, NOTEBOOK_SURFACE_ATTRIBUTE, surfaces.notebook)
    setattr(application.state, NOTEBOOK_ADMISSION_ATTRIBUTE, surfaces.notebook_admission)
    setattr(application.state, SESSION_SURFACE_ATTRIBUTE, surfaces.session)
    setattr(application.state, ASSESSMENT_SURFACE_ATTRIBUTE, surfaces.assessment)
    setattr(application.state, READINESS_SURFACE_ATTRIBUTE, surfaces.readiness)
    setattr(application.state, EXPORT_SURFACE_ATTRIBUTE, surfaces.export)
    setattr(application.state, DELETION_SURFACE_ATTRIBUTE, surfaces.deletion)
    setattr(application.state, PROFILE_SURFACE_ATTRIBUTE, surfaces.profile)
    setattr(application.state, GOAL_SURFACE_ATTRIBUTE, surfaces.goal)
    setattr(application.state, CATALOG_SERVICE_ATTRIBUTE, surfaces.catalog)
    application.include_router(health.router)
    application.include_router(auth.router)
    # The journey router is imported and mounted directly, so `routes/__init__.py` keeps listing
    # only the modules it documented before H2 and no package-level re-export has to change.
    application.include_router(journeys.router)
    # The input router is mounted unconditionally, not behind `settings.is_dev`: its four routes
    # resolve the principal and the journey scope through the same session and CSRF dependencies
    # the journey routes use, so every environment serves them scoped and no environment serves an
    # unscoped variant. It is included after the journey router, whose `/journeys/{journey_id}`
    # pattern cannot match a path of the input collection's depth.
    application.include_router(inputs.router)
    # The analysis and review routers are mounted the same unconditional way, and after the journey
    # router for the same reason: their paths are deeper than `/journeys/{journey_id}`, so the one
    # journey pattern cannot shadow them. Both resolve the principal, the CSRF token and the
    # journey scope through the session and the path before any data access, so no environment
    # serves them unscoped and none gains a dev-only variant. Mounting reaches no provider: the
    # analysis service resolves its gateway through the router's own dependency, which is the
    # committed scripted adapter.
    application.include_router(analysis.router)
    application.include_router(review.router)
    # The additive analysis-operation router is mounted unconditionally beside them and after the
    # journey router, for the same two reasons: its paths are deeper than `/journeys/{journey_id}`
    # so the one journey pattern cannot shadow them, and it resolves the principal, the CSRF token
    # and the journey scope through the session and the path before any data access. Its paths
    # (`analysis-operations`, `analysis-operations/{run_id}`) share no segment with the
    # synchronous `analyses` paths, so neither router can answer the other's request and the old
    # contract is untouched. Mounting reaches no provider: the admission boundary this router
    # builds holds no gateway at all.
    application.include_router(analysis_operations.router)
    # The I2–I4 routers are mounted after the deeper journey-bound patterns and each is included
    # exactly once. Their paths are deeper than `/journeys/{journey_id}`, so neither the journey
    # router nor another version of these patterns can shadow them. The notebook preview routes are
    # served by the one admission service this application published, whose preview registry is
    # process-local and therefore must not be built per request.
    application.include_router(plans.router)
    application.include_router(notebook.router)
    application.include_router(sessions.router)
    application.include_router(assessment.router)
    application.include_router(readiness.router)
    application.include_router(export.router)
    application.include_router(deletion.router)
    # The I5 goal-layer routers are included exactly once, after `deletion.router` and after every
    # deeper journey-bound pattern above. Their paths are deeper than `/journeys/{journey_id}`, so
    # the journey router's single-segment pattern cannot shadow them, and the catalogue and profile
    # reads sit at `/api/v1` depth beside the collection they belong to rather than under it. Each
    # resolves its surface through the attribute published above, so a route can never reach a
    # half-composed application. The two notes paths are served by the one `notebook.router`
    # mounted above and gain no second router here.
    application.include_router(profile.router)
    application.include_router(goal.router)
    application.include_router(catalog.router)
    # The dev fixture routes are registered only in the `dev` environment, so elsewhere the paths
    # do not exist at all: the unknown-route handler answers with the same NOT_FOUND failure
    # envelope as any other missing resource, and nothing in the document hints at them.
    if settings.is_dev:
        application.include_router(dev_fixtures.router)
    application.include_router(
        meta.build_router(
            MetaContext(
                facade=surfaces.facade,
                scope=DEV_SCOPE,
                environment=settings.env,
                mode=settings.llm_mode,
                prompt_manifest_version=prompt_manifest.manifest_version,
                build_id=build_id,
            )
        )
    )
    return application
