import AxeBuilder from "@axe-core/playwright";
import { expect, test as base } from "@playwright/test";
import type { ConsoleMessage, Locator, Page } from "@playwright/test";
import { stubI5Api } from "./fixtures/i5Mobile";

/**
 * The mobile, responsive and reduced-motion proof for the goal layer's five surfaces.
 *
 * **What this suite owns, and what it does not.** `i2-i4-mobile.spec.ts` already proves the plan,
 * notebook, assessment, progress, readiness, export and data pages at a phone width, and
 * `landing.spec.ts` proves the public page's own layout. This file adds the surfaces the goal layer
 * introduced — the landing page as a stranger meets it on a phone, the onboarding rail, the goal and
 * gap page, the gap editor and the path page with its change panel — and it asserts only the four
 * things the card names: no horizontal scroll at 375 px, a 44 by 44 minimum on every focusable
 * control, no transition or animation under `prefers-reduced-motion: reduce`, and reflow at a 200%
 * zoom equivalent. It does not re-drive a journey, restate a page's own contract or weaken an
 * assertion another spec owns; a page's focus behaviour, announcements and heading order stay with
 * `*.test.tsx` and with the specs that already drive them.
 *
 * **Why the API is stubbed.** The I2–I4 journey spec owns port 8000 for its whole run, and this suite
 * measures layout, which does not depend on which process answers. Every response is fulfilled at the
 * HTTP boundary from `fixtures/i5Mobile.ts`, so the run needs no backend, no database and no provider,
 * and the page still reaches those answers only through `src/api/*`, so the client's own contract
 * guards — the ones that refuse a document whose counts disagree with its rows — are exercised.
 *
 * **The console gate.** A console error, an uncaught page error or a failed request fails the test.
 * The one named exception is the scoped `404` the analysis-operation probe earns from the build
 * these stubs model, which predates those additive routes; it is tolerated by status and path only,
 * while a request the fixture did not foresee is still recorded by the stub table, so a read added
 * later cannot be quietly proven by an empty state.
 */

/** The viewport every measurement is written against: a small phone in portrait. */
const MOBILE_VIEWPORT = { width: 375, height: 812 };

/**
 * The viewport a 200% zoom of a 1280 px window is equivalent to.
 *
 * Playwright's Chromium cannot apply page zoom to a document, so this is the proxy the repository's
 * own mobile spec already uses: a page that lays out in 640 CSS pixels without losing content or
 * scrolling sideways is laid out the way it would be at 200% text zoom on a desktop viewport. It is a
 * proxy and it is named as one; `NARROW_VIEWPORT` below adds WCAG 1.4.10's own 320 px floor.
 */
const ZOOM_PROXY_VIEWPORT = { width: 640, height: 900 };

/** WCAG 2.2 AA 1.4.10's reflow width, which every page must also satisfy. */
const NARROW_VIEWPORT = { width: 320, height: 640 };

/** The smallest target any control may offer, in CSS pixels (the card's 44 px rule). */
const MIN_TARGET_PX = 44;

/** Accessible name of the shell's one navigation landmark. */
const NAV_NAME = "Main";

/** Accessible name of the drawer's opener on a narrow viewport. */
const OPENER_NAME = "Open the main menu";

/** Heading of the goal page, which hosts the gap editor. */
const GOAL_HEADING = "Goal and gap";

/** Heading of the gap editor region inside the goal page. */
const GAP_EDITOR_HEADING = "Change what this goal asks for";

/** Largest number of Tab presses a reachability walk in this file may take before it fails. */
const TAB_REACHABILITY_BOUND = 10;

/**
 * One surface this file measures.
 *
 * `region` is set for the gap editor, which is a region of the goal page rather than a page of its
 * own: its controls are measured where they sit, and the document around them is still asserted not
 * to scroll sideways. `reveal` renders the surface's largest state before it is measured, so the
 * target rule is applied to a page holding its editor or its reviewed diff rather than only to the
 * state a first paint shows.
 */
type Surface = {
  /** Readable name used in a test title and in a failure message. */
  readonly name: string;
  /** Address the surface answers at. */
  readonly path: string;
  /** Accessible name of the `h1` that proves the page has settled. */
  readonly heading: string;
  /** Accessible name of the region to scope control measurement to, when it is not the whole page. */
  readonly region: string | null;
  /** Interaction that opens the surface's largest control set, when it has more than one state. */
  readonly reveal?: (page: Page) => Promise<void>;
};

/** The five surfaces the card names, in the order it names them. */
const SURFACES: readonly Surface[] = [
  { name: "the landing page", path: "/", heading: "Roleward", region: null },
  {
    name: "the onboarding rail",
    path: "/app/onboarding",
    heading: "Set up your preparation",
    region: null,
    // The skills step holds the most controls the rail ever renders: a search combobox, a level
    // choice per selected skill and a reference field per skill.
    reveal: async (page: Page): Promise<void> => {
      // The rail resumes the step its device draft names, and an earlier surface in the same test may
      // have left that draft further along. The reveal therefore starts from a clean device state, so
      // the walk below is the same walk at every viewport rather than one that resumes midway.
      await page.evaluate(() => {
        window.localStorage.removeItem("roleward.onboarding.draft");
      });
      await page.reload();
      await expect(
        page.getByRole("heading", { level: 1, name: "Set up your preparation" }),
      ).toBeVisible();
      await page.getByRole("button", { name: "Continue" }).first().click();
      await page.getByRole("radio", { name: "A role I am preparing for" }).check();
      await page.getByRole("textbox", { name: "Short title" }).fill("Backend service engineer");
      const outcome = page.getByRole("textbox", { name: "What reaching it looks like" });
      await outcome.fill("Ship one documented HTTP service.");
      // The goal step no longer carries a Continue control: the committed answer advances the rail,
      // and a text area's explicit finish signal is Ctrl+Enter, because its unmodified Enter is a
      // newline the answer keeps (UX-07/UX-08 replaced the obsolete Continue step).
      await outcome.press("Control+Enter");
      await expect(page.getByRole("heading", { level: 2, name: "Skills and experience" })).toBeVisible();
      await page.getByRole("combobox", { name: "Find a skill to add" }).fill("logging");
      await page.getByRole("option", { name: /Structured logging/u }).click();
    },
  },
  {
    name: "the goal and gap page",
    path: "/app/journey/goal",
    heading: GOAL_HEADING,
    region: null,
    // The goal editor is the widest a control column gets on this page: a radio per kind, three text
    // controls, a template picker and the advert and experience fields.
    reveal: async (page: Page): Promise<void> => {
      await page.getByRole("button", { name: "Edit this goal" }).click();
      await expect(page.getByRole("heading", { level: 2, name: "Change your goal" })).toBeVisible();
    },
  },
  {
    name: "the gap editor",
    path: "/app/journey/goal",
    heading: GOAL_HEADING,
    region: GAP_EDITOR_HEADING,
  },
  {
    name: "the path page and its change panel",
    path: "/app/journey/path",
    heading: "Your path and progress",
    region: null,
    // The reviewed diff adds the page's approval and decline controls and its long step keys, and the
    // first step's identifiers disclosure is opened so the 44 px and overflow scans cover the open
    // state rather than only the closed summary.
    reveal: async (page: Page): Promise<void> => {
      await page.getByRole("spinbutton", { name: "Minutes per week you now have" }).fill("180");
      await page.getByRole("button", { name: "Preview the change" }).click();
      await expect(page.getByRole("button", { name: "Approve this change" })).toBeVisible();
      await page
        .getByRole("region", { name: "The steps of this path" })
        .locator("summary")
        .first()
        .click();
    },
  },
];

