/**
 * Typed same-origin seam over one journey's path progress: the step fold and the US-14 report
 * (ADR-014 §7; D-29; PRD US-14, US-28).
 *
 * One operation, not yet published by `generated.d.ts`: the progress read
 * (`GET /api/v1/journeys/{journey_id}/path/progress`). I5.10 publishes the route on the unmounted
 * goal router, so the path is a typed constant below naming its publisher instead of a string
 * invented at the call site. W5.09b replaces the constant with the generated template and proves
 * there is no drift; until then the members below are a **provisional seam, not a contract**,
 * hand-mirrored from `backend/roleward/engine/contracts/path.py`, `.../runtime/progress.py` and the
 * route's own result document rather than generated from them.
 *
 * **Why this module exists.** `api/progress.ts` reads the published next-action route and the
 * step-progress fold as the old route answered them, and `api/path.ts` reads ordered steps with no
 * recorded state at all; the route that answers the fold *beside* the US-14 report has no seam.
 * The path page has to show both, so this card owns that read (Q-I5-023) instead of making the page
 * build a request from string parts it cannot type.
 *
 * **Two documents, and they never merge.** `progress_check` is the fold: one state per step key of
 * one path version, the next step and the reason it is that one. `progress_report` is the US-14
 * read: learning minutes, planned and completed activity counts, attempt and accepted-judgement
 * counts, and one evidence-linked row per stored skill state. A step state is not a skill state
 * (D-29), so this module returns the two members exactly as the server published them and derives
 * nothing across them: no member here holds both vocabularies.
 *
 * **Nothing is computed here.** The minutes are the approved plan's own estimate, not elapsed time;
 * the counts are counts of stored rows and never a rate; `demonstrated`, `needs_review` and
 * `not_assessed` stay separate totals and `needs_review` keeps its own name. This module publishes
 * no percentage, average, score or mastery claim, because an average of minutes, attempts and
 * evidence states is exactly the number US-14 refuses.
 *
 * **Untrusted payload.** The response is parsed as `unknown`, the shared envelope is proved, and the
 * payload's members are then proved one by one — the contract version, the fold's pins and every
 * step entry, the report's counts and every skill row with its closed state and identifiers. Two
 * relations the server itself validates are proved again because the page renders them side by side:
 * every one of `demonstrated`, `needs_review` and `not_assessed` describes the rows in that state, and
 * a named next step is one of the steps the fold reports. A document that fails a check becomes
 * `INTERNAL` with the client's fixed message, never a blank row.
 *
 * **Session authority.** The progress of a journey belongs to one journey, and the journey identifier
 * comes from the caller's authorised read rather than from a form field. The read is a plain `GET`:
 * the session cookie is the authority, no CSRF token travels, and this module reads no storage, no
 * cookie and no URL and keeps no credential.
 */
import { ApiError } from "./client";
import type { components } from "./generated";
import type { ProgressCheck, StepProgress, StepState } from "./progress";

/**
 * The closed skill states IDD §5.2 publishes, mirrored here because no client module exports them.
 *
 * The five members are the state vocabulary of a *skill*: `not_assessed`, `familiar`, `practising`,
 * `demonstrated` and `needs_review`. None of them is a step state (D-29), and `needs_review` is its
 * own state rather than a weak form of `demonstrated`: IDD §5.2 produces it from disagreement.
 */
export type SkillState =
  | "not_assessed"
  | "familiar"
  | "practising"
  | "demonstrated"
  | "needs_review";

/**
 * The recorded activity and attempt counts of US-14's second metric.
 *
 * Every member is a count of stored rows, never a rate or a share: a rate would divide one learner's
 * work by another quantity, which is the blended number the report keeps apart.
 */
export type ProgressCounts = {
  /** Activities the approved plan version schedules. */
  readonly planned_activities: number;
  /** How many of those carry a recorded completion; a started activity is planned, not done. */
  readonly completed_activities: number;
  /** Immutable attempts recorded in the journey, whatever became of them. */
  readonly attempts: number;
  /** Judgements that decided something about the work; `insufficient_evidence` decided nothing. */
  readonly accepted_evaluations: number;
};

