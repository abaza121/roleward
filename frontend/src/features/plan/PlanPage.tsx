/**
 * The plan page: the week a journey's plan version starts with, the weekly budget it committed, the
 * objectives it leaves uncovered, the approval decision, the eight-section curriculum, the identity
 * of the version being read and the version history of its lineage.
 *
 * **Everything shown is read from the server.** The page opens the account's journey, its plan
 * versions and the exact document of the version the learner is reading, and it renders those
 * documents — the summary's minutes and counts, the plan's own weekly table through the sanitised
 * Markdown pipeline, the uncovered objectives with the reason the plan recorded, the roadmap's own
 * narrative and the eight sections as committed text. It recalcs no figure, fills in no reason and
 * never renders a plan it did not read.
 *
 * **The decision sits above the secondary views.** The learner meets the commitment the plan
 * declared and the objectives it does not cover before the approval, and finds the curriculum, the
 * version's identity and the version history after it. A reorder changes where a region sits, never
 * what it says: every region keeps its own heading, its accessible name and its own controls.
 *
 * **Each state distinct.** The journey read, the plan collection and the version read each resolve
 * to loading, failed, absent, empty or ready, and every one of them is rendered as itself: a polite
 * status while a read is pending, an alert with a retry when it failed, and a labelled empty region
 * when there is nothing filed. No state is inferred from a truthy value.
 *
 * **The two writes are the learner's, and neither is automatic.** Approving states the version on
 * screen. Generating states the journey version this page read, is offered only while the journey
 * holds no plan version, and commits whatever draft the server files. A `STALE_VERSION` answer to
 * either write shows both versions, keeps the page and offers reading the stored state again as a
 * separate action. Nothing is reloaded, re-read or re-submitted over the learner's head.
 *
 * The page is mounted on its route by the navigation card (W.09), so it holds no link of its own
 * and needs no router context to render.
 */
import { Fragment, useCallback, useEffect, useId, useRef, useState } from "react";
import type { JSX } from "react";
import type { PlanVersionSummary } from "../../api/plans";
import { EmptyState } from "../../components/EmptyState";
import { LoadingState } from "../../components/LoadingState";
import { useSession } from "../auth/sessionContext";
import { PlanApproval } from "./PlanApproval";
import { PlanBudget } from "./PlanBudget";
import { PlanGeneration } from "./PlanGeneration";
import { PlanGenerationReceiptPanel } from "./PlanGenerationReceipt";
import { PlanSections } from "./PlanSections";
import { PlanWeekPanel } from "./PlanWeekPanel";
import { defaultChoice } from "./planDocument";
import type { PlanVersionChoice } from "./planDocument";
import { APPROVAL_STATE_LABELS } from "./planLabels";
import type { FailureInfo } from "./planFailure";
import { usePlanApproval } from "./usePlanApproval";
import { usePlanDraft } from "./usePlanDraft";
import { usePlanGeneration } from "./usePlanGeneration";
import styles from "./PlanPage.module.css";

/** Sentence shown when a failed read offers a retry. */
const RETRY_LABEL = "Try again";

/**
 * Writes the one sentence an explicit reload after a refusal announces.
 *
 * The sentence compares the version the refused request asserted with the version the fresh
 * collection makes the page display, so it states what actually changed instead of asserting that
 * a newer version exists.
 * @param assertedVersion Version the refused request asserted, or null when none was known.
 * @param versions The summaries the reload returned, or null when the re-read failed.
 * @returns The announcement, which names no figure the read did not report.
 */
function reloadNotice(
  assertedVersion: number | null,
  versions: readonly PlanVersionSummary[] | null,
): string {
  if (versions === null) {
    return (
      "The stored versions could not be read again. Nothing was approved, and your acknowledgement " +
      "is unchanged."
    );
  }
  const next = defaultChoice(versions);
  if (next === null) {
    return (
      "The server now reports no plan version for this journey. Nothing was approved, and your " +
      "acknowledgement is unchanged."
    );
  }
  if (assertedVersion !== null && next.version === assertedVersion) {
    return (
      `The server still holds version ${String(next.version)} for this journey, and this page read ` +
      "it again. Nothing was approved, and your acknowledgement is unchanged."
    );
  }
  return (
    `Version ${String(next.version)} is now displayed, read from the server. Nothing was approved, ` +
    "and your acknowledgement is unchanged."
  );
}

/**
 * Writes the one sentence an explicit journey reload after a stale generation announces.
 *
 * The sentence compares the journey version the refused request asserted with the version the fresh
 * journey read reports, so it states what changed instead of asserting that a newer version exists.
 * @param assertedVersion Journey version the refused request asserted, or null when none was known.
 * @param currentVersion Journey version the reload returned, or null when the re-read failed.
 * @returns The announcement, which names no figure the read did not report.
 */