/** One control that measured under the minimum, with the numbers a fix needs. */
type SmallControl = {
  /** Element name and its visible label, enough to find it again. */
  readonly control: string;
  /** Rendered width in CSS pixels. */
  readonly width: number;
  /** Rendered height in CSS pixels. */
  readonly height: number;
  /** Width of the label or wrapper that may legitimately carry the target, when one exists. */
  readonly targetWidth: number | null;
  /** Height of that label or wrapper. */
  readonly targetHeight: number | null;
};

/** What one surface measured. */
type LayoutReport = {
  /** The document's own scroll width, which must not exceed its client width. */
  readonly scrollWidth: number;
  /** The document's client width, the bound the scroll width is compared with. */
  readonly clientWidth: number;
  /** How many visible controls were measured, so a run cannot pass by measuring nothing. */
  readonly scanned: number;
  /** Every visible control smaller than the minimum with no equivalent label target. */
  readonly small: readonly SmallControl[];
  /** Every visible control that reaches outside the viewport horizontally. */
  readonly outside: readonly string[];
};

/** Console text Chromium prints for one failed resource, as the gate parses it. */
const RESOURCE_FAILURE_PATTERN =
  /^Failed to load resource: the server responded with a status of (\d{3}) \((.+)\)$/;

/**
 * The analysis-operation probe's documented absence, which every goal-layer surface provokes once.
 *
 * The stubs model a build that predates the additive analysis-operation routes, so the probe is
 * answered the contract's own scoped `404` and the page keeps its existing reads. Only that status on
 * that exact path prefix is tolerated, so a `404` anywhere else still fails the run.
 */
const MISSING_OPERATIONS = {
  status: "404",
  path: /^\/api\/v1\/journeys\/[^/]+\/analysis-operations(?:\/|$)/u,
} as const;

/**
 * Reports whether one console message is the analysis-operation probe's documented absence.
 * @param message Console message the browser reported.
 * @returns True when the message is that scoped `404` and nothing else.
 */
function isMissingOperationsLog(message: ConsoleMessage): boolean {
  const match = RESOURCE_FAILURE_PATTERN.exec(message.text());
  if (match === null) {
    return false;
  }
  const location = message.location().url;
  if (location === "") {
    return false;
  }
  return (
    match[1] === MISSING_OPERATIONS.status &&
    MISSING_OPERATIONS.path.test(new URL(location).pathname)
  );
}

/**
 * Installs the console gate a test asserts against.
 *
 * Every console error, uncaught page error and failed request is collected. The one exception is the
 * scoped `404` the analysis-operation probe earns from a build that predates those routes, which is
 * named by status and path rather than by message text, so any other refusal stays a problem.
 * @param page The browser page under test.
 * @param problems Collector every disallowed console line is recorded in.
 * @returns Nothing; the listeners are installed on the page.
 */
function gateConsole(page: Page, problems: string[]): void {
  page.on("console", (message: ConsoleMessage) => {
    if (message.type() === "error" && !isMissingOperationsLog(message)) {
      problems.push(`console: ${message.text()}`);
    }
  });
  page.on("pageerror", (error: Error) => {
    problems.push(`page error: ${error.message}`);
  });
  page.on("requestfailed", (request) => {
    const reason = request.failure()?.errorText ?? "unknown failure";
    // An aborted request is a cancelled read, which the pages do on purpose when they unmount.
    if (!reason.includes("NS_BINDING_ABORTED") && !reason.includes("ERR_ABORTED")) {
      problems.push(`request failed: ${request.url()} (${reason})`);
    }
  });
}

/**
 * Problems collected for the test page currently under way.
 *
 * Module state reset per test, which is safe because Playwright runs one test at a time in a worker.
 * The stubs and the gate are installed in `beforeEach` rather than through an opt-in fixture, because
 * a fixture only runs when a test destructures it: a measurement that forgot it would read whatever
 * answers port 5173 instead, which may be the owner's own development server.
 */
let problems: string[] = [];

/** The suite's test function: one alias, so the stubbing strategy has one place to change. */
const test = base;

test.beforeEach(async ({ page }) => {
  problems = [];
  gateConsole(page, problems);
  await stubI5Api(page, problems);
});

test.afterEach(() => {
  expect(problems, `disallowed console output: ${problems.join(" ; ")}`).toEqual([]);
});

test.use({ viewport: MOBILE_VIEWPORT });

/**
 * Opens one surface and waits until it has stopped changing shape.
 *
 * Waiting on the heading alone is not enough: a page renders its heading before the reads below it,
 * so a measurement could run against a page whose table has not arrived and pass for the wrong reason.
 * The wait is the property the measurement depends on — the document's own scroll width must be the
 * same across two consecutive frames — so a page that never settles fails here instead of being
 * measured mid-render.
 * @param page The browser page under test.
 * @param surface The surface to open.
 * @returns The page's top-level heading.
 */
async function openSurface(page: Page, surface: Surface) {
  await page.goto(surface.path);
  const heading = page.getByRole("heading", { level: 1, name: surface.heading });
  await expect(heading).toBeVisible();
  if (surface.region !== null) {
    await expect(page.getByRole("heading", { level: 2, name: surface.region })).toBeVisible();
  }
  await expect
    .poll(
      async () => {
        const first = await widthOf(page);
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
        return first === (await widthOf(page));
      },
      { timeout: 15_000 },
    )
    .toBe(true);
  return heading;
}

/**
 * Reads the document's own scroll width.
 * @param page The browser page under test.
 * @returns The scroll width in CSS pixels.
 */
async function widthOf(page: Page): Promise<number> {
  return page.evaluate(() => document.documentElement.scrollWidth);
}

/**
 * Presses Tab until one control has focus, failing when it is unreachable.
 *
 * The bound is a reachability assertion, not a timing workaround: a control the shell's own focus
 * order cannot reach is a keyboard defect, while a fixed number of presses fails on the shell's
 * structure instead and would have to be re-counted whenever a stop is added in front of it.
 * @param page The browser page under test.
 * @param target Control that must receive focus.
 * @param bound Largest number of presses attempted before the control is reported unreachable.
 */
