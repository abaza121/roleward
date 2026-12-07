/**
 * The one action that turns a saved journey into an active plan: `Start learning`.
 *
 * **The click is the approval.** A learner who has just created a journey — or who already saved
 * one — holds a journey, a goal and a derived path but no plan. This card states one action, and
 * that action sends two writes: it generates a starter plan version from the journey version the
 * page read, then approves the draft version the generation receipt named with
 * `acknowledge_uncovered: false`. Both writes carry a freshly minted replay key, because the action
 * is never retried: a refusal leaves the two pages below to the learner.
 *
 * **Nothing is acknowledged on the learner's behalf.** `acknowledge_uncovered` is sent as `false`,
 * so a plan whose uncovered objectives need the learner's explicit acceptance is refused by the
 * server as `POLICY_REJECTED`. That refusal — and every other refusal this card can receive — sends
 * the learner to the plan page, which holds the draft, the objectives the plan does not cover, the
 * acknowledgement control and the approval decision. This card writes nothing after a refusal, and
 * it never shows a success it did not receive.
 *
 * **Generation is synchronous.** The generate route answers with its receipt; there is no
 * operation to poll and this module holds no timer. The one effect it has is the navigation that
 * follows a committed approval or a refusal, so the polite status it just announced is in the
 * document before the address changes.
 *
 * **The enablement rule is the goal kind, and it is stated, not hidden.** The starter planner
 * produces a plan for a role goal only (L5.06 is parked: no starter asset can plan a project,
 * new-stack or gameplay goal yet), so the action is enabled for a role goal and disabled with the
 * reason spelled out for every other answer — a project or new-stack goal, a goal the reviewed
 * catalogue cannot cover, a journey with no goal yet (with a link to the page that states one), a
 * failed goal read, or a session that is not available. No plan is created in any of those states.
 *
 * **The goal read is this card's only read.** It is journey-scoped and answers the same `NOT_FOUND`
 * for "this journey has no goal" and "this journey is not visible", so the absence is its own state
 * rather than an error, exactly as the goal page documents it. The journey itself is passed in: the
 * journey page already read it, and this card does not read a second copy of it.
 */
import { useCallback, useEffect, useId, useRef, useState } from "react";
import type { JSX } from "react";
import { Link, useNavigate } from "react-router";
import { isNotFoundError } from "../../api/client";
import type { JourneyDetail } from "../../api/client";
import { getGoal } from "../../api/goal";
import type { Goal } from "../../api/goal";
import { approveJourneyPlan, generateJourneyPlan } from "../../api/plans";
import { failureInfo } from "../plan/planFailure";
import type { FailureInfo } from "../plan/planFailure";
import styles from "./JourneyPage.module.css";

/** Address of the plan page, where a refusal is decided. */
const PLAN_PATH = "/app/journey/plan";

/** Address of the notebook, which opens the recommended or first assessable activity itself. */
const NOTEBOOK_PATH = "/app/journey/notebook";

/** Address of the goal page, which states the goal this action needs. */
const GOAL_PATH = "/app/journey/goal";

/** Accessible name of the one action, which later browser specs depend on. */
const START_LABEL = "Start learning";

/** The sentence beside the action that says what the click means. */
const APPROVAL_STATEMENT =
  "This click is the approval: it generates a starter plan from your saved journey and approves " +
  "that draft as the version your notebook works through.";

/** Sentence shown when the generation request did not reach the server. */
const GENERATION_FAILURE = "The starter plan was not generated: the request did not reach the server.";

/** Sentence shown when the approval request did not reach the server. */
const APPROVAL_FAILURE = "The plan was not approved: the request did not reach the server.";

/** Sentence shown when the goal read did not reach the server. */
const GOAL_FAILURE = "Your goal could not be read: the request did not reach the server.";

/** Sentence shown when the session carries no request token. */
const NO_SESSION = "The session is not available, so nothing can be started from this page.";

/**
 * How long a terminal answer stays in the document before the address changes, in milliseconds.
 *
 * The card's status is the only thing that says what the click did, and it is removed from the
 * document by the navigation that follows. A polite live region whose content is inserted and taken
 * away in the same frame is usually never spoken, so the address changes only after the sentence
 * has been in the document long enough to be announced; this is not a retry, a poll or a delay of
 * anything the server answers.
 */
const ANNOUNCEMENT_PAUSE_MS = 1200;

/**
 * What the journey's goal read settled on.
 *
 * `absent` is the documented `NOT_FOUND` — this journey states no goal yet — rather than a failure,
 * and `not_covered` is the catalogue's own answer, so neither is rendered as an error.
 */
