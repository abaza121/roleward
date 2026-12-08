import { useId } from "react";
import type { JSX } from "react";
import type { SessionView } from "../../api/client";
import { LoadingState } from "../../components/LoadingState";
import { NotebookSourceList } from "./NotebookSourceList";
import { PackReview } from "./PackReview";
import { PackSourceList } from "./PackSourceList";
import { PanelFailure } from "./PanelFailure";
import { ResearchRunView } from "./ResearchRunView";
import { revisionSentence } from "./notebookSelection";
import { useNotebookSources } from "./useNotebookSources";
import styles from "./SourcesPanel.module.css";

/** Props of the notebook sources panel. */
export type SourcesPanelProps = {
  /** Journey the panel reads and writes, from the caller's authorised scope. */
  readonly journeyId: string;
  /** Activity whose source pack the panel prepares. */
  readonly activityId: string;
  /** Objective the pack serves, as the plan published it. */
  readonly objectiveId: string;
  /** The in-memory session view, or null when no session is presented. */
  readonly session: SessionView | null;
};

/**
 * The notebook sources panel: the objective's material, its pack state and the research behind it.
 *
 * The panel contributes one heading level of its own — a single `h2` title, and one `h3` per
 * region — so a page can nest it without skipping a level. It renders exactly two resources and
 * writes exactly two operations: the notebook selection revision and the pack preparation. It
 * holds no conversation state, resets nothing else, and never re-reads or re-sends on its own
 * behalf after a refusal: a stale version is answered by an explicit reload the learner presses.
 *
 * A pack is prepared only when the learner asks. The route is a write that can spend research
 * budget, so mounting the panel reads the notebook and stops; the first preparation is a resume,
 * and the explicit research action beside a displayed pack asks the runtime to research again.
 * @param props Journey, activity, objective and the session view the host page holds.
 * @returns The panel, or the sentence announcing why its regions cannot be shown.
 */
