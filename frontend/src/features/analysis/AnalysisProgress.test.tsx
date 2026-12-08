/*
 * Tests of the shared analysis progress view: the five behaviours INF-B03 freezes.
 *
 * Every case drives the component through its props and asserts what a reader and a screen reader
 * observe — the accessible region's name, the live region's text, the marked step, the one control it
 * offers and the absence of motion or focus movement. The fixtures are the synthetic B01 summaries:
 * no learner text, source excerpt or result payload, and no real identifier.
 *
 * The live region is measured with a `MutationObserver` rather than by trusting the render count: a
 * repeat poll of the same stage must change no text, which is what keeps a screen reader from
 * re-announcing it. The stylesheet is read from disk because the question "is there motion to reduce"
 * is about declarations, not about the hashed class names a CSS-module import resolves to.
 */
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { AnalysisProgress } from "./AnalysisProgress.jsx";
import { STEP_STAGES } from "./analysisProgress";
import type { AnalysisOperationSummary, AnalysisStep, StepStage } from "./analysisProgress";
import {
  jobComplete,
  jobFailed,
  jobRunning,
  reviewFailed,
  reviewRunning,
  withRepeatedPoll,
} from "./analysisOperationFixtures";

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
