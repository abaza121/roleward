/**
 * Typed same-origin transport for one study session: its lesson, its tutor turns and the passages
 * its citations quote.
 *
 * Seven operations, all taken from `generated.d.ts`: lesson materialisation
 * (`POST /api/v1/journeys/{journey_id}/activities/{activity_id}/lessons`), session start or resume
 * (`POST /api/v1/journeys/{journey_id}/sessions`), a tutor turn (`POST /api/v1/sessions/{session_id}/turns`),
 * the turn operation's status read and its `text/event-stream` read
 * (`GET /api/v1/operations/{run_id}` and `/events`), the scoped passage read
 * (`GET /api/v1/journeys/{journey_id}/passages/{span_id}`) and one exposure
 * (`POST /api/v1/sessions/{session_id}/exposures`). Paths are generated templates and every result
 * member is a generated type, so a field the server renames fails `npm run typecheck` instead of
 * reaching a learner as `undefined`.
 *
 * **Server authority, copied not judged.** This module returns the server's documents as sent: it
 * does not derive a lesson body, choose a rubric criterion, renumber a citation, decide a pack
 * status or classify assistance. The final answer, its citations and its manifest are the
 * `completed` frame's own `turn`; the accumulated provisional deltas are never returned as an
 * answer.
 *
 * **Two readings, one authority.** The stream is one provisional channel and the status route is
 * the polling fallback the contract publishes for a dropped stream. Both read the same committed
 * operation record: `readTutorTurnOperation` is the fallback a caller uses when the stream ends
 * without a terminal frame, and its `turn` is the same validated document the `completed` frame
 * carried. An unrecognised stream frame is dropped here, before any caller could render it.
 *
 * **Session authority.** Each unsafe call takes the session's `X-CSRF-Token` and, where the route
 * documents one, the caller's `Idempotency-Key`, both copied from the caller's in-memory session
 * view. This module reads no storage, no cookie and no URL, and keeps no credential. The passage
 * read is a plain `GET`: the session cookie is what scopes it to the owner and journey, and the
 * response carries the stored excerpt, never the source's raw bytes.
 *
 * **Untrusted frames.** A stream frame is parsed as `unknown` and only a documented delta,
 * completion or failure frame is delivered; anything else — a comment, a heartbeat, a frame from a
 * later contract version — is ignored rather than rendered. The members this module proves are the
 * ones a reader displays; the deliberately narrow proof at the boundary is the same contract
 * `api/client.ts` and `api/notebook.ts` keep, because the payload is produced by this project's own
 * server and re-implementing the whole schema here would duplicate it.
 */
import { ApiError } from "./client";
import type { components, operations, paths } from "./generated";

/** The whole lesson materialisation result: the frozen lesson, its pins and generation provenance. */
export type LessonMaterialisation =
  operations["materialiseActivityLesson"]["responses"][201]["content"]["application/json"]["result"];

/** The frozen lesson record the page renders: body, exercise, citations and the pins it holds. */
export type ActivityLesson = LessonMaterialisation["lesson"];

/** One claim-to-passage citation a lesson or tutor answer declares. */
export type LessonCitation = ActivityLesson["citations"][number];

/** Closed status of the pack a lesson was materialised from. */
export type LessonPackStatus = LessonMaterialisation["pack_status"];

/** The session a start or resume returned, with the frozen lesson, rubric and resumption state. */
export type SessionStart =
  operations["startOrResumeJourneySession"]["responses"][200]["content"]["application/json"]["result"];

/** The session's pinned lesson: the version the conversation keeps reading. */
export type SessionLesson = SessionStart["lesson"];

/** The visible rubric, with every criterion the learner is judged against. */
export type TutorRubric = SessionStart["rubric"];

/** One visible rubric criterion: statement, observable evidence and its two flags. */
export type RubricCriterion = TutorRubric["criteria"][number];

/** The study session record: identifier, status, pins, last-turn pointer and draft. */
export type StudySession = SessionStart["session"];

/** Why a start returned the session it returned: open, unrendered turn or new. */
export type SessionResumption = SessionStart["resumption"];

/** Closed relation of the pinned lesson to the activity's newest stored lesson. */
export type SessionLessonState = SessionStart["lesson_state"];

