"""Learning notebook, lesson source pack, coverage, citation and research-run contracts.

LKRES §3 is the normative record list for the source-grounded notebook. This module transcribes the
part I0 needs, together with the invariants LKRES §3, §7 and §9 state:

* `LessonSourcePack` freezes one lesson's selected sources and its coverage at a `ready`, `limited`
  or `blocked` status, and LKRES §4 step 8 requires a non-ready status to say what is missing.
* `CoverageReport` and `CoverageFacet` reuse B1's closed `CoverageState`; a `covered` facet names at
  least one passage and a `missing` facet names none.
* `Citation` pins a claim span to one snapshot, one passage and one pack *version*.
  `validate_pack_citations` is the pure check that a citation only cites a snapshot its own pack
  version selected (LKRES §3, §7), because a single citation cannot see the pack.
* `ResearchRun` records the public-safe queries, provider, budget and usage of one bounded research
  run. Unmeasured usage is `unknown=True` with no cost and never zeros (LKRES §9; T30).
* `NotebookNote` is private author text. LKRES §3 and §8 make a note "never automatically competency
  evidence": the model carries no evidence method, assistance or claim-direction field, and a
  `note:<uuid7>` identifier cannot satisfy B3's `Evidence`.
* `SourceEvaluation` records the authority, relevance, version applicability and licence review of
  one snapshot with the LKRES §3 decision vocabulary.

Three of these records have no D-04 identifier prefix, and this module invents none (plan §17.2,
finding F-03). Their identity is derived instead:

* `LearningNotebook` is keyed by its journey and the plan version it selects — LKRES §3 gives one
  notebook per journey, and a plan revision is what moves it on.
* `SourceEvaluation` is keyed by the `source:<uuid7>` snapshot it reviews and is embedded in the
  reviewed source-library record (L1-02 owns that record).
* `Citation` is keyed by (pack version, snapshot ID, span ID, claim span) and is embedded in the
  answer record whose claim it supports.

`NotebookNote` does carry a `note:<uuid7>` identifier because D-04 defines one. LKRES §3 also names
an optional *lesson* reference on a note; D-04 has no `lesson:` prefix either, so the note records
the objective it was written against and the missing prefix stays a recorded grammar gap instead of
an invented identifier.

Serialisation for E2's manifests: a pack's or a citation's payload is
`model.model_dump(mode="json")` and its bytes come from
`roleward.engine.ports.store.canonical_json_bytes`, the repository's one canonical JSON encoder
(UTF-8, sorted keys, no insignificant whitespace, floats refused). This module deliberately defines
no second encoder; every count and offset below is a strict `int`, and no field of a pack or a
citation manifest is a float, so a hash over those bytes is identical across runs and platforms
(plan §10.1, LK-13 structural).

Deliberately absent, and who owns it: structural span validation — that the span exists in the
snapshot and that its offsets match the stored text — is E3's `engine/library/citations.py`;
semantic support and the repair-or-abstain decision are LKRES §7 with L3-02; the fetched-result
and deduplication records of a `ResearchRun` land with the search and extraction adapters (LKRES
§4 step 4, L2/L5-01); storage, and the one-notebook-per-journey uniqueness constraint, are L1-02.
Timestamps are store metadata (plan §6.2 `records.created_at`), not payload fields, exactly as in
the B2 and B3 records.
"""

from __future__ import annotations

from collections.abc import Sequence
from enum import StrEnum
from typing import Annotated, Final, Self

from pydantic import Field, StringConstraints, model_validator

from .base import StrictModel
from .enums import CoverageState, ErrorCode
from .envelope import RecordVersion, Usage
from .ids import (
    ActivityId,
    JourneyId,
    NoteId,
    ObjectiveId,
    PackId,
    PlanId,
    RunId,
    SourceId,
    SpanId,
    TechnologyId,
)
from .knowledge import ContractValidationError
from .sources import SourceLocator

#: One observable knowledge facet a pack is checked against (LKRES §3 `CoverageReport` "objective
#: facets"; §4 step 1 derives facets from the objective and rubric, not from keyword lists).
FacetName = Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]

#: One question the coverage report could not resolve (LKRES §3 `CoverageReport`).
UnresolvedQuestion = Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]

#: One version conflict between selected sources (LKRES §3 `CoverageReport` "version conflicts").
#:
#: A documented string, not a structured conflict record: LKRES §3 names the field and §4.1 says
#: which version wins, but no section gives a conflict a shape. E3's citation validation and the
#: version-applicability rules of L2 own the structured form; inventing one here would be policy.
VersionConflict = Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]

#: Human-readable explanation a non-ready pack must carry (LKRES §4 step 8 "Save reasons").
PackExplanation = Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]

#: One reason a pack is `limited` or `blocked` (LKRES §3 `LessonSourcePack`; §4 step 8).
PackReason = Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]

#: Selection policy version a pack was built under (LKRES §3 `LessonSourcePack` "selection policy
#: version"; plan §5 makes policy versions independent from the wire contract version).
SourcePolicyVersion = Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]

#: One public-safe research query string (LKRES §3 `ResearchRun` "query strings"; §4 step 3 and §5
#: `plan_research_queries` require queries that carry no candidate or employer-private content).
ResearchQuery = Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]