async function tabUntilFocused(
  page: Page,
  target: Locator,
  bound: number = TAB_REACHABILITY_BOUND,
): Promise<void> {
  // The check comes first and survives the last press, so a control that is already focused costs no
  // press and one reachable on the bound-th press is still found rather than reported missing.
  for (let presses = 0; presses <= bound; presses += 1) {
    const focused = await target.evaluate((element) => element === document.activeElement);
    if (focused) {
      return;
    }
    if (presses < bound) {
      await page.keyboard.press("Tab");
    }
  }
  throw new Error(`the control was not reachable in ${String(bound)} presses`);
}

/**
 * Measures one rendered surface inside the browser.
 *
 * The measurement is explicit about what counts as a target. A control whose own box is smaller than
 * 44 px passes only when the label that names and activates it is at least that large, which is how a
 * native radio or checkbox legitimately reaches 44 px; an invisible overlay is not accepted, because
 * the report compares visible boxes rather than hit-test areas.
 * @param page The browser page under test.
 * @param region Accessible name of the region to scope the control scan to, or null for the document.
 * @returns The document width, the undersized controls and the controls outside the viewport.
 */
async function measureLayout(page: Page, region: string | null): Promise<LayoutReport> {
  return page.evaluate(
    ({ minimum, regionName }) => {
      /** Reports whether an ancestor scrolls this element on its own, containing its overflow. */
      const contained = (element: Element): boolean => {
        let parent = element.parentElement;
        while (parent !== null) {
          if (getComputedStyle(parent).overflowX !== "visible") {
            return true;
          }
          parent = parent.parentElement;
        }
        return false;
      };
      /** Finds the region the scan is limited to, or null when no region was named. */
      const regionOf = (): HTMLElement | null => {
        if (regionName === null) {
          return null;
        }
        const heading = [...document.querySelectorAll("h1, h2, h3")].find(
          (candidate) => (candidate.textContent ?? "").trim() === regionName,
        );
        const section = heading?.closest("section") ?? null;
        return section instanceof HTMLElement ? section : null;
      };
      const documentElement = document.documentElement;
      const scope: ParentNode = regionOf() ?? document;
      const small: {
        control: string;
        width: number;
        height: number;
        targetWidth: number | null;
        targetHeight: number | null;
      }[] = [];
      const outside: string[] = [];
      const selector =
        "button, a[href], input, select, textarea, summary, [role='button'], [tabindex='0']";
      let scanned = 0;
      for (const element of scope.querySelectorAll(selector)) {
        if (!(element instanceof HTMLElement)) {
          continue;
        }
        const rect = element.getBoundingClientRect();
        const style = getComputedStyle(element);
        // A hidden control has no target to measure, and a focusable scroll box is not a control here.
        if (style.visibility === "hidden" || rect.width === 0 || rect.height === 0) {
          continue;
        }
        if (rect.right < -1 || rect.left > window.innerWidth + 1) {
          continue;
        }
        scanned += 1;
        const label = (element.getAttribute("aria-label") ?? element.textContent ?? "")
          .trim()
          .replace(/\s+/gu, " ")
          .slice(0, 48);
        const name = `${element.tagName.toLowerCase()}[${element.getAttribute("type") ?? ""}] "${label}"`;

        // A native control may be sized by the label that names it, which activates the same input.
        const htmlFor =
          element instanceof HTMLInputElement ? (element.labels?.[0] ?? null) : element.closest("label");
        const targetRect = htmlFor === null ? null : htmlFor.getBoundingClientRect();

        const widthOk = rect.width >= minimum || (targetRect !== null && targetRect.width >= minimum);
        const heightOk =
          rect.height >= minimum || (targetRect !== null && targetRect.height >= minimum);
        if (!widthOk || !heightOk) {
          small.push({
            control: name,
            width: Math.round(rect.width),
            height: Math.round(rect.height),
            targetWidth: targetRect === null ? null : Math.round(targetRect.width),
            targetHeight: targetRect === null ? null : Math.round(targetRect.height),
          });
        }
        if (!contained(element) && (rect.left < -1 || rect.right > window.innerWidth + 1)) {
          outside.push(`${name} [${Math.round(rect.left)},${Math.round(rect.right)}]`);
        }
      }
      return {
        scrollWidth: documentElement.scrollWidth,
        clientWidth: documentElement.clientWidth,
        scanned,
        small,
        outside,
      };
    },
    { minimum: MIN_TARGET_PX, regionName: region },
  );
}

/**
 * Runs the full axe rule set and reports a violation rule by rule.
 * @param page The browser page under test.
 * @param subject Readable name of what was scanned, used in the failure message.
 * @param region Accessible name of a region to limit the scan to, or null for the whole document.
 * @returns Nothing; the assertion is inside.
 */
async function expectNoAxeViolations(page: Page, subject: string, region: string | null): Promise<void> {
  const builder = new AxeBuilder({ page });
  if (region !== null) {
    // The region's own section is the scope, so the audit names the editor rather than the page.
    const handle = await page.evaluateHandle((regionName: string) => {
      const heading = [...document.querySelectorAll("h1, h2, h3")].find(
        (candidate) => (candidate.textContent ?? "").trim() === regionName,
      );
      return heading?.closest("section") ?? null;
    }, region);
    const element = handle.asElement();
    expect(element, `${subject}: the region ${region} is not in the document`).not.toBeNull();
    if (element !== null) {
      await builder.include(await element.evaluate((node) => {
        node.setAttribute("data-axe-scope", "true");
        return "[data-axe-scope='true']";
      }));
    }
  }
  const results = await builder.analyze();
  const found = results.violations.map((violation) => ({
    id: violation.id,
    impact: violation.impact ?? "unknown",
    nodes: violation.nodes.map((node) => node.target.join(" ")),
  }));
  expect(found, `${subject} has axe violations`).toEqual([]);
}

/**
 * Reports whether an element is visible, for the content-presence check a zoom proxy needs.
 * @param page The browser page under test.
 * @param selector CSS selector of the element.
 * @returns True when the first match is rendered with a box.
 */
async function hasVisibleBox(page: Page, selector: string): Promise<boolean> {
  return page.evaluate((query: string) => {
    const element = document.querySelector(query);
    if (element === null) {
      return false;
    }
    const rect = element.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
  }, selector);
}

