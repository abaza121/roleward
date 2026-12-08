import { useQuery } from "@tanstack/react-query";
import { useCallback, useId, useMemo, useState } from "react";
import type { JSX, MouseEvent } from "react";
import { Link, useLocation, useNavigate, useSearchParams } from "react-router";
import { useSession } from "../auth/sessionContext";
import { privateQueryKey } from "../../api/queryKeys";
import { readNotebook } from "../../api/notebook";
import type { SessionStart } from "../../api/sessions";
import { LoadingState } from "../../components/LoadingState";
import { EmptyState } from "../../components/EmptyState";
import { useMediaQuery } from "../../components/useMediaQuery";
import { AssessmentLink } from "./AssessmentLink";
import { Drawer } from "./Drawer";
import { LessonCard } from "./LessonCard";
import { NotebookRail } from "./NotebookRail";
import { PanelFailure } from "./PanelFailure";
import { PlanActivitiesPanel } from "./PlanActivitiesPanel";
import { SourceInspector } from "./SourceInspector";
import { SourceUpload } from "./SourceUpload";
import { SourcesPanel } from "./SourcesPanel";
import { TutorChat } from "./TutorChat";
import { citedSourceLookup } from "./citationSource";
import { activityTypeLabel, minutesLabel } from "./notebookActivities";
import { notebookLaunchPath, parseNotebookLaunch } from "./notebookLaunch";
import type { LaunchParse } from "./notebookLaunch";
import type { BootstrapState, BootstrapStep, LimitedReport } from "./useNotebookBootstrap";
import { limitedReport, STEP_LABELS, useNotebookBootstrap } from "./useNotebookBootstrap";
import { useSourceInspector } from "./useSourceInspector";
import styles from "./NotebookPage.module.css";

/** Props of the notebook and tutor page. */
export type NotebookPageProps = {
  /** Journey the page studies, from the caller's authorised read. */
  readonly journeyId: string;
};

/**
 * The viewport below which the rail leaves the column and becomes a drawer.
 *
 * The value restates the `min-width: 60rem` breakpoint `NotebookPage.module.css` lays the third
 * column out at, because the rail is a behavioural change and cannot be expressed in CSS alone: a
 * closed rail drawer is not in the document and focus has to move into it when it opens. One value,
 * written once, so the stylesheet and the behaviour cannot disagree.
 */
export const NARROW_NOTEBOOK_QUERY = "(max-width: 59.99rem)";

/** The sentence the page shows when no session is presented. */
const NO_SESSION =
  "No session is presented, so this page reads no recommendation, prepares no pack and starts no " +
  "conversation. Sign in and open it again.";

/** The heading every defective link is refused under; each one is the same state to the learner. */
const LINK_HEADING = "This link is incomplete";

/** The sentence a link with one usable parameter is refused with, keyed by the missing name. */
const INCOMPLETE_SENTENCES: Readonly<Record<"activity" | "plan", string>> = {
  plan: "This link names an activity but no plan version, so Notebook cannot tell which approved plan it was made from.",
  activity: "This link names a plan version but no activity, so Notebook has nothing to open.",
};

/** The sentence a link with a defective value is refused with, keyed by the parameter. */
const MALFORMED_SENTENCES: Readonly<Record<"activity" | "plan", string>> = {
  activity:
    "The activity reference in this link is not in the form Notebook builds, so nothing was opened.",
  plan: "The plan version in this link is not a whole positive number, so nothing was opened.",
};

/** The heading each of the three launch refusals renders, keyed by the reason it reports. */
const REFUSAL_HEADINGS: Readonly<Record<"stale" | "missing" | "unassessable", string>> = {
  stale: "This link is out of date",
  missing: "This activity is not in your approved plan",
  unassessable: "This activity has no assessed lesson",
};

/** The sentence that stands in for a recommendation action the report cannot offer. */
const NO_RECOMMENDATION =
  "The runtime recommends nothing at this watermark, so there is no current recommendation to open.";

