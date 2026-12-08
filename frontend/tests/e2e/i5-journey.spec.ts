import AxeBuilder from "@axe-core/playwright";
import { expect, test as base } from "@playwright/test";
import type { Locator, Page } from "@playwright/test";
import { readTextFile } from "./fixtures/api-server";
import {
  ACTIVITY,
  EMAIL,
  EVALUATION,
  ATTEMPT_RESPONSE,
  JOURNEY_TITLE,
  JOURNEY_ID,
  PASSWORD,
  PLAN_VERSION,
  RUBRIC,
  STEP_KEYS,
  createI5Server,
  installI5Routes,
} from "./fixtures/i5-journey";
import type { I5Server } from "./fixtures/i5-journey";

/**
 * The whole goal-layer journey in one browser run: set up, state a goal of each kind, read the gap,
 * change the path, study and be assessed, read progress, export, delete.
 *
 * Every response is answered at the HTTP boundary from `fixtures/i5-journey.ts`, so the Vite proxy
 * never reaches port 8000, no API process is started and no provider is called. The pages still
 * reach their documents only through `src/api/*.ts`, so the client's envelope narrowing and each
 * seam's member-by-member proof are exercised; only the server is replaced.
 *
 * **Honest scope.** The role goal is the only one that reaches a plan. The engine's planner cannot
 * plan a project or a new-stack goal yet (F-I5-ASSETS-01), and this suite does not pretend it can:
 * the stub answers those two goals' *goal* and *gap* pages with their reviewed template's targets and
 * their *path* page with the explicit not-covered document the runtime publishes for them. The two
 * template legs below are therefore evidence about the goal layer's pages and addresses, and they
 * are not evidence that the engine can plan either goal.
 *
 * **Nothing is stored.** The rail's one device draft is the only storage this flow legitimately
 * owns, and it is cleared when the journey is created; every other leg asserts that browser storage
 * is empty and that the address carries no identifier the flow did not produce.
 *
 * **The console is part of the contract.** A console error, an uncaught page error, a failed module
 * load or a 4xx/5xx the flow did not deliberately provoke fails the test. Two refusals are provoked
 * on purpose — the stale target revision in the gap editor and the decline of a reviewed path change
 * — and each is asserted to be the page's own recovery copy rather than left to the browser's log.
 *
 * **Accessibility is asserted at every step.** Each leg ends with `new AxeBuilder({ page }).analyze()`
 * and `expect(results.violations).toEqual([])`, so no impact level is filtered out anywhere in the
 * run, and the 375 px leg repeats it under a reduced-motion preference.
 */

/** The viewport every mobile leg of this suite is written against. */
const PHONE_VIEWPORT = { width: 375, height: 667 };

/** Console text Chromium prints for one failed resource, as the gate parses it. */
const RESOURCE_FAILURE_PATTERN =
  /^Failed to load resource: the server responded with a status of (\d{3}) \((.+)\)$/;

/**
 * The one resource refusal this suite provokes on purpose.
 *
 * The gap editor's stale revision is answered `409 STALE_VERSION` so the page's own recovery copy is
 * what the browser renders. Chrome logs any 4xx as a console error, so exactly that status on that
 * path is tolerated; a stale answer anywhere else still fails the run. The path change's decline
 * sends no request at all, so it produces no console line and is asserted through the page's copy.
 */
const PROVOKED_REFUSAL = {
  status: "409",
  path: /^\/api\/v1\/journeys\/[^/]+\/goal-targets$/u,
} as const;

/**
 * The goal read's documented absence for a journey that has not stated a goal yet.
 *
 * The page renders that answer as its editor rather than as an error, and the browser logs the `404`
 * the route returns. Only that status on that path is tolerated.
 */
const MISSING_GOAL = {
  status: "404",
  path: /^\/api\/v1\/journeys\/[^/]+\/goal$/u,
} as const;

/**
 * The skill-profile read's documented absence for an owner who has not saved one yet.
 *
 * The rail's skills step reads the profile to learn the version a save asserts, and an owner with no
 * profile is the contract's `NOT_FOUND` answer rather than a failure: the step then creates the first
 * version. Only that status on that path is tolerated.
 */
const MISSING_PROFILE = {
  status: "404",
  path: /^\/api\/v1\/skill-profile$/u,
} as const;

/**
 * The analysis-operation probe's documented absence.
 *
 * The stubs model a build that predates the additive analysis-operation routes, so the goal page's
 * one probe is answered the contract's own scoped `404` and the page keeps its existing analysis
 * path. Only that status on that exact path prefix is tolerated, so a `404` anywhere else still
 * fails the run.
 */
const MISSING_OPERATIONS = {
  status: "404",
  path: /^\/api\/v1\/journeys\/[^/]+\/analysis-operations(?:\/|$)/u,
} as const;

/**
 * The anonymous session read every leg provokes by arriving signed out.
 *
 * The session route answers an unauthenticated visitor `401` by design, and that answer is what sends
 * the page's guard to the sign-in form; the browser logs it as a console error. Only that exact
 * status on that exact path is tolerated, so a `401` anywhere else still fails the run.
 */
const ANONYMOUS_SESSION = {
  status: "401",
  path: /^\/api\/v1\/auth\/session$/u,
} as const;

/** Console and page error text observed during one test. */
type ConsoleGate = {
  /** Every console error and uncaught page error the browser reported. */
  readonly errors: string[];
};

/** Every status-and-path pair this suite tolerates, so both gates read the same one rule. */
const TOLERATED_REFUSALS = [
  PROVOKED_REFUSAL,
  ANONYMOUS_SESSION,
  MISSING_GOAL,
  MISSING_PROFILE,
  MISSING_OPERATIONS,
] as const;

/**
 * Reports whether one console message is an answer this suite expects rather than a defect.
 * @param text Message text the browser reported.
 * @param url Location the message points at, or an empty string when it names none.
 * @returns True when the message is one of the five tolerated status-and-path pairs.
 */
function isProvokedRefusal(text: string, url: string): boolean {
  const match = RESOURCE_FAILURE_PATTERN.exec(text);
  if (match === null || url === "") {
    return false;
  }
  const path = new URL(url).pathname;
  const status = match[1];
  return TOLERATED_REFUSALS.some(
    (expected) => status === expected.status && expected.path.test(path),
  );
}

/**
 * Attaches the console gate and the fixture table before a test's page is used.
 *
 * The fixture is automatic, so no test can opt out of the clean-console rule, of the answered-status
 * rule or of the requirement that every request it made was described by the table. All three are
 * asserted after the body, with the values as their received side so a failure prints the line or
 * the method and path that caused it.
 * @param page The browser page under test.
 * @param gate Mutable message list asserted when the test finishes.
 * @param server The fixture state this test drives.
 * @param runTest Playwright's fixture callback that runs the test body.
 */
