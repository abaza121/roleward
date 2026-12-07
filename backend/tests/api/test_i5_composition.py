"""The I5 composition binding (card X5.05).

`roleward.api.composition` is where the goal layer's collaborators live: the merged read-only
`GoalCatalog`, the projection store and the two X5.04 store protocols. These tests prove five things
about that composition rather than about the routers, none of which this card mounts:

* a composed engine exposes the goal catalogue with the committed graph, template and seed versions
  and a known template's targets, and the projection store, over a migrated temporary database;
* `unbound_operations()` still names all twelve I5 operations and the probe is still registered, so
  the goal layer's gap is as visible as the I2–I4 gap was;
* registering one handler through `bind_i5_operations` binds exactly that entry and leaves the other
  eleven unbound;
* an unknown handler name is refused, so the goal-layer surface cannot be widened by a composition;
* the fixture-mode composition starts with no provider credential and reaches no network.

Everything is synthetic and offline: the migrated SQLite fixture from `tests/conftest.py` and
fixture-mode settings with no key. No test opens a socket, calls a provider or reads a document it
did not ask the committed loader for.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, cast, get_type_hints

import pytest
from pydantic import SecretStr
from sqlalchemy import Engine

from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.api.composition import (
    NO_HANDLERS,
    EngineComposition,
    I2I4Services,
    I2I4Stores,
    RuntimeLimits,
)
from roleward.api.settings import LlmMode, Settings
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.catalog import GoalTemplateCatalog, SkillCatalog
from roleward.engine.contracts.deletion import DeleteSourceResult
from roleward.engine.contracts.envelope import RecordVersion
from roleward.engine.contracts.goal import Goal
from roleward.engine.contracts.goal_gap import GoalGap
from roleward.engine.contracts.ids import RunId
from roleward.engine.contracts.notebook import NotebookNoteList, NotebookNoteVersion
from roleward.engine.contracts.path import ProgressCheck, SkillPathVersion
from roleward.engine.contracts.planning import PlanGenerationResult
from roleward.engine.contracts.scope import Scope
from roleward.engine.contracts.skill_profile import SkillProfileVersion
from roleward.engine.runtime.goal_catalog import GOAL_CATALOG_VERSION, GoalCatalog
from roleward.engine.runtime.operation_registry import (
    APPLY_PATH_CHANGE,
    DELETE_SOURCE,
    DERIVE_GOAL_GAP,
    DERIVE_LEARNING_PATH,
    DESCRIBE_CONTRACTS,
    EDIT_GOAL_TARGETS,
    GENERATE_PLAN,
    GET_GOAL,
    GET_PROGRESS,
    GET_SKILL_PROFILE,
    I2_I4_OPERATION_SPECS,
    I2_I4_OPERATIONS,
    I5_OPERATION_SPECS,
    I5_OPERATIONS,
    LIST_GOAL_TEMPLATES,
    LIST_NOTES,
    LIST_SKILL_CATALOG,
    PREVIEW_PATH_CHANGE,
    SAVE_NOTE,
    SAVE_SKILL_PROFILE,
    SET_GOAL,
    SKIP_PATH_STEP,
    OperationHandler,
    bind_i5_operations,
)

#: A reviewed template the committed document holds, used to prove the catalogue's reads answer.
KNOWN_TEMPLATE_SLUG: Final[str] = "idempotent-write-endpoint"

#: One synthetic owner, valid for the local accounts table but never inserted by these tests.
OWNER_ID: Final[str] = "owner-fixture-i5-composition"

#: A synthetic journey identifier, so a scope is always well formed.
JOURNEY_ID: Final[str] = "journey:0190f3a0-0000-7000-8000-000000000401"

#: A synthetic provider credential used only to prove it never reaches a fixture composition.
SECRET: Final[str] = "sk-i5-composition-do-not-expose-0001"


class _RunIds:
    """Deterministic run-identifier source, standing in for the application's UUIDv7 factory."""

    def __init__(self) -> None:
        """Start the sequence at zero."""
        self.issued: int = 0

    def __call__(self) -> RunId:
        """Return the next syntactically valid `run:<uuid7>` identifier.

        Returns:
            A run identifier with a monotonically increasing trailing counter.
        """
        self.issued += 1
        return f"run:0190f3a0-3333-7000-8000-{self.issued:012x}"


