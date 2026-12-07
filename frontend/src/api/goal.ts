/**
 * Typed same-origin seam over the journey's goal, its labelled targets and the reviewed goal
 * templates (ADR-014 §1–§2; D-27).
 *
 * Four operations, none of them published by `generated.d.ts` yet: the goal read
 * (`GET /api/v1/journeys/{journey_id}/goal`), the goal write
 * (`POST /api/v1/journeys/{journey_id}/goal`), the target revision
 * (`PUT /api/v1/journeys/{journey_id}/goal-targets`) and the template catalogue read
 * (`GET /api/v1/goal-templates`). I5.10 publishes the three journey routes and I5.13 publishes the
 * catalogue read, so each path is a typed constant below naming its publisher instead of a string
 * invented at the call site. W5.09b replaces these constants with the generated templates and
 * proves there is no drift; until then the types here are a **provisional seam, not a contract**,
 * hand-mirrored from the frozen v4 documents rather than generated from them.
 *
 * **A goal is versioned, not edited.** Every write asserts the version the caller last read and
 * lands as a new immutable version, so a plan, a path or a gap derived from version 2 keeps reading
 * version 2. A stale expected version is the server's `STALE_VERSION` refusal with both versions in
 * the details, and nothing here retries, merges or replays a write.
 *
 * **Provenance is data, not decoration.** `TargetBasis` says where a target came from, and only
 * `job_requirement` is ever an employer requirement; a `role_template`, `project_template`,
 * `stack_template` or `learner_added` target is inferred or learner-supplied. This module returns
 * the basis the server published and labels nothing else, because a target that claimed an employer
 * basis it does not have would fabricate provenance (D-27; ADR-014 §2).
 *
 * **`not_covered` is an answer, not a failure.** A goal whose targets the reviewed catalogue cannot
 * cover is answered with an explicit not-covered document and a review request rather than with an
 * invented target (ADR-014 §9). `GoalRead` models that as a discriminated union, so a caller
 * narrows once and renders the state the server sent instead of catching an error and guessing.
 *
 * **Untrusted payload.** Every response is parsed as `unknown`, the shared envelope is proved, and
 * the payload's members are then proved one by one: the closed goal type, the bounded title and
 * outcome, the pinned graph version and record version, every target with its closed basis,
 * priority and depth. A document that fails a check becomes `INTERNAL` with the client's fixed
 * message, never a render of a foreign value.
 *
 * **Session authority.** The goal belongs to one journey and the journey comes from the caller's
 * authorised read, never from a form field. A write carries the session's `X-CSRF-Token` from the
 * in-memory session view; this module reads no storage, no cookie and no URL, and keeps no
 * credential.
 */
import { ApiError } from "./client";
import type { components } from "./generated";

/** The closed kind of goal a learner may state; mirrors `schema/v4/GoalType.json`. */
export type GoalType = "role" | "project" | "new_stack";

/** Where one goal target came from; mirrors `schema/v4/TargetBasis.json`. */
export type TargetBasis =
  | "job_requirement"
  | "role_template"
  | "project_template"
  | "stack_template"
  | "learner_added";

/**
 * One skill a goal requires, with the provenance of that requirement; mirrors
 * `schema/v4/GoalTarget.json`.
 *
 * `priority` is the contract's own closed `RequirementPriority` vocabulary, inlined here because
 * the frozen document declares it inside `Goal.json`'s `$defs` rather than as its own file.
 */
export type GoalTarget = {
  /** Contract version of this document, always `1`. */
  readonly schema_version: 1;
  /** Canonical `skill:<slug>` identifier the goal requires. */
  readonly skill_id: string;
  /** Where the target came from; only `job_requirement` is an employer requirement. */
  readonly basis: TargetBasis;
  /** Essential, desirable or uncertain, reusing the requirement vocabulary. */
  readonly priority: "essential" | "desirable" | "uncertain";
  /** Depth of knowledge the target asks for, in the objective vocabulary's own words. */
  readonly depth: string;
  /** What the learner does to demonstrate the target, when the template or learner states it. */
  readonly learner_action: string | null;
  /** `requirement:<uuid7>` of the employer requirement, present exactly for a job requirement. */
  readonly source_ref: string | null;
  /** Record version of that requirement, present exactly with `source_ref`. */
  readonly source_version: number | null;
};

