import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { RequirementsPanel } from "./RequirementsPanel";
import type {
  RequirementsPanelState,
  RequirementSourceSpan,
  ReviewableRequirement,
} from "./RequirementsPanel";

/**
 * Component tests for the I1.29 requirements review panel.
 *
 * Every fixture is synthetic: invented posting sentences, an invented advert note and an invented
 * `source:` identifier, so no real CV or job text appears here. The tests prove the claims the card
 * makes rather than the component's internals: each requirement shows its reported priority, basis
 * and uncertainty, an inferred item is labelled and carries no quotation, a duplicated requirement
 * shows every supporting passage, a passage without an authorised excerpt says so instead of
 * quoting nothing, each excerpt stays behind a labelled keyboard-operable control with
 * `aria-expanded` and `aria-controls`, and requirement text and excerpts with markup stay inert.
 * Loading, empty, partial and typed failure are each rendered as a readable state, and the panel
 * invents nothing for the requirements a partial analysis did not return.
 *
 * jsdom cannot press Enter on a native button and this workspace has no `user-event` dependency, so
 * keyboard evidence here is the control's own semantics: it is a `<button type="button">`, it takes
 * focus, and its accessible name states the requirement and the passage it reveals. A live-browser
 * keyboard and axe pass belongs to I1.36, which mounts the panel on a route.
 */

/** Synthetic snapshot identifier the fixture passages belong to. */
const SNAPSHOT_ID = "source:0190f3a0-2000-7000-8000-abcdefabcdef";

/**
 * Builds one synthetic source passage whose offsets agree with its excerpt.
 *
 * The panel never verifies a span — the server proved it before the value existed — but a fixture
 * whose offsets contradict its excerpt would misdescribe what the renderer shows, so the end offset
 * is derived from the excerpt length exactly as `SourceSpan.build` derives it.
 * @param excerpt Passage text, as the analysis reported it.
 * @param start Inclusive zero-based code-point offset of the passage in the stored text.
 * @returns A passage of `excerpt` at `start`.
 */
function passage(excerpt: string, start: number): RequirementSourceSpan {
  return { snapshotId: SNAPSHOT_ID, start, end: start + excerpt.length, excerpt };
}

/**
 * Builds one synthetic requirement with an explicit, essential default.
 *
 * The defaults describe the ordinary case — a posting sentence quoted from one passage — so a test
 * overrides only the member whose behaviour it proves. A default span quotes `text` at offset 0, and
 * an inferred fixture therefore has to pass `spans: []` explicitly, which is what the contract
 * requires of an inferred requirement.
 * @param requirementKey Stable logical key of the fixture finding.
 * @param text Requirement wording as the analysis returned it.
 * @param overrides Members this fixture changes from the default.
 * @returns The synthetic requirement.
 */
function requirement(
  requirementKey: string,
  text: string,
  overrides: Partial<ReviewableRequirement> = {},
): ReviewableRequirement {
  return {
    requirementKey,
    text,
    priority: "essential",
    basis: "explicit",
    basisNote: null,
    uncertainty: null,
    spans: [passage(text, 0)],
    ...overrides,
  };
}

/**
 * Builds the finished read state the panel renders a list from.
 * @param requirements Requirements in the analysis's order.
 * @param analysisStatus Status of the analysis that returned them.
 * @returns A `ready` panel state.
 */
function ready(
  requirements: readonly ReviewableRequirement[],
  analysisStatus: "complete" | "partial" = "complete",
): RequirementsPanelState {
  return { kind: "ready", analysisStatus, requirements };
}

/**
 * Renders the panel with one state.
 * @param state The state the caller's read produced.
 * @returns The rendered container, for assertions about parsed markup.
 */
function renderPanel(state: RequirementsPanelState): HTMLElement {
  return render(<RequirementsPanel state={state} />).container;
}

