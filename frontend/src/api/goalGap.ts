/**
 * Typed same-origin seam over one journey's goal gap (ADR-014 §4; D-26, D-27).
 *
 * One operation, not yet published by `generated.d.ts`: the gap read
 * (`GET /api/v1/journeys/{journey_id}/goal-gap`). I5.10 publishes the route on the unmounted goal
 * router, so the path is a typed constant below naming its publisher instead of a string invented at
 * the call site. W5.09b replaces the constant with the generated template and proves there is no
 * drift; until then the types here are a **provisional seam, not a contract**, hand-mirrored from
 * `schema/v4/GoalGap.json` and its two `$defs` rather than generated from them.
 *
 * **Why this module exists.** Neither `api/goal.ts` nor `api/path.ts` publishes the gap: the goal
 * seam reads one goal version and its labelled targets, and the path seam reads ordered steps. The
 * goal page has to report what the goal needs and how far accepted evidence covers it, so this card
 * owns that read (Q-I5-020) rather than making a component build a path or re-derive coverage from
 * documents it does not have.
 *
 * **Four states, and they never merge.** `evidenced`, `missing`, `unknown` and `self_reported` are
 * the closed vocabulary. `evidenced` is reachable only through accepted evidence at the target's
 * depth and scope; `self_reported` says the learner claims the skill and nothing has validated it,
 * so it is never folded into evidence and this module keeps it apart (D-26). Narrow or partial work
 * leaves a skill `missing` with the reason stating what stays uncovered, and an omission is
 * `unknown` rather than a confirmed gap.
 *
 * **Provenance is data, not decoration.** Each item carries the `basis` of the requirement behind
 * it, and only `job_requirement` is ever an employer requirement; the other four are inferred or
 * learner-supplied (D-27). A prerequisite that no target names is labelled with the basis of the
 * target that pulled it in, which is the server's decision and not a client inference.
 *
 * **The document counts its own items.** Every coverage count is derived from `items`, and the
 * server's validator refuses a record whose counts disagree with its list. This module proves the
 * same relation before it returns a document, because a report whose counts and rows disagree would
 * misreport coverage on the page: such a body is unreadable rather than half-rendered.
 *
 * **Untrusted payload.** The response is parsed as `unknown`, the shared envelope is proved, and the
 * payload's members are then proved one by one — the four pinned versions, the watermark, the five
 * counts, and every item with its closed basis and state, its evidence and objective identifiers and
 * its reason. A missing or malformed member becomes `INTERNAL` with the client's fixed message,
 * never `undefined` rendered into a row.
 *
 * **Session authority.** The gap belongs to one journey, and the journey identifier comes from the
 * caller's authorised read rather than from a form field. The read is a plain `GET`: the session
 * cookie is the authority, no CSRF token travels, and this module reads no storage, no cookie and no
 * URL and keeps no credential.
 */
import { ApiError } from "./client";
import type { components } from "./generated";
import type { TargetBasis } from "./goal";

/**
 * The closed coverage state of one skill in a goal gap; mirrors `schema/v4/GoalGapState.json`.
 *
 * The four members are ADR-014 §4's list and none of them is a percentage, a confidence figure or a
 * mastery claim: the report says whether the goal's need for the skill is met.
 */
export type GoalGapState = "evidenced" | "missing" | "unknown" | "self_reported";

/** One skill of a goal gap; mirrors `schema/v4/GoalGapItem.json`. */
export type GoalGapItem = {
  /** Contract version of this document, always `1`. */
  readonly schema_version: 1;
  /** Canonical `skill:<slug>` identifier of the goal target or of one of its prerequisites. */
  readonly skill_id: string;
  /** Where the requirement for this skill came from; only `job_requirement` is employer-stated. */
  readonly basis: TargetBasis;
  /** Closed coverage state of this skill. */
  readonly state: GoalGapState;
  /** Accepted evidence covering the skill, each once; empty for every state but `evidenced`. */
  readonly evidence_ids: readonly string[];
  /** Learning objectives addressing the skill, each once; empty until a plan exists. */
  readonly objective_ids: readonly string[];
  /** Why this state holds, including what remains uncovered; never a score. */
  readonly reason: string;
};

