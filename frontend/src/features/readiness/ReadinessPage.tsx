import { useEffect, useId, useRef } from "react";
import type { JSX, RefObject } from "react";
import { EmptyState } from "../../components/EmptyState";
import { LoadingState } from "../../components/LoadingState";
import { MarkdownView } from "../../components/MarkdownView";
import type { ReadinessReport } from "../../api/readiness";
import { EvidenceRegister } from "./EvidenceRegister";
import { NextActionPanel } from "./NextActionPanel";
import { ReadinessGroup } from "./ReadinessGroup";
import { useReadinessReport } from "./useReadinessReport";
import type { ReadinessFailure, ReadinessState } from "./useReadinessReport";
import {
  anchorPrefix,
  evidenceAnchorId,
  evidenceCitations,
  groupItemsByCoverage,
} from "./readinessView";
import styles from "./ReadinessPage.module.css";

/** Props of the readiness page. */
export type ReadinessPageProps = {
  /** Journey identifier the caller read from the account's own journey list, never from a form. */
  readonly journeyId: string;
  /** Exact approved plan version to report on, or null for the journey's active version. */
  readonly planVersion?: number | null;
};

/**
 * Renders the plan version, policy version and watermark the report was folded at.
 *
 * These values are shown verbatim so a later change to the plan or to the readiness policy is
 * visible to the reader instead of silent. The section names each value; the page computes none of
 * them and explains none of them away.
 * @param props Report whose pinned identifiers are shown.
 * @returns The labelled pinned-material region.
 */
function PinnedMaterial({ report }: { readonly report: ReadinessReport }): JSX.Element {
  const titleId = useId();

  return (
    <section className={styles.panel} aria-labelledby={titleId}>
      <h2 className={styles.panelTitle} id={titleId}>
        What this report is pinned to
      </h2>
      <p className={styles.body}>
        One approved plan version, one readiness policy version and one evidence watermark were
        read to produce this report. Showing them makes a later change visible rather than silent.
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
          <dt className={styles.factTerm}>Readiness policy version</dt>
          <dd className={styles.factValue}>
            <code>{report.policy_version}</code>
          </dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Evidence watermark</dt>
          <dd className={styles.factValue}>{report.watermark}</dd>
        </div>
      </dl>
    </section>
  );
}

/**
 * Renders the optional commentary the runtime wrote beside its counts.
 *
 * The prose goes through the sanitised Markdown path, so it is rendered as text and never as raw
 * markup. The paragraph states that the commentary carries no coverage value, which is the
 * contract's own rule: the groups below are the report's rows and cannot be changed by prose.
 * @param props Markdown commentary the report carried; never empty here.
 * @returns The labelled commentary region.
 */
function Commentary({ narration }: { readonly narration: string }): JSX.Element {
  const titleId = useId();

  return (
    <section className={styles.panel} aria-labelledby={titleId}>
      <h2 className={styles.panelTitle} id={titleId}>
        Commentary from the runtime
      </h2>
      <p className={styles.body}>
        The runtime wrote this beside its counts. It carries no coverage value and does not change
        any group below.
      </p>
      <MarkdownView markdown={narration} />
    </section>
  );
}

/**
 * Renders the whole report: pinned material, commentary, the three coverage groups, the next action
 * and the evidence register.
 *
 * The anchors of the evidence register are minted once here and passed to every row and to the
 * recommendation, so the same evidence identifier resolves to the same entry wherever it is cited.
 * Groups come from the report's own rows, in the order the read returned them.
 * @param props The report to render.
 * @returns The report's regions.
 */
function ReadyReport({ report }: { readonly report: ReadinessReport }): JSX.Element {
  const prefix = anchorPrefix(useId());
  const groups = groupItemsByCoverage(report.items);
  const citations = evidenceCitations(report);
  const anchors = new Map(
    citations.map((citation, index) => [
      citation.evidenceId,
      evidenceAnchorId(prefix, index),
    ]),
  );
  const narration = report.narration ?? null;

  return (
    <>
      <PinnedMaterial report={report} />
      {narration === null ? null : <Commentary narration={narration} />}
      <p className={styles.body}>
        The report publishes a requirement identifier for every row and not the requirement wording
        itself, so each row is named by the identifier the runtime returned. No requirement sentence
        is written here to stand in for a field the document does not carry.
      </p>
      {groups.map((group) => (
        <ReadinessGroup anchors={anchors} group={group} key={group.coverage} />
      ))}
      <NextActionPanel anchors={anchors} nextAction={report.next_action ?? null} />
      <EvidenceRegister citations={citations} prefix={prefix} />
    </>
  );
}

/**
 * Renders the state of a failed or unreadable read.
 *
 * The region is an alert and takes focus, so a keyboard user reads why the report is not shown
 * before tabbing back into the page. Only this page's own sentence is rendered beside the typed
 * code; the response body's text never reaches the reader as markup.
 * @param props What the failure reported and the retry control's action.
 * @returns The failure region.
 */
