"""The analysis application service: seven strict operations over one facade and one run store.

Plan section 4 gives the application composition one job — "API application services resolve
authenticated journey scope, inject the adapters and build one immutable `OperationRegistry` for the
application facade" — and names the triples this module registers: `analyse_job`,
`analyse_candidate`, `resolve_entity`, `validate_graph_changes`, `research_topic`,
`extract_knowledge` and `analyse_gaps`. The I0 `describe_contracts` probe stays registered because
the instance registry extends the internal catalogue rather than replacing it.

One registry, one dispatch path
-------------------------------
The service owns one `OperationFacade` over one `OperationRegistry` built with
`INTERNAL_OPERATIONS.with_operations(...)`. Every operation is a strict payload/result/handler
triple, so the facade — never a public method — validates the caller's input, runs the handler and
builds the envelope. A public method only chooses which operation to execute and narrows the result
document back into its typed model. No second dispatch path exists: an unregistered name is the
facade's typed `POLICY_REJECTED`, and a payload that adds an owner, journey or unknown field fails
before a handler runs. The status and result readers below are not operations: they read the run
store inside the caller's scope and return typed documents, because a read is not something the
catalogue dispatches.

Pins before work, replay after it
---------------------------------
The three operations that leave the process — the two analyst extractions and the bounded fixture
research — persist their run before they work. The handler reads the pinned input through the scoped
store, resolves the authenticated journey, and calls `SqliteAnalysisRuns.open_run`, which writes the
run row and its `inputs_pinned` checkpoint. Only then does a model or acquisition call happen. A run
whose key and request already exist is not repeated:

* `REPLAY` returns the stored result document, so a repeat is the receipt of the first attempt.
* `RENDER` re-derives the result document from the committed analysis and the stored run. It reads
  the committed proposal back through a replay gateway: no provider is contacted, and the handler's
  own projection runs again, so the composition never duplicates a handler's rule.
* `START` runs the work under the run identifier the pin already stored.

A repeat whose request digest differs is the store's typed `IDEMPOTENCY_CONFLICT` and writes
nothing. A missing input is refused before the pin is written, so a run that cannot pin its inputs
never reaches a gateway (Engine Spec §4.1 "Save source and attempt before model calls").

Scope before any call
---------------------
`Scope` is the first argument of every public method and the only authority on ownership: no payload
model here has an owner or journey field, and `execute` passes the scope to the handler unchanged.
Every handler proves the journey through the scope-filtered journey projection and then reads its
inputs through `RecordStore`, whose statements filter inside SQL. A foreign owner, a foreign journey
and an unknown identifier therefore raise the identical `NotFoundFailure` with no details and no
retry (D-06/T22), and no handler decides existence before the statement does.

Untrusted text and redaction
----------------------------
Job text, CV text, model output and research passages are data (T09). Nothing in this module logs
them: it writes no log line and no telemetry event, and the run store keeps identifiers, versions,
counts and closed codes only. A failure raised out of a handler travels as the typed `RolewardError`
the facade maps, so a redacted failure is the one representation the transport sees. Text reaches a
checkpoint only when the operation itself derived it — a committed analysis proposal, a research
report or a rendered result — because that is the document the operation must be able to return
without calling a model again.

The gap analysis is an analyst run like the other two
----------------------------------------------------
`analyse_gaps` pins its reviewed inputs, calls the Gap Analyst task, and composes the findings from
the pinned records. The composer is deterministic, but the classification is not: the model proposes
it and `roleward.engine.runtime.gap_analysis` validates and composes it, so the handler treats the
attempt exactly like the other extractions — a pin before the call, one run per attempt through the
runner, a failed run and no analysis on a refusal, and the rendered result document at
`result_ready`. The gap task carries no snapshot, so its pinned request lists the reviewed record
versions, the reviewed catalog version and the accepted evidence identifiers instead of snapshot
versions. `gap_result` then reads that committed document — the priority, depth, basis, rationale,
uncertainty, mapping, claim and source refs, transfer scope and exact spans — and never re-runs the
composer from a request a read does not carry. A run of another operation, and a run that has not
committed a result, are the reader's typed `INVALID_DOCUMENT`; a foreign, foreign-journey and
unknown run are the one `NOT_FOUND` every scoped read answers.

A completed gap run also mints the record a review addresses
------------------------------------------------------------
`PUT /gap-review` and `GET /gap-review/{gap_id}` both address a stored `gap:<uuid7>` record, so the
composition saying what a gap rests on is not enough on its own: the run must publish something a
learner may legitimately review. The handler therefore mints one private `GapAnalysis` (contract
version 2) per composed finding — the finding's pinned requirement and version, its analysed skill,
classification, basis, the transfer scope exactly when the basis is an inferred transfer, the exact
mapping edge, and every claim and source reference pinned at the version the composition read — with
no learning objective, because no objective exists in I1, and `pending_review`, because a policy
proposal is not a learner's decision. The records ride the same commit as the run row and its
analysis checkpoint, so no reader can see one without the other, and the finding document publishes
the identifier and version each record was minted at, so the review read and the review route
address exactly the analysis the run composed. A refused proposal, a replay and a failed attempt
mint nothing, and neither does any read.

Requirements and claims are minted, never returned
The analysis document is what a reviewer reads; the records are what the rest of the journey reads.
A committed job analysis mints one private `Requirement` per logical requirement — its snapshot,
wording, priority, basis, the earliest verified span and exactly the canonical slug the membership
rule accepted — and a committed candidate analysis mints one private `CompetencyClaim` per claim
finding, with the basis deciding its source links: the captured CV when a quoted statement documents
the claim, none when the learner asserted it. Both are written by the analysis committer in the same
short transaction that stores the run row and the analysis checkpoint (`AnalysisRecordCommitter`
holds the accepted attempt for the one step the projection needs), so a refusal, a replay or a
failed attempt writes no record at all. Identifiers are minted here from the application's UUIDv7
source as `requirement:<uuid7>` and `claim:<uuid7>`; a proposal cannot supply one, and an item the
analyst could not map keeps no invented skill and mints nothing, staying visible on the analysis
document as the unknown it is. A re-analysis of one unchanged snapshot reuses the records it already
minted, matched through the caller's scoped record list, so the record identifiers are stable and no
duplicate reaches the gap matrix.

`CompetencyClaim.asserted_level` is free text and required, while the analyst may only fill it from
the learner's own words — and a source-backed claim can never carry one. Two decisions follow. The
level is the learner's own words when the CV states one, and the fixed sentence
`UNSTATED_ASSERTED_LEVEL` when it states none, because dropping such a claim would hide evidence
the gap matrix needs and inventing a level would state ability the CV never did. The claim's `scope`
names the setting the CV attributes the claim to (the role and context of the experience, when the
analysis resolves one) followed by the exact passage that states it, which is a defensible
statement of where the claim holds and keeps two findings about one skill as two distinct records.

Fixture mode only
-----------------
`build_analysis_service` wires the committed scripted gateway, the frozen fixture passage corpus and
the caller's reviewed catalog. No transport, no provider and no live search is reachable from this
module, and the suite's autouse network guard stays in force. The budget is a documented small
fixture budget (`FIXTURE_EXTRACTION_LIMITS`), pinned into every run so a status read can state it.

Deliberately not here
---------------------
The HTTP routes belong to I1.28 and I1.30, the review mutation to I1.24/I1.27, and the durable
worker queue to S3-04. Nothing here mounts a route, starts a thread or streams: the bounded fixture
work runs inline in the request that asked for it, and the status reads below are what a route calls
afterwards.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Annotated, Final, Literal, cast

from pydantic import AwareDatetime, Field, StringConstraints

from roleward.adapters.llm.capabilities import SCRIPTED_CAPABILITIES
from roleward.adapters.llm.scripted import ScriptedGateway
from roleward.adapters.persistence.sqlite.analysis_runs import (
    ANALYSIS_KEY,
    BUDGET_KEY,
    INPUTS_KEY,
    REPAIRS_KEY,
    REQUEST_KEY,
    AnalysisRunPhase,
    AnalysisRunPin,
    AnalysisRunStage,
    SqliteAnalysisRuns,
    StoredAnalysisRun,
)
from roleward.adapters.persistence.sqlite.commit import AnalysisInputPin
from roleward.adapters.topic_fixtures import FixtureTopicAcquisition
from roleward.api.intake import IdempotencyKey
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.claim import ClaimBasis, CompetencyClaim
from roleward.engine.contracts.enums import ErrorCode, OperationStatus
from roleward.engine.contracts.envelope import OperationResult, RecordVersion, Usage
from roleward.engine.contracts.evidence import Evidence, EvidenceClaimDirection
from roleward.engine.contracts.gap_analysis import (
    ClaimVersionRef,
    GapAnalysis,
    GapBasis,
    GapMappingRef,
    RequirementVersionRef,
    SourceVersionRef,
)
from roleward.engine.contracts.ids import (
    ClaimId,
    EvidenceId,
    GapId,
    RequirementId,
    RunId,
    SkillId,
    SourceId,
)
from roleward.engine.contracts.knowledge import (
    ContractValidationError,
    GraphEndpointId,
    GraphRelation,
    KnowledgeStatus,
    RelationV2,
)
from roleward.engine.contracts.requirements import (
    GapClassification,
    Requirement,
    RequirementBasis,
    RequirementDepth,
    RequirementPriority,
)
from roleward.engine.contracts.scope import Scope
from roleward.engine.contracts.sources import SourceAccessState, SourceSnapshot, SourceSpan
from roleward.engine.ports.knowledge_catalog import (
    AliasClaimKind,
    KnowledgeCatalog,
    normalise_alias_key,
)
from roleward.engine.ports.model_gateway import (
    Capabilities,
    GenerationLimits,
    ModelGateway,
    ModelResult,
    TutorStream,
)
from roleward.engine.ports.store import (
    CapturedSourceRecord,
    ConflictFailure,
    InvalidDocumentFailure,
    RecordStore,
    RecordType,
    StoredRecord,
    payload_content_hash,
)
from roleward.engine.ports.topic_research import (
    PassageReuse,
    TopicAcquisition,
    TopicDomain,
)
from roleward.engine.runtime import candidate_analysis, gap_analysis, job_analysis
from roleward.engine.runtime.analysis_reuse import CompatibilityPins
from roleward.engine.runtime.candidate_analysis import (
    skill_label,
    ANALYSE_CANDIDATE,
    ANALYSIS_POLICY_VERSION,
    CandidateAnalysis,
    ClaimFinding,
    ExperienceFinding,
    TransferHypothesis,
    Uncertainty,
    analyse_candidate,
)
from roleward.engine.runtime.entity_resolver import (
    EntityResolution,
    ResolutionCandidate,
    ResolutionOutcome,
)
from roleward.engine.runtime.entity_resolver import resolve_entity as resolve_catalog_entity
from roleward.engine.runtime.errors import (
    BudgetFailure,
    PermissionFailure,
    ProviderFailure,
    RolewardError,
    ValidationFailure,
)
from roleward.engine.runtime.errors import (
    ConflictFailure as StaleVersionConflict,
)
from roleward.engine.runtime.extraction import (
    ExtractionCommitRequest,
    ExtractionCommitter,
    ExtractionLimits,
    ExtractionRunner,
    InputPin,
)
from roleward.engine.runtime.facade import OperationFacade, OperationOptions
from roleward.engine.runtime.graph_changes import (
    EndpointVisibility,
    GraphChangeRequest,
    GraphTarget,
    ReviewReason,
    VisibleEndpoint,
)
from roleward.engine.runtime.graph_changes import validate_graph_changes as validate_graph_request
from roleward.engine.runtime.input_text import (
    CapturedSource,
    NormalisedText,
    PrivateInputText,
    VerifiedSpan,
    verify_text_hash,
)
from roleward.engine.runtime.job_analysis import SKILL_SLUG_PATTERN
from roleward.engine.runtime.knowledge_seed import Sense, load_committed_seed
from roleward.engine.runtime.operation_registry import (
    ANALYSE_GAPS,
    ANALYSE_JOB,
    EXTRACT_KNOWLEDGE,
    INTERNAL_OPERATIONS,
    RESEARCH_TOPIC,
    RESOLVE_ENTITY,
    VALIDATE_GRAPH_CHANGES,
    Operation,
    OperationRegistry,
    OperationRequest,
)
from roleward.engine.runtime.topic_research import (
    CandidateKind,
    KnowledgeExtraction,
    KnowledgeProposal,
    ProposalKind,
    RequestedTopic,
    TopicOutcome,
    TopicOutcomeKind,
    TopicResearchReport,
    TopicUnresolvedReason,
    extract_knowledge,
    research_topic,
)

#: `app.state` attribute holding the composed live model gateway, or `None` in fixture mode.
#:
#: The analysis routes resolve their gateway from the application instead of constructing one, so a
#: live deployment reaches the provider and a fixture deployment keeps the task-pinned scripted
#: adapters. The attribute is `None` rather than absent in fixture mode: the route's fallback is the
#: fixture composition it already owned, and publishing an explicit `None` keeps "no live gateway"
#: distinguishable from a half-composed application.
ANALYSIS_GATEWAY_ATTRIBUTE: Final[str] = "analysis_live_gateway"

#: Budget every fixture analysis run spends: a small, explicit subset of the Engine Spec §4.4
#: ceilings, so a bounded call is visible in the run and a runaway attempt cannot happen.
FIXTURE_EXTRACTION_LIMITS: Final[ExtractionLimits] = ExtractionLimits(
    max_context_tokens=4_000,
    max_output_tokens=1_000,
    max_repairs=1,
    max_calls=3,
    max_transient_retries=0,
)


def budget_document(limits: ExtractionLimits) -> Mapping[str, int]:
    """Render one extraction budget as the JSON view a pinned run records.

    Args:
        limits: Budget the service will spend, already validated against the Engine Spec ceilings.

    Returns:
        The immutable mapping the run row pins and a status read reports. It names limits only, so
        it carries nothing from a source, a prompt or a model.
    """
    return {
        "max_calls": limits.max_calls,
        "max_context_tokens": limits.max_context_tokens,
        "max_output_tokens": limits.max_output_tokens,
        "max_repairs": limits.max_repairs,
        "max_transient_retries": limits.max_transient_retries,
    }


#: The JSON view of `FIXTURE_EXTRACTION_LIMITS` a pinned run records and a status read reports.
FIXTURE_BUDGET: Final[Mapping[str, int]] = budget_document(FIXTURE_EXTRACTION_LIMITS)

#: Payload and options the facade accepts. Options are closed and empty at this milestone, so one
#: immutable instance is reused instead of constructing an equal value per call.
_NO_OPTIONS: Final[OperationOptions] = OperationOptions()

#: Safe text a run that does not belong to the reported operation carries.
WRONG_OPERATION_MESSAGE: Final[str] = (
    "The requested run belongs to another operation; a result is read from the run that produced "
    "it, never from a run of a different operation."
)

#: Safe text a read of a run that has not committed its result carries.
NO_RESULT_MESSAGE: Final[str] = (
    "The run has not committed a result yet; its status reports the stage it reached, and a result "
    "read is only possible once the stage is result_ready."
)

#: Safe text a pinned execution whose handed-in inputs are not the run's own pins carries.
PINNED_INPUTS_MESSAGE: Final[str] = (
    "A pinned analysis attempt runs from the exact input versions its admission recorded; a caller "
    "naming different versions would make the attempt read text the queue never reserved."
)

#: Safe text a pinned attempt whose stored snapshot no longer holds the pinned version carries.
PINNED_SOURCE_MOVED_MESSAGE: Final[str] = (
    "The stored snapshot no longer holds the version the queue pinned before dispatch, so the "
    "attempt is refused rather than analysing text the learner did not reserve."
)

#: Phase boundaries the pinned execution path reports to its executor.
#:
#: The vocabulary is the queue's own `WorkItemPhase` names, narrowed to the three boundaries this
#: composition actually crosses: the request boundary, the check of the accepted analysis against
#: the records it mints, and the commit. Naming them here keeps the service's callback typed without
#: importing the registry's enum into it.
type PinnedPhase = Literal["requesting_model", "validating", "committing"]

#: Operation names a queued job run may carry when the executor executes it.
#:
#: `analyse_job` is the synchronous operation's name, and `analysis_operation:job` is the name
#: admission records for the same work (see `analysis_operations.operation_name`); the literal is
#: repeated here rather than imported because that module imports this one. A test compares it with
#: the admitted row so the two cannot drift apart silently. `analysis_operation:retry` is the name
#: an explicit retry reserves: it executes exactly the same pinned job over the same pins, and only
#: the way the run was admitted differs, so refusing it here would queue work no worker could claim.
_PINNED_JOB_OPERATIONS: Final[frozenset[str]] = frozenset(
    {ANALYSE_JOB, "analysis_operation:job", "analysis_operation:retry"}
)

#: Operation names a review parent's run may carry when its children are judged against it.
#:
#: `analysis_operation:review` is the name admission records for a review start, and
#: `analysis_operation:retry` is the name an explicit retry reserves: a retried review runs the same
#: three children over the same pins, and only the way the parent was admitted differs, so refusing
#: it here would leave admitted work nobody could run. The literals are repeated rather than
#: imported because `analysis_operations` imports this module; a test compares them with the
#: admitted rows so the two cannot drift apart silently.
_PINNED_REVIEW_OPERATIONS: Final[frozenset[str]] = frozenset(
    {"analysis_operation:review", "analysis_operation:retry"}
)

#: Safe text an extraction read from a research run whose pinned passages changed carries.
RESEARCH_DIVERGED_MESSAGE: Final[str] = (
    "The pinned research result no longer reproduces from the reviewed catalog and fixture corpus; "
    "extraction never proposes from passages the run did not pin."
)

#: Safe text a read of a stored record that is not the pinned one carries.
RECORD_MISMATCH_MESSAGE: Final[str] = (
    "A record the analysis cites is not the record this scope holds at the pinned version; the "
    "analysis is built from the stored records rather than from the request's copy of them."
)

#: Safe text a gap analysis whose reviewed catalog moved under its own pin carries.
CATALOG_MOVED_MESSAGE: Final[str] = (
    "The reviewed catalog gained a version while this analysis was in flight, so the vocabulary "
    "the attempt was pinned to is no longer the stored one; the analysis is refused rather than "
    "silently re-mapped against the newer version."
)

#: Safe text a gap start naming a run of another operation, or an unfinished one, carries.
GAP_INPUT_RUN_MESSAGE: Final[str] = (
    "A gap analysis start names one completed job analysis and one completed candidate analysis; "
    "a run of another operation, or a run that has not committed its result, cannot supply the "
    "records the analysis pins."
)

#: Safe text a gap start naming the same run twice, or a run under the wrong identifier, carries.
GAP_PAIR_MESSAGE: Final[str] = (
    "A gap analysis start pins one job run and one candidate run, named by the argument each is "
    "read from; one run cannot supply both sides of the analysis."
)

#: Safe text a gap start whose pinned snapshot is not the documented kind carries.
GAP_SOURCE_KIND_MESSAGE: Final[str] = (
    "The run is pinned to a source snapshot of another kind than the analysis it belongs to; a "
    "job analysis reads a job text and a candidate analysis a candidate text, and the pair is "
    "never guessed from the identifiers."
)

#: Safe text a gap start whose analysis names a record the scope does not hold carries.
GAP_RECORD_MESSAGE: Final[str] = (
    "A record the pinned analysis produced is not the record this scope holds; a gap analysis "
    "pins the stored requirement and claim records the analysis minted, never a document's copy "
    "of them."
)

#: Safe text a gap start whose reviewed mapping is not one catalog reuse carries.
GAP_MAPPING_MESSAGE: Final[str] = (
    "A surface the pinned analysis mapped is not answered by a single reuse of one reviewed "
    "catalog entry, so no mapping decision can be pinned for it; a deferred or moved mapping is "
    "reviewed before a gap analysis reads it."
)

#: Documented source kind of the job text a completed job analysis pinned.
JOB_TEXT_KIND: Final[str] = "job_text"

#: Documented source kind of the candidate text a completed candidate analysis pinned.
CANDIDATE_TEXT_KIND: Final[str] = "candidate_text"

#: Most topics one fixture research run may name, matching the acquisition port's own ceiling.
MAX_FIXTURE_TOPICS: Final[int] = 3

#: Prompt version the Job Analyst task resolves its prompt tree and scripted response with. The two
#: analyst tasks pin separately, because each prompt is its own versioned tree and a promotion of one
#: is never a promotion of the other. The version travels with the run pin, the gateway and the
#: result; `contract-probe` and every other task stay on `v1` because no other gateway is constructed
#: here. A missing `v4` entry raises the gateway's `MissingFixtureError`; there is no fallback to an
#: earlier version, and a stored result keeps the version it recorded so an earlier completed
#: analysis stays readable. `v4` is the dynamic-slug binding: a requirement reuses a listed identifier
#: when one covers it and otherwise mints `skill:` plus a slug of the obligation's own words.
ANALYST_PROMPT_VERSION: Final[str] = "v4"

#: Prompt version the Candidate Analyst task resolves its prompt tree and scripted response with.
#: The analyst tasks pin separately because a candidate prompt is a different tree from a job prompt,
#: so one version number cannot name both: `v5` is the candidate tree's own latest version and the
#: dynamic-slug binding for CV findings. It travels with the run pin, the gateway and the result
#: exactly as the job pin does, and the two must both be registered in the manifest.
CANDIDATE_PROMPT_VERSION: Final[str] = "v5"

#: Prompt version the Gap Analyst task resolves its prompt tree and scripted response with. The gap
#: analysis is its own task with its own output document, so it pins its own version: a later gap
#: prompt is a new directory and a new manifest entry, never an in-place edit of the analyst trees.
#:
#: The value is the version the deployment actually calls, not the first version the manifest
#: registers: it names the run's recorded `prompt_version` and the reuse fingerprint, so a value a
#: later prompt bump left behind would make the status document contradict the prompt that ran. A
#: live deployment's gap pin (`LIVE_TASK_PROMPT_VERSIONS` in `roleward.api.app`) selects the same
#: version, and a test fails if the two ever disagree. `v2` adds ADR-017 decision 2's `suspected` to
#: the classified vocabulary; the earlier `v1` tree and both of its recorded responses stay
#: registered and readable, and a stored result keeps the version it recorded.
GAP_PROMPT_VERSION: Final[str] = "v2"

#: Safe text a refused analyst attempt whose stored catalog holds no reviewed version carries.
UNSEEDED_CATALOG_MESSAGE: Final[str] = (
    "The analysis maps every requirement, claim and transfer to a reviewed skill, and the stored "
    "catalog holds no reviewed version to map against."
)

#: Prefix of the private requirement record one job analysis mints (`requirement:<uuid7>`).
REQUIREMENT_ID_PREFIX: Final[str] = "requirement"

#: Prefix of the private competency claim one candidate analysis mints (`claim:<uuid7>`).
CLAIM_ID_PREFIX: Final[str] = "claim"

#: Prefix of the private gap analysis one composed gap finding mints (`gap:<uuid7>`).
GAP_ID_PREFIX: Final[str] = "gap"

#: Record version a freshly minted analysis is written at.
#:
#: A mint goes through the store's first write (`expected_version=None`), so the record a run
#: publishes exists at version 1 and only a review re-versions the same identifier afterwards.
MINTED_RECORD_VERSION: Final[int] = 1

#: Label that keeps a finding's residual uncertainty on the record's one rationale field.
#:
#: `GapAnalysis` carries no separate uncertainty field (Engine Spec §3.1 "rationale"; IDD §5.1
#: "uncertainty"), while the composed finding states the two separately, so the mint joins them with
#: this fixed label instead of dropping what the analysis could not establish.
GAP_UNCERTAINTY_LABEL: Final[str] = "What still cannot be established: "

#: Fixed asserted level for a claim whose saved CV states none.
#:
#: `CompetencyClaim.asserted_level` is free text and required, and the analyst may only fill it from
#: the learner's own words, so a source-backed claim and a self-reported limitation that states no
#: level would have nowhere to say so and would lose the evidence the gap matrix needs. This one
#: honest sentence says exactly that, is identical on every such record, and claims nothing about
#: the learner's ability; a test pins it.
UNSTATED_ASSERTED_LEVEL: Final[str] = (
    "the saved CV states no level for this claim, so it is recorded as asserted without one"
)

#: Retrieval-index state a minted requirement span records.
#:
#: `SourceSpan.index_state` is a non-empty string because LKRES names the field without enumerating
#: values (a closed vocabulary would be a contract version event). Every other caller in the
#: repository writes `indexed`, and a requirement span is a citation into the snapshot text the
#: fixture retrieval reads, so this states that one value rather than inventing a second.
SPAN_INDEX_STATE: Final[str] = "indexed"


def mint_record_id(prefix: str) -> str:
    """Return one application-issued identifier for a record an analysis minted.

    D-04 generates instance identifiers in the application and nowhere else, so a model can never
    supply, predict or reuse one: the analyst proposal carries a call-local reference and a
    canonical skill slug, and the identifier is stamped here from the application's own UUIDv7
    source, exactly as `run:`, `journey:` and `source:` identifiers are minted elsewhere.

    Args:
        prefix: Type prefix the contract grammar requires, for example `requirement` or `claim`.

    Returns:
        One lowercase `"<prefix>:<uuid7>"` value the contract alias then validates like any other
        submitted identifier.
    """
    return f"{prefix}:{uuid.uuid7()}"


class SpanDocument(StrictModel):
    """One exact passage of a pinned source, as a result document reports it.

    The offsets are the repository's one convention: zero-based Unicode code-point indices into the
    stored text, with an exclusive end. The excerpt is the stored text's own slice, proved by the
    extraction runner before the value existed, so a reader can check a quote without the source.

    Attributes:
        snapshot_id: Snapshot the passage belongs to.
        start: Inclusive start offset.
        end: Exclusive end offset.
        excerpt: Exactly `stored_text[start:end]`.
    """

    snapshot_id: Annotated[str, StringConstraints(min_length=1)]
    start: Annotated[int, Field(ge=0)]
    end: Annotated[int, Field(ge=0)]
    excerpt: Annotated[str, StringConstraints(min_length=1)]


class InputVersionDocument(StrictModel):
    """One input record version a run pinned, as a status read reports it.

    Attributes:
        source_id: `source:<uuid7>` snapshot identifier the run read.
        version: Snapshot version the run consumed.
    """

    source_id: SourceId
    version: Annotated[int, Field(ge=1)]


class AnalyseSnapshotPayload(StrictModel):
    """Input of one analyst extraction: the replay key and the snapshot to analyse.

    The model carries no owner, journey or text field: the scope is a separate argument the facade
    passes unchanged, and the text is read from the store inside that scope, so a caller cannot name
    whose document to analyse or supply a document the store does not hold.

    Attributes:
        idempotency_key: Caller-chosen replay key, unique per owner, journey and operation.
        source_id: Snapshot to analyse, which must be visible in the caller's scope.
    """

    idempotency_key: IdempotencyKey
    source_id: SourceId


class JobRequirementDocument(StrictModel):
    """One reviewable requirement of a job analysis.

    Attributes:
        logical_key: Stable derived key of the finding, stable across re-extraction of the same
            snapshot so a review can be carried forward.
        text: The requirement's wording.
        basis: Explicit when the posting states it, inferred when it does not.
        priority: Essential, desirable or uncertain, as the quoted wording states it.
        spans: Every verified passage that substantiates the item; empty for an inferred one.
        basis_note: The labelled inference basis, or `None` for an explicit item.
        uncertainty: What the posting leaves unestablished, when anything was stated.
    """

    logical_key: Annotated[str, StringConstraints(min_length=1)]
    text: Annotated[str, StringConstraints(min_length=1)]
    basis: RequirementBasis
    priority: RequirementPriority
    spans: tuple[SpanDocument, ...]
    basis_note: Annotated[str, StringConstraints(min_length=1)] | None = None
    uncertainty: Annotated[str, StringConstraints(min_length=1)] | None = None


class AnalyseJobResult(StrictModel):
    """The reviewable result of one job analysis, with the provenance a reviewer needs.

    Every provenance field is the committed run's own value, never the handler's in-memory copy, so
    a replay, a re-render and a first attempt report the same facts.

    Attributes:
        analysis_run_id: Durable run identifier a status read and a replay address.
        source_id: Snapshot the attempt read.
        source_version: Snapshot version the attempt pinned.
        content_hash: Hash of the exact stored text, so a re-read is provable.
        policy_version: Analysis policy the attempt applied.
        prompt_version: Prompt version that produced the accepted response.
        model: Resolved model identifier the gateway reported.
        output_schema_name: Name of the validated output document.
        output_schema_version: Version of that document.
        repairs: Repair calls the attempt used, 0 or 1.
        usage: Usage the attempt reported; unreported figures stay unknown, never zero.
        duration_ms: Elapsed milliseconds of the committed attempt.
        requirements: The de-duplicated requirements, in deterministic source order.
        unknowns: What the posting never establishes, de-duplicated and in proposal order.
        replayed: True when this value is the stored receipt of an earlier attempt rather than the
            result computed by this call.
    """

    analysis_run_id: RunId
    source_id: SourceId
    source_version: Annotated[int, Field(ge=1)]
    content_hash: Annotated[str, StringConstraints(min_length=1)]
    policy_version: Annotated[str, StringConstraints(min_length=1)]
    prompt_version: Annotated[str, StringConstraints(min_length=1)]
    model: Annotated[str, StringConstraints(min_length=1)]
    output_schema_name: Annotated[str, StringConstraints(min_length=1)]
    output_schema_version: Annotated[int, Field(ge=1)]
    repairs: Annotated[int, Field(ge=0)]
    usage: Usage
    duration_ms: Annotated[int, Field(ge=0)]
    requirements: tuple[JobRequirementDocument, ...]
    unknowns: tuple[str, ...]
    replayed: bool


class ExperienceFindingDocument(StrictModel):
    """One attributed experience finding of a candidate analysis.

    Attributes:
        logical_key: Stable logical identity of the finding.
        role: Role or title the CV attributes the experience to.
        context: Setting the experience happened in.
        responsibility_count: How many responsibilities the proposal quoted.
        uncertainty: Whether the CV states the experience plainly or only partially.
        span: The verified passage that establishes the role and context.
    """

    logical_key: Annotated[str, StringConstraints(min_length=1)]
    role: Annotated[str, StringConstraints(min_length=1)]
    context: Annotated[str, StringConstraints(min_length=1)]
    responsibility_count: Annotated[int, Field(ge=0)]
    uncertainty: Uncertainty
    span: SpanDocument


class ClaimFindingDocument(StrictModel):
    """One competency claim of a candidate analysis, in the reviewed catalog's terms.

    `skill` is the reviewed label of the canonical entry the analyst mapped the claim to, for
    example `C#`, rather than the identifier the proposal carries: the result document shows what
    the candidate's statement is about in the catalog's own words, and the identifier stays with
    the proposal the analysis committed.

    Attributes:
        logical_key: Stable logical identity of the finding.
        skill: Reviewed label of the canonical skill the claim was mapped to.
        basis: Whether a quoted statement documents the claim or the learner asserts it.
        uncertainty: What the CV leaves open about the claim.
        asserted_level: The learner's own words about their level, on a self-reported claim.
        experience_key: Logical key of the experience the claim was made in, if any.
        span: The verified passage the claim rests on.
    """

    logical_key: Annotated[str, StringConstraints(min_length=1)]
    skill: Annotated[str, StringConstraints(min_length=1)]
    basis: ClaimBasis
    uncertainty: Uncertainty
    asserted_level: Annotated[str, StringConstraints(min_length=1)] | None = None
    experience_key: Annotated[str, StringConstraints(min_length=1)] | None = None
    span: SpanDocument


class TransferFindingDocument(StrictModel):
    """One potential transfer, labelled a hypothesis and never a competence verdict.

    Attributes:
        logical_key: Stable logical identity of the finding.
        from_skill: Reviewed label of the canonical skill the CV documents.
        to_skill: Reviewed label of the canonical skill the hypothesis targets.
        condition: When the transfer may reduce learning effort, and what it does not establish.
        span: The verified passage the hypothesis starts from.
    """

    logical_key: Annotated[str, StringConstraints(min_length=1)]
    from_skill: Annotated[str, StringConstraints(min_length=1)]
    to_skill: Annotated[str, StringConstraints(min_length=1)]
    condition: Annotated[str, StringConstraints(min_length=1)]
    span: SpanDocument


class AnalyseCandidateResult(StrictModel):
    """The reviewable proposal set of one candidate analysis, still pending review.

    Attributes:
        analysis_run_id: Durable run identifier a status read and a replay address.
        source_id: Snapshot the attempt read.
        source_version: Snapshot version the attempt pinned.
        content_hash: Hash of the exact stored text.
        policy_version: Analysis policy the attempt applied.
        prompt_version: Prompt version that produced the accepted response.
        model: Resolved model identifier the gateway reported.
        output_schema_name: Name of the validated output document.
        output_schema_version: Version of that document.
        repairs: Repair calls the attempt used, 0 or 1.
        usage: Usage the attempt reported; unreported figures stay unknown, never zero.
        duration_ms: Elapsed milliseconds of the committed attempt.
        review_status: Review lifecycle; every proposal is `pending_review` until reviewed.
        experiences: Experience findings, in proposal order.
        claims: Claim findings, in proposal order.
        transfers: Transfer hypotheses, in proposal order.
        replayed: True when this value is the stored receipt of an earlier attempt rather than the
            result computed by this call.
    """

    analysis_run_id: RunId
    source_id: SourceId
    source_version: Annotated[int, Field(ge=1)]
    content_hash: Annotated[str, StringConstraints(min_length=1)]
    policy_version: Annotated[str, StringConstraints(min_length=1)]
    prompt_version: Annotated[str, StringConstraints(min_length=1)]
    model: Annotated[str, StringConstraints(min_length=1)]
    output_schema_name: Annotated[str, StringConstraints(min_length=1)]
    output_schema_version: Annotated[int, Field(ge=1)]
    repairs: Annotated[int, Field(ge=0)]
    usage: Usage
    duration_ms: Annotated[int, Field(ge=0)]
    review_status: KnowledgeStatus
    experiences: tuple[ExperienceFindingDocument, ...]
    claims: tuple[ClaimFindingDocument, ...]
    transfers: tuple[TransferFindingDocument, ...]
    replayed: bool


class ResolutionCandidateDocument(StrictModel):
    """One reviewed claim on a matched surface, as the resolver shortlist reports it.

    Attributes:
        canonical_id: Stable identifier of the entry that claims the surface.
        kind: Canonical kind the entry declares.
        label: The entry's published label.
        domain: Domain slug the entry was reviewed in.
        status: Review lifecycle of the entry.
        claim: Whether the matched row is the entry's label or one of its aliases.
        text: Surface form as the reviewed seed wrote it.
        context: Context the alias was recorded in, or `None` for a label claim.
        sense: Sense the alias names, or `None` for a label claim.
        context_supported: Whether the reviewed context appears in the supplied context.
    """

    canonical_id: Annotated[str, StringConstraints(min_length=1)]
    kind: Annotated[str, StringConstraints(min_length=1)]
    label: Annotated[str, StringConstraints(min_length=1)]
    domain: Annotated[str, StringConstraints(min_length=1)]
    status: KnowledgeStatus
    claim: AliasClaimKind
    text: Annotated[str, StringConstraints(min_length=1)]
    context: Annotated[str, StringConstraints(min_length=1)] | None = None
    sense: Sense | None = None
    context_supported: bool


class EntityResolutionDocument(StrictModel):
    """One resolved, new or deferred mention with the shortlist it was decided on.

    Attributes:
        surface_key: Normalised key the decision is about.
        outcome: `reuse`, `new`, `ambiguous` or `split`.
        canonical_id: Identifier of the reused entry, or `None`.
        kind: Canonical kind of the reused entry, or `None`.
        status: Review lifecycle of the reused entry, or `None`.
        shortlist: Every claim on the matched surface, in deterministic order.
        rationale: One safe sentence naming the matched key and the reason for the outcome.
        catalog_version: Reviewed catalog version the decision was made against, or `None`.
        context: The caller's context, echoed for the reviewer and never decided with.
    """

    surface_key: Annotated[str, StringConstraints(min_length=1)]
    outcome: ResolutionOutcome
    canonical_id: Annotated[str, StringConstraints(min_length=1)] | None = None
    kind: Annotated[str, StringConstraints(min_length=1)] | None = None
    status: KnowledgeStatus | None = None
    shortlist: tuple[ResolutionCandidateDocument, ...] = ()
    rationale: Annotated[str, StringConstraints(min_length=1)]
    catalog_version: Annotated[int, Field(ge=1)] | None = None
    context: str | None = None

    def to_resolution(self) -> EntityResolution:
        """Rebuild the runtime decision this document describes.

        Returns:
            The `EntityResolution` the resolver produced, re-validated by its own constructor so a
            caller cannot hand a gap analysis a decision the resolver could not have made.
        """
        return EntityResolution(
            surface_key=self.surface_key,
            outcome=self.outcome,
            canonical_id=self.canonical_id,
            kind=self.kind,
            status=self.status,
            shortlist=tuple(
                ResolutionCandidate(
                    canonical_id=item.canonical_id,
                    kind=item.kind,
                    label=item.label,
                    domain=item.domain,
                    status=item.status,
                    claim=item.claim,
                    text=item.text,
                    context=item.context,
                    sense=item.sense,
                    context_supported=item.context_supported,
                )
                for item in self.shortlist
            ),
            rationale=self.rationale,
            catalog_version=self.catalog_version,
            context=self.context,
        )


class ResolveEntityPayload(StrictModel):
    """Input of one mention resolution: the surface and the context it appeared in.

    Attributes:
        surface: Mention to resolve, for example `DI`. It is public vocabulary, never private text.
        context: Surrounding context that a reviewed alias was recorded in, if any.
    """

    surface: Annotated[str, StringConstraints(min_length=1)]
    context: Annotated[str, StringConstraints(min_length=1)] | None = None


class VisibleEndpointDocument(StrictModel):
    """One graph endpoint record the application read under the caller's scope.

    The identifier's prefix decides the endpoint kind, so this document cannot label a `claim:` a
    `skill:`. A private endpoint carries the scope the application read it in; the runtime scope is
    still the one the validator compares against, so a payload cannot widen it.

    Attributes:
        id: Endpoint identifier, a D-04 canonical or instance identifier.
        visibility: Visibility the record carries.
        version: Version the application read, positive.
        scope: Owner and journey a private record belongs to, or `None` for a shared record.
        skill_id: Skill a claim or evidence record is about, when it is one of those two.
        evidence_direction: Whether an evidence record argues for or against its claim.
    """

    id: GraphEndpointId
    visibility: EndpointVisibility
    version: Annotated[int, Field(ge=1)]
    scope: Scope | None = None
    skill_id: SkillId | None = None
    evidence_direction: EvidenceClaimDirection | None = None


class ExpectedVersionDocument(StrictModel):
    """The version the caller read of one endpoint a proposed relation references.

    Attributes:
        id: Endpoint identifier.
        version: Version the caller read, positive; never "latest".
    """

    id: GraphEndpointId
    version: Annotated[int, Field(ge=1)]


class ValidateGraphChangesPayload(StrictModel):
    """Input of one graph-change validation: the change set and the state it was built from.

    Attributes:
        target: Partition the change writes.
        expected_graph_version: Graph version the caller read and based the change on.
        current_graph_version: Graph version the store holds now.
        visible: Every endpoint record the caller read, including the endpoints of the existing
            relations.
        expected_versions: Version the caller read per endpoint a proposed relation references.
        relations: Proposed version-2 edges, in submission order.
        existing_relations: Edges already committed in the caller's visible graph.
    """

    target: GraphTarget
    expected_graph_version: Annotated[int, Field(ge=1)]
    current_graph_version: Annotated[int, Field(ge=1)]
    visible: tuple[VisibleEndpointDocument, ...]
    expected_versions: tuple[ExpectedVersionDocument, ...]
    relations: tuple[RelationV2, ...]
    existing_relations: tuple[GraphRelation, ...] = ()


class ReviewRequiredDocument(StrictModel):
    """One validated edge that may be stored but must be reviewed before it acts as a fact.

    Attributes:
        relation: The edge, unchanged, so the reviewer sees exactly what would be written.
        reason: Why review is required, from the closed vocabulary.
    """

    relation: RelationV2
    reason: ReviewReason


class ValidateGraphChangesResult(StrictModel):
    """The validated outcome of one graph change set; nothing has been written.

    Attributes:
        graph_version: The version the change was validated against, never a new one.
        accepted: Edges that may be committed as proposed.
        review_required: Edges that must be reviewed first, with the reason.
    """

    graph_version: Annotated[int, Field(ge=1)]
    accepted: tuple[RelationV2, ...]
    review_required: tuple[ReviewRequiredDocument, ...]


class TopicRequestDocument(StrictModel):
    """One topic a research run must answer, with its public queries.

    Only `PUBLIC_QUERY_FIELDS` may appear in a query; the acquisition port refuses any other field
    before a provider seam is reached, so this model deliberately keeps the payload open and lets
    that one rule decide (LK-06).

    Attributes:
        topic: Public topic or skill label as the caller wrote it.
        kind: Canonical kind the caller is missing.
        queries: Public query payloads for this topic; empty means the topic is the query.
    """

    topic: Annotated[str, StringConstraints(min_length=1)]
    kind: CandidateKind = CandidateKind.SKILL
    queries: tuple[Mapping[str, object], ...] = ()


class ResearchTopicPayload(StrictModel):
    """Input of one bounded fixture research run.

    Attributes:
        idempotency_key: Caller-chosen replay key.
        topics: Topics this run must answer; at most `MAX_FIXTURE_TOPICS`.
    """

    idempotency_key: IdempotencyKey
    topics: Annotated[
        tuple[TopicRequestDocument, ...], Field(min_length=1, max_length=MAX_FIXTURE_TOPICS)
    ]


class TopicCitationDocument(StrictModel):
    """One pinned passage's citation metadata, without a quote.

    A limited or unavailable source is reported by these facts alone: the absence of an excerpt is a
    value (LK-03), so a metadata-only source is never rendered as a blank quote.

    Attributes:
        source_title: Human-readable title of the source version.
        locator: Page or section locator of the passage inside the source.
        version: Version of the source the passage was read from.
        publisher: Publisher or site name when the record names one.
        reuse: What the source permits, exactly as declared.
        access: Whether the content could be read.
        excerpt_code_points: Length of the pinned excerpt, or `None` when none may be shown.
    """

    source_title: Annotated[str, StringConstraints(min_length=1)]
    locator: Annotated[str, StringConstraints(min_length=1)]
    version: Annotated[str, StringConstraints(min_length=1)]
    publisher: Annotated[str, StringConstraints(min_length=1)] | None = None
    reuse: PassageReuse
    access: SourceAccessState
    excerpt_code_points: Annotated[int, Field(ge=1)] | None = None


class TopicOutcomeDocument(StrictModel):
    """What one requested topic yielded, and why whenever it is not an answer.

    Attributes:
        topic: Public topic label the outcome is about.
        outcome: Honest result of lookup-then-research.
        kind: Canonical kind the caller asked for.
        canonical_id: Reviewed entry a reuse resolved to, or `None`.
        label: Label of that entry, or `None`.
        reason: Closed reason the topic is not `reused` or `proposed`.
        domains: Distinct public domain hints, in the closed vocabulary's order.
        citations: Pinned passage metadata, in passage order.
        needs_review: True for every outcome other than `reused` and `proposed`.
    """

    topic: Annotated[str, StringConstraints(min_length=1)]
    outcome: TopicOutcomeKind
    kind: CandidateKind
    canonical_id: Annotated[str, StringConstraints(min_length=1)] | None = None
    label: Annotated[str, StringConstraints(min_length=1)] | None = None
    reason: TopicUnresolvedReason | None = None
    domains: tuple[TopicDomain, ...] = ()
    citations: tuple[TopicCitationDocument, ...] = ()
    needs_review: bool


class ResearchUsageDocument(StrictModel):
    """What one research run consumed against its budget.

    Attributes:
        topics: Distinct topics the run answered.
        queries: Public queries the run evaluated.
        sources: Sources whose metadata the run pinned.
        passage_bytes: UTF-8 bytes of every excerpt the run pinned.
    """

    topics: Annotated[int, Field(ge=0)]
    queries: Annotated[int, Field(ge=0)]
    sources: Annotated[int, Field(ge=0)]
    passage_bytes: Annotated[int, Field(ge=0)]


class ResearchTopicResult(StrictModel):
    """One research run's outcomes, catalog version and reported usage.

    Attributes:
        analysis_run_id: Durable run identifier a status read and a replay address.
        catalog_version: Reviewed catalog version the run resolved against, or `None`.
        outcomes: One outcome per requested topic, in casefolded topic order.
        usage: What the run consumed, or `None` when the adapter reported none.
        report_digest: Canonical digest of the pinned outcome set, which extraction proves against.
        replayed: True when this value is the stored receipt of an earlier attempt rather than the
            result computed by this call.
    """

    analysis_run_id: RunId
    catalog_version: Annotated[int, Field(ge=1)] | None = None
    outcomes: tuple[TopicOutcomeDocument, ...]
    usage: ResearchUsageDocument | None = None
    report_digest: Annotated[str, StringConstraints(min_length=1)]
    replayed: bool


class ExtractKnowledgePayload(StrictModel):
    """Input of one review-only extraction: the research run whose passages it reads.

    The payload names a run rather than carrying passages, so extraction can only propose from what
    the caller's own pinned research run committed. It writes nothing and calls no provider.

    Attributes:
        research_run_id: Durable run identifier of a completed `research_topic` run.
    """

    research_run_id: RunId


class KnowledgeCitationDocument(StrictModel):
    """One exact quote from one pinned passage, with the provenance a citation must keep.

    Attributes:
        source_title: Human-readable title of the source version.
        source_url: Canonical public https locator of the source.
        locator: Page or section locator of the passage inside the source.
        version: Version of the source the passage was read from.
        start: Inclusive start offset of the quote inside the excerpt.
        end: Exclusive end offset of the quote.
        excerpt: Exactly `passage_excerpt[start:end]`.
    """

    source_title: Annotated[str, StringConstraints(min_length=1)]
    source_url: Annotated[str, StringConstraints(min_length=1)]
    locator: Annotated[str, StringConstraints(min_length=1)]
    version: Annotated[str, StringConstraints(min_length=1)]
    start: Annotated[int, Field(ge=0)]
    end: Annotated[int, Field(ge=0)]
    excerpt: Annotated[str, StringConstraints(min_length=1)]


class KnowledgeProposalDocument(StrictModel):
    """One review-only assertion a permitted passage supports.

    Attributes:
        kind: Which facet the proposal asserts.
        label: Candidate label, always the requested public topic label.
        status: Review lifecycle; always `proposed`, because accepting is a reviewed write.
        domains: Distinct public domain hints, in the closed vocabulary's order.
        matched_terms: Casefolded public terms the passage matched.
        citation: The exact quote and the provenance behind it.
    """

    kind: ProposalKind
    label: Annotated[str, StringConstraints(min_length=1)]
    status: KnowledgeStatus
    domains: tuple[TopicDomain, ...] = ()
    matched_terms: tuple[str, ...] = ()
    citation: KnowledgeCitationDocument


class ExtractedTopicDocument(StrictModel):
    """One researched topic together with the proposals drawn from its passages.

    Attributes:
        topic: Public topic label the outcome is about.
        outcome: The outcome the proposals were extracted from.
        reason: Closed reason the topic produced no proposal, when it produced none.
        proposals: Proposals in deterministic order; empty for every unresolved outcome.
    """

    topic: Annotated[str, StringConstraints(min_length=1)]
    outcome: TopicOutcomeKind
    reason: TopicUnresolvedReason | None = None
    proposals: tuple[KnowledgeProposalDocument, ...] = ()


class ExtractKnowledgeResult(StrictModel):
    """The review-only proposals of one research run, with unresolved topics still visible.

    Attributes:
        research_run_id: The research run the proposals were extracted from.
        catalog_version: Reviewed catalog version the run resolved against, or `None`.
        topics: One entry per researched topic, in casefolded topic label order.
        proposal_count: How many proposals the run produced.
    """

    research_run_id: RunId
    catalog_version: Annotated[int, Field(ge=1)] | None = None
    topics: tuple[ExtractedTopicDocument, ...]
    proposal_count: Annotated[int, Field(ge=0)]


class ClaimFindingInput(StrictModel):
    """One candidate claim finding the reviewed gap analysis input supplies.

    The finding is a proposal, not a stored record: the claim record it agrees with is read from the
    store and compared, so the payload cannot introduce a claim the caller does not hold.

    Attributes:
        logical_key: Stable logical identity of the finding.
        reference: Call-local reference the proposal used; never persisted.
        skill: The skill in the CV's terms.
        basis: Whether the statement is source-backed or self-reported.
        uncertainty: What the CV leaves open about the claim.
        asserted_level: The learner's own words about their level, when stated.
        experience_reference: Call-local reference of the experience the claim was made in.
        span: The verified passage the claim rests on.
    """

    logical_key: Annotated[str, StringConstraints(min_length=1)]
    reference: Annotated[str, StringConstraints(min_length=1)]
    skill: Annotated[str, StringConstraints(min_length=1)]
    basis: ClaimBasis
    uncertainty: Uncertainty
    asserted_level: Annotated[str, StringConstraints(min_length=1)] | None = None
    experience_reference: Annotated[str, StringConstraints(min_length=1)] | None = None
    span: SpanDocument


class TransferHypothesisInput(StrictModel):
    """One transfer hypothesis the reviewed gap analysis input supplies.

    Attributes:
        logical_key: Stable logical identity of the finding.
        reference: Call-local reference the proposal used; never persisted.
        status: Always `hypothesis`, so the label travels with the record.
        from_skill: The ability the CV documents.
        to_skill: The target ability the hypothesis is about.
        condition: When the transfer may reduce learning effort.
        span: The verified passage the hypothesis starts from.
    """

    logical_key: Annotated[str, StringConstraints(min_length=1)]
    reference: Annotated[str, StringConstraints(min_length=1)]
    status: Literal["hypothesis"]
    from_skill: Annotated[str, StringConstraints(min_length=1)]
    to_skill: Annotated[str, StringConstraints(min_length=1)]
    condition: Annotated[str, StringConstraints(min_length=1)]
    span: SpanDocument


class PinnedClaimInput(StrictModel):
    """One claim record the analysis pins, with the finding it was minted from.

    Attributes:
        claim: The validated, version-2 claim record the store holds in this scope.
        version: Record version the analysis pins; the store's current version must match it.
        finding: The span-verified candidate finding the claim was minted from.
    """

    claim: CompetencyClaim
    version: Annotated[int, Field(ge=1)]
    finding: ClaimFindingInput


class CandidateInputsDocument(StrictModel):
    """Everything the candidate side supplies to one gap analysis.

    Attributes:
        sources: Source snapshots the caller holds in its authorised scope, each identifier once.
        claims: Pinned candidate claims with their verified findings.
        transfers: Transfer hypotheses the candidate analysis proposed.
        resolutions: Reviewed resolver decisions for the claim and transfer surfaces.
    """

    sources: tuple[SourceSnapshot, ...] = ()
    claims: tuple[PinnedClaimInput, ...] = ()
    transfers: tuple[TransferHypothesisInput, ...] = ()
    resolutions: tuple[EntityResolutionDocument, ...] = ()


class RequirementFindingInput(StrictModel):
    """One requirement to analyse, with the reviewed decision that mapped it.

    The requirement record itself is read from the store inside the caller's scope, so the payload
    names it and the version it was read at rather than carrying a copy.

    Attributes:
        requirement_id: `requirement:<uuid7>` identifier to analyse.
        version: Version the reviewer read; a stored version that moved on is `STALE_VERSION`.
        resolution: Reviewed resolver decision that pinned the analysed skill.
    """

    requirement_id: RequirementId
    version: Annotated[int, Field(ge=1)]
    resolution: EntityResolutionDocument


class AnalyseGapsPayload(StrictModel):
    """Input of one gap analysis: reviewed requirement mappings, candidate inputs and evidence.

    The payload names records and versions the store holds, never text: the requirement, claim and
    snapshot documents are read inside the caller's scope and compared with what the payload cites,
    so a payload cannot introduce a record the caller does not hold.

    Attributes:
        idempotency_key: Caller-supplied replay key. A gap analysis calls a model, so one attempt
            is one run and a repeat with the same key returns the stored receipt.
        findings: Requirements to analyse, each with its reviewed mapping decision.
        candidate: The candidate side of the analysis.
        evidence_ids: Accepted evidence records to read from the caller's scope; an empty sequence
            is the normal case and never a reason to refuse a documented finding.
        job_run_id: Completed job analysis the requirement records were read from, when a start
            composed the payload from two runs. It is provenance, not an input rule: the records
            themselves are pinned by identifier and version. `None` for a caller that pinned the
            records itself.
        candidate_run_id: Completed candidate analysis the claim records and findings were read
            from, under the same rule as `job_run_id`.
    """

    idempotency_key: IdempotencyKey
    findings: tuple[RequirementFindingInput, ...]
    candidate: CandidateInputsDocument
    evidence_ids: tuple[EvidenceId, ...] = ()
    job_run_id: RunId | None = None
    candidate_run_id: RunId | None = None


class GapClaimRefDocument(StrictModel):
    """One claim a finding rests on, with the skill it is about and the version it pins.

    Attributes:
        id: `claim:<uuid7>` identifier.
        version: Record version of the claim this analysis pinned.
        skill_id: Canonical skill the claim is about.
    """

    id: ClaimId
    version: Annotated[int, Field(ge=1)]
    skill_id: SkillId


class GapRecommendationDocument(StrictModel):
    """The next useful step for one finding: a diagnostic question or a learning objective.

    Attributes:
        kind: Whether the recommendation is a diagnostic or an objective.
        text: The recommendation itself, naming no candidate text.
    """

    kind: gap_analysis.RecommendationKind
    text: Annotated[str, StringConstraints(min_length=1)]


class GapFindingDocument(StrictModel):
    """One requirement analysed against the candidate, with its basis and exact lineage.

    The projection states no proficiency, mastery or hiring probability: a claim is not an
    assessment and a transfer is a hypothesis (IDD §3.3, T05). It also names the stored analysis the
    finding minted, because that record is what the review read and the review route address.

    Attributes:
        gap_id: `gap:<uuid7>` identifier of the stored analysis this finding minted.
        gap_version: Record version of that analysis: 1 for the freshly minted proposal, and higher
            once a review has re-versioned the same identifier.
        requirement: Requirement identity and record version the analysis pinned.
        skill_id: Canonical skill the requirement maps to.
        priority: Priority the requirement carries.
        depth: Expected depth the requirement states, or `None`.
        classification: One of the five IDD §5.2 classes.
        basis: What the classification rests on.
        rationale: Why this classification and basis hold.
        uncertainty: What the analysis still cannot establish.
        transfer_scope: Conditions a transfer hypothesis holds at, on that basis only.
        mapping: The exact edge that produced the finding.
        claim_refs: Claims the finding rests on, each once.
        source_refs: Source snapshots the finding pins, each once.
        evidence_refs: Accepted evidence used only as additional documentation.
        spans: The verified passages behind the finding, in stable order.
        recommendation: The diagnostic or learning objective it recommends next.
    """

    gap_id: GapId
    gap_version: RecordVersion
    requirement: RequirementVersionRef
    skill_id: SkillId
    priority: RequirementPriority
    depth: RequirementDepth | None = None
    classification: GapClassification
    basis: GapBasis
    rationale: Annotated[str, StringConstraints(min_length=1)]
    uncertainty: Annotated[str, StringConstraints(min_length=1)]
    transfer_scope: Annotated[str, StringConstraints(min_length=1)] | None = None
    mapping: GapMappingRef
    claim_refs: tuple[GapClaimRefDocument, ...]
    source_refs: tuple[SourceVersionRef, ...]
    evidence_refs: tuple[EvidenceId, ...]
    spans: tuple[SpanDocument, ...]
    recommendation: GapRecommendationDocument


class AnalyseGapsResult(StrictModel):
    """One deterministic gap analysis: a finding per analysed requirement and skill pair.

    Attributes:
        analysis_run_id: Operation-run identifier of the call that produced the result.
        policy_version: Version of the gap policy that produced the findings.
        findings: The findings, ordered by requirement identifier and then skill.
    """

    analysis_run_id: RunId
    policy_version: Annotated[str, StringConstraints(min_length=1)]
    findings: tuple[GapFindingDocument, ...]


class AnalysisRunStatusDocument(StrictModel):
    """One durable analysis run as a status read reports it: metadata only, with no text.

    The document is what a route renders for "in progress", "needs input", "failed" and "complete":
    it states the run's identity, its pinned inputs and budget, the last committed stage, whether
    the run can still resume and whether its result document is available to read. Every field is
    an identifier, a version, a count, a boolean or a closed code, so the read cannot echo private
    text, a prompt or provider detail. The result document itself is deliberately absent: it is
    the one text-bearing document of an analysis, and it is read from the operation's own detail
    route, while `result_available` only says whether that read can succeed.

    Attributes:
        run_id: Durable run identifier.
        operation: Registered operation name the run belongs to.
        status: `needs_input`, `complete`, `partial` or `failed`.
        inputs: Exact input record versions the run pinned.
        policy_version: Policy version the run pinned, or `None`.
        prompt_version: Resolved prompt version, or `None` when no model was called.
        model: Resolved model identifier, or `None`.
        output_schema_name: Output document name, or `None`.
        output_schema_version: Output document version, or `None`.
        usage: Provider-reported usage, or `None` when nothing was reported.
        error_code: Closed code a failed run ended with, or `None`.
        started_at: Start instant the pin recorded.
        finished_at: Instant the terminal row was written, or `None` while the run is in progress.
        duration_ms: Measured duration of the committed attempt, or `None`.
        budget: The budget the run pinned, as JSON integers, or `None` for a run that pinned none.
        stage: Last committed checkpoint stage, or `None`.
        checkpoints: How many checkpoints the run holds.
        resumable: True when the pinned inputs can still be resumed.
        result_available: True when the run committed its result document at `result_ready`, so a
            detail read can return it; the status read never carries that document itself.
    """

    run_id: RunId
    operation: Annotated[str, StringConstraints(min_length=1)]
    status: OperationStatus
    inputs: tuple[InputVersionDocument, ...]
    policy_version: Annotated[str, StringConstraints(min_length=1)] | None = None
    prompt_version: Annotated[str, StringConstraints(min_length=1)] | None = None
    model: Annotated[str, StringConstraints(min_length=1)] | None = None
    output_schema_name: Annotated[str, StringConstraints(min_length=1)] | None = None
    output_schema_version: Annotated[int, Field(ge=1)] | None = None
    usage: Usage | None = None
    error_code: ErrorCode | None = None
    started_at: AwareDatetime
    finished_at: AwareDatetime | None = None
    duration_ms: Annotated[int, Field(ge=0)] | None = None
    budget: Mapping[str, int] | None = None
    stage: AnalysisRunStage | None = None
    checkpoints: Annotated[int, Field(ge=0)]
    resumable: bool
    result_available: bool


@dataclass(frozen=True, slots=True)
class ServedResult[DocumentT: StrictModel]:
    """One facade envelope paired with the typed result document it carries.

    Attributes:
        envelope: The `OperationResult` the transport renders: operation, run identifier, status,
            warnings, references and usage.
        document: The same result, re-validated into the operation's typed model, so a caller reads
            fields instead of decoding the envelope's JSON mapping.
    """

    envelope: OperationResult
    document: DocumentT


@dataclass(frozen=True, slots=True)
class ReviewSignature:
    """The pins one admitted review's child stages are judged against, and what it may still read.

    The value is what a review executor reads before it runs a single child: the same pins both
    extractions share, the two saved inputs each child reads, and the authoritative statement that
    a pinned input may no longer be used. It carries identifiers, versions and hashes only, so it
    can be compared, logged and stored beside a run without reproducing the material it describes.

    Attributes:
        pins: Compatibility signature of the review: owner, journey, kind, the exact pinned source
            versions and the catalog version they were mapped against. A child committed under any
            other signature is refused by `assess_reuse` rather than adopted.
        job_source_id: Snapshot the advert child reads, exactly as the review's admission pinned it.
        candidate_source_id: Snapshot the candidate child reads, exactly as the admission pinned it.
        revoked_source_ids: Pinned sources whose authoritative access state is no longer available,
            in pin order. A child that read or excluded one of them is not reusable, so the work is
            redone under whatever the caller may read now.
    """

    pins: CompatibilityPins
    job_source_id: SourceId
    candidate_source_id: SourceId
    revoked_source_ids: tuple[str, ...] = ()


class _CommittedGateway:
    """Replays one committed analysis proposal as a model result, without contacting a provider.

    The re-render path exists for a restart between "the analysis is committed" and "the result
    document is stored". Re-running the handler's own projection is the one way to derive that
    document without duplicating a handler rule, so the runner is given a gateway that returns the
    stored proposal with the stored provenance. It calls nothing, streams nothing and cannot invent
    a proposal: the value it returns is the document the run committed.

    Attributes:
        _proposal: The committed proposal document, exactly as the checkpoint stored it.
        _prompt_version: Prompt version the attempt resolved.
        _model_version: Model identifier the attempt resolved.
        _usage: Usage the attempt reported.
        _repairs: Repair calls the attempt used.
    """

    def __init__(
        self,
        *,
        proposal: Mapping[str, object],
        prompt_version: str,
        model_version: str,
        usage: Usage,
        repairs: int,
    ) -> None:
        """Bind the replay to one committed attempt.

        Args:
            proposal: The committed proposal document.
            prompt_version: Prompt version the attempt resolved.
            model_version: Model identifier the attempt resolved.
            usage: Usage the attempt reported.
            repairs: Repair calls the attempt used.
        """
        self._proposal = proposal
        self._prompt_version = prompt_version
        self._model_version = model_version
        self._usage = usage
        self._repairs = repairs

    def capabilities(self) -> Capabilities:
        """Return the fixture capability record, which is what pinned the attempt.

        Returns:
            The static scripted capability record.
        """
        return SCRIPTED_CAPABILITIES

    def generate[ProposalT: StrictModel](
        self,
        task: str,
        context: str,
        output_schema: type[ProposalT],
        limits: GenerationLimits,
    ) -> ModelResult[ProposalT]:
        """Return the committed proposal re-validated into the requested output model.

        Args:
            task: Task slug the caller expects; accepted because the run is already pinned to it.
            context: Prompt-ready context; unused, because no call is made.
            output_schema: Strict output model the committed proposal must satisfy.
            limits: Per-call budget; unused, because no call is made.

        Returns:
            The committed proposal with the stored provenance.

        Raises:
            InvalidDocumentFailure: If the committed document is not the requested output model,
                which would mean the run and the operation disagree.
        """
        del task, context, limits
        try:
            proposal = output_schema.model_validate(dict(self._proposal))
        except ValueError as error:
            raise InvalidDocumentFailure(
                "the committed analysis does not re-validate as this operation's proposal; the run "
                "and the operation disagree about their output document",
                field=ANALYSIS_KEY,
            ) from error
        return ModelResult(
            output=proposal,
            prompt_version=self._prompt_version,
            model_version=self._model_version,
            usage=self._usage,
            repairs=self._repairs,
        )

    def stream(self, task: str, context: str, limits: GenerationLimits) -> TutorStream:
        """Refuse to stream: a re-render is not a generation.

        Args:
            task: Task slug; unused.
            context: Prompt-ready context; unused.
            limits: Generation budget; unused.

        Raises:
            NotImplementedError: Always. Streaming belongs to S4-02 and would imply a provider call.
        """
        del task, context, limits
        raise NotImplementedError("a committed-analysis replay does not stream")


class AnalysisRecordCommitter:
    """The commit boundary one analyst run uses, which also writes the records it derived.

    The extraction runner commits exactly one thing: the run row and the accepted analysis. The
    records that analysis derives — a `Requirement` per logical job requirement, a
    `CompetencyClaim` per candidate claim finding and a `GapAnalysis` per composed gap finding —
    must not be written in a second transaction, so this committer holds the accepted attempt for
    the one step it takes the handler to project it, and then commits the projection's records with
    the same call. The run store writes the run row, the analysis checkpoint and every derived
    record inside one `BEGIN IMMEDIATE`, so a reader can never see one without the other and a
    failure leaves none of them.

    A failed attempt is written at once: it has no projection and no record, and losing the record
    of the failure would be worse than the deferral it would need.

    Attributes:
        _runs: The analysis-run store, which is the one extraction committer.
        _prepared_scope: Scope of the accepted attempt waiting for its projection, or `None`.
        _prepared_request: The prepared commit waiting for its projection, or `None`.
    """

    def __init__(self, runs: SqliteAnalysisRuns) -> None:
        """Bind the committer to the one run store this service already holds.

        Args:
            runs: Durable analysis-run store and extraction committer.
        """
        self._runs = runs
        self._prepared_scope: Scope | None = None
        self._prepared_request: ExtractionCommitRequest | None = None

    def commit_extraction(self, scope: Scope, request: ExtractionCommitRequest) -> None:
        """Record a failed attempt at once and hold a successful one for its derived records.

        Args:
            scope: Authenticated owner and optional journey the attempt belongs to.
            request: The prepared commit; `None` analysis means the attempt failed.

        Raises:
            NotFoundFailure: If the run is not visible in this scope, identical to a read.
            InvalidDocumentFailure: If the attempt applies a policy the pin did not state.
        """
        if request.analysis is None:
            # A failed attempt has no projection and therefore derives nothing: the run row is the
            # only thing to store, and it is stored now so the failure stays readable.
            self._runs.commit_extraction(scope, request)
            return
        self._prepared_scope = scope
        self._prepared_request = request

    def commit_derived(self, records: tuple[StrictModel, ...]) -> None:
        """Commit the held attempt together with the records its analysis derived.

        Args:
            records: Minted, validated records the projection derived, in deterministic order. An
                empty tuple commits the analysis alone, which is what a re-run that reused every
                record it already minted does.

        Raises:
            InvalidDocumentFailure: If no accepted attempt is waiting, which would mean the
                handler projected an analysis the runner never prepared.
            RolewardError: Any typed failure the run store's commit raises; the analysis and the
                records are rolled back together.
        """
        scope = self._prepared_scope
        request = self._prepared_request
        if scope is None or request is None:
            raise InvalidDocumentFailure(NO_RESULT_MESSAGE, field=ANALYSIS_KEY)
        self._prepared_scope = None
        self._prepared_request = None
        self._runs.commit_extraction(scope, replace(request, derived_records=records))


class ReviewedSurfaces:
    """Resolve and collect the reviewed mapping decisions one gap payload pins.

    A gap attempt requires a caller-supplied decision for every requirement mapping, claim surface
    and transfer endpoint it reads, and refuses two decisions that answer one surface. Each surface
    is therefore resolved once, against the one catalog version the attempt is pinned to, and the
    decision is proved to be a single reuse: of the entry a record pins, or — for a surface no
    record names — of exactly one reviewed entry.

    One relaxation keeps a minted skill analysable. When the catalog claims nothing at all on the
    surface (`NEW`), the decision is derived from the run's own proposal: its canonical id is the
    identifier the record pins or the one derived from the label, and it is recorded as a `skill`
    reuse of that id. That entry is not authoritative outside the analysis it came from — the
    catalog still publishes no such row — but it lets the gap stage read findings the analyst
    correctly minted. A surface the catalog matched ambiguously or split is still refused, because
    a real ambiguity has more than one truthful answer and nothing may pick between them.

    Attributes:
        _catalog: Read-only reviewed catalog the decisions are read from.
        _catalog_version: Reviewed catalog version every decision must report.
        _documents: The decision document per normalised surface key, in first-seen order.
    """

    def __init__(self, catalog: KnowledgeCatalog, *, catalog_version: int) -> None:
        """Bind the collector to one catalog read and the version it must agree with.

        Args:
            catalog: Read-only reviewed catalog the resolver reads.
            catalog_version: Reviewed catalog version the gap run pins.
        """
        self._catalog = catalog
        self._catalog_version = catalog_version
        self._documents: dict[str, EntityResolutionDocument] = {}

    def decide(self, label: str, *, expected: str | None, field: str) -> EntityResolutionDocument:
        """Return the one reuse decision for a label, recording it once.

        Args:
            label: Label of a catalog entry, or the derived label of a minted identifier, as a
                pinned analysis or record names it.
            expected: Canonical identifier the record pins, or `None` when the decision itself
                names the entry and there is no record to agree with.
            field: Request field the refusal names, so a client learns which input was refused.

        Returns:
            The decision document to pin, identical to every other call for that surface.

        Raises:
            ValidationFailure: `INVALID_DOCUMENT` when the catalog matched the label but did not
                answer it with one reuse of the expected entry, when the decision was made against
                another catalog version, or when another surface already carries a different
                decision. A surface the catalog does not claim at all is minted instead of refused.
        """
        key = normalise_alias_key(label)
        resolution = resolve_catalog_entity(self._catalog, surface=label)
        if resolution.outcome is ResolutionOutcome.NEW:
            return self._record(
                _dynamic_surface_document(
                    label,
                    key=key,
                    expected=expected,
                    catalog_version=self._catalog_version,
                ),
                field=field,
            )
        if resolution.surface_key != key or resolution.outcome is not ResolutionOutcome.REUSE:
            raise ValidationFailure(
                ErrorCode.INVALID_DOCUMENT, GAP_MAPPING_MESSAGE, details={"field": field}
            )
        if resolution.catalog_version != self._catalog_version:
            raise ValidationFailure(
                ErrorCode.INVALID_DOCUMENT, CATALOG_MOVED_MESSAGE, details={"field": field}
            )
        if expected is not None and resolution.canonical_id != expected:
            raise ValidationFailure(
                ErrorCode.INVALID_DOCUMENT, GAP_MAPPING_MESSAGE, details={"field": field}
            )
        return self._record(_resolution_document(resolution), field=field)

    def _record(self, document: EntityResolutionDocument, *, field: str) -> EntityResolutionDocument:
        """Record one surface decision, refusing a second answer for the same surface.

        Args:
            document: Decision to pin.
            field: Request field the refusal names.

        Returns:
            The decision already recorded for that surface, which equals `document`.

        Raises:
            ValidationFailure: `INVALID_DOCUMENT` when another surface already carries a different
                decision, which would make one gap payload pin two answers for one surface.
        """
        recorded = self._documents.setdefault(document.surface_key, document)
        if recorded != document:
            raise ValidationFailure(
                ErrorCode.INVALID_DOCUMENT, GAP_MAPPING_MESSAGE, details={"field": field}
            )
        return recorded

    def decisions(self) -> tuple[EntityResolutionDocument, ...]:
        """Return every recorded decision, one per surface, in first-seen order.

        Returns:
            The decision documents the payload supplies to the gap attempt.
        """
        return tuple(self._documents.values())


class AnalysisService:
    """The seven analysis operations over one facade, one store and one run store.

    The service holds no per-call state: the store, the run store, the reviewed catalog, the
    fixture acquisition port, the model gateway and the clock are injected, so one instance serves
    the routes and a test harness with no difference in behaviour. It owns one composition beyond a
    single operation payload: `start_gaps` reads the records two completed runs pinned and hands
    the composed payload to the registered gap operation, so no route reimplements that reading.

    Attributes:
        _store: Scope-filtered record store the handlers read their inputs through.
        _runs: Durable analysis runs, which is also the extraction committer.
        _catalog: Read-only reviewed knowledge catalog.
        _acquisition: Replaceable public passage acquisition port.
        _gateway: Model gateway the analyst operations call.
        _limits: Budget every extraction attempt of this service spends.
        _new_run_id: Source of facade run identifiers.
        _new_record_id: Source of the identifiers a minted requirement or claim carries.
        _clock: Source of every instant a run records.
        _registry: Instance registry: the internal catalogue plus the seven analysis operations.
        _facade: The one facade every operation is executed through.
    """

    def __init__(
        self,
        *,
        store: RecordStore,
        runs: SqliteAnalysisRuns,
        catalog: KnowledgeCatalog,
        acquisition: TopicAcquisition,
        gateway: ModelGateway,
        new_run_id: Callable[[], RunId],
        clock: Callable[[], datetime],
        limits: ExtractionLimits | None = None,
        record_ids: Callable[[str], str] = mint_record_id,
    ) -> None:
        """Bind the analysis operations to their collaborators and register their handlers.

        Args:
            store: Scope-filtered record store.
            runs: Durable analysis-run store and extraction committer.
            catalog: Read-only reviewed knowledge catalog.
            acquisition: Public passage acquisition port; the fixture adapter in the application.
            gateway: Model gateway; the scripted adapter in the application.
            new_run_id: Source of facade run identifiers.
            clock: Source of every instant a run records, never read inside a write transaction.
            limits: Budget every extraction attempt spends. `None` keeps the small committed
                fixture budget; a live deployment passes the Engine Spec ceilings, because the
                reasoning model bills its reasoning channel against the same completion budget and
                the fixture budget leaves no visible content.
            record_ids: Source of the identifiers a minted record carries; it receives the record's
                type prefix and returns the application-issued value. The default mints a UUIDv7,
                which is the same source the other application identifiers come from.
        """
        self._store = store
        self._runs = runs
        self._catalog = catalog
        self._acquisition = acquisition
        self._gateway = gateway
        self._limits = FIXTURE_EXTRACTION_LIMITS if limits is None else limits
        self._new_run_id = new_run_id
        self._new_record_id = record_ids
        self._clock = clock
        self._registry: OperationRegistry = INTERNAL_OPERATIONS.with_operations(
            (
                Operation(
                    name=ANALYSE_JOB,
                    payload_model=AnalyseSnapshotPayload,
                    result_model=AnalyseJobResult,
                    handler=self._handle_analyse_job,
                ),
                Operation(
                    name=ANALYSE_CANDIDATE,
                    payload_model=AnalyseSnapshotPayload,
                    result_model=AnalyseCandidateResult,
                    handler=self._handle_analyse_candidate,
                ),
                Operation(
                    name=RESOLVE_ENTITY,
                    payload_model=ResolveEntityPayload,
                    result_model=EntityResolutionDocument,
                    handler=self._handle_resolve_entity,
                ),
                Operation(
                    name=VALIDATE_GRAPH_CHANGES,
                    payload_model=ValidateGraphChangesPayload,
                    result_model=ValidateGraphChangesResult,
                    handler=self._handle_validate_graph_changes,
                ),
                Operation(
                    name=RESEARCH_TOPIC,
                    payload_model=ResearchTopicPayload,
                    result_model=ResearchTopicResult,
                    handler=self._handle_research_topic,
                ),
                Operation(
                    name=EXTRACT_KNOWLEDGE,
                    payload_model=ExtractKnowledgePayload,
                    result_model=ExtractKnowledgeResult,
                    handler=self._handle_extract_knowledge,
                ),
                Operation(
                    name=ANALYSE_GAPS,
                    payload_model=AnalyseGapsPayload,
                    result_model=AnalyseGapsResult,
                    handler=self._handle_analyse_gaps,
                ),
            )
        )
        self._facade = OperationFacade(new_run_id=new_run_id, registry=self._registry)

    def operation_names(self) -> tuple[str, ...]:
        """Return the registered operation names this service serves, in registration order.

        Returns:
            The probe first, because the instance registry extends the internal catalogue rather
            than replacing it, followed by the seven analysis operations.
        """
        return self._registry.names()

    def analyse_job(
        self, scope: Scope, payload: AnalyseSnapshotPayload
    ) -> ServedResult[AnalyseJobResult]:
        """Extract the reviewable requirements of one captured job snapshot.

        Args:
            scope: Authenticated owner and journey; passed to the operation unchanged.
            payload: Replay key and snapshot identifier.

        Returns:
            The job analysis with the envelope that carries it, or the stored receipt of an earlier
            attempt with the same key and request.

        Raises:
            NotFoundFailure: If the snapshot or journey is not visible in this scope.
            ConflictFailure: `IDEMPOTENCY_CONFLICT` when the key already committed another request.
            BudgetFailure: `BUDGET_EXCEEDED` before any call when the request cannot fit the budget.
            ModelGatewayError: `INVALID_MODEL_OUTPUT` when the response and its one repair fail.
            ProviderFailure: When the gateway failed and no retry was allowed or left.
        """
        return self._served(ANALYSE_JOB, scope, payload, AnalyseJobResult)

    def analyse_candidate(
        self, scope: Scope, payload: AnalyseSnapshotPayload
    ) -> ServedResult[AnalyseCandidateResult]:
        """Extract the reviewable claim and experience proposals of one captured CV.

        Args:
            scope: Authenticated owner and journey; passed to the operation unchanged.
            payload: Replay key and snapshot identifier.

        Returns:
            The proposal set with the envelope that carries it, or the stored receipt of an earlier
            attempt with the same key and request.

        Raises:
            NotFoundFailure: If the snapshot or journey is not visible in this scope.
            ConflictFailure: `IDEMPOTENCY_CONFLICT` when the key already committed another request.
            BudgetFailure: `BUDGET_EXCEEDED` before any call when the request cannot fit the budget.
            ModelGatewayError: `INVALID_MODEL_OUTPUT` when the response and its one repair fail.
            ProviderFailure: When the gateway failed and no retry was allowed or left.
        """
        return self._served(ANALYSE_CANDIDATE, scope, payload, AnalyseCandidateResult)

    def resolve_entity(
        self, scope: Scope, payload: ResolveEntityPayload
    ) -> ServedResult[EntityResolutionDocument]:
        """Resolve one proposed mention against the reviewed catalog.

        Args:
            scope: Authenticated owner and journey; a journey-bound scope is proved first.
            payload: Mention and context to resolve.

        Returns:
            The decision with the envelope that carries it. Nothing is written and no model is
            called: this operation reads the shared catalog only.

        Raises:
            NotFoundFailure: If the scope names a journey the caller does not hold.
            InvalidDocumentFailure: If the stored catalog cannot be decoded.
        """
        return self._served(RESOLVE_ENTITY, scope, payload, EntityResolutionDocument)

    def validate_graph_changes(
        self, scope: Scope, payload: ValidateGraphChangesPayload
    ) -> ServedResult[ValidateGraphChangesResult]:
        """Validate one proposed graph change set without writing it.

        Args:
            scope: Authenticated owner and journey; a journey-bound scope is proved first.
            payload: Change set and the state it was built from.

        Returns:
            The accepted and review-required edges with the envelope that carries them.

        Raises:
            NotFoundFailure: If the scope names a journey the caller does not hold.
            ValidationFailure: `INVALID_DOCUMENT`, `STALE_VERSION`, `POLICY_REJECTED` or
                `ACCESS_DENIED` when a rule refuses the change set; the graph is unchanged.
        """
        return self._served(VALIDATE_GRAPH_CHANGES, scope, payload, ValidateGraphChangesResult)

    def research_topic(
        self, scope: Scope, payload: ResearchTopicPayload
    ) -> ServedResult[ResearchTopicResult]:
        """Resolve one bounded fixture research run over the reviewed catalog.

        Args:
            scope: Authenticated owner and journey; passed to the operation unchanged.
            payload: Replay key and the topics to answer.

        Returns:
            One outcome per topic, or the stored receipt of an earlier attempt with the same key and
            request.

        Raises:
            NotFoundFailure: If the scope names a journey the caller does not hold.
            ConflictFailure: `IDEMPOTENCY_CONFLICT` when the key already committed another request.
            ValidationFailure: `INVALID_DOCUMENT` when the request repeats a topic or a query
                carries a field outside the approved public set.
        """
        return self._served(RESEARCH_TOPIC, scope, payload, ResearchTopicResult)

    def extract_knowledge(
        self, scope: Scope, payload: ExtractKnowledgePayload
    ) -> ServedResult[ExtractKnowledgeResult]:
        """Propose review-only knowledge from one completed research run's pinned passages.

        Args:
            scope: Authenticated owner and journey; passed to the operation unchanged.
            payload: The research run to extract from.

        Returns:
            The proposals with every unresolved topic still visible, and the envelope.

        Raises:
            NotFoundFailure: If the run is not visible in this scope, identical to an unknown one.
            ValidationFailure: `INVALID_DOCUMENT` when the run is not a completed research run, or
                the pinned passage set no longer reproduces.
        """
        return self._served(EXTRACT_KNOWLEDGE, scope, payload, ExtractKnowledgeResult)

    def analyse_gaps(
        self, scope: Scope, payload: AnalyseGapsPayload
    ) -> ServedResult[AnalyseGapsResult]:
        """Classify every reviewed requirement against the candidate's pinned evidence.

        Args:
            scope: Authenticated owner and journey; passed to the operation unchanged.
            payload: Replay key, reviewed mappings, candidate inputs and accepted evidence
                identifiers.

        Returns:
            One finding per analysed requirement and skill, with the envelope that carries them, or
            the stored receipt of an earlier attempt with the same key and request.

        Raises:
            NotFoundFailure: If a cited record is not visible in this scope, identical to an
                unknown identifier.
            ConflictFailure: `STALE_VERSION` when a cited requirement moved on from its pin, and
                `IDEMPOTENCY_CONFLICT` when the key already committed another request.
            ValidationFailure: `INVALID_DOCUMENT` when a cited record is not the stored one, when
                the pinned records cannot support an analysis, or when the accepted proposal
                contradicts them.
            ModelGatewayError: `INVALID_MODEL_OUTPUT` when the response and its one repair fail.
            ProviderFailure: When the gateway failed and no retry was allowed or left.
        """
        return self._served(ANALYSE_GAPS, scope, payload, AnalyseGapsResult)

    def start_gaps(
        self,
        scope: Scope,
        *,
        idempotency_key: str,
        job_run_id: RunId,
        candidate_run_id: RunId,
    ) -> ServedResult[AnalyseGapsResult]:
        """Classify the records two completed runs pinned, then dispatch `analyse_gaps`.

        The start is composition only: it reads the two runs and their records, builds the reviewed
        `AnalyseGapsPayload` and hands it to the registered operation through the facade, so no
        policy, classification, basis or coverage rule lives here. A pair that cannot supply an
        honest payload is refused before the operation runs, so no run row and no model call is
        made for it.

        Args:
            scope: Authenticated owner and journey; every read filters on it.
            idempotency_key: `Idempotency-Key` header value the gap run is recorded under.
            job_run_id: Completed job analysis whose requirement records are pinned.
            candidate_run_id: Completed candidate analysis whose claim records and findings are
                pinned.

        Returns:
            The composed findings with the envelope that carries them, or the stored receipt of an
            earlier attempt with the same key and request.

        Raises:
            NotFoundFailure: If either run is not visible in this scope, identical for a foreign
                and an unknown identifier.
            ValidationFailure: `INVALID_DOCUMENT` when a named run is of another operation or has
                not committed its result, when the same run names both sides, when a pinned
                snapshot is not the documented kind, when a record the analysis produced is not the
                one this scope holds, or when a mapped surface is not one reviewed reuse.
            ConflictFailure: `IDEMPOTENCY_CONFLICT` when the key already committed another request.
            ModelGatewayError: `INVALID_MODEL_OUTPUT` when the response and its one repair fail.
            ProviderFailure: When the gateway failed and no retry was allowed or left.
        """
        payload = self.gap_inputs(
            scope,
            idempotency_key=idempotency_key,
            job_run_id=job_run_id,
            candidate_run_id=candidate_run_id,
        )
        return self.analyse_gaps(scope, payload)

    def gap_inputs(
        self,
        scope: Scope,
        *,
        idempotency_key: str,
        job_run_id: RunId,
        candidate_run_id: RunId,
    ) -> AnalyseGapsPayload:
        """Build the reviewed gap payload from the records two completed runs pinned.

        The two runs are the only authority on which records the analysis reads: each is proved to
        be a completed run of its own operation, its pinned source snapshot is re-read inside the
        caller's scope and its kind proved, and the requirement and claim records of that snapshot
        are listed through the same store. Each record's identifier and version is pinned, and each
        mapping is the reviewed reuse decision the pinned catalog answers for it, so the payload
        carries no source text and no freshly predicted mapping. The candidate analysis document
        supplies the claims' uncertainty, their reviewed experience link and the transfer
        hypotheses, which are findings rather than records; neither analyst is re-run.

        Args:
            scope: Authenticated owner and journey; every read filters on it.
            idempotency_key: `Idempotency-Key` header value the payload is recorded under.
            job_run_id: Completed job analysis the requirement records are read from.
            candidate_run_id: Completed candidate analysis the claim records are read from.

        Returns:
            The payload the registered gap operation consumes.

        Raises:
            NotFoundFailure: If either run is not visible in this scope, identical for a foreign
                and an unknown identifier.
            ValidationFailure: `INVALID_DOCUMENT` when the pair or a pinned input cannot describe
                an honest analysis.
            InvalidDocumentFailure: If the stored catalog holds no reviewed version, or a stored
                run or snapshot cannot be decoded.
        """
        self._require_journey(scope)
        if job_run_id == candidate_run_id:
            raise ValidationFailure(
                ErrorCode.INVALID_DOCUMENT, GAP_PAIR_MESSAGE, details={"field": "candidate_run_id"}
            )
        catalog_version = self._pinned_catalog_version()
        job = self._completed_analysis(
            scope, job_run_id, ANALYSE_JOB, AnalyseJobResult, field="job_run_id"
        )
        candidate = self._completed_analysis(
            scope,
            candidate_run_id,
            ANALYSE_CANDIDATE,
            AnalyseCandidateResult,
            field="candidate_run_id",
        )
        job_snapshot = self._pinned_snapshot(
            scope,
            job.source_id,
            job.source_version,
            kind=JOB_TEXT_KIND,
            field="job_run_id",
        )
        cv_snapshot = self._pinned_snapshot(
            scope,
            candidate.source_id,
            candidate.source_version,
            kind=CANDIDATE_TEXT_KIND,
            field="candidate_run_id",
        )
        surfaces = ReviewedSurfaces(self._catalog, catalog_version=catalog_version)
        findings = _requirement_findings(
            self._store.list(scope, RecordType.REQUIREMENT),
            snapshot=job_snapshot,
            labels=_reviewed_labels(catalog_version),
            surfaces=surfaces,
        )
        claims = _pinned_claims(
            candidate,
            self._store.list(scope, RecordType.CLAIM),
            snapshot=cv_snapshot,
            surfaces=surfaces,
        )
        transfers = _pinned_transfers(candidate, snapshot=cv_snapshot, surfaces=surfaces)
        return AnalyseGapsPayload(
            idempotency_key=idempotency_key,
            findings=findings,
            candidate=CandidateInputsDocument(
                sources=(cv_snapshot,),
                claims=claims,
                transfers=transfers,
                resolutions=surfaces.decisions(),
            ),
            job_run_id=job_run_id,
            candidate_run_id=candidate_run_id,
        )

    def _completed_analysis[DocumentT: StrictModel](
        self,
        scope: Scope,
        run_id: RunId,
        operation: str,
        model: type[DocumentT],
        *,
        field: str,
    ) -> DocumentT:
        """Read one completed run's committed result document by its exact operation.

        Args:
            scope: Authenticated owner and journey; the statement filters on it.
            run_id: Run to read.
            operation: Registered operation the run must belong to.
            model: Result model that operation registers.
            field: Request field the refusal names.

        Returns:
            The stored result document, re-validated into its typed model.

        Raises:
            NotFoundFailure: If the run is not visible in this scope.
            ValidationFailure: `INVALID_DOCUMENT` when the run belongs to another operation or has
                not committed its result.
        """
        run = self._runs.stored_run(scope, run_id)
        rendered = (
            run.checkpoint is not None and run.checkpoint.stage is AnalysisRunStage.RESULT_READY
        )
        if run.operation != operation or run.status is not OperationStatus.COMPLETE or not rendered:
            raise ValidationFailure(
                ErrorCode.INVALID_DOCUMENT, GAP_INPUT_RUN_MESSAGE, details={"field": field}
            )
        return _stored_result(run, frozenset({operation}), model, replayed=True)

    def _pinned_snapshot(
        self, scope: Scope, source_id: SourceId, version: int, *, kind: str, field: str
    ) -> SourceSnapshot:
        """Read one pinned source snapshot and prove its version and documented kind.

        Args:
            scope: Authenticated owner and journey; the statement filters on it.
            source_id: Snapshot a completed run pinned.
            version: Exact snapshot version that run pinned.
            kind: Documented source kind the run's own analysis reads.
            field: Request field the refusal names.

        Returns:
            The stored snapshot, whose text hash the read has re-verified.

        Raises:
            NotFoundFailure: If the snapshot is not visible in this scope.
            ValidationFailure: `INVALID_DOCUMENT` when the pinned version or kind is not the stored
                one, so the pair of runs is never guessed from the identifiers.
            InvalidDocumentFailure: If the stored document is not a captured source.
        """
        stored, _text = self._captured_source(scope, source_id)
        snapshot = stored.snapshot
        if snapshot.version != version:
            raise InvalidDocumentFailure(RECORD_MISMATCH_MESSAGE, field=field)
        if snapshot.kind != kind:
            raise ValidationFailure(
                ErrorCode.INVALID_DOCUMENT, GAP_SOURCE_KIND_MESSAGE, details={"field": field}
            )
        return snapshot

    def _captured_source(
        self, scope: Scope, source_id: SourceId
    ) -> tuple[CapturedSourceRecord, NormalisedText]:
        """Read one stored capture record and re-verify its exact text hash.

        Args:
            scope: Authenticated owner and journey; the statement filters on it.
            source_id: Snapshot to read.

        Returns:
            The stored document and its text, which the hash has proved unchanged.

        Raises:
            NotFoundFailure: If the snapshot is not visible in this scope, identical to an unknown
                identifier.
            InvalidDocumentFailure: If the stored document is not a captured source, or its text no
                longer matches the recorded hash.
        """
        return read_captured_source(self._store, scope, source_id)

    def run_status(self, scope: Scope, run_id: RunId) -> AnalysisRunStatusDocument:
        """Read one durable run's status, progress and result availability.

        Args:
            scope: Authenticated owner and journey; every statement filters on it.
            run_id: Run to read.

        Returns:
            The typed status document. It carries identifiers, versions, counts, a closed error code
            and a `result_available` flag — never private text, a failure message or the result
            document itself.

        Raises:
            NotFoundFailure: If the run is not visible in this scope, identical for a foreign and an
                unknown identifier.
            InvalidDocumentFailure: If the stored row cannot be decoded.
        """
        return _status_document(self._runs.stored_run(scope, run_id))

    def job_result(self, scope: Scope, run_id: RunId) -> AnalyseJobResult:
        """Read the stored result document of one completed job analysis.

        The read accepts the synchronous operation name and the queued names admission records for
        a job analysis, including a review parent because a review's job child is still a job
        analysis. The typed stored document is what proves the kind: a run of another analysis is
        refused even when its operation name is accepted.

        Args:
            scope: Authenticated owner and journey.
            run_id: Run to read the result of.

        Returns:
            The stored result document, re-validated into its typed model.

        Raises:
            NotFoundFailure: If the run is not visible in this scope.
            ValidationFailure: `INVALID_DOCUMENT` when the run is not a completed job analysis or
                its stored document is not a job analysis document.
        """
        return _stored_result(
            self._runs.stored_run(scope, run_id),
            _accepted_result_operations(ANALYSE_JOB),
            AnalyseJobResult,
            replayed=True,
        )

    def candidate_result(self, scope: Scope, run_id: RunId) -> AnalyseCandidateResult:
        """Read the stored result document of one completed candidate analysis.

        The read accepts the synchronous operation name and the queued names admission records for
        a candidate analysis, including a review parent because a review's candidate child is still
        a candidate analysis. The typed stored document is what proves the kind: a run of another
        analysis is refused even when its operation name is accepted.

        Args:
            scope: Authenticated owner and journey.
            run_id: Run to read the result of.

        Returns:
            The stored result document, re-validated into its typed model.

        Raises:
            NotFoundFailure: If the run is not visible in this scope.
            ValidationFailure: `INVALID_DOCUMENT` when the run is not a completed candidate
                analysis or its stored document is not a candidate analysis document.
        """
        return _stored_result(
            self._runs.stored_run(scope, run_id),
            _accepted_result_operations(ANALYSE_CANDIDATE),
            AnalyseCandidateResult,
            replayed=True,
        )

    def research_result(self, scope: Scope, run_id: RunId) -> ResearchTopicResult:
        """Read the stored result document of one completed research run.

        Args:
            scope: Authenticated owner and journey.
            run_id: Run to read the result of.

        Returns:
            The stored result document, re-validated into its typed model.

        Raises:
            NotFoundFailure: If the run is not visible in this scope.
            ValidationFailure: `INVALID_DOCUMENT` when the run is not a completed research run.
        """
        return _stored_result(
            self._runs.stored_run(scope, run_id),
            frozenset({RESEARCH_TOPIC}),
            ResearchTopicResult,
            replayed=True,
        )

    def gap_result(self, scope: Scope, run_id: RunId) -> AnalyseGapsResult:
        """Read the stored result document of one committed gap analysis.

        This read serves only a run that committed one: it reports the persisted findings, their
        pinned spans and their lineage exactly as the run stored them and never re-runs the
        composition, which would need the request a read does not carry. A run of the other
        analysis operations is refused by its own operation, and a run that has not committed a
        result is refused as unfinished — neither is answered with a recomputed document.

        Args:
            scope: Authenticated owner and journey; every statement filters on it.
            run_id: Run to read the result of.

        Returns:
            The stored result document, re-validated into its typed model.

        Raises:
            NotFoundFailure: If the run is not visible in this scope, identical for a foreign and
                an unknown identifier.
            ValidationFailure: `INVALID_DOCUMENT` when the run belongs to another operation or has
                not committed a result document.
        """
        return _stored_result(
            self._runs.stored_run(scope, run_id),
            frozenset({ANALYSE_GAPS}),
            AnalyseGapsResult,
            replayed=True,
        )

    def _served[DocumentT: StrictModel](
        self,
        operation: str,
        scope: Scope,
        payload: StrictModel,
        model: type[DocumentT],
    ) -> ServedResult[DocumentT]:
        """Execute one operation once and pair its envelope with the typed document.

        Args:
            operation: Registered operation name to execute.
            scope: Authenticated owner and journey.
            payload: The operation's own payload model.
            model: Result model the operation registers.

        Returns:
            The envelope and the re-validated result document.

        Raises:
            RolewardError: Any typed failure the operation raises, unchanged.
        """
        envelope = self._facade.execute(operation, scope, payload, _NO_OPTIONS)
        return ServedResult(envelope=envelope, document=_document(envelope, model))

    def _handle_analyse_job(self, request: OperationRequest) -> AnalyseJobResult:
        """Handler of `analyse_job`: prove scope, pin the snapshot and catalog, then extract.

        The reviewed catalog version is read once for the attempt, before the run is pinned, so
        the pinned request, the context the prompt carries and the analysis result all name one
        vocabulary. A replay compares that request document, so a run mapped against an older
        catalog version cannot be replayed as if it had been mapped against the current one.

        Args:
            request: Validated invocation; `payload` is the caller's `AnalyseSnapshotPayload`.

        Returns:
            The committed job analysis, or the stored receipt of an earlier attempt.

        Raises:
            NotFoundFailure: If the snapshot or journey is not visible in this scope.
            ConflictFailure: `IDEMPOTENCY_CONFLICT` when the key already committed another request.
            InvalidDocumentFailure: If a stored run, proposal or snapshot cannot be decoded, or the
                stored catalog holds no reviewed version to map against.
            RolewardError: Any typed failure the extraction path raises.
        """
        payload = _payload(request, AnalyseSnapshotPayload)
        captured = self._pinned_source(request.scope, payload.source_id)
        catalog_version = self._pinned_catalog_version()
        opened = self._runs.open_run(
            request.scope,
            AnalysisRunPin(
                run_id=request.run_id,
                operation=ANALYSE_JOB,
                idempotency_key=payload.idempotency_key,
                request=_snapshot_request(captured, catalog_version=catalog_version),
                inputs=(InputPin(source_id=captured.source_id, version=captured.version),),
                policy_version=job_analysis.POLICY_VERSION,
                prompt_version=ANALYST_PROMPT_VERSION,
                output_schema_name=job_analysis.OUTPUT_SCHEMA_NAME,
                output_schema_version=job_analysis.OUTPUT_SCHEMA_VERSION,
                budget=budget_document(self._limits),
                started_at=self._clock(),
            ),
        )
        if opened.phase is AnalysisRunPhase.REPLAY:
            return _stored_result(
                opened.run, frozenset({ANALYSE_JOB}), AnalyseJobResult, replayed=True
            )
        return self._job_attempt(
            request.scope,
            opened.run,
            captured=captured,
            catalog_version=catalog_version,
            idempotency_key=(
                opened.run.idempotency_key
                if opened.phase is AnalysisRunPhase.RENDER
                else payload.idempotency_key
            ),
            replay=opened.phase is AnalysisRunPhase.RENDER,
        )

    def review_signature(self, scope: Scope, *, run_id: RunId) -> ReviewSignature:
        """Read the compatibility signature one admitted review's children are judged against.

        This is the review executor's one pinned entry point: it states, from the parent run's own
        admission document, which two saved inputs the review pinned at which exact version, the
        catalog version it was mapped against, and whether an authoritative read still finds those
        sources available. Nothing here resolves a current version, mints an identifier or calls a
        provider, so a signature read can never start work; and nothing here is source text, so the
        value can be compared and logged without a redaction pass.

        The signature is the one `compatibility_pins` builds, so a child committed by this review is
        reusable exactly when it shares these pins, and one committed under another source version,
        another content hash or another catalog version is refused rather than adopted.

        Args:
            scope: Authenticated owner and journey the parent run is scoped to.
            run_id: Reserved `run:<uuid7>` identifier of the review parent's admission.

        Returns:
            The review's pins, the two saved inputs its children read, and the pinned sources an
            authoritative read reports as no longer available.

        Raises:
            NotFoundFailure: If the run, its journey or a pinned snapshot is not visible in this
                scope, or the run was deleted in flight.
            ValidationFailure: `INVALID_DOCUMENT` when the run is not an admitted review, or its
                pins are not one advert and one candidate.
            InvalidDocumentFailure: If the run recorded no pins, a stored snapshot no longer holds
                the pinned version, or a stored document cannot be decoded.
        """
        self._require_journey(scope)
        run = self._runs.stored_run(scope, run_id)
        if run.operation not in _PINNED_REVIEW_OPERATIONS:
            raise ValidationFailure(ErrorCode.INVALID_DOCUMENT, WRONG_OPERATION_MESSAGE)
        if len(run.inputs) != 2:
            raise ValidationFailure(
                ErrorCode.INVALID_DOCUMENT, PINNED_INPUTS_MESSAGE, details={"field": "inputs"}
            )
        resolved = tuple(self._review_pin(scope, pin) for pin in run.inputs)
        # The run records its pins keyed by snapshot, so a reader identifies the advert and the
        # candidate by the document kind each one carries rather than by the order the row stored.
        by_kind = {pin.kind: pin for pin in resolved}
        job = by_kind.get(JOB_TEXT_KIND)
        candidate = by_kind.get(CANDIDATE_TEXT_KIND)
        if len(resolved) != 2 or job is None or candidate is None:
            raise ValidationFailure(
                ErrorCode.INVALID_DOCUMENT, PINNED_INPUTS_MESSAGE, details={"field": "inputs"}
            )
        pins = (job, candidate)
        revoked = tuple(
            pin.source_id
            for pin in pins
            if self._captured_source(scope, pin.source_id)[0].snapshot.access_state
            is not SourceAccessState.AVAILABLE
        )
        return ReviewSignature(
            pins=_pinned_signature(scope, pins, catalog_version=self._pinned_catalog_version()),
            job_source_id=job.source_id,
            candidate_source_id=candidate.source_id,
            revoked_source_ids=revoked,
        )

    def _review_pin(self, scope: Scope, pin: InputPin) -> AnalysisInputPin:
        """Re-read one pinned review input and state its exact identity as a pin.

        The snapshot is read through the same scope-filtered captured-source path the attempt uses,
        so a withdrawn, foreign or deleted input is discovered before a child is dispatched, and a
        snapshot that no longer holds the version the review reserved is refused rather than
        analysed at whatever it holds now.

        Args:
            scope: Authenticated owner and journey the read filters on.
            pin: Input version the parent run's admission recorded.

        Returns:
            The pin with the document kind the snapshot carries and the text hash the stored text
            really has.

        Raises:
            NotFoundFailure: If the snapshot is not visible in this scope.
            InvalidDocumentFailure: If the snapshot no longer holds the pinned version, or the
                stored document cannot be decoded.
        """
        captured = self._pinned_source(scope, pin.source_id)
        if captured.version != pin.version:
            raise InvalidDocumentFailure(PINNED_SOURCE_MOVED_MESSAGE, field="source_id")
        return AnalysisInputPin(
            kind=self._captured_source(scope, pin.source_id)[0].snapshot.kind,
            source_id=captured.source_id,
            version=captured.version,
            content_hash=captured.content_hash,
        )

    def run_pinned_job(
        self,
        scope: Scope,
        *,
        run_id: RunId,
        inputs: tuple[InputPin, ...],
        on_phase: Callable[[PinnedPhase], None] | None = None,
    ) -> AnalyseJobResult:
        """Execute, or re-render, the job analysis one admission already pinned.

        This is the entry point a queue executor calls instead of starting an operation: the
        reserved run already holds its exact input versions, so nothing here resolves a version,
        mints an identifier or applies a rule the synchronous handler does not apply. The attempt is
        the same composition — the recorded pins are re-read through the scope-filtered
        captured-source path, the reviewed catalog version is read once for the attempt, the
        operation's own extraction runs under the run identifier the admission reserved, and the
        analysis, its derived records and its rendered result are committed by that same typed path.

        Two states are distinguished by the run itself. A run that already holds its
        `analysis_committed` checkpoint is re-rendered from the stored proposal through the replay
        gateway, which calls no provider. A run that holds no analysis is dispatched through the
        real gateway. Either way the projection, the derived records and the result document are
        produced by the same handler code the synchronous route uses, so a queued attempt and a
        request-time attempt cannot drift apart.

        Args:
            scope: Authenticated owner and journey the queue row named; never a request payload.
            run_id: Reserved `run:<uuid7>` identifier the admission answered with.
            inputs: Exact pinned input versions the caller read from the same run. They are compared
                with the stored pins before anything runs, so an attempt can never read text the
                queue did not reserve.
            on_phase: Optional observer the executor uses to publish the phase boundaries this
                composition crosses: the request boundary, the check of the accepted analysis
                against the records it mints, and the commit. An observer that raises stops the
                attempt, which is what fences a claimant that lost its lease.

        Returns:
            The committed job result document, or the re-rendered one for an already committed
            analysis.

        Raises:
            NotFoundFailure: If the run, its journey or its pinned snapshot is not visible in this
                scope, or the run was deleted in flight.
            ValidationFailure: `INVALID_DOCUMENT` when the run is not a job analysis, or the pins
                handed in are not the run's own.
            InvalidDocumentFailure: If a stored run, snapshot or proposal cannot be decoded, or the
                snapshot no longer holds the pinned version.
            RolewardError: Any typed failure the extraction path raises, after the run recorded it.
        """
        run = self._runs.stored_run(scope, run_id)
        if run.operation not in _PINNED_JOB_OPERATIONS:
            raise ValidationFailure(ErrorCode.INVALID_DOCUMENT, WRONG_OPERATION_MESSAGE)
        if run.inputs != inputs:
            raise ValidationFailure(
                ErrorCode.INVALID_DOCUMENT, PINNED_INPUTS_MESSAGE, details={"field": "inputs"}
            )
        pin = _single_pin(run)
        captured = self._pinned_source(scope, pin.source_id)
        if captured.version != pin.version:
            raise InvalidDocumentFailure(PINNED_SOURCE_MOVED_MESSAGE, field="source_id")
        catalog_version = self._pinned_catalog_version()
        return self._job_attempt(
            scope,
            run,
            captured=captured,
            catalog_version=catalog_version,
            idempotency_key=run.idempotency_key,
            replay=run.checkpoint_at(AnalysisRunStage.ANALYSIS_COMMITTED) is not None,
            on_phase=on_phase,
        )

    def _job_attempt(
        self,
        scope: Scope,
        run: StoredAnalysisRun,
        *,
        captured: CapturedSource,
        catalog_version: int,
        idempotency_key: str,
        replay: bool,
        on_phase: Callable[[PinnedPhase], None] | None = None,
    ) -> AnalyseJobResult:
        """Run one job attempt — real or replayed — and commit it under `run.run_id`.

        The composition is the one the handler always had: extract through the operation's own task
        contract, commit the records the projection derives together with the analysis checkpoint,
        then store the rendered result document. Extracting, projecting, validating and committing
        stay where they were, so the observer only marks the boundaries this composition crosses and
        never decides anything.

        Args:
            scope: Authenticated owner and journey the attempt is authorised for.
            run: Stored run the attempt commits through; its identifier is what every write names.
            captured: The pinned captured snapshot, already re-read and re-verified in this scope.
            catalog_version: Reviewed catalog version read once for this attempt.
            idempotency_key: Replay key the attempt records.
            replay: True to re-render the committed proposal without calling a provider.
            on_phase: Observer of the phase boundaries, or `None` for the request-time path.

        Returns:
            The result document, now stored at `result_ready`.

        Raises:
            RolewardError: Any typed failure the extraction path raises. A dispatched attempt's
                failure is recorded on the run before the failure propagates.
            InvalidDocumentFailure: If the committed run is missing provenance a result needs.
        """
        committer = AnalysisRecordCommitter(self._runs)
        if replay:
            analysis = job_analysis.analyse_job(
                self._replay_runner(run, committer),
                scope,
                job=captured,
                catalog_version=catalog_version,
                idempotency_key=idempotency_key,
                limits=self._limits,
            )
        else:
            _report_phase(on_phase, "requesting_model")
            try:
                analysis = job_analysis.analyse_job(
                    self._runner(run_id=run.run_id, committer=committer),
                    scope,
                    job=captured,
                    catalog_version=catalog_version,
                    idempotency_key=idempotency_key,
                    limits=self._limits,
                )
            except RolewardError as error:
                self._runs.fail_run(
                    scope, run.run_id, error_code=error.code, finished_at=self._clock()
                )
                raise
        # The projection is the only place the stored slices and the validated slugs exist
        # together, so the records are derived from it and committed with the analysis checkpoint
        # that produced them, in one transaction rather than a second write.
        _report_phase(on_phase, "validating")
        records = _requirement_records(self._store, scope, analysis, self._new_record_id)
        _report_phase(on_phase, "committing")
        committer.commit_derived(records)
        return self._store_job_result(scope, run.run_id, analysis)

    def _handle_analyse_candidate(self, request: OperationRequest) -> AnalyseCandidateResult:
        """Handler of `analyse_candidate`: prove scope, pin the CV and catalog, then extract.

        The reviewed catalog version is read once for the attempt, before the run is pinned, so
        the pinned request, the context the prompt carries and the analysis result all name one
        vocabulary. A replay compares that request document, so a run mapped against an older
        catalog version cannot be replayed as if it had been mapped against the current one.

        Args:
            request: Validated invocation; `payload` is the caller's `AnalyseSnapshotPayload`.

        Returns:
            The committed proposal set, or the stored receipt of an earlier attempt.

        Raises:
            NotFoundFailure: If the snapshot or journey is not visible in this scope.
            ConflictFailure: `IDEMPOTENCY_CONFLICT` when the key already committed another request.
            InvalidDocumentFailure: If a stored run, proposal or snapshot cannot be decoded, or the
                stored catalog holds no reviewed version to map against.
            RolewardError: Any typed failure the extraction path raises.
        """
        payload = _payload(request, AnalyseSnapshotPayload)
        captured = self._pinned_source(request.scope, payload.source_id)
        catalog_version = self._pinned_catalog_version()
        opened = self._runs.open_run(
            request.scope,
            AnalysisRunPin(
                run_id=request.run_id,
                operation=ANALYSE_CANDIDATE,
                idempotency_key=payload.idempotency_key,
                request=_snapshot_request(captured, catalog_version=catalog_version),
                inputs=(InputPin(source_id=captured.source_id, version=captured.version),),
                policy_version=ANALYSIS_POLICY_VERSION,
                prompt_version=CANDIDATE_PROMPT_VERSION,
                output_schema_name=CANDIDATE_OUTPUT_SCHEMA_NAME,
                output_schema_version=CANDIDATE_OUTPUT_SCHEMA_VERSION,
                budget=budget_document(self._limits),
                started_at=self._clock(),
            ),
        )
        if opened.phase is AnalysisRunPhase.REPLAY:
            return _stored_result(
                opened.run, frozenset({ANALYSE_CANDIDATE}), AnalyseCandidateResult, replayed=True
            )
        committer = AnalysisRecordCommitter(self._runs)
        if opened.phase is AnalysisRunPhase.RENDER:
            analysis = analyse_candidate(
                self._replay_runner(opened.run, committer),
                request.scope,
                captured,
                catalog_version=catalog_version,
                idempotency_key=opened.run.idempotency_key,
                limits=self._limits,
            )
        else:
            try:
                analysis = analyse_candidate(
                    self._runner(run_id=opened.run.run_id, committer=committer),
                    request.scope,
                    captured,
                    catalog_version=catalog_version,
                    idempotency_key=payload.idempotency_key,
                    limits=self._limits,
                )
            except RolewardError as error:
                self._runs.fail_run(
                    request.scope,
                    opened.run.run_id,
                    error_code=error.code,
                    finished_at=self._clock(),
                )
                raise
        # The projection is the only place the stored slices and the validated slugs exist
        # together, so the records are derived from it and committed with the analysis checkpoint
        # that produced them, in one transaction rather than a second write.
        committer.commit_derived(
            _claim_records(
                self._store,
                request.scope,
                analysis,
                self._new_record_id,
                asserted_at=self._clock(),
            )
        )
        return self._store_candidate_result(
            request.scope, opened.run.run_id, analysis, captured.content_hash
        )

    def _handle_resolve_entity(self, request: OperationRequest) -> EntityResolutionDocument:
        """Handler of `resolve_entity`: prove scope, then resolve against the reviewed catalog.

        Args:
            request: Validated invocation; `payload` is the caller's `ResolveEntityPayload`.

        Returns:
            The decision, with the shortlist it was made on.

        Raises:
            NotFoundFailure: If the scope names a journey the caller does not hold.
            InvalidDocumentFailure: If the stored catalog cannot be decoded.
        """
        payload = _payload(request, ResolveEntityPayload)
        self._require_journey(request.scope)
        resolution = resolve_catalog_entity(
            self._catalog, surface=payload.surface, context=payload.context
        )
        return _resolution_document(resolution)

    def _handle_validate_graph_changes(
        self, request: OperationRequest
    ) -> ValidateGraphChangesResult:
        """Handler of `validate_graph_changes`: prove scope, then validate the change set.

        The request is rebuilt from the payload with the authenticated scope, so an endpoint record
        that claims another owner fails the validator's own scope rule instead of being renamed into
        this one.

        Args:
            request: Validated invocation; `payload` is the caller's
                `ValidateGraphChangesPayload`.

        Returns:
            The accepted and review-required edges; nothing was written.

        Raises:
            NotFoundFailure: If the scope names a journey the caller does not hold.
            ValidationFailure: The validator's own refusal of the change set.
        """
        payload = _payload(request, ValidateGraphChangesPayload)
        self._require_journey(request.scope)
        try:
            decision = validate_graph_request(
                GraphChangeRequest(
                    scope=request.scope,
                    target=payload.target,
                    expected_graph_version=payload.expected_graph_version,
                    current_graph_version=payload.current_graph_version,
                    visible={
                        endpoint.id: _visible_endpoint(endpoint) for endpoint in payload.visible
                    },
                    expected_versions={item.id: item.version for item in payload.expected_versions},
                    relations=payload.relations,
                    existing_relations=payload.existing_relations,
                )
            )
        except ContractValidationError as error:
            raise _translated_failure(error) from error
        return ValidateGraphChangesResult(
            graph_version=decision.graph_version,
            accepted=decision.accepted,
            review_required=tuple(
                ReviewRequiredDocument(relation=item.relation, reason=item.reason)
                for item in decision.review_required
            ),
        )

    def _handle_research_topic(self, request: OperationRequest) -> ResearchTopicResult:
        """Handler of `research_topic`: prove scope, pin the request, then research.

        The run pins no record versions, because research reads the shared corpus rather than a
        private record: its inputs are the reviewed catalog version and the exact public topic
        request, both recorded in the pinned document before the acquisition port is called.

        Args:
            request: Validated invocation; `payload` is the caller's `ResearchTopicPayload`.

        Returns:
            One outcome per topic, or the stored receipt of an earlier attempt.

        Raises:
            NotFoundFailure: If the scope names a journey the caller does not hold.
            ConflictFailure: `IDEMPOTENCY_CONFLICT` when the key already committed another request.
            ValidationFailure: `INVALID_DOCUMENT` when the request is not usable.
        """
        payload = _payload(request, ResearchTopicPayload)
        self._require_journey(request.scope)
        catalog_version = self._catalog.current_version()
        topics = tuple(_requested_topic(item) for item in payload.topics)
        opened = self._runs.open_run(
            request.scope,
            AnalysisRunPin(
                run_id=request.run_id,
                operation=RESEARCH_TOPIC,
                idempotency_key=payload.idempotency_key,
                request={
                    "catalog_version": catalog_version,
                    "topics": [_topic_request_document(item) for item in payload.topics],
                },
                inputs=(),
                policy_version=None,
                prompt_version=None,
                output_schema_name=None,
                output_schema_version=None,
                budget=budget_document(self._limits),
                started_at=self._clock(),
            ),
        )
        if opened.phase is AnalysisRunPhase.REPLAY:
            return _stored_result(
                opened.run, frozenset({RESEARCH_TOPIC}), ResearchTopicResult, replayed=True
            )
        try:
            report = research_topic(topics, catalog=self._catalog, acquisition=self._acquisition)
        except RolewardError as error:
            self._runs.fail_run(
                request.scope,
                opened.run.run_id,
                error_code=error.code,
                finished_at=self._clock(),
            )
            raise
        document = _research_document(opened.run.run_id, report, replayed=False)
        self._runs.commit_result(
            request.scope,
            opened.run.run_id,
            stage=AnalysisRunStage.RESULT_READY,
            payload=document.model_dump(mode="json"),
            finished_at=self._clock(),
        )
        return document

    def _handle_extract_knowledge(self, request: OperationRequest) -> ExtractKnowledgeResult:
        """Handler of `extract_knowledge`: read a pinned research run and propose from it.

        The research report is re-derived from the pinned request through the same deterministic
        fixture ports, and its digest must equal the one the run committed. Extraction therefore
        proposes only from passages the caller's own run pinned: a changed corpus, catalog or topic
        set is refused instead of quietly proposing from other sources.

        Args:
            request: Validated invocation; `payload` is the caller's `ExtractKnowledgePayload`.

        Returns:
            The review-only proposals with every unresolved topic still visible.

        Raises:
            NotFoundFailure: If the run is not visible in this scope.
            ValidationFailure: `INVALID_DOCUMENT` when the run is not a completed research run, or
                the pinned report no longer reproduces.
        """
        payload = _payload(request, ExtractKnowledgePayload)
        self._require_journey(request.scope)
        run = self._runs.stored_run(request.scope, payload.research_run_id)
        stored = _stored_result(
            run, frozenset({RESEARCH_TOPIC}), ResearchTopicResult, replayed=True
        )
        pinned = _pinned_request(run)
        topics = tuple(_requested_topic(item) for item in pinned.topics)
        if pinned.catalog_version is not None:
            if self._catalog.current_version() != pinned.catalog_version:
                raise ValidationFailure(ErrorCode.INVALID_DOCUMENT, RESEARCH_DIVERGED_MESSAGE)
        report = research_topic(topics, catalog=self._catalog, acquisition=self._acquisition)
        if _report_digest(report) != stored.report_digest:
            raise ValidationFailure(ErrorCode.INVALID_DOCUMENT, RESEARCH_DIVERGED_MESSAGE)
        return _extraction_document(payload.research_run_id, extract_knowledge(report))

    def _handle_analyse_gaps(self, request: OperationRequest) -> AnalyseGapsResult:
        """Handler of `analyse_gaps`: pin the reviewed records, then compose the analyst's proposal.

        The reviewed catalog version is read once for the attempt, before the run is pinned, so the
        pinned request, the context the prompt carries and the composed result all name one
        vocabulary, and the composer refuses a transfer endpoint that version did not review. The
        attempt's own input rules run before the pin, so a request that could never compose costs no
        model call and writes no run row. A successful attempt mints one reviewable `GapAnalysis`
        per composed finding and publishes each record's identifier and version on the finding
        document that composed it.

        Args:
            request: Validated invocation; `payload` is the caller's `AnalyseGapsPayload`.

        Returns:
            The composed findings with the envelope that carries them, or the stored receipt of an
            earlier attempt with the same key and request.

        Raises:
            NotFoundFailure: If a cited record is not visible in this scope.
            ConflictFailure: `STALE_VERSION` when a cited record moved on from its pin, and
                `IDEMPOTENCY_CONFLICT` when the key already committed another request.
            ValidationFailure: `INVALID_DOCUMENT` when a cited record is not the stored one, when
                the pinned records cannot support an analysis, or when the accepted proposal
                contradicts them.
            ModelGatewayError: `INVALID_MODEL_OUTPUT` when the response and its one repair fail.
            ProviderFailure: When the gateway failed and no retry was allowed or left.
        """
        payload = _payload(request, AnalyseGapsPayload)
        self._require_journey(request.scope)
        catalog_version = self._pinned_catalog_version()
        attempt = gap_analysis.GapAttempt(
            findings=tuple(
                _requirement_finding(self._store, request.scope, item) for item in payload.findings
            ),
            candidate=gap_analysis.CandidateInputs(
                sources=tuple(
                    _stored_snapshot(self._store, request.scope, source)
                    for source in payload.candidate.sources
                ),
                claims=tuple(
                    _stored_claim(self._store, request.scope, item)
                    for item in payload.candidate.claims
                ),
                transfers=tuple(_transfer_hypothesis(item) for item in payload.candidate.transfers),
                resolutions=tuple(item.to_resolution() for item in payload.candidate.resolutions),
            ),
            catalog_version=catalog_version,
            reviewed_skills=gap_analysis.reviewed_skill_ids(catalog_version),
            accepted_evidence=tuple(
                _stored_evidence(self._store, request.scope, evidence_id)
                for evidence_id in payload.evidence_ids
            ),
        )
        try:
            # The composer's own input rules run once here, so an unusable request is refused
            # before a run is pinned and before any model call is made.
            gap_analysis.require_gap_attempt(attempt)
        except ContractValidationError as error:
            raise _translated_failure(error) from error
        opened = self._runs.open_run(
            request.scope,
            AnalysisRunPin(
                run_id=request.run_id,
                operation=ANALYSE_GAPS,
                idempotency_key=payload.idempotency_key,
                request=_gap_request(payload, catalog_version=catalog_version),
                inputs=(),
                policy_version=gap_analysis.POLICY_VERSION,
                prompt_version=GAP_PROMPT_VERSION,
                output_schema_name=gap_analysis.GAP_ANALYST_TASK.output_schema_name,
                output_schema_version=gap_analysis.GAP_ANALYST_TASK.output_schema_version,
                budget=budget_document(self._limits),
                started_at=self._clock(),
            ),
        )
        if opened.phase is AnalysisRunPhase.REPLAY:
            return _stored_result(
                opened.run, frozenset({ANALYSE_GAPS}), AnalyseGapsResult, replayed=True
            )
        committer = AnalysisRecordCommitter(self._runs)
        # A re-render replays the committed proposal through the same composition, so a restart
        # between the analysis and its result document re-derives it without contacting a model.
        runner = (
            self._replay_runner(opened.run, committer)
            if opened.phase is AnalysisRunPhase.RENDER
            else self._runner(run_id=opened.run.run_id, committer=committer)
        )
        try:
            # The gap rule validates the response against these exact pinned records, so the
            # attempt is bound for the call and released afterwards even when the call fails.
            with gap_analysis.bound_attempt(attempt):
                extracted = runner.extract(
                    request.scope,
                    gap_analysis.GAP_ANALYST_TASK,
                    inputs=(),
                    context=gap_analysis.gap_analysis_context(attempt),
                    idempotency_key=payload.idempotency_key,
                    limits=self._limits,
                )
            # The composition runs before the commit, so a proposal the pinned records no longer
            # support mints nothing at all. The records it derives then ride that one commit: it
            # writes the run row, the analysis checkpoint and every reviewable analysis together,
            # and a failure leaves none of them. A stranded re-render mints a fresh set, because a
            # gap record carries no link back to the run that minted it.
            result = gap_analysis.analyse_gaps(attempt, extracted.proposal)
            records = _gap_records(result, self._new_record_id)
            committer.commit_derived(records)
            # A catalog that gained a version while the call was in flight would leave the
            # composition pinned to a vocabulary that is no longer the stored one.
            _require_pinned_catalog(self._catalog, catalog_version)
        except ContractValidationError as error:
            failure = _translated_failure(error)
            self._runs.fail_run(
                request.scope,
                opened.run.run_id,
                error_code=failure.code,
                finished_at=self._clock(),
            )
            raise failure from error
        except RolewardError as error:
            self._runs.fail_run(
                request.scope,
                opened.run.run_id,
                error_code=error.code,
                finished_at=self._clock(),
            )
            raise
        document = AnalyseGapsResult(
            analysis_run_id=opened.run.run_id,
            policy_version=result.policy_version,
            findings=tuple(
                _gap_document(finding, record)
                for finding, record in zip(result.gaps, records, strict=True)
            ),
        )
        self._runs.commit_result(
            request.scope,
            opened.run.run_id,
            stage=AnalysisRunStage.RESULT_READY,
            payload=document.model_dump(mode="json"),
            finished_at=self._clock(),
        )
        return document

    def _store_job_result(
        self, scope: Scope, run_id: RunId, analysis: job_analysis.JobAnalysis
    ) -> AnalyseJobResult:
        """Render one job analysis against its committed run and store the result document.

        Args:
            scope: Authenticated owner and journey.
            run_id: The run the attempt committed.
            analysis: The handler's projection of the committed proposal.

        Returns:
            The result document, now stored at `result_ready` so a replay returns it unchanged.

        Raises:
            InvalidDocumentFailure: If the committed run is missing its provenance.
            RolewardError: Any typed failure the result commit raises.
        """
        run = self._runs.stored_run(scope, run_id)
        document = _job_document(run, analysis)
        self._runs.commit_result(
            scope,
            run_id,
            stage=AnalysisRunStage.RESULT_READY,
            payload=document.model_dump(mode="json"),
            finished_at=self._clock(),
        )
        return document

    def _store_candidate_result(
        self, scope: Scope, run_id: RunId, analysis: CandidateAnalysis, content_hash: str
    ) -> AnalyseCandidateResult:
        """Render one candidate analysis against its committed run and store the result document.

        Args:
            scope: Authenticated owner and journey.
            run_id: The run the attempt committed.
            analysis: The handler's projection of the committed proposal.
            content_hash: Hash of the exact snapshot text the attempt read, already re-verified by
                the scoped read.

        Returns:
            The result document, now stored at `result_ready` so a replay returns it unchanged.

        Raises:
            InvalidDocumentFailure: If the committed run is missing its provenance.
            RolewardError: Any typed failure the result commit raises.
        """
        run = self._runs.stored_run(scope, run_id)
        document = _candidate_document(run, analysis, content_hash)
        self._runs.commit_result(
            scope,
            run_id,
            stage=AnalysisRunStage.RESULT_READY,
            payload=document.model_dump(mode="json"),
            finished_at=self._clock(),
        )
        return document

    def _runner(self, *, run_id: RunId, committer: ExtractionCommitter) -> ExtractionRunner:
        """Build one extraction runner bound to a run identifier and a commit boundary.

        Args:
            run_id: Run identifier the attempt must reuse, so the pin and the commit address one
                row and a resume continues the same attempt.
            committer: Commit boundary the attempt stores its run and analysis through; the analyst
                runs pass `AnalysisRecordCommitter`, which adds the records the analysis derives.

        Returns:
            The runner, with the given committer and this service's clock.
        """
        return ExtractionRunner(
            gateway=self._gateway,
            committer=committer,
            new_run_id=lambda: run_id,
            clock=self._clock,
        )

    def _replay_runner(
        self, run: StoredAnalysisRun, committer: ExtractionCommitter
    ) -> ExtractionRunner:
        """Build a runner that replays one committed proposal instead of calling a provider.

        Args:
            run: Completed run whose committed analysis is re-projected.
            committer: Commit boundary the re-projected analysis is stored through.

        Returns:
            The runner, with the replay gateway and the same run identifier and committer.

        Raises:
            InvalidDocumentFailure: If the run is missing the provenance a replay needs.
        """
        committed = _committed_proposal(run)
        return ExtractionRunner(
            gateway=_CommittedGateway(
                proposal=committed,
                prompt_version=_required_text(run.prompt_version, field="prompt_version"),
                model_version=_required_text(run.model, field="model"),
                usage=_usage(run),
                repairs=_repairs(run),
            ),
            committer=committer,
            new_run_id=lambda: run.run_id,
            clock=self._clock,
        )

    def _pinned_source(self, scope: Scope, source_id: SourceId) -> CapturedSource:
        """Read and re-prove one captured snapshot inside the caller's scope.

        Args:
            scope: Authenticated owner and journey; the journey is proved before the read.
            source_id: Snapshot to read.

        Returns:
            The captured source, already proven against its recorded text hash.

        Raises:
            NotFoundFailure: If the snapshot is not visible in this scope, identical to an unknown
                identifier.
            InvalidDocumentFailure: If the stored document is not a captured source, or its text no
                longer matches the recorded hash.
        """
        self._require_journey(scope)
        record, text = self._captured_source(scope, source_id)
        return CapturedSource.bind(
            source_id=record.snapshot.id,
            version=record.snapshot.version,
            private_input=PrivateInputText(kind=record.snapshot.kind, text=text),
        )

    def _require_journey(self, scope: Scope) -> None:
        """Prove a journey-bound scope before an adapter, parser or gateway is reached.

        Args:
            scope: Authenticated owner and optional journey. An owner-scoped call has no journey to
                prove and is left to the store's own scope columns.

        Raises:
            NotFoundFailure: If the scope names a journey the caller cannot see.
            InvalidDocumentFailure: If a stored projection row cannot be typed.
        """
        if scope.journey_id is None:
            return
        self._store.read_journey(scope, scope.journey_id)

    def _pinned_catalog_version(self) -> int:
        """Read the reviewed catalog version once for one analyst attempt.

        An analyst proposal maps every requirement, claim and transfer to a reviewed skill, so an
        attempt without a reviewed vocabulary could not name what it mapped against. The version is
        read here, before the run is pinned, so the pinned request, the prompt context and the
        result document all carry the one version the attempt used.

        Returns:
            The stored reviewed catalog version the attempt is pinned to.

        Raises:
            InvalidDocumentFailure: If the stored catalog holds no reviewed version. No run is
                opened in that case: a failed row would claim an attempt that never had a
                vocabulary to map against.
        """
        version = self._catalog.current_version()
        if version is None:
            raise InvalidDocumentFailure(UNSEEDED_CATALOG_MESSAGE, field="catalog_version")
        return version


class TaskPinnedGateway:
    """Answer each task from the gateway pinned to that task's own prompt version.

    The model gateway port pins one prompt version per deployment — `generate` carries no version
    argument (Engine Spec section 2.2) — while this deployment runs the Job Analyst at
    `ANALYST_PROMPT_VERSION`, the Candidate Analyst at `CANDIDATE_PROMPT_VERSION` and the Gap Analyst
    at `GAP_PROMPT_VERSION`, which is the version a live deployment loads for that task. A deployment
    therefore resolves one gateway per task tree
    and dispatches by task slug, which keeps each pin where the prompt lives instead of moving a
    version into a request. A task no gateway answers is a composition defect and is refused rather
    than guessed at, and two members that disagree about their capabilities are refused at
    construction, because the runner reads the record once per attempt.

    Attributes:
        _gateways: Task slug to the gateway pinned to that task's prompt version.
        _capabilities: The capability record every member reported, or the first member's.
    """

    def __init__(self, gateways: Mapping[str, ModelGateway]) -> None:
        """Bind one gateway per task slug and prove the members agree on capabilities.

        Args:
            gateways: Task slug to gateway. At least one entry is required.

        Raises:
            ValueError: If no gateway is supplied, or two members report different capabilities.
                Both are deployment defects rather than model output.
        """
        if not gateways:
            raise ValueError("a task-pinned gateway answers at least one task")
        records = {gateway.capabilities() for gateway in gateways.values()}
        if len(records) != 1:
            raise ValueError(
                "every task-pinned gateway must report one capability record; the run records it "
                "once per attempt, so two windows could not both be honoured"
            )
        self._gateways: Mapping[str, ModelGateway] = dict(gateways)
        self._capabilities = next(iter(records))

    def capabilities(self) -> Capabilities:
        """Return the capability record the pinned gateways reported.

        Returns:
            The one record every member agreed on.
        """
        return self._capabilities

    def generate[ProposalT: StrictModel](
        self,
        task: str,
        context: str,
        output_schema: type[ProposalT],
        limits: GenerationLimits,
    ) -> ModelResult[ProposalT]:
        """Delegate one generation to the gateway pinned to that task.

        Args:
            task: Task slug selecting the gateway, and through it the prompt version.
            context: Prompt-ready engine context, passed through as untrusted data.
            output_schema: Strict model the response must satisfy.
            limits: Generation budget.

        Returns:
            The delegated gateway's validated result.

        Raises:
            ValueError: If no gateway is pinned to this task, which would mean an operation was
                registered without a prompt tree.
        """
        gateway = self._gateways.get(task)
        if gateway is None:
            raise ValueError(f"no gateway is pinned to task {task!r}")
        return gateway.generate(task, context, output_schema, limits)

    def stream(self, task: str, context: str, limits: GenerationLimits) -> TutorStream:
        """Delegate one stream to the gateway pinned to that task.

        Args:
            task: Task slug selecting the gateway.
            context: Prompt-ready engine context.
            limits: Generation budget.

        Returns:
            The delegated gateway's stream.

        Raises:
            ValueError: If no gateway is pinned to this task.
        """
        gateway = self._gateways.get(task)
        if gateway is None:
            raise ValueError(f"no gateway is pinned to task {task!r}")
        return gateway.stream(task, context, limits)


def fixture_gateway(catalog: KnowledgeCatalog) -> ModelGateway:
    """Build the fixture deployment's gateway: one scripted member per pinned prompt version.

    Args:
        catalog: Read-only reviewed catalog the semantic rules are proved against.

    Returns:
        The task-pinned gateway over the Job Analyst at `ANALYST_PROMPT_VERSION`, the Candidate
        Analyst at `CANDIDATE_PROMPT_VERSION` and the Gap Analyst task at `GAP_PROMPT_VERSION`. Each
        analyst keeps its own scripted member, because the two pins are separate versions of two
        separate trees. It reads the committed manifest once per member and contacts nothing until
        an operation calls it.
    """
    rules = analyst_business_rules()
    return TaskPinnedGateway(
        {
            job_analysis.TASK: ScriptedGateway(
                prompt_version=ANALYST_PROMPT_VERSION,
                business_rules=rules,
            ),
            candidate_analysis.CANDIDATE_TASK: ScriptedGateway(
                prompt_version=CANDIDATE_PROMPT_VERSION,
                business_rules=rules,
            ),
            gap_analysis.GAP_ANALYST_TASK.name: ScriptedGateway(
                prompt_version=GAP_PROMPT_VERSION,
                business_rules=rules,
            ),
        }
    )


def build_analysis_service(
    *,
    store: RecordStore,
    runs: SqliteAnalysisRuns,
    catalog: KnowledgeCatalog,
    new_run_id: Callable[[], RunId],
    clock: Callable[[], datetime],
    acquisition: TopicAcquisition | None = None,
    gateway: ModelGateway | None = None,
    limits: ExtractionLimits | None = None,
    record_ids: Callable[[str], str] = mint_record_id,
) -> AnalysisService:
    """Build the analysis service with the fixture-backed collaborators.

    Args:
        store: Scope-filtered record store.
        runs: Durable analysis-run store; its engine is the one the application migrates.
        catalog: Read-only reviewed knowledge catalog, or its seeder-shaped adapter.
        new_run_id: Source of facade run identifiers.
        clock: Source of every instant a run records.
        acquisition: Passage acquisition port to use; `None` uses the frozen fixture corpus.
        gateway: Model gateway to use; `None` uses the committed scripted manifest through the
            task-pinned fixture gateway, so each task resolves the prompt version it pins.
        limits: Budget every attempt spends; `None` keeps the committed fixture budget.
        record_ids: Source of the identifiers a minted requirement or claim carries; `None` is not
            accepted because the application must never leave the choice to a caller payload.

    Returns:
        The composed service. It opens no connection, contacts no host and calls no model until an
        operation is executed.
    """
    return AnalysisService(
        store=store,
        runs=runs,
        catalog=catalog,
        acquisition=FixtureTopicAcquisition() if acquisition is None else acquisition,
        gateway=fixture_gateway(catalog) if gateway is None else gateway,
        limits=limits,
        new_run_id=new_run_id,
        clock=clock,
        record_ids=record_ids,
    )


class AnalystSkillShape:
    """Prove every canonical skill one analyst proposal names is a skill identifier, and no other kind.

    Coverage used to be this rule's job: it read the pinned seed document and refused every
    identifier the reviewed catalog did not hold, which made an advert or a CV whose duties the
    reviewed entries never named impossible to analyse. The prompts now let the model mint
    `skill:` plus a slug of the obligation's own words, so the rule proves shape instead. That is
    the whole check, and `SKILL_SLUG_PATTERN` is what makes it sufficient: the prefix is part of the
    value, so a label, a body without its prefix and a `concept:` entry all fail, while a minted
    slug and a reviewed identifier satisfy it alike.

    The gateway runs the rule after the strict proposal model validated, so a refusal is still a
    `business_rule` failure with the attempt's single bounded repair and then a recorded
    `INVALID_MODEL_OUTPUT`. A minted identifier is derived from the run's own proposal: it is not a
    catalog entry and carries no authority outside that analysis.
    """

    def __call__(self, proposal: StrictModel) -> None:
        """Refuse a validated proposal whose skill value is not a `skill:<slug>` identifier.

        Args:
            proposal: Analyst proposal that already satisfied its strict output model.

        Raises:
            ValueError: If a proposed value is not a canonical skill identifier. The message never
                quotes the value, and the gateway reduces the failure to the closed
                `business_rule` kind, so no model text reaches a log or an error.
        """
        for skill in dict.fromkeys(_proposed_skills(proposal)):
            if re.fullmatch(SKILL_SLUG_PATTERN, skill) is None:
                raise ValueError(
                    "a proposed skill value is not a skill:<slug> identifier; the vocabulary also "
                    "admits a minted slug, but never another kind of entry."
                )


def _proposed_skills(proposal: StrictModel) -> tuple[str, ...]:
    """Return every canonical skill one validated analyst proposal names.

    Args:
        proposal: Analyst proposal that already satisfied its strict output model.

    Returns:
        The proposed identifiers in document order, with repeats kept so the caller can
        de-duplicate them: a job requirement names one skill, a candidate claim names one and a
        transfer names one at each end.

    Raises:
        ValueError: If the proposal is not one of the two analyst documents. The rules are
            registered per task slug, so this is a composition defect rather than model output.
    """
    if isinstance(proposal, job_analysis.JobAnalystProposal):
        return tuple(requirement.skill for requirement in proposal.requirements)
    if isinstance(proposal, candidate_analysis.CandidateAnalystProposal):
        return (
            *(claim.skill for claim in proposal.claims),
            *(
                skill
                for transfer in proposal.transfers
                for skill in (transfer.from_skill, transfer.to_skill)
            ),
        )
    raise ValueError(
        "a skill-membership rule runs only on an analyst proposal; another task has no canonical "
        "skill field to check."
    )


def analyst_business_rules() -> Mapping[str, Callable[[StrictModel], None]]:
    """Return the semantic rule each analyst task runs after schema validation.

    The gateway's business-rule hook is the only place a semantic refusal still has the attempt's
    single bounded repair behind it, so the rule runs there rather than after the response was
    accepted: a skill value of the wrong kind, or a classification the pinned records contradict, is
    repaired once and only then ends the attempt.

    Returns:
        The skill-shape rule keyed by both extraction task slugs, and the gap composer's own rule
        keyed by the Gap Analyst task. No rule reads the catalog or the seed document any more, so a
        request that never analyses (a status read, a gap read) reads neither.
    """
    shape = AnalystSkillShape()
    return {
        job_analysis.TASK: shape,
        candidate_analysis.CANDIDATE_TASK: shape,
        gap_analysis.GAP_ANALYST_TASK.name: gap_analysis.gap_proposal_rule,
    }


#: Output schema name the candidate analyst task pins; the handler's own module spells it, and this
#: constant exists because `analyse_candidate` builds its task internally rather than exporting it.
CANDIDATE_OUTPUT_SCHEMA_NAME: Final[str] = "CandidateAnalystProposal"

#: Output schema version the candidate analyst task pins.
CANDIDATE_OUTPUT_SCHEMA_VERSION: Final[int] = 1


@dataclass(frozen=True, slots=True)
class _PinnedRequest:
    """The request document one run pinned, decoded enough to re-derive its work.

    Attributes:
        catalog_version: Reviewed catalog version the run pinned, or `None`.
        topics: The topics the run was asked to answer, re-validated as request documents.
    """

    catalog_version: int | None
    topics: tuple[TopicRequestDocument, ...]


def _pinned_request(run: StoredAnalysisRun) -> _PinnedRequest:
    """Decode the request document a run pinned before its acquisition call.

    Args:
        run: Stored run whose `inputs_pinned` checkpoint is read.

    Returns:
        The catalog version and topics the run pinned.

    Raises:
        InvalidDocumentFailure: If the run holds no pinned checkpoint, or the request document is
            not the shape this service wrote. Both mean the run cannot be reproduced.
    """
    checkpoint = run.checkpoint_at(AnalysisRunStage.INPUTS_PINNED)
    if checkpoint is None:
        raise InvalidDocumentFailure(NO_RESULT_MESSAGE, field=INPUTS_KEY)
    request = checkpoint.payload.get(REQUEST_KEY)
    if not isinstance(request, Mapping):
        raise InvalidDocumentFailure(NO_RESULT_MESSAGE, field=REQUEST_KEY)
    document = cast("Mapping[str, object]", request)
    return _PinnedRequest(
        catalog_version=_optional_int(document.get("catalog_version")),
        topics=_topic_documents(document),
    )


def _topic_documents(document: Mapping[str, object]) -> tuple[TopicRequestDocument, ...]:
    """Decode the topic documents one pinned research request holds.

    Args:
        document: Pinned request document.

    Returns:
        The topics, re-validated as request documents.

    Raises:
        InvalidDocumentFailure: If the topics are not a list of objects this model accepts.
    """
    raw = document.get("topics")
    if not isinstance(raw, list):
        raise InvalidDocumentFailure(NO_RESULT_MESSAGE, field=REQUEST_KEY)
    try:
        return tuple(
            TopicRequestDocument.model_validate(item) for item in cast("list[object]", raw)
        )
    except ValueError as error:
        raise InvalidDocumentFailure(NO_RESULT_MESSAGE, field=REQUEST_KEY) from error


def _report_digest(report: TopicResearchReport) -> str:
    """Compute the canonical digest of one research report's pinned outcome set.

    Args:
        report: Report the run produced.

    Returns:
        Lowercase hexadecimal SHA-256 over the catalog version and the outcome documents, which is
        what extraction compares against the committed value.
    """
    return payload_content_hash(
        {
            "catalog_version": report.catalog_version,
            "outcomes": [
                _outcome_document(outcome).model_dump(mode="json") for outcome in report.outcomes
            ],
        }
    )


def _research_document(
    run_id: RunId, report: TopicResearchReport, *, replayed: bool
) -> ResearchTopicResult:
    """Render one research report as its result document.

    Args:
        run_id: Durable run identifier the report was committed under.
        report: Report the run produced.
        replayed: True when the document is a stored receipt rather than a fresh result.

    Returns:
        The result document, including the digest extraction proves against.
    """
    return ResearchTopicResult(
        analysis_run_id=run_id,
        catalog_version=report.catalog_version,
        outcomes=tuple(_outcome_document(outcome) for outcome in report.outcomes),
        usage=(
            None
            if report.usage is None
            else ResearchUsageDocument(
                topics=report.usage.topics,
                queries=report.usage.queries,
                sources=report.usage.sources,
                passage_bytes=report.usage.passage_bytes,
            )
        ),
        report_digest=_report_digest(report),
        replayed=replayed,
    )


def _outcome_document(outcome: TopicOutcome) -> TopicOutcomeDocument:
    """Render one topic outcome as its result document.

    Args:
        outcome: Outcome the research run produced.

    Returns:
        The document, with the reused entry's label when the catalog answered the topic.
    """
    reused = outcome.reused_claim
    return TopicOutcomeDocument(
        topic=outcome.topic,
        outcome=outcome.outcome,
        kind=outcome.kind,
        canonical_id=None if reused is None else reused.canonical_id,
        label=None if reused is None else reused.label,
        reason=outcome.reason,
        domains=outcome.domains,
        citations=tuple(
            TopicCitationDocument(
                source_title=passage.source_title,
                locator=passage.locator,
                version=passage.version,
                publisher=passage.publisher,
                reuse=passage.reuse,
                access=passage.access,
                excerpt_code_points=passage.excerpt_code_points,
            )
            for passage in outcome.passages
        ),
        needs_review=outcome.needs_review,
    )


def _extraction_document(
    research_run_id: RunId, extraction: KnowledgeExtraction
) -> ExtractKnowledgeResult:
    """Render one review-only extraction as its result document.

    Args:
        research_run_id: The research run the proposals were extracted from.
        extraction: Extraction the pure engine step produced.

    Returns:
        The document, with every unresolved topic still visible and its reason intact.
    """
    return ExtractKnowledgeResult(
        research_run_id=research_run_id,
        catalog_version=extraction.catalog_version,
        topics=tuple(
            ExtractedTopicDocument(
                topic=topic.outcome.topic,
                outcome=topic.outcome.outcome,
                reason=topic.outcome.reason,
                proposals=tuple(_proposal_document(proposal) for proposal in topic.proposals),
            )
            for topic in extraction.topics
        ),
        proposal_count=len(extraction.proposals),
    )


def _proposal_document(proposal: KnowledgeProposal) -> KnowledgeProposalDocument:
    """Render one review-only proposal as its document.

    Args:
        proposal: Proposal the extractor produced.

    Returns:
        The document, whose citation offsets address the passage's own excerpt.
    """
    passage = proposal.span.passage
    return KnowledgeProposalDocument(
        kind=proposal.kind,
        label=proposal.label,
        status=proposal.status,
        domains=proposal.domains,
        matched_terms=proposal.matched_terms,
        citation=KnowledgeCitationDocument(
            source_title=passage.source_title,
            source_url=passage.source_url,
            locator=passage.locator,
            version=passage.version,
            start=proposal.span.start,
            end=proposal.span.end,
            excerpt=proposal.span.excerpt,
        ),
    )


def _dynamic_surface_document(
    label: str, *, key: str, expected: str | None, catalog_version: int
) -> EntityResolutionDocument:
    """Render the decision for a surface the reviewed catalog does not claim at all.

    The analyst may name a skill no reviewed entry covers, so its minted identifier reaches the gap
    stage as a surface the catalog answers with `NEW`. Refusing there costs the whole run for a
    finding the analyst was asked to produce, so the decision is derived from the run's own
    proposal: the identifier the record pins, or the one derived from the label. It is recorded as
    a `skill` reuse at the catalog's own accepted status and carries the one candidate that states
    what the decision rests on — the run's own proposal, in the `unreviewed` domain, because the
    catalog published no row for it. It carries no authority outside the analysis that proposed it.

    Args:
        label: Label the pinned analysis published for the surface.
        key: Normalised surface key the decision is recorded under.
        expected: Canonical identifier the record pins, or `None` when the decision names it.
        catalog_version: Reviewed catalog version the attempt is pinned to.

    Returns:
        The decision document to pin, which the gap payload supplies like any other decision.
    """
    canonical_id = expected or _skill_id_from_label(label)
    return EntityResolutionDocument(
        surface_key=key,
        outcome=ResolutionOutcome.REUSE,
        canonical_id=canonical_id,
        kind="skill",
        status=KnowledgeStatus.ACCEPTED,
        # A reuse decision must state the claim it rests on, and here that claim is the analysis
        # itself: no catalog row was reviewed, so the candidate names the derived label in an
        # `unreviewed` domain rather than borrowing a reviewed one.
        shortlist=(
            ResolutionCandidateDocument(
                canonical_id=canonical_id,
                kind="skill",
                label=skill_label(canonical_id),
                domain="unreviewed",
                status=KnowledgeStatus.ACCEPTED,
                claim=AliasClaimKind.LABEL,
                text=label,
                context=None,
                sense=None,
                context_supported=False,
            ),
        ),
        rationale=(
            "No reviewed catalog entry claims this surface, so the decision reuses the identifier "
            "the pinned analysis proposed for it."
        ),
        catalog_version=catalog_version,
    )


def _skill_id_from_label(label: str) -> str:
    """Return the canonical identifier a derived label stands for.

    Args:
        label: Derived label of a minted skill, such as `Kubernetes cluster operations`.

    Returns:
        `skill:` plus the label lowercased with single spaces read as hyphens, which is the inverse
        of the one label derivation (`skill_label`). It is used only when a decision names no
        identifier, so a catalog-declared id is never re-derived from its label.
    """
    return "skill:" + "-".join(label.lower().split())


def _resolution_document(resolution: EntityResolution) -> EntityResolutionDocument:
    """Render one resolver decision as its result document.

    Args:
        resolution: Decision the resolver produced.

    Returns:
        The document, including the shortlist the decision was made on.
    """
    return EntityResolutionDocument(
        surface_key=resolution.surface_key,
        outcome=resolution.outcome,
        canonical_id=resolution.canonical_id,
        kind=resolution.kind,
        status=resolution.status,
        shortlist=tuple(
            ResolutionCandidateDocument(
                canonical_id=candidate.canonical_id,
                kind=candidate.kind,
                label=candidate.label,
                domain=candidate.domain,
                status=candidate.status,
                claim=candidate.claim,
                text=candidate.text,
                context=candidate.context,
                sense=candidate.sense,
                context_supported=candidate.context_supported,
            )
            for candidate in resolution.shortlist
        ),
        rationale=resolution.rationale,
        catalog_version=resolution.catalog_version,
        context=resolution.context,
    )


def _visible_endpoint(document: VisibleEndpointDocument) -> VisibleEndpoint:
    """Rebuild one graph endpoint record from its document.

    Args:
        document: Endpoint document the caller supplied.

    Returns:
        The runtime value the validator reads, re-validated by its own constructor.
    """
    return VisibleEndpoint(
        id=document.id,
        visibility=document.visibility,
        version=document.version,
        scope=document.scope,
        skill_id=document.skill_id,
        evidence_direction=document.evidence_direction,
    )


def _requested_topic(document: TopicRequestDocument) -> RequestedTopic:
    """Rebuild one requested topic from its document.

    Args:
        document: Topic document the caller supplied or the run pinned.

    Returns:
        The runtime request value, whose own rules refuse a query outside the public field set.
    """
    return RequestedTopic(
        topic=document.topic,
        kind=document.kind,
        queries=tuple(dict(query) for query in document.queries),
    )


def _topic_request_document(document: TopicRequestDocument) -> dict[str, object]:
    """Render one requested topic as the JSON document a pin records.

    Args:
        document: Topic document to render.

    Returns:
        The topic, its kind and its public queries, as canonical-JSON candidates. The queries are
        already restricted to approved public fields, so the document carries no private text.
    """
    return {
        "topic": document.topic,
        "kind": document.kind.value,
        "queries": [dict(query) for query in document.queries],
    }


def _snapshot_request(captured: CapturedSource, *, catalog_version: int) -> dict[str, object]:
    """Render one pinned snapshot and catalog version as the JSON document an analyst run pins.

    The catalog version belongs in the pin beside the snapshot: a replay compares this document, so
    an analysis mapped against an older vocabulary cannot be returned for a request made against the
    current one.

    Args:
        captured: Snapshot already read through the scoped store.
        catalog_version: Reviewed catalog version read once for the attempt.

    Returns:
        The snapshot identifier, its version, its text hash and the pinned catalog version. The text
        itself is deliberately absent: the hash proves identity without storing the posting again.
    """
    return {
        "source_id": captured.source_id,
        "source_version": captured.version,
        "content_hash": captured.content_hash,
        "catalog_version": catalog_version,
    }


def _gap_request(payload: AnalyseGapsPayload, *, catalog_version: int) -> dict[str, object]:
    """Render one gap request as the JSON document its run pins before any call.

    The document is the caller's whole request — reviewed record versions, the two runs the pins
    were read from, candidate references, accepted evidence identifiers and the reviewed catalog
    version — so a replay under the same key compares exactly what the first attempt read, and a
    changed request conflicts instead of returning a receipt for another analysis. It carries the
    records the caller pinned and no source text: every cited document is read from the store
    inside the caller's scope instead.

    Args:
        payload: The validated request.
        catalog_version: Reviewed catalog version read once for this attempt.

    Returns:
        The request document, JSON-shaped and free of source text, prompts and model output.
    """
    return {
        "catalog_version": catalog_version,
        "request": payload.model_dump(mode="json"),
    }


def _require_pinned_catalog(catalog: KnowledgeCatalog, catalog_version: int) -> None:
    """Refuse an attempt whose reviewed catalog moved between its pin and its composition.

    Args:
        catalog: Read-only reviewed catalog the request holds.
        catalog_version: Reviewed catalog version the attempt pinned.

    Raises:
        ValidationFailure: `INVALID_DOCUMENT` when the stored catalog now reports another version.
            Re-mapping the composition against the newer vocabulary would answer a question the
            caller did not ask, so the attempt is refused instead.
    """
    if catalog.current_version() == catalog_version:
        return
    raise ValidationFailure(ErrorCode.INVALID_DOCUMENT, CATALOG_MOVED_MESSAGE)


def _committed_proposal(run: StoredAnalysisRun) -> Mapping[str, object]:
    """Return the committed proposal document of one completed extraction run.

    Args:
        run: Stored run whose `analysis_committed` checkpoint is read.

    Returns:
        The proposal document, exactly as the attempt stored it.

    Raises:
        InvalidDocumentFailure: If the run holds no committed analysis, or the payload is not the
            documented shape.
    """
    checkpoint = run.checkpoint_at(AnalysisRunStage.ANALYSIS_COMMITTED)
    if checkpoint is None:
        raise InvalidDocumentFailure(NO_RESULT_MESSAGE, field=ANALYSIS_KEY)
    analysis = checkpoint.payload.get(ANALYSIS_KEY)
    if not isinstance(analysis, Mapping):
        raise InvalidDocumentFailure(NO_RESULT_MESSAGE, field=ANALYSIS_KEY)
    return cast("Mapping[str, object]", analysis)


def _repairs(run: StoredAnalysisRun) -> int:
    """Return the repair count the attempt recorded.

    Args:
        run: Stored run whose committed analysis checkpoint carries the count.

    Returns:
        The repair count, 0 or 1.

    Raises:
        InvalidDocumentFailure: If the run holds no committed analysis or no usable count.
    """
    checkpoint = run.checkpoint_at(AnalysisRunStage.ANALYSIS_COMMITTED)
    if checkpoint is None:
        raise InvalidDocumentFailure(NO_RESULT_MESSAGE, field=REPAIRS_KEY)
    value = checkpoint.payload.get(REPAIRS_KEY)
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise InvalidDocumentFailure(NO_RESULT_MESSAGE, field=REPAIRS_KEY)
    return value


def _usage(run: StoredAnalysisRun) -> Usage:
    """Return the usage the committed attempt reported.

    Args:
        run: Stored run whose usage column is decoded.

    Returns:
        The reported usage, or an unknown-usage record when nothing was reported. Unknown is never
        reported as zero (T30).

    Raises:
        InvalidDocumentFailure: If the stored usage is not a usable usage document.
    """
    if run.usage is None:
        return Usage(unknown=True)
    try:
        return Usage.model_validate(dict(run.usage))
    except ValueError as error:
        raise InvalidDocumentFailure(NO_RESULT_MESSAGE, field="usage") from error


def _status_document(run: StoredAnalysisRun) -> AnalysisRunStatusDocument:
    """Render one stored run as the typed status document a route reads.

    Args:
        run: Stored run with its checkpoints.

    Returns:
        The status document: identity, pins, budget, last stage, resumability and whether a result
        document is available. No failure message, prompt, excerpt or result document can appear
        in it; the flag only states that the detail read can return one.
    """
    pinned = run.checkpoint_at(AnalysisRunStage.INPUTS_PINNED)
    budget = None if pinned is None else _budget(pinned.payload.get(BUDGET_KEY))
    # The render checkpoint is the only place a result exists, so the flag reports that one fact
    # without copying the document into a read that must stay free of text.
    result_available = (
        run.checkpoint is not None and run.checkpoint.stage is AnalysisRunStage.RESULT_READY
    )
    return AnalysisRunStatusDocument(
        run_id=run.run_id,
        operation=run.operation,
        status=run.status,
        inputs=tuple(
            InputVersionDocument(source_id=pin.source_id, version=pin.version) for pin in run.inputs
        ),
        policy_version=run.policy_version,
        prompt_version=run.prompt_version,
        model=run.model,
        output_schema_name=run.output_schema_name,
        output_schema_version=run.output_schema_version,
        usage=None if run.usage is None else _usage(run),
        error_code=run.error_code,
        started_at=run.started_at,
        finished_at=run.finished_at,
        duration_ms=run.duration_ms,
        budget=budget,
        stage=None if run.checkpoint is None else run.checkpoint.stage,
        checkpoints=len(run.checkpoints),
        resumable=run.resumable,
        result_available=result_available,
    )


def _budget(document: object) -> dict[str, int] | None:
    """Decode the budget a pinned checkpoint recorded.

    Args:
        document: Raw budget value from the checkpoint payload.

    Returns:
        The budget as integers, or `None` when the run recorded none.

    Raises:
        InvalidDocumentFailure: If the value is not a mapping of name to non-negative integer.
    """
    if document is None:
        return None
    if not isinstance(document, Mapping):
        raise InvalidDocumentFailure(NO_RESULT_MESSAGE, field=BUDGET_KEY)
    budget: dict[str, int] = {}
    for name, value in cast("Mapping[object, object]", document).items():
        if not isinstance(name, str) or not isinstance(value, int) or isinstance(value, bool):
            raise InvalidDocumentFailure(NO_RESULT_MESSAGE, field=BUDGET_KEY)
        budget[name] = value
    return budget


def _job_document(run: StoredAnalysisRun, analysis: job_analysis.JobAnalysis) -> AnalyseJobResult:
    """Render one job analysis against its committed run.

    Args:
        run: The committed run, which supplies every provenance field.
        analysis: The handler's projection of the committed proposal.

    Returns:
        The result document.

    Raises:
        InvalidDocumentFailure: If the run is missing a field a complete analysis must state, or is
            not pinned to exactly one snapshot.
    """
    pin = _single_pin(run)
    return AnalyseJobResult(
        analysis_run_id=run.run_id,
        source_id=pin.source_id,
        source_version=pin.version,
        content_hash=analysis.content_hash,
        policy_version=_required_text(run.policy_version, field="policy_version"),
        prompt_version=_required_text(run.prompt_version, field="prompt_version"),
        model=_required_text(run.model, field="model"),
        output_schema_name=_required_text(run.output_schema_name, field="output_schema_name"),
        output_schema_version=_required_version(run.output_schema_version),
        repairs=_repairs(run),
        usage=_usage(run),
        duration_ms=_required_duration(run),
        requirements=tuple(
            JobRequirementDocument(
                logical_key=requirement.logical_key,
                text=requirement.text,
                basis=requirement.basis,
                priority=requirement.priority,
                spans=tuple(_span_document(span) for span in requirement.spans),
                basis_note=requirement.basis_note,
                uncertainty=requirement.uncertainty,
            )
            for requirement in analysis.requirements
        ),
        unknowns=analysis.unknowns,
        replayed=False,
    )


def _candidate_document(
    run: StoredAnalysisRun, analysis: CandidateAnalysis, content_hash: str
) -> AnalyseCandidateResult:
    """Render one candidate analysis against its committed run.

    Args:
        run: The committed run, which supplies every provenance field.
        analysis: The handler's projection of the committed proposal.
        content_hash: Hash of the exact snapshot text the attempt read.

    Returns:
        The result document, still stating that every proposal is pending review.

    Raises:
        InvalidDocumentFailure: If the run is missing a field a complete analysis must state, or is
            not pinned to exactly one snapshot.
    """
    pin = _single_pin(run)
    # A claim keeps its reviewed experience link, and only the reference the call used is dropped:
    # the logical key is the finding's stable identity, so the link survives the attempt.
    experience_keys = {finding.reference: finding.logical_key for finding in analysis.experiences}
    return AnalyseCandidateResult(
        analysis_run_id=run.run_id,
        source_id=pin.source_id,
        source_version=pin.version,
        content_hash=content_hash,
        policy_version=_required_text(run.policy_version, field="policy_version"),
        prompt_version=_required_text(run.prompt_version, field="prompt_version"),
        model=_required_text(run.model, field="model"),
        output_schema_name=_required_text(run.output_schema_name, field="output_schema_name"),
        output_schema_version=_required_version(run.output_schema_version),
        repairs=_repairs(run),
        usage=_usage(run),
        duration_ms=_required_duration(run),
        review_status=analysis.review_status,
        experiences=tuple(_experience_document(item) for item in analysis.experiences),
        claims=tuple(_claim_document(item, experience_keys) for item in analysis.claims),
        transfers=tuple(_transfer_document(item) for item in analysis.transfers),
        replayed=False,
    )


def _experience_document(finding: ExperienceFinding) -> ExperienceFindingDocument:
    """Render one experience finding as its document.

    Args:
        finding: Experience finding of a candidate analysis.

    Returns:
        The document.
    """
    return ExperienceFindingDocument(
        logical_key=finding.logical_key,
        role=finding.role,
        context=finding.context,
        responsibility_count=len(finding.responsibilities),
        uncertainty=finding.uncertainty,
        span=_span_document(finding.span),
    )


def _claim_document(
    finding: ClaimFinding, experience_keys: Mapping[str, str]
) -> ClaimFindingDocument:
    """Render one claim finding as its document.

    Args:
        finding: Claim finding of a candidate analysis.
        experience_keys: Logical key of every experience finding, by the call-local reference the
            claim was linked with. It supplies the claim's reviewed experience link; the reference
            itself never leaves the attempt.

    Returns:
        The document, with the model's call-local experience reference mapped to the experience
        finding's logical key and omitted when the claim names no experience.
    """
    return ClaimFindingDocument(
        logical_key=finding.logical_key,
        skill=finding.skill,
        basis=finding.basis,
        uncertainty=finding.uncertainty,
        asserted_level=finding.asserted_level,
        experience_key=(
            None
            if finding.experience_reference is None
            else experience_keys.get(finding.experience_reference)
        ),
        span=_span_document(finding.span),
    )


def _transfer_document(finding: TransferHypothesis) -> TransferFindingDocument:
    """Render one transfer hypothesis as its document.

    Args:
        finding: Transfer hypothesis of a candidate analysis.

    Returns:
        The document, whose `status` is the hypothesis label the finding carries.
    """
    return TransferFindingDocument(
        logical_key=finding.logical_key,
        from_skill=finding.from_skill,
        to_skill=finding.to_skill,
        condition=finding.condition,
        span=_span_document(finding.span),
    )


def _requirement_records(
    store: RecordStore,
    scope: Scope,
    analysis: job_analysis.JobAnalysis,
    record_ids: Callable[[str], str],
) -> tuple[Requirement, ...]:
    """Mint one private `Requirement` per logical requirement the job analysis mapped.

    The analysis is the source of every value: its wording, its priority and basis as the analyst
    and the priority rule validated them, the canonical skill the membership rule accepted, and the
    earliest verified passage as the record's one citation. A requirement the analysis could not
    map to a reviewed skill mints nothing rather than an empty or guessed mapping, because an
    unresolved item must stay visible on the analysis document instead of being invented away.

    The reuse lookup runs before the mint, through the caller's scoped record list: a requirement
    that shares this snapshot, wording and basis with a stored record is the same logical item, so
    the stored identifier stays and no duplicate is minted. A changed snapshot or changed wording
    is a different item and mints a new record.

    Args:
        store: Scope-filtered record store the existing records are listed through.
        scope: Authenticated owner and journey; the statements filter on it.
        analysis: The committed job analysis, whose spans are the stored text's own slices.
        record_ids: Source of the application-issued identifier each new record carries.

    Returns:
        The records this attempt must write, in the analysis's deterministic order; empty when every
        logical requirement already has a record in this scope.
    """
    existing = _stored_requirement_keys(store, scope)
    minted: list[Requirement] = []
    for requirement in analysis.requirements:
        skill = requirement.skill
        if not skill:
            # An unresolved requirement keeps no invented mapping: it stays on the analysis document
            # as the analysis states it and mints nothing (ADR-008 decision 1).
            continue
        key = (requirement.snapshot_id, requirement.text, requirement.basis)
        if key in existing:
            # The unchanged snapshot already holds this logical item: its identifier is stable and
            # a second record for it would be a duplicate the gap analysis would count twice.
            continue
        existing.add(key)
        minted.append(
            Requirement(
                id=record_ids(REQUIREMENT_ID_PREFIX),
                snapshot_id=requirement.snapshot_id,
                text=requirement.text,
                priority=requirement.priority,
                basis=requirement.basis,
                span=None if not requirement.spans else _requirement_span(requirement.spans[0]),
                target_depth=None,
                mapped_skill_ids=(skill,),
                review_status=KnowledgeStatus.PENDING_REVIEW,
            )
        )
    return tuple(minted)


def _claim_records(
    store: RecordStore,
    scope: Scope,
    analysis: CandidateAnalysis,
    record_ids: Callable[[str], str],
    *,
    asserted_at: datetime,
) -> tuple[CompetencyClaim, ...]:
    """Mint one private `CompetencyClaim` per claim finding the candidate analysis produced.

    The finding supplies the basis and the learner's own level, the analysis supplies the stored
    snapshot the source-backed basis names, and the validated canonical slug is paired back to the
    finding through the call-local reference the proposal made unique: the projection shows the
    reviewed label, so the identifier the membership rule accepted is read from the proposal the
    same analysis carries. A finding whose slug cannot be recovered mints nothing rather than a
    guessed skill.

    `asserted_level` is the learner's own words when the CV states a level, and one fixed honest
    sentence (`UNSTATED_ASSERTED_LEVEL`) when it states none, because dropping the claim would hide
    evidence the gap matrix needs. The scope names the setting the CV attributes the claim to and
    the exact passage that states it, so two findings about one skill stay two distinct records.

    Args:
        store: Scope-filtered record store the existing records are listed through.
        scope: Authenticated owner and journey; the statements filter on it.
        analysis: The committed candidate analysis, whose spans are the stored text's own slices.
        record_ids: Source of the application-issued identifier each new record carries.
        asserted_at: Instant the calling operation records the assertion at, from its clock.

    Returns:
        The records this attempt must write, in proposal order; empty when every claim already has
        an identical record in this scope.
    """
    skills = {claim.reference: claim.skill for claim in analysis.extraction.proposal.claims}
    experiences = {finding.reference: finding for finding in analysis.experiences}
    existing = _stored_claim_keys(store, scope)
    minted: list[CompetencyClaim] = []
    for finding in analysis.findings:
        if not isinstance(finding, ClaimFinding):
            continue
        skill = skills.get(finding.reference)
        if skill is None:
            # A claim whose reviewed skill cannot be recovered keeps no invented mapping and mints
            # nothing; the finding stays on the analysis document as it was proposed.
            continue
        sources: tuple[str, ...] = (
            (analysis.snapshot.source_id,) if finding.basis is ClaimBasis.SOURCE_BACKED else ()
        )
        level = finding.asserted_level or UNSTATED_ASSERTED_LEVEL
        claimed_scope = _claim_scope(finding, experiences)
        key = (skill, finding.basis, claimed_scope, level, sources)
        if key in existing:
            # The same claim over the same saved passage is one logical item: its record identifier
            # stays stable and a re-run mints nothing.
            continue
        existing.add(key)
        minted.append(
            CompetencyClaim(
                id=record_ids(CLAIM_ID_PREFIX),
                skill_id=skill,
                scope=claimed_scope,
                asserted_level=level,
                basis=finding.basis,
                source_ids=sources,
                asserted_at=asserted_at,
            )
        )
    return tuple(minted)


def _requirement_span(span: VerifiedSpan) -> SourceSpan:
    """Render one verified passage as the exact citation a minted requirement records.

    Args:
        span: Passage the projection proved against the pinned job text.

    Returns:
        The `SourceSpan` the requirement contract stores, carrying the stored text's own offsets and
        excerpt and the repository's one retrieval-index state.
    """
    return SourceSpan(
        snapshot_id=span.snapshot_id,
        start=span.start,
        end=span.end,
        excerpt=span.excerpt,
        index_state=SPAN_INDEX_STATE,
    )


def _claim_scope_text(*, role: str | None, context: str | None, start: int, end: int) -> str:
    """Render the claimed setting and passage one claim record is scoped by.

    The sentence is the claim's logical setting: the role and context the CV attributes the claim
    to, or the saved CV as a whole when the claim names no experience, followed by the exact
    passage offsets. The mint and the gap start both render it here, so a stored record is matched
    by the value it was written with rather than by parsing that value back apart.

    Args:
        role: Role the CV attributes the claim to, or `None` for the CV as a whole.
        context: Setting the role was held in, or `None` for the CV as a whole.
        start: Inclusive start offset of the passage that states the claim.
        end: Exclusive end offset of that passage.

    Returns:
        The scope string a minted `CompetencyClaim` carries.
    """
    quoted = f"quoted at {start}-{end} of the saved CV"
    if role is None or context is None:
        return f"The saved CV as a whole; {quoted}"
    return f"{role} in {context}; {quoted}"


def _claim_scope(finding: ClaimFinding, experiences: Mapping[str, ExperienceFinding]) -> str:
    """Describe where one claim holds: its setting in the CV and the passage that states it.

    Args:
        finding: Claim finding whose quote establishes the claim.
        experiences: The analysis's experience findings, keyed by their call-local reference.

    Returns:
        The role and setting the CV attributes the claim to followed by the exact passage offsets,
        or the saved CV as a whole followed by those offsets when the claim names no experience.
        The passage keeps two findings about one skill in one setting as two distinct records, and
        it is stable across a re-run of the same snapshot.
    """
    experience = (
        None
        if finding.experience_reference is None
        else experiences.get(finding.experience_reference)
    )
    return _claim_scope_text(
        role=None if experience is None else experience.role,
        context=None if experience is None else experience.context,
        start=finding.span.start,
        end=finding.span.end,
    )


def _stored_requirement_keys(
    store: RecordStore, scope: Scope
) -> set[tuple[str, str, RequirementBasis]]:
    """Index the requirement records this scope holds by their logical identity.

    Args:
        store: Scope-filtered record store.
        scope: Authenticated owner and journey; the list filters on it.

    Returns:
        One `(snapshot, wording, basis)` key per current `Requirement` record, which is the identity
        a re-analysis of the same unchanged snapshot must reuse.
    """
    return {
        (record.payload.snapshot_id, record.payload.text, record.payload.basis)
        for record in store.list(scope, RecordType.REQUIREMENT)
        if isinstance(record.payload, Requirement)
    }


def _stored_claim_keys(
    store: RecordStore, scope: Scope
) -> set[tuple[str, ClaimBasis, str, str, tuple[str, ...]]]:
    """Index the claim records this scope holds by their logical identity.

    Args:
        store: Scope-filtered record store.
        scope: Authenticated owner and journey; the list filters on it.

    Returns:
        One `(skill, basis, scope, asserted level, sources)` key per current `CompetencyClaim`
        record. The claim contract carries no snapshot field, so the cited sources stand in for the
        snapshot and the scope names the exact passage, which keeps two claims about one skill
        distinct.
    """
    return {
        (
            record.payload.skill_id,
            record.payload.basis,
            record.payload.scope,
            record.payload.asserted_level,
            record.payload.source_ids,
        )
        for record in store.list(scope, RecordType.CLAIM)
        if isinstance(record.payload, CompetencyClaim)
    }


def _reviewed_labels(catalog_version: int) -> Mapping[str, str]:
    """Return the reviewed label of every canonical entry one catalog version published.

    The label is the catalog surface a resolver decision answers, so a record that pins a canonical
    identifier is mapped to its own published label before the decision is asked for. The committed
    reviewed seed document is the engine's own snapshot listing, and it must be the one version the
    attempt pins: a document at another version would map an analysis against a vocabulary the
    analysts never saw.

    Args:
        catalog_version: Reviewed catalog version the gap run pins.

    Returns:
        Canonical identifier to reviewed label, for every entry the version publishes.

    Raises:
        ValidationFailure: `INVALID_DOCUMENT` when the committed seed document is at another
            version than the pin.
        KnowledgeSeedError: If the committed document is missing, unreadable or invalid.
    """
    seed = load_committed_seed()
    if seed.version != catalog_version:
        raise ValidationFailure(
            ErrorCode.INVALID_DOCUMENT, CATALOG_MOVED_MESSAGE, details={"field": "catalog_version"}
        )
    return {entry.id: entry.label for entry in seed.entries}


def _requirement_findings(
    records: Sequence[StoredRecord[StrictModel]],
    *,
    snapshot: SourceSnapshot,
    labels: Mapping[str, str],
    surfaces: ReviewedSurfaces,
) -> tuple[RequirementFindingInput, ...]:
    """Pin every requirement record of one job snapshot with its reviewed mapping decision.

    The record is the authority: its identifier, its version and its catalog-validated
    `mapped_skill_ids` are read from the store, and one finding is pinned per mapped skill so a
    record that involves several reviewed skills is analysed once for each rather than guessed at.
    The reviewed decision is the resolver's answer for that skill's own label, which is the
    surface the catalog claims; a record that maps no skill is refused, and a mapped identifier the
    pinned catalog does not publish keeps a label derived from the identifier itself rather than
    refusing the run, because the analyst may now mint one.

    Args:
        records: Current requirement records the scope holds, in the store's order.
        snapshot: The stored job snapshot the pinning job run read.
        labels: Reviewed label of every entry the pinned catalog version publishes.
        surfaces: Decision collector every mapped surface is recorded on.

    Returns:
        One finding per requirement record and mapped skill, in record and skill order.

    Raises:
        ValidationFailure: `INVALID_DOCUMENT` when a record of this snapshot maps no skill, or when a
            mapped surface is not answered by one reuse of it.
    """
    findings: list[RequirementFindingInput] = []
    for record in records:
        requirement = record.payload
        if not isinstance(requirement, Requirement) or requirement.snapshot_id != snapshot.id:
            continue
        if not requirement.mapped_skill_ids:
            raise ValidationFailure(
                ErrorCode.INVALID_DOCUMENT, GAP_RECORD_MESSAGE, details={"field": "job_run_id"}
            )
        for skill_id in requirement.mapped_skill_ids:
            # A reviewed entry publishes its own label; a slug the analyst minted from the
            # obligation's own words has none to look up, so its label is derived from the
            # identifier. The decision then records that surface as the run's own proposal.
            label = labels.get(skill_id) or skill_label(skill_id)
            findings.append(
                RequirementFindingInput(
                    requirement_id=record.record_id,
                    version=record.version,
                    resolution=surfaces.decide(label, expected=skill_id, field="job_run_id"),
                )
            )
    return tuple(findings)


def _pinned_claims(
    document: AnalyseCandidateResult,
    records: Sequence[StoredRecord[StrictModel]],
    *,
    snapshot: SourceSnapshot,
    surfaces: ReviewedSurfaces,
) -> tuple[PinnedClaimInput, ...]:
    """Pair every claim finding one candidate analysis published with the record it minted.

    A claim record carries no passage, and the analysis document carries no record identifier, so
    the two are joined on the logical identity the mint itself used: the reviewed skill, the basis,
    the claimed setting rendered from the finding's own experience link and exact offsets, and the
    learner's stated level. The skill comes from the published label's reviewed reuse, so the record
    is found by the decision the catalog made rather than by a re-read of the analyst.

    Args:
        document: Committed candidate analysis the run pinned.
        records: Current claim records the scope holds, in the store's order.
        snapshot: The stored candidate snapshot the pinning candidate run read.
        surfaces: Decision collector every claim surface is recorded on.

    Returns:
        One pinned claim per claim finding, in document order, with the record it was minted as.

    Raises:
        ValidationFailure: `INVALID_DOCUMENT` when a finding's passage is not of the pinned
            snapshot, when its mapping is an ambiguity the catalog refuses, when its experience link
            names no finding of the same analysis, or when no single stored record holds its logical
            identity — none, or more than one.
    """
    experiences = {item.logical_key: item for item in document.experiences}
    # A key two records answer is stored as `None`, so only a finding that actually needs it is
    # refused: a duplicate elsewhere in the scope cannot block this run's own pins.
    index: dict[tuple[str, ClaimBasis, str, str], StoredRecord[StrictModel] | None] = {}
    for record in records:
        claim = record.payload
        if not isinstance(claim, CompetencyClaim):
            continue
        key = (claim.skill_id, claim.basis, claim.scope, claim.asserted_level)
        index[key] = None if key in index else record
    claims: list[PinnedClaimInput] = []
    pinned: set[str] = set()
    for position, finding in enumerate(document.claims, start=1):
        span = _verified_span(finding.span)
        if span.snapshot_id != snapshot.id:
            raise ValidationFailure(
                ErrorCode.INVALID_DOCUMENT,
                GAP_RECORD_MESSAGE,
                details={"field": "candidate_run_id"},
            )
        decision = surfaces.decide(finding.skill, expected=None, field="candidate_run_id")
        # A decision names its identifier; the derived one stands in only when it names none, so a
        # label the catalog does not publish still pairs the finding with the record it minted.
        skill_id = decision.canonical_id or _skill_id_from_label(finding.skill)
        scope = _claim_pairing_scope(finding, experiences, span=span)
        key = (skill_id, finding.basis, scope, finding.asserted_level or UNSTATED_ASSERTED_LEVEL)
        minted = index.get(key)
        if minted is None or minted.record_id in pinned:
            raise ValidationFailure(
                ErrorCode.INVALID_DOCUMENT,
                GAP_RECORD_MESSAGE,
                details={"field": "candidate_run_id"},
            )
        claim = minted.payload
        if not isinstance(claim, CompetencyClaim):
            raise ValidationFailure(
                ErrorCode.INVALID_DOCUMENT,
                GAP_RECORD_MESSAGE,
                details={"field": "candidate_run_id"},
            )
        pinned.add(minted.record_id)
        claims.append(
            PinnedClaimInput(
                claim=claim,
                version=minted.version,
                finding=ClaimFindingInput(
                    logical_key=finding.logical_key,
                    reference=f"c{position}",
                    skill=finding.skill,
                    basis=finding.basis,
                    uncertainty=finding.uncertainty,
                    asserted_level=finding.asserted_level,
                    experience_reference=finding.experience_key,
                    span=finding.span,
                ),
            )
        )
    return tuple(claims)


def _claim_pairing_scope(
    finding: ClaimFindingDocument,
    experiences: Mapping[str, ExperienceFindingDocument],
    *,
    span: VerifiedSpan,
) -> str:
    """Render the setting one published claim finding was minted under.

    The value is the one the mint wrote into the record's `scope`, computed from the finding's own
    reviewed experience link and verified passage, so the two are compared as values rather than by
    parsing the stored sentence apart.

    Args:
        finding: Claim finding the candidate analysis published.
        experiences: Experience findings of the same analysis, keyed by their logical key.
        span: The finding's passage, already verified by the caller.

    Returns:
        The scope string the claim record carries.

    Raises:
        ValidationFailure: `INVALID_DOCUMENT` when the finding names an experience the committed
            analysis does not carry.
    """
    if finding.experience_key is None:
        return _claim_scope_text(role=None, context=None, start=span.start, end=span.end)
    experience = experiences.get(finding.experience_key)
    if experience is None:
        raise ValidationFailure(
            ErrorCode.INVALID_DOCUMENT, GAP_RECORD_MESSAGE, details={"field": "candidate_run_id"}
        )
    return _claim_scope_text(
        role=experience.role, context=experience.context, start=span.start, end=span.end
    )


def _pinned_transfers(
    document: AnalyseCandidateResult,
    *,
    snapshot: SourceSnapshot,
    surfaces: ReviewedSurfaces,
) -> tuple[TransferHypothesisInput, ...]:
    """Pin every transfer hypothesis one candidate analysis published, with both its surfaces.

    A transfer is a finding rather than a record, so its condition and passage travel from the
    committed document; its endpoints are the reviewed labels the catalog publishes, and each is
    recorded as the reuse decision the resolver answers for it. The status stays `hypothesis`,
    because a transfer is never promoted to evidence of ability.

    Args:
        document: Committed candidate analysis the run pinned.
        snapshot: The stored candidate snapshot the pinning candidate run read.
        surfaces: Decision collector both endpoints are recorded on.

    Returns:
        One pinned transfer per published finding, in document order.

    Raises:
        ValidationFailure: `INVALID_DOCUMENT` when a hypothesis quotes another snapshot or names an
            endpoint the pinned catalog does not answer with one reuse.
    """
    transfers: list[TransferHypothesisInput] = []
    for position, finding in enumerate(document.transfers, start=1):
        span = _verified_span(finding.span)
        if span.snapshot_id != snapshot.id:
            raise ValidationFailure(
                ErrorCode.INVALID_DOCUMENT,
                GAP_RECORD_MESSAGE,
                details={"field": "candidate_run_id"},
            )
        surfaces.decide(finding.from_skill, expected=None, field="candidate_run_id")
        surfaces.decide(finding.to_skill, expected=None, field="candidate_run_id")
        transfers.append(
            TransferHypothesisInput(
                logical_key=finding.logical_key,
                reference=f"h{position}",
                status="hypothesis",
                from_skill=finding.from_skill,
                to_skill=finding.to_skill,
                condition=finding.condition,
                span=finding.span,
            )
        )
    return tuple(transfers)


def _requirement_finding(
    store: RecordStore, scope: Scope, item: RequirementFindingInput
) -> gap_analysis.RequirementFinding:
    """Read one requirement and pair it with its reviewed mapping decision.

    Args:
        store: Scope-filtered record store.
        scope: Authenticated owner and journey.
        item: Requirement identifier, pinned version and reviewed decision.

    Returns:
        The requirement finding the gap policy reads.

    Raises:
        NotFoundFailure: If the requirement is not visible in this scope.
        ConflictFailure: `STALE_VERSION` if the stored version is not the pinned one.
        ValidationFailure: `INVALID_DOCUMENT` if the stored record is not a requirement.
    """
    stored = store.read(scope, item.requirement_id)
    if not isinstance(stored.payload, Requirement):
        raise ValidationFailure(ErrorCode.INVALID_DOCUMENT, RECORD_MISMATCH_MESSAGE)
    if stored.version != item.version:
        raise ConflictFailure(expected_version=item.version, actual_version=stored.version)
    return gap_analysis.RequirementFinding(
        requirement=stored.payload,
        version=stored.version,
        resolution=item.resolution.to_resolution(),
    )


def _stored_claim(
    store: RecordStore, scope: Scope, item: PinnedClaimInput
) -> gap_analysis.PinnedClaim:
    """Read one claim record and pair it with the finding it was minted from.

    Args:
        store: Scope-filtered record store.
        scope: Authenticated owner and journey.
        item: Claim record, pinned version and finding.

    Returns:
        The pinned claim the gap policy reads.

    Raises:
        NotFoundFailure: If the claim is not visible in this scope.
        ConflictFailure: `STALE_VERSION` if the stored version is not the pinned one.
        ValidationFailure: `INVALID_DOCUMENT` if the stored record is another claim.
    """
    stored = store.read(scope, item.claim.id)
    if stored.version != item.version:
        raise ConflictFailure(expected_version=item.version, actual_version=stored.version)
    if not isinstance(stored.payload, CompetencyClaim) or stored.payload != item.claim:
        raise ValidationFailure(ErrorCode.INVALID_DOCUMENT, RECORD_MISMATCH_MESSAGE)
    return gap_analysis.PinnedClaim(
        claim=stored.payload,
        version=stored.version,
        finding=ClaimFinding(
            logical_key=item.finding.logical_key,
            reference=item.finding.reference,
            skill=item.finding.skill,
            basis=item.finding.basis,
            uncertainty=item.finding.uncertainty,
            asserted_level=item.finding.asserted_level,
            experience_reference=item.finding.experience_reference,
            span=_verified_span(item.finding.span),
        ),
    )


def _stored_snapshot(store: RecordStore, scope: Scope, snapshot: SourceSnapshot) -> SourceSnapshot:
    """Prove one cited source snapshot is the stored one inside the caller's scope.

    Args:
        store: Scope-filtered record store.
        scope: Authenticated owner and journey.
        snapshot: Snapshot document the caller cited.

    Returns:
        The stored snapshot, whose text hash the read has already re-verified.

    Raises:
        NotFoundFailure: If the snapshot is not visible in this scope.
        ValidationFailure: `INVALID_DOCUMENT` if the stored record is another snapshot or another
            record type.
    """
    stored = store.read(scope, snapshot.id)
    record = stored.payload
    if not isinstance(record, CapturedSourceRecord) or record.snapshot != snapshot:
        raise ValidationFailure(ErrorCode.INVALID_DOCUMENT, RECORD_MISMATCH_MESSAGE)
    return record.snapshot


def read_captured_source(
    store: RecordStore, scope: Scope, source_id: SourceId
) -> tuple[CapturedSourceRecord, NormalisedText]:
    """Read one stored capture record and re-verify its exact text hash.

    The saved advert and the saved candidate are resolved through this one read by every path that
    consumes them: the synchronous analysis operations through `AnalysisService._captured_source`,
    and async admission through its pin-resolution step. One read means one refusal shape, so a
    foreign, unknown or deleted identifier answers identically wherever it is asked for (D-06).

    Args:
        store: Scope-filtered record store.
        scope: Authenticated owner and journey; the statement filters on it.
        source_id: Snapshot to read.

    Returns:
        The stored document and its text, which the hash has proved unchanged.

    Raises:
        NotFoundFailure: If the snapshot is not visible in this scope, identical to an unknown
            identifier.
        InvalidDocumentFailure: If the stored document is not a captured source, or its text no
            longer matches the recorded hash.
    """
    stored = store.read(scope, source_id)
    record = stored.payload
    if not isinstance(record, CapturedSourceRecord):
        raise InvalidDocumentFailure(RECORD_MISMATCH_MESSAGE, field="payload")
    text = verify_text_hash(text=record.text, content_hash=record.snapshot.content_hash)
    return record, text


def _stored_evidence(store: RecordStore, scope: Scope, evidence_id: EvidenceId) -> Evidence:
    """Read one accepted evidence record inside the caller's scope.

    Args:
        store: Scope-filtered record store.
        scope: Authenticated owner and journey.
        evidence_id: Evidence record to read.

    Returns:
        The accepted evidence record.

    Raises:
        NotFoundFailure: If the record is not visible in this scope.
        ValidationFailure: `INVALID_DOCUMENT` if the stored record is not evidence.
    """
    stored = store.read(scope, evidence_id)
    if not isinstance(stored.payload, Evidence):
        raise ValidationFailure(ErrorCode.INVALID_DOCUMENT, RECORD_MISMATCH_MESSAGE)
    return stored.payload


def _transfer_hypothesis(item: TransferHypothesisInput) -> TransferHypothesis:
    """Rebuild one transfer hypothesis from its input document.

    Args:
        item: Transfer hypothesis the caller supplied.

    Returns:
        The runtime value the gap policy reads.
    """
    return TransferHypothesis(
        logical_key=item.logical_key,
        reference=item.reference,
        status=item.status,
        from_skill=item.from_skill,
        to_skill=item.to_skill,
        condition=item.condition,
        span=_verified_span(item.span),
    )


def _gap_records(
    result: gap_analysis.GapAnalysisResult, record_ids: Callable[[str], str]
) -> tuple[GapAnalysis, ...]:
    """Mint one reviewable gap analysis per finding the composed result states.

    The finding is the source of every value: the requirement and version it pinned, the analysed
    skill, the classification and basis exactly as the policy established them, the transfer scope
    on an inferred transfer and no other basis, and the exact mapping edge behind the analysis. Each
    claim and source reference is the finding's own pin, so the record never resolves a "latest"
    version, and the record states no learning objective because no objective exists in I1.

    The record is `pending_review` rather than accepted or rejected: the policy proposes a
    classification, and only the review route records a learner's decision. `GapAnalysis` keeps the
    rationale and the residual uncertainty in its one `rationale` field (Engine Spec §3.1; IDD
    §5.1), so the finding's separate uncertainty sentence is appended under a fixed label rather
    than dropped, and a published record never reads more certain than the analysis that produced
    it.

    Args:
        result: Composed findings, in the policy's deterministic requirement-then-skill order.
        record_ids: Source of the application-issued `gap:<uuid7>` identifier each record carries.

    Returns:
        One validated record per finding, in the same order, so the published finding documents can
        carry the identifier that addresses each record. Empty only when the result states no
        finding at all.
    """
    return tuple(
        GapAnalysis(
            id=record_ids(GAP_ID_PREFIX),
            requirement=finding.requirement,
            skill_id=finding.skill_id,
            objective_ids=(),
            classification=finding.classification,
            basis=finding.basis,
            rationale=f"{finding.rationale} {GAP_UNCERTAINTY_LABEL}{finding.uncertainty}",
            transfer_scope=finding.transfer_scope,
            mapping=finding.mapping,
            claim_refs=tuple(
                ClaimVersionRef(id=ref.id, version=ref.version) for ref in finding.claim_refs
            ),
            source_refs=finding.source_refs,
            review_status=KnowledgeStatus.PENDING_REVIEW,
        )
        for finding in result.gaps
    )


def _gap_document(gap: gap_analysis.GapFinding, record: GapAnalysis) -> GapFindingDocument:
    """Render one gap finding as its result document, naming the analysis it minted.

    Args:
        gap: Finding the deterministic policy produced.
        record: The analysis that finding minted, whose identifier the review reads and routes
            address.

    Returns:
        The document, keeping the basis, the rationale, the uncertainty, the exact lineage and the
        record identity a review needs.
    """
    return GapFindingDocument(
        gap_id=record.id,
        gap_version=MINTED_RECORD_VERSION,
        requirement=gap.requirement,
        skill_id=gap.skill_id,
        priority=gap.priority,
        depth=gap.depth,
        classification=gap.classification,
        basis=gap.basis,
        rationale=gap.rationale,
        uncertainty=gap.uncertainty,
        transfer_scope=gap.transfer_scope,
        mapping=gap.mapping,
        claim_refs=tuple(
            GapClaimRefDocument(id=ref.id, version=ref.version, skill_id=ref.skill_id)
            for ref in gap.claim_refs
        ),
        source_refs=gap.source_refs,
        evidence_refs=gap.evidence_refs,
        spans=tuple(_span_document(span) for span in gap.spans),
        recommendation=GapRecommendationDocument(
            kind=gap.recommendation.kind, text=gap.recommendation.text
        ),
    )


def _span_document(span: VerifiedSpan) -> SpanDocument:
    """Render one verified span as its document.

    Args:
        span: Span the extraction runner proved against a pinned capture.

    Returns:
        The document, offsets and quote included.
    """
    return SpanDocument(
        snapshot_id=span.snapshot_id,
        start=span.start,
        end=span.end,
        excerpt=span.excerpt,
    )


def _verified_span(document: SpanDocument) -> VerifiedSpan:
    """Rebuild one verified span from its document.

    Args:
        document: Span document the caller supplied.

    Returns:
        The runtime span value the gap policy reads.
    """
    return VerifiedSpan(
        snapshot_id=document.snapshot_id,
        start=document.start,
        end=document.end,
        excerpt=document.excerpt,
    )


#: Prefix every canonical analysis operation name carries, whose suffix names the work kind.
_ANALYSIS_KIND_PREFIX: Final[str] = "analyse_"


def _accepted_result_operations(operation: str) -> frozenset[str]:
    """Return every operation name a reader of `operation`'s result document accepts.

    A synchronous analysis records the canonical operation name (`analyse_job`,
    `analyse_candidate`), while admission records the queue's own name: `analysis_operations`
    composes `analysis_operation:` plus the work kind. A review parent is admitted under its own
    kind, so its job and candidate children carry `analysis_operation:review`; accepting that name
    is not a type check, because `_stored_result` still validates the stored document against the
    caller's result model, so a review summary is never served as a job document.

    Args:
        operation: Canonical operation name whose result is read, for example `analyse_job`.

    Returns:
        The canonical name, the admitted name for the same kind and the admitted review-parent
        name.

    Notes:
        `analysis_operations` imports this module, so its prefix and helper are imported here rather
        than at module load. The call happens per result read, never inside a loop over rows.
    """
    from roleward.api.analysis_operations import ANALYSIS_OPERATION_PREFIX, operation_name

    kind = operation.removeprefix(_ANALYSIS_KIND_PREFIX)
    return frozenset({operation, f"{ANALYSIS_OPERATION_PREFIX}{kind}", operation_name("review")})


def _stored_result[DocumentT: StrictModel](
    run: StoredAnalysisRun, operations: frozenset[str], model: type[DocumentT], *, replayed: bool
) -> DocumentT:
    """Read one completed run's stored result document into its typed model.

    Args:
        run: Stored run to read.
        operations: Every operation name whose stored result the caller accepts. Membership is the
            only operation check: the stored document is still validated against `model`, so a run
            of another analysis kind is refused even when its operation name is accepted.
        model: Result model the operation registers.
        replayed: Whether the document served is a stored receipt rather than a freshly computed
            result. The stored document itself always records the first attempt, so a replay marks
            its own copy instead of rewriting the receipt.

    Returns:
        The stored result document, re-validated.

    Raises:
        ValidationFailure: `INVALID_DOCUMENT` when the run belongs to another operation or has not
            committed a result document of the requested type.
    """
    if run.operation not in operations:
        raise ValidationFailure(ErrorCode.INVALID_DOCUMENT, WRONG_OPERATION_MESSAGE)
    checkpoint = run.checkpoint_at(AnalysisRunStage.RESULT_READY)
    if checkpoint is None:
        raise ValidationFailure(ErrorCode.INVALID_DOCUMENT, NO_RESULT_MESSAGE)
    try:
        stored = model.model_validate(dict(checkpoint.payload))
    except ValueError as error:
        raise ValidationFailure(ErrorCode.INVALID_DOCUMENT, NO_RESULT_MESSAGE) from error
    if "replayed" in type(stored).model_fields:
        return stored.model_copy(update={"replayed": replayed})
    return stored


#: D-06 family one contract validator's closed code belongs to.
#:
#: The graph validator and the gap policy are deterministic engine steps that predate the facade's
#: error families and raise `ContractValidationError` with a closed code. The application layer is
#: where those codes become the typed families the facade and the transport understand, so a
#: legitimate policy refusal never surfaces as an unhandled 500.
_FAMILY_BY_CODE: Final[Mapping[ErrorCode, type[RolewardError]]] = {
    ErrorCode.INVALID_DOCUMENT: ValidationFailure,
    ErrorCode.UNKNOWN_REFERENCE: ValidationFailure,
    ErrorCode.AMBIGUOUS_ENTITY: ValidationFailure,
    ErrorCode.STALE_VERSION: StaleVersionConflict,
    ErrorCode.POLICY_REJECTED: PermissionFailure,
    ErrorCode.ACCESS_DENIED: PermissionFailure,
    ErrorCode.SOURCE_UNAVAILABLE: ProviderFailure,
    ErrorCode.PROVIDER_UNAVAILABLE: ProviderFailure,
    ErrorCode.BUDGET_EXCEEDED: BudgetFailure,
}


def _translated_failure(error: ContractValidationError) -> RolewardError:
    """Return the D-06 family failure one contract validator's refusal maps to.

    Args:
        error: The validator's typed refusal, whose message the contract documents as safe to show.

    Returns:
        The family member its closed code belongs to, carrying the same code and message. A stale
        version stays retryable, because the caller can reload the record and rebuild the request;
        every other refusal is not.
    """
    family = _FAMILY_BY_CODE.get(error.code, ValidationFailure)
    return family(
        error.code,
        str(error),
        retryable=error.code is ErrorCode.STALE_VERSION,
    )


def _report_phase(on_phase: Callable[[PinnedPhase], None] | None, phase: PinnedPhase) -> None:
    """Report one phase boundary to the executor that supplied an observer.

    Args:
        on_phase: Observer the executor passed, or `None` on the request-time path.
        phase: Boundary this composition just reached.

    Returns:
        None. An observer that raises propagates unchanged, which is how a claimant that lost its
        lease stops the attempt before anything is committed.
    """
    if on_phase is not None:
        on_phase(phase)


def _single_pin(run: StoredAnalysisRun) -> InputPin:
    """Return the one snapshot an analyst run is pinned to.

    Args:
        run: Stored analyst run.

    Returns:
        The pinned snapshot identifier and version.

    Raises:
        InvalidDocumentFailure: If the run is not pinned to exactly one snapshot, which would mean
            two texts could have produced one proposal.
    """
    if len(run.inputs) != 1:
        raise InvalidDocumentFailure(NO_RESULT_MESSAGE, field=INPUTS_KEY)
    return run.inputs[0]


def _pinned_signature(
    scope: Scope, pins: tuple[AnalysisInputPin, ...], *, catalog_version: int
) -> CompatibilityPins:
    """Build the compatibility signature a review's children are judged against.

    The signature is `analysis_operations.compatibility_pins`, which is the one construction the
    repository reconciles its minimal admission digest with INF-D03's full reuse signature. It lives
    beside the admission that writes the minimal digest, so a review child is compared with the
    review by the same rule a retry compares two attempts by, and no third digest exists.

    Args:
        scope: Authenticated owner and journey; the review signature is scoped to both.
        pins: The review's pinned inputs, in the order its admission recorded them.
        catalog_version: Reviewed catalog version the review was mapped against.

    Returns:
        The signature value `assess_reuse` hashes and compares.

    Raises:
        ValueError: If the scope names no journey. A review is journey-scoped, so that is a caller
            defect rather than a domain outcome.
    """
    # `analysis_operations` imports this module, so the shared builder is imported at the call site
    # rather than at module load; the import runs once per review, never inside a loop over rows.
    from roleward.api.analysis_operations import compatibility_pins

    return compatibility_pins(scope, kind="review", pins=pins, catalog_version=catalog_version)


def _required_text(value: str | None, *, field: str) -> str:
    """Return one provenance field a complete run must state.

    Args:
        value: Stored value, or `None`.
        field: Field name, used in the defect message.

    Returns:
        The value.

    Raises:
        InvalidDocumentFailure: If the run completed without it, which would make the result
            unattributable.
    """
    if value is None:
        raise InvalidDocumentFailure(NO_RESULT_MESSAGE, field=field)
    return value


def _required_version(value: int | None) -> int:
    """Return the output document version a complete run must state.

    Args:
        value: Stored version, or `None`.

    Returns:
        The positive version.

    Raises:
        InvalidDocumentFailure: If the run completed without one.
    """
    if value is None or value < 1:
        raise InvalidDocumentFailure(NO_RESULT_MESSAGE, field="output_schema_version")
    return value


def _required_duration(run: StoredAnalysisRun) -> int:
    """Return the duration a complete run measured.

    Args:
        run: Stored run.

    Returns:
        The measured duration in milliseconds.

    Raises:
        InvalidDocumentFailure: If the run completed without a duration.
    """
    if run.duration_ms is None:
        raise InvalidDocumentFailure(NO_RESULT_MESSAGE, field="duration_ms")
    return run.duration_ms


def _optional_int(value: object) -> int | None:
    """Decode one optional integer out of a stored JSON document.

    Args:
        value: Raw value, `None` or an integer.

    Returns:
        The integer, or `None` when the value is null.

    Raises:
        InvalidDocumentFailure: If the value is neither null nor an integer. A boolean is refused
            explicitly, because `isinstance` would read it as `1`.
    """
    if value is None:
        return None
    if not isinstance(value, int) or isinstance(value, bool):
        raise InvalidDocumentFailure(NO_RESULT_MESSAGE, field="catalog_version")
    return value


def _payload[PayloadT: StrictModel](request: OperationRequest, model: type[PayloadT]) -> PayloadT:
    """Narrow one validated invocation to the payload model its operation registered.

    Args:
        request: Validated invocation handed to the handler.
        model: Payload model the registered operation declares.

    Returns:
        The payload, typed as the operation's own model.

    Raises:
        ValueError: If the request's payload is not an instance of `model`, which would mean the
            registry and the handler disagree.
    """
    payload = request.payload
    if not isinstance(payload, model):
        raise ValueError(
            f"operation {request.operation!r} received a payload that is not {model.__name__}"
        )
    return payload


def _document[DocumentT: StrictModel](
    envelope: OperationResult, model: type[DocumentT]
) -> DocumentT:
    """Re-validate one envelope's result document into the operation's typed result model.

    Args:
        envelope: Result of a completed operation.
        model: Result model the registered operation declares.

    Returns:
        The result document as its typed model.

    Raises:
        ValueError: If the envelope carries no result. The facade always sets one for a completed
            operation, so this is a composition defect.
    """
    if envelope.result is None:
        raise ValueError(f"operation {envelope.operation!r} returned no result document")
    return model.model_validate(envelope.result)
