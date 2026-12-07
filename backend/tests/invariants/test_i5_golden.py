"""I5.12: the three golden engine journeys, driven through the one factory over one migrated file.

The goal layer's services were each proven on their own (I5.01–I5.08) and every model fixture the
repository ships serves one backend role scenario, so *"the contracts are not overfit to one goal"*
was an assertion nobody had measured. This module measures it three times — a role goal over an
analysed advert, a project goal over the reviewed project template, and a new-stack goal over the
reviewed new-stack template plus one learner-added target — and each journey runs the same stages
through `compose_i2_i4`'s facade over `migrated_db_path`:

```text
save_skill_profile -> set_goal (-> edit_goal_targets) -> derive_goal_gap -> derive_learning_path
-> generate_plan -> approve_plan -> prepare_source_pack -> materialise_lesson -> start_session
-> record_exposure -> submit_attempt -> assess_attempt -> derive_goal_gap (again)
-> get_progress + the US-14 report -> export_journey
```

Everything below the facade is the real thing: the real composition, the real goal, gap, path,
progress and planning services, the real SQLite stores, the committed reviewed seed, graph and goal
templates, and the committed `i2-i4` fixture research corpus. No store is faked, no service is
monkeypatched and no contract is bypassed. Only three decisions are the test's own, and all three
are stated here rather than hidden.

**What the test-local gateway substitutes.** `GoldenGateway` answers the three model tasks this
chain calls — `planner`, `lesson-materialiser` and `assessor` — with proposals built inside this
file from the scenario the journey runs. It is needed because the committed prompt tree is
backend-role only (finding F-I5-ASSETS-01, card L5.06): `planner/v1` records one response for one
advert, `lesson-materialiser/v1` pins `objective:api-idempotency` and one fixed body with fixed
claim offsets, and `assessor/v1` judges one rubric. The scripted adapter resolves one response per
exact key `(task, prompt_version, output_schema, call_index)`, and the planner's rendered request
carries
no goal identifier at all — it renders journey constraints, reviewed findings and the catalogue, and
never a goal version, a goal type or a template slug — so a per-goal proposal *cannot* be selected
there today. The substitute is therefore narrow: the proposals are authored here, but they take
exactly the path a provider's answer takes. Each is parsed by the operation's own strict output
model inside the gateway, and then the planner's gate (`validate_plan_proposal`), the lesson's pin
and citation validation, and the assessor's rubric, excerpt and claim rules run unchanged.
`test_a_proposal_naming_an_uncatalogued_target_fails_the_journey` proves an invalid proposal fails
the run instead of being committed.

What this does **not** prove: that the committed prompt assets serve a project or a new-stack goal —
they do not, and L5.06 authors them; that any model produces these proposals; or that the gate's
judgement is good. It proves the engine chain, its pins, its refusals and its determinism for three
goal kinds.

**One parked seam, reported instead of patched: F-I5-GOLDEN-01.** No registered operation files
the first derived path version. `derive_learning_path` is a deterministic, clock-free derivation
that returns version 1 without writing it, and the only writer of a `skill_path` row is
`apply_path_change`, which itself first requires a stored current path. Four measured constraints
stop this card from closing that inside its allowlist: the store the service would need lives in
`path_change.py`, which imports `LearningPathService` at module scope, so naming it from
`learning_path.py` is an import cycle; the services are constructed in seven places outside the
allowlist that pass the gap store alone, so an unwired field would silently never file; filing there
makes a read-only preview write a row (watermark 0 → 2) and read the clock once (0 → 1), failing the
I5.06 invariants by the dozen; and `path_key` folds the version in, so a derivation at each new pin
allocates a further row that again declares version 1, ordering unpredictably against the stored
versions. Closing it is a design decision about where a first path version is allocated and how the
store keys it, so it is parked with its evidence. What it means for the product today: a journey
that has never had a change applied serves its derived path at `GET .../path` but cannot answer
`GET .../path/progress`, because progress pins a stored version — so this test files the derived
document through its own real adapter, `SqliteSkillPathStore.store_path`, and says so where it does
it.

**One other seam the chain cannot cross, still true.** *Planning does not read the goal gap or
the learning path* (F-I5-GOLDEN-02): `PlanGenerator` freezes the reviewed analyses of the I1 gap
analyst (`RecordType.GAP` records) and the journey's constraints, while the I5 goal gap is a
different derived document, a `goal_gap` projection row that planning never opens. This test
therefore stores reviewed analyses through the real record store, exactly as the analysis routes
commit them, and asserts nothing that would claim a plan was derived from the path.

**F-I5-GOLDEN-03 is fixed here.** The catalogue registers `PlanGenerationResult` as
`generate_plan`'s result model and the composed handler used to return the bare `PlanVersion`, so
the facade refused that handler's answer and the mounted plan surface called the generator directly
instead. The handler now returns the registered model, so every journey below reaches gap, path,
plan and progress by **dispatching the registered operations through the facade**;
`test_generate_plan_answers_through_the_facade_with_the_published_result` asserts it directly.

**Review status.** The committed seed, graph and templates are all `review_status: accepted`, so no
test-accepted copy is needed and no committed document's status is flipped. `test_the_committed_
documents_are_accepted` pins that premise: if a later review revokes acceptance, the catalogue
answers `not_covered` and this module fails where it states the premise rather than quietly proving
less. Until CP14 the product's answer for a revoked document is that explicit state, never an
invented one.

**Restart, determinism and honesty.** Each journey closes its composition, opens a second one over
the same database file and re-serves the gap, the path, the progress fold, the progress report and
the export, comparing serialised bytes — equality of documents, not of shape; the four contract
documents are compared through `model_dump_json()`, and the US-14 report, which is a plain data
record rather than a contract, through the canonical JSON of its own fields. One injected
fixed clock and no randomness are what make that possible. No asserted document carries a
percentage, a mastery inference or a hiring claim: the gap's four states stay separate, a
self-report stays `self_reported` while a *different* skill was demonstrated, and a removed employer
target stays uncovered with its requirement record untouched.

Everything is synthetic and offline: the frozen `backend-01` advert text, the committed `i2-i4`
corpus sources, `example.invalid` locators, invented answer prose and a copy of the session's
migrated database template. No test opens a socket, calls a provider or reads a real document, and
the suite's autouse network guard stays in force.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator, Mapping
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, cast

import pytest
from pydantic import SecretStr
from sqlalchemy import Engine, Table, func, insert, select

from roleward.adapters.llm.capabilities import SCRIPTED_CAPABILITIES
from roleward.adapters.persistence.goals import SqliteGoalStore
from roleward.adapters.persistence.paths import SqliteGoalGapStore, SqliteSkillPathStore
from roleward.adapters.persistence.projections import (
    SqlitePathProgressStore,
    SqliteProjectionStore,
)
from roleward.adapters.persistence.skill_profile import SqliteSkillProfileStore
from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.knowledge_catalog import SqliteKnowledgeCatalog
from roleward.adapters.persistence.sqlite.metadata import (
    JOURNEYS,
    OWNERS,
    PLAN_DOCUMENTS,
)
from roleward.adapters.persistence.sqlite.store import (
    SqliteRecordStore,
    read_transaction,
    write_transaction,
)
from roleward.api.composition import (
    BoundI2I4Composition,
    build_fixture_research,
    compose_i2_i4,
)
from roleward.api.settings import Settings
from roleward.dev.fixtures import load_scenario
from roleward.engine.contracts.assessment import Attempt, Evaluation
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.enums import OperationStatus, RelationType, RubricOutcome
from roleward.engine.contracts.envelope import Usage
from roleward.engine.contracts.evidence import AssistanceLevel, Evidence
from roleward.engine.contracts.export import JourneyExport
from roleward.engine.contracts.gap_analysis import (
    GapAnalysis,
    GapBasis,
    GapMappingRef,
    RequirementVersionRef,
)
from roleward.engine.contracts.goal import Goal, GoalType, TargetBasis
from roleward.engine.contracts.goal_gap import GoalGap, GoalGapItem, GoalGapState
from roleward.engine.contracts.ids import JourneyId, RunId, SkillId
from roleward.engine.contracts.journey import Journey as JourneyContract
from roleward.engine.contracts.journey import JourneyConstraints, JourneyMode
from roleward.engine.contracts.knowledge import KnowledgeStatus
from roleward.engine.contracts.notebook import Lesson, LessonSourcePack, SourcePackRef, StudySession
from roleward.engine.contracts.path import ProgressCheck, SkillPathVersion
from roleward.engine.contracts.planning import (
    Activity,
    LearningObjective,
    PlanGenerationResult,
    PlanVersion,
    Rubric,
)
from roleward.engine.contracts.requirements import (
    GapClassification,
    Requirement,
    RequirementBasis,
    RequirementPriority,
)
from roleward.engine.contracts.scope import Scope
from roleward.engine.contracts.skill_profile import (
    ProfileSkill,
    SelfReportedLevel,
    SkillProfileVersion,
)
from roleward.engine.contracts.sources import (
    SourceAccessState,
    SourceReusePolicy,
    SourceSnapshot,
    SourceVisibility,
    normalise_source_text,
)
from roleward.engine.ports.model_gateway import (
    Capabilities,
    GenerationLimits,
    ModelGateway,
    ModelResult,
    TutorStream,
)
from roleward.engine.ports.store import CapturedSourceRecord, RecordType
from roleward.engine.runtime.errors import ProviderFailure
from roleward.engine.runtime.facade import OperationOptions
from roleward.engine.runtime.goal import GoalService
from roleward.engine.runtime.goal_catalog import GoalCatalog, load_goal_catalog
from roleward.engine.runtime.goal_gap import GoalGapService
from roleward.engine.runtime.input_text import NormalisedText
from roleward.engine.runtime.learning_path import LearningPathService
from roleward.engine.runtime.operation_registry import (
    APPROVE_PLAN,
    ASSESS_ATTEMPT,
    DERIVE_GOAL_GAP,
    DERIVE_LEARNING_PATH,
    EDIT_GOAL_TARGETS,
    EXPORT_JOURNEY,
    GENERATE_PLAN,
    GET_PROGRESS,
    MATERIALISE_LESSON,
    PREPARE_SOURCE_PACK,
    RECORD_EXPOSURE,
    SAVE_SKILL_PROFILE,
    SET_GOAL,
    START_SESSION,
    SUBMIT_ATTEMPT,
    ApprovePlanPayload,
    AssessAttemptPayload,
    DeriveGoalGapPayload,
    DeriveLearningPathPayload,
    EditGoalTargetsPayload,
    ExportJourneyPayload,
    GeneratePlanPayload,
    GetProgressPayload,
    MaterialiseLessonPayload,
    OperationHandler,
    PrepareSourcePackPayload,
    RecordExposurePayload,
    SaveSkillProfilePayload,
    SetGoalPayload,
    StartSessionPayload,
    SubmitAttemptPayload,
)
from roleward.engine.runtime.path_progress import PathProgressService
from roleward.engine.runtime.progress import ProgressReport, ProgressReportService
from roleward.engine.runtime.skill_profile import SkillProfileService

#: The owner every journey of this module belongs to; one database per test, so one owner suffices.
OWNER: Final[str] = "owner-i5-golden"

#: The journey each scenario's chain runs in; the identifier names the goal kind it belongs to.
ROLE_JOURNEY: Final[JourneyId] = "journey:0190f3a0-0000-7000-8000-000000005101"
PROJECT_JOURNEY: Final[JourneyId] = "journey:0190f3a0-0000-7000-8000-000000005102"
NEW_STACK_JOURNEY: Final[JourneyId] = "journey:0190f3a0-0000-7000-8000-000000005103"

#: The committed synthetic scenario the role goal's advert is read from.
JOB_SCENARIO: Final[str] = "backend-01"

#: `source:<uuid7>` identifier of that advert's saved snapshot.
JOB_SNAPSHOT: Final[str] = "source:0190f3a0-0000-7000-8000-000000005111"

#: The reviewed employer requirements the saved advert was analysed into, keyed by mapped skill.
ROLE_REQUIREMENTS: Final[Mapping[str, str]] = {
    "skill:api-idempotency": "requirement:0190f3a0-0000-7000-8000-000000005121",
    "skill:concurrency-fundamentals": "requirement:0190f3a0-0000-7000-8000-000000005122",
    "skill:rest-resource-modelling": "requirement:0190f3a0-0000-7000-8000-000000005123",
    "skill:transaction-isolation": "requirement:0190f3a0-0000-7000-8000-000000005124",
}

#: The employer target the role journey removes, which must stay uncovered and never evidenced.
REMOVED_SKILL: Final[SkillId] = "skill:rest-resource-modelling"

#: The goal target the saved profile self-reports, which must never be read as demonstrated.
SELF_REPORTED_SKILL: Final[SkillId] = "skill:transaction-isolation"

#: The one reviewed skill each journey teaches a lesson for and demonstrates in one attempt.
ROLE_LESSON_SKILL: Final[SkillId] = "skill:api-idempotency"
PROJECT_LESSON_SKILL: Final[SkillId] = "skill:api-idempotency"
NEW_STACK_LESSON_SKILL: Final[SkillId] = "skill:aspnet-core-dependency-injection"

#: The reviewed template each template-derived goal is built from (committed document slugs).
PROJECT_TEMPLATE: Final[str] = "idempotent-write-endpoint"
NEW_STACK_TEMPLATE: Final[str] = "csharp-background-service"

#: The skill the new-stack learner adds, proving a learner-added target reaches gap and path.
LEARNER_ADDED_SKILL: Final[SkillId] = "skill:api-idempotency"

#: One fixed instant every stage of every journey stamps, so two runs cannot differ by a clock.
FIRST_INSTANT: Final[datetime] = datetime(2026, 12, 9, 8, 0, tzinfo=UTC)

#: Text a seeded anchor row records; the value is irrelevant to the goal layer.
ANCHOR_CREATED_AT: Final[str] = FIRST_INSTANT.isoformat()

#: The eight 600-minute weeks every journey declares, matching the committed scenario constraint.
WEEK_CAPACITY_MINUTES: Final[tuple[int, ...]] = (600,) * 8

#: The learner's answer to the lesson's exercise. Invented prose, never a real candidate's work.
ATTEMPT_RESPONSE: Final[str] = (
    "The handler stores the client's request key in a shared table before it writes the effect, so "
    "a restart loses nothing and another instance reads the same key. A duplicate request receives "
    "the stored status code and body, and the handler does not run a second time. When the shared "
    "store cannot be reached the service answers without writing, so no effect exists without its "
    "replayable record."
)

#: Minutes the single planned activity estimates, so the progress figure has one exact value.
ACTIVITY_MINUTES: Final[int] = 45

#: The rubric identifier the plan proposal freezes for its one assessed activity.
RUBRIC_ID: Final[str] = "rubric:golden-journey-written-answer"

#: Reviewer-facing text a reviewed analysis carries. It states the finding, never a verdict.
ANALYSIS_RATIONALE: Final[str] = (
    "The advert's wording states the responsibility, and no accepted evidence covers it yet."
)

#: The one sentence a proposed criterion's observable evidence uses, naming what a reviewer checks.
OBSERVABLE_EVIDENCE: Final[str] = (
    "The answer states the behaviour this criterion names, in the learner's own words."
)


@dataclass(frozen=True, slots=True)
class GoalScenario:
    """Everything that varies between the three golden journeys.

    Attributes:
        goal_type: Which kind of goal the journey states.
        journey_id: Journey the chain runs in.
        title: Goal title the learner states.
        outcome: What reaching the goal looks like.
        template_slug: Reviewed template a template-derived goal names, or `None` for a role goal.
        lesson_skill: The one target skill a plan activity, lesson and attempt address.
        objective_depth: Depth the generated objective states. It must cover the goal target's own
            stated depth, because a demonstration is only read as coverage at the depth asked for.
        objective_key: Proposal key of that objective, in the planner's closed grammar.
        objective_action: Observable action the objective states.
        criteria: The objective's two evidence criteria, worded to stay lexically findable in the
            committed research corpus so the fixture research can cover the pack's facets.
        rubric_criteria: The frozen rubric's two criteria, each stating observable behaviour.
        profile_skill: Skill the saved profile self-reports, at `project_use`.
        removal_skill: Employer target the role journey removes after the first gap, or `None`.
    """

    goal_type: GoalType
    journey_id: JourneyId
    title: str
    outcome: str
    template_slug: str | None
    lesson_skill: SkillId
    objective_depth: str
    objective_key: str
    objective_action: str
    criteria: tuple[str, str]
    rubric_criteria: tuple[str, str]
    profile_skill: SkillId
    removal_skill: SkillId | None


#: One scenario per goal kind, in the order the card lists them.
SCENARIOS: Final[tuple[GoalScenario, ...]] = (
    GoalScenario(
        goal_type=GoalType.ROLE,
        journey_id=ROLE_JOURNEY,
        title="Backend platform engineer",
        outcome="Design and operate a retry-safe HTTP service another team can depend on.",
        template_slug=None,
        lesson_skill=ROLE_LESSON_SKILL,
        # The role goal's targets come from the advert's requirements, which state no depth, so any
        # objective depth covers them; the compound reviewed depth is stated anyway so the objective
        # reads like the others.
        objective_depth="explain and apply",
        objective_key="request-key-replay",
        objective_action=(
            "Design the write path so a repeated request key leaves one stored outcome, and state "
            "what a duplicate request receives."
        ),
        criteria=(
            "Names the stored outcome a duplicate request receives instead of a second effect.",
            "States what the service does when the shared request key store is unavailable.",
        ),
        rubric_criteria=(
            "Names a durable shared request key that another instance reads.",
            "States the stored status code and body a duplicate request receives.",
        ),
        profile_skill=SELF_REPORTED_SKILL,
        removal_skill=REMOVED_SKILL,
    ),
    GoalScenario(
        goal_type=GoalType.PROJECT,
        journey_id=PROJECT_JOURNEY,
        title="Ship an idempotent write endpoint",
        outcome="One endpoint I can retry safely, built and explained end to end.",
        template_slug=PROJECT_TEMPLATE,
        lesson_skill=PROJECT_LESSON_SKILL,
        # The project template asks for `apply and debug` on this target, and the depth rule is
        # exact equality, so the objective states that same depth.
        objective_depth="apply and debug",
        objective_key="duplicate-request-outcome",
        objective_action=(
            "Design one write endpoint so a duplicate request receives the stored outcome, and "
            "name the transaction boundary that writes the key with the effect."
        ),
        criteria=(
            "Names the request key the client sends and the transaction boundary that writes it.",
            "States the stored outcome a duplicate request receives instead of a second write.",
        ),
        rubric_criteria=(
            "Names the shared store the request key lives in, and that another instance reads it.",
            "States that the stored outcome is replayed and the handler does not run again.",
        ),
        profile_skill="skill:structured-logging",
        removal_skill=None,
    ),
    GoalScenario(
        goal_type=GoalType.NEW_STACK,
        journey_id=NEW_STACK_JOURNEY,
        title="Become productive in the C# service stack",
        outcome="Operate a background service in the new stack and explain its lifetimes.",
        template_slug=NEW_STACK_TEMPLATE,
        lesson_skill=NEW_STACK_LESSON_SKILL,
        # The stack template asks for `explain and apply` on this target.
        objective_depth="explain and apply",
        objective_key="service-lifetime-choice",
        objective_action=(
            "Choose a lifetime for two registrations in the framework's container, and state what "
            "each lifetime shares between requests."
        ),
        criteria=(
            "Names one lifetime per registration and the instance each lifetime resolves.",
            "States the captive dependency a longer-lived service creates over a scoped one.",
        ),
        rubric_criteria=(
            "Names a singleton, a scoped and a transient registration with what each shares.",
            "States the captive dependency a singleton holding a scoped service creates.",
        ),
        profile_skill="skill:game-loop-timing",
        removal_skill=None,
    ),
)


#: One pytest identifier per scenario, so a failing parametrisation names its goal kind.
_SCENARIO_IDS: Final[tuple[str, ...]] = tuple(scenario.goal_type.value for scenario in SCENARIOS)


class FixedClock:
    """Injected instant source that always answers one scripted instant.

    Every stage of every journey stamps this instant, so the export's front matter and each row's
    `created_at` are identical on a second run over the same file. A clock that moved would make the
    byte-equality comparison meaningless, which is why the run states one instant rather than
    reading wall-clock time.
    """

    def __init__(self, instant: datetime = FIRST_INSTANT) -> None:
        """Bind the one instant this clock answers.

        Args:
            instant: Timezone-aware instant every read returns.
        """
        self._instant = instant

    def __call__(self) -> datetime:
        """Return the bound instant.

        Returns:
            The instant the constructor received.
        """
        return self._instant


class RunIds:
    """Deterministic `run:<uuid7>` source, standing in for the application's UUIDv7 factory."""

    def __init__(self) -> None:
        """Start the sequence at its first identifier."""
        self.issued: int = 0

    def __call__(self) -> RunId:
        """Return the next syntactically valid run identifier.

        Returns:
            A run identifier with a monotonically increasing trailing counter.
        """
        self.issued += 1
        return f"run:0190f3a0-0000-7000-8000-{self.issued:012x}"


