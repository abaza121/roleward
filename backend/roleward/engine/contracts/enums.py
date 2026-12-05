"""Closed enumerations shared by engine contracts.

Each `StrEnum` is a wire vocabulary whose members are exactly the values the specifications name;
a member that no cited section contains must not be added, and adding one is a contract version
event (plan section 5), not an incidental edit. The inline comments name the source section for
every member so a reader can check that nothing here is invented.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Final


class OperationStatus(StrEnum):
    """Terminal status of one facade operation (Engine Spec section 4.1)."""

    COMPLETE = "complete"  # Engine Spec section 4.1: typed result produced.
    NEEDS_INPUT = "needs_input"  # Engine Spec section 4.1: caller input required.
    PARTIAL = "partial"  # Engine Spec section 4.1: result delivered with gaps.
    FAILED = "failed"  # Engine Spec section 4.1: operation produced no authoritative result.


class WorkflowStatus(StrEnum):
    """Lifecycle status of a workflow step (Engine Spec section 4.1)."""

    PENDING = "pending"  # Engine Spec section 4.1.
    RUNNING = "running"  # Engine Spec section 4.1.
    AWAITING_REVIEW = "awaiting_review"  # Engine Spec section 4.1.
    VALIDATED = "validated"  # Engine Spec section 4.1.
    COMMITTED = "committed"  # Engine Spec section 4.1.
    FAILED = "failed"  # Engine Spec section 4.1.
    CANCELLED = "cancelled"  # Engine Spec section 4.1.


class ErrorCode(StrEnum):
    """Closed error vocabulary of the engine and the HTTP layer (D-06, plan section 17.3).

    The first ten members are the documented set in Engine Spec section 4.1. `NOT_FOUND` and
    `IDEMPOTENCY_CONFLICT` were added by the confirmed D-06 decision; they keep missing and unseen
    records indistinguishable and make idempotency conflicts typed. H1 adds `UNAUTHENTICATED` so a
    refused session has a typed code instead of reusing `ACCESS_DENIED`, which D-06 reserves for an
    authenticated caller that may not perform an action. `INTERNAL` closes the set: plan section
    6.6 maps an unhandled failure to a 500, so the HTTP layer needs a code for it even though no
    engine operation may raise one. Every addition so far is additive; removing or renaming a member
    is a contract version event.

    CP9 adds the two transport refusals the input boundary needed: `PAYLOAD_TOO_LARGE` for a body
    over its byte cap and `UNSUPPORTED_MEDIA_TYPE` for a request that declared a type the route does
    not read. Both are appended, so every earlier member keeps its value and position, and both are
    raised through `ValidationFailure`, because a refused request is an input that does not satisfy
    its contract rather than a missing record or a policy denial. The owner decision of 2026-12-05
    records them as additive D-06 codes in `docs/decisions/index.md`; the ADR-004 D-06 table itself
    predates them. They replace the route-local 413/415 rendering that lent `INVALID_DOCUMENT` a
    status its one mapping row does not own.

    The v1 JSON Schema grammar stays frozen at the fourteen members this class published before
    CP9: `V1_ERROR_CODES` below is that grammar, and `schema/v1/ErrorCode.json` is rendered from it
    rather than from this class. The live vocabulary, including the two new codes, is published
    separately as `schema/v2/ErrorCodeV2.json`, so a consumer that names the v1 contract keeps
    decoding exactly the vocabulary it decoded before.
    """

    SOURCE_UNAVAILABLE = "SOURCE_UNAVAILABLE"  # Engine Spec section 4.1.
    INVALID_DOCUMENT = "INVALID_DOCUMENT"  # Engine Spec section 4.1.
    INVALID_MODEL_OUTPUT = "INVALID_MODEL_OUTPUT"  # Engine Spec section 4.1.
    UNKNOWN_REFERENCE = "UNKNOWN_REFERENCE"  # Engine Spec section 4.1.
    AMBIGUOUS_ENTITY = "AMBIGUOUS_ENTITY"  # Engine Spec section 4.1.
    POLICY_REJECTED = "POLICY_REJECTED"  # Engine Spec section 4.1.
    STALE_VERSION = "STALE_VERSION"  # Engine Spec section 4.1.
    BUDGET_EXCEEDED = "BUDGET_EXCEEDED"  # Engine Spec section 4.1.
    PROVIDER_UNAVAILABLE = "PROVIDER_UNAVAILABLE"  # Engine Spec section 4.1.
    ACCESS_DENIED = "ACCESS_DENIED"  # Engine Spec section 4.1.
    UNAUTHENTICATED = "UNAUTHENTICATED"  # H1: no valid session, mapped to HTTP 401 by the API.
    NOT_FOUND = "NOT_FOUND"  # D-06, plan section 17.3.
    IDEMPOTENCY_CONFLICT = "IDEMPOTENCY_CONFLICT"  # D-06, plan section 17.3.
    INTERNAL = "INTERNAL"  # Plan section 6.6: unhandled failure, mapped to HTTP 500 by the API.
    PAYLOAD_TOO_LARGE = "PAYLOAD_TOO_LARGE"  # CP9: body over its cap, mapped to HTTP 413.
    UNSUPPORTED_MEDIA_TYPE = "UNSUPPORTED_MEDIA_TYPE"  # CP9: wrong declared type, HTTP 415.


#: The frozen version 1 grammar of `ErrorCode`: the fourteen members `schema/v1/ErrorCode.json`
#: published before CP9.
#:
#: This is a contract artefact, not a runtime vocabulary: `schema_manifest` renders
#: `schema/v1/ErrorCode.json` from this tuple and never from `ErrorCode`, so adding a member to the
#: live enum cannot move a published v1 byte. It is append-never, in the order the v1 document
#: already lists its values; a new code belongs to the live enum and to the v2 file, and a change
#: here needs a recorded contract-version decision rather than a regeneration.
V1_ERROR_CODES: Final[tuple[str, ...]] = (
    "SOURCE_UNAVAILABLE",
    "INVALID_DOCUMENT",
    "INVALID_MODEL_OUTPUT",
    "UNKNOWN_REFERENCE",
    "AMBIGUOUS_ENTITY",
    "POLICY_REJECTED",
    "STALE_VERSION",
    "BUDGET_EXCEEDED",
    "PROVIDER_UNAVAILABLE",
    "ACCESS_DENIED",
    "UNAUTHENTICATED",
    "NOT_FOUND",
    "IDEMPOTENCY_CONFLICT",
    "INTERNAL",
)


class RelationType(StrEnum):
    """Closed ontology of graph relations (IDD section 3.3).

    Direction and semantics are part of the contract; the comment on each member repeats the
    allowed direction from the IDD table so a validator can reject a reversed or incompatible edge.
    """

    REQUIRES = "REQUIRES"  # IDD section 3.3: JobSnapshot -> Requirement.
    MAPS_TO_SKILL = "MAPS_TO_SKILL"  # IDD section 3.3: Requirement -> Skill.
    HAS_PREREQUISITE = "HAS_PREREQUISITE"  # IDD section 3.3: target -> prerequisite, acyclic.
    IS_SPECIALISATION_OF = "IS_SPECIALISATION_OF"  # IDD section 3.3: narrower -> broader, acyclic.
    RELATED_TO = "RELATED_TO"  # IDD section 3.3: association, may contain cycles.
    TRANSFERABLE_TO = "TRANSFERABLE_TO"  # IDD section 3.3: advisory only, never proof.
    USES_TECHNOLOGY = "USES_TECHNOLOGY"  # IDD section 3.3: Skill/Experience -> Technology.
    HAS_EXPERIENCE = "HAS_EXPERIENCE"  # IDD section 3.3: CandidateProfileVersion -> Experience.
    CLAIMS_COMPETENCY = "CLAIMS_COMPETENCY"  # IDD section 3.3: profile -> CompetencyClaim.
    ABOUT_SKILL = "ABOUT_SKILL"  # IDD section 3.3: CompetencyClaim -> Skill.
    SUPPORTS = "SUPPORTS"  # IDD section 3.3: Evidence -> CompetencyClaim.
    CONTRADICTS = "CONTRADICTS"  # IDD section 3.3: Evidence -> CompetencyClaim.
    TARGETS = "TARGETS"  # IDD section 3.3: LearningObjective -> Skill/Concept.
    TEACHES = "TEACHES"  # IDD section 3.3: Resource -> LearningObjective.
    ASSESSES = "ASSESSES"  # IDD section 3.3: Exercise -> LearningObjective.
    EVALUATES = "EVALUATES"  # IDD section 3.3: Evaluation -> AssessmentAttempt.
    REVEALS = "REVEALS"  # IDD section 3.3: Evaluation -> Observation.
    ADDRESSES = "ADDRESSES"  # IDD section 3.3: LearningObjective -> Observation.


class SkillState(StrEnum):
    """Public skill state shown to a learner (IDD section 5.2)."""

    NOT_ASSESSED = "not_assessed"  # IDD section 5.2.
    FAMILIAR = "familiar"  # IDD section 5.2.
    PRACTISING = "practising"  # IDD section 5.2.
    DEMONSTRATED = "demonstrated"  # IDD section 5.2.
    NEEDS_REVIEW = "needs_review"  # IDD section 5.2.


class CoverageState(StrEnum):
    """Coverage of one objective facet by a source pack (LKRES section 3)."""

    COVERED = "covered"  # LKRES section 3, CoverageReport.
    PARTIAL = "partial"  # LKRES section 3, CoverageReport.
    MISSING = "missing"  # LKRES section 3, CoverageReport.
    CONFLICTING = "conflicting"  # LKRES section 3, CoverageReport.


class RubricOutcome(StrEnum):
    """Outcome of one rubric criterion or one assessment (IDD section 5.2)."""

    MET = "met"  # IDD section 5.2.
    PARTIALLY_MET = "partially_met"  # IDD section 5.2.
    NOT_MET = "not_met"  # IDD section 5.2.
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"  # IDD section 5.2; never promotes a skill.
