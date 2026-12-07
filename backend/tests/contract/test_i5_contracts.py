"""Contract freeze for the I5 goal-layer public models (plan §7.1; card X5.03).

Plan §7.1 froze these shapes before four lanes started coding against them, and the twelve tests
below pin the properties that decide whether the shapes are safe to code against:

1. Every new model and every new enum is registered in the schema manifest exactly once.
2. Every new enum is a closed `StrEnum` exported with exactly its members.
3. The I5 set publishes under `v4` and shares no file name with v1, v2 or v3.
4. A goal target names a requirement exactly when its basis is `job_requirement` (D-27).
5. A project or new-stack goal names its template; a role goal does not.
6. A self-reported level is a closed vocabulary, and a self-report is never evidence (D-26).
7. A path step key is `f"{skill_id}:{kind}"` and unique inside its path (D-28).
8. A path change preview uses the shared added/removed/reordered/minutes vocabulary (D-40).
9. A goal gap counts its own states and matches its own items.
10. A catalogue entry accepts only a canonical identifier (ADR-014 §9).
11. Every I5 model rejects an unknown field and is frozen.
12. No I5 contract imports storage, HTTP or the frontend.

Every fixture is synthetic: the identifiers are valid D-04 grammars and none of them names real
data, a real skill, a real template or a learner. Nothing here reads a clock, a provider or a file
outside the committed schema set.
"""

from __future__ import annotations

import ast
import hashlib
import inspect
import json
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Final

import pytest
from pydantic import ValidationError

from roleward.engine.contracts import (
    catalog,
    goal,
    goal_gap,
    path,
    schema_manifest,
    skill_profile,
)
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.catalog import (
    GoalTemplate,
    GoalTemplateCatalog,
    GoalTemplateTarget,
    SkillCatalog,
    SkillCatalogEntry,
)
from roleward.engine.contracts.deletion import DeleteSourceResult
from roleward.engine.contracts.goal import Goal, GoalTarget, GoalType, TargetBasis
from roleward.engine.contracts.goal_gap import GoalGap, GoalGapItem, GoalGapState
from roleward.engine.contracts.knowledge import KnowledgeStatus
from roleward.engine.contracts.notebook import NotebookNoteList, NotebookNoteVersion
from roleward.engine.contracts.path import (
    PathChangePreview,
    PathChangeRequest,
    PathStep,
    ProgressCheck,
    SkillPathVersion,
    StepKind,
    StepProgress,
    StepState,
    path_content_hash,
    step_key_for,
)
from roleward.engine.contracts.requirements import RequirementPriority
from roleward.engine.contracts.skill_profile import (
    ProfileSkill,
    SelfReportedLevel,
    SkillProfileVersion,
)

#: Synthetic D-04 identifiers. Every value is a valid grammar and none of them names real data.
SKILL_ID: Final[str] = "skill:api-idempotency"
PREREQUISITE_SKILL_ID: Final[str] = "skill:http-semantics"
OTHER_SKILL_ID: Final[str] = "skill:request-retry"
SOURCE_ID: Final[str] = "source:0190f3a0-2000-7000-8000-000000000005"
CONCEPT_ID: Final[str] = "concept:captive-dependency"
REQUIREMENT_ID: Final[str] = "requirement:0190f3a0-2000-7000-8000-000000000001"
EVIDENCE_ID: Final[str] = "evidence:0190f3a0-2000-7000-8000-000000000002"
EXPERIENCE_ID: Final[str] = "experience:0190f3a0-2000-7000-8000-000000000003"
ACTIVITY_ID: Final[str] = "activity:0190f3a0-2000-7000-8000-000000000004"
OBJECTIVE_ID: Final[str] = "objective:api-idempotency"
RUBRIC_ID: Final[str] = "rubric:api-idempotency-written-answer"
NOTE_ID: Final[str] = "note:0190f3a0-2000-7000-8000-000000000006"
TEMPLATE_SLUG: Final[str] = "backend-service-project"
GRAPH_VERSION: Final[str] = "1"
POLICY_VERSION: Final[str] = "path-policy/v1"
TEMPLATE_TITLE: Final[str] = "Backend service project"

#: Fixed instant the synthetic profile version was saved at, so no test reads the clock.
UPDATED_AT: Final[datetime] = datetime(2026, 12, 6, 9, 0, tzinfo=UTC)

#: The contract modules the I5 boundary scan and manifest tests read.
I5_MODULES: Final[tuple[object, ...]] = (
    skill_profile,
    goal,
    path,
    goal_gap,
    catalog,
)

#: I5 models published from a module that predates the goal layer, registered by name.
#:
#: B5.04 publishes its source-deletion result in `contracts/deletion.py` beside the I2–I4 deletion
#: records rather than in a module of its own, because the record it reports on is that module's
#: contract. The model is still a v4 document — the catalogue test requires every I5 result to be in
#: `SCHEMA_I5_EXPORTS` — so the manifest test names it explicitly and proves it is neither
#: discoverable through an I5 module nor an earlier publication.
#:
#: I5.14 publishes its two note documents the same way and for the same reason:
#: `NotebookNoteVersion` and `NotebookNoteList` belong beside the frozen `NotebookNote` they report
#: on, in `contracts/notebook.py`, rather than in a module of their own. Both are additive v4
#: documents, so a v4 model can live in a module that predates v4 without republishing a v1 file.
I5_MODELS_FROM_OLDER_MODULES: Final[tuple[str, ...]] = (
    "DeleteSourceResult",
    "NotebookNoteVersion",
    "NotebookNoteList",
)

