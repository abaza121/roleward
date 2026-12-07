import AxeBuilder from "@axe-core/playwright";
import { expect, test as base } from "@playwright/test";
import type { ConsoleMessage, Locator, Page } from "@playwright/test";

/**
 * Browser proof of the notebook's chat-first layout: three named landmarks at a desktop width, the
 * rubric above the open lesson card before submission, a drawer operated by keyboard alone, the
 * docked composer, and the same page at 375 px.
 *
 * **Why the API is stubbed.** The layout and accessibility contract this file proves does not depend
 * on which process answers it, and the I2–I4 journey spec already owns the fixture server on port
 * 8000 for its whole run. Every response is therefore fulfilled at the HTTP boundary with
 * contract-shaped synthetic documents, exactly as `i2-i4-mobile.spec.ts` and `shell.spec.ts` do, so
 * the run needs no backend, no database and no provider. The page still reaches these documents only
 * through `src/api/client.ts` and the typed feature modules, so the client's envelope narrowing is
 * exercised; only the server is replaced.
 *
 * **What is asserted, and what is not.** This file owns the layout: the landmarks, the card's
 * disclosure, the drawers, the docked composer, the rail at each width, and the axe, reduced-motion
 * and third-party checks the card asks for. It does not re-drive the notebook's bootstrap, its
 * activity choice, its citations or its conversation; the journey and unit suites own those, and
 * restating them here would multiply the runtime without adding proof.
 *
 * **The gates.** A console error, an uncaught page error or a failed request fails a test unless it
 * is one of the refusals named in `ALLOWED_CONSOLE`. No request may leave the application's own
 * origin, and no fixture text may appear in a built bundle.
 */

/** Viewport the desktop proof of the three columns is written against. */
const DESKTOP_VIEWPORT = { width: 1280, height: 900 };

/** Viewport the mobile proof is written against: a small phone in portrait. */
const MOBILE_VIEWPORT = { width: 375, height: 667 };

/** Journey identifier every stub answers for. */
const JOURNEY_ID = "journey:01a24276-7600-71e9-a083-f932b7e2d623";

/** Plan identifier every stub answers for. */
const PLAN_ID = "plan:0190f3a0-0000-7000-8000-abcdefabcdef";

/** Plan version every stub publishes. */
const PLAN_VERSION = 1;

/** Activity the plan schedules and the page teaches. */
const ACTIVITY_ID = "activity:0190f3a0-1000-7000-8000-abcdefabcdef";

/** Objective the lesson, the pack and the rubric serve. */
const OBJECTIVE_ID = "objective:0190f3a0-2000-7000-8000-abcdefabcdef";

/** Pack the lesson was materialised from. */
const PACK_ID = "pack:0190f3a0-3000-7000-8000-abcdefabcdef";

/** Version of that pack. */
const PACK_VERSION = 3;

/** Lesson version the session pinned. */
const LESSON_VERSION = 4;

/** Session the conversation belongs to. */
const SESSION_ID = "session:0190f3a0-4000-7000-8000-abcdefabcdef";

/** Snapshot the lesson's citation quotes. */
const SOURCE_ID = "source:0190f3a0-5000-7000-8000-abcdefabcdef";

/** Span identifier of the citation the lesson declares. */
const SPAN_ID = "span:0190f3a0-6000-7000-8000-abcdefabcdef";

/**
 * Text that must never reach a built bundle.
 *
 * The values are the stub's own fixture markers and the synthetic credential it is signed in with,
 * so a build that inlined either would be caught here rather than in a deployed asset.
 */
const FIXTURE_MARKERS = [
  "csrf-layout-token",
  "Synthetic layout passage",
  "learner@example.test",
] as const;

/**
 * Console text this suite tolerates.
 *
 * A route a test provokes on purpose answers with a documented failure, and Chromium logs the failed
 * request itself; the page's handling of it is what the test asserts, so the browser's line is not a
 * defect. Nothing else is allowed through.
 */
const ALLOWED_CONSOLE = [
  /Failed to load resource: the server responded with a status of 404/u,
  /Failed to load resource: the server responded with a status of 500/u,
];

/** The `/api/v1/meta` document, shaped as the route publishes it (no envelope). */
const META = {
  schema_version: 1,
  build_id: "roleward/notebook-layout",
  mode: "fixture",
  environment: "dev",
  feature_flags: {
    schema_version: 1,
    dev_fixtures: true,
    live_provider: false,
    streaming_chat: false,
  },
};

