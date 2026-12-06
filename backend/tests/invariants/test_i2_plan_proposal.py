"""Invariants of planner proposal validation (card I2.02; Engine Spec §5.2; IDD §7.2; ADR-009).

`validate_plan_proposal` is the gate a `PlanProposal` passes before anything is scheduled from it.
These tests are the gate for what the card makes that gate hold, and each name states the behaviour
it pins rather than the function it calls.

**Catalog membership.** Every objective target must be a member of the reviewed catalogue version
the generation pinned, which arrives as an argument so the same proposal is refused or accepted by
the catalogue it is given. A `ProposedRubric` carries no target of its own — it judges the activity
it is attached to — so a rubric's target set is that activity's objective set, which this rule
covers.

**Observable criteria.** Every objective criterion and every rubric's observable evidence must name
a behaviour an assessor can see; a statement that restates "understanding", and a statement with no
action at all, are both refused.

**Activity completeness.** Every activity carries a deliverable, a positive integer minute budget,
at least one declared objective and prerequisites that exist.

**Rubric integrity.** Criteria ids are unique inside a rubric, one rubric identifier names one
rubric, at least one criterion is required, and every criterion states observable evidence.

**Claims and prose.** A mastery, readiness or hiring-probability claim anywhere in the proposal is
refused rather than stripped, and a narrative or assumption carrying markup that would render as
structure or HTML is refused. A criterion that *forbids* a mastery claim is not itself a claim,
which is why the claim vocabulary is phrase-based.

**Unchanged output, typed refusals, purity.** A valid proposal comes back as the same object, so
validation cannot quietly rewrite the planner's output. Every refusal is a
`ContractValidationError` carrying the field path a caller repairs. The gate reads no clock, file,
socket or model, and the same proposal yields the same outcome every time.

Every fixture here is synthetic: the committed scripted planner response, and small proposals
derived from it by copying one field. Nothing here calls a provider, reads a clock or touches
storage.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Final

import pytest

from roleward.adapters.llm.scripted import PROMPTS_ROOT
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.knowledge import ContractValidationError
from roleward.engine.contracts.planning import (
    PlanNarrative,
    PlanProposal,
    ProposedActivity,
    ProposedObjective,
    ProposedRubric,
    RubricCriterion,
)
from roleward.engine.runtime.knowledge_seed import load_committed_seed
from roleward.engine.runtime.planning import ProposalRefusal, validate_plan_proposal

#: Task slug of the planner prompt family the scripted proposal is recorded under.
PLANNER_TASK: Final[str] = "planner"

#: Prompt version of the scripted planner asset, which is the version the milestone ships.
PROMPT_VERSION: Final[str] = "v1"

#: The recorded planner response the milestone's plan generation reads.
PLANNER_RESPONSE: Final[Path] = (
    PROMPTS_ROOT / "tasks" / PLANNER_TASK / PROMPT_VERSION / "response-backend-01.json"
)

#: Audit events that would mean the gate touched something outside its arguments.
EFFECT_EVENT_PREFIXES: Final[tuple[str, ...]] = ("open", "socket.", "subprocess.", "os.system")

#: Keys and identifiers of the small hand-built proposal, one per record a rubric needs.
OBJECTIVE_KEY: Final[str] = "request-keys"
ACTIVITY_KEY: Final[str] = "design-request-keys"
RUBRIC_ID: Final[str] = "rubric:request-keys-design"
CRITERION_ID: Final[str] = "rubric:request-keys-durable-store"

#: A target the committed reviewed catalogue contains, used by the hand-built proposal.
REVIEWED_SKILL: Final[str] = "skill:api-idempotency"

#: A concept target the committed reviewed catalogue contains, proving the rule is not skill-only.
REVIEWED_CONCEPT: Final[str] = "concept:dependency-inversion-principle"

#: A criterion that names observable behaviour, so a fixture can vary exactly one other field.
OBSERVABLE_CRITERION: Final[str] = (
    "The design names the store the request key lives in and states which instance may read it."
)


def _reviewed_catalogue() -> frozenset[str]:
    """Return the canonical identifiers of the committed reviewed catalogue.

    Reading the seed is the test's own I/O; the gate under test receives the identifiers as an
    argument and reads nothing itself.

    Returns:
        Every reviewed catalogue identifier, as the generation's pin would freeze them.
    """
    return frozenset(load_committed_seed().by_id)


def _scripted_proposal() -> PlanProposal:
    """Return the committed scripted planner proposal, parsed by its strict model.

    Returns:
        The proposal the milestone's planner records for the `backend-01` scenario.
    """
    document: object = json.loads(PLANNER_RESPONSE.read_text(encoding="utf-8"))
    return PlanProposal.model_validate(document)


def _criterion(
    identifier: str = CRITERION_ID,
    *,
    statement: str = "Names the store the request key lives in and who can read it.",
    evidence: str = "The design names the store and states that another instance reads the key.",
    required: bool = True,
    critical: bool = False,
) -> RubricCriterion:
    """Build one proposed rubric criterion with observable evidence.

    Args:
        identifier: Canonical `rubric:` criterion identifier.
        statement: What the learner must show, as the learner reads it.
        evidence: What the assessor points at in the submitted work.
        required: Whether the criterion must be met for a full pass.
        critical: Whether failing it fails the assessment; only valid on a required criterion.

    Returns:
        The criterion record.
    """
    return RubricCriterion(
        id=identifier,
        statement=statement,
        observable_evidence=evidence,
        required=required,
        critical=critical,
    )


def _rubric(
    identifier: str = RUBRIC_ID,
    *,
    criteria: tuple[RubricCriterion, ...] | None = None,
) -> ProposedRubric:
    """Build one proposed rubric over observable criteria.

    Args:
        identifier: Canonical `rubric:` identifier of the rubric itself.
        criteria: Criteria to state, or `None` for one observable required criterion.

    Returns:
        The proposed rubric.
    """
    return ProposedRubric(
        id=identifier,
        version="1",
        criteria=criteria if criteria is not None else (_criterion(),),
    )


def _objective(
    key: str = OBJECTIVE_KEY,
    *,
    target: str = REVIEWED_SKILL,
    criteria: tuple[str, ...] = (OBSERVABLE_CRITERION,),
    essential: bool = True,
) -> ProposedObjective:
    """Build one proposed objective over an observable criterion.

    Args:
        key: Call-scoped proposal key activities reference.
        target: Canonical skill or concept the objective is about.
        criteria: Criteria that decide whether the objective was met.
        essential: Whether the plan is complete only with this objective covered.

    Returns:
        The proposed objective.
    """
    return ProposedObjective(
        key=key,
        target_id=target,
        observable_action="Design a write path whose repeated request leaves one stored outcome.",
        depth="explain and apply",
        essential=essential,
        criteria=criteria,
    )


def _activity(
    key: str = ACTIVITY_KEY,
    *,
    objectives: tuple[str, ...] = (OBJECTIVE_KEY,),
    deliverable: str = "A design note naming the store and the transaction boundary.",
    rationale: str = "The frozen analysis records idempotency as a confirmed gap.",
    depends_on: tuple[str, ...] = (),
    rubric: ProposedRubric | None = None,
) -> ProposedActivity:
    """Build one proposed activity with synthetic text and a positive integer estimate.

    Args:
        key: Call-scoped proposal key the activity is declared under.
        objectives: Objectives the activity advances.
        deliverable: What the learner produces.
        rationale: Why the activity is scheduled.
        depends_on: Activity keys that must finish first.
        rubric: Criteria the submission is judged against, or `None` when unassessed.

    Returns:
        The proposed activity, estimated at one hour.
    """
    return ProposedActivity(
        key=key,
        title="Design the idempotent write path",
        activity_type="project",
        objective_keys=objectives,
        minutes=60,
        deliverable=deliverable,
        rationale=rationale,
        depends_on_keys=depends_on,
        rubric=rubric,
    )


def _proposal(
    *,
    objectives: tuple[ProposedObjective, ...] | None = None,
    activities: tuple[ProposedActivity, ...] | None = None,
    narratives: tuple[PlanNarrative, ...] = (),
    assumptions: tuple[str, ...] = (),
) -> PlanProposal:
    """Build one small synthetic proposal that is valid unless a caller supplies a defect.

    Args:
        objectives: Objectives to declare, or `None` for one valid objective.
        activities: Activities to declare, or `None` for one valid activity with a rubric.
        narratives: Narrative records to carry; empty when the proposal states none.
        assumptions: Stated assumptions.

    Returns:
        The validated proposal, so a fixture that claims to be valid really is.
    """
    return PlanProposal(
        objectives=objectives if objectives is not None else (_objective(),),
        activities=(activities if activities is not None else (_activity(rubric=_rubric()),)),
        narratives=narratives,
        assumptions=assumptions,
    )


def _patched(proposal: PlanProposal, **changes: object) -> PlanProposal:
    """Return a copy of a proposal with the named fields replaced, without re-validating them.

    A copy is how a fixture reaches a field the strict model already refuses: `model_copy` performs
    no validation, which is the only way to prove the gate's own guard for that field.

    Args:
        proposal: Proposal to copy.
        **changes: Fields to replace, for example `activities` or `narratives`.

    Returns:
        The copied proposal.
    """
    return proposal.model_copy(update=dict(changes))


def _replaced[T](items: tuple[T, ...], position: int, item: T) -> tuple[T, ...]:
    """Return a tuple with one position replaced, keeping the declared order.

    Args:
        items: Objectives, activities or narratives in declaration order.
        position: Index to replace.
        item: Replacement record of the same type.

    Returns:
        The replaced tuple.
    """
    head = items[:position]
    tail = items[position + 1 :]
    return (*head, item, *tail)


@contextmanager
def _recording_effects() -> Generator[list[str]]:
    """Record file, socket and process audit events while the block runs.

    Yields:
        The list the hook appends to. `sys.addaudithook` cannot be removed once installed, so the
        hook stays for the session and records nothing outside this block.
    """
    events: list[str] = []
    active = {"recording": True}

    def observe(event: str, args: tuple[object, ...]) -> None:
        """Record one audit event whose name has a watched prefix.

        Args:
            event: Audit event name.
            args: Event arguments, ignored: the name is the whole signal for these prefixes.
        """
        del args
        if active["recording"] and any(
            event.startswith(prefix) for prefix in EFFECT_EVENT_PREFIXES
        ):
            events.append(event)

    sys.addaudithook(observe)
    try:
        yield events
    finally:
        active["recording"] = False


def _with_rubric(rubric: ProposedRubric) -> PlanProposal:
    """Return the small proposal with one rubric on its single activity.

    A rubric the strict model already refuses cannot be built into an activity, so the activity is
    copied with it: `model_copy` performs no validation, which is the only way to prove the gate's
    own guard for that field.

    Args:
        rubric: Rubric to attach, valid or deliberately malformed.

    Returns:
        The proposal carrying that rubric.
    """
    base = _proposal()
    return _patched(base, activities=(base.activities[0].model_copy(update={"rubric": rubric}),))


def _refusal(proposal: PlanProposal, reviewed: frozenset[str] | None = None) -> ProposalRefusal:
    """Validate a proposal that must be refused and return the refusal.

    Args:
        proposal: Proposal expected to fail one rule.
        reviewed: Reviewed catalogue to validate against, or `None` for the committed one.

    Returns:
        The typed refusal, so a test can assert its code, field and message.

    Raises:
        AssertionError: If the proposal validates, which would make the test's premise false.
    """
    catalogue = reviewed if reviewed is not None else _reviewed_catalogue()
    with pytest.raises(ProposalRefusal) as caught:
        validate_plan_proposal(proposal, reviewed_target_ids=catalogue)
    return caught.value


def test_the_scripted_planner_proposal_validates_and_is_returned_unchanged() -> None:
    """The proposal the milestone ships passes whole, and validation returns the same object."""
    proposal = _scripted_proposal()
    reviewed = _reviewed_catalogue()

    validated = validate_plan_proposal(proposal, reviewed_target_ids=reviewed)

    assert validated is proposal
    assert validated == PlanProposal.model_validate(json.loads(PLANNER_RESPONSE.read_text("utf-8")))
    assert [objective.target_id for objective in validated.objectives] == [
        "skill:http-conditional-requests",
        "skill:api-idempotency",
        "skill:aspnet-core-dependency-injection",
        "skill:distributed-systems",
    ]


def test_the_gate_reads_the_catalogue_it_is_given_rather_than_a_built_in_list() -> None:
    """The same proposal passes against its pinned catalogue and fails against a narrowed one."""
    proposal = _scripted_proposal()
    reviewed = _reviewed_catalogue()
    target = proposal.objectives[0].target_id

    assert target in reviewed
    refusal = _refusal(proposal, reviewed - {target})

    assert refusal.code is ErrorCode.UNKNOWN_REFERENCE
    assert refusal.field == "objectives[api-reliability].target_id"
    assert target in str(refusal)


def test_a_concept_target_from_the_reviewed_catalogue_is_accepted() -> None:
    """A `concept:` target is as valid as a skill when the reviewed catalogue contains it."""
    proposal = _proposal(
        objectives=(_objective(target=REVIEWED_CONCEPT),), activities=(_activity(),)
    )

    assert REVIEWED_CONCEPT in _reviewed_catalogue()
    validated = validate_plan_proposal(proposal, reviewed_target_ids=_reviewed_catalogue())
    assert validated is proposal


def test_an_unreviewed_target_slug_is_refused_and_names_the_key_and_the_slug() -> None:
    """An invented slug is refused with `UNKNOWN_REFERENCE`, naming the objective and the slug."""
    proposal = _scripted_proposal()
    objective = proposal.objectives[1]
    defective = _patched(
        proposal,
        objectives=_replaced(
            proposal.objectives,
            1,
            objective.model_copy(update={"target_id": "skill:invented-slug"}),
        ),
    )

    refusal = _refusal(defective)

    assert refusal.code is ErrorCode.UNKNOWN_REFERENCE
    assert refusal.field == f"objectives[{objective.key}].target_id"
    assert objective.key in str(refusal)
    assert "skill:invented-slug" in str(refusal)


def test_a_criterion_that_restates_understanding_is_refused() -> None:
    """A criterion resting on a mental state cannot be judged, so the objective is refused."""
    proposal = _scripted_proposal()
    objective = proposal.objectives[0]
    defective = _patched(
        proposal,
        objectives=_replaced(
            proposal.objectives,
            0,
            objective.model_copy(
                update={"criteria": ("The design shows the learner understands request keys.",)}
            ),
        ),
    )

    refusal = _refusal(defective)

    assert refusal.code is ErrorCode.INVALID_DOCUMENT
    assert refusal.field == f"objectives[{objective.key}].criteria[0]"
    assert "mental state" in str(refusal)
    assert "request keys" not in str(refusal)


def test_a_criterion_that_names_no_observable_action_is_refused() -> None:
    """A criterion carrying no action names no behaviour, so it is refused rather than accepted."""
    proposal = _scripted_proposal()
    objective = proposal.objectives[0]
    defective = _patched(
        proposal,
        objectives=_replaced(
            proposal.objectives,
            0,
            objective.model_copy(update={"criteria": ("Idempotency, at working depth.",)}),
        ),
    )

    refusal = _refusal(defective)

    assert refusal.code is ErrorCode.INVALID_DOCUMENT
    assert refusal.field == f"objectives[{objective.key}].criteria[0]"
    assert "observable behaviour" in str(refusal)


def test_an_objective_without_a_criterion_is_refused() -> None:
    """An objective with no criterion could never be judged, so an empty tuple is refused."""
    proposal = _proposal()
    objective = proposal.objectives[0]
    defective = _patched(proposal, objectives=(objective.model_copy(update={"criteria": ()}),))

    refusal = _refusal(defective)

    assert refusal.code is ErrorCode.INVALID_DOCUMENT
    assert refusal.field == f"objectives[{OBJECTIVE_KEY}].criteria"
    assert "no criterion" in str(refusal)


def test_an_activity_without_a_deliverable_is_refused() -> None:
    """An activity a reviewer cannot inspect is refused, naming its deliverable field."""
    proposal = _proposal()
    activity = proposal.activities[0]
    defective = _patched(proposal, activities=(activity.model_copy(update={"deliverable": "   "}),))

    refusal = _refusal(defective)

    assert refusal.code is ErrorCode.INVALID_DOCUMENT
    assert refusal.field == f"activities[{activity.key}].deliverable"


@pytest.mark.parametrize("minutes", (0, -15, 12.5, True))
def test_an_activity_without_a_positive_integer_minute_budget_is_refused(minutes: object) -> None:
    """A zero, negative, fractional or boolean estimate is refused, naming the minutes field."""
    proposal = _proposal()
    activity = proposal.activities[0]
    defective = _patched(proposal, activities=(activity.model_copy(update={"minutes": minutes}),))

    refusal = _refusal(defective)

    assert refusal.code is ErrorCode.INVALID_DOCUMENT
    assert refusal.field == f"activities[{activity.key}].minutes"
    assert f"{minutes!r} minutes" in str(refusal)


def test_an_activity_without_an_objective_is_refused() -> None:
    """An activity that advances no objective would count as no coverage, so it is refused."""
    proposal = _proposal()
    activity = proposal.activities[0]
    defective = _patched(proposal, activities=(activity.model_copy(update={"objective_keys": ()}),))

    refusal = _refusal(defective)

    assert refusal.code is ErrorCode.INVALID_DOCUMENT
    assert refusal.field == f"activities[{activity.key}].objective_keys"


def test_an_activity_naming_an_undeclared_objective_is_refused() -> None:
    """An objective key nothing declares is an unresolved reference, named with the activity."""
    proposal = _proposal()
    activity = proposal.activities[0]
    defective = _patched(
        proposal, activities=(activity.model_copy(update={"objective_keys": ("ghost",)}),)
    )

    refusal = _refusal(defective)

    assert refusal.code is ErrorCode.UNKNOWN_REFERENCE
    assert refusal.field == f"activities[{activity.key}].objective_keys"
    assert "ghost" in str(refusal)


def test_an_activity_with_an_undeclared_prerequisite_is_refused() -> None:
    """A prerequisite the proposal does not declare could never be satisfied, so it is refused."""
    proposal = _proposal()
    activity = proposal.activities[0]
    defective = _patched(
        proposal, activities=(activity.model_copy(update={"depends_on_keys": ("ghost",)}),)
    )

    refusal = _refusal(defective)

    assert refusal.code is ErrorCode.UNKNOWN_REFERENCE
    assert refusal.field == f"activities[{activity.key}].depends_on_keys"
    assert "ghost" in str(refusal)


@pytest.mark.parametrize("group", ("objectives", "activities"))
def test_a_duplicate_key_is_refused_and_names_the_key(group: str) -> None:
    """A repeated objective or activity key is refused before anything resolves by that key."""
    proposal = _proposal()
    if group == "objectives":
        defective = _patched(proposal, objectives=(*proposal.objectives, proposal.objectives[0]))
        expected = f"objectives[{OBJECTIVE_KEY}].key"
    else:
        defective = _patched(proposal, activities=(*proposal.activities, proposal.activities[0]))
        expected = f"activities[{ACTIVITY_KEY}].key"

    refusal = _refusal(defective)

    assert refusal.code is ErrorCode.INVALID_DOCUMENT
    assert refusal.field == expected
    assert "twice" in str(refusal)


def test_a_rubric_criterion_identifier_is_unique_inside_its_rubric() -> None:
    """Two criteria judged under one identifier leave a verdict undefined, so it is refused."""
    criterion = _criterion()
    duplicate = _rubric().model_copy(update={"criteria": (criterion, criterion)})
    proposal = _with_rubric(duplicate)

    refusal = _refusal(proposal)

    assert refusal.code is ErrorCode.INVALID_DOCUMENT
    assert refusal.field == f"activities[{ACTIVITY_KEY}].rubric.criteria[{CRITERION_ID}].id"
    assert CRITERION_ID in str(refusal)


def test_a_rubric_without_criteria_is_refused() -> None:
    """A rubric that judges nothing would be frozen before an attempt, so it is refused."""
    empty = _rubric().model_copy(update={"criteria": ()})
    proposal = _with_rubric(empty)

    refusal = _refusal(proposal)

    assert refusal.code is ErrorCode.INVALID_DOCUMENT
    assert refusal.field == f"activities[{ACTIVITY_KEY}].rubric.criteria"


def test_a_rubric_without_a_required_criterion_is_refused() -> None:
    """A rubric whose criteria are all optional could never report a failure, so it is refused."""
    optional = _rubric(criteria=(_criterion(required=False),))
    proposal = _with_rubric(optional)

    refusal = _refusal(proposal)

    assert refusal.code is ErrorCode.INVALID_DOCUMENT
    assert refusal.field == f"activities[{ACTIVITY_KEY}].rubric.criteria"
    assert "required criterion" in str(refusal)


def test_two_activities_cannot_share_one_rubric_identifier() -> None:
    """One `rubric:` identifier names one frozen rubric, so a second activity cannot reuse it."""
    rubric = _rubric()
    second = _activity(key="apply-request-keys", rubric=rubric)
    proposal = _proposal(activities=(_activity(rubric=rubric), second))

    refusal = _refusal(proposal)

    assert refusal.code is ErrorCode.INVALID_DOCUMENT
    assert refusal.field == "activities[apply-request-keys].rubric.id"
    assert RUBRIC_ID in str(refusal)


def test_rubric_evidence_that_restates_a_mental_state_is_refused() -> None:
    """Evidence the assessor cannot point at is refused, naming the criterion's evidence field."""
    evidence = _rubric(
        criteria=(_criterion(evidence="A good grasp of the coordination question."),)
    )
    proposal = _proposal(activities=(_activity(rubric=evidence),))

    refusal = _refusal(proposal)

    assert refusal.code is ErrorCode.INVALID_DOCUMENT
    assert refusal.field == (
        f"activities[{ACTIVITY_KEY}].rubric.criteria[{CRITERION_ID}].observable_evidence"
    )
    assert "mental state" in str(refusal)