#: Backend root, resolved from this file so no working directory is assumed.
BACKEND_ROOT: Final[Path] = Path(__file__).resolve().parents[2]

#: Modules a contract module may not import: transport, storage, adapters and the frontend.
FORBIDDEN_IMPORT_PREFIXES: Final[tuple[str, ...]] = (
    "fastapi",
    "starlette",
    "uvicorn",
    "sqlite3",
    "sqlalchemy",
    "alembic",
    "httpx",
    "requests",
    "openai",
    "anthropic",
    "roleward.adapters",
    "roleward.api",
    "roleward.dev",
)


def _target(**overrides: object) -> GoalTarget:
    """Build one synthetic job-requirement goal target.

    Args:
        **overrides: Field values replacing the synthetic defaults.

    Returns:
        A valid target whose basis and requirement reference agree.
    """
    payload: dict[str, object] = {
        "skill_id": SKILL_ID,
        "basis": TargetBasis.JOB_REQUIREMENT,
        "priority": RequirementPriority.ESSENTIAL,
        "depth": "explain and apply",
        "source_ref": REQUIREMENT_ID,
        "source_version": 1,
    }
    payload.update(overrides)
    return GoalTarget.model_validate(payload)


def _role_goal(**overrides: object) -> Goal:
    """Build one synthetic role goal carrying a single employer target.

    Args:
        **overrides: Field values replacing the synthetic defaults.

    Returns:
        A valid role goal.
    """
    payload: dict[str, object] = {
        "type": GoalType.ROLE,
        "title": "Backend role",
        "outcome": "Pass a backend interview describing cross-instance idempotency.",
        "job_snapshot_ref": "source:0190f3a0-2000-7000-8000-000000000005",
        "graph_version": GRAPH_VERSION,
        "version": 1,
        "targets": (_target(),),
    }
    payload.update(overrides)
    return Goal.model_validate(payload)


def _project_goal(**overrides: object) -> Goal:
    """Build one synthetic project goal built from a reviewed template.

    Args:
        **overrides: Field values replacing the synthetic defaults.

    Returns:
        A valid project goal with no job snapshot.
    """
    payload: dict[str, object] = {
        "type": GoalType.PROJECT,
        "title": "Build a small service",
        "outcome": "Ship one idempotent endpoint with an accepted evaluation.",
        "template_slug": TEMPLATE_SLUG,
        "template_version": 1,
        "graph_version": GRAPH_VERSION,
        "version": 1,
        "targets": (
            _target(
                basis=TargetBasis.PROJECT_TEMPLATE,
                source_ref=None,
                source_version=None,
            ),
        ),
    }
    payload.update(overrides)
    return Goal.model_validate(payload)


def _steps() -> tuple[PathStep, ...]:
    """Build the synthetic two-step path: a prerequisite first, then the target skill.

    Returns:
        Two steps in dependency order, neither carrying plan data.
    """
    prerequisite = PathStep(
        step_key=step_key_for(PREREQUISITE_SKILL_ID, StepKind.LEARN),
        skill_id=PREREQUISITE_SKILL_ID,
        kind=StepKind.LEARN,
    )
    target = PathStep(
        step_key=step_key_for(SKILL_ID, StepKind.ASSESS),
        skill_id=SKILL_ID,
        kind=StepKind.ASSESS,
        prerequisite_step_keys=(prerequisite.step_key,),
    )
    return (prerequisite, target)


def _skill_path(**overrides: object) -> SkillPathVersion:
    """Build one synthetic path whose content hash describes its own steps.

    Args:
        **overrides: Field values replacing the synthetic defaults.

    Returns:
        A valid path at the synthetic pinned versions.
    """
    steps = _steps()
    payload: dict[str, object] = {
        "version": 1,
        "goal_version": 1,
        "graph_version": GRAPH_VERSION,
        "profile_version": 1,
        "policy_version": POLICY_VERSION,
        "steps": steps,
        "content_hash": path_content_hash(steps),
    }
    payload.update(overrides)
    return SkillPathVersion.model_validate(payload)


def _gap_item(state: GoalGapState, skill_id: str = SKILL_ID) -> GoalGapItem:
    """Build one synthetic gap item in the state under test.

    Args:
        state: Coverage state the item reports.
        skill_id: Canonical skill the item reports; a gap lists each skill once.

    Returns:
        A valid item, carrying evidence exactly when it is evidenced.
    """
    return GoalGapItem(
        skill_id=skill_id,
        basis=TargetBasis.JOB_REQUIREMENT,
        state=state,
        evidence_ids=(EVIDENCE_ID,) if state is GoalGapState.EVIDENCED else (),
        objective_ids=(OBJECTIVE_ID,),
        reason="Accepted written work covers the target at the depth it asks for."
        if state is GoalGapState.EVIDENCED
        else "No accepted work covers the target at the depth it asks for yet.",
    )


