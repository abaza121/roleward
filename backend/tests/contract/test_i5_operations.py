"""The I5 goal-layer operation catalogue (card X5.05).

These tests pin the closed surface the nine implementing cards code against, and nothing else:

* the catalogue is exactly the twelve plan §7.3 goal-layer operations, in order, each
  identifier-shaped and registered once;
* every spec's payload and result model is a `StrictModel`, the result of every read is the frozen
  `schema/v4/` document it claims, and a duplicate or unknown name is refused;
* no payload names an owner, a journey or a raw scope, and no payload can mint an identifier — a
  table test over every model's own fields rather than a hand-kept list;
* a payload naming a skill the reviewed catalogue does not hold is refused with
  `UNKNOWN_REFERENCE`, a zero or negative version pin is refused, and a blank or oversized title is
  refused;
* binding is closed in both directions: a handler for a name no spec declares is refused, and an
  entry with no handler stays unregistered.

Everything here is synthetic and offline. The skill identifiers used in the passing cases are read
from the committed seed rather than hard-coded, so a seed revision cannot make a positive case pass
for the wrong reason; no test opens a database, calls a provider or reads a file it did not write.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator, Mapping
from typing import Final

import pytest
from pydantic import ValidationError

from roleward.engine.contracts.base import CONTRACT_SCHEMA_VERSION, StrictModel
from roleward.engine.contracts.catalog import GoalTemplateCatalog, SkillCatalog
from roleward.engine.contracts.deletion import DeleteSourceResult
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.goal import GOAL_TITLE_MAX_LENGTH, Goal
from roleward.engine.contracts.goal_gap import GoalGap
from roleward.engine.contracts.knowledge import ContractValidationError
from roleward.engine.contracts.notebook import NotebookNoteList, NotebookNoteVersion
from roleward.engine.contracts.path import (
    PathChangePreview,
    PathChangeRequest,
    PathStep,
    ProgressCheck,
    SkillPathVersion,
    StepKind,
    StepState,
    path_content_hash,
)
from roleward.engine.contracts.skill_profile import SkillProfileVersion
from roleward.engine.runtime.operation_registry import (
    APPLY_PATH_CHANGE,
    DELETE_SOURCE,
    DERIVE_GOAL_GAP,
    DERIVE_LEARNING_PATH,
    EDIT_GOAL_TARGETS,
    GET_GOAL,
    GET_PROGRESS,
    GET_SKILL_PROFILE,
    I5_OPERATION_SPECS,
    I5_OPERATIONS,
    LIST_GOAL_TEMPLATES,
    LIST_NOTES,
    LIST_SKILL_CATALOG,
    OPERATION_NAME_PATTERN,
    PREVIEW_PATH_CHANGE,
    SAVE_NOTE,
    SAVE_SKILL_PROFILE,
    SET_GOAL,
    SKIP_PATH_STEP,
    ApplyPathChangePayload,
    DeriveGoalGapPayload,
    DeriveLearningPathPayload,
    EditGoalTargetsPayload,
    GetGoalPayload,
    GetProgressPayload,
    GetSkillProfilePayload,
    ListGoalTemplatesPayload,
    ListSkillCatalogPayload,
    OperationSpec,
    SaveSkillProfilePayload,
    SetGoalPayload,
    bind_i5_operations,
    reviewed_skill_ids,
)

#: The reviewed template slug every fixture goal of a template-derived type names.
TEMPLATE_SLUG: Final[str] = "idempotent-write-endpoint"

#: A synthetic `source:<uuid7>` snapshot reference for the role-goal job advertisement.
JOB_SNAPSHOT: Final[str] = "source:0190f3a0-0000-7000-8000-000000000301"

#: A short, plausible goal title and outcome; both are learner-written text, bounded by contract.
GOAL_TITLE: Final[str] = "Ship an idempotent write endpoint"
GOAL_OUTCOME: Final[str] = "A retried request produces one effect and the same response."

#: A synthetic review note, bounded like every other learner-written profile string.
CORRECTION: Final[str] = "Corrected the level for request retry after the project review."

#: Field names no payload may carry: each would name a scope or mint an identity.
FORBIDDEN_FIELD_NAMES: Final[frozenset[str]] = frozenset(
    {"owner_id", "journey_id", "scope", "id", "record_id", "version_id", "attempt_number"}
)

#: Everything an identifier-shaped string must not be mistaken for in a field name check.
_IDENTIFIER_FIELD_NAMES: Final[tuple[str, ...]] = (
    "id",
    "ids",
    "ref",
    "refs",
    "identifier",
)


def _catalogued_skills(limit: int = 2) -> tuple[str, ...]:
    """Return canonically ordered skill identifiers the reviewed catalogue holds.

    Reading them from the committed seed rather than hard-coding them keeps a positive case honest:
    a seed revision that removed one can only make the test fail, never pass for the wrong reason.

    Args:
        limit: How many identifiers to return; the seed holds far more than any test needs.

    Returns:
        The first `limit` `skill:` identifiers in ascending order.
    """
    skills = sorted(identifier for identifier in reviewed_skill_ids() if identifier[:6] == "skill:")
    assert len(skills) >= limit, "the committed seed carries too few skill entries for these tests"
    return tuple(skills[:limit])


def _skill_profile_payload(**overrides: object) -> dict[str, object]:
    """Return one valid `save_skill_profile` payload over catalogued skills.

    Args:
        **overrides: Field values a test replaces on the two-skill example.

    Returns:
        A mutable mapping the payload model accepts: two catalogued skills at closed levels.
    """
    first, second = _catalogued_skills()
    payload: dict[str, object] = {
        "skills": (
            {"skill_id": first, "level": "basics", "note": "Read the specification once."},
            {"skill_id": second, "level": "project_use"},
        ),
        "corrections": (CORRECTION,),
        "expected_version": 1,
    }
    payload.update(overrides)
    return payload


def _goal_payload(**overrides: object) -> dict[str, object]:
    """Return one valid `set_goal` payload, with optional field overrides.

    Args:
        **overrides: Field values a test replaces on the project-goal example.

    Returns:
        A mutable mapping the payload model accepts, for a goal built from a reviewed template.
    """
    payload: dict[str, object] = {
        "type": "project",
        "title": GOAL_TITLE,
        "outcome": GOAL_OUTCOME,
        "template_slug": TEMPLATE_SLUG,
        "expected_version": 1,
    }
    payload.update(overrides)
    return payload


def _edit_targets_payload(**overrides: object) -> dict[str, object]:
    """Return one valid `edit_goal_targets` payload, with optional field overrides.

    Args:
        **overrides: Field values a test replaces on the add-one-target example.

    Returns:
        A mutable mapping the payload model accepts.
    """
    payload: dict[str, object] = {
        "add_skill_ids": (_catalogued_skills(1)[0],),
        "learner_action": "Write the endpoint and prove a retry is safe.",
        "expected_version": 2,
    }
    payload.update(overrides)
    return payload


def _path_change_preview(**overrides: object) -> dict[str, object]:
    """Return one valid `PathChangePreview`, with optional field overrides.

    Args:
        **overrides: Field values a test replaces on the empty-diff example.

    Returns:
        A mutable mapping the preview model accepts: a change that adds one step.
    """
    skill = _catalogued_skills(1)[0]
    payload: dict[str, object] = {
        "expected_path_version": 3,
        "added": (f"{skill}:{StepKind.LEARN.value}",),
    }
    payload.update(overrides)
    return payload


def _apply_payload(**overrides: object) -> dict[str, object]:
    """Return one valid `apply_path_change` payload over a preview of path version 3.

    Args:
        **overrides: Field values a test replaces on the approved example.

    Returns:
        A mutable mapping the payload model accepts.
    """
    payload: dict[str, object] = {
        "preview": _path_change_preview(),
        "expected_path_version": 3,
        "approved": True,
    }
    payload.update(overrides)
    return payload


def _delete_source_payload(**overrides: object) -> dict[str, object]:
    """Return one valid `delete_source` payload over the fixture source snapshot.

    Args:
        **overrides: Field values a test replaces on the one-source example.

    Returns:
        A mutable mapping the payload model accepts.
    """
    payload: dict[str, object] = {
        "source_id": JOB_SNAPSHOT,
        "expected_version": 1,
    }
    payload.update(overrides)
    return payload


def _passing_payload(name: str) -> dict[str, object]:
    """Return the one valid payload this catalogue's example uses for one operation.

    Args:
        name: Registered I5 operation name.

    Returns:
        A mutable mapping the operation's own payload model accepts.

    Raises:
        AssertionError: If the mapping has no example for that name. The helper is exhaustive on
            purpose, so adding an operation without an example fails here rather than
            silently skipping every table test below.
    """
    examples: Mapping[str, Callable[[], dict[str, object]]] = {
        SAVE_SKILL_PROFILE: _skill_profile_payload,
        GET_SKILL_PROFILE: _empty_payload,
        SET_GOAL: _goal_payload,
        GET_GOAL: _empty_payload,
        EDIT_GOAL_TARGETS: _edit_targets_payload,
        DERIVE_GOAL_GAP: _empty_payload,
        DERIVE_LEARNING_PATH: _empty_payload,
        GET_PROGRESS: _empty_payload,
        PREVIEW_PATH_CHANGE: _path_change_request,
        APPLY_PATH_CHANGE: _apply_payload,
        DELETE_SOURCE: _delete_source_payload,
        LIST_SKILL_CATALOG: _empty_payload,
        LIST_GOAL_TEMPLATES: _empty_payload,
        SAVE_NOTE: _note_payload,
        LIST_NOTES: _empty_payload,
        SKIP_PATH_STEP: _skip_step_payload,
    }
    builder = examples.get(name)
    assert builder is not None, f"no payload example exists for {name!r}"
    return builder()


def _note_payload(**overrides: object) -> dict[str, object]:
    """Return one valid `save_note` create payload over invented learner prose.

    A create names no identifier, because the runtime mints the `note:<uuid7>` value, and no
    expected version, because there is nothing yet to replace. The text is invented private prose
    and carries no candidate data.

    Args:
        **overrides: Field values a test replaces on the minimal create.

    Returns:
        A mutable mapping the `save_note` payload model accepts.
    """
    payload: dict[str, object] = {
        "text": "Re-read the container lifetime section before the next exercise.",
    }
    payload.update(overrides)
    return payload


def _skip_step_payload(**overrides: object) -> dict[str, object]:
    """Return one valid `skip_path_step` payload: one validation step skipped with a reason.

    The step key names its own skill and kind, `f"{skill_id}:{kind}"`, which is the only spelling a
    step key may take. The reason is invented learner prose: a skip the learner explained rather
    than a silent omission.

    Args:
        **overrides: Field values a test replaces on the minimal skip.

    Returns:
        A mutable mapping the `skip_path_step` payload model accepts.
    """
    payload: dict[str, object] = {
        "step_key": "skill:example-endpoint:validate",
        "path_version": 1,
        "reason": "I have already validated this at work.",
    }
    payload.update(overrides)
    return payload


def _empty_payload(**overrides: object) -> dict[str, object]:
    """Return an empty payload, for the reads whose pins are all optional.

    Args:
        **overrides: Field values a test adds to the otherwise empty payload.

    Returns:
        A mutable mapping: empty for the scope-only reads, and carrying whatever a table test adds.
    """
    return dict(overrides)


def _path_change_request(**overrides: object) -> dict[str, object]:
    """Return one valid `preview_path_change` payload: the frozen `PathChangeRequest`.

    Args:
        **overrides: Field values a test replaces on the availability-change example.

    Returns:
        A mutable mapping the committed change-request contract accepts.
    """
    payload: dict[str, object] = {
        "expected_path_version": 3,
        "goal_version": 2,
        "profile_version": 1,
        "availability_minutes": 240,
        "note": "I have two fewer hours a week from next month.",
    }
    payload.update(overrides)
    return payload


# --- The catalogue -----------------------------------------------------------------------------


def test_the_catalogue_is_exactly_the_sixteen_goal_layer_operations_in_order() -> None:
    """The closed surface is the twelve goal-layer operations plus deletion, the two notes, and the
    one path-step write added beside the progress fold."""
    assert I5_OPERATIONS == (
        "save_skill_profile",
        "get_skill_profile",
        "set_goal",
        "get_goal",
        "edit_goal_targets",
        "derive_goal_gap",
        "derive_learning_path",
        "get_progress",
        "preview_path_change",
        "apply_path_change",
        "delete_source",
        "list_skill_catalog",
        "list_goal_templates",
        "save_note",
        "list_notes",
        "skip_path_step",
    )
    assert len(set(I5_OPERATIONS)) == len(I5_OPERATIONS)
    assert tuple(spec.name for spec in I5_OPERATION_SPECS) == I5_OPERATIONS


def test_every_registered_name_is_identifier_shaped_and_registered_once() -> None:
    """Each name matches the catalogue grammar, so the transport and telemetry can carry it."""
    for name in I5_OPERATIONS:
        assert OPERATION_NAME_PATTERN.fullmatch(name) is not None, name
    assert len(set(I5_OPERATIONS)) == len(I5_OPERATION_SPECS)


def test_no_i5_name_collides_with_an_i2_i4_or_probe_name() -> None:
    """The goal layer adds names; it does not shadow an operation another catalogue registered."""
    from roleward.engine.runtime.operation_registry import I2_I4_OPERATIONS

    assert set(I5_OPERATIONS).isdisjoint(I2_I4_OPERATIONS)


@pytest.mark.parametrize("spec", I5_OPERATION_SPECS, ids=lambda spec: spec.name)
def test_every_spec_declares_two_strict_models(spec: OperationSpec) -> None:
    """Both models of every entry are closed `StrictModel` subclasses."""
    for model in (spec.payload_model, spec.result_model):
        assert issubclass(model, StrictModel), (spec.name, model)
        assert model.model_config.get("extra") == "forbid", (spec.name, model)


@pytest.mark.parametrize("spec", I5_OPERATION_SPECS, ids=lambda spec: spec.name)
def test_every_catalogue_entry_has_one_valid_synthetic_payload(spec: OperationSpec) -> None:
    """Each entry's own payload model accepts the catalogue's synthetic example."""
    payload = spec.payload_model.model_validate(_passing_payload(spec.name))

    assert isinstance(payload, spec.payload_model)
    assert payload.schema_version == CONTRACT_SCHEMA_VERSION


def test_a_duplicate_catalogue_name_is_refused() -> None:
    """Two specs under one name would silently shadow one operation, so the catalogue refuses it."""
    spec = I5_OPERATION_SPECS[0]

    with pytest.raises(ValueError, match="exactly once"):
        _checked_with(I5_OPERATION_SPECS + (spec,))


def test_an_out_of_order_or_short_catalogue_is_refused() -> None:
    """A missing or reordered entry would register an unreachable surface, so import fails."""
    with pytest.raises(ValueError, match="exactly once"):
        _checked_with(I5_OPERATION_SPECS[1:])
    with pytest.raises(ValueError, match="exactly once"):
        _checked_with(tuple(reversed(I5_OPERATION_SPECS)))


def test_a_name_that_is_not_identifier_shaped_is_refused() -> None:
    """An operation name is server vocabulary, so a name outside the grammar is unregistrable."""
    spec = I5_OPERATION_SPECS[0]

    with pytest.raises(ValueError, match="identifier-shaped"):
        _checked_with(
            (OperationSpec("Save Skill Profile", spec.payload_model, spec.result_model),)
            + I5_OPERATION_SPECS[1:]
        )


def _checked_with(specs: tuple[OperationSpec, ...]) -> tuple[OperationSpec, ...]:
    """Run the catalogue's own import-time check over a candidate list.

    Args:
        specs: Candidate catalogue to verify.

    Returns:
        The candidate when it passes.

    Raises:
        ValueError: Whatever the catalogue's own checker refuses.
    """
    from roleward.engine.runtime.operation_registry import _checked_i5_specs  # pyright: ignore[reportPrivateUsage]

    return _checked_i5_specs(specs)


# --- The result documents ----------------------------------------------------------------------


def test_every_read_result_is_the_frozen_v4_document_it_claims() -> None:
    """Each result model is the committed contract itself, so a schema drift fails here."""
    expected: Mapping[str, type[StrictModel]] = {
        SAVE_SKILL_PROFILE: SkillProfileVersion,
        GET_SKILL_PROFILE: SkillProfileVersion,
        SET_GOAL: Goal,
        GET_GOAL: Goal,
        EDIT_GOAL_TARGETS: Goal,
        DERIVE_GOAL_GAP: GoalGap,
        DERIVE_LEARNING_PATH: SkillPathVersion,
        GET_PROGRESS: ProgressCheck,
        PREVIEW_PATH_CHANGE: PathChangePreview,
        APPLY_PATH_CHANGE: SkillPathVersion,
        DELETE_SOURCE: DeleteSourceResult,
        LIST_SKILL_CATALOG: SkillCatalog,
        LIST_GOAL_TEMPLATES: GoalTemplateCatalog,
        SAVE_NOTE: NotebookNoteVersion,
        LIST_NOTES: NotebookNoteList,
        SKIP_PATH_STEP: ProgressCheck,
    }

    for spec in I5_OPERATION_SPECS:
        assert spec.result_model is expected[spec.name], spec.name
    assert set(expected) == set(I5_OPERATIONS)


def test_every_i5_result_model_is_published_by_the_v4_schema_set() -> None:
    """A result document no committed version publishes would be a contract nobody reviewed."""
    from roleward.engine.contracts.schema_manifest import SCHEMA_I5_EXPORTS

    published = set(SCHEMA_I5_EXPORTS)
    for spec in I5_OPERATION_SPECS:
        assert spec.result_model in published, spec.name


def test_preview_path_change_takes_the_committed_change_request() -> None:
    """The preview's input is the frozen proposal contract, not a second envelope around it."""
    spec = next(entry for entry in I5_OPERATION_SPECS if entry.name == PREVIEW_PATH_CHANGE)

    assert spec.payload_model is PathChangeRequest


