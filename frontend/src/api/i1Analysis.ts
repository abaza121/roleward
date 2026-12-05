/**
 * Typed same-origin transport for one journey's gap review (PRD US-06, plan §5 S2-05).
 *
 * Two operations, both taken from `generated.d.ts`: the decision route
 * (`PUT /api/v1/journeys/{journey_id}/gap-review`) and the read that a reload of the review uses
 * (`GET /api/v1/journeys/{journey_id}/gap-review/{gap_id}`). Every path, request member and result
 * member is a generated type, so a field the server renames fails `npm run typecheck` here instead
 * of reaching a learner as `undefined`; this module hand-writes no response shape, and the whole
 * committed document is the operation's own `result`.
 *
 * **Session authority.** An unsafe call carries the session's `X-CSRF-Token` and the
 * `Idempotency-Key` the route documents. Both are arguments on every call and are copied from the
 * caller's in-memory session view: this module reads no storage, no cookie and no URL, and keeps no
 * credential. The journey and gap identifiers come from the caller's authorised read, never from a
 * form field, so nothing a learner types can widen the scope.
 *
 * **One attempt, one replay key.** The route binds the key to the request body, and the body
 * carries `corrected_at` (the contract states it rather than stamping it), so a retry of the same
 * decision must present the same key *and* the same instant. `CorrectionAttempts` holds that pair:
 * the same decision at the same expected version returns the attempt it already minted, and a
 * changed decision — or a decision restated against a reloaded version — mints a new key and a new
 * instant. A retry therefore replays the first commit instead of writing a second reviewed version,
 * and a different decision is a different request rather than a conflict. The keys live in the
 * form's memory, never in browser storage.
 *
 * **Conflicts are typed results, not exceptions.** Both conflict codes the route documents are
 * returned as members of `CorrectionOutcome`: a `STALE_VERSION` carries the version the caller
 * asserted and the version the server holds, so a form can show both and offer an explicit reload,
 * and an `IDEMPOTENCY_CONFLICT` is its own member so a changed body under one key is shown
 * distinctly. Every other refusal stays the shell's `ApiError`, which the caller switches on by
 * `code` and `retryable` rather than by message text.
 */
import { ApiError } from "./client";
import type { ApiErrorDetails } from "./client";
import type { components, operations, paths } from "./generated";

/** What the learner did to the displayed mapping, from the contract's closed set (US-06). */
export type CorrectionIntent = components["schemas"]["CorrectionKind"];

/**
 * The classifications a correction can state.
 *
 * The review policy keeps a correction a *self-report*: the classification it accepts is the set
 * the self-reported basis supports (`GAP_BASIS_CLASSIFICATIONS[SELF_REPORTED]` — supported,
 * partially supported, confirmed learning gap — IDD §5.1), so a transfer hypothesis or an unknown
 * cannot be stated as the learner's own change. Offering the whole generated vocabulary would send
 * a value the route refuses with `INVALID_DOCUMENT` after the learner had filled the form in, so
 * this type narrows it at the point the form builds a decision.
 */
export type CorrectionClassification = Extract<
  components["schemas"]["GapClassification"],
  "supported" | "partially_supported" | "confirmed_learning_gap"
>;

/**
 * One self-reported claim the learner's correction rests on, pinned to the version they read.
 *
 * The identifier and version are the analysis's own `claim_refs` members. A claim the learner did
 * not read — or one backed by a stored source — is refused by the review policy, which is why the
 * form offers only the claims its caller read and never mints one here.
 */
export type CorrectionCitation = {
  /** `claim:<uuid7>` identifier the learner read. */
  readonly claimId: string;
  /** Record version of that claim, pinned rather than looked up as "latest". */
  readonly version: number;
};

/** The displayed review version a decision is stated against, from the caller's authorised read. */
export type GapReviewTarget = {
  /** Journey the review belongs to; the session and the path prove the scope. */
  readonly journeyId: string;
  /** `gap:<uuid7>` identifier of the analysis under review. */
  readonly gapId: string;
  /** The analysis version the learner is looking at; a different stored version is stale. */
  readonly expectedVersion: number;
  /** `profile:<uuid7>` identifier of the profile the correction is recorded on. */
  readonly profileId: string;
  /** Profile version the caller last read, or null when it asserts no profile version exists. */
  readonly expectedProfileVersion: number | null;
};

/**
 * One decision exactly as the learner can state it, discriminated by intent.
 *
 * The union carries only what the learner may change: their intent, their own words and — for a
 * correction — the statement they make and the claims it rests on. The analysed skill, the mapping
 * edge and the requirement are absent, so no decision this module can send edits the mapping or
 * asserts competence: a correction replaces the learner's own statement with a self-report.
 */