def _settings() -> Settings:
    """Build fixture-mode settings from explicit values only, never from a developer's `.env`.

    Returns:
        Validated settings with no provider credential, so the composition can build no live
        adapter and the network guard is never the only thing keeping this run offline.
    """
    # pydantic-settings accepts `_env_file` at runtime; its pinned stub does not declare it.
    return Settings(_env_file=None, llm_api_key=SecretStr(""))  # pyright: ignore[reportCallIssue]


def _scope(journey_id: JourneyId = ROLE_JOURNEY) -> Scope:
    """Build one journey-scoped authorisation value for this module's owner.

    Args:
        journey_id: Journey the caller is authorised for.

    Returns:
        The scope every operation takes as its own argument.
    """
    return Scope(owner_id=OWNER, journey_id=journey_id)


class GoldenGateway:
    """Test-local model gateway: one per-goal proposal per task, validated by the engine's models.

    It answers exactly the three tasks the golden chain calls and refuses anything else, so a stage
    nobody wrote a proposal for fails loudly instead of receiving an invented answer. Every proposal
    is built from the scenario and from the request context the engine rendered — never from a
    committed prompt response — and the engine's own validation then runs unchanged.
    """

    def __init__(self, scenario: GoalScenario) -> None:
        """Bind the gateway to the one goal whose journey it answers.

        Args:
            scenario: The goal kind and the vocabulary this gateway proposes for it.
        """
        self._scenario = scenario
        self.calls: list[str] = []

    def capabilities(self) -> Capabilities:
        """Return the fixture backend's declared capability record.

        Returns:
            `SCRIPTED_CAPABILITIES`, whose `probed` field is False because it is a declaration.
        """
        return SCRIPTED_CAPABILITIES

    def stream(self, task: str, context: str, limits: GenerationLimits) -> TutorStream:
        """Refuse a streamed generation, because this chain calls no streamed task.

        Args:
            task: Task slug the caller asked for.
            context: Prompt-ready context; unused.
            limits: Generation budget; unused.

        Returns:
            Nothing; the method always raises.

        Raises:
            NotImplementedError: Always. The tutor is the engine's one streamed surface and this
                journey never calls it, so replaying a stream would report capability this gateway
                does not have.
        """
        del context, limits
        raise NotImplementedError(
            f"the golden journey calls no streamed task, so {task!r} has no stream here"
        )

    def generate[ProposalT: StrictModel](
        self,
        task: str,
        context: str,
        output_schema: type[ProposalT],
        limits: GenerationLimits,
    ) -> ModelResult[ProposalT]:
        """Return one proposal for a task, parsed by the strict output model the engine asked for.

        Args:
            task: Fixture task slug: `planner`, `lesson-materialiser` or `assessor`.
            context: Prompt-ready engine context the proposal's engine-owned pins are read from.
            output_schema: Strict proposal model the response must satisfy.
            limits: Generation budget; unused, because the proposals are authored, not tokenised.

        Returns:
            The parsed proposal with a pinned prompt and model version and unknown usage, as the
            scripted adapter reports for a fixture that recorded no usage.

        Raises:
            ValueError: If the task is not one this chain calls.
            pydantic.ValidationError: If the authored proposal does not satisfy the output model,
                which is the same failure a provider's malformed answer raises.
        """
        del limits
        self.calls.append(task)
        document = self._document(task, context)
        return ModelResult(
            output=output_schema.model_validate(document),
            prompt_version="v1",
            model_version="golden-scripted-v1",
            usage=Usage(unknown=True),
            repairs=0,
        )

    def _document(self, task: str, context: str) -> Mapping[str, object]:
        """Build the proposal document one task receives.

        Args:
            task: Task slug the engine called.
            context: Prompt-ready context the proposal's engine-owned pins are read from.

        Returns:
            The proposal as JSON-shaped values, ready for the output model.

        Raises:
            ValueError: If the task is not one this journey calls.
        """
        if task == "planner":
            return self.plan_proposal()
        if task == "lesson-materialiser":
            return self._lesson_proposal(context)
        if task == "assessor":
            return self._assessment_proposal(context)
        raise ValueError(
            f"the golden journey calls planner, lesson-materialiser and assessor; {task!r} is not "
            "one of them, so no proposal is invented for it"
        )

    def plan_proposal(self) -> Mapping[str, object]:
        """Build the one-objective, one-activity plan proposal this goal receives.

        The objective targets the scenario's lesson skill at that target's own stated depth, so the
        evidence a later attempt produces can cover the goal target. The activity is assessed and
        carries one rubric, because the lesson needs a frozen rubric and the attempt names it.

        Returns:
            The plan proposal document.
        """
        scenario = self._scenario
        return {
            "objectives": [
                {
                    "key": scenario.objective_key,
                    "target_id": scenario.lesson_skill,
                    "observable_action": scenario.objective_action,
                    "depth": scenario.objective_depth,
                    "essential": True,
                    "criteria": list(scenario.criteria),
                }
            ],
            "activities": [
                {
                    "key": "write-the-design-note",
                    "title": "Write the design note for one write path",
                    "activity_type": "exercise",
                    "objective_keys": [scenario.objective_key],
                    "minutes": ACTIVITY_MINUTES,
                    "deliverable": "A written design note a reviewer can check line by line.",
                    "rationale": (
                        "The goal needs this skill, so the smallest activity that produces "
                        "checkable evidence is one written design answer."
                    ),
                    "depends_on_keys": [],
                    "rubric": {
                        "id": RUBRIC_ID,
                        "version": "1",
                        "criteria": [
                            {
                                "id": f"rubric:criterion-{position}",
                                "statement": statement,
                                "observable_evidence": OBSERVABLE_EVIDENCE,
                                "required": True,
                                "critical": False,
                            }
                            for position, statement in enumerate(scenario.rubric_criteria, start=1)
                        ],
                    },
                }
            ],
            "narratives": [],
            "assumptions": [],
        }

    def _lesson_proposal(self, context: str) -> Mapping[str, object]:
        """Build a lesson that restates one permitted passage of the pack it was pinned to.

        The engine renders every permitted passage with its `span_id`, `snapshot_id`, `locator` and
        JSON-quoted `excerpt`, and it pins the activity, the lesson version, the pack, the objective
        and the rubric. The proposal copies those pins — exactly as the prompt instructs a model —
        and quotes one rendered passage in its body, so the citation it returns addresses real text
        at exact claim offsets.

        Args:
            context: The rendered lesson context.

        Returns:
            The lesson proposal document.

        Raises:
            ValueError: If the context renders no permitted passage, which would mean the pack this
                lesson pins carries nothing a lesson could cite.
        """
        fields = _context_fields(context)
        passage = _first_passage(context)
        body = (
            "## What the selected note states\n\n"
            f"{passage.excerpt}\n\n"
            "## What this lesson asks for\n\n"
            "The exercise is judged against the visible rubric, criterion by criterion. Write one "
            "answer that names each behaviour the rubric states.\n"
        )
        start = body.index(passage.excerpt)
        return {
            "activity_id": fields["activity_id"],
            "version": int(fields["lesson_version"]),
            "pack": {"pack_id": fields["pack_id"], "version": int(fields["pack_version"])},
            "objective_id": fields["objective_id"],
            "objective_version": int(fields["objective_version"]),
            "rubric_version": fields["rubric_version"],
            "body": body,
            "exercise": (
                "Exercise: answer the design question the lesson poses in one written note.\n\n"
                "State where the request key is stored, what a duplicate request receives, and "
                "what the service does when its shared store is unavailable."
            ),
            "citations": [
                {
                    "pack_id": fields["pack_id"],
                    "pack_version": int(fields["pack_version"]),
                    "snapshot_id": passage.snapshot_id,
                    "span_id": passage.span_id,
                    "claim_start": start,
                    "claim_end": start + len(passage.excerpt),
                    "display_locator": passage.locator,
                    "support": None,
                    "validation": "validated",
                }
            ],
        }

    def _assessment_proposal(self, context: str) -> Mapping[str, object]:
        """Judge the one attempt `met` on every declared criterion, citing the stored answer.

        The proposal names exactly the criteria the frozen rubric declares, taken from the rendered
        context, and every excerpt is the whole stored response at its own offsets, so the engine's
        excerpt check passes on text it can slice rather than on text this file retyped.

        Args:
            context: The rendered assessment context.

        Returns:
            The assessor proposal document.
        """
        criterion_ids = _context_criteria(context)
        response = _rendered_response(context)
        return {
            "criterion_results": [
                {
                    "criterion_id": criterion_id,
                    "outcome": RubricOutcome.MET.value,
                    "response_excerpt": {
                        "start": 0,
                        "end": len(response),
                        "excerpt": response,
                    },
                    "rationale": (
                        "The answer names the behaviour this criterion states, in its own words, "
                        "without help from the tutor."
                    ),
                }
                for criterion_id in criterion_ids
            ],
            "observations": [],
            "feedback": (
                "The note names where the key is stored and what a duplicate request receives. "
                "State the failure boundary in the same terms next time."
            ),
        }


