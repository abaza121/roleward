import { useCallback, useEffect, useRef } from "react";
import type { JSX, KeyboardEvent, ReactNode } from "react";
import styles from "./Drawer.module.css";

/** Props of one drawer. */
export type DrawerProps = {
  /** Accessible name of the dialog, for example `Research and selection`. */
  readonly label: string;
  /** Accessible name of the drawer's one close control, for example `Close the sources drawer`. */
  readonly closeLabel: string;
  /**
   * The control that opened the drawer.
   *
   * Focus returns here when the drawer leaves the document, which keeps a keyboard user on the
   * control they used instead of dropping them onto the document body. The caller records the
   * element it activated, so a drawer with several openers returns to the right one.
   */
  readonly opener: HTMLElement | null;
  /** Closes the drawer; the caller stops rendering it and the opener regains focus. */
  readonly onClose: () => void;
  /** The drawer's own content, which supplies its headings. */
  readonly children: ReactNode;
};

/**
 * Elements a Tab press may move focus to inside the panel, in document order.
 *
 * Disabled controls are excluded because the browser does not stop on them, and a `tabindex="-1"`
 * element is excluded because it is reachable programmatically only.
 */
const FOCUSABLE =
  'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), ' +
  'textarea:not([disabled]), summary, [tabindex]:not([tabindex="-1"])';

/**
 * Reads the panel's own currently rendered tab stops.
 * @param panel The dialog element, or null when it is not mounted.
 * @returns Every focusable descendant that is not inside a hidden region.
 */
function focusable(panel: HTMLElement | null): readonly HTMLElement[] {
  if (panel === null) {
    return [];
  }
  return [...panel.querySelectorAll<HTMLElement>(FOCUSABLE)].filter(
    (element) => element.closest("[hidden]") === null,
  );
}

/**
 * Renders one labelled drawer over the page: the source upload, the notebook's research and
 * selection panel, the plan's activity list and the source inspector.
 *
 * **Dialog semantics.** The panel is a `role="dialog"` named by the caller, so a screen reader
 * announces what opened and one landmark jump reaches it. It is `aria-modal`, because the page
 * behind it is not the reader's next step, and Tab therefore cycles inside it rather than walking
 * into content the reader cannot see or reach anyway.
 *
 * **Focus moves in and comes back.** Focus starts on the close control, Escape closes the drawer,
 * and the render that stops mounting it returns focus to the opener the caller recorded. Focusing
 * is an external effect rather than state, so neither direction re-renders from these calls.
 *
 * **No scroll trap and no motion.** The document is never locked and no listener is bound to the
 * body: the drawer's own layer scrolls when its content is taller than the viewport, and the page
 * behind keeps its scroll position for when the drawer closes. Nothing animates, so there is no
 * motion a `prefers-reduced-motion` preference would have to remove.
 * @param props Accessible names, the opener, the close action and the content.
 * @returns The dialog with its close control and the caller's content.
 */
export function Drawer({
  label,
  closeLabel,
  opener,
  onClose,
  children,
}: DrawerProps): JSX.Element {
  const panelRef = useRef<HTMLDivElement>(null);
  const closeRef = useRef<HTMLButtonElement>(null);

  // Moving focus in is part of opening: the close control is the first stop, so Escape is one key
  // away and no reader is left behind on the page the drawer covers.
  useEffect(() => {
    (closeRef.current ?? panelRef.current)?.focus();
  }, []);

  // Returning it is part of closing: this cleanup runs on the render that stops mounting the panel.
  // An opener that has left the document is skipped, so a drawer whose page changed underneath does
  // not move focus onto a node nobody can see.
  useEffect(() => {
    return () => {
      if (opener !== null && opener.isConnected) {
        opener.focus();
      }
    };
  }, [opener]);

  /**
   * Handles the two keys the drawer owns: Escape closes it and Tab cycles inside it.
   * @param event Key press anywhere inside the dialog.
   */
  const onKeyDown = useCallback(
    (event: KeyboardEvent<HTMLDivElement>): void => {
      if (event.key === "Escape") {
        event.stopPropagation();
        onClose();
        return;
      }
      if (event.key !== "Tab") {
        return;
      }
      const stops = focusable(panelRef.current);
      const first = stops[0];
      const last = stops[stops.length - 1];
      // A panel with no reachable control still holds focus: Tab must not walk out behind it.
      if (first === undefined || last === undefined) {
        event.preventDefault();
        return;
      }
      const active = document.activeElement;
      const inside = panelRef.current?.contains(active) ?? false;
      if (event.shiftKey && (!inside || active === first)) {
        event.preventDefault();
        last.focus();
        return;
      }
      if (!event.shiftKey && (!inside || active === last)) {
        event.preventDefault();
        first.focus();
      }
    },
    [onClose],
  );

  return (
    <div className={styles.layer}>
      <div
        aria-label={label}
        aria-modal="true"
        className={styles.panel}
        onKeyDown={onKeyDown}
        ref={panelRef}
        role="dialog"
        tabIndex={-1}
      >
        <button className={styles.close} onClick={onClose} ref={closeRef} type="button">
          {closeLabel}
        </button>
        {children}
      </div>
    </div>
  );
}