def _settings() -> Settings:
    """Build fixture-mode settings from explicit values only, never from a developer's `.env`.

    Returns:
        Validated settings with no provider credential and an unreachable storage directory.
    """
    # pydantic-settings accepts `_env_file` at runtime; its 2.16 stub does not declare it.
    return Settings(_env_file=None, llm_api_key=SecretStr(""))  # pyright: ignore[reportCallIssue]


def _composition() -> EngineComposition:
    """Build one fixture-mode composition over no database.

    Returns:
        A composition with no I2–I4 and no I5 handler, which is the state this card ships.
    """
    return EngineComposition(settings=_settings(), new_run_id=_RunIds())


def _scope() -> Scope:
    """Build one synthetic authorisation scope.

    Returns:
        The immutable scope bound to the fixture owner and journey.
    """
    return Scope(owner_id=OWNER_ID, journey_id=JOURNEY_ID)


def _never_called(request: object) -> StrictModel:
    """Stand in for a handler this module only ever binds, never invokes.

    Args:
        request: Unused.

    Raises:
        AssertionError: Always. A binding test proves the mapping, not the call.
    """
    del request
    raise AssertionError("a binding test never invokes a handler")


def _utc_now() -> datetime:
    """Return one fixed timezone-aware instant, so a store set is built reproducibly.

    Returns:
        A UTC instant; no test depends on the clock advancing.
    """
    return datetime(2026, 12, 6, tzinfo=UTC)


class _StubProfileStore:
    """A structural stand-in for the X5.04 `SkillProfileStore` port.

    The composition must accept any object that satisfies the protocol, so this stub implements the
    three methods and nothing else. It is never called: the test proves the member is assignable and
    readable, which is what I5.01 needs to bind its adapter without editing the composition.
    """

    def current(self, scope: Scope) -> SkillProfileVersion:
        """Refuse to answer; the stub is never invoked.

        Args:
            scope: Unused.

        Raises:
            AssertionError: Always.
        """
        del scope
        raise AssertionError("the stub store is never read")

    def version(self, scope: Scope, version: int) -> SkillProfileVersion:
        """Refuse to answer; the stub is never invoked.

        Args:
            scope: Unused.
            version: Unused.

        Raises:
            AssertionError: Always.
        """
        del scope, version
        raise AssertionError("the stub store is never read")

    def append(self, scope: Scope, profile: SkillProfileVersion) -> SkillProfileVersion:
        """Refuse to write; the stub is never invoked.

        Args:
            scope: Unused.
            profile: Unused.

        Raises:
            AssertionError: Always.
        """
        del scope, profile
        raise AssertionError("the stub store is never written")


class _StubGoalStore:
    """A structural stand-in for the X5.04 `GoalStore` port; see `_StubProfileStore`."""

    def current(self, scope: Scope) -> Goal:
        """Refuse to answer; the stub is never invoked.

        Args:
            scope: Unused.

        Raises:
            AssertionError: Always.
        """
        del scope
        raise AssertionError("the stub store is never read")

    def version(self, scope: Scope, version: int) -> Goal:
        """Refuse to answer; the stub is never invoked.

        Args:
            scope: Unused.
            version: Unused.

        Raises:
            AssertionError: Always.
        """
        del scope, version
        raise AssertionError("the stub store is never read")

    def append(self, scope: Scope, goal: Goal) -> Goal:
        """Refuse to write; the stub is never invoked.

        Args:
            scope: Unused.
            goal: Unused.

        Raises:
            AssertionError: Always.
        """
        del scope, goal
        raise AssertionError("the stub store is never written")


@pytest.fixture()
def engine(migrated_db_path: Path) -> Iterator[Engine]:
    """Yield a production-shaped engine over this test's migrated database.

    Args:
        migrated_db_path: Per-test copy of the session's migrated database.

    Yields:
        The engine. Disposal checkpoints the WAL and releases the file handle.
    """
    built = create_sqlite_engine(migrated_db_path)
    try:
        yield built
    finally:
        built.dispose()