/** One committed turn: the learner's message or the tutor's validated, cited answer. */
export type TutorTurn = NonNullable<SessionStart["last_turn"]>;

/** An unfinished draft a session keeps across a reload or a dropped stream. */
export type SessionDraft = NonNullable<StudySession["draft"]>;

/** What one accepted tutor turn returns before its stream is read. */
export type TutorTurnAccepted =
  operations["startSessionTutorTurn"]["responses"][202]["content"]["application/json"]["result"];

/** The polling fallback's document: the operation state and the turn, draft or code it holds. */
export type TutorOperation =
  operations["readTutorTurnOperation"]["responses"][200]["content"]["application/json"]["result"];

/** Closed state of one tutor-turn operation. */
export type TurnOperationState = TutorOperation["state"];

/** One stored citation passage, exactly as the derived index holds it. */
export type PassageExcerpt =
  operations["readJourneyPassage"]["responses"][200]["content"]["application/json"]["result"];

/** One recorded or replayed exposure, with the assistance the next attempt must carry. */
export type ExposureReceipt =
  operations["recordSessionExposure"]["responses"][201]["content"]["application/json"]["result"];

/** The published union of provisional, completed and failed stream frames. */
export type TutorStreamFrame = components["schemas"]["TutorTurnStreamFrame"];

/** One provisional chunk of tutor answer text, never authoritative. */
export type TutorTextDeltaFrame = components["schemas"]["TutorTextDeltaFrame"];

/** The one terminal validated frame of a successful stream, carrying the committed turn. */
export type TutorCompletedFrame = components["schemas"]["TutorCompletedFrame"];

/** The one terminal typed refusal of a failed stream. */
export type TutorFailureFrame = components["schemas"]["TutorFailureFrame"];

/** Assistance metadata: how much an answer gives away. */
export type AssistanceLevel = components["schemas"]["AssistanceLevel"];

/** Closed exposure kind one activity can record. */
export type ExposureKind = components["schemas"]["ExposureKind"];

/** Body of the lesson route, exactly as the contract publishes it. */
export type LessonMaterialiseBody =
  operations["materialiseActivityLesson"]["requestBody"]["content"]["application/json"];

/** Body of the session start or resume route. */
export type SessionStartBody =
  operations["startOrResumeJourneySession"]["requestBody"]["content"]["application/json"];

/** Body of one tutor turn: expected index, message and requested assistance. */
export type TutorTurnBody =
  operations["startSessionTutorTurn"]["requestBody"]["content"]["application/json"];

/** Body of the exposure route: kind, lesson version, objective and optional references. */
export type ExposureBody =
  operations["recordSessionExposure"]["requestBody"]["content"]["application/json"];

/** Path template parameter the generated document publishes for a journey segment. */
const JOURNEY_PARAM = "{journey_id}";

/** Path template parameter the generated document publishes for an activity segment. */
const ACTIVITY_PARAM = "{activity_id}";

/** Path template parameter the generated document publishes for a session segment. */
const SESSION_PARAM = "{session_id}";

/** Path template parameter the generated document publishes for an operation segment. */
const RUN_PARAM = "{run_id}";

/** Path template parameter the generated document publishes for a passage segment. */
const SPAN_PARAM = "{span_id}";

/** Path template of one activity's lesson materialisation. */
const LESSONS_PATH: Extract<
  keyof paths,
  `/api/v1/journeys/${string}/activities/${string}/lessons`
> = "/api/v1/journeys/{journey_id}/activities/{activity_id}/lessons";

/** Path template of one journey's session collection. */
const SESSIONS_PATH: Extract<keyof paths, `/api/v1/journeys/${string}/sessions`> =
  "/api/v1/journeys/{journey_id}/sessions";

/** Path template of one session's turn collection. */
const TURNS_PATH: Extract<keyof paths, `/api/v1/sessions/${string}/turns`> =
  "/api/v1/sessions/{session_id}/turns";

/** Path template of one tutor-turn operation's status read. */
const OPERATION_PATH: Extract<keyof paths, `/api/v1/operations/${string}`> =
  "/api/v1/operations/{run_id}";

