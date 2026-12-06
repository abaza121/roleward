/**
 * What this export deliberately leaves out.
 *
 * The panel states two omissions the contract itself makes, in the page's own words, and stops
 * there: submitted answer text is not part of the note because this render was made with
 * `include_submitted_answers` false, and the source manifest is metadata only, so it names sources
 * without redistributing a passage or private text. It never claims more than the artefact carries:
 * the page has no field describing what else a note may or may not contain, and it states no
 * completeness or quality judgement about the export.
 */
import { useId } from "react";
import type { JSX } from "react";
import styles from "./ExportPage.module.css";

/**
 * States what the artefact omits for privacy, and that the page claims nothing further.
 * @returns The labelled omissions panel.
 */
export function ExportOmissionPanel(): JSX.Element {
  const titleId = useId();

  return (
    <section className={styles.panel} aria-labelledby={titleId}>
      <h2 className={styles.panelTitle} id={titleId}>
        What this export leaves out
      </h2>
      <p className={styles.body}>
        <strong>Submitted answers.</strong> This render was requested without them:{" "}
        <code>include_submitted_answers</code> is false for the request that produced this note, and
        the route does not offer answer text at all. No answer you wrote is in the note or in its
        manifest.
      </p>
      <p className={styles.body}>
        <strong>Source text.</strong> The source manifest is metadata only — title, locator,
        publisher, snapshot version, fetch time, access state, rights and review state. It carries
        no passage, no excerpt and no private text beyond those facts, so the note names what was
        read without redistributing it.
      </p>
      <p className={styles.body}>
        Beyond these two omissions this page makes no claim. It does not judge whether the export
        covers everything the plan asked for, and it adds no completeness or quality judgement of
        its own: the sections, warnings and sources below are the render&rsquo;s own values, shown
        as the render published them.
      </p>
    </section>
  );
}
