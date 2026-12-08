import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { NextAction, NextActionReport } from "../../api/progress";
import type { PathProgress, ProgressReport } from "../../api/pathProgress";
import type { ReadinessItem, ReadinessReport } from "../../api/readiness";
import {
  failureBody,
  jsonResponse,
  JOURNEY_ID,
  stubFetch,
  successBody,
} from "../../test/apiStubs";
import type { ApiStub } from "../../test/apiStubs";
import { ProgressPage } from "./ProgressPage";

/**
 * Page tests for the progress dashboard.
 *
 * Every value is synthetic: identifiers are invented, the requirement rows describe an invented
 * practice project, and no evidence identifier names a real record. The progress, readiness and
 * path-progress stubs answer in the envelopes the contract publishes, so each assertion is about the
 * page's behaviour rather than about a hand-built document.
 *
 * The tests are the page's acceptance: the runtime's recommendation rendered verbatim and pinned,
 * the honest wording of an absent recommendation, the recorded work and stored skill evidence shown
 * above the pinned provenance with their own states, coverage counts that stay in their own
 * preparation-evidence region with the review flag intact and the demonstrated evidence linked to a
 * same-page register, the announced states of all three reads, the limitation panel's remaining
 * claims, and the absence of any percentage, score or readiness figure.
 */

/** Path the page reads for the next-action report, built the way the API module builds it. */
const PROGRESS_PATH = `/api/v1/journeys/${encodeURIComponent(JOURNEY_ID)}/progress`;

/** Path the page reads for the readiness report that supplies the coverage counts. */
const READINESS_PATH = `/api/v1/journeys/${encodeURIComponent(JOURNEY_ID)}/readiness`;

/** Path the page reads for the recorded work and stored skill evidence of the journey's path. */
const PATH_PROGRESS_PATH = `/api/v1/journeys/${encodeURIComponent(JOURNEY_ID)}/path/progress`;

/** Approved plan both synthetic documents belong to. */
const PLAN_ID = "plan:0190f410-0000-7000-8000-abcdefabcdef";

/** Approved plan version both documents were folded at. */
const PLAN_VERSION = 3;

/** Event watermark the progress report was projected at. */
const WATERMARK = 58;

/** Readiness policy version the coverage was computed under. */
const POLICY_VERSION = "readiness-policy/3";

/** Activity the progress report recommends. */
const ACTIVITY_ID = "activity:0190f410-1000-7000-8000-abcdefabcdef";

/** Title of the recommended activity, rendered exactly as the report carries it. */
const ACTIVITY_TITLE = "Rehearse a fixture-backed system design review";

/** Exact integer effort of the recommended activity. */
const ACTIVITY_MINUTES = 45;

/** Reason the runtime gives for recommending this activity. */
const ACTIVITY_REASON =
  "This activity follows from the evidence the readiness read already counts.";

/** Objective the recommended activity advances. */
const OBJECTIVE_A = "objective:0190f410-2000-7000-8000-abcdefabcdef";

/** Second objective the recommended activity advances. */
const OBJECTIVE_B = "objective:0190f410-3000-7000-8000-abcdefabcdef";

/** Evidence the recommendation cites, which no requirement row cites. */
const EVIDENCE_ACTION = "evidence:0190f410-4000-7000-8000-abcdefabcdef";

/** Evidence the demonstrated row and the recommendation both cite. */
const EVIDENCE_SHARED = "evidence:0190f410-5000-7000-8000-abcdefabcdef";

/** Evidence only the flagged demonstrated row cites. */
const EVIDENCE_DEMONSTRATED = "evidence:0190f410-6000-7000-8000-abcdefabcdef";

/** Requirement the readiness read reports as adequately covered and flags for review. */
const REQUIREMENT_DEMONSTRATED = "requirement:0190f410-7000-7000-8000-abcdefabcdef";

/** Second adequately covered requirement, which cites no evidence at all. */
const REQUIREMENT_SECOND = "requirement:0190f410-8000-7000-8000-abcdefabcdef";

/** Requirement the readiness read reports as partially covered. */
const REQUIREMENT_PARTIAL = "requirement:0190f410-9000-7000-8000-abcdefabcdef";

/** Requirement the readiness read reports as missing entirely. */
const REQUIREMENT_MISSING = "requirement:0190f410-a000-7000-8000-abcdefabcdef";

/**
 * Builds one readiness row.
 * @param overrides Members to replace in the default row.
 * @returns The readiness row.
 */
function item(overrides: Partial<ReadinessItem>): ReadinessItem {
  return {
    schema_version: 1,
    requirement_id: REQUIREMENT_SECOND,
    priority: "essential",
    coverage: "adequate",
    evidence_ids: [],
    objective_ids: [],
    reason: "Accepted evidence covers this requirement at its scope.",
    needs_review: false,
    ...overrides,
  };
}

/**
 * Builds one next-action report from the default one.
 * @param overrides Members to replace.
 * @returns A fresh progress document.
 */
function reportWith(overrides: Partial<NextActionReport> = {}): NextActionReport {
  return { ...READY_REPORT, ...overrides };
}

/**
 * Builds one recommendation from the default one.
 * @param overrides Members to replace.
 * @returns A fresh recommendation.
 */
