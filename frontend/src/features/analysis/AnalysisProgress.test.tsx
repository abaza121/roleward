/*
 * Tests of the shared analysis progress view: the behaviours INF-B03 and UX-14 freeze.
 *
 * Every case drives the component through its props and asserts what a reader and a screen reader
 * observe — the accessible region's name, the live regions' text, the marked step, the one estimate
 * or none, the one control it offers, the one motion it hands the result over with and the absence of
 * focus movement. The fixtures are the synthetic B01 summaries: no learner text, source excerpt or
 * result payload, and no real identifier. Deadlines are built through the model, so no test states an
 * instant the state model could not have derived.
 *
 * The live regions are measured with a `MutationObserver` rather than by trusting the render count: a
 * repeat poll of the same stage, and every one-second redraw of the estimate, must change no text a
 * screen reader would speak. The stylesheet is read from disk because the question "is there motion
 * to reduce" is about declarations, not about the hashed class names a CSS-module import resolves to;
 * the handoff's single animation is the component's own, so it is observed through the browser
 * animation API jsdom does not implement, which each test that needs it installs and removes.
 */
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AnalysisProgress } from "./AnalysisProgress.jsx";
import {
  STEP_STAGES,
  applySummary,
  deadlineOf,
  intentKeyOf,
  startAnalysis,
  statusReadFailed,
} from "./analysisProgress";
import type {
  AnalysisDeadline,
  AnalysisOperationSummary,
  AnalysisProgressState,
  AnalysisStep,
  StepStage,
} from "./analysisProgress";
import {
  jobComplete,
  jobFailed,
  jobRunning,
  reviewFailed,
  reviewRunning,
  withRepeatedPoll,
} from "./analysisOperationFixtures";

/** The instant every case starts its clock at, and stamps a start with. */
const START = Date.parse("2026-12-07T10:00:00.000Z");

/** The accessible name of the one estimate the surface renders. */
const DEADLINE_LABEL = "Remaining time";

/** The query the surface reads before it animates the result handoff. */
const REDUCED_MOTION_QUERY = "(prefers-reduced-motion: reduce)";

/**
 * The one member of Node's file-system module the motion check calls.
 *
 * The module name is held in a variable because the application's `tsconfig` types the browser build
 * only: a literal `import("node:fs")` would need Node's ambient types, which this package
 * deliberately does not install.
 */
const NODE_FILE_SYSTEM = "node:fs";

/**
 * Reads the stylesheet this component is written to.
 *
 * The file is read from the test process rather than imported: a Vite CSS-module import resolves to
 * an object whose keys are the hashed class names, and the declarations are what this check reads.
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
    return reader.readFileSync(`${directory}/AnalysisProgress.module.css`, "utf8");
  } catch {
    return null;
  }
}

/**
 * Reads the labelled progress region.
 * @returns The region element.
 */
function region(): HTMLElement {
  return screen.getByRole("region", { name: "Analysis progress" });
}

/**
 * Reads one published step of a fixture summary.
 * @param summary Summary the fixture built.
 * @param stage Stage to read.
 * @returns The step entry that stage published.
 */
function stepOf(summary: AnalysisOperationSummary, stage: StepStage): AnalysisStep {
  const step = summary.steps[stage];
  if (step === undefined) {
    throw new Error(`the fixture published no ${stage} step`);
  }
  return step;
}

