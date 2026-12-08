"""Contract tests for the version-2 gap analysis record and its store registration.

Four properties live here, and each one is evidence for a different half of the card.

1. **Version 1 is untouched.** `GapRecord` keeps its exact field set and its committed
   `schema/v1/GapRecord.json` bytes, so a stored v1 gap still decodes at version 1 and the frozen
   v1 digest is unchanged. Publishing the analysis added a file to `schema/v2/` and rewrote no v1
   byte.
2. **The basis is a closed, independent field.** The record keeps the five IDD §5.2 classes and adds
   exactly the four plan §5 bases — documented, inferred transfer, self-report, unknown. The two
   fields are stated separately, neither derives the other, and the declared matrix refuses pairs
   that contradict themselves. An invented basis, an `assessed` basis, a positive match with no
   supporting claim and an omission reported as support are all refused, and no assessment evidence
   link exists to satisfy a validation rule.
3. **Lineage is exact.** The pinned requirement version, source snapshot versions, claim
   identifiers and versions and the IDD §3.3 mapping edge are all required fields; a repeated
   reference, a missing version, a v1 lookalike in the claim grammar and a mismatched mapping are
   refused. The cross-record check rejects a claim from another owner's scope with the same
   `INVALID_DOCUMENT` failure an unknown claim raises, and it writes nothing. A transfer is the one
   basis whose claims are about the related ability the `TRANSFERABLE_TO` edge starts from rather
   than the analysed skill, so the mint of T05's transfer is evidence here too.
4. **The store decodes by contract version.** `RecordType.CLAIM` registers `CompetencyClaim`, both
   versions of the `gap:` record are reachable, the stored `schema_version` selects `GapRecord` or
   `GapAnalysis`, and an unknown version is refused rather than guessed. A real migrated database
   round-trip proves the same path through the adapter.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

import pytest
import sqlalchemy as sa
from pydantic import ValidationError
from sqlalchemy import Engine

from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.metadata import OWNERS, RECORDS
from roleward.adapters.persistence.sqlite.store import SqliteRecordStore, write_transaction
from roleward.engine.contracts import schema_manifest
from roleward.engine.contracts.base import CONTRACT_SCHEMA_VERSION, StrictModel
from roleward.engine.contracts.claim import ClaimBasis, CompetencyClaim
from roleward.engine.contracts.enums import ErrorCode, RelationType
from roleward.engine.contracts.gap_analysis import (
    GAP_ANALYSIS_SCHEMA_VERSION,
    GAP_BASIS_CLASSIFICATIONS,
    GAP_BASIS_MAPPING_RELATIONS,
    POSITIVE_GAP_CLASSIFICATIONS,
    ClaimVersionRef,
    GapAnalysis,
    GapBasis,
    GapMappingRef,
    RequirementVersionRef,
    SourceVersionRef,
    validate_gap_analysis,
)
from roleward.engine.contracts.ids import PersistedId
from roleward.engine.contracts.knowledge import ContractValidationError, KnowledgeStatus
from roleward.engine.contracts.requirements import (
    EVIDENCE_BACKED_GAP_CLASSIFICATIONS,
    GapClassification,
    GapRecord,
    Requirement,
    RequirementBasis,
    RequirementPriority,
    requires_candidate_evidence,
)
from roleward.engine.contracts.scope import Scope
from roleward.engine.contracts.sources import (
    SourceAccessState,
    SourceReusePolicy,
    SourceSnapshot,
    SourceVisibility,
)
from roleward.engine.ports.store import (
    RECORD_MODELS,
    InvalidDocumentFailure,
    RecordType,
    payload_content_hash,
    record_type_of,
)

#: A lowercase UUIDv7 shared by the instance identifiers of the fixtures.
UUID7 = "0190f3a0-1111-7000-8000-abcdefabcdef"

#: A second UUIDv7 for records that must stay distinct from the first.
OTHER_UUID7 = "0190f3a0-5555-7000-8000-abcdefabcdef"

#: Synthetic identifiers; every prefix is a documented D-04 or v2 grammar.
GAP_ID = f"gap:{UUID7}"
REQUIREMENT_ID = f"requirement:{UUID7}"
OTHER_REQUIREMENT_ID = f"requirement:{OTHER_UUID7}"
SOURCE_ID = f"source:{UUID7}"
OTHER_SOURCE_ID = f"source:{OTHER_UUID7}"
JOB_SNAPSHOT_ID = f"source:{OTHER_UUID7}"
CLAIM_ID = f"claim:{UUID7}"
OTHER_CLAIM_ID = f"claim:{OTHER_UUID7}"
PROFILE_ID = f"profile:{UUID7}"

#: Canonical skills the synthetic mappings connect.
SKILL_ID = "skill:api-idempotency"
RELATED_SKILL_ID = "skill:game-networking"
OTHER_SKILL_ID = "skill:concurrency-fundamentals"

#: Pinned record and source versions the fixtures reference.
REQUIREMENT_VERSION = 2
SOURCE_VERSION = 3

#: Fixed assertion and retrieval times so the fixtures stay deterministic.
OBSERVED_AT = datetime(2026, 1, 5, 9, 30, tzinfo=UTC)

#: SHA-256 over the committed `schema/v1` file names and LF-normalised bytes, recorded when I1.10
#: published v2 and revised once when the approved S1 main merge added journey and planning fields.
#: Publishing the analysis record must leave this value unchanged: a change means a committed v1
#: schema moved, which is a contract-version decision rather than a new document. ADR-017
#: decision 3 is the one such decision since: the evidence record gained `demonstration_tier`, so
#: exactly one v1 document's bytes moved and the gap record's own fields and bytes did not.
V1_FROZEN_DIGEST = "5d6a6fcb78308b80393bfd5062a95226114a8e7eaeac96c7d7964717d0766b00"

#: The owner every store fixture is scoped to.
OWNER_ID = "owner-gap-fixture"

#: A fixed commit timestamp for the store round-trip.
COMMIT_TIME = datetime(2026, 12, 4, 9, 30, tzinfo=UTC)

#: A gap identifier whose stored payload declares a contract version the store does not decode.
UNKNOWN_VERSION_GAP_ID = "gap:0190f3a0-9999-7000-8000-abcdefabcdef"


def _requirement(identifier: str = REQUIREMENT_ID) -> Requirement:
    """Build one synthetic inferred requirement, which needs no posting span.

    Args:
        identifier: Requirement identifier the gap analysis must pin.

    Returns:
        A validated requirement carrying synthetic text only.
    """
    return Requirement(
        id=identifier,
        snapshot_id=JOB_SNAPSHOT_ID,
        text="Design reliable HTTP APIs",
        priority=RequirementPriority.ESSENTIAL,
        basis=RequirementBasis.INFERRED,
        review_status=KnowledgeStatus.ACCEPTED,
    )


def _claim(
    identifier: str = CLAIM_ID,
    basis: ClaimBasis = ClaimBasis.SOURCE_BACKED,
    source_ids: tuple[str, ...] = (SOURCE_ID,),
    skill_id: str = SKILL_ID,
) -> CompetencyClaim:
    """Build one synthetic competency claim, documented or self-reported.

    Args:
        identifier: Claim identifier to validate.
        basis: Whether a stored source states the claim or the learner reported it.
        source_ids: Authorised sources a source-backed claim rests on.
        skill_id: Canonical skill the claim is about.

    Returns:
        A validated claim carrying synthetic text only.
    """
    return CompetencyClaim(
        id=identifier,
        skill_id=skill_id,
        scope="Implementing small Python services",
        asserted_level="Working knowledge from a previous team project",
        basis=basis,
        source_ids=source_ids,
        asserted_at=OBSERVED_AT,
    )


def _snapshot(identifier: str = SOURCE_ID, version: int = SOURCE_VERSION) -> SourceSnapshot:
    """Build one synthetic captured CV snapshot at a chosen version.

    Args:
        identifier: `source:<uuid7>` snapshot identifier.
        version: Source version the snapshot carries.

    Returns:
        A validated snapshot with synthetic metadata and no real content.
    """
    return SourceSnapshot(
        id=identifier,
        version=version,
        kind="cv",
        title="Synthetic candidate CV",
        locator="private://synthetic-cv",
        access_state=SourceAccessState.AVAILABLE,
        reuse_policy=SourceReusePolicy.PERMITTED,
        extraction_status="indexed",
        content_hash="0" * 64,
        fetched_at=OBSERVED_AT,
        applicability="backend service development",
        visibility=SourceVisibility.JOURNEY_PRIVATE,
    )


def _support_for(basis: GapBasis) -> dict[str, object]:
    """Return the claim, source and mapping fields one basis requires.

    Args:
        basis: Basis whose minimal valid support is built.

    Returns:
        Field values for `GapAnalysis` that satisfy that basis: a documented claim with its source,
        a self-report without one, a scoped transfer from a related skill, or nothing at all.
    """
    if basis is GapBasis.DOCUMENTED:
        return {
            "claim_refs": ({"id": CLAIM_ID, "version": 1},),
            "source_refs": ({"id": SOURCE_ID, "version": SOURCE_VERSION},),
            "mapping": {
                "relation_type": RelationType.MAPS_TO_SKILL.value,
                "from_id": REQUIREMENT_ID,
                "to_id": SKILL_ID,
            },
        }
    if basis is GapBasis.INFERRED_TRANSFER:
        return {
            "claim_refs": ({"id": CLAIM_ID, "version": 1},),
            "source_refs": ({"id": SOURCE_ID, "version": SOURCE_VERSION},),
            "transfer_scope": "Concurrency reasoning from multiplayer state synchronisation",
            "mapping": {
                "relation_type": RelationType.TRANSFERABLE_TO.value,
                "from_id": RELATED_SKILL_ID,
                "to_id": SKILL_ID,
            },
        }
    if basis is GapBasis.SELF_REPORTED:
        return {
            "claim_refs": ({"id": CLAIM_ID, "version": 1},),
            "mapping": {
                "relation_type": RelationType.MAPS_TO_SKILL.value,
                "from_id": REQUIREMENT_ID,
                "to_id": SKILL_ID,
            },
        }
    return {
        "mapping": {
            "relation_type": RelationType.MAPS_TO_SKILL.value,
            "from_id": REQUIREMENT_ID,
            "to_id": SKILL_ID,
        }
    }


def _payload(
    basis: GapBasis,
    classification: GapClassification,
    *,
    requirement_id: str = REQUIREMENT_ID,
    skill_id: str = SKILL_ID,
) -> dict[str, object]:
    """Build the wire payload of one analysis, without validating it.

    Args:
        basis: Basis the analysis states.
        classification: Gap classification the analysis states.
        requirement_id: Requirement the analysis pins.
        skill_id: Skill the analysis and its mapping point at.

    Returns:
        A JSON-ready payload; validation is the caller's decision so a refusal can be asserted.
    """
    return {
        "schema_version": GAP_ANALYSIS_SCHEMA_VERSION,
        "id": GAP_ID,
        "requirement": {"id": requirement_id, "version": REQUIREMENT_VERSION},
        "skill_id": skill_id,
        "classification": classification.value,
        "basis": basis.value,
        "rationale": "Synthetic rationale that keeps the uncertainty visible.",
        "review_status": KnowledgeStatus.PENDING_REVIEW.value,
        **_support_for(basis),
    }


def _analysis(
    basis: GapBasis = GapBasis.DOCUMENTED,
    classification: GapClassification = GapClassification.SUPPORTED,
) -> GapAnalysis:
    """Build one validated analysis for a basis and classification.

    Args:
        basis: Basis the analysis states.
        classification: Gap classification the analysis states.

    Returns:
        The validated version-2 analysis.
    """
    return GapAnalysis.model_validate(_payload(basis, classification))


def _v1_record() -> GapRecord:
    """Build one valid version-1 gap record over synthetic evidence.

    Returns:
        A `GapRecord` with a supported classification and one synthetic evidence identifier.
    """
    return GapRecord(
        id=GAP_ID,
        requirement_id=REQUIREMENT_ID,
        evidence_ids=(f"evidence:{UUID7}",),
        classification=GapClassification.SUPPORTED,
        rationale="Synthetic v1 rationale.",
        review_status=KnowledgeStatus.ACCEPTED,
    )


def _v1_digest() -> str:
    """Recompute the recorded digest over the committed `schema/v1` set.

    Returns:
        Lowercase SHA-256 over `name\\0bytes\\0` for every v1 file in file-name order, with CRLF
        normalised to LF so a checkout's line-ending policy is not reported as drift.
    """
    digest = hashlib.sha256()
    for path in sorted(schema_manifest.SCHEMA_V1_DIRECTORY.glob("*.json")):
        digest.update(path.name.encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes().replace(b"\r\n", b"\n"))
        digest.update(b"\0")
    return digest.hexdigest()


def test_v1_gap_record_field_set_and_committed_bytes_are_unchanged() -> None:
    """The frozen v1 record keeps its fields, its version and every committed v1 byte."""
    assert CONTRACT_SCHEMA_VERSION == 1
    assert set(GapRecord.model_fields) == {
        "schema_version",
        "id",
        "requirement_id",
        "objective_ids",
        "evidence_ids",
        "classification",
        "rationale",
        "transfer_scope",
        "review_status",
    }
    assert _v1_digest() == V1_FROZEN_DIGEST, (
        "a committed schema/v1 file changed; v1 is frozen, so a new contract belongs in schema/v2"
    )
    assert schema_manifest.schema_drift(schema_manifest.SCHEMA_V1_SET) == ()
    assert schema_manifest.export_name(GapAnalysis) not in {
        schema_manifest.export_name(target) for target in schema_manifest.SCHEMA_V1_SET.exports
    }


def test_a_v1_gap_record_still_decodes_and_a_v2_payload_does_not() -> None:
    """A v1 document decodes at version 1, and the v2 model refuses to reinterpret it."""
    stored = _v1_record().model_dump(mode="json")
    decoded = GapRecord.model_validate(stored)
    assert decoded.schema_version == 1
    assert decoded == _v1_record()
    with pytest.raises(ValidationError):
        GapAnalysis.model_validate(stored)


def test_the_v3_record_is_the_same_gap_identity_at_a_new_version() -> None:
    """The analysis addresses `gap:<uuid7>`, declares version 3 and refuses other versions."""
    assert GAP_ANALYSIS_SCHEMA_VERSION == 3
    assert RecordType.GAP.value == "gap"
    analysis = _analysis()
    assert analysis.id == GAP_ID
    assert analysis.schema_version == 3
    for version in (1, 2, 4):
        with pytest.raises(ValidationError):
            GapAnalysis.model_validate(
                {**_payload(GapBasis.UNKNOWN, GapClassification.UNKNOWN), "schema_version": version}
            )
    # The identifier grammar is the v1 gap grammar, not a second `gap_analysis:` space.
    with pytest.raises(ValidationError):
        GapAnalysis.model_validate(
            {**_payload(GapBasis.UNKNOWN, GapClassification.UNKNOWN), "id": CLAIM_ID}
        )


def test_the_six_classes_and_four_bases_are_closed() -> None:
    """The vocabularies are exactly IDD §5.2's five classes plus `suspected`, and four bases."""
    assert set(GapClassification) == {
        GapClassification.SUPPORTED,
        GapClassification.TRANSFERABLE_NEEDS_VALIDATION,
        GapClassification.PARTIALLY_SUPPORTED,
        GapClassification.CONFIRMED_LEARNING_GAP,
        GapClassification.UNKNOWN,
        GapClassification.SUSPECTED,
    }
    assert {basis.value for basis in GapBasis} == {
        "documented",
        "inferred_transfer",
        "self_reported",
        "unknown",
    }
    assert "assessed" not in {basis.value for basis in GapBasis}
    assert {
        classification.value for tmp in GAP_BASIS_CLASSIFICATIONS.values() for classification in tmp
    } <= {classification.value for classification in GapClassification}
    assert set(GAP_BASIS_CLASSIFICATIONS) == set(GapBasis)
    assert set(GAP_BASIS_MAPPING_RELATIONS) == set(GapBasis)


