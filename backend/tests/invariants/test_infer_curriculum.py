"""Invariant tests for the whole-versus-partitioned curriculum draft benchmark.

`roleward/dev/inference_curriculum.py` is developer tooling that compares two arrangements of one
curriculum draft over approved objectives — one whole proposal, and one bounded proposal per
declared objective group merged before scheduling — and hands the merged draft to the repository's
own deterministic scheduler and export projector. These tests run it against the frozen
`learning-curriculum-001` v1 case and the objective records of the `i2-i4` corpus, and they are
entirely offline: the suite's autouse network guard stays in force, every objective, activity,
capacity and source is a synthetic fixture, and no test reads a credential, a provider or a source
passage.

What the seventeen tests prove, and why each one matters:

* **The arrangement changes nothing but the grouping.** Both arms deliver the same weeks, activity
  and objective identifiers and the same document hash; only the peak group differs.
* **The merge is by stable identifier.** Shuffled groups and reversed activity declarations produce
  the identical draft, document and report, so no declaration order can decide a plan.
* **The closed refusals hold.** A duplicate objective, an objective or source the case never
  approved, an activity on a declared-uncovered objective and an activity dependency the draft
  cannot resolve are each refused with one closed reason and no curriculum.
* **A scope hole is never a curriculum.** An unanswered declared group reports incomplete scope, and
  a proposed activity set with no resolvable graph refuses rather than projecting an empty plan.
* **The engine keeps the budget.** Every week stays inside its capacity, a total cap defers an
  activity instead of overbooking, and a capacity shortfall leaves an objective honestly uncovered.
* **Precedence is the case's.** A dependent objective's first week is never earlier than its
  prerequisite's last week, and the plan order matches the recorded closure.
* **Scope and sources are the case's.** Only the pinned source versions are accepted, and the
  document carries the eight sections and three appendices with a truthful content hash.
* **The document is anonymous.** It carries the anonymised master prompt and no URL, handle, email,
  locator or passage excerpt.
* **The report row is scripted and empty of content.** One row per arm, scripted, unmeasured,
  buffered, unknown usage, no time to first delta and no text.
* **The boundary is static.** Neither file imports a transport, provider, API, CLI or `uuid`, and
  the session network guard is still registered.
"""

from __future__ import annotations

import ast
import json
import re
from collections.abc import Mapping, Sequence
from functools import lru_cache
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING, Final, cast

import pytest

from roleward.dev.fixtures import DEFAULT_EVALUATIONS_ROOT
from roleward.dev.inference_curriculum import (
    MAX_GROUP_SIZE,
    SCRIPTED_REASON,
    WHOLE_GROUP,
    CurriculumActivity,
    CurriculumBenchmark,
    CurriculumGroup,
    CurriculumObjective,
    Execute,
    GroupProposal,
    GroupWork,
    Partition,
    run_curriculum_benchmark,
    run_groups,
)
from roleward.dev.inference_report import (
    UNMEASURED,
    CountRecord,
    PhaseTimer,
    ReportRow,
    UsageRecord,
    report_document,
)
from roleward.engine.contracts.base import content_hash_of
from roleward.engine.contracts.planning import (
    LearningObjective,
    PlanAppendix,
    PlanInputKind,
    PlanInputVersion,
    PlanSection,
    require_canonical_appendices,
    require_canonical_sections,
)

if TYPE_CHECKING:
    # Pyright resolves a first-party module from the repository root, while pytest puts `backend/`
    # on its import path and loads the same file as `tests.invariants...`. The runtime branch below
    # is the one pytest uses; this branch only gives the checker the fixture module's types.
    from backend.tests.invariants.inference_learning_fixtures import (
        LearningCase,
        load_learning_cases,
    )
else:
    from tests.invariants.inference_learning_fixtures import LearningCase, load_learning_cases

#: Backend root, resolved from this file so no working directory is assumed.
BACKEND_ROOT: Final[Path] = Path(__file__).resolve().parents[2]

#: The developer module under test, read by the import scan.
MODULE_PATH: Final[Path] = BACKEND_ROOT / "roleward" / "dev" / "inference_curriculum.py"

#: This test module, read by the same scan so its own imports are proved offline.
TEST_PATH: Final[Path] = Path(__file__).resolve()

#: The session network guard, read as text so this module never imports `socket` itself.
CONFTEST_PATH: Final[Path] = Path(__file__).resolve().parents[1] / "conftest.py"

#: Module prefixes neither file may import: a transport, a provider, an API, a CLI or a UUID source.
FORBIDDEN_IMPORT_PREFIXES: Final[tuple[str, ...]] = (
    "uuid",
    "socket",
    "ssl",
    "http",
    "urllib",
    "httpx",
    "requests",
    "aiohttp",
    "openai",
    "anthropic",
    "roleward.adapters",
    "roleward.api",
    "roleward.ports",
    "roleward.dev.cli",
    "roleward.dev.benchmark_inference",
    "roleward.dev.live",
)

#: The reviewed evaluations root the fixture loader and the corpus reader share.
EVALUATIONS_ROOT: Final[Path] = DEFAULT_EVALUATIONS_ROOT

#: The frozen scenario every learning case reads.
SCENARIO_ID: Final[str] = "i2-i4"

