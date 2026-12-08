"""Invariants of the compatible-reuse signature and decision (INF-D03).

A02 admits work under a replay key and A06 will let a later request adopt an analysis that already
committed the same work. Those are different decisions, so `compatibility_digest` publishes one
stable signature over the pins the application reviewed and `assess_reuse` answers whether one
stored candidate may be reused, or why not. These tests are the gate for both.

**One signature, and it covers every pin.** The same pins in any order, with a source supplied twice
and with an excluded source repeated, hash to one digest; a change in owner, journey, kind, any
source identity or version, the requirement-scope digest, the catalog, prompt, schema or policy
identity, the model profile or the excluded set changes it. A changed pin is refused as
`stale_pins`, and a changed owner or journey is refused as the more specific `foreign_scope`.

**The digest is a hash and nothing else.** It is sixty-four lowercase hexadecimal characters, which
is what lets it be logged and stored beside a run without reproducing the private material it
describes: no pin field can hold source text, a prompt or a model answer, and the synthetic texts
below are asserted absent from the rendered values.

**No replay key can reach the signature.** No pin, candidate or decision field is named after a key,
`compatibility_digest` accepts the pins and no second argument, and two runs admitted under
different replay keys — the only difference a replay alias leaves in durable state is the run
identifier — hash identically and are both eligible.

**Eligibility fails closed and reports the most specific reason.** A candidate is reusable only when
it exists, its pins match, it is complete, its result is committed, no revoked source touches it, it
is not deleted and it belongs to this owner and journey. A queued, running, partial, needs-input,
failed or interrupted row is never eligible, no commit flag rescues it, and a revocation that
touches nothing the work read leaves an unchanged candidate eligible — so the check is an
intersection, not a blanket refusal.

**The strategy consumes this decision, not a second one.** D05's resumed run asks `assess_reuse` for
the pins it was handed and adopts the run that decision names, so the digest key a review reuses
under is the same sixty-four-character signature D03 publishes: another order of the same pins
changes nothing, and the strategy re-derives no key of its own. That one case is checked here; the
D03 suite above remains the gate for the vocabulary and the eligibility rules.

Every fixture is built by plain dataclass construction from synthetic identifiers, so no test reads
a file, a clock, a database, a provider or a network, and the suite's autouse transport guard stays
in force.
"""

from __future__ import annotations

import inspect
import re
from collections.abc import Sequence
from dataclasses import fields, replace
from typing import Final, get_args

import pytest

from roleward.engine.runtime.analysis_reuse import (
    CompatibilityPins,
    ExistingWork,
    ExistingWorkStatus,
    ReuseDecision,
    ReuseReason,
    SourcePin,
    assess_reuse,
    compatibility_digest,
)
from roleward.engine.runtime.analysis_split import (
    ChildCall,
    ChildOutcome,
    ChildStatus,
    RecoveryInputs,
    SplitLimits,
    SplitStage,
    Strategy,
    run_split,
)

#: Two principals and two journeys, so a foreign scope is one field away from a matching one.
OWNER_ID: Final[str] = "owner-reuse-a"
OTHER_OWNER_ID: Final[str] = "owner-reuse-b"
JOURNEY_ID: Final[str] = "journey:0190f3a0-6600-7000-8000-000000000001"
OTHER_JOURNEY_ID: Final[str] = "journey:0190f3a0-6600-7000-8000-000000000002"

#: Source records and their snapshots, all on the repository's single `source:` grammar.
ADVERT_SOURCE_ID: Final[str] = "source:0190f3a0-7100-7000-8000-000000000001"
ADVERT_SNAPSHOT_ID: Final[str] = "source:0190f3a0-7100-7000-8000-000000000011"
CV_SOURCE_ID: Final[str] = "source:0190f3a0-7100-7000-8000-000000000002"
CV_SNAPSHOT_ID: Final[str] = "source:0190f3a0-7100-7000-8000-000000000012"
WITHDRAWN_SOURCE_ID: Final[str] = "source:0190f3a0-7100-7000-8000-000000000003"
OTHER_EXCLUDED_SOURCE_ID: Final[str] = "source:0190f3a0-7100-7000-8000-000000000004"
UNUSED_SOURCE_ID: Final[str] = "source:0190f3a0-7100-7000-8000-000000000005"
FOREIGN_SOURCE_ID: Final[str] = "source:0190f3a0-7199-7000-8000-000000000099"

