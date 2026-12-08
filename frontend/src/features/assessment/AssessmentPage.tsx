/**
 * The assessment page: one attempt, judged against the frozen rubric the lesson opened with.
 *
 * The page judges nothing itself. It reads the frozen target from the router entry the lesson writes
 * (`useLocation().state`), validates it as untrusted state, shows the whole rubric before the learner
 * types, submits the response to the attempt route, asks the assessment route to judge the stored
 * attempt, and renders the criterion outcomes, rationale, response slices and provenance the server
 * published. There is no client-side rubric, no derived score, no overall verdict and no hiring
 * probability: the aggregate is named only to state that it is not presented as a grade.
 *
 * **Frozen, not latest.** The submission body names the activity, lesson version, rubric identifier
 * and rubric version the target carried. If a stored attempt or judgement names different material,
 * both values are printed and the form refuses to submit against the stale target, so a later
 * refresh can never be mistaken for the material the learner saw.
 *
 * **One key per logical request.** Every unsafe call carries the session's in-memory `X-CSRF-Token`
 * and a key the page mints for that exact request body. A retry of a failed request presents the
 * same key and replays its receipt; a second attempt after a judgement is a new logical request — a
 * new attempt is a new identifier even when the words are identical — and receives a fresh key.
 * Nothing is read from or written to browser storage.
 *
 * **A judgement is replaced only by a new judgement.** A retry keeps the previous judgement on the
 * screen while the new attempt and its assessment are in flight, and only the assessment response
 * replaces it. A failed submission or assessment keeps the learner's text and reports the failure
 * with its published code.
 *
 * **Reviews are second records.** The feedback read supplies the reviews already filed and the
 * judgement that stands for the attempt; the review form derives the asserted review-note version
 * from that list (0 with no review of that kind, 1 with one). A stale refusal shows both versions
 * and one explicit reload, and the original judgement stays readable beside the review.
 *
 * **The sequence is stated once.** The ready view opens with one ordered list naming the five steps
 * — write the answer, read the criteria, submit the attempt, read the rubric feedback, then retry
 * or review — and the list carries no control, no promise of a pass and no score. The rubric stays
 * before the attempt form, the attempt region is labelled in those words, and a judgement states
 * that the feedback is on this attempt only, so a retry reads as a new filed attempt rather than an
 * edit of the earlier one.
 *
 * **States are announced.** One live region states what the page is doing; a refusal is an alert
 * that receives focus; the rubric, the form, the judgement, the frozen material and the review area
 * are labelled regions under one top-level heading, and every control is reached with the keyboard.
 */
import { useEffect, useId, useRef, useState } from "react";
import type { JSX } from "react";
import { Link, useLocation } from "react-router";
import { EmptyState } from "../../components/EmptyState";
import { LoadingState } from "../../components/LoadingState";
import { ApiError } from "../../api/client";
import {
  assessAttempt,
  fileEvaluationReview,
  readAttemptFeedback,
  submitAttempt,
} from "../../api/assessment";
import type {
  AssistanceLevel,
  Attempt,
  AttemptDraft,
  AttemptFeedback,
  AttemptSubmissionResult,
  AssistanceClassification,
  Evaluation,
  EvaluationReview,
  EvidenceMethod,
  ReviewDraft,
} from "../../api/assessment";
import { useSession } from "../auth/sessionContext";
import { AttemptForm } from "./AttemptForm";
import { FrozenMaterialFacts } from "./FrozenMaterial";
import type { FrozenMaterialView } from "./FrozenMaterial";
import { JudgementPanel } from "./JudgementPanel";
import { FiledReviews, ReviewForm } from "./ReviewPanel";
import type { ReviewNotice } from "./ReviewPanel";
import { TargetSummary } from "./TargetSummary";
import { RubricPanel } from "./RubricPanel";
import { readAssessmentTarget, mismatchesWithMaterial } from "./assessmentTarget";
import { failureInfo } from "./failures";
import type { FailureInfo } from "./failures";
import styles from "./AssessmentPage.module.css";

/** The request the page is waiting on, or that none is in flight. */
type Phase = "ready" | "submitting" | "assessing";

/** Which request a recorded failure belongs to. */
type Stage = "submission" | "assessment" | "feedback";