/** The session view a signed-in stub answers with; the token is a synthetic placeholder. */
const SESSION = {
  schema_version: 1,
  owner_id: "owner:01a24276-7600-71e9-a083-f932b7e2d623",
  email: "learner@example.test",
  csrf_token: "csrf-layout-token",
  expires_at: "2026-12-11T09:30:00Z",
};

/** One saved journey's list entry, as the journey list publishes it. */
const JOURNEY_SUMMARY = {
  schema_version: 1,
  journey_id: JOURNEY_ID,
  title: "Career transition",
  status: "active",
  mode: "career_transition",
  target_date: null,
  hours_per_week: 4,
  capacity_minutes: [240, 240, 240, 240, 240, 240],
  updated_at: "2026-12-04T10:14:00Z",
  version: 1,
};

/** The journey detail the page reads; the notebook needs only the constraints it publishes. */
const JOURNEY_DETAIL = {
  ...JOURNEY_SUMMARY,
  final_week_capacity_minutes: null,
  constraints: {
    schema_version: 1,
    mode: "career_transition",
    starts_on: "2026-12-04",
    duration_weeks: 6,
    target_date: null,
    week_capacity_minutes: [240, 240, 240, 240, 240, 240],
    total_cap_minutes: null,
  },
};

/** The recommendation the progress read answers with. */
const NEXT_ACTION = {
  schema_version: 1,
  activity_id: ACTIVITY_ID,
  title: "Draft one achievement statement",
  minutes: 45,
  reason: "It is the next schedulable activity for this objective.",
  objective_ids: [OBJECTIVE_ID],
  evidence_ids: [],
};

/** The progress report the read answers with. */
const PROGRESS_REPORT = {
  schema_version: 1,
  plan_id: PLAN_ID,
  plan_version: PLAN_VERSION,
  watermark: 7,
  next_action: NEXT_ACTION,
};

/** The plan's scheduled activities, with the rubric the read froze for the one that is taught. */
const ACTIVITIES_DOCUMENT = {
  schema_version: 1,
  plan_id: PLAN_ID,
  plan_version: PLAN_VERSION,
  activities: [
    {
      schema_version: 1,
      activity_id: ACTIVITY_ID,
      week: 1,
      title: "Synthetic recording activity",
      activity_type: "exercise",
      objective_ids: [OBJECTIVE_ID],
      minutes: 45,
      deliverable: "One paragraph.",
      depends_on: [],
      rationale: "It is the next schedulable activity for this objective.",
      rubric_id: "rubric:synthetic-recording",
      rubric_version: "rubric:v1",
    },
  ],
};

/** The stored snapshot the citation names. */
const SNAPSHOT = {
  schema_version: 1,
  id: SOURCE_ID,
  version: 2,
  kind: "documentation",
  title: "Synthetic documentation page",
  publisher: "Synthetic Publisher",
  locator: "https://example.test/docs/synthetic",
  access_state: "available",
  reuse_policy: "metadata_only",
  extraction_status: "extracted",
  content_hash: "a".repeat(64),
  fetched_at: "2026-12-01T09:00:00Z",
  applicability: "synthetic-web-front-end",
  visibility: "journey_private",
};

/** The citation the lesson declares, validated against the stored passage. */
const CITATION = {
  schema_version: 1,
  pack_id: PACK_ID,
  pack_version: PACK_VERSION,
  snapshot_id: SOURCE_ID,
  span_id: SPAN_ID,
  claim_start: 0,
  claim_end: 24,
  display_locator: "Section 3",
  validation: "validated",
  support: "supported",
};

/** The frozen lesson the session pinned. */
const LESSON = {
  schema_version: 1,
  activity_id: ACTIVITY_ID,
  body:
    "## Recording the outcome\n\nThe synthetic lesson body explains how a record is kept. " +
    "It cites one stored passage.",
  exercise: "Write one paragraph that records a synthetic outcome and names the evidence it rests on.",
  citations: [CITATION],
  objective_id: OBJECTIVE_ID,
  objective_version: 2,
  pack: { schema_version: 1, pack_id: PACK_ID, version: PACK_VERSION },
  rubric_version: "rubric:v1",
  version: LESSON_VERSION,
};

/**
 * Accessible name of the page header's rubric region.
 *
 * LR-10 moved the rubric out of the lesson card and above the reading, so the region is the page's
 * and its heading is the only thing that names it.
 */
const RUBRIC_REGION = "The rubric your answer is judged against";

