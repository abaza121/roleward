import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { StepPanelTransition } from "./StepPanelTransition";
import { StepRail } from "./StepRail";
import type { StepRailStep } from "./StepRail";

/**
 * Contract tests for the shared step rail and the panel swap wrapper.
 *
 * Every assertion is made on what the reader and assistive technology receive — roles, accessible
 * names, visible words, document membership — rather than on class names, so the presentation may
 * change while these guarantees stay proved. The viewport and motion preferences are installed as a
 * `matchMedia` the components read during their first render, which is how the compact label and the
 * reduced-motion path are exercised without a layout engine.
 */

/** The narrow viewport the rail treats as a phone, written out so the test states the contract. */
const COMPACT_QUERY = "(max-width: 47.99rem)";

/** The preference that asks for no motion. */
const REDUCED_MOTION_QUERY = "(prefers-reduced-motion: reduce)";

/** Three steps in flow order, with a short form only where a shorter name exists. */
const STEPS: readonly StepRailStep[] = [
  { id: "account", label: "Account", compactLabel: "Account" },
  { id: "goal", label: "Goal and role", compactLabel: "Goal" },
  { id: "skills", label: "Skills", compactLabel: "Skills" },
];

/** Answers one media query the way one test needs, and nothing else. */
type MediaAnswers = {
  /** Whether the compact-label query matches. */
  readonly compact?: boolean;
  /** Whether the reduced-motion query matches. */
  readonly reducedMotion?: boolean;
};

/**
 * Installs a `matchMedia` that answers the two queries these components read.
 *
 * Only the members `useMediaQuery` touches are implemented, and neither answer changes during a test,
 * so no listener is stored. A query the test did not mention, and the jsdom default of no
 * `matchMedia` at all, both read as "does not match", which is the wide, animated shape.
 * @param answers The queries this test wants to match.
 */
function installMatchMedia(answers: MediaAnswers): void {
  vi.stubGlobal("matchMedia", (query: string): MediaQueryList => {
    let matches = false;
    if (query === COMPACT_QUERY) {
      matches = answers.compact === true;
    }
    if (query === REDUCED_MOTION_QUERY) {
      matches = answers.reducedMotion === true;
    }
    return {
      get matches() {
        return matches;
      },
      media: query,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
    } as unknown as MediaQueryList;
  });
}

/**
 * Reads the one step the rail reports as current.
 * @returns Every list item carrying `aria-current="step"`.
 */
