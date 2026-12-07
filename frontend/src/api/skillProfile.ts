/**
 * Typed same-origin seam over the owner-scoped self-reported skill profile and the reviewed
 * skill-and-concept catalogue (ADR-015 §3; D-26).
 *
 * Three operations, none of them published by `generated.d.ts` yet: the profile read
 * (`GET /api/v1/skill-profile`), the profile save (`PUT /api/v1/skill-profile`) and the catalogue
 * read (`GET /api/v1/skills`). I5.10 publishes the two profile routes and I5.13 publishes the
 * catalogue read, so each path is a typed constant below naming its publisher instead of a string
 * invented at the call site. W5.09b replaces these constants with the generated templates and
 * proves there is no drift; until then the types in this module are a **provisional seam, not a
 * contract**, hand-mirrored from the frozen v4 documents rather than generated from them.
 *
 * **What the profile is.** An immutable, versioned record of what the learner says about their own
 * skills. `version` is monotonic per owner and `updated_at` is the clock the commit was given, so a
 * plan, a path or a gap derived from version 2 keeps reading version 2 and a save at a stale
 * expected version is refused rather than merged.
 *
 * **A level is never evidence and never a proficiency.** `SelfReportedLevel` is the closed
 * vocabulary of "how have you used this": `never`, `basics`, `project_use`, `regular_use`. This
 * module stores and returns that value and labels it nothing else — no score, no percentage, no
 * grade and no projected skill state is derived, added or implied here. A caller renders the
 * member as a self-report because the member is the learner's own answer (D-26).
 *
 * **Untrusted payload.** Every response is parsed as `unknown`, the shared envelope is proved, and
 * the payload's members are then proved one by one before a component sees them: the version, the
 * canonical skill identifier, the closed level, the experience references, the bounded note and
 * the timestamp. A document that fails a check becomes `INTERNAL` with the client's fixed message,
 * never a render of a foreign value.
 *
 * **Session authority.** The profile belongs to the authenticated owner and to no journey, so the
 * read takes no journey parameter. A save carries the session's `X-CSRF-Token`, copied from the
 * caller's in-memory session view; this module reads no storage, no cookie and no URL, and keeps
 * no credential.
 */
import { ApiError } from "./client";
import type { components } from "./generated";

/** Review lifecycle of one catalogue entry, from the contract's closed set (`KnowledgeStatus`). */
export type KnowledgeStatus = components["schemas"]["KnowledgeStatus"];

/** The closed self-reported level vocabulary; mirrors `schema/v4/SelfReportedLevel.json`. */
export type SelfReportedLevel = "never" | "basics" | "project_use" | "regular_use";

/**
 * One skill the learner describes; mirrors `schema/v4/ProfileSkill.json`.
 *
 * `level` is the learner's own answer and the experience references are claims that support it,
 * not evidence of it.
 */
export type ProfileSkill = {
  /** Contract version of this document, always `1`. */
  readonly schema_version: 1;
  /** Canonical `skill:<slug>` identifier; a self-report never mints canonical knowledge. */
  readonly skill_id: string;
  /** Closed self-reported level: how the learner has used the skill, never how good they are. */
  readonly level: SelfReportedLevel;
  /** Experience records the learner says support this level, each once. */
  readonly experience_ids: readonly string[];
  /** The learner's own bounded explanation of the level, or null. Never a credential. */
  readonly note: string | null;
};

/** One immutable profile version; mirrors `schema/v4/SkillProfileVersion.json`. */
export type SkillProfileVersion = {
  /** Contract version of this document, always `1`. */
  readonly schema_version: 1;
  /** Monotonic version of this owner's profile, assigned by the commit that stored it. */
  readonly version: number;
  /** The owner's skills, each once, in the contract's canonical identifier order. */
  readonly skills: readonly ProfileSkill[];
  /** The learner's bounded corrections, an audit trail of intent rather than a payload copy. */
  readonly corrections: readonly string[];
  /** When the learner saved this version, from the commit's own clock. */
  readonly updated_at: string;
};

/** One reviewed shared skill or concept; mirrors `schema/v4/SkillCatalogEntry.json`. */
export type SkillCatalogEntry = {
  /** Contract version of this document, always `1`. */
  readonly schema_version: 1;
  /** `skill:<slug>` or `concept:<slug>` identifier of the shared entity. */
  readonly id: string;
  /** Human-readable name the picker shows. */
  readonly label: string;
  /** What the entry is, in one reviewable paragraph. */
  readonly definition: string;
  /** Seeded domain family the entry belongs to, for grouping. */
  readonly domain: string;
  /** Where the entry applies as the reviewed content states it, or null. */
  readonly applicability: string | null;
  /** Review lifecycle of the entry; only `accepted` content may be chosen as a target. */
  readonly status: KnowledgeStatus;
};

/** One version of the reviewed catalogue; mirrors `schema/v4/SkillCatalog.json`. */
export type SkillCatalog = {
  /** Contract version of this document, always `1`. */
  readonly schema_version: 1;
  /** Version of the reviewed catalogue document these entries were read from. */
  readonly document_version: number;
  /** The reviewed entries, each identifier once. */
  readonly entries: readonly SkillCatalogEntry[];
};

