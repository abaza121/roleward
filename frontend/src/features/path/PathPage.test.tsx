import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import axe from "axe-core";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AppProviders } from "../../app/providers";
import type { PathStep, SkillPathVersion } from "../../api/path";
import type { ProgressCheck, StepProgress } from "../../api/progress";
import type { ProgressReport, SkillEvidenceRow } from "../../api/pathProgress";
import {
  jsonResponse,
  JOURNEY_ID,
  stubFetch,
  successBody,
} from "../../test/apiStubs";
import type { ApiStub, StubbedRequest } from "../../test/apiStubs";
import { renderRoute } from "../../test/renderRoute";
import { SessionProvider } from "../auth/SessionProvider";
import { PathPage } from "./PathPage";

/**
 * Page tests for the path and progress page.
 *
 * Every value here is invented: the identifiers are synthetic, the steps describe an invented
 * preparation, and the evidence and objective identifiers name no real record. The routes are stubbed
 * at the `fetch` boundary only — no module of the page is mocked — so an assertion is about what the
 * page does with documents in the envelope the contract publishes.
 *
 * The ten named cases are the card's acceptance: the steps in path order with their kind,
 * prerequisites and state, the next step with the fold's own reason, a step state and a skill state
 * shown in two separate columns, the three metric groups kept apart, a demonstrated skill linking the
 * evidence that proved it, `needs_review` as its own state and never demonstrated, the skip control
 * recording the learner's reason and re-reading the fold, a blocked step never rendered as done, a
 * `not_covered` path offering the goal page with no error banner, and an unreadable progress document
 * reported rather than rendered as blank rows.
 *
 * Three further cases hold the interface's other promises. One skips with an empty reason and proves
 * the fixed sentence travels instead of an invented one; one scans the whole rendered page with axe at
 * every impact; and one holds the phone-width layout rules the page is written to, because jsdom
 * measures no layout — the live 375 px measurement belongs to the Playwright suite, and this case
 * reads the stylesheet's own declarations instead.
 *
 * No percentage, score, mastery claim or hiring claim may appear anywhere on the page, and one case
 * asserts that absence rather than trusting it.
 */

/** Encoded journey segment, built the way the API modules build it. */
const JOURNEY_SEGMENT = encodeURIComponent(JOURNEY_ID);

/** Path read address for the synthetic journey. */
const PATH_PATH = `/api/v1/journeys/${JOURNEY_SEGMENT}/path`;

/** Path-progress read address for the synthetic journey. */
const PROGRESS_PATH = `/api/v1/journeys/${JOURNEY_SEGMENT}/path/progress`;

/** The session route the shell reads before any page renders. */
const SESSION_PATH = "/api/v1/auth/session";

/** The skill a completed step teaches, which the evidence fold reports as only practising. */
const SKILL_LOGGING = "skill:structured-logging";

/** The skill whose evidence disagreed, which the report keeps in its own state. */
const SKILL_IDEMPOTENCY = "skill:api-idempotency";

/** The skill a demonstrated assessment row reports. */
const SKILL_QUERY = "skill:sql-query-indexing";

/** The self-reported skill the path added a validation step for. */
const SKILL_RETRY = "skill:http-retry-with-backoff";

/** The step of the completed study, which is `done` while its skill stays `practising`. */
const STEP_LOGGING = `${SKILL_LOGGING}:learn`;

/** The assessment step whose prerequisite is not met. */
const STEP_IDEMPOTENCY = `${SKILL_IDEMPOTENCY}:assess`;

/** The validation step the learner may skip, and the one the fold names next. */
const STEP_RETRY = `${SKILL_RETRY}:validate`;

/** Evidence the report says proved the query skill. */
const EVIDENCE_ONE = "evidence:0190f420-1000-7000-8000-abcdefabcdef";

/** Second evidence record cited for the same demonstrated skill. */
const EVIDENCE_TWO = "evidence:0190f420-2000-7000-8000-abcdefabcdef";

/** Objective the demonstrated row says the evidence covered. */
const OBJECTIVE_ONE = "objective:0190f420-3000-7000-8000-abcdefabcdef";

/** The content hash of the fixture path: 64 lowercase hex characters, as the contract requires. */
const CONTENT_HASH = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef";

/** One fixture step, built the way the path derivation keys it. */
function pathStep(overrides: Partial<PathStep>): PathStep {
  return {
    schema_version: 1,
    step_key: STEP_LOGGING,
    skill_id: SKILL_LOGGING,
    kind: "learn",
    prerequisite_step_keys: [],
    objective_ids: [],
    activity_id: null,
    minutes: null,
    ...overrides,
  };
}

