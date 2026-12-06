import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { ReadinessItem, ReadinessReport } from "../../api/readiness";
import {
  failureBody,
  jsonResponse,
  JOURNEY_ID,
  stubFetch,
  successBody,
} from "../../test/apiStubs";
import type { ApiStub } from "../../test/apiStubs";
import { ReadinessPage } from "./ReadinessPage";

/**
 * Page tests for the readiness view.
 *
 * Every value is synthetic: the identifiers are invented, the requirement reasons describe an
 * invented practice project, and the evidence identifiers name nothing real. The stubs answer the
 * readiness route in the envelope the contract publishes, so an assertion is about the page's
 * behaviour rather than about a hand-built document.
 *
 * The tests are the page's acceptance: three coverage groups with the report's own counts, a
 * review flag that stays in its group, evidence identifiers that stay inside the page, the runtime's
 * reason rendered verbatim through the sanitiser, the one recommendation, the pinned identifiers,
 * the four announced read states and the absence of any score, ratio or prediction.
 */

/** Path the page reads, built the way the API module builds it. */
const READINESS_PATH = `/api/v1/journeys/${encodeURIComponent(JOURNEY_ID)}/readiness`;

/** Plan the synthetic report covers. */
const PLAN_ID = "plan:0190f3a0-0000-7000-8000-abcdefabcdef";

/** Plan version the report was folded at. */
const PLAN_VERSION = 7;

/** Readiness policy version the coverage was computed under. */
const POLICY_VERSION = "readiness-policy/3";

/** Event watermark the projections were rebuilt to. */
const WATERMARK = 42;

/** Requirement the report flags for review inside the adequate group. */
const REQUIREMENT_A = "requirement:0190f3a0-1000-7000-8000-abcdefabcdef";

/** Second requirement the report reports as adequate. */
const REQUIREMENT_B = "requirement:0190f3a0-2000-7000-8000-abcdefabcdef";

/** Requirement the report reports as partially covered. */
const REQUIREMENT_C = "requirement:0190f3a0-3000-7000-8000-abcdefabcdef";

/** Requirement the report reports as missing, with no evidence at all. */
const REQUIREMENT_D = "requirement:0190f3a0-4000-7000-8000-abcdefabcdef";

/** Second missing requirement, whose reason carries raw HTML that must not execute. */
const REQUIREMENT_E = "requirement:0190f3a0-5000-7000-8000-abcdefabcdef";

/** Evidence cited by two adequate rows and the partial row. */
const EVIDENCE_A = "evidence:0190f3a0-6000-7000-8000-abcdefabcdef";

/** Evidence cited by the flagged adequate row only. */
const EVIDENCE_B = "evidence:0190f3a0-7000-7000-8000-abcdefabcdef";

/** Evidence the recommendation alone cites. */
const EVIDENCE_C = "evidence:0190f3a0-8000-7000-8000-abcdefabcdef";

/** Objective the adequate rows address. */
const OBJECTIVE_A = "objective:0190f3a0-9000-7000-8000-abcdefabcdef";

/** Objective the partial row and the recommendation address. */
const OBJECTIVE_B = "objective:0190f3a0-a000-7000-8000-abcdefabcdef";

/** Activity the report recommends next. */
const ACTIVITY_ID = "activity:0190f3a0-b000-7000-8000-abcdefabcdef";

/** Title of the recommended activity. */
const NEXT_ACTION_TITLE = "Rehearse a fixture-backed system design review";

/** Reason the runtime gives for the recommended activity. */
const NEXT_ACTION_REASON = "This activity follows from the evidence the report already counts.";

/** Optional commentary the runtime wrote beside the counts. */
const NARRATION = "The runtime wrote this note beside the counts it reported.";

/** Every requirement identifier the default report carries. */
const ALL_REQUIREMENTS: readonly string[] = [
  REQUIREMENT_A,
  REQUIREMENT_B,
  REQUIREMENT_C,
  REQUIREMENT_D,
  REQUIREMENT_E,
];

/**
 * Builds one report row.
 * @param overrides Members to replace in the default row.
 * @returns The readiness row.
 */
function item(overrides: Partial<ReadinessItem>): ReadinessItem {
  return {
    schema_version: 1,
    requirement_id: REQUIREMENT_A,
    priority: "essential",
    coverage: "adequate",
    evidence_ids: [EVIDENCE_A],
    objective_ids: [OBJECTIVE_A],
    reason: "Accepted evidence covers this requirement at its scope.",
    needs_review: false,
    ...overrides,
  };
}

/**
 * The default report: five rows across all three coverage states and one recommendation.
 *
 * The rows carry the order the contract fixes, which is the requirement identifier order.
 */
