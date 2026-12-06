"""SEARCH.04: the AI research-query planner proposes public queries and the runtime approves them.

D-25 and plan §7.6 give the model semantic help without a browser, a credential or a scope. This
module pins the seven clauses of the card and nothing weaker:

* **Public-safe inputs only.** `ResearchQueryPlannerInput` carries exactly the objective, rubric
  criteria, unresolved facet labels, target technology and version, eligible domains and remaining
  budget. An unknown constructor field is a `TypeError`, and a URL, email address, private field
  marker or line break in any public field is refused before a model call. The context rendered for
  the frozen `backend-01` scenario contains none of its candidate or advert text.
* **Proposal shape.** The committed `research-query/v1` response satisfies the production
  `ResearchQueryProposal`; a missing required field is refused with the field named in the
  validation location, and an unknown field is an `extra_forbidden` refusal.
* **Runtime rejection.** A URL, an email address or a private field marker in query text, a
  rationale, a source type or a domain hint is refused after the schema accepts the proposal, so the
  model never hands the runtime an address to fetch. The refusal records the field path and safe
  reason, never the offending text.
* **Caps and dedupe.** At most nine queries survive even when the remaining budget is wider; a
  narrower budget narrows further; an over-cap batch is truncated and the count recorded; a
  duplicate is dropped by casefolded, whitespace-normalised text and the drop is recorded.
* **One repair, one follow-up.** A refused proposal is re-asked once with the gateway's own repair
  disabled; a second refusal is a limited plan that names the field and reason. A follow-up may run
  once, from the recomputed coverage report's label/status pairs and public result titles only, and
  cannot approve more than the plan's cap still leaves.
* **The record.** The approved plan, the raw proposal digest, the prompt version, the repair state
  and the follow-up round are returned so "what the system looked for" is inspectable.
* **No fetching.** `plan_research_queries` takes a model gateway and no search provider or
  fetcher; the committed scripted asset is its only model on the happy path, and the repair cases
  use a local recording double so a response can be deliberately malformed without a provider.

Every fixture is synthetic and every call is offline. The autouse network guard from
`tests/conftest.py` stays in force; no search adapter, credential, socket or clock is involved.
"""

from __future__ import annotations

import inspect
import json
from collections.abc import Sequence
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Final, Protocol, cast

import pytest
from pydantic import ValidationError

from roleward.adapters.llm.scripted import ScriptedGateway
from roleward.dev.fixtures import load_scenario
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.enums import CoverageState, ErrorCode
from roleward.engine.contracts.notebook import (
    CoverageFacet,
    CoverageReport,
    ResearchBudget,
    unknown_usage,
)
from roleward.engine.contracts.research import (
    MAX_RESEARCH_QUERIES_PER_RUN,
    RESEARCH_QUERY_OUTPUT_SCHEMA_NAME,
    RESEARCH_QUERY_OUTPUT_SCHEMA_VERSION,
    RESEARCH_QUERY_POLICY_VERSION,
    ProposedResearchQuery,
    ResearchQueryDropReason,
    ResearchQueryPlanStatus,
    ResearchQueryProposal,
    ResearchQueryRepairState,
    proposal_digest,
)
from roleward.engine.contracts.schema_manifest import SCHEMA_I2_I4_SET, render_schema_set
from roleward.engine.ports.model_gateway import (
    Capabilities,
    GenerationLimits,
    ModelResult,
    TutorStream,
)
from roleward.engine.runtime import notebook as planner
from roleward.engine.runtime.errors import ProviderFailure

#: Backend root, resolved from this file so no working directory is assumed.
BACKEND_ROOT: Final[Path] = Path(__file__).resolve().parents[2]

#: The committed scripted asset X.06 froze for this task.
ASSET_PATH: Final[Path] = (
    BACKEND_ROOT
    / "roleward"
    / "prompts"
    / "tasks"
    / "research-query"
    / "v1"
    / "response-backend-01.json"
)

#: Frozen scenario the asset was authored against.
SCENARIO: Final[str] = "backend-01"

#: Prompt version the asset's manifest entry binds.
PROMPT_VERSION: Final[str] = "v1"

#: Objective and facets of the frozen backend-01 pack, in the order the asset states them.
OBJECTIVE: Final[str] = "objective:api-idempotency"
ASSET_FACETS: Final[tuple[str, ...]] = (
    "client-supplied request key",
    "stored outcome replayed for a duplicate request",
    "request-key retention window",
    "atomic coordination between instances",
)
MISSING_FACET: Final[str] = "atomic coordination between instances"

#: Deterministic passage identifiers used only to prove the follow-up context omits them.
COVERED_SPAN: Final[str] = "span:0190f3a0-0000-7000-8000-0000000000e1"


