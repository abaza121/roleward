/**
 * Typed same-origin seam over the deterministic learning path, its change preview and its approval
 * (ADR-014 §5, §8; D-28, D-40).
 *
 * Three operations, none of them published by `generated.d.ts` yet: the path read
 * (`GET /api/v1/journeys/{journey_id}/path`), the change preview
 * (`POST /api/v1/journeys/{journey_id}/path/preview-change`) and the change approval
 * (`POST /api/v1/journeys/{journey_id}/path/apply-change`). I5.10 publishes all three, so each path
 * is a typed constant below naming its publisher instead of a string invented at the call site.
 * W5.09b replaces these constants with the generated templates and proves there is no drift; until
 * then the types here are a **provisional seam, not a contract**, hand-mirrored from the frozen v4
 * documents rather than generated from them.
 *
 * **The path is derived, so this seam derives nothing.** The order, the step keys and the content
 * hash come from the server's own topological order over the reviewed prerequisite edges. Nothing
 * here re-orders a step, mints a step key, adds a minute or promotes a skill: `minutes` is the
 * contract's rough hint and the authoritative schedule stays on the plan's activities.
 *
 * **A preview writes nothing and an approval writes once.** `previewPathChange` returns the diff the
 * server computed — added, removed and reordered step keys, the minute delta and the affected
 * evidence and rubric links — and stores no record. `applyPathChange` carries the versions the
 * preview was computed from, so the server can refuse a preview taken against another path, and it
 * is never replayed automatically: a failed approval is reported as a typed `ApiError` and the
 * caller decides whether to ask again.
 *
 * **A step state is not a skill state.** `PathChangePreview` and `SkillPathVersion` describe steps of
 * one path version; none of them says anything about the learner's skill coverage, and this module
 * publishes no member that would (D-29). The progress fold is `api/progress.ts`'s business.
 *
 * **Untrusted payload.** Every response is parsed as `unknown`, the shared envelope is proved, and
 * the payload's members are then proved one by one: the pinned versions, the content hash, the step
 * keys with their closed kind, the prerequisite keys and the optional plan links. A document that
 * fails a check becomes `INTERNAL` with the client's fixed message, never a render of a foreign
 * value.
 *
 * **Session authority.** The path belongs to one journey, and the journey identifier comes from the
 * caller's authorised read rather than from a form field. The two unsafe calls carry the session's
 * `X-CSRF-Token` from the in-memory session view; this module reads no storage, no cookie and no
 * URL, and keeps no credential.
 */
import { ApiError } from "./client";
import type { components } from "./generated";

/** The closed kinds of work one path step asks for; mirrors `schema/v4/StepKind.json`. */
export type StepKind = "learn" | "practise" | "assess" | "validate";

/**
 * One step of a learning path; mirrors `schema/v4/PathStep.json`.
 *
 * The plan-dependent members are empty or null until an approved plan exists, so a page renders
 * "no activity scheduled yet" rather than an invented slot.
 */
export type PathStep = {
  /** Contract version of this document, always `1`. */
  readonly schema_version: 1;
  /** Stable key `f"{skill_id}:{kind}"`; progress and plan links address the step by this value. */
  readonly step_key: string;
  /** Canonical `skill:<slug>` identifier the step teaches. */
  readonly skill_id: string;
  /** Kind of work the step asks for. */
  readonly kind: StepKind;
  /** Keys of the steps that come before this one, each once. */
  readonly prerequisite_step_keys: readonly string[];
  /** Learning objectives the plan covers for this step, each once; empty until a plan exists. */
  readonly objective_ids: readonly string[];
  /** `activity:<uuid7>` of the plan activity that schedules this step, or null. */
  readonly activity_id: string | null;
  /** Rough minute budget of the step, or null until an approved plan exists. */
  readonly minutes: number | null;
};

/** One immutable path version; mirrors `schema/v4/SkillPathVersion.json`. */
export type SkillPathVersion = {
  /** Contract version of this document, always `1`. */
  readonly schema_version: 1;
  /** Monotonic version of this path, assigned by the commit that stored it. */
  readonly version: number;
  /** Goal version the path was derived for, pinned so a later goal cannot re-aim it. */
  readonly goal_version: number;
  /** Reviewed graph document version the topological order was read from. */
  readonly graph_version: string;
  /** Skill profile version whose self-reports shaped the steps. */
  readonly profile_version: number;
  /** Path policy version the derivation followed, for example `path-policy/v1`. */
  readonly policy_version: string;
  /** The ordered steps, each skill-and-kind pair once, in the deterministic order. */
  readonly steps: readonly PathStep[];
  /** Lowercase SHA-256 over the canonical steps, so two derivations compare equal. */
  readonly content_hash: string;
};