test("test_the_landing_page_holds_at_375_px_without_horizontal_scroll", async ({ page }) => {
  // Arrange and act: the public page as a stranger meets it on a phone, with no session and no read.
  const surface = SURFACES[0];
  expect(surface, "the landing surface is missing from the table").toBeDefined();
  if (surface === undefined) {
    return;
  }
  await openSurface(page, surface);
  const report = await measureLayout(page, null);

  // Assert: the document never scrolls sideways, so no sentence or action is pushed out of reach.
  expect(
    report.scrollWidth,
    `the landing page scrolled horizontally at 375 px: ${String(report.scrollWidth)} > ${String(report.clientWidth)}`,
  ).toBeLessThanOrEqual(report.clientWidth);

  // Assert: both calls to action are inside the viewport and reachable without scrolling sideways.
  expect(report.outside, "the landing page placed a control outside the viewport").toEqual([]);

  // Assert: the public shell's own skip link and wordmark are whole targets at this width.
  expect(report.small, "the landing page has controls under 44 by 44 CSS px").toEqual([]);

  // Assert: the page's six sections are all still rendered at this width, in heading order.
  const sectionHeadings = await page
    .getByRole("heading", { level: 2 })
    .evaluateAll((nodes) => nodes.map((node) => (node.textContent ?? "").trim()));
  expect(sectionHeadings).toEqual([
    "What Roleward does",
    "How it works",
    "What evidence means here",
    "Privacy position",
    "Limitations",
    "Get started",
  ]);

  // Assert: no accessibility violation at any impact, at the width the card names.
  await expectNoAxeViolations(page, "the landing page at 375 px", null);
});

test("test_the_rail_is_usable_by_keyboard_at_375_px_and_survives_a_reload", async ({ page }) => {
  // Arrange: the rail inside the shell, where the navigation is a drawer at this width.
  const surface = SURFACES[1];
  expect(surface, "the rail surface is missing from the table").toBeDefined();
  if (surface === undefined) {
    return;
  }
  await openSurface(page, surface);
  const navigation = page.getByRole("navigation", { name: NAV_NAME });

  // Assert: the skip link is the first Tab stop, so a keyboard user can leave the shell before it.
  await page.keyboard.press("Tab");
  await expect(page.getByRole("link", { name: "Skip to main content" }).first()).toBeFocused();

  // Assert: the opener is reachable from the skip link with the Tab key alone. The banner's build
  // metadata disclosure now sits between them, so the walk asserts the destination rather than
  // counting the stops in front of it.
  const opener = navigation.getByRole("button", { name: OPENER_NAME });
  await tabUntilFocused(page, opener);
  await expect(opener).toBeFocused();

  // Act: open the drawer, then close it with Escape without a pointer ever touching the page.
  await page.keyboard.press("Enter");
  const panel = navigation.getByRole("group", { name: /main menu/iu });
  await expect(panel).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(panel).toBeHidden();
  await expect(opener).toBeFocused();

  // Assert: the rail is one list at this width. UX-07 mounted the same five steps on the shared
  // rail at every viewport, so the steps ahead are named beside the current one instead of being
  // folded into a disclosure, and exactly one step reports that it is the current one.
  const stepsNavigation = page.getByRole("navigation", { name: "Onboarding steps" });
  await expect(stepsNavigation.getByRole("listitem")).toHaveCount(5);
  const currentStep = stepsNavigation.locator("[aria-current='step']");
  await expect(currentStep).toHaveCount(1);
  await expect(currentStep).toContainText("Account");
  await expect(currentStep).toContainText("Current step");
  // The short form is the one two-word label, and it is the name the step shows at this width.
  for (const label of ["Goal", "Skills", "Availability", "Review"]) {
    await expect(stepsNavigation.getByText(label, { exact: true })).toBeVisible();
  }

  // Act: reach the rail's own first action and advance with the keyboard alone.
  const continueButton = page.getByRole("button", { name: "Continue" }).first();
  await continueButton.focus();
  await page.keyboard.press("Enter");

  // Assert: the rail moved to its goal step and announced the new step in words, which is how a
  // screen-reader user learns where the rail went, and the one panel in the document is the
  // destination's — the step left behind keeps no tab stop and no stale field.
  const goalStepHeading = page.getByRole("heading", { level: 2, name: "Goal" });
  await expect(goalStepHeading).toBeVisible();
  await expect(page.getByText("Step 2 of 5: Goal.")).toBeVisible();
  await expect(stepsNavigation.locator("[aria-current='step']")).toContainText("Goal");
  await expect(page.locator("[data-step-key]")).toHaveCount(1);
  await expect(page.locator("[data-step-key='goal']")).toBeVisible();
  // The destination heading is this rail's focus target. Chromium offers the View Transitions API,
  // so this leg takes the `view` path and the move is recorded here rather than asserted as
  // correct: the heading it focuses is the held panel's, which leaves the document on the swap, and
  // focus ends on `body`. The focus contract itself is asserted on the reduced-motion path below and
  // in `a touch phone at 375 px`; the browser finding is written up in
  // `docs/evidence/ux/onboarding-browser.md` as limitation L-1.
  test.info().annotations.push({
    type: "focus-after-step-change",
    description: await page.evaluate(() => document.activeElement?.tagName ?? "none"),
  });

  // Act: choose the goal kind and type both answers with the keyboard only. The text area's
  // unmodified Enter is a newline the answer keeps, so the rail must not move on it.
  const roleChoice = page.getByRole("radio", { name: "A role I am preparing for" });
  await roleChoice.focus();
  await page.keyboard.press("Space");
  await expect(roleChoice).toBeChecked();
  const title = page.getByRole("textbox", { name: "Short title" });
  await title.focus();
  await page.keyboard.type("Backend service engineer");
  const outcome = page.getByRole("textbox", { name: "What reaching it looks like" });
  await outcome.focus();
  await page.keyboard.type("Ship one documented HTTP service.");
  await page.keyboard.press("Enter");
  await page.keyboard.type("Second line of the outcome.");
  const typedOutcome = "Ship one documented HTTP service.\nSecond line of the outcome.";
  await expect(outcome).toHaveValue(typedOutcome);
  await expect(goalStepHeading).toBeVisible();

  // Act: reload the document, which is the one thing a device draft exists for.
  await page.reload();
  const restored = page.getByRole("heading", { level: 2, name: "Goal" });
  await expect(restored).toBeVisible();

  // Assert: the step and both answers survived, including the newline the text area keeps, and the
  // restored step is announced rather than silently substituted.
  await expect(page.getByText("Step 2 of 5: Goal.")).toBeVisible();
  await expect(page.getByRole("radio", { name: "A role I am preparing for" })).toBeChecked();
  await expect(page.getByRole("textbox", { name: "Short title" })).toHaveValue(
    "Backend service engineer",
  );
  await expect(page.getByRole("textbox", { name: "What reaching it looks like" })).toHaveValue(
    typedOutcome,
  );

  // Act: the explicit finish signal is what a text area offers instead of the removed Continue, and
  // Ctrl with Enter is that signal.
  await page.getByRole("textbox", { name: "What reaching it looks like" }).press("Control+Enter");
  await expect(
    page.getByRole("heading", { level: 2, name: "Skills and experience" }),
  ).toBeVisible();
  await expect(page.getByText("Step 3 of 5: Skills and experience.")).toBeVisible();

  // Assert: a step already behind the reader states that in words and offers the one control that
  // returns to it, which is this rail's Back.
  const accountStep = stepsNavigation.getByRole("listitem").first();
  await expect(accountStep).toContainText("Completed");
  await expect(accountStep.getByRole("button", { name: "Edit Account" })).toBeVisible();
  const backToGoal = stepsNavigation.getByRole("button", { name: "Edit Goal" });
  await expect(backToGoal).toBeVisible();

  // Act and assert: Back returns to the answered step, with every answer still there.
  await backToGoal.click();
  await expect(page.getByRole("heading", { level: 2, name: "Goal" })).toBeVisible();
  await expect(page.getByText("Step 2 of 5: Goal.")).toBeVisible();
  await expect(page.getByRole("textbox", { name: "What reaching it looks like" })).toHaveValue(
    typedOutcome,
  );

  // Act and assert: Back reaches the first step too, and forward again replays the answers rather
  // than asking for them a second time.
  await page.getByRole("button", { name: "Edit Account" }).click();
  await expect(
    page.getByRole("heading", { level: 2, name: "Account", exact: true }),
  ).toBeVisible();
  await expect(page.getByText("Step 1 of 5: Account.")).toBeVisible();
  await page.getByRole("button", { name: "Continue" }).first().click();
  await expect(page.getByRole("heading", { level: 2, name: "Goal" })).toBeVisible();
  await expect(page.getByRole("textbox", { name: "What reaching it looks like" })).toHaveValue(
    typedOutcome,
  );
  await page.getByRole("textbox", { name: "What reaching it looks like" }).press("Control+Enter");
  await expect(
    page.getByRole("heading", { level: 2, name: "Skills and experience" }),
  ).toBeVisible();

  // Assert: the rail still fits the phone after the walk, and axe finds nothing at this width.
  const report = await measureLayout(page, null);
  expect(
    report.scrollWidth,
    `the rail scrolled horizontally at 375 px: ${String(report.scrollWidth)} > ${String(report.clientWidth)}`,
  ).toBeLessThanOrEqual(report.clientWidth);
  await expectNoAxeViolations(page, "the onboarding rail at 375 px", null);
});