def _gap(*items: GoalGapItem) -> GoalGap:
    """Build the synthetic goal gap whose counts describe the given items.

    Args:
        *items: Items to report; the default is one evidenced and one missing item.

    Returns:
        A valid gap whose four state counts are derived from its own list.
    """
    selected = items or (
        _gap_item(GoalGapState.EVIDENCED),
        _gap_item(GoalGapState.MISSING, OTHER_SKILL_ID),
    )
    return GoalGap(
        goal_version=1,
        graph_version=GRAPH_VERSION,
        profile_version=1,
        policy_version=POLICY_VERSION,
        watermark=3,
        target_count=len(selected),
        evidenced_count=sum(1 for item in selected if item.state is GoalGapState.EVIDENCED),
        missing_count=sum(1 for item in selected if item.state is GoalGapState.MISSING),
        unknown_count=sum(1 for item in selected if item.state is GoalGapState.UNKNOWN),
        self_reported_count=sum(1 for item in selected if item.state is GoalGapState.SELF_REPORTED),
        items=selected,
    )


# -------------------------------------------------------------------------------------------------
# 1. The manifest registers every new model and enum exactly once.
# -------------------------------------------------------------------------------------------------


def test_every_i5_model_is_registered_in_the_manifest_exactly_once() -> None:
    """Every I5 model is published in the v4 set, and no existing model was republished in it."""
    discovered = {
        name
        for module in I5_MODULES
        for name, value in inspect.getmembers(module, inspect.isclass)
        if inspect.isclass(value)
        and issubclass(value, StrictModel)
        and value is not StrictModel
        and value.__module__ == module.__name__
    }
    earlier = {
        target.__name__
        for schema_set in (
            schema_manifest.SCHEMA_V1_SET,
            schema_manifest.SCHEMA_V2_SET,
            schema_manifest.SCHEMA_I2_I4_SET,
        )
        for target in schema_set.exports
    }
    registered = {
        target.__name__
        for target in schema_manifest.SCHEMA_I5_SET.exports
        if isinstance(target, type) and issubclass(target, StrictModel)
    }

    assert (discovered - earlier) | set(I5_MODELS_FROM_OLDER_MODULES) == registered, (
        "every I5 model must be listed in SCHEMA_I5_EXPORTS, and nothing else may be"
    )
    for shared in I5_MODELS_FROM_OLDER_MODULES:
        assert shared not in discovered, f"{shared} is named, not discovered through an I5 module"
        assert shared not in earlier, f"{shared} republics a v1, v2 or v3 contract"
    assert registered & earlier == set(), "the v4 set publishes no v1, v2 or v3 contract"
    assert len(registered) == sum(
        1
        for target in schema_manifest.SCHEMA_I5_SET.exports
        if isinstance(target, type) and issubclass(target, StrictModel)
    ), "no model may be registered twice"


def test_every_new_enum_is_closed_and_exported_with_exactly_its_members() -> None:
    """Each new vocabulary is a closed `StrEnum` with its own document and no extra values."""
    discovered = {
        name: value
        for module in I5_MODULES
        for name, value in inspect.getmembers(module, inspect.isclass)
        if inspect.isclass(value)
        and issubclass(value, StrEnum)
        and value.__module__ == module.__name__
    }
    exported = {
        target.__name__: target
        for target in schema_manifest.SCHEMA_I5_SET.exports
        if isinstance(target, type) and issubclass(target, StrEnum)
    }

    assert set(discovered) == set(exported), "every I5 enum must be listed in the v4 set"
    assert known_members(discovered) == {
        "SelfReportedLevel": ("never", "basics", "project_use", "regular_use"),
        "GoalType": ("role", "project", "new_stack"),
        "TargetBasis": (
            "job_requirement",
            "role_template",
            "project_template",
            "stack_template",
            "learner_added",
        ),
        "StepKind": ("learn", "practise", "assess", "validate"),
        "StepState": ("not_started", "in_progress", "done", "skipped", "blocked"),
        "GoalGapState": ("evidenced", "missing", "unknown", "self_reported"),
    }

    for name, enum_type in discovered.items():
        members = list(enum_type)
        assert len(members) == len(enum_type.__members__), f"{name} declares aliases"
        document = json.loads(schema_manifest.render_schema(enum_type))
        assert document["enum"] == [member.value for member in members]
        assert document["title"] == name
        assert document["type"] == "string"


def known_members(vocabularies: dict[str, type[StrEnum]]) -> dict[str, tuple[str, ...]]:
    """Return the member values of each vocabulary, in declaration order.

    Args:
        vocabularies: Enum classes discovered in the I5 modules, keyed by name.

    Returns:
        Member values per vocabulary name, so one assertion can pin all six closed lists.
    """
    return {
        name: tuple(member.value for member in vocabulary)
        for name, vocabulary in vocabularies.items()
    }


# -------------------------------------------------------------------------------------------------
# 2. The publication set is additive: v4 shares no file name and no byte with v1–v3.
# -------------------------------------------------------------------------------------------------


