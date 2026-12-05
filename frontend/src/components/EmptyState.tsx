import { useId } from "react";
import type { JSX, ReactNode } from "react";
import styles from "./EmptyState.module.css";

/** Props of one empty or disabled region. */
export type EmptyStateProps = {
  /** Heading that states what is absent or disabled; rendered as the region's `h2`. */
  title: string;
  /** Explanation of why the region is empty and what the reader can do about it. */
  children: ReactNode;
};

/**
 * Renders a region that has no content to show.
 *
 * It is a labelled section rather than an alarm: an empty response, a disabled feature and an
 * environment that does not serve a route are normal states, and each says which one it is instead
 * of looking like a failure. The heading is `h2` because the route's `h1` belongs to the page.
 * @param props Heading and explanation of the absent content.
 * @returns A labelled section describing the empty state.
 */
export function EmptyState({ title, children }: EmptyStateProps): JSX.Element {
  const headingId = useId();

  return (
    <section className={styles.empty} aria-labelledby={headingId}>
      <h2 className={styles.title} id={headingId}>
        {title}
      </h2>
      <div className={styles.body}>{children}</div>
    </section>
  );
}