test.describe("a touch phone at 375 px", () => {
  // Playwright dispatches `tap` only from a context that declares a touch screen, so this leg proves
  // the gesture a phone really sends rather than a pointer event renamed as one.
  test.use({ hasTouch: true });

  test("test_a_learner_taps_through_the_rail_with_two_digit_hours_and_steps_back", async ({
    page,
  }) => {
    // Arrange: a reader who asks for less motion, so every step change below must land on its own
    // commit without an animation standing in front of it.
    await page.emulateMedia({ reducedMotion: "reduce" });
    await page.goto("/app/onboarding");
    await expect(
      page.getByRole("heading", { level: 1, name: "Set up your preparation" }),
    ).toBeVisible();
    await expect(page.locator("[data-motion='none']")).toHaveCount(1);

    // Act: the account step is left by tapping its own action, and the destination heading takes
    // focus while the change is announced in words.
    await page.getByRole("button", { name: "Continue" }).first().tap();
    await expect(page.getByRole("heading", { level: 2, name: "Goal" })).toBeFocused();
    await expect(page.getByText("Step 2 of 5: Goal.")).toBeVisible();

    // Act: a tap on the option's own label chooses the goal kind, which is one answer of the step.
    await page.getByText("A role I am preparing for", { exact: true }).tap();
    await expect(page.getByRole("radio", { name: "A role I am preparing for" })).toBeChecked();

    // Act: both answers are typed into the fields the tap puts the cursor in. A phone keyboard's
    // Return key is an unmodified Enter, which this answer keeps as a newline.
    await page.getByRole("textbox", { name: "Short title" }).tap();
    await page.keyboard.type("Backend service engineer");
    const outcome = page.getByRole("textbox", { name: "What reaching it looks like" });
    await outcome.tap();
    await page.keyboard.type("Ship one documented HTTP service.");
    await page.keyboard.press("Enter");
    await page.keyboard.type("Second line of the outcome.");
    const typedOutcome = "Ship one documented HTTP service.\nSecond line of the outcome.";

    // Assert: the newline stayed in the answer and the rail is still on the goal step.
    await expect(outcome).toHaveValue(typedOutcome);
    await expect(page.getByRole("heading", { level: 2, name: "Goal" })).toBeVisible();

    // Act: a tap elsewhere in the step leaves the field, which is the commit signal a touch reader
    // has instead of a Continue control that this step no longer carries.
    await page.getByText(/^Say what you are preparing for\./u).tap();
    await expect(
      page.getByRole("heading", { level: 2, name: "Skills and experience" }),
    ).toBeVisible();
    await expect(page.getByText("Step 3 of 5: Skills and experience.")).toBeVisible();

    // Act: the optional skills step is skipped, which writes no profile and still moves the rail.
    await page.getByRole("button", { name: "Skip skills" }).tap();
    await expect(page.getByRole("heading", { level: 2, name: "Availability" })).toBeVisible();

    // Act: two-digit answers, which is the width the time budget is really written in.
    await page.getByLabel("Study weeks").tap();
    await page.keyboard.type("12");
    await page.getByLabel("Study hours each week").tap();
    await page.keyboard.type("12");

    // Assert: the step's own arithmetic reads the two-digit answers back in words.
    await expect(
      page.getByText(
        "That is 144 study hours in total: 720 minutes a week for 12 study weeks.",
      ),
    ).toBeVisible();

    // Act: leaving the last field advances, and the review step names the answers it will send.
    await page.getByText(/^Say how much time you can give this preparation\./u).tap();
    await expect(page.getByRole("heading", { level: 2, name: "Review" })).toBeVisible();
    await expect(page.getByText("Step 5 of 5: Review.")).toBeVisible();
    await expect(
      page.getByText(/12 hours a week for 12 study weeks, 144 study hours in total/u),
    ).toBeVisible();

    // Act and assert: Back reaches the answered availability step, with both numbers intact.
    await page.getByRole("button", { name: "Edit Availability" }).tap();
    await expect(page.getByRole("heading", { level: 2, name: "Availability" })).toBeFocused();
    await expect(page.getByLabel("Study weeks")).toHaveValue("12");
    await expect(page.getByLabel("Study hours each week")).toHaveValue("12");

    // Act and assert: forward again replays the same answers, so nothing is asked for twice.
    await page.getByLabel("Study hours each week").press("Enter");
    await expect(page.getByRole("heading", { level: 2, name: "Review" })).toBeVisible();
    await expect(page.getByText("Step 5 of 5: Review.")).toBeVisible();

    // Assert: no journey was created by walking the rail; the review step is where it stops, and
    // the one action that writes is still there for the learner to press.
    const steps = page.getByRole("navigation", { name: "Onboarding steps" });
    await expect(steps.getByRole("listitem")).toHaveCount(5);
    await expect(page.getByRole("button", { name: "Create journey" })).toBeVisible();

    // Assert: the review step fits the phone and axe finds nothing on it.
    const report = await measureLayout(page, null);
    expect(
      report.scrollWidth,
      `the review step scrolled horizontally at 375 px: ${String(report.scrollWidth)} > ${String(report.clientWidth)}`,
    ).toBeLessThanOrEqual(report.clientWidth);
    await expectNoAxeViolations(page, "the onboarding review step at 375 px", null);
  });
});

