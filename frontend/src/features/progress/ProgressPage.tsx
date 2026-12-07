/**
 * The progress dashboard: the runtime's next action, the recorded work and stored skill evidence
 * beside it, the preparation evidence for requirements, and what the published contract cannot show.
 *
 * The page reads three operations, in this order of prominence: `GET /journeys/{journey_id}/progress`
 * publishes the one recommendation the runtime selected, verbatim — title, integer minutes, objective
 * identifiers, motivating evidence and the reason — pinned to the plan identifier, plan version and
 * journal watermark it was folded at; `GET /journeys/{journey_id}/path/progress` publishes the
 * recorded activity and attempt counts, recorded and planned minutes, and one evidence-linked row per
 * stored skill state; and the readiness read publishes requirement coverage as preparation evidence.
 * The page derives no second recommendation, no percentage, no completed-and-planned fraction, no
 * score and no readiness figure, because none of those is a member any read publishes.
 *
 * **Three reads, three regions.** The recommendation is one region. The recorded work and stored
 * skill evidence are one region with two labelled sections, worded so a completed activity is never
 * read as a skill state. Requirement coverage is a separate labelled preparation-evidence region
 * with its own announced states. A failure in either secondary read never hides or rewrites the
 * recommendation, and a coverage count is never read as activity completion.
 *
 * **Provenance sits below the learner-facing facts.** The pinned plan and journal watermark that the
 * recommendation belongs to are reported after the recommendation, the recorded progress and the
 * preparation evidence, so the page leads with what the learner did and what their evidence supports.
 * The path-progress read publishes its own watermark, shown as that read's own and never folded into
 * the recommendation's watermark.
 *
 * **No next activity is not readiness.** A report whose `next_action` is null is a readable answer.
 * The page states only that the read reports no next activity for this plan version, says that the
 * payload does not explain the absence, and refuses to call the state complete, ready or mastered.
 *
 * The page takes the journey identifier and the optional plan version pin as props and uses no
 * router hook, so the route table decides where it is mounted. It reads no session state of its own
 * because both routes carry the cookie's authority.
 */
import { useEffect, useId, useRef } from "react";
import type { JSX, RefObject } from "react";
import { EmptyState } from "../../components/EmptyState";
import { LoadingState } from "../../components/LoadingState";
import type { NextActionReport } from "../../api/progress";
import { EvidenceRegister } from "./EvidenceRegister";
import { NextActionPanel } from "./NextActionPanel";
import { PreparationEvidence } from "./PreparationEvidence";
import { ProgressSummary } from "./ProgressSummary";
import { anchorPrefix, evidenceAnchorId, evidenceUses } from "./progressView";
import { useCoverageReport } from "./useCoverageReport";
import type { CoverageState } from "./useCoverageReport";
import { usePathProgressReport } from "./usePathProgressReport";
import type { PathProgressState } from "./usePathProgressReport";
import { useProgressReport } from "./useProgressReport";
import type { ProgressState } from "./useProgressReport";
import styles from "./ProgressPage.module.css";

/** Props of the progress page. */
export type ProgressPageProps = {
  /** Journey identifier the caller read from the account's own journey list, never from a form. */
  readonly journeyId: string;
  /** Exact approved plan version to report on, or null for the journey's active version. */
  readonly planVersion?: number | null;
};

/**
 * Renders the plan identifier, plan version and watermark the recommendation was folded at.
 *
 * These values are shown verbatim so a later change to the plan or to the record is visible to the
 * reader instead of silent. The section names each value; the page computes none of them and
 * explains none of them away.
 * @param props Report whose pinned identifiers are shown.
 * @returns The labelled pinned-recommendation region.
 */
function PinnedRecommendation({ report }: { readonly report: NextActionReport }): JSX.Element {
  const titleId = useId();

  return (
    <section className={styles.panel} aria-labelledby={titleId}>
      <h2 className={styles.panelTitle} id={titleId}>
        What this recommendation is pinned to
      </h2>
      <p className={styles.body}>
        The recommendation comes from one approved plan version and was folded at one journal
        watermark. Showing them makes a later change visible rather than silent, and lets this page
        state exactly which state its answer belongs to.
      </p>
      <dl className={styles.facts}>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Plan</dt>
          <dd className={styles.factValue}>
            <code>{report.plan_id}</code>
          </dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Plan version</dt>
          <dd className={styles.factValue}>{report.plan_version}</dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Journal watermark</dt>
          <dd className={styles.factValue}>{report.watermark}</dd>
        </div>
      </dl>
    </section>
  );
}

