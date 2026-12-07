/*
 * The one status client the Goal and Review screens share while an additive analysis operation runs
 * (plan §3 "HTTP and browser behavior"; checklist INF-B02).
 *
 * It starts an operation under a caller-supplied replay key, reads its status with a bounded
 * backoff, reattaches to the latest operation of a kind after a reload, and reads the committed
 * result once before it reports completion. It holds no React, renders nothing and stores nothing:
 * every credential, journey and signal is an argument, and the wait between reads is injected.
 *
 * **Bound to the generated contract.** The four route templates below are the published paths, and
 * every key, state, phase and step this module accepts is a member of the generated
 * `AnalysisOperationKind`, `WorkItemState`, `WorkItemPhase` and `AnalysisOperationStep` unions. The
 * membership tables are written as records, so a code the contract adds or drops stops compiling
 * here rather than becoming an unknown at run time. Each response is still narrowed once from
 * `unknown`, because a generated type states what the server should send rather than what it did:
 * a missing member, or a code outside its table, is an explicit unreadable answer and never a
 * completion. `latest` follows the same rule in the other direction — the route's scoped `404` is
 * the contract's own "nothing to reattach to" and resolves an absence, while a `200` that carried
 * no document is refused. Nothing else in the repository may repeat these paths.
 *
 * Five rules this module exists to keep.
 *
 * 1. **One replay key per activation.** A repeated activation that matches the request already in
 *    flight returns that same promise, so two clicks send one request under the caller's key. The
 *    client never mints or replaces a key: a changed body under one key is the server's own
 *    `IDEMPOTENCY_CONFLICT`, surfaced as the shell's typed `ApiError`.
 * 2. **Only newer answers of this run are progress.** A summary whose `run_id` is not the run being
 *    followed, or whose `revision` is not greater than the newest one already delivered, is ignored
 *    and never reaches a handler. `revision` is the only ordering authority; `updated_at` is display
 *    text.
 * 3. **A failed read is a reconnection, not a failed operation.** A status or result read failure
 *    keeps the last summary, reports it, waits and rereads, until the bounded attempt budget is
 *    spent; then the poll returns `reconnecting_exhausted` with the failures. Nothing here marks an
 *    operation failed, and no retry of the operation ever begins on its own.
 * 4. **The result is read once.** A `complete` summary authorises exactly one successful result
 *    read, and the identifier it returns is what the caller renders. The instance remembers it, so
 *    a later poll of the same run reports the same identifier and reads nothing again.
 * 5. **No clock, no timer, no storage.** The wait is the injected `sleep`; the module schedules no
 *    timer, reads no instant, keeps no module-level map and touches no browser storage. One instance
 *    holds the request in flight, the newest summary delivered per run and the result read per run.
 *
 * **Two failures are surfaced rather than retried.** A `401` means the session is gone and the
 * caller must re-establish it, and a non-retryable failure is the server saying the same read cannot
 * succeed later, so both are thrown from `poll`; every other failure is a reconnection. A response
 * that is not the documented envelope, or a summary that does not narrow to the published shape,
 * `ApiError.unreadable` — the same `INTERNAL` failure with the same fixed message the shell client
 * reports — so no partially read summary is ever handed to a view.
 */
import { ApiError } from "../../api/client";
import type { components, paths } from "../../api/generated";
import { STEP_STAGES } from "./analysisProgress";
import type {
  AnalysisKind,
  AnalysisOperationSummary,
  AnalysisStep,
  OperationState,
  StatusReadFailure,
  StepPhase,
  StepStage,
  StepState,
  TerminalOutcome,
} from "./analysisProgress";

/** Path template of one journey's analysis-operation collection. */
const OPERATIONS_TEMPLATE = "/api/v1/journeys/{journey_id}/analysis-operations";

/** Path template of one operation's status summary. */
const OPERATION_TEMPLATE = "/api/v1/journeys/{journey_id}/analysis-operations/{run_id}";

/** Path template of one operation's explicit retry. */
const RETRY_TEMPLATE = "/api/v1/journeys/{journey_id}/analysis-operations/{run_id}/retry";

/** Journey segment every operation route carries. */
const JOURNEY_PARAM = "{journey_id}";

/** Run segment of one operation route. */
const RUN_PARAM = "{run_id}";

/** Default schedule of waits before each reread, in milliseconds. */
const DEFAULT_BACKOFF_MS: readonly number[] = [250, 500, 1000, 2000, 4000];

/** Ceiling of any single wait, including one a caller's longer schedule asks for. */
const MAX_DELAY_MS = 5000;

/**
 * The two analyses an operation can run, keyed by their own name.
 *
 * A table rather than a bare list: `satisfies` requires every member of the generated kind union and
 * refuses one the contract does not publish, so a third kind cannot be accepted by a stale list.
 */
const ANALYSIS_KINDS = {
  job: "job",
  review: "review",
} as const satisfies Readonly<Record<AnalysisKind, AnalysisKind>>;

/** The seven states a summary may publish, keyed by their own name, for the same reason. */
const OPERATION_STATES = {
  queued: "queued",
  running: "running",
  complete: "complete",
  partial: "partial",
  needs_input: "needs_input",
  failed: "failed",
  interrupted: "interrupted",
} as const satisfies Readonly<Record<OperationState, OperationState>>;

