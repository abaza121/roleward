import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AppProviders } from "../../app/providers";
import type { PlanDocument, PlanVersionSummary } from "../../api/plans";
import type { components } from "../../api/generated";
import {
  failureBody,
  jsonResponse,
  JOURNEY_ID,
  journeySummary,
  SESSION_VIEW,
  sessionResponse,
  stubFetch,
  successBody,
} from "../../test/apiStubs";
import type { ApiStub, StubbedRequest } from "../../test/apiStubs";
import { SessionProvider } from "../auth/SessionProvider";
import { PlanPage } from "./PlanPage";

/**
 * Page tests for the plan page, rendered on its own with the shell's providers.
 *
 * The navigation card (W.09) owns the route, so this file mounts `PlanPage` directly and proves the
 * page's own claims: the draft and its committed weekly table, the published minutes beside it, the
 * uncovered objectives with the reasons the plan recorded, the prerequisite order the document
 * committed, the approval carrying the expected version and one replay key, a `STALE_VERSION` answer
 * that keeps the acknowledgement and offers an explicit reload, the distinct loading, failed and
 * empty states, and a rendered page that makes no claim the product cannot make.
 *
 * Every value is synthetic: identifiers are invented UUIDs, texts describe one invented practice
 * plan, and every stub answers in the envelope shape the contract publishes. Nothing here touches a
 * network, and the Markdown is the same untrusted text a model would have produced.
 */

/** Path of the synthetic journey the session sees. */
const JOURNEY_PATH = `/api/v1/journeys/${encodeURIComponent(JOURNEY_ID)}`;

/** Path of that journey's plan collection. */
const PLANS_PATH = `${JOURNEY_PATH}/plans`;

/** Lineage identifier every fixture version belongs to. */
const PLAN_ID = "plan:0190f3a0-4000-7000-8000-abcdefabcdef";

/** The draft version the page opens by default. */
const DRAFT_VERSION = 3;

/** The newest version a reload or a commit makes the page display. */
const NEXT_VERSION = 4;

/** Version a generation files when the journey holds no plan version yet. */
const GENERATED_VERSION = 1;

/** UUID shape a replay key must have, as the route documents it. */
const UUID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

/**
 * Words the page must not render.
 *
 * The product cannot judge a person, so no region — including the plan's own committed text —
 * states one of these. Each pattern matches a whole word, because a fragment such as "readi"
 * would also match the ordinary word "reading" in the page's own copy.
 */
const FORBIDDEN_CLAIMS: readonly RegExp[] = [
  /\bmastery\b/iu,
  /\bmaster\b/iu,
  /\breadiness\b/iu,
  /\bscore\b/iu,
  /\bpercent\b/iu,
  /\bpercentage\b/iu,
  /\bhiring\b/iu,
  /\bhire\b/iu,
  /\bprobability\b/iu,
  /\bprobabilities\b/iu,
];

/** One week of the synthetic plan's weekly roadmap. */
type WeekRow = {
  /** One-based week number. */
  readonly week: number;
  /** Minutes the week's capacity holds. */
  readonly capacity: number;
  /** Minutes the week schedules. */
  readonly scheduled: number;
  /** How many activities the week holds. */
  readonly activities: number;
};

/** The weeks of the draft version: three weeks, four activities, 270 scheduled minutes. */
const DRAFT_ROWS: readonly WeekRow[] = [
  { week: 1, capacity: 300, scheduled: 120, activities: 2 },
  { week: 2, capacity: 240, scheduled: 90, activities: 1 },
  { week: 3, capacity: 180, scheduled: 60, activities: 1 },
];

/** The weeks of the second version: two weeks, 240 scheduled minutes. */
const NEXT_ROWS: readonly WeekRow[] = [
  { week: 1, capacity: 240, scheduled: 120, activities: 1 },
  { week: 2, capacity: 240, scheduled: 120, activities: 1 },
];

/** Weeks a scheduler would have refused: one week is over its capacity, so the totals overrun. */
const OVERRUN_ROWS: readonly WeekRow[] = [
  { week: 1, capacity: 300, scheduled: 320, activities: 2 },
  { week: 2, capacity: 240, scheduled: 240, activities: 1 },
];

/** The objectives the draft version records as uncovered, with the reason the plan gave. */
const UNCOVERED: components["schemas"]["UncoveredObjective"][] = [
  {
    objective_id: "objective:deployment-lab",
    reason:
      "The declared weekly capacity cannot hold the two deployment labs this objective needs, so " +
      "the plan defers them to a later revision.",
    schema_version: 1,
  },
  {
    objective_id: "objective:incident-review",
    reason:
      "The reviewed analysis records nothing this objective could be worked on with, so the plan " +
      "scheduled no activity for it.",
    schema_version: 1,
  },
];

/** Frozen inputs both versions record, so the identity region has a real list to render. */
const INPUT_VERSIONS: components["schemas"]["PlanInputVersion"][] = [
  { schema_version: 1, kind: "job", version: 2 },
  { schema_version: 1, kind: "constraints", version: 1 },
];

/** The digest the synthetic documents carry; a repeated digit, not a hash of anything. */
const CONTENT_HASH = "a".repeat(64);

/** Synthetic activity identifiers the prerequisite order names. */
const ACTIVITY_ID = (index: number): string =>
  `activity:0190f3a0-5000-7000-8000-abcdefabc00${String(index)}`;

/** A session read that answers with the shared synthetic view. */
const SESSION_STUB: ApiStub = { path: "/api/v1/auth/session", respond: () => sessionResponse() };

/** A journey list that answers with one synthetic journey. */
const JOURNEYS_STUB: ApiStub = {
  path: "/api/v1/journeys",
  respond: () =>
    jsonResponse(200, successBody({ schema_version: 1, journeys: [journeySummary()] })),
};

/**
 * Sums the minutes one set of weeks schedules.
 * @param rows Weeks of the synthetic plan.
 * @returns The total the summary must publish for those weeks.
 */
function scheduledTotal(rows: readonly WeekRow[]): number {
  return rows.reduce((total, row) => total + row.scheduled, 0);
}

/**
 * Sums the capacity one set of weeks declares.
 * @param rows Weeks of the synthetic plan.
 * @returns The total capacity those weeks hold.
 */
function capacityTotal(rows: readonly WeekRow[]): number {
  return rows.reduce((total, row) => total + row.capacity, 0);
}

/**
 * Builds the weekly-roadmap section of the plan document.
 *
 * It is the shape `plan_projection.py` writes: the capacity table, the totals sentence, the
 * prerequisite order, the work sequence and the time-allocation diagram. The hostile line proves
 * the page renders through the sanitised pipeline; the table's scheduled column sums to the total
 * the summary publishes, which is the one arithmetic the fixture may assert.
 * @param rows Weeks the document renders.
 * @returns The Markdown of section two.
 */
