import AxeBuilder from "@axe-core/playwright";
import { expect, test as base } from "@playwright/test";
import type { ConsoleMessage, Page } from "@playwright/test";

/**
 * The mobile proof for the I2–I4 pages: no horizontal scroll, a keyboard-only drawer, axe at every
 * impact level and a 44 by 44 minimum on every control.
 *
 * **Why the API is stubbed here.** The I2–I4 journey spec starts the real fixture server on port
 * 8000 and owns that port for its whole run; a second suite cannot take it, and the shell contract
 * this file proves is a layout and accessibility contract that does not depend on which process
 * answers. Every response is therefore fulfilled at the HTTP boundary with contract-shaped
 * documents, exactly as `shell.spec.ts` does, so the run needs no backend, no database and no
 * provider. The page still reaches them only through `src/api/client.ts` and the typed feature
 * modules, so the client's envelope handling is exercised; only the server is replaced.
 *
 * **What is asserted, and where the line is.** This suite is the mobile proof and nothing else: it
 * does not re-drive the journey, and it does not restate an assertion the journey or shell spec
 * already owns. It measures the document, the controls and the drawer at 375 px, then repeats the
 * overflow and axe checks at 320 px and at a 200% zoom equivalent, which is what "reflow" means in
 * WCAG 2.2 AA (1.4.10).
 *
 * **The console gate.** A console error, an uncaught page error or a failed request fails the test
 * unless it is one of the refusals named in `ALLOWED_CONSOLE`. A layout that logs while it settles
 * is not proven by an assertion that ignores the log.
 */

/** Viewport the mobile proof is written against: a small phone in portrait. */
const MOBILE_VIEWPORT = { width: 375, height: 667 };

/** The narrowest viewport the reflow requirement names (WCAG 1.4.10's 320 CSS pixels). */
const NARROW_VIEWPORT = { width: 320, height: 640 };

/**
 * The viewport a 200% zoom of a 1280 px desktop is equivalent to for reflow purposes.
 *
 * A page that fits 640 CSS pixels at a 1280 px window with the text scaled to 200% lays out as if it
 * had 640 CSS pixels of width; measuring the 640 px viewport proves the same reflow property without
 * needing a real zoom, which Playwright's Chromium cannot apply to a page.
 */
const ZOOMED_VIEWPORT = { width: 640, height: 720 };

/** The smallest target any control may offer, in CSS pixels (WCAG 2.2 AA 2.5.8 is 24; this is 44). */
const MIN_TARGET_PX = 44;

/** The one navigation landmark's accessible name, in the rail and in the drawer alike. */
const NAV_NAME = "Main";

/** Accessible name of the single control that opens the drawer on a narrow viewport. */
const OPENER_NAME = "Open the main menu";

/** Accessible name of the control that closes the drawer from inside the panel. */
const CLOSE_NAME = "Close the main menu";

/** Journey identifier every stub answers for. */
const JOURNEY_ID = "journey:01a24276-7600-71e9-a083-f932b7e2d623";

/** Plan identifier every plan stub answers for. */
const PLAN_ID = "plan:0190f3a0-0000-7000-8000-abcdefabcdef";

/** Plan version every plan stub publishes. */
const PLAN_VERSION = 1;

/**
 * Console text this suite tolerates.
 *
 * A stubbed 404 or 500 is answered on purpose by a route under test, and Chromium logs the failed
 * request itself; the page's own handling of it is what the test asserts, so the browser's line is
 * not a defect. Nothing else is allowed through.
 */
const ALLOWED_CONSOLE = [
  /Failed to load resource: the server responded with a status of 404/u,
  /Failed to load resource: the server responded with a status of 500/u,
];

/** The `/api/v1/meta` document, shaped as the route publishes it (no envelope). */
const META = {
  schema_version: 1,
  build_id: "roleward/mobile",
  mode: "fixture",
  environment: "dev",
  feature_flags: {
    schema_version: 1,
    dev_fixtures: true,
    live_provider: false,
    streaming_chat: false,
  },
};

/** The session view a signed-in stub answers with; the token is synthetic. */
const SESSION = {
  schema_version: 1,
  owner_id: "owner:01a24276-7600-71e9-a083-f932b7e2d623",
  email: "learner@example.test",
  csrf_token: "csrf-mobile-token",
  expires_at: "2026-12-11T09:30:00Z",
};

