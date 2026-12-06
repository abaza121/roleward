import { useEffect, useState } from "react";

/**
 * Reports whether one CSS media query currently matches the viewport.
 *
 * The initial value is read during the first render rather than after it, so a narrow viewport
 * renders the compact form of a layout immediately instead of painting the wide form and then
 * replacing it.
 *
 * **Absent support is not a match.** A browser without `matchMedia`, and the jsdom environment the
 * component tests run in, report `false`: the caller then keeps its wide layout, which is the
 * state that was rendering before this hook existed, so nothing depends on the reader's screen to
 * stay readable.
 * @param query A media query in CSS syntax, for example `(max-width: 48rem)`.
 * @returns True while the query matches the viewport.
 */
export function useMediaQuery(query: string): boolean {
  const [matches, setMatches] = useState<boolean>(() => queryMatches(query));

  useEffect(() => {
    // No support means no listener: the initial `false` already stands for "not matched".
    const list = mediaQueryList(query);
    if (list === null) {
      return;
    }
    /**
     * Copies the query's new state into React.
     * @param event The media query's own change event.
     */
    const onChange = (event: MediaQueryListEvent): void => {
      setMatches(event.matches);
    };
    list.addEventListener("change", onChange);
    return () => {
      list.removeEventListener("change", onChange);
    };
  }, [query]);

  return matches;
}

/**
 * Reads one media query's list, or nothing when the environment has no support.
 * @param query A media query in CSS syntax.
 * @returns The query's list, or null when `matchMedia` is unavailable.
 */
function mediaQueryList(query: string): MediaQueryList | null {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
    return null;
  }
  return window.matchMedia(query);
}

/**
 * Reads one media query's current state without subscribing to it.
 * @param query A media query in CSS syntax.
 * @returns True when the query matches, and false when the environment has no support.
 */
function queryMatches(query: string): boolean {
  return mediaQueryList(query)?.matches ?? false;
}