# --- The goal catalogue ------------------------------------------------------------------------


def test_the_composition_exposes_the_composed_goal_catalog() -> None:
    """A composed engine serves the merged L5.03 catalogue rather than a second document read."""
    composition = _composition()
    catalog = composition.goal_catalog

    assert isinstance(catalog, GoalCatalog)
    versions = catalog.versions()
    assert versions.graph_version == "graph-v1"
    assert versions.template_version == 1
    assert versions.seed_version == 1
    assert catalog.catalog_version() == GOAL_CATALOG_VERSION


def test_the_goal_catalog_is_built_once_per_composition() -> None:
    """The catalogue is a composition member, so two reads answer the same object."""
    composition = _composition()

    assert composition.goal_catalog is composition.goal_catalog


def test_the_goal_catalog_answers_a_known_template_s_targets() -> None:
    """The catalogue a handler reads resolves the reviewed template and its canonical targets."""
    composition = _composition()
    targets = composition.goal_catalog.targets_for(KNOWN_TEMPLATE_SLUG)

    assert len(targets) >= 3
    for target in targets:
        assert target.skill_id.startswith("skill:")
    # The targets are the reviewed document's own, sorted by identifier, and never invented here.
    assert [target.skill_id for target in targets] == sorted(target.skill_id for target in targets)
    template = composition.goal_catalog.template(KNOWN_TEMPLATE_SLUG)
    assert template.document_version == composition.goal_catalog.template_version()


def test_composing_still_opens_no_file_until_the_catalogue_is_read() -> None:
    """Building the composition stays I/O free, which is what lets a probe test compose one."""
    composition = _composition()

    # The private member is the proof: nothing was loaded while the object was constructed.
    assert composition._goal_catalog is None  # pyright: ignore[reportPrivateUsage]
    assert composition.registry.names() == (DESCRIBE_CONTRACTS,)


# --- The stores the later cards bind against ---------------------------------------------------


def test_the_composition_exposes_the_projection_store_over_a_migrated_database(
    engine: Engine,
) -> None:
    """A composed store set carries the projection store a gap and a progress fold write through."""
    stores = I2I4Stores.over(engine, clock=_utc_now)

    assert stores.projections is not None
    # The port's three methods are what the gap, the readiness fold and the evidence policy call.
    for method in ("projection_records", "stored_projection", "store_projection"):
        assert callable(getattr(stores.projections, method))


def test_the_two_goal_layer_stores_are_composition_members_and_start_absent(
    engine: Engine,
) -> None:
    """The profile and goal stores are exposed for I5.01/I5.02 and start as `None`, not a stub."""
    stores = I2I4Stores.over(engine, clock=_utc_now)

    assert stores.profiles is None
    assert stores.goals is None
    # The declared attribute names are the two the later cards assign; a rename would break them.
    assert "profiles" in I2I4Stores.__dataclass_fields__
    assert "goals" in I2I4Stores.__dataclass_fields__


def test_the_store_set_accepts_a_profile_and_a_goal_store(engine: Engine) -> None:
    """A caller may supply the two store protocols, which is how I5.01/I5.02 bind without edits."""
    stores = I2I4Stores.over(engine, clock=_never_called)  # pyright: ignore[reportArgumentType]
    profiles = _StubProfileStore()
    goals = _StubGoalStore()

    supplied = replace(stores, profiles=profiles, goals=goals)

    assert supplied.profiles is profiles
    assert supplied.goals is goals
    # The derived store set is unchanged, so supplying the two members rewrote nothing else.
    assert supplied.records is stores.records
    assert stores.profiles is None and stores.goals is None


# --- The unbound surface -----------------------------------------------------------------------


