/**
 * The review area: the reviews filed against a judgement and the form that files a new one.
 *
 * A dispute or correction is a second record beside the judgement, never a replacement for it
 * (IDD §5.2), so `FiledReviews` renders every filed review and keeps the judgement rendered above
 * untouched. When a correction produced a superseding judgement the filing returned, its body is
 * shown here beside the review that produced it, and the original stays readable.
 *
 * The form states the review-note version it asserts before the learner sends. The feedback route
 * publishes reviews but no version member, so the version is derived from the list the read
 * returned: 0 while no review of that kind is listed, 1 once one is. The server refuses any other
 * value as `STALE_VERSION`, which is rendered with both versions and one explicit reload that
 * re-reads the review list; nothing re-reads on a timer and nothing guesses a third value.
 *
 * The rationale is the learner's own paragraph and the material claim is theirs. Validation here is
 * completeness only: an empty rationale is refused with focus moved to the textarea, and every
 * policy refusal stays the server's typed answer. No text from any response is ever rendered as
 * markup except the feedback paragraph, which goes through the application's sanitised Markdown
 * pipeline.
 */
import { useEffect, useId, useRef, useState } from "react";
import type { JSX } from "react";
import { MarkdownView } from "../../components/MarkdownView";
import { expectedReviewVersion } from "../../api/assessment";
import type {
  Evaluation,
  EvaluationReview,
  EvaluationReviewFiling,
  EvaluationReviewKind,
  ReviewDraft,
} from "../../api/assessment";
import styles from "./AssessmentPage.module.css";
import { CriterionResults } from "./JudgementPanel";
import type { FailureInfo } from "./failures";
import type { AssessmentTarget } from "./assessmentTarget";

/** The filing state the page reports back to the form; one member is rendered at a time. */
export type ReviewNotice =
  | {
      /** No filing has been attempted, or the last one was cleared. */
      readonly kind: "idle";
    }
  | {
      /** The filing is in flight. */
      readonly kind: "sending";
    }
  | {
      /** The review committed, or replayed the filing the first request committed. */
      readonly kind: "filed";
      /** The filing result, with any superseding judgement the server kept. */
      readonly filing: EvaluationReviewFiling;
    }
  | {
      /** A review of this kind is already filed at a version the filing did not assert. */
      readonly kind: "stale";
      /** Review-note version the filing asserted. */
      readonly expectedVersion: number;
      /** Version the server holds, or null when the failure published none. */
      readonly actualVersion: number | null;
      /** The server's safe explanation. */
      readonly message: string;
    }
  | {
      /** The replay key already committed a different review. */
      readonly kind: "idempotency_conflict";
      /** The server's safe explanation. */
      readonly message: string;
    }
  | {
      /** The request failed for any other reason. */
      readonly kind: "failed";
      /** The typed failure the page recorded. */
      readonly failure: FailureInfo;
    };

/** Props of the reviews filed against one judgement. */
export type FiledReviewsProps = {
  /** Every review the feedback read published, oldest first. */
  readonly reviews: readonly EvaluationReview[];
  /** Whether the review list could be read; when false, filing stays unavailable. */
  readonly reviewsKnown: boolean;
  /** The superseding judgement a correction produced, when the page holds its body. */
  readonly superseding: Evaluation | null;
  /** The rubric the superseding judgement was made against. */
  readonly rubric: AssessmentTarget["rubric"];
  /** The failure that kept the review list from being read, or null. */
  readonly readFailure: FailureInfo | null;
  /** Whether a read is in flight. */
  readonly busy: boolean;
  /** Re-reads the review list on explicit request. */
  readonly onReload: () => void;
};

/** Props of the review filing form. */
export type ReviewFormProps = {
  /** Every review the feedback read published, used to derive the asserted version. */
  readonly reviews: readonly EvaluationReview[];
  /** Whether the review list could be read; when false the form cannot be used. */
  readonly reviewsKnown: boolean;
  /** The filing state the page recorded. */
  readonly notice: ReviewNotice;
  /** Whether the page is waiting on a filing or a re-read. */
  readonly busy: boolean;
  /** Asks the page to file the review the learner stated. */
  readonly onFile: (draft: ReviewDraft) => void;
  /** Re-reads the review list on explicit request. */
  readonly onReload: () => void;
};

/** The two kinds of review, in the order the controls present them. */
const KINDS: readonly EvaluationReviewKind[] = ["dispute", "correction"];

/** Label of each kind's radio control. */
const KIND_LABELS: Readonly<Record<EvaluationReviewKind, string>> = {
  dispute: "Dispute this judgement",
  correction: "Correct this judgement",
};

