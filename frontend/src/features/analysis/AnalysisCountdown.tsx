/*
 * The remaining-time estimate of one durable analysis operation (UX-06).
 *
 * This is a presentational component: the caller owns the operation, polls its status and decides
 * which of the four states below the surface is in. The component owns only the countdown and its
 * own one-second redraw, so UX-14 can place it inside the progress panel without that panel learning
 * about clocks or timers.
 *
 * The estimate is always derived from the absolute instant the server published and the clock this
 * component reads. Nothing is derived by subtracting polls, so a reload, a tab that slept or a clock
 * jump produces the same truthful value a continuously open page would show. A deadline in the past
 * reads as overdue, never as a negative time, and the estimate is never expressed as a percentage:
 * the server publishes an instant, so the component divides nothing.
 *
 * Only text changes, and it changes only when the state changes: the number sits outside the live
 * region so a screen reader is not read a countdown once per second, while the polite live region
 * announces a pause or an overdue operation exactly once. The visual number is redrawn once per
 * second; that redraw is a text change, not motion, so `prefers-reduced-motion` is irrelevant here
 * and no rule in the stylesheet animates or transitions anything.
 *
 * A missing, malformed or non-finite instant renders the neutral no-deadline output, which is
 * nothing at all: the host keeps its own elapsed or stage display, and this component must not
 * invent a second, disagreeing clock. A terminal operation renders nothing for the same reason.
 */
import { useEffect, useRef, useState } from "react";
import type { JSX } from "react";
import styles from "./AnalysisCountdown.module.css";

/** One second: the resolution the visible number is redrawn at. */
const TICK_MS = 1000;

/** What an active operation reads once its published instant has passed. */
const OVERDUE_SENTENCE = "Taking longer than expected.";

/**
 * How the surface currently sees the operation, which is the caller's decision, not this component's.
 *
 * A caller maps its poll result onto one of these four states. `active` is the only state that counts
 * down; `reconnecting` and `stale` keep the deadline but hide the number, because an estimate the
 * caller cannot confirm is not an estimate worth reading; `terminal` means the operation decided, so
 * there is nothing left to estimate and no countdown is rendered.
 */
export type AnalysisCountdownStatus = "active" | "reconnecting" | "stale" | "terminal";

/** Props of the remaining-time estimate. */
export type AnalysisCountdownProps = {
  /** How the surface currently sees the operation; only `active` shows a number. */
  readonly status: AnalysisCountdownStatus;
  /**
   * The absolute instant the server estimated the operation will finish, as an ISO-8601 string.
   *
   * Omitted, null, malformed or non-finite values produce the neutral no-deadline output rather than
   * a countdown, so a summary that published no estimate never invents one.
   */
  readonly finishesAt?: string | null;
  /**
   * Reads the current wall-clock time in milliseconds since the epoch.
   *
   * Defaults to `Date.now`. A test injects a controllable clock so every value it asserts is
   * deterministic; the component compares this reading against `finishesAt` and never calls a timer
   * callback's own notion of time.
   */
  readonly now?: () => number;
};

/**
 * Parses the published instant into milliseconds since the epoch.
 * @param finishesAt The ISO-8601 instant the server published, or null/undefined when it published none.
 * @returns The instant in milliseconds, or null when there is no usable deadline.
 */
function finishInstantOf(finishesAt: string | null | undefined): number | null {
  if (finishesAt === null || finishesAt === undefined) {
    return null;
  }
  const parsed = Date.parse(finishesAt);
  return Number.isFinite(parsed) ? parsed : null;
}

/**
 * Measures the time left before one instant, clamped so a passed deadline is never negative.
 * @param finish The deadline in milliseconds since the epoch.
 * @param at The clock reading to measure from, in milliseconds since the epoch.
 * @returns The non-negative milliseconds left; zero means overdue.
 */
function remainingOf(finish: number, at: number): number {
  return Math.max(0, finish - at);
}