def test_a_criterion_that_forbids_a_mastery_claim_is_not_itself_a_claim() -> None:
    """A rubric criterion may forbid a claim; only the claim itself is refused (phrase rule)."""
    proposal = _scripted_proposal()
    # The criterion is stated here rather than read from the fixture, because which rubrics the
    # committed proposal freezes is a scenario decision (F-WEB-10) and this rule is the gate's
    # own. It is attached to the one rubric the committed plan freezes, so the phrase rule is
    # proved over the whole committed proposal and not only over a hand-built one.
    forbidding = _criterion(
        identifier="rubric:no-mastery-claim",
        statement="Makes no claim of professional mastery beyond the behaviour the answer shows.",
        evidence="The answer states what the learner does and claims nothing about the person.",
        required=False,
    )
    assessed = next(activity for activity in proposal.activities if activity.rubric is not None)
    rubric = assessed.rubric
    assert rubric is not None, "the committed proposal freezes the rubric this rule is proved on"
    extended = rubric.model_copy(update={"criteria": (*rubric.criteria, forbidding)})
    carrying = _patched(
        proposal,
        activities=tuple(
            activity.model_copy(update={"rubric": extended})
            if activity.key == assessed.key
            else activity
            for activity in proposal.activities
        ),
    )

    assert validate_plan_proposal(carrying, reviewed_target_ids=_reviewed_catalogue()) is carrying
    # The forbidding criterion survives validation unchanged, so the gate accepted it rather than
    # passing the proposal along after quietly dropping the sentence that forbids the claim.
    validated = next(activity for activity in carrying.activities if activity.key == assessed.key)
    assert validated.rubric is not None
    assert forbidding in validated.rubric.criteria