/** Path template of one tutor-turn operation's event stream. */
const OPERATION_EVENTS_PATH: Extract<keyof paths, `/api/v1/operations/${string}/events`> =
  "/api/v1/operations/{run_id}/events";

/** Path template of one journey's scoped passage read. */
const PASSAGE_PATH: Extract<keyof paths, `/api/v1/journeys/${string}/passages/${string}`> =
  "/api/v1/journeys/{journey_id}/passages/{span_id}";

/** Path template of one session's exposure collection. */
const EXPOSURES_PATH: Extract<keyof paths, `/api/v1/sessions/${string}/exposures`> =
  "/api/v1/sessions/{session_id}/exposures";

/** The four closed assistance values the contract publishes. */
const ASSISTANCE_LEVELS: ReadonlySet<string> = new Set([
  "unassisted",
  "hints",
  "direct_solution",
  "unknown",
]);

/** The two closed turn roles the contract publishes. */
const TURN_ROLES: ReadonlySet<string> = new Set(["learner", "tutor"]);

/** The four closed operation states the contract publishes. */
const OPERATION_STATES: ReadonlySet<string> = new Set([
  "running",
  "complete",
  "interrupted",
  "failed",
]);

/** The two closed citation validation states the contract publishes. */
const CITATION_VALIDATIONS: ReadonlySet<string> = new Set(["validated", "unsupported"]);

/** The three closed citation support states the contract publishes. */
const CITATION_SUPPORTS: ReadonlySet<string> = new Set([
  "supported",
  "unsupported",
  "contradictory",
]);

/** One JSON object parsed from a response, before any member is trusted. */
type JsonObject = Record<string, unknown>;

/**
 * Reports whether a parsed value is a non-null JSON object.
 * @param value Parsed response body, still untrusted.
 * @returns True when members may be read from the value.
 */
