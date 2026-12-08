import AxeBuilder from "@axe-core/playwright";
import { expect, test as base } from "@playwright/test";
import type { ConsoleMessage, Locator, Page } from "@playwright/test";

/**
 * Browser contract of the public landing page (PRD US-29).
 *
 * The page states what Roleward does, how it works, what evidence means, its privacy position and its
 * current limitations, with two calls to action. This run proves the parts only a browser can: one
 * `h1`, heading order, both addresses, an accessibility scan at every impact, the phone-width layout,
 * a keyboard-only path, reduced motion, the absence of any API or third-party request, and a clean
 * console.
 *
 * The API answers are stubbed at the HTTP boundary even though the page must never reach them: the
 * stubs keep a hypothetical request from failing as a proxied 500 and muddying the console gate,
 * while the request assertion below still proves that nothing was asked for. The one tolerated
 * console line is the sign-in and register pages' anonymous session read, which the calls-to-action
 * test navigates to; the landing page itself issues no request.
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

/** Accessible names of the six sections the page must present, in document order. */
const SECTION_NAMES = [
  "What Roleward does",
  "How it works",
  "What evidence means here",
  "Privacy position",
  "Limitations",
  "Get started",
] as const;

/** The smallest interactive target a phone-width layout is held to, in CSS pixels. */
const MIN_TARGET_PX = 44;

/** Width the phone-width assertions run at; the narrowest layout the PRD names. */
const PHONE_VIEWPORT = { width: 375, height: 667 } as const;

/** Console and page error text observed during one test. */
type ConsoleGate = {
  /** Every console error and uncaught page error reported by the browser. */
  errors: string[];
};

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

/** Chrome's console text for a 401 response. */
const UNAUTHORIZED_RESOURCE_LOG =
  "Failed to load resource: the server responded with a status of 401 (Unauthorized)";

/** Path of the one route whose anonymous answer is a 401 by design. */
const SESSION_PATH = "/api/v1/auth/session";

/**
 * Reports whether one console message is the browser logging an expected anonymous session read.
 *
 * The landing page issues no request at all, which its own test asserts on the request list rather
 * than on the console. The tolerance exists for the sign-in and register pages a call to action
 * navigates to: they read the session, and the public route answers an anonymous visitor with 401.
 * Only that exact message, from that exact route, is tolerated; a 401 anywhere else, any other
 * status and every page error still fails the test, so the gate keeps its meaning.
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
 * Attaches the console gate and the API stubs before the page is used.
 * @param page The browser page under test.
 * @param gate Mutable message list asserted when the test finishes.
 * @param runTest Playwright's fixture callback that runs the test body.
 */