#: Public-safe topic scope a research run is confined to (LKRES §3 `ResearchRun` "public scope";
#: §4 step 3 "do not include candidate names, CV excerpts, employer-private materials ...").
PublicResearchScope = Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]

#: Search or fetch provider the run used, recorded for provenance (LKRES §3 `ResearchRun`
#: "provider"; §5 "provider provenance"). No specification enumerates providers, so it stays a
#: non-empty string rather than an invented closed vocabulary.
ResearchProviderName = Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]

#: Why a source is topically relevant to the objective it was found for, or why it is not.
#:
#: LKRES §4 step 6 evaluates topical relevance, but no section enumerates relevance grades, so this
#: is a documented string and the graded ranking is L2's search work.
SourceRelevance = Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]

#: What was checked about a source's licence and access before it was stored (LKRES §3).
#:
#: LKRES §3 requires "evidence of licence/access review" and IDD §4.3 makes reuse policy follow from
#: it, but no section enumerates review outcomes beyond the decision itself, so this is a documented
#: string rather than an invented vocabulary.
LicenceReviewEvidence = Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]

#: One reason behind a source evaluation decision (LKRES §3 "decision and reasons").
EvaluationReason = Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]

#: A positive integer budget amount, in the unit its field names: queries, sources, topics, results,
#: bytes or seconds. `strict=True` keeps a JSON `3.0` from silently becoming `3`, so a manifest
#: cannot carry a float where an integer is meant (plan §10.1).
BudgetAmount = Annotated[int, Field(ge=1, strict=True)]

#: Zero-based Unicode code-point offset into the answer or claim text a citation is attached to
#: (Engine Spec §3.2 fixes the same offset convention for source text).
ClaimOffset = Annotated[int, Field(ge=0, strict=True)]

#: Private note text, stored exactly as the author wrote it (LKRES §3 `NotebookNote`; §8).
#:
#: Unlike the engine-authored labels above it is never stripped, because a note is the learner's own
#: text; `pattern=r"\S"` rejects a whitespace-only note without changing what is stored.
NoteText = Annotated[str, StringConstraints(min_length=1, pattern=r"\S")]

#: The selection-policy version this contract set was written against (LKRES §3 example payload).
#:
#: A pack records the policy it was built under so a later policy change cannot silently reinterpret
#: an existing pack. `L2` replaces the value together with the selection rules it implements.
SOURCE_POLICY_VERSION: Final[str] = "source-policy:v1"


class LessonSourcePackStatus(StrEnum):
    """Whether a frozen source pack can carry a lesson (LKRES §3, §4 step 8).

    The three members are the specification's own status values, in its own order; `ready` is the
    only one that carries no caveat.

    Attributes:
        READY: Mandatory coverage is adequate, so the pack may carry a lesson (LKRES §3 status
            `ready`; §4 step 8 "Publish pack when mandatory coverage is adequate").
        LIMITED: The lesson can be delivered only with explicit missing facets (LKRES §3 status
            `limited`; §4 step 8 "else publish `limited` with explicit missing facets").
        BLOCKED: The minimum lesson cannot responsibly be delivered (LKRES §3 status `blocked`;
            §4 step 8; §9 "blocked" state).
    """

    READY = "ready"  # LKRES §3; §4 step 8.
    LIMITED = "limited"  # LKRES §3; §4 step 8.
    BLOCKED = "blocked"  # LKRES §3; §4 step 8; §9.


class SourceAuthority(StrEnum):
    """Authority tier of one source, for ranking and not for trust (LKRES §4 step 6, §4.1).

    LKRES §4 step 6 names the two tiers: prefer "primary official documentation, standards and
    original research", and let "reputable secondary sources supplement rather than override primary
    evidence". LKRES §4.1 adds that "an authority tier is not a guarantee of correctness", so this
    is a ranking input, never a validity claim.

    Attributes:
        PRIMARY: Primary official documentation, a standard or original research (LKRES §4 step 6).
        SECONDARY: A reputable secondary source, which supplements rather than overrides (LKRES §4
            step 6).
    """

    PRIMARY = "primary"  # LKRES §4 step 6.
    SECONDARY = "secondary"  # LKRES §4 step 6.


class SourceEvaluationDecision(StrEnum):
    """Reviewed decision about one source (LKRES §3 `SourceEvaluation`).

    Attributes:
        ACCEPTED: Usable as pack evidence within its reuse policy (LKRES §3 decision list).
        LIMITED: Usable only with a stated limitation, for example one applicable version (LKRES §3
            decision list).
        REJECTED: Not usable; the reasons stay on the evaluation (LKRES §3 decision list).
        PENDING_REVIEW: Decided by nobody yet, so it may not be used as evidence (LKRES §3 decision
            list; the review vocabulary B2 shares for the graph).
    """

    ACCEPTED = "accepted"  # LKRES §3 decision list.
    LIMITED = "limited"  # LKRES §3 decision list.
    REJECTED = "rejected"  # LKRES §3 decision list.
    PENDING_REVIEW = "pending_review"  # LKRES §3 decision list.