@pytest.mark.parametrize(
    ("claim", "family"),
    (
        ("The learner reaches mastery of the replay rule by week three.", "mastery"),
        ("After this plan the learner is job-ready for a backend role.", "readiness"),
        ("The hiring probability for this profile is high.", "hiring probability"),
    ),
)
def test_a_forbidden_claim_in_a_narrative_is_refused_not_stripped(claim: str, family: str) -> None:
    """A verdict about the person is refused, and the refusal never echoes the sentence."""
    proposal = _scripted_proposal()
    narrative = proposal.narratives[0]
    defective = _patched(
        proposal,
        narratives=_replaced(proposal.narratives, 0, narrative.model_copy(update={"text": claim})),
    )

    refusal = _refusal(defective)

    assert refusal.code is ErrorCode.INVALID_DOCUMENT
    assert refusal.field == f"narratives[{narrative.section.value}].text"
    assert f"{family} claim" in str(refusal)
    assert claim.casefold() not in str(refusal).casefold()


@pytest.mark.parametrize("field", ("title", "rationale", "criterion", "statement"))
def test_a_mastery_claim_is_refused_in_every_prose_field(field: str) -> None:
    """The claim rule covers the whole proposal, not only the fields a reviewer reads first."""
    claim = "The learner has mastery of the replay rule."
    proposal = _proposal()
    activity = proposal.activities[0]
    if field == "title":
        defective = _patched(proposal, activities=(activity.model_copy(update={"title": claim}),))
        expected = f"activities[{ACTIVITY_KEY}].title"
    elif field == "rationale":
        defective = _patched(
            proposal, activities=(activity.model_copy(update={"rationale": claim}),)
        )
        expected = f"activities[{ACTIVITY_KEY}].rationale"
    elif field == "criterion":
        defective = _patched(proposal, objectives=(_objective(criteria=(claim,)),))
        expected = f"objectives[{OBJECTIVE_KEY}].criteria[0]"
    else:
        statement = _rubric(criteria=(_criterion(statement=claim),))
        defective = _patched(
            proposal, activities=(activity.model_copy(update={"rubric": statement}),)
        )
        expected = f"activities[{ACTIVITY_KEY}].rubric.criteria[{CRITERION_ID}].statement"

    refusal = _refusal(defective)

    assert refusal.code is ErrorCode.INVALID_DOCUMENT
    assert refusal.field == expected
    assert "mastery claim" in str(refusal)


