import { act, fireEvent, render, screen } from "@testing-library/react";
import { useEffect, useRef, useState } from "react";
import type { JSX } from "react";
import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import type { MockInstance } from "vitest";
import { StepPanelTransition } from "./StepPanelTransition";

/**
 * Contract tests for the panel swap wrapper on the supported View Transitions path.
 *
 * jsdom ships no View Transitions API, so the wrapper's fallback path is the one every other suite
 * exercises. These tests install a stand-in and read the two facts the supported path promises: the
 * browser is handed the real outgoing panel while it is still in the document, and the panel that
 * follows is the caller's own live subtree — one commit, no held copy, no duplicated id — so a
 * consumer's draft, its fields and its focus effect behave exactly as they do without the API.
 */

/**
 * Installs the View Transitions API that jsdom does not implement.
 *
 * The stand-in records the panel in the document at the moment it is called, because that is the
 * fact the path depends on: the browser's old snapshot is whatever the document holds when the API
 * is called, so the wrapper has to call it before its own commit replaces the panel. The returned
 * transition object is promise-only; jsdom has no animation engine to play one with.
 * @returns How many transitions were started, and the panel key each one was handed.
 */
type ViewTransitionProbe = {
  /** How many transitions the wrapper has started. */
  readonly starts: number;
  /** The `data-step-key` of the panel in the document when each transition was started. */
  readonly snapshotKeys: readonly (string | null)[];
};

