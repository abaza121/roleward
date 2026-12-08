"""Fixture benchmark comparing whole and partitioned curriculum-draft arms.

Plan section 4 ("Experiment and promotion protocol") makes the comparison unit for research and
generation explicit, and INF-E04 measured pack-to-lesson preparation. This module measures the last
generation stage before a learner sees anything: one curriculum draft over approved objectives. It
drives one injected proposer either as a whole draft — one proposal covering every approved
objective — or as a bounded multi-part draft, one proposal per declared objective group, merged
before anything is scheduled. It then hands the merged draft to the repository's own deterministic
scheduler and export projector, and reports one row, the draft and the peak group an executor held.

It is developer tooling, and only that: nothing reachable from a learner operation imports it, no
adapter, route, setting or CLI registration selects either partition, and the objectives, sources,
capacities and assumptions are whatever the case and the caller injected.

Why the arrangement is the unit of comparison
---------------------------------------------
A draft costs one proposal pass over a set of objectives, and a planner that answers four objectives
in one call may drop one, exceed the approved budget or cite a source the case never pinned just as
easily as a planner that answers two bounded groups. The arms therefore share the case, the approved
objectives, the activities, the scheduler and the projector; only the grouping differs, so any
difference between the two drafts is the harness's own doing. The comparison is structural and never
a latency claim: `peak_outstanding` is the largest group an executor was handed, and the default
executor `run_groups` calls each handed group once, in order, so a bounded arm is deterministic
grouping rather than Python concurrency.

The group list is the partition
-------------------------------
The caller declares the groups, and the harness holds the list to what the case approved. Every
approved objective must appear in exactly one declared group; a group may not name an objective
outside the approved set and may not repeat one across groups, and a declared group that the
executor does not answer is a *missing group* — reported as incomplete scope, never presented as a
complete curriculum. The synthetic `whole` group carries the approved set in the case's stored
order, so the whole arm declares the same partition rather than a second vocabulary.

Merge by stable identifier, never by declaration order
-----------------------------------------------------
Each answered proposal is reduced to a map from a stable `objective:` id to its `LearningObjective`
and pinned source ids, and activities are re-keyed by the canonical `activity:` id the corpus
already carries. The merged `ScheduleRequest` assigns call-scoped keys (`objective-1`…,
`activity-1`…) in sorted stable-id order and gives every activity the same priority, so the
scheduler's own key tie-break decides placement and two group declaration orders produce identical
inputs, identical plans and identical documents. No identifier is minted here: the caller passes the
plan id and every activity id comes from the corpus, which is why no `uuid` call appears in the
module.

Constraints are the case's, checked once
----------------------------------------
The case pins what the draft may say. An objective the case does not approve, an activity that
advances an objective the case pins as declared-uncovered, a source id outside the pinned snapshots
and an activity dependency the merged draft cannot resolve are each refused with one closed
`refused_reason`; a refusal returns a draft with no plan and no document rather than a plausible
half-curriculum. Two defects are setup `ValueError`s instead, because the closed vocabulary states
no learnable outcome for them: an answered proposal that declares objectives other than its own
group's, and two answered activities sharing one canonical `activity:` identifier, which the corpus
mints exactly once. The scheduler receives the case's weekly capacities, the caller's optional
total cap and one `ObjectivePrerequisite(objective_key=after, prerequisite_key=before)` per
approved edge, so precedence, capacity and the total cap are enforced by the engine's only
scheduler.

`dependency_closure` is the transitive closure over the case's edges, sorted per objective and
excluding the objective itself. A closure the fixture cannot express — an edge to an objective the
case does not approve, or a cycle — is a setup `ValueError`, because it is a defect in the fixture
rather than a learner outcome.

A scope hole is never the eight-section curriculum
--------------------------------------------------
The projected document is the artefact a learner would read, so it is built only when the draft has
no refusal and no missing group. A complete-scope draft may still be schedule-incomplete — an
objective the case pins as uncovered, or an activity the total cap defers — and is projected with
that omission visible in section one, because IDD §7.2 requires an uncovered essential objective to
be displayed rather than buried. The plan stays `PROPOSED`: this module never approves, exports or
persists a version, and the document is a proposed draft projection, not a delivered artefact.

The report contract
-------------------
One `ReportRow` per arm is filed under the case's own identifier and version, with the partition as
its variant, `serial` or `two_task` as the report's closed strategy label for a whole or bounded
multi-part run, the buffered transport and the outcome the draft reached: `complete` when it was
delivered and the scheduler reported it complete, `partial` when it was delivered but
schedule-incomplete, `failed` when nothing was delivered. Timings come from one `PhaseTimer` per arm
and measure only the phases this harness observed: allocation until the first hand-over (`queue`),
merging and the constraint checks (`validating`), scheduling and projection (`commit`), and the
whole arm (`click_to_rendered`). Every provider and click phase stays `None`, usage is unknown
rather than zero, and every row is `scripted=True`, `live_disposition="unmeasured"` with the closed
reason `scripted_replay`. The strategy label names a run shape, not a measured speed-up.

Identifiers only
----------------
A draft, a benchmark and a row carry identifiers, versions, minutes, closed labels and counts. There
is no field for a passage, a locator, a URL, a prompt, a credential or a learner datum, and
`used_source_ids` is the sorted union of accepted pinned snapshot identifiers — so a source string
that is not one of the case's pins is refused before it can reach a draft.

Boundaries
----------
The module imports the developer report contract, the planning contracts and the engine's scheduler
and projector. It imports no adapter, provider, transport, setting, route or worker, registers
nothing, reads no file, clock or database and opens no socket; the caller injects every value,
including the timer over its own clock and the proposal and executor callbacks.

Two deviations from the card's sketch are deliberate and reported. `CurriculumCasePins` is a
protocol rather than an import of the invariant fixture's `LearningCase`, because no module under
`roleward/**` may import that map; the run reads only the pins the protocol names. And the draft
exposes a derived `delivered` property rather than a stored field: whether a curriculum was
delivered is exactly whether a plan and a document exist, so storing a second copy of that fact
would let the two disagree.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import Final, Literal, Protocol, cast

from roleward.dev.inference_report import (
    BUFFERED,
    COMPLETE,
    UNMEASURED,
    CountRecord,
    Outcome,
    PhaseTimer,
    ReportRow,
    Strategy,
    TimingRecord,
    UsageRecord,
)
from roleward.engine.contracts.ids import PlanId
from roleward.engine.contracts.planning import (
    LearningObjective,
    PlanDocument,
    PlanInputVersion,
    PlanNarrative,
    PlanVersion,
)
from roleward.engine.runtime.plan_projection import build_plan_document
from roleward.engine.runtime.planning import (
    ActivityCandidate,
    DeferralReason,
    ObjectiveCandidate,
    ObjectivePrerequisite,
    ScheduleRequest,
    SchedulingResult,
    schedule_plan,
)

#: Most groups one bounded arm may hand an executor in one call.
#:
#: The plan bounds the comparison to a pair of objective groups so it cannot become a crawl. A
#: request for more is refused rather than silently clamped, because an arm measured at another
#: bound would not be the arm the caller asked to compare.
MAX_GROUP_SIZE: Final[int] = 2

#: Closed unmeasured reason of a scripted row: the run replays fixtures, never a provider.
SCRIPTED_REASON: Final[str] = "scripted_replay"

#: Group identifier of the whole arm's one synthetic group, which covers every approved objective.
WHOLE_GROUP: Final[str] = "whole"

#: Limitation label of an objective the case pins as approved but declared-uncovered.
DECLARED_UNCOVERED: Final[str] = "declared_uncovered"

#: Limitation label of at least one activity the scheduler deferred for want of weekly capacity.
CAPACITY_SHORTFALL: Final[str] = "capacity_shortfall"

#: Limitation label of at least one activity the scheduler deferred at the plan's hard total cap.
TOTAL_CAP_REACHED: Final[str] = "total_cap_reached"

#: Every limitation label a draft may carry; the vocabulary is closed on purpose.
LIMITATION_LABELS: Final[frozenset[str]] = frozenset(
    {DECLARED_UNCOVERED, CAPACITY_SHORTFALL, TOTAL_CAP_REACHED}
)

#: Reason a draft is refused because it names an objective the case does not approve.
FOREIGN_OBJECTIVE: Final[str] = "foreign_objective"

#: Reason a draft is refused because one objective is declared in two groups or two records.
DUPLICATE_OBJECTIVE: Final[str] = "duplicate_objective"

#: Reason a draft is refused because an objective pins a source the case does not pin.
FOREIGN_SOURCE: Final[str] = "foreign_source"

#: Reason a draft is refused because an activity advances a declared-uncovered objective.
DECLARED_UNCOVERED_OBJECTIVE: Final[str] = "declared_uncovered_objective"

#: Reason a draft is refused because an activity depends on one the merged draft does not hold.
UNKNOWN_ACTIVITY_DEPENDENCY: Final[str] = "unknown_activity_dependency"

#: Reason a draft is refused because an approved objective appears in no declared group.
MISSING_GROUP: Final[str] = "missing_group"

#: Reason a draft is refused because the merge answered no activity at all.
NO_ACTIVITY: Final[str] = "no_activity"

#: Every reason a draft may carry as its closed refusal; the vocabulary is closed on purpose.
REFUSAL_REASONS: Final[frozenset[str]] = frozenset(
    {
        FOREIGN_OBJECTIVE,
        DUPLICATE_OBJECTIVE,
        FOREIGN_SOURCE,
        DECLARED_UNCOVERED_OBJECTIVE,
        UNKNOWN_ACTIVITY_DEPENDENCY,
        MISSING_GROUP,
        NO_ACTIVITY,
    }
)

#: The only plan version this benchmark drafts, because it never approves or revises a plan.
PLAN_VERSION: Final[int] = 1

#: Prefix of the canonical activity identifier the corpus already carries.
_ACTIVITY_PREFIX: Final[str] = "activity:"

#: Prefix of the plan identifier the caller supplies; the plan contract owns the rest of the
#: grammar, which `PlanVersion` validates when the draft is built.
_PLAN_PREFIX: Final[str] = "plan:"

#: A group label: lowercase, bounded and free of text-bearing punctuation.
_LABEL: Final[re.Pattern[str]] = re.compile(r"[a-z0-9][a-z0-9._-]*")

#: Longest case or group label a draft accepts, matching the report contract's own limit.
_LABEL_MAX_LENGTH: Final[int] = 64

#: The work one group hands an executor: a callable that proposes that group exactly once.
type GroupWork = Callable[[], "GroupProposal"]

#: What a run injects to answer one declared group; the tests inject the fixture proposer.
type Propose = Callable[["CurriculumGroup"], "GroupProposal"]

#: The work one batch hands an executor, answered with one proposal per group in hand-over order.
type Execute = Callable[[Sequence[GroupWork]], Sequence["GroupProposal"]]

#: How a run obtains the report timer of one arm; a test injects a timer over a fake clock.
type TimerFactory = Callable[[], PhaseTimer]


class CurriculumCasePins(Protocol):
    """The frozen case pins a curriculum benchmark reads, declared structurally.

    The invariant fixture that holds the real `LearningCase` may not be imported from any module
    under `roleward/**`, so the pins this harness reads are named here instead, as read-only
    properties so a frozen case record satisfies the protocol. Every value is one the case registry
    already fixes; the run re-checks each one's type so a wrong object is a setup `ValueError`
    rather than an `AttributeError` in mid-run.
    """

    @property
    def case_id(self) -> str:
        """Return the stable lowercase case identifier, for example `learning-curriculum-001`."""
        ...

    @property
    def version(self) -> int:
        """Return the case version the draft and the row file under."""
        ...

    @property
    def approved_objective_ids(self) -> tuple[str, ...]:
        """Return the objectives the case approves, in the registry's stored order."""
        ...

    @property
    def prerequisite_edges(self) -> tuple[object, ...]:
        """Return the approved edges, each naming its before and after objective."""
        ...

    @property
    def weekly_capacity_minutes(self) -> tuple[int, ...]:
        """Return the approved minutes per study week, one entry per week."""
        ...

    @property
    def uncovered_objective_ids(self) -> tuple[str, ...]:
        """Return the objectives the case pins as approved but declared-uncovered."""
        ...

    @property
    def source_versions(self) -> tuple[object, ...]:
        """Return the exact allowed source snapshots, each carrying a `source_id`."""
        ...


