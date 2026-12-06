"""Mounted analysis routes: start, persisted status, the gaps and the requirements detail.

The four journey-scoped paths under `/api/v1/journeys` are served by the composed analysis service
I1.25 built and registered by I1.30. This module owns the transport only: no policy, no store call
of its own and no second dispatch path.

* **`POST /{journey_id}/analyses`** starts one analyst extraction over a saved input. It requires
  an `Idempotency-Key`, so a retried start replays the first attempt's receipt instead of running
  the analysis again, and the same key with a different request under the same operation is the
  existing `IDEMPOTENCY_CONFLICT`. The body is a kind selection and a snapshot identifier — never
  text — so no submitted content can become analysis input.
* **`GET /{journey_id}/analyses/{run_id}/status`** reads the persisted operation status of one
  run. It is the "analysis progress" read a client polls after a start, after a restart or while
  another request is still working.
* **`GET /{journey_id}/analyses/{run_id}/gaps`** reads the committed gap analysis of one run: every
  finding with its priority, depth, basis, rationale, uncertainty, mapping edge, claim and source
  refs, transfer scope and exact verified spans. It returns the document the run stored and never
  recomputes the policy.
* **`GET /{journey_id}/analyses/{run_id}/requirements`** reads the authorized job-analysis result:
  every requirement with its exact verified span, priority, explicit-or-inferred basis and the
  uncertainty the posting leaves open. A candidate run, a run that has not committed its result or
  a run that is not a job analysis is refused by the service's own typed `INVALID_DOCUMENT`.

Scope is resolved from the session before anything else
------------------------------------------------------
Every route depends on `journey_scope`, which reads the authenticated principal from the session
cookie (and, for an unsafe method, checks `X-CSRF-Token`) through H1's `principal_scope` dependency
and then binds the path's journey to that owner. That dependency is reused from the input routes
rather than re-spelled here, so the API has one construction of a path-to-scope binding. No body
field can name an owner or a journey: the start model refuses unknown keys, and the scope comes
only from the session and the path. Every read and write then filters on that scope inside its SQL
statement, so a foreign journey, a foreign run and an unknown identifier are one `NOT_FOUND` body,
status and headers (D-06/T22).

Start persists before it calls a model
--------------------------------------
The analysis service pins the run and its input versions in SQLite before the model gateway is
reached, and only a committed analysis is ever handed back. The start route therefore returns a
receipt — the run identifier, the operation, the run status and the exact input version the run
pinned — and never a document that is still being written. The analysis itself is read from the
detail route, and its progress from the status route.

The worker runs in the threadpool
---------------------------------
An analysis hashes source text, writes several short transactions and runs the repository's
extraction path; a live deployment also waits on the provider. `run_in_threadpool` keeps that work
off the event loop, so one slow attempt cannot stall the process: a concurrent status request is
served from the persisted pins while the worker is still busy. This is the established pattern the
input routes use for their commit path; there is no background queue and no thread started by this
module.

The status document is the persisted one
----------------------------------------
`AnalysisRunStatusDocument` carries identifiers, versions, counts, a closed error code and a
`result_available` flag — never job or CV text, a prompt, a provider message or the result
document itself. The result is the one text-bearing document of an analysis, so it is read only
from the requirements detail route; the flag says whether that read can succeed. A run whose work
has not committed a result is stored as `needs_input`: the row states that the attempt is not
finished, and its stage, checkpoint count and `resumable` flag say what remains. The closed engine
vocabulary has no `running` member, so this route reports the persisted status rather than
inventing a second one. A failed run keeps its pinned inputs, its closed code and its resumability,
which is what lets a retry start again under the same idempotency key.

The detail shows exactly what the source supports
-------------------------------------------------
A requirement's spans are zero-based Unicode offsets with an exclusive end into the pinned
snapshot, and each excerpt is the stored text's own slice, proved by the extraction runner before
the requirement was committed. An inferred requirement carries no span, an explicit basis note and
the uncertainty the posting leaves open; the result document states both labels, so a reader never
has to guess whether a claim was documented or inferred.

Bounded bodies and typed refusals
---------------------------------
The start body is a small JSON document naming one of the three analyses and the input it reads,
capped at a small byte ceiling and read after the session, the CSRF check and the journey's
ownership are resolved. A body over the cap is `PAYLOAD_TOO_LARGE` (413), a wrong declared media
type is `UNSUPPORTED_MEDIA_TYPE` (415) and a body that does not satisfy the model is
`INVALID_DOCUMENT` (422), all rendered by the one central error mapper. A scope refusal runs before
the media-type check and before a byte of the body is read, which is what makes a foreign journey
answer `NOT_FOUND` for every body alike.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from contextlib import aclosing
from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated, Final, Literal, Self, cast

from fastapi import APIRouter, Depends, Request, Response, status
from pydantic import Field, ValidationError, model_validator
from sqlalchemy import Engine
from starlette.concurrency import run_in_threadpool

from roleward.adapters.persistence.sqlite.analysis_runs import SqliteAnalysisRuns
from roleward.adapters.persistence.sqlite.knowledge_catalog import SqliteKnowledgeCatalog
from roleward.adapters.persistence.sqlite.store import SqliteRecordStore
from roleward.adapters.topic_fixtures import FixtureTopicAcquisition
from roleward.api.analysis import (
    ANALYSIS_GATEWAY_ATTRIBUTE,
    AnalyseCandidateResult,
    AnalyseGapsResult,
    AnalyseJobResult,
    AnalyseSnapshotPayload,
    AnalysisRunStatusDocument,
    AnalysisService,
    build_analysis_service,
    fixture_gateway,
)
from roleward.api.auth import application_engine
from roleward.api.errors import INVALID_REQUEST_MESSAGE, FailureEnvelope
from roleward.api.routes.auth import CACHE_CONTROL_HEADER, NO_STORE
from roleward.api.routes.inputs import journey_scope
from roleward.api.routes.journeys import IdempotencyKeyHeader
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.enums import ErrorCode, OperationStatus
from roleward.engine.contracts.envelope import OperationResult
from roleward.engine.contracts.ids import JourneyId, RunId, SourceId
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.model_gateway import ModelGateway
from roleward.engine.ports.store import RecordStore
from roleward.engine.ports.topic_research import TopicAcquisition
from roleward.engine.runtime.errors import ErrorDetails, ValidationFailure
from roleward.engine.runtime.extraction import ExtractionLimits
from roleward.engine.runtime.facade import SAFE_FIELD_PATTERN
from roleward.engine.runtime.ingestion import mint_run_id

#: Prefix every analysis route carries. It is a path fragment of the journey collection rather than
#: a second `/api/v1` root, so the published document has one spelling of the journey resource.
ROUTER_PREFIX: Final[str] = "/api/v1/journeys"

#: Tag the four analysis routes share in the OpenAPI document.
ROUTER_TAG: Final[str] = "analysis"

#: Media type an analysis start must declare.
JSON_MEDIA_TYPE: Final[str] = "application/json"

#: Name of the request header carrying the declared media type, read only to refuse early.
CONTENT_TYPE_HEADER: Final[str] = "Content-Type"

#: Name of the request header carrying the declared body size, used for the pre-check.
CONTENT_LENGTH_HEADER: Final[str] = "Content-Length"

#: Largest analysis start body the transport reads.
#:
#: The whole document is an operation selector and one `source:<uuid7>` value — under 100 bytes
#: before formatting — so 4 KiB covers the JSON envelope, ordinary escaping and whitespace with
#: room to spare while keeping the read bounded. It is deliberately far below the private-text
#: ceiling: a start request cannot carry source text at all.
MAX_START_BODY_BYTES: Final[int] = 4 * 1024

#: Status a start answers with. A run row was pinned (or its stored receipt replayed), so the
#: receipt names a durable resource the client can poll.
CREATED_STATUS: Final[int] = status.HTTP_201_CREATED

#: Safe message the start route carries when the request declared another media type.
START_MEDIA_TYPE_MESSAGE: Final[str] = (
    "an analysis start must be submitted as application/json; the request declared another media "
    "type"
)

#: Safe message the start route carries when the body is over its cap; it names the ceiling only.
START_OVERSIZE_MESSAGE: Final[str] = (
    f"the analysis start request is larger than the {MAX_START_BODY_BYTES}-byte body limit; "
    "shorten it and submit again"
)

#: Description of the 401 every analysis route documents.
UNAUTHENTICATED_RESPONSE_DESCRIPTION: Final[str] = (
    "No valid session was presented, in the standard failure envelope."
)

#: Description of the 403 the start route documents.
CSRF_RESPONSE_DESCRIPTION: Final[str] = (
    "The X-CSRF-Token header did not match the session; the session stays valid."
)

#: Description of the 404 every analysis route documents.
NOT_FOUND_RESPONSE_DESCRIPTION: Final[str] = (
    "No journey or analysis run with that identifier is visible to the caller. An identifier of "
    "another account or journey and an unknown identifier are answered identically."
)

#: Description of the 409 a start documents.
CONFLICT_RESPONSE_DESCRIPTION: Final[str] = (
    "The idempotency key already committed a different request for this operation; nothing was "
    "written."
)

#: Description of the 413 the start route documents.
CONTENT_TOO_LARGE_RESPONSE_DESCRIPTION: Final[str] = (
    "The request body exceeded its byte cap and was refused without reading further, so the "
    "`PAYLOAD_TOO_LARGE` code is answered in the shared failure envelope; nothing was written."
)

#: Description of the 415 the start route documents.
UNSUPPORTED_MEDIA_TYPE_RESPONSE_DESCRIPTION: Final[str] = (
    "The request declared a media type this route does not accept, so its body was not read; the "
    "`UNSUPPORTED_MEDIA_TYPE` code is answered in the shared failure envelope and nothing was "
    "written."
)

#: Description of the 422 the start route documents.
REJECTED_START_RESPONSE_DESCRIPTION: Final[str] = (
    "The body, path or header does not satisfy the analysis contract, or a stored document was "
    "refused by a validation gate; nothing was written."
)

#: Description of the 422 the status and detail routes document.
REJECTED_READ_RESPONSE_DESCRIPTION: Final[str] = (
    "The path does not satisfy the identifier grammar, the run is not a completed analysis of the "
    "operation this route reads, or a stored document no longer decodes; the URL and query never "
    "carry source text."
)

#: Description of the 429 the start route documents.
BUDGET_RESPONSE_DESCRIPTION: Final[str] = (
    "The pinned fixture budget cannot serve the attempt, so the run was refused before any model "
    "call and its closed `BUDGET_EXCEEDED` code stays readable from the status route."
)

#: Description of the 502 the start route documents.
MODEL_OUTPUT_RESPONSE_DESCRIPTION: Final[str] = (
    "The scripted response and its single permitted repair both failed validation. The failed run "
    "keeps its pinned inputs and its closed `INVALID_MODEL_OUTPUT` code, and a retry opens a fresh "
    "run under the same key."
)

#: Description of the 503 the start route documents.
PROVIDER_RESPONSE_DESCRIPTION: Final[str] = (
    "The fixture gateway could not answer within the pinned attempt. The failed run keeps its "
    "pinned inputs and a retry can start again."
)

#: Description of the 422 the requirements route documents when the run holds another result.
WRONG_ANALYSIS_RESPONSE_DESCRIPTION: Final[str] = (
    "The run exists in the caller's scope but is not a completed job analysis, so its result is "
    "not a requirements document; no content is returned."
)

#: Description of the 422 the gaps route documents when the run holds another result.
WRONG_GAPS_RESPONSE_DESCRIPTION: Final[str] = (
    "The run exists in the caller's scope but is not a committed gap analysis, so its result is "
    "not a findings document; no content is returned, and the policy is not run again."
)

#: One non-blank response string.
NonBlankText = Annotated[str, Field(min_length=1)]

router = APIRouter(prefix=ROUTER_PREFIX, tags=[ROUTER_TAG])


class AnalysisKind(StrEnum):
    """Which analysis one start request asks for, in transport vocabulary.

    The values are the client-facing choice, not the engine's operation names: the route owns the
    one mapping onto the registered operations, so a client is not required to know the facade
    catalogue and a renamed operation would not silently change the wire contract.

    Attributes:
        JOB: Requirements extraction over a saved job snapshot.
        CANDIDATE: Claim and experience extraction over a saved CV snapshot.
        GAPS: Gap classification over one completed job and one completed candidate analysis.
    """

    JOB = "job"  # Requirements extraction, routed to `analyse_job`.
    CANDIDATE = "candidate"  # Proposal extraction, routed to `analyse_candidate`.
    GAPS = "gaps"  # Gap classification, composed from two runs and routed to `analyse_gaps`.


class AnalysisStartRequest(StrictModel):
    """One analysis start: what to extract and the saved input it reads.

    The model carries no owner, journey, text or replay-key field. The scope is resolved from the
    session and the path, the text is read from the store inside that scope, and the key comes from
    the `Idempotency-Key` header, so a body cannot choose whose document is analysed or supply a
    document the store does not hold. `StrictModel` refuses every unknown key, including one that
    tries to carry source text.

    The kind selects which input members a start states, and the model refuses a mixture: a
    snapshot start names the snapshot it analyses, while a gap start names the two completed runs
    it reads, so a run identifier is never guessed from a snapshot or the other way round.

    Attributes:
        kind: Analysis the caller asks for, `job`, `candidate` or `gaps`.
        source_id: Saved snapshot to analyse, for `job` and `candidate`.
        job_run_id: Completed job analysis whose requirement records a gap analysis pins, for
            `gaps`.
        candidate_run_id: Completed candidate analysis whose claim records a gap analysis pins, for
            `gaps`.
    """

    kind: AnalysisKind
    source_id: SourceId | None = None
    job_run_id: RunId | None = None
    candidate_run_id: RunId | None = None

    @model_validator(mode="after")
    def _kind_selects_the_input_members(self) -> Self:
        """Require exactly the input members the chosen kind reads.

        Returns:
            The validated start document unchanged.

        Raises:
            ValueError: If a snapshot start names a run, if a gap start names a snapshot or omits
                either run, or if a gap start names one run twice. Each case would make the start
                read an input the caller did not choose, so it is a request defect rather than a
                learner outcome.
        """
        if self.kind is AnalysisKind.GAPS:
            if self.source_id is not None:
                raise ValueError(
                    "a gap analysis start reads two completed runs, so it names no snapshot; the "
                    "snapshots are pinned by the runs it names."
                )
            if self.job_run_id is None or self.candidate_run_id is None:
                raise ValueError(
                    "a gap analysis start names the completed job run and the completed "
                    "candidate run it reads; neither is guessed from the other."
                )
            if self.job_run_id == self.candidate_run_id:
                raise ValueError(
                    "a gap analysis start names two different runs; one run cannot supply both "
                    "the job and the candidate side of the analysis."
                )
            return self
        if self.job_run_id is not None or self.candidate_run_id is not None:
            raise ValueError(
                "a job or candidate start reads one snapshot, so it names no run; a gap analysis "
                "is started with the gaps kind instead."
            )
        if self.source_id is None:
            raise ValueError(
                "a job or candidate start names the saved snapshot it analyses; there is no "
                "default document."
            )
        return self


#: OpenAPI request body of the analysis start route, drawn from the model the route validates.
#:
#: The body is read by hand rather than declared as a parameter, because the journey guard and the
#: media-type refusal both have to run before a byte of it is read. The document states it here,
#: from the same model the route parses, so the published schema cannot drift from the validated
#: one: four members, no owner, journey or text, and the replay key in the header. Which input
#: member a start states is enforced by the model's own kind rule rather than by the schema.
START_REQUEST_BODY: Final[dict[str, object]] = {
    "required": True,
    "description": (
        "Which analysis to start and the saved input it reads: the snapshot for a `job` or "
        "`candidate` start, or the completed job and candidate runs for a `gaps` start. The replay "
        "key travels in the `Idempotency-Key` header, and no member names an owner, a journey or "
        "source text."
    ),
    "content": {JSON_MEDIA_TYPE: {"schema": AnalysisStartRequest.model_json_schema()}},
}


class AnalysisStartReceipt(StrictModel):
    """What one successful start committed, without the analysis document itself.

    A job or candidate start pins one snapshot and reports it; a gap start pins the two completed
    runs it read and reports those identifiers instead, because it pins no snapshot of its own.
    Exactly one of the two shapes is filled, and a member that does not apply is absent rather than
    invented.

    Attributes:
        source_id: Snapshot a job or candidate run pinned, or `None` for a gap start.
        source_version: Exact snapshot version such a run read and recorded, or `None` for a gap
            start.
        job_run_id: Completed job analysis a gap start read, or `None` for a snapshot start.
        candidate_run_id: Completed candidate analysis a gap start read, or `None` for a snapshot
            start.
        replayed: True when the response is the stored receipt of an earlier attempt with the same
            key and request rather than a newly computed analysis.
    """

    source_id: SourceId | None = None
    source_version: Annotated[int, Field(ge=1)] | None = None
    job_run_id: RunId | None = None
    candidate_run_id: RunId | None = None
    replayed: bool


class AnalysisStartEnvelope(StrictModel):
    """Success envelope of an analysis start.

    Attributes:
        operation: Registered operation that produced the run, for example `analyse_job`.
        run_id: Durable run identifier the status and detail routes address.
        status: Always `complete`; a start that fails answers the shared failure envelope, and a
            run that is not finished is read from the status route instead.
        result: The pinned input version and whether this was a replay.
    """

    operation: NonBlankText
    run_id: RunId
    status: Literal[OperationStatus.COMPLETE] = OperationStatus.COMPLETE
    result: AnalysisStartReceipt


class AnalysisStatusEnvelope(StrictModel):
    """Success envelope of one persisted analysis status read.

    The envelope's `status` reports that the read completed; the run's own state is
    `result.status`, which may be `needs_input`, `failed`, `complete` or `partial`.

    Attributes:
        status: Always `complete`; a read that cannot be answered is the shared failure envelope.
        result: The typed persisted run document.
    """

    status: Literal[OperationStatus.COMPLETE] = OperationStatus.COMPLETE
    result: AnalysisRunStatusDocument


class RequirementDetailEnvelope(StrictModel):
    """Success envelope of one requirements detail read.

    Attributes:
        status: Always `complete`; a refused read answers the shared failure envelope instead.
        result: The committed job analysis, with its exact spans and provenance.
    """

    status: Literal[OperationStatus.COMPLETE] = OperationStatus.COMPLETE
    result: AnalyseJobResult


class GapFindingsEnvelope(StrictModel):
    """Success envelope of one committed gap analysis read.

    Attributes:
        status: Always `complete`; a refused read answers the shared failure envelope instead.
        result: The stored gap analysis, with every finding's lineages, spans and recommendation.
    """

    status: Literal[OperationStatus.COMPLETE] = OperationStatus.COMPLETE
    result: AnalyseGapsResult


def analysis_record_store(
    engine: Annotated[Engine, Depends(application_engine)],
) -> RecordStore:
    """Provide one scope-filtered record store per request.

    Args:
        engine: The application's engine, resolved by `application_engine`.

    Returns:
        The SQLite store over that engine. It wraps the shared pool and owns no connection, so
        building one per request opens no file before a statement runs.
    """
    return SqliteRecordStore(engine)


def analysis_gateway(
    request: Request,
    engine: Annotated[Engine, Depends(application_engine)],
) -> ModelGateway:
    """Provide the model gateway an analysis request calls.

    A live deployment publishes the composed live gateway on the application, and this dependency
    returns it: the three analyses then reach the provider through the same adapter, prompt tree and
    spend ledger the other live surfaces use. A fixture deployment publishes `None` and keeps the
    committed scripted adapters, which pin one prompt version per task tree: the two analyst
    extractions at the analyst version with the catalog-membership rule, and the Gap Analyst at its
    own version with the composer's rule, so a proposed skill and a proposed classification are both
    proved against the reviewed catalog inside the attempt's single bounded repair.

    The fixture composition is built per request over this request's reviewed catalog rather than
    once at start-up, because reading the catalog needs a migrated database and building the
    application must not.

    Args:
        request: Current request; its application holds the composed live gateway or `None`.
        engine: The application's engine, resolved by `application_engine`.

    Returns:
        The composed live gateway when the deployment is live, otherwise the committed scripted
        adapters over this request's reviewed catalog. A test overrides this dependency to inject a
        recording or refusing gateway; the routes never construct one themselves, so a replacement
        needs no route change.
    """
    live: ModelGateway | None = getattr(request.app.state, ANALYSIS_GATEWAY_ATTRIBUTE, None)
    if live is not None:
        return live
    return fixture_gateway(SqliteKnowledgeCatalog(engine))


def analysis_limits(request: Request) -> ExtractionLimits | None:
    """Provide the extraction budget the configured mode spends.

    A fixture deployment keeps the small committed budget, which is what makes its scripted runs
    cheap and its pinned receipts reproducible. A live deployment spends the Engine Spec §4.4
    ceilings instead: the reasoning model bills its reasoning channel against the same completion
    budget, so a 1,000-token completion leaves the visible answer empty and the provider stops with
    `length`. The budget is read from the same published gateway that selects the mode, so a
    deployment cannot ask for live prices under a fixture budget.

    Args:
        request: Current request; its application holds the composed live gateway or `None`.

    Returns:
        The live ceilings in live mode, or `None` so the service keeps the fixture budget.
    """
    live: ModelGateway | None = getattr(request.app.state, ANALYSIS_GATEWAY_ATTRIBUTE, None)
    return ExtractionLimits() if live is not None else None


def analysis_acquisition() -> TopicAcquisition:
    """Provide the passage acquisition port an analysis request may resolve.

    Returns:
        The frozen fixture corpus. It opens no socket and is only reached by research operations,
        not by the two analyst extractions these routes start.
    """
    return FixtureTopicAcquisition()


def analysis_run_ids() -> Callable[[], RunId]:
    """Provide the source of facade run identifiers for one request.

    Returns:
        The injected identifier authority. The service calls it once per executed operation, so the
        dependency returns the callable rather than a minted value.
    """
    return mint_run_id


def analysis_clock() -> Callable[[], datetime]:
    """Provide the clock every persisted run instant is read from.

    Returns:
        The current UTC instant reader. It is a callable for the same reason the identifier source
        is: the service reads it at each step of the run, never once per request.
    """
    return _utc_now


def analysis_service(
    engine: Annotated[Engine, Depends(application_engine)],
    gateway: Annotated[ModelGateway, Depends(analysis_gateway)],
    acquisition: Annotated[TopicAcquisition, Depends(analysis_acquisition)],
    new_run_id: Annotated[Callable[[], RunId], Depends(analysis_run_ids)],
    clock: Annotated[Callable[[], datetime], Depends(analysis_clock)],
    limits: Annotated[ExtractionLimits | None, Depends(analysis_limits)],
) -> AnalysisService:
    """Compose one analysis service per request over the application's engine and ports.

    Args:
        engine: The application's engine; run, record and catalog statements borrow its pool.
        gateway: Model gateway, resolved by `analysis_gateway`.
        acquisition: Passage acquisition port, resolved by `analysis_acquisition`.
        new_run_id: Source of facade run identifiers, resolved by `analysis_run_ids`.
        clock: Source of every recorded instant, resolved by `analysis_clock`.
        limits: Extraction budget for this deployment, resolved by `analysis_limits`.

    Returns:
        The composed service. Constructing it opens no connection, contacts no host and calls no
        model, so a request refused for a missing session never creates a database file.
    """
    store = SqliteRecordStore(engine)
    return build_analysis_service(
        store=store,
        runs=SqliteAnalysisRuns(engine),
        catalog=SqliteKnowledgeCatalog(engine),
        new_run_id=new_run_id,
        clock=clock,
        acquisition=acquisition,
        gateway=gateway,
        limits=limits,
    )


@router.post(
    "/{journey_id}/analyses",
    response_model=AnalysisStartEnvelope,
    status_code=CREATED_STATUS,
    operation_id="startJourneyAnalysis",
    summary="Start one requirements, candidate or gap analysis",
    description=(
        "Start one bounded fixture analysis over a saved input: requirements extraction for a job "
        "snapshot, claim extraction for a CV snapshot, or gap classification over one completed "
        "job analysis and one completed candidate analysis. The request must carry an "
        "Idempotency-Key; a repeat with the same key and request returns the first attempt's "
        "receipt without running the analysis again, and the same key with a different request "
        "under the same operation is a 409. The answer names the durable run and the exact input "
        "it pinned — the snapshot version for a job or candidate start, the two completed runs for "
        "a gap start; the analysis itself is read from the detail route and its progress from the "
        "status route."
    ),
    responses={
        401: {"model": FailureEnvelope, "description": UNAUTHENTICATED_RESPONSE_DESCRIPTION},
        403: {"model": FailureEnvelope, "description": CSRF_RESPONSE_DESCRIPTION},
        404: {"model": FailureEnvelope, "description": NOT_FOUND_RESPONSE_DESCRIPTION},
        409: {"model": FailureEnvelope, "description": CONFLICT_RESPONSE_DESCRIPTION},
        413: {"model": FailureEnvelope, "description": CONTENT_TOO_LARGE_RESPONSE_DESCRIPTION},
        415: {"model": FailureEnvelope, "description": UNSUPPORTED_MEDIA_TYPE_RESPONSE_DESCRIPTION},
        422: {"model": FailureEnvelope, "description": REJECTED_START_RESPONSE_DESCRIPTION},
        429: {"model": FailureEnvelope, "description": BUDGET_RESPONSE_DESCRIPTION},
        502: {"model": FailureEnvelope, "description": MODEL_OUTPUT_RESPONSE_DESCRIPTION},
        503: {"model": FailureEnvelope, "description": PROVIDER_RESPONSE_DESCRIPTION},
    },
    openapi_extra={"requestBody": START_REQUEST_BODY},
)
async def start_journey_analysis(
    request: Request,
    response: Response,
    scope: Annotated[Scope, Depends(journey_scope)],
    idempotency_key: IdempotencyKeyHeader,
    store: Annotated[RecordStore, Depends(analysis_record_store)],
    service: Annotated[AnalysisService, Depends(analysis_service)],
) -> AnalysisStartEnvelope:
    """Start one analysis for the authenticated owner's journey.

    The journey's ownership is proved first, then the body is read here — one bounded chunk at a
    time — and the service call runs in the threadpool because it pins the run, hashes source text
    and calls the model gateway synchronously.

    Args:
        request: Request whose body is read once, bounded, and never logged or echoed.
        response: Response the no-store header is attached to.
        scope: Owner and journey the session and the path prove.
        idempotency_key: `Idempotency-Key` header value that makes the start replayable.
        store: Scope-filtered record store the journey guard reads.
        service: Analysis service bound to the application's engine and ports.

    Returns:
        The success envelope naming the run, the operation, the status and the pinned input it
        recorded, uncacheable.

    Raises:
        NotFoundFailure: `NOT_FOUND` (404) if the journey, the snapshot or a run a gap start names
            is not visible in the caller's scope, identical to an unknown identifier. The journey
            guard runs before the media-type check and before a byte of the body is read.
        ValidationFailure: `UNSUPPORTED_MEDIA_TYPE` (415) when the body declares another media
            type, `PAYLOAD_TOO_LARGE` (413) when it exceeds the transport cap — both before the
            body is parsed — or `INVALID_DOCUMENT` (422) when the body is not a valid start, or
            when a run a gap start names cannot supply an honest analysis. Nothing is started in
            every one of those cases.
        ConflictFailure: `IDEMPOTENCY_CONFLICT` (409) when the key already committed a different
            request; nothing was written.
        BudgetFailure: `BUDGET_EXCEEDED` (429) when the pinned budget cannot serve the attempt;
            the failed run stays readable.
        ProviderFailure: `INVALID_MODEL_OUTPUT` (502) or `PROVIDER_UNAVAILABLE` (503) when the
            gateway refused the attempt; the failed run keeps its pinned inputs for a retry.
        PermissionFailure: `UNAUTHENTICATED` (401) without a session or `ACCESS_DENIED` (403)
            without the session's `X-CSRF-Token`; both are raised before this handler runs.
    """
    # Ownership first: no analysis is pinned and no body is read for a journey the caller cannot
    # see, so a foreign journey is one NOT_FOUND for every body alike.
    _require_journey(store, scope)
    if _media_type(request) != JSON_MEDIA_TYPE:
        raise ValidationFailure(
            ErrorCode.UNSUPPORTED_MEDIA_TYPE,
            START_MEDIA_TYPE_MESSAGE,
            details={"field": "content_type"},
        )
    body = await _bounded_body(request, MAX_START_BODY_BYTES)
    if body is None:
        raise ValidationFailure(
            ErrorCode.PAYLOAD_TOO_LARGE,
            START_OVERSIZE_MESSAGE,
            details={"field": "body", "limit": MAX_START_BODY_BYTES},
        )
    start = _start_request(body)
    # Pinning, extraction and the result commit are synchronous and can call the gateway; the
    # threadpool keeps the event loop serving status reads while they run.
    envelope, document = await run_in_threadpool(
        _dispatch_start, service, scope, start, idempotency_key
    )
    response.headers[CACHE_CONTROL_HEADER] = NO_STORE
    return _start_envelope(envelope, document, start)


@router.get(
    "/{journey_id}/analyses/{run_id}/status",
    response_model=AnalysisStatusEnvelope,
    operation_id="readJourneyAnalysisStatus",
    summary="Read one analysis run's persisted status",
    description=(
        "Read the persisted operation status of one analysis run: its identifier, operation, "
        "status, pinned input versions, budget, last committed stage, checkpoint count, "
        "resumability and whether its result document is available. The status never carries that "
        "document, an excerpt, a prompt or a provider message: a completed run reports "
        "result_available true and the text-bearing result is read from the requirements detail "
        "route. A run whose work is still in flight or was interrupted at its pins is reported as "
        "needs_input with resumable true, which is the engine's closed vocabulary for it."
    ),
    responses={
        401: {"model": FailureEnvelope, "description": UNAUTHENTICATED_RESPONSE_DESCRIPTION},
        404: {"model": FailureEnvelope, "description": NOT_FOUND_RESPONSE_DESCRIPTION},
        422: {"model": FailureEnvelope, "description": REJECTED_READ_RESPONSE_DESCRIPTION},
    },
)
def read_journey_analysis_status(
    run_id: RunId,
    response: Response,
    scope: Annotated[Scope, Depends(journey_scope)],
    store: Annotated[RecordStore, Depends(analysis_record_store)],
    service: Annotated[AnalysisService, Depends(analysis_service)],
) -> AnalysisStatusEnvelope:
    """Read one analysis run's persisted status inside the caller's scope.

    Args:
        run_id: Run to read, from the path, validated as a `run:<uuid7>` value.
        response: Response the no-store header is attached to.
        scope: Owner and journey the session and the path prove.
        store: Scope-filtered record store the journey guard reads.
        service: Analysis service whose scoped run read decides visibility.

    Returns:
        The success envelope with the typed status document, uncacheable.

    Raises:
        NotFoundFailure: `NOT_FOUND` (404) if the journey or the run is not visible in this
            owner and journey, identical to an unknown identifier.
        InvalidDocumentFailure: `INVALID_DOCUMENT` (422) if a stored row cannot be decoded.
        PermissionFailure: `UNAUTHENTICATED` (401) without a session, raised before this handler.
    """
    _require_journey(store, scope)
    document = service.run_status(scope, run_id)
    response.headers[CACHE_CONTROL_HEADER] = NO_STORE
    return AnalysisStatusEnvelope(result=document)


@router.get(
    "/{journey_id}/analyses/{run_id}/gaps",
    response_model=GapFindingsEnvelope,
    operation_id="readJourneyAnalysisGaps",
    summary="Read one committed gap analysis",
    description=(
        "Read the committed gap analysis of one analysis run: each finding's requirement and "
        "skill, its priority and depth, its classification and basis, its rationale and the "
        "uncertainty it leaves open, the transfer scope a hypothesis holds at, the exact mapping "
        "edge, the claim and source references it pins, the accepted evidence it cites and the "
        "exact verified source spans with their offsets and excerpts, together with the "
        "recommended next step. The document is the one the run stored: the deterministic gap "
        "policy is never re-run by a read, so no priority, uncertainty or recommendation can be "
        "invented for it. A run of another operation or a run without a committed result is "
        "refused without returning any content, and a foreign or unknown run and journey are "
        "answered identically."
    ),
    responses={
        401: {"model": FailureEnvelope, "description": UNAUTHENTICATED_RESPONSE_DESCRIPTION},
        404: {"model": FailureEnvelope, "description": NOT_FOUND_RESPONSE_DESCRIPTION},
        422: {
            "model": FailureEnvelope,
            "description": (
                f"{REJECTED_READ_RESPONSE_DESCRIPTION} {WRONG_GAPS_RESPONSE_DESCRIPTION}"
            ),
        },
    },
)
def read_journey_analysis_gaps(
    run_id: RunId,
    response: Response,
    scope: Annotated[Scope, Depends(journey_scope)],
    store: Annotated[RecordStore, Depends(analysis_record_store)],
    service: Annotated[AnalysisService, Depends(analysis_service)],
) -> GapFindingsEnvelope:
    """Read one committed gap analysis inside the caller's scope.

    Args:
        run_id: Run whose stored result is read, from the path.
        response: Response the no-store header is attached to.
        scope: Owner and journey the session and the path prove.
        store: Scope-filtered record store the journey guard reads.
        service: Analysis service whose scoped result read decides visibility and type.

    Returns:
        The success envelope with the stored gap analysis, uncacheable.

    Raises:
        NotFoundFailure: `NOT_FOUND` (404) if the journey or the run is not visible in this
            owner and journey, identical to an unknown identifier.
        ValidationFailure: `INVALID_DOCUMENT` (422) if the run is not a committed gap analysis,
            or if its stored document no longer decodes. The service's safe message names the
            rule and never repeats private text.
        PermissionFailure: `UNAUTHENTICATED` (401) without a session, raised before this handler.
    """
    _require_journey(store, scope)
    document = service.gap_result(scope, run_id)
    response.headers[CACHE_CONTROL_HEADER] = NO_STORE
    return GapFindingsEnvelope(result=document)


@router.get(
    "/{journey_id}/analyses/{run_id}/requirements",
    response_model=RequirementDetailEnvelope,
    operation_id="readJourneyAnalysisRequirements",
    summary="Read one job analysis's reviewable requirements",
    description=(
        "Read the committed requirements of one completed job analysis: each requirement's "
        "wording, priority, explicit-or-inferred basis with its labelled note, the exact verified "
        "source spans that substantiate it (zero-based Unicode offsets into the pinned snapshot "
        "with an exclusive end), the uncertainty the posting leaves open and the unknowns the "
        "advert never establishes. A candidate run, an unfinished run or a run of another "
        "operation is refused without returning any content."
    ),
    responses={
        401: {"model": FailureEnvelope, "description": UNAUTHENTICATED_RESPONSE_DESCRIPTION},
        404: {"model": FailureEnvelope, "description": NOT_FOUND_RESPONSE_DESCRIPTION},
        422: {
            "model": FailureEnvelope,
            "description": (
                f"{REJECTED_READ_RESPONSE_DESCRIPTION} {WRONG_ANALYSIS_RESPONSE_DESCRIPTION}"
            ),
        },
    },
)
def read_journey_analysis_requirements(
    run_id: RunId,
    response: Response,
    scope: Annotated[Scope, Depends(journey_scope)],
    store: Annotated[RecordStore, Depends(analysis_record_store)],
    service: Annotated[AnalysisService, Depends(analysis_service)],
) -> RequirementDetailEnvelope:
    """Read one completed job analysis's requirements inside the caller's scope.

    Args:
        run_id: Run whose stored result is read, from the path.
        response: Response the no-store header is attached to.
        scope: Owner and journey the session and the path prove.
        store: Scope-filtered record store the journey guard reads.
        service: Analysis service whose scoped result read decides visibility and type.

    Returns:
        The success envelope with the committed job analysis, uncacheable.

    Raises:
        NotFoundFailure: `NOT_FOUND` (404) if the journey or the run is not visible in this
            owner and journey, identical to an unknown identifier.
        ValidationFailure: `INVALID_DOCUMENT` (422) if the run is not a completed job analysis,
            or if a stored row no longer decodes. The service's safe message names the rule and
            never repeats private text.
        PermissionFailure: `UNAUTHENTICATED` (401) without a session, raised before this handler.
    """
    _require_journey(store, scope)
    document = service.job_result(scope, run_id)
    response.headers[CACHE_CONTROL_HEADER] = NO_STORE
    return RequirementDetailEnvelope(result=document)


def _utc_now() -> datetime:
    """Return the current timezone-aware UTC instant.

    Returns:
        The instant a run records. The route composition reads it per step, never per request, and
        it is never read inside a write transaction.
    """
    return datetime.now(UTC)


def _dispatch_start(
    service: AnalysisService,
    scope: Scope,
    start: AnalysisStartRequest,
    idempotency_key: str,
) -> tuple[OperationResult, AnalyseJobResult | AnalyseCandidateResult | AnalyseGapsResult]:
    """Run the one operation the start request asks for.

    A `gaps` start gives the service the two completed run identifiers and lets it compose the
    reviewed payload from their stored records before the facade dispatches `analyse_gaps`; the
    route reimplements none of that composition. This function is called in the threadpool, so it
    stays synchronous and touches no event-loop state.

    Args:
        service: Analysis service bound to the application's engine and ports.
        scope: Owner and journey the session and the path prove.
        start: Validated start document.
        idempotency_key: `Idempotency-Key` header value the run is recorded under.

    Returns:
        The facade envelope and the typed committed result document it carries.

    Raises:
        NotFoundFailure: If the snapshot, a run or the journey is not visible in this scope.
        ValidationFailure: `INVALID_DOCUMENT` when a named run cannot supply an honest gap
            payload: another operation, an uncommitted result, the same run twice, another
            snapshot kind, a record the scope does not hold or a mapping the catalog does not
            answer.
        ConflictFailure: If the key already committed a different request.
        RolewardError: Any typed failure the extraction path raises; the service has already
            marked the pinned run failed with its closed code.
    """
    match start.kind:
        case AnalysisKind.GAPS:
            job_run_id, candidate_run_id = _gap_runs(start)
            served_gaps = service.start_gaps(
                scope,
                idempotency_key=idempotency_key,
                job_run_id=job_run_id,
                candidate_run_id=candidate_run_id,
            )
            return served_gaps.envelope, served_gaps.document
        case AnalysisKind.JOB | AnalysisKind.CANDIDATE:
            source_id = _snapshot_source(start)
            payload = AnalyseSnapshotPayload(idempotency_key=idempotency_key, source_id=source_id)
            if start.kind is AnalysisKind.JOB:
                served_job = service.analyse_job(scope, payload)
                return served_job.envelope, served_job.document
            served_candidate = service.analyse_candidate(scope, payload)
            return served_candidate.envelope, served_candidate.document
    # `AnalysisStartRequest` already validated the selector against the closed enum, so this is the
    # unreachable branch that keeps the function total if a new kind is added without a route.
    raise ValidationFailure(
        ErrorCode.INVALID_DOCUMENT, INVALID_REQUEST_MESSAGE, details={"field": "kind"}
    )


def _snapshot_source(start: AnalysisStartRequest) -> SourceId:
    """Return the snapshot a job or candidate start names.

    Args:
        start: Validated start document whose kind is `job` or `candidate`.

    Returns:
        The snapshot identifier the analysis reads.

    Raises:
        ValidationFailure: `INVALID_DOCUMENT` when the document names no snapshot. The model's own
            kind rule already refuses that, so this keeps the dispatch total for a document built
            without it.
    """
    if start.source_id is None:
        raise ValidationFailure(
            ErrorCode.INVALID_DOCUMENT, INVALID_REQUEST_MESSAGE, details={"field": "source_id"}
        )
    return start.source_id


def _gap_runs(start: AnalysisStartRequest) -> tuple[RunId, RunId]:
    """Return the two completed runs a gap start names.

    Args:
        start: Validated start document whose kind is `gaps`.

    Returns:
        The job run and the candidate run, in that order.

    Raises:
        ValidationFailure: `INVALID_DOCUMENT` when either identifier is absent. The model's own
            kind rule already refuses that, so this keeps the dispatch total for a document built
            without it.
    """
    if start.job_run_id is None or start.candidate_run_id is None:
        raise ValidationFailure(
            ErrorCode.INVALID_DOCUMENT, INVALID_REQUEST_MESSAGE, details={"field": "job_run_id"}
        )
    return start.job_run_id, start.candidate_run_id


def _start_envelope(
    envelope: OperationResult,
    document: AnalyseJobResult | AnalyseCandidateResult | AnalyseGapsResult,
    start: AnalysisStartRequest,
) -> AnalysisStartEnvelope:
    """Render one committed start as its receipt envelope.

    Args:
        envelope: Facade envelope naming the operation and the per-call run identifier.
        document: Committed result document, read for the durable run it belongs to, the input it
            pinned and whether it is a stored receipt. The analysis itself is not repeated here.
        start: Validated start document, read for the two runs a gap start pinned. The result
            document states its lineage but not the runs it was composed from.

    Returns:
        The receipt envelope. The reported run identifier is the durable analysis run the result
        document names, not the facade's per-call identifier: a replay mints a fresh call id and
        returns the first attempt's stored document, so only the document's own identifier
        addresses the row the status route reads. That is also how a gap start's receipt decides
        whether it replayed: the gap result document carries no replay flag, while a fresh attempt
        reuses the facade's identifier and a replay cannot. `status` is the model's `complete`
        literal: a start only reaches this builder after an operation completed, and every refusal
        answers the failure envelope.
    """
    if isinstance(document, AnalyseGapsResult):
        job_run_id, candidate_run_id = _gap_runs(start)
        return AnalysisStartEnvelope(
            operation=envelope.operation,
            run_id=document.analysis_run_id,
            result=AnalysisStartReceipt(
                job_run_id=job_run_id,
                candidate_run_id=candidate_run_id,
                replayed=envelope.run_id != document.analysis_run_id,
            ),
        )
    return AnalysisStartEnvelope(
        operation=envelope.operation,
        run_id=document.analysis_run_id,
        result=AnalysisStartReceipt(
            source_id=document.source_id,
            source_version=document.source_version,
            replayed=document.replayed,
        ),
    )


def _bound_journey(scope: Scope) -> JourneyId:
    """Return the journey a bound scope names.

    Args:
        scope: Scope built by `journey_scope`, which always binds a journey.

    Returns:
        The journey identifier.

    Raises:
        ValueError: If the scope carries no journey. That is a composition defect — this router
            binds one on every route — so it is not disguised as a learner outcome.
    """
    journey = scope.journey_id
    if journey is None:
        raise ValueError("an analysis route needs a journey-bound scope")
    return journey


def _require_journey(store: RecordStore, scope: Scope) -> None:
    """Prove the journey exists in the caller's scope before a read or a start.

    The check is the scoped journey projection read, so a journey of another owner, a journey that
    does not exist and a journey this owner does not hold raise the identical `NotFoundFailure`. It
    is also what lets the start route refuse a foreign journey before it reads a body.

    Args:
        store: Scope-filtered record store.
        scope: Owner and journey the session and the path prove.

    Raises:
        NotFoundFailure: If the journey is not visible in the scope, identical to an unknown one.
        InvalidDocumentFailure: If the stored projection row cannot be typed.
    """
    store.read_journey(scope, _bound_journey(scope))


def _media_type(request: Request) -> str:
    """Return the request's declared media type, lowercased and without parameters.

    Args:
        request: Incoming request; only the `Content-Type` header is read and the body is untouched.

    Returns:
        The media type before any `;` parameter, lowercased, or an empty string when the header is
        absent, so a request without a declared type is refused as the wrong type.
    """
    return request.headers.get(CONTENT_TYPE_HEADER, "").split(";", 1)[0].strip().lower()


def _declared_length(request: Request) -> int | None:
    """Return the body size the client declared, when it declared a usable one.

    Args:
        request: Incoming request; only the `Content-Length` header is read.

    Returns:
        The declared size when it is a non-negative integer, otherwise `None`. A missing or
        unparsable value leaves the decision to the streaming cap, so a wrong declaration cannot
        widen the bound.
    """
    raw = request.headers.get(CONTENT_LENGTH_HEADER)
    if raw is None:
        return None
    try:
        declared = int(raw.strip())
    except ValueError:
        return None
    return declared if declared >= 0 else None


async def _bounded_body(request: Request, limit: int) -> bytes | None:
    """Read a request body, refusing to read past a byte cap.

    Args:
        request: Request whose body is read once. It declares no body parameter, so this is the
            only read and it happens after the session, the CSRF check and the scope resolved.
        limit: Largest body the caller will accept, in bytes.

    Returns:
        The body, or `None` when the declared or the streamed size exceeded `limit`. On a refusal
        the stream is closed, so no further chunk is read and nothing partial is handed to the
        model.
    """
    declared = _declared_length(request)
    if declared is not None and declared > limit:
        return None
    chunks: list[bytes] = []
    total = 0
    # `aclosing` closes the receive stream on the early return, so a refused oversize body is not
    # drained chunk by chunk only to be discarded.
    async with aclosing(request.stream()) as stream:
        async for chunk in stream:
            total += len(chunk)
            if total > limit:
                return None
            chunks.append(chunk)
    return b"".join(chunks)


def _start_request(body: bytes) -> AnalysisStartRequest:
    """Validate one bounded start body into its request document.

    Args:
        body: Body already read and bounded; untrusted and decoded only by pydantic.

    Returns:
        The validated start document.

    Raises:
        ValidationFailure: `INVALID_DOCUMENT` (422) when the body is not a JSON document or does
            not match the model. The details carry the rejected field's name when it is
            identifier-shaped and never the submitted value.
    """
    try:
        return AnalysisStartRequest.model_validate_json(body)
    except ValidationError as error:
        raise ValidationFailure(
            ErrorCode.INVALID_DOCUMENT,
            INVALID_REQUEST_MESSAGE,
            details=_rejected_field(error),
        ) from error


def _rejected_field(error: ValidationError) -> ErrorDetails | None:
    """Reduce a body-validation failure to one allowlisted `field` detail.

    Args:
        error: Rejection of the body this route parsed.

    Returns:
        A one-entry mapping naming the rejected location when it is identifier-shaped, otherwise
        `None` so an unknown key is dropped rather than echoed. Pydantic's own message embeds the
        submitted value, so it is never used.
    """
    failures = error.errors()
    if not failures:
        return None
    entry = cast("Mapping[str, object]", failures[0])
    candidate = entry.get("loc")
    if not isinstance(candidate, Sequence) or isinstance(candidate, str):
        return None
    location = cast("Sequence[object]", candidate)
    text = ".".join(str(part) for part in location)
    if not text or not SAFE_FIELD_PATTERN.fullmatch(text):
        return None
    return {"field": text}
