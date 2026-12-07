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
import { STEP_STATE_NOTES } from "./pathView";

/**
 * Page tests for the path and progress page.
 *
 * Every value here is invented: the identifiers are synthetic, the steps describe an invented
 * preparation, and the evidence and objective identifiers name no real record. The routes are stubbed
 * at the `fetch` boundary only — no module of the page is mocked — so an assertion is about what the
 * page does with documents in the envelope the contract publishes.
 *
 * The named cases are the card's acceptance: the ordered steps as one list of cards with their kind,
 * prerequisites, state and action, the next step with its kind, state and the fold's own reason, a
 * step state and a skill state shown in two separate places, the three metric groups kept apart, a
 * demonstrated skill linking the evidence that proved it, `needs_review` as its own state and never
 * demonstrated, a validation step's skip form opened from its own disclosure, the raw identifiers
 * kept inside a labelled disclosure, a prerequisite linking the card it names, one state sentence
 * rather than two, and the change panel after the steps with its preview, decline and approval.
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

/** Change-preview address for the synthetic journey; the page's only write besides a skip. */
const PREVIEW_PATH = `/api/v1/journeys/${JOURNEY_SEGMENT}/path/preview-change`;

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

/** Rubric the fixture change preview says the change touches. */
const RUBRIC_ONE = "rubric:0190f420-5000-7000-8000-abcdefabcdef";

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

/**
 * Builds the fixture change preview, taken against the fixture path's own version.
 *
 * The document is the one the preview route publishes: the version the preview was computed from, the
 * keys it would add, remove and reorder, the minute delta and the evidence and rubric records the
 * change touches. Nothing in it is applied; the preview writes no record.
 * @returns The preview document.
 */