/** Props of the recorded-progress region. */
type RecordedProgressProps = {
  /** State of the path-progress read the region renders. */
  readonly state: PathProgressState;
  /** Starts one fresh path-progress read. */
  readonly onRetry: () => void;
};

/**
 * Renders exactly one state of the path-progress read.
 *
 * Every state gets a region of its own: a pending read is announced, a report renders the summary and
 * the read's own watermark, a refusal and a failure are alerts with their own headings and only a
 * retryable failure offers a control, and the documented absence is stated with a retry rather than
 * an invented zero. No branch leaves the region blank and no branch substitutes a value.
 * @param props The state and the retry action.
 * @returns The region body for that state.
 */
function RecordedProgressBody({ state, onRetry }: RecordedProgressProps): JSX.Element {
  // One branch per state, and every branch returns something visible.
  switch (state.kind) {
    case "pending":
      return <LoadingState label="Reading your recorded progress" />;
    case "ready":
      return (
        <>
          <ProgressSummary report={state.report.progress_report} />
          {/* The report carries its own watermark; it is never merged into the recommendation's. */}
          <dl className={styles.facts}>
            <div className={styles.fact}>
              <dt className={styles.factTerm}>Path progress watermark</dt>
              <dd className={styles.factValue}>{state.report.progress_report.watermark}</dd>
            </div>
          </dl>
          <p className={styles.note}>
            That watermark belongs to the path-progress read. The recommendation above was folded at
            the progress read&apos;s separate journal watermark, so this summary is not folded at it.
          </p>
        </>
      );
    case "no_path":
      // The documented 404 is an absence, stated as one and never rendered as a zero.
      return (
        <>
          <p className={styles.body} role="status">
            The path-progress read reports no stored path progress this session can read, so no
            recorded activity, minute or stored skill state is shown. An absent read is not a
            recorded zero.
          </p>
          <button className={styles.retry} onClick={onRetry} type="button">
            Read your recorded progress again
          </button>
        </>
      );
    case "refused":
      // A refusal needs a new session, so no retry control is offered for this region.
      return (
        <div className={styles.alert} role="alert">
          <h3 className={styles.alertTitle}>Your recorded progress was refused</h3>
          <p className={styles.body}>
            The server refused this session for the path-progress read, so no recorded activity,
            minute or stored skill state is shown. Sign in again to continue; nothing on this page
            has changed your journey.
          </p>
        </div>
      );
    case "failed":
      return (
        <div className={styles.alert} role="alert">
          <h3 className={styles.alertTitle}>Your recorded progress could not be read</h3>
          <p className={styles.body}>
            The server did not return a path-progress report this page can show. Nothing has been
            substituted for it: the region states the failure instead of a zero or an estimate.
          </p>
          {state.failure.code === null ? null : (
            <p className={styles.body}>
              Reported error code: <code>{state.failure.code}</code>
            </p>
          )}
          {state.failure.retryable ? (
            <button className={styles.retry} onClick={onRetry} type="button">
              Read your recorded progress again
            </button>
          ) : null}
        </div>
      );
  }
}

/**
 * Renders the recorded work and stored skill evidence as one labelled region.
 *
 * The region sits directly below the recommendation, so the reader meets what they did before the
 * provenance of the recommendation itself. It owns the read-states so a path-progress failure never
 * removes the recommendation or the preparation evidence.
 * @param props The path-progress state and its retry action.
 * @returns The labelled recorded-progress region.
 */
function RecordedProgress({ state, onRetry }: RecordedProgressProps): JSX.Element {
  const titleId = useId();

  return (
    <section className={styles.panel} aria-labelledby={titleId}>
      <h2 className={styles.panelTitle} id={titleId}>
        Recorded progress and evidence
      </h2>
      <RecordedProgressBody onRetry={onRetry} state={state} />
    </section>
  );
}

