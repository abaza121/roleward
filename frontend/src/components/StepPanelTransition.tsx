import { useLayoutEffect, useRef, useState } from "react";
import type { JSX, ReactNode } from "react";
import { flushSync } from "react-dom";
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
 * One panel together with the key it belongs to.
 *
 * Keeping the content with its key is what lets the wrapper hold the outgoing panel for the single
 * frame a view transition needs without ever pairing one step's key with another step's fields.
 */
type PanelContent = {
  /** The key the content was rendered under. */
  readonly key: string;
  /** The content the caller passed for that key. */
  readonly children: ReactNode;
};

/**
 * Presents one panel of a guided flow and animates its arrival.
 *
 * The transition is presentation only. The panel is inserted, focusable, readable and clickable on
 * the frame it becomes the current one, and no action waits for motion: the animation changes only
 * opacity and a 4 px offset, and nothing is deferred behind an animation event.
 *
 * **Exactly one panel is in the document at any time.** The wrapper renders the active panel only, so
 * the outgoing content cannot hold focus, stay in the tab order or stay in the accessibility tree,
 * and its element ids never coexist with the incoming panel's, which would break the `htmlFor` and
 * `aria-labelledby` links of the live form. A re-render of the same key keeps this panel's instance,
 * and therefore the live field values inside it; a caller that must keep a draft across steps keeps
 * that draft above this wrapper.
 *
 * Two motion paths carry that same contract:
 *
 * - **Supported browser (View Transitions API).** The previously committed panel is held for the
 *   pre-paint commit, then the key and its content are swapped together inside
 *   `document.startViewTransition`'s update callback. The browser snapshots the real outgoing panel
 *   and cross-fades it into the real incoming one, so no duplicate DOM copy, no duplicated id and no
 *   stale field value ever exists in the document. Only one transition is started per window and its
 *   callback reads the newest requested panel, so a burst of step changes animates once into the step
 *   the burst ended on instead of replaying the steps it passed through.
 * - **CSS fallback (no View Transitions API, and every test environment).** The panel changes on the
 *   key's own commit, and the incoming panel fades in through a 180 ms CSS animation that the
 *   `prefers-reduced-motion: no-preference` query guards. No part of the step change depends on an
 *   animation API.
 *
 * Under `prefers-reduced-motion: reduce` neither path animates, and the panel still changes on the
 * key's own commit.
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
  const crossFades = !reducesMotion && supportsViewTransitions();

  // The panel the caller asked for on this render.
  const requested: PanelContent = { key: activeKey, children };

  // The panel that is really in the document. It lags the request only on the view transition path.
  const [committed, setCommitted] = useState<PanelContent>(requested);

  // The newest request, read from the transition callback so a burst lands on the step it ended on.
  const latest = useRef<PanelContent>(requested);

  // The key of the transition already waiting to swap, so one change never starts a second one.
  const starting = useRef<string | null>(null);

  // The previous panel is held only while a supported transition is about to swap it out.
  const holdsPrevious = crossFades && committed.key !== activeKey;
  const shown = holdsPrevious ? committed : requested;

  // On the CSS path nothing has to be held: the panel already changed on this commit, so the record
  // of what is in the document is brought up to date during the render that changed it. This is the
  // state adjustment React documents for keeping a previous value, and it re-renders before the DOM
  // is touched, so no step is ever painted twice and no field is remounted.
  if (!holdsPrevious && committed.key !== activeKey) {
    setCommitted(requested);
  }

  // Record the request before the swap effect below reads it on the same commit.
  useLayoutEffect(() => {
    latest.current = requested;
  });

  useLayoutEffect(() => {
    if (committed.key === activeKey) {
      // Same step: the panel keeps its instance, so a draft inside it is never discarded.
      return;
    }
    if (starting.current !== null) {
      // A transition is already waiting; its callback reads the newest request, so starting another
      // would only be skipped by the browser and cost the frame the reader is looking at.
      return;
    }
    starting.current = activeKey;
    document.startViewTransition(() => {
      try {
        // Reading the newest request here is what collapses a burst of changes into one visible swap.
        flushSync(() => {
          setCommitted(latest.current);
        });
      } finally {
        // A consumer that throws while rendering must not leave the wrapper unable to swap again.
        starting.current = null;
      }
    });
  }, [activeKey, committed, crossFades]);

  return (
    <div
      className={styles.root}
      data-direction={direction}
      data-motion={reducesMotion ? "none" : "full"}
      data-transition={crossFades ? "view" : "css"}
    >
      {/* The panel exists before the first change, so its message is announced rather than inserted. */}
      <p className={styles.status} role="status">
        {statusMessage ?? ""}
      </p>
      {/*
        The key mounts each logical step once, which restarts the CSS fade, and a re-render of the
        same key keeps the panel's instance and the live form data inside it. On the view transition
        path the key and the content are swapped together, never one ahead of the other.
      */}
      <div key={shown.key} className={styles.panel} data-step-key={shown.key}>
        {shown.children}
      </div>
    </div>
  );
}

/**
 * Reports whether the browser offers the same-document View Transitions API.
 *
 * The check is made per render rather than once, so an environment that adds the API still gets the
 * path it actually supports. jsdom, where the member does not exist, reports `false`, so every test
 * exercises the CSS fallback unless it installs the API itself.
 * @returns True when `document.startViewTransition` is callable.
 */
function supportsViewTransitions(): boolean {
  return typeof document !== "undefined" && typeof document.startViewTransition === "function";
}