#: The frozen corpus this module reads objective and activity records from.
CORPUS_PATH: Final[Path] = EVALUATIONS_ROOT / "scenarios" / SCENARIO_ID / "corpus.json"

#: The one case this harness reads; the registry pins it at version 1.
CURRICULUM_CASE: Final[str] = "learning-curriculum-001"

#: The caller-supplied plan identifier, so the harness mints none.
PLAN_ID: Final[str] = "plan:0192c0de-9000-7000-8000-000000000001"

#: The frozen planning input version the draft records.
INPUT_VERSIONS: Final[tuple[PlanInputVersion, ...]] = (
    PlanInputVersion(kind=PlanInputKind.CONSTRAINTS, version=1),
)

#: The four approved objectives of the case, in the case's own stored order.
RETRY: Final[str] = "objective:api-reliability-under-retry"
IDEMPOTENCY: Final[str] = "objective:request-idempotency"
DEPENDENCY_INJECTION: Final[str] = "objective:dependency-injection-lifetime-safety"
LEASE: Final[str] = "objective:distributed-lease-safety"

#: Approved objectives, in the order the case stores them.
APPROVED: Final[tuple[str, ...]] = (RETRY, IDEMPOTENCY, DEPENDENCY_INJECTION, LEASE)

#: Objectives the corpus holds but the case never approves.
FOREIGN_OBJECTIVE: Final[str] = "objective:cuda-kernel-launch-indexing"

#: A snapshot identifier the corpus holds but the case never pins for its objectives.
FOREIGN_SOURCE: Final[str] = "source:0192c0de-1000-7000-8000-000000000999"

#: The two declared groups of the standard run: two approved pairs, which bound one batch of two.
API_GROUPS: Final[tuple[CurriculumGroup, ...]] = (
    CurriculumGroup(group_id="g-api", objective_ids=(RETRY, IDEMPOTENCY)),
    CurriculumGroup(group_id="g-runtime", objective_ids=(DEPENDENCY_INJECTION, LEASE)),
)

#: Minutes each covered activity costs in the standard run.
STANDARD_MINUTES: Final[Mapping[str, int]] = MappingProxyType(
    {RETRY: 300, IDEMPOTENCY: 300, DEPENDENCY_INJECTION: 120}
)

#: A phrase only a source passage of the corpus carries, which no draft or document may repeat.
EXCERPT_MARKER: Final[str] = "one synchronized burst instead of a spread of attempts"

#: Identity shapes a document must never carry: an email, a handle, a learner name and a URL.
IDENTITY_MARKERS: Final[tuple[str, ...]] = (
    "@",
    "learner-001",
    "candidate",
    "://",
    "www.",
    "span:",
    "0:88",
)

#: The report row's closed field set: no field exists for a prompt, an excerpt or a credential.
ROW_KEYS: Final[frozenset[str]] = frozenset(
    {
        "case_id",
        "case_version",
        "counts",
        "live_disposition",
        "notes",
        "outcome",
        "sample_index",
        "scripted",
        "strategy",
        "timings",
        "transport",
        "unmeasured_reason",
        "usage",
        "variant",
    }
)

#: An email address shape, matched against the rendered document.
EMAIL_PATTERN: Final[re.Pattern[str]] = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")

#: Closed credential shapes the offline module may never read or state.
CREDENTIAL_MARKERS: Final[tuple[str, ...]] = (
    "sk-",
    "api_key",
    "apikey",
    "bearer",
    "authorization:",
    "password",
    "secret",
)


class FakeClock:
    """Monotonic nanosecond clock that advances one millisecond per reading.

    It is a plain class rather than a frozen dataclass because a clock advances: every reading
    mutates both the current value and the read count, which a frozen value could not do.

    Attributes:
        reads: How many times a timer read the clock, so a test can prove the timing seam is the
            injected clock and not a wall clock.
    """

    def __init__(self, step_nanos: int = 1_000_000) -> None:
        """Start at zero and advance by `step_nanos` on every reading.

        Args:
            step_nanos: Nanoseconds added per reading; one millisecond by default.
        """
        self._step = step_nanos
        self._reading = 0
        self.reads = 0

    def __call__(self) -> int:
        """Return the next reading.

        Returns:
            The clock reading after advancing by one step, so every phase is at least one
            millisecond long and two runs over the same call sequence agree exactly.
        """
        self.reads += 1
        self._reading += self._step
        return self._reading


class _Proposer:
    """Fixture proposer answering each declared group from the corpus' frozen records.

    Attributes:
        groups: Every group the run handed over, in hand-over order, so a test can prove which
            partition was proposed and which objectives the whole arm synthesised.
    """

    def __init__(
        self,
        objectives: Mapping[str, CurriculumObjective],
        activities: Mapping[str, CurriculumActivity],
        *,
        reverse: bool = False,
    ) -> None:
        """Bind the records one arm proposes.

        Args:
            objectives: Proposal objectives keyed by stable identifier.
            activities: Activities keyed by the objective each one advances.
            reverse: Declare each group's activities in reverse order, so a test can prove that
                declaration order reaches neither the merge nor the plan.
        """
        self._objectives = objectives
        self._activities = activities
        self._reverse = reverse
        self.groups: list[CurriculumGroup] = []

    def __call__(self, group: CurriculumGroup) -> GroupProposal:
        """Answer one declared group with its objective records and their activities.

        Args:
            group: Group the harness handed over.

        Returns:
            The group's proposal; a group naming an objective this proposer does not hold is
            answered with the objectives it can answer, which is what the foreign-id tests need.
        """
        self.groups.append(group)
        answered = tuple(
            objective_id for objective_id in group.objective_ids if objective_id in self._objectives
        )
        activities = tuple(
            self._activities[objective_id]
            for objective_id in answered
            if objective_id in self._activities
        )
        return GroupProposal(
            group=group,
            objectives=tuple(self._objectives[objective_id] for objective_id in answered),
            activities=tuple(reversed(activities)) if self._reverse else activities,
        )