class Partition(StrEnum):
    """The two ways this benchmark arranges the same curriculum work.

    Attributes:
        WHOLE: One proposal covering every approved objective.
        GROUPED: One bounded proposal per declared objective group, merged before scheduling.
    """

    WHOLE = "whole"
    GROUPED = "grouped"


@dataclass(frozen=True, slots=True)
class CurriculumGroup:
    """One declared group of approved objectives, which is one proposal's whole scope.

    Attributes:
        group_id: Lowercase label, unique in one run, that names this group in the partition.
        objective_ids: Stable `objective:` ids this group holds, at least one, each once.
    """

    group_id: str
    objective_ids: tuple[str, ...]

    def __post_init__(self) -> None:
        """Refuse a group that could not be one part of a partition.

        Raises:
            ValueError: If the label is not a lowercase label, the group names no objective, an
                identifier is blank, or the group names one objective twice. A repeated objective
                inside one group is a malformed declaration rather than a refuseable draft, because
                no draft exists yet to carry the reason.
        """
        _require_label(self.group_id, field="group_id")
        if type(self.objective_ids) is not tuple or not self.objective_ids:
            raise ValueError("a curriculum group declares at least one approved objective")
        for objective_id in self.objective_ids:
            if not objective_id.strip():
                raise ValueError("a curriculum group names its objectives by non-blank identifier")
        if len(set(self.objective_ids)) != len(self.objective_ids):
            raise ValueError(
                "a curriculum group names each objective once; a repeated identifier would make "
                "the merge ambiguous"
            )


@dataclass(frozen=True, slots=True)
class CurriculumObjective:
    """One approved objective as a proposal declares it, with the snapshots its pack selected.

    Attributes:
        objective: The frozen `LearningObjective` record, read from the corpus by the caller.
        source_ids: Pinned `source:` snapshot identifiers this objective's pack selected; every one
            must be a source the case pins.
    """

    objective: LearningObjective
    source_ids: tuple[str, ...]

    def __post_init__(self) -> None:
        """Refuse a record that is not one objective with one tuple of source identifiers.

        Raises:
            ValueError: If the record is not a `LearningObjective`, `source_ids` is not a tuple, or
                an entry is blank. A source outside the case's pins is refused by the run with the
                closed `foreign_source` reason instead, so this is only a shape check.
        """
        if type(self.objective) is not LearningObjective:
            raise ValueError("a curriculum objective carries one LearningObjective record")
        if type(self.source_ids) is not tuple:
            raise ValueError("a curriculum objective pins its sources as one tuple of identifiers")
        for source_id in self.source_ids:
            if not source_id.strip():
                raise ValueError("a pinned source is a non-blank snapshot identifier")


@dataclass(frozen=True, slots=True)
class CurriculumActivity:
    """One activity a proposal offers for scheduling, keyed by the identifier the corpus carries.

    Attributes:
        activity_id: Canonical `activity:<uuid7>` identifier the corpus already carries.
        title: Human-readable title for the weekly roadmap.
        objective_ids: Stable `objective:` ids this activity advances, at least one, each once.
        minutes: Positive integer minutes the activity costs against the approved budget.
        deliverable: What the learner produces, so the activity is checkable.
        rationale: Why the activity is scheduled, including its priority reason.
        activity_type: Kind of work, an unenumerated documented string (I2-01 owns the vocabulary).
        depends_on_ids: Canonical activity ids that must finish before this one starts.
    """

    activity_id: str
    title: str
    objective_ids: tuple[str, ...]
    minutes: int
    deliverable: str
    rationale: str
    activity_type: str = "exercise"
    depends_on_ids: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        """Refuse an activity no deterministic schedule could place.

        Raises:
            ValueError: If the identifier keeps no `activity:` prefix, the activity advances no
                objective, an objective is blank or repeated, the estimate is not a positive
                integer, a text is blank, or the dependency tuple is not one tuple of identifiers.
                A dependency on an activity the merged draft does not hold is refused by the run
                with the closed `unknown_activity_dependency` reason instead.
        """
        if not self.activity_id.startswith(_ACTIVITY_PREFIX):
            raise ValueError(
                "an activity keeps the corpus' canonical activity:<uuid7> identifier; this module "
                "mints no identifier"
            )
        if type(self.objective_ids) is not tuple or not self.objective_ids:
            raise ValueError("an activity advances at least one objective")
        for objective_id in self.objective_ids:
            if not objective_id.strip():
                raise ValueError("an activity names its objectives by non-blank identifier")
        if len(set(self.objective_ids)) != len(self.objective_ids):
            raise ValueError("an activity names each objective it advances once")
        if type(self.minutes) is not int or self.minutes < 1:
            raise ValueError("an activity costs a positive integer number of minutes")
        for field_name, text in (
            ("title", self.title),
            ("deliverable", self.deliverable),
            ("rationale", self.rationale),
            ("activity_type", self.activity_type),
        ):
            if not text.strip():
                raise ValueError(f"an activity states a non-blank {field_name}")
        if type(self.depends_on_ids) is not tuple:
            raise ValueError("an activity declares its dependencies as one tuple of identifiers")
        for dependency in self.depends_on_ids:
            if not dependency.strip():
                raise ValueError("an activity dependency is a non-blank activity identifier")


