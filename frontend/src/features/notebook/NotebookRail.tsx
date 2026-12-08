import { useId } from "react";
import type { JSX, MouseEvent } from "react";
import { CitationAnchor } from "../../components/CitationAnchor";
import type { CitationRecord } from "../../components/CitationAnchor";
import type { NotebookSource } from "../../api/notebook";
import type { SessionView } from "../../api/client";
import type { LessonCitation } from "../../api/sessions";
import type { CitedSource } from "./citationSource";
import { citationLocator, citationRecord } from "./citationSource";
import { NotesPanel } from "./NotesPanel";
import styles from "./NotebookPage.module.css";

/** Props of the notebook rail. */
export type NotebookRailProps = {
  /** Journey whose private notes the panel reads and writes, from the caller's authorised scope. */
  readonly journeyId: string;
  /** The in-memory session view, or null when no session is presented. */
  readonly session: SessionView | null;
  /** Every source the notebook read lists, or null before that read settles. */
  readonly sources: readonly NotebookSource[] | null;
  /** The citations the pinned lesson declares, offered one click each. */
  readonly citations: readonly LessonCitation[];
  /** The lookup that names each citation's source from the two published records. */
  readonly sourceOf: (snapshotId: string) => CitedSource;
  /** Reads the stored passage for the citation the learner activated. */
  readonly onOpenCitation: (citation: LessonCitation, opener: HTMLElement | null) => void;
  /** Opens the drawer that prepares or re-researches this activity's pack and its selection. */
  readonly onOpenResearch: (event: MouseEvent<HTMLButtonElement>) => void;
  /** Opens the drawer that previews and confirms a private source. */
  readonly onOpenUpload: (event: MouseEvent<HTMLButtonElement>) => void;
};

/**
 * Renders the notebook rail: the `Sources` region and the `Your notes` region.
 *
 * **Sources.** The material this objective is taught from is listed with the metadata the notebook
 * read published — title, publisher, stored selection state and whether any passage is still
 * readable — and the citations the pinned lesson declares are listed under it. The lesson card
 * prints no inline markers, so this list is what keeps every validated citation one click away:
 * each entry is the shared keyboard-reachable marker, and activating it reads that citation's own
 * stored passage into the inspector. A citation the server did not validate keeps the shared
 * unavailable state rather than offering a control that could show no evidence.
 *
 * **Your notes.** The region is the private preparation panel: the journey's notes, newest first as
 * the server orders them, with the control that reads them, the composer that writes one and the
 * in-place edit of a listed note. It is a labelled region of its own rather than a placeholder, and
 * it repeats the product rule that a note is never treated as evidence.
 *
 * The rail is read-only with respect to the selection: changing it is a versioned write, so the
 * controls for it live in the research and selection drawer the rail opens.
 * @param props The journey and session, the notebook's sources, the lesson's citations, the lookup
 * and the three actions.
 * @returns The two labelled regions and their actions.
 */
export function NotebookRail({
  journeyId,
  session,
  sources,
  citations,
  sourceOf,
  onOpenCitation,
  onOpenResearch,
  onOpenUpload,
}: NotebookRailProps): JSX.Element {
  const sourcesTitleId = useId();
  const materialTitleId = useId();
  const citationsTitleId = useId();
  const notesTitleId = useId();

  return (
    <>
      <section aria-labelledby={sourcesTitleId} className={styles.railRegion}>
        <h2 className={styles.railTitle} id={sourcesTitleId}>
          Sources
        </h2>

        <section aria-labelledby={materialTitleId} className={styles.railSubregion}>
          <h3 className={styles.railSubtitle} id={materialTitleId}>
            Material for this activity
          </h3>
          {/* An unread notebook and an empty one are two states, and neither is drawn as a list. */}
          {sources === null ? (
            <p className={styles.notice}>The notebook has not been read yet.</p>
          ) : sources.length === 0 ? (
            <p className={styles.notice}>
              The notebook lists no source yet. Adding a private source is the way to give this
              activity its first one.
            </p>
          ) : (
            <ul className={styles.railList}>
              {sources.map((source) => (
                <li className={styles.railItem} key={source.snapshot.id}>
                  <p className={styles.railItemTitle}>{source.snapshot.title}</p>
                  <p className={styles.hint}>
                    {source.snapshot.publisher === null
                      ? "no publisher was published"
                      : source.snapshot.publisher}{" "}
                    ·{" "}
                    <span className={styles.badge}>
                      {source.selected ? "selected" : source.excluded ? "excluded" : "unrecorded"}
                    </span>{" "}
                    ·{" "}
                    <span className={styles.badge}>
                      {source.available ? "available" : "unavailable"}
                    </span>
                  </p>
                </li>
              ))}
            </ul>
          )}
        </section>

        <section aria-labelledby={citationsTitleId} className={styles.railSubregion}>
          <h3 className={styles.railSubtitle} id={citationsTitleId}>
            Citations in this activity
          </h3>
          {/* A lesson that cited nothing is a published state, not a missing list. */}
          {citations.length === 0 ? (
            <p className={styles.notice}>This lesson declares no citation.</p>
          ) : (
            <ul className={styles.citationList}>
              {citations.map((citation, index) => {
                const source = sourceOf(citation.snapshot_id);
                const record: CitationRecord | null =
                  citation.validation === "validated" ? citationRecord(citation, source) : null;
                return (
                  <li className={styles.citationItem} key={citation.span_id}>
                    <CitationAnchor
                      citation={record}
                      citationId={citation.span_id}
                      marker={index + 1}
                      onSelect={() => onOpenCitation(citation, focusedControl())}
                    />
                    {/* Published metadata only; the passage itself stays in the inspector. */}
                    <span className={styles.citationText}>
                      {source.title} — {citationLocator(citation, source)}
                    </span>
                  </li>
                );
              })}
            </ul>
          )}
        </section>

        <div className={styles.actions}>
          <button className={styles.button} onClick={onOpenUpload} type="button">
            Add a private source
          </button>
          <button className={styles.button} onClick={onOpenResearch} type="button">
            Research and selection
          </button>
        </div>
      </section>

      <section aria-labelledby={notesTitleId} className={styles.railRegion}>
        <h2 className={styles.railTitle} id={notesTitleId}>
          Your notes
        </h2>
        {/* The panel names its own states; the region keeps its heading, id and heading level. */}
        <NotesPanel journeyId={journeyId} session={session} />
      </section>
    </>
  );
}

/**
 * Reads the control that currently holds focus, when it is one.
 *
 * The shared citation marker hands its record back without the element that was activated, so the
 * focus ring is the record of which control started the read. Nothing is moved when no control is
 * focused: the drawer then closes and leaves focus where it already was rather than inventing a
 * target.
 * @returns The focused control, or null when focus rests on the document itself.
 */
function focusedControl(): HTMLElement | null {
  const active = document.activeElement;
  return active instanceof HTMLElement && active !== document.body ? active : null;
}