/** One immutable goal version; mirrors `schema/v4/Goal.json`. */
export type Goal = {
  /** Contract version of this document, always `1`. */
  readonly schema_version: 1;
  /** Closed goal kind. */
  readonly type: GoalType;
  /** Short title shown in the rail and the goal header. */
  readonly title: string;
  /** What reaching the goal looks like; the statement a path is aimed at. */
  readonly outcome: string;
  /** The journey's saved job-text snapshot for a role goal, or null before an analysis ran. */
  readonly job_snapshot_ref: string | null;
  /** Slug of the reviewed template a `project` or `new_stack` goal was built from, or null. */
  readonly template_slug: string | null;
  /** Document version of that template, present exactly with `template_slug`. */
  readonly template_version: number | null;
  /** Version of the reviewed graph document the targets were resolved against. */
  readonly graph_version: string;
  /** Monotonic version of this goal for its journey, assigned by the commit that stored it. */
  readonly version: number;
  /** The goal's targets, each skill once. */
  readonly targets: readonly GoalTarget[];
};

/** One canonical skill a reviewed template asks for; mirrors `schema/v4/GoalTemplateTarget.json`. */
export type GoalTemplateTarget = {
  /** Contract version of this document, always `1`. */
  readonly schema_version: 1;
  /** Canonical `skill:<slug>` identifier the template targets. */
  readonly skill_id: string;
  /** Essential, desirable or uncertain, reusing the requirement vocabulary. */
  readonly priority: "essential" | "desirable" | "uncertain";
  /** Depth of knowledge the template asks for. */
  readonly depth: string;
  /** Why this skill is a target of this template, in one reviewable paragraph. */
  readonly rationale: string;
};

/** One reviewed goal template; mirrors `schema/v4/GoalTemplate.json`. */
export type GoalTemplate = {
  /** Contract version of this document, always `1`. */
  readonly schema_version: 1;
  /** Stable slug a goal's `template_slug` references. */
  readonly slug: string;
  /** Which kind of goal the template builds. */
  readonly type: GoalType;
  /** Short title shown in the template picker. */
  readonly title: string;
  /** What the template prepares the learner for, in one reviewable paragraph. */
  readonly summary: string;
  /** Version of the reviewed template document this template was read from. */
  readonly document_version: number;
  /** The canonical skills the template asks for, each once. */
  readonly targets: readonly GoalTemplateTarget[];
};

/** One version of the reviewed template catalogue; mirrors `schema/v4/GoalTemplateCatalog.json`. */
export type GoalTemplateCatalog = {
  /** Contract version of this document, always `1`. */
  readonly schema_version: 1;
  /** Version of the reviewed template document these templates were read from. */
  readonly document_version: number;
  /** The reviewed templates, each slug once. */
  readonly templates: readonly GoalTemplate[];
};

/**
 * What the goal resource answers: its current version, or the explicit not-covered state.
 *
 * The two members are disjoint — a `Goal` document carries `additionalProperties: false` and has no
 * `state` member — so the discriminator is proved rather than assumed. Nothing is thrown for the
 * second member: ADR-014 §9 makes it an answer a page renders with a review request.
 */
export type GoalRead =
  | {
      /** The goal answered with its version. */
      readonly kind: "goal";
      /** The goal document exactly as the route published it. */
      readonly goal: Goal;
    }
  | {
      /** The reviewed catalogue cannot cover this goal, so no target was invented. */
      readonly kind: "not_covered";
      /** The server's own bounded explanation and review request, or null when it publishes none. */
      readonly reason: string | null;
    };