@pytest.mark.parametrize("basis", ["assessed", "evidence", "assessment", ""])
def test_an_invented_basis_is_refused(basis: str) -> None:
    """A basis outside the closed vocabulary is a document failure, not a stored fifth basis."""
    payload = _payload(GapBasis.UNKNOWN, GapClassification.UNKNOWN)
    with pytest.raises(ValidationError):
        GapAnalysis.model_validate({**payload, "basis": basis})


def test_a_documented_claim_supports_experience_without_an_assessment() -> None:
    """A claim and its CV source are enough: no I4 evidence record is constructed or linked."""
    analysis = _analysis()
    assert analysis.basis is GapBasis.DOCUMENTED
    assert analysis.claim_refs == (ClaimVersionRef(id=CLAIM_ID, version=1),)
    assert analysis.source_refs == (SourceVersionRef(id=SOURCE_ID, version=SOURCE_VERSION),)

    # The cross-record check accepts the scoped claim and snapshot the analysis rests on.
    validate_gap_analysis(
        analysis,
        requirement=_requirement(),
        claims=(_claim(),),
        sources=(_snapshot(),),
    )

    # And the record has no assessment or evidence surface to link one through.
    assert "evidence_ids" not in GapAnalysis.model_fields
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        GapAnalysis.model_validate({**analysis.model_dump(), "evidence_ids": [f"evidence:{UUID7}"]})