test("test_the_goal_and_gap_page_holds_at_375_px", async ({ page }) => {
  // Arrange and act: the page reads its goal, its templates, its gap and the reviewed catalogue.
  const surface = SURFACES[2];
  expect(surface, "the goal surface is missing from the table").toBeDefined();
  if (surface === undefined) {
    return;
  }
  await openSurface(page, surface);

  // Assert: the long identifiers the payload carries are on screen, so the width assertion is real.
  await expect(page.getByText("skill:api-idempotency").first()).toBeVisible();
  await expect(page.getByText("requirement:0190f3a0-6000-7000-8000-abcdefabcdef").first()).toBeVisible();

  // Assert: the four coverage states are reported separately, in words, at this width.
  for (const state of [
    "Evidenced by accepted work",
    "Missing",
    "Unknown",
    "Self-reported claim, not validated",
  ]) {
    await expect(page.getByText(state, { exact: true }).first()).toBeVisible();
  }

  // Assert: the review precedes the editing blocks, so the gap heading is above the one region that
  // holds both intake forms rather than behind it.
  const gapHeading = page.getByRole("heading", { level: 2, name: "The gap for this goal" });
  const intakeHeading = page.getByRole("heading", { level: 2, name: "Your advert and experience" });
  await expect(gapHeading).toBeVisible();
  await expect(intakeHeading).toBeVisible();
  const gapBox = await gapHeading.boundingBox();
  const intakeBox = await intakeHeading.boundingBox();
  expect(gapBox, "the gap heading has no box at 375 px").not.toBeNull();
  expect(intakeBox, "the intake heading has no box at 375 px").not.toBeNull();
  expect(
    gapBox?.y ?? Number.POSITIVE_INFINITY,
    "the gap region rendered below the advert and experience region",
  ).toBeLessThan(intakeBox?.y ?? Number.NEGATIVE_INFINITY);

  const report = await measureLayout(page, null);

  // Assert: no horizontal scroll and no control outside the viewport.
  expect(
    report.scrollWidth,
    `the goal page scrolled horizontally at 375 px: ${String(report.scrollWidth)} > ${String(report.clientWidth)}`,
  ).toBeLessThanOrEqual(report.clientWidth);
  expect(report.outside, "the goal page placed a control outside the viewport").toEqual([]);
  expect(report.small, "the goal page has controls under 44 by 44 CSS px").toEqual([]);

  // Assert: one top-level heading and sequential levels, which the resize must not disturb.
  await expect(page.getByRole("heading", { level: 1 })).toHaveCount(1);

  // Assert: axe finds nothing at any impact at this width.
  await expectNoAxeViolations(page, "the goal and gap page at 375 px", null);
});

test("test_the_gap_editor_is_operable_at_375_px", async ({ page }) => {
  // Arrange
  const surface = SURFACES[3];
  expect(surface, "the gap editor surface is missing from the table").toBeDefined();
  if (surface === undefined) {
    return;
  }
  await openSurface(page, surface);

  // Act: type a query into the search combobox with the keyboard and open its result list.
  const search = page.getByRole("combobox", { name: "Find a reviewed skill to add" });
  await search.focus();
  await page.keyboard.type("index");
  const list = page.getByRole("listbox", { name: "Reviewed skills this goal may ask for" });
  await expect(list).toBeVisible();

  // Act: walk the list from the field and choose the entry with Enter, as the combobox pattern tells.
  await page.keyboard.press("ArrowDown");
  await page.keyboard.press("Enter");

  // Assert: exactly one change is staged, and the page says nothing has been sent yet.
  const staged = page.getByRole("heading", { level: 3, name: "The change waiting to be sent" });
  await expect(staged).toBeVisible();
  await expect(page.getByText("skill:sql-query-indexing").first()).toBeVisible();
  const send = page.getByRole("button", { name: "Send this revision" });
  await expect(send).toBeEnabled();
  await expect(page.getByRole("status").first()).toContainText(
    "Nothing has been sent yet",
  );

  // Act: discard the staged change with the keyboard, which must not write anything.
  const discard = page.getByRole("button", { name: "Discard this change" });
  await discard.focus();
  await page.keyboard.press("Enter");
  await expect(staged).toBeHidden();

  // Assert: the editor's own controls are whole targets and none of them leaves the viewport.
  const report = await measureLayout(page, GAP_EDITOR_HEADING);
  expect(report.small, "the gap editor has controls under 44 by 44 CSS px").toEqual([]);
  expect(report.outside, "the gap editor placed a control outside the viewport").toEqual([]);
  expect(
    report.scrollWidth,
    `the gap editor scrolled the document horizontally at 375 px: ${String(report.scrollWidth)} > ${String(report.clientWidth)}`,
  ).toBeLessThanOrEqual(report.clientWidth);

  // Assert: axe finds nothing at any impact, scoped to the editor's own region.
  await expectNoAxeViolations(page, "the gap editor at 375 px", GAP_EDITOR_HEADING);
});

test("test_the_path_page_and_its_change_panel_hold_at_375_px", async ({ page }) => {
  // Arrange and act: the steps, the two columns and the change panel all read from the stubbed routes.
  const surface = SURFACES[4];
  expect(surface, "the path surface is missing from the table").toBeDefined();
  if (surface === undefined) {
    return;
  }
  await openSurface(page, surface);

  // Act: state a new weekly availability and preview the change, which renders the diff at this width.
  const minutes = page.getByRole("spinbutton", { name: "Minutes per week you now have" });
  await minutes.focus();
  await page.keyboard.type("180");
  await page.getByRole("button", { name: "Preview the change" }).click();
  const approve = page.getByRole("button", { name: "Approve this change" });
  await expect(approve).toBeVisible();

  // Assert: the reviewed diff is on screen with its sections, so the measurement is not of an empty box.
  await expect(page.getByRole("heading", { level: 4, name: "Steps added" })).toBeVisible();
  await expect(page.getByRole("heading", { level: 4, name: "The versions you are reviewing" })).toBeVisible();

  const report = await measureLayout(page, null);

  // Assert: the document never scrolls sideways, even with the diff and its long identifiers rendered.
  expect(
    report.scrollWidth,
    `the path page scrolled horizontally at 375 px: ${String(report.scrollWidth)} > ${String(report.clientWidth)}`,
  ).toBeLessThanOrEqual(report.clientWidth);

  // Assert: the scroll boxes contain the wide tables, so no control is pushed out of the viewport.
  expect(report.outside, "the path page placed a control outside the viewport").toEqual([]);
  expect(report.small, "the path page has controls under 44 by 44 CSS px").toEqual([]);

  // Assert: axe finds nothing at any impact at this width.
  await expectNoAxeViolations(page, "the path page and its change panel at 375 px", null);
});

