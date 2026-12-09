import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { GapMappings } from "./GapMappings";
import type {
  CandidateMapping,
  CandidateMappingEntry,
  CandidateSourceSpan,
  GapMappingsState,
  UnresolvedMapping,
} from "./GapMappings";

/**
 * Component tests for the I1.31 candidate mapping view.
 *
 * Every fixture is synthetic: invented requirement sentences, an invented CV sentence, invented
 * identifiers and an invented shortlist, so no real CV or job text appears here. The tests prove
 * the claims the card makes rather than the component's internals: the four bases are labelled in
 * words taken from the data, a documented, transferred, self-reported and unknown mapping each show
 * their classification, rationale and uncertainty, a transfer states its scope and that it needs
 * validation, an unknown mapping shows the recommended diagnostic instead of a failure verdict, a
 * requirement whose reviewed decision produced no mapping stays visible with its reason and
 * shortlist, evidence sits behind labelled keyboard-operable controls, text and excerpts stay
 * inert, and the rendered view states no proficiency, readiness, score or progress.
 *
 * jsdom cannot press Enter on a native button and this workspace has no `user-event` dependency, so
 * keyboard evidence here is the control's own semantics: it is a `<button type="button">`, it takes
 * focus, and its accessible name states the mapping and the passage it reveals. A live-browser
 * keyboard and axe pass belongs to I1.36, which mounts the review page on a route.
 */

/** Synthetic snapshot identifier the fixture passages belong to. */
const SNAPSHOT_ID = "source:0190f3a0-2000-7000-8000-abcdefabcdef";

/** Synthetic requirement identifier the default mapping is about. */
const REQUIREMENT_ID = "requirement:0190f3a0-3000-7000-8000-abcdefabcdef";

/**
 * Builds one synthetic source passage whose offsets agree with its excerpt.
 *
 * The view never verifies a span — the server proved it before the value existed — but a fixture
 * whose offsets contradict its excerpt would misdescribe what the renderer shows, so the end offset
 * is derived from the excerpt length exactly as the analysis derives it.
 * @param excerpt Passage text, as the gap result reported it.
 * @param start Inclusive zero-based code-point offset of the passage in the stored text.
 * @returns A passage of `excerpt` at `start`.
 */
function passage(excerpt: string, start: number): CandidateSourceSpan {
  return { snapshotId: SNAPSHOT_ID, start, end: start + excerpt.length, excerpt };
}

/**
 * Builds one synthetic analysed mapping with a documented basis.
 *
 * The defaults describe the ordinary documented case — one claim, one source and one passage — so a
 * test overrides only the member whose behaviour it proves. A non-documented fixture therefore has
 * to pass its own `claimRefs`, `sourceRefs` and `spans` explicitly, which is what the gap contract
 * requires of each basis.
 * @param overrides Members this fixture changes from the default.
 * @returns The synthetic mapping.
 */
function mapped(overrides: Partial<CandidateMapping> = {}): CandidateMapping {
  return {
    requirementKey: REQUIREMENT_ID,
    requirementVersion: 3,
    requirementText: "Design reliable HTTP APIs for internal services.",
    skillId: "skill:http-api-design",
    priority: "essential",
    depth: "Working knowledge: design an endpoint without review.",
    classification: "supported",
    basis: "documented",
    rationale: "The stored CV states two years of designing public HTTP APIs.",
    uncertainty: "The CV does not say which versioning approach was used.",
    transferScope: null,
    mapping: {
      relationType: "MAPS_TO_SKILL",
      fromId: REQUIREMENT_ID,
      toId: "skill:http-api-design",
    },
    claimRefs: [
      {
        claimId: "claim:0190f3a0-4000-7000-8000-abcdefabcdef",
        version: 2,
        skillId: "skill:http-api-design",
      },
    ],
    sourceRefs: [{ sourceId: SNAPSHOT_ID, version: 1 }],
    evidenceRefs: ["evidence:0190f3a0-5000-7000-8000-abcdefabcdef"],
    spans: [passage("Designed public HTTP APIs for two years.", 0)],
    recommendation: {
      kind: "diagnostic",
      text: "Ask one question about API versioning before a plan counts this mapping.",
    },
    ...overrides,
  };
}