/** Arguments of the profile read. */
export type SkillProfileRead = {
  /** Abort signal the read is cancelled with when the caller unmounts. */
  readonly signal?: AbortSignal;
};

/** Arguments of one profile save. */
export type SkillProfileSaveOptions = {
  /** The complete set of skills after the save: this save replaces the version, it does not merge. */
  readonly skills: readonly ProfileSkill[];
  /** Version the caller last read, or null for the owner's first save. */
  readonly expectedVersion: number | null;
  /** Session token the route requires in `X-CSRF-Token`, from the in-memory session view. */
  readonly csrfToken: string;
  /** Abort signal the save is cancelled with. */
  readonly signal?: AbortSignal;
};

/** Body of one profile save, exactly the members the route is documented to accept. */
type SkillProfileSaveBody = {
  /** Contract version of the request document, always `1`. */
  readonly schema_version: 1;
  /** Version the caller last read, or null for a first save. */
  readonly expected_version: number | null;
  /** The complete skill set the version will carry. */
  readonly skills: readonly ProfileSkill[];
};

/**
 * What one published route of this subsystem is: the method the technical design names and the
 * path it names, with `{journey_id}`-style segments left as templates.
 */
type PublishedRoute = {
  /** Upper-case HTTP method the route is published under. */
  readonly method: "GET" | "PUT";
  /** Versioned path below `/api/v1` this module calls. */
  readonly path: string;
};

/** Path of the owner-scoped profile route, published with both its methods by I5.10. */
const SKILL_PROFILE_PATH = "/api/v1/skill-profile";

/** Path of the reviewed skill-and-concept catalogue read, published by I5.13. */
const SKILLS_PATH = "/api/v1/skills";

/**
 * The method-and-path pair of every operation this module publishes.
 *
 * The pairs are exported so a table test can prove them against the technical design's route
 * table: a typo becomes a failing assertion here instead of a 404 at runtime.
 */
export const SKILL_PROFILE_ROUTES = {
  /** Read the owner's current profile version. */
  read: { method: "GET", path: SKILL_PROFILE_PATH },
  /** Write a new profile version at the expected version. */
  save: { method: "PUT", path: SKILL_PROFILE_PATH },
  /** Read the reviewed skill-and-concept catalogue. */
  catalog: { method: "GET", path: SKILLS_PATH },
} as const satisfies Record<string, PublishedRoute>;

/** Every level the closed vocabulary publishes, in the contract's own order. */
const LEVELS: readonly SelfReportedLevel[] = ["never", "basics", "project_use", "regular_use"];