function journeyReloadNotice(
  assertedVersion: number | null,
  currentVersion: number | null,
): string {
  if (currentVersion === null) {
    return (
      "The journey could not be read again, so no version is displayed. Nothing was generated."
    );
  }
  if (assertedVersion !== null && currentVersion === assertedVersion) {
    return (
      `The server still reports journey version ${String(currentVersion)}, and this page read it ` +
      "again. Nothing was generated."
    );
  }
  return (
    `Journey version ${String(currentVersion)} is now displayed, read from the server. Nothing was ` +
    "generated."
  );
}

/** Props of the failed-read panel. */
type ReadFailureProps = {
  /** Heading naming the read that failed. */
  readonly title: string;
  /** What the failure reported. */
  readonly failure: FailureInfo;
  /** Repeats the read that failed. */
  readonly onRetry: () => void;
};

/**
 * Renders a failed read as an alert that takes focus.
 *
 * The panel mounts only when a read has failed, so its mount is the moment a reader needs to hear
 * it: focus moves here instead of staying on a control whose region is now missing.
 * @param props The heading, the failure and the retry action.
 * @returns The alert panel.
 */
function ReadFailure({ title, failure, onRetry }: ReadFailureProps): JSX.Element {
  const alertRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    alertRef.current?.focus();
  }, []);

  return (
    <div className={styles.failure} ref={alertRef} role="alert" tabIndex={-1}>
      <h2 className={styles.failureTitle}>{title}</h2>
      <p>{failure.message}</p>
      {failure.code === null ? null : (
        <p>
          Reported error code: <code>{failure.code}</code>
        </p>
      )}
      <div className={styles.actions}>
        <button className={styles.button} onClick={onRetry} type="button">
          {RETRY_LABEL}
        </button>
      </div>
    </div>
  );
}

/** Props of the version selector. */
type PlanVersionsProps = {
  /** Every version the collection published, in the server's order. */
  readonly versions: readonly PlanVersionSummary[];
  /** The version the page is displaying. */
  readonly choice: PlanVersionChoice;
  /** Opens one version. */
  readonly onSelect: (choice: PlanVersionChoice) => void;
};

/**
 * Renders one labelled radio per plan version, which is what changes the displayed document.
 *
 * The group is a fieldset with a legend, so arrow keys move between the options natively and a
 * screen reader names the group as well as each option. Only one option is checked, because the
 * page displays one version at a time.
 * @param props The versions, the displayed one and the selection action.
 * @returns The labelled group of options.
 */
function PlanVersions({ versions, choice, onSelect }: PlanVersionsProps): JSX.Element {
  const headingId = useId();
  const legendId = useId();

  return (
    <section className={styles.section} aria-labelledby={headingId}>
      <h2 className={styles.sectionTitle} id={headingId}>
        Plan versions
      </h2>
      <p className={styles.note}>
        This journey holds the versions below. The page displays the one that is checked: the
        newest draft first, because a draft is the version an approval applies to.
      </p>
      <fieldset className={styles.group}>
        <legend className={styles.legend} id={legendId}>
          Choose the version to read
        </legend>
        {versions.map((entry) => {
          const identifier = `${legendId}-${entry.plan_id}-${String(entry.version)}`;
          const checked =
            entry.plan_id === choice.planId && entry.version === choice.version;
          return (
            <div className={styles.option} key={`${entry.plan_id}@${String(entry.version)}`}>
              <input
                checked={checked}
                id={identifier}
                name={legendId}
                onChange={() => {
                  onSelect({ planId: entry.plan_id, version: entry.version });
                }}
                type="radio"
              />
              <label className={styles.optionLabel} htmlFor={identifier}>
                Version {entry.version} — {APPROVAL_STATE_LABELS[entry.approval_state]}
              </label>
            </div>
          );
        })}
      </fieldset>
    </section>
  );
}

/** Props of the draft identity region. */
type DraftIdentityProps = {
  /** The displayed version's summary. */
  readonly summary: PlanVersionSummary;
};

/**
 * Renders what one version is and which inputs it froze, without restating its figures.
 *
 * The plan identifier, the version and the approval state say which record is on screen; the
 * frozen input versions say what the plan was generated against, which is what a moved input
 * refusal refers to. Minutes and counts belong to the weekly budget region and are not repeated.
 * @param props The displayed summary.
 * @returns The identity region.
 */
