import AxeBuilder from "@axe-core/playwright";
import { expect, test as base } from "@playwright/test";
import type { ConsoleMessage, Locator, Page } from "@playwright/test";

/**
 * Browser contract of the shell: routes, landmarks, the skip link, keyboard navigation, the
 * not-found page and a clean console.
 *
 * The API answers are stubbed at the HTTP boundary with contract-shaped documents, so the run needs
 * no backend, no database and no provider, and the same assertions hold on a machine and in CI. The
 * page still reaches them only through `src/api/client.ts`, so the client's envelope and metadata
 * handling is exercised; only the server is replaced. Every test is gated on the console: a React
 * warning, a failed module load or an unhandled rejection fails the test instead of being read past.
 */

/** The `/api/v1/meta` document, shaped as the route publishes it (no envelope). */
const STUB_META = {
  schema_version: 1,
  build_id: "roleward/e2e",
  mode: "fixture",
  environment: "dev",
  feature_flags: {
    schema_version: 1,
    dev_fixtures: true,
    live_provider: false,
    streaming_chat: false,
  },
};

/** One synthetic scenario in the dev fixture-list success envelope. */
const STUB_FIXTURES = {
  schema_version: 1,
  status: "complete",
  result: {
    schema_version: 1,
    scenarios: [
      {
        schema_version: 1,
        scenario_id: "backend-01",
        manifest_sha256: "a".repeat(64),
        synthetic: true,
      },
    ],
  },
};

/** Console and page error text observed during one test. */
type ConsoleGate = {
  /** Every console error and uncaught page error reported by the browser. */
  errors: string[];
};

/** One route the accessibility gate covers, with the name used in the test title. */
type AuditedRoute = {
  /** Address to navigate to. */
  path: string;
  /** Readable name of the page, used in the test title. */
  name: string;
  /** Session and data stubs the route needs; absent when the anonymous fixture is enough. */
  prepare?: (page: Page) => Promise<void>;
};

/**
 * The routes the accessibility gate covers.
 *
 * Every page either tree serves is audited, because both shells render landmarks around each one
 * and a defect in the shared banner, skip link or main landmark would otherwise be reported only
 * once. The public pages sit at the root and the workspace pages under `/app` (ADR-016); the
 * protected journey page is audited with a session and a saved journey, so the form's own controls
 * are part of the scan.
 */
const AUDITED_ROUTES: readonly AuditedRoute[] = [
  { path: "/", name: "the public landing page" },
  { path: "/signin", name: "the sign-in page" },
  { path: "/register", name: "the registration page" },
  { path: "/app/contracts", name: "the contracts preview" },
  {
    path: "/app/settings/data",
    name: "the data and privacy page",
    // The page's journey danger zone reads the account's journeys, the one journey and that
    // journey's metadata-only source list, so the audit answers all three rather than letting the
    // dev proxy refuse them and logging a 500 the console gate correctly rejects.
    prepare: stubDataPageJourney,
  },
  { path: "/app/journey", name: "the journey page", prepare: stubSavedJourney },
];

/** The session view the signed-in stubs answer with; the token is synthetic. */
const STUB_SESSION = {
  schema_version: 1,
  owner_id: "owner:01a24276-7600-71e9-a083-f932b7e2d623",
  email: "learner@example.test",
  csrf_token: "csrf-e2e-token",
  expires_at: "2026-12-11T09:30:00Z",
};

/** The failure envelope an anonymous visitor's session read receives. */
const STUB_ANONYMOUS = {
  schema_version: 1,
  status: "failed",
  result: {
    schema_version: 1,
    code: "UNAUTHENTICATED",
    message: "Authentication is required.",
    details: {},
    retryable: false,
  },
};

/**
 * The failure envelope the contract publishes for a record that does not exist.
 *
 * Two routes in this file answer it: the journey detail route for a journey the account has not
 * created yet, and the progress route for a journey with no approved plan version. The latter is
 * the documented absence the journey page reads as its first-start state, not a failure, so both
 * stubs share the one document instead of restating it.
 */
const STUB_NOT_FOUND = {
  schema_version: 1,
  status: "failed",
  result: {
    schema_version: 1,
    code: "NOT_FOUND",
    message: "The requested record is not available.",
    details: {},
    retryable: false,
  },
};

/** Journey identifier every journey stub serves. */
const STUB_JOURNEY_ID = "journey:01a24276-7600-71e9-a083-f932b7e2d623";

/** Constraints as the stubs store them, shaped as the contract publishes them. */
type StubConstraints = {
  schema_version: 1;
  mode: "career_transition" | "interview_sprint";
  starts_on: string;
  duration_weeks: number | null;
  target_date: string | null;
  week_capacity_minutes: number[];
  total_cap_minutes: number | null;
};

/** One journey document the stubs serve and the resumed form reads. */
type StubJourney = {
  schema_version: 1;
  journey_id: string;
  title: string;
  status: string;
  constraints: StubConstraints;
  hours_per_week: number;
  final_week_capacity_minutes: number | null;
  updated_at: string;
  version: number;
};