/** Title of the alert each stage's failure shows. */
const ALERT_TITLES: Readonly<Record<Stage, string>> = {
  submission: "Your attempt was not saved",
  assessment: "Your attempt was not judged",
  feedback: "The review list could not be read",
};

/** Sentence this page wrote when the submission itself failed. */
const SUBMISSION_FAILURE =
  "The attempt could not be saved. Your response and assistance choice are still in the form, " +
  "and submitting again presents the same request under the same replay key.";

/** Sentence this page wrote when the attempt was saved but the assessment failed. */
const ASSESSMENT_FAILURE =
  "The attempt is saved, but it could not be judged. The stored attempt stays exactly as it was, " +
  "and retrying the assessment asks again without writing a second attempt.";

/** Sentence this page wrote when the judgement exists but its review list could not be read. */
const FEEDBACK_FAILURE =
  "The judgement was made, but the reviews filed against it could not be read. The judgement " +
  "above is unaffected, and filing a review waits until the list can be read.";

/** Sentence this page wrote when a review filing failed. */
const REVIEW_FAILURE =
  "The review could not be filed. Nothing was written, and your paragraph is still on the form.";

/** One sentence per stage telling the learner what a retry does. */
const RETRY_HINTS: Readonly<Record<Stage, string>> = {
  submission:
    "Trying again sends the same attempt under the same replay key, so a retry can never save a " +
    "second attempt for this request.",
  assessment:
    "Retrying the assessment presents the same replay key for the stored attempt. The attempt " +
    "itself is not submitted again.",
  feedback:
    "Reloading reads the review list again. Nothing is submitted and the judgement stays as it was.",
};

/**
 * The five steps of the assessment handoff in the learner's words, in the order the page presents
 * them. The list names the order only: it promises no pass, states no score and carries no control.
 */
const ASSESSMENT_SEQUENCE: readonly string[] = [
  "Write your answer in your own words.",
  "Read the criteria the answer is judged against.",
  "Submit this attempt.",
  "Read the rubric feedback on the attempt.",
  "Choose whether to retry or to review what was filed.",
];

/**
 * Builds the signature of one submission: everything the request body carries.
 *
 * The page's replay key is bound to this value, so two submissions are the same logical request
 * exactly when this string matches. The key is forgotten once the attempt commits, because a later
 * attempt with identical words is the contract's own "new attempt, new identifier" case.
 * @param draft The frozen material, response and assistance of the submission.
 * @returns A deterministic string identifying that exact request body.
 */
function attemptSignature(draft: AttemptDraft): string {
  return JSON.stringify([
    draft.activityId,
    draft.sessionId,
    draft.lessonVersion,
    draft.rubricId,
    draft.rubricVersion,
    draft.response,
    draft.assistance,
  ]);
}

/**
 * Builds the signature of one filing: the judgement, the stated review and the asserted version.
 *
 * A changed paragraph, materiality claim or review-note version is a different request and gets a
 * fresh key; a retry after a refusal keeps the key because the body is unchanged.
 * @param evaluationId The judgement the review is filed against.
 * @param draft The review the learner stated.
 * @returns A deterministic string identifying that exact request body.
 */
function reviewSignature(evaluationId: string, draft: ReviewDraft): string {
  return JSON.stringify([
    evaluationId,
    draft.kind,
    draft.rationale,
    draft.material,
    draft.expectedVersion,
  ]);
}

/**
 * Replaces or appends one filed review in the published list.
 *
 * A review is keyed by the judgement and its kind, so the second filing of a kind replaces the
 * listed one instead of appearing twice; a filing of the other kind is appended.
 * @param current Every review currently read, or null when the list was never read.
 * @param review The review the filing returned.
 * @returns The list the page renders next.
 */
function mergeReview(
  current: readonly EvaluationReview[] | null,
  review: EvaluationReview,
): readonly EvaluationReview[] {
  if (current === null) {
    return [review];
  }
  const index = current.findIndex((entry) => entry.kind === review.kind);
  if (index === -1) {
    return [...current, review];
  }
  return current.map((entry, position) => (position === index ? review : entry));
}

/**
 * Writes the one sentence the page's live region announces.
 *
 * The sentence follows the page's own state rather than a timer, so it changes exactly when there
 * is something new to know: a request in flight, a refusal, a judgement, or a replayed submission.
 * @param state The phase, the recorded failure, its stage and what is already displayed.
 * @returns The sentence to announce.
 */