/** A clock a test moves by hand, standing in for the wall clock a page reads. */
type MutableClock = {
  /** Milliseconds since the epoch the surface reads as "now". */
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
 * Writes the ISO-8601 instant a deadline falls on.
 * @param milliseconds Offset from {@link START}. A negative value is already in the past.
 * @returns The published instant.
 */
function instantAfter(milliseconds: number): string {
  return new Date(START + milliseconds).toISOString();
}

/**
 * Stamps one published estimate onto a fixture summary.
 * @param summary The fixture operation.
 * @param milliseconds How far after {@link START} the server estimated the result.
 * @returns The summary carrying that instant.
 */
function withDeadline(
  summary: AnalysisOperationSummary,
  milliseconds: number,
): AnalysisOperationSummary {
  return { ...summary, estimated_finish_at: instantAfter(milliseconds) };
}

/**
 * The durable state one summary stands for, as a caller's own progress model would hold it.
 * @param summary The summary the status route published.
 * @returns The state the model produces for that summary.
 */
function durableState(summary: AnalysisOperationSummary): AnalysisProgressState {
  return applySummary(
    startAnalysis(summary.kind, intentKeyOf(summary), new Date(START).toISOString()),
    summary,
  );
}

/**
 * Reads the deadline a caller passes after one successful status read.
 * @param summary The summary that read returned.
 * @returns The parsed deadline, counting down.
 */
function liveDeadline(summary: AnalysisOperationSummary): AnalysisDeadline {
  return deadlineOf(durableState(summary));
}

/**
 * Reads the deadline a caller passes after a status read failed.
 * @param summary The last summary that was read successfully.
 * @returns The parsed deadline, paused.
 */
function pausedDeadline(summary: AnalysisOperationSummary): AnalysisDeadline {
  return deadlineOf(
    statusReadFailed(durableState(summary), { code: "INTERNAL", retryable: true }),
  );
}

/**
 * Moves a clock and lets its interval fire, which is one simulated second of the page's life.
 * @param clock The clock the surface reads.
 * @param milliseconds How far to move it, and how much fake-timer time to run.
 */
function advance(clock: MutableClock, milliseconds: number): void {
  clock.at += milliseconds;
  act(() => {
    vi.advanceTimersByTime(milliseconds);
  });
}

/**
 * Reads the visible text of one element with its whitespace collapsed.
 * @param element The element to read, or null when the surface rendered none.
 * @returns The visible sentence, empty for a missing element.
 */
function visibleText(element: Element | null): string {
  return (element?.textContent ?? "").replace(/\s+/gu, " ").trim();
}

/**
 * Reads the one estimate group this surface renders.
 * @param panel The labelled progress region.
 * @returns The group element, or null when the surface renders no countdown.
 */
function estimateGroup(panel: HTMLElement): HTMLElement | null {
  return within(panel).queryByRole("group", { name: DEADLINE_LABEL });
}

/**
 * Reads the visible estimate, which is the countdown's own sentence.
 * @param panel The labelled progress region.
 * @returns The sentence, empty when no countdown is rendered.
 */
function estimateText(panel: HTMLElement): string {
  return visibleText(estimateGroup(panel));
}

/**
 * Reads the panel's milestone sentence and the countdown's own polite region.
 *
 * The surface renders its milestone first and the estimate below it, so the first polite region is
 * the milestone and the second belongs to the countdown. Each test needs both: the number must stay
 * out of the milestone, and the only thing that announces an overdue or paused estimate is the
 * countdown's own region.
 * @param panel The labelled progress region.
 * @returns The milestone element and the countdown's notice, or null when there is no countdown.
 */
function liveRegions(panel: HTMLElement): {
  readonly milestone: HTMLElement;
  readonly notice: HTMLElement | null;
} {
  const [milestone, notice] = within(panel).getAllByRole("status");
  if (milestone === undefined) {
    throw new Error("the progress region rendered no polite live region");
  }
  return { milestone, notice: notice ?? null };
}

/**
 * Records every mutation a screen reader would speak, on one live region.
 * @param element The live region to observe.
 * @returns The record list, which the test reads after draining microtasks.
 */
function observeMutations(element: HTMLElement): MutationRecord[] {
  const mutations: MutationRecord[] = [];
  const observer = new MutationObserver((records) => {
    mutations.push(...records);
  });
  observer.observe(element, { childList: true, characterData: true, subtree: true });
  return mutations;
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

/** One recorded handoff animation: the frames it played and the options it was started with. */
type RecordedMotion = {
  /** The frames the surface animated. */
  readonly keyframes: readonly Keyframe[];
  /** The duration, easing and iteration count it asked for. */
  readonly options: KeyframeAnimationOptions;
};

/**
 * Installs the browser animation API jsdom does not implement.
 *
 * The surface feature-detects `Element.animate` and reaches its end state without it, so a test that
 * asserts the handoff motion has to provide the method. Every call is recorded with its frames and
 * options, which is what makes "once, and only when motion is welcome" observable without a layout
 * engine.
 * @returns The recorded calls, and the function that puts the prototype back.
 */
function installAnimationApi(): {
  readonly recorded: RecordedMotion[];
  readonly restore: () => void;
} {
  const recorded: RecordedMotion[] = [];
  const prototype = Element.prototype as { animate?: unknown };
  const original = prototype.animate;
  prototype.animate = function animate(
    this: Element,
    keyframes: Keyframe[],
    options: KeyframeAnimationOptions,
  ): Animation {
    recorded.push({ keyframes, options });
    return { cancel: () => undefined } as unknown as Animation;
  };
  return {
    recorded,
    restore: () => {
      if (original === undefined) {
        delete prototype.animate;
        return;
      }
      prototype.animate = original;
    },
  };
}

/**
 * Installs a `matchMedia` that answers the reduced-motion query as asked.
 * @param reducedMotion Whether the reader asked for reduced motion.
 */
function installReducedMotion(reducedMotion: boolean): void {
  vi.stubGlobal("matchMedia", (query: string) => ({
    matches: reducedMotion && query === REDUCED_MOTION_QUERY,
    media: query,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  }));
}

describe("the analysis progress view", () => {
  it("test_names_the_current_stage_in_words_and_never_shows_a_raw_enum_or_a_percentage", () => {
    // Arrange: a job advert analysis the server reports as waiting for the model.
    render(<AnalysisProgress summary={jobRunning("requesting_model")} />);

    // Act
    const panel = region();
    const status = within(panel).getByRole("status");
    const text = panel.textContent ?? "";

    // Assert: the live region names the stage in the learner's words, with the operation's kind.
    expect(status.textContent).toBe("The advert is waiting for the model.");
    // Assert: no enum, code name, percentage, fraction or estimate reaches the reader. The
    // snake-case codes and the words that are not ordinary English are listed explicitly; `running`
    // and `complete` are absent from the sentence itself, which the exact assertion above proves.
    expect(text).not.toMatch(/[a-z]+_[a-z]+/u);
    for (const raw of [
      "committing",
      "validating",
      "partial",
      "interrupted",
      "candidate",
      "review",
    ]) {
      expect(text.toLowerCase()).not.toContain(raw);
    }
    expect(text).not.toMatch(/\d+\s*%/u);
    expect(text).not.toMatch(/percent|remaining|eta|estimate/iu);
    expect(panel.querySelector("progress")).toBeNull();
    expect(panel.querySelector("[aria-valuenow]")).toBeNull();
  });

  it("test_marks_one_step_current_and_keeps_the_rest_in_stage_order", () => {
    // Arrange: a review operation whose advert step runs while the other two wait.
    render(
      <AnalysisProgress
        summary={reviewRunning({ job: "running", candidate: "queued", gaps: "pending" })}
      />,
    );

    // Act
    const steps = within(region()).getAllByRole("listitem");

    // Assert: the three published stages are listed in the fixed order, each with its own words.
    expect(steps).toHaveLength(3);
    expect(steps[0]?.textContent).toContain("The advert");
    expect(steps[1]?.textContent).toContain("Your experience");
    expect(steps[2]?.textContent).toContain("The gap analysis");
    expect(steps[1]?.textContent).toContain("is queued");
    expect(steps[2]?.textContent).toContain("has not started");

    // Assert: exactly one step is current, and it is the running one.
    const current = steps.filter((step) => step.getAttribute("aria-current") === "step");
    expect(current).toHaveLength(1);
    expect(current[0]).toBe(steps[0]);
    expect(steps[0]?.textContent).toContain("waiting for the model");
    expect(steps[0]?.textContent).toContain("In progress");
  });

  it("test_announces_a_changed_stage_once_and_stays_silent_on_a_repeat_poll", async () => {
    // Arrange: one revision of a running operation, read twice as two answers.
    const repeated = withRepeatedPoll();
    const view = render(<AnalysisProgress summary={repeated.first} />);
    const status = within(region()).getByRole("status");
    const announced = status.textContent;
    const mutations: MutationRecord[] = [];
    const observer = new MutationObserver((records) => {
      mutations.push(...records);
    });
    observer.observe(status, { childList: true, characterData: true, subtree: true });

    // Act: the same milestone arrives again in a newer answer.
    view.rerender(<AnalysisProgress summary={repeated.second} />);
    await act(async () => {
      await Promise.resolve();
    });

    // Assert: no text changed, so nothing is announced twice.
    expect(mutations).toHaveLength(0);
    expect(status.textContent).toBe(announced);

    // Act: the server records a new phase for the same step.
    view.rerender(<AnalysisProgress summary={jobRunning("validating", { revision: 7 })} />);

    // Assert: the changed milestone is announced once.
    await waitFor(() => {
      expect(status.textContent).toBe("The advert is checking the answer.");
    });
    const afterChange = mutations.length;
    expect(afterChange).toBeGreaterThan(0);

    // Act: that milestone is polled again with a newer revision.
    view.rerender(<AnalysisProgress summary={jobRunning("validating", { revision: 8 })} />);
    await act(async () => {
      await Promise.resolve();
    });

    // Assert: the repeat added no mutation, so the sentence was not announced again.
    expect(mutations).toHaveLength(afterChange);
    observer.disconnect();
  });

  it("test_offers_the_explicit_retry_only_when_a_retryable_outcome_is_shown", () => {
    // Arrange: a caller that can offer a retry, with an operation still running.
    const onRetry = vi.fn();
    const view = render(<AnalysisProgress onRetry={onRetry} summary={jobRunning("validating")} />);

    // Assert: nothing is offered while the operation can still finish on its own.
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();

    // Act: the server decides the operation failed and allows a retry, but this view has no action.
    view.rerender(<AnalysisProgress summary={jobFailed("PROVIDER_UNAVAILABLE")} />);

    // Assert: no control appears without the caller's own callback.
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
    expect(onRetry).not.toHaveBeenCalled();

    // Act: the caller passes its explicit retry for that outcome.
    view.rerender(
      <AnalysisProgress onRetry={onRetry} summary={jobFailed("PROVIDER_UNAVAILABLE")} />,
    );

    // Assert: exactly one control, and it acts only when the learner activates it.
    const button = screen.getByRole("button", { name: "Try again" });
    expect(onRetry).not.toHaveBeenCalled();
    fireEvent.click(button);
    expect(onRetry).toHaveBeenCalledTimes(1);

    // Act: the retry is in flight.
    view.rerender(
      <AnalysisProgress
        onRetry={onRetry}
        retrying
        summary={jobFailed("PROVIDER_UNAVAILABLE", { revision: 2 })}
      />,
    );

    // Assert: the control is disabled while that request runs, so one press is one attempt.
    expect(screen.getByRole("button", { name: "Try again" })).toHaveProperty("disabled", true);
    // A completed operation offers no retry either, because it has nothing to retry.
    view.rerender(<AnalysisProgress onRetry={onRetry} summary={jobComplete()} />);
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
  });

  it("test_lists_only_the_requested_stages_and_bounds_them_to_the_published_order", () => {
    // Arrange: a review that publishes all three stages, beside a caller that expects only one.
    const summary = reviewRunning({ job: "running", candidate: "queued", gaps: "pending" });
    const view = render(<AnalysisProgress stages={["job"]} summary={summary} />);

    // Assert: the caller's list bounds the rows, so no stage it did not ask for is listed.
    expect(within(region()).getAllByRole("listitem")).toHaveLength(1);
    expect(within(region()).getByRole("listitem").textContent).toContain("The advert");

    // Act: the caller asks for two stages, in its own order.
    view.rerender(<AnalysisProgress stages={["gaps", "job"]} summary={summary} />);

    // Assert: they are listed in the workflow's fixed order, not the caller's order.
    const steps = within(region()).getAllByRole("listitem");
    expect(steps).toHaveLength(2);
    expect(steps[0]?.textContent).toContain("The advert");
    expect(steps[1]?.textContent).toContain("The gap analysis");
  });

  it("test_renders_a_stage_the_server_did_not_publish_as_an_explicit_unknown", () => {
    // Arrange: the server has published the advert and experience stages and nothing for the gap.
    const running = reviewRunning({ job: "running", candidate: "queued", gaps: "pending" });
    const summary: AnalysisOperationSummary = {
      ...running,
      steps: { job: stepOf(running, "job"), candidate: stepOf(running, "candidate") },
    };

    // Act: the caller names all three stages it expects.
    render(<AnalysisProgress stages={STEP_STAGES} summary={summary} />);
    const steps = within(region()).getAllByRole("listitem");

    // Assert: the unpublished stage is listed as an explicit unknown, never as completion.
    expect(steps).toHaveLength(3);
    expect(steps[2]?.textContent).toContain("The gap analysis");
    expect(steps[2]?.textContent).toContain("is unknown");
    expect(steps[2]?.textContent).not.toContain("has finished");
    expect(steps[2]?.getAttribute("aria-current")).toBeNull();
    // Assert: the announced milestone still names the stage the server did report.
    expect(within(region()).getByRole("status").textContent).toBe(
      "The advert is waiting for the model.",
    );
  });

  it("test_names_a_failed_child_and_never_reports_its_unstarted_sibling_as_finished", () => {
    // Arrange: the experience stage failed and the gap stage was published as skipped.
    const summary = reviewFailed("INVALID_MODEL_OUTPUT");

    // Act
    render(<AnalysisProgress stages={STEP_STAGES} summary={summary} />);
    const steps = within(region()).getAllByRole("listitem");

    // Assert: each stage reads from its own published state, and the failure is the current step.
    expect(steps[0]?.textContent).toContain("has finished");
    expect(steps[1]?.textContent).toContain("failed");
    expect(steps[1]?.getAttribute("aria-current")).toBe("step");
    expect(steps[2]?.textContent).toContain("was skipped");
    expect(steps[2]?.textContent).not.toContain("has finished");
    expect(within(region()).getByRole("status").textContent).toBe("Your experience failed.");
  });

  it("test_adds_no_motion_and_no_focus_move", async () => {
    // Arrange: a running operation beside a control somewhere else on the page.
    const view = render(
      <>
        <button type="button">Somewhere else</button>
        <AnalysisProgress summary={jobRunning("requesting_model")} />
      </>,
    );
    const elsewhere = screen.getByRole("button", { name: "Somewhere else" });
    elsewhere.focus();
    const panel = region();

    // Assert: nothing inside the region is focusable while no retry exists, and no inline style is
    // used to animate anything.
    expect(panel.querySelectorAll("[style]")).toHaveLength(0);
    expect(panel.querySelectorAll("button, a, input, select, textarea, [tabindex]")).toHaveLength(0);
    expect(document.activeElement).toBe(elsewhere);

    // Act: the server records a new phase, which replaces the announced sentence.
    view.rerender(
      <>
        <button type="button">Somewhere else</button>
        <AnalysisProgress summary={jobRunning("validating", { revision: 2 })} />
      </>,
    );

    // Assert: focus did not move to the region or to the changed text.
    expect(document.activeElement).toBe(elsewhere);

    // Assert: the stylesheet declares no animation at all, so there is no motion to reduce. Comments
    // are removed first, because the header explains that absence in words.
    const css = await readStylesheet();
    expect(css).not.toBeNull();
    const declarations = (css ?? "").replace(/\/\*[\s\S]*?\*\//gu, "");
    expect(declarations).not.toMatch(/animation/iu);
    expect(declarations).not.toMatch(/transition/iu);
    expect(declarations).not.toMatch(/@keyframes/iu);
    expect(declarations).not.toMatch(/[^-]width:\s*\d+px/u);
  });
});

describe("the deadline inside the progress surface", () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it("test_renders_the_one_estimate_of_this_attempt_and_no_percentage", () => {
    // Arrange: a running advert operation the deployment calibrated at ninety seconds.
    const clock = clockAt(START);
    const summary = withDeadline(jobRunning("requesting_model"), 90_000);

    // Act
    render(
      <AnalysisProgress
        deadline={liveDeadline(summary)}
        now={() => clock.at}
        summary={summary}
      />,
    );
    const panel = region();

    // Assert: exactly one estimate, stated as minutes and seconds, and one timer driving it.
    expect(within(panel).getAllByRole("group", { name: DEADLINE_LABEL })).toHaveLength(1);
    expect(estimateText(panel)).toBe("Est. 1:30 left");
    expect((panel.textContent ?? "").match(/Est\./gu) ?? []).toHaveLength(1);
    expect(vi.getTimerCount()).toBe(1);

    // Assert: the number is not in the milestone region, and nothing here is a proportion.
    const { milestone, notice } = liveRegions(panel);
    expect(milestone.textContent).toBe("The advert is waiting for the model.");
    expect(notice?.textContent).toBe("");
    expect(panel.textContent ?? "").not.toMatch(/\d+\s*%/u);
    expect(panel.textContent ?? "").not.toMatch(/percent|eta/iu);
    expect(panel.querySelector("progress")).toBeNull();
    expect(panel.querySelector("[aria-valuenow]")).toBeNull();
  });

  it("test_renders_no_countdown_without_an_eligible_deadline", () => {
    // Arrange: a running operation whose summary published no estimate.
    const clock = clockAt(START);
    const summary = jobRunning("requesting_model");

    // Act: no deadline prop at all, and then the model's own "there is none" answer.
    const view = render(<AnalysisProgress now={() => clock.at} summary={summary} />);

    // Assert: nothing is invented, so the panel keeps its stage sentence alone.
    expect(estimateGroup(region())).toBeNull();
    expect(vi.getTimerCount()).toBe(0);
    view.rerender(
      <AnalysisProgress
        deadline={{ kind: "none", reason: "no_server_estimate" }}
        now={() => clock.at}
        summary={summary}
      />,
    );
    expect(estimateGroup(region())).toBeNull();
    expect(within(region()).getAllByRole("status")).toHaveLength(1);
  });

  it("test_ignores_a_deadline_that_names_another_run", () => {
    // Arrange: a deadline derived from a different operation, paired with this one.
    const clock = clockAt(START);
    const summary = withDeadline(jobRunning("requesting_model"), 90_000);
    const foreign = liveDeadline({
      ...summary,
      run_id: "run:01a50000-0009-7000-8000-000000000001",
    });

    // Act
    render(<AnalysisProgress deadline={foreign} now={() => clock.at} summary={summary} />);

    // Assert: another run's instant is never displayed beside this one, and nothing counts down.
    expect(estimateGroup(region())).toBeNull();
    expect(region().textContent ?? "").not.toContain("Est.");
    expect(vi.getTimerCount()).toBe(0);
  });

  it("test_stops_the_countdown_when_the_operation_has_finished", () => {
    // Arrange: a running operation counting down with its estimate on screen.
    const clock = clockAt(START);
    const running = withDeadline(jobRunning("requesting_model", { revision: 4 }), 30_000);
    const deadline = liveDeadline(running);
    const view = render(
      <AnalysisProgress deadline={deadline} now={() => clock.at} summary={running} />,
    );
    expect(estimateText(region())).toBe("Est. 0:30 left");

    // Act: the server commits the result, and the caller still holds the same parsed deadline.
    view.rerender(
      <AnalysisProgress deadline={deadline} now={() => clock.at} summary={jobComplete()} />,
    );

    // Assert: the countdown is gone, no timer is left, and the outcome is announced by the one
    // milestone region that was already there.
    expect(estimateGroup(region())).toBeNull();
    expect(vi.getTimerCount()).toBe(0);
    expect(liveRegions(region()).milestone.textContent).toBe("The advert analysis has finished.");

    // Act: the operation is decided the other way, which also ends the estimate.
    view.rerender(
      <AnalysisProgress
        deadline={deadline}
        now={() => clock.at}
        summary={jobFailed("PROVIDER_UNAVAILABLE")}
      />,
    );

    // Assert: a decided outcome shows no countdown either.
    expect(estimateGroup(region())).toBeNull();
    expect(vi.getTimerCount()).toBe(0);
    expect(liveRegions(region()).milestone.textContent).toBe("The advert failed.");
  });

  it("test_counts_down_once_per_second_without_announcing_a_tick", async () => {
    // Arrange: a running operation with thirty seconds estimated, and both live regions observed.
    const clock = clockAt(START);
    const summary = withDeadline(jobRunning("validating", { revision: 3 }), 30_000);
    render(
      <AnalysisProgress
        deadline={liveDeadline(summary)}
        now={() => clock.at}
        summary={summary}
      />,
    );
    const panel = region();
    const { milestone, notice } = liveRegions(panel);
    const milestoneMutations = observeMutations(milestone);
    const noticeMutations = notice === null ? [] : observeMutations(notice);

    // Act: three seconds of the page's life.
    advance(clock, 1_000);
    advance(clock, 1_000);
    advance(clock, 1_000);
    await flushMutations();

    // Assert: the number moved, and no screen reader heard a tick.
    expect(estimateText(panel)).toBe("Est. 0:27 left");
    expect(milestoneMutations).toHaveLength(0);
    expect(noticeMutations).toHaveLength(0);
    expect(milestone.textContent).toBe("The advert is checking the answer.");
    expect(notice?.textContent).toBe("");
  });

  it("test_reads_the_same_remaining_time_after_a_reload", () => {
    // Arrange: an attempt whose estimate was published ninety seconds before this reading.
    const clock = clockAt(START + 45_000);
    const summary = withDeadline(jobRunning("requesting_model"), 90_000);
    const first = render(
      <AnalysisProgress
        deadline={liveDeadline(summary)}
        now={() => clock.at}
        summary={summary}
      />,
    );
    const beforeReload = estimateText(region());

    // Act: the page is closed and the same durable attempt is reattached from its document.
    first.unmount();
    render(
      <AnalysisProgress
        deadline={liveDeadline(summary)}
        now={() => clock.at}
        summary={summary}
      />,
    );

    // Assert: the value comes from the absolute instant, so reopening shows what an open page would
    // and exactly one timer drives it.
    expect(beforeReload).toBe("Est. 0:45 left");
    expect(estimateText(region())).toBe(beforeReload);
    expect(vi.getTimerCount()).toBe(1);
  });

  it("test_pauses_the_estimate_while_reconnecting_and_announces_it_once", async () => {
    // Arrange: a counting-down operation observed across a failed status read.
    const clock = clockAt(START);
    const summary = withDeadline(jobRunning("validating", { revision: 4 }), 60_000);
    const view = render(
      <AnalysisProgress
        deadline={liveDeadline(summary)}
        now={() => clock.at}
        summary={summary}
      />,
    );
    const panel = region();
    expect(estimateText(panel)).toBe("Est. 1:00 left");
    const { milestone, notice } = liveRegions(panel);
    const mutations = notice === null ? [] : observeMutations(notice);

    // Act: the status read fails, so the caller keeps the last summary and pauses the estimate.
    view.rerender(
      <AnalysisProgress
        deadline={pausedDeadline(summary)}
        now={() => clock.at}
        summary={summary}
      />,
    );
    await flushMutations();
    const announced = mutations.length;

    // Assert: the number is hidden, the reason is announced once and the timer is stopped, while the
    // last stage the server reported is still named.
    expect(estimateText(panel)).toBe("Estimate paused while reconnecting.");
    expect(estimateText(panel)).not.toContain("Est.");
    expect(notice?.textContent).toBe("Estimate paused while reconnecting.");
    expect(milestone.textContent).toBe("The advert is checking the answer.");
    expect(announced).toBeGreaterThan(0);
    expect(vi.getTimerCount()).toBe(0);

    // Act: a second read fails while the surface is already reconnecting.
    advance(clock, 5_000);
    view.rerender(
      <AnalysisProgress
        deadline={pausedDeadline(summary)}
        now={() => clock.at}
        summary={summary}
      />,
    );
    await flushMutations();

    // Assert: the pause is not announced again, and the hidden number did not drift.
    expect(mutations).toHaveLength(announced);
    expect(estimateText(panel)).toBe("Estimate paused while reconnecting.");
  });

  it("test_announces_overdue_once_and_stops_the_timer", async () => {
    // Arrange: two seconds estimated, with both live regions observed.
    const clock = clockAt(START);
    const summary = withDeadline(jobRunning("requesting_model", { revision: 5 }), 2_000);
    render(
      <AnalysisProgress
        deadline={liveDeadline(summary)}
        now={() => clock.at}
        summary={summary}
      />,
    );
    const panel = region();
    const { milestone, notice } = liveRegions(panel);
    const milestoneMutations = observeMutations(milestone);
    const mutations = notice === null ? [] : observeMutations(notice);
    expect(estimateText(panel)).toBe("Est. 0:02 left");

    // Act: the deadline passes while the work continues.
    advance(clock, 2_000);
    await flushMutations();
    const announced = mutations.length;

    // Assert: the estimate reads as overdue once, with no negative number and no timer left.
    expect(estimateText(panel)).toBe("Taking longer than expected.");
    expect(estimateText(panel)).not.toContain("-");
    expect(notice?.textContent).toBe("Taking longer than expected.");
    expect(announced).toBeGreaterThan(0);
    expect(vi.getTimerCount()).toBe(0);

    // Assert: the stage did not change, so the milestone region said nothing at all.
    expect(milestoneMutations).toHaveLength(0);
    expect(milestone.textContent).toBe("The advert is waiting for the model.");

    // Act: more seconds pass in the same overdue state.
    advance(clock, 1_000);
    await flushMutations();

    // Assert: the overdue sentence is announced once, not once per second.
    expect(mutations).toHaveLength(announced);
    expect(estimateText(panel)).toBe("Taking longer than expected.");
  });

  it("test_reads_the_result_immediately_and_moves_no_focus_during_the_handoff", () => {
    // Arrange: a counting-down operation beside a control somewhere else on the page.
    const clock = clockAt(START);
    const running = withDeadline(jobRunning("requesting_model", { revision: 6 }), 20_000);
    const deadline = liveDeadline(running);
    const elsewhere = (
      <button type="button">Somewhere else</button>
    );
    const view = render(
      <>
        {elsewhere}
        <AnalysisProgress deadline={deadline} now={() => clock.at} summary={running} />
      </>,
    );
    const control = screen.getByRole("button", { name: "Somewhere else" });
    control.focus();

    // Act: the server commits the result, which is the handoff the surface animates.
    view.rerender(
      <>
        {elsewhere}
        <AnalysisProgress deadline={deadline} now={() => clock.at} summary={jobComplete()} />
      </>,
    );

    // Assert: without awaiting anything, the outcome is readable, focus stayed put, the region is no
    // longer busy, and no inline style was written to animate the panel.
    const panel = region();
    expect(liveRegions(panel).milestone.textContent).toBe("The advert analysis has finished.");
    expect(document.activeElement).toBe(control);
    expect(panel.getAttribute("aria-busy")).toBe("false");
    expect(panel.querySelectorAll("[style]")).toHaveLength(0);
    expect(panel.querySelectorAll("button, a, input, select, textarea, [tabindex]")).toHaveLength(0);
  });

  it("test_animates_the_handoff_once_and_only_while_motion_is_welcome", () => {
    // Arrange: the animation API jsdom does not implement, and a counting-down operation.
    const animation = installAnimationApi();
    try {
      const clock = clockAt(START);
      const running = withDeadline(jobRunning("requesting_model", { revision: 6 }), 20_000);
      const deadline = liveDeadline(running);
      const view = render(
        <AnalysisProgress deadline={deadline} now={() => clock.at} summary={running} />,
      );

      // Assert: an estimate in progress does not animate anything.
      expect(animation.recorded).toHaveLength(0);

      // Act: the operation commits its result, which is the one handoff.
      view.rerender(
        <AnalysisProgress deadline={deadline} now={() => clock.at} summary={jobComplete()} />,
      );

      // Assert: one animation, played once, starting from a legible frame so reading never waits.
      expect(animation.recorded).toHaveLength(1);
      const [motion] = animation.recorded;
      expect(motion?.options).toMatchObject({ iterations: 1 });
      expect(motion?.keyframes[0]?.opacity).toBeGreaterThan(0);
      expect(motion?.keyframes[1]?.opacity).toBe(1);

      // Act: the same decided summary is polled again.
      view.rerender(
        <AnalysisProgress
          deadline={deadline}
          now={() => clock.at}
          summary={jobComplete({ revision: 2 })}
        />,
      );

      // Assert: the handoff is one event, so nothing replays on a repeat poll.
      expect(animation.recorded).toHaveLength(1);

      // Act: a reader who asked for reduced motion reaches the same handoff on their own surface.
      view.unmount();
      installReducedMotion(true);
      const reduced = render(
        <AnalysisProgress deadline={deadline} now={() => clock.at} summary={running} />,
      );
      reduced.rerender(
        <AnalysisProgress deadline={deadline} now={() => clock.at} summary={jobComplete()} />,
      );

      // Assert: the result is on screen and no animation was started at all.
      expect(liveRegions(region()).milestone.textContent).toBe("The advert analysis has finished.");
      expect(animation.recorded).toHaveLength(1);
    } finally {
      animation.restore();
    }
  });
});
