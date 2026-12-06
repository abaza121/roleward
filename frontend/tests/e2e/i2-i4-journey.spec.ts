import AxeBuilder from "@axe-core/playwright";
import { expect, test as base } from "@playwright/test";
import type { Browser, ConsoleMessage, Locator, Page } from "@playwright/test";
import { startApiServer } from "./fixtures/api-server";
import type { ApiServer } from "./fixtures/api-server";

/**
 * The I2–I4 browser journey against the real mounted API, plus axe at every new route and a
 * keyboard-only pass.
 *
 * The suite starts the fixture-mode application itself (see `fixtures/api-server.ts`): a temporary
 * migrated database, a temporary storage path and the loopback server the Vite proxy targets. No
 * response is stubbed, so the pages and the mounted routes are proven together, and the only network
 * traffic is loopback. The frozen `backend-01` posting and experience text are read from the dev
 * fixture route and typed into the forms, so the suite holds no second copy of the corpus.
 *
 * Every test is gated on the console: a console error, an uncaught page error or a failed request
 * fails the test unless it is one of the refusals named below.
 *
 * **Journey steps not driven in this dispatch.** The card's journey is driven here through the
 * interface as far as this tree allows, and the steps that remain are named with their cause. No
 * test in this file asserts that a pending step is unreachable and no response is stubbed: the
 * suite stops in front of the step it cannot pass.
 *
 * 3 — review the gap and accept it. The gap read and the decision form are driven, but the decision
 * is not sent: the review page mints the first profile identifier with `crypto.randomUUID()`, a UUID
 * v4, while the contract's `ProfileId` grammar is `profile:<uuid7>`. The mounted route answers
 * `422 INVALID_DOCUMENT` with `details.field` = `body.profile_id` and `retryable` false, and the form
 * reports "The request does not satisfy the API contract." A fresh account's first gap decision is
 * therefore refused until F-WEB-08 repairs the mint, which the page's own docblock already promises
 * as a uuid7.
 *
 * 4 to 10 — pending W.01b. W.01b adds the plan-generation control and client call and is merged into
 * the milestone branch after this lane's base commit, so this tree still has no way to generate a
 * plan: `/journey/notebook` begins at `readJourneyProgress`, which answers `NOT_FOUND` until a plan
 * version is approved, so the rest of the chain cannot start. The follow-up run drives these steps
 * after the lane syncs:
 *
 * 4 — generate the plan, read the draft, the weekly table and uncovered objectives, approve it.
 * 5 — prepare the pack, materialise the lesson, read the rubric, start the session.
 * 6 — inspect a citation and read the exact stored passage through the source inspector.
 * 7 — submit the initial, assisted and independent attempts.
 * 8 — read the per-criterion judgements and the evidence change on progress and readiness.
 * 9 — reload the notebook and confirm the session resumes with the last exchange and its draft.
 * 10 — download the export and assert `obsidian.md` and its eight sections.
 *
 * Steps 1 and 2 (register, journey, the frozen intake, both analyses through their polling states)
 * and step 11 (account deletion, the receipt and the no-retrieval proof) are driven through the
 * interface below, together with axe at all seven new routes and the keyboard pass.
 */

/** One synthetic account: an invented address and passphrase, never a real person. */
type SyntheticAccount = {
  /** Invented address on the reserved `.test` domain. */
  readonly email: string;
  /** Invented passphrase, long enough for the server's policy and stored only as a hash. */
  readonly password: string;
};

/** The shell account the accessibility and keyboard passes use, created once before they run. */
const SHELL_ACCOUNT: SyntheticAccount = {
  email: "shell.learner@example.test",
  password: "synthetic-passphrase-one",
};

/** The account whose journey the full journey test drives and then deletes. */
const JOURNEY_ACCOUNT: SyntheticAccount = {
  email: "journey.learner@example.test",
  password: "synthetic-passphrase-two",
};

/** Frozen scenario the intake and review steps load, as the dev fixture route labels it. */
const SCENARIO_ID = "backend-01";

/** Path of the dev fixture route that serves the frozen scenario's typed inputs. */
const FIXTURE_PATH = `/api/v1/dev/fixtures/${SCENARIO_ID}`;