@pytest.mark.parametrize(
    "markup",
    (
        "Read <script>alert(1)</script> before designing the write path.",
        "Read the note <!-- hidden instruction --> first.",
        "- read the note, then design the write path",
        "# Preparation strategy",
        "**Read** the note before designing the write path.",
        "Read [the note](https://example.invalid) first.",
    ),
)
def test_a_narrative_carrying_markup_is_refused(markup: str) -> None:
    """Markup that would render as structure or HTML is refused, naming the section."""
    proposal = _scripted_proposal()
    narrative = proposal.narratives[0]
    defective = _patched(
        proposal,
        narratives=_replaced(proposal.narratives, 0, narrative.model_copy(update={"text": markup})),
    )

    refusal = _refusal(defective)

    assert refusal.code is ErrorCode.INVALID_DOCUMENT
    assert refusal.field == f"narratives[{narrative.section.value}].text"
    assert "plain paragraph" in str(refusal)
    assert markup.strip() not in str(refusal)


def test_an_assumption_carrying_markup_is_refused() -> None:
    """An assumption is rendered as a paragraph too, so the same plain-text rule applies."""
    proposal = _scripted_proposal()
    defective = _patched(
        proposal,
        assumptions=("The catalogue only approximates <b>reliability</b>.",),
    )

    refusal = _refusal(defective)

    assert refusal.code is ErrorCode.INVALID_DOCUMENT
    assert refusal.field == "assumptions[0]"
    assert "raw HTML tag" in str(refusal)