function isRecord(value: unknown): value is JsonObject {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/**
 * Reports whether an untrusted member is a non-empty string.
 * @param value Member of a parsed document.
 * @returns True when the value may be rendered or sent as a label.
 */
function isNonEmptyString(value: unknown): value is string {
  return typeof value === "string" && value.length > 0;
}

/**
 * Reports whether an untrusted member is a positive integer.
 * @param value Member of a parsed document.
 * @returns True when the value is an integer of at least one.
 */
function isPositiveInteger(value: unknown): value is number {
  return typeof value === "number" && Number.isInteger(value) && value >= 1;
}

/**
 * Reports whether a parsed response is the shared failure envelope.
 *
 * The check proves the members this module consumes — the discriminant and the error document's
 * code, message, details and retryable flag — rather than restating the generated schema.
 * @param document Parsed response body, still untrusted.
 * @returns True when the document is a failure envelope with a readable error document.
 */
function isFailureDocument(document: unknown): document is {
  status: "failed";
  result: components["schemas"]["OperationFailure"];
} {
  if (!isRecord(document) || document.status !== "failed") {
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
 * @returns True when `status` is `complete` and a `result` member is present.
 */
function isSuccessDocument(document: unknown): document is { status: "complete"; result: unknown } {
  return isRecord(document) && document.status === "complete" && Object.hasOwn(document, "result");
}

/** One parsed response: the status it carried and the result it still has to prove. */
type ParsedResponse = {
 /** HTTP status the response carried. */
 readonly status: number;
 /** `result` member of the success envelope, still typed as `unknown`. */
 readonly result: unknown;
};

/**
 * Sends one request and returns the status and `result` of its success envelope.
 *
 * A documented failure becomes `ApiError` before the status is inspected, because the envelope is
 * the server's own authority on what went wrong; a caller switches on `code` and `retryable` rather
 * than on message text. A body that is neither envelope becomes `INTERNAL` with a fixed message, so
 * a proxy's HTML error page is never rendered as a lesson or a turn.
 * @param path Versioned path below the API base, built from a generated template.
 * @param init Method, headers, body and signal of the request.
 * @returns The status and the still-untrusted result of the success envelope.
 * @throws ApiError For a documented failure envelope, an unenveloped non-ok response, or a body that
 * is not the documented success envelope.
 */
async function request(path: string, init: RequestInit): Promise<ParsedResponse> {
  const response = await fetch(path, init);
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
  if (!isSuccessDocument(document)) {
    throw ApiError.unreadable(response.status);
  }
  return { status: response.status, result: document.result };
}

/**
 * Builds a failure for a response whose body is not the success envelope.
 * @param response The response that carried a non-JSON or non-ok status.
 * @returns The typed failure the caller reports.
 */
async function failureFrom(response: Response): Promise<ApiError> {
  let document: unknown;
  try {
    document = await response.json();
  } catch {
    // A stream that failed before writing JSON has no envelope to read; the status is all there is.
    document = undefined;
  }
  return isFailureDocument(document)
    ? new ApiError(response.status, document.result)
    : ApiError.unreadable(response.status);
}

/**
 * Builds the versioned path of one activity's lesson materialisation.
 * @param journeyId Journey the activity belongs to.
 * @param activityId Activity the lesson is materialised for.
 * @returns The concrete path the request is sent to.
 */
function lessonsPath(journeyId: string, activityId: string): string {
  return LESSONS_PATH.replace(JOURNEY_PARAM, encodeURIComponent(journeyId)).replace(
    ACTIVITY_PARAM,
    encodeURIComponent(activityId),
  );
}

/**
 * Builds the versioned path of one journey's session collection.
 * @param journeyId Journey the session is started or resumed inside.
 * @returns The concrete path the request is sent to.
 */
function sessionsPath(journeyId: string): string {
  return SESSIONS_PATH.replace(JOURNEY_PARAM, encodeURIComponent(journeyId));
}

/**
 * Builds the versioned path of one session's turn collection.
 * @param sessionId Session the turn belongs to.
 * @returns The concrete path the request is sent to.
 */
function turnsPath(sessionId: string): string {
  return TURNS_PATH.replace(SESSION_PARAM, encodeURIComponent(sessionId));
}

/**
 * Builds the versioned path of one tutor-turn operation's status read.
 * @param runId Operation identifier the accepted turn returned.
 * @returns The concrete path the request is sent to.
 */
function operationPath(runId: string): string {
  return OPERATION_PATH.replace(RUN_PARAM, encodeURIComponent(runId));
}

/**
 * Builds the versioned path of one tutor-turn operation's event stream.
 * @param runId Operation identifier the accepted turn returned.
 * @returns The concrete path the stream is read from.
 */
function operationEventsPath(runId: string): string {
  return OPERATION_EVENTS_PATH.replace(RUN_PARAM, encodeURIComponent(runId));
}

/**
 * Builds the versioned path of one journey's scoped passage read.
 * @param journeyId Journey the passage is stored for.
 * @param spanId Passage identifier a citation names.
 * @returns The concrete path the request is sent to.
 */
function passagePath(journeyId: string, spanId: string): string {
  return PASSAGE_PATH.replace(JOURNEY_PARAM, encodeURIComponent(journeyId)).replace(
    SPAN_PARAM,
    encodeURIComponent(spanId),
  );
}

/**
 * Builds the versioned path of one session's exposure collection.
 * @param sessionId Session the exposure happened in.
 * @returns The concrete path the request is sent to.
 */
function exposuresPath(sessionId: string): string {
  return EXPOSURES_PATH.replace(SESSION_PARAM, encodeURIComponent(sessionId));
}

/**
 * Reports whether an untrusted member carries the citation members this page displays.
 * @param value Member of a parsed turn, still untrusted.
 * @returns True when the value may be rendered as a citation marker.
 */
function isCitationLike(value: unknown): value is LessonCitation {
  if (!isRecord(value)) {
    return false;
  }
  const support = value.support;
  const displayLocator = value.display_locator;
  return (
    isNonEmptyString(value.span_id) &&
    isNonEmptyString(value.snapshot_id) &&
    isNonEmptyString(value.pack_id) &&
    isPositiveInteger(value.pack_version) &&
    typeof value.claim_start === "number" &&
    Number.isInteger(value.claim_start) &&
    typeof value.claim_end === "number" &&
    Number.isInteger(value.claim_end) &&
    typeof value.validation === "string" &&
    CITATION_VALIDATIONS.has(value.validation) &&
    (support === undefined ||
      support === null ||
      (typeof support === "string" && CITATION_SUPPORTS.has(support))) &&
    (displayLocator === undefined || displayLocator === null || typeof displayLocator === "string")
  );
}

/**
 * Reports whether an untrusted member carries the turn members this page displays.
 *
 * The proof covers the index, role, text, assistance and citations — the values a turn is rendered
 * from — and not the retrieval manifest, which this page never prints. The cast therefore asserts
 * the generated `TutorTurn` type for a document whose displayed members were just proved, the same
 * deliberate narrowing the other typed modules use at a network boundary.
 * @param value Member of a parsed frame or operation, still untrusted.
 * @returns True when the value may be rendered as a committed turn.
 */
function isTurnLike(value: unknown): value is TutorTurn {
  if (!isRecord(value)) {
    return false;
  }
  const assistance = value.assistance;
  const role = value.role;
  const citations = value.citations;
  return (
    isNonEmptyString(value.session_id) &&
    isPositiveInteger(value.index) &&
    typeof role === "string" &&
    TURN_ROLES.has(role) &&
    typeof value.text === "string" &&
    typeof assistance === "string" &&
    ASSISTANCE_LEVELS.has(assistance) &&
    Array.isArray(citations) &&
    citations.every((entry: unknown) => isCitationLike(entry))
  );
}

/**
 * Reports whether an untrusted member carries the retained draft members this page displays.
 * @param value Member of a parsed operation, still untrusted.
 * @returns True when the value may be rendered as a retained draft.
 */
function isDraftLike(value: unknown): value is SessionDraft {
  if (!isRecord(value)) {
    return false;
  }
  const role = value.role;
  return (
    typeof role === "string" &&
    TURN_ROLES.has(role) &&
    typeof value.text === "string" &&
    typeof value.interrupted === "boolean"
  );
}

/**
 * Reports whether a parsed stream frame is one of the three published frame documents.
 *
 * Only a recognised frame reaches a caller; an unknown `event`, a heartbeat or a frame whose
 * displayed members are absent is dropped here rather than rendered. The frame's own `event`
 * member decides the branch, so an SSE `event:` line cannot relabel its data.
 * @param value Parsed frame document, still untrusted.
 * @returns True when the value is a typed delta, completed or failure frame.
 */
function isTutorStreamFrame(value: unknown): value is TutorStreamFrame {
  if (!isRecord(value) || value.schema_version !== 1) {
    return false;
  }
  switch (value.event) {
    case "text_delta":
      return isPositiveInteger(value.ordinal) && typeof value.text === "string";
    case "completed":
      return typeof value.replayed === "boolean" && isTurnLike(value.turn);
    case "error":
      return isNonEmptyString(value.code) && typeof value.message === "string";
    default:
      return false;
    }
  }

/**
 * Reports whether a parsed operation document carries the branches this page reads.
 *
 * The branch members are exclusive in the contract, so the check requires the member each state
 * publishes: a committed turn for `complete`, a retained draft for `interrupted` and a typed code
 * for `failed`. A running operation carries none of the three and nothing is rendered from it.
 * @param value Parsed payload, still untrusted.
 * @returns True when the value may be rendered as a tutor operation.
 */
function isTurnOperation(value: unknown): value is TutorOperation {
  if (!isRecord(value)) {
    return false;
  }
  const state = value.state;
  if (typeof state !== "string" || !OPERATION_STATES.has(state)) {
    return false;
  }
  if (!isNonEmptyString(value.run_id) || !isNonEmptyString(value.session_id)) {
    return false;
  }
  if (typeof value.replayed !== "boolean") {
    return false;
  }
  if (state === "complete") {
    return isTurnLike(value.turn);
  }
  if (state === "interrupted") {
    return value.draft === undefined || value.draft === null || isDraftLike(value.draft);
  }
  if (state === "failed") {
    return (
      value.error_code === undefined ||
      value.error_code === null ||
      typeof value.error_code === "string"
    );
  }
  return true;
}

/**
 * Materialises or replays the lesson one activity's pack carries.
 *
 * A replayed pin set returns the stored lesson without a model call, so a reload asks again and
 * receives the committed version; `accept_limited_pack` is the learner's explicit acceptance of a
 * limited pack and is never inferred here.
 * @param options Journey and activity from the caller's scope, the materialisation body and the
 * session token the route requires in `X-CSRF-Token`.
 * @returns The materialised or replayed lesson with its pins and provenance.
 * @throws ApiError With `NOT_FOUND` for an activity or pack this session cannot see,
 * `STALE_VERSION` or `IDEMPOTENCY_CONFLICT` (409), `PAYLOAD_TOO_LARGE` (413),
 * `UNSUPPORTED_MEDIA_TYPE` (415), `INVALID_DOCUMENT` (422) for a body the route refuses,
 * `INVALID_MODEL_OUTPUT` (502) or `PROVIDER_UNAVAILABLE` (503), `UNAUTHENTICATED` (401),
 * `ACCESS_DENIED` (403) for a rejected CSRF token, or `INTERNAL` for an unreadable response.
 */
export async function materialiseLesson(options: {
  readonly journeyId: string;
  readonly activityId: string;
  readonly body: LessonMaterialiseBody;
  readonly csrfToken: string;
}): Promise<LessonMaterialisation> {
  const response = await request(lessonsPath(options.journeyId, options.activityId), {
    method: "POST",
    headers: {
      Accept: "application/json",
      "Content-Type": "application/json",
      "X-CSRF-Token": options.csrfToken,
    },
    body: JSON.stringify(options.body),
  });
  // The envelope check proves the discriminant; the payload is the generated result document.
  return response.result as LessonMaterialisation;
}

/**
 * Starts the activity's session, or resumes the latest one that is still resumable.
 *
 * The runtime decides whether the session is new, open or holds a complete-but-unrendered turn, and
 * re-reads the committed turn and draft from its own records. Nothing is stored by a caller, so a
 * reload reissues this call and receives the same session with its restored exchange.
 * @param options Journey from the caller's scope, the activity, lesson version and pack version the
 * session starts on, and the session token the route requires in `X-CSRF-Token`.
 * @returns The session, its pinned lesson, its rubric and the resumption it reported.
 * @throws ApiError With `NOT_FOUND` for an activity, lesson or pack this session cannot see,
 * `STALE_VERSION` or `IDEMPOTENCY_CONFLICT` (409), `PAYLOAD_TOO_LARGE` (413),
 * `UNSUPPORTED_MEDIA_TYPE` (415), `INVALID_DOCUMENT` (422), `UNAUTHENTICATED` (401),
 * `ACCESS_DENIED` (403) for a rejected CSRF token, or `INTERNAL` for an unreadable response.
 */
export async function startOrResumeSession(options: {
  readonly journeyId: string;
  readonly body: SessionStartBody;
  readonly csrfToken: string;
}): Promise<SessionStart> {
  const response = await request(sessionsPath(options.journeyId), {
    method: "POST",
    headers: {
      Accept: "application/json",
      "Content-Type": "application/json",
      "X-CSRF-Token": options.csrfToken,
    },
    body: JSON.stringify(options.body),
  });
  // The envelope check proves the discriminant; the payload is the generated session result.
  return response.result as SessionStart;
}

/**
 * Accepts one tutor turn for the session and returns the operation handle it allocated.
 *
 * The body states the turn index the learner expects, the message and the assistance requested;
 * neither this module nor the caller supplies an answer, a citation or a manifest. The replay key is
 * the caller's, so a retry of the same logical turn replays the accepted operation.
 * @param options Session the turn belongs to, the turn body, the session token and the caller's
 * `Idempotency-Key`.
 * @returns The operation handle whose stream and status the turn is read from.
 * @throws ApiError With `NOT_FOUND` for a session this caller cannot see, `STALE_VERSION` (409) when
 * the session moved on, `INVALID_DOCUMENT` (422) for a message or assistance the contract refuses,
 * `UNAUTHENTICATED` (401), `ACCESS_DENIED` (403) for a rejected CSRF token, or `INTERNAL` for an
 * unreadable response.
 */
export async function startTutorTurn(options: {
  readonly sessionId: string;
  readonly body: TutorTurnBody;
  readonly csrfToken: string;
  readonly idempotencyKey: string;
}): Promise<TutorTurnAccepted> {
  const response = await request(turnsPath(options.sessionId), {
    method: "POST",
    headers: {
      Accept: "application/json",
      "Content-Type": "application/json",
      "X-CSRF-Token": options.csrfToken,
      "Idempotency-Key": options.idempotencyKey,
    },
    body: JSON.stringify(options.body),
  });
  // The envelope check proves the discriminant; the payload is the generated accepted-turn result.
  return response.result as TutorTurnAccepted;
}

/**
 * Reads one tutor-turn operation, the authoritative record of the turn it did or did not commit.
 *
 * This is the polling fallback: a stream that drops or cannot be read is answered by this read
 * until `state` is no longer `running`, and the document it returns is the same validated record the
 * terminal stream frame carried. A payload whose displayed members are absent is reported as
 * unreadable rather than rendered.
 * @param runId Operation identifier the accepted turn returned.
 * @param signal Abort signal the read is cancelled with when the caller unmounts.
 * @returns The operation's closed state with its turn, draft or typed code.
 * @throws ApiError With `NOT_FOUND` for an operation this caller cannot see, `INVALID_DOCUMENT` (422)
 * for a run identifier or stored record that no longer decodes, or `INTERNAL` for an unreadable body.
 */
export async function readTutorTurnOperation(
  runId: string,
  signal?: AbortSignal,
): Promise<TutorOperation> {
  const response = await request(operationPath(runId), {
    method: "GET",
    headers: { Accept: "application/json" },
    signal,
  });
  if (!isTurnOperation(response.result)) {
    throw ApiError.unreadable(response.status);
  }
  return response.result;
}

/** Options of one event-stream read. */
export type TutorStreamOptions = {
  /** Operation identifier the accepted turn returned. */
  readonly runId: string;
  /** Abort signal the read is cancelled with when the caller unmounts. */
  readonly signal?: AbortSignal;
  /** Receives every recognised frame in the order the stream emitted it. */
  readonly onFrame: (frame: TutorStreamFrame) => void;
};

/** What one stream read ended with: a terminal frame, or a closed stream without one. */
export type TutorStreamOutcome = {
  /** True when a `completed` or `error` frame was delivered before the stream ended. */
  readonly terminal: boolean;
};

/**
 * Reads the one SSE stream of a tutor-turn operation and delivers its recognised frames.
 *
 * Each SSE block's `data` lines are joined and parsed as one JSON frame document; an `event:` line
 * never overrides the frame's own `event` member, and a block with no data, an unparseable document
 * or an unrecognised frame is dropped. A frame is delivered to the callback the moment its block
 * completes, so `text_delta` text can be shown provisionally while its deltas arrive. The returned
 * outcome states whether a terminal frame was seen: when it was not, the caller polls
 * `readTutorTurnOperation`, because a dropped stream commits nothing a delta has shown.
 * @param options Operation identifier, abort signal and the frame callback.
 * @returns Whether a terminal frame was delivered before the stream closed.
 * @throws ApiError When the route itself fails before a stream starts, with the envelope's typed
 * code; the caller treats that exactly as a dropped stream and polls the status route.
 */
export async function streamTutorTurn(
  options: TutorStreamOptions,
): Promise<TutorStreamOutcome> {
  const response = await fetch(operationEventsPath(options.runId), {
    method: "GET",
    headers: { Accept: "text/event-stream" },
    signal: options.signal,
  });
  if (!response.ok) {
    throw await failureFrom(response);
  }
  const body = response.body;
  if (body === null) {
    throw ApiError.unreadable(response.status);
  }
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let terminal = false;
  try {
    for (;;) {
      const chunk = await reader.read();
      if (chunk.done) {
        break;
      }
      // Normalise the line endings once per chunk, then split whole blocks off the buffer.
      buffer += decoder.decode(chunk.value, { stream: true }).replace(/\r\n/g, "\n");
      const blocks = buffer.split("\n\n");
      buffer = blocks.pop() ?? "";
      for (const block of blocks) {
        const frame = parseStreamFrame(block);
        if (frame === null) {
          continue;
        }
        terminal ||= frame.event === "completed" || frame.event === "error";
        options.onFrame(frame);
      }
    }
    // A stream that ends without a trailing blank line still has one last block to read.
    const trailing = parseStreamFrame(buffer);
    if (trailing !== null) {
      terminal ||= trailing.event === "completed" || trailing.event === "error";
      options.onFrame(trailing);
    }
  } finally {
    // The lock is released whatever happened, so a caller's later cancel cannot deadlock.
    reader.releaseLock();
  }
  return { terminal };
}

/**
 * Parses one SSE block into a recognised frame, or null when it carries nothing renderable.
 * @param block One complete SSE block between two blank lines.
 * @returns The typed frame, or null for a comment, a non-JSON document or an unknown frame.
 */
function parseStreamFrame(block: string): TutorStreamFrame | null {
  const data: string[] = [];
  for (const line of block.split("\n")) {
    if (!line.startsWith("data:")) {
      continue;
    }
    // The SSE grammar strips exactly one leading space after the field's colon.
    data.push(line.startsWith("data: ") ? line.slice(6) : line.slice(5));
  }
  if (data.length === 0) {
    return null;
  }
  let document: unknown;
  try {
    document = JSON.parse(data.join("\n"));
  } catch {
    return null;
  }
  return isTutorStreamFrame(document) ? document : null;
}

/**
 * Reads the exact stored passage one citation names inside the owner and journey scope.
 *
 * The read is the only place a citation's quoted excerpt is obtained: the response is the stored
 * row's own text, locator, snapshot version, hash and creation instant, never a re-fetch of the
 * source. A `NOT_FOUND` is the documented answer for an unknown span, another journey's span and
 * another owner's span alike, and the caller must render that state rather than substitute a
 * different passage.
 * @param options Journey and passage identifiers from the caller's scope, and the abort signal.
 * @returns The stored excerpt exactly as the index holds it.
 * @throws ApiError With `NOT_FOUND` (404) for a passage this journey has not stored,
 * `INVALID_DOCUMENT` (422) for a span identifier or stored row that no longer decodes,
 * `UNAUTHENTICATED` (401), or `INTERNAL` for an unreadable response.
 */
export async function readJourneyPassage(options: {
  readonly journeyId: string;
  readonly spanId: string;
  readonly signal?: AbortSignal;
}): Promise<PassageExcerpt> {
  const response = await request(passagePath(options.journeyId, options.spanId), {
    method: "GET",
    headers: { Accept: "application/json" },
    signal: options.signal,
  });
  // The envelope check proves the discriminant; the payload is the generated passage document.
  return response.result as PassageExcerpt;
}

/**
 * Records one exposure: the learner saw a hint, the direct solution or the finished lesson.
 *
 * The body names the closed kind, the exact lesson version and the objective the learner saw. The
 * replay key is the caller's, so a retry of the same view replays the committed exposure instead of
 * appending a second event; the receipt's `replayed` member says which one happened.
 * @param options Session the exposure happened in, the exposure body, the session token and the
 * caller's `Idempotency-Key`.
 * @returns The committed or replayed exposure with the assistance the next attempt must carry.
 * @throws ApiError With `NOT_FOUND` for a session this caller cannot see, `STALE_VERSION` (409) when
 * the session or lesson moved on, `INVALID_DOCUMENT` (422) for an unknown objective or kind,
 * `UNAUTHENTICATED` (401), `ACCESS_DENIED` (403) for a rejected CSRF token, or `INTERNAL` for an
 * unreadable response.
 */
export async function recordSessionExposure(options: {
  readonly sessionId: string;
  readonly body: ExposureBody;
  readonly csrfToken: string;
  readonly idempotencyKey: string;
}): Promise<ExposureReceipt> {
  const response = await request(exposuresPath(options.sessionId), {
    method: "POST",
    headers: {
      Accept: "application/json",
      "Content-Type": "application/json",
      "X-CSRF-Token": options.csrfToken,
      "Idempotency-Key": options.idempotencyKey,
    },
    body: JSON.stringify(options.body),
  });
  // The envelope check proves the discriminant; the payload is the generated exposure receipt.
  return response.result as ExposureReceipt;
}