class CitationSupportStatus(StrEnum):
    """Whether a passage actually supports the claim it is cited for (LKRES §7).

    LKRES §7 separates this from structural validity: "A semantic support check ... judges whether
    the passage actually entails the claim in its version/context. Structural validity alone does
    not imply entailment." The members are the judgements that section names; a citation whose
    support was never judged records `None` instead, so no value here can be inferred from a
    resolved offset.

    Attributes:
        SUPPORTED: The passage entails the claim in its version and context (LKRES §7 semantic
            support check; §10 "human-reviewed claim/citation pairs supported").
        UNSUPPORTED: The claim is not entailed, so it must be revised, qualified or omitted (LKRES
            §7 "Unsupported claims must be revised, qualified or omitted").
        CONTRADICTORY: The passage contradicts the claim, which must be surfaced rather than hidden
            (LKRES §5 `validate_citations` "contradictory claims"; §7 "contradictory evidence must
            be surfaced").
    """

    SUPPORTED = "supported"  # LKRES §7; §10.
    UNSUPPORTED = "unsupported"  # LKRES §7.
    CONTRADICTORY = "contradictory"  # LKRES §5; §7.


class CitationValidationState(StrEnum):
    """Runtime result of checking one citation (LKRES §3 "validation result", §5, §7).

    The three values are the vocabulary E3's structural validator returns, and E3 owns the checks
    behind them; this contract only fixes the wire values so a citation cannot claim an outcome the
    runtime does not have.

    Attributes:
        VALIDATED: The cited snapshot and passage were retrieved and authorised for the turn, the
            offsets and excerpt matched the stored text and the locator resolved (LKRES §5
            `validate_citations` "validated citations"; §7 structural checks; §10 "100% of committed
            citations resolve to authorised retrieved spans").
        UNSUPPORTED: The citation could not be supported and the claim was revised, qualified or
            omitted instead (LKRES §5 "unsupported/contradictory claims"; §7 "If still unsupported,
            emit an honest limitation").
        UNAVAILABLE: The cited source can no longer be read or has been revoked, so the citation is
            marked rather than silently re-pointed (LKRES §5 `refresh_source` "unavailable status";
            §7 "access unavailable"; §3 deletion rules).
    """

    VALIDATED = "validated"  # LKRES §5; §7; §10.
    UNSUPPORTED = "unsupported"  # LKRES §5; §7.
    UNAVAILABLE = "unavailable"  # LKRES §5; §7; §3.


class ResearchErrorState(StrEnum):
    """Recoverable state a bounded research run ended in (LKRES §9).

    LKRES §9 names exactly these five recoverable states for a failed search, index or model call:
    "return recoverable `limited`, `needs_input`, `budget_exhausted`, `provider_unavailable` or
    `blocked` state".

    Attributes:
        LIMITED: The run produced partial coverage and says which facets are missing (LKRES §9).
        NEEDS_INPUT: The run needs a learner decision, for example a source selection (LKRES §9).
        BUDGET_EXHAUSTED: A query, fetch or cost budget was spent before coverage was reached (LKRES
            §9).
        PROVIDER_UNAVAILABLE: The search, extraction or index provider failed (LKRES §9; B1
            `PROVIDER_UNAVAILABLE`).
        BLOCKED: Research cannot deliver a responsible pack for this objective (LKRES §9).
    """

    LIMITED = "limited"  # LKRES §9.
    NEEDS_INPUT = "needs_input"  # LKRES §9.
    BUDGET_EXHAUSTED = "budget_exhausted"  # LKRES §9.
    PROVIDER_UNAVAILABLE = "provider_unavailable"  # LKRES §9.
    BLOCKED = "blocked"  # LKRES §9.


def unknown_usage() -> Usage:
    """Build the usage record of a run that measured nothing (Engine Spec §4.4; T30).

    Returns:
        A fresh `Usage` with every figure unreported and `unknown=True`. It is a factory rather than
        a shared default so no caller can observe another caller's record, and it is never the
        all-zero record: T30 and LKRES §9 require unknown not to be recorded as zero.
    """
    return Usage(unknown=True)


class CoverageFacet(StrictModel):
    """Coverage of one objective facet by the passages a pack selected.

    Attributes:
        facet: The observable knowledge facet being checked (LKRES §3 `CoverageReport` "objective
            facets"; §4 step 1 derives facets from the objective and rubric).
        status: Closed coverage state, reused from B1's `CoverageState` rather than redeclared, so
            the four members LKRES §3 names have one definition in the contract set.
        passage_ids: Passages that match the facet, each listed once. LKRES §3 requires a `covered`
            facet to name matching passages, and it keeps "no evidence found" (`missing`) distinct
            from "sources disagree" (`conflicting`).
    """

    facet: FacetName
    status: CoverageState
    passage_ids: tuple[SpanId, ...] = ()

    @model_validator(mode="after")
    def _passages_match_the_coverage_state(self) -> Self:
        """Require passages exactly where LKRES §3 requires them, and only once each.

        Returns:
            The validated facet unchanged.

        Raises:
            ValueError: If a `covered` facet names no passage, if a `missing` facet names one, or
                if a passage is listed twice. `partial` and `conflicting` are deliberately
                unconstrained: LKRES §3 states a passage rule for `covered` and `missing` only, and
                inventing one for the other two members would be policy, not an invariant.
        """
        if self.status is CoverageState.COVERED and not self.passage_ids:
            raise ValueError(
                "a coverage facet marked covered must name at least one matching passage; LKRES §3 "
                "requires matching passage IDs, so a facet is never covered by a title match."
            )
        if self.status is CoverageState.MISSING and self.passage_ids:
            raise ValueError(
                "a coverage facet marked missing must name no passage; LKRES §3 keeps a missing "
                "facet as no matching evidence, and a passage would make the status a lie."
            )
        if len(set(self.passage_ids)) != len(self.passage_ids):
            raise ValueError(
                "a coverage facet lists each matching passage once; LKRES §3 reports matching "
                "passage IDs, and a repeated ID would inflate the count a learner is shown."
            )
        return self


