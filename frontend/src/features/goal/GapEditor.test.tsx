import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import axe from "axe-core";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AppProviders } from "../../app/providers";
import type { Goal, GoalTemplate, GoalTemplateCatalog } from "../../api/goal";
import type { GoalGap } from "../../api/goalGap";
import type { SkillCatalog } from "../../api/skillProfile";
import {
  failureBody,
  jsonResponse,
  JOURNEY_ID,
  SESSION_VIEW,
  successBody,
} from "../../test/apiStubs";
import type { StubbedRequest } from "../../test/apiStubs";
import { SessionProvider } from "../auth/SessionProvider";
import { GoalPage } from "./GoalPage";

/**
 * Behavioural tests for the gap editor on the goal and gap page.
 *
 * The page is mounted whole inside the shell's real providers and only `fetch` is stubbed, so every
 * assertion is about what the page sends and what it then says about the document the server
 * answered. No module of the page is mocked.
 *
 * Every value is invented: identifiers are synthetic, the reviewed catalogue is two invented skills,
 * the requirement and evidence identifiers name no real record, and no fixture describes a person or
 * an employer.
 *
 * The seven cases are the card's acceptance. One more scans the page with the editor open for axe
 * violations at any impact, because the controls this card adds are the page's most keyboard-heavy
 * surface and the acceptance names accessibility explicitly. A further case holds this card's
 * disclosure: the add path is one labelled `<details>` holding the search, and every removal row keeps
 * its own consequence sentence in the open. The live 375 px measurement belongs to the Playwright
 * suite; here the page is held to the module stylesheet's own rules, which are what make the phone
 * width work.
 *
 * No percentage, score or mastery claim may appear, and one case asserts the absence inside the copy
 * this card writes about a removal and its revision result.
 */

/** Encoded journey segment, built the way the API modules build it. */
const JOURNEY_SEGMENT = encodeURIComponent(JOURNEY_ID);

/** Goal read and write path for the synthetic journey. */
const GOAL_PATH = `/api/v1/journeys/${JOURNEY_SEGMENT}/goal`;

/** Target-revision path for the synthetic journey. */
const TARGETS_PATH = `/api/v1/journeys/${JOURNEY_SEGMENT}/goal-targets`;

/** Gap read path for the synthetic journey. */
const GAP_PATH = `/api/v1/journeys/${JOURNEY_SEGMENT}/goal-gap`;

/** The reviewed template catalogue path. */
const TEMPLATES_PATH = "/api/v1/goal-templates";

/** The reviewed skill catalogue path, which the editor's search reads. */
const SKILLS_PATH = "/api/v1/skills";

/** The journey's own input collection, which the role intake controls write through. */
const INPUTS_PATH = `/api/v1/journeys/${JOURNEY_SEGMENT}/inputs`;

/** The session route the shell reads before any page renders. */
const SESSION_PATH = "/api/v1/auth/session";

/** The employer-stated target's canonical skill. */
const SKILL_EMPLOYER = "skill:structured-logging";

/** A second employer-stated target's canonical skill. */
const SKILL_EMPLOYER_TWO = "skill:api-idempotency";

/** A learner-added target's canonical skill. */
const SKILL_LEARNER = "skill:sql-query-indexing";

/** The reviewed skill the learner adds in the add case. */
const SKILL_TO_ADD = "skill:http-retry-with-backoff";

/** A reviewed skill the goal already asks for, so it may not be added twice. */
const SKILL_ALREADY_TARGETED = "skill:structured-logging";

/** An unreviewed catalogue entry, which no control may offer. */
const SKILL_UNREVIEWED = "skill:unreviewed-draft";

/** The requirement behind the first employer target. */
const REQUIREMENT_ONE = "requirement:0190f420-3000-7000-8000-abcdefabcdef";

/** The requirement behind the second employer target. */
const REQUIREMENT_TWO = "requirement:0190f420-4000-7000-8000-abcdefabcdef";

/** Record version of the first requirement. */
const REQUIREMENT_ONE_VERSION = 2;

/** The saved job snapshot the role goal names. */
const SNAPSHOT_REF = "source:0190f420-5000-7000-8000-abcdefabcdef";

/** Evidence the gap cites for the employer requirement, which no removal may delete. */
const EVIDENCE_ONE = "evidence:0190f420-1000-7000-8000-abcdefabcdef";

