import type { JSX } from "react";
import styles from "./CitationAnchor.module.css";

/**
 * One authorised source passage a citation resolves to.
 *
 * Every member is display text and no member is a URL, so a citation has no path to a network
 * location and cannot be turned into an injected link. The record never carries the source's raw
 * bytes: it names the source, locates the passage and quotes it, which is what the reader needs.
 */
export type CitationRecord = {
  /** Published title of the source the passage belongs to. */
  sourceTitle: string;
  /** Human-readable locator inside that source, for example `Section 3, Recording the outcome`. */
  locator: string;
  /** The quoted passage the citation points at, exactly as the citation document stored it. */
  excerpt: string;
};

/**
 * One citation an answer declares.
 *
 * The record is absent when the citation document supplies no permitted passage for the identifier.
 * That is a visible state of the answer rather than an error: the renderer reports the missing
 * evidence instead of dropping the marker or inventing a target for it.
 */
export type CitationEntry = {
  /** Identifier the citation document names, for example `span:01a24276-7600-71e9-a083f932b7e2d623`. */
  citationId: string;
  /** Resolved record, or `null` when no authorised passage answers this identifier. */
  citation: CitationRecord | null;
};

/** Props of one citation marker. */
export type CitationAnchorProps = {
  /** Number the marker displays: the citation's position in the answer, counted from 1. */
  marker: number;
  /** Identifier the answer cites; shown in the unavailable state so the gap is identifiable. */
  citationId: string;
  /** Resolved record, or `null` when the citation is unknown or its source is unavailable. */
  citation: CitationRecord | null;
  /**
   * Opens the source panel for a resolved citation.
   *
   * Required rather than optional: a marker that cannot open anything would be a dead control, and
   * the unavailable state below is the only marker that intentionally carries no action.
   */
  onSelect: (citation: CitationRecord) => void;
};

/**
 * Renders one citation marker, or the explicit state of a citation that has no source.
 *
 * A resolved citation is a `<button>`, so it is reachable with the keyboard, shows a focus ring and
 * has an accessible name that carries the source title and the locator. Activating it hands the
 * record to the caller's source panel.
 *
 * An unknown or unavailable citation is plain text: the marker keeps its number, the words "source
 * unavailable" state the problem, and the identifier follows so the gap can be reported. It is not
 * a disabled button and not a link to nowhere, because both would suggest evidence that does not
 * exist; the wording, not the colour, is what distinguishes the two states.
 * @param props Marker number, citation identifier, resolved record and selection handler.
 * @returns A resolved citation button, or the unavailable citation's text.
 */
export function CitationAnchor({
  marker,
  citationId,
  citation,
  onSelect,
}: CitationAnchorProps): JSX.Element {
  if (citation === null) {
    return (
      <span className={styles.unavailable}>
        <span className={styles.unavailableMarker}>{marker}</span>
        <span className={styles.unavailableText}>
          source unavailable (<span className={styles.identifier}>{citationId}</span>)
        </span>
      </span>
    );
  }

  return (
    <button
      className={styles.anchor}
      type="button"
      title={`${citation.sourceTitle}: ${citation.locator}`}
      aria-label={`Source ${marker}: ${citation.sourceTitle}, ${citation.locator}`}
      onClick={() => onSelect(citation)}
    >
      {marker}
    </button>
  );
}
