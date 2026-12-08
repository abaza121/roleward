/**
 * The preview of the note a render committed.
 *
 * The Markdown is the artefact's own `markdown` member, rendered through the application's one
 * sanitised pipeline: raw HTML is dropped, links are restricted to the allowlisted schemes, GFM is
 * enabled and a Mermaid fence stays inert source text under the project's existing fence policy.
 * Nothing here re-renders the note or asks the server for a second document, so what a reader
 * previews is what a download returns.
 *
 * The region is bounded and scrolls inside itself, and it is a tab stop: a note longer than a
 * screen must scroll by keyboard, so focus lands on the region and the arrow keys move it. Its
 * heading is inside the scroll container, which is why the region is the scrollable element rather
 * than a wrapper around it.
 *
 * **The artefact's own heading stays the artefact's.** The note opens with its own top-level title
 * (`# Journey export` in the engine's notes), and that heading is rendered inside this region
 * exactly as the render published it. The page does not strip or demote it, because rewriting the
 * committed Markdown to fit the page's outline would make the preview a different document from the
 * file the download returns. The page's own top-level heading is therefore the one that labels this
 * page, and the artefact's headings below it are content of the previewed document.
 */
import { useId } from "react";
import type { JSX } from "react";
import { MarkdownView } from "../../components/MarkdownView";
import styles from "./ExportPage.module.css";

/** Props of the preview region. */
export type ExportPreviewProps = {
  /** The committed artefact's Markdown, exactly as the render published it. */
  readonly markdown: string;
};

/**
 * Renders the committed note inside a bounded, keyboard-scrollable region.
 * @param props The artefact's Markdown.
 * @returns The labelled preview region.
 */
export function ExportPreview({ markdown }: ExportPreviewProps): JSX.Element {
  const titleId = useId();

  return (
    <section
      className={styles.preview}
      aria-labelledby={titleId}
      tabIndex={0}
    >
      <h2 className={styles.panelTitle} id={titleId}>
        Preview of the committed note
      </h2>
      <p className={styles.body}>
        This is the Markdown the render filed, not a second rendering. The region scrolls inside
        itself: focus it and use the arrow keys when the note runs past the box. Raw HTML stays
        disabled, and a Mermaid diagram stays its source text under this build&rsquo;s fence policy.
      </p>
      <MarkdownView markdown={markdown} />
    </section>
  );
}
