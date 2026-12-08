import AxeBuilder from "@axe-core/playwright";
import { expect, test as base } from "@playwright/test";
import type { Browser, ConsoleMessage, Locator, Page } from "@playwright/test";
import { readTextFile, startApiServer } from "./fixtures/api-server";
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
 * **What the suite drives.** The journey runs as one continuous browser session against the real
 * API, because the assessment target is the router state the lesson writes and cannot survive a
 * reload. Every step is asserted through the interface; the numbering follows the card's list, which
 * starts the notebook pass at step 6:
 *
 * 1-2 register, create the journey, load the frozen `backend-01` texts into the intake and run all
 *     three analyses through their polling states;
 * 3   commit the gap decision and reload the saved review to prove the decision persisted;
 * 4   generate the plan, read the committed receipt and the draft render without a browser reload,
 *     read the weekly table and the uncovered objectives, then approve the draft;
 * 6   open the notebook, read the plan's activities, and let the page prepare the pack, materialise
 *     the lesson and start the session for the assessable activity it chose; it names the reading
 *     activity the runtime recommended without offering it a lesson, and the lesson, exercise and
 *     rubric of the chosen activity are read;
 * 7   open a citation marker and prove the source inspector renders the exact stored passage;
 * 8   submit the initial, assisted and independent attempts and read each per-criterion judgement;
 * 9   see the evidence change on the progress and readiness pages;
 * 10  reload the notebook and confirm the session resumes with its last exchange;
 * 11  download the export and prove the capture is the note served as journey-export-plan-v<N>.md,
 *     carrying the eight sections, and that the page's copy named that same file.
 *
 * The account deletion and its no-retrieval proof run as the file's last test, after the journey.
 *
 * Axe audits all seven new routes and the keyboard pass walks them without a pointer; both are
 * separate, fast tests above the journey.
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

/** The account whose journey the full journey test drives. */
const JOURNEY_ACCOUNT: SyntheticAccount = {
  email: "journey.learner@example.test",
  password: "synthetic-passphrase-two",
};

/** The account whose journey is deleted in the no-retrieval test, after the journey test. */
const DELETION_ACCOUNT: SyntheticAccount = {
  email: "deletion.learner@example.test",
  password: "synthetic-passphrase-three",
};

/** Frozen scenario the intake and review steps load, as the dev fixture route labels it. */
const SCENARIO_ID = "backend-01";

/** Path of the dev fixture route that serves the frozen scenario's typed inputs. */
const FIXTURE_PATH = `/api/v1/dev/fixtures/${SCENARIO_ID}`;

/** Keys of the three frozen answer texts the assessment step submits, in attempt order. */
const FIRST_ANSWER_KEY = "in-memory-flag";
const ASSISTED_ANSWER_KEY = "assisted-persistent-key";
const INDEPENDENT_ANSWER_KEY = "independent-cross-instance";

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

/**
 * Sentences the review's progress region announces while the durable operation is still working.
 *
 * The region names the operation itself before the server publishes a stage and the stage it is at
 * afterwards, so an announcement of either kind is accepted. The first alternative still covers the
 * serial chain's own sentence, which a build without the operation route falls back to. What is
 * deliberately absent is the finished sentence: this assertion proves progress is announced before
 * the run ends, not only once it has. A pattern naming one of these sentences alone would be a race,
 * because the region can jump from the operation's sentence straight to a stage's between two polls.
 */