function roadmapMarkdown(rows: readonly WeekRow[]): string {
  return [
    "## 2. Weekly roadmap",
    "",
    "| Week | Capacity (minutes) | Scheduled (minutes) | Activities |",
    "| --- | --- | --- | --- |",
    ...rows.map(
      (row) => `| ${row.week} | ${row.capacity} | ${row.scheduled} | ${row.activities} |`,
    ),
    "",
    `Total scheduled minutes: ${scheduledTotal(rows)}. Declared weekly capacity: ` +
      `${capacityTotal(rows)} minutes.`,
    "",
    "### Prerequisite order",
    "",
    "The scheduler places work in an order its prerequisites allow, so no activity below precedes " +
      "one it waits for:",
    "",
    `1. Week 1 — \`${ACTIVITY_ID(1)}\` **Draft the replay-safe handler**`,
    `2. Week 1 — \`${ACTIVITY_ID(2)}\` **Write the regression test** — after \`${ACTIVITY_ID(1)}\``,
    `3. Week 2 — \`${ACTIVITY_ID(3)}\` **Rehearse the deployment walkthrough**`,
    "",
    "### Work sequence",
    "",
    "#### Week 1",
    "",
    `- \`${ACTIVITY_ID(1)}\` Draft the replay-safe handler: 70 minutes.`,
    `- \`${ACTIVITY_ID(2)}\` Write the regression test: 50 minutes.`,
    "",
    "Raw markup a sanitised renderer must drop:",
    "",
    "<script>window.__planInjected = true;</script>",
    '<iframe src="https://example.test/"></iframe>',
    "",
    "Capacity and scheduled minutes per week:",
    "",
    "```mermaid",
    "graph LR",
    ...rows.map(
      (row) =>
        `  w${row.week}["Week ${row.week}: ${row.scheduled} of ${row.capacity} minutes scheduled"]`,
    ),
    "```",
  ].join("\n");
}

/**
 * Builds one synthetic plan version summary.
 * @param options Version, approval state, weeks and the objectives left uncovered.
 * @returns The summary as the collection route publishes it.
 */
function planSummary(options: {
  readonly version: number;
  readonly approval: PlanVersionSummary["approval_state"];
  readonly rows: readonly WeekRow[];
  readonly uncovered: components["schemas"]["UncoveredObjective"][];
  readonly totalCapMinutes: number | null;
}): PlanVersionSummary {
  return {
    schema_version: 1,
    plan_id: PLAN_ID,
    version: options.version,
    approval_state: options.approval,
    input_versions: INPUT_VERSIONS,
    week_count: options.rows.length,
    activity_count: options.rows.reduce((total, row) => total + row.activities, 0),
    scheduled_minutes: scheduledTotal(options.rows),
    total_cap_minutes: options.totalCapMinutes,
    week_capacity_minutes: options.rows.map((row) => row.capacity),
    uncovered_objectives: options.uncovered,
  };
}

/**
 * Builds the stored document of one synthetic version.
 * @param options Version, the weeks the document renders and the objectives it records.
 * @returns The document as the version read publishes it.
 */
function planDocument(options: {
  readonly version: number;
  readonly rows: readonly WeekRow[];
  readonly uncovered: components["schemas"]["UncoveredObjective"][];
}): PlanDocument {
  const roadmap = roadmapMarkdown(options.rows);
  return {
    schema_version: 1,
    plan_id: PLAN_ID,
    plan_version: options.version,
    markdown: `# Preparation plan\n\n${roadmap}\n`,
    sections: [
      {
        schema_version: 1,
        section: "preparation_strategy",
        markdown: "## 1. Preparation strategy\n\nNot rendered by this page.",
        narrative: null,
      },
      { schema_version: 1, section: "weekly_roadmap", markdown: roadmap, narrative: null },
    ],
    appendices: [],
    content_hash: CONTENT_HASH,
  };
}

/** The default draft: version 3, a proposal with three weeks and two uncovered objectives. */
const DRAFT_SUMMARY = planSummary({
  version: DRAFT_VERSION,
  approval: "proposed",
  rows: DRAFT_ROWS,
  uncovered: UNCOVERED,
  totalCapMinutes: 900,
});

/** The version an approval activates: version 4, approved, with two weeks and nothing uncovered. */
const NEXT_SUMMARY = planSummary({
  version: NEXT_VERSION,
  approval: "approved",
  rows: NEXT_ROWS,
  uncovered: [],
  totalCapMinutes: 900,
});

/** The draft a generation files: version 1, a proposal with three weeks and two uncovered items. */
const GENERATED_SUMMARY = planSummary({
  version: GENERATED_VERSION,
  approval: "proposed",
  rows: DRAFT_ROWS,
  uncovered: UNCOVERED,
  totalCapMinutes: 900,
});

/**
 * Builds a success response carrying the plan collection.
 * @param plans Summaries the collection reports.
 * @returns The enveloped response the client reads.
 */
function collectionResponse(plans: readonly PlanVersionSummary[]): Response {
  return jsonResponse(200, successBody({ schema_version: 1, plans }));
}

/**
 * Builds a success response carrying one version and its document.
 * @param summary The version's summary.
 * @param document The document filed for it, or null when none is filed.
 * @returns The enveloped response the client reads.
 */
function readResponse(summary: PlanVersionSummary, document: PlanDocument | null): Response {
  return jsonResponse(
    200,
    successBody({ schema_version: 1, plan: summary, document }),
  );
}

/**
 * Stubs the three reads a ready plan page makes, for every version the test publishes.
 *
 * The table is built from the summaries themselves, so a test that opens another version cannot
 * forget to describe that version's document read.
 * @param versions Summaries the collection reports.
 * @param documents Documents keyed by version number.
 */
function stubReadyPage(
  versions: readonly PlanVersionSummary[],
  documents: ReadonlyMap<number, PlanDocument>,
): void {
  vi.stubGlobal(
    "fetch",
    stubFetch([
      SESSION_STUB,
      JOURNEYS_STUB,
      { path: PLANS_PATH, respond: () => collectionResponse(versions) },
      ...versions.map((entry) => ({
        path: versionPath(entry.version),
        respond: () => readResponse(entry, documents.get(entry.version) ?? null),
      })),
    ]),
  );
}

/**
 * Builds the success envelope one activation answers with.
 * @param receipt The approved and superseded versions with the recorded acknowledgement.
 * @returns The enveloped response the client reads.
 */
function approvalResponse(receipt: components["schemas"]["PlanApprovalReceipt"]): Response {
  return jsonResponse(200, {
    schema_version: 1,
    status: "complete",
    operation: "approve_plan",
    run_id: receipt.run_id,
    result: receipt,
  });
}

/**
 * Builds one synthetic activation receipt.
 * @param previousVersion The draft version the learner reviewed.
 * @returns The receipt the activation route publishes.
 */
function approvalReceipt(previousVersion: number): components["schemas"]["PlanApprovalReceipt"] {
  return {
    schema_version: 1,
    run_id: "run:0190f3a0-6000-7000-8000-abcdefabcdef",
    plan_id: PLAN_ID,
    plan_version: previousVersion + 1,
    previous_version: previousVersion,
    acknowledge_uncovered: true,
    replayed: false,
  };
}

/**
 * Builds one synthetic generation receipt.
 * @returns The receipt the generate route publishes for the draft it files.
 */
function generationReceipt(): components["schemas"]["PlanGenerationReceipt"] {
  return {
    schema_version: 1,
    run_id: "run:0190f3a0-7000-7000-8000-abcdefabcdef",
    plan_id: PLAN_ID,
    plan_version: GENERATED_VERSION,
    week_count: DRAFT_ROWS.length,
    activity_count: DRAFT_ROWS.reduce((total, row) => total + row.activities, 0),
    scheduled_minutes: scheduledTotal(DRAFT_ROWS),
    replayed: false,
  };
}