export function SourcesPanel(props: SourcesPanelProps): JSX.Element {
  const model = useNotebookSources(props);
  const prefix = useId();
  const titleId = `${prefix}-title`;
  const sourcesTitleId = `${prefix}-sources-title`;
  const packTitleId = `${prefix}-pack-title`;
  const researchTitleId = `${prefix}-research-title`;
  const selectionTitleId = `${prefix}-selection-title`;
  const reasonId = `${prefix}-reason`;

  const document = model.notebook.kind === "ready" ? model.notebook.document : null;
  const preparation = model.pack.kind === "prepared" ? model.pack.preparation : null;
  // A retry repeats the intent of the action that failed: before any pack exists the preparation
  // is a resume, and once a pack is displayed the only preparation left is an explicit research.
  const prepareRetry = preparation === null ? model.prepare : model.researchAgain;
  const summary = model.summary;
  const busy = model.busy;
  const stale = model.commit.kind === "stale" ? model.commit : null;
  // A revision is sendable only as the complete change the route documents: at least one source
  // answered, every listed source in one of the two lists, a non-empty reason, and a version the
  // read still asserts. The server states the same rules; this only keeps a refusal off the wire.
  const canCommit =
    document !== null &&
    summary !== null &&
    summary.changed &&
    summary.unrecorded.length === 0 &&
    model.draft.reason.trim() !== "" &&
    !busy &&
    stale === null;

  const header = (
    <div>
      <h2 className={styles.title} id={titleId}>
        Sources for this objective
      </h2>
      <p className={styles.lede}>
        This panel shows the material the notebook holds for its objective, the source pack the
        runtime prepared from it and the research that pack rests on. It writes nothing but the
        notebook selection and the pack preparation, and it keeps no conversation state.
      </p>
    </div>
  );

  // Without a session there is no owner to scope a read to, so the panel states why it is empty
  // rather than issuing a request the server would refuse.
  if (props.session === null) {
    return (
      <section className={styles.panel} aria-labelledby={titleId}>
        {header}
        <p className={styles.notice} role="status">
          No session is presented, so this panel reads no notebook and prepares no pack. Sign in
          and open it again.
        </p>
      </section>
    );
  }

  return (
    <section className={styles.panel} aria-busy={busy} aria-labelledby={titleId}>
      {header}
      <dl className={styles.facts}>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Objective</dt>
          <dd className={styles.factValue}>
            {preparation === null ? (
              `This panel prepares a pack for ${props.objectiveId}. The objective's version is published by the pack once it is prepared.`
            ) : (
              `${preparation.pack.objective_id} at version ${String(preparation.pack.objective_version)}`
            )}
          </dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Notebook version</dt>
          <dd className={styles.factValue}>
            {document === null ? "not read yet" : String(document.version)}
          </dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Plan pin</dt>
          <dd className={styles.factValue}>
            {document === null
              ? "not read yet"
              : `${document.notebook.plan_id} at version ${String(document.notebook.plan_version)}`}
          </dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Activity this pack serves</dt>
          <dd className={styles.factValue}>{props.activityId}</dd>
        </div>
      </dl>
      {model.pendingNotice === null ? null : (
        <p className={styles.notice} role="status">
          {model.pendingNotice}
        </p>
      )}

      <section className={styles.region} aria-labelledby={sourcesTitleId}>
        <h3 className={styles.regionTitle} id={sourcesTitleId}>
          Notebook sources
        </h3>
        {model.notebook.kind === "loading" ? (
          <LoadingState label="Loading the notebook sources" />
        ) : null}
        {model.notebook.kind === "failed" ? (
          <PanelFailure
            failure={model.notebook.failure}
            onRetry={model.retryRead}
            retryLabel="Read the notebook again"
            title="The notebook could not be read"
          />
        ) : null}
        {document === null || summary === null ? null : (
          <NotebookSourceList
            disabled={busy}
            onPick={model.pick}
            preparation={preparation}
            sources={document.sources}
            summary={summary}
          />
        )}
      </section>

      <section className={styles.region} aria-labelledby={packTitleId}>
        <h3 className={styles.regionTitle} id={packTitleId}>
          Source package
        </h3>
        {/* A failure is announced beside the pack it did not replace, never instead of it. */}
        {model.prepareFailure === null ? null : (
          <PanelFailure
            failure={model.prepareFailure}
            onRetry={busy ? undefined : prepareRetry}
            retryLabel="Prepare the source pack again"
            title="The source pack could not be prepared"
          />
        )}
        {preparation === null ? (
          <>
            <p className={styles.notice}>
              No pack has been prepared in this panel yet. Preparing one asks the runtime to assess
              the objective's material, and the runtime decides whether a pack can be reused or has
              to be researched.
            </p>
            <button
              className={styles.button}
              disabled={busy || document === null}
              onClick={model.prepare}
              type="button"
            >
              Prepare the source pack
            </button>          </>
        ) : (
          <>
            <PackReview preparation={preparation} />
            <p className={styles.notice}>Sources the preparation assessed:</p>
            <PackSourceList preparation={preparation} />
            <button
              className={styles.button}
              disabled={busy || document === null}
              onClick={model.researchAgain}
              type="button"
            >
              Research the pack again
            </button>
            <p className={styles.notice}>
              Researching again starts a new research run: it asks the runtime to skip pack reuse
              and research this objective&rsquo;s material again. A failure leaves this pack on
              screen unchanged.
            </p>
          </>
        )}
      </section>

      <section className={styles.region} aria-labelledby={researchTitleId}>
        <h3 className={styles.regionTitle} id={researchTitleId}>
          Research run
        </h3>
        {preparation === null ? (
          <p className={styles.notice}>
            No pack has been prepared in this panel, so no research run is published; the notebook
            read carries none.
          </p>
        ) : (
          <ResearchRunView preparation={preparation} />
        )}
      </section>

      <section className={styles.region} aria-labelledby={selectionTitleId}>
        <h3 className={styles.regionTitle} id={selectionTitleId}>
          Selection revision
        </h3>
        {document === null || summary === null ? (
          <p className={styles.notice}>
            The selection controls appear once the notebook has been read.
          </p>
        ) : (
          <>
            <p className={styles.statusLine}>
              This revision would assert notebook version {String(document.version)} and send{" "}
              {summary.selected.length} selected and {summary.excluded.length} excluded snapshots to
              the server, which stores both lists in one commit.
            </p>
            {summary.changed ? null : (
              <p className={styles.notice}>
                The draft holds the stored selection, so there is no revision to send yet.
              </p>
            )}
            {summary.unrecorded.length === 0 ? null : (
              <p className={styles.notice}>
                {summary.unrecorded.join(", ")} is listed in neither list; answer its control
                before a revision can name it.
              </p>
            )}
            <label className={styles.notice} htmlFor={reasonId}>
              Why are you changing the selection?
            </label>
            <textarea
              className={styles.textarea}
              disabled={busy}
              id={reasonId}
              onChange={(event) => model.setReason(event.target.value)}
              rows={3}
              value={model.draft.reason}
            />
            <button
              className={styles.button}
              disabled={!canCommit}
              onClick={model.commitSelection}
              type="button"
            >
              Commit the selection
            </button>
            {model.commit.kind === "committed" ? (
              <p className={styles.statusLine} role="status">                {revisionSentence(
                  model.commit.result.revision.previous_version ?? null,
                  model.commit.result.revision.notebook_version,
                )}{" "}
                The stored notebook now selects{" "}
                {model.commit.result.notebook.selected_snapshot_ids.length} and excludes{" "}
                {model.commit.result.notebook.excluded_snapshot_ids.length} snapshots.
              </p>
            ) : null}
            {stale === null ? null : (
              <div className={styles.stale} role="alert">
                <p className={styles.statusLine}>
                  The notebook moved on from the version this selection asserted. Your choice is
                  kept.
                </p>
                <p className={styles.statusLine}>
                  This selection asserted notebook version {
                    stale.expectedVersion === null ? "not reported" : String(stale.expectedVersion)
                  }
                  . The server holds notebook version {
                    stale.actualVersion === null ? "not reported" : String(stale.actualVersion)
                  }
                  .
                </p>
                <p className={styles.statusLine}>{stale.message}</p>
                <p className={styles.statusLine}>
                  This panel will not send the selection again until you reload the notebook.
                </p>
                <button className={styles.button} onClick={model.reloadNotebook} type="button">
                  Reload the notebook
                </button>
              </div>
            )}
            {model.commit.kind === "failed" ? (
              <PanelFailure
                failure={model.commit.failure}
                onRetry={busy ? undefined : model.commitSelection}
                retryLabel="Send the selection again"
                title="The notebook selection could not be committed"
              />
            ) : null}
          </>
        )}
      </section>
    </section>
  );
}
