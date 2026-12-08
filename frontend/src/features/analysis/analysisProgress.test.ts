/*
 * Tests of the analysis progress model: the ten behaviours INF-B01 freezes.
 *
 * Every test drives the pure transitions and asserts on the state a screen would render, never on
 * how the module reached it. Nothing here touches a DOM, a fetch, a timer or a fake clock: the two
 * time-dependent helpers take the instant they measure, or the instant the server published, as an
 * argument. The fixtures are synthetic and carry no learner text, source excerpt or result payload.
 */
import { describe, expect, it } from "vitest";
import {
  announcementFor,
  applySummary,
  currentSummary,
  deadlineForSummary,
  deadlineOf,
  elapsedLabel,
  gapAllowed,
  intentKeyOf,
  resultLoaded,
  retryAccepted,
  retryRequested,
  startAnalysis,
  statusReadFailed,
  stepRows,
} from "./analysisProgress";
import type { components } from "../../api/generated";
import type { AnalysisOperationSummary } from "./analysisProgress";
import {
  assertFixturesAreSummaries,
  jobComplete,
  jobFailed,
  jobInterrupted,
  jobQueued,
  jobRunning,
  outOfOrderPair,
  jobCompleteReusingCommittedResult,
  reviewComplete,
  reviewFailed,
  reviewNeedsInput,
  reviewQueued,
  reviewRunning,
  withRepeatedPoll,
} from "./analysisOperationFixtures";

/** Instant every start in these tests is stamped with. */
const STARTED_AT = "2026-12-07T10:00:00.000Z";

/** The instant a fixture publishes as the estimate a surface may count down to. */
const FINISHES_AT = "2026-12-07T10:01:30.000Z";

/** A run identifier no fixture names, standing in for a summary of another operation. */
const ANOTHER_RUN = "run:01a50000-0009-7000-8000-000000000001";

/** The intent key the job fixtures pin, derived from their own inputs rather than written here. */
const JOB_INTENT_KEY = intentKeyOf(jobQueued());

/**
 * Stamps one published instant onto a fixture summary.
 *
 * The shared builders deliberately publish no estimate, so a deadline test adds the one optional
 * member a calibrated deployment would send and leaves every other member of the fixture intact.
 * @param summary The fixture operation to stamp.
 * @param finishesAt The instant to publish, or null to state the member explicitly as absent.
 * @returns A summary carrying that member.
 */
function withDeadline(
  summary: AnalysisOperationSummary,
  finishesAt: string | null,
): AnalysisOperationSummary {
  return { ...summary, estimated_finish_at: finishesAt };
}