/**
 * Writes the redrawn number as minutes and two-digit seconds.
 *
 * Whole seconds are rounded up so the visible number reaches zero only when the deadline has actually
 * passed; minutes are the total, so an estimate longer than an hour reads honestly rather than
 * wrapping at sixty.
 * @param remainingMs Non-negative milliseconds left.
 * @returns The label, for example `0:05` or `12:00`.
 */
function clockLabelOf(remainingMs: number): string {
  const totalSeconds = Math.ceil(remainingMs / 1000);
  const minutes = Math.floor(totalSeconds / 60);
  const seconds = totalSeconds % 60;
  return `${minutes}:${seconds.toString().padStart(2, "0")}`;
}

/**
 * Writes the one sentence the live region holds for a state that is worth announcing.
 *
 * A counting-down operation says nothing: the number is outside the live region on purpose. A paused
 * operation says why its estimate is hidden, and an overdue operation says it is taking longer than
 * expected. The sentence depends on the state alone, so a repeat render of the same state mutates no
 * text and nothing is announced again.
 * @param status The caller's view of the operation, already known not to be terminal.
 * @param remainingMs Non-negative milliseconds left.
 * @returns The sentence, or the empty string while the countdown is simply running.
 */
function noticeOf(
  status: Exclude<AnalysisCountdownStatus, "terminal">,
  remainingMs: number,
): string {
  switch (status) {
    case "reconnecting":
      return "Estimate paused while reconnecting.";
    case "stale":
      return "Estimate paused while the status is out of date.";
    case "active":
      return remainingMs === 0 ? OVERDUE_SENTENCE : "";
  }
}

/**
 * Renders the estimate of one analysis operation's remaining time.
 *
 * The one visible time is "Est. M:SS left", derived from the published instant and the injected
 * clock and redrawn once per second while the caller reports the operation as active. The deadline
 * passing switches the visible text to "Taking longer than expected", pausing hides the number and
 * says why, and a terminal operation stops the timer and renders nothing. Cleanup runs on unmount and
 * whenever the deadline or the state changes, so one component never leaves a second timer behind.
 *
 * @param props The caller's view of the operation, the optional published instant and the clock.
 * @returns The inline estimate, or null when there is nothing to estimate.
 */
export function AnalysisCountdown({
  status,
  finishesAt,
  now = Date.now,
}: AnalysisCountdownProps): JSX.Element | null {
  const finish = finishInstantOf(finishesAt);
  const [at, setAt] = useState<number>(() => now());
  // The clock is sampled, not subscribed to: keeping it in a ref means a caller that passes a fresh
  // function identity on every render restarts no interval and cannot cause a render loop.
  const clock = useRef<() => number>(now);
  useEffect(() => {
    clock.current = now;
  }, [now]);

  useEffect(() => {
    if (finish === null || status !== "active") {
      return undefined;
    }
    // Re-measure on mount and on every deadline or state change, so a resumed estimate is truthful
    // immediately rather than after one tick.
    const started = clock.current();
    setAt(started);
    if (remainingOf(finish, started) === 0) {
      return undefined;
    }
    const timer = window.setInterval(() => {
      const current = clock.current();
      setAt(current);
      // The deadline has passed: the overdue sentence is not a countdown, so stop redrawing it.
      if (remainingOf(finish, current) === 0) {
        window.clearInterval(timer);
      }
    }, TICK_MS);
    return () => {
      window.clearInterval(timer);
    };
  }, [finish, status]);

  if (finish === null || status === "terminal") {
    return null;
  }
  const remaining = remainingOf(finish, at);
  const notice = noticeOf(status, remaining);

  return (
    <span className={styles.countdown}>
      {status === "active" && remaining > 0 ? (
        <span className={styles.estimate}>
          Est. <span className={styles.time}>{clockLabelOf(remaining)}</span> left
        </span>
      ) : null}
      <span className={styles.notice} role="status">
        {notice}
      </span>
    </span>
  );
}