/** One sentence saying what each kind does, so a label is never the only explanation. */
const KIND_HINTS: Readonly<Record<EvaluationReviewKind, string>> = {
  dispute:
    "You disagree with how the judgement read your response. The judgement stays exactly as it is " +
    "and the dispute is recorded beside it.",
  correction:
    "You supply a correction, for example a reviewed claim. A correction may produce a superseding " +
    "judgement, and the original judgement stays readable.",
};

/** Label of each kind in the history list. */
const KIND_NAMES: Readonly<Record<EvaluationReviewKind, string>> = {
  dispute: "Dispute",
  correction: "Correction",
};

/** The editable values of one review, exactly as the learner typed and chose them. */
type Draft = {
  readonly kind: EvaluationReviewKind;
  readonly rationale: string;
  readonly material: boolean;
};

/**
 * Renders one filed review with its rationale, materiality and any superseding reference.
 * @param props The review the feedback read published.
 * @returns The review as a list item.
 */
function FiledReview({ review }: { readonly review: EvaluationReview }): JSX.Element {
  const supersedingId = review.superseding_evaluation_id ?? null;
  return (
    <li className={styles.criterion}>
      <h3 className={styles.criterionTitle}>{KIND_NAMES[review.kind]}</h3>
      <p className={styles.body}>{review.rationale}</p>
      <dl className={styles.flags}>
        <div className={styles.flag}>
          <dt className={styles.flagTerm}>Material</dt>
          <dd className={styles.flagValue}>
            {review.material
              ? "Yes: the affected competency projection is sent to review."
              : "No: the projection is not sent to review by this claim."}
          </dd>
        </div>
        <div className={styles.flag}>
          <dt className={styles.flagTerm}>Filed at</dt>
          <dd className={styles.flagValue}>{review.requested_at}</dd>
        </div>
      </dl>
      {supersedingId === null ? null : (
        <p className={styles.hint}>
          A superseding judgement was recorded:{" "}
          <code className={styles.code}>{supersedingId}</code>
        </p>
      )}
    </li>
  );
}

/**
 * Renders the superseding judgement a correction produced, beside the review that produced it.
 *
 * Only the body the filing returned is shown; a review read later publishes the superseding
 * identifier and no body, so the page states the identifier there instead of inventing a judgement.
 * @param props The superseding judgement and the rubric it was made against.
 * @returns The superseding judgement, with its own feedback and criterion results.
 */
function SupersedingJudgement({
  superseding,
  rubric,
}: {
  readonly superseding: Evaluation;
  readonly rubric: AssessmentTarget["rubric"];
}): JSX.Element {
  const headingId = useId();
  return (
    <section className={styles.notice} aria-labelledby={headingId}>
      <h3 className={styles.noticeTitle} id={headingId}>
        The superseding judgement a correction produced
      </h3>
      <dl className={styles.flags}>
        <div className={styles.flag}>
          <dt className={styles.flagTerm}>Judgement</dt>
          <dd className={styles.flagValue}>
            <code className={styles.code}>{superseding.id}</code>
          </dd>
        </div>
        <div className={styles.flag}>
          <dt className={styles.flagTerm}>Judged at</dt>
          <dd className={styles.flagValue}>{superseding.evaluated_at}</dd>
        </div>
      </dl>
      <MarkdownView markdown={superseding.feedback} />
      <CriterionResults criterionResults={superseding.criterion_results} rubric={rubric} />
    </section>
  );
}

/**
 * Renders every review filed against the displayed judgement, or states that the list is unknown.
 * @param props The published reviews, any superseding judgement and the reload control.
 * @returns The review-history region.
 */
