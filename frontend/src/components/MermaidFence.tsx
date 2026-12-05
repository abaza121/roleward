import type { JSX } from "react";
import styles from "./MermaidFence.module.css";

/** Props of the inert diagram fence. */
export type MermaidFenceProps = {
  /** Fenced diagram source exactly as the response carried it; untrusted text, never markup. */
  source: string;
};

/**
 * Shows a Mermaid diagram as its source text, with the reason it is not drawn.
 *
 * At this milestone there is no diagram renderer: Mermaid can carry `click` directives and other
 * interactive content, and a strict render policy — a validated block, `securityLevel: 'strict'`,
 * size and time limits, `click` suppression and an iframe sandbox — is a design task of its own
 * (ADR-006). Rendering the source as inert text keeps the seam, tells the reader why the diagram is
 * missing, and leaves no parser, no dynamic import and no iframe in the browser bundle.
 *
 * The source is a React text child, so it is escaped by React: a Mermaid block that contains HTML
 * stays visible text instead of becoming an element. The block is a tab stop for the same reason a
 * fenced code block is: a long diagram line scrolls inside it, and scrolling must not need a pointer.
 * @param props The fenced source to display.
 * @returns A notice followed by the diagram source in a preformatted block.
 */
export function MermaidFence({ source }: MermaidFenceProps): JSX.Element {
  return (
    <div className={styles.fence}>
      <p className={styles.notice}>
        Diagram renderer not enabled. This build shows the Mermaid source as text; nothing in it is
        interpreted or run.
      </p>
      <pre className={styles.source} tabIndex={0}>
        <code>{source}</code>
      </pre>
    </div>
  );
}
