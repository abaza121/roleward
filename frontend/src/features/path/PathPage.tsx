/**
 * The path and progress page: what to work on next and why, what is done, and the two things that
 * must never be confused — the *step's* state and the *skill's* evidence.
 *
 * **Everything shown is read from the server.** The page reads the journey's current path version and
 * the progress route's two documents, then renders them: the ordered steps with their kind,
 * prerequisites and recorded state, the fold's next step with its own reason, the US-14 metrics, and
 * one entry per stored skill state with the evidence a `demonstrated` state rests on. It derives no
 * percentage, no average, no score and no mastery claim; the only things it computes are labels,
 * groups and joins by step key.
 *
 * **A step state is never a skill state (D-29).** The two are rendered in two separate places and
 * never translated into one another. Each step card reports its own state, and a `done` step says so
 * beside the note that its completion rule is not a skill state. The skill list is headed as the
 * skill's state and reports the stored IDD §5.2 state of each skill, so a `done` step and a
 * `practising` skill can be true at the same time and read differently. Nothing on the page turns a
 * completed step into evidence, and the page says so in one line.
 *
 * **One source order, read the same at every width.** The next step, then the steps as one ordered
 * list of cards, then the recorded progress, then the change panel, then the evidence register and the
 * provenance. Nothing on the page is a table, no card declares a minimum width, and the two progress
 * panels sit side by side only from 48 rem — so a reader at 375 px reads a step's state, its
 * prerequisite links and its action where they stand, instead of panning a wide table sideways.
 *
 * **`needs_review` keeps its own name and its own total.** It is not demonstrated, and it is not
 * folded into `not_assessed`: the state the stored fold recorded is what the entry reports, with the
 * note that IDD §5.2 produces it from disagreement rather than from strength.
 *
 * **Skipping a validation step is a learner act.** The control appears on a `validate` step that is
 * neither done nor skipped, carries the learner's own reason (or the page's fixed sentence when they
 * typed none), and then re-reads the fold. The page never patches a step's state itself: a step reads
 * `skipped` only because the server folded the event it recorded.
 *
 * **`not_covered` and an empty fold are answers, not errors.** A path the reviewed content cannot
 * derive is shown as its own state with a way back to the goal page, and a path with no actionable
 * step says what remains using the fold's own reason. Neither is a retry loop, because no retry of the
 * same read can change either.
 *
 * The page takes the journey identifier as a prop and uses no router hook for it, so the route table
 * decides where it is mounted (W5.09a/W5.09b).
 */
import { useId, useRef, useState } from "react";
import type { JSX } from "react";
import { Link } from "react-router";
import type { ProgressCheck } from "../../api/progress";
import type { PathProgress } from "../../api/pathProgress";
import type { SkillPathVersion } from "../../api/path";
import { EmptyState } from "../../components/EmptyState";
import { LoadingState } from "../../components/LoadingState";
import { useSession } from "../auth/sessionContext";
import { failureFacts } from "./pathFailure";
import type { ReadFailure } from "./pathFailure";
import {
  FIXED_SKIP_REASON,
  SKIP_REASON_MAX_LENGTH,
  citedEvidence,
  evidenceAnchorId,
  nextStepKey,
  nextStepReason,
  skillGroups,
  skipReasonFor,
  stepCardId,
  stepCards,
} from "./pathView";
import type { PathStepCard } from "./pathView";
import { skipPathStep } from "./skipStep";
import { PathChange } from "./PathChange";
import { usePathRead, useProgressRead } from "./usePathState";
import styles from "./PathPage.module.css";

/**
 * Address of the goal page, which the not-covered state offers.
 */
const GOAL_PATH = "/app/journey";

/**
 * Address of the approved plan, which every next step that is not a validation is opened through.
 *
 * It is the same destination the no-plan state offers: a step whose work is scheduled by the plan is
 * worked on there, and this page never invents an activity address of its own.
 */
const PLAN_PATH = "/app/journey/plan";

/**
 * Address of the assessment step, which is how a `validate` step is answered.
 *
 * The P.06 targeted diagnostic has an engine implementation but no published transport yet, so the
 * existing assessment step is what a validation is answered through, exactly as I5.07's fold reads an
 * unassisted accepted evaluation. W5.09b wires this address; until then it is the same destination the
 * notebook's assessment action names.
 */
const ASSESSMENT_PATH = "/app/journey/assessment";