/** Every review state the catalogue publishes. */
const KNOWLEDGE_STATUSES: readonly KnowledgeStatus[] = [
  "proposed",
  "pending_review",
  "accepted",
  "rejected",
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
 * Reports whether a member is a list of non-empty strings.
 * @param value Member of a parsed document.
 * @returns True when every element may be read as one identifier or one bounded sentence.
 */
function isTextList(value: unknown): value is string[] {
  return Array.isArray(value) && value.every((entry: unknown) => isNonEmptyString(entry));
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
 * Reports whether a member is one of the closed self-reported levels.
 * @param value Member of a parsed document.
 * @returns True for `never`, `basics`, `project_use` or `regular_use`.
 */
function isSelfReportedLevel(value: unknown): value is SelfReportedLevel {
  return LEVELS.some((level) => level === value);
}

/**
 * Reports whether a member is one of the catalogue's review states.
 * @param value Member of a parsed document.
 * @returns True for `proposed`, `pending_review`, `accepted` or `rejected`.
 */
function isKnowledgeStatus(value: unknown): value is KnowledgeStatus {
  return KNOWLEDGE_STATUSES.some((status) => status === value);
}

/**
 * Reports whether a parsed member carries every field of one profile skill.
 * @param value Member of a parsed payload, still untrusted.
 * @returns True when the value may be read as one self-reported skill.
 */
function isProfileSkill(value: unknown): value is ProfileSkill {
  return (
    isRecord(value) &&
    value.schema_version === 1 &&
    isNonEmptyString(value.skill_id) &&
    isSelfReportedLevel(value.level) &&
    isTextList(value.experience_ids) &&
    isNullableText(value.note)
  );
}

/**
 * Reports whether a parsed member carries every field of one profile version.
 *
 * The skills are proved one by one: a component iterates them, so one malformed row would reach a
 * table as an unreadable value. The canonical identifier order and the uniqueness of a skill are
 * the server's own invariants and are not re-implemented here.
 * @param value Parsed payload of the success envelope, still untrusted.
 * @returns True when the value may be rendered as one profile version.
 */
function isSkillProfileVersion(value: unknown): value is SkillProfileVersion {
  return (
    isRecord(value) &&
    value.schema_version === 1 &&
    isRecordVersion(value.version) &&
    Array.isArray(value.skills) &&
    value.skills.every((skill: unknown) => isProfileSkill(skill)) &&
    isTextList(value.corrections) &&
    isNonEmptyString(value.updated_at)
  );
}

/**
 * Reports whether a parsed member carries every field of one catalogue entry.
 * @param value Member of a parsed payload, still untrusted.
 * @returns True when the value may be rendered as one pickable entry.
 */
function isSkillCatalogEntry(value: unknown): value is SkillCatalogEntry {
  return (
    isRecord(value) &&
    value.schema_version === 1 &&
    isNonEmptyString(value.id) &&
    isNonEmptyString(value.label) &&
    isNonEmptyString(value.definition) &&
    isNonEmptyString(value.domain) &&
    isNullableText(value.applicability) &&
    isKnowledgeStatus(value.status)
  );
}

/**
 * Reports whether a parsed member carries every field of the catalogue document.
 * @param value Parsed payload of the success envelope, still untrusted.
 * @returns True when the value may be rendered as the reviewed catalogue.
 */
function isSkillCatalog(value: unknown): value is SkillCatalog {
  return (
    isRecord(value) &&
    value.schema_version === 1 &&
    isRecordVersion(value.document_version) &&
    Array.isArray(value.entries) &&
    value.entries.every((entry: unknown) => isSkillCatalogEntry(entry))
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
 * Sends one profile request and returns the `result` of its success envelope.
 *
 * A documented failure becomes `ApiError` before the status is inspected, because the envelope is
 * the server's own authority on what went wrong. A body that is neither envelope becomes
 * `INTERNAL` with the client's fixed message, so a proxy's HTML error page is never read as a
 * profile version.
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
 * Reads the owner's current skill profile version.
 *
 * The route is owner-scoped and takes no journey parameter: the profile outlives one journey, so
 * it is addressed by the session whose cookie authorises the read.
 * @param read Optional abort signal.
 * @returns The profile version exactly as the server published it, member by member proved.
 * @throws ApiError With `NOT_FOUND` (404) when the owner has saved no profile yet,
 * `UNAUTHENTICATED` (401) without a session, or `INTERNAL` when the response is unreadable.
 */
export async function getSkillProfile(read: SkillProfileRead = {}): Promise<SkillProfileVersion> {
  const response = await request(SKILL_PROFILE_PATH, {
    method: SKILL_PROFILE_ROUTES.read.method,
    headers: { Accept: "application/json" },
    signal: read.signal,
  });
  if (!isSkillProfileVersion(response.payload)) {
    throw ApiError.unreadable(response.status);
  }
  return response.payload;
}

/**
 * Writes a new profile version at the version the caller last read.
 *
 * The body is the complete skill set after the save rather than a delta, so no version is ever
 * observable half-applied. `expectedVersion` is null for the owner's first save and the version the
 * caller read afterwards; a version that moved on is the server's `STALE_VERSION` refusal and
 * nothing is written, which is why nothing here retries or merges.
 * @param options The complete skill set, the expected version and the session's CSRF token.
 * @returns The committed version, with the version number the commit assigned.
 * @throws ApiError With `STALE_VERSION` (409) and both versions in the details when the stored
 * profile moved on, `INVALID_DOCUMENT` (422) for a skill, level or note the contract refuses,
 * `UNKNOWN_REFERENCE` (422) for a skill outside the reviewed catalogue, `ACCESS_DENIED` (403) for a
 * rejected CSRF token, `UNAUTHENTICATED` (401) without a session, or `INTERNAL` when the response is
 * unreadable.
 */
export async function saveSkillProfile(
  options: SkillProfileSaveOptions,
): Promise<SkillProfileVersion> {
  const body: SkillProfileSaveBody = {
    schema_version: 1,
    expected_version: options.expectedVersion,
    skills: options.skills,
  };
  const response = await request(SKILL_PROFILE_ROUTES.save.path, {
    method: SKILL_PROFILE_ROUTES.save.method,
    headers: writeHeaders(options.csrfToken),
    body: JSON.stringify(body),
    signal: options.signal,
  });
  if (!isSkillProfileVersion(response.payload)) {
    throw ApiError.unreadable(response.status);
  }
  return response.payload;
}

/**
 * Reads the reviewed skill-and-concept catalogue a goal picker chooses targets from.
 *
 * The catalogue is shared, reviewed content: this read returns it and adds nothing, and the
 * `status` of each entry is what tells a picker whether the entry may be chosen at all.
 * @param read Optional abort signal.
 * @returns The catalogue version and its entries, member by member proved.
 * @throws ApiError With `UNAUTHENTICATED` (401) without a session, or `INTERNAL` when the response
 * is unreadable.
 */
export async function listSkills(read: SkillProfileRead = {}): Promise<SkillCatalog> {
  const response = await request(SKILL_PROFILE_ROUTES.catalog.path, {
    method: SKILL_PROFILE_ROUTES.catalog.method,
    headers: { Accept: "application/json" },
    signal: read.signal,
  });
  if (!isSkillCatalog(response.payload)) {
    throw ApiError.unreadable(response.status);
  }
  return response.payload;
}