/**
 * Builds the fixture path: a completed study, an assessment waiting on it, and a validation step.
 * @returns The path version document.
 */
function fixturePath(): SkillPathVersion {
  return {
    schema_version: 1,
    version: 3,
    goal_version: 2,
    graph_version: "knowledge-graph-v2",
    profile_version: 2,
    policy_version: "path-policy/v1",
    steps: [
      pathStep({}),
      pathStep({
        step_key: STEP_IDEMPOTENCY,
        skill_id: SKILL_IDEMPOTENCY,
        kind: "assess",
        prerequisite_step_keys: [STEP_LOGGING],
        activity_id: "activity:0190f420-4000-7000-8000-abcdefabcdef",
        minutes: 45,
      }),
      pathStep({
        step_key: STEP_RETRY,
        skill_id: SKILL_RETRY,
        kind: "validate",
        prerequisite_step_keys: [STEP_LOGGING],
      }),
    ],
    content_hash: CONTENT_HASH,
  };
}

/** One fixture step state, as the fold reports it. */
function stepProgress(overrides: Partial<StepProgress> & { step_key: string }): StepProgress {
  return { schema_version: 1, state: "not_started", reason: null, ...overrides };
}

/**
 * Builds the fixture fold: a done study, a blocked assessment and the validation step named next.
 * @returns The progress check document.
 */
function fixtureFold(): ProgressCheck {
  return {
    schema_version: 1,
    path_version: 3,
    goal_version: 2,
    watermark: 42,
    steps: [
      stepProgress({ step_key: STEP_LOGGING, state: "done" }),
      stepProgress({
        step_key: STEP_IDEMPOTENCY,
        state: "blocked",
        reason: `its prerequisite steps are done or skipped (${STEP_IDEMPOTENCY} waits on the plan);`,
      }),
      stepProgress({ step_key: STEP_RETRY, state: "not_started" }),
    ],
    next_step: STEP_RETRY,
    reason:
      "no earlier step is actionable: its prerequisite is met, its work has not started, and no " +
      "blocked step comes before it.",
  };
}

/** One fixture skill row, as the report publishes it. */
function skillRow(overrides: Partial<SkillEvidenceRow> & { skill_id: string }): SkillEvidenceRow {
  return {
    state: "not_assessed",
    evidence_ids: [],
    objective_ids: [],
    watermark: 42,
    ...overrides,
  };
}

/**
 * Builds the fixture US-14 report: a practising skill, a row that needs review and a demonstrated one.
 * @returns The progress report document.
 */
function fixtureReport(): ProgressReport {
  return {
    watermark: 42,
    plan_version: 4,
    path_version: 3,
    counts: {
      planned_activities: 12,
      completed_activities: 3,
      attempts: 5,
      accepted_evaluations: 2,
    },
    learned_minutes: 135,
    planned_minutes: 540,
    skills: [
      skillRow({ skill_id: SKILL_IDEMPOTENCY, state: "needs_review" }),
      skillRow({ skill_id: SKILL_LOGGING, state: "practising" }),
      skillRow({
        skill_id: SKILL_QUERY,
        state: "demonstrated",
        evidence_ids: [EVIDENCE_ONE, EVIDENCE_TWO],
        objective_ids: [OBJECTIVE_ONE],
      }),
    ],
    demonstrated: 1,
    needs_review: 1,
    not_assessed: 0,
  };
}

/** What one test replaces in the stubbed answers. */
type PageAnswers = {
  /** Replaces the path answer; the fixture path by default. */
  readonly path?: () => Response;
  /** Replaces the first progress answer; the fixture fold and report by default. */
  readonly progress?: (call: number, request: StubbedRequest) => Response | Promise<Response>;
  /** Replaces the skip write's answer with its own fold; the fixture's skipped fold by default. */
  readonly skipFold?: () => Response;
};

/** One mounted page and the record of what it asked for. */
type Mounted = {
  /** Every request the page sent, in order. */
  readonly requests: StubbedRequest[];
  /** The rendered container, for structural assertions rather than role queries. */
  readonly container: HTMLElement;
};

/**
 * Builds the method-and-path answer table for one page mount.
 * @param answers Overrides for the routes a test varies, plus the request recorder.
 * @returns The stubs the fetch stand-in matches in order.
 */
