/**
 * The frozen assessment target and the one narrow validator that reads it.
 *
 * The mounted contract publishes no route that lists activities, packs or rubrics, so the page
 * cannot ask the server which material the learner opened. The target therefore arrives from the
 * router entry the notebook/tutor page writes when the learner opens the assessment step, and this
 * module is the only place that shape is declared and read.
 *
 * **The state is untrusted.** Router state is a value a page in the history stack wrote, so it is
 * read as `unknown` and every member is proved before it is used: a string that must be non-empty,
 * a version that must be a whole positive number, a rubric that must carry at least one criterion
 * with a unique identifier, a statement and observable evidence. A state that fails any check is
 * rejected as a whole, so the page never renders a partially valid rubric and never fills a missing
 * version with a default. The validator constructs its result member by member rather than casting,
 * so no unchecked value reaches a request body.
 *
 * **The target is frozen, not latest.** Nothing here looks a version up, refreshes a rubric or takes
 * the newest record. `mismatchesWithMaterial` exists so a stored attempt that names different
 * material than the target is reported with both values instead of being judged as if it were the
 * material the learner saw.
 */
import type { components } from "../../api/generated";

/** One visible criterion, exactly as the rubric contract publishes it. */
export type RubricCriterion = components["schemas"]["RubricCriterion"];

/**
 * The frozen assessment target the lesson passes when the learner opens the assessment step.
 *
 * Every identifier is server-issued and already authorised: the journey and activity scope a
 * request, the pack and lesson versions name the material the learner worked through, and the
 * rubric is the record the response will be judged against. None of these may be defaulted,
 * refreshed or looked up from a list route, because no route publishes such a list.
 */
export type AssessmentTarget = {
  /** Journey the attempt belongs to; the session and the path prove the scope. */
  readonly journeyId: string;
  /** Activity the submission answers. */
  readonly activityId: string;
  /** Session the learner answered in, or `null` when the lesson runs outside one. */
  readonly sessionId: string | null;
  /** Exact lesson version the learner worked through. */
  readonly lessonVersion: number;
  /** Frozen source pack the lesson was materialised from. */
  readonly pack: {
    /** `pack:<uuid7>` identifier, shown so the frozen corpus is named. */
    readonly packId: string;
    /** Pack revision the lesson pinned. */
    readonly version: number;
  };
  /** Frozen rubric the response is judged against. */
  readonly rubric: {
    /** `rubric:<slug>` record identifier. */
    readonly id: string;
    /** Rubric revision frozen before the learner wrote. */
    readonly version: string;
    /** The criteria, at least one, each with a unique identifier. */
    readonly criteria: readonly RubricCriterion[];
  };
};

/**
 * The frozen-material facts a stored attempt or judgement repeats, as the page compares them.
 *
 * `lessonVersion` is null for a record that names no lesson version — a judgement publishes the
 * rubric and activity it was made against but not the lesson — so an unknown fact is compared as
 * unknown rather than as a difference.
 */
export type FrozenMaterial = {
  /** Activity the stored record answers. */
  readonly activityId: string;
  /** Lesson version the stored record names, or null when the record names none. */
  readonly lessonVersion: number | null;
  /** Rubric record the stored record was judged against. */
  readonly rubricId: string;
  /** Rubric version the stored record was judged against. */
  readonly rubricVersion: string;
};

/** One disagreement between the target the learner opened and the material a stored record names. */
export type MaterialMismatch = {
  /** Which frozen fact disagrees; the closed set the page can name. */
  readonly field: "activity" | "lesson_version" | "rubric_id" | "rubric_version";
  /** Wording a reader sees for that fact. */
  readonly label: string;
  /** Value the target the learner opened carried, as text. */
  readonly target: string;
  /** Value the stored record carried, as text. */
  readonly stored: string;
};

/** One JSON object parsed from untrusted state, before any member is trusted. */
type JsonObject = Record<string, unknown>;

/**
 * Reports whether an untrusted value is a non-null object.
 * @param value Member of the untrusted router state.
 * @returns True when members may be read from the value.
 */