def test_no_result_is_wrapped_in_a_second_envelope_that_duplicates_it() -> None:
    """A result carries no field the frozen document already states under the same meaning."""
    documents = {spec.result_model for spec in I5_OPERATION_SPECS}
    for spec in I5_OPERATION_SPECS:
        assert spec.result_model in documents, spec.name
        # A wrapper would name the document inside itself, which no frozen v4 contract does.
        assert not any(
            field.annotation in documents
            for field in spec.result_model.model_fields.values()
            if field.annotation is not None
        ), spec.name


# --- Scope and identifiers ---------------------------------------------------------------------


@pytest.mark.parametrize("spec", I5_OPERATION_SPECS, ids=lambda spec: spec.name)
def test_a_payload_cannot_name_the_owner_the_journey_or_a_scope(spec: OperationSpec) -> None:
    """An owner, journey or scope key is an unknown field in every I5 payload."""
    fields = set(spec.payload_model.model_fields)

    assert fields.isdisjoint(FORBIDDEN_FIELD_NAMES), spec.name
    with pytest.raises(ValidationError):
        spec.payload_model.model_validate(
            {
                **_passing_payload(spec.name),
                "owner_id": "owner-fixture-a",
                "journey_id": "journey:0190f3a0-0000-7000-8000-0000000000a1",
            }
        )