async function preparePage(
  page: Page,
  gate: ConsoleGate,
  server: I5Server,
  runTest: (value: ConsoleGate) => Promise<void>,
): Promise<void> {
  page.on("console", (message) => {
    if (message.type() !== "error") {
      return;
    }
    const location = message.location().url;
    if (isProvokedRefusal(message.text(), location)) {
      return;
    }
    gate.errors.push(`console: ${message.text()} (${location})`);
  });
  page.on("pageerror", (error) => {
    gate.errors.push(`page error: ${error.message}`);
  });
  await installI5Routes(page, server);
  await runTest(gate);
  // An answered 4xx or 5xx the flow did not ask for is a product defect the console gate cannot see
  // when the browser does not log it, so the recorded statuses are checked as well.
  const refused = server.answered
    .filter((entry) => entry.status >= 400)
    .filter((entry) => {
      const status = String(entry.status);
      return !TOLERATED_REFUSALS.some(
        (expected) => status === expected.status && expected.path.test(entry.path),
      );
    })
    .map((entry) => `${String(entry.status)} ${entry.method} ${entry.path}`);
  expect(refused, "an answered request the flow did not provoke was refused").toEqual([]);
  expect(server.unexpected, "the page asked for a route the fixture does not answer").toEqual([]);
  expect(gate.errors, "the page reported console or page errors").toEqual([]);
}

/** The extended fixture whose every page is console-gated and answered by the I5 table. */
const test = base.extend<{ consoleGate: ConsoleGate; server: I5Server }>({
  // This fixture takes no other fixture and hands back the state a test drives. `use` here is
  // Playwright's fixture callback rather than a React hook, which is why the two rules below are
  // named explicitly.
  // eslint-disable-next-line no-empty-pattern -- Playwright passes no fixture this callback reads
  server: async ({}, use) => {
    // Every leg of this suite signs in through a form, so the session route starts anonymous and
    // the page's own guard is what sends it to the sign-in page.
    // eslint-disable-next-line react-hooks/rules-of-hooks -- Playwright's fixture callback
    await use(createI5Server({ signedIn: false }));
  },
  consoleGate: [
    async ({ page, server }, use) => {
      await preparePage(page, { errors: [] }, server, use);
    },
    { auto: true },
  ],
});

/**
 * Signs in through the sign-in form and returns to the protected page that sent the visitor there.
 * @param page The browser page under test.
 * @param target Protected path to visit first, for example `/app/onboarding`.
 */
async function signInAt(page: Page, target: string): Promise<void> {
  await page.goto(target);
  await expect(page.getByRole("heading", { level: 1, name: "Sign in" })).toBeVisible();
  await page.getByLabel("Email address").fill(EMAIL);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).toHaveURL((url) => url.pathname === target);
}

/**
 * Reports whether one locator's element comes before another in the document.
 *
 * The ready notebook's rubric sits above the lesson body rather than inside it, and document order is
 * the structural fact the new hierarchy promises.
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

/**
 * Asserts that the rendered page has no axe violation at any impact level.
 * @param page The browser page under test.
 * @param state Name of the state being audited, used in the report and in the failure message.
 */
async function audit(page: Page, state: string): Promise<void> {
  const results = await new AxeBuilder({ page }).analyze();
  const found = results.violations.map(
    (violation) =>
      `${violation.id} (${violation.impact ?? "unknown"}): ${violation.help}, ` +
      `${String(violation.nodes.length)} node(s)`,
  );
  test.info().annotations.push({
    type: "axe",
    description: `${state}: ${String(results.violations.length)} violation(s)`,
  });
  expect(found, `axe reported violations on ${state}`).toEqual([]);
}

/**
 * Presses Tab until one control has focus, failing when it is unreachable.
 *
 * The bound is a reachability assertion, not a timing workaround: a control outside the shell's own
 * focus order is a keyboard defect, and a fixed number of presses would hide it.
 * @param page The browser page under test.
 * @param target Control that must receive focus.
 * @param limit Largest number of presses attempted.
 */
async function tabTo(page: Page, target: Locator, limit = 60): Promise<void> {
  for (let presses = 0; presses < limit; presses += 1) {
    const focused = await target.evaluate((element) => element === document.activeElement);
    if (focused) {
      return;
    }
    await page.keyboard.press("Tab");
  }
  throw new Error(`the control ${target.toString()} was not reachable with the Tab key`);
}

/**
 * Reads one definition-list fact of a region.
 *
 * The selector matches the exact term text, so a value is read from the fact it belongs to rather
 * than from the first definition list on the page.
 * @param scope Region that owns the definition list.
 * @param label Term text exactly as the region renders it.
 * @returns The definition that follows the term.
 */
function factValue(scope: Locator, label: string): Locator {
  return scope
    .locator(`dt:text-is("${label}")`)
    .first()
    .locator("xpath=following-sibling::dd[1]");
}

/** What the browser holds in storage and in the address, read once per assertion. */
type BrowserState = {
  /** Every `localStorage` key the page wrote. */
  readonly local: readonly string[];
  /** Number of `sessionStorage` entries. */
  readonly session: number;
  /** Query string of the address. */
  readonly search: string;
  /** Fragment of the address. */
  readonly hash: string;
  /** Path of the address. */
  readonly path: string;
};

/**
 * Reads the browser's storage keys and address.
 * @param page The browser page under test.
 * @returns The keys written, the session entry count and the address.
 */
async function browserState(page: Page): Promise<BrowserState> {
  return page.evaluate(() => ({
    local: Object.keys(window.localStorage),
    session: window.sessionStorage.length,
    search: window.location.search,
    hash: window.location.hash,
    path: window.location.pathname,
  }));
}

/**
 * Asserts that browser storage holds only the entries this flow may legitimately own.
 *
 * The rail keeps one versioned device draft while a set-up is unfinished, and clears it when the
 * journey is created; every other surface keeps its state in React only. A key this list does not
 * name is a storage defect, and a query string or fragment would mean an identifier travelled in the
 * address, which no page in this flow does.
 * @param page The browser page under test.
 * @param allowed Local-storage keys the page may hold at this point.
 * @param expectedPath Path the page may legitimately be on.
 */
async function expectOnlyOwnStorage(
  page: Page,
  allowed: readonly string[],
  expectedPath: string,
): Promise<void> {
  const state = await browserState(page);
  expect(state.local, "browser storage holds an entry this flow does not own").toEqual([
    ...allowed,
  ]);
  expect(state.session).toBe(0);
  expect(state.search).toBe("");
  expect(state.hash).toBe("");
  expect(state.path).toBe(expectedPath);
}

/**
 * Reads the goal region, the target region and the gap report of the goal page.
 * @param page The browser page under test.
 * @returns The three regions, already asserted visible.
 */
async function goalRegions(
  page: Page,
): Promise<{ goal: Locator; targets: Locator; gap: Locator }> {
  const goal = page.getByRole("region", { name: "Your goal" });
  const targets = page.getByRole("region", { name: "What this goal asks for", exact: true });
  const gap = page.getByRole("region", { name: "The gap for this goal" });
  await expect(goal).toBeVisible();
  await expect(targets).toBeVisible();
  await expect(gap).toBeVisible();
  return { goal, targets, gap };
}