/** The sentence one bootstrap step is described with when the page reports its refusal. */
const FAILURE_TITLES: Readonly<Record<BootstrapStep, string>> = {
  progress: "The next action could not be read",
  activities: "The plan's activities could not be read",
  pack: "The source pack could not be prepared",
  lesson: "The lesson could not be materialised",
  session: "The study session could not be started or resumed",
};

/** The one drawer the page has open, or null when every drawer is closed. */
type OpenDrawer = "upload" | "research" | "activities" | "inspector" | "rail";

/** Which drawer is open, the control that asked for it, and the two actions that change that. */
type DrawerState = {
  /** The drawer currently in the document, or null when none is. */
  readonly open: OpenDrawer | null;
  /**
   * The control that opened the current drawer.
   *
   * Recorded at open time rather than looked up later, because a drawer returns focus to the control
   * the learner actually activated and most of these drawers have more than one opener.
   */
  readonly opener: HTMLElement | null;
  /** Opens one drawer, recording the activated control. */
  readonly show: (drawer: OpenDrawer, opener: HTMLElement | null) => void;
  /** Closes the open drawer, which returns focus to the recorded opener. */
  readonly hide: () => void;
};

/**
 * Holds which drawer is open and the control that opened it.
 * @returns The open drawer, its opener and the two actions.
 */
function useDrawerState(): DrawerState {
  const [open, setOpen] = useState<OpenDrawer | null>(null);
  const [opener, setOpener] = useState<HTMLElement | null>(null);

  const show = useCallback((drawer: OpenDrawer, element: HTMLElement | null): void => {
    setOpener(element);
    setOpen(drawer);
  }, []);

  const hide = useCallback((): void => {
    setOpen(null);
  }, []);

  return { open, opener, show, hide };
}

/**
 * The notebook and tutor page: the activity's title, task, answer action and rubric in the page
 * header, the tutor conversation as the main column with the lesson as a card in it, and one rail
 * holding the sources and the private notes panel.
 *
 * The page owns no lesson, rubric, turn, citation or pack status of its own. It reads the progress
 * report, the plan's scheduled activities, then the pack, lesson and session for an activity the
 * read proved assessable, keeps those documents as the server returned them, and renders each
 * region from those values. Nothing is seeded and nothing is persisted: a reload repeats the same
 * calls, and the server's own reuse and replay are what restore the lesson, the last turn and the
 * retained draft.
 *
 * **The ready view leads with the activity, not the page name.** The eyebrow states the planned
 * minutes and the stored activity type, the `h1` is the activity title, one line carries the
 * published deliverable, and the assessment action and the whole rubric follow immediately, so the
 * criteria are readable before anything is submitted. The lesson version, objective, pack and
 * rubric identifiers sit together in one `Lesson details` disclosure, which is also where every
 * criterion identifier is named; the lesson card holds only the reading and its exercise. Every
 * other state keeps the page's own heading and copy.
 *
 * **The activity is chosen from the plan's read, not from its type.** The runtime's recommendation
 * may be a reading activity, which the lesson route refuses because the plan froze no rubric for
 * it. The activity list opens as a drawer from the lesson card's own control: it lists every
 * scheduled activity with its stored type and marks the one this page teaches, and an assessable
 * activity that is not already being taught can be opened, which re-runs the pack, lesson and
 * session chain for that activity and its own objective.
 *
 * **Three columns, one navigation system.** The shell's own navigation stays the only navigation,
 * so no destination is duplicated here and the rail is a region rather than a second menu. The
 * page's header carries the activity and its rubric, the chat column is a `main`-side region
 * holding the lesson card and the conversation, and the rail is the `complementary` landmark
 * holding `Sources` and `Your notes`. Below the breakpoint the rail becomes a drawer, so the
 * conversation keeps the whole width.
 *
 * **Four drawers, not four more columns.** Source upload, the research and selection panel, the
 * plan's activity list and the source inspector each open in a labelled dialog over the page. A
 * citation marker opens the inspector itself, so one click still reaches any validated passage from
 * the rail or from a tutor answer, and closing the drawer returns focus to the marker that opened
 * it.
 *
 * **A link may name the activity.** The address is read once, into a launch intent this page hands
 * to the bootstrap: `?activity=<stored id>&plan=<version>` opens exactly that activity, or is
 * refused with the reason it cannot be opened. The parse is the page's, not the hook's, because
 * an address with a defective query never starts a chain at all and its region is rendered from
 * the parse the page already holds. A choice in the activity drawer is a navigation here, not a
 * page-local preference: it replaces the address with the chosen activity's launch, and the same
 * parse and validation run for it.
 * @param props Journey identifier the page studies.
 * @returns The page, its announced states and its three landmarks when it is ready.
 */