class RetargetedGateway(GoldenGateway):
    """A gateway whose plan proposal names a target the reviewed catalogue does not hold.

    It exists to prove the substitute is not a bypass: the proposal satisfies the output model, so
    only the engine's own gate can refuse it, and the refusal must end the run with nothing written.
    """

    def plan_proposal(self) -> Mapping[str, object]:
        """Return the scenario's plan proposal with one target replaced by an invented skill.

        Returns:
            The proposal document whose objective names `skill:no-reviewed-catalogue-entry`.
        """
        document = dict(super().plan_proposal())
        objective = dict(_first_mapping(document["objectives"]))
        objective["target_id"] = "skill:no-reviewed-catalogue-entry"
        return {**document, "objectives": [objective]}


def _first_mapping(value: object) -> Mapping[str, object]:
    """Return the first element of one JSON array as a mapping.

    Args:
        value: Parsed JSON value expected to be a non-empty list of objects.

    Returns:
        The first element as a mapping of string keys to JSON-shaped values.

    Raises:
        ValueError: If the value is not a non-empty list whose first element is an object.
    """
    if not isinstance(value, list):
        raise ValueError("a proposal field this test edits must be a non-empty array of objects")
    items = cast("list[object]", value)
    if not items or not isinstance(items[0], dict):
        raise ValueError("a proposal field this test edits must be a non-empty array of objects")
    entry = cast("dict[str, object]", items[0])
    return entry