type GoalStatus =
  | { readonly kind: "reading" }
  | { readonly kind: "stated"; readonly goal: Goal }
  | { readonly kind: "not_covered"; readonly reason: string | null }
  | { readonly kind: "absent" }
  | { readonly kind: "failed"; readonly failure: FailureInfo };

/**
 * What the action is doing, or the answer the last click received.
 *
 * `starting` names the step so the one disabled control can say which write is open; `active` and
 * `refused` are the two terminal answers, each of which the effect below navigates from.
 */
type StartPhase =
  | { readonly kind: "idle" }
  | {
      /** One of the two writes is in flight; nothing else is sent. */
      readonly kind: "starting";
      /** Which write is open, so the status names it. */
      readonly step: "generating" | "approving";
    }
  | {
      /** The approval committed, so the journey has an active plan version. */
      readonly kind: "active";
      /** Version that is now active, as the receipt reported it. */
      readonly planVersion: number;
    }
  | {
      /** The action stopped and the learner decides on the plan page; nothing more is written. */
      readonly kind: "refused";
      /** The sentence the card announces and the reason the plan page is opened. */
      readonly message: string;
    };

/** One disabled state and the sentence that states why. */
type DisabledReason = {
  /** Reason shown beside the control and referenced by its `aria-describedby`. */
  readonly reason: string;
  /** Whether the reason's recovery is the goal page, which is rendered as its own link. */
  readonly goalLink: boolean;
  /** Whether the reason's recovery is reading the goal again. */
  readonly retry: boolean;
};

/** Props of the one-click start card. */
export type StartLearningProps = {
  /** The journey the page already read; this card reads no second copy of it. */
  readonly journey: JourneyDetail;
  /** The session's CSRF token, or null while no session is held; both writes require it. */
  readonly csrfToken: string | null;
};

/**
 * Reads the journey's goal once, and again only when the learner asks for it.
 *
 * The answer is remembered with the read it belongs to, so a retry renders the previous answer only
 * until its own request settles and a journey change never inherits another journey's goal. The
 * read is cancelled on unmount and when the journey changes. A `NOT_FOUND` is the documented absence
 * of a goal, not a failure.
 * @param journeyId Journey whose goal decides whether a starter plan can be planned.
 * @returns The settled state and the action that reads it again.
 */
function useJourneyGoal(journeyId: string): {
  readonly status: GoalStatus;
  readonly retry: () => void;
} {
  const [attempt, setAttempt] = useState(0);
  const [settled, setSettled] = useState<{ key: string; status: GoalStatus } | null>(null);
  const key = JSON.stringify([journeyId, attempt]);
  // The answer is derived from the key rather than assigned in the effect, so a retry renders
  // `reading` without a synchronous state update and never shows another journey's goal.
  const status: GoalStatus = settled?.key === key ? settled.status : { kind: "reading" };

  useEffect(() => {
    const controller = new AbortController();
    let cancelled = false;

    void getGoal(journeyId, { signal: controller.signal })
      .then((read) => {
        if (cancelled) {
          return;
        }
        setSettled({
          key,
          status:
            read.kind === "goal"
              ? { kind: "stated", goal: read.goal }
              : { kind: "not_covered", reason: read.reason },
        });
      })
      .catch((error: unknown) => {
        if (cancelled) {
          return;
        }
        // A journey with no goal answers the same `NOT_FOUND` as a journey this session cannot see,
        // so the absence is rendered as its own state and never as an error.
        setSettled({
          key,
          status: isNotFoundError(error)
            ? { kind: "absent" }
            : { kind: "failed", failure: failureInfo(error, GOAL_FAILURE) },
        });
      });

    return () => {
      cancelled = true;
      controller.abort();
    };
  }, [journeyId, key]);

  const retry = useCallback((): void => {
    setAttempt((previous) => previous + 1);
  }, []);

  return { status, retry };
}

/**
 * States the reason a goal kind does not enable the action, or null when it does.
 *
 * The rule is the shipped planner's own scope: a starter plan exists for a role goal only, so every
 * other goal kind is refused with the limit named rather than a button that would fail later.
 * @param goal The goal this journey stated.
 * @returns The stated reason, or null when the goal kind is a role.
 */
function goalKindRefusal(goal: Goal): DisabledReason | null {
  switch (goal.type) {
    case "role":
      return null;
    case "project":
      return {
        reason:
          "A starter plan cannot be planned from a project goal yet: no reviewed starter asset can " +
          "plan one, so this action stays disabled rather than starting a plan the planner cannot " +
          "build.",
        goalLink: true,
        retry: false,
      };
    case "new_stack":
      return {
        reason:
          "A starter plan cannot be planned from a new-stack goal yet: no reviewed starter asset " +
          "can plan one, so this action stays disabled rather than starting a plan the planner " +
          "cannot build.",
        goalLink: true,
        retry: false,
      };
  }
}

