/*
 * Tests of the reconnecting analysis status client: the eleven behaviours INF-B02 freezes.
 *
 * Every test drives the client through its public surface and asserts on what the caller and its
 * handlers observed — the requests sent, the summaries delivered, the failures reported and the
 * closed outcome — never on how the instance reached them. The transport is an injected `fetch` and
 * every wait is an injected `sleep` that resolves at once and records its delays, so nothing here
 * schedules a timer, reaches a network, touches a DOM or reads a real clock. The summaries are the
 * synthetic B01 fixtures, which carry no learner text, source excerpt or result payload.
 */
import { describe, expect, it } from "vitest";
import { ApiError } from "../../api/client";
import type { components } from "../../api/generated";
import { failureBody, jsonResponse, successBody } from "../../test/apiStubs";
import { AnalysisOperationClient } from "./analysisOperationClient";
import type { PollHandlers } from "./analysisOperationClient";
import {
  jobComplete,
  jobFailed,
  jobQueued,
  jobRunning,
  reviewQueued,
  withRepeatedPoll,
} from "./analysisOperationFixtures";
import type { AnalysisOperationSummary, StatusReadFailure } from "./analysisProgress";

/** Journey every request in these tests is scoped to. */
const JOURNEY_ID = "journey:01a50000-0000-7000-8000-0000000000ff";

/** Synthetic session token the client echoes in `X-CSRF-Token`; never a real credential. */
const CSRF_TOKEN = "csrf-synthetic-token";

/** Synthetic replay key the caller supplies for one activation. */
const START_KEY = "key-synthetic-start";

/** Synthetic replay key a retry action mints; distinct from the start's key on purpose. */
const RETRY_KEY = "key-synthetic-retry";

/** The saved advert the job fixtures pin, used as the start intent's source. */
const JOB_SOURCE_ID = "source:01a50000-0000-7000-8000-000000000001";

/** A saved experience, used as the review intent's candidate source. */
const CANDIDATE_SOURCE_ID = "source:01a50000-0000-7000-8000-000000000002";

/** Result identifier the fake result read returns; opaque, exactly as a detail route names one. */
const RESULT_ID = "run:01a50000-0003-7000-8000-0000000000ff";

/** Collection path of this journey's operations. */
const COLLECTION = `/api/v1/journeys/${encodeURIComponent(JOURNEY_ID)}/analysis-operations`;

/**
 * Builds the versioned path of one operation's status summary.
 * @param runId Operation to read.
 * @returns The concrete path the request is sent to.
 */
function statusPath(runId: string): string {
  return `${COLLECTION}/${encodeURIComponent(runId)}`;
}

/**
 * Builds the versioned path of one operation's explicit retry.
 * @param runId Operation to retry.
 * @returns The concrete path the request is sent to.
 */
function retryPath(runId: string): string {
  return `${statusPath(runId)}/retry`;
}

/** One request a test's transport received, as the assertions need to read it. */
type SentRequest = {
  /** Path the client requested, including the `/api/v1` prefix. */
  readonly url: string;
  /** Upper-case HTTP method. */
  readonly method: string;
  /** Parsed JSON body, or undefined when the request carried none. */
  readonly body: unknown;
  /** Headers the client sent, readable case-insensitively. */
  readonly headers: Headers;
};

/**
 * One scripted answer.
 *
 * A response is built per request rather than shared, because a `Response` body may be read once and
 * a test that scripts one answer for a path read twice would otherwise fail on the reuse instead of
 * on the client's behaviour.
 */
type Answer =
  | { readonly respond: () => Response }
  | { readonly reject: Error }
  | { readonly pending: Promise<Response> };

/**
 * Builds an answer that returns one success envelope carrying a summary.
 * @param status HTTP status the route answers with.
 * @param summary The summary body the envelope carries.
 * @returns The scripted answer.
 */
function answersWith(status: number, summary: AnalysisOperationSummary): Answer {
  return { respond: () => jsonResponse(status, successBody(summary)) };
}