/**
 * Resolves the excerpt region a source control owns.
 *
 * It reads `aria-controls` the way an assistive technology does, so a control whose target is
 * missing fails here instead of passing on a hidden assumption.
 * @param control The disclosure control whose region is wanted.
 * @returns The element the control expands.
 */
function excerptRegion(control: HTMLElement): HTMLElement {
  const regionId = control.getAttribute("aria-controls");
  if (regionId === null) {
    throw new Error("the source control does not name the region it expands");
  }
  const region = document.getElementById(regionId);
  if (region === null) {
    throw new Error(`the source control points at ${regionId}, which is not rendered`);
  }
  return region;
}

/** Three synthetic requirements: one per priority, both bases, one uncertainty, one inference. */
const THREE_REQUIREMENTS: readonly ReviewableRequirement[] = [
  requirement("requirement:api-design", "Design reliable HTTP APIs for internal services."),
  requirement("requirement:dotnet", "C# experience for a backend role.", {
    priority: "desirable",
    uncertainty: "The posting does not say which framework version.",
  }),
  requirement("requirement:postgres", "PostgreSQL must be familiar at some level.", {
    priority: "uncertain",
    basis: "inferred",
    basisNote: "The advert names a data store without stating the engine or the depth.",
    uncertainty: "The posting does not establish whether this is required or optional.",
    spans: [],
  }),
];