function actionWith(overrides: Partial<NextAction> = {}): NextAction {
  return { ...READY_ACTION, ...overrides };
}

/**
 * Builds one coverage report from the default one.
 * @param overrides Members to replace.
 * @returns A fresh readiness document.
 */
function coverageWith(overrides: Partial<ReadinessReport> = {}): ReadinessReport {
  return { ...COVERAGE_REPORT, ...overrides };
}

/** The recommendation the default progress report carries. */
const READY_ACTION: NextAction = {
  schema_version: 1,
  activity_id: ACTIVITY_ID,
  title: ACTIVITY_TITLE,
  minutes: ACTIVITY_MINUTES,
  reason: ACTIVITY_REASON,
  objective_ids: [OBJECTIVE_A, OBJECTIVE_B],
  evidence_ids: [EVIDENCE_ACTION, EVIDENCE_SHARED],
};

/** The default progress report: one recommendation pinned to plan version and watermark. */
const READY_REPORT: NextActionReport = {
  schema_version: 1,
  plan_id: PLAN_ID,
  plan_version: PLAN_VERSION,
  watermark: WATERMARK,
  next_action: READY_ACTION,
};

/**
 * The default coverage report: two adequate rows (one flagged for review), one partial and one
 * missing, with evidence shared between a row and the recommendation.
 */
const COVERAGE_REPORT: ReadinessReport = {
  schema_version: 1,
  plan_id: PLAN_ID,
  plan_version: PLAN_VERSION,
  policy_version: POLICY_VERSION,
  watermark: WATERMARK,
  narration: null,
  items: [
    item({
      requirement_id: REQUIREMENT_DEMONSTRATED,
      evidence_ids: [EVIDENCE_DEMONSTRATED, EVIDENCE_SHARED],
      needs_review: true,
    }),
    item({ requirement_id: REQUIREMENT_SECOND }),
    item({
      requirement_id: REQUIREMENT_PARTIAL,
      priority: "desirable",
      coverage: "partial",
      evidence_ids: [EVIDENCE_SHARED],
    }),
    item({
      requirement_id: REQUIREMENT_MISSING,
      priority: "uncertain",
      coverage: "missing",
      reason: "Nothing supports this requirement, so missing coverage is reported.",
    }),
  ],
};

/**
 * Builds the two request paths for one plan version pin.
 * @param planVersion Pin to append, or null for the active version.
 * @returns The paths the page's two plan-pinned reads address.
 */
function pathsFor(planVersion: number | null): { readonly progress: string; readonly readiness: string } {
  const query = planVersion === null ? "" : `?plan_version=${String(planVersion)}`;
  return { progress: `${PROGRESS_PATH}${query}`, readiness: `${READINESS_PATH}${query}` };
}

/**
 * Watermark the path-progress read was folded at, deliberately different from the recommendation's.
 */
const PATH_WATERMARK = 63;

/** Path version the synthetic path-progress document belongs to. */
const PATH_VERSION = 2;

/** Goal version the synthetic step fold was derived under. */
const GOAL_VERSION = 1;

/** Stored skill identifier the recorded-progress region reports, invented for this file. */
const SKILL_DEMONSTRATED = "skill:0190f410-c000-7000-8000-abcdefabcdef";

/** Evidence record the stored skill row names, distinct from the recommendation's evidence. */
const SKILL_EVIDENCE = "evidence:0190f410-d000-7000-8000-abcdefabcdef";

/** The path-progress report the default stub answers with, as the route publishes it. */
const PATH_REPORT: ProgressReport = {
  watermark: PATH_WATERMARK,
  plan_version: PLAN_VERSION,
  path_version: PATH_VERSION,
  counts: {
    planned_activities: 8,
    completed_activities: 3,
    attempts: 2,
    accepted_evaluations: 1,
  },
  learned_minutes: 90,
  planned_minutes: 480,
  skills: [
    {
      skill_id: SKILL_DEMONSTRATED,
      state: "demonstrated",
      evidence_ids: [SKILL_EVIDENCE],
      objective_ids: [OBJECTIVE_A],
      watermark: PATH_WATERMARK,
    },
  ],
  demonstrated: 1,
  needs_review: 0,
  not_assessed: 0,
};

/** The whole path-progress document the default stub answers with. */
const PATH_PROGRESS: PathProgress = {
  schema_version: 1,
  progress_check: {
    schema_version: 1,
    path_version: PATH_VERSION,
    goal_version: GOAL_VERSION,
    watermark: PATH_WATERMARK,
    steps: [],
    next_step: null,
    reason: null,
  },
  progress_report: PATH_REPORT,
};

/** Props of one mounted page instance. */
type RenderOptions = {
  /** Stubs answering the progress route; the default answers with the ready report. */
  readonly progressStubs?: readonly ApiStub[];
  /** Stubs answering the readiness route; the default answers with the coverage report. */
  readonly coverageStubs?: readonly ApiStub[];
  /** Stubs answering the path-progress route; the default answers with the recorded progress. */
  readonly pathStubs?: readonly ApiStub[];
  /** Report the default progress stub answers with. */
  readonly report?: NextActionReport;
  /** Report the default coverage stub answers with. */
  readonly coverage?: ReadinessReport;
  /** Document the default path-progress stub answers with. */
  readonly pathProgress?: PathProgress;
  /** Plan version pin passed to the page, or null for the active version. */
  readonly planVersion?: number | null;
};

