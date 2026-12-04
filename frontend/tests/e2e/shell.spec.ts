import AxeBuilder from "@axe-core/playwright";
import { expect, test as base } from "@playwright/test";
import type { Page } from "@playwright/test";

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
};

/**
 * The routes the accessibility gate covers.
 *
 * Every page the shell serves is audited, because the layout renders around each one and a defect
 * in the shared landmarks would otherwise be reported only once.
 */
const AUDITED_ROUTES: readonly AuditedRoute[] = [
  { path: "/", name: "the start page" },
  { path: "/contracts", name: "the contracts preview" },
  { path: "/settings/data", name: "the data and privacy page" },
];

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
    if (message.type() === "error") {
      gate.errors.push(`console: ${message.text()}`);
    }
  });
  page.on("pageerror", (error) => {
    gate.errors.push(`page error: ${error.message}`);
  });
  await page.route("**/api/v1/meta", (route) => route.fulfill({ json: STUB_META }));
  await page.route("**/api/v1/dev/fixtures", (route) => route.fulfill({ json: STUB_FIXTURES }));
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

test("the start page renders its heading, landmarks and honest foundation copy", async ({
  page,
}) => {
  // Act
  await page.goto("/");

  // Assert
  await expect(
    page.getByRole("heading", { level: 1, name: "Roleward foundation build" }),
  ).toBeVisible();
  await expect(page.getByRole("banner")).toBeVisible();
  await expect(page.getByRole("navigation", { name: "Main" })).toBeVisible();
  await expect(page.getByRole("main")).toContainText("no analysis yet");
  await expect(page.getByRole("heading", { level: 1 })).toHaveCount(1);
  // The badges show what the metadata route reports, not a value invented in the browser.
  await expect(page.getByText("fixture", { exact: true })).toBeVisible();
  await expect(page.getByText("dev", { exact: true })).toBeVisible();
});

test("the contracts preview shows fixture metadata through the typed client", async ({ page }) => {
  // Act
  await page.goto("/contracts");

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

test("keyboard-only navigation reaches the contracts preview", async ({ page }) => {
  // Arrange
  await page.goto("/");
  const contractsLink = page.getByRole("link", { name: "Contracts preview" });

  // Act: skip link, then the start link, then the contracts link.
  await page.keyboard.press("Tab");
  await page.keyboard.press("Tab");
  await page.keyboard.press("Tab");

  // Assert
  await expect(contractsLink).toBeFocused();

  // Act
  await page.keyboard.press("Enter");

  // Assert
  await expect(page.getByRole("heading", { level: 1, name: "Contracts preview" })).toBeVisible();
  await expect(page).toHaveURL(/\/contracts$/);
});

test("keyboard-only navigation reaches the data and privacy page", async ({ page }) => {
  // Arrange
  await page.goto("/");
  const dataLink = page.getByRole("link", { name: "Data and privacy" });

  // Act: skip link, start, contracts preview, then the data link.
  await page.keyboard.press("Tab");
  await page.keyboard.press("Tab");
  await page.keyboard.press("Tab");
  await page.keyboard.press("Tab");

  // Assert
  await expect(dataLink).toBeFocused();

  // Act
  await page.keyboard.press("Enter");

  // Assert
  await expect(page.getByRole("heading", { level: 1, name: "Data and privacy" })).toBeVisible();
  await expect(page).toHaveURL(/\/settings\/data$/);
});

test("the data and privacy page states its disclosures and offers no deletion control", async ({
  page,
}) => {
  // Act
  await page.goto("/settings/data");

  // Assert
  await expect(page.getByRole("heading", { level: 1, name: "Data and privacy" })).toBeVisible();
  await expect(page.getByRole("heading", { level: 2 })).toHaveCount(5);
  await expect(page.getByRole("link", { name: "Data and privacy" })).toHaveAttribute(
    "aria-current",
    "page",
  );
  await expect(page.getByText(/no purge job exists yet/i)).toBeVisible();
  await expect(page.getByText(/export is not available/i)).toBeVisible();
  await expect(page.getByText(/one active journey/i)).toBeVisible();
  await expect(page.getByRole("button")).toHaveCount(0);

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

test("an unknown address renders the not-found page inside the shell", async ({ page }) => {
  // Act
  await page.goto("/not-a-route");

  // Assert
  await expect(page.getByRole("heading", { level: 1, name: "Page not found" })).toBeVisible();
  await expect(page.getByRole("link", { name: "Go to the start page" })).toBeVisible();
  await expect(page.getByRole("banner")).toBeVisible();
  await expect(page.getByRole("main")).toBeVisible();
});

for (const route of AUDITED_ROUTES) {
  test(`${route.name} has no critical or serious axe violations`, async ({ page }) => {
    // Arrange: the route is rendered and its heading has settled before the audit runs.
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