/**
 * Builds an answer that returns the documented failure envelope for one error code.
 * @param status HTTP status the route answers with.
 * @param code Closed error code the server publishes.
 * @param options Retryable flag for the failure.
 * @returns The scripted answer.
 */
function failsWith(
  status: number,
  code: Parameters<typeof failureBody>[0],
  options: { retryable?: boolean } = {},
): Answer {
  return {
    respond: () =>
      jsonResponse(status, failureBody(code, "The request could not be completed.", options)),
  };
}

/** What one scripted transport recorded, and how the client sent through it. */
type ScriptedTransport = {
  /** The fetch implementation the client is built with. */
  readonly fetchImpl: typeof fetch;
  /** Every request the client sent, in order. */
  readonly sent: readonly SentRequest[];
  /** How many requests were sent, including one still waiting for its answer. */
  readonly count: () => number;
};

/**
 * Builds a transport that answers each path from a queue of scripted answers.
 *
 * A queue is consumed one answer per request and its last answer is reused, so a path read more
 * times than it was scripted does not fail on a missing entry. A path with no queue at all rejects
 * like a dropped connection, which proves the client asked for nothing the test did not expect.
 * @param answers One answer queue per requested path, each consumed in request order.
 * @returns The transport and the requests it recorded.
 */
function scriptedTransport(answers: ReadonlyMap<string, readonly Answer[]>): ScriptedTransport {
  const sent: SentRequest[] = [];
  const consumed = new Map<string, number>();
  const fetchImpl: typeof fetch = (input, init) => {
    const url = String(input);
    const rawBody = init?.body;
    sent.push({
      url,
      method: (init?.method ?? "GET").toUpperCase(),
      body: typeof rawBody === "string" ? (JSON.parse(rawBody) as unknown) : undefined,
      headers: new Headers(init?.headers),
    });
    const queue = answers.get(url);
    const index = consumed.get(url) ?? 0;
    if (queue !== undefined) {
      consumed.set(url, index + 1);
    }
    const answer = queue?.[index] ?? queue?.[queue.length - 1];
    if (answer === undefined) {
      return Promise.reject(new Error(`unexpected request ${url}`));
    }
    if ("reject" in answer) {
      return Promise.reject(answer.reject);
    }
    return "respond" in answer ? Promise.resolve(answer.respond()) : answer.pending;
  };
  return { fetchImpl, sent, count: () => sent.length };
}

/** One recording wait: the delay it was asked for and the promise it resolved with. */
type SleepSpy = {
  /** Wait injected into the client; resolves at once and records the delay it was asked for. */
  readonly sleep: (ms: number, signal: AbortSignal) => Promise<void>;
  /** The delays, in milliseconds, the client asked for, in order. */
  readonly delays: readonly number[];
};

/**
 * Builds a wait that resolves immediately and records every delay it was asked for.
 * @returns The injectable wait and the delays it recorded.
 */
function recordingSleep(): SleepSpy {
  const delays: number[] = [];
  return {
    sleep: (ms: number) => {
      delays.push(ms);
      return Promise.resolve();
    },
    delays,
  };
}

/** Everything one poll reported to its handlers, as the assertions read it. */
type PollReport = {
  /** Summaries delivered to `onSummary`, in order. */
  readonly summaries: AnalysisOperationSummary[];
  /** Failures reported to `onStatusFailure`, each with the attempt number it carried. */
  readonly failures: { failure: StatusReadFailure; attempt: number }[];
  /** How many times the result read was called. */
  readonly counts: { resultReads: number };
  /** Terminal summaries reported to `onRetryableTerminal`, in order. */
  readonly retryableTerminals: AnalysisOperationSummary[];
};

/**
 * Builds the handlers one poll reports through, recording everything they were given.
 * @param options Identifier to return from the result read, or the error it reports instead.
 * @returns The handlers and the report they filled in.
 */