export type CorrectionDecision =
  | {
      /** The learner confirmed the mapping as the analysis proposed it. */
      readonly intent: "confirm";
      /** The learner's own reason, in their words. */
      readonly note: string;
    }
  | {
      /** The learner removed the mapping from their review; its history stays readable. */
      readonly intent: "remove";
      /** The learner's own reason, in their words. */
      readonly note: string;
    }
  | {
      /** The learner replaced the proposed statement with their own. */
      readonly intent: "correct";
      /** The statement the learner makes, from the self-reported set. */
      readonly classification: CorrectionClassification;
      /** The claims the statement rests on, at least one, each pinned to the version read. */
      readonly citations: readonly [CorrectionCitation, ...CorrectionCitation[]];
      /** The learner's own reason, in their words. */
      readonly note: string;
    };

/**
 * One replay-safe attempt: the key that identifies it and the instant bound to that key.
 *
 * Both members are part of the request the idempotency receipt is compared against, so a retry that
 * keeps the key but stamps a new instant is the documented `IDEMPOTENCY_CONFLICT`. Keeping them
 * together is what makes "retry" and "a new decision" two different operations.
 */
export type CorrectionAttempt = {
  /** `Idempotency-Key` header value for this attempt. */
  readonly idempotencyKey: string;
  /** `corrected_at` of this attempt, timezone-aware, reused with the key. */
  readonly correctedAt: string;
};

/** The committed review document `reviewJourneyGap` publishes; `replayed` marks a replayed receipt. */
export type ReviewedGap =
  operations["reviewJourneyGap"]["responses"][200]["content"]["application/json"]["result"];

/** One stored review version, exactly as `readJourneyGapReview` publishes it. */
export type StoredReview =
  operations["readJourneyGapReview"]["responses"][200]["content"]["application/json"]["result"];

/** One decision body, exactly as the decision route publishes it. */
type ReviewSubmission =
  operations["reviewJourneyGap"]["requestBody"]["content"]["application/json"];

/**
 * What one decision reported: a committed version, or one of the two conflicts the route documents.
 *
 * A conflict keeps every value the learner entered, because nothing here rewrites or clears them:
 * the outcome is a value the form renders beside the fields it still holds.
 */
export type CorrectionOutcome =
  | {
      /** The decision committed, or replayed the receipt the first attempt committed. */
      readonly kind: "committed";
      /** The committed reviewed versions, the correction and the replay flag. */
      readonly result: ReviewedGap;
    }
  | {
      /** The stored version moved on from the one this decision asserted; nothing was written. */
      readonly kind: "stale";
      /** Version the request asserted, which is the version the form displayed. */
      readonly expectedVersion: number;
      /** Version the server holds, or null when the failure carried no allowlisted value. */
      readonly actualVersion: number | null;
      /** The server's safe explanation, rendered as text and never as markup. */
      readonly message: string;
    }
  | {
      /** The key already committed a different request; nothing was written. */
      readonly kind: "idempotency_conflict";
      /** The server's safe explanation, rendered as text and never as markup. */
      readonly message: string;
    };

/** Path template parameter the generated document publishes for a journey segment. */
const JOURNEY_PARAM = "{journey_id}";

/** Path template parameter the generated document publishes for a gap segment. */
const GAP_PARAM = "{gap_id}";

/** Path template of one journey's review collection. */
const DECISION_PATH: Extract<keyof paths, `/api/v1/journeys/${string}/gap-review`> =
  "/api/v1/journeys/{journey_id}/gap-review";

/** Path template of one stored review version. */
const REVIEW_PATH: Extract<keyof paths, `/api/v1/journeys/${string}/gap-review/{gap_id}`> =
  "/api/v1/journeys/{journey_id}/gap-review/{gap_id}";

/** Allowlisted detail key that carries the version the request asserted. */
const EXPECTED_VERSION_DETAIL = "expected_version";

/** Allowlisted detail key that carries the version the store holds. */
const ACTUAL_VERSION_DETAIL = "actual_version";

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
 * Sends one review request and returns the `result` of its success envelope.
 *
 * A documented failure becomes `ApiError` before the status is inspected, because the envelope is
 * the server's own authority on what went wrong. The two conflict codes are then translated by the
 * caller into its typed outcome; a body that is neither envelope becomes `INTERNAL` with a fixed
 * message, so an HTML error page from a proxy is never rendered as a review result.
 * @param path Versioned path below `/api/v1`, built from a generated template.
 * @param init Method, headers and body of the request.
 * @returns The success envelope's result, still typed as `unknown` for the caller to narrow.
 * @throws ApiError For a documented failure envelope, an unenveloped non-ok response, or a body that
 * is not the documented success envelope.
 */
async function request(path: string, init: RequestInit): Promise<unknown> {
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
  return document.result;
}