const IN_PROGRESS_ANNOUNCEMENT =
  /Starting the .* analysis|^The review is (queued|running)\.$|^(The advert|Your experience|The gap analysis) (is|are) (queued|running|loading its pinned inputs|waiting for the model|checking the answer|recording the result)\.$/u;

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
    path: "/app/journey/plan",
    label: "Plan",
    readyText: "No plan version is filed yet",
    firstControl: "Generate a draft plan",
  },
  {
    path: "/app/journey/notebook",
    label: "Notebook and tutor",
    readyText: "The notebook could not be built",
    firstControl: "Try the five steps again",
  },
  {
    path: "/app/journey/assessment",
    label: "Assess your work",
    readyText: "Open this assessment from the lesson",
    firstControl: "Back to your journey",
  },
  {
    path: "/app/journey/progress",
    label: "Progress",
    readyText: "No approved plan to read progress from",
    firstControl: "Read progress again",
  },
  {
    path: "/app/journey/readiness",
    label: "Readiness",
    readyText: "No approved plan to report on",
    firstControl: "Read the report again",
  },
  {
    path: "/app/journey/export",
    label: "Export",
    readyText: "No export to render for this plan version",
    firstControl: null,
  },
  {
    path: "/app/settings/data",
    label: "Data and privacy",
    readyText: "Delete your account",
    // The page leads with a summary of its own controls, so the link to the account deletion
    // control is the first control after the heading, not the control's own opener.
    firstControl: "Account deletion control",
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
 * Reports the refusals the axe pass provokes on purpose.
 *
 * The accessibility pass audits the seven routes on a journey that holds no approved plan version
 * yet, which is the state the pages render before planning: the progress, readiness and export reads
 * answer `404 NOT_FOUND`, and the notebook page reads both its own document and the progress step
 * that starts its bootstrap. The browser logs each such response at error level, so these four are
 * named here; any other failed resource, any other status and any other path stays a console error.
 * @param message Console message the page reported.
 * @returns True when the message is a 404 resource log for one of those plan-less routes.
 */
function isPlanlessResourceLog(message: ConsoleMessage): boolean {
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
 * Reports the one absence the journey page provokes now that it offers `Start learning`.
 *
 * The start card reads the journey's goal kind, and a journey that states no goal yet answers the
 * documented `404 NOT_FOUND`; the card renders that as its own disabled state with a link to the goal
 * page, so the browser's resource log is expected. Only a `404` on that exact route is named here.
 * @param message Console message the page reported.
 * @returns True when the message is the goal read's documented absence.
 */
function isGoalAbsentResourceLog(message: ConsoleMessage): boolean {
  return (
    message.type() === "error" &&
    message.text().startsWith(RESOURCE_FAILURE_PREFIX) &&
    message.text().includes("404 (Not Found)") &&
    message.location().url.endsWith("/goal")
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
 * Reports the analysis-operation probe the mounted application answers, which has no record yet.
 *
 * The goal layer probes the additive analysis-operation collection once on mount, and a journey that
 * holds no operation of that kind earns the contract's scoped `404 NOT_FOUND`. That absence is what
 * keeps the page on its existing analysis path, so the browser's resource log is expected; only a
 * `404` on that exact route is named here.
 * @param message Console message the page reported.
 * @returns True when the message is the collection read's documented absence.
 */
function isMissingOperationsLog(message: ConsoleMessage): boolean {
  const location = message.location().url;
  return (
    location !== "" &&
    message.type() === "error" &&
    message.text().startsWith(RESOURCE_FAILURE_PREFIX) &&
    message.text().includes("404 (Not Found)") &&
    /\/api\/v1\/journeys\/[^/]+\/analysis-operations(?:\/|$)/u.test(
      new URL(location).pathname,
    )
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
      !isPlanlessResourceLog(message) &&
      !isAnonymousSessionLog(message) &&
      !isGoalAbsentResourceLog(message) &&
      !isMissingOperationsLog(message) &&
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
  /** Frozen answer text of the initial, unassisted attempt. */
  readonly firstAnswer: string;
  /** Frozen answer text of the assisted attempt. */
  readonly assistedAnswer: string;
  /** Frozen answer text of the independent attempt. */
  readonly independentAnswer: string;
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
  const answers = result["answers"];
  if (!isRecord(answers)) {
    throw new Error(`The dev fixture route published no answer texts for ${SCENARIO_ID}`);
  }
  return {
    jobText,
    candidateText,
    firstAnswer: answerOf(answers, FIRST_ANSWER_KEY),
    assistedAnswer: answerOf(answers, ASSISTED_ANSWER_KEY),
    independentAnswer: answerOf(answers, INDEPENDENT_ANSWER_KEY),
  };
}

/**
 * Reads one frozen answer text, or refuses the fixture that omitted it.
 * @param answers Answer texts keyed by the scenario's own file names.
 * @param key File name without its suffix, exactly as the fixture publishes it.
 * @returns The answer text.
 * @throws Error If the key is absent or carries no text.
 */
function answerOf(answers: Record<string, unknown>, key: string): string {
  const text = answers[key];
  if (typeof text !== "string" || text.trim() === "") {
    throw new Error(`The dev fixture route published no answer text under ${key}`);
  }
  return text;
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
  await page.goto("/app/journey");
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
      !isPlanlessResourceLog(message) &&
      !isAnonymousSessionLog(message) &&
      !isGoalAbsentResourceLog(message) &&
      !isMissingOperationsLog(message) &&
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

  // From the loaded workspace shell, Tab once to reach the skip link and activate it.
  await page.goto("/app/journey");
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


/** Opening sentence of the frozen tutor answer this run asserts, taken from the recorded answer. */
const TUTOR_ANSWER_OPENING = "An idempotent write stores the client's request key";

/** Message the learner sends to the tutor before the reload, so a last exchange exists to resume. */
const TUTOR_MESSAGE = "How does a retried request key stay idempotent when two instances race?";

/** One numbered curriculum heading of the exported note, as the projection writes it. */
const NUMBERED_SECTION_HEADING = /^## \d+\. /gm;

/** Number of named curriculum sections the exported note must carry. */
const SECTION_COUNT = 8;

/** One assessment attempt this run submits, with the judgements the frozen scenario records. */
type AttemptExpectation = {
  /** Answer text from the frozen scenario, submitted through the page's response field. */
  readonly answer: string;
  /** Assistance label the page offers, chosen in the select for this attempt. */
  readonly assistance: string;
  /** Criterion outcomes the frozen judge records, in the rubric's order. */
  readonly outcomes: readonly string[];
};

/**
 * Reads one success envelope's `result` member, refusing anything else.
 *
 * A test that compares a page assertion with the server's own document proves the members it reads
 * before using them, so a changed envelope fails with a sentence instead of an undefined value.
 * @param document Response body as parsed JSON, still untrusted.
 * @returns The envelope's result record.
 * @throws Error If the body is not the documented success envelope.
 */
function resultOf(document: unknown): Record<string, unknown> {
  if (!isRecord(document) || document["status"] !== "complete" || !isRecord(document["result"])) {
    throw new Error("The response was not the documented success envelope");
  }
  return document["result"];
}

/**
 * Reads the account's one journey identifier from the server's own list.
 *
 * The identifier is the one the journey forms created, so every later read addresses it rather than
 * one parsed from an address the page never carries.
 * @param page Page whose request context carries the signed-in session.
 * @returns The journey identifier.
 * @throws Error If the list does not hold exactly one journey with a string identifier.
 */
async function readJourneyId(page: Page): Promise<string> {
  const response = await page.request.get("/api/v1/journeys");
  expect(response.status(), "the journey list is readable").toBe(200);
  const journeys = resultOf((await response.json()) as unknown)["journeys"];
  if (!Array.isArray(journeys) || journeys.length !== 1) {
    throw new Error("The account does not hold exactly one journey");
  }
  const journey = journeys[0];
  if (!isRecord(journey) || typeof journey["journey_id"] !== "string") {
    throw new Error("The journey list published no journey identifier");
  }
  return journey["journey_id"];
}

/**
 * Opens the notebook and reaches the ready state, accepting a limited pack when it is offered.
 *
 * The bootstrap prepares the pack, materialises the lesson and starts the session on mount. A
 * limited pack is the learner's decision, so the page waits at its explicit acceptance; a blocked
 * pack or a failed bootstrap ends the wait, and this helper reports the refusal the page rendered
 * in its own words rather than waiting out a visibility timeout.
 * @param page Page under test, signed in on a journey with an approved plan.
 * @throws Error When the page stops at a refusal instead of reaching its lesson.
 */
async function openNotebook(page: Page): Promise<void> {
  await page.goto("/app/journey/notebook");
  await reachLesson(page);
}

/**
 * Reports whether one locator's element comes before another in the document.
 *
 * The ready notebook's rubric sits above the lesson body rather than inside it, and document order is
 * the structural fact a position measurement in one column would only approximate.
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

/** The pack, lesson and session facts the notebook bootstrap's three commits carry. */
type NotebookChain = {
  /** Title of the activity the session started on, which the ready page's heading must name. */
  readonly activityTitle: string;
  /** Identifier of the pack the prepare response carried. */
  readonly packId: string;
  /** Version of that pack, which a reuse answers unchanged. */
  readonly packVersion: number;
  /** Whether the prepare reported the current pack as reused instead of researched again. */
  readonly reused: boolean;
  /** Version of the lesson the materialisation committed or replayed. */
  readonly lessonVersion: number;
  /** Pack version the lesson pins, which must be the pack the prepare answered. */
  readonly lessonPackVersion: number;
  /** Whether the lesson materialisation replayed its stored version instead of minting one. */
  readonly lessonReplayed: boolean;
  /** Identifier of the session the start created or resumed. */
  readonly sessionId: string;
  /** Whether the session start reported a resumed session. */
  readonly resumed: boolean;
  /** Index of the last committed turn the start reported, or null when there is none. */
  readonly lastTurnIndex: number | null;
};

/**
 * Loads the notebook while capturing the prepare, lesson and session responses it commits.
 *
 * The page's own reports are compared against these bodies rather than against a rendered heading, so
 * a reload that researched again or minted a new version is caught from the wire even when the page
 * looks the same.
 * @param page Page under test.
 * @param load The load to run with the three waiters attached, usually a notebook open.
 * @returns The three commits' identifiers and versions.
 * @throws Error If a response is not the documented envelope or lacks a member this test compares.
 */
async function readNotebookChain(
  page: Page,
  load: () => Promise<void>,
): Promise<NotebookChain> {
  const prepare = page.waitForResponse(
    (response) => response.request().method() === "POST" && response.url().endsWith("/prepare"),
    { timeout: 180_000 },
  );
  const lesson = page.waitForResponse(
    (response) => response.request().method() === "POST" && response.url().endsWith("/lessons"),
    { timeout: 180_000 },
  );
  const session = page.waitForResponse(
    (response) => response.request().method() === "POST" && response.url().endsWith("/sessions"),
    { timeout: 180_000 },
  );
  await load();
  const [prepared, materialised, started] = await Promise.all([prepare, lesson, session]);
  const preparation = resultOf((await prepared.json()) as unknown);
  const pack = preparation["pack"];
  if (!isRecord(pack) || typeof pack["id"] !== "string" || typeof pack["version"] !== "number") {
    throw new Error("The prepare response published no pack identifier and version");
  }
  const reused = preparation["reused"];
  if (typeof reused !== "boolean") {
    throw new Error("The prepare response published no reuse flag");
  }
  const materialisedBody = resultOf((await materialised.json()) as unknown);
  const lessonBody = materialisedBody["lesson"];
  if (!isRecord(lessonBody) || typeof lessonBody["version"] !== "number") {
    throw new Error("The lesson response published no lesson version");
  }
  const lessonPack = lessonBody["pack"];
  if (!isRecord(lessonPack) || typeof lessonPack["version"] !== "number") {
    throw new Error("The lesson response published no pack version");
  }
  const replayed = materialisedBody["replayed"];
  if (typeof replayed !== "boolean") {
    throw new Error("The lesson response published no replay flag");
  }
  const startedBody = resultOf((await started.json()) as unknown);
  const activity = startedBody["activity"];
  const activityTitle = isRecord(activity) ? activity["title"] : undefined;
  if (typeof activityTitle !== "string") {
    throw new Error("The session start published no activity title");
  }
  const sessionBody = startedBody["session"];
  if (!isRecord(sessionBody) || typeof sessionBody["id"] !== "string") {
    throw new Error("The session start published no session identifier");
  }
  const resumed = startedBody["resumed"];
  if (typeof resumed !== "boolean") {
    throw new Error("The session start published no resumption flag");
  }
  const lastTurn = startedBody["last_turn"];
  const lastTurnIndex =
    isRecord(lastTurn) && typeof lastTurn["index"] === "number" ? lastTurn["index"] : null;
  return {
    activityTitle,
    packId: pack["id"],
    packVersion: pack["version"],
    reused,
    lessonVersion: lessonBody["version"],
    lessonPackVersion: lessonPack["version"],
    lessonReplayed: replayed,
    sessionId: sessionBody["id"],
    resumed,
    lastTurnIndex,
  };
}

/**
 * Waits for the notebook's lesson, accepting the limited pack when the page offers it.
 *
 * The bootstrap prepares the pack, materialises the lesson and starts the session; a limited pack
 * is the learner's decision, so the page waits at its explicit acceptance. A state that stops short
 * of a lesson is reported in the page's own words instead of timing out blind.
 * @param page Page under test, on the notebook route.
 * @throws Error When the page stops at a refusal or an announced state instead of its lesson.
 */
async function reachLesson(page: Page): Promise<void> {
  const lesson = page.getByRole("region", { name: "Lesson" });
  const limited = page.getByRole("button", { name: "Continue with a limited pack" });
  const stopped = page
    .getByRole("heading", { name: "The source pack is blocked" })
    .or(page.getByRole("heading", { name: "The notebook could not be built" }))
    .or(page.getByRole("heading", { name: "No assessed activity in this plan" }))
    .or(page.getByRole("heading", { name: "No activity is recommended" }));
  await expect(lesson.or(limited).or(stopped)).toBeVisible({ timeout: 180_000 });
  if (await limited.isVisible()) {
    await limited.click();
  }
  try {
    await expect(lesson).toBeVisible({ timeout: 60_000 });
  } catch {
    // The page's own refusal is the finding: it is reported verbatim instead of timing out blind.
    const panels = [
      page.getByRole("region", { name: "The notebook could not be built" }),
      page.getByRole("heading", { name: "The source pack is blocked" }),
      page.getByRole("heading", { name: "No assessed activity in this plan" }),
      page.getByRole("heading", { name: "No activity is recommended" }),
    ];
    const observed: string[] = [];
    for (const panel of panels) {
      if (await panel.isVisible()) {
        observed.push((await panel.innerText()).trim());
      }
    }
    throw new Error(
      `The notebook did not reach its lesson. The page rendered: ${observed.join(" | ") || "no lesson"}`,
    );
  }
}

/**
 * Asserts one committed judgement's criterion outcomes, in the rubric's order.
 * @param judgement The judgement region the assessment page rendered.
 * @param outcomes Outcome tokens the frozen judge recorded for this attempt.
 */
async function expectOutcomes(judgement: Locator, outcomes: readonly string[]): Promise<void> {
  const badges = judgement.locator("[data-outcome]");
  await expect(badges).toHaveCount(outcomes.length);
  for (const [index, outcome] of outcomes.entries()) {
    await expect(badges.nth(index)).toHaveAttribute("data-outcome", outcome);
  }
}

/**
 * Reads one definition-list fact's value from a labelled region.
 * @param region Region whose facts are read.
 * @param term Exact term the fact is listed under.
 * @returns The value printed beside the term.
 */
async function factOf(region: Locator, term: string): Promise<string> {
  return (
    await region
      .locator("dt", { hasText: new RegExp(`^${term}$`, "u") })
      .first()
      .locator("xpath=following-sibling::*[1]")
      .innerText()
  ).trim();
}

/**
 * Asserts a register cites evidence identifiers, or states the absence it publishes.
 *
 * Both outcomes are the runtime's own: a report that links evidence prints its identifiers, and one
 * that links none says so rather than leaving an empty region.
 * @param register The labelled evidence-register region.
 * @param absence Sentence the register publishes when it cites nothing.
 */
async function expectEvidenceOrAbsence(register: Locator, absence: string): Promise<void> {
  const codes = register.locator("code");
  if ((await codes.count()) > 0) {
    await expect(codes.first()).toContainText("evidence:");
    return;
  }
  await expect(register.getByText(absence)).toBeVisible();
}

/**
 * Asserts one requirement row links its evidence, or records that it has none.
 * @param row One requirement row the coverage group rendered.
 */
async function expectRowEvidenceOrAbsence(row: Locator): Promise<void> {
  const evidence = row.locator("code", { hasText: /^evidence:/u });
  if ((await evidence.count()) > 0) {
    await expect(evidence.first()).toBeVisible();
    return;
  }
  await expect(
    row.getByText("No evidence identifier is recorded for this requirement."),
  ).toBeVisible();
}

test("the journey registers, analyses, plans, studies, is assessed and exports", async ({
  page,
  request,
  browser,
}) => {
  test.setTimeout(900_000);
  await ensurePrepared(browser);
  const fixture = await request.get(FIXTURE_PATH);
  expect(fixture.status(), "the dev fixture route serves the frozen scenario").toBe(200);
  const scenario = scenarioPayloadOf((await fixture.json()) as unknown);

  // Step 1: register the synthetic account and reach the journey workspace.
  await registerAccount(page, JOURNEY_ACCOUNT);

  // Step 2a: create the journey the frozen scenario is prepared for.
  await createJourney(page);
  const journeyId = await readJourneyId(page);
  await page.getByRole("link", { name: "Add your job and experience" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Job and experience" })).toBeVisible();
  await page.getByLabel("By pasting the advert text").check();
  await page.getByLabel("Job advert text").fill(scenario.jobText);
  await page.getByLabel("Experience text").fill(scenario.candidateText);
  await page.getByRole("button", { name: "Save these inputs" }).click();
  await expect(page.getByRole("heading", { level: 2, name: "Saved inputs" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Pasted job advert" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Pasted experience" })).toBeVisible();

  // Step 2b: run the three analyses from the review page and read their polling states. Both saved
  // inputs are activated here, advert first, because the review reveals its start control only after
  // the learner has chosen the snapshots the analysis reads. The newest saved entry is already
  // rendered selected, so the option is clicked to commit the choice rather than checked.
  await page.goto("/app/journey/review");
  await expect(page.getByRole("heading", { level: 1, name: "Review the analysis" })).toBeVisible();
  await page.getByRole("radio", { name: /^Pasted job advert/u }).click();
  await page.getByRole("radio", { name: /^Pasted experience/u }).click();
  const progress = page.getByRole("region", { name: "Analysis progress" });
  await page.getByRole("button", { name: "Start the analyses" }).click();
  await expect(progress).toBeVisible();
  await expect(
    progress.getByRole("status"),
    "the page announces a running or polling stage",
  ).toContainText(IN_PROGRESS_ANNOUNCEMENT);
  await expect(
    progress.getByRole("status"),
    "the analyses finish in the page's own words",
  ).toContainText("The review has finished.", { timeout: 120_000 });
  // The durable review publishes one row per stage, in its fixed order, and a completed operation
  // states each one finished rather than a fraction of the work.
  const steps = progress.getByRole("listitem");
  await expect(steps).toHaveCount(3);
  await expect(steps.filter({ hasText: "has finished" })).toHaveCount(3);

  // Step 3: read the gap the analysis published, state the acceptance and commit it.
  const decisions = page.getByRole("region", { name: "Review decisions" });
  await expect(decisions).toBeVisible();
  const mappingButton = decisions.getByRole("button", { name: /Review this mapping for/u }).first();
  const mappingLabel = await mappingButton.getAttribute("aria-label");
  if (mappingLabel === null) {
    throw new Error("The mapping control published no accessible name");
  }
  await mappingButton.click();
  const review = page.getByRole("region", { name: "Your review of this mapping" });
  await expect(review).toBeVisible();
  await review.getByLabel("Confirm as proposed").check();
  await review.getByLabel("Your reason").fill(ACCEPTANCE_NOTE);
  const decisionResponse = page.waitForResponse(
    (response) => response.url().endsWith("/gap-review") && response.request().method() === "PUT",
  );
  await review.getByRole("button", { name: "Send this decision" }).click();
  const committed = await decisionResponse;
  expect(committed.status(), "the review decision is committed").toBe(200);
  const decisionBody = committed.request().postDataJSON() as unknown;
  if (!isRecord(decisionBody) || typeof decisionBody["gap_id"] !== "string") {
    throw new Error("The committed decision named no gap identifier");
  }
  const gapId = decisionBody["gap_id"];
  // The page's own status names what the commit wrote, in the versions the server returned.
  await expect(
    page.getByText(
      /Saved decision: confirmed\. Committed analysis version 2, profile version 1\./u,
    ),
  ).toBeVisible();

  // Re-opening the mapping reads the saved review from the server again, so the decision the
  // learner committed is what the form displays after that read, not the version it sent.
  await decisions.getByRole("button", { name: /Close this mapping for/u }).click();
  await decisions.getByRole("button", { name: mappingLabel }).click();
  await expect(review).toBeVisible();
  const reloadedAnalysis = (
    await review
      .locator("dt", { hasText: /^Analysis version$/u }).first()
      .locator("xpath=following-sibling::*[1]")
      .innerText()
  ).trim();
  expect(reloadedAnalysis, "the re-read review is the committed analysis version").toBe("2");
  const reloadedProfile = (
    await review
      .locator("dt", { hasText: /^Profile version$/u }).first()
      .locator("xpath=following-sibling::*[1]")
      .innerText()
  ).trim();
  expect(reloadedProfile, "the re-read review carries the created profile version").toBe("1");
  const storedReview = await page.request.get(
    `/api/v1/journeys/${journeyId}/gap-review/${encodeURIComponent(gapId)}`,
  );
  expect(storedReview.status(), "the committed review is readable again").toBe(200);
  const storedReviewBody = resultOf((await storedReview.json()) as unknown);
  expect(storedReviewBody["version"], "the committed review is analysis version 2").toBe(2);
  expect(storedReviewBody["is_current"], "the committed review is the current version").toBe(true);
  const profile = storedReviewBody["profile"];
  if (!isRecord(profile) || typeof profile["profile_id"] !== "string") {
    throw new Error("The committed review named no profile");
  }
  expect(profile["profile_id"], "the profile identifier is a uuid7").toMatch(
    /^profile:[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/u,
  );
  expect(profile["profile_version"], "the first profile version is 1").toBe(1);

  // Step 4: generate the plan from the plan page and read what it filed without a reload.
  await page.goto("/app/journey/plan");
  await expect(page.getByRole("heading", { level: 1, name: "Plan" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Generate the first draft" })).toBeVisible();
  await page.getByRole("button", { name: "Generate a draft plan" }).click();
  const receipt = page.getByText(/Version [0-9]+ is generated/);
  await expect(receipt).toBeVisible({ timeout: 180_000 });
  const draft = page.getByRole("region", { name: "The draft you are reading" });
  await expect(draft).toBeVisible({ timeout: 180_000 });
  const budget = page.getByRole("region", { name: "Weekly budget" });
  await expect(budget).toBeVisible();
  await expect(budget.getByRole("table")).toBeVisible();
  await expect(budget.locator("dt", { hasText: /^Weeks$/u }).first()).toBeVisible();
  const uncovered = page.getByRole("region", { name: "Objectives this plan does not cover" });
  await expect(uncovered).toBeVisible();
  const planList = await page.request.get(`/api/v1/journeys/${journeyId}/plans`);
  expect(planList.status(), "the plan version collection is readable").toBe(200);
  const planVersions = resultOf((await planList.json()) as unknown)["plans"];
  if (!Array.isArray(planVersions) || planVersions.length === 0) {
    throw new Error("The plan collection published no version");
  }
  const draftVersion = planVersions[0];
  if (!isRecord(draftVersion) || typeof draftVersion["uncovered_objectives"] !== "object") {
    throw new Error("The plan collection published no uncovered objectives");
  }
  const uncoveredCount = Array.isArray(draftVersion["uncovered_objectives"])
    ? draftVersion["uncovered_objectives"].length
    : 0;
  if (uncoveredCount === 0) {
    await expect(uncovered.getByText(/declares no uncovered objective/u)).toBeVisible();
  } else {
    await expect(uncovered.getByRole("listitem")).toHaveCount(uncoveredCount);
  }

  // The approval is stated against the draft on screen, with its acknowledgement.
  await page
    .getByLabel("I have read the objectives this plan does not cover and accept them")
    .check();
  await page.getByRole("button", { name: /Approve version [0-9]+/ }).click();
  await expect(page.getByRole("heading", { name: /Version [0-9]+ is approved/ })).toBeVisible({
    timeout: 180_000,
  });

  // Step 9 (before): the reads this journey publishes before any attempt cite no evidence, and the
  // recommendation it folds names the idempotency objective as not yet demonstrated. These facts are
  // captured to compare against the pages after the independent pass.
  await page.goto("/app/journey/progress");
  await expect(page.getByRole("heading", { level: 1, name: "Progress" })).toBeVisible();
  const progressRegister = page.getByRole("region", {
    name: "Evidence identifiers cited on this page",
  });
  await expect(
    progressRegister.getByText("No evidence identifier is cited on this page."),
  ).toBeVisible({ timeout: 60_000 });
  const nextAction = page.getByRole("region", { name: "Next action" });
  const nextActionTitleBefore = (await nextAction.getByRole("heading", { level: 3 }).innerText()).trim();
  const nextActionReasonBefore = (
    await nextAction.getByText(/not yet demonstrated/u).first().innerText()
  ).trim();
  const journalWatermarkBefore = factOf(
    page.getByRole("region", { name: "What this recommendation is pinned to" }),
    "Journal watermark",
  );
  const progressWatermarkText = await journalWatermarkBefore;
  await page.goto("/app/journey/readiness");
  await expect(page.getByRole("heading", { level: 1, name: "Readiness" })).toBeVisible();
  const readinessRegister = page.getByRole("region", {
    name: "Evidence identifiers in this report",
  });
  await expect(
    readinessRegister.getByText("No evidence identifier is cited in this report."),
  ).toBeVisible({ timeout: 60_000 });
  await expect(
    page
      .getByRole("region", { name: "Missing coverage" })
      .getByText("No evidence identifier is recorded")
      .first(),
  ).toBeVisible();
  const readinessWatermarkBefore = await factOf(
    page.getByRole("region", { name: "What this report is pinned to" }),
    "Evidence watermark",
  );

  // Step 6: the notebook read the plan's activities, named the runtime recommendation and left the
  // reading activity without a lesson, then prepared the pack, materialised the lesson and started
  // the session for the assessable activity it chose.
  const firstChain = await readNotebookChain(page, async () => {
    await openNotebook(page);
  });
  // The ready page's one top-level heading names the activity the session started on, so it is
  // proved against the title the session start published rather than a title this file invented.
  await expect(
    page.getByRole("heading", { level: 1, name: firstChain.activityTitle, exact: true }),
  ).toBeVisible();
  expect(firstChain.reused, "the first prepare researches a new pack").toBe(false);
  expect(firstChain.lessonReplayed, "the first lesson materialises a new version").toBe(false);
  expect(firstChain.resumed, "the first load starts a new session").toBe(false);
  const lesson = page.getByRole("region", { name: "Lesson" });
  await expect(lesson).toBeVisible();
  // The plan's activity list is a drawer opened from the lesson's own context line, so the same
  // list is read inside its labelled dialog rather than from a region stacked under the lesson.
  await lesson.getByRole("button", { name: "Choose a plan activity" }).click();
  const activityDrawer = page.getByRole("dialog", { name: "Plan activities" });
  await expect(activityDrawer).toBeVisible();
  const activities = activityDrawer.getByRole("region", { name: "Plan activities" });
  await expect(activities).toBeVisible();
  const recommended = activities
    .locator("li")
    .filter({ has: page.getByText("The runtime recommended this activity next.", { exact: true }) });
  await expect(recommended, "the page names the activity the runtime recommended").toHaveCount(1);
  await expect(recommended.getByText("Reading", { exact: true })).toBeVisible();
  await expect(recommended.getByText("Not assessable", { exact: true })).toBeVisible();
  await expect(recommended.getByText(/This is a reading activity/u)).toBeVisible();
  await expect(
    recommended.getByRole("button"),
    "the reading activity is offered no lesson control",
  ).toHaveCount(0);
  const taught = activities
    .locator("li")
    .filter({ has: page.getByText("This page teaches it", { exact: true }) });
  await expect(taught, "exactly one activity is taught").toHaveCount(1);
  await expect(taught.getByText("Assessable", { exact: true })).toBeVisible();
  // The drawer closes with Escape and leaves the lesson it was opened from on screen.
  await page.keyboard.press("Escape");
  await expect(activityDrawer).toHaveCount(0);
  await expect(lesson.getByRole("region", { name: "Reading" })).toBeVisible();
  await expect(lesson.getByRole("region", { name: "Exercise" })).toBeVisible();
  // The rubric is the page header's since LR-10: it is listed above the lesson body, not inside it.
  const notebookRubric = page.getByRole("region", {
    name: "The rubric your answer is judged against",
  });
  await expect(notebookRubric).toBeVisible();
  await expect(notebookRubric.getByRole("heading", { name: /Criterion 1:/ })).toBeVisible();
  await expect(
    lesson.getByRole("region", { name: "The rubric your answer is judged against" }),
  ).toHaveCount(0);
  expect(await precedes(page, notebookRubric, lesson)).toBe(true);
  await expect(page.getByRole("region", { name: "Tutor conversation" })).toBeVisible();

  // Step 7: open a citation marker and read the stored passage it quotes.
  // The lesson card prints no inline marker, so the marker is the rail's own entry for the same
  // validated citation, and the inspector it opens is a dialog over the page.
  const rail = page.getByRole("complementary", { name: "Sources and your notes" });
  const railCitations = rail.getByRole("region", { name: "Citations in this activity" });
  await expect(lesson.getByRole("button", { name: /Source [0-9]+:/ })).toHaveCount(0);
  await railCitations.getByRole("button", { name: /Source [0-9]+:/ }).first().click();
  const inspectorDrawer = page.getByRole("dialog", { name: "Source inspector" });
  await expect(inspectorDrawer).toBeVisible();
  const inspector = inspectorDrawer.getByRole("region", { name: "Source inspector" });
  await expect(inspector).toBeVisible();
  const excerpt = inspector.locator("blockquote");
  await expect(excerpt).toBeVisible({ timeout: 60_000 });
  const shownPassage = (await excerpt.innerText()).trim();
  const spanId = (
    await inspector
      .locator("dt", { hasText: /^Span identifier$/u })
      .locator("xpath=following-sibling::*[1]")
      .innerText()
  ).trim();
  const passageResponse = await page.request.get(
    `/api/v1/journeys/${journeyId}/passages/${encodeURIComponent(spanId)}`,
  );
  expect(passageResponse.status(), "the stored passage is readable").toBe(200);
  const passage = resultOf((await passageResponse.json()) as unknown);
  if (typeof passage["text"] !== "string") {
    throw new Error("The passage read published no text");
  }
  expect(show(shownPassage), "the inspector renders the exact stored passage").toBe(
    show(passage["text"]),
  );
  // Closing the dialog leaves the page it covered, and the lesson card is still what it was.
  await inspectorDrawer.getByRole("button", { name: "Close the source inspector drawer" }).click();
  await expect(inspectorDrawer).toHaveCount(0);
  await expect(lesson.getByRole("region", { name: "Reading" })).toBeVisible();

  // A tutor exchange is committed before the reload, so the session has a last turn to resume.
  const chat = page.getByRole("region", { name: "Tutor conversation" });
  await chat.getByLabel("Your message").fill(TUTOR_MESSAGE);
  await chat.getByRole("button", { name: "Send your message" }).click();
  const tutorAnswer = chat.getByRole("article", { name: /tutor answer/u });
  await expect(tutorAnswer).toBeVisible({ timeout: 180_000 });
  await expect(tutorAnswer).toContainText(TUTOR_ANSWER_OPENING);
  await expect(chat.getByRole("status")).toContainText(
    /The tutor's answer is committed at turn [0-9]+ with assistance/u,
    { timeout: 180_000 },
  );

  // Step 8: the assessment step opens with the lesson's frozen target, and three attempts are
  // judged against the rubric each one pinned.
  await page.getByRole("link", { name: "Write an answer for this lesson" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Assess your work" })).toBeVisible();
  const attempts: readonly AttemptExpectation[] = [
    {
      answer: scenario.firstAnswer,
      assistance: "No assistance: I worked this out independently",
      outcomes: ["not_met", "not_met", "not_met", "not_met", "not_met"],
    },
    {
      answer: scenario.assistedAnswer,
      assistance: "Hints or partial guidance",
      outcomes: ["met", "partially_met", "met", "not_met", "not_met"],
    },
    {
      answer: scenario.independentAnswer,
      assistance: "No assistance: I worked this out independently",
      outcomes: ["met", "met", "met", "met", "met"],
    },
  ];
  for (const attempt of attempts) {
    await page.getByRole("textbox", { name: "Your response" }).fill(attempt.answer);
    await page
      .getByRole("combobox", { name: "Assistance you received" })
      .selectOption({ label: attempt.assistance });
    await page.getByRole("button", { name: "Submit this attempt" }).click();
    const judgement = page.getByRole("region", { name: "The judgement of this attempt" });
    const refusal = page.getByRole("alert");
    await expect(judgement.or(refusal)).toBeVisible({ timeout: 180_000 });
    if (await refusal.isVisible()) {
      // The page's own refusal is the finding: it is reported verbatim, not routed around.
      throw new Error(
        `The assessment of this attempt was refused. The page rendered: ${(await refusal.innerText()).trim()}`,
      );
    }
    await expectOutcomes(judgement, attempt.outcomes);
    await expect(
      judgement.getByRole("heading", { name: "What the assessment says" }),
    ).toBeVisible();
    // Every criterion carries the runtime's own rationale and the response slice it quotes.
    await expect(judgement.getByText("Why.")).toHaveCount(attempt.outcomes.length);
    await expect(judgement.getByText(/Your response, characters [0-9]+ to [0-9]+/u)).toHaveCount(
      attempt.outcomes.length,
    );
    // The aggregate the server computed is deliberately not presented as a grade or verdict.
    await expect(judgement.getByText(/It is not a grade, a score, a pass or fail headline/u)).toBeVisible();
    await expect(
      judgement.getByText(/deliberately does not present that aggregate as a grade or an overall verdict/u),
    ).toBeVisible();
  }

  // Step 9 (after): the independent pass moved the evidence fold. The progress recommendation and
  // its reason no longer name the demonstrated idempotency objective, and the watermark advanced on
  // both reads. A page that publishes no evidence-linked row states that absence with the runtime's
  // reason instead of inventing one.
  await page.goto("/app/journey/progress");
  await expect(page.getByRole("heading", { level: 1, name: "Progress" })).toBeVisible();
  const nextActionAfter = page.getByRole("region", { name: "Next action" });
  const nextActionTitleAfter = (await nextActionAfter.getByRole("heading", { level: 3 }).innerText()).trim();
  expect(nextActionTitleAfter, "the recommendation moved on from the reading activity").not.toBe(
    nextActionTitleBefore,
  );
  const nextActionReasonAfter = (
    await nextActionAfter.getByText(/not yet demonstrated/u).first().innerText()
  ).trim();
  expect(nextActionReasonAfter, "the demonstrated objective left the reason").not.toBe(
    nextActionReasonBefore,
  );
  expect(nextActionReasonAfter).not.toContain("objective:api-idempotency");
  expect(nextActionReasonAfter, "the reason names what is still missing").toContain(
    "not yet demonstrated",
  );
  const journalWatermarkAfter = await factOf(
    page.getByRole("region", { name: "What this recommendation is pinned to" }),
    "Journal watermark",
  );
  expect(journalWatermarkAfter, "the journal watermark advanced with the new evidence").not.toBe(
    progressWatermarkText,
  );
  await expectEvidenceOrAbsence(
    page.getByRole("region", { name: "Evidence identifiers cited on this page" }),
    "No evidence identifier is cited on this page.",
  );
  await page.goto("/app/journey/readiness");
  await expect(page.getByRole("heading", { level: 1, name: "Readiness" })).toBeVisible();
  const readinessWatermarkAfter = await factOf(
    page.getByRole("region", { name: "What this report is pinned to" }),
    "Evidence watermark",
  );
  expect(readinessWatermarkAfter, "the readiness watermark advanced with the new evidence").not.toBe(
    readinessWatermarkBefore,
  );
  const missing = page.getByRole("region", { name: "Missing coverage" });
  await expect(
    missing.getByText(/Coverage is missing:/u).first(),
    "the honest not-yet state carries the runtime's reason",
  ).toBeVisible();
  // A requirement row is the labelled list item; its objective list holds unlabelled items.
  const missingRows = missing.locator("li[aria-labelledby]");
  const missingRowCount = await missingRows.count();
  for (let row = 0; row < missingRowCount; row += 1) {
    await expectRowEvidenceOrAbsence(missingRows.nth(row));
  }
  await expectEvidenceOrAbsence(
    page.getByRole("region", { name: "Evidence identifiers in this report" }),
    "No evidence identifier is cited in this report.",
  );

  // Step 10: the notebook reloads and resumes without spending research, a pack version or a
  // lesson version; the three commits the page makes are compared with the first load's own.
  const reloadedChain = await readNotebookChain(page, async () => {
    await openNotebook(page);
  });
  await expect(
    page.getByRole("heading", { level: 1, name: reloadedChain.activityTitle, exact: true }),
  ).toBeVisible();
  expect(reloadedChain.packId, "the reload prepares the same pack").toBe(firstChain.packId);
  expect(reloadedChain.packVersion, "the reload answers the same pack version").toBe(
    firstChain.packVersion,
  );
  expect(reloadedChain.reused, "the prepare reports the unchanged pack as reused").toBe(true);
  expect(reloadedChain.lessonVersion, "the lesson keeps the version it already had").toBe(
    firstChain.lessonVersion,
  );
  expect(reloadedChain.lessonPackVersion, "the lesson still pins the first pack version").toBe(
    firstChain.packVersion,
  );
  expect(reloadedChain.lessonReplayed, "the lesson answers from its stored version").toBe(true);
  expect(reloadedChain.sessionId, "the same session resumes").toBe(firstChain.sessionId);
  expect(reloadedChain.resumed, "the session start reports a resumed session").toBe(true);
  expect(reloadedChain.lastTurnIndex, "the resumed session carries its last turn").not.toBeNull();
  // The page states the versions the responses carried, and renders the restored exchange. LR-10
  // moved the pins and every identifier into the page's one `Lesson details` disclosure, so the two
  // facts are read from the disclosure the learner opens rather than from inside the lesson card.
  const reloadedChat = page.getByRole("region", { name: "Tutor chat" });
  await expect(reloadedChat.getByRole("region", { name: "Lesson" })).toBeVisible();
  const lessonDetails = page.getByText("Lesson details", { exact: true });
  await expect(lessonDetails).toBeVisible();
  const disclosure = page.locator("details", { has: lessonDetails });
  await lessonDetails.click();
  expect(await factOf(disclosure, "Lesson version")).toBe(String(firstChain.lessonVersion));
  expect(await factOf(disclosure, "Pack")).toContain(String(firstChain.packVersion));
  await expect(page.getByText(/restored from your session/u).first()).toBeVisible({
    timeout: 180_000,
  });
  await expect(page.getByText(TUTOR_ANSWER_OPENING)).toBeVisible();

  // Step 11: the export page renders the note and the download is the file it filed.
  await page.goto("/app/journey/export");
  await expect(page.getByRole("heading", { level: 1, name: "Export" })).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "Preview of the committed note" }),
  ).toBeVisible({ timeout: 180_000 });
  const sections = page.getByRole("region", { name: "The eight sections of the note" });
  await expect(sections.getByText("Present in this artefact")).toHaveCount(SECTION_COUNT);
  const downloadPanel = page.getByRole("region", { name: "Download the note" });
  // The panel names the file the server actually sends, and keeps obsidian.md only as the name a
  // reader may save it as, so the copy and the download cannot describe two different files.
  const servedNameCopy = downloadPanel.getByText(/^journey-export-plan-v[0-9]+\.md$/u);
  await expect(servedNameCopy, "the copy names the served file once").toHaveCount(1);
  const promisedName = (await servedNameCopy.innerText()).trim();
  await expect(
    downloadPanel.getByText(/obsidian\.md is the name you may save it as in a vault/u),
  ).toBeVisible();
  // The control's accessible name repeats the version the filed note is served under.
  const downloadButton = downloadPanel.getByRole("button", { name: /^Download the export note/u });
  const downloadEvent = page.waitForEvent("download");
  await downloadButton.click();
  const download = await downloadEvent;
  const downloadName = download.suggestedFilename();
  expect(
    downloadName,
    "the download carries the server's own attachment name for the approved version",
  ).toMatch(/^journey-export-plan-v[0-9]+\.md$/u);
  // The name the copy promised and the name the server just sent are the same file, and after the
  // download the panel states it twice: in the copy and in the announced outcome.
  expect(promisedName, "the page's copy named the file the server just sent").toBe(downloadName);
  await expect(servedNameCopy, "the copy and the announced outcome name one file").toHaveCount(2);
  const downloadPath = await download.path();
  if (downloadPath === null) {
    throw new Error(`The download ${downloadName} was not saved`);
  }
  const markdown = await readTextFile(downloadPath);
  expect(markdown.trim().length, "the downloaded note is not empty").toBeGreaterThan(0);
  expect(
    [...markdown.matchAll(NUMBERED_SECTION_HEADING)],
    "the note carries the eight numbered curriculum sections",
  ).toHaveLength(SECTION_COUNT);
  const sectionNames = await sections
    .locator("li")
    .evaluateAll((rows) => rows.map((row) => row.querySelector("span")?.textContent?.trim() ?? ""));
  expect(sectionNames, "the page lists the contract's eight section names").toHaveLength(
    SECTION_COUNT,
  );
  for (const name of sectionNames) {
    expect(markdown, `the downloaded note carries the ${name} section`).toContain(name);
  }
  const versionMatch = /^journey-export-plan-v([0-9]+)\.md$/u.exec(downloadName);
  if (versionMatch === null || versionMatch[1] === undefined) {
    throw new Error(`The download name ${downloadName} carries no plan version`);
  }
  const approvedVersion = Number(versionMatch[1]);
  // The control's accessible name repeats the version the copy's filename carries.
  await expect(downloadButton).toHaveAccessibleName(
    `Download the export note for plan version ${String(approvedVersion)}`,
  );
  const storedNote = await page.request.get(
    `/api/v1/journeys/${journeyId}/export?plan_version=${String(approvedVersion)}`,
  );
  expect(storedNote.status(), "the filed note is readable from the download route").toBe(200);
  expect(
    markdown,
    "the browser saved exactly the note the server filed for this approved version",
  ).toBe(await storedNote.text());
});

/**
 * Normalises whitespace for one passage comparison.
 *
 * The inspector renders the stored text through Markdown, so a paragraph's soft wraps are not part
 * of the passage; the comparison is on words, never on a browser's line breaks.
 * @param text Stored passage or rendered excerpt.
 * @returns The text with every whitespace run collapsed to one space.
 */
function show(text: string): string {
  return text.replace(/\s+/gu, " ").trim();
}

/**
 * Deletes one account through the data page and proves no retrieval, on its own synthetic account.
 *
 * The journey test stops at the notebook blocker this dispatch found, so the deletion of its account
 * cannot run at the end of that pass. This test keeps the deletion, its receipt and the no-retrieval
 * proof exercised through the interface on an account of its own, and it runs last.
 */
test("the account deletion removes the journey and leaves no retrieval", async ({ page, browser }) => {
  test.setTimeout(300_000);
  await ensurePrepared(browser);
  await registerAccount(page, DELETION_ACCOUNT);
  await createJourney(page);
  const journeyId = await readJourneyId(page);

  // The account deletion and its no-retrieval proof run in the file's last test.
  await page.goto("/app/settings/data");
  await expect(page.getByRole("heading", { level: 1, name: "Data and privacy" })).toBeVisible();
  await page.getByRole("button", { name: "Open the deletion confirmation" }).click();
  const confirmation = page.getByRole("group", {
    name: /This is the confirmation step/u,
  });
  await expect(confirmation).toBeVisible();
  await confirmation.getByLabel("Type the email address of this account to confirm").fill(
    DELETION_ACCOUNT.email,
  );
  await confirmation.getByRole("button", { name: "Delete this account and all of its data" }).click();

  await expect(page.getByText("The account was deleted")).toBeVisible();
  const receiptPanel = page.getByRole("table");
  await expect(receiptPanel).toBeVisible();
  await expect(page.getByText("Target (as the server recorded it)")).toBeVisible();
  await expect(page.getByText("Deletion time (as the server recorded it)")).toBeVisible();

  // No retrieval: the deleted journey is refused directly, and the workspace no longer lists it.
  const readDeleted = await page.request.get(`/api/v1/journeys/${journeyId}`);
  expect(
    [401, 404].includes(readDeleted.status()),
    `the deleted journey answered ${String(readDeleted.status())}`,
  ).toBe(true);
  const listAfterDeletion = await page.request.get("/api/v1/journeys");
  expect(
    [401, 404].includes(listAfterDeletion.status()),
    `the journey list answered ${String(listAfterDeletion.status())} after the deletion`,
  ).toBe(true);
  await page.goto("/app/journey");
  await expect(page.getByRole("heading", { level: 1, name: "Sign in" })).toBeVisible();
  await expect(page.getByRole("link", { name: "Journey", exact: true })).toHaveCount(0);
});