#: Run identifiers of two attempts with one pin set, as a replay key leaves them in durable state.
RUN_ID: Final[str] = "run:0190f3a0-3300-7000-8000-000000000001"
OTHER_RUN_ID: Final[str] = "run:0190f3a0-3300-7000-8000-000000000002"

#: Synthetic snapshot hashes. Each is a repeated pair of hexadecimal digits, so a line stays short
#: and only the fact that they differ from one another matters.
ADVERT_CONTENT_HASH: Final[str] = "41" * 32
CV_CONTENT_HASH: Final[str] = "42" * 32
ALTERED_CONTENT_HASH: Final[str] = "43" * 32
REQUIREMENT_SCOPE_DIGEST: Final[str] = "5a" * 32
OTHER_REQUIREMENT_SCOPE_DIGEST: Final[str] = "5b" * 32

#: Version identities the base request pins, each deliberately not 1 somewhere.
CATALOG_VERSION: Final[int] = 7
SCHEMA_VERSION: Final[int] = 3
PROMPT_VERSION: Final[str] = "analyse-review-v3"
OTHER_PROMPT_VERSION: Final[str] = "analyse-review-v4"
POLICY_VERSION: Final[str] = "review-policy-v2"
OTHER_POLICY_VERSION: Final[str] = "review-policy-v3"
MODEL_PROFILE: Final[str] = "scripted-standard"
OTHER_MODEL_PROFILE: Final[str] = "scripted-compact"

#: Synthetic source text. No pin may carry it, and the digest may not reproduce it.
ADVERT_TEXT: Final[str] = "Design reliable HTTP APIs that other teams depend on, in C# services."
CV_TEXT: Final[str] = "Six years of C# services, two of them on public payment APIs."

#: The two exact source versions the base request reads.
ADVERT_PIN: Final[SourcePin] = SourcePin(
    source_id=ADVERT_SOURCE_ID,
    snapshot_id=ADVERT_SNAPSHOT_ID,
    version=3,
    content_hash=ADVERT_CONTENT_HASH,
)
CV_PIN: Final[SourcePin] = SourcePin(
    source_id=CV_SOURCE_ID,
    snapshot_id=CV_SNAPSHOT_ID,
    version=5,
    content_hash=CV_CONTENT_HASH,
)

#: The pins one review request would ask for, sorted and without repetition.
REQUEST_PINS: Final[CompatibilityPins] = CompatibilityPins(
    owner_id=OWNER_ID,
    journey_id=JOURNEY_ID,
    kind="review",
    input_pins=(ADVERT_PIN, CV_PIN),
    requirement_scope_digest=REQUIREMENT_SCOPE_DIGEST,
    catalog_version=CATALOG_VERSION,
    prompt_version=PROMPT_VERSION,
    schema_version=SCHEMA_VERSION,
    policy_version=POLICY_VERSION,
    model_profile=MODEL_PROFILE,
    excluded_source_ids=(WITHDRAWN_SOURCE_ID, OTHER_EXCLUDED_SOURCE_ID),
)

#: The committed candidate those pins produced, which the base request may reuse.
EXISTING_WORK: Final[ExistingWork] = ExistingWork(
    run_id=RUN_ID,
    pins=REQUEST_PINS,
    status="complete",
    result_committed=True,
)

#: The closed reason vocabulary in its documented order, which is also the precedence order.
REASONS: Final[tuple[ReuseReason, ...]] = (
    "exact_match",
    "no_candidate",
    "incomplete",
    "not_committed",
    "stale_pins",
    "revoked_source",
    "deleted",
    "foreign_scope",
)

