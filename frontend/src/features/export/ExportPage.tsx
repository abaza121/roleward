/**
 * Export page: download one committed export note, then read what it carries and what it warns.
 *
 * The page renders the one note a render filed for an approved plan version and nothing it computed
 * itself. The download is the file the render committed and it leads the page, with the plan version
 * and served filename beside the control; the render's warnings and omissions follow the action and
 * sit above the note, so a material warning is read in the same view as the action rather than below
 * the artefact; the preview is the artefact's own Markdown through the sanitised pipeline; the eight
 * sections are marked present or absent from the render's own list; the sources are shown by
 * metadata only. Every value is the artefact's, so a note that dropped a section, raised a warning or
 * carried no source is shown as it is rather than repaired.
 *
 * Seven states are possible and each renders a region of its own: a render that is waiting for the
 * session's request token, one in flight, one that filed an artefact, an absent journey or plan
 * version, a version the plan moved on from, an export the server refused as too large, a refused
 * session and any other failure. The refusals are deliberately separate, because the reader acts
 * differently on each: sign in again, re-read the plan, or accept that the note itself was refused
 * rather than truncated. No state offers a download unless a render filed the note it would read.
 *
 * The page takes the journey identifier and an optional plan version as props and uses no router
 * hook, so the route table decides where it is mounted. It reads the session from the shell for
 * one reason only: the render is an unsafe write, and its `X-CSRF-Token` comes from the in-memory
 * session view rather than from anything stored.
 */
import { useEffect, useId, useRef } from "react";
import type { JSX, RefObject } from "react";
import { EmptyState } from "../../components/EmptyState";
import { LoadingState } from "../../components/LoadingState";
import { useSession } from "../auth/sessionContext";
import { ExportDownload } from "./ExportDownload";
import { ExportFacts } from "./ExportFacts";
import { ExportManifestPanel } from "./ExportManifestPanel";
import { ExportOmissionPanel } from "./ExportOmissionPanel";
import { ExportPreview } from "./ExportPreview";
import { ExportSectionsPanel } from "./ExportSectionsPanel";
import { ExportWarningsPanel } from "./ExportWarningsPanel";
import { useJourneyExport } from "./useJourneyExport";
import type { ExportFailure, ExportState } from "./useJourneyExport";
import type { ExportRenderResult } from "../../api/export";
import styles from "./ExportPage.module.css";

/** Props of the export page. */
export type ExportPageProps = {
  /** Journey identifier the caller read from the account's own journey list, never from a form. */
  readonly journeyId: string;
  /** Exact approved plan version to render, or null for the journey's active version. */
  readonly planVersion?: number | null;
};

/**
 * Reports whether a state replaces the region the reader was in with an alert.
 *
 * A refusal, a moved-on version, a refused-as-too-large export and a failed render each announce
 * themselves and take focus; an absent plan version is an empty state rather than an alarm, and a
 * waiting or pending render is announced without moving focus.
 * @param kind The state's discriminant.
 * @returns True when the region that state renders must take focus.
 */
function takesFocus(kind: ExportState["kind"]): boolean {
  return kind === "failed" || kind === "refused" || kind === "stale" || kind === "oversized";
}

/** Props of every announced notice the page can render. */
type NoticeProps = {
  /** Identifier of this page instance, used to derive the notice's own heading identifier. */
  readonly titleId: string;
  /** Ref of the alert element, focused once the notice is rendered. */
  readonly alertRef: RefObject<HTMLDivElement | null>;
};

/**
 * Renders the state of a waiting session.
 *
 * The render is an unsafe write and carries the session's CSRF token, so a page that holds no token
 * asks the server for nothing and says that it is waiting instead of sending a request it knows
 * would be refused.
 * @returns The waiting region.
 */
function WaitingNotice(): JSX.Element {
  return (
    <EmptyState title="Waiting for a signed-in session">
      <p className={styles.body} role="status">
        This page asks the server to render a note only once it holds the session&rsquo;s request
        token. Nothing has been requested yet, and no file has been made or downloaded.
      </p>
    </EmptyState>
  );
}

/**
 * Renders the state of a journey or plan version with nothing to render.
 *
 * An unknown identifier and an identifier of another account are answered identically, and a plan
 * version that is not approved is answered the same way, so the page states the absence instead of
 * guessing which of them it was. Retrying the identical request cannot change that answer, so no
 * retry control is offered here.
 * @returns The absent-export region.
 */
function NoExportNotice(): JSX.Element {
  return (
    <EmptyState title="No export to render for this plan version">
      <p className={styles.body} role="status">
        The server does not show this session a journey or an approved plan version to render under
        this version. Nothing was rendered and no note was filed, so a preview and a download are
        both absent rather than substituted.
      </p>
    </EmptyState>
  );
}