def test_the_i5_set_is_published_under_v4_and_shares_no_file_name_with_v1_to_v3() -> None:
    """The new directory is additive and every committed file matches its fresh export."""
    earlier_names = {
        schema_manifest.export_name(target)
        for schema_set in (
            schema_manifest.SCHEMA_V1_SET,
            schema_manifest.SCHEMA_V2_SET,
            schema_manifest.SCHEMA_I2_I4_SET,
        )
        for target in schema_set.exports
    }
    v4_names = {
        schema_manifest.export_name(target) for target in schema_manifest.SCHEMA_I5_SET.exports
    }

    assert v4_names & earlier_names == set(), (
        "a v4 schema may never be substituted for a v1-v3 name"
    )
    assert schema_manifest.SCHEMA_I5_SET.version == 4
    assert schema_manifest.SCHEMA_I5_SET.directory.name == "v4"
    assert schema_manifest.SCHEMA_I5_SET.directory == schema_manifest.SCHEMA_V4_DIRECTORY
    assert schema_manifest.SCHEMA_I5_SET in schema_manifest.SCHEMA_SETS

    committed = sorted(path.name for path in schema_manifest.SCHEMA_V4_DIRECTORY.glob("*.json"))
    assert committed == sorted(v4_names), (
        "every manifest entry needs its committed file, and no more"
    )
    assert len(committed) == len(schema_manifest.SCHEMA_I5_SET.exports)
    assert schema_manifest.schema_sets_drift() == (), "a committed schema file is stale or missing"

    versions = {entry.version for entry in schema_manifest.manifest_entries()}
    assert 4 in versions
    recorded = {
        entry.name: entry.sha256
        for entry in schema_manifest.manifest_entries()
        if entry.version == schema_manifest.SCHEMA_I5_SET.version
    }
    for name in committed:
        payload = (schema_manifest.SCHEMA_V4_DIRECTORY / name).read_bytes()
        assert recorded[name] == hashlib.sha256(payload).hexdigest()


# -------------------------------------------------------------------------------------------------
# 3. D-27: a target names a requirement exactly when it claims the employer basis.
# -------------------------------------------------------------------------------------------------


def test_the_goal_target_requires_a_source_only_for_a_job_requirement() -> None:
    """Only a `job_requirement` target carries a requirement reference, and it must carry both."""
    employer = _target()
    assert employer.source_ref == REQUIREMENT_ID
    assert employer.source_version == 1

    with pytest.raises(ValidationError) as no_reference:
        _target(source_ref=None, source_version=None)
    assert "job_requirement" in str(no_reference.value)

    with pytest.raises(ValidationError) as no_version:
        _target(source_version=None)
    assert "job_requirement" in str(no_version.value)

    for basis in (
        TargetBasis.ROLE_TEMPLATE,
        TargetBasis.PROJECT_TEMPLATE,
        TargetBasis.STACK_TEMPLATE,
        TargetBasis.LEARNER_ADDED,
    ):
        with pytest.raises(ValidationError) as inferred:
            _target(basis=basis)
        assert basis.value in str(inferred.value)

    inferred = _target(basis=TargetBasis.LEARNER_ADDED, source_ref=None, source_version=None)
    assert inferred.basis is TargetBasis.LEARNER_ADDED
    assert inferred.source_ref is None


def test_the_goal_target_reuses_the_requirement_priority_and_the_objective_depth() -> None:
    """A goal target is counted with the requirement vocabulary and the objective depth type."""
    target = _target(priority=RequirementPriority.DESIRABLE, depth="explain")

    assert target.priority is RequirementPriority.DESIRABLE
    assert target.depth == "explain"
    with pytest.raises(ValidationError):
        _target(priority="must-have")


def test_a_goal_lists_each_target_skill_once() -> None:
    """A second target for one skill leaves the depth and basis the goal asks of it undefined."""
    with pytest.raises(ValidationError) as raised:
        _role_goal(targets=(_target(), _target()))
    assert "targets each skill once" in str(raised.value)


# -------------------------------------------------------------------------------------------------
# 4. The goal's type decides its provenance fields.
# -------------------------------------------------------------------------------------------------


def test_a_project_or_new_stack_goal_names_its_template_and_a_role_goal_does_not() -> None:
    """A template-derived goal pins slug and version; a role goal carries neither."""
    project = _project_goal()
    assert project.template_slug == TEMPLATE_SLUG
    assert project.template_version == 1
    assert project.job_snapshot_ref is None

    new_stack = _project_goal(type=GoalType.NEW_STACK)
    assert new_stack.type is GoalType.NEW_STACK
    assert new_stack.template_version == 1

    role = _role_goal()
    assert role.template_slug is None
    assert role.template_version is None

    for goal_type in (GoalType.PROJECT, GoalType.NEW_STACK):
        with pytest.raises(ValidationError) as no_template:
            _project_goal(type=goal_type, template_slug=None, template_version=None)
        assert goal_type.value in str(no_template.value)

        with pytest.raises(ValidationError) as no_version:
            _project_goal(type=goal_type, template_version=None)
        assert goal_type.value in str(no_version.value)

        with pytest.raises(ValidationError) as snapshot:
            _project_goal(
                type=goal_type,
                job_snapshot_ref="source:0190f3a0-2000-7000-8000-000000000005",
            )
        assert goal_type.value in str(snapshot.value)

    with pytest.raises(ValidationError) as role_template:
        _role_goal(template_slug=TEMPLATE_SLUG, template_version=1)
    assert "role goal" in str(role_template.value)


def test_a_goal_names_the_graph_version_its_targets_were_resolved_against() -> None:
    """A goal pins the reviewed graph version, so a later graph review cannot re-aim it."""
    assert _role_goal().graph_version == GRAPH_VERSION

    payload = _role_goal().model_dump()
    payload.pop("graph_version")
    with pytest.raises(ValidationError) as raised:
        Goal.model_validate(payload)
    assert raised.value.errors()[0]["loc"] == ("graph_version",)


# -------------------------------------------------------------------------------------------------
# 5. D-26: the self-report vocabulary is closed, and a self-report is not evidence.
# -------------------------------------------------------------------------------------------------