/** The note the learner states with their acceptance; it is self-report, never an assessment. */
const ACCEPTANCE_NOTE =
  "Accepted for this synthetic scenario: the analysis's statement stays as it is, and nothing in " +
  "my recorded experience contradicts it.";

/** Study weeks the synthetic journey is created with, matching the frozen scenario's horizon. */
const STUDY_WEEKS = "8";

/** Weekly study hours the synthetic journey is created with (`600` minutes per week). */
const WEEKLY_HOURS = "10";

/** Total study cap in hours, matching the frozen scenario's `4800` minutes. */
const TOTAL_CAP_HOURS = "80";

/** One route the accessibility gate audits, with the heading its page states. */
type AuditedRoute = {
  /** Address the page is served at. */
  readonly path: string;
  /** Label of the navigation entry and the page's own top-level heading. */
  readonly label: string;
  /** Text the reachable state of this page renders, waited for before axe scans it. */
  readonly readyText: string;
  /** First control the keyboard reaches after the heading, or null when the page offers none. */
  readonly firstControl: string | null;
};

/**
 * The seven routes this milestone introduced, in the order the navigation lists them.
 *
 * Each is audited signed in, on a journey whose plan version is not approved yet, which is the state
 * W.01b's generate action will fill. The scan itself covers the whole rendered page with axe's default
 * rule set: no rule is disabled, no selector is excluded and no impact level is filtered, so a
 * violation at any impact fails the test.
 */
const AUDITED_ROUTES: readonly AuditedRoute[] = [
  {
    path: "/journey/plan",
    label: "Plan",
    readyText: "No plan version is filed yet",
    firstControl: null,
  },
  {
    path: "/journey/notebook",
    label: "Notebook and tutor",
    readyText: "The notebook could not be built",
    firstControl: "Try the four steps again",
  },
  {
    path: "/journey/assessment",
    label: "Assess your work",
    readyText: "Open this assessment from the lesson",
    firstControl: "Back to your journey",
  },
  {
    path: "/journey/progress",
    label: "Progress",
    readyText: "No approved plan to read progress from",
    firstControl: "Read progress again",
  },
  {
    path: "/journey/readiness",
    label: "Readiness",
    readyText: "No approved plan to report on",
    firstControl: "Read the report again",
  },
  {
    path: "/journey/export",
    label: "Export",
    readyText: "No export to render for this plan version",
    firstControl: null,
  },
  {
    path: "/settings/data",
    label: "Data and privacy",
    readyText: "Delete your account",
    firstControl: "Go to the account deletion control",
  },
];

/** Console and page error text observed during one test. */
type ConsoleGate = {
  /** Every console error and uncaught page error reported by the browser. */
  readonly errors: string[];
};

/** `console.error` text a browser prints for one failed resource, as the gate expects it. */
const RESOURCE_FAILURE_PREFIX = "Failed to load resource: the server responded with a status of ";

/** `console.error` text of the anonymous session read, which the server answers `401` by design. */
const ANONYMOUS_SESSION_LOG = `${RESOURCE_FAILURE_PREFIX}401 (Unauthorized)`;

/** Path of the session route whose anonymous answer is a `401`, exactly as the shell documents. */
const SESSION_PATH = "/api/v1/auth/session";

/**
 * Reports the anonymous session read the shell provokes on every signed-out page.
 *
 * A visitor who has not signed in yet has no session, so the route answers `401` by design and the
 * browser logs it; this is the one refusal the shell's own suite already names. Every other status,
 * path and message stays an error.
 * @param message Console message the page reported.
 * @returns True when the message is the session route's documented anonymous answer.
 */
function isAnonymousSessionLog(message: ConsoleMessage): boolean {
  return (
    message.type() === "error" &&
    message.text() === ANONYMOUS_SESSION_LOG &&
    message.location().url.endsWith(SESSION_PATH)
  );
}