#: Every pin a request can change, with the refusal the unchanged candidate then earns. The label
#: names the changed pin in the test identifier, so a failure states which pin left the signature.
CHANGE_CASES: Final[tuple[tuple[str, CompatibilityPins, ReuseReason], ...]] = (
    ("owner", replace(REQUEST_PINS, owner_id=OTHER_OWNER_ID), "foreign_scope"),
    ("journey", replace(REQUEST_PINS, journey_id=OTHER_JOURNEY_ID), "foreign_scope"),
    ("kind", replace(REQUEST_PINS, kind="gaps"), "stale_pins"),
    (
        "source_id",
        replace(
            REQUEST_PINS,
            input_pins=(replace(ADVERT_PIN, source_id=FOREIGN_SOURCE_ID), CV_PIN),
        ),
        "stale_pins",
    ),
    (
        "snapshot_id",
        replace(REQUEST_PINS, input_pins=(replace(ADVERT_PIN, snapshot_id=CV_SNAPSHOT_ID), CV_PIN)),
        "stale_pins",
    ),
    (
        "version",
        replace(REQUEST_PINS, input_pins=(replace(ADVERT_PIN, version=4), CV_PIN)),
        "stale_pins",
    ),
    (
        "content_hash",
        replace(
            REQUEST_PINS,
            input_pins=(replace(ADVERT_PIN, content_hash=ALTERED_CONTENT_HASH), CV_PIN),
        ),
        "stale_pins",
    ),
    ("dropped_input", replace(REQUEST_PINS, input_pins=(ADVERT_PIN,)), "stale_pins"),
    (
        "requirement_scope_digest",
        replace(REQUEST_PINS, requirement_scope_digest=OTHER_REQUIREMENT_SCOPE_DIGEST),
        "stale_pins",
    ),
    ("catalog_version", replace(REQUEST_PINS, catalog_version=CATALOG_VERSION + 1), "stale_pins"),
    ("prompt_version", replace(REQUEST_PINS, prompt_version=OTHER_PROMPT_VERSION), "stale_pins"),
    ("no_prompt", replace(REQUEST_PINS, prompt_version=None), "stale_pins"),
    ("schema_version", replace(REQUEST_PINS, schema_version=SCHEMA_VERSION + 1), "stale_pins"),
    ("policy_version", replace(REQUEST_PINS, policy_version=OTHER_POLICY_VERSION), "stale_pins"),
    ("no_policy", replace(REQUEST_PINS, policy_version=None), "stale_pins"),
    ("model_profile", replace(REQUEST_PINS, model_profile=OTHER_MODEL_PROFILE), "stale_pins"),
    (
        "fewer_exclusions",
        replace(REQUEST_PINS, excluded_source_ids=(WITHDRAWN_SOURCE_ID,)),
        "stale_pins",
    ),
    ("no_exclusions", replace(REQUEST_PINS, excluded_source_ids=()), "stale_pins"),
    (
        "extra_exclusion",
        replace(
            REQUEST_PINS,
            excluded_source_ids=(WITHDRAWN_SOURCE_ID, OTHER_EXCLUDED_SOURCE_ID, UNUSED_SOURCE_ID),
        ),
        "stale_pins",
    ),
)

#: One candidate per closed reason, in the vocabulary's documented order.
DECISION_CASES: Final[tuple[tuple[str, ExistingWork | None, ReuseReason], ...]] = (
    ("exact_match", EXISTING_WORK, "exact_match"),
    ("no_candidate", None, "no_candidate"),
    ("partial", replace(EXISTING_WORK, status="partial"), "incomplete"),
    ("uncommitted", replace(EXISTING_WORK, result_committed=False), "not_committed"),
    (
        "stale_pins",
        replace(
            EXISTING_WORK,
            pins=replace(REQUEST_PINS, catalog_version=CATALOG_VERSION + 1),
        ),
        "stale_pins",
    ),
    ("revoked", replace(EXISTING_WORK, revoked_source_ids=(ADVERT_SOURCE_ID,)), "revoked_source"),
    ("deleted", replace(EXISTING_WORK, deleted=True), "deleted"),
    (
        "foreign_scope",
        replace(EXISTING_WORK, pins=replace(REQUEST_PINS, owner_id=OTHER_OWNER_ID)),
        "foreign_scope",
    ),
)