/** One derived goal-gap projection; mirrors `schema/v4/GoalGap.json`. */
export type GoalGap = {
  /** Contract version of this document, always `1`. */
  readonly schema_version: 1;
  /** Goal version the gap was derived for, pinned so a later goal cannot re-aim the report. */
  readonly goal_version: number;
  /** Reviewed graph document version the prerequisite closure was read from. */
  readonly graph_version: string;
  /** Skill profile version whose self-reports produced the `self_reported` states. */
  readonly profile_version: number;
  /** Evidence policy version the coverage was decided under. */
  readonly policy_version: string;
  /** Event watermark the projection was rebuilt to. */
  readonly watermark: number;
  /** Number of goal targets the gap covers. */
  readonly target_count: number;
  /** Number of items in the `evidenced` state. */
  readonly evidenced_count: number;
  /** Number of items in the `missing` state. */
  readonly missing_count: number;
  /** Number of items in the `unknown` state. */
  readonly unknown_count: number;
  /** Number of items in the `self_reported` state. */
  readonly self_reported_count: number;
  /** The reported skills, each once. */
  readonly items: readonly GoalGapItem[];
};

/** Arguments of the one gap read. */
export type GoalGapReadOptions = {
  /** Journey identifier from the caller's authorised read, encoded into one path segment. */
  readonly journeyId: string;
  /** Abort signal the read is cancelled with when the caller unmounts. */
  readonly signal?: AbortSignal;
};

/**
 * What one published route of this subsystem is: the method the technical design names and the path
 * it names, with `{journey_id}` left as a template segment.
 */
type PublishedRoute = {
  /** Upper-case HTTP method the route is published under. */
  readonly method: "GET";
  /** Versioned path below `/api/v1` this module calls. */
  readonly path: string;
};

/** Path template parameter the route uses for one journey segment. */
const JOURNEY_PARAM = "{journey_id}";

/** Path template of one journey's goal-gap read, published by I5.10. */
const GOAL_GAP_PATH = `/api/v1/journeys/${JOURNEY_PARAM}/goal-gap`;

/**
 * The method-and-path pair of the operation this module publishes.
 *
 * The pair is exported so a table test can prove it against the technical design's route table: a
 * typo becomes a failing assertion here instead of a 404 at runtime.
 */
export const GOAL_GAP_ROUTES = {
  /** Derive and read the journey's gap at its current pins. */
  read: { method: "GET", path: GOAL_GAP_PATH },
} as const satisfies Record<string, PublishedRoute>;

/** Every target basis the goal contract publishes, in the order a page groups them. */
export const TARGET_BASES: readonly TargetBasis[] = [
  "job_requirement",
  "role_template",
  "project_template",
  "stack_template",
  "learner_added",
];

/** Every gap state the contract publishes, in the order a page groups them. */
export const GOAL_GAP_STATES: readonly GoalGapState[] = [
  "evidenced",
  "missing",
  "unknown",
  "self_reported",
];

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

/**
 * Reports whether a member is a string with at least one character.
 * @param value Member of a parsed document.
 * @returns True when the value may be rendered as a non-empty label.
 */
function isNonEmptyString(value: unknown): value is string {
  return typeof value === "string" && value.length > 0;
}

/**
 * Reports whether a member is a record version, the contract's closed positive-integer type.
 * @param value Member of a parsed document.
 * @returns True when the value is an integer of at least one.
 */
function isRecordVersion(value: unknown): value is number {
  return typeof value === "number" && Number.isInteger(value) && value >= 1;
}

/**
 * Reports whether a member is a coverage count, the contract's closed non-negative integer type.
 * @param value Member of a parsed document.
 * @returns True when the value is an integer of at least zero.
 */
function isCount(value: unknown): value is number {
  return typeof value === "number" && Number.isInteger(value) && value >= 0;
}

/**
 * Reports whether a member is a list of non-empty identifiers.
 * @param value Member of a parsed document.
 * @returns True when every element may be rendered as one identifier.
 */
function isIdentifierList(value: unknown): value is string[] {
  return Array.isArray(value) && value.every((entry: unknown) => isNonEmptyString(entry));
}

/**
 * Reports whether a member is one of the contract's target bases.
 * @param value Member of a parsed document.
 * @returns True for the five published bases.
 */
function isTargetBasis(value: unknown): value is TargetBasis {
  return TARGET_BASES.some((basis) => basis === value);
}

/**
 * Reports whether a member is one of the contract's coverage states.
 * @param value Member of a parsed document.
 * @returns True for `evidenced`, `missing`, `unknown` or `self_reported`.
 */
function isGoalGapState(value: unknown): value is GoalGapState {
  return GOAL_GAP_STATES.some((state) => state === value);
}

/**
 * Reports whether a parsed member carries every field of one gap item.
 *
 * The reason is required by the contract, so a row without one is refused rather than rendered with
 * an empty explanation: the state alone does not tell a reader what remains uncovered.
 * @param value Member of a parsed payload, still untrusted.
 * @returns True when the value may be rendered as one labelled gap row.
 */