function statusSentence(state: {
  readonly phase: Phase;
  readonly failure: FailureInfo | null;
  readonly stage: Stage | null;
  readonly judged: Evaluation | null;
  readonly replayed: boolean;
  readonly stored: boolean;
}): string {
  if (state.phase === "submitting") {
    return "Submitting your attempt to the server. Your response and assistance choice stay in the form.";
  }
  if (state.phase === "assessing") {
    return "The attempt is saved. Judging it against the frozen lesson and rubric now; the form stays as you left it.";
  }
  if (state.failure !== null) {
    if (state.stage === "feedback") {
      return "The judgement is below, but its review list could not be read. Filing a review waits for a reload.";
    }
    return state.stage === "submission"
      ? "Your attempt was refused. Nothing was saved, and your response is unchanged."
      : "The assessment was refused. The attempt is saved and stays readable, and no judgement appeared.";
  }
  if (state.judged !== null && state.replayed) {
    return "This submission replayed an attempt the server already committed under the same key. The judgement below is that attempt's judgement.";
  }
  if (state.judged !== null) {
    return "The judgement of this attempt is below. It is one judged attempt, not a grade, a score or a statement of competency.";
  }
  if (state.stored) {
    return "The attempt is saved but has not been judged, because the stored material and the target this page opened disagree. Nothing further is submitted against the stale target.";
  }
  return "No attempt has been submitted yet. The rubric above is the whole standard this response is judged against.";
}

/**
 * Renders the one stated order of the assessment handoff, above the frozen target.
 *
 * The list is the page's only statement of that order and holds no control, so it cannot be read as
 * an action or as a promise of a pass. Everything below it is the same frozen target, rubric,
 * attempt form and judgement this page already rendered.
 * @returns The labelled "How this works" region.
 */
function AssessmentSequence(): JSX.Element {
  const headingId = useId();

  return (
    <section className={styles.section} aria-labelledby={headingId}>
      <h2 className={styles.sectionTitle} id={headingId}>
        How this works
      </h2>
      <p className={styles.body}>
        One attempt is written, submitted and then judged against the rubric below, in this order:
      </p>
      <ol className={styles.sequence}>
        {ASSESSMENT_SEQUENCE.map((step) => (
          <li key={step}>{step}</li>
        ))}
      </ol>
    </section>
  );
}

/**
 * Renders the assessment page, or the honest state that precedes it.
 *
 * @returns The assessment page: the frozen target, the rubric, the form, the judgement and the
 * review area, or the "open this from the lesson" state when no valid target was passed.
 */