test("test_a_learner_sets_up_with_the_rail_keyboard_only_and_keeps_the_draft_across_a_reload", async ({
  page,
  server,
}) => {
  // Arrange: the account holds no journey, no goal and no skill profile yet.
  server.hasGoal = false;
  server.hasProfile = false;
  server.journeyExists = false;

  // Act: an anonymous visit to the guarded rail is sent to sign in, and the session returns there.
  await page.goto("/app/onboarding");
  await expect(page.getByRole("heading", { level: 1, name: "Sign in" })).toBeVisible();
  await tabTo(page, page.getByLabel("Email address"));
  await page.keyboard.type(EMAIL);
  await tabTo(page, page.getByLabel("Password"));
  await page.keyboard.type(PASSWORD);
  await tabTo(page, page.getByRole("button", { name: "Sign in" }));
  await page.keyboard.press("Enter");

  // Assert: the rail is where the keyboard arrives, on its first step.
  await expect(
    page.getByRole("heading", { level: 1, name: "Set up your preparation" }),
  ).toBeVisible();
  const steps = page.getByRole("navigation", { name: "Onboarding steps" });
  await expect(steps.getByRole("listitem").first()).toHaveAttribute("aria-current", "step");
  // The rail above this step groups "Site and account", whose `h2` also contains the word, so the
  // step heading is named exactly rather than by Playwright's default substring match.
  await expect(page.getByRole("heading", { level: 2, name: "Account", exact: true })).toBeVisible();
  // A signed-in learner continues without re-authenticating, from the keyboard, and the move puts
  // focus on the destination heading instead of leaving it on a control that has left the document.
  await tabTo(page, page.getByRole("button", { name: "Continue" }));
  await page.keyboard.press("Enter");
  await expect(page.getByRole("heading", { level: 2, name: "Goal" })).toBeVisible();
  await expect(page.getByRole("heading", { level: 2, name: "Goal" })).toBeFocused();

  // Act: the goal step is answered with the keyboard only. A radio group is one tab stop, so the
  // arrow key moves inside it rather than asking this walk for the second member directly, and a
  // traversal states a value without being a decision to leave the step.
  const roleChoice = page.getByRole("radio", { name: "A role I am preparing for" });
  await tabTo(page, roleChoice);
  await page.keyboard.press("ArrowDown");
  await expect(page.getByRole("radio", { name: "A project I want to build" })).toBeChecked();
  await page.keyboard.press("ArrowUp");
  await expect(roleChoice).toBeChecked();
  await expect(page.getByRole("heading", { level: 2, name: "Goal" })).toBeVisible();
  await tabTo(page, page.getByLabel("Short title"));
  await page.keyboard.type(JOURNEY_TITLE);
  const outcome = page.getByLabel("What reaching it looks like");
  await tabTo(page, outcome);
  await page.keyboard.type("Read stored evidence for one practice advert");
  // An unmodified Enter in this answer is a newline it keeps, so it is neither a commit nor a move.
  await page.keyboard.press("Enter");
  await page.keyboard.type("and publish a repeatable result.");
  const typedOutcome =
    "Read stored evidence for one practice advert\nand publish a repeatable result.";
  await expect(outcome).toHaveValue(typedOutcome);
  await expect(page.getByRole("heading", { level: 2, name: "Goal" })).toBeVisible();

  // Act: this step carries no Continue control any more — the committed answer moves the rail, and
  // Ctrl with Enter is the explicit finish signal a text area offers in place of one.
  await outcome.press("Control+Enter");

  // Assert: the skills step mounted, and its arrival was announced rather than left silent.
  await expect(page.getByRole("heading", { level: 2, name: "Skills and experience" })).toBeVisible();
  await expect(page.getByText("Step 3 of 5: Skills and experience.")).toBeVisible();
  await expect(page.getByText(/No skill profile is saved for your account yet/u)).toBeVisible();

  // Act: one skill is chosen from the reviewed catalogue with the keyboard alone.
  await tabTo(page, page.getByRole("combobox", { name: "Find a skill to add" }));
  await page.keyboard.type("Deterministic");
  await expect(page.getByRole("option", { name: /Deterministic fixtures/u })).toBeVisible();
  // The list's active option is named by `aria-activedescendant`, so the arrow key moves to it and
  // Enter chooses it, which is the pattern the control publishes.
  await page.keyboard.press("ArrowDown");
  await page.keyboard.press("Enter");
  // The chosen skill's title is the third level of the rail's outline: the step heading above it is
  // an `h2`, so a title one level deeper would skip a level and fail axe's `heading-order` rule.
  await expect(page.getByRole("heading", { level: 3, name: "Deterministic fixtures" })).toBeVisible();
  const firstLevel = page.getByRole("radio", { name: "Self-reported: never used it" });
  await tabTo(page, firstLevel);
  await page.keyboard.press("ArrowDown");
  await page.keyboard.press("ArrowDown");
  const level = page.getByRole("radio", { name: "Self-reported: used it in a project" });
  await expect(level).toBeChecked();

  // Act: the skills step ends on its own explicit decision rather than on a Continue control:
  // `Done adding skills` commits the profile the step published and moves the rail on.
  await tabTo(page, page.getByRole("button", { name: "Done adding skills" }));
  await page.keyboard.press("Enter");
  await expect(page.getByRole("heading", { level: 2, name: "Availability" })).toBeVisible();
  await expect(page.getByText("Step 4 of 5: Availability.")).toBeVisible();

  // Act: two-digit answers, which is the width a real time budget is written in.
  await tabTo(page, page.getByLabel("Study weeks"));
  await page.keyboard.type("12");
  await tabTo(page, page.getByLabel("Study hours each week"));
  await page.keyboard.type("12");

  // Assert: the step's own arithmetic reads the two-digit answers back in words.
  await expect(
    page.getByText("That is 144 study hours in total: 720 minutes a week for 12 study weeks."),
  ).toBeVisible();

  // Act: this step has no Continue control either. Enter in a single-line answer commits it, and the
  // committed answers validate, so the rail moves on by itself.
  await page.getByLabel("Study hours each week").press("Enter");
  await expect(page.getByRole("heading", { level: 2, name: "Review" })).toBeVisible();
  await expect(page.getByRole("heading", { level: 2, name: "Review" })).toBeFocused();
  await expect(page.getByText("Step 5 of 5: Review.")).toBeVisible();
  await expect(page.getByText(new RegExp(`Signed in as ${EMAIL}`, "u"))).toHaveCount(2);
  await audit(page, "the onboarding review step at 1280 px");

  // Act and assert: the rail's Back reaches the answers behind the review, and forward again
  // replays the same commits, so a learner can correct one number without retyping the rest.
  await page.getByRole("button", { name: "Edit Availability" }).click();
  await expect(page.getByRole("heading", { level: 2, name: "Availability" })).toBeVisible();
  await expect(page.getByRole("heading", { level: 2, name: "Availability" })).toBeFocused();
  await expect(page.getByText("Step 4 of 5: Availability.")).toBeVisible();
  await expect(page.getByLabel("Study weeks")).toHaveValue("12");
  await expect(page.getByLabel("Study hours each week")).toHaveValue("12");
  await page.getByLabel("Study hours each week").press("Enter");
  await expect(page.getByRole("heading", { level: 2, name: "Review" })).toBeVisible();
  await expect(page.getByText("Step 5 of 5: Review.")).toBeVisible();

  // Assert: the unfinished answers live in the rail's own device draft and nowhere else.
  const draft = await browserState(page);
  expect(draft.local, "the rail owns exactly one device draft").toEqual([
    "roleward.onboarding.draft",
  ]);
  expect(draft.session).toBe(0);
  expect(draft.search).toBe("");
  expect(draft.path).toBe("/app/onboarding");

  // Act: the page is reloaded, which restores the draft and announces the step it resumes.
  await page.reload();
  await expect(
    page.getByRole("heading", { level: 1, name: "Set up your preparation" }),
  ).toBeVisible();
  await expect(page.getByRole("heading", { level: 2, name: "Review" })).toBeVisible();
  await expect(page.getByText("Step 5 of 5: Review.")).toBeVisible();
  await expect(page.getByText(new RegExp(JOURNEY_TITLE, "u")).first()).toBeVisible();

  // Act: the journey is created from the keyboard, and a second Enter on the same control while the
  // first request is open is still the same intent.
  await tabTo(page, page.getByRole("button", { name: "Create journey" }));
  await page.keyboard.press("Enter");
  await page.keyboard.press("Enter");

  // Assert: the rail hands the journey to the journey page, and the draft is gone.
  await expect(page.getByRole("heading", { level: 1, name: "Journey" })).toBeVisible();
  await expect(page).toHaveURL((url) => url.pathname === "/app/journey");
  await expectOnlyOwnStorage(page, [], "/app/journey");

  // Assert: one create intent wrote exactly one journey. A duplicate write would be a second row in
  // the account's own list, which no idempotency key could undo.
  expect(
    server.answered.filter(
      (entry) => entry.method === "POST" && entry.path === "/api/v1/journeys",
    ),
    "one create intent wrote more than one journey",
  ).toHaveLength(1);
  await audit(page, "the journey page after set-up");
});