def test_an_inferred_transfer_mints_from_a_documented_related_claim() -> None:
    """T05 mints from source-backed experience of the related ability, never of the target skill."""
    analysis = _analysis(
        GapBasis.INFERRED_TRANSFER, GapClassification.TRANSFERABLE_NEEDS_VALIDATION
    )
    related = _claim(skill_id=RELATED_SKILL_ID)
    assert analysis.skill_id == SKILL_ID
    assert analysis.mapping.relation_type is RelationType.TRANSFERABLE_TO
    assert analysis.mapping.from_id == RELATED_SKILL_ID
    assert analysis.mapping.to_id == analysis.skill_id
    assert related.skill_id != analysis.skill_id

    # The transfer is the one basis whose claim is about the mapping's from-end; it mints because
    # IDD §3.3 and T05 rest the hypothesis on that documented related experience.
    validate_gap_analysis(
        analysis,
        requirement=_requirement(),
        claims=(related,),
        sources=(_snapshot(),),
    )


@pytest.mark.parametrize(
    ("basis", "classification"),
    [
        (GapBasis.DOCUMENTED, GapClassification.SUPPORTED),
        (GapBasis.SELF_REPORTED, GapClassification.PARTIALLY_SUPPORTED),
        (GapBasis.INFERRED_TRANSFER, GapClassification.TRANSFERABLE_NEEDS_VALIDATION),
    ],
)
def test_a_positive_match_without_a_claim_is_refused(
    basis: GapBasis, classification: GapClassification
) -> None:
    """Support that claims coverage names the claim it rests on, whatever the basis."""
    payload = _payload(basis, classification)
    payload["claim_refs"] = []
    with pytest.raises(ValidationError, match="competency claim"):
        GapAnalysis.model_validate(payload)