def test_identical_pins_produce_the_same_digest_and_an_eligible_decision() -> None:
    identical = replace(REQUEST_PINS)

    assert identical == REQUEST_PINS
    assert identical is not REQUEST_PINS
    assert compatibility_digest(identical) == compatibility_digest(REQUEST_PINS)
    assert compatibility_digest(REQUEST_PINS) == compatibility_digest(REQUEST_PINS)

    decision = assess_reuse(REQUEST_PINS, EXISTING_WORK)

    assert decision == ReuseDecision(eligible=True, run_id=RUN_ID, reason="exact_match")


def test_input_order_and_duplicate_sources_do_not_change_the_digest() -> None:
    reordered = replace(
        REQUEST_PINS,
        input_pins=(CV_PIN, ADVERT_PIN, replace(ADVERT_PIN)),
        excluded_source_ids=(
            OTHER_EXCLUDED_SOURCE_ID,
            WITHDRAWN_SOURCE_ID,
            WITHDRAWN_SOURCE_ID,
        ),
    )

    # The values differ — the tuple order and a repeated pin are visible to dataclass equality — and
    # the signature does not, because it is taken over the sorted, deduplicated set of pins.
    assert reordered != REQUEST_PINS
    assert compatibility_digest(reordered) == compatibility_digest(REQUEST_PINS)

    decision = assess_reuse(reordered, EXISTING_WORK)

    assert decision.eligible
    assert decision.run_id == RUN_ID


@pytest.mark.parametrize(
    ("changed", "reason"),
    tuple((changed, reason) for _, changed, reason in CHANGE_CASES),
    ids=tuple(label for label, _, _ in CHANGE_CASES),
)
def test_any_version_policy_prompt_model_or_scope_change_changes_the_digest(
    changed: CompatibilityPins,
    reason: ReuseReason,
) -> None:
    assert changed != REQUEST_PINS
    assert compatibility_digest(changed) != compatibility_digest(REQUEST_PINS)

    decision = assess_reuse(changed, EXISTING_WORK)

    assert not decision.eligible
    assert decision.reason == reason
    assert decision.run_id is None


def test_the_idempotency_key_is_not_part_of_the_digest() -> None:
    # No pin, candidate or decision field is named after a key, so a replay alias cannot enter the
    # signature by construction rather than by convention.
    for value_type in (SourcePin, CompatibilityPins, ExistingWork, ReuseDecision):
        for field in fields(value_type):
            assert "key" not in field.name
            assert "replay" not in field.name
            assert "idempotency" not in field.name

    # The one function that computes the digest takes the pins and nothing else, so there is no
    # second argument a caller's key could travel in.
    assert list(inspect.signature(compatibility_digest).parameters) == ["pins"]

    # Two runs admitted under different replay keys differ only in the run identifier they resolved
    # to, and they hash and decide identically: which key admitted the work is unreadable here.
    other_run = replace(EXISTING_WORK, run_id=OTHER_RUN_ID)

    assert compatibility_digest(other_run.pins) == compatibility_digest(EXISTING_WORK.pins)
    assert assess_reuse(REQUEST_PINS, other_run) == ReuseDecision(
        eligible=True, run_id=OTHER_RUN_ID, reason="exact_match"
    )


def test_a_partial_or_uncommitted_result_is_never_eligible() -> None:
    partial = replace(EXISTING_WORK, status="partial")
    partial_without_result = replace(EXISTING_WORK, status="partial", result_committed=False)
    uncommitted = replace(EXISTING_WORK, result_committed=False)

    cases: tuple[tuple[ExistingWork, ReuseReason], ...] = (
        (partial, "incomplete"),
        (partial_without_result, "incomplete"),
        (uncommitted, "not_committed"),
    )
    for candidate, reason in cases:
        decision = assess_reuse(REQUEST_PINS, candidate)
        assert not decision.eligible
        assert decision.reason == reason
        assert decision.run_id is None

    # `partial` carries `result_committed=True` above, so the flag alone cannot promote an
    # unfinished result into one another step may depend on.
    assert partial.result_committed