/** One expectation this dashboard cannot report, with what the page says instead. */
type LimitFact = {
  /** Name of the expectation, rendered as the list item's leading phrase. */
  readonly label: string;
  /** What the page states instead, written as one sentence. */
  readonly detail: string;
};

/** Every expectation the reads behind this page still cannot answer, stated once each. */
const LIMIT_FACTS: readonly LimitFact[] = [
  {
    label: "Rubric identifier",
    detail:
      "No read linked on this page publishes a rubric identifier, so no link here points at a rubric.",
  },
  {
    label: "Hiring probability",
    detail:
      "No read publishes a hiring probability, and this page derives none from counts, minutes, " +
      "coverage or skill states.",
  },
  {
    label: "Readiness score",
    detail:
      "The readiness read reports requirement coverage as preparation evidence. This page combines " +
      "coverage with no other value, so no readiness score appears here.",
  },
  {
    label: "Mastery claim",
    detail:
      "A stored skill state reports evidence under the evidence policy; this page never turns that " +
      "evidence into a mastery claim about the skill.",
  },
];

/**
 * Renders what the reads behind this page still cannot show, in the page's own words.
 *
 * The panel is deliberately not an alert and carries no danger styling: a missing capability is not
 * an error, and the reader is not being warned about anything. Every remaining absence is named in
 * text, so nothing here depends on colour or on a symbol. The panel also states what readiness
 * coverage is, so the coverage counts above are never read as a hiring or mastery result.
 * @returns The labelled limitation region.
 */
function ProgressLimits(): JSX.Element {
  const titleId = useId();

  return (
    <section className={styles.panel} aria-labelledby={titleId}>
      <h2 className={styles.panelTitle} id={titleId}>
        What this dashboard cannot show
      </h2>
      <p className={styles.body}>
        The path-progress read publishes recorded activity and attempt counts, recorded and planned
        minutes, and stored skill states, so this page shows them. These are the expectations its
        reads still cannot answer, named once each instead of estimated.
      </p>
      <ul className={styles.unpublishedList}>
        {LIMIT_FACTS.map((fact) => (
          <li className={styles.unpublishedItem} key={fact.label}>
            <strong>{fact.label}.</strong> {fact.detail}
          </li>
        ))}
      </ul>
      <p className={styles.body}>
        Where this page shows it, readiness coverage is preparation evidence derived from stored
        records. It is not a hiring prediction, and it is not a claim that you have mastered anything.
      </p>
    </section>
  );
}

/** Props of the report the page renders once its reads have settled. */
type ReadyDashboardProps = {
  /** The next-action report exactly as the progress route published it. */
  readonly report: NextActionReport;
  /** State of the readiness read the coverage region renders. */
  readonly coverage: CoverageState;
  /** Starts one fresh coverage read. */
  readonly coverageRetry: () => void;
  /** State of the path-progress read the recorded-progress region renders. */
  readonly pathProgress: PathProgressState;
  /** Starts one fresh path-progress read. */
  readonly pathProgressRetry: () => void;
};

/**
 * Renders the whole settled dashboard: recommendation, recorded progress, coverage, provenance,
 * register and limits.
 *
 * The order is the page's hierarchy: what to do next, what the learner did and what their evidence
 * supports, the preparation evidence for requirements, the pinned facts the recommendation belongs
 * to, the evidence register, and the limits last. The register's anchors are minted once here and
 * passed to every region, so the same evidence identifier resolves to the same entry wherever it is
 * cited. The citation set is recomputed from the two documents on every render, which keeps it a
 * restatement of what is on screen rather than a remembered copy.
 * @param props The report, both read states and both retry actions.
 * @returns The dashboard's regions, in that order.
 */