@pytest.mark.parametrize("spec", I5_OPERATION_SPECS, ids=lambda spec: spec.name)
def test_no_payload_field_can_mint_a_record_identifier(spec: OperationSpec) -> None:
    """A payload field named for an identity is refused by the table test, whatever its type."""
    minting = {
        name
        for name in spec.payload_model.model_fields
        if any(name == banned for banned in FORBIDDEN_FIELD_NAMES)
        or re.fullmatch(r"(?:.*_)?(?:id|ids|ref|refs)", name) is not None
        and not _is_a_canonical_reference(name)
    }

    assert minting == set(), (spec.name, sorted(minting))


def _is_a_canonical_reference(field_name: str) -> bool:
    """Report whether an `*_id`/`*_ids` field names existing knowledge rather than a new record.

    A canonical reference is legitimate: a target names a skill the catalogue already holds, and a
    goal names a saved job snapshot the journey already has. The names a runtime mints — a profile
    version, a goal, a path, a step key, a preview — are not.

    Args:
        field_name: Payload field name under test.

    Returns:
        True only for the reference fields the catalogue justifies.
    """
    return field_name in {
        "skill_id",
        "skill_ids",
        "add_skill_ids",
        "remove_skill_ids",
        "job_snapshot_ref",
        "source_id",
        # A note save names the note an update rewrites and the objective the note was written
        # against. Both address a record that already exists: the runtime mints a note's identifier
        # and the path segment carries it, and an objective is a canonical `objective:<slug>` the
        # plan already holds. The rule this test protects is "a caller cannot mint a record the
        # engine owns", not "no payload may name a record", so the two are references rather than
        # minting fields. `test_a_payload_cannot_create_a_note_under_a_client_chosen_identifier` in
        # `tests/api/test_i5_notes.py` closes the hole this allowance could otherwise open: a
        # caller-supplied `note:` identifier can address a stored note and can never create one.
        "note_id",
        "objective_id",
    }


