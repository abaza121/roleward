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

    // The hostile line in the fixture asked for raw markup; the one pipeline dropped all of it.
    expect(container.querySelector("script")).toBeNull();
    expect(container.querySelector("iframe")).toBeNull();
    expect(container.textContent).not.toContain("window.__planInjected");
    expect(container.querySelector("img, object, embed, form")).toBeNull();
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