/** The rubric the session started on, with the flag and the evidence a criterion carries. */
const RUBRIC = {
  schema_version: 1,
  id: "rubric:synthetic-recording",
  version: "rubric:v1",
  activity_id: ACTIVITY_ID,
  criteria: [
    {
      schema_version: 1,
      id: "rubric:criterion-evidence",
      statement: "The paragraph records the outcome and the evidence it rests on.",
      observable_evidence: "The paragraph names the outcome and the passage that supports it.",
      required: true,
      critical: false,
    },
  ],
};

/**
 * Title of the activity the session start publishes.
 *
 * The ready page's one top-level heading names this activity rather than the page, so every heading
 * assertion here reads the title the fixture itself publishes instead of a second copy of it.
 */
const ACTIVITY_TITLE = "Synthetic recording activity";

/** The activity the session start publishes. */
const ACTIVITY = {
  schema_version: 1,
  id: ACTIVITY_ID,
  title: ACTIVITY_TITLE,
  activity_type: "exercise",
  deliverable: "One paragraph.",
  depends_on: [],
  minutes: 45,
  objective_ids: [OBJECTIVE_ID],
  rationale: "It is the next schedulable activity for this objective.",
  resource_ids: [],
};

/** The session start's answer: the pinned lesson, the rubric and an empty conversation. */
const SESSION_START = {
  schema_version: 1,
  activity: ACTIVITY,
  last_turn: null,
  latest_lesson_version: LESSON_VERSION,
  lesson: LESSON,
  lesson_state: "current",
  resumed: false,
  resumption: "new",
  rubric: RUBRIC,
  session: {
    schema_version: 1,
    id: SESSION_ID,
    activity_id: ACTIVITY_ID,
    lesson_version: LESSON_VERSION,
    pack: { schema_version: 1, pack_id: PACK_ID, version: PACK_VERSION },
    status: "active",
    draft: null,
    last_turn: null,
  },
  version: 2,
};

/** The pack preparation the bootstrap's third step answers with. */
const PREPARATION = {
  schema_version: 1,
  activity_id: ACTIVITY_ID,
  library_source_count: 1,
  pack: {
    schema_version: 1,
    id: PACK_ID,
    version: PACK_VERSION,
    activity_id: ACTIVITY_ID,
    objective_id: OBJECTIVE_ID,
    objective_version: 2,
    selected_snapshot_ids: [SOURCE_ID],
    coverage: {
      schema_version: 1,
      facets: [
        {
          schema_version: 1,
          facet: "records the outcome",
          status: "covered",
          passage_ids: ["passage:synthetic-01"],
        },
      ],
      unresolved_questions: [],
      version_conflicts: [],
    },
    policy_version: "synthetic-policy-v1",
    reasons: [],
    research_run_ids: [],
    status: "ready",
    unresolved_facets: [],
    user_exclusions: [],
    explanation: null,
  },
  research_run: null,
  researched: false,
  reused: true,
  search_mode: "fixture",
  sources: [],
};

/** The lesson materialisation the bootstrap's fourth step answers with. */
const MATERIALISATION = {
  schema_version: 1,
  accepted_limited_pack: false,
  lesson: LESSON,
  limited_objective_ids: [],
  model_version: null,
  pack_status: "ready",
  prompt_version: null,
  replayed: true,
  rubric_id: RUBRIC.id,
  usage: {
    schema_version: 1,
    unknown: true,
    cost: null,
    input_tokens: null,
    output_tokens: null,
  },
};

/** The notebook read: one selected source and no notes. */
const NOTEBOOK_DOCUMENT = {
  schema_version: 1,
  version: 3,
  notebook: {
    schema_version: 1,
    journey_id: JOURNEY_ID,
    plan_id: PLAN_ID,
    plan_version: PLAN_VERSION,
    selected_snapshot_ids: [SOURCE_ID],
    excluded_snapshot_ids: [],
    active_packs: [],
    note_ids: [],
  },
  sources: [
    { schema_version: 1, available: true, selected: true, excluded: false, snapshot: SNAPSHOT },
  ],
};

/** Identifier of the operation one accepted turn runs as. */
const RUN_ID = "run:0190f3a0-7000-7000-8000-abcdefabcdef";

/**
 * The private-note listing the rail's notes panel reads when the notebook opens.
 *
 * This layout suite does not drive the notes, so the honest answer is the empty listing a journey
 * with no note receives. It is stubbed rather than left unhandled because the panel reads on mount:
 * the console and network gates below refuse a request this suite did not foresee, and an unstubbed
 * `GET …/notes` would fall through to the Vite server and prove a layout against the dev proxy.
 */