function isRecord(value: unknown): value is JsonObject {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/**
 * Reports whether an untrusted value is a string with at least one character.
 * @param value Member of the untrusted router state.
 * @returns True when the value is a server-issued identifier or a published version label.
 */
function isNonEmptyString(value: unknown): value is string {
  return typeof value === "string" && value.length > 0;
}

/**
 * Reports whether an untrusted value is a whole number greater than zero.
 * @param value Member of the untrusted router state.
 * @returns True when the value can be sent as a record version.
 */
function isPositiveInteger(value: unknown): value is number {
  return typeof value === "number" && Number.isInteger(value) && value > 0;
}

/**
 * Reads one untrusted rubric criterion, proving every member the page renders and sends.
 * @param value Member of the untrusted rubric.
 * @returns The criterion, or null when any member is absent or of the wrong type.
 */
function readCriterion(value: unknown): RubricCriterion | null {
  if (!isRecord(value)) {
    return null;
  }
  const { id, statement, observable_evidence, required, critical } = value;
  if (
    !isNonEmptyString(id) ||
    !isNonEmptyString(statement) ||
    !isNonEmptyString(observable_evidence) ||
    typeof required !== "boolean" ||
    typeof critical !== "boolean"
  ) {
    return null;
  }
  return { schema_version: 1, id, statement, observable_evidence, required, critical };
}

/**
 * Reads one untrusted rubric, proving its identity and every criterion it carries.
 *
 * A rubric with no criteria is rejected rather than treated as an empty rubric: the route refuses a
 * criterion-less judgement, and a page that offered one would be asking the learner to submit work
 * nothing can be judged against. A duplicated criterion identifier is rejected too, because the
 * judgement joins each result to its criterion by that identifier and a duplicate would make the
 * join ambiguous.
 * @param value Member of the untrusted router state.
 * @returns The rubric, or null when any member or criterion is invalid.
 */
function readRubric(value: unknown): AssessmentTarget["rubric"] | null {
  if (!isRecord(value)) {
    return null;
  }
  const { id, version, criteria } = value;
  if (!isNonEmptyString(id) || !isNonEmptyString(version) || !Array.isArray(criteria)) {
    return null;
  }
  const parsed: RubricCriterion[] = [];
  const seen = new Set<string>();
  // Every criterion is proved before the rubric is accepted; a duplicate identifier would make
  // the judgement's criterion join ambiguous, so it rejects the rubric.
  for (const entry of criteria) {
    const criterion = readCriterion(entry);
    if (criterion === null || seen.has(criterion.id)) {
      return null;
    }
    seen.add(criterion.id);
    parsed.push(criterion);
  }
  // A criterion-less rubric is refused: the route cannot judge a submission against it.
  if (parsed.length === 0) {
    return null;
  }
  return { id, version, criteria: parsed };
}

/**
 * Reads one untrusted frozen pack reference.
 * @param value Member of the untrusted router state.
 * @returns The pack identifier and version, or null when either member is invalid.
 */
function readPack(value: unknown): AssessmentTarget["pack"] | null {
  if (!isRecord(value)) {
    return null;
  }
  const { packId, version } = value;
  if (!isNonEmptyString(packId) || !isPositiveInteger(version)) {
    return null;
  }
  return { packId, version };
}

/**
 * Validates the router state an assessment page was opened with.
 *
 * Every member is proved, including the optional session identifier: `null` is accepted because a
 * lesson outside a session is representable, and any other non-string is not. The returned value is
 * constructed from the proved members, so a caller can read it without a cast and a rejected state
 * produces one honest "open this from the lesson" page rather than a partly populated form.
 * @param state The router entry's `state`, still untrusted.
 * @returns The frozen target, or null when any member is absent or invalid.
 */
export function readAssessmentTarget(state: unknown): AssessmentTarget | null {
  // The state must be an object before any member can be read; a bare address or an array fails.
  if (!isRecord(state)) {
    return null;
  }
  const { journeyId, activityId, sessionId, lessonVersion, pack, rubric } = state;
  // The two scope identifiers are server-issued and must both be present.
  if (!isNonEmptyString(journeyId) || !isNonEmptyString(activityId)) {
    return null;
  }
  // `null` is the contract's own "outside a session"; any other absent or non-string value is not.
  if (sessionId !== null && !isNonEmptyString(sessionId)) {
    return null;
  }
  // A version is a whole positive number: no string, no fraction and no default is accepted.
  if (!isPositiveInteger(lessonVersion)) {
    return null;
  }
  const parsedPack = readPack(pack);
  const parsedRubric = readRubric(rubric);
  // Both frozen references are required; a partially valid target rejects as a whole.
  if (parsedPack === null || parsedRubric === null) {
    return null;
  }
  // The result is constructed from the proved members, so no unchecked value reaches a body.
  return {
    journeyId,
    activityId,
    sessionId,
    lessonVersion,
    pack: parsedPack,
    rubric: parsedRubric,
  };
}

/**
 * Compares the frozen material a stored record names with the target the learner opened.
 *
 * The result is empty exactly when the record names the same activity, lesson version and rubric
 * versions as the target, or names no lesson version at all. Each difference carries both values as
 * text, so a page can show the target it holds beside the material the server actually judged and
 * refuse to submit against the stale target instead of silently preferring either one.
 * @param target The frozen target the router entry carried.
 * @param material The material a stored attempt or judgement names.
 * @returns One entry per disagreement, in the order the facts are rendered.
 */
export function mismatchesWithMaterial(
  target: AssessmentTarget,
  material: FrozenMaterial,
): readonly MaterialMismatch[] {
  const mismatches: MaterialMismatch[] = [];
  if (target.activityId !== material.activityId) {
    mismatches.push({
      field: "activity",
      label: "Activity",
      target: target.activityId,
      stored: material.activityId,
    });
  }
  if (material.lessonVersion !== null && target.lessonVersion !== material.lessonVersion) {
    mismatches.push({
      field: "lesson_version",
      label: "Lesson version",
      target: String(target.lessonVersion),
      stored: String(material.lessonVersion),
    });
  }
  if (target.rubric.id !== material.rubricId) {
    mismatches.push({
      field: "rubric_id",
      label: "Rubric identifier",
      target: target.rubric.id,
      stored: material.rubricId,
    });
  }
  if (target.rubric.version !== material.rubricVersion) {
    mismatches.push({
      field: "rubric_version",
      label: "Rubric version",
      target: target.rubric.version,
      stored: material.rubricVersion,
    });
  }
  return mismatches;
}
