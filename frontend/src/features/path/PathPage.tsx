/**
 * The path and progress page: what to work on next and why, what is done, and the two things that
 * must never be confused — the *step's* state and the *skill's* evidence.
 *
 * **Everything shown is read from the server.** The page reads the journey's current path version and
 * the progress route's two documents, then renders them: the ordered steps with their kind,
 * prerequisites and recorded state, the fold's next step with its own reason, the US-14 metrics, and
 * one row per stored skill state with the evidence a `demonstrated` row rests on. It derives no
 * percentage, no average, no score and no mastery claim; the only things it computes are labels,
 * groups and joins by step key.
 *
 * **A step state is never a skill state (D-29).** The two are rendered in two separate places and
 * never translated into one another. The steps' state column is headed as the step's own state, and a
 * `done` step says so beside the note that its completion rule is not a skill state. The skills table
 * is headed as the skill's state and reports the stored IDD §5.2 state of each skill, so a `done`
 * step and a `practising` skill can be true at the same time and read differently. Nothing on the page
 * turns a completed step into evidence, and the page says so in one line.
 *
 * **`needs_review` keeps its own row and its own total.** It is not demonstrated, and it is not folded
 * into `not_assessed`: the state the stored fold recorded is what the row reports, with the note that
 * IDD §5.2 produces it from disagreement rather than from strength.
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
  STEP_KIND_LABELS,
  STEP_KIND_NOTES,
  STEP_STATE_LABELS,
  STEP_STATE_NOTES,
  canSkipStep,
  citedEvidence,
  evidenceAnchorId,
  nextStepKey,
  nextStepReason,
  skillGroups,
  skipReasonFor,
  stepRows,
} from "./pathView";
import type { StepRow } from "./pathView";
import { skipPathStep } from "./skipStep";
import { PathChange } from "./PathChange";
import { usePathRead, useProgressRead } from "./usePathState";
import styles from "./PathPage.module.css";

/** Address of the goal page, which the not-covered state offers. */
const GOAL_PATH = "/app/journey";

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

/** Props of the scroll container a table sits in. */
type TableScrollProps = {
  /** Accessible name of the container, so the scroll box is announced rather than unnamed. */
  readonly label: string;
  /** The table the box scrolls. */
  readonly children: JSX.Element;
};

/**
 * Wraps one table in the box that scrolls it instead of widening the document.
 *
 * A table of prose columns is the one element on this page that can be wider than a phone screen. The
 * box is a named, focusable group: a keyboard user can focus it and scroll it with the arrow keys, so
 * no column is reachable only by touch. Nothing here hides content: the table keeps its own minimum
 * inline size and the box scrolls it.
 * @param props Accessible name of the box and the table inside it.
 * @returns The focusable scroll container.
 */