def test_omission_is_unknown_and_never_a_positive_match() -> None:
    """An unknown basis carries nothing, and only the unknown classification may sit beside it."""
    unknown = _analysis(GapBasis.UNKNOWN, GapClassification.UNKNOWN)
    assert unknown.claim_refs == ()
    assert unknown.source_refs == ()
    assert unknown.transfer_scope is None
    validate_gap_analysis(unknown, requirement=_requirement(), claims=(), sources=())

    # Nothing found cannot be reported as a positive match, or as a gap either.
    for classification in (
        GapClassification.SUPPORTED,
        GapClassification.PARTIALLY_SUPPORTED,
        GapClassification.CONFIRMED_LEARNING_GAP,
        GapClassification.TRANSFERABLE_NEEDS_VALIDATION,
    ):
        with pytest.raises(ValidationError, match="cannot rest on the unknown basis"):
            GapAnalysis.model_validate(_payload(GapBasis.UNKNOWN, classification))

    # And a classification cannot claim nothing was found once a claim or source exists.
    documented_with_unknown_class = _payload(GapBasis.DOCUMENTED, GapClassification.UNKNOWN)
    with pytest.raises(ValidationError, match="cannot rest on the documented basis"):
        GapAnalysis.model_validate(documented_with_unknown_class)
    with pytest.raises(ValidationError, match="names no claim and no source"):
        GapAnalysis.model_validate(
            {
                **_payload(GapBasis.UNKNOWN, GapClassification.UNKNOWN),
                "claim_refs": [{"id": CLAIM_ID, "version": 1}],
            }
        )


def test_suspected_is_reachable_only_from_the_bases_that_claim_nothing() -> None:
    """ADR-017 decision 2: a verification request rests on an inferred transfer or on nothing."""
    unknown = _analysis(GapBasis.UNKNOWN, GapClassification.SUSPECTED)
    assert unknown.classification is GapClassification.SUSPECTED
    assert unknown.claim_refs == ()
    assert unknown.source_refs == ()
    assert unknown.transfer_scope is None
    validate_gap_analysis(unknown, requirement=_requirement(), claims=(), sources=())

    transfer = _analysis(GapBasis.INFERRED_TRANSFER, GapClassification.SUSPECTED)
    assert transfer.classification is GapClassification.SUSPECTED
    assert transfer.transfer_scope is not None
    validate_gap_analysis(
        transfer,
        requirement=_requirement(),
        claims=(_claim(skill_id=RELATED_SKILL_ID),),
        sources=(_snapshot(),),
    )

    # A documented or self-reported basis makes a claim, so it cannot state a request for
    # verification: the pair is outside the closed table.
    for basis in (GapBasis.DOCUMENTED, GapBasis.SELF_REPORTED):
        with pytest.raises(ValidationError, match="cannot rest on the"):
            GapAnalysis.model_validate(_payload(basis, GapClassification.SUSPECTED))


def test_suspected_asserts_nothing_so_it_needs_no_claim_and_is_never_positive() -> None:
    """The sixth class sits outside the evidence-backed and the positive-match sets."""
    assert requires_candidate_evidence(GapClassification.SUSPECTED) is False
    assert GapClassification.SUSPECTED not in EVIDENCE_BACKED_GAP_CLASSIFICATIONS
    assert GapClassification.SUSPECTED not in POSITIVE_GAP_CLASSIFICATIONS

    # `_payload` supplies exactly the support its basis implies, and the unknown basis implies
    # none: the record validates with no claim and no source behind a suspected finding.
    suspected = GapAnalysis.model_validate(_payload(GapBasis.UNKNOWN, GapClassification.SUSPECTED))
    assert suspected.claim_refs == ()
    assert suspected.source_refs == ()


@pytest.mark.parametrize("basis", list(GapBasis))
@pytest.mark.parametrize("classification", list(GapClassification))
def test_the_basis_and_classification_matrix_is_exactly_declared(
    basis: GapBasis, classification: GapClassification
) -> None:
    """Every declared pair validates and every undeclared pair is refused."""
    payload = _payload(basis, classification)
    if classification in GAP_BASIS_CLASSIFICATIONS[basis]:
        analysis = GapAnalysis.model_validate(payload)
        assert analysis.basis is basis
        assert analysis.classification is classification
        assert GapAnalysis.model_validate(analysis.model_dump()) == analysis
        return
    with pytest.raises(ValidationError, match="cannot rest on the"):
        GapAnalysis.model_validate(payload)


def test_classification_and_basis_are_independent_fields() -> None:
    """Neither field derives the other: one class takes two bases and one basis two classes."""
    documented = _analysis(GapBasis.DOCUMENTED, GapClassification.SUPPORTED)
    self_reported = _analysis(GapBasis.SELF_REPORTED, GapClassification.SUPPORTED)
    assert documented.classification is self_reported.classification
    assert documented.basis is not self_reported.basis

    asserted = _analysis(GapBasis.SELF_REPORTED, GapClassification.SUPPORTED)
    limitation = _analysis(GapBasis.SELF_REPORTED, GapClassification.CONFIRMED_LEARNING_GAP)
    assert asserted.basis is limitation.basis
    assert asserted.classification is not limitation.classification
    assert POSITIVE_GAP_CLASSIFICATIONS == {
        GapClassification.SUPPORTED,
        GapClassification.PARTIALLY_SUPPORTED,
    }


@pytest.mark.parametrize(
    ("overrides", "fragment"),
    [
        ({"transfer_scope": None}, "requires a transfer_scope"),
        (
            {
                "mapping": {
                    "relation_type": RelationType.MAPS_TO_SKILL.value,
                    "from_id": REQUIREMENT_ID,
                    "to_id": SKILL_ID,
                }
            },
            "cites the TRANSFERABLE_TO edge",
        ),
    ],
)
def test_a_transfer_hypothesis_keeps_its_scope_and_its_edge(
    overrides: dict[str, object], fragment: str
) -> None:
    """A transfer stays a scoped hypothesis over its own edge, never a supported gap."""
    payload = {
        **_payload(GapBasis.INFERRED_TRANSFER, GapClassification.TRANSFERABLE_NEEDS_VALIDATION),
        **overrides,
    }
    with pytest.raises(ValidationError, match=fragment):
        GapAnalysis.model_validate(payload)


@pytest.mark.parametrize(
    "basis",
    [GapBasis.DOCUMENTED, GapBasis.SELF_REPORTED, GapBasis.UNKNOWN],
)
def test_only_a_transfer_basis_carries_a_scope(basis: GapBasis) -> None:
    """A scope on any other basis is refused, mirroring the v1 `GapRecord` rule."""
    classification = {
        GapBasis.DOCUMENTED: GapClassification.SUPPORTED,
        GapBasis.SELF_REPORTED: GapClassification.SUPPORTED,
        GapBasis.UNKNOWN: GapClassification.UNKNOWN,
    }[basis]
    with pytest.raises(ValidationError, match="carries no transfer_scope"):
        GapAnalysis.model_validate(
            {**_payload(basis, classification), "transfer_scope": "Another domain"}
        )