@dataclass(frozen=True, slots=True)
class _RecordedCall:
    """One generation call a test double recorded.

    Attributes:
        task: Task slug the caller asked for.
        context: Rendered prompt context, held so a test can inspect exactly what the model saw.
        output_schema: Output model class the caller required.
        limits: Generation budget of this call, so a test can prove the one-repair rule.
    """

    task: str
    context: str
    output_schema: type[StrictModel]
    limits: GenerationLimits


class _StubGateway:
    """A deterministic model seam that replays prepared replies and records every call.

    The committed scripted asset only records an approvable response, so a deliberately malformed
    proposal cannot be exercised through it. This double is not a provider: it answers from a local
    list with no network, no clock and no model, and it lets a test prove the repair and refusal
    paths without editing the frozen v1 asset or the prompt manifest.
    """

    def __init__(
        self,
        replies: Sequence[ResearchQueryProposal | ProviderFailure],
        *,
        repairs: Sequence[int] | None = None,
    ) -> None:
        """Store the prepared replies and their declared repair counts.

        Args:
            replies: Proposals or typed failures, consumed one per call in order.
            repairs: Repair count each reply reports, or all zeros. A reply the gateway reports as
                already repaired proves the runtime does not spend a second repair.
        """
        self._replies = list(replies)
        self._repairs = list(repairs if repairs is not None else [0] * len(replies))
        self.calls: list[_RecordedCall] = []

    def generate[ProposalT: StrictModel](
        self,
        task: str,
        context: str,
        output_schema: type[ProposalT],
        limits: GenerationLimits,
    ) -> ModelResult[ProposalT]:
        """Replay the next prepared reply or raise its typed failure.

        Args:
            task: Task slug the planner asked for.
            context: Prompt-ready context, recorded so a test can inspect it.
            output_schema: Strict output model the planner required.
            limits: Generation budget of this call, recorded.

        Returns:
            The next prepared proposal with its provenance.

        Raises:
            ProviderFailure: The next prepared reply is a typed failure.
            AssertionError: If the planner asked for a schema other than `ResearchQueryProposal`.
        """
        self.calls.append(
            _RecordedCall(
                task=task,
                context=context,
                output_schema=output_schema,
                limits=limits,
            )
        )
        reply = self._replies.pop(0)
        if isinstance(reply, ProviderFailure):
            raise reply
        if output_schema is not ResearchQueryProposal:
            raise AssertionError("the stub only records ResearchQueryProposal replies")
        return ModelResult(
            output=cast(ProposalT, reply),
            prompt_version=PROMPT_VERSION,
            model_version="scripted-test",
            usage=unknown_usage(),
            repairs=self._repairs.pop(0),
        )

    def stream(self, task: str, context: str, limits: GenerationLimits) -> TutorStream:
        """Refuse a stream: the query planner is one bounded generation and never streams.

        Args:
            task: Task slug the caller asked for.
            context: Prompt-ready context the caller would have sent.
            limits: Generation budget the caller would have used.

        Raises:
            NotImplementedError: For every call, because no research-query stream exists.
        """
        raise NotImplementedError("the research-query planner never streams")

    def capabilities(self) -> Capabilities:
        """Report the double's static, unmeasured capability record.

        Returns:
            A declared scripted capability record with `probed=False`.
        """
        return Capabilities(
            provider="scripted-test",
            model="scripted-test",
            supports_streaming=False,
            supports_native_json_schema=False,
            supports_json_mode=False,
            supports_tool_calls=False,
            reports_token_usage=False,
            context_window_tokens=None,
            max_output_tokens=None,
            probed=False,
        )


def _asset_payload() -> dict[str, object]:
    """Load the committed `research-query/v1` response as a mutable JSON payload.

    Returns:
        The parsed response object; tests copy or mutate it before validating a case.
    """
    return cast(dict[str, object], json.loads(ASSET_PATH.read_text(encoding="utf-8")))


def _asset_proposal() -> ResearchQueryProposal:
    """Validate the committed response against the production proposal contract.

    Returns:
        The frozen asset as a `ResearchQueryProposal`.
    """
    return ResearchQueryProposal.model_validate(_asset_payload())


def _public_fields() -> dict[str, object]:
    """Return the public planning fields as a kwargs mapping for the input constructor.

    Returns:
        One value per `RESEARCH_QUERY_PLANNER_FIELDS` entry, all public and synthetic.
    """
    return {
        "objective_id": OBJECTIVE,
        "objective_version": 1,
        "objective_action": "Design a backend endpoint that applies a duplicate request once.",
        "rubric_criteria": (
            "Explains the client-supplied request key.",
            "States the request-key retention window.",
        ),
        "facet_labels": ASSET_FACETS,
        "target_technology": "PostgreSQL",
        "target_version": "15",
        "eligible_domains": ("backend",),
        "budget": ResearchBudget(),
        "policy_version": RESEARCH_QUERY_POLICY_VERSION,
    }