function ReadyDashboard({
  report,
  coverage,
  coverageRetry,
  pathProgress,
  pathProgressRetry,
}: ReadyDashboardProps): JSX.Element {
  const prefix = anchorPrefix(useId());
  // Coverage rows are cited only once the readiness read settled; before that only the
  // recommendation's own evidence identifiers are known.
  const items = coverage.kind === "ready" ? coverage.report.items : [];
  const uses = evidenceUses(report.next_action ?? null, items);
  const anchors = new Map(
    uses.map((use, index) => [use.evidenceId, evidenceAnchorId(prefix, index)] as const),
  );

  return (
    <>
      <NextActionPanel anchors={anchors} nextAction={report.next_action ?? null} />
      <RecordedProgress onRetry={pathProgressRetry} state={pathProgress} />
      <PreparationEvidence anchors={anchors} coverage={coverage} onRetry={coverageRetry} />
      <PinnedRecommendation report={report} />
      <EvidenceRegister prefix={prefix} uses={uses} />
      <ProgressLimits />
    </>
  );
}

/**
 * Renders the state of a failed or unreadable progress read.
 *
 * The region is an alert and takes focus, so a keyboard user reads why nothing is shown before
 * tabbing back into the page. Only this page's own sentence is rendered beside the typed code; the
 * response body's text never reaches the reader as markup.
 * @param props The failure facts and the retry control's action.
 * @returns The failure region.
 */
function FailureState({
  failure,
  alertRef,
  onRetry,
}: {
  readonly failure: Extract<ProgressState, { readonly kind: "failed" }>;
  readonly alertRef: RefObject<HTMLDivElement | null>;
  readonly onRetry: () => void;
}): JSX.Element {
  const headingId = useId();

  return (
    <div
      className={styles.alert}
      role="alert"
      aria-labelledby={headingId}
      ref={alertRef}
      tabIndex={-1}
    >
      <h2 className={styles.alertTitle} id={headingId}>
        Your progress could not be read
      </h2>
      <p className={styles.body}>
        The server did not return a next-action report this page can show. Nothing has been
        substituted for it: the page states the failure instead of an invented activity.
      </p>
      {failure.failure.code === null ? null : (
        <p className={styles.body}>
          Reported error code: <code>{failure.failure.code}</code>
        </p>
      )}
      {failure.failure.retryable ? (
        <button className={styles.retry} onClick={onRetry} type="button">
          Read your progress again
        </button>
      ) : null}
    </div>
  );
}

/**
 * Renders the state of a refused session on the progress read.
 *
 * A refusal is not a retryable read failure: the session must be established again, which this page
 * cannot do for the visitor. It is announced as an alert with no retry control, because offering
 * one would suggest a request that cannot succeed.
 * @param props The alert element's ref.
 * @returns The refused-session region.
 */
function RefusedState({
  alertRef,
}: {
  readonly alertRef: RefObject<HTMLDivElement | null>;
}): JSX.Element {
  const headingId = useId();

  return (
    <div
      className={styles.alert}
      role="alert"
      aria-labelledby={headingId}
      ref={alertRef}
      tabIndex={-1}
    >
      <h2 className={styles.alertTitle} id={headingId}>
        Your session was refused
      </h2>
      <p className={styles.body}>
        The server refused this session, so no progress was read and no recommendation is shown.
        Sign in again to continue; nothing on this page has changed your journey.
      </p>
    </div>
  );
}

/**
 * Renders the state of a journey with no reportable approved plan.
 *
 * `NOT_FOUND` says there is no approved plan version this session can report on, so there is no
 * recommendation and no coverage to show. The state says that, offers a read instead of inventing a
 * value, and deliberately does not call the absence a preparation result.
 * @param props The retry control's action.
 * @returns The no-approved-plan region.
 */
function NoPlanState({ onRetry }: { readonly onRetry: () => void }): JSX.Element {
  return (
    <EmptyState title="No approved plan to read progress from">
      <p className={styles.body} role="status">
        Progress reads the approved plan version in force. This journey has no approved plan
        version this session can read, so there is no next activity and no coverage to report.
      </p>
      <button className={styles.retry} onClick={onRetry} type="button">
        Read progress again
      </button>
      <p className={styles.none}>
        An absent plan is not a statement about your preparation, and this page reports no progress
        result for it.
      </p>
    </EmptyState>
  );
}