class _RecordingExecutor:
    """Executor that answers every handed group and records each batch size."""

    def __init__(self) -> None:
        """Start with no observed batch."""
        self.sizes: list[int] = []

    def __call__(self, work: Sequence[GroupWork]) -> Sequence[GroupProposal]:
        """Propose every handed group, in hand-over order, and record how many were handed over.

        Args:
            work: Groups the harness handed over in one call.

        Returns:
            One proposal per group, in the same order.
        """
        self.sizes.append(len(work))
        return tuple(item() for item in work)


def _drop_last_group(work: Sequence[GroupWork]) -> Sequence[GroupProposal]:
    """Answer every handed group but the last, so one declared group stays unanswered.

    Args:
        work: Groups the harness handed over in one call.

    Returns:
        The proposals of the groups before the last one, which is the scope hole the test needs.
    """
    return tuple(item() for item in work[:-1])


@lru_cache(maxsize=1)
def _corpus() -> Mapping[str, object]:
    """Load the frozen objective corpus once.

    Returns:
        The parsed `i2-i4` corpus document.
    """
    return _object(json.loads(CORPUS_PATH.read_text(encoding="utf-8")), "corpus")


@lru_cache(maxsize=1)
def _pack_entries() -> Mapping[str, tuple[Mapping[str, object], Mapping[str, object]]]:
    """Index the corpus packs by the objective each one targets.

    Returns:
        Each pack record paired with its objective record, keyed by the objective identifier.
    """
    entries: dict[str, tuple[Mapping[str, object], Mapping[str, object]]] = {}
    for position, entry in enumerate(_array(_corpus()["packs"], "corpus.packs")):
        where = f"corpus.packs[{position}]"
        record = _object(entry, where)
        objective = _object(record["objective"], f"{where}.objective")
        entries[_text(objective["id"], f"{where}.objective.id")] = (
            _object(record["pack"], f"{where}.pack"),
            objective,
        )
    return MappingProxyType(entries)


@lru_cache(maxsize=1)
def _corpus_objectives() -> Mapping[str, CurriculumObjective]:
    """Build one proposal objective per corpus pack, from the frozen records.

    Returns:
        `CurriculumObjective` values keyed by the objective identifier, each carrying the pack's own
        selected snapshot identifiers.
    """
    objectives: dict[str, CurriculumObjective] = {}
    for objective_id, (pack, record) in _pack_entries().items():
        objectives[objective_id] = CurriculumObjective(
            objective=_learning_objective(objective_id, record),
            source_ids=_texts(pack["selected_snapshot_ids"], "selected_snapshot_ids"),
        )
    return MappingProxyType(objectives)


def _activity_id(objective_id: str) -> str:
    """Return the canonical activity identifier the corpus carries for one objective.

    Args:
        objective_id: Objective whose pack names the activity.

    Returns:
        The `activity:<uuid7>` identifier, so no identifier is minted by the fixture either.
    """
    pack, _objective = _pack_entries()[objective_id]
    return _text(pack["activity_id"], "activity_id")


def _activity(
    objective_id: str, minutes: int, *, depends_on: tuple[str, ...] = ()
) -> CurriculumActivity:
    """Build the fixture activity of one approved objective.

    Args:
        objective_id: Objective the activity advances.
        minutes: Effort the activity costs against the approved budget.
        depends_on: Canonical activity identifiers that must finish first.

    Returns:
        The activity, keyed by the corpus' own activity identifier.
    """
    slug = objective_id.removeprefix("objective:").replace("-", " ")
    return CurriculumActivity(
        activity_id=_activity_id(objective_id),
        title=f"Deliver the {slug} exercise",
        objective_ids=(objective_id,),
        minutes=minutes,
        deliverable=f"A reviewed artefact that demonstrates {objective_id}.",
        rationale="The objective is essential, so its activity is proposed before optional work.",
        depends_on_ids=depends_on,
    )