/** The stored goal version the page reads; a revision asserts exactly it. */
const STORED_VERSION = 3;

/** A reviewed role template, so the page's own picker has something to offer. */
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
      skill_id: SKILL_EMPLOYER_TWO,
      priority: "desirable",
      depth: "apply",
      rationale: "Retries make idempotency a daily concern.",
    },
  ],
};

/** The reviewed template catalogue the page's own reads answer with. */
const CATALOG: GoalTemplateCatalog = {
  schema_version: 1,
  document_version: 1,
  templates: [ROLE_TEMPLATE],
};

/**
 * The reviewed skill catalogue the editor's search reads.
 *
 * One entry is already a target, so the duplicate refusal is proved against the goal's own document;
 * one entry is not `accepted`, so the review rule is proved rather than assumed.
 */
const SKILL_CATALOG: SkillCatalog = {
  schema_version: 1,
  document_version: 4,
  entries: [
    {
      schema_version: 1,
      id: SKILL_TO_ADD,
      label: "Retrying an HTTP call with backoff",
      definition: "Retrying a failed request without stampeding the server.",
      domain: "engineering",
      applicability: null,
      status: "accepted",
    },
    {
      schema_version: 1,
      id: SKILL_ALREADY_TARGETED,
      label: "Structured logging",
      definition: "Emitting one machine-readable line per event.",
      domain: "engineering",
      applicability: null,
      status: "accepted",
    },
    {
      schema_version: 1,
      id: SKILL_UNREVIEWED,
      label: "An unreviewed draft",
      definition: "Proposed content that no review has accepted yet.",
      domain: "engineering",
      applicability: null,
      status: "proposed",
    },
  ],
};