/**
 * Wraps one mapping as a list row.
 * @param mapping The finding the analysis returned.
 * @returns A `mapped` entry.
 */
function mappedEntry(mapping: CandidateMapping = mapped()): CandidateMappingEntry {
  return { kind: "mapped", mapping };
}

/**
 * Builds one synthetic requirement whose reviewed decision produced no mapping.
 * @param overrides Members this fixture changes from the default.
 * @returns The synthetic unresolved requirement.
 */
function unresolved(overrides: Partial<UnresolvedMapping> = {}): UnresolvedMapping {
  return {
    requirementKey: REQUIREMENT_ID,
    requirementVersion: 2,
    requirementText: "Apply dependency inversion across service boundaries.",
    mention: "DI",
    outcome: "ambiguous",
    rationale: "The mention matched two reviewed entries and was left for review.",
    shortlist: [
      { canonicalId: "skill:dependency-injection", label: "Dependency injection" },
      { canonicalId: "concept:design-patterns", label: "Design patterns" },
    ],
    ...overrides,
  };
}

/**
 * Wraps one unresolved requirement as a list row.
 * @param item The unresolved requirement.
 * @returns An `unresolved` entry.
 */
function unresolvedEntry(item: UnresolvedMapping = unresolved()): CandidateMappingEntry {
  return { kind: "unresolved", unresolved: item };
}

/**
 * Builds the finished read state the view renders entries from.
 * @param entries Rows in the analysis's order.
 * @param analysisStatus Status of the analysis that returned them.
 * @returns A `ready` view state.
 */
function ready(
  entries: readonly CandidateMappingEntry[],
  analysisStatus: "complete" | "partial" = "complete",
): GapMappingsState {
  return { kind: "ready", analysisStatus, entries };
}

/**
 * Renders the view with one state.
 * @param state The state the caller's read produced.
 * @returns The rendered container, for assertions about parsed markup.
 */
function renderView(state: GapMappingsState): HTMLElement {
  return render(<GapMappings state={state} />).container;
}

/**
 * Resolves the region a disclosure control owns.
 *
 * It reads `aria-controls` the way an assistive technology does, so a control whose target is
 * missing fails here instead of passing on a hidden assumption.
 * @param control The disclosure control whose region is wanted.
 * @returns The element the control expands.
 */
function ownedRegion(control: HTMLElement): HTMLElement {
  const regionId = control.getAttribute("aria-controls");
  if (regionId === null) {
    throw new Error("the evidence control does not name the region it expands");
  }
  const region = document.getElementById(regionId);
  if (region === null) {
    throw new Error(`the evidence control points at ${regionId}, which is not rendered`);
  }
  return region;
}

/** A documented mapping: one stored claim, one pinned source and one verified passage. */
const DOCUMENTED = mapped();

/** A scoped transfer hypothesis, rested on documented experience of a related ability. */
const TRANSFER = mapped({
  requirementKey: "requirement:0190f3a0-3001-7000-8000-abcdefabcdef",
  requirementText: "Operate game networking for a live multiplayer title.",
  skillId: "skill:game-networking",
  classification: "transferable_needs_validation",
  basis: "inferred_transfer",
  rationale: "The CV documents real-time messaging work at the same layer.",
  uncertainty: "Nothing states experience with a game engine's network stack.",
  depth: "Debug packet loss on a staging build without help.",
  transferScope: "UDP transport and message ordering, where latency budgets match.",
  mapping: {
    relationType: "TRANSFERABLE_TO",
    fromId: "skill:real-time-messaging",
    toId: "skill:game-networking",
  },
  claimRefs: [
    {
      claimId: "claim:0190f3a0-4001-7000-8000-abcdefabcdef",
      version: 1,
      skillId: "skill:real-time-messaging",
    },
  ],
  spans: [passage("Built a real-time messaging layer with ordering guarantees.", 0)],
  recommendation: {
    kind: "diagnostic",
    text: "Validate the transfer with one ordering exercise.",
  },
});