@dataclass(frozen=True, slots=True)
class GroupProposal:
    """What one arm answered for one declared group.

    Attributes:
        group: The declared group this proposal answers; the run refuses a proposal for another.
        objectives: Objective records and pinned sources for the group's objectives.
        activities: Activities the proposal offers, in its own order; order never decides placement.
    """

    group: CurriculumGroup
    objectives: tuple[CurriculumObjective, ...]
    activities: tuple[CurriculumActivity, ...] = ()

    def __post_init__(self) -> None:
        """Refuse a proposal that is not one group's objectives and activities.

        Raises:
            ValueError: If the group is not a `CurriculumGroup`, or an objectives or activities
                value is not a tuple of the declared record types.
        """
        if type(self.group) is not CurriculumGroup:
            raise ValueError("a group proposal answers one CurriculumGroup")
        if type(self.objectives) is not tuple:
            raise ValueError("a group proposal states its objectives as one tuple")
        for entry in self.objectives:
            if type(entry) is not CurriculumObjective:
                raise ValueError("a group proposal holds CurriculumObjective records only")
        if type(self.activities) is not tuple:
            raise ValueError("a group proposal states its activities as one tuple")
        for activity in self.activities:
            if type(activity) is not CurriculumActivity:
                raise ValueError("a group proposal holds CurriculumActivity records only")


@dataclass(frozen=True, slots=True)
class CurriculumDraft:
    """One arm's merged curriculum: what it declared, what it scheduled and why it stopped.

    Attributes:
        case_id: Case the draft replays.
        case_version: Case version the draft replays.
        partition: Arm that produced the draft.
        approved_objective_ids: Objectives the case approved, in its stored order.
        covered_objective_ids: Objectives a scheduled activity advances, sorted. Empty for a draft
            no scheduler ran on, because nothing was covered and nothing was reported uncovered.
        uncovered_objective_ids: Objectives the scheduler reported uncovered, sorted.
        missing_objective_ids: Approved objectives no answered proposal declared, sorted; the scope
            hole of a draft that could not be delivered.
        missing_group_ids: Declared groups the executor did not answer, sorted; a scope hole too.
        dependency_closure: Transitive prerequisite objective ids per approved objective, each value
            sorted and excluding the key, so precedence is stated once and not re-derived here.
        used_source_ids: Sorted union of accepted pinned snapshot identifiers. Empty for a refused
            draft, because a refusal accepts no source at all.
        plan: The draft `PlanVersion` the engine's scheduler produced, or `None`.
        document: The eight-section projection of `plan`, or `None` when nothing was delivered.
        limitations: Closed limitation labels the scheduler's verdict produced, sorted.
        refused_reason: Closed reason the draft was refused, or `None` when it was not refused.
    """

    case_id: str
    case_version: int
    partition: Partition
    approved_objective_ids: tuple[str, ...]
    covered_objective_ids: tuple[str, ...]
    uncovered_objective_ids: tuple[str, ...]
    missing_objective_ids: tuple[str, ...]
    missing_group_ids: tuple[str, ...]
    dependency_closure: Mapping[str, tuple[str, ...]]
    used_source_ids: tuple[str, ...]
    plan: PlanVersion | None
    document: PlanDocument | None
    limitations: tuple[str, ...]
    refused_reason: str | None

    def __post_init__(self) -> None:
        """Prove the draft is a closed account of one arm and never half a curriculum.

        Raises:
            ValueError: If a label, version, partition or closed vocabulary value is outside its
                declared shape, a derived identifier list is unsorted or repeats, an identifier is
                outside the approved set, the prerequisite closure does not cover exactly the
                approved objectives, the plan and document disagree, or a draft with a refusal or a
                scope hole also carries a curriculum. Each case would present scope the case never
                approved, so it is refused rather than filed as a draft.
        """
        _require_label(self.case_id, field="case_id")
        if type(self.case_version) is not int or self.case_version < 1:
            raise ValueError("a curriculum draft pins a positive case version")
        if type(self.partition) is not Partition:
            raise ValueError("a curriculum draft belongs to one Partition")
        if type(self.approved_objective_ids) is not tuple or not self.approved_objective_ids:
            raise ValueError("a curriculum draft records at least one approved objective")
        if len(set(self.approved_objective_ids)) != len(self.approved_objective_ids):
            raise ValueError("a curriculum draft records each approved objective once")
        approved = set(self.approved_objective_ids)
        for field_name, identifiers in (
            ("covered_objective_ids", self.covered_objective_ids),
            ("uncovered_objective_ids", self.uncovered_objective_ids),
            ("missing_objective_ids", self.missing_objective_ids),
        ):
            _require_sorted_ids(identifiers, approved, field=field_name)
        if set(self.covered_objective_ids) & set(self.uncovered_objective_ids):
            raise ValueError("an objective is covered or uncovered in one draft, never both")
        for identifier in self.missing_group_ids:
            _require_label(identifier, field="missing_group_ids")
        if tuple(sorted(self.missing_group_ids)) != self.missing_group_ids:
            raise ValueError("a curriculum draft lists its missing groups in sorted order")
        _require_closure(self.dependency_closure, self.approved_objective_ids)
        _require_sorted_ids(self.used_source_ids, None, field="used_source_ids")
        if self.refused_reason is not None and self.refused_reason not in REFUSAL_REASONS:
            raise ValueError(
                f"refused_reason {self.refused_reason!r} is not one of "
                f"{', '.join(sorted(REFUSAL_REASONS))}"
            )
        unknown = sorted({label for label in self.limitations if label not in LIMITATION_LABELS})
        if unknown:
            raise ValueError(
                f"limitations are closed labels and {', '.join(unknown)} is not one of "
                f"{', '.join(sorted(LIMITATION_LABELS))}"
            )
        if tuple(sorted(self.limitations)) != self.limitations:
            raise ValueError("a curriculum draft lists its limitations in sorted order")
        if (self.plan is None) is not (self.document is None):
            raise ValueError("a curriculum draft carries both a plan and its document, or neither")
        if self.delivered:
            self._require_delivery()
        else:
            self._require_withholding()

    @property
    def delivered(self) -> bool:
        """Report whether the arm delivered a projected curriculum.

        Returns:
            True exactly when the draft carries a plan and its document, which is what makes a row
            `complete` or `partial` rather than `failed`.
        """
        return self.plan is not None and self.document is not None

    def _require_delivery(self) -> None:
        """Prove a delivered draft states no refusal and no scope hole.

        Raises:
            ValueError: If a refusal reason, a missing group or a declared objective the merge
                never received survives into a draft that carries a curriculum, or if the document
                describes another plan version. Any of them would present a scope hole as the
                eight-section curriculum a learner reviews.
        """
        if self.refused_reason is not None:
            raise ValueError("a draft that delivered a curriculum states no refusal reason")
        if self.missing_group_ids or self.missing_objective_ids:
            raise ValueError(
                "a draft with a missing group or objective declares incomplete scope, so it must "
                "not carry a curriculum; a scope hole is never presented as the plan document"
            )
        if self.plan is None or self.document is None:  # pragma: no cover - guarded by `delivered`
            raise ValueError("a delivered draft carries its plan and document")
        if self.document.plan_id != self.plan.id:
            raise ValueError("the document projects another plan than the draft carries")
        if self.document.plan_version != self.plan.version:
            raise ValueError("the document projects another plan version than the draft carries")
        if set(self.plan.objective_ids) != set(self.approved_objective_ids):
            raise ValueError(
                "a delivered draft declares every approved objective; the scheduler drops none "
                "silently (Engine Spec §5.2)"
            )

    def _require_withholding(self) -> None:
        """Prove a draft without a curriculum says why it has none.

        Raises:
            ValueError: If neither a closed refusal reason nor a scope hole explains the missing
                curriculum, or if a draft that delivered nothing still claims coverage.
        """
        if self.refused_reason is None and not (
            self.missing_group_ids or self.missing_objective_ids
        ):
            raise ValueError(
                "a draft without a curriculum states a closed refused_reason or names the missing "
                "group or objective that left its scope incomplete"
            )
        if self.covered_objective_ids or self.uncovered_objective_ids:
            raise ValueError(
                "a draft no scheduler ran on reports no covered or uncovered objective, because no "
                "coverage verdict exists"
            )