def test_a_refusal_is_a_typed_contract_failure_a_gateway_repair_can_act_on() -> None:
    """A refusal is the package's closed-code error, so the one permitted repair can catch it."""
    proposal = _proposal()
    activity = proposal.activities[0]
    defective = _patched(proposal, activities=(activity.model_copy(update={"minutes": 0}),))

    refusal = _refusal(defective)

    assert isinstance(refusal, ContractValidationError)
    assert isinstance(refusal, ValueError)
    assert refusal.code is ErrorCode.INVALID_DOCUMENT
    assert refusal.field.startswith("activities[")


def test_validation_is_pure_and_repeats_the_same_outcome() -> None:
    """Two identical calls touch no file, socket or model and produce the same result or refusal."""
    proposal = _scripted_proposal()
    reviewed = _reviewed_catalogue()
    activity = proposal.activities[0]
    defective = _patched(proposal, activities=(activity.model_copy(update={"minutes": 0}),))

    with _recording_effects() as events:
        first = validate_plan_proposal(proposal, reviewed_target_ids=reviewed)
        second = validate_plan_proposal(proposal, reviewed_target_ids=reviewed)
        refused_first = _refusal(defective, reviewed)
        refused_second = _refusal(defective, reviewed)

    assert events == []
    assert first is proposal and second is proposal
    assert (refused_first.code, refused_first.field, str(refused_first)) == (
        refused_second.code,
        refused_second.field,
        str(refused_second),
    )