function fixturePreview(): Record<string, unknown> {
  return {
    schema_version: 1,
    expected_path_version: 3,
    added: [`${SKILL_QUERY}:learn`],
    removed: [],
    reordered: [],
    minutes_delta: 60,
    affected_evidence_ids: [EVIDENCE_ONE],
    affected_rubric_ids: [RUBRIC_ONE],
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
  /** Unmounts the page, so one case can mount a second fixture without two pages in the document. */
  readonly unmount: () => void;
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
      path: PREVIEW_PATH,
      method: "POST",
      respond: (request) => {
        answers.requests.push(request);
        return jsonResponse(200, successBody(fixturePreview()));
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
  const { container, unmount } = render(
    <MemoryRouter>
      <AppProviders>
        <SessionProvider>
          <PathPage journeyId={JOURNEY_ID} />
        </SessionProvider>
      </AppProviders>
    </MemoryRouter>,
  );
  return { requests, container, unmount };
}

/**
 * Reads the page heading, which is the page's one `h1`.
 * @returns The heading element.
 */
async function pageHeading(): Promise<HTMLElement> {
  return await screen.findByRole("heading", { level: 1, name: "Your path and progress" });
}

/**
 * Waits for the steps region and returns it.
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
 * Reads the card of one step, found by the key its identifiers disclosure publishes.
 *
 * The visible card text names the step by its position and kind rather than by its key, so the card is
 * found through the disclosure it keeps that key in: every other match would be a coincidence of a
 * prerequisite link or of a state word.
 * @param stepKey Key of the step the card reports.
 * @returns The step's list item.
 */
async function stepCard(stepKey: string): Promise<HTMLLIElement> {
  const region = await stepsRegion();
  const list = within(region).getByRole("list", { name: "The steps of this path" });
  const found = await waitFor(() => {
    const card = [...list.children].find((entry) => publishedStepKey(entry) === stepKey);
    if (card === undefined) {
      throw new Error(`no card reports step ${stepKey}`);
    }
    return card;
  });
  if (!(found instanceof HTMLLIElement)) {
    throw new Error(`no card reports step ${stepKey}`);
  }
  return found;
}

/**
 * Reads the step key one card's identifiers disclosure publishes.
 * @param card Element to read the key from, which may be any element of the card.
 * @returns The key, or an empty string when the element is not a step card.
 */
function publishedStepKey(card: Element): string {
  const term = [...card.querySelectorAll("dt")].find(
    (entry) => (entry.textContent ?? "").trim() === "Step key" && entry.closest("details") !== null,
  );
  return (term?.nextElementSibling?.textContent ?? "").trim();
}

/**
 * Reads the text an element prints before any disclosure inside it is opened.
 *
 * A disclosure is closed until a reader opens it, so the text it holds is not text the reader has
 * been shown; cloning and removing the disclosures is the only way to see what the closed page says.
 * @param element Element to read, for example one step card.
 * @returns Its text with whitespace collapsed, and with every `details` subtree removed.
 */
function visibleText(element: Element): string {
  const copy = element.cloneNode(true);
  if (!(copy instanceof HTMLElement)) {
    throw new Error("the element could not be cloned");
  }
  for (const disclosure of [...copy.querySelectorAll("details")]) {
    disclosure.remove();
  }
  return (copy.textContent ?? "").replace(/\s+/gu, " ").trim();
}

/**
 * Opens one labelled disclosure inside an element, as a pointer click does.
 * @param scope Element the disclosure belongs to, for example one step card.
 * @param label Text of the disclosure's summary.
 * @returns The disclosure element, now open.
 */
function openDisclosure(scope: HTMLElement, label: string): HTMLDetailsElement {
  const summary = within(scope).getByText(label, { selector: "summary" });
  const disclosure = summary.closest("details");
  if (!(disclosure instanceof HTMLDetailsElement)) {
    throw new Error(`the ${label} summary is not inside a disclosure`);
  }
  fireEvent.click(summary);
  return disclosure;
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
    const list = within(region).getByRole("list", { name: "The steps of this path" });

    // Act: read the cards in the order the list renders them, by the position each prints.
    const cards = [...list.children];
    expect(cards.map((card) => publishedStepKey(card))).toEqual([
      STEP_LOGGING,
      STEP_IDEMPOTENCY,
      STEP_RETRY,
    ]);

    // Assert the path's own order, not an order the page sorted for itself.
    expect(cards.map((card) => visibleText(card).slice(0, 2))).toEqual(["1.", "2.", "3."]);

    // Each card states its kind of work, its prerequisites and its own recorded state.
    const assess = await stepCard(STEP_IDEMPOTENCY);
    expect(within(assess).getByText("Assess")).toBeDefined();
    expect(within(assess).getAllByText(STEP_LOGGING).length).toBeGreaterThan(0);
    expect(within(assess).getByText("Blocked")).toBeDefined();
    const validate = await stepCard(STEP_RETRY);
    expect(within(validate).getByText("Validate")).toBeDefined();
    expect(within(validate).getByText("Not started")).toBeDefined();
    // The validation is answered through the existing assessment step, which the card names.
    expect(
      within(validate).getByRole("link", { name: "Open the assessment step" }),
    ).toBeDefined();
    // The first step has no prerequisite, and the page says so instead of leaving the card blank.
    const first = await stepCard(STEP_LOGGING);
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
    // And the card it names carries the next-step label, so the list and the summary agree.
    const card = await stepCard(STEP_RETRY);
    expect(within(card).getByText("Next step")).toBeDefined();
  });

  it("test_a_step_state_and_a_skill_state_are_shown_in_separate_places", async () => {
    // Arrange: the fixture path has a done study step, and its skill is only practising.
    mount();
    const done = await doneColumn();
    const shown = await shownColumn();

    // Assert the recorded-work column is headed as recorded work, not as evidence.
    expect(within(done).getByRole("heading", { level: 2, name: "What you have done" })).toBeDefined();
    expect(within(done).getByText("Learning time")).toBeDefined();
    await progressSettled();
    const region = await stepsRegion();
    // The steps say, in words, that the state they report is the step's own and never the skill's.
    expect(within(region).getByText(/reports the step's own state, never the skill's/u)).toBeDefined();
    const logged = await stepCard(STEP_LOGGING);
    expect(within(logged).getByText("Done")).toBeDefined();
    expect(within(logged).getByText(/That is not a skill state/u)).toBeDefined();

    // Assert the skill panel reports the stored skill state for the very same skill.
    expect(within(shown).getByRole("heading", { level: 2, name: "What you have shown" })).toBeDefined();
    const practisingGroup = within(shown).getByText("Practising: 1 skill");
    const skillItem = practisingGroup.closest("li");
    if (!(skillItem instanceof HTMLLIElement)) {
      throw new Error("the practising group is not a list item");
    }
    expect(within(skillItem).getByText(SKILL_LOGGING)).toBeDefined();
    // The two answers differ, which is the whole point: a done step is not a demonstrated skill.
    expect(within(skillItem).queryByText("Done")).toBeNull();
    expect(within(logged).queryByText("Practising")).toBeNull();
  });

  it("test_the_summary_reports_time_activities_and_attempts_as_separate_metrics", async () => {
    // Arrange and act: the recorded-work column, whose every figure is its own term and definition.
    mount();
    const column = await doneColumn();

    // Assert each metric is separately named and separately valued.
    const terms = [...column.querySelectorAll("dt")].map((term) =>
      (term.textContent ?? "").trim(),
    );
    expect(terms).toEqual(["Learning time", "Activities completed", "Attempts", "Accepted judgements"]);
    expect(within(column).getByText(/135 of 540 estimated minutes/u)).toBeDefined();
    expect(within(column).getByText(/not a stopwatch/u)).toBeDefined();
    expect(within(column).getByText("3 of 12 planned activities.")).toBeDefined();
    expect(within(column).getByText(/5 recorded attempts/u)).toBeDefined();
    expect(within(column).getByText(/2 judgements that decided something/u)).toBeDefined();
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
    // Arrange and act: the demonstrated entry of the skill list.
    mount();
    const shown = await shownColumn();
    const group = within(shown).getByText("Demonstrated: 1 skill");
    const item = group.closest("li");
    if (!(item instanceof HTMLLIElement)) {
      throw new Error("the demonstrated group is not a list item");
    }

    // Assert the item cites both records, each as a link to its register entry on this page.
    const links = within(item).getAllByRole("link");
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
    // Arrange and act: the skill list, which reports the stored fold's own states.
    mount();
    const shown = await shownColumn();

    // Assert `needs_review` is its own entry, with its own words, and is not demonstrated.
    const group = within(shown).getByText("Needs review: 1 skill");
    const item = group.closest("li");
    if (!(item instanceof HTMLLIElement)) {
      throw new Error("the needs-review group is not a list item");
    }
    expect(within(item).getByText(/this is its own state/u)).toBeDefined();
    expect(within(item).getByText(/it is not demonstrated/u)).toBeDefined();
    expect(within(item).getByText(SKILL_IDEMPOTENCY)).toBeDefined();
    // It is not folded into "not assessed" either: no not-assessed entry renders at all.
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
    const card = await stepCard(STEP_RETRY);
    // The skip form is a labelled disclosure, so it is opened the way a reader opens it.
    const disclosure = openDisclosure(card, "Skip this validation step");
    const reason = within(disclosure).getByLabelText(
      `Why are you skipping ${STEP_RETRY}? You can leave this empty.`,
    );
    if (!(reason instanceof HTMLTextAreaElement)) {
      throw new Error("the skip reason is not a textarea");
    }

    // Act: type the learner's own reason and record the skip.
    fireEvent.change(reason, {
      target: { value: "  I have used retries in production and cannot show it here.  " },
    });
    fireEvent.click(within(card).getByRole("button", { name: "Skip this validation step" }));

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
    const refreshed = await stepCard(STEP_RETRY);
    await waitFor(() => {
      expect(within(refreshed).getByText("Skipped")).toBeDefined();
    });
    // The card prints the fold's own reason for the skip and does not add the fixed note beside it.
    expect(within(refreshed).getByText(/I have used retries in production/u)).toBeDefined();
    expect(within(refreshed).queryByText(STEP_STATE_NOTES.skipped)).toBeNull();
    // A skipped step is not done, and the fold now names no next step at all.
    expect(within(refreshed).queryByText("Done")).toBeNull();
    const next = await screen.findByRole("region", { name: "What to work on next" });
    expect(within(next).getByText("The fold names no next step.")).toBeDefined();
  });

  it("test_a_skip_with_no_stated_reason_records_the_fixed_sentence", async () => {
    // Arrange: the reason control is left empty, which the contract still requires a reason for.
    const page = mount();
    await progressSettled();
    const card = await stepCard(STEP_RETRY);
    openDisclosure(card, "Skip this validation step");

    // Act: record the skip without typing anything.
    fireEvent.click(within(card).getByRole("button", { name: "Skip this validation step" }));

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
    // Arrange and act: the blocked assessment card and the fold's own reason for it.
    mount();
    await progressSettled();
    const card = await stepCard(STEP_IDEMPOTENCY);

    // Assert the card reads blocked, states why once, and never claims the work finished.
    expect(within(card).getByText("Blocked")).toBeDefined();
    expect(within(card).getByText(/its prerequisite steps are done or skipped/u)).toBeDefined();
    // One state sentence: the fold's reason replaces the fixed note rather than joining it.
    expect(within(card).queryByText(STEP_STATE_NOTES.blocked)).toBeNull();
    expect(within(card).queryByText("Done")).toBeNull();
    // An assessment step carries no skip control: only a validate step is skippable from this page.
    expect(within(card).queryByRole("button")).toBeNull();
    expect(
      within(card).getByText(/Only a validation step can be skipped from this page\./u),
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

  it("test_the_next_step_names_its_kind_state_and_reason_and_offers_only_a_supported_link", async () => {
    // Arrange: the fold names the validation step next, which is answered at the assessment step.
    const validation = mount();
    const region = await screen.findByRole("region", { name: "What to work on next" });
    await progressSettled();

    // Assert the panel names the step by position, kind and state, and prints the fold's reason once.
    expect(within(region).getByText("3.")).toBeDefined();
    expect(within(region).getByText("Validate")).toBeDefined();
    expect(within(region).getByText("Not started")).toBeDefined();
    expect(within(region).getAllByText(/no earlier step is actionable/u)).toHaveLength(1);
    // One state sentence: the panel repeats the fold's reason rather than adding the fixed note.
    expect(within(region).queryByText(STEP_STATE_NOTES.not_started)).toBeNull();

    // The raw key is readable inside the labelled disclosure and nowhere in the closed panel.
    expect(region.querySelector("details")?.textContent ?? "").toContain(STEP_RETRY);
    expect(visibleText(region)).not.toContain(STEP_RETRY);

    // Exactly one link, and it is the destination a validation is answered at.
    const links = within(region).getAllByRole("link");
    expect(links).toHaveLength(1);
    expect(links[0]?.textContent).toBe("Open the assessment step");
    expect(links[0]?.getAttribute("href")).toBe("/app/journey/assessment");
    validation.unmount();

    // Arrange: the fold names the assessment step next, whose kind the plan schedules.
    const assessment = mount({
      progress: () =>
        jsonResponse(
          200,
          successBody({
            schema_version: 1,
            progress_check: { ...fixtureFold(), next_step: STEP_IDEMPOTENCY },
            progress_report: fixtureReport(),
          }),
        ),
    });
    const planRegion = await screen.findByRole("region", { name: "What to work on next" });
    await progressSettled();

    // Assert the panel offers the plan instead, and the minute hint the path published for the step.
    const planLinks = within(planRegion).getAllByRole("link");
    expect(planLinks).toHaveLength(1);
    expect(planLinks[0]?.textContent).toBe("Open your plan");
    expect(planLinks[0]?.getAttribute("href")).toBe("/app/journey/plan");
    expect(within(planRegion).getByText(/45 estimated minutes/u)).toBeDefined();
    assessment.unmount();

    // Arrange: a fold that names no step at all, which is an answer rather than an error.
    const none = mount({
      progress: () =>
        jsonResponse(
          200,
          successBody({
            schema_version: 1,
            progress_check: {
              ...fixtureFold(),
              next_step: null,
              reason: "every step of this path is either done, skipped or blocked.",
            },
            progress_report: fixtureReport(),
          }),
        ),
    });
    const noneRegion = await screen.findByRole("region", { name: "What to work on next" });
    await progressSettled();

    // Assert it says so, and renders no link rather than one it cannot support.
    expect(within(noneRegion).getByText("The fold names no next step.")).toBeDefined();
    expect(within(noneRegion).queryAllByRole("link")).toHaveLength(0);
    none.unmount();
  });

  it("test_the_steps_are_one_ordered_list_with_state_prerequisites_and_action_in_one_card", async () => {
    // Arrange: the fixture path, whose second and third steps both wait on the first.
    mount();
    await progressSettled();
    const region = await stepsRegion();
    const list = within(region).getByRole("list", { name: "The steps of this path" });

    // Assert the steps are one ordered list whose items are the cards, not table rows.
    expect(list.tagName).toBe("OL");
    expect([...list.children]).toHaveLength(3);
    expect(region.querySelector("table")).toBeNull();

    // Assert each card carries its own position, kind, state, prerequisites and action.
    const [first, second, third] = [...list.children].map((card) => {
      if (!(card instanceof HTMLLIElement)) {
        throw new Error("a step is not a list item");
      }
      return card;
    });
    if (first === undefined || second === undefined || third === undefined) {
      throw new Error("the path rendered fewer than three cards");
    }
    expect(visibleText(first)).toContain("1. Learn Done");
    expect(visibleText(second)).toContain("2. Assess Blocked");
    expect(visibleText(third)).toContain("3. Validate Not started");
    expect(within(second).getByText("After 1. Learn (Done)")).toBeDefined();
    expect(within(third).getByText("After 1. Learn (Done)")).toBeDefined();
    expect(
      within(third).getByText("Skip this validation step", { selector: "summary" }),
    ).toBeDefined();
    expect(
      within(second).getByText(/Only a validation step can be skipped from this page\./u),
    ).toBeDefined();
  });

  it("test_a_validate_step_opens_its_skip_form_from_a_labelled_disclosure", async () => {
    // Arrange: the validation step, whose skip form is a labelled disclosure.
    mount();
    await progressSettled();
    const card = await stepCard(STEP_RETRY);
    const summary = within(card).getByText("Skip this validation step", { selector: "summary" });
    const disclosure = summary.closest("details");
    if (!(disclosure instanceof HTMLDetailsElement)) {
      throw new Error("the skip control is not inside a disclosure");
    }
    expect(disclosure.open).toBe(false);
    // The form sits inside the disclosure rather than loose in the card.
    const field = within(card).getByLabelText(
      `Why are you skipping ${STEP_RETRY}? You can leave this empty.`,
    );
    expect(disclosure.contains(field)).toBe(true);

    // Act: open the disclosure, as a reader does before typing a reason.
    fireEvent.click(summary);

    // Assert it opened and that the reason field and the button are the ones inside it.
    expect(disclosure.open).toBe(true);
    expect(within(disclosure).getByRole("textbox")).toBe(field);
    expect(within(disclosure).getByRole("button", { name: "Skip this validation step" })).toBeDefined();
    // Only a validation step carries the form.
    const first = await stepCard(STEP_LOGGING);
    expect(within(first).queryByText("Skip this validation step", { selector: "summary" })).toBeNull();
  });

  it("test_the_raw_step_key_skill_and_activity_identifiers_sit_in_a_labelled_disclosure", async () => {
    // Arrange: the assessment step, whose identifiers are published inside its own disclosure.
    mount();
    await progressSettled();
    const card = await stepCard(STEP_IDEMPOTENCY);
    const activity = "activity:0190f420-4000-7000-8000-abcdefabcdef";

    // Assert the closed card names the step by position and kind, never by its identifiers.
    const closed = visibleText(card);
    expect(closed).toContain("2. Assess Blocked");
    expect(closed).toContain("After 1. Learn (Done)");
    // The only key the closed card prints is the one the fold's own reason quotes; the identifiers the
    // page holds for the step stay inside a disclosure until the reader opens it.
    expect(closed.match(/skill:api-idempotency:assess/gu) ?? []).toHaveLength(1);
    expect(closed).not.toContain(activity);
    expect(card.querySelector("details")?.textContent ?? "").toContain(activity);

    // Act: open the labelled disclosure.
    const disclosure = openDisclosure(card, "Step key and identifiers");

    // Assert it is labelled, open, and holds the step key, the skill, the activity and the minutes.
    expect(disclosure.open).toBe(true);
    expect(within(disclosure).getByText("Step key")).toBeDefined();
    expect(within(disclosure).getByText(STEP_IDEMPOTENCY)).toBeDefined();
    expect(within(disclosure).getByText(SKILL_IDEMPOTENCY)).toBeDefined();
    expect(within(disclosure).getByText(activity)).toBeDefined();
    expect(within(disclosure).getByText("45 estimated minutes.")).toBeDefined();
    // The prerequisite key it was published with is readable there as well.
    expect(within(disclosure).getByText(STEP_LOGGING)).toBeDefined();
  });

  it("test_a_prerequisite_links_to_the_card_of_the_step_it_names", async () => {
    // Arrange and act: the assessment step's prerequisite, rendered as a link rather than a raw key.
    mount();
    await progressSettled();
    const card = await stepCard(STEP_IDEMPOTENCY);
    const link = within(card).getByRole("link", { name: "After 1. Learn (Done)" });
    const href = link.getAttribute("href") ?? "";

    // Assert the link is a fragment naming a card that exists, not an invented address.
    expect(href.startsWith("#")).toBe(true);
    expect(href).not.toContain(STEP_LOGGING);
    const target = document.getElementById(href.slice(1));
    expect(target).not.toBeNull();
    if (target === null) {
      return;
    }

    // Assert the target is the card of the step the key named: position 1, state Done.
    expect(target.tagName).toBe("LI");
    expect(publishedStepKey(target)).toBe(STEP_LOGGING);
    expect(visibleText(target).startsWith("1.")).toBe(true);
    expect(within(target).getByText("Done")).toBeDefined();
    // The raw key stays in that card's disclosure rather than in the link text.
    expect(target.textContent ?? "").toContain(STEP_LOGGING);
  });

  it("test_the_state_sentence_is_not_repeated_when_the_fold_reason_is_the_state_note", async () => {
    // Arrange: a fold whose reason for the done step is exactly the note the page holds for `done`.
    mount({
      progress: () =>
        jsonResponse(
          200,
          successBody({
            schema_version: 1,
            progress_check: {
              ...fixtureFold(),
              steps: fixtureFold().steps.map((entry) =>
                entry.step_key === STEP_LOGGING
                  ? { ...entry, state: "done", reason: STEP_STATE_NOTES.done }
                  : entry,
              ),
            },
            progress_report: fixtureReport(),
          }),
        ),
    });
    await progressSettled();

    // Act: read the card's closed text and count the sentence it prints.
    const done = await stepCard(STEP_LOGGING);
    const printed = visibleText(done);

    // Assert the sentence appears once, not once as the note and again as the fold's reason.
    expect(printed.split(STEP_STATE_NOTES.done)).toHaveLength(2);

    // Assert the blocked step prints the fold's reason instead of the note beside it.
    const blocked = await stepCard(STEP_IDEMPOTENCY);
    expect(visibleText(blocked)).toContain("its prerequisite steps are done or skipped");
    expect(within(blocked).queryByText(STEP_STATE_NOTES.blocked)).toBeNull();
  });

  it("test_the_page_has_no_table_or_rule_that_can_widen_a_375_px_viewport", async () => {
    // Arrange: the page as it renders, and the stylesheet it is written to.
    const { container } = mount();
    await pageHeading();
    await progressSettled();
    const steps = await stepsRegion();

    // Assert nothing on the page sets a width or a position by hand, so no rule can pin it wider than
    // the viewport.
    const page = screen.getByRole("region", { name: "Your path and progress" });
    expect(page.querySelectorAll("[style]")).toHaveLength(0);
    expect(container.querySelectorAll("[style]")).toHaveLength(0);

    // The steps are one list, not a table: nothing under the steps heading can be wider than its
    // column, so the state and the action are where the reader already is.
    expect(steps.querySelectorAll("table")).toHaveLength(0);
    expect(within(steps).getByRole("list", { name: "The steps of this path" })).toBeDefined();

    // The steps come before the recorded progress, so no pan is needed to reach them first.
    const done = await doneColumn();
    const shown = await shownColumn();
    expect(
      (steps.compareDocumentPosition(done) & Node.DOCUMENT_POSITION_FOLLOWING) !== 0,
    ).toBe(true);
    expect((done.compareDocumentPosition(shown) & Node.DOCUMENT_POSITION_FOLLOWING) !== 0).toBe(true);

    // One `h1`, and every heading below it is a real level of the outline.
    expect(page.querySelectorAll("h1")).toHaveLength(1);
    const levels = [...page.querySelectorAll("h1, h2, h3")].map((heading) =>
      Number(heading.tagName.slice(1)),
    );
    expect(levels[0]).toBe(1);
    expect(levels.every((level, index) => index === 0 || level - (levels[index - 1] ?? 1) <= 1)).toBe(
      true,
    );

    // Assert the stylesheet's own rules: no fixed pixel width, a one-column base layout, no table and
    // no minimum inline size above the 20 rem bound, and every control at the 44 px minimum target.
    const css = await readStylesheet();
    expect(css).not.toBeNull();
    const text = css ?? "";
    expect(text).not.toMatch(/[^-]width:\s*\d+px/u);
    expect(text).toMatch(/flex-direction:\s*column/u);
    expect((text.match(/min-width:\s*0/gu) ?? []).length).toBeGreaterThanOrEqual(4);
    expect(text).not.toMatch(/overflow-x/u);
    expect(blocksOf(text).some((entry) => /(^|[^a-z-])table/u.test(entry.selector))).toBe(false);
    for (const match of text.matchAll(/min-inline-size:\s*([\d.]+)rem/gu)) {
      expect(Number(match[1])).toBeLessThanOrEqual(20);
    }
    expect(text).toMatch(/@media \(prefers-reduced-motion: no-preference\)/u);
    // Every transition sits inside that query, so a reduced-motion preference removes the motion.
    const reducedIndex = text.indexOf("@media (prefers-reduced-motion: no-preference)");
    for (const match of text.matchAll(/transition:/gu)) {
      expect(match.index ?? 0).toBeGreaterThan(reducedIndex);
    }
    // Every control, the disclosures included, keeps the 44 px minimum target.
    for (const selector of [".secondaryButton", ".textarea", ".link", ".summary"]) {
      const block = blocksOf(text).find((entry) =>
        entry.selector.split(",").map((part) => part.trim()).includes(selector),
      );
      expect(block, selector).toBeDefined();
      expect(block?.body).toContain("min-block-size: var(--roleward-target-min)");
    }
    // Every summary also draws its own visible focus ring, two pixels off the glyphs.
    const focusBlock = blocksOf(text).find((entry) =>
      entry.selector.split(",").map((part) => part.trim()).includes(".summary:focus-visible"),
    );
    expect(focusBlock?.body).toContain("outline: 2px solid var(--roleward-focus)");
    expect(focusBlock?.body).toContain("outline-offset: 2px");
    // The progress panels sit side by side only where there is room, so a 375 px viewport reads the
    // base one-column rules and the phone case is the unqualified one.
    expect(text).toMatch(/@media \(min-width: 48rem\)/u);
  });

  it("test_the_change_panel_follows_the_steps_and_keeps_its_preview_decline_and_approval", async () => {
    // Arrange: the settled page, in the order a reader meets it.
    const page = mount();
    await progressSettled();
    const steps = await stepsRegion();
    const done = await doneColumn();
    const shown = await shownColumn();
    const change = await screen.findByRole("region", { name: "Change this path" });
    const evidence = await screen.findByRole("region", { name: "Evidence cited on this page" });
    const provenance = await screen.findByRole("region", {
      name: "How these two documents were read",
    });

    // Assert the change panel follows the steps and the recorded progress, and nothing follows it
    // except the evidence register and the provenance.
    const follows = (before: HTMLElement, after: HTMLElement): boolean =>
      (before.compareDocumentPosition(after) & Node.DOCUMENT_POSITION_FOLLOWING) !== 0;
    expect(follows(steps, done)).toBe(true);
    expect(follows(done, shown)).toBe(true);
    expect(follows(shown, change)).toBe(true);
    expect(follows(change, evidence)).toBe(true);
    expect(follows(evidence, provenance)).toBe(true);

    // Act: preview a change, which asks the server for a difference and writes nothing.
    fireEvent.change(within(change).getByLabelText("Minutes per week you now have"), {
      target: { value: "180" },
    });
    fireEvent.click(within(change).getByRole("button", { name: "Preview the change" }));
    expect(
      await within(change).findByRole("button", { name: "Approve this change" }),
    ).toBeDefined();

    // Assert the panel keeps its own controls and that declining sends nothing at all.
    expect(within(change).getByRole("button", { name: "Decline" })).toBeDefined();
    fireEvent.click(within(change).getByRole("button", { name: "Decline" }));
    expect(within(change).queryByRole("button", { name: "Approve this change" })).toBeNull();
    expect(
      page.requests
        .filter((request) => request.method === "POST")
        .map((request) => request.url),
    ).toEqual([PREVIEW_PATH]);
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