describe("analysisProgress", () => {
  it("test_local_start_reports_pending_before_any_server_summary", () => {
    // Arrange: the state a screen writes the moment the learner activates the analysis.
    const state = startAnalysis("job", JOB_INTENT_KEY, STARTED_AT);

    // Act: nothing has been read from the server yet.
    const summary = currentSummary(state);

    // Assert: the immediate feedback exists without a summary, and announces only that it started.
    expect(state).toEqual({
      kind: "local_pending",
      analysisKind: "job",
      intentKey: JOB_INTENT_KEY,
      startedAt: STARTED_AT,
      attempt: 1,
    });
    expect(summary).toBeNull();
    expect(announcementFor(state)).toBe("Starting the job advert analysis.");

    // Act: a summary of another kind of analysis arrives; it is not the operation just started.
    const foreign = applySummary(state, reviewQueued({ revision: 1 }));

    // Assert: the pending state stands, and the matching start receipt then makes it durable.
    expect(foreign).toBe(state);
    expect(applySummary(state, jobQueued({ revision: 1 }))).toMatchObject({ kind: "durable" });
  });

  it("test_queued_and_running_summaries_become_durable_and_duplicate_revisions_are_ignored", () => {
    // Arrange: the accepted start receipt for the job operation the learner started.
    const started = applySummary(startAnalysis("job", JOB_INTENT_KEY, STARTED_AT), jobQueued());
    const polled = withRepeatedPoll();

    // Act: the first answer for a later revision, then the same revision read again.
    const running = applySummary(started, polled.first);
    const repeated = applySummary(running, polled.second);

    // Assert: both in-flight states are durable, and the repeat is not a transition.
    expect(started).toMatchObject({ kind: "durable", summary: { state: "queued" } });
    expect(running).toMatchObject({ kind: "durable", summary: { state: "running" } });
    expect(repeated).toBe(running);
    expect(currentSummary(repeated)?.revision).toBe(6);
    expect(stepRows(polled.first)).toEqual([
      {
        stage: "job",
        step: {
          schema_version: 1,
          state: "running",
          phase: "requesting_model",
          run_id: expect.any(String),
        },
      },
    ]);
  });

  it("test_an_older_revision_cannot_overwrite_a_newer_one", () => {
    // Arrange: the newer of two summaries the same run published, already applied.
    const pair = outOfOrderPair();
    const state = applySummary(startAnalysis("review", "review", STARTED_AT), pair.newer);

    // Act: the delayed answer for the older revision arrives after it.
    const late = applySummary(state, pair.older);

    // Assert: the newer revision stands, whatever order the answers arrived in.
    expect(currentSummary(state)?.revision).toBe(5);
    expect(late).toBe(state);
    expect(currentSummary(late)?.revision).toBe(5);

    // A summary of a different run is foreign at any revision, so it changes nothing either.
    const foreign = applySummary(state, jobQueued({ revision: 99 }));
    expect(foreign).toBe(state);
  });

  it("test_a_complete_summary_loads_the_result_before_it_is_ready", () => {
    // Arrange: a summary whose result was committed and can be read from the detail route, and a
    // second one that reused an earlier committed result instead of producing a new one.
    const complete = jobComplete();
    const reused = jobCompleteReusingCommittedResult();
    const expectedResultId = complete.result_run_id;

    // Act: the complete summary is applied, before any result read has happened.
    const loading = applySummary(startAnalysis("job", JOB_INTENT_KEY, STARTED_AT), complete);
    expect(loading.kind).toBe("result_loading");

    // Assert: complete is only a result read away from ready, never ready by itself.
    expect(announcementFor(loading)).toContain("reading its saved result");

    // Act: a read that returned another run's document, then the one the summary named.
    const mismatched = resultLoaded(loading, "run:01a50000-0004-7000-8000-00000000000f");
    const ready = resultLoaded(loading, expectedResultId as string);

    // Assert: the mismatch changes nothing, and the match is what produces ready.
    expect(mismatched).toBe(loading);
    expect(ready).toMatchObject({ kind: "ready", resultRunId: expectedResultId });
    expect(expectedResultId).not.toBeNull();

    // A reused result is read from its own earlier run, named only by the opaque identifier, and
    // the operation's own run identifier is not that result.
    const reusedLoading = applySummary(startAnalysis("job", JOB_INTENT_KEY, STARTED_AT), reused);
    expect(reused.steps.job?.run_id).toBe(reused.result_run_id);
    expect(resultLoaded(reusedLoading, String(reused.result_run_id))).toMatchObject({
      kind: "ready",
    });
    expect(resultLoaded(reusedLoading, reused.run_id)).toBe(reusedLoading);

    // A summary that names no separate result expects its own run identifier to be read back.
    const sameRun = applySummary(startAnalysis("job", JOB_INTENT_KEY, STARTED_AT), {
      ...complete,
      result_run_id: null,
    });
    expect(resultLoaded(sameRun, "run:01a50000-0004-7000-8000-00000000000f")).toBe(sameRun);
    expect(resultLoaded(sameRun, complete.run_id)).toMatchObject({
      kind: "ready",
      resultRunId: complete.run_id,
    });
  });

  it("test_partial_and_needs_input_are_terminal_and_never_offer_a_gap", () => {
    // Arrange: a review whose experience stage came back partial and whose gap stage was skipped.
    const partial = reviewRunning(
      { job: "complete", candidate: "partial", gaps: "skipped" },
      { state: "partial" },
    );
    const needsInput = reviewNeedsInput();

    // Act: each summary is applied to a started review.
    const partialState = applySummary(startAnalysis("review", "review", STARTED_AT), partial);
    const needsInputState = applySummary(startAnalysis("review", "review", STARTED_AT), needsInput);

    // Assert: both are terminal with their own outcome, and neither authorises a gap start.
    expect(partialState).toMatchObject({ kind: "terminal", outcome: "partial", retryable: false });
    expect(needsInputState).toMatchObject({
      kind: "terminal",
      outcome: "needs_input",
      retryable: true,
    });
    expect(currentSummary(needsInputState)?.steps.candidate?.state).toBe("partial");
    expect(currentSummary(needsInputState)?.steps.gaps?.state).toBe("skipped");
    expect(gapAllowed(partial)).toBe(false);
    expect(gapAllowed(needsInput)).toBe(false);

    // A failed or interrupted operation, and a review with a still-running stage, offer none either.
    expect(gapAllowed(jobFailed("PROVIDER_UNAVAILABLE"))).toBe(false);
    expect(gapAllowed(jobInterrupted())).toBe(false);
    expect(
      applySummary(
        startAnalysis("review", "review", STARTED_AT),
        reviewFailed("INVALID_DOCUMENT"),
      ),
    ).toMatchObject({ kind: "terminal", outcome: "failed", retryable: true });
    expect(
      gapAllowed(
        reviewRunning({ job: "complete", candidate: "running", gaps: "pending" }, { revision: 2 }),
      ),
    ).toBe(false);

    // Only two committed results allow it: the fixture that reports both complete does.
    expect(gapAllowed(reviewComplete())).toBe(true);
    expect(announcementFor(partialState)).toContain("not complete");
  });

  it("test_a_status_read_failure_reconnects_without_failing_the_operation", () => {
    // Arrange: a running job operation whose last summary was read successfully.
    const lastRead = jobRunning("validating");
    const running = applySummary(startAnalysis("job", JOB_INTENT_KEY, STARTED_AT), lastRead);

    // Act: the next status read fails, and the server says the same read may succeed later.
    const failed = statusReadFailed(running, { code: "INTERNAL", retryable: true });

    // Assert: the operation is not failed, the last summary is kept and the failure is announced.
    expect(failed).toMatchObject({
      kind: "reconnecting",
      failure: { code: "INTERNAL", retryable: true },
      attempt: 1,
    });
    expect(failed.kind).not.toBe("terminal");
    expect(currentSummary(failed)).toEqual(lastRead);
    expect(announcementFor(failed)).toContain("reconnecting");

    // Act: the reread returns the same revision, which proves the connection works again.
    const reread = applySummary(failed, lastRead);

    // Assert: the state is durable again rather than stuck in reconnection.
    expect(reread).toMatchObject({ kind: "durable" });

    // A failure before any summary was read still reports a reconnection, with nothing attached.
    const unattached = statusReadFailed(startAnalysis("job", JOB_INTENT_KEY, STARTED_AT), {
      code: null,
      retryable: true,
    });
    expect(unattached).toMatchObject({ kind: "reconnecting", summary: null });
  });

  it("test_a_late_poll_cannot_unready_a_rendered_result", () => {
    // Arrange: a result that was read and matched, so the screen has something to show.
    const ready = resultLoaded(
      applySummary(startAnalysis("job", JOB_INTENT_KEY, STARTED_AT), jobComplete()),
      "run:01a50000-0003-7000-8000-000000000001",
    );
    expect(ready.kind).toBe("ready");

    // Act: a late poll fails, then a newer and a terminal summary arrive afterwards.
    const failed = statusReadFailed(ready, { code: "INTERNAL", retryable: true });
    const newer = applySummary(ready, jobFailed("PROVIDER_UNAVAILABLE", { revision: 9 }));
    const older = applySummary(ready, jobQueued({ revision: 1 }));

    // Assert: the rendered result stands against all three, keeping its own summary.
    expect(failed).toBe(ready);
    expect(newer).toBe(ready);
    expect(older).toBe(ready);
    expect(ready).toMatchObject({
      kind: "ready",
      resultRunId: "run:01a50000-0003-7000-8000-000000000001",
    });
  });

  it("test_retry_is_explicit_and_preserves_the_intent", () => {
    // Arrange: a terminal outcome the server marked retryable, and one it did not.
    const retryable = applySummary(
      startAnalysis("job", JOB_INTENT_KEY, STARTED_AT),
      jobFailed("PROVIDER_UNAVAILABLE"),
    );
    const decidedPartial = applySummary(
      startAnalysis("review", "review", STARTED_AT),
      reviewRunning(
        { job: "complete", candidate: "partial", gaps: "skipped" },
        { state: "partial" },
      ),
    );
    const running = applySummary(
      startAnalysis("job", JOB_INTENT_KEY, STARTED_AT),
      jobRunning("requesting_model"),
    );

    // Act: a retry is requested from each of the three.
    const retried = retryRequested(retryable, "2026-12-07T10:05:00.000Z");
    const refusedOutcome = retryRequested(decidedPartial, "2026-12-07T10:05:00.000Z");
    const refusedInFlight = retryRequested(running, "2026-12-07T10:05:00.000Z");

    // Assert: only the retryable terminal outcome offers one, and it keeps the same intent.
    expect(retried).toMatchObject({
      kind: "local_pending",
      analysisKind: "job",
      intentKey: JOB_INTENT_KEY,
      startedAt: "2026-12-07T10:05:00.000Z",
      attempt: 2,
    });
    expect(refusedOutcome).toBe(decidedPartial);
    expect(refusedInFlight).toBe(running);

    // Act: the server accepts the retry with a fresh queued summary for the same intent.
    const accepted = retryAccepted(retried, {
      ...jobQueued({ revision: 1 }),
      run_id: "run:01a50000-0005-7000-8000-000000000001",
    });

    // Assert: the new attempt is durable, and a summary that already reports an outcome is not
    // accepted as a start receipt.
    expect(accepted).toMatchObject({
      kind: "durable",
      summary: { run_id: "run:01a50000-0005-7000-8000-000000000001", state: "queued" },
    });
    expect(retryAccepted(retried, jobComplete())).toBe(retried);

    // A retry accepted twice more reaches the third attempt, and a read failure keeps that number.
    const thirdAttempt = statusReadFailed(
      applySummary(
        startAnalysis("job", JOB_INTENT_KEY, STARTED_AT, 3),
        jobRunning("requesting_model"),
      ),
      { code: "INTERNAL", retryable: true },
    );
    expect(thirdAttempt).toMatchObject({ kind: "reconnecting", attempt: 3 });
    const fromReconnection = retryRequested(thirdAttempt, "2026-12-07T10:10:00.000Z");
    expect(fromReconnection).toMatchObject({ kind: "local_pending", attempt: 4 });

    // A reconnection that never read a summary has no intent to re-ask.
    const unattached = statusReadFailed(startAnalysis("job", JOB_INTENT_KEY, STARTED_AT), {
      code: "INTERNAL",
      retryable: true,
    });
    expect(retryRequested(unattached, "2026-12-07T10:10:00.000Z")).toBe(unattached);
  });

  it("test_skipped_phases_are_not_announced_as_completed_and_repeated_polls_do_not_repeat", () => {
    // Arrange: a review whose advert stage is running, whose experience stage committed, and whose
    // gap stage the server published as skipped.
    const state = applySummary(
      startAnalysis("review", "review", STARTED_AT),
      reviewRunning(
        { job: "running", candidate: "complete", gaps: "skipped" },
        { revision: 3, phase: "validating" },
      ),
    );

    // Act: the milestone sentence and every step row the summary published.
    const sentence = announcementFor(state);

    // Assert: only the recorded phase is announced; a skipped stage is never described as finished.
    expect(sentence).toBe("The job advert analysis is checking the answer.");
    expect(sentence).not.toMatch(/complete|finished|ready|%/i);
    const published = currentSummary(state) ?? reviewQueued();
    expect(stepRows(published).map((row) => row.stage)).toEqual(["job", "candidate", "gaps"]);
    expect(stepRows(published).map((row) => row.step.state)).toEqual([
      "running",
      "complete",
      "skipped",
    ]);

    // Act: the same revision is polled again, then the next phase is recorded.
    const steps = { job: "running", candidate: "complete", gaps: "skipped" } as const;
    const repeated = applySummary(
      state,
      reviewRunning(steps, { revision: 3, phase: "validating" }),
    );
    const advanced = applySummary(
      state,
      reviewRunning(steps, { revision: 4, phase: "committing" }),
    );

    // Assert: the repeat is not a transition and re-announces nothing, and a real phase change does.
    expect(repeated).toBe(state);
    expect(announcementFor(repeated, sentence)).toBeNull();
    expect(announcementFor(advanced, sentence)).toBe(
      "The job advert analysis is recording the result.",
    );

    // A reconnection announces one sentence however many reads fail in a row.
    const reconnecting = statusReadFailed(advanced, { code: "INTERNAL", retryable: true });
    const repeatedFailure = statusReadFailed(reconnecting, { code: "INTERNAL", retryable: true });
    expect(announcementFor(repeatedFailure, announcementFor(reconnecting))).toBeNull();
  });

  it("test_elapsed_time_is_coarse_and_never_a_percentage", () => {
    // Arrange: one start instant and the coarse labels a reader may be shown for it.
    const start = STARTED_AT;
    const cases: readonly { readonly now: string; readonly label: string }[] = [
      { now: start, label: "Working for less than a minute" },
      { now: "2026-12-07T10:00:59.000Z", label: "Working for less than a minute" },
      { now: "2026-12-07T10:01:20.000Z", label: "Working for 1m 20s" },
      { now: "2026-12-07T11:05:30.000Z", label: "Working for 1h 5m" },
      // A clock that reads earlier than the start is clamped, never negative.
      { now: "2026-12-07T09:59:00.000Z", label: "Working for less than a minute" },
    ];

    // Act and assert: each case is the exact label, and no label states a proportion or an estimate.
    for (const { now, label } of cases) {
      const elapsed = elapsedLabel(start, new Date(now));
      expect({ now, elapsed }).toEqual({ now, elapsed: label });
      expect(elapsed).not.toMatch(/%|percent|about|remaining|eta/i);
    }

    // A start that cannot be parsed is reported as the shortest label rather than as an error.
    expect(elapsedLabel("not-a-timestamp", new Date(start))).toBe("Working for less than a minute");
  });

  it("test_the_summary_and_step_types_match_the_generated_contract", () => {
    // Arrange: the summary a committed operation publishes, built by the shared fixtures.
    const summary = jobComplete();

    // Act: the model's summary is the generated operation document, member for member, which is
    // proved at type level by this assignment; the stage map is the only member narrowed.
    const document: components["schemas"]["AnalysisOperationDocument"] = summary;
    const step = summary.steps.job;
    if (step === undefined) {
      throw new Error("the complete job fixture published no advert step");
    }

    // Assert: the step is the generated step document too, and every documented member survives.
    const generatedStep: components["schemas"]["AnalysisOperationStep"] = step;
    expect(document.steps.job).toEqual(generatedStep);
    expect(generatedStep).toEqual({
      schema_version: 1,
      state: "complete",
      phase: "ready",
      run_id: expect.any(String),
    });
    expect(document.inputs).toEqual([
      { schema_version: 1, source_id: expect.any(String), version: 2 },
    ]);
    expect(document.result_run_id).toBe(summary.result_run_id);
  });
});