/**
 * Renders the state of a plan version that moved on.
 *
 * `STALE_VERSION` is not a transient failure: the version this page asked for is no longer the
 * version the plan or its document projects, so repeating the same request would be refused
 * identically. The notice states that nothing was rendered and names no newer value, because the
 * page never read one.
 * @param props Page instance identifier and the alert element's ref.
 * @returns The stale-version region.
 */
function StaleNotice({ titleId, alertRef }: NoticeProps): JSX.Element {
  const headingId = `${titleId}-stale-title`;

  return (
    <div
      className={styles.alert}
      role="alert"
      aria-labelledby={headingId}
      ref={alertRef}
      tabIndex={-1}
    >
      <h2 className={styles.alertTitle} id={headingId}>
        The plan moved on from this version
      </h2>
      <p className={styles.body}>
        This page asked to render one approved plan version. The server answered with a
        stale-version refusal: the plan, or the document projected for it, has moved on from that
        version. Nothing was rendered and no note was filed, so there is no preview and no download
        on this page. Re-read the plan to export the version it holds now.
      </p>
      <p className={styles.body}>
        Reported error code: <code>STALE_VERSION</code>
      </p>
    </div>
  );
}

/**
 * Renders the state of an export the server refused as too large.
 *
 * The distinction this notice exists for is refusal versus truncation: the server answered
 * `PAYLOAD_TOO_LARGE` and returned no artefact, so nothing on the page is a shortened version of
 * the note and no partial file is offered for download.
 * @param props Page instance identifier and the alert element's ref.
 * @returns The refused-as-too-large region.
 */
function OversizedNotice({ titleId, alertRef }: NoticeProps): JSX.Element {
  const headingId = `${titleId}-oversized-title`;

  return (
    <div
      className={styles.alert}
      role="alert"
      aria-labelledby={headingId}
      ref={alertRef}
      tabIndex={-1}
    >
      <h2 className={styles.alertTitle} id={headingId}>
        The export was refused, not truncated
      </h2>
      <p className={styles.body}>
        The server refused this export and returned no artefact: the note assembled for this version
        is over the export budget it serves. You are not looking at a shortened note, and there is
        no partial or truncated file to download here.
      </p>
      <p className={styles.body}>
        Reported error code: <code>PAYLOAD_TOO_LARGE</code>
      </p>
    </div>
  );
}

/**
 * Renders the state of a refused session.
 *
 * A refusal is not a retryable render failure: the session must be established again, which this
 * page cannot do for the visitor. It is announced as an alert with no retry control, because
 * offering one would suggest a request that cannot succeed.
 * @param props Page instance identifier and the alert element's ref.
 * @returns The refused-session region.
 */
function RefusedNotice({ titleId, alertRef }: NoticeProps): JSX.Element {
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
        The server refused this session, so nothing was rendered and no note was filed. Sign in
        again to continue; nothing on this page has changed your journey or your plan.
      </p>
    </div>
  );
}

/**
 * Renders the state of a failed render.
 *
 * The failure keeps its typed code and its retryability, and the notice carries this page's own
 * sentence rather than the response's text. A retry is the reader's decision: the same request is
 * sent again under the same replay key, so a render the server had already committed comes back
 * instead of being filed twice.
 * @param props The failure, the page instance identifier, the alert ref and the retry action.
 * @returns The failed-render region.
 */
function FailedNotice({
  failure,
  titleId,
  alertRef,
  onRetry,
}: NoticeProps & {
  readonly failure: ExportFailure;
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
        The export could not be rendered
      </h2>
      <p className={styles.body}>
        The server did not return an artefact this page can show. Nothing has been substituted
        for it: the page states the failure instead of a partial preview or an invented note.
      </p>
      {failure.code === null ? null : (
        <p className={styles.body}>
          Reported error code: <code>{failure.code}</code>
        </p>
      )}
      {failure.retryable ? (
        <button className={styles.action} onClick={onRetry} type="button">
          Render the export again
        </button>
      ) : null}
    </div>
  );
}

/**
 * Renders the whole artefact: the download first, then what it warns, then the note and its parts.
 *
 * A reader who came to export reaches the action before the artefact, so the download leads and the
 * warnings and omissions the render published follow the action and sit above the preview rather than
 * below it: a material warning is readable in the same view as the control that takes the file, and
 * without opening anything. The preview, the section inventory and the metadata-only sources follow
 * as the secondary detail of the same artefact. The download addresses the artefact's own plan
 * version, so a page that rendered the journey's active version still downloads what was filed.
 * @param props The render result and the journey it belongs to.
 * @returns The rendered artefact regions.
 */