/** The failure envelope an anonymous visitor's session read receives. */
const ANONYMOUS = failure("UNAUTHENTICATED", "Authentication is required.");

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

/**
 * A long, unbroken identifier used in every payload that carries one.
 *
 * A real identifier is exactly this shape — an opaque prefix and a UUID — and it is the thing that
 * widens a narrow layout when nothing wraps it. Repeating it as the row data makes the reflow
 * assertion meaningful instead of proving a page of short words.
 */
const LONG_ID = "requirement:0190f3a0-6000-7000-8000-abcdefabcdef";

/** The weekly capacity table the plan's Markdown carries, wide enough to overflow a phone. */
const PLAN_TABLE = [
  "| Week | Capacity (minutes) | Scheduled (minutes) | Focus |",
  "| --- | --- | --- | --- |",
  "| 1 | 240 | 240 | Read the frozen job advert and record requirement candidates |",
  "| 2 | 240 | 240 | Compare the requirement candidates against demonstrated evidence |",
  "| 3 | 240 | 240 | Practise the two essential requirements that stay partial |",
].join("\n");

/** The eight-section plan document the plan and export stubs answer with. */
const PLAN_MARKDOWN = [
  "# Career transition plan",
  "",
  "This plan is a draft awaiting your decision.",
  "",
  PLAN_TABLE,
  "",
  "```text",
  "A long code block line that must wrap or scroll inside its own box rather than widening the page",
  "```",
  "",
  "```mermaid",
  "graph TD; A[Requirement] --> B[Activity] --> C[Evidence];",
  "```",
].join("\n");

/** One plan version summary, as the collection read publishes it. */
const PLAN_SUMMARY = {
  schema_version: 1,
  plan_id: PLAN_ID,
  version: PLAN_VERSION,
  approval_state: "proposed",
  week_count: 6,
  activity_count: 12,
  scheduled_minutes: 1440,
  total_cap_minutes: null,
  week_capacity_minutes: [240, 240, 240, 240, 240, 240],
  input_versions: [],
  uncovered_objectives: [],
};

/** The plan document the exact-version read answers with. */
const PLAN_DOCUMENT = {
  schema_version: 1,
  plan_id: PLAN_ID,
  plan_version: PLAN_VERSION,
  content_hash: "a".repeat(64),
  markdown: PLAN_MARKDOWN,
  sections: [],
  appendices: [],
};

/** The recommendation the progress read answers with. */
const NEXT_ACTION = {
  schema_version: 1,
  activity_id: "activity:0190f3a0-1000-7000-8000-abcdefabcdef",
  title: "Draft one achievement statement for the essential requirement",
  minutes: 45,
  reason: `No accepted evidence covers ${LONG_ID}, and it is an essential requirement.`,
  evidence_ids: [],
  objective_ids: [LONG_ID],
};

/** The progress report the read answers with. */
const PROGRESS_REPORT = {
  schema_version: 1,
  plan_id: PLAN_ID,
  plan_version: PLAN_VERSION,
  watermark: 7,
  next_action: NEXT_ACTION,
};

/** The readiness report the read answers with. */
const READINESS_REPORT = {
  schema_version: 1,
  plan_id: PLAN_ID,
  plan_version: PLAN_VERSION,
  policy_version: "1",
  watermark: 7,
  narration: null,
  next_action: NEXT_ACTION,
  items: [
    {
      schema_version: 1,
      requirement_id: LONG_ID,
      priority: "essential",
      coverage: "partial",
      evidence_ids: ["evidence:0190f3a0-6000-7000-8000-abcdefabcdef"],
      objective_ids: [LONG_ID],
      needs_review: false,
      reason: `One accepted record covers part of ${LONG_ID}.`,
    },
  ],
};

/** The notebook document the read answers with. */
const NOTEBOOK_DOCUMENT = {
  schema_version: 1,
  version: 3,
  notebook: {
    schema_version: 1,
    journey_id: JOURNEY_ID,
    plan_id: PLAN_ID,
    plan_version: PLAN_VERSION,
    selected_snapshot_ids: [],
    excluded_snapshot_ids: [],
    active_packs: [],
    note_ids: [],
  },
  sources: [],
};