/**
 * Mounts the page with one stubbed fetch table.
 *
 * The page takes the journey identifier and the pin as props and reads no router state, so a test
 * renders it directly instead of editing the application's route table. It is mounted in a
 * `MemoryRouter` because the recorded-progress summary's one control is a router link.
 * @param options Stubs to answer with, the payloads the default stubs carry and the pin.
 * @returns Nothing; the page is rendered into the testing document.
 */
function renderPage(options: RenderOptions = {}): void {
  const planVersion = options.planVersion ?? null;
  const paths = pathsFor(planVersion);
  const stubs: readonly ApiStub[] = [
    ...(options.progressStubs ?? [
      {
        path: paths.progress,
        respond: () =>
          jsonResponse(200, successBody(options.report ?? READY_REPORT)),
      },
    ]),
    ...(options.coverageStubs ?? [
      {
        path: paths.readiness,
        respond: () =>
          jsonResponse(200, successBody(options.coverage ?? COVERAGE_REPORT)),
      },
    ]),
    ...(options.pathStubs ?? [
      {
        path: PATH_PROGRESS_PATH,
        respond: () =>
          jsonResponse(200, successBody(options.pathProgress ?? PATH_PROGRESS)),
      },
    ]),
  ];
  vi.stubGlobal("fetch", stubFetch(stubs));
  render(
    <MemoryRouter>
      <ProgressPage journeyId={JOURNEY_ID} planVersion={planVersion} />
    </MemoryRouter>,
  );
}

/**
 * Waits for the settled dashboard and returns the recommendation region.
 * @returns The labelled next-action region.
 */
async function recommendation(): Promise<HTMLElement> {
  return await screen.findByRole("region", { name: "Next action" });
}

/**
 * Waits for the settled dashboard and returns the preparation-evidence region.
 * @returns The labelled preparation-evidence region.
 */
async function preparation(): Promise<HTMLElement> {
  return await screen.findByRole("region", { name: "Preparation evidence for requirements" });
}

/**
 * Waits for the settled recorded-progress summary and returns its "What you did" section.
 * @returns The labelled recorded-work section.
 */
async function recordedWork(): Promise<HTMLElement> {
  return await screen.findByRole("region", { name: "What you did" });
}

/**
 * Reads one fact's value from a region's definition list.
 * @param region Region that carries the fact.
 * @param term Exact label the fact was rendered with.
 * @returns The value text beside the label.
 * @throws Error If the region carries no such term or the term has no value.
 */
function factValue(region: HTMLElement, term: string): string {
  const value = within(region).getByText(term).nextElementSibling;
  if (value === null) {
    throw new Error(`no value for ${term}`);
  }
  return value.textContent ?? "";
}

/**
 * Waits for the three coverage groups and returns their labelled regions.
 * @returns The three group regions, in the page's presentation order.
 */