class _InputFactory(Protocol):
    """The planning input's constructor, typed loosely so a test can pass an unknown field.

    The type-error test needs a call that the type checker does not pre-reject: the whole point is
    that the dataclass constructor itself refuses `cv_text`. The protocol states only that the
    factory accepts field-shaped keyword arguments.
    """

    def __call__(self, **fields: object) -> planner.ResearchQueryPlannerInput:
        """Build one planning input from keyword fields.

        Args:
            fields: Public field values, or an unknown field for the type-error case.

        Returns:
            The constructed input.
        """
        ...


def _construct(**overrides: object) -> planner.ResearchQueryPlannerInput:
    """Build one planning input, letting a test override or add a field.

    Args:
        overrides: Public field values, or an unknown field for the type-error case.

    Returns:
        The constructed input after its own public-shape validation.
    """
    values = _public_fields()
    values.update(overrides)
    factory = cast(_InputFactory, planner.ResearchQueryPlannerInput)
    return factory(**values)


def _query(
    *,
    priority: int,
    facet: str = MISSING_FACET,
    query_text: str = "database unique constraint idempotency key",
    rationale: str = "The facet is missing, so the query asks for a stated coordination rule.",
    domain: str | None = "backend",
    source_type: str = "vendor documentation",
) -> ProposedResearchQuery:
    """Build one proposed public query with reviewable defaults.

    Args:
        priority: Search order of the query.
        facet: Facet label the query addresses.
        query_text: Public search words.
        rationale: Why the query addresses the facet.
        domain: Optional public domain hint.
        source_type: Documented kind of source the facet needs.

    Returns:
        The validated proposed query.
    """
    return ProposedResearchQuery(
        facet=facet,
        query_text=query_text,
        rationale=rationale,
        domain=domain,
        source_type=source_type,
        priority=priority,
    )


def _proposal(
    *queries: ProposedResearchQuery,
    facets: Sequence[str] = ASSET_FACETS,
    objective_id: str = OBJECTIVE,
) -> ResearchQueryProposal:
    """Build one proposal from prepared queries and a declared facet set.

    Args:
        queries: Proposed queries, in the order the response states them.
        facets: Facets the proposal declares, defaulting to the frozen pack's four.
        objective_id: Objective the proposal names.

    Returns:
        The validated proposal.
    """
    return ResearchQueryProposal(
        objective_id=objective_id,
        facets=tuple(facets),
        queries=queries,
        rationale="The plan spends the budget on the unresolved facets in priority order.",
    )


def _asset_with_query(field_name: str, value: object) -> ResearchQueryProposal:
    """Return the committed proposal with one first-query field replaced.

    Args:
        field_name: Query field to replace, for example `query_text`.
        value: Replacement value. It may violate the runtime's public-safety rule while still
            satisfying the schema, which is exactly the repair case under test.

    Returns:
        The validated proposal with the replacement.
    """
    payload = _asset_payload()
    queries = cast(list[dict[str, object]], payload["queries"])
    queries[0][field_name] = value
    return ResearchQueryProposal.model_validate(payload)


def _coverage(*, missing: str | None = MISSING_FACET) -> CoverageReport:
    """Build a recomputed coverage report with one optional unresolved facet.

    The report carries a passage identifier, an unresolved question and a version conflict that is
    deliberately private-looking, so a follow-up test can prove none of them reaches the prompt.

    Args:
        missing: Facet left `missing`, or `None` to make every facet covered.

    Returns:
        The validated coverage report.
    """
    if missing is None:
        facets = tuple(
            CoverageFacet(
                facet=label,
                status=CoverageState.COVERED,
                passage_ids=(COVERED_SPAN,),
            )
            for label in ASSET_FACETS
        )
    else:
        facets = (
            CoverageFacet(
                facet=ASSET_FACETS[0],
                status=CoverageState.COVERED,
                passage_ids=(COVERED_SPAN,),
            ),
            CoverageFacet(
                facet=ASSET_FACETS[1],
                status=CoverageState.PARTIAL,
                passage_ids=(COVERED_SPAN,),
            ),
            CoverageFacet(facet=ASSET_FACETS[2], status=CoverageState.CONFLICTING),
            CoverageFacet(facet=missing, status=CoverageState.MISSING),
        )
    return CoverageReport(
        facets=facets,
        unresolved_questions=("a private question that must not reach the prompt",),
        version_conflicts=("a private conflict that must not reach the prompt",),
    )


def _numbered_queries(count: int) -> tuple[ProposedResearchQuery, ...]:
    """Build `count` distinct public queries with priorities 1..count.

    Args:
        count: Number of queries to build.

    Returns:
        The queries, each filed under an asset facet and carrying unique search words.
    """
    return tuple(
        _query(
            priority=index,
            facet=ASSET_FACETS[(index - 1) % len(ASSET_FACETS)],
            query_text=f"public query number {index} for a missing facet",
        )
        for index in range(1, count + 1)
    )