/**
 * Builds the success envelope one generation answers with.
 * @param receipt The run, the plan version and the counts the draft schedules.
 * @returns The enveloped response the client reads.
 */
function generationResponse(
  receipt: components["schemas"]["PlanGenerationReceipt"],
): Response {
  return jsonResponse(201, {
    schema_version: 1,
    status: "complete",
    operation: "generate_plan",
    run_id: receipt.run_id,
    result: receipt,
  });
}

/**
 * Mounts the page with the shell's providers, which is the only context it needs.
 * @returns The rendered container, for assertions on elements rather than on roles alone.
 */
function renderPlanPage(): HTMLElement {
  const { container } = render(
    <AppProviders>
      <SessionProvider>
        <PlanPage />
      </SessionProvider>
    </AppProviders>,
  );
  return container;
}

/**
 * Reads the value rendered beside one figure label.
 * @param label Label text the page renders in a `dt`.
 * @returns The text of the value beside it.
 */
function figureValue(label: string): string {
  const term = screen.getByText(label, { selector: "dt" });
  const value = term.nextElementSibling;
  if (value === null) {
    throw new Error(`the figure ${label} rendered no value beside it`);
  }
  return value.textContent ?? "";
}

/**
 * Reads the value beside one figure label inside one region.
 *
 * The page can show the same label twice — a commit receipt and a draft both name a version — so a
 * region-scoped read states which of them it means.
 * @param region Element that holds the label and its value.
 * @param label Label text the region renders in a `dt`.
 * @returns The text of the value beside it.
 */
function regionValue(region: HTMLElement, label: string): string {
  const term = within(region).getByText(label, { selector: "dt" });
  const value = term.nextElementSibling;
  if (value === null) {
    throw new Error(`the figure ${label} rendered no value beside it`);
  }
  return value.textContent ?? "";
}

/**
 * Reads one column of every data row of the rendered weekly table.
 * @param columnIndex Zero-based column to read, in the order the plan document wrote it.
 * @returns The cell text of every data row, in document order.
 */
function tableColumn(columnIndex: number): readonly string[] {
  const table = screen.getByRole("table");
  const rows = within(table).getAllByRole("row").slice(1);
  return rows.map((row) => {
    const cells = within(row).getAllByRole("cell");
    return cells[columnIndex]?.textContent ?? "";
  });
}

/**
 * Reads the accessible names of the page's regions in the order they appear.
 *
 * Every region is a `section` named by its own heading, so this list is the page's reading order
 * stated in one place. Only direct children of the page are read: a rendered Markdown heading inside
 * a region is content, not a region of its own.
 * @returns One region heading text per region, in document order.
 */
function regionHeadings(): readonly string[] {
  const page = screen.getByRole("region", { name: "Plan" });
  return Array.from(page.querySelectorAll(":scope > section[aria-labelledby]")).map((section) => {
    const labelledBy = section.getAttribute("aria-labelledby");
    return labelledBy === null ? "" : (document.getElementById(labelledBy)?.textContent ?? "");
  });
}

/** Path of one synthetic plan version. */
function versionPath(version: number): string {
  return `${PLANS_PATH}/${String(version)}`;
}

/** Path of the default draft's activation route. */
const APPROVE_PATH = `${versionPath(DRAFT_VERSION)}/approve`;