class CoverageReport(StrictModel):
    """Facet-by-facet coverage of one objective by the passages a pack selected (LKRES §3).

    Attributes:
        facets: One entry per facet derived from the objective, at least one and never the same
            facet twice, so the report cannot cover a facet twice or leave the objective
            unexamined (LKRES §3, §4 step 1).
        unresolved_questions: Questions the selected sources could not answer (LKRES §3
            `CoverageReport` "unresolved questions"); each is recorded so the pack can say what it
            does not know instead of answering from a guess.
        version_conflicts: Known conflicts between selected source versions (LKRES §3
            `CoverageReport` "version conflicts"; §4.1 "do not blend them into a false consensus").
    """

    facets: tuple[CoverageFacet, ...] = Field(min_length=1)
    unresolved_questions: tuple[UnresolvedQuestion, ...] = ()
    version_conflicts: tuple[VersionConflict, ...] = ()

    @model_validator(mode="after")
    def _facets_are_distinct(self) -> Self:
        """Refuse a report that examines the same facet twice.

        Returns:
            The validated report unchanged.

        Raises:
            ValueError: If two facets share a name. Two statuses for one facet make the pack's
                coverage statement ambiguous, and LKRES §3 reports one status per facet.
        """
        names = [entry.facet for entry in self.facets]
        if len(set(names)) != len(names):
            raise ValueError(
                "a coverage report states one status per facet; LKRES §3 reports each facet once, "
                "so a repeated facet would leave two answers for one question."
            )
        return self


class SourcePackRef(StrictModel):
    """Reference to one frozen source-pack version (LKRES §3 "active pack references", §5).

    It exists because a notebook must pin the pack *version* it uses: LKRES §3 makes a lesson
    reference a "frozen pack version", and D-04 never embeds a version inside an identifier, so the
    version travels beside the `pack:<uuid7>` identifier rather than inside it.

    Attributes:
        pack_id: `pack:<uuid7>` identifier of the pack.
        version: Exact pack version the reference pins.
    """

    pack_id: PackId
    version: RecordVersion