def _standard_proposer(
    *,
    minutes: Mapping[str, int] | None = None,
    reverse: bool = False,
    extra: Sequence[CurriculumActivity] = (),
    replace_source: tuple[str, str] | None = None,
) -> _Proposer:
    """Build the proposer of the standard run: three covered activities over four objectives.

    Args:
        minutes: Effort per covered objective, or `None` for the standard chart.
        reverse: Declare each group's activities in reverse order.
        extra: Additional activities to propose, for example one the case forbids.
        replace_source: Objective and source identifier that replaces that objective's pinned
            sources, so a test can propose a source the case never pinned.

    Returns:
        The proposer both arms of the standard comparison share.
    """
    chart = STANDARD_MINUTES if minutes is None else minutes
    corpus = _corpus_objectives()
    objectives: dict[str, CurriculumObjective] = {}
    for objective_id in APPROVED:
        entry = corpus[objective_id]
        if replace_source is not None and replace_source[0] == objective_id:
            entry = CurriculumObjective(objective=entry.objective, source_ids=(replace_source[1],))
        objectives[objective_id] = entry
    activities: dict[str, CurriculumActivity] = {}
    for objective_id, cost in chart.items():
        depends_on = (_activity_id(RETRY),) if objective_id == IDEMPOTENCY else ()
        activities[objective_id] = _activity(objective_id, cost, depends_on=depends_on)
    for activity in extra:
        activities[activity.objective_ids[0]] = activity
    return _Proposer(objectives, activities, reverse=reverse)


def _run(
    *,
    partition: Partition,
    proposer: _Proposer | None = None,
    groups: Sequence[CurriculumGroup] = API_GROUPS,
    execute: Execute = run_groups,
    total_cap_minutes: int | None = None,
    group_size: int = MAX_GROUP_SIZE,
    case: LearningCase | None = None,
) -> CurriculumBenchmark:
    """Run one arm with a fresh fake clock behind the arm's timer.

    Args:
        partition: Which arm to run.
        proposer: Fixture proposer the arm drives, or the standard one.
        groups: Declared groups the grouped arm receives.
        execute: Executor driving the hand-over batches.
        total_cap_minutes: Hard total ceiling, or `None`.
        group_size: Requested grouped batch bound.
        case: Case to replay, or the frozen curriculum case.

    Returns:
        The arm's benchmark.
    """
    return run_curriculum_benchmark(
        _case() if case is None else case,
        partition=partition,
        groups=groups,
        propose=_standard_proposer() if proposer is None else proposer,
        execute=execute,
        timer=lambda: PhaseTimer(FakeClock()),
        plan_id=PLAN_ID,
        input_versions=INPUT_VERSIONS,
        total_cap_minutes=total_cap_minutes,
        group_size=group_size,
    )


@lru_cache(maxsize=1)
def _case() -> LearningCase:
    """Return the frozen curriculum case at version 1.

    Returns:
        The case carrying its pinned expectation.

    Raises:
        AssertionError: If the registry holds no such case, because an experiment must then be
            re-pinned rather than silently measuring another input.
    """
    for case in load_learning_cases(EVALUATIONS_ROOT):
        if case.case_id == CURRICULUM_CASE and case.version == 1:
            return case
    raise AssertionError(f"{CURRICULUM_CASE} v1 is not in the frozen learning registry")


def _signature(bench: CurriculumBenchmark) -> tuple[object, ...]:
    """Reduce one arm to the facts two partitions must share.

    Args:
        bench: Arm to reduce.

    Returns:
        Case identity, scope, closure, sources, limitations, plan placement and document hash. The
        partition is deliberately absent: it is the one thing that may differ between the arms.

    Raises:
        AssertionError: If the arm delivered no plan, so no placement can be compared.
    """
    draft = bench.draft
    plan = draft.plan
    assert plan is not None, "the standard run delivers a curriculum"
    document = draft.document
    assert document is not None, "a delivered draft carries its document"
    return (
        draft.case_id,
        draft.case_version,
        draft.approved_objective_ids,
        draft.covered_objective_ids,
        draft.uncovered_objective_ids,
        draft.missing_objective_ids,
        draft.missing_group_ids,
        tuple(sorted(draft.dependency_closure.items())),
        draft.used_source_ids,
        draft.limitations,
        draft.refused_reason,
        plan.id,
        plan.version,
        plan.objective_ids,
        tuple(
            (week.week, tuple(activity.id for activity in week.activities)) for week in plan.weeks
        ),
        document.content_hash,
    )


def _week_minutes(bench: CurriculumBenchmark) -> list[int]:
    """Return the exact scheduled minutes of every week of one arm's plan.

    Args:
        bench: Arm whose plan is read.

    Returns:
        Scheduled minutes per week, in week order.

    Raises:
        AssertionError: If the arm delivered no plan.
    """
    plan = bench.draft.plan
    assert plan is not None, "the standard run delivers a curriculum"
    return [sum(activity.minutes for activity in week.activities) for week in plan.weeks]


def _weeks_of(bench: CurriculumBenchmark, activity_id: str) -> list[int]:
    """Return the weeks one activity occupies in one arm's plan.

    Args:
        bench: Arm whose plan is read.
        activity_id: Canonical activity identifier to locate.

    Returns:
        The weeks the activity is scheduled in, in week order.

    Raises:
        AssertionError: If the arm delivered no plan, or the plan does not schedule the activity.
    """
    plan = bench.draft.plan
    assert plan is not None, "the standard run delivers a curriculum"
    weeks = [
        week.week
        for week in plan.weeks
        for activity in week.activities
        if activity.id == activity_id
    ]
    assert weeks, f"{activity_id} is not scheduled in this plan"
    return weeks