@dataclass(frozen=True, slots=True)
class CurriculumBenchmark:
    """One arm's draft, its report row and the peak group an executor observed.

    Attributes:
        partition: Which arm produced the benchmark.
        draft: The merged draft the arm delivered or refused.
        rows: Exactly one report row, filed under the case and this partition.
        peak_outstanding: Most groups an executor was handed in one call.
        scripted: Always True: this harness replays fixtures and never calls a provider.
        live_disposition: Always `unmeasured`; a scripted arm has no live measurement to report.
    """

    partition: Partition
    draft: CurriculumDraft
    rows: tuple[ReportRow, ...]
    peak_outstanding: int
    scripted: bool = True
    live_disposition: Literal["unmeasured"] = "unmeasured"

    def __post_init__(self) -> None:
        """Prove the benchmark is a scripted, single-row, internally consistent arm.

        Raises:
            ValueError: If the partition is not a `Partition`, the draft belongs to another arm, the
                row count is not one, the row is filed under another case, variant, strategy or
                sample index, the row's failure contradicts the draft's delivery, the peak is not a
                count this arm could observe, or the arm claims to be live or unscripted.
        """
        if type(self.partition) is not Partition:
            raise ValueError("a curriculum benchmark belongs to one Partition")
        if self.draft.partition is not self.partition:
            raise ValueError("a curriculum benchmark files the draft its own arm produced")
        if len(self.rows) != 1:
            raise ValueError("one arm files exactly one report row")
        row = self.rows[0]
        if row.case_id != self.draft.case_id or row.case_version != self.draft.case_version:
            raise ValueError("a row is filed under the case its draft replays")
        if row.variant != self.partition.value:
            raise ValueError("a row's variant names the partition that produced it")
        if row.strategy != _strategy(self.partition):
            raise ValueError("a row's strategy label names the arm that produced it")
        if row.sample_index != 0:
            raise ValueError("an arm is one sample, so its row index is zero")
        if row.outcome == "failed" and self.draft.delivered:
            raise ValueError("a row whose draft delivered a curriculum is never `failed`")
        if row.outcome != "failed" and not self.draft.delivered:
            raise ValueError("a draft that delivered nothing files a `failed` row")
        if type(self.peak_outstanding) is not int or self.peak_outstanding < 0:
            raise ValueError("peak_outstanding is a non-negative integer")
        if self.partition is Partition.WHOLE and self.peak_outstanding > 1:
            raise ValueError("the whole arm hands over its single group in one call")
        if self.scripted is not True:
            raise ValueError("a fixture curriculum benchmark is always scripted")
        if self.live_disposition != UNMEASURED:
            raise ValueError("a scripted arm reports no live measurement")


def run_curriculum_benchmark(
    case: CurriculumCasePins,
    *,
    partition: Partition,
    groups: Sequence[CurriculumGroup],
    propose: Propose,
    execute: Execute,
    timer: TimerFactory,
    plan_id: PlanId,
    input_versions: tuple[PlanInputVersion, ...],
    narratives: Sequence[PlanNarrative] = (),
    assumptions: Sequence[str] = (),
    total_cap_minutes: int | None = None,
    group_size: int = MAX_GROUP_SIZE,
) -> CurriculumBenchmark:
    """Run one arm of the curriculum comparison on frozen inputs.

    The case's pins are read and checked first, then the partition is resolved: the whole arm
    synthesises one group over the approved objectives and ignores `groups`, and the grouped arm
    sorts the declared groups by identifier and hands them over in batches of at most `group_size`.
    Answered proposals are merged by stable identifier, the case's constraints are checked once, and
    a complete-scope draft is scheduled by the repository's own scheduler and projected into the
    eight-section document. Two runs on the same inputs produce equal drafts, equal content hashes
    and equal report documents.

    Args:
        case: The frozen case pins this run replays; read structurally, never mutated.
        partition: Which arm is running; it selects the grouping, the row labels and the strategy.
        groups: Declared objective groups for the grouped arm, in any order. The whole arm ignores
            them because its synthetic `whole` group already covers the approved set.
        propose: Fixture proposer answering one declared group. It is called once per group and must
            declare exactly that group's objectives.
        execute: Executor that calls every handed group once and answers one proposal per group; it
            may answer fewer, which is reported as a missing group rather than an error.
        timer: Factory answering a fresh `PhaseTimer` for the arm. The caller owns the clock the
            timer reads; a test passes one over a fake clock.
        plan_id: `plan:<uuid7>` identifier the caller supplies, so no identifier is minted here.
        input_versions: Frozen planning input versions the draft records, at least one.
        narratives: Validated plain-text commentary, at most one per section.
        assumptions: The planner's stated assumptions, in the order the caller states them.
        total_cap_minutes: Hard total ceiling the scheduler must honour, or `None` for none.
        group_size: Most groups one grouped batch may hold, from 1 to `MAX_GROUP_SIZE`.

    Returns:
        The arm's draft, its single report row and the peak number of groups an executor held.

    Raises:
        ValueError: If the partition, a callback, the group size or a case pin is not the declared
            type or value, if a declared group or an answered proposal contradicts the partition,
            or if the case's prerequisite edges cannot be expressed as a closure. Each is a
            benchmark-setup defect rather than a learner-facing outcome.
    """
    if type(partition) is not Partition:
        raise ValueError("a curriculum benchmark runs one Partition")
    if not callable(propose) or not callable(execute) or not callable(timer):
        raise ValueError("a curriculum benchmark needs a proposer, an executor and a timer factory")
    if not plan_id.startswith(_PLAN_PREFIX):
        raise ValueError("the caller passes a plan:<uuid7> identifier; this module mints none")
    if type(input_versions) is not tuple or not input_versions:
        raise ValueError("a curriculum draft records at least one frozen planning input version")
    for entry in input_versions:
        if type(entry) is not PlanInputVersion:
            raise ValueError("frozen planning inputs are PlanInputVersion values only")
    if total_cap_minutes is not None and (
        type(total_cap_minutes) is not int or total_cap_minutes < 1
    ):
        raise ValueError("a total cap is a positive integer number of minutes, or None")
    bound = _effective_bound(partition, group_size)
    pins = _pins(case)
    closure = _dependency_closure(pins)
    timing = _ArmTiming(timer())

    # Allocation declares the partition and builds one callable per group, before any hand-over.
    declared, refusal, partition_hole = _declared_groups(partition, groups, pins)
    works = tuple(_GroupWork(group=group, propose=propose) for group in declared)
    batches = _batches(works, bound)
    timing.hand_over()

    # Hand-over: each batch is offered whole, and an unanswered group is a reported scope hole.
    unanswered: list[str] = []
    peak = 0
    for batch in batches:
        peak = max(peak, len(batch))
        unanswered.extend(_require_answers(batch, tuple(execute(batch))))

    # Validation: merge by stable identifier and apply the case's closed constraints once.
    timing.begin_validating()
    objectives: Mapping[str, CurriculumObjective] = _EMPTY_OBJECTIVES
    activities: Mapping[str, CurriculumActivity] = _EMPTY_ACTIVITIES
    if refusal is None:
        objectives, activities, refusal = _merge(works, pins)
    missing_group_ids = tuple(sorted(unanswered))
    if refusal is None:
        missing_objective_ids = tuple(
            sorted(
                objective_id
                for objective_id in pins.approved_objective_ids
                if objective_id not in objectives
            )
        )
    else:
        missing_objective_ids = partition_hole
    if refusal is None and not missing_group_ids and not missing_objective_ids:
        refusal = _graph_refusal(activities)
    timing.end_validating()

    # Commit: the engine's scheduler places the merged draft and the projector renders it.
    timing.begin_commit()
    plan: PlanVersion | None = None
    document: PlanDocument | None = None
    covered: tuple[str, ...] = ()
    uncovered: tuple[str, ...] = ()
    limitations: tuple[str, ...] = ()
    complete = False
    if refusal is None and not missing_group_ids and not missing_objective_ids:
        placed = _place(
            pins,
            objectives,
            activities,
            plan_id=plan_id,
            input_versions=input_versions,
            total_cap_minutes=total_cap_minutes,
        )
        plan = placed.plan
        covered = _covered_objectives(plan)
        uncovered = tuple(placed.schedule.uncovered_objective_ids)
        limitations = _limitations(pins, uncovered, placed)
        document = build_plan_document(
            plan,
            objectives=tuple(objectives[identifier].objective for identifier in sorted(objectives)),
            narratives=narratives,
            assumptions=assumptions,
        )
        complete = placed.schedule.complete
    timing.end_commit()

    draft = CurriculumDraft(
        case_id=pins.case_id,
        case_version=pins.case_version,
        partition=partition,
        approved_objective_ids=pins.approved_objective_ids,
        covered_objective_ids=covered,
        uncovered_objective_ids=uncovered,
        missing_objective_ids=missing_objective_ids,
        missing_group_ids=missing_group_ids,
        dependency_closure=closure,
        used_source_ids=_used_sources(objectives) if refusal is None else (),
        plan=plan,
        document=document,
        limitations=limitations,
        refused_reason=refusal,
    )
    record = timing.finish()
    return CurriculumBenchmark(
        partition=partition,
        draft=draft,
        rows=(_row(pins, partition, draft, record, complete=complete),),
        peak_outstanding=peak,
    )