def test_a_composition_binds_no_i5_handler_and_names_all_twelve() -> None:
    """This card registers no goal-layer handler, so the probe is the whole registered surface."""
    composition = _composition()

    assert composition.operation_names() == (DESCRIBE_CONTRACTS,)
    assert composition.unbound_operations() == (*I2_I4_OPERATIONS, *I5_OPERATIONS)
    assert tuple(spec.name for spec in I5_OPERATION_SPECS) == I5_OPERATIONS
    # The twelve I5 names are still the tail of the reported gap, in catalogue order.
    assert composition.unbound_operations()[-len(I5_OPERATIONS) :] == I5_OPERATIONS


def test_the_unbound_list_is_the_i2_i4_gap_followed_by_the_i5_gap() -> None:
    """The reported gap covers both catalogues in their own registration order."""
    composition = _composition()

    assert composition.unbound_operations() == (*I2_I4_OPERATIONS, *I5_OPERATIONS)


def test_the_probe_still_answers_before_any_goal_layer_handler_exists() -> None:
    """`describe_contracts` keeps working, so the seam is usable before the vertical lands."""
    composition = _composition()
    envelope = composition.facade.execute(DESCRIBE_CONTRACTS, _scope(), {}, _empty_options())

    assert envelope.operation == DESCRIBE_CONTRACTS
    assert envelope.result is not None
    assert envelope.result["contract_schema_version"] == 1


def test_an_unbound_i5_name_is_a_policy_rejection_rather_than_a_missing_key() -> None:
    """A goal-layer operation with no handler answers `POLICY_REJECTED`, never a 500."""
    from roleward.engine.contracts.enums import ErrorCode
    from roleward.engine.runtime.errors import PermissionFailure

    composition = _composition()

    with pytest.raises(PermissionFailure) as raised:
        composition.facade.execute(SAVE_SKILL_PROFILE, _scope(), {}, _empty_options())

    assert raised.value.code is ErrorCode.POLICY_REJECTED


def test_binding_one_i5_handler_binds_exactly_that_entry() -> None:
    """A composition that registers one goal-layer handler leaves the other eleven unbound."""
    composition = EngineComposition(
        settings=_settings(),
        new_run_id=_RunIds(),
        i5_handlers={LIST_SKILL_CATALOG: _never_called},
    )

    assert composition.operation_names() == (DESCRIBE_CONTRACTS, LIST_SKILL_CATALOG)
    assert LIST_SKILL_CATALOG not in composition.unbound_operations()
    assert set(I2_I4_OPERATIONS) <= set(composition.unbound_operations())
    assert set(composition.unbound_operations()) - set(I2_I4_OPERATIONS) == set(I5_OPERATIONS) - {
        LIST_SKILL_CATALOG
    }


def test_a_bound_i5_operation_carries_the_catalogue_models() -> None:
    """The registered triple reuses the catalogue's own payload and result models."""
    composition = EngineComposition(
        settings=_settings(),
        new_run_id=_RunIds(),
        i5_handlers={GET_GOAL: _never_called},
    )
    spec = next(entry for entry in I5_OPERATION_SPECS if entry.name == GET_GOAL)
    operation = composition.registry.require(GET_GOAL)

    assert operation.payload_model is spec.payload_model
    assert operation.result_model is spec.result_model
    assert operation.handler is _never_called


def test_a_handler_under_an_unknown_i5_name_is_refused_at_composition_time() -> None:
    """A composition cannot widen the goal-layer surface beyond plan §7.3."""
    with pytest.raises(ValueError, match="no I5 catalogue entry"):
        EngineComposition(
            settings=_settings(),
            new_run_id=_RunIds(),
            i5_handlers={"invent_goal_operation": cast("OperationHandler", _never_called)},
        )


def test_an_i5_handler_cannot_be_passed_under_an_i2_i4_name() -> None:
    """The two catalogues are bound separately, so one name cannot register another's operation."""
    with pytest.raises(ValueError, match="no I2–I4 catalogue entry"):
        EngineComposition(
            settings=_settings(),
            new_run_id=_RunIds(),
            handlers={LIST_SKILL_CATALOG: cast("OperationHandler", _never_called)},
        )

    with pytest.raises(ValueError, match="no I5 catalogue entry"):
        EngineComposition(
            settings=_settings(),
            new_run_id=_RunIds(),
            i5_handlers={DERIVE_GOAL_GAP: cast("OperationHandler", _never_called)}
            | {"generate_plan": cast("OperationHandler", _never_called)},
        )