/**
 * One stored skill state, as US-14's third metric reports it; mirrors `SkillEvidenceRow`.
 *
 * The row restates one stored `SkillStateProjection` at its own watermark and draws no conclusion of
 * its own: the state, the records it rests on and the objectives they demonstrated are copied from
 * the fold the evidence policy committed.
 */
export type SkillEvidenceRow = {
  /** Canonical `skill:<slug>` identifier the stored projection reports. */
  readonly skill_id: string;
  /** IDD §5.2 state the stored fold decided, verbatim. */
  readonly state: SkillState;
  /** Records the state rests on; empty for a state no evidence supports. */
  readonly evidence_ids: readonly string[];
  /** Objectives the stored row demonstrated; empty while nothing is demonstrated. */
  readonly objective_ids: readonly string[];
  /** Journal head the stored row was folded through. */
  readonly watermark: number;
};

/**
 * One journey's US-14 progress read; mirrors `ProgressReport`.
 *
 * Three metric groups, each in its own members, and none that mixes them: the learning time is
 * `learned_minutes`/`planned_minutes`, the completed work is `counts`, and the skill evidence is
 * `skills` with its three separate totals. The document carries no contract version of its own,
 * because it is the runtime's own report rather than a frozen wire document.
 */
export type ProgressReport = {
  /** Journal head the report covers; every skill row states a watermark at or below it. */
  readonly watermark: number;
  /** Version of the approved plan the minutes and activity counts come from. */
  readonly plan_version: number;
  /** Version of the derived path the read was resolved against. */
  readonly path_version: number;
  /** Activity and attempt counts of US-14's second metric. */
  readonly counts: ProgressCounts;
  /** Estimated effort, in exact integer minutes, of the plan's completed activities. */
  readonly learned_minutes: number;
  /** Estimated effort of the whole approved plan, in the same exact minutes. */
  readonly planned_minutes: number;
  /** One row per stored skill state, ordered by skill identifier. */
  readonly skills: readonly SkillEvidenceRow[];
  /** How many rows report `demonstrated`; never merged with the two totals beside it. */
  readonly demonstrated: number;
  /** How many rows report `needs_review`; counted apart and never rounded upwards. */
  readonly needs_review: number;
  /** How many rows report `not_assessed`, so an unassessed skill stays visible. */
  readonly not_assessed: number;
};

/**
 * The whole document the progress route answers with: the fold and the report, unmerged.
 *
 * The two members are deliberately not flattened: no member of this document holds a step state and
 * a skill state together, which is what makes a `done` step impossible to read as a demonstrated
 * skill.
 */
export type PathProgress = {
  /** The `get_progress` fold over one path version, exactly as the route published it. */
  readonly progress_check: ProgressCheck;
  /** The US-14 read, exactly as the route published it. */
  readonly progress_report: ProgressReport;
};