@dataclass(frozen=True, slots=True)
class RenderedPassage:
    """One permitted passage as the lesson context rendered it.

    Attributes:
        span_id: `span:<uuid7>` passage the citation will name.
        snapshot_id: `source:<uuid7>` snapshot the passage belongs to.
        locator: Display locator the passage carries, or `None`.
        excerpt: Exact stored text of the passage, JSON-decoded from the context.
    """

    span_id: str
    snapshot_id: str
    locator: str | None
    excerpt: str


def _context_fields(context: str) -> Mapping[str, str]:
    """Read the single-line `name: value` request fields of one rendered context block.

    Args:
        context: Context the engine rendered for the gateway.

    Returns:
        The first value of every top-level field, keyed by its name, so a proposal copies the
        engine-owned pins instead of guessing any of them. List items and indented details are
        skipped, so `permitted_passages` entries cannot shadow a pin.
    """
    fields: dict[str, str] = {}
    for line in context.splitlines():
        name, separator, value = line.partition(": ")
        if not separator or not value or name.startswith(("-", " ")):
            continue
        fields.setdefault(name, value)
    return fields


def _first_passage(context: str) -> RenderedPassage:
    """Read the first permitted passage of one rendered lesson context.

    Args:
        context: Context the engine rendered for the lesson materialiser.

    Returns:
        The passage's identifiers and its exact stored text.

    Raises:
        ValueError: If the context renders no permitted passage, so no citation could resolve.
    """
    section = context.split("permitted_passages:", maxsplit=1)[-1]
    span_id: str | None = None
    snapshot_id: str | None = None
    locator: str | None = None
    excerpt: str | None = None
    for line in section.splitlines():
        stripped = line.strip()
        if stripped.startswith("- span_id: "):
            # The first passage is the one this lesson cites; a second one ends the block.
            if span_id is not None:
                break
            span_id = stripped.removeprefix("- span_id: ")
        elif span_id is not None and stripped.startswith("snapshot_id: "):
            snapshot_id = stripped.removeprefix("snapshot_id: ")
        elif span_id is not None and stripped.startswith("locator: "):
            locator = stripped.removeprefix("locator: ")
        elif span_id is not None and stripped.startswith("excerpt: "):
            excerpt = json.loads(stripped.removeprefix("excerpt: "))
    if span_id is None or snapshot_id is None or excerpt is None:
        raise ValueError(
            "the lesson context rendered no permitted passage, so no citation can address stored "
            "text this pack version authorises"
        )
    return RenderedPassage(
        span_id=span_id, snapshot_id=snapshot_id, locator=locator, excerpt=excerpt
    )


def _context_criteria(context: str) -> tuple[str, ...]:
    """Read the frozen rubric's criterion identifiers from one rendered assessment context.

    Args:
        context: Context the engine rendered for the assessor.

    Returns:
        The criterion identifiers in rubric order, so the proposal judges each declared criterion
        exactly once.

    Raises:
        ValueError: If the context renders no criterion, which would mean no rubric was frozen.
    """
    identifiers = tuple(
        line.strip().removeprefix("- criterion_id: ")
        for line in context.splitlines()
        if line.strip().startswith("- criterion_id: ")
    )
    if not identifiers:
        raise ValueError("the assessment context rendered no rubric criterion to judge")
    return identifiers


def _rendered_response(context: str) -> str:
    """Read the exact stored answer out of one rendered assessment context.

    Args:
        context: Context the engine rendered for the assessor, whose answer sits between two
            identical digest fences.

    Returns:
        The stored response text, so a judgement cites it at real offsets.

    Raises:
        ValueError: If the context renders no correctly fenced response, because an excerpt that
            cannot be sliced from the stored text would be refused by the engine anyway.
    """
    lines = context.splitlines()
    begin = next(
        (index for index, line in enumerate(lines) if line.startswith("response_begin: ")),
        None,
    )
    if begin is None:
        raise ValueError("the assessment context did not fence the stored response")
    fence = lines[begin].removeprefix("response_begin: ")
    for index in range(begin + 1, len(lines)):
        if lines[index] == f"response_end: {fence}":
            return "\n".join(lines[begin + 1 : index])
    raise ValueError("the assessment context opened a response fence and never closed it")


# --- The database, the journey anchors and the composed chain -----------------------------------


@pytest.fixture()
def engine(migrated_db_path: Path) -> Iterator[Engine]:
    """Open one engine on this test's private migrated database, with its owner seeded.

    Args:
        migrated_db_path: Copy of the session's upgraded template.

    Yields:
        The engine with one owner row, no journey yet and no reviewed catalogue version, so each
        test states exactly which anchors and catalogues its chain needs. Disposal releases the
        file handle so a second composition can reopen the same file.
    """
    created = create_sqlite_engine(migrated_db_path)
    try:
        with write_transaction(created) as connection:
            connection.execute(
                insert(OWNERS), [{"owner_id": OWNER, "created_at": ANCHOR_CREATED_AT}]
            )
        yield created
    finally:
        created.dispose()


def _journey_row(journey_id: JourneyId, title: str) -> Mapping[str, object]:
    """Build one `journeys` projection row for a synthetic journey.

    Args:
        journey_id: `journey:<uuid7>` identifier of the row.
        title: Human-readable title; the goal layer never reads it.

    Returns:
        The column values the migration's required columns need.
    """
    return {
        "journey_id": journey_id,
        "owner_id": OWNER,
        "mode": JourneyMode.CAREER_TRANSITION.value,
        "status": "active",
        "title": title,
        "target_date": None,
        "hours_per_week": 10,
        "capacity_minutes": list(WEEK_CAPACITY_MINUTES),
        "updated_at": ANCHOR_CREATED_AT,
        "version": 1,
    }


def _anchor(engine: Engine, scenario: GoalScenario) -> None:
    """Seed the journey projection row and the authoritative journey contract record.

    Args:
        engine: This test's engine.
        scenario: The journey to anchor.
    """
    with write_transaction(engine) as connection:
        connection.execute(insert(JOURNEYS), [_journey_row(scenario.journey_id, scenario.title)])
    SqliteRecordStore(engine).put(
        Scope(owner_id=OWNER, journey_id=None),
        scenario.journey_id,
        JourneyContract(
            id=scenario.journey_id,
            constraints=JourneyConstraints(
                mode=JourneyMode.CAREER_TRANSITION,
                starts_on=FIRST_INSTANT.date(),
                duration_weeks=len(WEEK_CAPACITY_MINUTES),
                week_capacity_minutes=WEEK_CAPACITY_MINUTES,
                total_cap_minutes=None,
            ),
            created_at=FIRST_INSTANT,
        ),
        created_at=FIRST_INSTANT,
        expected_version=None,
    )


def _catalog() -> GoalCatalog:
    """Load the composed reviewed catalogue this build serves.

    Returns:
        The seed, graph and templates the goal services pin versions from.
    """
    return load_goal_catalog()


def _compose(
    engine: Engine,
    scenario: GoalScenario,
    *,
    gateway: ModelGateway | None = None,
) -> BoundI2I4Composition:
    """Compose the one factory over the goal layer's real services and the real stores.

    The factory has no goal-layer service wiring of its own yet: `i5_handlers` is exactly the seam
    X5.05 published for the card that adds one. This test therefore builds the five goal services
    over the same engine and hands their handlers to `compose_i2_i4`. No store is a fake and no
    service is a double — every handler dispatches through the factory's facade to the real runtime
    and the real SQLite adapters.

    Args:
        engine: This test's engine over the migrated database.
        scenario: The journey the chain runs in.
        gateway: The test-local gateway to serve; a fresh `GoldenGateway` when omitted.

    Returns:
        The bound composition, whose facade every stage of the journey is dispatched through.
    """
    served = GoldenGateway(scenario) if gateway is None else gateway
    instant = FixedClock()
    catalog = _catalog()
    records = SqliteRecordStore(engine)
    goals = SqliteGoalStore(engine, clock=instant)
    profiles = SqliteSkillProfileStore(engine)
    gaps = SqliteGoalGapStore(engine)
    handlers: dict[str, OperationHandler] = {}
    handlers.update(SkillProfileService(store=profiles, clock=instant).handlers())
    handlers.update(
        GoalService(goals=goals, catalog=catalog, records=records, clock=instant).handlers()
    )
    handlers.update(
        GoalGapService(
            goals=goals, catalog=catalog, profiles=profiles, gaps=gaps, clock=instant
        ).handlers()
    )
    handlers.update(
        LearningPathService(
            goals=goals, catalog=catalog, profiles=profiles, gaps=gaps, clock=instant
        ).handlers()
    )
    handlers.update(
        PathProgressService(paths=SqlitePathProgressStore(engine), clock=instant).handlers()
    )
    composed = compose_i2_i4(
        settings=_settings(),
        engine=engine,
        gateway=served,
        clock=instant,
        new_run_id=RunIds(),
        fixture_research=build_fixture_research(),
        i5_handlers=handlers,
    )
    return composed


