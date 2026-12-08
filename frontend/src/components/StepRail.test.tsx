import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { StepPanelTransition } from "./StepPanelTransition";
import { StepRail } from "./StepRail";
import type { StepRailStep } from "./StepRail";

/**
 * The one member of Node's file-system module the stylesheet checks call.
 *
 * The module name is held in a variable because the application's `tsconfig` types the browser build
 * only: a literal `import("node:fs")` would need Node's ambient types, which this package
 * deliberately does not install. A `?raw` import is not an alternative either: the CSS plugin handles
 * a module stylesheet first and the import yields its class-name map, not its source.
 */
const NODE_FILE_SYSTEM = "node:fs";

/**
 * Reads one module stylesheet's source from beside this test file.
 *
 * jsdom applies no stylesheet, so the layout and motion contracts that only CSS can carry — a
 * wrapping row, a 44 px target, which animation belongs to which path — are checked in the source
 * they are written in, and the real-browser measurement stays with the end-to-end suite.
 * @param fileName Name of the stylesheet module in this test's directory.
 * @returns The stylesheet text, or null when the file cannot be read from the test run.
 */
async function readStylesheet(fileName: string): Promise<string | null> {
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
    return reader.readFileSync(`${directory}/${fileName}`, "utf8");
  } catch {
    return null;
  }
}

/**
 * Contract tests for the shared step rail and the panel swap wrapper.
 *
 * Every assertion is made on what the reader and assistive technology receive — roles, accessible
 * names, visible words, document membership, tab order — rather than on class names, so the
 * presentation may change while these guarantees stay proved. The viewport and motion preferences are
 * installed as a `matchMedia` the components read during their first render, which is how the compact
 * label and the reduced-motion path are exercised without a layout engine.
 *
 * Two things jsdom cannot observe are checked where they are written instead. Layout at 375 px is a
 * stylesheet contract — a wrapping row, a 44 px target, no sideways scrolling — so those declarations
 * are read from the module sources. The View Transitions API does not exist in jsdom, which makes
 * every other test here the fallback rehearsal; the tests that cover the supported path install a
 * stand-in that queues the update callback the way the browser does.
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

/** Every element a keyboard reaches with Tab inside one subtree. */
const TABBABLE = "button, input, select, textarea, a[href], [tabindex]:not([tabindex='-1'])";

/** Answers one media query the way one test needs, and nothing else. */
type MediaAnswers = {
  /** Whether the compact-label query matches. */
  readonly compact?: boolean;
  /** Whether the reduced-motion query matches. */
  readonly reducedMotion?: boolean;
};

/**
 * A stand-in for the browser's View Transitions API, with its update callback under test control.
 *
 * The real API captures the outgoing snapshot before it runs the update, which is the whole point of
 * the path; the stand-in therefore queues the callback instead of running it inline, so a test can
 * assert what is in the document at the moment the browser would take its snapshot.
 */