def _refusal_code(error: ValidationError) -> ErrorCode:
    """Return the `ErrorCode` a payload validator raised, without indexing a typed dict blindly.

    A `model_validator` that raises `ContractValidationError` reaches the caller wrapped in a
    pydantic `ValidationError`, and pydantic carries the original exception in the first failure's
    optional `ctx` mapping. Reading it through a helper keeps the typed-dict access checked in one
    place instead of at eight call sites.

    Args:
        error: Validation error raised while building a payload model.

    Returns:
        The closed error code the payload's own validator chose.

    Raises:
        AssertionError: If pydantic reported no nested exception, which would mean the payload was
            refused by a field check rather than by the catalogue rule under test.
    """
    return _refusal(error).code


def _refusal(error: ValidationError) -> ContractValidationError:
    """Return the typed contract refusal a payload validator raised.

    Args:
        error: Validation error raised while building a payload model.

    Returns:
        The original `ContractValidationError` pydantic wrapped, so a test can assert on its code
        and on the text its message carries.

    Raises:
        AssertionError: If pydantic reported no nested exception, which would mean the payload was
            refused by a field check rather than by the catalogue rule under test.
    """
    context = error.errors()[0].get("ctx")
    assert context is not None, "the payload was refused without a typed reason"
    original = context.get("error")
    assert isinstance(original, ContractValidationError), original
    return original