test("test_a_role_goal_reads_its_advert_analysis_gap_and_requirement_basis", async ({
  page,
  server,
}) => {
  // Arrange: a role journey whose goal has not been stated yet, with a saved advert to analyse.
  server.hasGoal = false;
  await signInAt(page, "/app/journey/goal");

  // Assert: the resolver read the journey from the account's own list and mounted the goal page.
  await expect(page.getByRole("heading", { level: 1, name: "Goal and gap" })).toBeVisible();
  const editor = page.getByRole("region", { name: "State your goal" });
  await expect(editor).toBeVisible();

  // Act: the role goal is stated with its provenance controls.
  await editor.getByRole("radio", { name: "A role I am preparing for" }).check();
  await editor.getByLabel("Short title").fill("Fixture review role");
  await editor
    .getByLabel("What reaching it looks like")
    .fill("Read stored evidence for one practice advert and publish a repeatable result.");

  // Act: the advert is saved through the journey's own intake route and analysed.
  await editor.getByLabel("Job advert text").fill("Synthetic posting for a practice role.");
  await editor.getByRole("button", { name: "Save the advert to this journey" }).click();
  await expect(page.getByText(/The advert is saved\./u)).toBeVisible();
  await editor.getByRole("button", { name: "Analyse this advert" }).click();
  await expect(
    page.getByRole("heading", { level: 3, name: "What the advert requires" }),
  ).toBeVisible();
  await editor.getByRole("button", { name: "Save this goal" }).click();

  // Assert: the goal, its targets and its gap are read back from the server after the write.
  const { goal, targets, gap } = await goalRegions(page);
  await expect(factValue(goal, "Title")).toHaveText("Fixture review role");
  await expect(goal).toContainText("A role I am preparing for");
  await expect(goal).toContainText("Version 4.");

  // Assert: the requirement basis is the employer's own ask, and the inferred row says what it is.
  const employer = targets
    .getByRole("heading", { level: 3, name: "Employer requirement" })
    .locator("xpath=ancestor::div[1]");
  await expect(employer).toBeVisible();
  await expect(employer).toContainText("skill:deterministic-fixtures");
  await expect(employer).toContainText(
    "From requirement requirement:01a5b0c0-2000-7000-8000-000000000001 at version 2.",
  );
  const inferred = targets
    .getByRole("heading", { level: 3, name: "Inferred from a reviewed role template" })
    .locator("xpath=ancestor::div[1]");
  await expect(inferred).toContainText("skill:test-evidence-review");
  await expect(inferred).toContainText("desirable, at the depth working depth.");
  // The gap states what that basis means, so the row is never only an identifier and a priority.
  await expect(gap).toContainText("This is reviewed preparation advice, not something an employer asked for.");

  // Assert: the gap names all four states it reported and cites the evidence behind the evidenced row.
  await expect(gap.getByText("Evidenced by accepted work: 1 skill")).toBeVisible();
  await expect(gap.getByText("Missing: 1 skill")).toBeVisible();
  await expect(gap.getByText("Unknown: 1 skill")).toBeVisible();
  await expect(gap.getByText("Self-reported claim, not validated: 1 skill")).toBeVisible();
  await expect(factValue(gap, "Goal version")).toHaveText("4");
  const register = gap
    .getByRole("heading", { level: 3, name: "Evidence cited on this page" })
    .locator("xpath=ancestor::div[1]");
  await expect(register).toContainText("evidence:01a5b0c0-a000-7000-8000-000000000001");
  await expect(register).toContainText("Cited by: skill:deterministic-fixtures");

  // Assert: the page claims no score, mastery or percentage anywhere it reports coverage.
  await expect(gap.locator("progress, meter, output")).toHaveCount(0);
  await expect(gap).not.toContainText(/\d\s*%/u);
  await expectOnlyOwnStorage(page, [], "/app/journey/goal");
  await audit(page, "the role goal and gap");
});

test("test_a_project_goal_uses_the_template_targets_and_shows_not_covered_honestly", async ({
  page,
  server,
}) => {
  // Arrange: a project journey whose goal has not been stated yet. The path read for this goal kind
  // answers the explicit not-covered document, because the engine cannot plan it yet.
  server.hasGoal = false;
  server.goalType = "project";
  server.pathNotCovered = true;
  await signInAt(page, "/app/journey/goal");
  await expect(page.getByRole("heading", { level: 1, name: "Goal and gap" })).toBeVisible();

  // Act: the project goal is stated from its reviewed template.
  const editor = page.getByRole("region", { name: "State your goal" });
  await editor.getByRole("radio", { name: "A project I want to build" }).check();
  await editor.getByLabel("Short title").fill("Fixture harness project");
  await editor
    .getByLabel("What reaching it looks like")
    .fill("Build one harness that records a synthetic result and can be run again.");
  // A role goal offers no advert control, and a project goal offers the picker instead.
  await expect(editor.getByLabel("Job advert text")).toHaveCount(0);
  const picker = editor.getByLabel("Reviewed template");
  await expect(picker.getByRole("option")).toHaveText([
    "Choose a reviewed template",
    "Reviewed project template: a fixture harness",
  ]);
  await picker.selectOption({ label: "Reviewed project template: a fixture harness" });

  // Assert: the template's own targets and document version are shown before the goal is saved.
  const templateList = editor
    .getByRole("heading", { level: 3, name: "What this template asks for" })
    .locator("xpath=ancestor::div[1]");
  await expect(templateList).toContainText("skill:fixture-pipelines");
  await expect(templateList).toContainText("skill:strict-typing");
  await expect(templateList).toContainText("Document version 4");

  // Act
  await editor.getByRole("button", { name: "Save this goal" }).click();

  // Assert: the write named the reviewed template and pinned its document version, and nothing else.
  expect(server.goalWrites).toHaveLength(1);
  expect(server.goalWrites[0]?.body).toMatchObject({
    schema_version: 1,
    type: "project",
    template_slug: "project-fixture-harness",
    template_version: 4,
  });
  expect(server.goalWrites[0]?.body?.["job_snapshot_ref"]).toBeUndefined();

  // Assert: the goal page reports the template targets under their own basis, never as an employer's.
  const { targets, gap } = await goalRegions(page);
  await expect(
    targets.getByRole("heading", {
      level: 3,
      name: "Inferred from a reviewed project template",
    }),
  ).toBeVisible();
  await expect(
    targets.getByRole("heading", { level: 3, name: "Employer requirement" }),
  ).toHaveCount(0);
  await expect(gap.getByText("Missing: 1 skill")).toBeVisible();
  await expect(gap.getByText("Unknown: 1 skill")).toBeVisible();

  // Assert: the path page answers the not-covered document as its own state, inventing no step.
  await page.goto("/app/journey/path");
  await expect(page.getByRole("heading", { level: 1, name: "Your path and progress" })).toBeVisible();
  const notCovered = page.getByRole("region", {
    name: "This goal is not covered by the reviewed content",
  });
  await expect(notCovered).toBeVisible();
  await expect(notCovered).toContainText("no steps were derived for this goal");
  await expect(notCovered).toContainText("Changing the goal");
  await expect(page.getByRole("region", { name: "The steps of this path" })).toHaveCount(0);
  // The page offers the goal page as the honest next step rather than a retry that cannot succeed.
  const back = notCovered.getByRole("link", { name: "Open your goal and its gap" });
  await expect(back).toBeVisible();
  await expectOnlyOwnStorage(page, [], "/app/journey/path");
  await audit(page, "the project goal's not-covered path");
});