describe("the analysis deadline", () => {
  it("test_a_durable_summary_publishes_one_parsed_absolute_instant", () => {
    // Arrange: a running advert operation whose deployment calibrated a finish estimate.
    const summary = withDeadline(jobRunning("requesting_model", { revision: 6 }), FINISHES_AT);

    // Act: the deadline of the durable state that summary produced.
    const deadline = deadlineOf(
      applySummary(startAnalysis("job", JOB_INTENT_KEY, STARTED_AT), summary),
    );

    // Assert: one instant, parsed once, naming the run it belongs to and counting down.
    expect(deadline).toEqual({
      kind: "estimated",
      runId: summary.run_id,
      finishesAt: FINISHES_AT,
      finishMs: Date.parse(FINISHES_AT),
      presentation: "counting",
    });

    // Assert: the parse is the whole arithmetic, so nothing here is a proportion or a delta.
    expect(Object.keys(deadline).sort()).toEqual([
      "finishMs",
      "finishesAt",
      "kind",
      "presentation",
      "runId",
    ]);
  });

  it("test_a_start_without_a_server_summary_shows_no_estimate", () => {
    // Arrange: the state a screen writes the moment the learner activates the analysis.
    const pending = startAnalysis("job", JOB_INTENT_KEY, STARTED_AT);

    // Assert: there is no server summary yet, so there is nothing to count down to.
    expect(deadlineOf(pending)).toEqual({ kind: "none", reason: "no_server_estimate" });

    // Act: the accepted start receipt reports the operation as queued, with no estimate.
    const queued = applySummary(pending, jobQueued({ revision: 1 }));

    // Assert: a summary that published no member invents no instant either.
    expect(deadlineOf(queued)).toEqual({ kind: "none", reason: "no_server_estimate" });
    expect(deadlineOf(applySummary(pending, withDeadline(jobQueued(), null)))).toEqual({
      kind: "none",
      reason: "no_server_estimate",
    });
  });

  it("test_a_malformed_instant_is_not_a_deadline", () => {
    // Arrange: three member values the server should never publish but a client must survive.
    const pending = startAnalysis("job", JOB_INTENT_KEY, STARTED_AT);
    const malformed: readonly string[] = ["", "not-an-instant", "2026-13-45T00:00:00Z"];

    // Act and assert: each is refused as a date rather than shown as an estimate.
    for (const published of malformed) {
      const state = applySummary(pending, withDeadline(jobRunning("validating"), published));
      expect({ published, deadline: deadlineOf(state) }).toEqual({
        published,
        deadline: { kind: "none", reason: "invalid_timestamp" },
      });
    }
  });

  it("test_a_reconnection_pauses_the_estimate_and_keeps_the_last_stage", () => {
    // Arrange: a running operation whose estimate was read successfully.
    const summary = withDeadline(jobRunning("validating"), FINISHES_AT);
    const running = applySummary(startAnalysis("job", JOB_INTENT_KEY, STARTED_AT), summary);

    // Act: the next status read fails, and the caller keeps the last summary.
    const paused = statusReadFailed(running, { code: "INTERNAL", retryable: true });
    const deadline = deadlineOf(paused);

    // Assert: the same instant is kept but paused, and the last stage is still known.
    expect(deadline).toMatchObject({
      kind: "estimated",
      finishesAt: FINISHES_AT,
      finishMs: Date.parse(FINISHES_AT),
      presentation: "paused",
    });
    expect(currentSummary(paused)?.steps.job?.state).toBe("running");

    // A reconnection that never read a summary has no instant to keep or pause.
    const unattached = statusReadFailed(startAnalysis("job", JOB_INTENT_KEY, STARTED_AT), {
      code: null,
      retryable: true,
    });
    expect(deadlineOf(unattached)).toEqual({ kind: "none", reason: "no_server_estimate" });
  });

  it("test_a_decided_or_handing_over_operation_has_no_countdown", () => {
    // Arrange: one started operation, and the three states that stop counting down.
    const pending = startAnalysis("job", JOB_INTENT_KEY, STARTED_AT);
    const complete = jobComplete();

    // Act: the result is committed, read back, and matched to the summary's own identifier.
    const loading = applySummary(pending, withDeadline(complete, FINISHES_AT));
    const ready = resultLoaded(loading, String(complete.result_run_id));
    const terminal = applySummary(
      pending,
      withDeadline(jobFailed("PROVIDER_UNAVAILABLE"), FINISHES_AT),
    );

    // Assert: reading the result and showing it are both past the handoff, so neither counts down,
    // and a decided outcome has nothing left to estimate however the server stamped it.
    expect(loading.kind).toBe("result_loading");
    expect(ready.kind).toBe("ready");
    expect(deadlineOf(loading)).toEqual({ kind: "none", reason: "not_active" });
    expect(deadlineOf(ready)).toEqual({ kind: "none", reason: "not_active" });
    expect(deadlineOf(terminal)).toEqual({ kind: "none", reason: "not_active" });
  });

  it("test_a_foreign_older_or_decided_summary_cannot_change_the_deadline", () => {
    // Arrange: a running operation whose deadline was already accepted and shown.
    const running = applySummary(
      startAnalysis("job", JOB_INTENT_KEY, STARTED_AT),
      withDeadline(jobRunning("requesting_model", { revision: 6 }), FINISHES_AT),
    );
    const accepted = deadlineOf(running);
    expect(accepted.kind).toBe("estimated");

    // Act: another run's summary arrives with an instant of its own.
    const foreign = applySummary(
      running,
      withDeadline(
        { ...jobRunning("validating", { revision: 7 }), run_id: ANOTHER_RUN },
        "2026-12-07T10:02:00.000Z",
      ),
    );

    // Assert: the foreign document is ignored, so the shown instant is unchanged.
    expect(foreign).toBe(running);
    expect(deadlineOf(foreign)).toEqual(accepted);

    // Act: a delayed answer for an earlier revision carries a different instant.
    const older = applySummary(
      running,
      withDeadline(jobRunning("loading_inputs", { revision: 2 }), "2026-12-07T10:09:00.000Z"),
    );

    // Assert: the older revision is ignored too, so the deadline cannot move backwards either.
    expect(older).toBe(running);
    expect(deadlineOf(older)).toEqual(accepted);

    // Act: the operation decides, and its summary happens to publish one last instant.
    const ended = applySummary(
      running,
      withDeadline(jobFailed("PROVIDER_UNAVAILABLE", { revision: 9 }), FINISHES_AT),
    );

    // Assert: the countdown stops with the operation rather than outliving it.
    expect(ended).toMatchObject({ kind: "terminal", outcome: "failed" });
    expect(deadlineOf(ended)).toEqual({ kind: "none", reason: "not_active" });
  });

  it("test_the_deadline_is_read_from_the_document_rather_than_counted_down", () => {
    // Arrange: one durable attempt that published one absolute instant.
    const summary = withDeadline(jobRunning("requesting_model", { revision: 4 }), FINISHES_AT);
    const state = applySummary(startAnalysis("job", JOB_INTENT_KEY, STARTED_AT), summary);

    // Act: the same state is read twice, and the same revision is polled again.
    const first = deadlineOf(state);
    const second = deadlineOf(state);
    const repeated = applySummary(state, withDeadline(jobRunning("requesting_model", { revision: 4 }), FINISHES_AT));

    // Assert: nothing accumulates, so a reload reads the same remaining time as an open page, and a
    // repeat poll is not a transition.
    expect(second).toEqual(first);
    expect(repeated).toBe(state);
    expect(first.kind === "estimated" ? first.finishMs : null).toBe(Date.parse(FINISHES_AT));
  });

  it("test_the_surface_refuses_a_deadline_for_another_run_or_an_ended_operation", () => {
    // Arrange: a running operation and the deadline a caller derived from it.
    const summary = withDeadline(jobRunning("requesting_model"), FINISHES_AT);
    const deadline = deadlineOf(applySummary(startAnalysis("job", JOB_INTENT_KEY, STARTED_AT), summary));

    // Assert: beside its own running summary it is the one countdown to render.
    expect(deadlineForSummary(deadline, summary)).toEqual({
      finishesAt: FINISHES_AT,
      presentation: "counting",
    });

    // Assert: a summary for another run, and a summary that ended, refuse it rather than show it.
    expect(deadlineForSummary(deadline, { ...summary, run_id: ANOTHER_RUN })).toBeNull();
    expect(deadlineForSummary(deadline, jobComplete())).toBeNull();
    expect(deadlineForSummary(deadline, jobFailed("PROVIDER_UNAVAILABLE"))).toBeNull();
    expect(deadlineForSummary({ kind: "none", reason: "not_active" }, summary)).toBeNull();

    // The paused presentation survives the gate, because the last summary is still active.
    const paused = statusReadFailed(
      applySummary(startAnalysis("job", JOB_INTENT_KEY, STARTED_AT), summary),
      { code: "INTERNAL", retryable: true },
    );
    expect(deadlineForSummary(deadlineOf(paused), summary)).toEqual({
      finishesAt: FINISHES_AT,
      presentation: "paused",
    });
  });
});

describe("analysisOperationFixtures", () => {
  it("builds only summaries the frozen contract accepts, with no result payload", () => {
    // Act: every builder runs once through the type-level check.
    const fixtures = assertFixturesAreSummaries();

    // Assert: each is a schema-versioned summary of the frozen shape and nothing more.
    expect(fixtures.length).toBeGreaterThan(0);
    for (const fixture of fixtures) {
      expect(fixture.schema_version).toBe(1);
      expect(fixture.revision).toBeGreaterThanOrEqual(1);
      expect(builderMembers(fixture)).toEqual([
        "error_code",
        "inputs",
        "kind",
        "result_run_id",
        "retryable",
        "revision",
        "run_id",
        "schema_version",
        "state",
        "steps",
        "updated_at",
      ]);
    }
  });
});

/**
 * Lists one fixture's own member names in a stable order.
 * @param fixture A fixture summary.
 * @returns The sorted member names, so an invented payload field fails the assertion.
 */
function builderMembers(fixture: AnalysisOperationSummary): readonly string[] {
  return Object.keys(fixture).sort();
}