const READY_REPORT: ReadinessReport = {
  schema_version: 1,
  plan_id: PLAN_ID,
  plan_version: PLAN_VERSION,
  policy_version: POLICY_VERSION,
  watermark: WATERMARK,
  narration: NARRATION,
  items: [
    item({
      requirement_id: REQUIREMENT_A,
      evidence_ids: [EVIDENCE_A, EVIDENCE_B],
      needs_review: true,
    }),
    item({
      requirement_id: REQUIREMENT_B,
      reason: "Accepted evidence from two stored records covers this requirement.",
    }),
    item({
      requirement_id: REQUIREMENT_C,
      coverage: "partial",
      priority: "desirable",
      evidence_ids: [EVIDENCE_A],
      objective_ids: [OBJECTIVE_B],
      reason: "**Some evidence** covers part of this requirement, so partial coverage is reported.",
    }),
    item({
      requirement_id: REQUIREMENT_D,
      coverage: "missing",
      priority: "uncertain",
      evidence_ids: [],
      objective_ids: [],
      reason: "Nothing supports this requirement, so missing coverage is reported.",
    }),
    item({
      requirement_id: REQUIREMENT_E,
      coverage: "missing",
      priority: "uncertain",
      evidence_ids: [],
      objective_ids: [],
      reason:
        "<script>window.__readinessInjection = true;</script>\n\nNothing supports this requirement either.",
    }),
  ],
  next_action: {
    schema_version: 1,
    activity_id: ACTIVITY_ID,
    title: NEXT_ACTION_TITLE,
    minutes: 45,
    reason: NEXT_ACTION_REASON,
    objective_ids: [OBJECTIVE_B],
    evidence_ids: [EVIDENCE_C],
  },
};

/**
 * Builds one report from the default one.
 * @param overrides Members to replace.
 * @returns A fresh report document.
 */
function reportWith(overrides: Partial<ReadinessReport> = {}): ReadinessReport {
  return { ...READY_REPORT, ...overrides };
}

/**
 * Wraps a report in the success envelope the route answers with.
 * @param report Payload to serialise.
 * @returns The enveloped response.
 */
function reportResponse(report: ReadinessReport): Response {
  return jsonResponse(200, successBody(report));
}

/**
 * Mounts the page with one stubbed fetch table.
 *
 * The page takes the journey identifier as a prop and reads no router state, so a test renders it
 * directly instead of editing the application's route table.
 * @param options Stubs to answer with, or a report for the default single answer, plus the pin.
 * @returns Nothing; the page is rendered into the testing document.
 */
function renderPage(
  options: {
    readonly stubs?: readonly ApiStub[];
    readonly report?: ReadinessReport;
    readonly planVersion?: number | null;
  } = {},
): void {
  const stubs = options.stubs ?? [
    {
      path: READINESS_PATH,
      respond: () => reportResponse(options.report ?? READY_REPORT),
    },
  ];
  vi.stubGlobal("fetch", stubFetch(stubs));
  render(
    <ReadinessPage journeyId={JOURNEY_ID} planVersion={options.planVersion ?? null} />,
  );
}

/**
 * Waits for the three coverage groups and returns their regions.
 * @returns The three labelled group regions.
 */
async function readyGroups(): Promise<{
  readonly adequate: HTMLElement;
  readonly partial: HTMLElement;
  readonly missing: HTMLElement;
}> {
  const adequate = await screen.findByRole("region", { name: "Adequate coverage" });
  return {
    adequate,
    partial: screen.getByRole("region", { name: "Partial coverage" }),
    missing: screen.getByRole("region", { name: "Missing coverage" }),
  };
}

/**
 * Finds the row of one requirement inside a coverage group.
 * @param region The group region the row must be inside.
 * @param requirementId Identifier the row's heading names.
 * @returns The row element.
 * @throws Error If the group holds no row with that heading.
 */
function rowOf(region: HTMLElement, requirementId: string): HTMLElement {
  const heading = within(region).getByRole("heading", { level: 3, name: requirementId });
  const row = heading.closest("li");
  if (row === null) {
    throw new Error(`no row for ${requirementId}`);
  }
  return row;
}

/**
 * Reads one element by identifier, failing the test when it is absent.
 * @param id Identifier the page wrote, without the leading hash.
 * @returns The element carrying that identifier.
 * @throws Error If the page holds no element with that identifier.
 */
function elementById(id: string): HTMLElement {
  const element = document.getElementById(id);
  if (element === null) {
    throw new Error(`no element with id ${id}`);
  }
  return element;
}

