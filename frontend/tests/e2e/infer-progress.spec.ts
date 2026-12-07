import AxeBuilder from "@axe-core/playwright";
import { expect, test as base } from "@playwright/test";
import type { Locator, Page } from "@playwright/test";
import { JOURNEY_ID } from "./fixtures/i5-journey";
import {
  CANDIDATE_CHILD_RUN_ID,
  FOREIGN_JOB_INPUTS,
  FOREIGN_REVIEW_INPUTS,
  GAP_RATIONALE,
  GAPS_CHILD_RUN_ID,
  JOB_CHILD_RUN_ID,
  JOB_OPERATION_ID,
  REQUIREMENT_TEXT,
  RETRY_OPERATION_ID,
  REVIEW_OPERATION_ID,
  createAnalysisFixture,
  installAnalysisRoutes,
  jobOperation,
  reviewOperation,
  runningJobOperation,
  stage,
} from "./fixtures/analysis-operations";
import type { AnalysisFixture } from "./fixtures/analysis-operations";

/**
 * Goal and Analysis Review under a paused server: the browser evidence for durable analysis progress
 * (checklist INF-B06).
 *
 * **What this file proves that the screen tests cannot.** The unit and route tests prove the
 * reducers, the client's own rules and the two screens in isolation. None of them exercises the real
 * same-origin path a learner takes: a start, a held poll, a reload, a second activation, a refused
 * status read, an operation pinned to somebody else's selection, an explicit retry and the keyboard
 * and reduced-motion contract. This suite drives both screens against `fixtures/analysis-operations`,
 * which answers the four additive routes and the legacy detail routes with generated-contract
 * documents over the shared I5 journey table. No backend, database, provider or port 8000 is used.
 *
 * **Every assertion names the layer it rests on.**
 *
 * - `browser UI` — the rendered page, its accessible names, its focus and the completion of a
 *   request the page made. Proves what a reader met in Chromium, and nothing about a server.
 * - `stub server` — a document the fixture answered, or the request log it kept. Proves the request
 *   the browser sent and the document it read; never persistence, authorization or a model run.
 *
 * **Held routes, not sleeps.** A test never waits on a timer to observe an unfinished operation. It
 * holds one route with the fixture, asserts the screen, then releases that route with the document it
 * chose. The only waiting is Playwright's own `expect.poll` and locator retry, which observe the
 * requests the browser really sent.
 *
 * **No claim beyond the fixture.** A passing leg is not a live model run, a measure of provider
 * latency, an authorization proof or a CP-INFER signoff. Every identifier, version and text here is
 * synthetic.
 */

/* ------------------------------------------------------------------------------------------------
 * §1 The scenario's fixed facts.
 * ---------------------------------------------------------------------------------------------- */

/** The phone viewport the progress and layout claims are written for. */
const PHONE = { label: "375x812", width: 375, height: 812 } as const;

/** The desktop viewport the progress and layout claims are written for. */
const DESKTOP = { label: "1280x800", width: 1280, height: 800 } as const;

/** Address of the goal surface the advert analysis is started from. */
const GOAL_PATH = "/app/journey/goal";

/** Address of the review surface the three-stage operation is started from. */
const REVIEW_PATH = "/app/journey/review";

/** The stage sentence the advert screen announces while its stage waits for the model. */
const ADVERT_MODEL_SENTENCE = "The advert is waiting for the model.";

/** The stage sentence the advert screen announces while its stage loads its pins. */
const ADVERT_LOADING_SENTENCE = "The advert is loading its pinned inputs.";

/** The sentence the advert screen announces once its operation completed. */
const ADVERT_FINISHED_SENTENCE = "The advert analysis has finished.";

/** The stage sentence the review screen announces while the experience stage waits for the model. */
const EXPERIENCE_MODEL_SENTENCE = "Your experience is waiting for the model.";

/** The sentence the review screen announces once its operation completed. */
const REVIEW_FINISHED_SENTENCE = "The review has finished.";

/** The row the review renders for a gap stage that has not started, which is never completion. */
const GAP_PENDING_ROW = "The gap analysis has not started";

/** The row the review renders for a candidate stage the server refused. */
const EXPERIENCE_FAILED_SENTENCE = "Your experience failed.";

/** The sentence a review that was never started shows before any operation exists. */
const REVIEW_IDLE_SENTENCE = "No analysis has been started.";

/** The label of the control that starts the review. */
const START_REVIEW_LABEL = "Start the analyses";

/** The label of the control that starts the advert analysis. */
const ANALYSE_ADVERT_LABEL = "Analyse this advert";

/** The label of the control that starts the advert save, which the flow needs once. */
const SAVE_ADVERT_LABEL = "Save the advert to this journey";

/** Where the progress region is found on both screens: one labelled section, no second place. */
const PROGRESS_REGION = { role: "region", name: "Analysis progress" } as const;

/** The child run a review's advert stage commits through, as the detail route addresses it. */
const JOB_REQUIREMENTS_PATH = `/api/v1/journeys/${JOURNEY_ID}/analyses/${JOB_CHILD_RUN_ID}/requirements`;

/* ------------------------------------------------------------------------------------------------
 * §2 The console and answered-status gate, which no test may opt out of.
 * ---------------------------------------------------------------------------------------------- */

/** How Chromium prints one failed resource, as the gate parses it. */
const RESOURCE_FAILURE_PATTERN =
  /^Failed to load resource: the server responded with a status of (\d{3}) \((.+)\)$/;

/** One status-and-path pair a test provokes on purpose and therefore tolerates. */
type ToleratedRefusal = {
  /** Status the answer carried, as the browser prints it. */
  readonly status: string;
  /** Path the answer was for, matched against the request's own pathname. */
  readonly path: RegExp;
};

/**
 * Refusals this suite provokes on every run.
 *
 * The collection read answers the contract's own scoped `404` when the journey holds no operation of
 * that kind, and the two screens read it on mount to decide whether to reattach. Tolerating that one
 * path and status is not a hole in the gate: a `404` for an operation's own status read or for a
 * detail read is still a defect.
 */
const STANDING_TOLERANCE: readonly ToleratedRefusal[] = [
  { status: "404", path: /\/analysis-operations$/u },
];

/** Console and page-error text observed during one test, with its provocations. */
type ConsoleGate = {
  /** Every console error and uncaught page error the browser reported. */
  readonly errors: string[];
  /** The refusals this test provoked; seeded with the standing tolerance and nothing else. */
  readonly tolerated: ToleratedRefusal[];
};

/** One request an answered-status rule can read, from either table. */
type AnsweredRequest = {
  /** Upper-case HTTP method. */
  readonly method: string;
  /** Decoded path below the API origin. */
  readonly path: string;
  /** Status the table answered with. */
  readonly status: number;
};