export function NotebookPage({ journeyId }: NotebookPageProps): JSX.Element {
  const { session } = useSession();
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();
  const location = useLocation();
  // One parse per query string. An unrelated render hands the hook the same launch object, so a
  // re-render cannot restart the chain, while a navigation that changes the address does.
  const launchQuery = searchParams.toString();
  const launch = useMemo(() => parseNotebookLaunch(new URLSearchParams(launchQuery)), [launchQuery]);
  const bootstrap = useNotebookBootstrap({ journeyId, session, launch });
  const inspector = useSourceInspector({ journeyId });
  const drawers = useDrawerState();
  const narrow = useMediaQuery(NARROW_NOTEBOOK_QUERY);
  const prefix = useId();
  const titleId = `${prefix}-title`;
  const failureTitleId = `${prefix}-failure-title`;
  const limitedStateTitleId = `${prefix}-limited-state-title`;
  const launchTitleId = `${prefix}-launch-title`;
  const refusalTitleId = `${prefix}-refusal-title`;
  const outcome = bootstrap.state.kind === "ready" ? bootstrap.state.outcome : null;
  // A named const, so the drawer's own callback keeps the narrowing the render performed.
  const planView = bootstrap.plan;
  // A launch refusal publishes the plan read and has no outcome, so it would otherwise qualify for
  // the generic chooser opener; suppressing that leaves the refusal's own action as the one opener
  // on the screen.
  const refusalShowing = bootstrap.state.kind === "launch_unavailable";
  // The bootstrap reaches a ready state only for an activity the plan read proved assessable, so
  // the card's reading and exercise are the material the learner works from and the card opens by
  // default.
  const assessable = bootstrap.plan !== null && bootstrap.plan.chosen !== null;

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

  // The inspector's two actions are stable callbacks, so they are named here and depended on
  // directly: the hook returns a fresh model object on each render, which is not a dependency.
  const { open: openPassage, close: closePassage } = inspector;

  /**
   * Opens the source inspector drawer for one citation's own stored passage.
   * @param citation The citation whose passage the inspector reads.
   * @param opener The marker that was activated, which regains focus when the drawer closes.
   */
  const openInspector = useCallback(
    (citation: Parameters<typeof openPassage>[0], opener?: HTMLElement | null): void => {
      openPassage(citation);
      drawers.show("inspector", opener ?? focusedControl());
    },
    [drawers, openPassage],
  );

  const closeInspector = useCallback((): void => {
    closePassage();
    drawers.hide();
  }, [closePassage, drawers]);

  /**
   * Replaces the address with one activity's launch, so the parser re-validates it.
   * @param activityId Stored activity identifier the address will name.
   * @param planVersion Plan version the activities read published.
   */
  const openLaunch = useCallback(
    (activityId: string, planVersion: number): void => {
      navigate(notebookLaunchPath(activityId, planVersion), { replace: true });
    },
    [navigate],
  );

  /**
   * Removes the launch from the address and opens the ordinary Notebook entry.
   *
   * The whole query string is dropped, so a half-cleared address cannot keep an unknown parameter
   * or one of the two launch names.
   */
  const clearLaunch = useCallback((): void => {
    navigate({ pathname: location.pathname }, { replace: true });
  }, [location.pathname, navigate]);

  // A tutor answer's marker hands its citation back without the element, so the control that
  // started the read is read from the document, which is what the drawer returns focus to.
  const openTutorCitation = useCallback(
    (citation: Parameters<typeof openPassage>[0]): void => {
      openInspector(citation, focusedControl());
    },
    [openInspector],
  );

  const rail = outcome === null ? null : (
    <NotebookRail
      citations={outcome.start.lesson.citations}
      journeyId={journeyId}
      onOpenCitation={openInspector}
      onOpenResearch={(event: MouseEvent<HTMLButtonElement>) =>
        drawers.show("research", controlOf(event))
      }
      onOpenUpload={(event: MouseEvent<HTMLButtonElement>) =>
        drawers.show("upload", controlOf(event))
      }
      session={session}
      sources={notebook.data?.sources ?? null}
      sourceOf={sourceOf}
    />
  );

  return (
    <section
      aria-busy={bootstrap.state.kind === "reading"}
      aria-labelledby={titleId}
      className={styles.page}
    >
      {/* The ready state leads with the activity itself: its title, the task it asks for, the
          answer action and the rubric, in that order and above the reading. Every other state
          keeps the page's own heading and copy. */}
      {outcome === null || session === null ? (
        <header className={styles.header}>
          <h1 className={styles.title} id={titleId}>
            Notebook and tutor
          </h1>
          <p className={styles.lede}>
            This page shows the lesson the runtime materialised for an activity the plan scheduled
            and that carries a frozen rubric, the rubric it is judged against, and the persistent
            conversation with the tutor. Answers are provisional until the server commits them, and
            every cited passage is read from the stored index rather than from a fresh copy of the
            source.
          </p>
        </header>
      ) : (
        <ActivityHeader journeyId={journeyId} start={outcome.start} titleId={titleId} />
      )}

      {/* Without a session no request is issued, so the page says why it is empty. */}
      {session === null ? (
        <p className={styles.notice} role="status">
          {NO_SESSION}
        </p>
      ) : null}

      {/* A defective link is the page's own state: nothing was read, and the only action clears the
          address so the ordinary entry can be opened. */}
      {session === null || (launch.kind !== "incomplete" && launch.kind !== "malformed") ? null : (
        <LaunchLinkRegion launch={launch} onClear={clearLaunch} titleId={launchTitleId} />
      )}

      {/* A launch the reads cannot open is refused by name, with no write behind it. */}
      {session === null || bootstrap.state.kind !== "launch_unavailable" ? null : (
        <LaunchRefusalRegion
          onChooseAnother={(event) => drawers.show("activities", controlOf(event))}
          onOpenRecommendation={openLaunch}
          state={bootstrap.state}
          titleId={refusalTitleId}
        />
      )}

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

      {/* The activity list stays reachable before a lesson exists: a plan that schedules no
          assessable activity is exactly when its own list explains why, and the drawer below still
          opens for it. In the ready state the same control is on the lesson's context line. A
          launch refusal offers its own opener instead, so one drawer has one opener per screen. */}
      {session === null || bootstrap.plan === null || outcome !== null || refusalShowing ? null : (
        <div className={styles.actions}>
          <button
            className={styles.button}
            onClick={(event) => drawers.show("activities", controlOf(event))}
            type="button"
          >
            Choose a plan activity
          </button>
        </div>
      )}

      {/* The workspace: the tutor column, and the rail beside it on a wide viewport. */}
      {outcome === null || session === null ? null : (
        <div className={styles.workspace}>
          <section aria-label="Tutor chat" className={styles.chatColumn}>
            <LimitedBanner report={limitedReport(outcome)} />
            {/* The lesson's reading and exercise, as a card in the conversation below the rubric,
                and the control that changes activity. */}
            <LessonCard
              activityControl={
                <button
                  className={styles.button}
                  onClick={(event) => drawers.show("activities", controlOf(event))}
                  type="button"
                >
                  Choose a plan activity
                </button>
              }
              assessable={assessable}
              lesson={outcome.start.lesson}
            />
            {/* The rail is a drawer below the breakpoint, so its opener is offered there only. */}
            {narrow ? (
              <div className={styles.railOpener}>
                <button
                  className={styles.button}
                  onClick={(event) => drawers.show("rail", controlOf(event))}
                  type="button"
                >
                  Open the sources and your notes
                </button>
              </div>
            ) : null}
            <TutorChat
              draft={outcome.start.session.draft ?? null}
              csrfToken={session.csrf_token}
              key={outcome.start.session.id}
              lastTurn={outcome.start.last_turn ?? null}
              lessonVersion={outcome.start.lesson.version}
              objectiveId={outcome.start.lesson.objective_id}
              onOpenCitation={openTutorCitation}
              resumed={outcome.start.resumed}
              sessionId={outcome.start.session.id}
              sourceOf={sourceOf}
            />
          </section>

          {/* The rail keeps its place in the document on a wide viewport and is a drawer below it.
              It is a named complementary landmark, so one landmark jump reaches the sources the
              lesson is taught from; on a narrow viewport the same content is the rail drawer. */}
          {narrow ? null : (
            <aside aria-label="Sources and your notes" className={styles.rail}>
              {rail}
            </aside>
          )}
        </div>
      )}

      {/* Drawers. Each is one labelled dialog over the page, opened from the control that asked. */}
      {drawers.open === "activities" && planView !== null ? (
        <Drawer
          closeLabel="Close the plan activities drawer"
          label="Plan activities"
          onClose={drawers.hide}
          opener={drawers.opener}
        >
          <PlanActivitiesPanel
            busy={bootstrap.state.kind === "reading"}
            onChoose={(activityId: string) => {
              // A choice is a navigation, not a page-local preference: the address carries the
              // activity and the read's own plan version, the parser re-validates the two, and the
              // chain that follows belongs to exactly that activity. The drawer leaves with the
              // page it belonged to rather than staying over a chain that is re-running.
              openLaunch(activityId, planView.document.plan_version);
              drawers.hide();
            }}
            plan={planView}
          />
        </Drawer>
      ) : null}

      {outcome === null || session === null ? null : (
        <>
          {drawers.open === "upload" ? (
            <Drawer
              closeLabel="Close the source upload drawer"
              label="Add a private source"
              onClose={drawers.hide}
              opener={drawers.opener}
            >
              <SourceUpload journeyId={journeyId} session={session} />
            </Drawer>
          ) : null}

          {drawers.open === "research" ? (
            <Drawer
              closeLabel="Close the research and selection drawer"
              label="Research and selection"
              onClose={drawers.hide}
              opener={drawers.opener}
            >
              <SourcesPanel
                activityId={outcome.chosen.activity_id}
                journeyId={journeyId}
                objectiveId={outcome.objectiveId}
                session={session}
              />
            </Drawer>
          ) : null}

          {drawers.open === "inspector" ? (
            <Drawer
              closeLabel="Close the source inspector drawer"
              label="Source inspector"
              onClose={closeInspector}
              opener={drawers.opener}
            >
              <SourceInspector
                onClose={closeInspector}
                sourceOf={sourceOf}
                state={inspector.state}
              />
            </Drawer>
          ) : null}

          {drawers.open === "rail" ? (
            <Drawer
              closeLabel="Close the sources and your notes drawer"
              label="Sources and your notes"
              onClose={drawers.hide}
              opener={drawers.opener}
            >
              {rail}
            </Drawer>
          ) : null}
        </>
      )}
    </section>
  );
}