/** One entry of the journey list, as the summary route publishes it. */
type StubSummary = {
  schema_version: 1;
  journey_id: string;
  title: string;
  status: string;
  mode: "career_transition" | "interview_sprint";
  target_date: string | null;
  hours_per_week: number;
  capacity_minutes: number[];
  updated_at: string;
  version: number;
};

/** The fields of a recorded create or replacement body the stubs act on. */
type StubWrite = {
  mode: "career_transition" | "interview_sprint";
  starts_on: string;
  duration_weeks: number | null;
  target_date: string | null;
  hours_per_week: number;
  total_cap_minutes: number | null;
  expected_version: number | null;
};

/** One write the page sent, kept so a test can assert on the bytes that left the browser. */
type RecordedWrite = {
  method: string;
  headers: Record<string, string>;
  body: unknown;
};

/** The saved journey the accessibility audit resumes. */
const STUB_SAVED_JOURNEY: StubJourney = {
  schema_version: 1,
  journey_id: STUB_JOURNEY_ID,
  title: "Career transition",
  status: "active",
  hours_per_week: 4,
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
  updated_at: "2026-12-04T10:14:00Z",
  version: 1,
};

/** The list entry for the same saved journey. */
const STUB_SAVED_SUMMARY: StubSummary = {
  schema_version: 1,
  journey_id: STUB_JOURNEY_ID,
  title: "Career transition",
  status: "active",
  mode: "career_transition",
  target_date: null,
  hours_per_week: 4,
  capacity_minutes: [240, 240, 240, 240, 240, 240],
  updated_at: "2026-12-04T10:14:00Z",
  version: 1,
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
 * Reports whether a parsed body is a JSON object.
 * @param value Parsed value, still untrusted.
 * @returns True when members may be read from it.
 */
function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/**
 * Reads a recorded write body into the fields the journey stubs need.
 * @param body Parsed request body of a create or replacement.
 * @returns The typed write, with `null` where the body omitted a nullable member.
 */
function readWrite(body: unknown): StubWrite {
  if (!isRecord(body)) {
    throw new Error("the recorded request body was not a JSON object");
  }
  const startsOn = body.starts_on;
  const hours = body.hours_per_week;
  if (typeof startsOn !== "string" || typeof hours !== "number") {
    throw new Error("the recorded request body carried no start date or weekly hours");
  }
  return {
    mode: body.mode === "interview_sprint" ? "interview_sprint" : "career_transition",
    starts_on: startsOn,
    duration_weeks: typeof body.duration_weeks === "number" ? body.duration_weeks : null,
    target_date: typeof body.target_date === "string" ? body.target_date : null,
    hours_per_week: hours,
    total_cap_minutes: typeof body.total_cap_minutes === "number" ? body.total_cap_minutes : null,
    expected_version: typeof body.expected_version === "number" ? body.expected_version : null,
  };
}

/**
 * Builds the journey a duration-bound write commits.
 * @param write The recorded form.
 * @param version Version the write committed.
 * @returns The journey document the detail route would return.
 */
function journeyFrom(write: StubWrite, version: number): StubJourney {
  const weeks = write.duration_weeks;
  if (weeks === null) {
    throw new Error("this stub commits duration-bound journeys only");
  }
  return {
    schema_version: 1,
    journey_id: STUB_JOURNEY_ID,
    title: "Career transition",
    status: "active",
    hours_per_week: write.hours_per_week,
    final_week_capacity_minutes: null,
    constraints: {
      schema_version: 1,
      mode: write.mode,
      starts_on: write.starts_on,
      duration_weeks: weeks,
      target_date: null,
      week_capacity_minutes: Array.from({ length: weeks }, () => write.hours_per_week * 60),
      total_cap_minutes: write.total_cap_minutes,
    },
    updated_at: "2026-12-04T10:16:00Z",
    version,
  };
}

/**
 * Builds the list entry that reports one stored journey.
 * @param journey The stored journey.
 * @param hoursPerWeek Weekly hours the write declared.
 * @returns The list entry.
 */
function summaryFrom(journey: StubJourney, hoursPerWeek: number): StubSummary {
  return {
    schema_version: 1,
    journey_id: journey.journey_id,
    title: journey.title,
    status: journey.status,
    mode: journey.constraints.mode,
    target_date: journey.constraints.target_date,
    hours_per_week: hoursPerWeek,
    capacity_minutes: journey.constraints.week_capacity_minutes,
    updated_at: journey.updated_at,
    version: journey.version,
  };
}

/**
 * The role goal the journey page's start card reads.
 *
 * The card decides whether its one action is enabled from the goal's kind, so a saved journey is
 * answered with the role goal that enables it. The goal is synthetic and carries no target: this
 * suite proves the shell, and the card's own decisions belong to its component test.
 */
const STUB_ROLE_GOAL = {
  schema_version: 1,
  type: "role",
  title: "Backend service engineer",
  outcome: "Design, ship and operate one documented HTTP service.",
  job_snapshot_ref: null,
  template_slug: null,
  template_version: null,
  graph_version: "knowledge-graph/v1",
  version: 1,
  targets: [],
};

/**
 * Answers the session route as a signed-in account.
 * @param page The browser page under test.
 */
async function stubSignedInSession(page: Page): Promise<void> {
  await page.route("**/api/v1/auth/session", (route) =>
    route.fulfill({ json: envelope(STUB_SESSION) }),
  );
}

/**
 * Answers the journey routes with one saved journey and no writes.
 * @param page The browser page under test.
 */
async function stubSavedJourney(page: Page): Promise<void> {
  await stubSignedInSession(page);
  await page.route("**/api/v1/journeys", (route) =>
    route.fulfill({
      json: envelope({ schema_version: 1, journeys: [STUB_SAVED_SUMMARY] }),
    }),
  );
  await page.route("**/api/v1/journeys/journey*", (route) =>
    route.fulfill({ json: envelope(STUB_SAVED_JOURNEY) }),
  );
}

/**
 * Answers the three reads the data page's journey danger zone performs.
 *
 * The source list is the one route in that group with its own document shape, so it is matched
 * before the journey wildcard; an empty list is the honest answer when the fixture journey has no
 * stored source.
 * @param page The browser page under test.
 */
async function stubDataPageJourney(page: Page): Promise<void> {
  await stubSavedJourney(page);
  await page.route("**/api/v1/journeys/journey*/inputs", (route) =>
    route.fulfill({ json: envelope({ schema_version: 1, inputs: [] }) }),
  );
}

/**
 * Presses Tab until one control has focus, failing when it is unreachable.
 *
 * The bound is a reachability assertion, not a timing workaround: a control that cannot be reached
 * within the shell's own focus order is a keyboard defect, and pressing a fixed number of times
 * would hide it.
 * @param page The browser page under test.
 * @param target Control that must receive focus.
 */
async function tabTo(page: Page, target: Locator): Promise<void> {
  for (let presses = 0; presses < 30; presses += 1) {
    const focused = await target.evaluate((element) => element === document.activeElement);
    if (focused) {
      return;
    }
    await page.keyboard.press("Tab");
  }
  throw new Error("the control was not reachable with the Tab key");
}

/**
 * Phrases the disclosure page must never render.
 *
 * The page describes what this build does, so a claim of legal status, certification or a
 * protection it does not provide is a copy defect the browser run must catch, not only the unit
 * test.
 */
const FORBIDDEN_PAGE_PHRASES = [
  "compliant",
  "certified",
  "guaranteed",
  "gdpr",
  "encrypted at rest",
  "secure by design",
] as const;

/**
 * Configuration terms the built-bundle scan forbids, word for word.
 *
 * `tests/security/test_secret_handling.py` greps `frontend/dist` for these four strings, and the
 * disclosure page is the one page that talks about server settings. The browser run asserts the
 * rendered text, so a term that reached the page fails here as well as in the bundle scan.
 */
const FORBIDDEN_PAGE_TERMS = ["VITE_", "ROLEWARD_", "api_key", "Bearer "] as const;

/**
 * Describes axe violations, one line each.
 * @param violations Axe results to report.
 * @returns A readable list including the rule, its impact and the affected node count.
 */
function describeViolations(
  violations: readonly {
    id: string;
    impact?: string | null;
    help: string;
    nodes: readonly unknown[];
  }[],
): string {
  return violations
    .map(
      (violation) =>
        `${violation.id} (${violation.impact ?? "unknown"}): ${violation.help}, ` +
        `${violation.nodes.length} node(s)`,
    )
    .join("\n");
}

/**
 * Reports whether one axe finding is at the impact level this gate blocks on.
 * @param violation One axe violation result.
 * @returns True for `critical` and `serious` findings.
 */
function isBlockingImpact(violation: { impact?: string | null }): boolean {
  return violation.impact === "critical" || violation.impact === "serious";
}

/** Chrome's console text prefix for one failed resource, as the console gate reads it. */
const RESOURCE_FAILURE_PREFIX = "Failed to load resource: the server responded with a status of ";

/** Chrome's console text for a 401 response; every other message still fails the gate. */
const UNAUTHORIZED_RESOURCE_LOG = `${RESOURCE_FAILURE_PREFIX}401 (Unauthorized)`;

/** API prefix of the routes that hang off one journey. */
const JOURNEY_API_PREFIX = "/api/v1/journeys/";

/** Path of the one route whose anonymous answer is a 401 by design. */
const SESSION_PATH = "/api/v1/auth/session";

/**
 * Reports whether one console message is the browser logging the expected anonymous session read.
 *
 * The session route answers an anonymous visitor with 401, and Chrome logs every 4xx response as a
 * console error. Only that exact message, from that exact route, is tolerated: a 401 anywhere else,
 * any other status and every page error still fails the test, so the gate keeps its meaning.
 * @param message Console message reported by the browser.
 * @returns True when the message is the documented anonymous-session log line.
 */
function isExpectedAnonymousSessionLog(message: ConsoleMessage): boolean {
  return (
    message.type() === "error" &&
    message.text() === UNAUTHORIZED_RESOURCE_LOG &&
    message.location().url.endsWith(SESSION_PATH)
  );
}

/**
 * Reports whether one console message is the browser logging a plan-less journey's progress read.
 *
 * The journey page reads the journey's next action, and a journey with no approved plan version is
 * answered `404 NOT_FOUND` by design: that is the documented absence the page renders as its
 * first-start state rather than as a failure. Chrome logs that response as a console error, so the
 * one line is tolerated for the progress route alone. The match is exact — the resource-failure
 * text, the `404 (Not Found)` status and the route's own path: any other status, any other route
 * and every page error still fails the gate.
 * @param message Console message reported by the browser.
 * @returns True when the message is the documented plan-less progress read's log line.
 */
function isPlanlessProgressResourceLog(message: ConsoleMessage): boolean {
  if (message.type() !== "error" || !message.text().startsWith(RESOURCE_FAILURE_PREFIX)) {
    return false;
  }
  if (!message.text().includes("404 (Not Found)")) {
    return false;
  }
  const url = message.location().url;
  return url.includes(JOURNEY_API_PREFIX) && url.endsWith("/progress");
}

/**
 * Attaches the console gate and the API stubs before the page is used.
 *
 * The fixture is automatic: no test may opt out of the clean-console requirement, and a failure is
 * reported with the collected messages rather than as a bare assertion.
 * @param page The browser page under test.
 * @param gate Mutable message list asserted when the test finishes.
 * @param runTest Playwright's fixture callback that runs the test body.
 */
async function preparePage(
  page: Page,
  gate: ConsoleGate,
  runTest: (value: ConsoleGate) => Promise<void>,
): Promise<void> {
  page.on("console", (message) => {
    if (
      message.type() === "error" &&
      !isExpectedAnonymousSessionLog(message) &&
      !isPlanlessProgressResourceLog(message)
    ) {
      gate.errors.push(`console: ${message.text()}`);
    }
  });
  page.on("pageerror", (error) => {
    gate.errors.push(`page error: ${error.message}`);
  });
  await page.route("**/api/v1/meta", (route) => route.fulfill({ json: STUB_META }));
  await page.route("**/api/v1/dev/fixtures", (route) => route.fulfill({ json: STUB_FIXTURES }));
  await page.route("**/api/v1/auth/session", (route) =>
    route.fulfill({ status: 401, json: STUB_ANONYMOUS }),
  );
  // The journey page's start card reads the journey's goal kind, which decides whether its one
  // action is enabled. Every shell test that opens that page is answered with a role goal, so the
  // action it renders is the enabled one; the card's own decisions per kind belong to its component
  // test, and a test that needs another answer registers it after this one, which Playwright
  // matches first.
  await page.route("**/api/v1/journeys/*/goal", (route) =>
    route.fulfill({ json: envelope(STUB_ROLE_GOAL) }),
  );
  // The journey page also reads the journey's next action, which decides between the recommendation
  // and the first-start card. Every journey this suite saves has no approved plan version, so the
  // read is answered with the route's documented `NOT_FOUND` and each shell test sees the
  // first-start layout it asserts. The stub sits here rather than in one test's helper because
  // three tests build the journey routes themselves; a test that needs a report registers its own
  // route after this one, which Playwright matches first.
  await page.route("**/api/v1/journeys/*/progress", (route) =>
    route.fulfill({ status: 404, json: STUB_NOT_FOUND }),
  );
  await runTest(gate);
  expect(gate.errors, "the page reported console or page errors").toEqual([]);
}

const test = base.extend<{ consoleGate: ConsoleGate }>({
  consoleGate: [
    async ({ page }, use) => {
      await preparePage(page, { errors: [] }, use);
    },
    { auto: true },
  ],
});

test("the public landing page renders its heading and both calls to action with no API request", async ({
  page,
}) => {
  // Arrange: every `/api/` request the page makes is collected before the address is opened, so the
  // assertion below is about what the page did and not about what a stub answered. Only the API
  // prefix counts: the development server also serves source modules from paths such as
  // `/src/api/client.ts`, and those are the page's own code, not a request to the service.
  const apiRequests: string[] = [];
  page.on("request", (request) => {
    if (new URL(request.url()).pathname.startsWith("/api/")) {
      apiRequests.push(request.url());
    }
  });

  // Act
  await page.goto("/");

  // Assert: one heading, the shell's landmarks, and both calls to action.
  await expect(page.getByRole("heading", { level: 1, name: "Roleward" })).toBeVisible();
  await expect(page.getByRole("heading", { level: 1 })).toHaveCount(1);
  await expect(page.getByRole("banner")).toBeVisible();
  await expect(page.getByRole("main")).toBeVisible();
  await expect(page.getByRole("link", { name: "Sign in" })).toBeVisible();
  await expect(page.getByRole("link", { name: "Create an account" })).toBeVisible();
  await expect(page.getByRole("main")).toContainText("timed learning plan");
  // The wordmark is the way back to `/`, and the public tree has no session-aware navigation.
  await expect(page.getByRole("link", { name: "Roleward" })).toBeVisible();
  await expect(page.getByRole("navigation", { name: "Main" })).toHaveCount(0);

  // Assert: the public page issued no request to the API at all, which is the boundary this move
  // exists to create. The list holds URLs, so a failure names what was asked for and by which page.
  expect(apiRequests, "the public landing page issued an API request").toEqual([]);
});

test("the contracts preview shows fixture metadata through the typed client", async ({ page }) => {
  // Act
  await page.goto("/app/contracts");

  // Assert
  await expect(page.getByRole("heading", { level: 1, name: "Contracts preview" })).toBeVisible();
  await expect(page.getByRole("heading", { level: 2, name: "Frozen scenarios" })).toBeVisible();
  await expect(page.getByRole("heading", { level: 3, name: "backend-01" })).toBeVisible();
  await expect(page.getByText("a".repeat(64))).toBeVisible();
  await expect(page.getByText(/no real data/i)).toBeVisible();
  await expect(page.getByRole("banner")).toBeVisible();
  await expect(page.getByRole("navigation", { name: "Main" })).toBeVisible();
});

test("the skip link is the first tab stop and moves focus to the main landmark", async ({ page }) => {
  // Arrange
  await page.goto("/");

  // Act
  await page.keyboard.press("Tab");

  // Assert
  await expect(page.getByRole("link", { name: "Skip to main content" })).toBeFocused();

  // Act
  await page.keyboard.press("Enter");

  // Assert
  await expect(page.getByRole("main")).toBeFocused();
});

test("keyboard-only navigation leaves the workspace for the public landing page", async ({
  page,
}) => {
  // Arrange: the workspace shell's first navigation entry is the way back to the public tree.
  await page.goto("/app/contracts");
  const start = page.getByRole("link", { name: "Start", exact: true });
  const skipLink = page.getByRole("link", { name: "Skip to main content" });

  // Act: one Tab reaches the skip link, which stays the document's first focusable element.
  await page.keyboard.press("Tab");
  await expect(skipLink).toBeFocused();
  await page.keyboard.press("Tab");

  // Assert: the banner's build-metadata disclosure is the stop immediately after the skip link. It
  // is keyboard operable where it sits rather than a decorative badge, so the order that places it
  // in front of the navigation is asserted instead of being tabbed past unremarked.
  const metadata = page.getByRole("banner").locator("summary");
  await expect(metadata).toBeVisible();
  await expect(metadata).toBeFocused();

  // Act: the Start entry is reachable from there; the walk asserts reachability, not an index.
  await tabTo(page, start);

  // Assert
  await expect(start).toBeFocused();

  // Act
  await page.keyboard.press("Enter");

  // Assert: the public landing page answers at the root address, with its own shell.
  await expect(page.getByRole("heading", { level: 1, name: "Roleward" })).toBeVisible();
  await expect(page).toHaveURL(/\/$/);
  await expect(page.getByRole("navigation", { name: "Main" })).toHaveCount(0);
});

test("keyboard-only navigation reaches the data and privacy page", async ({ page }) => {
  // Arrange: the destination page reads the account's journeys for its deletion controls, so those
  // reads are answered here rather than left to the dev proxy, whose refusal the console gate
  // rejects. Without them the failure lands in the same tick as the test's last assertion, which is
  // why it surfaced as an intermittent console error rather than a caught one.
  await stubDataPageJourney(page);
  await page.goto("/app/contracts");
  const dataLink = page.getByRole("link", { name: "Data and privacy" });

  // Act: the walk starts at the skip link and crosses the banner's disclosure and the navigation's
  // grouped entries. It counts no presses: reaching the control is the contract, and a fixed count
  // would fail on the shell's structure rather than on a keyboard defect.
  await page.keyboard.press("Tab");
  await tabTo(page, dataLink);

  // Assert
  await expect(dataLink).toBeFocused();

  // Act
  await page.keyboard.press("Enter");

  // Assert
  await expect(page.getByRole("heading", { level: 1, name: "Data and privacy" })).toBeVisible();
  await expect(page).toHaveURL(/\/app\/settings\/data$/);
});

test("the data and privacy page states its disclosures and offers the account control", async ({
  page,
}) => {
  // Arrange: the page is static, but the account control it now mounts reads the account's own
  // journeys to derive the generation, so that one read is answered here.
  await stubSignedInSession(page);
  await page.route("**/api/v1/journeys", (route) =>
    route.fulfill({ json: envelope({ schema_version: 1, journeys: [] }) }),
  );

  // Act
  await page.goto("/app/settings/data");

  // Assert
  await expect(page.getByRole("heading", { level: 1, name: "Data and privacy" })).toBeVisible();
  // Five disclosures, the account deletion region below them and the journey danger zone B5.04
  // mounts beside it. The count is scoped to the page's own landmark: the shell labels its
  // navigation groups with `h2` as well, and those three labels are not sections of this page.
  await expect(page.getByRole("main").getByRole("heading", { level: 2 })).toHaveCount(7);
  await expect(page.getByRole("link", { name: "Data and privacy" })).toHaveAttribute(
    "aria-current",
    "page",
  );
  await expect(
    page.getByText(/nothing schedules it, so nothing is deleted on a timer/i),
  ).toBeVisible();
  // The availability copy names the controls this build has; the deletion is reachable but is a
  // two-step control whose opening action is never the default focus, which is what keeps it from
  // being a dark pattern rather than merely absent.
  const controls = page.getByRole("region", { name: "Export and deletion controls" });
  // Journey deletion is no longer "not available": the danger zone exists and states what it keeps.
  await expect(controls.getByText(/deleting one journey is available/i)).toBeVisible();
  await expect(
    controls.getByText(/renders an approved plan version as\s+one Markdown note/i),
  ).toBeVisible();
  await expect(page.getByText(/one active journey/i)).toBeVisible();
  const account = page.getByRole("region", { name: "Delete your account" });
  const opener = account.getByRole("button", { name: "Open the deletion confirmation" });
  await expect(opener).toBeVisible();
  // One control in the region, and it opens a separate step rather than deleting anything.
  await expect(account.getByRole("button")).toHaveCount(1);
  await expect(opener).not.toBeFocused();

  // H5's opt-in local sink is disclosed as it exists: off by default, one allowlisted JSON line per
  // event, and a 30-day helper no scheduler calls. The stale "nothing is recorded" copy must be gone.
  await expect(page.getByText(/no event file is created/i)).toBeVisible();
  await expect(page.getByText(/one JSON object per line/i)).toBeVisible();
  await expect(page.getByText(/no scheduler calls it/i)).toBeVisible();
  await expect(page.getByText(/telemetry is not recorded at all yet/i)).toHaveCount(0);

  // The rendered copy must not claim a legal status or a protection this build does not provide.
  const rendered = (await page.locator("body").innerText()).toLowerCase();
  for (const phrase of FORBIDDEN_PAGE_PHRASES) {
    expect(rendered, `the page must not render "${phrase}"`).not.toContain(phrase);
  }

  // Nor may it name a server setting or carry a credential shape the bundle scan forbids.
  const markup = await page.locator("body").innerHTML();
  for (const term of FORBIDDEN_PAGE_TERMS) {
    expect(rendered, `the page must not render "${term}"`).not.toContain(term.toLowerCase());
    expect(markup, `the page must not carry "${term}" in its markup`).not.toContain(term);
  }
});

test("an unknown public address renders the not-found page inside the public shell", async ({
  page,
}) => {
  // Act
  await page.goto("/not-a-route");

  // Assert: the public shell's landmarks, one heading, and the way back to `/`.
  await expect(page.getByRole("heading", { level: 1, name: "Page not found" })).toBeVisible();
  await expect(page.getByRole("link", { name: "Go to the start page" })).toBeVisible();
  await expect(page.getByRole("banner")).toBeVisible();
  await expect(page.getByRole("main")).toBeVisible();
  await expect(page.getByRole("main")).toContainText("/app");
  await expect(page.getByRole("navigation", { name: "Main" })).toHaveCount(0);
});

test("an unknown workspace address renders the not-found page inside the shell", async ({
  page,
}) => {
  // Act
  await page.goto("/app/not-a-route");

  // Assert: the workspace shell keeps its navigation and landmarks around the not-found page.
  await expect(page.getByRole("heading", { level: 1, name: "Page not found" })).toBeVisible();
  await expect(page.getByRole("link", { name: "Go to the start page" })).toBeVisible();
  await expect(page.getByRole("banner")).toBeVisible();
  await expect(page.getByRole("navigation", { name: "Main" })).toBeVisible();
  await expect(page.getByRole("main")).toBeVisible();
});

for (const route of AUDITED_ROUTES) {
  test(`${route.name} has no critical or serious axe violations`, async ({ page }) => {
    // Arrange: the route is rendered and its heading has settled before the audit runs.
    await route.prepare?.(page);
    await page.goto(route.path);
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();

    // Act: audit the whole rendered page with axe's default rule set; no part of the document is
    // excluded from the context and no rule is disabled.
    const results = await new AxeBuilder({ page }).analyze();

    // A finding below the blocking threshold is not a pass and is not dropped: it is printed and
    // attached to the test report, so an accessibility regression stays visible while only
    // critical and serious findings fail the run.
    const advisory = results.violations.filter((violation) => !isBlockingImpact(violation));
    if (advisory.length > 0) {
      const description =
        `axe reported ${advisory.length} non-blocking violation(s) on ${route.path}:\n` +
        describeViolations(advisory);
      console.info(description);
      test.info().annotations.push({ type: "axe", description });
    }

    // Assert: anything critical or serious blocks the build, listed rule by rule.
    const blocking = results.violations.filter(isBlockingImpact);
    expect(
      blocking,
      `axe reported blocking violations on ${route.path}:\n${describeViolations(blocking)}`,
    ).toEqual([]);
  });
}

test("a learner creates, autosaves and resumes a journey across navigation", async ({ page }) => {
  // Arrange: the session is anonymous until the sign-in request succeeds, and the journey server
  // keeps what a write committed so a reload can resume it.
  let signedIn = false;
  const writes: RecordedWrite[] = [];
  let journey: StubJourney | null = null;
  let summary: StubSummary | null = null;

  await page.route("**/api/v1/auth/session", (route) =>
    route.fulfill(
      signedIn ? { json: envelope(STUB_SESSION) } : { status: 401, json: STUB_ANONYMOUS },
    ),
  );
  await page.route("**/api/v1/auth/login", async (route) => {
    signedIn = true;
    await route.fulfill({ json: envelope(STUB_SESSION) });
  });
  await page.route("**/api/v1/journeys", async (route) => {
    const request = route.request();
    if (request.method() === "POST") {
      const body: unknown = request.postDataJSON();
      writes.push({ method: "POST", headers: request.headers(), body });
      const write = readWrite(body);
      journey = journeyFrom(write, 1);
      summary = summaryFrom(journey, write.hours_per_week);
      await route.fulfill({ status: 201, json: envelope(journey) });
      return;
    }
    await route.fulfill({
      json: envelope({ schema_version: 1, journeys: summary === null ? [] : [summary] }),
    });
  });
  await page.route("**/api/v1/journeys/journey*", async (route) => {
    const request = route.request();
    if (request.method() === "PATCH") {
      const body: unknown = request.postDataJSON();
      writes.push({ method: "PATCH", headers: request.headers(), body });
      const stored = journey;
      if (stored === null) {
        throw new Error("the replacement arrived before the journey existed");
      }
      const write = readWrite(body);
      journey = journeyFrom(write, stored.version + 1);
      summary = summaryFrom(journey, write.hours_per_week);
      await route.fulfill({ json: envelope(journey) });
      return;
    }
    if (journey === null) {
      await route.fulfill({ status: 404, json: STUB_NOT_FOUND });
      return;
    }
    await route.fulfill({ json: envelope(journey) });
  });

  // Act: an anonymous visit to the protected page is sent to sign in.
  await page.goto("/app/journey");
  await expect(page.getByRole("heading", { level: 1, name: "Sign in" })).toBeVisible();
  await page.getByLabel("Email address").fill("learner@example.test");
  await page.getByLabel("Password").fill("synthetic passphrase 12");
  await page.getByRole("button", { name: "Sign in" }).click();

  // Assert: signing in returned to the page that sent the visitor here.
  await expect(page.getByRole("heading", { level: 1, name: "Journey" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Create journey" })).toBeVisible();

  // Act: the learner fills the constraint form and creates the journey.
  await page.getByLabel("Duration (weeks)").fill("6");
  await page.getByLabel("Hours per week").fill("4");
  await page.getByRole("button", { name: "Create journey" }).click();
  await expect(page.getByText(/Saved at \d{2}:\d{2} \(version 1\)/)).toBeVisible();

  // Assert: the create carried the documented body and both required headers.
  const create = writes.find((write) => write.method === "POST");
  expect(create).toBeDefined();
  expect(create?.body).toEqual({
    mode: "career_transition",
    starts_on: expect.stringMatching(/^\d{4}-\d{2}-\d{2}$/),
    duration_weeks: 6,
    target_date: null,
    final_week_capacity_minutes: null,
    hours_per_week: 4,
    total_cap_minutes: null,
  });
  expect(create?.headers["x-csrf-token"]).toBe(STUB_SESSION.csrf_token);
  expect(create?.headers["idempotency-key"]).toMatch(
    /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/,
  );

  // Assert: in-app navigation resumes the created journey while the same cache is still mounted.
  await page.getByRole("link", { name: "Contracts preview", exact: true }).click();
  await page.getByRole("link", { name: "Journey", exact: true }).click();
  await expect(page.getByText(/Resuming your journey/)).toBeVisible();
  await expect(page.getByLabel("Hours per week")).toHaveValue("4");

  // Act: a reload restores the session through the session route and resumes the saved journey.
  await page.reload();
  await expect(page.getByText(/Resuming your journey/)).toBeVisible();
  await expect(page.getByLabel("Duration (weeks)")).toHaveValue("6");
  await expect(page.getByLabel("Hours per week")).toHaveValue("4");

  // Act: one field changes, and the debounced autosave sends the whole form.
  await page.getByLabel("Hours per week").fill("5");
  await expect(page.getByText(/Saved at \d{2}:\d{2} \(version 2\)/)).toBeVisible();

  // Assert: the replacement asserted the version it read and proved the session again.
  const patch = writes.find((write) => write.method === "PATCH");
  expect(patch).toBeDefined();
  if (patch === undefined) {
    throw new Error("the replacement was not recorded");
  }
  const replacement = readWrite(patch.body);
  expect(replacement.expected_version).toBe(1);
  expect(replacement.hours_per_week).toBe(5);
  expect(patch.headers["x-csrf-token"]).toBe(STUB_SESSION.csrf_token);
  expect(patch.headers["idempotency-key"]).toMatch(
    /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/,
  );

  // Assert: returning to the page uses the autosaved hours and version.
  await page.getByRole("link", { name: "Contracts preview", exact: true }).click();
  await page.getByRole("link", { name: "Journey", exact: true }).click();
  await expect(page.getByLabel("Hours per week")).toHaveValue("5");
  await expect(page.getByText(/Saved at \d{2}:\d{2} \(version 2\)/)).toBeVisible();
});

test("signing out clears the session and protects the journey page again", async ({ page }) => {
  // Arrange: a signed-in session that ends when the sign-out request arrives.
  let signedIn = true;
  let logoutHeaders: Record<string, string> | null = null;
  await page.route("**/api/v1/auth/session", (route) =>
    route.fulfill(
      signedIn ? { json: envelope(STUB_SESSION) } : { status: 401, json: STUB_ANONYMOUS },
    ),
  );
  await page.route("**/api/v1/auth/logout", async (route) => {
    logoutHeaders = route.request().headers();
    signedIn = false;
    await route.fulfill({ json: envelope({ schema_version: 1, logged_out: true }) });
  });
  await page.route("**/api/v1/journeys", (route) =>
    route.fulfill({ json: envelope({ schema_version: 1, journeys: [STUB_SAVED_SUMMARY] }) }),
  );
  await page.route("**/api/v1/journeys/journey*", (route) =>
    route.fulfill({ json: envelope(STUB_SAVED_JOURNEY) }),
  );

  // Act
  await page.goto("/app/journey");
  await expect(page.getByText(/Resuming your journey/)).toBeVisible();
  await page.getByRole("button", { name: "Sign out" }).click();

  // Assert: the logout proved the session, and the shell now shows the sign-in form.
  await expect(page.getByRole("heading", { level: 1, name: "Sign in" })).toBeVisible();
  expect(logoutHeaders?.["x-csrf-token"]).toBe(STUB_SESSION.csrf_token);

  // Act: the visitor asks for the protected page again.
  await page.goto("/app/journey");

  // Assert: the cleared session is refused, so the journey is not shown.
  await expect(page.getByRole("heading", { level: 1, name: "Sign in" })).toBeVisible();
  await expect(page.getByRole("heading", { level: 1, name: "Journey" })).toHaveCount(0);
});

test("creates a journey with the keyboard alone", async ({ page }) => {
  // Arrange: an anonymous session that signs in, and an empty journey list.
  let signedIn = false;
  let journey: StubJourney | null = null;
  await page.route("**/api/v1/auth/session", (route) =>
    route.fulfill(
      signedIn ? { json: envelope(STUB_SESSION) } : { status: 401, json: STUB_ANONYMOUS },
    ),
  );
  await page.route("**/api/v1/auth/login", async (route) => {
    signedIn = true;
    await route.fulfill({ json: envelope(STUB_SESSION) });
  });
  await page.route("**/api/v1/journeys", async (route) => {
    const request = route.request();
    if (request.method() === "POST") {
      journey = journeyFrom(readWrite(request.postDataJSON()), 1);
      await route.fulfill({ status: 201, json: envelope(journey) });
      return;
    }
    await route.fulfill({
      json: envelope({ schema_version: 1, journeys: journey === null ? [] : [summaryFrom(journey, 4)] }),
    });
  });

  // Act: every step is keyboard-only, starting from the protected page.
  await page.goto("/app/journey");
  await tabTo(page, page.getByLabel("Email address"));
  await page.keyboard.type("learner@example.test");
  await tabTo(page, page.getByLabel("Password"));
  await page.keyboard.type("synthetic passphrase 12");
  await tabTo(page, page.getByRole("button", { name: "Sign in" }));
  await page.keyboard.press("Enter");

  // Assert: the sign-in returned to the journey form.
  await expect(page.getByRole("heading", { level: 1, name: "Journey" })).toBeVisible();

  // Act
  await tabTo(page, page.getByLabel("Duration (weeks)"));
  await page.keyboard.type("6");
  await tabTo(page, page.getByLabel("Hours per week"));
  await page.keyboard.type("4");
  await tabTo(page, page.getByRole("button", { name: "Create journey" }));
  await page.keyboard.press("Enter");

  // Assert: the keyboard path created the journey and reported the saved version.
  await expect(page.getByText(/Saved at \d{2}:\d{2} \(version 1\)/)).toBeVisible();
  await expect(page.getByRole("button", { name: "Create journey" })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Save now" })).toBeVisible();
});