function isGoalGapItem(value: unknown): value is GoalGapItem {
  return (
    isRecord(value) &&
    value.schema_version === 1 &&
    isNonEmptyString(value.skill_id) &&
    isTargetBasis(value.basis) &&
    isGoalGapState(value.state) &&
    isIdentifierList(value.evidence_ids) &&
    isIdentifierList(value.objective_ids) &&
    isNonEmptyString(value.reason)
  );
}

/**
 * Reports whether a document's own counts describe its own items.
 *
 * The four state counts are separate members, so a merged or guessed count would report coverage the
 * rows deny. The contract refuses such a record; this module refuses to return one, because the page
 * shows the counts beside the rows.
 * @param gap Document whose members were proved one by one.
 * @returns True when every state count matches the items in that state, and the four sum to the list.
 */
function countsMatchItems(gap: GoalGap): boolean {
  const counted = (state: GoalGapState): number =>
    gap.items.filter((item) => item.state === state).length;
  return (
    counted("evidenced") === gap.evidenced_count &&
    counted("missing") === gap.missing_count &&
    counted("unknown") === gap.unknown_count &&
    counted("self_reported") === gap.self_reported_count
  );
}

/**
 * Reports whether a parsed member carries every field of one gap document.
 * @param value Parsed payload of the success envelope, still untrusted.
 * @returns True when the value may be rendered as the derived gap.
 */
function isGoalGap(value: unknown): value is GoalGap {
  return (
    isRecord(value) &&
    value.schema_version === 1 &&
    isRecordVersion(value.goal_version) &&
    isNonEmptyString(value.graph_version) &&
    isRecordVersion(value.profile_version) &&
    isNonEmptyString(value.policy_version) &&
    isCount(value.watermark) &&
    isCount(value.target_count) &&
    isCount(value.evidenced_count) &&
    isCount(value.missing_count) &&
    isCount(value.unknown_count) &&
    isCount(value.self_reported_count) &&
    Array.isArray(value.items) &&
    value.items.every((item: unknown) => isGoalGapItem(item))
  );
}

/** One parsed response: the status a failure is reported with and the payload it still has to prove. */
type ParsedResponse = {
  /** HTTP status the response carried. */
  readonly status: number;
  /** `result` member of the success envelope, still untrusted until the caller proves its members. */
  readonly payload: unknown;
};

/**
 * Sends the gap read and returns the `result` of its success envelope.
 *
 * A documented failure becomes `ApiError` before the status is inspected, because the envelope is
 * the server's own authority on what went wrong. A body that is neither envelope becomes `INTERNAL`
 * with the client's fixed message, so a proxy's HTML error page is never read as a gap.
 * @param path Versioned path below the API base, from the constant above.
 * @param init Method and headers of the request.
 * @returns The HTTP status and the still-untrusted payload of the success envelope.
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
  return { status: response.status, payload: document.result };
}

/**
 * Builds the concrete path of one journey's gap read.
 * @param journeyId Server-issued journey identifier, encoded into its one segment.
 * @returns The concrete same-origin path the request is sent to.
 */
function goalGapPath(journeyId: string): string {
  return GOAL_GAP_PATH.replace(JOURNEY_PARAM, encodeURIComponent(journeyId));
}

/**
 * Reads the journey's derived gap: what the goal needs, and how far accepted evidence covers it.
 *
 * The document is derived from a pinned goal, graph, profile and policy, so this read neither
 * re-derives coverage nor re-orders anything: it returns the items with their own states, the
 * evidence each one cites and the requirement basis behind it.
 * @param options Journey to read and the optional abort signal.
 * @returns The gap document, member by member proved and with counts that describe its own items.
 * @throws ApiError With `NOT_FOUND` (404) when this session cannot see the journey or it holds no
 * goal to report on, `UNAUTHENTICATED` (401) without a session, `UNKNOWN_REFERENCE` (422) for a target
 * outside the reviewed catalogue, `POLICY_REJECTED` (422) when the owner holds no profile version to
 * pin, or `INTERNAL` when the response is unreadable.
 */
export async function getGoalGap(options: GoalGapReadOptions): Promise<GoalGap> {
  const response = await request(goalGapPath(options.journeyId), {
    method: GOAL_GAP_ROUTES.read.method,
    headers: { Accept: "application/json" },
    signal: options.signal,
  });
  if (!isGoalGap(response.payload) || !countsMatchItems(response.payload)) {
    throw ApiError.unreadable(response.status);
  }
  return response.payload;
}