/**
 * Builds the versioned path of one journey's decision route.
 * @param journeyId Server-issued journey identifier, encoded into the one path segment.
 * @returns The concrete path the request is sent to.
 */
function decisionPath(journeyId: string): string {
  return DECISION_PATH.replace(JOURNEY_PARAM, encodeURIComponent(journeyId));
}

/**
 * Builds the versioned path of one stored review version.
 * @param journeyId Journey the review belongs to.
 * @param gapId `gap:<uuid7>` identifier, encoded into the one path segment.
 * @returns The concrete path the request is sent to.
 */
function reviewPath(journeyId: string, gapId: string): string {
  return REVIEW_PATH.replace(JOURNEY_PARAM, encodeURIComponent(journeyId)).replace(
    GAP_PARAM,
    encodeURIComponent(gapId),
  );
}

/**
 * Builds the request body of one decision, member by member from the learner's own values.
 *
 * A `confirm` or a `remove` carries no classification and no cited claim, because the review
 * contract refuses both on those intents; only a `correct` states them. Nothing is derived from the
 * analysis, so the mapping, the analysed skill and the requirement cannot be changed here.
 * @param target Displayed review version the decision is stated against.
 * @param decision The learner's decision, exactly as they stated it.
 * @param correctedAt Instant bound to this attempt's replay key.
 * @returns The typed request body the route documents.
 */
function submission(
  target: GapReviewTarget,
  decision: CorrectionDecision,
  correctedAt: string,
): ReviewSubmission {
  const shared = {
    schema_version: 1,
    gap_id: target.gapId,
    expected_version: target.expectedVersion,
    profile_id: target.profileId,
    expected_profile_version: target.expectedProfileVersion,
    note: decision.note,
    corrected_at: correctedAt,
  } as const;
  if (decision.intent === "correct") {
    return {
      ...shared,
      intent: decision.intent,
      classification: decision.classification,
      claim_refs: decision.citations.map((citation) => ({
        schema_version: 1,
        id: citation.claimId,
        version: citation.version,
      })),
    };
  }
  return { ...shared, intent: decision.intent, classification: null, claim_refs: [] };
}

/**
 * Reads one allowlisted version detail, refusing anything that is not a record version.
 * @param details Allowlisted failure details, still untrusted.
 * @param key Detail key the failure is expected to carry.
 * @returns The version, or null when the failure carried no usable value for that key.
 */
function detailVersion(details: ApiErrorDetails, key: string): number | null {
  const value = details[key];
  if (typeof value !== "number" || !Number.isInteger(value) || value < 1) {
    return null;
  }
  return value;
}

/**
 * Translates the two conflict codes the review route documents into their typed outcome.
 * @param error Failure the request reported.
 * @returns The typed outcome, or null for a failure that is not one of those conflicts.
 */
function conflict(error: ApiError, target: GapReviewTarget): CorrectionOutcome | null {
  if (error.status !== 409) {
    return null;
  }
  switch (error.code) {
    case "STALE_VERSION":
      return {
        kind: "stale",
        expectedVersion:
          detailVersion(error.details, EXPECTED_VERSION_DETAIL) ?? target.expectedVersion,
        actualVersion: detailVersion(error.details, ACTUAL_VERSION_DETAIL),
        message: error.message,
      };
    case "IDEMPOTENCY_CONFLICT":
      return { kind: "idempotency_conflict", message: error.message };
    default:
      return null;
  }
}

/**
 * Sends one decision at the displayed version and reports what the server answered.
 *
 * The body is the learner's decision plus the attempt's instant; the header is the attempt's key.
 * The same attempt sent twice replays the receipt the first attempt committed, and a decision
 * stated against a version that has moved on returns the `stale` outcome with nothing written.
 * @param options Target, decision, attempt and the session's CSRF token.
 * @returns A committed version, or one of the two typed conflicts.
 * @throws ApiError With `UNAUTHENTICATED`, `ACCESS_DENIED`, `NOT_FOUND` or `INVALID_DOCUMENT` for a
 * refusal that is not a conflict, and `INTERNAL` when the response is unreadable.
 */
export async function submitCorrection(options: {
  target: GapReviewTarget;
  decision: CorrectionDecision;
  attempt: CorrectionAttempt;
  csrfToken: string;
}): Promise<CorrectionOutcome> {
  const { target, decision, attempt } = options;
  let result: unknown;
  try {
    result = await request(decisionPath(target.journeyId), {
      method: "PUT",
      headers: {
        Accept: "application/json",
        "Content-Type": "application/json",
        "X-CSRF-Token": options.csrfToken,
        "Idempotency-Key": attempt.idempotencyKey,
      },
      body: JSON.stringify(submission(target, decision, attempt.correctedAt)),
    });
  } catch (error) {
    const typed = error instanceof ApiError ? conflict(error, target) : null;
    if (typed === null) {
      throw error;
    }
    return typed;
  }
  // The envelope check proves the discriminant; the payload is the generated result document, so
  // this one assertion is the deliberate narrowing at the network boundary.
  return { kind: "committed", result: result as ReviewedGap };
}