/**
 * Reports the refusals this suite provokes on purpose while W.01b is pending.
 *
 * The plan-dependent pages read their routes honestly on a journey with no approved plan: the
 * progress, readiness and export reads answer `404 NOT_FOUND`, and the notebook page reads both its
 * own document and the progress step that starts the bootstrap. The browser logs each such response
 * at error level, so these four are named here; any other failed resource, any other status and any
 * other path stays a console error.
 * @param message Console message the page reported.
 * @returns True when the message is a 404 resource log for one of the pending-plan routes.
 */
function isPendingPlanResourceLog(message: ConsoleMessage): boolean {
  if (message.type() !== "error" || !message.text().startsWith(RESOURCE_FAILURE_PREFIX)) {
    return false;
  }
  if (!message.text().includes("404 (Not Found)")) {
    return false;
  }
  const url = message.location().url;
  return (
    url.includes("/api/v1/journeys/") &&
    (url.endsWith("/progress") ||
      url.endsWith("/readiness") ||
      url.endsWith("/export") ||
      url.endsWith("/notebook"))
  );
}

/**
 * Reports the refusals this suite provokes on purpose.
 *
 * The deletion removes the account and its sessions, and the page then signs the browser out: the
 * logout call it makes carries a session the deletion already removed, so the route answers `401`
 * and the browser logs it. That one call is named here; every other page-issued refusal stays an
 * error.
 * @param message Console message the page reported.
 * @returns True when the message is the post-deletion logout's `401`.
 */
function isProvokedPageRefusal(message: ConsoleMessage): boolean {
  return (
    message.type() === "error" &&
    message.text() === `${RESOURCE_FAILURE_PREFIX}401 (Unauthorized)` &&
    message.location().url.endsWith("/api/v1/auth/logout")
  );
}

/**
 * Attaches the console gate before a test's page is used.
 *
 * A message is collected unless it is a refusal this suite names. The collected list is asserted
 * empty when the test finishes, so the failure reports every message rather than a bare assertion.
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
      !isPendingPlanResourceLog(message) &&
      !isAnonymousSessionLog(message) &&
      !isProvokedPageRefusal(message)
    ) {
      gate.errors.push(`console: ${message.text()} (${message.location().url})`);
    }
  });
  page.on("pageerror", (error) => {
    gate.errors.push(`page error: ${error.message}`);
  });
  page.on("requestfailed", (request) => {
    // A page that cancels a read while an effect is cleaned up produces `net::ERR_ABORTED`; React
    // remounts one effect under `StrictMode`, so the first read of several pages is cancelled. An
    // abort is neither a console error nor a failed response, and every other failure text stays an
    // error in the list.
    if (request.failure()?.errorText === "net::ERR_ABORTED") {
      return;
    }
    gate.errors.push(
      `failed request: ${request.method()} ${request.url()} ${request.failure()?.errorText ?? ""}`,
    );
  });
  await runTest(gate);
  expect(gate.errors, "the page reported console, page or request errors").toEqual([]);
}

/** The extended test whose every page is console-gated. */
const test = base.extend<{ consoleGate: ConsoleGate }>({
  consoleGate: [
    async ({ page }, use) => {
      await preparePage(page, { errors: [] }, use);
    },
    { auto: true },
  ],
});

/**
 * The two frozen texts this suite types into the intake form.
 *
 * The route's envelope is read as `unknown` first and narrowed here, so a response that is not the
 * documented shape is refused rather than read as an absent field. Only the members the journey
 * consumes are proven: the envelope's discriminant and the two texts.
 */
type ScenarioPayload = {
  /** Frozen advert text the intake form stores as the job input. */
  readonly jobText: string;
  /** Frozen experience text the intake form stores as the candidate input. */
  readonly candidateText: string;
};

/**
 * Reads one untyped member as a record without trusting its meaning.
 * @param value Member of an untyped document.
 * @returns True when the value is a plain object.
 */
function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/**
 * Narrows the dev fixture envelope to the two texts the journey types into the forms.
 *
 * Only the members the suite consumes are proven: the envelope's `complete` discriminant and the
 * two text fields. A changed fixture route fails here with a sentence naming what was missing, and
 * no second copy of the corpus exists in this file.
 * @param document Response body as parsed JSON, still untrusted.
 * @returns The frozen advert and experience text.
 * @throws Error If the body is not the documented envelope or either text is absent.
 */