def test_a_self_reported_level_is_a_closed_vocabulary() -> None:
    """A profile skill reports one of exactly four levels and nothing else."""
    assert {level.value for level in SelfReportedLevel} == {
        "never",
        "basics",
        "project_use",
        "regular_use",
    }

    skill = ProfileSkill(skill_id=SKILL_ID, level=SelfReportedLevel.PROJECT_USE)
    assert skill.level is SelfReportedLevel.PROJECT_USE

    with pytest.raises(ValidationError):
        ProfileSkill.model_validate({"skill_id": SKILL_ID, "level": "expert"})


def test_a_self_report_carries_no_evidence_field_and_no_proficiency_score() -> None:
    """The profile cannot state evidence, a skill state or a score, so a claim stays a claim."""
    forbidden = ("evidence", "state", "score", "proficiency", "probability", "confidence")
    published = {
        name
        for model in (ProfileSkill, SkillProfileVersion, SelfReportedLevel)
        for name in getattr(model, "model_fields", {})
    }

    assert not [name for name in published if any(word in name for word in forbidden)]
    assert set(ProfileSkill.model_fields) == {
        "experience_ids",
        "level",
        "note",
        "schema_version",
        "skill_id",
    }


def test_a_skill_profile_lists_each_skill_once_in_canonical_order() -> None:
    """Two answers for one skill, or a reordered save, would make the version ambiguous."""
    prerequisite = ProfileSkill(skill_id=PREREQUISITE_SKILL_ID, level=SelfReportedLevel.BASICS)
    target = ProfileSkill(skill_id=SKILL_ID, level=SelfReportedLevel.NEVER)

    ordered = SkillProfileVersion(
        version=1,
        skills=(target, prerequisite),
        updated_at=UPDATED_AT,
    )
    assert [skill.skill_id for skill in ordered.skills] == [SKILL_ID, PREREQUISITE_SKILL_ID]

    with pytest.raises(ValidationError) as repeated:
        SkillProfileVersion(
            version=1,
            skills=(target, target),
            updated_at=UPDATED_AT,
        )
    assert "lists each skill once" in str(repeated.value)

    with pytest.raises(ValidationError) as unordered:
        SkillProfileVersion(
            version=1,
            skills=(prerequisite, target),
            updated_at=UPDATED_AT,
        )
    assert "ascending skill_id order" in str(unordered.value)


def test_a_profile_note_is_bounded_and_a_repeated_experience_is_refused() -> None:
    """A pasted credential-length note is refused, and one experience claim is cited once."""
    with pytest.raises(ValidationError):
        ProfileSkill(
            skill_id=SKILL_ID,
            level=SelfReportedLevel.BASICS,
            note="x" * 501,
        )

    skill = ProfileSkill(
        skill_id=SKILL_ID,
        level=SelfReportedLevel.BASICS,
        experience_ids=(EXPERIENCE_ID,),
        note="Used it in one small service.",
    )
    assert skill.experience_ids == (EXPERIENCE_ID,)

    with pytest.raises(ValidationError) as raised:
        ProfileSkill(
            skill_id=SKILL_ID,
            level=SelfReportedLevel.BASICS,
            experience_ids=(EXPERIENCE_ID, EXPERIENCE_ID),
        )
    assert "once" in str(raised.value)


# -------------------------------------------------------------------------------------------------
# 6. D-28: the step key is skill and kind, and it is unique inside a path.
# -------------------------------------------------------------------------------------------------


def test_a_path_step_key_is_skill_and_kind_and_is_unique_in_a_path() -> None:
    """A step key names its own skill and kind, and one path carries each key once."""
    assert step_key_for(SKILL_ID, StepKind.ASSESS) == f"{SKILL_ID}:assess"
    assert _steps()[1].step_key == f"{SKILL_ID}:assess"

    with pytest.raises(ValidationError) as mislabelled:
        PathStep(step_key=f"{SKILL_ID}:learn", skill_id=SKILL_ID, kind=StepKind.ASSESS)
    assert "does not name its own skill and kind" in str(mislabelled.value)

    duplicated = _steps()[0]
    with pytest.raises(ValidationError) as repeated:
        _skill_path(steps=(duplicated, duplicated))
    assert "each step key once" in str(repeated.value)

    with pytest.raises(ValidationError) as forward:
        _skill_path(
            steps=(
                PathStep(
                    step_key=step_key_for(SKILL_ID, StepKind.LEARN),
                    skill_id=SKILL_ID,
                    kind=StepKind.LEARN,
                    prerequisite_step_keys=(step_key_for(PREREQUISITE_SKILL_ID, StepKind.LEARN),),
                ),
                PathStep(
                    step_key=step_key_for(PREREQUISITE_SKILL_ID, StepKind.LEARN),
                    skill_id=PREREQUISITE_SKILL_ID,
                    kind=StepKind.LEARN,
                ),
            ),
            content_hash=path_content_hash(()),
        )
    assert "does not come before it" in str(forward.value)


def test_a_self_reported_skill_gets_a_validate_step_rather_than_a_skip() -> None:
    """`validate` is its own kind, so a self-report cannot be treated as a completed step."""
    step = PathStep(
        step_key=step_key_for(SKILL_ID, StepKind.VALIDATE),
        skill_id=SKILL_ID,
        kind=StepKind.VALIDATE,
    )

    assert step.kind is StepKind.VALIDATE
    assert step.minutes is None, "a step carries no minutes before a plan exists"
    assert step.objective_ids == (), "a step carries no objectives before a plan exists"
    assert step.activity_id is None, "a step carries no activity before a plan exists"