/**
 * The private-note listing the rail's notes panel reads when the notebook opens.
 *
 * This mobile suite measures layout and audit results, so the honest answer is the empty listing a
 * journey with no note receives. The panel reads on mount, and this suite records any request it
 * did not foresee rather than letting it fall through to the dev proxy.
 */
const NOTES_LISTING = {
  schema_version: 1,
  document_version: 1,
  notes: [],
};

/** The export render the page's own action commits. */
const EXPORT_RESULT = {
  schema_version: 1,
  run_id: "run:0190f3a0-2000-7000-8000-abcdefabcdef",
  replayed: false,
  export: {
    schema_version: 1,
    plan_id: PLAN_ID,
    plan_version: PLAN_VERSION,
    content_hash: "b".repeat(64),
    markdown: PLAN_MARKDOWN,
    sections: [],
    appendices: [],
    source_manifest: [],
    warnings: [],
    master_prompt: {
      schema_version: 1,
      prompt_manifest_version: 1,
      text: "A standalone anonymised master prompt.",
    },
  },
};

/** One route the mobile proof covers. */
type MobileRoute = {
  /** Address the route answers at. */
  readonly path: string;
  /** Readable name, used in the test title and in a failure message. */
  readonly name: string;
};

/**
 * The I2–I4 pages the task names, in its order, plus the data and privacy page the rail offers.
 *
 * Every one of them renders inside the same shell, so the drawer and its landmarks are proven on
 * each; a defect in the shared banner or landmark would otherwise be reported only once.
 *
 * The intake and review pages are deliberately not listed: they are I1 pages, the I1 journey spec
 * already proves them at this exact 375 by 667 viewport (including every control reachable and no
 * horizontal overflow), and restating that here would duplicate a spec this one must not weaken.
 * Adding them would also mean stubbing two more untouched read families for no new proof.
 */
const ROUTES: readonly MobileRoute[] = [
  { path: "/app/journey/plan", name: "the plan page" },
  { path: "/app/journey/notebook", name: "the notebook and tutor page" },
  { path: "/app/journey/assessment", name: "the assessment page" },
  { path: "/app/journey/progress", name: "the progress page" },
  { path: "/app/journey/readiness", name: "the readiness page" },
  { path: "/app/journey/export", name: "the export page" },
  { path: "/app/settings/data", name: "the data and privacy page" },
];

/**
 * Wraps a payload in the success envelope every operation route answers with.
 * @param result Payload the route documents.
 * @returns The enveloped document.
 */
function envelope(result: unknown): unknown {
  return { schema_version: 1, status: "complete", result };
}

/**
 * Builds the failure envelope a route answers with.
 * @param code Documented error code.
 * @param message Reader-facing message the contract publishes.
 * @returns The enveloped failure document.
 */
