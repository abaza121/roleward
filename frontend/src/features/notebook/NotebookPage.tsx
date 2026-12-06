import { useQuery } from "@tanstack/react-query";
import { useId, useMemo } from "react";
import type { JSX } from "react";
import { useSession } from "../auth/sessionContext";
import { privateQueryKey } from "../../api/queryKeys";
import { readNotebook } from "../../api/notebook";
import { LoadingState } from "../../components/LoadingState";
import { EmptyState } from "../../components/EmptyState";
import { AssessmentLink } from "./AssessmentLink";
import { LessonPanel } from "./LessonPanel";
import { PanelFailure } from "./PanelFailure";
import { PlanActivitiesPanel } from "./PlanActivitiesPanel";
import { SourceInspector } from "./SourceInspector";
import { SourceUpload } from "./SourceUpload";
import { SourcesPanel } from "./SourcesPanel";
import { TutorChat } from "./TutorChat";
import { citedSourceLookup } from "./citationSource";
import type { BootstrapStep, LimitedReport } from "./useNotebookBootstrap";
import { limitedReport, STEP_LABELS, useNotebookBootstrap } from "./useNotebookBootstrap";
import { useSourceInspector } from "./useSourceInspector";
import styles from "./NotebookPage.module.css";

/** Props of the notebook and tutor page. */
export type NotebookPageProps = {
  /** Journey the page studies, from the caller's authorised read. */
  readonly journeyId: string;
};

/** The sentence the page shows when no session is presented. */
const NO_SESSION =
  "No session is presented, so this page reads no recommendation, prepares no pack and starts no " +
  "conversation. Sign in and open it again.";

/** The sentence one bootstrap step is described with when the page reports its refusal. */
const FAILURE_TITLES: Readonly<Record<BootstrapStep, string>> = {
  progress: "The next action could not be read",
  activities: "The plan's activities could not be read",
  pack: "The source pack could not be prepared",
  lesson: "The lesson could not be materialised",
  session: "The study session could not be started or resumed",
};

/**
 * The notebook and tutor page: the lesson, the rubric, the persistent conversation and the one
 * place a citation's exact passage is shown.
 *
 * The page owns no lesson, rubric, turn, citation or pack status of its own. It reads the progress
 * report, the plan's scheduled activities, then the pack, lesson and session for an activity the
 * read proved assessable, keeps those documents as the server returned them, and renders each
 * region from those values. Nothing is seeded and nothing is persisted: a reload repeats the same
 * calls, and the server's own reuse and replay are what restore the lesson, the last turn and the
 * retained draft.
 *
 * **The activity is chosen from the plan's read, not from its type.** The runtime's recommendation
 * may be a reading activity, which the lesson route refuses because the plan froze no rubric for
 * it. The activities panel lists every scheduled activity with its stored type and marks the one
 * this page teaches; an assessable activity that is not already being taught can be opened, which
 * re-runs the pack, lesson and session chain for that activity and its own objective.
 *
 * The page also shares the notebook read with the sources panel and the upload flow, so the source
 * inspector's publisher, retrieval date, access state and rights come from the same record the
 * panel displays, and opening a passage never changes the panel's selection state.
 * @param props Journey identifier the page studies.
 * @returns The page, its announced states and its five labelled regions when it is ready.
 */