/** Props of the ready state's header: the activity, its task, its rubric and the server's pins. */
type ActivityHeaderProps = {
  /** Journey the notebook was opened for, which the assessment action passes on. */
  readonly journeyId: string;
  /** The session start the page settled on: the activity, the pinned lesson and the rubric. */
  readonly start: SessionStart;
  /** Identifier the page's section is labelled by, carried by the one top-level heading. */
  readonly titleId: string;
};

/**
 * Renders the ready state's header: the activity, its task, the answer action, the rubric and one
 * disclosure holding the pinned identifiers.
 *
 * **The order is the learner's order.** The eyebrow states the planned minutes and the stored
 * activity type, the `h1` names the activity rather than the page, one line carries the published
 * deliverable, and the assessment action follows before the reading. The rubric region then lists
 * every criterion the server published, open by default, so the criteria are readable before the
 * learner writes; nothing here judges the work and no objective title is invented, because the
 * reads publish an objective identifier rather than a name.
 *
 * **Identifiers recede.** The lesson version, the objective, the pack and the rubric are the
 * server's own pins, and every one of them, including each criterion identifier, lives in the one
 * `Lesson details` disclosure rather than in front of the task. The disclosure is a native
 * `details` element, so it is keyboard-operable and announces its own state without a second
 * widget.
 * @param props The journey, the session start and the heading identifier.
 * @returns The labelled header with its rubric region and its one disclosure.
 */