/** Arguments of the one path-progress read. */
export type PathProgressReadOptions = {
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

/** Path template of one journey's path-progress read, published by I5.10. */
const PATH_PROGRESS_PATH = `/api/v1/journeys/${JOURNEY_PARAM}/path/progress`;

/**
 * The method-and-path pair of the operation this module publishes.
 *
 * The pair is exported so a table test can prove it against the technical design's route table: a
 * typo becomes a failing assertion here instead of a 404 at runtime.
 */
export const PATH_PROGRESS_ROUTES = {
  /** Read the step fold and the US-14 report of one journey's path. */
  read: { method: "GET", path: PATH_PROGRESS_PATH },
} as const satisfies Record<string, PublishedRoute>;

/**
 * Every step state the fold publishes, in the contract's own order.
 *
 * `api/progress.ts` holds the same closed list for its own fold read, exactly as `api/readiness.ts`
 * and `api/goalGap.ts` each hold the guards their own document needs: this card's allowlist admits
 * one API module and re-declaring another module's private guards is not what either does. W5.09b
 * reconciles both to the generated contract.
 */
const STEP_STATES: readonly StepState[] = [
  "not_started",
  "in_progress",
  "done",
  "skipped",
  "blocked",
];

/** Every skill state IDD §5.2 publishes, in the order a page reads them. */
export const SKILL_STATES: readonly SkillState[] = [
  "demonstrated",
  "practising",
  "familiar",
  "needs_review",
  "not_assessed",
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
 * Reports whether a contract-nullable text member is a non-empty string or `null`.
 *
 * The v4 documents declare these members with a `null` default, which the server always serialises,
 * so an absent member is a shorter document than the contract publishes and is refused rather than
 * read as `null`. Nothing is invented into text either way.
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
function isIdentifierList(value: unknown): value is string[] {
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
 * Reports whether a member is a count or watermark: a non-negative integer.
 * @param value Member of a parsed document.
 * @returns True when the value is an integer of at least zero.
 */
function isCount(value: unknown): value is number {
  return typeof value === "number" && Number.isInteger(value) && value >= 0;
}

/**
 * Reports whether a member is one of the contract's closed step states.
 * @param value Member of a parsed document.
 * @returns True for `not_started`, `in_progress`, `done`, `skipped` or `blocked`.
 */
function isStepState(value: unknown): value is StepState {
  return STEP_STATES.some((state) => state === value);
}

/**
 * Reports whether a member is one of IDD §5.2's closed skill states.
 * @param value Member of a parsed document.
 * @returns True for `not_assessed`, `familiar`, `practising`, `demonstrated` or `needs_review`.
 */
function isSkillState(value: unknown): value is SkillState {
  return SKILL_STATES.some((state) => state === value);
}

/**
 * Reports whether a parsed member carries every field of one recorded step state.
 * @param value Member of a parsed payload, still untrusted.
 * @returns True when the value may be rendered as one step's own state.
 */
function isStepProgress(value: unknown): value is StepProgress {
  return (
    isRecord(value) &&
    value.schema_version === 1 &&
    isNonEmptyString(value.step_key) &&
    isStepState(value.state) &&
    isNullableText(value.reason)
  );
}

/**
 * Reports whether a parsed member carries every field of the step fold.
 *
 * The entries are proved one by one because the page iterates them; a malformed entry would become
 * an unreadable row rather than an ordering defect. The fold's own uniqueness and next-step
 * invariants are the server's, and the one relation the page renders — that a named next step is a
 * step the fold carries — is proved beside it in `nextStepIsReported`.
 * @param value Member of the parsed payload, still untrusted.
 * @returns True when the value may be rendered as the step fold.
 */
function isProgressCheck(value: unknown): value is ProgressCheck {
  return (
    isRecord(value) &&
    value.schema_version === 1 &&
    isRecordVersion(value.path_version) &&
    isRecordVersion(value.goal_version) &&
    isCount(value.watermark) &&
    Array.isArray(value.steps) &&
    value.steps.every((entry: unknown) => isStepProgress(entry)) &&
    isNullableText(value.next_step) &&
    isNullableText(value.reason)
  );
}

/**
 * Reports whether the fold's named next step is one of the steps the fold reports.
 *
 * The contract refuses a fold that names a step it does not carry, and the page renders that name as
 * the step to open next; a fold that pointed elsewhere would label the wrong row.
 * @param check Fold whose members were proved one by one.
 * @returns True when no next step is named, or when the named key is one of the fold's entries.
 */
function nextStepIsReported(check: ProgressCheck): boolean {
  return (
    check.next_step === null || check.steps.some((entry) => entry.step_key === check.next_step)
  );
}

/**
 * Reports whether a parsed member carries every field of the activity and attempt counts.
 * @param value Member of a parsed payload, still untrusted.
 * @returns True when each count is a non-negative integer.
 */
function isProgressCounts(value: unknown): value is ProgressCounts {
  return (
    isRecord(value) &&
    isCount(value.planned_activities) &&
    isCount(value.completed_activities) &&
    isCount(value.attempts) &&
    isCount(value.accepted_evaluations)
  );
}

/**
 * Reports whether a parsed member carries every field of one stored skill row.
 *
 * The state is a member of the closed IDD §5.2 vocabulary, so a row reporting a state the page
 * cannot label is refused rather than rendered as an unknown badge.
 * @param value Member of a parsed payload, still untrusted.
 * @returns True when the value may be rendered as one skill's evidence row.
 */
function isSkillEvidenceRow(value: unknown): value is SkillEvidenceRow {
  return (
    isRecord(value) &&
    isNonEmptyString(value.skill_id) &&
    isSkillState(value.state) &&
    isIdentifierList(value.evidence_ids) &&
    isIdentifierList(value.objective_ids) &&
    isCount(value.watermark)
  );
}

/**
 * Reports whether a parsed member carries every field of the US-14 report.
 * @param value Member of the parsed payload, still untrusted.
 * @returns True when each metric group and every skill row is readable.
 */
function isProgressReport(value: unknown): value is ProgressReport {
  return (
    isRecord(value) &&
    isCount(value.watermark) &&
    isRecordVersion(value.plan_version) &&
    isRecordVersion(value.path_version) &&
    isProgressCounts(value.counts) &&
    isCount(value.learned_minutes) &&
    isCount(value.planned_minutes) &&
    Array.isArray(value.skills) &&
    value.skills.every((row: unknown) => isSkillEvidenceRow(row)) &&
    isCount(value.demonstrated) &&
    isCount(value.needs_review) &&
    isCount(value.not_assessed)
  );
}

/**
 * Reports whether the report's own totals describe its own skill rows.
 *
 * The three totals are separate members and the page shows each beside the rows, so a total that
 * disagreed with them would misreport the learner's evidence; the server's validator refuses such a
 * record and this module refuses to return one. `familiar` and `practising` rows are not totalled by
 * US-14 and are therefore not compared.
 * @param report Report whose members were proved one by one.
 * @returns True when each of the three totals equals the rows in exactly that state.
 */
function totalsMatchRows(report: ProgressReport): boolean {
  const rowsIn = (state: SkillState): number =>
    report.skills.filter((row) => row.state === state).length;
  return (
    rowsIn("demonstrated") === report.demonstrated &&
    rowsIn("needs_review") === report.needs_review &&
    rowsIn("not_assessed") === report.not_assessed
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
 * Sends the progress read and returns the `result` of its success envelope.
 *
 * A documented failure becomes `ApiError` before the status is inspected, because the envelope is
 * the server's own authority on what went wrong. A body that is neither envelope becomes `INTERNAL`
 * with the client's fixed message, so a proxy's HTML error page is never read as a progress report.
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
 * Builds the concrete path of one journey's path-progress read.
 * @param journeyId Server-issued journey identifier, encoded into its one segment.
 * @returns The concrete same-origin path the request is sent to.
 */
function pathProgressPath(journeyId: string): string {
  return PATH_PROGRESS_PATH.replace(JOURNEY_PARAM, encodeURIComponent(journeyId));
}

/**
 * Reads the journey's recorded step progress and its US-14 metrics, as two separate documents.
 *
 * The fold and the report answer different questions about the same journey and neither is derived
 * from the other, so this read returns them unchanged: the order of the steps, the state the fold
 * recorded, the next step and its reason, and beside them the minutes, counts and evidence-linked
 * skill rows. Nothing is counted, averaged or promoted here.
 * @param options Journey to read and the optional abort signal.
 * @returns The fold and the US-14 report, member by member proved.
 * @throws ApiError With `NOT_FOUND` (404) when this session cannot see the journey, it holds no
 * stored path, or it holds no approved plan to report minutes and activities against — one identical
 * answer, so no absence is an oracle — `STALE_VERSION` (409) when the plan the journey points at is
 * not approved, `UNAUTHENTICATED` (401) without a session, or `INTERNAL` when the response is
 * unreadable.
 */
export async function getPathProgress(options: PathProgressReadOptions): Promise<PathProgress> {
  const response = await request(pathProgressPath(options.journeyId), {
    method: PATH_PROGRESS_ROUTES.read.method,
    headers: { Accept: "application/json" },
    signal: options.signal,
  });
  const payload = response.payload;
  if (
    !isRecord(payload) ||
    payload.schema_version !== 1 ||
    !isProgressCheck(payload.progress_check) ||
    !nextStepIsReported(payload.progress_check) ||
    !isProgressReport(payload.progress_report) ||
    !totalsMatchRows(payload.progress_report)
  ) {
    throw ApiError.unreadable(response.status);
  }
  return {
    progress_check: payload.progress_check,
    progress_report: payload.progress_report,
  };
}
