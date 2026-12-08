"""The Gap Analyst proposal: call-local references and nothing the application must issue.

ADR-008 decision 1 makes the gap classification a model proposal, and decision 2 keeps the
application the only authority on identity, versions, spans and mapping edges. This module is the
seam between the two: the strict output document the analyst returns, and the one rule that keeps a
response from naming anything the application owns.

What a proposal may name
------------------------
A finding names the requirement it classifies by **call-local reference** (`r4`), the pinned claims
it rests on (`c2`, `c5`) and any separately accepted evidence (`e1`), exactly as the context block
this attempt composed numbered them. It never names a `requirement:`/`claim:`/`source:`/`evidence:`
identifier, a record version, a byte offset, an excerpt, a scope or an owner: those are the stored
records' and the application's, and the composer fills them from the pinned inputs
(`roleward.engine.runtime.gap_analysis.analyse_gaps`).

`r1`, `c1` and `e1` are labels inside one call, not identifiers: each shape is a lower-case letter
followed by a positive decimal, so no value can be read as a D-04 identifier even by accident
(ADR-004 D-04). The gateway drops nothing and repairs nothing here — a label the composer cannot
resolve is refused rather than narrowed.

What a proposal may assert
--------------------------
Each finding carries the basis it rests on, the classification that basis supports, the expected
depth when the pinned requirement states one, the residual uncertainty, the reasoning, its
references, and — for a transfer — the scope that says what the transfer does and does not
establish. The four bases are the closed `GapBasis` vocabulary, and the basis/classification matrix
is a contract table (`GAP_BASIS_CLASSIFICATIONS`), so the type layer already excludes a value
outside it.

No field here could carry a proficiency, a mastery, a readiness verdict, a hiring probability, a
score or an assessment result: `StrictModel` forbids unknown fields, so a response that adds one is
refused as a schema failure rather than stored with the field dropped (ADR-008 decision 2). That is
the reason the schema is closed rather than merely narrow.

What this module does not do: it validates no reference against a pinned record, composes no
identifiers, reads no store and calls no model. Those are the composer's and the runner's jobs, and
keeping them out of the schema is what makes "the model proposes, the application validates"
reviewable in one file each.
"""

from __future__ import annotations

from typing import Annotated, Final, Self

from pydantic import Field, StringConstraints, model_validator

from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.gap_analysis import GapBasis
from roleward.engine.contracts.requirements import (
    GapClassification,
    GapTransferScope,
    RequirementDepth,
)

#: Prompt-tree task slug of the Gap Analyst (`prompts/tasks/analyse-gaps/`).
GAP_TASK: Final[str] = "analyse-gaps"

#: Name of the versioned output document one attempt must satisfy, recorded on its run row.
GAP_OUTPUT_SCHEMA_NAME: Final[str] = "GapAnalystProposal"

#: Version of that document. A changed field set is a new version directory and manifest entry.
GAP_OUTPUT_SCHEMA_VERSION: Final[int] = 1

#: Most findings one proposal may state, matching the composer's bound on pinned requirements.
MAX_PROPOSED_FINDINGS: Final[int] = 512

#: Longest rationale or uncertainty one finding may carry.
MAX_NARRATIVE_CHARS: Final[int] = 600

#: A call-local reference to one pinned requirement: `r1` is the first, never an identifier.
RequirementRef = Annotated[str, StringConstraints(pattern=r"^r[1-9][0-9]{0,3}$")]

#: A call-local reference to one pinned claim: `c1` is the first, never an identifier.
ClaimRef = Annotated[str, StringConstraints(pattern=r"^c[1-9][0-9]{0,3}$")]

#: A call-local reference to one separately accepted evidence record: `e1` is the first.
EvidenceRef = Annotated[str, StringConstraints(pattern=r"^e[1-9][0-9]{0,3}$")]