@pytest.mark.parametrize(
    ("basis", "overrides", "fragment"),
    [
        (
            GapBasis.DOCUMENTED,
            {
                "mapping": {
                    "relation_type": RelationType.MAPS_TO_SKILL.value,
                    "from_id": REQUIREMENT_ID,
                    "to_id": OTHER_SKILL_ID,
                }
            },
            "must point at the analysed skill",
        ),
        (
            GapBasis.DOCUMENTED,
            {
                "mapping": {
                    "relation_type": RelationType.MAPS_TO_SKILL.value,
                    "from_id": OTHER_REQUIREMENT_ID,
                    "to_id": SKILL_ID,
                }
            },
            "starts at the requirement this analysis pins",
        ),
        (
            GapBasis.DOCUMENTED,
            {
                "mapping": {
                    "relation_type": RelationType.TRANSFERABLE_TO.value,
                    "from_id": RELATED_SKILL_ID,
                    "to_id": SKILL_ID,
                }
            },
            "cites the MAPS_TO_SKILL edge",
        ),
        (
            GapBasis.UNKNOWN,
            {
                "mapping": {
                    "relation_type": RelationType.RELATED_TO.value,
                    "from_id": RELATED_SKILL_ID,
                    "to_id": SKILL_ID,
                }
            },
            "gives RELATED_TO no role",
        ),
    ],
)
def test_the_mapping_must_be_the_edge_that_produced_the_analysis(
    basis: GapBasis, overrides: dict[str, object], fragment: str
) -> None:
    """A mapping that points elsewhere, or is the wrong row, cannot explain the gap."""
    classification = (
        GapClassification.UNKNOWN if basis is GapBasis.UNKNOWN else GapClassification.SUPPORTED
    )
    payload = {**_payload(basis, classification), **overrides}
    with pytest.raises(ValidationError, match=fragment):
        GapAnalysis.model_validate(payload)


@pytest.mark.parametrize(
    ("ref_field", "value"),
    [
        ("requirement", {"id": REQUIREMENT_ID, "version": 0}),
        ("requirement", {"id": REQUIREMENT_ID}),
        ("claim_refs", [{"id": CLAIM_ID, "version": 0}]),
        ("claim_refs", [{"id": CLAIM_ID}]),
        ("claim_refs", [{"id": PROFILE_ID, "version": 1}]),
        ("source_refs", [{"id": SOURCE_ID, "version": 0}]),
        ("source_refs", [{"id": SOURCE_ID}]),
    ],
)
def test_lineage_references_are_versioned_and_use_the_right_grammar(
    ref_field: str, value: object
) -> None:
    """A reference never means "latest": every version is required and positive."""
    payload = {**_payload(GapBasis.DOCUMENTED, GapClassification.SUPPORTED), ref_field: value}
    if ref_field == "claim_refs" and isinstance(value, list):
        payload["source_refs"] = [{"id": SOURCE_ID, "version": SOURCE_VERSION}]
    with pytest.raises(ValidationError):
        GapAnalysis.model_validate(payload)


def test_a_repeated_claim_or_source_reference_is_refused() -> None:
    """One claim or snapshot is linked once, so a single document is never weighted twice."""
    documented = _payload(GapBasis.DOCUMENTED, GapClassification.SUPPORTED)
    with pytest.raises(ValidationError, match="lists each claim once"):
        GapAnalysis.model_validate(
            {
                **documented,
                "claim_refs": [
                    {"id": CLAIM_ID, "version": 1},
                    {"id": CLAIM_ID, "version": 1},
                ],
            }
        )
    with pytest.raises(ValidationError, match="lists each source snapshot once"):
        GapAnalysis.model_validate(
            {
                **documented,
                "source_refs": [
                    {"id": SOURCE_ID, "version": SOURCE_VERSION},
                    {"id": SOURCE_ID, "version": SOURCE_VERSION},
                ],
            }
        )


def test_the_record_has_no_assessment_or_evidence_surface() -> None:
    """A gap analysis names classification, basis and lineage only; no rubric or evidence field."""
    assert set(GapAnalysis.model_fields) == {
        "schema_version",
        "id",
        "requirement",
        "skill_id",
        "objective_ids",
        "classification",
        "basis",
        "rationale",
        "transfer_scope",
        "mapping",
        "claim_refs",
        "source_refs",
        "review_status",
    }
    for field_name in (
        "evidence_ids",
        "rubric_version",
        "method",
        "assistance_level",
        "claim_direction",
        "evaluation_id",
        "owner_id",
        "journey_id",
        "profile_id",
    ):
        with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
            GapAnalysis.model_validate({**_analysis().model_dump(), field_name: "synthetic"})


def test_the_mapping_reference_names_its_edge_exactly() -> None:
    """A relation has no identifier, so the reference states type and both typed endpoints."""
    assert set(GapMappingRef.model_fields) == {
        "schema_version",
        "relation_type",
        "from_id",
        "to_id",
    }
    with pytest.raises(ValidationError):
        GapMappingRef.model_validate(
            {"relation_type": RelationType.MAPS_TO_SKILL, "from_id": REQUIREMENT_ID}
        )
    with pytest.raises(ValidationError):
        GapMappingRef.model_validate(
            {
                "relation_type": RelationType.MAPS_TO_SKILL,
                "from_id": f"gap_analysis:{UUID7}",
                "to_id": SKILL_ID,
            }
        )
    reference = GapMappingRef(
        relation_type=RelationType.MAPS_TO_SKILL,
        from_id=cast(PersistedId, REQUIREMENT_ID),
        to_id=cast(PersistedId, SKILL_ID),
    )
    assert reference.from_id == REQUIREMENT_ID
    assert RequirementVersionRef.model_fields.keys() == {"schema_version", "id", "version"}