function failure(code: string, message: string): unknown {
  return {
    schema_version: 1,
    status: "failed",
    result: {
      schema_version: 1,
      code,
      message,
      details: {},
      retryable: false,
    },
  };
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
 * Answers every request the I2–I4 pages make, at the HTTP boundary.
 *
 * The routing is one handler rather than a route per path because the pages read several nested
 * paths (the version, its activities, its progress, its readiness and its export) and a handler
 * that matched them individually would silently fall through to the Vite server — which answers
 * with the dev proxy's own error and makes a stubbed run look like a real one.
 * @param page The browser page under test.
 * @param errors Collector the handler records an unstubbed request in.
 * @param options Whether to answer the session read as signed in.
 * @returns Nothing; the routes are installed on the page.
 */
async function stubApi(
  page: Page,
  errors: string[],
  options: { readonly signedIn: boolean },
): Promise<void> {
  await page.route("**/api/v1/**", async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    const method = request.method();

    if (path === "/api/v1/meta") {
      await route.fulfill({ json: META });
      return;
    }
    if (path === "/api/v1/auth/session") {
      await route.fulfill(
        options.signedIn
          ? { json: envelope(SESSION) }
          : { status: 401, json: ANONYMOUS },
      );
      return;
    }
    if (path === "/api/v1/journeys" && method === "GET") {
      await route.fulfill({
        json: envelope({ schema_version: 1, journeys: [JOURNEY_SUMMARY] }),
      });
      return;
    }
    if (path === `/api/v1/journeys/${encodeURIComponent(JOURNEY_ID)}` && method === "GET") {
      await route.fulfill({
        json: envelope({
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
        }),
      });
      return;
    }
    if (path.endsWith("/plans") && method === "GET") {
      await route.fulfill({
        json: envelope({ schema_version: 1, plans: [PLAN_SUMMARY] }),
      });
      return;
    }
    if (path.endsWith(`/plans/${String(PLAN_VERSION)}`)) {
      await route.fulfill({
        json: envelope({
          schema_version: 1,
          plan: PLAN_SUMMARY,
          document: PLAN_DOCUMENT,
        }),
      });
      return;
    }
    if (path.endsWith(`/plans/${String(PLAN_VERSION)}/activities`)) {
      await route.fulfill({
        json: envelope({
          schema_version: 1,
          plan_id: PLAN_ID,
          plan_version: PLAN_VERSION,
          activities: [],
        }),
      });
      return;
    }
    if (path.endsWith("/progress")) {
      await route.fulfill({ json: envelope(PROGRESS_REPORT) });
      return;
    }
    if (path.endsWith("/inputs") && method === "GET") {
      // The data page's journey danger zone reads the journey's own metadata-only source list to
      // learn each source's version; an empty list is the honest answer for this fixture journey.
      await route.fulfill({
        json: envelope({ schema_version: 1, inputs: [] }),
      });
      return;
    }
    if (path.endsWith("/readiness")) {
      await route.fulfill({ json: envelope(READINESS_REPORT) });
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
    if (path.endsWith("/export") && method === "POST") {
      await route.fulfill({ json: envelope(EXPORT_RESULT) });
      return;
    }
    if (path.endsWith("/export") && method === "GET") {
      await route.fulfill({
        contentType: "text/markdown; charset=utf-8",
        body: PLAN_MARKDOWN,
      });
      return;
    }
    // A page that asks for something this suite did not foresee is recorded rather than answered
    // with a convincing document, so a new read cannot quietly be proven by a placeholder.
    errors.push(`unstubbed request: ${method} ${path}`);
    await route.fulfill({
      status: 404,
      json: failure("NOT_FOUND", "No record with that identifier is visible."),
    });
  });
}

/** One control that measured under the minimum target, with the numbers a fix needs. */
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

/** What one route measured at one viewport. */
type LayoutReport = {
  /** The document's own scroll width, which must not exceed its client width. */
  readonly scrollWidth: number;
  /** The document's client width, the bound the scroll width is compared with. */
  readonly clientWidth: number;
  /** Every visible control smaller than the minimum with no equivalent label target. */
  readonly small: readonly SmallControl[];
  /** Every visible control that reaches outside the viewport horizontally. */
  readonly outside: readonly string[];
};

/**
 * Measures one rendered route inside the browser.
 *
 * The measurement is deliberately explicit about what counts as a target. A control whose own box is
 * smaller than 44 px passes only when a label or wrapper it belongs to is at least that large and
 * activates the same control, which is how a native radio or checkbox legitimately reaches 44 px.
 * An enlarged invisible overlay is not accepted, because the report compares the visible boxes
 * rather than a hit-test area.
 * @returns The document width, the undersized controls and the controls outside the viewport.
 */
async function measureLayout(page: Page): Promise<LayoutReport> {
  return page.evaluate((minimum: number) => {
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
    const documentElement = document.documentElement;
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
    for (const element of document.querySelectorAll(selector)) {
      if (!(element instanceof HTMLElement)) {
        continue;
      }
      const rect = element.getBoundingClientRect();
      const style = getComputedStyle(element);
      // A hidden control has no target to measure; a scroll container is not a control here.
      if (style.visibility === "hidden" || rect.width === 0 || rect.height === 0) {
        continue;
      }
      if (rect.right < -1 || rect.left > window.innerWidth + 1) {
        continue;
      }
      const label = (element.getAttribute("aria-label") ?? element.textContent ?? "")
        .trim()
        .replace(/\s+/gu, " ")
        .slice(0, 40);
      const name = `${element.tagName.toLowerCase()}[${element.getAttribute("type") ?? ""}] "${label}"`;

      // A native control may be sized by the label that names it, which activates the same input.
      const htmlFor =
        element instanceof HTMLInputElement ? element.labels?.[0] ?? null : element.closest("label");
      const targetRect = htmlFor === null ? null : htmlFor.getBoundingClientRect();

      const ownWidthOk = rect.width >= minimum;
      const ownHeightOk = rect.height >= minimum;
      const labelWidthOk = targetRect !== null && targetRect.width >= minimum;
      const labelHeightOk = targetRect !== null && targetRect.height >= minimum;
      const widthOk = ownWidthOk || labelWidthOk;
      const heightOk = ownHeightOk || labelHeightOk;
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
      small,
      outside,
    };
  }, MIN_TARGET_PX);
}

/**
 * Installs the console gate a test asserts against.
 * @param page The browser page under test.
 * @param errors Collector every disallowed console line is recorded in.
 * @returns Nothing; the listeners are installed on the page.
 */
function gateConsole(page: Page, errors: string[]): void {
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
    // An aborted request is a cancelled read, which the pages do on purpose when they unmount.
    if (!reason.includes("NS_BINDING_ABORTED") && !reason.includes("ERR_ABORTED")) {
      errors.push(`request failed: ${request.url()} (${reason})`);
    }
  });
}