function ActivityHeader({ journeyId, start, titleId }: ActivityHeaderProps): JSX.Element {
  const rubricTitleId = useId();
  const { activity, lesson, rubric } = start;

  return (
    <header className={styles.header}>
      <p className={styles.eyebrow}>
        {`Notebook · ${String(activity.minutes)} min planned · ${activityTypeLabel(
          activity.activity_type,
        )}`}
      </p>
      <h1 className={styles.title} id={titleId}>
        {activity.title}
      </h1>
      <p className={styles.taskLine}>
        <span className={styles.taskTerm}>Your task: </span>
        {activity.deliverable}
      </p>

      {/* The one action into the assessment, before the reading it answers. */}
      <AssessmentLink journeyId={journeyId} start={start} />

      {/* The rubric, open by default: the criteria belong in front of the learner before the
          answer, not behind a control or below the lesson body. */}
      <section aria-labelledby={rubricTitleId} className={styles.rubricRegion}>
        <h2 className={styles.regionTitle} id={rubricTitleId}>
          The rubric your answer is judged against
        </h2>
        {/* An empty rubric is a published state, not a missing region. */}
        {rubric.criteria.length === 0 ? (
          <p className={styles.notice}>
            The rubric published no criterion, so there is nothing to show before you answer.
          </p>
        ) : (
          <ul className={styles.criteria}>
            {rubric.criteria.map((criterion, index) => (
              <li className={styles.criterion} key={criterion.id}>
                <h3 className={styles.criterionTitle}>
                  Criterion {index + 1}: {criterion.statement}
                </h3>
                <p className={styles.criterionFlags}>
                  <span className={styles.badge}>
                    {criterion.required ? "required" : "optional"}
                  </span>{" "}
                  <span className={styles.badge}>
                    {criterion.critical ? "critical" : "not critical"}
                  </span>
                </p>
                <p className={styles.statusLine}>
                  <span className={styles.factTerm}>Observable evidence: </span>
                  {criterion.observable_evidence}
                </p>
              </li>
            ))}
          </ul>
        )}
        <p className={styles.notice}>
          Nothing on this page judges your work. The flags above and the server&rsquo;s later
          assessment are the only judgement, and finishing an activity is not an outcome by itself.
        </p>
      </section>

      {/* The server's pins and every identifier, in the one place that asks for them. */}
      <details className={styles.details}>
        <summary className={styles.summary}>Lesson details</summary>
        <dl className={styles.facts}>
          <div className={styles.fact}>
            <dt className={styles.factTerm}>Lesson version</dt>
            <dd className={styles.factValue}>{String(lesson.version)}</dd>
          </div>
          <div className={styles.fact}>
            <dt className={styles.factTerm}>Objective</dt>
            <dd className={styles.factValue}>
              <span className={styles.mono}>{lesson.objective_id}</span> at version{" "}
              {String(lesson.objective_version)}
            </dd>
          </div>
          <div className={styles.fact}>
            <dt className={styles.factTerm}>Pack</dt>
            <dd className={styles.factValue}>
              <span className={styles.mono}>{lesson.pack.pack_id}</span> at version{" "}
              {String(lesson.pack.version)}
            </dd>
          </div>
          <div className={styles.fact}>
            <dt className={styles.factTerm}>Rubric</dt>
            <dd className={styles.factValue}>
              <span className={styles.mono}>{rubric.id}</span> at version {rubric.version}
            </dd>
          </div>
          <div className={styles.fact}>
            <dt className={styles.factTerm}>Criterion identifiers</dt>
            <dd className={styles.factValue}>
              {rubric.criteria.length === 0 ? (
                "the rubric published none"
              ) : (
                <span className={styles.mono}>
                  {rubric.criteria.map((criterion) => criterion.id).join(", ")}
                </span>
              )}
            </dd>
          </div>
        </dl>
      </details>
    </header>
  );
}

