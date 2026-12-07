import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import axe from "axe-core";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AppProviders } from "../../app/providers";
import type { Goal, GoalTemplate, GoalTemplateCatalog } from "../../api/goal";
import type { GoalGap } from "../../api/goalGap";
import {
  failureBody,
  jsonResponse,
  JOURNEY_ID,
  SESSION_VIEW,
  stubFetch,
  successBody,
} from "../../test/apiStubs";
import type { ApiStub, StubbedRequest } from "../../test/apiStubs";
import { renderRoute } from "../../test/renderRoute";
import { SessionProvider } from "../auth/SessionProvider";
import { GoalPage } from "./GoalPage";
import { evidenceAnchorId } from "./goalView";

/**
 * Page tests for the goal and gap page.
 *
 * Every value here is invented: identifiers are synthetic, the two templates describe an invented
 * preparation, and the requirement, evidence and objective identifiers name no real record. The
 * routes are stubbed at the `fetch` boundary only — no module of the page is mocked — so an assertion
 * is about what the page does with a document in the envelope the contract publishes.
 *
 * The nine named cases are the card's acceptance: the three answers a goal needs, the advert and CV
 * reaching the journey's own intake routes, an unanalysed advert showing template targets with the
 * requirement basis named as absent, a project goal's reviewed template targets, `not_covered` stated
 * plainly with nothing saved, the expected version travelling with a save and surviving a stale
 * refusal, the gap grouped by basis and state with its evidence linked, a self-reported row labelled
 * and never demonstrated, and an unreadable gap reported instead of blank rows.
 *
 * Three further cases hold this card's reading order. One proves the goal, its targets and the gap
 * come before both intake forms; one proves a failed save that is not stale keeps every answer and
 * names the typed code, which is the Verify clause no case had proved; and one proves the intake is
 * one labelled, folded disclosure while the four states and every employer-requirement sentence stay
 * readable without opening it.
 *
 * Two further cases hold the interface's other two promises. One scans the whole rendered page with
 * axe at every impact, and one holds the phone-width layout rules the page is written to — the live
 * 375 px measurement itself belongs to the Playwright suite (`tests/e2e/i2-i4-mobile.spec.ts`), which
 * is where this repository measures a document's `scrollWidth`.
 *
 * No percentage, score, mastery claim or completion total may appear anywhere on the page, and one
 * case asserts that absence rather than trusting it.
 */

/** Encoded journey segment, built the way the API modules build it. */
const JOURNEY_SEGMENT = encodeURIComponent(JOURNEY_ID);

/** Goal read and write path for the synthetic journey. */
const GOAL_PATH = `/api/v1/journeys/${JOURNEY_SEGMENT}/goal`;

/** Gap read path for the synthetic journey. */
const GAP_PATH = `/api/v1/journeys/${JOURNEY_SEGMENT}/goal-gap`;

/** The reviewed template catalogue path. */
const TEMPLATES_PATH = "/api/v1/goal-templates";

/** The journey's own input collection, which the advert and the CV are saved through. */
const INPUTS_PATH = `/api/v1/journeys/${JOURNEY_SEGMENT}/inputs`;

/** The session route the shell reads before any page renders. */
const SESSION_PATH = "/api/v1/auth/session";

/** One role target's canonical skill. */
const SKILL_EMPLOYER = "skill:structured-logging";

/** One role target's canonical skill, reported as missing by the gap. */
const SKILL_MISSING = "skill:api-idempotency";

/** A learner-added target's canonical skill. */
const SKILL_LEARNER = "skill:sql-query-indexing";

/** The skill the learner claims and nothing has validated. */
const SKILL_CLAIMED = "skill:http-retry-with-backoff";

/** Evidence the gap cites for the employer requirement. */
const EVIDENCE_ONE = "evidence:0190f420-1000-7000-8000-abcdefabcdef";

/** Second evidence record the gap cites for the same requirement. */
const EVIDENCE_TWO = "evidence:0190f420-2000-7000-8000-abcdefabcdef";

/** The employer requirement behind the first target. */
const REQUIREMENT_ONE = "requirement:0190f420-3000-7000-8000-abcdefabcdef";

/** The employer requirement behind the second target. */
const REQUIREMENT_TWO = "requirement:0190f420-4000-7000-8000-abcdefabcdef";

/** The saved job snapshot the role goal names. */
const SNAPSHOT_REF = "source:0190f420-5000-7000-8000-abcdefabcdef";

/** A goal title the tests type, which is also what a stale refusal must keep on screen. */
const TYPED_TITLE = "Backend service engineer, autumn";

/** A goal outcome the tests type. */
const TYPED_OUTCOME = "Design, ship and operate one documented HTTP service.";

/** The reviewed role template the page shows while no advert analysis exists. */
const ROLE_TEMPLATE: GoalTemplate = {
  schema_version: 1,
  slug: "backend-service-api",
  type: "role",
  title: "Backend service API engineer",
  summary: "Reviewed preparation advice for a backend HTTP service role.",
  document_version: 1,
  targets: [
    {
      schema_version: 1,
      skill_id: "skill:rest-resource-modelling",
      priority: "essential",
      depth: "explain and apply",
      rationale: "A predictable HTTP surface is the template's first requirement.",
    },
    {
      schema_version: 1,
      skill_id: "skill:api-idempotency",
      priority: "desirable",
      depth: "apply",
      rationale: "Retries make idempotency a daily concern.",
    },
  ],
};