/** The goal's declared intent: the three members every goal write carries. */
type GoalIntent = {
  /** Closed goal kind. */
  readonly type: GoalType;
  /** Short title shown in the rail and the goal header. */
  readonly title: string;
  /** What reaching the goal looks like. */
  readonly outcome: string;
};

/**
 * The provenance one goal write may name, in the only pairings the contract allows.
 *
 * A `role` goal names an optional job snapshot and no template; a `project` or `new_stack` goal
 * names the template slug and its document version and no snapshot. The union is the request
 * contract's own conditional, so a caller cannot build a body the server would refuse.
 */
export type GoalProvenance =
  | {
      /** A role goal, optionally built from a snapshot the journey already saved. */
      readonly type: "role";
      /** The journey's saved job-text snapshot, or null before an analysis ran. */
      readonly jobSnapshotRef: string | null;
    }
  | {
      /** A project goal, built from a reviewed project template. */
      readonly type: "project";
      /** Slug of the reviewed template the goal is built from. */
      readonly templateSlug: string;
      /** Document version of that template, pinned so a later revision cannot re-aim the goal. */
      readonly templateVersion: number;
    }
  | {
      /** A new-stack goal, built from a reviewed stack template. */
      readonly type: "new_stack";
      /** Slug of the reviewed template the goal is built from. */
      readonly templateSlug: string;
      /** Document version of that template, pinned so a later revision cannot re-aim the goal. */
      readonly templateVersion: number;
    };

/** Arguments of one goal write: the journey, the intent with its provenance and the session token. */
export type GoalSetOptions = {
  /** Journey identifier from the caller's authorised read, encoded into one path segment. */
  readonly journeyId: string;
  /** The goal to state; the type decides which provenance members travel with it. */
  readonly goal: GoalIntent & GoalProvenance;
  /** Version the caller last read, or null when the journey has no goal yet. */
  readonly expectedVersion: number | null;
  /** Session token the route requires in `X-CSRF-Token`, from the in-memory session view. */
  readonly csrfToken: string;
  /** Abort signal the write is cancelled with. */
  readonly signal?: AbortSignal;
};

/**
 * One target addition: the canonical skill and the learner's own stated action, when they state one.
 *
 * The basis, priority and depth of a learner-added target are the runtime's to assign from the
 * reviewed entry; this module sends neither, because a client that chose them would be inventing
 * provenance (D-27).
 */
export type GoalTargetAddition = {
  /** Canonical `skill:<slug>` identifier from the reviewed catalogue. */
  readonly skillId: string;
  /** The learner's bounded statement of what they will do to demonstrate it, or null. */
  readonly learnerAction: string | null;
};

/** Arguments of one target revision. */
export type GoalTargetRevisionOptions = {
  /** Journey whose goal is revised, from the caller's authorised read. */
  readonly journeyId: string;
  /** Targets to add in this revision; empty when the revision only removes. */
  readonly add: readonly GoalTargetAddition[];
  /** Canonical skill identifiers to remove; each removal keeps the requirement behind it. */
  readonly remove: readonly string[];
  /** Version the caller last read; a mismatch is `STALE_VERSION` and nothing is written. */
  readonly expectedVersion: number;
  /** Session token the route requires in `X-CSRF-Token`. */
  readonly csrfToken: string;
  /** Abort signal the write is cancelled with. */
  readonly signal?: AbortSignal;
};

/** Body of one goal write, exactly the members the route is documented to accept. */
type GoalSetBody = {
  /** Contract version of the request document, always `1`. */
  readonly schema_version: 1;
  /** Version the caller last read, or null for a journey's first goal. */
  readonly expected_version: number | null;
  /** Closed goal kind. */
  readonly type: GoalType;
  /** Short bounded title. */
  readonly title: string;
  /** Bounded outcome statement. */
  readonly outcome: string;
  /** Saved job snapshot, sent only for a role goal. */
  readonly job_snapshot_ref?: string | null;
  /** Reviewed template slug, sent only for a project or new-stack goal. */
  readonly template_slug?: string;
  /** Pinned template document version, sent only with `template_slug`. */
  readonly template_version?: number;
};