test("test_the_step_list_reads_without_panning_at_375_px", async ({ page }) => {
  // Arrange: the path page, whose steps are the surface this card is about.
  const surface = SURFACES[4];
  expect(surface, "the path surface is missing from the table").toBeDefined();
  if (surface === undefined) {
    return;
  }
  await openSurface(page, surface);

  // Act: read the steps list, every box inside it, and every scroll box on the page.
  const list = page.getByRole("list", { name: "The steps of this path" });
  await expect(list).toBeVisible();
  const report = await list.evaluate((element) => {
    const outside: string[] = [];
    const viewport = window.innerWidth;
    for (const item of [element, ...element.querySelectorAll("*")]) {
      const rect = item.getBoundingClientRect();
      const style = getComputedStyle(item);
      // A closed disclosure's contents have no box, so they are not text the reader has been shown.
      if (style.visibility === "hidden" || rect.width === 0) {
        continue;
      }
      if (rect.left < -1 || rect.right > viewport + 1) {
        outside.push(
          `${item.tagName.toLowerCase()} [${String(Math.round(rect.left))},${String(Math.round(rect.right))}]`,
        );
      }
    }
    return {
      cards: element.children.length,
      text: (element.textContent ?? "").replace(/\s+/gu, " "),
      outside,
      clipped: [...document.querySelectorAll("body, body *")]
        .filter((candidate) => ["auto", "scroll"].includes(getComputedStyle(candidate).overflowX))
        .filter((candidate) => candidate.scrollWidth > candidate.clientWidth + 1)
        .map(
          (candidate) =>
            `${candidate.tagName.toLowerCase()} ${String(candidate.scrollWidth)}>${String(candidate.clientWidth)}`,
        ),
    };
  });

  // Assert: both fixture steps are on screen, with the state word each of them prints.
  expect(report.cards, "the path page did not render both steps").toBe(2);
  expect(report.text).toContain("Done");
  expect(report.text).toContain("Not started");
  for (const state of ["Done", "Not started"]) {
    const badge = list.getByText(state, { exact: true });
    await expect(badge, `the ${state} step is not visible`).toBeVisible();
    const box = await badge.boundingBox();
    expect(box, `the ${state} step has no box`).not.toBeNull();
    if (box === null) {
      continue;
    }
    expect(box.x, `the ${state} step starts left of the viewport`).toBeGreaterThanOrEqual(-1);
    expect(box.x + box.width, `the ${state} step reaches past the viewport`).toBeLessThanOrEqual(
      MOBILE_VIEWPORT.width + 1,
    );
  }

  // Assert: nothing in the step list sits outside the 375 px viewport it is read in.
  expect(report.outside, "the step list placed content outside the viewport").toEqual([]);

  // Assert: no scroll box clips its own content either. The document-level check the other cases make
  // cannot see a box that scrolls internally, which is exactly how a table hid the step state.
  expect(report.clipped, "a scroll box on the path page clips its own content").toEqual([]);
});

test("test_a_step_disclosure_is_keyboard_reachable_with_visible_focus", async ({ page }) => {
  // Arrange: the path page as a keyboard user meets it.
  const surface = SURFACES[4];
  expect(surface, "the path surface is missing from the table").toBeDefined();
  if (surface === undefined) {
    return;
  }
  await openSurface(page, surface);
  const region = page.getByRole("region", { name: "The steps of this path" });
  const summary = region.locator("summary").first();
  const disclosure = region.locator("details").first();

  // Assert: the first step's identifiers are a labelled disclosure that starts closed.
  await expect(summary).toHaveText("Step key and identifiers");
  await expect(disclosure).not.toHaveAttribute("open", "");

  // Act: reach the summary with the keyboard, which is what makes the focus-visible ring apply.
  await summary.focus();
  await page.keyboard.press("Tab");
  await page.keyboard.press("Shift+Tab");
  await expect(summary).toBeFocused();
  await page.keyboard.press("Enter");

  // Assert: Enter opened it, focus stayed on the summary, and the focus ring is drawn rather than none.
  await expect(disclosure).toHaveAttribute("open", "");
  await expect(summary).toBeFocused();
  const outline = await summary.evaluate((element) => getComputedStyle(element).outlineStyle);
  expect(outline, "the summary draws no focus ring").not.toBe("none");
});