describe("PlanPage", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("renders the draft, the published figures and the plan's own weekly table", async () => {
    vi.stubGlobal(
      "fetch",
      stubFetch([
        SESSION_STUB,
        JOURNEYS_STUB,
        { path: PLANS_PATH, respond: () => collectionResponse([DRAFT_SUMMARY]) },
        {
          path: versionPath(DRAFT_VERSION),
          respond: () =>
            readResponse(
              DRAFT_SUMMARY,
              planDocument({ version: DRAFT_VERSION, rows: DRAFT_ROWS, uncovered: UNCOVERED }),
            ),
        },
      ]),
    );

    renderPlanPage();

    const heading = await screen.findByRole("heading", { level: 2, name: "Weekly budget" });
    expect(heading).toBeTruthy();

    // The version the page displays is stated, with its lineage and its approval state.
    expect(figureValue("Version")).toBe(String(DRAFT_VERSION));
    expect(figureValue("Approval state")).toBe("draft awaiting your decision");

    // The summary's own figures sit beside the table, which is the document's committed rendering.
    expect(figureValue("Weeks")).toBe("3");
    expect(figureValue("Scheduled minutes")).toBe("270");
    expect(figureValue("Week 1 capacity")).toBe("300 minutes");
    expect(figureValue("Week 2 capacity")).toBe("240 minutes");
    expect(figureValue("Week 3 capacity")).toBe("180 minutes");
    expect(figureValue("Hard total cap")).toBe("900 minutes");

    const table = screen.getByRole("table");
    expect(
      within(table)
        .getAllByRole("columnheader")
        .map((cell) => cell.textContent),
    ).toEqual([
      "Week",
      "Capacity (minutes)",
      "Scheduled (minutes)",
      "Activities",
    ]);
    expect(tableColumn(0)).toEqual(["1", "2", "3"]);
    expect(tableColumn(1)).toEqual(["300", "240", "180"]);
    expect(tableColumn(3)).toEqual(["2", "1", "1"]);
  });

  it("renders the weekly table through the sanitised Markdown pipeline and drops raw markup", async () => {
    vi.stubGlobal(
      "fetch",
      stubFetch([
        SESSION_STUB,
        JOURNEYS_STUB,
        { path: PLANS_PATH, respond: () => collectionResponse([DRAFT_SUMMARY]) },
        {
          path: versionPath(DRAFT_VERSION),
          respond: () =>
            readResponse(
              DRAFT_SUMMARY,
              planDocument({ version: DRAFT_VERSION, rows: DRAFT_ROWS, uncovered: UNCOVERED }),
            ),
        },
      ]),
    );

    const container = renderPlanPage();
    await screen.findByRole("heading", { level: 2, name: "Weekly budget" });
    const budget = screen.getByRole("region", { name: "Weekly budget" });

    // The hostile line in the fixture asked for raw markup; the one pipeline dropped all of it, so
    // the sanitised region renders neither the element nor its text.
    expect(container.querySelector("script")).toBeNull();
    expect(container.querySelector("iframe")).toBeNull();
    expect("__planInjected" in window).toBe(false);
    expect(budget.textContent).not.toContain("window.__planInjected");
    expect(container.querySelector("img, object, embed, form")).toBeNull();

    // The curriculum view renders each section's committed bytes as text, so the same string is
    // reachable there inside a `pre` and nowhere as an element.
    const curriculum = screen.getByRole("region", { name: "The eight sections of this plan" });
    const curriculumText = Array.from(curriculum.querySelectorAll("pre")).map(
      (block) => block.textContent ?? "",
    );
    expect(curriculumText.some((text) => text.includes("<script>window.__planInjected"))).toBe(
      true,
    );
  });

  it("itemises every uncovered objective with the reason the plan recorded", async () => {
    vi.stubGlobal(
      "fetch",
      stubFetch([
        SESSION_STUB,
        JOURNEYS_STUB,
        { path: PLANS_PATH, respond: () => collectionResponse([DRAFT_SUMMARY]) },
        {
          path: versionPath(DRAFT_VERSION),
          respond: () =>
            readResponse(
              DRAFT_SUMMARY,
              planDocument({ version: DRAFT_VERSION, rows: DRAFT_ROWS, uncovered: UNCOVERED }),
            ),
        },
      ]),
    );

    renderPlanPage();
    await screen.findByRole("heading", { level: 2, name: "Objectives this plan does not cover" });

    for (const entry of UNCOVERED) {
      expect(screen.getByText(entry.objective_id)).toBeTruthy();
      expect(screen.getByText(entry.reason)).toBeTruthy();
    }
  });

  it("shows the prerequisite order the plan document committed", async () => {
    vi.stubGlobal(
      "fetch",
      stubFetch([
        SESSION_STUB,
        JOURNEYS_STUB,
        { path: PLANS_PATH, respond: () => collectionResponse([DRAFT_SUMMARY]) },
        {
          path: versionPath(DRAFT_VERSION),
          respond: () =>
            readResponse(
              DRAFT_SUMMARY,
              planDocument({ version: DRAFT_VERSION, rows: DRAFT_ROWS, uncovered: UNCOVERED }),
            ),
        },
      ]),
    );

    const container = renderPlanPage();
    await screen.findByRole("heading", { level: 3, name: "Prerequisite order" });

    // The order is the plan document's own ordered list, so it is read as that list rather than
    // reconstructed from the activity identifiers the page also renders elsewhere.
    const order = container.querySelector("ol");
    expect(order).not.toBeNull();
    const steps = Array.from(order?.querySelectorAll("li") ?? []);
    expect(steps).toHaveLength(3);
    expect(steps[0]?.textContent).toContain(ACTIVITY_ID(1));
    expect(steps[0]?.textContent).toContain("Draft the replay-safe handler");
    expect(steps[1]?.textContent).toContain("after");
    expect(steps[2]?.textContent).toContain("Rehearse the deployment walkthrough");
  });

  it("adds the table's scheduled column up to the minutes the summary published", async () => {
    vi.stubGlobal(
      "fetch",
      stubFetch([
        SESSION_STUB,
        JOURNEYS_STUB,
        { path: PLANS_PATH, respond: () => collectionResponse([DRAFT_SUMMARY]) },
        {
          path: versionPath(DRAFT_VERSION),
          respond: () =>
            readResponse(
              DRAFT_SUMMARY,
              planDocument({ version: DRAFT_VERSION, rows: DRAFT_ROWS, uncovered: UNCOVERED }),
            ),
        },
      ]),
    );

    renderPlanPage();
    await screen.findByRole("heading", { level: 2, name: "Weekly budget" });

    const scheduledCells = tableColumn(2);
    const sum = scheduledCells.reduce((total, cell) => total + Number(cell), 0);
    expect(sum).toBe(Number(figureValue("Scheduled minutes")));
    expect(scheduledCells).toEqual(["120", "90", "60"]);
  });

  it("states that no week can be filed over its capacity", async () => {
    vi.stubGlobal(
      "fetch",
      stubFetch([
        SESSION_STUB,
        JOURNEYS_STUB,
        { path: PLANS_PATH, respond: () => collectionResponse([DRAFT_SUMMARY]) },
        {
          path: versionPath(DRAFT_VERSION),
          respond: () =>
            readResponse(
              DRAFT_SUMMARY,
              planDocument({ version: DRAFT_VERSION, rows: DRAFT_ROWS, uncovered: UNCOVERED }),
            ),
        },
      ]),
    );

    renderPlanPage();
    await screen.findByRole("heading", { level: 2, name: "Weekly budget" });

    expect(
      screen.getByText(/so no week in the table below can be over its capacity/iu),
    ).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("says so when the published figures contradict the budget the scheduler enforces", async () => {
    const overrun = planSummary({
      version: DRAFT_VERSION,
      approval: "proposed",
      rows: OVERRUN_ROWS,
      uncovered: [],
      totalCapMinutes: null,
    });

    vi.stubGlobal(
      "fetch",
      stubFetch([
        SESSION_STUB,
        JOURNEYS_STUB,
        { path: PLANS_PATH, respond: () => collectionResponse([overrun]) },
        {
          path: versionPath(DRAFT_VERSION),
          respond: () =>
            readResponse(
              overrun,
              planDocument({ version: DRAFT_VERSION, rows: OVERRUN_ROWS, uncovered: [] }),
            ),
        },
      ]),
    );

    renderPlanPage();
    const alert = await screen.findByRole("alert");
    expect(within(alert).getByRole("heading", { name: "This read contradicts the plan's budget" })).toBeTruthy();
    expect(alert.textContent).toContain("560 minutes");
    expect(alert.textContent).toContain("540 minutes");
    // The figures and the table stay rendered exactly as the server published them.
    expect(figureValue("Scheduled minutes")).toBe("560");
  });

  it("announces the plan read while it is still pending", async () => {
    let release: (() => void) | null = null;
    const pending = new Promise<Response>((resolve) => {
      release = () => {
        resolve(collectionResponse([DRAFT_SUMMARY]));
      };
    });

    vi.stubGlobal(
      "fetch",
      stubFetch([
        SESSION_STUB,
        JOURNEYS_STUB,
        { path: PLANS_PATH, respond: () => pending },
      ]),
    );

    renderPlanPage();

    const loading = await screen.findByText("Loading the plan versions");
    expect(loading.getAttribute("role")).toBe("status");
    expect(release).not.toBeNull();
    // The loading sentence is the page's own, so an empty region can never be mistaken for it.
    expect(screen.queryByRole("heading", { name: "No plan version is filed yet" })).toBeNull();
  });

  it("shows the refusal of a failed plan read with a retry that reads again", async () => {
    let reads = 0;
    vi.stubGlobal(
      "fetch",
      stubFetch([
        SESSION_STUB,
        JOURNEYS_STUB,
        {
          path: PLANS_PATH,
          respond: () => {
            reads += 1;
            return reads === 1
              ? jsonResponse(500, failureBody("INTERNAL", "The plan versions could not be read."))
              : collectionResponse([DRAFT_SUMMARY]);
          },
        },
        {
          path: versionPath(DRAFT_VERSION),
          respond: () =>
            readResponse(
              DRAFT_SUMMARY,
              planDocument({ version: DRAFT_VERSION, rows: DRAFT_ROWS, uncovered: UNCOVERED }),
            ),
        },
      ]),
    );

    renderPlanPage();

    const alert = await screen.findByRole("alert");
    expect(
      within(alert).getByRole("heading", { name: "The plan versions could not be read" }),
    ).toBeTruthy();
    expect(alert.textContent).toContain("Reported error code: INTERNAL");
    await waitFor(() => {
      expect(document.activeElement).toBe(alert);
    });

    fireEvent.click(within(alert).getByRole("button", { name: "Try again" }));

    await screen.findByRole("heading", { level: 2, name: "Weekly budget" });
    expect(reads).toBe(2);
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("states that no plan version is filed when the collection is empty", async () => {
    vi.stubGlobal(
      "fetch",
      stubFetch([
        SESSION_STUB,
        JOURNEYS_STUB,
        { path: PLANS_PATH, respond: () => collectionResponse([]) },
      ]),
    );

    renderPlanPage();

    const empty = await screen.findByRole("heading", { name: "No plan version is filed yet" });
    expect(empty).toBeTruthy();
    expect(screen.getByText("The journey holds no plan version, so there is no draft to review.")).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.queryByRole("table")).toBeNull();
  });

  it("generates from the journey version it read and shows the committed receipt", async () => {
    const requests: StubbedRequest[] = [];
    let generated = false;
    // Replaced synchronously by the promise executor below, before any assertion can call it.
    let releaseAnswer = (): void => {
      throw new Error("the generation response was released before the request was sent");
    };
    const answer = new Promise<Response>((resolve) => {
      releaseAnswer = () => {
        resolve(generationResponse(generationReceipt()));
      };
    });

    vi.stubGlobal(
      "fetch",
      stubFetch([
        SESSION_STUB,
        JOURNEYS_STUB,
        {
          path: PLANS_PATH,
          respond: () => collectionResponse(generated ? [GENERATED_SUMMARY] : []),
        },
        {
          path: versionPath(GENERATED_VERSION),
          respond: () =>
            readResponse(
              GENERATED_SUMMARY,
              planDocument({
                version: GENERATED_VERSION,
                rows: DRAFT_ROWS,
                uncovered: UNCOVERED,
              }),
            ),
        },
        {
          path: PLANS_PATH,
          method: "POST",
          respond: (request) => {
            requests.push(request);
            generated = true;
            return answer;
          },
        },
      ]),
    );

    renderPlanPage();

    // The empty state now offers the action and says what generating does, instead of stating that
    // this page never generates a plan.
    expect(
      await screen.findByRole("heading", { level: 3, name: "Generate the first draft" }),
    ).toBeTruthy();
    expect(screen.queryByText(/never generates a plan itself/iu)).toBeNull();
    const button = screen.getByRole("button", { name: "Generate a draft plan" });
    expect(button.getAttribute("type")).toBe("button");
    // A native button is keyboard-operable and can hold focus, which is what the action is.
    button.focus();
    expect(document.activeElement).toBe(button);

    fireEvent.click(button);

    // While the request is in flight the control is disabled and states what it is doing.
    const pending = await screen.findByText(/Generating a draft plan from journey version 1\./u);
    expect(pending.getAttribute("role")).toBe("status");
    const disabled = screen.getByRole("button", {
      name: "Generating a draft from journey version 1",
    });
    expect((disabled as HTMLButtonElement).disabled).toBe(true);
    expect(requests).toHaveLength(1);

    releaseAnswer();

    // The receipt is shown as a completed state, with the figures the route published.
    const receiptHeading = await screen.findByRole("heading", { name: "Version 1 is generated" });
    const receiptPanel = receiptHeading.closest("div");
    expect(receiptPanel).not.toBeNull();
    if (receiptPanel === null) {
      throw new Error("the committed receipt rendered no panel around its heading");
    }
    expect(regionValue(receiptPanel, "Plan")).toBe(PLAN_ID);
    expect(regionValue(receiptPanel, "Version")).toBe(String(GENERATED_VERSION));
    expect(regionValue(receiptPanel, "Weeks")).toBe(String(DRAFT_ROWS.length));
    expect(regionValue(receiptPanel, "Scheduled minutes")).toBe(
      `${String(scheduledTotal(DRAFT_ROWS))} minutes`,
    );

    // The draft the commit filed is read and rendered without a second mount of the page.
    await screen.findByRole("heading", { level: 2, name: "Weekly budget" });
    expect(screen.getByRole("table")).toBeTruthy();
    expect(
      screen.getByRole("button", { name: `Approve version ${GENERATED_VERSION}` }),
    ).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "No plan version is filed yet" })).toBeNull();
    // A draft is present, so the action is not offered again.
    expect(screen.queryByRole("button", { name: "Generate a draft plan" })).toBeNull();

    // The one request stated the journey's own version, the session token and one replay key.
    const sent = requests[0];
    expect(sent?.url).toBe(PLANS_PATH);
    expect(sent?.method).toBe("POST");
    expect(sent?.body).toEqual({ schema_version: 1, expected_journey_version: 1 });
    expect(sent?.headers.get("X-CSRF-Token")).toBe(SESSION_VIEW.csrf_token);
    expect(sent?.headers.get("Idempotency-Key")).toMatch(UUID_PATTERN);
  });

  it("does not claim nothing is filed while the committed draft is being read", async () => {
    let collectionReads = 0;
    // Replaced synchronously by the promise executor below, before the second read can happen.
    let releaseCollection = (): void => {
      throw new Error("the collection was released before the commit was requested");
    };
    const pendingCollection = new Promise<Response>((resolve) => {
      releaseCollection = () => {
        resolve(collectionResponse([GENERATED_SUMMARY]));
      };
    });

    vi.stubGlobal(
      "fetch",
      stubFetch([
        SESSION_STUB,
        JOURNEYS_STUB,
        {
          path: PLANS_PATH,
          respond: () => {
            collectionReads += 1;
            return collectionReads === 1 ? collectionResponse([]) : pendingCollection;
          },
        },
        {
          path: versionPath(GENERATED_VERSION),
          respond: () =>
            readResponse(
              GENERATED_SUMMARY,
              planDocument({
                version: GENERATED_VERSION,
                rows: DRAFT_ROWS,
                uncovered: UNCOVERED,
              }),
            ),
        },
        {
          path: PLANS_PATH,
          method: "POST",
          respond: () => generationResponse(generationReceipt()),
        },
      ]),
    );

    renderPlanPage();

    fireEvent.click(await screen.findByRole("button", { name: "Generate a draft plan" }));

    await screen.findByRole("heading", { name: "Version 1 is generated" });
    // The receipt is stated, but the collection has not answered again yet, so the page says what it
    // is reading instead of claiming that no plan version is filed.
    expect(screen.getByText("Reading the generated version 1")).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "No plan version is filed yet" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Generate a draft plan" })).toBeNull();

    releaseCollection();
    await screen.findByRole("heading", { level: 2, name: "Weekly budget" });
    expect(screen.queryByText("Reading the generated version 1")).toBeNull();
  });

  it("shows both versions and reads the journey again only when asked", async () => {
    const requests: StubbedRequest[] = [];
    let journeyVersion = 1;
    let journeyReads = 0;
    let collectionReads = 0;
    let generated = false;

    vi.stubGlobal(
      "fetch",
      stubFetch([
        SESSION_STUB,
        {
          path: "/api/v1/journeys",
          respond: () => {
            journeyReads += 1;
            return jsonResponse(
              200,
              successBody({ schema_version: 1, journeys: [journeySummary({ version: journeyVersion })] }),
            );
          },
        },
        {
          path: PLANS_PATH,
          respond: () => {
            collectionReads += 1;
            return collectionResponse(generated ? [GENERATED_SUMMARY] : []);
          },
        },
        {
          path: versionPath(GENERATED_VERSION),
          respond: () =>
            readResponse(
              GENERATED_SUMMARY,
              planDocument({
                version: GENERATED_VERSION,
                rows: DRAFT_ROWS,
                uncovered: UNCOVERED,
              }),
            ),
        },
        {
          path: PLANS_PATH,
          method: "POST",
          respond: (request) => {
            requests.push(request);
            if (journeyVersion === 1) {
              return jsonResponse(
                409,
                failureBody("STALE_VERSION", "The journey moved on from the version you read.", {
                  retryable: true,
                  details: { expected_version: 1, actual_version: 2 },
                }),
              );
            }
            generated = true;
            return generationResponse(generationReceipt());
          },
        },
      ]),
    );

    renderPlanPage();

    fireEvent.click(await screen.findByRole("button", { name: "Generate a draft plan" }));

    const alert = await screen.findByRole("alert");
    expect(
      within(alert).getByRole("heading", { name: "Nothing was generated: the journey moved on" }),
    ).toBeTruthy();
    expect(regionValue(alert, "Version this request asserted")).toBe("1");
    expect(regionValue(alert, "Version the server reported")).toBe("2");
    expect(alert.textContent).toContain("The journey moved on from the version you read.");
    await waitFor(() => {
      expect(document.activeElement).toBe(alert);
    });

    // Nothing was retried or re-read on its own, and the page it was sent from is kept.
    expect(requests).toHaveLength(1);
    expect(journeyReads).toBe(1);
    expect(collectionReads).toBe(1);
    expect(screen.getByRole("heading", { name: "No plan version is filed yet" })).toBeTruthy();

    // Reading the journey again is the learner's own action.
    journeyVersion = 2;
    fireEvent.click(within(alert).getByRole("button", { name: "Reload the journey" }));
    await screen.findByText(/Journey version 2 is now displayed, read from the server\./u);
    expect(journeyReads).toBe(2);
    expect(screen.queryByRole("alert")).toBeNull();

    // The next start states the version the refreshed read reported, under its own replay key.
    fireEvent.click(screen.getByRole("button", { name: "Generate a draft plan" }));
    await screen.findByRole("heading", { name: "Version 1 is generated" });
    expect(requests).toHaveLength(2);
    const second = requests[1];
    expect(second?.body).toEqual({ schema_version: 1, expected_journey_version: 2 });
    expect(second?.headers.get("Idempotency-Key")).toMatch(UUID_PATTERN);
    expect(second?.headers.get("Idempotency-Key")).not.toBe(
      requests[0]?.headers.get("Idempotency-Key"),
    );
    // Only the commit re-read the collection: the journey reload did not, and nothing else did.
    expect(collectionReads).toBe(2);
  });

  it("announces a replay key that answered another request and starts again with a new one", async () => {
    const requests: StubbedRequest[] = [];

    vi.stubGlobal(
      "fetch",
      stubFetch([
        SESSION_STUB,
        JOURNEYS_STUB,
        { path: PLANS_PATH, respond: () => collectionResponse([]) },
        {
          path: PLANS_PATH,
          method: "POST",
          respond: (request) => {
            requests.push(request);
            return jsonResponse(
              409,
              failureBody("IDEMPOTENCY_CONFLICT", "This replay key answered a different request."),
            );
          },
        },
      ]),
    );

    renderPlanPage();

    fireEvent.click(await screen.findByRole("button", { name: "Generate a draft plan" }));

    const alert = await screen.findByRole("alert");
    expect(
      within(alert).getByRole("heading", {
        name: "Nothing was generated: this request was already recorded",
      }),
    ).toBeTruthy();
    expect(alert.textContent).toContain("This replay key answered a different request.");
    expect(alert.textContent).toContain("Reported error code: IDEMPOTENCY_CONFLICT");
    // The page keeps its empty state and the collection was not re-read over the refusal.
    expect(screen.getByRole("heading", { name: "No plan version is filed yet" })).toBeTruthy();
    expect(requests).toHaveLength(1);

    // The spent key is not presented again: a new start mints its own key.
    fireEvent.click(within(alert).getByRole("button", { name: "Start again with a new replay key" }));
    await waitFor(() => {
      expect(requests).toHaveLength(2);
    });
    expect(requests[1]?.headers.get("Idempotency-Key")).not.toBe(
      requests[0]?.headers.get("Idempotency-Key"),
    );
  });

  it("announces a refused generation with the published code and overwrites nothing", async () => {
    vi.stubGlobal(
      "fetch",
      stubFetch([
        SESSION_STUB,
        JOURNEYS_STUB,
        { path: PLANS_PATH, respond: () => collectionResponse([]) },
        {
          path: PLANS_PATH,
          method: "POST",
          respond: () =>
            jsonResponse(
              503,
              failureBody("PROVIDER_UNAVAILABLE", "The plan provider did not answer.", {
                retryable: true,
              }),
            ),
        },
      ]),
    );

    renderPlanPage();

    fireEvent.click(await screen.findByRole("button", { name: "Generate a draft plan" }));

    const alert = await screen.findByRole("alert");
    expect(
      within(alert).getByRole("heading", { name: "The draft plan was not generated" }),
    ).toBeTruthy();
    expect(alert.textContent).toContain("The plan provider did not answer.");
    expect(alert.textContent).toContain("Reported error code: PROVIDER_UNAVAILABLE");
    expect(screen.getByRole("heading", { name: "No plan version is filed yet" })).toBeTruthy();
    expect(screen.queryByRole("table")).toBeNull();
    expect(within(alert).getByRole("button", { name: "Try again" })).toBeTruthy();
  });

  it("submits the displayed version, the acknowledgement and one replay key", async () => {
    const approvals: StubbedRequest[] = [];
    vi.stubGlobal(
      "fetch",
      stubFetch([
        SESSION_STUB,
        JOURNEYS_STUB,
        { path: PLANS_PATH, respond: () => collectionResponse([DRAFT_SUMMARY]) },
        {
          path: versionPath(DRAFT_VERSION),
          respond: () =>
            readResponse(
              DRAFT_SUMMARY,
              planDocument({ version: DRAFT_VERSION, rows: DRAFT_ROWS, uncovered: UNCOVERED }),
            ),
        },
        {
          path: APPROVE_PATH,
          method: "POST",
          respond: (request) => {
            approvals.push(request);
            return approvalResponse(approvalReceipt(DRAFT_VERSION));
          },
        },
      ]),
    );

    renderPlanPage();
    await screen.findByRole("heading", { level: 2, name: "Approve this draft" });

    const checkbox = screen.getByRole("checkbox", {
      name: "I have read the objectives this plan does not cover and accept them",
    });
    fireEvent.click(checkbox);
    expect((checkbox as HTMLInputElement).checked).toBe(true);

    fireEvent.click(screen.getByRole("button", { name: `Approve version ${DRAFT_VERSION}` }));

    await screen.findByRole("heading", { name: "Version 4 is approved" });

    expect(approvals).toHaveLength(1);
    const sent = approvals[0];
    expect(sent?.body).toEqual({
      schema_version: 1,
      expected_version: DRAFT_VERSION,
      acknowledge_uncovered: true,
    });
    expect(sent?.headers.get("X-CSRF-Token")).toBe(SESSION_VIEW.csrf_token);
    expect(sent?.headers.get("Idempotency-Key")).toMatch(UUID_PATTERN);
  });

  it("shows both versions and keeps the acknowledgement when the draft moved on", async () => {
    const approvals: StubbedRequest[] = [];
    let nextReads = 0;
    vi.stubGlobal(
      "fetch",
      stubFetch([
        SESSION_STUB,
        JOURNEYS_STUB,
        { path: PLANS_PATH, respond: () => collectionResponse([DRAFT_SUMMARY]) },
        {
          path: versionPath(DRAFT_VERSION),
          respond: () =>
            readResponse(
              DRAFT_SUMMARY,
              planDocument({ version: DRAFT_VERSION, rows: DRAFT_ROWS, uncovered: UNCOVERED }),
            ),
        },
        {
          path: versionPath(NEXT_VERSION),
          respond: () => {
            nextReads += 1;
            return readResponse(
              NEXT_SUMMARY,
              planDocument({ version: NEXT_VERSION, rows: NEXT_ROWS, uncovered: [] }),
            );
          },
        },
        {
          path: APPROVE_PATH,
          method: "POST",
          respond: (request) => {
            approvals.push(request);
            return jsonResponse(
              409,
              failureBody("STALE_VERSION", "The plan version moved on.", {
                retryable: true,
                details: { expected_version: DRAFT_VERSION, actual_version: NEXT_VERSION },
              }),
            );
          },
        },
      ]),
    );

    renderPlanPage();
    await screen.findByRole("heading", { level: 2, name: "Approve this draft" });

    const checkbox = screen.getByRole("checkbox", {
      name: "I have read the objectives this plan does not cover and accept them",
    });
    fireEvent.click(checkbox);
    fireEvent.click(screen.getByRole("button", { name: `Approve version ${DRAFT_VERSION}` }));

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Nothing was approved: the reviewed version moved on");
    expect(figureValue("Version this request asserted")).toBe(String(DRAFT_VERSION));
    expect(figureValue("Version the server reported")).toBe(String(NEXT_VERSION));
    await waitFor(() => {
      expect(document.activeElement).toBe(alert);
    });

    // The learner's own values are untouched, and nothing was re-read or approved on its own.
    expect((checkbox as HTMLInputElement).checked).toBe(true);
    expect(approvals).toHaveLength(1);
    expect(nextReads).toBe(0);
    expect(figureValue("Version")).toBe(String(DRAFT_VERSION));
  });

  it("reloads the stored versions only when the learner asks, and still approves nothing", async () => {
    const approvals: StubbedRequest[] = [];
    let movedOn = false;
    vi.stubGlobal(
      "fetch",
      stubFetch([
        SESSION_STUB,
        JOURNEYS_STUB,
        {
          path: PLANS_PATH,
          respond: () =>
            collectionResponse(movedOn ? [NEXT_SUMMARY] : [DRAFT_SUMMARY]),
        },
        {
          path: versionPath(DRAFT_VERSION),
          respond: () =>
            readResponse(
              DRAFT_SUMMARY,
              planDocument({ version: DRAFT_VERSION, rows: DRAFT_ROWS, uncovered: UNCOVERED }),
            ),
        },
        {
          path: versionPath(NEXT_VERSION),
          respond: () =>
            readResponse(
              NEXT_SUMMARY,
              planDocument({ version: NEXT_VERSION, rows: NEXT_ROWS, uncovered: [] }),
            ),
        },
        {
          path: APPROVE_PATH,
          method: "POST",
          respond: (request) => {
            approvals.push(request);
            return jsonResponse(
              409,
              failureBody("STALE_VERSION", "The plan version moved on.", {
                retryable: true,
                details: { expected_version: DRAFT_VERSION, actual_version: NEXT_VERSION },
              }),
            );
          },
        },
      ]),
    );

    renderPlanPage();
    await screen.findByRole("heading", { level: 2, name: "Approve this draft" });

    const checkbox = screen.getByRole("checkbox", {
      name: "I have read the objectives this plan does not cover and accept them",
    });
    fireEvent.click(checkbox);
    fireEvent.click(screen.getByRole("button", { name: `Approve version ${DRAFT_VERSION}` }));

    const alert = await screen.findByRole("alert");
    movedOn = true;
    fireEvent.click(within(alert).getByRole("button", { name: "Reload the stored versions" }));

    // The page now shows the version the server holds, says so, and kept the acknowledgement.
    await screen.findByText(/Version 4 is now displayed, read from the server\./iu);
    await waitFor(() => {
      expect(figureValue("Version")).toBe(String(NEXT_VERSION));
    });
    expect(figureValue("Scheduled minutes")).toBe("240");
    expect((checkbox as HTMLInputElement).checked).toBe(true);
    expect(approvals).toHaveLength(1);
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("renders the committed receipt and the version an approval activated", async () => {
    let activated = false;
    vi.stubGlobal(
      "fetch",
      stubFetch([
        SESSION_STUB,
        JOURNEYS_STUB,
        { path: PLANS_PATH, respond: () => collectionResponse(activated ? [NEXT_SUMMARY] : [DRAFT_SUMMARY]) },
        {
          path: versionPath(DRAFT_VERSION),
          respond: () =>
            readResponse(
              DRAFT_SUMMARY,
              planDocument({ version: DRAFT_VERSION, rows: DRAFT_ROWS, uncovered: UNCOVERED }),
            ),
        },
        {
          path: versionPath(NEXT_VERSION),
          respond: () =>
            readResponse(
              NEXT_SUMMARY,
              planDocument({ version: NEXT_VERSION, rows: NEXT_ROWS, uncovered: [] }),
            ),
        },
        {
          path: APPROVE_PATH,
          method: "POST",
          respond: () => {
            activated = true;
            return approvalResponse(approvalReceipt(DRAFT_VERSION));
          },
        },
      ]),
    );

    renderPlanPage();
    await screen.findByRole("heading", { level: 2, name: "Approve this draft" });

    fireEvent.click(screen.getByRole("button", { name: `Approve version ${DRAFT_VERSION}` }));

    const committed = await screen.findByRole("heading", { name: "Version 4 is approved" });
    expect(committed.parentElement?.textContent).toContain(
      "The draft you reviewed was version 3",
    );
    await waitFor(() => {
      expect(figureValue("Version")).toBe(String(NEXT_VERSION));
    });
    expect(figureValue("Approval state")).toBe("approved, the journey works through it");
    expect(screen.queryByRole("button", { name: /Approve version/u })).toBeNull();
  });

  it("offers labelled controls a keyboard can reach: one version group and one decision", async () => {
    vi.stubGlobal(
      "fetch",
      stubFetch([
        SESSION_STUB,
        JOURNEYS_STUB,
        { path: PLANS_PATH, respond: () => collectionResponse([DRAFT_SUMMARY, NEXT_SUMMARY]) },
        {
          path: versionPath(DRAFT_VERSION),
          respond: () =>
            readResponse(
              DRAFT_SUMMARY,
              planDocument({ version: DRAFT_VERSION, rows: DRAFT_ROWS, uncovered: UNCOVERED }),
            ),
        },
        {
          path: versionPath(NEXT_VERSION),
          respond: () =>
            readResponse(
              NEXT_SUMMARY,
              planDocument({ version: NEXT_VERSION, rows: NEXT_ROWS, uncovered: [] }),
            ),
        },
      ]),
    );

    renderPlanPage();
    await screen.findByRole("heading", { level: 2, name: "Plan versions" });

    const group = screen.getByRole("group", { name: "Choose the version to read" });
    expect(within(group).getAllByRole("radio")).toHaveLength(2);
    expect(screen.getByRole("radio", { name: "Version 3 — draft awaiting your decision" })).toBeTruthy();
    expect(screen.getByRole("radio", { name: "Version 4 — approved, the journey works through it" })).toBeTruthy();
    expect(screen.getByRole("checkbox", { name: /I have read the objectives/ })).toBeTruthy();
    expect(screen.getByRole("button", { name: `Approve version ${DRAFT_VERSION}` })).toBeTruthy();
    expect(screen.getByRole("heading", { level: 1, name: "Plan" })).toBeTruthy();
  });

  it("puts the week, budget and uncovered objectives above the approval", async () => {
    stubReadyPage(
      [DRAFT_SUMMARY],
      new Map([
        [
          DRAFT_VERSION,
          planDocument({ version: DRAFT_VERSION, rows: DRAFT_ROWS, uncovered: UNCOVERED }),
        ],
      ]),
    );

    renderPlanPage();
    await screen.findByRole("heading", { level: 2, name: "Approve this draft" });

    const headings = regionHeadings();
    expect(headings[0]).toBe("Where this plan starts");
    expect(headings.indexOf("Where this plan starts")).toBeLessThan(
      headings.indexOf("Weekly budget"),
    );
    expect(headings.indexOf("Weekly budget")).toBeLessThan(
      headings.indexOf("Objectives this plan does not cover"),
    );
    expect(headings.indexOf("Objectives this plan does not cover")).toBeLessThan(
      headings.indexOf("Approve this draft"),
    );
  });

  it("puts version history after the approval and the curriculum after both", async () => {
    stubReadyPage(
      [DRAFT_SUMMARY],
      new Map([
        [
          DRAFT_VERSION,
          planDocument({ version: DRAFT_VERSION, rows: DRAFT_ROWS, uncovered: UNCOVERED }),
        ],
      ]),
    );

    renderPlanPage();
    await screen.findByRole("heading", { level: 2, name: "Approve this draft" });

    // The settled order keeps both secondary views after the decision: the curriculum follows the
    // approval, and the version history follows the curriculum as the last region on the page.
    const headings = regionHeadings();
    expect(headings).toHaveLength(7);
    expect(headings.indexOf("Approve this draft")).toBeLessThan(
      headings.indexOf("The eight sections of this plan"),
    );
    expect(headings.indexOf("Approve this draft")).toBeLessThan(
      headings.indexOf("Plan versions"),
    );
    expect(headings.at(-1)).toBe("Plan versions");
  });

  it("keeps the draft and approved states distinguishable after the reorder", async () => {
    stubReadyPage(
      [DRAFT_SUMMARY, NEXT_SUMMARY],
      new Map([
        [
          DRAFT_VERSION,
          planDocument({ version: DRAFT_VERSION, rows: DRAFT_ROWS, uncovered: UNCOVERED }),
        ],
        [NEXT_VERSION, planDocument({ version: NEXT_VERSION, rows: NEXT_ROWS, uncovered: [] })],
      ]),
    );

    renderPlanPage();
    await screen.findByRole("heading", { level: 2, name: "Approve this draft" });

    // The opened version is a draft: the week region says so in the page's own words and the
    // approval region offers the decision.
    expect(
      screen.getByRole("region", { name: "Where this plan starts" }).textContent,
    ).toContain("Version 3 — draft awaiting your decision");
    expect(screen.getByRole("checkbox", { name: /I have read the objectives/u })).toBeTruthy();
    expect(screen.getByRole("button", { name: `Approve version ${DRAFT_VERSION}` })).toBeTruthy();

    fireEvent.click(
      screen.getByRole("radio", { name: "Version 4 — approved, the journey works through it" }),
    );

    await screen.findByText(/Version 4 is already approved/iu);
    // The approved version is named as approved in both regions, and no decision is offered.
    expect(
      screen.getByRole("region", { name: "Where this plan starts" }).textContent,
    ).toContain("Version 4 — approved, the journey works through it");
    expect(screen.queryByRole("button", { name: /Approve version/u })).toBeNull();
    expect(screen.queryByRole("checkbox", { name: /I have read the objectives/u })).toBeNull();
    expect(screen.getByRole("region", { name: "Approve this draft" }).textContent).toContain(
      "Version 4 is already approved, so there is no draft decision to send for it.",
    );
  });

  it("keeps one top-level heading and a labelled landmark for every region", async () => {
    stubReadyPage(
      [DRAFT_SUMMARY],
      new Map([
        [
          DRAFT_VERSION,
          planDocument({ version: DRAFT_VERSION, rows: DRAFT_ROWS, uncovered: UNCOVERED }),
        ],
      ]),
    );

    const container = renderPlanPage();
    await screen.findByRole("heading", { level: 2, name: "Approve this draft" });

    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    expect(screen.getByRole("heading", { level: 1, name: "Plan" })).toBeTruthy();

    // Every region is a section named by its own heading, and every one of them is a landmark.
    const regions = Array.from(container.querySelectorAll("section"));
    expect(regions).toHaveLength(8);
    for (const region of regions) {
      const labelledBy = region.getAttribute("aria-labelledby");
      expect(labelledBy).not.toBeNull();
      expect(document.getElementById(labelledBy ?? "")?.textContent).toBeTruthy();
    }
    for (const name of [
      "Where this plan starts",
      "Weekly budget",
      "Objectives this plan does not cover",
      "Approve this draft",
      "The eight sections of this plan",
      "The draft you are reading",
      "Plan versions",
      "Plan",
    ]) {
      expect(screen.getByRole("region", { name })).toBeTruthy();
    }
  });

  it("makes no mastery, readiness, score, percentage or hiring claim anywhere on the page", async () => {
    let activated = false;
    vi.stubGlobal(
      "fetch",
      stubFetch([
        SESSION_STUB,
        JOURNEYS_STUB,
        { path: PLANS_PATH, respond: () => collectionResponse(activated ? [NEXT_SUMMARY] : [DRAFT_SUMMARY]) },
        {
          path: versionPath(DRAFT_VERSION),
          respond: () =>
            readResponse(
              DRAFT_SUMMARY,
              planDocument({ version: DRAFT_VERSION, rows: DRAFT_ROWS, uncovered: UNCOVERED }),
            ),
        },
        {
          path: versionPath(NEXT_VERSION),
          respond: () =>
            readResponse(
              NEXT_SUMMARY,
              planDocument({ version: NEXT_VERSION, rows: NEXT_ROWS, uncovered: [] }),
            ),
        },
        {
          path: APPROVE_PATH,
          method: "POST",
          respond: () => {
            activated = true;
            return approvalResponse(approvalReceipt(DRAFT_VERSION));
          },
        },
      ]),
    );

    const container = renderPlanPage();
    await screen.findByRole("heading", { level: 2, name: "Weekly budget" });

    const text = container.textContent ?? "";
    expect(text.length).toBeGreaterThan(0);
    for (const pattern of FORBIDDEN_CLAIMS) {
      expect(text).not.toMatch(pattern);
    }
  });
});
