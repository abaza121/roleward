import { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import type { JSX } from "react";
import { ApiError, createJourney } from "../../api/client";
import type { JourneyDetail } from "../../api/client";
import { listSkills } from "../../api/skillProfile";
import type { SkillCatalogEntry } from "../../api/skillProfile";
import { useMediaQuery } from "../../components/useMediaQuery";
import { useSession } from "../auth/sessionContext";
import { AccountStep } from "./AccountStep";
import { AvailabilityStep } from "./AvailabilityStep";
import { GoalStep } from "./GoalStep";
import { ReviewStep } from "./ReviewStep";
import { SkillsStep } from "./SkillsStep";
import {
  clearOnboardingDraft,
  emptyDraft,
  readOnboardingDraft,
  writeOnboardingDraft,
} from "./onboardingDraft";
import type { DraftAvailability, DraftGoal, DraftSkill, OnboardingDraft } from "./onboardingDraft";
import {
  createPayloadOf,
  describeCreateFailure,
  isCommittedJourney,
  payloadSignature,
  reviewStageOf,
} from "./onboardingJourney";
import { ONBOARDING_STEPS, stepHeadingIds, stepIndexOf, stepLabelOf } from "./onboardingSteps";
import type { ReviewStage } from "./onboardingJourney";
import type { OnboardingStepId } from "./onboardingTypes";
import { validateAvailabilityStep, validateGoalStep } from "./onboardingValidation";
import styles from "./OnboardingRail.module.css";

/**
 * The viewport query the rail treats as narrow.
 *
 * It restates the stylesheet's `min-width: 48rem` row rule from the other side, so the viewport that
 * renders the one-column layout is the one that gets the compact rail. Only the shape of the
 * navigation changes; the steps, the draft and the step panel do not depend on it.
 */
const NARROW_RAIL_QUERY = "(max-width: 47.99rem)";

/** Props of the onboarding rail. */
export type OnboardingRailProps = {
  /**
   * Receives the journey the server committed, once.
   *
   * The rail navigates nowhere, shows no toast and mounts no route: the route that hosts it decides
   * what a created journey means for the address, which is W5.09b's job.
   */
  onComplete(journey: JourneyDetail): void;
};

/** One pending create attempt: the payload it sends and the replay key it presents. */
type PendingCreate = {
  /** Signature of the answers the attempt sends. */
  readonly signature: string;
  /** Replay key that attempt presents; the same answers retried present the same key. */
  readonly key: string;
};

/**
 * Reads the one sentence the rail announces when a step becomes current.
 *
 * It names the position and the step, so a screen-reader user hears where the rail moved to. The
 * sentence is computed once per move and held in state, which is what keeps a re-render of the same
 * step from announcing it a second time.
 * @param step Step that has just become current.
 * @returns The announcement sentence.
 */
function describeStep(step: OnboardingStepId): string {
  return (
    `Step ${String(stepIndexOf(step) + 1)} of ${String(ONBOARDING_STEPS.length)}: ` +
    `${stepLabelOf(step)}.`
  );
}

/**
 * The five-step onboarding rail (ADR-015; PRD US-25).
 *
 * **Steps, not a form.** One `h1`, an ordered step list where the current step carries
 * `aria-current="step"` and every current and completed step is also marked in words, and only Back
 * and Continue. There is no Save control anywhere: the durable parts are the skill profile committed
 * when the skills step is left, and the journey created by one action on the review step.
 *
 * **One landmark, two shapes.** Above 48rem the list sits beside the panel, unchanged. Below it the
 * count and the current task are stated above the form and the same list waits behind one labelled
 * disclosure, because a five-row column above the form makes a learner on a phone scroll past four
 * future steps to answer the one they are on. Exactly one shape is in the document at a time, so a
 * duplicate list is never announced or focused.
 *
 * **A step validates before it advances.** A refusal shows the step's one `role="alert"` summary,
 * whose entries link to the offending controls, moves focus to it, marks each control `aria-invalid`
 * and describes it with its message, and never clears an answer. A step that fails does not advance,
 * and the skills step does not advance either when the profile commit is refused.
 *
 * **The unfinished answers are device-local.** They live in one versioned `localStorage` entry, so a
 * reload restores the step and the answers without a server draft, and the entry is cleared on
 * completion and when the session ends. It holds no password, no session token, no CV, no job advert
 * and no URL: the account step keeps its credentials in memory for one request, and the advert and CV
 * are added on the goal page after the journey exists.
 *
 * **One write per durable object.** The skills step commits the owner-scoped profile through
 * `saveSkillProfile`; the review step creates the journey through `createJourney` with the session's
 * CSRF token and one idempotency key per attempt, and its action is disabled while a request is open
 * so a double submission cannot create two journeys. No plan, lesson, session or assessment operation
 * is called at all: the review step names `Start learning` on the journey page as the next action and
 * adds no second control for it, so the rail can never start a plan the learner did not press.
 * @param props The completion callback the hosting route supplies.
 * @returns The rail.
 */
export function OnboardingRail({ onComplete }: OnboardingRailProps): JSX.Element {
  const { session, status } = useSession();
  const prefix = useId();
  const headingIds = useMemo(() => stepHeadingIds(), []);
  // The draft is restored once, on mount, so a later write cannot resurrect a value the learner
  // cleared in this session. `readOnboardingDraft` returns `null` for a corrupted or unknown-version
  // entry, which is the whole restore rule: a draft this build cannot read is ignored, not patched.
  const [restored] = useState<OnboardingDraft | null>(() => readOnboardingDraft());
  const [draft, setDraft] = useState<OnboardingDraft>(() => restored ?? emptyDraft());
  const [showErrors, setShowErrors] = useState(false);
  // The narrow step list is a native disclosure. This only decides whether that list is in the
  // document at all: while the disclosure is closed its entries are neither announced nor focusable.
  const [stepsOpen, setStepsOpen] = useState(false);
  const [catalog, setCatalog] = useState<readonly SkillCatalogEntry[] | null>(null);
  const [catalogFailure, setCatalogFailure] = useState<string | null>(null);
  const [catalogAttempt, setCatalogAttempt] = useState(0);
  const [createState, setCreateState] = useState<ReviewStage>({ kind: "idle" });
  // A restored draft says which step it resumes, once, so a reload is announced rather than silent.
  const [announcement, setAnnouncement] = useState(() =>
    restored === null ? "" : describeStep(restored.step),
  );
  // The step the rail was on before the current one, so a step revisited from the review summary
  // (or the account step, which has no earlier step in the order) can still offer Back.
  const [backTo, setBackTo] = useState<OnboardingStepId | null>(null);
  const [focusTarget, setFocusTarget] = useState<{ kind: "heading" | "summary"; count: number }>({
    kind: "heading",
    count: 0,
  });

  const summaryRef = useRef<HTMLDivElement>(null);
  const headingRef = useRef<HTMLHeadingElement>(null);
  const skillsCommitRef = useRef<(() => void) | null>(null);
  const pendingCreate = useRef(false);
  const pendingKey = useRef<PendingCreate | null>(null);
  const knownOwner = useRef<string | null>(null);

  const step = draft.step;
  const stepIndex = stepIndexOf(step);
  const narrow = useMediaQuery(NARROW_RAIL_QUERY);

  // One write per change, so a reload deterministically restores what is on the screen, and no entry
  // at all while nobody is signed in: the draft belongs to one account, so it is cleared rather than
  // kept for the next visitor. While the session read is in flight nothing is written, because the
  // draft the rail just restored is the entry that read is about to be attributed to.
  useEffect(() => {
    if (status === "loading") {
      return;
    }
    if (session === null) {
      clearOnboardingDraft();
      return;
    }
    writeOnboardingDraft(draft);
  }, [draft, session, status]);

  // The reviewed catalogue is read once here and shared by the skills step and the review summary, so
  // the rail issues one read rather than one per step. A failed read is reported by the skills step,
  // which offers the retry, and leaves every label as its canonical identifier until it succeeds.
  useEffect(() => {
    const controller = new AbortController();
    listSkills({ signal: controller.signal }).then(
      (read) => {
        if (!controller.signal.aborted) {
          setCatalog(read.entries);
          setCatalogFailure(null);
        }
      },
      (error: unknown) => {
        if (controller.signal.aborted) {
          return;
        }
        setCatalog(null);
        setCatalogFailure(
          error instanceof ApiError
            ? error.message
            : "The skill list could not be read. Check your connection and try again.",
        );
      },
    );
    return () => {
      controller.abort();
    };
  }, [catalogAttempt]);

  // The draft belongs to one signed-in visitor. When the session ends or a different owner signs in,
  // the answers on the device are cleared instead of being offered to the next account.
  const ownerId = session?.owner_id ?? null;
  useEffect(() => {
    const previous = knownOwner.current;
    if (ownerId === null) {
      if (previous !== null) {
        clearOnboardingDraft();
        setDraft(emptyDraft());
        setShowErrors(false);
        setCreateState({ kind: "idle" });
        pendingKey.current = null;
      }
      return;
    }
    if (previous !== null && previous !== ownerId) {
      clearOnboardingDraft();
      setDraft(emptyDraft());
      setShowErrors(false);
      setCreateState({ kind: "idle" });
      pendingKey.current = null;
    }
    knownOwner.current = ownerId;
  }, [ownerId]);

  // Focus moves after the render that inserted its target, so the element exists when it is focused.
  // Without this, a refused step would leave focus on Continue with no explanation on screen.
  useEffect(() => {
    if (focusTarget.count === 0) {
      return;
    }
    if (focusTarget.kind === "summary") {
      summaryRef.current?.focus();
    } else {
      headingRef.current?.focus();
    }
  }, [focusTarget]);

  /**
   * Reads the human-readable label of one canonical skill identifier.
   * @param skillId Canonical identifier the draft holds.
   * @returns The reviewed label, or the identifier itself when the catalogue has no entry for it.
   */
  const labelOf = useCallback(
    (skillId: string): string =>
      (catalog ?? []).find((entry) => entry.id === skillId)?.label ?? skillId,
    [catalog],
  );

  /**
   * Applies one change to the draft.
   *
   * Editing clears the visible step messages, because those messages describe answers that are no
   * longer on the screen; the answers themselves are never cleared.
   * @param update Members to replace on the draft.
   */
  const changeDraft = useCallback((update: Partial<OnboardingDraft>): void => {
    setDraft((previous) => ({ ...previous, ...update }));
    setShowErrors(false);
    setCreateState({ kind: "idle" });
  }, []);

  /**
   * Moves the rail to one step with the draft's answers untouched, announcing the new step once.
   * @param target Step to show.
   */
  const goToStep = useCallback((target: OnboardingStepId): void => {
    setShowErrors(false);
    setBackTo(step);
    setDraft((previous) => ({ ...previous, step: target }));
    setAnnouncement(describeStep(target));
    setFocusTarget((previous) => ({ kind: "heading", count: previous.count + 1 }));
  }, [step]);

  /**
   * Reports whether the current step's answers are complete.
   *
   * The account step validates itself because it submits credentials; the review step summarises
   * answers the earlier steps already accepted.
   * @returns True when the rail may leave this step.
   */
  const currentStepValid = useCallback((): boolean => {
    switch (step) {
      case "goal":
        return validateGoalStep(draft.goal).length === 0;
      case "skills":
        return draft.skills.length > 0 && draft.skills.every((skill) => skill.level !== null);
      case "availability":
        return validateAvailabilityStep(draft.availability).length === 0;
      case "account":
      case "review":
        return true;
    }
  }, [draft.availability, draft.goal, draft.skills, step]);

  /**
   * Refuses the current step: shows its messages and moves focus to its summary.
   */
  const refuseStep = useCallback((): void => {
    setShowErrors(true);
    setFocusTarget((previous) => ({ kind: "summary", count: previous.count + 1 }));
  }, []);

  /**
   * Continues from the current step.
   *
   * The skills step commits the profile as part of Continue, so a refusal leaves the rail where it
   * is; the review step's own action creates the journey, so Continue does nothing there; every other
   * step validates and then advances.
   */
  const continueFromStep = useCallback((): void => {
    if (step === "review") {
      return;
    }
    if (step === "skills") {
      if (!currentStepValid()) {
        refuseStep();
        return;
      }
      skillsCommitRef.current?.();
      return;
    }
    if (!currentStepValid()) {
      refuseStep();
      return;
    }
    const next = ONBOARDING_STEPS[stepIndex + 1];
    if (next !== undefined) {
      goToStep(next.id);
    }
  }, [currentStepValid, goToStep, refuseStep, step, stepIndex]);

  /**
   * Returns to the previous step, keeping every answer.
   */
  const goBack = useCallback((): void => {
    const previous = ONBOARDING_STEPS[stepIndex - 1]?.id ?? backTo;
    if (previous !== null) {
      goToStep(previous);
    }
  }, [backTo, goToStep, stepIndex]);

  /**
   * Advances after the skills step committed the profile.
   */
  const skillsCommitted = useCallback((): void => {
    const next = ONBOARDING_STEPS[stepIndexOf("skills") + 1];
    if (next !== undefined) {
      goToStep(next.id);
    }
  }, [goToStep]);

  /**
   * Keeps the rail on the skills step after the profile commit was refused.
   *
   * The step keeps its own message and its own edits; this only makes sure its messages are visible.
   */
  const skillsRefused = useCallback((): void => {
    setShowErrors(true);
  }, []);

  /**
   * Creates the journey from the review step.
   *
   * One request, one replay key per attempt, and a guard ref that makes a second click in the same
   * frame impossible while the first is open. A refusal keeps every answer and offers the same action
   * again; a commit clears the device draft and reports the journey to the hosting route.
   */
  const createFromReview = useCallback((): void => {
    if (pendingCreate.current || session === null) {
      return;
    }
    if (!currentStepValid()) {
      refuseStep();
      return;
    }
    const payload = createPayloadOf(draft.goal, draft.availability);
    const signature = payloadSignature(payload);
    // The same answers retried present the same key, so a dropped response replays instead of
    // creating a second journey; changed answers are a new attempt and present a fresh key.
    const previous = pendingKey.current;
    const idempotencyKey =
      previous !== null && previous.signature === signature ? previous.key : crypto.randomUUID();
    pendingKey.current = { signature, key: idempotencyKey };
    pendingCreate.current = true;
    setCreateState({ kind: "creating" });
    createJourney(payload, { csrfToken: session.csrf_token, idempotencyKey })
      .then((journey) => {
        pendingKey.current = null;
        if (!isCommittedJourney(journey)) {
          setCreateState({
            kind: "failed",
            message:
              "The server answered without a created journey, so nothing was recorded. Your " +
              "answers are still here.",
          });
          return;
        }
        clearOnboardingDraft();
        onComplete(journey);
      })
      .catch((error: unknown) => {
        setCreateState({ kind: "failed", message: describeCreateFailure(error) });
      })
      .finally(() => {
        pendingCreate.current = false;
      });
  }, [currentStepValid, draft.availability, draft.goal, onComplete, refuseStep, session]);

  /**
   * Renders the step list: one ordered list, the current step marked with `aria-current` and in words,
   * and completed steps marked in words as well.
   * @returns The ordered list both rail shapes show.
   */
  const stepItems = (): JSX.Element => (
    <ol className={styles.stepList}>
      {ONBOARDING_STEPS.map((entry, index) => {
        const current = entry.id === step;
        const done = index < stepIndex;
        const modifier = current ? styles.stepCurrent : done ? styles.stepDone : "";
        return (
          <li
            aria-current={current ? "step" : undefined}
            className={[styles.stepItem, modifier].filter((name) => name !== "").join(" ")}
            key={entry.id}
          >
            <span className={styles.stepLabel}>
              {String(index + 1)}. {entry.label}
            </span>
            <span className={styles.stepState}>
              {current ? "Current step" : done ? "Completed" : "Not reached yet"}
            </span>
          </li>
        );
      })}
    </ol>
  );

  /**
   * Renders the navigation in the shape the viewport calls for, under one landmark name.
   *
   * Above the breakpoint the list is exactly what it always was. Below it the step count and the
   * current task stand above the panel's `h2`, and the four remaining steps wait behind a collapsed
   * disclosure, so no future step's controls stand above the current form. Only one shape is
   * rendered: the wide list is not hidden with CSS, because a duplicate list would be announced
   * twice and could take focus.
   * @returns The labelled navigation region.
   */
  const stepList = (): JSX.Element => {
    if (!narrow) {
      return <nav aria-label="Onboarding steps">{stepItems()}</nav>;
    }
    return (
      <nav aria-label="Onboarding steps" className={styles.compactRail}>
        <p className={styles.compactStatus}>
          {`Step ${String(stepIndex + 1)} of ${String(ONBOARDING_STEPS.length)} · `}
          {stepLabelOf(step)}
        </p>
        <details
          className={styles.disclosure}
          onToggle={(event) => {
            setStepsOpen(event.currentTarget.open);
          }}
        >
          <summary className={styles.disclosureSummary}>Show all five steps</summary>
          {stepsOpen ? stepItems() : null}
        </details>
      </nav>
    );
  };

  /**
   * Renders the panel of the draft's current step.
   * @returns The step component for that step.
   */
  const stepPanel = (): JSX.Element => {
    switch (step) {
      case "account":
        return (
          <AccountStep
            onContinue={() => {
              const next = ONBOARDING_STEPS[stepIndexOf("account") + 1];
              if (next !== undefined) {
                goToStep(next.id);
              }
            }}
            prefix={prefix}
            summaryRef={summaryRef}
          />
        );
      case "goal":
        return (
          <GoalStep
            goal={draft.goal}
            onChange={(goal: DraftGoal) => {
              changeDraft({ goal });
            }}
            prefix={prefix}
            showErrors={showErrors}
            summaryRef={summaryRef}
          />
        );
      case "skills":
        return (
          <SkillsStep
            catalog={catalog}
            catalogFailure={catalogFailure}
            commitRef={skillsCommitRef}
            onChange={(skills: readonly DraftSkill[]) => {
              changeDraft({ skills });
            }}
            onCommitted={skillsCommitted}
            onRefused={skillsRefused}
            onRetryCatalog={() => {
              setCatalogAttempt((previous) => previous + 1);
            }}
            prefix={prefix}
            showErrors={showErrors}
            skills={draft.skills}
            summaryRef={summaryRef}
          />
        );
      case "availability":
        return (
          <AvailabilityStep
            availability={draft.availability}
            onChange={(availability: DraftAvailability) => {
              changeDraft({ availability });
            }}
            prefix={prefix}
            showErrors={showErrors}
            summaryRef={summaryRef}
          />
        );
      case "review":
        return (
          <ReviewStep
            accountEmail={session?.email ?? ""}
            availability={draft.availability}
            goal={draft.goal}
            labelOf={labelOf}
            onCreate={createFromReview}
            onEdit={goToStep}
            skills={draft.skills}
            stage={reviewStageOf(
              createState.kind === "creating",
              createState.kind === "failed" ? createState.message : null,
            )}
          />
        );
    }
  };

  /**
   * Renders the navigation row: Back and Continue only.
   *
   * The account step carries its own actions, because Continue there has to open a session first, and
   * the review step carries the one Create journey action instead.
   * @returns The navigation buttons, or `null` for a step that owns its own actions.
   */
  const navigation = (): JSX.Element | null => {
    if (step === "account") {
      // The account step owns its own Continue because it opens a session, so Back is the only
      // control the rail adds — and only when the rail arrived here from a step of its own.
      return backTo === null ? null : (
        <div className={styles.actions}>
          <button className={styles.secondaryButton} onClick={goBack} type="button">
            Back
          </button>
        </div>
      );
    }
    if (step === "review") {
      return (
        <div className={styles.actions}>
          <button className={styles.secondaryButton} onClick={goBack} type="button">
            Back
          </button>
        </div>
      );
    }
    return (
      <div className={styles.actions}>
        <button className={styles.secondaryButton} onClick={goBack} type="button">
          Back
        </button>
        <button
          className={styles.button}
          disabled={createState.kind === "creating"}
          onClick={continueFromStep}
          type="button"
        >
          Continue
        </button>
      </div>
    );
  };

  return (
    <section aria-labelledby={`${prefix}-title`} className={styles.rail}>
      <h1 id={`${prefix}-title`}>Set up your preparation</h1>
      <p className={styles.lede}>
        Five short steps: your account, your goal, your skills and experience, the time you can give,
        and a review. Nothing becomes a journey until you create it at the end, and nothing is
        generated or scheduled by this page.
      </p>
      <p aria-live="polite" className={styles.stepState} role="status">
        {announcement}
      </p>
      <div className={styles.layout}>
        {stepList()}
        <div className={styles.panel}>
          <h2 className={styles.stepHeading} id={headingIds[step]} ref={headingRef} tabIndex={-1}>
            {stepLabelOf(step)}
          </h2>
          {step === "review" ? (
            <p className={styles.instruction}>
              Creating the journey is the last step here: <strong>Start learning</strong> on the
              journey page is the next action, and it is the one that generates a starter plan and
              approves it.
            </p>
          ) : null}
          {stepPanel()}
          {navigation()}
        </div>
      </div>
    </section>
  );
}