async function preparePage(
  page: Page,
  gate: ConsoleGate,
  runTest: (value: ConsoleGate) => Promise<void>,
): Promise<void> {
  page.on("console", (message: ConsoleMessage) => {
    if (message.type() === "error" && !isExpectedAnonymousSessionLog(message)) {
      gate.errors.push(`console: ${message.text()}`);
    }
  });
  page.on("pageerror", (error) => {
    gate.errors.push(`page error: ${error.message}`);
  });
  await page.route("**/api/v1/meta", (route) => route.fulfill({ json: STUB_META }));
  await page.route("**/api/v1/auth/session", (route) =>
    route.fulfill({ status: 401, json: STUB_ANONYMOUS }),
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

/**
 * Presses Tab until one control has focus, failing when it is unreachable.
 *
 * The bound is a reachability assertion rather than a timing workaround: a control that cannot be
 * reached within the page's own focus order is a keyboard defect, and a fixed number of presses
 * would hide it.
 * @param page The browser page under test.
 * @param target Control that must receive focus.
 */
async function tabTo(page: Page, target: Locator): Promise<void> {
  for (let presses = 0; presses < 20; presses += 1) {
    const focused = await target.evaluate((element) => element === document.activeElement);
    if (focused) {
      return;
    }
    await page.keyboard.press("Tab");
  }
  throw new Error("the control was not reachable with the Tab key");
}

test("the landing page renders one heading and its sections in order", async ({ page }) => {
  // Act
  await page.goto("/");

  // Assert: one top-level heading, the shell's landmarks, and the six sections named in order.
  await expect(page.getByRole("heading", { level: 1, name: "Roleward" })).toBeVisible();
  await expect(page.getByRole("heading", { level: 1 })).toHaveCount(1);
  await expect(page.getByRole("banner")).toBeVisible();
  await expect(page.getByRole("main")).toBeVisible();
  await expect(page.getByRole("region")).toHaveCount(6);
  for (const name of SECTION_NAMES) {
    await expect(page.getByRole("heading", { level: 2, name })).toBeVisible();
  }

  // Assert: the heading sequence never skips a level, read from the rendered document rather than
  // from the component's source.
  const levels = await page
    .getByRole("heading")
    .evaluateAll((headings) => headings.map((heading) => Number(heading.tagName.slice(1))));
  expect(levels).toEqual([1, 2, 2, 2, 2, 2, 2]);
});

test("the landing page states the evidence rule and its current limitations", async ({ page }) => {
  // Act
  await page.goto("/");

  // Assert: completion is not competence, self-report is not evidence, and no step is removed.
  const evidence = page.getByRole("region", { name: "What evidence means here" });
  await expect(evidence).toContainText("not the same as being able to do the work");
  await expect(evidence).toContainText("published rubric");
  await expect(evidence).toContainText("never evidence");
  await expect(evidence).toContainText("never removes a step");

  // Assert: the limitations are the ones this build actually has.
  const limits = page.getByRole("region", { name: "Limitations" });
  await expect(limits).toContainText("No cloud deployment");
  await expect(limits).toContainText("No real personal data");
  await expect(limits).toContainText("No prediction of whether you will be hired");
  await expect(limits).toContainText("No certification is issued");
  await expect(limits).toContainText("reviewed source corpus");
  await expect(limits).toContainText("research modes are limited");

  // Assert: the privacy position names what is stored and that deletion controls exist.
  const privacy = page.getByRole("region", { name: "Privacy position" });
  await expect(privacy).toContainText("offline on fixtures with synthetic data");
  await expect(privacy).toContainText("Deletion controls exist in the workspace");
});

test("both calls to action lead to the public pages they name", async ({ page }) => {
  // Arrange
  await page.goto("/");

  // Act
  await page.getByRole("link", { name: "Sign in" }).click();

  // Assert
  await expect(page).toHaveURL(/\/signin$/);
  await expect(page.getByRole("heading", { level: 1, name: "Sign in" })).toBeVisible();

  // Act: back to the start page, then the second call to action.
  await page.goto("/");
  await page.getByRole("link", { name: "Create an account" }).click();

  // Assert
  await expect(page).toHaveURL(/\/register$/);
  await expect(page.getByRole("heading", { level: 1, name: "Create an account" })).toBeVisible();
});

test("the landing page issues no API request and no third-party request", async ({ page }) => {
  // Arrange: every request the page makes is collected before the address is opened, so the
  // assertion describes what the page did rather than what a stub answered.
  const requested: string[] = [];
  page.on("request", (request) => {
    requested.push(request.url());
  });

  // Act
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1, name: "Roleward" })).toBeVisible();

  // Assert: the public page reached no operation route. Only the API prefix counts: the development
  // server also serves the page's own modules from paths such as `/src/api/client.ts`, and those
  // are the page's code, not a call to the service.
  const apiRequests = requested.filter((url) => new URL(url).pathname.startsWith("/api/"));
  expect(apiRequests, "the landing page issued an API request").toEqual([]);

  // Assert: every request stayed on this origin. The browser's own resource timeline is read as
  // well, so a request the listener missed would still fail here.
  const origin = new URL(page.url()).origin;
  const offOrigin = requested.filter((url) => {
    const parsed = new URL(url);
    return parsed.protocol.startsWith("http") && parsed.origin !== origin;
  });
  expect(offOrigin, "the page requested a third-party origin").toEqual([]);
  const resources = await page.evaluate(() =>
    performance
      .getEntriesByType("resource")
      .map((entry) => entry.name)
      .concat([window.location.href]),
  );
  const offOriginResources = resources.filter((url) => {
    const parsed = new URL(url);
    return parsed.protocol.startsWith("http") && parsed.origin !== origin;
  });
  expect(offOriginResources, "a resource came from a third-party origin").toEqual([]);
});

test("the landing page has zero axe violations at every impact", async ({ page }) => {
  // Arrange
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();

  // Act: audit the whole rendered page with axe's default rule set; no part of the document is
  // excluded from the context and no rule is disabled.
  const results = await new AxeBuilder({ page }).analyze();

  // Assert: no violation at any impact, not only the critical and serious ones this repository's
  // shell gate blocks on. The list is reported rule by rule so a failure names the fix.
  expect(
    results.violations,
    `axe reported violations on /:\n${describeViolations(results.violations)}`,
  ).toEqual([]);
});