/** Body of one target revision, exactly the members the route is documented to accept. */
type GoalTargetRevisionBody = {
  /** Contract version of the request document, always `1`. */
  readonly schema_version: 1;
  /** Version the caller last read; a mismatch is refused as stale. */
  readonly expected_version: number;
  /** Canonical skills to add, each once. */
  readonly add: readonly { readonly skill_id: string; readonly learner_action: string | null }[];
  /** Canonical skills to remove, each once. */
  readonly remove: readonly string[];
};

/**
 * What one published route of this subsystem is: the method the technical design names and the
 * path it names, with `{journey_id}` left as a template segment.
 */
type PublishedRoute = {
  /** Upper-case HTTP method the route is published under. */
  readonly method: "GET" | "POST" | "PUT";
  /** Versioned path below `/api/v1` this module calls. */
  readonly path: string;
};

/** Path template parameter the routes use for one journey segment. */
const JOURNEY_PARAM = "{journey_id}";

/** Path template of one journey's goal read and write, published by I5.10. */
const GOAL_PATH = `/api/v1/journeys/${JOURNEY_PARAM}/goal`;

/** Path template of one journey's target revision, published by I5.10. */
const GOAL_TARGETS_PATH = `/api/v1/journeys/${JOURNEY_PARAM}/goal-targets`;

/** Path of the reviewed goal-template catalogue read, published by I5.13. */
const GOAL_TEMPLATES_PATH = "/api/v1/goal-templates";

/**
 * The method-and-path pair of every operation this module publishes.
 *
 * The pairs are exported so a table test can prove them against the technical design's route
 * table: a typo becomes a failing assertion here instead of a 404 at runtime.
 */
export const GOAL_ROUTES = {
  /** Read the journey's current goal version or its not-covered answer. */
  read: { method: "GET", path: GOAL_PATH },
  /** Write a new goal version at the expected version. */
  set: { method: "POST", path: GOAL_PATH },
  /** Add or remove target skills as one new goal version. */
  reviseTargets: { method: "PUT", path: GOAL_TARGETS_PATH },
  /** Read the reviewed role, project and stack templates. */
  templates: { method: "GET", path: GOAL_TEMPLATES_PATH },
} as const satisfies Record<string, PublishedRoute>;

/** Every goal type the contract publishes. */
const GOAL_TYPES: readonly GoalType[] = ["role", "project", "new_stack"];

/** Every target basis the contract publishes. */
const TARGET_BASES: readonly TargetBasis[] = [
  "job_requirement",
  "role_template",
  "project_template",
  "stack_template",
  "learner_added",
];

/** Every requirement priority the contract publishes. */
const PRIORITIES: readonly GoalTarget["priority"][] = ["essential", "desirable", "uncertain"];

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
 * Reports whether a member is a record version, the contract's closed positive-integer type.
 * @param value Member of a parsed document.
 * @returns True when the value is an integer of at least one.
 */
function isRecordVersion(value: unknown): value is number {
  return typeof value === "number" && Number.isInteger(value) && value >= 1;
}

/**
 * Reports whether a contract-nullable record version is a version or `null`.
 * @param value Member of a parsed document.
 * @returns True when the value is a positive integer or `null`.
 */
function isNullableVersion(value: unknown): value is number | null {
  return value === null || isRecordVersion(value);
}

/**
 * Reports whether a member is one of the contract's goal types.
 * @param value Member of a parsed document.
 * @returns True for `role`, `project` or `new_stack`.
 */
