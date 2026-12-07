import { useCallback, useEffect, useId, useRef, useState } from "react";
import type { JSX, KeyboardEvent, ReactNode } from "react";
import { useMediaQuery } from "./useMediaQuery";
import styles from "./PrimaryNavigation.module.css";

/**
 * The viewport query the shell treats as narrow.
 *
 * It restates the `max-width: 48rem` breakpoint `Layout.module.css` collapses its grid at, because
 * the drawer is a behavioural change and cannot be expressed in CSS alone: the panel leaves the
 * document while it is closed, and focus has to move into it when it opens. One value, written
 * once, so the stylesheet and the behaviour cannot disagree.
 */
export const NARROW_VIEWPORT_QUERY = "(max-width: 48rem)";

/** Accessible name of the shell's one navigation landmark, at every viewport and in every state. */
const NAV_LABEL = "Main";

/** Accessible name of the drawer's panel, which is what a reader is told when focus enters it. */
const PANEL_LABEL = "Main menu";

/** Name of the one control that opens the drawer on a narrow viewport. */
const OPENER_LABEL = "Open the main menu";

/** Name of the control that closes the drawer; it is the first control inside the panel. */
const CLOSE_LABEL = "Close the main menu";

/** Props of the shell's navigation. */
export type PrimaryNavigationProps = {
  /**
   * The labelled destination groups in the order the rail lists them. Each group is a heading and a
   * list of entries, and the last group also holds the account control, so the sign-out button stays
   * the final control of the landmark.
   */
  readonly children: ReactNode;
};

/**
 * The shell's navigation: the rail above the breakpoint and a drawer below it.
 *
 * **One landmark, two shapes.** The `nav` element named "Main" is always in the document, so a
 * screen-reader landmark jump and every existing browser assertion find the same navigation at every
 * width. Above the breakpoint it renders exactly the stacked groups of destinations it is handed.
 * Below it, the groups are not a long column of every destination: one control opens a panel holding
 * the same groups, and the panel leaves the document while it is closed, so its links are neither
 * focusable nor announced before the reader asks for them.
 *
 * **Focus moves in, and comes back.** Opening moves focus to the panel's close control, so the
 * reader lands inside the drawer with Escape one key away. Closing it — by Escape, by the close
 * control, or because the drawer is no longer the narrow shape — returns focus to the opener when
 * focus was inside the panel. Following a destination closes the drawer without moving focus,
 * because the shell already moves focus to the new page's own heading and taking it back to an
 * opener would undo that.
 *
 * **No focus trap.** Tab and Shift+Tab walk out of the panel into the page in document order, which
 * keeps every control reachable; the panel is a disclosure, not a modal, and it does not claim to be
 * one. `aria-expanded` and `aria-controls` state its state on the opener, so the state is carried by
 * an attribute as well as by the marker glyph.
 *
 * **Reduced motion is the default.** The panel is shown and hidden with the `hidden` attribute, so
 * no animation is needed to make the change understandable and none is added that a reduced-motion
 * preference would have to remove. Nothing here blocks input while it settles.
 * @param props The labelled destination groups the shell renders inside the navigation.
 * @returns The navigation landmark in its wide or narrow shape.
 */