/** Props of the path and progress page. */
export type PathPageProps = {
  /** Journey identifier the caller read from the account's own journey list, never from a form. */
  readonly journeyId: string;
};

/** Props of one labelled failure notice. */
type FailureNoticeProps = {
  /** Element identifier prefix of this notice, so two notices never share a heading id. */
  readonly id: string;
  /** Heading naming what failed. */
  readonly title: string;
  /** Facts the failure reported, without the response's own text. */
  readonly failure: ReadFailure;
  /** Where the reader can read again. */
  readonly onRetry: () => void;
};

/**
 * Renders one failed read as a labelled notice with a retry.
 *
 * The panel states what the page could not read and what is therefore unknown, names the typed code
 * so a reader can quote it, and never renders the response's own message.
 * @param props Heading, failure facts and the retry action.
 * @returns The notice region.
 */
function FailureNotice({ id, title, failure, onRetry }: FailureNoticeProps): JSX.Element {
  return (
    <section aria-labelledby={`${id}-title`} className={styles.panel}>
      <h2 className={styles.panelTitle} id={`${id}-title`}>
        {title}
      </h2>
      <p className={styles.body}>
        This page cannot show that part of your path, so it shows nothing rather than an incomplete
        version of it.{" "}
        {failure.code === null
          ? "The request did not reach the server."
          : `The server answered ${failure.code}.`}
      </p>
      <div className={styles.actions}>
        <button className={styles.secondaryButton} onClick={onRetry} type="button">
          Try again
        </button>
      </div>
    </section>
  );
}

/** Props of the "what you have done" column. */
type DoneColumnProps = {
  /** The progress route's US-14 report, exactly as it was published. */
  readonly progress: PathProgress;
  /** Heading identifier of this column. */
  readonly titleId: string;
};

/**
 * Renders the recorded work: learning time, completed activities and attempts, as separate figures.
 *
 * Each figure is its own term and definition in one description list, so nothing is summed into one
 * "how am I doing" number and no reader has to pan a table to reach a value. The minutes are the
 * approved plan's own estimate of the activities that carry a recorded completion, and the note
 * beside them says that; the activities are "of what was planned", so work from an earlier plan
 * version can neither exceed the plan nor stand in for it.
 * @param props The report and the heading identifier.
 * @returns The column region with its own list of figures.
 */
function DoneColumn({ progress, titleId }: DoneColumnProps): JSX.Element {
  const { counts, learned_minutes: learned, planned_minutes: planned } = progress.progress_report;
  return (
    <section aria-labelledby={titleId} className={styles.column}>
      <h2 className={styles.columnTitle} id={titleId}>
        What you have done
      </h2>
      <p className={styles.columnNote}>
        Recorded activity, kept apart from what you have shown. These figures count work; none of
        them is evidence.
      </p>
      <dl className={styles.metricFacts}>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Learning time</dt>
          <dd className={styles.factValue}>
            {learned} of {planned} estimated minutes. The plan's own estimate for the activities that
            carry a completion, not a stopwatch.
          </dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Activities completed</dt>
          <dd className={styles.factValue}>
            {counts.completed_activities} of {counts.planned_activities} planned activities.
          </dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Attempts</dt>
          <dd className={styles.factValue}>
            {counts.attempts} recorded attempts, whatever became of them.
          </dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Accepted judgements</dt>
          <dd className={styles.factValue}>
            {counts.accepted_evaluations} judgements that decided something about your work.
          </dd>
        </div>
      </dl>
      <p className={styles.hint}>
        Read at journal head {progress.progress_report.watermark}.
      </p>
      <p className={styles.rule}>
        Completed work is not evidence: finishing a step or an activity never demonstrates a skill.
        Only an accepted assessment under the evidence policy changes what a skill is demonstrated at.
      </p>
    </section>
  );
}

/** Props of the "what you have shown" column. */
type ShownColumnProps = {
  /** The progress route's US-14 report, exactly as it was published. */
  readonly progress: PathProgress;
  /** Identifier prefix the evidence anchors are minted from. */
  readonly prefix: string;
  /** Heading identifier of this column. */
  readonly titleId: string;
};

/**
 * Renders the stored skill states with the evidence each `demonstrated` row rests on.
 *
 * The three US-14 totals are shown separately and each names the rows in that state, so
 * `needs_review` is never rounded up to `demonstrated` or down to `not_assessed`. A row that is not
 * `demonstrated` shows no evidence link, because the report names records for a demonstrated state
 * only; an empty report states its emptiness instead of an empty list.
 * @param props The report, the anchor prefix and the heading identifier.
 * @returns The column region with its totals and its skill list.
 */