function isGoalType(value: unknown): value is GoalType {
  return GOAL_TYPES.some((type) => type === value);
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
 * Reports whether a member is one of the contract's requirement priorities.
 * @param value Member of a parsed document.
 * @returns True for `essential`, `desirable` or `uncertain`.
 */
function isPriority(value: unknown): value is GoalTarget["priority"] {
  return PRIORITIES.some((priority) => priority === value);
}

/**
 * Reports whether a parsed member carries every field of one goal target.
 * @param value Member of a parsed payload, still untrusted.
 * @returns True when the value may be rendered as one labelled target.
 */
function isGoalTarget(value: unknown): value is GoalTarget {
  return (
    isRecord(value) &&
    value.schema_version === 1 &&
    isNonEmptyString(value.skill_id) &&
    isTargetBasis(value.basis) &&
    isPriority(value.priority) &&
    isNonEmptyString(value.depth) &&
    isNullableText(value.learner_action) &&
    isNullableText(value.source_ref) &&
    isNullableVersion(value.source_version)
  );
}

/**
 * Reports whether a parsed member carries every field of one goal version.
 *
 * The targets are proved one by one: a page iterates them, so one malformed row would reach the
 * target table as an unreadable value. The conditionals between the goal type and its provenance
 * members are the server's own validation and are not re-implemented here.
 * @param value Parsed payload of the success envelope, still untrusted.
 * @returns True when the value may be rendered as one goal version.
 */
function isGoal(value: unknown): value is Goal {
  return (
    isRecord(value) &&
    value.schema_version === 1 &&
    isGoalType(value.type) &&
    isNonEmptyString(value.title) &&
    isNonEmptyString(value.outcome) &&
    isNullableText(value.job_snapshot_ref) &&
    isNullableText(value.template_slug) &&
    isNullableVersion(value.template_version) &&
    isNonEmptyString(value.graph_version) &&
    isRecordVersion(value.version) &&
    Array.isArray(value.targets) &&
    value.targets.every((target: unknown) => isGoalTarget(target))
  );
}

/**
 * Reports whether the payload is the explicit not-covered answer rather than a goal document.
 *
 * The check proves the one discriminator the server publishes for this state and the optional
 * bounded reason beside it; a goal document cannot match, because the frozen `Goal` document
 * refuses additional members and carries no `state`.
 * @param value Parsed payload of the success envelope, still untrusted.
 * @returns True when the value is the not-covered answer.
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
 * Narrows one goal-shaped payload into the module's published union.
 * @param response Parsed response whose payload is still untrusted.
 * @returns The goal version or the not-covered answer.
 * @throws ApiError With `INTERNAL` when the payload is neither of the two published documents.
 */
function goalRead(response: ParsedResponse): GoalRead {
  const payload = response.payload;
  if (isGoal(payload)) {
    return { kind: "goal", goal: payload };
  }
  if (isNotCovered(payload)) {
    // An absent or null reason stays null: the seam never fills the server's own explanation in.
    const reason = typeof payload.reason === "string" ? payload.reason : null;
    return { kind: "not_covered", reason };
  }
  throw ApiError.unreadable(response.status);
}

/**
 * Reports whether a parsed member carries every field of one template target.
 * @param value Member of a parsed payload, still untrusted.
 * @returns True when the value may be rendered as one template target.
 */
function isGoalTemplateTarget(value: unknown): value is GoalTemplateTarget {
  return (
    isRecord(value) &&
    value.schema_version === 1 &&
    isNonEmptyString(value.skill_id) &&
    isPriority(value.priority) &&
    isNonEmptyString(value.depth) &&
    isNonEmptyString(value.rationale)
  );
}

/**
 * Reports whether a parsed member carries every field of one goal template.
 * @param value Member of a parsed payload, still untrusted.
 * @returns True when the value may be rendered as one pickable template.
 */
function isGoalTemplate(value: unknown): value is GoalTemplate {
  return (
    isRecord(value) &&
    value.schema_version === 1 &&
    isNonEmptyString(value.slug) &&
    isGoalType(value.type) &&
    isNonEmptyString(value.title) &&
    isNonEmptyString(value.summary) &&
    isRecordVersion(value.document_version) &&
    Array.isArray(value.targets) &&
    value.targets.every((target: unknown) => isGoalTemplateTarget(target))
  );
}

/**
 * Reports whether a parsed member carries every field of the template catalogue.
 * @param value Parsed payload of the success envelope, still untrusted.
 * @returns True when the value may be rendered as the reviewed template catalogue.
 */
function isGoalTemplateCatalog(value: unknown): value is GoalTemplateCatalog {
  return (
    isRecord(value) &&
    value.schema_version === 1 &&
    isRecordVersion(value.document_version) &&
    Array.isArray(value.templates) &&
    value.templates.every((template: unknown) => isGoalTemplate(template))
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
 * Sends one goal request and returns the `result` of its success envelope.
 *
 * A documented failure becomes `ApiError` before the status is inspected, because the envelope is
 * the server's own authority on what went wrong. A body that is neither envelope becomes
 * `INTERNAL` with the client's fixed message, so a proxy's HTML error page is never read as a goal.
 * @param path Versioned path below the API base, from the constants above.
 * @param init Method, headers and body of the request.
 * @returns The HTTP status and the still-untrusted payload of the success envelope.
 * @throws ApiError For a documented failure envelope, an unenveloped non-ok response, or a body
 * that is not the documented success envelope.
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
 * Builds the concrete path of one journey's goal read or write.
 * @param journeyId Server-issued journey identifier, encoded into its one segment.
 * @returns The concrete same-origin path the request is sent to.
 */
function goalPath(journeyId: string): string {
  return GOAL_PATH.replace(JOURNEY_PARAM, encodeURIComponent(journeyId));
}

/**
 * Builds the concrete path of one journey's target revision.
 * @param journeyId Server-issued journey identifier, encoded into its one segment.
 * @returns The concrete same-origin path the request is sent to.
 */
function goalTargetsPath(journeyId: string): string {
  return GOAL_TARGETS_PATH.replace(JOURNEY_PARAM, encodeURIComponent(journeyId));
}

/**
 * Builds the body of one goal write from the caller's typed intent.
 *
 * Only the provenance members the goal's own type allows are copied: a role goal sends its optional
 * snapshot reference, and a project or new-stack goal sends the template pair. Nothing else is
 * added, because a field the contract refuses is a refused request rather than a forward-compatible
 * extra.
 * @param options Journey, the goal to state and the version the caller read.
 * @returns The body the route documents for its write.
 */
function goalSetBody(options: GoalSetOptions): GoalSetBody {
  const intent = options.goal;
  const base: GoalSetBody = {
    schema_version: 1,
    expected_version: options.expectedVersion,
    type: intent.type,
    title: intent.title,
    outcome: intent.outcome,
  };
  // The type decides which provenance the contract accepts: a role goal may name the advert it was
  // read from, and a template goal pins the pair it was built from. Neither branch adds anything
  // the other allows, because a refused extra member is a refused request.
  switch (intent.type) {
    case "role":
      return { ...base, job_snapshot_ref: intent.jobSnapshotRef };
    case "project":
    case "new_stack":
      return {
        ...base,
        template_slug: intent.templateSlug,
        template_version: intent.templateVersion,
      };
  }
}

/**
 * Reads the journey's current goal version, or its explicit not-covered answer.
 *
 * The route is journey-scoped: the session cookie authorises the read and the journey identifier
 * must be one the caller already read from the account's own journey list.
 * @param journeyId Journey to read, encoded into one path segment.
 * @param read Optional abort signal.
 * @returns The goal version, or the not-covered answer with its review request.
 * @throws ApiError With `NOT_FOUND` (404) when this session cannot see the journey or it has no
 * goal, `UNAUTHENTICATED` (401) without a session, or `INTERNAL` when the response is unreadable.
 */
export async function getGoal(
  journeyId: string,
  read: { readonly signal?: AbortSignal } = {},
): Promise<GoalRead> {
  const response = await request(goalPath(journeyId), {
    method: GOAL_ROUTES.read.method,
    headers: { Accept: "application/json" },
    signal: read.signal,
  });
  return goalRead(response);
}

/**
 * States the journey's goal as a new immutable version.
 *
 * The body is the goal's intent with the provenance its type allows and the version the caller
 * last read, so a goal that changed underneath the form is refused rather than overwritten.
 * @param options Journey, the goal to state, the expected version and the session's CSRF token.
 * @returns The committed goal version, or the not-covered answer when the reviewed catalogue cannot
 * cover the goal it just stated.
 * @throws ApiError With `STALE_VERSION` (409) and both versions in the details when the goal moved
 * on, `INVALID_DOCUMENT` (422) for a title, outcome or provenance pairing the contract refuses,
 * `UNKNOWN_REFERENCE` (422) for a template or snapshot this journey cannot use, `POLICY_REJECTED`
 * (422) for a goal the policy refuses, `ACCESS_DENIED` (403) for a rejected CSRF token,
 * `UNAUTHENTICATED` (401) without a session, or `INTERNAL` when the response is unreadable.
 */
export async function setGoal(options: GoalSetOptions): Promise<GoalRead> {
  const response = await request(goalPath(options.journeyId), {
    method: GOAL_ROUTES.set.method,
    headers: writeHeaders(options.csrfToken),
    body: JSON.stringify(goalSetBody(options)),
    signal: options.signal,
  });
  return goalRead(response);
}

/**
 * Adds and removes target skills as one new goal version.
 *
 * The revision is additive on the wire and atomic on the server: every addition and removal lands
 * in one version, so no partially revised goal is observable. Removing an employer target never
 * deletes the requirement behind it; the gap then reports that requirement as uncovered by the
 * learner's choice (ADR-014 §4), which is why this module keeps no local copy of the target set.
 * @param options Journey, the additions and removals, the expected version and the CSRF token.
 * @returns The revised goal version, or the not-covered answer for a revision the catalogue cannot
 * cover.
 * @throws ApiError With `STALE_VERSION` (409) and both versions in the details when the goal moved
 * on, `UNKNOWN_REFERENCE` (422) for a skill outside the reviewed catalogue, `INVALID_DOCUMENT` (422)
 * for a revision that changes nothing or repeats a skill, `ACCESS_DENIED` (403) for a rejected CSRF
 * token, `UNAUTHENTICATED` (401) without a session, or `INTERNAL` when the response is unreadable.
 */
export async function editGoalTargets(options: GoalTargetRevisionOptions): Promise<GoalRead> {
  const body: GoalTargetRevisionBody = {
    schema_version: 1,
    expected_version: options.expectedVersion,
    add: options.add.map((addition) => ({
      skill_id: addition.skillId,
      learner_action: addition.learnerAction,
    })),
    remove: options.remove,
  };
  const response = await request(goalTargetsPath(options.journeyId), {
    method: GOAL_ROUTES.reviseTargets.method,
    headers: writeHeaders(options.csrfToken),
    body: JSON.stringify(body),
    signal: options.signal,
  });
  return goalRead(response);
}

/**
 * Reads the reviewed role, project and stack templates a goal may be built from.
 *
 * The catalogue is shared, reviewed content and the route takes no journey: this read returns the
 * templates and their canonical targets and adds nothing of its own.
 * @param read Optional abort signal.
 * @returns The template catalogue version and its templates, member by member proved.
 * @throws ApiError With `UNAUTHENTICATED` (401) without a session, or `INTERNAL` when the response
 * is unreadable.
 */
export async function listGoalTemplates(
  read: { readonly signal?: AbortSignal } = {},
): Promise<GoalTemplateCatalog> {
  const response = await request(GOAL_ROUTES.templates.path, {
    method: GOAL_ROUTES.templates.method,
    headers: { Accept: "application/json" },
    signal: read.signal,
  });
  if (!isGoalTemplateCatalog(response.payload)) {
    throw ApiError.unreadable(response.status);
  }
  return response.payload;
}