/** A self-reported mapping: the learner's own statement, with no stored source attached. */
const SELF_REPORTED = mapped({
  requirementKey: "requirement:0190f3a0-3002-7000-8000-abcdefabcdef",
  requirementText: "Write integration tests for the payment service.",
  skillId: "skill:integration-testing",
  classification: "partially_supported",
  basis: "self_reported",
  sourceRefs: [],
  spans: [],
  recommendation: {
    kind: "objective",
    text: "Make integration testing a learning objective.",
  },
});

/** An unknown mapping: no claim, no source, no passage and the open case's diagnostic. */
const UNKNOWN = mapped({
  requirementKey: "requirement:0190f3a0-3003-7000-8000-abcdefabcdef",
  requirementText: "Tune PostgreSQL query plans for a reporting workload.",
  skillId: "skill:query-tuning",
  classification: "unknown",
  basis: "unknown",
  claimRefs: [],
  sourceRefs: [],
  evidenceRefs: [],
  spans: [],
  recommendation: {
    kind: "diagnostic",
    text: "Ask one diagnostic question about query plans; the absence is unknown.",
  },
});

/** One row per basis, each with a classification that basis can support. */
const FOUR_BASES: readonly CandidateMappingEntry[] = [
  mappedEntry(DOCUMENTED),
  mappedEntry(TRANSFER),
  mappedEntry(SELF_REPORTED),
  mappedEntry(UNKNOWN),
];