function TableScroll({ label, children }: TableScrollProps): JSX.Element {
  return (
    <div aria-label={label} className={styles.tableScroll} role="group" tabIndex={0}>
      {children}
    </div>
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
 * Each figure is its own row with a real row header, so nothing is summed into one "how am I doing"
 * number. The minutes are the approved plan's own estimate of the activities that carry a recorded
 * completion, and the note beside them says that; the activities are "of what was planned", so work
 * from an earlier plan version can neither exceed the plan nor stand in for it.
 * @param props The report and the heading identifier.
 * @returns The column region with its own table.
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
      <TableScroll label="Recorded learning time, completed activities and attempts">
        <table className={styles.table}>
          <caption className={styles.caption}>
            Recorded learning time, completed activities and attempts, at journal head{" "}
            {progress.progress_report.watermark}.
          </caption>
          <thead>
            <tr>
              <th className={styles.rowHeader} scope="col">
                Metric
              </th>
              <th scope="col">Recorded</th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <th className={styles.rowHeader} scope="row">
                Learning time
              </th>
              <td>
                {learned} of {planned} estimated minutes. The plan's own estimate for the activities
                that carry a completion, not a stopwatch.
              </td>
            </tr>
            <tr>
              <th className={styles.rowHeader} scope="row">
                Activities completed
              </th>
              <td>
                {counts.completed_activities} of {counts.planned_activities} planned activities.
              </td>
            </tr>
            <tr>
              <th className={styles.rowHeader} scope="row">
                Attempts
              </th>
              <td>{counts.attempts} recorded attempts, whatever became of them.</td>
            </tr>
            <tr>
              <th className={styles.rowHeader} scope="row">
                Accepted judgements
              </th>
              <td>
                {counts.accepted_evaluations} judgements that decided something about your work.
              </td>
            </tr>
          </tbody>
        </table>
      </TableScroll>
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
 * only; an empty report states its emptiness instead of an empty table.
 * @param props The report, the anchor prefix and the heading identifier.
 * @returns The column region with its totals and its skill table.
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
        <TableScroll label="Stored skill states of this journey">
          <table className={styles.table}>
            <caption className={styles.caption}>
              Stored skill states of this journey, at journal head {report.watermark}.
            </caption>
            <thead>
              <tr>
                <th className={styles.rowHeader} scope="col">
                  Skill
                </th>
                <th scope="col">Skill state</th>
                <th scope="col">Evidence that proved it</th>
              </tr>
            </thead>
            <tbody>
              {groups.map((group) => (
                <tr key={group.state}>
                  <th className={styles.rowHeader} scope="row">
                    {group.label}: {group.rows.length}{" "}
                    {group.rows.length === 1 ? "skill" : "skills"}
                  </th>
                  <td>
                    {group.note}
                    <ul className={styles.inlineList}>
                      {group.rows.map((row) => (
                        <li key={`${row.skill_id}:${String(row.watermark)}`}>
                          <span className={styles.identifier}>{row.skill_id}</span>
                        </li>
                      ))}
                    </ul>
                  </td>
                  <td>
                    {group.state === "demonstrated" ? (
                      <ul className={styles.inlineList}>
                        {group.rows.flatMap((row) =>
                          row.evidence_ids.length === 0
                            ? [
                                <li key={`${row.skill_id}:none`} className={styles.hint}>
                                  {row.skill_id} is reported demonstrated but names no record, so
                                  this page shows no link rather than one it cannot resolve.
                                </li>,
                              ]
                            : row.evidence_ids.map((evidenceId) => (
                                <li key={`${row.skill_id}:${evidenceId}`}>
                                  <a
                                    className={styles.link}
                                    href={`#${evidenceAnchorId(prefix, evidenceId)}`}
                                  >
                                    {evidenceId}
                                  </a>
                                </li>
                              )),
                        )}
                      </ul>
                    ) : (
                      <span className={styles.hint}>
                        No evidence record supports this state, so none is shown.
                      </span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </TableScroll>
      )}
    </section>
  );
}

/** Props of one step row. */
type StepRowViewProps = {
  /** The step joined with the fold's entry for it. */
  readonly row: StepRow;
  /** Whether the fold names this step as the next one. */
  readonly isNext: boolean;
  /** Whether this step may be skipped from the page. */
  readonly skippable: boolean;
  /** The reason the learner has typed for this step, or an empty string. */
  readonly reason: string;
  /** Whether a skip is being recorded for this step. */
  readonly busy: boolean;
  /** Identifier prefix of the page instance, used for the reason control's label. */
  readonly prefix: string;
  /** Records one change to the typed reason. */
  readonly onReasonChange: (stepKey: string, reason: string) => void;
  /** Records the skip for this step. */
  readonly onSkip: (stepKey: string) => void;
};

/**
 * Renders one step: its position and key, kind, prerequisites, its own state and its next action.
 *
 * The state column is headed as the step's own state on the table, and the cell repeats that a
 * completion is not a skill state, so the same word cannot be read as one. A fold that reports no
 * entry for the step says so instead of showing `not started`, because an absence is not a state.
 * @param props The row, the next-step flag, the skip controls and the callbacks.
 * @returns The table row.
 */
function StepRowView({
  row,
  isNext,
  skippable,
  reason,
  busy,
  prefix,
  onReasonChange,
  onSkip,
}: StepRowViewProps): JSX.Element {
  const state = row.progress === null ? null : row.progress.state;
  const stateReason = row.progress === null ? null : row.progress.reason;
  const rationaleId = `${prefix}-rationale-${encodeURIComponent(row.step.step_key)}`;
  return (
    <tr>
      <th className={styles.rowHeader} scope="row">
        {row.position}. <span className={styles.identifier}>{row.step.step_key}</span>
        {isNext ? <span className={styles.nextBadge}>Next step</span> : null}
      </th>
      <td>
        <span className={styles.kind}>{STEP_KIND_LABELS[row.step.kind]}</span>{" "}
        {STEP_KIND_NOTES[row.step.kind]}
      </td>
      <td>
        {row.step.prerequisite_step_keys.length === 0 ? (
          "The first step of this path; nothing comes before it."
        ) : (
          <ul className={styles.inlineList}>
            {row.step.prerequisite_step_keys.map((key) => (
              <li key={key}>
                <span className={styles.identifier}>{key}</span>
              </li>
            ))}
          </ul>
        )}
      </td>
      <td>
        {state === null ? (
          "The fold reports no state for this step, so this page shows none rather than assuming one."
        ) : (
          <>
            <span className={styles.badge}>{STEP_STATE_LABELS[state]}</span>{" "}
            {STEP_STATE_NOTES[state]}
            {stateReason === null ? null : <span className={styles.stateReason}>{stateReason}</span>}
          </>
        )}
      </td>
      <td>
        {row.step.kind === "validate" ? (
          <p className={styles.actionNote}>
            A validation is answered through the assessment step: an accepted, unassisted judgement
            is what confirms a self-reported skill.{" "}
            <Link className={styles.link} to={ASSESSMENT_PATH}>
              Open the assessment step
            </Link>
          </p>
        ) : null}
        {skippable ? (
          <div className={styles.skipForm}>
            <label className={styles.label} htmlFor={`${prefix}-reason-${row.step.step_key}`}>
              Why are you skipping {row.step.step_key}? You can leave this empty.
            </label>
            <textarea
              aria-describedby={rationaleId}
              className={styles.textarea}
              id={`${prefix}-reason-${row.step.step_key}`}
              onChange={(event) => {
                onReasonChange(row.step.step_key, event.target.value);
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
                onSkip(row.step.step_key);
              }}
              type="button"
            >
              Skip this validation step
            </button>
          </div>
        ) : (
          <span className={styles.hint}>
            {row.step.kind === "validate"
              ? "This step is already recorded, so nothing is left to skip."
              : "Only a validation step can be skipped from this page."}
          </span>
        )}
      </td>
    </tr>
  );
}

/** Props of the path table. */
type StepsTableProps = {
  /** Every step of the path, in its deterministic order. */
  readonly rows: readonly StepRow[];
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
 * Renders the path's ordered steps, one row each, in the order the path published them.
 *
 * The page never re-sorts: the order is the deterministic topological order the server derived, and
 * the prerequisites are the keys it published, so a reader can check the order against them.
 * @param props The rows, the next step key and the skip controls.
 * @returns The labelled steps region with its table.
 */
function StepsTable({
  rows,
  nextKey,
  reasons,
  busyKey,
  prefix,
  onReasonChange,
  onSkip,
}: StepsTableProps): JSX.Element {
  return (
    <section aria-labelledby={`${prefix}-steps-title`} className={styles.panel}>
      <h2 className={styles.panelTitle} id={`${prefix}-steps-title`}>
        The steps of this path
      </h2>
      <p className={styles.body}>
        One row per step, in the order the server derived from the reviewed prerequisites. The state
        column reports the step's own state: what finished it depends on the kind of work it asks for,
        and no step state promotes the skill the step teaches.
      </p>
      <TableScroll label="The ordered steps of this path">
        <table className={`${styles.table} ${styles.wideTable}`}>
          <caption className={styles.caption}>
            The ordered steps of this path version, with their kind, prerequisites and recorded step
            state.
          </caption>
          <thead>
            <tr>
              <th className={styles.rowHeader} scope="col">
                Step
              </th>
              <th scope="col">Kind of work</th>
              <th scope="col">Prerequisites</th>
              <th scope="col">This step's state (never the skill's)</th>
              <th scope="col">Your action</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <StepRowView
                busy={busyKey === row.step.step_key}
                isNext={nextKey === row.step.step_key}
                key={row.step.step_key}
                onReasonChange={onReasonChange}
                onSkip={onSkip}
                prefix={prefix}
                reason={reasons[row.step.step_key] ?? ""}
                row={row}
                skippable={canSkipStep(row)}
              />
            ))}
          </tbody>
        </table>
      </TableScroll>
    </section>
  );
}