def _execute[ResultT: StrictModel](
    composed: BoundI2I4Composition,
    operation: str,
    scope: Scope,
    payload: StrictModel,
    model: type[ResultT],
) -> ResultT:
    """Dispatch one operation through the composition's facade and re-validate its result.

    Args:
        composed: The bound composition.
        operation: Registered operation name.
        scope: Authorisation value the facade passes through unchanged.
        payload: The operation's own payload model.
        model: Result model the operation registers.

    Returns:
        The result document as its typed contract.

    Raises:
        RolewardError: Any typed failure the operation raises, unchanged.
    """
    envelope = composed.composition.facade.execute(operation, scope, payload, OperationOptions())
    assert envelope.status is OperationStatus.COMPLETE
    return model.model_validate(envelope.result)


# --- The goal layer's inputs: the advert, its requirements and the reviewed analyses -------------


def _job_text() -> str:
    """Return the frozen advert text the role goal is derived from.

    Returns:
        The committed synthetic advert, read through the scenario loader so the bytes are the ones
        the scenario's own manifest froze.
    """
    text = load_scenario(JOB_SCENARIO).job_text
    assert text is not None, "the committed backend-01 scenario carries the advert this test reads"
    return text


def _seed_job_snapshot(engine: Engine) -> None:
    """Store the synthetic advert the way ingestion captures a saved job text.

    Args:
        engine: This test's engine.
    """
    text = normalise_source_text(_job_text())
    SqliteRecordStore(engine).put(
        _scope(ROLE_JOURNEY),
        JOB_SNAPSHOT,
        CapturedSourceRecord(
            snapshot=SourceSnapshot(
                id=JOB_SNAPSHOT,
                version=1,
                kind="job_text",
                title="Synthetic platform advert",
                locator="https://example.invalid/synthetic-platform-advert",
                access_state=SourceAccessState.AVAILABLE,
                reuse_policy=SourceReusePolicy.PERMITTED,
                extraction_status="extracted",
                content_hash=NormalisedText(text).content_hash,
                fetched_at=FIRST_INSTANT,
                applicability="Backend platform roles",
                visibility=SourceVisibility.JOURNEY_PRIVATE,
            ),
            text=text,
        ),
        created_at=FIRST_INSTANT,
        expected_version=None,
    )


def _seed_role_requirements(engine: Engine) -> Mapping[str, int]:
    """Store one reviewed employer requirement per mapped skill of the saved advert.

    Args:
        engine: This test's engine.

    Returns:
        The record version the store assigned to each requirement, keyed by the skill it maps.
    """
    versions: dict[str, int] = {}
    for skill_id, requirement_id in ROLE_REQUIREMENTS.items():
        versions[skill_id] = SqliteRecordStore(engine).put(
            _scope(ROLE_JOURNEY),
            requirement_id,
            Requirement(
                id=requirement_id,
                snapshot_id=JOB_SNAPSHOT,
                text=f"The advert requires {skill_id.removeprefix('skill:').replace('-', ' ')}.",
                priority=RequirementPriority.ESSENTIAL,
                basis=RequirementBasis.INFERRED,
                target_depth=None,
                mapped_skill_ids=(skill_id,),
                review_status=KnowledgeStatus.ACCEPTED,
            ),
            created_at=FIRST_INSTANT,
            expected_version=None,
        )
    return versions


def _planning_requirements(scenario: GoalScenario) -> Mapping[str, str]:
    """Return the requirement each journey's reviewed analyses are written against.

    Args:
        scenario: The journey the analyses belong to.

    Returns:
        The requirement identifier per analysed skill. A role journey analyses every requirement of
        its advert; a template journey analyses the one requirement behind the skill it teaches.
    """
    if scenario.goal_type is GoalType.ROLE:
        return ROLE_REQUIREMENTS
    return {scenario.lesson_skill: "requirement:0190f3a0-0000-7000-8000-000000005211"}


def _seed_requirement_for_template_journey(engine: Engine, scenario: GoalScenario) -> None:
    """Store the one requirement a template journey's reviewed analysis is about.

    A template goal has no advert, so the requirement stands for the reviewed template target the
    analysis is written against. It is stored through the record store exactly as an analysis would
    reference it, and it is never presented as an employer statement.

    Args:
        engine: This test's engine.
        scenario: The template-derived journey.
    """
    if scenario.goal_type is GoalType.ROLE:
        return
    requirement_id = _planning_requirements(scenario)[scenario.lesson_skill]
    SqliteRecordStore(engine).put(
        _scope(scenario.journey_id),
        requirement_id,
        Requirement(
            id=requirement_id,
            snapshot_id=JOB_SNAPSHOT,
            text=(
                "The reviewed goal template asks the learner to demonstrate "
                f"{scenario.lesson_skill.removeprefix('skill:').replace('-', ' ')}."
            ),
            priority=RequirementPriority.ESSENTIAL,
            basis=RequirementBasis.INFERRED,
            target_depth=None,
            mapped_skill_ids=(scenario.lesson_skill,),
            review_status=KnowledgeStatus.ACCEPTED,
        ),
        created_at=FIRST_INSTANT,
        expected_version=None,
    )


def _seed_reviewed_analyses(engine: Engine, scenario: GoalScenario) -> None:
    """Store the reviewed analyses one plan generation freezes.

    The I1 gap analyst's findings are what `PlanGenerator` reads: `RecordType.GAP` documents at an
    accepted review status. The I5 goal gap is a different derived document that planning never
    opens (finding F-I5-GOLDEN-02), so this test supplies the analyst's own records through the real
    record store, exactly as the analysis routes commit them.

    Args:
        engine: This test's engine.
        scenario: The journey the analyses belong to.
    """
    store = SqliteRecordStore(engine)
    for position, (skill_id, requirement_id) in enumerate(
        sorted(_planning_requirements(scenario).items())
    ):
        store.put(
            _scope(scenario.journey_id),
            f"gap:0190f3a0-0000-7000-8000-0000000053{position:02d}",
            GapAnalysis(
                id=f"gap:0190f3a0-0000-7000-8000-0000000053{position:02d}",
                requirement=RequirementVersionRef(id=requirement_id, version=1),
                skill_id=skill_id,
                classification=GapClassification.UNKNOWN,
                basis=GapBasis.UNKNOWN,
                rationale=ANALYSIS_RATIONALE,
                mapping=GapMappingRef(
                    relation_type=RelationType.MAPS_TO_SKILL,
                    from_id=requirement_id,
                    to_id=skill_id,
                ),
                review_status=KnowledgeStatus.ACCEPTED,
            ),
            created_at=FIRST_INSTANT,
            expected_version=None,
        )


def _seed_catalogue(engine: Engine) -> None:
    """Record the committed reviewed catalogue the plan gate validates against.

    Args:
        engine: This test's engine.

    Raises:
        AssertionError: If the stored catalogue version is not the committed seed's, which would
            mean the gate validated a proposal against a vocabulary this build does not ship.
    """
    receipt = SqliteKnowledgeCatalog(engine).seed_committed_catalog()
    assert receipt.catalog_version == _catalog().seed.version


def _seed_journey(engine: Engine, scenario: GoalScenario) -> None:
    """Seed every anchor and reviewed input one journey's chain reads.

    Args:
        engine: This test's engine.
        scenario: The journey to seed.
    """
    _anchor(engine, scenario)
    _seed_catalogue(engine)
    if scenario.goal_type is GoalType.ROLE:
        _seed_job_snapshot(engine)
        _seed_role_requirements(engine)
    else:
        _seed_requirement_for_template_journey(engine, scenario)
    _seed_reviewed_analyses(engine, scenario)


# --- One journey, all stages --------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ServedJourney:
    """Every document one golden journey served.

    Attributes:
        profile: The saved profile version the gap and path pin.
        goal: The goal version the plan and the gap were derived from.
        gap: The gap derived before the attempt, which the path was ordered from.
        path: The learning path derived before the plan, at the goal's and profile's pins.
        settled_path: The same derivation after the plan exists, whose steps carry the approved
            activity links and objective identifiers the plan added. It is what a restart can
            reproduce byte for byte, because the record set no longer changes.
        plan: The approved plan version.
        lesson: The materialised lesson the attempt worked through.
        attempt: The immutable attempt the learner submitted.
        evaluation: The judgement of that attempt.
        settled_gap: The gap re-derived after the judgement.
        progress_check: The step fold over the stored path.
        progress_report: The US-14 report over the same journey.
        export: The rendered `obsidian.md` export of the approved plan.
    """

    profile: SkillProfileVersion
    goal: Goal
    gap: GoalGap
    path: SkillPathVersion
    settled_path: SkillPathVersion
    plan: PlanVersion
    lesson: Lesson
    attempt: Attempt
    evaluation: Evaluation
    settled_gap: GoalGap
    progress_check: ProgressCheck
    progress_report: ProgressReport
    export: JourneyExport


def _profile_skills(scenario: GoalScenario) -> tuple[ProfileSkill, ...]:
    """Build the one self-reported skill the journey saves.

    Args:
        scenario: The journey whose self-report skill is stated.

    Returns:
        One `ProfileSkill` at `project_use`, with the learner's own sentence behind it.
    """
    return (
        ProfileSkill(
            skill_id=scenario.profile_skill,
            level=SelfReportedLevel.PROJECT_USE,
            note="I used this in one project and read the documentation for the rest.",
        ),
    )