def _learning_objective(objective_id: str, record: Mapping[str, object]) -> LearningObjective:
    """Build one `LearningObjective` from a corpus objective record.

    Args:
        objective_id: Objective identifier the record states.
        record: Corpus objective record.

    Returns:
        The frozen objective contract value.
    """
    depth = record.get("depth")
    return LearningObjective(
        id=objective_id,
        target_id=_text(record["target_id"], "objective.target_id"),
        observable_action=_text(record["observable_action"], "objective.observable_action"),
        depth=None if depth is None else _text(depth, "objective.depth"),
        essential=_flag(record["essential"], "objective.essential"),
        evidence_criteria=_texts(record["evidence_criteria"], "objective.evidence_criteria"),
        version=_integer(record["version"], "objective.version"),
    )


def _object(value: object, where: str) -> Mapping[str, object]:
    """Narrow one JSON value to an object.

    Args:
        value: Candidate value.
        where: Location the assertion message names.

    Returns:
        The value as a mapping.
    """
    assert isinstance(value, dict), f"{where} must be an object"
    return cast("Mapping[str, object]", value)


def _array(value: object, where: str) -> list[object]:
    """Narrow one JSON value to an array.

    Args:
        value: Candidate value.
        where: Location the assertion message names.

    Returns:
        The value as a list.
    """
    assert isinstance(value, list), f"{where} must be an array"
    return cast("list[object]", value)


def _text(value: object, where: str) -> str:
    """Narrow one JSON value to a string.

    Args:
        value: Candidate value.
        where: Location the assertion message names.

    Returns:
        The value as a string.
    """
    assert isinstance(value, str), f"{where} must be a string"
    return value


def _texts(value: object, where: str) -> tuple[str, ...]:
    """Narrow one JSON value to a tuple of strings.

    Args:
        value: Candidate value.
        where: Location the assertion message names.

    Returns:
        The values as a tuple of strings.
    """
    return tuple(_text(item, f"{where} entry") for item in _array(value, where))


def _integer(value: object, where: str) -> int:
    """Narrow one JSON value to an integer.

    Args:
        value: Candidate value.
        where: Location the assertion message names.

    Returns:
        The value as an integer.
    """
    assert isinstance(value, int) and not isinstance(value, bool), f"{where} must be an integer"
    return value


def _flag(value: object, where: str) -> bool:
    """Narrow one JSON value to a boolean.

    Args:
        value: Candidate value.
        where: Location the assertion message names.

    Returns:
        The value as a boolean.
    """
    assert isinstance(value, bool), f"{where} must be a boolean"
    return value


def _imported_modules(path: Path) -> frozenset[str]:
    """Collect every module name one Python file imports.

    Args:
        path: File to parse; never imported or executed, only read.

    Returns:
        Absolute module names of `import` and `from ... import` statements.
    """
    tree = ast.parse(path.read_text(encoding="utf-8"))
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module)
    return frozenset(modules)


def test_the_whole_and_grouped_arms_project_the_same_draft() -> None:
    """Both partitions deliver the same objectives, weeks and document; only the peak differs."""
    whole_proposer = _standard_proposer()
    grouped_proposer = _standard_proposer()
    whole = _run(partition=Partition.WHOLE, proposer=whole_proposer)
    grouped = _run(partition=Partition.GROUPED, proposer=grouped_proposer)

    assert _signature(whole) == _signature(grouped)
    whole_plan = whole.draft.plan
    grouped_plan = grouped.draft.plan
    assert whole_plan is not None and grouped_plan is not None
    assert whole_plan.objective_ids == grouped_plan.objective_ids
    assert whole.draft.document is not None and grouped.draft.document is not None
    assert whole.draft.document.content_hash == grouped.draft.document.content_hash
    assert whole.peak_outstanding == 1
    assert grouped.peak_outstanding == MAX_GROUP_SIZE
    # The whole arm synthesises its own group over the approved set; the grouped arm does not.
    assert [group.group_id for group in whole_proposer.groups] == [WHOLE_GROUP]
    assert whole_proposer.groups[0].objective_ids == _case().approved_objective_ids
    assert [group.group_id for group in grouped_proposer.groups] == ["g-api", "g-runtime"]
    assert whole.partition is Partition.WHOLE
    assert grouped.partition is Partition.GROUPED


def test_groups_merge_by_stable_objective_ids_regardless_of_declaration_order() -> None:
    """A shuffled group list and reversed activity declarations produce the same draft."""
    straight = _run(partition=Partition.GROUPED, proposer=_standard_proposer())
    shuffled = _run(
        partition=Partition.GROUPED,
        proposer=_standard_proposer(reverse=True),
        groups=tuple(reversed(API_GROUPS)),
    )

    assert _signature(straight) == _signature(shuffled)
    assert straight.draft == shuffled.draft
    assert straight.draft.document == shuffled.draft.document
    assert report_document(straight.rows) == report_document(shuffled.rows)