/**
 * Problems collected for the test page currently under way.
 *
 * The collector is module state reset per test, which is safe because Playwright runs one test at a
 * time in a worker; the stubs and the gate are installed in `beforeEach` rather than through an
 * opt-in fixture, because a fixture only runs when a test destructures it and a mobile test that
 * forgot it would read whatever answers port 5173 — the owner's own running server and database —
 * and prove a layout against a process this worktree does not control.
 */
let problems: string[] = [];

/**
 * The suite's test function.
 *
 * A local alias rather than the imported `test`, so this file has one place to change if the
 * stubbing strategy ever needs a fixture again; the shell and journey specs use the same shape.
 */
const test = base;

test.beforeEach(async ({ page }) => {
  problems = [];
  gateConsole(page, problems);
  await stubApi(page, problems, { signedIn: true });
});

test.afterEach(() => {
  expect(problems, `disallowed console output: ${problems.join(" ; ")}`).toEqual([]);
});

test.use({ viewport: MOBILE_VIEWPORT });

/**
 * Opens one route and waits until the page has stopped changing shape.
 *
 * Waiting on the heading alone is not enough: the heading renders before the reads below it, so a
 * measurement could run against a page whose table has not arrived and pass for the wrong reason. A
 * pending read is not announced by one uniform landmark in this shell — `role="status"` is also used
 * for settled notices — so the wait is the property the measurement depends on: the document's own
 * scroll width must be the same across two consecutive frames before it is measured.
 * @param page The browser page under test.
 * @param route The route to open.
 * @returns The route's own top-level heading.
 */