def _goal_payload(scenario: GoalScenario) -> SetGoalPayload:
    """Build the `set_goal` payload the scenario states.

    Args:
        scenario: The journey whose goal is stated.

    Returns:
        The validated payload carrying the provenance its goal type allows.
    """
    fields: dict[str, object] = {
        "type": scenario.goal_type,
        "title": scenario.title,
        "outcome": scenario.outcome,
        "expected_version": None,
    }
    if scenario.goal_type is GoalType.ROLE:
        fields["job_snapshot_ref"] = JOB_SNAPSHOT
    else:
        fields["template_slug"] = scenario.template_slug
    return SetGoalPayload.model_validate(fields)


def _revise(composed: BoundI2I4Composition, scenario: GoalScenario, goal: Goal) -> Goal:
    """Apply the one target revision this scenario states, through the facade.

    A role journey removes one employer target, which is the revision the card requires to stay
    uncovered; a new-stack journey adds one canonical skill the reviewed template does not carry,
    which is the target the card requires to reach the gap and the path. The project journey states
    no revision, so its goal is returned unchanged and the chain still runs every other stage.

    Args:
        composed: The bound composition the revision dispatches through.
        scenario: The journey whose revision is stated.
        goal: The goal version the revision is asserted against.

    Returns:
        The revised goal version, or the stated one when the scenario revises nothing.
    """
    scope = _scope(scenario.journey_id)
    if scenario.goal_type is GoalType.NEW_STACK:
        return _execute(
            composed,
            EDIT_GOAL_TARGETS,
            scope,
            EditGoalTargetsPayload(
                add_skill_ids=(LEARNER_ADDED_SKILL,),
                learner_action="Build one small job and explain where the request key is stored.",
                expected_version=goal.version,
            ),
            Goal,
        )
    if scenario.removal_skill is None:
        return goal
    return _execute(
        composed,
        EDIT_GOAL_TARGETS,
        scope,
        EditGoalTargetsPayload(
            remove_skill_ids=(scenario.removal_skill,), expected_version=goal.version
        ),
        Goal,
    )


def _run_journey(engine: Engine, scenario: GoalScenario) -> ServedJourney:
    """Drive the whole chain for one goal kind through the factory's facade.

    The stages run in the order the card states them. Two of them are this module's own decision and
    are named where they happen: the reviewed analyses the planner freezes, and filing the first
    derived path version through its real adapter because no registered operation does it.

    Args:
        engine: This test's engine over the migrated database.
        scenario: The goal kind the journey runs for.

    Returns:
        Every document the journey served, including the gap re-derived after the judgement.

    Raises:
        RolewardError: Any typed failure an operation raises, unchanged, so a broken seam fails
            where the chain reaches it instead of being swallowed.
    """
    scope = _scope(scenario.journey_id)
    _seed_journey(engine, scenario)
    composed = _compose(engine, scenario)

    profile = _execute(
        composed,
        SAVE_SKILL_PROFILE,
        scope,
        SaveSkillProfilePayload(skills=_profile_skills(scenario), expected_version=None),
        SkillProfileVersion,
    )
    stated = _execute(composed, SET_GOAL, scope, _goal_payload(scenario), Goal)
    goal = _revise(composed, scenario, stated)
    gap = _execute(composed, DERIVE_GOAL_GAP, scope, DeriveGoalGapPayload(), GoalGap)
    path = _execute(
        composed, DERIVE_LEARNING_PATH, scope, DeriveLearningPathPayload(), SkillPathVersion
    )
    # Finding F-I5-GOLDEN-01: the derivation returns version 1 without writing it, and no
    # registered operation files a first path version, so the real adapter files it here. Every
    # value the row contains was derived by the engine on the line above.
    SqliteSkillPathStore(engine).store_path(
        scope, path, watermark=gap.watermark, stored_at=FIRST_INSTANT
    )
    suffix = scenario.goal_type.value
    # The plan step is the registered operation's own answer, dispatched through the facade exactly
    # as the mounted route's client dispatches it (finding F-I5-GOLDEN-03).
    generated = _generate_plan(composed, scenario, replay_key=f"golden-plan-{suffix}")
    draft = generated.plan
    assert draft.approval_state.value == "proposed"
    activity = _scheduled_activity(draft, scenario)
    objective = _objective_of(engine, scope, activity)
    rubric = _rubric_of(engine, scope, activity)
    assert rubric in generated.rubrics
    plan = _execute(
        composed,
        APPROVE_PLAN,
        scope,
        ApprovePlanPayload(
            replay_key=f"golden-approval-{suffix}",
            plan_id=draft.id,
            plan_version=draft.version,
            acknowledge_uncovered=True,
        ),
        PlanVersion,
    )
    assert generated.schedule.feasible and generated.schedule.complete, (
        "the deterministic scheduler placed every proposed activity inside the declared capacity"
    )
    pack = _execute(
        composed,
        PREPARE_SOURCE_PACK,
        scope,
        PrepareSourcePackPayload(
            replay_key=f"golden-pack-{suffix}",
            plan_id=plan.id,
            plan_version=plan.version,
            activity_id=activity.id,
        ),
        LessonSourcePack,
    )
    pack_ref = SourcePackRef(pack_id=pack.id, version=pack.version)
    lesson = _execute(
        composed,
        MATERIALISE_LESSON,
        scope,
        MaterialiseLessonPayload(
            replay_key=f"golden-lesson-{suffix}",
            activity_id=activity.id,
            pack=pack_ref,
            accept_limited_pack=True,
        ),
        Lesson,
    )
    session = _execute(
        composed,
        START_SESSION,
        scope,
        StartSessionPayload(
            replay_key=f"golden-session-{suffix}",
            activity_id=activity.id,
            lesson_version=lesson.version,
            pack=pack_ref,
        ),
        StudySession,
    )
    _execute(
        composed,
        RECORD_EXPOSURE,
        scope,
        RecordExposurePayload(
            replay_key=f"golden-exposure-{suffix}",
            objective_id=objective.id,
            source_ids=pack.selected_snapshot_ids,
        ),
        Evidence,
    )
    attempt = _execute(
        composed,
        SUBMIT_ATTEMPT,
        scope,
        SubmitAttemptPayload(
            replay_key=f"golden-attempt-{suffix}",
            activity_id=activity.id,
            session_id=session.id,
            lesson_version=lesson.version,
            rubric_id=rubric.id,
            rubric_version=rubric.version,
            response=ATTEMPT_RESPONSE,
            assistance=AssistanceLevel.UNASSISTED,
        ),
        Attempt,
    )
    evaluation = _execute(
        composed,
        ASSESS_ATTEMPT,
        scope,
        AssessAttemptPayload(replay_key=f"golden-assessment-{suffix}", attempt_id=attempt.id),
        Evaluation,
    )
    settled_gap = _execute(composed, DERIVE_GOAL_GAP, scope, DeriveGoalGapPayload(), GoalGap)
    # The path is re-derived after the plan exists, so its steps carry the activity links the
    # approved plan added. The pre-plan derivation above is the document the learner first reviewed;
    # this one is the settled document a restart must reproduce exactly.
    settled_path = _execute(
        composed, DERIVE_LEARNING_PATH, scope, DeriveLearningPathPayload(), SkillPathVersion
    )
    progress_check = _execute(composed, GET_PROGRESS, scope, GetProgressPayload(), ProgressCheck)
    report = ProgressReportService(
        paths=SqlitePathProgressStore(engine), skills=SqliteProjectionStore(engine)
    ).read(scope)
    export = _execute(
        composed,
        EXPORT_JOURNEY,
        scope,
        ExportJourneyPayload(replay_key=f"golden-export-{suffix}"),
        JourneyExport,
    )
    return ServedJourney(
        profile=profile,
        goal=goal,
        gap=gap,
        path=path,
        settled_path=settled_path,
        plan=plan,
        lesson=lesson,
        attempt=attempt,
        evaluation=evaluation,
        settled_gap=settled_gap,
        progress_check=progress_check,
        progress_report=report,
        export=export,
    )


def _scheduled_activity(plan: PlanVersion, scenario: GoalScenario) -> Activity:
    """Return the one assessed activity the plan schedules for the scenario's objective.

    Args:
        plan: The approved plan version.
        scenario: The journey whose objective the activity advances.

    Returns:
        The scheduled activity.

    Raises:
        AssertionError: If the plan schedules no activity for the objective, which would mean the
            approved plan does not teach the skill this journey proves.
    """
    objective_id = f"objective:{scenario.objective_key}"
    for week in plan.weeks:
        for activity in week.activities:
            if objective_id in activity.objective_ids:
                return activity
    raise AssertionError("the approved plan schedules no activity for the journey's objective")


def _objective_of(engine: Engine, scope: Scope, activity: Activity) -> LearningObjective:
    """Read the one objective an activity advances.

    Args:
        engine: This test's engine.
        scope: Journey-scoped authorisation.
        activity: The scheduled activity.

    Returns:
        The stored objective record.

    Raises:
        AssertionError: If the record is not a `LearningObjective`, which would mean the plan
            committed another document under an objective identifier.
    """
    payload = SqliteRecordStore(engine).read(scope, activity.objective_ids[0]).payload
    assert isinstance(payload, LearningObjective)
    return payload


def _rubric_of(engine: Engine, scope: Scope, activity: Activity) -> Rubric:
    """Read the frozen rubric that judges one activity.

    Args:
        engine: This test's engine.
        scope: Journey-scoped authorisation.
        activity: The scheduled activity.

    Returns:
        The rubric record frozen for that activity.

    Raises:
        AssertionError: If no rubric or more than one rubric judges the activity, because an
            attempt's rubric version would then be ambiguous.
    """
    rubrics = [
        record.payload
        for record in SqliteRecordStore(engine).list(scope, RecordType.RUBRIC)
        if isinstance(record.payload, Rubric) and record.payload.activity_id == activity.id
    ]
    assert len(rubrics) == 1
    return rubrics[0]