const NOTES_LISTING = {
  schema_version: 1,
  document_version: 1,
  notes: [],
};

/** The handle the turn route answers with once it accepts a message. */
const ACCEPTED_TURN = {
  schema_version: 1,
  run_id: RUN_ID,
  session_id: SESSION_ID,
  state: "running",
  events_path: `/api/v1/operations/${encodeURIComponent(RUN_ID)}/events`,
  status_path: `/api/v1/operations/${encodeURIComponent(RUN_ID)}`,
};

/** The one committed answer the stream's terminal frame carries, with no citation. */
const COMMITTED_TURN = {
  schema_version: 1,
  session_id: SESSION_ID,
  index: 2,
  role: "tutor",
  text: "A committed synthetic answer that the layout proof reads back from the transcript.",
  assistance: "unassisted",
  citations: [],
  manifest: {
    schema_version: 1,
    query: "synthetic retrieval query",
    retrieval_policy_version: "synthetic-policy-v1",
    passages: [],
    omissions: [],
  },
};

/**
 * Builds the whole `text/event-stream` body one turn answers with.
 * @returns The completed frame as the stream route writes it.
 */
function completedStream(): string {
  return `event: completed\ndata: ${JSON.stringify({
    schema_version: 1,
    event: "completed",
    replayed: false,
    turn: COMMITTED_TURN,
  })}\n\n`;
}

/** The stored passage the inspector reads for the lesson's one citation. */
const PASSAGE = {
  schema_version: 1,
  span_id: SPAN_ID,
  snapshot_id: SOURCE_ID,
  source_version: 2,
  locator: "Section 3, Recording the outcome",
  text: "Synthetic layout passage that the inspector quotes.",
  content_hash: "c".repeat(64),
  created_at: "2026-12-03T10:00:00Z",
};

/**
 * Wraps a payload in the success envelope every operation route answers with.
 * @param result Payload the route documents.
 * @returns The enveloped document.
 */
function envelope(result: unknown): unknown {
  return { schema_version: 1, status: "complete", result };
}

/**
 * Reports whether a console error is one of the refusals this suite answers on purpose.
 * @param text The console line Chromium reported.
 * @returns True when the line is an expected stubbed refusal.
 */
function isAllowedConsole(text: string): boolean {
  return ALLOWED_CONSOLE.some((pattern) => pattern.test(text));
}

/**
 * Answers every request the notebook makes, at the HTTP boundary.
 *
 * One handler rather than a route per path, because the page reads several nested paths and a
 * handler that matched them individually would fall through to the Vite server, which answers with
 * the proxy's own error and makes a stubbed run look like a real one.
 * @param page The browser page under test.
 * @param errors Collector the handler records an unstubbed request in.
 * @returns Nothing; the routes are installed on the page.
 */
async function stubApi(page: Page, errors: string[]): Promise<void> {
  await page.route("**/api/v1/**", async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    const method = request.method();

    if (path === "/api/v1/meta") {
      await route.fulfill({ json: META });
      return;
    }
    if (path === "/api/v1/auth/session") {
      await route.fulfill({ json: envelope(SESSION) });
      return;
    }
    if (path === "/api/v1/journeys" && method === "GET") {
      await route.fulfill({ json: envelope({ schema_version: 1, journeys: [JOURNEY_SUMMARY] }) });
      return;
    }
    if (path === `/api/v1/journeys/${encodeURIComponent(JOURNEY_ID)}` && method === "GET") {
      await route.fulfill({ json: envelope(JOURNEY_DETAIL) });
      return;
    }
    if (path.endsWith("/progress")) {
      await route.fulfill({ json: envelope(PROGRESS_REPORT) });
      return;
    }
    if (path.endsWith(`/plans/${String(PLAN_VERSION)}/activities`)) {
      await route.fulfill({ json: envelope(ACTIVITIES_DOCUMENT) });
      return;
    }
    if (path.endsWith("/prepare") && method === "POST") {
      await route.fulfill({ json: envelope(PREPARATION) });
      return;
    }
    if (path.endsWith("/lessons") && method === "POST") {
      await route.fulfill({ status: 201, json: envelope(MATERIALISATION) });
      return;
    }
    if (path.endsWith("/sessions") && method === "POST") {
      await route.fulfill({ json: envelope(SESSION_START) });
      return;
    }
    if (path.endsWith("/notebook") && method === "GET") {
      await route.fulfill({ json: envelope(NOTEBOOK_DOCUMENT) });
      return;
    }
    if (path.endsWith("/notes") && method === "GET") {
      await route.fulfill({ json: envelope(NOTES_LISTING) });
      return;
    }
    if (path.endsWith("/turns") && method === "POST") {
      await route.fulfill({ status: 202, json: envelope(ACCEPTED_TURN) });
      return;
    }
    if (path.endsWith("/events")) {
      await route.fulfill({
        contentType: "text/event-stream",
        body: completedStream(),
      });
      return;
    }
    if (path === `/api/v1/operations/${encodeURIComponent(RUN_ID)}`) {
      await route.fulfill({ json: envelope({ ...ACCEPTED_TURN, state: "complete" }) });
      return;
    }
    if (path.includes("/passages/")) {
      await route.fulfill({ json: envelope(PASSAGE) });
      return;
    }
    // A page that asks for something this suite did not foresee is recorded rather than answered
    // with a convincing document, so a new read cannot quietly be proved by a placeholder.
    errors.push(`unstubbed request: ${method} ${path}`);
    await route.fulfill({
      status: 404,
      json: {
        schema_version: 1,
        status: "failed",
        result: {
          schema_version: 1,
          code: "NOT_FOUND",
          message: "No record with that identifier is visible.",
          details: {},
          retryable: false,
        },
      },
    });
  });
}

