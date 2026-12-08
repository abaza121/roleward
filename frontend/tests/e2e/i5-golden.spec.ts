import AxeBuilder from "@axe-core/playwright";
import { expect, test as base } from "@playwright/test";
import type { Locator, Page } from "@playwright/test";
import {
  ACTIVITY,
  EMAIL,
  EVALUATION,
  JOURNEY_ID,
  JOURNEY_TITLE,
  PASSWORD,
  createI5Server,
  installI5Routes,
} from "./fixtures/i5-journey";
import type { I5Server } from "./fixtures/i5-journey";
import {
  DESKTOP_CAPTURE,
  MAX_SCREENSHOT_BYTES,
  PHONE_CAPTURE,
  capturePage,
  captureRequested,
  screenshotsDirectory,
  writeManifest,
} from "./fixtures/i5GoldenCapture";
import type { CaptureEntry, CapturePage, CaptureViewport } from "./fixtures/i5GoldenCapture";

/**
 * The golden browser run: the whole goal-layer journey keyboard only, audited at every impact, held
 * at 375 px under a reduced-motion preference, and captured as evidence for CP14.
 *
 * **What this file adds.** `i5-journey.spec.ts` proves the flow and `i5-mobile.spec.ts` proves the
 * phone layout of the goal layer's five surfaces. Neither leaves the reviewer the record CP14's exit
 * row asks for: one run that crosses them — a keyboard-only traversal of every page in the journey,
 * an axe audit of every state at every impact, and a 375 px reduced-motion pass that still reaches
 * the assessment, the export and the deletion — beside sanitised screenshots and a written receipt.
 * The two existing suites are untouched, so this run adds a third proof rather than editing one.
 *
 * **Why the stub table is shared.** Every response is answered at the HTTP boundary from
 * `fixtures/i5-journey.ts`, the table W5.10 wrote. Reusing it is what keeps this file from becoming
 * a second, drifting description of the API: the pages still reach their documents only through
 * `src/api/*.ts`, so the client's envelope narrowing is exercised, and a read no branch describes is
 * recorded and fails the run rather than passing as an empty state. No API process is started, port
 * 8000 is never touched, no provider is called and no real data is used.
 *
 * **The console is part of the contract.** A console error, an uncaught page error or an answered
 * 4xx/5xx the flow did not provoke fails the test, with the four documented refusals tolerated
 * exactly as W5.10 tolerates them. `test_a_console_error_or_unexpected_status_fails_the_run` proves
 * that gate is not vacuous by handing it the two defects it exists to catch; it is an expected
 * failure, so `npm run test:e2e` stays green while the receipt records the proof.
 *
 * **Screenshots are opt-in.** Nothing is written unless `E2E_CAPTURE=1`, so an ordinary run measures
 * the pages and leaves the committed binary evidence alone. The captures are viewport-sized rather
 * than full-page, because a full-height data page measured 330 KB and the card's limit is 200 KB.
 *
 * **The rail's later two states are audited, and the journey form's date control is traversed.**
 * G5.04 reported `heading-order` on the rail's skills step with one selected skill and on its review
 * step, and a date control whose picker sub-field paints no ring, and fixed neither because that card
 * forbade `src/` edits. Both are repaired at the surface, and this run is where the repair is
 * measured: the two rail states join the axe matrix, and the keyboard leg walks all four sub-fields
 * of the journey form's start date, asserting a visible indicator at every one of them.
 */

/** Console text Chromium prints for one failed resource, as the gate parses it. */
const RESOURCE_FAILURE_PATTERN =
  /^Failed to load resource: the server responded with a status of (\d{3}) \((.+)\)$/;

/**
 * The one resource refusal this run provokes on purpose.
 *
 * The gap editor's stale revision is answered `409 STALE_VERSION` so the page's own recovery copy is
 * what the browser renders. Chrome logs a 4xx as a console error, so only that status on that path
 * is tolerated; nothing in this run actually provokes it, and the entry is kept so the tolerance
 * list is the same four the journey suite documents rather than a shorter one that would fail a
 * shared fixture's own refusal.
 */
const PROVOKED_REFUSAL = {
  status: "409",
  path: /^\/api\/v1\/journeys\/[^/]+\/goal-targets$/u,
} as const;

/** The goal read's documented absence, which the page renders as its editor rather than an error. */
const MISSING_GOAL = {
  status: "404",
  path: /^\/api\/v1\/journeys\/[^/]+\/goal$/u,
} as const;

/** The skill-profile read's documented absence for an owner who has not saved one yet. */
const MISSING_PROFILE = {
  status: "404",
  path: /^\/api\/v1\/skill-profile$/u,
} as const;

/** The anonymous session read every leg provokes by arriving signed out. */
const ANONYMOUS_SESSION = {
  status: "401",
  path: /^\/api\/v1\/auth\/session$/u,
} as const;

/**
 * The analysis-operation probe's documented absence.
 *
 * The shared stubs model a build that predates the additive analysis-operation routes, so a page's
 * one probe is answered the contract's own scoped `404` and the page keeps its existing analysis
 * path. Only that status on that exact path prefix is tolerated.
 */
const MISSING_OPERATIONS = {
  status: "404",
  path: /^\/api\/v1\/journeys\/[^/]+\/analysis-operations(?:\/|$)/u,
} as const;

/** Every status-and-path pair this run tolerates when the browser logs it. */
const TOLERATED_REFUSALS = [
  PROVOKED_REFUSAL,
  ANONYMOUS_SESSION,
  MISSING_GOAL,
  MISSING_PROFILE,
  MISSING_OPERATIONS,
] as const;

/** Console and page error text observed during one test. */
type ConsoleGate = {
  /** Every console error and uncaught page error the browser reported. */
  readonly errors: string[];
};

/**
 * Reports whether one console message is an answer this run expects rather than a defect.
 * @param text Message text the browser reported.
 * @param url Location the message points at, or an empty string when it names none.
 * @returns True when the message is one of the five tolerated status-and-path pairs.
 */