/** A state only a published step can report, because a summary never reports it. */
type StepOnlyState = Exclude<StepState, OperationState>;

/** The two states only a published step can be in, keyed by their own name. */
const STEP_ONLY_STATES = {
  pending: "pending",
  skipped: "skipped",
} as const satisfies Readonly<Record<StepOnlyState, StepOnlyState>>;

/** Every state a published step may report: the operation states and the two child-only ones. */
const STEP_STATES: readonly StepState[] = [
  ...Object.values(OPERATION_STATES),
  ...Object.values(STEP_ONLY_STATES),
];

/** The six execution phases a step reports, keyed by their own name; null means none recorded. */
const STEP_PHASES = {
  queued: "queued",
  loading_inputs: "loading_inputs",
  requesting_model: "requesting_model",
  validating: "validating",
  committing: "committing",
  ready: "ready",
} as const satisfies Readonly<Record<StepPhase, StepPhase>>;

/**
 * Options one client is built with.
 *
 * The journey and the CSRF token are the caller's in-memory session view; nothing here reads a
 * cookie, a URL or a storage entry, and the token is copied onto each unsafe request rather than
 * retained anywhere else.
 */
export type AnalysisClientOptions = {
  /** Journey every route is scoped to; taken from the caller's authorised read. */
  readonly journeyId: string;
  /** Session token the start and retry routes require in `X-CSRF-Token`. */
  readonly csrfToken: string;
  /** Transport override, so a test answers without a network; the platform `fetch` by default. */
  readonly fetchImpl?: typeof fetch;
  /**
   * Clock source, accepted for the settled option shape and deliberately never called.
   *
   * The client needs no instant: ordering is the summary's own `revision` and the wait between reads
   * is `sleep`. A screen passes the same source it already uses for `elapsedLabel`, so the browser
   * keeps one clock rather than two; a later revision that records an instant then takes the
   * caller's clock instead of reading `Date.now` here.
   */
  readonly now?: () => number;
  /**
   * Wait between reads, resolving when the delay elapsed or the signal aborts.
   *
   * The module schedules no timer of its own, so the default resolves at once: a screen injects a
   * timer-backed wait to pace real reads. The attempt budget bounds a poll either way.
   */
  readonly sleep?: (ms: number, signal: AbortSignal) => Promise<void>;
  /**
   * Schedule of waits, one per attempt that may still be made, and the attempt budget.
   *
   * The budget is one attempt more than the number of delays (six by default, and one must still be
   * made after the last wait). Every value is clamped to `0…5000` ms.
   */
  readonly backoffMs?: readonly number[];
};

/** One analysis the learner asked for, discriminated by the operation kind it starts. */
export type StartIntent =
  | {
      /** A saved advert analysed on its own. */
      readonly kind: "job";
      /** `source:<uuid7>` identifier of the saved advert the caller read. */
      readonly sourceId: string;
    }
  | {
      /** An advert and the learner's own experience, analysed and then compared. */
      readonly kind: "review";
      /** `source:<uuid7>` identifier of the saved advert the caller read. */
      readonly jobSourceId: string;
      /** `source:<uuid7>` identifier of the saved experience the caller read. */
      readonly candidateSourceId: string;
    };

/** The callbacks one poll reports through; none of them may be inferred from a status alone. */
export type PollHandlers = {
  /**
   * Receives a summary that is this run's and newer than the last one delivered.
   * @param summary The status document, already narrowed to the published shape.
   */
  onSummary(summary: AnalysisOperationSummary): void;
  /**
   * Reports one failed status or result read, before the next attempt is scheduled.
   * @param failure The read's closed code, or null when the request never reached the server.
   * @param attempt 1-based number of consecutive failed reads since the last accepted summary.
   */
  onStatusFailure(failure: StatusReadFailure, attempt: number): void;
  /**
   * Reads the committed result of a `complete` operation, once it may be read.
   *
   * Called until it succeeds or the reconnection budget is spent, and never again after a success.
   * @param summary The complete summary whose result the caller renders.
   * @param signal Aborts the read when the caller switches away.
   * @returns The result identifier the caller renders.
   */
  readResult(summary: AnalysisOperationSummary, signal: AbortSignal): Promise<string>;
  /**
   * Reports an operation that ended in a retryable, non-success outcome.
   *
   * A screen offers its explicit retry from this, and from nowhere else: no retry begins here.
   * @param summary The summary that reported the outcome.
   */
  onRetryableTerminal?(summary: AnalysisOperationSummary): void;
};

/** What one poll ended as; a closed union, so a caller switches on `kind` and handles each case. */
export type PollOutcome =
  | {
      /** The operation completed and its committed result was read. */
      readonly kind: "ready";
      /** The complete summary the result belongs to. */
      readonly summary: AnalysisOperationSummary;
      /** Identifier the result read returned, which the caller renders. */
      readonly resultId: string;
    }
  | {
      /** The operation ended without a result this client presents as success. */
      readonly kind: "terminal";
      /** The summary that reported the outcome. */
      readonly summary: AnalysisOperationSummary;
      /** Which of the four non-success outcomes ended it. */
      readonly outcome: TerminalOutcome;
    }
  | {
      /** The caller aborted; no further read was made and no handler was called for it. */
      readonly kind: "aborted";
    }
  | {
      /**
       * The reconnection budget was spent without a readable status.
       *
       * The operation's own state is unknown and unchanged: this is a transport outcome, not a
       * failed operation, and an explicit status reread may still succeed.
       */
      readonly kind: "reconnecting_exhausted";
      /** The newest summary this instance delivered for the run, or null when it delivered none. */
      readonly summary: AnalysisOperationSummary | null;
      /** The failures that spent the budget, in the order they happened. */
      readonly failures: readonly StatusReadFailure[];
    };