def test_the_planner_input_carries_only_the_public_field_set() -> None:
    """The input's field set is the privacy boundary, and an unknown field is a type error."""
    expected = {
        "objective_id",
        "objective_version",
        "objective_action",
        "rubric_criteria",
        "facet_labels",
        "target_technology",
        "target_version",
        "eligible_domains",
        "budget",
        "policy_version",
    }
    assert planner.RESEARCH_QUERY_PLANNER_FIELDS == expected
    assert {entry.name for entry in fields(planner.ResearchQueryPlannerInput)} == expected
    for forbidden in (
        "candidate",
        "cv",
        "resume",
        "employer",
        "note",
        "answer",
        "scope",
        "owner",
        "journey",
    ):
        assert all(forbidden not in name for name in expected)

    builder = cast(_InputFactory, planner.ResearchQueryPlannerInput)
    with pytest.raises(TypeError, match="cv_text"):
        builder(**_public_fields(), cv_text="Synthetic candidate text that must not cross")


def test_the_planning_context_carries_no_scenario_private_text() -> None:
    """The context names every public input and none of the frozen candidate or advert text."""
    request = _construct()
    context = planner.research_query_planning_context(request)

    for public in (
        request.objective_id,
        request.objective_action,
        *request.rubric_criteria,
        *request.facet_labels,
        "PostgreSQL",
        "15",
        "backend",
        "queries: 3",
    ):
        assert public in context
    scenario = load_scenario(SCENARIO)
    assert scenario.candidate_text is not None
    assert scenario.job_text is not None
    assert "Synthetic fixture - invented candidate" not in context
    assert "Synthetic fixture - invented employer" not in context


@pytest.mark.parametrize(
    ("field_name", "value"),
    (
        ("objective_action", "Read https://example.com/cv before planning."),
        ("target_technology", "Ada <ada@example.org>"),
        ("target_version", "candidate_name: Ada Lovelace"),
        ("facet_labels", (MISSING_FACET, "private_note: do not publish")),
        ("eligible_domains", ("backend", "owner=abaza")),
    ),
)
def test_the_planner_input_refuses_a_url_email_or_private_marker(
    field_name: str, value: object
) -> None:
    """A public input field shaped like private content is refused before any model call."""
    with pytest.raises(ValueError, match=field_name):
        _construct(**{field_name: value})


def test_the_planner_input_refuses_a_multi_line_label() -> None:
    """A pasted paragraph cannot become a one-line facet label."""
    with pytest.raises(ValueError, match="facet_labels"):
        _construct(facet_labels=("atomic coordination\nbetween instances",))


def test_the_planner_input_normalises_its_objective_identifier() -> None:
    """A canonical objective identifier is normalised and a non-canonical one refused."""
    assert _construct(objective_id="Objective:API-Idempotency").objective_id == OBJECTIVE
    with pytest.raises(ValueError, match="objective_id"):
        _construct(objective_id="not-an-objective")


def test_the_planner_input_refuses_another_policy_version() -> None:
    """A caller states the policy it was written against, so a later one is refused."""
    with pytest.raises(ValueError, match="policy version"):
        _construct(policy_version="research-policy:v2")


def test_the_committed_asset_approves_every_public_query_field() -> None:
    """The frozen asset is valid; the round passes every facet the coverage report raised.

    The asset proposes one confirming query for a covered facet and two for unresolved ones, so it
    is approvable when the round names the report's whole facet set. A round that names only the
    missing facet refuses that confirming query, which the next test pins.
    """
    plan = planner.plan_research_queries(_construct(), gateway=ScriptedGateway())

    assert plan.approved
    assert plan.status is ResearchQueryPlanStatus.APPROVED
    assert plan.repair_state is ResearchQueryRepairState.NOT_NEEDED
    assert plan.prompt_version == PROMPT_VERSION
    assert plan.policy_version == RESEARCH_QUERY_POLICY_VERSION
    assert plan.follow_up_round == 0
    assert plan.query_cap == 3
    assert plan.refused_field is None
    assert plan.truncated_count == 0
    assert plan.dropped == ()
    assert [query.priority for query in plan.queries] == [1, 2, 3]
    for query in plan.queries:
        assert query.facet in ASSET_FACETS
        assert query.query_text.strip()
        assert query.rationale.strip()
        assert query.domain == "backend"
        assert query.source_type.strip()
        assert "://" not in query.query_text
        assert "@" not in query.query_text
    assert plan.usage.unknown is True


def test_the_proposal_is_a_registered_committed_schema() -> None:
    """The owner-approved schema extension publishes the one proposal contract in schema/v3."""
    assert ResearchQueryProposal in SCHEMA_I2_I4_SET.exports
    assert "ResearchQueryProposal.json" in render_schema_set(SCHEMA_I2_I4_SET)
    assert RESEARCH_QUERY_OUTPUT_SCHEMA_NAME == ResearchQueryProposal.__name__