#: One finding's reasoning or residual uncertainty, bounded so a response stays reviewable.
NarrativeText = Annotated[
    str,
    StringConstraints(min_length=1, max_length=MAX_NARRATIVE_CHARS, strip_whitespace=True),
]


class ProposedGapFinding(StrictModel):
    """One requirement the analyst classified, in call-local references.

    The finding states what it rests on and why, and names only what the context block numbered.
    It carries no identifier, version, offset, excerpt, scope of authorisation or owner, so nothing
    here can become authoritative state before the composer has resolved it.

    Attributes:
        requirement: Call-local reference of the pinned requirement this finding classifies, for
            example `r4`. Every pinned requirement is classified exactly once.
        basis: What the classification rests on: documented, inferred transfer, self-report or
            unknown.
        classification: One of the five IDD §5.2 classes, or ADR-017 decision 2's `suspected`, which
            asks for verification and asserts no coverage; only the pair this basis supports is
            accepted.
        depth: Expected depth the pinned requirement states, repeated here so the analyst shows it
            read the record, or `None` when the record states none. The composer checks the value
            against the record and stores the record's own.
        uncertainty: What the analysis still cannot establish about this requirement.
        rationale: Why this classification rests on this basis, in the pinned records' terms.
        claim_refs: Call-local references of the pinned claims the finding rests on, each once.
        evidence_refs: Call-local references of the separately accepted evidence the finding rests
            on, each once. Only a documented finding may name any.
        transfer_scope: For an `inferred_transfer`, what the transfer does and does not establish;
            `None` on every other basis.
    """

    requirement: RequirementRef
    basis: GapBasis
    classification: GapClassification
    depth: RequirementDepth | None = None
    uncertainty: NarrativeText
    rationale: NarrativeText
    claim_refs: tuple[ClaimRef, ...] = ()
    evidence_refs: tuple[EvidenceRef, ...] = ()
    transfer_scope: GapTransferScope | None = None

    @model_validator(mode="after")
    def _references_are_distinct(self) -> Self:
        """Require each cited claim and evidence record to be named once.

        The rule is local to one finding: a repeated reference would weight one claim twice when
        the composer builds the finding's lineage, so it is refused here rather than de-duplicated.

        Returns:
            The validated finding unchanged.

        Raises:
            ValueError: If a claim or evidence reference appears twice in the same finding.
        """
        if len(set(self.claim_refs)) != len(self.claim_refs):
            raise ValueError(
                "a proposed finding names each claim once; a repeated reference would weight one "
                "claim twice in the finding's lineage."
            )
        if len(set(self.evidence_refs)) != len(self.evidence_refs):
            raise ValueError(
                "a proposed finding names each accepted evidence record once; a repeated "
                "reference would weight one record twice."
            )
        return self


class GapAnalystProposal(StrictModel):
    """The complete output of one Gap Analyst attempt: one finding per pinned requirement.

    The document is closed: it carries no scope, owner, journey, run or record identifier, no
    provider detail and no assessment field, and `StrictModel` refuses every key it does not
    declare. Coverage — "every pinned requirement exactly once" — is the composer's check, because
    only the pinned inputs say which requirements the proposal had to cover.

    Attributes:
        findings: The findings, one per pinned requirement. The composer refuses a missing,
            duplicated or unpinned requirement reference.
    """

    findings: tuple[ProposedGapFinding, ...] = Field(max_length=MAX_PROPOSED_FINDINGS)

    @model_validator(mode="after")
    def _requirements_are_named_once(self) -> Self:
        """Refuse two findings for one requirement, which would classify it twice.

        Returns:
            The validated proposal unchanged.

        Raises:
            ValueError: If one requirement reference appears in two findings. A caller could
                otherwise not tell which classification applies, and the composer would have to
                pick one.
        """
        references = [finding.requirement for finding in self.findings]
        if len(set(references)) != len(references):
            raise ValueError(
                "two findings classify one requirement; each pinned requirement is classified "
                "exactly once so no requirement is weighted twice."
            )
        return self