function ShownColumn({ progress, prefix, titleId }: ShownColumnProps): JSX.Element {
  const report = progress.progress_report;
  const groups = skillGroups(report.skills);
  return (
    <section aria-labelledby={titleId} className={styles.column}>
      <h2 className={styles.columnTitle} id={titleId}>
        What you have shown
      </h2>
      <p className={styles.columnNote}>
        One row per stored skill state. A skill is demonstrated only where accepted evidence met a
        rubric threshold at the depth it asked for, and every other state keeps its own name.
      </p>
      <dl className={styles.facts}>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Demonstrated</dt>
          <dd className={styles.factValue}>{report.demonstrated}</dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Needs review</dt>
          <dd className={styles.factValue}>{report.needs_review}</dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Not assessed</dt>
          <dd className={styles.factValue}>{report.not_assessed}</dd>
        </div>
      </dl>
      <p className={styles.hint}>
        Needs review is its own state: recorded evidence disagreed, which is neither a demonstration
        nor an absence of assessment.
      </p>
      {groups.length === 0 ? (
        <EmptyState title="No skill state is recorded yet">
          <p>
            The report holds no stored skill state, so nothing is shown here. A completed step is not
            a skill state, and an absent row is never read as one.
          </p>
        </EmptyState>
      ) : (
        <ul className={styles.skillList}>
          {groups.map((group) => (
            <li className={styles.skillGroup} key={group.state}>
              <h3 className={styles.rowTitle}>
                {group.label}: {group.rows.length} {group.rows.length === 1 ? "skill" : "skills"}
              </h3>
              <p className={styles.rowFact}>{group.note}</p>
              <ul className={styles.inlineList}>
                {group.rows.map((row) => (
                  <li key={`${row.skill_id}:${String(row.watermark)}`}>
                    <span className={styles.identifier}>{row.skill_id}</span>
                    {group.state === "demonstrated" ? (
                      row.evidence_ids.length === 0 ? (
                        <span className={styles.hint}>
                          {" "}
                          is reported demonstrated but names no record, so this page shows no link
                          rather than one it cannot resolve.
                        </span>
                      ) : (
                        <ul className={styles.inlineList}>
                          {row.evidence_ids.map((evidenceId) => (
                            <li key={evidenceId}>
                              <a
                                className={styles.link}
                                href={`#${evidenceAnchorId(prefix, evidenceId)}`}
                              >
                                {evidenceId}
                              </a>
                            </li>
                          ))}
                        </ul>
                      )
                    ) : (
                      <span className={styles.hint}>
                        {" "}No evidence record supports this state, so none is shown.
                      </span>
                    )}
                  </li>
                ))}
              </ul>
            </li>
          ))}
        </ul>
      )}
      <p className={styles.hint}>Stored skill states of this journey, at journal head {report.watermark}.</p>
    </section>
  );
}

/** Props of one step card. */
type StepCardProps = {
  /** The step joined with the fold's entry for it, reduced to the card's own values. */
  readonly card: PathStepCard;
  /** Whether the fold names this step as the next one. */
  readonly isNext: boolean;
  /** The reason the learner has typed for this step, or an empty string. */
  readonly reason: string;
  /** Whether a skip is being recorded for this step. */
  readonly busy: boolean;
  /** Identifier prefix of the page instance, used for the reason control's identifiers. */
  readonly prefix: string;
  /** Records one change to the typed reason. */
  readonly onReasonChange: (stepKey: string, reason: string) => void;
  /** Records the skip for this step. */
  readonly onSkip: (stepKey: string) => void;
};

/**
 * Renders one step as a single card: its position, kind and state, one state sentence, its
 * prerequisite links, the action it supports and a labelled disclosure of its identifiers.
 *
 * The card stacks its facts instead of laying out a row of columns, because a row of five facts is
 * what pushed the state and the action off-screen at 375 px. The state it shows is the fold's own and
 * never becomes a skill state; a step the fold does not report says so rather than reading as
 * `not_started`, because an absence is not a state. Only one state sentence is printed: the fold's
 * own reason when it gave one, otherwise the state's note, so a fold that repeats the note cannot
 * print it twice. The raw step key, the skill, the activity and the minute hint sit inside the
 * disclosure, so a reader meets the step's state and its action before its identifiers.
 * @param props The card values, the next-step flag, the skip controls and the callbacks.
 * @returns The step's list item.
 */