export function FiledReviews({
  reviews,
  reviewsKnown,
  superseding,
  rubric,
  readFailure,
  busy,
  onReload,
}: FiledReviewsProps): JSX.Element {
  const headingId = useId();

  return (
    <section className={styles.section} aria-labelledby={headingId}>
      <h2 className={styles.sectionTitle} id={headingId}>
        Reviews filed against this judgement
      </h2>
      {reviewsKnown ? (
        // A known list is described as second records, so no reader expects the judgement to move.
        <p className={styles.body}>
          A review is a second record beside the judgement, not a replacement for it. The judgement
          you read above stays exactly as the server recorded it.
        </p>
      ) : (
        // An unknown list blocks filing: the asserted version cannot be derived from reviews that
        // were never read, and the page refuses to guess it.
        <div className={styles.refusal} role="note">
          <p className={styles.noticeTitle}>The review list could not be read</p>
          <p>
            This page will not guess the review-note version a filing would assert, so filing a
            dispute or a correction stays unavailable until the list can be read. The judgement above
            is unaffected.
          </p>
          {readFailure === null ? null : (
            <p>
              {readFailure.message}
              {readFailure.code === null ? null : (
                <>
                  {" "}
                  Reported error code: <code className={styles.code}>{readFailure.code}</code>
                </>
              )}
            </p>
          )}
          <p>
            <button
              className={styles.secondaryButton}
              disabled={busy}
              onClick={onReload}
              type="button"
            >
              {busy ? "Reading the review list" : "Reload the review list"}
            </button>
          </p>
        </div>
      )}
      {/* An empty known list is stated, rather than leaving the region looking unread. */}
      {reviewsKnown && reviews.length === 0 ? (
        <p className={styles.body}>
          No dispute and no correction has been filed against this judgement.
        </p>
      ) : null}
      {reviewsKnown && reviews.length > 0 ? (
        <ul className={styles.list}>
          {reviews.map((review) => (
            <FiledReview key={review.kind} review={review} />
          ))}
        </ul>
      ) : null}
      {superseding === null ? null : (
        <SupersedingJudgement superseding={superseding} rubric={rubric} />
      )}
    </section>
  );
}

/**
 * Renders the form that files one dispute or correction at the version it asserts.
 * @param props The published reviews, the page's filing state and the two callbacks.
 * @returns The filing form region.
 */