/**
 * Installs the console and network gates a test asserts against.
 * @param page The browser page under test.
 * @param errors Collector every disallowed line is recorded in.
 * @returns Nothing; the listeners are installed on the page.
 */
function gate(page: Page, errors: string[]): void {
  page.on("console", (message: ConsoleMessage) => {
    if (message.type() !== "error") {
      return;
    }
    const text = message.text();
    if (!isAllowedConsole(text)) {
      errors.push(`console: ${text}`);
    }
  });
  page.on("pageerror", (error: Error) => {
    errors.push(`page error: ${error.message}`);
  });
  page.on("requestfailed", (request) => {
    const reason = request.failure()?.errorText ?? "unknown failure";
    // An aborted request is a cancelled read, which the page does on purpose when it unmounts.
    if (!reason.includes("NS_BINDING_ABORTED") && !reason.includes("ERR_ABORTED")) {
      errors.push(`request failed: ${request.url()} (${reason})`);
    }
  });
  // No request may leave the application's own origin, so a third-party read is caught here.
  page.on("request", (request) => {
    const url = new URL(request.url());
    if (url.protocol === "data:" || url.protocol === "blob:") {
      return;
    }
    if (url.host !== "127.0.0.1:5173") {
      errors.push(`third-party request: ${request.url()}`);
    }
  });
}

/**
 * Problems collected for the test page currently under way.
 *
 * A local alias rather than a fixture, so the stubs and the gates are installed in `beforeEach` for
 * every test; a test that forgot a fixture would otherwise read whatever answers port 5173 — the
 * owner's own running server and database — and prove a layout against a process this worktree does
 * not control.
 */
let problems: string[] = [];

/** The suite's test function, aliased so the one place to change is here. */
const test = base;

test.beforeEach(async ({ page }) => {
  problems = [];
  gate(page, problems);
  await stubApi(page, problems);
});

test.afterEach(() => {
  expect(problems, `disallowed output: ${problems.join(" ; ")}`).toEqual([]);
});

/**
 * Opens the notebook and waits for the ready state, so a measurement never runs mid-bootstrap.
 * @param page The browser page under test.
 * @returns The notebook's one top-level heading, which names the activity once it is ready.
 */
async function openNotebook(page: Page): Promise<Locator> {
  await page.goto("/app/journey/notebook");
  const heading = page.getByRole("heading", { level: 1, name: ACTIVITY_TITLE });
  await expect(heading).toBeVisible({ timeout: 30_000 });
  await expect(page.getByRole("region", { name: "Lesson", exact: true })).toBeVisible({
    timeout: 30_000,
  });
  return heading;
}

/**
 * Reports whether one locator's element comes before another in the document.
 *
 * The ready notebook's rubric sits above the lesson body rather than inside it, and this is the
 * contract a bounding box cannot prove: both regions are in one column, and the order is structural.
 * @param page Page the two elements belong to.
 * @param first Element expected earlier in document order.
 * @param second Element expected later in document order.
 * @returns True when the browser reports `first` preceding `second`.
 */