/**
 * Decides whether the action is enabled, and states why when it is not.
 * @param status What the goal read settled on.
 * @param csrfToken The session's request token, or null while no session is held.
 * @returns Null when the action may be pressed, or the reason it may not.
 */
function disabledReason(status: GoalStatus, csrfToken: string | null): DisabledReason | null {
  if (csrfToken === null) {
    return { reason: NO_SESSION, goalLink: false, retry: false };
  }
  switch (status.kind) {
    case "reading":
      return {
        reason: "Reading the goal this journey states, which decides whether a starter plan can be planned.",
        goalLink: false,
        retry: false,
      };
    case "absent":
      return {
        reason:
          "This journey states no goal yet, so there is nothing a starter plan could be planned " +
          "from. State your goal first, then start learning here.",
        goalLink: true,
        retry: false,
      };
    case "not_covered":
      return {
        reason:
          "The reviewed catalogue cannot cover this goal, so no starter plan can be planned from " +
          "it. Review the goal and its targets first." +
          (status.reason === null ? "" : ` The server's own explanation: ${status.reason}`),
        goalLink: true,
        retry: false,
      };
    case "failed":
      return {
        reason:
          status.failure.code === null
            ? status.failure.message
            : `${status.failure.message} (reported error code: ${status.failure.code})`,
        goalLink: false,
        retry: true,
      };
    case "stated":
      return goalKindRefusal(status.goal);
  }
}

/**
 * Writes the sentence the card announces for a refused outcome.
 *
 * The server's own safe message is used when it published one, and the code is named when the
 * refusal carried one, so the learner is told what stopped the action rather than a bare "failed".
 * @param message The safe sentence the refusal reported.
 * @param code The closed code the refusal carried, or null when the request never reached the server.
 * @returns The announcement, which names the plan page as where the decision is made.
 */
function refusalSentence(message: string, code: string | null): string {
  const reported = code === null ? "" : ` (reported error code: ${code})`;
  return (
    `The plan is not active. ${message}${reported} Nothing was approved, and nothing else was sent. ` +
    "The plan page opens so you can decide there."
  );
}

/**
 * Writes the code a typed conflict outcome is reported with.
 *
 * `generateJourneyPlan` and `approveJourneyPlan` return the two conflicts the routes document as
 * values rather than exceptions, so this module names them with the codes the same refusal would
 * have carried as a failure envelope.
 * @param kind The conflict the outcome reported.
 * @returns The closed code that conflict is documented under.
 */
function conflictCode(kind: "stale" | "idempotency_conflict"): string {
  return kind === "stale" ? "STALE_VERSION" : "IDEMPOTENCY_CONFLICT";
}

/**
 * Renders the one action a saved journey offers, its states and its two writes.
 *
 * The generate call is made with the journey version this component was handed, and the approve call
 * with the draft version the receipt named, so neither write can state a version this page did not
 * receive. Each carries its own freshly minted replay key; nothing is retried, because a second
 * attempt from here would be a decision the learner did not make.
 * @param props The journey the page read and the session's request token.
 * @returns The start card with its one control and its announced outcomes.
 */