class LessonSourcePack(StrictModel):
    """One immutable, versioned selection of sources for one activity (LKRES §3, §4 step 8).

    A pack is the unit a lesson reads: it names the objective and activity versions it was built
    for, the snapshots a learner authorised, the coverage it reached, and whether it is `ready`,
    `limited` or `blocked`. LKRES §4 step 8 makes a non-ready status explainable and a ready status
    silent:

    * `limited` and `blocked` must carry a non-empty explanation and at least one unresolved facet
      or reason, so a pack cannot be quietly short of evidence.
    * `ready` must carry none of them, so a complete pack cannot also claim a gap.

    Attributes:
        id: `pack:<uuid7>` identifier (D-04). Selection or refresh changes create a new version,
            never new contents under an old identifier (LKRES §3).
        version: Monotonic pack version; every citation names the version it was validated against.
        activity_id: Activity the pack is prepared for (LKRES §3 "activity/objective IDs").
        objective_id: Objective the pack teaches (LKRES §3; Engine Spec §3.1 LearningObjective).
        objective_version: Version of that objective the coverage was computed against, so a later
            objective revision cannot be read as covered by this pack (LKRES §3).
        selected_snapshot_ids: Snapshots the pack selected, each once. Empty is legitimate for a
            `blocked` pack that found nothing it may use (LKRES §4 step 8).
        coverage: Facet coverage of the objective by those snapshots (LKRES §3).
        policy_version: Selection policy the pack was built under (LKRES §3; plan §5).
        user_exclusions: Sources the learner excluded, each once (LKRES §3 "user exclusions"; §6
            "Explicitly deselected sources stay excluded").
        status: Whether the pack may carry a lesson (LKRES §3, §4 step 8).
        unresolved_facets: Facets this pack could not resolve (LKRES §3, §4 step 8).
        reasons: Why the pack is `limited` or `blocked` (LKRES §3, §4 step 8 "Save reasons").
        explanation: The explanation a learner reads, required for `limited` and `blocked`.
        research_run_ids: Research runs that contributed sources, each once (LKRES §5
            `prepare_source_pack` returns "research run refs").
    """

    id: PackId
    version: RecordVersion
    activity_id: ActivityId
    objective_id: ObjectiveId
    objective_version: RecordVersion
    selected_snapshot_ids: tuple[SourceId, ...] = ()
    coverage: CoverageReport
    policy_version: SourcePolicyVersion
    user_exclusions: tuple[SourceId, ...] = ()
    status: LessonSourcePackStatus
    unresolved_facets: tuple[FacetName, ...] = ()
    reasons: tuple[PackReason, ...] = ()
    explanation: PackExplanation | None = None
    research_run_ids: tuple[RunId, ...] = ()

    @model_validator(mode="after")
    def _status_matches_its_explanation(self) -> Self:
        """Require a non-ready pack to say what is missing and a ready pack to claim no gap.

        Returns:
            The validated pack unchanged.

        Raises:
            ValueError: If a `limited` or `blocked` pack has no explanation, names neither an
                unresolved facet nor a reason, or if a `ready` pack carries unresolved facets,
                reasons or an explanation. LKRES §4 step 8 requires the first, and a ready pack that
                also reports a gap would contradict its own status.
        """
        if self.status is LessonSourcePackStatus.READY:
            if self.unresolved_facets or self.reasons or self.explanation is not None:
                raise ValueError(
                    "a ready pack carries no unresolved facet, reason or explanation; LKRES §4 "
                    "step 8 publishes a pack as ready only when its mandatory coverage is "
                    "adequate, so a ready pack that also reports a gap states two statuses."
                )
            return self
        if self.explanation is None:
            raise ValueError(
                f"a {self.status.value} pack requires a non-empty explanation; LKRES §4 step 8 "
                "publishes limited or blocked with explicit missing facets and the reasons saved, "
                "so a non-ready pack that explains nothing must not reach a learner."
            )
        if not (self.unresolved_facets or self.reasons):
            raise ValueError(
                f"a {self.status.value} pack requires at least one unresolved facet or one reason; "
                "LKRES §3 and §4 step 8 make the gap explicit, so a non-ready status with no "
                "recorded gap is not a contract state."
            )
        return self

    @model_validator(mode="after")
    def _lists_are_distinct_and_selections_do_not_overlap(self) -> Self:
        """Refuse duplicate or contradictory source, facet, reason and run entries.

        Returns:
            The validated pack unchanged.

        Raises:
            ValueError: If a snapshot, facet, reason or research run is listed twice, or if one
                snapshot is both selected and excluded. A source that is both is ambiguous, and
                LKRES §6 requires an explicitly deselected source to stay excluded.
        """
        if len(set(self.selected_snapshot_ids)) != len(self.selected_snapshot_ids):
            raise ValueError(
                "a pack selects each source snapshot once; a repeated snapshot ID would count one "
                "source twice in the pack it freezes (LKRES §3)."
            )
        if len(set(self.user_exclusions)) != len(self.user_exclusions):
            raise ValueError(
                "a pack records each learner exclusion once; LKRES §3 lists user exclusions as a "
                "set, so a repeated ID would be a second decision about one source."
            )
        both = set(self.selected_snapshot_ids) & set(self.user_exclusions)
        if both:
            raise ValueError(
                "a pack cannot select and exclude the same source snapshot; LKRES §6 requires an "
                "explicitly deselected source to stay excluded, so the two lists must not overlap."
            )
        if len(set(self.unresolved_facets)) != len(self.unresolved_facets):
            raise ValueError(
                "a pack lists each unresolved facet once; LKRES §3 reports the unresolved facets, "
                "and a repeated facet would double-count one gap."
            )
        if len(set(self.reasons)) != len(self.reasons):
            raise ValueError(
                "a pack lists each reason once; LKRES §4 step 8 saves the reasons a pack is "
                "limited or blocked, and a repeated reason is one decision written twice."
            )
        if len(set(self.research_run_ids)) != len(self.research_run_ids):
            raise ValueError(
                "a pack references each research run once; LKRES §5 returns research run refs, "
                "and a repeated run would count one bounded run twice."
            )
        return self