def test_the_store_decodes_a_gap_by_its_declared_schema_version() -> None:
    """One record type, three versions: the payload's declared version selects the model."""
    entry = RECORD_MODELS[RecordType.GAP]
    v1 = _v1_record().model_dump(mode="json")
    analysis = _analysis().model_dump(mode="json")
    # A version-2 payload is the version-3 document minus the member version 3 added, so the current
    # model decodes it and the record keeps the version its own bytes declare.
    earlier = {**analysis, "schema_version": 2}

    assert isinstance(entry.model_validate(v1), GapRecord)
    decoded = entry.model_validate(analysis)
    assert isinstance(decoded, GapAnalysis)
    assert decoded.schema_version == GAP_ANALYSIS_SCHEMA_VERSION
    tolerant = entry.model_validate(earlier)
    assert isinstance(tolerant, GapAnalysis)
    # The version is read from the payload's own bytes rather than from the annotated field, which
    # states the current version for a payload the store writes today.
    assert tolerant.model_dump(mode="json") == earlier

    for payload in (
        {**analysis, "schema_version": 4},
        {**v1, "schema_version": 0},
        {"id": GAP_ID},
        {"id": GAP_ID, "schema_version": "3"},
        {"id": GAP_ID, "schema_version": True},
        [GAP_ID],
    ):
        with pytest.raises(InvalidDocumentFailure) as refused:
            entry.model_validate(payload)
        assert dict(refused.value.details)["field"] in {"schema_version", "payload"}


def test_both_gap_versions_and_a_claim_resolve_to_their_record_types() -> None:
    """`record_type_of` maps the v2 analysis back to the v1 gap type and registers claims."""
    assert record_type_of(_v1_record()) is RecordType.GAP
    assert record_type_of(_analysis()) is RecordType.GAP
    assert record_type_of(_claim()) is RecordType.CLAIM
    assert RECORD_MODELS[RecordType.CLAIM] is CompetencyClaim


def test_the_registry_names_every_record_type_and_round_trips_each_model() -> None:
    """No registry entry is untyped and no type is missing, mirroring the store's own gate."""
    assert set(RECORD_MODELS) == set(RecordType)
    assert len(set(RECORD_MODELS.values())) == len(RECORD_MODELS)
    for record_type, entry in RECORD_MODELS.items():
        if issubclass(entry, StrictModel):
            assert record_type_of(entry.model_construct()) is record_type


def _assert_lineage_refused(
    analysis: GapAnalysis,
    *,
    fragment: str,
    requirement: Requirement | None = None,
    claims: tuple[CompetencyClaim, ...] = (),
    sources: tuple[SourceSnapshot, ...] = (),
) -> None:
    """Assert that the cross-record check refuses one analysis and states why.

    Args:
        analysis: Analysis under test.
        fragment: Safe message fragment the refusal must contain.
        requirement: Scoped requirement, or the fixture requirement when omitted.
        claims: Scoped claims the caller may resolve.
        sources: Scoped snapshots the caller may resolve.
    """
    with pytest.raises(ContractValidationError) as refused:
        validate_gap_analysis(
            analysis,
            requirement=_requirement() if requirement is None else requirement,
            claims=claims,
            sources=sources,
        )
    assert refused.value.code is ErrorCode.INVALID_DOCUMENT
    assert fragment in str(refused.value)


def test_a_claim_from_another_owner_scope_is_refused_like_an_unknown_one() -> None:
    """Only the caller's scoped claims resolve, and a foreign claim is not distinguishable."""
    analysis = _analysis()
    scoped_elsewhere = _claim(identifier=OTHER_CLAIM_ID)
    _assert_lineage_refused(
        analysis,
        fragment="does not resolve in the caller's scope",
        claims=(scoped_elsewhere,),
        sources=(_snapshot(),),
    )
    # Nothing at all in scope produces the identical typed failure, so no oracle leaks existence.
    _assert_lineage_refused(
        analysis,
        fragment="does not resolve in the caller's scope",
        sources=(_snapshot(),),
    )
    # And with the claim in scope the same analysis is accepted.
    validate_gap_analysis(
        analysis,
        requirement=_requirement(),
        claims=(_claim(),),
        sources=(_snapshot(),),
    )


def test_lineage_that_does_not_match_the_pinned_record_is_refused() -> None:
    """A mismatched requirement, skill, source version or unpinned claim source is refused."""
    analysis = _analysis()
    _assert_lineage_refused(
        analysis,
        fragment="is not the one this analysis pins",
        requirement=_requirement(identifier=OTHER_REQUIREMENT_ID),
        claims=(_claim(),),
        sources=(_snapshot(),),
    )
    _assert_lineage_refused(
        analysis,
        fragment="is about another skill",
        claims=(_claim(skill_id=OTHER_SKILL_ID),),
        sources=(_snapshot(),),
    )
    _assert_lineage_refused(
        analysis,
        fragment="pins version",
        claims=(_claim(),),
        sources=(_snapshot(version=SOURCE_VERSION + 1),),
    )
    _assert_lineage_refused(
        analysis,
        fragment="does not pin",
        claims=(_claim(source_ids=(OTHER_SOURCE_ID,)),),
        sources=(_snapshot(), _snapshot(identifier=OTHER_SOURCE_ID)),
    )
    _assert_lineage_refused(
        analysis,
        fragment="does not resolve in the caller's scope",
        claims=(_claim(),),
        sources=(_snapshot(identifier=OTHER_SOURCE_ID),),
    )


def test_a_claim_basis_that_cannot_support_the_analysis_basis_is_refused() -> None:
    """A self-report never documents, and a source-backed claim is never a self-report."""
    _assert_lineage_refused(
        _analysis(),
        fragment="is self-reported and cannot document experience",
        claims=(_claim(basis=ClaimBasis.SELF_REPORTED, source_ids=()),),
        sources=(_snapshot(),),
    )
    _assert_lineage_refused(
        _analysis(GapBasis.SELF_REPORTED, GapClassification.SUPPORTED),
        fragment="is source-backed and cannot be presented as a self-report",
        claims=(_claim(),),
        sources=(_snapshot(),),
    )


def test_a_transfer_claim_must_be_about_the_related_ability() -> None:
    """The relaxation is anchored: the analysed skill and any third skill are both refused."""
    analysis = _analysis(
        GapBasis.INFERRED_TRANSFER, GapClassification.TRANSFERABLE_NEEDS_VALIDATION
    )
    for claim in (_claim(), _claim(skill_id=OTHER_SKILL_ID)):
        _assert_lineage_refused(
            analysis,
            fragment="is not about the related ability this transfer starts from",
            claims=(claim,),
            sources=(_snapshot(),),
        )