/** Everything one run must find empty before it may be called clean. */
type RunDefects = {
  /** Answered 4xx/5xx statuses the flow did not deliberately provoke, as `status METHOD path`. */
  readonly refused: readonly string[];
  /** Requests no branch of either fixture table described. */
  readonly unanswered: readonly string[];
  /** Console errors and uncaught page errors the browser reported. */
  readonly reported: readonly string[];
};

/**
 * Reports whether one console message is an answer this run expects rather than a defect.
 * @param text Message text the browser reported.
 * @param url Location the message points at, or an empty string when it names none.
 * @param tolerated The refusals this test provoked.
 * @returns True when the message matches one tolerated status-and-path pair.
 */
function isToleratedRefusal(
  text: string,
  url: string,
  tolerated: readonly ToleratedRefusal[],
): boolean {
  const match = RESOURCE_FAILURE_PATTERN.exec(text);
  if (match === null || url === "") {
    return false;
  }
  const path = new URL(url).pathname;
  const status = match[1];
  return tolerated.some((entry) => status === entry.status && entry.path.test(path));
}

/**
 * Reports whether one answered status and path is one this run tolerates.
 * @param status Status the table answered with.
 * @param path Path the table answered.
 * @param tolerated The refusals this test provoked.
 * @returns True when the pair matches one tolerated entry.
 */
function isToleratedStatus(
  status: number,
  path: string,
  tolerated: readonly ToleratedRefusal[],
): boolean {
  return tolerated.some((entry) => String(status) === entry.status && entry.path.test(path));
}

/**
 * Builds the defect list of one finished run from the gate and both fixture tables' records.
 *
 * An answered refusal is a second source rather than a duplicate: a status the browser does not log
 * would pass a console-only gate, and a page that silently consumed it would still be wrong.
 * @param gate The console messages the page reported and the refusals it provoked.
 * @param operations The analysis fixture state the run drove.
 * @returns The three lists, each empty for a clean run.
 */
function defectsOf(gate: ConsoleGate, operations: AnalysisFixture): RunDefects {
  const answered: readonly AnsweredRequest[] = [
    ...operations.answered,
    ...operations.journey.answered,
  ];
  return {
    refused: answered
      .filter(
        (entry) =>
          entry.status >= 400 && !isToleratedStatus(entry.status, entry.path, gate.tolerated),
      )
      .map((entry) => `${String(entry.status)} ${entry.method} ${entry.path}`),
    unanswered: [...operations.journey.unexpected],
    reported: [...gate.errors],
  };
}

/**
 * Attaches the console gate and both fixture tables before a test's page is used.
 *
 * The gate is automatic, so no test can opt out of the clean-console rule, the answered-status rule
 * or the requirement that every request was described by a table. A test that provokes a documented
 * refusal adds it to `gate.tolerated` and nowhere else.
 * @param page The browser page under test.
 * @param gate Mutable message list and tolerance list, asserted when the test finishes.
 * @param operations The analysis fixture this test drives.
 * @param runTest Playwright's fixture callback that runs the test body.
 */
async function preparePage(
  page: Page,
  gate: ConsoleGate,
  operations: AnalysisFixture,
  runTest: (value: ConsoleGate) => Promise<void>,
): Promise<void> {
  page.on("console", (message) => {
    if (message.type() !== "error") {
      return;
    }
    const location = message.location().url;
    if (isToleratedRefusal(message.text(), location, gate.tolerated)) {
      return;
    }
    gate.errors.push(`console: ${message.text()} (${location})`);
  });
  page.on("pageerror", (error) => {
    gate.errors.push(`page error: ${error.message}`);
  });
  await installAnalysisRoutes(page, operations);
  await runTest(gate);
  expect(defectsOf(gate, operations), "this run reported a defect the gate forbids").toEqual({
    refused: [],
    unanswered: [],
    reported: [],
  });
}

/** The extended fixture whose every page is console-gated and answered by the two tables. */
const test = base.extend<{ consoleGate: ConsoleGate; operations: AnalysisFixture }>({
  // Playwright passes no fixture this callback reads, so the factory stands on its own.
  // eslint-disable-next-line no-empty-pattern -- Playwright's fixture function takes no dependency
  operations: async ({}, use) => {
    // eslint-disable-next-line react-hooks/rules-of-hooks -- Playwright's fixture callback
    await use(createAnalysisFixture());
  },
  consoleGate: [
    async ({ page, operations }, use) => {
      await preparePage(
        page,
        { errors: [], tolerated: [...STANDING_TOLERANCE] },
        operations,
        use,
      );
    },
    { auto: true },
  ],
});

/* ------------------------------------------------------------------------------------------------
 * §3 Reading and driving the two screens.
 * ---------------------------------------------------------------------------------------------- */

/**
 * Opens the intake disclosure that holds the advert form.
 *
 * Both surfaces fold the intake into a closed disclosure, so a test opens it exactly as a reader
 * does rather than by reaching into the DOM. A disclosure that is already open is left alone.
 * @param page The browser page under test.
 * @returns The intake region, already asserted visible.
 */
async function openIntake(page: Page): Promise<Locator> {
  const intake = page.getByRole("region", { name: "Your advert and experience" });
  await expect(intake).toBeVisible();
  const disclosure = intake.locator("details").first();
  const open = await disclosure.evaluate((element) => (element as HTMLDetailsElement).open);
  if (!open) {
    await intake.locator("summary").click();
  }
  await expect(intake.getByLabel("Job advert text")).toBeVisible();
  return intake;
}

/**
 * Opens the goal surface and its intake disclosure.
 * @param page The browser page under test.
 * @returns The intake region.
 */
async function openGoal(page: Page): Promise<Locator> {
  await page.goto(GOAL_PATH);
  await expect(page.getByRole("heading", { level: 1, name: "Goal and gap" })).toBeVisible();
  return openIntake(page);
}

/**
 * Saves the synthetic advert through the journey's own intake route.
 * @param intake The intake region.
 * @returns The analyse control, already enabled by the save.
 */
async function saveAdvert(intake: Locator): Promise<Locator> {
  await intake.getByLabel("Job advert text").fill("Synthetic advert for one practice role.");
  await intake.getByRole("button", { name: SAVE_ADVERT_LABEL }).click();
  const analyse = intake.getByRole("button", { name: ANALYSE_ADVERT_LABEL });
  await expect(analyse).toBeEnabled();
  return analyse;
}

/**
 * Opens the review surface and waits until both saved inputs are selectable.
 *
 * The returned locator is the idle start label. A page that reattached to an operation names its
 * control differently, so a caller that only reads progress ignores the return value, and a caller
 * that activates it asserts the idle control is enabled first.
 * @param page The browser page under test.
 * @returns The idle start control.
 */
async function openReview(page: Page): Promise<Locator> {
  await page.goto(REVIEW_PATH);
  await expect(page.getByRole("heading", { level: 1, name: "Review the analysis" })).toBeVisible();
  await expect(
    page.getByRole("heading", { level: 2, name: "Inputs for this analysis" }),
  ).toBeVisible();
  return page.getByRole("button", { name: START_REVIEW_LABEL });
}