export function ReviewForm({
  reviews,
  reviewsKnown,
  notice,
  busy,
  onFile,
  onReload,
}: ReviewFormProps): JSX.Element {
  const prefix = useId();
  const titleId = `${prefix}-title`;
  const kindName = `${prefix}-kind`;
  const rationaleId = `${prefix}-rationale`;
  const rationaleHintId = `${prefix}-rationale-hint`;
  const materialId = `${prefix}-material`;
  const versionId = `${prefix}-version`;
  const alertRef = useRef<HTMLDivElement>(null);
  const rationaleRef = useRef<HTMLTextAreaElement>(null);
  const [draft, setDraft] = useState<Draft>({ kind: "dispute", rationale: "", material: false });
  const [rationaleError, setRationaleError] = useState<string | null>(null);

  // A new refusal moves focus to the notice, so a keyboard user reads the reason before returning
  // to the form. The notice's object identity changes only when the page records a new one.
  useEffect(() => {
    if (notice.kind === "stale" || notice.kind === "idempotency_conflict" || notice.kind === "failed") {
      alertRef.current?.focus();
    }
  }, [notice]);

  // The asserted version follows the list the read returned and the kind the learner chose: 0
  // while no review of that kind is listed and 1 once one is.
  const expectedVersion = expectedReviewVersion(reviews, draft.kind);
  // Filing waits while a request is in flight and while the list has not been read.
  const disabled = busy || !reviewsKnown;

  /**
   * Validates the rationale and asks the page to file the review.
   *
   * The version asserted is derived at submit time from the list the read returned and the kind the
   * learner chose, so a refusal never leaves the form asserting a version it no longer displays.
   * @returns Nothing; the request is the page's operation.
   */
  const submit = (): void => {
    // Completeness only: an empty paragraph is refused here, and every policy refusal stays the
    // server's typed answer, which this form renders with its own code.
    if (draft.rationale.trim() === "") {
      setRationaleError("Write one paragraph saying what you dispute or correct.");
      rationaleRef.current?.focus();
      return;
    }
    setRationaleError(null);
    // The version is derived at submit time, so a refusal never leaves the form asserting a value
    // it no longer displays.
    onFile({
      kind: draft.kind,
      rationale: draft.rationale,
      material: draft.material,
      expectedVersion,
    });
  };

  return (
    <section className={styles.section} aria-labelledby={titleId}>
      <h2 className={styles.sectionTitle} id={titleId}>
        Dispute or correct this judgement
      </h2>
      <p className={styles.body}>
        The judgement stays recorded whether you dispute it or correct it. A material review sends
        the affected competency projection to review; it never silently upgrades or erases the
        judgement it argues about.
      </p>
      {reviewsKnown ? (
        <>
          <fieldset className={styles.field}>
            <legend className={styles.label}>What this review does</legend>
            {KINDS.map((kind) => (
              <div key={kind}>
                <input
                  checked={draft.kind === kind}
                  disabled={disabled}
                  id={`${kindName}-${kind}`}
                  name={kindName}
                  onChange={() => setDraft((current) => ({ ...current, kind }))}
                  type="radio"
                  value={kind}
                />
                <label htmlFor={`${kindName}-${kind}`}> {KIND_LABELS[kind]}</label>
                <p className={styles.hint}>{KIND_HINTS[kind]}</p>
              </div>
            ))}
          </fieldset>
          <div className={styles.field}>
            <label className={styles.label} htmlFor={rationaleId}>
              Your rationale
            </label>
            <p className={styles.hint} id={rationaleHintId}>
              Say what you dispute or correct, in one paragraph and in your own words. Your words are
              stored with the review and are never copied into the judgement.
            </p>
            <textarea
              aria-describedby={
                rationaleError === null ? rationaleHintId : `${rationaleHintId} ${rationaleId}-error`
              }
              aria-invalid={rationaleError !== null}
              className={styles.textarea}
              disabled={disabled}
              id={rationaleId}
              onChange={(event) => {
                const value = event.target.value;
                setRationaleError(null);
                setDraft((current) => ({ ...current, rationale: value }));
              }}
              ref={rationaleRef}
              rows={5}
              value={draft.rationale}
            />
            {rationaleError === null ? null : (
              <p className={styles.error} id={`${rationaleId}-error`}>
                {rationaleError}
              </p>
            )}
          </div>
          <p className={styles.field}>
            <input
              checked={draft.material}
              disabled={disabled}
              id={materialId}
              onChange={(event) => {
                const value = event.target.checked;
                setDraft((current) => ({ ...current, material: value }));
              }}
              type="checkbox"
            />
            <label htmlFor={materialId}>
              {" "}
              This review is material: send the affected competency projection to review.
            </label>
          </p>
          <p className={styles.body} id={versionId}>
            The review-note version this filing asserts is <strong>{expectedVersion}</strong>:{" "}
            {expectedVersion === 0
              ? "no review of this kind is listed for this judgement."
              : "one review of this kind is listed for this judgement."}{" "}
            The server refuses any other value as a stale version, which this page then shows with
            both versions and a reload.
          </p>
          <div className={styles.actions}>
            <button className={styles.button} disabled={disabled} onClick={submit} type="button">
              {busy ? "Filing your review" : "File this review"}
            </button>
          </div>
        </>
      ) : (
        <p className={styles.body}>
          The review list has not been read, so this form cannot state the review-note version a
          filing would assert. Reload the review list first.
        </p>
      )}
      <p aria-live="polite" role="status">
        {notice.kind === "sending" ? "Filing your review. Your paragraph stays on the form." : ""}
      </p>
      {notice.kind === "stale" ? (
        <div className={styles.alert} ref={alertRef} role="alert" tabIndex={-1}>
          <p className={styles.alertTitle}>The filing was refused as a stale review version</p>
          <p>
            This filing asserted review-note version {notice.expectedVersion}.{" "}
            {notice.actualVersion === null
              ? "The server holds a version this failure did not publish."
              : `The server holds version ${String(notice.actualVersion)}.`}
          </p>
          <p>{notice.message}</p>
          <p>
            Reloading re-reads the review list and leaves your paragraph exactly as it is; nothing is
            submitted.
          </p>
          <p>
            <button
              className={styles.secondaryButton}
              disabled={busy}
              onClick={onReload}
              type="button"
            >
              {busy ? "Reading the review list" : "Reload the review list"}
            </button>
          </p>
        </div>
      ) : null}
      {notice.kind === "idempotency_conflict" ? (
        <div className={styles.alert} ref={alertRef} role="alert" tabIndex={-1}>
          <p className={styles.alertTitle}>This replay key already committed a different review</p>
          <p>{notice.message}</p>
          <p>
            Your paragraph is unchanged. Filing again starts a new attempt with a new replay key.
          </p>
        </div>
      ) : null}
      {notice.kind === "failed" ? (
        <div className={styles.alert} ref={alertRef} role="alert" tabIndex={-1}>
          <p className={styles.alertTitle}>The review could not be filed</p>
          <p>{notice.failure.message}</p>
          {notice.failure.code === null ? null : (
            <p>
              Reported error code: <code className={styles.code}>{notice.failure.code}</code>
            </p>
          )}
          <p>Your paragraph is unchanged, and the same review can be filed again.</p>
        </div>
      ) : null}
      {notice.kind === "filed" ? (
        <div className={styles.notice} role="status">
          <p className={styles.noticeTitle}>
            {notice.filing.replayed
              ? "This filing replayed the review already recorded"
              : "Your review was recorded"}
          </p>
          <p>
            The judgement above is unchanged; a review is a second record beside it and never a
            replacement.{" "}
            {notice.filing.superseding_evaluation == null
              ? "The filing recorded no superseding judgement."
              : "The filing also recorded a superseding judgement, shown with the review."}
          </p>
        </div>
      ) : null}
    </section>
  );
}