def test_a_duplicate_or_foreign_objective_is_refused() -> None:
    """A repeated objective and an objective the case never approved are both refused."""
    duplicates = (
        CurriculumGroup(group_id="g-api", objective_ids=(RETRY, IDEMPOTENCY)),
        CurriculumGroup(group_id="g-repeat", objective_ids=(RETRY, DEPENDENCY_INJECTION, LEASE)),
    )
    duplicate = _run(partition=Partition.GROUPED, groups=duplicates)

    assert duplicate.draft.refused_reason == "duplicate_objective"
    assert duplicate.draft.plan is None
    assert duplicate.draft.document is None
    assert duplicate.draft.delivered is False
    assert duplicate.rows[0].outcome == "failed"

    foreign_group = _run(
        partition=Partition.GROUPED,
        groups=(
            *API_GROUPS,
            CurriculumGroup(group_id="g-cuda", objective_ids=(FOREIGN_OBJECTIVE,)),
        ),
    )

    assert foreign_group.draft.refused_reason == "foreign_objective"
    assert foreign_group.draft.plan is None
    assert foreign_group.draft.document is None

    def foreign_record(group: CurriculumGroup) -> GroupProposal:
        """Answer one group with a corpus objective the case never approved."""
        return GroupProposal(
            group=group, objectives=(_corpus_objectives()[FOREIGN_OBJECTIVE],), activities=()
        )

    foreign_record_bench = run_curriculum_benchmark(
        _case(),
        partition=Partition.GROUPED,
        groups=API_GROUPS,
        propose=foreign_record,
        execute=run_groups,
        timer=lambda: PhaseTimer(FakeClock()),
        plan_id=PLAN_ID,
        input_versions=INPUT_VERSIONS,
    )

    assert foreign_record_bench.draft.refused_reason == "foreign_objective"
    assert foreign_record_bench.draft.plan is None
    assert foreign_record_bench.rows[0].outcome == "failed"


def test_a_missing_group_reports_incomplete_scope_without_a_curriculum() -> None:
    """A group the executor never answers is a scope hole, not a complete curriculum."""
    bench = _run(
        partition=Partition.GROUPED,
        proposer=_standard_proposer(),
        execute=_drop_last_group,
    )

    assert bench.draft.missing_group_ids == ("g-runtime",)
    assert bench.draft.missing_objective_ids == (DEPENDENCY_INJECTION, LEASE)
    assert bench.draft.refused_reason is None
    assert bench.draft.delivered is False
    assert bench.draft.plan is None
    assert bench.draft.document is None
    assert bench.draft.covered_objective_ids == ()
    assert bench.draft.uncovered_objective_ids == ()
    assert bench.rows[0].outcome == "failed"
    assert bench.peak_outstanding == MAX_GROUP_SIZE


def test_an_activity_for_a_declared_uncovered_objective_is_refused() -> None:
    """An activity advancing an objective the case pins uncovered refuses the whole draft."""
    bench = _run(
        partition=Partition.GROUPED,
        proposer=_standard_proposer(extra=(_activity(LEASE, 120),)),
    )

    assert bench.draft.refused_reason == "declared_uncovered_objective"
    assert bench.draft.plan is None
    assert bench.draft.document is None
    assert bench.draft.used_source_ids == ()
    assert bench.rows[0].outcome == "failed"


def test_a_draft_without_a_resolvable_activity_graph_is_refused() -> None:
    """An activity the draft cannot resolve, and a draft with no activity, are both refused."""
    dangling = _run(
        partition=Partition.GROUPED,
        proposer=_standard_proposer(
            extra=(
                CurriculumActivity(
                    activity_id=_activity_id(RETRY),
                    title="Deliver the retry exercise",
                    objective_ids=(RETRY,),
                    minutes=120,
                    deliverable="A reviewed retry policy.",
                    rationale="The objective is essential.",
                    depends_on_ids=(_activity_id(LEASE),),
                ),
            )
        ),
    )

    assert dangling.draft.refused_reason == "unknown_activity_dependency"
    assert dangling.draft.plan is None
    assert dangling.draft.document is None

    idle = _run(
        partition=Partition.WHOLE,
        proposer=_Proposer(_corpus_objectives(), MappingProxyType({})),
    )

    assert idle.draft.refused_reason == "no_activity"
    assert idle.draft.plan is None
    assert idle.draft.document is None
    assert idle.rows[0].outcome == "failed"


def test_each_scheduled_week_stays_within_its_capacity() -> None:
    """Every week holds no more than its declared minutes and the total is exact."""
    bench = _run(partition=Partition.GROUPED, proposer=_standard_proposer())
    plan = bench.draft.plan
    assert plan is not None

    loads = _week_minutes(bench)
    assert loads == [sum(activity.minutes for activity in week.activities) for week in plan.weeks]
    for load, capacity in zip(loads, plan.week_capacity_minutes, strict=True):
        assert load <= capacity
    assert sum(loads) == sum(STANDARD_MINUTES.values())
    assert sum(loads) <= sum(plan.week_capacity_minutes)
    assert bench.draft.covered_objective_ids == tuple(sorted(STANDARD_MINUTES))
    assert "total_cap_reached" not in bench.draft.limitations


def test_a_total_cap_defers_an_activity_rather_than_overbooking() -> None:
    """A hard total cap defers an activity and leaves its objective visibly uncovered."""
    bench = _run(
        partition=Partition.WHOLE,
        proposer=_standard_proposer(
            minutes={RETRY: 200, IDEMPOTENCY: 300, DEPENDENCY_INJECTION: 120}
        ),
        total_cap_minutes=400,
    )
    plan = bench.draft.plan
    assert plan is not None

    assert bench.draft.delivered is True
    assert "total_cap_reached" in bench.draft.limitations
    scheduled = [activity.id for week in plan.weeks for activity in week.activities]
    assert _activity_id(IDEMPOTENCY) not in scheduled
    assert plan.total_cap_minutes == 400
    assert sum(_week_minutes(bench)) <= 400
    assert bench.draft.uncovered_objective_ids == tuple(sorted((IDEMPOTENCY, LEASE)))
    assert bench.rows[0].outcome == "partial"