function ReadyExport({
  result,
  journeyId,
}: {
  readonly result: ExportRenderResult;
  readonly journeyId: string;
}): JSX.Element {
  const artefact = result.export;

  return (
    <>
      {/* The action and what it warns come first; the artefact itself follows as the detail. */}
      <ExportDownload journeyId={journeyId} planVersion={artefact.plan_version} />
      <ExportWarningsPanel warnings={artefact.warnings} />
      <ExportOmissionPanel />
      <ExportFacts result={result} />
      <ExportPreview markdown={artefact.markdown} />
      <ExportSectionsPanel sections={artefact.sections} />
      <ExportManifestPanel entries={artefact.source_manifest} />
    </>
  );
}

/**
 * Renders exactly one state of the export render.
 *
 * Every member of the state union produces a region: a waiting or pending render is announced, a
 * committed artefact is rendered in full, and each refusal or failure is stated rather than
 * left blank. No branch renders a raw response, an empty container or a substituted value.
 * @param props State to render, the journey, the page instance identifier, the alert ref and retry.
 * @returns The region for that state.
 */
function pageBody({
  state,
  journeyId,
  titleId,
  alertRef,
  retry,
}: {
  readonly state: ExportState;
  readonly journeyId: string;
  readonly titleId: string;
  readonly alertRef: RefObject<HTMLDivElement | null>;
  readonly retry: () => void;
}): JSX.Element {
  // One branch per state, and every branch returns a region: no state is left to render nothing.
  switch (state.kind) {
    case "waiting":
      return <WaitingNotice />;
    case "loading":
      return <LoadingState label="Rendering the export note" />;
    case "ready":
      return <ReadyExport journeyId={journeyId} result={state.result} />;
    case "not_found":
      return <NoExportNotice />;
    case "stale":
      return <StaleNotice titleId={titleId} alertRef={alertRef} />;
    case "oversized":
      return <OversizedNotice titleId={titleId} alertRef={alertRef} />;
    case "refused":
      return <RefusedNotice titleId={titleId} alertRef={alertRef} />;
    case "failed":
      return (
        <FailedNotice
          failure={state.failure}
          titleId={titleId}
          alertRef={alertRef}
          onRetry={retry}
        />
      );
  }
}

/**
 * Export page: one committed portable note, shown and taken away without a second rendering.
 *
 * The page reads the session for the render's CSRF token and asks the export hook for the one
 * render of the journey and plan version it was given. It downloads the filed file under the
 * server's own filename — `journey-export-plan-v<version>.md`, never the `obsidian.md` destination
 * name a vault may choose for it — so the copy promises the name the response declares, and it
 * states the plan version and that filename beside the control. The render's warnings and its
 * privacy omissions follow the action and precede the note, the artefact's identity comes next, and
 * the committed Markdown, the eight sections and the metadata-only sources are the readable detail
 * below. It computes no progress, score, total or estimate, and it does not decide whether the
 * export is complete.
 * @param props Journey identifier and the optional plan version pin.
 * @returns The export page, or the state its render is in.
 */
export function ExportPage({ journeyId, planVersion = null }: ExportPageProps): JSX.Element {
  const titleId = useId();
  const { session } = useSession();
  const csrfToken = session === null ? null : session.csrf_token;
  const { state, retry } = useJourneyExport({ journeyId, planVersion, csrfToken });
  const alertRef = useRef<HTMLDivElement>(null);

  // A refusal or a failure replaces the region the reader was in, so the alert takes focus when a
  // new state object arrives. The render is not repeated here: only the page's own control retries.
  useEffect(() => {
    if (takesFocus(state.kind)) {
      alertRef.current?.focus();
    }
  }, [state]);

  return (
    <section className={styles.page} aria-labelledby={titleId}>
      {/* The heading is the page's one top-level label; the lede states what the page does. */}
      <h1 className={styles.title} id={titleId}>
        Export
      </h1>
      <p className={styles.lede}>
        The server renders one approved plan version as a single Obsidian-importable Markdown note —
        the eight curriculum sections, appendices A, B and C, the metadata-only source manifest and
        the anonymised master prompt — and files it under that version as{" "}
        <code>journey-export-plan-v&lt;version&gt;.md</code>. The download is that filed file, with
        the plan version and the served filename named beside the control, and the warnings and
        omissions this render published are stated above the note and without opening anything, so a
        material warning is read in the same view as the action. Below them this page previews the
        note the render committed — not a second rendering — names its eight sections and shows the
        metadata-only sources behind it;{" "}
        <code>obsidian.md</code> is only the name a reader may save it as in a vault. Every value
        here is the artefact&rsquo;s own, and the page adds no number or judgement to it.
      </p>
      {pageBody({ state, journeyId, titleId, alertRef, retry })}
    </section>
  );
}
