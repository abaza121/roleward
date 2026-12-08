/**
 * The metadata one citation's source is described by, taken only from published records.
 *
 * Two records publish a snapshot's metadata: the notebook read, which lists the snapshots the
 * stored selection holds with their `selected`/`excluded` state, and a pack preparation, which
 * lists the sources the runtime assessed for this activity. This module reads them in that order
 * and never fills a gap with a guess: a field neither record publishes stays `null`, and a snapshot
 * neither record names is reported as unlisted rather than presented as a source with unknown
 * values.
 *
 * The citation marker's accessible name and the inspector's facts both come from here, so the
 * marker and the inspector can never disagree about which source a passage belongs to. The passage
 * text itself is deliberately absent: it is read from the server for one span at a time, and only
 * the inspector shows it.
 */
import type { CitationRecord } from "../../components/CitationAnchor";
import type {
  NotebookDocument,
  PackPreparation,
  SourceSnapshot,
} from "../../api/notebook";
import type { LessonCitation } from "../../api/sessions";
import type { SelectionChoice } from "./notebookSelection";

/** One source a citation names, with the metadata the read or the pack published for it. */
export type CitedSource = {
  /** Published title, or the fixed unlisted label when neither record names the snapshot. */
  readonly title: string;
  /** Published snapshot locator, or null when neither record names the snapshot. */
  readonly locator: string | null;
  /** Published publisher, or null when the record publishes none or names no snapshot. */
  readonly publisher: string | null;
  /** Published capture instant, or null when the record publishes none. */
  readonly fetchedAt: string | null;
  /** Whether the content could be read at all, or null when nothing was published. */
  readonly accessState: SourceSnapshot["access_state"] | null;
  /** What may be stored and shown, or null when nothing was published. */
  readonly reusePolicy: SourceSnapshot["reuse_policy"] | null;
  /** Stored source version the snapshot captured, or null when nothing was published. */
  readonly sourceVersion: number | null;
  /** Scope of the record, or null when nothing was published. */
  readonly visibility: SourceSnapshot["visibility"] | null;
  /** The notebook's stored choice for this snapshot, or null when the read does not list it. */
  readonly selection: SelectionChoice | null;
  /** True when the notebook read itself lists this snapshot. */
  readonly listed: boolean;
  /** The published snapshot metadata, or null when neither record names the snapshot. */
  readonly snapshot: SourceSnapshot | null;
};

/** Looks one cited source up by the `snapshot_id` its citation carries. */
export type CitedSourceLookup = (snapshotId: string) => CitedSource;

/** Fixed title the marker and the inspector show for a snapshot neither record names. */
export const UNLISTED_SOURCE_TITLE = "Source not listed in your notebook";

/** Fixed sentence the inspector shows when neither record publishes a field. */
export const UNPUBLISHED_METADATA = "the notebook read and the pack published no value";

/**
 * Reads the notebook's stored choice for one listed source.
 * @param source One source the notebook read returned.
 * @returns `selected`, `excluded`, or null when the view names neither list.
 */
function selectionOf(source: NotebookDocument["sources"][number]): SelectionChoice | null {
  if (source.selected) {
    return "selected";
  }
  if (source.excluded) {
    return "excluded";
  }
  return null;
}

/**
 * Builds the citation-facing description of one published snapshot.
 * @param snapshot Snapshot metadata one of the two records published.
 * @param selection The notebook's stored choice, or null when the read does not list the snapshot.
 * @param listed Whether the notebook read itself names this snapshot.
 * @returns The cited-source description.
 */
function fromSnapshot(
  snapshot: SourceSnapshot,
  selection: SelectionChoice | null,
  listed: boolean,
): CitedSource {
  return {
    title: snapshot.title,
    locator: snapshot.locator,
    publisher: snapshot.publisher ?? null,
    fetchedAt: snapshot.fetched_at,
    accessState: snapshot.access_state,
    reusePolicy: snapshot.reuse_policy,
    sourceVersion: snapshot.version,
    visibility: snapshot.visibility,
    selection,
    listed,
    snapshot,
  };
}

/**
 * Builds the description of a snapshot neither record names.
 * @returns A description whose every published field is null and whose title states the gap.
 */
function unlisted(): CitedSource {
  return {
    title: UNLISTED_SOURCE_TITLE,
    locator: null,
    publisher: null,
    fetchedAt: null,
    accessState: null,
    reusePolicy: null,
    sourceVersion: null,
    visibility: null,
    selection: null,
    listed: false,
    snapshot: null,
  };
}

/**
 * Builds the lookup two resources supply to every citation marker and the inspector.
 *
 * The notebook read wins when it lists the snapshot, because it is the record that carries the
 * stored selection state; the pack's own snapshot is the fallback for a source the notebook no
 * longer lists, and it contributes no selection state rather than an inferred one.
 * @param options The notebook read and the pack preparation, either of which may be absent.
 * @returns A lookup that never invents a field.
 */
export function citedSourceLookup(options: {
  readonly notebook: NotebookDocument | null;
  readonly pack: PackPreparation | null;
}): CitedSourceLookup {
  const listed = new Map(
    (options.notebook?.sources ?? []).map((source) => [source.snapshot.id, source] as const),
  );
  const assessed = new Map(
    (options.pack?.sources ?? []).map((source) => [source.snapshot.id, source.snapshot] as const),
  );
  return (snapshotId: string): CitedSource => {
    const viewed = listed.get(snapshotId);
    if (viewed !== undefined) {
      return fromSnapshot(viewed.snapshot, selectionOf(viewed), true);
    }
    const packed = assessed.get(snapshotId);
    return packed === undefined ? unlisted() : fromSnapshot(packed, null, false);
  };
}

/**
 * Reads the display locator one citation marker and the inspector show.
 *
 * The citation's own display locator wins, because it locates the passage rather than the whole
 * source; the snapshot locator and finally the span identifier are the published fallbacks, so the
 * marker always names something the server sent.
 * @param citation The citation the answer declares.
 * @param source The source description the lookup built.
 * @returns A display locator, never an invented one.
 */
export function citationLocator(citation: LessonCitation, source: CitedSource): string {
  return citation.display_locator ?? source.locator ?? citation.span_id;
}

/**
 * Builds the citation record the shared marker renders.
 *
 * The record's `excerpt` is empty on purpose: the chat transcript and the lesson body never carry
 * passage text, so the one place a stored excerpt appears is the inspector that reads it for the
 * marker's own span. The record's title and locator are the published values from the lookup.
 * @param citation The citation the answer declares.
 * @param source The source description the lookup built.
 * @returns The record the shared `CitationAnchor` displays and hands to the selection handler.
 */
export function citationRecord(citation: LessonCitation, source: CitedSource): CitationRecord {
  return {
    sourceTitle: source.title,
    locator: citationLocator(citation, source),
    excerpt: "",
  };
}