def test_a_prerequisite_is_scheduled_before_its_dependent() -> None:
    """Precedence follows the case's edges, whatever order the proposal declares them in."""
    bench = _run(
        partition=Partition.GROUPED,
        proposer=_standard_proposer(reverse=True),
        groups=tuple(reversed(API_GROUPS)),
    )
    plan = bench.draft.plan
    assert plan is not None

    assert bench.draft.dependency_closure[IDEMPOTENCY] == (RETRY,)
    assert bench.draft.dependency_closure[LEASE] == (RETRY, IDEMPOTENCY)
    assert bench.draft.dependency_closure[RETRY] == ()
    prerequisite = _weeks_of(bench, _activity_id(RETRY))
    dependent = _weeks_of(bench, _activity_id(IDEMPOTENCY))
    assert dependent[0] >= prerequisite[-1]

    order = [activity.id for week in plan.weeks for activity in week.activities]
    assert order.index(_activity_id(RETRY)) < order.index(_activity_id(IDEMPOTENCY))
    scheduled = [objective_id for objective_id in APPROVED if _activity_id(objective_id) in order]
    assert LEASE not in scheduled, "the case pins this objective uncovered, so it proposes nothing"
    for objective_id in scheduled:
        position = order.index(_activity_id(objective_id))
        for prerequisite_id in bench.draft.dependency_closure[objective_id]:
            if prerequisite_id not in scheduled:
                continue
            assert order.index(_activity_id(prerequisite_id)) < position


def test_a_capacity_shortfall_reports_an_uncovered_objective_honestly() -> None:
    """A week that cannot hold an activity leaves the objective uncovered, and says so."""
    bench = _run(
        partition=Partition.GROUPED,
        proposer=_standard_proposer(
            minutes={RETRY: 300, IDEMPOTENCY: 300, DEPENDENCY_INJECTION: 400}
        ),
    )
    document = bench.draft.document
    assert document is not None

    assert bench.draft.delivered is True
    assert "capacity_shortfall" in bench.draft.limitations
    assert DEPENDENCY_INJECTION in bench.draft.uncovered_objective_ids
    # The row carries the scheduler's own verdict: a delivered draft the scheduler reports
    # incomplete files as `partial`, never as `complete`.
    assert bench.rows[0].outcome == "partial"
    assert DEPENDENCY_INJECTION in document.markdown
    assert "not covered" in document.markdown
    # An omission is stated in words and minutes, never as a completion percentage or a readiness
    # judgement about the learner. `%%` opens a Mermaid comment line, so only a bare percentage
    # would be a claim about progress.
    for claim in ("readiness", "job-ready", "mastery of", "hiring probability"):
        assert claim not in document.markdown
    assert "%" not in document.markdown.replace("%%", "")


def test_only_the_pinned_source_versions_are_accepted() -> None:
    """The accepted sources are the case's own pins, and a foreign source is refused."""
    bench = _run(partition=Partition.GROUPED, proposer=_standard_proposer())
    pinned = tuple(sorted(source.source_id for source in _case().source_versions))

    assert bench.draft.used_source_ids == pinned
    assert len(bench.draft.used_source_ids) == len(set(bench.draft.used_source_ids))

    foreign = _run(
        partition=Partition.GROUPED,
        proposer=_standard_proposer(replace_source=(RETRY, FOREIGN_SOURCE)),
    )

    assert foreign.draft.refused_reason == "foreign_source"
    assert foreign.draft.used_source_ids == ()
    assert foreign.draft.plan is None
    assert foreign.draft.document is None


def test_the_projected_document_carries_the_eight_sections_and_three_appendices() -> None:
    """The document is the canonical eight-section projection with a truthful content hash."""
    case = _case()
    bench = _run(partition=Partition.WHOLE, proposer=_standard_proposer())
    document = bench.draft.document
    assert document is not None

    require_canonical_sections(document.sections)
    require_canonical_appendices(document.appendices)
    assert [entry.section.value for entry in document.sections] == list(case.section_names)
    assert [entry.appendix.value for entry in document.appendices] == list(case.appendix_names)
    assert tuple(entry.section for entry in document.sections) == tuple(PlanSection)
    assert PlanAppendix.BOOK_COMPANION in {entry.appendix for entry in document.appendices}
    assert PlanAppendix.MASTER_PROMPT in {entry.appendix for entry in document.appendices}
    assert document.content_hash == content_hash_of(document.markdown)
    assert document.plan_id == PLAN_ID
    assert document.plan_version == 1