export function NotebookPage({ journeyId }: NotebookPageProps): JSX.Element {
  const { session } = useSession();
  const bootstrap = useNotebookBootstrap({ journeyId, session });
  const inspector = useSourceInspector({ journeyId });
  const prefix = useId();
  const titleId = `${prefix}-title`;
  const failureTitleId = `${prefix}-failure-title`;
  const limitedStateTitleId = `${prefix}-limited-state-title`;
  const outcome = bootstrap.state.kind === "ready" ? bootstrap.state.outcome : null;

  // The page, the sources panel and the upload flow read one notebook: the same key means one
  // request, and a committed selection or source invalidates it for all three.
  const notebookKey = useMemo(
    () => [...privateQueryKey(session?.owner_id ?? null), "notebook", journeyId],
    [session?.owner_id, journeyId],
  );
  const notebook = useQuery({
    queryKey: notebookKey,
    queryFn: () => readNotebook(journeyId),
    enabled: session !== null,
  });

  const sourceOf = useMemo(
    () =>
      citedSourceLookup({
        notebook: notebook.data ?? null,
        pack: outcome?.preparation ?? null,
      }),
    [notebook.data, outcome],
  );

  return (
    <section
      aria-busy={bootstrap.state.kind === "reading"}
      aria-labelledby={titleId}
      className={styles.page}
    >
      <header className={styles.header}>
        <h1 className={styles.title} id={titleId}>
          Notebook and tutor
        </h1>
        <p className={styles.lede}>
          This page shows the lesson the runtime materialised for an activity the plan scheduled and
          that carries a frozen rubric, the rubric it is judged against, and the persistent
          conversation with the tutor. Answers are provisional until the server commits them, and
          every cited passage is read from the stored index rather than from a fresh copy of the
          source.
        </p>
      </header>

      {/* Without a session no request is issued, so the page says why it is empty. */}
      {session === null ? (
        <p className={styles.notice} role="status">
          {NO_SESSION}
        </p>
      ) : null}

      {/* One announced sentence names the step the page is waiting on. */}
      {bootstrap.state.kind === "reading" ? (
        <LoadingState label={STEP_LABELS[bootstrap.state.step]} />
      ) : null}

      {/* A null recommendation is the route's own state, not a failure. */}
      {bootstrap.state.kind === "no_next_action" ? (
        <EmptyState title="No activity is recommended">
          <p>
            The progress route answered with no next action for plan{" "}
            <span className={styles.mono}>{bootstrap.state.report.plan_id}</span> at version{" "}
            {String(bootstrap.state.report.plan_version)}. Nothing in the plan is schedulable within
            the remaining time, so no pack is prepared and no lesson is invented in its place.
          </p>
          <button className={styles.button} onClick={bootstrap.restart} type="button">
            Read the next action again
          </button>
        </EmptyState>
      ) : null}

      {/* A blocked pack stops the sequence before any lesson or session is created. */}
      {bootstrap.state.kind === "pack_blocked" ? (
        <div className={styles.blocked} role="alert">
          <h2 className={styles.regionTitle}>The source pack is blocked</h2>
          <p className={styles.statusLine}>
            The runtime reported the pack for{" "}
            <span className={styles.mono}>{bootstrap.state.preparation.pack.objective_id}</span>{" "}
            blocked, so it may not carry a lesson. No lesson was materialised and no session was
            started.
          </p>
          <p className={styles.statusLine}>
            <span className={styles.factTerm}>Reasons the pack published: </span>
            {bootstrap.state.preparation.pack.reasons.length === 0
              ? "the pack published no reason"
              : bootstrap.state.preparation.pack.reasons.join(" ")}
          </p>
          <p className={styles.statusLine}>
            <span className={styles.factTerm}>Unresolved facets: </span>
            {bootstrap.state.preparation.pack.unresolved_facets.length === 0
              ? "the pack listed none"
              : bootstrap.state.preparation.pack.unresolved_facets.join(", ")}
          </p>
          <button className={styles.button} onClick={bootstrap.restart} type="button">
            Try the five steps again
          </button>
        </div>
      ) : null}

      {/* A limited pack waits for the learner's one explicit decision, with nothing yet sent. */}
      {bootstrap.state.kind === "pack_limited" ? (
        <div aria-labelledby={limitedStateTitleId} className={styles.limited} role="status">
          <h2 className={styles.regionTitle} id={limitedStateTitleId}>
            A limited pack is ready
          </h2>
          <p className={styles.statusLine}>
            The runtime reported this pack&rsquo;s status as{" "}
            <span className={styles.badge}>
              {bootstrap.state.outcome.preparation.pack.status}
            </span>
            , so a lesson from it may be delivered only with the gaps it lists. No lesson has been
            materialised, no session has been started and no exposure has been recorded.
          </p>
          <dl className={styles.facts}>
            <div className={styles.fact}>
              <dt className={styles.factTerm}>Objective</dt>
              <dd className={styles.factValue}>
                <span className={styles.mono}>
                  {bootstrap.state.outcome.preparation.pack.objective_id}
                </span>{" "}
                at version{" "}
                {String(bootstrap.state.outcome.preparation.pack.objective_version)}
              </dd>
            </div>
            <div className={styles.fact}>
              <dt className={styles.factTerm}>Pack</dt>
              <dd className={styles.factValue}>
                <span className={styles.mono}>
                  {bootstrap.state.outcome.preparation.pack.id}
                </span>{" "}
                at version{" "}
                {String(bootstrap.state.outcome.preparation.pack.version)}
              </dd>
            </div>
          </dl>
          <p className={styles.statusLine}>
            <span className={styles.factTerm}>Reasons the pack published: </span>
            {bootstrap.state.outcome.preparation.pack.reasons.length === 0
              ? "the pack published no reason"
              : bootstrap.state.outcome.preparation.pack.reasons.join(" ")}
          </p>
          <p className={styles.statusLine}>
            <span className={styles.factTerm}>Unresolved facets: </span>
            {bootstrap.state.outcome.preparation.pack.unresolved_facets.length === 0
              ? "the pack listed none"
              : bootstrap.state.outcome.preparation.pack.unresolved_facets.join(", ")}
          </p>
          {bootstrap.state.outcome.preparation.pack.explanation === null ||
          bootstrap.state.outcome.preparation.pack.explanation === undefined ? null : (
            <p className={styles.statusLine}>
              {bootstrap.state.outcome.preparation.pack.explanation}
            </p>
          )}
          <button className={styles.button} onClick={bootstrap.acceptLimitedPack} type="button">
            Continue with a limited pack
          </button>
          <p className={styles.notice}>
            Continuing materialises this pack with{" "}
            <span className={styles.mono}>accept_limited_pack: true</span> once, then starts the
            study session; the accepted lesson states the objectives it is limited for. Reloading or
            leaving this page sends no lesson request.
          </p>
        </div>
      ) : null}

      {/* A plan whose activities all lack a frozen rubric is announced; nothing is materialised. */}
      {bootstrap.state.kind === "no_assessable_activity" ? (
        <EmptyState title="No assessed activity in this plan">
          <p>
            The plan <span className={styles.mono}>{bootstrap.state.report.plan_id}</span> at version{" "}
            {String(bootstrap.state.report.plan_version)} schedules{" "}
            {bootstrap.state.activities.length}{" "}
            {bootstrap.state.activities.length === 1 ? "activity" : "activities"}, and the plan
            froze no rubric for any of them. Nothing here can be taught and judged against a
            published rubric, so no pack was prepared, no lesson was materialised and no session was
            started. This page does not invent a lesson for a reading activity.
          </p>
          <button className={styles.button} onClick={bootstrap.restart} type="button">
            Read the plan&rsquo;s activities again
          </button>
        </EmptyState>
      ) : null}

      {/* A refusal names the step that failed and keeps its typed code. */}
      {bootstrap.state.kind === "failed" ? (
        <section className={styles.region} aria-labelledby={failureTitleId}>
          <h2 className={styles.regionTitle} id={failureTitleId}>
            The notebook could not be built
          </h2>
          <PanelFailure
            failure={bootstrap.state.failure}
            onRetry={bootstrap.restart}
            retryLabel="Try the five steps again"
            title={FAILURE_TITLES[bootstrap.state.step]}
          />
        </section>
      ) : null}

      {/* The plan's own activities, with the one this page teaches and the way to open another. */}
      {session === null || bootstrap.plan === null ? null : (
        <PlanActivitiesPanel
          busy={bootstrap.state.kind === "reading"}
          onChoose={bootstrap.chooseActivity}
          plan={bootstrap.plan}
        />
      )}

      {/* Ready: the pinned lesson, the conversation, the inspector and the source regions. */}
      {session === null || outcome === null ? null : (
        <>
          <LimitedBanner report={limitedReport(outcome)} />
          <LessonPanel
            lesson={outcome.start.lesson}
            onOpenCitation={inspector.open}
            rubric={outcome.start.rubric}
            sourceOf={sourceOf}
          />
          {/* The one action into the assessment step, offered only in this ready state. */}
          <AssessmentLink journeyId={journeyId} start={outcome.start} />
          <TutorChat
            draft={outcome.start.session.draft ?? null}
            csrfToken={session.csrf_token}
            key={outcome.start.session.id}
            lastTurn={outcome.start.last_turn ?? null}
            lessonVersion={outcome.start.lesson.version}
            objectiveId={outcome.start.lesson.objective_id}
            onOpenCitation={inspector.open}
            resumed={outcome.start.resumed}
            sessionId={outcome.start.session.id}
            sourceOf={sourceOf}
          />
          <SourceInspector onClose={inspector.close} sourceOf={sourceOf} state={inspector.state} />
          <SourcesPanel
            activityId={outcome.chosen.activity_id}
            journeyId={journeyId}
            objectiveId={outcome.objectiveId}
            session={session}
          />
          <SourceUpload journeyId={journeyId} session={session} />
        </>
      )}
    </section>
  );
}