def test_a_path_content_hash_describes_its_own_steps() -> None:
    """A published hash over other steps would let two different paths compare equal."""
    assert _skill_path().content_hash == path_content_hash(_steps())

    with pytest.raises(ValidationError) as raised:
        _skill_path(content_hash="0" * 64)
    assert "content_hash" in str(raised.value)


def test_a_blocked_or_skipped_step_states_why() -> None:
    """An unexplained blocked or skipped step is the silent state ADR-014 §7 refuses."""
    with pytest.raises(ValidationError) as blocked:
        StepProgress(step_key=f"{SKILL_ID}:learn", state=StepState.BLOCKED)
    assert "reason" in str(blocked.value)

    with pytest.raises(ValidationError) as skipped:
        StepProgress(step_key=f"{SKILL_ID}:learn", state=StepState.SKIPPED)
    assert "reason" in str(skipped.value)

    progress = ProgressCheck(
        path_version=1,
        goal_version=1,
        watermark=3,
        steps=(
            StepProgress(step_key=f"{SKILL_ID}:learn", state=StepState.DONE),
            StepProgress(
                step_key=f"{SKILL_ID}:assess",
                state=StepState.BLOCKED,
                reason="The evaluation needs the plan activity first.",
            ),
        ),
        next_step=f"{SKILL_ID}:assess",
        reason="The learn step is done, so the assessment comes next.",
    )
    assert progress.next_step == f"{SKILL_ID}:assess"

    with pytest.raises(ValidationError) as outside:
        ProgressCheck(
            path_version=1,
            goal_version=1,
            watermark=3,
            steps=(StepProgress(step_key=f"{SKILL_ID}:learn", state=StepState.DONE),),
            next_step=f"{OTHER_SKILL_ID}:learn",
        )
    assert "next_step" in str(outside.value) or "no such step" in str(outside.value)


# -------------------------------------------------------------------------------------------------
# 7. D-40: one diff vocabulary, shared with the plan revision review.
# -------------------------------------------------------------------------------------------------


def test_a_path_change_preview_uses_the_shared_diff_vocabulary() -> None:
    """A preview reports added, removed, reordered and a minutes delta, and nothing else."""
    assert set(PathChangePreview.model_fields) == {
        "added",
        "affected_evidence_ids",
        "affected_rubric_ids",
        "expected_path_version",
        "minutes_delta",
        "removed",
        "reordered",
        "schema_version",
    }

    preview = PathChangePreview(
        expected_path_version=1,
        added=(f"{OTHER_SKILL_ID}:learn",),
        removed=(f"{SKILL_ID}:learn",),
        reordered=(f"{PREREQUISITE_SKILL_ID}:learn",),
        minutes_delta=-45,
        affected_evidence_ids=(EVIDENCE_ID,),
        affected_rubric_ids=(RUBRIC_ID,),
    )
    assert preview.minutes_delta == -45

    with pytest.raises(ValidationError) as twice:
        PathChangePreview(
            expected_path_version=1,
            added=(f"{SKILL_ID}:learn",),
            removed=(f"{SKILL_ID}:learn",),
        )
    assert "added" in str(twice.value) and "removed" in str(twice.value)

    with pytest.raises(ValidationError) as repeated:
        PathChangePreview(expected_path_version=1, added=(f"{SKILL_ID}:learn",) * 2)
    assert "once" in str(repeated.value)


def test_a_path_change_request_names_the_versions_the_learner_reviewed() -> None:
    """A preview is computed against the versions the request names, before any write."""
    request = PathChangeRequest(
        expected_path_version=2,
        goal_version=1,
        profile_version=3,
        availability_minutes=300,
        note="Two evenings a week now.",
    )

    assert request.expected_path_version == 2
    assert request.availability_minutes == 300
    with pytest.raises(ValidationError):
        PathChangeRequest(
            expected_path_version=2,
            goal_version=1,
            profile_version=3,
            availability_minutes=-1,
        )


# -------------------------------------------------------------------------------------------------
# 8. The gap counts its own states and matches its own items.
# -------------------------------------------------------------------------------------------------


def test_a_goal_gap_counts_its_states_and_matches_its_items() -> None:
    """The four state counts describe the item list, and each skill appears once."""
    gap = _gap()
    assert gap.target_count == len(gap.items)
    assert (gap.evidenced_count, gap.missing_count) == (1, 1)

    with pytest.raises(ValidationError) as miscounted:
        GoalGap.model_validate({**_gap().model_dump(), "evidenced_count": 2})
    assert "evidenced" in str(miscounted.value)

    with pytest.raises(ValidationError) as repeated:
        _gap(
            _gap_item(GoalGapState.MISSING),
            _gap_item(GoalGapState.UNKNOWN, OTHER_SKILL_ID).model_copy(
                update={"skill_id": SKILL_ID}
            ),
        )
    assert "each skill once" in str(repeated.value)


def test_an_evidenced_gap_item_names_evidence_and_a_self_report_does_not() -> None:
    """`evidenced` rests on accepted evidence, and `self_reported` is never evidence (D-26)."""
    with pytest.raises(ValidationError) as no_evidence:
        GoalGapItem(
            skill_id=SKILL_ID,
            basis=TargetBasis.JOB_REQUIREMENT,
            state=GoalGapState.EVIDENCED,
            reason="Covered.",
        )
    assert "evidenced" in str(no_evidence.value)

    self_reported = _gap_item(GoalGapState.SELF_REPORTED)
    assert self_reported.evidence_ids == ()

    with pytest.raises(ValidationError) as claiming:
        GoalGapItem(
            skill_id=SKILL_ID,
            basis=TargetBasis.LEARNER_ADDED,
            state=GoalGapState.SELF_REPORTED,
            evidence_ids=(EVIDENCE_ID,),
            reason="The learner claims it.",
        )
    assert "self_reported" in str(claiming.value)

    assert {state.value for state in GoalGapState} == {
        "evidenced",
        "missing",
        "unknown",
        "self_reported",
    }