/**
 * Waits until at least one more status read than the given count has arrived.
 *
 * A request arrives before its answer: the fixture records it while the route is held, so this is a
 * fact about what the browser sent, not about what the page rendered.
 * @param operations The analysis fixture state.
 * @param count The number of status reads the run must reach.
 * @param timeout How long to wait, in milliseconds.
 */
async function expectStatusReads(
  operations: AnalysisFixture,
  count: number,
  timeout = 15_000,
): Promise<void> {
  await expect
    .poll(() => operations.statusReads.length, { timeout })
    .toBeGreaterThanOrEqual(count);
}

/**
 * Presses Tab until one control has focus, failing when it is unreachable.
 *
 * The bound is a reachability assertion, not a timing workaround: a control outside the shell's own
 * focus order is a keyboard defect, and a fixed number of presses would hide it.
 * @param page The browser page under test.
 * @param target Control that must receive focus.
 */
async function tabTo(page: Page, target: Locator): Promise<void> {
  for (let presses = 0; presses < 80; presses += 1) {
    if (await target.evaluate((element) => element === document.activeElement)) {
      return;
    }
    await page.keyboard.press("Tab");
  }
  throw new Error(`the control ${target.toString()} was not reachable with the Tab key`);
}

/** The visible focus facts one control reports. */
type FocusFacts = {
  /** Whether the browser reports `:focus-visible` for the control. */
  readonly focusVisible: boolean;
  /** Computed outline style, which a visible ring needs to be solid. */
  readonly outlineStyle: string;
  /** Computed outline width in CSS pixels. */
  readonly outlineWidth: number;
};

/**
 * Asserts one control has keyboard focus and a visible focus ring.
 * @param control The control to read.
 * @param state Name of the state being checked, used in the failure message.
 */
async function expectVisibleFocus(control: Locator, state: string): Promise<void> {
  await expect(control).toBeFocused();
  const facts = await control.evaluate((element): FocusFacts => {
    const style = getComputedStyle(element);
    return {
      focusVisible: element.matches(":focus-visible"),
      outlineStyle: style.outlineStyle,
      outlineWidth: Number.parseFloat(style.outlineWidth),
    };
  });
  expect(facts.focusVisible, `${state} focused without a keyboard focus state`).toBe(true);
  expect(facts.outlineStyle, `${state} has no solid focus ring`).toBe("solid");
  expect(facts.outlineWidth, `${state} has no measurable focus ring`).toBeGreaterThanOrEqual(2);
}

/**
 * Starts recording the milestone sentences the progress region announces.
 *
 * The recorder observes the document and remembers every distinct sentence the region's polite live
 * region holds. A repeat poll that derives the same sentence changes no text, so it is never
 * recorded twice; a changed stage is. That is what makes "announced once" an assertion about the
 * browser rather than about a component's internal state.
 * @param page The browser page under test.
 */
async function recordMilestones(page: Page): Promise<void> {
  await page.evaluate(() => {
    const recorded: string[] = [];
    let last = "";
    const observer = new MutationObserver(() => {
      const region = document.querySelector('section[aria-label="Analysis progress"]');
      const sentence = region?.querySelector('p[role="status"]')?.textContent?.trim() ?? "";
      if (sentence !== "" && sentence !== last) {
        last = sentence;
        recorded.push(sentence);
      }
    });
    observer.observe(document.body, { characterData: true, childList: true, subtree: true });
    (window as unknown as { __milestones: string[] }).__milestones = recorded;
  });
}

/**
 * Reads the milestone sentences recorded so far.
 * @param page The browser page under test.
 * @returns The sentences, in the order the live region changed.
 */
async function milestones(page: Page): Promise<readonly string[]> {
  return page.evaluate(
    () => (window as unknown as { __milestones?: string[] }).__milestones ?? [],
  );
}

/** What the progress region measures at the viewport it was rendered at. */
type ProgressGeometry = {
  /** Whether the labelled region exists at all. */
  readonly found: boolean;
  /** The region's own scroll width. */
  readonly scrollWidth: number;
  /** The region's own client width. */
  readonly clientWidth: number;
  /** Distance from the viewport's left edge to the region's left edge. */
  readonly left: number;
  /** Distance from the viewport's left edge to the region's right edge. */
  readonly right: number;
  /** The viewport's inner width. */
  readonly viewport: number;
  /** The document's scroll width. */
  readonly documentScrollWidth: number;
  /** The document's client width. */
  readonly documentClientWidth: number;
};

/**
 * Asserts the progress region fits the width it was rendered at, with no sideways scroll.
 *
 * A long stage sentence and a long retry label are the two things that could widen the column, so the
 * claim is measured on the region itself and on the document that holds it.
 * @param page The browser page under test.
 * @param state Name of the state being measured, used in the report and the failure message.
 * @param viewport The width the assertion is written for.
 */
async function expectProgressFits(
  page: Page,
  state: string,
  viewport: { readonly label: string },
): Promise<void> {
  const geometry = await page.evaluate((): ProgressGeometry => {
    const region = document.querySelector('section[aria-label="Analysis progress"]');
    const rect = region?.getBoundingClientRect();
    return {
      found: region !== null,
      scrollWidth: region?.scrollWidth ?? 0,
      clientWidth: region?.clientWidth ?? 0,
      left: rect?.left ?? -1,
      right: rect?.right ?? Number.POSITIVE_INFINITY,
      viewport: window.innerWidth,
      documentScrollWidth: document.documentElement.scrollWidth,
      documentClientWidth: document.documentElement.clientWidth,
    };
  });
  expect(geometry.found, `${state} rendered no labelled progress region`).toBe(true);
  expect(geometry.clientWidth, `${state} rendered an empty progress region`).toBeGreaterThan(0);
  expect(
    geometry.scrollWidth,
    `${state} scrolled sideways inside the progress region at ${viewport.label}`,
  ).toBeLessThanOrEqual(geometry.clientWidth);
  expect(
    geometry.left,
    `${state} placed the progress region left of the viewport`,
  ).toBeGreaterThanOrEqual(-1);
  expect(
    geometry.right,
    `${state} placed the progress region right of the ${viewport.label} viewport`,
  ).toBeLessThanOrEqual(geometry.viewport + 1);
  expect(
    geometry.documentScrollWidth,
    `${state} scrolled the document sideways at ${viewport.label}`,
  ).toBeLessThanOrEqual(geometry.documentClientWidth);
  test.info().annotations.push({
    type: "width",
    description:
      `${state} at ${viewport.label}: scrollWidth=${String(geometry.scrollWidth)}, ` +
      `clientWidth=${String(geometry.clientWidth)}`,
  });
}