class Citation(StrictModel):
    """One claim-to-passage citation, pinned to a pack version (LKRES §3, §7).

    It has no identifier of its own: D-04 defines no `citation:` prefix (finding F-03), so a
    citation is keyed by the tuple it already carries — pack version, snapshot, passage and claim
    span — and is embedded in the answer record whose claim it supports. `validate_pack_citations`
    is the pack-side check; a single citation cannot see whether its snapshot is one its pack
    selected.

    Attributes:
        pack_id: `pack:<uuid7>` pack the citation was produced from (LKRES §3).
        pack_version: Exact pack version the citation is valid against. LKRES §3 requires that new
            contents are never substituted under an old citation, so the version travels with it.
        snapshot_id: `source:<uuid7>` snapshot the cited passage belongs to (LKRES §3).
        span_id: `span:<uuid7>` passage the claim rests on (LKRES §3 "source span ID"). E3 owns the
            check that the span exists in that snapshot and that its offsets match the stored text.
        claim_start: Zero-based code-point offset of the first character of the claim in the answer
            text (LKRES §3 "claim ID or answer span"). D-04 has no prefix for a claim, so the answer
            span is used rather than an invented claim identifier.
        claim_end: Exclusive code-point offset of the end of the claim; strictly greater than
            `claim_start`, so no empty claim can be cited.
        display_locator: Section or page locator shown with the citation, when the passage has one
            (LKRES §3 "display locator"; §7 "inline citation anchors tied to ... section/page").
        support: Semantic support judgement, or `None` when support was never judged. LKRES §7 makes
            structural validity insufficient for entailment, so `None` is the honest value for a
            structurally validated citation and is never read as support.
        validation: Runtime validation result (LKRES §3 "validation result"; E3 owns the checks).
    """

    pack_id: PackId
    pack_version: RecordVersion
    snapshot_id: SourceId
    span_id: SpanId
    claim_start: ClaimOffset
    claim_end: ClaimOffset
    display_locator: SourceLocator | None = None
    support: CitationSupportStatus | None = None
    validation: CitationValidationState

    @model_validator(mode="after")
    def _claim_span_is_ordered(self) -> Self:
        """Require a non-empty claim span.

        Returns:
            The validated citation unchanged.

        Raises:
            ValueError: If `claim_start >= claim_end`, which would cite a claim that occupies no
                text and therefore asserts nothing a passage could support (LKRES §3, §7).
        """
        if self.claim_start >= self.claim_end:
            raise ValueError(
                "a citation claim span must be non-empty with an exclusive end; got "
                f"claim_start={self.claim_start} and claim_end={self.claim_end}. LKRES §7 ties "
                "every citation to a claim, and an empty span supports nothing."
            )
        return self

    def claim_slice(self, claim_text: str) -> str:
        """Return the exact claim text this citation is attached to.

        Args:
            claim_text: The committed answer or claim text the span addresses. Offsets are
                zero-based Unicode code points, the same convention Engine Spec §3.2 fixes for
                source text.

        Returns:
            `claim_text[claim_start:claim_end]`, which is never empty.

        Raises:
            ContractValidationError: If the span ends after the claim text. The message reports
                offsets and lengths only: the claim text is learner content and never appears in an
                error (D-06).
        """
        if self.claim_end > len(claim_text):
            raise ContractValidationError(
                ErrorCode.INVALID_DOCUMENT,
                f"citation claim span [{self.claim_start}:{self.claim_end}] ends after the "
                f"{len(claim_text)}-code-point claim text; LKRES §7 requires a citation to address "
                "a claim span that is inside the answer it annotates.",
            )
        return claim_text[self.claim_start : self.claim_end]


def validate_pack_citations(pack: LessonSourcePack, citations: Sequence[Citation]) -> None:
    """Reject citations that do not belong to this pack version or cite an unselected snapshot.

    Pure: no I/O, no clock, no mutation, and no span lookup — whether a span exists in its snapshot
    and quotes the stored text is E3's structural check, which needs the snapshot text. This is the
    invariant one citation cannot check alone: LKRES §3 and §7 allow a citation only to a snapshot
    that the pack version retrieved and authorised, so the pack is the second argument.

    Args:
        pack: The frozen pack version a committed answer was produced from.
        citations: Every citation of that answer, in display order.

    Raises:
        ContractValidationError: With `INVALID_DOCUMENT` when a citation names another pack or
            another pack version, and with `UNKNOWN_REFERENCE` when it cites a snapshot this pack
            version does not select. Neither message carries an excerpt or claim text (D-06).
    """
    selected = set(pack.selected_snapshot_ids)
    for citation in citations:
        if citation.pack_id != pack.id or citation.pack_version != pack.version:
            raise ContractValidationError(
                ErrorCode.INVALID_DOCUMENT,
                f"citation names pack {citation.pack_id} version {citation.pack_version} but is "
                f"validated against pack {pack.id} version {pack.version}; LKRES §3 pins a "
                "citation to its pack version and forbids substituting new contents under an old "
                "citation.",
            )
        if citation.snapshot_id not in selected:
            raise ContractValidationError(
                ErrorCode.UNKNOWN_REFERENCE,
                f"citation passage {citation.span_id} belongs to snapshot {citation.snapshot_id}, "
                f"which pack {pack.id} version {pack.version} does not select; LKRES §3 and §7 "
                "allow a citation only to a snapshot that pack version retrieved and authorised.",
            )


class SourceEvaluation(StrictModel):
    """Reviewed assessment of one source snapshot (LKRES §3 `SourceEvaluation`).

    It has no identifier of its own (D-04 defines no prefix, finding F-03): it is keyed by the
    snapshot it reviews and embedded in the reviewed source-library record, which L1-02 owns. LKRES
    §3 requires the authority, relevance, applicable version, evidence of the licence and access
    review, the decision and the reasons; LKRES §4 step 6 is the review it records.

    Attributes:
        snapshot_id: `source:<uuid7>` snapshot this evaluation reviews.
        authority: Primary or secondary tier (LKRES §4 step 6, §4.1).
        relevance: Why the source is topically relevant, or not, to the objective it was found for.
            A documented string: LKRES §4 step 6 names topical relevance but no section enumerates
            relevance grades, and closing that vocabulary is L2's ranking work.
        applicable_technology_ids: Canonical technologies and version families the source applies
            to (LKRES §3 "applicable technology/version"; §4.1 version compatibility), or empty when
            it applies independently of a version.
        licence_review_evidence: What was checked about licence and access before the snapshot was
            stored (LKRES §3 "evidence of licence/access review"; IDD §4.3 reuse policy). A
            documented string, because no specification enumerates review outcomes beyond the
            decision itself.
        decision: Accepted, limited, rejected or pending review (LKRES §3 decision list).
        reasons: Why the decision was made, at least one, so no source is rejected or accepted
            without a recorded reason (LKRES §3 "decision and reasons").
    """

    snapshot_id: SourceId
    authority: SourceAuthority
    relevance: SourceRelevance
    applicable_technology_ids: tuple[TechnologyId, ...] = ()
    licence_review_evidence: LicenceReviewEvidence
    decision: SourceEvaluationDecision
    reasons: tuple[EvaluationReason, ...] = Field(min_length=1)