def test_the_document_carries_the_anonymised_prompt_and_no_learner_identity() -> None:
    """The master prompt is present and nothing personal, locatable or quoted leaks into it."""
    bench = _run(partition=Partition.WHOLE, proposer=_standard_proposer())
    document = bench.draft.document
    assert document is not None

    master = next(
        entry for entry in document.appendices if entry.appendix is PlanAppendix.MASTER_PROMPT
    )
    assert "PROGRESS CHECKPOINT" in master.markdown
    assert "OBJECTIVES AND CRITERIA" in master.markdown
    for objective_id in APPROVED:
        assert objective_id in master.markdown

    assert EMAIL_PATTERN.search(document.markdown) is None
    for marker in IDENTITY_MARKERS:
        assert marker not in document.markdown
    assert EXCERPT_MARKER not in document.markdown


def test_the_scheduled_group_never_exceeds_its_bound() -> None:
    """A grouped executor sees bounded batches, the whole arm sees one group, and 3 is refused."""
    grouped_executor = _RecordingExecutor()
    grouped = _run(
        partition=Partition.GROUPED,
        proposer=_standard_proposer(),
        execute=grouped_executor,
    )

    assert grouped_executor.sizes
    assert max(grouped_executor.sizes) <= MAX_GROUP_SIZE
    assert sum(grouped_executor.sizes) == len(API_GROUPS)
    assert grouped.peak_outstanding == MAX_GROUP_SIZE

    whole_executor = _RecordingExecutor()
    whole = _run(
        partition=Partition.WHOLE,
        proposer=_standard_proposer(),
        execute=whole_executor,
    )

    assert whole_executor.sizes == [1]
    assert whole.peak_outstanding == 1

    with pytest.raises(ValueError, match="group_size"):
        _run(
            partition=Partition.GROUPED,
            proposer=_standard_proposer(),
            group_size=MAX_GROUP_SIZE + 1,
        )


def test_two_runs_produce_identical_drafts_and_rows() -> None:
    """Both arms are reproducible: two runs agree on every outcome tuple and every row."""
    outcomes: list[tuple[object, ...]] = []
    reports: list[str] = []
    for _run_index in range(2):
        for partition in Partition:
            bench = _run(partition=partition, proposer=_standard_proposer())
            outcomes.append(_signature(bench))
            reports.append(json.dumps(report_document(bench.rows), sort_keys=True))

    assert outcomes[0] == outcomes[2]
    assert outcomes[1] == outcomes[3]
    assert outcomes[0] == outcomes[1]
    # A row carries its own arm's variant and strategy label, so two runs of one arm are compared
    # run to run rather than across arms.
    assert reports[0] == reports[2]
    assert reports[1] == reports[3]
    assert reports[0] != reports[1]


def test_the_report_row_is_scripted_unmeasured_and_carries_no_text_or_url() -> None:
    """One row per arm, scripted and unmeasured, with no text, locator or credential in it."""
    bench = _run(partition=Partition.GROUPED, proposer=_standard_proposer())
    row = bench.rows[0]

    assert isinstance(row, ReportRow)
    assert row.case_id == CURRICULUM_CASE
    assert row.case_version == 1
    assert row.variant == Partition.GROUPED.value
    assert row.strategy == "two_task"
    assert row.transport == "buffered"
    assert row.scripted is True
    assert row.live_disposition == UNMEASURED
    assert row.unmeasured_reason == SCRIPTED_REASON
    assert row.sample_index == 0
    assert row.outcome == "partial"
    assert row.notes == ""
    assert set(row.to_dict()) == ROW_KEYS
    assert row.usage == UsageRecord()
    assert row.usage.spend_known is False
    assert row.counts == CountRecord()
    assert row.timings.request_to_first_delta is None
    assert row.timings.provider_completion is None
    assert row.timings.click_to_pending is None
    assert row.timings.click_to_ack is None
    assert row.timings.cold_probe is None
    for phase in ("queue", "validating", "commit", "click_to_rendered"):
        assert row.timings.durations()[phase] is not None
    assert _run(partition=Partition.WHOLE, proposer=_standard_proposer()).rows[0].strategy == (
        "serial"
    )

    serialised = json.dumps(report_document(bench.rows), ensure_ascii=False, sort_keys=True)
    for marker in (
        EXCERPT_MARKER,
        "Deliver the retry exercise",
        "evaluations/scenarios",
        "span:",
        "://",
        "www.",
        "@",
        *IDENTITY_MARKERS,
    ):
        assert marker not in serialised
    assert report_document(bench.rows)["document"] == "roleward.inference-report"


def test_the_module_and_suite_stay_offline() -> None:
    """Neither file imports a transport, provider or UUID source, and the guard stays registered."""
    module_imports = _imported_modules(MODULE_PATH)
    test_imports = _imported_modules(TEST_PATH)
    for imported in (module_imports, test_imports):
        assert not [name for name in imported if name.startswith(FORBIDDEN_IMPORT_PREFIXES)]
    assert not [name for name in module_imports if name.startswith("roleward.adapters")]
    assert "roleward.dev.inference_report" in module_imports
    assert "roleward.engine.runtime.planning" in module_imports
    assert "roleward.engine.runtime.plan_projection" in module_imports

    module_source = MODULE_PATH.read_text(encoding="utf-8").lower()
    for marker in CREDENTIAL_MARKERS:
        assert marker not in module_source
    guard_source = CONFTEST_PATH.read_text(encoding="utf-8")
    assert "def network_guard" in guard_source
    assert "autouse=True" in guard_source
    assert "NetworkAccessBlocked" in guard_source
