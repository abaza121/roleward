import type { JSX, ReactNode } from "react";
import { useMediaQuery } from "./useMediaQuery";
import styles from "./StepPanelTransition.module.css";

/**
 * The query the wrapper reads to skip motion entirely.
 *
 * The stylesheet also guards its animation with this media query; reading it here as well makes the
 * change explicit and lets a test prove the immediate path without a layout engine.
 */
const REDUCED_MOTION_QUERY = "(prefers-reduced-motion: reduce)";

/** The direction of travel between two steps. */
export type StepPanelDirection = "forward" | "back";

/** Props of the panel swap wrapper. */
export type StepPanelTransitionProps = {
  /**
   * Identity of the panel that is current now.
   *
   * A change of key is the logical step change. The wrapper renders one panel, so it never holds a
   * second interactive tree and never waits for an animation event before the destination content is
   * usable.
   */
  readonly activeKey: string;
  /** The panel of that key, with its heading, fields and actions already in place. */
  readonly children: ReactNode;
  /** Which way the flow moved; `forward` is the default. It only changes the direction of travel. */
  readonly direction?: StepPanelDirection;
  /**
   * Optional sentence describing the logical step change, announced politely.
   *
   * The wrapper renders a `role="status"` region for it, so a caller that wants the change announced
   * passes a sentence such as `Step 2 of 4: Skills`. A caller that omits it owns the announcement:
   * the region stays empty and nothing is read.
   */
  readonly statusMessage?: string;
};

/**
 * Presents one panel of a guided flow and animates its arrival.
 *
 * The transition is presentation only. The panel is inserted, focusable, readable and clickable on
 * the frame its key becomes active, and the animation changes only opacity and a 4 px offset, so
 * rapid key changes replace each other cleanly and no action ever waits for it. The total motion is
 * 180 ms, inside the 160–220 ms budget, and it needs no animation API: it is a CSS fade, so a
 * browser without the View Transitions API behaves exactly like one with it. Under
 * `prefers-reduced-motion: reduce` the new panel appears with no animation at all.
 *
 * **The outgoing panel is removed rather than kept.** A frozen second copy would show the answers as
 * they were when the step opened — the live form state stays in the mounted instance — and while it
 * was in the document it would repeat the panel's element ids, which breaks the `htmlFor` and
 * `aria-labelledby` links of the live panel for the length of the fade. The wrapper therefore
 * renders the active panel only: the outgoing content leaves the document on the frame the key
 * changes, so it cannot hold focus, stay in the tab order or stay in the accessibility tree, and the
 * motion is the incoming panel's fade in the direction of travel. This is the CSS-only fallback
 * `tasks/plan-ux.md` allows, and it holds whether or not the View Transitions API exists. A caller
 * that must keep a draft across steps keeps that draft above this wrapper.
 * @param props The active key, its panel, the direction of travel and an optional announcement.
 * @returns The active panel together with its optional polite status region.
 */
export function StepPanelTransition({
  activeKey,
  children,
  direction = "forward",
  statusMessage,
}: StepPanelTransitionProps): JSX.Element {
  const reducesMotion = useMediaQuery(REDUCED_MOTION_QUERY);

  return (
    <div
      className={styles.root}
      data-direction={direction}
      data-motion={reducesMotion ? "none" : "full"}
    >
      {/* The panel exists before the first change, so its message is announced rather than inserted. */}
      <p className={styles.status} role="status">
        {statusMessage ?? ""}
      </p>
      {/*
        The key mounts each logical step once, which restarts the CSS fade, and a re-render of the
        same key keeps the panel's instance and the live form data inside it.
      */}
      <div key={activeKey} className={styles.panel} data-step-key={activeKey}>
        {children}
      </div>
    </div>
  );
}