class ResearchBudget(StrictModel):
    """Limits one bounded research run may spend (LKRES §9).

    The defaults are the provisional per-run limits LKRES §9 states: "up to 3 public queries, 5
    fetched sources and 3 missing topics per research run ... 10 search results per query, 2 MiB
    extracted text per source, 30 seconds per fetch, subject to stricter provider/rights limits".
    They are transcribed once here; a caller or an operator policy may narrow them, never widen them
    silently. The operator's cumulative cost ceiling is set before live calls and belongs to the
    provider configuration, not to one run record (LKRES §9).

    Attributes:
        max_queries: Public-safe queries one run may issue.
        max_fetched_sources: Sources one run may fetch and extract.
        max_missing_topics: Missing topics one run may research.
        max_results_per_query: Search results considered per query.
        max_extracted_bytes_per_source: Extracted text bytes stored per source; 2 MiB.
        max_fetch_seconds: Wall-clock limit of one fetch.
    """

    max_queries: BudgetAmount = 3
    max_fetched_sources: BudgetAmount = 5
    max_missing_topics: BudgetAmount = 3
    max_results_per_query: BudgetAmount = 10
    max_extracted_bytes_per_source: BudgetAmount = 2 * 1024 * 1024
    max_fetch_seconds: BudgetAmount = 30


class ResearchRun(StrictModel):
    """One bounded, public-safe research run for an objective (LKRES §3, §4, §9).

    A run records what was asked, of which provider, within which budget, what it spent and what
    coverage it started and ended with. LKRES §9 makes "unknown is not zero" a rule, and T30 is the
    evidence for it: usage that nothing measured is `unknown=True` with no cost, so a zero token
    count or a zero cost can never be mistaken for a free run.

    Attributes:
        id: `run:<uuid7>` identifier (D-04).
        objective_id: Objective the run researched (LKRES §3 "objective/version").
        objective_version: Version of that objective the coverage was computed against.
        queries: Public-safe query strings, in the order they were issued. Empty is legitimate for a
            run that researched nothing (LKRES §3, §4 step 3).
        public_scope: The public-safe topic scope the queries are confined to. LKRES §4 step 3
            forbids candidate names, CV excerpts, employer-private material, private notes and
            submitted answers in a query, so the scope is recorded beside them.
        provider: Search or extraction provider the run used, for provenance (LKRES §5).
        budget: Limits this run was given (LKRES §9).
        usage: Measured provider usage, or the unknown record when nothing was measured (LKRES §9;
            T30). The default is `unknown_usage()`, never an all-zero record.
        error_states: Recoverable states the run ended in, each once (LKRES §9).
        coverage_before: Coverage of the objective before the run, when it was computed (LKRES §3
            "coverage before/after").
        coverage_after: Coverage of the objective after the run, when it was computed.
    """

    id: RunId
    objective_id: ObjectiveId
    objective_version: RecordVersion
    queries: tuple[ResearchQuery, ...] = ()
    public_scope: PublicResearchScope
    provider: ResearchProviderName
    budget: ResearchBudget = Field(default_factory=ResearchBudget)
    usage: Usage = Field(default_factory=unknown_usage)
    error_states: tuple[ResearchErrorState, ...] = ()
    coverage_before: CoverageReport | None = None
    coverage_after: CoverageReport | None = None

    @model_validator(mode="after")
    def _usage_is_measured_or_unknown(self) -> Self:
        """Require usage to be either fully measured or explicitly unknown with no cost.

        Returns:
            The validated run unchanged.

        Raises:
            ValueError: If `unknown=True` carries a cost, or if `unknown=False` leaves a figure
                unreported. Both would let a caller record an unmeasured run as a measured one; T30
                and LKRES §9 require unknown never to be recorded as zero, and B1's `Usage` defines
                `unknown` as "at least one figure was not reported".
        """
        measured = (self.usage.input_tokens, self.usage.output_tokens, self.usage.cost)
        if self.usage.unknown:
            if self.usage.cost is not None:
                raise ValueError(
                    "a research run whose usage is unknown must not report a cost; T30 and LKRES "
                    "§9 require unknown usage to be recorded as unknown, never as a zero or "
                    "invented amount."
                )
            return self
        if any(figure is None for figure in measured):
            raise ValueError(
                "a research run recorded as measured must report every usage figure; B1's `Usage` "
                "sets `unknown=True` when a provider reported nothing, so a measured record with a "
                "missing figure contradicts itself (Engine Spec §4.4; T30)."
            )
        return self

    @model_validator(mode="after")
    def _run_stays_inside_its_budget(self) -> Self:
        """Refuse a run that issues more queries than the budget it was given.

        Returns:
            The validated run unchanged.

        Raises:
            ValueError: If the run lists more queries than `budget.max_queries`, or repeats a
                recoverable state. LKRES §9 bounds every run (three public queries by default), and
                a record that already spent more than its own budget would make the bound
                unprovable.
        """
        if len(self.queries) > self.budget.max_queries:
            raise ValueError(
                f"research run lists {len(self.queries)} queries but its budget allows "
                f"{self.budget.max_queries}; LKRES §9 bounds the queries one run may issue, so a "
                "run must record a budget it stayed inside or report `budget_exhausted` instead."
            )
        if len(set(self.error_states)) != len(self.error_states):
            raise ValueError(
                "a research run records each recoverable state once; LKRES §9 lists the states "
                "a run ends in, and a repeated state would report one failure twice."
            )
        return self


