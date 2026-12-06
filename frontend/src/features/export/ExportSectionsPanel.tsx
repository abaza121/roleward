/**
 * Section presence of the exported note.
 *
 * All eight named sections are listed, in the contract's order, and each is marked present or absent
 * from the render's own `sections` list. An absent section is stated as absent and nothing is written
 * in its place: no summary, no placeholder and no count of how many sections arrived, because a
 * count would read as a completeness verdict this client cannot make.
 */
import { useId } from "react";
import type { JSX } from "react";
import type { PlanSectionContent } from "../../api/export";
import { sectionPresence } from "./exportSections";
import styles from "./ExportPage.module.css";

/** Props of the section panel. */
export type ExportSectionsPanelProps = {
  /** Sections exactly as the render published them, possibly fewer than eight. */
  readonly sections: readonly PlanSectionContent[];
};

/**
 * Lists the eight named sections and marks each one present or absent.
 * @param props The render's own sections.
 * @returns The labelled section panel.
 */
export function ExportSectionsPanel({ sections }: ExportSectionsPanelProps): JSX.Element {
  const titleId = useId();
  const rows = sectionPresence(sections);

  return (
    <section className={styles.panel} aria-labelledby={titleId}>
      <h2 className={styles.panelTitle} id={titleId}>
        The eight sections of the note
      </h2>
      <p className={styles.body}>
        The note is published with eight named sections. Each is listed here with what this render
        carried: an absent section is stated as absent and is never written for.
      </p>
      <ul className={styles.plainList}>
        {rows.map((row) => (
          <li className={styles.sectionRow} key={row.section}>
            <span className={styles.sectionName}>{row.label}</span>
            <span className={row.present ? styles.sectionPresent : styles.sectionAbsent}>
              {row.present
                ? "Present in this artefact"
                : "Absent from this artefact; nothing is filled in for it."}
            </span>
          </li>
        ))}
      </ul>
    </section>
  );
}