def test_a_self_reported_related_claim_cannot_carry_a_transfer() -> None:
    """Related experience must be documented: a learner's own related report stays a self-report."""
    _assert_lineage_refused(
        _analysis(GapBasis.INFERRED_TRANSFER, GapClassification.TRANSFERABLE_NEEDS_VALIDATION),
        fragment="cannot document the related ability a transfer rests on",
        claims=(_claim(basis=ClaimBasis.SELF_REPORTED, source_ids=(), skill_id=RELATED_SKILL_ID),),
        sources=(_snapshot(),),
    )


def test_a_transfer_never_resolves_a_claim_or_source_outside_the_caller_scope() -> None:
    """A foreign or unseen record refuses identically, so anchoring leaks no existence oracle."""
    analysis = _analysis(
        GapBasis.INFERRED_TRANSFER, GapClassification.TRANSFERABLE_NEEDS_VALIDATION
    )
    _assert_lineage_refused(
        analysis,
        fragment="does not resolve in the caller's scope",
        claims=(_claim(identifier=OTHER_CLAIM_ID, skill_id=RELATED_SKILL_ID),),
        sources=(_snapshot(),),
    )
    _assert_lineage_refused(
        analysis,
        fragment="does not resolve in the caller's scope",
        claims=(_claim(skill_id=RELATED_SKILL_ID),),
        sources=(_snapshot(identifier=OTHER_SOURCE_ID),),
    )


def test_a_transfer_still_needs_its_edge_to_the_analysed_skill() -> None:
    """A TRANSFERABLE_TO edge whose target is another skill cannot explain this transfer."""
    with pytest.raises(ValidationError, match="must point at the analysed skill"):
        GapAnalysis.model_validate(
            _payload(
                GapBasis.INFERRED_TRANSFER,
                GapClassification.TRANSFERABLE_NEEDS_VALIDATION,
                skill_id=OTHER_SKILL_ID,
            )
        )


def test_a_duplicate_scoped_record_is_refused_rather_than_resolved() -> None:
    """The caller's own set cannot make one reference ambiguous."""
    _assert_lineage_refused(
        _analysis(),
        fragment="two supplied claims share one identifier",
        claims=(_claim(), _claim()),
        sources=(_snapshot(),),
    )
    _assert_lineage_refused(
        _analysis(),
        fragment="two supplied source snapshots share one identifier",
        claims=(_claim(),),
        sources=(_snapshot(), _snapshot()),
    )


def test_the_v2_schema_stays_frozen_at_the_five_classes_it_published() -> None:
    """The version-2 document keeps its bytes: a sixth class publishes in a later version's file."""
    assert schema_manifest.export_name(GapAnalysis) == "GapAnalysis.json"
    frozen = {
        schema_manifest.export_name(target): target
        for target in schema_manifest.SCHEMA_V2_SET.exports
        if isinstance(target, schema_manifest.FrozenSchemaDocument)
    }
    assert "GapAnalysis.json" in frozen
    committed = (schema_manifest.SCHEMA_V2_DIRECTORY / "GapAnalysis.json").read_bytes()
    assert (
        frozen["GapAnalysis.json"].sha256
        == hashlib.sha256(committed.replace(b"\r\n", b"\n")).hexdigest()
    )
    assert schema_manifest.schema_drift(schema_manifest.SCHEMA_V2_SET) == ()
    assert schema_manifest.schema_sets_drift() == ()

    document = _schema_document("v2", "GapAnalysis.json")
    assert document.get("$schema") == schema_manifest.JSON_SCHEMA_DIALECT
    assert document.get("additionalProperties") is False
    properties = _json_object(document.get("properties"))
    assert properties is not None
    version = _json_object(properties.get("schema_version"))
    assert version == {
        "const": 2,
        "default": 2,
        "title": "Schema Version",
        "type": "integer",
    }
    definitions = _json_object(document.get("$defs"))
    assert definitions is not None
    assert _enum_values(definitions, "GapBasis") == [basis.value for basis in GapBasis]
    # The published grammar, not today's: `suspected` is a version-3 member and cannot appear here.
    assert _enum_values(definitions, "GapClassification") == [
        "supported",
        "transferable_needs_validation",
        "partially_supported",
        "confirmed_learning_gap",
        "unknown",
    ]
    assert set(properties) == {
        "basis",
        "claim_refs",
        "classification",
        "id",
        "mapping",
        "objective_ids",
        "rationale",
        "requirement",
        "review_status",
        "schema_version",
        "skill_id",
        "source_refs",
        "transfer_scope",
    }
    assert "evidence_ids" not in properties


def test_the_v3_schema_publishes_the_sixth_class_beside_the_frozen_sets() -> None:
    """`GapAnalysis` at version 3 is a new document; the v2 file and every earlier byte stay."""
    assert schema_manifest.SCHEMA_GAP_ANALYSIS_SET.version == 5
    assert schema_manifest.SCHEMA_GAP_ANALYSIS_SET.directory.name == "v5"
    assert schema_manifest.SCHEMA_GAP_ANALYSIS_SET.exports == (GapAnalysis,)
    assert schema_manifest.schema_drift(schema_manifest.SCHEMA_GAP_ANALYSIS_SET) == ()

    document = _schema_document("v5", "GapAnalysis.json")
    assert document.get("$schema") == schema_manifest.JSON_SCHEMA_DIALECT
    assert document.get("additionalProperties") is False
    properties = _json_object(document.get("properties"))
    assert properties is not None
    version = _json_object(properties.get("schema_version"))
    assert version == {
        "const": 3,
        "default": 3,
        "title": "Schema Version",
        "type": "integer",
    }
    definitions = _json_object(document.get("$defs"))
    assert definitions is not None
    assert _enum_values(definitions, "GapClassification") == [
        classification.value for classification in GapClassification
    ]
    assert "suspected" in (_enum_values(definitions, "GapClassification") or [])
    assert set(properties) == {
        "basis",
        "claim_refs",
        "classification",
        "id",
        "mapping",
        "objective_ids",
        "rationale",
        "requirement",
        "review_status",
        "schema_version",
        "skill_id",
        "source_refs",
        "transfer_scope",
    }


def _schema_document(version: str, name: str) -> dict[str, object]:
    """Parse one committed schema document of one contract version.

    Args:
        version: Schema directory name, `v1` or `v2`.
        name: File name inside that directory.

    Returns:
        The parsed JSON object.

    Raises:
        AssertionError: If the committed file is not a JSON object.
    """
    document: object = json.loads(
        (schema_manifest.SCHEMA_ROOT / version / name).read_text(encoding="utf-8")
    )
    assert isinstance(document, dict), f"{version}/{name} is not a JSON object"
    return cast("dict[str, object]", document)