/** Props of the one body function the page calls. */
type PageBodyProps = {
  /** The page's own read state. */
  readonly state: ProgressState;
  /** State of the readiness read the coverage region renders. */
  readonly coverage: CoverageState;
  /** Starts one fresh coverage read. */
  readonly coverageRetry: () => void;
  /** State of the path-progress read the recorded-progress region renders. */
  readonly pathProgress: PathProgressState;
  /** Starts one fresh path-progress read. */
  readonly pathProgressRetry: () => void;
  /** Starts one fresh progress read. */
  readonly retry: () => void;
  /** Alert element that a refusal or failure moves focus to. */
  readonly alertRef: RefObject<HTMLDivElement | null>;
};

/**
 * Renders exactly one state of the page's reads.
 *
 * Every member of the state union produces a region: a pending read is announced, a report is
 * rendered in full, and a refusal, a missing plan or a failed read is stated rather than left
 * blank. No branch renders a raw error, an empty container or a substituted value.
 * @param props The state, both retry actions and the alert element's ref.
 * @returns The region for that state.
 */
function pageBody({
  state,
  coverage,
  coverageRetry,
  pathProgress,
  pathProgressRetry,
  retry,
  alertRef,
}: PageBodyProps): JSX.Element {
  // One branch per state, and every branch returns a region: no state is left to render nothing.
  switch (state.kind) {
    case "loading":
      return <LoadingState label="Reading your next activity" />;
    case "ready":
      return (
        <ReadyDashboard
          coverage={coverage}
          coverageRetry={coverageRetry}
          pathProgress={pathProgress}
          pathProgressRetry={pathProgressRetry}
          report={state.report}
        />
      );
    case "no_plan":
      return <NoPlanState onRetry={retry} />;
    case "refused":
      return <RefusedState alertRef={alertRef} />;
    case "failed":
      return <FailureState alertRef={alertRef} failure={state} onRetry={retry} />;
  }
}

/**
 * Progress dashboard: the next action, the learner's recorded progress and the preparation evidence.
 *
 * The page presents each read as it wrote it, keeps the regions separate, and states in its own words
 * what none of them publishes. It never computes a percentage, a fraction of planned activities, a
 * rank, a hiring chance, a readiness score or a mastery claim.
 * @param props Journey identifier and the optional plan version pin.
 * @returns The progress page, or the state its reads are in.
 */
export function ProgressPage({ journeyId, planVersion = null }: ProgressPageProps): JSX.Element {
  const titleId = useId();
  const alertRef = useRef<HTMLDivElement>(null);
  const { state, retry } = useProgressReport({ journeyId, planVersion });
  // Both secondary reads start only once the primary read settled on a plan-pinned report, so a
  // journey without an approved plan never spends a request to discover the same absence.
  const { state: coverage, retry: coverageRetry } = useCoverageReport({
    journeyId,
    planVersion,
    enabled: state.kind === "ready",
  });
  const { state: pathProgress, retry: pathProgressRetry } = usePathProgressReport({
    journeyId,
    enabled: state.kind === "ready",
  });

  // A refusal or a failure replaces the region the reader was in, so the alert takes focus when a
  // new state arrives. The two secondary regions announce their own states without stealing focus,
  // because they sit beside a recommendation the reader may already be working from.
  useEffect(() => {
    if (state.kind === "failed" || state.kind === "refused") {
      alertRef.current?.focus();
    }
  }, [state]);

  return (
    <section className={styles.page} aria-labelledby={titleId}>
      {/* The heading is the page's one top-level label; the lede states what the page claims. */}
      <h1 className={styles.title} id={titleId}>
        Progress
      </h1>
      <p className={styles.lede}>
        This page shows the one activity the runtime recommends next, then what you did and what
        your evidence supports as the path-progress read recorded them, then the requirement
        coverage the readiness read reports as preparation evidence. The recorded counts and minutes
        and the stored skill states are shown as separate facts, never as a percentage, a score or a
        readiness figure. The plan version and watermark the recommendation belongs to are reported
        below those facts.
      </p>
      {pageBody({
        state,
        coverage,
        coverageRetry,
        pathProgress,
        pathProgressRetry,
        retry,
        alertRef,
      })}
    </section>
  );
}