def run_groups(work: Sequence[GroupWork]) -> Sequence[GroupProposal]:
    """Propose every group a batch hands over, in order, without threads.

    This is the benchmark's default executor and a bounded arm's honest limitation: a batch is
    admitted whole and then its groups are proposed one after another, so `peak_outstanding`
    reflects groups held together rather than Python calls overlapped. The whole arm hands over one
    group per call, so the same executor degrades to the single-proposal path.

    Args:
        work: Groups the run handed over, in hand-over order; each is called exactly once.

    Returns:
        One proposal per group, in the same order.
    """
    return tuple(item() for item in work)


@dataclass(frozen=True, slots=True)
class _CasePins:
    """The case pins one run reads, validated once so no phase re-reads the case.

    Attributes:
        case_id: Case identifier the draft and the row file under.
        case_version: Case version the draft and the row file under.
        approved_objective_ids: Approved objectives in the registry's stored order.
        prerequisite_edges: Approved `(before, after)` objective id pairs, in stored order.
        weekly_capacity_minutes: Approved minutes per study week, one entry per week.
        uncovered_objective_ids: Objectives the case pins as approved but declared-uncovered.
        pinned_source_ids: Exact snapshot identifiers the case pins as allowed sources.
    """

    case_id: str
    case_version: int
    approved_objective_ids: tuple[str, ...]
    prerequisite_edges: tuple[tuple[str, str], ...]
    weekly_capacity_minutes: tuple[int, ...]
    uncovered_objective_ids: tuple[str, ...]
    pinned_source_ids: frozenset[str]


class _ArmTiming:
    """Measures one arm's phases on the report timer the caller's factory supplied."""

    def __init__(self, timer: PhaseTimer) -> None:
        """Open the arm's end-to-end and allocation phases.

        Args:
            timer: Fresh report timer for this one arm.

        Raises:
            ValueError: If the factory answered anything but a `PhaseTimer`.
        """
        if type(timer) is not PhaseTimer:
            raise ValueError("the curriculum timer factory must answer one PhaseTimer per arm")
        self._timer = timer
        self._timer.start("click_to_rendered")
        self._timer.start("queue")

    def hand_over(self) -> None:
        """Close the allocation wait at the first hand-over to the executor."""
        self._timer.stop("queue")

    def begin_validating(self) -> None:
        """Open the merge and constraint-check phase."""
        self._timer.start("validating")

    def end_validating(self) -> None:
        """Close the merge and constraint-check phase."""
        self._timer.stop("validating")

    def begin_commit(self) -> None:
        """Open the scheduling and projection phase."""
        self._timer.start("commit")

    def end_commit(self) -> None:
        """Close the scheduling and projection phase."""
        self._timer.stop("commit")

    def finish(self) -> TimingRecord:
        """Close the arm's end-to-end phase and return its record.

        Returns:
            The record with the four phases this harness observed in whole milliseconds; every
            provider and click phase stays `None`, because no provider call and no click happened.
        """
        self._timer.stop("click_to_rendered")
        return self._timer.record()


class _GroupWork:
    """One declared group as an executor sees it: a callable that proposes it exactly once."""

    def __init__(self, *, group: CurriculumGroup, propose: Propose) -> None:
        """Allocate one group without proposing it.

        Args:
            group: Declared group this work item answers.
            propose: Injected proposer the call delegates to.
        """
        self._group = group
        self._propose = propose
        self._answer: GroupProposal | None = None

    def __call__(self) -> GroupProposal:
        """Propose the group once and record what the proposer answered.

        Returns:
            The proposal the injected proposer answered.

        Raises:
            ValueError: If the group is proposed twice, or the answer is not a `GroupProposal` for
                this group.
        """
        if self._answer is not None:
            raise ValueError("a declared group is proposed once")
        proposal = self._propose(self._group)
        _require_answer(self._group, proposal)
        self._answer = proposal
        return proposal

    @property
    def group(self) -> CurriculumGroup:
        """Return the declared group this work item answers."""
        return self._group

    @property
    def answered(self) -> bool:
        """Return whether the executor proposed this group."""
        return self._answer is not None

    @property
    def answer(self) -> GroupProposal:
        """Return the proposal the executor produced for this group.

        Returns:
            The recorded proposal.

        Raises:
            ValueError: If the group was never proposed, so no proposal exists to report.
        """
        if self._answer is None:
            raise ValueError("a group the executor never proposed has no proposal")
        return self._answer


def _pins(case: CurriculumCasePins) -> _CasePins:
    """Read and validate the case pins one run depends on.

    Args:
        case: Frozen case the run replays.

    Returns:
        The validated pins, so no later phase re-reads or re-validates the case.

    Raises:
        ValueError: If a pin is missing or is not the declared type, the approved objective set is
            empty or repeats an objective, an uncovered pin names an objective the case does not
            approve, an edge names an unapproved objective, the capacity list is empty or negative,
            or a pinned source is not a snapshot identifier.
    """
    case_id = _text(_pin(case, "case_id"), field="case_id")
    _require_label(case_id, field="case_id")
    version = _positive_integer(_pin(case, "version"), field="version")
    approved = _identifiers(_pin(case, "approved_objective_ids"), field="approved_objective_ids")
    if not approved:
        raise ValueError("a curriculum case approves at least one objective")
    if len(set(approved)) != len(approved):
        raise ValueError("a curriculum case approves each objective once")
    approved_set = set(approved)
    edges = _edges(_pin(case, "prerequisite_edges"), approved_set)
    capacities = _minutes(_pin(case, "weekly_capacity_minutes"), field="weekly_capacity_minutes")
    if not capacities:
        raise ValueError("a curriculum case declares at least one study week")
    uncovered = _identifiers(_pin(case, "uncovered_objective_ids"), field="uncovered_objective_ids")
    stray = sorted(set(uncovered) - approved_set)
    if stray:
        raise ValueError(
            "a curriculum case can only pin an objective it approves as declared-uncovered, but "
            f"these are not approved: {', '.join(stray)}"
        )
    return _CasePins(
        case_id=case_id,
        case_version=version,
        approved_objective_ids=approved,
        prerequisite_edges=edges,
        weekly_capacity_minutes=capacities,
        uncovered_objective_ids=uncovered,
        pinned_source_ids=_sources(_pin(case, "source_versions")),
    )


def _pin(case: CurriculumCasePins, attribute: str) -> object:
    """Return one case pin, refusing a case that does not state it.

    Args:
        case: Frozen case the run replays, read structurally.
        attribute: Pin name to read.

    Returns:
        The value the case states for that pin, untyped so this module re-checks its shape.

    Raises:
        ValueError: If the case states nothing for the pin, which makes it unusable as a case.
    """
    value: object = _attribute(case, attribute)
    if value is None:
        raise ValueError(f"a curriculum case states its {attribute}")
    return value