# -------------------------------------------------------------------------------------------------
# 9. The catalogue accepts only canonical identifiers.
# -------------------------------------------------------------------------------------------------


def test_a_catalog_entry_accepts_only_a_canonical_identifier() -> None:
    """A catalogue identifier is a skill or a concept under the D-04 grammar, nothing else."""
    skill_entry = SkillCatalogEntry(
        id=SKILL_ID,
        label="API idempotency",
        definition="Two identical requests produce one effect.",
        domain="backend",
        status=KnowledgeStatus.ACCEPTED,
    )
    concept_entry = SkillCatalogEntry(
        id=CONCEPT_ID,
        label="Captive dependency",
        definition="A long-lived object holding a scoped one.",
        domain="backend",
        applicability="Dependency injection containers.",
        status=KnowledgeStatus.PENDING_REVIEW,
    )
    assert skill_entry.id == SKILL_ID
    assert concept_entry.id == CONCEPT_ID

    for identifier in (
        "technology:postgresql",
        "role:backend-engineer",
        "skill:API Idempotency",
        "Skill:api-idempotency",
        "skill:",
    ):
        with pytest.raises(ValidationError) as raised:
            SkillCatalogEntry(
                id=identifier,
                label="Invented entry",
                definition="An entry that is not a canonical skill or concept.",
                domain="backend",
                status=KnowledgeStatus.PROPOSED,
            )
        assert "canonical skill or concept" in str(raised.value)


def test_a_catalog_and_a_template_catalog_list_each_entity_and_slug_once() -> None:
    """Two rows for one skill or one template slug would make a reference ambiguous."""
    entry = SkillCatalogEntry(
        id=SKILL_ID,
        label="API idempotency",
        definition="Two identical requests produce one effect.",
        domain="backend",
        status=KnowledgeStatus.ACCEPTED,
    )

    assert SkillCatalog(document_version=1, entries=(entry,)).entries == (entry,)
    with pytest.raises(ValidationError) as repeated_entry:
        SkillCatalog(document_version=1, entries=(entry, entry))
    assert "once" in str(repeated_entry.value)

    template = _template()
    assert GoalTemplateCatalog(document_version=1, templates=(template,)).templates == (template,)
    with pytest.raises(ValidationError) as repeated_slug:
        GoalTemplateCatalog(document_version=1, templates=(template, template))
    assert "slug once" in str(repeated_slug.value)


def _template() -> GoalTemplate:
    """Build one synthetic reviewed goal template with a single canonical target.

    Returns:
        A valid project template naming one skill target.
    """
    return GoalTemplate(
        slug=TEMPLATE_SLUG,
        type=GoalType.PROJECT,
        title=TEMPLATE_TITLE,
        summary="Build and evaluate one idempotent endpoint.",
        document_version=1,
        targets=(
            GoalTemplateTarget(
                skill_id=SKILL_ID,
                priority=RequirementPriority.ESSENTIAL,
                depth="explain and apply",
                rationale="The endpoint cannot be reviewed without it.",
            ),
        ),
    )


def test_a_goal_template_targets_each_skill_once() -> None:
    """A goal built from the template carries one target per skill, so the template lists one."""
    target = GoalTemplateTarget(
        skill_id=SKILL_ID,
        priority=RequirementPriority.ESSENTIAL,
        depth="explain and apply",
        rationale="The endpoint cannot be reviewed without it.",
    )

    with pytest.raises(ValidationError) as raised:
        GoalTemplate(
            slug=TEMPLATE_SLUG,
            type=GoalType.PROJECT,
            title=TEMPLATE_TITLE,
            summary="Build and evaluate one idempotent endpoint.",
            document_version=1,
            targets=(target, target),
        )
    assert "targets each skill once" in str(raised.value)

    with pytest.raises(ValidationError):
        GoalTemplateTarget(
            skill_id=CONCEPT_ID,
            priority=RequirementPriority.ESSENTIAL,
            depth="explain",
            rationale="A concept is not a canonical skill target.",
        )


# -------------------------------------------------------------------------------------------------
# 10. Every I5 model is strict: unknown fields are refused and instances are frozen.
# -------------------------------------------------------------------------------------------------