function DraftIdentity({ summary }: DraftIdentityProps): JSX.Element {
  const headingId = useId();

  return (
    <section className={styles.section} aria-labelledby={headingId}>
      <h2 className={styles.sectionTitle} id={headingId}>
        The draft you are reading
      </h2>
      <dl className={styles.figures}>
        <dt>Plan</dt>
        <dd>
          <code>{summary.plan_id}</code>
        </dd>
        <dt>Version</dt>
        <dd>{summary.version}</dd>
        <dt>Approval state</dt>
        <dd>{APPROVAL_STATE_LABELS[summary.approval_state]}</dd>
        {summary.input_versions.map((input) => (
          <Fragment key={input.kind}>
            <dt>{input.kind} version</dt>
            <dd>{input.version}</dd>
          </Fragment>
        ))}
      </dl>
    </section>
  );
}

/** Props of the uncovered-objectives region. */
type UncoveredObjectivesProps = {
  /** The displayed version's summary. */
  readonly summary: PlanVersionSummary;
};

/**
 * Renders every objective the plan recorded as uncovered, with the reason it recorded.
 *
 * The list is never collapsed and never abbreviated: an incomplete plan is shown as incomplete,
 * and its reasons are the plan's own words rather than this page's summary of them.
 * @param props The displayed summary.
 * @returns The uncovered-objectives region.
 */
function UncoveredObjectives({ summary }: UncoveredObjectivesProps): JSX.Element {
  const headingId = useId();
  const uncovered = summary.uncovered_objectives;

  return (
    <section className={styles.section} aria-labelledby={headingId}>
      <h2 className={styles.sectionTitle} id={headingId}>
        Objectives this plan does not cover
      </h2>
      {uncovered.length === 0 ? (
        <p className={styles.note}>
          The plan record declares no uncovered objective for this version.
        </p>
      ) : (
        <>
          <p className={styles.note}>
            The plan records the objectives below as not covered by any scheduled activity, each
            with the reason it recorded. Every one is listed here; none is hidden or shortened.
          </p>
          <ol className={styles.objectives}>
            {uncovered.map((entry, index) => (
              <li className={styles.objective} key={`${entry.objective_id}-${String(index)}`}>
                <p className={styles.objectiveId}>
                  <code>{entry.objective_id}</code>
                </p>
                <p className={styles.objectiveReason}>{entry.reason}</p>
              </li>
            ))}
          </ol>
        </>
      )}
    </section>
  );
}

/**
 * Renders the plan page.
 *
 * The reads, the displayed version and the approval decision are held by two hooks; this component
 * decides which read's state to render — loading, failed, absent, empty or ready — and wires the
 * four actions a reader has: choose a version, retry a failed read, reload the stored versions
 * after a refusal, and approve the version on screen.
 * @returns The plan page, or the loading, failed or empty state that precedes it.
 */