/** The reviewed project template a project goal is built from. */
const PROJECT_TEMPLATE: GoalTemplate = {
  schema_version: 1,
  slug: "observable-service-project",
  type: "project",
  title: "An observable service project",
  summary: "Reviewed preparation advice for building one small instrumented service.",
  document_version: 2,
  targets: [
    {
      schema_version: 1,
      skill_id: "skill:structured-logging",
      priority: "essential",
      depth: "apply",
      rationale: "The project is only observable if its logs are structured.",
    },
  ],
};

/** The reviewed catalogue both template reads answer with. */
const CATALOG: GoalTemplateCatalog = {
  schema_version: 1,
  document_version: 2,
  templates: [ROLE_TEMPLATE, PROJECT_TEMPLATE],
};

/** The role goal the default stub answers with, carrying one employer and one learner target. */
const READY_GOAL: Goal = {
  schema_version: 1,
  type: "role",
  title: "Backend service engineer",
  outcome: "Design, ship and operate one documented HTTP service.",
  job_snapshot_ref: SNAPSHOT_REF,
  template_slug: null,
  template_version: null,
  graph_version: "knowledge-graph/v1",
  version: 3,
  targets: [
    {
      schema_version: 1,
      skill_id: SKILL_EMPLOYER,
      basis: "job_requirement",
      priority: "essential",
      depth: "apply",
      learner_action: null,
      source_ref: REQUIREMENT_ONE,
      source_version: 2,
    },
    {
      schema_version: 1,
      skill_id: SKILL_MISSING,
      basis: "job_requirement",
      priority: "desirable",
      depth: "apply",
      learner_action: null,
      source_ref: REQUIREMENT_TWO,
      source_version: 1,
    },
    {
      schema_version: 1,
      skill_id: SKILL_LEARNER,
      basis: "learner_added",
      priority: "uncertain",
      depth: "explain",
      learner_action: "Index one query and explain the plan.",
      source_ref: null,
      source_version: null,
    },
  ],
};

/**
 * The role goal an unanalysed advert leaves behind: saved, naming its snapshot, with no target.
 *
 * This is the honest intermediate state the card names: a saved advert whose analysis has not
 * committed requirements derives no target, and the page must not fill that with an invented one.
 */
const UNANALYSED_GOAL: Goal = {
  ...READY_GOAL,
  targets: [],
};

/** The gap the default stub answers with: one employer basis, four states, a learner addition. */
const READY_GAP: GoalGap = {
  schema_version: 1,
  goal_version: 3,
  graph_version: "knowledge-graph/v1",
  profile_version: 4,
  policy_version: "evidence-policy/v1",
  watermark: 58,
  target_count: 3,
  evidenced_count: 1,
  missing_count: 1,
  unknown_count: 0,
  self_reported_count: 1,
  items: [
    {
      schema_version: 1,
      skill_id: SKILL_EMPLOYER,
      basis: "job_requirement",
      state: "evidenced",
      evidence_ids: [EVIDENCE_ONE, EVIDENCE_TWO],
      objective_ids: [],
      reason: "Two accepted records cover this at the depth the target asks for.",
    },
    {
      schema_version: 1,
      skill_id: SKILL_MISSING,
      basis: "job_requirement",
      state: "missing",
      evidence_ids: [],
      objective_ids: [],
      reason: "No accepted work covers this at the depth the target asks for.",
    },
    {
      schema_version: 1,
      skill_id: SKILL_CLAIMED,
      basis: "role_template",
      state: "self_reported",
      evidence_ids: [],
      objective_ids: [],
      reason: "You claim this skill and nothing has checked it yet.",
    },
  ],
};

/** What one mounted page reads, so a test can vary one route at a time. */
type PageAnswers = {
  /** Answer of the goal read; the default is the ready role goal. */
  readonly goal?: () => Response;
  /** Answer of the gap read; the default is the ready gap. */
  readonly gap?: () => Response;
  /** Answer of the template read; the default is the reviewed catalogue. */
  readonly templates?: () => Response;
  /** Answer of a goal write; the default commits a new goal version. */
  readonly write?: (request: StubbedRequest) => Response;
};

/** Every request the page sent, in order, so a test can assert what was not sent as well. */
type Recorder = {
  readonly requests: StubbedRequest[];
};

/**
 * Reads one recorded request's body as an object.
 * @param request Recorded request whose body is inspected.
 * @returns The parsed body, which the assertions read member by member.
 */
function bodyOf(request: StubbedRequest): Record<string, unknown> {
  return request.body as Record<string, unknown>;
}

/**
 * Builds the stub table one mounted page reads from.
 * @param answers Overrides for the routes a test varies, and the recorder requests are kept in.
 * @returns The stub table `stubFetch` matches by method and path.
 */