def test_the_approved_plan_records_the_raw_proposal_digest_and_prompt_version() -> None:
    """The record names the exact proposal the runtime judged, not just the queries it approved."""
    plan = planner.plan_research_queries(_construct(), gateway=ScriptedGateway())

    assert plan.proposal_hash == proposal_digest(_asset_proposal())
    assert plan.prompt_version == PROMPT_VERSION
    assert plan.policy_version == RESEARCH_QUERY_POLICY_VERSION
    assert RESEARCH_QUERY_OUTPUT_SCHEMA_NAME == ResearchQueryProposal.__name__
    assert (
        RESEARCH_QUERY_OUTPUT_SCHEMA_VERSION
        == ResearchQueryProposal.model_fields["schema_version"].default
    )


@pytest.mark.parametrize("field_name", ("objective_id", "facets", "queries", "rationale"))
def test_a_missing_required_top_level_field_is_refused_with_the_field_named(
    field_name: str,
) -> None:
    """A proposal missing a required document field fails validation at that field."""
    payload = _asset_payload()
    del payload[field_name]
    with pytest.raises(ValidationError) as caught:
        ResearchQueryProposal.model_validate(payload)
    assert any(error["loc"] == (field_name,) for error in caught.value.errors())


@pytest.mark.parametrize(
    "field_name",
    ("facet", "query_text", "rationale", "source_type", "priority"),
)
def test_a_missing_required_query_field_is_refused_with_the_field_named(
    field_name: str,
) -> None:
    """A proposal missing a required query field fails validation at that query field."""
    payload = _asset_payload()
    queries = cast(list[dict[str, object]], payload["queries"])
    del queries[0][field_name]
    with pytest.raises(ValidationError) as caught:
        ResearchQueryProposal.model_validate(payload)
    assert any(error["loc"] == ("queries", 0, field_name) for error in caught.value.errors())


def test_an_unknown_proposal_field_is_refused() -> None:
    """The proposal is closed, so a private field name cannot be added silently."""
    payload = _asset_payload()
    payload["candidate_name"] = "Ada Lovelace"
    with pytest.raises(ValidationError) as caught:
        ResearchQueryProposal.model_validate(payload)
    assert any(
        error["type"] == "extra_forbidden" and error["loc"] == ("candidate_name",)
        for error in caught.value.errors()
    )


def test_a_query_facet_outside_the_proposal_is_refused() -> None:
    """A query may only address a facet its own proposal declares."""
    payload = _asset_payload()
    queries = cast(list[dict[str, object]], payload["queries"])
    queries[0]["facet"] = "an undeclared facet"
    with pytest.raises(ValidationError) as caught:
        ResearchQueryProposal.model_validate(payload)
    assert any("queries[0].facet" in error["msg"] for error in caught.value.errors())


def test_a_duplicate_priority_is_refused() -> None:
    """Two queries at one priority make the runtime's spend order arbitrary."""
    payload = _asset_payload()
    queries = cast(list[dict[str, object]], payload["queries"])
    queries[1]["priority"] = queries[0]["priority"]
    with pytest.raises(ValidationError) as caught:
        ResearchQueryProposal.model_validate(payload)
    assert any("unique priority" in error["msg"] for error in caught.value.errors())


@pytest.mark.parametrize(
    ("field_name", "value", "expected_field"),
    (
        (
            "query_text",
            "open https://example.com/private-page",
            "queries[0].query_text",
        ),
        (
            "query_text",
            "email ada@example.org for the answer",
            "queries[0].query_text",
        ),
        (
            "query_text",
            "candidate_name: Ada Lovelace",
            "queries[0].query_text",
        ),
        (
            "rationale",
            "See www.example.com for the retention rule.",
            "queries[0].rationale",
        ),
        (
            "source_type",
            "token: secret-value",
            "queries[0].source_type",
        ),
    ),
)
def test_a_url_email_or_private_marker_refuses_the_whole_proposal(
    field_name: str, value: str, expected_field: str
) -> None:
    """The runtime never approves a query that carries an address or private field marker."""
    bad = _asset_with_query(field_name, value)
    gateway = _StubGateway([bad, bad])
    plan = planner.plan_research_queries(_construct(), gateway=gateway)

    assert plan.status is ResearchQueryPlanStatus.LIMITED
    assert plan.refused_field == expected_field
    assert plan.repair_state is ResearchQueryRepairState.EXHAUSTED
    assert plan.queries == ()
    assert plan.dropped == ()
    assert len(gateway.calls) == 2
    assert gateway.calls[0].limits.max_repairs == 1
    assert gateway.calls[1].limits.max_repairs == 0
    assert value not in plan.reason
    assert value not in repr(plan)


