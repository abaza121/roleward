"""The scripted learning comparison: one closed receipt over the frozen registry's five cases.

INF-E03, INF-E04 and INF-E05 each published a harness and its own report rows, and INF-C04 gave the
learning registry a scripted `benchmark-inference --scenario learning` path. What a reviewer still
could not read in one place is the receipt this module composes: the distinct acquisition, pack,
lesson, draft, scheduling and validation observations of the same five frozen cases side by side,
the supported-citation and explicit-limit counts, the scripted-versus-unmeasured split, and the one
next experiment worth running or the measured reason to hold. `compose_learning_comparison` projects
already validated `LearningReplay` labels into that comparison and
`learning_comparison_document` renders it as one closed document.

**Six kinds, eight observations, no invented case.** The projection is declared once in
:data:`STAGE_OBSERVATIONS`: the research case substantiates one acquisition observation, each of the
two pack cases one pack observation, the lesson case one lesson and one validation observation, and
the curriculum case one draft, one scheduling and one validation observation. Every case of the
registry therefore appears at least once and every observation kind at least once; a label whose
stage this receipt knows no observation for, a repeated `(kind, case_id, case_version)` and a label
set that leaves a kind unsubstantiated are setup `ValueError`s rather than an emptier receipt. A
label set that silently omits a whole case of one stage cannot be detected here without reading the
registry, so the join with the run's rows in `benchmark_inference.learning_evidence_document` is
what refuses it.

**Facts are closed scalars, never quoted material.** A registry list fact is projected to its length
and an identifier list to that count, so the projection emits integers and booleans only: no claim
text, no `uncovered_objectives[].reason` prose, no prompt, no excerpt, no snapshot or span
identifier, no URL and no learner datum. The identifiers the registry holds are reported through
the counts this comparison publishes — `supported_citations` for the lesson's validated citation
alternatives and `explicit_limits` for the closed limit labels — so there is no second free-text
field where prose could reach the document.

**Limits are counted labels, not prose.** `explicit_limits` accepts only :data:`EXPLICIT_LIMITS`
(`limited_pack`, `source_limited`, `declared_uncovered_objective`) and each label must be
substantiated by an observation of the same comparison: a pack reporting the `limited` outcome, a
pack reporting a facet no permitted passage covers, or a draft reporting an uncovered objective. A
label the labels do not show is refused instead of published as if the run had found it.

**Scripted and unmeasured stay separate.** The comparison always carries the two reproduction
commands as `scripted_evidence`, and its `unmeasured` statements say that no live latency, token or
spend figure exists for any learning stage. Nothing in the document is a provider measurement, so no
figure here can be read as a speed, token or cost result, and the module makes no latency, mastery,
readiness or hiring claim at all.

**One recommendation, held for a reason.** :data:`NEXT_EXPERIMENT` names the one experiment worth
running next, and :data:`HOLD_REASON` records why this base may not run it: the live measurement
needs an operator's explicit approval and a paired live comparison, which is the C07/CP-INFER-3
decision rather than this receipt's. A caller that later holds that approval constructs its own
comparison; this module never invents a measurement to fill the gap.

**No harness re-implementation.** The composition reads the labels it is handed and nothing else: it
re-reads no fixture, calls no gateway, reads no clock, opens no socket, imports no adapter and
restates none of E03's, E04's or E05's outcome logic. Its own imports are the standard library and
the report module's `JsonObject` alias, and `LearningReplay` is a type-checking reference only, so
the composition never pulls an HTTP transport into its import graph. The closed stage and outcome
vocabularies below mirror `roleward.dev.benchmark_inference`; the invariant suite proves the two
agree, so a drift fails a test instead of reaching a receipt.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import TYPE_CHECKING, Final, Literal, cast

from roleward.dev.inference_report import JsonObject

if TYPE_CHECKING:
    # `benchmark_inference` imports this module's document function, so the label model is a
    # type-checking reference only. That keeps `httpx` and the live adapter off this import graph.
    from roleward.dev.benchmark_inference import LearningReplay


class ObservationKind(StrEnum):
    """The six observation kinds one learning comparison reports (plan §4).

    Attributes:
        ACQUISITION: Catalog or research queries and what they spent.
        PACK: One ready, reused or limited pack decision and its facets.
        LESSON: One delivered lesson and the citations it validated.
        DRAFT: The approved objectives a curriculum draft covers and the ones it does not.
        SCHEDULING: Weekly capacity, total capacity and the objectives a draft placed.
        VALIDATION: The sections, appendices, rubric and citation checks one stage passed.
    """

    ACQUISITION = "acquisition"
    PACK = "pack"
    LESSON = "lesson"
    DRAFT = "draft"
    SCHEDULING = "scheduling"
    VALIDATION = "validation"


#: The registry stages this receipt knows, mirroring the runner's closed stage vocabulary.
REGISTRY_STAGES: Final[frozenset[str]] = frozenset(
    {"catalog_research", "curriculum", "lesson", "source_pack"}
)

#: The closed stage outcomes, mirroring the runner's outcome vocabulary.
REGISTRY_OUTCOMES: Final[frozenset[str]] = frozenset(
    {"blocked", "complete", "limited", "ready", "reused"}
)

#: The observation kinds each substantiating stage projects into: the whole projection plan.
STAGE_OBSERVATIONS: Final[Mapping[str, tuple[ObservationKind, ...]]] = MappingProxyType(
    {
        "catalog_research": (ObservationKind.ACQUISITION,),
        "source_pack": (ObservationKind.PACK,),
        "lesson": (ObservationKind.LESSON, ObservationKind.VALIDATION),
        "curriculum": (
            ObservationKind.DRAFT,
            ObservationKind.SCHEDULING,
            ObservationKind.VALIDATION,
        ),
    }
)

#: The closed, sorted fact names one `(stage, kind)` observation carries. A registry list fact is
#: projected to a count, so no fact can hold prose, a URL or an identifier the registry stored.
PROJECTED_FACT_KEYS: Final[Mapping[tuple[str, ObservationKind], tuple[str, ...]]] = (
    MappingProxyType(
        {
            ("catalog_research", ObservationKind.ACQUISITION): (
                "conflicting_facet_count",
                "covered_facet_count",
                "missing_facet_count",
                "objective_version",
                "queries_spent",
                "selected_snapshot_count",
            ),
            ("source_pack", ObservationKind.PACK): (
                "conflicting_facet_count",
                "covered_facet_count",
                "limited_acceptance_required",
                "missing_facet_count",
                "objective_version",
                "pack_version",
                "queries_spent",
                "selected_snapshot_count",
                "unresolved_facet_count",
                "version_conflict_count",
            ),
            ("lesson", ObservationKind.LESSON): (
                "citation_alternative_count",
                "citation_claim_count",
                "lesson_version",
                "limited_acceptance_required",
                "objective_version",
                "pack_version",
            ),
            ("lesson", ObservationKind.VALIDATION): (
                "citation_alternative_count",
                "citation_claim_count",
                "limited_acceptance_required",
                "rubric_pinned",
                "validated_citation_alternative_count",
            ),
            ("curriculum", ObservationKind.DRAFT): (
                "approved_objective_count",
                "covered_objective_count",
                "plan_version",
                "prerequisite_closure_entry_count",
                "prerequisite_edge_count",
                "uncovered_objective_count",
            ),
            ("curriculum", ObservationKind.SCHEDULING): (
                "dependency_ordered_objective_count",
                "placed_objective_count",
                "total_capacity_minutes",
                "weekly_capacity_minutes_match_total",
                "weekly_capacity_week_count",
            ),
            ("curriculum", ObservationKind.VALIDATION): (
                "appendix_count",
                "declared_limitation_count",
                "section_count",
                "uncovered_objective_count",
            ),
        }
    )
)

#: The closed limit labels a caller may report, each one an observation can substantiate.
EXPLICIT_LIMITS: Final[frozenset[str]] = frozenset(
    {"declared_uncovered_objective", "limited_pack", "source_limited"}
)

#: The two reproduction commands the receipt publishes, so the figures can be regenerated offline.
SCRIPTED_EVIDENCE: Final[tuple[str, ...]] = (
    "benchmark-inference --scenario learning --mode scripted",
    "pytest tests/invariants/test_infer_learning_benchmark.py",
)

#: What this scripted receipt did not measure. Closed statements, never a figure of their own.
UNMEASURED_STATEMENTS: Final[tuple[str, ...]] = (
    "no live latency figure exists for any learning stage",
    "no live spend figure exists for any learning stage",
    "no live token figure exists for any learning stage",
)

#: The one experiment worth running next, as the closed label a later card records a decision for.
NEXT_EXPERIMENT: Final[str] = "live_paired_learning_measurement"

#: Why this base may not run that experiment: only an operator approval can authorise a live call.
HOLD_REASON: Final[str] = "no_live_approval"

#: The closed hold reasons a comparison may state instead of a recommendation to measure now.
HOLD_REASONS: Final[frozenset[str]] = frozenset({HOLD_REASON})

#: A lowercase case identifier, matching the registry's own spelling.
CASE_ID_PATTERN: Final[str] = r"^[a-z][a-z0-9-]{2,63}$"

#: A short lowercase label, the only string shape a projected fact may ever hold.
LABEL_PATTERN: Final[str] = r"^[a-z][a-z0-9_]{2,40}$"

#: Longest closed statement a comparison may publish as evidence or as an unmeasured note.
STATEMENT_MAX_LENGTH: Final[int] = 200

#: Fragments no closed statement may carry, because they would make it a source or a credential.
FORBIDDEN_STATEMENT_FRAGMENTS: Final[tuple[str, ...]] = ("://", "www.", "bearer")

#: Compiled form of :data:`CASE_ID_PATTERN`.
_CASE_ID: Final[re.Pattern[str]] = re.compile(CASE_ID_PATTERN)

#: Compiled form of :data:`LABEL_PATTERN`.
_LABEL: Final[re.Pattern[str]] = re.compile(LABEL_PATTERN)

#: The one scalar type a projected fact may hold: a count, a flag or a short closed label.
type LearningFact = int | bool | str


@dataclass(frozen=True, slots=True)
class LearningObservation:
    """One closed observation of one frozen case at one stage.

    Attributes:
        kind: Which of the six observation kinds this record is.
        case_id: Registry case the observation belongs to, for example `learning-lesson-001`.
        case_version: Version of the case's frozen input and expectations.
        stage: Registry stage that substantiates the observation.
        outcome: Registry outcome of that stage for this case, for example `ready` or `limited`.
        facts: Closed scalar facts, sorted by name. Counts and flags only: a registry list fact is
            projected to its length, so no fact can hold a claim, a reason, an excerpt or an
            identifier the registry stored.
        limitation_count: How many limitations the stage reported, which keeps them visible as a
            count even though their prose is never copied.
        scripted: Always True: this observation replays a reviewed fixture.
        live_disposition: Always `unmeasured`; nothing here measured a provider.
    """

    kind: ObservationKind
    case_id: str
    case_version: int
    stage: str
    outcome: str
    facts: Mapping[str, LearningFact]
    limitation_count: int
    scripted: bool = True
    live_disposition: Literal["unmeasured"] = "unmeasured"

    def __post_init__(self) -> None:
        """Prove the observation is closed, scripted and consistent with its stage.

        Raises:
            ValueError: If the kind is not an `ObservationKind`, the case label or version is
                unusable, the stage is outside this receipt's projection, the kind is not one that
                stage substantiates, the outcome is outside the registry's vocabulary, the
                limitation count is not a non-negative integer, the facts are not exactly the
                closed key set for this stage and kind, a fact value is not a closed scalar, or the
                record claims to be a live measurement.
        """
        if type(self.kind) is not ObservationKind:
            raise ValueError("an observation names one ObservationKind")
        if _CASE_ID.fullmatch(self.case_id) is None:
            raise ValueError("an observation names a lowercase registry case identifier")
        if type(self.case_version) is not int or self.case_version < 1:
            raise ValueError("an observation pins a positive case version")
        if self.stage not in STAGE_OBSERVATIONS:
            raise ValueError(f"stage {self.stage!r} has no observation in this receipt")
        if self.kind not in STAGE_OBSERVATIONS[self.stage]:
            raise ValueError(f"a {self.stage} case substantiates no {self.kind.value} observation")
        if self.outcome not in REGISTRY_OUTCOMES:
            raise ValueError(f"outcome {self.outcome!r} is outside the registry vocabulary")
        if type(self.limitation_count) is not int or self.limitation_count < 0:
            raise ValueError("limitation_count is a non-negative integer")
        expected = PROJECTED_FACT_KEYS[(self.stage, self.kind)]
        if set(self.facts) != set(expected):
            raise ValueError(
                f"a {self.stage} {self.kind.value} observation carries exactly "
                f"{', '.join(expected)}"
            )
        for name, value in self.facts.items():
            if not _is_closed_fact_value(value):
                raise ValueError(f"fact {name} is not a closed scalar")
        # Stored sorted so two compositions of the same labels serialise identically.
        object.__setattr__(self, "facts", MappingProxyType(dict(sorted(self.facts.items()))))
        if self.scripted is not True:
            raise ValueError("a rehearsed learning observation is always scripted")
        if self.live_disposition != "unmeasured":
            raise ValueError("a scripted observation reports no live measurement")


@dataclass(frozen=True, slots=True)
class LearningComparison:
    """One closed comparison of the learning registry's cases, ready to publish.

    Attributes:
        case_ids: The registry cases the comparison covers, sorted and never repeated.
        observations: The observations, sorted by kind, case and version.
        supported_citations: How many citation alternatives the caller counted as validated. It is a
            count of the lesson expectation's alternatives, never the quoted alternatives.
        explicit_limits: Closed limit labels, sorted and never repeated.
        scripted_evidence: The two commands that reproduce this receipt offline.
        unmeasured: Closed statements saying what was not measured.
        recommended_next_experiment: One closed label naming the experiment worth running next.
        hold_reason: The closed reason no live experiment ran, or `None` when one did.
    """

    case_ids: tuple[str, ...]
    observations: tuple[LearningObservation, ...]
    supported_citations: int
    explicit_limits: tuple[str, ...]
    scripted_evidence: tuple[str, ...]
    unmeasured: tuple[str, ...]
    recommended_next_experiment: str
    hold_reason: str | None

    def __post_init__(self) -> None:
        """Prove the comparison is complete, ordered, closed and honestly labelled.

        Raises:
            ValueError: If no case or observation is present, the case list is not the sorted set of
                the observations' cases, a case has no observation, a kind is missing, an
                observation repeats `(kind, case_id, case_version)`, the observations are out of
                order, the citation count is not a non-negative integer, a limit label is outside
                :data:`EXPLICIT_LIMITS` or unsorted, an evidence or unmeasured statement is not a
                closed statement or is unsorted, the recommended experiment is not the published
                label, or the hold reason is not a closed reason.
        """
        if not self.case_ids:
            raise ValueError("a comparison covers at least one registry case")
        if tuple(sorted(set(self.case_ids))) != self.case_ids:
            raise ValueError("a comparison lists its cases sorted and without repetition")
        if not self.observations:
            raise ValueError("a comparison reports at least one observation")
        observed = tuple(sorted({observation.case_id for observation in self.observations}))
        if observed != self.case_ids:
            raise ValueError("every registry case of a comparison appears as an observation")
        keys = [
            (observation.kind.value, observation.case_id, observation.case_version)
            for observation in self.observations
        ]
        if len(set(keys)) != len(keys):
            raise ValueError("a comparison names each (kind, case, version) once")
        if keys != sorted(keys):
            raise ValueError("observations are sorted by kind, case and version")
        if {observation.kind for observation in self.observations} != set(ObservationKind):
            raise ValueError("a comparison reports every observation kind")
        if type(self.supported_citations) is not int or self.supported_citations < 0:
            raise ValueError("supported_citations is a non-negative integer count")
        if tuple(sorted(set(self.explicit_limits))) != self.explicit_limits:
            raise ValueError("explicit limits are sorted closed labels without repetition")
        unknown = sorted(set(self.explicit_limits) - EXPLICIT_LIMITS)
        if unknown:
            raise ValueError(
                f"explicit limits are closed labels and {', '.join(unknown)} is not one of "
                f"{', '.join(sorted(EXPLICIT_LIMITS))}"
            )
        for name, statements in (
            ("scripted_evidence", self.scripted_evidence),
            ("unmeasured", self.unmeasured),
        ):
            if not statements:
                raise ValueError(f"{name} states at least one closed line")
            if tuple(sorted(set(statements))) != statements:
                raise ValueError(f"{name} is sorted and free of repetition")
            if any(not _is_closed_statement(line) for line in statements):
                raise ValueError(f"every {name} line is a short closed statement")
        if self.recommended_next_experiment != NEXT_EXPERIMENT:
            raise ValueError(
                f"the recommended experiment is {NEXT_EXPERIMENT!r}, the one closed label"
            )
        if self.hold_reason is not None and self.hold_reason not in HOLD_REASONS:
            raise ValueError(
                f"hold_reason is a closed reason, one of {', '.join(sorted(HOLD_REASONS))}"
            )


def compose_learning_comparison(
    replays: Sequence[LearningReplay],
    *,
    supported_citations: int,
    explicit_limits: Sequence[str] = (),
) -> LearningComparison:
    """Project validated learning labels into the receipt's closed comparison.

    Args:
        replays: Already validated `LearningReplay` labels, one per frozen registry case. The
            composition reads their stage, outcome, facts and limitations; it re-reads no fixture,
            calls no gateway and restates none of the harnesses' outcome logic.
        supported_citations: Citation alternatives the caller counted as validated, taken from the
            lesson expectation's alternatives. A count, never the quoted alternatives.
        explicit_limits: Closed limit labels the caller reports; each must be substantiated by an
            observation of this comparison.

    Returns:
        The comparison with one observation per `(stage, kind)` projection, its counts and the
        published scripted/unmeasured split, recommendation and hold reason.

    Raises:
        ValueError: If no label is given, a label's stage has no observation in this receipt, the
            same `(kind, case, version)` appears twice, a label set leaves an observation kind
            unsubstantiated, an explicit limit is not a substantiated closed label, or a count is
            not a non-negative integer.
    """
    if not replays:
        raise ValueError("a learning comparison needs at least one labelled case")
    observations: list[LearningObservation] = []
    named: set[tuple[str, str, int]] = set()
    for replay in replays:
        kinds = STAGE_OBSERVATIONS.get(replay.stage)
        if kinds is None:
            raise ValueError(f"stage {replay.stage!r} has no observation in this receipt")
        for kind in kinds:
            key = (kind.value, replay.case_id, replay.version)
            if key in named:
                raise ValueError(f"the comparison repeats {kind.value} of {replay.case_id}")
            named.add(key)
            observations.append(_observation(replay, kind))
    missing = sorted({kind.value for kind in ObservationKind} - {key[0] for key in named})
    if missing:
        raise ValueError(f"the labels substantiate no observation for {', '.join(missing)}")
    limits = tuple(sorted(set(explicit_limits)))
    _require_substantiated_limits(observations, limits)
    # The receipt is grouped by kind, then by case and version, so two compositions of the same
    # labels serialise identically whatever order the caller handed them over in.
    ordered = tuple(
        sorted(observations, key=lambda item: (item.kind.value, item.case_id, item.case_version))
    )
    return LearningComparison(
        case_ids=tuple(sorted({observation.case_id for observation in ordered})),
        observations=ordered,
        supported_citations=supported_citations,
        explicit_limits=limits,
        scripted_evidence=SCRIPTED_EVIDENCE,
        unmeasured=UNMEASURED_STATEMENTS,
        recommended_next_experiment=NEXT_EXPERIMENT,
        hold_reason=HOLD_REASON,
    )


def learning_comparison_document(comparison: LearningComparison) -> JsonObject:
    """Render one comparison as the closed, canonical receipt document.

    Args:
        comparison: Composed comparison to render.

    Returns:
        A mapping whose keys are sorted and whose values are identifiers, counts, closed labels,
        closed statements or observation documents. There is no slot for a prompt, a claim, an
        excerpt, a URL, a credential, a source identifier or a learner datum, and the top level
        states `scripted` and `live_disposition` so no reader can mistake the receipt for a live
        measurement.
    """
    return {
        "case_count": len(comparison.case_ids),
        "case_ids": list(comparison.case_ids),
        "explicit_limits": list(comparison.explicit_limits),
        "hold_reason": comparison.hold_reason,
        "live_disposition": "unmeasured",
        "observation_count": len(comparison.observations),
        "observations": [
            _observation_document(observation) for observation in comparison.observations
        ],
        "recommended_next_experiment": comparison.recommended_next_experiment,
        "scripted": True,
        "scripted_evidence": list(comparison.scripted_evidence),
        "supported_citations": comparison.supported_citations,
        "unmeasured": list(comparison.unmeasured),
    }


def _observation_document(observation: LearningObservation) -> JsonObject:
    """Render one observation as its closed document object.

    Args:
        observation: Observation to render.

    Returns:
        A mapping with the observation's labels, its bounded limitation count and its closed facts,
        sorted by key so two runs serialise identically.
    """
    return {
        "case_id": observation.case_id,
        "case_version": observation.case_version,
        "facts": dict(observation.facts),
        "kind": observation.kind.value,
        "limitation_count": observation.limitation_count,
        "live_disposition": observation.live_disposition,
        "outcome": observation.outcome,
        "scripted": observation.scripted,
        "stage": observation.stage,
    }


def _observation(replay: LearningReplay, kind: ObservationKind) -> LearningObservation:
    """Build one observation of one label at one of its substantiated kinds.

    Args:
        replay: Validated label to project.
        kind: Observation kind the label's stage substantiates.

    Returns:
        The observation, carrying only its stage's closed scalar facts and its limitation count.
    """
    return LearningObservation(
        kind=kind,
        case_id=replay.case_id,
        case_version=replay.version,
        stage=replay.stage,
        outcome=replay.outcome,
        facts=_projected_facts(replay, kind),
        limitation_count=len(replay.limitations),
    )


def _projected_facts(replay: LearningReplay, kind: ObservationKind) -> dict[str, LearningFact]:
    """Project one label's registry facts into the closed scalars its kind reports.

    Args:
        replay: Validated label whose `facts` mapping is read, never quoted.
        kind: Observation kind that decides which facts the projection publishes.

    Returns:
        The closed fact mapping for this stage and kind. Every list fact becomes its length and
        every identifier list becomes the count of identifiers it held, so the projection carries
        no claim, reason, excerpt, URL or identifier.

    Raises:
        ValueError: If the label omits a fact this projection reads or types it differently, which
            is a benchmark-setup defect rather than an outcome.
    """
    if kind is ObservationKind.ACQUISITION:
        return _acquisition_facts(replay)
    if kind is ObservationKind.PACK:
        return _pack_facts(replay)
    if replay.stage == "lesson":
        return _lesson_facts(replay, kind)
    return _curriculum_facts(replay, kind)


def _acquisition_facts(replay: LearningReplay) -> dict[str, LearningFact]:
    """Project the catalog-research label's facet and snapshot counts.

    Args:
        replay: Catalog-research label.

    Returns:
        The spend, facet counts, pinned objective version and selected snapshot count.
    """
    facts = replay.facts
    return {
        "conflicting_facet_count": _list_length(facts, "conflicting_facets"),
        "covered_facet_count": _list_length(facts, "covered_facets"),
        "missing_facet_count": _list_length(facts, "missing_facets"),
        "objective_version": _integer(facts, "objective_version"),
        "queries_spent": _integer(facts, "queries_spent"),
        "selected_snapshot_count": _list_length(facts, "selected_snapshot_ids"),
    }


def _pack_facts(replay: LearningReplay) -> dict[str, LearningFact]:
    """Project one source-pack label's facet, conflict and acceptance facts.

    Args:
        replay: Source-pack label, ready, reused or limited.

    Returns:
        The spend, facet and conflict counts, both pinned versions, the selected snapshot count and
        whether a limited pack needs explicit acceptance.
    """
    facts = replay.facts
    return {
        "conflicting_facet_count": _list_length(facts, "conflicting_facets"),
        "covered_facet_count": _list_length(facts, "covered_facets"),
        "limited_acceptance_required": _flag(facts, "limited_acceptance_required"),
        "missing_facet_count": _list_length(facts, "missing_facets"),
        "objective_version": _integer(facts, "objective_version"),
        "pack_version": _integer(facts, "pack_version"),
        "queries_spent": _integer(facts, "queries_spent"),
        "selected_snapshot_count": _list_length(facts, "selected_snapshot_ids"),
        "unresolved_facet_count": _list_length(facts, "unresolved_facets"),
        "version_conflict_count": _list_length(facts, "version_conflicts"),
    }


def _lesson_facts(replay: LearningReplay, kind: ObservationKind) -> dict[str, LearningFact]:
    """Project one lesson label into its delivery or its validation observation.

    Args:
        replay: Lesson label.
        kind: `LESSON` for the delivered lesson or `VALIDATION` for its citation and rubric checks.

    Returns:
        The delivery facts for `LESSON`, or the citation, rubric and acceptance checks for
        `VALIDATION`. Both report the claim and alternative counts, which stand for the citations
        without quoting them.
    """
    facts = replay.facts
    claims, alternatives, validated = _citation_counts(facts)
    if kind is ObservationKind.LESSON:
        return {
            "citation_alternative_count": alternatives,
            "citation_claim_count": claims,
            "lesson_version": _integer(facts, "lesson_version"),
            "limited_acceptance_required": _flag(facts, "limited_acceptance_required"),
            "objective_version": _integer(facts, "objective_version"),
            "pack_version": _integer(facts, "pack_version"),
        }
    return {
        "citation_alternative_count": alternatives,
        "citation_claim_count": claims,
        "limited_acceptance_required": _flag(facts, "limited_acceptance_required"),
        "rubric_pinned": _is_pinned_text(facts, "rubric_id")
        and _is_pinned_text(facts, "rubric_version"),
        "validated_citation_alternative_count": validated,
    }


def _curriculum_facts(replay: LearningReplay, kind: ObservationKind) -> dict[str, LearningFact]:
    """Project one curriculum label into its draft, scheduling or validation observation.

    Args:
        replay: Curriculum label.
        kind: `DRAFT` for coverage, `SCHEDULING` for capacity and placement, or `VALIDATION` for the
            section, appendix and declared-uncovered checks.

    Returns:
        The projection's closed facts for the requested kind.
    """
    if kind is ObservationKind.DRAFT:
        return _draft_facts(replay)
    if kind is ObservationKind.SCHEDULING:
        return _scheduling_facts(replay)
    facts = replay.facts
    return {
        "appendix_count": _list_length(facts, "appendix_names"),
        "declared_limitation_count": len(replay.limitations),
        "section_count": _list_length(facts, "section_names"),
        "uncovered_objective_count": _list_length(facts, "uncovered_objectives"),
    }


def _draft_facts(replay: LearningReplay) -> dict[str, LearningFact]:
    """Project the curriculum label's objective coverage.

    Args:
        replay: Curriculum label.

    Returns:
        The plan version, the approved and covered objective counts, the prerequisite edge and
        closure counts, and the count of objectives the draft declares uncovered.
    """
    facts = replay.facts
    approved = _text_list(facts, "approved_objective_ids")
    uncovered = _uncovered_identifiers(facts)
    return {
        "approved_objective_count": len(approved),
        "covered_objective_count": sum(1 for identifier in approved if identifier not in uncovered),
        "plan_version": _integer(facts, "plan_version"),
        "prerequisite_closure_entry_count": _mapping_length(facts, "prerequisite_closure"),
        "prerequisite_edge_count": _list_length(facts, "prerequisite_edges"),
        "uncovered_objective_count": len(_list_of_mappings(facts, "uncovered_objectives")),
    }


def _scheduling_facts(replay: LearningReplay) -> dict[str, LearningFact]:
    """Project the curriculum label's weekly capacity and its placement.

    Args:
        replay: Curriculum label.

    Returns:
        The week count, the total capacity, whether the weekly figures add up to it, the number of
        objectives the draft placed and how many of those are dependency ordered.
    """
    facts = replay.facts
    weekly = _list_of_integers(facts, "weekly_capacity_minutes")
    total = _integer(facts, "total_capacity_minutes")
    closure = _list_of_text_lists(facts, "prerequisite_closure")
    return {
        "dependency_ordered_objective_count": sum(1 for entry in closure if entry),
        "placed_objective_count": len(closure),
        "total_capacity_minutes": total,
        "weekly_capacity_minutes_match_total": sum(weekly) == total,
        "weekly_capacity_week_count": len(weekly),
    }


def _require_substantiated_limits(
    observations: Sequence[LearningObservation], limits: Sequence[str]
) -> None:
    """Refuse a limit label the comparison's own observations do not show.

    Args:
        observations: Observations the comparison publishes.
        limits: Closed limit labels the caller reported.

    Raises:
        ValueError: If a label is outside :data:`EXPLICIT_LIMITS`, or a closed label has no
            observation substantiating it: no `limited` pack, no reported missing facet and no
            declared uncovered objective respectively.
    """
    unknown = sorted(set(limits) - EXPLICIT_LIMITS)
    if unknown:
        raise ValueError(
            f"explicit limits are closed labels and {', '.join(unknown)} is not one of "
            f"{', '.join(sorted(EXPLICIT_LIMITS))}"
        )
    packs = [item for item in observations if item.kind is ObservationKind.PACK]
    drafts = [item for item in observations if item.kind is ObservationKind.DRAFT]
    shown = {
        "limited_pack": any(item.outcome == "limited" for item in packs),
        "source_limited": any(_number(item, "missing_facet_count") > 0 for item in packs),
        "declared_uncovered_objective": any(
            _number(item, "uncovered_objective_count") > 0 for item in drafts
        ),
    }
    unsubstantiated = sorted(label for label in limits if not shown[label])
    if unsubstantiated:
        raise ValueError(
            f"the observations do not substantiate {', '.join(unsubstantiated)}, so the limit is "
            "not reported"
        )


def _number(observation: LearningObservation, fact: str) -> int:
    """Return one of an observation's integer facts.

    Args:
        observation: Observation to read.
        fact: Fact name, already known to be part of the kind's closed key set.

    Returns:
        The integer value.

    Raises:
        ValueError: If the fact's value is not an integer, which the observation's own validation
            already refuses, so this branch guards the read rather than a caller's input.
    """
    value = observation.facts[fact]
    if not isinstance(value, int):
        raise ValueError(f"fact {fact} is a count")
    return value


def _is_closed_fact_value(value: object) -> bool:
    """Report whether one projected fact value is a closed scalar.

    Args:
        value: Candidate fact value.

    Returns:
        True for a non-negative integer, a boolean, or a short lowercase label. Anything else — a
        float, `None`, a list, a mapping or free text — is refused, which is what keeps prose,
        excerpts and identifiers out of the receipt.
    """
    if isinstance(value, bool):
        return True
    if isinstance(value, int):
        return value >= 0
    if isinstance(value, str):
        return _LABEL.fullmatch(value) is not None
    return False


def _is_closed_statement(text: str) -> bool:
    """Report whether one evidence or unmeasured line is a short closed statement.

    Args:
        text: Candidate statement.

    Returns:
        True when the line is non-empty, printable, single-line, bounded, and free of a URL or a
        credential shape. Such a line cannot carry an excerpt, a source address or a secret.
    """
    if not text or len(text) > STATEMENT_MAX_LENGTH:
        return False
    if any(character in "\r\n\t" or not character.isprintable() for character in text):
        return False
    lowered = text.lower()
    return not any(fragment in lowered for fragment in FORBIDDEN_STATEMENT_FRAGMENTS)


def _list_length(facts: Mapping[str, object], key: str) -> int:
    """Return the length of one registry list fact.

    Args:
        facts: Label's facts mapping.
        key: Fact name expected to hold a list.

    Returns:
        The number of items the list held, which is how an identifier list is reported.

    Raises:
        ValueError: If the fact is missing or is not a list.
    """
    return len(_list(facts, key))


def _mapping_length(facts: Mapping[str, object], key: str) -> int:
    """Return the number of entries of one registry object fact.

    Args:
        facts: Label's facts mapping.
        key: Fact name expected to hold an object.

    Returns:
        The number of entries the object held.

    Raises:
        ValueError: If the fact is missing or is not an object.
    """
    return len(_mapping(facts, key))


def _list_of_mappings(facts: Mapping[str, object], key: str) -> list[Mapping[str, object]]:
    """Return one registry fact as a list of objects.

    Args:
        facts: Label's facts mapping.
        key: Fact name expected to hold a list of objects.

    Returns:
        The objects in stored order.

    Raises:
        ValueError: If the fact is missing, is not a list, or holds an item that is not an object.
    """
    items = _list(facts, key)
    if not all(isinstance(item, dict) for item in items):
        raise ValueError(f"fact {key} is a list of objects")
    return [cast("Mapping[str, object]", item) for item in items if isinstance(item, dict)]


def _list_of_integers(facts: Mapping[str, object], key: str) -> list[int]:
    """Return one registry fact as a list of integers.

    Args:
        facts: Label's facts mapping.
        key: Fact name expected to hold a list of integers.

    Returns:
        The integers in stored order.

    Raises:
        ValueError: If the fact is missing, is not a list, or holds an item that is not an integer.
    """
    items = _list(facts, key)
    if not all(isinstance(item, int) and not isinstance(item, bool) for item in items):
        raise ValueError(f"fact {key} is a list of integers")
    return [item for item in items if isinstance(item, int)]


def _list_of_text_lists(facts: Mapping[str, object], key: str) -> list[list[str]]:
    """Return one registry object fact as its lists of identifiers.

    Args:
        facts: Label's facts mapping.
        key: Fact name expected to hold an object whose values are lists of identifiers.

    Returns:
        One list of identifiers per entry, in stored order.

    Raises:
        ValueError: If a value is not a list of strings.
    """
    values = list(_mapping(facts, key).values())
    if not all(_is_text_list(value) for value in values):
        raise ValueError(f"fact {key} maps identifiers to lists of identifiers")
    return [_text_list_value(value) for value in values]


def _text_list(facts: Mapping[str, object], key: str) -> list[str]:
    """Return one registry fact as a list of identifier strings.

    Args:
        facts: Label's facts mapping.
        key: Fact name expected to hold a list of strings.

    Returns:
        The identifiers in stored order.

    Raises:
        ValueError: If the fact is missing or is not a list of strings.
    """
    items = _list(facts, key)
    if not _is_text_list(items):
        raise ValueError(f"fact {key} is a list of identifiers")
    return _text_list_value(items)


def _uncovered_identifiers(facts: Mapping[str, object]) -> frozenset[str]:
    """Return the objective identifiers one curriculum label declares uncovered.

    Args:
        facts: Curriculum label's facts mapping.

    Returns:
        The declared uncovered objective identifiers. Only the identifier is read, so the reason
        prose the registry records beside it never reaches the receipt.

    Raises:
        ValueError: If an entry carries no objective identifier.
    """
    identifiers: set[str] = set()
    for entry in _list_of_mappings(facts, "uncovered_objectives"):
        identifier = entry.get("objective_id")
        if not isinstance(identifier, str) or not identifier:
            raise ValueError("an uncovered objective entry names its objective identifier")
        identifiers.add(identifier)
    return frozenset(identifiers)


def _citation_counts(facts: Mapping[str, object]) -> tuple[int, int, int]:
    """Count one lesson label's citation claims, alternatives and validated alternatives.

    Args:
        facts: Lesson label's facts mapping.

    Returns:
        The claim count, the alternative count and the count of alternatives whose span and snapshot
        identifiers are canonical and whose offsets form a non-empty range. No claim text, locator
        or offset is returned, so a citation is reported as a number rather than as a quotation.

    Raises:
        ValueError: If a claim or an alternative is missing or is not an object, or a claim carries
            no alternative at all.
    """
    claims = _list_of_mappings(facts, "citation_alternatives")
    if not claims:
        raise ValueError("a lesson label names at least one citation claim")
    alternatives = 0
    validated = 0
    for claim in claims:
        options = claim.get("alternatives")
        if not isinstance(options, list) or not options:
            raise ValueError("a cited claim names at least one alternative")
        entries = cast("list[object]", options)
        if not all(isinstance(option, dict) for option in entries):
            raise ValueError("a cited alternative is an object")
        for entry in entries:
            alternatives += 1
            if _is_valid_alternative(cast("Mapping[str, object]", entry)):
                validated += 1
    return len(claims), alternatives, validated


def _is_valid_alternative(alternative: Mapping[str, object]) -> bool:
    """Report whether one citation alternative is a canonical, non-empty span range.

    Args:
        alternative: One alternative mapping from a lesson label's facts.

    Returns:
        True when the span and snapshot identifiers are canonical `kind:value` identifiers and the
        offsets form a non-empty `0 <= start < end` range.
    """
    span_id = alternative.get("span_id")
    snapshot_id = alternative.get("snapshot_id")
    start = alternative.get("start")
    end = alternative.get("end")
    if not isinstance(span_id, str) or ":" not in span_id:
        return False
    if not isinstance(snapshot_id, str) or ":" not in snapshot_id:
        return False
    if not isinstance(start, int) or isinstance(start, bool):
        return False
    if not isinstance(end, int) or isinstance(end, bool):
        return False
    return 0 <= start < end


def _is_pinned_text(facts: Mapping[str, object], key: str) -> bool:
    """Report whether one registry fact holds non-empty identifier text.

    Args:
        facts: Label's facts mapping.
        key: Fact name expected to hold one identifier.

    Returns:
        True when the value is a non-empty string, which is what a pinned rubric reference is.
    """
    value = facts.get(key)
    return isinstance(value, str) and bool(value.strip())


def _integer(facts: Mapping[str, object], key: str) -> int:
    """Return one non-negative integer fact.

    Args:
        facts: Label's facts mapping.
        key: Fact name expected to hold an integer.

    Returns:
        The integer value.

    Raises:
        ValueError: If the fact is missing, is a boolean or is not a non-negative integer.
    """
    value = facts.get(key)
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise ValueError(f"fact {key} is a non-negative integer")
    return value


def _flag(facts: Mapping[str, object], key: str) -> bool:
    """Return one boolean fact.

    Args:
        facts: Label's facts mapping.
        key: Fact name expected to hold a boolean.

    Returns:
        The boolean value.

    Raises:
        ValueError: If the fact is missing or is not a boolean.
    """
    value = facts.get(key)
    if not isinstance(value, bool):
        raise ValueError(f"fact {key} is a boolean")
    return value


def _list(facts: Mapping[str, object], key: str) -> list[object]:
    """Return one registry list fact as a list of unknown items.

    Args:
        facts: Label's facts mapping.
        key: Fact name expected to hold a list.

    Returns:
        The stored items in order.

    Raises:
        ValueError: If the fact is missing or is not a list.
    """
    value = facts.get(key)
    if not isinstance(value, list):
        raise ValueError(f"fact {key} is a list")
    return list(cast("list[object]", value))


def _mapping(facts: Mapping[str, object], key: str) -> Mapping[str, object]:
    """Return one registry object fact.

    Args:
        facts: Label's facts mapping.
        key: Fact name expected to hold an object.

    Returns:
        The stored object.

    Raises:
        ValueError: If the fact is missing or is not an object.
    """
    value = facts.get(key)
    if not isinstance(value, dict):
        raise ValueError(f"fact {key} is an object")
    return cast("Mapping[str, object]", value)


def _is_text_list(value: object) -> bool:
    """Report whether one value is a list of strings.

    Args:
        value: Candidate value read from a label's facts mapping.

    Returns:
        True when the value is a list and every item is a string.
    """
    return isinstance(value, list) and all(
        isinstance(item, str) for item in cast("list[object]", value)
    )


def _text_list_value(value: object) -> list[str]:
    """Return one already validated list of strings as string items.

    Args:
        value: Value `_is_text_list` has already accepted.

    Returns:
        The strings in stored order.
    """
    return [item for item in cast("list[str]", value)]