function StepCard({
  card,
  isNext,
  reason,
  busy,
  prefix,
  onReasonChange,
  onSkip,
}: StepCardProps): JSX.Element {
  const rationaleId = `${prefix}-rationale-${encodeURIComponent(card.stepKey)}`;
  return (
    <li className={styles.card} id={stepCardId(prefix, card.position)}>
      <p className={styles.cardLead}>
        <span className={styles.cardPosition}>{card.position}.</span>{" "}
        <span className={styles.kind}>{card.kindLabel}</span>{" "}
        <span className={styles.badge}>{card.stateLabel}</span>
        {isNext ? <span className={styles.nextBadge}>Next step</span> : null}
      </p>
      <p className={styles.cardSentence}>{card.stateSentence}</p>
      {card.prerequisites.length === 0 ? (
        <p className={styles.cardFact}>The first step of this path; nothing comes before it.</p>
      ) : (
        <ul className={styles.prerequisiteList}>
          {card.prerequisites.map((entry) =>
            entry.href === null ? (
              <li key={entry.stepKey}>
                <span className={styles.identifier}>{entry.stepKey}</span>{" "}
                <span className={styles.hint}>names no step this path version publishes.</span>
              </li>
            ) : (
              <li key={entry.stepKey}>
                <a className={styles.link} href={entry.href}>
                  After {entry.position}. {entry.kindLabel}
                  {entry.stateLabel === null ? null : ` (${entry.stateLabel})`}
                </a>
              </li>
            ),
          )}
        </ul>
      )}
      {card.kind === "validate" ? (
        <p className={styles.actionNote}>
          A validation is answered through the assessment step: an accepted, unassisted judgement is
          what confirms a self-reported skill.{" "}
          <Link className={styles.link} to={ASSESSMENT_PATH}>
            Open the assessment step
          </Link>
        </p>
      ) : null}
      {card.action === "skip" ? (
        <details className={styles.disclosure}>
          <summary className={styles.summary}>Skip this validation step</summary>
          <div className={styles.skipForm}>
            <label className={styles.label} htmlFor={`${prefix}-reason-${card.stepKey}`}>
              Why are you skipping {card.stepKey}? You can leave this empty.
            </label>
            <textarea
              aria-describedby={rationaleId}
              className={styles.textarea}
              id={`${prefix}-reason-${card.stepKey}`}
              onChange={(event) => {
                onReasonChange(card.stepKey, event.target.value);
              }}
              rows={2}
              value={reason}
            />
            <p className={styles.hint} id={rationaleId}>
              Leaving it empty records the fixed sentence “{FIXED_SKIP_REASON}”, at most{" "}
              {SKIP_REASON_MAX_LENGTH} characters. The skill stays unvalidated and visible.
            </p>
            <button
              className={styles.secondaryButton}
              disabled={busy}
              onClick={() => {
                onSkip(card.stepKey);
              }}
              type="button"
            >
              Skip this validation step
            </button>
          </div>
        </details>
      ) : (
        <p className={styles.hint}>
          {card.kind === "validate"
            ? "This step is already recorded, so nothing is left to skip."
            : "Only a validation step can be skipped from this page."}
        </p>
      )}
      <details className={styles.disclosure}>
        <summary className={styles.summary}>Step key and identifiers</summary>
        <dl className={styles.facts}>
          <div className={styles.fact}>
            <dt className={styles.factTerm}>Step key</dt>
            <dd className={styles.factValue}>
              <span className={styles.identifier}>{card.stepKey}</span>
            </dd>
          </div>
          <div className={styles.fact}>
            <dt className={styles.factTerm}>Skill</dt>
            <dd className={styles.factValue}>
              <span className={styles.identifier}>{card.skillId}</span>
            </dd>
          </div>
          <div className={styles.fact}>
            <dt className={styles.factTerm}>Activity</dt>
            <dd className={styles.factValue}>
              {card.activityId === null ? (
                "No activity is scheduled yet."
              ) : (
                <span className={styles.identifier}>{card.activityId}</span>
              )}
            </dd>
          </div>
          <div className={styles.fact}>
            <dt className={styles.factTerm}>Minutes</dt>
            <dd className={styles.factValue}>
              {card.minutes === null
                ? "No minute hint is published for this step."
                : `${card.minutes} estimated minutes.`}
            </dd>
          </div>
          {card.prerequisites.length === 0 ? null : (
            <div className={styles.fact}>
              <dt className={styles.factTerm}>Prerequisite keys</dt>
              <dd className={styles.factValue}>
                <ul className={styles.inlineList}>
                  {card.prerequisites.map((entry) => (
                    <li key={entry.stepKey}>
                      <span className={styles.identifier}>{entry.stepKey}</span>
                    </li>
                  ))}
                </ul>
              </dd>
            </div>
          )}
        </dl>
      </details>
    </li>
  );
}