def _attribute(value: object, attribute: str) -> object:
    """Read one attribute of a structurally typed value, or `None` when it states none.

    Args:
        value: Value to read from, for example one entry of a case's pin tuple.
        attribute: Attribute name to read.

    Returns:
        The attribute value, untyped so the caller narrows it before use.
    """
    return getattr(value, attribute, None)


def _text(value: object, *, field: str) -> str:
    """Narrow one pin to a non-blank string.

    Args:
        value: Candidate pin value.
        field: Field name the message names.

    Returns:
        The value as a string.

    Raises:
        ValueError: If the value is not a string or is blank.
    """
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} is a non-blank string")
    return value


def _positive_integer(value: object, *, field: str) -> int:
    """Narrow one pin to a positive integer.

    Args:
        value: Candidate pin value.
        field: Field name the message names.

    Returns:
        The value as a positive integer.

    Raises:
        ValueError: If the value is not an integer of at least one, or is a boolean.
    """
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise ValueError(f"{field} is a positive integer")
    return value


def _identifiers(value: object, *, field: str) -> tuple[str, ...]:
    """Narrow one pin to a tuple of non-blank identifiers.

    Args:
        value: Candidate pin value.
        field: Field name the message names.

    Returns:
        The identifiers in the order the case states them.

    Raises:
        ValueError: If the value is not a tuple, or an entry is not a non-blank string.
    """
    if type(value) is not tuple:
        raise ValueError(f"{field} is one tuple of identifiers")
    entries = cast(tuple[object, ...], value)
    identifiers: list[str] = []
    for entry in entries:
        identifiers.append(_text(entry, field=f"{field} entry"))
    return tuple(identifiers)


def _minutes(value: object, *, field: str) -> tuple[int, ...]:
    """Narrow one pin to a tuple of non-negative minute counts.

    Args:
        value: Candidate pin value.
        field: Field name the message names.

    Returns:
        The minute counts in the order the case states them.

    Raises:
        ValueError: If the value is not a tuple, or an entry is not a non-negative integer.
    """
    if type(value) is not tuple:
        raise ValueError(f"{field} is one tuple of minute counts")
    entries = cast(tuple[object, ...], value)
    minutes: list[int] = []
    for entry in entries:
        if not isinstance(entry, int) or isinstance(entry, bool) or entry < 0:
            raise ValueError(f"{field} holds non-negative integer minute counts")
        minutes.append(entry)
    return tuple(minutes)


def _edges(value: object, approved: set[str]) -> tuple[tuple[str, str], ...]:
    """Read the case's approved prerequisite edges as `(before, after)` identifier pairs.

    Args:
        value: The case's `prerequisite_edges` pin, in stored order.
        approved: Approved objective identifiers a closure entry must name.

    Returns:
        One pair per edge, in the case's stored order.

    Raises:
        ValueError: If the pin is not a tuple, an entry states no `before_objective_id` or
            `after_objective_id`, or an edge names an objective the case does not approve. The last
            case is a closure this fixture cannot express, so it is a setup defect.
    """
    if type(value) is not tuple:
        raise ValueError("a curriculum case states its prerequisite edges as one tuple")
    entries = cast(tuple[object, ...], value)
    edges: list[tuple[str, str]] = []
    for entry in entries:
        before = _text(_attribute(entry, "before_objective_id"), field="before_objective_id")
        after = _text(_attribute(entry, "after_objective_id"), field="after_objective_id")
        for objective_id in (before, after):
            if objective_id not in approved:
                raise ValueError(
                    f"the prerequisite edge {before} -> {after} names {objective_id}, which the "
                    "case does not approve, so this fixture cannot express its closure"
                )
        edges.append((before, after))
    return tuple(edges)


def _sources(value: object) -> frozenset[str]:
    """Read the exact snapshot identifiers a case pins as allowed sources.

    Args:
        value: The case's `source_versions` pin.

    Returns:
        The pinned snapshot identifiers.

    Raises:
        ValueError: If the pin is not a tuple, or an entry states no `source_id`.
    """
    if type(value) is not tuple:
        raise ValueError("a curriculum case pins its source versions as one tuple")
    entries = cast(tuple[object, ...], value)
    sources: set[str] = set()
    for entry in entries:
        sources.add(_text(_attribute(entry, "source_id"), field="source_id"))
    return frozenset(sources)


def _dependency_closure(pins: _CasePins) -> Mapping[str, tuple[str, ...]]:
    """Return the transitive prerequisite closure of every approved objective.

    Args:
        pins: Validated case pins whose edges are the approved precedence graph.

    Returns:
        Prerequisite objective identifiers per approved objective, each value sorted and excluding
        the key itself, so a reader can state precedence without re-deriving it.

    Raises:
        ValueError: If the edges hold a cycle, because no placement order exists for an objective
            that needs itself. A cycle is a fixture defect rather than a learner outcome.
    """
    direct: dict[str, set[str]] = {
        objective_id: set() for objective_id in pins.approved_objective_ids
    }
    for before, after in pins.prerequisite_edges:
        direct[after].add(before)
    closure: dict[str, tuple[str, ...]] = {}
    for objective_id in pins.approved_objective_ids:
        reachable = _reachable(direct, objective_id)
        if objective_id in reachable:
            raise ValueError(
                f"objective {objective_id} is its own prerequisite through a cycle, so no closure "
                "and no placement order exists"
            )
        closure[objective_id] = tuple(sorted(reachable))
    return MappingProxyType(closure)


def _reachable(direct: Mapping[str, set[str]], objective_id: str) -> frozenset[str]:
    """Return every objective reachable from one objective through approved edges.

    Args:
        direct: Direct prerequisite objectives per dependent objective.
        objective_id: Objective whose transitive prerequisites are wanted.

    Returns:
        The reachable objectives, including the objective itself when a cycle reaches back to it.
    """
    seen: set[str] = set()
    pending = list(direct[objective_id])
    while pending:
        current = pending.pop()
        if current in seen:
            continue
        seen.add(current)
        pending.extend(direct[current])
    return frozenset(seen)


def _effective_bound(partition: Partition, group_size: int) -> int:
    """Return the hand-over bound one arm may use.

    Args:
        partition: Arm being run.
        group_size: Requested grouped bound, from 1 to `MAX_GROUP_SIZE`.

    Returns:
        One for the whole arm's single synthetic group and the requested size for the grouped arm,
        so the comparison changes one thing at a time.

    Raises:
        ValueError: If the group size is not an integer inside the documented range. A wider batch
            would not be the bounded partition the card fixes, so it is refused rather than clamped.
    """
    if type(group_size) is not int or not 1 <= group_size <= MAX_GROUP_SIZE:
        raise ValueError(
            f"group_size must be an integer in 1..{MAX_GROUP_SIZE}; a wider batch would not be the "
            "bounded partition this benchmark compares"
        )
    if partition is Partition.WHOLE:
        return 1
    return group_size


def _declared_groups(
    partition: Partition,
    groups: Sequence[CurriculumGroup],
    pins: _CasePins,
) -> tuple[tuple[CurriculumGroup, ...], str | None, tuple[str, ...]]:
    """Resolve the declared partition into the groups this arm hands over.

    Args:
        partition: Arm being run; the whole arm synthesises one group and ignores `groups`.
        groups: Declared groups of the grouped arm, in any order.
        pins: Validated case pins naming the approved objective set.

    Returns:
        The groups in identifier order, a closed refusal reason or `None`, and the approved
        objectives no declared group holds — the partition hole a `missing_group` refusal names.

    Raises:
        ValueError: If a declared value is not a `CurriculumGroup`, or one group identifier is
            declared twice. Both are malformed declarations rather than refuseable drafts.
    """
    if partition is Partition.WHOLE:
        synthetic = CurriculumGroup(group_id=WHOLE_GROUP, objective_ids=pins.approved_objective_ids)
        return (synthetic,), None, ()
    approved = set(pins.approved_objective_ids)
    declared: list[CurriculumGroup] = []
    seen_groups: set[str] = set()
    for group in groups:
        if type(group) is not CurriculumGroup:
            raise ValueError("a grouped arm declares CurriculumGroup values only")
        if group.group_id in seen_groups:
            raise ValueError(
                f"group {group.group_id!r} is declared twice; a group identifier names one group "
                "in one run"
            )
        seen_groups.add(group.group_id)
        declared.append(group)
    declared.sort(key=lambda group: group.group_id)
    owner: dict[str, str] = {}
    for group in declared:
        for objective_id in group.objective_ids:
            if objective_id not in approved:
                return (), FOREIGN_OBJECTIVE, ()
            if objective_id in owner:
                return (), DUPLICATE_OBJECTIVE, ()
            owner[objective_id] = group.group_id
    hole = tuple(
        objective_id for objective_id in pins.approved_objective_ids if objective_id not in owner
    )
    if hole:
        return (), MISSING_GROUP, hole
    return tuple(declared), None, ()