class NotebookNote(StrictModel):
    """One private note a learner wrote in the notebook (LKRES §3, §8).

    LKRES §3 makes a note "never automatically competency evidence" and §8 repeats that notes are
    "optional private conveniences, not assessment evidence". That is enforced structurally: the
    record has no method, assistance or claim-direction field, its `note:<uuid7>` identifier cannot
    satisfy B3's `Evidence`, and `Evidence` rejects the record's fields as unknown. A note therefore
    cannot be read as, converted to or validated as an evidence record by accident.

    Attributes:
        id: `note:<uuid7>` identifier (D-04).
        text: The learner's own text, stored exactly as written and never used for extraction into a
            claim or an evidence record (LKRES §3, §8).
        source_id: Optional source the note is attached to (LKRES §3 "optional ... source
            reference"), from the same `source:<uuid7>` space as every other source reference.
        objective_id: Optional objective the note was written against, standing in for the optional
            *lesson* reference LKRES §3 names: D-04 defines no `lesson:` prefix, so no valid lesson
            identifier exists (finding F-03) and the note records the objective a lesson teaches
            instead of an invented identifier.
    """

    id: NoteId
    text: NoteText
    source_id: SourceId | None = None
    objective_id: ObjectiveId | None = None


class LearningNotebook(StrictModel):
    """The notebook a learner works in, keyed by its journey and the plan version it selects.

    LKRES §3 defines the notebook as holding a selected plan version, source selections, active pack
    references and notes, "one per journey". D-04 defines no `notebook:` prefix (finding F-03), so
    the record is identified by its journey and the plan version it is pinned to instead of an
    invented identifier: a plan revision is what moves a notebook on, and the store keys it by
    those fields.

    Attributes:
        journey_id: `journey:<uuid7>` journey the notebook belongs to; the authorisation scope still
            comes from the authenticated invocation, never from this payload (plan §5).
        plan_id: `plan:<uuid7>` plan the notebook is working against.
        plan_version: Exact approved plan version selected, so a regenerated draft cannot change
            what the notebook shows (PRD US-09; Engine Spec §5.2 step 9).
        selected_snapshot_ids: Snapshots the learner selected, each once (LKRES §3 "selected plan
            version, source selections"; §5 `select_notebook_sources`).
        excluded_snapshot_ids: Snapshots the learner excluded, each once, disjoint from the selected
            ones (LKRES §3 "user exclusions"; §6 "Explicitly deselected sources stay excluded").
        active_packs: Frozen pack versions the notebook currently reads, one per pack (LKRES §3
            "active pack references"; §3 "Lesson references a frozen pack version").
        note_ids: Private notes referenced by identifier, each once. Notes stay separate records so
            a plan revision does not copy them and LKRES §8's "preserve a saved draft" holds.
    """

    journey_id: JourneyId
    plan_id: PlanId
    plan_version: RecordVersion
    selected_snapshot_ids: tuple[SourceId, ...] = ()
    excluded_snapshot_ids: tuple[SourceId, ...] = ()
    active_packs: tuple[SourcePackRef, ...] = ()
    note_ids: tuple[NoteId, ...] = ()

    @model_validator(mode="after")
    def _selections_are_distinct_and_do_not_overlap(self) -> Self:
        """Refuse duplicate or contradictory notebook entries.

        Returns:
            The validated notebook unchanged.

        Raises:
            ValueError: If a snapshot, pack or note is listed twice, or if one snapshot is both
                selected and excluded. LKRES §6 requires an explicitly deselected source to stay
                excluded, and two versions of the same pack would make the active selection
                ambiguous.
        """
        if len(set(self.selected_snapshot_ids)) != len(self.selected_snapshot_ids):
            raise ValueError(
                "a notebook selects each source snapshot once; a repeated ID would show one source "
                "twice in the learner's selection (LKRES §3)."
            )
        if len(set(self.excluded_snapshot_ids)) != len(self.excluded_snapshot_ids):
            raise ValueError(
                "a notebook records each exclusion once; LKRES §3 lists user exclusions as a set."
            )
        both = set(self.selected_snapshot_ids) & set(self.excluded_snapshot_ids)
        if both:
            raise ValueError(
                "a notebook cannot select and exclude the same source snapshot; LKRES §6 "
                "requires an explicitly deselected source to stay excluded, so the two lists "
                "must not overlap."
            )
        pack_ids = [entry.pack_id for entry in self.active_packs]
        if len(set(pack_ids)) != len(pack_ids):
            raise ValueError(
                "a notebook activates each pack once; LKRES §3 makes a lesson reference a frozen "
                "pack version, and two versions of one pack make the active selection ambiguous."
            )
        if len(set(self.note_ids)) != len(self.note_ids):
            raise ValueError(
                "a notebook references each private note once; LKRES §3 lists the notebook's "
                "notes, and a repeated note ID would count one note twice."
            )
        return self