function currentSteps(): readonly HTMLElement[] {
  return screen
    .getAllByRole("listitem")
    .filter((item) => item.getAttribute("aria-current") === "step");
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("StepRail", () => {
  it("renders the steps as an ordered list named for the flow", () => {
    render(<StepRail steps={STEPS} activeStepId="goal" label="Setup steps" />);

    const rail = screen.getByRole("navigation", { name: "Setup steps" });
    const list = within(rail).getByRole("list");
    const items = within(list).getAllByRole("listitem");

    // The order is carried by the markup: an ordered list whose markers are the step numbers.
    expect(list.tagName).toBe("OL");
    expect(items.map((item) => item.firstElementChild?.textContent)).toEqual(["1", "2", "3"]);
    expect(within(list).getByText("Account")).toBeTruthy();
    expect(within(list).getByText("Goal and role")).toBeTruthy();
    expect(within(list).getByText("Skills")).toBeTruthy();
  });

  it("marks exactly one step as the current step", () => {
    const { rerender } = render(
      <StepRail steps={STEPS} activeStepId="goal" completedStepIds={["account"]} label="Setup" />,
    );

    const first = currentSteps();
    expect(first).toHaveLength(1);
    expect(first[0]).toBe(screen.getByRole("listitem", { name: "Goal and role Current step" }));

    rerender(
      <StepRail
        steps={STEPS}
        activeStepId="skills"
        completedStepIds={["account", "goal"]}
        label="Setup"
      />,
    );

    const moved = currentSteps();
    expect(moved).toHaveLength(1);
    expect(moved[0]).toBe(screen.getByRole("listitem", { name: "Skills Current step" }));
    expect(screen.getByRole("listitem", { name: "Goal and role Completed" })).toBeTruthy();
  });

  it("states the current and completed steps in words as well as in styling", () => {
    render(
      <StepRail steps={STEPS} activeStepId="goal" completedStepIds={["account"]} label="Setup" />,
    );

    const completed = screen.getByRole("listitem", { name: "Account Completed" });
    expect(completed.getAttribute("data-state")).toBe("completed");
    expect(within(completed).getByText("Completed")).toBeTruthy();
    expect(within(completed).getByText("✓")).toBeTruthy();

    const current = screen.getByRole("listitem", { name: "Goal and role Current step" });
    expect(current.getAttribute("data-state")).toBe("current");
    expect(within(current).getByText("Current step")).toBeTruthy();
    expect(current.getAttribute("aria-current")).toBe("step");

    // A step the reader has not reached says so by having no state words at all.
    const upcoming = screen.getByRole("listitem", { name: "Skills" });
    expect(upcoming.getAttribute("data-state")).toBe("upcoming");
    expect(within(upcoming).queryByText("Completed")).toBeNull();
    expect(within(upcoming).queryByText("Current step")).toBeNull();
    expect(upcoming.getAttribute("aria-current")).toBeNull();
  });

  it("reports the reader's position when a completed step is current again", () => {
    render(
      <StepRail steps={STEPS} activeStepId="account" completedStepIds={["account"]} label="Setup" />,
    );

    expect(currentSteps()).toHaveLength(1);
    expect(screen.getByRole("listitem", { name: "Account Current step" })).toBeTruthy();
    expect(screen.queryByRole("listitem", { name: "Account Completed" })).toBeNull();
  });

  it("offers an edit action only on a step the reader has reached", () => {
    const onEditGoal = vi.fn();
    const onEditSkills = vi.fn();
    const steps: readonly StepRailStep[] = [
      { id: "account", label: "Account" },
      { id: "goal", label: "Goal and role", onEdit: onEditGoal },
      { id: "skills", label: "Skills", onEdit: onEditSkills },
    ];

    render(
      <StepRail steps={steps} activeStepId="goal" completedStepIds={["account"]} label="Setup" />,
    );

    // The unanswered future step carries an edit action the rail refuses to render.
    expect(screen.getAllByRole("button")).toHaveLength(1);
    fireEvent.click(screen.getByRole("button", { name: "Edit Goal and role" }));
    expect(onEditGoal).toHaveBeenCalledTimes(1);
    expect(onEditSkills).not.toHaveBeenCalled();
  });

  it("names a step's edit action after the step when the caller supplies the wording", () => {
    const steps: readonly StepRailStep[] = [
      { id: "account", label: "Account", onEdit: () => undefined },
      { id: "goal", label: "Goal and role" },
    ];

    render(
      <StepRail
        steps={steps}
        activeStepId="goal"
        completedStepIds={["account"]}
        label="Setup"
        editActionLabel={(step) => `Change the ${step.label} answer`}
      />,
    );

    expect(screen.getByRole("button", { name: "Change the Account answer" })).toBeTruthy();
  });

  it("paints the short label at 375 px and keeps the flow's order and state", () => {
    installMatchMedia({ compact: true });

    render(<StepRail steps={STEPS} activeStepId="goal" completedStepIds={["account"]} label="Setup" />);

    expect(screen.getByText("Goal")).toBeTruthy();
    expect(screen.queryByText("Goal and role")).toBeNull();
    expect(screen.getByRole("listitem", { name: "Goal Current step" })).toBeTruthy();
    expect(screen.getByRole("listitem", { name: "Account Completed" })).toBeTruthy();
    // The order is unchanged and the completed step swaps its number for a tick.
    expect(screen.getAllByRole("listitem").map((item) => item.firstElementChild?.textContent)).toEqual(
      ["✓", "2", "3"],
    );
  });

  it("keeps the full label when a step has no shorter form", () => {
    installMatchMedia({ compact: true });

    render(
      <StepRail
        steps={[{ id: "review", label: "Review your answers" }]}
        activeStepId="review"
        label="Setup"
      />,
    );

    expect(screen.getByText("Review your answers")).toBeTruthy();
    expect(screen.getByRole("listitem", { name: "Review your answers Current step" })).toBeTruthy();
  });

  it("keeps one current step through rapid step changes", () => {
    const { rerender } = render(<StepRail steps={STEPS} activeStepId="account" label="Setup" />);
    rerender(<StepRail steps={STEPS} activeStepId="goal" label="Setup" />);
    rerender(<StepRail steps={STEPS} activeStepId="skills" label="Setup" />);
    rerender(<StepRail steps={STEPS} activeStepId="account" label="Setup" />);

    expect(currentSteps()).toHaveLength(1);
    expect(screen.getByRole("listitem", { name: "Account Current step" })).toBeTruthy();
  });

  it("renders a step whose identifier is neither active nor completed as upcoming", () => {
    render(
      <StepRail
        steps={[{ id: "advert", label: "Advert" }]}
        activeStepId="results"
        label="Analysis steps"
      />,
    );

    expect(currentSteps()).toHaveLength(0);
    expect(screen.getByRole("listitem", { name: "Advert" })).toBeTruthy();
  });
});

describe("StepPanelTransition", () => {
  it("makes the incoming panel's heading and actions usable on the same frame", () => {
    const onStart = vi.fn();
    const { rerender } = render(
      <StepPanelTransition activeKey="advert">
        <h2>Advert</h2>
        <button type="button">Save</button>
      </StepPanelTransition>,
    );
    expect(screen.getByRole("heading", { name: "Advert" })).toBeTruthy();

    rerender(
      <StepPanelTransition activeKey="analysis">
        <h2>Analysis</h2>
        <button type="button" onClick={onStart}>
          Start
        </button>
      </StepPanelTransition>,
    );

    // Nothing waits for an animation event: the destination heading is present and its action runs.
    expect(screen.getByRole("heading", { name: "Analysis" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Start" }));
    expect(onStart).toHaveBeenCalledTimes(1);
  });

  it("renders exactly one panel per active key", () => {
    const { container, rerender } = render(
      <StepPanelTransition activeKey="advert">Advert panel</StepPanelTransition>,
    );
    expect(container.querySelectorAll("[data-step-key]")).toHaveLength(1);

    rerender(<StepPanelTransition activeKey="analysis">Analysis panel</StepPanelTransition>);

    expect(container.querySelectorAll("[data-step-key]")).toHaveLength(1);
    expect(container.querySelector("[data-step-key]")?.getAttribute("data-step-key")).toBe(
      "analysis",
    );
  });

  it("removes the outgoing panel so it cannot hold focus or stay in the accessibility tree", () => {
    const { container, rerender } = render(
      <StepPanelTransition activeKey="advert">
        <h2>Advert</h2>
        <button type="button">Save advert</button>
      </StepPanelTransition>,
    );
    const outgoingHeading = screen.getByRole("heading", { name: "Advert" });
    const outgoingButton = screen.getByRole("button", { name: "Save advert" });
    outgoingButton.focus();
    expect(document.activeElement).toBe(outgoingButton);

    rerender(
      <StepPanelTransition activeKey="analysis">
        <h2>Analysis</h2>
        <button type="button">Start analysis</button>
      </StepPanelTransition>,
    );

    // The outgoing panel left the document, so it is unreachable by pointer, keyboard and AT alike.
    expect(document.contains(outgoingButton)).toBe(false);
    expect(document.contains(outgoingHeading)).toBe(false);
    expect(screen.queryByRole("heading", { name: "Advert" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Save advert" })).toBeNull();
    expect(document.activeElement).not.toBe(outgoingButton);
    expect(container.querySelectorAll("[data-step-key]")).toHaveLength(1);
    expect(screen.getByRole("heading", { name: "Analysis" })).toBeTruthy();
  });

  it("keeps a re-render of the same key on the same panel instance and its live input", () => {
    const { rerender } = render(
      <StepPanelTransition activeKey="advert">
        <label>
          Advert text
          <input aria-label="Advert text" />
        </label>
      </StepPanelTransition>,
    );
    const field = screen.getByRole("textbox", { name: "Advert text" }) as HTMLInputElement;
    fireEvent.change(field, { target: { value: "We need a data analyst" } });

    rerender(
      <StepPanelTransition activeKey="advert">
        <label>
          Advert text
          <input aria-label="Advert text" />
        </label>
      </StepPanelTransition>,
    );

    const after = screen.getByRole("textbox", { name: "Advert text" }) as HTMLInputElement;
    // The same node: presentation never remounts the panel, so the typed answer survives.
    expect(after).toBe(field);
    expect(after.value).toBe("We need a data analyst");
  });

  it("changes the panel immediately when reduced motion is requested", () => {
    installMatchMedia({ reducedMotion: true });
    const { container, rerender } = render(
      <StepPanelTransition activeKey="advert">
        <h2>Advert</h2>
      </StepPanelTransition>,
    );
    expect(container.firstElementChild?.getAttribute("data-motion")).toBe("none");

    rerender(
      <StepPanelTransition activeKey="analysis">
        <h2>Analysis</h2>
      </StepPanelTransition>,
    );

    expect(screen.getByRole("heading", { name: "Analysis" })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Advert" })).toBeNull();
    expect(container.querySelectorAll("[data-step-key]")).toHaveLength(1);
  });

  it("asks for the animated path when motion is not restricted", () => {
    const { container } = render(
      <StepPanelTransition activeKey="advert">
        <h2>Advert</h2>
      </StepPanelTransition>,
    );

    expect(container.firstElementChild?.getAttribute("data-motion")).toBe("full");
  });

  it("moves in the direction of travel and defaults to forward", () => {
    const { container, rerender } = render(
      <StepPanelTransition activeKey="analysis">
        <h2>Analysis</h2>
      </StepPanelTransition>,
    );
    expect(container.firstElementChild?.getAttribute("data-direction")).toBe("forward");

    rerender(
      <StepPanelTransition activeKey="advert" direction="back">
        <h2>Advert</h2>
      </StepPanelTransition>,
    );
    expect(container.firstElementChild?.getAttribute("data-direction")).toBe("back");
  });

  it("announces the logical step change when the caller supplies the sentence", () => {
    const { rerender } = render(
      <StepPanelTransition activeKey="advert" statusMessage="Step 1 of 3: Advert">
        <h2>Advert</h2>
      </StepPanelTransition>,
    );
    expect(screen.getByRole("status").textContent).toBe("Step 1 of 3: Advert");

    rerender(
      <StepPanelTransition activeKey="analysis" statusMessage="Step 2 of 3: Analysis">
        <h2>Analysis</h2>
      </StepPanelTransition>,
    );
    expect(screen.getByRole("status").textContent).toBe("Step 2 of 3: Analysis");
  });

  it("leaves the announcement to the caller when no sentence is given", () => {
    render(
      <StepPanelTransition activeKey="advert">
        <h2>Advert</h2>
      </StepPanelTransition>,
    );

    expect(screen.getByRole("status").textContent).toBe("");
  });

  it("keeps only the newest panel through rapid key changes", () => {
    const { container, rerender } = render(
      <StepPanelTransition activeKey="advert">
        <h2>Advert</h2>
      </StepPanelTransition>,
    );
    rerender(
      <StepPanelTransition activeKey="experience">
        <h2>Experience</h2>
      </StepPanelTransition>,
    );
    rerender(
      <StepPanelTransition activeKey="analysis">
        <h2>Analysis</h2>
      </StepPanelTransition>,
    );

    expect(container.querySelectorAll("[data-step-key]")).toHaveLength(1);
    expect(screen.getByRole("heading", { name: "Analysis" })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Advert" })).toBeNull();
    expect(screen.queryByRole("heading", { name: "Experience" })).toBeNull();
  });
});