function recordingHandlers(
  options: { resultId?: string; resultError?: Error } = {},
): { handlers: PollHandlers; report: PollReport } {
  const report: PollReport = {
    summaries: [],
    failures: [],
    counts: { resultReads: 0 },
    retryableTerminals: [],
  };
  const handlers: PollHandlers = {
    onSummary: (summary) => {
      report.summaries.push(summary);
    },
    onStatusFailure: (failure, attempt) => {
      report.failures.push({ failure, attempt });
    },
    readResult: () => {
      report.counts.resultReads += 1;
      return options.resultError === undefined
        ? Promise.resolve(options.resultId ?? RESULT_ID)
        : Promise.reject(options.resultError);
    },
    onRetryableTerminal: (summary) => {
      report.retryableTerminals.push(summary);
    },
  };
  return { handlers, report };
}

/**
 * Builds one client for the shared journey and token.
 * @param transport The scripted transport to send through.
 * @param sleep The recording wait, when the test asserts on backoff.
 * @param backoffMs A shorter schedule, when the test states its own budget.
 * @returns The client under test.
 */
function clientFor(
  transport: ScriptedTransport,
  sleep?: SleepSpy,
  backoffMs?: readonly number[],
): AnalysisOperationClient {
  return new AnalysisOperationClient({
    journeyId: JOURNEY_ID,
    csrfToken: CSRF_TOKEN,
    fetchImpl: transport.fetchImpl,
    ...(sleep === undefined ? {} : { sleep: sleep.sleep }),
    ...(backoffMs === undefined ? {} : { backoffMs }),
  });
}

/**
 * Builds a signal that is never aborted, as a mounted screen's signal is until it unmounts.
 * @returns An unaborted signal.
 */
function liveSignal(): AbortSignal {
  return new AbortController().signal;
}