def test_a_domain_the_run_did_not_declare_is_refused() -> None:
    """A model cannot widen the public scope with a domain the caller did not permit."""
    bad = _asset_with_query("domain", "private-domain")
    gateway = _StubGateway([bad, bad])
    plan = planner.plan_research_queries(_construct(), gateway=gateway)

    assert plan.status is ResearchQueryPlanStatus.LIMITED
    assert plan.refused_field == "queries[0].domain"
    assert "private-domain" not in plan.reason


def test_a_facet_the_coverage_report_did_not_raise_is_refused() -> None:
    """A query for a facet nobody reported missing is refused, not searched."""
    payload = _asset_payload()
    facets = cast(list[str], payload["facets"])
    facets.append("an invented facet")
    queries = cast(list[dict[str, object]], payload["queries"])
    queries[0]["facet"] = "an invented facet"
    bad = ResearchQueryProposal.model_validate(payload)
    gateway = _StubGateway([bad, bad])
    plan = planner.plan_research_queries(_construct(), gateway=gateway)

    assert plan.status is ResearchQueryPlanStatus.LIMITED
    assert plan.refused_field == "facets[4]"
    assert "an invented facet" not in plan.reason


def test_a_missing_only_round_refuses_the_assets_covered_facet() -> None:
    """A missing-only round refuses the asset's declaration of a covered facet."""
    plan = planner.plan_research_queries(
        _construct(facet_labels=(MISSING_FACET,)),
        gateway=_StubGateway([_asset_proposal(), _asset_proposal()]),
    )

    assert plan.status is ResearchQueryPlanStatus.LIMITED
    assert plan.refused_field == "facets[0]"
    assert "did not raise" in plan.reason
    assert "client-supplied request key" not in plan.reason


def test_a_proposal_for_another_objective_is_refused() -> None:
    """A plan belongs to the objective whose facets it addresses."""
    payload = _asset_payload()
    payload["objective_id"] = "objective:another-objective"
    bad = ResearchQueryProposal.model_validate(payload)
    gateway = _StubGateway([bad, bad])
    plan = planner.plan_research_queries(_construct(), gateway=gateway)

    assert plan.status is ResearchQueryPlanStatus.LIMITED
    assert plan.refused_field == "objective_id"
    assert "another-objective" not in plan.reason


def test_a_refused_proposal_is_repaired_once_and_then_approved() -> None:
    """One refused proposal is re-asked once, with the gateway's own repair disabled."""
    bad = _asset_with_query("query_text", "https://example.com/private-page")
    good = _asset_proposal()
    gateway = _StubGateway([bad, good])
    plan = planner.plan_research_queries(_construct(), gateway=gateway)

    assert plan.approved
    assert plan.repair_state is ResearchQueryRepairState.REPAIRED
    assert len(plan.queries) == 3
    assert plan.proposal_hash == proposal_digest(good)
    assert [call.limits.max_repairs for call in gateway.calls] == [1, 0]


def test_a_proposal_the_gateway_already_repaired_gets_no_second_repair() -> None:
    """When the gateway spent the one repair, a refused result ends the round at once."""
    bad = _asset_with_query("query_text", "candidate_name: Ada Lovelace")
    gateway = _StubGateway([bad], repairs=[1])
    plan = planner.plan_research_queries(_construct(), gateway=gateway)

    assert plan.status is ResearchQueryPlanStatus.LIMITED
    assert plan.repair_state is ResearchQueryRepairState.EXHAUSTED
    assert plan.refused_field == "queries[0].query_text"
    assert len(gateway.calls) == 1


def test_an_unavailable_model_is_a_limited_plan_without_model_text() -> None:
    """A gateway failure becomes a limited record; no exception text or prompt enters the plan."""
    error = ProviderFailure(
        ErrorCode.INVALID_MODEL_OUTPUT,
        "the model returned no usable proposal after its attempts",
    )
    gateway = _StubGateway([error])
    plan = planner.plan_research_queries(_construct(), gateway=gateway)

    assert plan.status is ResearchQueryPlanStatus.LIMITED
    assert plan.repair_state is ResearchQueryRepairState.EXHAUSTED
    assert plan.prompt_version is None
    assert plan.proposal_hash is None
    assert plan.refused_field is None
    assert plan.queries == ()
    assert "no usable proposal" in plan.reason
    assert len(gateway.calls) == 1


@pytest.mark.parametrize(
    ("budget_queries", "expected"),
    ((MAX_RESEARCH_QUERIES_PER_RUN, MAX_RESEARCH_QUERIES_PER_RUN), (99, 9), (2, 2)),
)
def test_the_batch_is_capped_and_the_truncation_is_counted(
    budget_queries: int, expected: int
) -> None:
    """At most nine queries survive, a narrower budget narrows further, and the cut is counted."""
    proposal = _proposal(*_numbered_queries(12))
    plan = planner.plan_research_queries(
        _construct(budget=ResearchBudget(max_queries=budget_queries)),
        gateway=_StubGateway([proposal]),
    )

    assert plan.query_cap == min(MAX_RESEARCH_QUERIES_PER_RUN, budget_queries)
    assert len(plan.queries) == expected
    assert plan.truncated_count == 12 - expected
    assert [query.priority for query in plan.queries] == list(range(1, expected + 1))
    assert plan.dropped == ()