/**
 * Reads the control one drawer-opening click came from.
 * @param event The click on the control that opens a drawer.
 * @returns The activated control.
 */
function controlOf(event: MouseEvent<HTMLButtonElement>): HTMLElement {
  return event.currentTarget;
}

/**
 * Reads the control that currently holds focus, when it is one.
 *
 * A citation marker opened from the transcript hands back its record without its element, so the
 * focus ring is the record of which control started the read. Nothing is moved when no control is
 * focused: the drawer then closes into the document rather than onto an element the reader never
 * touched.
 * @returns The focused control, or null when focus is not on one.
 */
function focusedControl(): HTMLElement | null {
  const active = document.activeElement;
  return active instanceof HTMLElement && active !== document.body ? active : null;
}

/** Props of the region a link with a defective query is refused in. */
type LaunchLinkRegionProps = {
  /** The defective parse; only the two link states reach this region. */
  readonly launch: Extract<LaunchParse, { kind: "incomplete" } | { kind: "malformed" }>;
  /** Identifier of the heading that labels the region. */
  readonly titleId: string;
  /** Drops the whole query string and opens the ordinary entry. */
  readonly onClear: () => void;
};

/**
 * Renders the region a link with a defective query is refused in.
 *
 * Nothing was read and nothing was written, so the region says which defect the address carries and
 * offers the one action that clears it; the `Plan` link leaves the page rather than starting a
 * chain here. The heading is the region's accessible name, and the region is a polite status because
 * it answers the learner's own navigation rather than reporting an asynchronous failure.
 * @param props The defective parse, the heading id and the clear action.
 * @returns The labelled status region.
 */