/** A requested path change, stated against the versions the learner reviewed; mirrors `PathChangeRequest.json`. */
export type PathChangeRequest = {
  /** Contract version of this document, always `1`. */
  readonly schema_version: 1;
  /** Path version the learner is looking at; a mismatch is `STALE_VERSION` before any write. */
  readonly expected_path_version: number;
  /** Goal version the change is aimed at. */
  readonly goal_version: number;
  /** Skill profile version the change was reasoned from. */
  readonly profile_version: number;
  /** Minutes per week the learner now has, or null when the change leaves availability alone. */
  readonly availability_minutes: number | null;
  /** The learner's own bounded word on why they want the change, or null. */
  readonly note: string | null;
};

/** The read-only difference a requested change would make; mirrors `PathChangePreview.json`. */
export type PathChangePreview = {
  /** Contract version of this document, always `1`. */
  readonly schema_version: 1;
  /** Path version the preview was computed against, copied from the request. */
  readonly expected_path_version: number;
  /** Step keys the change would add, each once. */
  readonly added: readonly string[];
  /** Step keys the change would remove, each once. */
  readonly removed: readonly string[];
  /** Step keys whose position changes while they stay in the path, each once. */
  readonly reordered: readonly string[];
  /** Net change in the rough minute budget, or null when the change does not alter it. */
  readonly minutes_delta: number | null;
  /** Evidence records the change puts out of the path's scope; nothing is deleted. */
  readonly affected_evidence_ids: readonly string[];
  /** Rubrics whose activity the change would re-place, each once. */
  readonly affected_rubric_ids: readonly string[];
};

/**
 * What the path resource answers: its current version, or the explicit not-covered state.
 *
 * The two members are disjoint — a `SkillPathVersion` document carries
 * `additionalProperties: false` and has no `state` member — so the discriminator is proved rather
 * than assumed. I5.05 makes an out-of-catalogue or cyclic derivation an explicit answer rather than
 * an invented path, and ADR-014 §9 makes it a review request rather than a failure.
 */
export type PathRead =
  | {
      /** The path answered with its version. */
      readonly kind: "path";
      /** The path document exactly as the route published it. */
      readonly path: SkillPathVersion;
    }
  | {
      /** The path could not be derived from the reviewed content, so no step was invented. */
      readonly kind: "not_covered";
      /** The server's own bounded explanation and review request, or null when it publishes none. */
      readonly reason: string | null;
    };

/** Arguments of the one path read. */
export type PathReadOptions = {
  /** Journey identifier from the caller's authorised read, encoded into one path segment. */
  readonly journeyId: string;
  /** Abort signal the read is cancelled with when the caller unmounts. */
  readonly signal?: AbortSignal;
};

/** Arguments of one change preview. */
export type PathPreviewOptions = {
  /** Journey the preview is issued inside, from the caller's authorised read. */
  readonly journeyId: string;
  /** The requested change, stated against the versions the learner reviewed. */
  readonly change: Omit<PathChangeRequest, "schema_version">;
  /** Session token the route requires in `X-CSRF-Token`, from the in-memory session view. */
  readonly csrfToken: string;
  /** Abort signal the preview is cancelled with. */
  readonly signal?: AbortSignal;
};

/** Arguments of one change approval. */
export type PathApplyOptions = {
  /** Journey the approval is written inside, from the caller's authorised read. */
  readonly journeyId: string;
  /**
   * The reviewed change, with the same versions the preview was computed from.
   *
   * The frozen v4 documents publish no preview identifier, so the approval names the versions the
   * learner reviewed instead: a preview taken against another path version is refused as stale.
   */
  readonly change: Omit<PathChangeRequest, "schema_version">;
  /** Session token the route requires in `X-CSRF-Token`, from the in-memory session view. */
  readonly csrfToken: string;
  /** Abort signal the approval is cancelled with. */
  readonly signal?: AbortSignal;
};

/**
 * What one published route of this subsystem is: the method the technical design names and the
 * path it names, with `{journey_id}` left as a template segment.
 */