export function StartLearning({ journey, csrfToken }: StartLearningProps): JSX.Element {
  const navigate = useNavigate();
  const prefix = useId();
  const titleId = `${prefix}-title`;
  const approvalId = `${prefix}-approval`;
  const reasonId = `${prefix}-reason`;
  const [phase, setPhase] = useState<StartPhase>({ kind: "idle" });
  const goal = useJourneyGoal(journey.journey_id);
  // Two clicks in the same tick can both reach the handler before the state updates, so the guard
  // that makes the double submission impossible is a ref rather than the rendered state.
  const pending = useRef(false);

  const refusal = disabledReason(goal.status, csrfToken);
  const busy = phase.kind === "starting";
  const enabled = refusal === null && !busy;

  /**
   * Generates one starter draft from the journey version this page read, then approves it.
   *
   * The approval states `acknowledge_uncovered: false`, which is the learner's own decision to make
   * on the plan page rather than one this card makes for them. A refusal of either write ends the
   * sequence: no second attempt is sent and no further request is made from here.
   *
   * Three facts decide the shape below. The two writes are sequential because the approval needs the
   * draft version only the generation receipt names. Each carries its own fresh replay key, because
   * the two requests are different requests and neither is a retry. And every branch that is not a
   * commit ends at `refused`, which the effect navigates from, so no branch can drift into a second
   * attempt or a claimed success.
   */
  const start = useCallback((): void => {
    if (pending.current || csrfToken === null) {
      // The control is disabled in both states; these guards keep a programmatic call honest.
      return;
    }
    pending.current = true;
    setPhase({ kind: "starting", step: "generating" });
    // Which write is open, so a caught failure is reported with the right request's sentence.
    let step: "generating" | "approving" = "generating";
    void (async (): Promise<void> => {
      try {
        const generated = await generateJourneyPlan({
          journeyId: journey.journey_id,
          expectedJourneyVersion: journey.version,
          csrfToken,
          idempotencyKey: crypto.randomUUID(),
        });
        // A stale or conflicting start wrote nothing, so there is no draft to approve.
        if (generated.kind !== "committed") {
          setPhase({
            kind: "refused",
            message: refusalSentence(generated.message, conflictCode(generated.kind)),
          });
          return;
        }
        step = "approving";
        setPhase({ kind: "starting", step });
        // The version is the receipt's own: this card never approves a version it did not receive.
        const approved = await approveJourneyPlan({
          journeyId: journey.journey_id,
          planVersion: generated.receipt.plan_version,
          acknowledgeUncovered: false,
          csrfToken,
          idempotencyKey: crypto.randomUUID(),
        });
        // A refused approval leaves the draft on the plan page for the learner to decide there.
        if (approved.kind !== "committed") {
          setPhase({
            kind: "refused",
            message: refusalSentence(approved.message, conflictCode(approved.kind)),
          });
          return;
        }
        setPhase({ kind: "active", planVersion: approved.receipt.plan_version });
      } catch (error: unknown) {
        const failure = failureInfo(
          error,
          step === "generating" ? GENERATION_FAILURE : APPROVAL_FAILURE,
        );
        setPhase({ kind: "refused", message: refusalSentence(failure.message, failure.code) });
      } finally {
        pending.current = false;
      }
    })();
  }, [csrfToken, journey.journey_id, journey.version]);

  // The status is committed to the live region by the render that sets `active` or `refused`, and
  // this effect then changes the address once that sentence has been in the document long enough to
  // be announced. Nothing is requested in between: the two writes are already settled.
  const destination =
    phase.kind === "active" ? NOTEBOOK_PATH : phase.kind === "refused" ? PLAN_PATH : null;
  useEffect(() => {
    if (destination === null) {
      return;
    }
    const timer = window.setTimeout(() => {
      navigate(destination);
    }, ANNOUNCEMENT_PAUSE_MS);
    return () => {
      window.clearTimeout(timer);
    };
  }, [destination, navigate]);

  const announcement = ((): string | null => {
    switch (phase.kind) {
      case "idle":
        return null;
      case "starting":
        return phase.step === "generating"
          ? `Generating a starter plan from journey version ${String(journey.version)}. This one control stays disabled until the server answers.`
          : "The draft is generated. Approving it is the same click, and nothing else is sent until the server answers.";
      case "active":
        return `Plan version ${String(phase.planVersion)} is active. Opening the notebook, which opens the recommended or first assessable activity itself.`;
      case "refused":
        return phase.message;
    }
  })();

  const describedBy = refusal === null ? approvalId : `${approvalId} ${reasonId}`;

  return (
    <section className={styles.start} aria-labelledby={titleId}>
      <h2 className={styles.startTitle} id={titleId}>
        {START_LABEL}
      </h2>
      <p className={styles.startNote} id={approvalId}>
        {APPROVAL_STATEMENT}
      </p>
      {refusal === null ? null : (
        <p className={styles.startReason} id={reasonId}>
          {refusal.reason}
        </p>
      )}
      <div className={styles.actions}>
        <button
          aria-describedby={describedBy}
          className={styles.button}
          disabled={!enabled}
          onClick={start}
          type="button"
        >
          {START_LABEL}
        </button>
        {refusal?.goalLink === true ? (
          <Link className={styles.startLink} to={GOAL_PATH}>
            Review your goal and its targets
          </Link>
        ) : null}
        {refusal?.retry === true ? (
          <button className={styles.button} onClick={goal.retry} type="button">
            Read your goal again
          </button>
        ) : null}
      </div>
      {/* One polite region states what the click is doing and what the server answered. */}
      {announcement === null ? null : (
        <p aria-live="polite" className={styles.startStatus} role="status">
          {announcement}
        </p>
      )}
    </section>
  );
}