def test_a_duplicate_query_is_dropped_and_recorded() -> None:
    """A case- and whitespace-insensitive duplicate is dropped before it can spend a query slot."""
    proposal = _proposal(
        _query(
            priority=1,
            facet=ASSET_FACETS[3],
            query_text="Database UNIQUE constraint idempotency key",
        ),
        _query(
            priority=2,
            facet=ASSET_FACETS[0],
            query_text="  database   unique CONSTRAINT idempotency key  ",
        ),
        _query(
            priority=3,
            facet=ASSET_FACETS[2],
            query_text="idempotency key retention window",
        ),
    )
    plan = planner.plan_research_queries(_construct(), gateway=_StubGateway([proposal]))

    assert [query.priority for query in plan.queries] == [1, 3]
    assert plan.queries[0].query_text == "Database UNIQUE constraint idempotency key"
    assert len(plan.dropped) == 1
    assert plan.dropped[0].reason is ResearchQueryDropReason.DUPLICATE
    assert plan.dropped[0].query.priority == 2
    assert "1 duplicate query" in plan.reason


def test_an_approved_query_carries_the_coverage_reports_facet_spelling() -> None:
    """The runtime maps the model's facet back to the coverage report's own label."""
    proposal = _proposal(
        _query(
            priority=1,
            facet="ATOMIC coordination BETWEEN instances",
            query_text="atomic coordination idempotency key database",
        ),
        facets=("ATOMIC coordination BETWEEN instances",),
    )
    plan = planner.plan_research_queries(_construct(), gateway=_StubGateway([proposal]))

    assert plan.approved
    assert plan.queries[0].facet == MISSING_FACET


def test_the_follow_up_round_uses_only_recomputed_coverage_and_public_titles() -> None:
    """The follow-up sees statuses and public titles, never a passage, question or conflict."""
    initial = planner.plan_research_queries(
        _construct(budget=ResearchBudget(max_queries=9)), gateway=ScriptedGateway()
    )
    assert initial.approved
    coverage = _coverage()
    follow_up = _proposal(
        _query(
            priority=1,
            facet=MISSING_FACET,
            query_text="atomic coordination idempotency key database",
        ),
        facets=(MISSING_FACET,),
    )
    gateway = _StubGateway([follow_up])
    titles = (
        "Resolve duplicate requests with a unique key",
        "Idempotency key retention",
    )
    plan = planner.plan_follow_up_queries(
        initial,
        _construct(budget=ResearchBudget(max_queries=9)),
        coverage=coverage,
        result_titles=titles,
        gateway=gateway,
    )

    assert plan.approved
    assert plan.follow_up_round == 1
    assert plan.query_cap == initial.query_cap == MAX_RESEARCH_QUERIES_PER_RUN
    assert len(plan.queries) == 1
    assert plan.repair_state is ResearchQueryRepairState.NOT_NEEDED
    assert plan.budget.max_queries == 6
    context = gateway.calls[0].context
    assert "recomputed_coverage:" in context
    assert f"- {MISSING_FACET}: missing" in context
    assert "- client-supplied request key: covered" in context
    assert "public_result_titles:" in context
    for title in titles:
        assert title in context
    assert "queries: 6" in context
    assert COVERED_SPAN not in context
    assert "a private question" not in context
    assert "a private conflict" not in context
    assert "Synthetic fixture - invented candidate" not in context

    second = _StubGateway([follow_up])
    with pytest.raises(ValueError, match="at most one follow-up round"):
        planner.plan_follow_up_queries(
            plan,
            _construct(budget=ResearchBudget(max_queries=9)),
            coverage=coverage,
            result_titles=titles,
            gateway=second,
        )
    assert second.calls == []


def test_a_complete_recomputed_coverage_needs_no_follow_up_model_call() -> None:
    """A complete recomputed report honestly approves no additional query."""
    initial = planner.plan_research_queries(
        _construct(budget=ResearchBudget(max_queries=9)), gateway=ScriptedGateway()
    )
    gateway = _StubGateway([])
    plan = planner.plan_follow_up_queries(
        initial,
        _construct(budget=ResearchBudget(max_queries=9)),
        coverage=_coverage(missing=None),
        result_titles=(),
        gateway=gateway,
    )

    assert plan.approved
    assert plan.follow_up_round == 1
    assert plan.queries == ()
    assert plan.proposal_hash is None
    assert gateway.calls == []
    assert "covers every facet" in plan.reason