/**
 * Asserts the page runs no transition or animation while the reduced-motion preference is on.
 *
 * The preference is re-read on every check rather than once at the start, so a navigation that reset
 * the emulation fails where it happened.
 * @param page The browser page under test.
 * @param state Name of the state being checked, used in the failure message.
 */
async function expectNoMotion(page: Page, state: string): Promise<void> {
  const moving = await page.evaluate(() => {
    const found: string[] = [];
    for (const element of document.querySelectorAll("body, body *")) {
      const style = getComputedStyle(element);
      const durations = [
        ...style.transitionDuration.split(","),
        ...style.animationDuration.split(","),
      ].map((value) => value.trim());
      const animated =
        style.animationName !== "none" &&
        style.animationDuration
          .split(",")
          .some((value) => value.trim() !== "" && value.trim() !== "0s");
      if (durations.some((value) => value !== "" && value !== "0s") || animated) {
        found.push(`${element.tagName.toLowerCase()} class=${element.className.slice(0, 40)}`);
      }
    }
    return found;
  });
  expect(moving, `${state} still animated under a reduced-motion preference`).toEqual([]);
  expect(
    await page.evaluate(() => matchMedia("(prefers-reduced-motion: reduce)").matches),
    `${state} did not receive the reduced-motion preference`,
  ).toBe(true);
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

/* ------------------------------------------------------------------------------------------------
 * §4 Scenario 1 on the goal: a recorded stage is announced before any advert result exists.
 * ---------------------------------------------------------------------------------------------- */

test("test_the_goal_announces_a_recorded_stage_before_its_advert_result_exists", async ({
  page,
  operations,
}) => {
  test.setTimeout(120_000);

  for (const viewport of [PHONE, DESKTOP]) {
    // Arrange: the start is answered immediately, the status route is held, and so is the committed
    // requirements read the completion will trigger.
    operations.latest = null;
    operations.startSummary = runningJobOperation();
    operations.summary = runningJobOperation();
    operations.holdStatus();
    operations.holdResults();
    await page.setViewportSize({ width: viewport.width, height: viewport.height });
    const startsBefore = operations.starts.length;
    const statusBefore = operations.statusReads.length;
    const resultsBefore = operations.resultReads.length;

    const intake = await openGoal(page);
    const analyse = await saveAdvert(intake);
    await recordMilestones(page);

    // Act: one pointer activation of the analyse control.
    await analyse.click();
    const progress = page.getByRole(PROGRESS_REGION.role, { name: PROGRESS_REGION.name });

    // browser UI: the recorded phase is named in words before any result text exists, and the
    // region is a labelled, indeterminate status rather than a bar or a percentage.
    await expect(progress.getByRole("status")).toHaveText(ADVERT_MODEL_SENTENCE);
    const analysedBlock = page.getByRole("heading", {
      level: 3,
      name: "What the advert requires",
    });
    await expect(analysedBlock).toHaveCount(0);
    await expect(progress.locator("progress, meter, output")).toHaveCount(0);
    await expect(progress).toHaveAttribute("aria-busy", "true");
    await expectProgressFits(page, "the advert progress before its result", viewport);

    // stub server: one start was sent and its poll is holding the first status read.
    await expect.poll(() => operations.starts.length - startsBefore).toBe(1);
    await expectStatusReads(operations, statusBefore + 1);

    // Act: a newer revision records the same phase, so the same sentence is derived again.
    operations.summary = jobOperation({
      state: "running",
      revision: 2,
      stage: stage("running", "requesting_model", JOB_OPERATION_ID),
    });
    operations.releaseStatus();
    operations.holdStatus();
    await expectStatusReads(operations, statusBefore + 2);

    // browser UI: the phase was announced exactly once, although the server republished it.
    const announced = (await milestones(page)).filter(
      (sentence) => sentence === ADVERT_MODEL_SENTENCE,
    );
    expect(announced, "the same phase was announced more than once").toHaveLength(1);

    // Act: the operation completes; its committed result read is still held.
    operations.summary = jobOperation({
      state: "complete",
      revision: 3,
      stage: stage("complete", "ready", JOB_CHILD_RUN_ID),
      resultRunId: JOB_CHILD_RUN_ID,
    });
    operations.releaseStatus();

    // browser UI: completion is named, and the requirement text is still absent because the result
    // has not been read.
    await expect(progress.getByRole("status")).toHaveText(ADVERT_FINISHED_SENTENCE);
    await expect(progress).toHaveAttribute("aria-busy", "false");
    await expect(analysedBlock).toHaveCount(0);

    // stub server: one requirements read, addressed by the result run the summary named, is held.
    await expect.poll(() => operations.resultReads.length - resultsBefore).toBe(1);
    expect(operations.resultReads.at(-1)?.path).toBe(JOB_REQUIREMENTS_PATH);

    // Act: the committed document is released.
    operations.releaseResults();

    // browser UI: the analysed block renders the committed requirement, which is the one fact that
    // turns completeness into a readable result.
    await expect(analysedBlock).toBeVisible();
    await expect(page.getByText(REQUIREMENT_TEXT, { exact: true })).toBeVisible();

    // stub server: every activation in this leg sent one start and no retry.
    expect(operations.starts.length - startsBefore, "one activation sent one start").toBe(1);
    expect(operations.retries.length, "no retry was sent without the learner asking").toBe(0);
    expect(operations.legacyCalls, "the durable path used a legacy route").toEqual([]);

    operations.releaseStatus();
    operations.releaseResults();
    operations.releaseStart();
  }
});

/* ------------------------------------------------------------------------------------------------
 * §5 Scenario 1 on the review: a recorded stage is announced before its committed result exists.
 * ---------------------------------------------------------------------------------------------- */

test("test_the_review_announces_a_recorded_stage_before_its_committed_result_exists", async ({
  page,
  operations,
}) => {
  test.setTimeout(120_000);

  for (const viewport of [PHONE, DESKTOP]) {
    operations.latest = null;
    operations.startSummary = reviewOperation({ state: "queued", revision: 1, stages: {} });
    operations.summary = reviewOperation({
      state: "running",
      revision: 2,
      stages: {
        job: stage("complete", "ready", JOB_CHILD_RUN_ID),
        candidate: stage("running", "requesting_model", CANDIDATE_CHILD_RUN_ID),
        gaps: stage("pending", null, null),
      },
    });
    operations.holdStatus();
    operations.holdResults();
    await page.setViewportSize({ width: viewport.width, height: viewport.height });
    const startsBefore = operations.starts.length;
    const statusBefore = operations.statusReads.length;
    const resultsBefore = operations.resultReads.length;

    const start = await openReview(page);
    await expect(start).toBeEnabled();
    await recordMilestones(page);

    // Act: one pointer activation of the review start.
    await start.click();
    const progress = page.getByRole(PROGRESS_REGION.role, { name: PROGRESS_REGION.name });

    // browser UI: the start's own queued summary is named before any stage exists, so the region is
    // never empty and no stage looks finished.
    await expect(progress.getByRole("status")).toHaveText("The review is queued.");
    await expect(progress).toContainText("is unknown: the server has not reported this stage");

    // stub server: one start was sent and its poll is holding the first status read.
    await expect.poll(() => operations.starts.length - startsBefore).toBe(1);
    await expectStatusReads(operations, statusBefore + 1);

    // Act: the first status answer records the three stages, and the committed advert read is held.
    operations.releaseStatus();
    operations.holdStatus();

    // browser UI: the running stage is named in words, the fixed three-stage order is listed, and no
    // result text exists yet. The advert stage's committed read is held, so its panel is filling.
    await expect(progress.getByRole("status")).toHaveText(EXPERIENCE_MODEL_SENTENCE);
    await expect(progress).toContainText("The advert has finished");
    await expect(progress).toContainText(GAP_PENDING_ROW);
    await expect(page.getByRole("heading", { level: 2, name: "Candidate mappings" })).toHaveCount(0);
    await expect(page.getByText(GAP_RATIONALE)).toHaveCount(0);
    await expectProgressFits(page, "the review progress before its result", viewport);

    // stub server: one held advert-requirements read, addressed by the child run the summary named.
    await expect.poll(() => operations.resultReads.length - resultsBefore).toBe(1);
    expect(operations.resultReads.at(-1)?.path).toBe(JOB_REQUIREMENTS_PATH);
    await expectStatusReads(operations, statusBefore + 2);

    // Act: a newer revision records the same phase, so the same sentence is derived again.
    operations.summary = reviewOperation({
      state: "running",
      revision: 3,
      stages: {
        job: stage("complete", "ready", JOB_CHILD_RUN_ID),
        candidate: stage("running", "requesting_model", CANDIDATE_CHILD_RUN_ID),
        gaps: stage("pending", null, null),
      },
    });
    operations.releaseStatus();
    operations.holdStatus();
    await expectStatusReads(operations, statusBefore + 3);

    // browser UI: the stage sentence was announced once for the whole stretch it was current.
    const announced = (await milestones(page)).filter(
      (sentence) => sentence === EXPERIENCE_MODEL_SENTENCE,
    );
    expect(announced, "the same phase was announced more than once").toHaveLength(1);

    // Act: the operation completes; both committed detail reads are still held.
    operations.summary = reviewOperation({
      state: "complete",
      revision: 4,
      stages: {
        job: stage("complete", "ready", JOB_CHILD_RUN_ID),
        candidate: stage("complete", "ready", CANDIDATE_CHILD_RUN_ID),
        gaps: stage("complete", "ready", GAPS_CHILD_RUN_ID),
      },
      resultRunId: GAPS_CHILD_RUN_ID,
    });
    operations.releaseStatus();

    // browser UI: completion is named and the committed text is still absent.
    await expect(progress.getByRole("status")).toHaveText(REVIEW_FINISHED_SENTENCE);
    await expect(page.getByText(GAP_RATIONALE)).toHaveCount(0);

    // stub server: the committed gap result was read through the existing detail route.
    await expect
      .poll(
        () =>
          operations.resultReads.filter((entry) => entry.path.endsWith(`/${GAPS_CHILD_RUN_ID}/gaps`))
            .length,
      )
      .toBeGreaterThanOrEqual(1);

    // Act: the committed documents are released.
    operations.releaseResults();

    // browser UI: both committed panels render what the analysis recorded.
    await expect(page.getByRole("heading", { level: 2, name: "Requirements" })).toBeVisible();
    await expect(page.getByRole("heading", { level: 3, name: REQUIREMENT_TEXT })).toBeVisible();
    await expect(page.getByRole("heading", { level: 2, name: "Candidate mappings" })).toBeVisible();
    await expect(page.getByText(`Why this classification holds: ${GAP_RATIONALE}`)).toBeVisible();
    await expect(progress.getByRole("status")).toHaveText(REVIEW_FINISHED_SENTENCE);

    expect(operations.starts.length - startsBefore, "one activation sent one start").toBe(1);
    expect(operations.retries.length, "no retry was sent without the learner asking").toBe(0);
    expect(operations.legacyCalls, "the durable path used a legacy route").toEqual([]);

    operations.releaseStatus();
    operations.releaseResults();
    operations.releaseStart();
  }
});

/* ------------------------------------------------------------------------------------------------
 * §6 Scenario 2: a reload reattaches to the same operation and dispatches nothing.
 * ---------------------------------------------------------------------------------------------- */

test("test_the_goal_reload_reattaches_to_the_same_operation_without_starting_one", async ({
  page,
  operations,
}) => {
  test.setTimeout(90_000);

  // Arrange: the journey already holds a running job operation pinned to the advert the goal names.
  operations.latest = jobOperation({
    state: "running",
    revision: 1,
    stage: stage("running", "queued", JOB_OPERATION_ID),
  });
  operations.summary = jobOperation({
    state: "running",
    revision: 2,
    stage: stage("running", "loading_inputs", JOB_OPERATION_ID),
  });
  await page.setViewportSize({ width: DESKTOP.width, height: DESKTOP.height });
  await openGoal(page);
  const progress = page.getByRole(PROGRESS_REGION.role, { name: PROGRESS_REGION.name });

  // browser UI: the page adopts the journey's own operation and follows it, without a stored handle.
  await expect(progress.getByRole("status")).toHaveText(ADVERT_LOADING_SENTENCE);
  // stub server: the collection read asked for a job operation and a poll started.
  await expect.poll(() => operations.latestReads.length).toBeGreaterThanOrEqual(1);
  expect(operations.latestReads[0]?.query).toBe("?kind=job");
  await expectStatusReads(operations, 1);

  // Act: the page is reloaded, which loses every in-memory handle the browser had.
  const latestBeforeReload = operations.latestReads.length;
  await page.reload();
  await openIntake(page);

  // browser UI: the same stage is shown again from the route, not from memory.
  await expect(progress.getByRole("status")).toHaveText(ADVERT_LOADING_SENTENCE);
  // stub server: the reload read the collection again and the poll resumed.
  await expect
    .poll(() => operations.latestReads.length)
    .toBeGreaterThan(latestBeforeReload);
  const statusBefore = operations.statusReads.length;
  await expect
    .poll(() => operations.statusReads.length)
    .toBeGreaterThan(statusBefore + 1);
  // stub server: no reload, and no reattach, ever dispatches an operation of its own.
  expect(operations.starts, "a reload dispatched a new operation").toEqual([]);
  expect(operations.retries, "a reload retried the operation").toEqual([]);
});

test("test_the_review_reload_reattaches_to_the_same_operation_without_starting_one", async ({
  page,
  operations,
}) => {
  test.setTimeout(90_000);

  // Arrange: a running review pinned to the exact advert and experience versions the list holds.
  operations.latest = reviewOperation({
    state: "running",
    revision: 1,
    stages: {
      job: stage("complete", "ready", JOB_CHILD_RUN_ID),
      candidate: stage("running", "requesting_model", CANDIDATE_CHILD_RUN_ID),
      gaps: stage("pending", null, null),
    },
  });
  operations.summary = reviewOperation({
    state: "running",
    revision: 2,
    stages: {
      job: stage("complete", "ready", JOB_CHILD_RUN_ID),
      candidate: stage("running", "validating", CANDIDATE_CHILD_RUN_ID),
      gaps: stage("pending", null, null),
    },
  });
  await page.setViewportSize({ width: PHONE.width, height: PHONE.height });
  await openReview(page);
  const progress = page.getByRole(PROGRESS_REGION.role, { name: PROGRESS_REGION.name });

  // browser UI: the page follows the review operation of its two selected snapshots.
  await expect(progress.getByRole("status")).toHaveText("Your experience is checking the answer.");
  await expect.poll(() => operations.latestReads.length).toBeGreaterThanOrEqual(1);
  expect(operations.latestReads[0]?.query).toBe("?kind=review");
  await expectStatusReads(operations, 1);
  // stub server: the advert stage's committed requirements were read from its published child run.
  await expect
    .poll(
      () =>
        operations.resultReads.filter((entry) => entry.path === JOB_REQUIREMENTS_PATH).length,
    )
    .toBeGreaterThanOrEqual(1);

  // Act: reload mid-operation.
  const latestBeforeReload = operations.latestReads.length;
  await page.reload();
  await expect(page.getByRole("heading", { level: 1, name: "Review the analysis" })).toBeVisible();

  // browser UI: the same stage is shown again, and the result panel still reads its document.
  await expect(progress.getByRole("status")).toHaveText("Your experience is checking the answer.");
  // stub server: a second collection read adopted it and the poll resumed.
  await expect
    .poll(() => operations.latestReads.length)
    .toBeGreaterThan(latestBeforeReload);
  const statusBefore = operations.statusReads.length;
  await expect
    .poll(() => operations.statusReads.length)
    .toBeGreaterThan(statusBefore + 1);
  // stub server: no reload dispatched a start or a retry.
  expect(operations.starts, "a reload dispatched a new review operation").toEqual([]);
  expect(operations.retries, "a reload retried the review").toEqual([]);
});

/* ------------------------------------------------------------------------------------------------
 * §7 Scenario 3: two activations of the action dispatch one operation.
 * ---------------------------------------------------------------------------------------------- */

test("test_the_goal_starts_one_operation_however_often_its_action_is_activated", async ({
  page,
  operations,
}) => {
  test.setTimeout(90_000);

  // Arrange: the start answer is held, so the second activation arrives while the first is in hand.
  operations.startSummary = runningJobOperation();
  operations.summary = runningJobOperation();
  operations.holdStart();
  await page.setViewportSize({ width: DESKTOP.width, height: DESKTOP.height });
  const intake = await openGoal(page);
  const analyse = await saveAdvert(intake);

  // Act: one keyboard activation, then one pointer activation of the same control.
  await tabTo(page, analyse);
  await page.keyboard.press("Enter");
  // stub server: the one start is in flight and recorded before its answer exists.
  await expect.poll(() => operations.starts.length).toBe(1);
  // browser UI: the control states that the analysis is in hand and refuses a second activation.
  await expect(analyse).toBeDisabled();
  await expect(page.getByText("Starting the analysis of the advert.", { exact: true })).toBeVisible();
  await analyse.click({ force: true });

  // stub server: the second activation posted nothing new.
  expect(operations.starts.length, "a second activation started a second operation").toBe(1);
  expect(operations.retries.length, "a second activation retried the operation").toBe(0);

  // Act: the held start is released with a queued summary, which the page follows.
  operations.releaseStart();
  const progress = page.getByRole(PROGRESS_REGION.role, { name: PROGRESS_REGION.name });
  await expect(progress.getByRole("status")).toHaveText(ADVERT_MODEL_SENTENCE);
  expect(operations.starts.length, "following the start dispatched another operation").toBe(1);
});

test("test_the_review_starts_one_operation_however_often_its_action_is_activated", async ({
  page,
  operations,
}) => {
  test.setTimeout(90_000);

  operations.startSummary = reviewOperation({ state: "queued", revision: 1, stages: {} });
  operations.summary = reviewOperation({
    state: "running",
    revision: 2,
    stages: {
      job: stage("running", "requesting_model", JOB_CHILD_RUN_ID),
      candidate: stage("pending", null, null),
      gaps: stage("pending", null, null),
    },
  });
  operations.holdStart();
  await page.setViewportSize({ width: PHONE.width, height: PHONE.height });
  const start = await openReview(page);
  await expect(start).toBeEnabled();

  // Act: one keyboard activation, then one pointer activation of the same control.
  await tabTo(page, start);
  await page.keyboard.press("Enter");
  await expect.poll(() => operations.starts.length).toBe(1);
  const busy = page.getByRole("button", { name: "Analysing" });
  await expect(busy).toBeVisible();
  await expect(busy).toBeDisabled();
  await busy.click({ force: true });

  // stub server: two activations, one start, no retry.
  expect(operations.starts.length, "a second activation started a second review").toBe(1);
  expect(operations.retries.length, "a second activation retried the review").toBe(0);

  operations.releaseStart();
  const progress = page.getByRole(PROGRESS_REGION.role, { name: PROGRESS_REGION.name });
  await expect(progress.getByRole("status")).toHaveText("The advert is waiting for the model.");
  expect(operations.starts.length, "following the start dispatched another review").toBe(1);
});

/* ------------------------------------------------------------------------------------------------
 * §8 Scenario 4: a failed status read keeps the last stage and offers one explicit reread.
 * ---------------------------------------------------------------------------------------------- */

test("test_the_goal_keeps_its_last_stage_and_offers_one_reread_after_a_fault", async ({
  page,
  operations,
  consoleGate,
}) => {
  test.setTimeout(120_000);
  // The status route's own refusal is the fault this leg provokes, so it is the one tolerated pair.
  consoleGate.tolerated.push({
    status: "500",
    path: /\/analysis-operations\/[^/]+$/u,
  });

  // Arrange: the read fails until the poll's own budget is spent, and the answer the reread asks for
  // is held. The start's own summary is the last known status the screen may keep.
  operations.statusFailures = 6;
  operations.startSummary = runningJobOperation();
  operations.holdStatus();
  await page.setViewportSize({ width: DESKTOP.width, height: DESKTOP.height });
  const intake = await openGoal(page);
  const analyse = await saveAdvert(intake);

  // Act: start, then let the poll spend its reconnection budget on refused reads.
  await analyse.click();
  const progress = page.getByRole(PROGRESS_REGION.role, { name: PROGRESS_REGION.name });
  const reread = page.getByRole("button", { name: "Read the status again" });
  await expect.poll(() => operations.statusReads.length, { timeout: 40_000 }).toBe(6);

  // browser UI: the last known stage is still named, the reconnection timeout is explained in words,
  // and the documented reread is offered rather than a second operation.
  await expect(progress.getByRole("status")).toHaveText(ADVERT_MODEL_SENTENCE);
  await expect(
    page.getByText(
      "The analysis is still running on the server, and its progress could not be read for a while. " +
        "Reading the status again asks for one fresh check and starts nothing.",
      { exact: true },
    ),
  ).toBeVisible();
  await expect(reread).toBeVisible();
  // stub server: one operation exists, and no retry was sent: a read failure is not a failed run.
  expect(operations.starts.length).toBe(1);
  expect(operations.retries.length).toBe(0);

  // Act: the reread is activated from the keyboard, and its answer is held.
  await tabTo(page, reread);
  await expectVisibleFocus(reread, "the reread control");
  await page.keyboard.press("Enter");
  await expect.poll(() => operations.statusReads.length).toBe(7);

  // Act: the held answer names a later phase of the same operation.
  operations.summary = jobOperation({
    state: "running",
    revision: 2,
    stage: stage("running", "validating", JOB_OPERATION_ID),
  });
  operations.releaseStatus();

  // browser UI: the reread's own answer is rendered, and the operation was never restarted.
  await expect(progress.getByRole("status")).toHaveText("The advert is checking the answer.");
  expect(operations.starts, "the reread started another operation").toHaveLength(1);
  expect(operations.retries, "the reread retried the operation").toHaveLength(0);
  expect(operations.statusReads.length, "the reread reader burst-read the status").toBe(7);
});

/* ------------------------------------------------------------------------------------------------
 * §9 Scenario 5: an operation of another selection is never rendered or read.
 * ---------------------------------------------------------------------------------------------- */

test("test_the_goal_ignores_a_latest_operation_of_another_advert", async ({ page, operations }) => {
  test.setTimeout(90_000);

  // Arrange: the journey's newest job operation analysed an advert this goal does not hold.
  operations.latest = jobOperation({
    state: "running",
    revision: 1,
    stage: stage("running", "requesting_model", JOB_OPERATION_ID),
    inputs: FOREIGN_JOB_INPUTS,
  });
  await page.setViewportSize({ width: DESKTOP.width, height: DESKTOP.height });
  await openGoal(page);
  await expect.poll(() => operations.latestReads.length).toBeGreaterThanOrEqual(1);

  // browser UI: nothing of that run is rendered, and the page stays idle beside its own advert.
  await expect(page.getByRole(PROGRESS_REGION.role, { name: PROGRESS_REGION.name })).toHaveCount(0);
  await expect(page.getByText(REQUIREMENT_TEXT, { exact: true })).toHaveCount(0);
  const analyse = page.getByRole("button", { name: ANALYSE_ADVERT_LABEL });
  await expect(analyse).toHaveCount(0);

  // stub server: no status read and no result read was made for the foreign operation.
  expect(operations.statusReads, "a foreign operation was polled").toEqual([]);
  expect(operations.resultReads, "a foreign operation's result was read").toEqual([]);
  expect(operations.starts, "a foreign operation was adopted as a start").toEqual([]);
});

test("test_the_review_ignores_a_latest_operation_of_another_selection", async ({
  page,
  operations,
}) => {
  test.setTimeout(90_000);

  // Arrange: the journey's newest review analysed another experience snapshot at the same advert.
  operations.latest = reviewOperation({
    state: "running",
    revision: 1,
    stages: {
      job: stage("running", "requesting_model", JOB_CHILD_RUN_ID),
      candidate: stage("pending", null, null),
      gaps: stage("pending", null, null),
    },
    inputs: FOREIGN_REVIEW_INPUTS,
  });
  await page.setViewportSize({ width: PHONE.width, height: PHONE.height });
  const start = await openReview(page);
  await expect(start).toBeEnabled();
  await expect.poll(() => operations.latestReads.length).toBeGreaterThanOrEqual(1);

  // browser UI: the page states that no analysis has been started and keeps its own selection.
  const progress = page.getByRole(PROGRESS_REGION.role, { name: PROGRESS_REGION.name });
  await expect(progress.getByRole("status")).toHaveText(REVIEW_IDLE_SENTENCE);
  await expect(progress).not.toContainText(EXPERIENCE_MODEL_SENTENCE);
  await expect(page.getByRole("radio", { name: /Pasted experience \(synthetic\)/u })).toBeChecked();

  // stub server: the foreign operation was never polled and its result was never read.
  expect(operations.statusReads, "a foreign review was polled").toEqual([]);
  expect(operations.resultReads, "a foreign review's result was read").toEqual([]);
  expect(operations.starts, "a foreign review was adopted as a start").toEqual([]);
});

/* ------------------------------------------------------------------------------------------------
 * §10 Scenario 6: a failed candidate stage offers one keyboard retry, and the gap stays open.
 * ---------------------------------------------------------------------------------------------- */

test("test_the_review_failed_stage_offers_one_keyboard_retry_and_leaves_the_gap_stage_open", async ({
  page,
  operations,
}) => {
  test.setTimeout(90_000);

  // Arrange: the advert committed, the experience stage failed retryably, and no gap stage started.
  const failed = reviewOperation({
    state: "failed",
    revision: 4,
    stages: {
      job: stage("complete", "ready", JOB_CHILD_RUN_ID),
      candidate: stage("failed", "requesting_model", CANDIDATE_CHILD_RUN_ID),
      gaps: stage("pending", null, null),
    },
    errorCode: "PROVIDER_UNAVAILABLE",
    retryable: true,
  });
  operations.startSummary = failed;
  // The status route answers the attempt the retry will reserve, so a poll that runs before the
  // retry ignores it as another run and the failed summary on screen is never overwritten.
  operations.summary = reviewOperation({
    state: "running",
    revision: 2,
    runId: RETRY_OPERATION_ID,
    stages: {
      job: stage("complete", "ready", JOB_CHILD_RUN_ID),
      candidate: stage("running", "loading_inputs", null),
      gaps: stage("pending", null, null),
    },
  });
  operations.retrySummary = reviewOperation({
    state: "queued",
    revision: 1,
    runId: RETRY_OPERATION_ID,
    stages: {
      job: stage("complete", "ready", JOB_CHILD_RUN_ID),
      candidate: stage("queued", "queued", null),
      gaps: stage("pending", null, null),
    },
  });
  await page.setViewportSize({ width: PHONE.width, height: PHONE.height });
  const start = await openReview(page);
  await expect(start).toBeEnabled();
  const progress = page.getByRole(PROGRESS_REGION.role, { name: PROGRESS_REGION.name });

  // Act: one start, which the fixture answers with the decided summary.
  await start.click();

  // browser UI: the failed stage is named, the gap stage still reads as not started, and the retry
  // is offered beside the stage it would continue.
  await expect(progress.getByRole("status")).toHaveText(EXPERIENCE_FAILED_SENTENCE);
  await expect(progress).toContainText(GAP_PENDING_ROW);
  await expect(progress).toContainText("Your experience failed");
  await expect(page.getByRole("alert").first()).toContainText("The review did not finish");
  const retry = progress.getByRole("button", { name: "Try again" });
  await expect(retry).toBeVisible();

  // Act: the retry is activated from the keyboard alone.
  await tabTo(page, retry);
  await expectVisibleFocus(retry, "the review retry control");
  await page.keyboard.press("Enter");

  // stub server: exactly one retry was sent, and no second start followed it.
  await expect.poll(() => operations.retries.length).toBe(1);
  expect(operations.retries[0]?.path).toBe(
    `/api/v1/journeys/${JOURNEY_ID}/analysis-operations/${REVIEW_OPERATION_ID}/retry`,
  );
  expect(operations.starts).toHaveLength(1);
  expect(operations.legacyCalls, "the retry fell back to the legacy chain").toEqual([]);

  // browser UI: the next attempt is queued and the gap stage still reads as not started, so a
  // retried candidate is never presented as a completed review.
  await expect(progress.getByRole("status")).toHaveText("Your experience is loading its pinned inputs.");
  await expect(progress).toContainText(GAP_PENDING_ROW);
  await expect(page.getByRole("heading", { level: 2, name: "Candidate mappings" })).toHaveCount(0);
});

/* ------------------------------------------------------------------------------------------------
 * §11 Scenario 7: accessibility, keyboard reachability, visible focus and reduced motion.
 * ---------------------------------------------------------------------------------------------- */

test("test_the_goal_progress_and_retry_controls_are_accessible", async ({ page, operations }) => {
  test.setTimeout(90_000);

  // Arrange: a retryable failed advert operation, so the progress region owns a focusable control.
  operations.startSummary = jobOperation({
    state: "failed",
    revision: 2,
    stage: stage("failed", "requesting_model", JOB_OPERATION_ID),
    errorCode: "PROVIDER_UNAVAILABLE",
    retryable: true,
  });
  operations.summary = jobOperation({
    state: "running",
    revision: 2,
    runId: RETRY_OPERATION_ID,
    stage: stage("running", "requesting_model", RETRY_OPERATION_ID),
  });
  operations.retrySummary = jobOperation({
    state: "queued",
    revision: 1,
    runId: RETRY_OPERATION_ID,
    stage: stage("queued", "queued", RETRY_OPERATION_ID),
  });
  await page.setViewportSize({ width: DESKTOP.width, height: DESKTOP.height });
  await page.emulateMedia({ reducedMotion: "reduce" });
  const intake = await openGoal(page);
  const analyse = await saveAdvert(intake);

  // Act: the analyse control is reached and activated from the keyboard.
  await tabTo(page, analyse);
  await expectVisibleFocus(analyse, "the analyse advert control");
  await page.keyboard.press("Enter");
  const progress = page.getByRole(PROGRESS_REGION.role, { name: PROGRESS_REGION.name });
  await expect(progress.getByRole("status")).toHaveText("The advert failed.");
  await expectProgressFits(page, "the advert retry state", DESKTOP);

  // browser UI: the retry is reachable by keyboard with a visible focus ring, and nothing moves.
  const retry = progress.getByRole("button", { name: "Try again" });
  await tabTo(page, retry);
  await expectVisibleFocus(retry, "the advert retry control");
  await expectNoMotion(page, "the advert progress with reduced motion");
  await audit(page, "the goal progress and retry state");

  // Act: the retry is activated from the keyboard and followed.
  await page.keyboard.press("Enter");
  await expect.poll(() => operations.retries.length).toBe(1);
  await expect(progress.getByRole("status")).toHaveText(ADVERT_MODEL_SENTENCE);
  expect(operations.starts).toHaveLength(1);
});

test("test_the_review_progress_and_retry_controls_are_accessible", async ({ page, operations }) => {
  test.setTimeout(90_000);

  operations.startSummary = reviewOperation({
    state: "failed",
    revision: 4,
    stages: {
      job: stage("complete", "ready", JOB_CHILD_RUN_ID),
      candidate: stage("failed", "requesting_model", CANDIDATE_CHILD_RUN_ID),
      gaps: stage("pending", null, null),
    },
    errorCode: "PROVIDER_UNAVAILABLE",
    retryable: true,
  });
  operations.summary = reviewOperation({
    state: "running",
    revision: 2,
    runId: RETRY_OPERATION_ID,
    stages: {
      job: stage("complete", "ready", JOB_CHILD_RUN_ID),
      candidate: stage("running", "loading_inputs", null),
      gaps: stage("pending", null, null),
    },
  });
  operations.retrySummary = reviewOperation({
    state: "queued",
    revision: 1,
    runId: RETRY_OPERATION_ID,
    stages: {
      job: stage("complete", "ready", JOB_CHILD_RUN_ID),
      candidate: stage("queued", "queued", null),
      gaps: stage("pending", null, null),
    },
  });
  await page.setViewportSize({ width: PHONE.width, height: PHONE.height });
  await page.emulateMedia({ reducedMotion: "reduce" });
  const start = await openReview(page);
  await expect(page.getByRole("button", { name: START_REVIEW_LABEL })).toBeEnabled();

  // Act: the start control is reached and activated from the keyboard.
  await tabTo(page, start);
  await expectVisibleFocus(start, "the review start control");
  await page.keyboard.press("Enter");
  const progress = page.getByRole(PROGRESS_REGION.role, { name: PROGRESS_REGION.name });
  await expect(progress.getByRole("status")).toHaveText(EXPERIENCE_FAILED_SENTENCE);
  await expectProgressFits(page, "the review retry state", PHONE);

  // browser UI: the retry is reachable by keyboard with a visible focus ring, nothing moves, and
  // the gap stage still reads as not started while the failed stage is decided.
  const retry = progress.getByRole("button", { name: "Try again" });
  await tabTo(page, retry);
  await expectVisibleFocus(retry, "the review retry control");
  await expect(progress).toContainText(GAP_PENDING_ROW);
  await expectNoMotion(page, "the review progress with reduced motion");
  await audit(page, "the review progress and retry state");

  // Act: the retry is activated from the keyboard.
  await page.keyboard.press("Enter");
  await expect.poll(() => operations.retries.length).toBe(1);
  await expect(progress.getByRole("status")).toHaveText("Your experience is loading its pinned inputs.");
  expect(operations.starts).toHaveLength(1);
  expect(operations.retries[0]?.idempotencyKey).not.toBeNull();
});