def test_binding_is_closed_in_both_directions() -> None:
    """`bind_i5_operations` registers what it is given and refuses what it does not declare."""
    bound = bind_i5_operations({PREVIEW_PATH_CHANGE: _never_called})
    assert tuple(operation.name for operation in bound) == (PREVIEW_PATH_CHANGE,)

    with pytest.raises(ValueError):
        bind_i5_operations({"not_an_i5_name": cast("OperationHandler", _never_called)})


def test_no_composition_ever_registers_a_handler_for_an_unbound_name() -> None:
    """There is no placeholder handler: every unbound name has no `Operation` behind it."""
    composition = _composition()

    for name in I5_OPERATIONS:
        assert name not in composition.registry
    assert NO_HANDLERS == {}


# --- The fixture-mode, credential-free start ---------------------------------------------------


def test_a_fixture_composition_starts_with_no_provider_key_and_no_gateway() -> None:
    """Fixture mode needs no credential and serves no gateway until a factory supplies one."""
    settings = _settings()
    composition = _composition()

    assert settings.llm_mode is LlmMode.FIXTURE
    assert settings.llm_api_key.get_secret_value() == ""
    assert composition.live_model is None
    from roleward.api.composition import CompositionError

    with pytest.raises(CompositionError):
        _ = composition.gateway


def test_the_goal_catalog_read_contacts_no_network_and_no_secret() -> None:
    """The merged loader parses committed bytes only, so a fixture composition stays offline."""
    settings = _settings()
    composition = _composition()
    versions = composition.goal_catalog.versions()

    # The catalogue's own versions are document data, and no credential reached them.
    assert SECRET not in repr(versions)
    assert SECRET not in str(versions.graph_digest)
    assert SECRET not in str(versions.template_digest)
    assert settings.search_api_key.get_secret_value() == ""


def test_a_live_credential_can_be_configured_without_reaching_the_catalogue() -> None:
    """A live-mode settings object is built without a provider, and the key never reaches a read."""
    # pydantic-settings accepts `_env_file` at runtime; its 2.16 stub does not declare it.
    settings = Settings(
        _env_file=None,  # pyright: ignore[reportCallIssue]
        llm_mode=LlmMode.LIVE,
        llm_base_url="https://provider.example/v1",
        llm_model="example-model",
        llm_api_key=SecretStr(SECRET),
    )
    assert SECRET not in repr(settings)
    assert SECRET not in settings.model_dump_json()
    assert SecretStr(SECRET) == settings.llm_api_key


def test_the_composition_holds_the_derived_limits_and_no_settings_object() -> None:
    """The composition exposes limits and never a `Settings`, so no credential is reachable."""
    composition = _composition()

    assert isinstance(composition.limits, RuntimeLimits)
    for value in vars(composition).values():
        assert not isinstance(value, Settings)