function pageStubs(answers: PageAnswers & { requests: StubbedRequest[] }): ApiStub[] {
  let progressCalls = 0;
  return [
    {
      path: SESSION_PATH,
      respond: (request) => {
        answers.requests.push(request);
        return jsonResponse(
          200,
          successBody({
            owner_id: "owner:01a24276-7600-71e9-a083-f932b7e2d623",
            email: "learner@example.test",
            csrf_token: "csrf-synthetic-token",
            expires_at: "2026-12-11T09:30:00Z",
          }),
        );
      },
    },
    {
      path: PATH_PATH,
      respond: (request) => {
        answers.requests.push(request);
        return answers.path?.() ?? jsonResponse(200, successBody(fixturePath()));
      },
    },
    {
      path: PROGRESS_PATH,
      respond: (request) => {
        answers.requests.push(request);
        progressCalls += 1;
        return (
          answers.progress?.(progressCalls, request) ??
          jsonResponse(
            200,
            successBody({
              schema_version: 1,
              progress_check: fixtureFold(),
              progress_report: fixtureReport(),
            }),
          )
        );
      },
    },
    {
      path: `/api/v1/journeys/${JOURNEY_SEGMENT}/path/steps/${encodeURIComponent(STEP_RETRY)}/skip`,
      method: "POST",
      respond: (request) => {
        answers.requests.push(request);
        const skipped = answers.skipFold?.();
        if (skipped !== undefined) {
          return skipped;
        }
        // The route answers the refreshed fold, not a receipt of the write: the page renders the
        // server's own answer and the fixture states the step as the fold recorded it.
        return jsonResponse(
          200,
          successBody({
            ...fixtureFold(),
            steps: fixtureFold().steps.map((entry) =>
              entry.step_key === STEP_RETRY
                ? {
                    ...entry,
                    state: "skipped",
                    reason: "I have used retries in production and cannot show it here.",
                  }
                : entry,
            ),
            next_step: null,
            reason:
              "every step of this path is either done, skipped or blocked, so nothing is actionable.",
          }),
        );
      },
    },
  ];
}

/**
 * Mounts the page inside the shell's real providers with one stubbed fetch table.
 *
 * The page takes the journey identifier as a prop and reads no router state for it, so a test renders
 * it inside a memory router rather than through the application's route table, which one case below
 * does assert; the router here exists only because the page's two states link to the goal and plan
 * pages.
 * @param answers Overrides for the routes a test varies.
 * @returns The recorder and the container the page rendered into.
 */
function mount(answers: PageAnswers = {}): Mounted {
  const requests: StubbedRequest[] = [];
  vi.stubGlobal("fetch", stubFetch(pageStubs({ ...answers, requests })));
  const { container } = render(
    <MemoryRouter>
      <AppProviders>
        <SessionProvider>
          <PathPage journeyId={JOURNEY_ID} />
        </SessionProvider>
      </AppProviders>
    </MemoryRouter>,
  );
  return { requests, container };
}

/**
 * Reads the page heading, which is the page's one `h1`.
 * @returns The heading element.
 */
async function pageHeading(): Promise<HTMLElement> {
  return await screen.findByRole("heading", { level: 1, name: "Your path and progress" });
}

/**
 * Waits for the steps table and returns its region.
 * @returns The labelled steps region.
 */
async function stepsRegion(): Promise<HTMLElement> {
  return await screen.findByRole("region", { name: "The steps of this path" });
}

/**
 * Waits for the "what you have done" column and returns its region.
 * @returns The labelled column region.
 */
async function doneColumn(): Promise<HTMLElement> {
  return await screen.findByRole("region", { name: "What you have done" });
}

/**
 * Waits for the "what you have shown" column and returns its region.
 * @returns The labelled column region.
 */
async function shownColumn(): Promise<HTMLElement> {
  return await screen.findByRole("region", { name: "What you have shown" });
}

/**
 * Waits until both progress documents are on screen.
 *
 * The page renders the steps as soon as the path is known and the recorded states once the progress
 * read settles, so a case that asserts a step's state waits for the columns before reading a row.
 * @returns Nothing; the rendered page now holds the fold's states.
 */
async function progressSettled(): Promise<void> {
  await doneColumn();
  await shownColumn();
}

/**
 * Reads the row of one step, found by its row header, which names the step key.
 * @param stepKey Key of the step the row reports.
 * @returns The table row.
 */
async function stepRow(stepKey: string): Promise<HTMLTableRowElement> {
  const region = await stepsRegion();
  // The step key appears twice on the page: on the row header of the step it keys and, for a
  // dependent step, inside a prerequisite cell. The row header is the one that starts with the step's
  // one-based position, so the header is matched by that shape rather than by the key alone.
  const header = await waitFor(() => {
    const found = within(region)
      .getAllByRole("rowheader")
      .find(
        (entry) =>
          /^\d+\./u.test(entry.textContent ?? "") &&
          (entry.textContent ?? "").includes(stepKey),
      );
    if (found === undefined) {
      throw new Error(`no row reports step ${stepKey}`);
    }
    return found;
  });
  const row = header.closest("tr");
  if (!(row instanceof HTMLTableRowElement)) {
    throw new Error(`no row reports step ${stepKey}`);
  }
  return row;
}

