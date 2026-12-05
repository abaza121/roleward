"""The single-process durable operation runner: claim, lease, bounded attempts and recovery.

Engine Spec section 4.1 and plan section 4 put one rule in front of every model, search or research
call: save the source and the attempt before the call, and keep an unavailable or interrupted
operation's saved input and last valid checkpoint. This module is that rule for the I2-I4 operation
runs. It owns the *policy* and the *state machine*; the storage adapter that implements
`RunRepository` owns the transactions.

The state machine
-----------------
A run is pinned as `needs_input` before any work, with no claim and no attempt. A runner claims it
inside one short write transaction, and only one claim can be live:

* **Claimed.** `lease_owner` names the process and `lease_expires_at` the instant its fence lapses;
  `attempt_count` is incremented. The status stays `needs_input`, because no authoritative result
  exists yet.
* **Live lease.** A second claim before the fence lapses is refused with `LeaseHeldFailure`, a
  typed `ConflictFailure`. The caller learns how long to wait, in whole seconds.
* **Released.** A retryable failure returns the run to the pool: the lease is cleared, the status
  stays `needs_input`, and the spent attempt remains counted.
* **Recovered.** A process that died leaves a live lease behind. After the fence lapses the run is
  claimable again, at the next attempt, and resumes from its last checkpoint.
* **Complete.** A successful attempt writes the validated result document as the `result_ready`
  checkpoint, stores its content hash in `result_hash`, clears the lease and sets `complete`. A
  completed run replays; it is never claimed again and writes nothing. A second completion with the
  same document is a replay too; a different document is a typed conflict.
* **Failed.** A non-retryable failure, the last permitted attempt or an exhausted owner budget ends
  the run as `failed` with the closed `error_code` visible on the row. A terminal run is not
  silently retried: a claim on it is refused with `RunTerminalFailure`.

Bounded attempts
----------------
`OperationPolicy.max_attempts` counts the claims a run may take, including the first. A retryable
failure on the last permitted attempt is terminal, not released, so a run cannot oscillate
forever. A run whose final attempt was killed instead of failing is found at the cap by the next
recovery claim, which records the exhaustion and raises `AttemptsExhaustedFailure`.

Owner budget and usage
----------------------
`RunRepository.owner_usage` counts an owner's claimed runs, attempts, completions and failures
inside a rolling window. `OwnerBudget` is the gate: the claim transaction reads the counter with the
run being claimed excluded, so retrying an already-counted run never spends a second slot, and a
fresh run stops before any work when the owner has spent the window. The refusal is written on the
run row as `BUDGET_EXCEEDED` in the same short transaction that would have claimed it, so no lease
is taken, no checkpoint is written and no partial result can exist.

Transaction boundary
--------------------
The runner never opens a transaction of its own and imports no storage library: `RunRepository`
does. The sequence is deliberately claim (short write), work (no transaction), checkpoint (short
write), complete (short write). Between any two steps a crash leaves the run `needs_input` with its
last checkpoint, which is exactly what the recovery path needs. The step receives a `RunContext`
whose only write member is `save_checkpoint`, so it cannot open a transaction around a model call.

No clock, no provider
---------------------
Every instant comes from the injected clock, and the external work is a caller-supplied step. This
module calls no model and opens no socket, so a test can prove the policy without a provider and the
same inputs produce the same bytes.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Protocol

from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.enums import ErrorCode, OperationStatus
from roleward.engine.contracts.ids import RunId
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import payload_content_hash
from roleward.engine.runtime.errors import (
    BudgetFailure,
    ConflictFailure,
    PermissionFailure,
    RolewardError,
)

#: Checkpoint stage that holds a run's validated result document.
#:
#: The adapter writes the result under exactly this stage so a replay and a duplicate completion
#: can find it without guessing: the highest-sequence checkpoint is the resume point, and this
#: stage is the one that means "an authoritative result exists".
RESULT_STAGE: Final[str] = "result_ready"

#: Grammar a checkpoint stage must satisfy: one lowercase identifier, like the catalogue names.
#:
#: A free-form stage could not be compared by a status reader or a later card, so the runner
#: refuses one before it reaches storage. The pattern is stated here rather than imported from the
#: catalogue because a checkpoint stage is a runner concept, not an operation name.
STAGE_PATTERN: Final[re.Pattern[str]] = re.compile(r"^[a-z][a-z0-9_]{0,63}$")

#: Largest number of runs one recovery pass claims, so a restart cannot take unbounded work.
DEFAULT_RECOVERY_BATCH: Final[int] = 100

#: Window the owner-usage counters cover when the policy configures no budget.
#:
#: The counters are still meaningful without a ceiling; this window keeps "per-owner usage" a
#: bounded read rather than an unbounded scan of every run an owner ever made.
DEFAULT_USAGE_WINDOW_SECONDS: Final[int] = 86_400

#: Safe text a claim on a live lease carries. It names no identifier and no owner.
LEASE_HELD_MESSAGE: Final[str] = (
    "The operation run is already claimed by a live lease; retry after the lease lapses."
)

#: Safe text a stale holder carries when its fence was taken by a later claim.
LEASE_LAPSED_MESSAGE: Final[str] = (
    "The claim on the operation run is no longer live, so the write is refused and nothing was "
    "changed."
)

#: Safe text a claim on a terminal run carries.
RUN_TERMINAL_MESSAGE: Final[str] = (
    "The operation run already reached a terminal state, so it is not claimed again."
)

#: Safe text the bounded-attempt refusal carries. The cap travels as the `limit` detail.
ATTEMPTS_EXHAUSTED_MESSAGE: Final[str] = (
    "The operation run has used every attempt the policy allows and is recorded as failed."
)

#: Safe text a duplicate completion with a different document carries.
RESULT_CONFLICT_MESSAGE: Final[str] = (
    "The operation run already stores a different validated result, so a second one is refused "
    "and nothing was written."
)

#: Safe text an exhausted owner budget carries.
OWNER_BUDGET_MESSAGE: Final[str] = (
    "The owner has used every operation run its budget allows in this window, so the run stops "
    "before any work and is recorded as refused."
)

#: Safe text a malformed checkpoint stage carries.
INVALID_STAGE_MESSAGE: Final[str] = "a checkpoint stage must be one lowercase identifier"


class LeaseHeldFailure(ConflictFailure):
    """A second claim found a lease that is still live, so nothing was written.

    It is a `ConflictFailure` because the claim conflicts with the run's current state, not with
    the caller's authorisation. The status stays `needs_input` and the first holder keeps its
    fence; the caller may retry once `retry_after_seconds` has passed.

    Attributes:
        code: Always `IDEMPOTENCY_CONFLICT`, the conflict code the D-06 vocabulary provides.
        message: The fixed sentence in `LEASE_HELD_MESSAGE`.
        details: `operation` and `retry_after_seconds`, both allowlisted and both safe to show.
        retryable: Always True: the same claim succeeds after the fence lapses.
    """

    def __init__(self, *, operation: str, retry_after_seconds: int) -> None:
        """Build the refusal from the operation and the remaining lease.

        Args:
            operation: Registered operation name the run belongs to.
            retry_after_seconds: Whole seconds until the live fence lapses, at least one.

        Raises:
            ValueError: If the wait is not positive. A zero would tell a caller to retry instantly,
                which is exactly the loop the lease exists to prevent.
        """
        if retry_after_seconds < 1:
            raise ValueError("a live lease reports at least one second of remaining time")
        super().__init__(
            ErrorCode.IDEMPOTENCY_CONFLICT,
            LEASE_HELD_MESSAGE,
            details={"operation": operation, "retry_after_seconds": retry_after_seconds},
            retryable=True,
        )


class LeaseLapsedFailure(ConflictFailure):
    """A holder tried to write after its fence lapsed, so nothing was written.

    This is the write-side twin of `LeaseHeldFailure`: a checkpoint, renewal, release, failure or
    completion must prove it still owns the run before it changes a row. The run may already have
    been reclaimed by another process, and a late write would corrupt that claim's checkpoint
    history.

    Attributes:
        code: Always `IDEMPOTENCY_CONFLICT`.
        message: The fixed sentence in `LEASE_LAPSED_MESSAGE`.
        details: `operation`, the only fact the refusal needs.
        retryable: False: the caller lost the fence and must read the run again.
    """

    def __init__(self, *, operation: str) -> None:
        """Build the refusal for one operation.

        Args:
            operation: Registered operation name the run belongs to.
        """
        super().__init__(
            ErrorCode.IDEMPOTENCY_CONFLICT,
            LEASE_LAPSED_MESSAGE,
            details={"operation": operation},
            retryable=False,
        )


class RunTerminalFailure(ConflictFailure):
    """A claim found a run that already completed, partially completed or failed.

    A terminal run replays its stored result instead of doing work, and a failed run stays visible
    as failed instead of being silently retried under the same identifier.

    Attributes:
        code: Always `IDEMPOTENCY_CONFLICT`.
        message: The fixed sentence in `RUN_TERMINAL_MESSAGE`.
        details: `operation`, the only fact the refusal needs.
        retryable: False: only a new run under a new identifier can make progress.
    """

    def __init__(self, *, operation: str) -> None:
        """Build the refusal for one terminal run.

        Args:
            operation: Registered operation name the run belongs to.
        """
        super().__init__(
            ErrorCode.IDEMPOTENCY_CONFLICT,
            RUN_TERMINAL_MESSAGE,
            details={"operation": operation},
            retryable=False,
        )


class AttemptsExhaustedFailure(PermissionFailure):
    """A run reached its attempt cap, so the policy refuses another claim.

    The run row is written `failed` with `POLICY_REJECTED` before this failure is raised, so the
    refusal is visible to a status read rather than being lost with the call.

    Attributes:
        code: Always `POLICY_REJECTED`.
        message: The fixed sentence in `ATTEMPTS_EXHAUSTED_MESSAGE`.
        details: `operation` and `limit`, the cap the run reached.
        retryable: False: the cap is the end of this run.
    """

    def __init__(self, *, operation: str, limit: int) -> None:
        """Build the refusal from the operation and its attempt cap.

        Args:
            operation: Registered operation name the run belongs to.
            limit: Attempts the policy allowed, at least one.

        Raises:
            ValueError: If the cap is not positive.
        """
        if limit < 1:
            raise ValueError("an attempt cap is at least one")
        super().__init__(
            ErrorCode.POLICY_REJECTED,
            ATTEMPTS_EXHAUSTED_MESSAGE,
            details={"operation": operation, "limit": limit},
            retryable=False,
        )


class ResultConflictFailure(ConflictFailure):
    """A completed run was handed a different result than the one it stores.

    The first validated result is authoritative; a second, different document cannot replace it
    without erasing provenance a replay depends on. Nothing is written.

    Attributes:
        code: Always `IDEMPOTENCY_CONFLICT`.
        message: The fixed sentence in `RESULT_CONFLICT_MESSAGE`.
        details: `operation`, the only fact the refusal needs.
        retryable: False: the caller holds a different document, not a stale view.
    """

    def __init__(self, *, operation: str) -> None:
        """Build the refusal for one operation.

        Args:
            operation: Registered operation name the run belongs to.
        """
        super().__init__(
            ErrorCode.IDEMPOTENCY_CONFLICT,
            RESULT_CONFLICT_MESSAGE,
            details={"operation": operation},
            retryable=False,
        )


class OwnerBudgetFailure(BudgetFailure):
    """An owner's usage window is spent, so the run stops before any work.

    The run row is written `failed` with `BUDGET_EXCEEDED` before this failure is raised, so the
    refusal is a durable fact. No lease is taken and no checkpoint is written, which is what "stops
    before the work" means: the step is never called and there is no partial result to clean up.

    Attributes:
        code: Always `BUDGET_EXCEEDED`.
        message: The fixed sentence in `OWNER_BUDGET_MESSAGE`.
        details: `operation`, `limit` (the run cap) and `retry_after_seconds` (until the oldest
            counted run leaves the window).
        retryable: True: the window moves and the same run may be retried afterwards.
    """

    def __init__(self, *, operation: str, limit: int, retry_after_seconds: int) -> None:
        """Build the refusal from the operation and the exhausted budget.

        Args:
            operation: Registered operation name the run belongs to.
            limit: Claimed runs the budget allowed in the window, at least one.
            retry_after_seconds: Whole seconds until the oldest counted run leaves the window, at
                least one.

        Raises:
            ValueError: If the cap or the wait is not positive.
        """
        if limit < 1:
            raise ValueError("an owner budget is at least one run")
        if retry_after_seconds < 1:
            raise ValueError("a budget refusal reports at least one second of wait")
        super().__init__(
            ErrorCode.BUDGET_EXCEEDED,
            OWNER_BUDGET_MESSAGE,
            details={
                "operation": operation,
                "limit": limit,
                "retry_after_seconds": retry_after_seconds,
            },
            retryable=True,
        )


@dataclass(frozen=True, slots=True)
class OwnerUsage:
    """One owner's operation-run counters inside a rolling window.

    The counters are derived from the run rows, not stored in a second table, so they cannot drift
    from the runs they describe and a run deletion removes its usage with it.

    Attributes:
        claimed_runs: Runs the owner has claimed at least once inside the window, the budget unit.
        attempts: Sum of `attempt_count` over those runs, including retries of one run.
        completed_runs: Runs that reached `complete` inside the window.
        failed_runs: Runs that reached `failed` inside the window.
        oldest_claim_at: Start instant of the oldest counted run, or `None` when no run was
            claimed. The budget uses it to say when the window frees a slot.
    """

    claimed_runs: int
    attempts: int
    completed_runs: int
    failed_runs: int
    oldest_claim_at: datetime | None

    def __post_init__(self) -> None:
        """Refuse a negative counter, which no scan of run rows can produce.

        Raises:
            ValueError: If any count is negative.
        """
        for name, value in (
            ("claimed_runs", self.claimed_runs),
            ("attempts", self.attempts),
            ("completed_runs", self.completed_runs),
            ("failed_runs", self.failed_runs),
        ):
            if value < 0:
                raise ValueError(f"owner usage counter {name!r} must not be negative")


@dataclass(frozen=True, slots=True)
class OwnerBudget:
    """A per-owner ceiling on claimed runs inside a rolling window.

    Attributes:
        max_claimed_runs: Runs one owner may claim inside the window, at least one.
        window_seconds: Length of the rolling window, at least one second.
    """

    max_claimed_runs: int
    window_seconds: int

    def __post_init__(self) -> None:
        """Refuse a budget that could never admit a run or never free a slot.

        Raises:
            ValueError: If the cap or the window is not positive.
        """
        if self.max_claimed_runs < 1:
            raise ValueError("an owner budget allows at least one claimed run")
        if self.window_seconds < 1:
            raise ValueError("an owner budget window is at least one second")

    def exhausted(self, usage: OwnerUsage) -> bool:
        """Report whether the usage has spent the budget.

        Args:
            usage: Owner counters computed with the run being claimed excluded, so a retry does not
                count itself against the budget.

        Returns:
            True once the owner has claimed as many runs as the budget allows.
        """
        return usage.claimed_runs >= self.max_claimed_runs

    def retry_after_seconds(self, usage: OwnerUsage, *, now: datetime) -> int:
        """Return the whole seconds until the oldest counted run leaves the window.

        Args:
            usage: Owner counters computed with the run being claimed excluded.
            now: Instant the refusal is decided, timezone-aware.

        Returns:
            At least one second: by the time a caller waits that long, one slot has expired. When
            the usage names no run, the whole window is the honest answer.
        """
        if usage.oldest_claim_at is None:
            return self.window_seconds
        elapsed = (now - usage.oldest_claim_at).total_seconds()
        remaining = self.window_seconds - elapsed
        return max(1, math.ceil(remaining))


@dataclass(frozen=True, slots=True)
class OperationPolicy:
    """The runner's bounded policy, derived once from the runtime limits.

    Attributes:
        lease_seconds: How long one claim fences a run without a renewal.
        max_attempts: Claims one run may take, including the first.
        budget: Per-owner run ceiling, or `None` when no owner-wide ceiling is configured yet.
            X.11 supplies the operation-family ceilings through the same object.
    """

    lease_seconds: int
    max_attempts: int
    budget: OwnerBudget | None = None

    def __post_init__(self) -> None:
        """Refuse a policy that could not bound anything.

        Raises:
            ValueError: If the lease or the attempt cap is not positive.
        """
        if self.lease_seconds < 1:
            raise ValueError("an operation lease is at least one second")
        if self.max_attempts < 1:
            raise ValueError("an operation run allows at least one attempt")


@dataclass(frozen=True, slots=True)
class RunCheckpoint:
    """One committed checkpoint row, decoded without any storage import.

    Attributes:
        stage: Identifier of the step the checkpoint captured.
        sequence: One-based position inside the run; the highest sequence is the resume point.
        payload: JSON-shaped step state. It holds identifiers, versions, counters and derived
            documents, never source bytes, prompt text or a provider echo.
        created_at: Instant the checkpoint was written, timezone-aware.
    """

    stage: str
    sequence: int
    payload: Mapping[str, object]
    created_at: datetime


@dataclass(frozen=True, slots=True)
class RunSnapshot:
    """One stored run and its checkpoint history, exactly as a restart reads it.

    Attributes:
        run_id: Run identifier.
        operation: Registered operation name the run belongs to.
        status: Stored lifecycle state; `needs_input` is the only claimable state.
        attempt_count: Claims the run has taken so far.
        lease_holder: Process that holds the run, or `None` when no claim is live.
        lease_expires_at: Instant the claim lapses, or `None` when no claim is live.
        result_hash: Content hash of the committed result, or `None` while none exists.
        error_code: Closed code a failed run ended with, or `None`.
        started_at: Instant the run was pinned.
        finished_at: Instant the run reached a terminal state, or `None`.
        checkpoints: Committed checkpoints, oldest first.
    """

    run_id: RunId
    operation: str
    status: OperationStatus
    attempt_count: int
    lease_holder: str | None
    lease_expires_at: datetime | None
    result_hash: str | None
    error_code: ErrorCode | None
    started_at: datetime
    finished_at: datetime | None
    checkpoints: tuple[RunCheckpoint, ...]

    @property
    def latest_checkpoint(self) -> RunCheckpoint | None:
        """Return the last committed checkpoint, or `None` for a run without one.

        Returns:
            The highest-sequence checkpoint, which is where a resume starts.
        """
        return self.checkpoints[-1] if self.checkpoints else None

    @property
    def is_terminal(self) -> bool:
        """Report whether no further attempt may run under this identifier.

        Returns:
            True for `complete`, `partial` and `failed`; only `needs_input` is claimable.
        """
        return self.status is not OperationStatus.NEEDS_INPUT

    def checkpoint_at(self, stage: str) -> RunCheckpoint | None:
        """Return the checkpoint one stage wrote, or `None` when the run never reached it.

        Args:
            stage: Stage identifier to look for.

        Returns:
            The matching checkpoint. A run writes a stage at most once in this runner, so the first
            match is the only match.
        """
        for checkpoint in self.checkpoints:
            if checkpoint.stage == stage:
                return checkpoint
        return None


@dataclass(frozen=True, slots=True)
class ClaimRequest:
    """The facts one claim transaction needs, prepared before the transaction opens.

    Attributes:
        holder: Process identity that takes the fence; stored in `lease_owner`.
        now: Instant the claim is decided, from the injected clock.
        lease_seconds: Length of the fence this claim takes.
        max_attempts: Cap the run may not exceed.
        budget: Per-owner run ceiling to enforce inside the same transaction, or `None`.
    """

    holder: str
    now: datetime
    lease_seconds: int
    max_attempts: int
    budget: OwnerBudget | None

    def __post_init__(self) -> None:
        """Refuse a request whose values could not fence or bound a run.

        Raises:
            ValueError: If the holder is blank, the instant is naive, or a length is not positive.
        """
        if not self.holder.strip():
            raise ValueError("a claim needs a non-empty holder")
        if self.now.utcoffset() is None:
            raise ValueError("a claim records a timezone-aware instant")
        if self.lease_seconds < 1 or self.max_attempts < 1:
            raise ValueError("a claim needs a positive lease and attempt cap")


@dataclass(frozen=True, slots=True)
class RunClaim:
    """The live fence one attempt holds over a run.

    The value is produced by `RunRepository.claim` and passed back to every write that belongs to
    the attempt, so a late writer cannot overwrite a later claim's state.

    Attributes:
        scope: Owner and optional journey the claim is filtered on; never read from a payload.
        run_id: Run the fence covers.
        operation: Registered operation name the run belongs to.
        holder: Process identity that holds the fence.
        attempt: One-based attempt ordinal this claim took.
        lease_expires_at: Instant the fence lapses unless renewed.
        resumed_from: Latest checkpoint the previous attempt left, or `None` on a fresh run.
    """

    scope: Scope
    run_id: RunId
    operation: str
    holder: str
    attempt: int
    lease_expires_at: datetime
    resumed_from: RunCheckpoint | None


@dataclass(frozen=True, slots=True)
class Completion:
    """The outcome of one completion write.

    Attributes:
        result_hash: Content hash of the authoritative result.
        replayed: True when the run already held the same result, so nothing was written.
    """

    result_hash: str
    replayed: bool


@dataclass(frozen=True, slots=True)
class RunResult:
    """What one runner call produced, whether it did the work or replayed a stored result.

    Attributes:
        run_id: Run identifier the outcome belongs to.
        operation: Registered operation name.
        status: Status the run holds when the call returns; `complete` for a success or a replay.
        attempt: Attempt ordinal this call took, or `None` for a replay that claimed nothing.
        result_hash: Content hash of the validated result, or `None` when the run has none.
        result: The validated result document, or `None` when no result is stored.
        replayed: True when the call returned a stored result and wrote nothing.
    """

    run_id: RunId
    operation: str
    status: OperationStatus
    attempt: int | None
    result_hash: str | None
    result: Mapping[str, object] | None
    replayed: bool


class RunRepository(Protocol):
    """The storage port the runner depends on: short transactions over run rows and checkpoints.

    Every method takes the caller's `Scope` and filters on it inside the statement. The adapter
    owns `BEGIN IMMEDIATE` and never calls a model, search or HTTP service, which is what keeps the
    runner free of storage imports and every transaction short.

    The claim method must enforce the attempt cap and the owner budget inside the same transaction
    that takes the fence, and must record a refusal as a terminal failed state before raising the
    typed failure.
    """

    def snapshot(self, scope: Scope, run_id: RunId) -> RunSnapshot:
        """Read one run and its checkpoints inside the caller's scope.

        Args:
            scope: Authenticated owner and optional journey.
            run_id: Run to read.

        Returns:
            The decoded run.

        Raises:
            NotFoundFailure: If the run is not visible in this scope, identical for a foreign or an
                unknown identifier.
            InvalidDocumentFailure: If a stored row cannot be decoded.
        """
        ...

    def claim(self, scope: Scope, run_id: RunId, request: ClaimRequest) -> RunClaim:
        """Take the one live fence over a claimable run.

        Args:
            scope: Authenticated owner and optional journey.
            run_id: Run to claim.
            request: Holder, instant, lease, attempt cap and owner budget.

        Returns:
            The live claim, with the latest checkpoint it resumes from.

        Raises:
            NotFoundFailure: If the run is not visible in this scope.
            LeaseHeldFailure: If another holder's fence is still live; nothing was written.
            RunTerminalFailure: If the run already completed, partially completed or failed.
            AttemptsExhaustedFailure: If the attempt cap is reached; the run is now `failed`.
            OwnerBudgetFailure: If the owner budget is spent; the run is now `failed`.
            InvalidDocumentFailure: If a stored row cannot be decoded.
        """
        ...

    def renew(self, claim: RunClaim, *, now: datetime, lease_seconds: int) -> RunClaim:
        """Extend a live fence without taking a new attempt.

        Args:
            claim: The live claim to extend.
            now: Instant the renewal is decided.
            lease_seconds: New fence length, measured from `now`.

        Returns:
            The claim with its new expiry.

        Raises:
            NotFoundFailure: If the run is no longer visible.
            LeaseLapsedFailure: If the claim no longer owns a live fence; nothing was written.
            RunTerminalFailure: If the run already reached a terminal state.
        """
        ...

    def save_checkpoint(
        self,
        claim: RunClaim,
        *,
        stage: str,
        payload: Mapping[str, object],
        now: datetime,
    ) -> RunCheckpoint:
        """Append one checkpoint while the caller's fence is live.

        Args:
            claim: The live claim that owns the run.
            stage: Identifier of the step being recorded.
            payload: JSON-shaped step state, already validated as canonically encodable.
            now: Instant the checkpoint is written.

        Returns:
            The appended checkpoint with its sequence.

        Raises:
            NotFoundFailure: If the run is no longer visible.
            LeaseLapsedFailure: If the claim no longer owns a live fence; nothing was written.
            RunTerminalFailure: If the run already reached a terminal state.
        """
        ...

    def release(self, claim: RunClaim, *, now: datetime) -> None:
        """Clear the fence after a retryable failure, leaving the run resumable.

        Args:
            claim: The live claim that owns the run.
            now: Instant the release is decided; unused by a row that records no release time,
                kept so an adapter can record it if a later schema adds one.

        Raises:
            NotFoundFailure: If the run is no longer visible.
            LeaseLapsedFailure: If the claim no longer owns a live fence; nothing was written.
            RunTerminalFailure: If the run already reached a terminal state.
        """
        ...

    def fail(self, claim: RunClaim, *, error_code: ErrorCode, now: datetime) -> None:
        """End the run as failed with a closed code and clear the fence.

        Args:
            claim: The live claim that owns the run.
            error_code: Closed failure code to store; never a message.
            now: Instant the run failed.

        Raises:
            NotFoundFailure: If the run is no longer visible.
            LeaseLapsedFailure: If the claim no longer owns a live fence; nothing was written.
            RunTerminalFailure: If the run already reached a terminal state.
        """
        ...

    def complete(
        self,
        claim: RunClaim,
        *,
        result: Mapping[str, object],
        result_hash: str,
        now: datetime,
    ) -> Completion:
        """Store the validated result and end the run as complete, exactly once.

        Args:
            claim: The live claim that owns the run.
            result: The validated result document, already proven canonically encodable.
            result_hash: Content hash of `result`.
            now: Instant the run completed.

        Returns:
            The completion; `replayed` is True when the run already stored the same result and
            nothing was written.

        Raises:
            NotFoundFailure: If the run is no longer visible.
            LeaseLapsedFailure: If the claim no longer owns a live fence; nothing was written.
            ResultConflictFailure: If the run stored a different result; nothing was written.
            RunTerminalFailure: If the run already failed or partially completed.
        """
        ...

    def recoverable_runs(self, scope: Scope, *, now: datetime, limit: int) -> tuple[RunId, ...]:
        """List runs a restart may resume, in start order.

        Args:
            scope: Authenticated owner and optional journey.
            now: Instant the recovery decision is made.
            limit: Most identifiers to return.

        Returns:
            Runs that are `needs_input`, have taken at least one attempt and either hold no fence
            or hold one that has lapsed.
        """
        ...

    def owner_usage(
        self,
        owner_id: str,
        *,
        now: datetime,
        window_seconds: int,
        exclude_run_id: RunId | None = None,
    ) -> OwnerUsage:
        """Count one owner's operation runs inside a rolling window.

        Args:
            owner_id: Owner whose runs are counted.
            now: End of the window.
            window_seconds: Length of the window, at least one second.
            exclude_run_id: Run to leave out of the counters, normally the run being claimed, so a
                retry never spends a second budget slot.

        Returns:
            The counters described by `OwnerUsage`.

        Raises:
            ValueError: If the window is not positive.
        """
        ...


class RunContext:
    """What an external step may read and record while it holds one claim.

    It deliberately exposes no transaction and no raw connection: `save_checkpoint` opens its own
    short write and `renew` extends the fence, so a step that calls a model cannot hold SQLite's
    write lock around the call.
    """

    def __init__(
        self,
        *,
        claim: RunClaim,
        repository: RunRepository,
        clock: Callable[[], datetime],
        lease_seconds: int,
    ) -> None:
        """Bind the context to the claim it belongs to.

        Args:
            claim: The live claim this step works under.
            repository: Storage port the checkpoint and renewal go through.
            clock: Injected instant source; the context reads no wall clock itself.
            lease_seconds: Fence length a renewal takes.
        """
        self._claim = claim
        self._repository = repository
        self._clock = clock
        self._lease_seconds = lease_seconds

    @property
    def claim(self) -> RunClaim:
        """Return the live claim this step works under.

        Returns:
            The claim, including the scope, attempt ordinal and checkpoint it resumed from.
        """
        return self._claim

    @property
    def resumed_from(self) -> RunCheckpoint | None:
        """Return the checkpoint the previous attempt left, or `None` on a fresh run.

        Returns:
            The latest committed checkpoint, which is the state a resumed step continues from.
        """
        return self._claim.resumed_from

    def save_checkpoint(self, stage: str, payload: Mapping[str, object]) -> RunCheckpoint:
        """Append one resumable step result under the live claim.

        Args:
            stage: Identifier of the step, one lowercase identifier.
            payload: JSON-shaped step state with no source bytes, prompt text or provider echo.

        Returns:
            The appended checkpoint.

        Raises:
            ValueError: If the stage is not identifier-shaped.
            InvalidDocumentFailure: If the payload is not canonically encodable, for example
                because it holds a float or a non-JSON value.
            NotFoundFailure: If the run is no longer visible.
            LeaseLapsedFailure: If the claim no longer owns a live fence.
            RunTerminalFailure: If the run already reached a terminal state.
        """
        if STAGE_PATTERN.fullmatch(stage) is None:
            raise ValueError(INVALID_STAGE_MESSAGE)
        document = dict(payload)
        # The repository's one canonical encoder proves the document is storable before the short
        # write opens, so a checkpoint can never fail halfway through encoding inside the write.
        payload_content_hash(document)
        return self._repository.save_checkpoint(
            self._claim, stage=stage, payload=document, now=self._clock()
        )

    def renew(self) -> RunClaim:
        """Extend the fence so a long external call stays owned by this process.

        Returns:
            The claim with its new expiry. The context keeps the original claim, so the caller
            passes the renewed value to its own bookkeeping if it needs it.

        Raises:
            NotFoundFailure: If the run is no longer visible.
            LeaseLapsedFailure: If the fence lapsed before the renewal; nothing was written.
            RunTerminalFailure: If the run already reached a terminal state.
        """
        return self._repository.renew(
            self._claim, now=self._clock(), lease_seconds=self._lease_seconds
        )


#: One external step: it reads the claim and records checkpoints, and returns a validated result.
#:
#: A step raises a `RolewardError` for a documented outcome. A retryable failure on a run that has
#: attempts left releases the fence; any other failure ends the run. A non-`RolewardError` is a
#: defect: the runner propagates it without touching the run, so the fence lapses and the recovery
#: path owns the next attempt.
type RunStep = Callable[[RunContext], StrictModel | Mapping[str, object]]


class OperationRunner:
    """Claim, run, checkpoint, complete or recover one operation run at a time.

    The runner holds a repository, one bounded policy and one clock. It is stateless between
    calls, so two instances over the same repository are two processes sharing the same rows: the
    lease, not the object, is what prevents concurrent work.
    """

    def __init__(
        self,
        *,
        repository: RunRepository,
        policy: OperationPolicy,
        clock: Callable[[], datetime],
    ) -> None:
        """Bind the runner to its storage port, policy and clock.

        Args:
            repository: Storage port that owns every transaction.
            policy: Lease, attempt cap and optional owner budget.
            clock: Injected instant source. The runner reads no wall clock, so a test can advance
                time past a lease without sleeping.
        """
        self._repository = repository
        self._policy = policy
        self._clock = clock

    @property
    def policy(self) -> OperationPolicy:
        """Return the bounded policy this runner applies.

        Returns:
            The policy, safe to read and to assert against in a test.
        """
        return self._policy

    def snapshot(self, scope: Scope, run_id: RunId) -> RunSnapshot:
        """Read one run and its checkpoints without claiming it.

        Args:
            scope: Authenticated owner and optional journey.
            run_id: Run to read.

        Returns:
            The decoded run.

        Raises:
            NotFoundFailure: If the run is not visible in this scope.
        """
        return self._repository.snapshot(scope, run_id)

    def claim(self, scope: Scope, run_id: RunId, *, holder: str) -> RunClaim:
        """Take the one live fence over a claimable run.

        Args:
            scope: Authenticated owner and optional journey.
            run_id: Run to claim.
            holder: Process identity that takes the fence.

        Returns:
            The live claim, including the latest checkpoint it resumes from.

        Raises:
            NotFoundFailure: If the run is not visible in this scope.
            LeaseHeldFailure: If another holder's fence is still live.
            RunTerminalFailure: If the run already reached a terminal state.
            AttemptsExhaustedFailure: If the attempt cap is reached; the run is now `failed`.
            OwnerBudgetFailure: If the owner budget is spent; the run is now `failed`.
        """
        request = ClaimRequest(
            holder=holder,
            now=self._clock(),
            lease_seconds=self._policy.lease_seconds,
            max_attempts=self._policy.max_attempts,
            budget=self._policy.budget,
        )
        return self._repository.claim(scope, run_id, request)

    def renew(self, claim: RunClaim) -> RunClaim:
        """Extend a live fence without taking a new attempt.

        Args:
            claim: The live claim to extend.

        Returns:
            The claim with its new expiry.

        Raises:
            NotFoundFailure: If the run is no longer visible.
            LeaseLapsedFailure: If the fence lapsed before the renewal; nothing was written.
            RunTerminalFailure: If the run already reached a terminal state.
        """
        return self._repository.renew(
            claim, now=self._clock(), lease_seconds=self._policy.lease_seconds
        )

    def owner_usage(self, owner_id: str, *, window_seconds: int | None = None) -> OwnerUsage:
        """Return one owner's run counters for observability and the budget gate.

        Args:
            owner_id: Owner whose runs are counted.
            window_seconds: Window to count over. Defaults to the budget's window when a budget is
                configured, otherwise `DEFAULT_USAGE_WINDOW_SECONDS`.

        Returns:
            The counters inside the window.

        Raises:
            ValueError: If an explicitly supplied window is not positive.
        """
        if window_seconds is None:
            window_seconds = (
                self._policy.budget.window_seconds
                if self._policy.budget is not None
                else DEFAULT_USAGE_WINDOW_SECONDS
            )
        return self._repository.owner_usage(
            owner_id, now=self._clock(), window_seconds=window_seconds
        )

    def run_once(self, scope: Scope, run_id: RunId, work: RunStep, *, holder: str) -> RunResult:
        """Claim the run, do the work outside any transaction, then complete it.

        A completed run replays its stored result and writes nothing, so a retried request mints no
        attempt and duplicates no checkpoint. Otherwise the sequence is claim, work, complete, each
        a separate short transaction with no write open while `work` runs.

        Args:
            scope: Authenticated owner and optional journey.
            run_id: Run to execute.
            work: External step. It receives the live claim and its resumed checkpoint and returns
                the validated result document.
            holder: Process identity that takes the fence.

        Returns:
            The outcome: a fresh completion, or a replay of the stored result.

        Raises:
            NotFoundFailure: If the run is not visible in this scope.
            LeaseHeldFailure: If another holder's fence is still live.
            RunTerminalFailure: If a terminal run is neither complete nor replayable.
            AttemptsExhaustedFailure: If the attempt cap is reached; the run is now `failed`.
            OwnerBudgetFailure: If the owner budget is spent; the run is now `failed`.
            RolewardError: Whatever the step raised, after the run was released or failed. A
                retryable failure with attempts left leaves the run resumable; a non-retryable
                failure or the last attempt leaves it failed.
        """
        # The replay check happens before any claim: a completed run must not take an attempt,
        # rewrite a checkpoint or move its finish instant.
        snapshot = self._repository.snapshot(scope, run_id)
        if snapshot.status is OperationStatus.COMPLETE:
            stored = snapshot.checkpoint_at(RESULT_STAGE)
            return RunResult(
                run_id=snapshot.run_id,
                operation=snapshot.operation,
                status=snapshot.status,
                attempt=None,
                result_hash=snapshot.result_hash,
                result=None if stored is None else stored.payload,
                replayed=True,
            )
        claim = self.claim(scope, run_id, holder=holder)
        return self.execute(claim, work)

    def execute(self, claim: RunClaim, work: RunStep) -> RunResult:
        """Do the external work under one live claim and complete the run.

        The method is the second half of `run_once` and exists separately so a caller that already
        took a claim — a recovery pass or a caller that needed to inspect the resumed checkpoint —
        executes under exactly that fence instead of taking a second attempt.

        Args:
            claim: The live claim the work runs under.
            work: External step that records its own checkpoints and returns the validated result.

        Returns:
            The completion, with the result hash and the stored document.

        Raises:
            LeaseLapsedFailure: If the fence lapsed before the completion; nothing was written by
                the completion and the run stays recoverable.
            ResultConflictFailure: If the run already stored a different result.
            RunTerminalFailure: If the run reached a terminal state under another writer.
            RolewardError: Whatever the step raised, after the run was released or failed. A
                retryable failure with attempts left leaves the run resumable; a non-retryable
                failure or the last attempt leaves it failed.
        """
        # 1. Hand the step only the claim and its checkpoint writer; no connection and no
        #    transaction is open while the external call runs.
        context = RunContext(
            claim=claim,
            repository=self._repository,
            clock=self._clock,
            lease_seconds=self._policy.lease_seconds,
        )
        try:
            produced = work(context)
        except RolewardError as failure:
            # 2. A documented outcome releases or fails the run in its own short transaction, then
            #    the step's own failure reaches the caller unchanged.
            self._record_failure(claim, failure)
            raise
        # 3. Normalise and hash before the completion transaction opens, so an invalid result
        #    writes nothing and the stored hash is the document's own hash.
        result = _result_document(produced)
        completion = self._repository.complete(
            claim,
            result=result,
            result_hash=payload_content_hash(result),
            now=self._clock(),
        )
        return RunResult(
            run_id=claim.run_id,
            operation=claim.operation,
            status=OperationStatus.COMPLETE,
            attempt=claim.attempt,
            result_hash=completion.result_hash,
            result=result,
            replayed=completion.replayed,
        )

    def recover(
        self,
        scope: Scope,
        work_for: Callable[[RunSnapshot], RunStep],
        *,
        holder: str,
        limit: int = DEFAULT_RECOVERY_BATCH,
    ) -> tuple[RunResult, ...]:
        """Resume every run a crash left behind, in start order.

        A restart does not know which identifiers were in flight, so the repository lists them:
        `needs_input` runs that already took an attempt and whose fence is absent or lapsed. Each
        is claimed at its next attempt and resumes from its latest checkpoint.

        Args:
            scope: Authenticated owner and optional journey.
            work_for: Builds the step for one recovered run from its stored snapshot, so a caller
                can dispatch a different operation per run.
            holder: Process identity that takes each fence.
            limit: Most runs to recover in this pass, at least one.

        Returns:
            One outcome per recovered run, in start order. A run whose work raises a typed failure
            is recorded and the failure propagates: recovery is not silently partial.

        Raises:
            ValueError: If the limit is not positive.
            NotFoundFailure: If a listed run stopped being visible.
            RolewardError: Whatever a step raised, after the run's state was recorded.
        """
        if limit < 1:
            raise ValueError("a recovery pass recovers at least one run")
        # One read finds the lapsed runs; each then takes its own claim and completion transaction.
        run_ids = self._repository.recoverable_runs(scope, now=self._clock(), limit=limit)
        recovered: list[RunResult] = []
        for run_id in run_ids:
            snapshot = self._repository.snapshot(scope, run_id)
            recovered.append(self.run_once(scope, run_id, work_for(snapshot), holder=holder))
        return tuple(recovered)

    def _record_failure(self, claim: RunClaim, failure: RolewardError) -> None:
        """Record what a failed step means for the run, then let the caller raise it.

        Args:
            claim: The live claim the step held.
            failure: The typed failure the step raised.

        Notes:
            `retryable` is the step's own statement; the attempt cap is this policy's. A retryable
            failure with attempts left releases the fence so a later call resumes from the last
            checkpoint. Anything else is terminal, so a run cannot retry past the cap or retry a
            failure that repeating cannot fix.

            A `ConflictFailure` from the record write means this attempt no longer owns the run:
            another process claimed it, completed it or the fence lapsed first. The run is already
            in the state recovery reads, so the write is skipped rather than replacing the step's
            failure with a second, confusing one.
        """
        now = self._clock()
        try:
            if failure.retryable and claim.attempt < self._policy.max_attempts:
                self._repository.release(claim, now=now)
                return
            self._repository.fail(claim, error_code=failure.code, now=now)
        except ConflictFailure:
            # The fence is already gone: the row is recoverable and the step's failure is the
            # outcome the caller must see.
            return


def _result_document(produced: StrictModel | Mapping[str, object]) -> dict[str, object]:
    """Normalise a step's return value to a canonically encodable result document.

    Args:
        produced: A strict contract model or a JSON-shaped mapping.

    Returns:
        The document as a plain dictionary.

    Raises:
        InvalidDocumentFailure: If the value is not canonically encodable. The refusal happens
            before the completion transaction opens, so a bad result writes nothing.
    """
    # A contract model is dumped to JSON primitives; a caller-supplied mapping is copied so the
    # engine never keeps a reference into a step's mutable state.
    if isinstance(produced, StrictModel):
        document = produced.model_dump(mode="json")
    else:
        document = dict(produced)
    # The canonical encoder is also the validation: a float or non-JSON value is refused here,
    # before the completion transaction opens.
    payload_content_hash(document)
    return document