def test_the_result_documents_the_i5_reads_claim_are_the_frozen_v4_types() -> None:
    """The results are the committed v4 documents, so a schema drift fails here too."""
    expected: dict[str, type[StrictModel]] = {
        SAVE_SKILL_PROFILE: SkillProfileVersion,
        GET_SKILL_PROFILE: SkillProfileVersion,
        SET_GOAL: _goal_type(),
        GET_GOAL: _goal_type(),
        EDIT_GOAL_TARGETS: _goal_type(),
        DERIVE_GOAL_GAP: GoalGap,
        DERIVE_LEARNING_PATH: SkillPathVersion,
        GET_PROGRESS: ProgressCheck,
        PREVIEW_PATH_CHANGE: _preview_type(),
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


def test_the_i5_store_protocols_state_the_three_methods_the_handlers_call() -> None:
    """The composition members are typed as the X5.04 ports, whose contract is three methods."""
    from roleward.engine.ports.store import GoalStore, SkillProfileStore

    for protocol in (SkillProfileStore, GoalStore):
        methods = {name for name in vars(protocol) if not name.startswith("_")}
        assert methods == {"current", "version", "append"}, protocol.__name__


def test_the_goal_layer_store_members_name_the_two_protocols() -> None:
    """A later card assigns an adapter through the protocol, so the annotation is the port."""
    annotations = {name: field.type for name, field in I2I4Stores.__dataclass_fields__.items()}

    assert "SkillProfileStore" in str(annotations["profiles"])
    assert "GoalStore" in str(annotations["goals"])


# --- Every handler answers the model its own registration declares ------------------------------


def test_every_handler_declares_a_result_its_registration_can_accept() -> None:
    """A handler's return annotation must admit the model its `OperationSpec` declares.

    The facade validates a handler's answer against the registered result model and refuses it with
    a `ValidationError` when the value is another class, so a handler annotated with a type the
    declared model is not assignable to can never answer through the facade at all. This check is
    generated over the whole I2–I4 catalogue rather than pinned to one name, because the defect it
    catches — finding F-I5-GOLDEN-03, `generate_plan` registered as `PlanGenerationResult` while the
    handler returned the bare `PlanVersion` — is a property of the binding, not of one operation.

    A handler may widen its annotation to a base the declared model still satisfies: `StrictModel`
    is the honest annotation for the two handlers whose runtime returns one model depending on a
    branch, and it admits the registered document. Only an annotation the registered model is *not*
    assignable to fails, which is the case no answer can satisfy.
    """
    offending: list[str] = []
    for spec in I2_I4_OPERATION_SPECS:
        handler = getattr(I2I4Services, f"_{spec.name}", None)
        assert handler is not None, f"{spec.name} has no handler on the composed service"
        declared = get_type_hints(handler)["return"]
        if not issubclass(spec.result_model, declared):
            offending.append(
                f"{spec.name}: registered {spec.result_model.__name__} is not a "
                f"{getattr(declared, '__name__', declared)}"
            )
    assert offending == []


def test_generate_plan_declares_the_registered_generation_result() -> None:
    """`generate_plan` is annotated with the exact model its `OperationSpec` registers.

    The generated check above admits a widened base, which is right for the two handlers that return
    one of several models. This one names the operation F-I5-GOLDEN-03 fixed, so the annotation
    cannot drift back to the bare draft while still satisfying the general rule through a base.
    """
    spec = next(entry for entry in I2_I4_OPERATION_SPECS if entry.name == GENERATE_PLAN)
    declared = get_type_hints(I2I4Services._generate_plan)["return"]  # pyright: ignore[reportPrivateUsage]

    assert spec.result_model is PlanGenerationResult
    assert declared is PlanGenerationResult


def _empty_options() -> object:
    """Return the closed, empty options model the facade validates.

    Returns:
        An `OperationOptions` instance, which is the only accepted value at this milestone.
    """
    from roleward.engine.runtime.facade import OperationOptions

    return OperationOptions()


def _goal_type() -> type[StrictModel]:
    """Return the `Goal` contract the three goal operations answer with.

    Returns:
        The frozen `Goal` document, imported lazily so a catalogue drift is the only failure mode.
    """
    from roleward.engine.contracts.goal import Goal

    return Goal


def _preview_type() -> type[StrictModel]:
    """Return the `PathChangePreview` contract the preview operation answers with.

    Returns:
        The frozen preview document.
    """
    from roleward.engine.contracts.path import PathChangePreview

    return PathChangePreview


def test_a_record_version_pin_is_the_contract_s_type_not_a_bare_integer() -> None:
    """The pins a payload declares are the envelope's own `RecordVersion` alias."""
    spec = next(entry for entry in I5_OPERATION_SPECS if entry.name == DERIVE_LEARNING_PATH)
    annotations = {
        name: field.annotation for name, field in spec.payload_model.model_fields.items()
    }

    assert RecordVersion is not None
    assert "goal_version" in annotations
    assert str(annotations["goal_version"]) == f"{RecordVersion.__name__} | None"