function LaunchLinkRegion({ launch, titleId, onClear }: LaunchLinkRegionProps): JSX.Element {
  const sentence =
    launch.kind === "incomplete"
      ? INCOMPLETE_SENTENCES[launch.missing]
      : MALFORMED_SENTENCES[launch.parameter];
  return (
    <section aria-labelledby={titleId} className={styles.launchRegion} role="status">
      <h2 className={styles.launchHeading} id={titleId}>
        {LINK_HEADING}
      </h2>
      <p className={styles.launchFact}>{sentence}</p>
      <div className={styles.launchActions}>
        <button className={styles.button} onClick={onClear} type="button">
          Clear the link and open Notebook
        </button>
        <Link className={styles.launchAction} to="/app/journey/plan">
          Plan
        </Link>
      </div>
    </section>
  );
}

/** Props of the region a launch the reads cannot open is refused in. */
type LaunchRefusalRegionProps = {
  /** The refusal the bootstrap published, with the reads it was decided from. */
  readonly state: Extract<BootstrapState, { kind: "launch_unavailable" }>;
  /** Identifier of the heading that labels the region. */
  readonly titleId: string;
  /** Replaces the address with the recommendation's own launch. */
  readonly onOpenRecommendation: (activityId: string, planVersion: number) => void;
  /** Opens the activity drawer from the control that was activated. */
  readonly onChooseAnother: (event: MouseEvent<HTMLButtonElement>) => void;
};

/**
 * Renders the refusal of a launch the authorised reads cannot open.
 *
 * The heading, the settled sentence, the read's own facts and then the actions are rendered in that
 * order. The region names the stored reference rather than a human title it cannot read, states the
 * read's facts only where the read published them, and offers no control that would teach another
 * activity: choosing another activity opens the drawer the page already has, and the recommendation
 * action replaces the address so the same parser and validator run on it.
 * @param props The refusal, the heading id and the two launch actions.
 * @returns The labelled status region.
 */
