/*
 * Tests of the standalone remaining-time estimate: what UX-06 asks the component to guarantee.
 *
 * Every case drives the component through its props with an injected clock and fake timers, so the
 * assertions are about what a reader and a screen reader observe — the visible sentence, the live
 * region's text, the number of scheduled timers — and never about how many times React rendered. The
 * clock is injected rather than mocked globally because the component compares a published instant
 * against a reading; a test that moved the process clock instead would prove less about that contract.
 *
 * The live region is observed with a `MutationObserver`, because "announce state changes only" is
 * about mutations a screen reader could speak: a one-second redraw must produce none. The stylesheet
 * is read from disk for the same reason the progress panel's test reads its own: the question "is
 * there motion to reduce" is about declarations, not about hashed class names.
 */
import { act, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AnalysisCountdown } from "./AnalysisCountdown.jsx";

/**
 * The one member of Node's file-system module the motion check calls.
 *
 * The module name is held in a variable because the application's `tsconfig` types the browser build
 * only: a literal `import("node:fs")` would need Node's ambient types, which this package
 * deliberately does not install.
 */
const NODE_FILE_SYSTEM = "node:fs";

/** The instant every case starts its clock at; a fixed value makes every expectation exact. */
const START = Date.parse("2026-03-02T09:00:00.000Z");

/** A clock a test moves by hand, standing in for the wall clock the component reads. */
type MutableClock = {
  /** Milliseconds since the epoch the component reads as "now". */
  at: number;
};

/**
 * Builds a clock reading a fixed instant.
 * @param at Milliseconds since the epoch to start at.
 * @returns The mutable clock.
 */
function clockAt(at: number): MutableClock {
  return { at };
}

/**
 * Writes the ISO-8601 instant a fixture deadline falls on.
 * @param milliseconds Offset from {@link START}.
 * @returns The published instant.
 */
function instantAfter(milliseconds: number): string {
  return new Date(START + milliseconds).toISOString();
}

/**
 * Moves a clock and lets its interval fire, which is one simulated second of the page's life.
 * @param clock The clock the component reads.
 * @param milliseconds How far to move it, and how much fake-timer time to run.
 */
function advance(clock: MutableClock, milliseconds: number): void {
  clock.at += milliseconds;
  act(() => {
    vi.advanceTimersByTime(milliseconds);
  });
}

/**
 * Reads the rendered text with its whitespace collapsed.
 *
 * The countdown is built from sibling spans and text nodes, so a reader sees one sentence where the
 * DOM has several nodes; collapsing whitespace asserts the sentence rather than the markup.
 * @param container The rendered root.
 * @returns The visible sentence.
 */
function visibleText(container: HTMLElement): string {
  return (container.textContent ?? "").replace(/\s+/gu, " ").trim();
}

/**
 * Lets queued `MutationObserver` callbacks run.
 *
 * jsdom delivers mutation records as microtasks, so a test that asserts "nothing was announced" has
 * to drain them inside `act` before reading the record list.
 */
async function flushMutations(): Promise<void> {
  await act(async () => {
    await Promise.resolve();
  });
}

/**
 * Reads the stylesheet this component is written to.
 * @returns The stylesheet text, or null when the file is not beside this test.
 */
async function readStylesheet(): Promise<string | null> {
  const loaded: unknown = await import(NODE_FILE_SYSTEM);
  if (
    typeof loaded !== "object" ||
    loaded === null ||
    typeof (loaded as Record<string, unknown>).readFileSync !== "function"
  ) {
    return null;
  }
  const reader = loaded as { readFileSync: (path: string, encoding: "utf8") => string };
  const testPath = expect.getState().testPath;
  if (testPath === undefined) {
    return null;
  }
  const directory = testPath.split(/[\\/]/u).slice(0, -1).join("/");
  try {
    return reader.readFileSync(`${directory}/AnalysisCountdown.module.css`, "utf8");
  } catch {
    return null;
  }
}