@pytest.mark.parametrize("spec", I5_OPERATION_SPECS, ids=lambda spec: spec.name)
def test_every_payload_version_pin_is_a_positive_record_version(spec: OperationSpec) -> None:
    """A zero or negative version pin is refused; `None` is accepted where the model offers it."""
    for field_name in spec.payload_model.model_fields:
        if "version" not in field_name:
            continue
        payload = _passing_payload(spec.name)
        for refused in (0, -1):
            with pytest.raises(ValidationError):
                spec.payload_model.model_validate({**payload, field_name: refused})


def test_a_first_save_may_assert_no_version_and_a_later_one_may_not_be_negative() -> None:
    """The expected version is nullable exactly where the first save has no version yet."""
    payload = _skill_profile_payload()
    assert SaveSkillProfilePayload.model_validate({**payload, "expected_version": None})

    with pytest.raises(ValidationError):
        SaveSkillProfilePayload.model_validate({**payload, "expected_version": 0})


# --- Validation of the payloads ----------------------------------------------------------------


def test_a_skill_outside_the_reviewed_catalogue_is_refused_as_an_unknown_reference() -> None:
    """A canonical id the catalogue does not hold is refused, never dropped from the profile."""
    unknown = "skill:not-in-the-reviewed-catalogue"

    with pytest.raises(ValidationError) as raised:
        SaveSkillProfilePayload.model_validate(
            {"skills": ({"skill_id": unknown, "level": "basics"},)}
        )

    error = _refusal_code(raised.value)
    assert error is ErrorCode.UNKNOWN_REFERENCE