/**
 * Reads the current stored review version, which is what an explicit reload shows.
 *
 * The read is the only way the displayed version changes: nothing here re-reads on its own, so a
 * stale refusal never silently replaces the version the learner is editing against.
 * @param options Journey, analysis identifier and, when history is wanted, the exact record version.
 * @returns The stored analysis version, its record version and whether a newer one exists.
 * @throws ApiError With `NOT_FOUND` for an identifier this session cannot see, which an unknown one
 * and another journey's share, `UNAUTHENTICATED` for an expired session, `INVALID_DOCUMENT` when
 * the requested version is not a version-2 gap analysis, or `INTERNAL` for an unreadable response.
 */
export async function readCorrectionVersion(options: {
  journeyId: string;
  gapId: string;
  version?: number;
}): Promise<StoredReview> {
  const query = options.version === undefined ? "" : `?version=${String(options.version)}`;
  const result = await request(`${reviewPath(options.journeyId, options.gapId)}${query}`, {
    method: "GET",
    headers: { Accept: "application/json" },
  });
  return result as StoredReview;
}

/**
 * Builds the stable identity of one decision: everything the request body carries but the instant.
 *
 * The replay key is bound to the body, so two decisions are the same attempt exactly when this
 * value matches. The instant is deliberately absent: it belongs to the attempt, and re-stamping it
 * on a retry would be the `IDEMPOTENCY_CONFLICT` this class exists to avoid.
 * @param target Displayed review version the decision is stated against.
 * @param decision The learner's decision.
 * @returns A deterministic string identifying that decision at that version.
 */
function decisionFingerprint(target: GapReviewTarget, decision: CorrectionDecision): string {
  const citations =
    decision.intent === "correct"
      ? decision.citations.map((citation) => `${citation.claimId}@${String(citation.version)}`)
      : [];
  return JSON.stringify([
    target.journeyId,
    target.gapId,
    target.expectedVersion,
    target.profileId,
    target.expectedProfileVersion,
    decision.intent,
    decision.intent === "correct" ? decision.classification : null,
    citations,
    decision.note,
  ]);
}

/**
 * Mints one replaysafe attempt per decision, and a new one when the decision changes.
 *
 * A retry is the learner pressing send again on the same screen, so the same decision at the same
 * expected version returns the attempt already minted — same key, same `corrected_at` — and the
 * second request replays the first commit. Changing any part of the decision, or restating it
 * against the version a reload reported, is a different body and gets a fresh key and instant. The
 * caller holds one instance in a ref: keys live in the form's memory, never in browser storage.
 */
export class CorrectionAttempts {
  readonly #mint: () => string;

  readonly #clock: () => Date;

  #fingerprint: string | null = null;

  #attempt: CorrectionAttempt | null = null;

  /**
   * Builds one attempt holder.
   * @param options Key source and clock, overridden by a test so a key and an instant are fixed.
   */
  constructor(
    options: {
      /** Returns a fresh replay key; `crypto.randomUUID` by default. */
      mint?: () => string;
      /** Returns the instant an attempt is stamped with; the current time by default. */
      clock?: () => Date;
    } = {},
  ) {
    this.#mint = options.mint ?? (() => crypto.randomUUID());
    this.#clock = options.clock ?? (() => new Date());
  }

  /**
   * Returns the attempt one decision should be sent with.
   * @param target Displayed review version the decision is stated against.
   * @param decision The learner's decision.
   * @returns The attempt already minted for this decision, or a new key and instant.
   */
  begin(target: GapReviewTarget, decision: CorrectionDecision): CorrectionAttempt {
    const fingerprint = decisionFingerprint(target, decision);
    const current = this.#attempt;
    if (current !== null && fingerprint === this.#fingerprint) {
      return current;
    }
    const minted: CorrectionAttempt = {
      idempotencyKey: this.#mint(),
      correctedAt: this.#clock().toISOString(),
    };
    this.#fingerprint = fingerprint;
    this.#attempt = minted;
    return minted;
  }

  /**
   * Forgets the current attempt, so the next decision mints a fresh key.
   *
   * This is the recovery from the one conflict a retry cannot resolve: a key the server already
   * bound to another body is spent, and sending the learner's edits again needs a new attempt.
   * @returns Nothing; the held attempt is dropped.
   */
  clear(): void {
    this.#fingerprint = null;
    this.#attempt = null;
  }

  /**
   * Reports the attempt currently held, if any.
   * @returns The attempt last minted, or null before the first decision and after `clear`.
   */
  get current(): CorrectionAttempt | null {
    return this.#attempt;
  }
}