type PublishedRoute = {
  /** Upper-case HTTP method the route is published under. */
  readonly method: "GET" | "POST";
  /** Versioned path below `/api/v1` this module calls. */
  readonly path: string;
};

/** Path template parameter the routes use for one journey segment. */
const JOURNEY_PARAM = "{journey_id}";

/** Path template of one journey's path read, published by I5.10. */
const PATH_PATH = `/api/v1/journeys/${JOURNEY_PARAM}/path`;

/** Path template of one journey's change preview, published by I5.10. */
const PREVIEW_CHANGE_PATH = `/api/v1/journeys/${JOURNEY_PARAM}/path/preview-change`;

/** Path template of one journey's change approval, published by I5.10. */
const APPLY_CHANGE_PATH = `/api/v1/journeys/${JOURNEY_PARAM}/path/apply-change`;

/**
 * The method-and-path pair of every operation this module publishes.
 *
 * The pairs are exported so a table test can prove them against the technical design's route
 * table: a typo becomes a failing assertion here instead of a 404 at runtime.
 */
export const PATH_ROUTES = {
  /** Read the journey's current path version or its not-covered answer. */
  read: { method: "GET", path: PATH_PATH },
  /** Compute the diff one change would make, storing nothing. */
  previewChange: { method: "POST", path: PREVIEW_CHANGE_PATH },
  /** Approve a reviewed change and write the new path version. */
  applyChange: { method: "POST", path: APPLY_CHANGE_PATH },
} as const satisfies Record<string, PublishedRoute>;

/** Every step kind the contract publishes. */
const STEP_KINDS: readonly StepKind[] = ["learn", "practise", "assess", "validate"];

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
 * Reports whether a contract-nullable text member is a non-empty string or `null`.
 *
 * The v4 documents declare these members with a `null` default, which the server always
 * serialises, so an absent member is a shorter document than the contract publishes and is refused
 * rather than read as `null`. Nothing is invented into text either way.
 * @param value Member of a parsed document.
 * @returns True when the value may be read as text-or-null.
 */
function isNullableText(value: unknown): value is string | null {
  return value === null || isNonEmptyString(value);
}

/**
 * Reports whether a member is a list of non-empty strings.
 * @param value Member of a parsed document.
 * @returns True when every element may be read as one key or one identifier.
 */