def test_an_added_target_outside_the_reviewed_catalogue_is_an_unknown_reference() -> None:
    """A learner-added target must come from the reviewed catalogue (ADR-014 §9)."""
    with pytest.raises(ValidationError) as raised:
        EditGoalTargetsPayload.model_validate(
            _edit_targets_payload(add_skill_ids=("skill:not-in-the-reviewed-catalogue",))
        )

    assert _refusal_code(raised.value) is ErrorCode.UNKNOWN_REFERENCE


def test_a_skill_id_that_is_not_canonical_is_refused_at_the_field() -> None:
    """A skill id is the canonical `skill:`/`concept:` form, so another prefix is refused."""
    for candidate in ("api-idempotency", "resource:api-idempotency", "skill:Not A Slug"):
        with pytest.raises(ValidationError):
            SaveSkillProfilePayload.model_validate(
                {"skills": ({"skill_id": candidate, "level": "basics"},)}
            )


def test_an_uppercase_identifier_is_normalised_rather_than_refused() -> None:
    """D-04 normalises a canonical identifier before the grammar check, so case is not an error."""
    payload = SaveSkillProfilePayload.model_validate(
        {"skills": ({"skill_id": "SKILL:API-IDEMPOTENCY", "level": "basics"},)}
    )

    assert payload.skills[0].skill_id == "skill:api-idempotency"


def test_a_blank_or_oversized_goal_title_is_refused() -> None:
    """Free text is bounded and never an identifier, so an empty or pasted title is refused."""
    for title in ("", "   ", "x" * (GOAL_TITLE_MAX_LENGTH + 1)):
        with pytest.raises(ValidationError):
            SetGoalPayload.model_validate(_goal_payload(title=title))


def test_a_blank_or_oversized_outcome_or_correction_is_refused() -> None:
    """The outcome and a correction are bounded prose, so neither can become a pasted document."""
    with pytest.raises(ValidationError):
        SetGoalPayload.model_validate(_goal_payload(outcome="   "))
    with pytest.raises(ValidationError):
        SaveSkillProfilePayload.model_validate({**_skill_profile_payload(), "corrections": ("",)})


def test_a_template_goal_without_a_reviewed_template_is_an_unknown_reference() -> None:
    """Without a template there is no reviewed source for a project goal's targets."""
    with pytest.raises(ValidationError) as raised:
        SetGoalPayload.model_validate(_goal_payload(template_slug=None))

    assert _refusal_code(raised.value) is ErrorCode.UNKNOWN_REFERENCE


def test_a_role_goal_naming_a_template_is_refused() -> None:
    """A role goal is built from an advert, so a template here would label its targets wrongly."""
    with pytest.raises(ValidationError) as raised:
        SetGoalPayload.model_validate(_goal_payload(type="role", template_slug=TEMPLATE_SLUG))

    assert _refusal_code(raised.value) is ErrorCode.INVALID_DOCUMENT


def test_a_template_goal_naming_a_job_snapshot_is_refused() -> None:
    """Only a role goal targets an employer advert."""
    with pytest.raises(ValidationError) as raised:
        SetGoalPayload.model_validate(_goal_payload(job_snapshot_ref=JOB_SNAPSHOT))

    assert _refusal_code(raised.value) is ErrorCode.INVALID_DOCUMENT


def test_a_role_goal_may_name_a_saved_job_snapshot() -> None:
    """The role case is accepted, so the refusals above are not vacuous."""
    payload = SetGoalPayload.model_validate(
        _goal_payload(type="role", template_slug=None, job_snapshot_ref=JOB_SNAPSHOT)
    )

    assert payload.job_snapshot_ref == JOB_SNAPSHOT