def _gap_item(gap: GoalGap, skill_id: str) -> GoalGapItem:
    """Return the one gap item reporting a skill.

    Args:
        gap: The derived gap document.
        skill_id: Canonical skill the item reports.

    Returns:
        The matching item.

    Raises:
        AssertionError: If the gap reports that skill no times or more than once, because the
            contract guarantees exactly one item per skill and a missing one would mean the
            closure never included it.
    """
    matching = [item for item in gap.items if item.skill_id == skill_id]
    assert len(matching) == 1
    return matching[0]


def _json(document: StrictModel) -> str:
    """Serialise one contract document to its exact JSON bytes.

    Args:
        document: The validated contract document.

    Returns:
        The canonical JSON text, so two documents are compared by bytes rather than by shape.
    """
    return document.model_dump_json()


def _report_json(report: ProgressReport) -> str:
    """Serialise the US-14 report to one canonical JSON text.

    Args:
        report: The dataclass report the read returned. It is a plain data record rather than a
            contract document, so it is encoded from its own fields with a fixed key order instead
            of through the contract encoder.

    Returns:
        The canonical JSON text, so two reports are compared by bytes rather than by shape.
    """
    return json.dumps(asdict(report), ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _generate_plan(
    composed: BoundI2I4Composition, scenario: GoalScenario, *, replay_key: str
) -> PlanGenerationResult:
    """Generate one draft plan by dispatching the registered operation through the facade.

    The card this module belongs to fixed finding F-I5-GOLDEN-03: the catalogue registers
    `PlanGenerationResult` as `generate_plan`'s result model and the composed handler used to answer
    with the bare `PlanVersion`, so the facade refused that handler's return value and this test had
    to drive `PlanGenerator` around the operation. The handler now returns the registered model, and
    this function therefore dispatches `generate_plan` exactly as the mounted route's client does:
    no generator is built here, no store is called directly and no run is pinned by the test.

    Args:
        composed: The bound composition whose facade the operation is dispatched through.
        scenario: The journey the plan is generated for.
        replay_key: Replay key the draft is filed under.

    Returns:
        The `PlanGenerationResult` the operation published: the draft plan, the proposal it was
        scheduled from, its frozen rubrics, the eight-section document and the schedule verdict.
    """
    return _execute(
        composed,
        GENERATE_PLAN,
        _scope(scenario.journey_id),
        GeneratePlanPayload(replay_key=replay_key),
        PlanGenerationResult,
    )


def _row_count(engine: Engine, table: Table) -> int:
    """Count the rows of one table of this database.

    Args:
        engine: This test's engine.
        table: The table to count, so the count cannot widen to another family.

    Returns:
        The number of stored rows in that table.
    """
    with read_transaction(engine) as connection:
        return connection.execute(select(func.count()).select_from(table)).scalar_one()


# --- The three journeys -------------------------------------------------------------------------


@pytest.mark.parametrize("scenario", SCENARIOS, ids=_SCENARIO_IDS)
def test_the_journey_reaches_every_stage_for_one_goal_kind(
    engine: Engine, scenario: GoalScenario
) -> None:
    """Every stage of profile → goal → gap → path → plan → lesson → attempt → progress → export."""
    served = _run_journey(engine, scenario)

    # The profile and the goal are the versions the chain wrote, and the goal pins the provenance
    # its type allows: a role goal pins no template, and a template goal pins the reviewed slug and
    # the document version the catalogue serves rather than one a caller claimed.
    assert served.profile.version == 1
    assert served.profile.skills[0].skill_id == scenario.profile_skill
    assert served.goal.type is scenario.goal_type
    bases = {target.basis for target in served.goal.targets}
    if scenario.goal_type is GoalType.ROLE:
        assert served.goal.template_slug is None
        assert bases == {TargetBasis.JOB_REQUIREMENT}
        # The one target the learner removed is gone from the revised goal and nothing else is.
        assert scenario.removal_skill not in {target.skill_id for target in served.goal.targets}
    else:
        assert served.goal.template_slug == scenario.template_slug
        assert served.goal.template_version == _catalog().template_version()
        # A template goal's targets carry the basis of the template type it was reviewed for, and a
        # new-stack goal also carries the one target the learner added.
        expected_basis = (
            TargetBasis.PROJECT_TEMPLATE
            if scenario.goal_type is GoalType.PROJECT
            else TargetBasis.STACK_TEMPLATE
        )
        assert bases - {TargetBasis.LEARNER_ADDED} == {expected_basis}
        assert (TargetBasis.LEARNER_ADDED in bases) is (scenario.goal_type is GoalType.NEW_STACK)
    # The gap and the path pin the versions they were derived from, and the path is a real document
    # with steps for the skill the goal needs and the plan covers.
    assert served.gap.goal_version == served.goal.version
    assert served.gap.graph_version == _catalog().graph_version()
    assert served.path.goal_version == served.goal.version
    assert served.path.profile_version == served.profile.version
    assert served.path.steps, "the derived path carries at least one step"
    # The plan is approved, the lesson pins the pack the activity was prepared for, and the attempt
    # was judged: three authoritative documents, each read back from storage.
    assert served.plan.approval_state.value == "approved"
    assert served.lesson.pack == SourcePackRef(
        pack_id=served.lesson.pack.pack_id, version=served.lesson.pack.version
    )
    assert served.attempt.attempt_number == 1
    assert served.evaluation.attempt_id == served.attempt.id
    # The gap reports the four closed states with counts that describe its own item list, and the
    # step fold reports one entry per step of the stored path.
    assert served.settled_gap.target_count == len(served.goal.targets)
    assert {step.step_key for step in served.progress_check.steps} >= {
        step.step_key for step in served.path.steps
    }
    # Progress and export are non-empty documents at the approved plan version.
    assert served.progress_check.path_version == served.path.version
    assert served.progress_report.plan_version == served.plan.version
    assert served.export.plan_version == served.plan.version
    assert served.export.content_hash
    assert len(served.export.sections) == 8


@pytest.mark.parametrize("scenario", SCENARIOS, ids=_SCENARIO_IDS)
def test_a_reopened_composition_serves_identical_documents(
    migrated_db_path: Path, engine: Engine, scenario: GoalScenario
) -> None:
    """A second composition over the same file serves the same gap, path, progress and export.

    The journey is completed, its composition and engine are closed, and a fresh engine and
    composition reopen the same database file. Every document that can be re-served is then compared
    byte for byte with the document the first run produced, which is the restart claim: equality of
    documents, not of shape.
    """
    served = _run_journey(engine, scenario)
    engine.dispose()
    reopened = create_sqlite_engine(migrated_db_path)
    try:
        composed = _compose(reopened, scenario)
        scope = _scope(scenario.journey_id)
        gap = _execute(composed, DERIVE_GOAL_GAP, scope, DeriveGoalGapPayload(), GoalGap)
        path = _execute(
            composed, DERIVE_LEARNING_PATH, scope, DeriveLearningPathPayload(), SkillPathVersion
        )
        check = _execute(composed, GET_PROGRESS, scope, GetProgressPayload(), ProgressCheck)
        report = ProgressReportService(
            paths=SqlitePathProgressStore(reopened), skills=SqliteProjectionStore(reopened)
        ).read(scope)
        export = _execute(
            composed,
            EXPORT_JOURNEY,
            scope,
            ExportJourneyPayload(replay_key=f"golden-export-replay-{scenario.goal_type.value}"),
            JourneyExport,
        )
    finally:
        reopened.dispose()
    assert _json(gap) == _json(served.settled_gap)
    assert _json(path) == _json(served.settled_path)
    assert _json(check) == _json(served.progress_check)
    assert _report_json(report) == _report_json(served.progress_report)
    assert _json(export) == _json(served.export)


@pytest.mark.parametrize("scenario", SCENARIOS, ids=_SCENARIO_IDS)
def test_no_asserted_document_carries_a_percentage_or_a_verdict(
    engine: Engine, scenario: GoalScenario
) -> None:
    """The gap, the progress report and the export claim no rate, no mastery and no hiring odds."""
    served = _run_journey(engine, scenario)
    documents: tuple[str, ...] = (
        served.settled_gap.model_dump_json(),
        _report_json(served.progress_report),
        served.export.markdown,
    )
    # No document may assert a rate or a verdict. The scan therefore reads every *sentence* that
    # names a claim family and requires it to be the document's own refusal: the export states in
    # its own words that a completion is "never mastery" and that it "reports no hiring
    # probability", and those disclaimers are the honesty this test protects rather than a defect.
    # A sentence that names the family without such a word is the claim itself.
    # `score` alone is excluded on purpose: the export's own instruction to the learner is to
    # "score each attempt against the criteria", which is a rubric instruction and not a verdict
    # about the person. The three families below are the claims the documents must refuse.
    claims = ("mastery", "hiring", "percent", "confidence")
    refusals = ("no ", "not ", "never", "nothing", "none", "refuses", "refused")
    for text in documents:
        for sentence in re.split(r"(?<=[.!?:])\s+|\n", text):
            folded = sentence.casefold()
            named = [claim for claim in claims if claim in folded]
            if not named:
                continue
            assert any(word in folded for word in refusals), (
                f"an asserted sentence names {named[0]!r} without refusing it: {sentence!r}"
            )
    # No document carries a numeric percentage anywhere, in prose or in a rendered table.
    for text in documents:
        assert re.search(r"\d+(\.\d+)?\s?%", text) is None
    # The progress report is integers, counts and identifiers only: no member is a rate, a share or
    # a score, which is US-14's first acceptance criterion rather than a formatting preference.
    for name, value in asdict(served.progress_report).items():
        assert not isinstance(value, float), f"progress report field {name!r} is a float"
    # Every gap item names exactly one closed state, and the four counts are counts of those items.
    assert served.settled_gap.evidenced_count + served.settled_gap.missing_count + (
        served.settled_gap.unknown_count + served.settled_gap.self_reported_count
    ) == len(served.settled_gap.items)
    # Every gap state is a member of the closed four-state vocabulary, and the counts describe the
    # items rather than a rate: no member of the document is a share of another.
    assert {item.state for item in served.settled_gap.items} <= set(GoalGapState)


# --- The two honesty proofs, in the journey that has an advert ----------------------------------


def test_a_removed_employer_target_stays_uncovered_and_its_requirement_is_kept(
    engine: Engine,
) -> None:
    """A target the learner removes is uncovered in both gaps and its requirement survives.

    The role journey states the advert's four requirements as targets, removes one, and derives the
    gap at both goal versions. At version 1 the removed skill is an item with the `job_requirement`
    basis and no evidence; at version 2 the goal no longer carries the target, so it leaves the
    closure entirely — while the employer's requirement record is still stored unchanged and no
    evidence record covers it at either version.
    """
    scenario = SCENARIOS[0]
    served = _run_journey(engine, scenario)
    scope = _scope(scenario.journey_id)
    composed = _compose(engine, scenario)
    # The gap derived from the goal version the learner stated, before the removal, is what reports
    # the employer target at all; the settled gap above is the one after it.
    before = _execute(
        composed,
        DERIVE_GOAL_GAP,
        scope,
        DeriveGoalGapPayload(goal_version=1),
        GoalGap,
    )
    # The gap derived from the revised goal does not carry the removed target, and the goal version
    # the learner stated still does: removing a target is a new version, never a rewrite.
    assert REMOVED_SKILL not in {item.skill_id for item in served.gap.items}
    stored_requirement = SqliteRecordStore(engine).read(scope, ROLE_REQUIREMENTS[REMOVED_SKILL])
    assert stored_requirement.version == 1
    # No evidence record names the removed skill, so nothing can report it as demonstrated.
    evidence = [
        record.payload
        for record in SqliteRecordStore(engine).list(scope, RecordType.EVIDENCE)
        if isinstance(record.payload, Evidence) and record.payload.skill_id == REMOVED_SKILL
    ]
    assert evidence == []
    # The gap derived before the removal still reports the skill, with the employer basis it had,
    # and it is not evidenced: nothing was gathered about it, so the contract reports `unknown`
    # rather than a confirmed gap, and either way no accepted work covers the employer target.
    removed_item = _gap_item(before, REMOVED_SKILL)
    assert removed_item.basis is TargetBasis.JOB_REQUIREMENT
    assert removed_item.state is GoalGapState.UNKNOWN
    assert removed_item.state is not GoalGapState.EVIDENCED
    assert removed_item.evidence_ids == ()


def test_a_self_report_never_demonstrates_even_after_an_assessed_pass(engine: Engine) -> None:
    """A self-reported target stays `self_reported` while a different skill is demonstrated.

    The learner saves a profile claiming one skill, the journey's attempt demonstrates another, and
    the settled gap still reports the claimed skill as `self_reported` with no evidence attached, so
    a self-report is never promoted by adjacent assessment work.
    """
    scenario = SCENARIOS[0]
    served = _run_journey(engine, scenario)
    claimed = _gap_item(served.settled_gap, SELF_REPORTED_SKILL)
    demonstrated = _gap_item(served.settled_gap, ROLE_LESSON_SKILL)
    assert claimed.state is GoalGapState.SELF_REPORTED
    assert claimed.evidence_ids == ()
    assert demonstrated.state is GoalGapState.EVIDENCED
    assert demonstrated.evidence_ids
    # The two states are separate members of the same document, so the claimed skill stays visible
    # and unvalidated rather than being folded into the demonstrated one.
    assert claimed.state is not demonstrated.state


# --- The learner-added target, in the new-stack journey -----------------------------------------


def test_a_learner_added_target_reaches_the_gap_and_the_path(engine: Engine) -> None:
    """An added canonical skill is a `learner_added` gap item and a real step of the path.

    The new-stack template does not carry this skill, so it is present only because the learner
    added it. Both the gap derived at that goal version and the path ordered from it must carry it,
    and its target must claim no employer provenance.
    """
    scenario = SCENARIOS[2]
    served = _run_journey(engine, scenario)
    added = _gap_item(served.gap, LEARNER_ADDED_SKILL)
    assert added.basis is TargetBasis.LEARNER_ADDED
    target = next(
        target for target in served.goal.targets if target.skill_id == LEARNER_ADDED_SKILL
    )
    assert target.basis is TargetBasis.LEARNER_ADDED
    assert target.source_ref is None and target.source_version is None
    assert {step.skill_id for step in served.path.steps} >= {LEARNER_ADDED_SKILL}
    # The template's own targets are still labelled from the template, so the addition widened the
    # goal without relabelling anything the reviewed document asked for.
    assert any(target.basis is TargetBasis.STACK_TEMPLATE for target in served.goal.targets)


# --- The substitute is not a bypass -------------------------------------------------------------


def test_a_proposal_naming_an_uncatalogued_target_fails_the_journey(engine: Engine) -> None:
    """A schema-valid proposal the reviewed catalogue refuses ends the run and writes no plan.

    The substitute gateway returns a proposal whose objective targets a skill no reviewed entry
    holds. Only the engine's own gate can refuse it, so the refusal proves the proposals this module
    authors travel through the same validation a provider's answer does.
    """
    scenario = SCENARIOS[1]
    scope = _scope(scenario.journey_id)
    _seed_journey(engine, scenario)
    composed = _compose(engine, scenario, gateway=RetargetedGateway(scenario))
    _execute(
        composed,
        SAVE_SKILL_PROFILE,
        scope,
        SaveSkillProfilePayload(skills=_profile_skills(scenario), expected_version=None),
        SkillProfileVersion,
    )
    _execute(composed, SET_GOAL, scope, _goal_payload(scenario), Goal)

    with pytest.raises(ProviderFailure):
        _execute(
            composed,
            GENERATE_PLAN,
            scope,
            GeneratePlanPayload(replay_key="golden-plan-refused"),
            PlanGenerationResult,
        )

    # Nothing was committed: no plan document was filed and no plan record was written, so the
    # refused proposal left no authoritative trace beyond the recorded failed attempt.
    assert _row_count(engine, PLAN_DOCUMENTS) == 0
    plans = [record for record in SqliteRecordStore(engine).list(scope, RecordType.PLAN)]
    assert plans == []


# --- The finding this card fixes: generate_plan answers through the facade ----------------------


@pytest.mark.parametrize("scenario", SCENARIOS, ids=_SCENARIO_IDS)
def test_generate_plan_answers_through_the_facade_with_the_published_result(
    engine: Engine, scenario: GoalScenario
) -> None:
    """`generate_plan` answers through the facade with the document the mounted route publishes.

    Finding F-I5-GOLDEN-03 was that the catalogue registers `PlanGenerationResult` while the
    composed handler returned the bare `PlanVersion`, so the facade refused the handler's answer and
    the mounted route had to call the generator directly. The operation now satisfies its own
    registration: dispatching it through the facade returns a validated envelope whose result is a
    `PlanGenerationResult`, and that result is the same document the draft routes read — one plan
    version, the proposal it was scheduled from, one rubric per assessed activity, an eight-section
    document, and a schedule verdict.
    """
    scope = _scope(scenario.journey_id)
    _seed_journey(engine, scenario)
    composed = _compose(engine, scenario)
    _execute(
        composed,
        SAVE_SKILL_PROFILE,
        scope,
        SaveSkillProfilePayload(skills=_profile_skills(scenario), expected_version=None),
        SkillProfileVersion,
    )
    _execute(composed, SET_GOAL, scope, _goal_payload(scenario), Goal)

    payload = GeneratePlanPayload(replay_key=f"golden-facade-{scenario.goal_type.value}")
    envelope = composed.composition.facade.execute(
        GENERATE_PLAN, scope, payload, OperationOptions()
    )

    # The facade validated the handler's answer against the registered model, which is exactly what
    # it could not do before this card: a bare PlanVersion raised here instead.
    assert envelope.operation == GENERATE_PLAN
    assert envelope.status is OperationStatus.COMPLETE
    published = PlanGenerationResult.model_validate(envelope.result)
    assert published.plan.approval_state.value == "proposed"
    assert published.plan.version == 1
    # The document describes the plan it returned and nothing else, so a reader of the result reads
    # the same version the routes serve.
    assert published.document.plan_id == published.plan.id
    assert published.document.plan_version == published.plan.version
    assert len(published.document.sections) == 8
    assert published.proposal.objectives
    assert all(rubric.activity_id for rubric in published.rubrics)
    activity = _scheduled_activity(published.plan, scenario)
    # The rubric the result publishes is the one the journey's later attempt names.
    assert [rubric.id for rubric in published.rubrics] == [_rubric_of(engine, scope, activity).id]

    # A retried request replays the pinned run and publishes the identical bytes, so the operation
    # is replayable through the facade rather than only around it.
    replay = composed.composition.facade.execute(GENERATE_PLAN, scope, payload, OperationOptions())
    assert replay.result == envelope.result
    assert _row_count(engine, PLAN_DOCUMENTS) == 1
    stored_plans = SqliteRecordStore(engine).list(scope, RecordType.PLAN)
    payloads = [record.payload for record in stored_plans]
    assert [payload.id for payload in payloads if isinstance(payload, PlanVersion)] == [
        published.plan.id
    ]


# --- The premise this module's honesty rests on ------------------------------------------------


def test_the_committed_documents_are_accepted(engine: Engine) -> None:
    """The seed, graph and templates this build serves are accepted, so no test copy is needed.

    A `pending_review` graph or template set would make the product's gap and path answer
    `not_covered` until CP14 instead of deriving anything, which would change what every journey
    above proves. The premise is asserted here rather than assumed, so a revocation fails this test
    where it states the premise.
    """
    del engine
    catalog = _catalog()
    assert catalog.seed.review_status is KnowledgeStatus.ACCEPTED
    assert catalog.graph.review_status is KnowledgeStatus.ACCEPTED
    assert catalog.templates.review_status is KnowledgeStatus.ACCEPTED
    assert catalog.review_status() is KnowledgeStatus.ACCEPTED
