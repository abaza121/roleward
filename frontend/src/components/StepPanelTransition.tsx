import { Component } from "react";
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

/** Props of the one panel that is really in the document. */
type LivePanelProps = {
  /** Identity of the panel rendered here; a change of it is the logical step change. */
  readonly panelKey: string;
  /** Whether this environment may cross-fade the change with the View Transitions API. */
  readonly crossFades: boolean;
  /** The caller's live panel for that key: its heading, fields and actions. */
  readonly children: ReactNode;
};

/**
 * Presents one panel of a guided flow and animates its arrival.
 *
 * The transition is presentation only. The panel is inserted, focusable, readable and clickable on
 * the frame it becomes the current one, and no action waits for motion: the animation changes only
 * opacity, and nothing is deferred behind an animation event.
 *
 * **Exactly one panel is in the document at any time, and it is always the caller's live subtree.**
 * The wrapper renders the panel it was given for the key that is current, so the step change and the
 * caller's own state change are one React commit: the outgoing content leaves the document on that
 * commit and cannot hold focus, stay in the tab order or stay in the accessibility tree, the two
 * panels' element ids never coexist, and the consumer's effects — a focus move to the destination
 * heading, most of all — run against the incoming panel that is really there. A re-render of the
 * same key keeps this panel's instance, and therefore the live field values inside it; a caller that
 * must keep a draft across steps keeps that draft above this wrapper. No copy of the caller's
 * children is ever rendered, held or replayed as the live tree, so no consumer handler can ever run
 * against a stale panel and write an old answer back into a draft.
 *
 * Two motion paths carry that same contract:
 *
 * - **Supported browser (View Transitions API).** The panel is replaced by the ordinary React commit
 *   and the browser is asked for the cross-fade at the one moment it can still see the outgoing
 *   panel: before that commit changes the document. Its old snapshot is therefore the real outgoing
 *   panel, with the reader's real field values, and its new snapshot is the real incoming panel, so
 *   no duplicate DOM copy, no duplicated id and no stale field value ever exists in the document.
 *   The browser paints that cross-fade itself, over the two real panels; the wrapper only supplies
 *   the panel's `view-transition-name`. Only one transition is started while one is playing, so a
 *   burst of step changes never stacks animations, and the panel changes on each of those commits
 *   regardless — the burst ends on the step it ended on whether or not the browser played anything.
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
      <LivePanel crossFades={crossFades} panelKey={activeKey}>
        {children}
      </LivePanel>
    </div>
  );
}

/**
 * The one panel in the document, which also asks the browser to cross-fade its replacement.
 *
 * A function component cannot run code between React producing its output and React changing the
 * document, and the View Transitions API only cross-fades a change it captured both sides of.
 * `getSnapshotBeforeUpdate` is the documented hook that runs at exactly that boundary: the document
 * still shows the panel about to be replaced, so calling the API there gives the browser the real
 * outgoing panel as its old snapshot, and React's own commit — not a deferred state update — supplies
 * the real incoming panel as its new one. The class therefore exists for its timing, not for state:
 * this is the same single-panel contract the fallback path has, with a cross-fade on top. React only
 * accepts that hook beside a `componentDidUpdate`, which this class defines as a no-op so the pair is
 * complete rather than reported as a lifecycle error.
 */
class LivePanel extends Component<LivePanelProps, Record<string, never>, null> {
  /**
   * The transition this panel started and has not yet seen finish.
   *
   * One at a time is enough. The panel is replaced on every commit whether or not a transition runs,
   * so a burst of changes already shows the newest answers; a second transition started during the
   * first would only be skipped by the browser, and starting none keeps the frame it is painting.
   */
  private playing: ViewTransition | null = null;

  /**
   * Starts the cross-fade of the panel that is about to leave.
   *
   * Runs before React changes the document, which is the only moment the outgoing panel is still
   * there for the browser to snapshot. The transition's own update callback changes nothing: by the
   * time the browser takes its new snapshot, this commit has already put the destination panel in
   * the document.
   * @param previous The props of the previous commit, whose key says whether the step changed.
   * @returns No remembered value; the document is read by the browser rather than by this component.
   */
  getSnapshotBeforeUpdate(previous: LivePanelProps): null {
    if (previous.panelKey !== this.props.panelKey) {
      this.crossFade();
    }
    return null;
  }

  /**
   * Completes the lifecycle pair React requires beside a snapshot hook.
   *
   * The pair is deliberate, not vestigial: `getSnapshotBeforeUpdate` may only be used by a component
   * that also defines this method, and React reports the unpaired definition as a lifecycle error
   * when it validates the component on its first mount. There is nothing to do after the commit — the
   * cross-fade was started before it and the browser paints over the document itself — so the body is
   * empty on purpose and the panel still changes on this commit. The snapshot argument is unused for
   * the same reason: nothing carried out of the previous document is read back here.
   */
  componentDidUpdate(): void {
    // Intentionally empty: the snapshot hook's work is the transition start, not a post-commit read.
  }

  /**
   * Renders the caller's live panel for the current key, and nothing beside it.
   *
   * The key restarts the fallback fade on a step change and keeps the same instance — with the same
   * live fields — when only the caller's data changed.
   * @returns The one panel in the document.
   */
  render(): ReactNode {
    return (
      <div key={this.props.panelKey} className={styles.panel} data-step-key={this.props.panelKey}>
        {this.props.children}
      </div>
    );
  }

  /**
   * Asks the browser to cross-fade the change this commit is making.
   *
   * The panel is not marked busy, inert or hidden while it plays: the cross-fade is painted over the
   * real panels, so focus, hit testing and the accessibility tree stay on the DOM the caller owns. A
   * browser that is already playing a transition, or an environment whose preference asks for
   * stillness, leaves the panel exactly where the commit put it.
   */
  private crossFade(): void {
    if (!this.props.crossFades || this.playing !== null) {
      return;
    }
    const transition = document.startViewTransition(() => undefined);
    this.playing = transition;
    void transition.finished
      .catch(() => undefined)
      .finally(() => {
        // A transition the browser skipped rejects as well, so the next step may animate again.
        if (this.playing === transition) {
          this.playing = null;
        }
      });
  }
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