async function openRoute(page: Page, route: MobileRoute) {
  await page.goto(route.path);
  const heading = page.getByRole("heading", { level: 1 });
  await expect(heading).toBeVisible();
  // Two identical consecutive measurements mean no read is still adding content to the document.
  // A page that never settles fails here rather than being measured mid-render.
  await expect
    .poll(
      async () => {
        const first = await widthOf(page);
        await page.evaluate(
          () => new Promise<void>((resolve) => {
            requestAnimationFrame(() => {
              requestAnimationFrame(() => {
                resolve();
              });
            });
          }),
        );
        return first === (await widthOf(page));
      },
      { timeout: 10_000 },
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

test.describe("the I2–I4 pages at a 375 px viewport", () => {
  for (const route of ROUTES) {
    test(`${route.name} does not scroll horizontally and keeps every control reachable and tappable`, async ({
      page,
    }) => {
      // Arrange and act
      await openRoute(page, route);
      const report = await measureLayout(page);

      // Assert: the document itself never scrolls sideways, so no control is pushed out of reach.
      expect(
        report.scrollWidth,
        `${route.path} scrolled horizontally: ${String(report.scrollWidth)} > ${String(report.clientWidth)}`,
      ).toBeLessThanOrEqual(report.clientWidth);

      // Assert: no visible control is left of the viewport or past its right edge.
      expect(report.outside, `${route.path} placed a control outside the viewport`).toEqual([]);

      // Assert: every visible control offers at least a 44 by 44 target, itself or through its label.
      expect(
        report.small,
        `${route.path} has controls under ${String(MIN_TARGET_PX)} by ${String(MIN_TARGET_PX)}`,
      ).toEqual([]);
    });

    test(`${route.name} has no axe violation at any impact level`, async ({ page }) => {
      // Arrange and act
      await openRoute(page, route);

      // Assert: the full default rule set, at every impact level, so a moderate finding fails too.
      const results = await new AxeBuilder({ page }).analyze();
      const found = results.violations.map((violation) => ({
        id: violation.id,
        impact: violation.impact ?? "unknown",
        nodes: violation.nodes.map((node) => node.target.join(" ")),
      }));
      expect(found, `${route.path} has axe violations`).toEqual([]);
    });
  }
});

test("the viewport meta tag leaves zoom enabled", async ({ page }) => {
  // Arrange and act
  await openRoute(page, ROUTES[0] ?? { path: "/app/journey/plan", name: "the plan page" });
  const content = await page.locator('meta[name="viewport"]').getAttribute("content");

  // Assert: the tag exists and does not forbid scaling, which would fail 1.4.4 for every reader who
  // needs to zoom; `maximum-scale` and `user-scalable=no` are the two forms that do.
  expect(content, "the document has no viewport meta tag").not.toBeNull();
  expect(content ?? "").not.toMatch(/user-scalable\s*=\s*no/iu);
  expect(content ?? "").not.toMatch(/maximum-scale\s*=\s*1(?:\.0+)?\b/iu);
});

test.describe("reflow at 320 px and at a 200% zoom equivalent", () => {
  for (const viewport of [
    { label: "320 px", size: NARROW_VIEWPORT },
    { label: "200% zoom", size: ZOOMED_VIEWPORT },
  ]) {
    test(`every route reflows without horizontal scrolling at ${viewport.label}`, async ({
      page,
    }) => {
      // Arrange
      await page.setViewportSize(viewport.size);

      for (const route of ROUTES) {
        // Act: open the route and let axe and the measurement see a settled page.
        await openRoute(page, route);
        const report = await measureLayout(page);

        // Assert: the requirement is reflow, so the document width is the assertion here; axe is
        // run so an audit finding at this width fails with the route name already in hand.
        expect(
          report.scrollWidth,
          `${route.path} scrolled horizontally at ${viewport.label}: ${String(report.scrollWidth)} > ${String(report.clientWidth)}`,
        ).toBeLessThanOrEqual(report.clientWidth);
        expect(
          report.outside,
          `${route.path} placed a control outside the viewport at ${viewport.label}`,
        ).toEqual([]);
        const results = await new AxeBuilder({ page }).analyze();
        expect(
          results.violations.map((violation) => `${violation.id}(${violation.impact ?? "unknown"})`),
          `${route.path} has axe violations at ${viewport.label}`,
        ).toEqual([]);
      }
    });
  }
});

test.describe("the drawer is operable with a keyboard alone", () => {
  test("opens from one control, moves focus in, closes on Escape and returns focus", async ({
    page,
  }) => {
    // Arrange: the rail is a drawer at this width, and the opener is the one control that opens it.
    await openRoute(page, ROUTES[0] ?? { path: "/app/journey/plan", name: "the plan page" });
    const navigation = page.getByRole("navigation", { name: NAV_NAME });
    const opener = navigation.getByRole("button", { name: OPENER_NAME });
    await expect(opener).toBeVisible();
    await expect(opener).toHaveAttribute("aria-expanded", "false");

    // Assert: the panel is out of the document while closed, so its links are not tab stops first.
    const panel = navigation.getByRole("group", { name: /main menu/iu });
    await expect(panel).toBeHidden();

    // Act: reach the opener with the keyboard and open the drawer with the keyboard.
    await opener.focus();
    await expect(opener).toBeFocused();
    await page.keyboard.press("Enter");

    // Assert: the state is announced on the control and the panel is now rendered.
    await expect(opener).toHaveAttribute("aria-expanded", "true");
    await expect(panel).toBeVisible();

    // Assert: focus moved into the panel, onto its first control, without a pointer.
    const close = panel.getByRole("button", { name: CLOSE_NAME });
    await expect(close).toBeFocused();

    // Assert: the destination the reader is on is still marked, so the drawer says where they are.
    // The assertion names the entry for this route instead of counting markers, because the rail also
    // marks the `/journey` prefix on every journey page: that is the shell's pre-existing behaviour on
    // a wide viewport too, and this change is not allowed to alter the rail. Reporting it instead of
    // silently accepting it is the point of naming the entry here.
    const current = navigation.getByRole("link", { name: "Plan", exact: true });
    await expect(current).toHaveAttribute("aria-current", "page");
    await expect(current).toBeVisible();

    // Act: Escape closes it.
    await page.keyboard.press("Escape");

    // Assert: the panel left the document and focus returned to the opener, not the document body.
    await expect(panel).toBeHidden();
    await expect(opener).toHaveAttribute("aria-expanded", "false");
    await expect(opener).toBeFocused();
  });

  test("closes from its own close control and returns focus to the opener", async ({ page }) => {
    // Arrange
    await openRoute(page, ROUTES[0] ?? { path: "/app/journey/plan", name: "the plan page" });
    const navigation = page.getByRole("navigation", { name: NAV_NAME });
    const opener = navigation.getByRole("button", { name: OPENER_NAME });
    await opener.focus();
    await page.keyboard.press("Enter");
    const panel = navigation.getByRole("group", { name: /main menu/iu });
    await expect(panel).toBeVisible();

    // Act: activate the close control with the keyboard.
    await page.keyboard.press("Enter");

    // Assert
    await expect(panel).toBeHidden();
    await expect(opener).toBeFocused();
  });

  test("reaches a destination with the keyboard and does not trap focus in the panel", async ({
    page,
  }) => {
    // Arrange
    await openRoute(page, ROUTES[0] ?? { path: "/app/journey/plan", name: "the plan page" });
    const navigation = page.getByRole("navigation", { name: NAV_NAME });
    await navigation.getByRole("button", { name: OPENER_NAME }).focus();
    await page.keyboard.press("Enter");
    const panel = navigation.getByRole("group", { name: /main menu/iu });
    await expect(panel).toBeVisible();

    // Act and assert: Tab walks forward through the panel's own entries.
    await page.keyboard.press("Tab");
    const insidePanel = await page.evaluate(
      () => document.activeElement?.closest("[role='group']") !== null,
    );
    expect(insidePanel, "Tab left the panel before walking its entries").toBe(true);

    // Act: keep tabbing; the panel is a disclosure, so focus must eventually leave it rather than
    // cycling inside it. The bound is a trap assertion, not a timing workaround.
    let escaped = false;
    for (let presses = 0; presses < 40; presses += 1) {
      await page.keyboard.press("Tab");
      const stillInside = await page.evaluate(
        () => document.activeElement?.closest("[role='group']") !== null,
      );
      if (!stillInside) {
        escaped = true;
        break;
      }
    }

    // Assert: focus left the panel, so no keyboard user is stranded inside the drawer.
    expect(escaped, "focus never left the drawer, which would trap a keyboard user").toBe(true);
  });

  test("the drawer is not rendered above the breakpoint and the rail is unchanged", async ({
    page,
  }) => {
    // Arrange: a desktop viewport, where the rail is the list it has always been.
    await page.setViewportSize({ width: 1280, height: 800 });
    await openRoute(page, ROUTES[0] ?? { path: "/app/journey/plan", name: "the plan page" });
    const navigation = page.getByRole("navigation", { name: NAV_NAME });

    // Assert: no drawer control exists at this width, and every destination is a visible link.
    await expect(navigation.getByRole("button", { name: OPENER_NAME })).toHaveCount(0);
    await expect(navigation.getByRole("listitem").first()).toBeVisible();
    await expect(
      navigation.getByRole("link", { name: "Progress", exact: true }),
    ).toBeVisible();

    // Assert: the rail is a column beside the content, not a stacked block above it.
    const columns = await navigation.evaluate(
      (element) => getComputedStyle(element.parentElement ?? element).gridTemplateColumns,
    );
    expect(columns.split(" ").length).toBeGreaterThan(1);
  });
});