def _batches(works: Sequence[_GroupWork], bound: int) -> tuple[tuple[_GroupWork, ...], ...]:
    """Split the allocated groups into the batches one arm hands its executor.

    Args:
        works: Groups in identifier order.
        bound: Most groups one batch may hold; at least one.

    Returns:
        Consecutive batches of at most `bound` groups, in identifier order.
    """
    return tuple(tuple(works[start : start + bound]) for start in range(0, len(works), bound))


def _require_answer(group: CurriculumGroup, proposal: object) -> None:
    """Prove a proposer answered the group it was handed.

    Args:
        group: Group handed over.
        proposal: Value the proposer returned.

    Raises:
        ValueError: If the answer is not a `GroupProposal`, or answers another group. Either case
            means the partition was not answered as declared, so filing it would label a draft with
            scope the caller never declared.
    """
    if type(proposal) is not GroupProposal:
        raise ValueError("a proposer answers one GroupProposal per declared group")
    if proposal.group != group:
        raise ValueError(
            f"a proposer answered group {proposal.group.group_id!r} but {group.group_id!r} was "
            "handed over"
        )


def _require_answers(
    works: Sequence[_GroupWork], answers: Sequence[GroupProposal]
) -> tuple[str, ...]:
    """Prove the executor answered only groups it was handed, and name the ones it left out.

    Args:
        works: Groups handed over in one call, in identifier order.
        answers: The executor's return value for that call.

    Returns:
        Identifiers of the groups the executor did not answer, in identifier order.

    Raises:
        ValueError: If the executor answered more groups than it was handed, answered a group it
            never proposed, or answered with another proposal than its own group produced. A missing
            answer is not an error: it is reported as incomplete scope.
    """
    if len(answers) > len(works):
        raise ValueError(f"the executor answered {len(answers)} groups but was handed {len(works)}")
    outstanding = list(works)
    for answer in answers:
        index = next(
            (
                position
                for position, work in enumerate(outstanding)
                if work.answered and work.answer == answer
            ),
            None,
        )
        if index is None:
            raise ValueError(
                "the executor answered a group it never proposed, or answered one with a proposal "
                "its group did not produce"
            )
        outstanding.pop(index)
    return tuple(work.group.group_id for work in outstanding)


def _merge(
    works: Sequence[_GroupWork], pins: _CasePins
) -> tuple[Mapping[str, CurriculumObjective], Mapping[str, CurriculumActivity], str | None]:
    """Reduce the answered proposals to stable-identifier maps and apply the case constraints.

    Proposals are read in declared group order, and each one's checks run in a fixed order —
    foreign objective, own-group scope, duplicate objective, foreign source, then its activities —
    so a refusal is reproducible and names the first answered group that broke a rule.

    Args:
        works: Every declared group of the run, answered or not.
        pins: Validated case pins naming the approved objectives, uncovered pins and sources.

    Returns:
        Objectives and activities keyed by their stable identifiers, and a closed refusal reason or
        `None`. A refused merge answers empty maps, because a refusal accepts nothing.

    Raises:
        ValueError: If an answered proposal declares objectives other than its own group's — naming
            one the group never declared, or omitting one it did — or if two answered activities
            share one canonical identifier. Neither is a curriculum outcome the closed vocabulary
            can state, so both are fixture defects.
    """
    approved = set(pins.approved_objective_ids)
    uncovered = set(pins.uncovered_objective_ids)
    objectives: dict[str, CurriculumObjective] = {}
    activities: dict[str, CurriculumActivity] = {}
    for work in works:
        if not work.answered:
            continue
        proposal = work.answer
        if any(entry.objective.id not in approved for entry in proposal.objectives):
            return _EMPTY_OBJECTIVES, _EMPTY_ACTIVITIES, FOREIGN_OBJECTIVE
        declared = frozenset(entry.objective.id for entry in proposal.objectives)
        if declared != frozenset(work.group.objective_ids):
            raise ValueError(
                f"the proposal for group {work.group.group_id!r} declares objectives its group did "
                "not; an executor answers the group it was handed"
            )
        for entry in proposal.objectives:
            if entry.objective.id in objectives:
                return _EMPTY_OBJECTIVES, _EMPTY_ACTIVITIES, DUPLICATE_OBJECTIVE
            if any(source_id not in pins.pinned_source_ids for source_id in entry.source_ids):
                return _EMPTY_OBJECTIVES, _EMPTY_ACTIVITIES, FOREIGN_SOURCE
            objectives[entry.objective.id] = entry
        for activity in proposal.activities:
            if activity.activity_id in activities:
                raise ValueError(
                    f"two answered activities carry {activity.activity_id}; the corpus mints one "
                    "canonical activity identifier per activity"
                )
            if any(objective_id not in approved for objective_id in activity.objective_ids):
                return _EMPTY_OBJECTIVES, _EMPTY_ACTIVITIES, FOREIGN_OBJECTIVE
            if uncovered.intersection(activity.objective_ids):
                return _EMPTY_OBJECTIVES, _EMPTY_ACTIVITIES, DECLARED_UNCOVERED_OBJECTIVE
            activities[activity.activity_id] = activity
    return (
        MappingProxyType(objectives),
        MappingProxyType(activities),
        None,
    )


def _graph_refusal(activities: Mapping[str, CurriculumActivity]) -> str | None:
    """Return the closed reason the merged activity graph cannot be scheduled, or `None`.

    Args:
        activities: Merged activities keyed by stable identifier.

    Returns:
        `no_activity` when the merge answered nothing, `unknown_activity_dependency` when an
        activity depends on one the draft does not hold, or `None` when the graph is complete.
    """
    if not activities:
        return NO_ACTIVITY
    for activity_id in sorted(activities):
        for dependency in activities[activity_id].depends_on_ids:
            if dependency not in activities:
                return UNKNOWN_ACTIVITY_DEPENDENCY
    return None


def _place(
    pins: _CasePins,
    objectives: Mapping[str, CurriculumObjective],
    activities: Mapping[str, CurriculumActivity],
    *,
    plan_id: PlanId,
    input_versions: tuple[PlanInputVersion, ...],
    total_cap_minutes: int | None,
) -> SchedulingResult:
    """Hand the merged draft to the repository's deterministic scheduler.

    Keys are assigned in sorted stable-identifier order and every activity keeps the same priority,
    so the scheduler's own key tie-break decides placement and a group declaration order cannot
    reach the plan. No scheduler and no validation is added here: capacity, the total cap and
    prerequisite precedence are the engine's.

    Args:
        pins: Validated case pins holding the approved capacities.
        objectives: Merged objectives keyed by stable identifier.
        activities: Merged activities keyed by canonical identifier.
        plan_id: Plan identifier the caller supplied.
        input_versions: Frozen input versions the draft records.
        total_cap_minutes: Hard total ceiling, or `None`.

    Returns:
        The scheduler's plan, its schedule verdict, its deferrals and satisfied prerequisites.

    Raises:
        ContractValidationError: If the merged draft breaks a schedule invariant the harness could
            not detect earlier, for example a duplicate identifier.
    """
    objective_ids = tuple(sorted(objectives))
    activity_ids = tuple(sorted(activities))
    objective_keys = {
        objective_id: f"objective-{index}"
        for index, objective_id in enumerate(objective_ids, start=1)
    }
    activity_keys = {
        activity_id: f"activity-{index}" for index, activity_id in enumerate(activity_ids, start=1)
    }
    request = ScheduleRequest(
        plan_id=plan_id,
        plan_version=PLAN_VERSION,
        input_versions=input_versions,
        objectives=tuple(
            ObjectiveCandidate(
                key=objective_keys[objective_id],
                objective=objectives[objective_id].objective,
            )
            for objective_id in objective_ids
        ),
        activities=tuple(
            _candidate(activities[activity_id], objective_keys, activity_keys)
            for activity_id in activity_ids
        ),
        week_capacity_minutes=pins.weekly_capacity_minutes,
        total_cap_minutes=total_cap_minutes,
        prerequisites=tuple(
            ObjectivePrerequisite(
                objective_key=objective_keys[after], prerequisite_key=objective_keys[before]
            )
            for before, after in sorted(pins.prerequisite_edges)
        ),
    )
    return schedule_plan(request)