function pageStubs(answers: PageAnswers & Recorder): readonly ApiStub[] {
  return [
    { path: SESSION_PATH, respond: () => jsonResponse(200, successBody(SESSION_VIEW)) },
    {
      path: TEMPLATES_PATH,
      respond: (request) => {
        answers.requests.push(request);
        return answers.templates?.() ?? jsonResponse(200, successBody(CATALOG));
      },
    },
    {
      path: GOAL_PATH,
      respond: (request) => {
        answers.requests.push(request);
        return answers.goal?.() ?? jsonResponse(200, successBody(READY_GOAL));
      },
    },
    {
      path: GOAL_PATH,
      method: "POST",
      respond: (request) => {
        answers.requests.push(request);
        if (answers.write !== undefined) {
          return answers.write(request);
        }
        const body = bodyOf(request);
        const title = typeof body.title === "string" ? body.title : READY_GOAL.title;
        const outcome = typeof body.outcome === "string" ? body.outcome : READY_GOAL.outcome;
        const type = body.type === "project" || body.type === "new_stack" ? body.type : "role";
        return jsonResponse(
          200,
          successBody({
            ...READY_GOAL,
            type,
            title,
            outcome,
            version: READY_GOAL.version + 1,
          }),
        );
      },
    },
    {
      path: GAP_PATH,
      respond: (request) => {
        answers.requests.push(request);
        return answers.gap?.() ?? jsonResponse(200, successBody(READY_GAP));
      },
    },
    {
      path: INPUTS_PATH,
      method: "POST",
      respond: (request) => {
        answers.requests.push(request);
        return savedInput(request);
      },
    },
  ];
}

/**
 * Answers one saved advert or experience text with the snapshot the intake route commits.
 * @param request Recorded save, whose body decides the title and kind.
 * @returns The success envelope carrying the committed snapshot.
 */
function savedInput(request: StubbedRequest): Response {
  const body = request.body as Record<string, unknown>;
  const kind = typeof body.kind === "string" ? body.kind : "job_text";
  return jsonResponse(
    201,
    successBody({
      schema_version: 1,
      source_id: SNAPSHOT_REF,
      version: 1,
      kind,
      title: kind === "job_text" ? "Pasted job advert" : "Pasted experience",
      publisher: null,
      applicability: "the job this journey targets",
      locator: `paste:${JOURNEY_ID}`,
      content_hash: "0".repeat(64),
      byte_count: 120,
      created_at: "2026-12-04T10:14:00Z",
      replayed: false,
    }),
  );
}

/** One mounted page and the record of what it asked for. */
type Mounted = {
  /** Every request the page sent, in order. */
  readonly requests: StubbedRequest[];
  /** The rendered container, for structural assertions rather than role queries. */
  readonly container: HTMLElement;
};

/**
 * Mounts the page inside the shell's real providers with one stubbed fetch table.
 *
 * The page takes the journey identifier as a prop and reads no router state, so a test renders it
 * directly rather than through the application's route table, which one case below does assert.
 * @param answers Overrides for the routes a test varies.
 * @returns The recorder and the container the page rendered into.
 */
function mount(answers: PageAnswers = {}): Mounted {
  const requests: StubbedRequest[] = [];
  vi.stubGlobal("fetch", stubFetch(pageStubs({ ...answers, requests })));
  const { container } = render(
    <AppProviders>
      <SessionProvider>
        <GoalPage journeyId={JOURNEY_ID} />
      </SessionProvider>
    </AppProviders>,
  );
  return { requests, container };
}

/**
 * Reads the page heading, which is the page's one `h1`.
 * @returns The heading element.
 */
async function pageHeading(): Promise<HTMLElement> {
  return await screen.findByRole("heading", { level: 1, name: "Goal and gap" });
}

/**
 * Waits for the stored goal to be on screen and returns its region.
 * @returns The labelled goal region.
 */
async function goalRegion(): Promise<HTMLElement> {
  return await screen.findByRole("region", { name: "Your goal" });
}

/**
 * Waits for the gap report and returns its region.
 * @returns The labelled gap region.
 */
async function gapRegion(): Promise<HTMLElement> {
  return await screen.findByRole("region", { name: "The gap for this goal" });
}

/**
 * Waits for the editor the page opens on a journey with no goal.
 * @returns The labelled editor region.
 */
async function emptyEditor(): Promise<HTMLElement> {
  return await screen.findByRole("region", { name: "State your goal" });
}

/**
 * Reads one labelled text control.
 * @param label Accessible name of the control.
 * @returns The control element.
 */
function control(label: string): HTMLInputElement | HTMLTextAreaElement {
  const element = screen.getByLabelText(label);
  if (!(element instanceof HTMLInputElement) && !(element instanceof HTMLTextAreaElement)) {
    throw new Error(`${label} is not a text control`);
  }
  return element;
}

/**
 * Types one value into a labelled control.
 * @param label Accessible name of the control.
 * @param value Text to type.
 */
function typeInto(label: string, value: string): void {
  fireEvent.change(control(label), { target: { value } });
}

/**
 * Reads one labelled template choice.
 * @returns The select element.
 */
function templateSelect(): HTMLSelectElement {
  const element = screen.getByLabelText("Reviewed template");
  if (!(element instanceof HTMLSelectElement)) {
    throw new Error("Reviewed template is not a select");
  }
  return element;
}

/**
 * Reports whether one element comes before another in document order.
 * @param earlier The element expected first.
 * @param later The element expected after it.
 * @returns True when `earlier` precedes `later` in the rendered document.
 */
function precedes(earlier: HTMLElement, later: HTMLElement): boolean {
  return (earlier.compareDocumentPosition(later) & Node.DOCUMENT_POSITION_FOLLOWING) !== 0;
}