function scenarioPayloadOf(document: unknown): ScenarioPayload {
  if (!isRecord(document) || document["status"] !== "complete" || !isRecord(document["result"])) {
    throw new Error(`The dev fixture route did not answer with the success envelope: ${FIXTURE_PATH}`);
  }
  const result = document["result"];
  const jobText = result["job_text"];
  const candidateText = result["candidate_text"];
  if (typeof jobText !== "string" || jobText.trim() === "") {
    throw new Error(`The dev fixture route published no job text for ${SCENARIO_ID}`);
  }
  if (typeof candidateText !== "string" || candidateText.trim() === "") {
    throw new Error(`The dev fixture route published no candidate text for ${SCENARIO_ID}`);
  }
  return { jobText, candidateText };
}

/**
 * Registers one synthetic account through the form and waits for the protected page it lands on.
 * @param page Page under test.
 * @param account Synthetic address and passphrase to register.
 */
async function registerAccount(page: Page, account: SyntheticAccount): Promise<void> {
  await page.goto("/register");
  await page.getByLabel("Email address").fill(account.email);
  await page.getByLabel("Password").fill(account.password);
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Journey" })).toBeVisible();
}

/**
 * Signs one synthetic account in through the form and waits for the protected page it lands on.
 * @param page Page under test.
 * @param account Synthetic address and passphrase to sign in with.
 */