async function precedes(page: Page, first: Locator, second: Locator): Promise<boolean> {
  return page.evaluate(
    ([earlier, later]) =>
      earlier !== null &&
      later !== null &&
      (earlier.compareDocumentPosition(later) & Node.DOCUMENT_POSITION_FOLLOWING) !== 0,
    [await first.elementHandle(), await second.elementHandle()] as const,
  );
}

test.describe("the notebook at a desktop width", () => {
  test.use({ viewport: DESKTOP_VIEWPORT });

  test("lays out the tutor column and the rail as two columns with named landmarks", async ({
    page,
  }) => {
    // Arrange and act
    await openNotebook(page);

    // Assert: the three named regions the card asks for, each reachable by its own name.
    const chat = page.getByRole("region", { name: "Tutor chat" });
    await expect(chat).toBeVisible();
    await expect(chat.getByRole("region", { name: "Lesson", exact: true })).toBeVisible();
    await expect(chat.getByRole("region", { name: "Tutor conversation" })).toBeVisible();
    const rail = page.getByRole("complementary", { name: "Sources and your notes" });
    await expect(rail).toBeVisible();
    await expect(rail.getByRole("region", { name: "Sources" })).toBeVisible();
    await expect(rail.getByRole("region", { name: "Your notes" })).toBeVisible();

    // Assert: the column and the rail are side by side, and the rail is to the right of the chat.
    const workspace = page.locator("[class*='workspace']").first();
    const columns = await workspace.evaluate(
      (element) => getComputedStyle(element).gridTemplateColumns,
    );
    expect(columns.split(" ").length).toBe(2);
    const chatBox = await chat.boundingBox();
    const railBox = await rail.boundingBox();
    expect(chatBox).not.toBeNull();
    expect(railBox).not.toBeNull();
    expect(railBox?.x ?? 0).toBeGreaterThan((chatBox?.x ?? 0) + (chatBox?.width ?? 0) - 1);

    // Assert: one page-level heading, and the reading order starts with the chat.
    await expect(page.getByRole("heading", { level: 1 })).toHaveCount(1);
  });

  test("shows the whole rubric above the open lesson before anything is submitted", async ({
    page,
  }) => {
    // Arrange and act
    await openNotebook(page);
    const lesson = page.getByRole("region", { name: "Lesson", exact: true });
    const rubric = page.getByRole("region", { name: RUBRIC_REGION });

    // Assert: the card is expanded by default, and the rubric is on the page with nothing submitted:
    // its heading, every criterion, the observable evidence and the criterion's flag.
    const toggle = lesson.getByRole("button", { name: "Collapse the lesson" });
    await expect(toggle).toHaveAttribute("aria-expanded", "true");
    await expect(rubric).toBeVisible();
    await expect(rubric.getByRole("heading", { name: RUBRIC_REGION })).toBeVisible();
    await expect(rubric.getByRole("heading", { name: /Criterion 1:/ })).toBeVisible();
    await expect(
      rubric.getByText("The paragraph names the outcome and the passage that supports it."),
    ).toBeVisible();
    await expect(rubric.getByText("required", { exact: true })).toBeVisible();
    await expect(lesson.getByRole("region", { name: "Reading" })).toBeVisible();
    await expect(lesson.getByRole("region", { name: "Exercise" })).toBeVisible();

    // Assert: the rubric is the page header's, and it comes before the lesson body in document order.
    expect(await precedes(page, rubric, lesson)).toBe(true);

    // Assert: the assessment action is above the rubric, and the card carries no second copy of it.
    const action = page.getByRole("link", { name: "Write an answer for this lesson" });
    await expect(action).toBeVisible();
    await expect(lesson.getByRole("link", { name: "Write an answer for this lesson" })).toHaveCount(
      0,
    );
    expect(await precedes(page, action, rubric)).toBe(true);

    // Assert: the lesson prints no inline citation marker; the rail keeps it one click away.
    await expect(lesson.getByRole("button", { name: /Source [0-9]+:/ })).toHaveCount(0);
    const railCitation = page.getByRole("region", { name: "Citations in this activity" });
    await expect(railCitation.getByRole("button", { name: /Source 1:/ })).toBeVisible();

    // Act and assert: the learner collapses the card from the keyboard. The reading and its exercise
    // leave the document, while the rubric, which is the page's and not the card's, stays visible.
    await page.getByRole("button", { name: "Collapse the lesson" }).focus();
    await page.keyboard.press("Enter");
    await expect(lesson.getByRole("button", { name: "Expand the lesson" })).toHaveAttribute(
      "aria-expanded",
      "false",
    );
    await expect(lesson.getByRole("region", { name: "Reading" })).toHaveCount(0);
    await expect(lesson.getByRole("region", { name: "Exercise" })).toHaveCount(0);
    await expect(rubric).toBeVisible();
    await expect(rubric.getByRole("heading", { name: /Criterion 1:/ })).toBeVisible();
    await page.keyboard.press("Enter");
    await expect(lesson.getByRole("region", { name: "Reading" })).toBeVisible();
    await expect(lesson.getByRole("region", { name: "Exercise" })).toBeVisible();
    await expect(rubric).toBeVisible();
  });

  test("opens a drawer from the keyboard, moves focus in and closes on Escape to the opener", async ({
    page,
  }) => {
    // Arrange
    await openNotebook(page);
    const rail = page.getByRole("complementary", { name: "Sources and your notes" });
    const opener = rail.getByRole("button", { name: "Research and selection" });
    await opener.focus();
    await expect(opener).toBeFocused();

    // Act: open it with the keyboard alone.
    await page.keyboard.press("Enter");

    // Assert: one dialog, and focus moved to its close control.
    const dialog = page.getByRole("dialog", { name: "Research and selection" });
    await expect(dialog).toBeVisible();
    const close = dialog.getByRole("button", { name: "Close the research and selection drawer" });
    await expect(close).toBeFocused();
    await expect(dialog.getByRole("region", { name: "Sources for this objective" })).toBeVisible();

    // Act: Escape closes it.
    await page.keyboard.press("Escape");

    // Assert: it left the document and focus returned to the control that opened it.
    await expect(dialog).toHaveCount(0);
    await expect(opener).toBeFocused();

    // Assert: a second drawer opens from the rail and closes from its own control.
    const uploadOpener = rail.getByRole("button", { name: "Add a private source" });
    await uploadOpener.click();
    const upload = page.getByRole("dialog", { name: "Add a private source" });
    await expect(upload).toBeVisible();
    await upload.getByRole("button", { name: "Close the source upload drawer" }).click();
    await expect(upload).toHaveCount(0);
    await expect(uploadOpener).toBeFocused();
  });

  test("keeps the composer docked and reachable, and sends the message it holds", async ({
    page,
  }) => {
    // Arrange
    await openNotebook(page);
    const chat = page.getByRole("region", { name: "Tutor conversation" });
    // The textbox role is named so the learner's own transcript turn is not a second match.
    const composer = chat.getByRole("textbox", { name: "Your message" });
    await composer.scrollIntoViewIfNeeded();

    // Assert: the composer sticks to the bottom of the viewport rather than scrolling away.
    const position = await composer.evaluate(
      (element) => getComputedStyle(element.closest("form") ?? element).position,
    );
    expect(position).toBe("sticky");

    // Act: type a message and send it, so the docked composer is proven to send and not only to sit
    // at the bottom of the column.
    const message = "A synthetic message typed in the layout proof.";
    await composer.fill(message);
    const send = chat.getByRole("button", { name: "Send your message" });
    await expect(send).toBeEnabled();
    await send.click();

    // Assert: the committed answer is in the transcript above the composer, and the box is cleared
    // and still reachable after the send.
    await expect(chat.getByText(COMMITTED_TURN.text)).toBeVisible({ timeout: 15_000 });
    await expect(composer).toBeVisible();
    await expect(composer).toHaveValue("");
  });

  test("has no axe violation at any impact level on the notebook route", async ({ page }) => {
    // Arrange and act: the whole document, the default rule set, nothing excluded.
    await openNotebook(page);
    const results = await new AxeBuilder({ page }).analyze();
    const found = results.violations.map((violation) => ({
      id: violation.id,
      impact: violation.impact ?? "unknown",
      nodes: violation.nodes.map((node) => node.target.join(" ")),
    }));
    test.info().annotations.push({
      type: "axe",
      description: `notebook: ${String(results.violations.length)} violation(s); ${String(
        results.passes.length,
      )} rule(s) passed`,
    });

    // Assert
    expect(found, "the notebook has axe violations").toEqual([]);
  });

  test("has no axe violation with a drawer open", async ({ page }) => {
    // Arrange: the dialog is the state that adds a new landmark and a new focus order.
    await openNotebook(page);
    await page.getByRole("button", { name: "Choose a plan activity" }).click();
    await expect(page.getByRole("dialog", { name: "Plan activities" })).toBeVisible();

    // Act
    const results = await new AxeBuilder({ page }).analyze();

    // Assert
    expect(
      results.violations.map((violation) => `${violation.id}(${violation.impact ?? "unknown"})`),
      "the notebook has axe violations with a drawer open",
    ).toEqual([]);
  });

  test("runs no animation when the reader asks for reduced motion", async ({ page }) => {
    // Arrange: the preference is set before the page loads, as a reader's setting would be.
    await page.emulateMedia({ reducedMotion: "reduce" });
    await openNotebook(page);

    // Act: every element's computed animation is read, including the loading indicator's pulse.
    const animated = await page.evaluate(() =>
      [...document.querySelectorAll("*")].flatMap((element) => {
        const style = getComputedStyle(element);
        if (style.animationName === "none" || style.animationDuration === "0s") {
          return [];
        }
        return [`${element.tagName.toLowerCase()} ${style.animationName}`];
      }),
    );

    // Assert: nothing animates, so no motion runs against the preference.
    expect(animated, "a reduced-motion reader still had running animations").toEqual([]);
  });
});