def test_a_goal_revision_that_changes_nothing_is_refused() -> None:
    """An empty revision would mint a goal version that records no decision."""
    with pytest.raises(ValidationError) as raised:
        EditGoalTargetsPayload.model_validate(
            _edit_targets_payload(add_skill_ids=(), remove_skill_ids=())
        )

    assert _refusal_code(raised.value) is ErrorCode.INVALID_DOCUMENT


def test_a_goal_revision_that_adds_and_removes_one_skill_is_refused() -> None:
    """One revision describes one target set, so a skill lands on exactly one side."""
    skill = _catalogued_skills(1)[0]

    with pytest.raises(ValidationError) as raised:
        EditGoalTargetsPayload.model_validate(
            _edit_targets_payload(add_skill_ids=(skill,), remove_skill_ids=(skill,))
        )

    assert _refusal_code(raised.value) is ErrorCode.INVALID_DOCUMENT


def test_a_goal_revision_that_repeats_a_skill_is_refused() -> None:
    """A repeated identifier would count one decision twice."""
    skill = _catalogued_skills(1)[0]

    with pytest.raises(ValidationError) as raised:
        EditGoalTargetsPayload.model_validate(_edit_targets_payload(add_skill_ids=(skill, skill)))

    assert _refusal_code(raised.value) is ErrorCode.INVALID_DOCUMENT


def test_an_approval_of_another_path_version_is_a_stale_version() -> None:
    """Applying a preview against a path the learner was never shown is refused as stale."""
    with pytest.raises(ValidationError) as raised:
        ApplyPathChangePayload.model_validate(_apply_payload(expected_path_version=4))

    assert _refusal_code(raised.value) is ErrorCode.STALE_VERSION


def test_a_declined_preview_is_not_representable_as_an_application() -> None:
    """A declined preview writes nothing, so the approval flag has exactly one value."""
    with pytest.raises(ValidationError):
        ApplyPathChangePayload.model_validate(_apply_payload(approved=False))


def test_the_approved_preview_is_accepted_when_it_addresses_the_same_path() -> None:
    """The matching case is accepted, so the two refusals above are not vacuous."""
    payload = ApplyPathChangePayload.model_validate(_apply_payload())

    assert payload.expected_path_version == payload.preview.expected_path_version
    assert payload.approved is True


# --- Binding -----------------------------------------------------------------------------------


def test_binding_refuses_a_handler_no_i5_entry_declares() -> None:
    """A name outside the goal-layer catalogue would widen the surface, so binding refuses it."""

    def handler(request: object) -> StrictModel:
        """Refuse to run; this handler must never be registered.

        Args:
            request: Unused.

        Raises:
            AssertionError: Always.
        """
        del request
        raise AssertionError("an unbound name must be refused before its handler can run")

    with pytest.raises(ValueError, match="no I5 catalogue entry"):
        bind_i5_operations({"invent_goal_operation": handler})  # pyright: ignore[reportArgumentType]


def test_binding_registers_only_the_entries_with_a_handler() -> None:
    """Partial binding is the visible gap: an entry with no handler stays unregistered."""
    bound = bind_i5_operations(
        {GET_SKILL_PROFILE: _never_called, LIST_SKILL_CATALOG: _never_called}
    )

    assert tuple(operation.name for operation in bound) == (GET_SKILL_PROFILE, LIST_SKILL_CATALOG)
    registers = {operation.name for operation in bound}
    assert set(I5_OPERATIONS) - registers == set(I5_OPERATIONS) - {
        GET_SKILL_PROFILE,
        LIST_SKILL_CATALOG,
    }


def test_binding_nothing_registers_nothing() -> None:
    """An empty mapping binds no name, which is how every I5 name stays a policy rejection."""
    assert bind_i5_operations({}) == ()


def test_a_bound_operation_carries_the_catalogue_models_unchanged() -> None:
    """The bound triple reuses the spec's models, so no handler substitutes another pair."""
    spec = next(entry for entry in I5_OPERATION_SPECS if entry.name == GET_GOAL)
    bound = bind_i5_operations({GET_GOAL: _never_called})

    assert bound[0].payload_model is spec.payload_model
    assert bound[0].result_model is spec.result_model
    assert bound[0].payload_model is GetGoalPayload


def test_every_declared_get_payload_accepts_no_fields() -> None:
    """The four scope-only reads and the two catalogue reads accept exactly an empty payload."""
    empty_models = (
        GetSkillProfilePayload,
        GetGoalPayload,
        ListSkillCatalogPayload,
        ListGoalTemplatesPayload,
    )
    for model in empty_models:
        assert set(model.model_fields) == {"schema_version"}, model.__name__
        with pytest.raises(ValidationError):
            model.model_validate({"journey_id": "journey:0190f3a0-0000-7000-8000-0000000000a1"})