function LaunchRefusalRegion({
  state,
  titleId,
  onOpenRecommendation,
  onChooseAnother,
}: LaunchRefusalRegionProps): JSX.Element {
  const entry = state.activities.find(
    (activity) => activity.activity_id === state.intent.activityId,
  );
  const recommendationActivityId = state.report.next_action?.activity_id ?? null;
  // The unassessable reason has no recommendation action at all, so its stated absence would be
  // noise beside the actions it does offer.
  const offersRecommendation = state.reason !== "unassessable";

  return (
    <section aria-labelledby={titleId} className={styles.launchRegion} role="status">
      <h2 className={styles.launchHeading} id={titleId}>
        {REFUSAL_HEADINGS[state.reason]}
      </h2>

      {/* The settled sentence of the reason that applies, unchanged. */}
      {state.reason === "stale" ? (
        <>
          <p className={styles.launchFact}>Your approved plan changed after this link was made.</p>
          <p className={styles.launchFact}>
            The link names plan version {String(state.intent.planVersion)}; the approved plan is
            version {String(state.report.plan_version)}.
          </p>
          <p className={styles.launchFact}>
            The link names activity <span className={styles.mono}>{state.intent.activityId}</span>
            {entry === undefined
              ? "."
              : `, which the approved plan publishes as \u201c${entry.title}\u201d.`}
          </p>
        </>
      ) : null}
      {state.reason === "missing" ? (
        <p className={styles.launchFact}>
          The approved plan at version {String(state.report.plan_version)} schedules no activity with
          the stored reference <span className={styles.mono}>{state.intent.activityId}</span>. The
          reference is named as it was stored; no title can be read for it.
        </p>
      ) : null}
      {state.reason === "unassessable" ? (
        <>
          <p className={styles.launchFact}>
            This activity is a reading. Notebook has no assessed lesson for it.
          </p>
          {entry === undefined ? null : (
            <dl className={styles.facts}>
              <div className={styles.fact}>
                <dt className={styles.factTerm}>Title</dt>
                <dd className={styles.factValue}>{entry.title}</dd>
              </div>
              <div className={styles.fact}>
                <dt className={styles.factTerm}>Activity</dt>
                <dd className={styles.factValue}>
                  <span className={styles.mono}>{entry.activity_id}</span>
                </dd>
              </div>
              <div className={styles.fact}>
                <dt className={styles.factTerm}>Stored type</dt>
                <dd className={styles.factValue}>
                  <span className={styles.mono}>{entry.activity_type}</span>
                </dd>
              </div>
              <div className={styles.fact}>
                <dt className={styles.factTerm}>Week</dt>
                <dd className={styles.factValue}>{String(entry.week)}</dd>
              </div>
              <div className={styles.fact}>
                <dt className={styles.factTerm}>Minutes</dt>
                <dd className={styles.factValue}>{minutesLabel(entry.minutes)}</dd>
              </div>
            </dl>
          )}
        </>
      ) : null}

      {/* A recommendation the report cannot offer is stated instead of shown as a dead control. */}
      {offersRecommendation && recommendationActivityId === null ? (
        <p className={styles.launchFact}>{NO_RECOMMENDATION}</p>
      ) : null}

      <div className={styles.launchActions}>
        {offersRecommendation && recommendationActivityId !== null ? (
          <button
            className={styles.button}
            onClick={() =>
              onOpenRecommendation(recommendationActivityId, state.report.plan_version)
            }
            type="button"
          >
            Open the current recommendation
          </button>
        ) : null}
        {state.reason === "unassessable" ? (
          <Link className={styles.launchAction} to="/app/journey/path">
            Open your path
          </Link>
        ) : null}
        {state.reason === "stale" ? (
          <Link className={styles.launchAction} to="/app/journey/plan">
            Open your plan
          </Link>
        ) : null}
        {state.reason === "missing" ? (
          <>
            <button className={styles.button} onClick={onChooseAnother} type="button">
              Choose another activity
            </button>
            <Link className={styles.launchAction} to="/app/journey/path">
              Open your path
            </Link>
          </>
        ) : null}
        {state.reason === "unassessable" ? (
          <button className={styles.button} onClick={onChooseAnother} type="button">
            Choose another activity
          </button>
        ) : null}
      </div>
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