def test_a_spent_query_budget_ends_the_follow_up_without_a_model_call() -> None:
    """When the plan already spent its cap, the follow-up is limited and calls no model."""
    initial = planner.plan_research_queries(_construct(), gateway=ScriptedGateway())
    assert len(initial.queries) == initial.query_cap == 3
    gateway = _StubGateway([])
    plan = planner.plan_follow_up_queries(
        initial,
        _construct(),
        coverage=_coverage(),
        result_titles=("a public title",),
        gateway=gateway,
    )

    assert plan.status is ResearchQueryPlanStatus.LIMITED
    assert plan.repair_state is ResearchQueryRepairState.NOT_NEEDED
    assert plan.follow_up_round == 1
    assert plan.queries == ()
    assert gateway.calls == []
    assert "already spent" in plan.reason


def test_a_narrower_follow_up_budget_narrows_the_remaining_cap() -> None:
    """A caller's narrower remaining budget narrows the follow-up instead of being widened."""
    initial = planner.plan_research_queries(
        _construct(budget=ResearchBudget(max_queries=9)),
        gateway=ScriptedGateway(),
    )
    proposal = _proposal(
        *(
            _query(
                priority=index,
                facet=MISSING_FACET,
                query_text=f"narrowed follow up query number {index}",
            )
            for index in range(1, 6)
        ),
        facets=(MISSING_FACET,),
    )
    plan = planner.plan_follow_up_queries(
        initial,
        _construct(budget=ResearchBudget(max_queries=2)),
        coverage=_coverage(),
        result_titles=("a public title",),
        gateway=_StubGateway([proposal]),
    )

    assert plan.approved
    assert plan.budget.max_queries == 2
    assert len(plan.queries) == 2
    assert plan.truncated_count == 3
    assert plan.query_cap == initial.query_cap == MAX_RESEARCH_QUERIES_PER_RUN


def test_the_follow_up_cannot_approve_more_than_the_plan_has_left() -> None:
    """The initial and follow-up queries together never exceed the plan's nine-query cap."""
    initial = planner.plan_research_queries(
        _construct(budget=ResearchBudget(max_queries=9)),
        gateway=_StubGateway([_proposal(*_numbered_queries(8))]),
    )
    assert len(initial.queries) == 8
    assert initial.query_cap == MAX_RESEARCH_QUERIES_PER_RUN
    proposal = _proposal(
        *(
            _query(
                priority=index,
                facet=MISSING_FACET,
                query_text=f"follow up query number {index} for coordination",
            )
            for index in range(1, 6)
        ),
        facets=(MISSING_FACET,),
    )
    plan = planner.plan_follow_up_queries(
        initial,
        _construct(budget=ResearchBudget(max_queries=9)),
        coverage=_coverage(),
        result_titles=("a public title",),
        gateway=_StubGateway([proposal]),
    )

    assert len(plan.queries) == 1
    assert plan.truncated_count == 4
    assert plan.query_cap == MAX_RESEARCH_QUERIES_PER_RUN
    assert len(initial.queries) + len(plan.queries) == MAX_RESEARCH_QUERIES_PER_RUN


def test_the_follow_up_drops_a_query_the_initial_round_already_approved() -> None:
    """Deduplication spans rounds, so a repeated query is not searched twice."""
    initial = planner.plan_research_queries(
        _construct(budget=ResearchBudget(max_queries=9)), gateway=ScriptedGateway()
    )
    repeated = initial.queries[0].query_text
    proposal = _proposal(
        _query(
            priority=1,
            facet=MISSING_FACET,
            query_text=f"  {repeated.upper()}  ",
        ),
        _query(
            priority=2,
            facet=MISSING_FACET,
            query_text="new follow up query about coordination",
        ),
        facets=(MISSING_FACET,),
    )
    plan = planner.plan_follow_up_queries(
        initial,
        _construct(budget=ResearchBudget(max_queries=9)),
        coverage=_coverage(),
        result_titles=("a public title",),
        gateway=_StubGateway([proposal]),
    )

    assert plan.approved
    assert len(plan.queries) == 1
    assert plan.queries[0].query_text == "new follow up query about coordination"
    assert len(plan.dropped) == 1
    assert plan.dropped[0].reason is ResearchQueryDropReason.DUPLICATE
    assert plan.dropped[0].query.priority == 1


def test_the_planner_takes_no_search_provider_and_renders_no_url() -> None:
    """The planner's only collaborator is the model gateway, so it has no way to fetch a page."""
    parameters = inspect.signature(planner.plan_research_queries).parameters
    assert set(parameters) == {"request", "gateway", "limits"}
    assert parameters["gateway"].kind is inspect.Parameter.KEYWORD_ONLY
    follow_up = inspect.signature(planner.plan_follow_up_queries).parameters
    for name in follow_up:
        assert all(word not in name for word in ("search", "fetch", "provider", "adapter"))
    context = planner.research_query_planning_context(_construct())
    assert "http" not in context
    plan = planner.plan_research_queries(_construct(), gateway=ScriptedGateway())
    for query in plan.queries:
        assert "://" not in query.query_text
        assert "@" not in query.query_text