test("test_a_new_stack_goal_uses_the_template_targets_and_shows_not_covered_honestly", async ({
  page,
  server,
}) => {
  // Arrange: a new-stack journey whose goal has not been stated, with the same planning limit.
  server.hasGoal = false;
  server.goalType = "new_stack";
  server.pathNotCovered = true;
  await signInAt(page, "/app/journey/goal");
  await expect(page.getByRole("heading", { level: 1, name: "Goal and gap" })).toBeVisible();

  // Act
  const editor = page.getByRole("region", { name: "State your goal" });
  await editor.getByRole("radio", { name: "A technology stack I want to learn" }).check();
  await editor.getByLabel("Short title").fill("Strict typing new stack");
  await editor
    .getByLabel("What reaching it looks like")
    .fill("Prove one document's members at a boundary instead of trusting the shape.");
  const picker = editor.getByLabel("Reviewed template");
  await expect(picker.getByRole("option")).toHaveText([
    "Choose a reviewed template",
    "Reviewed stack template: strict typing",
  ]);
  await picker.selectOption({ label: "Reviewed stack template: strict typing" });
  await editor.getByRole("button", { name: "Save this goal" }).click();

  // Assert: the write pinned the stack template's own version and no snapshot.
  expect(server.goalWrites).toHaveLength(1);
  expect(server.goalWrites[0]?.body).toMatchObject({
    type: "new_stack",
    template_slug: "stack-fixture-typing",
    template_version: 2,
  });

  // Assert: the goal and gap pages use the stack template's basis, and label its priority honestly.
  const { targets, gap } = await goalRegions(page);
  const stackGroup = targets
    .getByRole("heading", { level: 3, name: "Inferred from a reviewed stack template" })
    .locator("xpath=ancestor::div[1]");
  await expect(stackGroup).toContainText("skill:strict-typing");
  await expect(stackGroup).toContainText("uncertain, at the depth working depth.");
  await expect(gap.getByText("Missing: 1 skill")).toBeVisible();
  await expect(gap.getByText("Unknown: 1 skill")).toBeVisible();

  // Assert: the path read answers not-covered for this goal kind too, so no step is invented.
  await page.goto("/app/journey/path");
  const notCovered = page.getByRole("region", {
    name: "This goal is not covered by the reviewed content",
  });
  await expect(notCovered).toBeVisible();
  await expect(notCovered).toContainText("no steps were derived for this goal");
  await expect(page.getByRole("region", { name: "The steps of this path" })).toHaveCount(0);
  await expectOnlyOwnStorage(page, [], "/app/journey/path");
  await audit(page, "the new-stack goal's not-covered path");
});

test("test_the_gap_editor_revises_one_version_and_recovers_from_a_stale_conflict", async ({
  page,
  server,
}) => {
  // Arrange: the role goal is stated, and the next revision must be refused as stale once.
  server.staleTargetsOnce = true;
  await signInAt(page, "/app/journey/goal");
  const { targets, gap } = await goalRegions(page);
  await expect(gap.getByText("Missing: 1 skill")).toBeVisible();
  const editor = page.getByRole("region", { name: "Change what this goal asks for" });
  await expect(editor).toBeVisible();

  // Act: one reviewed skill is staged and sent as a single revision.
  const search = editor.getByRole("combobox", { name: "Find a reviewed skill to add" });
  await search.fill("Fixture pipelines");
  await editor.getByRole("option", { name: /Fixture pipelines/u }).click();
  await expect(editor.getByText("The change waiting to be sent")).toBeVisible();
  await editor.getByRole("button", { name: "Send this revision" }).click();

  // Assert: the refusal names both versions and keeps the staged change; nothing was written twice.
  const stale = editor.getByText(
    /You read version 3 and the server now holds version 4\. Nothing was written/u,
  );
  await expect(stale).toBeVisible();
  await expect(editor.getByText("The change waiting to be sent")).toBeVisible();
  expect(server.targetRevisions).toHaveLength(1);
  expect(server.targetRevisions[0]?.body).toMatchObject({ expected_version: 3 });

  // Act: the learner states the same change against the version the server now holds.
  await editor.getByRole("button", { name: "State this change against version 4" }).click();

  // Assert: the revision committed and the page reports what it wrote, without claiming evidence.
  const statement = editor.getByText(/Version 5 asks for 3 targets and includes Fixture pipelines/u);
  await expect(statement).toBeVisible();
  await expect(statement).toContainText("not an employer requirement");
  await expect(statement).toContainText("No evidence was added, changed or deleted.");
  expect(server.targetRevisions).toHaveLength(2);
  expect(server.targetRevisions[1]?.body).toMatchObject({
    expected_version: 4,
    add: [{ skill_id: "skill:fixture-pipelines", learner_action: null }],
    remove: [],
  });
  // The committed version is the one the page now shows, and the gap was re-read for it.
  await expect(factValue(page.getByRole("region", { name: "Your goal" }), "Title")).toHaveText(
    "Fixture review role",
  );
  await expect(
    page.getByRole("region", { name: "Your goal" }).getByText("Version 5.", { exact: false }),
  ).toBeVisible();
  await expect(targets).toContainText("skill:fixture-pipelines");
  await expectOnlyOwnStorage(page, [], "/app/journey/goal");
  await audit(page, "the goal after a stale revision recovered");
});