/** The one member of Node's file-system module the layout check calls. */
const NODE_FILE_SYSTEM = "node:fs";

/**
 * Reads the module stylesheet this page is written to.
 *
 * The file is read from the test process rather than imported: a Vite CSS-module import resolves to an
 * object whose keys are the hashed class names, and the layout rules a phone width depends on are
 * declarations, not class names. The path is built from the running test file so the suite does not
 * assume a working directory.
 * @returns The stylesheet text, or null when the file is not beside this test.
 */
async function readStylesheet(): Promise<string | null> {
  const loaded: unknown = await import(NODE_FILE_SYSTEM);
  if (
    typeof loaded !== "object" ||
    loaded === null ||
    typeof (loaded as Record<string, unknown>).readFileSync !== "function"
  ) {
    return null;
  }
  const reader = loaded as { readFileSync: (path: string, encoding: "utf8") => string };
  const testPath = expect.getState().testPath;
  if (testPath === undefined) {
    return null;
  }
  const directory = testPath.split(/[\\/]/u).slice(0, -1).join("/");
  try {
    return reader.readFileSync(`${directory}/PathPage.module.css`, "utf8");
  } catch {
    return null;
  }
}

/**
 * Splits a stylesheet into one entry per block, so a rule's own declarations can be read.
 * @param css Stylesheet text.
 * @returns One entry per selector block, with its declarations joined into one string.
 */