async function signIn(page: Page, account: SyntheticAccount): Promise<void> {
  await page.goto("/signin");
  await page.getByLabel("Email address").fill(account.email);
  await page.getByLabel("Password").fill(account.password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Journey" })).toBeVisible();
}

/**
 * Creates the account's one journey from the form, mirroring the frozen scenario's constraints.
 *
 * The start date is the earliest the control accepts, read from the control's own `min`, so the run
 * is not tied to a calendar date. Eight weeks, ten hours a week and an eighty-hour cap reproduce the
 * frozen scenario's `week_capacity_minutes` and `total_cap_minutes`.
 * @param page Page under test, signed in with no journey yet.
 */
async function createJourney(page: Page): Promise<void> {
  await page.goto("/journey");
  const startsOn = page.getByLabel("Start date");
  await expect(startsOn).toBeVisible();
  const earliest = await startsOn.getAttribute("min");
  if (earliest === null || earliest === "") {
    throw new Error("The start-date control published no earliest date to fill in");
  }
  await startsOn.fill(earliest);
  await page.getByLabel("Duration (weeks)").fill(STUDY_WEEKS);
  await page.getByLabel("Hours per week").fill(WEEKLY_HOURS);
  await page.getByLabel("Total study cap (hours, optional)").fill(TOTAL_CAP_HOURS);
  await page.getByRole("button", { name: "Create journey" }).click();
  // A committed create replaces the control's label and announces the saved version.
  await expect(page.getByRole("button", { name: "Save now" })).toBeVisible();
  await expect(page.getByText(/version [0-9]+/)).toBeVisible();
}

/**
 * Steps from a given control to a target control by tabbing, in the direction asked.
 *
 * A page reached from the shell keeps only focusable controls, so the walk is bounded and the
 * failure names the target instead of pressing Tab forever.
 * @param page Page whose focus is being moved.
 * @param target Control that should receive focus.
 * @param direction Whether to walk forward or backward through the document's focus order.
 * @param limit Largest number of presses attempted.
 */
async function tabUntilFocused(
  page: Page,
  target: Locator,
  direction: "forward" | "backward" = "forward",
  limit = 60,
): Promise<void> {
  const key = direction === "forward" ? "Tab" : "Shift+Tab";
  for (let press = 0; press < limit; press += 1) {
    const focused = await isFocused(target);
    if (focused) {
      return;
    }
    await page.keyboard.press(key);
  }
  throw new Error(`Keyboard focus never reached the target after ${String(limit)} presses`);
}

/**
 * Reports whether a control is the document's focused element.
 * @param target Control to compare with `document.activeElement`.
 * @returns True when the target holds focus.
 */
async function isFocused(target: Locator): Promise<boolean> {
  return target.evaluate((element) => element === document.activeElement);
}

/**
 * Moves keyboard focus back to the shell's skip link from wherever it currently sits.
 * @param page Page whose focus is being moved.
 */
async function backToSkipLink(page: Page): Promise<void> {
  await tabUntilFocused(page, page.getByRole("link", { name: "Skip to main content" }), "backward");
}

/**
 * Describes axe violations as one line each, with the rule and the impact.
 * @param violations Rules axe reported.
 * @returns A readable list for the failing assertion.
 */
function describeViolations(
  violations: readonly { readonly id: string; readonly impact?: string | null }[],
): string {
  return violations.map((violation) => `${violation.id} (${violation.impact ?? "unknown"})`).join("\n");
}

/** The running API process this suite owns; started by the first test and stopped after the last. */
let api: ApiServer | null = null;

/** The one preparation the first test starts; later tests await the same promise. */
let preparation: Promise<void> | null = null;

/**
 * Starts the API, then creates the shell account and its journey through the interface.
 *
 * The account is created here rather than per test because the accessibility and keyboard passes need
 * the same signed-in shell on a journey that exists. Its console is gated by hand: the automatic gate
 * belongs to a test's page, and a setup page must be held to the same rule. The work is started from
 * the first test rather than a `beforeAll` hook because a cold start runs a migration and resolves a
 * `uv` environment, and the file's own timeout must cover it.
 * @param browser Browser the setup page is opened in.
 */
async function prepareSuite(browser: Browser): Promise<void> {
  const server = await startApiServer(test.info().file);
  api = server;
  const setup = await browser.newContext();
  const page = await setup.newPage();
  const errors: string[] = [];
  page.on("console", (message) => {
    if (
      message.type() === "error" &&
      !isPendingPlanResourceLog(message) &&
      !isAnonymousSessionLog(message) &&
      !isProvokedPageRefusal(message)
    ) {
      errors.push(`console: ${message.text()} (${message.location().url})`);
    }
  });
  page.on("pageerror", (error) => {
    errors.push(`page error: ${error.message}`);
  });
  page.on("requestfailed", (request) => {
    // The same exemption the test gate makes: an effect the page cleans up cancels its own read.
    if (request.failure()?.errorText === "net::ERR_ABORTED") {
      return;
    }
    errors.push(
      `failed request: ${request.method()} ${request.url()} ${request.failure()?.errorText ?? ""}`,
    );
  });
  try {
    await registerAccount(page, SHELL_ACCOUNT);
    await createJourney(page);
  } finally {
    await setup.close();
  }
  expect(errors, "the setup pages reported console or page errors").toEqual([]);
}

/**
 * Prepares the one server and account every test shares, once.
 * @param browser Browser the setup page is opened in.
 * @returns A promise that settles when the server answers and the shell is ready.
 */
async function ensurePrepared(browser: Browser): Promise<void> {
  preparation ??= prepareSuite(browser);
  await preparation;
}

/** Stops the API and removes its temporary database and storage. */
test.afterAll(async () => {
  if (api !== null) {
    const running = api;
    api = null;
    await running.stop();
  }
});

// The file shares one API process and one set of accounts, so its tests run in order in one worker;
// a failure does not skip the later tests, and each test is retried independently. The larger
// timeout covers the server's first start (a migration and a `uv` environment resolution); the
// journey test raises its own further still.
test.describe.configure({ mode: "default", timeout: 180_000 });

test.describe("accessibility of every new route", () => {
  for (const route of AUDITED_ROUTES) {
    test(`${route.path} has no axe violation at any impact`, async ({ page, browser }) => {
      await ensurePrepared(browser);
      await signIn(page, SHELL_ACCOUNT);
      await page.goto(route.path);
      await expect(page.getByRole("heading", { level: 1, name: route.label })).toBeVisible();
      await expect(page.getByText(route.readyText)).toBeVisible();
      const results = await new AxeBuilder({ page }).analyze();
      test.info().annotations.push({
        type: "axe",
        description: `${route.path}: ${String(results.violations.length)} violation(s); ${String(
          results.passes.length,
        )} rule(s) passed`,
      });
      expect(
        results.violations,
        `axe reported violations on ${route.path}:\n${describeViolations(results.violations)}`,
      ).toEqual([]);
    });
  }
});

test("the shell reaches every new route with the keyboard alone", async ({ page, browser }) => {
  await ensurePrepared(browser);
  // Sign in without a pointer: tab to each credential field, type, then activate the form.
  await page.goto("/signin");
  await tabUntilFocused(page, page.getByLabel("Email address"));
  await expect(page.getByLabel("Email address")).toBeFocused();
  await page.keyboard.type(SHELL_ACCOUNT.email);
  await page.keyboard.press("Tab");
  await expect(page.getByLabel("Password")).toBeFocused();
  await page.keyboard.type(SHELL_ACCOUNT.password);
  await page.keyboard.press("Tab");
  await expect(page.getByRole("button", { name: "Sign in" })).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("heading", { level: 1, name: "Journey" })).toBeVisible();

  // From the loaded shell, Tab once to reach the skip link and activate it.
  await page.goto("/");
  await page.keyboard.press("Tab");
  const skipLink = page.getByRole("link", { name: "Skip to main content" });
  await expect(skipLink).toBeFocused();
  await page.keyboard.press("Enter");
  const main = page.getByRole("main");
  await expect(main).toBeFocused();

  for (const route of AUDITED_ROUTES) {
    // Walk back to the skip link and forward to the route's navigation entry, then follow it.
    await backToSkipLink(page);
    await tabUntilFocused(page, page.getByRole("link", { name: route.label, exact: true }));
    await page.keyboard.press("Enter");
    await expect(page.getByRole("heading", { level: 1, name: route.label })).toBeVisible();
    await expect(page.getByText(route.readyText)).toBeVisible();

    // The focused element is the page's own heading: visible and named.
    const focused = page.locator(":focus");
    await expect(focused).toBeVisible();
    await expect(focused).toHaveAccessibleName(route.label);
    // One more key press reaches operable content: the page's first control when it has one, and
    // otherwise the shell's last navigation control, so the keyboard is never stranded.
    await page.keyboard.press(route.firstControl === null ? "Shift+Tab" : "Tab");
    const next = page.locator(":focus");
    await expect(next).toBeVisible();
    await expect(next).toHaveAccessibleName(route.firstControl ?? /\S/);
    await expect(next).toBeEnabled();
  }
});