describe("GapMappings", () => {
  it("labels all four bases in words and shows the classification of each", () => {
    // Arrange and act
    renderView(ready(FOUR_BASES));

    // Assert: every basis and classification is readable text, not colour or an icon alone.
    expect(screen.getByText("Documented experience")).toBeDefined();
    expect(screen.getByText("Possible transfer (hypothesis)")).toBeDefined();
    expect(screen.getByText("Self-reported")).toBeDefined();
    expect(screen.getByText("Unknown")).toBeDefined();
    expect(screen.getByText("Supported by the recorded experience")).toBeDefined();
    expect(screen.getByText("Transferable, needs validation")).toBeDefined();
    expect(screen.getByText("Partially supported by the recorded experience")).toBeDefined();
    expect(screen.getByText("Nothing established")).toBeDefined();
    expect(screen.getAllByText("Must-have")).toHaveLength(4);
    expect(screen.getAllByRole("heading", { level: 3 })).toHaveLength(4);
  });

  it("words a suspected classification as a check, never as a gap", () => {
    // Arrange: the sixth class, which the contract admits from an unknown basis and asserts nothing.
    renderView(
      ready([
        mappedEntry(
          mapped({
            classification: "suspected",
            basis: "unknown",
            rationale: "The posting implies incident response, but no record mentions it.",
            claimRefs: [],
            sourceRefs: [],
            evidenceRefs: [],
            spans: [],
          }),
        ),
      ]),
    );

    // Assert: the label asks for a check, and neither an absence nor a gap is claimed anywhere.
    const label = screen.getByText("Worth a check, not a finding");
    expect(label.tagName).toBe("DD");
    expect(label.textContent?.toLowerCase()).not.toContain("gap");
    expect(screen.queryByText("Nothing established")).toBeNull();
    expect(screen.queryByText("Confirmed learning gap")).toBeNull();
  });

  it("shows every rationale and uncertainty the analysis reported", () => {
    // Arrange and act
    const container = renderView(ready(FOUR_BASES));

    // Assert: both strings are printed for each mapping without opening a control.
    for (const entry of FOUR_BASES) {
      expect(entry.kind).toBe("mapped");
      if (entry.kind === "mapped") {
        expect(container.textContent).toContain(entry.mapping.rationale);
        expect(container.textContent).toContain(entry.mapping.uncertainty);
      }
    }
  });

  it("displays the reported basis instead of relabelling it from the wording", () => {
    // Arrange: a requirement whose wording reads as uncovered, reported as documented experience,
    // and an unknown mapping whose rationale mentions a CV.
    const text = "No production PostgreSQL experience is required.";
    renderView(
      ready([
        mappedEntry(mapped({ requirementText: text, rationale: "The CV lists ten years of it." })),
        mappedEntry(
          mapped({
            requirementKey: "requirement:0190f3a0-3004-7000-8000-abcdefabcdef",
            requirementText: "Operate a Kubernetes cluster.",
            skillId: "skill:kubernetes",
            classification: "unknown",
            basis: "unknown",
            rationale: "The CV does not mention container orchestration.",
            claimRefs: [],
            sourceRefs: [],
            evidenceRefs: [],
            spans: [],
          }),
        ),
      ]),
    );

    // Assert: each label is the analysis's own value, so the client duplicates no rule.
    expect(screen.getAllByText("Documented experience")).toHaveLength(1);
    expect(screen.getAllByText("Unknown")).toHaveLength(1);
    expect(screen.queryByText("Self-reported")).toBeNull();
    expect(screen.queryByText("Possible transfer (hypothesis)")).toBeNull();
    expect(screen.getByRole("heading", { level: 3, name: text })).toBeDefined();
  });

  it("shows a self-report independently of the classification it supports", () => {
    // Arrange: a learner-stated limitation, which is a legitimate self-reported pair.
    renderView(
      ready([
        mappedEntry(
          mapped({
            basis: "self_reported",
            classification: "confirmed_learning_gap",
            sourceRefs: [],
            spans: [],
          }),
        ),
      ]),
    );

    // Assert: the basis and the classification are displayed as two independent values.
    expect(screen.getByText("Self-reported")).toBeDefined();
    expect(screen.getByText("Confirmed learning gap")).toBeDefined();
    expect(screen.getByText(/A self-report does not establish competence/)).toBeDefined();
    expect(screen.getByText(/No source passage is attached to this mapping/)).toBeDefined();
  });

  it("keeps claim, source and evidence references behind a labelled evidence control", () => {
    // Arrange
    const mapping = mapped();
    renderView(ready([mappedEntry(mapping)]));

    // Act
    const control = screen.getByRole("button", {
      name: "Show evidence references for mapping 1: Design reliable HTTP APIs for internal services.",
    });

    // Assert: a native button, collapsed first, owning a region that is present but hidden. The
    // hidden references are not in the accessibility tree, so only the row and its passage list
    // are exposed as list items before the control is activated.
    expect(control.getAttribute("type")).toBe("button");
    expect(control.getAttribute("aria-expanded")).toBe("false");
    expect(control.textContent).toBe("Show evidence references");
    // The accessible name begins with the visible label and only adds the row and its heading, so a
    // speech-input user can say what the control displays (axe label-content-name-mismatch) while
    // two rows still differ by name.
    expect(control.getAttribute("aria-label")).toBe(
      "Show evidence references for mapping 1: Design reliable HTTP APIs for internal services.",
    );
    const region = ownedRegion(control);
    expect(region.hidden).toBe(true);
    expect(screen.getAllByRole("listitem")).toHaveLength(2);

    control.focus();
    expect(document.activeElement).toBe(control);

    fireEvent.click(control);
    expect(control.getAttribute("aria-expanded")).toBe("true");
    expect(control.textContent).toBe("Hide evidence references");
    expect(control.getAttribute("aria-label")).toBe(
      "Hide evidence references for mapping 1: Design reliable HTTP APIs for internal services.",
    );
    expect(region.hidden).toBe(false);
    expect(region.textContent).toContain(mapping.claimRefs[0]?.claimId ?? "");
    expect(region.textContent).toContain("at version 2");
    expect(region.textContent).toContain(mapping.sourceRefs[0]?.sourceId ?? "");
    expect(region.textContent).toContain(mapping.evidenceRefs[0] ?? "");
    expect(region.textContent).toContain("MAPS_TO_SKILL");
    expect(screen.getAllByRole("listitem")).toHaveLength(5);

    fireEvent.click(control);
    expect(control.getAttribute("aria-expanded")).toBe("false");
    expect(region.hidden).toBe(true);
    expect(screen.getAllByRole("listitem")).toHaveLength(2);
  });

  it("keeps two rows' evidence controls apart by name and opens only the chosen one", () => {
    // Arrange: two documented mappings in one panel, so both evidence controls exist together.
    renderView(ready([mappedEntry(DOCUMENTED), mappedEntry(TRANSFER)]));

    // Act
    const first = screen.getByRole("button", {
      name: "Show evidence references for mapping 1: Design reliable HTTP APIs for internal services.",
    });
    const second = screen.getByRole("button", {
      name: "Show evidence references for mapping 2: Operate game networking for a live multiplayer title.",
    });

    // Assert: the distinguishing suffix keeps the two apart while each name starts with what the
    // control displays, so neither row loses the visible label to the row identifier.
    expect(first.getAttribute("aria-label")).not.toBe(second.getAttribute("aria-label"));
    expect(second.getAttribute("aria-label")?.startsWith(second.textContent ?? "")).toBe(true);

    // Act: open the second row's references only.
    fireEvent.click(second);

    // Assert: the chosen region is shown, the other stays hidden, and the open one carries the
    // second mapping's own references rather than the first row's.
    expect(ownedRegion(second).hidden).toBe(false);
    expect(ownedRegion(first).hidden).toBe(true);
    expect(ownedRegion(second).textContent).toContain(
      "claim:0190f3a0-4001-7000-8000-abcdefabcdef",
    );
  });

  it("expands the exact source excerpt from a labelled passage control", () => {
    // Arrange
    const excerpt = "Designed public HTTP APIs for two years.";
    renderView(ready([mappedEntry(mapped({ spans: [passage(excerpt, 40)] }))]));

    // Act
    const control = screen.getByRole("button", {
      name: `Show source passage 1 of 1 for mapping 1: Design reliable HTTP APIs for internal services.`,
    });

    // Assert: the visible label is part of the accessible name, so speech input still reaches it.
    expect(control.textContent).toBe("Source passage 1 of 1");
    expect(control.getAttribute("aria-expanded")).toBe("false");
    const region = ownedRegion(control);
    expect(region.hidden).toBe(true);

    fireEvent.click(control);
    expect(control.getAttribute("aria-expanded")).toBe("true");
    expect(region.hidden).toBe(false);
    expect(region.textContent).toContain(`offsets 40 to ${String(40 + excerpt.length)}`);
    expect(region.textContent).toContain(excerpt);
    expect(region.textContent).toContain(SNAPSHOT_ID);
  });

  it("states that a mapping has no passage instead of quoting nothing", () => {
    // Arrange: the self-reported basis carries no source and no span by contract.
    const container = renderView(
      ready([
        mappedEntry(
          mapped({
            basis: "self_reported",
            sourceRefs: [],
            spans: [{ snapshotId: SNAPSHOT_ID, start: 4, end: 8, excerpt: "   " }],
          }),
        ),
      ]),
    );

    // Act and assert: a blank excerpt is stated as unavailable, and no empty quote is rendered.
    expect(screen.queryByRole("button", { name: /source passage/i })).toBeNull();
    expect(
      screen.getByText(/Source passage 1 of 1: no authorised excerpt is available/),
    ).toBeDefined();
    const paragraphs = [...container.querySelectorAll("p")];
    expect(paragraphs.every((paragraph) => (paragraph.textContent ?? "").trim().length > 0)).toBe(
      true,
    );
  });

  it("shows a transfer's scope, its requirement depth and that it needs validation", () => {
    // Arrange and act: the second fixture is the scoped transfer.
    renderView(ready(FOUR_BASES));

    // Assert: the hypothesis label, the unvalidated classification, the scope and the depth are all
    // visible, so a transfer can never read as covered experience.
    expect(screen.getByText("Possible transfer (hypothesis)")).toBeDefined();
    expect(screen.getByText("Transferable, needs validation")).toBeDefined();
    expect(screen.getByText("Transfer scope")).toBeDefined();
    expect(
      screen.getByText("UDP transport and message ordering, where latency budgets match."),
    ).toBeDefined();
    expect(
      screen.getAllByText("Working knowledge: design an endpoint without review."),
    ).toHaveLength(3);
    expect(screen.getByText("Debug packet loss on a staging build without help.")).toBeDefined();
    expect(screen.getByText(/It is a hypothesis: it needs validation/)).toBeDefined();
    expect(screen.getByText(/not proof of competence/)).toBeDefined();
  });

  it("shows the unknown case with its recommended step rather than a failure verdict", () => {
    // Arrange
    const container = renderView(ready([mappedEntry(UNKNOWN)]));

    // Act and assert: the recommendation is the diagnostic the analysis supplied, the absence is
    // explained as unknown, and no claim or source is invented for it.
    expect(screen.getByText("Unknown")).toBeDefined();
    expect(
      screen.getByText(/Ask one diagnostic question about query plans; the absence is unknown\./),
    ).toBeDefined();
    expect(
      screen.getByText(/A missing mention is unknown: it is not a confirmed gap/),
    ).toBeDefined();

    fireEvent.click(screen.getByRole("button", { name: /evidence references for mapping 1/ }));
    expect(screen.getByText("No competency claim is recorded for this mapping.")).toBeDefined();
    expect(screen.getByText("No source snapshot is pinned by this mapping.")).toBeDefined();
    expect(container.textContent).not.toContain("claim:");
    expect(container.textContent).not.toContain("source:");
  });

  it("keeps an unresolved requirement visible with its reason and shortlist", () => {
    // Arrange and act
    renderView(ready([unresolvedEntry()]));

    // Assert: the requirement is not hidden and carries no basis or classification of its own.
    expect(
      screen.getByRole("heading", {
        level: 3,
        name: "Apply dependency inversion across service boundaries.",
      }),
    ).toBeDefined();
    expect(
      screen.getByText("Unresolved: this requirement has no mapping decision yet"),
    ).toBeDefined();
    expect(screen.getByText("The decision matched more than one existing entry")).toBeDefined();
    expect(
      screen.getByText(
        /Reason recorded with the decision: The mention matched two reviewed entries/,
      ),
    ).toBeDefined();
    expect(screen.getByText(/Dependency injection/)).toBeDefined();
    expect(screen.getByText(/Design patterns/)).toBeDefined();
    expect(screen.getByRole("heading", { level: 4, name: "Shortlist" })).toBeDefined();
    expect(screen.queryByText("Documented experience")).toBeNull();
    expect(screen.queryByText("Unknown")).toBeNull();
    expect(screen.queryByText(/^Basis$/)).toBeNull();
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("says so when an unresolved decision kept no reason and no shortlist", () => {
    // Arrange and act
    renderView(
      ready([unresolvedEntry(unresolved({ outcome: "split", rationale: null, shortlist: [] }))]),
    );

    // Assert
    expect(screen.getByText("The decision split the mention across entries")).toBeDefined();
    expect(screen.getByText("The decision came with no reason recorded.")).toBeDefined();
    expect(screen.getByText("The decision kept no candidate for this mention.")).toBeDefined();
  });

  it("heads a mapping by the analysed skill when no requirement wording was supplied", () => {
    // Arrange and act: the gap result carries no requirement text until a caller combines it.
    renderView(ready([mappedEntry(mapped({ requirementText: null }))]));

    // Assert: the heading is an identifier the analysis returned, not invented copy.
    expect(screen.getByRole("heading", { level: 3, name: "skill:http-api-design" })).toBeDefined();
    expect(screen.queryByText(/Design reliable HTTP APIs/)).toBeNull();
  });

  it("states no proficiency, readiness, score or progress for any mapping", () => {
    // Arrange and act
    const container = renderView(ready(FOUR_BASES));

    // Assert: there is no scoring surface at all — no progress bar, meter, output or range control,
    // no percentage, and no rating word inside a mapping row.
    expect(container.querySelector("progress")).toBeNull();
    expect(container.querySelector("meter")).toBeNull();
    expect(container.querySelector("output")).toBeNull();
    expect(container.querySelector("input")).toBeNull();
    expect(screen.queryByRole("progressbar")).toBeNull();
    expect(container.textContent).not.toMatch(/\d\s*%/);

    for (const row of screen.getAllByRole("listitem")) {
      expect(row.textContent ?? "").not.toMatch(
        /proficien|master|ready to|qualified|hiring|probability|score|percent/i,
      );
    }
  });

  it("keeps requirement text, rationales, shortlist labels and excerpts inert", () => {
    // Arrange: hostile markup in every untrusted string the view displays.
    const markup = '<img src=x onerror="alert(1)"><script>alert(2)</script>';
    const container = renderView(
      ready([
        mappedEntry(mapped({ requirementText: `Review the ${markup} wording.` })),
        unresolvedEntry(
          unresolved({
            rationale: `The decision recorded ${markup}`,
            shortlist: [{ canonicalId: "skill:hostile", label: markup }],
          }),
        ),
      ]),
    );

    // Act: open the lineage and the passage so the payloads are rendered, not merely stored.
    fireEvent.click(
      screen.getByRole("button", { name: /evidence references for mapping 1/ }),
    );
    fireEvent.click(screen.getByRole("button", { name: /source passage 1 of 1/ }));

    // Assert: nothing was parsed as an element, and the characters stayed text.
    expect(container.querySelector("img")).toBeNull();
    expect(container.querySelector("script")).toBeNull();
    expect(container.textContent).toContain(`Review the ${markup} wording.`);
    expect(container.textContent).toContain(`The decision recorded ${markup}`);
    expect(container.textContent).toContain("Designed public HTTP APIs for two years.");
  });

  it("announces the pending read and renders no mapping list", () => {
    // Arrange and act
    renderView({ kind: "loading", label: "Loading the candidate mappings" });

    // Assert
    expect(screen.getByRole("status").textContent).toContain("Loading the candidate mappings");
    expect(screen.queryByRole("list")).toBeNull();
  });

  it("reports a typed failure with a retry control", () => {
    // Arrange
    const onRetry = vi.fn<() => void>();
    renderView({
      kind: "failed",
      message: "The candidate mappings could not be loaded.",
      code: "INTERNAL",
      onRetry,
    });

    // Act
    const alert = screen.getByRole("alert");
    const retry = screen.getByRole("button", { name: "Try again" });
    fireEvent.click(retry);

    // Assert: the message and its closed code are readable, and retry requests the read again once.
    expect(alert.textContent).toContain("The candidate mappings could not be loaded.");
    expect(alert.textContent).toContain("INTERNAL");
    expect(retry.getAttribute("type")).toBe("button");
    expect(onRetry).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("list")).toBeNull();
  });

  it("says that nothing was returned rather than showing an empty list", () => {
    // Arrange and act
    renderView(ready([]));

    // Assert
    expect(
      screen.getByRole("heading", { level: 2, name: "No mappings were returned" }),
    ).toBeDefined();
    expect(screen.queryByRole("list")).toBeNull();
  });

  it("does not claim that a partial run mapped nothing", () => {
    // Arrange and act
    renderView(ready([], "partial"));

    // Assert: the view says it could show none, not that the candidate covers none.
    expect(
      screen.getByRole("heading", { level: 2, name: "No mappings could be shown" }),
    ).toBeDefined();
    expect(screen.queryByRole("heading", { name: "No mappings were returned" })).toBeNull();
    expect(screen.getByRole("status").textContent).toContain("partial");
  });

  it("keeps a partial analysis to the entries it returned", () => {
    // Arrange: a partial run with one unresolved requirement and one mapping.
    renderView(ready([mappedEntry(), unresolvedEntry()], "partial"));

    // Act and assert: the partial state is announced and both rows are shown as returned.
    expect(screen.getByRole("status").textContent).toContain("partial");
    expect(screen.getAllByRole("heading", { level: 3 })).toHaveLength(2);
    expect(
      screen.getByText("Unresolved: this requirement has no mapping decision yet"),
    ).toBeDefined();
    expect(screen.getByText("Documented experience")).toBeDefined();
  });
});