/** Props of the next-step summary. */
type NextStepProps = {
  /** The fold, which names the next step and states why. */
  readonly fold: ProgressCheck;
  /** Every step of the path, so the named step can be described rather than only keyed. */
  readonly rows: readonly StepRow[];
  /** Heading identifier of the region. */
  readonly titleId: string;
};

/**
 * Renders the fold's next step with the reason the fold itself gave.
 *
 * A fold that names no step is an answer, and its own reason says what remains — the blocked and
 * skipped steps it names. The page does not compute a next step, rank the remaining ones or call any
 * of them complete.
 * @param props The fold, the path's rows and the heading identifier.
 * @returns The next-step region.
 */
function NextStep({ fold, rows, titleId }: NextStepProps): JSX.Element {
  const key = nextStepKey(fold);
  const reason = nextStepReason(fold);
  const named = key === null ? null : (rows.find((row) => row.step.step_key === key) ?? null);
  return (
    <section aria-labelledby={titleId} className={styles.next}>
      <h2 className={styles.panelTitle} id={titleId}>
        What to work on next
      </h2>
      {key === null ? (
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
            <span className={styles.identifier}>{key}</span>
            {named === null ? null : (
              <>
                {" — "}
                <span className={styles.kind}>{STEP_KIND_LABELS[named.step.kind]}</span>
              </>
            )}
          </p>
          <p className={styles.body}>
            <span className={styles.leadLabel}>Why this one: </span>
            {reason ??
              "The fold named this step and stated no reason, so this page adds none of its own."}
          </p>
        </>
      )}
    </section>
  );
}

/**
 * The path and progress page.
 * @param props The journey whose path and progress this page reads.
 * @returns The page's ordered steps, its two metric columns and its evidence register, or the state
 *   that stands in for them.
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
  const rows = path === null ? [] : stepRows(path, fold);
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
                <Link className={styles.link} to="/app/journey/plan">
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
            <NextStep fold={fold} rows={rows} titleId={`${prefix}-next-title`} />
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

          <StepsTable
            busyKey={busyKey}
            nextKey={nextKey}
            onReasonChange={changeReason}
            onSkip={(stepKey) => {
              void skipStep(stepKey);
            }}
            prefix={prefix}
            reasons={reasons}
            rows={rows}
          />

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
