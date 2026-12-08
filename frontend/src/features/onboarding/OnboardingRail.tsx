import { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import type { JSX } from "react";
import { ApiError, createJourney } from "../../api/client";
import type { JourneyDetail } from "../../api/client";
import { listSkills } from "../../api/skillProfile";
import type { SkillCatalogEntry } from "../../api/skillProfile";
import { StepPanelTransition } from "../../components/StepPanelTransition";
import type { StepPanelDirection } from "../../components/StepPanelTransition";
import { StepRail } from "../../components/StepRail";
import type { StepRailStep } from "../../components/StepRail";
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
import { createAnswerCommitLedger } from "./onboardingAnswerCommit";
import type { AnswerCommitIntent, AnswerCommitLedger } from "./onboardingAnswerCommit";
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
 * The label each step shows at 375 px, where the rail's own rows are narrow.
 *
 * Only `Skills and experience` is long enough to need one: it is the one label two words wide, and
 * the short form keeps the row readable instead of wrapping it. The other four labels are a single
 * short word each, so the shared rail falls back to the published label for them and the vocabulary
 * the rest of the rail uses stays the one the learner reads.
 */
const COMPACT_STEP_LABELS: Readonly<Partial<Record<OnboardingStepId, string>>> = {
  skills: "Skills",
};

/** Accessible name of the rail's navigation landmark; one name for the one representation. */
const RAIL_LABEL = "Onboarding steps";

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
 * Reads what keeps one step from being left, from the answers of that step alone.
 *
 * It takes the draft rather than reading the rail's state so a commit can ask the question about the
 * answers the signal carries, a moment before those answers are on the screen. The account step
 * answers it with nothing because its own action opens the session first, and the review step
 * because its one action creates the journey.
 * @param answers Draft whose current step is asked about.
 * @returns One message per unanswered or invalid answer of that step.
 */
function stepBlockers(answers: OnboardingDraft): readonly string[] {
  switch (answers.step) {
    case "goal":
      return validateGoalStep(answers.goal).map((entry) => entry.message);
    case "skills":
      return answers.skills.length > 0 && answers.skills.every((skill) => skill.level !== null)
        ? []
        : ["Choose at least one skill and say how you have used each of them."];
    case "availability":
      return validateAvailabilityStep(answers.availability).map((entry) => entry.message);
    case "account":
    case "review":
      return [];
  }
}

/**
 * The five-step onboarding rail (ADR-015; PRD US-25).
 *
 * **Steps, not a form.** One `h1`, one navigation representation — the shared `StepRail`, an ordered
 * list where the current step carries `aria-current="step"` and every current and completed step is
 * also marked in words, and where a completed step offers the control that returns to it, which is
 * this rail's Back. There is no Save control anywhere: the durable parts are the skill profile
 * committed from the skills step, and the journey created by one action on the review step.
 *
 * **Advancement follows the committed answer, not a click.** Activating an option, pressing Enter in
 * a field and leaving a field for the rest of the page all commit what is on the screen, and the rail
 * moves on as soon as the committed step validates. Arrow-key traversal, an initial default, a
 * hydrated draft, Back and focus alone never move it, and an incomplete answer stays exactly where
 * the learner left it. `commitAnswers` holds that whole rule, including the ledger that makes the
 * Enter and the blur after it one write, so no step component can advance itself.
 *
 * **A list keeps taking skills until the learner says it is done.** The skills step is the one step
 * whose answer is a collection, so it ends on an explicit decision rather than on a commit of its
 * last field: `Done adding skills` commits the profile and continues, and `Skip skills` continues
 * without writing one, and is offered only while the list is empty so no answered selection is
 * dropped by leaving. The profile write itself stays where it was — the commit handshake the skills
 * step already publishes — so there is one way to write it and the step keeps its own progress and
 * failure messages.
 *
 * **One representation, one panel.** The rail is the same list at every width: one column on a
 * phone and a wrapping row above 48rem, with the short label for the one step whose name is two
 * words wide. Exactly one step panel is in the document, inside the shared `StepPanelTransition`,
 * so an exiting panel can never hold a tab stop or focus and rapid step changes replace each other
 * cleanly. The move focuses the destination heading once and states the new step in the
 * transition's polite status region; reduced motion changes the step immediately.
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
  const [catalog, setCatalog] = useState<readonly SkillCatalogEntry[] | null>(null);
  const [catalogFailure, setCatalogFailure] = useState<string | null>(null);
  const [catalogAttempt, setCatalogAttempt] = useState(0);
  const [createState, setCreateState] = useState<ReviewStage>({ kind: "idle" });
  // A restored draft says which step it resumes, once, so a reload is announced rather than silent.
  const [announcement, setAnnouncement] = useState(() =>
    restored === null ? "" : describeStep(restored.step),
  );
  // Which way the panel travels. Every explicit move states it, so Back fades the other way.
  const [direction, setDirection] = useState<StepPanelDirection>("forward");
  // Whether the profile commit the skills step publishes is in flight, so its two ending actions
  // cannot be pressed twice. The step reports both endings, so the flag always comes back down.
  const [skillsBusy, setSkillsBusy] = useState(false);
  const [focusTarget, setFocusTarget] = useState<{ kind: "heading" | "summary"; count: number }>({
    kind: "heading",
    count: 0,
  });

  const summaryRef = useRef<HTMLDivElement>(null);
  const headingRef = useRef<HTMLHeadingElement>(null);
  // The element every step panel is rendered inside, so a blur that leaves a field can tell whether
  // focus stayed on this step or moved out of it.
  const panelRef = useRef<HTMLDivElement>(null);
  const skillsCommitRef = useRef<(() => void) | null>(null);
  const pendingCreate = useRef(false);
  const pendingKey = useRef<PendingCreate | null>(null);
  const knownOwner = useRef<string | null>(null);
  // One ledger per mounted rail: it is what makes the Enter that leaves a field and the blur that
  // follows it one intent, and what keeps a remount from resubmitting answers it merely restored.
  const [commitLedger] = useState<AnswerCommitLedger>(createAnswerCommitLedger);

  const step = draft.step;
  const stepIndex = stepIndexOf(step);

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
  // Without this, a refused step would leave focus on the pressed action with no explanation on
  // screen, and a step change would leave focus on whatever the previous panel was holding.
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
   * Applies one change to the draft without claiming or forgetting a commit.
   *
   * Editing and committing both end here, which is why it clears the visible step messages: those
   * describe answers that are no longer on the screen. The answers themselves are never cleared.
   * @param update Members to replace on the draft.
   */
  const applyDraft = useCallback((update: Partial<OnboardingDraft>): void => {
    setDraft((previous) => ({ ...previous, ...update }));
    setShowErrors(false);
    setCreateState({ kind: "idle" });
  }, []);

  /**
   * Applies one edit to the draft.
   *
   * An edit is new information, so it forgets which answers were already committed: the same text
   * typed again after a change is a new intent, not a repeat of the one already recorded.
   * @param update Members to replace on the draft.
   */
  const changeDraft = useCallback(
    (update: Partial<OnboardingDraft>): void => {
      commitLedger.forget();
      applyDraft(update);
    },
    [applyDraft, commitLedger],
  );

  /**
   * Moves the rail to one step with the draft's answers untouched, announcing the new step once.
   *
   * It is the only way the panel changes, so every move states its direction, focuses the
   * destination heading once and states the new step in the transition's status region.
   * @param target Step to show.
   */
  const goToStep = useCallback(
    (target: OnboardingStepId): void => {
      // A step the learner returns to can be committed again: the answers are the same, but the
      // decision to move on is new.
      commitLedger.forget();
      setShowErrors(false);
      setSkillsBusy(false);
      setDirection(stepIndexOf(target) < stepIndexOf(step) ? "back" : "forward");
      setDraft((previous) => ({ ...previous, step: target }));
      setAnnouncement(describeStep(target));
      setFocusTarget((previous) => ({ kind: "heading", count: previous.count + 1 }));
    },
    [commitLedger, step],
  );

  /**
   * Reports whether the current step's answers are complete.
   *
   * The account step validates itself because it submits credentials; the review step summarises
   * answers the earlier steps already accepted.
   * @returns True when the rail may leave this step.
   */
  const currentStepValid = useCallback((): boolean => stepBlockers(draft).length === 0, [draft]);

  /**
   * Refuses the current step: shows its messages and moves focus to its summary.
   */
  const refuseStep = useCallback((): void => {
    setShowErrors(true);
    setFocusTarget((previous) => ({ kind: "summary", count: previous.count + 1 }));
  }, []);

  /**
   * Commits one step's answers and moves the rail on when the answers allow it.
   *
   * This is the only path a step takes to the next one, and it decides five things in order:
   *
   * 1. **One intent, one write.** The ledger refuses a second signal about answers it has already
   *    committed, so the Enter that leaves a field and the blur that follows it are one write and at
   *    most one move.
   * 2. **An arrow states a value and nothing more.** The committed value stays on the screen, the
   *    rail does not move, and the intent is not spent: the activation or Enter that confirms the
   *    arrowed value still advances.
   * 3. **An incomplete answer never advances.** The step stays as it is with every edit still on the
   *    screen; only an explicit `finish` shows the messages, because a learner still typing has not
   *    asked to be corrected.
   * 4. **Focus inside the step is not a decision to leave it.** A blur whose focus landed on another
   *    control of the same step — another field, or a control of the rail itself — commits nothing,
   *    because the answers it would commit are already on the screen and saved; the leave that
   *    really leaves the step is still a fresh intent.
   * 5. **The move itself** happens only into a step that exists.
   * @param update Answers the signal carries, merged over the draft on the screen.
   * @param intent What the signal asks the rail to do.
   */
  const commitAnswers = useCallback(
    (update: Partial<OnboardingDraft>, intent: AnswerCommitIntent): void => {
      const answers: OnboardingDraft = { ...draft, ...update };
      const panel = panelRef.current;
      if (intent === "leave" && panel !== null && panel.contains(document.activeElement)) {
        return;
      }
      if (intent !== "traverse" && !commitLedger.claim(answers)) {
        return;
      }
      applyDraft(update);
      if (intent === "traverse") {
        return;
      }
      if (stepBlockers(answers).length > 0) {
        if (intent === "finish") {
          refuseStep();
        }
        return;
      }
      const next = ONBOARDING_STEPS[stepIndexOf(answers.step) + 1];
      if (next !== undefined) {
        goToStep(next.id);
      }
    },
    [applyDraft, commitLedger, draft, goToStep, refuseStep],
  );

  /**
   * Ends the skills step by committing the profile this step published.
   *
   * The commit is the step's own operation, so the rail only decides whether the list may be
   * committed and keeps the two ending actions from being pressed twice while it is in flight. A
   * refusal stays on the step with the step's own message and every edit still on screen.
   */
  const commitSkills = useCallback((): void => {
    const commit = skillsCommitRef.current;
    if (commit === null || skillsBusy) {
      return;
    }
    if (!currentStepValid()) {
      refuseStep();
      return;
    }
    setSkillsBusy(true);
    commit();
  }, [currentStepValid, refuseStep, skillsBusy]);

  /**
   * Ends the skills step with no profile write, for a learner who adds no skill at all.
   *
   * It is offered only while the list is empty, so skipping can never drop an answered selection:
   * a chosen skill is committed by `Done adding skills` or removed first. The step is marked as
   * passed while its answers stay exactly as they are in the draft.
   */
  const skipSkills = useCallback((): void => {
    const next = ONBOARDING_STEPS[stepIndexOf("skills") + 1];
    if (next !== undefined) {
      goToStep(next.id);
    }
  }, [goToStep]);

  /**
   * Advances after the skills step committed the profile.
   */
  const skillsCommitted = useCallback((): void => {
    setSkillsBusy(false);
    const next = ONBOARDING_STEPS[stepIndexOf("skills") + 1];
    if (next !== undefined) {
      goToStep(next.id);
    }
  }, [goToStep]);

  /**
   * Keeps the rail on the skills step after the profile commit was refused.
   *
   * The step keeps its own message and its own edits; this only makes sure its messages are visible
   * and that the ending actions are usable again for the retry.
   */
  const skillsRefused = useCallback((): void => {
    setSkillsBusy(false);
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

  // The steps behind the current one are the ones this rail has already asked the learner to answer,
  // so a completed step is exactly the one whose edit action can return to it.
  const completedStepIds = useMemo(
    () => ONBOARDING_STEPS.slice(0, stepIndex).map((entry) => entry.id),
    [stepIndex],
  );

  // The one navigation representation: the shared rail, in flow order, with the short label where a
  // label is two words wide and the return-to-step action on every step already behind the reader.
  const railSteps: readonly StepRailStep[] = useMemo(
    () =>
      ONBOARDING_STEPS.map((entry, index) => {
        const compactLabel = COMPACT_STEP_LABELS[entry.id];
        return {
          id: entry.id,
          label: entry.label,
          ...(compactLabel === undefined ? {} : { compactLabel }),
          ...(index < stepIndex
            ? {
                onEdit: () => {
                  goToStep(entry.id);
                },
              }
            : {}),
        };
      }),
    [goToStep, stepIndex],
  );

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
            onCommit={(goal: DraftGoal, intent: AnswerCommitIntent) => {
              commitAnswers({ goal }, intent);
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
            onCommit={(availability: DraftAvailability, intent: AnswerCommitIntent) => {
              commitAnswers({ availability }, intent);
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
   * Renders the two actions that end the skills step, and nothing on any other step.
   *
   * The list is optional, but a chosen skill is not: every skill needs the learner's own level
   * before the profile can be written, so `Done adding skills` refuses an unfinished list through the
   * step's existing summary and `Skip skills` is offered only while there is nothing to commit. Both
   * end one step, so neither is a second way to write the profile — the write stays the step's own
   * commit operation, which is also what reports the pending save and its failure.
   * @returns The skills actions and the sentence explaining them, or `null` on another step.
   */
  const stepActions = (): JSX.Element | null => {
    if (step !== "skills") {
      return null;
    }
    const canSkip = draft.skills.length === 0 && !skillsBusy;
    return (
      <>
        <p className={styles.hint}>
          Nothing here is required to go on: skip this step and the journey you create at the end is
          made without a saved skill profile. A skill you do add needs your own level before it can
          be saved.
        </p>
        <div aria-busy={skillsBusy} className={styles.actions}>
          <button
            className={styles.button}
            disabled={skillsBusy}
            onClick={commitSkills}
            type="button"
          >
            Done adding skills
          </button>
          <button
            className={styles.secondaryButton}
            disabled={!canSkip}
            onClick={skipSkills}
            type="button"
          >
            Skip skills
          </button>
        </div>
      </>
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
      <div className={styles.layout}>
        <StepRail
          activeStepId={step}
          completedStepIds={completedStepIds}
          label={RAIL_LABEL}
          steps={railSteps}
        />
        {/*
          One panel of one step. The shared wrapper keys the panel by the step, so the outgoing panel
          leaves the document on the frame the step changes — it can hold no focus and no tab stop —
          and the incoming panel is readable and clickable immediately, animated or not.
        */}
        <StepPanelTransition activeKey={step} direction={direction} statusMessage={announcement}>
          <div className={styles.panel} ref={panelRef}>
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
            {stepActions()}
          </div>
        </StepPanelTransition>
      </div>
    </section>
  );
}