def test_every_i5_model_rejects_an_unknown_field_and_is_frozen() -> None:
    """Each new model refuses a field nobody defined and refuses mutation after construction."""
    samples = {
        ProfileSkill: {"skill_id": SKILL_ID, "level": SelfReportedLevel.BASICS},
        SkillProfileVersion: {
            "version": 1,
            "updated_at": "2026-12-06T09:00:00Z",
        },
        GoalTarget: {
            "skill_id": SKILL_ID,
            "basis": TargetBasis.LEARNER_ADDED,
            "priority": RequirementPriority.DESIRABLE,
            "depth": "explain",
        },
        Goal: {
            "type": GoalType.ROLE,
            "title": "Backend role",
            "outcome": "Pass a backend interview.",
            "graph_version": GRAPH_VERSION,
            "version": 1,
        },
        PathStep: {
            "step_key": step_key_for(SKILL_ID, StepKind.LEARN),
            "skill_id": SKILL_ID,
            "kind": StepKind.LEARN,
        },
        SkillPathVersion: {
            "version": 1,
            "goal_version": 1,
            "graph_version": GRAPH_VERSION,
            "profile_version": 1,
            "policy_version": POLICY_VERSION,
            "content_hash": path_content_hash(()),
        },
        StepProgress: {"step_key": step_key_for(SKILL_ID, StepKind.LEARN), "state": "done"},
        ProgressCheck: {"path_version": 1, "goal_version": 1, "watermark": 0},
        PathChangeRequest: {
            "expected_path_version": 1,
            "goal_version": 1,
            "profile_version": 1,
        },
        PathChangePreview: {"expected_path_version": 1},
        GoalGapItem: {
            "skill_id": SKILL_ID,
            "basis": TargetBasis.LEARNER_ADDED,
            "state": GoalGapState.MISSING,
            "reason": "No accepted work covers it.",
        },
        GoalGap: {
            "goal_version": 1,
            "graph_version": GRAPH_VERSION,
            "profile_version": 1,
            "policy_version": POLICY_VERSION,
            "watermark": 0,
            "target_count": 0,
            "evidenced_count": 0,
            "missing_count": 0,
            "unknown_count": 0,
            "self_reported_count": 0,
        },
        SkillCatalogEntry: {
            "id": SKILL_ID,
            "label": "API idempotency",
            "definition": "Two identical requests produce one effect.",
            "domain": "backend",
            "status": KnowledgeStatus.ACCEPTED,
        },
        SkillCatalog: {"document_version": 1},
        GoalTemplateTarget: {
            "skill_id": SKILL_ID,
            "priority": RequirementPriority.ESSENTIAL,
            "depth": "explain",
            "rationale": "The endpoint cannot be reviewed without it.",
        },
        GoalTemplate: {
            "slug": TEMPLATE_SLUG,
            "type": GoalType.PROJECT,
            "title": TEMPLATE_TITLE,
            "summary": "Build and evaluate one idempotent endpoint.",
            "document_version": 1,
        },
        GoalTemplateCatalog: {"document_version": 1},
        DeleteSourceResult: {
            "source_id": SOURCE_ID,
            "removed_passages": 3,
            "removed_records": 1,
            "deleted_at": UPDATED_AT,
        },
        # The two note documents I5.14 publishes from `contracts/notebook.py`. A note is private
        # preparation text, so its sample is invented learner prose and its version is a plain
        # integer; neither carries a method, an assistance level or a claim direction.
        NotebookNoteVersion: {
            "id": NOTE_ID,
            "text": "Re-read the container lifetime section before the next exercise.",
            "version": 1,
        },
        NotebookNoteList: {
            "document_version": 1,
            "notes": (
                {
                    "id": NOTE_ID,
                    "text": "Re-read the container lifetime section before the next exercise.",
                    "version": 1,
                },
            ),
        },
    }
    published = {
        target
        for target in schema_manifest.SCHEMA_I5_SET.exports
        if isinstance(target, type) and issubclass(target, StrictModel)
    }
    assert published == set(samples), "every published I5 model is covered by this test"

    for model, payload in samples.items():
        instance = model.model_validate(payload)
        assert instance.schema_version == 1
        with pytest.raises(ValidationError) as unknown:
            model.model_validate({**payload, "unexpected_field": "value"})
        assert unknown.value.errors()[0]["type"] == "extra_forbidden", model.__name__

        field_name = next(iter(model.model_fields))
        with pytest.raises(ValidationError):
            setattr(instance, field_name, payload.get(field_name))


# -------------------------------------------------------------------------------------------------
# 11. The boundary: no I5 contract imports storage, HTTP or the frontend.
# -------------------------------------------------------------------------------------------------


def test_no_i5_contract_imports_storage_http_or_the_frontend() -> None:
    """Each new module imports only the standard library, pydantic and its own package."""
    modules = [
        BACKEND_ROOT
        / "roleward"
        / "engine"
        / "contracts"
        / f"{module.__name__.rsplit('.', 1)[-1]}.py"
        for module in I5_MODULES
    ]
    for module_path in modules:
        assert module_path.is_file(), f"{module_path.name} must exist for the boundary scan"
        tree = ast.parse(module_path.read_text(encoding="utf-8"), filename=str(module_path))
        for target in _import_targets(tree):
            assert not target.startswith(FORBIDDEN_IMPORT_PREFIXES), (
                f"{module_path.name} imports {target}: an engine contract keeps no storage, "
                "transport or frontend dependency (ADR-001; plan §4.1)"
            )
            if target.startswith("roleward."):
                assert target.startswith("roleward.engine"), (
                    f"{module_path.name} imports {target}, which is outside the engine"
                )


def _import_targets(tree: ast.Module) -> tuple[str, ...]:
    """Return every absolute module name one parsed module imports.

    Args:
        tree: Parsed syntax tree of one contract module.

    Returns:
        Absolute dotted module names, with a relative import resolved against the contract package,
        so `from .ids import SkillId` reads as `roleward.engine.contracts.ids`.
    """
    package = "roleward.engine.contracts"
    targets: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            targets.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                targets.append(f"{package}.{node.module}" if node.module else package)
            elif node.module:
                targets.append(node.module)
    return tuple(targets)