def _candidate(
    activity: CurriculumActivity,
    objective_keys: Mapping[str, str],
    activity_keys: Mapping[str, str],
) -> ActivityCandidate:
    """Bind one merged activity to its call-scoped keys.

    Args:
        activity: Merged activity, already validated against the case.
        objective_keys: Call-scoped key per stable objective identifier.
        activity_keys: Call-scoped key per canonical activity identifier.

    Returns:
        The scheduler candidate. Its rank is zero for every activity, so the key alone breaks a
        ready-set tie and the caller's declaration order cannot reach the plan.
    """
    return ActivityCandidate(
        key=activity_keys[activity.activity_id],
        id=activity.activity_id,
        title=activity.title,
        activity_type=activity.activity_type,
        objective_keys=tuple(
            sorted(objective_keys[objective_id] for objective_id in activity.objective_ids)
        ),
        minutes=activity.minutes,
        deliverable=activity.deliverable,
        rationale=activity.rationale,
        priority=0,
        depends_on_keys=tuple(
            sorted(activity_keys[dependency] for dependency in activity.depends_on_ids)
        ),
        parts=(),
    )


def _covered_objectives(plan: PlanVersion) -> tuple[str, ...]:
    """Return the objectives some scheduled activity of one plan advances.

    Args:
        plan: Draft plan the scheduler produced.

    Returns:
        The covered objective identifiers, sorted, so two arms are comparable without reading the
        plan week by week.
    """
    return tuple(
        sorted(
            {
                objective_id
                for week in plan.weeks
                for activity in week.activities
                for objective_id in activity.objective_ids
            }
        )
    )


def _limitations(
    pins: _CasePins, uncovered: tuple[str, ...], placed: SchedulingResult
) -> tuple[str, ...]:
    """Return the closed limitation labels one scheduling verdict produced.

    Args:
        pins: Validated case pins naming the declared-uncovered objectives.
        uncovered: Objectives the scheduler reported uncovered.
        placed: The scheduler's result, whose deferrals carry the typed reasons.

    Returns:
        The labels, sorted: `declared_uncovered` when an objective the case pins as uncovered is
        still uncovered, `capacity_shortfall` when a week could not hold an activity, and
        `total_cap_reached` when the plan's hard cap deferred one.
    """
    labels: set[str] = set()
    if set(pins.uncovered_objective_ids) & set(uncovered):
        labels.add(DECLARED_UNCOVERED)
    for deferred in placed.deferred_activities:
        if deferred.reason is DeferralReason.NO_CAPACITY:
            labels.add(CAPACITY_SHORTFALL)
        elif deferred.reason is DeferralReason.TOTAL_CAP_REACHED:
            labels.add(TOTAL_CAP_REACHED)
    return tuple(sorted(labels))


def _used_sources(objectives: Mapping[str, CurriculumObjective]) -> tuple[str, ...]:
    """Return the sorted union of the accepted pinned source identifiers.

    Args:
        objectives: Merged objectives whose source ids the merge accepted.

    Returns:
        The union, sorted, so two arms compare without reading each objective.
    """
    return tuple(
        sorted({source_id for entry in objectives.values() for source_id in entry.source_ids})
    )


def _row(
    pins: _CasePins,
    partition: Partition,
    draft: CurriculumDraft,
    timings: TimingRecord,
    *,
    complete: bool,
) -> ReportRow:
    """Build the one report row of one arm.

    Args:
        pins: Validated case pins the row files under.
        partition: Arm the row belongs to, which also selects the strategy label.
        draft: Draft the arm produced.
        timings: The arm's own measured phases.
        complete: Whether the scheduler reported the delivered plan complete.

    Returns:
        The row, scripted, unmeasured, buffered and carrying unknown usage, so it has no slot for a
        prompt, an excerpt, a locator, a URL or a credential.
    """
    return ReportRow(
        case_id=pins.case_id,
        case_version=pins.case_version,
        variant=partition.value,
        strategy=_strategy(partition),
        transport=BUFFERED,
        outcome=_outcome(draft, complete=complete),
        scripted=True,
        timings=timings,
        sample_index=0,
        live_disposition=UNMEASURED,
        unmeasured_reason=SCRIPTED_REASON,
        usage=UsageRecord(),
        counts=CountRecord(),
        notes="",
    )


def _outcome(draft: CurriculumDraft, *, complete: bool) -> Outcome:
    """Return the report outcome of one arm.

    Args:
        draft: Draft the arm produced.
        complete: Whether the scheduler reported the delivered plan complete.

    Returns:
        `failed` when the draft delivered no curriculum, `partial` when it delivered one the
        scheduler reported incomplete, and `complete` otherwise. A drafted curriculum is never
        reported as more complete than the scheduler's own verdict.
    """
    if not draft.delivered:
        return "failed"
    if not complete:
        return "partial"
    return COMPLETE


def _strategy(partition: Partition) -> Strategy:
    """Return the report strategy label of one arm.

    Args:
        partition: Arm being reported.

    Returns:
        `serial` for the whole arm and `two_task` for the bounded multi-part arm: the report's
        closed vocabulary names the two-task split of one input, which is what a bounded pair of
        objective groups is. The arm's own name stays in the row's `variant` field, and the label
        names a run shape rather than a measured speed-up.
    """
    if partition is Partition.WHOLE:
        return "serial"
    return "two_task"


def _require_label(value: str, *, field: str) -> None:
    """Refuse a label that could carry text where an identifier belongs.

    Args:
        value: Candidate case or group label.
        field: Field name the message names.

    Raises:
        ValueError: If the value is empty, longer than `_LABEL_MAX_LENGTH`, or is not a lowercase
            alphanumeric label with `._-` separators.
    """
    if len(value) > _LABEL_MAX_LENGTH or _LABEL.fullmatch(value) is None:
        raise ValueError(
            f"{field} must be a lowercase label of at most {_LABEL_MAX_LENGTH} characters"
        )


def _require_sorted_ids(
    identifiers: tuple[str, ...], allowed: set[str] | None, *, field: str
) -> None:
    """Refuse an identifier list that is unsorted, repeats, or leaves its allowed set.

    Args:
        identifiers: Candidate identifier list.
        allowed: Identifiers the list may name, or `None` when any non-blank identifier is allowed.
        field: Field name the message names.

    Raises:
        ValueError: If the value is not a tuple of non-blank strings, the list is unsorted, an
            identifier repeats, or an identifier is outside the allowed set.
    """
    if type(identifiers) is not tuple:
        raise ValueError(f"{field} is one tuple of identifiers")
    for identifier in identifiers:
        if not identifier.strip():
            raise ValueError(f"{field} names non-blank identifiers")
        if allowed is not None and identifier not in allowed:
            raise ValueError(f"{field} names {identifier}, which the case does not approve")
    if tuple(sorted(identifiers)) != identifiers:
        raise ValueError(f"{field} is sorted, so two drafts compare without reordering")
    if len(set(identifiers)) != len(identifiers):
        raise ValueError(f"{field} names each identifier once")


def _require_closure(closure: Mapping[str, tuple[str, ...]], approved: tuple[str, ...]) -> None:
    """Refuse a prerequisite closure that does not cover exactly the approved objectives.

    Args:
        closure: Candidate transitive closure.
        approved: Approved objective identifiers.

    Raises:
        ValueError: If the mapping does not key exactly the approved objectives, or a value is
            unsorted, repeats, names an unapproved objective, or names its own key.
    """
    if set(closure) != set(approved):
        raise ValueError(
            "a dependency closure states the transitive prerequisites of every approved objective, "
            "and of nothing else"
        )
    for objective_id, prerequisites in closure.items():
        _require_sorted_ids(prerequisites, set(approved), field=f"closure[{objective_id}]")
        if objective_id in prerequisites:
            raise ValueError(
                f"closure[{objective_id}] names its own objective; precedence excludes the key"
            )


#: No objective was merged: a refusal or an unanswered group leaves the draft with no scope.
_EMPTY_OBJECTIVES: Final[Mapping[str, CurriculumObjective]] = MappingProxyType({})

#: No activity was merged, for the same reason: the draft holds no work to schedule.
_EMPTY_ACTIVITIES: Final[Mapping[str, CurriculumActivity]] = MappingProxyType({})
