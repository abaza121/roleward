"""Mounted additive analysis-operation routes: queue one job or review, then read it back.

The three journey-scoped paths under `/api/v1/journeys` are the additive surface INF-A03 mounts over
the admission boundary INF-A02 built. They are additive in the literal sense: the synchronous
`/analyses` routes keep their request, response, status codes and error envelope, this router adds
three addresses beside them, and nothing switches the old route onto the new path. A client chooses
which one it calls.

* **`POST /{journey_id}/analysis-operations`** admits one operation: it resolves the saved inputs
  inside the authorised journey, pins their exact versions and commits one `queued` queue membership
  in one transaction, then answers `202` with the summary and a `Location` header for the status
  route. It requires the session, the session's `X-CSRF-Token` and an `Idempotency-Key`. The body is
  a kind selection and snapshot identifiers — never text — so no submitted content can become
  analysis input.
* **`GET /{journey_id}/analysis-operations/{run_id}`** reads that summary. It is what a client
  polls while work is pending and what it reads after a reload when it still holds the handle.
* **`GET /{journey_id}/analysis-operations?kind=job|review`** reads the newest operation of one kind
  for the journey. It is the reattachment read for a client that kept no handle at all: the browser
  stores nothing, so after a reload the only way back to an operation is this address.

Scope is resolved from the session before anything else
------------------------------------------------------
Every route depends on `journey_scope`, the same dependency the input and analysis routes use, which
reads the authenticated principal from the session cookie and — for the unsafe start — checks
`X-CSRF-Token` before the handler runs. No body field and no query parameter can name an owner or a
journey: the start model refuses every unknown member, and the scope comes only from the session and
the path. Every read and write then filters on that scope inside its SQL statement, so a foreign
journey, a foreign operation and an unknown identifier are one `NOT_FOUND` body, status and headers
(D-06/T22). The start also proves the journey before it reads a byte of the body, so a foreign
journey answers `NOT_FOUND` for a valid, oversized or wrongly-typed body alike.

The status document is closed metadata
--------------------------------------
`AnalysisOperationDocument` carries exactly the members plan §3 freezes — `schema_version`,
`run_id`, `kind`, `state`, `revision`, `updated_at`, `inputs`, `steps`, `retryable`, `error_code`
and `result_run_id` — and every one of them is an identifier, a version, an instant, a closed
vocabulary value, a boolean or a digest-free count. No source text, prompt, model answer, rubric or
provider payload can appear in it, because the queue row and the run's pins hold no content at all:
that is what makes a status read safe to persist, log and return without a redaction pass. The
result documents stay where they already were; `result_run_id` only names the run whose result one
of the existing detail routes can serve, and the client reads it there.

Steps, and which stages apply
-----------------------------
`steps` holds one entry per stage the operation publishes, keyed by `job`, `candidate` or `gaps`,
each with the stage's `state`, its recorded `phase` (absent before execution) and the `run_id` of
the child attempt that carries it, or `None` for a stage with no attempt yet. The entries come from
the child rows the operation published through the registry, so a stage appears when it exists and
is never invented for the client. A job operation is a single stage, so until a worker publishes the
child that runs it the `job` stage is rendered from the operation's own row — the row that will
carry its phases — and its `run_id` is the run that row already reserves. A review's children are
created by the workflow that runs it (INF-A06), so a review reports the stages it has created and
nothing else.

Two closed projections of the queue row
---------------------------------------
`retryable` is the registry's own statement that a new attempt may continue the work: a `failed` or
`interrupted` row is the only one this card publishes as retryable, because a queued or running
attempt is not a candidate for a second one and a completed one needs none. INF-A05 owns the
eligibility rule an explicit retry applies, including whether the pinned inputs are still
authorised, so this member states what the row says and never promises that a retry will be
accepted. `result_run_id` names the run the operation's authoritative result was committed through —
the job stage's run for a `job` operation, the `gaps` stage's run for a `review` — and is `None`
until that stage is complete or partial, so a client never reads a result that does not exist.

The finish estimate is optional, scoped metadata
-----------------------------------------------
`estimated_finish_at` is one optional UTC instant: the admitted time plus the expected duration the
profile this process loaded at startup publishes for the operation's exact execution fingerprint. It
describes admitted time through expected availability of a validated result and nothing else — it
gives no stage, dispatch, reuse, retry, ordering or completion a value to compare against, and no
handler reads it back.

It is computed from two stored facts rather than from the request: the run's own admitted instant,
which the queue row recorded when it was admitted, and the profile's expected duration, which the
process read once at startup. Two polls of one saved run with an unchanged profile therefore answer
the same absolute instant, and a retry states its own — the new attempt carries a new run identity
and a new admitted instant, so it never inherits the prior attempt's deadline.

The member is omitted, never guessed: for a terminal or unknown run, for a deployment with no
profile, when the deployment states no model identifier, and when the profile published no group for
this exact fingerprint — an estimate measured under other pins is not an estimate of this run.
Because the member is optional, a stored reply from before it existed and an older client that does
not read it stay compatible.

The fingerprint is the deployment's, not a half-recorded run's
--------------------------------------------------------------
A queued attempt records its pins and the model it resolved only when it starts executing, so a
status document cannot reconstruct the executed run's fingerprint before that. It therefore states
the fingerprint this deployment's runs *will* record: the queued execution mode this router always
admits in, the model identifier the composition publishes for its gateway (the committed scripted
record in fixture mode), the policy, prompt and output-schema pins the analysis modules ship, and
for a review the serial child chain the application ships — the two-way overlap is an off-by-default
experiment whose strategy no admitted row records. Every one of those values comes from a versioned
constant the run pin itself is built from, so the estimate and the eventual run cannot describe two
different executions, and a deployment whose profile was calibrated for anything else publishes no
estimate rather than a number measured under other conditions.

Latest by kind, and the documented 404
--------------------------------------
The collection read requires `kind` and answers the newest operation of that family for the journey.
When the journey holds none it answers the ordinary scoped `NOT_FOUND` failure envelope, which is
the same body a foreign or unknown journey answers: a client that finds nothing reattaches to
nothing, and the API grows no second "empty" document beside the failure envelope it already
publishes. Plan §3 calls this "a typed empty result"; this card's contract fixes the `404`, so the
route answers `404` and A07 publishes that shape.

A `202` is a reservation, not a result
--------------------------------------
Nothing in this module executes work: no thread, timer, task or poll loop is started, and none runs
after the response. The route commits the queue membership through the admission boundary and
answers; the row then stays `queued` until a worker (INF-A04) claims it and reports its own phases.
A test proves exactly that by advancing a stored row through the registry and reading it back, with
no worker anywhere in the process.

`backend/openapi.json` is INF-A07's
-----------------------------------
Mounting these routes changes the document a fresh export produces, so the committed artefact and
the generated client are stale until INF-A07 publishes them. This module publishes its own schemas
and operation identifiers in the meantime, and no hand-edit of the artefact happens here.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from contextlib import aclosing
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated, Final, Literal, Self, cast

from fastapi import APIRouter, Depends, Query, Request, Response, status
from pydantic import AwareDatetime, Field, ValidationError, model_validator
from sqlalchemy import Engine
from starlette.concurrency import run_in_threadpool

from roleward.adapters.llm.capabilities import SCRIPTED_CAPABILITIES
from roleward.adapters.persistence.sqlite.analysis_work_items import (
    RETRYABLE_WORK_STATES,
    WorkItemPhase,
    WorkItemStage,
    WorkItemState,
)
from roleward.api.analysis import (
    ANALYSIS_GATEWAY_ATTRIBUTE,
    ANALYST_PROMPT_VERSION,
    CANDIDATE_PROMPT_VERSION,
    GAP_PROMPT_VERSION,
    InputVersionDocument,
)
from roleward.api.analysis_operations import (
    AdmissionRequest,
    AnalysisOperationAdmission,
    AnalysisOperationKind,
    AnalysisOperationSummary,
    StoredOperation,
)
from roleward.api.analysis_timing import (
    ANALYSIS_TIMING_PROFILE_ATTRIBUTE,
    AnalysisTimingProfile,
    ExecutionMode,
    PromptPins,
    TimingFingerprint,
    TimingOperationKind,
    profile_estimate,
)
from roleward.api.auth import application_engine
from roleward.api.errors import INVALID_REQUEST_MESSAGE, FailureEnvelope
from roleward.api.routes.analysis import analysis_record_store
from roleward.api.routes.auth import CACHE_CONTROL_HEADER, NO_STORE
from roleward.api.routes.inputs import journey_scope
from roleward.api.routes.journeys import IdempotencyKeyHeader
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.enums import ErrorCode, OperationStatus
from roleward.engine.contracts.ids import JourneyId, RunId, SourceId
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import RecordStore
from roleward.engine.runtime import gap_analysis, job_analysis
from roleward.engine.runtime.analysis_split import Strategy
from roleward.engine.runtime.errors import ErrorDetails, NotFoundFailure, ValidationFailure
from roleward.engine.runtime.facade import SAFE_FIELD_PATTERN

#: Prefix every operation route carries. It is the journey collection the other routes already use,
#: so the published document keeps one spelling of the journey resource rather than a second root.
ROUTER_PREFIX: Final[str] = "/api/v1/journeys"

#: Path fragment of one journey's operation collection, appended to the journey's own path.
OPERATIONS_SEGMENT: Final[str] = "analysis-operations"

#: Tag the three operation routes share in the OpenAPI document.
ROUTER_TAG: Final[str] = "analysis-operations"

#: Media type an operation start must declare.
JSON_MEDIA_TYPE: Final[str] = "application/json"

#: Name of the request header carrying the declared media type, read only to refuse early.
CONTENT_TYPE_HEADER: Final[str] = "Content-Type"

#: Name of the request header carrying the declared body size, used for the pre-check.
CONTENT_LENGTH_HEADER: Final[str] = "Content-Length"

#: Largest operation start body the transport reads.
#:
#: The whole document is a kind selector and at most two `source:<uuid7>` values — well under 200
#: bytes before formatting — so 4 KiB covers the JSON envelope, ordinary escaping and whitespace
#: with room to spare while keeping the read bounded. It matches the synchronous start's cap: the
#: two routes carry the same shape and a client should need one budget, not two.
MAX_START_BODY_BYTES: Final[int] = 4 * 1024

#: Status a start answers with. A queue membership was committed (or its stored reservation
#: replayed), so the answer names a durable resource the client can poll but no result exists yet.
ACCEPTED_STATUS: Final[int] = status.HTTP_202_ACCEPTED

#: Name of the response header that addresses the status route of the operation a start admitted.
LOCATION_HEADER: Final[str] = "Location"

#: The stage keys `steps` may carry, in the order the workflow runs them.
STEP_KEYS: Final[tuple[str, ...]] = ("job", "candidate", "gaps")

#: Stage whose run carries the operation's authoritative result, per kind.
#:
#: A `job` operation's result is the job analysis itself; a `review` operation's authoritative
#: result is the gap analysis that joins its children. The map states that once here rather than
#: deriving it in two branches.
RESULT_STAGE: Final[Mapping[AnalysisOperationKind, WorkItemStage]] = {
    "job": WorkItemStage.JOB,
    "review": WorkItemStage.GAPS,
}

#: States that have committed a result an existing detail route can serve.
RESULT_READY_STATES: Final[frozenset[WorkItemState]] = frozenset(
    {WorkItemState.COMPLETE, WorkItemState.PARTIAL}
)

#: States a new attempt may continue; the registry's own `RETRYABLE_WORK_STATES` is the rule, so a
#: status read and the explicit retry route cannot state two different eligibilities.
RETRYABLE_STATES: Final[frozenset[WorkItemState]] = RETRYABLE_WORK_STATES

#: States an `estimated_finish_at` may describe: the run is still waiting or still working.
#:
#: Every other state is terminal — a completed attempt needs no deadline, a failed one has nothing
#: left to wait for — and a state outside the closed vocabulary is unknown, so neither may carry a
#: deadline that implies work is still in progress.
ACTIVE_STATES: Final[frozenset[WorkItemState]] = frozenset(
    {WorkItemState.QUEUED, WorkItemState.RUNNING}
)

#: Execution mode every operation this router admits runs in.
#:
#: A start commits a queue membership and answers; a worker claims the row later. That is the queued
#: mode the timing fingerprint states, not the inline request mode the synchronous routes use.
QUEUED_EXECUTION_MODE: Final[ExecutionMode] = ExecutionMode.QUEUED

#: Strategy an admitted review's estimate is composed under.
#:
#: The application ships the serial chain and the two-way overlap is an off-by-default experiment
#: that a deployment opts into. A claimed review row does not record which strategy its children ran
#: under, so the estimate states the strategy every deployment falls back to and the profile answers
#: nothing when it published no serial group.
SHIPPED_REVIEW_STRATEGY: Final[Strategy] = Strategy.SERIAL

#: Prompt pins each operation kind's run records, so an estimate's fingerprint is that run's own.
#:
#: The analysis service writes these values onto the run pin it opens before any model call: a job
#: analysis applies the job policy at the job analyst prompt and its own output schema, and a review
#: runs the two analyst extractions — one prompt version each, because the two trees are versioned
#: separately — and the gap classification under the gap policy and schema.
#: Stating them from the same versioned constants keeps the published estimate and the recorded run
#: pin from describing two different executions.
EXECUTION_PINS: Final[Mapping[AnalysisOperationKind, PromptPins]] = {
    "job": PromptPins(
        policy_version=job_analysis.POLICY_VERSION,
        prompt_versions=(ANALYST_PROMPT_VERSION,),
        output_schema_version=job_analysis.OUTPUT_SCHEMA_VERSION,
    ),
    "review": PromptPins(
        policy_version=gap_analysis.POLICY_VERSION,
        prompt_versions=(
            ANALYST_PROMPT_VERSION,
            CANDIDATE_PROMPT_VERSION,
            GAP_PROMPT_VERSION,
        ),
        output_schema_version=gap_analysis.GAP_ANALYST_TASK.output_schema_version,
    ),
}

#: Timing group an operation kind belongs to.
TIMING_KINDS: Final[Mapping[AnalysisOperationKind, TimingOperationKind]] = {
    "job": TimingOperationKind.JOB,
    "review": TimingOperationKind.REVIEW,
}

#: Review strategy the estimate states per kind: none for a job, the shipped serial chain for a
#: review, whose three child stages are what its expected duration measures.
STRATEGIES: Final[Mapping[AnalysisOperationKind, Strategy | None]] = {
    "job": None,
    "review": SHIPPED_REVIEW_STRATEGY,
}

#: Safe message the start route carries when the request declared another media type.
MEDIA_TYPE_MESSAGE: Final[str] = (
    "an analysis operation start must be submitted as application/json; the request declared "
    "another media type"
)

#: Safe message the start route carries when the body is over its cap; it names the ceiling only.
OVERSIZE_MESSAGE: Final[str] = (
    f"the analysis operation start request is larger than the {MAX_START_BODY_BYTES}-byte body "
    "limit; shorten it and submit again"
)

#: Description of the 401 every operation route documents.
UNAUTHENTICATED_RESPONSE_DESCRIPTION: Final[str] = (
    "No valid session was presented, in the standard failure envelope."
)

#: Description of the 403 the start route documents.
CSRF_RESPONSE_DESCRIPTION: Final[str] = (
    "The X-CSRF-Token header did not match the session; the session stays valid and nothing was "
    "queued."
)

#: Description of the 404 the operation routes document.
NOT_FOUND_RESPONSE_DESCRIPTION: Final[str] = (
    "No journey, saved input or analysis operation with that identifier is visible to the caller, "
    "or the journey holds no operation of the requested kind. An identifier of another account or "
    "journey and an unknown identifier are answered identically."
)

#: Description of the 409 the start route documents.
CONFLICT_RESPONSE_DESCRIPTION: Final[str] = (
    "The idempotency key already reserved a different intent for this operation kind; nothing was "
    "written and the original reservation is unchanged."
)

#: Description of the 413 the start route documents.
CONTENT_TOO_LARGE_RESPONSE_DESCRIPTION: Final[str] = (
    "The request body exceeded its byte cap and was refused without reading further, so the "
    "`PAYLOAD_TOO_LARGE` code is answered in the shared failure envelope; nothing was queued."
)

#: Description of the 415 the start route documents.
UNSUPPORTED_MEDIA_TYPE_RESPONSE_DESCRIPTION: Final[str] = (
    "The request declared a media type this route does not accept, so its body was not read; the "
    "`UNSUPPORTED_MEDIA_TYPE` code is answered in the shared failure envelope and nothing was "
    "queued."
)

#: Description of the 409 the retry route documents.
RETRY_CONFLICT_RESPONSE_DESCRIPTION: Final[str] = (
    "A pinned input moved past the version the operation reserved or was withdrawn, so the retry "
    "refused to re-pin it, or the idempotency key already reserved another retry; nothing was "
    "queued."
)

#: Description of the 422 the retry route documents.
RETRY_REJECTED_RESPONSE_DESCRIPTION: Final[str] = (
    "The operation is not retryable in its current state, a review parent was named before its "
    "executor exists, or the identifier does not satisfy its grammar; nothing was queued."
)

#: Description of the 422 the start route documents.
REJECTED_START_RESPONSE_DESCRIPTION: Final[str] = (
    "The body, path or header does not satisfy the operation contract, or a stored document was "
    "refused by a validation gate; nothing was queued."
)

#: Description of the 422 the read routes document.
REJECTED_READ_RESPONSE_DESCRIPTION: Final[str] = (
    "The path or query does not satisfy the identifier grammar or the closed kind vocabulary, or a "
    "stored queue row no longer decodes; the URL and query never carry source text."
)

router = APIRouter(prefix=ROUTER_PREFIX, tags=[ROUTER_TAG])


class AnalysisOperationStartRequest(StrictModel):
    """One operation start: which analysis to queue and the saved inputs it reads.

    The model carries no owner, journey, text or replay-key member. The scope is resolved from the
    session and the path, the text is read from the store inside that scope, and the key comes from
    the `Idempotency-Key` header, so a body cannot choose whose document is analysed or supply a
    document the store does not hold. `StrictModel` refuses every unknown key, including one that
    tries to carry source text.

    Each kind reads exactly its own inputs and the model refuses a mixture: a `job` start names the
    advert it analyses, a `review` start names the advert and the candidate, and a field the kind
    does not read must be absent. The admission boundary states the same rule; validating it here
    means a malformed start is refused before a body reaches the store at all.

    Attributes:
        kind: Operation family to queue, `job` or `review`.
        source_id: Saved advert a `job` start analyses, otherwise `None`.
        job_source_id: Saved advert a `review` start analyses, otherwise `None`.
        candidate_source_id: Saved candidate a `review` start analyses, otherwise `None`.
    """

    kind: AnalysisOperationKind
    source_id: SourceId | None = None
    job_source_id: SourceId | None = None
    candidate_source_id: SourceId | None = None

    @model_validator(mode="after")
    def _kind_selects_the_input_members(self) -> Self:
        """Require exactly the input members the chosen kind reads.

        Returns:
            The validated start document unchanged.

        Raises:
            ValueError: If a job start names a review input, a review start names the job-only
                member, or either omits an input its kind reads. Each case would queue work against
                an input the caller did not choose, so it is a request defect.
        """
        if self.kind == "job":
            if self.job_source_id is not None or self.candidate_source_id is not None:
                raise ValueError(
                    "a job operation start names one saved advert and no candidate; a review is "
                    "queued with the review kind instead."
                )
            if self.source_id is None:
                raise ValueError(
                    "a job operation start names the saved advert it analyses; there is no default "
                    "document."
                )
            return self
        if self.source_id is not None:
            raise ValueError(
                "a review operation start names the advert and the candidate it reads, because a "
                "review is composed from two saved inputs."
            )
        if self.job_source_id is None or self.candidate_source_id is None:
            raise ValueError(
                "a review operation start names the saved advert and the saved candidate; neither "
                "is guessed from the other."
            )
        return self


#: OpenAPI request body of the operation start route, drawn from the model the route validates.
#:
#: The body is read by hand rather than declared as a parameter, because the journey guard and the
#: media-type refusal both have to run before a byte of it is read. The document states it here,
#: from the same model the route parses, so the published schema cannot drift from the validated
#: one: the version, the kind and the input members, with the replay key in the header and no
#: owner, journey or text member.
START_REQUEST_BODY: Final[dict[str, object]] = {
    "required": True,
    "description": (
        "Which analysis operation to queue and the saved inputs it reads: one advert for a `job`, "
        "or one advert and one candidate for a `review`. The replay key travels in the "
        "`Idempotency-Key` header, and no member names an owner, a journey or source text."
    ),
    "content": {JSON_MEDIA_TYPE: {"schema": AnalysisOperationStartRequest.model_json_schema()}},
}


@dataclass(frozen=True, slots=True)
class AnalysisTimingConfiguration:
    """The optional estimate configuration one request reads, and the model its runs record.

    Both members are process-wide facts the application composed before the first request, so
    building this value opens no file, contacts nothing and reads no clock. It is deliberately not a
    profile or a gateway: a handler can compose one fingerprint and ask one question, and nothing
    else about the deployment reaches the response.

    Attributes:
        profile: The immutable profile composition loaded at startup, or `None` when the setting is
            unset or empty, or the configured document was refused — which is also the rollback.
        model: Resolved model identifier the deployment's analysis runs are recorded under, or
            `None` when it states none, so no exact fingerprint can be composed at all.
    """

    profile: AnalysisTimingProfile | None
    model: str | None


class AnalysisOperationStep(StrictModel):
    """One applicable stage of an operation, as the registry records it.

    Attributes:
        state: Closed state the stage row reports, including the two child-only states `pending`
            and `skipped`.
        phase: Closed execution marker the stage recorded, or `None` before it recorded one.
        run_id: Run identifier of the attempt that carries the stage, or `None` when the stage has
            no attempt of its own yet.
    """

    state: WorkItemState
    phase: WorkItemPhase | None = None
    run_id: RunId | None = None


class AnalysisOperationDocument(StrictModel):
    """The closed summary of one admitted operation.

    Every member is an identifier, a version, an instant, a closed vocabulary value or a boolean, so
    the document can be persisted, logged and returned without redaction. It deliberately holds no
    source text, prompt, model answer or provider payload; `result_run_id` only points at a run one
    of the existing detail routes serves.

    Attributes:
        run_id: Reserved run identifier of the operation, which the status route addresses.
        kind: Operation family the operation belongs to.
        state: Closed state of the operation's queue row.
        revision: Monotonic revision of that row, the only ordering authority a client compares.
        updated_at: Last-change instant of the row, as display text.
        inputs: Exact saved input versions the admitted run pinned, in the start's order.
        steps: Stages the operation publishes, keyed by `job`, `candidate` or `gaps`; a stage is
            present only when it applies.
        retryable: True when the queue row states that a new attempt may continue the work.
        error_code: Closed failure code the row records, or `None` while it records none.
        result_run_id: Run whose authoritative result the existing detail route can read, or `None`
            until a stage committed one.
        estimated_finish_at: Expected instant this run's validated result becomes available, or
            `None` when no estimate applies to it. Optional, so a legacy reply and an older client
            stay compatible and an uncalibrated deployment simply omits it.
    """

    run_id: RunId
    kind: AnalysisOperationKind
    state: WorkItemState
    revision: Annotated[int, Field(ge=1)]
    updated_at: AwareDatetime
    inputs: tuple[InputVersionDocument, ...]
    steps: dict[str, AnalysisOperationStep]
    retryable: bool
    error_code: ErrorCode | None = None
    result_run_id: RunId | None = None
    # An absent estimate is an absent member, not a `null`: the member is optional in the contract,
    # so a reply written before it existed and one written without a profile stay identical, and no
    # client has to special-case a value that means "no deadline".
    estimated_finish_at: AwareDatetime | None = Field(
        default=None, exclude_if=lambda estimate: estimate is None
    )


class AnalysisOperationEnvelope(StrictModel):
    """Success envelope of an operation start or read.

    Attributes:
        status: Always `complete`; the read or the admission completed, while the operation's own
            state is `result.state`. A refused request answers the shared failure envelope.
        result: The operation summary.
    """

    status: Literal[OperationStatus.COMPLETE] = OperationStatus.COMPLETE
    result: AnalysisOperationDocument


def analysis_operation_admission(
    engine: Annotated[Engine, Depends(application_engine)],
) -> AnalysisOperationAdmission:
    """Compose one admission boundary per request over the application's engine.

    Args:
        engine: The application's engine, resolved by `application_engine`.

    Returns:
        The admission boundary. It composes only the scope-filtered record store, the one commit
        path and the work registry over that engine, so building it opens no connection, holds no
        clock and can reach no provider.
    """
    return AnalysisOperationAdmission(engine)


def analysis_operation_clock() -> Callable[[], datetime]:
    """Provide the clock every admitted instant is read from.

    Returns:
        The current UTC instant reader. It is a callable for the same reason the analysis routes'
        clock is: the route reads it once per start, and a test can replace it with a fixed
        instant without touching the handler.
    """
    return _utc_now


def analysis_timing_configuration(request: Request) -> AnalysisTimingConfiguration:
    """Read the optional estimate configuration this application composed at startup.

    The read is the app-safe accessor the other mounted surfaces use: composition publishes the two
    values on `application.state` before any router is included, and a deployment that publishes
    neither answers exactly as an unconfigured one does. No file is opened here and no adapter is
    built, so a status poll costs one attribute read rather than a composition.

    Args:
        request: Current request, whose application holds the values composition published.

    Returns:
        The profile this process loaded, or `None` when the setting is unset, empty or its document
        was refused, beside the resolved model identifier the deployment's runs record.
    """
    profile: object = getattr(request.app.state, ANALYSIS_TIMING_PROFILE_ATTRIBUTE, None)
    return AnalysisTimingConfiguration(
        profile=profile if isinstance(profile, AnalysisTimingProfile) else None,
        model=_recorded_model(getattr(request.app.state, ANALYSIS_GATEWAY_ATTRIBUTE, None)),
    )


def _recorded_model(gateway: object) -> str | None:
    """Return the model identifier this deployment's analysis runs are recorded under.

    Args:
        gateway: The live gateway composition published on the application, or `None` for a fixture
            deployment, whose runs record the committed scripted capability record.

    Returns:
        The declared model identifier, or `None` when the composition publishes something that
        states none and when the record's value is blank. A blank identifier is not a model, so it
        is treated as unknown: the estimate is then omitted rather than composed against a
        fingerprint no recorded run could match.
    """
    if gateway is None:
        return SCRIPTED_CAPABILITIES.model
    capabilities = getattr(gateway, "capabilities", None)
    if not callable(capabilities):
        return None
    model = getattr(capabilities(), "model", None)
    return model if isinstance(model, str) and model.strip() else None


@router.post(
    f"/{{journey_id}}/{OPERATIONS_SEGMENT}",
    response_model=AnalysisOperationEnvelope,
    status_code=ACCEPTED_STATUS,
    operation_id="startJourneyAnalysisOperation",
    summary="Queue one job or review analysis operation",
    description=(
        "Queue one analysis operation over the saved inputs it names: one saved advert for a "
        "`job`, or one saved advert and one saved candidate for a `review`. The exact input "
        "versions are pinned and a queued operation is committed in one transaction before the "
        "answer is written, so the request returns as soon as the work is durable — no analysis "
        "runs inside it. The request must carry an Idempotency-Key; a replay with the same key and "
        "body answers 202 with the same handle and its current state, and the same key with "
        "another body is a 409. The answer carries the closed operation summary and a Location "
        "header addressing the status route, which is uncacheable. When the deployment installed a "
        "timing profile that published this exact configuration, the summary also states an "
        "optional UTC `estimated_finish_at`; without one the member is absent."
    ),
    openapi_extra={"requestBody": START_REQUEST_BODY},
    responses={
        401: {"model": FailureEnvelope, "description": UNAUTHENTICATED_RESPONSE_DESCRIPTION},
        403: {"model": FailureEnvelope, "description": CSRF_RESPONSE_DESCRIPTION},
        404: {"model": FailureEnvelope, "description": NOT_FOUND_RESPONSE_DESCRIPTION},
        409: {"model": FailureEnvelope, "description": CONFLICT_RESPONSE_DESCRIPTION},
        413: {"model": FailureEnvelope, "description": CONTENT_TOO_LARGE_RESPONSE_DESCRIPTION},
        415: {"model": FailureEnvelope, "description": UNSUPPORTED_MEDIA_TYPE_RESPONSE_DESCRIPTION},
        422: {"model": FailureEnvelope, "description": REJECTED_START_RESPONSE_DESCRIPTION},
    },
)
async def start_journey_analysis_operation(
    request: Request,
    response: Response,
    scope: Annotated[Scope, Depends(journey_scope)],
    idempotency_key: IdempotencyKeyHeader,
    store: Annotated[RecordStore, Depends(analysis_record_store)],
    clock: Annotated[Callable[[], datetime], Depends(analysis_operation_clock)],
    admission: Annotated[AnalysisOperationAdmission, Depends(analysis_operation_admission)],
    timing: Annotated[AnalysisTimingConfiguration, Depends(analysis_timing_configuration)],
) -> AnalysisOperationEnvelope:
    """Queue one analysis operation inside the authenticated owner's journey.

    The journey's ownership is proved first, then the body is read here — one bounded chunk at a
    time — and the admission runs in the threadpool because it resolves the saved inputs, hashes
    their text and commits three rows inside one write transaction. No provider is reached: the
    boundary holds no gateway.

    Args:
        request: Request whose body is read once, bounded, and never logged or echoed.
        response: Response the no-store and `Location` headers are attached to.
        scope: Owner and journey the session and the path prove.
        idempotency_key: `Idempotency-Key` header value that makes the start replayable.
        store: Scope-filtered record store the journey guard reads.
        clock: Source of the admitted instant, resolved once per request.
        admission: The admission boundary bound to the application's engine.
        timing: The optional estimate configuration this process composed at startup.

    Returns:
        The success envelope with the operation summary, uncacheable, plus the `Location` header
        that addresses its status route.

    Raises:
        NotFoundFailure: `NOT_FOUND` (404) if the journey, or a saved input, is not visible in the
            caller's scope, identical to an unknown identifier. The journey guard runs before the
            media-type check and before a byte of the body is read.
        ValidationFailure: `UNSUPPORTED_MEDIA_TYPE` (415) when the body declares another media
            type, `PAYLOAD_TOO_LARGE` (413) when it exceeds the transport cap — both before the
            body is parsed — or `INVALID_DOCUMENT` (422) when the body is not a valid start. Nothing
            is queued in any of those cases.
        IdempotencyConflictFailure: `IDEMPOTENCY_CONFLICT` (409) when the key already reserved a
            different intent; nothing was written.
        PermissionFailure: `UNAUTHENTICATED` (401) without a session or `ACCESS_DENIED` (403)
            without the session's `X-CSRF-Token`; both are raised before this handler runs.
    """
    # Ownership first: no input is resolved and no body is read for a journey the caller cannot
    # see, so a foreign journey is one NOT_FOUND for every body alike.
    _require_journey(store, scope)
    body = await _read_json_body(request)
    start = _start_request(body)
    # Resolution, pinning and the one commit are synchronous and open write transactions; the
    # threadpool keeps the event loop serving status reads while they run.
    stored = await run_in_threadpool(
        _admit, admission, scope, _admission_request(start), idempotency_key, clock()
    )
    document = _document(stored, timing)
    response.headers[LOCATION_HEADER] = _operation_path(scope, document.run_id)
    response.headers[CACHE_CONTROL_HEADER] = NO_STORE
    return AnalysisOperationEnvelope(result=document)


@router.get(
    f"/{{journey_id}}/{OPERATIONS_SEGMENT}",
    response_model=AnalysisOperationEnvelope,
    operation_id="readLatestJourneyAnalysisOperation",
    summary="Read the latest analysis operation of one kind",
    description=(
        "Read the newest analysis operation of one kind for the journey, which is how a client "
        "reattaches after a reload without a stored handle. The `kind` query selects `job` or "
        "`review`; the answer is the same closed summary the status route publishes. A journey "
        "that holds no operation of that kind answers the ordinary 404 failure envelope rather "
        "than an invented empty document, and a foreign or unknown journey answers identically. A "
        "deployment with an installed timing profile may also state the operation's optional UTC "
        "`estimated_finish_at`."
    ),
    responses={
        401: {"model": FailureEnvelope, "description": UNAUTHENTICATED_RESPONSE_DESCRIPTION},
        404: {"model": FailureEnvelope, "description": NOT_FOUND_RESPONSE_DESCRIPTION},
        422: {"model": FailureEnvelope, "description": REJECTED_READ_RESPONSE_DESCRIPTION},
    },
)
def read_latest_journey_analysis_operation(
    response: Response,
    scope: Annotated[Scope, Depends(journey_scope)],
    kind: Annotated[
        AnalysisOperationKind,
        Query(description="Operation family to read the newest operation of: `job` or `review`."),
    ],
    admission: Annotated[AnalysisOperationAdmission, Depends(analysis_operation_admission)],
    timing: Annotated[AnalysisTimingConfiguration, Depends(analysis_timing_configuration)],
) -> AnalysisOperationEnvelope:
    """Read the newest operation of one kind inside the caller's journey.

    Args:
        response: Response the no-store header is attached to.
        scope: Owner and journey the session and the path prove.
        kind: Operation family selected by the required query; the closed pair is validated by the
            request, so a missing or unknown family is a `422` and never a silent default.
        admission: The admission boundary whose scoped read decides visibility.
        timing: The optional estimate configuration this process composed at startup.

    Returns:
        The success envelope with the newest operation's summary, uncacheable.

    Raises:
        NotFoundFailure: `NOT_FOUND` (404) if the journey is not the caller's, or it holds no
            operation of that kind. Both cases answer the identical failure envelope.
        ValidationFailure: `INVALID_DOCUMENT` (422) when the query omits the kind or names one
            outside the closed pair, and when a stored queue row cannot be decoded.
        PermissionFailure: `UNAUTHENTICATED` (401) without a session, raised before this handler.
    """
    stored = admission.latest(scope, kind)
    if stored is None:
        raise NotFoundFailure()
    response.headers[CACHE_CONTROL_HEADER] = NO_STORE
    return AnalysisOperationEnvelope(result=_document(stored, timing))


@router.get(
    f"/{{journey_id}}/{OPERATIONS_SEGMENT}/{{run_id}}",
    response_model=AnalysisOperationEnvelope,
    operation_id="readJourneyAnalysisOperation",
    summary="Read one analysis operation's summary",
    description=(
        "Read one admitted analysis operation by the run identifier its start answered with: the "
        "closed state, revision, pinned input versions, the stage entries that apply, whether a "
        "retry may continue it, its closed error code and the run whose result the existing detail "
        "route can read. Every member is metadata; the document carries no source text, prompt, "
        "model answer or provider payload. An active operation whose exact configuration the "
        "deployment's installed timing profile published also states its optional UTC "
        "`estimated_finish_at`, computed from the admitted instant the row recorded; a terminal or "
        "uncalibrated operation omits it. A foreign or unknown identifier is the ordinary 404 and "
        "the response is uncacheable."
    ),
    responses={
        401: {"model": FailureEnvelope, "description": UNAUTHENTICATED_RESPONSE_DESCRIPTION},
        404: {"model": FailureEnvelope, "description": NOT_FOUND_RESPONSE_DESCRIPTION},
        422: {"model": FailureEnvelope, "description": REJECTED_READ_RESPONSE_DESCRIPTION},
    },
)
def read_journey_analysis_operation(
    run_id: RunId,
    response: Response,
    scope: Annotated[Scope, Depends(journey_scope)],
    admission: Annotated[AnalysisOperationAdmission, Depends(analysis_operation_admission)],
    timing: Annotated[AnalysisTimingConfiguration, Depends(analysis_timing_configuration)],
) -> AnalysisOperationEnvelope:
    """Read one admitted operation's current summary inside the caller's journey.

    Args:
        run_id: Reserved run identifier, from the path and validated as a `run:<uuid7>` value.
        response: Response the no-store header is attached to.
        scope: Owner and journey the session and the path prove.
        admission: The admission boundary whose scoped read decides visibility.
        timing: The optional estimate configuration this process composed at startup.

    Returns:
        The success envelope with the operation summary, uncacheable.

    Raises:
        NotFoundFailure: `NOT_FOUND` (404) if the journey is not the caller's, or no queue row of
            this scope names that run — including an attempt that only ran synchronously, which
            has no queue membership.
        InvalidDocumentFailure: `INVALID_DOCUMENT` (422) if a stored queue row or a recorded pin
            cannot be decoded.
        PermissionFailure: `UNAUTHENTICATED` (401) without a session, raised before this handler.
    """
    stored = admission.read(scope, run_id)
    response.headers[CACHE_CONTROL_HEADER] = NO_STORE
    return AnalysisOperationEnvelope(result=_document(stored, timing))


@router.post(
    f"/{{journey_id}}/{OPERATIONS_SEGMENT}/{{run_id}}/retry",
    response_model=AnalysisOperationEnvelope,
    status_code=ACCEPTED_STATUS,
    operation_id="retryJourneyAnalysisOperation",
    summary="Queue one explicit retry of a failed or interrupted operation",
    description=(
        "Continue one failed or interrupted job operation over the exact input versions it pinned. "
        "The retry is the only path that creates a second attempt: a status read, a reload and "
        "every poll never do. A retry that finds a complete, compatible, still-authorised result "
        "over the same pins adopts it instead of paying for another call, so the answer names an "
        "existing run and writes nothing. The request must carry an Idempotency-Key; the same key "
        "answers the attempt it already admitted, and a second key pressed for the same operation "
        "joins the attempt already queued rather than creating a second one. A review operation, "
        "an operation that is still in flight or already finished, a deleted pinned input and one "
        "that moved or was withdrawn are all refused, and nothing is queued. The answer is "
        "uncacheable and carries a Location header addressing the status route of the handle it "
        "names."
    ),
    responses={
        401: {"model": FailureEnvelope, "description": UNAUTHENTICATED_RESPONSE_DESCRIPTION},
        403: {"model": FailureEnvelope, "description": CSRF_RESPONSE_DESCRIPTION},
        404: {"model": FailureEnvelope, "description": NOT_FOUND_RESPONSE_DESCRIPTION},
        409: {"model": FailureEnvelope, "description": RETRY_CONFLICT_RESPONSE_DESCRIPTION},
        422: {"model": FailureEnvelope, "description": RETRY_REJECTED_RESPONSE_DESCRIPTION},
    },
)
async def retry_journey_analysis_operation(
    run_id: RunId,
    response: Response,
    scope: Annotated[Scope, Depends(journey_scope)],
    idempotency_key: IdempotencyKeyHeader,
    clock: Annotated[Callable[[], datetime], Depends(analysis_operation_clock)],
    admission: Annotated[AnalysisOperationAdmission, Depends(analysis_operation_admission)],
    timing: Annotated[AnalysisTimingConfiguration, Depends(analysis_timing_configuration)],
) -> AnalysisOperationEnvelope:
    """Queue one explicit retry of the operation the path names.

    The retry states nothing in a request body: the prior operation's pinned versions *are* the
    request, so there is no untrusted document to read and nothing a client could name differently.
    The admission runs in the threadpool because it re-reads each pinned snapshot and commits three
    rows inside one write transaction. No provider is reached on this path.

    Args:
        run_id: Run identifier of the operation to continue, from the path.
        response: Response the no-store and `Location` headers are attached to.
        scope: Owner and journey the session and the path prove.
        idempotency_key: `Idempotency-Key` header value that makes the retry replayable.
        clock: Source of the retry instant, resolved once per request.
        admission: The admission boundary bound to the application's engine.
        timing: The optional estimate configuration this process composed at startup.

    Returns:
        The success envelope with the handle this retry answers with, uncacheable, plus the
        `Location` header that addresses its status route.

    Raises:
        NotFoundFailure: `NOT_FOUND` (404) if the operation, its journey or a pinned input is not
            visible in the caller's scope, identical to an unknown identifier.
        ValidationFailure: `INVALID_DOCUMENT` (422) when the operation is a review parent or is not
            in a continuable state.
        ConflictFailure: `STALE_VERSION` (409) when a pinned input moved or was withdrawn, or
            `IDEMPOTENCY_CONFLICT` (409) when the key already reserved another retry.
        PermissionFailure: `UNAUTHENTICATED` (401) without a session or `ACCESS_DENIED` (403)
            without the session's `X-CSRF-Token`; both are raised before this handler runs.
    """
    stored = await run_in_threadpool(_retry, admission, scope, run_id, idempotency_key, clock())
    document = _document(stored, timing)
    response.headers[LOCATION_HEADER] = _operation_path(scope, document.run_id)
    response.headers[CACHE_CONTROL_HEADER] = NO_STORE
    return AnalysisOperationEnvelope(result=document)


def _retry(
    admission: AnalysisOperationAdmission,
    scope: Scope,
    run_id: str,
    idempotency_key: str,
    now: datetime,
) -> StoredOperation:
    """Continue one operation and read back the handle the retry answers with.

    The read is what makes the answer the operation's *current* state: a key the server already
    holds returns the attempt it reserved, and an adopted committed result returns that run's row
    as it is now, not a receipt of what the retry did.

    Args:
        admission: The admission boundary bound to the application's engine.
        scope: Authenticated owner and journey.
        run_id: Reserved run identifier of the operation to continue.
        idempotency_key: Replay key the retry is recorded under.
        now: Retry instant supplied by the route's clock.

    Returns:
        The stored operation, with its current summary and published stages.

    Raises:
        NotFoundFailure: If the operation or a pinned input is not visible in this scope.
        ValidationFailure: `INVALID_DOCUMENT` when the operation cannot be continued.
        ConflictFailure: `STALE_VERSION` for a moved or withdrawn pin, or
            `IDEMPOTENCY_CONFLICT` when the key reserved another retry.
        InvalidDocumentFailure: If a stored document or reservation cannot be decoded.
    """
    admitted = admission.retry(scope, run_id, idempotency_key, now=now)
    return admission.read(scope, admitted.run_id)


def _admit(
    admission: AnalysisOperationAdmission,
    scope: Scope,
    request: AdmissionRequest,
    idempotency_key: str,
    now: datetime,
) -> StoredOperation:
    """Admit one operation and read back what was reserved, in one threadpool call.

    The read is what makes a replay answer with the operation's *current* state: a key the server
    already holds returns the run it reserved, and the document below is built from the row as it
    is now, not from what the original start recorded.

    Args:
        admission: The admission boundary bound to the application's engine.
        scope: Authenticated owner and journey.
        request: Kind and saved input identifiers the caller submitted.
        idempotency_key: Replay key the reservation is recorded under.
        now: Admission instant supplied by the route's clock.

    Returns:
        The stored operation, with its current summary and published stages.

    Raises:
        NotFoundFailure: If the journey or a saved input is not visible in this scope.
        ValidationFailure: `INVALID_DOCUMENT` if the request's kind and inputs disagree.
        IdempotencyConflictFailure: If the key already reserved a different intent.
        InvalidDocumentFailure: If a stored document or reservation cannot be decoded.
    """
    admitted = admission.start(scope, request, idempotency_key, now=now)
    return admission.read(scope, admitted.run_id)


def _admission_request(start: AnalysisOperationStartRequest) -> AdmissionRequest:
    """Reduce one validated start document to the admission boundary's request value.

    Args:
        start: Start document this route validated.

    Returns:
        The identifier-only request the admission resolves. The scope is passed separately, so no
        value here can name whose document is analysed.
    """
    return AdmissionRequest(
        kind=start.kind,
        source_id=start.source_id,
        job_source_id=start.job_source_id,
        candidate_source_id=start.candidate_source_id,
    )


def _document(
    stored: StoredOperation, timing: AnalysisTimingConfiguration
) -> AnalysisOperationDocument:
    """Render one stored operation as the closed summary this module publishes.

    Args:
        stored: Operation read back from the registry, with the stages it published.
        timing: The optional estimate configuration this process composed at startup.

    Returns:
        The status document: identity, closed state, revision, instant, pinned inputs, applicable
        stages, the retry statement, the closed error code, the result link and the optional finish
        estimate. Every value comes from the queue row, its run's pins or the profile composition,
        so no member can carry private text.
    """
    summary = stored.summary
    steps = _steps(stored)
    return AnalysisOperationDocument(
        run_id=summary.run_id,
        kind=summary.kind,
        state=summary.state,
        revision=summary.revision,
        updated_at=summary.updated_at,
        inputs=summary.inputs,
        steps=steps,
        retryable=summary.state in RETRYABLE_STATES,
        error_code=summary.error_code,
        result_run_id=_result_run_id(summary, steps),
        estimated_finish_at=_estimated_finish_at(summary, timing),
    )


def _estimated_finish_at(
    summary: AnalysisOperationSummary, timing: AnalysisTimingConfiguration
) -> datetime | None:
    """Return the expected availability of this run's validated result, or `None`.

    Three facts have to hold, and each one is a reason to omit rather than guess: the run is still
    active, the deployment states the model its runs are recorded under, and the profile it loaded
    published a duration for this operation's exact execution fingerprint. The instant is the
    row's own admitted time plus that duration, so it describes this attempt — a retry carries a
    new run and a new admitted instant — and two reads of an unchanged run and profile answer the
    same absolute instant instead of one that drifts with request time.

    Args:
        summary: Operation the estimate is published for, with the admitted instant its queue row
            recorded.
        timing: The optional estimate configuration this process composed at startup.

    Returns:
        The UTC instant, or `None` for a terminal or unknown state, an unconfigured deployment and
        an operation whose fingerprint the profile did not publish.
    """
    if timing.profile is None or timing.model is None or summary.state not in ACTIVE_STATES:
        return None
    fingerprint = TimingFingerprint(
        kind=TIMING_KINDS[summary.kind],
        execution_mode=QUEUED_EXECUTION_MODE,
        model=timing.model,
        pins=EXECUTION_PINS[summary.kind],
        review_strategy=STRATEGIES[summary.kind],
    )
    seconds = profile_estimate(timing.profile, fingerprint)
    if seconds is None:
        # The profile published no group for these pins, so no held-out evidence describes this
        # run's wait. An estimate measured under other pins would be a guess dressed as a signal.
        return None
    return summary.created_at + timedelta(seconds=seconds)


def _steps(stored: StoredOperation) -> dict[str, AnalysisOperationStep]:
    """Render the stage entries one operation publishes.

    The entries are the child rows the registry holds for this operation, keyed by stage, so a
    stage is published exactly when it exists. A job operation is a single stage and has no child
    row until a worker publishes the one that runs it, so its own row stands in for the `job`
    stage: that row carries the state, phase and run the stage would report, and the summary stays
    renderable while the work is still queued.

    Args:
        stored: Operation read back from the registry.

    Returns:
        Stage key to entry, in the workflow's own order.
    """
    entries = {
        child.stage.value: _step(child.state, child.phase, child.run_id)
        for child in stored.stages
        if child.stage is not None
    }
    if stored.summary.kind == "job" and WorkItemStage.JOB.value not in entries:
        summary = stored.summary
        entries[WorkItemStage.JOB.value] = _step(summary.state, summary.phase, summary.run_id)
    return {key: entries[key] for key in STEP_KEYS if key in entries}


def _step(
    state: WorkItemState, phase: WorkItemPhase | None, run_id: RunId | None
) -> AnalysisOperationStep:
    """Build one stage entry from the values a queue row records.

    Args:
        state: Closed state the stage row reports.
        phase: Recorded execution marker, or `None` before one was recorded.
        run_id: Run the stage is carried by, or `None` when it has no attempt yet.

    Returns:
        The stage entry.
    """
    return AnalysisOperationStep(state=state, phase=phase, run_id=run_id)


def _result_run_id(
    summary: AnalysisOperationSummary, steps: dict[str, AnalysisOperationStep]
) -> RunId | None:
    """Return the run whose result the existing detail route can read, when there is one.

    Args:
        summary: Operation the link is published for.
        steps: Stage entries already rendered for it.

    Returns:
        The result stage's run identifier when the operation and that stage both report a completed
        outcome, otherwise `None`. A queued, running or failed operation has no readable result, and
        neither has a review whose gap stage never completed; publishing an identifier in either
        case would send a client to a detail read that must refuse it.
    """
    if summary.state not in RESULT_READY_STATES:
        return None
    result_step = steps.get(RESULT_STAGE[summary.kind].value)
    if result_step is None or result_step.state not in RESULT_READY_STATES:
        return None
    return result_step.run_id


def _operation_path(scope: Scope, run_id: RunId) -> str:
    """Build the status path one start advertises in its `Location` header.

    Args:
        scope: Authenticated owner and journey the operation belongs to; the journey is the one the
            path was requested under.
        run_id: Reserved run identifier of the operation.

    Returns:
        The relative status path, which is the same address the read route serves.
    """
    return f"{ROUTER_PREFIX}/{_bound_journey(scope)}/{OPERATIONS_SEGMENT}/{run_id}"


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
        raise ValueError("an analysis operation route needs a journey-bound scope")
    return journey


def _require_journey(store: RecordStore, scope: Scope) -> None:
    """Prove the journey exists in the caller's scope before the start reads a body.

    The check is the scoped journey projection read the other journey-bound routes perform, so a
    journey of another owner, a journey that does not exist and a journey this owner does not hold
    raise the identical `NotFoundFailure` — and it does so before the media type is inspected or a
    byte of the body is read.

    Args:
        store: Scope-filtered record store.
        scope: Owner and journey the session and the path prove.

    Raises:
        NotFoundFailure: If the journey is not visible in the scope, identical to an unknown one.
        InvalidDocumentFailure: If the stored projection row cannot be typed.
    """
    store.read_journey(scope, _bound_journey(scope))


async def _read_json_body(request: Request) -> bytes:
    """Read one bounded JSON body, refusing another declared type or an oversize one.

    The gate runs only after the session, the CSRF check and the journey's ownership resolved, and
    it never parses what it refuses.

    Args:
        request: Request whose body is read once and never logged or echoed.

    Returns:
        The body bytes, still untrusted; the caller validates them against its own model.

    Raises:
        ValidationFailure: `UNSUPPORTED_MEDIA_TYPE` (415) when the request declares another media
            type, or `PAYLOAD_TOO_LARGE` (413) when the declared or streamed size exceeds the cap.
    """
    if _media_type(request) != JSON_MEDIA_TYPE:
        raise ValidationFailure(
            ErrorCode.UNSUPPORTED_MEDIA_TYPE,
            MEDIA_TYPE_MESSAGE,
            details={"field": "content_type"},
        )
    body = await _bounded_body(request, MAX_START_BODY_BYTES)
    if body is None:
        raise ValidationFailure(
            ErrorCode.PAYLOAD_TOO_LARGE,
            OVERSIZE_MESSAGE,
            details={"field": "body", "limit": MAX_START_BODY_BYTES},
        )
    return body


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
            only read and it happens after the session, the CSRF check and the journey's ownership
            resolved.
        limit: Largest body the caller will accept, in bytes.

    Returns:
        The body, or `None` when the declared or the streamed size exceeded `limit`. On a refusal
        the stream is closed, so no further chunk is read and nothing partial reaches the
        admission.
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


def _start_request(body: bytes) -> AnalysisOperationStartRequest:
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
        return AnalysisOperationStartRequest.model_validate_json(body)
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


def _utc_now() -> datetime:
    """Return the current timezone-aware UTC instant.

    Returns:
        The instant a start records. It is read once per request and never inside a write
        transaction.
    """
    return datetime.now(UTC)