@pytest.mark.parametrize(
    "status",
    ("queued", "running", "needs_input", "partial", "failed", "interrupted"),
)
def test_a_failed_interrupted_or_running_candidate_is_never_eligible(
    status: ExistingWorkStatus,
) -> None:
    decision = assess_reuse(REQUEST_PINS, replace(EXISTING_WORK, status=status))

    assert not decision.eligible
    assert decision.reason == "incomplete"
    assert decision.run_id is None

    # A row whose result never committed is refused for the same reason, so an unfinished status
    # cannot be rescued by either field.
    unfinished = replace(EXISTING_WORK, status=status, result_committed=False)

    assert not assess_reuse(REQUEST_PINS, unfinished).eligible


def test_a_revoked_or_deleted_source_is_never_eligible() -> None:
    revoked_input = replace(EXISTING_WORK, revoked_source_ids=(UNUSED_SOURCE_ID, ADVERT_SOURCE_ID))
    revoked_exclusion = replace(EXISTING_WORK, revoked_source_ids=(WITHDRAWN_SOURCE_ID,))

    for candidate in (revoked_input, revoked_exclusion):
        decision = assess_reuse(REQUEST_PINS, candidate)
        assert not decision.eligible
        assert decision.reason == "revoked_source"
        assert decision.run_id is None

    deleted = replace(EXISTING_WORK, deleted=True)

    assert assess_reuse(REQUEST_PINS, deleted).reason == "deleted"
    # Deletion outranks revocation: a deleted row is reported as deleted whatever else went with it.
    assert (
        assess_reuse(REQUEST_PINS, replace(deleted, revoked_source_ids=(ADVERT_SOURCE_ID,))).reason
        == "deleted"
    )

    # A revocation that touches nothing this work read or excluded leaves the match eligible, so the
    # rule is an intersection with the pins and not a blanket refusal of any revoked candidate.
    untouched = replace(EXISTING_WORK, revoked_source_ids=(UNUSED_SOURCE_ID,))

    assert assess_reuse(REQUEST_PINS, untouched).eligible

    # A request that names a withdrawn source fails closed even when the candidate recorded no
    # revocation, so an older read cannot adopt work on behalf of a source the learner withdrew.
    stale_request = replace(
        REQUEST_PINS,
        excluded_source_ids=(
            WITHDRAWN_SOURCE_ID,
            OTHER_EXCLUDED_SOURCE_ID,
            UNUSED_SOURCE_ID,
        ),
    )

    assert assess_reuse(stale_request, untouched).reason == "revoked_source"


def test_a_foreign_owner_or_journey_is_never_eligible() -> None:
    foreign_owner = replace(EXISTING_WORK, pins=replace(REQUEST_PINS, owner_id=OTHER_OWNER_ID))
    foreign_journey = replace(
        EXISTING_WORK, pins=replace(REQUEST_PINS, journey_id=OTHER_JOURNEY_ID)
    )

    for candidate in (foreign_owner, foreign_journey):
        assert compatibility_digest(candidate.pins) != compatibility_digest(REQUEST_PINS)

        decision = assess_reuse(REQUEST_PINS, candidate)

        assert not decision.eligible
        # Scope is reported instead of the pin mismatch that also exists, and no foreign identifier
        # travels with the refusal.
        assert decision.reason == "foreign_scope"
        assert decision.run_id is None


def test_the_decision_reason_is_closed_and_specific() -> None:
    observed: set[ReuseReason] = set()

    for label, candidate, reason in DECISION_CASES:
        decision = assess_reuse(REQUEST_PINS, candidate)

        assert decision.reason == reason, label
        assert decision.eligible == (reason == "exact_match"), label
        assert (decision.run_id is None) != decision.eligible, label
        observed.add(decision.reason)

    assert tuple(reason for _, _, reason in DECISION_CASES) == REASONS
    assert observed == set(REASONS)
    # The published vocabulary is exactly those eight members, so no ninth reason can hide in it.
    assert tuple(get_args(ReuseReason.__value__)) == REASONS