test.describe("the notebook at a 375 px viewport", () => {
  test.use({ viewport: MOBILE_VIEWPORT });

  test("does not scroll horizontally and moves the rail into a drawer", async ({ page }) => {
    // Arrange and act
    await openNotebook(page);

    // Assert: the rail is not a column at this width; its opener is offered instead.
    await expect(page.getByRole("complementary", { name: "Sources and your notes" })).toHaveCount(0);
    const opener = page.getByRole("button", { name: "Open the sources and your notes" });
    await expect(opener).toBeVisible();

    // Assert: the document itself never scrolls sideways.
    const widths = await page.evaluate(() => ({
      scroll: document.documentElement.scrollWidth,
      client: document.documentElement.clientWidth,
    }));
    expect(widths.scroll).toBeLessThanOrEqual(widths.client);

    // Act: the rail opens as a labelled dialog and closes with Escape.
    await opener.click();
    const drawer = page.getByRole("dialog", { name: "Sources and your notes" });
    await expect(drawer).toBeVisible();
    await expect(drawer.getByRole("region", { name: "Your notes" })).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(drawer).toHaveCount(0);
    await expect(opener).toBeFocused();

    // Assert: with the drawer open the document still does not scroll sideways.
    await opener.click();
    const openWidths = await page.evaluate(() => ({
      scroll: document.documentElement.scrollWidth,
      client: document.documentElement.clientWidth,
    }));
    expect(openWidths.scroll).toBeLessThanOrEqual(openWidths.client);
  });

  test("has no axe violation at 375 px, including the rail drawer", async ({ page }) => {
    // Arrange and act
    await openNotebook(page);
    const closed = await new AxeBuilder({ page }).analyze();
    await page.getByRole("button", { name: "Open the sources and your notes" }).click();
    await expect(page.getByRole("dialog", { name: "Sources and your notes" })).toBeVisible();
    const opened = await new AxeBuilder({ page }).analyze();

    // Assert
    expect(
      closed.violations.map((violation) => `${violation.id}(${violation.impact ?? "unknown"})`),
      "the notebook has axe violations at 375 px",
    ).toEqual([]);
    expect(
      opened.violations.map((violation) => `${violation.id}(${violation.impact ?? "unknown"})`),
      "the rail drawer has axe violations at 375 px",
    ).toEqual([]);
  });
});

test("no built bundle inlines a secret or a fixture value", async ({ request }) => {
  // Arrange: the development server serves the entry document the application is built from.
  const document = await request.get("/");
  expect(document.ok()).toBe(true);
  const html = await document.text();

  // Assert: no fixture marker and no session token is in the served document.
  for (const marker of FIXTURE_MARKERS) {
    expect(html).not.toContain(marker);
  }

  // Act: the module graph the entry pulls in is fetched and searched the same way.
  const scripts = [...html.matchAll(/src="([^"]+\.(?:js|tsx?))"/gu)].map((match) => match[1] ?? "");
  expect(scripts.length).toBeGreaterThan(0);
  for (const script of scripts) {
    const response = await request.get(script);
    expect(response.ok()).toBe(true);
    const source = await response.text();
    for (const marker of FIXTURE_MARKERS) {
      expect(source, `${script} inlines ${marker}`).not.toContain(marker);
    }
  }
});