function FailureState({
  failure,
  titleId,
  alertRef,
  onRetry,
}: {
  readonly failure: ReadinessFailure;
  readonly titleId: string;
  readonly alertRef: RefObject<HTMLDivElement | null>;
  readonly onRetry: () => void;
}): JSX.Element {
  const headingId = `${titleId}-failure-title`;

  return (
    <div
      className={styles.alert}
      role="alert"
      aria-labelledby={headingId}
      ref={alertRef}
      tabIndex={-1}
    >
      <h2 className={styles.alertTitle} id={headingId}>
        The readiness report could not be read
      </h2>
      <p className={styles.body}>
        The server did not return a report this page can show. Nothing has been substituted for it:
        the page states the failure instead of a partial or invented result.
      </p>
      {failure.code === null ? null : (
        <p className={styles.body}>
          Reported error code: <code>{failure.code}</code>
        </p>
      )}
      {failure.retryable ? (
        <button className={styles.retry} onClick={onRetry} type="button">
          Read the report again
        </button>
      ) : null}
    </div>
  );
}

/**
 * Renders the state of a refused session.
 *
 * A refusal is not a retryable read failure: the session must be established again, which this page
 * cannot do for the visitor. It is announced as an alert with no retry control, because offering
 * one would suggest a request that cannot succeed.
 * @param props Heading identifier of this page instance and the alert element's ref.
 * @returns The refused-session region.
 */
function RefusedState({
  titleId,
  alertRef,
}: {
  readonly titleId: string;
  readonly alertRef: RefObject<HTMLDivElement | null>;
}): JSX.Element {
  const headingId = `${titleId}-refused-title`;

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
        The server refused this session, so no readiness report was read. Sign in again to continue;
        nothing on this page has changed your journey.
      </p>
    </div>
  );
}

/**
 * Renders the state of a journey with no reportable approved plan.
 *
 * The two server answers that lead here — `NOT_FOUND` and a report with no row — mean the same
 * thing to the reader: there is nothing to report on yet. The state says that, offers a read
 * instead of inventing a value, and deliberately does not call the absence preparation evidence.
 * @param props The retry control's action.
 * @returns The no-approved-plan region.
 */
function NoPlanState({ onRetry }: { readonly onRetry: () => void }): JSX.Element {
  return (
    <EmptyState title="No approved plan to report on">
      <p className={styles.body} role="status">
        A readiness report covers one approved plan version. This journey has no approved plan
        version this session can report on, or the plan carries no requirement row, so there is
        nothing to show yet.
      </p>
      <button className={styles.retry} onClick={onRetry} type="button">
        Read the report again
      </button>
      <p className={styles.none}>
        An unapproved or absent plan is not the same as being ready, and the page states no
        preparation result for it.
      </p>
    </EmptyState>
  );
}

/**
 * Renders exactly one state of the readiness read.
 *
 * Every member of the state union produces a region: a pending read is announced, a report is
 * rendered in full, and a refusal, a missing plan or a failed read is stated rather than left
 * blank. No branch renders a raw error, an empty container or a substituted value.
 * @param props State to render, the retry action and the alert element's ref.
 * @returns The region for that state.
 */
function pageBody({
  state,
  titleId,
  alertRef,
  retry,
}: {
  readonly state: ReadinessState;
  readonly titleId: string;
  readonly alertRef: RefObject<HTMLDivElement | null>;
  readonly retry: () => void;
}): JSX.Element {
  // One branch per state, and every branch returns a region: no state is left to render nothing.
  switch (state.kind) {
    case "loading":
      return <LoadingState label="Reading the readiness report" />;
    case "ready":
      return <ReadyReport report={state.report} />;
    case "no_plan":
      return <NoPlanState onRetry={retry} />;
    case "refused":
      return <RefusedState titleId={titleId} alertRef={alertRef} />;
    case "failed":
      return (
        <FailureState
          failure={state.failure}
          titleId={titleId}
          alertRef={alertRef}
          onRetry={retry}
        />
      );
  }
}

/**
 * Readiness page: one approved plan version's preparation evidence, without a score.
 *
 * The page reads the one readiness report the caller may see and presents it as the report wrote
 * it: three labelled coverage groups with their row counts, each row's priority, coverage, evidence
 * and objective identifiers and the runtime's own reason, the one next action, and the identifiers
 * the report is pinned to. It never computes a ratio, a percentage, a rank, a hiring chance or a
 * readiness verdict, and it states in its own words that readiness here is preparation evidence
 * derived from stored records rather than a prediction or a mastery claim.
 *
 * The page takes the journey identifier as a prop and uses no router hook, so the route table
 * decides where it is mounted; it reads no session state of its own because the readiness route
 * carries the cookie's authority.
 * @param props Journey identifier and the optional plan version pin.
 * @returns The readiness page, or the state its read is in.
 */
export function ReadinessPage({ journeyId, planVersion = null }: ReadinessPageProps): JSX.Element {
  const titleId = useId();
  const { state, retry } = useReadinessReport({ journeyId, planVersion });
  const alertRef = useRef<HTMLDivElement>(null);

  // A refusal or a failure replaces the region the reader was in, so the alert takes focus when a
  // new state object arrives. The read is not repeated here: only the page's own control retries.
  useEffect(() => {
    if (state.kind === "failed" || state.kind === "refused") {
      alertRef.current?.focus();
    }
  }, [state]);

  return (
    <section className={styles.page} aria-labelledby={titleId}>
      {/* The heading is the page's one top-level label; the lede states what the page claims. */}
      <h1 className={styles.title} id={titleId}>
        Readiness
      </h1>
      <p className={styles.lede}>
        This page reports preparation evidence derived from records this journey stores. It is not a
        hiring prediction and it is not a claim that you have mastered anything; the coverage states
        below are the readiness runtime&rsquo;s own comparison of stored evidence with the
        requirements of one approved plan version.
      </p>
      {pageBody({ state, titleId, alertRef, retry })}
    </section>
  );
}