describe("RequirementsPanel", () => {
  it("shows every requirement with its reported priority, basis and uncertainty", () => {
    // Arrange and act
    renderPanel(ready(THREE_REQUIREMENTS));

    // Assert: each requirement is its own heading, with the labels the analysis supplied.
    for (const item of THREE_REQUIREMENTS) {
      expect(screen.getByRole("heading", { level: 3, name: item.text })).toBeDefined();
    }
    expect(screen.getByText("Must-have")).toBeDefined();
    expect(screen.getByText("Nice-to-have")).toBeDefined();
    expect(screen.getByText("Unclear priority")).toBeDefined();
    expect(screen.getAllByText("Quoted from the posting")).toHaveLength(2);
    expect(screen.getByText("Inferred, not a direct quote")).toBeDefined();
    expect(screen.getByText("The posting does not say which framework version.")).toBeDefined();
    expect(
      screen.getByText("The posting does not establish whether this is required or optional."),
    ).toBeDefined();
    expect(
      screen.getByText(/Inference basis: The advert names a data store/),
    ).toBeDefined();
  });

  it("displays every supporting passage of a duplicated requirement", () => {
    // Arrange: one requirement the extraction reported twice, keeping both spans.
    const text = "C# experience for a backend role.";
    const duplicated = requirement("requirement:dotnet", text, {
      spans: [passage(text, 0), passage(text, 128)],
    });

    // Act
    renderPanel(ready([duplicated]));

    // Assert: two controls, each naming its own position, each owning a distinct region.
    const first = screen.getByRole("button", { name: /passage 1 of 2/ });
    const second = screen.getByRole("button", { name: /passage 2 of 2/ });
    const firstRegion = excerptRegion(first);
    const secondRegion = excerptRegion(second);
    expect(firstRegion).not.toBe(secondRegion);
    expect(firstRegion.textContent).toContain(`offsets 0 to ${String(text.length)}`);
    expect(secondRegion.textContent).toContain(`offsets 128 to ${String(128 + text.length)}`);
    expect(secondRegion.textContent).toContain(text);

    // Each region holds its own copy of the duplicated quote once it is opened.
    fireEvent.click(first);
    fireEvent.click(second);
    expect(firstRegion.hidden).toBe(false);
    expect(secondRegion.hidden).toBe(false);
    expect(firstRegion.textContent).toContain(text);
  });

  it("expands and collapses the exact excerpt from a labelled source control", () => {
    // Arrange
    const text = "Design reliable HTTP APIs for internal services.";
    renderPanel(ready([requirement("requirement:api-design", text)]));

    // Act
    const control = screen.getByRole("button", {
      name: `Show source passage 1 of 1 for requirement 1: ${text}`,
    });

    // Assert: the visible label is part of the accessible name, so speech input still reaches it.
    expect(control.textContent).toBe("Source passage 1 of 1");
    expect(control.getAttribute("aria-expanded")).toBe("false");
    const region = excerptRegion(control);
    expect(region.hidden).toBe(true);

    // A native button takes focus, and the platform activates it from Enter or Space.
    control.focus();
    expect(document.activeElement).toBe(control);

    fireEvent.click(control);
    expect(control.getAttribute("aria-expanded")).toBe("true");
    expect(region.hidden).toBe(false);
    expect(region.textContent).toContain(`offsets 0 to ${String(text.length)}`);
    expect(region.textContent).toContain(text);

    fireEvent.click(control);
    expect(control.getAttribute("aria-expanded")).toBe("false");
    expect(region.hidden).toBe(true);
  });

  it("states that an excerpt is unavailable instead of quoting nothing", () => {
    // Arrange: the second passage of the requirement carries no authorised excerpt.
    const text = "Design reliable HTTP APIs for internal services.";
    const withheld: RequirementSourceSpan = {
      snapshotId: SNAPSHOT_ID,
      start: 64,
      end: 96,
      excerpt: null,
    };
    const container = renderPanel(
      ready([
        requirement("requirement:api-design", text, { spans: [passage(text, 0), withheld] }),
      ]),
    );

    // Act and assert: one control for the one quotable passage, and an explicit statement for the
    // other. No empty quote paragraph stands in for the withheld text.
    expect(screen.getAllByRole("button")).toHaveLength(1);
    expect(
      screen.getByText(/Source passage 2 of 2: no authorised excerpt is available/),
    ).toBeDefined();
    const paragraphs = [...container.querySelectorAll("p")];
    expect(paragraphs.every((paragraph) => (paragraph.textContent ?? "").trim().length > 0)).toBe(
      true,
    );
  });

  it("keeps a multi-line excerpt's line structure as text", () => {
    // Arrange: a passage that wraps in the posting, exactly as the span slices it.
    const excerpt = "Design reliable HTTP APIs.\nC# experience for a backend role.";
    const container = renderPanel(ready([requirement("requirement:api-design", excerpt)]));

    // Act
    fireEvent.click(screen.getByRole("button", { name: /passage 1 of 1/ }));

    // Assert: the line feed became a line break element, and no character was added or lost.
    const region = excerptRegion(screen.getByRole("button", { name: /passage 1 of 1/ }));
    expect(region.querySelectorAll("br")).toHaveLength(1);
    const quotes = [...region.querySelectorAll("p")];
    expect(quotes[1]?.textContent).toBe(excerpt.replace("\n", ""));
    expect(container.textContent).toContain("Design reliable HTTP APIs.");
  });

  it("keeps requirement text and excerpts inert when they carry markup", () => {
    // Arrange: a posting and an extraction that both contain hostile markup.
    const markup = '<img src=x onerror="alert(1)"><script>alert(2)</script>';
    const container = renderPanel(
      ready([
        requirement("requirement:markup", `Review the ${markup} wording.`, {
          spans: [passage(markup, 0)],
        }),
      ]),
    );

    // Act: open the passage so the excerpt is rendered, not merely stored in the DOM.
    fireEvent.click(screen.getByRole("button", { name: /passage 1 of 1/ }));

    // Assert: nothing was parsed as an element, and the characters stayed text.
    expect(container.querySelector("img")).toBeNull();
    expect(container.querySelector("script")).toBeNull();
    const region = excerptRegion(screen.getByRole("button", { name: /passage 1 of 1/ }));
    expect(region.textContent).toContain(markup);
    expect(container.textContent).toContain(`Review the ${markup} wording.`);
  });

  it("announces the pending read and renders no requirement list", () => {
    // Arrange and act
    renderPanel({ kind: "loading", label: "Loading the extracted requirements" });

    // Assert
    expect(screen.getByRole("status").textContent).toContain(
      "Loading the extracted requirements",
    );
    expect(screen.queryByRole("list")).toBeNull();
  });

  it("reports a typed failure with a retry control", () => {
    // Arrange
    const onRetry = vi.fn<() => void>();
    renderPanel({
      kind: "failed",
      message: "The extracted requirements could not be loaded.",
      code: "INTERNAL",
      onRetry,
    });

    // Act
    const alert = screen.getByRole("alert");
    const retry = screen.getByRole("button", { name: "Try again" });
    fireEvent.click(retry);

    // Assert: the message and its closed code are readable, and retry requests the read again once.
    expect(alert.textContent).toContain("The extracted requirements could not be loaded.");
    expect(alert.textContent).toContain("INTERNAL");
    expect(retry.getAttribute("type")).toBe("button");
    expect(onRetry).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("list")).toBeNull();
  });

  it("says that nothing was extracted rather than showing an empty list", () => {
    // Arrange and act
    renderPanel(ready([]));

    // Assert
    expect(
      screen.getByRole("heading", { level: 2, name: "No requirements were extracted" }),
    ).toBeDefined();
    expect(screen.queryByRole("list")).toBeNull();
  });

  it("does not claim that a partial run extracted nothing", () => {
    // Arrange and act: a partial run whose result has no requirement yet.
    renderPanel(ready([], "partial"));

    // Assert: the panel says it could show none, not that the posting has none.
    expect(
      screen.getByRole("heading", { level: 2, name: "No requirements could be shown" }),
    ).toBeDefined();
    expect(
      screen.queryByRole("heading", { name: "No requirements were extracted" }),
    ).toBeNull();
    expect(screen.getByRole("status").textContent).toContain("partial");
  });

  it("keeps a partial analysis to the requirements it returned", () => {
    // Arrange: a partial run whose one requirement has no authorised passage.
    const text = "Design reliable HTTP APIs for internal services.";
    renderPanel(ready([requirement("requirement:api-design", text, { spans: [] })], "partial"));

    // Act and assert: the partial state is announced, the returned requirement is shown, and the
    // missing passage is stated rather than filled in with an invented quotation.
    const notice = screen.getByRole("status");
    expect(notice.textContent).toContain("partial");
    expect(screen.getAllByRole("listitem")).toHaveLength(1);
    expect(
      screen.getByText(/marked as quoted from the posting, but no authorised source passage/),
    ).toBeDefined();
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("shows the reported priority instead of re-reading the wording", () => {
    // Arrange: wording that would read as a must-have, reported as desirable.
    const text = "Must have strong PostgreSQL skills; required for this team.";
    renderPanel(
      ready([
        requirement("requirement:postgres", text, {
          priority: "desirable",
          spans: [passage(text, 0)],
        }),
      ]),
    );

    // Assert: the disposition is displayed as given, so the panel duplicates no extraction rule.
    expect(screen.getByText("Nice-to-have")).toBeDefined();
    expect(screen.queryByText("Must-have")).toBeNull();
    expect(screen.getByRole("heading", { level: 3, name: text })).toBeDefined();
  });

  it("names the inference basis and offers no source control for an inferred topic", () => {
    // Arrange
    const text = "Working knowledge of a continuous integration pipeline.";
    renderPanel(
      ready([
        requirement("requirement:ci", text, {
          basis: "inferred",
          basisNote: "The advert describes shipping weekly without naming a pipeline tool.",
          spans: [],
        }),
      ]),
    );

    // Act and assert: no control exists, because there is no employer passage to reveal.
    expect(screen.getByText("Inferred, not a direct quote")).toBeDefined();
    expect(screen.getByText(/Inference basis: The advert describes shipping weekly/)).toBeDefined();
    expect(
      screen.getByText(/Inferred topic: the posting does not state this, so there is no passage/),
    ).toBeDefined();
    expect(screen.queryByRole("button")).toBeNull();
  });
});
