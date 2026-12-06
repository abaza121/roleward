/**
 * Warnings the renderer raised, listed with their own code and message.
 *
 * The warnings are the render's own values and are shown verbatim, so a renderer that could not
 * include an objective, a resource or a source says so in the export rather than filling the gap.
 * This page neither filters, merges nor ranks them: one entry here is one warning the render
 * published, in the order it published them. When the list is empty the panel says that the render
 * reported no warning, because an empty panel and a clean render are different claims.
 */
import { useId } from "react";
import type { JSX } from "react";
import type { ExportWarning } from "../../api/export";
import styles from "./ExportPage.module.css";

/** Props of the warnings panel. */
export type ExportWarningsPanelProps = {
  /** Warnings exactly as the render published them; empty when it raised none. */
  readonly warnings: readonly ExportWarning[];
};

/**
 * Lists every warning with its code and message, or states that none were reported.
 * @param props The render's own warnings.
 * @returns The labelled warnings panel.
 */
export function ExportWarningsPanel({ warnings }: ExportWarningsPanelProps): JSX.Element {
  const titleId = useId();

  return (
    <section className={styles.panel} aria-labelledby={titleId}>
      <h2 className={styles.panelTitle} id={titleId}>
        Warnings this render raised
      </h2>
      <p className={styles.body}>
        A warning is the renderer saying what it could not include. Each is shown with the code and
        message it published, verbatim and unfiltered.
      </p>
      {/* An empty list is a statement about the render, not a blank panel. */}
      {warnings.length === 0 ? (
        <p className={styles.none}>The render reported no warning.</p>
      ) : (
        <ul className={styles.plainList}>
          {warnings.map((warning, index) => (
            // The list's identity is its emission position: two warnings may share a code.
            <li className={styles.warningRow} key={`${warning.code}:${String(index)}`}>
              <p className={styles.warningCode}>
                <code>{warning.code}</code>
              </p>
              <p className={styles.warningMessage}>{warning.message}</p>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