/** The role goal the page reads: two employer targets and one learner-added target. */
const READY_GOAL: Goal = {
  schema_version: 1,
  type: "role",
  title: "Backend service engineer",
  outcome: "Design, ship and operate one documented HTTP service.",
  job_snapshot_ref: SNAPSHOT_REF,
  template_slug: null,
  template_version: null,
  graph_version: "knowledge-graph/v1",
  version: STORED_VERSION,
  targets: [
    {
      schema_version: 1,
      skill_id: SKILL_EMPLOYER,
      basis: "job_requirement",
      priority: "essential",
      depth: "apply",
      learner_action: null,
      source_ref: REQUIREMENT_ONE,
      source_version: REQUIREMENT_ONE_VERSION,
    },
    {
      schema_version: 1,
      skill_id: SKILL_EMPLOYER_TWO,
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

/** The gap the page reads for the stored version. */
const READY_GAP: GoalGap = {
  schema_version: 1,
  goal_version: STORED_VERSION,
  graph_version: "knowledge-graph/v1",
  profile_version: 4,
  policy_version: "evidence-policy/v1",
  watermark: 58,
  target_count: 3,
  evidenced_count: 1,
  missing_count: 1,
  unknown_count: 1,
  self_reported_count: 0,
  items: [
    {
      schema_version: 1,
      skill_id: SKILL_EMPLOYER,
      basis: "job_requirement",
      state: "evidenced",
      evidence_ids: [EVIDENCE_ONE],
      objective_ids: [],
      reason: "One accepted record covers this at the depth the target asks for.",
    },
    {
      schema_version: 1,
      skill_id: SKILL_EMPLOYER_TWO,
      basis: "job_requirement",
      state: "missing",
      evidence_ids: [],
      objective_ids: [],
      reason: "No accepted work covers this at the depth the target asks for.",
    },
    {
      schema_version: 1,
      skill_id: SKILL_LEARNER,
      basis: "learner_added",
      state: "unknown",
      evidence_ids: [],
      objective_ids: [],
      reason: "Nothing establishes either way yet.",
    },
  ],
};

/** The goal version the add revision answers with: the stored version plus the new target. */
const ADDED_GOAL: Goal = {
  ...READY_GOAL,
  version: STORED_VERSION + 1,
  targets: [
    ...READY_GOAL.targets,
    {
      schema_version: 1,
      skill_id: SKILL_TO_ADD,
      basis: "learner_added",
      priority: "uncertain",
      depth: "explain",
      learner_action: null,
      source_ref: null,
      source_version: null,
    },
  ],
};

/** The gap for the version an addition committed, with one more unknown row. */
const ADDED_GAP: GoalGap = {
  ...READY_GAP,
  goal_version: STORED_VERSION + 1,
  target_count: 4,
  unknown_count: 2,
  items: [
    ...READY_GAP.items,
    {
      schema_version: 1,
      skill_id: SKILL_TO_ADD,
      basis: "learner_added",
      state: "unknown",
      evidence_ids: [],
      objective_ids: [],
      reason: "Nothing establishes either way yet.",
    },
  ],
};

/** The goal version a removal of the first employer target answers with. */
const REMOVED_GOAL: Goal = {
  ...READY_GOAL,
  version: STORED_VERSION + 1,
  targets: READY_GOAL.targets.filter((target) => target.skill_id !== SKILL_EMPLOYER),
};

/** The goal version a removal of the learner-added target answers with. */
const REMOVED_LEARNER_GOAL: Goal = {
  ...READY_GOAL,
  version: STORED_VERSION + 1,
  targets: READY_GOAL.targets.filter((target) => target.skill_id !== SKILL_LEARNER),
};

/** What one mounted page answers with, so a test varies one route at a time. */
type PageAnswers = {
  /** Answer of the goal read. */
  readonly goal?: () => Response;
  /** Answer of the gap read. */
  readonly gap?: () => Response;
  /** Answer of the target revision, which is the write this card adds. */
  readonly revise?: (request: StubbedRequest) => Response;
};

/** Every request the page sent, in order, so a test can assert what was not sent as well. */
type Recorder = {
  /** Every request the page sent, in order. */
  readonly requests: StubbedRequest[];
};

/** One stubbed answer in this test's own fetch table. */
type EditorStub = {
  /** Path below the API base. */
  readonly path: string;
  /** Method this answer belongs to; `GET` when omitted. */
  readonly method?: "GET" | "POST" | "PUT";
  /** Builds the response for one matched request. */
  respond(request: StubbedRequest): Response;
};

/**
 * Builds a fetch implementation from a table of method-and-path answers.
 *
 * The house stub in `apiStubs` narrows its method vocabulary to the routes its own pages call, and
 * the revision this card sends is a `PUT`, so the table is built here. An unmatched request rejects
 * like a dropped connection, which makes a page asking for a route the test did not describe show its
 * failure state instead of receiving an answer meant for another route.
 * @param stubs Answers to match in order; the first matching method and path wins.
 * @returns A fetch implementation the test can install with `vi.stubGlobal`.
 */
function stubbedFetch(stubs: readonly EditorStub[]): typeof fetch {
  return (input, init) => {
    const url = String(input);
    const method = (init?.method ?? "GET").toUpperCase();
    const match = stubs.find(
      (stub) => stub.path === url && (stub.method ?? "GET") === method,
    );
    if (match === undefined) {
      return Promise.reject(new Error(`unexpected request ${method} ${url}`));
    }
    const rawBody = init?.body;
    return Promise.resolve(
      match.respond({
        url,
        method,
        body: typeof rawBody === "string" ? JSON.parse(rawBody) : undefined,
        headers: new Headers(init?.headers),
      }),
    );
  };
}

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
 * @returns The stub table the local fetch stub matches by method and path.
 */
function pageStubs(answers: PageAnswers & Recorder): readonly EditorStub[] {
  return [
    { path: SESSION_PATH, respond: () => jsonResponse(200, successBody(SESSION_VIEW)) },
    {
      path: TEMPLATES_PATH,
      respond: (request) => {
        answers.requests.push(request);
        return jsonResponse(200, successBody(CATALOG));
      },
    },
    {
      path: SKILLS_PATH,
      respond: (request) => {
        answers.requests.push(request);
        return jsonResponse(200, successBody(SKILL_CATALOG));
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
      path: GAP_PATH,
      respond: (request) => {
        answers.requests.push(request);
        return answers.gap?.() ?? jsonResponse(200, successBody(READY_GAP));
      },
    },
    {
      path: TARGETS_PATH,
      method: "PUT",
      respond: (request) => {
        answers.requests.push(request);
        return answers.revise?.(request) ?? jsonResponse(200, successBody(ADDED_GOAL));
      },
    },
    {
      path: INPUTS_PATH,
      method: "POST",
      respond: (request) => {
        answers.requests.push(request);
        return jsonResponse(200, successBody({}));
      },
    },
  ];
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
 * @param answers Overrides for the routes a test varies.
 * @returns The recorder and the container the page rendered into.
 */
function mount(answers: PageAnswers = {}): Mounted {
  const requests: StubbedRequest[] = [];
  vi.stubGlobal("fetch", stubbedFetch(pageStubs({ ...answers, requests })));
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
 * Waits for the gap editor and returns its region.
 * @returns The labelled editor region.
 */
async function editorRegion(): Promise<HTMLElement> {
  return await screen.findByRole("region", { name: "Change what this goal asks for" });
}

/**
 * Waits for the stored goal region and returns it.
 * @returns The labelled goal region.
 */
async function goalRegion(): Promise<HTMLElement> {
  return await screen.findByRole("region", { name: "Your goal" });
}

/**
 * Waits for the editor's search to offer a reviewed entry.
 *
 * The catalogue arrives through its own read, so a test that types before it settles would search an
 * empty list and prove nothing about the control.
 * @param label Accessible label of the result the test needs.
 * @returns Nothing; the entry is on screen when this resolves.
 */
async function waitForEntry(label: string): Promise<void> {
  await screen.findByRole("option", { name: new RegExp(label, "u") });
}

/**
 * Reads the editor's search field.
 * @returns The combobox input.
 */
function searchField(): HTMLInputElement {
  const element = screen.getByLabelText("Find a reviewed skill to add");
  if (!(element instanceof HTMLInputElement)) {
    throw new Error("the search field is not an input");
  }
  return element;
}

/**
 * Reads the removal control of one target row.
 * @param skillId Canonical skill the row is about.
 * @returns The button that stages that removal.
 */
async function removeButtonOf(skillId: string): Promise<HTMLElement> {
  const editor = await editorRegion();
  const row = within(editor).getByText(skillId).closest("li") as HTMLElement;
  return within(row).getByRole("button", { name: "Remove this target" });
}

/**
 * Types the add case: search the reviewed catalogue, arrow to the match and stage it.
 * @param label Label of the reviewed entry to stage.
 */
async function stageAddition(label: string): Promise<void> {
  await editorRegion();
  await waitForEntry(label);
  fireEvent.change(searchField(), { target: { value: label } });
  fireEvent.keyDown(searchField(), { key: "ArrowDown" });
  fireEvent.keyDown(searchField(), { key: "Enter" });
}

/**
 * Waits for the staged-change notice and returns it.
 *
 * Staging is deliberately not a request: the notice is the only evidence that the learner's choice is
 * waiting, so every case that proves "nothing was sent yet" reads it.
 * @returns The notice region's heading.
 */
async function stagedNotice(): Promise<HTMLElement> {
  return await screen.findByRole("heading", { name: "The change waiting to be sent" });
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

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("the gap editor", () => {
  it("test_a_canonical_skill_can_be_added_and_the_gap_refreshes", async () => {
    // Arrange: a goal whose gap is read for version 3, and a revision that commits version 4 with a
    // gap of its own, so the page can only report the new one by having read it again.
    let gapReads = 0;
    const page = mount({
      gap: () => {
        gapReads += 1;
        return jsonResponse(200, successBody(gapReads === 1 ? READY_GAP : ADDED_GAP));
      },
      revise: () => jsonResponse(200, successBody(ADDED_GOAL)),
    });
    await goalRegion();

    // Act: search the reviewed catalogue for a skill the goal does not carry, and stage it.
    await stageAddition("Retrying an HTTP call with backoff");

    // Assert nothing was sent by staging: one revision per learner action.
    expect(page.requests.some((request) => request.method === "PUT")).toBe(false);
    expect(await stagedNotice()).toBeDefined();

    // Act: send the staged change.
    fireEvent.click(screen.getByRole("button", { name: "Send this revision" }));

    // Assert exactly one revision, carrying the version the page read and the chosen skill alone.
    await waitFor(() => {
      expect(page.requests.filter((request) => request.method === "PUT")).toHaveLength(1);
    });
    const sent = page.requests.find((request) => request.method === "PUT") as StubbedRequest;
    expect(sent.url).toBe(TARGETS_PATH);
    expect(sent.headers.get("X-CSRF-Token")).toBe(SESSION_VIEW.csrf_token);
    expect(bodyOf(sent)).toEqual({
      schema_version: 1,
      expected_version: STORED_VERSION,
      add: [{ skill_id: SKILL_TO_ADD, learner_action: null }],
      remove: [],
    });

    // Assert the page states the version the server returned, and the gap is read for that version.
    const result = await screen.findByText(/Version 4 asks for 4 targets/u);
    expect(result.textContent).toContain("as your own addition");
    const gapRequests = page.requests.filter((request) => request.url === GAP_PATH);
    expect(gapRequests).toHaveLength(2);
    // The refreshed report is the one derived for version 4, and it lists the added skill.
    const gap = await screen.findByRole("region", { name: "The gap for this goal" });
    await waitFor(() => {
      expect(gap.textContent).toContain(SKILL_TO_ADD);
    });
    // The refreshed document is the one for version 4, not the version 3 report on screen before it.
    expect(within(gap).getAllByText(String(STORED_VERSION + 1)).length).toBeGreaterThan(0);
    // The new target is a target of the goal now, so it is listed and can be removed.
    const editor = await editorRegion();
    expect(within(editor).getByText(SKILL_TO_ADD)).toBeDefined();
    // The addition sends no removal, so no evidence identifier is mentioned and nothing is deleted.
    expect(bodyOf(sent).remove).toEqual([]);
  });

  it("test_a_target_can_be_removed_and_the_page_states_what_survives", async () => {
    // Arrange
    const page = mount({ revise: () => jsonResponse(200, successBody(REMOVED_LEARNER_GOAL)) });
    await goalRegion();

    // Act: stage the removal of the learner-added target and send it.
    fireEvent.click(await removeButtonOf(SKILL_LEARNER));
    fireEvent.click(await screen.findByRole("button", { name: "Send this revision" }));

    // Assert one revision carrying the version the page read and the removed skill alone.
    await waitFor(() => {
      expect(page.requests.filter((request) => request.method === "PUT")).toHaveLength(1);
    });
    const sent = page.requests.find((request) => request.method === "PUT") as StubbedRequest;
    expect(bodyOf(sent)).toEqual({
      schema_version: 1,
      expected_version: STORED_VERSION,
      add: [],
      remove: [SKILL_LEARNER],
    });

    // Assert the page states what survives: no evidence was deleted, and the count it now carries.
    const [first] = await screen.findAllByText(/Version 4 no longer asks for/u);
    if (first === undefined) {
      throw new Error("the revision was not stated on the page");
    }
    expect(first.textContent).toContain("No evidence was deleted");
    expect(first.textContent).toContain("2 targets");
    // The removed target is gone from the list, so the page renders the document the server wrote.
    const editor = await editorRegion();
    expect(within(editor).queryByText(SKILL_LEARNER)).toBeNull();
    // No percentage, score or mastery claim is written about the edit.
    expect(first.textContent).not.toMatch(/\d+%/u);
    expect(first.textContent).not.toMatch(/\bmaster/i);
    expect(first.textContent).not.toMatch(/\bscore\b/i);
  });

  it("test_removing_an_employer_target_states_that_the_requirement_stays_uncovered", async () => {
    // Arrange
    mount({ revise: () => jsonResponse(200, successBody(REMOVED_GOAL)) });
    await goalRegion();

    // Assert the control says, in place and before anything is sent, which requirement survives.
    const button = await removeButtonOf(SKILL_EMPLOYER);
    const row = button.closest("li") as HTMLElement;
    expect(row.textContent).toContain(`requirement ${REQUIREMENT_ONE}`);
    expect(row.textContent).toContain(`at version ${String(REQUIREMENT_ONE_VERSION)}`);
    expect(row.textContent).toContain("uncovered");
    expect(row.textContent).toContain("no evidence is deleted");

    // Act
    fireEvent.click(button);
    fireEvent.click(await screen.findByRole("button", { name: "Send this revision" }));

    // Assert the result of the revision repeats what survives, naming the same requirement.
    const [result] = await screen.findAllByText(/Version 4 no longer asks for/u);
    if (result === undefined) {
      throw new Error("the revision was not stated on the page");
    }
    expect(result.textContent).toContain(SKILL_EMPLOYER);
    expect(result.textContent).toContain(REQUIREMENT_ONE);
    expect(result.textContent).toContain("still stored");
    expect(result.textContent).toContain("uncovered by this goal");
    expect(result.textContent).toContain("No evidence was deleted");

    // Assert the page keeps stating it after the goal and the gap were read again: the requirement
    // cannot come from the gap, because the gap is derived from the targets the goal still carries.
    const section = await screen.findByRole("region", {
      name: "Requirements this goal no longer asks for",
    });
    expect(section.textContent).toContain(REQUIREMENT_ONE);
    expect(section.textContent).toContain("Uncovered by this goal");
    expect(section.textContent).toContain("No evidence was deleted");
    // The gone target is not one of the goal's targets any more.
    const editor = await editorRegion();
    expect(within(editor).queryByText(SKILL_EMPLOYER)).toBeNull();
  });

  it("test_removing_a_learner_added_target_does_not_claim_an_employer_requirement", async () => {
    // Arrange
    mount({ revise: () => jsonResponse(200, successBody(REMOVED_LEARNER_GOAL)) });
    await goalRegion();

    // Assert the control is conditional on the basis: this target names no requirement at all.
    const button = await removeButtonOf(SKILL_LEARNER);
    const row = button.closest("li") as HTMLElement;
    expect(row.textContent).toContain("your own addition");
    expect(row.textContent).toContain("leaves no employer requirement");
    expect(row.textContent).toContain("no evidence is deleted");
    expect(row.textContent).not.toContain("requirement:");
    expect(row.textContent).not.toMatch(/leaves requirement/u);

    // Act
    fireEvent.click(button);
    fireEvent.click(await screen.findByRole("button", { name: "Send this revision" }));

    // Assert the result never claims an employer requirement was left uncovered.
    const [result] = await screen.findAllByText(/Version 4 no longer asks for/u);
    if (result === undefined) {
      throw new Error("the revision was not stated on the page");
    }
    expect(result.textContent).toContain("no employer requirement is left uncovered");
    expect(result.textContent).not.toContain(REQUIREMENT_ONE);
    expect(result.textContent).not.toContain(REQUIREMENT_TWO);
    expect(result.textContent).not.toMatch(/leaves requirement/u);
    // The page therefore says nothing about a requirement surviving, because none stood behind it.
    expect(screen.queryByRole("region", { name: "Requirements this goal no longer asks for" })).toBeNull();
  });

  it("test_the_add_search_is_a_labelled_disclosure_and_each_row_states_its_consequence", async () => {
    // Arrange: the page with the editor open, which is the state the review ends in.
    mount();
    await goalRegion();
    const editor = await editorRegion();

    // Act: read the disclosure that holds the add path.
    const summary = within(editor).getByText("Add a skill from the reviewed catalogue");
    const disclosure = summary.closest("details");

    // Assert: the add path is one native, labelled disclosure, and the search is folded inside it.
    expect(summary.tagName).toBe("SUMMARY");
    expect(disclosure).not.toBeNull();
    expect(disclosure?.contains(searchField())).toBe(true);
    // It starts expanded, so the add path is one control away until a learner folds it.
    expect(disclosure?.open).toBe(true);

    // Assert: the removal list is not folded with it. Every row states, in place and before its
    // control, what removing that target means — and the employer row names the requirement record.
    const removals = within(editor).getAllByRole("button", { name: "Remove this target" });
    expect(removals).toHaveLength(3);
    for (const button of removals) {
      const row = button.closest("li") as HTMLElement;
      expect(row.textContent).toContain("no evidence is deleted");
      expect(row.textContent).toMatch(/leaves requirement|leaves no employer requirement/u);
    }
    const employerRow = within(editor).getByText(SKILL_EMPLOYER).closest("li") as HTMLElement;
    expect(employerRow.textContent).toContain(`leaves requirement ${REQUIREMENT_ONE}`);
    expect(employerRow.textContent).toContain(
      `at version ${String(REQUIREMENT_ONE_VERSION)} uncovered`,
    );
    const learnerRow = within(editor).getByText(SKILL_LEARNER).closest("li") as HTMLElement;
    expect(learnerRow.textContent).toContain("leaves no employer requirement");

    // Assert: the summary is a whole 44 px target with the page's visible focus ring, per the sheet.
    const css = await readStylesheet();
    expect(css).toMatch(
      /\.disclosureSummary \{[^}]*min-block-size: var\(--roleward-target-min\)/u,
    );
    expect(css).toMatch(/\.page :focus-visible \{[^}]*outline: 2px solid var\(--roleward-focus\)/u);
  });

  it("test_a_stale_revision_keeps_the_pending_edit_and_states_the_server_version", async () => {
    // Arrange: the page reads version 3 and the server has moved on to version 5.
    let goalReads = 0;
    const page = mount({
      goal: () => {
        goalReads += 1;
        return goalReads === 1
          ? jsonResponse(200, successBody(READY_GOAL))
          : jsonResponse(200, successBody({ ...READY_GOAL, version: 5 }));
      },
      revise: () =>
        jsonResponse(
          409,
          failureBody("STALE_VERSION", "The goal moved on before this revision.", {
            details: { expected_version: STORED_VERSION, actual_version: 5 },
          }),
        ),
    });
    await goalRegion();

    // Act: stage an addition and send it.
    await stageAddition("Retrying an HTTP call with backoff");
    fireEvent.click(screen.getByRole("button", { name: "Send this revision" }));

    // Assert the refusal names both versions and announces itself once, politely.
    const staleTitle = await screen.findByText("This goal moved on while you were editing it");
    const panel = staleTitle.parentElement as HTMLElement;
    expect(panel.textContent).toContain(
      `You read version ${String(STORED_VERSION)} and the server now holds version 5.`,
    );
    expect(panel.textContent).toContain("the change you chose is still here");
    const statuses = screen.getAllByRole("status").map((node) => node.textContent ?? "");
    expect(statuses.some((text) => text.includes(
      `You read version ${String(STORED_VERSION)} and the server now holds version 5.`,
    ))).toBe(true);

    // Assert the pending change is still staged, so nothing the learner chose was discarded.
    expect(await stagedNotice()).toBeDefined();
    expect(screen.getByText(/^Add Retrying an HTTP call with backoff/u)).toBeDefined();
    expect(
      screen.getByRole("button", { name: "State this change against version 5" }),
    ).toBeDefined();

    // Assert the goal and the gap were read again, so the page knows what the server holds now.
    await waitFor(() => {
      expect(page.requests.filter((request) => request.url === GOAL_PATH)).toHaveLength(2);
    });
    expect(page.requests.filter((request) => request.url === GAP_PATH).length).toBeGreaterThanOrEqual(2);
    expect(await screen.findByText(/Version 5/)).toBeDefined();
    // Exactly one revision was sent: nothing was retried behind the learner's back.
    expect(page.requests.filter((request) => request.method === "PUT")).toHaveLength(1);
  });

  it("test_a_refusal_that_is_not_stale_is_announced_and_writes_nothing_more", async () => {
    // Arrange: the server refuses the revision as an unknown reference.
    const page = mount({
      revise: () =>
        jsonResponse(
          422,
          failureBody("UNKNOWN_REFERENCE", "The referenced record does not exist."),
        ),
    });
    await goalRegion();

    // Act
    await stageAddition("Retrying an HTTP call with backoff");
    fireEvent.click(screen.getByRole("button", { name: "Send this revision" }));

    // Assert one alert, focused, naming the typed code and linking to a control on the page.
    const alert = await screen.findByRole("alert");
    await waitFor(() => {
      expect(document.activeElement).toBe(alert);
    });
    expect(alert.textContent).toContain("Your revision was not saved");
    expect(alert.textContent).toContain("The server answered UNKNOWN_REFERENCE.");
    const link = within(alert).getByRole("link");
    const href = link.getAttribute("href") ?? "";
    expect(document.getElementById(href.slice(1))).not.toBeNull();
    // It is announced politely as well, and no offer to re-send against another version is made.
    expect(
      screen.getAllByRole("status").map((node) => node.textContent ?? "").some((text) =>
        text.includes("Your revision was not saved"),
      ),
    ).toBe(true);
    expect(screen.queryByRole("button", { name: /State this change against/u })).toBeNull();
    // Nothing was written twice and the staged change was kept.
    expect(page.requests.filter((request) => request.method === "PUT")).toHaveLength(1);
    expect(await stagedNotice()).toBeDefined();
  });

  it("test_the_editor_is_keyboard_operable_and_announces_the_revision", async () => {
    // Arrange
    const page = mount({ revise: () => jsonResponse(200, successBody(ADDED_GOAL)) });
    await goalRegion();
    const editor = await editorRegion();
    await waitForEntry("Retrying an HTTP call with backoff");

    // Act: reach the search with the keyboard alone, and move through the list without leaving it.
    const field = searchField();
    field.focus();
    expect(document.activeElement).toBe(field);
    fireEvent.keyDown(field, { key: "ArrowDown" });
    expect(field.getAttribute("aria-activedescendant")).not.toBeNull();
    expect(screen.getAllByRole("option")[0]?.getAttribute("aria-selected")).toBe("true");

    // Act: Enter stages the active option, then the staged change is sent.
    fireEvent.keyDown(field, { key: "Enter" });
    // Every control this card adds is reachable as a button or the combobox, so nothing is a
    // pointer-only affordance a keyboard reader cannot reach.
    expect(within(editor).getAllByRole("button", { name: "Remove this target" }).length)
      .toBeGreaterThan(0);
    const send = await screen.findByRole("button", { name: "Send this revision" });
    send.focus();
    expect(document.activeElement).toBe(send);
    fireEvent.click(send);

    // Assert the revision is announced politely, in the page's one status region, and focus moves to
    // the statement so a screen reader reads it rather than leaving the caret on a spent control.
    await waitFor(() => {
      expect(
        screen.getAllByRole("status").map((node) => node.textContent ?? "").some((text) =>
          text.includes("Your goal was saved as version 4."),
        ),
      ).toBe(true);
    });
    const result = await screen.findByText(/Version 4 asks for 4 targets/u);
    expect(result.textContent).toContain("No evidence was added, changed or deleted.");
    await waitFor(() => {
      expect(document.activeElement).toBe(result);
    });
    expect(page.requests.filter((request) => request.method === "PUT")).toHaveLength(1);
    // The revision's outcome is announced once: the page owns one live region and the editor
    // reports through it rather than rendering a second one of its own.
    expect(
      screen.getAllByRole("status").filter((node) => node.textContent?.includes("version 4")),
    ).toHaveLength(1);
  });

  it("test_the_editor_renders_without_an_axe_violation_at_any_impact", async () => {
    // Arrange: the page with the editor open, a change staged and a revision refused on screen.
    mount({
      revise: () =>
        jsonResponse(422, failureBody("INVALID_DOCUMENT", "The revision changes nothing.")),
    });
    await goalRegion();
    await stageAddition("Retrying an HTTP call with backoff");
    fireEvent.click(screen.getByRole("button", { name: "Send this revision" }));
    await screen.findByRole("alert");

    // Act
    const results = await axe.run(await editorRegion());

    // Assert nothing was reported at any impact level. `color-contrast` needs computed layout, which
    // jsdom does not provide; the Playwright axe pass measures it in a real browser.
    expect(
      results.violations.map((violation) => `${violation.id} (${String(violation.impact)})`),
    ).toEqual([]);
  });

  it("test_the_editor_holds_the_layout_rules_a_375_px_viewport_needs", async () => {
    // Arrange
    const { container } = mount();
    await goalRegion();
    const editor = await editorRegion();

    // Assert nothing on the editor sets a width or a position by hand, so no rule can pin it wider
    // than the viewport; the layout is declared once, in the module stylesheet.
    expect(editor.querySelectorAll("[style]")).toHaveLength(0);
    expect(container.querySelectorAll("[style]")).toHaveLength(0);
    // The search's result list scrolls rather than widening the document.
    const css = await readStylesheet();
    expect(css).not.toBeNull();
    const text = css ?? "";
    expect(text).toMatch(/\.searchResults \{[^}]*overflow-y: auto/u);
    expect(text).toMatch(/\.searchResult \{[^}]*min-block-size: var\(--roleward-target-min\)/u);
    // No fixed pixel width was added by this card's rules.
    expect(text).not.toMatch(/[^-]width:\s*\d+px/u);
  });
});