function installViewTransitions(): ViewTransitionProbe {
  const snapshotKeys: (string | null)[] = [];
  let starts = 0;

  document.startViewTransition = (): ViewTransition => {
    starts += 1;
    snapshotKeys.push(
      document.querySelector("[data-step-key]")?.getAttribute("data-step-key") ?? null,
    );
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
    get snapshotKeys(): readonly (string | null)[] {
      return [...snapshotKeys];
    },
  };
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
 * @returns Every id that appears more than once, which a held second panel would produce.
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

/**
 * A consumer that keeps its answers and its focus rule above the wrapper, as the onboarding rail
 * does: the wrapper is handed the panel that shows them, so any step change that kept the previous
 * panel in the document would show the answers from before it and could commit them again.
 * @returns The wizard, with one heading, one field and one action.
 */
function DraftWizard(): JSX.Element {
  const [saved, setSaved] = useState<readonly string[]>([]);
  const [title, setTitle] = useState("");
  const [step, setStep] = useState<"goal" | "skills">("goal");
  const [moves, setMoves] = useState(0);
  const headingRef = useRef<HTMLHeadingElement>(null);

  // Focus moves after the render that inserted its target, which is the rail's own rule: a step
  // change must leave the destination heading focused, not the field of the step that left.
  useEffect(() => {
    if (moves === 0) {
      return;
    }
    headingRef.current?.focus();
  }, [moves]);

  /**
   * Records the answer on the screen and moves to the next step.
   */
  const leaveStep = (): void => {
    setSaved((previous) => [...previous, title]);
    setStep("skills");
    setMoves((previous) => previous + 1);
  };

  return (
    <StepPanelTransition activeKey={step}>
      <h2 ref={headingRef} tabIndex={-1}>
        {step === "goal" ? "Goal and role" : "Skills and experience"}
      </h2>
      {step === "goal" ? (
        <label>
          Goal title
          <input
            onChange={(event) => {
              setTitle(event.target.value);
            }}
            // The leave signal commits the answers this panel was rendered with, exactly as a step
            // that reports its own blur does: a panel rendered with an old answer would commit it.
            onBlur={() => {
              setSaved((previous) => [...previous, title]);
            }}
            onKeyDown={(event) => {
              if (event.key === "Enter") {
                leaveStep();
              }
            }}
            value={title}
          />
        </label>
      ) : (
        <p>{`Saved answers: ${saved.join(", ")}`}</p>
      )}
      <button onClick={leaveStep} type="button">
        {step === "goal" ? "Continue" : "Done"}
      </button>
    </StepPanelTransition>
  );
}

/**
 * The React lifecycle error the panel's snapshot hook must never earn.
 *
 * React validates a class component's lifecycle once per component type and page, at its first
 * mount, and reports an unpaired `getSnapshotBeforeUpdate` through `console.error` — the same line the
 * Chromium console gate fails on. The text is matched without its `%s` component name, because the
 * name is React's to supply.
 */
const UNPAIRED_SNAPSHOT_ERROR = "getSnapshotBeforeUpdate() should be used with componentDidUpdate()";

/**
 * The `console.error` spy, installed for the whole file so no mount can run unobserved.
 *
 * React reports the unpaired hook once per component type per module instance, so a spy that were
 * installed inside one test would miss a mount that happened in another, and the gate would pass on
 * a defect. Installed in `beforeAll`, the record holds every mount in this file whichever test makes
 * it, and the check is therefore independent of test order.
 */
let consoleErrorSpy: MockInstance<typeof console.error> | null = null;

beforeAll(() => {
  // Call-through, so a genuine error still reaches the reporter while its arguments are recorded.
  consoleErrorSpy = vi.spyOn(console, "error");
});

afterAll(() => {
  consoleErrorSpy?.mockRestore();
  consoleErrorSpy = null;
});

/**
 * Reads every recorded `console.error` call as one line of text.
 * @returns The formatted arguments of each call, in call order.
 */
function recordedConsoleErrors(): readonly string[] {
  if (consoleErrorSpy === null) {
    throw new Error("The console spy must be installed before the file's first mount.");
  }
  return consoleErrorSpy.mock.calls.map((args) => args.map(String).join(" "));
}

afterEach(() => {
  vi.unstubAllGlobals();
  // jsdom ships no View Transitions API, so the environment is returned to its default shape.
  Reflect.deleteProperty(document, "startViewTransition");
});

describe("StepPanelTransition", () => {
  it("pairs the snapshot hook so React reports no lifecycle error on a step change", () => {
    installViewTransitions();
    const { container, rerender } = render(
      <StepPanelTransition activeKey="goal">
        <h2>Goal</h2>
      </StepPanelTransition>,
    );
    rerender(
      <StepPanelTransition activeKey="skills">
        <h2>Skills</h2>
      </StepPanelTransition>,
    );

    // The snapshot hook still ran on that step change, so the record is not empty because nothing
    // happened: it is empty of the one lifecycle error React would have logged for an unpaired hook.
    expect(panelKeys(container)).toEqual(["skills"]);
    expect(
      recordedConsoleErrors().filter((line) => line.includes(UNPAIRED_SNAPSHOT_ERROR)),
    ).toEqual([]);
  });

  it("hands the browser the real outgoing panel and replaces it in one live commit", () => {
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

    // The API was called while the outgoing panel was still the one in the document, with the value
    // the reader typed, so the browser's old snapshot is the real panel rather than a copy of it.
    expect(probe.starts).toBe(1);
    expect(probe.snapshotKeys).toEqual(["advert"]);

    // The swap is React's own commit: one panel, the incoming one, and nothing of the old beside it.
    expect(panelKeys(container)).toEqual(["analysis"]);
    expect(document.contains(outgoingField)).toBe(false);
    expect(screen.queryByRole("textbox", { name: "Advert text" })).toBeNull();
    expect(screen.getByRole("textbox", { name: "Analysis text" })).toHaveProperty("value", "");
    expect(screen.getByRole("heading", { name: "Analysis" })).toBeTruthy();
    expect(duplicatedIds(container)).toEqual([]);
  });

  it("ends a burst on the step it ended on and plays one cross-fade at a time", async () => {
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

    // No transition is stacked on another, and the panel the burst ended on is the one in the
    // document on every commit — the reader never waits for the animation to see the right step.
    expect(probe.starts).toBe(1);
    expect(panelKeys(container)).toEqual(["analysis"]);
    expect(screen.getByRole("heading", { name: "Analysis" })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Experience" })).toBeNull();
    expect(screen.queryByRole("heading", { name: "Skills" })).toBeNull();

    // Once that transition has settled, a further change starts its own rather than joining it.
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
    rerender(
      <StepPanelTransition activeKey="results">
        <h2>Results</h2>
      </StepPanelTransition>,
    );
    expect(probe.starts).toBe(2);
    expect(probe.snapshotKeys).toEqual(["advert", "analysis"]);
    expect(panelKeys(container)).toEqual(["results"]);
  });

  it("keeps a consumer's live answers and settles focus on the destination", async () => {
    const probe = installViewTransitions();
    render(<DraftWizard />);

    const field = screen.getByRole("textbox", { name: "Goal title" });
    field.focus();
    fireEvent.change(field, { target: { value: "Data analyst" } });
    fireEvent.keyDown(field, { key: "Enter" });

    // One commit changed the panel and the consumer's own step: the field of the old step is gone
    // before the browser plays anything, so no handler of it can run with an answer from before it.
    expect(probe.snapshotKeys).toEqual(["goal"]);
    expect(screen.queryByRole("textbox", { name: "Goal title" })).toBeNull();

    // Nothing about the answers or the focus waits for the cross-fade to finish.
    expect(screen.getByText("Saved answers: Data analyst")).toBeTruthy();
    expect(document.activeElement).toBe(
      screen.getByRole("heading", { name: "Skills and experience" }),
    );

    // The transition settling afterwards changes neither of them.
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
    expect(screen.getByText("Saved answers: Data analyst")).toBeTruthy();
    expect(document.activeElement).toBe(
      screen.getByRole("heading", { name: "Skills and experience" }),
    );
  });

  it("keeps the same panel instance and its live field when only the answer changes", () => {
    installViewTransitions();
    const { rerender } = render(
      <StepPanelTransition activeKey="goal">
        <label>
          Goal title
          <input aria-label="Goal title" />
        </label>
      </StepPanelTransition>,
    );
    const field = screen.getByRole("textbox", { name: "Goal title" }) as HTMLInputElement;
    fireEvent.change(field, { target: { value: "Data analyst" } });

    rerender(
      <StepPanelTransition activeKey="goal">
        <label>
          Goal title
          <input aria-label="Goal title" />
        </label>
      </StepPanelTransition>,
    );

    // A re-render of the same key starts nothing and keeps the panel, so the typed answer survives.
    expect(screen.getByRole("textbox", { name: "Goal title" })).toBe(field);
    expect(field.value).toBe("Data analyst");
  });
});