test("the journey registers, analyses the frozen scenario and reads the gap", async ({
  page,
  request,
  browser,
}) => {
  test.setTimeout(300_000);
  await ensurePrepared(browser);
  const fixture = await request.get(FIXTURE_PATH);
  expect(fixture.status(), "the dev fixture route serves the frozen scenario").toBe(200);
  const scenario = scenarioPayloadOf((await fixture.json()) as unknown);

  // Step 1: register the synthetic account and reach the journey workspace.
  await registerAccount(page, JOURNEY_ACCOUNT);

  // Step 2a: create the journey the frozen scenario is prepared for.
  await createJourney(page);
  await page.getByRole("link", { name: "Add your job and experience" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Job and experience" })).toBeVisible();
  await page.getByLabel("By pasting the advert text").check();
  await page.getByLabel("Job advert text").fill(scenario.jobText);
  await page.getByLabel("Experience text").fill(scenario.candidateText);
  await page.getByRole("button", { name: "Save these inputs" }).click();
  await expect(page.getByRole("heading", { level: 2, name: "Saved inputs" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Pasted job advert" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Pasted experience" })).toBeVisible();

  // Step 2b: run the three analyses from the review page and read their polling states.
  await page.goto("/journey/review");
  await expect(page.getByRole("heading", { level: 1, name: "Review the analysis" })).toBeVisible();
  const progress = page.getByRole("region", { name: "Analysis progress" });
  await page.getByRole("button", { name: "Start the analyses" }).click();
  await expect(progress).toBeVisible();
  // The page announces the stage it is waiting on, then the persisted status of each run.
  await expect(
    progress.getByRole("status"),
    "the page announces a running or polling stage",
  ).toContainText(/Starting the .* analysis|Reading the saved status of the .* analysis/);
  await expect(
    progress.getByRole("status"),
    "the analyses finish in the page's own words",
  ).toContainText("All three analyses finished. The results are below.", { timeout: 120_000 });
  await expect(progress.getByText("The analysis finished.")).toHaveCount(3);

  // Step 3, as far as this tree allows: read the gap the analysis published, open the mapping and
  // state the acceptance on the form. The decision is not sent: the page's profile identifier mint
  // is the one defect this run records (see the header), so the send is left to the follow-up after
  // F-WEB-08. The form is filled and its control enabled, which is what the next run starts from.
  const decisions = page.getByRole("region", { name: "Review decisions" });
  await expect(decisions).toBeVisible();
  await expect(decisions.getByRole("heading", { level: 3 }).first()).toBeVisible();
  await decisions.getByRole("button", { name: /Review this mapping for/ }).first().click();
  const review = page.getByRole("region", { name: "Your review of this mapping" });
  await expect(review).toBeVisible();
  await review.getByLabel("Confirm as proposed").check();
  await review.getByLabel("Your reason").fill(ACCEPTANCE_NOTE);
  await expect(review.getByRole("button", { name: "Send this decision" })).toBeEnabled();
  await expect(review.getByText("Analysis version")).toBeVisible();

  // Step 11: read the account's journey list, then delete the account through the data page.
  const journeyList = await page.request.get("/api/v1/journeys");
  expect(journeyList.status()).toBe(200);
  const listBody = (await journeyList.json()) as unknown;
  if (!isRecord(listBody) || !isRecord(listBody["result"])) {
    throw new Error("The journey list did not answer with the success envelope");
  }
  const journeys = listBody["result"]["journeys"];
  if (!Array.isArray(journeys) || journeys.length !== 1) {
    throw new Error("The account does not hold exactly one journey to delete");
  }
  const journey = journeys[0];
  if (!isRecord(journey) || typeof journey["journey_id"] !== "string") {
    throw new Error("The journey list published no journey identifier");
  }
  const deletedJourneyId = journey["journey_id"];

  await page.goto("/settings/data");
  await expect(page.getByRole("heading", { level: 1, name: "Data and privacy" })).toBeVisible();
  await page.getByRole("button", { name: "Open the deletion confirmation" }).click();
  const confirmation = page.getByRole("group", {
    name: /This is the confirmation step/,
  });
  await expect(confirmation).toBeVisible();
  await confirmation.getByLabel("Type the email address of this account to confirm").fill(
    JOURNEY_ACCOUNT.email,
  );
  await confirmation.getByRole("button", { name: "Delete this account and all of its data" }).click();

  // The receipt is the server's evidence, and the browser is signed out with the account gone.
  await expect(page.getByText("The account was deleted")).toBeVisible();
  const receipt = page.getByRole("table");
  await expect(receipt).toBeVisible();
  await expect(page.getByText("Target (as the server recorded it)")).toBeVisible();
  await expect(page.getByText("Deletion time (as the server recorded it)")).toBeVisible();

  // No retrieval: the deleted journey is refused directly, and the workspace no longer lists it.
  const readDeleted = await page.request.get(`/api/v1/journeys/${deletedJourneyId}`);
  expect(
    [401, 404].includes(readDeleted.status()),
    `the deleted journey answered ${String(readDeleted.status())}`,
  ).toBe(true);
  const listAfterDeletion = await page.request.get("/api/v1/journeys");
  expect(
    [401, 404].includes(listAfterDeletion.status()),
    `the journey list answered ${String(listAfterDeletion.status())} after the deletion`,
  ).toBe(true);
  // The workspace itself no longer opens: the guard sends the signed-out browser to the form.
  await page.goto("/journey");
  await expect(page.getByRole("heading", { level: 1, name: "Sign in" })).toBeVisible();
  await expect(page.getByRole("link", { name: "Journey", exact: true })).toHaveCount(0);
});