describe("AnalysisCountdown", () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("test_shows_the_minutes_and_seconds_left_and_redraws_once_per_second", () => {
    // Arrange: the server estimated ninety-five seconds of work from now.
    const clock = clockAt(START);
    const { container } = render(
      <AnalysisCountdown finishesAt={instantAfter(95_000)} now={() => clock.at} status="active" />,
    );

    // Assert: the first redraw states the estimate as minutes and padded seconds.
    expect(visibleText(container)).toBe("Est. 1:35 left");

    // Act: one second passes, then another.
    advance(clock, 1_000);

    // Assert: the number is one second smaller and nothing else changed.
    expect(visibleText(container)).toBe("Est. 1:34 left");
    advance(clock, 1_000);
    expect(visibleText(container)).toBe("Est. 1:33 left");
    expect(screen.getByRole("status").textContent).toBe("");
  });

  it("test_keeps_the_number_out_of_the_live_region_and_silent_between_ticks", async () => {
    // Arrange: a running countdown with its polite live region observed.
    const clock = clockAt(START);
    const { container } = render(
      <AnalysisCountdown finishesAt={instantAfter(90_000)} now={() => clock.at} status="active" />,
    );
    const status = screen.getByRole("status");
    const mutations: MutationRecord[] = [];
    const observer = new MutationObserver((records) => {
      mutations.push(...records);
    });
    observer.observe(status, { childList: true, characterData: true, subtree: true });

    // Assert: the number is visible but the live region holds no text at all.
    expect(visibleText(container)).toContain("Est. 1:30 left");
    expect(status.textContent).toBe("");

    // Act: three seconds of redraws.
    advance(clock, 1_000);
    advance(clock, 1_000);
    advance(clock, 1_000);
    await flushMutations();

    // Assert: the visible number moved, and no mutation reached a screen reader.
    expect(visibleText(container)).toContain("Est. 1:27 left");
    expect(mutations).toHaveLength(0);
    expect(status.textContent).toBe("");
    observer.disconnect();
  });

  it("test_renders_the_neutral_output_when_the_deadline_is_absent_or_invalid", () => {
    // Arrange: a caller whose summary published no estimate, and one with broken values.
    const clock = clockAt(START);
    const now = (): number => clock.at;
    const view = render(
      <AnalysisCountdown finishesAt={null} now={now} status="active" />,
    );

    // Assert: nothing is invented for a missing, empty, malformed or impossible instant.
    const unusable: readonly (string | null | undefined)[] = [
      null,
      undefined,
      "",
      "not-a-date",
      "2026-13-45T00:00:00Z",
    ];
    for (const finishesAt of unusable) {
      view.rerender(<AnalysisCountdown finishesAt={finishesAt} now={now} status="active" />);
      expect(visibleText(view.container)).toBe("");
      expect(screen.queryByRole("status")).toBeNull();
      expect(vi.getTimerCount()).toBe(0);
    }
  });

  it("test_pauses_and_hides_the_number_while_reconnecting", () => {
    // Arrange: a live countdown that the caller then cannot confirm.
    const clock = clockAt(START);
    const view = render(
      <AnalysisCountdown finishesAt={instantAfter(90_000)} now={() => clock.at} status="active" />,
    );
    expect(vi.getTimerCount()).toBe(1);

    // Act: the status route is being reconnected to.
    view.rerender(
      <AnalysisCountdown
        finishesAt={instantAfter(90_000)}
        now={() => clock.at}
        status="reconnecting"
      />,
    );

    // Assert: no number is shown, the reason is announced, and the timer is stopped.
    expect(visibleText(view.container)).toBe("Estimate paused while reconnecting.");
    expect(visibleText(view.container)).not.toContain("Est.");
    expect(screen.getByRole("status").textContent).toBe("Estimate paused while reconnecting.");
    expect(vi.getTimerCount()).toBe(0);
  });

  it("test_pauses_the_number_while_the_status_is_stale", () => {
    // Arrange: a countdown whose last read the caller now considers out of date.
    const clock = clockAt(START);
    const view = render(
      <AnalysisCountdown finishesAt={instantAfter(60_000)} now={() => clock.at} status="active" />,
    );

    // Act
    view.rerender(
      <AnalysisCountdown finishesAt={instantAfter(60_000)} now={() => clock.at} status="stale" />,
    );

    // Assert: the stale state has its own sentence and shows no number or timer.
    expect(visibleText(view.container)).toBe("Estimate paused while the status is out of date.");
    expect(vi.getTimerCount()).toBe(0);
  });

  it("test_resumes_from_the_clock_rather_than_from_where_it_paused", () => {
    // Arrange: a countdown that pauses, while forty seconds pass unobserved.
    const clock = clockAt(START);
    const view = render(
      <AnalysisCountdown finishesAt={instantAfter(90_000)} now={() => clock.at} status="active" />,
    );
    view.rerender(
      <AnalysisCountdown
        finishesAt={instantAfter(90_000)}
        now={() => clock.at}
        status="reconnecting"
      />,
    );
    clock.at += 40_000;

    // Act: the caller confirms the operation again.
    view.rerender(
      <AnalysisCountdown finishesAt={instantAfter(90_000)} now={() => clock.at} status="active" />,
    );

    // Assert: the estimate is the truth now, not the value frozen at the pause.
    expect(visibleText(view.container)).toBe("Est. 0:50 left");
    expect(vi.getTimerCount()).toBe(1);
  });

  it("test_reads_overdue_once_the_deadline_passes_without_a_negative_time", () => {
    // Arrange: five seconds left.
    const clock = clockAt(START);
    const { container } = render(
      <AnalysisCountdown finishesAt={instantAfter(5_000)} now={() => clock.at} status="active" />,
    );
    expect(visibleText(container)).toBe("Est. 0:05 left");

    // Act: the deadline passes.
    advance(clock, 5_000);

    // Assert: an active operation reads the overdue sentence, shows no number and no minus sign.
    expect(visibleText(container)).toBe("Taking longer than expected.");
    expect(visibleText(container)).not.toContain("Est.");
    expect(visibleText(container)).not.toContain("-");
    expect(screen.getByRole("status").textContent).toBe("Taking longer than expected.");

    // Assert: the overdue sentence is not a countdown, so nothing is left redrawing it.
    expect(vi.getTimerCount()).toBe(0);
    advance(clock, 3_000);
    expect(visibleText(container)).toBe("Taking longer than expected.");
  });

  it("test_announces_the_overdue_state_once_and_not_once_per_second", async () => {
    // Arrange: a countdown observed while it crosses its deadline.
    const clock = clockAt(START);
    render(
      <AnalysisCountdown finishesAt={instantAfter(2_000)} now={() => clock.at} status="active" />,
    );
    const status = screen.getByRole("status");
    const mutations: MutationRecord[] = [];
    const observer = new MutationObserver((records) => {
      mutations.push(...records);
    });
    observer.observe(status, { childList: true, characterData: true, subtree: true });

    // Act: the deadline passes and the state changes once.
    advance(clock, 2_000);
    await flushMutations();
    const announced = mutations.length;

    // Assert: the change was announced, so the live region did mutate.
    expect(announced).toBeGreaterThan(0);
    expect(status.textContent).toBe("Taking longer than expected.");

    // Act: further seconds pass in the same overdue state.
    advance(clock, 1_000);
    advance(clock, 1_000);
    await flushMutations();

    // Assert: the repeat produced no new mutation, so nothing is announced again.
    expect(mutations).toHaveLength(announced);
    observer.disconnect();
  });

  it("test_shows_overdue_immediately_when_mounted_past_the_deadline", () => {
    // Arrange: a deadline that is already in the past, as a clock jump or a slept tab would leave it.
    const clock = clockAt(START);
    const { container } = render(
      <AnalysisCountdown finishesAt={instantAfter(-10_000)} now={() => clock.at} status="active" />,
    );

    // Assert: the component reports the overdue state and schedules nothing.
    expect(visibleText(container)).toBe("Taking longer than expected.");
    expect(visibleText(container)).not.toContain("-");
    expect(vi.getTimerCount()).toBe(0);
  });

  it("test_stops_the_timer_and_renders_nothing_for_a_terminal_operation", () => {
    // Arrange: a live countdown whose operation then decides its outcome.
    const clock = clockAt(START);
    const view = render(
      <AnalysisCountdown finishesAt={instantAfter(90_000)} now={() => clock.at} status="active" />,
    );
    expect(vi.getTimerCount()).toBe(1);

    // Act: the operation reaches a terminal state.
    view.rerender(
      <AnalysisCountdown finishesAt={instantAfter(90_000)} now={() => clock.at} status="terminal" />,
    );

    // Assert: no estimate survives the decision, and no timer is left running.
    expect(visibleText(view.container)).toBe("");
    expect(screen.queryByRole("status")).toBeNull();
    expect(vi.getTimerCount()).toBe(0);
  });

  it("test_clears_its_interval_when_unmounted", () => {
    // Arrange: a running countdown.
    const clock = clockAt(START);
    const view = render(
      <AnalysisCountdown finishesAt={instantAfter(90_000)} now={() => clock.at} status="active" />,
    );
    expect(vi.getTimerCount()).toBe(1);

    // Act: the surface closes.
    view.unmount();

    // Assert: no interval outlives the component, so no later tick renders into a dead root.
    expect(vi.getTimerCount()).toBe(0);
  });

  it("test_keeps_exactly_one_interval_when_the_deadline_changes", () => {
    // Arrange: a running countdown the server later re-estimates.
    const clock = clockAt(START);
    const view = render(
      <AnalysisCountdown finishesAt={instantAfter(90_000)} now={() => clock.at} status="active" />,
    );
    expect(vi.getTimerCount()).toBe(1);

    // Act: the published instant changes.
    view.rerender(
      <AnalysisCountdown finishesAt={instantAfter(30_000)} now={() => clock.at} status="active" />,
    );

    // Assert: the old interval was cleared, the new value is shown, and one timer remains.
    expect(visibleText(view.container)).toBe("Est. 0:30 left");
    expect(vi.getTimerCount()).toBe(1);
  });

  it("test_survives_clock_jumps_without_rendering_a_negative_time", () => {
    // Arrange: a countdown whose deadline is ninety seconds away.
    const clock = clockAt(START);
    const view = render(
      <AnalysisCountdown finishesAt={instantAfter(90_000)} now={() => clock.at} status="active" />,
    );

    // Act: the clock jumps an hour forward, past the deadline.
    clock.at += 3_600_000;
    act(() => {
      vi.advanceTimersByTime(1_000);
    });

    // Assert: the jumped clock reads as overdue, with no negative number anywhere.
    expect(visibleText(view.container)).toBe("Taking longer than expected.");
    expect(visibleText(view.container)).not.toContain("-");
    expect(visibleText(view.container)).not.toMatch(/\d+:\d+/u);
  });

  it("test_reads_a_backward_clock_jump_as_more_time_left", () => {
    // Arrange: exactly ninety seconds left.
    const clock = clockAt(START);
    const { container } = render(
      <AnalysisCountdown finishesAt={instantAfter(90_000)} now={() => clock.at} status="active" />,
    );
    expect(visibleText(container)).toBe("Est. 1:30 left");

    // Act: the clock jumps thirty seconds backwards and one second of redraw follows.
    clock.at -= 30_000;
    advance(clock, 1_000);

    // Assert: the estimate is recomputed from the reading, and stays a positive M:SS value.
    expect(visibleText(container)).toBe("Est. 1:59 left");
    expect(visibleText(container)).not.toContain("-");
  });

  it("test_pads_seconds_and_does_not_wrap_long_estimates_at_sixty_minutes", () => {
    // Arrange: one countdown a few seconds from its deadline.
    const clock = clockAt(START);
    const view = render(
      <AnalysisCountdown finishesAt={instantAfter(5_000)} now={() => clock.at} status="active" />,
    );

    // Assert: a single-digit minute still reads with two digits of seconds.
    expect(visibleText(view.container)).toBe("Est. 0:05 left");

    // Act: the server re-estimates at ten minutes, then at more than an hour.
    view.rerender(
      <AnalysisCountdown finishesAt={instantAfter(600_000)} now={() => clock.at} status="active" />,
    );
    expect(visibleText(view.container)).toBe("Est. 10:00 left");
    view.rerender(
      <AnalysisCountdown finishesAt={instantAfter(3_750_000)} now={() => clock.at} status="active" />,
    );

    // Assert: minutes are the true total, so the label never wraps at sixty and never reads as a
    // proportion of the work.
    expect(visibleText(view.container)).toBe("Est. 62:30 left");
    expect(visibleText(view.container)).not.toContain("%");
  });

  it("test_never_renders_an_estimated_percentage_in_any_state", () => {
    // Arrange: one component driven through every state a caller can report.
    const clock = clockAt(START);
    const view = render(
      <AnalysisCountdown finishesAt={instantAfter(90_000)} now={() => clock.at} status="active" />,
    );

    // Assert: the published instant is the only estimate, so no state invents a percentage.
    expect(visibleText(view.container)).not.toContain("%");
    for (const status of ["reconnecting", "stale", "terminal"] as const) {
      view.rerender(
        <AnalysisCountdown finishesAt={instantAfter(90_000)} now={() => clock.at} status={status} />,
      );
      expect(visibleText(view.container)).not.toContain("%");
    }
    view.rerender(
      <AnalysisCountdown finishesAt={instantAfter(-1_000)} now={() => clock.at} status="active" />,
    );
    expect(visibleText(view.container)).not.toContain("%");
  });

  it("test_adds_no_motion_so_reduced_motion_has_nothing_to_gate", async () => {
    // Arrange: a rendered countdown, whose value must not depend on a motion preference at all.
    const clock = clockAt(START);
    const { container } = render(
      <AnalysisCountdown finishesAt={instantAfter(90_000)} now={() => clock.at} status="active" />,
    );

    // Assert: the value is text and inline styles animate nothing.
    expect(visibleText(container)).toContain("Est. 1:30 left");
    expect(container.querySelectorAll("[style]")).toHaveLength(0);

    // Assert: the stylesheet declares no animation or transition, so no preference gates the number.
    // Comments are removed first, because the header explains that absence in words.
    const css = await readStylesheet();
    expect(css).not.toBeNull();
    const declarations = (css ?? "").replace(/\/\*[\s\S]*?\*\//gu, "");
    expect(declarations).not.toMatch(/animation/iu);
    expect(declarations).not.toMatch(/transition/iu);
    expect(declarations).not.toMatch(/@keyframes/iu);
  });
});