/**
 * Renders the limited-mode banner when the pack or the lesson reported a limited state.
 *
 * The banner names the status the server published and every objective it marked limited; when the
 * lesson was materialised under an explicitly accepted limited pack it says so, so the acceptance
 * is stated rather than silent. No objective identifier is invented when the lesson listed none.
 * @param props The limited report, or null when the bootstrap reported no limited signal.
 * @returns The banner, or nothing.
 */
function LimitedBanner({ report }: { readonly report: LimitedReport | null }): JSX.Element | null {
  const titleId = useId();
  if (report === null) {
    return null;
  }
  return (
    <div aria-labelledby={titleId} className={styles.limited} role="status">
      <h2 className={styles.regionTitle} id={titleId}>
        Limited mode
      </h2>
      <p className={styles.statusLine}>
        The runtime reported this lesson's pack status as{" "}
        <span className={styles.badge}>{report.status}</span>, so the lesson is delivered with the
        gaps it lists rather than with complete coverage.
      </p>
      <p className={styles.statusLine}>
        <span className={styles.factTerm}>accepted_limited_pack: </span>
        {report.accepted ? "true" : "false"}
      </p>
      <p className={styles.statusLine}>
        <span className={styles.factTerm}>limited_objective_ids: </span>
        {report.objectiveIds.length === 0
          ? "the lesson listed none"
          : report.objectiveIds.join(", ")}
      </p>
      {report.accepted ? (
        <p className={styles.statusLine}>
          The lesson was materialised with an explicit limited-pack acceptance. That acceptance is
          stated here rather than silent, and no coverage beyond the published status is claimed.
        </p>
      ) : null}
    </div>
  );
}