def _json_object(value: object) -> dict[str, object] | None:
    """Narrow one parsed JSON value to a string-keyed mapping.

    Args:
        value: Parsed JSON value of unknown shape.

    Returns:
        The value when it is a JSON object, otherwise `None`.
    """
    if not isinstance(value, dict):
        return None
    return cast("dict[str, object]", value)


def _enum_values(definitions: dict[str, object], name: str) -> list[str]:
    """Return one exported enum's member values in document order.

    Args:
        definitions: Parsed `$defs` object of a committed schema.
        name: Definition to read.

    Returns:
        The declared enum values.

    Raises:
        AssertionError: If the definition is absent or its `enum` is not a list of strings.
    """
    definition = _json_object(definitions.get(name))
    assert definition is not None, f"{name} is not defined in the committed schema"
    values = definition.get("enum")
    assert isinstance(values, list), f"{name} declares no enum"
    return [cast("str", value) for value in cast("list[object]", values)]


@pytest.fixture()
def engine(migrated_db_path: Path) -> Iterator[Engine]:
    """Open one engine on this test's private migrated database with its owner row seeded.

    Args:
        migrated_db_path: Copy of the session's upgraded template database.

    Yields:
        The engine; it is disposed afterwards so the database file and WAL sidecar are released.
    """
    created = create_sqlite_engine(migrated_db_path)
    try:
        _seed_owner(created)
        yield created
    finally:
        created.dispose()


@pytest.fixture()
def store(engine: Engine) -> SqliteRecordStore:
    """Build the record store under test on this test's engine.

    Args:
        engine: This test's engine.

    Returns:
        A store with no state of its own, exactly as a request handler would build it.
    """
    return SqliteRecordStore(engine)


def _seed_owner(engine: Engine) -> None:
    """Insert the owner row the scoped record foreign keys need.

    Args:
        engine: This test's engine.
    """
    with write_transaction(engine) as connection:
        connection.execute(
            sa.insert(OWNERS).values(owner_id=OWNER_ID, created_at=COMMIT_TIME.isoformat())
        )


def test_a_v2_analysis_and_a_claim_round_trip_through_the_scoped_store(
    engine: Engine, store: SqliteRecordStore
) -> None:
    """The adapter writes the version the payload declares and decodes both gap versions."""
    scope = Scope(owner_id=OWNER_ID, journey_id=None)
    v1_id = f"gap:{OTHER_UUID7}"
    assert store.put(scope, GAP_ID, _analysis(), created_at=COMMIT_TIME, expected_version=None) == 1
    assert (
        store.put(
            scope,
            v1_id,
            GapRecord.model_validate({**_v1_record().model_dump(mode="json"), "id": v1_id}),
            created_at=COMMIT_TIME,
            expected_version=None,
        )
        == 1
    )
    assert store.put(scope, CLAIM_ID, _claim(), created_at=COMMIT_TIME, expected_version=None) == 1

    stored_v2 = store.read(scope, GAP_ID)
    stored_v1 = store.read(scope, v1_id)
    stored_claim = store.read(scope, CLAIM_ID)
    assert isinstance(stored_v2.payload, GapAnalysis)
    assert stored_v2.schema_version == GAP_ANALYSIS_SCHEMA_VERSION
    assert stored_v2.record_type is RecordType.GAP
    assert isinstance(stored_v1.payload, GapRecord)
    assert stored_v1.schema_version == CONTRACT_SCHEMA_VERSION
    assert isinstance(stored_claim.payload, CompetencyClaim)
    assert stored_claim.record_type is RecordType.CLAIM

    # A stored payload whose declared version the store does not decode is refused, not guessed.
    future = {**_analysis().model_dump(mode="json"), "schema_version": 4}
    with write_transaction(engine) as connection:
        connection.execute(
            sa.insert(RECORDS).values(
                record_id=UNKNOWN_VERSION_GAP_ID,
                version=1,
                record_type=RecordType.GAP.value,
                schema_version=4,
                owner_id=OWNER_ID,
                journey_id=None,
                payload=future,
                # A hash that matches the stored bytes, so the refusal can only be the version.
                content_hash=payload_content_hash(future),
                created_at=COMMIT_TIME.isoformat(),
                superseded_by=None,
            )
        )
    with pytest.raises(InvalidDocumentFailure) as refused:
        store.read(scope, UNKNOWN_VERSION_GAP_ID)
    assert dict(refused.value.details)["field"] == "schema_version"


def test_a_stored_version_2_analysis_decodes_without_rewriting_its_bytes(
    engine: Engine, store: SqliteRecordStore
) -> None:
    """A row an earlier gap contract wrote stays readable, at the version its bytes declare.

    Version 3 only added a member to a closed enum, so this is the one earlier document the current
    model decodes; the payload is returned exactly as stored so the row's content hash still
    verifies, and the version-1 record beside it keeps decoding as `GapRecord`.
    """
    scope = Scope(owner_id=OWNER_ID, journey_id=None)
    current = _analysis()
    earlier = {**current.model_dump(mode="json"), "schema_version": 2}
    v1_payload = _v1_record().model_dump(mode="json")
    for record_id, schema_version, payload in (
        (GAP_ID, 2, earlier),
        (UNKNOWN_VERSION_GAP_ID, CONTRACT_SCHEMA_VERSION, v1_payload),
    ):
        with write_transaction(engine) as connection:
            connection.execute(
                sa.insert(RECORDS).values(
                    record_id=record_id,
                    version=1,
                    record_type=RecordType.GAP.value,
                    schema_version=schema_version,
                    owner_id=OWNER_ID,
                    journey_id=None,
                    payload=payload,
                    content_hash=payload_content_hash(payload),
                    created_at=COMMIT_TIME.isoformat(),
                    superseded_by=None,
                )
            )

    decoded = store.read(scope, GAP_ID)
    assert isinstance(decoded.payload, GapAnalysis)
    # The row states its own version twice, and the two agree: nothing was re-stamped in place.
    assert (decoded.schema_version, decoded.payload.schema_version) == (2, 2)
    assert decoded.payload.model_dump(mode="json") == earlier
    assert decoded.payload.model_dump(exclude={"schema_version"}) == current.model_dump(
        exclude={"schema_version"}
    )

    # The version-1 path is untouched: the same entry still routes version 1 to `GapRecord`.
    legacy = store.read(scope, UNKNOWN_VERSION_GAP_ID)
    assert isinstance(legacy.payload, GapRecord)
    assert legacy.schema_version == CONTRACT_SCHEMA_VERSION
    assert legacy.payload.model_dump(mode="json") == v1_payload