test("test_the_path_change_previews_approves_and_declines_without_writing_on_decline", async ({
  page,
  server,
}) => {
  // Arrange: the approved plan and path are readable, so the change panel is mounted.
  await signInAt(page, "/app/journey/path");
  await expect(page.getByRole("heading", { level: 1, name: "Your path and progress" })).toBeVisible();
  const change = page.getByRole("region", { name: "Change this path" });
  await expect(change).toBeVisible();
  const steps = page.getByRole("region", { name: "The steps of this path" });
  // The page publishes one card per step in its own ordered list, and the fixture's path version
  // holds four steps; there is no header row to count beside them.
  const stepList = steps.getByRole("list", { name: "The steps of this path" });
  await expect(stepList.locator(":scope > li")).toHaveCount(4);

  // Act: the learner states a smaller weekly budget and previews the difference.
  await change.getByLabel("Minutes per week you now have").fill("120");
  await change.getByLabel("Why are you changing it? You can leave this empty.").fill(
    "Synthetic note: the week is shorter.",
  );
  await change.getByRole("button", { name: "Preview the change" }).click();

  // Assert: the preview renders the server's diff and writes nothing.
  const diff = change.getByRole("region", { name: "What this change would do" });
  await expect(diff).toBeVisible();
  await expect(
    diff.getByRole("region", { name: "Steps removed from the path" }),
  ).toContainText(STEP_KEYS.validate);
  await expect(diff.getByRole("region", { name: "Evidence affected" })).toContainText(
    "evidence:01a5b0c0-a000-7000-8000-000000000001",
  );
  await expect(diff.getByText("-30 minutes")).toBeVisible();
  const reviewed = change.getByRole("region", { name: "The versions you are reviewing" });
  await expect(factValue(reviewed, "Path version")).toHaveText("1");
  await expect(factValue(reviewed, "Minutes per week you stated")).toHaveText("120");
  expect(server.pathChanges.map((entry) => entry.path)).toEqual([
    `/api/v1/journeys/${JOURNEY_ID}/path/preview-change`,
  ]);
  expect(server.pathVersion).toBe(1);

  // Act: the change is declined.
  await change.getByRole("button", { name: "Decline" }).click();

  // Assert: the panel says nothing was sent, the diff is gone and no request was made.
  await expect(
    change.getByText("You declined this change. Nothing was sent, so your path is exactly as it was."),
  ).toBeVisible();
  await expect(diff).toHaveCount(0);
  expect(server.pathChanges).toHaveLength(1);
  expect(server.pathVersion).toBe(1);
  await expect(stepList.locator(":scope > li")).toHaveCount(4);

  // Act: the change is stated and previewed again, then approved.
  await change.getByLabel("Minutes per week you now have").fill("120");
  await change.getByRole("button", { name: "Preview the change" }).click();
  await expect(diff).toBeVisible();
  await change.getByRole("button", { name: "Approve this change" }).click();

  // Assert: the approval repeated the previewed versions and the page re-read the new path version.
  await expect(change.getByRole("heading", { name: "Your change was applied" })).toBeVisible();
  await expect(change).toContainText("Path version 2 is stored");
  expect(server.pathChanges.map((entry) => entry.path)).toEqual([
    `/api/v1/journeys/${JOURNEY_ID}/path/preview-change`,
    `/api/v1/journeys/${JOURNEY_ID}/path/preview-change`,
    `/api/v1/journeys/${JOURNEY_ID}/path/apply-change`,
  ]);
  expect(server.pathChanges[2]?.body).toMatchObject({
    expected_path_version: 1,
    availability_minutes: 120,
  });
  expect(server.pathVersion).toBe(2);
  await expectOnlyOwnStorage(page, [], "/app/journey/path");
  await audit(page, "the path after a change was applied");
});