def test_the_digest_is_lowercase_sha256_and_carries_no_source_text() -> None:
    digest = compatibility_digest(REQUEST_PINS)

    assert len(digest) == 64
    assert re.fullmatch(r"[0-9a-f]{64}", digest) is not None
    assert digest == digest.lower()
    assert digest.isascii()

    # A pin is an identifier, a version or a hash. That vocabulary is the whole of what a signature
    # reads, so no pin value can hold the material the digest covers, and a rendered pin set carries
    # none of the synthetic source text below.
    assert {field.name for field in fields(SourcePin)} == {
        "source_id",
        "snapshot_id",
        "version",
        "content_hash",
    }
    assert {field.name for field in fields(CompatibilityPins)} == {
        "owner_id",
        "journey_id",
        "kind",
        "input_pins",
        "requirement_scope_digest",
        "catalog_version",
        "prompt_version",
        "schema_version",
        "policy_version",
        "model_profile",
        "excluded_source_ids",
    }
    assert ADVERT_TEXT not in repr(REQUEST_PINS)
    assert CV_TEXT not in repr(EXISTING_WORK)


def test_the_strategy_reuses_a_decision_under_its_exact_digest_key() -> None:
    """A resumed run adopts exactly the run D03's decision names for the pins it was handed."""
    reordered = replace(
        REQUEST_PINS,
        input_pins=(CV_PIN, ADVERT_PIN),
        excluded_source_ids=(OTHER_EXCLUDED_SOURCE_ID, WITHDRAWN_SOURCE_ID),
    )
    # The two values differ in order and the signature does not, so the key a review reuses under
    # is D03's own and the strategy adds no second spelling of it.
    assert reordered != REQUEST_PINS
    assert compatibility_digest(reordered) == compatibility_digest(REQUEST_PINS)

    def execute(children: Sequence[ChildCall]) -> Sequence[ChildOutcome]:
        """Run every dispatched callable, as a scripted executor would.

        Args:
            children: Callables the module dispatched together.

        Returns:
            One outcome per callable, in the order they were handed over.
        """
        return [child() for child in children]

    def reused() -> ChildOutcome:
        """Fail the test when a child the caller already committed is dispatched.

        Returns:
            Never returns.

        Raises:
            AssertionError: Always, because a reused child must never run again.
        """
        raise AssertionError("a reused child's callable must never be dispatched")

    def candidate_child() -> ChildOutcome:
        """Commit the candidate child under a synthetic durable identifier.

        Returns:
            The candidate child's committed outcome.
        """
        return ChildOutcome(SplitStage.CANDIDATE, ChildStatus.COMMITTED, "result:candidate")

    def gap_child(job_id: str, candidate_id: str) -> ChildOutcome:
        """Commit the gap child over the two identifiers it was joined on.

        Args:
            job_id: Durable advert identifier the module supplied.
            candidate_id: Durable candidate identifier the module supplied.

        Returns:
            The gap child's committed outcome.
        """
        assert (job_id, candidate_id) == (RUN_ID, "result:candidate")
        return ChildOutcome(SplitStage.GAPS, ChildStatus.COMMITTED, "result:gaps")

    def no_admission(stages: tuple[SplitStage, ...]) -> bool:
        """Fail the test when a serial run asks for an overlap reservation.

        Args:
            stages: Stages the module asks to overlap.

        Returns:
            Never returns.

        Raises:
            AssertionError: Always, because the run is serial.
        """
        raise AssertionError(f"asked to admit {stages} in a serial resumed run")

    report = run_split(
        strategy=Strategy.SERIAL,
        limits=SplitLimits(max_concurrent=1, single_task_fits=True),
        pins=reordered,
        recovery=RecoveryInputs(job=(REQUEST_PINS, EXISTING_WORK)),
        execute_job=reused,
        execute_candidate=candidate_child,
        execute_gaps=gap_child,
        admit=no_admission,
        execute=execute,
    )

    decision = assess_reuse(REQUEST_PINS, EXISTING_WORK)
    job = report.outcome(SplitStage.JOB)

    assert job == ChildOutcome(SplitStage.JOB, ChildStatus.REUSED, RUN_ID, None, "exact_match")
    assert (job.result_id, job.reuse_reason) == (decision.run_id, decision.reason)
    assert report.gap_started is True