type ViewTransitionProbe = {
  /** How many transitions the wrapper has started. */
  readonly starts: number;
  /** Runs the queued update callback, the way the browser does once it has its snapshot. */
  readonly runUpdate: () => void;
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
 * Installs the View Transitions API that jsdom does not implement.
 *
 * The transition object is a promise-only stub: these tests read the document and the calls the
 * wrapper made, never the animation the browser would play, and jsdom has no animation engine to
 * play it with.
 * @returns How many transitions were started and a way to run the queued update callback.
 */
function installViewTransitions(): ViewTransitionProbe {
  const queued: (() => void)[] = [];
  let starts = 0;

  document.startViewTransition = (callbackOptions?: unknown): ViewTransition => {
    starts += 1;
    if (typeof callbackOptions === "function") {
      queued.push(callbackOptions as () => void);
    }
    return {
      ready: Promise.resolve(),
      updateCallbackDone: Promise.resolve(),
      finished: Promise.resolve(),
      skipTransition: () => undefined,
    } as unknown as ViewTransition;
  };

  return {
    get starts(): number {
      return starts;
    },
    runUpdate: (): void => {
      const update = queued.shift();
      if (update === undefined) {
        throw new Error("the wrapper started no view transition to run");
      }
      update();
    },
  };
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

/**
 * Reads the panels in the document by the key each was rendered under.
 * @param container The rendered wrapper.
 * @returns The `data-step-key` value of every panel present, in document order.
 */
function panelKeys(container: HTMLElement): readonly (string | null)[] {
  return Array.from(container.querySelectorAll("[data-step-key]")).map((panel) =>
    panel.getAttribute("data-step-key"),
  );
}

/**
 * Finds the duplicated element ids inside one subtree.
 * @param container The subtree to read.
 * @returns Every id that appears more than once, which a frozen second panel would produce.
 */
function duplicatedIds(container: HTMLElement): readonly string[] {
  const seen = new Set<string>();
  const repeated = new Set<string>();
  for (const node of Array.from(container.querySelectorAll("[id]"))) {
    if (seen.has(node.id)) {
      repeated.add(node.id);
    }
    seen.add(node.id);
  }
  return Array.from(repeated);
}

afterEach(() => {
  vi.unstubAllGlobals();
  // jsdom ships no View Transitions API, so the environment is returned to its default shape.
  Reflect.deleteProperty(document, "startViewTransition");
  vi.useRealTimers();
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

  it("tells the active step apart without colour", () => {
    render(
      <StepRail steps={STEPS} activeStepId="goal" completedStepIds={["account"]} label="Setup" />,
    );

    const current = screen.getByRole("listitem", { name: "Goal and role Current step" });

    // The state is a semantic claim on the element, and the words that claim it are visible text that
    // assistive technology reads rather than a decorative glyph hidden from it.
    expect(current.getAttribute("aria-current")).toBe("step");
    const words = within(current).getByText("Current step");
    expect(words.closest("[aria-hidden='true']")).toBeNull();
    expect(words.getAttribute("class")).not.toBeNull();

    // The marker is a shape with meaning — the step's own number — so it is not a bare coloured dot.
    expect(within(current).getByText("2").getAttribute("aria-hidden")).toBe("true");

    // A completed step is told apart by its tick, which no colour carries.
    expect(
      within(screen.getByRole("listitem", { name: "Account Completed" })).getByText("✓"),
    ).toBeTruthy();
    // Only one step claims to be current, whichever colours a theme chooses.
    expect(currentSteps()).toHaveLength(1);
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

  it("renders no edit control for a flow whose steps ask for none", () => {
    render(
      <StepRail steps={STEPS} activeStepId="goal" completedStepIds={["account"]} label="Setup" />,
    );

    // The rail adds no control of its own: a consumer that supplies no action gets no button at all.
    expect(screen.queryAllByRole("button")).toHaveLength(0);
  });

  it("keeps every reached step's edit action in the tab order and named", () => {
    const onEditAccount = vi.fn();
    const onEditGoal = vi.fn();
    const steps: readonly StepRailStep[] = [
      { id: "account", label: "Account", onEdit: onEditAccount },
      { id: "goal", label: "Goal and role", onEdit: onEditGoal },
      { id: "skills", label: "Skills", onEdit: () => undefined },
    ];

    render(
      <StepRail steps={steps} activeStepId="goal" completedStepIds={["account"]} label="Setup" />,
    );

    const buttons = screen.getAllByRole("button");
    expect(buttons.map((button) => button.getAttribute("aria-label"))).toEqual([
      "Edit Account",
      "Edit Goal and role",
    ]);

    for (const button of buttons) {
      // A native button is reachable with Tab and activated by Enter and Space on its own.
      expect(button.tagName).toBe("BUTTON");
      expect(button.getAttribute("type")).toBe("button");
      expect(button.getAttribute("tabindex")).toBeNull();
      expect(button.hasAttribute("disabled")).toBe(false);
      expect(button.getAttribute("aria-hidden")).toBeNull();
      expect(button.textContent).toBe("Edit");
    }

    // The action is the consumer's own handler, run on the activation itself rather than after motion.
    fireEvent.click(screen.getByRole("button", { name: "Edit Account" }));
    expect(onEditAccount).toHaveBeenCalledTimes(1);
    expect(onEditGoal).not.toHaveBeenCalled();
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

  it("keeps a narrow row's label, state, edit action and 44 px target together", () => {
    installMatchMedia({ compact: true });
    const onEditAccount = vi.fn();
    const steps: readonly StepRailStep[] = [
      { id: "account", label: "Account", compactLabel: "Account", onEdit: onEditAccount },
      { id: "goal", label: "Goal and role", compactLabel: "Goal", onEdit: () => undefined },
      { id: "skills", label: "Skills", compactLabel: "Skills", onEdit: () => undefined },
    ];

    render(
      <StepRail steps={steps} activeStepId="goal" completedStepIds={["account"]} label="Setup" />,
    );

    // The narrow variant names itself, so the short labels are a state of the rail and not a guess.
    expect(screen.getByRole("navigation", { name: "Setup" }).getAttribute("data-compact")).toBe(
      "true",
    );

    // Nothing is dropped from a row that has to carry a control as well as its words.
    const completedRow = screen.getByRole("listitem", { name: "Account Completed" });
    expect(within(completedRow).getByText("Account")).toBeTruthy();
    expect(within(completedRow).getByText("Completed")).toBeTruthy();
    const edit = within(completedRow).getByRole("button", { name: "Edit Account" });
    expect(edit.parentElement).toBe(completedRow);

    const currentRow = screen.getByRole("listitem", { name: "Goal Current step" });
    expect(within(currentRow).getByText("Goal")).toBeTruthy();
    expect(within(currentRow).getByText("Current step")).toBeTruthy();

    // A step the reader has not reached still offers nothing to edit.
    const upcomingRow = screen.getByRole("listitem", { name: "Skills" });
    expect(within(upcomingRow).queryByRole("button")).toBeNull();

    fireEvent.click(edit);
    expect(onEditAccount).toHaveBeenCalledTimes(1);
  });

  it("declares a wrapping 44 px row with no sideways scrolling at 375 px", async () => {
    // jsdom applies no stylesheet, so the layout contract is proved where it is written.
    const css = await readStylesheet("./StepRail.module.css");
    expect(css).toMatch(/\.item \{[^}]*flex-wrap: wrap;/u);
    expect(css).toMatch(/\.item \{[^}]*min-block-size: var\(--roleward-target-min\);/u);
    expect(css).toMatch(/\.edit \{[^}]*min-block-size: var\(--roleward-target-min\);/u);
    expect(css).toMatch(/\.edit \{[^}]*min-inline-size: var\(--roleward-target-min\);/u);
    expect(css).toMatch(/\.label \{[^}]*overflow-wrap: anywhere;/u);
    // The short labels are chosen for this width, and the list stacks there instead of overflowing.
    expect(css).toMatch(/@media \(max-width: 47\.99rem\)/u);
    // No row may hide its own words to fit: clipping and sideways scrolling are both excluded.
    expect(css).not.toMatch(/overflow-x:\s*(auto|scroll|hidden)/u);
    expect(css).not.toMatch(/white-space:\s*nowrap/u);
    expect(css).not.toMatch(/text-overflow:\s*ellipsis/u);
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

  it("holds one current step and one action per reached step through a burst of changes", () => {
    const onEdit = vi.fn();
    const steps: readonly StepRailStep[] = [
      { id: "account", label: "Account", compactLabel: "Account", onEdit },
      { id: "goal", label: "Goal and role", compactLabel: "Goal", onEdit },
      { id: "skills", label: "Skills", compactLabel: "Skills", onEdit },
    ];
    const { rerender } = render(
      <StepRail steps={steps} activeStepId="account" completedStepIds={[]} label="Setup" />,
    );

    // A burst of active-step changes, faster than any animation, ends on one step and one set of rows.
    for (const [activeStepId, completedStepIds] of [
      ["goal", ["account"]],
      ["skills", ["account", "goal"]],
      ["account", ["account", "goal"]],
      ["goal", ["account"]],
      ["account", ["account"]],
    ] as const) {
      rerender(
        <StepRail
          steps={steps}
          activeStepId={activeStepId}
          completedStepIds={completedStepIds}
          label="Setup"
        />,
      );
      // Every intermediate frame is still a valid rail: one current step and no duplicated row.
      expect(currentSteps()).toHaveLength(1);
      expect(screen.getAllByRole("listitem")).toHaveLength(3);
    }

    expect(screen.getByRole("listitem", { name: "Account Current step" })).toBeTruthy();
    // Only the reached steps carry a control, and it stays the consumer's own action.
    const buttons = screen.getAllByRole("button");
    expect(buttons).toHaveLength(1);
    expect(buttons[0]?.getAttribute("aria-label")).toBe("Edit Account");
    fireEvent.click(buttons[0] as HTMLElement);
    expect(onEdit).toHaveBeenCalledTimes(1);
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

  it("never holds an action behind motion", () => {
    vi.useFakeTimers();
    const onStart = vi.fn();
    const { rerender } = render(
      <StepPanelTransition activeKey="advert">
        <h2>Advert</h2>
      </StepPanelTransition>,
    );

    rerender(
      <StepPanelTransition activeKey="analysis">
        <h2>Analysis</h2>
        <button type="button" onClick={onStart}>
          Start
        </button>
      </StepPanelTransition>,
    );

    // No timer or animation frame is advanced: the destination is usable without waiting for motion.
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

    // It left the tab order as well: asking the detached node for focus cannot take it from the panel.
    outgoingButton.focus();
    expect(document.activeElement).not.toBe(outgoingButton);
    expect(Array.from(container.querySelectorAll<HTMLElement>(TABBABLE))).toEqual([
      screen.getByRole("button", { name: "Start analysis" }),
    ]);

    expect(container.querySelectorAll("[data-step-key]")).toHaveLength(1);
    expect(duplicatedIds(container)).toEqual([]);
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

  it("changes the panel immediately on the CSS path when the API is unsupported", () => {
    // The environment is the fallback rehearsal: no View Transitions API is installed here.
    expect("startViewTransition" in document).toBe(false);

    const { container, rerender } = render(
      <StepPanelTransition activeKey="advert">
        <h2>Advert</h2>
        <button type="button">Save advert</button>
      </StepPanelTransition>,
    );
    expect(container.firstElementChild?.getAttribute("data-transition")).toBe("css");
    const outgoing = screen.getByRole("button", { name: "Save advert" });

    rerender(
      <StepPanelTransition activeKey="analysis">
        <h2>Analysis</h2>
        <button type="button">Start analysis</button>
      </StepPanelTransition>,
    );

    // The change is on the key's own commit: the destination is present and the outgoing one is gone.
    expect(panelKeys(container)).toEqual(["analysis"]);
    expect(screen.getByRole("heading", { name: "Analysis" })).toBeTruthy();
    expect(document.contains(outgoing)).toBe(false);

    // The panel is not hidden, inert or removed from the accessibility tree while it fades.
    const panel = container.querySelector<HTMLElement>("[data-step-key]");
    expect(panel?.hasAttribute("hidden")).toBe(false);
    expect(panel?.hasAttribute("inert")).toBe(false);
    expect(panel?.getAttribute("aria-hidden")).toBeNull();
    expect(duplicatedIds(container)).toEqual([]);
  });

  it("cross-fades the real outgoing panel through the View Transitions API", () => {
    const probe = installViewTransitions();
    const { container, rerender } = render(
      <StepPanelTransition activeKey="advert">
        <h2>Advert</h2>
        <input aria-label="Advert text" />
      </StepPanelTransition>,
    );
    expect(container.firstElementChild?.getAttribute("data-transition")).toBe("view");

    const outgoingField = screen.getByRole("textbox", { name: "Advert text" }) as HTMLInputElement;
    fireEvent.change(outgoingField, { target: { value: "We need a data analyst" } });

    rerender(
      <StepPanelTransition activeKey="analysis">
        <h2>Analysis</h2>
        <input aria-label="Analysis text" />
      </StepPanelTransition>,
    );

    // The wrapper handed the swap to the browser instead of swapping it behind the animation.
    expect(probe.starts).toBe(1);

    // Until the browser takes its snapshot, the outgoing panel is still the one in the document, with
    // the value the reader typed: the snapshot is the real old DOM, not a second copy of it.
    expect(panelKeys(container)).toEqual(["advert"]);
    expect(screen.getByRole("textbox", { name: "Advert text" })).toBe(outgoingField);
    expect(outgoingField.value).toBe("We need a data analyst");

    act(() => {
      probe.runUpdate();
    });

    // One panel, the incoming one, with no copy of the outgoing fields, ids or values beside it.
    expect(panelKeys(container)).toEqual(["analysis"]);
    expect(screen.getByRole("heading", { name: "Analysis" })).toBeTruthy();
    expect(screen.queryByRole("textbox", { name: "Advert text" })).toBeNull();
    expect(document.contains(outgoingField)).toBe(false);
    expect(screen.getByRole("textbox", { name: "Analysis text" })).toHaveProperty("value", "");
    expect(duplicatedIds(container)).toEqual([]);
  });

  it("collapses a burst of changes into one cross-fade of the step it ended on", () => {
    const probe = installViewTransitions();
    const { container, rerender } = render(
      <StepPanelTransition activeKey="advert">
        <h2>Advert</h2>
      </StepPanelTransition>,
    );

    for (const [key, heading] of [
      ["experience", "Experience"],
      ["skills", "Skills"],
      ["analysis", "Analysis"],
    ] as const) {
      rerender(
        <StepPanelTransition activeKey={key}>
          <h2>{heading}</h2>
        </StepPanelTransition>,
      );
    }

    // One transition for the burst, and the panel it swaps in is the one the burst ended on.
    expect(probe.starts).toBe(1);
    act(() => {
      probe.runUpdate();
    });

    expect(container.querySelectorAll("[data-step-key]")).toHaveLength(1);
    expect(panelKeys(container)).toEqual(["analysis"]);
    expect(screen.queryByRole("heading", { name: "Experience" })).toBeNull();
    expect(screen.queryByRole("heading", { name: "Skills" })).toBeNull();

    // A change after the burst starts its own transition rather than joining the finished one.
    rerender(
      <StepPanelTransition activeKey="results">
        <h2>Results</h2>
      </StepPanelTransition>,
    );
    expect(probe.starts).toBe(2);
    act(() => {
      probe.runUpdate();
    });
    expect(panelKeys(container)).toEqual(["results"]);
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

  it("does not start a cross-fade when reduced motion is requested", () => {
    installMatchMedia({ reducedMotion: true });
    const probe = installViewTransitions();
    const { container, rerender } = render(
      <StepPanelTransition activeKey="advert">
        <h2>Advert</h2>
      </StepPanelTransition>,
    );
    expect(container.firstElementChild?.getAttribute("data-transition")).toBe("css");

    rerender(
      <StepPanelTransition activeKey="analysis">
        <h2>Analysis</h2>
      </StepPanelTransition>,
    );

    // Stillness is not the animated path: nothing is handed to the browser and nothing is held back.
    expect(probe.starts).toBe(0);
    expect(panelKeys(container)).toEqual(["analysis"]);
    expect(screen.getByRole("heading", { name: "Analysis" })).toBeTruthy();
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

  it("keeps both motion paths in the stylesheet and the animation behind the motion preference", async () => {
    // The stylesheet, not the wrapper, decides what moves on each path.
    const css = await readStylesheet("./StepPanelTransition.module.css");
    expect(css).toMatch(/\.root\[data-transition="css"\]\[data-motion="full"\] \.panel/u);
    expect(css).toMatch(/\.root\[data-transition="view"\] \.panel \{[^}]*view-transition-name/u);
    expect(css).toMatch(/::view-transition-old\(step-panel\)/u);
    expect(css).toMatch(/::view-transition-new\(step-panel\)/u);
    expect(css).toMatch(/@media \(prefers-reduced-motion: no-preference\)/u);
    // A panel never animates its layout, which would move a control the reader is aiming at.
    expect(css).not.toMatch(/transition:\s*(width|height|inline-size|block-size|margin)/u);
    expect(css).not.toMatch(/overflow-x:\s*(auto|scroll|hidden)/u);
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