export function PlanPage(): JSX.Element {
  const { expireSession, session } = useSession();
  const ownerId = session?.owner_id ?? null;
  const csrfToken = session?.csrf_token ?? null;
  const draft = usePlanDraft(ownerId);
  const [notice, setNotice] = useState<string | null>(null);

  const reloadStoredVersions = useCallback((): void => {
    void draft.reloadStored();
  }, [draft]);

  const approval = usePlanApproval({
    journeyId: draft.journeyId,
    csrfToken,
    // The collection is re-read after a commit, so the version the page displays is the one the
    // server now holds as the active plan rather than the draft the approval superseded.
    onCommitted: reloadStoredVersions,
  });

  const reloadGeneratedDraft = useCallback((): void => {
    // The receipt named the draft; the collection is re-read so the page opens the version the
    // server now holds instead of the empty collection it read before the commit.
    void draft.reloadStored();
  }, [draft]);

  const generation = usePlanGeneration({
    journeyId: draft.journeyId,
    csrfToken,
    onCommitted: reloadGeneratedDraft,
  });

  const titleId = useId();

  // A read that ended the session is reported to the shell, which owns the redirect.
  const sessionExpired = draft.sessionExpired || approval.sessionExpired || generation.sessionExpired;
  useEffect(() => {
    if (sessionExpired) {
      expireSession();
    }
  }, [expireSession, sessionExpired]);

  /**
   * Reloads the stored versions after a refusal and reports what that read found.
   *
   * The refused request's own outcome is dismissed first, and the learner's acknowledgement is not
   * touched by this hook or by the reload: only the displayed version can change.
   */
  const reloadAfterRefusal = useCallback((): void => {
    const assertedVersion =
      approval.state.kind === "stale" ? approval.state.expectedVersion : null;
    approval.dismiss();
    setNotice(null);
    void draft.reloadStored().then((versions) => {
      setNotice(reloadNotice(assertedVersion, versions));
    });
  }, [approval, draft]);

  /**
   * Reloads the journey after a stale generation and reports what that read found.
   *
   * The refused start's own outcome is dismissed first, and nothing else is touched: the displayed
   * versions, the empty collection and the draft on screen stay exactly as they were.
   */
  const reloadAfterGenerationRefusal = useCallback((): void => {
    const assertedVersion =
      generation.state.kind === "stale" ? generation.state.expectedVersion : null;
    generation.dismiss();
    setNotice(null);
    void draft.reloadJourney().then((version) => {
      setNotice(journeyReloadNotice(assertedVersion, version));
    });
  }, [draft, generation]);

  const content = ((): JSX.Element => {
    if (draft.journey.kind === "loading") {
      return <LoadingState label="Loading your journey" />;
    }
    if (draft.journey.kind === "failed") {
      return (
        <ReadFailure
          failure={draft.journey.failure}
          onRetry={draft.retryJourneys}
          title="Your journey could not be read"
        />
      );
    }
    if (draft.journey.kind === "absent") {
      return (
        <EmptyState title="No journey yet">
          <p role="status">
            This account holds no journey, so there is no plan to read.
          </p>
          <p>
            A plan is generated from the journey&apos;s reviewed job, experience and capacity. Once
            that journey exists and a draft plan is filed, this page reads its weekly budget and
            offers the approval.
          </p>
        </EmptyState>
      );
    }
    if (draft.collection.kind === "loading") {
      return <LoadingState label="Loading the plan versions" />;
    }
    if (draft.collection.kind === "failed") {
      return (
        <ReadFailure
          failure={draft.collection.failure}
          onRetry={draft.retryCollection}
          title="The plan versions could not be read"
        />
      );
    }
    if (draft.collection.kind === "empty") {
      // A commit is being read. The collection can still answer with its pre-commit payload for one
      // round trip, so the page must not state that nothing is filed while the draft it just filed
      // loads.
      if (generation.state.kind === "committed") {
        return (
          <LoadingState
            label={`Reading the generated version ${String(generation.state.receipt.plan_version)}`}
          />
        );
      }
      return (
        <EmptyState title="No plan version is filed yet">
          <p role="status">
            The journey holds no plan version, so there is no draft to review.
          </p>
          <PlanGeneration
            enabled={
              csrfToken !== null && draft.journeyId !== null && draft.journeyVersion !== null
            }
            generation={generation}
            journeyVersion={draft.journeyVersion}
            onReloadJourney={reloadAfterGenerationRefusal}
          />
        </EmptyState>
      );
    }
    const summary = draft.summary;
    const choice = draft.choice;
    if (summary === null || choice === null) {
      // A ready collection always yields a choice; this branch keeps the page honest if it does not.
      return (
        <EmptyState title="No version could be displayed">
          <p role="status">
            The journey&apos;s plan versions could not be resolved to one version to display.
          </p>
        </EmptyState>
      );
    }
    if (draft.document.kind === "loading") {
      return (
        <LoadingState
          label={`Loading the document of version ${String(summary.version)}`}
        />
      );
    }
    if (draft.document.kind === "failed") {
      return (
        <ReadFailure
          failure={draft.document.failure}
          onRetry={draft.retryDocument}
          title="The plan document could not be read"
        />
      );
    }
    return (
      <>
        <PlanWeekPanel read={draft.document.read} summary={summary} />
        <PlanBudget read={draft.document.read} summary={summary} />
        <UncoveredObjectives summary={summary} />
        <PlanApproval
          approval={approval}
          enabled={csrfToken !== null && draft.journeyId !== null}
          onReload={reloadAfterRefusal}
          summary={summary}
        />
        <PlanSections read={draft.document.read} />
        <DraftIdentity summary={summary} />
        <PlanVersions
          choice={choice}
          onSelect={draft.selectVersion}
          versions={draft.collection.versions}
        />
      </>
    );
  })();

  return (
    <section className={styles.page} aria-labelledby={titleId}>
      <h1 className={styles.title} id={titleId}>
        Plan
      </h1>
      <p className={styles.lede}>
        The plan the server generated from your reviewed job, experience and constraints. Read the
        week it starts with, the weekly budget and the objectives it does not cover before you
        approve; the eight sections, the identity of this version and the versions of its lineage
        follow the decision.
      </p>
      <div aria-atomic="true" aria-live="polite">
        {notice === null ? null : <p className={styles.status}>{notice}</p>}
      </div>
      {generation.state.kind === "committed" ? (
        <PlanGenerationReceiptPanel receipt={generation.state.receipt} />
      ) : null}
      {content}
    </section>
  );
}