export function AssessmentPage(): JSX.Element {
  const location = useLocation();
  const target = readAssessmentTarget(location.state);
  const { expireSession, session, status } = useSession();
  const csrfToken = session?.csrf_token ?? null;
  const prefix = useId();
  const titleId = `${prefix}-title`;
  const attemptTitleId = `${prefix}-attempt`;
  const alertRef = useRef<HTMLDivElement>(null);
  const keys = useRef(new Map<string, string>());
  const inFlight = useRef(false);
  const feedbackTicket = useRef(0);

  const [response, setResponse] = useState("");
  const [assistance, setAssistance] = useState<AssistanceLevel | "">("");
  const [phase, setPhase] = useState<Phase>("ready");
  const [committed, setCommitted] = useState<AttemptSubmissionResult | null>(null);
  const [pendingAttempt, setPendingAttempt] = useState<AttemptSubmissionResult | null>(null);
  const [judged, setJudged] = useState<Evaluation | null>(null);
  const [superseding, setSuperseding] = useState<Evaluation | null>(null);
  const [feedback, setFeedback] = useState<AttemptFeedback | null>(null);
  const [reviews, setReviews] = useState<readonly EvaluationReview[] | null>(null);
  const [reviewsFailure, setReviewsFailure] = useState<FailureInfo | null>(null);
  const [reviewsBusy, setReviewsBusy] = useState(false);
  const [failure, setFailure] = useState<FailureInfo | null>(null);
  const [stage, setStage] = useState<Stage | null>(null);
  const [notice, setNotice] = useState<ReviewNotice>({ kind: "idle" });

  // A new failure moves focus to the alert, so a keyboard user hears the reason before returning
  // to the form. The object identity changes only when a failure is recorded.
  useEffect(() => {
    if (failure !== null) {
      alertRef.current?.focus();
    }
  }, [failure]);

  /**
   * Returns the replay key one logical request owns, minting it on first use.
   * @param signature The request body's stable identity.
   * @returns The `Idempotency-Key` this request presents.
   */
  const keyFor = (signature: string): string => {
    const remembered = keys.current.get(signature);
    if (remembered !== undefined) {
      return remembered;
    }
    const minted = crypto.randomUUID();
    keys.current.set(signature, minted);
    return minted;
  };

  /**
   * Forgets one request's replay key once its commit succeeded.
   *
   * A later attempt or filing is then a new logical request and mints a fresh key; a failed request
   * keeps its key so a retry replays instead of writing a second record.
   * @param signature The request body's stable identity.
   */
  const forgetKey = (signature: string): void => {
    keys.current.delete(signature);
  };

  /**
   * Records one failed request and leaves the page usable.
   *
   * A 401 ends the in-memory session instead, because a refused session is not a page-level
   * failure the learner can retry from here.
   * @param error Value caught from a request, still unknown until narrowed.
   * @param fallback Sentence this page wrote for the request.
   * @param failedStage The request the failure belongs to.
   */
  const recordFailure = (error: unknown, fallback: string, failedStage: Stage): void => {
    setPhase("ready");
    if (error instanceof ApiError && error.status === 401) {
      expireSession();
      return;
    }
    setFailure(failureInfo(error, fallback));
    setStage(failedStage);
  };

  /**
   * Reads the feedback of one judged attempt, which is what the review area is built from.
   *
   * The read supplies the stored attempt, its method and classification, the reviews already filed
   * and the judgement that currently stands. A judgement the page did not display — a superseding
   * one a correction produced — is shown beside the review area rather than replacing the original.
   * @param attemptId The attempt the judgement was made against.
   * @param judgedId The judgement the page is displaying.
   * @returns Nothing; the read result is rendered on the next pass.
   */
  const loadFeedback = async (attemptId: string, judgedId: string): Promise<void> => {
    if (target === null) {
      return;
    }
    // A read that a newer judgement or a newer reload superseded must never overwrite the state
    // that belongs to the record on screen, so each read owns a ticket and only the latest applies.
    feedbackTicket.current += 1;
    const ticket = feedbackTicket.current;
    setReviewsBusy(true);
    try {
      const read = await readAttemptFeedback({ journeyId: target.journeyId, attemptId });
      if (ticket !== feedbackTicket.current) {
        return;
      }
      // The read is authoritative for the attempt facts, the reviews already filed and the
      // judgement that currently stands.
      setFeedback(read);
      setReviews(read.reviews);
      setReviewsFailure(null);
      // A judgement the page did not display is a superseding one a correction produced; it is
      // shown beside the review area rather than replacing the original judgement.
      if (read.evaluation != null && read.evaluation.id !== judgedId) {
        setSuperseding(read.evaluation);
      }
    } catch (error: unknown) {
      if (ticket !== feedbackTicket.current) {
        return;
      }
      if (error instanceof ApiError && error.status === 401) {
        expireSession();
        return;
      }
      // The judgement is already rendered; only the review list is unknown, so filing waits.
      const failureInfoValue = failureInfo(error, FEEDBACK_FAILURE);
      setReviewsFailure(failureInfoValue);
      setFailure(failureInfoValue);
      setStage("feedback");
    } finally {
      // Busy belongs to the newest read; a superseded read must not clear it.
      if (ticket === feedbackTicket.current) {
        setReviewsBusy(false);
      }
    }
  };

  /**
   * Sends one attempt and asks the server to judge exactly that attempt.
   *
   * The judgement is only replaced when the assessment response arrives; before that the previous
   * judgement, if any, stays on the screen. A stored attempt that names different frozen material
   * stops the flow before a judgement is requested, because judging it would present a judgement of
   * other material as this lesson's.
   * @param attemptId The attempt the submission committed.
   * @returns Nothing; the judgement is rendered on the next pass.
   */
  const judge = async (attemptId: string): Promise<void> => {
    if (target === null || csrfToken === null || inFlight.current) {
      return;
    }
    inFlight.current = true;
    const signature = `assessment:${attemptId}`;
    setPhase("assessing");
    setFailure(null);
    setStage(null);
    let judgedId: string | null = null;
    try {
      const result = await assessAttempt({
        journeyId: target.journeyId,
        attemptId,
        csrfToken,
        idempotencyKey: keyFor(signature),
      });
      forgetKey(signature);
      setJudged(result.evaluation);
      setPendingAttempt(null);
      // A new judgement has its own material and its own reviews. Dropping the previous attempt's
      // read keeps a failed feedback read from pairing the new judgement with an older review list.
      setFeedback(null);
      setReviews(null);
      setReviewsFailure(null);
      setSuperseding(null);
      setNotice({ kind: "idle" });
      setPhase("ready");
      judgedId = result.evaluation.id;
    } catch (error: unknown) {
      recordFailure(error, ASSESSMENT_FAILURE, "assessment");
    }
    inFlight.current = false;
    if (judgedId !== null) {
      await loadFeedback(attemptId, judgedId);
    }
  };

  /**
   * Sends the response the learner wrote as one immutable attempt.
   * @returns Nothing; the successive states are rendered on the next passes.
   */
  const submit = async (): Promise<void> => {
    if (target === null || csrfToken === null || inFlight.current) {
      return;
    }
    // The form proves the assistance choice before it calls this handler; this guard keeps an
    // absent value out of the request body without a cast.
    if (assistance === "") {
      return;
    }
    const draft: AttemptDraft = {
      activityId: target.activityId,
      sessionId: target.sessionId,
      lessonVersion: target.lessonVersion,
      rubricId: target.rubric.id,
      rubricVersion: target.rubric.version,
      response,
      assistance,
    };
    const signature = attemptSignature(draft);
    inFlight.current = true;
    setPhase("submitting");
    setFailure(null);
    setStage(null);
    let nextAttemptId: string | null = null;
    try {
      // The frozen material comes from the target member by member; no form field can widen it.
      const result = await submitAttempt({
        journeyId: target.journeyId,
        csrfToken,
        idempotencyKey: keyFor(signature),
        draft,
      });
      forgetKey(signature);
      setCommitted(result);
      setPendingAttempt(result);
      const storedMismatches = mismatchesWithMaterial(target, {
        activityId: result.attempt.activity_id,
        lessonVersion: result.attempt.lesson_version,
        rubricId: result.attempt.rubric_id,
        rubricVersion: result.attempt.rubric_version,
      });
      // A stored attempt that names other material is shown, not judged: assessing it would
      // present a judgement of a lesson or rubric the learner was not looking at.
      if (storedMismatches.length === 0) {
        nextAttemptId = result.attempt.id;
      }
    } catch (error: unknown) {
      recordFailure(error, SUBMISSION_FAILURE, "submission");
    }
    if (nextAttemptId === null) {
      // The attempt is stored but must not be judged against material the target did not name,
      // so the page returns to a ready state with the disagreement shown instead of staying busy.
      setPhase("ready");
    }
    inFlight.current = false;
    if (nextAttemptId !== null) {
      await judge(nextAttemptId);
    }
  };

  /**
   * Asks the server to judge the stored attempt an assessment failure left unjudged.
   * @returns Nothing; the replayed assessment key is the one the failed request already holds.
   */
  const retryAssessment = async (): Promise<void> => {
    if (pendingAttempt === null) {
      return;
    }
    await judge(pendingAttempt.attempt.id);
  };

  /**
   * Re-reads the review list on explicit request, which is what a stale filing offers.
   * @returns Nothing; the refreshed list is rendered on the next pass.
   */
  const reloadReviews = async (): Promise<void> => {
    if (judged === null) {
      return;
    }
    setFailure(null);
    setStage(null);
    await loadFeedback(judged.attempt_id, judged.id);
  };

  /**
   * Files one review beside the displayed judgement.
   *
   * The filing is a second record: the judgement is never replaced by it. A committed review is
   * merged into the list the page renders, and a superseding judgement the filing returned is shown
   * beside the review that produced it.
   * @param draft The review the learner stated and the version it asserts.
   * @returns Nothing; the filing result is rendered on the next pass.
   */
  const fileReview = async (draft: ReviewDraft): Promise<void> => {
    if (target === null || csrfToken === null || judged === null) {
      return;
    }
    const signature = reviewSignature(judged.id, draft);
    setNotice({ kind: "sending" });
    try {
      // The outcome discriminates the committed filing from the two documented conflicts.
      const outcome = await fileEvaluationReview({
        journeyId: target.journeyId,
        evaluationId: judged.id,
        csrfToken,
        idempotencyKey: keyFor(`review:${signature}`),
        draft,
      });
      switch (outcome.kind) {
        case "filed":
          // A commit is a new record beside the judgement; the attempt and judgement stay as they
          // were, and the filing's own superseding judgement is shown with the review.
          forgetKey(`review:${signature}`);
          setReviews((current) => mergeReview(current, outcome.filing.review));
          setSuperseding(outcome.filing.superseding_evaluation ?? null);
          setNotice({ kind: "filed", filing: outcome.filing });
          return;
        case "stale":
          // Nothing was written and the paragraph stays; the page shows both versions and offers
          // one explicit reload that re-reads the list.
          setNotice({
            kind: "stale",
            expectedVersion: outcome.expectedVersion,
            actualVersion: outcome.actualVersion,
            message: outcome.message,
          });
          return;
        case "idempotency_conflict":
          setNotice({ kind: "idempotency_conflict", message: outcome.message });
          return;
      }
    } catch (error: unknown) {
      if (error instanceof ApiError && error.status === 401) {
        setNotice({ kind: "idle" });
        expireSession();
        return;
      }
      setNotice({ kind: "failed", failure: failureInfo(error, REVIEW_FAILURE) });
    }
  };

  // The record the displayed judgement belongs to, so the frozen facts never mix two attempts:
  // the committed attempt is preferred exactly when it is the one the judgement names.
  const judgedRecord: AttemptSubmissionResult | null =
    judged !== null && committed !== null && committed.attempt.id === judged.attempt_id
      ? committed
      : null;
  const displayedAttempt: Attempt | null =
    judgedRecord?.attempt ?? feedback?.attempt ?? committed?.attempt ?? null;
  const displayedMethod: EvidenceMethod | null =
    judgedRecord?.method ?? feedback?.method ?? committed?.method ?? null;
  const displayedAssistance: AssistanceClassification | null =
    judgedRecord?.assistance ?? feedback?.assistance ?? committed?.assistance ?? null;
  const replayed: boolean =
    displayedAttempt !== null && committed !== null && committed.attempt.id === displayedAttempt.id
      ? committed.replayed
      : false;
  // Facts are rendered only when the attempt and both derived values are known; a partial record
  // is shown as absent rather than filled with a guessed method or classification.
  const material: FrozenMaterialView | null =
    displayedAttempt !== null &&
    displayedMethod !== null &&
    displayedAssistance !== null
      ? {
          attemptNumber: displayedAttempt.attempt_number,
          lessonVersion: displayedAttempt.lesson_version,
          rubricId: displayedAttempt.rubric_id,
          rubricVersion: displayedAttempt.rubric_version,
          method: displayedMethod,
          assistance: displayedAssistance,
          replayed,
        }
      : null;
  // The comparison runs against the stored attempt, which is what the server actually holds.
  const mismatches =
    target !== null && displayedAttempt !== null
      ? mismatchesWithMaterial(target, {
          activityId: displayedAttempt.activity_id,
          lessonVersion: displayedAttempt.lesson_version,
          rubricId: displayedAttempt.rubric_id,
          rubricVersion: displayedAttempt.rubric_version,
        })
      : [];
  const blockedReason =
    mismatches.length === 0
      ? null
      : "The stored record names different frozen material than the target this page opened. This " +
        "page will not submit against the stale target; open the assessment again from the lesson.";
  const sentence = statusSentence({
    phase,
    failure,
    stage,
    judged,
    replayed,
    stored: committed !== null,
  });
  const knownReviews = reviews ?? [];
  const reviewsKnown = reviews !== null;
  const reviewBusy = reviewsBusy || notice.kind === "sending";

  return (
    <section className={styles.page} aria-labelledby={titleId}>
      <h1 className={styles.title} id={titleId}>
        Assess your work
      </h1>
      <p className={styles.lede}>
        One attempt is judged against the rubric, lesson and source pack the lesson opened with. The
        page shows what the server judged and why; it never judges a criterion itself, never turns
        the aggregate into a grade and never states that you are competent.
      </p>
      {target === null ? (
        // A direct visit carries no target, so the page states how to open it and invents nothing.
        <EmptyState title="Open this assessment from the lesson">
          <p>
            This page judges one attempt against the exact lesson version, source pack and rubric
            that the lesson opened with. Those versions arrive with the assessment step, and none of
            them can be supplied by an address, guessed or defaulted.
          </p>
          <p>
            Nothing is shown here because no valid target was passed: no rubric, no lesson version
            and no activity. Opening the assessment from your lesson supplies all three.
          </p>
          <p>
            <Link className={styles.link} to="/app/journey">
              Back to your journey
            </Link>
          </p>
        </EmptyState>
      ) : (
        <>
          <AssessmentSequence />
          <TargetSummary target={target} />
          <RubricPanel rubric={target.rubric} />
          {/* The rubric renders without a session, but a request needs the in-memory CSRF token. */}
          {status === "loading" ? (
            <LoadingState label="Checking your session" />
          ) : csrfToken === null ? (
            <EmptyState title="A signed-in session is needed">
              <p>
                The rubric above is readable without a session, but an attempt cannot be submitted
                or judged without one. Signing in restores the session this page sends with each
                request.
              </p>
              <p>
                <Link className={styles.link} to="/signin">
                  Sign in
                </Link>
              </p>
            </EmptyState>
          ) : (
            <>
              {/* The attempt region is labelled in the sequence's words, and the form inside it
                  keeps its own heading, fields, assistance choice and submit name unchanged. */}
              <section className={styles.section} aria-labelledby={attemptTitleId}>
                <h2 className={styles.sectionTitle} id={attemptTitleId}>
                  Your attempt
                </h2>
                <AttemptForm
                  assistance={assistance}
                  attemptNumber={displayedAttempt?.attempt_number ?? 1}
                  blockedReason={blockedReason}
                  busy={phase !== "ready"}
                  onAssistanceChange={setAssistance}
                  onResponseChange={setResponse}
                  onSubmit={() => void submit()}
                  response={response}
                  newAttempt={displayedAttempt !== null}
                  judgedAttempt={
                    judged !== null &&
                    displayedAttempt !== null &&
                    judged.attempt_id === displayedAttempt.id
                  }
                />
              </section>
              <p aria-live="polite" className={styles.status} role="status">
                {sentence}
              </p>
              {/* A refusal is an alert that takes focus; a retry is offered only where the page
                  knows which stored record to retry. */}
              {failure === null ? null : (
                <div className={styles.alert} ref={alertRef} role="alert" tabIndex={-1}>
                  <p className={styles.alertTitle}>
                    {ALERT_TITLES[stage ?? "submission"]}
                  </p>
                  <p>{failure.message}</p>
                  {failure.code === null ? null : (
                    <p>
                      Reported error code: <code className={styles.code}>{failure.code}</code>
                    </p>
                  )}
                  <p>{RETRY_HINTS[stage ?? "submission"]}</p>
                  {stage === "assessment" && pendingAttempt !== null ? (
                    <p>
                      <button
                        className={styles.secondaryButton}
                        onClick={() => void retryAssessment()}
                        type="button"
                      >
                        Retry the assessment
                      </button>
                    </p>
                  ) : null}
                </div>
              )}
              {/* The material is printed before the judgement so the judgement is read against it. */}
              {material === null ? null : (
                <FrozenMaterialFacts material={material} mismatches={mismatches} />
              )}
              {/* Reviews and filing exist only for a committed judgement, never for a bare attempt. */}
              {judged === null ? null : (
                <>
                  <JudgementPanel evaluation={judged} rubric={target.rubric} />
                  <FiledReviews
                    busy={reviewBusy}
                    onReload={() => void reloadReviews()}
                    readFailure={reviewsFailure}
                    reviews={knownReviews}
                    reviewsKnown={reviewsKnown}
                    rubric={target.rubric}
                    superseding={superseding}
                  />
                  <ReviewForm
                    busy={reviewBusy}
                    notice={notice}
                    onFile={(draft) => void fileReview(draft)}
                    onReload={() => void reloadReviews()}
                    reviews={knownReviews}
                    reviewsKnown={reviewsKnown}
                  />
                </>
              )}
            </>
          )}
        </>
      )}
    </section>
  );
}