/** Props of the ordered steps list. */
type StepsListProps = {
  /** Every step of the path, in its deterministic order. */
  readonly cards: readonly PathStepCard[];
  /** Key of the step the fold names next, or null. */
  readonly nextKey: string | null;
  /** Typed skip reasons, by step key. */
  readonly reasons: Readonly<Record<string, string>>;
  /** Key of the step whose skip is being recorded, or null. */
  readonly busyKey: string | null;
  /** Identifier prefix of the page instance. */
  readonly prefix: string;
  /** Records one change to a typed reason. */
  readonly onReasonChange: (stepKey: string, reason: string) => void;
  /** Records one skip. */
  readonly onSkip: (stepKey: string) => void;
};

/**
 * Renders the path's ordered steps as one list of cards, in the order the path published them.
 *
 * The page never re-sorts: the order is the deterministic topological order the server derived, and
 * the prerequisites are the keys it published, so a reader can check the order against them. The
 * list is a real `ol` with a name of its own, so a screen reader announces the steps as an ordered
 * list rather than as a run of cards; `role="list"` keeps that role where a browser would drop it
 * for a list with no marker, because each card prints its own position instead.
 * @param props The cards, the next step key and the skip controls.
 * @returns The labelled steps region with its ordered list.
 */
function StepsList({
  cards,
  nextKey,
  reasons,
  busyKey,
  prefix,
  onReasonChange,
  onSkip,
}: StepsListProps): JSX.Element {
  const titleId = `${prefix}-steps-title`;
  return (
    <section aria-labelledby={titleId} className={styles.panel}>
      <h2 className={styles.panelTitle} id={titleId}>
        The steps of this path
      </h2>
      <p className={styles.body}>
        One card per step, in the order the server derived from the reviewed prerequisites. Each card
        reports the step's own state, never the skill's: what finishes a step depends on the kind of
        work it asks for, and no step state promotes the skill the step teaches.
      </p>
      <ol aria-labelledby={titleId} className={styles.stepList} role="list">
        {cards.map((card) => (
          <StepCard
            busy={busyKey === card.stepKey}
            card={card}
            isNext={nextKey === card.stepKey}
            key={card.stepKey}
            onReasonChange={onReasonChange}
            onSkip={onSkip}
            prefix={prefix}
            reason={reasons[card.stepKey] ?? ""}
          />
        ))}
      </ol>
    </section>
  );
}

/** Props of the next-step summary. */
type NextStepProps = {
  /** The fold, which names the next step and states why. */
  readonly fold: ProgressCheck;
  /** Every step of the path, so the named step can be described rather than only keyed. */
  readonly cards: readonly PathStepCard[];
  /** Heading identifier of the region. */
  readonly titleId: string;
};

/**
 * Renders the fold's next step with the reason the fold itself gave, and one destination this page
 * can support: the assessment step for a validation, the plan for every other kind.
 *
 * The panel is the first thing a reader meets, so it names the step by position and kind, states the
 * fold's own sentence once, offers the minute hint only when the path published one, and keeps the
 * raw step key inside a labelled disclosure. A fold that names no step is an answer, and its own
 * reason says what remains — the blocked and skipped steps it names. The page does not compute a next
 * step, rank the remaining ones or call any of them complete, and it offers no link at all when the
 * fold named nothing.
 * @param props The fold, the path's cards and the heading identifier.
 * @returns The next-step region.
 */