async function coverageGroups(): Promise<{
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
  const heading = within(region).getByRole("heading", { level: 4, name: requirementId });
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

describe("ProgressPage", () => {
  it("renders the recommendation exactly as the runtime stated it", async () => {
    // Arrange
    renderPage();

    // Act
    const panel = await recommendation();

    // Assert the five fields the report publishes for the recommendation.
    expect(within(panel).getByRole("heading", { level: 3, name: ACTIVITY_TITLE })).toBeDefined();
    expect(within(panel).getByText(`${String(ACTIVITY_MINUTES)} minutes`)).toBeDefined();
    expect(within(panel).getByText(ACTIVITY_ID)).toBeDefined();
    expect(within(panel).getByText(OBJECTIVE_A)).toBeDefined();
    expect(within(panel).getByText(OBJECTIVE_B)).toBeDefined();
    const reason = within(panel).getByText(ACTIVITY_REASON);
    expect(reason.textContent).toBe(ACTIVITY_REASON);
  });

  it("shows the plan, plan version and watermark the recommendation was folded at", async () => {
    // Arrange
    renderPage();

    // Act
    const pinned = await screen.findByRole("region", {
      name: "What this recommendation is pinned to",
    });

    // Assert every pin is the report's own value and none is recomputed.
    expect(within(pinned).getByText(PLAN_ID)).toBeDefined();
    expect(within(pinned).getByText(String(PLAN_VERSION))).toBeDefined();
    expect(within(pinned).getByText(String(WATERMARK))).toBeDefined();
  });

  it("renders the recommendation's reason as text and never executes raw markup", async () => {
    // Arrange
    const reason =
      "<script>window.__progressInjection = true;</script>\n\nThe runtime wrote this reason.";
    renderPage({ report: reportWith({ next_action: actionWith({ reason }) }) });

    // Act
    const panel = await recommendation();

    // Assert the prose is rendered, and the raw element was dropped before rendering.
    expect(within(panel).getByText("The runtime wrote this reason.")).toBeDefined();
    expect(document.querySelector("script")).toBeNull();
    expect(document.body.textContent).not.toContain("__progressInjection");
  });

  it("states only that no next activity was reported, without reading readiness into it", async () => {
    // Arrange
    renderPage({ report: reportWith({ next_action: null }) });

    // Act
    const panel = await recommendation();
    const text = panel.textContent ?? "";

    // Assert the exact sentence plus the refusal to explain the absence.
    expect(within(panel).getByText("The read reports no next activity for this plan version.")).toBeDefined();
    expect(within(panel).getByText(/The payload does not say why, and this page does not guess/)).toBeDefined();
    expect(text).not.toMatch(/completed|complete|ready|mastered|demonstrated/i);
    expect(within(panel).queryByRole("heading", { level: 3 })).toBeNull();
    expect(within(panel).queryByRole("link")).toBeNull();
  });

  it("keeps the recommendation pinned when it reports no next activity", async () => {
    // Arrange
    renderPage({ report: reportWith({ next_action: null }) });

    // Act
    const pinned = await screen.findByRole("region", {
      name: "What this recommendation is pinned to",
    });

    // Assert the absent recommendation is still pinned to the state it was folded from.
    expect(within(pinned).getByText(PLAN_ID)).toBeDefined();
    expect(within(pinned).getByText(String(PLAN_VERSION))).toBeDefined();
    expect(within(pinned).getByText(String(WATERMARK))).toBeDefined();
  });

  it("keeps the recommendation and the preparation evidence in separate regions", async () => {
    // Arrange
    renderPage();

    // Act
    const panel = await recommendation();
    const evidence = await preparation();

    // Assert neither region contains the other, and neither restates the other's facts.
    expect(panel.contains(evidence)).toBe(false);
    expect(evidence.contains(panel)).toBe(false);
    expect(within(panel).queryByText(/requirements/)).toBeNull();
    expect(within(evidence).queryByRole("heading", { level: 3, name: ACTIVITY_TITLE })).toBeNull();
    expect(within(evidence).queryByText(ACTIVITY_ID)).toBeNull();
  });

  it("labels coverage as preparation evidence for requirements and counts the read's own rows", async () => {
    // Arrange
    renderPage();

    // Act
    const evidence = await preparation();
    const groups = await coverageGroups();

    // Assert one count per group, taken from the rows the readiness read assigned.
    expect(within(groups.adequate).getByText("2 requirements")).toBeDefined();
    expect(within(groups.partial).getByText("1 requirement")).toBeDefined();
    expect(within(groups.missing).getByText("1 requirement")).toBeDefined();
    expect(evidence.textContent).toContain("Requirement coverage counts");
    expect(evidence.textContent).toContain("not a progress figure");
  });

  it("flags a requirement that needs review inside its own coverage group", async () => {
    // Arrange
    renderPage();

    // Act
    const groups = await coverageGroups();
    const flagged = rowOf(groups.adequate, REQUIREMENT_DEMONSTRATED);
    const unflagged = rowOf(groups.adequate, REQUIREMENT_SECOND);

    // Assert the flag adds a sentence and never moves or merges the row.
    expect(within(flagged).getByText(/Needs review/)).toBeDefined();
    expect(within(flagged).getByText("Adequate coverage")).toBeDefined();
    expect(within(unflagged).queryByText(/Needs review/)).toBeNull();
    expect(within(groups.partial).queryByText(/Needs review/)).toBeNull();
    expect(within(groups.adequate).getByText("2 requirements")).toBeDefined();
    expect(within(groups.partial).queryByRole("heading", { level: 4, name: REQUIREMENT_DEMONSTRATED })).toBeNull();
  });

  it("links a demonstrated requirement's evidence to the same-page register", async () => {
    // Arrange
    renderPage();

    // Act
    const panel = await recommendation();
    const groups = await coverageGroups();
    const row = rowOf(groups.adequate, REQUIREMENT_DEMONSTRATED);
    const link = within(row).getByRole("link", { name: EVIDENCE_SHARED });
    const register = await screen.findByRole("region", {
      name: "Evidence identifiers cited on this page",
    });

    // Assert the link stays on the page and lands on an entry naming its citers.
    const entry = inPageTarget(link);
    expect(entry.textContent).toContain(EVIDENCE_SHARED);
    expect(within(entry).getByText(REQUIREMENT_DEMONSTRATED)).toBeDefined();
    expect(within(entry).getByText(REQUIREMENT_PARTIAL)).toBeDefined();
    expect(within(entry).getByText("The next action")).toBeDefined();
    expect(within(register).getByText(EVIDENCE_DEMONSTRATED)).toBeDefined();
    // Every evidence link stays inside this page; the one owning-view link opens the path instead.
    for (const anchor of [
      ...within(panel).getAllByRole("link"),
      ...within(groups.adequate).getAllByRole("link"),
      ...within(groups.partial).getAllByRole("link"),
    ]) {
      expect(anchor.getAttribute("href") ?? "").toMatch(/^#/);
      expect(anchor.getAttribute("href") ?? "").not.toMatch(/rubric/i);
    }
    expect(
      within(await screen.findByRole("region", { name: "What your evidence supports" }))
        .getByRole("link", { name: "Open the path" })
        .getAttribute("href"),
    ).toBe("/app/journey/path");
    expect(
      within(groups.adequate).getByText("No evidence identifier is recorded for this requirement."),
    ).toBeDefined();
  });

  it("says that these reads publish no rubric identifier", async () => {
    // Arrange
    renderPage();

    // Act
    const evidence = await preparation();
    const register = await screen.findByRole("region", {
      name: "Evidence identifiers cited on this page",
    });

    // Assert the absence is stated in copy instead of filled with an invented link.
    expect(evidence.textContent).toContain("publishes no rubric identifier");
    expect(register.textContent).toContain("no rubric identifier");
    expect(screen.queryByText(/rubric:/i)).toBeNull();
  });

  it("renders no percentage, score or readiness figure", async () => {
    // Arrange
    renderPage();

    // Act
    const panel = await recommendation();
    const evidence = await preparation();
    const did = await recordedWork();
    const page = screen.getByRole("region", { name: "Progress" });

    // Assert the recorded counts come from the path report as separate facts, and no region turns
    // a read into a percentage, a score or a readiness figure.
    expect(factValue(did, "Activities completed")).toBe("3");
    expect(factValue(did, "Activities planned")).toBe("8");
    expect(factValue(did, "Attempts recorded")).toBe("2");
    for (const region of [panel, evidence, did]) {
      expect(region.textContent ?? "").not.toMatch(/\d+%/u);
      expect(region.textContent ?? "").not.toMatch(/\bscore\b/iu);
      expect(region.textContent ?? "").not.toMatch(/\d+\s+of\s+\d+/u);
    }
    expect(page.querySelector("progress")).toBeNull();
    expect(screen.queryByRole("progressbar")).toBeNull();
  });

  it("announces the pending read instead of a blank page", () => {
    // Arrange
    renderPage({
      progressStubs: [
        {
          path: PROGRESS_PATH,
          respond: () => new Promise<Response>(() => {
            // A response that never settles keeps the page in its pending state for this assertion.
          }),
        },
      ],
    });

    // Act
    const status = screen.getByRole("status");

    // Assert the page keeps its heading and says what it is waiting for.
    expect(status.textContent).toContain("Reading your next activity");
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    expect(screen.getByRole("heading", { level: 1, name: "Progress" })).toBeDefined();
    expect(screen.getByRole("region", { name: "Progress" })).toBeDefined();
  });

  it("states that there is no approved plan, reads again on request, and skips the coverage read", async () => {
    // Arrange
    let progressCalls = 0;
    let coverageCalls = 0;
    renderPage({
      progressStubs: [
        {
          path: PROGRESS_PATH,
          respond: () => {
            progressCalls += 1;
            return progressCalls === 1
              ? jsonResponse(
                  404,
                  failureBody("NOT_FOUND", "The requested record is not available."),
                )
              : jsonResponse(200, successBody(READY_REPORT));
          },
        },
      ],
      coverageStubs: [
        {
          path: READINESS_PATH,
          respond: () => {
            coverageCalls += 1;
            return jsonResponse(200, successBody(COVERAGE_REPORT));
          },
        },
      ],
    });

    // Act
    await screen.findByRole("heading", {
      level: 2,
      name: "No approved plan to read progress from",
    });

    // Assert the absent-plan state is explained and no coverage request was spent on it.
    expect(screen.getByRole("status").textContent).toContain(
      "no approved plan version this session can read",
    );
    expect(screen.getByText(/An absent plan is not a statement about your preparation/)).toBeDefined();
    expect(screen.queryByRole("region", { name: "Preparation evidence for requirements" })).toBeNull();
    expect(coverageCalls).toBe(0);
    fireEvent.click(screen.getByRole("button", { name: "Read progress again" }));
    expect(await recommendation()).toBeDefined();
    // The coverage read is a separate query started by the recovered state, so it can settle one
    // microtask after the recommendation renders. Waiting for the count rather than reading it
    // synchronously is what keeps this assertion from racing the query; the expected value is the
    // same one, asserted deterministically.
    await waitFor(() => {
      expect(coverageCalls).toBe(1);
    });
    expect(progressCalls).toBe(2);
  });

  it("announces a refused session without offering a retry that cannot succeed", async () => {
    // Arrange
    renderPage({
      progressStubs: [
        {
          path: PROGRESS_PATH,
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

    // Assert the refusal is its own state, named and without a retry control.
    expect(
      within(alert).getByRole("heading", { level: 2, name: "Your session was refused" }),
    ).toBeDefined();
    expect(within(alert).queryByRole("button")).toBeNull();
    await waitFor(() => {
      expect(document.activeElement).toBe(alert);
    });
  });

  it("announces an unreadable progress response instead of rendering its contents", async () => {
    // Arrange
    renderPage({
      progressStubs: [
        {
          path: PROGRESS_PATH,
          respond: () => jsonResponse(200, successBody({ plan_id: PLAN_ID })),
        },
      ],
    });

    // Act
    const alert = await screen.findByRole("alert");

    // Assert the document is refused rather than rendered as a partial report.
    expect(
      within(alert).getByRole("heading", { level: 2, name: "Your progress could not be read" }),
    ).toBeDefined();
    expect(within(alert).getByText("INTERNAL")).toBeDefined();
    await waitFor(() => {
      expect(document.activeElement).toBe(alert);
    });
  });

  it("offers one read after a retryable failure and replaces it when the read succeeds", async () => {
    // Arrange
    let calls = 0;
    renderPage({
      progressStubs: [
        {
          path: PROGRESS_PATH,
          respond: () => {
            calls += 1;
            return calls === 1
              ? jsonResponse(
                  503,
                  failureBody("INTERNAL", "The projection could not be read.", {
                    retryable: true,
                  }),
                )
              : jsonResponse(200, successBody(READY_REPORT));
          },
        },
      ],
    });

    // Act
    const alert = await screen.findByRole("alert");
    const retry = within(alert).getByRole("button", { name: "Read your progress again" });
    fireEvent.click(retry);

    // Assert the failing state offered the read and the recommendation replaced it.
    expect(await recommendation()).toBeDefined();
    expect(calls).toBe(2);
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("announces a non-JSON failure without echoing a foreign body", async () => {
    // Arrange
    renderPage({
      progressStubs: [
        {
          path: PROGRESS_PATH,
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

    // Assert no foreign text is rendered and the closed code is stated instead.
    expect(screen.queryByText(/Bad gateway/i)).toBeNull();
    expect(within(alert).getByText("INTERNAL")).toBeDefined();
  });

  it("announces the coverage read's refusal while the recommendation stays readable", async () => {
    // Arrange: the refusal answers a moment after the recommendation, which is the order the page
    // produces because the coverage read waits for the plan-pinned progress report. The delay keeps
    // the wait below honest on a fast machine, where an immediate answer would race the assertion.
    renderPage({
      coverageStubs: [
        {
          path: READINESS_PATH,
          respond: () =>
            new Promise<Response>((resolve) => {
              setTimeout(() => {
                resolve(
                  jsonResponse(
                    401,
                    failureBody("UNAUTHENTICATED", "Sign in again.", { retryable: false }),
                  ),
                );
              }, 25);
            }),
        },
      ],
    });

    // Act
    const panel = await recommendation();
    const evidence = await preparation();

    // Assert the coverage region owns the announcement and the recommendation is untouched. The
    // heading is awaited, because the refusal settles after the region that will announce it.
    expect(within(panel).getByRole("heading", { level: 3, name: ACTIVITY_TITLE })).toBeDefined();
    expect(
      await within(evidence).findByRole("heading", {
        level: 3,
        name: "The preparation evidence was refused",
      }),
    ).toBeDefined();
    expect(screen.getAllByRole("alert")).toHaveLength(1);
    expect(within(evidence).queryByRole("button")).toBeNull();
  });

  it("states that no coverage is reportable, and reads it again on request", async () => {
    // Arrange
    let calls = 0;
    renderPage({
      coverageStubs: [
        {
          path: READINESS_PATH,
          respond: () => {
            calls += 1;
            return calls === 1
              ? jsonResponse(404, failureBody("NOT_FOUND", "The requested record is not available."))
              : jsonResponse(200, successBody(COVERAGE_REPORT));
          },
        },
      ],
    });

    // Act
    const evidence = await preparation();

    // Assert the absence is stated as an absent report, not as a coverage state.
    expect(
      await within(evidence).findByText(/no approved plan version or no requirement row/),
    ).toBeDefined();
    expect(within(evidence).getByRole("status").textContent).toContain(
      "no approved plan version or no requirement row",
    );
    expect(screen.queryByRole("region", { name: "Adequate coverage" })).toBeNull();
    fireEvent.click(
      within(evidence).getByRole("button", { name: "Read the preparation evidence again" }),
    );
    expect(await screen.findByRole("region", { name: "Adequate coverage" })).toBeDefined();
    expect(calls).toBe(2);
  });

  it("treats a coverage report with no requirement row as the same honest state", async () => {
    // Arrange
    renderPage({ coverage: coverageWith({ items: [] }) });

    // Act
    const evidence = await preparation();

    // Assert no group is invented for an empty report.
    expect(
      await within(evidence).findByText(/no approved plan version or no requirement row/),
    ).toBeDefined();
    expect(screen.queryByRole("region", { name: "Missing coverage" })).toBeNull();
  });

  it("announces an unreadable coverage response", async () => {
    // Arrange
    renderPage({
      coverageStubs: [
        {
          path: READINESS_PATH,
          respond: () => jsonResponse(200, successBody({ plan_id: PLAN_ID })),
        },
      ],
    });

    // Act
    const evidence = await preparation();

    // Assert the region states the failure instead of rendering three empty groups.
    expect(
      await within(evidence).findByRole("heading", {
        level: 3,
        name: "The preparation evidence could not be read",
      }),
    ).toBeDefined();
    expect(within(evidence).getByText("INTERNAL")).toBeDefined();
    expect(within(evidence).queryByRole("button")).toBeNull();
  });

  it("announces the pending coverage read beside the recommendation", async () => {
    // Arrange
    renderPage({
      coverageStubs: [
        {
          path: READINESS_PATH,
          respond: () => new Promise<Response>(() => {
            // A pending coverage read must not delay or blank the recommendation.
          }),
        },
      ],
    });

    // Act
    const panel = await recommendation();
    const evidence = await preparation();

    // Assert the recommendation is complete while the coverage region announces its wait.
    expect(within(panel).getByRole("heading", { level: 3, name: ACTIVITY_TITLE })).toBeDefined();
    expect(within(evidence).getByRole("status").textContent).toContain(
      "Reading the preparation evidence",
    );
    expect(within(evidence).queryByRole("region", { name: "Adequate coverage" })).toBeNull();
  });

  it("names the dashboard expectations the contract does not publish", async () => {
    // Arrange
    renderPage();

    // Act
    const limits = await screen.findByRole("region", {
      name: "What this dashboard cannot show",
    });
    const text = limits.textContent ?? "";

    // Assert the remaining absences are named and no read is denied the facts it publishes.
    for (const label of ["Rubric identifier.", "Hiring probability.", "Readiness score.", "Mastery claim."]) {
      expect(within(limits).getByText(label)).toBeDefined();
    }
    expect(text).toContain("path-progress read publishes");
    expect(text).not.toMatch(/completed-activity count|no attempt count|no study-time total|no skill level/u);
    expect(text).toContain("preparation evidence derived from stored records");
    expect(text).toContain("not a hiring prediction");
    expect(text).toContain("not a claim that you have mastered anything");
  });

  it("states its limits in an ordinary region rather than an alarm", async () => {
    // Arrange
    renderPage();

    // Act
    const limits = await screen.findByRole("region", {
      name: "What this dashboard cannot show",
    });

    // Assert the panel is not an alert and offers no control, so it reads as a note.
    expect(within(limits).queryByRole("alert")).toBeNull();
    expect(limits.closest("[role='alert']")).toBeNull();
    expect(within(limits).queryByRole("button")).toBeNull();
  });

  it("shows the explicit absence when nothing cites an evidence identifier", async () => {
    // Arrange
    const emptyRows: ReadinessItem[] = [
      item({ requirement_id: REQUIREMENT_DEMONSTRATED }),
      item({ requirement_id: REQUIREMENT_PARTIAL, coverage: "partial", priority: "desirable" }),
    ];
    renderPage({
      report: reportWith({ next_action: actionWith({ evidence_ids: [] }) }),
      coverage: coverageWith({ items: emptyRows }),
    });

    // Act
    const evidence = await preparation();
    const register = await screen.findByRole("region", {
      name: "Evidence identifiers cited on this page",
    });
    const groups = await coverageGroups();

    // Assert both absences are sentences rather than empty lists.
    expect(within(register).getByText("No evidence identifier is cited on this page.")).toBeDefined();
    expect(
      within(rowOf(groups.adequate, REQUIREMENT_DEMONSTRATED)).getByText(
        "No evidence identifier is recorded for this requirement.",
      ),
    ).toBeDefined();
    expect(
      within(await recommendation()).getByText(
        "No evidence identifier is recorded for this recommendation.",
      ),
    ).toBeDefined();
    expect(evidence.textContent).toContain("Requirement coverage counts");
  });

  it("pins the plan version it is given in both requests and the rendered facts", async () => {
    // Arrange
    const paths = pathsFor(PLAN_VERSION);
    const requested: string[] = [];
    renderPage({
      planVersion: PLAN_VERSION,
      progressStubs: [
        {
          path: paths.progress,
          respond: (request) => {
            requested.push(request.url);
            return jsonResponse(200, successBody(READY_REPORT));
          },
        },
      ],
      coverageStubs: [
        {
          path: paths.readiness,
          respond: (request) => {
            requested.push(request.url);
            return jsonResponse(200, successBody(COVERAGE_REPORT));
          },
        },
      ],
    });

    // Act
    const pinned = await screen.findByRole("region", {
      name: "What this recommendation is pinned to",
    });
    await coverageGroups();

    // Assert the pin reached both routes and the page states it in the pinned facts.
    expect(requested).toEqual([paths.progress, paths.readiness]);
    expect(paths.progress).toBe(`${PROGRESS_PATH}?plan_version=${String(PLAN_VERSION)}`);
    expect(paths.readiness).toBe(`${READINESS_PATH}?plan_version=${String(PLAN_VERSION)}`);
    expect(within(pinned).getByText(String(PLAN_VERSION))).toBeDefined();
  });

  it("gives the page one top-level heading and a labelled landmark for every region", async () => {
    // Arrange
    renderPage();

    // Act
    await recordedWork();
    await coverageGroups();

    // Assert the page's structure is one heading over named regions, at numbered levels.
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    for (const name of [
      "Progress",
      "Next action",
      "Recorded progress and evidence",
      "What you did",
      "What your evidence supports",
      "Preparation evidence for requirements",
      "What this recommendation is pinned to",
      "Evidence identifiers cited on this page",
      "What this dashboard cannot show",
    ]) {
      expect(screen.getByRole("region", { name })).toBeDefined();
    }
  });

  it("keeps every control a named, keyboard-reachable native element", async () => {
    // Arrange
    renderPage();

    // Act
    await recordedWork();
    await coverageGroups();

    // Assert links and buttons are the only controls, each named and without a positive tab index.
    for (const control of [
      ...screen.getAllByRole("link"),
      ...screen.queryAllByRole("button"),
    ]) {
      expect((control.textContent ?? "").trim().length).toBeGreaterThan(0);
      const tabIndex = Number(control.getAttribute("tabindex") ?? "0");
      expect(tabIndex).toBeLessThan(1);
    }
    expect(screen.getAllByRole("link").length).toBeGreaterThan(0);
  });

  it("puts the recommendation and recorded progress above the pinned provenance", async () => {
    // Arrange
    renderPage();

    // Act
    const panel = await recommendation();
    const recorded = await screen.findByRole("region", { name: "Recorded progress and evidence" });
    const evidence = await preparation();
    const pinned = await screen.findByRole("region", {
      name: "What this recommendation is pinned to",
    });

    // Assert the learner meets the facts about their work before the recommendation's provenance.
    const follows = (first: HTMLElement, second: HTMLElement): boolean =>
      (first.compareDocumentPosition(second) & Node.DOCUMENT_POSITION_FOLLOWING) !== 0;
    expect(follows(panel, recorded)).toBe(true);
    expect(follows(recorded, evidence)).toBe(true);
    expect(follows(evidence, pinned)).toBe(true);
  });

  it("announces a failed path-progress read beside the recommendation without hiding it and retries", async () => {
    // Arrange
    let pathCalls = 0;
    renderPage({
      pathStubs: [
        {
          path: PATH_PROGRESS_PATH,
          respond: () => {
            pathCalls += 1;
            return pathCalls === 1
              ? jsonResponse(
                  503,
                  failureBody("INTERNAL", "The path progress could not be read.", {
                    retryable: true,
                  }),
                )
              : jsonResponse(200, successBody(PATH_PROGRESS));
          },
        },
      ],
    });

    // Act
    const panel = await recommendation();
    const alert = await screen.findByRole("alert");

    // Assert the recommendation stays readable while the whole region states the failure.
    expect(within(panel).getByRole("heading", { level: 3, name: ACTIVITY_TITLE })).toBeDefined();
    expect(
      within(alert).getByRole("heading", {
        level: 3,
        name: "Your recorded progress could not be read",
      }),
    ).toBeDefined();
    expect(within(alert).getByText("INTERNAL")).toBeDefined();
    expect(screen.queryByRole("region", { name: "What you did" })).toBeNull();

    fireEvent.click(
      within(alert).getByRole("button", { name: "Read your recorded progress again" }),
    );

    // Assert the retried read replaces the failure with the recorded facts.
    expect(within(await recordedWork()).getByText("Activities completed")).toBeDefined();
    expect(pathCalls).toBe(2);
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("reads no path progress for a journey without an approved plan", async () => {
    // Arrange
    let pathCalls = 0;
    renderPage({
      progressStubs: [
        {
          path: PROGRESS_PATH,
          respond: () =>
            jsonResponse(
              404,
              failureBody("NOT_FOUND", "The requested record is not available."),
            ),
        },
      ],
      pathStubs: [
        {
          path: PATH_PROGRESS_PATH,
          respond: () => {
            pathCalls += 1;
            return jsonResponse(200, successBody(PATH_PROGRESS));
          },
        },
      ],
    });

    // Act
    await screen.findByRole("heading", {
      level: 2,
      name: "No approved plan to read progress from",
    });

    // Assert a planless journey never spends a request on the same absent path progress.
    expect(pathCalls).toBe(0);
    expect(screen.queryByRole("region", { name: "Recorded progress and evidence" })).toBeNull();
  });

  it("renders the path read's documented absence as an absence, not a failure", async () => {
    // Arrange
    renderPage({
      pathStubs: [
        {
          path: PATH_PROGRESS_PATH,
          respond: () =>
            jsonResponse(
              404,
              failureBody("NOT_FOUND", "The requested record is not available."),
            ),
        },
      ],
    });

    // Act
    const recorded = await screen.findByRole("region", {
      name: "Recorded progress and evidence",
    });

    // Assert the documented absence is a stated sentence with a read offered, never a zero.
    expect(
      await within(recorded).findByText(/no stored path progress this session can read/u),
    ).toBeDefined();
    expect(within(recorded).getByRole("status").textContent).toContain(
      "An absent read is not a recorded zero",
    );
    expect(within(recorded).queryByRole("alert")).toBeNull();
    expect(within(recorded).queryByRole("region", { name: "What you did" })).toBeNull();
    expect(
      within(recorded).getByRole("button", { name: "Read your recorded progress again" }),
    ).toBeDefined();
    expect(screen.queryByText("0 minutes")).toBeNull();
  });

  it("keeps one top-level heading and a labelled landmark for every region after the reorder", async () => {
    // Arrange
    renderPage();

    // Act
    await recordedWork();
    await coverageGroups();

    // Assert one page heading and every region named, in the order the page settles them.
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    const orderedNames = screen
      .getAllByRole("heading", { level: 2 })
      .map((heading) => (heading.textContent ?? "").trim());
    expect(orderedNames).toEqual([
      "Next action",
      "Recorded progress and evidence",
      "Preparation evidence for requirements",
      "What this recommendation is pinned to",
      "Evidence identifiers cited on this page",
      "What this dashboard cannot show",
    ]);
    for (const name of [...orderedNames, "What you did", "What your evidence supports"]) {
      expect(screen.getByRole("region", { name })).toBeDefined();
    }
  });
});