def test_the_version_pin_payloads_accept_an_empty_payload() -> None:
    """A derived read may be asked for the current versions, so every pin is optional."""
    assert DeriveGoalGapPayload.model_validate({}).goal_version is None
    assert DeriveLearningPathPayload.model_validate({}).gap_watermark is None
    assert GetProgressPayload.model_validate({}).path_version is None


def _never_called(request: object) -> StrictModel:
    """Stand in for a handler binding tests must never invoke.

    Args:
        request: Unused.

    Raises:
        AssertionError: Always, because a binding test only proves the mapping, not the call.
    """
    del request
    raise AssertionError("a binding test never invokes a handler")


# --- The frozen documents a result carries -----------------------------------------------------


def test_a_path_result_carries_a_truthful_content_hash() -> None:
    """A `SkillPathVersion` result is the frozen document, so its own hash rule still applies."""
    skill = _catalogued_skills(1)[0]
    step = PathStep(
        step_key=f"{skill}:{StepKind.LEARN.value}",
        skill_id=skill,
        kind=StepKind.LEARN,
    )
    document = {
        "version": 1,
        "goal_version": 1,
        "graph_version": "graph-v1",
        "profile_version": 1,
        "policy_version": "path-policy/v1",
        "steps": (step,),
        "content_hash": path_content_hash((step,)),
    }

    parsed = SkillPathVersion.model_validate(document)
    assert parsed.content_hash == document["content_hash"]
    # A hash of other bytes is refused, so the truthful one above is not accepted by accident.
    with pytest.raises(ValidationError):
        SkillPathVersion.model_validate({**document, "content_hash": "0" * 64})


def test_a_progress_result_names_a_next_step_its_own_fold_carries() -> None:
    """`get_progress` answers with `ProgressCheck`, whose own invariant still holds."""
    skill = _catalogued_skills(1)[0]
    with pytest.raises(ValidationError):
        ProgressCheck.model_validate(
            {
                "path_version": 1,
                "goal_version": 1,
                "watermark": 0,
                "next_step": f"{skill}:{StepKind.LEARN.value}",
            }
        )


def test_the_catalogue_reads_answer_the_reviewed_document_types() -> None:
    """The two shared-knowledge reads carry the reviewed catalogues and nothing journey-scoped."""
    assert SkillCatalog.model_fields.keys() == {"schema_version", "document_version", "entries"}
    assert GoalTemplateCatalog.model_fields.keys() == {
        "schema_version",
        "document_version",
        "templates",
    }


def test_no_contract_error_carries_a_payload_value() -> None:
    """A refusal names the identifier the caller sent and never another actor's content."""
    unknown = "skill:not-in-the-reviewed-catalogue"
    with pytest.raises(ValidationError) as raised:
        SaveSkillProfilePayload.model_validate(
            {"skills": ({"skill_id": unknown, "level": "basics", "note": "private note text"},)}
        )

    code = _refusal_code(raised.value)
    assert code is ErrorCode.UNKNOWN_REFERENCE
    # The refusal text names the caller's own identifier and never the profile note beside it.
    refusal = _refusal(raised.value)
    assert "private note text" not in str(refusal)


@pytest.fixture(autouse=True)
def _no_network_used() -> Iterator[None]:
    """Document that nothing in this module opens a socket.

    Yields:
        Control to the test. The session-wide guard in `tests/conftest.py` enforces the rule; this
        fixture exists so the module's own claim is visible where the module is read.
    """
    yield


def test_the_reviewed_catalogue_helper_returns_canonical_identifiers() -> None:
    """The positive fixtures are read from the committed seed, so they cannot silently drift."""
    skills = _catalogued_skills(2)

    assert len(skills) == 2
    assert list(skills) == sorted(skills)
    for skill in skills:
        assert skill.startswith("skill:")
        # The identifier the fixture returns is the canonical alias's own accepted shape, so a
        # seed entry that stopped satisfying it would fail here rather than in a payload test.
        assert (
            SaveSkillProfilePayload.model_validate(
                {"skills": ({"skill_id": skill, "level": "never"},)}
            )
            .skills[0]
            .skill_id
            == skill
        )


def test_a_step_key_the_catalogue_does_not_declare_is_still_a_valid_preview_entry() -> None:
    """A preview reports step keys, which are derived spellings and not new identifiers."""
    skill = _catalogued_skills(1)[0]
    preview = PathChangePreview.model_validate(
        _path_change_preview(
            added=(f"{skill}:{StepKind.VALIDATE.value}",),
            reordered=(),
        )
    )

    assert preview.added == (f"{skill}:{StepKind.VALIDATE.value}",)
    assert StepState.NOT_STARTED.value == "not_started"
    assert path_content_hash(()) == path_content_hash(())
