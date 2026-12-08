/**
 * The one alert both plan write regions render when the server refuses a request.
 *
 * A refusal is not a partial success, so the panel is a bordered alert that takes focus when it
 * mounts: the learner meets the reason before returning to the control below it. The heading and the
 * facts are the caller's, and every panel states in its own words that nothing was written — this
 * component never decides how much of the refusal to explain.
 *
 * The focus move happens on mount, so a page must mount the panel exactly once per answer: a region
 * that re-rendered the same refusal would move focus again while the reader is reading it.
 */
import { useEffect, useRef } from "react";
import type { JSX, ReactNode } from "react";
import styles from "./PlanPage.module.css";

/** Props of the shared refusal panel. */
export type PlanRefusalProps = {
  /** Heading naming what was refused and what was not written. */
  readonly title: string;
  /** The facts of the refusal, its explanation and its recovery actions. */
  readonly children: ReactNode;
};

/**
 * Renders one refusal as an alert that takes focus.
 * @param props The heading and the refusal's own facts and actions.
 * @returns The focusable alert panel.
 */
export function PlanRefusal({ title, children }: PlanRefusalProps): JSX.Element {
  const alertRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    alertRef.current?.focus();
  }, []);

  return (
    <div className={styles.alert} ref={alertRef} role="alert" tabIndex={-1}>
      <h3 className={styles.alertTitle}>{title}</h3>
      {children}
    </div>
  );
}