describe("analysisOperationClient", () => {
  it("test_start_sends_the_intent_csrf_and_idempotency_key_once", async () => {
    // Arrange: a queued job receipt and a queued review receipt on the collection route.
    const job = jobQueued();
    const review = reviewQueued();
    const transport = scriptedTransport(
      new Map([[COLLECTION, [answersWith(202, job), answersWith(202, review)]]]),
    );
    const client = clientFor(transport);

    // Act: the learner activates the job analysis and then the review analysis.
    const started = await client.start(
      { kind: "job", sourceId: JOB_SOURCE_ID },
      START_KEY,
      liveSignal(),
    );
    const startedReview = await client.start(
      { kind: "review", jobSourceId: JOB_SOURCE_ID, candidateSourceId: CANDIDATE_SOURCE_ID },
      START_KEY,
      liveSignal(),
    );

    // Assert: one POST per activation, each with the frozen body of its kind and both credentials.
    expect(transport.sent).toHaveLength(2);
    const [jobRequest, reviewRequest] = transport.sent;
    expect(jobRequest?.method).toBe("POST");
    expect(jobRequest?.url).toBe(COLLECTION);
    expect(jobRequest?.body).toEqual({
      schema_version: 1,
      kind: "job",
      source_id: JOB_SOURCE_ID,
    });
    expect(reviewRequest?.body).toEqual({
      schema_version: 1,
      kind: "review",
      job_source_id: JOB_SOURCE_ID,
      candidate_source_id: CANDIDATE_SOURCE_ID,
    });
    for (const request of transport.sent) {
      expect(request.headers.get("X-CSRF-Token")).toBe(CSRF_TOKEN);
      expect(request.headers.get("Idempotency-Key")).toBe(START_KEY);
      expect(request.headers.get("Content-Type")).toBe("application/json");
    }
    expect(started).toEqual(job);
    expect(startedReview).toEqual(review);
  });

  it("test_repeated_activation_reuses_the_in_flight_start_and_key", async () => {
    // Arrange: a start whose first answer the test releases only after both activations were made,
    // so a second request could not have settled before the assertion on it.
    let release: (response: Response) => void = () => undefined;
    const pending = new Promise<Response>((resolve) => {
      release = resolve;
    });
    const queued = jobQueued();
    const transport = scriptedTransport(
      new Map([[COLLECTION, [{ pending }, answersWith(202, queued)]]]),
    );
    const client = clientFor(transport);

    // Act: two activations of one intent under one key, before either settled.
    const first = client.start({ kind: "job", sourceId: JOB_SOURCE_ID }, START_KEY, liveSignal());
    const second = client.start({ kind: "job", sourceId: JOB_SOURCE_ID }, START_KEY, liveSignal());
    expect(transport.count()).toBe(1);
    release(jsonResponse(202, successBody(queued)));
    const [firstSummary, secondSummary] = await Promise.all([first, second]);

    // Assert: one request carried the caller's key, and both activations received its answer.
    expect(transport.sent).toHaveLength(1);
    expect(transport.sent[0]?.headers.get("Idempotency-Key")).toBe(START_KEY);
    expect(firstSummary).toEqual(secondSummary);

    // Act: after that request settled, the same activation is made again.
    await client.start({ kind: "job", sourceId: JOB_SOURCE_ID }, START_KEY, liveSignal());

    // Assert: a settled activation is not joined, and the key is still the caller's own.
    expect(transport.sent).toHaveLength(2);
    expect(transport.sent[1]?.headers.get("Idempotency-Key")).toBe(START_KEY);
  });

  it("test_status_polling_ignores_an_older_revision_and_a_foreign_run", async () => {
    // Arrange: the newest revision of this run, then a stale revision of it, then another run's
    // latest, then a terminal revision of this run.
    const repeated = withRepeatedPoll();
    const runId = repeated.first.run_id;
    const newer = jobRunning("validating", { revision: 7 });
    const foreign = reviewQueued({ revision: 9 });
    const failed = jobFailed("PROVIDER_UNAVAILABLE", { revision: 8 });
    const transport = scriptedTransport(
      new Map([
        [
          statusPath(runId),
          [
            answersWith(200, newer),
            answersWith(200, repeated.first),
            answersWith(200, foreign),
            answersWith(200, failed),
          ],
        ],
      ]),
    );
    const sleep = recordingSleep();
    const { handlers, report } = recordingHandlers();

    // Act: poll until this run reports an outcome.
    const outcome = await clientFor(transport, sleep).poll(runId, liveSignal(), handlers);

    // Assert: only the strictly newer answers of this run were delivered, and the run ended.
    expect(report.summaries.map((summary) => summary.revision)).toEqual([7, 8]);
    expect(report.summaries.every((summary) => summary.run_id === runId)).toBe(true);
    expect(report.retryableTerminals).toEqual([failed]);
    expect(outcome).toEqual({ kind: "terminal", summary: failed, outcome: "failed" });
    // The stale and foreign answers each earned one wait, and no handler saw them.
    expect(sleep.delays).toHaveLength(3);
  });

  it("test_a_temporary_status_failure_backs_off_and_rereads_with_the_injected_sleep", async () => {
    // Arrange: a dropped read, a refused read, then two answers of the run itself.
    const runId = jobQueued().run_id;
    const running = jobRunning("requesting_model", { revision: 3 });
    const failed = jobFailed("PROVIDER_UNAVAILABLE", { revision: 4 });
    const transport = scriptedTransport(
      new Map([
        [
          statusPath(runId),
          [
            { reject: new TypeError("The network connection was lost.") },
            failsWith(503, "SOURCE_UNAVAILABLE", { retryable: true }),
            answersWith(200, running),
            answersWith(200, failed),
          ],
        ],
      ]),
    );
    const sleep = recordingSleep();
    const { handlers, report } = recordingHandlers();

    // Act: poll through both failures to the run's own answers.
    const outcome = await clientFor(transport, sleep).poll(runId, liveSignal(), handlers);

    // Assert: each failure was reported with its own code, and the waits are the default schedule.
    expect(report.failures).toEqual([
      { failure: { code: null, retryable: true }, attempt: 1 },
      { failure: { code: "SOURCE_UNAVAILABLE", retryable: true }, attempt: 2 },
    ]);
    expect(sleep.delays).toEqual([250, 500, 250]);
    expect(report.summaries).toEqual([running, failed]);
    expect(outcome).toEqual({ kind: "terminal", summary: failed, outcome: "failed" });
  });

  it("test_polling_stops_after_the_bounded_budget_as_reconnecting_not_failed", async () => {
    // Arrange: every read of the run fails temporarily, which spends the six-attempt budget.
    const runId = jobQueued().run_id;
    const transport = scriptedTransport(
      new Map([
        [statusPath(runId), [failsWith(503, "SOURCE_UNAVAILABLE", { retryable: true })]],
      ]),
    );
    const sleep = recordingSleep();
    const { handlers, report } = recordingHandlers();

    // Act: poll until the budget is spent.
    const outcome = await clientFor(transport, sleep).poll(runId, liveSignal(), handlers);

    // Assert: six reads, the five capped waits of the schedule, and a reconnection, not a failure.
    expect(transport.sent).toHaveLength(6);
    expect(sleep.delays).toEqual([250, 500, 1000, 2000, 4000]);
    expect(report.failures.map((entry) => entry.attempt)).toEqual([1, 2, 3, 4, 5, 6]);
    expect(report.summaries).toEqual([]);
    expect(report.retryableTerminals).toEqual([]);
    expect(outcome.kind).toBe("reconnecting_exhausted");
    if (outcome.kind !== "reconnecting_exhausted") {
      throw new Error("the poll was expected to spend its reconnection budget");
    }
    expect(outcome.failures).toHaveLength(6);
    expect(outcome.summary).toBeNull();
  });

  it("test_a_complete_summary_reads_the_result_exactly_once", async () => {
    // Arrange: a running read, then the complete one whose result the caller renders.
    const complete = jobComplete({ revision: 3 });
    const transport = scriptedTransport(
      new Map([
        [
          statusPath(complete.run_id),
          [
            answersWith(200, jobRunning("committing", { revision: 2 })),
            answersWith(200, complete),
          ],
        ],
      ]),
    );
    const { handlers, report } = recordingHandlers();
    const client = clientFor(transport);

    // Act: poll to completion, then poll the same run again on the same instance.
    const outcome = await client.poll(complete.run_id, liveSignal(), handlers);
    const again = await client.poll(complete.run_id, liveSignal(), handlers);

    // Assert: the result was read once, and both polls report the identifier it returned.
    expect(outcome).toEqual({ kind: "ready", summary: complete, resultId: RESULT_ID });
    expect(again).toEqual(outcome);
    expect(report.counts.resultReads).toBe(1);
  });

  it("test_a_failed_result_read_reconnects_instead_of_failing_the_operation", async () => {
    // Arrange: a complete summary, whose first result read the server refuses temporarily.
    const complete = jobComplete();
    const transport = scriptedTransport(
      new Map([[statusPath(complete.run_id), [answersWith(200, complete)]]]),
    );
    const sleep = recordingSleep();
    const report: PollReport = {
      summaries: [],
      failures: [],
      counts: { resultReads: 0 },
      retryableTerminals: [],
    };
    const handlers: PollHandlers = {
      onSummary: (summary) => {
        report.summaries.push(summary);
      },
      onStatusFailure: (failure, attempt) => {
        report.failures.push({ failure, attempt });
      },
      readResult: () => {
        report.counts.resultReads += 1;
        return report.counts.resultReads === 1
          ? Promise.reject(
              new ApiError(503, {
                schema_version: 1,
                code: "SOURCE_UNAVAILABLE",
                message: "The result could not be read yet.",
                details: {},
                retryable: true,
              }),
            )
          : Promise.resolve(RESULT_ID);
      },
    };

    // Act: poll through the refused read.
    const outcome = await clientFor(transport, sleep).poll(
      complete.run_id,
      liveSignal(),
      handlers,
    );

    // Assert: the operation stayed complete, the failure was a reconnection, and the result followed.
    expect(outcome).toEqual({ kind: "ready", summary: complete, resultId: RESULT_ID });
    expect(report.failures).toEqual([
      { failure: { code: "SOURCE_UNAVAILABLE", retryable: true }, attempt: 1 },
    ]);
    expect(report.counts.resultReads).toBe(2);
    expect(sleep.delays).toEqual([250]);
  });

  it("test_abort_stops_before_any_handler_or_result_read", async () => {
    // Arrange: a running answer and a newer complete one, with an abort raised as it lands.
    const complete = jobComplete({ revision: 3 });
    const controller = new AbortController();
    const transport = scriptedTransport(
      new Map([
        [
          statusPath(complete.run_id),
          [
            answersWith(200, jobRunning("validating", { revision: 2 })),
            answersWith(200, complete),
          ],
        ],
      ]),
    );
    let delivered = 0;
    const handlers: PollHandlers = {
      onSummary: () => {
        delivered += 1;
        if (delivered === 2) {
          controller.abort();
        }
      },
      onStatusFailure: () => undefined,
      readResult: () => {
        throw new Error("the result must not be read once the poll was aborted");
      },
    };

    // Act: the abort is raised from the second summary's own handler.
    const outcome = await clientFor(transport).poll(
      complete.run_id,
      controller.signal,
      handlers,
    );

    // Assert: the poll ended aborted, after the handler that aborted and before the result read.
    expect(outcome).toEqual({ kind: "aborted" });
    expect(delivered).toBe(2);

    // Act: a poll whose signal is already aborted before it starts.
    const already = new AbortController();
    already.abort();
    const untouched = scriptedTransport(new Map());
    const { handlers: idle, report } = recordingHandlers();
    const second = await clientFor(untouched).poll(complete.run_id, already.signal, idle);

    // Assert: nothing was requested and no handler saw anything.
    expect(second).toEqual({ kind: "aborted" });
    expect(untouched.count()).toBe(0);
    expect(report.summaries).toEqual([]);
    expect(report.counts.resultReads).toBe(0);
  });

  it("test_latest_404_is_absent_and_starts_nothing", async () => {
    // Arrange: a journey whose latest job operation exists, and none of the review kind, which the
    // contract answers with the scoped 404 failure envelope rather than an empty success document.
    const latest = jobRunning("validating", { revision: 4 });
    const transport = scriptedTransport(
      new Map([
        [`${COLLECTION}?kind=job`, [answersWith(200, latest)]],
        [`${COLLECTION}?kind=review`, [failsWith(404, "NOT_FOUND")]],
      ]),
    );
    const client = clientFor(transport);

    // Act: reattach by kind, then ask for the kind this journey has no operation of.
    const reattached = await client.latest("job", liveSignal());
    const absent = await client.latest("review", liveSignal());

    // Assert: the latest summary is returned and the 404 is an absence rather than a thrown error.
    expect(reattached).toEqual(latest);
    expect(absent).toBeNull();
    expect(transport.sent.map((request) => request.url)).toEqual([
      `${COLLECTION}?kind=job`,
      `${COLLECTION}?kind=review`,
    ]);
    // Assert: two reads and nothing else — an absence starts no operation under any key.
    expect(transport.sent.map((request) => request.method)).toEqual(["GET", "GET"]);

    // Act: a 200 that carries no document is not the absent answer.
    const emptyEnvelope = scriptedTransport(
      new Map([
        [
          `${COLLECTION}?kind=review`,
          [{ respond: () => jsonResponse(200, successBody(null)) }],
        ],
      ]),
    );
    const unreadable = await clientFor(emptyEnvelope)
      .latest("review", liveSignal())
      .catch((error: unknown) => error);

    // Assert: it is refused as unreadable, so an empty success document is never read as absence.
    expect(unreadable).toBeInstanceOf(ApiError);
    expect((unreadable as ApiError).code).toBe("INTERNAL");
    expect(emptyEnvelope.sent).toHaveLength(1);
  });

  it("test_an_unknown_state_or_step_is_not_a_completion", async () => {
    // Arrange: three payloads whose codes are outside the generated vocabulary — an operation state
    // only a child step may report, a step state the contract does not publish, and a phase outside
    // the closed phase table.
    const queued = jobQueued();
    const childOnlyState: unknown = { ...queued, state: "pending" };
    const unknownStepState: unknown = {
      ...jobComplete(),
      steps: { job: { schema_version: 1, state: "finished", phase: "ready", run_id: null } },
    };
    const unknownPhase: unknown = {
      ...jobRunning("validating"),
      steps: { job: { schema_version: 1, state: "running", phase: "paused", run_id: null } },
    };
    const transport = scriptedTransport(
      new Map([
        [
          statusPath(queued.run_id),
          [
            { respond: () => jsonResponse(200, successBody(childOnlyState)) },
            { respond: () => jsonResponse(200, successBody(unknownStepState)) },
            { respond: () => jsonResponse(200, successBody(unknownPhase)) },
          ],
        ],
      ]),
    );
    const client = clientFor(transport);

    // Act: read each payload once through the narrowing every screen uses.
    const refused = await Promise.all(
      [0, 1, 2].map(() =>
        client.readStatus(queued.run_id, liveSignal()).catch((error: unknown) => error),
      ),
    );

    // Assert: each is the typed unreadable failure, never a summary a screen could render.
    for (const error of refused) {
      expect(error).toBeInstanceOf(ApiError);
      expect((error as ApiError).code).toBe("INTERNAL");
    }

    // Act: a poll over the same answers must not turn any of them into progress or a result.
    const { handlers, report } = recordingHandlers();
    const polled = await client
      .poll(queued.run_id, liveSignal(), handlers)
      .catch((error: unknown) => error);

    // Assert: no summary was delivered, no result was read, and the poll ended in that same failure.
    expect(polled).toBeInstanceOf(ApiError);
    expect((polled as ApiError).code).toBe("INTERNAL");
    expect(report.summaries).toEqual([]);
    expect(report.counts.resultReads).toBe(0);
  });

  it("test_the_summary_and_step_types_match_the_generated_contract", async () => {
    // Arrange: the documented status answer of one complete job operation, member for member as the
    // generated contract publishes it, including the schema-versioned step and input pairs.
    const runId = "run:01a50000-0002-7000-8000-0000000000aa";
    const documented: components["schemas"]["AnalysisOperationDocument"] = {
      schema_version: 1,
      run_id: runId,
      kind: "job",
      state: "complete",
      revision: 2,
      updated_at: "2026-12-12T09:00:01Z",
      inputs: [{ schema_version: 1, source_id: JOB_SOURCE_ID, version: 1 }],
      steps: {
        job: { schema_version: 1, state: "complete", phase: "ready", run_id: runId },
      },
      retryable: false,
      error_code: null,
      result_run_id: "run:01a50000-0003-7000-8000-0000000000aa",
    };
    const transport = scriptedTransport(
      new Map([
        [
          statusPath(runId),
          [{ respond: () => jsonResponse(200, successBody(documented)) }],
        ],
      ]),
    );

    // Act: read the documented answer through the one runtime narrowing the client applies.
    const read = await clientFor(transport).readStatus(runId, liveSignal());

    // Assert: the summary is the documented document, so no member was dropped or coerced.
    expect(read).toEqual(documented);
    const step: components["schemas"]["AnalysisOperationStep"] | undefined = read.steps.job;
    expect(step).toEqual(documented.steps.job);
    expect(read.inputs).toEqual(documented.inputs);
    expect(read.error_code).toBeNull();
    expect(read.result_run_id).toBe(documented.result_run_id);
  });

  it("test_a_transient_fetch_failure_keeps_the_last_known_status", async () => {
    // Arrange: one running summary of this run, then reads that never reach the server again, over a
    // one-wait schedule so the budget is spent after the second failed read.
    const running = jobRunning("validating", { revision: 2 });
    const transport = scriptedTransport(
      new Map([
        [
          statusPath(running.run_id),
          [
            answersWith(200, running),
            { reject: new TypeError("The network connection was lost.") },
          ],
        ],
      ]),
    );
    const sleep = recordingSleep();
    const { handlers, report } = recordingHandlers();

    // Act: poll through the outage until the injected budget is spent.
    const outcome = await clientFor(transport, sleep, [1]).poll(
      running.run_id,
      liveSignal(),
      handlers,
    );

    // Assert: the last summary the server published is still what the poll reports, so a screen keeps
    // showing it, and each failure was reported with its own attempt number.
    expect(report.summaries).toEqual([running]);
    expect(report.failures.map((entry) => entry.attempt)).toEqual([1, 2]);
    expect(outcome).toEqual({
      kind: "reconnecting_exhausted",
      summary: running,
      failures: [
        { code: null, retryable: true },
        { code: null, retryable: true },
      ],
    });
    expect(sleep.delays).toEqual([1, 1]);
  });

  it("test_retry_uses_a_fresh_key_and_surfaces_a_conflict", async () => {
    // Arrange: one committed retry, then one whose key the server bound to another body.
    const runId = jobQueued().run_id;
    const retried = jobQueued({ revision: 2 });
    const transport = scriptedTransport(
      new Map([
        [retryPath(runId), [answersWith(202, retried), failsWith(409, "IDEMPOTENCY_CONFLICT")]],
      ]),
    );
    const client = clientFor(transport);

    // Act: the learner presses the retry control, which supplies its own fresh key.
    const summary = await client.retry(runId, RETRY_KEY, liveSignal());

    // Assert: the request carried that key and the session token, and the receipt is returned.
    expect(transport.sent[0]?.method).toBe("POST");
    expect(transport.sent[0]?.url).toBe(retryPath(runId));
    expect(transport.sent[0]?.headers.get("Idempotency-Key")).toBe(RETRY_KEY);
    expect(transport.sent[0]?.headers.get("X-CSRF-Token")).toBe(CSRF_TOKEN);
    expect(summary).toEqual(retried);

    // Act: the same key sent against another body is the server's own conflict.
    const conflict = await client
      .retry(runId, RETRY_KEY, liveSignal())
      .catch((error: unknown) => error);

    // Assert: the conflict is the shell's typed failure, not a second attempt summary.
    expect(conflict).toBeInstanceOf(ApiError);
    expect((conflict as ApiError).code).toBe("IDEMPOTENCY_CONFLICT");
    expect((conflict as ApiError).status).toBe(409);
  });

  it("test_a_malformed_envelope_is_a_typed_error_with_no_partial_summary", async () => {
    // Arrange: a summary whose `revision` is a string, then a page that is not an envelope at all.
    const runId = jobQueued().run_id;
    const malformed: unknown = { ...jobQueued(), revision: "3" };
    const transport = scriptedTransport(
      new Map([
        [
          statusPath(runId),
          [
            { respond: () => jsonResponse(200, successBody(malformed)) },
            {
              respond: () =>
                new Response("<html>Bad gateway</html>", {
                  status: 502,
                  headers: { "Content-Type": "text/html" },
                }),
            },
          ],
        ],
      ]),
    );
    const client = clientFor(transport);

    // Act: read the malformed summary, then the response that is no envelope.
    const readMalformed = await client
      .readStatus(runId, liveSignal())
      .catch((error: unknown) => error);
    const readPage = await client.readStatus(runId, liveSignal()).catch((error: unknown) => error);

    // Assert: both are the shell's typed unreadable failure, with the fixed safe message.
    for (const error of [readMalformed, readPage]) {
      expect(error).toBeInstanceOf(ApiError);
      expect((error as ApiError).code).toBe("INTERNAL");
      expect((error as ApiError).message).toBe(
        "The server returned a response this client cannot read.",
      );
    }

    // Act: a poll over the unusable answer must fail the same way.
    const { handlers, report } = recordingHandlers();
    const polled = await client.poll(runId, liveSignal(), handlers).catch((error: unknown) => error);

    // Assert: no partial summary reached a handler, and the failure is that same typed error.
    expect(polled).toBeInstanceOf(ApiError);
    expect((polled as ApiError).code).toBe("INTERNAL");
    expect(report.summaries).toEqual([]);
    expect(report.failures).toEqual([]);
    expect(report.counts.resultReads).toBe(0);
  });
});
