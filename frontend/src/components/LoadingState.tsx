import type { JSX } from "react";
import styles from "./LoadingState.module.css";

/** Props of the loading indicator. */
export type LoadingStateProps = {
  /** What is being loaded, in sentence case, for example `Loading fixture metadata`. */
  label: string;
};

/**
 * Announces that one region is waiting for data.
 *
 * The wrapper is a polite live region, so a screen reader names what is loading once instead of
 * leaving the region silently blank. The animated dot is decorative and hidden from assistive
 * technology; the label is the only meaning, so nothing depends on motion or colour.
 * @param props Label describing the pending read.
 * @returns A status element for one pending region.
 */
export function LoadingState({ label }: LoadingStateProps): JSX.Element {
  return (
    <p className={styles.loading} role="status">
      <span className={styles.pulse} aria-hidden="true" />
      {label}
    </p>
  );
}