function isTextList(value: unknown): value is string[] {
  return Array.isArray(value) && value.every((entry: unknown) => isNonEmptyString(entry));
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
 * Reports whether a member is one of the contract's step kinds.
 * @param value Member of a parsed document.
 * @returns True for `learn`, `practise`, `assess` or `validate`.
 */
function isStepKind(value: unknown): value is StepKind {
  return STEP_KINDS.some((kind) => kind === value);
}

/**
 * Reports whether a contract-nullable integer is an integer satisfying the bound or `null`.
 * @param value Member of a parsed document.
 * @param minimum Smallest accepted value.
 * @returns True when the value is an integer of at least `minimum`, or `null`.
 */
function isNullableInteger(value: unknown, minimum: number): value is number | null {
  return (
    value === null ||
    (typeof value === "number" && Number.isInteger(value) && value >= minimum)
  );
}

/**
 * Reports whether a member is a content hash, the contract's lowercase SHA-256 grammar.
 * @param value Member of a parsed document.
 * @returns True when the value is 64 lowercase hexadecimal characters.
 */
function isContentHash(value: unknown): value is string {
  return typeof value === "string" && /^[0-9a-f]{64}$/.test(value);
}

/**
 * Reports whether a parsed member carries every field of one path step.
 * @param value Member of a parsed payload, still untrusted.
 * @returns True when the value may be rendered as one ordered step.
 */
function isPathStep(value: unknown): value is PathStep {
  return (
    isRecord(value) &&
    value.schema_version === 1 &&
    isNonEmptyString(value.step_key) &&
    isNonEmptyString(value.skill_id) &&
    isStepKind(value.kind) &&
    isTextList(value.prerequisite_step_keys) &&
    isTextList(value.objective_ids) &&
    isNullableText(value.activity_id) &&
    isNullableInteger(value.minutes, 1)
  );
}

/**
 * Reports whether a parsed member carries every field of one path version.
 *
 * The steps are proved one by one because a page iterates them in order: one malformed step would
 * become an unreadable row rather than an ordering defect. The topological and hash invariants are
 * the server's own and are not re-implemented here.
 * @param value Parsed payload of the success envelope, still untrusted.
 * @returns True when the value may be rendered as one path version.
 */
function isSkillPathVersion(value: unknown): value is SkillPathVersion {
  return (
    isRecord(value) &&
    value.schema_version === 1 &&
    isRecordVersion(value.version) &&
    isRecordVersion(value.goal_version) &&
    isNonEmptyString(value.graph_version) &&
    isRecordVersion(value.profile_version) &&
    isNonEmptyString(value.policy_version) &&
    Array.isArray(value.steps) &&
    value.steps.every((step: unknown) => isPathStep(step)) &&
    isContentHash(value.content_hash)
  );
}

/**
 * Reports whether the payload is the explicit not-covered answer rather than a path document.
 * @param value Parsed payload of the success envelope, still untrusted.
 * @returns True when the value carries the not-covered discriminator.
 */
function isNotCovered(value: unknown): value is { state: "not_covered"; reason?: unknown } {
  if (!isRecord(value) || value.state !== "not_covered") {
    return false;
  }
  // The review request is the server's own explanation, so a document may omit it; a member that
  // is present must be text, because a caller renders it as prose.
  return value.reason === undefined || isNullableText(value.reason);
}

/**
 * Reports whether a parsed member carries every field of one change preview.
 * @param value Parsed payload of the success envelope, still untrusted.
 * @returns True when the value may be rendered as the reviewed diff.
 */
function isPathChangePreview(value: unknown): value is PathChangePreview {
  return (
    isRecord(value) &&
    value.schema_version === 1 &&
    isRecordVersion(value.expected_path_version) &&
    isTextList(value.added) &&
    isTextList(value.removed) &&
    isTextList(value.reordered) &&
    isNullableInteger(value.minutes_delta, Number.MIN_SAFE_INTEGER) &&
    isTextList(value.affected_evidence_ids) &&
    isTextList(value.affected_rubric_ids)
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
 * Sends one path request and returns the `result` of its success envelope.
 *
 * A documented failure becomes `ApiError` before the status is inspected, because the envelope is
 * the server's own authority on what went wrong. A body that is neither envelope becomes
 * `INTERNAL` with the client's fixed message, so a proxy's HTML error page is never read as a path.
 * @param path Versioned path below the API base, from the constants above.
 * @param init Method, headers and body of the request.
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
 * Builds the header record of one JSON write.
 *
 * The token is copied from the caller's in-memory session view on every call, so a retry after a
 * reload presents the token the session read returned rather than a copy this module remembered.
 * @param csrfToken Session token the route requires in `X-CSRF-Token`.
 * @returns A plain header record: the two JSON headers and the session's token.
 */
function writeHeaders(csrfToken: string): Record<string, string> {
  return {
    Accept: "application/json",
    "Content-Type": "application/json",
    "X-CSRF-Token": csrfToken,
  };
}

/**
 * Builds the concrete path of one journey's path read.
 * @param journeyId Server-issued journey identifier, encoded into its one segment.
 * @returns The concrete same-origin path the request is sent to.
 */
function pathPath(journeyId: string): string {
  return PATH_PATH.replace(JOURNEY_PARAM, encodeURIComponent(journeyId));
}

/**
 * Builds the concrete path of one journey's change preview.
 * @param journeyId Server-issued journey identifier, encoded into its one segment.
 * @returns The concrete same-origin path the request is sent to.
 */
function previewChangePath(journeyId: string): string {
  return PREVIEW_CHANGE_PATH.replace(JOURNEY_PARAM, encodeURIComponent(journeyId));
}

/**
 * Builds the concrete path of one journey's change approval.
 * @param journeyId Server-issued journey identifier, encoded into its one segment.
 * @returns The concrete same-origin path the request is sent to.
 */
function applyChangePath(journeyId: string): string {
  return APPLY_CHANGE_PATH.replace(JOURNEY_PARAM, encodeURIComponent(journeyId));
}

/**
 * Builds the body both change routes accept from the caller's reviewed change.
 *
 * The two routes take the same document, so the approval names exactly the versions the preview was
 * computed from; a client cannot approve a change against versions it never previewed.
 * @param change The reviewed change, without the contract's version member.
 * @returns The body the route documents.
 */
function changeBody(change: Omit<PathChangeRequest, "schema_version">): PathChangeRequest {
  return {
    schema_version: 1,
    expected_path_version: change.expected_path_version,
    goal_version: change.goal_version,
    profile_version: change.profile_version,
    availability_minutes: change.availability_minutes,
    note: change.note,
  };
}

/**
 * Narrows one path-shaped payload into the module's published union.
 * @param response Parsed response whose payload is still untrusted.
 * @returns The path version or the not-covered answer.
 * @throws ApiError With `INTERNAL` when the payload is neither of the two published documents.
 */
function pathRead(response: ParsedResponse): PathRead {
  const payload = response.payload;
  if (isSkillPathVersion(payload)) {
    return { kind: "path", path: payload };
  }
  if (isNotCovered(payload)) {
    // An absent or null reason stays null: the seam never fills the server's own explanation in.
    const reason = typeof payload.reason === "string" ? payload.reason : null;
    return { kind: "not_covered", reason };
  }
  throw ApiError.unreadable(response.status);
}

/**
 * Reads the journey's current learning path, or its explicit not-covered answer.
 *
 * The path is derived and versioned, so this read neither rebuilds nor re-orders it: it returns the
 * ordered steps, their pinned goal, graph, profile and policy versions and the content hash that
 * makes two derivations comparable.
 * @param options Journey to read and the optional abort signal.
 * @returns The path version, or the not-covered answer with its review request.
 * @throws ApiError With `NOT_FOUND` (404) when this session cannot see the journey or it has no
 * path, `UNAUTHENTICATED` (401) without a session, or `INTERNAL` when the response is unreadable.
 */
export async function getPath(options: PathReadOptions): Promise<PathRead> {
  const response = await request(pathPath(options.journeyId), {
    method: PATH_ROUTES.read.method,
    headers: { Accept: "application/json" },
    signal: options.signal,
  });
  return pathRead(response);
}

/**
 * Previews the diff one goal, profile or availability change would make, storing nothing.
 *
 * The preview is read-only in the product sense: the route computes what would be added, removed
 * and reordered, the minute delta and the evidence and rubric links the change would touch, and
 * writes no path, plan or evidence row. The returned document is the diff itself, so the caller
 * renders what the learner is approving rather than a second copy of the request.
 * @param options Journey, the reviewed change and the session's CSRF token.
 * @returns The diff the change would make, member by member proved.
 * @throws ApiError With `STALE_VERSION` (409) and both versions in the details when the path moved
 * on, `NOT_FOUND` (404) for a journey or version this session cannot see, `INVALID_DOCUMENT` (422)
 * for a change the contract refuses, `ACCESS_DENIED` (403) for a rejected CSRF token,
 * `UNAUTHENTICATED` (401) without a session, or `INTERNAL` when the response is unreadable.
 */
export async function previewPathChange(
  options: PathPreviewOptions,
): Promise<PathChangePreview> {
  const response = await request(previewChangePath(options.journeyId), {
    method: PATH_ROUTES.previewChange.method,
    headers: writeHeaders(options.csrfToken),
    body: JSON.stringify(changeBody(options.change)),
    signal: options.signal,
  });
  if (!isPathChangePreview(response.payload)) {
    throw ApiError.unreadable(response.status);
  }
  return response.payload;
}

/**
 * Approves one reviewed change and writes the new path version.
 *
 * The approval names the versions the preview was computed from, so a path, goal or profile that
 * moved on is the server's `STALE_VERSION` refusal and nothing is written. The call is never
 * replayed here: a failure is reported as a typed error and a second attempt is the learner's own
 * decision, which is what keeps one approval from producing two path versions.
 * @param options Journey, the reviewed change and the session's CSRF token.
 * @returns The new path version the approval committed.
 * @throws ApiError With `STALE_VERSION` (409) and both versions in the details when a reviewed
 * version moved on, `NOT_FOUND` (404) for a journey this session cannot see, `INVALID_DOCUMENT`
 * (422) for a change the contract refuses, `POLICY_REJECTED` (422) for an approval the policy
 * refuses, `ACCESS_DENIED` (403) for a rejected CSRF token, `UNAUTHENTICATED` (401) without a
 * session, or `INTERNAL` when the response is unreadable.
 */
export async function applyPathChange(options: PathApplyOptions): Promise<SkillPathVersion> {
  const response = await request(applyChangePath(options.journeyId), {
    method: PATH_ROUTES.applyChange.method,
    headers: writeHeaders(options.csrfToken),
    body: JSON.stringify(changeBody(options.change)),
    signal: options.signal,
  });
  if (!isSkillPathVersion(response.payload)) {
    throw ApiError.unreadable(response.status);
  }
  return response.payload;
}