test("test_declining_a_preview_leaves_the_path_at_its_version", async ({ page }) => {
  // Arrange: the path page, and a record of every write it asks for.
  const surface = SURFACES[4];
  expect(surface, "the path surface is missing from the table").toBeDefined();
  if (surface === undefined) {
    return;
  }
  await openSurface(page, surface);
  const writes: string[] = [];
  page.on("request", (request) => {
    if (request.method() !== "GET") {
      writes.push(new URL(request.url()).pathname);
    }
  });
  const version = async (): Promise<string> =>
    page.evaluate(() => {
      const heading = [...document.querySelectorAll("h2")].find(
        (candidate) => (candidate.textContent ?? "").trim() === "How these two documents were read",
      );
      const section = heading?.closest("section") ?? null;
      const term = [...(section?.querySelectorAll("dt") ?? [])].find(
        (candidate) => (candidate.textContent ?? "").trim() === "Path version",
      );
      return (term?.nextElementSibling?.textContent ?? "").trim();
    });
  const before = await version();
  expect(before, "the path page did not name its version").toBe("3");

  // Act: preview a change against that version, then decline the difference it showed.
  await page.getByRole("spinbutton", { name: "Minutes per week you now have" }).fill("180");
  await page.getByRole("button", { name: "Preview the change" }).click();
  await expect(page.getByRole("button", { name: "Approve this change" })).toBeVisible();
  await expect(page.getByRole("heading", { level: 4, name: "Steps added" })).toBeVisible();
  await page.getByRole("button", { name: "Decline" }).click();

  // Assert: the difference is gone, no approval was sent, and the path is still the version it was.
  await expect(page.getByRole("heading", { level: 4, name: "Steps added" })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Approve this change" })).toHaveCount(0);
  expect(writes.filter((path) => path.endsWith("/apply-change"))).toEqual([]);
  expect(writes.filter((path) => path.endsWith("/preview-change"))).toHaveLength(1);
  expect(await version(), "declining a preview changed the path version").toBe(before);
});

test("test_every_focusable_control_on_the_five_pages_meets_the_44_px_target", async ({
  page,
}) => {
  // Arrange: one report per surface, measured at the phone width the card names.
  const undersized: { surface: string; control: string; measured: string }[] = [];

  for (const surface of SURFACES) {
    // Act
    await openSurface(page, surface);
    if (surface.reveal !== undefined) {
      await surface.reveal(page);
    }
    const report = await measureLayout(page, surface.region);

    // Assert: nothing scrolls sideways, which would itself put a target out of reach.
    expect(
      report.scrollWidth,
      `${surface.name} scrolled horizontally at 375 px before its targets were measured`,
    ).toBeLessThanOrEqual(report.clientWidth);

    // Assert: controls were actually measured, so a surface that rendered none cannot pass here.
    expect(
      report.scanned,
      `${surface.name} rendered no measurable control at 375 px`,
    ).toBeGreaterThan(0);

    // Assert: collect rather than stop at the first surface, so one run names every failure at once.
    for (const control of report.small) {
      undersized.push({
        surface: surface.name,
        control: control.control,
        measured:
          `${String(control.width)}x${String(control.height)}` +
          (control.targetWidth === null
            ? " with no label to carry it"
            : ` with a label of ${String(control.targetWidth)}x${String(control.targetHeight)}`),
      });
    }
  }

  // Assert: every focusable control offers at least 44 by 44 CSS pixels, itself or through its label.
  expect(
    undersized,
    `controls under ${String(MIN_TARGET_PX)} by ${String(MIN_TARGET_PX)} at 375 px`,
  ).toEqual([]);
});

test("test_reduced_motion_disables_every_transition_on_the_five_pages", async ({ page }) => {
  // Arrange: prove the check is not vacuous first. The landing page's calls to action do declare a
  // transition, so a run that finds none under `reduce` is a run that removed a real one.
  await page.emulateMedia({ reducedMotion: "no-preference" });
  await openSurface(page, SURFACES[0] ?? { name: "the landing page", path: "/", heading: "Roleward", region: null });
  const motionAllowed = await page.evaluate(() =>
    [...document.querySelectorAll("*")].some((element) => {
      const style = getComputedStyle(element);
      return (
        style.transitionDuration.split(",").some((value) => value.trim() !== "0s") ||
        (style.animationName !== "none" && style.animationDuration !== "0s")
      );
    }),
  );
  expect(
    motionAllowed,
    "no element declared motion even with motion allowed, so the reduced-motion assertion proves nothing",
  ).toBe(true);

  // Act: a reader's own setting, applied before each document loads.
  await page.emulateMedia({ reducedMotion: "reduce" });
  for (const surface of SURFACES) {
    await openSurface(page, surface);
    // The largest state is opened with motion disabled, so the scan covers the elements a first paint
    // does not show and the same act proves the disabled motion never blocked it.
    if (surface.reveal !== undefined) {
      await surface.reveal(page);
    }

    // Assert: every computed transition and animation duration on the page is zero, read from the
    // computed style so a rule that re-enables motion inside a `reduce` block would fail here.
    const running = await page.evaluate(() => {
      const moving: string[] = [];
      for (const element of document.querySelectorAll("body, body *")) {
        const style = getComputedStyle(element);
        const transitions = style.transitionDuration.split(",").map((value) => value.trim());
        const animations = style.animationDuration.split(",").map((value) => value.trim());
        const animated = animations.some(
          (value) => value !== "" && value !== "0s" && style.animationName !== "none",
        );
        if (transitions.some((value) => value !== "" && value !== "0s") || animated) {
          const label = (element.getAttribute("class") ?? element.tagName).slice(0, 60);
          moving.push(`${label} transition=${style.transitionDuration} animation=${style.animationDuration}`);
        }
      }
      const media = matchMedia("(prefers-reduced-motion: reduce)").matches;
      return { media, moving, scanned: document.querySelectorAll("body, body *").length };
    });

    // Assert: the preference reached the page, nothing animates, and the whole document was scanned.
    expect(running.media, `the reduced-motion preference did not reach ${surface.name}`).toBe(true);
    expect(running.scanned, `nothing was scanned on ${surface.name}`).toBeGreaterThan(10);
    expect(
      running.moving,
      `${surface.name} still runs motion under the reduced-motion preference`,
    ).toEqual([]);
  }

  // Assert: motion never blocks an action. With the preference still in force, a keyboard action on
  // the page that declares a transition still completes: the link navigates on one Enter press.
  await page.goto("/");
  const createAccount = page.getByRole("link", { name: "Create an account" });
  await createAccount.focus();
  await expect(createAccount).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/\/register$/);
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
});

test("test_every_page_is_zoomable_to_200_percent_without_losing_content", async ({ page }) => {
  // Arrange: Playwright's Chromium cannot apply page zoom to a document, so this uses the proxy the
  // repository's own mobile spec already uses — a 640 px viewport, which is what a 1280 px window
  // lays out as at 200% text zoom — and then adds WCAG 1.4.10's 320 px reflow floor beneath it.
  for (const viewport of [
    { label: "a 200% zoom proxy (640 px)", size: ZOOM_PROXY_VIEWPORT },
    { label: "WCAG 1.4.10 reflow (320 px)", size: NARROW_VIEWPORT },
  ]) {
    await page.setViewportSize(viewport.size);

    for (const surface of SURFACES) {
      // Act: the largest state of each surface is opened, so reflow is proved of the editor and the
      // reviewed diff rather than only of a first paint.
      await openSurface(page, surface);
      if (surface.reveal !== undefined) {
        await surface.reveal(page);
      }
      const report = await measureLayout(page, surface.region);

      // Assert: the page reflows instead of scrolling sideways, which is what the requirement means.
      expect(
        report.scrollWidth,
        `${surface.name} scrolled horizontally at ${viewport.label}: ${String(report.scrollWidth)} > ${String(report.clientWidth)}`,
      ).toBeLessThanOrEqual(report.clientWidth);
      expect(
        report.outside,
        `${surface.name} placed a control outside the viewport at ${viewport.label}`,
      ).toEqual([]);

      // Assert: nothing is lost. The top-level heading and, where the surface is a page, its first
      // section heading are both still rendered with a box rather than clipped away.
      expect(
        await hasVisibleBox(page, "h1"),
        `${surface.name} lost its top-level heading at ${viewport.label}`,
      ).toBe(true);
      // The section heading is read from the page's own landmark: the shell's navigation group
      // labels sit inside the drawer's panel, which stays in the DOM while closed, so a
      // document-order heading query finds a hidden one ahead of the page's.
      expect(
        await hasVisibleBox(page, "main h2"),
        `${surface.name} lost its first section heading at ${viewport.label}`,
      ).toBe(true);
    }
  }
});