/** One parsed response: the status a caller may report and the body it still has to check. */
type ParsedResponse = {
  /** HTTP status the response carried. */
  readonly status: number;
  /** Parsed body, `undefined` when the body was not JSON. */
  readonly document: unknown;
};

/** One JSON object parsed from a response, before any member is trusted. */
type JsonObject = Record<string, unknown>;

/**
 * Reports whether a parsed response is a non-null JSON object.
 * @param value Parsed response body, still untrusted.
 * @returns True when members may be read from the value.
 */
function isRecord(value: unknown): value is JsonObject {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/**
 * Reports whether one untrusted member is a non-empty string.
 * @param value Member of a parsed document.
 * @returns True when the value is safe to render or compare as an identifier.
 */
function isNonEmptyString(value: unknown): value is string {
  return typeof value === "string" && value.length > 0;
}

/**
 * Reports whether one untrusted member is a non-negative integer, as revisions and versions are.
 * @param value Member of a parsed document.
 * @returns True when the value may be compared with a stored revision or version.
 */
function isVersionNumber(value: unknown): value is number {
  return typeof value === "number" && Number.isInteger(value) && value >= 0;
}

/**
 * Reports whether one untrusted member belongs to a closed set of string values.
 * @param value Member of a parsed document.
 * @param allowed The closed set the contract publishes.
 * @returns True when the value is one of the allowed literals.
 */
function isOneOf<T extends string>(value: unknown, allowed: readonly T[]): value is T {
  return typeof value === "string" && allowed.some((candidate) => candidate === value);
}

/**
 * A parsed success envelope, proved as far as its discriminant and an unchecked result.
 *
 * The result stays `unknown` here, and the summary's own narrowing is a separate step, so an
 * envelope that carries an unexpected document is caught by the guard that reads it rather than
 * trusted because the envelope around it decoded.
 */
type SuccessDocument = {
  /** Envelope version the generated contract publishes. */
  readonly schema_version: 1;
  /** The discriminant: a start or a read completed, whatever the operation's own state is. */
  readonly status: "complete";
  /** The operation document, still unchecked. */
  readonly result: unknown;
};

/**
 * Reports whether a parsed response is the shared failure envelope.
 *
 * The check proves the members this client reads — the discriminant, the envelope version and the
 * error document's code, message, details and retryable flag — rather than restating the server's
 * schema, whose error document `ApiError` already takes as its own type.
 * @param document Parsed response body, still untrusted.
 * @returns True when the document is a failure envelope with a readable error document.
 */
function isFailureDocument(document: unknown): document is {
  schema_version: 1;
  status: "failed";
  result: components["schemas"]["OperationFailure"];
} {
  if (!isRecord(document) || document.schema_version !== 1 || document.status !== "failed") {
    return false;
  }
  const result = document.result;
  return (
    isRecord(result) &&
    typeof result.code === "string" &&
    typeof result.message === "string" &&
    typeof result.details === "object" &&
    result.details !== null &&
    typeof result.retryable === "boolean"
  );
}

/**
 * Reports whether a parsed response is a success envelope carrying a result.
 * @param document Parsed response body, still untrusted.
 * @returns True when the envelope is versioned, `status` is `complete` and a `result` is present.
 */
function isSuccessDocument(document: unknown): document is SuccessDocument {
  return (
    isRecord(document) &&
    document.schema_version === 1 &&
    document.status === "complete" &&
    Object.hasOwn(document, "result")
  );
}

/**
 * Reports whether one untrusted member is a nullable identifier that may also be absent.
 *
 * The generated document marks `error_code` and `result_run_id` optional and nullable, so both a
 * missing member and a null one mean "nothing recorded"; an empty string names nothing and is
 * refused.
 * @param value Member of an untrusted summary, still unknown.
 * @returns True for null, absent, or a non-empty string.
 */
function isOptionalIdentifier(value: unknown): value is string | null | undefined {
  return value === undefined || value === null || isNonEmptyString(value);
}

/**
 * Reports whether one untrusted step is a published step.
 *
 * The generated step document is the authority on every code accepted here: a state outside the
 * operation and child-only tables, a phase outside the phase table, an unknown schema version or a
 * missing member is refused, so an unrecognised code can never be handed on as a completion.
 * @param value Member of an untrusted summary, still unknown.
 * @returns True when the step is schema-versioned and states a known state, phase and child run.
 */
function isStep(value: unknown): value is AnalysisStep {
  return (
    isRecord(value) &&
    value.schema_version === 1 &&
    isOneOf(value.state, STEP_STATES) &&
    (value.phase === null || isOneOf(value.phase, Object.values(STEP_PHASES))) &&
    (value.run_id === null || isNonEmptyString(value.run_id))
  );
}

/**
 * Reports whether one untrusted member is the published step map.
 *
 * An absent stage is meaningful — the stage does not apply to that operation — so only the keys
 * that are present are checked, and a key outside the published stages is refused rather than
 * ignored.
 * @param value Member of an untrusted summary, still unknown.
 * @returns True when every published stage holds a readable step.
 */
function areSteps(value: unknown): value is Partial<Record<StepStage, AnalysisStep>> {
  if (!isRecord(value)) {
    return false;
  }
  const stages: readonly string[] = STEP_STAGES;
  return Object.keys(value).every((stage) => stages.includes(stage) && isStep(value[stage]));
}

/**
 * Reports whether one untrusted member is the pinned-input list.
 * @param value Member of an untrusted summary, still unknown.
 * @returns True when every pair is schema-versioned and names an identifier and a non-negative
 * version.
 */
function areInputs(value: unknown): value is components["schemas"]["InputVersionDocument"][] {
  return (
    Array.isArray(value) &&
    value.every(
      (input: unknown) =>
        isRecord(input) &&
        input.schema_version === 1 &&
        isNonEmptyString(input.source_id) &&
        isVersionNumber(input.version),
    )
  );
}

/**
 * Reports whether one untrusted document narrows to the operation summary a view may render.
 *
 * Every member this client reads is proved here, which is what keeps a truncated or foreign document
 * from being handed to a view as a summary with `undefined` members. The check states the published
 * contract, not the server's validation rules: it proves presence and type, and every code it
 * accepts is a member of the generated vocabulary, so a payload this build does not recognise is an
 * explicit unknown rather than a state a screen could mistake for progress or completion.
 * @param value Parsed payload of a success envelope, still unknown.
 * @returns True when the value may be used as an operation summary.
 */
function isSummary(value: unknown): value is AnalysisOperationSummary {
  return (
    isRecord(value) &&
    value.schema_version === 1 &&
    isNonEmptyString(value.run_id) &&
    isOneOf(value.kind, Object.values(ANALYSIS_KINDS)) &&
    isOneOf(value.state, Object.values(OPERATION_STATES)) &&
    isVersionNumber(value.revision) &&
    isNonEmptyString(value.updated_at) &&
    areInputs(value.inputs) &&
    areSteps(value.steps) &&
    typeof value.retryable === "boolean" &&
    isOptionalIdentifier(value.error_code) &&
    isOptionalIdentifier(value.result_run_id)
  );
}

/**
 * Sends one request and parses its body, throwing for a documented failure.
 *
 * A failure envelope becomes `ApiError` before the status is inspected, because the envelope is the
 * server's own authority on what went wrong; an unenveloped non-ok response, an HTML error page and
 * a truncated body all become `ApiError.unreadable`. This is the shell client's envelope behaviour,
 * repeated here because the generated client publishes shapes rather than a transport.
 * @param fetchImpl Transport to send the request through.
 * @param path Versioned path, including the `/api/v1` prefix the templates already carry.
 * @param init Method, headers, body and abort signal of the request.
 * @returns The response status and its parsed body, unchecked beyond the failure envelope.
 * @throws ApiError If the response is a failure envelope, or is not ok and carries no envelope.
 */
async function requestJson(
  fetchImpl: typeof fetch,
  path: string,
  init: RequestInit,
): Promise<ParsedResponse> {
  const response = await fetchImpl(path, {
    ...init,
    headers: { Accept: "application/json", ...init.headers },
  });
  let document: unknown;
  try {
    document = await response.json();
  } catch {
    // A truncated or non-JSON body is not the envelope; the checks below report it as unreadable.
    document = undefined;
  }
  if (isFailureDocument(document)) {
    throw new ApiError(response.status, document.result);
  }
  if (!response.ok) {
    throw ApiError.unreadable(response.status);
  }
  return { status: response.status, document };
}

/**
 * Reads the `result` of a success envelope, refusing any other document.
 * @param response Parsed response whose body is still unknown.
 * @returns The envelope's result, typed as the caller's shape only after it is narrowed.
 * @throws ApiError With `INTERNAL` when the body is not the documented success envelope.
 */
function resultOf(response: ParsedResponse): unknown {
  if (!isSuccessDocument(response.document)) {
    throw ApiError.unreadable(response.status);
  }
  return response.document.result;
}

/**
 * Reads an operation summary from a success envelope.
 * @param response Parsed response whose body is still unknown.
 * @returns The summary, member by member proved.
 * @throws ApiError With `INTERNAL` when the body is not an envelope or not the published summary.
 */
function summaryOf(response: ParsedResponse): AnalysisOperationSummary {
  const result = resultOf(response);
  if (!isSummary(result)) {
    throw ApiError.unreadable(response.status);
  }
  return result;
}

/**
 * Reduces one failed read to the two facts a view renders.
 * @param error Value caught from the read, still unknown until narrowed here.
 * @returns The read's closed code and retryability; a request that never reached the server has no
 * code and is treated as temporary.
 */
function statusFailure(error: unknown): StatusReadFailure {
  if (error instanceof ApiError) {
    return { code: error.code, retryable: error.retryable };
  }
  return { code: null, retryable: true };
}

/**
 * Reports whether a failed read must be surfaced instead of retried.
 *
 * A `401` means the session is gone and a screen must re-establish it, and a non-retryable failure
 * is the server saying the same read cannot succeed later; rereading either would only delay the
 * caller's own handling.
 * @param error Value caught from the read.
 * @returns True when the caller must see the failure rather than a reconnection.
 */
function mustSurface(error: unknown): boolean {
  return error instanceof ApiError && (error.status === 401 || !error.retryable);
}

/**
 * Reports whether an operation state ends the operation without a presentable result.
 * @param state State the summary published.
 * @returns True for the four non-success outcomes.
 */
function isTerminalOutcome(state: OperationState): state is TerminalOutcome {
  return (
    state === "partial" ||
    state === "needs_input" ||
    state === "failed" ||
    state === "interrupted"
  );
}

/**
 * Builds the versioned path of one journey's operation collection.
 * @param journeyId Journey the operations belong to, encoded into one path segment.
 * @returns The concrete path the request is sent to.
 */
function operationsPath(journeyId: string): string {
  return OPERATIONS_TEMPLATE.replace(JOURNEY_PARAM, encodeURIComponent(journeyId));
}

/**
 * Builds the versioned path of one operation's status summary.
 * @param journeyId Journey the operation belongs to.
 * @param runId Operation identifier, encoded into one path segment.
 * @returns The concrete path the request is sent to.
 */
function operationPath(journeyId: string, runId: string): string {
  return OPERATION_TEMPLATE.replace(JOURNEY_PARAM, encodeURIComponent(journeyId)).replace(
    RUN_PARAM,
    encodeURIComponent(runId),
  );
}

/**
 * Builds the versioned path of one operation's explicit retry.
 * @param journeyId Journey the operation belongs to.
 * @param runId Operation identifier, encoded into one path segment.
 * @returns The concrete path the request is sent to.
 */
function retryPath(journeyId: string, runId: string): string {
  return RETRY_TEMPLATE.replace(JOURNEY_PARAM, encodeURIComponent(journeyId)).replace(
    RUN_PARAM,
    encodeURIComponent(runId),
  );
}

/**
 * Body of one operation start, exactly as the generated start operation documents it.
 *
 * The generated request body is the authority: a member this client would have to invent is a
 * compile error here rather than a payload the server has to reject.
 */
type StartRequestBody =
  paths["/api/v1/journeys/{journey_id}/analysis-operations"]["post"]["requestBody"]["content"]["application/json"];

/**
 * Builds the body of one start, member by member from the caller's own intent.
 * @param intent The analysis asked for and the saved sources it reads.
 * @returns The body the start route documents, member for member.
 */
function startBody(intent: StartIntent): StartRequestBody {
  if (intent.kind === "job") {
    return { schema_version: 1, kind: intent.kind, source_id: intent.sourceId };
  }
  return {
    schema_version: 1,
    kind: intent.kind,
    job_source_id: intent.jobSourceId,
    candidate_source_id: intent.candidateSourceId,
  };
}

/**
 * Reports that the caller aborted one attempt.
 * @param signal Signal the attempt belongs to.
 * @returns True when no further work may be done for this attempt.
 */
function aborted(signal: AbortSignal): boolean {
  return signal.aborted;
}

/** What one attempt at the status read reported. */
type StatusRead =
  | {
      /** The read returned this run's status summary. */
      readonly kind: "summary";
      /** The document as the route published it, already narrowed to the published shape. */
      readonly summary: AnalysisOperationSummary;
    }
  | {
      /** The caller aborted before or during the read. */
      readonly kind: "aborted";
    }
  | {
      /** The read failed, which a poll treats as a reconnection rather than as an outcome. */
      readonly kind: "failed";
      /** What the failed read reported. */
      readonly failure: StatusReadFailure;
    };

/** What one attempt at the result read reported. */
type ResultRead =
  | {
      /** The read returned an identifier the caller can render. */
      readonly kind: "result";
      /** The identifier to render. */
      readonly resultId: string;
    }
  | {
      /** The caller aborted before or during the read. */
      readonly kind: "aborted";
    }
  | {
      /** The read failed, which is a reconnection and not a failed operation. */
      readonly kind: "failed";
      /** What the failed read reported. */
      readonly failure: StatusReadFailure;
    };

/** One request that may still be in flight, and the exact activation it belongs to. */
type InFlightRequest = {
  /** Identity of the route and body, so an unrelated activation is never joined to it. */
  readonly signature: string;
  /** The caller's replay key, which this client never replaces. */
  readonly key: string;
  /** The request itself, shared with every activation that repeats this one. */
  readonly request: Promise<AnalysisOperationSummary>;
};

/**
 * Starts, reads and reattaches to one journey's analysis operations.
 *
 * Build one instance per mounted screen and abort it on unmount or when the learner changes the
 * inputs; two screens must not share an instance, because the remembered revisions are per run and
 * the result is read once. All four callers take an `AbortSignal`, so a route change cancels a read
 * rather than leaving it to complete against a page that is gone.
 */
export class AnalysisOperationClient {
  readonly #journeyId: string;

  readonly #csrfToken: string;

  readonly #fetch: typeof fetch;

  readonly #sleep: (ms: number, signal: AbortSignal) => Promise<void>;

  readonly #backoffMs: readonly number[];

  /** The start or retry in flight, reused only for the same route, body and key. */
  #inFlight: InFlightRequest | null = null;

  /** Newest summary delivered for each run, which is the ordering reference for a reread. */
  readonly #delivered = new Map<string, AnalysisOperationSummary>();

  /** Result identifier read for each completed run, so a later poll never reads it again. */
  readonly #results = new Map<string, string>();

  /**
   * Builds one client for a single journey.
   * @param options Journey, session token and the transport, clock, wait and schedule overrides.
   */
  constructor(options: AnalysisClientOptions) {
    this.#journeyId = options.journeyId;
    this.#csrfToken = options.csrfToken;
    this.#fetch = options.fetchImpl ?? ((input, init) => fetch(input, init));
    this.#sleep = options.sleep ?? (() => Promise.resolve());
    this.#backoffMs = options.backoffMs ?? DEFAULT_BACKOFF_MS;
  }

  /**
   * Starts one operation under the caller's replay key.
   *
   * A repeated activation of the same intent with the same key joins the request already in flight
   * instead of sending a second one, and an activation whose key the server has already bound to a
   * different body is refused by the server as `IDEMPOTENCY_CONFLICT`, which this call throws. The
   * key is never minted or replaced here.
   * @param intent Which analysis to run and the saved sources it reads.
   * @param idempotencyKey The caller's replay key for this activation.
   * @param signal Aborts the request when the learner leaves the screen.
   * @returns The queued summary the `202` envelope carries.
   * @throws ApiError With `IDEMPOTENCY_CONFLICT` or `STALE_VERSION` when the key or the inputs
   * conflict, `UNAUTHENTICATED` when the session has expired, `ACCESS_DENIED` for a rejected CSRF
   * token, and `INTERNAL` when the response is unreadable.
   */
  start(
    intent: StartIntent,
    idempotencyKey: string,
    signal: AbortSignal,
  ): Promise<AnalysisOperationSummary> {
    const body = startBody(intent);
    return this.#send(
      JSON.stringify(["start", this.#journeyId, body]),
      idempotencyKey,
      () => this.#post(operationsPath(this.#journeyId), body, idempotencyKey, signal),
    );
  }

  /**
   * Reads one operation's status summary.
   *
   * The document is returned as the route published it, including a run this caller is not
   * following: `poll` is what compares `run_id` and `revision`, so a stray answer is ignored there
   * rather than thrown here.
   * @param runId Operation to read.
   * @param signal Aborts the read.
   * @returns The summary, member by member proved.
   * @throws ApiError With `NOT_FOUND` for an unknown or foreign identifier, `UNAUTHENTICATED` when
   * the session has expired, and `INTERNAL` when the response is unreadable.
   */
  async readStatus(runId: string, signal: AbortSignal): Promise<AnalysisOperationSummary> {
    const response = await requestJson(this.#fetch, operationPath(this.#journeyId, runId), {
      method: "GET",
      headers: { Accept: "application/json" },
      signal,
    });
    return summaryOf(response);
  }

  /**
   * Reads the latest operation of one kind, which is how a reload reattaches.
   *
   * The route is the only way back to an operation whose handle the browser did not keep, so nothing
   * is stored for that purpose. The contract answers a scoped `404` — the same failure envelope an
   * unknown or foreign journey gets — when the journey holds no operation of that kind, and that
   * answer means "reattach to nothing": it resolves null rather than throwing, because a journey
   * with no operation is an idle page and not a failure. A `200` that carried no document is not
   * that answer and is refused as unreadable, so an empty payload can never pass for an absence. A
   * caller compares the summary's pinned inputs with the selection on screen — `intentKeyOf` states
   * that comparison — before treating it as its own.
   * @param kind Which analysis to look for.
   * @param signal Aborts the read.
   * @returns The latest summary, or null when the route answered that the journey has none.
   * @throws ApiError With `UNAUTHENTICATED` when the session has expired, `INVALID_DOCUMENT` when
   * the kind is not one the route accepts, and `INTERNAL` when the response is unreadable.
   */
  async latest(kind: AnalysisKind, signal: AbortSignal): Promise<AnalysisOperationSummary | null> {
    const query = `?kind=${encodeURIComponent(kind)}`;
    try {
      const response = await requestJson(
        this.#fetch,
        `${operationsPath(this.#journeyId)}${query}`,
        { method: "GET", headers: { Accept: "application/json" }, signal },
      );
      return summaryOf(response);
    } catch (error: unknown) {
      // The scoped 404 is the contract's own absence, and a build without the route answers the
      // same status; either way there is nothing to reattach to and the page stays idle.
      if (error instanceof ApiError && error.status === 404) {
        return null;
      }
      throw error;
    }
  }

  /**
   * Asks the server for one new attempt at a decided operation.
   *
   * This is the only way a retry begins, and a screen calls it from the learner's own explicit
   * action: polling never retries. The key must be fresh for a new attempt, because the server binds
   * it to this request; replaying the same key returns the attempt it already created.
   * @param runId Operation to retry.
   * @param idempotencyKey The caller's replay key for this explicit action.
   * @param signal Aborts the request.
   * @returns The queued summary of the new attempt.
   * @throws ApiError With `IDEMPOTENCY_CONFLICT` when the key was already used for another body,
   * `POLICY_REJECTED` when the operation's state is not eligible for a retry, `NOT_FOUND` when the
   * operation or its inputs are gone, and `INTERNAL` when the response is unreadable.
   */
  retry(
    runId: string,
    idempotencyKey: string,
    signal: AbortSignal,
  ): Promise<AnalysisOperationSummary> {
    return this.#send(
      JSON.stringify(["retry", this.#journeyId, runId]),
      idempotencyKey,
      () => this.#post(retryPath(this.#journeyId, runId), undefined, idempotencyKey, signal),
    );
  }

  /**
   * Follows one operation until it is readable, decided or abandoned.
   *
   * Each iteration reads the status, delivers a summary only when it is this run's and newer than
   * the last one delivered, and then waits. A complete summary authorises the result read, which is
   * attempted until it succeeds or the budget is spent; a terminal summary ends the poll. A read
   * failure is reported and reread with backoff, so a temporary fault never becomes a failed
   * operation on screen.
   * @param runId Operation to follow.
   * @param signal Aborts the poll; the outcome is `aborted` and no handler is called afterwards.
   * @param handlers The callbacks this poll reports through.
   * @returns The closed outcome a screen renders from.
   * @throws ApiError For a `401` or any non-retryable failure, which rereading cannot resolve, and
   * for a response that is not the documented envelope or summary.
   */
  async poll(
    runId: string,
    signal: AbortSignal,
    handlers: PollHandlers,
  ): Promise<PollOutcome> {
    const alreadyRead = this.#results.get(runId);
    const alreadyDelivered = this.#delivered.get(runId);
    if (alreadyRead !== undefined && alreadyDelivered !== undefined) {
      // The result of this run was read once already; a later poll reports it and reads nothing.
      return { kind: "ready", summary: alreadyDelivered, resultId: alreadyRead };
    }
    // One connection's state: the failures that have not been forgiven by an accepted read yet, and
    // the delay the next wait uses, which advances only on a failure.
    const failures: StatusReadFailure[] = [];
    let delayIndex = 0;
    let complete: AnalysisOperationSummary | null = null;
    for (;;) {
      if (aborted(signal)) {
        return { kind: "aborted" };
      }
      if (complete === null) {
        const read = await this.#readOnce(runId, signal);
        if (read.kind === "aborted") {
          return { kind: "aborted" };
        }
        if (read.kind === "failed") {
          failures.push(read.failure);
          handlers.onStatusFailure(read.failure, failures.length);
          if (failures.length >= this.#maxAttempts) {
            return this.#exhausted(runId, failures);
          }
          await this.#sleep(this.#delayFor(delayIndex), signal);
          delayIndex += 1;
          continue;
        }
        // A read that worked resets the budget, so only consecutive failures spend it.
        failures.length = 0;
        delayIndex = 0;
        const summary = read.summary;
        if (!this.#isFresh(runId, summary)) {
          // A foreign run, or a revision already delivered, is not new information: keep polling.
          await this.#sleep(this.#delayFor(delayIndex), signal);
          continue;
        }
        this.#delivered.set(runId, summary);
        handlers.onSummary(summary);
        if (aborted(signal)) {
          return { kind: "aborted" };
        }
        if (isTerminalOutcome(summary.state)) {
          if (summary.retryable) {
            handlers.onRetryableTerminal?.(summary);
          }
          return { kind: "terminal", summary, outcome: summary.state };
        }
        if (summary.state === "complete") {
          // Reading the result is the next step and the only way this poll can report ready.
          complete = summary;
          continue;
        }
        await this.#sleep(this.#delayFor(delayIndex), signal);
        continue;
      }
      const read = await this.#readResultOnce(complete, signal, handlers);
      if (read.kind === "aborted") {
        return { kind: "aborted" };
      }
      if (read.kind === "result") {
        this.#results.set(runId, read.resultId);
        return { kind: "ready", summary: complete, resultId: read.resultId };
      }
      // A result that could not be read is a reconnection, not a failed operation.
      failures.push(read.failure);
      handlers.onStatusFailure(read.failure, failures.length);
      if (failures.length >= this.#maxAttempts) {
        return this.#exhausted(runId, failures);
      }
      await this.#sleep(this.#delayFor(delayIndex), signal);
      delayIndex += 1;
    }
  }

  /**
   * Returns the wait before the next read, clamped to the module's ceiling.
   * @param index How many consecutive failed reads have already happened.
   * @returns The requested delay in milliseconds, within `0…5000`.
   */
  #delayFor(index: number): number {
    const delays = this.#backoffMs;
    const position = Math.min(Math.max(index, 0), Math.max(delays.length - 1, 0));
    const scheduled = delays[position] ?? MAX_DELAY_MS;
    return Math.max(0, Math.min(scheduled, MAX_DELAY_MS));
  }

  /**
   * Reports how many reads one connection may attempt before it is exhausted.
   * @returns One attempt more than the number of scheduled delays, six for the default schedule.
   */
  get #maxAttempts(): number {
    return this.#backoffMs.length + 1;
  }

  /**
   * Reports whether a summary is this run's and newer than the newest one already delivered.
   * @param runId Operation the poll follows.
   * @param summary Summary the status route published.
   * @returns True when the summary may be delivered.
   */
  #isFresh(runId: string, summary: AnalysisOperationSummary): boolean {
    if (summary.run_id !== runId) {
      return false;
    }
    const delivered = this.#delivered.get(runId);
    return delivered === undefined || summary.revision > delivered.revision;
  }

  /**
   * Builds the outcome of a connection whose budget is spent.
   * @param runId Operation the poll followed.
   * @param failures The failures that spent the budget.
   * @returns The reconnecting outcome, carrying the last summary this instance delivered.
   */
  #exhausted(runId: string, failures: readonly StatusReadFailure[]): PollOutcome {
    return {
      kind: "reconnecting_exhausted",
      summary: this.#delivered.get(runId) ?? null,
      failures: [...failures],
    };
  }

  /**
   * Reads one status summary, reporting a failure as a value rather than as an exception.
   *
   * A `401` and any non-retryable failure are rethrown, because rereading cannot resolve them and
   * the caller has its own handling; every other failure is a reconnection the poll retries.
   * @param runId Operation the poll follows.
   * @param signal Aborts the read.
   * @returns The summary, an abort, or the failure that makes this a reconnection.
   * @throws ApiError For a `401` or another non-retryable failure.
   */
  async #readOnce(runId: string, signal: AbortSignal): Promise<StatusRead> {
    if (aborted(signal)) {
      return { kind: "aborted" };
    }
    try {
      const summary = await this.readStatus(runId, signal);
      return aborted(signal) ? { kind: "aborted" } : { kind: "summary", summary };
    } catch (error) {
      if (aborted(signal)) {
        return { kind: "aborted" };
      }
      if (mustSurface(error)) {
        throw error;
      }
      return { kind: "failed", failure: statusFailure(error) };
    }
  }

  /**
   * Attempts the result read of one complete operation once.
   * @param summary The complete summary whose result the caller renders.
   * @param signal Aborts the read.
   * @param handlers The callbacks this poll reports through.
   * @returns The identifier read, an abort, or the failure that makes this a reconnection.
   * @throws ApiError For a `401` or another non-retryable failure.
   */
  async #readResultOnce(
    summary: AnalysisOperationSummary,
    signal: AbortSignal,
    handlers: PollHandlers,
  ): Promise<ResultRead> {
    if (aborted(signal)) {
      return { kind: "aborted" };
    }
    try {
      const resultId = await handlers.readResult(summary, signal);
      if (aborted(signal)) {
        return { kind: "aborted" };
      }
      if (!isNonEmptyString(resultId)) {
        // An empty identifier names nothing a screen could render, so it is not a read result.
        return { kind: "failed", failure: { code: null, retryable: true } };
      }
      return { kind: "result", resultId };
    } catch (error) {
      if (aborted(signal)) {
        return { kind: "aborted" };
      }
      if (mustSurface(error)) {
        throw error;
      }
      return { kind: "failed", failure: statusFailure(error) };
    }
  }

  /**
   * Shares one request with every activation that repeats it.
   *
   * The request is registered before it is awaited, so two clicks in one render tick join it, and it
   * is released as soon as it settles — after which a fresh activation starts a new request under
   * the key its caller supplies.
   * @param signature Identity of the route and body being activated.
   * @param key The caller's replay key.
   * @param send Builds the request when no matching one is in flight.
   * @returns The summary the request answered with.
   * @throws ApiError As the underlying request.
   */
  #send(
    signature: string,
    key: string,
    send: () => Promise<AnalysisOperationSummary>,
  ): Promise<AnalysisOperationSummary> {
    const current = this.#inFlight;
    if (current !== null && current.signature === signature && current.key === key) {
      return current.request;
    }
    const request = send();
    this.#inFlight = { signature, key, request };
    /**
     * Releases the in-flight slot, unless a later activation has already replaced it.
     * @returns Nothing.
     */
    const settle = (): void => {
      if (this.#inFlight?.request === request) {
        this.#inFlight = null;
      }
    };
    return request.then(
      (summary) => {
        settle();
        return summary;
      },
      (error: unknown) => {
        settle();
        throw error;
      },
    );
  }

  /**
   * Sends one unsafe JSON write and reads the summary its envelope carries.
   * @param path Versioned path of the route.
   * @param body Body to serialise, or undefined for a route that takes none.
   * @param idempotencyKey The caller's replay key.
   * @param signal Aborts the request.
   * @returns The summary the `202` envelope carries.
   * @throws ApiError As `requestJson`, plus `INTERNAL` for an unreadable summary.
   */
  async #post(
    path: string,
    body: unknown,
    idempotencyKey: string,
    signal: AbortSignal,
  ): Promise<AnalysisOperationSummary> {
    const headers: Record<string, string> = {
      Accept: "application/json",
      "X-CSRF-Token": this.#csrfToken,
      "Idempotency-Key": idempotencyKey,
    };
    if (body !== undefined) {
      headers["Content-Type"] = "application/json";
    }
    const response = await requestJson(this.#fetch, path, {
      method: "POST",
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
      signal,
    });
    return summaryOf(response);
  }
}