/**
 * The one member of Node's file-system module the layout check calls.
 *
 * The module name is held in a variable because the application's `tsconfig` types the browser build
 * only: a literal `import("node:fs")` would need Node's ambient types, which this package
 * deliberately does not install.
 */
const NODE_FILE_SYSTEM = "node:fs";

/**
 * Reads the module stylesheet this page is written to.
 *
 * The file is read from the test process rather than imported: a Vite CSS-module import resolves to
 * an object whose keys are the hashed class names, and the layout rules a phone width depends on are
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
    return reader.readFileSync(`${directory}/GoalPage.module.css`, "utf8");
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
  return [...css.matchAll(/([^{}]+)\{([^{}]*)\}/gu)].map((match) => ({
    selector: (match[1] ?? "").trim(),
    body: match[2] ?? "",
  }));
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("the goal and gap page", () => {
  it("test_the_page_asks_for_a_goal_type_title_and_outcome_before_saving", async () => {
    // Arrange: a journey with no goal, so the page opens its editor on empty answers.
    const page = mount({
      goal: () => jsonResponse(404, failureBody("NOT_FOUND", "No goal was recorded.")),
    });
    await pageHeading();
    const editor = await emptyEditor();

    // Act: submit without answering anything.
    fireEvent.click(within(editor).getByRole("button", { name: "Save this goal" }));

    // Assert one summary, focused, listing the three answers in document order.
    const summary = await screen.findByRole("alert");
    expect(document.activeElement).toBe(summary);
    const entries = within(summary).getAllByRole("link");
    expect(entries.map((entry) => entry.textContent)).toEqual([
      "Goal type: Choose the kind of goal you are preparing for.",
      "Short title: Enter a short title for your goal.",
      "What reaching it looks like: Say what reaching this goal looks like.",
    ]);
    // Each entry links to the control it is about, and no write was attempted.
    for (const entry of entries) {
      const href = entry.getAttribute("href") ?? "";
      expect(document.getElementById(href.slice(1))).not.toBeNull();
    }
    // The page read the reviewed templates and the goal, and it sent no write.
    expect(page.requests.map((request) => request.method)).toEqual(["GET", "GET"]);
    expect(page.requests.some((request) => request.method === "POST")).toBe(false);
    expect(
      screen.getByText("Your goal needs an answer before it can be saved."),
    ).toBeDefined();
  });

  it("test_a_role_goal_offers_the_advert_and_cv_through_the_journey_intake_routes", async () => {
    // Arrange
    const page = mount({
      goal: () => jsonResponse(404, failureBody("NOT_FOUND", "No goal was recorded.")),
    });
    await pageHeading();
    const editor = await emptyEditor();

    // Act: choose the role goal and read the provenance it offers.
    fireEvent.click(within(editor).getByRole("radio", { name: "A role I am preparing for" }));

    // Assert both intake controls belong to this page and say where they go.
    expect(within(editor).getByLabelText("Job advert text")).toBeDefined();
    expect(within(editor).getByLabelText("CV or experience text")).toBeDefined();
    expect(editor.textContent).toContain("saved to this journey");
    // No upload control is offered here: the existing journey intake routes carry the two texts.
    expect(within(editor).queryByLabelText(/choose a file/i)).toBeNull();

    // Act: save one advert through the journey's own input route. The control waits for the shell's
    // session, because the route needs its token, so the test waits for it to be enabled.
    typeInto("Job advert text", "Synthetic advert text for a service role.");
    const saveAdvert = within(editor).getByRole("button", {
      name: "Save the advert to this journey",
    });
    await waitFor(() => {
      expect(saveAdvert).toHaveProperty("disabled", false);
    });
    fireEvent.click(saveAdvert);



    // Assert the write went to the journey's input collection with the session's token.
    await waitFor(() => {
      expect(page.requests.filter((request) => request.method === "POST")).toHaveLength(1);
    });
    const saved = page.requests.find((request) => request.method === "POST");
    expect(saved?.url).toBe(INPUTS_PATH);
    expect(saved?.headers.get("X-CSRF-Token")).toBe(SESSION_VIEW.csrf_token);
    expect(saved?.headers.get("Idempotency-Key")).toBeTruthy();
    expect(bodyOf(saved as StubbedRequest).kind).toBe("job_text");
    // The page says the advert is saved and its requirements are not analysed yet.
    await screen.findByText(/The advert is saved/);
    expect(screen.getByText(/requirements have not been analysed yet/)).toBeDefined();
  });

  it("test_an_unanalysed_advert_shows_template_targets_and_names_the_missing_basis", async () => {
    // Arrange: the goal names its saved snapshot and carries no target, which is what an advert
    // whose analysis has not committed requirements leaves behind.
    mount({
      goal: () => jsonResponse(200, successBody(UNANALYSED_GOAL)),
      gap: () =>
        jsonResponse(
          200,
          successBody({
            ...READY_GAP,
            target_count: 0,
            evidenced_count: 0,
            missing_count: 0,
            unknown_count: 0,
            self_reported_count: 0,
            items: [],
          }),
        ),
    });
    await pageHeading();
    const targets = await screen.findByRole("region", { name: "What this goal asks for" });

    // Assert the absence is stated as the reason, never filled with a target.
    expect(targets.textContent).toContain("carries no target");
    expect(targets.textContent).toContain("nothing is invented");

    // Assert the reviewed role template's targets are shown under their own heading, labelled
    // inferred, and that the page never calls one an employer requirement.
    const inferred = await screen.findByRole("heading", {
      level: 3,
      name: /without a requirement basis/,
    });
    const region = inferred.closest("div");
    expect(region).not.toBeNull();
    const text = region?.textContent ?? "";
    expect(text).toContain("not employer requirements");
    expect(text).toContain("not something an employer asked for");
    for (const target of ROLE_TEMPLATE.targets) {
      expect(text).toContain(target.skill_id);
      expect(text).toContain(`Inferred, ${ROLE_TEMPLATE.title}`);
    }
    // The employer heading labels nothing here, because no target carries that basis.
    expect(screen.queryByRole("heading", { level: 3, name: "Employer requirement" })).toBeNull();
  });

  it("test_a_project_goal_offers_the_reviewed_template_targets", async () => {
    // Arrange
    const page = mount({
      goal: () => jsonResponse(404, failureBody("NOT_FOUND", "No goal was recorded.")),
    });
    await pageHeading();
    const editor = await emptyEditor();

    // Act: choose the project goal, which has no advert.
    fireEvent.click(within(editor).getByRole("radio", { name: "A project I want to build" }));
    typeInto("Short title", TYPED_TITLE);
    typeInto("What reaching it looks like", TYPED_OUTCOME);

    // Assert the picker offers only the reviewed templates of this goal's own type.
    const select = templateSelect();
    const offered = within(select)
      .getAllByRole("option")
      .map((option) => option.textContent);
    expect(offered).toEqual([
      "Choose a reviewed template",
      PROJECT_TEMPLATE.title,
    ]);
    // A project goal offers no advert and no CV, because its targets come from the template.
    expect(within(editor).queryByLabelText("Job advert text")).toBeNull();

    // Act: choose the template and read what it asks for.
    fireEvent.change(select, { target: { value: PROJECT_TEMPLATE.slug } });
    const shown = await screen.findByRole("heading", {
      level: 3,
      name: "What this template asks for",
    });
    const text = shown.closest("div")?.textContent ?? "";
    for (const target of PROJECT_TEMPLATE.targets) {
      expect(text).toContain(target.skill_id);
      expect(text).toContain(target.rationale);
    }
    expect(text).toContain("Document version 2");

    // Act: save the goal, which pins the template's own document version.
    fireEvent.click(within(editor).getByRole("button", { name: "Save this goal" }));

    // Assert the body names the reviewed template and its pinned version, and nothing else.
    await waitFor(() => {
      expect(page.requests.filter((request) => request.method === "POST")).toHaveLength(1);
    });
    const body = bodyOf(page.requests.find((request) => request.method === "POST") as StubbedRequest);
    expect(body.type).toBe("project");
    expect(body.template_slug).toBe(PROJECT_TEMPLATE.slug);
    expect(body.template_version).toBe(PROJECT_TEMPLATE.document_version);
    expect(body.expected_version).toBeNull();
    expect(body.job_snapshot_ref).toBeUndefined();
  });

  it("test_a_not_covered_goal_states_it_plainly_and_saves_nothing", async () => {
    // Arrange: the reviewed catalogue cannot cover the stored goal, which the route answers with an
    // explicit document rather than a failure.
    const page = mount({
      goal: () =>
        jsonResponse(
          200,
          successBody({
            state: "not_covered",
            reason: "The reviewed catalogue holds no template for this stack.",
          }),
        ),
    });
    await pageHeading();

    // Act
    const region = await screen.findByRole("region", {
      name: "The reviewed catalogue does not cover this goal",
    });

    // Assert it is stated as a state, with the server's reason and what a reader can do instead.
    expect(region.textContent).toContain(
      "The reviewed catalogue holds no template for this stack.",
    );
    expect(region.textContent).toContain("No target was invented for it");
    expect(region.textContent).toContain("Change this goal");
    // It is not an error banner, it offers no retry loop and it saved nothing.
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
    expect(page.requests.some((request) => request.method === "POST")).toBe(false);
    // No gap is derived for a goal the catalogue cannot cover, so the gap route is never read.
    expect(page.requests.some((request) => request.url === GAP_PATH)).toBe(false);
  });

  it("test_saving_carries_the_expected_version_and_keeps_edits_on_a_stale_refusal", async () => {
    // Arrange: the stored goal is version 3 and the server moves on to version 4 mid-edit.
    let writes = 0;
    const page = mount({
      write: () => {
        writes += 1;
        if (writes === 1) {
          return jsonResponse(
            409,
            failureBody("STALE_VERSION", "The goal moved on before this save.", {
              details: { expected_version: 3, actual_version: 4 },
            }),
          );
        }
        return jsonResponse(
          200,
          successBody({ ...READY_GOAL, title: TYPED_TITLE, outcome: TYPED_OUTCOME, version: 5 }),
        );
      },
    });
    await pageHeading();
    const stored = await goalRegion();
    expect(stored.textContent).toContain("Version 3");

    // Act: edit the stored goal and save it.
    fireEvent.click(within(stored).getByRole("button", { name: "Edit this goal" }));
    const editor = await screen.findByRole("region", { name: "Change your goal" });
    typeInto("Short title", TYPED_TITLE);
    fireEvent.click(within(editor).getByRole("button", { name: "Save this goal" }));

    // Assert the first write asserted the version the page read.
    await waitFor(() => {
      expect(page.requests.filter((request) => request.method === "POST")).toHaveLength(1);
    });
    const first = bodyOf(
      page.requests.filter((request) => request.method === "POST")[0] as StubbedRequest,
    );
    expect(first.expected_version).toBe(3);

    // Assert the refusal names both versions and keeps every edit on screen.
    const staleTitle = await screen.findByText("This goal moved on while you were editing it");
    const stalePanel = staleTitle.parentElement as HTMLElement;
    expect(stalePanel.textContent).toContain(
      "You read version 3 and the server now holds version 4.",
    );
    expect(stalePanel.textContent).toContain("every answer you typed is still on screen");
    // The same sentence is announced politely, so a screen reader hears the refusal once.
    expect(screen.getByRole("status").textContent).toContain("You read version 3");
    expect(control("Short title")).toHaveProperty("value", TYPED_TITLE);
    expect(control("What reaching it looks like")).toHaveProperty("value", TYPED_OUTCOME);

    // Act: state the same edits against the version the server now holds.
    fireEvent.click(
      screen.getByRole("button", { name: "State these edits against version 4" }),
    );

    // Assert the second write asserted that version and the save is announced politely.
    await waitFor(() => {
      expect(page.requests.filter((request) => request.method === "POST")).toHaveLength(2);
    });
    const second = bodyOf(
      page.requests.filter((request) => request.method === "POST")[1] as StubbedRequest,
    );
    expect(second.expected_version).toBe(4);
    expect(second.title).toBe(TYPED_TITLE);
    const status = await screen.findByText(/Your goal was saved as version 5\./);
    expect(status.getAttribute("role")).toBe("status");
  });

  it("test_the_goal_its_targets_and_the_gap_precede_both_intake_forms", async () => {
    // Arrange: a stored role goal, which is the page a learner reaches to review the gap.
    mount();
    await pageHeading();

    // Act: read the four regions the reading order is written against.
    const goal = await goalRegion();
    const targets = await screen.findByRole("region", { name: "What this goal asks for" });
    const gap = await gapRegion();
    const intake = await screen.findByRole("region", { name: "Your advert and experience" });

    // Assert: the goal, its targets and the gap all precede the region holding the intake forms.
    expect(precedes(goal, targets)).toBe(true);
    expect(precedes(targets, gap)).toBe(true);
    expect(precedes(gap, intake)).toBe(true);
    // Both forms live in that last region, so the order above holds for both of them at once.
    expect(intake.contains(screen.getByLabelText("Job advert text"))).toBe(true);
    expect(intake.contains(screen.getByLabelText("CV or experience text"))).toBe(true);
  });

  it("test_a_failed_save_keeps_every_answer_and_names_the_code", async () => {
    // Arrange: the server refuses the save with a typed server failure, which is not a stale version.
    const page = mount({
      write: () => jsonResponse(500, failureBody("INTERNAL", "The goal could not be written.")),
    });
    await pageHeading();
    const stored = await goalRegion();

    // Act: change both answers and save them.
    fireEvent.click(within(stored).getByRole("button", { name: "Edit this goal" }));
    const editor = await screen.findByRole("region", { name: "Change your goal" });
    typeInto("Short title", TYPED_TITLE);
    typeInto("What reaching it looks like", TYPED_OUTCOME);
    fireEvent.click(within(editor).getByRole("button", { name: "Save this goal" }));

    // Assert: one alert names the code the server answered and claims nothing was saved.
    await waitFor(() => {
      expect(page.requests.filter((request) => request.method === "POST")).toHaveLength(1);
    });
    const alert = await screen.findByRole("alert");
    expect(within(alert).getByText("Your goal was not saved")).toBeDefined();
    expect(alert.textContent).toContain("The server answered INTERNAL.");

    // Assert: both answers are still the ones the learner typed, so a refusal clears nothing.
    expect(control("Short title")).toHaveProperty("value", TYPED_TITLE);
    expect(control("What reaching it looks like")).toHaveProperty("value", TYPED_OUTCOME);
    // Assert: the page announces the refusal politely in the retained sentence and leaves the
    // editor on screen, where the answers it kept can be sent again.
    expect(screen.getByRole("status").textContent).toContain(
      "Your goal was not saved. Every answer you typed is still on screen.",
    );
    expect(screen.getByRole("region", { name: "Change your goal" })).toBeDefined();
    expect(screen.queryByRole("button", { name: /State these edits against/u })).toBeNull();
  });

  it("test_the_intake_forms_are_behind_one_labelled_disclosure", async () => {
    // Arrange: a gap that reports all four states, so the labels read below are all on screen.
    mount({
      gap: () =>
        jsonResponse(
          200,
          successBody({
            ...READY_GAP,
            target_count: 4,
            unknown_count: 1,
            items: [
              ...READY_GAP.items,
              {
                schema_version: 1,
                skill_id: "skill:deployment-rollback",
                basis: "role_template",
                state: "unknown",
                evidence_ids: [],
                objective_ids: [],
                reason: "Nothing establishes this either way yet.",
              },
            ],
          }),
        ),
    });
    await pageHeading();
    await goalRegion();
    await gapRegion();

    // Act: read the intake region and the disclosure that holds both forms.
    const intake = await screen.findByRole("region", { name: "Your advert and experience" });
    const disclosure = intake.querySelector("details");
    expect(disclosure).not.toBeNull();
    if (disclosure === null) {
      throw new Error("the intake is not a disclosure");
    }
    const summary = disclosure.querySelector("summary");

    // Assert: it is named by its summary, folded on first render, and holds both forms.
    expect(summary?.textContent?.trim()).toBe("Your advert and experience");
    expect(disclosure.open).toBe(false);
    expect(disclosure.contains(screen.getByLabelText("Job advert text"))).toBe(true);
    expect(disclosure.contains(screen.getByLabelText("CV or experience text"))).toBe(true);

    // Assert: the review is not folded with it — the four states stay words on the page and every
    // employer-requirement sentence is readable without opening the intake.
    for (const label of [
      "Evidenced by accepted work",
      "Missing",
      "Unknown",
      "Self-reported claim, not validated",
    ]) {
      expect(screen.getAllByText(label, { exact: true }).length).toBeGreaterThan(0);
    }
    for (const requirement of [
      `From requirement ${REQUIREMENT_ONE} at version 2.`,
      `From requirement ${REQUIREMENT_TWO} at version 1.`,
    ]) {
      expect(screen.getAllByText(requirement).length).toBeGreaterThan(0);
      expect(within(intake).queryByText(requirement)).toBeNull();
    }
  });

  it("test_the_gap_groups_by_basis_and_state_and_links_the_evidence", async () => {
    // Arrange
    mount();
    await pageHeading();
    const gap = await gapRegion();

    // Assert the two basis groups are labelled by what each may claim, and the state groups are
    // labelled by state with the count the document itself reported.
    expect(within(gap).getByRole("heading", { level: 3, name: "Employer requirement" })).toBeDefined();
    expect(
      within(gap).getByRole("heading", {
        level: 3,
        name: "Inferred from a reviewed role template",
      }),
    ).toBeDefined();
    expect(
      within(gap).getByRole("heading", { level: 4, name: "Evidenced by accepted work: 1 skill" }),
    ).toBeDefined();
    expect(within(gap).getByRole("heading", { level: 4, name: "Missing: 1 skill" })).toBeDefined();
    expect(
      within(gap).getByRole("heading", {
        level: 4,
        name: "Self-reported claim, not validated: 1 skill",
      }),
    ).toBeDefined();

    // Assert each row names its skill, the requirement it came from and the server's own reason.
    const evidencedRow = within(gap)
      .getByText(SKILL_EMPLOYER)
      .closest("li") as HTMLElement;
    expect(evidencedRow.textContent).toContain(`From requirement ${REQUIREMENT_ONE} at version 2.`);
    expect(evidencedRow.textContent).toContain(READY_GAP.items[0]?.reason ?? "");

    // Assert each evidence identifier links to the register entry that names its citers.
    for (const evidenceId of [EVIDENCE_ONE, EVIDENCE_TWO]) {
      const link = within(evidencedRow).getByRole("link", { name: evidenceId });
      const href = link.getAttribute("href") ?? "";
      expect(href.startsWith("#")).toBe(true);
      const entry = document.getElementById(href.slice(1));
      expect(entry).not.toBeNull();
      expect(entry?.textContent).toContain(evidenceId);
      expect(entry?.textContent).toContain(SKILL_EMPLOYER);
      // The anchor is minted from the evidence identifier itself, so the same record always lands
      // on the same entry wherever it is cited.
      expect(href.endsWith(evidenceAnchorId("x", evidenceId).slice(2))).toBe(true);
    }
    // The missing row cites no evidence, because its state denies coverage.
    const missingRow = within(gap).getByText(SKILL_MISSING).closest("li") as HTMLElement;
    expect(within(missingRow).queryAllByRole("link")).toHaveLength(0);
    expect(missingRow.textContent).toContain(`From requirement ${REQUIREMENT_TWO} at version 1.`);
  });

  it("test_a_self_reported_target_is_labelled_and_never_demonstrated", async () => {
    // Arrange
    mount();
    await pageHeading();
    const gap = await gapRegion();

    // Act
    const row = within(gap).getByText(SKILL_CLAIMED).closest("li") as HTMLElement;

    // Assert the row is labelled a claim, carries the server's reason and offers no evidence link.
    expect(row.textContent).toContain("Self-reported claim, not validated");
    expect(row.textContent).toContain("You claim this skill and nothing has checked it yet.");
    expect(within(row).queryAllByRole("link")).toHaveLength(0);
    // Assert its state group is separate from the evidenced one, so no count merges them.
    const stateGroup = row.closest("div") as HTMLElement;
    expect(stateGroup.textContent).toContain("A claim is not evidence");
    // Assert nothing anywhere on the page calls a self-report demonstrated, mastered or a score.
    const page = screen.getByRole("region", { name: "Goal and gap" });
    const text = page.textContent ?? "";
    expect(text).not.toMatch(/demonstrated/i);
    expect(text).not.toMatch(/\bmaster/i);
    expect(text).not.toMatch(/\bscore\b/i);
    expect(text).not.toMatch(/\d+%/u);
    expect(page.querySelector("progress")).toBeNull();
  });

  it("test_an_unreadable_gap_document_is_reported_without_rendering_blank_rows", async () => {
    // Arrange: one item is missing its required reason, so the seam refuses the whole document
    // rather than letting a row render with an empty explanation.
    mount({
      gap: () =>
        jsonResponse(
          200,
          successBody({
            ...READY_GAP,
            items: [{ ...READY_GAP.items[0], reason: undefined }],
            evidenced_count: 1,
            missing_count: 0,
            self_reported_count: 0,
          }),
        ),
    });
    await pageHeading();

    // Act
    const notice = await screen.findByRole("region", { name: "The gap could not be read" });

    // Assert the failure is reported with the typed code and nothing is invented to fill the gap.
    expect(notice.textContent).toContain("The server answered INTERNAL.");
    expect(screen.queryByRole("region", { name: "The gap for this goal" })).toBeNull();
    expect(screen.queryByText(/evidence:/u)).toBeNull();
    expect(screen.queryByRole("heading", { name: "Evidence cited on this page" })).toBeNull();
    // The goal itself is still readable, so the failure is scoped to the gap.
    expect(await goalRegion()).toBeDefined();
  });

  it("test_the_rendered_page_has_no_axe_violation_at_any_impact", async () => {
    // Arrange: the settled page, which holds the editor, the goal, its targets and the gap.
    const { container } = mount();
    await pageHeading();
    await goalRegion();
    await gapRegion();

    // Act: the whole rendered page, with axe's default rule set and no rule excluded.
    const results = await axe.run(container);

    // Assert nothing was reported at any impact level.
    expect(
      results.violations.map((violation) => `${violation.id} (${String(violation.impact)})`),
    ).toEqual([]);
    // One rule cannot be decided here and is reported as incomplete rather than as a violation:
    // `color-contrast` needs a canvas and computed layout, which jsdom does not provide. Contrast is
    // measured in a real browser by the Playwright axe pass, so this suite does not silence the rule
    // and does not claim to have measured it.
    expect(results.incomplete.map((entry) => entry.id)).toEqual(["color-contrast"]);
  });

  it("test_the_page_holds_the_layout_rules_that_keep_a_375_px_viewport_from_scrolling", async () => {
    // Arrange: the page as it renders with a stored goal, and the stylesheet it is written to.
    const { container } = mount();
    await pageHeading();
    await gapRegion();

    // Assert nothing on the page sets a width or a position by hand, so no rule can pin it wider
    // than the viewport; the layout is declared once, in the module stylesheet.
    const page = screen.getByRole("region", { name: "Goal and gap" });
    expect(page.querySelectorAll("[style]")).toHaveLength(0);
    expect(page.querySelectorAll("table")).toHaveLength(0);
    expect(container.querySelectorAll("[style]")).toHaveLength(0);

    // Assert the stylesheet's own rules: no fixed pixel width anywhere, every flexible row wraps,
    // every flex child may shrink, the phone case is the base rule and the wide case is the query.
    const css = await readStylesheet();
    expect(css).not.toBeNull();
    const text = css ?? "";
    expect(text).not.toMatch(/[^-]width:\s*\d+px/u);
    expect(text).toMatch(/flex-wrap:\s*wrap/u);
    expect(text).toMatch(/flex-direction:\s*column/u);
    expect((text.match(/min-width:\s*0/gu) ?? []).length).toBeGreaterThanOrEqual(4);
    expect(text).toMatch(/@media \(prefers-reduced-motion: no-preference\)/u);
    // Every transition sits inside that query, so a reduced-motion preference removes the motion.
    const reducedIndex = text.indexOf("@media (prefers-reduced-motion: no-preference)");
    for (const match of text.matchAll(/transition:/gu)) {
      expect(match.index ?? 0).toBeGreaterThan(reducedIndex);
    }
    // Every interactive class carries the 44 px minimum target the shell publishes.
    for (const selector of [
      ".button",
      ".secondaryButton",
      ".input",
      ".select",
      ".textarea",
      ".summaryLink",
      ".evidenceLink",
    ]) {
      const block = blocksOf(text).find((entry) => entry.selector.split(",").map((part) => part.trim()).includes(selector));
      expect(block, selector).toBeDefined();
      expect(block?.body).toContain("min-block-size: var(--roleward-target-min)");
    }
    // A radio's own box stays native, so the labelled row around it carries the 44 px target.
    expect(text).toMatch(/\.choiceRow \{[^}]*min-block-size: var\(--roleward-target-min\)/u);
    // The one column layout is the base rule, so a 375 px viewport reads the unqualified rules.
    expect(text).toMatch(/@media \(min-width: 48rem\)/u);
  });

  it("test_the_page_is_reached_at_the_address_the_route_table_publishes", async () => {
    // Arrange: the page mounted through the application's own route table rather than directly, so
    // the address, the session guard and the journey resolver are all the shipped ones.
    vi.stubGlobal("fetch", stubFetch(pageStubs({ requests: [] })));
    const router = renderRoute("/app/journey/goal");

    // Act
    const heading = await screen.findByRole("heading", { level: 1, name: "Goal and gap" });

    // Assert: the address resolves this page and is not redirected elsewhere.
    expect(router.state.location.pathname).toBe("/app/journey/goal");
    expect(heading).toBeDefined();
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
  });
});