function NextStep({ fold, cards, titleId }: NextStepProps): JSX.Element {
  const key = nextStepKey(fold);
  const reason = nextStepReason(fold);
  const named = key === null ? null : (cards.find((card) => card.stepKey === key) ?? null);
  return (
    <section aria-labelledby={titleId} className={styles.next}>
      <h2 className={styles.panelTitle} id={titleId}>
        What to work on next
      </h2>
      {named === null ? (
        <>
          <p className={styles.nextLead}>The fold names no next step.</p>
          <p className={styles.body}>
            {reason ??
              "The fold stated no reason for naming none, so this page repeats that rather than " +
                "suggesting a step it did not name."}
          </p>
        </>
      ) : (
        <>
          <p className={styles.nextLead}>
            <span className={styles.cardPosition}>{named.position}.</span>{" "}
            <span className={styles.kind}>{named.kindLabel}</span>{" "}
            <span className={styles.badge}>{named.stateLabel}</span>
          </p>
          {named.minutes === null ? null : (
            <p className={styles.hint}>
              {named.minutes} estimated minutes, the plan's own hint for this step.
            </p>
          )}
          <p className={styles.body}>
            <span className={styles.leadLabel}>Why this one: </span>
            {reason ??
              "The fold named this step and stated no reason, so this page adds none of its own."}
          </p>
          <details className={styles.disclosure}>
            <summary className={styles.summary}>Step key</summary>
            <p className={styles.cardFact}>
              <span className={styles.identifier}>{named.stepKey}</span>
            </p>
          </details>
          <p className={styles.linkRow}>
            <Link
              className={styles.link}
              to={named.kind === "validate" ? ASSESSMENT_PATH : PLAN_PATH}
            >
              {named.kind === "validate" ? "Open the assessment step" : "Open your plan"}
            </Link>
          </p>
        </>
      )}
    </section>
  );
}

/**
 * The path and progress page.
 * @param props The journey whose path and progress this page reads.
 * @returns The next step, the ordered step cards, the recorded progress, the change panel and the
 *   evidence register, or the state that stands in for them.
 */