/**
 * Reads the same-page target of one evidence link.
 * @param link Link the row or recommendation rendered.
 * @returns The fragment target that element was found at.
 * @throws Error If the link does not point inside this page.
 */
function inPageTarget(link: HTMLElement): HTMLElement {
  const href = link.getAttribute("href") ?? "";
  if (!href.startsWith("#")) {
    throw new Error(`evidence link leaves the page: ${href}`);
  }
  return elementById(href.slice(1));
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("ReadinessPage", () => {
  it("groups every requirement into exactly one labelled coverage group with the report's count", async () => {
    // Arrange
    renderPage();

    // Act
    const groups = await readyGroups();
    const regions = [groups.adequate, groups.partial, groups.missing];

    // Assert
    expect(within(groups.adequate).getByText("2 requirements")).toBeDefined();
    expect(within(groups.partial).getByText("1 requirement")).toBeDefined();
    expect(within(groups.missing).getByText("2 requirements")).toBeDefined();

    for (const requirementId of ALL_REQUIREMENTS) {
      const appearances = regions.filter(
        (region) =>
          within(region).queryAllByRole("heading", { level: 3, name: requirementId }).length === 1,
      );
      expect(appearances.length).toBe(1);
    }
  });

  it("keeps an empty coverage group visible with its zero count", async () => {
    // Arrange
    renderPage({
      report: reportWith({
        items: [item({ requirement_id: REQUIREMENT_A, evidence_ids: [EVIDENCE_A] })],
      }),
    });

    // Act
    const groups = await readyGroups();

    // Assert
    expect(within(groups.partial).getByText("0 requirements")).toBeDefined();
    expect(
      within(groups.partial).getByText(/No requirement is reported with this coverage/),
    ).toBeDefined();
    expect(within(groups.missing).getByText("0 requirements")).toBeDefined();
    expect(
      within(groups.missing).getByText(/No requirement is reported with this coverage/),
    ).toBeDefined();
  });

  it("marks a review flag in its own right without moving the row to another group", async () => {
    // Arrange
    renderPage();

    // Act
    const { adequate, partial } = await readyGroups();
    const flaggedRow = rowOf(adequate, REQUIREMENT_A);
    const unflaggedRow = rowOf(adequate, REQUIREMENT_B);

    // Assert
    expect(within(flaggedRow).getByText(/Needs review/)).toBeDefined();
    expect(within(flaggedRow).getByText("Adequate coverage")).toBeDefined();
    expect(within(unflaggedRow).queryByText(/Needs review/)).toBeNull();
    expect(within(partial).queryByText(/Needs review/)).toBeNull();
    expect(within(partial).queryByRole("heading", { level: 3, name: REQUIREMENT_A })).toBeNull();
  });

  it("names every evidence identifier with a link that stays inside the page", async () => {
    // Arrange
    renderPage();

    // Act
    const { adequate, missing } = await readyGroups();
    const flaggedRow = rowOf(adequate, REQUIREMENT_A);
    const links = within(flaggedRow).getAllByRole("link");
    const evidenceA = within(flaggedRow).getByRole("link", { name: EVIDENCE_A });

    // Assert
    expect(links.length).toBe(2);
    for (const link of links) {
      expect(link.textContent).toMatch(/^evidence:/);
      const entry = inPageTarget(link);
      expect(entry.textContent).toContain(link.textContent ?? "");
    }
    // The link target is the register entry, which names the rows that cite the same evidence.
    const entryForA = inPageTarget(evidenceA);
    expect(within(entryForA).getByText(REQUIREMENT_A)).toBeDefined();
    expect(within(entryForA).getByText(REQUIREMENT_C)).toBeDefined();
    const register = screen.getByRole("region", { name: "Evidence identifiers in this report" });
    expect(within(register).getByText(EVIDENCE_B)).toBeDefined();
    expect(
      within(rowOf(missing, REQUIREMENT_D)).getByText(
        "No evidence identifier is recorded for this requirement.",
      ),
    ).toBeDefined();
    for (const link of screen.getAllByRole("link")) {
      expect(link.getAttribute("href") ?? "").toMatch(/^#/);
    }
  });

  it("renders the runtime's own reason verbatim through the sanitised path", async () => {
    // Arrange
    renderPage();

    // Act
    const { adequate, partial, missing } = await readyGroups();
    const plainReason = within(rowOf(adequate, REQUIREMENT_A)).getByText(
      "Accepted evidence covers this requirement at its scope.",
    );
    const emphasised = within(rowOf(partial, REQUIREMENT_C)).getByText("Some evidence");
    const sanitisedRow = rowOf(missing, REQUIREMENT_E);

    // Assert
    expect(plainReason.tagName).toBe("P");
    expect(emphasised.tagName).toBe("STRONG");
    expect(
      within(sanitisedRow).getByText(/Nothing supports this requirement either\./),
    ).toBeDefined();
    expect(document.querySelector("script")).toBeNull();
    expect(document.body.textContent).not.toContain("__readinessInjection");
  });

  it("shows the recommendation with its title, effort, identifiers and reason", async () => {
    // Arrange
    renderPage();

    // Act
    const panel = await screen.findByRole("region", { name: "Next action" });

    // Assert
    expect(
      within(panel).getByRole("heading", { level: 3, name: NEXT_ACTION_TITLE }),
    ).toBeDefined();
    expect(within(panel).getByText("45 minutes")).toBeDefined();
    expect(within(panel).getByText(ACTIVITY_ID)).toBeDefined();
    expect(within(panel).getByText(OBJECTIVE_B)).toBeDefined();
    const evidenceLink = within(panel).getByRole("link", { name: EVIDENCE_C });
    expect(inPageTarget(evidenceLink).textContent).toContain(EVIDENCE_C);
    expect(within(panel).getByText(NEXT_ACTION_REASON)).toBeDefined();
  });

  it("says the plan schedules nothing further rather than that the learner is ready", async () => {
    // Arrange
    renderPage({ report: reportWith({ next_action: null }) });

    // Act
    const panel = await screen.findByRole("region", { name: "Next action" });

    // Assert
    expect(within(panel).getByText("The plan schedules nothing further.")).toBeDefined();
    expect(
      within(panel).getByText(/not a statement that you are ready/i),
    ).toBeDefined();
    expect(within(panel).queryByRole("heading", { level: 3 })).toBeNull();
    expect(within(panel).queryByRole("link")).toBeNull();
  });

  it("states that readiness is preparation evidence, not a prediction or a mastery claim", async () => {
    // Arrange
    renderPage();

    // Act
    await readyGroups();
    const page = screen.getByRole("region", { name: "Readiness" });
    const text = page.textContent ?? "";

    // Assert
    expect(text).toContain("preparation evidence derived from records");
    expect(text).toContain("not a hiring prediction");
    expect(text).toContain("not a claim that you have mastered anything");
  });

  it("adds no score, ratio or percentage to the report", async () => {
    // Arrange
    renderPage();

    // Act
    await readyGroups();
    const page = screen.getByRole("region", { name: "Readiness" });
    const text = page.textContent ?? "";

    // Assert
    expect(page.querySelector("progress")).toBeNull();
    expect(text).not.toMatch(/\d+%/);
    expect(text).not.toMatch(/\bscore\b/i);
    expect(text).not.toMatch(/\bpercentage\b/i);
    expect(text).not.toMatch(/\bchance\b/i);
    expect(text).not.toMatch(/probability/i);
    expect(text).not.toMatch(/employab/i);
    expect(text).not.toMatch(/\d+\s+of\s+\d+/);
  });

  it("shows the plan, plan version, policy version and evidence watermark it read", async () => {
    // Arrange
    renderPage();

    // Act
    const pinned = await screen.findByRole("region", {
      name: "What this report is pinned to",
    });

    // Assert
    expect(within(pinned).getByText(PLAN_ID)).toBeDefined();
    expect(within(pinned).getByText(String(PLAN_VERSION))).toBeDefined();
    expect(within(pinned).getByText(POLICY_VERSION)).toBeDefined();
    expect(within(pinned).getByText(String(WATERMARK))).toBeDefined();
  });

  it("renders the runtime's optional commentary through the sanitised path", async () => {
    // Arrange
    renderPage();

    // Act
    const commentary = await screen.findByRole("region", {
      name: "Commentary from the runtime",
    });

    // Assert
    expect(within(commentary).getByText(NARRATION)).toBeDefined();
  });

  it("renders no commentary region when the report carries none", async () => {
    // Arrange
    renderPage({ report: reportWith({ narration: null }) });

    // Act
    await readyGroups();

    // Assert
    expect(screen.queryByRole("region", { name: "Commentary from the runtime" })).toBeNull();
  });

  it("announces the pending read instead of a blank page", () => {
    // Arrange
    renderPage({
      stubs: [
        {
          path: READINESS_PATH,
          respond: () => new Promise<Response>(() => {
            // A response that never settles keeps the page in its pending state for this assertion.
          }),
        },
      ],
    });

    // Act
    const status = screen.getByRole("status");

    // Assert
    expect(status.textContent).toContain("Reading the readiness report");
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    expect(screen.getByRole("heading", { level: 1, name: "Readiness" })).toBeDefined();
  });

  it("states that there is no approved plan to report on, and reads again on request", async () => {
    // Arrange
    let calls = 0;
    const stubs: readonly ApiStub[] = [
      {
        path: READINESS_PATH,
        respond: () => {
          calls += 1;
          return calls === 1
            ? jsonResponse(
                404,
                failureBody("NOT_FOUND", "The requested record is not available."),
              )
            : reportResponse(READY_REPORT);
        },
      },
    ];
    renderPage({ stubs });

    // Act
    const heading = await screen.findByRole("heading", {
      level: 2,
      name: "No approved plan to report on",
    });

    // Assert the absent-plan state is explained and announced before the retry replaces it.
    expect(heading).toBeDefined();
    expect(screen.getByRole("status").textContent).toContain(
      "no approved plan version this session can report on",
    );
    expect(
      screen.getByText(/no approved plan version this session can report on/i),
    ).toBeDefined();
    fireEvent.click(screen.getByRole("button", { name: "Read the report again" }));
    expect(await screen.findByRole("region", { name: "Adequate coverage" })).toBeDefined();
    expect(calls).toBe(2);
  });

  it("treats a report with no row as the same honest no-plan state", async () => {
    // Arrange
    renderPage({ report: reportWith({ items: [] }) });

    // Act
    const heading = await screen.findByRole("heading", {
      level: 2,
      name: "No approved plan to report on",
    });

    // Assert
    expect(heading).toBeDefined();
    expect(screen.queryByRole("region", { name: "Adequate coverage" })).toBeNull();
  });

  it("announces a refused session without offering a retry that cannot succeed", async () => {
    // Arrange
    renderPage({
      stubs: [
        {
          path: READINESS_PATH,
          respond: () =>
            jsonResponse(
              401,
              failureBody("UNAUTHENTICATED", "Sign in again.", { retryable: false }),
            ),
        },
      ],
    });

    // Act
    const alert = await screen.findByRole("alert");

    // Assert
    expect(
      within(alert).getByRole("heading", { level: 2, name: "Your session was refused" }),
    ).toBeDefined();
    expect(within(alert).queryByRole("button")).toBeNull();
    await waitFor(() => {
      expect(document.activeElement).toBe(alert);
    });
  });

  it("announces an unreadable response instead of rendering its contents", async () => {
    // Arrange
    renderPage({
      stubs: [
        {
          path: READINESS_PATH,
          respond: () => jsonResponse(200, successBody({ plan_id: PLAN_ID })),
        },
      ],
    });

    // Act
    const alert = await screen.findByRole("alert");

    // Assert
    expect(
      within(alert).getByRole("heading", {
        level: 2,
        name: "The readiness report could not be read",
      }),
    ).toBeDefined();
    expect(within(alert).getByText("INTERNAL")).toBeDefined();
    await waitFor(() => {
      expect(document.activeElement).toBe(alert);
    });
  });

  it("announces a non-JSON failure without echoing the foreign body", async () => {
    // Arrange
    renderPage({
      stubs: [
        {
          path: READINESS_PATH,
          respond: () =>
            new Response("<html><body>Bad gateway</body></html>", {
              status: 502,
              headers: { "Content-Type": "text/html" },
            }),
        },
      ],
    });

    // Act
    const alert = await screen.findByRole("alert");

    // Assert
    expect(screen.queryByText(/Bad gateway/i)).toBeNull();
    expect(within(alert).getByText("INTERNAL")).toBeDefined();
  });

  it("pins the plan version it is given in the request and in the rendered facts", async () => {
    // Arrange
    renderPage({
      planVersion: PLAN_VERSION,
      stubs: [
        {
          path: `${READINESS_PATH}?plan_version=${String(PLAN_VERSION)}`,
          respond: () => reportResponse(READY_REPORT),
        },
      ],
    });

    // Act
    await readyGroups();
    const pinned = screen.getByRole("region", { name: "What this report is pinned to" });

    // Assert
    expect(within(pinned).getByText(String(PLAN_VERSION))).toBeDefined();
  });

  it("gives the page one top-level heading and a labelled landmark for every region", async () => {
    // Arrange
    renderPage();

    // Act
    await readyGroups();

    // Assert
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    expect(screen.getByRole("region", { name: "Readiness" })).toBeDefined();
    for (const name of [
      "Adequate coverage",
      "Partial coverage",
      "Missing coverage",
      "Next action",
      "What this report is pinned to",
      "Evidence identifiers in this report",
    ]) {
      expect(screen.getByRole("region", { name })).toBeDefined();
    }
  });
});