test("the landing page fits 375 px and every control keeps a full-size target", async ({ page }) => {
  // Arrange
  await page.setViewportSize(PHONE_VIEWPORT);

  // Act
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1, name: "Roleward" })).toBeVisible();

  // Assert: nothing scrolls sideways.
  const width = await page.evaluate(() => ({
    scrollWidth: document.documentElement.scrollWidth,
    clientWidth: document.documentElement.clientWidth,
  }));
  expect(
    width.scrollWidth,
    `the page scrolled sideways at 375 px: ${String(width.scrollWidth)} > ${String(width.clientWidth)}`,
  ).toBeLessThanOrEqual(width.clientWidth);

  // Assert: every visible control is at least 44 by 44 CSS pixels, measured on its own box.
  const small = await page.evaluate((minimum: number) => {
    const undersized: string[] = [];
    const selector = "button, a[href], input, select, textarea, summary, [role='button']";
    for (const element of document.querySelectorAll(selector)) {
      if (!(element instanceof HTMLElement)) {
        continue;
      }
      const rect = element.getBoundingClientRect();
      const style = getComputedStyle(element);
      if (style.visibility === "hidden" || rect.width === 0 || rect.height === 0) {
        continue;
      }
      const label = (element.textContent ?? "").trim().replace(/\s+/gu, " ").slice(0, 40);
      if (rect.width < minimum || rect.height < minimum) {
        undersized.push(
          `${element.tagName.toLowerCase()} "${label}" is ${String(Math.round(rect.width))}x${String(
            Math.round(rect.height),
          )}`,
        );
      }
    }
    return undersized;
  }, MIN_TARGET_PX);
  expect(small, "a control was smaller than the 44 by 44 minimum at 375 px").toEqual([]);
});

test("both calls to action are reachable with the keyboard alone", async ({ page }) => {
  // Arrange
  await page.setViewportSize(PHONE_VIEWPORT);
  await page.goto("/");

  // Act: the skip link and the wordmark come first in the public shell, then the page's own actions.
  const signIn = page.getByRole("link", { name: "Sign in" });
  await tabTo(page, signIn);

  // Assert
  await expect(signIn).toBeFocused();
  const focusRing = await signIn.evaluate((element) => {
    const style = getComputedStyle(element);
    return { width: style.outlineWidth, style: style.outlineStyle };
  });
  expect(focusRing.style, "the focused action must show a visible focus ring").not.toBe("none");
  expect(Number.parseFloat(focusRing.width)).toBeGreaterThanOrEqual(2);

  // Act: the next tab stop is the second action, and Enter follows it.
  await page.keyboard.press("Tab");
  const createAccount = page.getByRole("link", { name: "Create an account" });
  await expect(createAccount).toBeFocused();

  // Assert: the keyboard path navigates, so the actions are operable and not merely focusable.
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/\/register$/);
});

test("reduced motion leaves the page with no animation or transition", async ({ page }) => {
  // Arrange: the visitor asks the platform for less motion before the page is loaded.
  await page.emulateMedia({ reducedMotion: "reduce" });

  // Act
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1, name: "Roleward" })).toBeVisible();

  // Assert: no element on the page runs a transition or an animation. Every duration is read from
  // the computed style, so a rule that re-enables motion under `reduce` fails here.
  const motion = await page.evaluate(() => {
    const running: string[] = [];
    for (const element of document.querySelectorAll("body, body *")) {
      const style = getComputedStyle(element);
      const transitions = style.transitionDuration.split(",").map((value) => value.trim());
      const animations = style.animationDuration.split(",").map((value) => value.trim());
      const moving =
        transitions.some((value) => value !== "" && value !== "0s") ||
        animations.some((value) => value !== "" && value !== "0s");
      if (moving) {
        running.push(
          `${element.tagName.toLowerCase()} transitions=${style.transitionDuration} ` +
            `animations=${style.animationDuration}`,
        );
      }
    }
    return { matches: matchMedia("(prefers-reduced-motion: reduce)").matches, running };
  });
  expect(motion.matches, "the reduced-motion preference did not reach the page").toBe(true);
  expect(motion.running, "an element still animated under the reduced-motion preference").toEqual(
    [],
  );
});
