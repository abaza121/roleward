/**
 * The progress dashboard: the runtime's next action, the preparation evidence beside it, and what
 * the published contract cannot show.
 *
 * The page reads one operation — `GET /journeys/{journey_id}/progress` — and renders the one
 * recommendation the runtime selected, verbatim: title, integer minutes, objective identifiers,
 * motivating evidence and the reason, all pinned to the plan identifier, plan version and journal
 * watermark the report was folded at. It derives no second recommendation, no percentage, no
 * completed-activity count, no attempt count and no score, because neither this read nor the
 * readiness read publishes those facts.
 *
 * **Two reads, two regions.** The recommendation is one region. Requirement coverage, when the
 * readiness read reports it, is a separate labelled preparation-evidence region with its own
 * announced states, so a readiness failure never hides or rewrites the recommendation, and a
 * coverage count is never read as activity completion.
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
import { UnpublishedStatePanel } from "./UnpublishedStatePanel";
import { anchorPrefix, evidenceAnchorId, evidenceUses } from "./progressView";
import { useCoverageReport } from "./useCoverageReport";
import type { CoverageState } from "./useCoverageReport";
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

/** Props of the report the page renders once its reads have settled. */
type ReadyDashboardProps = {
  /** The next-action report exactly as the progress route published it. */
  readonly report: NextActionReport;
  /** State of the readiness read the coverage region renders. */
  readonly coverage: CoverageState;
  /** Starts one fresh coverage read. */
  readonly coverageRetry: () => void;
};

/**
 * Renders the whole settled dashboard: recommendation, pinned facts, coverage, register and limits.
 *
 * The register's anchors are minted once here and passed to every region, so the same evidence
 * identifier resolves to the same entry wherever it is cited. The citation set is recomputed from
 * the two documents on every render, which keeps it a restatement of what is on screen rather than
 * a remembered copy.
 * @param props The report, the coverage state and the coverage retry action.
 * @returns The dashboard's regions.
 */
function ReadyDashboard({
  report,
  coverage,
  coverageRetry,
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
      <PinnedRecommendation report={report} />
      <PreparationEvidence anchors={anchors} coverage={coverage} onRetry={coverageRetry} />
      <EvidenceRegister prefix={prefix} uses={uses} />
      <UnpublishedStatePanel />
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
 * Progress dashboard: one runtime recommendation and the preparation evidence beside it.
 *
 * The page presents the progress read as it wrote it and the readiness read as it wrote it, keeps
 * the two regions separate, and states in its own words what neither document publishes. It never
 * computes a ratio, a rank, a hiring chance, a completion count or a mastery claim.
 * @param props Journey identifier and the optional plan version pin.
 * @returns The progress page, or the state its reads are in.
 */
export function ProgressPage({ journeyId, planVersion = null }: ProgressPageProps): JSX.Element {
  const titleId = useId();
  const alertRef = useRef<HTMLDivElement>(null);
  const { state, retry } = useProgressReport({ journeyId, planVersion });
  // The coverage read starts only once the primary read settled on a plan-pinned report, so a
  // journey without an approved plan never spends a second request to discover the same absence.
  const { state: coverage, retry: coverageRetry } = useCoverageReport({
    journeyId,
    planVersion,
    enabled: state.kind === "ready",
  });

  // A refusal or a failure replaces the region the reader was in, so the alert takes focus when a
  // new state arrives. The coverage region announces its own states without stealing focus, because
  // it sits beside a recommendation the reader may already be working from.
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
        This page shows the one activity the runtime recommends next, pinned to the plan version and
        watermark it was folded from, and the requirement coverage the readiness read reports as
        preparation evidence. Completion, attempts, study time and skill state are not published for
        these reads, so none of them appears here and none is estimated.
      </p>
      {pageBody({ state, coverage, coverageRetry, retry, alertRef })}
    </section>
  );
}