export function PathPage({ journeyId }: PathPageProps): JSX.Element {
  const { expireSession, session } = useSession();
  const csrfToken = session?.csrf_token ?? null;
  const prefix = useId();
  const titleId = `${prefix}-page-title`;
  const alertRef = useRef<HTMLDivElement>(null);

  const pathRead = usePathRead(journeyId);
  const loaded = pathRead.state.kind === "ready" ? pathRead.state.path : null;
  // The page keeps the last path version it read on screen while a fresh read is in flight, so an
  // approved change's confirmation and its steps are not lost to a loading label mid-write. Only a
  // read in flight retains it: a refusal, a failure or a not-covered answer replaces it, because
  // those are answers about the journey rather than a gap while one arrives.
  const [lastPath, setLastPath] = useState<SkillPathVersion | null>(null);
  if (loaded !== null && loaded !== lastPath) {
    setLastPath(loaded);
  }
  const path = loaded ?? (pathRead.state.kind === "loading" ? lastPath : null);
  const progressRead = useProgressRead(journeyId, path === null ? null : path.version);
  const progress = progressRead.state.kind === "ready" ? progressRead.state.progress : null;
  const fold = progress === null ? null : progress.progress_check;
  const cards = path === null ? [] : stepCards(path, fold, prefix);
  const nextKey = nextStepKey(fold);

  const [reasons, setReasons] = useState<Record<string, string>>({});
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [announcement, setAnnouncement] = useState("");
  const [skipFailure, setSkipFailure] = useState<ReadFailure | null>(null);

  /**
   * Records one change to a typed skip reason.
   * @param stepKey Key of the step the reason belongs to.
   * @param reason Text the learner typed, exactly as the control holds it.
   */
  const changeReason = (stepKey: string, reason: string): void => {
    setReasons((previous) => ({ ...previous, [stepKey]: reason }));
    setSkipFailure(null);
  };

  /**
   * Records one skipped validation step, then re-reads the fold.
   *
   * The write carries the path version on the page, the learner's own reason or the page's fixed
   * sentence and one replay key per action; nothing here asserts the resulting state, because the
   * fold read afterwards decides what the step reads as.
   * @param stepKey Key of the `validate` step the learner skipped.
   */
  const skipStep = async (stepKey: string): Promise<void> => {
    if (csrfToken === null || path === null) {
      expireSession();
      return;
    }
    setBusyKey(stepKey);
    setSkipFailure(null);
    setAnnouncement(`Recording that you skipped ${stepKey}.`);
    try {
      await skipPathStep({
        journeyId,
        stepKey,
        pathVersion: path.version,
        reason: skipReasonFor(reasons[stepKey] ?? ""),
        csrfToken,
        idempotencyKey: crypto.randomUUID(),
      });
      setReasons((previous) => ({ ...previous, [stepKey]: "" }));
      setAnnouncement(
        `Recorded that you skipped ${stepKey}. The step states below are read again from the fold.`,
      );
      progressRead.read();
    } catch (error: unknown) {
      const facts = failureFacts(error);
      setSkipFailure(facts);
      setAnnouncement(
        `Your skip for ${stepKey} was not recorded, so the step is unchanged. Nothing was rewritten.`,
      );
      alertRef.current?.focus();
      if (facts.status === 401) {
        expireSession();
      }
    } finally {
      setBusyKey(null);
    }
  };

  const evidence = progress === null ? [] : citedEvidence(progress.progress_report.skills);

  return (
    <section aria-labelledby={titleId} className={styles.page}>
      <h1 className={styles.title} id={titleId}>
        Your path and progress
      </h1>
      <p className={styles.lede}>
        The ordered steps from where you are to your goal, the step to open next and why, what you
        have recorded, and what your evidence actually shows. Step state and skill state are
        different things, and this page keeps them apart.
      </p>
      <p aria-live="polite" className={styles.status} role="status">
        {announcement}
      </p>

      {pathRead.state.kind === "loading" && path === null ? (
        <LoadingState label="Reading your path" />
      ) : null}

      {pathRead.state.kind === "loading" && path !== null ? (
        <p aria-live="polite" className={styles.status} role="status">
          Reading your path again. The steps below are version {path.version}, the last one this
          page read, and they are replaced by the server's answer when it arrives.
        </p>
      ) : null}

      {pathRead.state.kind === "refused" ? (
        <section aria-labelledby={`${prefix}-refused-title`} className={styles.panel}>
          <h2 className={styles.panelTitle} id={`${prefix}-refused-title`}>
            Your session ended
          </h2>
          <p className={styles.body}>
            This page cannot read your path without a session. Sign in again; nothing on this page was
            changed.
          </p>
        </section>
      ) : null}

      {pathRead.state.kind === "failed" ? (
        <FailureNotice
          failure={pathRead.state.failure}
          id={`${prefix}-path-failure`}
          onRetry={pathRead.retry}
          title="Your path could not be read"
        />
      ) : null}

      {pathRead.state.kind === "not_covered" ? (
        <section aria-labelledby={`${prefix}-not-covered-title`} className={styles.panel}>
          <h2 className={styles.panelTitle} id={`${prefix}-not-covered-title`}>
            This goal is not covered by the reviewed content
          </h2>
          <p className={styles.body}>
            {pathRead.state.reason ??
              "The server answered that the reviewed content cannot derive a path for this goal, so " +
                "no step was invented for it."}
          </p>
          <p className={styles.body}>
            A path is built only from material the project has reviewed, so nothing is guessed to fill
            this one in. Changing the goal — or adding targets the reviewed catalogue holds — lets a
            path be derived from it again.
          </p>
          <p className={styles.linkRow}>
            <Link className={styles.link} to={GOAL_PATH}>
              Open your goal and its gap
            </Link>
          </p>
        </section>
      ) : null}

      {path !== null ? (
        <>
          {progressRead.state.kind === "loading" || progressRead.state.kind === "idle" ? (
            <LoadingState label="Reading your recorded progress" />
          ) : null}

          {progressRead.state.kind === "refused" ? (
            <section aria-labelledby={`${prefix}-progress-refused-title`} className={styles.panel}>
              <h2 className={styles.panelTitle} id={`${prefix}-progress-refused-title`}>
                Your progress could not be read
              </h2>
              <p className={styles.body}>
                Your session ended, so this page cannot report what is recorded. Your path is
                unchanged and nothing was recorded twice.
              </p>
            </section>
          ) : null}

          {progressRead.state.kind === "no_plan" ? (
            <section aria-labelledby={`${prefix}-no-plan-title`} className={styles.panel}>
              <h2 className={styles.panelTitle} id={`${prefix}-no-plan-title`}>
                No approved plan is reportable yet
              </h2>
              <p className={styles.body}>
                Step states and the US-14 figures are read against an approved plan version, and this
                journey reports none. An unapproved plan schedules no minute and no activity, so no
                figure is shown in its place.
              </p>
              <p className={styles.linkRow}>
                <Link className={styles.link} to={PLAN_PATH}>
                  Open your plan
                </Link>
              </p>
            </section>
          ) : null}

          {progressRead.state.kind === "failed" ? (
            <FailureNotice
              failure={progressRead.state.failure}
              id={`${prefix}-progress-failure`}
              onRetry={progressRead.read}
              title="Your recorded progress could not be read"
            />
          ) : null}

          {fold === null ? null : (
            <NextStep cards={cards} fold={fold} titleId={`${prefix}-next-title`} />
          )}

          {skipFailure === null ? null : (
            <div className={styles.alert} ref={alertRef} role="alert" tabIndex={-1}>
              <p className={styles.alertTitle}>Your skip was not recorded</p>
              <p>
                {skipFailure.code === null
                  ? "The request did not reach the server."
                  : `The server answered ${skipFailure.code}.`}{" "}
                The step keeps the state the fold reports, and nothing was rewritten.
              </p>
            </div>
          )}

          <StepsList
            busyKey={busyKey}
            cards={cards}
            nextKey={nextKey}
            onReasonChange={changeReason}
            onSkip={(stepKey) => {
              void skipStep(stepKey);
            }}
            prefix={prefix}
            reasons={reasons}
          />

          {progress === null ? null : (
            <div className={styles.columns}>
              <DoneColumn progress={progress} titleId={`${prefix}-done-title`} />
              <ShownColumn
                prefix={prefix}
                progress={progress}
                titleId={`${prefix}-shown-title`}
              />
            </div>
          )}

          <PathChange
            csrfToken={csrfToken}
            journeyId={journeyId}
            onCommitted={() => {
              pathRead.retry();
            }}
            onReadRequested={pathRead.retry}
            onSessionExpired={expireSession}
            path={path}
          />

          {progress === null ? null : (
            <section aria-labelledby={`${prefix}-evidence-title`} className={styles.panel}>
              <h2 className={styles.panelTitle} id={`${prefix}-evidence-title`}>
                Evidence cited on this page
              </h2>
              {evidence.length === 0 ? (
                <p className={styles.hint}>
                  No demonstrated skill row cites a record, so there is nothing to link here.
                </p>
              ) : (
                <ul className={styles.list}>
                  {evidence.map((entry) => (
                    <li
                      className={styles.row}
                      id={evidenceAnchorId(prefix, entry.evidenceId)}
                      key={entry.evidenceId}
                    >
                      <p className={styles.rowTitle}>
                        <span className={styles.identifier}>{entry.evidenceId}</span>
                      </p>
                      <p className={styles.rowFact}>
                        Proves:{" "}
                        {entry.skillIds.map((skillId) => (
                          <span className={styles.identifier} key={skillId}>
                            {skillId}{" "}
                          </span>
                        ))}
                      </p>
                    </li>
                  ))}
                </ul>
              )}
            </section>
          )}

          <section aria-labelledby={`${prefix}-fold-title`} className={styles.panel}>
            <h2 className={styles.panelTitle} id={`${prefix}-fold-title`}>
              How these two documents were read
            </h2>
            <p className={styles.body}>
              The step states are the recorded progress fold of path version {path.version}; the
              figures and skill rows beside them are the separate US-14 report. They are published as
              two documents and are shown as two: no member of either holds both a step state and a
              skill state, so a completed step cannot be read as a demonstrated skill.
            </p>
            <dl className={styles.facts}>
              <div className={styles.fact}>
                <dt className={styles.factTerm}>Path version</dt>
                <dd className={styles.factValue}>{path.version}</dd>
              </div>
              <div className={styles.fact}>
                <dt className={styles.factTerm}>Goal version</dt>
                <dd className={styles.factValue}>{path.goal_version}</dd>
              </div>
              <div className={styles.fact}>
                <dt className={styles.factTerm}>Reviewed graph version</dt>
                <dd className={styles.factValue}>{path.graph_version}</dd>
              </div>
              <div className={styles.fact}>
                <dt className={styles.factTerm}>Skill profile version</dt>
                <dd className={styles.factValue}>{path.profile_version}</dd>
              </div>
              <div className={styles.fact}>
                <dt className={styles.factTerm}>Path policy version</dt>
                <dd className={styles.factValue}>{path.policy_version}</dd>
              </div>
              {fold === null ? null : (
                <div className={styles.fact}>
                  <dt className={styles.factTerm}>Progress journal head</dt>
                  <dd className={styles.factValue}>{fold.watermark}</dd>
                </div>
              )}
            </dl>
            <p className={styles.hint}>
              Skills this report does not total — familiar and practising — keep their own rows above.
              The page states no percentage, no score and no claim about hiring or mastery.
            </p>
          </section>
        </>
      ) : null}
    </section>
  );
}