test("test_one_assessment_runs_and_its_progress_reads_back_separately_from_the_step_state", async ({
  page,
  server,
}) => {
  // Arrange: the notebook is opened from the journey, which is where the lesson's frozen target
  // lives. The step fold records a `done` learn step while the skill it teaches is only practising.
  await signInAt(page, "/app/journey/notebook");
  // The ready page's one top-level heading names the activity the session started on.
  await expect(page.getByRole("heading", { level: 1, name: ACTIVITY.title })).toBeVisible();
  const lesson = page.getByRole("region", { name: "Lesson" });
  await expect(lesson).toBeVisible();
  // The rubric is the page header's since LR-10: it is listed above the lesson body, not inside the
  // card, and it carries the criterion the assessment step judges the response against.
  const notebookRubric = page.getByRole("region", {
    name: "The rubric your answer is judged against",
  });
  await expect(notebookRubric).toBeVisible();
  await expect(
    notebookRubric.getByRole("heading", { name: RUBRIC.criteria[0]?.statement ?? "" }),
  ).toBeVisible();
  await expect(
    lesson.getByRole("region", { name: "The rubric your answer is judged against" }),
  ).toHaveCount(0);
  expect(await precedes(page, notebookRubric, lesson)).toBe(true);

  // Act: the page's one action opens the assessment step with its frozen target.
  await page.getByRole("link", { name: "Write an answer for this lesson" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Assess your work" })).toBeVisible();

  // Assert: the whole rubric is readable before the learner types, and the target is frozen.
  const rubric = page.getByRole("region", {
    name: "The rubric your response is judged against",
  });
  await expect(rubric.getByRole("listitem")).toHaveCount(RUBRIC.criteria.length);
  const frozen = page.getByRole("region", {
    name: "The frozen material this attempt is judged against",
  });
  await expect(factValue(frozen, "Lesson version")).toHaveText("2");
  await expect(factValue(frozen, "Rubric")).toContainText(RUBRIC.version);

  // Act: one unassisted attempt is written and submitted, and the server judges it.
  await page.getByRole("textbox", { name: "Your response" }).fill(ATTEMPT_RESPONSE);
  await page
    .getByLabel("Assistance you received")
    .selectOption("No assistance: I worked this out independently");
  await page.getByRole("button", { name: "Submit this attempt" }).click();

  // Assert: the judgement is the server's, criterion by criterion, with no grade or score.
  const judgement = page.getByRole("region", { name: "The judgement of this attempt" });
  await expect(judgement).toBeVisible();
  expect(server.assessmentCalls.map((entry) => entry.path)).toEqual([
    `/api/v1/journeys/${JOURNEY_ID}/attempts`,
    `/api/v1/journeys/${JOURNEY_ID}/attempts/attempt:01a5b0c0-8000-7000-8000-000000000001/assessment`,
  ]);
  expect(server.assessmentCalls[0]?.body).toMatchObject({
    activity_id: "activity:01a5b0c0-4000-7000-8000-000000000001",
    lesson_version: 2,
    rubric_id: RUBRIC.id,
    rubric_version: RUBRIC.version,
    assistance: "unassisted",
  });
  const outcomes = judgement.locator("[data-outcome]");
  await expect(outcomes).toHaveCount(EVALUATION.criterion_results.length);
  await expect(outcomes.first()).toHaveAttribute("data-outcome", "met");
  await expect(outcomes.nth(1)).toHaveAttribute("data-outcome", "partially_met");
  await expect(judgement).not.toContainText(/\d\s*%/u);
  await expect(judgement.locator("progress, meter, output")).toHaveCount(0);

  // Act: the path page is opened for the same journey.
  await page.goto("/app/journey/path");
  const steps = page.getByRole("region", { name: "The steps of this path" });
  const shown = page.getByRole("region", { name: "What you have shown" });
  const done = page.getByRole("region", { name: "What you have done" });
  await expect(steps).toBeVisible();
  await expect(shown).toBeVisible();
  await expect(done).toBeVisible();

  // Assert: the step's own state and the skill's state are read from two documents and never merged.
  // Each step is one card in the page's ordered list; the first card is the learn step, and its key
  // is read from the card even though the page keeps the identifiers inside a disclosure.
  const stepList = steps.getByRole("list", { name: "The steps of this path" });
  const learnCard = stepList.locator(":scope > li").filter({ hasText: STEP_KEYS.learn }).first();
  await expect(stepList.locator(":scope > li").first()).toContainText(STEP_KEYS.learn);
  await expect(learnCard).toContainText("Done");
  // LR-06 prints the fold's own reason as the card's one state sentence, so the fixed `done` note is
  // now the fallback for a fold that gave no reason; the card still reports the step's state, and the
  // page's own account of the two documents below keeps the note's claim that it is not a skill state.
  await expect(learnCard).toContainText("The learn step's own reading was recorded.");
  await expect(shown.getByText("Practising: 1 skill")).toBeVisible();
  await expect(shown).toContainText("skill:deterministic-fixtures");
  // The demonstrated group links the record that proved it, and no other group offers evidence. It
  // is one list item headed by its own count, so its evidence is read from that group, not a row.
  const demonstratedGroup = shown
    .getByRole("heading", { level: 3, name: "Demonstrated: 1 skill" })
    .locator("xpath=ancestor::li[1]");
  await expect(demonstratedGroup).toBeVisible();
  await expect(demonstratedGroup).toContainText(
    "evidence:01a5b0c0-a000-7000-8000-000000000001",
  );
  // Every other group states that no record supports it, so evidence is never borrowed across groups.
  await expect(shown).toContainText("No evidence record supports this state, so none is shown.");
  await expect(shown.locator("dt:text-is(\"Needs review\")")).toBeVisible();
  // The two documents the page read are stated as two, with their own pins.
  const pins = page.getByRole("region", { name: "How these two documents were read" });
  await expect(factValue(pins, "Path version")).toHaveText("1");
  await expect(factValue(pins, "Goal version")).toHaveText("3");
  await expect(pins).toContainText(
    "a completed step cannot be read as a demonstrated skill",
  );
  await expectOnlyOwnStorage(page, [], "/app/journey/path");
  await audit(page, "the path after one assessment");
});

test("test_the_export_downloads_and_journey_deletion_removes_the_journey", async ({
  page,
  server,
}) => {
  // Arrange: the approved plan version is the one the export renders and downloads.
  await signInAt(page, "/app/journey/export");
  // The page's own title is asserted exactly: the note it renders as a preview carries its own
  // `# Journey export` heading, so a substring match would resolve to two level-one headings as
  // soon as that preview arrives and would depend on which of the two reads landed first.
  await expect(page.getByRole("heading", { level: 1, name: "Export", exact: true })).toBeVisible();

  // Assert: the render filed one note and the page names the file the server serves.
  const facts = page.getByRole("region", { name: "The artefact this render filed" });
  await expect(facts).toBeVisible();
  await expect(factValue(facts, "Plan version")).toHaveText(String(PLAN_VERSION));
  const preview = page.getByRole("region", { name: "Preview of the committed note" });
  await expect(preview).toContainText("Journey export");
  const sections = page.getByRole("region", { name: "The eight sections of the note" });
  await expect(sections.getByRole("listitem")).toHaveCount(8);
  await expect(sections).toContainText("Present in this artefact");
  await expect(
    page.getByRole("region", { name: "Warnings this render raised" }),
  ).toContainText("SECTION_OMITTED");
  const manifest = page.getByRole("region", {
    name: "Sources behind this note, by metadata only",
  });
  await expect(manifest).toContainText("Metadata only; the export carries no source text");

  // Act: the download is taken.
  const downloadEvent = page.waitForEvent("download");
  await page.getByRole("button", { name: /^Download the export note/u }).click();
  const download = await downloadEvent;

  // Assert: the browser receives the file the server named, and the bytes it saved are the note.
  expect(download.suggestedFilename()).toBe(`journey-export-plan-v${String(PLAN_VERSION)}.md`);
  await expect(
    page.getByText(
      `The download started with the filename journey-export-plan-v${String(PLAN_VERSION)}.md`,
    ),
  ).toBeVisible();
  const savedPath = await download.path();
  if (savedPath === null) {
    throw new Error("the downloaded export note was not saved to a file");
  }
  const savedNote = await readTextFile(savedPath);
  expect(savedNote).toContain("# Journey export");
  expect(savedNote).toContain("## 2. Weekly roadmap");
  expect(savedNote, "the saved note is the committed artefact, not a second rendering").toContain(
    "Synthetic export text for one approved plan version.",
  );
  const renders = server.exportCalls.filter((entry) => entry.method === "POST");
  const reads = server.exportCalls.filter((entry) => entry.method === "GET");
  expect(reads.map((entry) => entry.path)).toEqual([`/api/v1/journeys/${JOURNEY_ID}/export`]);
  expect(renders.length, "the page asked the server to render the note").toBeGreaterThanOrEqual(1);
  for (const render of renders) {
    expect(render.path).toBe(`/api/v1/journeys/${JOURNEY_ID}/export`);
    // The render names no plan version, so it renders the journey's approved one.
    expect(render.body).toEqual({});
  }
  await audit(page, "the export page");

  // Act: the data page's danger zone is opened and the journey is deleted in two steps.
  await page.goto("/app/settings/data");
  await expect(page.getByRole("heading", { level: 1, name: "Data and privacy" })).toBeVisible();
  const danger = page.getByRole("region", { name: "Delete a journey or a source" });
  await expect(danger).toBeVisible();
  await expect(danger).toContainText("Your skill profile survives.");
  await expect(danger).toContainText("Journey version1");
  await danger.getByRole("button", { name: "Open the journey deletion confirmation" }).click();
  const step = danger.getByRole("group", { name: /This is the confirmation step/u });
  await expect(step).toBeVisible();
  await expect(danger.getByText("This is the confirmation step, and nothing has been sent.")).toBeVisible();
  expect(server.deletionCalls).toHaveLength(0);
  await danger.getByLabel("Type the journey title to confirm").fill(JOURNEY_TITLE);
  await danger.getByRole("button", { name: "Delete this journey and its derived data" }).click();

  // Assert: the receipt is the server's own evidence, row counts and hash included.
  await expect(danger.getByText("The journey was deleted")).toBeVisible();
  await expect(
    danger.getByRole("table", { name: "Rows the server removed, by stored family" }),
  ).toBeVisible();
  await expect(danger).toContainText("5".repeat(64));
  expect(server.deletionCalls).toHaveLength(1);
  expect(server.deletionCalls[0]).toMatchObject({
    method: "DELETE",
    path: `/api/v1/journeys/${JOURNEY_ID}`,
  });
  expect(server.deletionCalls[0]?.body).toMatchObject({ confirmed: true, expected_version: 1 });
  expect(server.journeyExists).toBe(false);
  await expectOnlyOwnStorage(page, [], "/app/settings/data");
  await audit(page, "the data page after a journey deletion");

  // Assert: the journey the flow created is gone, so the deletion removed the journey itself.
  await page.goto("/app/journey");
  await expect(page.getByRole("heading", { level: 1, name: "Journey" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Create journey" })).toBeVisible();
});

test("test_the_whole_journey_holds_at_375_px_with_reduced_motion", async ({ page }) => {
  // Arrange: the visitor asks for less motion, and the viewport is a small phone in portrait.
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.setViewportSize(PHONE_VIEWPORT);
  await signInAt(page, "/app/journey/goal");

  /** Reports what one address measured at this viewport. */
  type Widths = {
    /** The document's own scroll width. */
    readonly scrollWidth: number;
    /** The document's client width. */
    readonly clientWidth: number;
    /** Visible controls of the main landmark outside the viewport, described with their box. */
    readonly outside: readonly string[];
    /** Visible controls of the main landmark that cannot take focus. */
    readonly unfocusable: readonly string[];
    /** Elements still running a transition or an animation under the reduced-motion preference. */
    readonly moving: readonly string[];
  };

  /**
   * Measures the page it is handed with every disclosure opened.
   *
   * A closed disclosure keeps its controls out of the tab order and gives them no box, which is
   * deliberate behaviour rather than a keyboard defect. Each closed disclosure under the main
   * landmark is therefore opened before the scan, so the controls the page can expose are still
   * proved to fit and to take focus, and the ones that were closed are restored afterwards.
   * @returns The document width, the offending controls and every moving element.
   */
  const measure = (): Promise<Widths> =>
    // The helper is defined inside the evaluated function so it runs in the browser.
    page.evaluate(() => {
      /**
       * Reports whether one control sits inside a horizontally scrollable ancestor.
       * @param control The control being measured.
       * @returns True when an ancestor scrolls sideways.
       */
      const inScroller = (control: Element): boolean => {
        let parent = control.parentElement;
        while (parent !== null) {
          const overflow = getComputedStyle(parent).overflowX;
          if (overflow === "auto" || overflow === "scroll") {
            return true;
          }
          parent = parent.parentElement;
        }
        return false;
      };
      const main = document.querySelector("main");
      const outside: string[] = [];
      const unfocusable: string[] = [];
      const wasClosed: HTMLDetailsElement[] = [];
      if (main === null) {
        outside.push("the page rendered no main landmark");
      } else {
        for (const disclosure of main.querySelectorAll("details")) {
          if (!disclosure.open) {
            disclosure.open = true;
            wasClosed.push(disclosure);
          }
        }
        for (const control of main.querySelectorAll("button, a[href], input, select, textarea")) {
          if (!(control instanceof HTMLElement)) {
            continue;
          }
          const rect = control.getBoundingClientRect();
          if (rect.width === 0 && rect.height === 0) {
            continue;
          }
          const name = `${control.tagName.toLowerCase()}#${control.id === "" ? "-" : control.id}`;
          // A control inside its own horizontal scroll container is reachable by scrolling that
          // box, so it is not a layout defect; the box itself must fit, which the document width
          // proves. The container is found by its computed overflow rather than by a class name,
          // because the stylesheets are modules and their names are hashed.
          if (inScroller(control)) {
            continue;
          }
          if (rect.left < -1 || rect.right > window.innerWidth + 1) {
            outside.push(
              `${name} [${String(Math.round(rect.left))}, ${String(Math.round(rect.right))}]`,
            );
          }
          if (!control.hasAttribute("disabled")) {
            control.focus();
            if (document.activeElement !== control) {
              unfocusable.push(name);
            }
          }
        }
      }
      const moving: string[] = [];
      for (const element of document.querySelectorAll("body, body *")) {
        const style = getComputedStyle(element);
        const durations = [
          ...style.transitionDuration.split(","),
          ...style.animationDuration.split(","),
        ].map((value) => value.trim());
        if (durations.some((value) => value !== "" && value !== "0s")) {
          moving.push(element.tagName.toLowerCase());
        }
      }
      // The width is read with every disclosure open, because that is the widest state the page can
      // render; only then is the page left the way the reader had it.
      const scrollWidth = document.documentElement.scrollWidth;
      const clientWidth = document.documentElement.clientWidth;
      for (const disclosure of wasClosed) {
        disclosure.open = false;
      }
      return {
        scrollWidth,
        clientWidth,
        outside,
        unfocusable,
        moving: [...new Set(moving)],
      };
    });

  /**
   * Asserts one address fits the viewport, keeps every control reachable and runs no motion.
   * @param state Name of the state being measured, used in the failure messages.
   */
  const expectFits = async (state: string, heading: string): Promise<void> => {
    await expect(page.getByRole("heading", { level: 1, name: heading, exact: true })).toBeVisible();
    const widths = await measure();
    expect(
      widths.scrollWidth,
      `${state} scrolled sideways at 375 px: ${String(widths.scrollWidth)} > ${String(
        widths.clientWidth,
      )}`,
    ).toBeLessThanOrEqual(widths.clientWidth);
    expect(widths.outside, `${state} placed a control outside the 375 px viewport`).toEqual([]);
    expect(widths.unfocusable, `${state} hid an enabled control from the keyboard`).toEqual([]);
    expect(widths.moving, `${state} still animated under a reduced-motion preference`).toEqual([]);
    expect(
      await page.evaluate(() => matchMedia("(prefers-reduced-motion: reduce)").matches),
      "the reduced-motion preference did not reach the page",
    ).toBe(true);
    await audit(page, `${state} at 375 px with reduced motion`);
  };

  // Assert: the goal page fits, and the shell's rail is a drawer with one opener at this width.
  await expect(page.getByRole("heading", { level: 1, name: "Goal and gap" })).toBeVisible();
  const navigation = page.getByRole("navigation", { name: "Main" });
  const opener = navigation.getByRole("button", { name: "Open the main menu" });
  await expect(opener).toBeVisible();
  await expect(opener).toHaveAttribute("aria-expanded", "false");
  await expectFits("the goal page", "Goal and gap");
  // Nothing persists from this leg either: the address names no identifier and storage stays empty.
  await expectOnlyOwnStorage(page, [], "/app/journey/goal");

  // Assert: the gap's own region is reachable and readable on a phone, without a sideways scroll.
  const gap = page.getByRole("region", { name: "The gap for this goal" });
  await gap.scrollIntoViewIfNeeded();
  await expect(gap.getByText("Evidenced by accepted work: 1 skill")).toBeVisible();

  // Act and assert: the keyboard reaches the gap editor's own search control at this width, and its
  // removal control for the goal's first target as well.
  const editor = page.getByRole("region", { name: "Change what this goal asks for" });
  await expect(editor).toBeVisible();
  const search = editor.getByRole("combobox", { name: "Find a reviewed skill to add" });
  await tabTo(page, search, 120);
  await expect(search).toBeFocused();
  const removal = editor.getByRole("button", { name: "Remove this target" }).first();
  await expect(removal).toBeVisible();

  // Assert: each remaining page of the flow fits, audits and stays quiet at this width.
  await page.goto("/app/journey/path");
  await expect(page.getByRole("heading", { level: 1, name: "Your path and progress" })).toBeVisible();
  await expectFits("the path page", "Your path and progress");

  await page.goto("/app/journey/plan");
  await expect(page.getByRole("heading", { level: 1, name: "Plan" })).toBeVisible();
  await expect(page.getByRole("region", { name: "Weekly budget" })).toBeVisible();
  await expectFits("the plan page", "Plan");

  await page.goto("/app/journey/progress");
  await expect(page.getByRole("heading", { level: 1, name: "Progress" })).toBeVisible();
  await expect(page.getByRole("region", { name: "Next action" })).toBeVisible();
  await expectFits("the progress page", "Progress");

  await page.goto("/app/journey/notebook");
  await expect(page.getByRole("heading", { level: 1, name: ACTIVITY.title })).toBeVisible();
  await expect(page.getByRole("region", { name: "Lesson" })).toBeVisible();
  await expectFits("the notebook page", ACTIVITY.title);

  await page.goto("/app/journey/export");
  await expect(page.getByRole("heading", { level: 1, name: "Export" })).toBeVisible();
  await expect(page.getByRole("region", { name: "Preview of the committed note" })).toBeVisible();
  await expectFits("the export page", "Export");

  await page.goto("/app/settings/data");
  await expect(page.getByRole("heading", { level: 1, name: "Data and privacy" })).toBeVisible();
  await expect(page.getByRole("region", { name: "Delete a journey or a source" })).toBeVisible();
  await expectFits("the data and privacy page", "Data and privacy");
});