export function PrimaryNavigation({ children }: PrimaryNavigationProps): JSX.Element {
  const narrow = useMediaQuery(NARROW_VIEWPORT_QUERY);
  const [open, setOpen] = useState(false);
  const panelId = `${useId()}-panel`;
  const navRef = useRef<HTMLElement>(null);
  const openerRef = useRef<HTMLButtonElement>(null);
  const closeRef = useRef<HTMLButtonElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);
  const focusWasInPanel = useRef(false);

  /*
   * The drawer is only ever open on a narrow viewport. Deriving it instead of closing it from an
   * effect means a reader who widens the window does not run a state update after the paint that
   * would already have rendered the rail: the shape and the state cannot disagree for a frame.
   */
  const drawerOpen = narrow && open;

  /**
   * Closes the drawer, returning focus to the opener when the reader was inside the panel.
   *
   * The check reads the document's focused element rather than tracking every focus event, so the
   * move happens exactly when it would otherwise strand a keyboard user: a reader who left the panel
   * with Tab is not pulled back, and a reader who followed a destination keeps the heading focus the
   * shell gives them.
   * @param returnFocus Whether a focus inside the panel should return to the opener.
   */
  const close = useCallback((returnFocus: boolean): void => {
    setOpen(false);
    if (!returnFocus) {
      return;
    }
    const panel = panelRef.current;
    const active = document.activeElement;
    if (panel !== null && active !== null && panel.contains(active)) {
      openerRef.current?.focus();
    }
  }, []);

  /**
   * Opens the drawer.
   *
   * Focus is moved by the effect below rather than here, because the panel is not in the document
   * until the state change has been committed and focusing a node that is not rendered does nothing.
   */
  const openDrawer = useCallback((): void => {
    focusWasInPanel.current = false;
    setOpen(true);
  }, []);

  /**
   * Toggles the drawer from the one opener.
   *
   * A second activation closes it, so the control a reader used to open the drawer also closes it
   * without reaching for Escape.
   */
  const toggleDrawer = useCallback((): void => {
    if (drawerOpen) {
      close(true);
      return;
    }
    openDrawer();
  }, [close, drawerOpen, openDrawer]);

  // Moving focus into the panel is part of opening it, not a decoration: the drawer's first control
  // is the close control, so Escape and Tab both start from a place the reader can understand.
  // The effect follows `drawerOpen`, not `open`: a stale `open` kept from before a widening would
  // otherwise pull focus into a panel that is not rendered. `focus()` is an external side effect,
  // not state, so nothing re-renders from it.
  useEffect(() => {
    if (!drawerOpen) {
      return;
    }
    (closeRef.current ?? panelRef.current)?.focus();
  }, [drawerOpen]);

  // A wide viewport renders the rail instead of the panel, so a panel that held focus is gone. The
  // reader is moved to their own destination in the rail rather than left on the document body, and
  // the landmark is the fallback for a session with no marked entry. `open` is not reset here: it is
  // derived against `narrow` above, so the rail simply renders and no state update is needed.
  useEffect(() => {
    if (narrow || !focusWasInPanel.current) {
      return;
    }
    focusWasInPanel.current = false;
    const current = navRef.current?.querySelector<HTMLElement>('[aria-current="page"]') ?? null;
    (current ?? navRef.current)?.focus();
  }, [narrow]);

  /**
   * Handles the keys the drawer owns.
   *
   * Escape closes the drawer and returns focus to the opener. No other key is intercepted, so Tab
   * order, Enter on a link and the skip link keep behaving as the browser makes them behave.
   * @param event Key press inside the navigation landmark.
   */
  const onKeyDown = useCallback(
    (event: KeyboardEvent<HTMLElement>): void => {
      if (event.key !== "Escape" || !drawerOpen) {
        return;
      }
      event.stopPropagation();
      close(true);
    },
    [close, drawerOpen],
  );

  /**
   * Closes the drawer after one of its own entries is activated.
   *
   * Focus is deliberately left where the activation puts it: following a destination makes the shell
   * move focus to the new page's heading, and returning it to the opener here would undo that. The
   * drawer closes either way, so the page a reader arrives at is not still covered by a menu it has
   * already used.
   */
  const onEntryActivated = useCallback((): void => {
    close(false);
  }, [close]);

  if (!narrow) {
    return (
      <nav className={styles.nav} aria-label={NAV_LABEL} ref={navRef} tabIndex={-1}>
        <div className={styles.groups}>{children}</div>
      </nav>
    );
  }

  return (
    <nav className={styles.nav} aria-label={NAV_LABEL} onKeyDown={onKeyDown} ref={navRef}>
      <button
        aria-controls={panelId}
        aria-expanded={drawerOpen}
        className={styles.opener}
        onClick={toggleDrawer}
        ref={openerRef}
        type="button"
      >
        {OPENER_LABEL}
      </button>
      <div
        aria-label={PANEL_LABEL}
        className={styles.panel}
        hidden={!drawerOpen}
        id={panelId}
        onBlur={(event) => {
          // Leaving the panel by any route — Tab out, a click elsewhere — clears the record, so the
          // viewport-change restore only runs for a reader the change would actually strand.
          if (!event.currentTarget.contains(event.relatedTarget)) {
            focusWasInPanel.current = false;
          }
        }}
        onClick={onEntryActivated}
        onFocus={() => {
          focusWasInPanel.current = true;
        }}
        ref={panelRef}
        role="group"
        tabIndex={-1}
      >
        <button
          className={styles.close}
          onClick={() => {
            close(true);
          }}
          ref={closeRef}
          type="button"
        >
          {CLOSE_LABEL}
        </button>
        <div className={styles.groups}>{children}</div>
      </div>
    </nav>
  );
}