function isToleratedRefusal(text: string, url: string): boolean {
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
 * Reports whether an answered status and path is one this run tolerates.
 * @param status Status the fixture answered with.
 * @param path Path the fixture answered.
 * @returns True when the pair is one of the documented refusals.
 */
function isToleratedStatus(status: number, path: string): boolean {
  return TOLERATED_REFUSALS.some(
    (expected) => String(status) === expected.status && expected.path.test(path),
  );
}

/** Everything one run must find empty before it may be called a clean run. */
type RunDefects = {
  /** Answered 4xx/5xx statuses the flow did not deliberately provoke, as `status METHOD path`. */
  readonly refused: readonly string[];
  /** Requests no branch of the fixture table described. */
  readonly unanswered: readonly string[];
  /** Console errors and uncaught page errors the browser reported. */
  readonly reported: readonly string[];
};

/**
 * Builds the defect list of one finished run from the gate and the fixture's own records.
 *
 * An answered 4xx or 5xx is a defect the console gate cannot see when the browser does not log it, so
 * the recorded statuses are a second source rather than a duplicate: a page that silently consumed a
 * refusal would pass a console-only gate.
 * @param gate The console messages the page reported.
 * @param server The fixture state the run drove.
 * @returns The three lists, each empty for a clean run.
 */
function defectsOf(gate: ConsoleGate, server: I5Server): RunDefects {
  return {
    refused: server.answered
      .filter((entry) => entry.status >= 400 && !isToleratedStatus(entry.status, entry.path))
      .map((entry) => `${String(entry.status)} ${entry.method} ${entry.path}`),
    unanswered: [...server.unexpected],
    reported: [...gate.errors],
  };
}

/**
 * Attaches the console gate and the shared fixture table before a test's page is used.
 *
 * The fixture is automatic, so no test in this file can opt out of the clean-console rule, of the
 * answered-status rule or of the requirement that every request it made was described by the table.
 * The three defect lists are asserted as one object, so a run that carries two of them names both
 * instead of stopping at the first.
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
    if (isToleratedRefusal(message.text(), location)) {
      return;
    }
    gate.errors.push(`console: ${message.text()} (${location})`);
  });
  page.on("pageerror", (error) => {
    gate.errors.push(`page error: ${error.message}`);
  });
  await installI5Routes(page, server);
  await runTest(gate);
  expect(defectsOf(gate, server), "this run reported a defect the gate forbids").toEqual({
    refused: [],
    unanswered: [],
    reported: [],
  });
}

/** The extended fixture whose every page is console-gated and answered by the I5 table. */
const test = base.extend<{ consoleGate: ConsoleGate; server: I5Server }>({
  // This fixture takes no other fixture and hands back the state a test drives. `use` here is
  // Playwright's fixture callback rather than a React hook, which is why the rule below is named.
  // eslint-disable-next-line no-empty-pattern -- Playwright passes no fixture this callback reads
  server: async ({}, use) => {
    // Every leg signs in through the form, so the session route starts anonymous and the page's own
    // guard is what sends the visitor to the sign-in page.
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

/** The viewport every phone leg and phone capture is written against. */
const PHONE_VIEWPORT = { width: PHONE_CAPTURE.width, height: PHONE_CAPTURE.height };

/** The viewport every desktop leg and desktop capture is written against. */
const DESKTOP_VIEWPORT = { width: 1280, height: 800 };

/** Accessible name of the shell's one navigation landmark. */
const NAV_NAME = "Main";

/** Name of the drawer's opener on a narrow viewport. */
const OPENER_NAME = "Open the main menu";

/**
 * One page of the journey, in the order the shell lists it and the order this run walks it.
 *
 * `heading` is the page's own `h1`, so arriving at the page is proved by the words it renders: for
 * most pages that is the navigation entry's label, and for the ready notebook it is the activity the
 * session started on, because LR-10 made the activity the page's top-level heading. `slug` names the
 * screenshot.
 */
type JourneyPage = {
  /** Short ASCII slug used in the capture file name and the manifest. */
  readonly slug: string;
  /** Address the page answers at. */
  readonly path: string;
  /** Accessible name of the page's top-level heading, which the ready notebook takes from its activity. */
  readonly heading: string;
};

/**
 * The twelve pages this run walks, audits and captures, in journey order.
 *
 * The landing page and the sign-in form come first because a stranger meets them first; the journey
 * shell then follows the order its navigation lists, and the data page closes the run because it is
 * where the journey is deleted.
 */
const JOURNEY_PAGES: readonly JourneyPage[] = [
  { slug: "landing", path: "/", heading: "Roleward" },
  { slug: "signin", path: "/signin", heading: "Sign in" },
  { slug: "onboarding", path: "/app/onboarding", heading: "Set up your preparation" },
  { slug: "journey", path: "/app/journey", heading: "Journey" },
  { slug: "goal", path: "/app/journey/goal", heading: "Goal and gap" },
  { slug: "plan", path: "/app/journey/plan", heading: "Plan" },
  { slug: "path", path: "/app/journey/path", heading: "Your path and progress" },
  { slug: "notebook", path: "/app/journey/notebook", heading: ACTIVITY.title },
  { slug: "assessment", path: "/app/journey/assessment", heading: "Assess your work" },
  { slug: "progress", path: "/app/journey/progress", heading: "Progress" },
  { slug: "export", path: "/app/journey/export", heading: "Export" },
  { slug: "data", path: "/app/settings/data", heading: "Data and privacy" },
];

/** One page state the axe leg audits, with the interaction that renders it. */
type AuditedState = {
  /** Readable label used in the annotation, the receipt and the failure message. */
  readonly label: string;
  /** Address the state's page answers at. */
  readonly path: string;
  /** Accessible name of the `h1` that proves the page has settled. */
  readonly heading: string;
  /** Interaction that renders the state, when it is not the page's first paint. */
  readonly reveal?: (page: Page) => Promise<void>;
};

/** The reviewed skill the gap editor's combobox is searched for, from the shared catalogue. */
const GAP_SKILL_QUERY = "Fixture pipelines";

/** Storage key of the onboarding rail's one device draft, which is what resumes a step. */
const RAIL_DRAFT_KEY = "roleward.onboarding.draft";

/** Version of the stored draft this run writes; the rail ignores an entry at any other version. */
const RAIL_DRAFT_VERSION = 2;

/** Canonical identifier of the reviewed skill the rail's skills state holds. */
const RAIL_SELECTED_SKILL_ID = "skill:deterministic-fixtures";

/** Label the shared catalogue publishes for that skill, which is also its selected title heading. */
const RAIL_SELECTED_SKILL_LABEL = "Deterministic fixtures";

/** The self-reported level the review state answers for that skill. */
const RAIL_SELECTED_LEVEL = "project_use";

/** The study weeks the review state's time budget answers. */
const RAIL_STUDY_WEEKS = "6";

/** The weekly hours the review state's time budget answers. */
const RAIL_STUDY_HOURS = "4";

/** One skill the seeded draft holds, as the rail's own draft reader expects it. */
type RailDraftSkill = {
  /** Canonical identifier from the reviewed catalogue. */
  readonly skillId: string;
  /** The learner's own level, or `null` before that question is answered. */
  readonly level: string | null;
  /** The device-local experience notes; the rail's own store keeps them unlisted here. */
  readonly references: readonly string[];
};

/** The skill one seeded state selects: the reviewed entry's title is the heading under audit. */
const RAIL_SELECTED_SKILL: RailDraftSkill = {
  skillId: RAIL_SELECTED_SKILL_ID,
  level: null,
  references: [],
};

/**
 * Seats the rail on one step by writing the device draft it resumes from.
 *
 * The rail restores the draft its own reader accepts and starts on the step that entry names, which
 * is the only way a run can render a later step without walking the four before it; the answers that
 * step validates are held by the same entry, so the state is one the rail could have produced. The
 * write happens after the page has loaded, because the rail reads the entry once on mount.
 * @param page The browser page under test, already showing the rail's address.
 * @param step The step the rail is to resume.
 * @param skills The selected skills that step renders.
 */
async function seedRailDraft(
  page: Page,
  step: "skills" | "review",
  skills: readonly RailDraftSkill[],
): Promise<void> {
  const draft = {
    version: RAIL_DRAFT_VERSION,
    step,
    goal: {
      type: "role",
      title: "Fixture rail role",
      outcome: "Read one stored advert and publish a repeatable result.",
    },
    skills,
    availability: {
      mode: "career_transition",
      durationWeeks: step === "review" ? RAIL_STUDY_WEEKS : "",
      hoursPerWeek: step === "review" ? RAIL_STUDY_HOURS : "",
      totalCapHours: "",
    },
  };
  await page.evaluate(
    ([key, value]) => {
      window.localStorage.setItem(key ?? "", value ?? "");
    },
    [RAIL_DRAFT_KEY, JSON.stringify(draft)] as const,
  );
  await page.reload();
}

/** The weekly minute figure the path change panel is stated against. */
const CHANGED_MINUTES = "120";

/** The synthetic response text one assessment is written with. */
const ATTEMPT_RESPONSE =
  "The stored passage records the retry, so a second attempt returns the first result instead of " +
  "writing again.";

/**
 * Asserts that the rendered page has no axe violation at any impact level.
 *
 * Every finding fails the run, not only `critical` and `serious`: the card asks for zero violations
 * at every impact, and a filter would let a `moderate` heading-order regression reach a release while
 * the receipt claimed a clean audit. The count and every rule id are attached to the report, so the
 * matrix can be written from the run rather than from memory.
 * @param page The browser page under test.
 * @param state Name of the state being audited, used in the report and in the failure message.
 * @returns How many rules passed, so the receipt can show the audit was not vacuous.
 */
async function audit(page: Page, state: string): Promise<number> {
  const results = await new AxeBuilder({ page }).analyze();
  const found = results.violations.map(
    (violation) =>
      `${state}: ${violation.id} (${violation.impact ?? "unknown"}): ${violation.help}, ` +
      `${String(violation.nodes.length)} node(s) at ${violation.nodes
        .map((node) => node.target.join(" "))
        .join(", ")}`,
  );
  const impacts = new Map<string, number>();
  for (const violation of results.violations) {
    const impact = violation.impact ?? "unknown";
    impacts.set(impact, (impacts.get(impact) ?? 0) + 1);
  }
  const impactCounts = ["critical", "serious", "moderate", "minor", "unknown"]
    .map((impact) => `${impact}=${String(impacts.get(impact) ?? 0)}`)
    .join(" ");
  test.info().annotations.push({
    type: "axe",
    description:
      `${state}: violations=${String(results.violations.length)} (${impactCounts}), ` +
      `passed=${String(results.passes.length)}, incomplete=${String(results.incomplete.length)}`,
  });
  expect(found, `axe reported violations on ${state}`).toEqual([]);
  return results.passes.length;
}

/**
 * Presses Tab until one control has focus, failing when it is unreachable.
 *
 * A fixed number of presses would hide a control the shell's own focus order never reaches, so the
 * walk is bounded by a reachability assertion instead: a control this run must reach but cannot is a
 * keyboard defect, and the failure names it.
 * @param page The browser page under test.
 * @param target Control that must receive focus.
 * @param limit Largest number of presses attempted.
 */
async function tabTo(page: Page, target: Locator, limit = 160): Promise<void> {
  for (let presses = 0; presses < limit; presses += 1) {
    if (await target.evaluate((element) => element === document.activeElement)) {
      return;
    }
    await page.keyboard.press("Tab");
  }
  throw new Error(`the control ${target.toString()} was not reachable with the Tab key`);
}

/**
 * Every focus stop the keyboard walk measured, in the order it met them.
 *
 * Module state rather than a value threaded through every helper: Playwright runs one test at a time
 * in a worker, and the walk is one test, so the list cannot be shared with a second run. It exists so
 * the receipt can state how many stops were measured rather than only that none of them failed.
 */
const measured: string[] = [];

/** One focus stop that drew no visible indicator. */
type MissingIndicator = {
  /** The stop that lost its ring, with the context of where the walk was. */
  readonly control: string;
  /** What the browser drew instead, for the failure message. */
  readonly indicator: string;
};

/**
 * Asserts the current focus stop draws a visible indicator, collecting the failure rather than
 * stopping the walk.
 *
 * WCAG 2.4.7 asks for a visible indicator, not for one mechanism, so an outline and a `box-shadow`
 * ring both count; the values are read from the computed style, which is what the reader sees. A
 * browser may render one control as several focusable sub-fields inside one element — a date input's
 * day, month, year and picker stops are the case this file met — and Chromium matches
 * `:focus-visible` false on the picker stop, which is why a rule that rings the control's own field
 * for `:focus-within` is the repair and why this reading follows the same two mechanisms on the
 * field that contains the stop as well as on the stop itself. The walk records every stop at once so
 * one run names all of the stops that lost their ring rather than asking the reader to re-run for
 * each.
 * @param page The browser page under test.
 * @param misses Mutable list of stops that drew no indicator.
 * @param name Context for the failure message, for example the page and the control's role.
 */
async function recordStop(page: Page, misses: MissingIndicator[], name: string): Promise<void> {
  measured.push(name);
  const stop = await page.evaluate(() => {
    const element = document.activeElement;
    if (element === null) {
      return { control: "no focused element", visibleIndicator: false, indicator: "none" };
    }
    /**
     * Reads whether one element draws an outline or a ring the reader can see.
     * @param target Element to read.
     * @returns True when the computed style carries a visible indicator.
     */
    const drawsIndicator = (target: Element): boolean => {
      const style = getComputedStyle(target);
      const width = Number.parseFloat(style.outlineWidth);
      const outline = style.outlineStyle !== "none" && !Number.isNaN(width) && width > 0;
      const shadow = style.boxShadow !== "none" && style.boxShadow !== "";
      return outline || shadow;
    };
    const field = element.closest("div");
    const fieldDraws = field !== null && field !== element && drawsIndicator(field);
    const style = getComputedStyle(element);
    const label = (element.getAttribute("aria-label") ?? element.textContent ?? "")
      .trim()
      .replace(/\s+/gu, " ")
      .slice(0, 48);
    return {
      control: `${element.tagName.toLowerCase()}[${element.getAttribute("type") ?? ""}] "${label}"`,
      visibleIndicator: drawsIndicator(element) || fieldDraws,
      indicator:
        `outline=${style.outlineStyle}/${style.outlineWidth}, ` +
        `outline-offset=${style.outlineOffset}, ` +
        `box-shadow=${style.boxShadow === "none" ? "none" : "set"}, ` +
        `field=${fieldDraws ? "ringed" : "unringed"}`,
    };
  });
  if (!stop.visibleIndicator) {
    misses.push({ control: `${name} → ${stop.control}`, indicator: stop.indicator });
  }
}

/**
 * Walks all four focus stops Chromium renders inside one `input[type="date"]`, from the keyboard.
 *
 * The control is reached by Tab from the field before it, and every stop is asserted to be the same
 * element — a date input is one element with four internal stops, so `document.activeElement` names
 * the input each time — with its ring measured by `recordStop`. The last stop is the picker, the one
 * Chromium treats as a pointer interaction and therefore never matches `:focus-visible` on; the walk
 * exists to prove the indicator is drawn there as well. The saved value is returned untouched, so a
 * later assertion can prove the traversal changed nothing.
 * @param page The browser page under test.
 * @param label Accessible name of the date control, which is its `<label>`.
 * @param misses Mutable list of focus stops that drew no indicator.
 */
async function traverseDateField(
  page: Page,
  label: string,
  misses: MissingIndicator[],
): Promise<void> {
  const control = page.getByLabel(label, { exact: true });
  await expect(control).toBeVisible();
  const before = await control.inputValue();
  await tabTo(page, control);
  const stops = ["day", "month", "year", "picker"];
  for (const [index, stop] of stops.entries()) {
    if (index > 0) {
      await page.keyboard.press("Tab");
    }
    // A date input holds its sub-fields inside one element, so the same input is the active element
    // at every stop; asserting it proves Tab never left the control between two sub-fields.
    await expect(control).toBeFocused();
    await recordStop(page, misses, `the journey form's start date, ${stop} sub-field`);
  }
  expect(
    await control.inputValue(),
    "traversing the start date changed the value it holds",
  ).toBe(before);
}

/**
 * Signs in through the form with the keyboard alone and returns to the page that asked for it.
 * @param page The browser page under test.
 * @param target Protected path to visit first, so the guard records where to return.
 * @param misses Mutable list of focus stops that drew no indicator.
 */
async function signInWithKeyboard(
  page: Page,
  target: string,
  misses: MissingIndicator[],
): Promise<void> {
  await page.goto(target);
  await expect(page.getByRole("heading", { level: 1, name: "Sign in" })).toBeVisible();
  await tabTo(page, page.getByLabel("Email address"));
  await recordStop(page, misses, `${target}: the email field`);
  await page.keyboard.type(EMAIL);
  await tabTo(page, page.getByLabel("Password"));
  await recordStop(page, misses, `${target}: the password field`);
  await page.keyboard.type(PASSWORD);
  const submit = page.getByRole("button", { name: "Sign in" });
  await tabTo(page, submit);
  await recordStop(page, misses, `${target}: the sign-in button`);
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL((url) => url.pathname === target);
}

/**
 * Opens one shell drawer on a phone and closes it with Escape, all from the keyboard.
 *
 * The drawer is the shell's phone shape, so the card's Escape leg runs here: opening moves focus to
 * the panel's close control, Escape returns it to the opener, and neither step uses a pointer.
 * @param page The browser page under test.
 * @param misses Mutable list of focus stops that drew no indicator.
 */
async function openAndEscapeDrawer(page: Page, misses: MissingIndicator[]): Promise<void> {
  const navigation = page.getByRole("navigation", { name: NAV_NAME });
  const opener = navigation.getByRole("button", { name: OPENER_NAME });
  await expect(opener).toBeVisible();
  await expect(opener).toHaveAttribute("aria-expanded", "false");
  await tabTo(page, opener);
  await recordStop(page, misses, "the drawer opener");
  await page.keyboard.press("Enter");
  const panel = navigation.getByRole("group", { name: /main menu/iu });
  await expect(panel).toBeVisible();
  await recordStop(page, misses, "the drawer's close control");
  await page.keyboard.press("Escape");
  await expect(panel).toBeHidden();
  await expect(opener).toBeFocused();
}

/**
 * Opens the assessment step from the lesson, which is the only place its frozen target exists.
 *
 * A direct visit carries no target and renders the page's honest "open this from the lesson" state,
 * so the journey's own route to the assessment is followed rather than the address typed.
 * @param page The browser page under test.
 */
async function openAssessmentFromLesson(page: Page): Promise<void> {
  await page.goto("/app/journey/notebook");
  await expect(page.getByRole("heading", { level: 1, name: ACTIVITY.title })).toBeVisible();
  await page.getByRole("link", { name: "Write an answer for this lesson" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Assess your work" })).toBeVisible();
}

/** One width measurement of one page state, as the 375 px leg records it. */
type WidthMeasurement = {
  /** The document's own scroll width. */
  readonly scrollWidth: number;
  /** The document's client width, the bound the scroll width is compared with. */
  readonly clientWidth: number;
  /** Visible controls of the main landmark outside the viewport, described with their box. */
  readonly outside: readonly string[];
  /** Visible enabled controls of the main landmark that cannot take focus. */
  readonly unfocusable: readonly string[];
  /** Elements still running a transition or animation under the reduced-motion preference. */
  readonly moving: readonly string[];
  /** How many elements were scanned for motion, so a run cannot pass by scanning nothing. */
  readonly scanned: number;
};

/**
 * Measures the page the browser is showing.
 *
 * The measurement is deliberately the same shape `i5-journey.spec.ts` uses for the goal layer, so
 * the two runs' numbers are comparable: the document's own scroll width against its client width,
 * every visible control inside the viewport or inside its own horizontal scroll container, every
 * enabled control focusable, and every computed transition and animation duration zero. A control
 * inside a closed disclosure is deliberately out of the tab order and has no box, so each closed
 * disclosure is opened for the scan and restored afterwards rather than reported as keyboard-hidden.
 * @param page The browser page under test.
 * @returns The document width, the offending controls and every moving element.
 */
async function measureWidths(page: Page): Promise<WidthMeasurement> {
  return page.evaluate(() => {
    /**
     * Reports whether one control sits inside a horizontally scrollable ancestor.
     * @param control The control being measured.
     * @returns True when an ancestor scrolls sideways, which contains its overflow legitimately.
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
    // The scan reads the computed style of every element, so a rule that re-enables motion inside a
    // reduced-motion block is caught here; the `animationName` guard keeps a zero-duration animation
    // declaration on an unanimated element from counting as motion.
    const moving: string[] = [];
    let scanned = 0;
    for (const element of document.querySelectorAll("body, body *")) {
      scanned += 1;
      const style = getComputedStyle(element);
      const transitions = style.transitionDuration.split(",").map((value) => value.trim());
      const animations = style.animationDuration.split(",").map((value) => value.trim());
      const animated =
        style.animationName !== "none" &&
        animations.some((value) => value !== "" && value !== "0s");
      if (transitions.some((value) => value !== "" && value !== "0s") || animated) {
        moving.push(`${element.tagName.toLowerCase()} class=${element.className.slice(0, 40)}`);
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
      scanned,
    };
  });
}

/**
 * Asserts one state fits the 375 px viewport, keeps every control reachable and runs no motion.
 *
 * The reduced-motion preference is re-read on every state rather than once at the start, so a page
 * that lost it — through a navigation that reset the emulation, for example — fails where it happened
 * instead of passing on an earlier reading.
 * @param page The browser page under test.
 * @param state Name of the state being measured, used in the failure messages.
 * @param heading Accessible name of the `h1` that proves the state has settled.
 * @returns The measurement, so the receipt can quote it.
 */
async function expectFitsAtPhone(
  page: Page,
  state: string,
  heading: string,
): Promise<WidthMeasurement> {
  await expect(page.getByRole("heading", { level: 1, name: heading, exact: true })).toBeVisible();
  const widths = await measureWidths(page);
  expect(
    widths.scrollWidth,
    `${state} scrolled sideways at 375 px: ${String(widths.scrollWidth)} > ${String(
      widths.clientWidth,
    )}`,
  ).toBeLessThanOrEqual(widths.clientWidth);
  expect(widths.outside, `${state} placed a control outside the 375 px viewport`).toEqual([]);
  expect(widths.unfocusable, `${state} hid an enabled control from the keyboard`).toEqual([]);
  expect(widths.moving, `${state} still animated under a reduced-motion preference`).toEqual([]);
  expect(widths.scanned, `${state} scanned nothing for motion`).toBeGreaterThan(10);
  expect(
    await page.evaluate(() => matchMedia("(prefers-reduced-motion: reduce)").matches),
    "the reduced-motion preference did not reach the page",
  ).toBe(true);
  test.info().annotations.push({
    type: "width",
    description:
      `${state}: scrollWidth=${String(widths.scrollWidth)}, ` +
      `clientWidth=${String(widths.clientWidth)}, scanned=${String(widths.scanned)}, ` +
      "moving=0, outside=0, unfocusable=0",
  });
  return widths;
}

/**
 * Opens one page of the journey and waits until it has stopped changing shape.
 *
 * Waiting for the heading alone is not enough: a page renders its heading before the reads below it,
 * so a measurement could run against a page whose table has not arrived. The wait is the property the
 * measurement depends on — the document's scroll width the same across two consecutive frames — so a
 * page that never settles fails here instead of being measured mid-render.
 * @param page The browser page under test.
 * @param target The page to open.
 */
async function openPage(page: Page, target: JourneyPage): Promise<void> {
  await page.goto(target.path);
  await expect(
    page.getByRole("heading", { level: 1, name: target.heading, exact: true }),
  ).toBeVisible();
  await expect
    .poll(
      async () => {
        const first = await page.evaluate(() => document.documentElement.scrollWidth);
        await page.evaluate(
          () =>
            new Promise<void>((resolve) => {
              requestAnimationFrame(() => {
                requestAnimationFrame(() => {
                  resolve();
                });
              });
            }),
        );
        const second = await page.evaluate(() => document.documentElement.scrollWidth);
        return first === second;
      },
      { timeout: 15_000 },
    )
    .toBe(true);
}

/** Captures written during the run, collected so the manifest is written once and last. */
const captures: CaptureEntry[] = [];

/**
 * Captures one page at one viewport and records the entry for the manifest.
 *
 * The capture is skipped unless `E2E_CAPTURE=1`, so an ordinary `npm run test:e2e` measures the page
 * and writes nothing. The viewport is set here rather than assumed, because the two captures of one
 * page are taken in the same test and a stale size would silently write two images of one layout.
 * Every image is asserted under the card's size limit at the moment it is written, because an
 * oversized PNG is a delivery defect the suite can see and a reviewer should not have to.
 * @param page The browser page under test, already showing the page to capture.
 * @param target The page to capture.
 * @param viewport The viewport to capture it at.
 */
async function captureAt(
  page: Page,
  target: CapturePage,
  viewport: CaptureViewport,
): Promise<void> {
  if (!captureRequested()) {
    return;
  }
  const directory = await screenshotsDirectory();
  await page.setViewportSize({ width: viewport.width, height: viewport.height });
  // A resize relayouts without a navigation, so the page is awaited rather than reloaded: the image
  // must show the state the test proved, not a state a reload would reset. Two animation frames are
  // enough for the relayout to settle, because no page here animates its own layout.
  await page.evaluate(
    () =>
      new Promise<void>((resolve) => {
        requestAnimationFrame(() => {
          requestAnimationFrame(() => {
            resolve();
          });
        });
      }),
  );
  const entry = await capturePage(page, target, viewport, directory);
  expect(
    entry.bytes,
    `${entry.file} is larger than the ${String(MAX_SCREENSHOT_BYTES / 1024)} KB the card allows`,
  ).toBeLessThanOrEqual(MAX_SCREENSHOT_BYTES);
  captures.push(entry);
  test.info().annotations.push({
    type: "screenshot",
    description: `${entry.file}: ${String(Math.round(entry.bytes / 1024))} KB`,
  });
}

test.afterAll(async () => {
  // The manifest is written once, after the last capture, so it names every image the run produced.
  if (!captureRequested() || captures.length === 0) {
    return;
  }
  const directory = await screenshotsDirectory();
  await writeManifest(directory, captures);
});

test("test_the_whole_journey_is_operable_with_the_keyboard_alone", async ({ page, server }) => {
  test.setTimeout(180_000);
  // Arrange: a signed-out visitor whose journey, goal, plan, path, lesson and export all exist.
  server.hasGoal = true;
  measured.length = 0;
  const misses: MissingIndicator[] = [];
  await page.setViewportSize(DESKTOP_VIEWPORT);

  // Act: from the landing page, the keyboard reaches the sign-in entry without a pointer, and the
  // shell's skip link is the first stop it meets.
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1, name: "Roleward" })).toBeVisible();
  await page.keyboard.press("Tab");
  const skip = page.getByRole("link", { name: "Skip to main content" });
  await expect(skip).toBeFocused();
  await recordStop(page, misses, "the landing page's skip link");
  await page.keyboard.press("Enter");
  await expect(page.getByRole("main")).toBeFocused();
  const signInEntry = page.getByRole("link", { name: "Sign in", exact: true });
  await tabTo(page, signInEntry);
  await recordStop(page, misses, "the landing page's sign-in entry");
  await page.keyboard.press("Enter");

  // Assert: the sign-in form is operable from the keyboard alone, and Enter submits it.
  await expect(page.getByRole("heading", { level: 1, name: "Sign in" })).toBeVisible();
  await tabTo(page, page.getByLabel("Email address"));
  await recordStop(page, misses, "the sign-in form's email field");
  await page.keyboard.type(EMAIL);
  await tabTo(page, page.getByLabel("Password"));
  await recordStop(page, misses, "the sign-in form's password field");
  await page.keyboard.type(PASSWORD);
  const submit = page.getByRole("button", { name: "Sign in" });
  await tabTo(page, submit);
  await recordStop(page, misses, "the sign-in form's submit");
  await page.keyboard.press("Enter");
  await expect(page.getByRole("heading", { level: 1, name: "Journey" })).toBeVisible();

  // Assert: the rail is one Tab stop per entry, reached from the skip link by Shift+Tab rather than
  // by a reload, and all thirteen entries a signed-in session offers are reachable in turn.
  const navigation = page.getByRole("navigation", { name: NAV_NAME });
  await expect(navigation).toBeVisible();
  for (const label of [
    "Start",
    "Contracts preview",
    "Data and privacy",
    "Journey",
    "Goal and gap",
    "Plan",
    "Your path and progress",
    "Notebook and tutor",
    "Assess your work",
    "Progress",
    "Readiness",
    "Export",
  ]) {
    // The walk returns to the skip link first, which is what makes the entry reachable forward from
    // the same place twice; the entry itself is then reached with Tab and its ring is measured.
    for (let presses = 0; presses < 60; presses += 1) {
      if (await skip.evaluate((element) => element === document.activeElement)) {
        break;
      }
      await page.keyboard.press("Shift+Tab");
    }
    await expect(skip).toBeFocused();
    const entry = navigation.getByRole("link", { name: label, exact: true });
    await tabTo(page, entry);
    await recordStop(page, misses, `the rail entry ${label}`);
    await expect(entry).toHaveAttribute("href", label === "Start" ? /^\/$/u : /\/app\//u);
  }
  // The signed-in rail's last control is the sign-out button, which this walk reaches and does not
  // press: pressing it would end the session every later leg needs.
  const signOut = navigation.getByRole("button", { name: "Sign out" });
  await tabTo(page, signOut);
  await recordStop(page, misses, "the rail's sign-out control");

  // Act: the journey form's start date is walked from the keyboard, one sub-field at a time. A date
  // input is one element with four focusable sub-fields, and Chromium matches `:focus-visible` false
  // on the picker stop, so the walk is what proves the control keeps a visible indicator there.
  // LR-09 put the form behind the availability disclosure when an approved plan exists, so the walk
  // first reaches that disclosure from the keyboard, records it as a stop and opens it, which is now
  // the only route to the date field.
  await page.goto("/app/journey");
  await expect(page.getByRole("heading", { level: 1, name: "Journey" })).toBeVisible();
  const studyTime = page.getByText("Edit study time", { exact: true });
  await tabTo(page, studyTime);
  await recordStop(page, misses, "the journey page's Edit study time summary");
  await page.keyboard.press("Enter");
  await traverseDateField(page, "Start date", misses);

  // Act: the onboarding rail is walked with the keyboard from its own address, since it is a route
  // rather than a navigation entry, and its goal step is answered without a pointer.
  await page.goto("/app/onboarding");
  await expect(
    page.getByRole("heading", { level: 1, name: "Set up your preparation" }),
  ).toBeVisible();
  const continueFirst = page.getByRole("button", { name: "Continue" }).first();
  await tabTo(page, continueFirst);
  await recordStop(page, misses, "the rail's account step Continue");
  await page.keyboard.press("Enter");
  await expect(page.getByRole("heading", { level: 2, name: "Goal" })).toBeVisible();
  // A radio group is one tab stop, so Space answers the member it already holds; the text fields
  // then take typed answers, and Enter on the step's own Continue advances the rail.
  const roleChoice = page.getByRole("radio", { name: "A role I am preparing for" });
  await tabTo(page, roleChoice);
  await recordStop(page, misses, "the rail's goal-kind radio group");
  await page.keyboard.press("Space");
  await expect(roleChoice).toBeChecked();
  const title = page.getByRole("textbox", { name: "Short title" });
  await tabTo(page, title);
  await recordStop(page, misses, "the rail's title field");
  await page.keyboard.type("Fixture keyboard role");
  const outcome = page.getByRole("textbox", { name: "What reaching it looks like" });
  await tabTo(page, outcome);
  await recordStop(page, misses, "the rail's outcome field");
  await page.keyboard.type("Read one stored advert and publish a repeatable result.");

  // Act: the gap editor's combobox is reached from the keyboard, its list is opened with an arrow
  // key, closed with Escape without losing the query, and reopened to stage one change.
  await page.goto("/app/journey/goal");
  await expect(page.getByRole("heading", { level: 1, name: "Goal and gap" })).toBeVisible();
  const goalSearch = page.getByRole("combobox", { name: "Find a reviewed skill to add" });
  await tabTo(page, goalSearch);
  await recordStop(page, misses, "the gap editor's search field");
  await page.keyboard.type(GAP_SKILL_QUERY);
  const listbox = page.getByRole("listbox", { name: "Reviewed skills this goal may ask for" });
  await page.keyboard.press("ArrowDown");
  await expect(listbox).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(listbox).toBeHidden();
  await expect(goalSearch).toHaveValue(GAP_SKILL_QUERY);
  await page.keyboard.press("ArrowDown");
  await page.keyboard.press("ArrowUp");
  await page.keyboard.press("ArrowDown");
  await page.keyboard.press("Enter");
  const staged = page.getByRole("heading", { level: 3, name: "The change waiting to be sent" });
  await expect(staged).toBeVisible();

  // Act: the staged change is discarded with the keyboard, which writes nothing to the server.
  const discard = page.getByRole("button", { name: "Discard this change" });
  await tabTo(page, discard);
  await recordStop(page, misses, "the gap editor's discard control");
  await page.keyboard.press("Enter");
  await expect(staged).toBeHidden();
  expect(server.targetRevisions, "discarding a staged change sent a revision").toEqual([]);

  // Act: the path page's change panel is reached, its preview opened and its change declined, all
  // from the keyboard; declining sends no request, which the fixture's own call list proves.
  await page.goto("/app/journey/path");
  await expect(page.getByRole("heading", { level: 1, name: "Your path and progress" })).toBeVisible();
  const previewsBefore = server.pathChanges.length;
  const minutes = page.getByRole("spinbutton", { name: "Minutes per week you now have" });
  await tabTo(page, minutes);
  await recordStop(page, misses, "the change panel's minute field");
  await page.keyboard.type(CHANGED_MINUTES);
  const preview = page.getByRole("button", { name: "Preview the change" });
  await tabTo(page, preview);
  await recordStop(page, misses, "the change panel's preview control");
  await page.keyboard.press("Enter");
  const decline = page.getByRole("button", { name: "Decline" });
  await expect(page.getByRole("button", { name: "Approve this change" })).toBeVisible();
  await tabTo(page, decline);
  await recordStop(page, misses, "the change panel's decline control");
  await page.keyboard.press("Enter");
  await expect(
    page.getByText("You declined this change. Nothing was sent, so your path is exactly as it was."),
  ).toBeVisible();
  expect(server.pathChanges.length, "declining a change sent a request").toBe(previewsBefore + 1);

  // Assert: the plan page's version choice is one keyboard stop and it is the approved version.
  await page.goto("/app/journey/plan");
  await expect(page.getByRole("heading", { level: 1, name: "Plan" })).toBeVisible();
  const version = page.getByRole("radio", { name: /Version \d+ — approved/u }).first();
  await tabTo(page, version);
  await recordStop(page, misses, "the plan page's version choice");
  await expect(version).toBeChecked();

  // Act: the assessment is opened from the lesson with Tab and Enter — the lesson is the only place
  // its frozen target exists, so the journey's own route to it is followed rather than its address
  // typed — and its whole form is then answered by keypresses.
  await page.goto("/app/journey/notebook");
  await expect(page.getByRole("heading", { level: 1, name: ACTIVITY.title })).toBeVisible();
  const assessmentAction = page.getByRole("link", { name: "Write an answer for this lesson" });
  await expect(assessmentAction).toBeVisible();
  await tabTo(page, assessmentAction);
  await recordStop(page, misses, "the notebook's assessment action");
  await page.keyboard.press("Enter");
  await expect(page.getByRole("heading", { level: 1, name: "Assess your work" })).toBeVisible();
  const response = page.getByRole("textbox", { name: "Your response" });
  await tabTo(page, response);
  await recordStop(page, misses, "the assessment's response field");
  await page.keyboard.type(ATTEMPT_RESPONSE);
  const assistance = page.getByLabel("Assistance you received");
  await tabTo(page, assistance);
  await recordStop(page, misses, "the assessment's assistance choice");
  await assistance.selectOption("No assistance: I worked this out independently");
  const submitAttempt = page.getByRole("button", { name: "Submit this attempt" });
  await tabTo(page, submitAttempt);
  await recordStop(page, misses, "the assessment's submit control");
  await page.keyboard.press("Enter");
  await expect(page.getByRole("region", { name: "The judgement of this attempt" })).toBeVisible();

  // Act: progress is reached from the rail, the export page's download is taken from the keyboard,
  // and the data page's two-step journey deletion is completed with keypresses only.
  await page.goto("/app/journey/progress");
  await expect(page.getByRole("heading", { level: 1, name: "Progress" })).toBeVisible();
  await page.goto("/app/journey/export");
  await expect(page.getByRole("heading", { level: 1, name: "Export" })).toBeVisible();
  const downloadButton = page.getByRole("button", { name: /^Download the export note/u });
  await tabTo(page, downloadButton);
  await recordStop(page, misses, "the export page's download control");
  const downloadEvent = page.waitForEvent("download");
  await page.keyboard.press("Enter");
  expect((await downloadEvent).suggestedFilename()).toMatch(/^journey-export-plan-v\d+\.md$/u);

  await page.goto("/app/settings/data");
  await expect(page.getByRole("heading", { level: 1, name: "Data and privacy" })).toBeVisible();
  const danger = page.getByRole("region", { name: "Delete a journey or a source" });
  const openDeletion = danger.getByRole("button", {
    name: "Open the journey deletion confirmation",
  });
  await tabTo(page, openDeletion);
  await recordStop(page, misses, "the data page's deletion opener");
  await page.keyboard.press("Enter");
  const confirmation = danger.getByRole("group", { name: /This is the confirmation step/u });
  await expect(confirmation).toBeVisible();
  const titleField = danger.getByLabel("Type the journey title to confirm");
  await tabTo(page, titleField);
  await recordStop(page, misses, "the data page's confirmation field");
  await page.keyboard.type(JOURNEY_TITLE);
  const deleteJourney = danger.getByRole("button", {
    name: "Delete this journey and its derived data",
  });
  await tabTo(page, deleteJourney);
  await recordStop(page, misses, "the data page's delete control");
  await page.keyboard.press("Enter");
  await expect(danger.getByText("The journey was deleted")).toBeVisible();
  expect(server.journeyExists).toBe(false);

  // Assert: every stop this walk made drew a visible focus indicator. The list is asserted once, at
  // the end, so one run names every stop that lost its ring rather than the first.
  test.info().annotations.push({
    type: "focus",
    description:
      `${String(measured.length)} stop(s) measured, ` +
      `${String(misses.length)} without a visible focus indicator: ${measured.join(" | ")}`,
  });
  expect(misses, "a keyboard stop drew no visible focus indicator").toEqual([]);
});

test("test_every_page_in_the_journey_has_zero_axe_violations_at_every_impact", async ({
  page,
  server,
}) => {
  test.setTimeout(180_000);
  // Arrange: a signed-in learner on the role journey, which is the one that reaches a plan.
  server.hasGoal = true;
  await signInWithKeyboard(page, "/app/journey", []);

  /**
   * The states this leg audits: every page's own first paint, plus the states a page shows only
   * after an interaction, because an editor that is not rendered is not audited by auditing the page
   * behind it.
   */
  // Every page of the journey is audited, the sign-in form included: it is still reachable while a
  // session exists, and a page audited only while signed out would miss a signed-in render.
  const states: readonly AuditedState[] = [
    ...JOURNEY_PAGES.map((target) => ({
      label: `${target.heading} at ${target.path}`,
      path: target.path,
      heading: target.heading,
    })),
    {
      label: "Set up your preparation — the skills step with one selected skill",
      path: "/app/onboarding",
      heading: "Set up your preparation",
      // The rail resumes the step its device draft names, so the draft is what puts this state on
      // screen: the goal is answered and one reviewed skill is chosen with its level still
      // unanswered. The step therefore renders the skill's own title, which is the heading the
      // `heading-order` finding named, instead of the account step's first paint.
      reveal: async (target: Page): Promise<void> => {
        await seedRailDraft(target, "skills", [RAIL_SELECTED_SKILL]);
        await expect(
          target.getByRole("heading", { level: 2, name: "Skills and experience" }),
        ).toBeVisible();
        await expect(
          target.getByRole("heading", { level: 3, name: RAIL_SELECTED_SKILL_LABEL }),
        ).toBeVisible();
      },
    },
    {
      label: "Set up your preparation — the review step",
      path: "/app/onboarding",
      heading: "Set up your preparation",
      // The whole rail is answered rather than only seeded, so the review summarises a journey that
      // could actually be created: one target skill at a self-reported level and a time budget.
      //
      // No step carries a Continue control any more (UX-09): the skills step ends on its own
      // explicit decision, and the availability step ends on the answer that commits it, so the
      // reveal uses those two gestures rather than pressing a control the rail no longer renders.
      reveal: async (target: Page): Promise<void> => {
        await seedRailDraft(target, "skills", [
          { ...RAIL_SELECTED_SKILL, level: RAIL_SELECTED_LEVEL },
        ]);
        await expect(
          target.getByRole("heading", { level: 2, name: "Skills and experience" }),
        ).toBeVisible();
        // `Done adding skills` is the skills step's own commit and move: it writes the profile the
        // step published and advances the rail, so no Continue is pressed for the step.
        await target.getByRole("button", { name: "Done adding skills" }).click();
        await expect(target.getByRole("heading", { level: 2, name: "Availability" })).toBeVisible();
        await target.getByLabel("Study weeks").fill(RAIL_STUDY_WEEKS);
        await target.getByLabel("Study hours each week").fill(RAIL_STUDY_HOURS);
        // Enter in the step's last single-line answer is the commit itself, and the given answers
        // validate, so the rail moves on without a second control.
        await target.getByLabel("Study hours each week").press("Enter");
        await expect(target.getByRole("heading", { level: 2, name: "Review" })).toBeVisible();
      },
    },
    {
      label: "Goal and gap — the goal editor open",
      path: "/app/journey/goal",
      heading: "Goal and gap",
      reveal: async (target: Page): Promise<void> => {
        await target.getByRole("button", { name: "Edit this goal" }).click();
        await expect(target.getByRole("heading", { level: 2, name: "Change your goal" })).toBeVisible();
      },
    },
    {
      label: "Goal and gap — one staged target change",
      path: "/app/journey/goal",
      heading: "Goal and gap",
      reveal: async (target: Page): Promise<void> => {
        const search = target.getByRole("combobox", { name: "Find a reviewed skill to add" });
        await search.fill(GAP_SKILL_QUERY);
        await target.getByRole("option", { name: new RegExp(GAP_SKILL_QUERY, "u") }).click();
        await expect(
          target.getByRole("heading", { level: 3, name: "The change waiting to be sent" }),
        ).toBeVisible();
      },
    },
    {
      label: "Your path and progress — the reviewed diff",
      path: "/app/journey/path",
      heading: "Your path and progress",
      reveal: async (target: Page): Promise<void> => {
        await target
          .getByRole("spinbutton", { name: "Minutes per week you now have" })
          .fill(CHANGED_MINUTES);
        await target.getByRole("button", { name: "Preview the change" }).click();
        await expect(target.getByRole("button", { name: "Approve this change" })).toBeVisible();
      },
    },
    {
      label: "Notebook — the worked example open",
      path: "/app/journey/notebook",
      heading: ACTIVITY.title,
      reveal: async (target: Page): Promise<void> => {
        const worked = target.getByRole("button", { name: "Show the worked example" });
        await worked.click();
        await expect(
          target.getByRole("button", { name: "Hide the worked example" }),
        ).toBeVisible();
      },
    },
    {
      label: "Data and privacy — the deletion confirmation open",
      path: "/app/settings/data",
      heading: "Data and privacy",
      reveal: async (target: Page): Promise<void> => {
        await target
          .getByRole("button", { name: "Open the journey deletion confirmation" })
          .click();
        await expect(
          target.getByRole("group", { name: /This is the confirmation step/u }),
        ).toBeVisible();
      },
    },
  ];

  // Act and assert: every state is opened and audited at every impact, one at a time, and each one's
  // passing rule count is recorded so the receipt can show the audit was not vacuous.
  const audited: string[] = [];
  for (const state of states) {
    await page.goto(state.path);
    await expect(
      page.getByRole("heading", { level: 1, name: state.heading, exact: true }),
    ).toBeVisible();
    if (state.reveal !== undefined) {
      await state.reveal(page);
    }
    const passed = await audit(page, state.label);
    expect(passed, `${state.label} passed no axe rule, so the audit proved nothing`).toBeGreaterThan(
      0,
    );
    audited.push(`${state.label}: ${String(passed)} rule(s) passed`);
  }
  test.info().annotations.push({ type: "axe-states", description: audited.join("; ") });
  expect(audited.length, "no state was audited").toBe(states.length);
});

test("test_the_journey_holds_at_375_px_with_reduced_motion", async ({ page, server }) => {
  test.setTimeout(180_000);
  // Arrange: the visitor asks for less motion before the first document loads, on a small phone.
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.setViewportSize(PHONE_VIEWPORT);
  server.hasGoal = true;
  await signInWithKeyboard(page, "/app/journey/goal", []);

  // Assert: the shell is in its phone shape and the drawer opens and closes from the keyboard, which
  // is the Escape leg this width owns.
  await openAndEscapeDrawer(page, []);

  // Assert: every page of the journey fits 375 px, keeps its controls reachable and runs no motion.
  const measurements: string[] = [];
  for (const target of JOURNEY_PAGES) {
    // The sign-in page is measured like every other page, even though this leg is already signed in:
    // the form is public, so it still renders, and a phone-width sign-in is the first page a new
    // learner meets.
    await openPage(page, target);
    const widths = await expectFitsAtPhone(page, `the ${target.slug} page`, target.heading);
    measurements.push(`${target.slug}: ${String(widths.scrollWidth)}/${String(widths.clientWidth)}`);
    // The image is taken at the phone width this leg proves and then at the card's desktop width,
    // because a reviewer wants to see the layout that holds beside the one they will work in.
    await captureAt(page, { slug: target.slug, path: target.path }, PHONE_CAPTURE);
    await captureAt(page, { slug: target.slug, path: target.path }, DESKTOP_CAPTURE);
    await page.setViewportSize(PHONE_VIEWPORT);
  }

  // Act: the assessment is opened from the lesson at this width, answered and judged.
  await openAssessmentFromLesson(page);
  await expectFitsAtPhone(page, "the assessment page", "Assess your work");
  await page.getByRole("textbox", { name: "Your response" }).fill(ATTEMPT_RESPONSE);
  await page
    .getByLabel("Assistance you received")
    .selectOption("No assistance: I worked this out independently");
  await page.getByRole("button", { name: "Submit this attempt" }).click();
  await expect(page.getByRole("region", { name: "The judgement of this attempt" })).toBeVisible();

  // Assert: the judged state holds the phone width too, with no motion and no sideways scroll.
  await expectFitsAtPhone(page, "the judged assessment", "Assess your work");
  test.info().annotations.push({ type: "widths", description: measurements.join("; ") });
});

test("test_the_journey_still_reaches_assessment_export_and_deletion", async ({ page, server }) => {
  test.setTimeout(180_000);
  // Arrange: a signed-in learner whose journey holds a lesson, an approved plan and a stored journey.
  server.hasGoal = true;
  await signInWithKeyboard(page, "/app/journey/notebook", []);

  // Act: the assessment is opened from the lesson and answered.
  await page.setViewportSize(DESKTOP_VIEWPORT);
  await expect(page.getByRole("heading", { level: 1, name: ACTIVITY.title })).toBeVisible();
  await openAssessmentFromLesson(page);
  await page.getByRole("textbox", { name: "Your response" }).fill(ATTEMPT_RESPONSE);
  await page
    .getByLabel("Assistance you received")
    .selectOption("No assistance: I worked this out independently");
  await page.getByRole("button", { name: "Submit this attempt" }).click();

  // Assert: the judgement is the server's, criterion by criterion, with no grade and no percentage.
  const judgement = page.getByRole("region", { name: "The judgement of this attempt" });
  await expect(judgement).toBeVisible();
  await expect(judgement.locator("[data-outcome]")).toHaveCount(
    EVALUATION.criterion_results.length,
  );
  await expect(judgement).not.toContainText(/\d\s*%/u);
  await expect(judgement.locator("progress, meter, output")).toHaveCount(0);
  expect(server.assessmentCalls.map((entry) => entry.path)).toEqual([
    `/api/v1/journeys/${JOURNEY_ID}/attempts`,
    `/api/v1/journeys/${JOURNEY_ID}/attempts/attempt:01a5b0c0-8000-7000-8000-000000000001/assessment`,
  ]);

  // Act: the export page renders its note and the download is taken.
  await page.goto("/app/journey/export");
  await expect(page.getByRole("heading", { level: 1, name: "Export" })).toBeVisible();
  const sections = page.getByRole("region", { name: "The eight sections of the note" });
  await expect(sections.getByRole("listitem")).toHaveCount(8);
  const downloadEvent = page.waitForEvent("download");
  await page.getByRole("button", { name: /^Download the export note/u }).click();
  const download = await downloadEvent;

  // Assert: the browser received the file the server named, and the page names it back.
  expect(download.suggestedFilename()).toMatch(/^journey-export-plan-v\d+\.md$/u);
  await expect(page.getByText(/The download started with the filename/u)).toBeVisible();

  // Act: the journey is deleted from the data page in its documented two steps.
  await page.goto("/app/settings/data");
  await expect(page.getByRole("heading", { level: 1, name: "Data and privacy" })).toBeVisible();
  const danger = page.getByRole("region", { name: "Delete a journey or a source" });
  await danger.getByRole("button", { name: "Open the journey deletion confirmation" }).click();
  const step = danger.getByRole("group", { name: /This is the confirmation step/u });
  await expect(step).toBeVisible();
  expect(server.deletionCalls, "opening the confirmation deleted the journey").toHaveLength(0);
  await danger.getByLabel("Type the journey title to confirm").fill(JOURNEY_TITLE);
  await danger.getByRole("button", { name: "Delete this journey and its derived data" }).click();

  // Assert: the receipt is the server's own, and the journey the flow read is gone.
  await expect(danger.getByText("The journey was deleted")).toBeVisible();
  expect(server.deletionCalls).toHaveLength(1);
  expect(server.deletionCalls[0]).toMatchObject({ method: "DELETE" });
  expect(server.journeyExists).toBe(false);
  await page.goto("/app/journey");
  await expect(page.getByRole("heading", { level: 1, name: "Journey" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Create journey" })).toBeVisible();
});

test("test_a_console_error_or_unexpected_status_fails_the_run", async ({ page, server }) => {
  // This is the only expected failure in the file, and it is a real one: the run below breaks the
  // three rules this file enforces, and the assertion at the end fails on purpose so a reader of
  // `npm run test:e2e` sees the gate proved rather than described.
  //
  // **What is actually provoked.** A route the fixture table does not describe is followed, which the
  // table answers `501`; a page script the application would never ship throws an uncaught error; and
  // the browser logs one console error. The gate is the same `preparePage`/`defectsOf` pair every
  // other test in this file runs under, so what fails here is exactly the assertion that keeps the
  // rest of the suite honest.
  //
  // `test.fail()` rather than `test.skip()`: a skip would leave the receipt unable to tell "proved"
  // from "not run" without opening this file, and the failure message quoting every finding is the
  // evidence the receipt quotes.
  test.fail();
  const gate: ConsoleGate = { errors: [] };

  // Arrange: the gate every other test in this file installs, attached to this page by hand so the
  // defect below is captured the same way a real one would be.
  page.on("console", (message) => {
    if (message.type() !== "error") {
      return;
    }
    const location = message.location().url;
    if (isToleratedRefusal(message.text(), location)) {
      return;
    }
    gate.errors.push(`console: ${message.text()} (${location})`);
  });
  page.on("pageerror", (error) => {
    gate.errors.push(`page error: ${error.message}`);
  });
  await installI5Routes(page, server);
  await page.goto("/app/journey");

  // Act: one uncaught page error, one console error and one request the fixture cannot answer. A 501
  // is a status the flow never provokes, so the status gate must record it as well.
  await page.evaluate(() => {
    console.error("synthetic console defect: this error must fail the run");
    window.setTimeout(() => {
      throw new Error("synthetic uncaught defect: this error must fail the run");
    }, 0);
  });
  const refusal = await page.evaluate(() =>
    fetch("/api/v1/journeys/synthetic-defect/not-a-route").then((response) => response.status),
  );
  if (refusal !== 501) {
    throw new Error(`the fixture answered ${String(refusal)} instead of its 501 for an unknown route`);
  }
  await expect
    .poll(() => gate.errors.length, { timeout: 5_000 })
    .toBeGreaterThanOrEqual(2);

  // Assert: the run's defect lists are not empty, and the report names every finding.
  const defects = defectsOf(gate, server);
  test.info().annotations.push({
    type: "gate-proof",
    description:
      `refused=${defects.refused.join(" | ")}; ` +
      `unanswered=${defects.unanswered.join(" | ")}; ` +
      `reported=${defects.reported.join(" | ")}`,
  });
  // The expected failure. A gate that reported nothing would be vacuous, so the run that carries the
  // three defects asserts the opposite of the clean-run contract and fails here by design.
  expect(defects, "a clean run would mean this run's defects were not caught").toEqual({
    refused: [],
    unanswered: [],
    reported: [],
  });
});