function blocksOf(css: string): readonly { selector: string; body: string }[] {
  // A block comment sits between one rule and the next, so it is stripped first: otherwise a
  // declaration's selector would begin with the comment that explains it and no lookup would match.
  const withoutComments = css.replace(/\/\*[\s\S]*?\*\//gu, "");
  return [...withoutComments.matchAll(/([^{}]+)\{([^{}]*)\}/gu)].map((match) => ({
    selector: (match[1] ?? "").trim(),
    body: match[2] ?? "",
  }));
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("the path and progress page", () => {
  it("test_the_page_lists_steps_in_path_order_with_kind_prerequisites_and_state", async () => {
    // Arrange: the fixture journey, whose path carries three steps in derived order.
    mount();
    const heading = await pageHeading();
    expect(heading.tagName).toBe("H1");
    await progressSettled();
    const region = await stepsRegion();

    // Act: read the rows in the order the table renders them.
    const keys = within(region)
      .getAllByRole("rowheader")
      .map((header) => header.textContent ?? "");

    // Assert the path's own order, not an order the page sorted for itself.
    expect(keys[0]).toContain(STEP_LOGGING);
    expect(keys[1]).toContain(STEP_IDEMPOTENCY);
    expect(keys[2]).toContain(STEP_RETRY);
    expect(keys.join("|")).not.toContain(STEP_RETRY + STEP_LOGGING);

    // Each step states its kind of work, its prerequisites and its own recorded state.
    const assess = await stepRow(STEP_IDEMPOTENCY);
    expect(within(assess).getByText("Assess")).toBeDefined();
    expect(within(assess).getByText(STEP_LOGGING)).toBeDefined();
    expect(within(assess).getByText("Blocked")).toBeDefined();
    const validate = await stepRow(STEP_RETRY);
    expect(within(validate).getByText("Validate")).toBeDefined();
    expect(within(validate).getByText("Not started")).toBeDefined();
    // The validation is answered through the existing assessment step, which the row names.
    expect(
      within(validate).getByRole("link", { name: "Open the assessment step" }),
    ).toBeDefined();
    // The first step has no prerequisite, and the page says so instead of leaving the cell blank.
    const first = await stepRow(STEP_LOGGING);
    expect(
      within(first).getByText("The first step of this path; nothing comes before it."),
    ).toBeDefined();
  });

  it("test_the_next_step_names_its_reason", async () => {
    // Arrange and act: the page renders the fold's next step with the fold's own sentence.
    mount();
    const region = await screen.findByRole("region", { name: "What to work on next" });
    await progressSettled();

    // Assert the named step is the one the fold named, with the reason it published.
    expect(within(region).getByText(STEP_RETRY)).toBeDefined();
    expect(
      within(region).getByText(/no earlier step is actionable: its prerequisite is met/u),
    ).toBeDefined();
    // And the row it names carries the next-step label, so the table and the summary agree.
    const row = await stepRow(STEP_RETRY);
    expect(within(row).getByText("Next step")).toBeDefined();
  });

  it("test_a_step_state_and_a_skill_state_are_shown_in_separate_columns", async () => {
    // Arrange: the fixture path has a done study step, and its skill is only practising.
    mount();
    const done = await doneColumn();
    const shown = await shownColumn();

    // Assert the recorded-work column is headed as recorded work, not as evidence.
    expect(within(done).getByRole("heading", { level: 2, name: "What you have done" })).toBeDefined();
    expect(within(done).getByRole("columnheader", { name: "Metric" })).toBeDefined();
    await progressSettled();
    const stepTable = await stepsRegion();
    expect(
      within(stepTable).getByRole("columnheader", { name: /This step's state \(never the skill's\)/u }),
    ).toBeDefined();
    const logged = await stepRow(STEP_LOGGING);
    expect(within(logged).getByText("Done")).toBeDefined();
    expect(within(logged).getByText(/That is not a skill state/u)).toBeDefined();

    // Assert the skill column reports the stored skill state for the very same skill.
    expect(within(shown).getByRole("columnheader", { name: "Skill state" })).toBeDefined();
    const practisingGroup = within(shown).getByText("Practising: 1 skill");
    const skillRow = practisingGroup.closest("tr");
    if (!(skillRow instanceof HTMLTableRowElement)) {
      throw new Error("the practising group is not a table row");
    }
    expect(within(skillRow).getByText(SKILL_LOGGING)).toBeDefined();
    // The two answers differ, which is the whole point: a done step is not a demonstrated skill.
    expect(within(skillRow).queryByText("Done")).toBeNull();
    expect(within(logged).queryByText("Practising")).toBeNull();
  });

  it("test_the_summary_reports_time_activities_and_attempts_as_separate_metrics", async () => {
    // Arrange and act: the recorded-work column, whose every figure is its own row.
    mount();
    const column = await doneColumn();

    // Assert each metric is separately named and separately valued.
    expect(within(column).getByRole("rowheader", { name: "Learning time" })).toBeDefined();
    expect(within(column).getByText(/135 of 540 estimated minutes/u)).toBeDefined();
    expect(within(column).getByText(/not a stopwatch/u)).toBeDefined();
    expect(within(column).getByRole("rowheader", { name: "Activities completed" })).toBeDefined();
    expect(within(column).getByText("3 of 12 planned activities.")).toBeDefined();
    expect(within(column).getByRole("rowheader", { name: "Attempts" })).toBeDefined();
    expect(within(column).getByText(/5 recorded attempts/u)).toBeDefined();
    // The one sentence that keeps the column from reading as evidence.
    expect(within(column).getByText(/Completed work is not evidence/u)).toBeDefined();
    // No blended figure anywhere on the page: no percentage, and no claim this page could make up.
    const page = await screen.findByRole("region", { name: "Your path and progress" });
    expect(page.textContent ?? "").not.toMatch(/\d+\s?%/u);
    expect(page.textContent ?? "").not.toMatch(/probability of being hired|likely to be hired/iu);
    // The one line that says so plainly, so the absence is a stated position rather than luck.
    expect(
      screen.getByText(/no percentage, no score and no claim about hiring or mastery\./u),
    ).toBeDefined();
  });

  it("test_a_demonstrated_skill_links_the_evidence_that_proved_it", async () => {
    // Arrange and act: the demonstrated row of the evidence column.
    mount();
    const shown = await shownColumn();
    const group = within(shown).getByText("Demonstrated: 1 skill");
    const row = group.closest("tr");
    if (!(row instanceof HTMLTableRowElement)) {
      throw new Error("the demonstrated group is not a table row");
    }

    // Assert the row cites both records, each as a link to its register entry on this page.
    const links = within(row).getAllByRole("link");
    expect(links.map((link) => link.textContent)).toEqual([EVIDENCE_ONE, EVIDENCE_TWO]);
    const targets = links.map((link) => link.getAttribute("href") ?? "");
    // The anchor each link names is a real element on this page, so no link points nowhere.
    for (const target of targets) {
      expect(target.startsWith("#")).toBe(true);
      expect(document.getElementById(target.slice(1))).not.toBeNull();
    }
    expect(targets[0]).toContain(encodeURIComponent(EVIDENCE_ONE));
    // The register the links point at names what each record proves.
    const register = await screen.findByRole("region", { name: "Evidence cited on this page" });
    expect(within(register).getByText(EVIDENCE_ONE)).toBeDefined();
    expect(within(register).getAllByText(/Proves:/u).length).toBe(2);
    expect(within(register).getAllByText(SKILL_QUERY).length).toBeGreaterThan(0);
  });

  it("test_needs_review_is_its_own_state_and_never_demonstrated", async () => {
    // Arrange and act: the skill column, which reports the stored fold's own states.
    mount();
    const shown = await shownColumn();

    // Assert `needs_review` is its own group, with its own words, and is not demonstrated.
    const group = within(shown).getByText("Needs review: 1 skill");
    const row = group.closest("tr");
    if (!(row instanceof HTMLTableRowElement)) {
      throw new Error("the needs-review group is not a table row");
    }
    expect(within(row).getByText(/this is its own state/u)).toBeDefined();
    expect(within(row).getByText(/it is not demonstrated/u)).toBeDefined();
    expect(within(row).getByText(SKILL_IDEMPOTENCY)).toBeDefined();
    // It is not folded into "not assessed" either: no not-assessed group renders at all.
    expect(within(shown).queryByText(/Not assessed: /u)).toBeNull();
    // And the three totals stay apart, with needs review counted once.
    const totals = shown.querySelectorAll("dl dd");
    expect([...totals].map((entry) => entry.textContent)).toEqual(["1", "1", "0"]);
  });

  it("test_skipping_a_validation_step_records_the_reason_and_refreshes_the_fold", async () => {
    // Arrange: the second progress read answers with the step the server folded as skipped.
    const skippedFold: ProgressCheck = {
      ...fixtureFold(),
      steps: [
        stepProgress({ step_key: STEP_LOGGING, state: "done" }),
        stepProgress({
          step_key: STEP_IDEMPOTENCY,
          state: "blocked",
          reason: "its prerequisite steps are done or skipped, and its activity has no plan;",
        }),
        stepProgress({
          step_key: STEP_RETRY,
          state: "skipped",
          reason: "I have used retries in production and cannot show it here.",
        }),
      ],
      next_step: null,
      reason: "every step of this path is either done, skipped or blocked, so nothing is actionable.",
    };
    const page = mount({
      progress: (call) =>
        jsonResponse(
          200,
          successBody({
            schema_version: 1,
            progress_check: call === 1 ? fixtureFold() : skippedFold,
            progress_report: fixtureReport(),
          }),
        ),
    });
    await progressSettled();
    const row = await stepRow(STEP_RETRY);
    const reason = within(row).getByLabelText(`Why are you skipping ${STEP_RETRY}? You can leave this empty.`);
    if (!(reason instanceof HTMLTextAreaElement)) {
      throw new Error("the skip reason is not a textarea");
    }

    // Act: type the learner's own reason and record the skip.
    fireEvent.change(reason, {
      target: { value: "  I have used retries in production and cannot show it here.  " },
    });
    fireEvent.click(within(row).getByRole("button", { name: "Skip this validation step" }));

    // Assert one journal write reached the route, carrying the learner's own trimmed words.
    await waitFor(() => {
      expect(page.requests.filter((request) => request.method === "POST")).toHaveLength(1);
    });
    const [write] = page.requests.filter((request) => request.method === "POST");
    expect(write?.url).toBe(
      `/api/v1/journeys/${JOURNEY_SEGMENT}/path/steps/${encodeURIComponent(STEP_RETRY)}/skip`,
    );
    expect(write?.body).toEqual({
      schema_version: 1,
      path_version: 3,
      reason: "I have used retries in production and cannot show it here.",
    });
    expect(write?.headers.get("X-CSRF-Token")).toBe("csrf-synthetic-token");
    expect(write?.headers.get("Idempotency-Key")).toBeTruthy();

    // Assert the fold was read again, that the page does not patch the row itself, and that the
    // skipped state on screen is the one the server folded.
    await waitFor(() => {
      expect(page.requests.filter((request) => request.url === PROGRESS_PATH)).toHaveLength(2);
    });
    const refreshed = await stepRow(STEP_RETRY);
    await waitFor(() => {
      expect(within(refreshed).getByText("Skipped")).toBeDefined();
    });
    expect(within(refreshed).getByText(/explicit, unvalidated skip/u)).toBeDefined();
    // A skipped step is not done, and the fold now names no next step at all.
    expect(within(refreshed).queryByText("Done")).toBeNull();
    const next = await screen.findByRole("region", { name: "What to work on next" });
    expect(within(next).getByText("The fold names no next step.")).toBeDefined();
  });

  it("test_a_skip_with_no_stated_reason_records_the_fixed_sentence", async () => {
    // Arrange: the reason control is left empty, which the contract still requires a reason for.
    const page = mount();
    await progressSettled();
    const row = await stepRow(STEP_RETRY);

    // Act: record the skip without typing anything.
    fireEvent.click(within(row).getByRole("button", { name: "Skip this validation step" }));

    // Assert the page's own fixed sentence travelled, not an empty string and not an invented claim.
    await waitFor(() => {
      expect(page.requests.filter((request) => request.method === "POST")).toHaveLength(1);
    });
    const [write] = page.requests.filter((request) => request.method === "POST");
    expect(write?.body).toEqual({
      schema_version: 1,
      path_version: 3,
      reason: "The learner skipped this step without stating a reason.",
    });
  });

  it("test_a_blocked_step_is_never_rendered_as_done", async () => {
    // Arrange and act: the blocked assessment row and the fold's own reason for it.
    mount();
    await progressSettled();
    const row = await stepRow(STEP_IDEMPOTENCY);

    // Assert the row reads blocked, states why, and never claims the work finished.
    expect(within(row).getByText("Blocked")).toBeDefined();
    expect(within(row).getByText(/the fold states what/u)).toBeDefined();
    expect(within(row).getByText(/its prerequisite steps are done or skipped/u)).toBeDefined();
    expect(within(row).queryByText("Done")).toBeNull();
    // An assessment step carries no skip control: only a validate step is skippable from this page.
    expect(within(row).queryByRole("button")).toBeNull();
    expect(
      within(row).getByText(/Only a validation step can be skipped from this page\./u),
    ).toBeDefined();
  });

  it("test_not_covered_offers_the_goal_page_and_no_error_banner", async () => {
    // Arrange: the path route answers the explicit not-covered document rather than a path.
    mount({
      path: () =>
        jsonResponse(
          200,
          successBody({
            state: "not_covered",
            reason: "the reviewed catalogue holds no skill for this goal, so no step was derived.",
          }),
        ),
    });

    // Act and assert: the state is stated as an answer, with its own reason.
    const heading = await screen.findByRole("heading", {
      level: 2,
      name: "This goal is not covered by the reviewed content",
    });
    expect(heading).toBeDefined();
    expect(
      screen.getByText(/the reviewed catalogue holds no skill for this goal, so no step was derived\./u),
    ).toBeDefined();
    expect(screen.getByText(/nothing is guessed to fill this one in/u)).toBeDefined();

    // The page offers the goal page, and it is not an error: no alert and no retry control.
    const link = screen.getByRole("link", { name: "Open your goal and its gap" });
    expect(link.getAttribute("href")).toBe("/app/journey");
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
    // And nothing is shown as though a path existed: no steps region and no metric columns.
    expect(screen.queryByRole("region", { name: "The steps of this path" })).toBeNull();
    expect(screen.queryByRole("region", { name: "What you have shown" })).toBeNull();
  });

  it("test_an_unreadable_progress_document_is_reported_without_blank_rows", async () => {
    // Arrange: a success envelope whose report is missing the skill rows the page renders.
    mount({
      progress: () =>
        jsonResponse(
          200,
          successBody({
            schema_version: 1,
            progress_check: fixtureFold(),
            progress_report: { watermark: 42, plan_version: 4, path_version: 3 },
          }),
        ),
    });

    // Act and assert: the document is reported as unreadable, with an explicit retry.
    const title = await screen.findByRole("heading", {
      level: 2,
      name: "Your recorded progress could not be read",
    });
    expect(title).toBeDefined();
    expect(
      screen.getByText(/shows nothing rather than an incomplete version of it/u),
    ).toBeDefined();
    expect(screen.getByText(/The server answered INTERNAL\./u)).toBeDefined();
    expect(screen.getByRole("button", { name: "Try again" })).toBeDefined();

    // Nothing half-rendered: no metric column and no empty skill table.
    expect(screen.queryByRole("region", { name: "What you have shown" })).toBeNull();
    expect(screen.queryByRole("region", { name: "What you have done" })).toBeNull();
    expect(screen.queryByText(/Demonstrated: /u)).toBeNull();
    // The path itself was readable, so the steps are still on screen.
    expect(await stepsRegion()).toBeDefined();
  });

  it("test_the_rendered_page_has_no_axe_violation_at_any_impact", async () => {
    // Arrange: the settled page, which holds the steps, both columns and the evidence register.
    const { container } = mount();
    await pageHeading();
    await stepsRegion();
    await doneColumn();
    await shownColumn();
    await screen.findByRole("region", { name: "Evidence cited on this page" });

    // Act: the whole rendered page, with axe's default rule set and no rule excluded.
    const results = await axe.run(container);

    // Assert nothing was reported at any impact level.
    expect(
      results.violations.map((violation) => `${violation.id} (${String(violation.impact)})`),
    ).toEqual([]);
    // One rule cannot be decided here and is reported as incomplete rather than as a violation:
    // `color-contrast` needs a canvas and computed layout, which jsdom does not provide. Contrast is
    // measured in a real browser by the Playwright suite, so this case neither silences the rule nor
    // claims to have measured it.
    expect(results.incomplete.map((entry) => entry.id)).toEqual(["color-contrast"]);
  });

  it("test_the_page_holds_the_layout_rules_that_keep_a_375_px_viewport_from_scrolling", async () => {
    // Arrange: the page as it renders, and the stylesheet it is written to.
    const { container } = mount();
    await pageHeading();
    await progressSettled();
    await stepsRegion();

    // Assert nothing on the page sets a width or a position by hand, so no rule can pin it wider than
    // the viewport. A table is the one element that can widen a document, so the stylesheet makes every
    // table scroll inside its own box instead of widening the page; that rule is asserted below.
    const page = screen.getByRole("region", { name: "Your path and progress" });
    expect(page.querySelectorAll("[style]")).toHaveLength(0);
    expect(container.querySelectorAll("[style]")).toHaveLength(0);
    // Every table sits inside a named, focusable scroll group, so the one element that can be wider
    // than a phone screen is contained and still keyboard-scrollable.
    const tables = [...page.querySelectorAll("table")];
    expect(tables.length).toBe(3);
    for (const table of tables) {
      const box = table.parentElement;
      expect(box?.getAttribute("role")).toBe("group");
      expect(box?.getAttribute("aria-label") ?? "").not.toBe("");
      expect(box?.getAttribute("tabindex")).toBe("0");
    }
    // One `h1`, and every heading below it is a real level of the outline.
    expect(page.querySelectorAll("h1")).toHaveLength(1);
    const levels = [...page.querySelectorAll("h1, h2, h3")].map((heading) =>
      Number(heading.tagName.slice(1)),
    );
    expect(levels[0]).toBe(1);
    expect(levels.every((level, index) => index === 0 || level - (levels[index - 1] ?? 1) <= 1)).toBe(
      true,
    );

    // Assert the stylesheet's own rules: no fixed pixel width, a one-column base layout, every table
    // inside a scroll container, and every interactive control at the 44 px minimum target.
    const css = await readStylesheet();
    expect(css).not.toBeNull();
    const text = css ?? "";
    expect(text).not.toMatch(/[^-]width:\s*\d+px/u);
    expect(text).toMatch(/flex-direction:\s*column/u);
    expect((text.match(/min-width:\s*0/gu) ?? []).length).toBeGreaterThanOrEqual(4);
    expect(text).toMatch(/overflow-x:\s*auto/u);
    expect(text).toMatch(/max-inline-size:\s*100%/u);
    expect(text).toMatch(/@media \(prefers-reduced-motion: no-preference\)/u);
    // Every transition sits inside that query, so a reduced-motion preference removes the motion.
    const reducedIndex = text.indexOf("@media (prefers-reduced-motion: no-preference)");
    for (const match of text.matchAll(/transition:/gu)) {
      expect(match.index ?? 0).toBeGreaterThan(reducedIndex);
    }
    for (const selector of [".secondaryButton", ".textarea", ".link"]) {
      const block = blocksOf(text).find((entry) =>
        entry.selector.split(",").map((part) => part.trim()).includes(selector),
      );
      expect(block, selector).toBeDefined();
      expect(block?.body).toContain("min-block-size: var(--roleward-target-min)");
    }
    // The two columns sit side by side only where there is room, so a 375 px viewport reads the base
    // one-column rules and the phone case is the unqualified one.
    expect(text).toMatch(/@media \(min-width: 48rem\)/u);
  });

  it("test_the_page_is_reached_at_the_address_the_route_table_publishes", async () => {
    // Arrange: the page mounted through the application's own route table rather than directly, so
    // the address, the session guard and the journey resolver are all the shipped ones.
    vi.stubGlobal("fetch", stubFetch(pageStubs({ requests: [] })));
    const router = renderRoute("/app/journey/path");

    // Act
    const heading = await screen.findByRole("heading", { level: 1, name: "Your path and progress" });

    // Assert: the address resolves this page and is not redirected elsewhere.
    expect(router.state.location.pathname).toBe("/app/journey/path");
    expect(heading).toBeDefined();
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
  });
});
